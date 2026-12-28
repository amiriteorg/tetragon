"""Bounded PDF page review, Danish architectural classification, derivatives and two-span calibration."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tetragon.archives.catalogue import ArchiveCatalogue, safe_entity_id
from tetragon.archives.intake import (
    DEFAULT_PDF_WORKER_TIMEOUT_S,
    PAGE_RENDER_TIMEOUT_S,
    IntakeError,
    refuse_unusable,
    run_pdf_worker,
)
from tetragon.archives.policy import ArchivePolicy
from tetragon.models import Calibration
from tetragon.storage import ConflictError, Workspace, contained

# Danish architectural drawing classification rules: (label, category, regex patterns)
DRAWING_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("etageplan", "plans", (r"\betageplan\b", r"\betage\s*plan\b")),
    ("stueplan", "plans", (r"\bstueplan\b", r"\bstueetage\b")),
    ("kælderplan", "plans", (r"\bkælderplan\b", r"\bkaelderplan\b", r"\bkælder\s*plan\b")),
    ("normalplan", "plans", (r"\bnormalplan\b", r"\bnormaletage\b")),
    ("tagetage", "plans", (r"\btagetage\b", r"\btagplan\b", r"\bloftplan\b")),
    (
        "facade mod gård",
        "courtyard_elevations",
        (r"\bfacade\s+mod\s+g[aå]rd(?:en)?\b", r"\bg[aå]rdfacade\b", r"\bg[aå]rdside\b"),
    ),
    (
        "gadefacade",
        "street_elevations",
        (r"\bgadefacade\b", r"\bfacade\s+mod\s+gade(?:n)?\b", r"\bfacade\s+mod\s+vej\b"),
    ),
    ("tværsnit", "sections", (r"\btv[æa]rsnit\b",)),
    ("længdesnit", "sections", (r"\bl[æa]ngdesnit\b",)),
    ("bjælkelag", "structural", (r"\bbj[æa]lkelag\b", r"\bsp[æa]rplan\b", r"\bkonstruktion\b")),
    ("altan", "structural", (r"\baltan(?:er|tegning|detalje)?\b",)),
    ("situationsplan", "site_plans", (r"\bsituationsplan\b", r"\bbeliggenhedsplan\b")),
]

CORRESPONDENCE_PATTERNS: tuple[str, ...] = (
    r"\bbyggetilladelse\b",
    r"\bans[øo]gning\b",
    r"\bh[øo]ring\b",
    r"\bafg[øo]relse\b",
    r"\bmeddelelse\b",
    r"\bjournal\s*nr\.?\b",
    r"\btil\s+ejendommens\s+ejer\b",
    r"\bmed\s+venlig\s+hilsen\b",
    r"\bbrev\b",
)

# Explicit status terms: never infer approval from upload date.
STATUS_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("superseded", (r"\berstattet\b", r"\budg[åa]et\b", r"\bsuperseded\b", r"\bannulleret\b")),
    ("approved", (r"\bgodkendt\b", r"\bapproberet\b", r"\bbyggetilladelse\s+meddelt\b")),
    (
        "proposed",
        (r"\bforslag\b", r"\bprojekteret\b", r"\bfremtidig(?:e)?\b", r"\bnyt\s+forhold\b"),
    ),
    ("existing", (r"\beksisterende\b", r"\bbest[åa]ende\b", r"\bnuv[æa]rende\b")),
]

SCALE_RE = re.compile(
    r"\b(?:m[åa]l\s*[:=]?\s*)?(1\s*:\s*(?:10|20|25|50|75|100|150|200|250|500|1000))\b",
    re.IGNORECASE,
)
DRAWING_NO_RE = re.compile(
    r"\b(?:tegn(?:ing)?\.?\s*nr\.?|blad\s*nr\.?)\s*[:#]?\s*([A-Za-z0-9._/-]{1,24})",
    re.IGNORECASE,
)
# "Rev. B", "Revision: 2", "Rev.nr. P01", but neither "Revideret" nor "Rev. dato".
REVISION_RE = re.compile(
    r"\brev(?:ision)?(?:\s*[.:#]\s*|\s+)(?:nr\b\.?\s*[:#]?\s*)?"
    r"(?=[A-Z]{1,2}\b|[A-Z._-]*\d)([A-Z0-9][A-Z0-9._-]{0,11})",
    re.IGNORECASE,
)
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\b")
NOT_A_REVISION = {"af", "d", "nr", "no", "og", "er"}
NEGATED_RE = re.compile(r"\b(?:ikke|ej)(?:\s+\w+){0,2}\s+$", re.IGNORECASE)

PREVIEW_DPI = 96
PREVIEW_BATCH = 8  # pages drawn by one worker, and saved before the next eight
PREVIEW_BUDGET_S = 600  # after this the remaining pages wait for the next review
DERIVATIVE_TIMEOUT_S = 90


def _now_utc() -> str:
    return datetime.now(UTC).isoformat()


def _revision(text: str) -> str | None:
    for match in REVISION_RE.finditer(text):
        value = match.group(1).rstrip("._-")
        if value.lower() not in NOT_A_REVISION and not DATE_RE.match(value):
            return value
    return None


def _status(text: str) -> tuple[str, str]:
    """The drawing's status and the words that say so; "ikke godkendt" doesn't say approved."""
    for status, patterns in STATUS_RULES:
        for pattern in patterns:
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                if not NEGATED_RE.search(text[: match.start()]):
                    return status, match.group(0)
    return "unverified", ""


def classify_page_text(text: str) -> dict[str, Any]:
    """Independently rank one PDF page's extracted text into Danish drawing labels & metadata."""
    clean = (text or "").strip()
    labels: list[str] = []
    categories: list[str] = []
    phrases: list[str] = []

    for label, category, patterns in DRAWING_RULES:
        for pat in patterns:
            match = re.search(pat, clean, flags=re.IGNORECASE)
            if match:
                if label not in labels:
                    labels.append(label)
                if category not in categories:
                    categories.append(category)
                phrases.append(match.group(0))
                break

    correspondence_hits: list[str] = []
    for pat in CORRESPONDENCE_PATTERNS:
        match = re.search(pat, clean, flags=re.IGNORECASE)
        if match:
            correspondence_hits.append(match.group(0))

    scale_match = SCALE_RE.search(clean)
    scale_text = re.sub(r"\s+", "", scale_match.group(1)) if scale_match else None
    dn_match = DRAWING_NO_RE.search(clean)
    drawing_number = dn_match.group(1) if dn_match else None
    revision = _revision(clean)
    date_match = DATE_RE.search(clean)
    drawing_date = date_match.group(1) if date_match else None

    status_value, status_evidence = _status(clean)

    is_correspondence = bool(correspondence_hits and not labels)
    if not labels:
        labels = ["correspondence"] if is_correspondence else ["unknown"]
        primary_label = labels[0]
    else:
        primary_label = labels[0]

    # Compute bounded confidence score.
    if is_correspondence:
        confidence = min(0.95, 0.55 + 0.15 * len(correspondence_hits))
    elif labels == ["unknown"]:
        confidence = 0.0
    else:
        score = 0.55 + 0.12 * min(len(labels), 3)
        if scale_text:
            score += 0.10
        if drawing_number:
            score += 0.08
        if correspondence_hits:
            score -= 0.15
        confidence = round(max(0.1, min(0.98, score)), 3)

    review_tray = (
        labels == ["unknown"]
        or confidence < 0.65
        or bool(correspondence_hits and labels != ["correspondence"])
    )

    return {
        "labels": labels,
        "categories": categories,
        "primary_label": primary_label,
        "is_correspondence": is_correspondence,
        "review_tray": review_tray,
        "drawing_number": drawing_number,
        "revision": revision,
        "drawing_date": drawing_date,
        "scale_text": scale_text,
        "matching_phrases": phrases or correspondence_hits,
        "confidence": confidence,
        "status_value": status_value,
        "status_evidence": status_evidence,
        "text_excerpt": clean[:400],
        "untrusted_evidence": True,
    }


