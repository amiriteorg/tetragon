"""Revit's Legend (tetragon.legends): the contract, keying what a view draws, its layout at its
size on paper, its drawing on a sheet, selection, Properties and MCP."""

import json
import os
import sys
from contextlib import asynccontextmanager
from xml.etree import ElementTree

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import ValidationError

from tetragon import legends, placing
from tetragon.models import Drawing, DrawingAnnotation, LegendEntry
from tetragon.sheet_annotations import render_annotations, render_legends

PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "scale": 50, "detail": "architectural"}  # fmt: skip
SQUARE = [(0, 0), (2000, 0), (2000, 1000), (0, 1000)]


def checked(drawing):
    return Drawing.model_validate(drawing).model_dump(mode="json")


def detailed():
    drawing = placing.region(PLAN, SQUARE, fill_pattern="brick", z=1200)
    drawing = placing.region(drawing, SQUARE, fill_pattern="solid", fill_color="#808080", z=1200)
    drawing = placing.region(drawing, SQUARE, fill_pattern="brick", z=1200)  # keyed once
    drawing = placing.detail_line(drawing, [(0, 0), (1000, 0)], "dashed", 1200)
    drawing = placing.detail_component(drawing, (500, 500), "steel_i_section", z=1200)
    drawing = placing.repeating_detail(drawing, (0, -500), (2000, -500), "brick", z=1200)
    return checked(drawing)


@pytest.mark.parametrize(
    "row, message",
    [
        ({"symbol": "component", "label": "Steel"}, "names its component"),
        ({"symbol": "fill", "label": "Brick", "component": "brick"}, "names its component"),
        ({"symbol": "line", "label": "None", "line_style": "invisible"}, "visible line"),
        ({"symbol": "fill", "label": "  "}, "says what"),
    ],
)
def test_a_row_names_its_swatch_and_says_what_it_means(row, message):
    with pytest.raises(ValidationError, match=message):
        LegendEntry.model_validate(row)


def test_only_a_legend_has_rows_and_it_stands_at_one_model_point():
    row = {"symbol": "fill", "label": "Brick", "fill_pattern": "brick"}
    with pytest.raises(ValidationError, match="has its rows"):
        DrawingAnnotation.model_validate({"id": "l", "kind": "legend", "points": [[0, 0, 0]]})
    with pytest.raises(ValidationError, match="has its rows"):
        DrawingAnnotation.model_validate(
            {"id": "n", "kind": "note", "text": "x", "points": [[0, 0, 0]], "entries": [row]}
        )
    with pytest.raises(ValidationError, match="one model point"):
        DrawingAnnotation.model_validate(
            {"id": "l", "kind": "legend", "points": [[0, 0, 0], [1, 0, 0]], "entries": [row]}
        )
    note = {"id": "n", "kind": "note", "text": "Bath", "points": [[0, 0, 0]]}
    assert "entries" not in DrawingAnnotation.model_validate(note).model_dump(mode="json")


def test_a_legend_keys_what_its_view_draws_once_each():
    rows = legends.entries_for(detailed())
    assert [(r["symbol"], r["label"]) for r in rows] == [
        ("fill", "Brick"), ("fill", "Solid fill"), ("line", "Dash"),
        ("component", "Steel I-section"), ("component", "Brick"),
    ]  # fmt: skip
    assert rows[1]["fill_color"] == "#808080"
    with pytest.raises(ValueError, match="no filled regions"):
        placing.legend(PLAN, (0, 0))


