"""Fast pure-Python pre-build health check for Tetragon projects (no FreeCAD required).

Combines drafting layout checks, evidence/quality notes, per-element opening checks across
every wall, rainwater that doesn't connect, custom family drift, empty sheets / unannotated
views, latest build freshness and labels printing over each other on its sheets, and the
latest geometry audit JSON on disk when present.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any

from pydantic import ValidationError

from tetragon.balcony_doors import deck_level_misses
from tetragon.design_options import state
from tetragon.errors import validation_errors
from tetragon.facade_lines import door_lines_off_transoms
from tetragon.label_collisions import collisions as label_collisions
from tetragon.layout import check_layout
from tetragon.library import FamilyLibrary
from tetragon.models import Project
from tetragon.rainwater_checks import rainwater_issues
from tetragon.storage import UnknownProject, Workspace, contained

CHECKS = ("layout", "evidence", "openings", "rainwater", "families", "sheets", "build", "audit")


def _finding(
    code: str,
    severity: str,
    message: str,
    element_ids: list[str] | tuple[str, ...] = (),
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "severity": severity,
        "message": message,
        "element_ids": list(element_ids),
    }
    if details:
        item["details"] = details
    return item


def _coexist(a: dict, b: dict, option_sets: dict[str, str]) -> bool:
    opt_a, opt_b = a.get("design_option"), b.get("design_option")
    if opt_a and opt_b and opt_a != opt_b and option_sets.get(opt_a) == option_sets.get(opt_b):
        return False
    return (
        a.get("phase_created", "existing") == "existing"
        and b.get("phase_created", "existing") == "existing"
    ) or (
        a.get("phase_demolished", "none") == "none" and b.get("phase_demolished", "none") == "none"
    )


def check_openings(data: dict) -> list[dict[str, Any]]:
    """Inspect every window/door across every wall for unhosted, out-of-bounds or overlapping
    conditions without stopping at the first error, and warn where a glazed door's transom or
    horizontal glazing bar just misses the window transoms on its facade, or a balcony's deck
    stands above the threshold of the door onto it or more than a step below."""
    findings: list[dict[str, Any]] = []
    elements = data.get("elements") or []
    walls = {e["id"]: e for e in elements if isinstance(e, dict) and e.get("kind") == "wall"}
    option_sets = {
        opt["id"]: opt_set["id"]
        for opt_set in data.get("option_sets") or []
        for opt in opt_set.get("options") or []
        if isinstance(opt, dict) and "id" in opt and isinstance(opt_set, dict) and "id" in opt_set
    }
    per_host: dict[str, list[dict]] = {}

    for elem in elements:
        if not isinstance(elem, dict) or elem.get("kind") not in ("window", "door"):
            continue
        eid = elem.get("id", "<unknown>")
        host_id = elem.get("host")
        host = walls.get(host_id)
        if host is None:
            findings.append(
                _finding(
                    "unhosted_opening",
                    "error",
                    f"Opening '{eid}' references missing or non-wall host '{host_id}'",
                    [eid],
                    {"host": host_id},
                )
            )
            continue
        if host.get("storey") != elem.get("storey"):
            findings.append(
                _finding(
                    "unhosted_opening",
                    "error",
                    f"Opening '{eid}' on storey '{elem.get('storey')}' does not match host wall "
                    f"'{host_id}' on storey '{host.get('storey')}'",
                    [eid, host_id],
                    {"opening_storey": elem.get("storey"), "host_storey": host.get("storey")},
                )
            )
            continue

        start, end = host.get("start"), host.get("end")
        if start and end:
            from tetragon.wall_arcs import length as wall_length

            wall_len = wall_length(host)
        else:
            wall_len = 0.0
        offset = float(elem.get("offset_mm", 0.0))
        width = float(elem.get("width_mm", 0.0))
        sill = float(elem.get("sill_mm", 0.0))
        height = float(elem.get("height_mm", 0.0))
        wall_h = float(host.get("height_mm", 0.0))
        wall_t = float(host.get("thickness_mm", 300.0))

        if offset < -1e-6 or offset + width > wall_len + 1e-6:
            findings.append(
                _finding(
                    "opening_out_of_bounds",
                    "error",
                    f"Opening '{eid}' ({offset:g}..{offset + width:g} mm) extends outside host "
                    f"wall '{host_id}' (length {wall_len:g} mm)",
                    [eid, host_id],
                    {
                        "offset_mm": offset,
                        "width_mm": width,
                        "wall_length_mm": round(wall_len, 3),
                    },
                )
            )
        if sill < -1e-6 or sill + height > wall_h + 1e-6:
            findings.append(
                _finding(
                    "opening_out_of_bounds",
                    "error",
                    f"Opening '{eid}' ({sill:g}..{sill + height:g} mm) extends outside host wall "
                    f"'{host_id}' height ({wall_h:g} mm)",
                    [eid, host_id],
                    {"sill_mm": sill, "height_mm": height, "wall_height_mm": wall_h},
                )
            )
        recess = elem.get("recess_mm")
        depth = float(elem.get("depth_mm", 100.0))
        if recess is not None and float(recess) + depth > wall_t + 1e-6:
            findings.append(
                _finding(
                    "opening_exceeds_wall_thickness",
                    "error",
                    f"Opening '{eid}' frame recess+depth ({float(recess) + depth:g} mm) exceeds "
                    f"host wall '{host_id}' thickness ({wall_t:g} mm)",
                    [eid, host_id],
                    {"recess_mm": float(recess), "depth_mm": depth, "wall_thickness_mm": wall_t},
                )
            )

        for other in per_host.setdefault(host_id, []):
            if not _coexist(elem, other, option_sets):
                continue
            o_off = float(other.get("offset_mm", 0.0))
            o_w = float(other.get("width_mm", 0.0))
            o_sill = float(other.get("sill_mm", 0.0))
            o_h = float(other.get("height_mm", 0.0))
            if (
                offset < o_off + o_w
                and o_off < offset + width
                and sill < o_sill + o_h
                and o_sill < sill + height
            ):
                findings.append(
                    _finding(
                        "overlapping_openings",
                        "error",
                        f"Openings '{eid}' and '{other['id']}' overlap on wall '{host_id}'",
                        [eid, other["id"], host_id],
                    )
                )
        per_host[host_id].append(elem)

    for miss in door_lines_off_transoms(data):
        line = "transom" if miss["line"] == "transom" else "horizontal glazing bar"
        findings.append(
            _finding(
                "door_line_off_transom",
                "warning",
                f"Door '{miss['door']}''s {line} is {abs(miss['off_mm']):g} mm "
                f"{'above' if miss['off_mm'] > 0 else 'below'} window '{miss['window']}''s "
                "transom on the same facade",
                [miss["door"], miss["window"]],
                {k: miss[k] for k in ("line", "z_mm", "transom_z_mm", "off_mm", "fix")},
            )
        )
    for miss in deck_level_misses(data):
        where = (
            f"{-miss['step_mm']:g} mm above"
            if miss["step_mm"] < 0
            else f"{miss['step_mm']:g} mm below"
        )
        findings.append(
            _finding(
                "balcony_deck_level",
                "warning",
                f"Balcony '{miss['balcony']}''s deck is {where} door '{miss['door']}''s threshold",
                [miss["door"], miss["balcony"]],
                {k: miss[k] for k in ("threshold_mm", "deck_mm", "step_mm", "fix")},
            )
        )
    return findings


def _check_rainwater_findings(data: dict) -> list[dict[str, Any]]:
    """Rainwater that doesn't connect (tetragon.rainwater_checks), as warnings."""
    return [
        _finding(i["code"], "warning", i["message"], i["element_ids"], i["details"] or None)
        for i in rainwater_issues(data)
    ]


