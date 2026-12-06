"""Explicit gutter outlets and hollow downpipes to a supplied local terrain elevation."""

import hashlib
import math

from tetragon.models import Sweep


def downpipe_details(
    project,
    gutter_id,
    offsets_mm,
    terrain_mm,
    setback_mm=0,
    bend_drop_mm=300,
    diameter_mm=90,
    wall_mm=2,
):
    gutter = next((e for e in project.elements if e.id == gutter_id), None)
    if not isinstance(gutter, Sweep) or gutter.kind != "gutter":
        raise ValueError("Select a gutter")
    if len(gutter.path) != 2 or abs(gutter.path[0][2] - gutter.path[1][2]) > 1e-6:
        raise ValueError("Downpipe fitting requires a straight, horizontal gutter")
    values = [terrain_mm, setback_mm, bend_drop_mm, diameter_mm, wall_mm, *offsets_mm]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Rainwater dimensions must be finite")
    if not 50 <= diameter_mm <= 300 or not 0.5 <= wall_mm <= 5 or wall_mm >= diameter_mm / 4:
        raise ValueError("Use a 50–300 mm pipe with 0.5–5 mm wall thickness")
    if not 100 <= bend_drop_mm <= 2000 or abs(setback_mm) > 2000:
        raise ValueError("Bend drop must be 100–2000 mm; setback must be within 2000 mm")
    if not offsets_mm or len(offsets_mm) > 20 or len(set(offsets_mm)) != len(offsets_mm):
        raise ValueError("Select 1–20 distinct outlet offsets")
    a, b = gutter.path
    length = math.dist(a, b)
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    storey = next(s for s in project.storeys if s.id == gutter.storey)
    ground = terrain_mm - storey.elevation_mm
    top = a[2] + min(p[1] for p in gutter.profile) + diameter_mm / 3
    bottom_bend = top - bend_drop_mm - abs(setback_mm)
    if ground >= bottom_bend - diameter_mm:
        raise ValueError("Terrain is too high for the pipe and offset bends")

    def outline(radius):
        return [
            [radius * math.cos(i * math.pi / 16), radius * math.sin(i * math.pi / 16)]
            for i in range(32)
        ]

    token = (
        gutter_id
        if len(gutter_id) <= 44
        else gutter_id[:32] + "_" + hashlib.sha256(gutter_id.encode()).hexdigest()[:8]
    )
    proof = dict(
        status="design",
        source_ids=gutter.evidence.source_ids,
        note="Explicit rainwater route and local terrain elevation; regenerate after gutter/terrain changes. Pipe sizing, fall and below-ground drainage require design verification.",
    )
    pipes = []
    for i, offset in enumerate(offsets_mm):
        if not diameter_mm < offset < length - diameter_mm:
            raise ValueError("Outlet must clear the gutter ends by one pipe diameter")
        x, y = a[0] + dx * offset, a[1] + dy * offset
        xx, yy = x - dy * setback_mm, y + dx * setback_mm
        path = [[x, y, top]]
        if abs(setback_mm) >= 1:
            path += [[x, y, top - bend_drop_mm], [xx, yy, bottom_bend]]
        path.append([xx, yy, ground])
        pipes.append(
            dict(
                id="drain_" + token + "_" + str(i),
                kind="sweep",
                storey=gutter.storey,
                path=path,
                profile=outline(diameter_mm / 2),
                profile_voids=[outline(diameter_mm / 2 - wall_mm)],
                material="Zinc",
                evidence=proof,
            )
        )
    data = gutter.model_dump(mode="json")
    # Preserve prior outlets; callers explicitly remove superseded holes in the gutter record.
    current = {o["offset_mm"]: o for o in data["gutter_outlets"]}
    current.update(
        {
            offset: dict(offset_mm=offset, diameter_mm=diameter_mm - 2 * wall_mm)
            for offset in offsets_mm
        }
    )
    data["gutter_outlets"] = list(current.values())
    return [
        Sweep.model_validate(data).model_dump(mode="json"),
        *(Sweep.model_validate(p).model_dump(mode="json") for p in pipes),
    ]


