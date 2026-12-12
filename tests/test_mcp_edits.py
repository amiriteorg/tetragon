"""Editing by what changes over MCP: parameters set on named elements, a type switched,
elements deleted with what they host, and Modify's operations, each one revision."""

import json
import os
import sys
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

STOREYS = [
    {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000},
    {"id": "f1", "name": "1. sal", "elevation_mm": 3000, "height_mm": 3000},
]


def wall(id, storey, start, end, **extra):
    return {"id": id, "kind": "wall", "storey": storey, "start": start, "end": end,
            "height_mm": 3000, "thickness_mm": 360, **extra}  # fmt: skip


def window(id, storey, host, offset, **extra):
    return {"id": id, "kind": "window", "storey": storey, "host": host, "offset_mm": offset,
            "width_mm": 1000, "sill_mm": 900, "height_mm": 1300, **extra}  # fmt: skip


# A box of four walls on the ground floor, two windows in the south wall and one in the east,
# and the south wall again above.
ELEMENTS = [
    wall("south", "f0", [0, 0], [10000, 0], party_wall=True),
    wall("east", "f0", [10000, 0], [10000, 8000]),
    wall("north", "f0", [10000, 8000], [0, 8000]),
    wall("west", "f0", [0, 8000], [0, 0]),
    wall("south1", "f1", [0, 0], [10000, 0]),
    window("s_w1", "f0", "south", 1000),
    window("s_w2", "f0", "south", 4000),
    window("e_w1", "f0", "east", 2000, width_mm=1400),
]


@asynccontextmanager
async def client(tmp_path):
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


async def start(mcp, project_id="e", elements=ELEMENTS, **batch):
    payload(await mcp.call_tool("create_project", {"project_id": project_id, "name": "Edits"}))
    payload(await mcp.call_tool("apply_building_changes", {
        "project_id": project_id, "expected_revision": 0, "storeys": STOREYS,
        "elements": elements, **batch}))  # fmt: skip


async def records(mcp, *ids, project_id="e"):
    found = payload(await mcp.call_tool("get_elements", {"project_id": project_id, "ids": ids}))
    return {e["id"]: e for e in found["elements"]}


async def test_edit_tools_are_listed_with_their_hints(tmp_path):
    async with client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
    edits = {"set_element_parameters", "change_element_type", "delete_elements",
             "modify_elements"}  # fmt: skip
    assert edits <= tools.keys()
    for name in edits:
        hints = tools[name].annotations
        assert not hints.readOnlyHint and hints.idempotentHint is False, name
        assert tools[name].inputSchema["properties"]["response"]["default"] == "full"
    assert tools["delete_elements"].annotations.destructiveHint
    assert tools["modify_elements"].annotations.destructiveHint  # split can delete a segment
    assert not tools["set_element_parameters"].annotations.destructiveHint
    # Deleting looks first unless told otherwise.
    assert tools["delete_elements"].inputSchema["properties"]["dry_run"]["default"] is True
    ops = tools["modify_elements"].inputSchema["$defs"]
    assert {"Move", "Copy", "CopyToLevels", "Rotate", "Mirror", "Array", "OffsetWall", "Split",
            "Align", "TrimToCorner"} <= ops.keys()  # fmt: skip


