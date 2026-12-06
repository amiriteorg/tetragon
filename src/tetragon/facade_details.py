"""Architectural facade moulding, window hood, and entrance portal builders."""

import math

from tetragon.models import Evidence, Opening, Sweep, Wall
from tetragon.profiles import generate as generate_profile


def fit_band(project, band_id, host_wall_id, side):
    items = {e.id: e for e in project.elements}
    band, wall = items.get(band_id), items.get(host_wall_id)
    if not isinstance(band, Sweep) or band.kind != "cornice" or not isinstance(wall, Wall):
        raise ValueError("Select a cornice band and a host wall")
    if side not in ("left", "right"):
        raise ValueError("Side must be left or right looking from wall start to end")
    if band.storey != wall.storey or len(band.path) != 2:
        raise ValueError("Band must be straight and on the host storey")
    if abs(band.path[0][2] - band.path[1][2]) > 0.001:
        raise ValueError("Band must be horizontal")
    if min(p[0] for p in band.profile) < 0 or not any(p[0] == 0 for p in band.profile):
        raise ValueError("Profile must start at zero and project positively from the wall face")
    length = math.dist(wall.start, wall.end)
    ux, uy = (wall.end[0] - wall.start[0]) / length, (wall.end[1] - wall.start[1]) / length
    a, b = band.path
    if abs((b[0] - a[0]) * uy - (b[1] - a[1]) * ux) > 0.001:
        raise ValueError("Band must be parallel to the host wall")
    offsets = sorted((p[0] - wall.start[0]) * ux + (p[1] - wall.start[1]) * uy for p in band.path)
    if offsets[0] < -0.001 or offsets[1] > length + 0.001:
        raise ValueError("Band extends beyond the host centreline endpoints")
    sign = 1 if side == "left" else -1
    if side == "right":
        offsets.reverse()
    path = [
        [
            wall.start[0] + ux * t - uy * sign * wall.thickness_mm / 2,
            wall.start[1] + uy * t + ux * sign * wall.thickness_mm / 2,
            a[2],
        ]
        for t in offsets
    ]
    data = band.model_dump(mode="json")
    data["path"] = path
    data["parameter_evidence"]["path"] = Evidence(
        status="design",
        source_ids=wall.evidence.source_ids,
        note=f"Derived from {wall.id} {side} face and {wall.thickness_mm:g} mm wall thickness. Regenerate after host changes; profile and physical attachment remain provisional.",
    ).model_dump(mode="json")
    return Sweep.model_validate(data)


def subtract_intervals(start_mm, end_mm, breaks=(), min_run_mm=40.0):
    """Subtract sorted/unsorted `(a, b)` exclusion intervals from `[start_mm, end_mm]`."""
    if end_mm <= start_mm:
        return []
    merged = []
    for a, b in sorted((min(x, y), max(x, y)) for x, y in breaks):
        if b <= start_mm or a >= end_mm:
            continue
        a, b = max(start_mm, a), min(end_mm, b)
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    runs = []
    cur = start_mm
    for a, b in merged:
        if a - cur >= min_run_mm:
            runs.append((cur, a))
        cur = max(cur, b)
    if end_mm - cur >= min_run_mm:
        runs.append((cur, end_mm))
    return runs


def _wall_frame(wall, side):
    if side not in ("left", "right"):
        raise ValueError("Side must be 'left' or 'right' looking from wall start to end")
    length = math.dist(wall.start, wall.end)
    if length <= 0:
        raise ValueError(f"Wall {wall.id} has zero length")
    ux = (wall.end[0] - wall.start[0]) / length
    uy = (wall.end[1] - wall.start[1]) / length
    # Outward unit normal for chosen face: left = (-uy, ux), right = (uy, -ux).
    sign = 1.0 if side == "left" else -1.0
    nx, ny = -uy * sign, ux * sign
    return length, ux, uy, nx, ny


def _resolve_profile(profile=None, profile_name=None, profile_params=None):
    if profile is not None:
        return [list(p) for p in profile]
    if not profile_name:
        raise ValueError("Provide either 'profile' points or 'profile_name'")
    return generate_profile(profile_name, **(profile_params or {}))


