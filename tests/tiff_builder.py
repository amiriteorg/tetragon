"""Small tiled-JPEG TIFFs built in memory, laid out like Skråfoto cloud-optimised GeoTIFFs."""

import io
import struct

from PIL import Image

SOI, EOI, SOS = b"\xff\xd8", b"\xff\xd9", b"\xff\xda"
TABLE_MARKERS = (b"\xff\xdb", b"\xff\xc4")


def split_jpeg(jpeg: bytes) -> tuple[bytes, bytes]:
    """Return (JPEGTables, abbreviated tile) as TIFF compression 7 stores them; APPn dropped."""
    assert jpeg[:2] == SOI
    tables, tile, i = [], [], 2
    while True:
        marker = jpeg[i : i + 2]
        if marker == SOS:
            tile.append(jpeg[i:])
            break
        length = struct.unpack(">H", jpeg[i + 2 : i + 4])[0]
        segment = jpeg[i : i + 2 + length]
        if marker in TABLE_MARKERS:
            tables.append(segment)
        elif not 0xE0 <= marker[1] <= 0xEF:
            tile.append(segment)
        i += 2 + length
    return SOI + b"".join(tables) + EOI, SOI + b"".join(tile)


def encode_tile(image: Image.Image, kind: str) -> bytes:
    stream = io.BytesIO()
    if kind == "ycbcr":
        image.save(stream, "JPEG", quality=95, subsampling=0)
    elif kind == "rgb":
        image.save(stream, "JPEG", quality=95, keep_rgb=True)
    elif kind == "rgbn":
        # Raw components R, G, B, N; Pillow writes CMYK inverted (Adobe convention).
        bands = [b.point(lambda v: 255 - v) for b in image.split()]
        bands.append(Image.new("L", image.size, 255 - 40))
        Image.merge("CMYK", bands).save(stream, "JPEG", quality=95)
    else:
        raise ValueError(kind)
    return stream.getvalue()


def make_cog(images, *, tile=256, kind="ycbcr", compression=7, magic=42, with_tables=True):
    """Full resolution first, then overviews. Tiles are padded with black like real COGs."""
    samples = 4 if kind == "rgbn" else 3
    photometric = 6 if kind == "ycbcr" else 2
    levels = []
    for image in images:
        width, height = image.size
        tables, blobs = None, []
        for ty in range(-(-height // tile)):
            for tx in range(-(-width // tile)):
                canvas = Image.new("RGB", (tile, tile))
                box = (
                    tx * tile,
                    ty * tile,
                    min(width, tx * tile + tile),
                    min(height, ty * tile + tile),
                )
                canvas.paste(image.crop(box), (0, 0))
                level_tables, blob = split_jpeg(encode_tile(canvas, kind))
                assert tables in (None, level_tables), "tiles must share JPEG tables"
                tables = level_tables
                blobs.append(blob if with_tables else level_tables[:-2] + blob[2:])
        levels.append((width, height, tables if with_tables else None, blobs))

    def entries(index, width, height, tables, offsets, counts):
        rows = [] if index == 0 else [(254, 4, [1])]
        rows += [
            (256, 3, [width]),
            (257, 3, [height]),
            (258, 3, [8] * samples),
            (259, 3, [compression]),
            (262, 3, [photometric]),
            (277, 3, [samples]),
            (284, 3, [1]),
            (322, 3, [tile]),
            (323, 3, [tile]),
            (324, 4, offsets),
            (325, 4, counts),
        ]
        if samples == 4:
            rows.append((338, 3, [0]))
        if tables:
            rows.append((347, 7, tables))
        return sorted(rows)

    def payload(kind_code, values):
        if kind_code == 7:
            return bytes(values)
        return struct.pack("<" + ("H" if kind_code == 3 else "I") * len(values), *values)

    # Pass 1: IFD sizes do not depend on offset values.
    offset, placed = 8, []
    for index, (width, height, tables, blobs) in enumerate(levels):
        rows = entries(index, width, height, tables, [0] * len(blobs), [0] * len(blobs))
        extra = sum(-(-len(payload(t, v)) // 2) * 2 for _, t, v in rows if len(payload(t, v)) > 4)
        placed.append(offset)
        offset += 2 + 12 * len(rows) + 4 + extra
    data_offset = offset
    out = bytearray(b"II" + struct.pack("<HI", magic, 8))
    tile_data = bytearray()
    for index, (width, height, tables, blobs) in enumerate(levels):
        offsets, counts = [], []
        for blob in blobs:
            offsets.append(data_offset + len(tile_data))
            counts.append(len(blob))
            tile_data += blob
        rows = entries(index, width, height, tables, offsets, counts)
        assert len(out) == placed[index]
        ifd = bytearray(struct.pack("<H", len(rows)))
        tail = bytearray()
        tail_offset = placed[index] + 2 + 12 * len(rows) + 4
        for tag, kind_code, values in rows:
            raw = payload(kind_code, values)
            count = len(values)
            if len(raw) <= 4:
                ifd += struct.pack("<HHI", tag, kind_code, count) + raw.ljust(4, b"\0")
            else:
                ifd += struct.pack("<HHII", tag, kind_code, count, tail_offset + len(tail))
                tail += raw + (b"\0" if len(raw) % 2 else b"")
        following = placed[index + 1] if index + 1 < len(levels) else 0
        out += ifd + struct.pack("<I", following) + tail
    assert len(out) == data_offset
    return bytes(out + tile_data)


def quadrants(width, height, colours=((200, 30, 30), (30, 200, 30), (30, 30, 200), (220, 220, 40))):
    """Four flat colours: top-left, top-right, bottom-left, bottom-right."""
    image = Image.new("RGB", (width, height))
    half_w, half_h = width // 2, height // 2
    for (x, y), colour in zip(((0, 0), (1, 0), (0, 1), (1, 1)), colours, strict=True):
        image.paste(
            colour, (x * half_w, y * half_h, width if x else half_w, height if y else half_h)
        )
    return image


def pyramid(image, levels=3):
    out = [image]
    for _ in range(levels - 1):
        w, h = out[-1].size
        out.append(out[-1].resize((max(1, w // 2), max(1, h // 2)), Image.Resampling.BOX))
    return out
