"""Revit's architectural columns: a rectangular or round shaft on its level, placed by a click,
scheduled, taken off and moved, turned and mirrored as Revit does."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing, properties, ribbon, schedules, view_tools
from tetragon.element_fields import INSTANCE_FIELDS
from tetragon.live import CATEGORIES, SINGULAR
from tetragon.models import Project


def project(*elements):
    return Project.model_validate(
        {"id": "c", "name": "Columns",
         "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
                     {"id": "f", "name": "1st floor", "elevation_mm": 3000, "height_mm": 2800}],
         "elements": list(elements)}
    ).model_dump(mode="json")  # fmt: skip


def test_a_column_is_rectangular_or_round_and_a_round_ones_depth_is_its_width():
    data = project(
        {"kind": "column", "id": "c1", "storey": "g", "position": [1000, 1000]},
        {"kind": "column", "id": "c2", "storey": "g", "position": [4000, 1000],
         "profile": "round", "width_mm": 450},
    )  # fmt: skip
    square, round_ = data["elements"]
    assert (square["profile"], square["width_mm"], square["depth_mm"]) == ("rectangular", 300, 300)
    assert square["height_mm"] == 3000 and square["material"] == "Concrete"
    assert round_["depth_mm"] == 450
    with pytest.raises(ValidationError, match="round column"):
        project({"kind": "column", "id": "c", "storey": "g", "position": [0, 0],
                 "profile": "round", "width_mm": 450, "depth_mm": 300})  # fmt: skip
    assert CATEGORIES["column"] == "Columns" and SINGULAR["column"] == "Column"
    # Revit's column: its type the profile, size and material; its place and height its own.
    assert INSTANCE_FIELDS["column"] >= {"position", "rotation_deg", "base_mm", "height_mm"}


def test_the_column_tool_places_a_type_where_clicked_and_space_turns_it():
    names = [name for name, _, _ in placing.built_in_types("column")]
    assert names == [
        "Rectangular Column - 300 x 300 mm", "Rectangular Column - 450 x 450 mm",
        "Round Column - 300 mm", "Round Column - 450 mm",
    ]  # fmt: skip
    template = placing.built_in_record("column", "builtin:Rectangular Column - 450 x 450 mm")
    record = placing.column([], "g", (2000.0004, 1000), template, 2800, 90)
    assert record == {
        "kind": "column", "id": "column_1", "storey": "g", "profile": "rectangular",
        "width_mm": 450.0, "depth_mm": 450.0, "height_mm": 2800.0, "material": "Concrete",
        "position": [2000.0, 1000.0], "rotation_deg": 90.0,
    }  # fmt: skip
    assert placing.column([record], "g", (0, 0))["id"] == "column_2"
    # Its outline in plan, as the tool's preview and Paste draw it: turned 30°, a rectangle.
    wide = dict(record, width_mm=600, depth_mm=300, rotation_deg=30)
    corners = placing.column_outline(wide)
    assert len(corners) == 4 and math.dist(corners[0], corners[1]) == pytest.approx(600)
    assert math.degrees(math.atan2(corners[1][1] - corners[0][1],
                                   corners[1][0] - corners[0][0])) == pytest.approx(30)  # fmt: skip
    circle = placing.column_outline(dict(record, profile="round"))
    assert len(circle) == 24 and all(
        math.dist(p, (2000, 1000)) == pytest.approx(225) for p in circle
    )
    assert placing.plan_outlines([record], ["column_1"]) == [
        [*placing.column_outline(record), placing.column_outline(record)[0]]
    ]  # fmt: skip


def test_columns_move_turn_and_mirror_as_revit_does():
    record = placing.column([], "g", (1000, 0))
    assert placing.moved(record, 500, 200)["position"] == [1500, 200]
    (turned,) = placing.rotated_all([record], ["column_1"], (0, 0), 90)
    assert turned["position"] == [0, 1000] and turned["rotation_deg"] == 90
    (mirrored,) = placing.mirrored_all([dict(record, rotation_deg=20)], ["column_1"], (0, 0),
                                       (0, 1), copy=False)  # fmt: skip
    assert mirrored["position"] == [-1000, 0] and mirrored["rotation_deg"] == pytest.approx(160)


def test_columns_are_scheduled_and_taken_off_by_their_volume():
    data = project(
        {"kind": "column", "id": "c1", "storey": "g", "name": "C1", "position": [0, 0]},
        {"kind": "column", "id": "c2", "storey": "f", "name": "C2", "position": [0, 0],
         "profile": "round", "width_mm": 400, "height_mm": 2800, "material": "Steel"},
    )  # fmt: skip
    assert ("column", "Column Schedule") in schedules.available(data)
    table = schedules.table(data, "column")
    assert [c["label"] for c in table["columns"]] == [
        "Mark", "Type", "Base Level", "Base Offset", "Unconnected Height", "Volume"
    ]  # fmt: skip
    assert [r["cells"] for r in table["rows"]] == [
        ["C1", "Rectangular Column - 300 x 300 mm", "Ground", "0", "3000", "0.27 m³"],
        ["C2", "Round Column - 400 mm", "1st floor", "0", "2800", "0.35 m³"],
    ]
    takeoff = schedules.material_table(data, itemize=True)
    rows = {r["values"][0]: r["values"] for r in takeoff["rows"]}
    assert rows["Concrete"][1:] == ["Columns", "C1", pytest.approx(3.6), pytest.approx(0.27)]
    volume = math.pi * 0.2**2 * 2.8
    assert rows["Steel"][3:] == [pytest.approx(math.pi * 0.4 * 2.8), pytest.approx(volume)]
    # A base below its level is a column's, typed into the schedule.
    saved = schedules.edited(data, "column", ["c1"], "base_mm", "-150")
    assert saved["elements"][0]["base_mm"] == -150


def test_properties_name_a_columns_type_and_fields_as_revit_does():
    data = project({"kind": "column", "id": "c1", "storey": "g", "position": [0, 0],
                    "profile": "round", "width_mm": 450})  # fmt: skip
    assert properties.type_name(data["elements"][0]) == "Round Column - 450 mm"
    from tetragon.library import family_schema

    groups = properties.palette(
        data["elements"], {"column": family_schema("column")}, data["storeys"]
    )
    rows = {r["label"]: r for _, group in groups for r in group}
    assert {"Location", "Base Offset", "Unconnected Height", "Rotation"} <= set(rows)
    build = dict(dict(ribbon.RIBBON)["Architecture"])["Build"]
    assert ("Tetragon_Column", "Column", "ribbon-column") in build
    keys = {command: keys for command, _, keys, _ in view_tools.SHORTCUTS}
    assert keys["Tetragon_Column"] == "C, L"


def test_columns_copy_and_paste_onto_other_levels():
    data = project({"kind": "column", "id": "column_1", "storey": "g", "position": [1000, 1000]})
    (copy,) = placing.copied(data["elements"], ["column_1"], 500, 0)
    assert copy["id"] == "column_2" and copy["position"] == [1500, 1000]
    pasted, _ = placing.pasted_to_levels(data, ["column_1"], ["f"])
    assert [(c["storey"], c["position"]) for c in pasted] == [("f", [1000, 1000])]
