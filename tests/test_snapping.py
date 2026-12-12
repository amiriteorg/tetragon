"""Snapping as Revit snaps: to wall faces' ends and corners, other elements' edges, the foot of
a perpendicular and a line's extension; Revit's snap overrides (SE, SM, SI, SN, SP, SO), Shift
for orthogonal and Tab through the snaps in reach."""

import pytest
from icon_system import broken

from tetragon import placing, ribbon, view_tools

# An L of 300 mm walls: along y = 0 to (6000, 0), then up to (6000, 4000).
SOUTH = {"id": "s", "start": [0, 0], "end": [6000, 0], "thickness_mm": 300}
EAST = {"id": "e", "start": [6000, 0], "end": [6000, 4000], "thickness_mm": 300}


def test_a_walls_faces_snap_at_their_ends_and_where_they_meet():
    # A face's end: the corner of the wall's rectangle.
    assert placing.snap((6005, 160), [SOUTH], 100) == ((6000.0, 150.0), "endpoint")
    # Where the two inner faces meet: the room's corner, not the centre lines' corner.
    assert placing.snap((5840, 160), [SOUTH, EAST], 100) == ((5850.0, 150.0), "intersection")
    # The centre lines' corner is still an end where the cursor is nearer it.
    assert placing.snap((5990, 20), [SOUTH, EAST], 100) == ((6000.0, 0.0), "endpoint")
    # Onto a face, at the increment along it, nearer than the centre line.
    assert placing.snap((2004, 130), [SOUTH], 100) == ((2000.0, 150.0), "on wall")
    assert placing.snap((2004, 40), [SOUTH], 100) == ((2000.0, 0.0), "on wall")
    # A wall without a thickness, or snapping without faces (Split), snaps by its centre line.
    assert placing.snap((6005, 120), [SOUTH], 200) == ((6000.0, 150.0), "endpoint")
    assert placing.snap((6005, 120), [SOUTH], 200, faces=False) == ((6000.0, 0.0), "endpoint")


def test_other_elements_edges_snap_at_their_corners_midpoints_and_along_them():
    column = {"kind": "column", "id": "c", "storey": "g", "position": [3000, 3000],
              "width_mm": 400, "depth_mm": 400, "profile": "rectangular"}  # fmt: skip
    floor = {"kind": "slab", "id": "f", "storey": "g",
             "outline": [[0, 0], [8000, 0], [8000, 6000], [0, 6000]]}  # fmt: skip
    upstairs = dict(column, id="u", storey="first")
    ceiling = dict(floor, kind="ceiling", id="k")
    others = placing.snap_outlines([column, floor, upstairs, ceiling], "g")
    assert len(others) == 2  # the column's and the floor's; not upstairs, nor the ceiling
    assert placing.snap((3210, 3190), [], 100, others=others) == ((3200.0, 3200.0), "endpoint")
    assert placing.snap((3030, 3190), [], 100, others=others) == ((3000.0, 3200.0), "midpoint")
    assert placing.snap((3104, 3170), [], 100, others=others) == ((3100.0, 3200.0), "nearest")
    assert placing.snap((7960, 2004), [], 100, others=others) == ((8000.0, 2000.0), "nearest")


def test_the_foot_of_a_perpendicular_from_the_last_point():
    slant = {"id": "w", "start": [0, 0], "end": [4000, 3000]}
    # From (0, 2500) square onto the slanted wall: its foot at (1200, 900), off any 15° line.
    point, what = placing.snap((1230, 870), [slant], 100, start=(0, 2500))
    assert (point, what) == ((1200.0, 900.0), "perpendicular")
    # Where a 15° direction meets the line, that comes first (Revit's alignment).
    across = {"start": [0, 4000], "end": [8000, 4000]}
    assert placing.snap((3016, 3990), [across], 100, start=(3000, 0)) == (
        (3000.0, 4000.0), "intersection"
    )  # fmt: skip


