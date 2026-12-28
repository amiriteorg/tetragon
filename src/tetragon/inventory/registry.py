"""Snapshot-aware BBR/DAR registry adapters, normalisers and resumable sync engine."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tetragon.inventory.preset import (
    BBR_STATUS_CODES,
    InventoryPreset,
    normalize_municipality_code,
)
from tetragon.inventory.store import (
    InventoryStore,
    natural_house_key,
    parse_street_and_number,
)
from tetragon.providers import ProviderError, QueryRejected


class InventoryError(RuntimeError):
    """Base error for regional inventory operations."""


class UnrecognisedStatusCodeError(InventoryError):
    """Raised when a BBR Bygning record has an unmapped status code."""


class PaginationIntegrityError(InventoryError):
    """Raised on repeated cursors, missing pages, or GraphQL partial errors."""


class ConflictingVersionError(InventoryError):
    """Raised when the same building ID appears with conflicting attributes in one snapshot."""


class SnapshotDriftError(InventoryError):
    """Raised when response snapshot time drifts from the pinned UTC instant."""


class CursorExpiredError(InventoryError):
    """Raised when a paginated cursor expires and the partition must restart at the same instant."""


BUILDING_GQL_FIELDS = (
    "id_lokalId kommunekode status byg007Bygningsnummer "
    "byg021BygningensAnvendelse byg026Opfoerelsesaar byg027OmTilbygningsaar "
    "byg054AntalEtager husnummer byg404Koordinat { wkt crs }"
)
OPGANG_GQL_FIELDS = "id_lokalId status bygning adgangFraHusnummer kommunekode"
HUSNUMMER_GQL_FIELDS = (
    "id_lokalId adgangsadressebetegnelse husnummertekst status "
    "adgangTilBygning jordstykke geoDanmarkBygning"
)

# What stands now, as tetragon.providers asks for it: BBR's status 6 (Opført) for a stairwell and
# DAR's 3 (Gældende) for a house number. An extract may leave the column out.
STANDING_OPGANG = ("6", None)
CURRENT_HUSNUMMER = ("3", None)

UUID_OR_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def _first_present(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in row and row[key] is not None and row[key] != "":
            return row[key]
    return None


def _coerce_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return None


def _coerce_str(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _extract_geometry(row: dict[str, Any]) -> tuple[str | None, str | None]:
    coord = _first_present(row, ("byg404Koordinat", "geometry", "position", "wkt"))
    if isinstance(coord, dict):
        wkt = _coerce_str(coord.get("wkt"))
        crs = coord.get("crs")
        if isinstance(crs, int):
            crs_str = f"EPSG:{crs}"
        else:
            crs_str = _coerce_str(crs) or ("EPSG:25832" if wkt else None)
        return (wkt, crs_str)
    if isinstance(coord, str):
        crs_val = _coerce_str(_first_present(row, ("geometry_crs", "crs", "srid")))
        if crs_val and crs_val.isdigit():
            crs_val = f"EPSG:{crs_val}"
        return (coord.strip() or None, crs_val or "EPSG:25832")
    return (None, None)


def normalize_building_row(row: dict[str, Any], snapshot_utc: str) -> dict[str, Any]:
    """Map GraphQL or bulk-extract BBR Bygning rows to one canonical raw-code representation."""
    if not isinstance(row, dict):
        raise InventoryError("Building record must be a JSON object")
    building_id = _coerce_str(_first_present(row, ("id_lokalId", "id.lokalId", "bygning_id", "id")))
    if not building_id or not UUID_OR_ID_RE.fullmatch(building_id):
        raise InventoryError(f"Invalid or missing BBR building id_lokalId: {building_id!r}")

    muni_raw = _first_present(
        row, ("kommunekode", "kommuneinddeling", "municipality", "municipality_code")
    )
    if muni_raw is None:
        raise InventoryError(f"Building {building_id} is missing kommunekode")
    municipality = normalize_municipality_code(muni_raw)

    status_raw = _coerce_str(_first_present(row, ("status", "livscyklus", "status_code")))
    use_code = _coerce_str(
        _first_present(
            row,
            (
                "byg021BygningensAnvendelse",
                "byg021_bygningens_anvendelse",
                "anvendelseskode",
                "use_code",
            ),
        )
    )
    # Never substitute renovation year (byg027OmTilbygningsaar) for construction year.
    construction_year = _coerce_int(
        _first_present(
            row,
            (
                "byg026Opfoerelsesaar",
                "byg026Opførelsesår",
                "byg026_opfoerelsesaar",
                "opfoerelsesaar",
                "construction_year",
            ),
        )
    )
    # Never substitute inferred height or unit count for byg054AntalEtager.
    storeys = _coerce_int(
        _first_present(
            row,
            (
                "byg054AntalEtager",
                "byg054_antal_etager",
                "antalEtager",
                "storeys",
            ),
        )
    )
    building_number = _coerce_str(_first_present(row, ("byg007Bygningsnummer", "bygningsnummer")))
    husnummer_id = _coerce_str(_first_present(row, ("husnummer", "husnummer_id")))
    geom_wkt, geom_crs = _extract_geometry(row)

    core_fingerprint = {
        "building_id": building_id,
        "municipality": municipality,
        "status_code": status_raw,
        "use_code": use_code,
        "construction_year": construction_year,
        "storeys": storeys,
        "building_husnummer_id": husnummer_id,
        "geometry_wkt": geom_wkt,
    }
    raw_hash = hashlib.sha256(
        json.dumps(core_fingerprint, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "building_id": building_id,
        "municipality": municipality,
        "status_code": status_raw,
        "use_code": use_code,
        "construction_year": construction_year,
        "storeys": storeys,
        "building_number": building_number or "",
        "building_husnummer_id": husnummer_id,
        "geometry_wkt": geom_wkt,
        "geometry_crs": geom_crs,
        "snapshot_utc": snapshot_utc,
        "raw_hash": raw_hash,
    }


def normalize_opgang_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """Map GraphQL or bulk-extract BBR Opgang row; ignores apartment (enhed) records."""
    if not isinstance(row, dict):
        return None
    if row.get("entity") == "BBR_Enhed" or "enh020EnhedensAnvendelse" in row:
        return None
    building_id = _coerce_str(_first_present(row, ("bygning", "bygning_id", "bygningId")))
    husnummer_id = _coerce_str(
        _first_present(row, ("adgangFraHusnummer", "husnummer", "husnummer_id"))
    )
    if not building_id:
        return None
    muni_raw = _first_present(row, ("kommunekode", "municipality"))
    municipality = normalize_municipality_code(muni_raw) if muni_raw is not None else None
    return {
        "opgang_id": _coerce_str(_first_present(row, ("id_lokalId", "id.lokalId", "id"))) or "",
        "building_id": building_id,
        "husnummer_id": husnummer_id,
        "municipality": municipality,
        "status_code": _coerce_str(_first_present(row, ("status",))),
    }


def normalize_husnummer_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """Map GraphQL or bulk-extract DAR Husnummer row."""
    if not isinstance(row, dict):
        return None
    husnummer_id = _coerce_str(_first_present(row, ("id_lokalId", "id.lokalId", "id")))
    if not husnummer_id:
        return None
    address_text = _coerce_str(
        _first_present(row, ("adgangsadressebetegnelse", "betegnelse", "address_text"))
    )
    street_explicit = _coerce_str(_first_present(row, ("vejnavn", "street_name")))
    house_explicit = _coerce_str(_first_present(row, ("husnummertekst", "house_number")))
    parsed_street, parsed_house = parse_street_and_number(address_text)
    muni_raw = _first_present(row, ("kommunekode", "municipality"))
    municipality = normalize_municipality_code(muni_raw) if muni_raw is not None else None
    return {
        "husnummer_id": husnummer_id,
        "municipality": municipality,
        "address_text": address_text or "",
        "street_name": street_explicit or parsed_street,
        "house_number": house_explicit or parsed_house,
        "adgang_til_bygning": _coerce_str(_first_present(row, ("adgangTilBygning", "bygning_id"))),
        "parcel_id": _coerce_str(_first_present(row, ("jordstykke", "parcel_id"))),
        "geodanmark_id": _coerce_str(_first_present(row, ("geoDanmarkBygning", "geodanmark_id"))),
        "status_code": _coerce_str(_first_present(row, ("status",))),
    }


def evaluate_building(
    record: dict[str, Any],
    preset: InventoryPreset,
    expected_municipality: str,
) -> tuple[bool, dict[str, int], list[dict[str, Any]]]:
    """Filter a normalised BBR Bygning using raw codes and collect audit counters before hiding."""
    audit = {
        "total_scanned": 1,
        "active_scanned": 0,
        "unknown_year": 0,
        "unknown_storeys": 0,
        "unknown_use": 0,
        "excluded_status": 0,
        "excluded_use": 0,
        "excluded_year": 0,
        "excluded_storeys": 0,
    }
    exceptions: list[dict[str, Any]] = []
    bid = record["building_id"]

    if record["municipality"] != expected_municipality:
        exceptions.append(
            {
                "municipality": expected_municipality,
                "building_id": bid,
                "code": "wrong_municipality",
                "severity": "warning",
                "detail": (
                    f"Record kommunekode {record['municipality']} != partition {expected_municipality}"
                ),
            }
        )
        return (False, audit, exceptions)

    status = record["status_code"]
    if status is None or status not in BBR_STATUS_CODES:
        raise UnrecognisedStatusCodeError(
            f"Unrecognised BBR Bygning status code {status!r} on building {bid}; "
            "map and review before continuing"
        )
    if status not in preset.status_allowlist:
        audit["excluded_status"] = 1
        return (False, audit, exceptions)

    audit["active_scanned"] = 1

    # Track missing fields BEFORE excluding so audit reports stay accurate.
    missing = False
    if record["use_code"] is None:
        audit["unknown_use"] = 1
        missing = True
        exceptions.append(
            {
                "municipality": expected_municipality,
                "building_id": bid,
                "code": "unknown_use",
                "severity": "info",
                "detail": "Missing byg021BygningensAnvendelse; cannot qualify by inference",
            }
        )
    if record["construction_year"] is None:
        audit["unknown_year"] = 1
        missing = True
        exceptions.append(
            {
                "municipality": expected_municipality,
                "building_id": bid,
                "code": "unknown_year",
                "severity": "info",
                "detail": "Missing byg026Opfoerelsesaar; cannot qualify by inference",
            }
        )
    if record["storeys"] is None:
        audit["unknown_storeys"] = 1
        missing = True
        exceptions.append(
            {
                "municipality": expected_municipality,
                "building_id": bid,
                "code": "unknown_storeys",
                "severity": "info",
                "detail": "Missing byg054AntalEtager; cannot qualify by inference",
            }
        )
    if missing:
        return (False, audit, exceptions)

    if record["use_code"] not in preset.use_codes:
        audit["excluded_use"] = 1
        return (False, audit, exceptions)
    if not (preset.year_min <= record["construction_year"] <= preset.year_max):
        audit["excluded_year"] = 1
        return (False, audit, exceptions)
    if record["storeys"] < preset.min_storeys:
        audit["excluded_storeys"] = 1
        return (False, audit, exceptions)

    return (True, audit, exceptions)


def _check_page_response(
    page: dict[str, Any],
    *,
    current_cursor: str | None,
    seen_cursors: set[str],
    expected_effective_utc: str,
) -> tuple[list[dict[str, Any]], bool, str | None]:
    if not isinstance(page, dict):
        raise PaginationIntegrityError("Provider returned non-object page")
    if page.get("errors"):
        raise PaginationIntegrityError("GraphQL partial errors present in response")
    nodes = page.get("results")
    if not isinstance(nodes, list):
        raise PaginationIntegrityError("Page response missing results list")
    prov = page.get("provenance") or {}
    valid_at = prov.get("valid_at")
    if valid_at and valid_at != expected_effective_utc:
        raise SnapshotDriftError(
            f"Snapshot time drift detected: expected {expected_effective_utc}, got {valid_at}"
        )
    has_more = bool(page.get("has_more"))
    next_cursor = page.get("next_cursor")
    if has_more:
        if not next_cursor or not isinstance(next_cursor, str):
            raise PaginationIntegrityError("has_more is True without a valid next_cursor")
        if next_cursor == current_cursor or next_cursor in seen_cursors:
            raise PaginationIntegrityError(f"Repeated pagination cursor detected: {next_cursor!r}")
    return (nodes, has_more, next_cursor)


def _resolve_entrances_for_buildings(
    *,
    municipality: str,
    buildings: list[dict[str, Any]],
    opgange: list[dict[str, Any]],
    husnumre: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int, int]:
    """Resolve entrances for a set of distinct buildings with cross-check disagreement flags."""
    building_map = {b["building_id"]: b for b in buildings}
    opgange = [o for o in opgange if o["status_code"] in STANDING_OPGANG]
    husnumre = {k: h for k, h in husnumre.items() if h["status_code"] in CURRENT_HUSNUMMER}
    opgang_by_building: dict[str, set[str]] = {bid: set() for bid in building_map}
    for op in opgange:
        bid = op["building_id"]
        if bid in opgang_by_building and op.get("husnummer_id"):
            opgang_by_building[bid].add(op["husnummer_id"])

    dar_by_building: dict[str, set[str]] = {bid: set() for bid in building_map}
    for hn in husnumre.values():
        target = hn.get("adgang_til_bygning")
        if target in dar_by_building:
            dar_by_building[target].add(hn["husnummer_id"])

    entrance_rows: list[dict[str, Any]] = []
    building_updates: list[dict[str, Any]] = []
    exceptions: list[dict[str, Any]] = []
    unresolved_count = 0
    disagreement_count = 0

    for bid in sorted(building_map):
        b = building_map[bid]
        b_hn = b.get("building_husnummer_id")
        op_hns = opgang_by_building[bid]
        dar_hns = dar_by_building[bid]
        all_hns = sorted(op_hns | dar_hns | ({b_hn} if b_hn else set()))

        resolved_for_b: list[dict[str, Any]] = []
        sources_used: set[str] = set()
        building_has_conflict = False

        for hid in all_hns:
            hn = husnumre.get(hid)
            sources = []
            if hid in op_hns:
                sources.append("opgang")
            if b_hn and hid == b_hn:
                sources.append("building.husnummer")
            if hid in dar_hns:
                sources.append("dar.adgangTilBygning")
            source_label = "+".join(sources)
            sources_used.update(sources)

            conflict = False
            if hn is not None:
                dar_target = hn.get("adgang_til_bygning")
                if dar_target and dar_target != bid:
                    conflict = True
                    building_has_conflict = True
                    disagreement_count += 1
                    exceptions.append(
                        {
                            "building_id": bid,
                            "husnummer_id": hid,
                            "code": "relationship_disagreement",
                            "severity": "warning",
                            "detail": (
                                f"Linked via {source_label} to {bid}, but DAR.adgangTilBygning "
                                f"points to {dar_target}"
                            ),
                        }
                    )
                if b_hn and op_hns and b_hn not in op_hns and hid == b_hn:
                    conflict = True
                    building_has_conflict = True
                    disagreement_count += 1
                    exceptions.append(
                        {
                            "building_id": bid,
                            "husnummer_id": hid,
                            "code": "relationship_disagreement",
                            "severity": "warning",
                            "detail": (
                                f"building.husnummer {b_hn} does not match Opgang husnumre "
                                f"{sorted(op_hns)}"
                            ),
                        }
                    )
                resolved_for_b.append(
                    {
                        "building_id": bid,
                        "husnummer_id": hid,
                        "street_name": hn["street_name"],
                        "house_number": hn["house_number"],
                        "address_text": hn["address_text"],
                        "parcel_id": hn["parcel_id"],
                        "geodanmark_id": hn["geodanmark_id"],
                        "relationship_source": source_label,
                        "relationship_conflict": conflict,
                        "is_primary": False,
                    }
                )
            else:
                exceptions.append(
                    {
                        "building_id": bid,
                        "husnummer_id": hid,
                        "code": "unresolved_entrance",
                        "severity": "warning",
                        "detail": f"Husnummer {hid} (via {source_label}) is not in force in the DAR snapshot",
                    }
                )

        # Sort entrances deterministically for export; NEVER silently pick the first as primary
        # when multiple entrances exist without an unambiguous building.husnummer indicator.
        resolved_for_b.sort(
            key=lambda e: (
                (e["street_name"] or "").lower(),
                natural_house_key(e["house_number"]),
                e["husnummer_id"],
            )
        )

        primary_address = ""
        street_name = ""
        house_number = ""
        if not resolved_for_b:
            unresolved_count += 1
            resolution_state = "unresolved"
            if not all_hns:
                exceptions.append(
                    {
                        "building_id": bid,
                        "husnummer_id": "",
                        "code": "unresolved_entrance",
                        "severity": "warning",
                        "detail": "Building has no linked Opgang, building.husnummer or DAR entrance",
                    }
                )
        elif len(resolved_for_b) == 1:
            resolved_for_b[0]["is_primary"] = True
            primary_address = resolved_for_b[0]["address_text"]
            street_name = resolved_for_b[0]["street_name"]
            house_number = resolved_for_b[0]["house_number"]
            resolution_state = "conflict" if building_has_conflict else "resolved"
        else:
            # Multiple entrances: identify primary only when building.husnummer uniquely matches one.
            matching = [e for e in resolved_for_b if b_hn and e["husnummer_id"] == b_hn]
            if len(matching) == 1:
                matching[0]["is_primary"] = True
                primary_address = matching[0]["address_text"]
                street_name = matching[0]["street_name"]
                house_number = matching[0]["house_number"]
                resolution_state = "conflict" if building_has_conflict else "resolved"
            else:
                # Leave primary_address blank; keep first entrance street/house only for sorting
                # if all entrances share a street, otherwise blank.
                streets = {e["street_name"] for e in resolved_for_b if e["street_name"]}
                if len(streets) == 1:
                    street_name = next(iter(streets))
                resolution_state = (
                    "conflict" if building_has_conflict else "multi_entrance_no_primary"
                )

        entrance_rows.extend(resolved_for_b)
        building_updates.append(
            {
                "building_id": bid,
                "primary_address": primary_address,
                "street_name": street_name,
                "house_number": house_number,
                "entrance_count": len(resolved_for_b),
                "address_resolution_state": resolution_state,
                "relationship_source": "+".join(sorted(sources_used)),
            }
        )

    return (entrance_rows, building_updates, exceptions, unresolved_count, disagreement_count)


def smoke_query_schema(data, snapshot_utc: str | None = None) -> dict[str, Any]:
    """Read-only GraphQL v3 smoke query validating BBR/DAR entity fields, limits and cursors."""
    snap = snapshot_utc or datetime.now(UTC).isoformat()
    bbr_page = data._graphql(
        "BBR",
        "BBR_Bygning",
        BUILDING_GQL_FIELDS,
        'kommunekode:{eq:"0101"}',
        first=1,
        virkningstid=snap,
        registreringstid=snap,
    )
    opgang_page = data._graphql(
        "BBR",
        "BBR_Opgang",
        OPGANG_GQL_FIELDS,
        'kommunekode:{eq:"0101"}',
        first=1,
        virkningstid=snap,
        registreringstid=snap,
    )
    dar_page = data._graphql(
        "DAR",
        "DAR_Husnummer",
        HUSNUMMER_GQL_FIELDS,
        'status:{eq:"3"}',
        first=1,
        virkningstid=snap,
        registreringstid=snap,
    )
    return {
        "ok": True,
        "snapshot_utc": snap,
        "entities": {
            "BBR_Bygning": {
                "sample_count": len(bbr_page["results"]),
                "has_more": bbr_page["has_more"],
                "endpoint": bbr_page["provenance"]["endpoint"],
            },
            "BBR_Opgang": {
                "sample_count": len(opgang_page["results"]),
                "has_more": opgang_page["has_more"],
                "endpoint": opgang_page["provenance"]["endpoint"],
            },
            "DAR_Husnummer": {
                "sample_count": len(dar_page["results"]),
                "has_more": dar_page["has_more"],
                "endpoint": dar_page["provenance"]["endpoint"],
            },
        },
    }


def _fetch_paginated_partition(
    *,
    data,
    registry: str,
    entity: str,
    fields: str,
    where: str,
    page_size: int,
    snapshot_utc: str,
    start_cursor: str | None = None,
):
    cursor = start_cursor
    seen_cursors: set[str] = set()
    if cursor:
        seen_cursors.add(cursor)
    while True:
        page = data._graphql(
            registry,
            entity,
            fields,
            where,
            first=page_size,
            after=cursor,
            virkningstid=snapshot_utc,
            registreringstid=snapshot_utc,
        )
        nodes, has_more, next_cursor = _check_page_response(
            page,
            current_cursor=cursor,
            seen_cursors=seen_cursors,
            expected_effective_utc=snapshot_utc,
        )
        yield nodes, has_more, next_cursor
        if not has_more:
            break
        assert next_cursor is not None
        seen_cursors.add(next_cursor)
        cursor = next_cursor


def _is_cursor_refused(exc: Exception) -> bool:
    """Whether a page asked for with a cursor failed in a way the cursor may explain. The client
    keeps the service's own words out of its errors, so any refusal of the query counts."""
    return isinstance(exc, (CursorExpiredError, QueryRejected)) or "HTTP 410" in str(exc)


