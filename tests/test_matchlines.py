"""Revit's Matchlines between dependent views (tetragon.matchlines)."""

from xml.etree import ElementTree

import pytest
from pydantic import ValidationError

from tetragon import matchlines, scope_boxes
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
PLAN = {"id": "plan", "title": "Level 0", "kind": "plan", "axis": "z", "position_mm": 1200,
        "detail": "architectural"}  # fmt: skip


def dependent(project, crop):
    view = scope_boxes.dependent_duplicated(project, "plan")
    return {**view, "crop_view": True, "crop_region_mm": crop}


def project_with(*crops):
    data = {"id": "p", "name": "P", "storeys": STOREYS, "elements": [], "drawings": [PLAN]}
    for crop in crops:
        data["drawings"].append(dependent(data, crop))
    return data


def test_two_parts_side_by_side_meet_at_a_matchline_across_their_overlap():
    data = project_with([0, 0, 10500, 8000], [9500, -1000, 20000, 7000])
    parent, (line,) = matchlines.placed(data, "plan")
    # Across the middle of their 1000 overlap, x 10000, from y 0 to 7000 (their shared run).
    assert line["points"] == [[10000.0, 0.0, 1200.0], [10000.0, 7000.0, 1200.0]]
    west, east = data["drawings"][1]["id"], data["drawings"][2]["id"]
    assert line["matched_views"] == [west, east]  # west on its left, looking north
    Project.model_validate({**data, "drawings": [parent, *data["drawings"][1:]]})


def test_parts_one_above_the_other_meet_at_a_level_line_and_replace_the_old_lines():
    data = project_with([0, 0, 10000, 6000], [0, 6000, 10000, 12000])
    parent, (line,) = matchlines.placed(data, "plan")
    assert line["points"] == [[10000.0, 6000.0, 1200.0], [0.0, 6000.0, 1200.0]]
    south, north = data["drawings"][1]["id"], data["drawings"][2]["id"]
    assert line["matched_views"] == [south, north]  # south on its left, looking west
    again, _ = matchlines.placed({**data, "drawings": [parent, *data["drawings"][1:]]}, "plan")
    assert [a["id"] for a in again["annotations"]] == ["matchline_1"]


def test_matchlines_need_parts_that_meet():
    with pytest.raises(ValueError, match="fewer than two"):
        matchlines.placed(project_with([0, 0, 5000, 5000]), "plan")
    with pytest.raises(ValueError, match="meet along a side"):
        matchlines.placed(project_with([0, 0, 5000, 5000], [9000, 9000, 15000, 15000]), "plan")
    data = project_with([0, 0, 10000, 6000], [9000, 0, 20000, 6000])
    with pytest.raises(ValueError, match="dependent"):
        matchlines.placed(data, data["drawings"][1]["id"])
    line = {"id": "m", "kind": "matchline", "points": [[0, 0, 0], [0, 1000, 0]],
            "matched_views": ["nope", "plan"]}  # fmt: skip
    with pytest.raises(ValidationError, match="unknown views"):
        Project.model_validate({**data, "drawings": [{**PLAN, "annotations": [line]}]})
    with pytest.raises(ValidationError, match="divides"):
        Project.model_validate({**data, "drawings": [{**PLAN, "annotations": [
            {**line, "matched_views": ["plan"]}]}]})  # fmt: skip


def test_each_side_says_the_sheet_the_other_part_is_on():
    data = project_with([0, 0, 10500, 8000], [9500, -1000, 20000, 7000])
    east = data["drawings"][2]
    data["drawings"][2] = {**east, "sheet_number": "A-102"}
    parent, (line,) = matchlines.placed(data, "plan")
    svg = matchlines.svg(line, [(100, 80), (100, 10)], data)
    texts = {t.get("class"): t.text for t in ElementTree.fromstring(svg).iter("text")}
    assert texts["matchline-left"] == "SEE A-102"  # the west part's side names the east one
    assert texts["matchline-right"] == "SEE Level 0 - Dependent 1"
    assert texts["matchline-title"] == "MATCH LINE"


def test_the_service_places_them_and_dependents_show_them(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    data = project_with([0, 0, 10500, 8000], [9500, -1000, 20000, 7000])
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(data))
    result = service.place_matchlines("p", 0, "plan")
    assert [m["id"] for m in result["matchlines"]] == ["matchline_1"]
    saved = service.workspace.load("p").model_dump(mode="json")
    for view in saved["drawings"]:  # the parent and, following it, its dependents
        assert [a["kind"] for a in view.get("annotations", [])] == ["matchline"], view["id"]
