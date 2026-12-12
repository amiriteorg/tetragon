"""Revit's room Color Fill (tetragon.color_fill, the color scheme fields)."""

import re

import pytest

from tetragon import color_fill, properties
from tetragon.models import Project


def room(id, name, x, department="", storey="ground"):
    return {"id": id, "name": name, "storey": storey, "department": department,
            "outline": [[x, 0], [x + 4000, 0], [x + 4000, 3000], [x, 3000]]}  # fmt: skip


ROOMS = [
    room("r1", "Kitchen", 0, "Flat A"),
    room("r2", "living room", 4000, "Flat A"),
    room("r3", "Kitchen", 8000, "Flat B"),
    room("r4", "Bath", 12000),
]


def test_a_value_takes_one_colour_across_the_project_in_value_order():
    by_name = color_fill.colors({"rooms": ROOMS}, "name")
    assert list(by_name) == ["Bath", "Kitchen", "living room"]  # case-insensitive order
    assert by_name["Bath"] == color_fill.PALETTE[0] and len(set(by_name.values())) == 3
    by_department = color_fill.colors({"rooms": ROOMS}, "department")
    assert list(by_department) == ["(none)", "Flat A", "Flat B"]
    many = [room(f"r{i}", f"Room {i:02}", 4000 * i) for i in range(14)]
    assert color_fill.colors({"rooms": many}, "name")["Room 12"] == color_fill.PALETTE[0]


def test_the_legend_lists_the_views_values_with_their_areas():
    palette = color_fill.colors({"rooms": ROOMS}, "name")
    rows = color_fill.legend(ROOMS[:3], "name", palette)
    assert rows == [
        ("Kitchen", palette["Kitchen"], 24.0),
        ("living room", palette["living room"], 12.0),
    ]
    svg = color_fill.legend_svg(rows, "name", 16, 18)
    assert re.findall(r">([^<]*)</text>", svg) == [
        "Room use", "Kitchen  24.0 m²", "living room  12.0 m²",
    ]  # fmt: skip
    dept_palette = color_fill.colors({"rooms": ROOMS}, "department")
    dept_svg = color_fill.legend_svg(
        color_fill.legend(ROOMS[:3], "department", dept_palette), "department", 16, 18
    )
    assert re.findall(r">([^<]*)</text>", dept_svg) == [
        "Department", "Flat A  24.0 m²", "Flat B  12.0 m²",
    ]  # fmt: skip
    assert svg.count("<rect") == 2 and color_fill.legend_svg([], "name", 16, 18) == ""


def test_a_plan_takes_a_color_scheme_and_a_room_its_department(project_data):
    project_data["rooms"] = [dict(ROOMS[0], storey=project_data["storeys"][0]["id"]),
                             dict(ROOMS[3], storey=project_data["storeys"][0]["id"])]  # fmt: skip
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
            "detail": "architectural"}  # fmt: skip
    project_data["drawings"] = [dict(plan, color_scheme="department"),
                                {"id": "aa", "title": "A-A", "kind": "section", "axis": "x",
                                 "position_mm": 0}]  # fmt: skip
    data = Project.model_validate(project_data).model_dump(mode="json")
    assert data["rooms"][0]["department"] == "Flat A" and "department" not in data["rooms"][1]
    assert data["drawings"][0]["color_scheme"] == "department"
    assert "color_scheme" not in data["drawings"][1]
    with pytest.raises(ValueError):
        Project.model_validate(dict(project_data, drawings=[dict(plan, color_scheme="area")]))
    # Revit's Properties: a floor plan's Color Scheme, <none> clearing it.
    rows = {r["key"]: r for _, group in properties.view_palette(data["drawings"][0], data)
            for r in group}  # fmt: skip
    assert rows["color_scheme"]["value"] == "department" and rows["color_scheme"]["editable"]
    assert rows["color_scheme"]["spec"]["labels"] == ["<none>", "Name", "Department"]
    named = properties.view_edited(data, "plan", "color_scheme", "name")
    assert named["color_scheme"] == "name"
    cleared = properties.view_edited(dict(data, drawings=[named, data["drawings"][1]]), "plan",
                                     "color_scheme", "none")  # fmt: skip
    assert "color_scheme" not in cleared
    section = {r["key"] for _, group in properties.view_palette(data["drawings"][1], data)
               for r in group}  # fmt: skip
    assert "color_scheme" not in section
    with pytest.raises(ValueError, match="color scheme"):
        properties.view_edited(data, "aa", "color_scheme", "name")
