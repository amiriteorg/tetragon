"""Tests for TG-03 and TG-04: local archive catalogue, policy routing and manual PDF intake."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

import tetragon.archives._pdf_worker as _pdf_worker
from tetragon.archives import (
    ArchiveCatalogue,
    ArchivePolicy,
    AuthorisationBasis,
    IntakeError,
    attach_acquisition,
    evaluate_property_match,
    run_pdf_worker,
    sanitize_landing_url,
    stage_manual_pdf,
)
from tetragon.models import Project
from tetragon.source_review import inspect_sources
from tetragon.storage import ConflictError, Workspace


def make_synthetic_pdf(
    pages: list[dict],
    *,
    encrypt: bool = False,
    extra_catalog_tokens: bytes = b"",
) -> bytes:
    """Build a valid minimal multi-page PDF with embedded text and optional rotation/markers."""
    objects: list[bytes] = []
    # Object 1: Catalog, Object 2: Pages
    page_obj_nums: list[int] = []
    next_num = 3
    page_specs: list[tuple[int, int, dict]] = []
    for spec in pages:
        p_num = next_num
        c_num = next_num + 1
        next_num += 2
        page_obj_nums.append(p_num)
        page_specs.append((p_num, c_num, spec))

    kids = " ".join(f"{n} 0 R" for n in page_obj_nums).encode("ascii")
    objects.append(
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R " + extra_catalog_tokens + b">>\nendobj\n"
    )
    objects.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{kids.decode('ascii')}] /Count {len(pages)} >>\nendobj\n".encode(
            "ascii"
        )
    )
    for p_num, c_num, spec in page_specs:
        w = spec.get("width_pt", 595)
        h = spec.get("height_pt", 842)
        rot = spec.get("rotate", 0)
        rot_str = f" /Rotate {rot}" if rot else ""
        text = spec.get("text", "")
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 50 750 Td ({escaped}) Tj ET\n".encode("latin-1", errors="replace")
        objects.append(
            (
                f"{p_num} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}]{rot_str} "
                f"/Contents {c_num} 0 R >>\nendobj\n"
            ).encode("ascii")
        )
        objects.append(
            f"{c_num} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream\nendobj\n"
        )

    if encrypt:
        enc_num = next_num
        objects.append(
            f"{enc_num} 0 obj\n<< /Filter /Standard /V 1 /R 2 /P -4 >>\nendobj\n".encode("ascii")
        )
        trailer_extra = f" /Encrypt {enc_num} 0 R"
    else:
        trailer_extra = ""

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R{trailer_extra} >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def _setup(tmp_path):
    source_root = tmp_path / "downloads"
    source_root.mkdir()
    ws = Workspace(tmp_path / "ws", (source_root,))
    proj = Project(id="cph_demo", name="Synthetic Block")
    ws.save(proj)
    cat = ArchiveCatalogue(ws.root)
    policy = ArchivePolicy.default()
    return ws, cat, policy, source_root


def test_policy_routing_unknown_fallback_and_url_sanitisation(tmp_path):
    policy = ArchivePolicy.default()
    assert policy.route_for("0101").provider == "filarkiv"
    assert policy.route_for("0101").landing_url == "https://public.filarkiv.dk/101"
    assert policy.route_for("0147").provider == "filarkiv"
    assert policy.route_for("0185").provider == "weblager"
    assert policy.route_for("0185").landing_url == "https://weblager.dk/municipality/185/45"
    assert policy.route_for("0155").provider == "weblager"
    # Other municipalities and unknown routes always offer manual intake
    assert policy.route_for("0151").provider == "manual"
    assert policy.check_action("0151", "manual_intake")["allowed"] is True
    assert policy.check_action("9999", "manual_intake")["allowed"] is True
    assert policy.check_action("9999", "download")["allowed"] is False

    # Signed URLs, credentials, query strings and non-https rejected
    for bad_url in (
        "http://public.filarkiv.dk/101",
        "https://public.filarkiv.dk/101?token=secret",
        "https://user:pass@public.filarkiv.dk/101",
        "https://public.filarkiv.dk/101#frag",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            sanitize_landing_url(bad_url)

    # Policy persists outside project directories and enforces expiry + provider kill switch
    route = policy.route_for("0101")
    policy.routes["0101"] = type(route)(
        **{
            **route.__dict__,
            "permitted_mode": "batch",
            "allow_search": True,
            "allow_download": True,
            "authorisation": AuthorisationBasis(
                municipality="0101",
                scope="Pilot property batch",
                permitted_actions=("search", "batch_download"),
                evidence_ref="pilot-record-001",
                review_or_expiry_date="2026-12-31",
            ),
        }
    )
    saved = policy.save(tmp_path)
    reloaded = ArchivePolicy.load(tmp_path, saved)
    assert (
        reloaded.check_action("0101", "batch_download", now_utc=datetime(2026, 12, 27, tzinfo=UTC))[
            "allowed"
        ]
        is True
    )
    expired = reloaded.check_action(
        "0101", "batch_download", now_utc=datetime(2027, 1, 2, tzinfo=UTC)
    )
    assert expired["allowed"] is False and expired["code"] == "permission_expired"

    reloaded.set_provider_disabled("filarkiv", True)
    disabled = reloaded.check_action(
        "0101", "batch_download", now_utc=datetime(2026, 12, 27, tzinfo=UTC)
    )
    assert disabled["allowed"] is False and disabled["code"] == "provider_disabled"
    # Manual intake remains available even when automated provider is disabled
    assert reloaded.check_action("0101", "manual_intake")["allowed"] is True


def test_property_match_rejects_street_only_and_warns_on_multiblock_parcel():
    entrances = [
        {
            "husnummer_id": "hn-1",
            "street_name": "Bredgade",
            "address_text": "Bredgade 10, 1260 København K",
        },
        {
            "husnummer_id": "hn-2",
            "street_name": "Bredgade",
            "address_text": "Bredgade 12, 1260 København K",
        },
    ]
    weak = evaluate_property_match(
        building_id="b1",
        building_entrances=entrances,
        candidate_address="Bredgade 99, 1260 København K",
    )
    assert weak["sufficient"] is False and "street_name_similarity_only" in weak["match_reason"]

    strong = evaluate_property_match(
        building_id="b1",
        building_parcel_id="parcel-1",
        building_entrances=entrances,
        candidate_parcel_id="parcel-1",
        candidate_husnummer_id="hn-2",
    )
    assert strong["sufficient"] is True and strong["confidence"] == "strong"

    ambig = evaluate_property_match(
        building_id="b1",
        building_parcel_id="parcel-1",
        building_entrances=entrances,
        candidate_parcel_id="parcel-1",
        multi_block_parcel=True,
    )
    assert ambig["sufficient"] is False and ambig["confidence"] == "parcel_ambiguous"


def test_manual_route_offline_duplicate_across_two_cases_and_changed_bytes(tmp_path):
    ws, cat, policy, downloads = _setup(tmp_path)
    pdf_a = downloads / "original_plan.pdf"
    pdf_a.write_bytes(make_synthetic_pdf([{"text": "Etageplan 1:100"}]))

    # Stage same bytes under TWO distinct municipal cases
    res1 = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=pdf_a,
        building_id="bldg-1",
        municipality="0101",
        external_case_id="CASE-1904",
        case_title="Opførelse 1904",
        document_title="Etageplan",
        document_date="1904-05-01",
        landing_url="https://public.filarkiv.dk/101",
    )
    res2 = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=pdf_a,
        building_id="bldg-1",
        municipality="0101",
        external_case_id="CASE-1958",
        case_title="Ombygning 1958",
        document_title="Genoptryk etageplan",
        document_date="1958-02-10",
        landing_url="https://public.filarkiv.dk/101",
    )
    acq1 = res1["acquisition"]
    acq2 = res2["acquisition"]
    assert acq1["acquisition_id"] != acq2["acquisition_id"]
    assert acq1["sha256"] == acq2["sha256"]
    assert acq1["case_id"] != acq2["case_id"]

    # Unreviewed mixed PDF refused as kind="plan" until reviewed
    with pytest.raises(IntakeError) as exc_info:
        attach_acquisition(
            workspace=ws,
            catalogue=cat,
            acquisition_id=acq1["acquisition_id"],
            project_id="cph_demo",
            expected_revision=0,
        )
    assert exc_info.value.code == "review_required"

    cat.update_acquisition(acq1["acquisition_id"], review_status="reviewed")
    cat.update_acquisition(acq2["acquisition_id"], review_status="reviewed")

    att1 = attach_acquisition(
        workspace=ws,
        catalogue=cat,
        acquisition_id=acq1["acquisition_id"],
        project_id="cph_demo",
        expected_revision=0,
    )
    att2 = attach_acquisition(
        workspace=ws,
        catalogue=cat,
        acquisition_id=acq2["acquisition_id"],
        project_id="cph_demo",
        expected_revision=1,
    )
    # One content-addressed file in the project, BOTH case acquisitions preserved in lineage
    proj = ws.load("cph_demo")
    assert len(proj.references) == 1
    assert att1["reference_id"] == att2["reference_id"]
    assert att2["duplicate"] is True

    evidence = inspect_sources(ws, proj)
    lineage = evidence["references"][0]["archive_lineage"]
    assert len(lineage["acquisitions"]) == 2
    assert {a["external_case_id"] for a in lineage["acquisitions"]} == {"CASE-1904", "CASE-1958"}

    # Same filename with CHANGED bytes produces a second distinct reference
    pdf_a.write_bytes(make_synthetic_pdf([{"text": "Etageplan 1:100 rev B"}]))
    res3 = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=pdf_a,
        building_id="bldg-1",
        municipality="0101",
        external_case_id="CASE-1962",
    )
    assert res3["acquisition"]["sha256"] != acq1["sha256"]
    cat.update_acquisition(res3["acquisition"]["acquisition_id"], review_status="reviewed")
    att3 = attach_acquisition(
        workspace=ws,
        catalogue=cat,
        acquisition_id=res3["acquisition"]["acquisition_id"],
        project_id="cph_demo",
        expected_revision=proj.revision,
    )
    assert att3["duplicate"] is False
    assert len(ws.load("cph_demo").references) == 2


def test_security_rejections_html_encrypted_active_content_escape_and_cleanup(
    tmp_path, monkeypatch
):
    ws, cat, policy, downloads = _setup(tmp_path)
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "SUPER_SECRET_SHOULD_NOT_LEAK")

    # Path escape & symlink escape
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(make_synthetic_pdf([{"text": "Secret"}]))
    with pytest.raises(IntakeError) as e_out:
        stage_manual_pdf(
            workspace=ws,
            catalogue=cat,
            policy=policy,
            source_path=outside,
            building_id="b1",
            municipality="0101",
        )
    assert e_out.value.code == "path_escape"

    link = downloads / "escape.pdf"
    link.symlink_to(outside)
    with pytest.raises(IntakeError) as e_sym:
        stage_manual_pdf(
            workspace=ws,
            catalogue=cat,
            policy=policy,
            source_path=link,
            building_id="b1",
            municipality="0101",
        )
    assert e_sym.value.code == "path_escape"

    # HTML login page disguised as .pdf rejected cleanly with no leftover temp files
    html_pdf = downloads / "login.pdf"
    html_pdf.write_text("<!DOCTYPE html><html><body>MitID Login</body></html>", encoding="utf-8")
    with pytest.raises(IntakeError) as e_html:
        stage_manual_pdf(
            workspace=ws,
            catalogue=cat,
            policy=policy,
            source_path=html_pdf,
            building_id="b1",
            municipality="0101",
        )
    assert e_html.value.code == "html_response"
    assert list(cat.staging_dir.glob(".stage-*")) == []

    # Broken/truncated PDF rejected
    broken = downloads / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4\nnot complete")
    with pytest.raises(IntakeError) as e_brk:
        stage_manual_pdf(
            workspace=ws,
            catalogue=cat,
            policy=policy,
            source_path=broken,
            building_id="b1",
            municipality="0101",
        )
    assert e_brk.value.code == "broken_pdf"
    assert list(cat.staging_dir.glob(".stage-*")) == []

    # Oversized file rejected before staging and leaves zero partial files
    big = downloads / "big.pdf"
    big.write_bytes(make_synthetic_pdf([{"text": "Big"}]))
    with pytest.raises(IntakeError) as e_big:
        stage_manual_pdf(
            workspace=ws,
            catalogue=cat,
            policy=policy,
            source_path=big,
            building_id="b1",
            municipality="0101",
            max_bytes=10,
        )
    assert e_big.value.code == "file_too_large"
    assert list(cat.staging_dir.glob(".stage-*")) == []

    # Encrypted PDF routed to encrypted_review and blocked from automatic attachment
    enc = downloads / "locked.pdf"
    enc.write_bytes(make_synthetic_pdf([{"text": "Encrypted"}], encrypt=True))
    res_enc = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=enc,
        building_id="b1",
        municipality="0101",
    )
    assert res_enc["acquisition"]["encrypted"] is True
    assert res_enc["acquisition"]["review_status"] == "encrypted_review"
    with pytest.raises(IntakeError) as e_enc:
        attach_acquisition(
            workspace=ws,
            catalogue=cat,
            acquisition_id=res_enc["acquisition"]["acquisition_id"],
            project_id="cph_demo",
            expected_revision=0,
            require_reviewed=False,
        )
    assert e_enc.value.code == "encrypted_review_required"

    # Active PDF content (/JavaScript /OpenAction /URI) flagged and ignored safely
    active = downloads / "scripted.pdf"
    active.write_bytes(
        make_synthetic_pdf(
            [{"text": "Stueplan"}],
            extra_catalog_tokens=b"/OpenAction << /S /JavaScript /JS (app.alert(1)) >> /URI (https://evil.example) ",
        )
    )
    res_act = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=active,
        building_id="b1",
        municipality="0101",
    )
    assert "embedded_javascript_ignored" in res_act["acquisition"]["security_warnings"]
    assert "open_action_ignored" in res_act["acquisition"]["security_warnings"]

    # Confirm worker env strips secrets
    seen_env = {}
    orig_run = __import__("subprocess").run

    def spy_run(cmd, *, env=None, **kwargs):
        seen_env.update(env or {})
        return orig_run(cmd, env=env, **kwargs)

    with patch("tetragon.archives.intake.subprocess.run", side_effect=spy_run):
        run_pdf_worker(active)
    assert "TETRAGON_DATAFORDELER_API_KEY" not in seen_env


def test_dry_run_stale_revision_crash_recovery_and_catalogue_backup(tmp_path):
    ws, cat, policy, downloads = _setup(tmp_path)
    pdf = downloads / "plan.pdf"
    pdf.write_bytes(make_synthetic_pdf([{"text": "Normalplan 1:100"}]))

    # Dry run stage leaves zero staged files and zero catalogue rows
    dry_stage = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=pdf,
        building_id="b1",
        municipality="0101",
        dry_run=True,
    )
    assert dry_stage["dry_run"] is True and dry_stage["valid"] is True
    assert list(cat.staging_dir.iterdir()) == []
    assert cat.list_candidates()["total"] == 0

    staged = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=pdf,
        building_id="b1",
        municipality="0101",
    )
    acq_id = staged["acquisition"]["acquisition_id"]
    cat.update_acquisition(acq_id, review_status="reviewed")

    # Dry run attach leaves project revision, references and catalogue untouched
    dry_att = attach_acquisition(
        workspace=ws,
        catalogue=cat,
        acquisition_id=acq_id,
        project_id="cph_demo",
        expected_revision=0,
        dry_run=True,
    )
    assert dry_att["dry_run"] is True and dry_att["valid"] is True
    assert ws.load("cph_demo").revision == 0
    assert cat.get_acquisition(acq_id)["review_status"] == "reviewed"

    # Stale revision raises ConflictError
    with pytest.raises(ConflictError):
        attach_acquisition(
            workspace=ws,
            catalogue=cat,
            acquisition_id=acq_id,
            project_id="cph_demo",
            expected_revision=99,
        )

    # Crash recovery: simulate reference already imported into project before catalogue updated
    staged_file = cat.directory / staged["acquisition"]["staged_relpath"]
    ws.import_reference("cph_demo", staged_file, "plan", expected_revision=0)
    assert ws.load("cph_demo").revision == 1
    assert cat.get_acquisition(acq_id)["project_id"] is None

    reconciled = attach_acquisition(
        workspace=ws,
        catalogue=cat,
        acquisition_id=acq_id,
        project_id="cph_demo",
        expected_revision=1,
    )
    assert reconciled["reconciled_existing"] is True
    assert ws.load("cph_demo").revision == 1
    assert cat.get_acquisition(acq_id)["reference_id"] == reconciled["reference_id"]

    # Verify catalogue backup and restore roundtrip
    bak = cat.backup(tmp_path / "backups" / "catalogue.sqlite3")
    assert bak.is_file() and hashlib.sha256(bak.read_bytes()).hexdigest()
    cat.restore(bak)
    assert cat.get_acquisition(acq_id)["review_status"] == "attached"
    assert os.path.exists(cat.db_path)


def test_pdf_worker_direct_interface_and_network_isolation(tmp_path):
    pdf = tmp_path / "sheet.pdf"
    pdf.write_bytes(make_synthetic_pdf([{"text": "Facade mod gade 1:100"}]))
    inspected = _pdf_worker.inspect_pdf_file(pdf)
    assert inspected["valid"] is True
    assert inspected["page_count"] == 1
    assert "Facade mod gade" in inspected["pages"][0]["text"]

    html = tmp_path / "login.pdf"
    html.write_bytes(b"<!DOCTYPE html><html><body>MitID</body></html>")
    rejected = _pdf_worker.inspect_pdf_file(html)
    assert rejected["valid"] is False
    assert rejected["error_code"] == "html_response"

    with pytest.raises(PermissionError, match="Network access is disabled"):
        _pdf_worker._blocked_socket()
