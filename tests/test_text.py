"""Revit's Text: leaders, text types, alignment and lines, in the project contract, on the sheet
and live (the same geometry, tetragon.detailing), and in Properties."""

import math
import re
from xml.etree import ElementTree

import pytest

from tetragon import detailing, placing, properties
from tetragon.models import Drawing, DrawingAnnotation
from tetragon.sheet_annotations import render_annotations

PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "scale": 50,
        "detail": "architectural", "annotations": []}  # fmt: skip


def test_text_options_are_optional_and_belong_to_notes():
    old = DrawingAnnotation(id="n", kind="note", text="Bath", points=[(0, 0, 0)])
    assert (old.leader, old.arrowhead, old.bold, old.background, old.align) == (
        [], "arrow", False, "transparent", "left",
    )  # fmt: skip
    styled = DrawingAnnotation(
        id="n", kind="note", text="Bath\nwet room", points=[(0, 0, 0)],
        leader=[(500, 500, 0), (900, 500, 0)], arrowhead="dot", bold=True,
        background="opaque", align="right",
    )  # fmt: skip
    assert DrawingAnnotation.model_validate_json(styled.model_dump_json()) == styled
    for bad in ({"bold": True}, {"align": "center"}, {"leader": [(0, 0, 0)]}):
        with pytest.raises(ValueError, match="only to notes"):
            DrawingAnnotation(id="s", kind="street", text="Road", points=[(0, 0, 0)], **bad)
    with pytest.raises(ValueError, match="at most 2"):
        DrawingAnnotation(id="n", kind="note", text="x", points=[(0, 0, 0)], leader=[(1, 1, 0)] * 3)
    with pytest.raises(ValueError, match="leader needs model points"):
        DrawingAnnotation(id="n", kind="note", text="x", space="paper", points=[(50, 50, 0)],
                          leader=[(60, 60, 0)])  # fmt: skip


def test_the_text_tool_places_a_type_a_leader_and_lines():
    drawing = placing.note(PLAN, (1000, 2000), "  Bath  \n  wet room  ", text_type="3 mm Opaque",
                           leader=[(1500, 1500), (1500, 1000)], align="center")  # fmt: skip
    note = drawing["annotations"][-1]
    assert note["text"] == "Bath\n  wet room" and note["font_mm"] == 3.0
    assert note["background"] == "opaque" and "bold" not in note and note["align"] == "center"
    assert note["leader"] == [[1500, 1500, 0], [1500, 1000, 0]]
    Drawing.model_validate(drawing)
    plain = placing.note(PLAN, (0, 0), "Store")["annotations"][-1]
    assert set(plain) == {"id", "kind", "text", "space", "points"}  # as before
    bold = placing.note(PLAN, (0, 0), "Store", text_type="3 mm Bold")["annotations"][-1]
    assert bold["bold"] is True and "background" not in bold
    with pytest.raises(ValueError, match="No text type"):
        placing.note(PLAN, (0, 0), "x", text_type="9 mm")
    with pytest.raises(ValueError, match="one or two segments"):
        placing.note(PLAN, (0, 0), "x", leader=[(1, 1)] * 3)


def svg(annotation, scale=50):
    drawing = Drawing.model_validate({**PLAN, "annotations": [annotation]}).model_dump(mode="json")

    def text(x, y, value, size=2.5, anchor="middle", extra=""):
        return (f'<text x="{x:.3f}" y="{y:.3f}" text-anchor="{anchor}" font-size="{size}" '
                f"{extra}>{value}</text>")  # fmt: skip

    def paper(p):
        return 100 + p[0] / scale, 150 - p[1] / scale

    return "".join(render_annotations(drawing["annotations"], paper, text, None, None, 420, 297))


def test_a_plain_note_prints_as_it_always_has():
    note = {"id": "n", "kind": "note", "text": "Store", "points": [[1000, 500, 0]]}
    assert svg(note) == (
        '<text x="120.000" y="140.000" text-anchor="start" font-size="3.0" class="annotation-note" '
        'transform="rotate(0.0 120.0 140.0)" paint-order="stroke" stroke="white" stroke-width=".6" '
        'stroke-linejoin="round">Store</text>'
    )