def _refuse_empty(store: InventoryStore, run_id: str, municipality: str) -> None:
    """Every municipality has buildings: none at all is a gap in the source, not a count of 0."""
    part = store.get_partition(run_id, municipality, "BBR_Bygning")
    if part and part["status"] == "completed" and not part["rows_seen"]:
        store.mark_partition_status(
            run_id,
            municipality,
            "BBR_Bygning",
            "failed",
            error_message="The source has no buildings at all in this municipality",
        )


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def sync_inventory(
    *,
    store: InventoryStore,
    data,
    preset: InventoryPreset,
    run_id: str,
    snapshot_utc: str | None = None,
    page_size: int = 1000,
    group_batch_size: int = 50,
    max_cursor_restarts: int = 2,
    continue_on_municipality_error: bool = True,
) -> dict[str, Any]:
    """Run or resume a snapshot-pinned regional building inventory via Datafordeler GraphQL v3.

    A run is resumed at its own instant, so its name is enough."""
    if not 1 <= page_size <= 1000:
        raise ValueError("page_size must be 1-1000")
    with store.syncing(run_id):
        return _sync_inventory(
            store=store,
            data=data,
            preset=preset,
            run_id=run_id,
            snap=snapshot_utc or store.pinned_instant(run_id) or datetime.now(UTC).isoformat(),
            page_size=page_size,
            group_batch_size=group_batch_size,
            max_cursor_restarts=max_cursor_restarts,
            continue_on_municipality_error=continue_on_municipality_error,
        )


