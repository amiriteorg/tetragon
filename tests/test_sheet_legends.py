"""Revit's Legend placed on sheets (models.SheetLegend, placing.legend_on_sheet,
sheet_composition.legend_blocks): a view's legend on several sheets, drawn from it as it is,
and a Keynote Legend by sheet keying only the keynotes of that sheet's views."""

import pytest
from pydantic import ValidationError

from tetragon import keynotes, placing
from tetragon.models import Project
from tetragon.sheet_composition import legend_blocks

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
WALL = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "height_mm": 3000, "thickness_mm": 300, "keynote": "B1"}  # fmt: skip
PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "scale": 50, "detail": "architectural"}  # fmt: skip
TABLE = "B1\tBrick wall\nC1\tFittings\n"


def project():
    plan = placing.region(PLAN, [(0, 0), (1000, 0), (1000, 1000)], fill_pattern="brick", z=1200)
    plan = placing.legend(plan, (2000, 2000), title="Materials", z=1200)
    plan = keynotes.placed(plan, [WALL], (3000, -1500), element_id="w", z=1200)
    other = keynotes.placed({**PLAN, "id": "upper", "title": "Upper"}, [WALL], (500, 500),
                            key="C1", z=1200)  # fmt: skip
    sheets = [{"id": f"s{n}", "number": f"A-10{n}", "name": f"Sheet {n}",
               "views": [{"drawing": view, "x_mm": 150, "y_mm": 120}]}
              for n, view in ((1, "plan"), (2, "upper"))]  # fmt: skip
    data = {"id": "p", "name": "P", "storeys": STOREYS, "elements": [WALL],
            "drawings": [plan, other], "sheets": sheets, "keynotes": keynotes.parsed(TABLE)}  # fmt: skip
    return Project.model_validate(data).model_dump(mode="json")


def test_a_views_legend_goes_on_several_sheets_and_moves_or_comes_off():
    data = project()
    first = placing.legend_on_sheet(data, "s1", 300, 40, "plan")  # its one legend found
    second = placing.legend_on_sheet(data, "s2", 20, 20, "plan", "legend_1")
    assert first["legends"] == [{"x_mm": 300.0, "y_mm": 40.0, "drawing": "plan",
                                 "legend": "legend_1"}]  # fmt: skip
    data["sheets"] = [first, second]
    Project.model_validate(data)
    moved = placing.legend_on_sheet(data, "s1", 310, 50, "plan", "legend_1")
    assert [(g["x_mm"], g["y_mm"]) for g in moved["legends"]] == [(310.0, 50.0)]
    assert placing.legend_on_sheet(data, "s1", drawing_id="plan", remove=True)["legends"] == []
    drawn = legend_blocks(second, data)
    assert drawn.count('class="sheet-legend"') == 1 and ">Materials</text>" in drawn


def test_a_keynote_legend_by_sheet_keys_only_its_sheets_keynotes():
    data = project()
    data["sheets"] = [placing.legend_on_sheet(data, s, 300, 40, keynotes=True)
                      for s in ("s1", "s2")]  # fmt: skip
    one, two = (legend_blocks(sheet, data) for sheet in data["sheets"])
    assert ">B1</text>" in one and ">Brick wall</text>" in one and ">C1</text>" not in one
    assert ">C1</text>" in two and ">Fittings</text>" in two and ">B1</text>" not in two
    # Its rows are the keynotes as they are: the wall's Keynote changed, the legend follows.
    data["elements"] = [{**WALL, "keynote": "C1"}]
    assert ">C1</text>" in legend_blocks(data["sheets"][0], data)


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"drawing_id": "plan", "keynotes": True}, "one of them"),
        ({}, "one of them"),
        ({"drawing_id": "nope"}, "no view nope"),
        ({"drawing_id": "upper"}, "has no legend"),
    ],
)
def test_a_legend_is_placed_where_it_can_be(kwargs, message):
    with pytest.raises(ValueError, match=message):
        placing.legend_on_sheet(project(), "s1", **kwargs)


def test_a_sheet_names_a_legend_its_view_has():
    data = project()
    data["sheets"][0]["legends"] = [{"x_mm": 10, "y_mm": 10, "drawing": "upper",
                                     "legend": "legend_1"}]  # fmt: skip
    with pytest.raises(ValidationError, match="doesn't have"):
        Project.model_validate(data)
    data["sheets"][0]["legends"] = [{"x_mm": 10, "y_mm": 10, "keynotes": True,
                                     "drawing": "plan"}]  # fmt: skip
    with pytest.raises(ValidationError, match="one of them"):
        Project.model_validate(data)


def test_the_project_browser_lists_legends_to_drag_onto_sheets():
    """Revit's Legends in the Project Browser (live.browser_tree): each view's legend and, with
    a keynote table, the Keynote Legend by sheet, after Views; none without legends."""
    from tetragon.live import browser_tree

    tree = browser_tree(project())
    assert [row["key"] for row in tree][:3] == ["views", "legends", "schedules"]
    legends = next(row for row in tree if row["key"] == "legends")
    assert [(r["key"], r["label"], r["detail"]) for r in legends["children"]] == [
        ("legend/plan/legend_1", "Materials", "Plan"),
        ("legend/keynotes", "Keynote Legend", "by sheet"),
    ]
    bare = {**project(), "keynotes": [], "drawings": [PLAN], "sheets": [],
            "elements": [{k: v for k, v in WALL.items() if k != "keynote"}]}  # fmt: skip
    assert "legends" not in [row["key"] for row in browser_tree(bare)]


def test_a_placed_legend_has_its_rectangle_on_the_sheet_to_drag():
    from tetragon import legends
    from tetragon.sheet_composition import legend_rects

    data = project()
    data["sheets"] = [placing.legend_on_sheet(data, "s1", 300, 40, "plan")]
    sheet = placing.legend_on_sheet(data, "s1", 300, 120, keynotes=True)
    rects = legend_rects(sheet, data)
    assert set(rects) == {"legend:plan:legend_1", "legend:keynotes"}
    left, top, width, height = rects["legend:plan:legend_1"]
    assert (left, top) == (300.0, 40.0) and width > 20 and height > 10
    assert rects["legend:keynotes"][:2] == (300.0, 120.0)
    assert width == pytest.approx(legends.width_of({"text": "Materials", "entries": [
        {"symbol": "fill", "label": "Brick"}]}))  # fmt: skip
