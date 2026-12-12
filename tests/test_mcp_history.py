"""A project's history over MCP and the CLI: its revisions a page at a time, and what changed
between two of them."""

import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.cli import main

STOREY = {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000}
WALL = {"id": "w", "kind": "wall", "storey": "f0", "start": [0, 0], "end": [8000, 0],
        "height_mm": 3000, "thickness_mm": 360}  # fmt: skip
WINDOW = {"id": "win", "kind": "window", "storey": "f0", "host": "w", "offset_mm": 1000,
          "width_mm": 1000, "sill_mm": 900, "height_mm": 1300}  # fmt: skip


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


async def test_list_and_diff_revisions(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert tools["list_revisions"].annotations.readOnlyHint
        assert tools["diff_revisions"].annotations.readOnlyHint

        async def call(tool, **arguments):
            return payload(await mcp.call_tool(tool, {"project_id": "h", **arguments}))

        await call("create_project", name="History")  # r0
        await call("apply_building_changes", expected_revision=0, storeys=[STOREY],
                   elements=[WALL])  # r1  # fmt: skip
        await call("apply_building_changes", expected_revision=1, elements=[WINDOW],
                   notes="Window from the 2019 photo")  # r2  # fmt: skip
        await call("apply_building_changes", expected_revision=2,
                   elements=[{**WINDOW, "width_mm": 1200}])  # r3  # fmt: skip
        await call("apply_building_changes", expected_revision=3, remove_elements=["win"])  # r4

        listed = await call("list_revisions")
        assert listed["revision"] == 4 and listed["total"] == 5
        assert [r["revision"] for r in listed["revisions"]] == [4, 3, 2, 1, 0]
        assert [r["elements"] for r in listed["revisions"]] == [1, 2, 2, 1, 0]
        assert listed["revisions"][2]["notes_excerpt"] == "Window from the 2019 photo"
        assert listed["revisions"][0]["saved_at"] and listed["revisions"][-1]["saved_at"] is None
        assert listed["next_cursor"] is None
        first = await call("list_revisions", limit=2)
        assert [r["revision"] for r in first["revisions"]] == [4, 3]
        rest = await call("list_revisions", limit=10, cursor=first["next_cursor"])
        assert [r["revision"] for r in rest["revisions"]] == [2, 1, 0]

        # From the wall alone to now: the window came and went, so only the notes differ.
        since = await call("diff_revisions", from_revision=1)
        assert since["to_revision"] == 4 and since["changes"] == {}
        assert since["fields_changed"] == ["notes"]
        widened = await call("diff_revisions", from_revision=2, to_revision=3,
                             include_records=True)  # fmt: skip
        assert widened["changes"] == {
            "elements": {"added": [], "changed": ["win"], "removed": []}
        }  # fmt: skip
        assert widened["records"]["elements"]["changed"] == {
            "win": {"width_mm": {"before": 1000, "after": 1200}}
        }  # fmt: skip
        # Backwards: what restoring revision 2 would change.
        back = await call("diff_revisions", from_revision=4, to_revision=2, include_records=True)
        assert back["changes"]["elements"]["added"] == ["win"]
        assert back["records"]["elements"]["added"][0]["width_mm"] == 1000
        assert back["fields_changed"] == [] and back["fields"] == {}  # the notes stayed

        missing = await mcp.call_tool("diff_revisions", {"project_id": "h", "from_revision": 9})
        assert missing.isError and missing.structuredContent["code"] == "unknown_id"
        bad = await mcp.call_tool("list_revisions", {"project_id": "h", "cursor": "x"})
        assert bad.isError and "Invalid cursor" in bad.content[0].text


def test_revisions_and_diff_commands_are_the_cli_twins(tmp_path, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(tmp_path), *args])
        code = main()
        out = capsys.readouterr()
        return code, json.loads(out.out if code == 0 else out.err)

    assert run("create", "h", "--name", "History")[0] == 0
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps({"storeys": [STOREY], "elements": [WALL]}))
    assert run("apply", "h", str(batch), "--revision", "0")[0] == 0
    code, listed = run("revisions", "h", "--limit", "1")
    assert code == 0 and [r["revision"] for r in listed["revisions"]] == [1]
    assert listed["next_cursor"] == "0"
    code, diff = run("diff", "h", "0", "--records")
    assert code == 0 and diff["changes"]["elements"]["added"] == ["w"]
    assert diff["records"]["storeys"]["added"][0]["name"] == "Stue"
