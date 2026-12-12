"""Revit's Top Constraint for walls: top_storey and top_offset_mm set the height."""

import pytest
from pydantic import ValidationError

from tetragon import placing, properties
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
           {"id": "f", "name": "First", "elevation_mm": 3200, "height_mm": 3000},
           {"id": "s", "name": "Second", "elevation_mm": 6400, "height_mm": 3000}]  # fmt: skip
WALL = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [5000, 0],
        "height_mm": 2500, "top_storey": "f", "top_offset_mm": -200}  # fmt: skip


def project(**wall):
    return {"id": "t", "name": "T", "storeys": STOREYS, "elements": [{**WALL, **wall}]}


def height(data):
    return Project.model_validate(data).model_dump(mode="json")["elements"][0]["height_mm"]


def test_the_wall_reaches_its_top_level_plus_its_offset_and_follows_it():
    assert height(project()) == 3000
    moved = project()
    moved["storeys"] = [STOREYS[0], {**STOREYS[1], "elevation_mm": 3500}, STOREYS[2]]
    assert height(moved) == 3300  # the level moved up: the wall with it
    assert height(project(base_mm=300)) == 2700
    unconnected = {k: v for k, v in WALL.items() if not k.startswith("top_")}
    assert height({**project(), "elements": [unconnected]}) == 2500
    with pytest.raises(ValidationError, match="not above its base"):
        Project.model_validate(project(top_storey="g"))
    with pytest.raises(ValidationError, match="unknown top constraint"):
        Project.model_validate(project(top_storey="roof"))


def test_the_palette_offers_unconnected_or_a_level_above():
    from tetragon.library import family_schema

    schemas = {"wall": family_schema("wall")}
    rows = {r["key"]: r for _, group in properties.palette([WALL], schemas, STOREYS)
            for r in group}  # fmt: skip
    top = rows["top_storey"]
    assert top["label"] == "Top Constraint" and top["value"] == "f"
    assert top["spec"]["values"] == ["", "f", "s"]
    assert top["spec"]["labels"] == ["Unconnected", "First", "Second"]
    assert rows["height_mm"]["editable"] is False  # it follows its top level
    (record,) = properties.edited([WALL], "top_storey", "")
    assert "top_storey" not in record and "top_offset_mm" not in record
    (record,) = properties.edited([WALL], "top_storey", "s")
    assert height({**project(), "elements": [record]}) == 6200


def test_pasted_up_a_level_its_top_moves_up_one_too():
    data = Project.model_validate(project()).model_dump(mode="json")
    (copy,), skipped = placing.pasted_to_levels(data, ["w"], ["f"])
    assert not skipped and copy["storey"] == "f" and copy["top_storey"] == "s"
    (top,), _ = placing.pasted_to_levels(data, ["w"], ["s"])
    assert "top_storey" not in top  # no level above the second: Unconnected
