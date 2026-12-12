"""Revit's Filled Region and Masking Region: the project contract, their patterns and line
styles, and their drawing on a sheet, which a live view draws with the same lines."""

import math
import re
from xml.etree import ElementTree

import pytest

from tetragon import detailing, placing
from tetragon.models import Drawing, DrawingAnnotation
from tetragon.sheet_annotations import render_annotations, render_regions

SQUARE = [[0, 0, 0], [4000, 0, 0], [4000, 3000, 0], [0, 3000, 0]]
ELL = [(0, 0), (4000, 0), (4000, 1500), (1500, 1500), (1500, 3000), (0, 3000)]


def plan(annotations, **extra):
    return Drawing.model_validate(
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "detail": "architectural",
         "annotations": annotations, **extra}
    )  # fmt: skip


def test_regions_are_optional_fields_older_annotations_load_unchanged():
    old = {"id": "n", "kind": "note", "text": "Bath", "points": [[0, 0, 0]]}
    note = DrawingAnnotation.model_validate(old)
    assert (note.fill_pattern, note.fill_color, note.line_style) == (
        "diagonal_crosshatch", "#000000", "thin",
    )  # fmt: skip
    region = DrawingAnnotation(id="r", kind="filled_region", points=SQUARE, fill_pattern="brick")
    assert DrawingAnnotation.model_validate_json(region.model_dump_json()) == region
    masking = DrawingAnnotation(
        id="m", kind="masking_region", points=SQUARE, line_style="invisible"
    )
    assert plan([region.model_dump(), masking.model_dump()]).annotations[1].kind == "masking_region"


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"kind": "note", "text": "x", "fill_pattern": "solid"}, "only to filled regions"),
        ({"kind": "masking_region", "fill_color": "#ff0000"}, "only to filled regions"),
        ({"kind": "dimension", "points": SQUARE[:2], "line_style": "wide"}, "only to regions"),
        ({"kind": "filled_region", "points": SQUARE[:2]}, "at least three model points"),
        ({"kind": "filled_region", "space": "paper"}, "at least three model points"),
        ({"kind": "filled_region", "fill_color": "black"}, "pattern"),
        ({"kind": "filled_region", "fill_pattern": "tartan"}, "fill_pattern"),
    ],
)
def test_region_fields_belong_to_regions(bad, message):
    with pytest.raises(ValueError, match=message):
        DrawingAnnotation.model_validate({"id": "a", "points": SQUARE, **bad})


def test_a_region_is_a_simple_polygon_in_its_own_view():
    bowtie = [[0, 0, 0], [1000, 1000, 0], [1000, 0, 0], [0, 1000, 0], [500, 1200, 0]]
    with pytest.raises(ValueError, match="Region r in its view: Polygon must not intersect"):
        plan([{"id": "r", "kind": "filled_region", "points": bowtie}])
    # In an elevation along y it is drawn across x and z: a vertical square is fine there,
    # a plan's square seen edge on is not.
    upright = [[0, 0, 0], [3000, 0, 0], [3000, 0, 2000], [0, 0, 2000]]
    facade = {"id": "f", "title": "F", "kind": "elevation", "axis": "y", "detail": "architectural"}
    Drawing.model_validate({**facade, "annotations": [{"id": "r", "kind": "filled_region",
                                                        "points": upright}]})  # fmt: skip
    with pytest.raises(ValueError, match="Region r in its view: Polygon points must be unique"):
        Drawing.model_validate({**facade, "annotations": [{"id": "r", "kind": "masking_region",
                                                            "points": SQUARE}]})  # fmt: skip


def test_area_and_triangles_of_a_concave_region():
    assert detailing.area(ELL) == 4000 * 1500 + 1500 * 1500
    triangles = detailing.triangles(ELL)
    assert len(triangles) == len(ELL) - 2
    assert sum(detailing.area([ELL[i] for i in t]) for t in triangles) == pytest.approx(
        detailing.area(ELL)
    )
    # Clockwise too, as a user may sketch it.
    clockwise = ELL[::-1]
    assert sum(
        detailing.area([clockwise[i] for i in t]) for t in detailing.triangles(clockwise)
    ) == pytest.approx(detailing.area(ELL))


