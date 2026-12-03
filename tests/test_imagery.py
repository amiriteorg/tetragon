import math
import struct

import pytest
from tiff_builder import make_cog, pyramid, quadrants

from tetragon.imagery import Camera, CogError, CogReader, view_window


class Source:
    """A fetch callable over bytes that records each range."""

    def __init__(self, data):
        self.data, self.calls = data, []

    def __call__(self, offset, length):
        self.calls.append((offset, length))
        return self.data[offset : offset + length]

    @property
    def fetched(self):
        return sum(min(n, max(0, len(self.data) - o)) for o, n in self.calls)


def near(pixel, colour, tolerance=12):
    return all(abs(a - b) <= tolerance for a, b in zip(pixel, colour, strict=True))


RED, GREEN, BLUE, YELLOW = (200, 30, 30), (30, 200, 30), (30, 30, 200), (220, 220, 40)


@pytest.mark.parametrize("kind", ["ycbcr", "rgb", "rgbn"])
def test_cog_reader_merges_tables_and_mosaics_tiles(kind):
    source = Source(make_cog(pyramid(quadrants(1000, 600)), kind=kind))
    reader = CogReader(source)
    assert [(lv.width, lv.height) for lv in reader.levels] == [(1000, 600), (500, 300), (250, 150)]
    assert reader.levels[0].tile_width == 256 and reader.levels[0].tables
    # Region crosses tile and quadrant boundaries at full resolution.
    region = reader.read_window(0, 400, 200, 700, 400)
    assert region.size == (300, 200) and region.mode == "RGB"
    assert near(region.getpixel((20, 20)), RED) and near(region.getpixel((280, 20)), GREEN)
    assert near(region.getpixel((20, 180)), BLUE) and near(region.getpixel((280, 180)), YELLOW)
    # Only the covering tiles were read: 2x2 tiles of 12 at level 0.
    covering = {(o, n) for o, n in source.calls[1:]}
    assert len(covering) <= 4


def test_cog_edge_tiles_are_cropped_and_outside_is_filled():
    reader = CogReader(Source(make_cog([quadrants(300, 280)])))
    window = reader.read_window(0, 250, 230, 350, 330, fill=(128, 128, 128))
    assert window.size == (100, 100)
    assert near(window.getpixel((10, 10)), YELLOW)
    # Beyond the image the black tile padding must not appear; the fill does.
    assert window.getpixel((80, 10)) == (128, 128, 128)
    assert window.getpixel((10, 80)) == (128, 128, 128)


def test_cog_preview_reads_one_low_overview():
    source = Source(make_cog(pyramid(quadrants(2048, 1536), 4)))
    reader = CogReader(source)
    image = reader.preview(long_side=600)
    # Coarsest level with a long side >= 0.75 * 600 is 512 px; never upscaled.
    assert image.size == (512, 384)
    level = reader.levels[2]
    assert all(o >= min(level.offsets) for o, _ in source.calls[1:])
    assert near(image.getpixel((10, 10)), RED) and near(image.getpixel((500, 370)), YELLOW)
    resized = reader.preview(long_side=400)
    assert max(resized.size) == 400


def test_cog_rejects_bigtiff_other_compression_and_strips():
    big = b"II+\0" + struct.pack("<HHQ", 8, 0, 16) + bytes(64)
    with pytest.raises(CogError, match="BigTIFF"):
        CogReader(Source(big))
    with pytest.raises(CogError, match="compression 5"):
        CogReader(Source(make_cog([quadrants(256, 256)], compression=5)))
    with pytest.raises(CogError, match="TIFF"):
        CogReader(Source(b"<html>error</html>" + bytes(32)))


