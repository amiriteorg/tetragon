"""Bounded reads of tiled-JPEG cloud-optimised GeoTIFFs, and oblique-photo camera geometry.

The reader is network-free: it takes a ``fetch(offset, length) -> bytes`` callable so that the
caller owns the endpoint, credentials and response limits. Only the bytes for the IFD chain and
the tiles covering a requested window are fetched.
"""

from __future__ import annotations

import io
import math
import struct
from dataclasses import dataclass

from PIL import Image, ImageChops

SOI, EOI = b"\xff\xd8", b"\xff\xd9"
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}


class CogError(ValueError):
    """The image is not a tiled-JPEG TIFF this reader supports, or a limit was reached."""


def _adobe(transform: int) -> bytes:
    # APP14 "Adobe" marker: tells libjpeg whether three components are RGB (0) or YCbCr (1).
    return b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00" + bytes([transform])


@dataclass(frozen=True)
class Level:
    width: int
    height: int
    tile_width: int
    tile_height: int
    offsets: tuple[int, ...]
    counts: tuple[int, ...]
    tables: bytes
    photometric: int
    samples: int

    @property
    def across(self) -> int:
        return -(-self.width // self.tile_width)


class CogReader:
    def __init__(
        self,
        fetch,
        *,
        header_bytes=65_536,
        max_header_bytes=1_048_576,
        max_tiles=64,
        max_bytes=48_000_000,
        max_tile_bytes=4_000_000,
        max_window_pixels=16_000_000,
    ):
        self.fetch = fetch
        self.max_header_bytes = max_header_bytes
        self.max_tiles = max_tiles
        self.max_bytes = max_bytes
        self.max_tile_bytes = max_tile_bytes
        self.max_window_pixels = max_window_pixels
        self._header = fetch(0, min(header_bytes, max_header_bytes))
        self._header_used = len(self._header)
        self.levels = self._parse()

    # -- header -------------------------------------------------------------------------------

    def _bytes(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0:
            raise CogError("Invalid TIFF offset")
        if offset + length <= len(self._header):
            return self._header[offset : offset + length]
        self._header_used += length
        if self._header_used > self.max_header_bytes:
            raise CogError("TIFF header exceeds the header byte limit")
        data = self.fetch(offset, length)
        if len(data) != length:
            raise CogError("TIFF header is truncated")
        return data

    def _parse(self) -> list[Level]:
        head = self._header[:8]
        if len(head) < 8 or head[:2] not in (b"II", b"MM"):
            raise CogError("Not a TIFF image")
        self._endian = "<" if head[:2] == b"II" else ">"
        magic = struct.unpack(self._endian + "H", head[2:4])[0]
        if magic == 43:
            raise CogError("BigTIFF is not supported; expected a classic TIFF")
        if magic != 42:
            raise CogError("Not a TIFF image")
        offset = struct.unpack(self._endian + "I", head[4:8])[0]
        seen, levels = set(), []
        while offset:
            if offset in seen or len(seen) >= 32:
                raise CogError("TIFF directory chain loops or is too long")
            seen.add(offset)
            tags, offset = self._ifd(offset)
            subfile = tags.get(254, (0,))[0]
            if subfile & 4:
                continue  # Transparency masks are not image data.
            levels.append(self._level(tags))
        if not levels:
            raise CogError("TIFF has no image directory")
        levels.sort(key=lambda lv: lv.width, reverse=True)
        if any(
            (lv.photometric, lv.samples) != (levels[0].photometric, levels[0].samples)
            for lv in levels
        ):
            raise CogError("TIFF overviews do not match the full-resolution image")
        return levels

    def _ifd(self, offset):
        e = self._endian
        count = struct.unpack(e + "H", self._bytes(offset, 2))[0]
        if not 1 <= count <= 512:
            raise CogError("Invalid TIFF directory")
        raw = self._bytes(offset + 2, 12 * count + 4)
        tags = {}
        for i in range(count):
            tag, kind, n = struct.unpack(e + "HHI", raw[12 * i : 12 * i + 8])
            if kind not in TYPE_SIZES:
                continue
            size = TYPE_SIZES[kind] * n
            if size > self.max_header_bytes:
                raise CogError("TIFF header exceeds the header byte limit")
            if tag not in (254, 256, 257, 258, 259, 262, 273, 277, 284, 322, 323, 324, 325, 347):
                continue
            value = raw[12 * i + 8 : 12 * i + 12]
            if size > 4:
                value = self._bytes(struct.unpack(e + "I", value)[0], size)
            value = value[:size]
            if kind == 7 or kind == 1:
                tags[tag] = bytes(value)
            elif kind == 3:
                tags[tag] = struct.unpack(e + "H" * n, value)
            elif kind == 4:
                tags[tag] = struct.unpack(e + "I" * n, value)
        following = struct.unpack(e + "I", raw[-4:])[0]
        return tags, following

    def _level(self, tags) -> Level:
        def one(tag, default=None):
            value = tags.get(tag)
            if value is None:
                if default is None:
                    raise CogError(f"TIFF directory lacks tag {tag}")
                return default
            if isinstance(value, bytes) or len(value) != 1:
                raise CogError(f"Invalid TIFF tag {tag}")
            return value[0]

        compression = one(259, 1)
        if compression != 7:
            raise CogError(
                f"Unsupported TIFF compression {compression}; only JPEG (7) tiles are supported"
            )
        if 273 in tags or 324 not in tags:
            raise CogError("Only tiled TIFFs are supported, not strips")
        width, height = one(256), one(257)
        tile_width, tile_height = one(322), one(323)
        samples, photometric, planar = one(277, 1), one(262), one(284, 1)
        bits = tags.get(258, (8,))
        if planar != 1 or isinstance(bits, bytes) or set(bits) != {8}:
            raise CogError("Only 8-bit interleaved samples are supported")
        if (photometric, samples) not in ((6, 3), (2, 3), (2, 4), (1, 1)):
            raise CogError(
                f"Unsupported photometric interpretation {photometric} with {samples} samples"
            )
        if not (0 < width <= 200_000 and 0 < height <= 200_000):
            raise CogError("Invalid TIFF image size")
        if not (16 <= tile_width <= 4096 and 16 <= tile_height <= 4096) or (
            tile_width % 16 or tile_height % 16
        ):
            raise CogError("Invalid TIFF tile size")
        offsets, counts = tags.get(324), tags.get(325)
        tiles = -(-width // tile_width) * -(-height // tile_height)
        if (
            not offsets
            or not counts
            or isinstance(offsets, bytes)
            or isinstance(counts, bytes)
            or len(offsets) != tiles
            or len(counts) != tiles
        ):
            raise CogError("TIFF tile index does not match the image size")
        tables = tags.get(347, b"")
        if tables and not (isinstance(tables, bytes) and tables[:2] == SOI and tables[-2:] == EOI):
            raise CogError("Invalid JPEG tables")
        return Level(
            width, height, tile_width, tile_height, offsets, counts, tables, photometric, samples
        )

    # -- tiles --------------------------------------------------------------------------------

    def _decode(self, level: Level, data: bytes) -> Image.Image:
        if data[:2] != SOI:
            raise CogError("Tile is not JPEG data")
        if level.tables:
            data = level.tables[:-2] + data[2:]
        if level.samples == 3:
            data = SOI + _adobe(1 if level.photometric == 6 else 0) + data[2:]
        try:
            with Image.open(io.BytesIO(data), formats=["JPEG"]) as image:
                image.load()
                tile = image.copy()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            raise CogError("Undecodable JPEG tile") from None
        if tile.size != (level.tile_width, level.tile_height):
            raise CogError("JPEG tile size does not match the TIFF tile size")
        if tile.mode == "CMYK" and level.samples == 4:
            # Four raw components (R, G, B, near-infrared). Pillow reads four-component JPEG
            # with inverted Adobe CMYK conventions; restore the raw values and drop the fourth.
            return Image.merge("RGB", [ImageChops.invert(b) for b in tile.split()[:3]])
        if tile.mode == "RGB" and level.samples == 3:
            return tile
        if tile.mode == "L" and level.samples == 1:
            return tile.convert("RGB")
        raise CogError("JPEG tile colour layout does not match the TIFF")

    def _fetch_tiles(self, level: Level, indices: list[int]) -> dict[int, bytes]:
        if len(indices) > self.max_tiles:
            raise CogError(f"Window needs {len(indices)} tiles; limit is {self.max_tiles}")
        spans = []
        for i in indices:
            offset, count = level.offsets[i], level.counts[i]
            if not 0 < count <= self.max_tile_bytes or offset < 8:
                raise CogError("Invalid or oversized TIFF tile")
            spans.append((offset, count, i))
        if sum(count for _, count, _ in spans) > self.max_bytes:
            raise CogError(f"Window exceeds the limit of {self.max_bytes} bytes")
        # Coalesce neighbouring tiles into fewer range requests, gaps included in the budget.
        groups, total = [], 0
        for offset, count, i in sorted(spans):
            if (
                groups
                and offset - groups[-1][1] <= 65_536
                and offset + count - groups[-1][0] <= 8_000_000
            ):
                groups[-1][1] = max(groups[-1][1], offset + count)
                groups[-1][2].append((offset, count, i))
            else:
                groups.append([offset, offset + count, [(offset, count, i)]])
        result = {}
        for start, end, members in groups:
            total += end - start
            if total > self.max_bytes:
                raise CogError(f"Window exceeds the limit of {self.max_bytes} bytes")
            data = self.fetch(start, end - start)
            if len(data) != end - start:
                raise CogError("Truncated tile data")
            for offset, count, i in members:
                result[i] = data[offset - start : offset - start + count]
        return result

    def read_window(self, level_index, x0, y0, x1, y1, fill=(128, 128, 128)) -> Image.Image:
        """RGB pixels of [x0, x1) x [y0, y1) at one level; areas outside the image use fill."""
        level = self.levels[level_index]
        x0, y0, x1, y1 = (int(v) for v in (x0, y0, x1, y1))
        if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) > self.max_window_pixels:
            raise CogError("Invalid or oversized image window")
        canvas = Image.new("RGB", (x1 - x0, y1 - y0), fill)
        cx0, cy0 = max(0, x0), max(0, y0)
        cx1, cy1 = min(level.width, x1), min(level.height, y1)
        if cx1 <= cx0 or cy1 <= cy0:
            return canvas
        tw, th = level.tile_width, level.tile_height
        indices = [
            ty * level.across + tx
            for ty in range(cy0 // th, (cy1 - 1) // th + 1)
            for tx in range(cx0 // tw, (cx1 - 1) // tw + 1)
        ]
        data = self._fetch_tiles(level, indices)
        for i in indices:
            tx, ty = i % level.across, i // level.across
            tile = self._decode(level, data[i])
            # Crop the tile to the image and the window, never pasting the tile padding.
            left, top = tx * tw, ty * th
            box = (
                max(cx0, left) - left,
                max(cy0, top) - top,
                min(cx1, left + tw) - left,
                min(cy1, top + th) - top,
            )
            canvas.paste(tile.crop(box), (left + box[0] - x0, top + box[1] - y0))
        return canvas

    def preview(self, long_side=1024) -> Image.Image:
        """Whole image from the coarsest overview with at least 3/4 of long_side pixels."""
        if not 64 <= long_side <= 4096:
            raise ValueError("Preview size must be 64–4096 pixels")
        usable = [lv for lv in self.levels if max(lv.width, lv.height) >= 0.75 * long_side]
        index = self.levels.index(usable[-1]) if usable else len(self.levels) - 1
        level = self.levels[index]
        image = self.read_window(index, 0, 0, level.width, level.height)
        if max(image.size) > long_side:
            scale = long_side / max(image.size)
            size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
            image = image.resize(size, Image.Resampling.LANCZOS)
        return image

    def scale(self, level_index) -> tuple[float, float]:
        level = self.levels[level_index]
        return self.levels[0].width / level.width, self.levels[0].height / level.height

    def choose_level(self, span_px: float, min_px: int) -> int:
        """Coarsest level where a full-resolution span still has at least min_px pixels."""
        best = 0
        for index in range(len(self.levels)):
            if span_px / max(self.scale(index)) >= min_px:
                best = index
        return best


# -- camera -----------------------------------------------------------------------------------


def _numbers(value, count, label):
    if (
        not isinstance(value, (list, tuple))
        or len(value) != count
        or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in value
        )
    ):
        raise ValueError(f"Invalid camera {label}")
    return tuple(float(v) for v in value)


@dataclass(frozen=True)
class Camera:
    """Collinearity model from the STAC perspective-imagery extension, EPSG:25832 + DVR90.

    ``pers:rotation_matrix`` is row-major and maps object to image space. Image x runs right,
    y up, with the principal point offset added in millimetres from the sensor centre.
    """

    centre: tuple[float, float, float]
    rotation: tuple[float, ...]
    focal_mm: float
    pixel_mm: tuple[float, float]
    columns: int
    rows: int
    principal_mm: tuple[float, float]

    @classmethod
    def from_item(cls, item) -> Camera:
        props = item.get("properties") if isinstance(item, dict) else None
        interior = props.get("pers:interior_orientation") if isinstance(props, dict) else None
        if not isinstance(interior, dict):
            raise ValueError("Skråfoto item has no camera model")
        if props.get("pers:crs", 25832) != 25832:
            raise ValueError("Camera model must use EPSG:25832")
        if props.get("pers:vertical_crs", 5799) != 5799:
            raise ValueError("Camera model must use DVR90 heights (EPSG:5799)")
        centre = _numbers(props.get("pers:perspective_center"), 3, "perspective centre")
        rotation = _numbers(props.get("pers:rotation_matrix"), 9, "rotation matrix")
        for i in range(3):
            for j in range(3):
                dot = sum(rotation[3 * i + k] * rotation[3 * j + k] for k in range(3))
                if abs(dot - (i == j)) > 1e-3:
                    raise ValueError("Camera rotation matrix is not orthonormal")
        (focal,) = _numbers([interior.get("focal_length")], 1, "focal length")
        pixel = _numbers(interior.get("pixel_spacing"), 2, "pixel spacing")
        columns, rows = _numbers(interior.get("sensor_array_dimensions"), 2, "sensor size")
        principal = _numbers(interior.get("principal_point_offset", [0, 0]), 2, "principal point")
        if focal <= 0 or min(pixel) <= 0 or not (1 <= columns <= 200_000 and 1 <= rows <= 200_000):
            raise ValueError("Invalid camera interior orientation")
        return cls(centre, rotation, focal, pixel, int(columns), int(rows), principal)

    def project(self, easting: float, northing: float, height: float) -> tuple[float, float]:
        """Full-resolution (column, row) of a ground point; rows run down from the top."""
        d = (easting - self.centre[0], northing - self.centre[1], height - self.centre[2])
        r = self.rotation
        u = [r[3 * i] * d[0] + r[3 * i + 1] * d[1] + r[3 * i + 2] * d[2] for i in range(3)]
        if u[2] > -1e-6:
            raise ValueError("Point is behind the camera")
        x = -self.focal_mm * u[0] / u[2] + self.principal_mm[0]
        y = -self.focal_mm * u[1] / u[2] + self.principal_mm[1]
        return self.columns / 2 + x / self.pixel_mm[0], self.rows / 2 - y / self.pixel_mm[1]


def view_window(camera: Camera, easting, northing, height, size_m):
    """Centre pixel and half extents of a window covering size_m around a point, at its height."""
    col, row = camera.project(easting, northing, height)
    half = size_m / 2
    corners = [
        camera.project(easting + dx, northing + dy, height)
        for dx in (-half, half)
        for dy in (-half, half)
    ]
    return (
        col,
        row,
        max(abs(c - col) for c, _ in corners),
        max(abs(r - row) for _, r in corners),
    )
