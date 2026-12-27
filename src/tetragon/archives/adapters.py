"""Typed municipal archive portal adapter contract. No credential, cookie or MitID capture."""

from __future__ import annotations

import webbrowser
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from tetragon.archives.catalogue import ArchiveCatalogue
from tetragon.archives.policy import ArchivePolicy, MunicipalArchiveRoute

# Failures that MUST NOT be retried automatically (denials, locks, challenges, policy blocks).
NON_RETRYABLE_FAILURES = frozenset(
    {
        "login_required",
        "policy_blocked",
        "permission_expired",
        "provider_disabled",
        "locked",
        "denied",
        "wrong_property",
        "viewer_only",
        "invalid_pdf",
        "html_response",
        "cancelled",
        "challenge_required",
        "no_match",
        "no_drawing",
        "withdrawn",
        "retention_expired",
    }
)


@dataclass(frozen=True)
class PortalTarget:
    """Verified municipal portal target and candidate entrance addresses for one building."""

    provider: str
    municipality: str
    municipality_name: str
    building_id: str
    route: MunicipalArchiveRoute
    address_candidates: tuple[str, ...]
    previous_names: tuple[str, ...] = ()
    cadastral_id: str | None = None
    bfe_number: str | None = None
    matching_reasons: tuple[str, ...] = ()
    permitted_mode: str = "manual"

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "municipality": self.municipality,
            "municipality_name": self.municipality_name,
            "building_id": self.building_id,
            "landing_url": self.route.landing_url,
            "verified_date": self.route.verified_date,
            "permitted_mode": self.permitted_mode,
            "address_candidates": list(self.address_candidates),
            "previous_names": list(self.previous_names),
            "cadastral_id": self.cadastral_id,
            "bfe_number": self.bfe_number,
            "matching_reasons": list(self.matching_reasons),
        }


@dataclass(frozen=True)
class PortalCaseCandidate:
    provider: str
    municipality: str
    external_case_id: str
    title: str
    case_date: str | None = None
    case_kind: str = "unknown"  # "original" | "alteration" | "unknown"
    property_cadastral_id: str | None = None
    property_bfe: str | None = None
    matched_address: str = ""
    documents: tuple[dict[str, Any], ...] = ()
    locked: bool = False
    landing_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "municipality": self.municipality,
            "external_case_id": self.external_case_id,
            "title": self.title,
            "case_date": self.case_date,
            "case_kind": self.case_kind,
            "property_cadastral_id": self.property_cadastral_id,
            "property_bfe": self.property_bfe,
            "matched_address": self.matched_address,
            "documents": [dict(d) for d in self.documents],
            "locked": self.locked,
            "landing_url": self.landing_url,
        }


@dataclass(frozen=True)
class PortalSelection:
    target: PortalTarget
    external_case_id: str
    external_document_id: str
    case_title: str = ""
    document_title: str = ""
    document_date: str | None = None
    provider_version: str = ""
    property_cadastral_id: str | None = None
    property_bfe: str | None = None
    matched_address: str = ""
    session_token_valid: bool = True  # Logical session-active flag only; never stores secret tokens


@dataclass
class AcquireOutcome:
    ok: bool
    state: str
    failure_code: str = ""
    message: str = ""
    next_action: str = ""
    retry_after_s: int | None = None
    acquisition: dict[str, Any] | None = None
    case: dict[str, Any] | None = None
    document: dict[str, Any] | None = None
    building_link: dict[str, Any] | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "state": self.state,
            "failure_code": self.failure_code,
            "message": self.message,
            "next_action": self.next_action,
            "retry_after_s": self.retry_after_s,
            "acquisition": self.acquisition,
            "case": self.case,
            "document": self.document,
            "building_link": self.building_link,
            "details": dict(self.details),
        }


class ArchivePortalAdapter(ABC):
    """Unified typed interface implemented independently by FilArkiv and WebLager adapters."""

    provider_name: str = "manual"

    def __init__(self, policy: ArchivePolicy, catalogue: ArchiveCatalogue):
        self.policy = policy
        self.catalogue = catalogue
        self._session_open: bool = False
        self._session_municipality: str | None = None
        self._session_building_id: str | None = None
        self._session_case_id: str | None = None

    @abstractmethod
    def resolve_target(
        self,
        building: dict[str, Any],
        entrances: list[dict[str, Any]],
        *,
        previous_names: list[str] | None = None,
    ) -> PortalTarget:
        """Resolve verified municipal route, address candidates and matching reasons."""

    @abstractmethod
    def open_case_search(
        self,
        target: PortalTarget,
        *,
        launch_browser: bool = False,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Return manual search instructions or perform explicit local browser handoff."""

    @abstractmethod
    def list_candidates(
        self,
        target: PortalTarget,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """List case and document metadata when allowed, otherwise return manual selection instructions."""

    @abstractmethod
    def acquire(
        self,
        selection: PortalSelection,
        *,
        now_utc: datetime | None = None,
    ) -> AcquireOutcome:
        """Acquire and validate one PDF into workspace staging or return a typed failure."""

    def revalidate_session(
        self, *, municipality: str, building_id: str, external_case_id: str
    ) -> None:
        """After user sign-in, revalidate municipality, building and case before resuming."""
        self._session_open = True
        self._session_municipality = municipality
        self._session_building_id = building_id
        self._session_case_id = external_case_id

    def close_session(self) -> dict[str, Any]:
        """Release temporary local session state; never persists credentials, cookies or HAR."""
        was_open = self._session_open
        self._session_open = False
        self._session_municipality = None
        self._session_building_id = None
        self._session_case_id = None
        return {"provider": self.provider_name, "closed": True, "was_open": was_open}

    def _open_local_browser(self, landing_url: str) -> bool:
        """Open verified official URL in the local visible browser ONLY when explicitly asked."""
        return bool(webbrowser.open(landing_url, new=2))


def adapter_for_municipality(
    municipality: str,
    policy: ArchivePolicy,
    catalogue: ArchiveCatalogue,
    *,
    backend=None,
) -> ArchivePortalAdapter | None:
    """Instantiate the verified adapter for a municipality, or None when manual-only."""
    from tetragon.archives.filarkiv import FilArkivAdapter
    from tetragon.archives.weblager import WebLagerAdapter

    route = policy.route_for(municipality)
    if route.provider == "filarkiv":
        return FilArkivAdapter(policy, catalogue, backend=backend)
    if route.provider == "weblager":
        return WebLagerAdapter(policy, catalogue, backend=backend)
    return None
