"""Summary results over MCP: writes that say what changed instead of returning the whole
project, inspect_project's summary, and apply_building_changes' dry run and full batch."""

import json
import os
import sys
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Every tool that returns the whole project; each takes response="summary".
WRITES = {
    "create_project", "apply_building_changes", "restore_revision", "set_opening_sill_heights",
    "set_element_parameters", "change_element_type", "delete_elements", "modify_elements",
    "set_opening_head_heights", "align_door_lines", "create_balcony_detail_sheets", "create_roof_edge_details",
    "fit_facade_band", "add_roof_rainwater",
    "add_window_hoods", "add_entrance_portals", "add_roof_furniture", "add_roof_over_walls",
    "add_sweep_along_walls", "attach_walls", "add_dormers", "set_phase", "demolish",
    "set_revisions", "set_option_set", "set_site_landscape", "set_design_option", "make_primary_option",
    "accept_primary_option", "delete_design_option", "set_wall_join", "create_view_sheets",
    "apply_drawing_annotations", "add_annotation", "add_detail_component", "detail_family", "add_legend", "tag_all_in_view", "cut_shaft", "add_curtain_wall", "add_floor", "add_ceiling", "add_room", "cut_roof_opening", "add_extruded_roof", "add_wall_reveal", "cut_wall_opening", "add_ramp", "add_stair", "stack_stair", "flip_elements", "add_model_text", "add_toposurface", "add_paint", "toposurface_from_dhm", "join_geometry", "create_model_group", "place_model_group", "sync_model_group", "ungroup_model_group", "detail_group", "apply_facade_spec", "set_view_graphics", "set_view_filter", "set_scope_box", "assign_scope_box", "duplicate_dependent_view", "place_matchlines", "add_model_line", "add_in_place_form", "add_curtain_system", "add_by_face", "add_wall_dimensions", "update_to_face", "set_curtain_panel", "remove_model_lines", "set_keynote_table", "add_keynote", "add_keynote_legend", "set_view_template", "apply_view_template", "import_reference", "calibrate_reference", "bind_site_address",
    "collect_site_context", "create_view", "edit_view", "create_sheet", "place_view_on_sheet",
    "place_schedule_on_sheet", "place_legend_on_sheet", "add_level",
}  # fmt: skip
STOREY = {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3200}
WALL = {"id": "w_s", "kind": "wall", "storey": "f0", "start": [0, 0], "end": [10000, 0],
        "height_mm": 3200, "thickness_mm": 400}  # fmt: skip
WINDOW = {"id": "win1", "kind": "window", "storey": "f0", "host": "w_s", "offset_mm": 1500,
          "width_mm": 1100, "sill_mm": 900, "height_mm": 1500}  # fmt: skip
DOOR = {"id": "door1", "kind": "door", "storey": "f0", "host": "w_s", "offset_mm": 5000,
        "width_mm": 1200, "sill_mm": 220, "height_mm": 2200}  # fmt: skip