def _page_columns(page: dict[str, Any]) -> dict[str, Any]:
    """What `page_reviews` stores of one reviewed page, besides its identity."""
    return {
        "labels_json": json.dumps(page["labels"]),
        "primary_label": page["primary_label"],
        "is_correspondence": int(page["is_correspondence"]),
        "review_tray": int(page["review_tray"]),
        "drawing_number": page["drawing_number"],
        "revision": page["revision"],
        "drawing_date": page["drawing_date"],
        "scale_text": page["scale_text"],
        "matching_phrases_json": json.dumps(page["matching_phrases"]),
        "confidence": page["confidence"],
        "status_value": page["status_value"],
        "status_evidence": page["status_evidence"],
        "text_excerpt": page["text_excerpt"],
        "ocr_used": int(page["ocr_used"]),
        "preview_relpath": page["preview_relpath"],
        "width_px": page["width_px"],
        "height_px": page["height_px"],
    }


def _store_pages(catalogue: ArchiveCatalogue, pages: list[dict[str, Any]]) -> None:
    """Save reviewed pages; a page reviewed before keeps its ID and whether it is preferred."""
    now = _now_utc()
    with catalogue.write_transaction() as conn:
        for page in pages:
            columns = _page_columns(page)
            row = {
                "review_id": f"pg_{uuid.uuid4().hex[:12]}",
                "acquisition_id": page["acquisition_id"],
                "page_number": page["page_number"],
                "created_at": now,
                **columns,
            }
            conn.execute(
                f"""
                INSERT INTO page_reviews ({", ".join(row)})
                VALUES ({", ".join("?" * len(row))})
                ON CONFLICT (acquisition_id, page_number) DO UPDATE SET
                {", ".join(f"{c} = excluded.{c}" for c in ("created_at", *columns))}
                """,
                list(row.values()),
            )
            saved = conn.execute(
                "SELECT review_id, preferred FROM page_reviews WHERE acquisition_id = ? AND page_number = ?",
                (page["acquisition_id"], page["page_number"]),
            ).fetchone()
            page["review_id"] = saved["review_id"]
            page["preferred"] = bool(saved["preferred"])


