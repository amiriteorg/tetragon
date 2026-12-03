"""Detailed design-study stair assemblies made from existing editable sweep primitives.

Dimensions define geometry only; connections, loads and regulatory compliance need design.
"""

import math


def balcony_stair_parts(
    prefix,
    storey,
    origin,
    evidence,
    *,
    width_mm=900,
    rise_mm=900,
    risers=6,
    going_mm=280,
    rotation_deg=0,
    railing_height_mm=1100,
    tread_boards=2,
    railing_spec=None,
    open_risers=False,
):
    """Straight ascent along local +Y, with a flush final step onto the balcony.

    Origin is the first riser at terrain level, in storey coordinates. The balcony
    front plane must lie (risers - 1) * going away; its opening must clear the width.
    tread_boards=1 gives one plain timber board per step. railing_spec, a balcony's spec,
    gives the stair that balcony's railing (its balusters, flats and posts in its steel and
    finish, and its timber håndliste) instead of the stair's own (the client's stairs).
    open_risers=True leaves out the riser plates: only the treads, on their bearers on the
    two side stringers, with nothing under them (the client's open stair).
    Above 1800 mm wide (up to 2400) a centre stringer, notched under every tread, carries
    the treads between the side stringers.
    """
    if (
        len(origin) != 3
        or isinstance(risers, bool)
        or not isinstance(risers, int)
        or not 2 <= risers <= 30
        or not all(
            math.isfinite(v)
            for v in (*origin, width_mm, rise_mm, going_mm, rotation_deg, railing_height_mm)
        )
        or not 600 <= width_mm <= 2400
        or not 100 <= rise_mm / risers <= 220
        or not 220 <= going_mm <= 360
        or not 900 <= railing_height_mm <= 1400
        or tread_boards not in (1, 2)
    ):
        raise ValueError("Stair dimensions lie outside the supported design range")
    angle = math.radians(rotation_deg)
    c, s = math.cos(angle), math.sin(angle)
    rise = rise_mm / risers
    run = (risers - 1) * going_mm
    parts = []

    def point(x, y, z):
        return [origin[0] + c * x - s * y, origin[1] + s * x + c * y, origin[2] + z]

    def sweep(name, path, profile, material="Steel - design", **extra):
        parts.append(
            dict(
                id=prefix + "_" + name,
                kind="sweep",
                storey=storey,
                path=path,
                profile=profile,
                material=material,
                evidence=evidence,
                **extra,
            )
        )

    def across(name, x, y, z, width, profile, material="Steel - design", **extra):
        sweep(name, [point(x, y, z), point(x + width, y, z)], profile, material, **extra)

    def rectangle(a, b, h):
        return [[a, 0], [b, 0], [b, h], [a, h]]

    tread, nose, gap = 30, 25, 4
    half = (going_mm + nose - gap) / 2
    for i in range(risers - 1):
        top = (i + 1) * rise
        boards = [("", -nose, -nose + half), ("_rear", -nose + half + gap, going_mm)]
        for suffix, a, b in boards if tread_boards == 2 else [("", -nose, going_mm)]:
            # Two individual boards, drainage joint and 2 mm eased upper edges.
            profile = [
                [a, 0],
                [b, 0],
                [b, tread - 2],
                [b - 2, tread],
                [a + 2, tread],
                [a, tread - 2],
            ]
            across(
                f"tread_{i}{suffix}",
                0,
                i * going_mm,
                top - tread,
                width_mm,
                profile,
                "Timber stair tread - design",
            )
        if not open_risers:
            across(f"riser_{i}", 0, i * going_mm, i * rise, width_mm, rectangle(0, 4, rise - tread))
        for side, x in [("left", 0), ("right", width_mm - 35)]:
            across(
                f"{side}_tread_bearing_{i}",
                x,
                i * going_mm,
                top - tread - 6,
                35,
                rectangle(4, going_mm - 4, 6),
            )
    if not open_risers:
        across(
            f"riser_{risers - 1}", 0, run - 4, rise_mm - rise, width_mm, rectangle(0, 4, rise - 6)
        )
    # 6 mm steel nosing meets the front channel face, without overlapping its solids.
    across("top_nosing", 0, run, rise_mm - 6, width_mm, rectangle(-nose, 0, 6))

    depth, thickness = 200, 8

    def balcony_railing(side, stringer_x):
        """The balcony's railing on the stair's open side, raked along its pitch line."""
        from tetragon.render_mesh import railing_members

        members, spec = railing_members(railing_spec), railing_spec
        steel = dict(material=spec.get("material", "Steel - design"))
        if spec.get("display_color"):
            steel["display_color"] = spec["display_color"]
        shape, along, across_mm = members["baluster"]
        hw = spec.get("handrail_width_mm") or 70
        hh = spec.get("handrail_height_mm") or 45
        r = min(spec.get("handrail_radius_mm") or 0, hw / 2 - 1, hh - 1)
        gap_mm = spec.get("max_clear_gap_mm", 89)
        # The railing plane stands against the stringer's outer face, its widest member touching it.
        outward = -1 if side == "left" else 1
        face = stringer_x if side == "left" else stringer_x + thickness
        centre = face + outward * max(across_mm, members["post"]) / 2
        # Raked members' sections stand square to the pitch, so each takes 1/cos(pitch) of height.
        k = 1 / math.cos(math.atan(rise / going_mm))
        y_last = run - 12  # clear of the top end plate and its bolts

        def z0(y):  # the pitch line through the nosings
            return rise + y * rise / going_mm

        def foot_clear(y, z):  # the 8 mm foot plate reaches 115 mm up the run
            return max(z, 9) if y <= 116 else z

        def raked(name, centre_height, section, material):
            sweep(
                f"{side}_{name}",
                [
                    point(centre, 0, z0(0) + centre_height),
                    point(centre, run, z0(run) + centre_height),
                    point(centre, run + 20, z0(run) + centre_height),
                ],
                section,
                **material,
            )

        def box(w, h):
            return [[-w / 2, -h / 2], [w / 2, -h / 2], [w / 2, h / 2], [-w / 2, h / 2]]

        hand = [[-hw / 2, -hh / 2], [hw / 2, -hh / 2], [hw / 2, hh / 2 - r]]
        if r:
            hand += [[hw / 2 - r, hh / 2], [-hw / 2 + r, hh / 2]]
        hand += [[-hw / 2, hh / 2 - r]]
        timber = spec.get("deck_material") or "Cumaru hardwood"
        raked(
            "handrail", railing_height_mm - k * hh / 2, hand, dict(material=f"{timber} håndliste")
        )
        under_hand = railing_height_mm - k * hh
        top_w, top_h = members["top"]
        top_top = under_hand - (spec.get("handrail_gap_mm") or 0)
        raked("top_flat", top_top - k * top_h / 2, box(top_w, top_h), steel)
        bottom = members["bottom"]
        if bottom:
            raked("bottom_flat", members["bottom_z"] + k * bottom[1] / 2, box(*bottom), steel)
        posts = []
        if members["post"]:
            p_mm = members["post"]
            count = max(1, math.ceil(run / 1200))
            posts = [
                min(max(run * j / count, p_mm / 2), y_last - p_mm / 2) for j in range(count + 1)
            ]
            for j, y in enumerate(posts):
                base = foot_clear(y, z0(y) - 200)
                across(
                    f"{side}_post_{j}",
                    centre - p_mm / 2,
                    y,
                    base,
                    p_mm,
                    rectangle(-p_mm / 2, p_mm / 2, z0(y) + under_hand - base),
                    **steel,
                )
        pitch = along + gap_mm
        count = math.ceil(y_last / pitch)
        for j in range(count + 1):
            y = min(max(y_last * j / count, along / 2), y_last - along / 2)
            if any(abs(y - q) < (along + members["post"]) / 2 + 1 for q in posts):
                continue
            if bottom:
                base = z0(y) + members["bottom_z"] + k * bottom[1]
            else:
                base = foot_clear(y, z0(y) - 200)
            height = z0(y) + top_top - k * top_h - base
            if shape == "round":
                sweep(
                    f"{side}_baluster_{j}",
                    [point(centre, y, base), point(centre, y, base + height)],
                    [
                        [
                            along / 2 * math.cos(k_ * math.pi / 8),
                            along / 2 * math.sin(k_ * math.pi / 8),
                        ]
                        for k_ in range(16)
                    ],
                    **steel,
                )
            else:
                across(
                    f"{side}_baluster_{j}",
                    centre - across_mm / 2,
                    y,
                    base,
                    across_mm,
                    rectangle(-along / 2, along / 2, height),
                    **steel,
                )

    lower_start = rise - tread - depth
    crossing = max(0, min(run, (8 - lower_start) * going_mm / rise))
    profile = [[0, 8]]
    if 0 < crossing < run:
        profile.append([crossing, 8])
    profile.extend(
        [[run, max(8, rise_mm - tread - depth)], [run, rise_mm - tread], [0, rise - tread]]
    )
    if width_mm > 1800:
        # A notched centre stringer: its top steps under each tread's underside, its bottom one
        # rise below the side stringers' so the last step keeps its depth; on its own foot plate.
        x = (width_mm - thickness) / 2
        low = [[0, 8], [run, max(8, rise_mm - tread - depth - rise)]]
        crossing = (8 - (rise - tread - depth - rise)) * going_mm / rise
        if 0 < crossing < run:
            low.insert(1, [crossing, 8])
        steps = []
        for i in range(risers - 1):
            z = (i + 1) * rise - tread
            steps += [[i * going_mm, z], [(i + 1) * going_mm, z]]
        across("centre_stringer", x, 0, 0, thickness, low + steps[::-1])
        across("centre_foot", x - 36, -65, 0, 80, rectangle(0, 180, 8))
    # Clipped plumb toes keep the steel above the supplied terrain.
    for side, x in [("left", -thickness), ("right", width_mm)]:
        across(side + "_stringer", x, 0, 0, thickness, profile)
        across(side + "_foot", x - 36, -65, 0, 80, rectangle(0, 180, 8))
        across(side + "_end_plate", x - 24, run - 6, rise_mm - 160, 56, rectangle(0, 6, 140))
        for index, z in enumerate((rise_mm - 55, rise_mm - 125)):
            # Visible hex bolt heads, illustrative fastening positions.
            hexagon = [
                [6.5 * math.cos(j * math.pi / 3), 6.5 * math.sin(j * math.pi / 3)] for j in range(6)
            ]
            sweep(
                f"{side}_connection_bolt_{index}",
                [point(x + 4, run - 11, z), point(x + 4, run - 6, z)],
                hexagon,
            )
        if railing_spec is not None:
            balcony_railing(side, x)
            continue
        centre = -20 if side == "left" else width_mm + 20
        for name, height, section in [
            ("handrail", railing_height_mm - 5, [[-25, -5], [25, -5], [25, 5], [-25, 5]]),
            ("lower_rail", 85, [[-20, -5], [20, -5], [20, 5], [-20, 5]]),
        ]:
            sweep(
                side + "_" + name,
                [
                    point(centre, 0, rise + height),
                    point(centre, run, rise_mm + height),
                    point(centre, run + 20, rise_mm + height),
                ],
                section,
            )
        post_count = max(1, math.ceil(run / 900))
        post_positions = [run * j / post_count for j in range(post_count)]
        for j, y in enumerate(post_positions):
            z = rise + y * rise / going_mm
            sweep(
                f"{side}_post_{j}",
                [point(centre, y, max(8, z - 180)), point(centre, y, z + railing_height_mm - 10)],
                [[-20, -20], [20, -20], [20, 20], [-20, 20]],
            )
        count = math.ceil(run / 90)
        for j in range(1, count):
            y = run * j / count
            if min(abs(y - p) for p in [*post_positions, run]) < 35:
                continue
            z = rise + y * rise / going_mm
            sweep(
                f"{side}_baluster_{j}",
                [point(centre, y, z + 90), point(centre, y, z + railing_height_mm - 10)],
                [[-6, -4], [6, -4], [6, 4], [-6, 4]],
            )
    return parts