@pytest.mark.parametrize("name", [n for n in detailing.FILL_PATTERNS if n != "solid"])
def test_every_pattern_lies_inside_its_region(name):
    lines = detailing.pattern(name, ELL, 100, 100)
    assert lines, name
    for a, b in lines:
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        assert (
            detailing.inside(middle, ELL)
            or min(abs(middle[0] - 1500), abs(middle[1] - 1500)) < 1e-6
        ), (name, a, b)
    assert detailing.pattern(name, ELL, 100, 100) == lines  # the same every time


def test_a_pattern_prints_where_it_draws_live():
    """Live, a plan's region is drawn in model mm (unit = the scale); on its sheet in paper
    mm. Mapped to paper, the live lines are the printed lines, for drafting and model
    patterns alike."""
    scale, left, top = 50, 37.0, 41.0

    def paper(p):  # a plan's sheet: x right, y down
        return left + p[0] / scale, top - p[1] / scale

    for name in ("diagonal_crosshatch", "brick", "concrete", "insulation"):
        live = detailing.pattern(name, ELL, scale, scale)
        on_paper = [(x, -y) for x, y in map(paper, ELL)]
        printed = detailing.pattern(name, on_paper, 1.0, scale)
        assert len(live) == len(printed), name
        for (a, b), (c, d) in zip(live, printed, strict=True):
            for p, q in ((a, c), (b, d)):
                x, y = paper(p)
                assert math.dist((x, -y), q) < 1e-6, (name, p, q)


def test_patterns_keep_their_size_on_paper_and_coarsen_rather_than_flood():
    def spacing(lines):  # of horizontal lines
        ys = sorted({round(a[1], 6) for a, b in lines if abs(a[1] - b[1]) < 1e-9})
        return min(b - a for a, b in zip(ys, ys[1:], strict=False))

    # Horizontal: 1.5 mm on paper, at any scale.
    assert spacing(detailing.pattern("horizontal", ELL, 50, 50)) == pytest.approx(75)
    assert spacing(detailing.pattern("horizontal", ELL, 100, 100)) == pytest.approx(150)
    # Brick is 75 mm courses in the building, at 1:20 as at 1:50; at 1:200 they would be
    # 0.375 mm apart on paper, so it draws every other course.
    assert spacing(detailing.pattern("brick", ELL, 20, 20)) == pytest.approx(75)
    assert spacing(detailing.pattern("brick", ELL, 50, 50)) == pytest.approx(75)
    assert spacing(detailing.pattern("brick", ELL, 200, 200)) == pytest.approx(150)
    huge = [(0, 0), (1e6, 0), (1e6, 1e6), (0, 1e6)]
    assert len(detailing.pattern("concrete", huge, 1, 100)) <= 2 * detailing.MOST_CELLS


def test_dashes_run_on_round_corners():
    pieces = detailing.dashes([(0, 0), (3, 0), (3, 3)], 2, 1)
    # 2 on, 1 off: the second dash starts at the corner and runs 2 up.
    assert pieces == [((0, 0), (2, 0)), ((3, 0), (3, 2))]
    square = detailing.dashes([(0, 0), (10, 0), (10, 10), (0, 10)], 2, 1, closed=True)
    assert sum(math.dist(a, b) for a, b in square) == pytest.approx(13 * 2 + 1)


def regions_svg(annotations, scale=50):
    drawing = plan(annotations).model_dump(mode="json")
    return "".join(render_regions(drawing["annotations"], lambda p: (p[0] / scale, -p[1] / scale),
                                  scale))  # fmt: skip


