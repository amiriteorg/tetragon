"""Tests for TG-05: page classification, bounded derivatives, two-span calibration and BIM handoff."""

from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest
from test_archive_intake import make_synthetic_pdf

from tetragon.archives import (
    ArchiveCatalogue,
    ArchivePolicy,
    IntakeError,
    calibrate_page_derivative,
    classify_page_text,
    create_page_derivative,
    derivative_to_parent_page_point,
    get_derivative,
    list_reviewed_pages,
    review_acquisition_pages,
    stage_manual_pdf,
    verify_derivative,
)
from tetragon.coordinates import trace_points
from tetragon.models import Project
from tetragon.source_measurements import measure_reference
from tetragon.source_review import inspect_sources
from tetragon.storage import Workspace


def _setup_mixed_pdf(tmp_path):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    ws = Workspace(tmp_path / "ws", (downloads,))
    ws.save(Project(id="mix_demo", name="Mixed PDF Demo"))
    cat = ArchiveCatalogue(ws.root)
    policy = ArchivePolicy.default()

    # TG-05 required synthetic 3-page PDF:
    # Page 1: correspondence letter
    # Page 2: rotated etageplan (90 deg) with scale & drawing no
    # Page 3: combined section + courtyard elevation sheet (multi-label)
    pdf_path = downloads / "mixed_case.pdf"
    pdf_path.write_bytes(
        make_synthetic_pdf(
            [
                {
                    "text": "Til ejendommens ejer. Journal nr. 2026-101. Byggetilladelse og høring. Med venlig hilsen.",
                    "rotate": 0,
                },
                {
                    "text": "Etageplan 1. sal Tegn. nr. A-02 Rev. B 15.04.1908 Eksisterende Mål 1:100",
                    "rotate": 90,
                    "width_pt": 842,
                    "height_pt": 595,
                },
                {
                    "text": "Tværsnit A-A og Facade mod gård Forslag 1:50 Tegning nr. A-03",
                    "rotate": 0,
                    "width_pt": 842,
                    "height_pt": 595,
                },
            ]
        )
    )
    staged = stage_manual_pdf(
        workspace=ws,
        catalogue=cat,
        policy=policy,
        source_path=pdf_path,
        building_id="bldg-cph-1",
        municipality="0101",
        external_case_id="CASE-1908",
        case_title="Opførelse 1908",
        document_title="Samlet tegningspakke",
        document_date="1908-04-15",
        landing_url="https://public.filarkiv.dk/101",
    )
    return ws, cat, policy, staged["acquisition"]["acquisition_id"]


def test_mixed_pdf_classification_labels_correspondence_filtering_and_status_evidence(tmp_path):
    ws, cat, _, acq_id = _setup_mixed_pdf(tmp_path)
    reviewed = review_acquisition_pages(catalogue=cat, acquisition_id=acq_id, render_previews=True)
    assert reviewed["page_count"] == 3
    # Page 1 is correspondence and excluded from default drawing view
    assert [p["page_number"] for p in reviewed["correspondence_pages"]] == [1]
    assert [p["page_number"] for p in reviewed["drawing_pages"]] == [2, 3]

    p2 = next(p for p in reviewed["pages"] if p["page_number"] == 2)
    assert "etageplan" in p2["labels"]
    assert p2["drawing_number"] == "A-02"
    assert p2["revision"] == "B"
    assert p2["drawing_date"] == "15.04.1908"
    assert p2["scale_text"] == "1:100"
    assert p2["status_value"] == "existing"
    assert p2["rotation_deg"] == 90
    assert p2["untrusted_evidence"] is True

    p3 = next(p for p in reviewed["pages"] if p["page_number"] == 3)
    assert {"tværsnit", "facade mod gård"} <= set(p3["labels"])
    assert p3["status_value"] == "proposed"
    assert p3["scale_text"] == "1:50"

    # Default listing hides correspondence; correspondence shown only when requested
    default_list = list_reviewed_pages(cat, acq_id)
    assert [p["page_number"] for p in default_list["pages"]] == [2, 3]
    plans_only = list_reviewed_pages(cat, acq_id, category="plans")
    assert [p["page_number"] for p in plans_only["pages"]] == [2]
    full_list = list_reviewed_pages(cat, acq_id, include_correspondence=True)
    assert [p["page_number"] for p in full_list["pages"]] == [1, 2, 3]

    # Unknown page goes to review tray and status stays unverified (never inferred from upload date)
    unk = classify_page_text("Scanned page without recognisable heading")
    assert unk["labels"] == ["unknown"]
    assert unk["review_tray"] is True
    assert unk["status_value"] == "unverified"


