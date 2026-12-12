"""Revit's Shaft Opening (placing.shaft_cut, MCP cut_shaft): holes through floors and
ceilings between two levels."""

import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon import placing
from tetragon.models import Project

STOREYS = [{"id": s, "name": s.upper(), "elevation_mm": e, "height_mm": 3000}
           for s, e in (("g", 0), ("f", 3000), ("s", 6000))]  # fmt: skip
SQUARE = [[0, 0], [8000, 0], [8000, 6000], [0, 6000]]
ELEMENTS = [{"kind": "slab", "id": f"floor_{s}", "storey": s, "outline": SQUARE,
             "thickness_mm": 200} for s in ("g", "f", "s")] + [
    {"kind": "ceiling", "id": f"ceiling_{s}", "storey": s, "outline": SQUARE, "height_mm": 2600}
    for s in ("g", "f", "s")]  # fmt: skip
SHAFT = [[1000, 1000], [1000, 2500], [3000, 2500], [3000, 1000]]  # clockwise: turned round


def project():
    return {"id": "t", "name": "T", "storeys": STOREYS, "elements": ELEMENTS}


def test_a_shaft_opens_the_floors_above_its_base_and_the_ceilings_below_its_top():
    records = {r["id"]: r for r in placing.shaft_cut(project(), SHAFT, "g", "s")}
    assert set(records) == {"floor_f", "floor_s", "ceiling_g", "ceiling_f"}
    hole = records["floor_f"]["openings"][0]
    assert (
        sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(hole, hole[1:] + hole[:1], strict=True)) > 0
    )
    data = {**project(), "elements": [records.get(e["id"], e) for e in ELEMENTS]}
    Project.model_validate(data)
    # A second shaft beside it: both openings kept.
    again = {r["id"]: r for r in placing.shaft_cut(
        data, [[5000, 1000], [6000, 1000], [6000, 2000], [5000, 2000]], "g", "f")}  # fmt: skip
    assert set(again) == {"floor_f", "ceiling_g"} and len(again["floor_f"]["openings"]) == 2


def test_a_shaft_is_refused_where_it_cannot_cut_cleanly():
    with pytest.raises(ValueError, match="partly over floor_f"):
        placing.shaft_cut(project(), [[7000, 1000], [9000, 1000], [9000, 2000], [7000, 2000]],
                          "g", "f")  # fmt: skip
    with pytest.raises(ValueError, match="above its base"):
        placing.shaft_cut(project(), SHAFT, "f", "g")
    with pytest.raises(ValueError, match="cuts no floor"):
        placing.shaft_cut(project(), [[9000, 9000], [9500, 9000], [9500, 9500]], "g", "f")


async def test_cut_shaft_over_mcp(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=["-m", "tetragon.server"],
                                   env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)})  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()

        async def call(name, arguments):
            result = await mcp.call_tool(name, arguments)
            assert not result.isError, result.content
            return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

        await call("create_project", {"project_id": "t", "name": "Shaft"})
        await call("apply_building_changes", {"project_id": "t", "expected_revision": 0,
                                              "storeys": STOREYS, "elements": ELEMENTS})  # fmt: skip
        dry = await call("cut_shaft", {"project_id": "t", "expected_revision": 1,
                                       "outline": SHAFT, "base_level": "g", "top_level": "f",
                                       "dry_run": True})  # fmt: skip
        assert dry["dry_run"] and dry["cut"] == ["floor_f", "ceiling_g"]
        done = await call("cut_shaft", {"project_id": "t", "expected_revision": 1,
                                        "outline": SHAFT, "base_level": "g", "top_level": "f",
                                        "response": "summary"})  # fmt: skip
        assert done["cut"] == ["floor_f", "ceiling_g"]