def _draw_previews(
    catalogue: ArchiveCatalogue,
    pdf_path: Path,
    pages: list[dict[str, Any]],
    *,
    allow_ocr: bool,
    dpi: int,
    max_pages: int,
    max_pixels: int,
) -> dict[int, str]:
    """Draw and save the pages' previews a few at a time; returns why any page has none."""
    missing: dict[int, str] = {}
    stop_at = time.monotonic() + PREVIEW_BUDGET_S
    # Pages to read by OCR go apart from the others: the worker reads every page it draws.
    to_read = [p for p in pages if allow_ocr and not p["text_excerpt"]]
    to_draw = [p for p in pages if p not in to_read]
    for group, ocr in ((to_draw, False), (to_read, True)):
        for i in range(0, len(group), PREVIEW_BATCH):
            batch = group[i : i + PREVIEW_BATCH]
            numbers = [p["page_number"] for p in batch]
            if time.monotonic() > stop_at:
                missing |= dict.fromkeys(numbers, "time_limit")
                continue
            try:
                drawn = run_pdf_worker(
                    pdf_path,
                    max_pages=max_pages,
                    timeout_s=DEFAULT_PDF_WORKER_TIMEOUT_S
                    + PAGE_RENDER_TIMEOUT_S * len(batch) * (2 if ocr else 1),
                    preview_dir=contained(
                        catalogue.directory, catalogue.previews_dir / batch[0]["acquisition_id"]
                    ),
                    render_pages=numbers,
                    dpi=dpi,
                    max_pixels=max_pixels,
                    allow_ocr=ocr,
                    read_text=False,
                )
            except IntakeError as exc:
                missing |= dict.fromkeys(numbers, exc.code)
                continue
            by_number = {p["page_number"]: p for p in drawn.get("pages") or []}
            for page in batch:
                result = by_number.get(page["page_number"]) or {}
                preview = result.get("preview") or {}
                if not preview.get("rendered"):
                    missing[page["page_number"]] = preview.get("reason") or "not_drawn"
                    continue
                if result.get("ocr_used"):
                    page.update(classify_page_text(result["text"]), ocr_used=True)
                path = Path(preview["path"]).resolve()
                page["preview_relpath"] = str(path.relative_to(catalogue.directory.resolve()))
                page["width_px"] = preview.get("width_px")
                page["height_px"] = preview.get("height_px")
            _store_pages(catalogue, batch)
    return missing


def _keep_previews(catalogue: ArchiveCatalogue, pages: list[dict[str, Any]]) -> None:
    """Previews an earlier review drew of the same file, so a second one only draws the rest."""
    with catalogue.read_connection() as conn:
        rows = conn.execute(
            """
            SELECT page_number, preview_relpath, width_px, height_px FROM page_reviews
            WHERE acquisition_id = ? AND preview_relpath IS NOT NULL
            """,
            (pages[0]["acquisition_id"],),
        ).fetchall()
    drawn = {r["page_number"]: r for r in rows}
    for page in pages:
        row = drawn.get(page["page_number"])
        if row and (catalogue.directory / row["preview_relpath"]).is_file():
            page.update({k: row[k] for k in ("preview_relpath", "width_px", "height_px")})