def _sync_inventory(
    *,
    store: InventoryStore,
    data,
    preset: InventoryPreset,
    run_id: str,
    snap: str,
    page_size: int,
    group_batch_size: int,
    max_cursor_restarts: int,
    continue_on_municipality_error: bool,
) -> dict[str, Any]:
    store.create_or_resume_run(
        run_id=run_id,
        preset=preset,
        source_version="Datafordeler GraphQL v3",
        snapshot_utc=snap,
        registration_utc=snap,
        effective_utc=snap,
    )

    for muni in preset.municipalities:
        b_part = store.get_partition(run_id, muni, "BBR_Bygning")
        if b_part and b_part["status"] == "completed":
            pass
        else:
            restarts = 0
            starting_over = False
            cursor = b_part["last_cursor"] if b_part else None
            while True:
                try:
                    where = f"kommunekode:{{eq:{json.dumps(muni)}}}"
                    for nodes, has_more, next_cursor in _fetch_paginated_partition(
                        data=data,
                        registry="BBR",
                        entity="BBR_Bygning",
                        fields=BUILDING_GQL_FIELDS,
                        where=where,
                        page_size=page_size,
                        snapshot_utc=snap,
                        start_cursor=cursor,
                    ):
                        kept: list[dict[str, Any]] = []
                        audit_sum: dict[str, int] = {}
                        page_exceptions: list[dict[str, Any]] = []
                        for raw_node in nodes:
                            norm = normalize_building_row(raw_node, snap)
                            ok, delta, excs = evaluate_building(norm, preset, muni)
                            for k, v in delta.items():
                                audit_sum[k] = audit_sum.get(k, 0) + v
                            page_exceptions.extend(excs)
                            if ok:
                                kept.append(norm)
                        if starting_over:  # Only now is there something to put in its place.
                            store.start_partition_over(run_id, muni)
                            starting_over = False
                        store.commit_building_page(
                            run_id=run_id,
                            municipality=muni,
                            buildings=kept,
                            audit_deltas=audit_sum,
                            exceptions=page_exceptions,
                            next_cursor=next_cursor if has_more else None,
                            finished=not has_more,
                            rows_seen=len(nodes),
                        )
                    _refuse_empty(store, run_id, muni)
                    break
                except Exception as exc:
                    part = store.get_partition(run_id, muni, "BBR_Bygning")
                    with_cursor = part and part["last_cursor"] and not starting_over
                    if with_cursor and _is_cursor_refused(exc) and restarts < max_cursor_restarts:
                        restarts += 1
                        starting_over = True
                        cursor = None
                        continue
                    store.mark_partition_status(
                        run_id, muni, "BBR_Bygning", "failed", error_message=str(exc)
                    )
                    if not continue_on_municipality_error or isinstance(
                        exc,
                        (
                            UnrecognisedStatusCodeError,
                            ConflictingVersionError,
                            SnapshotDriftError,
                            PaginationIntegrityError,
                        ),
                    ):
                        store.finalize_run(run_id)
                        raise
                    break

        # Skip DAR/Opgang join if building partition did not finish.
        b_after = store.get_partition(run_id, muni, "BBR_Bygning")
        if not b_after or b_after["status"] != "completed":
            continue
        dar_part = store.get_partition(run_id, muni, "DAR_Husnummer")
        if dar_part and dar_part["status"] == "completed":
            continue

        buildings = store.list_building_ids(run_id, muni)
        if not buildings:
            store.commit_entrances_for_municipality(
                run_id=run_id,
                municipality=muni,
                entrances=[],
                building_updates=[],
                exceptions=[],
                unresolved_count=0,
                disagreement_count=0,
                opgang_rows_seen=0,
                husnummer_rows_seen=0,
            )
            continue

        # Grouped entrance (Opgang) and DAR Husnummer queries. A failed DAR join never erases
        # the already-committed distinct building counts.
        try:
            building_ids = [b["building_id"] for b in buildings]
            opgange: list[dict[str, Any]] = []
            opgang_seen = 0
            for batch in _chunks(building_ids, group_batch_size):
                where = f"bygning:{{in:{json.dumps(batch)}}}"
                for nodes, _, _ in _fetch_paginated_partition(
                    data=data,
                    registry="BBR",
                    entity="BBR_Opgang",
                    fields=OPGANG_GQL_FIELDS,
                    where=where,
                    page_size=page_size,
                    snapshot_utc=snap,
                ):
                    opgang_seen += len(nodes)
                    for node in nodes:
                        norm = normalize_opgang_row(node)
                        if norm is not None:
                            opgange.append(norm)

            husnummer_ids = sorted(
                {
                    *(op["husnummer_id"] for op in opgange if op.get("husnummer_id")),
                    *(
                        b["building_husnummer_id"]
                        for b in buildings
                        if b.get("building_husnummer_id")
                    ),
                }
            )
            husnumre: dict[str, dict[str, Any]] = {}
            hn_seen = 0
            for batch in _chunks(husnummer_ids, group_batch_size):
                where = f"id_lokalId:{{in:{json.dumps(batch)}}}"
                for nodes, _, _ in _fetch_paginated_partition(
                    data=data,
                    registry="DAR",
                    entity="DAR_Husnummer",
                    fields=HUSNUMMER_GQL_FIELDS,
                    where=where,
                    page_size=page_size,
                    snapshot_utc=snap,
                ):
                    hn_seen += len(nodes)
                    for node in nodes:
                        norm = normalize_husnummer_row(node)
                        if norm is not None:
                            husnumre[norm["husnummer_id"]] = norm

            # Cross-check DAR.adgangTilBygning in grouped batches as well.
            for batch in _chunks(building_ids, group_batch_size):
                where = f"adgangTilBygning:{{in:{json.dumps(batch)}}}"
                for nodes, _, _ in _fetch_paginated_partition(
                    data=data,
                    registry="DAR",
                    entity="DAR_Husnummer",
                    fields=HUSNUMMER_GQL_FIELDS,
                    where=where,
                    page_size=page_size,
                    snapshot_utc=snap,
                ):
                    hn_seen += len(nodes)
                    for node in nodes:
                        norm = normalize_husnummer_row(node)
                        if norm is not None:
                            husnumre[norm["husnummer_id"]] = norm

            entrances, updates, excs, unresolved, disagreements = _resolve_entrances_for_buildings(
                municipality=muni,
                buildings=buildings,
                opgange=opgange,
                husnumre=husnumre,
            )
            store.commit_entrances_for_municipality(
                run_id=run_id,
                municipality=muni,
                entrances=entrances,
                building_updates=updates,
                exceptions=excs,
                unresolved_count=unresolved,
                disagreement_count=disagreements,
                opgang_rows_seen=opgang_seen,
                husnummer_rows_seen=hn_seen,
            )
        except (ProviderError, InventoryError) as exc:
            store.mark_partition_status(
                run_id, muni, "DAR_Husnummer", "failed", error_message=str(exc)
            )
            if not continue_on_municipality_error:
                store.finalize_run(run_id)
                raise

    return store.finalize_run(run_id)


