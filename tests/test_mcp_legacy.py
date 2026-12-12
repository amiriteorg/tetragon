"""Tools removed in 0.8.0 after a minor release deprecated (the owner's call, 2026-12-11):
connect_gutter_downpipes, add_roof_furniture's gutter and add_facade_mouldings. The server no
longer lists or accepts them; add_roof_rainwater and add_sweep_along_walls replace them."""

from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.models import Project
from tetragon.server import create_server

REMOVED = {"connect_gutter_downpipes": "add_roof_rainwater",
           "add_facade_mouldings": "add_sweep_along_walls"}  # fmt: skip


def server(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    return create_server(Tetragon(Settings(workspace=tmp_path)))


async def test_the_removed_tools_are_gone_and_their_replacements_listed(tmp_path):
    tools = {t.name: t for t in await server(tmp_path).list_tools()}
    for removed, replacement in REMOVED.items():
        assert removed not in tools and replacement in tools
    furniture = tools["add_roof_furniture"]
    assert furniture.inputSchema["properties"]["kind"]["enum"] == ["skylight", "firewall"]
    assert "add_roof_rainwater" in furniture.description and "deprecated" not in (
        furniture.description.lower())  # fmt: skip


async def test_roof_furniture_refuses_a_gutter_and_still_adds_a_skylight(tmp_path, monkeypatch):
    mcp = server(tmp_path)
    service = mcp.tetragon
    service.workspace.save(Project.model_validate({"id": "p", "name": "P"}))
    monkeypatch.setattr(service, "add_roof_furniture",
                        lambda *a, **k: service.workspace.load("p"))  # fmt: skip
    async with create_connected_server_and_client_session(mcp._mcp_server) as client:
        results = {}
        for kind in ("gutter", "skylight"):
            results[kind] = await client.call_tool("add_roof_furniture", {
                "project_id": "p", "expected_revision": 0, "kind": kind, "params": {},
                "response": "summary"})  # fmt: skip
    assert results["gutter"].isError
    assert not results["skylight"].isError, results["skylight"].content
