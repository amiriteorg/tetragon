"""Revit's Detail Component and Repeating Detail (tetragon.detail_components): the contract,
their symbols, their drawing on a sheet and live, selection, Properties and MCP."""

import json
import math
import os
import sys
import typing
from contextlib import asynccontextmanager
from xml.etree import ElementTree

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import ValidationError

from tetragon import detail_components, placing
from tetragon.models import Drawing, DrawingAnnotation
from tetragon.sheet_annotations import render_annotations, render_regions

PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "scale": 20, "detail": "architectural"}  # fmt: skip
SECTION = {"id": "sec", "title": "Section", "kind": "section", "axis": "y", "position_mm": 500,
           "direction": 1, "scale": 20, "detail": "architectural"}  # fmt: skip


def checked(drawing):
    return Drawing.model_validate(drawing).model_dump(mode="json")


def test_the_library_is_the_contracts_list():
    names = typing.get_args(
        typing.get_args(DrawingAnnotation.model_fields["component"].annotation)[0]
    )
    assert set(names) == set(detail_components.COMPONENTS)


def test_older_annotations_load_and_write_unchanged():
    note = {"id": "n", "kind": "note", "text": "Bath", "points": [[0, 0, 0]]}
    dumped = DrawingAnnotation.model_validate(note).model_dump(mode="json")
    assert not {"component", "size_mm", "spacing_mm"} & set(dumped)


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"kind": "note", "text": "x", "points": [[0, 0, 0]], "component": "brick"},
         "names its component"),
        ({"kind": "detail_component", "points": [[0, 0, 0]]}, "names its component"),
        ({"kind": "detail_component", "points": [[0, 0, 0], [1, 1, 0]],
          "component": "brick"}, "one model point"),
        ({"kind": "detail_component", "points": [[0, 0, 0]], "component": "brick",
          "spacing_mm": 200}, "Only a repeating detail"),
        ({"kind": "repeating_detail", "points": [[0, 0, 0], [0.5, 0, 0]],
          "component": "brick"}, "two different model points"),
    ],
)  # fmt: skip
def test_a_detail_names_its_component_and_its_points(bad, message):
    with pytest.raises(ValidationError, match=message):
        DrawingAnnotation.model_validate({"id": "a", **bad})


def test_a_component_neither_in_the_library_nor_the_projects_families_is_refused():
    """A component names a library symbol or one of the project's detail families, so an
    unknown one is refused where both are known: by the project."""
    from tetragon.models import Project

    run = {"id": "a", "kind": "repeating_detail", "points": [[0, 0, 0], [900, 0, 0]],
           "component": "lintel"}  # fmt: skip
    drawing = {**PLAN, "annotations": [run]}
    with pytest.raises(ValidationError, match=r"Unknown detail components: \['lintel'\]"):
        Project.model_validate({"id": "p", "name": "P", "drawings": [drawing]})


@pytest.mark.parametrize("name", list(detail_components.COMPONENTS))
def test_every_symbol_draws_within_its_size(name):
    along, across = detail_components.COMPONENTS[name][1]
    shapes = detail_components.symbol(name, along, across)
    points = [p for line in shapes["lines"] for p in line]
    points += [p for poly in shapes["solids"] for p in poly]
    points += [p for poly, _ in shapes["hatches"] for p in poly]
    assert points
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    assert max(xs) - min(xs) == pytest.approx(along, abs=1e-6)
    assert max(ys) - min(ys) == pytest.approx(across, rel=0.05)


def test_a_component_stands_turned_at_its_point():
    drawing = checked(placing.detail_component(PLAN, (1000, 2000), "timber_section", 90, z=1200))
    (annotation,) = drawing["annotations"]
    assert annotation["points"] == [[1000.0, 2000.0, 1200.0]]
    assert annotation["component"] == "timber_section" and "size_mm" not in annotation
    shapes = detail_components.drawn(annotation, [(1000, 2000)])
    xs = [p[0] for line in shapes["lines"] for p in line]
    ys = [p[1] for line in shapes["lines"] for p in line]
    # 45 x 195 turned a quarter: 195 wide, 45 deep about its point.
    assert max(xs) - min(xs) == pytest.approx(195) and max(ys) - min(ys) == pytest.approx(45)
    assert (min(xs) + max(xs)) / 2 == pytest.approx(1000)


def test_a_repeating_detail_lays_bricks_with_their_joints_along_its_line():
    drawing = checked(placing.repeating_detail(PLAN, (0, 0), (2380, 0), "brick"))
    (annotation,) = drawing["annotations"]
    starts = detail_components.instances(annotation, [(0, 0), (2380, 0)])
    assert len(starts) == 10  # 228 and a 10 joint, ten in 2380
    assert starts[1][0][0] - starts[0][0][0] == pytest.approx(238)
    shapes = detail_components.drawn(annotation, [(0, 0), (2380, 0)])
    # On the line's left (above it, running +x), from the line up.
    ys = [p[1] for poly, _ in shapes["hatches"] for p in poly]
    assert min(ys) == pytest.approx(0) and max(ys) == pytest.approx(54)
    spaced = placing.repeating_detail(PLAN, (0, 0), (2380, 0), "brick", spacing=476)
    assert len(detail_components.instances(spaced["annotations"][0], [(0, 0), (2380, 0)])) == 5