def _iter_extract_records(path: Path) -> tuple[str, str | None, list[dict[str, Any]]]:
    """Read a JSON array, JSON object {effective_utc, records}, or NDJSON extract with SHA-256."""
    raw = path.read_bytes()
    checksum = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8").strip()
    if not text:
        return (checksum, None, [])
    if text.startswith("["):
        data = json.loads(text)
        if not isinstance(data, list):
            raise InventoryError(f"Expected JSON array in {path.name}")
        return (checksum, None, data)
    if text.startswith("{"):
        first_line, _, rest = text.partition("\n")
        if not rest.strip():
            obj = json.loads(text)
            if isinstance(obj, dict) and isinstance(obj.get("records"), list):
                return (checksum, obj.get("effective_utc"), obj["records"])
            return (checksum, obj.get("effective_utc") if isinstance(obj, dict) else None, [obj])
        # Try a multi-line JSON object first; if that fails, parse as NDJSON lines.
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as whole_err:
            lines = [line for line in text.splitlines() if line.strip()]
            try:
                records = [json.loads(line) for line in lines]
            except json.JSONDecodeError as line_err:
                raise InventoryError(
                    f"Malformed JSON/NDJSON extract in {path.name}: {line_err}"
                ) from whole_err
            return (checksum, None, records)
        if isinstance(obj, dict) and isinstance(obj.get("records"), list):
            return (checksum, obj.get("effective_utc"), obj["records"])
        if isinstance(obj, dict):
            return (checksum, obj.get("effective_utc"), [obj])
        raise InventoryError(f"Expected JSON object or NDJSON in {path.name}")
    try:
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
    except json.JSONDecodeError as exc:
        raise InventoryError(f"Malformed JSON/NDJSON extract in {path.name}: {exc}") from exc
    return (checksum, None, records)


