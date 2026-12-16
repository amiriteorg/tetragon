"""Revit's stair by sketch (models.SketchRun, placing.sketched_stair): a run drawn as its
riser lines, the treads between them."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing, railings
from tetragon.models import Stair
from tetragon.stair_details import (
    stair_arrival,
    stair_footprints,
    stair_parts,
    stair_plan,
    stair_top_mm,
)  # fmt: skip

LEVELS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 2880},
          {"id": "f", "name": "F", "elevation_mm": 2880, "height_mm": 2880}]  # fmt: skip
PROJECT = {"storeys": LEVELS, "elements": []}


def fan(n=16, radius=2500, inner=1500, turn=math.pi / 2):
    """Riser lines fanned round (0, 0) through a quarter: a curved flight, each line from its
    inner (left, climbing anticlockwise) end to its outer."""
    lines = []
    for k in range(n):
        a = turn * k / (n - 1)
        c, s = math.cos(a), math.sin(a)
        lines.append([[inner * c, inner * s], [radius * c, radius * s]])
    return lines


def area(ring):
    return (
        sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1], strict=True)) / 2
    )


def test_a_sketched_stair_rises_once_at_each_riser_line():
    stair = placing.sketched_stair(PROJECT, "g", fan())
    Stair.model_validate(stair)
    assert stair["riser_mm"] == 180 and stair_top_mm(stair) == pytest.approx(2880)
    assert stair["width_mm"] == 1000  # the lines' mean length
    treads = [p for p in stair_parts(stair) if "_tread_" in p["id"]]
    assert len(treads) == 15 and all(area(t["outline"]) > 0 for t in treads)
    assert [t["base_mm"] + 40 for t in treads] == [180 * (k + 1) for k in range(15)]


def test_its_plan_breaks_at_the_cut_and_draws_from_above_on_the_next_level():
    stair = placing.sketched_stair(PROJECT, "g", fan())
    plan = stair_plan(stair, 1200)
    # Risers 0-6 lie below a 1200 cut (treads up to 1260): drawn solid, the rest dashed.
    assert len([line for line in plan["below"] if len(line) == 2]) == 7
    assert plan["breaks"] and plan["up"] == pytest.approx((2000, 0))  # its first line's middle
    (outline,) = stair_footprints(stair, 1200)
    assert area(outline) > 0
    arrival = stair_arrival(stair, 1200)
    assert arrival["lines"] and arrival["down"] is not None
    left, right = railings.stair_paths(stair)
    assert left[0][:2] == pytest.approx((1500, 0)) and right[-1][2] == pytest.approx(2880)


def test_crossed_or_short_lines_and_mirrors():
    with pytest.raises(ValueError, match="cross"):
        placing.sketched_stair(PROJECT, "g", [[[0, 0], [1000, 0]], [[1000, 300], [0, 300]],
                                              *[[[0, 300 * k], [1000, 300 * k]] for k in range(2, 16)]])  # fmt: skip
    with pytest.raises(ValueError, match="300 mm or longer"):
        placing.sketched_stair(PROJECT, "g", [[[0, 300 * k], [200, 300 * k]] for k in range(16)])
    with pytest.raises(ValueError, match="riser_mm"):
        placing.sketched_stair(PROJECT, "g", fan(n=6))  # 480 risers
    stair = placing.sketched_stair(PROJECT, "g", fan())
    with pytest.raises(ValueError, match="winds as it is sketched"):
        placing.with_winders(stair)
    with pytest.raises(ValidationError, match="rises once at each"):
        Stair.model_validate({**stair, "runs": [{**stair["runs"][0], "risers": 15}]})


def straight(x0, y0, n, width=1000, going=280):
    """n riser lines climbing +y from (x0, y0), each from its left end to its right."""
    return [[[x0, y0 + k * going], [x0 + width, y0 + k * going]] for k in range(n)]


def test_a_sketched_stair_of_two_runs_has_a_landing_between_them():
    """Revit's stair by sketch with runs: 8 and 8 riser lines, a straight landing between run
    1's last line and run 2's first. 16 equal risers to the level above; the landing at the
    top of run 1; its plan's walk line runs through the landing; each run gets railings."""
    first, second = straight(0, 0, 8), straight(0, 3160, 8)
    record = placing.sketched_stair(PROJECT, "g", [], runs=[first, second])
    stair = Stair.model_validate({**record, "id": "st"}).model_dump(mode="json")
    assert stair["riser_mm"] == 180 and [r["base_mm"] for r in stair["runs"]] == [0, 1440]
    (landing,) = stair["landings"]
    assert landing["top_mm"] == 1440
    assert sorted(map(tuple, landing["outline"])) == [(0, 1960), (0, 3160), (1000, 1960),
                                                      (1000, 3160)]  # fmt: skip
    assert stair_top_mm(stair) == 2880
    parts = stair_parts(stair)
    treads = [p for p in parts if "_tread_" in p["id"]]
    assert len(treads) == 14 and max(p["base_mm"] + 40 for p in treads) == 2880 - 180
    assert any(p["id"] == "st_landing_1" for p in parts)
    plan = stair_plan(stair, 1200)  # the cut crosses run 1
    assert plan["breaks"] and plan["walk"][0] == (500, 0)
    assert all(p[1] < 1960 for p in plan["walk"])  # it stops at the break, before the landing
    high = stair_plan(stair, 2000)  # the cut crosses run 2: the walk passes the landing
    assert (500, 2560) in high["walk"] and high["breaks"]
    assert len(railings.stair_paths(stair)) == 4  # each run's two sides


