"""The MCP server's read-only resources and completions (the MCP audit's C2): a project's
summary, one element's record, one kind's schema, the render presets, and completion of
their project_id, element_id and kind."""

import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError
from mcp.types import ResourceTemplateReference

WALL = {"id": "w1", "kind": "wall", "storey": "g", "start": [0, 0], "end": [4000, 0],
        "height_mm": 3000, "thickness_mm": 300}  # fmt: skip
STOREY = {"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}


def text(result):
    return json.loads(result.contents[0].text)


async def test_resources_read_a_projects_summary_an_element_and_a_kinds_schema(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=["-m", "tetragon.server"],
                                   env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)})  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        await mcp.call_tool("create_project", {"project_id": "home", "name": "Home"})
        await mcp.call_tool("apply_building_changes", {
            "project_id": "home", "expected_revision": 0, "storeys": [STOREY],
            "elements": [WALL]})  # fmt: skip
        listed = {str(r.uri) for r in (await mcp.list_resources()).resources}
        assert {"tetragon://projects", "tetragon://render/presets"} <= listed
        templates = {t.uriTemplate for t in (await mcp.list_resource_templates()).resourceTemplates}
        assert {"tetragon://projects/{project_id}",
                "tetragon://projects/{project_id}/elements/{element_id}",
                "tetragon://schema/element/{kind}"} <= templates  # fmt: skip

        projects = text(await mcp.read_resource("tetragon://projects"))
        assert [p["id"] for p in projects] == ["home"]
        summary = text(await mcp.read_resource("tetragon://projects/home"))
        assert summary["name"] == "Home" and summary["revision"] == 1
        wall = text(await mcp.read_resource("tetragon://projects/home/elements/w1"))
        assert wall["kind"] == "wall" and wall["end"] == [4000.0, 0.0]
        schema = text(await mcp.read_resource("tetragon://schema/element/form"))
        assert "outline" in schema["properties"] and len(json.dumps(schema)) < 20000
        presets = text(await mcp.read_resource("tetragon://render/presets"))
        assert set(presets["quality_presets"]) == {"preview", "final", "hero"}
        with pytest.raises(McpError, match="There is no element nope in home"):
            await mcp.read_resource("tetragon://projects/home/elements/nope")

        def ref(uri):
            return ResourceTemplateReference(type="ref/resource", uri=uri)

        done = await mcp.complete(ref("tetragon://projects/{project_id}"),
                                  {"name": "project_id", "value": "ho"})  # fmt: skip
        assert done.completion.values == ["home"]
        done = await mcp.complete(ref("tetragon://projects/{project_id}/elements/{element_id}"),
                                  {"name": "element_id", "value": "w"},
                                  context_arguments={"project_id": "home"})  # fmt: skip
        assert done.completion.values == ["w1"]
        done = await mcp.complete(ref("tetragon://schema/element/{kind}"),
                                  {"name": "kind", "value": "curt"})  # fmt: skip
        assert done.completion.values == ["curtain_system"]