async def test_set_element_parameters_patches_named_fields(tmp_path):
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def set_(revision, **arguments):
            return await mcp.call_tool("set_element_parameters", {
                "project_id": "e", "expected_revision": revision, **arguments})  # fmt: skip

        done = payload(await set_(1, ids=["s_w1", "s_w2"], values={"width_mm": 1200},
                                  response="summary"))  # fmt: skip
        assert done["revision"] == 2 and done["previous_revision"] == 1
        assert done["changes"] == {"elements": {"added": [], "changed": ["s_w1", "s_w2"],
                                                "removed": []}}  # fmt: skip
        got = await records(mcp, "s_w1", "s_w2", "e_w1")
        assert got["s_w1"]["width_mm"] == got["s_w2"]["width_mm"] == 1200
        assert got["s_w1"]["sill_mm"] == 900 and got["e_w1"]["width_mm"] == 1400
        # Revit's Head Height moves the sill and keeps the height; the evidence goes on the sill.
        payload(await set_(2, ids=["s_w1"], values={"head_height": 2400},
                           evidence={"status": "estimated", "note": "photo 2024", "uncertainty_mm": 50}))  # fmt: skip
        got = (await records(mcp, "s_w1"))["s_w1"]
        assert (got["sill_mm"], got["height_mm"]) == (1100, 1300)
        assert got["parameter_evidence"]["sill_mm"]["note"] == "photo 2024"
        # A dry run saves nothing; a change to nothing saves nothing.
        dry = payload(await set_(3, ids=["s_w2"], values={"sill_mm": 600}, dry_run=True))
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 3
        assert (await records(mcp, "s_w2"))["s_w2"]["sill_mm"] == 900
        same = payload(await set_(3, ids=["s_w2"], values={"sill_mm": 900}, response="summary"))
        assert same["unchanged"] and same["revision"] == 3 and same["changes"] == {}
        # A wall taken to another level takes its windows with it. The whole project is the
        # default result, beside the edit's notes.
        moved = payload(await set_(3, ids=["east"], values={"storey": "f1"}))
        assert moved["project"]["revision"] == 4 and moved["gutters_followed"] == []
        got = await records(mcp, "east", "e_w1")
        assert got["east"]["storey"] == got["e_w1"]["storey"] == "f1"

        # What the model refuses: unknown ids, identity fields, an invalid value, a stale revision.
        unknown = await set_(4, ids=["nope"], values={"width_mm": 900})
        assert unknown.isError and unknown.structuredContent["code"] == "unknown_id"
        assert unknown.structuredContent["details"]["ids"] == ["nope"]
        fixed = await set_(4, ids=["s_w1"], values={"id": "w9"})
        assert fixed.isError and "can't be set" in fixed.content[0].text
        bad = await set_(4, ids=["s_w1"], values={"width_mm": 9000})
        assert bad.isError and bad.structuredContent["code"] == "validation_error"
        stale = await set_(3, ids=["s_w1"], values={"width_mm": 900})
        assert stale.structuredContent["code"] == "revision_conflict"
        assert stale.structuredContent["details"]["current_revision"] == 4


async def test_change_element_type_switches_to_an_element_or_a_family(tmp_path):
    async with client(tmp_path) as mcp:
        await start(mcp)
        switched = payload(await mcp.call_tool("change_element_type", {
            "project_id": "e", "expected_revision": 1, "ids": ["s_w1"], "source_id": "e_w1",
            "response": "summary"}))  # fmt: skip
        assert switched["changes"]["elements"]["changed"] == ["s_w1"]
        got = (await records(mcp, "s_w1"))["s_w1"]
        # The type's width; its own place in its wall.
        assert (got["width_mm"], got["offset_mm"], got["host"]) == (1400, 1000, "south")
        family = payload(await mcp.call_tool("change_element_type", {
            "project_id": "e", "expected_revision": 2, "ids": ["north"],
            "family_id": "brick-cavity-wall", "response": "summary"}))  # fmt: skip
        assert family["revision"] == 3
        got = (await records(mcp, "north"))["north"]
        assert got["family"] == "brick-cavity-wall" and got["thickness_mm"] == 408
        assert got["height_mm"] == 3000 and got["start"] == [10000, 8000]  # its own
        other = await mcp.call_tool(
            "change_element_type",
            {"project_id": "e", "expected_revision": 3, "ids": ["south"], "source_id": "s_w1"},
        )
        assert other.isError and "keeps the category" in other.content[0].text
        both = await mcp.call_tool(
            "change_element_type", {"project_id": "e", "expected_revision": 3, "ids": ["south"]}
        )
        assert both.isError and "exactly one" in both.content[0].text


