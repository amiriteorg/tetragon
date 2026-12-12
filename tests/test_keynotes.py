"""Revit's Keynotes (tetragon.keynotes): the keynote table, Element and User keynotes, the
Keynote Legend, their drawing on a sheet and the service."""

from xml.etree import ElementTree

import pytest
from pydantic import ValidationError

from tetragon import keynotes
from tetragon.dimension_refs import resolve_drawing
from tetragon.models import DrawingAnnotation, LegendEntry, Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
WALL = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "height_mm": 3000, "thickness_mm": 300, "keynote": "B2010.A1"}  # fmt: skip
PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "scale": 50, "detail": "architectural"}  # fmt: skip
TABLE = """# Tetragon keynotes
B2010\tExterior walls
B2010.A1\tBrick cavity wall, 300\tB2010
B2010.A2\tRendered block wall\tB2010
"""
ROWS = keynotes.parsed(TABLE)
PROJECT = {"id": "p", "name": "Keynotes", "storeys": STOREYS, "elements": [WALL],
           "drawings": [PLAN], "keynotes": ROWS}  # fmt: skip


def test_a_keynote_file_reads_and_writes_as_revits():
    assert ROWS == [
        {"key": "B2010", "text": "Exterior walls"},
        {"key": "B2010.A1", "text": "Brick cavity wall, 300", "parent": "B2010"},
        {"key": "B2010.A2", "text": "Rendered block wall", "parent": "B2010"},
    ]
    assert keynotes.parsed(keynotes.table_text(ROWS)) == ROWS
    with pytest.raises(ValueError, match="Line 2 isn't a keynote row"):
        keynotes.parsed("A\tWall\nB only\n")
    with pytest.raises(ValueError, match="isn't a keynote key"):
        keynotes.parsed("*bad\tWall\n")


@pytest.mark.parametrize(
    "change, message",
    [
        ({"keynotes": [*ROWS, ROWS[0]]}, "keys must be unique"),
        ({"keynotes": [{"key": "A", "text": "x", "parent": "Z"}]}, "under headings"),
        ({"keynotes": ROWS[:2] + [{"key": "B2010.A2", "text": "x", "parent": "B2010.A2"}]},
         "under headings"),
        ({"keynotes": [ROWS[0]]}, r"not in the keynote table: \['B2010.A1'\]"),
    ],
)  # fmt: skip
def test_the_table_holds_unique_keys_under_its_own_headings_and_every_key_in_use(change, message):
    Project.model_validate(PROJECT)
    with pytest.raises(ValidationError, match=message):
        Project.model_validate({**PROJECT, **change})


def test_a_keynote_names_its_element_or_its_key():
    base = {"id": "k", "kind": "keynote", "points": [[0, 0, 0]]}
    DrawingAnnotation.model_validate({**base, "element_id": "w"})
    DrawingAnnotation.model_validate({**base, "keynote_key": "B2010", "points": [[0, 0, 0],
                                                                                 [1, 1, 0]]})  # fmt: skip
    for bad in ({**base}, {**base, "element_id": "w", "keynote_key": "B2010"}):
        with pytest.raises(ValidationError, match="one of them"):
            DrawingAnnotation.model_validate(bad)
    with pytest.raises(ValidationError, match="keynotes' alone"):
        DrawingAnnotation.model_validate({"id": "n", "kind": "note", "text": "x",
                                          "points": [[0, 0, 0]], "keynote_key": "B2010"})  # fmt: skip
    with pytest.raises(ValidationError, match="Only a legend keys keynotes"):
        DrawingAnnotation.model_validate({**base, "element_id": "w", "keynote_legend": True})
    with pytest.raises(ValidationError, match="names its key"):
        LegendEntry.model_validate({"symbol": "keynote", "label": "Brick"})


def placed_plan():
    elements = PROJECT["elements"]
    plan = keynotes.placed(PLAN, elements, (3000, -1500), element_id="w", z=1200)
    plan = keynotes.placed(plan, elements, (7000, 2000), key="B2010.A2", leader_end=(6000, 500),
                           display="text", z=1200)  # fmt: skip
    plan = keynotes.legend_placed(plan, (8000, 4000), z=1200)
    return plan


