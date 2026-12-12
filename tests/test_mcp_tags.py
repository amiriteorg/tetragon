"""Tag All over MCP (tag_all_in_view): live tags that follow their elements."""

import json
import os
import sys
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.dimension_refs import resolve_drawing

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


async def test_tag_all_in_view_tags_once_and_tags_follow_their_windows(tmp_path):
    async with mcp_client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert tools["tag_all_in_view"].annotations.readOnlyHint is False
        payload(await mcp.call_tool("create_project", {"project_id": "t", "name": "Tags"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "t", "expected_revision": 0, "storeys": [STOREY],
            "elements": [WALL, *WINDOWS], "drawings": [PLAN]}))  # fmt: skip
        result = payload(await mcp.call_tool("tag_all_in_view", {
            "project_id": "t", "expected_revision": 1, "drawing_id": "plan",
            "kinds": ["window"], "label": "width_height", "offset_mm": [0, 500]}))  # fmt: skip
        assert result["tag_ids"] == ["tag_win0", "tag_win1"]
        again = payload(await mcp.call_tool("tag_all_in_view", {
            "project_id": "t", "expected_revision": 2, "drawing_id": "plan",
            "kinds": ["window"], "response": "summary"}))  # fmt: skip
        assert again["tag_ids"] == []
        # Widen a window: its tag now reads the new size, at the window's new middle.
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "t", "expected_revision": 3,
            "elements": [WALL, {**WINDOWS[0], "width_mm": 1600}, WINDOWS[1]]}))  # fmt: skip
        project = payload(await mcp.call_tool("inspect_project", {"project_id": "t"}))
        project = project.get("project", project)
        drawing = next(d for d in project["drawings"] if d["id"] == "plan")
        notes = resolve_drawing(drawing, project)["annotations"]
        first = next(n for n in notes if n["id"] == "tag_win0")
        assert first["kind"] == "note" and first["text"] == "1600 × 1500"
        assert first["points"][0][:2] == [1800, 500]
        bad = await mcp.call_tool("tag_all_in_view", {
            "project_id": "t", "expected_revision": 4, "drawing_id": "plan", "kinds": ["room"]})  # fmt: skip
        assert bad.isError
