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


async def test_set_element_parameters_sets_one_field_of_a_curtain_grid(tmp_path):
    """A dotted field ("curtain.corner_mullion") sets one field of each curtain wall's grid and
    keeps the rest; a wall without a grid, or a field the grid doesn't have, is refused."""
    grid = {"u_spacing_mm": 1500, "v_spacing_mm": 1500, "mullion_width_mm": 60, "panel_mm": 24}
    glass = [wall("a", "f0", [0, 0], [4000, 0], thickness_mm=150, curtain=grid),
             wall("b", "f0", [4000, 0], [4000, 3000], thickness_mm=150, curtain=grid),
             wall("w", "f0", [0, 0], [0, 3000])]  # fmt: skip
    async with client(tmp_path) as mcp:
        await start(mcp, elements=glass)

        async def set_(revision, **arguments):
            return await mcp.call_tool("set_element_parameters", {
                "project_id": "e", "expected_revision": revision, **arguments})  # fmt: skip

        done = payload(await set_(1, ids=["a", "b"], response="summary",
                                  values={"curtain.corner_mullion": "quad",
                                          "curtain.u_spacing_mm": 1200}))  # fmt: skip
        assert done["changes"]["elements"]["changed"] == ["a", "b"]
        got = await records(mcp, "a", "b")
        for id in "ab":
            assert got[id]["curtain"] == {**grid, "corner_mullion": "quad", "u_spacing_mm": 1200}
        plain = await set_(2, ids=["w"], values={"curtain.corner_mullion": "quad"})
        assert plain.isError and "has no curtain" in plain.content[0].text
        bad = await set_(2, ids=["a"], values={"curtain.nope": 1})
        assert bad.isError and bad.structuredContent["code"] == "validation_error"
        fixed = await set_(2, ids=["a"], values={"id.x": 1})
        assert fixed.isError and "can't be set" in fixed.content[0].text


async def test_add_curtain_wall_draws_a_chain_meeting_on_corner_mullions(tmp_path):
    """add_curtain_wall: a closed chain of four legs, each a curtain wall the storey high with
    the grid given, their corners shared, so each corner stands one quad mullion (built by the
    wall sorting first); a dry run adds nothing; a short leg or unknown level is refused."""
    from tetragon import curtain

    async with client(tmp_path) as mcp:
        await start(mcp, elements=[wall("w", "f0", [0, 0], [0, 3000])])

        async def add(revision, **arguments):
            return await mcp.call_tool("add_curtain_wall", {
                "project_id": "e", "expected_revision": revision, "storey_id": "f1",
                "points": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], **arguments})  # fmt: skip

        dry = payload(await add(1, closed=True, dry_run=True))
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 1
        done = payload(await add(1, closed=True, corner_mullion="quad", u_spacing_mm=1200,
                                 response="summary"))  # fmt: skip
        ids = done["added"]
        assert done["revision"] == 2 and len(ids) == 4 and "w" not in ids
        walls = list((await records(mcp, *ids)).values())
        assert all(w["storey"] == "f1" and w["height_mm"] == 3000 and w["thickness_mm"] == 150
                   for w in walls)  # fmt: skip
        assert {w["curtain"]["corner_mullion"] for w in walls} == {"quad"}
        assert {w["curtain"]["u_spacing_mm"] for w in walls} == {1200}
        assert [w["end"] for w in walls] == [w["start"] for w in walls[1:] + walls[:1]]
        posts = sum(len(curtain.curtain_corners(w, walls)["build"]) for w in walls)
        assert posts == 4

        short = await add(2, points=[[0, 0], [200, 0]])
        assert short.isError and "shorter than 300" in short.content[0].text
        nowhere = await add(2, storey_id="f9")
        assert nowhere.isError and "no level f9" in nowhere.content[0].text


