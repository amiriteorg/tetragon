"""TG-08 & TG-10 integration tests: CLI, MCP, Studio presenters and end-to-end packaging."""

from __future__ import annotations

import json
import os
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_archive_intake import make_synthetic_pdf

from tetragon import cli, studio
from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon

SNAP = "2026-12-27T12:00:00+00:00"
BLDG_CPH = "11111111-1111-4111-8111-111111111111"
HN_1 = "aaaa1111-1111-4111-8111-111111111111"
HN_2 = "aaaa2222-2222-4222-8222-222222222222"


def _run_cli(args: list[str], capsys, monkeypatch) -> tuple[int, dict]:
    monkeypatch.setattr(sys, "argv", ["tetragon", *args])
    code = cli.main()
    captured = capsys.readouterr()
    stream = captured.out if code == 0 else captured.err
    return code, json.loads(stream)


def _write_extracts(extract_dir: Path) -> None:
    extract_dir.mkdir(parents=True, exist_ok=True)
    (extract_dir / "bygning.json").write_text(
        json.dumps(
            {
                "effective_utc": SNAP,
                "records": [
                    {
                        "id_lokalId": BLDG_CPH,
                        "kommunekode": "0101",
                        "status": "6",
                        "byg021BygningensAnvendelse": "140",
                        "byg026Opfoerelsesaar": 1904,
                        "byg054AntalEtager": 5,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (extract_dir / "opgang.json").write_text(
        json.dumps(
            {
                "effective_utc": SNAP,
                "records": [
                    {"id_lokalId": "o1", "bygning": BLDG_CPH, "adgangFraHusnummer": HN_1},
                    {"id_lokalId": "o2", "bygning": BLDG_CPH, "adgangFraHusnummer": HN_2},
                ],
            }
        ),
        encoding="utf-8",
    )
    (extract_dir / "husnummer.json").write_text(
        json.dumps(
            {
                "effective_utc": SNAP,
                "records": [
                    {
                        "id_lokalId": HN_1,
                        "kommunekode": "0101",
                        "adgangsadressebetegnelse": "Bredgade 10, 1260 København K",
                        "husnummertekst": "10",
                        "adgangTilBygning": BLDG_CPH,
                        "jordstykke": "1001",
                    },
                    {
                        "id_lokalId": HN_2,
                        "kommunekode": "0101",
                        "adgangsadressebetegnelse": "Bredgade 12, 1260 København K",
                        "husnummertekst": "12",
                        "adgangTilBygning": BLDG_CPH,
                        "jordstykke": "1001",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )


def test_cli_docket_spellings_end_to_end(tmp_path, capsys, monkeypatch):
    ws_dir = tmp_path / "ws"
    src_dir = tmp_path / "src"
    extract_dir = src_dir / "extracts"
    _write_extracts(extract_dir)

    pdf_file = src_dir / "cph_mixed.pdf"
    pdf_file.write_bytes(
        make_synthetic_pdf(
            [
                {"text": "Til ejendommens ejer. Høring og byggetilladelse."},
                {"text": "Etageplan 1. sal Tegn. nr. A-01 Mål 1:100 Eksisterende 1904-05-01"},
                {"text": "Facade mod gård og tværsnit 1:50"},
            ]
        )
    )

    base = ["--workspace", str(ws_dir), "--source-root", str(src_dir)]

    # 1. Create project
    code, created = _run_cli(
        [*base, "create", "cph_block", "--name", "Synthetic CPH Block"], capsys, monkeypatch
    )
    assert code == 0 and created["revision"] == 0

    # 2. Inventory sync, status, csv + xlsx export
    code, synced = _run_cli(
        [
            *base,
            "inventory",
            "sync",
            "--preset",
            "greater-copenhagen-1850-1970",
            "--run-id",
            "run-cph",
            "--municipalities",
            "0101",
            "--extract-dir",
            str(extract_dir),
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0 and synced["complete"] is True and synced["total_unique_buildings"] == 1

    code, st = _run_cli([*base, "inventory", "status", "run-cph"], capsys, monkeypatch)
    assert code == 0 and st["run_id"] == "run-cph"

    code, exp_csv = _run_cli(
        [*base, "inventory", "export", "run-cph", "--format", "csv"], capsys, monkeypatch
    )
    assert code == 0 and Path(exp_csv["files"]["buildings.csv"]).is_file()

    code, exp_xlsx = _run_cli(
        [*base, "inventory", "export", "run-cph", "--format", "xlsx"], capsys, monkeypatch
    )
    assert code == 0 and Path(exp_xlsx["path"]).is_file()

    # 3. Archive plan + open (--no-browser) + manual intake + review + dry-run attach + attach page 2
    code, plan = _run_cli(
        [*base, "archive", "plan", "--building-id", BLDG_CPH], capsys, monkeypatch
    )
    assert code == 0 and plan["provider"] == "filarkiv" and len(plan["entrances"]) == 2
    assert plan["primary_action"] == "Open archive"

    code, opened = _run_cli(
        [*base, "archive", "open", "--building-id", BLDG_CPH, "--no-browser"], capsys, monkeypatch
    )
    assert code == 0 and opened["browser_opened"] is False
    assert opened["landing_url"] == "https://public.filarkiv.dk/101"

    code, staged = _run_cli(
        [
            *base,
            "archive",
            "intake",
            str(pdf_file),
            "--building-id",
            BLDG_CPH,
            "--municipality",
            "0101",
            "--case-id",
            "CPH-1904",
            "--document-date",
            "1904-05-01",
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0 and staged["valid"] is True
    acq_id = staged["acquisition"]["acquisition_id"]

    code, reviewed = _run_cli([*base, "archive", "review", acq_id], capsys, monkeypatch)
    assert code == 0 and reviewed["page_count"] == 3
    assert [p["page_number"] for p in reviewed["drawing_pages"]] == [2, 3]

    # Dry-run attach changes nothing
    code, dry_att = _run_cli(
        [
            *base,
            "archive",
            "attach",
            acq_id,
            "--project",
            "cph_block",
            "--expected-revision",
            "0",
            "--page",
            "2",
            "--dry-run",
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0 and dry_att["dry_run"] is True and dry_att["revision"] == 0

    # Real attach of selected page 2
    code, att = _run_cli(
        [
            *base,
            "archive",
            "attach",
            acq_id,
            "--project",
            "cph_block",
            "--expected-revision",
            "0",
            "--page",
            "2",
        ],
        capsys,
        monkeypatch,
    )
    assert code == 0 and att["revision"] == 1 and att["reference_id"] is not None

    # Coverage matrix lists all 17 municipalities
    code, cov = _run_cli([*base, "archive", "coverage"], capsys, monkeypatch)
    assert code == 0 and len(cov["municipalities"]) == 17


async def test_mcp_inventory_and_archive_tools_bounded_and_safe(tmp_path):
    ws_dir = tmp_path / "ws"
    src_dir = tmp_path / "src"
    extract_dir = src_dir / "extracts"
    _write_extracts(extract_dir)
    pdf_file = src_dir / "mixed.pdf"
    pdf_file.write_bytes(
        make_synthetic_pdf(
            [
                {"text": "Til ejendommens ejer. Journal nr. 10."},
                {"text": "Stueplan 1:100 Tegn. nr. P-1"},
            ]
        )
    )

    svc = Tetragon(Settings(workspace=ws_dir, source_roots=(src_dir,)))
    svc.workspace.save(Project(id="mcp_arch", name="MCP Archive Test"))
    svc.inventory_sync(
        "greater-copenhagen-1850-1970",
        run_id="run-mcp",
        municipalities=["0101"],
        extract_dir=extract_dir,
    )
    staged = svc.archive_intake_manual(
        pdf_file,
        BLDG_CPH,
        "0101",
        external_case_id="CPH-1904",
        document_date="1904-05-01",
    )
    acq_id = staged["acquisition"]["acquisition_id"]
    svc.archive_review(acq_id)

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(ws_dir)},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        tools = {t.name: t for t in (await mcp.list_tools()).tools}

        for name in (
            "inventory_status",
            "inventory_search",
            "archive_candidates",
            "archive_pages",
            "archive_attach",
        ):
            assert name in tools
            assert tools[name].outputSchema is not None
            assert tools[name].annotations.openWorldHint is False

        # Ensure archive_attach accepts no arbitrary URLs/scripts/paths
        attach_props = set(tools["archive_attach"].inputSchema["properties"])
        assert not (attach_props & {"url", "script", "selector", "path", "browser"})

        st = await mcp.call_tool("inventory_status", {"run_id": "run-mcp"})
        assert not st.isError and st.structuredContent["total_unique_buildings"] == 1

        srch = await mcp.call_tool("inventory_search", {"municipality": "0101", "limit": 5})
        assert not srch.isError and srch.structuredContent["total"] == 1
        assert len(srch.structuredContent["buildings"][0]["entrances"]) == 2

        cands = await mcp.call_tool("archive_candidates", {"building_id": BLDG_CPH})
        assert not cands.isError and cands.structuredContent["total"] == 1
        assert "%PDF-" not in cands.content[0].text

        pages = await mcp.call_tool("archive_pages", {"acquisition_id": acq_id})
        assert not pages.isError and pages.structuredContent["total"] == 1
        assert pages.structuredContent["pages"][0]["page_number"] == 2

        # Dry run leaves project untouched
        dry = await mcp.call_tool(
            "archive_attach",
            {
                "candidate_id": acq_id,
                "project_id": "mcp_arch",
                "expected_revision": 0,
                "page_index": 2,
                "dry_run": True,
            },
        )
        assert not dry.isError and dry.structuredContent["dry_run"] is True
        assert svc.workspace.load("mcp_arch").revision == 0

        # Real attach succeeds cleanly
        att = await mcp.call_tool(
            "archive_attach",
            {
                "candidate_id": acq_id,
                "project_id": "mcp_arch",
                "expected_revision": 0,
                "page_index": 2,
            },
        )
        assert not att.isError and att.structuredContent["revision"] == 1

        # Stale revision returns structured revision_conflict
        stale = await mcp.call_tool(
            "archive_attach",
            {
                "candidate_id": acq_id,
                "project_id": "mcp_arch",
                "expected_revision": 0,
                "page_index": 2,
            },
        )
        assert stale.isError and stale.structuredContent["code"] == "revision_conflict"


def test_studio_pure_logic_for_site_and_sources_archive_ui():
    assert studio.inventory_sync_args() == [
        "inventory",
        "sync",
        "--preset",
        "greater-copenhagen-1850-1970",
    ]
    assert studio.inventory_export_args("run-1", "xlsx") == [
        "inventory",
        "export",
        "run-1",
        "--format",
        "xlsx",
    ]
    assert studio.archive_attach_args("acq_1", "demo", 2, page=3, dry_run=True) == [
        "archive",
        "attach",
        "acq_1",
        "--project",
        "demo",
        "--expected-revision",
        "2",
        "--page",
        "3",
        "--dry-run",
    ]
    with pytest.raises(ValueError):
        studio.archive_plan_args("../escape")

    # Primary action transitions cleanly across all 4 states
    assert studio.site_archive_summary(None)["primary_action"] == "Add downloaded PDF"
    assert (
        studio.site_archive_summary(
            {
                "provider": "filarkiv",
                "municipality": "0101",
                "municipality_name": "København",
                "landing_url": "https://public.filarkiv.dk/101",
                "candidates_total": 0,
                "jobs": [],
            }
        )["primary_action"]
        == "Open archive"
    )
    assert (
        studio.site_archive_summary(
            {"provider": "filarkiv", "municipality": "0101", "candidates_total": 2, "jobs": []}
        )["primary_action"]
        == "Review matches"
    )
    assert (
        studio.site_archive_summary(
            {
                "provider": "weblager",
                "municipality": "0185",
                "candidates_total": 1,
                "jobs": [{"state": "login_required"}],
            }
        )["primary_action"]
        == "Resume after login"
    )

    pages = [
        {"page_number": 1, "is_correspondence": True, "categories": [], "review_tray": False},
        {
            "page_number": 2,
            "is_correspondence": False,
            "categories": ["plans"],
            "review_tray": False,
        },
        {
            "page_number": 3,
            "is_correspondence": False,
            "categories": ["sections", "courtyard_elevations"],
            "review_tray": False,
        },
        {"page_number": 4, "is_correspondence": False, "categories": [], "review_tray": True},
    ]
    assert [p["page_number"] for p in studio.filter_archive_pages(pages, "all")] == [2, 3, 4]
    assert [p["page_number"] for p in studio.filter_archive_pages(pages, "plans")] == [2]
    assert [
        p["page_number"] for p in studio.filter_archive_pages(pages, "courtyard_elevations")
    ] == [3]
    assert [p["page_number"] for p in studio.filter_archive_pages(pages, "review_tray")] == [4]

    for state in ("no_results", "locked", "offline", "cancelled", "stale", "incomplete"):
        level, msg = studio.sources_archive_banner(state)
        assert level in ("info", "warn") and msg


def test_package_manifest_keeps_source_hash_and_excludes_private_original_pdf(
    tmp_path, project_data
):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    original_pdf = src_dir / "private_municipal_original.pdf"
    original_pdf.write_bytes(
        make_synthetic_pdf(
            [
                {"text": "Brev til ejer"},
                {"text": "Etageplan 1:100 Eksisterende"},
            ]
        )
    )
    svc = Tetragon(Settings(workspace=tmp_path / "ws", source_roots=(src_dir,)))
    svc.workspace.save(Project.model_validate(project_data))
    staged = svc.archive_intake_manual(
        original_pdf, BLDG_CPH, "0101", external_case_id="CPH-1904", document_date="1904-05-01"
    )
    acq_id = staged["acquisition"]["acquisition_id"]
    svc.archive_review(acq_id)
    att = svc.archive_attach(acq_id, project_data["id"], expected_revision=0, page_index=2)
    svc.archive_calibrate_page(
        att["derivative_id"],
        start=(10.0, 10.0),
        end=(210.0, 10.0),
        distance_mm=5000.0,
        check_start=(10.0, 10.0),
        check_end=(10.0, 110.0),
        check_distance_mm=2500.0,
        expected_revision=1,
    )

    # Stand-in build/audit so package runs without FreeCAD
    def fake_build(project_id, formats, design=None, **_kwargs):
        bdir = svc.workspace.project_dir(project_id) / "builds" / "20261227T120000-abcd1234"
        bdir.mkdir(parents=True, exist_ok=True)
        for name, content in (
            ("building.FCStd", b"PK\x03\x04stub"),
            ("building.ifc", b"ISO-10303-21;\nEND-ISO-10303-21;\n"),
            ("drawing-set.pdf", b"%PDF-1.4\n%%EOF\n"),
        ):
            (bdir / name).write_bytes(content)
        return {
            "build_id": "20261227T120000-abcd1234",
            "exports": [
                str(bdir / "building.FCStd"),
                str(bdir / "building.ifc"),
                str(bdir / "drawing-set.pdf"),
            ],
            "warnings": [],
        }

    with (
        patch.object(svc, "build", side_effect=fake_build),
        patch.object(
            svc,
            "audit_build",
            return_value={"status": "clear", "pairs_checked": 1, "clash_count": 0},
        ),
    ):
        pkg = svc.package(project_data["id"], sheets=False)

    manifest = json.loads((Path(pkg["directory"]) / "manifest.json").read_text(encoding="utf-8"))
    # Source hash survives in manifest, while private original PDF is completely absent from delivery ZIP!
    assert any(s["sha256"] == att["sha256"] for s in manifest["sources"])
    with zipfile.ZipFile(pkg["zip"]) as zf:
        names = zf.namelist()
        assert not any("private_municipal_original" in n for n in names)
        assert not any(n.endswith(".png") for n in names)
        assert not any("/references/" in n for n in names)


def test_catalogue_migration_backup_and_rollback_drill(tmp_path, project_data):
    """TG-10 rollback drill: back up catalogue, disable adapter, pause jobs, export sanitised
    failure report, restore backup, verify reviewed references and originals stay intact."""
    from tetragon.archives import ArchiveBatchQueue, ArchivePolicy, AuthorisationBasis

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    pdf = src_dir / "original_block.pdf"
    pdf.write_bytes(make_synthetic_pdf([{"text": "Etageplan 1:100 Eksisterende"}]))

    svc = Tetragon(Settings(workspace=tmp_path / "ws", source_roots=(src_dir,)))
    svc.workspace.save(Project.model_validate(project_data))

    policy = ArchivePolicy.default()
    route = policy.route_for("0101")
    policy.routes["0101"] = type(route)(
        **{
            **route.__dict__,
            "permitted_mode": "batch",
            "allow_search": True,
            "allow_download": True,
            "authorisation": AuthorisationBasis(
                municipality="0101",
                scope="Rollback drill",
                permitted_actions=("search", "batch_download"),
                evidence_ref="drill-ref",
                review_or_expiry_date="2027-01-01",
            ),
        }
    )
    policy.save(svc.workspace.root)

    staged = svc.archive_intake_manual(pdf, BLDG_CPH, "0101", external_case_id="CPH-DRILL")
    acq_id = staged["acquisition"]["acquisition_id"]
    svc.archive_review(acq_id, render_previews=False)
    att = svc.archive_attach(acq_id, project_data["id"], expected_revision=0, page_index=1)

    cat = svc._archive_catalogue()
    backup_path = cat.backup(tmp_path / "backups" / "catalogue-before.sqlite3")
    assert cat.schema_version() == 1

    queue = ArchiveBatchQueue(cat, svc._archive_policy())
    job = queue.enqueue(
        provider="filarkiv",
        municipality="0101",
        building_id=BLDG_CPH,
        case_id="CPH-DRILL-2",
        document_id="doc-2",
    )
    assert job["state"] == "queued"

    # Rollback steps: disable adapter, pause jobs, export sanitised failure report, restore DB
    live_policy = svc._archive_policy()
    live_policy.set_provider_disabled("filarkiv", True)
    live_policy.save(svc.workspace.root)
    paused_count = queue.pause_all(provider="filarkiv", reason="Rollback drill pause")
    assert paused_count == 1
    report = ArchiveBatchQueue(cat, svc._archive_policy()).sanitised_failure_report()
    assert "filarkiv" in report["disabled_providers"]
    assert report["counts_by_state"]["paused"] == 1

    cat.restore(backup_path)
    # Restored catalogue has pre-job state; project references and staged original PDF untouched
    assert ArchiveBatchQueue(cat, svc._archive_policy()).list_jobs() == []
    reopened = svc.workspace.load(project_data["id"])
    assert any(r.id == att["reference_id"] for r in reopened.references)
    assert (cat.directory / staged["acquisition"]["staged_relpath"]).is_file()


@pytest.mark.freecad
def test_native_freecad_site_sources_calibrate_reopen_trace_package(tmp_path, project_data):
    """TG-10 native macOS FreeCAD 26.3 walkthrough: Site -> Sources -> preview -> calibrated
    reference -> close -> reopen -> trace -> native build & package -> verify source hash
    survives and private original PDF is absent from delivery ZIP."""
    settings = Settings(workspace=tmp_path / "ws")
    fc_python = settings.find_freecad()
    if fc_python is None:
        pytest.skip("TETRAGON_FREECAD_PYTHON / FreeCAD 26.3 runtime not available")

    from tetragon.coordinates import trace_points

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    original_pdf = src_dir / "cph_two_entrance_private.pdf"
    original_pdf.write_bytes(
        make_synthetic_pdf(
            [
                {"text": "Brev til ejendommens ejer. Høring."},
                {"text": "Etageplan 1. sal Tegn. nr. A-01 Eksisterende 1:100 1904-05-01"},
            ]
        )
    )
    svc = Tetragon(
        Settings(
            workspace=tmp_path / "ws",
            source_roots=(src_dir,),
            freecad_python=fc_python,
        )
    )
    svc.workspace.save(Project.model_validate(project_data))

    # Stage -> review with real preview -> select & attach page 2 -> calibrate 5,000 mm
    staged = svc.archive_intake_manual(
        original_pdf, BLDG_CPH, "0101", external_case_id="CPH-1904", document_date="1904-05-01"
    )
    acq_id = staged["acquisition"]["acquisition_id"]
    review = svc.archive_review(acq_id, render_previews=True)
    assert review["page_count"] == 2
    att = svc.archive_attach(acq_id, project_data["id"], expected_revision=0, page_index=2)
    cal = svc.archive_calibrate_page(
        att["derivative_id"],
        start=(50.0, 50.0),
        end=(300.0, 50.0),
        distance_mm=5000.0,
        check_start=(50.0, 50.0),
        check_end=(50.0, 200.0),
        check_distance_mm=3000.0,
        expected_revision=1,
    )
    assert cal["calibration_status"] == "verified" and cal["auto_tracing_enabled"] is True

    # Close and reopen fresh Tetragon service -> trace & run real native FreeCAD package!
    reopened_svc = Tetragon(
        Settings(workspace=tmp_path / "ws", source_roots=(src_dir,), freecad_python=fc_python)
    )
    reopened_proj = reopened_svc.workspace.load(project_data["id"])
    ref = next(r for r in reopened_proj.references if r.id == att["reference_id"])
    assert ref.calibration is not None
    traced = trace_points(ref.calibration, [(300.0, 50.0)], origin=(50.0, 50.0))
    assert abs(traced[0][0] - 5000.0) < 1e-6

    pkg = reopened_svc.package(project_data["id"], sheets=False)
    manifest = json.loads((Path(pkg["directory"]) / "manifest.json").read_text(encoding="utf-8"))
    assert any(s["sha256"] == ref.sha256 for s in manifest["sources"])
    with zipfile.ZipFile(pkg["zip"]) as zf:
        names = zf.namelist()
        assert any(n.endswith("building.FCStd") for n in names)
        assert any(n.endswith("building.ifc") for n in names)
        assert not any("cph_two_entrance_private" in n for n in names)
        assert not any("/references/" in n for n in names)
