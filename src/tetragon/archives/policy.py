"""Trusted local municipal archive routing and access policy (stored outside project files)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tetragon.inventory.preset import (
    GREATER_COPENHAGEN_MUNICIPALITIES,
    normalize_municipality_code,
)
from tetragon.storage import atomic_json, contained

SECRET_QUERY_MARKERS = (
    "token",
    "sig",
    "signature",
    "auth",
    "apikey",
    "api_key",
    "key",
    "session",
    "cookie",
    "x-amz-",
    "expires",
)

VERIFIED_STARTING_ROUTES: dict[str, dict[str, Any]] = {
    "0101": {
        "municipality_name": "København",
        "provider": "filarkiv",
        "landing_url": "https://public.filarkiv.dk/101",
        "verified_date": "2026-12-27",
        "verified_source": "Official FilArkiv public route for Københavns Kommune",
        "permitted_mode": "manual",
        "assisted_supported": True,
    },
    "0147": {
        "municipality_name": "Frederiksberg",
        "provider": "filarkiv",
        "landing_url": "https://www.frederiksberg.dk/by-bolig-og-miljoe/byggeri/byggesagsarkiv",
        "verified_date": "2026-12-27",
        "verified_source": "Official Frederiksberg municipal building archive landing page",
        "permitted_mode": "manual",
        "assisted_supported": True,
    },
    "0185": {
        "municipality_name": "Tårnby",
        "provider": "weblager",
        "landing_url": "https://weblager.dk/municipality/185/45",
        "verified_date": "2026-12-27",
        "verified_source": "Official WebLager route for Tårnby Kommune",
        "permitted_mode": "manual",
        "assisted_supported": True,
    },
    "0155": {
        "municipality_name": "Dragør",
        "provider": "weblager",
        "landing_url": "https://www.dragoer.dk/by-og-bolig/byg/byggesagsarkiv",
        "verified_date": "2026-12-27",
        "verified_source": "Official Dragør municipal building archive landing page",
        "permitted_mode": "manual",
        "assisted_supported": True,
    },
}


def sanitize_landing_url(url: str | None) -> str | None:
    """Allow only clean public https:// landing URLs without query strings, fragments or creds."""
    if url is None:
        return None
    text = str(url).strip()
    if not text:
        return None
    if len(text) > 1024:
        raise ValueError("Archive landing URL exceeds 1024 characters")
    parts = urlsplit(text)
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError("Archive landing URL must use https:// with a valid host")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ValueError("Archive landing URL must not embed credentials")
    if parts.query or parts.fragment:
        raise ValueError(
            "Archive landing URL must be a stable public link without query parameters or signed tokens"
        )
    lower = text.lower()
    if any(f"{marker}=" in lower for marker in SECRET_QUERY_MARKERS):
        raise ValueError("Refusing URL containing potential signed/session token")
    if not re.fullmatch(r"[A-Za-z0-9.-]+(?::\d+)?", parts.netloc):
        raise ValueError("Invalid host in archive landing URL")
    return f"https://{parts.netloc}{parts.path}"


def municipality_key(value: str) -> str:
    """A municipality as it is stored: "101" becomes "0101"; what isn't a code stays as it is."""
    try:
        return normalize_municipality_code(value)
    except ValueError:
        return value


def _parse_iso_date(value: str) -> date:
    text = value.strip()
    if "T" in text:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    return date.fromisoformat(text)


