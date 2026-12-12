"""Revit's Scope Boxes and Dependent Views (tetragon.scope_boxes)."""

import pytest
from pydantic import ValidationError

from tetragon import scope_boxes
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
PLAN = {"id": "plan", "title": "Level 0", "kind": "plan", "axis": "z", "position_mm": 1200,
        "scale": 100, "detail": "architectural"}  # fmt: skip
SECTION = {"id": "sec", "title": "Section A", "kind": "section", "axis": "x", "direction": 1,
           "position_mm": 2000}  # fmt: skip
BOX = {"name": "East wing", "min_mm": [10000, 0], "max_mm": [20000, 8000], "bottom_mm": -500,
       "top_mm": 12000}  # fmt: skip


def data(**extra):
    return {"id": "p", "name": "P", "storeys": STOREYS, "elements": [],
            "drawings": [PLAN, SECTION], **extra}  # fmt: skip


def test_a_box_crops_a_plan_to_its_plan_and_a_section_across_and_up():
    boxes, views, box = scope_boxes.box_set(data(), BOX)
    assert box["id"] == "scope_box_1" and views == []
    project = data(scope_boxes=boxes)
    plan, section = scope_boxes.box_assigned(project, ["plan", "sec"], box["id"])
    assert plan["crop_region_mm"] == [10000, 0, 20000, 8000] and plan["crop_view"]
    # A section along x sees y across and z up.
    assert section["crop_region_mm"] == [0, -500, 8000, 12000]
    Project.model_validate({**project, "drawings": [plan, section]})


def test_changing_a_box_crops_its_views_again_and_deleting_it_keeps_their_crop():
    boxes, _, box = scope_boxes.box_set(data(), BOX)
    project = data(scope_boxes=boxes)
    views = scope_boxes.box_assigned(project, ["plan"], box["id"])
    project = {**project, "drawings": [views[0], SECTION]}
    boxes, views, _ = scope_boxes.box_set(project, {**box, "max_mm": [25000, 9000]})
    assert [v["crop_region_mm"] for v in views] == [[10000, 0, 25000, 9000]]
    project = {**project, "scope_boxes": boxes, "drawings": [views[0], SECTION]}
    boxes, freed = scope_boxes.box_removed(project, box["id"])
    assert boxes == [] and "scope_box" not in freed[0] and freed[0]["crop_view"]
    with pytest.raises(ValueError, match="no scope box"):
        scope_boxes.box_removed(project, "scope_box_9")


def test_a_box_and_its_views_are_checked():
    with pytest.raises(ValidationError, match="100 mm each way"):
        scope_boxes.box_set(data(), {**BOX, "max_mm": [10050, 8000]})
    boxes, _, box = scope_boxes.box_set(data(), BOX)
    with pytest.raises(ValueError, match="already a scope box named"):
        scope_boxes.box_set(data(scope_boxes=boxes), {**BOX})
    with pytest.raises(ValidationError, match="unknown scope box"):
        Project.model_validate(data(drawings=[{**PLAN, "scope_box": "nope", "crop_view": True,
                                               "crop_region_mm": [0, 0, 1000, 1000]}]))  # fmt: skip
    with pytest.raises(ValidationError, match="cropped to it"):
        Project.model_validate(data(scope_boxes=boxes, drawings=[{**PLAN, "scope_box": box["id"]}]))
    turned = {**SECTION, "kind": "elevation", "angle_deg": 30}
    with pytest.raises(ValueError, match="turned"):
        scope_boxes.box_crop(turned, box)


def test_a_dependent_shows_its_parent_and_keeps_its_own_name_sheet_and_crop():
    dependent = scope_boxes.dependent_duplicated(data(), "plan")
    assert dependent["title"] == "Level 0 - Dependent 1" and dependent["dependent_of"] == "plan"
    dependent = {**dependent, "crop_view": True, "crop_region_mm": [0, 0, 5000, 5000],
                 "sheet_number": "A-101"}  # fmt: skip
    drawings = [PLAN, SECTION, dependent]
    Project.model_validate(data(drawings=drawings))
    parent = {
        **PLAN,
        "scale": 50,
        "annotations": [{"id": "n", "kind": "note", "text": "Bath", "points": [[100, 100, 1200]]}],
    }
    (followed,) = scope_boxes.dependents_following(drawings, [parent])
    assert followed["scale"] == 50 and followed["annotations"] == parent["annotations"]
    assert followed["crop_region_mm"] == [0, 0, 5000, 5000] and followed["sheet_number"] == "A-101"
    assert followed["title"] == "Level 0 - Dependent 1"
    with pytest.raises(ValueError, match="duplicate its parent"):
        scope_boxes.dependent_duplicated(data(drawings=drawings), dependent["id"])
    with pytest.raises(ValidationError, match="no view of its kind"):
        Project.model_validate(data(drawings=[PLAN, {**dependent, "dependent_of": "sec"}]))


def test_the_service_saves_boxes_assigns_them_and_deleting_a_parent_takes_its_dependents(
    tmp_path,
):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(data()))
    _, box_id = service.set_scope_box("p", 0, BOX)
    service.assign_scope_box("p", 1, ["plan"], box_id)
    made = service.duplicate_dependent("p", 2, "plan", box_id)
    saved = service.workspace.load("p").model_dump(mode="json")
    dependent = next(d for d in saved["drawings"] if d["id"] == made["view_id"])
    assert dependent["scope_box"] == box_id and dependent["dependent_of"] == "plan"
    # A change saved to the parent, even as a raw batch, carries to its dependent.
    plan = next(d for d in saved["drawings"] if d["id"] == "plan")
    service.apply("p", 3, drawings=[{**plan, "scale": 50}])
    saved = service.workspace.load("p").model_dump(mode="json")
    dependent = next(d for d in saved["drawings"] if d["id"] == made["view_id"])
    assert dependent["scale"] == 50 and dependent["scope_box"] == box_id
    service.apply("p", 4, remove_drawings=["plan"])
    saved = service.workspace.load("p").model_dump(mode="json")
    assert [d["id"] for d in saved["drawings"]] == ["sec"]


def test_properties_put_a_view_on_a_box_and_show_its_dependency():
    from tetragon.properties import view_edited, view_palette

    boxes, _, box = scope_boxes.box_set(data(), BOX)
    dependent = scope_boxes.dependent_duplicated(data(), "plan")
    project = data(scope_boxes=boxes, drawings=[PLAN, SECTION, dependent])
    rows = {r["key"]: r for _, group in view_palette(dependent, project) for r in group}
    assert rows["scope_box"]["spec"]["labels"] == ["None", "East wing"]
    assert rows["dependent_of"]["value"] == "Dependent on Level 0"
    on_box = view_edited(project, dependent["id"], "scope_box", box["id"])
    assert on_box["crop_region_mm"] == [10000, 0, 20000, 8000] and on_box["scope_box"] == box["id"]
    off = view_edited({**project, "drawings": [PLAN, SECTION, on_box]}, dependent["id"],
                      "scope_box", "")  # fmt: skip
    assert "scope_box" not in off and off["crop_view"]