async def test_add_floor_by_pick_walls_or_an_outline(tmp_path):
    """add_floor: by Pick Walls the boundary runs through the walls' centre-line corners, the
    top at the level (base -200 for the default 200 floor); a sketched outline with another
    thickness keeps its top there; like_id takes a floor's type; what it refuses."""
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def add(revision, **arguments):
            return await mcp.call_tool("add_floor", {
                "project_id": "e", "expected_revision": revision, "storey_id": "f1",
                **arguments})  # fmt: skip

        box = ["south", "east", "north", "west"]
        dry = payload(await add(1, wall_ids=box, dry_run=True))
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 1
        done = payload(await add(1, wall_ids=box, response="summary"))
        (first,) = done["added"]
        got = (await records(mcp, first))[first]
        assert got["kind"] == "slab" and got["storey"] == "f1"
        assert got["outline"] == [[10000, 0], [10000, 8000], [0, 8000], [0, 0]]
        assert (got["thickness_mm"], got["base_mm"]) == (200, -200)
        drawn = payload(await add(2, outline=[[0, 0], [4000, 0], [4000, 3000]],
                                  thickness_mm=300, response="summary"))  # fmt: skip
        (second,) = drawn["added"]
        got = (await records(mcp, second))[second]
        assert (got["thickness_mm"], got["base_mm"]) == (300, -300)
        like = payload(await add(3, outline=[[0, 0], [2000, 0], [2000, 2000]],
                                 like_id=second, response="summary"))  # fmt: skip
        (third,) = like["added"]
        assert (await records(mcp, third))[third]["thickness_mm"] == 300

        both = await add(4, wall_ids=["south"], outline=[[0, 0], [1, 0], [1, 1]])
        assert both.isError and "not both" in both.content[0].text
        parallel = await add(4, wall_ids=["south", "north", "east"])
        assert parallel.isError and "parallel" in parallel.content[0].text
        window = await add(4, wall_ids=["south", "s_w1", "west"])
        assert window.isError and "not walls: s_w1" in window.content[0].text
        not_floor = await add(4, outline=[[0, 0], [1000, 0], [0, 1000]], like_id="south")
        assert not_floor.isError and "south is not a floor" in not_floor.content[0].text


async def test_add_ceiling_in_a_room_by_pick_walls_or_an_outline(tmp_path):
    """add_ceiling: in a room it takes the room's outline; by Pick Walls the walls' centre-line
    corners; like_id gives the type but not the other's height (an instance value, as Revit's
    Height Offset From Level); what it refuses."""
    room = {"id": "r1", "name": "Stue", "storey": "f0",
            "outline": [[180, 180], [9820, 180], [9820, 7820], [180, 7820]]}  # fmt: skip
    async with client(tmp_path) as mcp:
        await start(mcp, rooms=[room])

        async def add(revision, **arguments):
            return await mcp.call_tool("add_ceiling", {
                "project_id": "e", "expected_revision": revision, "storey_id": "f0",
                **arguments})  # fmt: skip

        dry = payload(await add(1, room_id="r1", dry_run=True))
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 1
        done = payload(await add(1, room_id="r1", height_mm=2700, response="summary"))
        (first,) = done["added"]
        got = (await records(mcp, first))[first]
        assert got["kind"] == "ceiling" and got["outline"] == room["outline"]
        assert (got["height_mm"], got["thickness_mm"]) == (2700, 25)
        walls = payload(await add(2, wall_ids=["south", "east", "north", "west"],
                                  like_id=first, response="summary"))  # fmt: skip
        (second,) = walls["added"]
        got = (await records(mcp, second))[second]
        assert got["outline"] == [[10000, 0], [10000, 8000], [0, 8000], [0, 0]]
        assert got["height_mm"] == 2600  # Height Offset From Level is the instance's: the default

        none = await add(3)
        assert none.isError and "one of them" in none.content[0].text
        upstairs = await add(3, storey_id="f1", room_id="r1")
        assert upstairs.isError and "is on level f0" in upstairs.content[0].text
        nowhere = await add(3, room_id="r9")
        assert nowhere.isError and "no room r9" in nowhere.content[0].text


async def test_add_room_inside_its_walls_faces(tmp_path):
    """add_room: from the 360 thick box walls picked in order, the outline runs 180 in from
    their centre lines, either way round; from an outline as given; a ceiling goes in it."""
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def add(revision, **arguments):
            return await mcp.call_tool("add_room", {
                "project_id": "e", "expected_revision": revision, "storey_id": "f0",
                "name": "Stue", **arguments})  # fmt: skip

        inside = [[9820, 180], [9820, 7820], [180, 7820], [180, 180]]
        dry = payload(await add(1, wall_ids=["south", "east", "north", "west"], dry_run=True))
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 1
        assert dry["room"]["outline"] == inside
        done = payload(await add(1, wall_ids=["south", "east", "north", "west"], number="01"))
        assert done["project"]["revision"] == 2 and done["room_id"] == "room_1"
        (room,) = done["project"]["rooms"]
        assert (room["name"], room["number"], room["outline"]) == ("Stue", "01", inside)
        back = payload(await add(2, wall_ids=["west", "north", "east", "south"], dry_run=True))
        assert sorted(back["room"]["outline"]) == sorted(inside)  # clockwise picks too
        drawn = payload(await add(2, outline=[[0, 0], [3000, 0], [3000, 2000]], name="Bad",
                                  response="summary"))  # fmt: skip
        assert drawn["room_id"] == "room_2"
        ceiling = payload(await mcp.call_tool("add_ceiling", {
            "project_id": "e", "expected_revision": 3, "storey_id": "f0", "room_id": "room_1",
            "response": "summary"}))  # fmt: skip
        assert ceiling["revision"] == 4

        both = await add(4, wall_ids=["south"], outline=[[0, 0], [1, 0], [1, 1]])
        assert both.isError and "not both" in both.content[0].text