def closed_winder_parts(prefix, storey, boundaries, rise_mm, evidence):
    """Closed winding treads from ordered inner/outer riser lines in plan.

    Lines must follow the ascent; the first and last landings are supplied by the
    caller. Geometry does not establish a compliant walking line or headroom.
    Each tread extends 18 mm beyond the following riser to provide full bearing.
    """
    from tetragon.models import Slab

    if not 3 <= len(boundaries) <= 31 or not math.isfinite(rise_mm):
        raise ValueError("A winding flight needs 2–30 risers and a finite rise")
    risers = len(boundaries) - 1
    rise = rise_mm / risers
    if not 100 <= rise <= 220:
        raise ValueError("Winding riser height must be 100–220 mm")
    for line in boundaries:
        if (
            len(line) != 2
            or any(len(p) != 2 for p in line)
            or not all(math.isfinite(v) for p in line for v in p)
        ):
            raise ValueError("Each riser line needs two finite plan points")
        if not 500 <= math.dist(*line) <= 1800:
            raise ValueError("Winding tread width must be 500–1800 mm")
    normals = []
    for i, (inner, outer) in enumerate(boundaries):
        dx, dy = outer[0] - inner[0], outer[1] - inner[1]
        length = math.hypot(dx, dy)
        n = [-dy / length, dx / length]
        a, b = boundaries[max(0, i - 1)], boundaries[min(risers, i + 1)]
        travel = [sum(p[k] for p in b) - sum(p[k] for p in a) for k in range(2)]
        dot = sum(x * y for x, y in zip(n, travel, strict=True))
        if abs(dot) < 1e-6:
            raise ValueError("Riser lines do not define an ascent direction")
        normals.append([v if dot > 0 else -v for v in n])

    def offset(point, normal, distance):
        return [point[k] + normal[k] * distance for k in range(2)]

    def hull(points):
        # The tread contains both complete bearing strips, including their inner
        # corners. A quadrilateral between offset lines leaves triangular gaps.
        points = sorted(set(tuple(p) for p in points))

        def half(sequence):
            result = []
            for p in sequence:
                while len(result) >= 2:
                    a, b = result[-2:]
                    if (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) > 1e-9:
                        break
                    result.pop()
                result.append(p)
            return result

        return half(points)[:-1] + half(reversed(points))[:-1]

    parts = []
    for i in range(risers):
        inner, outer = boundaries[i]
        following_inner, following_outer = boundaries[i + 1]
        for kind, polygon, base, thickness in [
            (
                "tread",
                hull(
                    [
                        inner,
                        outer,
                        offset(inner, normals[i], 18),
                        offset(outer, normals[i], 18),
                        following_inner,
                        following_outer,
                        offset(following_outer, normals[i + 1], 18),
                        offset(following_inner, normals[i + 1], 18),
                    ]
                ),
                (i + 1) * rise - 32,
                32,
            ),
            (
                "riser",
                [inner, outer, offset(outer, normals[i], 18), offset(inner, normals[i], 18)],
                i * rise,
                rise - 32,
            ),
        ]:
            parts.append(
                Slab(
                    id=f"{prefix}_{kind}_{i}",
                    storey=storey,
                    outline=polygon,
                    base_mm=base,
                    thickness_mm=thickness,
                    material=f"Timber stair {kind} - design",
                    evidence=evidence,
                ).model_dump(mode="json")
            )
    return parts


