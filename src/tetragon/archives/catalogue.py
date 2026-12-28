"""Workspace-local SQLite archive catalogue for properties, cases, documents, acquisitions and pages."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tetragon.archives.policy import municipality_key, sanitize_landing_url
from tetragon.storage import contained

SCHEMA_VERSION = 1

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial_archive_catalogue",
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS properties (
            property_id TEXT PRIMARY KEY,
            municipality TEXT NOT NULL,
            cadastral_id TEXT,
            bfe_number TEXT,
            address_summary TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS archive_cases (
            case_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            municipality TEXT NOT NULL,
            external_case_id TEXT NOT NULL DEFAULT '',
            property_id TEXT,
            title TEXT NOT NULL DEFAULT '',
            case_date TEXT,
            case_kind TEXT NOT NULL DEFAULT 'unknown',
            landing_url TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            FOREIGN KEY (property_id) REFERENCES properties(property_id) ON DELETE SET NULL
        );

        CREATE INDEX IF NOT EXISTS idx_cases_muni_ext
            ON archive_cases(municipality, provider, external_case_id);

        CREATE TABLE IF NOT EXISTS archive_documents (
            document_id TEXT PRIMARY KEY,
            case_id TEXT NOT NULL,
            external_document_id TEXT NOT NULL DEFAULT '',
            displayed_title TEXT NOT NULL DEFAULT '',
            document_date TEXT,
            provider_version TEXT NOT NULL DEFAULT '',
            locked INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (case_id) REFERENCES archive_cases(case_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_docs_case ON archive_documents(case_id);

        CREATE TABLE IF NOT EXISTS acquisitions (
            acquisition_id TEXT PRIMARY KEY,
            document_id TEXT NOT NULL,
            case_id TEXT NOT NULL,
            provider TEXT NOT NULL,
            municipality TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            byte_count INTEGER NOT NULL,
            staged_relpath TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            safe_filename TEXT NOT NULL,
            retrieved_at TEXT NOT NULL,
            review_status TEXT NOT NULL DEFAULT 'staged',
            reuse_scope TEXT NOT NULL DEFAULT 'project_internal',
            retention_status TEXT NOT NULL DEFAULT 'active',
            project_id TEXT,
            reference_id TEXT,
            page_count INTEGER,
            encrypted INTEGER NOT NULL DEFAULT 0,
            security_warnings_json TEXT NOT NULL DEFAULT '[]',
            notes TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (document_id) REFERENCES archive_documents(document_id) ON DELETE CASCADE,
            FOREIGN KEY (case_id) REFERENCES archive_cases(case_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_acq_sha ON acquisitions(sha256);
        CREATE INDEX IF NOT EXISTS idx_acq_proj_sha ON acquisitions(project_id, sha256);
        CREATE INDEX IF NOT EXISTS idx_acq_case ON acquisitions(case_id);

        CREATE TABLE IF NOT EXISTS building_links (
            link_id TEXT PRIMARY KEY,
            building_id TEXT NOT NULL,
            property_id TEXT,
            case_id TEXT NOT NULL,
            document_id TEXT,
            acquisition_id TEXT,
            match_reason TEXT NOT NULL,
            match_confidence TEXT NOT NULL DEFAULT 'unverified',
            reviewer_decision TEXT NOT NULL DEFAULT 'pending',
            reviewed_at TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (property_id) REFERENCES properties(property_id) ON DELETE SET NULL,
            FOREIGN KEY (case_id) REFERENCES archive_cases(case_id) ON DELETE CASCADE,
            FOREIGN KEY (document_id) REFERENCES archive_documents(document_id) ON DELETE CASCADE,
            FOREIGN KEY (acquisition_id) REFERENCES acquisitions(acquisition_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_links_building ON building_links(building_id);
        CREATE INDEX IF NOT EXISTS idx_links_case ON building_links(case_id);
        CREATE INDEX IF NOT EXISTS idx_links_acq ON building_links(acquisition_id);

        CREATE TABLE IF NOT EXISTS page_reviews (
            review_id TEXT PRIMARY KEY,
            acquisition_id TEXT NOT NULL,
            page_number INTEGER NOT NULL,
            labels_json TEXT NOT NULL DEFAULT '[]',
            primary_label TEXT NOT NULL DEFAULT 'unknown',
            is_correspondence INTEGER NOT NULL DEFAULT 0,
            review_tray INTEGER NOT NULL DEFAULT 0,
            drawing_number TEXT,
            revision TEXT,
            drawing_date TEXT,
            scale_text TEXT,
            matching_phrases_json TEXT NOT NULL DEFAULT '[]',
            confidence REAL NOT NULL DEFAULT 0.0,
            status_value TEXT NOT NULL DEFAULT 'unverified',
            status_evidence TEXT NOT NULL DEFAULT '',
            text_excerpt TEXT NOT NULL DEFAULT '',
            ocr_used INTEGER NOT NULL DEFAULT 0,
            preview_relpath TEXT,
            width_px INTEGER,
            height_px INTEGER,
            preferred INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (acquisition_id, page_number),
            FOREIGN KEY (acquisition_id) REFERENCES acquisitions(acquisition_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS page_derivatives (
            derivative_id TEXT PRIMARY KEY,
            acquisition_id TEXT NOT NULL,
            parent_sha256 TEXT NOT NULL,
            parent_reference_id TEXT,
            page_index INTEGER NOT NULL,
            crop_json TEXT,
            rotation_deg INTEGER NOT NULL DEFAULT 0,
            renderer_version TEXT NOT NULL,
            pixel_width INTEGER NOT NULL,
            pixel_height INTEGER NOT NULL,
            transform_json TEXT NOT NULL,
            derivative_sha256 TEXT NOT NULL,
            derivative_relpath TEXT NOT NULL,
            project_id TEXT,
            reference_id TEXT,
            calibration_json TEXT,
            calibration_status TEXT NOT NULL DEFAULT 'uncalibrated',
            auto_tracing_enabled INTEGER NOT NULL DEFAULT 0,
            preferred INTEGER NOT NULL DEFAULT 0,
            superseded_by TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (acquisition_id) REFERENCES acquisitions(acquisition_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_deriv_acq ON page_derivatives(acquisition_id, page_index);
        CREATE INDEX IF NOT EXISTS idx_deriv_proj_ref ON page_derivatives(project_id, reference_id);

        CREATE TABLE IF NOT EXISTS archive_jobs (
            job_id TEXT PRIMARY KEY,
            dedupe_key TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL,
            municipality TEXT NOT NULL,
            building_id TEXT NOT NULL,
            case_id TEXT NOT NULL DEFAULT '',
            document_id TEXT NOT NULL DEFAULT '',
            provider_version TEXT NOT NULL DEFAULT '',
            acquisition_id TEXT,
            project_id TEXT,
            reference_id TEXT,
            state TEXT NOT NULL DEFAULT 'queued',
            reason TEXT NOT NULL DEFAULT '',
            next_action TEXT NOT NULL DEFAULT '',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            retry_after_utc TEXT,
            sha256 TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_jobs_state ON archive_jobs(state, provider, municipality);
        CREATE INDEX IF NOT EXISTS idx_jobs_building ON archive_jobs(building_id);

        CREATE TABLE IF NOT EXISTS provider_test_records (
            record_id TEXT PRIMARY KEY,
            tested_at TEXT NOT NULL,
            municipality TEXT NOT NULL,
            provider TEXT NOT NULL,
            public_route TEXT NOT NULL,
            permitted_mode TEXT NOT NULL,
            signin_type TEXT NOT NULL,
            address_resolution TEXT NOT NULL,
            download_action TEXT NOT NULL,
            delivered_kind TEXT NOT NULL,
            limits_shown TEXT NOT NULL DEFAULT '',
            failure_category TEXT NOT NULL DEFAULT '',
            sanitised_notes TEXT NOT NULL DEFAULT '',
            is_live INTEGER NOT NULL DEFAULT 0
        );
        """,
    ),
]

