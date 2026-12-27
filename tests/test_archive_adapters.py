"""Tests for TG-06, TG-07 and TG-09: FilArkiv & WebLager adapters (synthetic) and batch queue."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from test_archive_intake import make_synthetic_pdf

from tetragon.archives import (
    ArchiveBatchQueue,
    ArchiveCatalogue,
    ArchivePolicy,
    AuthorisationBasis,
    FilArkivAdapter,
    PortalSelection,
    WebLagerAdapter,
)

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


class FakePortalBackend:
    """Synthetic portal backend (zero live network calls in CI)."""

    def __init__(self, *, cases=None, download_responses=None):
        self.cases = cases or []
        self.download_responses = list(download_responses or [])
        self.download_calls = 0

    def list_cases(self, target):
        if isinstance(self.cases, dict):
            return self.cases
        return {"status": "ok", "cases": self.cases}

    def download_document(self, selection):
        self.download_calls += 1
        if self.download_responses:
            return self.download_responses.pop(0)
        return {
            "status": "ok",
            "filename": f"{selection.external_document_id}.pdf",
            "bytes": make_synthetic_pdf([{"text": "Etageplan 1:100"}]),
        }


def _policy_with_batch(municipality: str, expiry: str = "2026-12-31") -> ArchivePolicy:
    policy = ArchivePolicy.default()
    route = policy.route_for(municipality)
    policy.routes[municipality] = type(route)(
        **{
            **route.__dict__,
            "permitted_mode": "batch",
            "allow_search": True,
            "allow_download": True,
            "authorisation": AuthorisationBasis(
                municipality=municipality,
                scope=f"Synthetic pilot {municipality}",
                permitted_actions=("search", "download", "batch_download"),
                evidence_ref="synthetic-pilot-ref",
                review_or_expiry_date=expiry,
                max_concurrent=1,
            ),
        }
    )
    return policy


def test_filarkiv_synthetic_cases_wrong_property_expiry_cancellation_and_close(tmp_path):
    cat = ArchiveCatalogue(tmp_path)
    policy = _policy_with_batch("0101")
    backend = FakePortalBackend(
        cases=[
            {
                "external_case_id": "FA-1904",
                "title": "Opførelse af etageejendom",
                "case_date": "1904-03-01",
                "property_cadastral_id": "parcel-101",
                "matched_address": "Bredgade 10, 1260 København K",
                "documents": [{"external_document_id": "doc-orig", "title": "Etageplan"}],
            },
            {
                "external_case_id": "FA-1988",
                "title": "Ombygning og altaner",
                "case_date": "1988-06-15",
                "property_cadastral_id": "parcel-101",
                "matched_address": "Bredgade 12, 1260 København K",
                "documents": [{"external_document_id": "doc-alt", "title": "Altanforslag"}],
            },
        ],
        download_responses=[
            {
                "status": "ok",
                "filename": "etageplan_1904.pdf",
                "bytes": make_synthetic_pdf([{"text": "Etageplan 1:100"}]),
            },
            {"status": "cancelled", "message": "User cancelled MitID login"},
        ],
    )
    adapter = FilArkivAdapter(policy, cat, backend=backend)
    building = {
        "building_id": "bldg-cph-1",
        "municipality": "0101",
        "parcel_id": "parcel-101",
        "primary_address": "Bredgade 10, 1260 København K",
    }
    entrances = [
        {"husnummer_id": "h1", "address_text": "Bredgade 10, 1260 København K"},
        {"husnummer_id": "h2", "address_text": "Bredgade 12, 1260 København K"},
    ]
    target = adapter.resolve_target(building, entrances)
    assert len(target.address_candidates) == 2
    assert target.route.landing_url == "https://public.filarkiv.dk/101"

    # Manual instructions without auto-launching browser
    opened = adapter.open_case_search(target, launch_browser=False, now_utc=NOW)
    assert opened["browser_opened"] is False
    assert opened["landing_url"] == "https://public.filarkiv.dk/101"

    listed = adapter.list_candidates(target, now_utc=NOW)
    assert listed["ok"] is True
    assert listed["has_original_case"] is True and listed["has_alteration_case"] is True

    # Wrong property rejected before downloading anything
    wrong_sel = PortalSelection(
        target=target,
        external_case_id="FA-OTHER",
        external_document_id="doc-wrong",
        property_cadastral_id="parcel-999",
        matched_address="Bredgade 99, 1260 København K",
    )
    wrong = adapter.acquire(wrong_sel, now_utc=NOW)
    assert wrong.ok is False and wrong.failure_code == "wrong_property"
    assert backend.download_calls == 0

    # Valid property acquires and stages PDF cleanly
    good_sel = PortalSelection(
        target=target,
        external_case_id="FA-1904",
        external_document_id="doc-orig",
        case_title="Opførelse af etageejendom",
        document_title="Etageplan",
        document_date="1904-03-01",
        provider_version="v1",
        property_cadastral_id="parcel-101",
        matched_address="Bredgade 10, 1260 København K",
    )
    ok_res = adapter.acquire(good_sel, now_utc=NOW)
    assert ok_res.ok is True and ok_res.acquisition is not None

    # Expired session stops cleanly
    expired_sel = PortalSelection(
        target=target,
        external_case_id="FA-1904",
        external_document_id="doc-orig",
        property_cadastral_id="parcel-101",
        session_token_valid=False,
    )
    exp = adapter.acquire(expired_sel, now_utc=NOW)
    assert exp.ok is False and exp.failure_code == "login_required"

    # Revalidation prevents resuming against a mismatched case
    adapter.revalidate_session(
        municipality="0101", building_id="bldg-cph-1", external_case_id="FA-1988"
    )
    mismatch = adapter.acquire(good_sel, now_utc=NOW)
    assert mismatch.ok is False and mismatch.failure_code == "session_revalidation_required"

    # Revalidate to matching case and handle login cancellation
    adapter.revalidate_session(
        municipality="0101", building_id="bldg-cph-1", external_case_id="FA-1904"
    )
    cancelled = adapter.acquire(good_sel, now_utc=NOW)
    assert cancelled.ok is False and cancelled.failure_code == "cancelled"

    # Permission expiry blocks retrieval
    after_expiry = NOW + timedelta(days=10)
    perm_exp = adapter.acquire(good_sel, now_utc=after_expiry)
    assert perm_exp.ok is False and perm_exp.failure_code == "permission_expired"

    closed = adapter.close_session()
    assert closed["closed"] is True and closed["was_open"] is True


def test_weblager_previous_names_locked_case_and_viewer_thumbnail_rejection(tmp_path):
    cat = ArchiveCatalogue(tmp_path)
    policy = _policy_with_batch("0185")
    backend = FakePortalBackend(
        cases=[
            {
                "external_case_id": "WL-1934",
                "title": "Ejendom på tidligere vejnavn",
                "matched_address": "Gammel Amagervej 12, 2770 Kastrup",
                "locked": False,
                "documents": [
                    {"external_document_id": "d-thumb", "title": "Preview"},
                    {"external_document_id": "d-lock", "title": "Fortroligt bilag"},
                    {"external_document_id": "d-pdf", "title": "Normalplan"},
                ],
            }
        ],
        download_responses=[
            # Viewer thumbnail (PNG bytes) must NEVER be accepted as source PDF!
            {
                "status": "ok",
                "filename": "thumb.png",
                "content_type": "image/png",
                "is_viewer_thumbnail": True,
                "bytes": b"\x89PNG\r\n\x1a\nfake-thumbnail",
            },
            # Locked document returns typed locked state (must not be retried)
            {"status": "locked", "message": "Locked document in WebLager"},
            # Real PDF succeeds
            {
                "status": "ok",
                "filename": "normalplan_1934.pdf",
                "bytes": make_synthetic_pdf([{"text": "Normalplan 1:100"}]),
            },
        ],
    )
    adapter = WebLagerAdapter(policy, cat, backend=backend)
    target = adapter.resolve_target(
        {"building_id": "bldg-tby-1", "municipality": "0185"},
        [{"address_text": "Amager Landevej 12, 2770 Kastrup"}],
        previous_names=["Gammel Amagervej 12, 2770 Kastrup"],
    )
    assert target.route.landing_url == "https://weblager.dk/municipality/185/45"
    assert "Gammel Amagervej 12, 2770 Kastrup" in target.previous_names

    listed = adapter.list_candidates(target, now_utc=NOW)
    assert listed["ok"] is True and len(listed["candidates"]) == 1

    # Previous street name passes property match verification
    thumb_sel = PortalSelection(
        target=target,
        external_case_id="WL-1934",
        external_document_id="d-thumb",
        matched_address="Gammel Amagervej 12, 2770 Kastrup",
    )
    thumb = adapter.acquire(thumb_sel, now_utc=NOW)
    assert thumb.ok is False and thumb.failure_code == "viewer_only"

    lock_sel = PortalSelection(
        target=target,
        external_case_id="WL-1934",
        external_document_id="d-lock",
        matched_address="Gammel Amagervej 12, 2770 Kastrup",
    )
    locked = adapter.acquire(lock_sel, now_utc=NOW)
    assert locked.ok is False and locked.failure_code == "locked"

    pdf_sel = PortalSelection(
        target=target,
        external_case_id="WL-1934",
        external_document_id="d-pdf",
        case_title="Ejendom på tidligere vejnavn",
        document_title="Normalplan",
        provider_version="wl-v1",
        matched_address="Gammel Amagervej 12, 2770 Kastrup",
    )
    good = adapter.acquire(pdf_sel, now_utc=NOW)
    assert good.ok is True and good.acquisition is not None

    # Sanitised provider test record persists without secrets
    rec = cat.record_provider_test(
        {
            "municipality": "0185",
            "provider": "weblager",
            "public_route": "https://weblager.dk/municipality/185/45",
            "permitted_mode": "manual",
            "signin_type": "municipal_entry",
            "address_resolution": "current_and_previous_names",
            "download_action": "manual_pdf",
            "delivered_kind": "pdf",
            "is_live": False,
        }
    )
    assert rec["is_live"] is False and len(cat.list_provider_tests("0185")) == 1


def test_batch_queue_policy_dedupe_throttling_pause_resume_kill_switch_and_withdrawal(tmp_path):
    cat = ArchiveCatalogue(tmp_path)
    policy = _policy_with_batch("0101")
    queue = ArchiveBatchQueue(cat, policy, throttle_circuit_limit=2)

    # Rejects apartment-unit tasks
    with pytest.raises(ValueError, match="apartment"):
        queue.enqueue(
            provider="filarkiv",
            municipality="0101",
            building_id="b1",
            case_id="c1",
            document_id="d1",
            entity_kind="enhed",
        )

    # Enqueue two buildings sharing the same document version
    j1 = queue.enqueue(
        provider="filarkiv",
        municipality="0101",
        building_id="b1",
        case_id="FA-1",
        document_id="doc-1",
        provider_version="ver-42",
        now_utc=NOW,
    )
    j2 = queue.enqueue(
        provider="filarkiv",
        municipality="0101",
        building_id="b2",
        case_id="FA-1",
        document_id="doc-1",
        provider_version="ver-42",
        now_utc=NOW,
    )
    assert j1["state"] == "queued" and j2["state"] == "queued"

    # Throttling respects Retry-After and stops queue on repeated throttling
    throttle_backend = FakePortalBackend(
        download_responses=[
            {"status": "throttled", "retry_after_s": 60, "message": "429 Too Many Requests"},
            {"status": "throttled", "retry_after_s": 120, "message": "429 Too Many Requests"},
        ]
    )
    adapter = FilArkivAdapter(policy, cat, backend=throttle_backend)
    target1 = adapter.resolve_target(
        {"building_id": "b1", "municipality": "0101", "parcel_id": "p1"},
        [{"address_text": "Bredgade 10, 1260 København K"}],
    )
    sel1 = PortalSelection(
        target=target1,
        external_case_id="FA-1",
        external_document_id="doc-1",
        provider_version="ver-42",
        property_cadastral_id="p1",
    )
    r1 = queue.execute_job(
        j1["job_id"], adapter=adapter, target=target1, selection=sel1, now_utc=NOW
    )
    assert r1["state"] == "transient_error" and r1["retry_after_utc"] is not None

    # Before Retry-After elapses, execute_job does not hit backend again
    still_waiting = queue.execute_job(
        j1["job_id"],
        adapter=adapter,
        target=target1,
        selection=sel1,
        now_utc=NOW + timedelta(seconds=10),
    )
    assert still_waiting["attempts"] == 1

    # Second throttle triggers circuit breaker and pauses the provider queue
    r2 = queue.execute_job(
        j1["job_id"],
        adapter=adapter,
        target=target1,
        selection=sel1,
        now_utc=NOW + timedelta(seconds=65),
    )
    assert r2["state"] == "paused"
    assert queue.get_job(j2["job_id"])["state"] == "paused"

    # Resume jobs and succeed on j1; j2 deduplicates by provider_version without re-fetching!
    queue.resume_job(j1["job_id"], now_utc=NOW + timedelta(seconds=200))
    queue.resume_job(j2["job_id"], now_utc=NOW + timedelta(seconds=200))
    ok_backend = FakePortalBackend(
        download_responses=[
            {
                "status": "ok",
                "filename": "block_plan.pdf",
                "bytes": make_synthetic_pdf([{"text": "Etageplan 1:100"}]),
            }
        ]
    )
    ok_adapter = FilArkivAdapter(policy, cat, backend=ok_backend)
    done1 = queue.execute_job(
        j1["job_id"],
        adapter=ok_adapter,
        target=target1,
        selection=sel1,
        now_utc=NOW + timedelta(seconds=200),
    )
    assert done1["state"] == "verified" and ok_backend.download_calls == 1

    target2 = ok_adapter.resolve_target(
        {"building_id": "b2", "municipality": "0101", "parcel_id": "p1"},
        [{"address_text": "Bredgade 12, 1260 København K"}],
    )
    sel2 = PortalSelection(
        target=target2,
        external_case_id="FA-1",
        external_document_id="doc-1",
        provider_version="ver-42",
        property_cadastral_id="p1",
    )
    done2 = queue.execute_job(
        j2["job_id"],
        adapter=ok_adapter,
        target=target2,
        selection=sel2,
        now_utc=NOW + timedelta(seconds=201),
    )
    assert done2["state"] == "verified"
    assert ok_backend.download_calls == 1  # Deduplicated!
    # Both buildings linked to the acquisition
    cands = cat.list_candidates(building_id="b2")
    assert cands["total"] == 1

    # Withdrawal suspends reuse without deleting original file
    withdrawn = queue.mark_withdrawn_or_expired(done1["acquisition_id"], status="withdrawn")
    assert withdrawn["retention_status"] == "withdrawn"
    assert withdrawn["original_deleted"] is False
    assert (
        cat.directory / cat.get_acquisition(done1["acquisition_id"])["staged_relpath"]
    ).is_file()

    # Per-provider off switch blocks future execution and appears in sanitised failure report
    policy.set_provider_disabled("filarkiv", True)
    j3 = queue.enqueue(
        provider="filarkiv",
        municipality="0101",
        building_id="b3",
        case_id="FA-2",
        document_id="doc-2",
        now_utc=NOW,
    )
    assert j3["state"] == "policy_blocked"
    report = queue.sanitised_failure_report()
    assert "filarkiv" in report["disabled_providers"]
    assert report["counts_by_state"]["policy_blocked"] >= 1
