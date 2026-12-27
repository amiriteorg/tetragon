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
         "render_project", "create_proposal_package", "list_views", "get_keynote_table",
         "list_model_groups", "list_detail_groups", "list_detail_families",
         "get_element_relations", "diff_revisions", "list_render_looks",
         "get_building_schedule", "get_opening_schedule", "lint_project", "list_jobs",
         "inspect_source_evidence", "check_building_layout", "list_families",
         "get_family_schema", "check_family_instance", "generate_sweep_profile",
         "find_repeated_elements", "get_family_usage", "inspect_room_boundaries"}  # fmt: skip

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
        browsed = same_as_text(await call("list_views", {"project_id": "p"}))
        keys = same_as_text(await call("get_keynote_table", {"project_id": "p"}))
        groups = same_as_text(await call("list_model_groups", {"project_id": "p"}))
        details = same_as_text(await call("list_detail_groups", {"project_id": "p"}))
        families = same_as_text(await call("list_detail_families", {"project_id": "p"}))
        hosts = same_as_text(await call("get_element_relations",
                                        {"project_id": "p", "element_id": "w"}))  # fmt: skip
        diff = same_as_text(await call("diff_revisions",
                                       {"project_id": "p", "from_revision": 0,
                                        "to_revision": 1}))  # fmt: skip
        looks = same_as_text(await call("list_render_looks", {}))
        building = same_as_text(await call("get_building_schedule", {"project_id": "p"}))
        openings = same_as_text(await call("get_opening_schedule", {"project_id": "p"}))
        lint = same_as_text(await call("lint_project", {"project_id": "p"}))
        jobs = same_as_text(await call("list_jobs", {}))
        sources = same_as_text(await call("inspect_source_evidence", {"project_id": "p"}))
        layout = same_as_text(await call("check_building_layout", {"project_id": "p"}))
        library = same_as_text(await call("list_families", {}))
        kinds = same_as_text(await call("get_family_schema", {"kind": "window"}))
        checked = same_as_text(await call("check_family_instance", {"element": ELEMENTS[1]}))
        profile = same_as_text(await call("generate_sweep_profile", {"name": "stringcourse"}))
        repeated = same_as_text(await call("find_repeated_elements", {"project_id": "p"}))
        usage = same_as_text(await call("get_family_usage", {"project_id": "p"}))
        rooms = same_as_text(await call("inspect_room_boundaries", {"project_id": "p"}))
        failed = await call("get_elements", {"project_id": "nope"})
    for name in TYPED:
        schema = tools[name].outputSchema
        assert schema and schema["type"] == "object", name
    assert set(tools["build_project"].outputSchema["required"]) == {
        "build_id", "project_revision", "exports", "warnings", "directory",
        "is_current_revision"}  # fmt: skip
    # Untyped tools keep returning text only.
    assert tools["instantiate_family"].outputSchema is None
    assert "providers" in status and "workspace" in status
    assert full["project"]["id"] == "p" and summary["counts"]
    assert [e["id"] for e in page["elements"]] == ["win"] and page["missing"] == ["x"]
    assert listed["revision"] == 1 and schedule["row_count"] == 1 and "csv" in csv
    assert revisions["total"] == 2
    assert built["exports"][0].endswith("building.FCStd") and built["is_current_revision"]
    assert browsed["revision"] == 1 and keys["keynotes"] == [] and groups["groups"] == []
    assert details["groups"] == [] and families["library"]
    assert hosts["kind"] == "wall" and hosts["hosted"] == ["win"]
    assert set(diff["changes"]["elements"]["added"]) == {"w", "win"}
    assert {look["id"] for look in looks["looks"]} >= {"summer-day", "blue-hour"}
    assert [o["id"] for o in openings["openings"]] == ["win"] and building["storeys"]
    assert lint["project_id"] == "p" and isinstance(lint["ok"], bool)
    assert jobs["total"] == len(jobs["jobs"]) and sources["project_id"] == "p"
    assert isinstance(layout["valid"], bool) and library["builtins"]
    assert kinds["kind"] == "window" and kinds["fields"]
    assert checked["valid"] and profile["name"] == "stringcourse" and profile["profile"]
    assert repeated["group_count"] == len(repeated["groups"]) and "families" in usage
    assert rooms["project_revision"] == 1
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


