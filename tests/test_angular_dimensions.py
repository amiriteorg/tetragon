"""Revit's Angular Dimension: the angle between two lines, its arc placed on the side of the
vertex that picks which of the four angles the lines make, drawn alike live and on sheets."""

import math

import pytest
from pydantic import ValidationError

from tetragon import detailing, placing, properties, ribbon, view_tools
from tetragon.models import Drawing
from tetragon.sheet_annotations import render_annotations

# Two walls' lines meeting at (6000, 0): one along x, one up y; a 30° line from the origin.
ALONG_X = ((0, 0), (5000, 0))
UP_Y = ((6000, -1000), (6000, 3000))


def plan(*annotations):
    return Drawing.model_validate(
        {"id": "plan", "title": "Ground floor", "kind": "plan", "axis": "z", "scale": 50,
         "detail": "architectural", "annotations": list(annotations)}
    ).model_dump(mode="json")  # fmt: skip


def angle(points, at):
    return {"id": "angle", "kind": "angular_dimension", "points": [*points, at]}


def test_the_arcs_side_of_the_vertex_picks_which_of_the_four_angles_it_dimensions():
    vertex, first, second = (0, 0), (1000, 0), (866.025, 500)  # lines 30° apart
    degrees = [
        detailing.angular([vertex, first, second, at])["degrees"]
        for at in ((500, 100), (-100, 500), (-500, -100), (100, -500))
    ]
    assert [round(d, 2) for d in degrees] == [30, 150, 30, 150]
    assert detailing.angle_text(30.0) == "30°" and detailing.angle_text(33.6901) == "33.69°"
    assert detailing.angle_text(45.5) == "45.5°"
    with pytest.raises(ValueError, match="aren't parallel"):
        detailing.angular([vertex, first, (-2000, 0), (0, 500)])
    with pytest.raises(ValueError, match="apart from its vertex"):
        detailing.angular([vertex, first, second, vertex])


def test_an_angular_dimension_draws_its_arc_witness_lines_ticks_and_upright_label():
    # At 1:50 a paper mm is 50 model mm: the arc's radius is where its point is.
    drawn = detailing.angular([(0, 0), (1000, 0), (0, 1000), (500, 500)], 50)
    radius = math.hypot(500, 500)
    assert drawn["text"] == "90°" and drawn["degrees"] == pytest.approx(90)
    assert all(math.hypot(*p) == pytest.approx(radius) for p in drawn["arc"])
    assert drawn["arc"][0] == pytest.approx((radius, 0)) and drawn["arc"][-1] == pytest.approx(
        (0, radius)
    )
    # Both references lie beyond the arc, so it meets their lines: no witness lines.
    assert drawn["witnesses"] == []
    # Each tick crosses its end 1 mm each way, at 45° between the witness line and the arc.
    (a, b), _ = drawn["ticks"]
    assert a == pytest.approx((radius - 50, -50)) and b == pytest.approx((radius + 50, 50))
    # The label reads along the arc at its middle, upright, 1 mm (50) outside it.
    x, y, turn = drawn["label"]
    assert (x, y) == pytest.approx(((radius + 50) / math.sqrt(2),) * 2)
    assert turn == pytest.approx(-45)

    # The arc past a reference: a witness line from it to 2 mm past the arc. On the far side
    # of the vertex, from the vertex.
    drawn = detailing.angular([(0, 0), (1000, 0), (0, 1000), (-1500, 1500)], 50)
    far = math.hypot(1500, 1500)
    (u0, u1), (w0, w1) = drawn["witnesses"]
    assert u0 == pytest.approx((0, 1000)) and u1 == pytest.approx((0, far + 100))
    assert w0 == pytest.approx((0, 0)) and w1 == pytest.approx((-far - 100, 0))
    # Below the vertex, the label still reads upright, its glyphs' tops 1 mm off the arc.
    drawn = detailing.angular([(0, 0), (1000, 0), (0, 1000), (-500, -500)], 1)
    x, y, turn = drawn["label"]
    assert turn == pytest.approx(-45)
    assert math.hypot(x, y) == pytest.approx(math.hypot(500, 500) + 1 + 0.75 * 2.3)


def test_an_angular_dimension_is_four_model_points_that_make_an_angle_in_its_view():
    vertex, first, second = [6000, 0, 0], [2000, 0, 0], [6000, 1500, 0]
    drawing = plan(angle([vertex, first, second], [5000, 800, 0]))
    assert drawing["annotations"][0]["kind"] == "angular_dimension"
    with pytest.raises(ValidationError, match="four model points"):
        plan(angle([vertex, first], [5000, 800, 0]))
    with pytest.raises(ValidationError, match="apart from its vertex"):
        plan(angle([vertex, first, second], vertex))
    with pytest.raises(ValidationError, match="aren't parallel"):
        plan(angle([vertex, first, [9000, 0, 0]], [5000, 800, 0]))
    # In a section along x, the view sees y and z: lines that differ only in x lie on its
    # vertex there.
    with pytest.raises(ValidationError, match="lies on its vertex in its view"):
        Drawing.model_validate(
            {"id": "s", "title": "Section", "kind": "section", "axis": "x",
             "detail": "architectural",
             "annotations": [angle([[0, 0, 0], [1000, 0, 0], [0, 0, 1000]], [0, 500, 500])]}
        )  # fmt: skip


