"""get_elements over MCP, and its CLI twin: element records a page at a time, filtered by id,
kind, storey, host, phase, design option, type and plan extent."""

import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.cli import main

STOREYS = [
    {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000},
    {"id": "f1", "name": "1. sal", "elevation_mm": 3000, "height_mm": 3000},
]


def wall(id, storey, start, end):
    return {"id": id, "kind": "wall", "storey": storey, "start": start, "end": end,
            "height_mm": 3000, "thickness_mm": 360}  # fmt: skip


def window(id, storey, host, offset):
    return {"id": id, "kind": "window", "storey": storey, "host": host, "offset_mm": offset,
            "width_mm": 1000, "sill_mm": 900, "height_mm": 1300}  # fmt: skip


ELEMENTS = [
    wall("south", "f0", [0, 0], [10000, 0]),
    wall("east", "f0", [10000, 0], [10000, 8000]),
    wall("south1", "f1", [0, 0], [10000, 0]),
    window("s_w1", "f0", "south", 1000),
    window("s_w2", "f0", "south", 4000),
    window("e_w1", "f0", "east", 2000),
    {**window("s1_w1", "f1", "south1", 1000), "width_mm": 1400},
    {"id": "floor", "kind": "slab", "storey": "f0", "thickness_mm": 200,
     "outline": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]]},
    {"id": "balc", "kind": "balcony", "storey": "f1", "origin": [2000, -1500],
     "width_mm": 3000, "projection_mm": 1500},
]  # fmt: skip


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


async def test_get_elements_filters_projects_and_pages(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        tool = {t.name: t for t in (await mcp.list_tools()).tools}["get_elements"]
        assert tool.annotations.readOnlyHint

        async def get(**arguments):
            return payload(await mcp.call_tool("get_elements", {"project_id": "q", **arguments}))

        payload(await mcp.call_tool("create_project", {"project_id": "q", "name": "Query"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "q", "expected_revision": 0, "storeys": STOREYS,
            "elements": ELEMENTS}))  # fmt: skip
        everything = await get()
        assert everything["total"] == len(ELEMENTS) and everything["next_cursor"] is None
        assert [e["id"] for e in everything["elements"]] == [e["id"] for e in ELEMENTS]
        assert everything["revision"] == 1 and everything["missing"] == []

        picked = await get(ids=["s_w2", "nope"], fields=["host", "offset_mm"])
        assert picked["elements"] == [
            {"id": "s_w2", "kind": "window", "host": "south", "offset_mm": 4000}]  # fmt: skip
        assert picked["missing"] == ["nope"]
        windows = await get(kinds=["window"], storey="f0")
        assert [e["id"] for e in windows["elements"]] == ["s_w1", "s_w2", "e_w1"]
        hosted = await get(host="south")
        assert [e["id"] for e in hosted["elements"]] == ["s_w1", "s_w2"]
        # Select All Instances: the 1000 mm windows' type, not the 1400 mm one.
        same = await get(same_type_as="s_w1", fields=["width_mm"])
        assert {e["id"] for e in same["elements"]} == {"s_w1", "s_w2", "e_w1"}
        # The plan box round the east wall: the wall, its window and the floor meet it.
        east = await get(within_bbox_mm=[9500, 1000, 10500, 7000], storey="f0")
        assert [e["id"] for e in east["elements"]] == ["east", "e_w1", "floor"]
        # In front of the south facade: only the balcony.
        front = await get(within_bbox_mm=[0, -3000, 10000, -400])
        assert [e["id"] for e in front["elements"]] == ["balc"]

        first = await get(limit=4)
        assert len(first["elements"]) == 4 and first["total"] == len(ELEMENTS)
        second = await get(limit=4, cursor=first["next_cursor"])
        third = await get(limit=4, cursor=second["next_cursor"])
        assert third["next_cursor"] is None
        paged = first["elements"] + second["elements"] + third["elements"]
        assert [e["id"] for e in paged] == [e["id"] for e in ELEMENTS]

        payload(await mcp.call_tool("set_phase", {
            "project_id": "q", "expected_revision": 1, "element_ids": ["balc"],
            "created": "new"}))  # fmt: skip
        payload(await mcp.call_tool("set_option_set", {
            "project_id": "q", "expected_revision": 2, "set_id": "facade", "name": "Facade",
            "options": [{"id": "narrow", "name": "Narrow"}, {"id": "wide", "name": "Wide"}]}))  # fmt: skip
        payload(await mcp.call_tool("set_design_option", {
            "project_id": "q", "expected_revision": 3, "element_ids": ["s1_w1"],
            "option_id": "wide"}))  # fmt: skip
        assert [e["id"] for e in (await get(phase="new"))["elements"]] == ["balc"]
        assert [e["id"] for e in (await get(design_option="wide"))["elements"]] == ["s1_w1"]
        main_model = await get(design_option="")
        assert main_model["total"] == len(ELEMENTS) - 1

        stale = await mcp.call_tool("get_elements", {
            "project_id": "q", "limit": 4, "cursor": first["next_cursor"]})  # fmt: skip
        assert stale.isError and "changed since this cursor" in stale.content[0].text
        unknown = await mcp.call_tool("get_elements", {"project_id": "q", "kinds": ["windw"]})
        assert unknown.isError and "Unknown element kinds" in unknown.content[0].text


def test_elements_command_is_the_cli_twin(tmp_path, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(tmp_path), *args])
        code = main()
        out = capsys.readouterr()
        return code, json.loads(out.out if code == 0 else out.err)

    assert run("create", "q", "--name", "Query")[0] == 0
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps({"storeys": STOREYS, "elements": ELEMENTS}))
    assert run("apply", "q", str(batch), "--revision", "0")[0] == 0
    code, result = run("elements", "q", "--kind", "window", "--host", "south",
                       "--fields", "offset_mm", "--limit", "1")  # fmt: skip
    assert code == 0 and result["total"] == 2
    assert result["elements"] == [{"id": "s_w1", "kind": "window", "offset_mm": 1000}]
    code, result = run("elements", "q", "--within", "9500", "1000", "10500", "7000",
                       "--storey", "f0", "--cursor", result["next_cursor"])  # fmt: skip
    assert code == 1 and "another query" in result["error"]
    code, result = run("elements", "q", "--within", "9500", "1000", "10500", "7000",
                       "--storey", "f0")  # fmt: skip
    assert code == 0 and [e["id"] for e in result["elements"]] == ["east", "e_w1", "floor"]


