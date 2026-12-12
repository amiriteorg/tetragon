"""A section's ground, poché and hatches by material: the pure parts. The drawn sheet is
tested natively in test_freecad.py."""

import math

from tetragon.architectural_drawings import section_material
from tetragon.sheet_annotations import earth_band, hatch_lines, runs_along, stipple

SQUARE = [(0, 0), (10, 0), (10, 10), (0, 10)]


def test_hatch_lines_run_along_any_direction_and_leave_holes_out():
    level = hatch_lines([SQUARE], 2, (1, 0))
    assert len(level) == 5 and all(a[1] == b[1] and abs(b[0] - a[0]) == 10 for a, b in level)
    # Along the long side of a sloping cut: parallel to it.
    grain = hatch_lines([SQUARE], 1, (1, 1))
    assert grain and all(abs((b[1] - a[1]) - (b[0] - a[0])) < 1e-9 for a, b in grain)
    hole = [(4, 4), (6, 4), (6, 6), (4, 6)]
    through = hatch_lines([SQUARE, hole], 2, (1, 0))
    assert sum(1 for a, b in through if a[1] == 5) == 2  # the row at y 5 broken by the hole


def test_stipple_dots_concrete_inside_its_outline_only():
    hole = [(2, 2), (8, 2), (8, 8), (2, 8)]
    dots = stipple([SQUARE, hole], 1.0)
    assert dots and all(0 < x < 10 and 0 < y < 10 for x, y in dots)
    assert not [p for p in dots if 2 < p[0] < 8 and 2 < p[1] < 8]


def test_the_earth_runs_under_grade_and_leaves_room_for_a_basement():
    # A band 10 deep from x 0 to 100 at grade y 50; a basement from x 30 to 60, 8 down.
    rings = earth_band((0, 100), 50, 10, [(30, 60, 58), (90, 120, 50)])
    assert rings[0] == [(0, 50), (100, 50), (100, 60), (0, 60)]
    assert rings[1:] == [[(30, 50), (60, 50), (60, 58), (30, 58)]]  # the flush one leaves none
    # Runs: a building's walls and floor that meet are one run; a garden wall apart is another.
    assert runs_along([(30, 31, 50), (31, 59, 52), (59, 60, 50), (10, 11, 50)]) == [
        (10, 11, 50), (30, 60, 52)
    ]  # fmt: skip


def test_a_cut_is_hatched_by_its_material():
    assert section_material("wall", "Unspecified") == "masonry"
    assert section_material("slab", "") == "concrete"
    assert section_material("stair", "Timber stair - design") == "timber"
    assert section_material("roof", "Slate") == "timber"
    assert section_material("roof", "Concrete deck") == "concrete"
    assert section_material("column", "Timber post") == "timber"


def test_timber_grain_runs_along_each_leg_of_a_roofs_ridge():
    """A roof's cut over its ridge is one bent band: each leg's grain runs along that leg."""
    from tetragon.sheet_annotations import grain

    ridge = [(0, 0), (50, -50), (100, 0), (95, 0), (50, -45), (5, 0)]
    angles = set()
    for a, b in grain([ridge], 0.8):
        angle = round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180)
        assert angle in (45, 135), (a, b)
        angles.add(angle)
    assert angles == {45, 135}
