"""Source-aware schedules and repeatable drawing definitions; no inferred survey accuracy."""

import math
from collections import Counter

from tetragon.models import Opening, Project, Slab, Wall


def building_schedule(project: Project) -> dict:
    storeys = {s.id: s for s in project.storeys}
    walls = {e.id: e for e in project.elements if isinstance(e, Wall)}
    unresolved = []

    def evidence(obj, key):
        item = obj.parameter_evidence.get(key)
        if item is None or item.status not in ("measured", "documented"):
            unresolved.append(
                {"id": obj.id, "parameter": key, "status": item.status if item else "unverified"}
            )
        return (
            item.model_dump(mode="json")
            if item
            else {
                "status": "unverified",
                "source_ids": [],
                "note": "No parameter-specific evidence recorded",
            }
        )

    from tetragon.areas import gross_areas

    # Revit's Gross Building area per level (tetragon.areas): None where its walls don't close.
    gross = {row["storey"]: row["area_m2"] for row in gross_areas(project.model_dump(mode="json"))}
    levels = [
        {
            "id": s.id,
            "name": s.name,
            "gross_area_m2": gross.get(s.id),
            "datum_mm": s.elevation_mm,
            "finished_floor_mm": s.elevation_mm + s.finished_floor_offset_mm,
            "height_mm": s.height_mm,
            "clear_height_mm": s.clear_height_mm,
            "evidence": {
                key: evidence(s, key)
                for key in (
                    "elevation_mm",
                    "finished_floor_offset_mm",
                    "height_mm",
                    "clear_height_mm",
                )
            },
        }
        for s in project.storeys
    ]
    openings, floors = [], []
    for e in project.elements:
        s = storeys[e.storey]
        if isinstance(e, Opening):
            host = walls[e.host]
            sill = host.base_mm + e.sill_mm - s.finished_floor_offset_mm
            openings.append(
                {
                    "id": e.id,
                    "kind": e.kind,
                    "storey": e.storey,
                    "width_mm": e.width_mm,
                    "height_mm": e.height_mm,
                    "sill_above_finished_floor_mm": sill,
                    "sill_elevation_mm": s.elevation_mm + host.base_mm + e.sill_mm,
                    "head_elevation_mm": s.elevation_mm + host.base_mm + e.sill_mm + e.height_mm,
                    "sill_evidence": evidence(e, "sill_mm"),
                    "external_sill": e.external_sill.model_dump()
                    if getattr(e, "external_sill", None)
                    else None,
                }
            )
            if e.head_arch:
                # Only openings with a stik gain these; the others' rows stay as they were.
                rise = e.head_arch.rise_mm
                note = f"Stik: segmental, rise {rise:g} mm" if rise else "Stik: flat"
                if getattr(e, "external_sill", None) and e.external_sill.material:
                    note += f"; sill: {e.external_sill.material}"
                openings[-1].update(head_arch=e.head_arch.model_dump(), head_arch_note=note)
        if isinstance(e, Slab):
            top = s.elevation_mm + e.base_mm + e.thickness_mm
            floors.append(
                {
                    "id": e.id,
                    "storey": e.storey,
                    "bottom_mm": s.elevation_mm + e.base_mm,
                    "top_mm": top,
                    "offset_to_finished_floor_mm": top
                    - s.elevation_mm
                    - s.finished_floor_offset_mm,
                    "thickness_mm": e.thickness_mm,
                    "layers": [layer.model_dump() for layer in e.layers],
                    "thickness_evidence": evidence(e, "thickness_mm"),
                }
            )
    return {
        "project_id": project.id,
        "revision": project.revision,
        "units": "mm",
        "vertical_datum": project.site.vertical_datum,
        "storeys": levels,
        "floors": floors,
        "openings": openings,
        "element_counts": dict(Counter(e.kind for e in project.elements)),
        "unverified_parameters": unresolved,
        "note": "Geometric precision is separate from source accuracy. Documented historical dimensions do not establish current as-built dimensions.",
    }