async def test_modelling_tools_preview_with_dry_run(tmp_path):
    """The roof, dormer, sweep, attach, join and phase tools say what they would change with
    dry_run, saving nothing; the same call without it saves."""
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def call(tool, revision, **arguments):
            return payload(await mcp.call_tool(tool, {
                "project_id": "e", "expected_revision": revision, **arguments}))  # fmt: skip

        box = ["south", "east", "north", "west"]
        previews = {
            "add_roof_over_walls": dict(wall_ids=box, pitch_deg=40, roof_id="r"),
            "add_sweep_along_walls": dict(wall_ids=box, height_mm=2800, family="masonry-cornice"),
            "set_wall_join": dict(wall_id="south", other_wall_id="east", join="butt",
                                  butting_wall_id="east"),
            "set_phase": dict(element_ids=["s_w1"], created="new"),
        }  # fmt: skip
        for tool, arguments in previews.items():
            dry = await call(tool, 1, dry_run=True, **arguments)
            assert dry["dry_run"] and dry["valid"] and dry["revision"] == 1, (tool, dry)
            changed = dry["changes"].get("elements", {})
            assert changed.get("added") or changed.get("changed"), (tool, dry["changes"])
        saved = await call("add_roof_over_walls", 1, response="summary", **previews[
            "add_roof_over_walls"])  # fmt: skip
        assert saved["revision"] == 2 and "r" in saved["changes"]["elements"]["added"]
        for tool, arguments in {
            "add_dormers": dict(roof_id="r", points=[[5000, 1500]]),
            "attach_walls": dict(wall_ids=["east"], target_id="r", detach=True),
            "demolish": dict(element_ids=["e_w1"]),
            "add_roof_rainwater": dict(roof_id="r"),
            "create_view_sheets": dict(scale=100),
        }.items():
            dry = await call(tool, 2, dry_run=True, **arguments)
            assert dry["dry_run"] and dry["revision"] == 2, (tool, dry)
        assert (await call("set_phase", 2, element_ids=["s_w1"], created="new",
                           response="summary"))["revision"] == 3  # fmt: skip


async def test_model_lines_and_keynotes_preview_with_dry_run(tmp_path):
    """add_model_line, remove_model_lines, set_keynote_table, set_scope_box and
    restore_revision say what they would change with dry_run, saving nothing."""
    async with client(tmp_path) as mcp:
        await start(mcp)

        async def call(tool, revision, **arguments):
            return payload(await mcp.call_tool(tool, {
                "project_id": "e", "expected_revision": revision, **arguments}))  # fmt: skip

        line = dict(storey_id="f0", points=[[0, -1000], [10000, -1000]])
        dry = await call("add_model_line", 1, dry_run=True, **line)
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 1 and dry["line_id"]
        assert dry["changes"]["model_lines"]["added"] == [dry["line_id"]]
        saved = await call("add_model_line", 1, response="summary", **line)
        assert saved["revision"] == 2 and saved["line_id"] == dry["line_id"]
        gone = await call("remove_model_lines", 2, ids=[saved["line_id"]], dry_run=True)
        assert gone["dry_run"] and gone["revision"] == 2
        keys = await call("set_keynote_table", 2, dry_run=True,
                          entries=[{"key": "1A", "text": "Brick, red"}])  # fmt: skip
        assert keys["dry_run"] and keys["valid"] and keys["revision"] == 2
        assert keys["changes"]["keynotes"]["added"] == ["1A"]
        still = await call("remove_model_lines", 2, ids=[saved["line_id"]], response="summary")
        assert still["revision"] == 3  # the line was there to remove: the dry run kept it
        box = dict(name="Block", min_mm=[0, 0], max_mm=[10000, 8000])
        dry = await call("set_scope_box", 3, dry_run=True, **box)
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 3 and dry["box_id"]
        made = await call("set_scope_box", 3, response="summary", **box)
        assert made["revision"] == 4 and made["box_id"] == dry["box_id"]
        back = payload(await mcp.call_tool("restore_revision", {
            "project_id": "e", "revision": 1, "expected_revision": 4, "dry_run": True}))  # fmt: skip
        assert back["dry_run"] and back["valid"] and back["revision"] == 4
        assert back["changes"]["scope_boxes"]["removed"] == [made["box_id"]]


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
