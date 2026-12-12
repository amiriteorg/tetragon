"""Photo-matched renders (tetragon.photo_match): the render camera a Skråfoto window asks for,
the luma difference between a render and its photo, and how well their edges lie together."""

import math
import random

import pytest
from PIL import Image, ImageChops, ImageDraw

from tetragon.imagery import Camera
from tetragon.photo_match import (
    edge_alignment,
    in_metres,
    luma_difference,
    matched_camera,
    overlay,
)


def facing_north(roll_deg=0.0):
    """A camera 1000 m south of the origin at its height, looking north, rolled about its axis:
    image x east, y up, its rows the image axes in map coordinates."""
    r = math.radians(roll_deg)
    x = (math.cos(r), 0.0, math.sin(r))
    y = (-math.sin(r), 0.0, math.cos(r))
    z = (0.0, -1.0, 0.0)
    return Camera(centre=(0.0, -1000.0, 0.0), rotation=(*x, *y, *z), focal_mm=100.0,
                  pixel_mm=(0.01, 0.01), columns=10000, rows=8000, principal_mm=(0.0, 0.0))  # fmt: skip


def test_the_lens_spans_the_window_from_the_photos_camera():
    camera = facing_north()
    assert camera.project(0, 0, 0) == (5000, 4000)  # straight ahead: the image's middle
    # A window 1000 px wide: 10 mm of sensor at 100 mm, so 2 atan(0.05) across; on a 36 mm
    # sensor that is an 18 / 0.05 = 360 mm lens.
    matched = matched_camera(camera, (0, 0, 0), [4500, 3600, 5500, 4400])
    assert matched["lens_mm"] == pytest.approx(360, abs=0.01)
    assert matched["aspect"] == 0.8 and matched["distance_m"] == 1000.0
    assert matched["roll_deg"] == 0.0  # a level camera: the vertical stays upright


def test_a_rolled_photo_says_how_far_its_verticals_lean():
    for roll in (5.0, -8.0):
        matched = matched_camera(facing_north(roll), (0, 0, 0), [4500, 3600, 5500, 4400])
        assert abs(matched["roll_deg"]) == pytest.approx(abs(roll), abs=0.01)
    assert matched_camera(facing_north(5), (0, 0, 0), [4500, 3600, 5500, 4400])["roll_deg"] != (
        matched_camera(facing_north(-5), (0, 0, 0), [4500, 3600, 5500, 4400])["roll_deg"])  # fmt: skip
    with pytest.raises(ValueError, match="empty photo window"):
        matched_camera(facing_north(), (0, 0, 0), [10, 10, 10, 20])


def test_an_off_axis_window_is_seen_from_further_along_its_ray():
    """Off the image's middle the window's focal distance is the ray's: a narrower angle, a
    longer lens."""
    camera = facing_north()
    east = matched_camera(camera, (300, 0, 0), [7500, 3600, 8500, 4400])
    assert east["lens_mm"] > 360 and east["distance_m"] == pytest.approx(
        math.hypot(300, 1000), abs=0.1
    )


def test_the_luma_difference_is_zero_for_the_same_picture_and_one_for_its_negative(tmp_path):
    white, black = tmp_path / "white.png", tmp_path / "black.png"
    Image.new("RGB", (40, 30), (255, 255, 255)).save(white)
    Image.new("RGB", (80, 60), (0, 0, 0)).save(black)  # resized to the photo's size
    assert luma_difference(white, white) == 0.0
    assert luma_difference(black, white) == 1.0
    grey = tmp_path / "grey.png"
    Image.new("RGB", (40, 30), (128, 128, 128)).save(grey)
    assert luma_difference(grey, white) == pytest.approx(127 / 255, abs=0.005)


def test_the_overlay_lays_the_render_half_over_the_photo(tmp_path):
    photo, render = tmp_path / "photo.png", tmp_path / "render.png"
    Image.new("RGB", (40, 30), (200, 0, 0)).save(photo)
    Image.new("RGB", (80, 60), (0, 0, 200)).save(render)
    out = overlay(render, photo, tmp_path / "overlay.jpg")
    blended = Image.open(out)
    assert blended.size == (40, 30)
    r, g, b = blended.getpixel((20, 15))
    assert abs(r - 100) < 8 and abs(b - 100) < 8 and g < 8


def facade(path, size=(960, 720), shift=(0, 0), wall=(150, 110, 90), glass=(40, 50, 60), seed=0):
    """A gabled front with four rows of six windows against the sky, speckled (a photo's grain
    or a render's noise), its corner `shift` px right and down, drawn at `size`; every
    measure scales with the width, so a bigger one is the same picture finer."""
    w, h = size
    k = w / 960
    rnd = random.Random(seed)
    image = Image.new("RGB", size, (170, 190, 210))
    draw = ImageDraw.Draw(image)
    x0, y0 = 192 * k + shift[0], 180 * k + shift[1]
    x1, y1 = 768 * k + shift[0], 684 * k + shift[1]
    draw.rectangle((x0, y0, x1, y1), fill=wall)
    draw.polygon([(x0 - 10 * k, y0), ((x0 + x1) / 2, 58 * k + shift[1]), (x1 + 10 * k, y0)],
                 fill=(90, 60, 55))  # fmt: skip
    for i in range(6):
        for j in range(4):
            wx, wy = x0 + (20 + 89 * i) * k, y0 + (25 + 116 * j) * k
            draw.rectangle((wx, wy, wx + 41 * k, wy + 72 * k), fill=glass)
    grain = Image.new("L", (97, 89))  # seeded grain, tiled: odd sides so it doesn't line up
    grain.putdata([128 + rnd.randint(-18, 18) for _ in range(97 * 89)])
    tiled = Image.new("L", size)
    for x in range(0, w, 97):
        for y in range(0, h, 89):
            tiled.paste(grain, (x, y))
    ImageChops.add(image, Image.merge("RGB", [tiled] * 3), offset=-128).save(path)
    return path