def test_a_styled_note_prints_its_lines_type_and_leader():
    note = {"id": "n", "kind": "note", "text": "Bath\nwet room", "points": [[1000, 500, 0]],
            "leader": [[3000, 1500, 0]], "bold": True, "background": "opaque", "align": "center",
            "arrowhead": "arrow"}  # fmt: skip
    root = ElementTree.fromstring(svg(note))
    assert root.get("class") == "annotation-note" and root.get("data-annotation") == "n"
    texts = [e for e in root if e.tag == "text"]
    assert [t.text for t in texts] == ["Bath", "wet room"]
    assert [float(t.get("y")) for t in texts] == [140.0, 144.5]  # 1.5 lines of 3 mm apart
    assert {t.get("text-anchor") for t in texts} == {"middle"}
    assert {t.get("font-weight") for t in texts} == {"bold"} and texts[0].get("stroke") is None
    rect = root.find("rect")
    assert rect.get("fill") == "#ffffff"
    # "wet room" is 8 glyphs of 1.8 mm, centred on x = 120, padded 0.9 mm.
    assert float(rect.get("x")) == pytest.approx(120 - 7.2 - 0.9)
    path = root.find("path[@class='leader']").get("d")
    points = [tuple(map(float, p.split(","))) for p in re.findall(r"[-\d.]+,[-\d.]+", path)]
    assert points[-1] == (160, 120)  # its end, on paper
    assert points[0][0] == pytest.approx(120 + 7.2 + 0.9)  # off the box's right side
    head = root.find("path[@class='leader-head']").get("d")
    tip = tuple(map(float, re.findall(r"[-\d.]+,[-\d.]+", head)[0].split(",")))
    assert tip == (160, 120)


def test_a_note_draws_live_where_it_prints():
    """The text box and leader live (model mm, y up, size × scale) map onto the printed ones."""
    scale = 50
    note = {"text": "Bath\nwet room", "font_mm": 3, "align": "right", "points": [[1000, 500, 0]],
            "leader": [[3000, 1500, 0], [3000, 3000, 0]], "arrowhead": "dot"}  # fmt: skip

    def paper(p):  # y up, as detailing's frame on paper
        return (100 + p[0] / scale, -(150 - p[1] / scale))

    live = detailing.text_box(note, 3 * scale)
    printed = detailing.text_box(note, 3, paper((1000, 500)))
    assert paper(live[:2]) == pytest.approx(printed[:2]) and paper(live[2:]) == pytest.approx(
        printed[2:]
    )
    path, head = detailing.leader(note, live, scale)
    on_paper = detailing.leader(note, printed, 1, [paper(p[:2]) for p in note["leader"]])
    for live_points, paper_points in zip((path, head), on_paper, strict=True):
        assert all(
            math.dist(paper(a), b) < 1e-9 for a, b in zip(live_points, paper_points, strict=True)
        )


def rows(groups):
    return {row["key"]: row for _, group in groups for row in group}


def test_properties_show_and_edit_a_notes_text_options():
    drawing = placing.note(PLAN, (0, 0), "Bath\nwet room", leader=[(500, 500)])
    note = drawing["annotations"][-1]
    shown = rows(properties.annotation_palette(note, drawing))
    assert shown["text"]["value"] == "Bath / wet room" and not shown["text"]["editable"]
    assert shown["align"]["spec"]["labels"] == ["Left", "Center", "Right"]
    assert shown["bold"]["value"] is False and shown["background"]["value"] == "transparent"
    assert shown["arrowhead"]["value"] == "arrow"
    for key, value in (("align", "right"), ("bold", True), ("background", "opaque"),
                       ("arrowhead", "dot"), ("text", " Bath \n wet room \n")):  # fmt: skip
        drawing = properties.annotation_edited(drawing, note["id"], key, value)
    edited = drawing["annotations"][-1]
    assert (edited["align"], edited["bold"], edited["background"], edited["arrowhead"]) == (
        "right", True, "opaque", "dot",
    )  # fmt: skip
    assert edited["text"] == "Bath\n wet room"
    Drawing.model_validate(drawing)
    with pytest.raises(ValueError, match="align is one of"):
        properties.annotation_edited(drawing, note["id"], "align", "justify")
    plain = placing.note(PLAN, (0, 0), "Store")
    assert "arrowhead" not in rows(properties.annotation_palette(plain["annotations"][-1], plain))