def review_acquisition_pages(
    *,
    catalogue: ArchiveCatalogue,
    acquisition_id: str,
    render_previews: bool = True,
    allow_ocr: bool = False,
    dpi: int = PREVIEW_DPI,
    max_pages: int = 250,
    max_pixels: int = 12_000_000,
    timeout_s: int = DEFAULT_PDF_WORKER_TIMEOUT_S,
) -> dict[str, Any]:
    """Classify every page of a staged PDF by its text, then draw previews.

    The classification is saved before anything is drawn, and the previews a few at a time, so a
    page that is slow or impossible to draw costs its own preview and nothing else."""
    acq = catalogue.get_acquisition(acquisition_id)
    if acq["encrypted"]:
        raise IntakeError(
            "encrypted_review_required",
            "Encrypted PDF requires manual review before page extraction",
        )
    pdf_path = contained(catalogue.directory, catalogue.directory / acq["staged_relpath"])
    if not pdf_path.is_file():
        raise IntakeError("missing_staged_file", f"Staged PDF missing for {acquisition_id}")

    read = run_pdf_worker(
        pdf_path, max_pages=max_pages, timeout_s=timeout_s + int(acq["page_count"] or 0)
    )
    if not read.get("valid"):
        raise IntakeError(
            read.get("error_code") or "invalid_pdf",
            read.get("error") or "Invalid PDF during page review",
        )
    pages: list[dict[str, Any]] = [
        {
            "acquisition_id": acquisition_id,
            "page_number": int(p["page_number"]),
            "rotation_deg": int(p.get("rotation_deg", 0)),
            "width_pt": p.get("width_pt"),
            "height_pt": p.get("height_pt"),
            **classify_page_text(p.get("text") or ""),
            "ocr_used": False,
            "preview_relpath": None,
            "width_px": None,
            "height_px": None,
        }
        for p in read.get("pages") or []
    ]
    if dpi == PREVIEW_DPI:
        _keep_previews(catalogue, pages)
    _store_pages(catalogue, pages)
    with catalogue.write_transaction() as conn:
        conn.execute(
            """
            UPDATE acquisitions
            SET page_count = ?,
                review_status = CASE WHEN review_status IN ('staged', 'verified')
                                THEN 'reviewed' ELSE review_status END
            WHERE acquisition_id = ?
            """,
            (len(pages), acquisition_id),
        )

    warnings: list[str] = []
    if not read.get("text_complete", True):
        warnings.append(
            "Reading the PDF's text took too long, so some pages are unclassified; look at them "
            "in the review tray."
        )
    if not read.get("renderer_available"):
        warnings.append(
            "PDF raster renderer unavailable: there are no previews, and many PDFs' text can't be "
            "read. Install poppler (`brew install poppler`) and review the document again."
        )
    else:
        wanted = [
            p
            for p in pages
            if (render_previews and not p["preview_relpath"])
            or (allow_ocr and not p["text_excerpt"])
        ]
        missing = _draw_previews(
            catalogue,
            pdf_path,
            wanted,
            allow_ocr=allow_ocr,
            dpi=dpi,
            max_pages=max_pages,
            max_pixels=max_pixels,
        )
        for reason in sorted(set(missing.values())):
            numbers = ", ".join(str(n) for n in sorted(missing) if missing[n] == reason)
            again = "; review the document again to try them" if "time" in reason else ""
            warnings.append(f"No preview of page {numbers} ({reason}){again}.")

    return {
        "acquisition_id": acquisition_id,
        "sha256": acq["sha256"],
        "page_count": len(pages),
        "renderer_available": bool(read.get("renderer_available")),
        "ocr_available": bool(read.get("ocr_available")),
        "drawing_pages": [p for p in pages if not p["is_correspondence"]],
        "correspondence_pages": [p for p in pages if p["is_correspondence"]],
        "review_tray_pages": [p for p in pages if p["review_tray"]],
        "pages": pages,
        "warnings": warnings,
    }


def list_reviewed_pages(
    catalogue: ArchiveCatalogue,
    acquisition_id: str,
    *,
    include_correspondence: bool = False,
    category: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Bounded paginated listing of reviewed pages, excluding correspondence by default."""
    safe_entity_id(acquisition_id, "acquisition_id")
    acq = catalogue.get_acquisition(acquisition_id)
    limit = max(1, min(int(limit), 100))
    offset = 0
    if cursor is not None:
        if not isinstance(cursor, str) or not cursor.isdigit():
            raise ValueError("Invalid pagination cursor")
        offset = int(cursor)

    label_to_cat = {label: cat for label, cat, _ in DRAWING_RULES}
    with catalogue.read_connection() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM page_reviews
                WHERE acquisition_id = ?
                ORDER BY page_number
                """,
                (acquisition_id,),
            )
        ]
    hydrated = []
    for r in rows:
        labels = json.loads(r.pop("labels_json", "[]"))
        phrases = json.loads(r.pop("matching_phrases_json", "[]"))
        cats = list(dict.fromkeys(label_to_cat[lb] for lb in labels if lb in label_to_cat))
        item = {
            **r,
            "labels": labels,
            "categories": cats,
            "matching_phrases": phrases,
            "is_correspondence": bool(r["is_correspondence"]),
            "review_tray": bool(r["review_tray"]),
            "ocr_used": bool(r["ocr_used"]),
            "preferred": bool(r["preferred"]),
            "untrusted_evidence": True,
        }
        if not include_correspondence and item["is_correspondence"]:
            continue
        if category:
            if category == "review_tray":
                if not item["review_tray"]:
                    continue
            elif category not in cats:
                continue
        hydrated.append(item)

    total = len(hydrated)
    page = hydrated[offset : offset + limit]
    next_cursor = str(offset + limit) if offset + limit < total else None
    return {
        "acquisition_id": acquisition_id,
        "sha256": acq["sha256"],
        "review_status": acq["review_status"],
        "total": total,
        "pages": page,
        "next_cursor": next_cursor,
    }


def _page_transform_matrix(
    *,
    width_pt: float,
    height_pt: float,
    pixel_width: int,
    pixel_height: int,
    crop_norm: list[float] | None,
    rotation_deg: int,
    unit: str,
) -> dict[str, Any]:
    """Deterministic invertible mapping between derivative coordinates and parent PDF page points."""
    x0, y0, x1, y1 = crop_norm if crop_norm is not None else [0.0, 0.0, 1.0, 1.0]
    crop_w_pt = max(1e-6, (x1 - x0) * width_pt)
    crop_h_pt = max(1e-6, (y1 - y0) * height_pt)
    rot = rotation_deg % 360
    return {
        "unit": unit,
        "parent_width_pt": width_pt,
        "parent_height_pt": height_pt,
        "crop_norm": [x0, y0, x1, y1],
        "crop_width_pt": crop_w_pt,
        "crop_height_pt": crop_h_pt,
        "rotation_deg": rot,
        "pixel_width": pixel_width,
        "pixel_height": pixel_height,
    }