def _proof(source_ids, note):
    return Evidence(status="design", source_ids=list(source_ids), note=note).model_dump(mode="json")


def facade_moulding_runs(
    project,
    prefix,
    storey,
    z_mm,
    *,
    profile=None,
    profile_name="classical-cornice",
    profile_params=None,
    host_wall_id=None,
    side="left",
    perimeter_xy=None,
    breaks_mm=(),
    trim_start_mm=0.0,
    trim_end_mm=0.0,
    face_offset_mm=0.0,
    material="Rendered classical cornice",
    display_color=None,
    evidence=None,
):
    """Build horizontal classical facade mouldings (`kind='cornice'`).

    Either pass `host_wall_id` + `side` (`'left'`/`'right'`) with optional `breaks_mm`
    intervals (e.g. downpipes, openings, balconies) along the wall, OR pass a continuous
    multi-vertex `perimeter_xy` polyline (`len >= 2`, oriented so outward is to the LEFT
    of travel) to generate a single FreeCAD-mitered corner sweep with zero corner clashes.
    """
    prof = _resolve_profile(profile, profile_name, profile_params)
    if not math.isfinite(z_mm):
        raise ValueError("z_mm must be finite")
    if perimeter_xy is not None and host_wall_id is not None:
        raise ValueError("Provide either host_wall_id or perimeter_xy, not both")

    if perimeter_xy is not None:
        if len(perimeter_xy) < 2:
            raise ValueError("perimeter_xy requires at least 2 [x, y] points")
        pts = [
            [round(float(x), 2), round(float(y), 2), round(float(z_mm), 2)] for x, y in perimeter_xy
        ]
        proof = evidence or _proof(
            [], f"Continuous mitered {profile_name or 'custom'} perimeter moulding."
        )
        rec = dict(
            id=prefix,
            kind="cornice",
            storey=storey,
            path=pts,
            profile=prof,
            material=material,
            evidence=proof,
        )
        if display_color:
            rec["display_color"] = display_color
        return [Sweep.model_validate(rec).model_dump(mode="json")]

    if not host_wall_id:
        raise ValueError("Provide host_wall_id or perimeter_xy")
    wall = next((e for e in project.elements if e.id == host_wall_id), None)
    if not isinstance(wall, Wall):
        raise ValueError(f"Unknown wall ID: {host_wall_id}")
    length, ux, uy, nx, ny = _wall_frame(wall, side)
    runs = subtract_intervals(trim_start_mm, length - trim_end_mm, breaks_mm)
    face_dist = wall.thickness_mm / 2.0 + float(face_offset_mm)
    proof = evidence or _proof(
        wall.evidence.source_ids,
        f"Derived {profile_name or 'custom'} moulding along {wall.id} {side} face.",
    )
    out = []
    for idx, (t0, t1) in enumerate(runs):
        # For side='left', outward is +left along t0 -> t1.
        # For side='right', reverse path (t1 -> t0) so outward (+left of sweep path) points along (nx, ny).
        a_t, b_t = (t0, t1) if side == "left" else (t1, t0)
        p0 = [
            round(wall.start[0] + ux * a_t + nx * face_dist, 2),
            round(wall.start[1] + uy * a_t + ny * face_dist, 2),
            round(float(z_mm), 2),
        ]
        p1 = [
            round(wall.start[0] + ux * b_t + nx * face_dist, 2),
            round(wall.start[1] + uy * b_t + ny * face_dist, 2),
            round(float(z_mm), 2),
        ]
        rec = dict(
            id=prefix if len(runs) == 1 else f"{prefix}_{idx}",
            kind="cornice",
            storey=storey,
            path=[p0, p1],
            profile=prof,
            material=material,
            evidence=proof,
        )
        if display_color:
            rec["display_color"] = display_color
        out.append(Sweep.model_validate(rec).model_dump(mode="json"))
    return out