@asynccontextmanager
async def client(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


def text(result):
    return "".join(c.text for c in result.content if hasattr(c, "text"))


def payload(result):
    assert not result.isError, result.content
    return json.loads(text(result))


async def test_every_project_write_takes_a_summary_response(tmp_path):
    async with client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
    takes = {n for n, t in tools.items() if "response" in t.inputSchema["properties"]}
    assert takes == WRITES
    for name in WRITES:
        spec = tools[name].inputSchema["properties"]["response"]
        assert spec["default"] == "full" and spec["enum"] == ["full", "summary"], name
        assert "summary" in spec["description"]


async def test_summary_says_what_changed_and_full_stays_the_default(tmp_path):
    async with client(tmp_path) as mcp:
        created = payload(await mcp.call_tool("create_project", {
            "project_id": "arch", "name": "Arch", "response": "summary"}))  # fmt: skip
        assert created["revision"] == 0 and created["previous_revision"] is None
        assert created["changes"] == {} and created["project_id"] == "arch"
        applied = payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "arch", "expected_revision": 0, "storeys": [STOREY],
            "elements": [WALL, WINDOW, DOOR], "response": "summary"}))  # fmt: skip
        assert applied["revision"] == 1 and applied["previous_revision"] == 0
        assert applied["changes"]["elements"] == {
            "added": ["w_s", "win1", "door1"], "changed": [], "removed": []}  # fmt: skip
        assert applied["changes"]["storeys"]["added"] == ["f0"]
        assert applied["element_count"] == 3 and "elements" not in applied
        assert isinstance(applied["warnings"], list)
        # One window wider: only it changed; the default answer is still the whole project.
        full = payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "arch", "expected_revision": 1,
            "elements": [{**WINDOW, "width_mm": 1200}]}))  # fmt: skip
        assert full["revision"] == 2 and len(full["elements"]) == 3
        sills = payload(await mcp.call_tool("set_opening_sill_heights", {
            "project_id": "arch", "expected_revision": 2, "opening_ids": ["win1"],
            "sill_above_floor_mm": 950, "evidence": {"status": "design"},
            "response": "summary"}))  # fmt: skip
        assert sills["changes"] == {
            "elements": {"added": [], "changed": ["win1"], "removed": []}}  # fmt: skip
        # A tool's own results stay beside the summary.
        portals = payload(await mcp.call_tool("add_entrance_portals", {
            "project_id": "arch", "expected_revision": 3, "door_ids": ["door1"],
            "side": "right", "response": "summary"}))  # fmt: skip
        assert portals["revision"] == 4 and "w_s" in portals["clear_zones"]
        assert set(portals["changes"]["elements"]["added"]) == set(portals["added"])
        assert "project" not in portals
        # Restoring revision 1 changes back what 2-4 changed, from 4.
        restored = payload(await mcp.call_tool("restore_revision", {
            "project_id": "arch", "revision": 1, "expected_revision": 4,
            "response": "summary"}))  # fmt: skip
        assert restored["previous_revision"] == 4
        assert restored["changes"]["elements"]["changed"] == ["win1"]
        assert set(restored["changes"]["elements"]["removed"]) == set(portals["added"])
        assert len(json.dumps(restored)) < 2000


async def test_dry_run_validates_without_saving(tmp_path):
    async with client(tmp_path) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "dry", "name": "Dry"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "dry", "expected_revision": 0, "storeys": [STOREY],
            "elements": [WALL, WINDOW]}))  # fmt: skip
        good = payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "dry", "expected_revision": 1, "elements": [DOOR],
            "dry_run": True}))  # fmt: skip
        assert good["dry_run"] and good["valid"] and good["errors"] == []
        assert good["changes"]["elements"]["added"] == ["door1"] and good["revision"] == 1
        # Removing a host alone: every error listed, no input echoed back, nothing saved.
        bad = payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "dry", "expected_revision": 1, "remove_elements": ["w_s"],
            "dry_run": True}))  # fmt: skip
        assert not bad["valid"] and bad["revision"] == 1
        assert any("win1" in e["msg"] for e in bad["errors"])
        assert "input_value" not in text_of(bad) and "errors.pydantic.dev" not in text_of(bad)
        unknown = payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "dry", "expected_revision": 1, "remove_rooms": ["nope"],
            "dry_run": True}))  # fmt: skip
        assert not unknown["valid"] and "unknown room" in unknown["errors"][0]["msg"]
        stale = await mcp.call_tool("apply_building_changes", {
            "project_id": "dry", "expected_revision": 0, "elements": [DOOR], "dry_run": True})  # fmt: skip
        assert stale.isError
        summary = payload(await mcp.call_tool("inspect_project", {
            "project_id": "dry", "detail": "summary"}))  # fmt: skip
        assert summary["revision"] == 1 and summary["counts"]["by_kind"] == {
            "wall": 1, "window": 1}  # fmt: skip


def text_of(data):
    return json.dumps(data)