def test_regions_print_their_fill_pattern_and_boundary():
    solid = {"id": "s", "kind": "filled_region", "points": SQUARE, "fill_pattern": "solid",
             "fill_color": "#c0c0c0", "line_style": "wide"}  # fmt: skip
    hatched = {"id": "h", "kind": "filled_region", "points": SQUARE, "line_style": "dashed"}
    masking = {"id": "m", "kind": "masking_region", "points": SQUARE, "line_style": "invisible"}
    root = ElementTree.fromstring(f"<svg>{regions_svg([solid, hatched, masking])}</svg>")
    groups = list(root)
    assert [(g.get("class"), g.get("data-annotation")) for g in groups] == [
        ("filled-region", "s"), ("filled-region", "h"), ("masking-region", "m"),
    ]  # fmt: skip
    fill, boundary = list(groups[0])
    assert fill.get("fill") == "#c0c0c0" and boundary.get("stroke-width") == "0.5"
    pattern, boundary = list(groups[1])
    assert pattern.get("class") == "fill-pattern" and pattern.get("stroke") == "#000000"
    assert len(re.findall("M", pattern.get("d"))) == len(
        detailing.pattern("diagonal_crosshatch", [(x / 50, y / 50) for x, y, _ in SQUARE], 1, 50)
    )
    assert boundary.get("stroke-dasharray") == "2 1"
    # A masking region is opaque white, here without a boundary.
    (mask,) = list(groups[2])
    assert mask.get("fill") == "#ffffff" and mask.get("stroke") == "none"


def test_other_annotations_leave_regions_to_render_regions():
    region = {"id": "r", "kind": "masking_region", "points": SQUARE}
    note = {"id": "n", "kind": "note", "text": "Store", "points": [[100, 100, 0]]}
    drawing = plan([region, note]).model_dump(mode="json")
    texts = []
    output = render_annotations(
        drawing["annotations"], lambda p: (p[0] / 50, -p[1] / 50),
        lambda x, y, value, *_, **__: texts.append(value) or f"<text>{value}</text>",
        None, None, 420, 297,
    )  # fmt: skip
    assert texts == ["Store"] and len(output) == 1


def test_a_dimension_string_draws_a_segment_between_each_pair_of_its_references():
    string = {"id": "d", "kind": "dimension", "offset_mm": [0, 10],
              "points": [[0, -600, 0], [1200, -600, 0], [6000, -600, 0]]}  # fmt: skip
    drawing = plan([string]).model_dump(mode="json")
    drawn = []
    render_annotations(
        drawing["annotations"], lambda p: (p[0] / 50, -p[1] / 50), None,
        lambda a, b, offset, **_: drawn.append((a, b, offset)), None, 420, 297,
    )  # fmt: skip
    assert drawn == [((0, 12), (24, 12), 10), ((24, 12), (120, 12), 10)]


def test_placing_a_region_closes_and_checks_its_boundary():
    drawing = plan([]).model_dump(mode="json")
    ring = [(0, 0), (4000, 0), (4000, 3000), (0, 3000), (0.4, 0.2)]
    placed = placing.region(drawing, ring, fill_pattern="concrete", line_style="medium")
    region = placed["annotations"][-1]
    assert region["id"] == "filled_region_1" and len(region["points"]) == 4
    assert (region["fill_pattern"], region["line_style"]) == ("concrete", "medium")
    masked = placing.region(placed, ring[:4], "masking_region")["annotations"][-1]
    assert masked["id"] == "masking_region_1" and "fill_pattern" not in masked
    Drawing.model_validate({**placed, "annotations": [*placed["annotations"], masked]})
    with pytest.raises(ValueError, match="at least three"):
        placing.region(drawing, ring[:2])
    with pytest.raises(ValueError, match="intersect"):
        placing.region(drawing, [(0, 0), (3000, 0), (0, 1000), (1000, 1000)])
    with pytest.raises(ValueError, match="No fill pattern"):
        placing.region(drawing, ring[:4], fill_pattern="tartan")


def test_region_area_is_read_in_its_view():
    facade = {"axis": "y", "direction": -1}
    upright = [[0, 0, 0], [3000, 0, 0], [3000, 0, 2000], [0, 0, 2000]]
    assert detailing.region_area_mm2({"points": upright}, facade) == 6_000_000
    assert detailing.region_area_mm2({"points": SQUARE}, {"axis": "z"}) == 12_000_000


