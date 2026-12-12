"""Measured parts from the laser scan (tetragon.dhm_parts): a tower's plan band by band, and a
building's courtyards, read from synthetic surface and terrain grids."""

import pytest

from tetragon.dhm_parts import courtyards, tower
from tetragon.heights import HeightGrid

RES = 0.4


def grid(height_at, west=0.0, north=40.2, width_m=60.0, height_m=40.0):
    """Cells 0.4 m, their edges on the fixture's whole metres (x from 0, y from 40.2)."""
    cols, rows = round(width_m / RES), round(height_m / RES)
    values = []
    for row in range(rows):
        for col in range(cols):
            x, y = west + (col + 0.5) * RES, north - (row + 0.5) * RES
            values.append(height_at(x, y))
    return HeightGrid(west, north, RES, cols, rows, tuple(values))


def block(x, y):
    """A 40 x 20 m block (x 10-50, y 10-30) with its roof at 15 m round a 10 x 10 m open
    courtyard (x 30-40, y 15-25), a tower over its west end: 6 x 6 m (x 12-18, y 17-23) up to
    38 m, its spire 2 x 2 m (x 14-16, y 19-21) to 45 m. Ground at 3 m."""
    if 14 <= x < 16 and 19 <= y < 21:
        return 45.0
    if 12 <= x < 18 and 17 <= y < 23:
        return 38.0
    if 30 <= x < 40 and 15 <= y < 25:
        return 3.2
    if 10 <= x < 50 and 10 <= y < 30:
        return 15.0
    return 3.0


SURFACE = grid(block)
TERRAIN = grid(lambda x, y: 3.0)
RING = [(10, 10), (50, 10), (50, 30), (10, 30)]


def test_a_tower_is_read_band_by_band_from_its_top():
    found = tower(SURFACE, (20, 22), search_m=10, band_m=2.0)
    assert found["top_z"] == 45.0 and found["stopped"] == "merged into the roof below"
    first, *rest = found["bands"]
    # The spire's band, 43-45 m: 2 x 2 m round (15, 20).
    assert first["z"] == 43.0 and first["area_m2"] == pytest.approx(4, abs=0.1)
    assert first["centre"] == pytest.approx([15, 20], abs=0.05)
    assert first["length_m"] == pytest.approx(2, abs=0.05)
    # Under 38 m, the shaft: 6 x 6 m round (15, 20), down to the roof at 15 m.
    shaft = [b for b in rest if b["z"] <= 37]
    assert shaft and all(b["area_m2"] == pytest.approx(36, abs=0.1) for b in shaft)
    assert shaft[0]["centre"] == pytest.approx([15, 20], abs=0.05)
    assert found["base_z"] == 17.0  # the last band above the roof (the next took the roof)


def test_courtyards_are_the_outlines_cells_open_to_the_ground():
    (court,) = courtyards(SURFACE, TERRAIN, RING)
    assert court["area_m2"] == pytest.approx(100, abs=0.5)
    assert court["centre"] == pytest.approx([35, 20], abs=0.05)
    assert sorted([court["length_m"], court["width_m"]]) == pytest.approx([10, 10], abs=0.05)
    assert court["ground_z"] == 3.0 and court["rise_m"] == pytest.approx(0.2)
    # A stricter rise finds none; a too-large minimum, none.
    assert courtyards(SURFACE, TERRAIN, RING, rise_m=0.1) == []
    assert courtyards(SURFACE, TERRAIN, RING, min_area_m2=150) == []


def test_a_point_with_no_scan_near_it_is_refused():
    empty = HeightGrid(0.0, 10.0, RES, 5, 5, (None,) * 25)
    with pytest.raises(ValueError, match="no surface within search_m"):
        tower(empty, (1, 9))


def test_a_tower_is_found_anywhere_inside_its_buildings_outline():
    """A large building's tower can stand far from its middle: seeded inside the outline, the
    tower is the highest cell in it however far it is; a point search from the far end misses
    it."""
    found = tower(SURFACE, within=RING, band_m=2.0)
    assert found["top_z"] == 45.0 and found["bands"][0]["centre"] == pytest.approx([15, 20])
    far = tower(SURFACE, (48, 12), search_m=10)
    assert far["top_z"] < 20  # the roof, not the tower 33 m away
