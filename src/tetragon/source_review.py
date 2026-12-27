"""Read-only evidence inventory. Sources are data, never geometry authority by themselves."""

import hashlib
import json
import math
from collections import Counter

from tetragon.storage import contained


def verified_reference(workspace, project, reference_id):
    ref = next((r for r in project.references if r.id == reference_id), None)
    if ref is None:
        raise ValueError("Unknown reference ID")
    directory = workspace.project_dir(project.id)
    path = contained(directory, directory / ref.relative_path)
    if not path.is_file() or path.stat().st_size > 250_000_000:
        raise ValueError("Reference missing or exceeds 250 MB")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != ref.sha256:
        raise ValueError("Reference hash mismatch")
    return ref, path


def reference_json(workspace, project, reference_id):
    ref, path = verified_reference(workspace, project, reference_id)
    if path.suffix.lower() not in (".json", ".geojson") or path.stat().st_size > 20_000_000:
        raise ValueError("Expected a JSON reference no larger than 20 MB")
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError("Expected a source JSON object")
    return ref, data


def catalog_item(workspace, project, reference_id, item_id):
    ref, data = reference_json(workspace, project, reference_id)
    items = data.get("items", [])
    if not isinstance(items, list) or len(items) > 1000:
        raise ValueError("Invalid or oversized Skråfoto catalogue")
    matches = [i for i in items if isinstance(i, dict) and i.get("id") == item_id]
    if len(matches) != 1:
        raise ValueError("Skråfoto item is missing or ambiguous in this catalogue")
    return ref, matches[0]


def image_metadata(item):
    props = item.get("properties") or {}
    if not isinstance(props, dict) or not isinstance(item.get("id"), str):
        raise ValueError("Invalid Skråfoto item metadata")
    for key in ("gsd", "estimated_accuracy"):
        value = props.get(key)
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError("Invalid Skråfoto numeric metadata")
    direction = props.get("direction")
    if direction not in ("north", "east", "south", "west", "nadir", None):
        direction = "unknown"
    return {
        "id": item.get("id"),
        "collection": item.get("collection"),
        "captured_at": props.get("datetime"),
        "direction": direction,
        "original_gsd_m": props.get("gsd"),
        "provider_estimated_accuracy": props.get("estimated_accuracy"),
        "original_shape": props.get("proj:shape"),
        "license": props.get("license"),
        "has_camera_orientation": all(
            k in props for k in ("pers:rotation_matrix", "pers:interior_orientation")
        ),
    }