def test_a_lines_extension_past_its_end_and_where_a_direction_meets_it():
    wall = {"id": "w", "start": [0, 0], "end": [4000, 0]}
    assert placing.snap((5503, 40), [wall], 100) == ((5500.0, 0.0), "extension")
    # Too far past the end: the increment.
    assert placing.snap((4000 + placing.EXTENSION_MM + 500, 40), [wall], 100)[1] == "increment"
    # Plumb down from a point above, where it meets the extension: a wall's end aligned.
    point, what = placing.snap((5510, 30), [wall], 100, start=(5500, 3000))
    assert (point, what) == ((5500.0, 0.0), "intersection")
    # Split's snap leaves extensions out.
    assert placing.snap((5503, 40), [wall], 100, extend=False)[1] == "increment"


def test_snap_overrides_take_only_their_kind_in_three_times_the_reach():
    # Near a face's middle, an Endpoint override goes to the face's end 220 mm off.
    assert placing.snap((5780, 120), [SOUTH], 100, override="endpoint") == (
        (6000.0, 150.0), "endpoint"
    )  # fmt: skip
    assert placing.snap((3050, 260), [SOUTH], 100, override="midpoint") == (
        (3000.0, 150.0), "midpoint"
    )  # fmt: skip
    # Nearest: onto the line, though its midpoint is nearer than the reach.
    assert placing.snap((3004, 140), [SOUTH], 100, override="nearest") == (
        (3000.0, 150.0), "nearest"
    )  # fmt: skip
    # Nothing of that kind in reach: the point as picked, and no mark.
    assert placing.snap((2900, 2200), [SOUTH], 100, override="endpoint") == ((2900, 2200), "")
    # Snaps Off: the point as picked, even on a wall's end.
    assert placing.snap((6001.5, 0.5), [SOUTH], 100, override="off") == ((6001.5, 0.5), "")
    assert set(placing.SNAP_OVERRIDES) == {
        kind for kind in view_tools.SNAP_COMMANDS.values() if kind
    }  # fmt: skip


def test_shift_keeps_a_point_square_to_the_last_one():
    point, what = placing.snap((3012, 400), [], 100, start=(0, 0), ortho=True)
    assert (point, what) == ((3010.0, 0.0), "orthogonal")
    point, what = placing.snap((300, -2512), [], 100, start=(0, 0), ortho=True)
    assert (point, what) == ((0.0, -2510.0), "orthogonal")
    # On the square line, where it meets a wall; an end off that line doesn't take it.
    spine = {"id": "x", "start": [2000, -1000], "end": [2000, 3000]}  # its middle off the line
    assert placing.snap((2030, 300), [spine], 100, start=(0, 0), ortho=True) == (
        (2000.0, 0.0), "intersection"
    )  # fmt: skip
    near_end = {"id": "y", "start": [4000, 80], "end": [4000, 3000]}
    assert placing.snap((4010, 60), [near_end], 100, start=(0, 0), ortho=True)[0][1] == 0


def test_tab_steps_through_every_snap_in_reach_best_first():
    candidates = placing.snaps((5840, 160), [SOUTH, EAST], 100)
    assert candidates[0] == placing.snap((5840, 160), [SOUTH, EAST], 100)
    whats = [what for _, what in candidates]
    assert whats[0] == "intersection" and "on wall" in whats and whats[-1] == "increment"
    assert len({point for point, _ in candidates}) == len(candidates)  # each point once


def test_snap_marks_and_override_commands():
    assert view_tools.snap_glyph((0, 0), "perpendicular", 10)
    assert view_tools.snap_glyph((0, 0), "extension", 10)
    assert view_tools.snap_glyph((0, 0), "nearest", 10) == view_tools.snap_glyph(
        (0, 0), "on wall", 10
    )
    assert view_tools.snap_glyph((0, 0), "orthogonal", 10) == []
    keys = {command: keys for command, _, keys, _ in view_tools.SHORTCUTS}
    assert [keys[c] for c in view_tools.SNAP_COMMANDS] == [
        "S, E", "S, M", "S, I", "S, N", "S, P", "S, O", "S, S"
    ]  # fmt: skip
    assert all(ribbon.icon(c) != c for c in view_tools.SNAP_COMMANDS)
    assert broken([ribbon.icon(c) for c in view_tools.SNAP_COMMANDS]) == {}


@pytest.mark.parametrize("override", placing.SNAP_OVERRIDES)
def test_every_override_returns_a_point(override):
    point, _ = placing.snap((2000, 100), [SOUTH, EAST], 100, start=(0, 2000), override=override)
    assert len(point) == 2
