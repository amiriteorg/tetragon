"""Revit's view filters (models.ViewFilter, Drawing.filters, tetragon.view_graphics)."""

import pytest
from pydantic import ValidationError

from tetragon.models import Project
from tetragon.view_graphics import filter_ids, filter_set, filtered, graphics_set, live_ids, matches


def project(project_data):
    walls = project_data["elements"]
    wall = next(e for e in walls if e["kind"] == "wall")
    brick = {
        **wall,
        "id": "brick",
        "material": "Red brick",
        "start": [0, 5000],
        "end": [4000, 5000],
    }
    thick = {**wall, "id": "thick", "thickness_mm": 600, "start": [0, 9000], "end": [4000, 9000]}
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200}
    data = {**project_data, "elements": [*walls, brick, thick], "drawings": [plan]}
    return Project.model_validate(data).model_dump(mode="json")


def test_rules_match_by_field_type_and_level(project_data):
    data = project(project_data)
    brick = next(e for e in data["elements"] if e["id"] == "brick")
    rule = {"parameter": "material", "operator": "contains", "value": "BRICK"}
    assert matches({"categories": ["wall"], "rules": [rule]}, brick, data)
    assert not matches({"categories": ["door"], "rules": [rule]}, brick, data)
    level = data["storeys"][0]["name"]
    assert matches(
        {
            "categories": [],
            "rules": [
                {"parameter": "level", "operator": "equals", "value": level},
                {"parameter": "thickness_mm", "operator": "greater", "value": 100},
            ],
        },
        brick,
        data,
    )
    assert not matches(
        {
            "categories": [],
            "rules": [{"parameter": "thickness_mm", "operator": "greater", "value": "abc"}],
        },
        brick,
        data,
    )
    assert matches(
        {
            "categories": [],
            "rules": [{"parameter": "nonexistent", "operator": "not_equals", "value": "x"}],
        },
        brick,
        data,
    )


def test_a_view_hides_or_halftones_what_its_filters_match(project_data):
    data = project(project_data)
    filters, _, brick_id = filter_set(data, None, "Brick walls", ["wall"],
                                      [{"parameter": "material", "operator": "contains",
                                        "value": "brick"}])  # fmt: skip
    data["view_filters"] = filters
    filters, _, thick_id = filter_set(data, None, "Thick", [],
                                      [{"parameter": "thickness_mm", "operator": "greater",
                                        "value": 500}])  # fmt: skip
    data["view_filters"] = filters
    drawing = data["drawings"][0]
    drawing = graphics_set(
        data,
        drawing["id"],
        filters=[{"filter": brick_id, "visible": False}, {"filter": thick_id, "halftone": True}],
    )
    data["drawings"] = [drawing, *data["drawings"][1:]]
    Project.model_validate(data)
    assert filter_ids(drawing, data) == ({"brick"}, {"thick"})
    hidden, halftone = live_ids(drawing, data)
    assert "brick" in hidden and "thick" in halftone
    selected = {e["id"]: object() for e in data["elements"]}
    kept, styles = filtered(selected, None, drawing, data)
    assert "brick" not in kept and styles["thick"] == "halftone"
    with pytest.raises(ValueError, match="No view filters"):
        graphics_set(data, drawing["id"], filters=[{"filter": "nope"}])
    # Removed, the filter leaves the views that used it.
    filters, views, _ = filter_set(data, brick_id, remove=True)
    assert [f["id"] for f in filters] == [thick_id]
    assert [u["filter"] for u in views[0]["filters"]] == [thick_id]


def test_a_filter_names_known_categories_and_has_rules(project_data):
    bad = {"id": "vf", "name": "X", "categories": ["spaceship"],
           "rules": [{"parameter": "material", "operator": "equals", "value": "x"}]}  # fmt: skip
    with pytest.raises(ValidationError, match="Unknown categories"):
        Project.model_validate({**project_data, "view_filters": [bad]})
    with pytest.raises(ValueError, match="needs a name and at least one rule"):
        filter_set(project_data, None, "Empty", [], [])