SAFE_ENTITY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def safe_entity_id(value: str, label: str = "ID") -> str:
    if not isinstance(value, str) or not SAFE_ENTITY_ID_RE.fullmatch(value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _now_utc() -> str:
    return datetime.now(UTC).isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class ArchiveCatalogue:
    """Single-writer workspace-local SQLite catalogue for municipal archive records."""

    _thread_locks: dict[Path, threading.RLock] = {}
    _thread_locks_guard = threading.Lock()

    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root.expanduser().resolve()
        self.directory = contained(self.workspace_root, self.workspace_root / "archives")
        self.staging_dir = contained(self.workspace_root, self.directory / "staging")
        self.previews_dir = contained(self.workspace_root, self.directory / "previews")
        self.derivatives_dir = contained(self.workspace_root, self.directory / "derivatives")
        self.db_path = contained(self.workspace_root, self.directory / "catalogue.sqlite3")
        self.lock_path = contained(self.workspace_root, self.directory / ".catalogue.lock")
        for d in (self.directory, self.staging_dir, self.previews_dir, self.derivatives_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._ensure_migrated()

    @classmethod
    def _thread_lock_for(cls, path: Path) -> threading.RLock:
        with cls._thread_locks_guard:
            lock = cls._thread_locks.get(path)
            if lock is None:
                lock = threading.RLock()
                cls._thread_locks[path] = lock
            return lock

    @contextmanager
    def _write_lock(self):
        tlock = self._thread_lock_for(self.lock_path)
        with tlock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with self.lock_path.open("a") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @contextmanager
    def write_transaction(self):
        with self._write_lock():
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    @contextmanager
    def read_connection(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _ensure_migrated(self) -> None:
        with self.write_transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            applied = {
                row["version"] for row in conn.execute("SELECT version FROM schema_migrations")
            }
            for version, name, sql in MIGRATIONS:
                if version in applied:
                    continue
                for stmt in sql.split(";"):
                    cleaned = stmt.strip()
                    if cleaned:
                        conn.execute(cleaned)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, _now_utc()),
                )

    def schema_version(self) -> int:
        with self.read_connection() as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"]) if row and row["v"] is not None else 0

    def backup(self, dest: Path) -> Path:
        target = dest.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._write_lock():
            src = self._connect()
            fd, temp_name = tempfile.mkstemp(prefix=".cat-backup-", dir=target.parent)
            os.close(fd)
            dst = sqlite3.connect(temp_name)
            try:
                src.backup(dst)
                dst.close()
                os.replace(temp_name, target)
            finally:
                src.close()
                Path(temp_name).unlink(missing_ok=True)
        return target

    def restore(self, backup_path: Path) -> None:
        source = backup_path.expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Catalogue backup not found: {source}")
        check = sqlite3.connect(source)
        try:
            res = check.execute("PRAGMA integrity_check").fetchone()
            if not res or res[0] != "ok":
                raise ValueError("Catalogue backup failed SQLite integrity check")
            tables = {r[0] for r in check.execute("SELECT name FROM sqlite_master")}
            if not {"schema_migrations", "archive_cases", "acquisitions"} <= tables:
                raise ValueError(f"{source.name} is not an archive catalogue backup")
        finally:
            check.close()
        with self._write_lock():
            fd, temp_name = tempfile.mkstemp(prefix=".cat-restore-", dir=self.directory)
            os.close(fd)
            try:
                shutil.copyfile(source, temp_name)
                os.replace(temp_name, self.db_path)
                for suffix in ("-wal", "-shm"):
                    Path(str(self.db_path) + suffix).unlink(missing_ok=True)
            finally:
                Path(temp_name).unlink(missing_ok=True)
        self._ensure_migrated()

    def upsert_property(
        self,
        *,
        municipality: str,
        cadastral_id: str | None = None,
        bfe_number: str | None = None,
        address_summary: str = "",
        property_id: str | None = None,
    ) -> dict[str, Any]:
        pid = safe_entity_id(property_id, "property_id") if property_id else _new_id("prop")
        now = _now_utc()
        with self.write_transaction() as conn:
            if property_id is None and (cadastral_id or bfe_number):
                row = conn.execute(
                    """
                    SELECT * FROM properties
                    WHERE municipality = ?
                      AND ((? IS NOT NULL AND cadastral_id = ?) OR (? IS NOT NULL AND bfe_number = ?))
                    LIMIT 1
                    """,
                    (municipality, cadastral_id, cadastral_id, bfe_number, bfe_number),
                ).fetchone()
                if row is not None:
                    return dict(row)
            conn.execute(
                """
                INSERT OR REPLACE INTO properties (
                    property_id, municipality, cadastral_id, bfe_number, address_summary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (pid, municipality, cadastral_id, bfe_number, address_summary, now),
            )
            return dict(
                conn.execute("SELECT * FROM properties WHERE property_id = ?", (pid,)).fetchone()
            )

    def upsert_case(
        self,
        *,
        provider: str,
        municipality: str,
        external_case_id: str = "",
        property_id: str | None = None,
        title: str = "",
        case_date: str | None = None,
        case_kind: str = "unknown",
        landing_url: str | None = None,
        status: str = "open",
        case_id: str | None = None,
    ) -> dict[str, Any]:
        clean_url = sanitize_landing_url(landing_url)
        now = _now_utc()
        with self.write_transaction() as conn:
            if case_id is None and external_case_id:
                existing = conn.execute(
                    """
                    SELECT * FROM archive_cases
                    WHERE provider = ? AND municipality = ? AND external_case_id = ?
                    LIMIT 1
                    """,
                    (provider, municipality, external_case_id),
                ).fetchone()
                if existing is not None:
                    return dict(existing)
            cid = safe_entity_id(case_id, "case_id") if case_id else _new_id("case")
            conn.execute(
                """
                INSERT OR REPLACE INTO archive_cases (
                    case_id, provider, municipality, external_case_id, property_id,
                    title, case_date, case_kind, landing_url, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    provider,
                    municipality,
                    external_case_id,
                    property_id,
                    title,
                    case_date,
                    case_kind,
                    clean_url,
                    status,
                    now,
                ),
            )
            return dict(
                conn.execute("SELECT * FROM archive_cases WHERE case_id = ?", (cid,)).fetchone()
            )

    def upsert_document(
        self,
        *,
        case_id: str,
        external_document_id: str = "",
        displayed_title: str = "",
        document_date: str | None = None,
        provider_version: str = "",
        locked: bool = False,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        safe_entity_id(case_id, "case_id")
        now = _now_utc()
        with self.write_transaction() as conn:
            if document_id is None and external_document_id:
                existing = conn.execute(
                    """
                    SELECT * FROM archive_documents
                    WHERE case_id = ? AND external_document_id = ?
                    LIMIT 1
                    """,
                    (case_id, external_document_id),
                ).fetchone()
                if existing is not None:
                    return dict(existing)
            did = safe_entity_id(document_id, "document_id") if document_id else _new_id("doc")
            conn.execute(
                """
                INSERT OR REPLACE INTO archive_documents (
                    document_id, case_id, external_document_id, displayed_title,
                    document_date, provider_version, locked, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    case_id,
                    external_document_id,
                    displayed_title,
                    document_date,
                    provider_version,
                    1 if locked else 0,
                    now,
                ),
            )
            row = dict(
                conn.execute(
                    "SELECT * FROM archive_documents WHERE document_id = ?", (did,)
                ).fetchone()
            )
            row["locked"] = bool(row["locked"])
            return row

    def record_acquisition(
        self,
        *,
        document_id: str,
        case_id: str,
        provider: str,
        municipality: str,
        sha256: str,
        byte_count: int,
        staged_relpath: str,
        original_filename: str,
        safe_filename: str,
        review_status: str = "staged",
        reuse_scope: str = "project_internal",
        retention_status: str = "active",
        project_id: str | None = None,
        reference_id: str | None = None,
        page_count: int | None = None,
        encrypted: bool = False,
        security_warnings: list[str] | None = None,
        notes: str = "",
        acquisition_id: str | None = None,
    ) -> dict[str, Any]:
        """Record a provenance-bearing acquisition; preserves distinct records across cases even on identical bytes."""
        aid = safe_entity_id(acquisition_id, "acquisition_id") if acquisition_id else _new_id("acq")
        now = _now_utc()
        with self.write_transaction() as conn:
            conn.execute(
                """
                INSERT INTO acquisitions (
                    acquisition_id, document_id, case_id, provider, municipality,
                    sha256, byte_count, staged_relpath, original_filename, safe_filename,
                    retrieved_at, review_status, reuse_scope, retention_status,
                    project_id, reference_id, page_count, encrypted, security_warnings_json, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    document_id,
                    case_id,
                    provider,
                    municipality,
                    sha256,
                    int(byte_count),
                    staged_relpath,
                    original_filename,
                    safe_filename,
                    now,
                    review_status,
                    reuse_scope,
                    retention_status,
                    project_id,
                    reference_id,
                    page_count,
                    1 if encrypted else 0,
                    json.dumps(list(security_warnings or [])),
                    notes,
                ),
            )
            return self._hydrate_acquisition(
                conn.execute(
                    "SELECT * FROM acquisitions WHERE acquisition_id = ?", (aid,)
                ).fetchone()
            )

    def _hydrate_acquisition(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["encrypted"] = bool(d["encrypted"])
        d["security_warnings"] = json.loads(d.pop("security_warnings_json", "[]"))
        return d

    def get_acquisition(self, acquisition_id: str) -> dict[str, Any]:
        safe_entity_id(acquisition_id, "acquisition_id")
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM acquisitions WHERE acquisition_id = ?", (acquisition_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown acquisition ID: {acquisition_id}")
            return self._hydrate_acquisition(row)

    def update_acquisition(
        self,
        acquisition_id: str,
        *,
        review_status: str | None = None,
        retention_status: str | None = None,
        project_id: str | None = None,
        reference_id: str | None = None,
        page_count: int | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        safe_entity_id(acquisition_id, "acquisition_id")
        updates: list[str] = []
        params: list[Any] = []
        for col, val in (
            ("review_status", review_status),
            ("retention_status", retention_status),
            ("project_id", project_id),
            ("reference_id", reference_id),
            ("page_count", page_count),
            ("notes", notes),
        ):
            if val is not None:
                updates.append(f"{col} = ?")
                params.append(val)
        if not updates:
            return self.get_acquisition(acquisition_id)
        params.append(acquisition_id)
        with self.write_transaction() as conn:
            conn.execute(
                f"UPDATE acquisitions SET {', '.join(updates)} WHERE acquisition_id = ?",
                params,
            )
            row = conn.execute(
                "SELECT * FROM acquisitions WHERE acquisition_id = ?", (acquisition_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown acquisition ID: {acquisition_id}")
            return self._hydrate_acquisition(row)

    def find_acquisitions_by_hash(
        self, sha256: str, *, project_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self.read_connection() as conn:
            if project_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM acquisitions
                    WHERE sha256 = ? AND (project_id = ? OR project_id IS NULL)
                    ORDER BY retrieved_at, acquisition_id
                    """,
                    (sha256, project_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM acquisitions WHERE sha256 = ? ORDER BY retrieved_at, acquisition_id",
                    (sha256,),
                ).fetchall()
            return [self._hydrate_acquisition(r) for r in rows]

    def link_building(
        self,
        *,
        building_id: str,
        case_id: str,
        match_reason: str,
        match_confidence: str = "confirmed",
        reviewer_decision: str = "accepted",
        property_id: str | None = None,
        document_id: str | None = None,
        acquisition_id: str | None = None,
    ) -> dict[str, Any]:
        now = _now_utc()
        reviewed_at = now if reviewer_decision != "pending" else None
        with self.write_transaction() as conn:
            existing = conn.execute(
                """
                SELECT * FROM building_links
                WHERE building_id = ? AND case_id = ?
                  AND COALESCE(document_id, '') = COALESCE(?, '')
                  AND COALESCE(acquisition_id, '') = COALESCE(?, '')
                LIMIT 1
                """,
                (building_id, case_id, document_id, acquisition_id),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    """
                    UPDATE building_links
                    SET match_reason = ?, match_confidence = ?,
                        reviewer_decision = ?, reviewed_at = COALESCE(?, reviewed_at)
                    WHERE link_id = ?
                    """,
                    (
                        match_reason,
                        match_confidence,
                        reviewer_decision,
                        reviewed_at,
                        existing["link_id"],
                    ),
                )
                return dict(
                    conn.execute(
                        "SELECT * FROM building_links WHERE link_id = ?", (existing["link_id"],)
                    ).fetchone()
                )
            lid = _new_id("lnk")
            conn.execute(
                """
                INSERT INTO building_links (
                    link_id, building_id, property_id, case_id, document_id,
                    acquisition_id, match_reason, match_confidence, reviewer_decision,
                    reviewed_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    building_id,
                    property_id,
                    case_id,
                    document_id,
                    acquisition_id,
                    match_reason,
                    match_confidence,
                    reviewer_decision,
                    reviewed_at,
                    now,
                ),
            )
            return dict(
                conn.execute("SELECT * FROM building_links WHERE link_id = ?", (lid,)).fetchone()
            )

    def list_candidates(
        self,
        *,
        building_id: str | None = None,
        case_id: str | None = None,
        project_id: str | None = None,
        municipality: str | None = None,
        limit: int = 25,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Bounded paginated read of local archive candidates (cases, documents, acquisitions)."""
        limit = max(1, min(int(limit), 100))
        offset = 0
        if cursor is not None:
            if not isinstance(cursor, str) or not cursor.isdigit():
                raise ValueError("Invalid pagination cursor")
            offset = int(cursor)
        clauses: list[str] = []
        params: list[Any] = []
        if building_id:
            clauses.append(
                "EXISTS (SELECT 1 FROM building_links bl WHERE bl.acquisition_id = a.acquisition_id AND bl.building_id = ?)"
            )
            params.append(building_id)
        if case_id:
            clauses.append("a.case_id = ?")
            params.append(case_id)
        if project_id:
            clauses.append("a.project_id = ?")
            params.append(project_id)
        if municipality:
            # Rows from before codes were normalised hold "101" for "0101".
            code = municipality_key(municipality)
            clauses.append("a.municipality IN (?, ?)")
            params += [code, code.lstrip("0")]
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.read_connection() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS c FROM acquisitions a {where_sql}", params
            ).fetchone()["c"]
            rows = conn.execute(
                f"""
                SELECT a.*,
                       c.external_case_id, c.title AS case_title, c.case_date, c.case_kind,
                       c.landing_url,
                       d.external_document_id, d.displayed_title, d.document_date,
                       d.provider_version, d.locked
                FROM acquisitions a
                JOIN archive_cases c ON c.case_id = a.case_id
                JOIN archive_documents d ON d.document_id = a.document_id
                {where_sql}
                ORDER BY a.retrieved_at DESC, a.acquisition_id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                d["encrypted"] = bool(d["encrypted"])
                d["locked"] = bool(d["locked"])
                d["security_warnings"] = json.loads(d.pop("security_warnings_json", "[]"))
                links = [
                    dict(lnk)
                    for lnk in conn.execute(
                        """
                        SELECT link_id, building_id, property_id, match_reason,
                               match_confidence, reviewer_decision, reviewed_at
                        FROM building_links
                        WHERE acquisition_id = ?
                        ORDER BY building_id
                        """,
                        (d["acquisition_id"],),
                    )
                ]
                d["building_links"] = links
                items.append(d)
        next_cursor = str(offset + limit) if offset + limit < total else None
        return {
            "total": total,
            "candidates": items,
            "next_cursor": next_cursor,
        }

    def lineage_for_reference(
        self, project_id: str, reference_id: str, sha256: str
    ) -> dict[str, Any]:
        """Return archive acquisition and page-derivative lineage for a project reference."""
        with self.read_connection() as conn:
            acqs = conn.execute(
                """
                SELECT a.acquisition_id, a.provider, a.municipality, a.case_id, a.document_id,
                       a.sha256, a.byte_count, a.retrieved_at, a.review_status,
                       a.reuse_scope, a.retention_status, a.page_count, a.encrypted,
                       a.security_warnings_json,
                       c.external_case_id, c.title AS case_title, c.case_date, c.case_kind,
                       c.landing_url,
                       d.external_document_id, d.displayed_title, d.document_date
                FROM acquisitions a
                JOIN archive_cases c ON c.case_id = a.case_id
                JOIN archive_documents d ON d.document_id = a.document_id
                WHERE (a.project_id = ? AND a.reference_id = ?) OR a.sha256 = ?
                ORDER BY a.retrieved_at, a.acquisition_id
                """,
                (project_id, reference_id, sha256),
            ).fetchall()
            acq_list = []
            for r in acqs:
                item = dict(r)
                item["encrypted"] = bool(item["encrypted"])
                item["security_warnings"] = json.loads(item.pop("security_warnings_json", "[]"))
                item["building_links"] = [
                    dict(lnk)
                    for lnk in conn.execute(
                        """
                        SELECT building_id, match_reason, match_confidence, reviewer_decision
                        FROM building_links
                        WHERE acquisition_id = ?
                        ORDER BY building_id
                        """,
                        (item["acquisition_id"],),
                    )
                ]
                acq_list.append(item)

            derivs = conn.execute(
                """
                SELECT * FROM page_derivatives
                WHERE (project_id = ? AND reference_id = ?)
                   OR derivative_sha256 = ?
                   OR parent_sha256 = ?
                ORDER BY created_at, derivative_id
                """,
                (project_id, reference_id, sha256, sha256),
            ).fetchall()
            deriv_list = []
            for r in derivs:
                d = dict(r)
                d["crop"] = json.loads(d.pop("crop_json")) if d.get("crop_json") else None
                d["transform"] = json.loads(d.pop("transform_json"))
                d["calibration"] = (
                    json.loads(d.pop("calibration_json")) if d.get("calibration_json") else None
                )
                d["auto_tracing_enabled"] = bool(d["auto_tracing_enabled"])
                d["preferred"] = bool(d["preferred"])
                deriv_list.append(d)

        return {
            "acquisitions": acq_list,
            "derivatives": deriv_list,
        }

    def record_provider_test(self, record: dict[str, Any]) -> dict[str, Any]:
        rid = safe_entity_id(record.get("record_id") or _new_id("ptst"), "record_id")
        clean_route = sanitize_landing_url(record["public_route"]) or ""
        now = record.get("tested_at") or _now_utc()
        with self.write_transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO provider_test_records (
                    record_id, tested_at, municipality, provider, public_route,
                    permitted_mode, signin_type, address_resolution, download_action,
                    delivered_kind, limits_shown, failure_category, sanitised_notes, is_live
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    now,
                    record["municipality"],
                    record["provider"],
                    clean_route,
                    record["permitted_mode"],
                    record["signin_type"],
                    record["address_resolution"],
                    record["download_action"],
                    record["delivered_kind"],
                    record.get("limits_shown", ""),
                    record.get("failure_category", ""),
                    record.get("sanitised_notes", ""),
                    1 if record.get("is_live") else 0,
                ),
            )
            row = dict(
                conn.execute(
                    "SELECT * FROM provider_test_records WHERE record_id = ?", (rid,)
                ).fetchone()
            )
            row["is_live"] = bool(row["is_live"])
            return row

    def list_provider_tests(self, municipality: str | None = None) -> list[dict[str, Any]]:
        with self.read_connection() as conn:
            if municipality:
                rows = conn.execute(
                    """
                    SELECT * FROM provider_test_records
                    WHERE municipality = ?
                    ORDER BY tested_at DESC
                    """,
                    (municipality,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM provider_test_records ORDER BY tested_at DESC"
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["is_live"] = bool(d["is_live"])
                out.append(d)
            return out
