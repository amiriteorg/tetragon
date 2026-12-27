"""WebLager municipal archive adapter (Tårnby 0185, Dragør 0155)."""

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

IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8", b"RIFF")


class WebLagerAdapter(ArchivePortalAdapter):
    """Assisted WebLager connector handling previous/current names, locked records and viewer checks."""

    provider_name = "weblager"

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
        muni = str(building.get("municipality") or "0185")
        route = self.policy.route_for(muni)
        if route.provider != "weblager" or not route.landing_url or not route.verified_date:
            raise ValueError(
                f"Municipality {muni} is not configured with a verified WebLager route"
            )

        current_names: list[str] = []
        reasons: list[str] = []
        parcel_id = building.get("parcel_id")
        bfe = building.get("bfe_number")
        if bfe:
            reasons.append(f"bfe:{bfe}")
        if parcel_id:
            reasons.append(f"parcel:{parcel_id}")
        for ent in entrances:
            text = (ent.get("address_text") or "").strip()
            if text and text not in current_names:
                current_names.append(text)
            if not parcel_id and ent.get("parcel_id"):
                parcel_id = ent["parcel_id"]
                reasons.append(f"parcel:{parcel_id}")
        if building.get("primary_address") and building["primary_address"] not in current_names:
            current_names.insert(0, building["primary_address"])

        prev_clean = [n.strip() for n in (previous_names or []) if n and n.strip()]
        if current_names:
            reasons.append(f"current_addresses:{len(current_names)}")
        if prev_clean:
            reasons.append(f"previous_names:{len(prev_clean)}")
        if not current_names and not prev_clean:
            reasons.append("no_resolved_entrances")

        return PortalTarget(
            provider="weblager",
            municipality=route.municipality,
            municipality_name=route.municipality_name,
            building_id=str(building["building_id"]),
            route=route,
            address_candidates=tuple(current_names),
            previous_names=tuple(prev_clean),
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
                "provider": "weblager",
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
        all_names = [*target.address_candidates, *target.previous_names]
        return {
            "provider": "weblager",
            "municipality": target.municipality,
            "municipality_name": target.municipality_name,
            "mode": target.permitted_mode,
            "browser_opened": opened,
            "landing_url": landing_url,
            "search_addresses": list(target.address_candidates),
            "previous_names": list(target.previous_names),
            "signin_note": (
                "Follow the municipality's WebLager sign-in path directly in your local browser. "
                "Tetragon never captures credentials, cookies or MitID screens."
            ),
            "instructions": (
                f"Open {landing_url}, search both current and historical street names "
                f"({', '.join(all_names) or 'confirm address'}), verify property ownership/access, "
                "download full source PDFs (not viewer thumbnails) and attach via manual intake."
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
                "next_action": "Open the municipal WebLager page in your browser and use manual PDF intake.",
                "landing_url": target.route.landing_url,
                "candidates": [],
            }
        if self._backend is None:
            return {
                "ok": True,
                "mode": "manual_assisted",
                "state": "manual_selection_required",
                "reason": (
                    "No automated WebLager backend active; search via the municipal entry page "
                    "and import downloaded PDFs manually."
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
                "reason": resp.get("message", f"WebLager returned {status}"),
                "retry_after_s": resp.get("retry_after_s"),
                "next_action": (
                    "Sign in again via the municipal login path and revalidate before resuming."
                    if status == "login_required"
                    else "Locked records stay unavailable; do not retry."
                    if status == "locked"
                    else "Use manual PDF intake."
                ),
                "candidates": [],
            }

        parsed: list[dict[str, Any]] = []
        for raw in resp.get("cases") or []:
            cand = PortalCaseCandidate(
                provider="weblager",
                municipality=target.municipality,
                external_case_id=str(raw["external_case_id"]),
                title=str(raw.get("title") or ""),
                case_date=raw.get("case_date"),
                case_kind=str(raw.get("case_kind") or "unknown"),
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
            "locked_case_count": sum(1 for c in parsed if c["locked"]),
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
                next_action="Download the PDF manually from WebLager and run manual intake.",
            )

        if not selection.session_token_valid:
            return AcquireOutcome(
                ok=False,
                state="login_required",
                failure_code="login_required",
                message="WebLager session expired before download.",
                next_action="Sign in again via the municipal entry page and revalidate before resuming.",
            )

        # Match against BOTH current entrances AND verified previous street names.
        entrances = [
            {"address_text": addr} for addr in (*target.address_candidates, *target.previous_names)
        ]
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
                    f"Refusing WebLager attachment: case {selection.external_case_id} did not "
                    f"verify against property or entrances ({match['match_reason']})."
                ),
                next_action="Verify property ID or entrance name before attaching.",
                details={"property_match": match},
            )

        if self._backend is None:
            return AcquireOutcome(
                ok=False,
                state="policy_blocked",
                failure_code="manual_download_required",
                message="No live WebLager transport configured; use manual local PDF intake.",
                next_action="Download the source PDF in your browser and select it in Sources.",
            )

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
        if status == "locked":
            return AcquireOutcome(
                ok=False,
                state="locked",
                failure_code="locked",
                message=resp.get(
                    "message", "Document is locked in WebLager and remains unavailable."
                ),
                next_action="Do not retry locked records; request municipal access if authorised.",
            )
        if status != "ok":
            return AcquireOutcome(
                ok=False,
                state=status,
                failure_code=status,
                message=resp.get("message", f"WebLager download returned {status}"),
                retry_after_s=resp.get("retry_after_s"),
                next_action=(
                    "Sign in again locally and revalidate before resuming."
                    if status in ("login_required", "cancelled")
                    else "Do not retry denied records; use manual intake."
                    if status in ("denied", "challenge_required")
                    else "Retry later respecting Retry-After."
                ),
            )

        # Explicitly refuse viewer thumbnails masquerading as a source PDF.
        if resp.get("is_viewer_thumbnail") or str(resp.get("content_type", "")).lower().startswith(
            "image/"
        ):
            return AcquireOutcome(
                ok=False,
                state="viewer_only",
                failure_code="viewer_only",
                message="Portal returned a viewer thumbnail instead of a source PDF; refusing to treat it as an original drawing.",
                next_action="Request or download the actual PDF original from the municipality.",
            )

        raw_bytes = resp.get("bytes")
        if not isinstance(raw_bytes, (bytes, bytearray)) or any(
            bytes(raw_bytes).startswith(sig) for sig in IMAGE_SIGNATURES
        ):
            return AcquireOutcome(
                ok=False,
                state="viewer_only",
                failure_code="viewer_only",
                message="Received image/thumbnail bytes instead of a source PDF.",
                next_action="Obtain the actual PDF document rather than a viewer thumbnail.",
            )

        try:
            staged = stage_downloaded_bytes(
                catalogue=self.catalogue,
                policy=self.policy,
                data=bytes(raw_bytes),
                original_filename=resp.get("filename") or f"{selection.external_document_id}.pdf",
                building_id=target.building_id,
                municipality=target.municipality,
                provider="weblager",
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
                next_action="Check portal sign-in state or download the PDF manually.",
            )

        return AcquireOutcome(
            ok=True,
            state="verified",
            message="WebLager PDF validated and staged.",
            acquisition=staged["acquisition"],
            case=staged["case"],
            document=staged["document"],
            building_link=staged["building_link"],
            details={"inspection": staged["inspection"], "property_match": match},
        )