def sync_from_extracts(
    *,
    store: InventoryStore,
    preset: InventoryPreset,
    run_id: str,
    buildings_path: Path,
    opgang_path: Path | None = None,
    husnummer_path: Path | None = None,
    snapshot_utc: str | None = None,
    allow_mixed_snapshots: bool = False,
) -> dict[str, Any]:
    """Stream full BBR/DAR extract files through the exact same normaliser and store.

    Importing the same files into a run again replaces what it held; other files need a run of
    their own."""
    b_sha, b_eff, b_rows = _iter_extract_records(buildings_path)
    op_sha, op_eff, op_rows = (
        _iter_extract_records(opgang_path) if opgang_path is not None else (None, None, [])
    )
    hn_sha, hn_eff, hn_rows = (
        _iter_extract_records(husnummer_path) if husnummer_path is not None else (None, None, [])
    )

    eff_dates = {d for d in (b_eff, op_eff, hn_eff) if d}
    if len(eff_dates) > 1 and not allow_mixed_snapshots:
        raise SnapshotDriftError(
            f"Refusing to combine inconsistent extract snapshots without explicit qualification: "
            f"{sorted(eff_dates)}"
        )
    snap = snapshot_utc or b_eff or store.pinned_instant(run_id) or datetime.now(UTC).isoformat()
    checksums = {
        "buildings": {"file": buildings_path.name, "sha256": b_sha, "effective_utc": b_eff},
        **(
            {"opgang": {"file": opgang_path.name, "sha256": op_sha, "effective_utc": op_eff}}
            if opgang_path is not None
            else {}
        ),
        **(
            {
                "husnummer": {
                    "file": husnummer_path.name,
                    "sha256": hn_sha,
                    "effective_utc": hn_eff,
                }
            }
            if husnummer_path is not None
            else {}
        ),
        "mixed_snapshots_qualified": bool(len(eff_dates) > 1 and allow_mixed_snapshots),
    }
    with store.syncing(run_id):
        store.create_or_resume_run(
            run_id=run_id,
            preset=preset,
            source_version="BBR/DAR bulk extract",
            snapshot_utc=snap,
            registration_utc=snap,
            effective_utc=snap,
            source_checksums=checksums,
        )

        by_muni: dict[str, list[dict[str, Any]]] = {m: [] for m in preset.municipalities}
        for raw in b_rows:
            norm = normalize_building_row(raw, snap)
            if norm["municipality"] in by_muni:
                by_muni[norm["municipality"]].append(norm)

        norm_opgange = [o for o in (normalize_opgang_row(r) for r in op_rows) if o is not None]
        norm_husnumre = {
            h["husnummer_id"]: h
            for h in (normalize_husnummer_row(r) for r in hn_rows)
            if h is not None
        }

        for muni in preset.municipalities:
            kept: list[dict[str, Any]] = []
            audit_sum: dict[str, int] = {}
            excs: list[dict[str, Any]] = []
            muni_rows = by_muni[muni]
            for norm in muni_rows:
                ok, delta, row_excs = evaluate_building(norm, preset, muni)
                for k, v in delta.items():
                    audit_sum[k] = audit_sum.get(k, 0) + v
                excs.extend(row_excs)
                if ok:
                    kept.append(norm)
            store.clear_partition(run_id, muni)
            store.commit_building_page(
                run_id=run_id,
                municipality=muni,
                buildings=kept,
                audit_deltas=audit_sum,
                exceptions=excs,
                next_cursor=None,
                finished=True,
                rows_seen=len(muni_rows),
            )
            _refuse_empty(store, run_id, muni)
            if not norm_husnumre:
                continue  # Without house numbers there is nothing to join: the addresses stay open.
            buildings = store.list_building_ids(run_id, muni)
            entrances, updates, ent_excs, unresolved, disagreements = (
                _resolve_entrances_for_buildings(
                    municipality=muni,
                    buildings=buildings,
                    opgange=norm_opgange,
                    husnumre=norm_husnumre,
                )
            )
            store.commit_entrances_for_municipality(
                run_id=run_id,
                municipality=muni,
                entrances=entrances,
                building_updates=updates,
                exceptions=ent_excs,
                unresolved_count=unresolved,
                disagreement_count=disagreements,
                opgang_rows_seen=len(norm_opgange),
                husnummer_rows_seen=len(norm_husnumre),
            )
            if opgang_path is None:
                store.mark_partition_status(run_id, muni, "BBR_Opgang", "pending")

        return store.finalize_run(run_id)


