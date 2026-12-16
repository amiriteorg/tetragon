"""Annotations selected in a live plan, as Revit selects them: what a click picks, how it is
highlighted, moved, copied and deleted, and what Properties shows and edits."""

import pytest

from tetragon import properties, view_tools
from tetragon.models import Drawing

REGION = [[0, 0, 0], [4000, 0, 0], [4000, 3000, 0], [0, 3000, 0]]


def drawing():
    return Drawing.model_validate(
        {
            "id": "plan", "title": "Ground floor", "kind": "plan", "axis": "z", "scale": 50,
            "detail": "architectural",
            "annotations": [
                {"id": "fill", "kind": "filled_region", "points": REGION, "fill_pattern": "brick"},
                {"id": "mask", "kind": "masking_region", "line_style": "invisible",
                 "points": [[1000, 1000, 0], [2000, 1000, 0], [2000, 2000, 0], [1000, 2000, 0]]},
                {"id": "dim", "kind": "dimension", "points": [[0, -1000, 0], [4000, -1000, 0]]},
                {"id": "note", "kind": "note", "text": "Store", "points": [[3000, 2500, 0]]},
            ],
        }
    ).model_dump(mode="json")  # fmt: skip


def test_a_click_picks_text_then_lines_then_what_it_falls_inside():
    plan = drawing()

    def at(x, y):
        found = view_tools.annotation_at(plan, (x, y), 50)
        return found and found["id"]

    # The note's text, as printed at 3 mm on paper at 1:50: "Store" runs 450 mm right of its
    # point, its capitals 112.5 mm up.
    assert at(3100, 2600) == "note" and at(3440, 2470) == "note"
    assert at(3500, 2550) is None and at(2950, 2550) is None
    assert at(2000, -1030) == "dim"
    assert at(4030, 1500) == "fill"  # the brick region's edge
    assert at(1500, 1020) == "mask"  # an invisible boundary still picks
    assert at(2500, 500) is None  # inside: region_at's, after grids and rooms
    assert view_tools.region_at(plan, (2500, 500))["id"] == "fill"
    assert view_tools.region_at(plan, (1500, 1500))["id"] == "mask"  # drawn last, on top
    assert view_tools.region_at(plan, (5000, 500)) is None


def test_selected_annotations_highlight_move_copy_and_delete():
    plan = drawing()
    fill, mask, dim, note = plan["annotations"]
    assert view_tools.annotation_lines(fill, plan) == [[(0, 0), (4000, 0), (4000, 3000),
                                                        (0, 3000), (0, 0)]]  # fmt: skip
    assert view_tools.annotation_lines(dim, plan) == [[(0, -1000), (4000, -1000)]]
    (box,) = view_tools.annotation_lines(note, plan)
    assert box[0] == (3000, 2462.5) and box[2] == (3450, 2612.5)
    moved = view_tools.annotation_moved(fill, 500, -250)
    assert moved["points"][0] == [500, -250, 0] and moved["id"] == "fill"
    copy = view_tools.annotation_copied(plan, note, 0, -600)
    assert copy["id"] == "note_1" and copy["points"] == [[3000, 1900, 0]]
    # A move keeps its place in the view's order (regions draw in it); a copy goes last.
    assert [a["id"] for a in view_tools.with_annotation(plan, moved)["annotations"]] == [
        "fill", "mask", "dim", "note",
    ]  # fmt: skip
    assert [a["id"] for a in view_tools.with_annotation(plan, copy)["annotations"]][-1] == "note_1"
    removed = view_tools.with_annotation(plan, mask, remove=True)
    assert [a["id"] for a in removed["annotations"]] == ["fill", "dim", "note"]
    Drawing.model_validate(view_tools.with_annotation(plan, copy))


def rows(groups):
    return {row["key"]: row for _, group in groups for row in group}


def test_properties_of_a_region_show_its_type_and_area():
    plan = drawing()
    fill, mask, dim, note = plan["annotations"]
    shown = rows(properties.annotation_palette(fill, plan))
    assert shown["fill_pattern"]["value"] == "brick" and shown["fill_pattern"]["editable"]
    assert "Brick" in shown["fill_pattern"]["spec"]["labels"]
    assert shown["fill_color"]["value"] == "#000000"
    assert shown["line_style"]["spec"]["labels"][-1] == "<Invisible lines>"
    assert shown["area"]["value"] == 12.0 and shown["area"]["spec"]["unit"] == "m²"
    assert not shown["area"]["editable"]
    masked = rows(properties.annotation_palette(mask, plan))
    assert "fill_pattern" not in masked and masked["line_style"]["value"] == "invisible"
    assert masked["area"]["value"] == 1.0
    assert rows(properties.annotation_palette(dim, plan))["value"]["value"] == 4000
    string = dict(dim, points=[[0, -1000, 0], [1000, -1000, 0], [4000, -1000, 0]])
    shown = rows(properties.annotation_palette(string, plan))
    assert shown["value"]["value"] == 4000 and shown["segments"]["value"] == "1000 · 3000"
    text = rows(properties.annotation_palette(note, plan))
    assert text["text"]["value"] == "Store" and text["font_mm"]["value"] == 3


