"""Long calls off the event loop: a build runs in a worker thread, so the server answers other
calls meanwhile, and reports its stages and a heartbeat as MCP progress. A stand-in FreeCAD
(a shell script that takes a while and writes a model) keeps the test off a real runtime."""

import asyncio
import os
import stat
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.server import HEARTBEAT_S

# The worker's contract (engine.build): `python -m tetragon.worker REQUEST RESULT`, run in the
# build's stage folder; it writes the exports there and its outcome to RESULT.
FAKE_FREECAD = """#!/bin/sh
/bin/sleep {seconds}
printf 'x' > building.FCStd
printf '{{"ok": true, "report": {{"exports": ["building.FCStd"], "project_revision": 1}}}}' > "$4"
"""


def stand_in(tmp_path, seconds):
    path = tmp_path / "fake-freecad"
    path.write_text(FAKE_FREECAD.format(seconds=seconds))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


async def test_a_build_reports_progress_and_leaves_the_server_free(tmp_path):
    seconds = HEARTBEAT_S + 1.5  # long enough for one heartbeat while FreeCAD "builds"
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path / "ws"),
             "TETRAGON_FREECAD_PYTHON": str(stand_in(tmp_path, seconds))},
    )  # fmt: skip
    notes = []

    async def heard(progress, total, message):
        notes.append((progress, total, message))

    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        await mcp.call_tool("create_project", {"project_id": "slow", "name": "Slow"})
        applied = await mcp.call_tool("apply_building_changes", {
            "project_id": "slow", "expected_revision": 0,
            "storeys": [{"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [{"id": "w", "kind": "wall", "storey": "f0", "start": [0, 0],
                          "end": [5000, 0], "height_mm": 3000, "thickness_mm": 300}],
            "response": "summary"})  # fmt: skip
        assert not applied.isError
        started = time.monotonic()
        build = asyncio.create_task(
            mcp.call_tool(
                "build_project",
                {"project_id": "slow", "formats": ["fcstd"]},
                progress_callback=heard,
            )
        )
        await asyncio.sleep(1.0)
        status = await mcp.call_tool("tetragon_status", {})
        answered = time.monotonic() - started
        built = await build
        finished = time.monotonic() - started
    assert not status.isError and not built.isError, built.content
    # The status call came back while FreeCAD was still at work.
    assert answered < seconds - 1 < finished
    messages = [m for _, _, m in notes]
    stages = [m.split(" (")[0] for m in messages]
    assert stages[:2] == ["Checking the model", "Building in FreeCAD"]
    assert stages[-2:] == ["Publishing the build", "Done"]
    assert stages.count("Building in FreeCAD") >= 2  # a heartbeat while it worked
    values = [p for p, _, _ in notes]
    assert values == sorted(values) and len(set(values)) == len(values)
    assert all(total is None for _, total, _ in notes)