def rainwater_fittings(
    gutter_rec,
    pipe_recs=(),
    bracket_spacing_mm=950,
    clip_spacing_mm=2100,
    wall_standoff_mm=45,
    display_color=None,
):
    """Architectural rainwater hardware for a straight horizontal gutter and its downpipes:
    cradle gutter hanger straps (`rendejern`), downpipe outlet funnel collars (`tudstykker`),
    wall-mounted pipe collar clips (`rørbøjler`), and a heavy cast-iron/zinc base boot at grade."""
    a, b = gutter_rec["path"][0], gutter_rec["path"][-1]
    length = math.dist(a, b)
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    ys = [p[1] for p in gutter_rec["profile"]]
    y_bot = min(ys)
    r_g = abs(y_bot)
    storey = gutter_rec["storey"]
    gid = gutter_rec["id"]
    token = gid if len(gid) <= 36 else gid[:26] + "_" + hashlib.sha256(gid.encode()).hexdigest()[:8]
    proof = dict(
        status="design",
        source_ids=gutter_rec["evidence"]["source_ids"],
        note="Illustrative architectural rainwater brackets, pipe collars and base boot.",
    )
    out = []

    def circle_prof(r, segs=32):
        return [
            [
                round(r * math.cos(2 * math.pi * i / segs), 2),
                round(r * math.sin(2 * math.pi * i / segs), 2),
            ]
            for i in range(segs)
        ]

    # Collect downpipe outlet offsets along the gutter so brackets never collide with funnels.
    outlet_zones = []
    for o in gutter_rec.get("gutter_outlets") or ():
        t_o = float(o["offset_mm"])
        rad_o = float(o.get("diameter_mm", 90)) / 2.0 + 95.0
        outlet_zones.append((t_o - rad_o, t_o + rad_o))
    for pipe in pipe_recs:
        top_pt = pipe["path"][0]
        t_o = (top_pt[0] - a[0]) * dx + (top_pt[1] - a[1]) * dy
        pxs = [p[0] for p in pipe["profile"]]
        r_p = max(abs(min(pxs)), abs(max(pxs)))
        rad_o = r_p + 95.0
        outlet_zones.append((t_o - rad_o, t_o + rad_o))

    # 1. Galvanised cradle gutter hanger brackets (`rendejern`) spaced along the gutter underside.
    n_br = max(2, int(round(length / bracket_spacing_mm)) + 1)
    strap_w = 22.0
    strap_t = 6.0
    # Half-circle cradle strap hugging the gutter belly with 1.5 mm radial clearance (zero clash).
    r_o = r_g + strap_t + 1.5
    r_i = (r_g + 1.5) / math.cos(math.pi / 24)
    cradle = [
        [
            round(r_o * math.cos(math.pi + i * math.pi / 12), 2),
            round(r_o * math.sin(math.pi + i * math.pi / 12), 2),
        ]
        for i in range(13)
    ] + [
        [
            round(r_i * math.cos(2 * math.pi - i * math.pi / 12), 2),
            round(r_i * math.sin(2 * math.pi - i * math.pi / 12), 2),
        ]
        for i in range(13)
    ]
    for bi in range(n_br):
        t = 180.0 + (length - 360.0) * (bi / max(1, n_br - 1)) if length > 420 else length * 0.5
        if any(z0 <= t <= z1 for z0, z1 in outlet_zones):
            continue
        p0 = [
            round(a[0] + dx * (t - strap_w / 2), 2),
            round(a[1] + dy * (t - strap_w / 2), 2),
            round(a[2], 2),
        ]
        p1 = [
            round(a[0] + dx * (t + strap_w / 2), 2),
            round(a[1] + dy * (t + strap_w / 2), 2),
            round(a[2], 2),
        ]
        rec = dict(
            id=f"gbr_{token}_{bi}",
            kind="sweep",
            storey=storey,
            path=[p0, p1],
            profile=cradle,
            material="Galvanised zinc gutter bracket (rendejern)",
            evidence=proof,
        )
        if display_color:
            rec["display_color"] = display_color
        out.append(Sweep.model_validate(rec).model_dump(mode="json"))

    # 2. Downpipe funnel collar (`tudstykke`), wall-mounted collar clips (`rørbøjler`), and base boot.
    for pi, pipe in enumerate(pipe_recs):
        pts = pipe["path"]
        pxs = [p[0] for p in pipe["profile"]]
        r_p = max(abs(min(pxs)), abs(max(pxs)))
        # Match 32-gon pipe segmentation and circumscribe the bore so polygon chords never dip into the pipe.
        r_void = (r_p + 1.5) / math.cos(math.pi / 32)
        pipe_void = [circle_prof(r_void, 32)]
        top_pt = pts[0]
        # Hollow outlet collar ring directly beneath the gutter belly (zero clash with pipe or gutter).
        f_rec = dict(
            id=f"dfun_{token}_{pi}",
            kind="sweep",
            storey=storey,
            path=[
                [top_pt[0], top_pt[1], round(a[2] + y_bot - 2.0, 2)],
                [top_pt[0], top_pt[1], round(a[2] + y_bot - 65.0, 2)],
            ],
            profile=circle_prof(r_p + 16.0, 32),
            profile_voids=pipe_void,
            material="Zinc gutter outlet collar (tudstykke)",
            evidence=proof,
        )
        if display_color:
            f_rec["display_color"] = display_color
        out.append(Sweep.model_validate(f_rec).model_dump(mode="json"))

        # Vertical wall-mounted pipe run (last segment of pipe path).
        v_top, v_bot = pts[-2], pts[-1]
        v_len = v_top[2] - v_bot[2]
        if v_len < 600:
            continue
        collar_prof = circle_prof(r_p + 10.0, 32)
        n_clips = max(2, int(v_len // clip_spacing_mm))
        for ci in range(n_clips):
            cz = (
                v_bot[2] + 1350.0 + (v_len - 1750.0) * (ci / max(1, n_clips - 1))
                if v_len > 1950
                else (v_top[2] + v_bot[2]) / 2
            )
            c_rec = dict(
                id=f"dclp_{token}_{pi}_{ci}",
                kind="sweep",
                storey=storey,
                path=[
                    [v_bot[0], v_bot[1], round(cz, 2)],
                    [v_bot[0], v_bot[1], round(cz + 30.0, 2)],
                ],
                profile=collar_prof,
                profile_voids=pipe_void,
                material="Zinc downpipe collar clip (rørbøjle)",
                evidence=proof,
            )
            if display_color:
                c_rec["display_color"] = display_color
            out.append(Sweep.model_validate(c_rec).model_dump(mode="json"))

        # Cast-iron / heavy zinc lower standpipe sleeve (`støbejernsfod`) at terrain (lowest 1.20 m).
        boot_rec = dict(
            id=f"dboot_{token}_{pi}",
            kind="sweep",
            storey=storey,
            path=[
                [v_bot[0], v_bot[1], round(v_bot[2], 2)],
                [v_bot[0], v_bot[1], round(min(v_top[2] - 200, v_bot[2] + 1200.0), 2)],
            ],
            profile=circle_prof(r_p + 11.0, 32),
            profile_voids=pipe_void,
            material="Cast-iron downpipe base boot (støbejernsfod)",
            display_color="#3e4244",
            evidence=proof,
        )
        out.append(Sweep.model_validate(boot_rec).model_dump(mode="json"))
    return out