def test_plan_extents_of_stairs_railings_ceilings_fixtures_and_columns():
    from tetragon.models import Project
    from tetragon.query import plan_extent

    project = Project.model_validate({
        "id": "x", "name": "x", "storeys": [STOREYS[0]],
        "elements": [
            {"id": "st", "kind": "stair", "storey": "f0", "riser_mm": 180,
             "runs": [{"origin": [0, 0], "risers": 10}]},
            {"id": "rl", "kind": "railing", "storey": "f0", "path": [[0, 0, 0], [2000, 500, 0]]},
            {"id": "cl", "kind": "ceiling", "storey": "f0",
             "outline": [[0, 0], [3000, 0], [3000, 2000]]},
            {"id": "fx", "kind": "fixture", "storey": "f0", "fixture_type": "counter",
             "position": [1000, 1000], "width_mm": 1200},
            {"id": "co", "kind": "column", "storey": "f0", "position": [500, 500]},
        ],
    }).model_dump(mode="json")  # fmt: skip
    by_id = {e["id"]: e for e in project["elements"]}
    assert {e["id"]: plan_extent(e, by_id) for e in project["elements"]} == {
        "st": [0, 0, 980, 2800],  # 10 risers at the default 280 going, 980 wide
        "rl": [0, 0, 2000, 500],
        "cl": [0, 0, 3000, 2000],
        "fx": [400, 700, 1600, 1300],  # a counter 1200 wide, 600 deep, about its centre
        "co": [350, 350, 650, 650],
    }
