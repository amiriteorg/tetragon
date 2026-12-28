"""Bounded manual PDF intake, constrained PDF validation and provenance-preserving attachment."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from tetragon.archives.catalogue import ArchiveCatalogue
from tetragon.archives.policy import ArchivePolicy, municipality_key, sanitize_landing_url
from tetragon.storage import ConflictError, Workspace, contained

MAX_IMPORT_BYTES = 250_000_000
DEFAULT_PDF_WORKER_TIMEOUT_S = 30
PAGE_RENDER_TIMEOUT_S = 30
DEFAULT_MAX_PAGES = 250


class IntakeError(ValueError):
    """Typed intake validation error (HTML response, invalid PDF, size/path violation, timeout)."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _sanitized_worker_env() -> dict[str, str]:
    """Minimal environment for the PDF parser subprocess: zero API keys or host secrets."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "NO_PROXY": "*",
    }
    if os.environ.get("TMPDIR"):
        env["TMPDIR"] = os.environ["TMPDIR"]
    return env


def run_pdf_worker(
    pdf_path: Path,
    *,
    max_bytes: int = MAX_IMPORT_BYTES,
    max_pages: int = DEFAULT_MAX_PAGES,
    timeout_s: int = DEFAULT_PDF_WORKER_TIMEOUT_S,
    preview_dir: Path | None = None,
    single_output_png: Path | None = None,
    render_pages: list[int] | None = None,
    dpi: int = 120,
    max_pixels: int = 16_000_000,
    allow_ocr: bool = False,
    crop_norm: list[float] | None = None,
    rotation_deg: int = 0,
    read_text: bool = True,
    page_timeout_s: int = PAGE_RENDER_TIMEOUT_S,
) -> dict[str, Any]:
    """Run the isolated PDF worker subprocess with sanitized environment and timeout.

    The worker stops its own tools a little before `timeout_s`, so none outlives it."""
    src_root = str(Path(__file__).resolve().parents[2])
    env = _sanitized_worker_env()
    env["PYTHONPATH"] = src_root
    cmd = [
        sys.executable,
        "-I",
        "-m",
        "tetragon.archives._pdf_worker",
        str(pdf_path),
        "--max-bytes",
        str(max_bytes),
        "--max-pages",
        str(max_pages),
        "--dpi",
        str(dpi),
        "--max-pixels",
        str(max_pixels),
        "--render-timeout-s",
        str(page_timeout_s),
        "--rotation-deg",
        str(rotation_deg),
        "--time-limit-s",
        str(max(0.5, 0.85 * timeout_s - 1)),
    ]
    if not read_text:
        cmd.append("--no-text")
    if preview_dir is not None:
        cmd.extend(["--preview-dir", str(preview_dir)])
    if single_output_png is not None:
        cmd.extend(["--single-output-png", str(single_output_png)])
    if render_pages:
        cmd.extend(["--render-pages", ",".join(str(p) for p in render_pages)])
    if allow_ocr:
        cmd.append("--allow-ocr")
    if crop_norm is not None:
        cmd.extend(["--crop", ",".join(str(v) for v in crop_norm)])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf-8",
            timeout=timeout_s,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise IntakeError(
            "parser_timeout",
            f"PDF inspection timed out after {timeout_s}s; file left unattached",
        ) from None
    if proc.returncode != 0 or not proc.stdout.strip():
        raise IntakeError("worker_failed", "Constrained PDF inspection subprocess failed")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise IntakeError(
            "worker_failed", "PDF inspection subprocess returned invalid JSON"
        ) from None


def refuse_unusable(
    acq: dict[str, Any], policy: ArchivePolicy | None, *, derivative: bool = False
) -> None:
    """Raise when a document may no longer, or not under the local policy, be used in a project.

    Every way into a project asks here: the whole PDF, one page of it, and calibrating a page."""
    if acq["retention_status"] in ("withdrawn", "retention_expired"):
        raise IntakeError(
            acq["retention_status"],
            f"Cannot use acquisition {acq['acquisition_id']}: status is {acq['retention_status']}",
        )
    for action in ("retention", "derivative_processing") if derivative else ("retention",):
        check = policy.check_action(acq["municipality"], action) if policy else {"allowed": True}
        if not check["allowed"]:
            raise IntakeError("policy_blocked", f"{check['reason']} ({check['municipality']}).")


def evaluate_property_match(
    *,
    building_id: str,
    building_parcel_id: str | None = None,
    building_bfe: str | None = None,
    building_entrances: list[dict[str, Any]] | None = None,
    candidate_parcel_id: str | None = None,
    candidate_bfe: str | None = None,
    candidate_husnummer_id: str | None = None,
    candidate_address: str = "",
    multi_block_parcel: bool = False,
) -> dict[str, Any]:
    """Verify property match: cadastral/BFE first, then confirmed entrance; street-only insufficient."""
    reasons: list[str] = []
    warnings: list[str] = []
    confidence = "insufficient"
    sufficient = False

    if building_bfe and candidate_bfe and building_bfe == candidate_bfe:
        reasons.append(f"verified_bfe:{candidate_bfe}")
        confidence = "strong"
        sufficient = True
    if building_parcel_id and candidate_parcel_id and building_parcel_id == candidate_parcel_id:
        reasons.append(f"verified_parcel:{candidate_parcel_id}")
        if multi_block_parcel:
            warnings.append(
                "Land parcel contains multiple blocks; confirm an entrance address before attaching."
            )
            confidence = "parcel_ambiguous"
        else:
            confidence = "strong"
            sufficient = True

    entrances = list(building_entrances or [])
    ent_ids = {e.get("husnummer_id") for e in entrances if e.get("husnummer_id")}
    ent_texts = {
        (e.get("address_text") or "").strip().lower() for e in entrances if e.get("address_text")
    }
    ent_streets = {
        (e.get("street_name") or "").strip().lower() for e in entrances if e.get("street_name")
    }

    if candidate_husnummer_id and candidate_husnummer_id in ent_ids:
        reasons.append(f"confirmed_entrance_id:{candidate_husnummer_id}")
        confidence = "strong" if sufficient else "confirmed"
        sufficient = True
    elif candidate_address and candidate_address.strip().lower() in ent_texts:
        reasons.append("confirmed_entrance_address")
        confidence = "strong" if sufficient else "confirmed"
        sufficient = True
    elif candidate_address and any(
        street and street in candidate_address.strip().lower() for street in ent_streets
    ):
        reasons.append("street_name_similarity_only")
        if not sufficient:
            warnings.append(
                "Street-name similarity alone is insufficient for automatic attachment; "
                "verify property or entrance before confirming."
            )

    if not reasons:
        reasons.append("manual_review_required")
        warnings.append("No verified property or entrance match recorded yet.")

    return {
        "building_id": building_id,
        "sufficient": sufficient,
        "confidence": confidence,
        "match_reason": "+".join(reasons),
        "warnings": warnings,
    }


def _validate_source_path(workspace: Workspace, source: Path) -> Path:
    raw_path = Path(source).expanduser()
    # Reject raw traversal segments before resolving symlinks too.
    if ".." in raw_path.parts:
        raise IntakeError("path_escape", "Source path must not contain traversal segments")
    resolved = raw_path.resolve()
    if not any(resolved.is_relative_to(root) for root in workspace.source_roots):
        raise IntakeError(
            "path_escape",
            "Source is outside configured source roots; add a trusted --source-root",
        )
    if resolved.suffix.lower() != ".pdf":
        raise IntakeError("unsupported_format", "Archive intake requires a .pdf file")
    if not resolved.is_file():
        raise IntakeError("missing_file", "Source PDF does not exist or is not a regular file")
    return resolved


def stage_manual_pdf(
    *,
    workspace: Workspace,
    catalogue: ArchiveCatalogue,
    policy: ArchivePolicy,
    source_path: Path,
    building_id: str,
    municipality: str,
    case_title: str = "",
    external_case_id: str = "",
    document_title: str = "",
    external_document_id: str = "",
    document_date: str | None = None,
    case_date: str | None = None,
    case_kind: str = "original",
    landing_url: str | None = None,
    property_match: dict[str, Any] | None = None,
    cadastral_id: str | None = None,
    bfe_number: str | None = None,
    address_summary: str = "",
    provider: str = "manual",
    reviewer_decision: str = "accepted",
    dry_run: bool = False,
    max_bytes: int | None = None,
    max_pages: int = DEFAULT_MAX_PAGES,
    timeout_s: int = DEFAULT_PDF_WORKER_TIMEOUT_S,
) -> dict[str, Any]:
    """Validate and stage a locally downloaded PDF with full provenance and bounded limits."""
    resolved = _validate_source_path(workspace, source_path)
    municipality = municipality_key(municipality)
    byte_limit = min(MAX_IMPORT_BYTES, max_bytes or policy.max_download_bytes)
    declared_size = resolved.stat().st_size
    if declared_size <= 0:
        raise IntakeError("empty_file", "Source PDF is empty")
    if declared_size > byte_limit:
        raise IntakeError(
            "file_too_large",
            f"Source PDF ({declared_size} bytes) exceeds configured limit ({byte_limit} bytes)",
        )

    clean_url = sanitize_landing_url(landing_url)
    match_info = property_match or evaluate_property_match(
        building_id=building_id,
        candidate_parcel_id=cadastral_id,
        candidate_bfe=bfe_number,
        candidate_address=address_summary,
    )

    # Stream-copy into a temporary file while hashing & enforcing byte cap; clean up on ANY error.
    fd, temp_name = tempfile.mkstemp(prefix=".stage-", suffix=".pdf", dir=catalogue.staging_dir)
    temp_path = Path(temp_name)
    digest = hashlib.sha256()
    copied = 0
    try:
        with os.fdopen(fd, "wb") as out, resolved.open("rb") as inp:
            for chunk in iter(lambda: inp.read(1024 * 1024), b""):
                copied += len(chunk)
                if copied > byte_limit:
                    raise IntakeError(
                        "file_too_large",
                        f"Stream exceeded configured limit ({byte_limit} bytes) during staging",
                    )
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        checksum = digest.hexdigest()

        inspection = run_pdf_worker(
            temp_path,
            max_bytes=byte_limit,
            max_pages=max_pages,
            timeout_s=timeout_s,
            read_text=False,
        )
        if not inspection.get("valid"):
            raise IntakeError(
                inspection.get("error_code") or "invalid_pdf",
                inspection.get("error") or "Invalid PDF file",
            )

        encrypted = bool(inspection.get("encrypted"))
        review_status = "encrypted_review" if encrypted else "staged"
        safe_filename = f"{checksum[:16]}.pdf"
        staged_relpath = f"staging/{safe_filename}"
        staged_dest = contained(catalogue.directory, catalogue.directory / staged_relpath)

        if dry_run:
            return {
                "dry_run": True,
                "valid": True,
                "sha256": checksum,
                "byte_count": copied,
                "page_count": inspection.get("page_count", 0),
                "encrypted": encrypted,
                "review_status": review_status,
                "safe_filename": safe_filename,
                "security_warnings": inspection.get("security_warnings", []),
                "property_match": match_info,
                "landing_url": clean_url,
            }

        os.replace(temp_path, staged_dest)
    finally:
        temp_path.unlink(missing_ok=True)

    prop = catalogue.upsert_property(
        municipality=municipality,
        cadastral_id=cadastral_id,
        bfe_number=bfe_number,
        address_summary=address_summary,
    )
    case = catalogue.upsert_case(
        provider=provider,
        municipality=municipality,
        external_case_id=external_case_id,
        property_id=prop["property_id"],
        title=case_title or resolved.stem,
        case_date=case_date,
        case_kind=case_kind,
        landing_url=clean_url,
    )
    doc = catalogue.upsert_document(
        case_id=case["case_id"],
        external_document_id=external_document_id,
        displayed_title=document_title or resolved.name,
        document_date=document_date,
    )
    acq = catalogue.record_acquisition(
        document_id=doc["document_id"],
        case_id=case["case_id"],
        provider=provider,
        municipality=municipality,
        sha256=checksum,
        byte_count=copied,
        staged_relpath=staged_relpath,
        original_filename=resolved.name,
        safe_filename=safe_filename,
        review_status=review_status,
        page_count=inspection.get("page_count", 0),
        encrypted=encrypted,
        security_warnings=inspection.get("security_warnings", []),
    )
    link = catalogue.link_building(
        building_id=building_id,
        property_id=prop["property_id"],
        case_id=case["case_id"],
        document_id=doc["document_id"],
        acquisition_id=acq["acquisition_id"],
        match_reason=match_info["match_reason"],
        match_confidence=match_info["confidence"],
        reviewer_decision=reviewer_decision,
    )
    return {
        "dry_run": False,
        "valid": True,
        "property": prop,
        "case": case,
        "document": doc,
        "acquisition": acq,
        "building_link": link,
        "property_match": match_info,
        "inspection": {
            "page_count": inspection.get("page_count", 0),
            "encrypted": encrypted,
            "security_warnings": inspection.get("security_warnings", []),
            "renderer_available": inspection.get("renderer_available", False),
            "ocr_available": inspection.get("ocr_available", False),
        },
    }


def stage_downloaded_bytes(
    *,
    catalogue: ArchiveCatalogue,
    policy: ArchivePolicy,
    data: bytes,
    original_filename: str,
    building_id: str,
    municipality: str,
    provider: str,
    case_title: str = "",
    external_case_id: str = "",
    document_title: str = "",
    external_document_id: str = "",
    document_date: str | None = None,
    provider_version: str = "",
    landing_url: str | None = None,
    property_match: dict[str, Any] | None = None,
    max_bytes: int | None = None,
    max_pages: int = DEFAULT_MAX_PAGES,
    timeout_s: int = DEFAULT_PDF_WORKER_TIMEOUT_S,
) -> dict[str, Any]:
    """Validate and stage PDF bytes from an adapter using atomic temp file + constrained worker."""
    byte_limit = min(MAX_IMPORT_BYTES, max_bytes or policy.max_download_bytes)
    if not data:
        raise IntakeError("empty_file", "Downloaded PDF is empty")
    municipality = municipality_key(municipality)
    if len(data) > byte_limit:
        raise IntakeError(
            "file_too_large",
            f"Downloaded PDF ({len(data)} bytes) exceeds limit ({byte_limit} bytes)",
        )
    checksum = hashlib.sha256(data).hexdigest()
    safe_filename = f"{checksum[:16]}.pdf"
    staged_relpath = f"staging/{safe_filename}"
    staged_dest = contained(catalogue.directory, catalogue.directory / staged_relpath)

    fd, temp_name = tempfile.mkstemp(prefix=".dl-stage-", suffix=".pdf", dir=catalogue.staging_dir)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        inspection = run_pdf_worker(
            temp_path,
            max_bytes=byte_limit,
            max_pages=max_pages,
            timeout_s=timeout_s,
            read_text=False,
        )
        if not inspection.get("valid"):
            raise IntakeError(
                inspection.get("error_code") or "invalid_pdf",
                inspection.get("error") or "Invalid downloaded PDF",
            )
        os.replace(temp_path, staged_dest)
    finally:
        temp_path.unlink(missing_ok=True)

    encrypted = bool(inspection.get("encrypted"))
    review_status = "encrypted_review" if encrypted else "verified"
    case = catalogue.upsert_case(
        provider=provider,
        municipality=municipality,
        external_case_id=external_case_id,
        title=case_title or external_case_id or "Municipal case",
        landing_url=landing_url,
    )
    doc = catalogue.upsert_document(
        case_id=case["case_id"],
        external_document_id=external_document_id,
        displayed_title=document_title or original_filename,
        document_date=document_date,
        provider_version=provider_version,
    )
    acq = catalogue.record_acquisition(
        document_id=doc["document_id"],
        case_id=case["case_id"],
        provider=provider,
        municipality=municipality,
        sha256=checksum,
        byte_count=len(data),
        staged_relpath=staged_relpath,
        original_filename=Path(original_filename).name,
        safe_filename=safe_filename,
        review_status=review_status,
        page_count=inspection.get("page_count", 0),
        encrypted=encrypted,
        security_warnings=inspection.get("security_warnings", []),
    )
    match_info = property_match or evaluate_property_match(building_id=building_id)
    link = catalogue.link_building(
        building_id=building_id,
        case_id=case["case_id"],
        document_id=doc["document_id"],
        acquisition_id=acq["acquisition_id"],
        match_reason=match_info["match_reason"],
        match_confidence=match_info["confidence"],
        reviewer_decision="pending",
    )
    return {
        "valid": True,
        "case": case,
        "document": doc,
        "acquisition": acq,
        "building_link": link,
        "inspection": {
            "page_count": inspection.get("page_count", 0),
            "encrypted": encrypted,
            "security_warnings": inspection.get("security_warnings", []),
        },
    }


def attach_acquisition(
    *,
    workspace: Workspace,
    catalogue: ArchiveCatalogue,
    acquisition_id: str,
    project_id: str,
    expected_revision: int,
    kind: str = "plan",
    note: str = "",
    require_reviewed: bool = True,
    dry_run: bool = False,
    policy: ArchivePolicy | None = None,
) -> dict[str, Any]:
    """Attach a staged archive PDF to a project via Workspace.import_reference with crash reconciliation."""
    acq = catalogue.get_acquisition(acquisition_id)
    if acq["encrypted"]:
        raise IntakeError(
            "encrypted_review_required",
            "Encrypted PDF must be reviewed before attaching to a project",
        )
    refuse_unusable(acq, policy)
    if require_reviewed and kind == "plan" and acq["review_status"] not in ("reviewed", "attached"):
        raise IntakeError(
            "review_required",
            "Unreviewed mixed PDFs remain in staging; review the document or select a drawing page before attaching as kind='plan'.",
        )

    staged_path = contained(catalogue.directory, catalogue.directory / acq["staged_relpath"])
    if not staged_path.is_file():
        raise IntakeError("missing_staged_file", f"Staged file missing for {acquisition_id}")

    # Verify staged bytes still match recorded SHA-256 before importing.
    actual_sha = hashlib.sha256(staged_path.read_bytes()).hexdigest()
    if actual_sha != acq["sha256"]:
        raise IntakeError("hash_mismatch", "Staged PDF hash does not match acquisition record")

    project = workspace.load(project_id)
    if project.revision != expected_revision:
        raise ConflictError(
            "Revision conflict; reload the project before attaching an archive source"
        )

    # Crash reconciliation: if project already carries this SHA-256, reconcile catalogue without duplicating.
    existing_ref = next((r for r in project.references if r.sha256 == acq["sha256"]), None)
    attach_note = note or (
        f"Municipal archive acquisition {acquisition_id} "
        f"(provider={acq['provider']}, municipality={acq['municipality']}, case={acq['case_id']})"
    )

    if dry_run:
        preview = workspace.import_reference(
            project_id,
            staged_path,
            kind,
            note=attach_note,
            expected_revision=expected_revision,
            dry_run=True,
        )
        return {
            **preview,
            "acquisition_id": acquisition_id,
            "reconciled_existing": existing_ref is not None,
        }

    updated = workspace.import_reference(
        project_id,
        staged_path,
        kind,
        note=attach_note,
        expected_revision=expected_revision,
        dry_run=False,
    )
    ref = next(r for r in updated.references if r.sha256 == acq["sha256"])
    updated_acq = catalogue.update_acquisition(
        acquisition_id,
        review_status="attached",
        project_id=project_id,
        reference_id=ref.id,
    )
    return {
        "dry_run": False,
        "valid": True,
        "project_id": project_id,
        "revision": updated.revision,
        "reference_id": ref.id,
        "sha256": ref.sha256,
        "duplicate": existing_ref is not None,
        "reconciled_existing": existing_ref is not None,
        "acquisition": updated_acq,
    }
