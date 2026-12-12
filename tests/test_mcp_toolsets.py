"""MCP toolsets (the MCP audit's C5): TETRAGON_MCP_TOOLSETS registers only some groups of
tools, and core; unset or "all" registers every tool, as before."""

import os
import re
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.server import TOOLS, TOOLSETS, create_server, selected_toolsets

# A value for every argument the prompts take.
ARGUMENTS = {"address": "Rådhuspladsen 1", "project_id": "home", "wall_id": "w1",
             "paper": "A2", "scale": "50", "look": "summer-day", "revision_label": "B"}  # fmt: skip
# Snake_case words in prompt text that are arguments, not tools.
WORDS = {"wall_id", "project_id", "context_radius_m", "override_reason", "revision_label",
         "storey_height_mm", "roof_type"}  # fmt: skip


def server(tmp_path, toolsets):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    return create_server(Tetragon(Settings(workspace=tmp_path)), toolsets=toolsets)


def test_every_tool_is_in_exactly_one_toolset():
    named = [n for tools in TOOLSETS.values() for n in tools]
    assert len(named) == len(set(named))
    assert set(named) == set(TOOLS)


def test_the_value_names_toolsets_core_is_always_loaded_and_typos_are_refused():
    assert selected_toolsets(None) == selected_toolsets("") == set(TOOLSETS)
    assert selected_toolsets("all") == selected_toolsets("render, all") == set(TOOLSETS)
    assert selected_toolsets("render") == {"core", "render"}
    assert selected_toolsets(" site ,render,") == {"core", "site", "render"}
    with pytest.raises(ValueError, match="Unknown MCP toolset rendr; .*all or core, site"):
        selected_toolsets("site,rendr")


async def test_all_registers_every_tool_and_a_subset_only_its_own(tmp_path):
    every = {t.name for t in await server(tmp_path, None).list_tools()}
    assert every == set(TOOLS)
    assert {t.name for t in await server(tmp_path, "all").list_tools()} == every
    mcp = server(tmp_path, "render")
    assert {t.name for t in await mcp.list_tools()} == set(TOOLSETS["core"] + TOOLSETS["render"])
    assert "only the toolsets core, render" in mcp.instructions
    assert "only the toolsets" not in server(tmp_path, None).instructions
    # The resources don't depend on the tools.
    assert len(await mcp.list_resource_templates()) == len(
        await server(tmp_path, None).list_resource_templates()
    )


@pytest.mark.parametrize("toolset", [None, *TOOLSETS])
async def test_a_prompt_is_offered_only_with_every_tool_it_names(tmp_path, toolset):
    """Under each toolset alone (and under all), every prompt offered names only tools the
    server registered, so no workflow sends an agent to a tool it hasn't got."""
    mcp = server(tmp_path, toolset)
    tools = {t.name for t in await mcp.list_tools()}
    prompts = {p.name: p for p in await mcp.list_prompts()}
    assert "reconstruct_building" in prompts
    for name, prompt in prompts.items():
        arguments = {a.name: ARGUMENTS[a.name] for a in prompt.arguments or []}
        text = (await mcp.get_prompt(name, arguments)).messages[0].content.text
        named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", text)) - WORDS
        assert named <= tools | set(prompts), (toolset, name, named - tools - set(prompts))
    if toolset is None:
        assert len(prompts) == 8


async def test_the_environment_variable_selects_them_over_stdio(tmp_path):
    env = {**os.environ, "TETRAGON_WORKSPACE": str(tmp_path), "TETRAGON_MCP_TOOLSETS": "site"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "tetragon.server"], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = {t.name for t in (await client.list_tools()).tools}
        prompts = {p.name for p in (await client.list_prompts()).prompts}
    assert tools == set(TOOLSETS["core"] + TOOLSETS["site"])
    # refine_facade_from_photos writes a facade spec (modelling): not offered here.
    assert prompts == {"reconstruct_building"}


def test_the_readme_lists_each_toolset_as_the_server_has_it():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
    for name, tools in TOOLSETS.items():
        (line,) = [line for line in readme.splitlines() if line.startswith(f"- **`{name}`")]
        assert set(re.findall(r"`([a-z_]+)`", line)) - {name} == set(tools), name
