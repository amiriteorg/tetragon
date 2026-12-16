"""Views, sheets and levels over MCP, as Revit's View tab makes them: a plan of a level, a
section from a line, an elevation from a point, a callout, a view renamed, duplicated or
cropped, a sheet of views and a level."""

import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

STOREYS = [
    {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000},
    {"id": "f1", "name": "1. sal", "elevation_mm": 3000, "height_mm": 3000},
]


def wall(id, storey, start, end):
    return {"id": id, "kind": "wall", "storey": storey, "start": start, "end": end,
            "height_mm": 3000, "thickness_mm": 360}  # fmt: skip


ELEMENTS = [
    wall("south", "f0", [0, 0], [10000, 0]),
    wall("east", "f0", [10000, 0], [10000, 8000]),
    wall("north", "f0", [10000, 8000], [0, 8000]),
    wall("west", "f0", [0, 8000], [0, 0]),
    wall("south1", "f1", [0, 0], [10000, 0]),
    {"id": "win", "kind": "window", "storey": "f0", "host": "south", "offset_mm": 2000,
     "width_mm": 1200, "sill_mm": 900, "height_mm": 1300},
]  # fmt: skip


@asynccontextmanager
async def client(tmp_path, **env):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path), **env},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


async def start(mcp):
    payload(await mcp.call_tool("create_project", {"project_id": "v", "name": "Views"}))
    payload(await mcp.call_tool("apply_building_changes", {
        "project_id": "v", "expected_revision": 0, "storeys": STOREYS,
        "elements": ELEMENTS}))  # fmt: skip


def writer(mcp):
    state = {"revision": 1}

    async def write(tool, **arguments):
        result = payload(await mcp.call_tool(tool, {
            "project_id": "v", "expected_revision": state["revision"], "response": "summary",
            **arguments}))  # fmt: skip
        state["revision"] = result["revision"]
        return result

    return write


async def views(mcp):
    listed = payload(await mcp.call_tool("list_views", {"project_id": "v"}))
    return {v["id"]: v for v in listed["views"]}, listed


async def test_create_views_of_each_kind(tmp_path):
    async with client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert tools["list_views"].annotations.readOnlyHint
        for name in ("create_view", "edit_view", "create_sheet", "place_view_on_sheet",
                     "add_level"):  # fmt: skip
            assert not tools[name].annotations.destructiveHint, name
        await start(mcp)
        write = writer(mcp)

        plan = await write("create_view", kind="floor_plan", level_id="f1")
        again = await write("create_view", kind="floor_plan", level_id="f1", scale=50)
        ceiling = await write("create_view", kind="ceiling_plan", level_id="f0")
        section = await write("create_view", kind="section",
                              line=[[-1000, 4000], [11000, 4000]], name="Section A")  # fmt: skip
        south = await write("create_view", kind="elevation", at=[5000, -6000])
        found, _ = await views(mcp)
        assert (
            found[plan["view_id"]]["title"] == "1. sal" and found[plan["view_id"]]["level"] == "f1"
        )
        assert found[again["view_id"]]["title"] == "1. sal(1)"
        assert found[again["view_id"]]["scale"] == 50
        assert found[ceiling["view_id"]]["type"] == "ceiling"
        assert found[section["view_id"]]["title"] == "Section A"
        assert found[south["view_id"]]["type"] == "elevation"
        project = payload(await mcp.call_tool("inspect_project", {"project_id": "v"}))["project"]
        drawings = {d["id"]: d for d in project["drawings"]}
        cut = drawings[section["view_id"]]
        # Drawn left to right along y = 4000, it looks +y (direction -1).
        assert (cut["axis"], cut["position_mm"], cut["direction"]) == ("y", 4000, -1)
        facing = drawings[south["view_id"]]  # looking at the south side, toward +y
        assert (facing["axis"], facing["direction"]) == ("y", -1)
        assert drawings[ceiling["view_id"]]["position_mm"] == 2300

        callout = await write("create_view", kind="callout", parent_id=plan["view_id"],
                              corners=[[-500, -500], [3000, 2000]])  # fmt: skip
        detail = drawings | {d["id"]: d for d in payload(await mcp.call_tool(
            "inspect_project", {"project_id": "v"}))["project"]["drawings"]}  # fmt: skip
        record = detail[callout["view_id"]]
        assert record["callout_of"] == plan["view_id"] and record["crop_view"]
        assert record["scale"] == 20  # 3.5 x 2.5 m fits A3 at 1:20

        async def refused(**arguments):
            result = await mcp.call_tool("create_view", {
                "project_id": "v", "expected_revision": 7, **arguments})  # fmt: skip
            assert result.isError
            return result.content[0].text

        assert "needs level_id" in await refused(kind="floor_plan")
        assert "takes no at" in await refused(kind="section", line=[[0, 0], [1, 0]], at=[0, 0])
        unknown = await mcp.call_tool(
            "create_view",
            {"project_id": "v", "expected_revision": 7, "kind": "floor_plan", "level_id": "f9"},
        )
        assert unknown.structuredContent["code"] == "unknown_id"