def window_hoods(
    project,
    opening_ids,
    side,
    *,
    prefix="whood",
    height_mm=145.0,
    projection_mm=115.0,
    ear_mm=110.0,
    gap_mm=20.0,
    face_offset_mm=0.0,
    material="Rendered window hood cornice",
    display_color=None,
    evidence=None,
):
    """Add classical moulded window-head hoods above selected windows/doors on their host walls."""
    items = {e.id: e for e in project.elements}
    prof = generate_profile("window-hood", height_mm=height_mm, projection_mm=projection_mm)
    out = []
    for oid in opening_ids:
        op = items.get(oid)
        if not isinstance(op, Opening):
            raise ValueError(f"Unknown opening ID: {oid}")
        wall = items.get(op.host)
        if not isinstance(wall, Wall):
            raise ValueError(f"Host wall {op.host} not found for {oid}")
        length, ux, uy, nx, ny = _wall_frame(wall, side)
        t0 = max(2.0, op.offset_mm - ear_mm)
        t1 = min(length - 2.0, op.offset_mm + op.width_mm + ear_mm)
        if t1 - t0 < 40.0:
            continue
        z_hood = wall.base_mm + op.sill_mm + op.height_mm + gap_mm
        face_dist = wall.thickness_mm / 2.0 + float(face_offset_mm)
        a_t, b_t = (t0, t1) if side == "left" else (t1, t0)
        p0 = [
            round(wall.start[0] + ux * a_t + nx * face_dist, 2),
            round(wall.start[1] + uy * a_t + ny * face_dist, 2),
            round(z_hood, 2),
        ]
        p1 = [
            round(wall.start[0] + ux * b_t + nx * face_dist, 2),
            round(wall.start[1] + uy * b_t + ny * face_dist, 2),
            round(z_hood, 2),
        ]
        proof = evidence or _proof(
            op.evidence.source_ids or wall.evidence.source_ids,
            f"Derived classical window hood over {op.id} on {wall.id} {side} face.",
        )
        rec = dict(
            id=f"{prefix}_{op.id}",
            kind="cornice",
            storey=wall.storey,
            path=[p0, p1],
            profile=prof,
            material=material,
            evidence=proof,
        )
        if display_color:
            rec["display_color"] = display_color
        out.append(Sweep.model_validate(rec).model_dump(mode="json"))
    return out