def test_a_repeating_detail_runs_up_a_section_in_its_plane():
    drawing = checked(placing.repeating_detail(SECTION, (0, 0), (0, 1900), "concrete_block", z=500))
    (annotation,) = drawing["annotations"]
    # A section along y sees across (-x) and up (z), at its depth.
    assert annotation["points"] == [[0.0, 500.0, 0.0], [0.0, 500.0, 1900.0]]
    starts = detail_components.instances(annotation, [(0, 0), (0, 1900)])
    assert len(starts) == 4 and all(angle == pytest.approx(math.pi / 2) for _, angle in starts)


def test_a_detail_prints_over_the_model_with_regions_and_not_with_annotations():
    drawing = placing.detail_component(PLAN, (1000, 1000), "steel_i_section")
    drawing = placing.repeating_detail(drawing, (0, 0), (1000, 0), "batt_insulation")
    drawing = placing.repeating_detail(drawing, (0, 500), (1000, 500), "brick")
    items = checked(drawing)["annotations"]
    paper = lambda p: (p[0] / 20, -p[1] / 20)  # noqa: E731
    svg = "".join(render_regions(items, paper, 20))
    groups = list(ElementTree.fromstring(f"<svg>{svg}</svg>"))
    assert [g.get("class") for g in groups] == ["detail-component", "repeating-detail",
                                                "repeating-detail"]  # fmt: skip
    steel = list(groups[0])
    assert len(steel) == 3 and all(p.get("fill") == "#000000" for p in steel)
    assert any(p.get("class") == "fill-pattern" for p in groups[2])
    # Its I-section 200 wide at 1:20: 10 mm on paper about its point.
    xs = [float(v.split(",")[0]) for p in steel for v in p.get("d").split()[1:] if "," in v]
    assert min(xs) == pytest.approx(45) and max(xs) == pytest.approx(55)
    texts = render_annotations(items, paper, lambda *a, **k: "<text/>", None, None, 420, 297)
    assert texts == []


def test_a_click_selects_a_detail_and_highlights_its_symbols():
    from tetragon import view_tools

    drawing = checked(placing.detail_component(PLAN, (1000, 1000), "steel_i_section"))
    assert view_tools.annotation_at(drawing, (1000, 1000), 20)["kind"] == "detail_component"
    assert view_tools.annotation_at(drawing, (1600, 1000), 20) is None
    lines = view_tools.annotation_lines(drawing["annotations"][0], drawing)
    assert len(lines) == 3 and all(line[0] == line[-1] for line in lines)


def test_properties_change_its_component_size_rotation_and_spacing():
    from tetragon.properties import annotation_edited, annotation_palette

    drawing = checked(placing.repeating_detail(PLAN, (0, 0), (2000, 0), "brick"))
    annotation = drawing["annotations"][0]
    rows = {
        row["key"]: row for _, group in annotation_palette(annotation, drawing) for row in group
    }
    assert rows["component"]["value"] == "brick" and rows["size_along"]["value"] == 228
    assert rows["spacing_mm"]["value"] == 0 and "rotation_deg" not in rows
    drawing = annotation_edited(drawing, annotation["id"], "spacing_mm", 300)
    drawing = annotation_edited(drawing, annotation["id"], "size_across", 108)
    edited = checked(drawing)["annotations"][0]
    assert edited["spacing_mm"] == 300 and edited["size_mm"] == [228, 108]
    drawing = annotation_edited(drawing, annotation["id"], "component", "concrete_block")
    edited = checked(drawing)["annotations"][0]
    assert edited["component"] == "concrete_block" and "size_mm" not in edited
    with pytest.raises(ValueError, match="no rotation_deg"):
        annotation_edited(drawing, annotation["id"], "rotation_deg", 45)
    with pytest.raises(ValueError, match="No detail component"):
        annotation_edited(drawing, annotation["id"], "component", "lintel")


def test_component_and_repeating_detail_are_on_the_annotate_tabs_detail_panel():
    from tetragon import ribbon, view_tools

    detail = dict(dict(ribbon.RIBBON)["Annotate"])["Detail"]
    commands = [button[0] for button in detail]
    assert "Tetragon_DetailComponent" in commands and "Tetragon_RepeatingDetail" in commands
    names = {command: name for command, name, *_ in view_tools.SHORTCUTS}
    assert names["Tetragon_DetailComponent"] == "Detail Component"
    assert names["Tetragon_RepeatingDetail"] == "Repeating Detail"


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


async def test_mcp_places_a_component_and_a_repeating_detail(tmp_path):
    async with mcp_client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert tools["add_detail_component"].annotations.readOnlyHint is False
        payload(await mcp.call_tool("create_project", {"project_id": "d", "name": "Details"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "d", "expected_revision": 0, "drawings": [SECTION]}))  # fmt: skip
        one = payload(await mcp.call_tool("add_detail_component", {
            "project_id": "d", "expected_revision": 1, "drawing_id": "sec",
            "component": "steel_i_section", "points": [[-2000, 3000]], "rotation_deg": 90,
            "response": "summary"}))  # fmt: skip
        assert one["annotation"]["points"] == [[2000.0, 500.0, 3000.0]]
        run = payload(await mcp.call_tool("add_detail_component", {
            "project_id": "d", "expected_revision": 2, "drawing_id": "sec",
            "component": "brick", "points": [[0, 0], [0, 3000]], "spacing_mm": 75,
            "size_mm": [228, 108], "response": "summary"}))  # fmt: skip
        assert run["annotation"]["kind"] == "repeating_detail"
        assert run["annotation"]["spacing_mm"] == 75
        refused = await mcp.call_tool("add_detail_component", {
            "project_id": "d", "expected_revision": 3, "drawing_id": "sec",
            "component": "brick", "points": [[0, 0]], "spacing_mm": 75})  # fmt: skip
        assert refused.isError and "Only a repeating detail" in refused.content[0].text