async def test_views_sheets_and_levels_preview_with_dry_run(tmp_path):
    """create_view, create_sheet and add_level say what they would add with dry_run, their
    ids beside it, saving nothing; the same call without it saves."""
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def dry(tool, revision, **arguments):
            return payload(await mcp.call_tool(tool, {
                "project_id": "v", "expected_revision": revision, "dry_run": True,
                **arguments}))  # fmt: skip

        plan = await dry("create_view", 1, kind="floor_plan", level_id="f1")
        assert plan["dry_run"] and plan["valid"] and plan["revision"] == 1
        assert plan["view_id"] in plan["changes"]["drawings"]["added"]
        level = await dry("add_level", 1, name="Tag", elevation_mm=6000)
        assert level["dry_run"] and level["changes"]["storeys"]["added"]
        found, _ = await views(mcp)
        assert plan["view_id"] not in found
        made = await writer(mcp)("create_view", kind="floor_plan", level_id="f1")
        assert made["revision"] == 2 and made["view_id"] == plan["view_id"]
        sheet = await dry("create_sheet", 2, view_ids=[made["view_id"]], name="Plans")
        assert sheet["dry_run"] and sheet["revision"] == 2 and sheet["changes"]["sheets"]["added"]


async def test_edit_views_sheets_and_levels(tmp_path):
    async with client(tmp_path) as mcp:
        await start(mcp)
        write = writer(mcp)
        plan = (await write("create_view", kind="floor_plan", level_id="f0"))["view_id"]
        south = (await write("create_view", kind="elevation", at=[5000, -6000]))["view_id"]

        renamed = await write("edit_view", view_id=plan, title="Ground plan",
                              properties={"scale": 50, "crop_view": True,
                                          "sheet_number": "A-100"})  # fmt: skip
        assert renamed["changes"]["drawings"]["changed"] == [plan]
        found, listed = await views(mcp)
        assert found[plan]["title"] == "Ground plan" and found[plan]["scale"] == 50
        assert found[plan]["crop_view"] and found[plan]["sheet"] == "A-100"
        cropped = await write("edit_view", view_id=south,
                              properties={"crop_region_mm": [-1000, -500, 11000, 7000]})  # fmt: skip
        assert cropped["changes"]["drawings"]["changed"] == [south]
        copy = await write("edit_view", view_id=plan, duplicate="duplicate", title="Plan copy")
        assert copy["changes"]["drawings"]["added"] == [copy["view_id"]]
        found, listed = await views(mcp)
        assert (
            found[copy["view_id"]]["title"] == "Plan copy"
            and found[copy["view_id"]]["sheet"] is None
        )

        sheet = await write("create_sheet", view_ids=[south, copy["view_id"]], name="Elevations")
        assert sheet["changes"]["sheets"]["added"] == [sheet["sheet_id"]]
        found, listed = await views(mcp)
        (made,) = listed["sheets"]
        assert made["number"] == "A-101" and made["views"] == [south, copy["view_id"]]
        assert found[south]["sheet"] == "A-101" and plan not in listed["unplaced"]
        section = (await write("create_view", kind="section",
                               line=[[5000, -1000], [5000, 9000]]))["view_id"]  # fmt: skip
        await write("place_view_on_sheet", sheet_id=sheet["sheet_id"], view_id=section,
                    x_mm=300, y_mm=150)  # fmt: skip
        _, listed = await views(mcp)
        assert listed["sheets"][0]["views"][-1] == section and listed["unplaced"] == []
        twice = await mcp.call_tool(
            "create_sheet",
            {"project_id": "v", "expected_revision": 9, "view_ids": [south], "name": "Again"},
        )
        assert twice.isError and "on sheet A-101 already" in twice.content[0].text

        level = await write("add_level", elevation_mm=6000, name="Tagetage",
                            make_plan_view=True)  # fmt: skip
        assert level["level_id"] == "level_3" and level["view_id"]
        assert level["changes"]["storeys"]["added"] == ["level_3"]
        found, _ = await views(mcp)
        assert found[level["view_id"]]["title"] == "Tagetage"
        assert found[level["view_id"]]["level"] == "level_3"
        taken = await mcp.call_tool(
            "add_level", {"project_id": "v", "expected_revision": 10, "elevation_mm": 3000}
        )
        assert taken.isError and "already at that height" in taken.content[0].text


@pytest.mark.freecad
async def test_views_and_sheets_made_over_mcp_are_drawn(tmp_path):
    """A plan, section, elevation and callout made with create_view, on a sheet made with
    create_sheet, all draw in a real FreeCAD build: each view's sheet and the composed one."""
    executable = os.environ.get("TETRAGON_FREECAD_PYTHON")
    if not executable:
        pytest.skip("Real FreeCAD runtime not configured")
    async with client(tmp_path, TETRAGON_FREECAD_PYTHON=executable) as mcp:
        await start(mcp)
        write = writer(mcp)
        plan = (await write("create_view", kind="floor_plan", level_id="f0"))["view_id"]
        section = (await write("create_view", kind="section",
                               line=[[-1000, 4000], [11000, 4000]]))["view_id"]  # fmt: skip
        south = (await write("create_view", kind="elevation", at=[5000, -6000]))["view_id"]
        callout = (await write("create_view", kind="callout", parent_id=plan,
                               corners=[[-500, -500], [3500, 2000]]))["view_id"]  # fmt: skip
        sheet = await write("create_sheet", view_ids=[plan, section, south], name="Set")
        built = payload(await mcp.call_tool("build_project", {
            "project_id": "v", "formats": ["svg", "pdf"]}))  # fmt: skip
    directory = Path(built["directory"])
    for view in (plan, section, south, callout):
        assert (directory / f"{view}.svg").stat().st_size > 1000, view
    assert built["composed_sheets"] == [
        {"sheet_id": sheet["sheet_id"], "number": "A-101", "views": [plan, section, south]}
    ]
    assert (directory / f"sheet-{sheet['sheet_id']}.pdf").read_bytes()[:4] == b"%PDF"