def test_an_element_keynote_shows_its_elements_keynote_now_with_a_leader_to_it():
    plan = placed_plan()
    element, user, legend = plan["annotations"]
    assert element == {"id": "keynote_1", "kind": "keynote", "space": "model",
                       "points": [[3000.0, -1500.0, 1200.0]], "element_id": "w",
                       "offset_mm": [0.0, -1500.0]}  # fmt: skip
    assert user["keynote_key"] == "B2010.A2" and user["keynote_display"] == "text"
    assert legend["keynote_legend"] and "entries" not in legend
    project = Project.model_validate({**PROJECT, "drawings": [plan]}).model_dump(mode="json")
    note, text, rows = resolve_drawing(project["drawings"][0], project)["annotations"]
    assert note["kind"] == "note" and note["text"] == "B2010.A1" and note["boxed"]
    assert note["points"][0][:2] == [3000.0, -1500.0] and note["leader"][0][:2] == [3000.0, 0.0]
    assert text["text"] == "Rendered block wall" and text["leader"][0][:2] == [6000.0, 500.0]
    assert rows["entries"] == [
        {"symbol": "keynote", "key": "B2010.A1", "label": "Brick cavity wall, 300"},
        {"symbol": "keynote", "key": "B2010.A2", "label": "Rendered block wall"},
    ]
    # The element's keynote changed (Edit Type), its keynote and the legend follow it.
    wall = {**WALL, "keynote": "B2010"}
    project = {**project, "elements": [wall]}
    note, _, rows = resolve_drawing(project["drawings"][0], project)["annotations"]
    assert note["text"] == "B2010" and [r["key"] for r in rows["entries"]] == ["B2010", "B2010.A2"]
    # Its element gone, its keynote goes too; one with no keynote shows "?".
    bare = {k: v for k, v in WALL.items() if k != "keynote"}
    note, _, _ = resolve_drawing(project["drawings"][0], {**project, "elements": [bare]})[
        "annotations"
    ]
    assert note["text"] == "?"
    assert len(resolve_drawing(project["drawings"][0], {**project, "elements": []})
               ["annotations"]) == 2  # fmt: skip


def test_keynotes_are_placed_where_they_can_be():
    elements = PROJECT["elements"]
    with pytest.raises(ValueError, match="one of them"):
        keynotes.placed(PLAN, elements, (0, 0))
    with pytest.raises(ValueError, match="go on plans"):
        keynotes.placed({**PLAN, "kind": "section", "axis": "y"}, elements, (0, 0), element_id="w")
    with pytest.raises(ValueError, match="outline sheet"):
        keynotes.placed({**PLAN, "detail": "outline"}, elements, (0, 0), key="B2010")
    with pytest.raises(ValueError, match="no keynotes to key"):
        keynotes.legend_placed(PLAN, (0, 0))


def test_a_sheet_prints_them_boxed_and_keys_them_in_the_legend():
    from tetragon.legends import layout, svg
    from tetragon.sheet_annotations import note_svg

    project = Project.model_validate({**PROJECT, "drawings": [placed_plan()]})
    data = project.model_dump(mode="json")
    note, _, legend = resolve_drawing(data["drawings"][0], data)["annotations"]
    drawn = ElementTree.fromstring(note_svg(note, 10.0, 10.0, [(10.0, 40.0)]))
    assert [r.get("class") for r in drawn.iter("rect")] == ["text-background", "keynote-box"]
    assert [t.text for t in drawn.iter("text")] == ["B2010.A1"]
    assert drawn.find("path[@class='leader']") is not None
    texts = [t[2] for t in layout(legend)["texts"]]
    assert texts == ["Keynote Legend", "B2010.A1", "Brick cavity wall, 300", "B2010.A2",
                     "Rendered block wall"]  # fmt: skip
    assert "B2010.A2" in svg(legend, 0, 0, 50)


def test_the_service_sets_the_table_and_places_keynotes(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    bare = {k: v for k, v in WALL.items() if k != "keynote"}
    service.workspace.save(Project.model_validate({**PROJECT, "elements": [bare],
                                                   "keynotes": []}))  # fmt: skip
    saved = service.set_keynote_table("p", 0, table_text=TABLE)
    assert [k.key for k in saved.keynotes] == ["B2010", "B2010.A1", "B2010.A2"]
    service.set_parameters("p", 1, ["w"], {"keynote": "B2010.A1"})
    result = service.add_keynote("p", 2, "plan", [3000, -1500], element_id="w")
    assert result["annotation_id"] == "keynote_1" and result["key"] == "B2010.A1"
    with pytest.raises(ValueError, match="not in the keynote table"):
        service.add_keynote("p", 3, "plan", [0, 0], key="Z9")
    service.add_keynote_legend("p", 3, "plan", [8000, 4000])
    table = service.keynote_table("p")
    assert table["used"] == {"B2010.A1": {"elements": ["w"], "views": ["plan"]}}
    assert table["table_text"].startswith("B2010\tExterior walls\t\n")
    with pytest.raises(ValueError, match="not in the keynote table"):
        service.set_keynote_table("p", 4, entries=[{"key": "B2010", "text": "Walls"}])


def test_edit_type_sets_an_elements_keynote_under_identity_data():
    from tetragon.library import family_schema
    from tetragon.properties import type_rows

    rows = {group: {r["key"]: r for r in group_rows}
            for group, group_rows in type_rows(WALL, family_schema("wall"))}  # fmt: skip
    keynote = rows["Identity Data"]["keynote"]
    assert keynote["label"] == "Keynote" and keynote["value"] == "B2010.A1" and keynote["editable"]
