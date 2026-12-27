"""FilArkiv municipal archive adapter (København 0101, Frederiksberg 0147)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from tetragon.archives.adapters import (
    AcquireOutcome,
    ArchivePortalAdapter,
    PortalCaseCandidate,
    PortalSelection,
    PortalTarget,
)
from tetragon.archives.catalogue import ArchiveCatalogue
from tetragon.archives.intake import (
    IntakeError,
    evaluate_property_match,
    stage_downloaded_bytes,
)
from tetragon.archives.policy import ArchivePolicy, sanitize_landing_url

FILARKIV_MUNICIPALITIES = frozenset({"0101", "0147"})


class FilArkivAdapter(ArchivePortalAdapter):
    """Assisted FilArkiv connector with strict property verification and local-only sign-in."""

    provider_name = "filarkiv"

    def __init__(self, policy: ArchivePolicy, catalogue: ArchiveCatalogue, *, backend=None):
        super().__init__(policy, catalogue)
        self._backend = backend

    def resolve_target(
        self,
        building: dict[str, Any],
        entrances: list[dict[str, Any]],
        *,
        previous_names: list[str] | None = None,
    ) -> PortalTarget:
        muni = str(building.get("municipality") or "0101")
        route = self.policy.route_for(muni)
        if route.provider != "filarkiv" or not route.landing_url or not route.verified_date:
            raise ValueError(
                f"Municipality {muni} is not configured with a verified FilArkiv route"
            )

        candidates: list[str] = []
        reasons: list[str] = []
        parcel_id = building.get("parcel_id")
        bfe = building.get("bfe_number")
        if bfe:
            reasons.append(f"bfe:{bfe}")
        if parcel_id:
            reasons.append(f"parcel:{parcel_id}")
        for ent in entrances:
            text = (ent.get("address_text") or "").strip()
            if text and text not in candidates:
                candidates.append(text)
            if not parcel_id and ent.get("parcel_id"):
                parcel_id = ent["parcel_id"]
                reasons.append(f"parcel:{parcel_id}")
        if building.get("primary_address") and building["primary_address"] not in candidates:
            candidates.insert(0, building["primary_address"])
        if candidates:
            reasons.append(f"entrances:{len(candidates)}")
        else:
            reasons.append("no_resolved_entrances")

        return PortalTarget(
            provider="filarkiv",
            municipality=route.municipality,
            municipality_name=route.municipality_name,
            building_id=str(building["building_id"]),
            route=route,
            address_candidates=tuple(candidates),
            previous_names=tuple(previous_names or ()),
            cadastral_id=parcel_id,
            bfe_number=bfe,
            matching_reasons=tuple(reasons),
            permitted_mode=route.permitted_mode,
        )

    def open_case_search(
        self,
        target: PortalTarget,
        *,
        launch_browser: bool = False,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        check = self.policy.check_action(target.municipality, "open_portal", now_utc=now_utc)
        if not check["allowed"]:
            return {
                "provider": "filarkiv",
                "mode": "manual",
                "browser_opened": False,
                "landing_url": None,
                "reason": check["reason"],
                "instructions": (
                    "Provider disabled or unverified; import a locally downloaded PDF manually."
                ),
            }
        landing_url = sanitize_landing_url(target.route.landing_url)
        opened = (
            self._open_local_browser(landing_url) if (launch_browser and landing_url) else False
        )
        return {
            "provider": "filarkiv",
            "municipality": target.municipality,
            "municipality_name": target.municipality_name,
            "mode": target.permitted_mode,
            "browser_opened": opened,
            "landing_url": landing_url,
            "search_addresses": list(target.address_candidates),
            "signin_note": (
                "Sign in directly in your local browser (MitID/public access stays with you). "
                "Tetragon never captures passwords, cookies, browser profiles or MitID screens."
            ),
            "instructions": (
                f"Open {landing_url}, search all building entrances "
                f"({', '.join(target.address_candidates) or 'confirm address'}), verify the "
                "property before downloading original and alteration PDFs, then attach via manual intake."
            ),
        }

    def list_candidates(
        self,
        target: PortalTarget,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        check = self.policy.check_action(target.municipality, "search", now_utc=now_utc)
        if not check["allowed"]:
            return {
                "ok": False,
                "mode": "manual",
                "state": check.get("code") or "policy_blocked",
                "reason": check["reason"],
                "next_action": "Open official archive in your browser and use manual PDF intake.",
                "landing_url": target.route.landing_url,
                "candidates": [],
            }
        if self._backend is None:
            return {
                "ok": True,
                "mode": "manual_assisted",
                "state": "manual_selection_required",
                "reason": (
                    "No automated FilArkiv backend active; inspect the official archive in a "
                    "visible browser and select your downloaded PDFs."
                ),
                "landing_url": target.route.landing_url,
                "candidates": [],
            }

        resp = self._backend.list_cases(target)
        status = resp.get("status", "ok")
        if status != "ok":
            return {
                "ok": False,
                "mode": "manual",
                "state": status,
                "reason": resp.get("message", f"FilArkiv returned {status}"),
                "retry_after_s": resp.get("retry_after_s"),
                "next_action": (
                    "Sign in again in your local browser and revalidate before resuming."
                    if status == "login_required"
                    else "Use manual PDF intake or wait for rate-limit window."
                ),
                "candidates": [],
            }

        raw_cases = resp.get("cases") or []
        parsed: list[dict[str, Any]] = []
        for raw in raw_cases:
            kind = str(raw.get("case_kind") or "unknown")
            if kind == "unknown":
                title_l = str(raw.get("title") or "").lower()
                if any(w in title_l for w in ("opførelse", "nybygning", "original")):
                    kind = "original"
                elif any(w in title_l for w in ("ombygning", "tilbygning", "altan", "ændring")):
                    kind = "alteration"
            cand = PortalCaseCandidate(
                provider="filarkiv",
                municipality=target.municipality,
                external_case_id=str(raw["external_case_id"]),
                title=str(raw.get("title") or ""),
                case_date=raw.get("case_date"),
                case_kind=kind,
                property_cadastral_id=raw.get("property_cadastral_id"),
                property_bfe=raw.get("property_bfe"),
                matched_address=str(raw.get("matched_address") or ""),
                documents=tuple(raw.get("documents") or ()),
                locked=bool(raw.get("locked", False)),
                landing_url=sanitize_landing_url(
                    raw.get("landing_url") or target.route.landing_url
                ),
            )
            parsed.append(cand.to_dict())

        return {
            "ok": True,
            "mode": target.permitted_mode,
            "state": "matched" if parsed else "no_match",
            "municipality": target.municipality,
            "building_id": target.building_id,
            "has_original_case": any(c["case_kind"] == "original" for c in parsed),
            "has_alteration_case": any(c["case_kind"] == "alteration" for c in parsed),
            "candidates": parsed,
        }

    def acquire(
        self,
        selection: PortalSelection,
        *,
        now_utc: datetime | None = None,
    ) -> AcquireOutcome:
        target = selection.target
        check = self.policy.check_action(target.municipality, "download", now_utc=now_utc)
        if not check["allowed"]:
            return AcquireOutcome(
                ok=False,
                state=check.get("code") or "policy_blocked",
                failure_code=check.get("code") or "policy_blocked",
                message=check["reason"],
                next_action="Download the PDF manually from the official portal and run manual intake.",
            )

        if not selection.session_token_valid:
            return AcquireOutcome(
                ok=False,
                state="login_required",
                failure_code="login_required",
                message="Portal session expired before retrieval.",
                next_action="Sign in locally and revalidate municipality, building and case before resuming.",
            )

        # Verify property match BEFORE fetching document bytes.
        entrances = [{"address_text": addr} for addr in target.address_candidates]
        match = evaluate_property_match(
            building_id=target.building_id,
            building_parcel_id=target.cadastral_id,
            building_bfe=target.bfe_number,
            building_entrances=entrances,
            candidate_parcel_id=selection.property_cadastral_id,
            candidate_bfe=selection.property_bfe,
            candidate_address=selection.matched_address,
        )
        if not match["sufficient"]:
            return AcquireOutcome(
                ok=False,
                state="wrong_property",
                failure_code="wrong_property",
                message=(
                    f"Refusing attachment: candidate case {selection.external_case_id} did not "
                    f"pass property verification ({match['match_reason']})."
                ),
                next_action="Verify property/cadastral ID or confirmed entrance before attaching.",
                details={"property_match": match},
            )

        if self._backend is None:
            return AcquireOutcome(
                ok=False,
                state="policy_blocked",
                failure_code="manual_download_required",
                message="No live FilArkiv transport configured; use manual local PDF intake.",
                next_action="Download the document in your browser and select it in Sources.",
            )

        # If a prior session was active, confirm municipality/building/case match after revalidation.
        if self._session_open and (
            self._session_municipality != target.municipality
            or self._session_building_id != target.building_id
            or self._session_case_id != selection.external_case_id
        ):
            return AcquireOutcome(
                ok=False,
                state="login_required",
                failure_code="session_revalidation_required",
                message="Session context differs from selected municipality, building or case.",
                next_action="Revalidate municipality, building and case before resuming.",
            )

        resp = self._backend.download_document(selection)
        status = resp.get("status", "ok")
        if status != "ok":
            return AcquireOutcome(
                ok=False,
                state=status,
                failure_code=status,
                message=resp.get("message", f"FilArkiv download returned {status}"),
                retry_after_s=resp.get("retry_after_s"),
                next_action=(
                    "Sign in again locally and revalidate before resuming."
                    if status in ("login_required", "cancelled")
                    else "Do not retry denied or locked records; check access rights or use manual intake."
                    if status in ("locked", "denied", "challenge_required")
                    else "Retry later respecting Retry-After."
                ),
            )

        raw_bytes = resp.get("bytes")
        if not isinstance(raw_bytes, (bytes, bytearray)):
            return AcquireOutcome(
                ok=False,
                state="invalid_pdf",
                failure_code="invalid_pdf",
                message="FilArkiv response contained no PDF bytes.",
                next_action="Download manually and inspect the file.",
            )

        try:
            staged = stage_downloaded_bytes(
                catalogue=self.catalogue,
                policy=self.policy,
                data=bytes(raw_bytes),
                original_filename=resp.get("filename") or f"{selection.external_document_id}.pdf",
                building_id=target.building_id,
                municipality=target.municipality,
                provider="filarkiv",
                case_title=selection.case_title,
                external_case_id=selection.external_case_id,
                document_title=selection.document_title,
                external_document_id=selection.external_document_id,
                document_date=selection.document_date,
                provider_version=selection.provider_version,
                landing_url=target.route.landing_url,
                property_match=match,
            )
        except IntakeError as exc:
            return AcquireOutcome(
                ok=False,
                state=exc.code if exc.code in ("html_response", "invalid_pdf") else "invalid_pdf",
                failure_code=exc.code,
                message=str(exc),
                next_action="Verify portal login state or download the PDF manually.",
            )

        return AcquireOutcome(
            ok=True,
            state="verified",
            message="FilArkiv PDF validated and staged.",
            acquisition=staged["acquisition"],
            case=staged["case"],
            document=staged["document"],
            building_link=staged["building_link"],
            details={"inspection": staged["inspection"], "property_match": match},
        )
