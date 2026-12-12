"""The MCP server's workflow prompts (the MCP audit's C3): each lists, renders with its
arguments and names only tools the server has."""

import os
import re
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

WORKFLOWS = {
    "refine_facade_from_photos": {"project_id": "home", "wall_id": "w1"},
    "classical_detailing": {"project_id": "home"},
    "drawing_set": {"project_id": "home", "paper": "A2", "scale": "50"},
    "photoreal_render": {"project_id": "home", "look": "summer-morning"},
    "package_for_handover": {"project_id": "home", "revision_label": "B"},
    "audit_against_photos": {"project_id": "home"},
}


async def test_workflow_prompts_render_and_name_only_real_tools(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=["-m", "tetragon.server"],
                                   env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)})  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        tools = {t.name for t in (await mcp.list_tools()).tools}
        prompts = {p.name for p in (await mcp.list_prompts()).prompts}
        assert set(WORKFLOWS) <= prompts
        for name, arguments in WORKFLOWS.items():
            result = await mcp.get_prompt(name, arguments)
            text = result.messages[0].content.text
            for value in arguments.values():
                assert value in text, (name, value)
            # Every snake_case word with a tool's shape is one of the server's tools or prompts.
            named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", text))
            words = {
                "wall_id",
                "project_id",
                "context_radius_m",
                "override_reason",
                "revision_label",
            }
            assert named - words <= tools | prompts, (name, named - words - tools - prompts)