async def test_delete_elements_looks_first_then_deletes_with_what_they_host(tmp_path):
    party_line = {"id": "party", "kind": "party_line", "space": "model",
                  "host_wall_id": "south", "points": [[0, 0, 0], [10000, 0, 0]]}  # fmt: skip
    drawings = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural", "annotations": [party_line]},
        {"id": "detail", "title": "Detail", "kind": "plan", "axis": "z", "position_mm": 1200,
         "element_ids": ["south", "east"]},
    ]  # fmt: skip
    async with client(tmp_path) as mcp:
        await start(mcp, drawings=drawings)

        async def delete(revision, ids, **arguments):
            return await mcp.call_tool("delete_elements", {
                "project_id": "e", "expected_revision": revision, "ids": ids, **arguments})  # fmt: skip

        looked = payload(await delete(1, ["south"]))
        assert looked["dry_run"] and looked["valid"] and looked["revision"] == 1
        assert looked["removed"] == ["south", "s_w1", "s_w2"]
        assert looked["hosted"] == ["s_w1", "s_w2"]
        assert looked["annotations_removed"] == [{"drawing": "plan", "id": "party"}]
        assert looked["changes"]["drawings"]["changed"] == ["plan", "detail"]
        assert len(await records(mcp, "south", "s_w1")) == 2  # nothing deleted yet
        done = payload(await delete(1, ["south"], dry_run=False, response="summary"))
        assert done["revision"] == 2
        assert done["changes"]["elements"]["removed"] == ["south", "s_w1", "s_w2"]
        project = payload(await mcp.call_tool("inspect_project", {"project_id": "e"}))["project"]
        views = {d["id"]: d for d in project["drawings"]}
        assert views["plan"]["annotations"] == [] and views["detail"]["element_ids"] == ["east"]
        # A view left with none of its elements is refused, naming it.
        emptied = await delete(2, ["east"], dry_run=False)
        assert emptied.isError and "Detail would show none" in emptied.content[0].text
        # Pinned elements stay until unpinned.
        payload(await mcp.call_tool("set_element_parameters", {
            "project_id": "e", "expected_revision": 2, "ids": ["west"],
            "values": {"pinned": True}}))  # fmt: skip
        pinned = await delete(3, ["west"], dry_run=False)
        assert pinned.isError and "pinned" in pinned.content[0].text


async def test_modify_elements_moves_copies_rotates_mirrors_and_arrays(tmp_path):
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def modify(revision, operation, **arguments):
            return await mcp.call_tool("modify_elements", {
                "project_id": "e", "expected_revision": revision, "operation": operation,
                "response": "summary", **arguments})  # fmt: skip

        # Move: the walls joined to the south wall stretch to stay joined.
        moved = payload(await modify(1, {"op": "move", "ids": ["south"], "dy_mm": -500}))
        assert moved["operation"] == "move" and moved["created"] == []
        assert set(moved["changes"]["elements"]["changed"]) == {"south", "east", "west", "e_w1"}
        got = await records(mcp, "south", "east", "west", "e_w1")
        assert got["south"]["start"] == [0, -500] and got["east"]["start"] == [10000, -500]
        assert got["west"]["end"] == [0, -500]
        assert got["e_w1"]["offset_mm"] == 2500  # it stays where it was in its stretched wall
        # Disjoin moves the wall alone.
        alone = payload(await modify(2, {"op": "move", "ids": ["south"], "dy_mm": 500,
                                         "disjoin": True}))  # fmt: skip
        assert alone["changes"]["elements"]["changed"] == ["south"]
        # Copy: new ids, the copied window going into the copied wall.
        copied = payload(await modify(3, {"op": "copy", "ids": ["south", "s_w1"],
                                          "dx_mm": 0, "dy_mm": 3000}))  # fmt: skip
        assert copied["created"] == ["wall_1", "window_1"]
        got = await records(mcp, "wall_1", "window_1")
        assert got["window_1"]["host"] == "wall_1" and got["wall_1"]["start"] == [0, 3000]
        # Array: three members in all, the last at the end point, the middle one over s_w2:
        # refused whole, as any batch is. Two members, the second 6 m on, fit.
        overlapping = await modify(4, {"op": "array", "ids": ["s_w1"], "dx_mm": 6000,
                                       "dy_mm": 0, "number": 3, "last": True})  # fmt: skip
        assert overlapping.structuredContent["code"] == "validation_error"
        assert "Overlapping openings" in overlapping.content[0].text
        arrayed = payload(await modify(4, {"op": "array", "ids": ["s_w1"], "dx_mm": 6000,
                                           "dy_mm": 0, "number": 2}))  # fmt: skip
        (member,) = arrayed["created"]
        assert arrayed["revision"] == 5
        assert (await records(mcp, member))[member]["offset_mm"] == 7000
        # Rotate about the extent's middle; mirror a copy across the box's middle.
        turned = payload(await modify(5, {"op": "rotate", "ids": ["wall_1"], "degrees": 90}))
        got = (await records(mcp, "wall_1"))["wall_1"]
        assert turned["revision"] == 6 and got["start"] == [5000, -2000]
        mirrored = payload(await modify(6, {"op": "mirror", "ids": ["east", "e_w1"],
                                            "axis": [[5000, 0], [5000, 1]]}))  # fmt: skip
        assert len(mirrored["created"]) == 2
        copies = await records(mcp, *mirrored["created"])
        wall_copy = next(e for e in copies.values() if e["kind"] == "wall")
        assert wall_copy["start"][0] == 0 and wall_copy["end"][0] == 0
        # A dry run says what it would do and saves nothing.
        dry = payload(await modify(7, {"op": "move", "ids": ["north"], "dx_mm": 100},
                                   dry_run=True))  # fmt: skip
        assert dry["dry_run"] and dry["revision"] == 7
        bad = await modify(7, {"op": "spin", "ids": ["north"]})
        assert bad.isError