def closed_stair_flight_parts(
    prefix,
    storey,
    origin,
    evidence,
    *,
    width_mm=980,
    rise_mm=1500,
    risers=9,
    going_mm=280,
    rotation_deg=0,
):
    """Propose a closed timber flight along +Y, using editable slab/sweep parts.

    The lower support must extend 18 mm under the first riser; the upper landing
    starts at risers * going_mm. Adjacent support slabs must trim the stringers.
    Model connections only: not a structural or regulatory stair design.
    """
    from tetragon.models import Slab, Sweep

    if (
        len(origin) != 3
        or isinstance(risers, bool)
        or not isinstance(risers, int)
        or not 2 <= risers <= 30
        or not all(math.isfinite(v) for v in (*origin, width_mm, rise_mm, going_mm, rotation_deg))
        or not 600 <= width_mm <= 1800
        or not 100 <= rise_mm / risers <= 220
        or not 220 <= going_mm <= 360
    ):
        raise ValueError("Closed stair dimensions lie outside the supported design range")
    parts = flight_parts(prefix, storey, origin, width_mm, rise_mm, risers, going_mm, rotation_deg)
    return [
        (Slab if part["kind"] == "slab" else Sweep)(**part, evidence=evidence).model_dump(
            mode="json"
        )
        for part in parts
    ]