async def test_apply_writes_and_removes_sheets_grids_separators_and_rooms(tmp_path):
    async with client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        arguments = set(tools["apply_building_changes"].inputSchema["properties"])
        assert {"sheets", "grids", "room_separators", "remove_grids", "remove_room_separators",
                "remove_rooms", "dry_run", "response"} <= arguments  # fmt: skip
        payload(await mcp.call_tool("create_project", {"project_id": "par", "name": "Parity"}))
        applied = payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "par", "expected_revision": 0, "storeys": [STOREY],
            "drawings": [{"id": "plan", "title": "Plan", "kind": "plan", "axis": "z",
                          "position_mm": 1200}],
            "sheets": [{"id": "s1", "number": "A-101", "name": "Plan",
                        "views": [{"drawing": "plan", "x_mm": 200, "y_mm": 150}]}],
            "grids": [{"id": "g1", "name": "1", "start": [0, -1000], "end": [0, 9000]}],
            "room_separators": [{"id": "rs1", "storey": "f0", "start": [0, 0],
                                 "end": [4000, 0]}],
            "rooms": [{"id": "r1", "name": "Stue", "storey": "f0",
                       "outline": [[0, 0], [4000, 0], [4000, 3000]]}],
            "response": "summary"}))  # fmt: skip
        assert {k: v["added"] for k, v in applied["changes"].items()} == {
            "storeys": ["f0"], "drawings": ["plan"], "sheets": ["s1"], "rooms": ["r1"],
            "grids": ["g1"], "room_separators": ["rs1"]}  # fmt: skip
        removed = payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "par", "expected_revision": 1, "remove_grids": ["g1"],
            "remove_room_separators": ["rs1"], "remove_rooms": ["r1"],
            "response": "summary"}))  # fmt: skip
        assert {k: v["removed"] for k, v in removed["changes"].items()} == {
            "rooms": ["r1"], "grids": ["g1"], "room_separators": ["rs1"]}  # fmt: skip
        summary = payload(await mcp.call_tool("inspect_project", {
            "project_id": "par", "detail": "summary"}))  # fmt: skip
        assert summary["sheets"] == [{"id": "s1", "number": "A-101", "name": "Plan", "views": 1}]
        assert summary["counts"]["grids"] == 0 and summary["counts"]["rooms"] == 0


async def test_inspect_summary_is_small_and_full_is_unchanged(tmp_path, project_data):
    async with client(tmp_path) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "ex", "name": "Example"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "ex", "expected_revision": 0, "storeys": project_data["storeys"],
            "elements": project_data["elements"]}))  # fmt: skip
        full = payload(await mcp.call_tool("inspect_project", {"project_id": "ex"}))
        summary = payload(await mcp.call_tool("inspect_project", {
            "project_id": "ex", "detail": "summary"}))  # fmt: skip
    assert set(full) == {"project", "warnings", "build", "layout"}
    assert summary["revision"] == full["project"]["revision"] == 1
    assert summary["counts"]["elements"] == len(project_data["elements"])
    assert sum(summary["counts"]["by_kind"].values()) == len(project_data["elements"])
    assert [s["id"] for s in summary["storeys"]] == [s["id"] for s in project_data["storeys"]]
    assert summary["build"] is None and summary["warnings"] == full["warnings"]
    assert summary["layout"]["valid"] == full["layout"]["valid"]
    assert len(json.dumps(summary)) < len(json.dumps(full))


async def test_inspect_summary_reports_the_latest_build_and_its_audit(tmp_path):
    """A build and its clash audit as engine.build and audit_build_geometry leave them."""
    async with client(tmp_path) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "built", "name": "Built"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "built", "expected_revision": 0, "storeys": [STOREY],
            "elements": [WALL]}))  # fmt: skip
        build_id = "20261209T120000-0123abcd"
        directory = tmp_path / "built"
        (directory / "builds" / build_id).mkdir(parents=True)
        (directory / "builds" / build_id / "report.json").write_text(json.dumps({
            "build_id": build_id, "project_revision": 1, "exports": ["building.FCStd"],
            "elements": [{"id": "w_s"}]}))  # fmt: skip
        (directory / "latest-build.json").write_text(
            json.dumps({"build_id": build_id, "revision": 1})
        )
        (directory / "audits").mkdir()
        (directory / "audits" / f"{build_id}-1.json").write_text(json.dumps({
            "build_id": build_id, "intersection_scan": {
                "status": "complete", "storey": "all",
                "findings": [{"a": "w_s", "b": "x"}, {"a": "w_s", "b": "y"}]}}))  # fmt: skip
        current = payload(await mcp.call_tool("inspect_project", {
            "project_id": "built", "detail": "summary"}))  # fmt: skip
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "built", "expected_revision": 1, "notes": "changed"}))  # fmt: skip
        stale = payload(await mcp.call_tool("inspect_project", {
            "project_id": "built", "detail": "summary"}))  # fmt: skip
    assert current["build"] == {
        "build_id": build_id, "project_revision": 1, "is_current_revision": True,
        "exports": ["building.FCStd"],
        "audit": {"status": "complete", "storey": "all", "clash_count": 2,
                  "audit_path": f"{build_id}-1.json"},
    }  # fmt: skip
    assert stale["build"]["is_current_revision"] is False and stale["revision"] == 2
