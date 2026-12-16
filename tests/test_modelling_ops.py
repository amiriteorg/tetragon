"""Revit-style modelling operations for agents: roof over walls, sweep along walls, attach
walls and wall joins, through the service as MCP and the CLI call them."""

import json
import math
import subprocess
import sys

import pytest

from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon


def house(tmp_path):
    corners = [(0, 0), (9000, 0), (9000, 6000), (0, 6000)]
    walls = [{"kind": "wall", "id": f"w{i}", "storey": "g", "start": list(a),
              "end": list(corners[(i + 1) % 4]), "height_mm": 3000, "thickness_mm": 360,
              "role": "exterior"} for i, a in enumerate(corners)]  # fmt: skip
    walls.append({"kind": "wall", "id": "loft", "storey": "g", "start": [4000, 1500],
                  "end": [4000, 4500], "height_mm": 2500, "thickness_mm": 100,
                  "role": "interior"})  # fmt: skip
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(
        Project.model_validate(
            {
                "id": "house",
                "name": "House",
                "elements": walls,
                "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            }
        )  # fmt: skip
    )
    return service


def by_id(project):
    return {e.id: e.model_dump(mode="json") for e in project.elements}


def test_a_roof_over_walls_in_any_order_with_gables_and_its_walls_attached(tmp_path):
    service = house(tmp_path)
    project = service.roof_over_walls(
        "house", 0, ["w2", "w0", "w3", "w1"], pitch_deg=40, overhang_mm=180,
        gable_wall_ids=["w1", "w3"], roof_id="roof",
    )  # fmt: skip
    elements = by_id(project)
    roof = elements["roof"]
    assert roof["roof_type"] == "outline" and roof["overhang_mm"] == 180
    assert roof["rafter_cut"] == "two_cut_plumb" and roof["pitch_deg"] == 40
    # On the outer faces, the gables over the east and west walls.
    assert sorted(map(tuple, roof["outline"])) == [(-180, -180), (-180, 6180), (9180, -180),
                                                    (9180, 6180)]  # fmt: skip
    edges = {i: (roof["outline"][i], roof["outline"][(i + 1) % 4]) for i in range(4)}
    gables = {tuple(map(tuple, edges[i])) for i in roof["gable_edges"]}
    assert all(a[0] == b[0] for a, b in gables) and len(gables) == 2  # the x = const edges
    assert roof["eaves_mm"] == pytest.approx(3000 + 200 / math.cos(math.radians(40)), abs=0.01)
    for wall in ("w0", "w1", "w2", "w3"):
        assert elements[wall]["cap_by"] == ["roof"] and elements[wall]["height_mm"] > 3000
    assert "cap_by" not in elements["loft"] or elements["loft"]["cap_by"] == []
    # Revisions are checked, and walls that don't enclose a roof are refused.
    with pytest.raises(ValueError, match="Revision conflict"):
        service.roof_over_walls("house", 0, ["w0", "w1", "w2", "w3"])
    with pytest.raises(ValueError, match="Not walls"):
        service.roof_over_walls("house", 1, ["w0", "roof"])


def test_a_cornice_along_walls_seats_a_two_cut_roof_and_partitions_attach(tmp_path):
    service = house(tmp_path)
    project = service.roof_over_walls(
        "house", 0, ["w0", "w1", "w2", "w3"], pitch_deg=40, overhang_mm=180, roof_id="roof"
    )
    roof = by_id(project)["roof"]
    # The fascia's foot: the eave's top less the overhang's drop, less the fascia.
    seat = roof["eaves_mm"] - 180 * math.tan(math.radians(40)) - 20
    project = service.sweep_along_walls(
        "house", 1, ["w3", "w1", "w0", "w2"], family="masonry-cornice", sweep_id="cornice",
        under_roof_id="roof",
    )  # fmt: skip
    cornice = by_id(project)["cornice"]
    assert cornice["kind"] == "cornice" and cornice["family"] == "masonry-cornice"
    path = cornice["path"]
    assert path[0] == path[-1] and len(path) == 5  # closed round the house
    assert {(round(x), round(y)) for x, y, _ in path} == {(-180, -180), (-180, 6180),
                                                         (9180, 6180), (9180, -180)}  # fmt: skip
    assert max(p[1] for p in cornice["profile"]) + path[0][2] == pytest.approx(seat, abs=0.1)
    with pytest.raises(ValueError, match="one of them"):
        service.sweep_along_walls("house", 2, ["w0"], 2000)
    with pytest.raises(ValueError, match="height or the roof"):
        service.sweep_along_walls("house", 2, ["w0"], family="masonry-cornice")
    project = service.attach_walls("house", 2, ["loft"], "roof")
    loft = by_id(project)["loft"]
    assert loft["cap_by"] == ["roof"] and loft["height_mm"] > 2500
    project = service.attach_walls("house", 3, ["loft"], "roof", detach=True)
    assert by_id(project)["loft"]["cap_by"] == [] and by_id(project)["loft"]["height_mm"] == 3000


def test_attach_walls_stands_a_wall_on_a_floor_with_end_base(tmp_path):
    """attach_walls end "base" (Revit's Attach Wall: Base): the partition stands on a raised
    floor (Wall.base_by), previewed first; detached, it lets go. The MCP tool offers the
    choice."""
    import asyncio

    from tetragon.server import create_server

    service = house(tmp_path)
    deck = {"kind": "slab", "id": "deck", "storey": "g", "thickness_mm": 150, "base_mm": 200,
            "outline": [[3000, 1000], [5000, 1000], [5000, 5000], [3000, 5000]]}  # fmt: skip
    service.apply("house", 0, elements=[deck])
    preview = service.attach_walls("house", 1, ["loft"], "deck", end="base", dry_run=True)
    assert preview["dry_run"] and service.workspace.load("house").revision == 1
    project = service.attach_walls("house", 1, ["loft"], "deck", end="base")
    loft = by_id(project)["loft"]
    assert loft["base_by"] == ["deck"] and loft.get("cap_by", []) == []
    assert (loft["base_mm"], loft["height_mm"]) == (0, 2500)  # the deck's underside is higher
    project = service.attach_walls("house", 2, ["loft"], "deck", end="base", detach=True)
    assert "base_by" not in by_id(project)["loft"]
    with pytest.raises(ValueError, match='"top" or "base"'):
        service.attach_walls("house", 3, ["loft"], "deck", end="side")
    tools = {t.name: t for t in asyncio.run(create_server(service).list_tools())}
    assert tools["attach_walls"].inputSchema["properties"]["end"]["enum"] == ["top", "base"]


def test_set_wall_join_sets_both_ends_of_a_corner(tmp_path):
    service = house(tmp_path)
    project = service.set_wall_join("house", 0, "w0", "w1", "butt", "w1")
    elements = by_id(project)
    assert elements["w1"]["start_join"] == "butt" and "end_join" not in elements["w0"]
    project = service.set_wall_join("house", 1, "w1", "w0", "butt", "w0")
    elements = by_id(project)
    assert elements["w0"]["end_join"] == "butt" and "start_join" not in elements["w1"]
    project = service.set_wall_join("house", 2, "w0", "w1", "none")
    elements = by_id(project)
    assert elements["w0"]["end_join"] == elements["w1"]["start_join"] == "none"
    project = service.set_wall_join("house", 3, "w0", "w1", "auto")
    elements = by_id(project)
    assert "end_join" not in elements["w0"] and "start_join" not in elements["w1"]
    with pytest.raises(ValueError, match="don't meet end to end"):
        service.set_wall_join("house", 4, "w0", "w2", "miter")


def test_the_cli_runs_the_operations(tmp_path):
    house(tmp_path)

    def run(*args):
        result = subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), *args],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        return json.loads(result.stdout)

    project = run("roof-over-walls", "house", "w0", "w1", "w2", "w3", "--revision", "0",
                  "--pitch", "35", "--gable", "w1", "--roof-id", "roof")  # fmt: skip
    assert project["revision"] == 1
    roof = next(e for e in project["elements"] if e["id"] == "roof")
    assert roof["gable_edges"] == [1]
    project = run("sweep-along-walls", "house", "w0", "w1", "--revision", "1", "--height",
                  "2800", "--profile", "[[0, 0], [120, 0], [120, 150], [0, 150]]")  # fmt: skip
    sweep = next(e for e in project["elements"] if e["kind"] == "cornice")
    assert len(sweep["path"]) == 3 and sweep["path"][0][2] == 2800
    project = run("wall-join", "house", "w2", "w3", "miter", "--revision", "2")
    joined = {e["id"]: e for e in project["elements"]}
    assert joined["w2"]["end_join"] == joined["w3"]["start_join"] == "miter"
    project = run("attach-walls", "house", "roof", "loft", "--revision", "3")
    assert next(e for e in project["elements"] if e["id"] == "loft")["cap_by"] == ["roof"]