def test_region_is_revits_split_button_on_the_annotate_tab():
    from tetragon import ribbon, view_tools

    annotate = dict(ribbon.RIBBON)["Annotate"]
    assert [panel for panel, _ in annotate][:2] == ["Dimension", "Detail"]
    assert ("Tetragon_FilledRegion", "Region", "ribbon-filled-region") in dict(annotate)["Detail"]
    assert ribbon.MENUS["Tetragon_FilledRegion"] == (
        "Tetragon_FilledRegion", "Tetragon_MaskingRegion",
    )  # fmt: skip
    names = {command: name for command, name, *_ in view_tools.SHORTCUTS}
    assert names["Tetragon_FilledRegion"] == "Filled Region"
    assert names["Tetragon_MaskingRegion"] == "Masking Region"


def test_detail_lines_take_a_visible_line_style():
    from tetragon import properties, view_tools

    drawing = plan([]).model_dump(mode="json")
    drawing = placing.detail_line(drawing, [(0, 0), (3000, 0)], "dashed")
    drawing = placing.detail_line(drawing, placing.rectangle((0, 1000), (2000, 2500)), "wide")
    line, box = drawing["annotations"]
    assert line["id"] == "detail_line_1" and box["points"][0] == box["points"][-1]
    assert len(box["points"]) == 5 and box["line_style"] == "wide"
    plan(drawing["annotations"])
    for bad, message in (
        ({"line_style": "invisible"}, "visible line style"),
        ({"points": [[0, 0, 0], [0, 0, 0]]}, "distinct consecutive"),
        ({"space": "paper", "points": [[20, 20, 0], [40, 20, 0]]}, "model points"),
    ):
        with pytest.raises(ValueError, match=message):
            DrawingAnnotation.model_validate({**line, **bad})
    with pytest.raises(ValueError, match="two different points"):
        placing.detail_line(drawing, [(0, 0), (0.5, 0)])
    with pytest.raises(ValueError, match="apart in both"):
        placing.rectangle((0, 0), (1000, 0))
    with pytest.raises(ValueError, match="No line style"):
        placing.detail_line(drawing, [(0, 0), (1000, 0)], "invisible")
    full = plan(drawing["annotations"]).model_dump(mode="json")["annotations"]
    svg = "".join(
        render_annotations(full, lambda p: (p[0] / 50, -p[1] / 50), None, None, None, 420, 297)
    )
    paths = ElementTree.fromstring(f"<svg>{svg}</svg>").findall("path")
    assert [(p.get("class"), p.get("stroke-width"), p.get("stroke-dasharray")) for p in paths] == [
        ("detail-line", "0.18", "2 1"), ("detail-line", "0.5", None),
    ]  # fmt: skip
    assert view_tools.annotation_at(drawing, (1500, 30), 50)["id"] == "detail_line_1"
    assert view_tools.annotation_at(drawing, (2000, 1800), 50)["id"] == "detail_line_2"
    shown = {r["key"]: r for _, rows in properties.annotation_palette(box, drawing) for r in rows}
    assert (
        shown["length"]["value"] == 7000
        and "invisible" not in shown["line_style"]["spec"]["values"]
    )
    edited = properties.annotation_edited(drawing, "detail_line_1", "line_style", "hidden")
    assert edited["annotations"][0]["line_style"] == "hidden"
    with pytest.raises(ValueError, match="No line style"):
        properties.annotation_edited(drawing, "detail_line_1", "line_style", "invisible")


def test_detail_line_is_revits_dl_on_the_detail_panel():
    from tetragon import ribbon, view_tools

    detail = dict(dict(ribbon.RIBBON)["Annotate"])["Detail"]
    # Revit's order: Detail Line, Region, Component (and Repeating Detail), then Legend,
    # Revision Cloud and Detail Group.
    assert [b[0] for b in detail] == [
        "Tetragon_DetailLine", "Tetragon_FilledRegion", "Tetragon_DetailComponent",
        "Tetragon_RepeatingDetail", "Tetragon_Legend", "Tetragon_RevisionCloud",
        "Tetragon_DetailGroup",
    ]  # fmt: skip
    assert ribbon.size(detail[0]) == "large"
    keys = {command: keys for command, _, keys, _ in view_tools.SHORTCUTS}
    assert keys["Tetragon_DetailLine"] == "D, L"
