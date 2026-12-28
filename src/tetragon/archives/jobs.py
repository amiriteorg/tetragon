"""Durable, policy-checked batch archive retrieval queue (TG-09)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from tetragon.archives.adapters import (
    AcquireOutcome,
    ArchivePortalAdapter,
    PortalSelection,
    PortalTarget,
)
from tetragon.archives.catalogue import ArchiveCatalogue, safe_entity_id
from tetragon.archives.policy import ArchivePolicy, municipality_key

VALID_JOB_STATES = frozenset(
    {
        "queued",
        "matched",
        "selected",
        "fetching",
        "staged",
        "verified",
        "reviewed",
        "attached",
        "login_required",
        "policy_blocked",
        "locked",
        "no_match",
        "no_drawing",
        "invalid_pdf",
        "offline",
        "transient_error",
        "withdrawn",
        "retention_expired",
        "paused",
        "cancelled",
    }
)

# A download still marked as running after this long belongs to a process that stopped.
STALE_FETCH = timedelta(minutes=30)
# States a run leaves alone: someone decided them, or the work is done.
SETTLED_STATES = (
    "cancelled", "paused", "locked", "withdrawn", "retention_expired",
    "staged", "verified", "reviewed", "attached",
)  # fmt: skip


def _now_utc(now: datetime | None = None) -> datetime:
    return now or datetime.now(UTC)


class ArchiveBatchQueue:
    """Durable SQLite retrieval queue with per-municipality authorisation and rate discipline."""

    def __init__(
        self,
        catalogue: ArchiveCatalogue,
        policy: ArchivePolicy,
        *,
        throttle_circuit_limit: int = 2,
    ):
        self.catalogue = catalogue
        self.policy = policy
        self.throttle_circuit_limit = throttle_circuit_limit
        self._throttle_strikes: dict[str, int] = {}

    @staticmethod
    def dedupe_key(
        provider: str,
        municipality: str,
        building_id: str,
        case_id: str,
        document_id: str,
    ) -> str:
        return f"{provider}|{municipality}|{building_id}|{case_id}|{document_id}"

    def enqueue(
        self,
        *,
        provider: str,
        municipality: str,
        building_id: str,
        case_id: str,
        document_id: str,
        provider_version: str = "",
        project_id: str | None = None,
        entity_kind: str = "building",
        max_attempts: int = 3,
        metadata: dict[str, Any] | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Enqueue one building-level retrieval task after verifying policy and rejecting unit fanout."""
        if entity_kind.lower() in ("enhed", "apartment", "unit"):
            raise ValueError("Refusing apartment/unit-level archive task; queue per building only")
        if not building_id or not case_id or not document_id:
            raise ValueError("building_id, case_id and document_id are required")

        now = _now_utc(now_utc)
        municipality = municipality_key(municipality)
        key = self.dedupe_key(provider, municipality, building_id, case_id, document_id)
        policy_check = self.policy.check_action(municipality, "batch_download", now_utc=now)
        initial_state = "queued" if policy_check["allowed"] else "policy_blocked"
        reason = "" if policy_check["allowed"] else policy_check["reason"]
        next_action = (
            ""
            if policy_check["allowed"]
            else "Record municipal batch authorisation or use manual PDF intake."
        )

        with self.catalogue.write_transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM archive_jobs WHERE dedupe_key = ?", (key,)
            ).fetchone()
            if existing is not None:
                return self._hydrate(existing)

            job_id = f"ajob_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO archive_jobs (
                    job_id, dedupe_key, provider, municipality, building_id,
                    case_id, document_id, provider_version, project_id,
                    state, reason, next_action, attempts, max_attempts,
                    metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    key,
                    provider,
                    municipality,
                    building_id,
                    case_id,
                    document_id,
                    provider_version,
                    project_id,
                    initial_state,
                    reason,
                    next_action,
                    max(1, min(int(max_attempts), 5)),
                    json.dumps(metadata or {}, sort_keys=True),
                    now.isoformat(),
                    now.isoformat(),
                ),
            )
            return self._hydrate(
                conn.execute("SELECT * FROM archive_jobs WHERE job_id = ?", (job_id,)).fetchone()
            )

    def _hydrate(self, row) -> dict[str, Any]:
        d = dict(row)
        d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
        return d

    def get_job(self, job_id: str) -> dict[str, Any]:
        safe_entity_id(job_id, "job_id")
        with self.catalogue.read_connection() as conn:
            row = conn.execute("SELECT * FROM archive_jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown archive job: {job_id}")
            return self._hydrate(row)

    def list_jobs(
        self,
        *,
        state: str | None = None,
        provider: str | None = None,
        municipality: str | None = None,
        building_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        for col, val in (
            ("state", state),
            ("provider", provider),
            ("municipality", municipality),
            ("building_id", building_id),
        ):
            if val is not None:
                clauses.append(f"{col} = ?")
                params.append(val)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(int(limit), 200))
        with self.catalogue.read_connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM archive_jobs {where} ORDER BY created_at DESC LIMIT ?",
                [*params, limit],
            ).fetchall()
            return [self._hydrate(r) for r in rows]

    def pause_job(self, job_id: str, reason: str = "Paused locally by operator") -> dict[str, Any]:
        return self._set_state(job_id, "paused", reason=reason, next_action="Resume when ready.")

    def pause_all(self, *, provider: str | None = None, reason: str = "Queue paused") -> int:
        now = _now_utc().isoformat()
        with self.catalogue.write_transaction() as conn:
            if provider:
                cur = conn.execute(
                    """
                    UPDATE archive_jobs
                    SET state = 'paused', reason = ?, updated_at = ?
                    WHERE provider = ? AND state IN ('queued', 'matched', 'selected', 'transient_error', 'offline')
                    """,
                    (reason, now, provider),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE archive_jobs
                    SET state = 'paused', reason = ?, updated_at = ?
                    WHERE state IN ('queued', 'matched', 'selected', 'transient_error', 'offline')
                    """,
                    (reason, now),
                )
            return cur.rowcount

    def cancel_job(self, job_id: str, reason: str = "Cancelled by operator") -> dict[str, Any]:
        return self._set_state(job_id, "cancelled", reason=reason, next_action="No further action.")

    def resume_job(self, job_id: str, *, now_utc: datetime | None = None) -> dict[str, Any]:
        job = self.get_job(job_id)
        now = _now_utc(now_utc)
        check = self.policy.check_action(job["municipality"], "batch_download", now_utc=now)
        if not check["allowed"]:
            return self._set_state(
                job_id,
                "policy_blocked",
                reason=check["reason"],
                next_action="Renew municipal authorisation or switch to manual PDF intake.",
            )
        if job["state"] in ("withdrawn", "retention_expired", "cancelled", "locked"):
            return job
        return self._set_state(
            job_id,
            "queued",
            reason="Resumed after policy re-check",
            next_action="",
            reset_attempts=True,
        )

    def mark_withdrawn_or_expired(
        self,
        acquisition_id: str,
        *,
        status: str = "withdrawn",
        reason: str = "Source withdrawn or retention expired",
    ) -> dict[str, Any]:
        """Suspend reuse and flag dependent references without deleting local originals."""
        if status not in ("withdrawn", "retention_expired"):
            raise ValueError("status must be 'withdrawn' or 'retention_expired'")
        updated_acq = self.catalogue.update_acquisition(
            acquisition_id,
            retention_status=status,
            notes=reason,
        )
        now = _now_utc().isoformat()
        with self.catalogue.write_transaction() as conn:
            conn.execute(
                """
                UPDATE archive_jobs
                SET state = ?, reason = ?, next_action = 'Suspend reuse and review dependent references.',
                    updated_at = ?
                WHERE acquisition_id = ?
                """,
                (status, reason, now, acquisition_id),
            )
            conn.execute(
                """
                UPDATE page_derivatives
                SET auto_tracing_enabled = 0, calibration_status = ?
                WHERE acquisition_id = ?
                """,
                (status, acquisition_id),
            )
        return {
            "acquisition_id": acquisition_id,
            "retention_status": status,
            "reason": reason,
            "project_id": updated_acq.get("project_id"),
            "reference_id": updated_acq.get("reference_id"),
            "original_deleted": False,
        }

    def _set_state(
        self,
        job_id: str,
        state: str,
        *,
        reason: str = "",
        next_action: str = "",
        retry_after_utc: str | None = None,
        acquisition_id: str | None = None,
        sha256: str | None = None,
        reset_attempts: bool = False,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        if state not in VALID_JOB_STATES:
            raise ValueError(f"Invalid job state: {state!r}")
        now = _now_utc(now_utc).isoformat()
        with self.catalogue.write_transaction() as conn:
            conn.execute(
                """
                UPDATE archive_jobs
                SET state = ?,
                    reason = ?,
                    next_action = ?,
                    retry_after_utc = COALESCE(?, retry_after_utc),
                    acquisition_id = COALESCE(?, acquisition_id),
                    sha256 = COALESCE(?, sha256),
                    attempts = CASE WHEN ? THEN 0 ELSE attempts END,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (
                    state,
                    reason,
                    next_action,
                    retry_after_utc,
                    acquisition_id,
                    sha256,
                    reset_attempts,
                    now,
                    job_id,
                ),
            )
            return self._hydrate(
                conn.execute("SELECT * FROM archive_jobs WHERE job_id = ?", (job_id,)).fetchone()
            )

    def _start_fetch(
        self, job: dict[str, Any], check: dict[str, Any], now: datetime
    ) -> dict[str, Any] | None:
        """Take the provider's one transfer slot for a job; the job as it stands when it can't.

        One transaction, so two processes never download the same job or crowd one portal."""
        with self.catalogue.write_transaction() as conn:
            conn.execute(
                """
                UPDATE archive_jobs
                SET state = 'transient_error', reason = 'The download was interrupted',
                    next_action = 'Run it again.', updated_at = ?
                WHERE provider = ? AND state = 'fetching' AND updated_at < ?
                """,
                (now.isoformat(), job["provider"], (now - STALE_FETCH).isoformat()),
            )
            fresh = self._hydrate(
                conn.execute(
                    "SELECT * FROM archive_jobs WHERE job_id = ?", (job["job_id"],)
                ).fetchone()
            )
            if fresh["state"] == "fetching" or fresh["state"] in SETTLED_STATES:
                return fresh

            state, reason, next_action, retry_at = "", "", "", None
            running = conn.execute(
                "SELECT COUNT(*) AS c FROM archive_jobs WHERE provider = ? AND state = 'fetching'",
                (job["provider"],),
            ).fetchone()["c"]
            last = conn.execute(
                """
                SELECT MAX(json_extract(metadata_json, '$.last_fetch_utc')) AS at
                FROM archive_jobs WHERE provider = ?
                """,
                (job["provider"],),
            ).fetchone()["at"]
            wait_until = (
                datetime.fromisoformat(last) + timedelta(seconds=float(check["min_delay_s"]))
                if last
                else now
            )
            if running:
                state = "queued"
                reason = "Waiting for active transfer slot on provider (concurrency limit = 1)"
            elif now < wait_until:
                state = "queued"
                reason = f"Waiting {check['min_delay_s']:g} s between downloads, as authorised"
                retry_at = wait_until.isoformat()
            elif fresh["attempts"] >= fresh["max_attempts"]:
                state = "transient_error"
                reason = f"Retry budget exhausted ({fresh['attempts']}/{fresh['max_attempts']})"
                next_action = "Inspect failure and resume manually or import PDF locally."
            conn.execute(
                """
                UPDATE archive_jobs
                SET state = ?, reason = ?, next_action = ?, attempts = attempts + ?,
                    retry_after_utc = COALESCE(?, retry_after_utc), metadata_json = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (
                    state or "fetching",
                    reason or "Fetching document",
                    next_action,
                    0 if state else 1,
                    retry_at,
                    json.dumps(
                        fresh["metadata"]
                        if state
                        else {**fresh["metadata"], "last_fetch_utc": now.isoformat()},
                        sort_keys=True,
                    ),
                    now.isoformat(),
                    job["job_id"],
                ),
            )
        return self.get_job(job["job_id"]) if state else None

    def _finish_fetch(self, job_id: str, state: str, **changes: Any) -> dict[str, Any]:
        """Record how a download ended, unless someone cancelled or paused the job meanwhile."""
        job = self.get_job(job_id)
        if job["state"] in SETTLED_STATES:
            return self._set_state(
                job_id,
                job["state"],
                reason=job["reason"],
                next_action=job["next_action"],
                acquisition_id=changes.get("acquisition_id"),
                sha256=changes.get("sha256"),
            )
        return self._set_state(job_id, state, **changes)

    def _fetched_before(self, job: dict[str, Any]) -> dict[str, Any] | None:
        """The same version of the same document, when it was downloaded for another building."""
        if not job.get("provider_version"):
            return None
        with self.catalogue.read_connection() as conn:
            row = conn.execute(
                """
                SELECT a.acquisition_id, a.case_id, a.document_id, a.sha256
                FROM acquisitions a
                JOIN archive_documents d ON d.document_id = a.document_id
                JOIN archive_cases c ON c.case_id = a.case_id
                WHERE a.provider = ? AND a.municipality = ? AND c.external_case_id = ?
                  AND d.external_document_id = ? AND d.provider_version = ?
                  AND a.retention_status = 'active'
                LIMIT 1
                """,
                (
                    job["provider"],
                    job["municipality"],
                    job["case_id"],
                    job["document_id"],
                    job["provider_version"],
                ),
            ).fetchone()
        return dict(row) if row else None

    def execute_job(
        self,
        job_id: str,
        *,
        adapter: ArchivePortalAdapter,
        target: PortalTarget,
        selection: PortalSelection,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute one queued retrieval task with strict policy, concurrency, dedupe and throttle checks."""
        now = _now_utc(now_utc)
        job = self.get_job(job_id)
        if job["state"] in SETTLED_STATES:
            return job

        # Re-check policy at execution time!
        check = self.policy.check_action(job["municipality"], "batch_download", now_utc=now)
        if not check["allowed"]:
            return self._set_state(
                job_id,
                "policy_blocked",
                reason=check["reason"],
                next_action="Renew authorisation or use manual PDF intake.",
                now_utc=now,
            )

        # Honour Retry-After backoff window.
        if job.get("retry_after_utc"):
            retry_at = datetime.fromisoformat(job["retry_after_utc"])
            if now < retry_at:
                return job

        # Don't download the same version of a document twice, but keep every building's link.
        prior = self._fetched_before(job)
        if prior is not None:
            self.catalogue.link_building(
                building_id=job["building_id"],
                case_id=prior["case_id"],
                document_id=prior["document_id"],
                acquisition_id=prior["acquisition_id"],
                match_reason="deduplicated_provider_version",
                match_confidence="confirmed",
                reviewer_decision="pending",
            )
            return self._set_state(
                job_id,
                "verified",
                reason="Deduplicated against previously fetched document version; building link retained.",
                acquisition_id=prior["acquisition_id"],
                sha256=prior["sha256"],
                now_utc=now,
            )

        waiting = self._start_fetch(job, check, now)
        if waiting is not None:
            return waiting
        try:
            outcome = adapter.acquire(selection, now_utc=now)
        except Exception as exc:
            # The error's text can hold a signed link, so only its kind is kept.
            outcome = AcquireOutcome(
                ok=False,
                state="transient_error",
                message=f"The download failed ({type(exc).__name__})",
            )
        except BaseException:  # stopped by the user: give the slot back
            self._finish_fetch(
                job_id,
                "transient_error",
                reason="The download was interrupted",
                next_action="Run it again.",
                now_utc=now,
            )
            raise

        if outcome.ok and outcome.acquisition is not None:
            self._throttle_strikes[job["provider"]] = 0
            return self._finish_fetch(
                job_id,
                "verified",
                reason="Staged and verified PDF.",
                next_action="Review pages before attaching to a project.",
                acquisition_id=outcome.acquisition["acquisition_id"],
                sha256=outcome.acquisition["sha256"],
                now_utc=now,
            )

        code = outcome.failure_code or outcome.state
        if code == "throttled":
            strikes = self._throttle_strikes.get(job["provider"], 0) + 1
            self._throttle_strikes[job["provider"]] = strikes
            retry_at = (
                (now + timedelta(seconds=int(outcome.retry_after_s))).isoformat()
                if outcome.retry_after_s
                else None
            )
            if strikes >= self.throttle_circuit_limit:
                self.pause_all(
                    provider=job["provider"],
                    reason=f"Stopped on repeated throttling ({strikes} consecutive throttle responses)",
                )
                return self._finish_fetch(
                    job_id,
                    "paused",
                    reason=f"Stopped on repeated throttling ({strikes} responses); queue paused.",
                    next_action="Wait before resuming or switch to manual intake.",
                    retry_after_utc=retry_at,
                    now_utc=now,
                )
            return self._finish_fetch(
                job_id,
                "transient_error",
                reason=outcome.message or "Rate limited by portal",
                next_action=f"Respect Retry-After ({outcome.retry_after_s or 'unspecified'}s).",
                retry_after_utc=retry_at,
                now_utc=now,
            )

        if code == "login_required":
            # Pause queued jobs on expiry until the user signs in and revalidates.
            self.pause_all(provider=job["provider"], reason="Session expired; re-login required")
            return self._finish_fetch(
                job_id,
                "login_required",
                reason=outcome.message,
                next_action="Sign in locally and revalidate municipality, building and case before resuming.",
                now_utc=now,
            )

        if code in ("offline", "transient_error"):
            return self._finish_fetch(
                job_id,
                code,
                reason=outcome.message,
                next_action="Retry within stored budget once connectivity returns.",
                now_utc=now,
            )

        # Everything else needs a person. A code of its own ("broken_pdf") goes by the state the
        # adapter gave with it ("invalid_pdf").
        named = {
            "html_response": "invalid_pdf",
            "viewer_only": "invalid_pdf",
            "wrong_property": "no_match",
        }
        known = [named.get(c, c) for c in (code, outcome.state)]
        return self._finish_fetch(
            job_id,
            next((c for c in known if c in VALID_JOB_STATES), "policy_blocked"),
            reason=outcome.message,
            next_action=outcome.next_action or "Inspect and resolve manually.",
            now_utc=now,
        )

    def sanitised_failure_report(self) -> dict[str, Any]:
        """Export a sanitised failure summary suitable for rollback/incident diagnostics (no secrets).

        The counts cover every job; `failures` lists the 200 most recent of `failures_total`."""
        fine = ("queued", "verified", "reviewed", "attached")
        with self.catalogue.read_connection() as conn:
            by_state = {
                r["state"]: r["c"]
                for r in conn.execute(
                    "SELECT state, COUNT(*) AS c FROM archive_jobs GROUP BY state ORDER BY state"
                )
            }
            failures = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT job_id, provider, municipality, building_id, state, reason, attempts,
                           updated_at
                    FROM archive_jobs WHERE state NOT IN ({", ".join("?" * len(fine))})
                    ORDER BY updated_at DESC LIMIT 200
                    """,
                    fine,
                )
            ]
        return {
            "generated_at": _now_utc().isoformat(),
            "disabled_providers": sorted(self.policy.disabled_providers),
            "counts_by_state": by_state,
            "failures_total": sum(n for state, n in by_state.items() if state not in fine),
            "failures": failures,
        }