def test_dormers_from_plan_points_on_a_roof_over_walls(tmp_path):
    service = house(tmp_path)
    service.roof_over_walls(
        "house", 0, ["w0", "w1", "w2", "w3"], pitch_deg=40, overhang_mm=300,
        gable_wall_ids=["w1", "w3"], roof_id="roof",
    )  # fmt: skip
    project = service.add_dormers(
        "house", 1, "roof", [[2500, 900], [6500, 900], [4500, 5100]], width_mm=1600,
        front_height_mm=1100, window_height_mm=800,
    )  # fmt: skip
    dormers = [e.model_dump(mode="json") for e in project.elements if e.kind == "dormer"]
    assert [d["id"] for d in dormers] == ["dormer_1", "dormer_2", "dormer_3"]
    south, _, north = dormers
    # The roof's outline starts at the walls' outer corner (-180, -180): edge 0 is the south
    # eave, edge 2 the north one; offsets run along each edge from its start.
    assert south["edge"] == 0 and south["offset_mm"] == 2680 and south["setback_mm"] == 1080
    assert north["edge"] == 2 and north["offset_mm"] == 9180 - 4500 and north["setback_mm"] == 1080
    assert all(d["width_mm"] == 1600 and d["front_height_mm"] == 1100 for d in dormers)
    assert all(d["window"]["height_mm"] == 800 for d in dormers)
    with pytest.raises(ValueError, match="slope of the roof"):
        service.add_dormers("house", 2, "roof", [[20000, 20000]])
    project = service.add_dormers("house", 2, "roof", [[4500, 900]], window=False, roof_type="shed")
    shed = next(e for e in project.elements if e.id == "dormer_4").model_dump(mode="json")
    assert shed["roof_type"] == "shed" and shed.get("window") is None