def flight_parts(prefix, storey, origin, width_mm, rise_mm, risers, going_mm, rotation_deg):
    """A closed timber flight's treads, risers and side stringers as plain slab and sweep
    records, climbing its local +y from `origin`, the left corner of its first riser (x, y,
    and z on its storey). Standard library only: a stair element's solid is built from these
    in FreeCAD, where closed_stair_flight_parts' validation isn't available."""
    angle = math.radians(rotation_deg)
    c, s = math.cos(angle), math.sin(angle)
    rise = rise_mm / risers
    tread, riser, nose = 32, 18, 20
    parts = []

    def point(x, y, z=0):
        return [origin[0] + c * x - s * y, origin[1] + s * x + c * y, origin[2] + z]

    def slab(id, y0, y1, z, thickness, material):
        parts.append(
            {
                "kind": "slab",
                "id": prefix + id,
                "storey": storey,
                "outline": [
                    point(x, y)[:2] for x, y in [(0, y0), (width_mm, y0), (width_mm, y1), (0, y1)]
                ],
                "base_mm": origin[2] + z,
                "thickness_mm": thickness,
                "material": material,
            }
        )

    for i in range(risers):
        # The following riser rests on the preceding tread across its whole depth.
        rear = (i + 1) * going_mm + (riser if i < risers - 1 else 0)
        slab(
            f"_tread_{i}",
            i * going_mm - nose,
            rear,
            (i + 1) * rise - tread,
            tread,
            "Timber stair tread - design",
        )
        slab(
            f"_riser_{i}",
            i * going_mm,
            i * going_mm + riser,
            i * rise,
            rise - tread,
            "Timber stair riser - design",
        )
    run = risers * going_mm
    # Side stringers lie outside tread width; supports own the intersecting volume.
    profile = [
        [-30, -70],
        [0, -70],
        [(risers - 1) * going_mm, rise_mm - 230],
        [run + 60, rise_mm - 230],
        [run + 60, rise_mm + 40],
        [(risers - 1) * going_mm, rise_mm + 40],
        [0, rise + 40],
        [-30, rise + 40],
    ]
    for side, x in [("left", -40), ("right", width_mm)]:
        parts.append(
            {
                "kind": "sweep",
                "id": prefix + "_stringer_" + side,
                "storey": storey,
                "path": [point(x, 0), point(x + 40, 0)],
                "profile": profile,
                "material": "Timber stair stringer - design",
            }
        )
    return parts


