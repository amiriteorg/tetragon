"""Schedules over MCP and the CLI: the tables a package writes, readable before packaging, a
page at a time, as JSON or CSV, for the proposal or the building as it stood."""

import csv
import io
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.cli import main
from tetragon.schedules import SCHEDULES

STOREYS = [
    {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000},
    {"id": "f1", "name": "1. sal", "elevation_mm": 3000, "height_mm": 3000},
]
WALLS = [
    {"id": "south", "kind": "wall", "storey": "f0", "start": [0, 0], "end": [12000, 0],
     "height_mm": 3000, "thickness_mm": 360},
    {"id": "south1", "kind": "wall", "storey": "f1", "start": [0, 0], "end": [12000, 0],
     "height_mm": 3000, "thickness_mm": 360},
]  # fmt: skip


def window(id, storey, host, offset, width=1000):
    return {"id": id, "kind": "window", "storey": storey, "host": host, "offset_mm": offset,
            "width_mm": width, "sill_mm": 900, "height_mm": 1300}  # fmt: skip


WINDOWS = [
    window("w1", "f0", "south", 1000),
    window("w2", "f0", "south", 3000),
    window("w3", "f0", "south", 5000, width=1400),
    window("w4", "f1", "south1", 1000),
    window("w5", "f1", "south1", 3000),
]


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


async def test_schedules_list_page_and_export(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert tools["get_schedule"].annotations.readOnlyHint
        assert tools["list_schedules"].annotations.readOnlyHint
        kinds = tools["get_schedule"].inputSchema["properties"]["kind"]["enum"]
        assert kinds == list(SCHEDULES)  # every schedule Tetragon makes

        async def call(tool, **arguments):
            return payload(await mcp.call_tool(tool, {"project_id": "s", **arguments}))

        await call("create_project", name="Schedules")
        await call("apply_building_changes", expected_revision=0, storeys=STOREYS,
                   elements=WALLS + WINDOWS)  # fmt: skip
        listed = await call("list_schedules")
        assert {s["kind"]: s["rows"] for s in listed["schedules"]}["window"] == 5
        assert {"window", "wall", "material", "area"} <= {s["kind"] for s in listed["schedules"]}

        first = await call("get_schedule", kind="window", limit=2)
        assert first["title"] == "Window Schedule" and first["row_count"] == 5
        assert [c["label"] for c in first["columns"]][:3] == ["Mark", "Type", "Level"]
        assert [r["ids"] for r in first["rows"]] == [["w1"], ["w2"]]
        assert first["total"] == "Grand total: 5" and first["revision"] == 1
        rest = await call("get_schedule", kind="window", cursor=first["next_cursor"])
        assert [r["ids"][0] for r in rest["rows"]] == ["w3", "w4", "w5"]
        assert rest["next_cursor"] is None
        # A row per type, whatever the level: four 1000 mm windows and the 1400 one.
        types = await call("get_schedule", kind="window", itemize=False)
        assert sorted(r["count"] for r in types["rows"]) == [1, 4]
        exported = await call("get_schedule", kind="window", format="csv")
        assert "rows" not in exported and "columns" not in exported
        table = list(csv.reader(io.StringIO(exported["csv"])))
        assert table[0] == ["Window Schedule"] and table[1][0] == "Mark"
        assert len(table) == 1 + 1 + 5 + 1 and table[-1] == ["Grand total: 5"]

        # Phased: the proposal demolishes w3; the building as it stood still has it.
        await call("demolish", expected_revision=1, element_ids=["w3"])
        new = await call("get_schedule", kind="window")
        old = await call("get_schedule", kind="window", phase="existing")
        assert new["row_count"] == 4 and old["row_count"] == 5

        stale = await mcp.call_tool("get_schedule", {
            "project_id": "s", "kind": "window", "cursor": first["next_cursor"]})  # fmt: skip
        assert stale.isError and "changed since this cursor" in stale.content[0].text
        other = await mcp.call_tool("get_schedule", {"project_id": "s", "kind": "door",
                                                     "cursor": "2:1:window-items-new"})  # fmt: skip
        assert other.isError and "another schedule" in other.content[0].text


def test_schedule_commands_are_the_cli_twins(tmp_path, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(tmp_path), *args])
        code = main()
        return code, capsys.readouterr()

    assert run("create", "s", "--name", "Schedules")[0] == 0
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps({"storeys": STOREYS, "elements": WALLS + WINDOWS}))
    assert run("apply", "s", str(batch), "--revision", "0")[0] == 0
    code, out = run("schedules", "s")
    assert code == 0 and "window" in {s["kind"] for s in json.loads(out.out)}
    code, out = run("schedule", "s", "window", "--csv")
    assert code == 0 and out.out.splitlines()[0] == "Window Schedule"
    assert out.out.splitlines()[-1] == "Grand total: 5"
    code, out = run("schedule", "s", "window", "--types", "--limit", "1")
    assert code == 0 and json.loads(out.out)["next_cursor"]
    code, out = run("schedule", "s", "windows")
    assert code == 1 and "Unknown schedule" in json.loads(out.err)["error"]