@dataclass(frozen=True)
class AuthorisationBasis:
    """Recorded authorisation required before automated or batch retrieval in a municipality."""

    municipality: str
    scope: str
    permitted_actions: tuple[str, ...]
    evidence_ref: str
    review_or_expiry_date: str
    max_concurrent: int = 1
    min_delay_s: float = 1.0
    notes: str = ""

    def __post_init__(self) -> None:
        normalize_municipality_code(self.municipality)
        if not self.scope.strip():
            raise ValueError("Authorisation basis requires a non-empty scope")
        if not self.evidence_ref.strip():
            raise ValueError("Authorisation basis requires an evidence reference")
        _parse_iso_date(self.review_or_expiry_date)
        if self.max_concurrent < 1 or self.max_concurrent > 4:
            raise ValueError("max_concurrent must be between 1 and 4")
        if self.min_delay_s < 0:
            raise ValueError("min_delay_s must be non-negative")

    def is_expired(self, now_utc: datetime | None = None) -> bool:
        today = (now_utc or datetime.now(UTC)).date()
        return today > _parse_iso_date(self.review_or_expiry_date)

    def to_dict(self) -> dict[str, Any]:
        return {
            "municipality": self.municipality,
            "scope": self.scope,
            "permitted_actions": list(self.permitted_actions),
            "evidence_ref": self.evidence_ref,
            "review_or_expiry_date": self.review_or_expiry_date,
            "max_concurrent": self.max_concurrent,
            "min_delay_s": self.min_delay_s,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuthorisationBasis:
        return cls(
            municipality=normalize_municipality_code(data["municipality"]),
            scope=str(data["scope"]),
            permitted_actions=tuple(str(a) for a in data.get("permitted_actions", ())),
            evidence_ref=str(data["evidence_ref"]),
            review_or_expiry_date=str(data["review_or_expiry_date"]),
            max_concurrent=int(data.get("max_concurrent", 1)),
            min_delay_s=float(data.get("min_delay_s", 1.0)),
            notes=str(data.get("notes", "")),
        )


@dataclass(frozen=True)
class MunicipalArchiveRoute:
    municipality: str
    municipality_name: str
    provider: str  # "filarkiv" | "weblager" | "manual"
    landing_url: str | None
    verified_date: str | None
    verified_source: str
    permitted_mode: str = "manual"  # "manual" | "assisted" | "batch"
    manual_intake: bool = True
    allow_search: bool = False
    allow_download: bool = False
    allow_retention: bool = True
    allow_derivative_processing: bool = True
    allow_redistribution: bool = False
    authorisation: AuthorisationBasis | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "municipality": self.municipality,
            "municipality_name": self.municipality_name,
            "provider": self.provider,
            "landing_url": self.landing_url,
            "verified_date": self.verified_date,
            "verified_source": self.verified_source,
            "permitted_mode": self.permitted_mode,
            "permissions": {
                "manual_intake": self.manual_intake,
                "search": self.allow_search,
                "download": self.allow_download,
                "retention": self.allow_retention,
                "derivative_processing": self.allow_derivative_processing,
                "redistribution": self.allow_redistribution,
            },
            "authorisation": self.authorisation.to_dict() if self.authorisation else None,
        }


