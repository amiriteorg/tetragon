"""Revit's wall flip (Flip Facing, the wall's flip arrows): the wall turned round on its line."""

import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon import grips, placing
from tetragon.models import Project

WALL = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "height_mm": 3000, "thickness_mm": 400, "start_join": "butt",
        "layers": [{"material": "Brick", "thickness_mm": 108},
                   {"material": "Insulation", "thickness_mm": 292}]}  # fmt: skip
WINDOW = {"kind": "window", "id": "win", "storey": "g", "host": "w", "offset_mm": 1000,
          "width_mm": 1200, "height_mm": 1500, "sill_mm": 900}  # fmt: skip
DOOR = {"kind": "door", "id": "d", "storey": "g", "host": "w", "offset_mm": 4000,
        "width_mm": 900, "height_mm": 2100, "sill_mm": 0, "swing": "in", "hinge": "left"}  # fmt: skip


def test_a_wall_turns_round_on_its_line_and_its_openings_with_it():
    wall, *openings = placing.wall_flipped([WALL, WINDOW, DOOR], WALL)
    assert wall["start"] == [6000, 0] and wall["end"] == [0, 0]
    assert wall["end_join"] == "butt" and "start_join" not in wall
    by_id = {o["id"]: o for o in openings}
    # Re-measured from the new start: the window still spans x 1000..2200.
    assert by_id["win"]["offset_mm"] == 6000 - 1000 - 1200
    assert by_id["d"]["offset_mm"] == 6000 - 4000 - 900
    assert by_id["d"]["swing"] == "in"  # it turns with the wall: it opens to the new inside
    curved = placing.wall_flipped([], {**WALL, "arc_mm": 800})[0]
    assert curved["arc_mm"] == -800  # the same arc, run the other way
    data = {"id": "t", "name": "T",
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [wall, *openings]}  # fmt: skip
    Project.model_validate(data)


def test_flip_facing_takes_walls_and_their_openings_once():
    records = placing.flipped([WALL, WINDOW, DOOR], ["w", "d"], "facing")
    assert sorted(r["id"] for r in records) == ["d", "w", "win"]  # the door once, with its wall
    with pytest.raises(ValueError, match="doors, windows or walls"):
        placing.flipped([WALL], [], "facing")


def test_a_selected_wall_shows_its_flip_arrow_outside():
    (flip,) = [g for g in grips.grips([WALL], WALL) if g["grip"] == "flip_wall"]
    assert flip["point"] == pytest.approx((3000, -500)) and not flip["drag"]  # its exterior
    (wall,) = grips.dragged([WALL], WALL, flip, flip["point"])
    assert wall["start"] == [6000, 0]


async def test_flip_elements_over_mcp(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=["-m", "tetragon.server"],
                                   env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)})  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()

        async def call(name, arguments):
            result = await mcp.call_tool(name, arguments)
            assert not result.isError, result.content
            return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

        await call("create_project", {"project_id": "t", "name": "Flip"})
        await call("apply_building_changes", {
            "project_id": "t", "expected_revision": 0,
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [WALL, WINDOW, DOOR]})  # fmt: skip
        await call("flip_elements", {"project_id": "t", "expected_revision": 1, "ids": ["w"],
                                     "which": "facing"})  # fmt: skip
        project = await call("inspect_project", {"project_id": "t"})
        project = project.get("project", project)
        wall = next(e for e in project["elements"] if e["id"] == "w")
        assert wall["start"] == [6000, 0]