def test_the_tool_places_one_from_two_picked_lines_and_where_the_arc_goes():
    drawing = plan()
    out = placing.angular_dimension(drawing, (ALONG_X, (2000, 30)), (UP_Y, (6020, 1500)),
                                    (5000, 800), 0.0)  # fmt: skip
    (a,) = out["annotations"]
    # The vertex is where the lines meet; each reference its click squared onto its line.
    assert a["id"] == "angular_dimension_1" and a["points"] == [
        [6000, 0, 0], [2000, 0, 0], [6000, 1500, 0], [5000, 800, 0]
    ]  # fmt: skip
    assert detailing.angular(a["points"])["text"] == "90°"
    # A click on the vertex takes the line's far end as its reference.
    out = placing.angular_dimension(out, (ALONG_X, (6000, 0)), (UP_Y, (6000, 0)), (7000, -700))
    assert out["annotations"][-1]["id"] == "angular_dimension_2"
    assert out["annotations"][-1]["points"][1:3] == [[0, 0, 0], [6000, 3000, 0]]
    with pytest.raises(ValueError, match="aren't parallel"):
        placing.angular_dimension(drawing, (ALONG_X, (100, 0)), (((0, 500), (900, 500)), (5, 500)),
                                  (300, 300))  # fmt: skip
    with pytest.raises(ValueError, match="away from where the lines meet"):
        placing.angular_dimension(drawing, (ALONG_X, (100, 0)), (UP_Y, (6000, 900)), (6000, 0))


def test_a_sheet_prints_the_arc_and_its_angle_upright_along_it():
    drawing = plan(angle([[0, 0, 0], [1000, 0, 0], [0, 1000, 0]], [500, 500, 0]))

    def paper(p):  # 1:50, y down the sheet
        return (100 + p[0] / 50, 200 - p[1] / 50)

    (svg,) = render_annotations(drawing["annotations"], paper, None, None, None, 420, 297)
    assert svg.startswith('<g class="angular-dimension" data-annotation="angle">')
    assert ">90°</text></g>" in svg
    # The arc starts on the first line, 14.14 mm out from the vertex at (100, 200), and its
    # label turns as the arc does at its middle (y down: 45° the other way).
    assert 'd="M114.1421,200.0000 L' in svg and 'transform="rotate(45.000 ' in svg
    # Not a linear dimension's segment: the sales sheets' dimension counts are unchanged.
    assert 'class="dimension"' not in svg


def test_a_click_selects_it_by_its_arc_and_properties_show_its_angle():
    drawing = plan(
        {"id": "dim", "kind": "dimension", "points": [[0, -2000, 0], [4000, -2000, 0]]},
        angle([[0, 0, 0], [1000, 0, 0], [0, 1000, 0]], [500, 500, 0]),
    )
    radius = math.hypot(500, 500)
    on_arc = (radius * math.cos(0.3), radius * math.sin(0.3))
    assert view_tools.annotation_at(drawing, on_arc, 20)["id"] == "angle"
    assert view_tools.annotation_at(drawing, (300, 300), 20) is None  # inside, off the arc
    assert view_tools.ANNOTATION_NAMES["angular_dimension"] == "Angular Dimension"
    lines = view_tools.annotation_lines(drawing["annotations"][1], drawing)
    assert lines[0][0] == pytest.approx((radius, 0)) and len(lines) == 3  # arc, two ticks
    shown = {
        row["key"]: row
        for _, rows in properties.annotation_palette(drawing["annotations"][1], drawing)
        for row in rows
    }
    assert shown["value"]["value"] == 90 and shown["value"]["spec"] == {"unit": "°"}
    moved = view_tools.annotation_moved(drawing["annotations"][1], 100, -50)
    assert moved["points"][0] == [100, -50, 0] and moved["points"][3] == [600, 450, 0]


def test_angular_is_on_the_dimension_panel_beside_aligned():
    dimension = dict(dict(ribbon.RIBBON)["Annotate"])["Dimension"]
    assert dimension[1] == ("Tetragon_AngularDimension", "Angular", "ribbon-angular-dimension")
    names = {command: name for command, name, _, _ in view_tools.SHORTCUTS}
    assert names["Tetragon_AngularDimension"] == "Angular Dimension"