@dataclass
class ArchivePolicy:
    """Trusted local policy mapping municipalities to archive providers and independent permissions."""

    routes: dict[str, MunicipalArchiveRoute] = field(default_factory=dict)
    disabled_providers: set[str] = field(default_factory=set)
    max_download_bytes: int = 100_000_000

    @classmethod
    def default(cls) -> ArchivePolicy:
        routes: dict[str, MunicipalArchiveRoute] = {}
        for code, name in GREATER_COPENHAGEN_MUNICIPALITIES.items():
            if code in VERIFIED_STARTING_ROUTES:
                spec = VERIFIED_STARTING_ROUTES[code]
                routes[code] = MunicipalArchiveRoute(
                    municipality=code,
                    municipality_name=spec["municipality_name"],
                    provider=spec["provider"],
                    landing_url=sanitize_landing_url(spec["landing_url"]),
                    verified_date=spec["verified_date"],
                    verified_source=spec["verified_source"],
                    permitted_mode="manual",
                    manual_intake=True,
                    allow_search=False,
                    allow_download=False,
                    allow_retention=True,
                    allow_derivative_processing=True,
                    allow_redistribution=False,
                )
            else:
                routes[code] = MunicipalArchiveRoute(
                    municipality=code,
                    municipality_name=name,
                    provider="manual",
                    landing_url=None,
                    verified_date=None,
                    verified_source="Unverified municipal route; confirm official link and date before enabling",
                    permitted_mode="manual",
                    manual_intake=True,
                    allow_search=False,
                    allow_download=False,
                    allow_retention=True,
                    allow_derivative_processing=True,
                    allow_redistribution=False,
                )
        return cls(routes=routes)

    @classmethod
    def load(cls, workspace_root: Path, policy_path: Path | None = None) -> ArchivePolicy:
        """Load trusted local policy outside project content, falling back to safe defaults."""
        policy = cls.default()
        if policy_path is None:
            path = contained(
                workspace_root.expanduser().resolve(),
                workspace_root.expanduser().resolve() / ".config" / "archive-policy.json",
            )
        else:
            path = policy_path.expanduser().resolve()
        if not path.is_file():
            return policy
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Archive policy file must contain a JSON object")
        policy.disabled_providers = {str(p) for p in raw.get("disabled_providers", [])}
        if "max_download_bytes" in raw:
            cap = int(raw["max_download_bytes"])
            if not 1_000_000 <= cap <= 250_000_000:
                raise ValueError("max_download_bytes must be between 1 MB and 250 MB")
            policy.max_download_bytes = cap
        for code, entry in (raw.get("routes") or {}).items():
            muni = normalize_municipality_code(code)
            base = policy.routes.get(muni)
            perms = entry.get("permissions") or {}
            auth_raw = entry.get("authorisation")
            auth = AuthorisationBasis.from_dict(auth_raw) if auth_raw else None
            provider = str(entry.get("provider", base.provider if base else "manual"))
            if provider not in ("filarkiv", "weblager", "manual"):
                raise ValueError(f"Unsupported archive provider {provider!r}")
            landing = sanitize_landing_url(
                entry.get("landing_url", base.landing_url if base else None)
            )
            verified_date = entry.get("verified_date", base.verified_date if base else None)
            if provider != "manual" and (not landing or not verified_date):
                raise ValueError(
                    f"Route {muni} ({provider}) requires verified landing_url and verified_date"
                )
            policy.routes[muni] = MunicipalArchiveRoute(
                municipality=muni,
                municipality_name=str(
                    entry.get(
                        "municipality_name",
                        base.municipality_name
                        if base
                        else GREATER_COPENHAGEN_MUNICIPALITIES.get(muni, muni),
                    )
                ),
                provider=provider,
                landing_url=landing,
                verified_date=str(verified_date) if verified_date else None,
                verified_source=str(
                    entry.get("verified_source", base.verified_source if base else "")
                ),
                permitted_mode=str(entry.get("permitted_mode", "manual")),
                manual_intake=True,  # Manual intake always stays available
                allow_search=bool(perms.get("search", False)),
                allow_download=bool(perms.get("download", False)),
                allow_retention=bool(perms.get("retention", True)),
                allow_derivative_processing=bool(perms.get("derivative_processing", True)),
                allow_redistribution=bool(perms.get("redistribution", False)),
                authorisation=auth,
            )
        return policy

    def save(self, workspace_root: Path, policy_path: Path | None = None) -> Path:
        root = workspace_root.expanduser().resolve()
        if policy_path is None:
            path = contained(root, root / ".config" / "archive-policy.json")
        else:
            path = policy_path.expanduser().resolve()
        payload = {
            "schema": "tetragon-archive-policy/v1",
            "disabled_providers": sorted(self.disabled_providers),
            "max_download_bytes": self.max_download_bytes,
            "routes": {code: route.to_dict() for code, route in sorted(self.routes.items())},
        }
        atomic_json(path, payload)
        return path

    def route_for(self, municipality: str | None) -> MunicipalArchiveRoute:
        """Resolve route for a municipality; unknown codes always fall back to manual intake."""
        if not municipality:
            return MunicipalArchiveRoute(
                municipality="0000",
                municipality_name="Unknown municipality",
                provider="manual",
                landing_url=None,
                verified_date=None,
                verified_source="Unknown municipality; manual PDF import available",
                permitted_mode="manual",
                manual_intake=True,
            )
        try:
            code = normalize_municipality_code(municipality)
        except ValueError:
            return MunicipalArchiveRoute(
                municipality="0000",
                municipality_name=str(municipality),
                provider="manual",
                landing_url=None,
                verified_date=None,
                verified_source="Invalid municipality code; manual PDF import available",
                permitted_mode="manual",
                manual_intake=True,
            )
        if code in self.routes:
            return self.routes[code]
        return MunicipalArchiveRoute(
            municipality=code,
            municipality_name=f"Municipality {code}",
            provider="manual",
            landing_url=None,
            verified_date=None,
            verified_source="Unconfigured municipality; manual PDF import available",
            permitted_mode="manual",
            manual_intake=True,
        )

    def set_provider_disabled(self, provider: str, disabled: bool) -> None:
        if disabled:
            self.disabled_providers.add(provider)
        else:
            self.disabled_providers.discard(provider)

    def check_action(
        self,
        municipality: str | None,
        action: str,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Evaluate whether `action` is permitted for `municipality` right now."""
        route = self.route_for(municipality)
        if action == "manual_intake":
            return {
                "allowed": True,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "mode": "manual",
                "reason": "Manual local PDF intake is always permitted.",
            }
        # What may be done with a copy already here doesn't depend on the portal's off-switch.
        if action == "retention":
            return {
                "allowed": route.allow_retention,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "reason": "Retention permitted"
                if route.allow_retention
                else "Local policy doesn't allow keeping this municipality's documents",
            }
        if action == "derivative_processing":
            return {
                "allowed": route.allow_derivative_processing,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "reason": (
                    "Derivative processing permitted"
                    if route.allow_derivative_processing
                    else "Local policy doesn't allow working on this municipality's documents"
                ),
            }
        if action == "redistribution":
            return {
                "allowed": route.allow_redistribution,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "reason": (
                    "Redistribution permitted"
                    if route.allow_redistribution
                    else "Original archive redistribution requires separate review and approval"
                ),
            }
        if route.provider in self.disabled_providers:
            return {
                "allowed": False,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "mode": "manual",
                "code": "provider_disabled",
                "reason": f"Provider {route.provider!r} is disabled by local policy off-switch; use manual intake.",
            }
        if route.provider == "manual" or not route.landing_url or not route.verified_date:
            return {
                "allowed": False,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "mode": "manual",
                "code": "unverified_route",
                "reason": "Route has no verified municipal connector; use manual PDF intake.",
            }

        if action == "open_portal":
            return {
                "allowed": True,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "landing_url": route.landing_url,
                "mode": route.permitted_mode,
                "reason": "Verified official municipal landing link available for local browser handoff.",
            }

        if action == "search":
            if not route.allow_search:
                return {
                    "allowed": False,
                    "action": action,
                    "municipality": route.municipality,
                    "provider": route.provider,
                    "mode": "manual",
                    "code": "policy_blocked",
                    "reason": "Automated search is not enabled for this municipality; use manual search or intake.",
                }
            if route.authorisation and route.authorisation.is_expired(now_utc):
                return {
                    "allowed": False,
                    "action": action,
                    "municipality": route.municipality,
                    "provider": route.provider,
                    "mode": "manual",
                    "code": "permission_expired",
                    "reason": f"Authorisation expired on {route.authorisation.review_or_expiry_date}.",
                }
            return {
                "allowed": True,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "mode": route.permitted_mode,
                "reason": "Search permitted under local municipal policy.",
            }

        if action in ("download", "batch_download"):
            if not route.allow_retention:
                return {
                    **self.check_action(municipality, "retention"),
                    "action": action,
                    "mode": "manual",
                    "code": "policy_blocked",
                }
            if not route.allow_download:
                return {
                    "allowed": False,
                    "action": action,
                    "municipality": route.municipality,
                    "provider": route.provider,
                    "mode": "manual",
                    "code": "policy_blocked",
                    "reason": (
                        "Automated download is not permitted for this municipality "
                        "(MitID login establishes identity only); use manual PDF intake."
                    ),
                }
            if action == "batch_download":
                if route.permitted_mode != "batch" or route.authorisation is None:
                    return {
                        "allowed": False,
                        "action": action,
                        "municipality": route.municipality,
                        "provider": route.provider,
                        "mode": route.permitted_mode,
                        "code": "policy_blocked",
                        "reason": (
                            "Batch retrieval requires an explicit recorded authorisation basis "
                            "for this municipality."
                        ),
                    }
                if route.authorisation.is_expired(now_utc):
                    return {
                        "allowed": False,
                        "action": action,
                        "municipality": route.municipality,
                        "provider": route.provider,
                        "mode": "manual",
                        "code": "permission_expired",
                        "reason": (
                            f"Batch authorisation expired on "
                            f"{route.authorisation.review_or_expiry_date}; renew before resuming."
                        ),
                    }
                if "batch_download" not in route.authorisation.permitted_actions and (
                    "download" not in route.authorisation.permitted_actions
                ):
                    return {
                        "allowed": False,
                        "action": action,
                        "municipality": route.municipality,
                        "provider": route.provider,
                        "mode": route.permitted_mode,
                        "code": "policy_blocked",
                        "reason": "Authorisation basis does not cover batch download.",
                    }
            elif route.authorisation and route.authorisation.is_expired(now_utc):
                return {
                    "allowed": False,
                    "action": action,
                    "municipality": route.municipality,
                    "provider": route.provider,
                    "mode": "manual",
                    "code": "permission_expired",
                    "reason": f"Authorisation expired on {route.authorisation.review_or_expiry_date}.",
                }
            return {
                "allowed": True,
                "action": action,
                "municipality": route.municipality,
                "provider": route.provider,
                "mode": route.permitted_mode,
                "max_concurrent": route.authorisation.max_concurrent if route.authorisation else 1,
                "min_delay_s": route.authorisation.min_delay_s if route.authorisation else 1.0,
                "reason": "Download permitted under verified municipal policy.",
            }

        raise ValueError(f"Unknown archive policy action: {action!r}")

    def coverage_matrix(self, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        """Return per-municipality coverage distinguishing manual, assisted and batch support."""
        rows = []
        for code in sorted(self.routes):
            route = self.routes[code]
            batch_check = self.check_action(code, "batch_download", now_utc=now_utc)
            search_check = self.check_action(code, "search", now_utc=now_utc)
            rows.append(
                {
                    "municipality": route.municipality,
                    "municipality_name": route.municipality_name,
                    "provider": route.provider,
                    "landing_url": route.landing_url,
                    "verified_date": route.verified_date,
                    "provider_disabled": route.provider in self.disabled_providers,
                    "manual_supported": True,
                    "assisted_supported": bool(
                        route.provider in ("filarkiv", "weblager")
                        and route.landing_url
                        and route.verified_date
                        and route.provider not in self.disabled_providers
                    ),
                    "search_permitted": search_check["allowed"],
                    "batch_permitted": batch_check["allowed"],
                    "permitted_mode": route.permitted_mode,
                    "authorisation_expiry": (
                        route.authorisation.review_or_expiry_date if route.authorisation else None
                    ),
                }
            )
        return rows
