"""Revit's sections and elevations at an angle (tetragon.oblique)."""

import math

import pytest
from pydantic import ValidationError

from tetragon import oblique, placing
from tetragon.detailing import depth_of, view_frame
from tetragon.models import Project
from tetragon.view_tools import view_markers, view_point, view_spec


@pytest.fixture
def project(project_data):
    return Project.model_validate(project_data).model_dump(mode="json")


def close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def test_a_section_line_at_an_angle_cuts_along_it():
    # Drawn at 30° from (0, 0): it looks to the left of the line, the axis-y view turned 30°.
    end = (6000 * math.cos(math.radians(30)), 6000 * math.sin(math.radians(30)))
    axis, angle, position, sign = oblique.view_line((0, 0), end)
    assert (axis, sign) == ("y", -1) and angle == pytest.approx(30) and position == 0
    # Steeper than 45°: the x axis, turned the other way.
    axis, angle, _, sign = oblique.view_line((0, 0), (1000, 5000))
    assert axis == "x" and -45 < angle <= 45 and angle == pytest.approx(math.degrees(
        math.atan2(5000, 1000)) - 90, abs=1e-3)  # fmt: skip
    with pytest.raises(ValueError, match="a line"):
        oblique.view_line((0, 0), (0.5, 0))


def test_a_hand_drawn_wobble_stays_square_and_a_real_angle_doesnt(project):
    wobble = placing.section(project, (0, 2000), (6000, 2100))  # under 1°
    assert "angle_deg" not in wobble and wobble["position_mm"] == 2050
    turned = placing.section(project, (0, 0), (6000, 3464.1))  # 30°
    assert turned["angle_deg"] == pytest.approx(30, abs=1e-3)
    square = placing.section(project, (0, 0), (6000, 3464.1), square=True)
    assert "angle_deg" not in square
    Project.model_validate(dict(project, drawings=[turned]))


def test_an_oblique_view_looks_along_its_turned_axis_and_cuts_where_drawn(project):
    section = placing.section(project, (0, 1000), (6000, 1000 + 6000 * math.tan(math.radians(20))))
    spec = view_spec(section, project)
    # It looks north turned 20° toward the west: (-sin 20°, cos 20°, 0).
    assert close(spec["direction"], (-math.sin(math.radians(20)), math.cos(math.radians(20)), 0))
    normal, distance = spec["cut"]
    # The line's start lies on the cut plane (its position kept to 0.1 mm).
    assert abs(normal[0] * 0 + normal[1] * 1000 - distance) < 0.1
    assert spec["axis_direction"] == (0, 1, 0) and "crop" not in spec


def test_an_oblique_frame_round_trips_and_picks_on_its_plane():
    drawing = {"axis": "y", "direction": -1, "angle_deg": 25, "position_mm": 800}
    to2d, to3d = view_frame(drawing)
    point = to3d((1500, 2700), 800)
    assert close(to2d(point), (1500, 2700)) and depth_of(drawing, point) == pytest.approx(800)
    # A pick ray straight along the view meets the plane where it lies.
    look = (-math.sin(math.radians(25)), math.cos(math.radians(25)), 0)
    start = [point[0] - 5000 * look[0], point[1] - 5000 * look[1], point[2]]
    assert close(view_point(drawing, start, look), (1500, 2700), 1e-3)


def test_turned_drawing_and_project_turn_together():
    drawing = {"id": "s", "kind": "section", "axis": "y", "angle_deg": 30,
               "annotations": [{"id": "n", "kind": "note", "space": "model",
                                "points": [[1000, 0, 500]]},
                               {"id": "p", "kind": "note", "space": "paper",
                                "points": [[10, 10]]}]}  # fmt: skip
    turned = oblique.turned_drawing(drawing, -30)
    assert "angle_deg" not in turned
    assert close(turned["annotations"][0]["points"][0],
                 (1000 * math.cos(math.radians(30)), -500, 500), 1e-3)  # fmt: skip
    assert turned["annotations"][1]["points"] == [[10, 10]]  # paper points stay
    project = {"elements": [{"kind": "wall", "id": "w", "storey": "g", "start": [0, 0],
                             "end": [1000, 0], "thickness_mm": 200}],
               "drawings": [drawing], "grids": []}  # fmt: skip
    walls = oblique.turned_project(project, -30)["elements"]
    assert close(walls[0]["end"], (866.025, -500), 1e-3)


def test_an_oblique_sections_marker_runs_along_its_line():
    section = {"id": "s", "title": "S", "kind": "section", "axis": "y", "direction": -1,
               "position_mm": 0, "angle_deg": 30}  # fmt: skip
    (marker,) = view_markers({"drawings": [section]}, (0, -3000, 6000, 3000), 300)
    (ax, ay), (bx, by) = marker["line"]
    assert math.degrees(math.atan2(by - ay, bx - ax)) % 180 == pytest.approx(30, abs=1e-3)
    assert close(marker["look"], (-0.5, math.cos(math.radians(30))), 1e-3)