def test_cog_limits_header_tiles_and_bytes():
    data = make_cog(pyramid(quadrants(1024, 1024), 2))
    with pytest.raises(CogError, match="header"):
        CogReader(Source(data), header_bytes=64, max_header_bytes=128)
    reader = CogReader(Source(data), max_tiles=3)
    with pytest.raises(CogError, match="tiles"):
        reader.read_window(0, 0, 0, 1024, 1024)
    total = sum(reader.levels[0].counts)
    reader = CogReader(Source(data), max_bytes=total // 2)
    with pytest.raises(CogError, match="bytes"):
        reader.read_window(0, 0, 0, 1024, 1024)
    assert reader.read_window(1, 0, 0, 512, 512).size == (512, 512)


def test_cog_without_jpeg_tables_decodes_complete_tiles():
    reader = CogReader(Source(make_cog([quadrants(512, 512)], with_tables=False)))
    assert reader.levels[0].tables == b""
    assert near(reader.read_window(0, 0, 0, 512, 512).getpixel((500, 500)), YELLOW)


def test_cog_rejects_non_jpeg_tile():
    data = bytearray(make_cog([quadrants(256, 256)]))
    reader = CogReader(Source(bytes(data)))
    offset = reader.levels[0].offsets[0]
    data[offset : offset + 2] = b"\0\0"
    with pytest.raises(CogError, match="JPEG"):
        CogReader(Source(bytes(data))).read_window(0, 0, 0, 10, 10)


def rotation(omega, phi, kappa):
    """Object-to-image matrix, row-major, as Skråfoto publishes pers:rotation_matrix."""
    o, p, k = map(math.radians, (omega, phi, kappa))
    d = [
        [math.cos(p) * math.cos(k), -math.cos(p) * math.sin(k), math.sin(p)],
        [
            math.cos(o) * math.sin(k) + math.sin(o) * math.sin(p) * math.cos(k),
            math.cos(o) * math.cos(k) - math.sin(o) * math.sin(p) * math.sin(k),
            -math.sin(o) * math.cos(p),
        ],
        [
            math.sin(o) * math.sin(k) - math.cos(o) * math.sin(p) * math.cos(k),
            math.sin(o) * math.cos(k) + math.cos(o) * math.sin(p) * math.sin(k),
            math.cos(o) * math.cos(p),
        ],
    ]
    return [d[j][i] for i in range(3) for j in range(3)]


def item(centre, matrix, cols=1000, rows=800, focal=100.0, pixel=0.01, offset=(0.0, 0.0), **extra):
    return {
        "id": "2025_84_40_1_0001_00000001_100mm",
        "collection": "skraafotos2025",
        "properties": {
            "direction": extra.get("direction", "nadir"),
            "datetime": "2025-04-27T10:15:40Z",
            "proj:shape": [rows, cols],
            "pers:crs": 25832,
            "pers:vertical_crs": 5799,
            "pers:perspective_center": list(centre),
            "pers:rotation_matrix": matrix,
            "pers:interior_orientation": {
                "focal_length": focal,
                "pixel_spacing": [pixel, pixel],
                "principal_point_offset": list(offset),
                "sensor_array_dimensions": [cols, rows],
            },
        },
    }


def test_nadir_projection_axes():
    camera = Camera.from_item(item((700000, 6170000, 1000), rotation(0, 0, 0)))
    assert camera.project(700000, 6170000, 0) == pytest.approx((500, 400))
    # f/H = 0.1 mm per metre = 10 px: east is right, north is up.
    assert camera.project(700010, 6170000, 0) == pytest.approx((600, 400))
    assert camera.project(700000, 6170010, 0) == pytest.approx((500, 300))
    # A taller point at the image centre stays at the centre.
    assert camera.project(700000, 6170000, 30) == pytest.approx((500, 400))
    with pytest.raises(ValueError, match="behind"):
        camera.project(700000, 6170000, 2000)


def test_oblique_projection_and_principal_point():
    # Looking north at 45 degrees from 1000 m: the boresight hits the ground 1000 m north.
    camera = Camera.from_item(item((700000, 6170000, 1000), rotation(45, 0, 0)))
    assert camera.project(700000, 6171000, 0) == pytest.approx((500, 400))
    # Higher points appear further up the image (smaller row); east still to the right.
    assert camera.project(700000, 6171000, 20)[1] < 400
    assert camera.project(700010, 6171000, 0)[0] > 500
    shifted = Camera.from_item(item((700000, 6170000, 1000), rotation(45, 0, 0), offset=(0.0, 1.0)))
    assert shifted.project(700000, 6171000, 0) == pytest.approx((500, 300))


LIVE_CAMERAS = {
    # Visually verified on 2026-11-18: the GeoDanmark roof outline of the test building lands
    # on the roof in both photos. Guards the principal-point sign and the matrix orientation.
    "2025_00_00_2_0000_00000001_100mm": (
        [682230.84, 6151468.73, 2204.1],
        [0.9999948909535213, -0.0024506384455521275, 0.002052422486757775,
         0.00027768047243970355, 0.7062397171195187, 0.7079727288932091,
         -0.0031844874642857025, -0.7079685419099857, 0.7062367894024202],
        (14144, 10560), (0.0, 0.0), (4185.16, 8170.65),
    ),
    "2025_00_00_5_0000_00000002_100mm": (
        [684658.68, 6153772.93, 2200.77],
        [0.004815172524287761, 0.9999848906211595, -0.002651913073401658,
         -0.7052269328618349, 0.0052759747006058235, 0.7089620139734195,
         0.7089652934240505, -0.0015435738874772721, 0.705241682049355],
        (10560, 14144), (0.0, 6.68), (714.72, 2096.45),
    ),
}  # fmt: skip


@pytest.mark.parametrize("item_id", sorted(LIVE_CAMERAS))
def test_projection_matches_live_verified_photos(item_id):
    centre, matrix, (cols, rows), offset, expected = LIVE_CAMERAS[item_id]
    camera = Camera.from_item(
        item(centre, matrix, cols, rows, focal=123.38, pixel=0.00376, offset=offset)
    )
    assert camera.project(681990, 6153303, 21.09) == pytest.approx(expected, abs=0.05)


def test_camera_rejects_invalid_models():
    good = item((700000, 6170000, 1000), rotation(0, 0, 0))
    bad_matrix = item((700000, 6170000, 1000), [1, 0, 0, 0, 2, 0, 0, 0, 1])
    with pytest.raises(ValueError, match="rotation"):
        Camera.from_item(bad_matrix)
    good["properties"]["pers:crs"] = 4326
    with pytest.raises(ValueError, match="25832"):
        Camera.from_item(good)
    missing = item((700000, 6170000, 1000), rotation(0, 0, 0))
    del missing["properties"]["pers:interior_orientation"]
    with pytest.raises(ValueError, match="camera"):
        Camera.from_item(missing)
    nan = item((700000, float("nan"), 1000), rotation(0, 0, 0))
    with pytest.raises(ValueError):
        Camera.from_item(nan)


def test_view_window_is_centred_on_the_point():
    camera = Camera.from_item(item((700000, 6170000, 1000), rotation(45, 0, 0)))
    col, row, half_w, half_h = view_window(camera, 700000, 6171000, 0, 60)
    assert (col, row) == pytest.approx((500, 400))
    # 60 m at 1414 m slant range and f/pixel = 10000: about 424 px across, foreshortened rows.
    assert 2 * half_w == pytest.approx(60 * 10000 / 1414.2, rel=0.05)
    assert half_h < half_w