def test_select_page_2_calibrate_5000mm_reopen_reconstruct_and_parent_invalidation(tmp_path):
    ws, cat, _, acq_id = _setup_mixed_pdf(tmp_path)
    review_acquisition_pages(catalogue=cat, acquisition_id=acq_id, render_previews=True)

    # Create derivative for page 2 (with crop & extra 90 deg rotation) and attach to project
    deriv = create_page_derivative(
        workspace=ws,
        catalogue=cat,
        acquisition_id=acq_id,
        page_index=2,
        project_id="mix_demo",
        expected_revision=0,
        crop_norm=[0.1, 0.1, 0.9, 0.9],
        rotation_deg=90,
        attach_to_project=True,
    )
    assert deriv["valid"] is True
    assert deriv["page_index"] == 2
    assert deriv["rotation_deg"] == 180  # 90 in PDF + 90 requested
    assert deriv["reference_id"] is not None

    # Parent vector PDF stays untouched in staging
    acq = cat.get_acquisition(acq_id)
    parent_pdf = cat.directory / acq["staged_relpath"]
    assert parent_pdf.read_bytes().startswith(b"%PDF-")

    # Calibrate 5,000 mm synthetic span on page 2 with orthogonal second check span
    cal = calibrate_page_derivative(
        workspace=ws,
        catalogue=cat,
        derivative_id=deriv["derivative_id"],
        start=(100.0, 100.0),
        end=(350.0, 100.0),
        distance_mm=5000.0,
        check_start=(100.0, 100.0),
        check_end=(100.0, 250.0),
        check_distance_mm=3000.0,
        expected_revision=1,
    )
    assert cal["calibration_status"] == "verified"
    assert cal["auto_tracing_enabled"] is True
    assert cal["printed_scale_verified"] is False
    assert cal["check_span"]["independent_axis"] is True
    assert abs(cal["check_span"]["residual_mm"]) < 1e-3

    # Reopen project from fresh Workspace & ArchiveCatalogue and verify coordinates & measurements
    ws_reopened = Workspace(tmp_path / "ws")
    cat_reopened = ArchiveCatalogue(ws_reopened.root)
    reopened_proj = ws_reopened.load("mix_demo")
    reopened_deriv = get_derivative(cat_reopened, deriv["derivative_id"])

    ref = next(r for r in reopened_proj.references if r.id == deriv["reference_id"])
    assert ref.calibration is not None
    assert abs(ref.calibration.mm_per_unit - 20.0) < 1e-6

    # Reconstruct same parent page coordinates and verify existing measurement & tracing tools work
    pt_before = derivative_to_parent_page_point(deriv["transform"], (225.0, 175.0))
    pt_after = derivative_to_parent_page_point(reopened_deriv["transform"], (225.0, 175.0))
    assert pt_before == pt_after

    measured = measure_reference(
        ws_reopened,
        reopened_proj,
        ref.id,
        {
            "start": [100.0, 100.0],
            "end": [350.0, 100.0],
            "page": ref.calibration.page,
            "unit": ref.calibration.unit,
        },
    )
    assert abs(measured["distance_mm"] - 5000.0) < 1e-6
    traced = trace_points(ref.calibration, [(350.0, 100.0)], origin=(100.0, 100.0))
    assert abs(traced[0][0] - 5000.0) < 1e-6

    # Source evidence links reference back to exact derivative & parent acquisition
    evidence = inspect_sources(ws_reopened, reopened_proj)
    entry = next(r for r in evidence["references"] if r["id"] == ref.id)
    assert entry["archive_lineage"]["derivatives"][0]["page_index"] == 2
    assert entry["archive_lineage"]["derivatives"][0]["parent_sha256"] == acq["sha256"]

    # Page 3 with a conflicting scale must NOT inherit page 2's calibration
    deriv3 = create_page_derivative(
        workspace=ws_reopened,
        catalogue=cat_reopened,
        acquisition_id=acq_id,
        page_index=3,
        project_id="mix_demo",
        expected_revision=reopened_proj.revision,
        attach_to_project=True,
    )
    assert get_derivative(cat_reopened, deriv3["derivative_id"])["calibration"] is None
    # Non-destructive preferred replacement kept derivative 2 while marking it superseded
    assert (
        get_derivative(cat_reopened, deriv["derivative_id"])["superseded_by"]
        == deriv3["derivative_id"]
    )

    # Conflicting second check span disables automatic tracing while preserving manual inspection
    bad_cal = calibrate_page_derivative(
        workspace=ws_reopened,
        catalogue=cat_reopened,
        derivative_id=deriv3["derivative_id"],
        start=(100.0, 100.0),
        end=(350.0, 100.0),
        distance_mm=5000.0,
        check_start=(100.0, 100.0),
        check_end=(100.0, 250.0),
        check_distance_mm=4200.0,  # large anisotropic scale conflict!
        expected_revision=ws_reopened.load("mix_demo").revision,
    )
    assert bad_cal["calibration_status"] == "inconsistent"
    assert bad_cal["auto_tracing_enabled"] is False
    assert bad_cal["manual_inspection_available"] is True

    # Mutating the parent PDF hash invalidates the derivative
    parent_pdf.write_bytes(parent_pdf.read_bytes() + b"\n% modified")
    v = verify_derivative(cat_reopened, deriv["derivative_id"])
    assert v["valid"] is False and v["invalidated"] is True
    assert "parent_hash_mismatch" in v["issues"]
    assert v["auto_tracing_enabled"] is False