def test_a_render_on_its_photo_has_its_edges_on_the_photos(tmp_path):
    """Other colours, other grain, the same building in the same place: no shift, the
    render's edges on the photo's."""
    photo = facade(tmp_path / "photo.png", seed=1)
    render = facade(tmp_path / "render.png", wall=(200, 190, 170), glass=(80, 90, 110), seed=2)
    found = edge_alignment(render, photo)
    assert found["shift_px"] == [0.0, 0.0] and found["median_px"] == 0.0
    assert found["matched_share"] > 0.9


def test_the_shift_that_lays_a_render_on_its_photo_is_found(tmp_path):
    """A render twice the photo's size whose building stands 12 px right and 8 px up of the
    photo's (at the photo's size): shifted 12 px left and 8 down it lies on the photo, and
    it lies closer than unshifted."""
    photo = facade(tmp_path / "photo.png", seed=1)
    render = facade(tmp_path / "render.png", size=(1920, 1440), shift=(24, -16),
                    wall=(200, 190, 170), seed=2)  # fmt: skip
    found = edge_alignment(render, photo)
    assert found["shift_px"] == [pytest.approx(-12, abs=2), pytest.approx(8, abs=2)]
    assert found["median_px"] < found["unshifted_median_px"]
    assert found["matched_share"] > 0.6


def test_a_render_of_something_else_does_not_match_its_photo(tmp_path):
    photo = facade(tmp_path / "photo.png", seed=1)
    other = Image.new("RGB", (960, 720), (120, 120, 120))
    draw = ImageDraw.Draw(other)
    for k in range(9):
        x, y = 60 + k * 90, 100 + (k % 3) * 170
        draw.ellipse((x, y, x + 60, y + 60), fill=(30, 30, 30))
    other.save(tmp_path / "other.png")
    found = edge_alignment(tmp_path / "other.png", photo)
    assert found["matched_share"] < 0.4 and found["median_px"] >= 8


def test_a_rolled_photo_is_matched_once_the_level_render_is_turned_as_it(tmp_path):
    """The render stands level; the photo leans 3 degrees clockwise (matched_camera's
    roll_deg). Turned by it, the render's edges lie on the photo's; not turned, they don't."""
    photo = facade(tmp_path / "level.png", seed=1)
    Image.open(photo).rotate(-3, fillcolor=(170, 190, 210)).save(tmp_path / "rolled.png")
    render = facade(tmp_path / "render.png", wall=(200, 190, 170), seed=2)
    turned = edge_alignment(render, tmp_path / "rolled.png", roll_deg=3.0)
    level = edge_alignment(render, tmp_path / "rolled.png")
    assert turned["median_px"] == 0.0 and turned["matched_share"] > 0.9
    assert level["matched_share"] < 0.75


def test_a_photo_too_small_for_its_margins_is_refused(tmp_path):
    tiny = tmp_path / "tiny.png"
    Image.new("RGB", (480, 60), (128, 128, 128)).save(tiny)
    with pytest.raises(ValueError, match="too small"):
        edge_alignment(tiny, tiny)


def test_an_alignment_reads_in_metres_at_the_building():
    """A 360 mm lens from 1000 m spans 100 m across (36 / 360 x 1000): on a 1000 px photo a
    pixel is 0.1 m there."""
    found = {"shift_px": [-12.0, 8.0], "median_px": 2.0, "p90_px": 6.0, "photo_width_px": 1000}
    metres = in_metres(found, {"distance_m": 1000.0, "lens_mm": 360.0})
    assert metres["metres_per_px"] == 0.1
    assert metres["shift_m"] == [-1.2, 0.8] and metres["median_m"] == 0.2
    assert metres["p90_m"] == 0.6 and metres["shift_px"] == [-12.0, 8.0]


def test_the_overlay_turns_the_level_render_by_the_photos_roll(tmp_path):
    """A white bar standing up the render's middle, on a photo that leans 10 degrees
    clockwise: turned as the photo leans, the bar's top moves right of the middle."""
    photo, render = tmp_path / "photo.png", tmp_path / "render.png"
    Image.new("RGB", (200, 200), (0, 0, 0)).save(photo)
    bar = Image.new("RGB", (200, 200), (0, 0, 0))
    ImageDraw.Draw(bar).rectangle((97, 10, 103, 190), fill=(255, 255, 255))
    bar.save(render)
    out = Image.open(overlay(render, photo, tmp_path / "overlay.jpg", roll_deg=10.0)).convert("L")
    top = max(range(200), key=lambda x: out.getpixel((x, 30)))
    assert top > 110  # 70 px above the middle, 10 degrees over: about 12 px right