def stair_parts(spec):
    """A stair element's parts (tetragon.models.Stair): each run's closed flight and each
    landing's slab, as plain records named after the stair (<id>_run_<n>_…,
    <id>_landing_<n>). The builder makes the stair's solid of them."""
    parts = []
    riser = spec["riser_mm"]
    for number, run in enumerate(spec["runs"], 1):
        parts += flight_parts(
            f"{spec['id']}_run_{number}",
            spec["storey"],
            [run["origin"][0], run["origin"][1], run.get("base_mm", 0)],
            spec["width_mm"],
            run["risers"] * riser,
            run["risers"],
            spec["going_mm"],
            run.get("rotation_deg", 0),
        )
    thickness = spec.get("landing_thickness_mm", 150)
    for number, landing in enumerate(spec.get("landings", []), 1):
        parts.append(
            {
                "kind": "slab",
                "id": f"{spec['id']}_landing_{number}",
                "storey": spec["storey"],
                "outline": [list(p) for p in landing["outline"]],
                "base_mm": landing["top_mm"] - thickness,
                "thickness_mm": thickness,
                "material": "Timber stair landing - design",
            }
        )
    return parts


def stair_plan(spec, cut_mm):
    """A stair's plan symbol, as Revit draws a stair in a floor plan cut `cut_mm` above its
    storey: the treads and sides below the cut ("below"), those above it ("above", drawn
    dashed), a break line across a run where the cut crosses it, the landings, and the walk
    line from the first riser up to the cut (or the top), its arrow at the end and UP at its
    start. Lines are lists of plan points; {"below", "above", "breaks", "walk", "up"}."""
    w, g, r = spec["width_mm"], spec["going_mm"], spec["riser_mm"]
    below, above, breaks, walk = [], [], [], []
    stopped = False
    for index, run in enumerate(spec["runs"]):
        angle = math.radians(run.get("rotation_deg", 0))
        c, s = math.cos(angle), math.sin(angle)
        ox, oy = run["origin"]
        base, count = run.get("base_mm", 0), run["risers"]

        def at(x, y, ox=ox, oy=oy, c=c, s=s):
            return (ox + c * x - s * y, oy + s * x + c * y)

        # The first tread whose top is above the cut: the run breaks at its riser.
        cut = next((i for i in range(count) if base + (i + 1) * r > cut_mm + 1e-6), count)
        length, split = count * g, cut * g
        for i in range(count):
            (below if i < cut else above).append([at(0, i * g), at(w, i * g)])
        below += [[at(0, 0), at(0, split)], [at(w, 0), at(w, split)]] if split else []
        if cut < count:
            above += [[at(0, split), at(0, length)], [at(w, split), at(w, length)]]
            above.append([at(0, length), at(w, length)])
            if base <= cut_mm + 1e-6:  # the run the cut crosses; runs wholly above have none
                breaks.append([at(-g / 4, split - g / 2), at(w + g / 4, split + g / 2)])
        else:
            below.append([at(0, length), at(w, length)])
        if not stopped:
            walk += [at(w / 2, 0), at(w / 2, split if cut < count else length)]
            stopped = cut < count
        if index < len(spec.get("landings", [])) and not stopped:
            outline = spec["landings"][index]["outline"]
            walk.append(
                (
                    sum(p[0] for p in outline) / len(outline),
                    sum(p[1] for p in outline) / len(outline),
                )
            )
    for landing in spec.get("landings", []):
        ring = [tuple(p) for p in landing["outline"]] + [tuple(landing["outline"][0])]
        (below if landing["top_mm"] <= cut_mm + 1e-6 else above).append(ring)
    deduplicated = [p for i, p in enumerate(walk) if i == 0 or math.dist(p, walk[i - 1]) > 1e-6]
    return {
        "below": below,
        "above": above,
        "breaks": breaks,
        "walk": deduplicated,
        "up": deduplicated[0] if deduplicated else None,
    }