def test_missing_renderer_ocr_absent_and_parser_timeout(tmp_path):
    ws, cat, _, acq_id = _setup_mixed_pdf(tmp_path)

    # Simulate missing pdftoppm and tesseract via clean worker PATH override
    with patch(
        "tetragon.archives.intake._sanitized_worker_env", return_value={"PATH": "/nonexistent"}
    ):
        reviewed = review_acquisition_pages(
            catalogue=cat, acquisition_id=acq_id, render_previews=True, allow_ocr=True
        )
        assert reviewed["renderer_available"] is False
        assert reviewed["ocr_available"] is False
        assert reviewed["page_count"] == 3
        assert any("unavailable" in w for w in reviewed["warnings"])

        # Derivative still succeeds in pdf_point passthrough mode without overwriting parent PDF
        deriv = create_page_derivative(
            workspace=ws,
            catalogue=cat,
            acquisition_id=acq_id,
            page_index=2,
            project_id="mix_demo",
            expected_revision=0,
            attach_to_project=True,
        )
        assert deriv["valid"] is True
        assert deriv["renderer_version"] == "pdf_point_vector_passthrough"
        assert deriv["transform"]["unit"] == "pdf_point"

    # Parser timeout produces typed IntakeError without corrupting state
    with patch(
        "tetragon.archives.intake.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["python"], timeout=1),
    ):
        with pytest.raises(IntakeError) as exc_info:
            review_acquisition_pages(catalogue=cat, acquisition_id=acq_id, timeout_s=1)
        assert exc_info.value.code == "parser_timeout"