async def test_modify_elements_offsets_splits_aligns_trims_and_copies_to_levels(tmp_path):
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def modify(revision, operation):
            return payload(await mcp.call_tool("modify_elements", {
                "project_id": "e", "expected_revision": revision, "operation": operation,
                "response": "summary"}))  # fmt: skip

        # Offset the north wall 200 to its exterior (right of its start to end: +y), moving it.
        offset = await modify(1, {"op": "offset_wall", "wall_id": "north", "distance_mm": 200,
                                  "side": "exterior", "copy": False})  # fmt: skip
        assert "north" in offset["changes"]["elements"]["changed"]
        assert (await records(mcp, "north"))["north"]["start"] == [10000, 8200]
        # Split the south wall between its windows: s_w2 goes into the new part.
        split = await modify(2, {"op": "split", "element_id": "south", "at": [3000, 0]})
        assert split["created"] == ["wall_1"]
        got = await records(mcp, "south", "wall_1", "s_w2")
        assert got["south"]["end"] == [3000, 0] and got["wall_1"]["start"] == [3000, 0]
        assert (got["s_w2"]["host"], got["s_w2"]["offset_mm"]) == ("wall_1", 1000)
        # Align the east wall's outer face onto a line at x = 10500; its neighbours follow.
        aligned = await modify(3, {"op": "align", "target_id": "east",
                                   "target_near": [10180, 4000],
                                   "reference_line": [[10500, 0], [10500, 1]]})  # fmt: skip
        assert (await records(mcp, "east"))["east"]["start"] == [10320, 0]
        assert "wall_1" in aligned["changes"]["elements"]["changed"]
        # Trim the west wall back to the south wall's line, extending it.
        payload(await mcp.call_tool("set_element_parameters", {
            "project_id": "e", "expected_revision": 4, "ids": ["west"],
            "values": {"end": [0, 1000]}}))  # fmt: skip
        trimmed = await modify(5, {"op": "trim_to_corner", "first_id": "west",
                                   "first_keep": [0, 4000], "second_id": "south",
                                   "second_keep": [1000, 0]})  # fmt: skip
        assert trimmed["changes"]["elements"]["changed"] == ["west"]
        assert (await records(mcp, "west"))["west"]["end"] == [0, 0]
        # Paste Aligned to Selected Levels: the window goes into the wall above in its place.
        pasted = await modify(6, {"op": "copy_to_levels", "ids": ["s_w1"], "level_ids": ["f1"]})
        (copy,) = pasted["created"]
        assert (await records(mcp, copy))[copy]["host"] == "south1"
        again = await modify(7, {"op": "copy_to_levels", "ids": ["s_w1"], "level_ids": ["f1"]})
        assert again["unchanged"] and again["skipped"][0]["id"] == "s_w1"