def test_only_sections_and_elevations_along_x_or_y_take_an_angle(project_data):
    plan = {"id": "p", "title": "P", "kind": "plan", "axis": "z", "angle_deg": 10}
    with pytest.raises(ValidationError, match="take an angle"):
        Project.model_validate({**project_data, "drawings": [plan]})
    section = {"id": "s", "title": "S", "kind": "section", "axis": "y", "angle_deg": 50}
    with pytest.raises(ValidationError):
        Project.model_validate({**project_data, "drawings": [section]})


def test_an_elevation_along_a_line_takes_its_angle(project):
    from tetragon.view_edits import created_view

    view = created_view(project, "elevation", line=[[0, -3000], [6000, 464.1]])  # 30°
    assert view["kind"] == "elevation" and view["angle_deg"] == pytest.approx(30, abs=1e-3)
    assert view["title"] == "Elevation 1 - a"
    square = created_view(project, "elevation", at=[3000, -5000])
    assert "angle_deg" not in square
    with pytest.raises(ValueError, match="takes no"):
        created_view(project, "elevation", line=[[0, 0], [1, 1]], at=[0, 0])


def test_a_plan_turns_on_its_sheet_and_nothing_else_does(project_data):
    """Drawing.rotation_deg: a plan's (and a site plan's) turn on its sheet, drawn as the axis
    view of the model turned by minus it; a section takes an angle, not a rotation."""
    from tetragon.oblique import angle_of, turned_drawing

    plan = {"id": "p", "title": "P", "kind": "plan", "axis": "z", "rotation_deg": 90}
    saved = Project.model_validate({**project_data, "drawings": [plan]})
    assert saved.drawings[0].rotation_deg == 90 and angle_of(plan) == 90
    assert (
        "rotation_deg"
        not in Project.model_validate(
            {**project_data, "drawings": [{**plan, "rotation_deg": 0}]}
        ).model_dump(mode="json")["drawings"][0]
    )
    section = {"id": "s", "title": "S", "kind": "section", "axis": "y", "rotation_deg": 90}
    with pytest.raises(ValidationError, match="Only plans turn"):
        Project.model_validate({**project_data, "drawings": [section]})
    turned = turned_drawing({**plan, "annotations": [
        {"id": "n", "kind": "note", "text": "x", "points": [[1000, 0, 0]]}]}, -90)  # fmt: skip
    assert "rotation_deg" not in turned and turned["view_turn_deg"] == -90
    assert turned["annotations"][0]["points"][0][:2] == pytest.approx([0, -1000])


def test_turning_a_plan_turns_its_crop_region_into_the_new_frame():
    from tetragon.properties import view_edited

    plan = {"id": "p", "title": "P", "kind": "plan", "axis": "z",
            "crop_region_mm": [0, 0, 4000, 2000], "crop_view": True}  # fmt: skip
    project = {"drawings": [plan], "elements": [], "storeys": [], "sheets": []}
    turned = view_edited(project, "p", "rotation", 90)
    assert turned["rotation_deg"] == 90
    # The 4000 x 2000 box turned -90: 2000 across, 4000 up, below the origin.
    assert turned["crop_region_mm"] == pytest.approx([0, -4000, 2000, 0])
    back = view_edited({**project, "drawings": [turned]}, "p", "rotation", 0)
    assert "rotation_deg" not in back and back["crop_region_mm"] == pytest.approx(
        [0, 0, 4000, 2000]
    )
    assert view_edited(project, "p", "rotation", 270)["rotation_deg"] == -90
    with pytest.raises(ValueError, match="Only plans turn"):
        view_edited({**project, "drawings": [{**plan, "kind": "section", "axis": "y"}]}, "p",
                    "rotation", 90)  # fmt: skip


def test_the_plans_properties_turn_it_on_its_sheet():
    from tetragon.properties import view_palette

    plan = {"id": "p", "title": "P", "kind": "plan", "axis": "z", "position_mm": 1200,
            "rotation_deg": 90}  # fmt: skip
    project = {"drawings": [plan], "elements": [], "sheets": [],
               "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]}  # fmt: skip
    rows = {r["key"]: r for _, group in view_palette(plan, project) for r in group}
    assert rows["rotation"]["label"] == "Rotation on Sheet" and rows["rotation"]["value"] == 90
    assert rows["rotation"]["editable"] and rows["rotation"]["spec"]["unit"] == "°"
    section = {"id": "s", "title": "S", "kind": "section", "axis": "y"}
    assert "rotation" not in {r["key"] for _, g in view_palette(section, project) for r in g}


def test_a_rotated_plans_live_view_turns_as_its_sheet_does(project):
    """The workbench's view of a rotated plan (view_spec): its camera turned about z by its
    rotation, as its sheet turns the model by minus it, still looking down; its crop region,
    measured in the turned frame, isn't applied live."""
    plan = {"id": "p", "title": "P", "kind": "plan", "axis": "z", "position_mm": 1200,
            "rotation_deg": 90, "crop_region_mm": [0, 0, 5000, 5000], "crop_view": True}  # fmt: skip
    spec = view_spec(plan, project)
    assert spec["rotation_deg"] == 90 and spec["direction"] == (0, 0, -1)
    assert "crop" not in spec and "crop_region" not in spec
    straight = view_spec({**plan, "rotation_deg": 0}, project)
    assert "rotation_deg" not in straight and straight["crop"] == (0, 0, 5000, 5000)
