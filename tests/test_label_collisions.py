"""Labels that print over each other on a sheet (tetragon.label_collisions, lint)."""

import json

import pytest

from tetragon.label_collisions import collisions, labels
from tetragon.lint import lint_project
from tetragon.models import Project
from tetragon.storage import Workspace


def _svg(*texts):
    body = "".join(
        f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" class="dimension-label"'
        + (f' transform="rotate({turn} {x} {y})"' if turn else "")
        + f">{value}</text>"
        for value, x, y, size, anchor, turn in texts
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" '
        f'viewBox="0 0 420 297">{body}</svg>'
    )


def test_a_label_box_follows_its_anchor_size_and_turn():
    [start, middle] = labels(
        _svg(("1000", 10, 20, 2, "start", 0), ("1000", 10, 20, 2, "middle", 90))
    )
    # Four characters at 0.65 of the size each: 5.2 mm wide; 1.5 above the baseline, 0.5 below.
    assert start["corners"] == [(10, 18.5), (15.2, 18.5), (15.2, 20.5), (10, 20.5)]
    # Turned a quarter about its anchor point, the middle-anchored label stands upright.
    xs = sorted(round(x, 6) for x, _ in middle["corners"])
    ys = sorted(round(y, 6) for _, y in middle["corners"])
    assert (xs[0], xs[-1], ys[0], ys[-1]) == (9.5, 11.5, 17.4, 22.6)


def test_two_dimension_values_on_one_spot_collide():
    # As on a built plan: a 400 under a 1000, the 1000's white halo hiding it.
    [hit] = collisions(_svg(("400", 360.23, 101.73, 2.3, "middle", 88.4),
                            ("1000", 360.24, 102.19, 2.3, "middle", 88.4)))  # fmt: skip
    assert (hit["a"], hit["b"], hit["a_class"]) == ("400", "1000", "dimension-label")
    assert hit["overlap_mm"] == pytest.approx(2.3, abs=0.05)


@pytest.mark.parametrize(
    "texts",
    [
        # Side by side along a line, clear of each other.
        [("844", 100, 50, 2.3, "middle", 0), ("1000", 110, 50, 2.3, "middle", 0)],
        # Upright values on one chain: their boxes' bounds overlap across, not the turned boxes.
        [("844", 100, 50, 2.3, "middle", 90), ("1000", 100, 58, 2.3, "middle", 90)],
        # Within the 0.3 mm a halo's edge may brush.
        [("12", 100, 50, 2, "start", 0), ("34", 102.8, 50, 2, "start", 0)],
    ],
)
def test_labels_clear_of_each_other_pass(texts):
    assert collisions(_svg(*texts)) == []


def test_a_diagonal_label_across_a_level_one_collides():
    assert len(collisions(_svg(("Ca. 1600", 100, 50, 2.3, "middle", -45),
                               ("Party-wall line", 100, 50, 2.3, "middle", 0)))) == 1  # fmt: skip


def test_lint_reports_each_built_sheet_with_collisions(tmp_path):
    workspace = Workspace(tmp_path)
    workspace.save(Project.model_validate({"id": "p", "name": "P", "storeys": [], "elements": []}))
    build = tmp_path / "p" / "builds" / "b1"
    build.mkdir(parents=True)
    (build / "plan_f0.svg").write_text(
        _svg(("400", 50, 50, 2.3, "middle", 0), ("1000", 50, 50.4, 2.3, "middle", 0))
    )
    (build / "plan_f1.svg").write_text(_svg(("400", 50, 50, 2.3, "middle", 0)))
    (build / "broken.svg").write_text("<svg")
    (tmp_path / "p" / "latest-build.json").write_text(json.dumps({"build_id": "b1", "revision": 1}))
    found = [
        w
        for w in lint_project(workspace, "p", ["build"])["warnings"]
        if w["code"] == "label_collisions"
    ]
    assert [(w["message"], w["details"]["sheet"], w["details"]["count"]) for w in found] == [
        ("plan_f0.svg: 1 pair(s) of labels print over each other", "plan_f0.svg", 1)
    ]
    assert found[0]["details"]["collisions"][0]["b"] == "1000"


def test_party_lines_side_by_side_print_their_label_once():
    """Party lines a metre apart at 1:100 (a stair hall's walls) each said "Party-wall line" at
    their first point, 10 mm apart on a label 14.6 mm long; a label over one already drawn with
    the same text is left out, its line still drawn. A different label is kept."""
    from tetragon.models import Drawing
    from tetragon.sheet_annotations import render_annotations

    def party(id, x, **extra):
        return {"id": id, "kind": "party_line", "points": [[x, 0, 0], [x, 3000, 0]],
                "evidence": {"status": "documented", "source_ids": ["survey"]}, **extra}  # fmt: skip

    plan = Drawing.model_validate(
        {
            "id": "plan",
            "title": "Plan",
            "kind": "plan",
            "axis": "z",
            "scale": 100,
            "detail": "architectural",
            "annotations": [
                party("a", 0),
                party("b", 1000),
                party("c", 3000),
                party("d", 2000, text="Brandmur 7"),
            ],
        }  # fmt: skip
    ).model_dump(mode="json")
    texts = []
    svg = render_annotations(
        plan["annotations"], lambda p: (100 + p[0] / 100, 200 - p[1] / 100),
        lambda x, y, value, *_, **__: texts.append((x, value)) or "<text/>",
        None, lambda points: "M", 420, 297,
    )  # fmt: skip
    assert sum('class="party-line"' in piece for piece in svg) == 4
    # a at 100, b over it (110), c clear of a at 130; d's own text over b's spot is kept.
    assert texts == [(100.0, "Party-wall line"), (130.0, "Party-wall line"), (120.0, "Brandmur 7")]


