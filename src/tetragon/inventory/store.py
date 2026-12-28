"""Workspace-local SQLite store for resumable regional building inventory runs."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tetragon.inventory.preset import InventoryPreset, normalize_municipality_code
from tetragon.storage import contained

SCHEMA_VERSION = 1

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial_inventory_schema",
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS inventory_runs (
            run_id TEXT PRIMARY KEY,
            preset_id TEXT NOT NULL,
            preset_version TEXT NOT NULL,
            source_version TEXT NOT NULL,
            snapshot_utc TEXT NOT NULL,
            registration_utc TEXT NOT NULL,
            effective_utc TEXT NOT NULL,
            filter_hash TEXT NOT NULL,
            status_allowlist_json TEXT NOT NULL,
            status_rationale TEXT NOT NULL,
            use_code_note TEXT NOT NULL,
            expected_municipalities_json TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'running',
            complete INTEGER NOT NULL DEFAULT 0,
            total_unique_buildings INTEGER NOT NULL DEFAULT 0,
            municipal_sum_buildings INTEGER NOT NULL DEFAULT 0,
            address_complete_buildings INTEGER NOT NULL DEFAULT 0,
            address_join_status TEXT NOT NULL DEFAULT 'pending',
            partial_reason TEXT NOT NULL DEFAULT '',
            source_checksums_json TEXT NOT NULL DEFAULT '{}',
            recount_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS inventory_partitions (
            run_id TEXT NOT NULL,
            municipality TEXT NOT NULL,
            entity TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            last_cursor TEXT,
            pages_fetched INTEGER NOT NULL DEFAULT 0,
            rows_seen INTEGER NOT NULL DEFAULT 0,
            rows_kept INTEGER NOT NULL DEFAULT 0,
            restarts INTEGER NOT NULL DEFAULT 0,
            error_message TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (run_id, municipality, entity),
            FOREIGN KEY (run_id) REFERENCES inventory_runs(run_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS inventory_buildings (
            run_id TEXT NOT NULL,
            building_id TEXT NOT NULL,
            municipality TEXT NOT NULL,
            status_code TEXT NOT NULL,
            use_code TEXT NOT NULL,
            construction_year INTEGER NOT NULL,
            storeys INTEGER NOT NULL,
            building_number TEXT NOT NULL DEFAULT '',
            primary_address TEXT NOT NULL DEFAULT '',
            street_name TEXT NOT NULL DEFAULT '',
            house_number TEXT NOT NULL DEFAULT '',
            entrance_count INTEGER NOT NULL DEFAULT 0,
            address_resolution_state TEXT NOT NULL DEFAULT 'unresolved',
            relationship_source TEXT NOT NULL DEFAULT '',
            building_husnummer_id TEXT,
            geometry_wkt TEXT,
            geometry_crs TEXT,
            snapshot_utc TEXT NOT NULL,
            raw_hash TEXT NOT NULL,
            PRIMARY KEY (run_id, building_id),
            FOREIGN KEY (run_id) REFERENCES inventory_runs(run_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_inv_buildings_muni
            ON inventory_buildings(run_id, municipality);
        CREATE INDEX IF NOT EXISTS idx_inv_buildings_street
            ON inventory_buildings(run_id, street_name);
        CREATE INDEX IF NOT EXISTS idx_inv_buildings_year
            ON inventory_buildings(run_id, construction_year);
        CREATE INDEX IF NOT EXISTS idx_inv_buildings_id
            ON inventory_buildings(building_id);

        CREATE TABLE IF NOT EXISTS inventory_entrances (
            run_id TEXT NOT NULL,
            building_id TEXT NOT NULL,
            husnummer_id TEXT NOT NULL,
            municipality TEXT NOT NULL,
            street_name TEXT NOT NULL DEFAULT '',
            house_number TEXT NOT NULL DEFAULT '',
            address_text TEXT NOT NULL DEFAULT '',
            parcel_id TEXT,
            geodanmark_id TEXT,
            relationship_source TEXT NOT NULL DEFAULT '',
            relationship_conflict INTEGER NOT NULL DEFAULT 0,
            is_primary INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (run_id, building_id, husnummer_id),
            FOREIGN KEY (run_id, building_id)
                REFERENCES inventory_buildings(run_id, building_id)
                ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_inv_entrances_muni_street
            ON inventory_entrances(run_id, municipality, street_name);
        CREATE INDEX IF NOT EXISTS idx_inv_entrances_husnummer
            ON inventory_entrances(run_id, husnummer_id);

        CREATE TABLE IF NOT EXISTS inventory_audit (
            run_id TEXT NOT NULL,
            municipality TEXT NOT NULL,
            total_scanned INTEGER NOT NULL DEFAULT 0,
            active_scanned INTEGER NOT NULL DEFAULT 0,
            qualified_buildings INTEGER NOT NULL DEFAULT 0,
            unknown_year INTEGER NOT NULL DEFAULT 0,
            unknown_storeys INTEGER NOT NULL DEFAULT 0,
            unknown_use INTEGER NOT NULL DEFAULT 0,
            unresolved_entrances INTEGER NOT NULL DEFAULT 0,
            relationship_disagreements INTEGER NOT NULL DEFAULT 0,
            excluded_status INTEGER NOT NULL DEFAULT 0,
            excluded_use INTEGER NOT NULL DEFAULT 0,
            excluded_year INTEGER NOT NULL DEFAULT 0,
            excluded_storeys INTEGER NOT NULL DEFAULT 0,
            duplicate_rows_skipped INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (run_id, municipality),
            FOREIGN KEY (run_id) REFERENCES inventory_runs(run_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS inventory_exceptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            municipality TEXT NOT NULL,
            building_id TEXT NOT NULL DEFAULT '',
            husnummer_id TEXT NOT NULL DEFAULT '',
            code TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'warning',
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (run_id) REFERENCES inventory_runs(run_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_inv_exceptions_run_muni
            ON inventory_exceptions(run_id, municipality, code);
        """,
    ),
]

SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def safe_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not SAFE_RUN_ID_RE.fullmatch(run_id):
        raise ValueError("Invalid inventory run ID")
    return run_id


def _now_utc() -> str:
    return datetime.now(UTC).isoformat()


def natural_house_key(value: str | None) -> tuple[int, str]:
    """Sort house numbers naturally: 2 < 2A < 2B < 10 < 10A < ''."""
    text = (value or "").strip()
    if not text:
        return (10**9, "")
    match = re.match(r"^(\d+)(.*)$", text)
    if not match:
        return (10**8, text.lower())
    return (int(match.group(1)), match.group(2).strip().lower())


def parse_street_and_number(address_text: str | None) -> tuple[str, str]:
    """Split a DAR adgangsadressebetegnelse into (street_name, house_number)."""
    text = (address_text or "").strip()
    if not text:
        return ("", "")
    head = text.split(",", 1)[0].strip()
    match = re.match(r"^(.*?)\s+(\d+[A-Za-z0-9]*)$", head)
    if match:
        return (match.group(1).strip(), match.group(2).strip())
    return (head, "")


class InventoryStore:
    """Single-writer workspace-local SQLite store for regional building inventories."""

    _thread_locks: dict[Path, threading.RLock] = {}
    _thread_locks_guard = threading.Lock()

    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root.expanduser().resolve()
        self.directory = contained(self.workspace_root, self.workspace_root / "inventory")
        self.db_path = contained(self.workspace_root, self.directory / "inventory.sqlite3")
        self.lock_path = contained(self.workspace_root, self.directory / ".inventory.lock")
        self.directory.mkdir(parents=True, exist_ok=True)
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

    @contextmanager
    def syncing(self, run_id: str):
        """Hold a run while it is synced. A second process that fetched the same pages would
        count them twice."""
        path = contained(self.workspace_root, self.directory / f".sync-{safe_run_id(run_id)}.lock")
        with path.open("a") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(f"Inventory run {run_id!r} is already being synced") from None
            yield

    def pinned_instant(self, run_id: str) -> str | None:
        """The instant an existing run reads the registers at."""
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT effective_utc FROM inventory_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            return row["effective_utc"] if row else None

    def latest_run_id(self) -> str | None:
        """The run to read when none is named: the newest complete one of the largest area, so
        that an outage or a pilot doesn't hide it, or else the newest that holds a building."""
        with self.read_connection() as conn:
            row = conn.execute(
                """
                SELECT run_id FROM inventory_runs
                ORDER BY complete DESC,
                         complete * json_array_length(expected_municipalities_json) DESC,
                         total_unique_buildings > 0 DESC,
                         created_at DESC, run_id DESC
                LIMIT 1
                """
            ).fetchone()
            return row["run_id"] if row else None

    def schema_version(self) -> int:
        with self.read_connection() as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"]) if row and row["v"] is not None else 0

    def backup(self, dest: Path) -> Path:
        """Create a consistent SQLite backup under the workspace or explicit path."""
        target = dest.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._write_lock():
            src = self._connect()
            fd, temp_name = tempfile.mkstemp(prefix=".inv-backup-", dir=target.parent)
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
        """Restore the inventory database atomically from a verified SQLite backup."""
        source = backup_path.expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Backup file not found: {source}")
        check = sqlite3.connect(source)
        try:
            res = check.execute("PRAGMA integrity_check").fetchone()
            if not res or res[0] != "ok":
                raise ValueError("Inventory backup failed SQLite integrity check")
            tables = {r[0] for r in check.execute("SELECT name FROM sqlite_master")}
            if not {"schema_migrations", "inventory_runs"} <= tables:
                raise ValueError(f"{source.name} is not an inventory backup")
        finally:
            check.close()
        with self._write_lock():
            fd, temp_name = tempfile.mkstemp(prefix=".inv-restore-", dir=self.directory)
            os.close(fd)
            try:
                shutil.copyfile(source, temp_name)
                os.replace(temp_name, self.db_path)
                for suffix in ("-wal", "-shm"):
                    Path(str(self.db_path) + suffix).unlink(missing_ok=True)
            finally:
                Path(temp_name).unlink(missing_ok=True)
        self._ensure_migrated()

    def create_or_resume_run(
        self,
        *,
        run_id: str,
        preset: InventoryPreset,
        source_version: str,
        snapshot_utc: str,
        registration_utc: str | None = None,
        effective_utc: str | None = None,
        source_checksums: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        safe_run_id(run_id)
        reg_utc = registration_utc or snapshot_utc
        eff_utc = effective_utc or snapshot_utc
        fhash = preset.filter_hash()
        now = _now_utc()
        with self.write_transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM inventory_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if existing is not None:
                if existing["filter_hash"] != fhash:
                    raise ValueError(
                        f"Cannot resume run {run_id!r}: filter hash mismatch "
                        f"({existing['filter_hash'][:12]} != {fhash[:12]})"
                    )
                if existing["effective_utc"] != eff_utc or existing["registration_utc"] != reg_utc:
                    raise ValueError(
                        f"Cannot resume run {run_id!r}: snapshot timestamp mismatch "
                        f"(existing {existing['effective_utc']}, requested {eff_utc})"
                    )
                if json.loads(existing["source_checksums_json"]) != (source_checksums or {}):
                    raise ValueError(
                        f"Cannot resume run {run_id!r}: it was made from other source files; "
                        "use a new run ID"
                    )
                conn.execute(
                    """
                    UPDATE inventory_runs SET state = 'running', complete = 0, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (now, run_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO inventory_runs (
                        run_id, preset_id, preset_version, source_version,
                        snapshot_utc, registration_utc, effective_utc, filter_hash,
                        status_allowlist_json, status_rationale, use_code_note,
                        expected_municipalities_json, state, complete,
                        source_checksums_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', 0, ?, ?, ?)
                    """,
                    (
                        run_id,
                        preset.id,
                        preset.version,
                        source_version,
                        snapshot_utc,
                        reg_utc,
                        eff_utc,
                        fhash,
                        json.dumps(list(preset.status_allowlist)),
                        preset.status_rationale,
                        preset.use_code_note,
                        json.dumps(list(preset.municipalities)),
                        json.dumps(source_checksums or {}, sort_keys=True),
                        now,
                        now,
                    ),
                )
                for muni in preset.municipalities:
                    for entity in ("BBR_Bygning", "BBR_Opgang", "DAR_Husnummer"):
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO inventory_partitions (
                                run_id, municipality, entity, status, updated_at
                            ) VALUES (?, ?, ?, 'pending', ?)
                            """,
                            (run_id, muni, entity, now),
                        )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO inventory_audit (run_id, municipality)
                        VALUES (?, ?)
                        """,
                        (run_id, muni),
                    )
        return self.run_status(run_id)

    def get_partition(self, run_id: str, municipality: str, entity: str) -> dict[str, Any] | None:
        with self.read_connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM inventory_partitions
                WHERE run_id = ? AND municipality = ? AND entity = ?
                """,
                (run_id, municipality, entity),
            ).fetchone()
            return dict(row) if row is not None else None

    def commit_building_page(
        self,
        *,
        run_id: str,
        municipality: str,
        buildings: list[dict[str, Any]],
        audit_deltas: dict[str, int],
        exceptions: list[dict[str, Any]],
        next_cursor: str | None,
        finished: bool,
        rows_seen: int,
    ) -> int:
        """Atomically persist one paginated page of buildings, audit counts, exceptions and cursor."""
        now = _now_utc()
        inserted = 0
        duplicates = 0
        with self.write_transaction() as conn:
            for b in buildings:
                existing = conn.execute(
                    """
                    SELECT raw_hash, municipality, status_code, use_code, construction_year, storeys
                    FROM inventory_buildings WHERE run_id = ? AND building_id = ?
                    """,
                    (run_id, b["building_id"]),
                ).fetchone()
                if existing is not None:
                    if existing["raw_hash"] != b["raw_hash"]:
                        from tetragon.inventory.registry import ConflictingVersionError

                        raise ConflictingVersionError(
                            f"Conflicting current versions for building {b['building_id']} "
                            f"in run {run_id}"
                        )
                    duplicates += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO inventory_buildings (
                        run_id, building_id, municipality, status_code, use_code,
                        construction_year, storeys, building_number, primary_address,
                        street_name, house_number, entrance_count, address_resolution_state,
                        relationship_source, building_husnummer_id, geometry_wkt,
                        geometry_crs, snapshot_utc, raw_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '', '', 0, 'unresolved', '', ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        b["building_id"],
                        b["municipality"],
                        b["status_code"],
                        b["use_code"],
                        b["construction_year"],
                        b["storeys"],
                        b.get("building_number", ""),
                        b.get("building_husnummer_id"),
                        b.get("geometry_wkt"),
                        b.get("geometry_crs"),
                        b["snapshot_utc"],
                        b["raw_hash"],
                    ),
                )
                inserted += 1

            total_dups = audit_deltas.get("duplicate_rows_skipped", 0) + duplicates
            conn.execute(
                """
                UPDATE inventory_audit
                SET total_scanned = total_scanned + ?,
                    active_scanned = active_scanned + ?,
                    qualified_buildings = qualified_buildings + ?,
                    unknown_year = unknown_year + ?,
                    unknown_storeys = unknown_storeys + ?,
                    unknown_use = unknown_use + ?,
                    excluded_status = excluded_status + ?,
                    excluded_use = excluded_use + ?,
                    excluded_year = excluded_year + ?,
                    excluded_storeys = excluded_storeys + ?,
                    duplicate_rows_skipped = duplicate_rows_skipped + ?
                WHERE run_id = ? AND municipality = ?
                """,
                (
                    audit_deltas.get("total_scanned", 0),
                    audit_deltas.get("active_scanned", 0),
                    inserted,
                    audit_deltas.get("unknown_year", 0),
                    audit_deltas.get("unknown_storeys", 0),
                    audit_deltas.get("unknown_use", 0),
                    audit_deltas.get("excluded_status", 0),
                    audit_deltas.get("excluded_use", 0),
                    audit_deltas.get("excluded_year", 0),
                    audit_deltas.get("excluded_storeys", 0),
                    total_dups,
                    run_id,
                    municipality,
                ),
            )

            for exc in exceptions:
                conn.execute(
                    """
                    INSERT INTO inventory_exceptions (
                        run_id, municipality, building_id, husnummer_id,
                        code, severity, detail, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        exc.get("municipality", municipality),
                        exc.get("building_id", ""),
                        exc.get("husnummer_id", ""),
                        exc["code"],
                        exc.get("severity", "warning"),
                        exc.get("detail", ""),
                        now,
                    ),
                )

            status = "completed" if finished else "in_progress"
            conn.execute(
                """
                UPDATE inventory_partitions
                SET status = ?,
                    last_cursor = ?,
                    pages_fetched = pages_fetched + 1,
                    rows_seen = rows_seen + ?,
                    rows_kept = rows_kept + ?,
                    error_message = '',
                    updated_at = ?
                WHERE run_id = ? AND municipality = ? AND entity = 'BBR_Bygning'
                """,
                (status, next_cursor, rows_seen, inserted, now, run_id, municipality),
            )
            conn.execute("UPDATE inventory_runs SET updated_at = ? WHERE run_id = ?", (now, run_id))
        return inserted

    def clear_partition(self, run_id: str, municipality: str) -> None:
        """Take out a municipality's buildings, entrances, counts and exceptions, to read it
        again from the start."""
        with self.write_transaction() as conn:
            self._clear_partition(conn, run_id, municipality)

    def _clear_partition(self, conn: sqlite3.Connection, run_id: str, municipality: str) -> None:
        of_partition = (run_id, municipality)
        for table in ("inventory_buildings", "inventory_exceptions", "inventory_audit"):
            conn.execute(f"DELETE FROM {table} WHERE run_id = ? AND municipality = ?", of_partition)
        conn.execute(
            "INSERT INTO inventory_audit (run_id, municipality) VALUES (?, ?)", of_partition
        )
        conn.execute(
            """
            UPDATE inventory_partitions
            SET status = 'pending', last_cursor = NULL, pages_fetched = 0, rows_seen = 0,
                rows_kept = 0, error_message = '', updated_at = ?
            WHERE run_id = ? AND municipality = ?
            """,
            (_now_utc(), *of_partition),
        )

    def start_partition_over(self, run_id: str, municipality: str) -> None:
        """Clear a municipality whose cursor was refused, and note that its reading started over."""
        with self.write_transaction() as conn:
            self._clear_partition(conn, run_id, municipality)
            conn.execute(
                """
                UPDATE inventory_partitions SET restarts = restarts + 1
                WHERE run_id = ? AND municipality = ? AND entity = 'BBR_Bygning'
                """,
                (run_id, municipality),
            )
            conn.execute(
                """
                INSERT INTO inventory_exceptions (
                    run_id, municipality, code, severity, detail, created_at
                ) VALUES (?, ?, 'cursor_restarted', 'info', ?, ?)
                """,
                (
                    run_id,
                    municipality,
                    "Read again from the first page, at the same instant: the cursor was refused",
                    _now_utc(),
                ),
            )

    def mark_partition_status(
        self,
        run_id: str,
        municipality: str,
        entity: str,
        status: str,
        *,
        error_message: str = "",
        rows_seen: int | None = None,
        rows_kept: int | None = None,
    ) -> None:
        now = _now_utc()
        with self.write_transaction() as conn:
            conn.execute(
                """
                UPDATE inventory_partitions
                SET status = ?,
                    error_message = ?,
                    rows_seen = COALESCE(?, rows_seen),
                    rows_kept = COALESCE(?, rows_kept),
                    updated_at = ?
                WHERE run_id = ? AND municipality = ? AND entity = ?
                """,
                (status, error_message, rows_seen, rows_kept, now, run_id, municipality, entity),
            )
            if error_message:
                conn.execute(
                    """
                    INSERT INTO inventory_exceptions (
                        run_id, municipality, building_id, husnummer_id,
                        code, severity, detail, created_at
                    ) VALUES (?, ?, '', '', 'partition_error', 'error', ?, ?)
                    """,
                    (run_id, municipality, f"{entity}: {error_message}", now),
                )

    def list_building_ids(self, run_id: str, municipality: str) -> list[dict[str, Any]]:
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT building_id, municipality, building_husnummer_id
                FROM inventory_buildings
                WHERE run_id = ? AND municipality = ?
                ORDER BY building_id
                """,
                (run_id, municipality),
            ).fetchall()
            return [dict(r) for r in rows]

    def commit_entrances_for_municipality(
        self,
        *,
        run_id: str,
        municipality: str,
        entrances: list[dict[str, Any]],
        building_updates: list[dict[str, Any]],
        exceptions: list[dict[str, Any]],
        unresolved_count: int,
        disagreement_count: int,
        opgang_rows_seen: int,
        husnummer_rows_seen: int,
    ) -> None:
        now = _now_utc()
        with self.write_transaction() as conn:
            conn.execute(
                """
                DELETE FROM inventory_entrances
                WHERE run_id = ? AND municipality = ?
                """,
                (run_id, municipality),
            )
            for ent in entrances:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO inventory_entrances (
                        run_id, building_id, husnummer_id, municipality,
                        street_name, house_number, address_text,
                        parcel_id, geodanmark_id, relationship_source,
                        relationship_conflict, is_primary
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        ent["building_id"],
                        ent["husnummer_id"],
                        municipality,
                        ent.get("street_name", ""),
                        ent.get("house_number", ""),
                        ent.get("address_text", ""),
                        ent.get("parcel_id"),
                        ent.get("geodanmark_id"),
                        ent.get("relationship_source", ""),
                        1 if ent.get("relationship_conflict") else 0,
                        1 if ent.get("is_primary") else 0,
                    ),
                )
            for upd in building_updates:
                conn.execute(
                    """
                    UPDATE inventory_buildings
                    SET primary_address = ?,
                        street_name = ?,
                        house_number = ?,
                        entrance_count = ?,
                        address_resolution_state = ?,
                        relationship_source = ?
                    WHERE run_id = ? AND building_id = ?
                    """,
                    (
                        upd.get("primary_address", ""),
                        upd.get("street_name", ""),
                        upd.get("house_number", ""),
                        upd.get("entrance_count", 0),
                        upd.get("address_resolution_state", "unresolved"),
                        upd.get("relationship_source", ""),
                        run_id,
                        upd["building_id"],
                    ),
                )
            conn.execute(
                """
                UPDATE inventory_audit
                SET unresolved_entrances = ?,
                    relationship_disagreements = ?
                WHERE run_id = ? AND municipality = ?
                """,
                (unresolved_count, disagreement_count, run_id, municipality),
            )
            conn.execute(
                """
                DELETE FROM inventory_exceptions
                WHERE run_id = ? AND municipality = ?
                  AND code IN ('unresolved_entrance', 'relationship_disagreement')
                """,
                (run_id, municipality),
            )
            for exc in exceptions:
                conn.execute(
                    """
                    INSERT INTO inventory_exceptions (
                        run_id, municipality, building_id, husnummer_id,
                        code, severity, detail, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        municipality,
                        exc.get("building_id", ""),
                        exc.get("husnummer_id", ""),
                        exc["code"],
                        exc.get("severity", "warning"),
                        exc.get("detail", ""),
                        now,
                    ),
                )
            conn.execute(
                """
                UPDATE inventory_partitions
                SET status = 'completed', rows_seen = ?, rows_kept = ?,
                    error_message = '', updated_at = ?
                WHERE run_id = ? AND municipality = ? AND entity = 'BBR_Opgang'
                """,
                (opgang_rows_seen, len(entrances), now, run_id, municipality),
            )
            conn.execute(
                """
                UPDATE inventory_partitions
                SET status = 'completed', rows_seen = ?, rows_kept = ?,
                    error_message = '', updated_at = ?
                WHERE run_id = ? AND municipality = ? AND entity = 'DAR_Husnummer'
                """,
                (husnummer_rows_seen, len(entrances), now, run_id, municipality),
            )
            conn.execute("UPDATE inventory_runs SET updated_at = ? WHERE run_id = ?", (now, run_id))

    def finalize_run(self, run_id: str) -> dict[str, Any]:
        """Compute regional vs municipal sums, address completeness and final completeness flag."""
        now = _now_utc()
        with self.write_transaction() as conn:
            run = conn.execute(
                "SELECT * FROM inventory_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise ValueError(f"Unknown inventory run: {run_id}")
            expected_munis = json.loads(run["expected_municipalities_json"])

            b_parts = {
                row["municipality"]: dict(row)
                for row in conn.execute(
                    """
                    SELECT * FROM inventory_partitions
                    WHERE run_id = ? AND entity = 'BBR_Bygning'
                    """,
                    (run_id,),
                )
            }
            dar_parts = {
                row["municipality"]: dict(row)
                for row in conn.execute(
                    """
                    SELECT * FROM inventory_partitions
                    WHERE run_id = ? AND entity = 'DAR_Husnummer'
                    """,
                    (run_id,),
                )
            }

            regional_unique = conn.execute(
                "SELECT COUNT(DISTINCT building_id) AS c FROM inventory_buildings WHERE run_id = ?",
                (run_id,),
            ).fetchone()["c"]
            muni_counts = conn.execute(
                """
                SELECT municipality, COUNT(DISTINCT building_id) AS c
                FROM inventory_buildings WHERE run_id = ?
                GROUP BY municipality
                """,
                (run_id,),
            ).fetchall()
            municipal_sum = sum(r["c"] for r in muni_counts)
            # Refresh audit qualified_buildings from actual distinct rows so resumes never drift.
            count_by_muni = {r["municipality"]: r["c"] for r in muni_counts}
            for muni in expected_munis:
                conn.execute(
                    """
                    UPDATE inventory_audit SET qualified_buildings = ?
                    WHERE run_id = ? AND municipality = ?
                    """,
                    (count_by_muni.get(muni, 0), run_id, muni),
                )

            address_complete = conn.execute(
                """
                SELECT COUNT(*) AS c FROM inventory_buildings
                WHERE run_id = ? AND entrance_count > 0
                """,
                (run_id,),
            ).fetchone()["c"]

            incomplete_b = [
                m for m in expected_munis if (b_parts.get(m) or {}).get("status") != "completed"
            ]
            joins = {(dar_parts.get(m) or {}).get("status") for m in expected_munis} | {
                r["status"]
                for r in conn.execute(
                    """
                    SELECT DISTINCT status FROM inventory_partitions
                    WHERE run_id = ? AND entity = 'BBR_Opgang'
                    """,
                    (run_id,),
                )
            }

            reasons = []
            if incomplete_b:
                reasons.append(f"incomplete building partitions: {', '.join(incomplete_b)}")
            if municipal_sum != regional_unique:
                reasons.append(
                    f"municipal sum ({municipal_sum}) != regional unique ({regional_unique})"
                )

            complete = not reasons
            if "failed" in joins:
                dar_status = "failed"
            elif joins != {"completed"}:
                dar_status = "partial"
            else:
                dar_status = "complete"
            state = "completed" if complete else "partial"
            conn.execute(
                """
                UPDATE inventory_runs
                SET state = ?,
                    complete = ?,
                    total_unique_buildings = ?,
                    municipal_sum_buildings = ?,
                    address_complete_buildings = ?,
                    address_join_status = ?,
                    partial_reason = ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (
                    state,
                    1 if complete else 0,
                    regional_unique,
                    municipal_sum,
                    address_complete,
                    dar_status,
                    "; ".join(reasons),
                    now,
                    run_id,
                ),
            )
        return self.run_status(run_id)

    def record_recount(self, run_id: str, recount: dict[str, Any]) -> None:
        now = _now_utc()
        with self.write_transaction() as conn:
            conn.execute(
                "UPDATE inventory_runs SET recount_json = ?, updated_at = ? WHERE run_id = ?",
                (json.dumps(recount, sort_keys=True), now, run_id),
            )

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT run_id, preset_id, preset_version, snapshot_utc, state, complete,
                       total_unique_buildings, address_complete_buildings, address_join_status,
                       partial_reason, updated_at
                FROM inventory_runs
                ORDER BY created_at DESC, run_id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    **dict(r),
                    "complete": bool(r["complete"]),
                }
                for r in rows
            ]

    def run_status(self, run_id: str) -> dict[str, Any]:
        safe_run_id(run_id)
        with self.read_connection() as conn:
            run = conn.execute(
                "SELECT * FROM inventory_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise ValueError(f"Unknown inventory run: {run_id}")
            partitions = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT municipality, entity, status, last_cursor, pages_fetched,
                           rows_seen, rows_kept, restarts, error_message, updated_at
                    FROM inventory_partitions
                    WHERE run_id = ?
                    ORDER BY municipality, entity
                    """,
                    (run_id,),
                )
            ]
            audits = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM inventory_audit
                    WHERE run_id = ?
                    ORDER BY municipality
                    """,
                    (run_id,),
                )
            ]
            exc_counts = {
                r["code"]: r["c"]
                for r in conn.execute(
                    """
                    SELECT code, COUNT(*) AS c FROM inventory_exceptions
                    WHERE run_id = ?
                    GROUP BY code
                    """,
                    (run_id,),
                )
            }
            complete = bool(run["complete"])
            expected_munis = json.loads(run["expected_municipalities_json"])
            total = int(run["total_unique_buildings"])
            addr_complete = int(run["address_complete_buildings"])
            return {
                "run_id": run["run_id"],
                "preset_id": run["preset_id"],
                "preset_version": run["preset_version"],
                "source_version": run["source_version"],
                "snapshot_utc": run["snapshot_utc"],
                "registration_utc": run["registration_utc"],
                "effective_utc": run["effective_utc"],
                "filter_hash": run["filter_hash"],
                "status_allowlist": json.loads(run["status_allowlist_json"]),
                "status_rationale": run["status_rationale"],
                "use_code_note": run["use_code_note"],
                "expected_municipalities": expected_munis,
                "state": run["state"],
                "complete": complete,
                "status_banner": (
                    "COMPLETE REGIONAL INVENTORY"
                    if complete
                    else f"PARTIAL RUN — {run['partial_reason'] or 'not all partitions completed'}"
                ),
                "total_unique_buildings": total,
                "municipal_sum_buildings": int(run["municipal_sum_buildings"]),
                "address_complete_buildings": addr_complete,
                "unresolved_buildings": max(0, total - addr_complete),
                "address_join_status": run["address_join_status"],
                "partial_reason": run["partial_reason"],
                "source_checksums": json.loads(run["source_checksums_json"] or "{}"),
                "recount": json.loads(run["recount_json"]) if run["recount_json"] else None,
                "exception_counts": exc_counts,
                "municipalities": audits,
                "partitions": partitions,
                "created_at": run["created_at"],
                "updated_at": run["updated_at"],
            }

    def fetch_export_tables(self, run_id: str) -> dict[str, Any]:
        status = self.run_status(run_id)
        with self.read_connection() as conn:
            buildings = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM inventory_buildings WHERE run_id = ?", (run_id,)
                )
            ]
            entrances = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM inventory_entrances WHERE run_id = ?", (run_id,)
                )
            ]
            exceptions = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, municipality, building_id, husnummer_id, code, severity, detail, created_at
                    FROM inventory_exceptions
                    WHERE run_id = ?
                    ORDER BY municipality, code, building_id, husnummer_id, id
                    """,
                    (run_id,),
                )
            ]

        buildings.sort(
            key=lambda b: (
                b["municipality"],
                (b["street_name"] or "").lower(),
                natural_house_key(b["house_number"]),
                b["building_id"],
            )
        )
        entrances.sort(
            key=lambda e: (
                e["municipality"],
                (e["street_name"] or "").lower(),
                natural_house_key(e["house_number"]),
                e["building_id"],
                e["husnummer_id"],
            )
        )
        return {
            "run": status,
            "buildings": buildings,
            "entrances": entrances,
            "municipalities": status["municipalities"],
            "exceptions": exceptions,
        }

    def search_buildings(
        self,
        *,
        run_id: str | None = None,
        municipality: str | None = None,
        query: str | None = None,
        building_id: str | None = None,
        year_min: int | None = None,
        year_max: int | None = None,
        unresolved_only: bool = False,
        limit: int = 25,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Bounded, paginated search across a stored inventory run."""
        limit = max(1, min(int(limit), 100))
        offset = 0
        if cursor is not None:
            if not isinstance(cursor, str) or not cursor.isdigit():
                raise ValueError("Invalid pagination cursor")
            offset = int(cursor)
        with self.read_connection() as conn:
            if run_id is None:
                run_id = self.latest_run_id()
                if run_id is None:
                    return {
                        "run_id": None,
                        "complete": False,
                        "total": 0,
                        "buildings": [],
                        "next_cursor": None,
                        "warnings": ["No inventory runs stored in this workspace yet."],
                    }
            else:
                safe_run_id(run_id)
                if not conn.execute(
                    "SELECT 1 FROM inventory_runs WHERE run_id = ?", (run_id,)
                ).fetchone():
                    raise ValueError(f"Unknown inventory run: {run_id}")

            run = conn.execute(
                "SELECT complete, partial_reason, snapshot_utc FROM inventory_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            clauses = ["b.run_id = ?"]
            params: list[Any] = [run_id]
            if municipality:
                clauses.append("b.municipality = ?")
                params.append(normalize_municipality_code(municipality))
            if building_id:
                clauses.append("b.building_id = ?")
                params.append(building_id)
            if year_min is not None:
                clauses.append("b.construction_year >= ?")
                params.append(int(year_min))
            if year_max is not None:
                clauses.append("b.construction_year <= ?")
                params.append(int(year_max))
            if unresolved_only:
                clauses.append("b.entrance_count = 0")
            if query:
                # SQLite's own LIKE only knows A-Z: østerbrogade would not find Østerbrogade.
                sought = query.strip().casefold()
                conn.create_function(
                    "has", 1, lambda text: sought in (text or "").casefold(), deterministic=True
                )
                clauses.append(
                    """
                    (
                        has(b.building_id)
                        OR has(b.primary_address)
                        OR has(b.street_name)
                        OR EXISTS (
                            SELECT 1 FROM inventory_entrances e
                            WHERE e.run_id = b.run_id
                              AND e.building_id = b.building_id
                              AND has(e.address_text)
                        )
                    )
                    """
                )
            where_sql = " AND ".join(clauses)
            rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT b.* FROM inventory_buildings b WHERE {where_sql}",
                    params,
                )
            ]
            rows.sort(
                key=lambda b: (
                    b["municipality"],
                    (b["street_name"] or "").lower(),
                    natural_house_key(b["house_number"]),
                    b["building_id"],
                )
            )
            total = len(rows)
            page = rows[offset : offset + limit]
            for b in page:
                ents = [
                    dict(e)
                    for e in conn.execute(
                        """
                        SELECT husnummer_id, street_name, house_number, address_text,
                               parcel_id, geodanmark_id, relationship_source,
                               relationship_conflict, is_primary
                        FROM inventory_entrances
                        WHERE run_id = ? AND building_id = ?
                        """,
                        (run_id, b["building_id"]),
                    )
                ]
                ents.sort(
                    key=lambda e: (
                        (e["street_name"] or "").lower(),
                        natural_house_key(e["house_number"]),
                        e["husnummer_id"],
                    )
                )
                for e in ents:
                    e["relationship_conflict"] = bool(e["relationship_conflict"])
                    e["is_primary"] = bool(e["is_primary"])
                b["entrances"] = ents
            next_cursor = str(offset + limit) if offset + limit < total else None
            warnings = []
            if not run["complete"]:
                warnings.append(
                    f"Partial inventory run ({run['partial_reason'] or 'incomplete'}); "
                    "counts are not final."
                )
            return {
                "run_id": run_id,
                "snapshot_utc": run["snapshot_utc"],
                "complete": bool(run["complete"]),
                "total": total,
                "buildings": page,
                "next_cursor": next_cursor,
                "warnings": warnings,
            }

    def get_building(self, building_id: str, run_id: str | None = None) -> dict[str, Any] | None:
        result = self.search_buildings(run_id=run_id, building_id=building_id, limit=1)
        return result["buildings"][0] if result["buildings"] else None