def _check_layout_findings(project: Project) -> list[dict[str, Any]]:
    result = check_layout(Project.model_validate(state(project.model_dump(mode="json"))))
    findings: list[dict[str, Any]] = []
    for issue in result["issues"]:
        ids = [issue["element"]]
        if issue.get("opening"):
            ids.append(issue["opening"])
        extra = {
            k: v
            for k, v in issue.items()
            if k not in ("severity", "code", "element", "opening", "message")
        }
        findings.append(
            _finding(
                f"layout_{issue['code']}",
                issue["severity"],
                issue["message"],
                ids,
                extra or None,
            )
        )
    return findings


def _check_evidence_findings(project: Project | None, data: dict) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    elements = data.get("elements") or []
    by_status = Counter((e.get("evidence") or {}).get("status", "design") for e in elements)
    estimated_ids = [
        e["id"] for e in elements if (e.get("evidence") or {}).get("status") == "estimated"
    ]
    design_ids = [
        e["id"] for e in elements if (e.get("evidence") or {}).get("status", "design") == "design"
    ]
    notes = project.quality_notes() if project is not None else []
    for note in notes:
        if "estimated geometry" in note:
            findings.append(
                _finding(
                    "estimated_geometry",
                    "info",
                    note,
                    estimated_ids,
                    {"estimated_count": len(estimated_ids), "by_status": dict(by_status)},
                )
            )
        elif "Local coordinates only" in note:
            findings.append(_finding("ungeoreferenced_site", "info", note))
        elif "Vertical datum is unknown" in note:
            findings.append(_finding("unknown_vertical_datum", "info", note))
        elif "No building geometry yet" in note:
            findings.append(_finding("empty_model", "info", note))
        else:
            findings.append(_finding("quality_note", "warning", note))
    if design_ids:
        findings.append(
            _finding(
                "unverified_evidence",
                "info",
                f"{len(design_ids)} element(s) carry unverified 'design' evidence",
                design_ids,
                {"design_count": len(design_ids), "by_status": dict(by_status)},
            )
        )
    return findings