DAR_PAGE = {"data": {"DAR_Husnummer": {
    "nodes": [{"id_lokalId": "0a3f50a0-0000-0000-0000-000000000001",
               "adgangsadressebetegnelse": "Rådhuspladsen 1, 1550 København V"}],
    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}  # fmt: skip
STAC = {"type": "FeatureCollection", "features": [{"id": "2023_83_29_2_0009_00001234"}],
        "links": [{"rel": "next", "href": "https://example.invalid/next"}]}  # fmt: skip


async def test_the_registry_and_skraafoto_searches_pass_their_schemas(server, monkeypatch):
    """search_addresses, fetch_building_record and search_skraafoto through the providers' own
    code, their HTTP requests answered with Datafordeler's GraphQL and Skråfoto's STAC shapes:
    a page of records with its cursor and provenance, through the SDK's output validation."""
    bbr = {"data": {"BBR_Bygning": {"nodes": [{"id_lokalId": "b", "byg054AntalEtager": 5}],
                                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}  # fmt: skip
    answers = {"DAR": DAR_PAGE, "BBR": bbr}

    def request(provider, url, **_):
        if provider == "datafordeler":
            return answers[url.rstrip("/").split("/")[-2]]
        return STAC

    monkeypatch.setattr(server.tetragon.data, "_request", request)
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        found = same_as_text(await client.call_tool("search_addresses",
                                                    {"prefix": "Rådhuspladsen"}))  # fmt: skip
        record = same_as_text(await client.call_tool(
            "fetch_building_record", {"bbr_id": "0a3f50a0-0000-0000-0000-000000000002"}))  # fmt: skip
        images = same_as_text(await client.call_tool(
            "search_skraafoto", {"bbox": [723000, 6175000, 724000, 6176000]}))  # fmt: skip
    assert found["results"][0]["adgangsadressebetegnelse"].startswith("Rådhuspladsen 1")
    assert found["has_more"] is False and found["provenance"]["registry"] == "DAR"
    assert record["results"][0]["byg054AntalEtager"] == 5
    assert images["items"][0]["id"] and images["has_more"] is True


async def test_the_lookup_tools_pass_their_schemas(server, tmp_path):
    """find_elements_at, convert_coordinates, get_family, get_job and graphical_schedule,
    through the SDK's own output validation."""
    from tetragon.models import Project

    server.tetragon.workspace.save(Project.model_validate({
        "id": "p", "name": "P", "storeys": STOREYS, "elements": ELEMENTS,
        "site": {"origin_easting_m": 723500.0, "origin_northing_m": 6175500.0,
                 "origin_elevation_m": 10.0}}))  # fmt: skip
    job = {"job_id": "20261213T000000-abcdef12", "kind": "build", "project_id": "p",
           "arguments": {}, "status": "done", "stage": "Publishing", "stages": ["Publishing"],
           "created_at": "2026-12-13T00:00:00Z", "started_at": None, "finished_at": None,
           "elapsed_s": 1.0, "cancel_requested": False, "result": {"build_id": "b"},
           "error": None}  # fmt: skip
    (tmp_path / ".jobs").mkdir()
    (tmp_path / ".jobs" / f"{job['job_id']}.json").write_text(json.dumps(job))
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        call = client.call_tool
        found = same_as_text(await call("find_elements_at",
                                        {"project_id": "p", "point_mm": [1500, 0]}))  # fmt: skip
        mapped = same_as_text(await call("convert_coordinates", {
            "project_id": "p", "points": [[1000, 2000]], "from_frame": "local",
            "to_frame": "map"}))  # fmt: skip
        family = same_as_text(await call("get_family", {"family_id": "half-round-gutter"}))
        record = same_as_text(await call("get_job", {"job_id": job["job_id"]}))
        schedule = same_as_text(await call("graphical_schedule",
                                           {"project_id": "p", "kind": "window"}))  # fmt: skip
    for name in ("find_elements_at", "convert_coordinates", "get_family", "get_job",
                 "graphical_schedule"):  # fmt: skip
        assert tools[name].outputSchema["type"] == "object", name
    # The point is on the wall and in its window: both at distance 0.
    assert {e["id"] for e in found["elements"]} == {"w", "win"} and found["count"] == 2
    assert mapped["points"][0][0] == pytest.approx(723501.0) and mapped["to_frame"] == "map"
    assert family["id"] == "half-round-gutter" and family["kind"] == "gutter"
    assert record["status"] == "done" and record["result"] == {"build_id": "b"}
    assert schedule["kind"] == "window" and schedule["types"] == 1 and schedule["sheets"]


async def test_the_reference_and_stair_proposal_tools_pass_their_schemas(server, project):
    """measure_reference_distance and trace_plan_points on a calibrated plan (100 px to
    10 m), and propose_closed_stair_flight, through the SDK's own output validation."""
    from tetragon.models import Calibration

    ref = server.tetragon.workspace.attach_bytes(project, b"test plan", "plan.png", "plan")
    ref.calibration = Calibration(start=[0, 0], end=[100, 0], distance_mm=10000, page=7,
                                  unit="pixel")  # fmt: skip
    server.tetragon.workspace.save(project)
    evidence = {"status": "estimated", "source_ids": [ref.id]}
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        call = client.call_tool
        measured = same_as_text(await call("measure_reference_distance", {
            "project_id": "test", "reference_id": ref.id,
            "measurement": {"start": [10, 10], "end": [22, 10], "page": 7, "unit": "pixel",
                            "scale_uncertainty_mm": 10}}))  # fmt: skip
        traced = same_as_text(await call("trace_plan_points", {
            "project_id": "test", "reference_id": ref.id, "points": [[10, 10]],
            "origin": [0, 0]}))  # fmt: skip
        flight = same_as_text(await call("propose_closed_stair_flight", {
            "prefix": "st", "storey": "ground", "origin_mm": [0, 0, 0],
            "evidence": evidence}))  # fmt: skip
    assert measured["distance_mm"] == 1200 and measured["geometry_changed"] is False
    assert traced["points_mm"] == [[1000.0, -1000.0]] and traced["evidence"]["source_ids"] == [
        ref.id
    ]
    assert flight["elements"] and flight["status"].startswith("proposal")


async def test_inventory_and_archive_tools_pass_their_schemas(server, tmp_path):
    """inventory_status, inventory_search, archive_candidates, archive_pages and archive_attach
    advertise outputSchema and return structuredContent identical to their text."""
    from test_archive_intake import make_synthetic_pdf

    src = tmp_path / "src"
    src.mkdir()
    pdf = src / "plan.pdf"
    pdf.write_bytes(make_synthetic_pdf([{"text": "Etageplan 1:100"}]))
    server.tetragon.workspace.source_roots = server.tetragon.workspace.source_roots + (
        src.resolve(),
    )
    server.tetragon.create("p_arc", "Archive Schema")
    staged = server.tetragon.archive_intake_manual(pdf, "bldg-schema", "0101")
    acq_id = staged["acquisition"]["acquisition_id"]
    server.tetragon.archive_review(acq_id, render_previews=False)

    async with create_connected_server_and_client_session(server._mcp_server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        for name in (
            "inventory_status",
            "inventory_search",
            "archive_candidates",
            "archive_pages",
            "archive_attach",
        ):
            assert tools[name].outputSchema["type"] == "object", name
        st = same_as_text(await client.call_tool("inventory_status", {}))
        srch = same_as_text(await client.call_tool("inventory_search", {}))
        cands = same_as_text(await client.call_tool("archive_candidates", {}))
        pages = same_as_text(await client.call_tool("archive_pages", {"acquisition_id": acq_id}))
        att = same_as_text(
            await client.call_tool(
                "archive_attach",
                {
                    "candidate_id": acq_id,
                    "project_id": "p_arc",
                    "expected_revision": 0,
                    "dry_run": True,
                },
            )
        )
    assert st["state"] == "empty" and srch["total"] == 0
    assert cands["total"] == 1 and pages["total"] == 1
    assert att["dry_run"] is True and att["valid"] is True
