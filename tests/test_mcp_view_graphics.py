"""Visibility/Graphics and view templates over MCP (set_view_graphics, set_view_template,
apply_view_template)."""

import json
import os
import sys
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

STOREY = {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000}
WALL = {"id": "w", "kind": "wall", "storey": "f0", "start": [0, 0], "end": [8000, 0],
        "height_mm": 3000, "thickness_mm": 360}  # fmt: skip
WINDOWS = [
    {"id": f"win{i}", "kind": "window", "storey": "f0", "host": "w", "offset_mm": 1000 + 3000 * i,
     "width_mm": 1200, "height_mm": 1500, "sill_mm": 900}
    for i in range(2)
]  # fmt: skip
PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "detail": "architectural"}  # fmt: skip


@asynccontextmanager
async def mcp_client(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


async def test_view_graphics_and_templates_over_mcp(tmp_path):
    async with mcp_client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        for name in ("set_view_graphics", "set_view_template", "apply_view_template"):
            assert tools[name].annotations.readOnlyHint is False
        payload(await mcp.call_tool("create_project", {"project_id": "t", "name": "VG"}))
        second = {**PLAN, "id": "plan2", "title": "Plan 2"}
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "t", "expected_revision": 0, "storeys": [STOREY],
            "elements": [WALL, *WINDOWS], "drawings": [PLAN, second]}))  # fmt: skip
        result = payload(await mcp.call_tool("set_view_graphics", {
            "project_id": "t", "expected_revision": 1, "drawing_id": "plan",
            "hide_categories": ["window"], "halftone_categories": ["wall"],
            "response": "summary"}))  # fmt: skip
        assert result["graphics"]["hidden_categories"] == ["window"]
        assert result["graphics"]["halftone_categories"] == ["wall"]
        made = payload(await mcp.call_tool("set_view_template", {
            "project_id": "t", "expected_revision": 2, "name": "No windows",
            "from_drawing_id": "plan", "response": "summary"}))  # fmt: skip
        assert made["template_id"] == "vt_no_windows"
        payload(await mcp.call_tool("apply_view_template", {
            "project_id": "t", "expected_revision": 3, "drawing_ids": ["plan2"],
            "template_id": "vt_no_windows"}))  # fmt: skip
        refused = await mcp.call_tool("set_view_graphics", {
            "project_id": "t", "expected_revision": 4, "drawing_id": "plan2",
            "show_categories": ["window"]})  # fmt: skip
        assert refused.isError  # its categories are the template's
        hidden = payload(await mcp.call_tool("set_view_graphics", {
            "project_id": "t", "expected_revision": 4, "drawing_id": "plan2",
            "hide_elements": ["win0"], "response": "summary"}))  # fmt: skip
        assert hidden["graphics"] == {"hidden_categories": ["window"],
                                      "halftone_categories": ["wall"],
                                      "hidden_elements": ["win0"], "template": "vt_no_windows"}  # fmt: skip
        # Removing the template leaves its views with its categories as their own.
        payload(await mcp.call_tool("set_view_template", {
            "project_id": "t", "expected_revision": 5, "template_id": "vt_no_windows",
            "remove": True}))  # fmt: skip
        project = payload(await mcp.call_tool("inspect_project", {"project_id": "t"}))
        project = project.get("project", project)
        plan2 = next(d for d in project["drawings"] if d["id"] == "plan2")
        assert "view_template" not in plan2 and plan2["hidden_categories"] == ["window"]
        assert not project.get("view_templates")