def test_a_legend_is_laid_out_on_paper_a_row_at_a_time():
    drawing = checked(placing.legend(detailed(), (3000, 1000), z=1200))
    legend = drawing["annotations"][-1]
    assert legend["points"] == [[3000.0, 1000.0, 1200.0]] and legend["text"] == "Legend"
    drawn = legends.layout(legend)
    (x0, y0), _, (x1, y1), _ = drawn["frame"]
    rows = len(legend["entries"])
    assert (x0, y0) == (0, 0) and y1 == pytest.approx(
        -(2 * legends.PAD_MM + legends.TITLE_MM * 1.6 + rows * legends.ROW_MM)
    )
    assert x1 == pytest.approx(legends.width_of(legend))
    labels = [t for t in drawn["texts"] if not t[4]]
    assert [t[2] for t in labels] == [e["label"] for e in legend["entries"]]
    # One solid swatch, a hatched one; the steel's solids and the brick's hatch, fitted in.
    assert drawn["fills"] == [(drawn["fills"][0][0], "#808080")]
    sw, sh = legends.SWATCH_MM
    for poly in drawn["solids"]:
        assert all(legends.PAD_MM - 1e-6 <= x <= legends.PAD_MM + sw + 1e-6 for x, _ in poly)


def test_a_legend_prints_over_the_rest_at_its_size_on_paper():
    drawing = checked(placing.legend(detailed(), (3000, 1000), title="Materials", z=1200))
    items = drawing["annotations"]
    paper = lambda p: (p[0] / 50, -p[1] / 50)  # noqa: E731
    texts = render_annotations(items, paper, lambda *a, **k: "<text/>", None, None, 420, 297)
    assert not any("legend" in t for t in texts)  # render_legends draws it
    (svg,) = render_legends(items, paper, 50)
    group = ElementTree.fromstring(svg)
    assert group.get("class") == "legend"
    frame = group[0]
    assert frame.get("class") == "legend-frame" and frame.get("fill") == "#ffffff"
    corner = frame.get("d").split()[1]
    assert corner == "60.000,-20.000"  # its top left corner at its point on paper
    words = [t.text for t in group.iter("text")]
    assert words[0] == "Materials" and "Steel I-section" in words


def test_a_click_in_its_box_selects_it_and_properties_retitle_it():
    from tetragon import view_tools
    from tetragon.properties import annotation_edited, annotation_palette

    drawing = checked(placing.legend(detailed(), (3000, 1000), z=1200))
    legend = drawing["annotations"][-1]
    # 1:50: its box runs right and down from its corner, its paper size times 50.
    assert view_tools.annotation_at(drawing, (3200, 900), 20)["kind"] == "legend"
    assert view_tools.annotation_at(drawing, (2900, 900), 20) is None
    rows = {r["key"]: r for _, group in annotation_palette(legend, drawing) for r in group}
    assert rows["text"]["value"] == "Legend" and rows["text"]["editable"]
    drawing = annotation_edited(drawing, legend["id"], "text", "Key")
    assert checked(drawing)["annotations"][-1]["text"] == "Key"


@asynccontextmanager
async def mcp_client(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


async def test_mcp_keys_a_view_or_takes_the_rows_it_is_given(tmp_path):
    async with mcp_client(tmp_path) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "g", "name": "Legend"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "g", "expected_revision": 0, "drawings": [detailed()]}))  # fmt: skip
        keyed = payload(await mcp.call_tool("add_legend", {
            "project_id": "g", "expected_revision": 1, "drawing_id": "plan",
            "point": [3000, 1000], "response": "summary"}))  # fmt: skip
        assert len(keyed["annotation"]["entries"]) == 5
        given = payload(await mcp.call_tool("add_legend", {
            "project_id": "g", "expected_revision": 2, "drawing_id": "plan",
            "point": [6000, 1000], "title": "Walls", "entries": [
                {"symbol": "fill", "label": "New brick", "fill_pattern": "brick",
                 "fill_color": "#b04030"}], "response": "summary"}))  # fmt: skip
        assert given["annotation"]["entries"][0]["fill_color"] == "#b04030"
        refused = await mcp.call_tool("add_legend", {
            "project_id": "g", "expected_revision": 3, "drawing_id": "plan",
            "point": [0, 0], "entries": [{"symbol": "component", "label": "x"}]})  # fmt: skip
        assert refused.isError and "names its component" in refused.content[0].text
