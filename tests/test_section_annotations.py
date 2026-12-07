"""Annotating sections and elevations as Revit does: points picked in the view's own plane,
snapped to its levels and grids, saved as the model points the sheet projects."""

import pytest

from tetragon import placing, view_tools
from tetragon.detailing import view_frame
from tetragon.models import Drawing

# Section A-A of the QA block: along x at 7230, seeing y across and z up.
SECTION = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 7230,
           "direction": 1, "detail": "architectural", "annotations": []}  # fmt: skip
ELEVATION = {"id": "south", "title": "Street", "kind": "elevation", "axis": "y",
             "position_mm": -2000, "direction": -1, "detail": "architectural",
             "annotations": []}  # fmt: skip
PROJECT = {
    "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0},
                {"id": "f", "name": "1st floor", "elevation_mm": 3000,
                 "finished_floor_offset_mm": 50}],
    "grids": [{"id": "g1", "name": "1", "start": [0, 2000], "end": [16000, 2000]},
              {"id": "gA", "name": "A", "start": [4000, -1000], "end": [4000, 11000]}],
}  # fmt: skip


def test_a_pick_ray_meets_the_views_plane_at_its_position():
    # Looking along -x at the section: the ray from (9000, 2500, 1200) hits x = 7230 there.
    assert view_tools.view_point(SECTION, (9000, 2500, 1200), (-1, 0, 0)) == (2500, 1200)
    # The street elevation looks along +y from the street; its frame runs along +x.
    assert view_tools.view_point(ELEVATION, (3000, -9000, 800), (0, 1, 0)) == (
        view_frame(ELEVATION)[0]((3000, -2000, 800))
    )
    assert view_tools.view_point(SECTION, (9000, 2500, 1200), (0, 1, 0)) is None
    assert view_tools.in_section(SECTION) and not view_tools.in_section({"kind": "plan"})


def test_a_section_snaps_to_its_levels_grids_and_the_last_point():
    def snap(point, start=None):
        return view_tools.section_snap(point, SECTION, PROJECT, 100, start)

    # The 1st floor's level line is its finished floor: 3050.
    assert snap((5000, 3020)) == ((5000, 3050), "on level")
    # Grid 1 runs along x at y 2000: in the section it stands at 2000 across. Grid A runs
    # along y, square to the section's plane: not a line here.
    assert snap((2060, 1500)) == ((2000, 1500), "on grid")
    assert snap((1950, 30)) == ((2000, 0), "intersection")
    assert snap((5000, 1500)) == ((5000, 1500), "")
    # From a point on the ground's line, a click near the 1st floor's and near plumb above it
    # gives both: the dimension stands plumb between the levels.
    assert snap((5040, 3010), (5000, 0)) == ((5000, 3050), "on level")
    assert snap((5040, 1800), (5000, 0)) == ((5000, 1800), "vertical")
    assert snap((7000, 60), (5000, 1500)) == ((7000, 0), "on level")
    assert snap((7000, 1530), (5000, 1500)) == ((7000, 1500), "horizontal")


def test_annotations_placed_in_a_section_are_model_points_on_its_plane():
    drawing = placing.dimension(SECTION, (5000, 0), (5000, 3050), 7230)
    drawing = placing.note(drawing, (6000, 1500), "Insulated floor", 7230, leader=[(5000, 1000)])
    drawing = placing.detail_line(drawing, [(1000, 0), (1000, 2000)], "medium", 7230)
    drawing = placing.region(drawing, [(0, 0), (800, 0), (800, 400)], z=7230)
    dimension, note, line, region = drawing["annotations"]
    assert dimension["points"] == [[7230, 5000, 0], [7230, 5000, 3050]]
    assert note["points"] == [[7230, 6000, 1500]] and note["leader"] == [[7230, 5000, 1000]]
    assert line["points"] == [[7230, 1000, 0], [7230, 1000, 2000]]
    assert region["points"][2] == [7230, 800, 400]
    # A string's next reference, picked in the view, squared onto its line.
    at = placing.in_view(drawing, (5030, 6100), 7230)
    longer = placing.dimension_added(drawing, dimension["id"], at)
    assert longer["annotations"][0]["points"][-1] == [7230, 5000, 6100]
    # The section takes them all; its sheet projects them back onto the view.
    saved = Drawing.model_validate(longer).model_dump(mode="json")
    to2d = view_frame(saved)[0]
    assert [to2d(p) for p in saved["annotations"][0]["points"]] == [
        (5000, 0), (5000, 3050), (5000, 6100)
    ]  # fmt: skip
    # The street elevation, seen from the street (-y), runs along +x, as its sheet draws it.
    street = placing.dimension(ELEVATION, (1000, 0), (3000, 0), -2000)
    assert street["annotations"][0]["points"] == [[1000, -2000, 0], [3000, -2000, 0]]


def test_a_plan_places_annotations_as_it_always_has():
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "annotations": []}
    drawing = placing.dimension(plan, (0, 0), (4000, 0))
    assert drawing["annotations"][0]["points"] == [[0, 0, 0], [4000, 0, 0]]
    assert placing.in_view(plan, (10, 20), 1200) == [10, 20, 1200]
    with pytest.raises(ValueError, match="two different points"):
        placing.dimension(SECTION, (5000, 0), (5000, 0.5), 7230)


def test_a_click_in_a_section_selects_its_annotations_and_move_shifts_them_in_its_plane():
    drawing = placing.dimension(SECTION, (5000, 0), (5000, 3050), 7230)
    drawing = placing.note(drawing, (6000, 1500), "Insulated floor", 7230)
    drawing = placing.region(drawing, [(0, 0), (800, 0), (800, 400), (0, 400)], z=7230)
    dimension, note, region = drawing["annotations"]
    # Picked in the view's frame: on the dimension's line, on the note's text, inside the region.
    assert view_tools.annotation_at(drawing, (5010, 2000), 50)["id"] == dimension["id"]
    x0, y0, x1, y1 = view_tools.text_box(note, drawing)
    assert (x0, y1 - 0.75 * 3 * 100) == pytest.approx((6000, 1500))  # its first line's baseline
    assert view_tools.annotation_at(drawing, ((x0 + x1) / 2, (y0 + y1) / 2), 50)["id"] == note["id"]
    assert view_tools.annotation_at(drawing, (400, 200), 50) is None
    assert view_tools.region_at(drawing, (400, 200))["id"] == region["id"]
    assert view_tools.annotation_lines(dimension, drawing) == [[(5000, 0), (5000, 3050)]]
    # Move (MV) 500 across and 100 up the view: the model points move in the section's plane.
    moved = view_tools.annotation_moved(dimension, 500, 100, drawing)
    assert moved["points"] == [[7230, 5500, 100], [7230, 5500, 3150]]
    copied = view_tools.annotation_copied(drawing, region, -200, 0)
    assert copied["id"] == "filled_region_2" and copied["points"][0] == [7230, -200, 0]
    # A plan's, without its view, as they always moved.
    assert view_tools.annotation_moved({"points": [[1, 2, 3]]}, 10, 20)["points"] == [[11, 22, 3]]
