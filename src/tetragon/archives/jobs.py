"""Durable, policy-checked batch archive retrieval queue (TG-09)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from tetragon.archives.adapters import (
    NON_RETRYABLE_FAILURES,
    ArchivePortalAdapter,
    PortalSelection,
    PortalTarget,
)
from tetragon.archives.catalogue import ArchiveCatalogue, safe_entity_id
from tetragon.archives.policy import ArchivePolicy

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
            job_id, "queued", reason="Resumed after policy re-check", next_action=""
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
        increment_attempts: bool = False,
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
                    attempts = attempts + ?,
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
                    1 if increment_attempts else 0,
                    now,
                    job_id,
                ),
            )
            return self._hydrate(
                conn.execute("SELECT * FROM archive_jobs WHERE job_id = ?", (job_id,)).fetchone()
            )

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
        if job["state"] in (
            "cancelled",
            "paused",
            "locked",
            "withdrawn",
            "retention_expired",
            "attached",
        ):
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

        # Enforce max active transfers per provider (default 1, or stricter policy limit).
        max_concurrent = min(1, int(check.get("max_concurrent", 1)))
        with self.catalogue.read_connection() as conn:
            active = conn.execute(
                "SELECT COUNT(*) AS c FROM archive_jobs WHERE provider = ? AND state = 'fetching' AND job_id != ?",
                (job["provider"], job_id),
            ).fetchone()["c"]
        if active >= max_concurrent:
            return self._set_state(
                job_id,
                "queued",
                reason="Waiting for active transfer slot on provider (concurrency limit = 1)",
                now_utc=now,
            )

        # Deduplicate retrieval by (provider, provider_version) if already verified in catalogue,
        # while retaining every building link!
        if job.get("provider_version"):
            with self.catalogue.read_connection() as conn:
                prior = conn.execute(
                    """
                    SELECT a.acquisition_id, a.case_id, a.document_id, a.sha256
                    FROM acquisitions a
                    JOIN archive_documents d ON d.document_id = a.document_id
                    WHERE a.provider = ? AND d.provider_version = ? AND a.retention_status = 'active'
                    LIMIT 1
                    """,
                    (job["provider"], job["provider_version"]),
                ).fetchone()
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

        if job["attempts"] >= job["max_attempts"]:
            return self._set_state(
                job_id,
                "transient_error",
                reason=f"Retry budget exhausted ({job['attempts']}/{job['max_attempts']})",
                next_action="Inspect failure and resume manually or import PDF locally.",
                now_utc=now,
            )

        self._set_state(
            job_id, "fetching", reason="Fetching document", increment_attempts=True, now_utc=now
        )
        outcome = adapter.acquire(selection, now_utc=now)

        if outcome.ok and outcome.acquisition is not None:
            self._throttle_strikes[job["provider"]] = 0
            return self._set_state(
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
                return self._set_state(
                    job_id,
                    "paused",
                    reason=f"Stopped on repeated throttling ({strikes} responses); queue paused.",
                    next_action="Wait before resuming or switch to manual intake.",
                    retry_after_utc=retry_at,
                    now_utc=now,
                )
            return self._set_state(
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
            return self._set_state(
                job_id,
                "login_required",
                reason=outcome.message,
                next_action="Sign in locally and revalidate municipality, building and case before resuming.",
                now_utc=now,
            )

        if code in ("offline", "transient_error"):
            return self._set_state(
                job_id,
                code,
                reason=outcome.message,
                next_action="Retry within stored budget once connectivity returns.",
                now_utc=now,
            )

        # Map all non-retryable failures explicitly without retrying.
        mapped = (
            code
            if code in VALID_JOB_STATES
            else "policy_blocked"
            if code in ("permission_expired", "provider_disabled", "denied", "challenge_required")
            else "invalid_pdf"
            if code in ("html_response", "viewer_only")
            else "no_match"
            if code == "wrong_property"
            else "policy_blocked"
        )
        assert code in NON_RETRYABLE_FAILURES or mapped in VALID_JOB_STATES
        return self._set_state(
            job_id,
            mapped,
            reason=outcome.message,
            next_action=outcome.next_action or "Inspect and resolve manually.",
            now_utc=now,
        )

    def sanitised_failure_report(self) -> dict[str, Any]:
        """Export a sanitised failure summary suitable for rollback/incident diagnostics (no secrets)."""
        jobs = self.list_jobs(limit=200)
        by_state: dict[str, int] = {}
        failures = []
        for j in jobs:
            by_state[j["state"]] = by_state.get(j["state"], 0) + 1
            if j["state"] not in ("queued", "verified", "reviewed", "attached"):
                failures.append(
                    {
                        "job_id": j["job_id"],
                        "provider": j["provider"],
                        "municipality": j["municipality"],
                        "building_id": j["building_id"],
                        "state": j["state"],
                        "reason": j["reason"],
                        "attempts": j["attempts"],
                        "updated_at": j["updated_at"],
                    }
                )
        return {
            "generated_at": _now_utc().isoformat(),
            "disabled_providers": sorted(self.policy.disabled_providers),
            "counts_by_state": by_state,
            "failures": failures,
        }