def derivative_to_parent_page_point(
    transform: dict[str, Any], point: tuple[float, float]
) -> list[float]:
    """Map a derivative coordinate (pixel or pdf_point) back to unrotated parent PDF page points."""
    x, y = float(point[0]), float(point[1])
    rot = int(transform["rotation_deg"]) % 360
    if transform["unit"] == "pixel":
        w = max(1.0, float(transform["pixel_width"]))
        h = max(1.0, float(transform["pixel_height"]))
        u, v = x / w, y / h
    else:
        w_pt = float(transform["crop_width_pt"])
        h_pt = float(transform["crop_height_pt"])
        if rot in (90, 270):
            u, v = x / h_pt, y / w_pt
        else:
            u, v = x / w_pt, y / h_pt

    # Invert clockwise rotation of the normalised crop rectangle (u, v in [0, 1]).
    if rot == 90:
        cu, cv = v, 1.0 - u
    elif rot == 180:
        cu, cv = 1.0 - u, 1.0 - v
    elif rot == 270:
        cu, cv = 1.0 - v, u
    else:
        cu, cv = u, v

    x0, y0, x1, y1 = transform["crop_norm"]
    px = (x0 + cu * (x1 - x0)) * float(transform["parent_width_pt"])
    py = (y0 + cv * (y1 - y0)) * float(transform["parent_height_pt"])
    return [round(px, 4), round(py, 4)]


def _unturned_crop(crop_norm: list[float] | None, turn: int) -> list[float] | None:
    """A crop chosen on the page as it shows, as a crop of the page before its own /Rotate."""
    if crop_norm is None:
        return None
    x0, y0, x1, y1 = crop_norm
    return {
        90: [y0, 1.0 - x1, y1, 1.0 - x0],
        180: [1.0 - x1, 1.0 - y1, 1.0 - x0, 1.0 - y0],
        270: [1.0 - y1, x0, 1.0 - y0, x1],
    }.get(turn % 360, crop_norm)