def opening_schedule(project: Project) -> dict:
    """Resolved joinery geometry with source evidence kept separate from design defaults."""
    from tetragon.models import Window
    from tetragon.opening_layout import door_columns, door_transoms, window_panes

    base = {item["id"]: item for item in building_schedule(project)["openings"]}
    items = []
    for opening in project.elements:
        if not isinstance(opening, Opening):
            continue
        spec = opening.model_dump(mode="json")
        item = {
            **base[opening.id],
            "name": opening.name,
            "host": opening.host,
            "family": opening.family,
            "product": spec["product"],
            "evidence": spec["evidence"],
            "parameter_evidence": spec["parameter_evidence"],
            "parameters": {
                k: v
                for k, v in spec.items()
                if k
                not in (
                    "id",
                    "name",
                    "kind",
                    "host",
                    "storey",
                    "family",
                    "family_revision",
                    "product",
                    "evidence",
                    "parameter_evidence",
                    "material",
                    "display_color",
                )
            },
        }
        if isinstance(opening, Window):
            panes = window_panes(spec)
            item.update(
                fag_count=opening.columns,
                row_count=opening.rows,
                column_clear_widths_mm=[p["width_mm"] for p in panes if p["row"] == 0],
                row_clear_heights_mm=[p["height_mm"] for p in panes if p["column"] == 0],
                panes=[
                    {
                        **pane,
                        "glass_width_mm": pane["width_mm"] - 2 * opening.sash_mm,
                        "glass_height_mm": pane["height_mm"] - 2 * opening.sash_mm,
                    }
                    for pane in panes
                ],
            )
        elif opening.door_type == "opening":  # a cased opening: no leaf
            item.update(leaf_count=0, swing=None, columns=[], transoms=[])
        else:
            item.update(
                leaf_count=opening.leaves,
                swing=opening.swing,
                columns=door_columns(spec),
                transoms=door_transoms(spec) if opening.transom_height_mm else [],
            )
        item["unverified_parameters"] = [
            key
            for key in item["parameters"]
            if spec["parameter_evidence"].get(key, {}).get("status")
            not in ("measured", "documented")
        ]
        items.append(item)
    return {
        "project_id": project.id,
        "revision": project.revision,
        "units": "mm",
        "vertical_datum": project.site.vertical_datum,
        "coordinate_convention": "Opening-local x left-to-right along host; rows bottom-to-top. Dimensions are modeled clear frame bays, not certified clear passage widths.",
        "openings": items,
        "note": "Applied sprosser sit on both glass faces. Product references and numerical precision do not establish survey accuracy, performance, operation hardware or supplier certification.",
    }


def phase_views(views, prefix="A"):
    """A phased project's other two sets, from the proposal's plans and facades
    (tetragon.phasing): the building as it stands (Existing, sheets E-), and the demolition
    plans and facades (New Construction, Show Previous + Demo: what stays halftone, what goes
    dashed; sheets D-). With another prefix than A, its letter leads (BE-, BD-)."""
    out = []
    for phase, letter, title, extra in (
        ("existing", "E", "existing", {"phase": "existing"}),
        ("demolition", "D", "demolition", {"phase_filter": "show_previous_demo"}),
    ):
        sheet_prefix = letter if prefix == "A" else prefix + letter
        for view in views:
            if view["kind"] not in ("plan", "elevation"):
                continue
            number = view["sheet_number"].split("-", 1)[1]
            out.append(
                {
                    **view,
                    **extra,
                    "id": f"{phase}_{view['id']}",
                    "title": f"{view['title']} - {title}",
                    "sheet_number": f"{sheet_prefix}-{number}",
                }
            )
    return out


def _party_line(wall, z, scale):
    """The red dash-dot along an interior party wall, labelled along its upper side from its
    left end (its lower one, when it stands upright), clear of the exterior wall there."""
    start, end = sorted((wall.start, wall.end), key=lambda p: (round(p[0], -2), p[1]))
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    cos, sin = math.cos(angle), math.sin(angle)
    off = wall.thickness_mm / 2 / scale + 1  # A millimetre clear of the wall's face on paper.
    return {
        "id": f"party_line_{wall.id}",
        "kind": "party_line",
        "boundary_type": "party_wall",
        "host_wall_id": wall.id,
        "points": [[*start, z], [*end, z]],
        # Its units where it came from BBR's areas (tetragon.bbr_units); else the sheet's own.
        "text": wall.evidence.note.split(" — ")[0]
        if wall.evidence.note.startswith("BBR: ")
        else "",
        # 5 mm along the line and `off` it on paper, whose y runs down.
        "offset_mm": [round(5 * cos - off * sin, 2), round(-5 * sin - off * cos, 2)],
        "rotation_deg": round(-math.degrees(angle), 2),
        "font_mm": 2.2,
        "evidence": wall.evidence.model_dump(mode="json"),
    }