def test_properties_edit_an_annotation_in_its_view():
    plan = drawing()
    edited = properties.annotation_edited(plan, "fill", "fill_pattern", "concrete")
    assert edited["annotations"][0]["fill_pattern"] == "concrete"
    edited = properties.annotation_edited(edited, "fill", "fill_color", " #A0B0C0 ")
    assert edited["annotations"][0]["fill_color"] == "#a0b0c0"
    edited = properties.annotation_edited(edited, "mask", "line_style", "wide")
    edited = properties.annotation_edited(edited, "note", "text", "Pantry")
    edited = properties.annotation_edited(edited, "note", "font_mm", "4.5")
    assert (
        edited["annotations"][3]["text"] == "Pantry" and edited["annotations"][3]["font_mm"] == 4.5
    )
    Drawing.model_validate(edited)
    for id, key, value, message in (
        ("fill", "fill_color", "red", "#rrggbb"),
        ("fill", "fill_pattern", "tartan", "No fill pattern"),
        ("mask", "fill_pattern", "solid", "no fill_pattern"),
        ("note", "text", "  ", "cannot be empty"),
        ("note", "font_mm", 12, "1.5 to 8"),
        ("dim", "text", "3 m", "isn't a parameter's name"),
        ("dim", "line_style", "wide", "no line_style"),
        ("gone", "text", "x", "no annotation gone"),
    ):
        with pytest.raises(ValueError, match=message):
            properties.annotation_edited(plan, id, key, value)


def test_spot_elevation_marks_a_picked_height_as_its_sheet_prints_it():
    from tetragon import detailing, placing, ribbon
    from tetragon.sheet_annotations import render_annotations

    plan = placing.spot_elevation(drawing(), (2500.04, 1500, 3215.27))
    spot = plan["annotations"][-1]
    assert spot["id"] == "spot_elevation_1" and spot["kind"] == "level"
    assert spot["points"] == [[2500.0, 1500.0, 3215.3]]
    full = Drawing.model_validate(plan).model_dump(mode="json")
    texts = []
    svg = render_annotations(
        full["annotations"][-1:], lambda p: (100 + p[0] / 50, 200 - p[1] / 50),
        lambda x, y, value, *_, **__: texts.append((x, y, value)) or "", None, None, 420, 297,
    )  # fmt: skip
    assert texts == [(150.0, 167.0, "+3.215")]  # 3 mm over its point, in metres
    assert svg[0].startswith('<path d="M150.0,170.0l-2,-2h4Z m0,0h12"')
    # Live, the same marker at 1:50: the triangle's top 2 mm over the point, the label 3 mm.
    lines, label = detailing.spot_marker(2500, 1500, 50)
    assert lines[0][1] == (2400, 1600) and lines[1][1] == (3100, 1500) and label == (2500, 1650)
    assert view_tools.annotation_at(plan, (2600, 1700), 20)["id"] == "spot_elevation_1"
    assert view_tools.annotation_lines(spot, plan) == lines
    dimension = dict(dict(ribbon.RIBBON)["Annotate"])["Dimension"]
    assert [b[0] for b in dimension] == [
        "Tetragon_Dimension", "Tetragon_AngularDimension", "Tetragon_SpotElevation"
    ]  # fmt: skip
    keys = {command: keys for command, _, keys, _ in view_tools.SHORTCUTS}
    assert keys["Tetragon_SpotElevation"] == "E, L"


def test_a_dimension_takes_a_label_as_revits_family_editor_labels_one():
    """Revit's Label: a dimension of two references names the parameter it sets in a family's
    sketch, and its sheet draws "width_mm = 4000"; a string has none, and a label is a name."""
    from tetragon.sheet_annotations import render_annotations

    plan = drawing()
    dim = plan["annotations"][2]
    shown = rows(properties.annotation_palette(dim, plan))
    assert shown["text"]["label"] == "Label" and shown["text"]["editable"]
    edited = properties.annotation_edited(plan, "dim", "text", " width_mm ")
    assert edited["annotations"][2]["text"] == "width_mm"
    Drawing.model_validate(edited)
    assert properties.annotation_edited(edited, "dim", "text", "")["annotations"][2]["text"] == ""
    string = dict(dim, points=[[0, -1000, 0], [1000, -1000, 0], [4000, -1000, 0]])
    strung = {**plan, "annotations": [*plan["annotations"][:2], string, plan["annotations"][3]]}
    assert "text" not in rows(properties.annotation_palette(string, strung))
    with pytest.raises(ValueError, match="has no label"):
        properties.annotation_edited(strung, "dim", "text", "width_mm")
    drawn = []
    full = Drawing.model_validate(edited).model_dump(mode="json")
    labelled = Drawing.model_validate({**edited, "annotations": [
        *edited["annotations"][:2], {**string, "text": "width_mm"},
        *edited["annotations"][3:]]}).model_dump(mode="json")  # fmt: skip
    for annotation in (full["annotations"][2], labelled["annotations"][2]):
        render_annotations(
            [annotation], lambda p: (100 + p[0] / 50, 200 - p[1] / 50),
            lambda *_, **__: "",
            lambda a, b, offset, *_, **kw: drawn.append(kw.get("name")), None, 420, 297,
        )  # fmt: skip
    assert drawn == ["width_mm", None, None]  # a string's segments draw no label


def test_mcp_add_annotation_labels_a_dimension_as_properties_does():
    """add_annotation (view_edits.added_annotation): a dimension of two points takes a
    parameter's name as its Label; other text, or a label on a string, is refused."""
    from tetragon.view_edits import added_annotation

    project = {"id": "p", "name": "P", "elements": [], "drawings": [drawing()],
               "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]}  # fmt: skip
    built = added_annotation(project, "plan", "dimension", [[0, 0], [3000, 0]], text="width_mm")
    assert built["annotation"]["text"] == "width_mm"
    for points, text, message in (
        ([[0, 0], [3000, 0]], "about 3 m", "isn't a parameter's name"),
        ([[0, 0], [1000, 0], [3000, 0]], "width_mm", "has no label"),
    ):
        with pytest.raises(ValueError, match=message):
            added_annotation(project, "plan", "dimension", points, text=text)
    plain = added_annotation(project, "plan", "dimension", [[0, 0], [1000, 0], [3000, 0]])
    assert not plain["annotation"].get("text")
