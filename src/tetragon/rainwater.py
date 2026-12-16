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
    if bracket_spacing_mm <= 0 or clip_spacing_mm <= 0:
        raise ValueError("Bracket and clip spacing must be positive")
    n_br = 1 if length <= 420 else max(2, int(round(length / bracket_spacing_mm)) + 1)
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
        boot_top = min(v_top[2] - 200.0, v_bot[2] + 1200.0)
        n_clips = 1 if v_len <= 1950 else max(2, int(v_len // clip_spacing_mm))
        for ci in range(n_clips):
            if v_len > 1950:
                cz = v_bot[2] + 1350.0 + (v_len - 1750.0) * (ci / max(1, n_clips - 1))
            else:
                cz = max(boot_top + 60.0, (v_top[2] + v_bot[2]) / 2)
                if cz + 30.0 > v_top[2] - 40.0:
                    continue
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


# ---------------------------------------------------------------- a roof's rainwater

DRAIN_MM = 12000.0  # the most gutter one outlet drains, by default: one outlet per 12 m of run
BEND_MM = 100.0  # a downpipe's drop under the gutter before its swan neck's first bend
PIPE_GAP_MM = 30.0  # between a downpipe and the facade it runs down: its clips' standoff
CORNER_MM = 150.0  # a downpipe's centre stays this far in from its facade wall's ends
# A band between one storey's walls and the next's that a pipe runs down past: the edge of
# the floor between them (models made from an address stop each storey's walls under it).
FLOOR_BAND_MM = 500
STEP_MM = 50.0  # how far a default downpipe moves along its run at a time to find a clear line
# The clearance a downpipe keeps from each kind of element (mm, beyond its radius). An opening
# is a band in front of its wall, OPENING_DEPTH_MM out from the face: frames, sills, hoods.
CLEARANCE_MM = {"window": 100.0, "door": 100.0, "balcony": 100.0, "wall": 5.0}
OTHER_CLEARANCE_MM = 20.0
OPENING_DEPTH_MM = 300.0


def _token(text, size=40):
    return text if len(text) <= size else text[: size - 9] + "_" + _digest(text)


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def _plan_distance(point, ring):
    """How far a plan point lies from a polygon: 0 inside it."""
    from tetragon.geometry2d import inside

    if inside(point, ring):
        return 0.0
    best = math.inf
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        dx, dy = b[0] - a[0], b[1] - a[1]
        size = dx * dx + dy * dy
        t = 0.0 if not size else ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / size
        t = max(0.0, min(1.0, t))
        best = min(best, math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy))
    return best


def _band(a, b, left, right):
    """The plan rectangle along a→b from `right` to `left` mm left of it."""
    size = math.dist(a, b)
    nx, ny = -(b[1] - a[1]) / size, (b[0] - a[0]) / size
    return [
        (a[0] + nx * right, a[1] + ny * right),
        (b[0] + nx * right, b[1] + ny * right),
        (b[0] + nx * left, b[1] + ny * left),
        (a[0] + nx * left, a[1] + ny * left),
    ]


def rainwater_obstacles(data, skip=()):
    """What a downpipe must keep clear of, from a project's JSON: (id, kind, plan polygon,
    bottom, top, clearance), heights absolute. Walls, slabs, roofs and sweeps are their
    extents; a door or window is a band in front of its wall from its sill to its head; a
    balcony its deck with railing, fixings and screens. Elements in `skip` are left out."""
    from tetragon.geometry2d import offset_ring
    from tetragon.placing import footprint, roof_eaves

    levels = {s["id"]: s["elevation_mm"] for s in data["storeys"]}
    by_id = {e["id"]: e for e in data["elements"]}
    out = []
    for e in data["elements"]:
        if e["id"] in skip:
            continue
        kind, level = e["kind"], levels.get(e["storey"], 0.0)
        clear = CLEARANCE_MM.get(kind, OTHER_CLEARANCE_MM)
        if kind == "wall":
            half = e["thickness_mm"] / 2
            ring = _band(e["start"], e["end"], half, -half)
            z = level + e.get("base_mm", 0)
            out.append((e["id"], kind, ring, z, z + e["height_mm"], clear))
        elif kind in ("window", "door"):
            host = by_id.get(e["host"])
            if host is None or host["kind"] != "wall":
                continue
            size = math.dist(host["start"], host["end"])
            ux = (host["end"][0] - host["start"][0]) / size
            uy = (host["end"][1] - host["start"][1]) / size
            a0, a1 = e["offset_mm"], e["offset_mm"] + e["width_mm"]
            a = (host["start"][0] + ux * a0, host["start"][1] + uy * a0)
            b = (host["start"][0] + ux * a1, host["start"][1] + uy * a1)
            half = host["thickness_mm"] / 2  # the exterior is right of start→end
            ring = _band(a, b, half, -half - OPENING_DEPTH_MM)
            z = levels.get(host["storey"], level) + host.get("base_mm", 0) + e["sill_mm"]
            arch = (e.get("head_arch") or {}).get("height_mm", 0) + (e.get("head_arch") or {}).get(
                "rise_mm", 0
            )
            out.append((e["id"], kind, ring, z, z + e["height_mm"] + arch, clear))
        elif kind == "balcony":
            w, p = e.get("width_mm", 3000), e.get("projection_mm", 1500)
            mounting = e.get("mounting", "none")
            reach = 0.0 if mounting in ("none", "cantilever") else 150.0
            rise = 0.0
            if mounting.endswith("tension_rod"):
                rise = (e.get("tension_rod_rise_mm") or 2400) + 70
            top = max(e.get("railing_height_mm", 1100), rise)
            if e.get("screen_side", "none") != "none":
                top = max(top, e.get("screen_height_mm", 1800))
            low = e.get("frame_height_mm", 160) + (600 if mounting == "bracket" else 0)
            xs = (
                -reach - abs(e.get("left_splay_mm", 0)),
                w + reach + abs(e.get("right_splay_mm", 0)),
            )
            r = math.radians(e.get("rotation_deg", 0))
            c, s = math.cos(r), math.sin(r)
            ox, oy = e.get("origin", (0, 0))
            local = ((xs[0], 0), (xs[1], 0), (xs[1], p + 10), (xs[0], p + 10))
            if e.get("outline"):  # its outline 10 mm out all round
                from tetragon.render_mesh import balcony_outline, offset_corners

                local = offset_corners(balcony_outline(e)[0], -10)
            ring = [(ox + c * x - s * y, oy + s * x + c * y) for x, y in local]
            z = level + e.get("base_mm", 0)
            out.append((e["id"], kind, ring, z - low, z + top, clear))
        elif kind == "slab":
            z = level + e.get("base_mm", 0)
            ring = [tuple(p) for p in e["outline"]]
            out.append((e["id"], kind, ring, z, z + e["thickness_mm"], clear))
        elif kind == "roof":
            eaves = roof_eaves(e)
            if e.get("roof_type") == "outline":
                ring = list(
                    footprint(dict(e, outline=offset_ring(e["outline"], e.get("overhang_mm", 400))))
                )
            else:
                o = e.get("overhang_mm", 400)
                ring = list(footprint(dict(e, outline=[(-o, -o), (e["length_mm"] + o, -o),
                    (e["length_mm"] + o, e["width_mm"] + o), (-o, e["width_mm"] + o)])))  # fmt: skip
            bottom = min((eave["bottom"] for eave in eaves), default=e["eaves_mm"])
            bottom = min(bottom, e["eaves_mm"] - e.get("thickness_mm", 200))
            rise = max(e["length_mm"], e["width_mm"]) * math.tan(
                math.radians(e.get("pitch_deg", 35))
            )
            rise = max(rise, max((k[1] for k in e.get("profile") or ()), default=0))
            out.append((e["id"], kind, ring, level + bottom, level + e["eaves_mm"] + rise, clear))
        elif kind in ("sweep", "cornice", "gutter"):
            xs = [q[0] for q in e["profile"]]
            ys = [q[1] for q in e["profile"]]
            reach = max(max(map(abs, xs)), max(map(abs, ys)))
            for a, b in zip(e["path"], e["path"][1:], strict=False):
                if abs(a[2] - b[2]) < 1 and math.dist(a[:2], b[:2]) >= 1:
                    ring = _band(a[:2], b[:2], max(xs), min(xs))
                    low, high = level + a[2] + min(ys), level + a[2] + max(ys)
                else:
                    x0, x1 = min(a[0], b[0]) - reach, max(a[0], b[0]) + reach
                    y0, y1 = min(a[1], b[1]) - reach, max(a[1], b[1]) + reach
                    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
                    low = level + min(a[2], b[2]) - reach
                    high = level + max(a[2], b[2]) + reach
                out.append((e["id"], kind, ring, low, high, clear))
    return out


def _in_the_way(obstacles, path, radius):
    """The obstacles a pipe of `radius` along `path` (absolute plan points and heights) comes
    within their clearance of: the ids, in order."""
    plan = [p[:2] for p in path]
    x0, x1 = min(p[0] for p in plan), max(p[0] for p in plan)
    y0, y1 = min(p[1] for p in plan), max(p[1] for p in plan)
    near = []
    for obstacle in obstacles:
        _, _, ring, _, _, clear = obstacle
        reach = radius + clear
        if (
            max(q[0] for q in ring) < x0 - reach
            or min(q[0] for q in ring) > x1 + reach
            or max(q[1] for q in ring) < y0 - reach
            or min(q[1] for q in ring) > y1 + reach
        ):
            continue
        near.append(obstacle)
    hits = []
    for a, b in zip(path, path[1:], strict=False):
        if math.dist(a[:2], b[:2]) < 1e-6:  # straight down: one plan test, its heights
            low, high = min(a[2], b[2]), max(a[2], b[2])
            for id, _, ring, bottom, top, clear in near:
                if (
                    id not in hits
                    and low < top + clear
                    and high > bottom - clear
                    and _plan_distance(a[:2], ring) < radius + clear
                ):
                    hits.append(id)
            continue
        count = max(2, math.ceil(math.dist(a, b) / 10))
        for k in range(count + 1):
            t = k / count
            p = [a[i] + (b[i] - a[i]) * t for i in range(3)]
            for id, _, ring, bottom, top, clear in near:
                if (
                    id not in hits
                    and bottom - clear - radius < p[2] < top + clear + radius
                    and _plan_distance(p[:2], ring) < radius + clear
                ):
                    hits.append(id)
    return hits


def _corner_reach(data, wall, end):
    """How far a wall's exterior face runs past its centre line's `end`: half the thickness
    of another wall across it whose centre line ends there too, at a corner."""
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    out = 0.0
    for other in data["elements"]:
        if other["kind"] != "wall" or other is wall or other["storey"] != wall["storey"]:
            continue
        (x3, y3), (x4, y4) = other["start"], other["end"]
        if min(math.dist(end, other["start"]), math.dist(end, other["end"])) > 1:
            continue
        across = abs((x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3))
        if across > 0.02 * math.hypot(x2 - x1, y2 - y1) * math.hypot(x4 - x3, y4 - y3):
            out = max(out, other["thickness_mm"] / 2)
    return out


def _facade(data, levels, a, b, reach):
    """The facade under a run's segment a→b (the roof left of it): the walls whose exterior
    faces run along it, inside it within `reach` and facing out. Its plane is that of the
    highest such walls, the nearest of them to the gutter; walls within 50 mm of it are the
    facade. Returns (the plane's distance in from a→b, [(start, end, bottom, top) along a→b
    from a, heights absolute]) or None."""
    size = math.dist(a[:2], b[:2])
    u = ((b[0] - a[0]) / size, (b[1] - a[1]) / size)
    left = (-u[1], u[0])
    found = []
    for w in data["elements"]:
        if w["kind"] != "wall":
            continue
        (x1, y1), (x2, y2) = w["start"], w["end"]
        length = math.hypot(x2 - x1, y2 - y1)
        out = ((y2 - y1) / length, -(x2 - x1) / length)  # its exterior, right of start→end
        if out[0] * left[0] + out[1] * left[1] > -0.9998:  # faces the gutter within 1°
            continue
        half = w["thickness_mm"] / 2
        face = (x1 + out[0] * half - a[0], y1 + out[1] * half - a[1])
        distance = face[0] * left[0] + face[1] * left[1]
        if not 0 < distance <= reach:
            continue
        # Its face runs on past an end where another wall meets it there, to the corner.
        along = {k: (w[k][0] - a[0]) * u[0] + (w[k][1] - a[1]) * u[1] for k in ("start", "end")}
        low, high = sorted(("start", "end"), key=along.get)
        ends = (
            along[low] - _corner_reach(data, w, w[low]),
            along[high] + _corner_reach(data, w, w[high]),
        )
        if ends[1] < 0 or ends[0] > size:
            continue
        bottom = levels.get(w["storey"], 0.0) + w.get("base_mm", 0)
        found.append((distance, ends[0], ends[1], bottom, bottom + w["height_mm"]))
    if not found:
        return None
    top = max(f[4] for f in found)
    plane = min(f[0] for f in found if f[4] >= top - 100)
    return plane, [f[1:] for f in found if abs(f[0] - plane) <= 50]


def _route(run, i, d, facade, obstacles, storey_level, terrain, radius, profile):
    """A downpipe from the outlet `d` mm along segment i of a run: down from the outlet, a
    swan neck at 45° to the facade, down the facade to the ground. Returns (path relative to
    the run's storey, None) or (None, why not)."""
    from tetragon import gutter_runs

    plane, walls = facade
    path = run["path"]
    a, b = path[i], path[i + 1]
    size = math.dist(a[:2], b[:2])
    u = ((b[0] - a[0]) / size, (b[1] - a[1]) / size)
    left = (-u[1], u[0])
    # The wall right under the gutter: the pipe keeps clear of its ends.
    top = max(w[3] for w in walls)
    spans = sorted((w[0], w[1]) for w in walls if w[3] >= top - 100)
    merged = []
    for lo, hi in spans:
        if merged and lo <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    if not any(lo + CORNER_MM <= d <= hi - CORNER_MM for lo, hi in merged):
        return None, "off the facade's walls"
    x = gutter_runs.centre(profile)
    outside, inside = gutter_runs.floor(profile)
    z = path[0][2]
    o = (a[0] + u[0] * d + left[0] * x, a[1] + u[1] * d + left[1] * x)
    h = plane - x - radius - PIPE_GAP_MM  # from the outlet in to the pipe's line
    q = (o[0] + left[0] * h, o[1] + left[1] * h)
    bend = z + outside - BEND_MM
    landing = bend - abs(h)
    # Along walls from the ground to where the swan neck meets the facade.
    covering = sorted((w[2], w[3]) for w in walls if w[0] <= d <= w[1])
    ground = terrain - storey_level if terrain is not None else None
    if not covering:
        return None, "off the facade's walls"
    if ground is None:
        ground = covering[0][0] - storey_level
    reached = max(ground + storey_level, covering[0][0])
    for low, high in covering:
        if low > reached + FLOOR_BAND_MM:  # a floor's edge between storeys' walls is facade too
            break
        reached = max(reached, high)
    if reached < landing + storey_level:
        return None, "where the facade's walls leave a gap"
    if landing - ground < 1:
        return None, "with the ground above its swan neck"
    # A swan neck shorter than the pipe is wide folds into itself: under a gutter hung close to
    # its facade the pipe drops straight, while it stays clear of the facade.
    swan = abs(h) >= 2 * radius
    if not swan and h + PIPE_GAP_MM < 1:
        return None, "too close to the facade for a swan neck"
    route = [[*o, z + inside], [*o, bend], [*q, landing], [*q, ground]]
    if not swan:
        route = [[*o, z + inside], [*o, ground]]
    route = [[round(p[0], 1) + 0.0, round(p[1], 1) + 0.0, round(p[2], 1) + 0.0] for p in route]
    hits = _in_the_way(obstacles, [[p[0], p[1], p[2] + storey_level] for p in route], radius)
    if hits:
        return None, "across " + ", ".join(sorted(hits))
    return route, None


def _pipe_ring(route, radius, storey_level, id):
    """A placed downpipe as an obstacle for the next: its swan neck and its run down."""
    out = []
    for a, b in zip(route, route[1:], strict=False):
        x0, x1 = min(a[0], b[0]) - radius, max(a[0], b[0]) + radius
        y0, y1 = min(a[1], b[1]) - radius, max(a[1], b[1]) + radius
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        low, high = min(a[2], b[2]) + storey_level, max(a[2], b[2]) + storey_level
        out.append((id, "sweep", ring, low, high, OTHER_CLEARANCE_MM))
    return out


def _circle(radius):
    return [
        [radius * math.cos(i * math.pi / 16), radius * math.sin(i * math.pi / 16)]
        for i in range(32)
    ]


class _Run:
    """One gutter run being drained: where along it an outlet fits, the facade under each of
    its segments, and the downpipe from an outlet (route)."""

    def __init__(self, data, levels, roof, run, id, profile, bore, reach):
        from tetragon import gutter_runs

        self.path, self.profile, self.id = run["path"], profile, id
        self.eaves = run["gutter_eaves"]
        self.label = f"{id} (eaves {', '.join(self.eaves)})"
        self.total = gutter_runs.length(self.path)
        self.closed = gutter_runs.closed(self.path)
        self.places = gutter_runs.outlet_places(self.path, profile, bore / 2)
        self.data, self.levels, self.reach = data, levels, reach
        self.level = levels[roof["storey"]]
        self.facades = {}

    def facade(self, i):
        if i not in self.facades:
            self.facades[i] = _facade(
                self.data, self.levels, self.path[i], self.path[i + 1], self.reach
            )
        return self.facades[i]

    def route(self, offset, obstacles, terrain, radius):
        """(path, None) for a downpipe from an outlet `offset` mm along the run, or (None,
        why not)."""
        from tetragon import gutter_runs

        if self.closed:
            offset %= self.total
        i, d, _ = gutter_runs.along(self.path, offset)
        low, high = self.places[i]
        if not low <= offset <= high:
            return None, "through a corner or a stop-end of the gutter"
        front = self.facade(i)
        if front is None:
            return None, "with no facade wall under its eave"
        return _route(
            {"path": self.path}, i, d, front, obstacles, self.level, terrain, radius, self.profile
        )

    def first_clear(self, offsets, obstacles, terrain, radius):
        """The first of these offsets a downpipe drops clear from: (offset, path, reasons the
        others were refused)."""
        reasons = []
        for offset in offsets:
            if not self.closed and not 0 <= offset <= self.total:
                break
            route, why = self.route(offset, obstacles, terrain, radius)
            if route is not None:
                return offset % self.total if self.closed else offset, route, reasons
            reasons.append((offset, why))
        return None, None, reasons


def _explicit(run, offset, obstacles, terrain, radius):
    """An outlet given at `offset`: its downpipe, or a ValueError naming the run, what is in
    the way and the nearest clear places either side."""
    route, why = run.route(offset, obstacles, terrain, radius)
    if route is not None:
        return route
    clear = set()
    for direction in (-1, 1):
        steps = (offset + direction * STEP_MM * n for n in range(1, int(run.total / STEP_MM)))
        found, _, _ = run.first_clear(steps, obstacles, terrain, radius)
        if found is not None:
            clear.add(round(found))
    hint = f"; the nearest clear places along it are {' and '.join(map(str, sorted(clear)))} mm"
    raise ValueError(
        f"Gutter run {run.label}: a downpipe from the outlet at {offset:g} mm would run {why}"
        + (hint if clear else "")
    )


def _apart(run, a, b):
    """How far apart two places along a run are: round it, the shorter way."""
    gap = abs(a - b)
    return min(gap, run.total - gap) if run.closed else gap


def _defaults(run, count, obstacles, terrain, radius, bore):
    """The run's default outlets (_anchors), each moved to the first clear line near its
    place: [(offset, path, how far it moved)]; a ValueError naming the run where none is."""
    placed = []
    for wanted in _anchors(run.path, count):
        offset, route, reasons = run.first_clear(wanted, obstacles, terrain, radius)
        blocked = [o for o, why in reasons if why.startswith("across ")]
        if route is None:
            # What is in the way, else why it can't drop there.
            blocking = sorted({why for _, why in reasons if why.startswith("across ")})
            detail = "; ".join(blocking or sorted({why for _, why in reasons})) or "no room"
            raise ValueError(
                f"Gutter run {run.label}: no clear line for a downpipe near {wanted.where} "
                f"({detail}). Give its outlets, e.g. outlets={{'{run.eaves[0]}': [offset_mm, ...]}}"
            )

        if any(_apart(run, offset, other) < bore + 2 * CORNER_MM for other, _, _ in placed):
            continue  # two places that found the same line
        # How far what is in the way moved it, from the first place it would have dropped.
        moved = _apart(run, offset, blocked[0]) if blocked else 0.0
        placed.append((offset, route, moved))
        obstacles = obstacles + _pipe_ring(route, radius, run.level, f"{run.id}_pipe")
    return placed


def roof_rainwater(
    project,
    roof_id,
    *,
    eaves=None,
    outlets=None,
    gutter=None,
    downpipes=True,
    diameter_mm=90.0,
    wall_mm=2.0,
    terrain_mm=None,
    drain_mm=DRAIN_MM,
):
    """The rainwater of a roof that connects, as one Roof: Gutter click and its downpipes:
    a gutter run along each run of the roof's eaves (placing.eave_run_gutters; `eaves` to hang
    along some only), with outlets, and a hollow downpipe from each outlet down the facade to
    the ground. `gutter` is the runs' type: a gutter family's record (profile, material,
    family); by default the half-round 150. Without `downpipes`, the runs alone.

    - Outlets: by default one per `drain_mm` of run, at least one: an open run's first at its
      start, the next at its end, more at the corners between; a closed run's at corners
      spread round it. `outlets` ({eave name: [offset_mm along that eave's run]}) gives a
      run's outlets instead.
    - Downpipes drop BEND_MM under the gutter, swan-neck at 45° to PIPE_GAP_MM off the facade
      under the outlet (the walls facing out under that eave), and run down it to `terrain_mm`
      (absolute, local) or the foot of its walls. A pipe keeps CORNER_MM in from the facade's
      ends, runs along walls all the way down, and clears doors, windows, balconies and every
      other element (rainwater_obstacles). A default outlet moves along its run, STEP_MM at a
      time, to the first clear line near its place; an explicit one that has none is refused,
      naming the run, what is in the way and the nearest clear places.

    Returns {"elements": the runs and pipes, "existing": ids of the roof's gutters along these
    eaves and the pipes in their outlets (and of earlier runs and pipes by these ids), "runs":
    [{"id",
    "eaves", "closed", "outlets": [{"offset_mm", "pipe", "moved_mm"}]}]}; a ValueError naming
    the run where an outlet can't drain."""
    from tetragon.families import instantiate
    from tetragon.gutter_runs import connected_downpipes
    from tetragon.placing import eave_run_gutters, hosted_gutters

    data = project if isinstance(project, dict) else project.model_dump(mode="json")
    roof = next((e for e in data["elements"] if e["id"] == roof_id), None)
    if roof is None or roof["kind"] != "roof":
        raise ValueError(f"No roof {roof_id}")
    values = [diameter_mm, wall_mm, drain_mm] + ([terrain_mm] if terrain_mm is not None else [])
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Rainwater dimensions must be finite")
    if not 50 <= diameter_mm <= 300 or not 0.5 <= wall_mm <= 5 or wall_mm >= diameter_mm / 4:
        raise ValueError("Use a 50–300 mm pipe with 0.5–5 mm wall thickness")
    if drain_mm < 1000:
        raise ValueError("drain_mm must be at least 1000")
    gutter = dict(gutter or instantiate("half-round-gutter"))
    if gutter.get("kind") != "gutter":
        raise ValueError("The gutter's type must be a gutter family")
    if outlets and not downpipes:
        raise ValueError("Outlets come with their downpipes: leave downpipes on to give them")
    profile = [list(p) for p in gutter["profile"]]
    levels = {s["id"]: s["elevation_mm"] for s in data["storeys"]}
    runs = eave_run_gutters(roof, profile, eaves)
    if not runs:
        raise ValueError(f"Roof {roof_id} has no eaves to hang a gutter on")
    by_eave = {name: k for k, run in enumerate(runs) for name in run["gutter_eaves"]}
    chosen = {}
    for name, offsets in (outlets or {}).items():
        if name not in by_eave:
            raise ValueError(f"Roof {roof_id} has no gutter run along an eave {name}")
        if by_eave[name] in chosen:
            raise ValueError(f"Give each run's outlets once: {name} is on a run given already")
        if not offsets:
            raise ValueError(f"Give the run along {name} at least one outlet")
        chosen[by_eave[name]] = [float(o) for o in offsets]
    ids = [f"{_token(roof_id)}_gutter_{run['gutter_eaves'][0]}" for run in runs]
    existing, along = [], {name for run in runs for name in run["gutter_eaves"]}
    for hung, names in hosted_gutters(data["elements"], roof):
        if along & set(names):
            existing.append(hung["id"])
            existing += [p["id"] for p in connected_downpipes(data["elements"], hung)]
    prefixes = tuple(f"{id}_pipe_" for id in ids)
    existing += [
        e["id"] for e in data["elements"] if e["id"] in ids or e["id"].startswith(prefixes)
    ]
    existing = list(dict.fromkeys(existing))
    obstacles = rainwater_obstacles(data, skip={roof_id, *existing})
    radius, bore = diameter_mm / 2, diameter_mm + 1  # the pipe passes its outlet 0.5 mm clear
    xs = [p[0] for p in profile]
    reach = roof.get("overhang_mm", 400) + max(xs) - min(xs) + 1500
    proof = {
        "status": "design",
        "source_ids": (roof.get("evidence") or {}).get("source_ids", []),
        "note": "Gutter runs, outlets and downpipes placed by roof_rainwater; regenerate after "
        "changing the roof, facades or terrain. Hydraulic sizing, falls, brackets and "
        "below-ground drainage are not designed.",
    }
    elements, report = [], []
    for k, found in enumerate(runs):
        run = _Run(data, levels, roof, found, ids[k], profile, bore, reach)
        if not downpipes:
            placed = []
        elif k in chosen:
            placed = []
            for offset in chosen[k]:
                route = _explicit(run, offset, obstacles, terrain_mm, radius)
                placed.append((offset % run.total if run.closed else offset, route, 0.0))
                obstacles = obstacles + _pipe_ring(route, radius, run.level, f"{run.id}_pipe")
        else:
            count = max(1, math.ceil(run.total / drain_mm))
            placed = _defaults(run, count, obstacles, terrain_mm, radius, bore)
        placed.sort(key=lambda p: p[0])
        record = {
            **{k: v for k, v in gutter.items() if k not in ("id", "name", "storey", "trim_by")},
            "kind": "gutter",
            "id": run.id,
            "name": "Gutter",
            "storey": roof["storey"],
            "profile": profile,
            "path": run.path,
            "gutter_eaves": found["gutter_eaves"],
            "gutter_outlets": [
                {"offset_mm": round(o, 1) + 0.0, "diameter_mm": bore} for o, _, _ in placed
            ],
            "evidence": proof,
        }
        elements.append(Sweep.model_validate(record).model_dump(mode="json"))
        outlets_report = []
        for j, (offset, route, moved) in enumerate(placed, 1):
            pipe = {
                "kind": "sweep",
                "id": f"{run.id}_pipe_{j}",
                "name": "Downpipe",
                "storey": roof["storey"],
                "material": "Zinc",
                "path": route,
                "profile": _circle(radius),
                "profile_voids": [_circle(radius - wall_mm)],
                "evidence": proof,
            }
            elements.append(Sweep.model_validate(pipe).model_dump(mode="json"))
            obstacles = obstacles + _pipe_ring(route, radius, run.level, pipe["id"])
            outlets_report.append(
                {
                    "offset_mm": round(offset, 1) + 0.0,
                    "pipe": pipe["id"],
                    "moved_mm": round(moved, 1) + 0.0,
                }
            )
        report.append(
            {"id": run.id, "eaves": found["gutter_eaves"], "closed": run.closed,
             "outlets": outlets_report}
        )  # fmt: skip
    return {"elements": elements, "existing": existing, "runs": report}


class _Wanted:
    """Where a default outlet is wanted on a run (`where`, for messages), and the offsets
    along the run to try in turn, nearest first."""

    def __init__(self, where, offsets):
        self.where, self._offsets = where, offsets

    def __iter__(self):
        return iter(self._offsets)


def _anchors(path, count):
    """Where a run's `count` default outlets are wanted, each with the offsets to try: an open
    run's start, then its end, then corners between; a closed run's corners spread evenly
    round it. From an end the offsets run in along its segment; from a corner along the
    segment after it, then back along the one before, each to its middle."""
    from tetragon import gutter_runs

    total = gutter_runs.length(path)
    is_closed = gutter_runs.closed(path)
    sizes = [math.dist(a[:2], b[:2]) for a, b in zip(path, path[1:], strict=False)]
    starts = [sum(sizes[:i]) for i in range(len(sizes))]

    def steps(start, reach, direction):
        return [start + direction * STEP_MM * i for i in range(int(reach / STEP_MM) + 1)]

    def corner(k):
        before = sizes[k - 1] / 2 if (k or is_closed) else 0
        return _Wanted(
            f"the corner at {starts[k]:g} mm",
            steps(starts[k], sizes[k] / 2, 1) + steps(starts[k], before, -1)[1:],
        )

    if is_closed:
        out, free = [], list(range(len(sizes)))
        for j in range(count):
            if not free:
                break
            target = total * j / count
            k = min(
                free, key=lambda k: min(abs(starts[k] - target), total - abs(starts[k] - target))
            )
            free.remove(k)
            out.append(corner(k))
        return out
    whole = len(sizes) > 1  # a single segment's ends search to its middle only
    out = [_Wanted("its start", steps(0.0, sizes[0] if whole else sizes[0] / 2, 1))]
    if count >= 2:
        out.append(_Wanted("its end", steps(total, sizes[-1] if whole else sizes[-1] / 2, -1)))
    inner = list(range(1, len(sizes)))
    for j in range(1, count - 1):
        if not inner:
            break
        target = total * j / (count - 1)
        k = min(inner, key=lambda k: abs(starts[k] - target))
        inner.remove(k)
        out.append(corner(k))
    return out