def stair_arrival(spec, cut_mm):
    """A stair's plan symbol on the level it climbs to, as Revit draws the stair below in that
    level's floor plan: the part above the lower plan's cut `cut_mm` (above the stair's storey)
    seen from above, as solid lines ("lines": treads, sides and landings), the break where that
    cut crosses it, and the walk line from the top riser down to the break, its arrow at the
    break and DN at its start. A stair the cut does not cross leaves nothing to draw.
    {"lines", "breaks", "walk", "down"}."""
    symbol = stair_plan(spec, cut_mm)
    if not symbol["breaks"]:
        return {"lines": [], "breaks": [], "walk": [], "down": None}
    up, whole = symbol["walk"], stair_plan(spec, math.inf)["walk"]
    # The walk up stops at the break: on the whole walk's next point, or between two of them.
    rest = whole[len(up) - 1 :]
    if math.dist(up[-1], rest[0]) > 1e-6:
        rest = [up[-1], *whole[len(up) - 1 :]]
    walk = rest[::-1]
    return {"lines": symbol["above"], "breaks": symbol["breaks"], "walk": walk, "down": walk[0]}


def stair_top_mm(spec):
    """How far above its storey a stair's last run arrives."""
    last = spec["runs"][-1]
    return last.get("base_mm", 0) + last["risers"] * spec["riser_mm"]


def stairs_arriving(project, storey_id):
    """The stairs of other storeys that climb to `storey_id`'s floor (their top within half a
    riser of its elevation): the stairs a floor plan of that level draws from above, with DN."""
    levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
    if storey_id not in levels:
        return []
    return [
        e
        for e in project["elements"]
        if e["kind"] == "stair"
        and e["storey"] != storey_id
        and e["storey"] in levels
        and abs(levels[e["storey"]] + stair_top_mm(e) - levels[storey_id]) <= e["riser_mm"] / 2
    ]