def _check_family_findings(
    workspace: Workspace, project_id: str, data: dict
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    library = FamilyLibrary(workspace)
    usage = library.usage(project_ids=[project_id])
    customs = library.customs()
    elements = data.get("elements") or []
    for fid, entry in usage.get("families", {}).items():
        members = [e for e in elements if e.get("family") == fid]
        if entry.get("behind", 0) > 0:
            latest_rev = customs[fid].revision if fid in customs else None
            behind_ids = [
                e["id"]
                for e in members
                if e.get("family_revision") is not None and e.get("family_revision") != latest_rev
            ]
            findings.append(
                _finding(
                    "family_drift",
                    "warning",
                    f"Family '{fid}' has {entry['behind']} instance(s) behind saved revision "
                    f"{latest_rev}",
                    behind_ids,
                    {
                        "family_id": fid,
                        "behind": entry["behind"],
                        "current": entry["current"],
                        "latest_revision": latest_rev,
                    },
                )
            )
        if entry.get("source") == "missing":
            findings.append(
                _finding(
                    "missing_family",
                    "warning",
                    f"Family '{fid}' is referenced by {entry['instances']} element(s) but is not "
                    "in the library",
                    [e["id"] for e in members],
                    {"family_id": fid, "instances": entry["instances"]},
                )
            )
        elif entry.get("unlinked", 0) > 0 and entry.get("source") == "custom":
            unlinked_ids = [e["id"] for e in members if e.get("family_revision") is None]
            findings.append(
                _finding(
                    "unlinked_family_instances",
                    "info",
                    f"Family '{fid}' has {entry['unlinked']} unlinked instance(s) without a "
                    "recorded family_revision",
                    unlinked_ids,
                    {"family_id": fid, "unlinked": entry["unlinked"]},
                )
            )
    return findings


def _check_sheet_findings(data: dict) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for sheet in data.get("sheets") or []:
        if not (sheet.get("views") or []):
            label = sheet.get("number") or sheet.get("id", "<unknown>")
            findings.append(
                _finding(
                    "empty_sheet",
                    "warning",
                    f"Composed sheet '{label}' ({sheet['id']}) has zero views",
                    [sheet["id"]],
                    {"sheet_number": sheet.get("number"), "name": sheet.get("name")},
                )
            )
    for drawing in data.get("drawings") or []:
        if not (drawing.get("annotations") or []):
            title = drawing.get("title") or drawing.get("id", "<unknown>")
            findings.append(
                _finding(
                    "unannotated_view",
                    "info",
                    f"View '{title}' ({drawing['id']}) has zero annotations",
                    [drawing["id"]],
                    {"kind": drawing.get("kind")},
                )
            )
    return findings


def _latest_build_pointer(workspace: Workspace, project_id: str) -> dict | None:
    project_dir = workspace.project_dir(project_id)
    pointer = contained(workspace.root, project_dir / "latest-build.json")
    if not pointer.is_file():
        return None
    try:
        return json.loads(pointer.read_text())
    except (OSError, ValueError):
        return None


def _check_build_findings(
    workspace: Workspace, project_id: str, revision: int
) -> tuple[list[dict[str, Any]], dict | None]:
    latest = _latest_build_pointer(workspace, project_id)
    if latest is None:
        return [
            _finding(
                "no_build",
                "info",
                "Project has not been built yet; run build_project",
            )
        ], None
    build_rev = latest.get("revision")
    if build_rev != revision:
        return [
            _finding(
                "stale_build",
                "warning",
                f"Latest build {latest.get('build_id')} is at revision {build_rev}, behind "
                f"project revision {revision}",
                [],
                {
                    "build_id": latest.get("build_id"),
                    "build_revision": build_rev,
                    "project_revision": revision,
                },
            )
        ], latest
    return [], latest


def _check_label_findings(
    workspace: Workspace, project_id: str, latest_build: dict | None
) -> list[dict[str, Any]]:
    """One warning per sheet of the latest build whose labels print over each other."""
    if not latest_build or not latest_build.get("build_id"):
        return []
    build_dir = contained(
        workspace.root, workspace.project_dir(project_id) / "builds" / str(latest_build["build_id"])
    )
    if not build_dir.is_dir():
        return []
    findings = []
    for path in sorted(build_dir.glob("*.svg")):
        try:
            hits = label_collisions(path.read_text())
        except (OSError, ValueError, ET.ParseError):
            continue
        if hits:
            findings.append(
                _finding(
                    "label_collisions",
                    "warning",
                    f"{path.name}: {len(hits)} pair(s) of labels print over each other",
                    [],
                    {
                        "sheet": path.name,
                        "build_id": latest_build["build_id"],
                        "count": len(hits),
                        "collisions": hits[:10],
                    },
                )
            )
    return findings


def _check_audit_findings(
    workspace: Workspace, project_id: str, latest_build: dict | None
) -> list[dict[str, Any]]:
    project_dir = workspace.project_dir(project_id)
    audits_dir = contained(workspace.root, project_dir / "audits")
    if not audits_dir.is_dir():
        return []
    candidates = []
    if latest_build and latest_build.get("build_id"):
        bid = latest_build["build_id"]
        candidates = sorted(
            audits_dir.glob(f"{bid}-*.json"),
            key=lambda p: (p.stat().st_mtime, p.name),
        )
        exact = audits_dir / f"{bid}.json"
        if not candidates and exact.is_file():
            candidates = [exact]
    if not candidates:
        candidates = sorted(
            audits_dir.glob("*.json"),
            key=lambda p: (p.stat().st_mtime, p.name),
        )
    for path in reversed(candidates):
        try:
            audit_data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        scan = audit_data.get("intersection_scan") or {}
        clash_findings = scan.get("findings") or []
        clash_count = len(clash_findings)
        if clash_count > 0:
            involved = sorted(
                {
                    eid
                    for row in clash_findings
                    for eid in (row.get("a"), row.get("b"))
                    if isinstance(eid, str) and eid
                }
            )
            return [
                _finding(
                    "geometry_clashes",
                    "error",
                    f"Latest geometry audit ({path.name}) found {clash_count} clash(es)",
                    involved,
                    {
                        "clash_count": clash_count,
                        "build_id": audit_data.get("build_id"),
                        "audit_path": path.name,
                        "status": scan.get("status", "unknown"),
                    },
                )
            ]
        return []
    return []


def lint_project(
    workspace: Workspace, project_id: str, checks: list[str] | None = None
) -> dict[str, Any]:
    """Run pure-Python pre-build health checks on a project without invoking FreeCAD."""
    if checks is not None:
        unknown = sorted(set(checks) - set(CHECKS))
        if unknown:
            raise ValueError(f"Unknown lint checks {unknown}; choose from {', '.join(CHECKS)}")
        active = set(checks)
    else:
        active = set(CHECKS)

    project_dir = workspace.project_dir(project_id)
    project_path = contained(workspace.root, project_dir / "project.json")
    if not project_path.is_file():
        raise UnknownProject(project_id)

    raw = json.loads(project_path.read_text())
    project: Project | None = None
    model_errors: list[dict[str, Any]] = []
    try:
        project = Project.model_validate(raw)
        data = project.model_dump(mode="json")
    except ValidationError as exc:
        data = raw
        model_errors = validation_errors(exc)

    revision = int(data.get("revision", 0))
    all_findings: list[dict[str, Any]] = []

    opening_errors = False
    if "openings" in active:
        opening_findings = check_openings(data)
        all_findings.extend(opening_findings)
        opening_errors = any(f["severity"] == "error" for f in opening_findings)
    # If raw project failed validation for non-opening reasons, always report them
    # (never let opening warnings suppress schema errors).
    if model_errors and not opening_errors:
        for err in model_errors:
            loc = ".".join(str(part) for part in err["loc"]) or "project"
            all_findings.append(
                _finding(
                    "validation_error",
                    "error",
                    f"{loc}: {err['msg']}",
                    [],
                    {"loc": err["loc"]},
                )
            )
    if "rainwater" in active and project is not None:
        all_findings.extend(_check_rainwater_findings(data))
    if "layout" in active and project is not None:
        all_findings.extend(_check_layout_findings(project))
    if "evidence" in active:
        all_findings.extend(_check_evidence_findings(project, data))
    if "families" in active:
        all_findings.extend(_check_family_findings(workspace, project_id, data))
    if "sheets" in active:
        all_findings.extend(_check_sheet_findings(data))
    latest_build = _latest_build_pointer(workspace, project_id)
    if "build" in active:
        build_findings, latest_build = _check_build_findings(workspace, project_id, revision)
        all_findings.extend(build_findings)
        all_findings.extend(_check_label_findings(workspace, project_id, latest_build))
    if "audit" in active:
        all_findings.extend(_check_audit_findings(workspace, project_id, latest_build))

    errors = [f for f in all_findings if f["severity"] == "error"]
    warnings = [f for f in all_findings if f["severity"] == "warning"]
    info = [f for f in all_findings if f["severity"] == "info"]

    return {
        "project_id": project_id,
        "revision": revision,
        "ok": len(errors) == 0,
        "counts": {
            "errors": len(errors),
            "warnings": len(warnings),
            "info": len(info),
        },
        "errors": errors,
        "warnings": warnings,
        "info": info,
    }
