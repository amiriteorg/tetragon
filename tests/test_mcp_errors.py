"""Structured errors over MCP: every failed call is still isError with the familiar text, and
carries {code, message, hint, details} with no input echoed back and no workspace path."""

import json
import os
import subprocess
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.engine import FreeCADError
from tetragon.errors import HINTS, describe
from tetragon.providers import ProviderError
from tetragon.storage import ConflictError, UnknownProject

STOREY = {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000}
WALL = {"id": "w_s", "kind": "wall", "storey": "f0", "start": [0, 0], "end": [8000, 0],
        "height_mm": 3000, "thickness_mm": 360}  # fmt: skip
WINDOW = {"id": "win1", "kind": "window", "storey": "f0", "host": "w_s", "offset_mm": 1000,
          "width_mm": 1000, "sill_mm": 900, "height_mm": 1300}  # fmt: skip


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


def failed(result, tool, code):
    """The error result: isError, the old text prefix, and the structured part."""
    assert result.isError
    text = result.content[0].text
    assert text.startswith(f"Error executing tool {tool}: ") or code == "unknown_tool", text
    error = result.structuredContent
    assert error["code"] == code, error
    assert set(error) == {"code", "message", "hint", "details"}
    assert error["hint"] == HINTS[code]
    assert "input_value" not in text and "errors.pydantic.dev" not in text
    return error, text


async def test_failed_calls_carry_a_code_a_hint_and_details(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        payload(await mcp.call_tool("create_project", {"project_id": "err", "name": "Errors"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "err", "expected_revision": 0, "storeys": [STOREY],
            "elements": [WALL, WINDOW]}))  # fmt: skip

        stale = await mcp.call_tool("apply_building_changes", {
            "project_id": "err", "expected_revision": 0, "notes": "late"})  # fmt: skip
        error, text = failed(stale, "apply_building_changes", "revision_conflict")
        assert error["details"] == {"expected_revision": 0, "current_revision": 1}
        assert "Revision conflict" in text and "current 1" in text

        # A misspelt field fails FastMCP's argument validation, before the tool runs.
        misspelt = await mcp.call_tool("apply_building_changes", {
            "project_id": "err", "expected_revision": 1,
            "elements": [{**WALL, "thicknes_mm": 300}]})  # fmt: skip
        error, text = failed(misspelt, "apply_building_changes", "validation_error")
        assert any(e["loc"][-1] == "thicknes_mm" and "not permitted" in e["msg"]
                   for e in error["details"]["errors"])  # fmt: skip
        assert "thicknes_mm" in text and "'schema_version'" not in text

        host = await mcp.call_tool("apply_building_changes", {
            "project_id": "err", "expected_revision": 1, "remove_elements": ["w_s"]})  # fmt: skip
        error, _ = failed(host, "apply_building_changes", "host_in_use")
        assert error["details"] == {"hosts": {"w_s": ["win1"]}}

        unknown = await mcp.call_tool("apply_building_changes", {
            "project_id": "err", "expected_revision": 1, "remove_rooms": ["nope"]})  # fmt: skip
        error, _ = failed(unknown, "apply_building_changes", "unknown_id")
        assert error["details"] == {"kind": "room", "ids": ["nope"]}

        missing = await mcp.call_tool("inspect_project", {"project_id": "zzz"})
        error, text = failed(missing, "inspect_project", "unknown_project")
        assert error["details"] == {"project_id": "zzz"} and error["message"] == (
            "Unknown project: zzz")  # fmt: skip
        assert str(tmp_path) not in text and str(tmp_path.resolve()) not in text

        escape = await mcp.call_tool("create_project", {"project_id": "../escape", "name": "No"})
        failed(escape, "create_project", "validation_error")

        # A tool with an output schema fails the same way.
        history = await mcp.call_tool("family_history", {"family_id": "nope"})
        assert history.isError and history.structuredContent["code"] in {
            "invalid_request", "error", "unknown_id"}  # fmt: skip

        family = {"id": "white", "name": "White", "kind": "window", "extends": "danish-casement",
                  "parameters": {"display_color": "#ffffff"}}  # fmt: skip
        # A dry run says what would be saved and saves nothing: the first real save is new.
        dry = payload(await mcp.call_tool("save_family", {"family": family, "dry_run": True}))
        assert dry["dry_run"] and dry["creates"] and dry["revision"] == 0
        assert dry["family"]["extends"] == "danish-casement" and dry["rebased"] == []
        payload(await mcp.call_tool("save_family", {"family": family}))
        payload(await mcp.call_tool("save_family", {"family": family, "expected_revision": 0}))
        again = await mcp.call_tool("save_family", {"family": family, "expected_revision": 0})
        error, _ = failed(again, "save_family", "revision_conflict")
        assert error["details"] == {"expected_revision": 0, "current_revision": 1}
        stale = await mcp.call_tool("save_family", {"family": family, "expected_revision": 0,
                                                     "dry_run": True})  # fmt: skip
        failed(stale, "save_family", "revision_conflict")  # a dry run checks the revision too
        back = payload(await mcp.call_tool("restore_family_revision", {
            "family_id": "white", "revision": 0, "expected_revision": 1, "dry_run": True}))  # fmt: skip
        assert back["dry_run"] and back["revision"] == 2

        nothing = await mcp.call_tool("no_such_tool", {})
        error, text = failed(nothing, "no_such_tool", "unknown_tool")
        assert text == "Unknown tool: no_such_tool"


def test_describe_names_runtime_provider_and_timeout_failures(tmp_path):
    def code(exc):
        return describe(exc, (tmp_path,))["code"]

    assert code(ConflictError("Revision conflict")) == "revision_conflict"
    assert code(UnknownProject("p")) == "unknown_project"
    assert code(RuntimeError("No FreeCAD Python runtime found; configure it")) == (
        "freecad_missing")  # fmt: skip
    assert code(FreeCADError("Cannot launch configured FreeCAD Python")) == "freecad_missing"
    assert code(FreeCADError("FreeCAD build exceeded 600 seconds; no build published")) == (
        "timeout")  # fmt: skip
    assert code(FreeCADError("Missing or empty export: a.pdf")) == "freecad_error"
    assert code(RuntimeError("Blender missing; set TETRAGON_BLENDER")) == "blender_missing"
    assert code(RuntimeError("Render exceeded 900 seconds; no render published")) == "timeout"
    assert code(subprocess.TimeoutExpired(["x"], 5)) == "timeout"
    assert code(ProviderError("Datafordeler refused the request")) == "provider_error"
    assert code(KeyError("x")) == "error"
    scrubbed = describe(RuntimeError(f"Audit script missing: {tmp_path}/scripts/a.py"), (tmp_path,))
    assert scrubbed["message"] == "Audit script missing: <workspace>/scripts/a.py"