def create_page_derivative(
    *,
    workspace: Workspace,
    catalogue: ArchiveCatalogue,
    acquisition_id: str,
    page_index: int,
    project_id: str | None = None,
    expected_revision: int | None = None,
    crop_norm: list[float] | None = None,
    rotation_deg: int = 0,
    dpi: int = 150,
    max_pixels: int = 16_000_000,
    timeout_s: int = DERIVATIVE_TIMEOUT_S,
    attach_to_project: bool = False,
    preferred: bool = True,
    dry_run: bool = False,
    policy: ArchivePolicy | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Extract/render one selected page as a traceable derivative without overwriting the parent PDF."""
    if page_index < 1:
        raise ValueError("page_index must be 1-based (>= 1)")
    if rotation_deg % 90 != 0:
        raise ValueError("rotation_deg must be a multiple of 90 (0, 90, 180, 270)")
    if crop_norm is not None:
        if len(crop_norm) != 4 or not all(isinstance(v, (int, float)) for v in crop_norm):
            raise ValueError("crop_norm must contain four normalised [x0, y0, x1, y1] floats")
        x0, y0, x1, y1 = crop_norm
        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise ValueError(
                "crop_norm coordinates must satisfy 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1"
            )

    acq = catalogue.get_acquisition(acquisition_id)
    if acq["encrypted"]:
        raise IntakeError("encrypted_review_required", "Encrypted PDF cannot produce derivatives")
    refuse_unusable(acq, policy, derivative=True)
    if attach_to_project:  # before drawing, which takes seconds
        if not project_id or expected_revision is None:
            raise ValueError("project_id and expected_revision are required to attach")
        if workspace.load(project_id).revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before attaching derivative")
    pdf_path = contained(catalogue.directory, catalogue.directory / acq["staged_relpath"])
    if not pdf_path.is_file():
        raise IntakeError("missing_staged_file", f"Staged PDF missing for {acquisition_id}")
    parent_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    if parent_sha != acq["sha256"]:
        raise IntakeError("parent_hash_mismatch", "Parent PDF hash mismatch; re-stage the source")

    derivative_id = f"drv_{uuid.uuid4().hex[:12]}"
    out_png = contained(catalogue.directory, catalogue.derivatives_dir / f"{derivative_id}.png")

    info = run_pdf_worker(
        pdf_path,
        timeout_s=timeout_s,
        render_pages=[page_index],
        single_output_png=None if dry_run else out_png,
        dpi=dpi,
        max_pixels=max_pixels,
        crop_norm=crop_norm,
        rotation_deg=rotation_deg % 360,
        read_text=False,
        page_timeout_s=timeout_s,
    )
    if not info.get("valid"):
        raise IntakeError(
            info.get("error_code") or "invalid_pdf",
            info.get("error") or "Failed inspecting parent PDF",
        )
    page_info = next((p for p in info.get("pages") or [] if p["page_number"] == page_index), None)
    if page_info is None:
        raise ValueError(
            f"Page {page_index} does not exist in PDF (pages={info.get('page_count')})"
        )

    own_rot = int(page_info.get("rotation_deg", 0))
    total_rot = (own_rot + rotation_deg) % 360
    width_pt = float(page_info.get("width_pt") or 595.0)
    height_pt = float(page_info.get("height_pt") or 842.0)

    preview = page_info.get("preview") or {}
    warnings: list[str] = []
    if not dry_run and not preview.get("rendered") and info.get("renderer_available"):
        raise IntakeError(
            "render_failed",
            f"Page {page_index} could not be drawn ({preview.get('reason') or 'not_drawn'}); "
            "nothing was attached",
        )
    if not dry_run and preview.get("rendered") and out_png.is_file():
        deriv_path = out_png
        deriv_relpath = str(out_png.resolve().relative_to(catalogue.directory.resolve()))
        deriv_sha = hashlib.sha256(out_png.read_bytes()).hexdigest()
        pixel_w = int(preview["width_px"])
        pixel_h = int(preview["height_px"])
        renderer_version = str(preview.get("renderer_version", f"pdftoppm@dpi{dpi}"))
        unit = "pixel"
    else:
        # Renderer absent (or dry run): preserve parent vector PDF cleanly as pdf_point reference.
        out_png.unlink(missing_ok=True)
        deriv_path = pdf_path
        deriv_relpath = acq["staged_relpath"]
        deriv_sha = parent_sha
        pixel_w = round(width_pt)
        pixel_h = round(height_pt)
        renderer_version = "pdf_point_vector_passthrough"
        unit = "pdf_point"
        if not info.get("renderer_available"):
            warnings.append(
                f"The whole PDF stands in for page {page_index}, which needs poppler "
                "(`brew install poppler`) to be taken out."
            )

    transform = _page_transform_matrix(
        width_pt=width_pt,
        height_pt=height_pt,
        pixel_width=pixel_w,
        pixel_height=pixel_h,
        crop_norm=_unturned_crop(crop_norm, own_rot),
        rotation_deg=total_rot,
        unit=unit,
    )

    if dry_run:
        preview_attach = None
        if attach_to_project:
            preview_attach = workspace.import_reference(
                project_id,
                deriv_path,
                "plan",
                note=note or f"Selected page {page_index} from {acquisition_id}",
                expected_revision=expected_revision,
                dry_run=True,
            )
        return {
            "dry_run": True,
            "valid": True,
            "acquisition_id": acquisition_id,
            "parent_sha256": parent_sha,
            "page_index": page_index,
            "rotation_deg": total_rot,
            "crop": crop_norm,
            "renderer_version": renderer_version,
            "pixel_size": [pixel_w, pixel_h],
            "transform": transform,
            "attach_preview": preview_attach,
            "warnings": warnings,
        }

    ref_id = None
    project_revision = None
    if attach_to_project:
        attach_note = note or (
            f"Archive page derivative {derivative_id} (acquisition={acquisition_id}, "
            f"parent_sha256={parent_sha[:12]}, page={page_index}, rot={total_rot}deg)"
        )
        try:
            updated = workspace.import_reference(
                project_id,
                deriv_path,
                "plan",
                note=attach_note,
                expected_revision=expected_revision,
                dry_run=False,
            )
        except BaseException:
            out_png.unlink(missing_ok=True)  # not recorded anywhere yet
            raise
        ref = next(r for r in updated.references if r.sha256 == deriv_sha)
        ref_id = ref.id
        project_revision = updated.revision

    now = _now_utc()
    with catalogue.write_transaction() as conn:
        if preferred:
            # Mark prior preferred derivative as superseded without deleting it!
            conn.execute(
                """
                UPDATE page_derivatives
                SET preferred = 0, superseded_by = ?
                WHERE acquisition_id = ? AND preferred = 1
                """,
                (derivative_id, acquisition_id),
            )
        conn.execute(
            """
            INSERT INTO page_derivatives (
                derivative_id, acquisition_id, parent_sha256, parent_reference_id,
                page_index, crop_json, rotation_deg, renderer_version,
                pixel_width, pixel_height, transform_json, derivative_sha256,
                derivative_relpath, project_id, reference_id, calibration_json,
                calibration_status, auto_tracing_enabled, preferred, superseded_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'uncalibrated', 0, ?, NULL, ?)
            """,
            (
                derivative_id,
                acquisition_id,
                parent_sha,
                acq.get("reference_id"),
                page_index,
                json.dumps(crop_norm) if crop_norm is not None else None,
                total_rot,
                renderer_version,
                pixel_w,
                pixel_h,
                json.dumps(transform),
                deriv_sha,
                deriv_relpath,
                project_id,
                ref_id,
                1 if preferred else 0,
                now,
            ),
        )
        if preferred:
            conn.execute(
                "UPDATE page_reviews SET preferred = CASE WHEN page_number = ? THEN 1 ELSE 0 END WHERE acquisition_id = ?",
                (page_index, acquisition_id),
            )

    return {
        "dry_run": False,
        "valid": True,
        "derivative_id": derivative_id,
        "acquisition_id": acquisition_id,
        "parent_sha256": parent_sha,
        "parent_reference_id": acq.get("reference_id"),
        "page_index": page_index,
        "crop": crop_norm,
        "rotation_deg": total_rot,
        "renderer_version": renderer_version,
        "pixel_size": [pixel_w, pixel_h],
        "transform": transform,
        "derivative_sha256": deriv_sha,
        "derivative_relpath": deriv_relpath,
        "project_id": project_id,
        "project_revision": project_revision,
        "reference_id": ref_id,
        "preferred": preferred,
        "warnings": warnings,
    }


def get_derivative(catalogue: ArchiveCatalogue, derivative_id: str) -> dict[str, Any]:
    safe_entity_id(derivative_id, "derivative_id")
    with catalogue.read_connection() as conn:
        row = conn.execute(
            "SELECT * FROM page_derivatives WHERE derivative_id = ?", (derivative_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown page derivative ID: {derivative_id}")
        d = dict(row)
        d["crop"] = json.loads(d.pop("crop_json")) if d.get("crop_json") else None
        d["transform"] = json.loads(d.pop("transform_json"))
        d["calibration"] = (
            json.loads(d.pop("calibration_json")) if d.get("calibration_json") else None
        )
        d["auto_tracing_enabled"] = bool(d["auto_tracing_enabled"])
        d["preferred"] = bool(d["preferred"])
        return d


def verify_derivative(catalogue: ArchiveCatalogue, derivative_id: str) -> dict[str, Any]:
    """Verify derivative bytes AND parent PDF hash; parent changes invalidate the derivative."""
    deriv = get_derivative(catalogue, derivative_id)
    acq = catalogue.get_acquisition(deriv["acquisition_id"])
    parent_path = contained(catalogue.directory, catalogue.directory / acq["staged_relpath"])
    deriv_path = contained(catalogue.directory, catalogue.directory / deriv["derivative_relpath"])

    issues: list[str] = []
    if not parent_path.is_file():
        issues.append("parent_pdf_missing")
    else:
        current_parent_sha = hashlib.sha256(parent_path.read_bytes()).hexdigest()
        if current_parent_sha != deriv["parent_sha256"]:
            issues.append("parent_hash_mismatch")

    if not deriv_path.is_file():
        issues.append("derivative_file_missing")
    else:
        current_deriv_sha = hashlib.sha256(deriv_path.read_bytes()).hexdigest()
        if current_deriv_sha != deriv["derivative_sha256"]:
            issues.append("derivative_hash_mismatch")

    valid = not issues
    if not valid and deriv["auto_tracing_enabled"]:
        with catalogue.write_transaction() as conn:
            conn.execute(
                """
                UPDATE page_derivatives
                SET calibration_status = 'invalidated', auto_tracing_enabled = 0
                WHERE derivative_id = ?
                """,
                (derivative_id,),
            )
    return {
        "derivative_id": derivative_id,
        "valid": valid,
        "invalidated": not valid,
        "issues": issues,
        "parent_sha256": deriv["parent_sha256"],
        "derivative_sha256": deriv["derivative_sha256"],
        "auto_tracing_enabled": bool(valid and deriv["auto_tracing_enabled"]),
        "manual_inspection_available": deriv_path.is_file(),
    }


def calibrate_page_derivative(
    *,
    workspace: Workspace,
    catalogue: ArchiveCatalogue,
    derivative_id: str,
    start: tuple[float, float],
    end: tuple[float, float],
    distance_mm: float,
    unit: str | None = None,
    check_start: tuple[float, float] | None = None,
    check_end: tuple[float, float] | None = None,
    check_distance_mm: float | None = None,
    max_residual_pct: float = 2.0,
    expected_revision: int | None = None,
    note: str = "",
    dry_run: bool = False,
    policy: ArchivePolicy | None = None,
) -> dict[str, Any]:
    """Calibrate one page derivative with optional orthogonal check span and residual gating."""
    parent = catalogue.get_acquisition(get_derivative(catalogue, derivative_id)["acquisition_id"])
    refuse_unusable(parent, policy, derivative=True)
    verification = verify_derivative(catalogue, derivative_id)
    if not verification["valid"]:
        raise IntakeError(
            "derivative_invalidated",
            f"Derivative {derivative_id} invalidated ({', '.join(verification['issues'])}); regenerate before calibrating",
        )
    deriv = get_derivative(catalogue, derivative_id)
    deriv_unit = unit or deriv["transform"]["unit"]
    if deriv_unit not in ("pixel", "pdf_point"):
        raise ValueError("Calibration unit must be 'pixel' or 'pdf_point'")
    if distance_mm <= 0 or not math.isfinite(distance_mm):
        raise ValueError("distance_mm must be a positive finite number")
    primary_span = math.dist(start, end)
    if primary_span < 1e-6:
        raise ValueError("Primary calibration points must be distinct")

    primary_mm_per_unit = distance_mm / primary_span
    check_report: dict[str, Any] | None = None
    warnings: list[str] = []

    if check_start is not None or check_end is not None or check_distance_mm is not None:
        if check_start is None or check_end is None or check_distance_mm is None:
            raise ValueError(
                "Supply check_start, check_end and check_distance_mm together for the second span"
            )
        if check_distance_mm <= 0 or not math.isfinite(check_distance_mm):
            raise ValueError("check_distance_mm must be positive")
        check_span = math.dist(check_start, check_end)
        if check_span < 1e-6:
            raise ValueError("Check span points must be distinct")

        measured_check_mm = check_span * primary_mm_per_unit
        residual_mm = measured_check_mm - check_distance_mm
        residual_pct = abs(residual_mm) / check_distance_mm * 100.0

        v1 = (end[0] - start[0], end[1] - start[1])
        v2 = (check_end[0] - check_start[0], check_end[1] - check_start[1])
        cos_theta = max(
            -1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (primary_span * check_span))
        )
        angle_deg = math.degrees(math.acos(abs(cos_theta)))
        independent_axis = angle_deg >= 25.0
        if not independent_axis:
            warnings.append(
                f"Check span is nearly parallel ({angle_deg:.1f} deg); prefer an independent axis."
            )

        check_report = {
            "start": list(check_start),
            "end": list(check_end),
            "known_distance_mm": check_distance_mm,
            "measured_distance_mm": round(measured_check_mm, 3),
            "residual_mm": round(residual_mm, 3),
            "residual_pct": round(residual_pct, 3),
            "check_mm_per_unit": check_distance_mm / check_span,
            "axes_angle_deg": round(angle_deg, 2),
            "independent_axis": independent_axis,
            "units": "mm",
        }
        if residual_pct <= max_residual_pct:
            calibration_status = "verified"
            auto_tracing = True
        else:
            calibration_status = "inconsistent"
            auto_tracing = False
            warnings.append(
                f"Scale check residual {residual_pct:.2f}% ({residual_mm:+.1f} mm) exceeds "
                f"{max_residual_pct:.1f}% tolerance; automatic tracing disabled for this view."
            )
    else:
        calibration_status = "single_span_unverified"
        auto_tracing = False
        warnings.append(
            "Single-span calibration only: verify a second independent dimension before enabling automatic tracing."
        )

    # Page number on the stored Calibration object: 1 for extracted single-page PNG, else parent page_index.
    cal_page = 1 if deriv["transform"]["unit"] == "pixel" else int(deriv["page_index"])
    cal_note = note or (
        f"Derivative {derivative_id} (page {deriv['page_index']}, status={calibration_status})"
    )
    calibration_obj = Calibration(
        start=start,
        end=end,
        distance_mm=distance_mm,
        unit=deriv_unit,
        page=cal_page,
        note=cal_note,
    )

    payload = {
        "primary": calibration_obj.model_dump(mode="json"),
        "mm_per_unit": primary_mm_per_unit,
        "page_index": int(deriv["page_index"]),
        "check_span": check_report,
        "calibration_status": calibration_status,
        "auto_tracing_enabled": auto_tracing,
        "manual_inspection_available": True,
        "printed_scale_verified": False,
        "warnings": warnings,
    }

    if dry_run:
        return {
            "dry_run": True,
            "derivative_id": derivative_id,
            **payload,
        }

    project_revision = None
    if deriv.get("project_id") and deriv.get("reference_id"):
        if expected_revision is None:
            raise ValueError(
                "expected_revision is required when derivative is attached to a project"
            )
        project = workspace.load(deriv["project_id"])
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before calibrating")
        ref = next((r for r in project.references if r.id == deriv["reference_id"]), None)
        if ref is None:
            raise ValueError(f"Reference {deriv['reference_id']} not found in project")
        ref.calibration = calibration_obj
        saved = workspace.save(project, expected_revision)
        project_revision = saved.revision

    with catalogue.write_transaction() as conn:
        conn.execute(
            """
            UPDATE page_derivatives
            SET calibration_json = ?,
                calibration_status = ?,
                auto_tracing_enabled = ?
            WHERE derivative_id = ?
            """,
            (json.dumps(payload), calibration_status, 1 if auto_tracing else 0, derivative_id),
        )

    return {
        "dry_run": False,
        "derivative_id": derivative_id,
        "project_id": deriv.get("project_id"),
        "reference_id": deriv.get("reference_id"),
        "project_revision": project_revision,
        **payload,
    }
