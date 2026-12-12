"""render_project's site_reference option: the renderer reads prepare_site_reference's bundle
itself, so the agent no longer pastes its context buildings and orthophoto into the options."""

import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.cli import main
from tetragon.config import Settings
from tetragon.rendering import RenderOptions, with_site_reference
from tetragon.service import Tetragon

SQUARE = [[0, 0], [10, 0], [10, 8], [0, 8]]
NEIGHBOUR = {"id": "n1", "ring": SQUARE, "party": [False] * 4, "eave_m": 9, "roof": SQUARE,
             "cap": SQUARE, "ridge_m": 12, "roof_color": "#884433"}  # fmt: skip


def bundle(workspace, project_id, image_dir=None):
    """A site reference as prepare_site_reference leaves it: the bundle beside its image."""
    out = workspace / project_id / "site-reference"
    out.mkdir(parents=True)
    (out / "ortho_ground.jpg").write_bytes(b"\xff\xd8\xff")
    image = (image_dir or out) / "ortho_ground.jpg"
    (out / "site_reference.json").write_text(json.dumps({
        "project_id": project_id, "ortho_ground": {"image": str(image), "extent_m": [-50, -40, 60, 70]},
        "context_buildings_count": 1, "context_buildings": [NEIGHBOUR],
    }))  # fmt: skip
    return out


def test_the_bundle_fills_what_the_options_leave_out(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    service.create("site", "Site")
    out = bundle(tmp_path, "site")
    options = with_site_reference(
        RenderOptions(photoreal=True, site_reference=True), service.workspace, "site"
    )
    assert options.ortho_ground_image == str((out / "ortho_ground.jpg").resolve())
    assert options.ortho_ground_extent_m == (-50, -40, 60, 70)
    assert [b.id for b in options.context_buildings] == ["n1"]
    assert options.photoreal and options.site_reference
    # What the options give themselves stays.
    own = {**NEIGHBOUR, "id": "mine"}
    kept = with_site_reference(
        RenderOptions(site_reference=True, context_buildings=[own]), service.workspace, "site"
    )
    assert [b.id for b in kept.context_buildings] == ["mine"]
    assert kept.ortho_ground_image is not None


def test_a_moved_project_finds_the_image_beside_its_bundle(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    service.create("moved", "Moved")
    out = bundle(tmp_path, "moved", image_dir=tmp_path / "elsewhere")
    options = with_site_reference(RenderOptions(site_reference=True), service.workspace, "moved")
    assert options.ortho_ground_image == str((out / "ortho_ground.jpg").resolve())


def test_no_bundle_is_refused_before_blender(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    service.create("bare", "Bare")
    with pytest.raises(ValueError, match="run prepare_site_reference first"):
        service.render("bare", "20261209T120000-0123abcd", {"site_reference": True})


async def test_render_project_takes_site_reference_over_mcp(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert "site_reference" in tools["render_project"].description
        assert "site_reference: true" in tools["prepare_site_reference"].description
        await mcp.call_tool("create_project", {"project_id": "bare", "name": "Bare"})
        result = await mcp.call_tool("render_project", {
            "project_id": "bare", "build_id": "20261209T120000-0123abcd",
            "options": {"photoreal": True, "site_reference": True}})  # fmt: skip
    assert result.isError and "run prepare_site_reference first" in result.content[0].text


def test_render_command_passes_site_reference(tmp_path, monkeypatch, capsys):
    Tetragon(Settings(workspace=tmp_path)).create("bare", "Bare")
    monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(tmp_path), "render",
                                      "bare", "20261209T120000-0123abcd", "--site-reference"])  # fmt: skip
    assert main() == 1
    assert "run prepare_site_reference first" in json.loads(capsys.readouterr().err)["error"]