def test_a_low_or_narrow_dormer_gets_a_window_that_fits(tmp_path):
    """A dormer lower or narrower than the default window leaves room for had its batch
    refused ("must fit under its eave"): the window's default sizes now fit its front, while
    sizes given stay as they are."""
    service = house(tmp_path)
    service.roof_over_walls(
        "house", 0, ["w0", "w1", "w2", "w3"], pitch_deg=40, overhang_mm=300,
        gable_wall_ids=["w1", "w3"], roof_id="roof",
    )  # fmt: skip
    project = service.add_dormers(
        "house", 1, "roof", [[2500, 700]], width_mm=1100, front_height_mm=1000
    )
    window = next(e for e in project.elements if e.kind == "dormer").window
    assert window.sill_mm == 150 and window.height_mm == 750  # head 100 under the eave
    assert window.width_mm == 1100 - 2 * 150 - 200
    project = service.add_dormers(
        "house", 2, "roof", [[6500, 700]], front_height_mm=1000, window_height_mm=600
    )
    second = next(e for e in project.elements if e.id == "dormer_2").window
    assert second.height_mm == 600 and second.sill_mm == 300  # given: kept; it fits
    with pytest.raises(ValueError, match="fit under its eave"):
        service.add_dormers("house", 3, "roof", [[4500, 700]], front_height_mm=800,
                            window_height_mm=900)  # fmt: skip