def recount_partition(
    *,
    store: InventoryStore,
    run_id: str,
    municipality: str,
    preset: InventoryPreset,
    data=None,
    extract_path: Path | None = None,
    page_size: int = 1000,
) -> dict[str, Any]:
    """Independently recount one municipality partition from a second query or extract."""
    muni = normalize_municipality_code(municipality)
    status = store.run_status(run_id)
    snap = status["effective_utc"]
    stored_ids = {b["building_id"] for b in store.list_building_ids(run_id, muni)}

    recounted_ids: set[str] = set()
    if extract_path is not None:
        _, _, rows = _iter_extract_records(extract_path)
        for raw in rows:
            norm = normalize_building_row(raw, snap)
            if norm["municipality"] != muni:
                continue
            ok, _, _ = evaluate_building(norm, preset, muni)
            if ok:
                recounted_ids.add(norm["building_id"])
        method = f"extract:{extract_path.name}"
    elif data is not None:
        where = f"kommunekode:{{eq:{json.dumps(muni)}}}"
        for nodes, _, _ in _fetch_paginated_partition(
            data=data,
            registry="BBR",
            entity="BBR_Bygning",
            fields=BUILDING_GQL_FIELDS,
            where=where,
            page_size=page_size,
            snapshot_utc=snap,
        ):
            for raw in nodes:
                norm = normalize_building_row(raw, snap)
                ok, _, _ = evaluate_building(norm, preset, muni)
                if ok:
                    recounted_ids.add(norm["building_id"])
        method = "graphql_recount"
    else:
        raise ValueError("Supply either data or extract_path to recount a partition")

    result = {
        "municipality": muni,
        "method": method,
        "snapshot_utc": snap,
        "stored_count": len(stored_ids),
        "recounted_count": len(recounted_ids),
        "matched": stored_ids == recounted_ids,
        "only_in_stored": sorted(stored_ids - recounted_ids)[:20],
        "only_in_recounted": sorted(recounted_ids - stored_ids)[:20],
    }
    store.record_recount(run_id, result)
    return result
