"""The site's trees, hedges and lawns (tetragon.landscape): plan symbols and renders."""

import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import ValidationError

from tetragon.landscape import landscape_svg, lobed
from tetragon.models import Project
from tetragon.rendering import RenderOptions, with_site_planting

TREE = {"id": "oak", "position": [3000, -4000], "crown_radius_mm": 2500, "species": "linden"}
HEDGE = {"id": "h", "kind": "hedge", "points": [[0, -2000], [6000, -2000]], "width_mm": 600}
LAWN = {"id": "l", "kind": "lawn", "points": [[0, -6000], [6000, -6000], [6000, -2500],
                                              [0, -2500]]}  # fmt: skip


def test_a_canopy_is_lobed_and_a_plan_draws_lawn_hedge_then_trees():
    ring = lobed(0, 0, 10)
    assert all(9.2 <= (x * x + y * y) ** 0.5 <= 10.001 for x, y in ring)
    svg = landscape_svg({"trees": [TREE], "plantings": [HEDGE, LAWN]},
                        lambda p: (p[0] / 100, -p[1] / 100), 100)  # fmt: skip
    assert svg.index("landscape-lawn") < svg.index("landscape-hedge") < svg.index("tree-canopy")
    assert svg.index("tree-shadow") < svg.index("tree-canopy")  # its shadow under it
    assert 'data-tree="oak"' in svg
    assert landscape_svg({}, lambda p: p, 100) == ""


def test_the_model_keeps_them_and_checks_a_lawn(project_data):
    data = {**project_data, "trees": [TREE], "plantings": [HEDGE, LAWN]}
    saved = Project.model_validate(data).model_dump(mode="json")
    assert saved["trees"][0]["species"] == "linden" and len(saved["plantings"]) == 2
    assert "trees" not in Project.model_validate(project_data).model_dump(mode="json")
    bad = {**LAWN, "points": [[0, 0], [1000, 0]]}
    with pytest.raises(ValidationError):
        Project.model_validate({**project_data, "plantings": [bad]})


def test_renders_take_the_sites_planting_unless_they_name_their_own():
    project = {"trees": [TREE], "plantings": [HEDGE]}
    options = with_site_planting(RenderOptions(context="street"), project)
    (tree,) = options.trees
    assert tree.position_m == (3.0, -4.0) and tree.crown_radius_m == 2.5
    assert options.plantings[0].kind == "hedge" and options.plantings[0].width_m == 0.6
    studio = with_site_planting(RenderOptions(context="studio"), project)
    assert studio.trees is None and studio.plantings is None
    own = RenderOptions(context="street", trees=[{"position_m": (0, 0)}])
    assert len(with_site_planting(own, project).trees) == 1  # its own, kept


async def test_set_site_landscape_over_mcp(tmp_path):
    params = StdioServerParameters(command=sys.executable, args=["-m", "tetragon.server"],
                                   env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)})  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()

        async def call(name, arguments):
            result = await mcp.call_tool(name, arguments)
            assert not result.isError, result.content
            return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

        await call("create_project", {"project_id": "t", "name": "Garden"})
        await call("set_site_landscape", {"project_id": "t", "expected_revision": 0,
                                          "trees": [TREE], "plantings": [HEDGE, LAWN]})  # fmt: skip
        await call("set_site_landscape", {"project_id": "t", "expected_revision": 1,
                                          "trees": [{"id": "oak", "species": "birch"}],
                                          "remove_ids": ["h"]})  # fmt: skip
        project = await call("inspect_project", {"project_id": "t"})
        project = project.get("project", project)
        assert project["trees"][0]["species"] == "birch"
        assert [p["id"] for p in project["plantings"]] == ["l"]


def test_placing_a_tree_and_sketching_a_hedge_and_a_lawn():
    """The workbench's Tree, Hedge and Lawn tools (landscape.placed_*): fresh ids, a tree's
    height from its crown, a lawn's outline checked."""
    from tetragon.landscape import placed_planting, placed_tree

    site = {"trees": [TREE], "plantings": [HEDGE]}
    tree = placed_tree(site, (100, 200), "birch", 2000)
    assert tree["id"] == "tree_1" and tree["position"] == [100.0, 200.0]
    assert tree["height_mm"] == 5400 and tree["species"] == "birch"
    site["trees"].append(tree)
    assert placed_tree(site, (0, 0))["id"] == "tree_2"
    # Capy #247: a second click before the first is saved takes the next id, not the same.
    assert placed_tree(site, (0, 0), taken={"tree_2"})["id"] == "tree_3"
    assert placed_planting(site, "lawn", [(0, 0), (9, 0), (9, 9)], taken={"lawn_1"})["id"] \
        == "lawn_2"  # fmt: skip
    hedge = placed_planting(site, "hedge", [(0, 0, 0), (3000, 0, 0)], 800)
    assert hedge["id"] == "hedge_1" and hedge["points"] == [[0.0, 0.0], [3000.0, 0.0]]
    with pytest.raises(ValidationError):
        placed_planting(site, "lawn", [(0, 0), (1000, 0)])
    with pytest.raises(ValidationError):
        placed_tree(site, (0, 0), "palm")


def test_a_hedge_band_is_its_width_and_the_plan_finds_what_was_clicked():
    from tetragon.landscape import band, plan_lines, planting_at

    outline = band([(0, 0), (5000, 0), (5000, 4000)], 350)
    assert (0, 350) in [(round(x), round(y)) for x, y in outline]  # its left side
    assert (4650, 350) in [(round(x), round(y)) for x, y in outline]  # mitred inside the bend
    assert (5350, -350) in [(round(x), round(y)) for x, y in outline]  # and outside it
    assert min(x for x, _ in outline) == pytest.approx(-350, abs=1)  # the start rounded
    site = {"trees": [TREE], "plantings": [HEDGE, LAWN]}
    assert planting_at(site, (3500, -4000)) == ("trees", "oak")  # inside its crown
    assert planting_at(site, (500, -2250)) == ("plantings", "h")  # on the hedge, 250 off it
    assert planting_at(site, (500, -5900)) == ("plantings", "l")
    assert planting_at(site, (9000, 9000)) is None
    # Capy #247: a hedge may share a tree's id; the hit says which it is.
    twin = {**site, "plantings": [{**HEDGE, "id": "oak"}]}
    assert planting_at(twin, (500, -2250)) == ("plantings", "oak")
    assert len(plan_lines(site)) == 2 + 3  # lawn, hedge, and the tree's canopy, ring, trunk


def test_the_batch_adds_and_removes_trees_and_plantings(tmp_path, project_data):
    """The live session's edit (tetragon apply) carries trees and plantings."""
    from tetragon.cli import apply_batch
    from tetragon.config import Settings
    from tetragon.service import Tetragon, UnknownIds

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project_data))
    pid = project_data["id"]
    saved = apply_batch(service, pid, 0, {"trees": [TREE], "plantings": [HEDGE, LAWN]})
    assert [t["id"] for t in saved["trees"]] == ["oak"] and len(saved["plantings"]) == 2
    saved = apply_batch(service, pid, 1, {"remove_trees": ["oak"], "remove_plantings": ["h"]})
    assert saved.get("trees", []) == [] and [p["id"] for p in saved["plantings"]] == ["l"]
    with pytest.raises(UnknownIds):
        apply_batch(service, pid, 2, {"remove_trees": ["nope"]})
    with pytest.raises(ValueError, match="remove_trees"):
        apply_batch(service, pid, 2, {"remove_trees": "oak"})