def entrance_portals(
    project,
    door_ids,
    side,
    *,
    prefix="portal",
    step_height_mm=220.0,
    step_depth_mm=380.0,
    step_ear_mm=140.0,
    pilaster_width_mm=180.0,
    pilaster_depth_mm=55.0,
    pilaster_gap_mm=40.0,
    hood_height_mm=160.0,
    hood_projection_mm=155.0,
    hood_gap_mm=50.0,
    include_pilasters=True,
    step_material="Granite entrance threshold step",
    portal_material="Rendered entrance portal surround",
    step_color="#9a958d",
    portal_color=None,
    evidence=None,
):
    """Build zero-clash granite threshold steps, flanking pilasters, and a moulded crown hood
    around selected entrance doors. Returns `(elements, clear_zones_by_wall)` where each clear
    zone `(t0, t1)` marks the horizontal span occupied by the step/pilasters so plinths or
    ashlar rustication bands can break cleanly around the portal with zero clash."""
    items = {e.id: e for e in project.elements}
    hood_prof = generate_profile(
        "window-hood", height_mm=hood_height_mm, projection_mm=hood_projection_mm
    )
    out = []
    clear_zones: dict[str, list[tuple[float, float]]] = {}

    def _horiz_sweep(wall, ux, uy, nx, ny, face_dist, proof, rec_id, ta, tb, z0, prof, mat, col):
        a_t, b_t = (ta, tb) if side == "left" else (tb, ta)
        p0 = [
            round(wall.start[0] + ux * a_t + nx * face_dist, 2),
            round(wall.start[1] + uy * a_t + ny * face_dist, 2),
            round(z0, 2),
        ]
        p1 = [
            round(wall.start[0] + ux * b_t + nx * face_dist, 2),
            round(wall.start[1] + uy * b_t + ny * face_dist, 2),
            round(z0, 2),
        ]
        r = dict(
            id=rec_id,
            kind="cornice",
            storey=wall.storey,
            path=[p0, p1],
            profile=prof,
            material=mat,
            evidence=proof,
        )
        if col:
            r["display_color"] = col
        return Sweep.model_validate(r).model_dump(mode="json")

    for did in door_ids:
        door = items.get(did)
        if not isinstance(door, Opening):
            raise ValueError(f"Unknown door ID: {did}")
        wall = items.get(door.host)
        if not isinstance(wall, Wall):
            raise ValueError(f"Host wall {door.host} not found for {did}")
        length, ux, uy, nx, ny = _wall_frame(wall, side)
        face_dist = wall.thickness_mm / 2.0
        t_left = door.offset_mm
        t_right = door.offset_mm + door.width_mm
        z_sill = wall.base_mm + door.sill_mm
        z_head = z_sill + door.height_mm
        proof = evidence or _proof(
            door.evidence.source_ids or wall.evidence.source_ids,
            f"Derived classical entrance portal surround for {door.id}.",
        )

        # 1. Granite threshold step sitting cleanly from wall base to sill (or step_height_mm).
        s_t0 = max(2.0, t_left - step_ear_mm)
        s_t1 = min(length - 2.0, t_right + step_ear_mm)
        step_z0 = z_sill - step_height_mm
        step_prof = [
            [0.0, 0.0],
            [step_depth_mm, 0.0],
            [step_depth_mm, step_height_mm],
            [0.0, step_height_mm],
        ]
        out.append(
            _horiz_sweep(
                wall,
                ux,
                uy,
                nx,
                ny,
                face_dist,
                proof,
                f"{prefix}_step_{door.id}",
                s_t0,
                s_t1,
                step_z0,
                step_prof,
                step_material,
                step_color,
            )
        )
        zone_lo, zone_hi = s_t0, s_t1

        # 2. Optional flanking pilasters sitting cleanly above the step and stopping cleanly below the hood.
        pil_z0 = z_sill + 2.0
        hood_z0 = z_head + hood_gap_mm
        pil_h = max(200.0, hood_z0 - pil_z0 - 2.0)
        if include_pilasters and pil_h >= 200.0:
            pil_prof = [
                [0.0, 0.0],
                [pilaster_depth_mm, 0.0],
                [pilaster_depth_mm, pil_h],
                [0.0, pil_h],
            ]
            pl0 = max(2.0, t_left - pilaster_gap_mm - pilaster_width_mm)
            pl1 = max(pl0 + 40.0, t_left - pilaster_gap_mm)
            pr0 = min(length - 42.0, t_right + pilaster_gap_mm)
            pr1 = min(length - 2.0, t_right + pilaster_gap_mm + pilaster_width_mm)
            out.append(
                _horiz_sweep(
                    wall,
                    ux,
                    uy,
                    nx,
                    ny,
                    face_dist,
                    proof,
                    f"{prefix}_pilL_{door.id}",
                    pl0,
                    pl1,
                    pil_z0,
                    pil_prof,
                    portal_material,
                    portal_color,
                )
            )
            out.append(
                _horiz_sweep(
                    wall,
                    ux,
                    uy,
                    nx,
                    ny,
                    face_dist,
                    proof,
                    f"{prefix}_pilR_{door.id}",
                    pr0,
                    pr1,
                    pil_z0,
                    pil_prof,
                    portal_material,
                    portal_color,
                )
            )
            zone_lo, zone_hi = min(zone_lo, pl0), max(zone_hi, pr1)

        # 3. Moulded portal crown hood spanning both pilasters cleanly above the arch/lintel.
        h_t0 = max(2.0, zone_lo - 40.0)
        h_t1 = min(length - 2.0, zone_hi + 40.0)
        out.append(
            _horiz_sweep(
                wall,
                ux,
                uy,
                nx,
                ny,
                face_dist,
                proof,
                f"{prefix}_hood_{door.id}",
                h_t0,
                h_t1,
                hood_z0,
                hood_prof,
                portal_material,
                portal_color,
            )
        )
        clear_zones.setdefault(wall.id, []).append((h_t0 - 5.0, h_t1 + 5.0))

    return out, clear_zones