def standard_views(
    project: Project, scale=100, paper="A1", prefix="A", presentation=None, parcel=None
) -> list[dict]:
    """The standard view set. `scale` is one denominator for every view, or
    {"plan": ..., "elevation": ..., "site": ...}: plans (and the site plan, unless "site" is
    given) at the first, elevations, sections and the model view at the second.

    parcel ({"points": closed [[x, y], ...], "label", "source_id"}) draws the address's
    registered plot boundary on the site plan. A phased project (tetragon.phasing) also gets
    the existing and demolition sets (phase_views)."""
    points = [p for e in project.elements if isinstance(e, Wall) for p in (e.start, e.end)]
    if not points:
        raise ValueError("Add walls before generating a view set")
    center = [sum((min(p[i] for p in points), max(p[i] for p in points))) / 2 for i in range(2)]
    plan_scale, elevation_scale = (
        (scale["plan"], scale["elevation"]) if isinstance(scale, dict) else (scale, scale)
    )
    site_scale = scale.get("site", plan_scale) if isinstance(scale, dict) else scale
    common = {
        "scale": elevation_scale,
        "paper": paper,
        "detail": "architectural",
        "show_sill_heights": True,
    }
    views = [
        {
            **common,
            "id": "site_plan",
            "scale": site_scale,
            "title": "Site plan - local coordinates",
            "kind": "site",
            "axis": "z",
            "sheet_number": f"{prefix}-001",
            "show_sill_heights": False,
        }
    ]
    if parcel is not None:
        views[0]["annotations"] = [
            {
                "id": "parcel_boundary",
                "kind": "party_line",
                "boundary_type": "parcel",
                "points": [[x, y, 0] for x, y in parcel["points"]],
                "text": parcel["label"],
                "evidence": {
                    "status": "documented",
                    "source_ids": [parcel["source_id"]],
                    "note": "Matriklen's registered boundary; only a surveyor fixes the legal "
                    "one on site",
                },
            }
        ]
    for i, s in enumerate(sorted(project.storeys, key=lambda s: s.elevation_mm)):
        cut_z = (
            s.elevation_mm
            + s.finished_floor_offset_mm
            + min(1200, (s.clear_height_mm or s.height_mm) / 2)
        )
        plan_view = {
            **common,
            "id": "plan_" + s.id,
            "scale": plan_scale,
            "title": s.name + " - plan",
            "kind": "plan",
            "axis": "z",
            "position_mm": cut_z,
            "sheet_number": f"{prefix}-{101 + i}",
        }
        party_walls = [
            e
            for e in project.elements
            if isinstance(e, Wall)
            and e.storey == s.id
            and e.role == "interior"
            and e.party_wall
            and not e.arc_mm
            and e.phase_demolished == "none"
            and e.design_option is None
        ]
        if party_walls:
            plan_view["annotations"] = [_party_line(w, cut_z, plan_scale) for w in party_walls]
        views.append(plan_view)
    for i, (axis, sign) in enumerate((("x", -1), ("x", 1), ("y", -1), ("y", 1))):
        views.append(
            {
                **common,
                "id": f"facade_{axis}_{'plus' if sign > 0 else 'minus'}",
                "title": f"Facade - local {axis.upper()}{'+' if sign > 0 else '-'}",
                "kind": "elevation",
                "axis": axis,
                "direction": sign,
                "sheet_number": f"{prefix}-{201 + i}",
            }
        )
    for i, axis in enumerate(("x", "y")):
        views.append(
            {
                **common,
                "id": f"section_{axis}",
                "title": f"Section {chr(65 + i)}-{chr(65 + i)}",
                "kind": "section",
                "axis": axis,
                "position_mm": center[i],
                "sheet_number": f"{prefix}-{301 + i}",
            }
        )
    from tetragon import phasing

    if phasing.phased(project.model_dump(mode="json")):
        # A party wall still to be built has no line on the building as it stands.
        planned = {e.id for e in project.elements if e.phase_created == "new"}
        extra = phase_views(views, prefix)
        for view in extra:
            if view.get("phase") == "existing" and "annotations" in view:
                view["annotations"] = [
                    a for a in view["annotations"] if a.get("host_wall_id") not in planned
                ]
        views += extra
    if presentation is not None:
        for view in views:
            view.update(
                id="presentation_" + view["id"],
                presentation=presentation,
                show_sill_heights=False,
            )
        views.insert(
            0,
            {
                **common,
                "id": "presentation_model",
                "title": "Building model",
                "kind": "axonometric",
                "axis": "z",
                "presentation": presentation,
                "sheet_number": f"{prefix}-000",
                "show_sill_heights": False,
            },
        )
    return views