async def test_a_moved_roof_takes_its_gutters_with_it(tmp_path):
    async with client(tmp_path) as mcp:
        await start(mcp)
        roofed = payload(await mcp.call_tool("add_roof_over_walls", {
            "project_id": "e", "expected_revision": 1,
            "wall_ids": ["south", "east", "north", "west"], "gable_wall_ids": ["east", "west"],
            "roof_id": "roof", "response": "summary"}))  # fmt: skip
        hung = payload(await mcp.call_tool("add_roof_rainwater", {
            "project_id": "e", "expected_revision": roofed["revision"], "roof_id": "roof",
            "downpipes": False, "response": "summary"}))  # fmt: skip
        gutters = hung["changes"]["elements"]["added"]
        assert gutters
        before = await records(mcp, *gutters)
        result = payload(await mcp.call_tool("set_element_parameters", {
            "project_id": "e", "expected_revision": hung["revision"], "ids": ["roof"],
            "values": {"overhang_mm": 600}, "response": "summary"}))  # fmt: skip
        assert sorted(result["gutters_followed"]) == sorted(gutters)
        assert result["downpipes_left"] == []
        after = await records(mcp, *gutters)
        assert all(after[g]["path"] != before[g]["path"] for g in gutters)


async def test_modify_elements_arrays_radially_and_trims_several_walls_to_a_boundary(tmp_path):
    """Revit's radial Array and Trim/Extend Multiple Elements over MCP (edits.ArrayRadial,
    edits.TrimExtend), as the workbench's tools work them."""
    import math

    import pytest

    async with client(tmp_path) as mcp:
        await start(mcp)

        async def modify(revision, operation):
            return payload(await mcp.call_tool("modify_elements", {
                "project_id": "e", "expected_revision": revision, "operation": operation,
                "response": "summary"}))  # fmt: skip

        north = (await records(mcp, "north"))["north"]
        # Two members a quarter turn apart about a point far off: one copy, turned 90 degrees.
        arrayed = await modify(1, {"op": "array_radial", "ids": ["north"], "degrees": 90,
                                   "number": 2, "centre": [5000, 40000]})  # fmt: skip
        (copy,) = arrayed["created"]
        got = (await records(mcp, copy))[copy]
        assert math.dist(got["start"], got["end"]) == pytest.approx(
            math.dist(north["start"], north["end"])
        )
        # A quarter turn about (5000, 40000): (x, y) goes to (5000 - (y - 40000), 40000 + (x - 5000)).
        (sx, sy) = north["start"]
        assert got["start"] == pytest.approx([5000 - (sy - 40000), 40000 + (sx - 5000)], abs=0.01)
        # Shorten the west and east walls, then extend both back to the south wall's centre
        # line in one Trim/Extend Multiple.
        payload(await mcp.call_tool("set_element_parameters", {
            "project_id": "e", "expected_revision": 2, "ids": ["west"],
            "values": {"end": [0, 1500]}}))  # fmt: skip
        payload(await mcp.call_tool("set_element_parameters", {
            "project_id": "e", "expected_revision": 3, "ids": ["east"],
            "values": {"start": [10000, 1500]}}))  # fmt: skip
        trimmed = await modify(4, {"op": "trim_extend", "boundary_id": "south",
                                   "boundary_near": [5000, 0], "prefer": "centerlines",
                                   "walls": [{"id": "west", "keep": [0, 4000]},
                                             {"id": "east", "keep": [10000, 4000]}]})  # fmt: skip
        assert set(trimmed["changes"]["elements"]["changed"]) >= {"west", "east"}
        got = await records(mcp, "west", "east")
        assert got["west"]["end"] == [0, 0] and got["east"]["start"] == [10000, 0]
        # A boundary is a line or an element's line near a point, not both or neither.
        both = await mcp.call_tool("modify_elements", {
            "project_id": "e", "expected_revision": 5, "operation": {
                "op": "trim_extend", "walls": [{"id": "west", "keep": [0, 4000]}],
                "boundary_line": [[0, 0], [1, 0]], "boundary_id": "south",
                "boundary_near": [5000, 0]}})  # fmt: skip
        assert both.isError and "boundary_line or boundary_id" in both.content[0].text
