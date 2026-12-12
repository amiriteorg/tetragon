"""Every MCP tool from the command line (the MCP audit's C8): `tetragon tools` lists them by
toolset, and `tetragon call TOOL '{json}'` runs any of them through the MCP server itself, with
its validation and its errors."""

import io
import json
import stat
import sys

from tetragon.cli import main
from tetragon.server import TOOLS, TOOLSETS


def run(monkeypatch, capsys, workspace, *args, stdin=None):
    monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(workspace), *args])
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = main()
    out = capsys.readouterr()
    return code, json.loads(out.out if code == 0 else out.err)


def test_tools_lists_every_tool_by_toolset(tmp_path, monkeypatch, capsys):
    code, listed = run(monkeypatch, capsys, tmp_path, "tools")
    assert code == 0 and list(listed) == list(TOOLSETS)
    assert {t["name"] for tools in listed.values() for t in tools} == set(TOOLS)
    assert {"name": "inspect_project", "title": TOOLS["inspect_project"][0],
            "effect": "read"} in listed["core"]  # fmt: skip
    code, render = run(monkeypatch, capsys, tmp_path, "tools", "--toolset", "render")
    assert code == 0 and list(render) == ["render"]
    code, failed = run(monkeypatch, capsys, tmp_path, "tools", "--toolset", "rendr")
    assert code == 1 and "Unknown toolset 'rendr'" in failed["error"]


def test_call_runs_any_tool_with_its_validation_and_errors(tmp_path, monkeypatch, capsys):
    code, created = run(monkeypatch, capsys, tmp_path, "call", "create_project",
                        '{"project_id": "p", "name": "P", "response": "summary"}')  # fmt: skip
    assert code == 0 and created["project_id"] == "p" and created["revision"] == 0
    batch = {"project_id": "p", "expected_revision": 0, "response": "summary",
             "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
             "elements": [{"id": "w", "kind": "wall", "storey": "g", "start": [0, 0],
                           "end": [5000, 0], "height_mm": 3000, "thickness_mm": 300}]}  # fmt: skip
    code, applied = run(monkeypatch, capsys, tmp_path, "call", "apply_building_changes", "-",
                        stdin=json.dumps(batch))  # fmt: skip
    assert code == 0 and applied["revision"] == 1
    # A tool the CLI had no command of its own for: what stands at a plan point.
    code, found = run(monkeypatch, capsys, tmp_path, "call", "find_elements_at",
                      '{"project_id": "p", "point_mm": [2500, 100]}')  # fmt: skip
    assert code == 0 and [e["id"] for e in found["elements"]] == ["w"]
    # The server's errors, with their code and hint.
    code, conflict = run(monkeypatch, capsys, tmp_path, "call", "set_phase",
                         '{"project_id": "p", "expected_revision": 0, "element_ids": ["w"], '
                         '"phase_created": "existing"}')  # fmt: skip
    assert code == 1 and conflict["code"] == "revision_conflict"
    assert conflict["details"]["current_revision"] == 1 and conflict["hint"]
    code, invalid = run(monkeypatch, capsys, tmp_path, "call", "get_elements", '{"limit": 5}')
    assert code == 1 and invalid["code"] == "validation_error"
    code, unknown = run(monkeypatch, capsys, tmp_path, "call", "bake_project", "{}")
    assert code == 1 and unknown["code"] == "unknown_tool"
    code, bad = run(monkeypatch, capsys, tmp_path, "call", "get_elements", "[1]")
    assert code == 1 and "JSON object" in bad["error"]


def test_call_runs_a_long_tool_without_a_client(tmp_path, monkeypatch, capsys):
    """build_project reports MCP progress to a client that asks; from the CLI there is none."""
    freecad = tmp_path / "fake-freecad"
    freecad.write_text(
        "#!/bin/sh\nprintf 'x' > building.FCStd\n"
        """printf '{"ok": true, "report": {"exports": ["building.FCStd"], """
        """"project_revision": 1}}' > "$4"\n"""
    )
    freecad.chmod(freecad.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("TETRAGON_FREECAD_PYTHON", str(freecad))
    workspace = tmp_path / "ws"
    batch = {"project_id": "p", "name": "P"}
    run(monkeypatch, capsys, workspace, "call", "create_project", json.dumps(batch))
    wall = {"project_id": "p", "expected_revision": 0, "response": "summary",
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [{"id": "w", "kind": "wall", "storey": "g", "start": [0, 0],
                          "end": [5000, 0], "height_mm": 3000, "thickness_mm": 300}]}  # fmt: skip
    run(monkeypatch, capsys, workspace, "call", "apply_building_changes", json.dumps(wall))
    code, built = run(monkeypatch, capsys, workspace, "call", "build_project",
                      '{"project_id": "p", "formats": ["fcstd"]}')  # fmt: skip
    assert code == 0, built
    assert built["exports"][0].endswith("building.FCStd") and built["is_current_revision"]


def test_call_waits_for_a_job_it_starts(tmp_path, monkeypatch, capsys):
    """A job runs in the process `call` runs in, which ends when the command does: `call
    start_job` waits for it, saying its stages on stderr, and prints its finished record."""
    freecad = tmp_path / "fake-freecad"
    freecad.write_text(
        "#!/bin/sh\nprintf 'x' > building.FCStd\n"
        """printf '{"ok": true, "report": {"exports": ["building.FCStd"], """
        """"project_revision": 1}}' > "$4"\n"""
    )
    freecad.chmod(freecad.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("TETRAGON_FREECAD_PYTHON", str(freecad))
    workspace = tmp_path / "ws"
    run(monkeypatch, capsys, workspace, "call", "create_project",
        json.dumps({"project_id": "p", "name": "P"}))  # fmt: skip
    wall = {"project_id": "p", "expected_revision": 0, "response": "summary",
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [{"id": "w", "kind": "wall", "storey": "g", "start": [0, 0],
                          "end": [5000, 0], "height_mm": 3000, "thickness_mm": 300}]}  # fmt: skip
    run(monkeypatch, capsys, workspace, "call", "apply_building_changes", json.dumps(wall))
    monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(workspace), "call",
                                      "start_job", json.dumps({"kind": "build", "project_id": "p",
                                      "arguments": {"formats": ["fcstd"]}})])  # fmt: skip
    code = main()
    out = capsys.readouterr()
    record = json.loads(out.out)
    assert code == 0 and record["status"] == "done", record
    assert record["result"]["exports"][0].endswith("building.FCStd")
    assert "build: Checking the model" in out.err