def inspect_sources(workspace, project):
    references, facts, imagery, issues = [], [], [], []
    bbr_fields = {
        "byg026Opfoerelsesaar": ("construction_year", "year"),
        "byg027OmTilbygningsaar": ("alteration_year", "year"),
        "byg038SamletBygningsareal": ("total_building_area", "m2"),
        "byg039BygningensSamledeBoligAreal": ("residential_area", "m2"),
        "byg041BebyggetAreal": ("built_area", "m2"),
        "byg054AntalEtager": ("storey_count", "count"),
        "byg032YdervaeggensMateriale": ("exterior_material_code", "BBR code"),
        "byg033Tagdaekningsmateriale": ("roof_material_code", "BBR code"),
    }
    catalogue = None
    catalogue_db = workspace.root / "archives" / "catalogue.sqlite3"
    if catalogue_db.is_file():
        from tetragon.archives.catalogue import ArchiveCatalogue

        catalogue = ArchiveCatalogue(workspace.root)

    for ref in project.references:
        entry = {
            "id": ref.id,
            "name": ref.name,
            "kind": ref.kind,
            "sha256": ref.sha256,
            "imported_at": ref.captured_at,
            "note": ref.note,
            "calibration": ref.calibration.model_dump() if ref.calibration else None,
        }
        try:
            _, path = verified_reference(workspace, project, ref.id)
            entry.update(integrity="verified", bytes=path.stat().st_size)
            if catalogue is not None:
                lineage = catalogue.lineage_for_reference(project.id, ref.id, ref.sha256)
                if lineage["acquisitions"] or lineage["derivatives"]:
                    entry["archive_lineage"] = lineage
                    for acq in lineage["acquisitions"]:
                        if acq.get("retention_status") in ("withdrawn", "retention_expired"):
                            issues.append(
                                {
                                    "reference_id": ref.id,
                                    "issue": (
                                        f"Archive acquisition {acq['acquisition_id']} is "
                                        f"{acq['retention_status']}; review reuse before proceeding"
                                    ),
                                }
                            )
                    for deriv in lineage["derivatives"]:
                        if (
                            deriv.get("reference_id") == ref.id
                            and deriv.get("parent_reference_id")
                            and any(
                                r.id == deriv["parent_reference_id"]
                                and r.sha256 != deriv["parent_sha256"]
                                for r in project.references
                            )
                        ):
                            issues.append(
                                {
                                    "reference_id": ref.id,
                                    "issue": (
                                        f"Derivative {deriv['derivative_id']} parent hash mismatch; "
                                        "regenerate and recalibrate from current parent PDF"
                                    ),
                                }
                            )
            if ref.kind == "api" and path.suffix == ".json":
                _, data = reference_json(workspace, project, ref.id)
                provenance = data.get("provenance", {})
                entry["provider"] = {
                    k: provenance.get(k)
                    for k in ("provider", "registry", "retrieved_at", "valid_at")
                }
                if provenance.get("registry") == "BBR":
                    rows = data.get("results", [])
                    if (
                        not isinstance(rows, list)
                        or len(rows) > 1000
                        or not all(isinstance(r, dict) for r in rows)
                    ):
                        raise ValueError("Invalid or oversized BBR snapshot")
                    for row in rows:
                        for field, (label, unit) in bbr_fields.items():
                            if field in row:
                                facts.append(
                                    dict(
                                        reference_id=ref.id,
                                        record_id=row.get("id_lokalId"),
                                        field=field,
                                        label=label,
                                        value=row[field],
                                        unit=unit,
                                        interpretation="Registry fact; not a measured model dimension",
                                    )
                                )
                if isinstance(data.get("items"), list):
                    items = data["items"]
                    if len(items) > 1000:
                        raise ValueError("Catalogue exceeds 1000 items")
                    imagery.append(
                        dict(
                            reference_id=ref.id,
                            has_more=bool(data.get("has_more")),
                            items=[image_metadata(i) for i in items if isinstance(i, dict)],
                        )
                    )
        except (ValueError, OSError, TypeError, KeyError) as exc:
            entry["integrity"] = "unverified"
            issues.append(
                {
                    "reference_id": ref.id,
                    "issue": str(exc)
                    if isinstance(exc, ValueError)
                    else "Reference could not be inspected",
                }
            )
        references.append(entry)
    directions = Counter(i["direction"] or "unknown" for group in imagery for i in group["items"])
    return {
        "project_id": project.id,
        "project_revision": project.revision,
        "references": references,
        "registry_facts": facts,
        "imagery_catalogues": imagery,
        "retained_view_counts": dict(directions),
        "missing_retained_views": [
            d for d in ("north", "east", "south", "west", "nadir") if not directions[d]
        ],
        "issues": issues,
        "uncalibrated_plan_ids": [
            r.id for r in project.references if r.kind == "plan" and not r.calibration
        ],
        "model_evidence_counts": dict(Counter(e.evidence.status for e in project.elements)),
        "project_notes": project.notes,
        "limits": [
            "File integrity does not establish that a source describes this address or the current building.",
            "Missing views describe the retained catalogue only; they may exist in another search/page.",
            "Original-image GSD and provider accuracy do not describe preview resolution or facade measurement accuracy.",
            "BBR area definitions and partial model scope must be reconciled before comparison.",
            "Dataforsyningen WMS maps are context, not independently verified parcel boundaries.",
        ],
    }
