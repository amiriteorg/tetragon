"""Revit's cased opening (Door - Opening): a door of door_type "opening", its frame and no leaf."""

import pytest
from pydantic import ValidationError

from tetragon.documentation import opening_schedule
from tetragon.models import Project
from tetragon.opening_layout import door_swings
from tetragon.properties import type_name


def with_opening(project_data, **changes):
    opening = {"kind": "door", "id": "opening", "storey": "ground", "host": "wall",
               "offset_mm": 3000, "width_mm": 900, "height_mm": 2100,
               "door_type": "opening", **changes}  # fmt: skip
    return dict(project_data, elements=[*project_data["elements"], opening])


def test_a_cased_opening_is_a_door_without_leaves(project_data):
    project = Project.model_validate(with_opening(project_data)).model_dump(mode="json")
    opening = next(e for e in project["elements"] if e["id"] == "opening")
    wall = next(e for e in project["elements"] if e["id"] == "wall")
    assert opening["door_type"] == "opening"
    assert door_swings(opening, wall) == []  # nothing swings in plan
    assert door_swings(dict(opening, door_type="panel"), wall)
    assert type_name(opening) == "Opening 900 x 2100 mm"
    assert type_name(dict(opening, door_type="panel")) == "900 x 2100 mm"
    for bad in ({"leaves": 2}, {"sidelight_width_mm": 400}, {"transom_height_mm": 300},
                {"arch_rise_mm": 300}, {"glazing_bars": {"vertical": [0.5]}}):  # fmt: skip
        with pytest.raises(ValidationError, match="cased opening"):
            Project.model_validate(with_opening(project_data, **bad))


def test_the_opening_schedule_lists_it_without_leaves(project_data):
    schedule = opening_schedule(Project.model_validate(with_opening(project_data)))
    row = next(r for r in schedule["openings"] if r["id"] == "opening")
    assert (row["leaf_count"], row["swing"], row["columns"]) == (0, None, [])