def test_a_turned_landing_is_the_turns_square_and_sketched_runs_stay_flat():
    """An L stair: run 2 climbs +x from the landing's side, and its landing is the turn's
    square; a U stair's is the half landing across both runs. An outline given is kept. A
    sketched stair's runs are all sketched and its landings have no winders."""
    first = straight(0, 0, 8)
    second = [[[1000 + k * 280, 3160], [1000 + k * 280, 2160]] for k in range(8)]
    record = placing.sketched_stair(PROJECT, "g", [], runs=[first, second])
    assert sorted(map(tuple, record["landings"][0]["outline"])) == [
        (0, 1960), (0, 3160), (1000, 1960), (1000, 3160)]  # fmt: skip
    back = [[[2200, 3160 - k * 280], [1200, 3160 - k * 280]] for k in range(8)]
    record = placing.sketched_stair(PROJECT, "g", [], runs=[first, back])
    assert sorted(map(tuple, record["landings"][0]["outline"])) == [
        (0, 1960), (0, 3160), (2200, 1960), (2200, 3160)]  # fmt: skip
    square = [[0, 1960], [1000, 1960], [1000, 3200], [0, 3200]]
    record = placing.sketched_stair(PROJECT, "g", [], runs=[first, second], landings=[square])
    stair = Stair.model_validate({**record, "id": "st"})
    assert stair.landings[0].outline[2] == (1000, 3200)
    with pytest.raises(ValueError, match="behind its last riser"):
        placing.sketched_stair(PROJECT, "g", [], runs=[first, straight(0, -3000, 8)])
    data = stair.model_dump(mode="json")
    straight_run = {"origin": [0, 0], "risers": 8, "base_mm": 1440}
    with pytest.raises(ValidationError, match="all sketched"):
        Stair.model_validate({**data, "runs": [data["runs"][0], straight_run]})
    with pytest.raises(ValidationError, match="landings are flat"):
        Stair.model_validate({**data, "landings": [{**data["landings"][0], "winders": 3}]})


def test_riser_lines_split_into_runs_where_a_landing_or_a_turn_comes():
    """As Revit reads a sketch: a gap much deeper than the going, or a turn, starts a run; a
    curved flight's small turns don't."""
    first, second = straight(0, 0, 8), straight(0, 3160, 8)
    assert [len(r) for r in placing.riser_runs(first + second)] == [8, 8]
    turned = [[[1000 + k * 280, 3160], [1000 + k * 280, 2160]] for k in range(8)]
    assert [len(r) for r in placing.riser_runs(first + turned)] == [8, 8]
    assert [len(r) for r in placing.riser_runs(fan())] == [16]
    assert placing.riser_runs([]) == []


async def test_the_mcp_tool_adds_a_stair_by_its_runs_by_sketch_or_spiral(tmp_path):
    """add_stair, as the workbench's Stair draws one: by its runs (with railings), by sketch
    (riser lines split into runs at their landing), or spiral; one way only."""
    import json

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.config import Settings
    from tetragon.models import Project
    from tetragon.server import create_server
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate({"id": "p", "name": "P", **PROJECT}))
    server = create_server(service)
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        straight_run = await client.call_tool("add_stair", {
            "project_id": "p", "expected_revision": 0, "storey_id": "g",
            "start": [0, 0], "picks": [[0, 5000]]})  # fmt: skip
        sketched = await client.call_tool("add_stair", {
            "project_id": "p", "expected_revision": 1, "storey_id": "g", "railings": False,
            "riser_lines": straight(5000, 0, 8) + straight(5000, 3160, 8)})  # fmt: skip
        spiral = await client.call_tool("add_stair", {
            "project_id": "p", "expected_revision": 2, "storey_id": "g", "railings": False,
            "centre": [12000, 2000], "start": [13500, 2000]})  # fmt: skip
        both = await client.call_tool("add_stair", {
            "project_id": "p", "expected_revision": 3, "storey_id": "g",
            "start": [0, 0], "picks": [[0, 5000]], "centre": [1, 1]})  # fmt: skip
    for result in (straight_run, sketched, spiral):
        assert not result.isError, result.content
    added = json.loads(straight_run.content[0].text)["added"]
    assert added[0].startswith("stair") and len(added) == 3  # the stair and its two railings
    assert both.isError and "one way" in both.content[0].text
    stairs = [e for e in service.workspace.load("p").model_dump(mode="json")["elements"]
              if e["kind"] == "stair"]  # fmt: skip
    assert len(stairs) == 3
    assert [r["risers"] for r in stairs[1]["runs"]] == [8, 8] and len(stairs[1]["landings"]) == 1
    assert stairs[2]["runs"][0].get("spiral")