def test_a_party_lines_label_keeps_off_a_room_tag_along_its_line():
    """A party line's label at its first point stood on a room's area; with the plan's room tags
    to avoid, it goes to the middle of the line instead, and stays put where nothing is clear."""
    from tetragon.models import Drawing
    from tetragon.sheet_annotations import render_annotations

    line = {"id": "p", "kind": "party_line", "points": [[0, 0, 0], [0, 6000, 0]],
            "evidence": {"status": "documented", "source_ids": ["survey"]}}  # fmt: skip
    plan = Drawing.model_validate(
        {
            "id": "plan",
            "title": "Plan",
            "kind": "plan",
            "axis": "z",
            "scale": 100,
            "detail": "architectural",
            "annotations": [line],
        }  # fmt: skip
    ).model_dump(mode="json")

    def placed(avoid):
        texts = []
        render_annotations(
            plan["annotations"], lambda p: (100 + p[0] / 100, 200 - p[1] / 100),
            lambda x, y, value, *_, **__: texts.append((round(x, 1), round(y, 1))) or "<text/>",
            None, lambda points: "M", 420, 297, avoid=avoid,
        )  # fmt: skip
        return texts

    first = placed(())
    assert first == [(100.0, 200.0)]
    # A room tag over the first point: the label goes to the line's middle, 30 mm up.
    assert placed([(95, 195, 125, 205)]) == [(100.0, 170.0)]
    # A tag over the whole line: nowhere is clear, so it stays at its first point.
    assert placed([(90, 130, 130, 210)]) == first


def test_a_party_lines_label_keeps_off_a_dimension_value_drawn_before_it():
    """As on a plan with a courtyard balcony: a party line starting at the wall head beside the
    balcony's door put its label into the balcony's upright "Ca. 1300". The dimension values
    already drawn are boxes to avoid, as the room tags are; the label goes to the line's
    middle."""
    from tetragon.label_collisions import label_boxes
    from tetragon.models import Drawing
    from tetragon.sheet_annotations import render_annotations

    value = ('<text x="114.3" y="196" text-anchor="middle" font-size="2.3" '
             'class="dimension-label" transform="rotate(-90.0 114.3 197)">Ca. 1300</text>')  # fmt: skip
    other = '<text x="40" y="40" font-size="2.5" class="room-label">Stue</text>'
    boxes = label_boxes([value, other], "dimension-label")
    [(x0, y0, x1, y1)] = boxes
    # Upright: 2.3 wide across, 12 mm (8 characters at 0.65 of 2.3) along x = 114.3.
    assert (x1 - x0, y1 - y0) == pytest.approx((2.3, 11.96), abs=0.01)
    line = {"id": "p", "kind": "party_line", "points": [[0, 0, 0], [0, -6000, 0]],
            "evidence": {"status": "documented", "source_ids": ["survey"]}}  # fmt: skip
    plan = Drawing.model_validate(
        {
            "id": "plan",
            "title": "Plan",
            "kind": "plan",
            "axis": "z",
            "scale": 100,
            "detail": "architectural",
            "annotations": [line],
        }  # fmt: skip
    ).model_dump(mode="json")

    def placed(avoid):
        texts = []
        render_annotations(
            plan["annotations"], lambda p: (100 + p[0] / 100, 200 - p[1] / 100),
            lambda x, y, value, *_, **__: texts.append((round(x, 1), round(y, 1))) or "<text/>",
            None, lambda points: "M", 420, 297, avoid=avoid,
        )  # fmt: skip
        return texts

    # "Party-wall line" from (100, 200) runs 14.6 mm right, into the value at x 113.2-115.4.
    assert placed(()) == [(100.0, 200.0)]
    assert placed(boxes) == [(100.0, 230.0)]


def test_note_rotation_and_parent_translation_follow_printed_ink():
    # The second line of a note turns about the first line's anchor on the sheet.
    svg = """<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(30 20)">
      <g class="annotation-note" transform="rotate(90 10 10)">
        <text x="10" y="14" font-size="2">Note</text>
      </g>
    </g>
    <text class="dimension-label" x="35" y="34" font-size="2">300</text>
    <text class="dimension-label" x="41" y="34" font-size="2">800</text>
    </svg>"""
    assert [(h["a"], h["b"]) for h in collisions(svg)] == [("Note", "300")]


def test_party_line_avoidance_includes_the_turned_lines_of_a_styled_note():
    from tetragon.label_collisions import label_boxes

    fragments = [
        '<g class="annotation-note" transform="rotate(90 10 10)">'
        '<text x="10" y="14" font-size="2">Note</text></g>',
        '<text class="dimension-label" x="30" y="15">500</text>',
    ]
    boxes = label_boxes(fragments, "dimension-label", "annotation-note")
    assert len(boxes) == 2
    assert boxes[0] == pytest.approx((5.5, 10, 7.5, 15.2))
