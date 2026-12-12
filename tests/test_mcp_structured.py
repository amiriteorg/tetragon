"""Structured results for the core tools (the MCP audit's C1): each advertises an outputSchema,
and a call returns its result as structuredContent too, the same as its text, which stays as
it was. The SDK validates each result against the schema, so a call here that returned
something its schema doesn't allow would come back as an error."""

import json
import os
import stat
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.server import create_server

TYPED = {"tetragon_status", "inspect_project", "get_elements", "list_schedules", "get_schedule",
         "list_revisions", "build_project", "audit_build_geometry", "get_audit_findings",
         "render_project", "create_proposal_package"}  # fmt: skip

# A stand-in FreeCAD worker (as tests/test_mcp_progress.py): writes a model and the outcome.
FAKE_FREECAD = """#!/bin/sh
printf 'x' > building.FCStd
printf '{"ok": true, "report": {"exports": ["building.FCStd"], "project_revision": 1}}' > "$4"
"""

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
ELEMENTS = [
    {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [6000, 0],
     "height_mm": 3000, "thickness_mm": 300},
    {"id": "win", "kind": "window", "storey": "g", "host": "w", "offset_mm": 1000,
     "width_mm": 1200, "height_mm": 1500, "sill_mm": 900},
]  # fmt: skip


def same_as_text(result):
    assert not result.isError, result.content
    assert result.structuredContent == json.loads(result.content[0].text)
    return result.structuredContent


async def test_the_core_tools_return_their_text_as_structured_content_too(tmp_path):
    freecad = tmp_path / "fake-freecad"
    freecad.write_text(FAKE_FREECAD)
    freecad.chmod(freecad.stat().st_mode | stat.S_IXUSR)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path / "ws"),
             "TETRAGON_FREECAD_PYTHON": str(freecad)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        await mcp.call_tool("create_project", {"project_id": "p", "name": "P"})
        applied = await mcp.call_tool("apply_building_changes", {
            "project_id": "p", "expected_revision": 0, "storeys": STOREYS,
            "elements": ELEMENTS, "response": "summary"})  # fmt: skip
        assert not applied.isError
        call = mcp.call_tool
        status = same_as_text(await call("tetragon_status", {}))
        full = same_as_text(await call("inspect_project", {"project_id": "p"}))
        summary = same_as_text(await call("inspect_project",
                                          {"project_id": "p", "detail": "summary"}))  # fmt: skip
        page = same_as_text(await call("get_elements", {"project_id": "p", "ids": ["win", "x"]}))
        listed = same_as_text(await call("list_schedules", {"project_id": "p"}))
        schedule = same_as_text(await call("get_schedule", {"project_id": "p", "kind": "window"}))
        csv = same_as_text(await call("get_schedule",
                                      {"project_id": "p", "kind": "window", "format": "csv"}))  # fmt: skip
        revisions = same_as_text(await call("list_revisions", {"project_id": "p"}))
        built = same_as_text(await call("build_project",
                                        {"project_id": "p", "formats": ["fcstd"]}))  # fmt: skip
        failed = await call("get_elements", {"project_id": "nope"})
    for name in TYPED:
        schema = tools[name].outputSchema
        assert schema and schema["type"] == "object", name
    assert set(tools["build_project"].outputSchema["required"]) == {
        "build_id", "project_revision", "exports", "warnings", "directory",
        "is_current_revision"}  # fmt: skip
    # Untyped tools keep returning text only.
    assert tools["find_elements_at"].outputSchema is None
    assert "providers" in status and "workspace" in status
    assert full["project"]["id"] == "p" and summary["counts"]
    assert [e["id"] for e in page["elements"]] == ["win"] and page["missing"] == ["x"]
    assert listed["revision"] == 1 and schedule["row_count"] == 1 and "csv" in csv
    assert revisions["total"] == 2
    assert built["exports"][0].endswith("building.FCStd") and built["is_current_revision"]
    # A failed call keeps its error content, unvalidated against the tool's schema.
    assert failed.isError and failed.structuredContent["code"] == "unknown_project"


@pytest.fixture
def server(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    return create_server(Tetragon(Settings(workspace=tmp_path)))


AUDIT = {"project_id": "p", "build_id": "b", "audit_path": "/x/audit.json",
         "geometry_validated": 2, "status": "complete", "pairs_checked": 1, "clash_count": 0,
         "findings": [], "truncated": False, "reuse": None, "room_audit": None}  # fmt: skip
FINDINGS = {"project_id": "p", "build_id": "b", "audit_path": "audit.json", "total": 0,
            "count": 0, "next_cursor": None, "findings": []}  # fmt: skip
RENDER = {"render_id": "r", "look": {"id": "summer-golden"}, "gates": {"passed": True},
          "directory": "/x/r", "image": "/x/r/render.png", "scene": None}  # fmt: skip
PACKAGE = {"project_id": "p", "revision": 3, "build_id": "b", "directory": "/x/pkg",
           "zip": "/x/pkg.zip", "files": ["manifest.json"], "clash_count": 0, "warnings": []}  # fmt: skip


@pytest.mark.parametrize(
    "tool, method, returned, arguments",
    [
        ("audit_build_geometry", "audit_build", AUDIT, {"project_id": "p"}),
        ("get_audit_findings", "get_audit_findings", FINDINGS, {"project_id": "p"}),
        ("render_project", "render", RENDER, {"project_id": "p", "build_id": "b"}),
        ("create_proposal_package", "package", PACKAGE, {"project_id": "p"}),
    ],
)
async def test_the_freecad_and_blender_results_pass_their_schemas(
    server, monkeypatch, tool, method, returned, arguments
):
    """The shapes service.audit_build, get_audit_findings, rendering.render and service.package
    return (FreeCAD and Blender are stood in for), through the SDK's own output validation."""
    monkeypatch.setattr(server.tetragon, method, lambda *a, **k: dict(returned))
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        result = await client.call_tool(tool, arguments)
        assert same_as_text(result) == returned
        # Without a field its schema requires, the SDK refuses the result.
        monkeypatch.setattr(server.tetragon, method,
                            lambda *a, **k: {k: v for k, v in returned.items() if k != "build_id"
                                             and k != "directory"})  # fmt: skip
        broken = await client.call_tool(tool, arguments)
        assert broken.isError


async def test_a_status_without_freecad_or_blender_passes_its_schema(server, monkeypatch):
    """On a machine with neither (CI's Linux runner), both are null."""
    status = server.tetragon.settings.status()
    missing = {**status, "freecad_python": None, "blender": None}
    monkeypatch.setattr(type(server.tetragon.settings), "status", lambda self: dict(missing))
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        assert same_as_text(await client.call_tool("tetragon_status", {})) == missing
