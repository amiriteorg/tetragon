"""Detailed design-study stair assemblies made from existing editable sweep primitives.

Dimensions define geometry only; connections, loads and regulatory compliance need design.
"""

import math
from itertools import pairwise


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


POST_SEGMENTS = 24
ARC_STEP_DEG = 6.0  # a tread's arc edges as straight steps no longer than this


def spiral_geometry(spec, run):
    """A spiral run's circle: {"centre", "outer", "post" (the centre post's radius), "walk"
    (the walk line's radius), "start" (radians: the first riser's direction), "step"
    (radians per tread, negative clockwise)}."""
    spiral = run["spiral"]
    outer = spiral["radius_mm"]
    post = outer - spec["width_mm"]
    walk = (outer + post) / 2
    step = spec["going_mm"] / walk * (-1 if spiral.get("clockwise") else 1)
    return {"centre": tuple(run["origin"]), "outer": outer, "post": post, "walk": walk,
            "start": math.radians(run.get("rotation_deg", 0)), "step": step}  # fmt: skip


def _arc(centre, radius, a0, a1):
    """Plan points along a circle from angle a0 to a1 (radians), both ends included."""
    n = max(1, math.ceil(abs(math.degrees(a1 - a0)) / ARC_STEP_DEG))
    return [(centre[0] + radius * math.cos(a0 + (a1 - a0) * i / n),
             centre[1] + radius * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]  # fmt: skip


def spiral_parts(spec, run, prefix):
    """A spiral run's treads (wedges between the post and the outer radius, each lapping the
    next riser by its nosing) and its centre post, as plain slab records."""
    g = spiral_geometry(spec, run)
    rise = spec["riser_mm"]
    base = run.get("base_mm", 0)
    nose = 20 / g["walk"] * (1 if g["step"] > 0 else -1)  # the nosing, as an angle
    parts = []
    for i in range(run["risers"]):
        a0 = g["start"] + i * g["step"] - nose
        a1 = g["start"] + (i + 1) * g["step"]
        outline = _arc(g["centre"], g["outer"], a0, a1) + _arc(g["centre"], g["post"], a1, a0)
        if g["step"] < 0:
            outline.reverse()  # anticlockwise, as a slab's outline runs
        parts.append({"kind": "slab", "id": f"{prefix}_tread_{i}", "storey": spec["storey"],
                      "outline": [list(p) for p in outline], "base_mm": base + (i + 1) * rise - 40,
                      "thickness_mm": 40.0, "material": "Steel spiral stair tread - design"})  # fmt: skip
    post = [(g["centre"][0] + g["post"] * math.cos(2 * math.pi * k / POST_SEGMENTS),
             g["centre"][1] + g["post"] * math.sin(2 * math.pi * k / POST_SEGMENTS))
            for k in range(POST_SEGMENTS)]  # fmt: skip
    parts.append({"kind": "slab", "id": f"{prefix}_post", "storey": spec["storey"],
                  "outline": [list(p) for p in post], "base_mm": base,
                  "thickness_mm": run["risers"] * rise, "material": "Steel stair post - design"})  # fmt: skip
    return parts


def sketch_treads(run):
    """A sketched run's treads (models.SketchRun): the quadrilateral between each two of its
    riser lines, anticlockwise, in climbing order."""
    lines = [(tuple(a), tuple(b)) for a, b in run["sketch"]["risers"]]
    out = []
    for (a0, b0), (a1, b1) in zip(lines, lines[1:], strict=False):
        quad = [a0, b0, b1, a1]
        out.append(quad if _ring_area(quad) > 0 else quad[::-1])
    return out


def sketch_parts(spec, run, prefix):
    """A sketched run's treads as plain 40 mm slab records, each a riser above the last."""
    base, rise = run.get("base_mm", 0), spec["riser_mm"]
    return [{"kind": "slab", "id": f"{prefix}_tread_{k}", "storey": spec["storey"],
             "outline": [list(p) for p in quad], "base_mm": base + (k + 1) * rise - 40,
             "thickness_mm": 40.0, "material": "Timber stair tread - design"}
            for k, quad in enumerate(sketch_treads(run))]  # fmt: skip


def sketch_outline(run, first=0, last=None):
    """The plan outline a sketched run's treads from riser line `first` to `last` cover:
    left ends up, right ends back down, anticlockwise."""
    lines = run["sketch"]["risers"]
    last = len(lines) - 1 if last is None else last
    ring = [tuple(lines[k][0]) for k in range(first, last + 1)]
    ring += [tuple(lines[k][1]) for k in range(last, first - 1, -1)]
    return ring if _ring_area(ring) > 0 else ring[::-1]


def sketch_plan(spec, run, cut_mm):
    """A sketched run's plan symbol (stair_plan's keys): its riser lines and boundaries below
    the cut solid and above it dashed, a break across the tread the cut crosses, and the walk
    line through the riser lines' middles up to the cut."""
    lines = [(tuple(a), tuple(b)) for a, b in run["sketch"]["risers"]]
    r, base, n = spec["riser_mm"], run.get("base_mm", 0), len(lines)
    cut = next((i for i in range(n - 1) if base + (i + 1) * r > cut_mm + 1e-6), n - 1)
    below = [list(line) for line in lines[: cut + 1]]
    above = [list(line) for line in lines[cut + 1 :]]
    for side in (0, 1):
        edge = [line[side] for line in lines]
        if cut:
            below.append(edge[: cut + 1])
        if cut < n - 1:
            above.append(edge[cut:])
    breaks = []
    middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in lines]
    if cut < n - 1 and base <= cut_mm + 1e-6:
        (a0, b0), (a1, b1) = lines[cut], lines[cut + 1]
        a, b = (
            ((a0[0] + a1[0]) / 2, (a0[1] + a1[1]) / 2),
            ((b0[0] + b1[0]) / 2, (b0[1] + b1[1]) / 2),
        )
        length = math.dist(a, b) or 1.0
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        breaks.append([(a[0] - ux * 150, a[1] - uy * 150), (b[0] + ux * 150, b[1] + uy * 150)])
    walk = middles[: cut + 1] if cut < n - 1 else middles
    return {"below": below, "above": above, "breaks": breaks, "walk": walk,
            "up": walk[0] if walk else None}  # fmt: skip


def sketched_plan(spec, cut_mm):
    """A sketched stair's plan symbol (stair_plan's keys), run by run (sketch_plan) with the
    landings between them: a run wholly above the cut dashed, without a break, and the walk
    line through each run and landing up to where the cut breaks a run."""
    below, above, breaks, walk = [], [], [], []
    stopped = False
    landings = spec.get("landings", [])
    for index, run in enumerate(spec["runs"]):
        lines = [list(line) for line in run["sketch"]["risers"]]
        if run.get("base_mm", 0) > cut_mm + 1e-6:  # wholly above the cut
            above += lines + [[line[side] for line in lines] for side in (0, 1)]
            stopped = True
        else:
            symbol = sketch_plan(spec, run, cut_mm)
            below += symbol["below"]
            above += symbol["above"]
            breaks += symbol["breaks"]
            if not stopped:
                walk += symbol["walk"]
                stopped = bool(symbol["breaks"])
        if index < len(landings) and not stopped:
            outline = landings[index]["outline"]
            walk.append((sum(p[0] for p in outline) / len(outline),
                         sum(p[1] for p in outline) / len(outline)))  # fmt: skip
    for landing in landings:
        ring = [tuple(p) for p in landing["outline"]] + [tuple(landing["outline"][0])]
        (below if landing["top_mm"] <= cut_mm + 1e-6 else above).append(ring)
    walk = [p for i, p in enumerate(walk) if i == 0 or math.dist(p, walk[i - 1]) > 1e-6]
    return {"below": below, "above": above, "breaks": breaks, "walk": walk,
            "up": walk[0] if walk else None}  # fmt: skip


def _run_frame(run):
    angle = math.radians(run.get("rotation_deg", 0))
    c, s = math.cos(angle), math.sin(angle)
    ox, oy = run["origin"]
    return lambda x, y: (ox + c * x - s * y, oy + s * x + c * y)


def _ring_area(ring):
    return sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1], strict=True))


def winder_treads(spec, number):
    """A winder turn's treads (models.StairLanding.winders) at landing `number`: its outline
    fanned from the turn's inner corner, the corner the two runs' sides share, into equal
    lengths of its outer edges. A half turn (both runs meeting one edge of the landing, a U
    stair) fans from each run's inner corner (_half_turn_winders). [{"outline", "top_mm", "riser": the line it rises from}] in
    order up, each a riser higher than the last; the first rises from the lower run's top."""
    landing = spec["landings"][number]
    count = landing["winders"]
    ring = [tuple(p[:2]) for p in landing["outline"]]
    n = len(ring)
    w, g = spec["width_mm"], spec["going_mm"]
    lower, upper = spec["runs"][number], spec["runs"][number + 1]
    arrive = _run_frame(lower)(w / 2, lower["risers"] * g)
    leave = _run_frame(upper)(w / 2, 0)

    def edge_near(point):
        def distance(i):
            (ax, ay), (bx, by) = ring[i], ring[(i + 1) % n]
            dx, dy = bx - ax, by - ay
            t = max(
                0.0, min(1.0, ((point[0] - ax) * dx + (point[1] - ay) * dy) / (dx * dx + dy * dy))
            )
            return math.dist(point, (ax + t * dx, ay + t * dy))

        return min(range(n), key=distance)

    e1, e2 = edge_near(arrive), edge_near(leave)
    if e1 == e2:  # both runs meet one edge: a half turn
        return _half_turn_winders(spec, number, ring, e1, arrive, leave)
    shared = {e1, (e1 + 1) % n} & {e2, (e2 + 1) % n}
    if e1 == e2 or len(shared) != 1:
        raise ValueError(
            f"Stair {spec['id']}: winders turn a quarter, the runs meeting the landing on two "
            "sides that share a corner"
        )
    pivot = shared.pop()
    # The outer path: from the arriving edge's far end round the ring, away from the pivot,
    # to the leaving edge's far end.
    start = next(v for v in (e1, (e1 + 1) % n) if v != pivot)
    step = -1 if (start + 1) % n == pivot else 1  # round the ring, away from the pivot
    path, i = [ring[start]], start
    while True:
        i = (i + step) % n
        path.append(ring[i])
        if i in (e2, (e2 + 1) % n) and i != pivot:
            break
        if i == pivot:
            raise ValueError(f"Stair {spec['id']}: its winder landing's outline is not a turn")
    lengths = [math.dist(a, b) for a, b in zip(path, path[1:], strict=False)]
    total = sum(lengths)

    def at(distance):
        """The point `distance` along the outer path, and how many of its vertices lie before."""
        walked = 0.0
        for k, (a, b) in enumerate(zip(path, path[1:], strict=False)):
            if walked + lengths[k] >= distance - 1e-9:
                t = (distance - walked) / lengths[k] if lengths[k] else 0.0
                return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), k
            walked += lengths[k]
        return path[-1], len(path) - 2

    centre = ring[pivot]
    marks = [at(total * j / count) for j in range(count + 1)]
    out = []
    for j in range(count):
        (p, k0), (q, k1) = marks[j], marks[j + 1]
        outline = [centre, p, *path[k0 + 1 : k1 + 1], q]
        outline = [
            pt
            for idx, pt in enumerate(outline)
            if idx == 0 or math.dist(pt, outline[idx - 1]) > 1e-6
        ]
        if _ring_area(outline) < 0:
            outline.reverse()
        out.append({"outline": [list(pt) for pt in outline],
                    "top_mm": landing["top_mm"] + (j + 1) * spec["riser_mm"],
                    "riser": [centre, p]})  # fmt: skip
    return out


def _half_turn_winders(spec, number, ring, edge, arrive, leave):
    """A U stair's winders: its half landing's outer path (from the arriving run's outer
    corner round the landing to the leaving run's) cut into equal lengths, each riser line
    running from its mark to the nearer run's inner corner on the runs' edge, or square to the
    well's middle for a mark on it. A tread over the well spans it. Treads as winder_treads'."""
    landing = spec["landings"][number]
    count, w = landing["winders"], spec["width_mm"]
    n = len(ring)
    a, b = ring[edge], ring[(edge + 1) % n]
    length = math.dist(a, b)
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length  # along the runs' edge

    def along(point):
        return (point[0] - a[0]) * ux + (point[1] - a[1]) * uy

    def on_edge(t):
        return (a[0] + ux * t, a[1] + uy * t)

    t_in, t_out = along(arrive), along(leave)
    toward = 1 if t_out > t_in else -1  # from the arriving run toward the leaving one
    inner_a, inner_b = t_in + toward * w / 2, t_out - toward * w / 2
    if (inner_b - inner_a) * toward < -1e-6:
        raise ValueError(f"Stair {spec['id']}: its runs overlap at the half landing")
    middle = (inner_a + inner_b) / 2
    start, end = on_edge(t_in - toward * w / 2), on_edge(t_out + toward * w / 2)
    # The outer path: from the arriving run's outer corner along the edge to the ring vertex
    # on that side, round the ring (away from the runs) to the leaving side's, then to its
    # outer corner.
    first = edge if toward > 0 else (edge + 1) % n  # the vertex on the arriving run's side
    step = -1 if first == edge else 1  # round the ring, off the runs' edge
    path, i = [start, ring[first]], first
    while True:
        i = (i + step) % n
        path.append(ring[i])
        if i in (edge, (edge + 1) % n):
            break
    path.append(end)
    path = [p for k, p in enumerate(path) if k == 0 or math.dist(p, path[k - 1]) > 1e-6]
    lengths = [math.dist(p, q) for p, q in zip(path, path[1:], strict=False)]
    total = sum(lengths)

    def at(distance):
        walked = 0.0
        for k, (p, q) in enumerate(zip(path, path[1:], strict=False)):
            if walked + lengths[k] >= distance - 1e-9:
                t = (distance - walked) / lengths[k] if lengths[k] else 0.0
                return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t), k
            walked += lengths[k]
        return path[-1], len(path) - 2

    def foot(point):
        """Where a riser line from an outer mark meets the runs' edge: the nearer run's inner
        corner, or square across for a mark over the well."""
        t = along(point)
        if abs(t - middle) < 1e-6 or (t - inner_a) * toward > 0 and (t - inner_b) * toward < 0:
            return on_edge(min(max(t, min(inner_a, inner_b)), max(inner_a, inner_b)))
        return on_edge(inner_a if (t - middle) * toward < 0 else inner_b)

    marks = [at(total * j / count) for j in range(count + 1)]
    feet = [foot(p) for p, _ in marks]
    marks[0], marks[-1] = (start, 0), (end, len(path) - 2)
    feet[0], feet[-1] = on_edge(inner_a), on_edge(inner_b)
    out = []
    for j in range(count):
        (p, k0), (q, k1) = marks[j], marks[j + 1]
        base = [feet[j + 1]]
        if math.dist(feet[j], feet[j + 1]) > 1e-6:
            base.append(feet[j])
        outline = [p, *path[k0 + 1 : k1 + 1], q, *base]
        outline = [pt for idx, pt in enumerate(outline)
                   if idx == 0 or math.dist(pt, outline[idx - 1]) > 1e-6]  # fmt: skip
        if math.dist(outline[0], outline[-1]) < 1e-6:
            outline.pop()
        if _ring_area(outline) < 0:
            outline.reverse()
        out.append({"outline": [list(pt) for pt in outline],
                    "top_mm": landing["top_mm"] + (j + 1) * spec["riser_mm"],
                    "riser": [list(feet[j]), list(p)]})  # fmt: skip
    return out


def stair_parts(spec):
    """A stair element's parts (tetragon.models.Stair): each run's closed flight and each
    landing's slab, as plain records named after the stair (<id>_run_<n>_…,
    <id>_landing_<n>). The builder makes the stair's solid of them."""
    parts = []
    riser = spec["riser_mm"]
    for number, run in enumerate(spec["runs"], 1):
        if run.get("spiral"):
            parts += spiral_parts(spec, run, f"{spec['id']}_run_{number}")
            continue
        if run.get("sketch"):
            parts += sketch_parts(spec, run, f"{spec['id']}_run_{number}")
            continue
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
        if landing.get("winders"):
            for j, tread in enumerate(winder_treads(spec, number - 1)):
                parts.append({"kind": "slab", "id": f"{spec['id']}_winder_{number}_{j}",
                              "storey": spec["storey"], "outline": tread["outline"],
                              "base_mm": tread["top_mm"] - 40, "thickness_mm": 40.0,
                              "material": "Timber stair winder - design"})  # fmt: skip
            continue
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
    if spec["runs"][0].get("spiral"):
        return spiral_plan(spec, spec["runs"][0], cut_mm)
    if spec["runs"][0].get("sketch"):
        return sketched_plan(spec, cut_mm)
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
    for number, landing in enumerate(spec.get("landings", [])):
        ring = [tuple(p) for p in landing["outline"]] + [tuple(landing["outline"][0])]
        if landing.get("winders"):
            # A winder turn: its riser lines, each solid once its tread is below the cut.
            treads = winder_treads(spec, number)
            for tread in treads:
                riser = [tuple(p) for p in tread["riser"]]
                # As a run's: a riser line is solid where its tread's top is below the cut.
                (below if tread["top_mm"] <= cut_mm + 1e-6 else above).append(riser)
            (below if treads[0]["top_mm"] <= cut_mm + 1e-6 else above).append(ring)
            continue
        (below if landing["top_mm"] <= cut_mm + 1e-6 else above).append(ring)
    deduplicated = [p for i, p in enumerate(walk) if i == 0 or math.dist(p, walk[i - 1]) > 1e-6]
    return {
        "below": below,
        "above": above,
        "breaks": breaks,
        "walk": deduplicated,
        "up": deduplicated[0] if deduplicated else None,
    }


def spiral_plan(spec, run, cut_mm):
    """A spiral run's plan symbol (stair_plan's keys): its risers radial from the post to the
    outer circle, its outer edge and post (below the cut solid, above it dashed), a radial
    break where the cut crosses it, and the walk line round its walk circle up to the cut."""
    g = spiral_geometry(spec, run)
    r, base, count = spec["riser_mm"], run.get("base_mm", 0), run["risers"]
    cut = next((i for i in range(count) if base + (i + 1) * r > cut_mm + 1e-6), count)
    below, above, breaks = [], [], []

    def angle(i):
        return g["start"] + i * g["step"]

    def radial(a, inner=g["post"], outer=g["outer"]):
        c = g["centre"]
        return [(c[0] + inner * math.cos(a), c[1] + inner * math.sin(a)),
                (c[0] + outer * math.cos(a), c[1] + outer * math.sin(a))]  # fmt: skip

    for i in range(count + 1):
        (below if i <= cut else above).append(radial(angle(i)))
    for radius in (g["outer"], g["post"]):
        if cut:
            below.append(_arc(g["centre"], radius, angle(0), angle(cut)))
        if cut < count:
            above.append(_arc(g["centre"], radius, angle(cut), angle(count)))
    if cut < count and base <= cut_mm + 1e-6:
        middle = angle(cut) + g["step"] / 2
        breaks.append(radial(middle, g["post"] - 150, g["outer"] + 150))
    walk = _arc(g["centre"], g["walk"], angle(0), angle(cut if cut < count else count))
    return {"below": below, "above": above, "breaks": breaks, "walk": walk,
            "up": walk[0] if walk else None}  # fmt: skip


def spiral_outline(spec, run, first=0, last=None):
    """The plan outline a spiral run's treads `first` to `last` cover: the band between its
    post and outer circle (the whole circle once it turns round)."""
    g = spiral_geometry(spec, run)
    last = run["risers"] if last is None else last
    a0, a1 = g["start"] + first * g["step"], g["start"] + last * g["step"]
    if abs(a1 - a0) >= 2 * math.pi - 1e-9:
        return _arc(g["centre"], g["outer"], 0, 2 * math.pi)[:-1]
    ring = _arc(g["centre"], g["outer"], a0, a1) + _arc(g["centre"], g["post"], a1, a0)
    return ring if g["step"] > 0 else ring[::-1]


def stair_footprints(spec, cut_mm):
    """The plan outlines a plan cut `cut_mm` above a stair's storey draws as the stair going
    up from it: each run that starts below the cut (the one the cut crosses included, its part
    over the break dashed) and each landing under the cut, as closed lists of plan points. The
    stair from the level below lies under them there and is not drawn (stair_arrival)."""
    w, g = spec["width_mm"], spec["going_mm"]
    out = []
    for run in spec["runs"]:
        if run.get("base_mm", 0) > cut_mm + 1e-6:
            continue
        if run.get("spiral"):
            out.append(spiral_outline(spec, run))
            continue
        if run.get("sketch"):
            out.append(sketch_outline(run))
            continue
        angle = math.radians(run.get("rotation_deg", 0))
        c, s = math.cos(angle), math.sin(angle)
        ox, oy = run["origin"]
        length = run["risers"] * g
        out.append(
            [(ox + c * x - s * y, oy + s * x + c * y) for x, y in
             ((0, 0), (w, 0), (w, length), (0, length))]
        )  # fmt: skip
    for landing in spec.get("landings", []):
        if landing["top_mm"] <= cut_mm + 1e-6:
            out.append([tuple(p) for p in landing["outline"]])
    return out


def _on_edge(polygon, point, tolerance):
    """Whether `point` lies within `tolerance` of one of `polygon`'s edges."""
    for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = dx * dx + dy * dy
        t = 0 if not length else ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length
        t = min(1, max(0, t))
        if math.dist(point, (a[0] + t * dx, a[1] + t * dy)) <= tolerance:
            return True
    return False


def _within(polygon, point, tolerance=0.5):
    """Whether `point` lies inside `polygon` and not on its edges (within `tolerance`, mm)."""
    x, y = point
    inside = False
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside and not _on_edge(polygon, point, tolerance)


def _parts_above(spec, cut_mm):
    """The plan outlines of a stair's parts over a plan cut `cut_mm` above its storey: each
    run's part above the cut (from the riser it breaks at) and each landing above it."""
    w, g, r = spec["width_mm"], spec["going_mm"], spec["riser_mm"]
    out = []
    for run in spec["runs"]:
        base, count = run.get("base_mm", 0), run["risers"]
        cut = next((i for i in range(count) if base + (i + 1) * r > cut_mm + 1e-6), count)
        if cut == count:
            continue
        if run.get("spiral"):
            out.append(spiral_outline(spec, run, cut))
            continue
        if run.get("sketch"):
            out.append(sketch_outline(run, cut))
            continue
        angle = math.radians(run.get("rotation_deg", 0))
        c, s = math.cos(angle), math.sin(angle)
        ox, oy = run["origin"]
        out.append(
            [(ox + c * x - s * y, oy + s * x + c * y) for x, y in
             ((0, cut * g), (w, cut * g), (w, count * g), (0, count * g))]
        )  # fmt: skip
    for landing in spec.get("landings", []):
        if landing["top_mm"] > cut_mm + 1e-6:
            out.append([tuple(p) for p in landing["outline"]])
    return out


def _outside(lines, polygons, parts=None):
    """`lines` (polylines of plan points) without their stretches inside any of `polygons`,
    as 2-point segments. A stretch along an outline's edge stays, unless every one of `parts`
    (outlines) it bounds lies under an outline: a flight's side under the flight above it
    goes, a landing's edge beside that flight stays."""

    def hidden(part):
        middle = (sum(p[0] for p in part) / len(part), sum(p[1] for p in part) / len(part))
        return any(_within(polygon, middle) for polygon in polygons)

    def under(middle):
        if any(_within(polygon, middle) for polygon in polygons):
            return True
        if parts is None or not any(_on_edge(polygon, middle, 0.5) for polygon in polygons):
            return False
        owners = [part for part in parts if _within(part, middle) or _on_edge(part, middle, 0.5)]
        return bool(owners) and all(hidden(part) for part in owners)

    out = []
    for line in lines:
        for a, b in pairwise(line):
            dx, dy = b[0] - a[0], b[1] - a[1]
            cuts = {0.0, 1.0}
            for polygon in polygons:
                for p, q in zip(polygon, polygon[1:] + polygon[:1], strict=True):
                    ex, ey = q[0] - p[0], q[1] - p[1]
                    denominator = dx * ey - dy * ex
                    if abs(denominator) < 1e-12:
                        continue
                    t = ((p[0] - a[0]) * ey - (p[1] - a[1]) * ex) / denominator
                    u = ((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / denominator
                    if 0 < t < 1 and -1e-9 <= u <= 1 + 1e-9:
                        cuts.add(t)
            ts = sorted(cuts)
            for t0, t1 in pairwise(ts):
                middle = (a[0] + dx * (t0 + t1) / 2, a[1] + dy * (t0 + t1) / 2)
                if (t1 - t0) * math.hypot(dx, dy) > 1e-6 and not under(middle):
                    out.append([(a[0] + dx * t0, a[1] + dy * t0), (a[0] + dx * t1, a[1] + dy * t1)])
    return out


def stair_arrival(spec, cut_mm, hidden=()):
    """A stair's plan symbol on the level it climbs to, as Revit draws the stair below in that
    level's floor plan: the part above the lower plan's cut `cut_mm` (above the stair's storey)
    seen from above, as solid lines ("lines": treads, sides and landings), the break where that
    cut crosses it, and the walk line from the top riser down to the break, its arrow at the
    break and DN at its start. A stair the cut does not cross leaves nothing to draw.

    `hidden`: plan outlines on that level that lie over the stair (the flights and landings of
    the stair going up from it, stair_footprints). Nothing of it is drawn inside them, so it is
    not drawn twice, and its walk line stops at its last landing or flight end clear of them,
    not at the break of the flight going up. {"lines", "breaks", "walk", "down"}."""
    symbol = stair_plan(spec, cut_mm)
    if not symbol["breaks"]:
        return {"lines": [], "breaks": [], "walk": [], "down": None}
    up, whole = symbol["walk"], stair_plan(spec, math.inf)["walk"]
    # The walk up stops at the break: on the whole walk's next point, or between two of them.
    rest = whole[len(up) - 1 :]
    if math.dist(up[-1], rest[0]) > 1e-6:
        rest = [up[-1], *whole[len(up) - 1 :]]
    walk = rest[::-1]
    lines, breaks = symbol["above"], symbol["breaks"]
    if hidden:
        hidden = [list(polygon) for polygon in hidden]
        lines = _outside(lines, hidden, _parts_above(spec, cut_mm))
        breaks = [
            b for b in breaks
            if not any(_within(polygon, _middle(b)) for polygon in hidden)
        ]  # fmt: skip

        def clear(point):
            return not any(
                _within(polygon, point) or _on_edge(polygon, point, 0.5) for polygon in hidden
            )

        kept = [walk[0]] if clear(walk[0]) else []
        for a, b in pairwise(walk):
            if not kept or not (clear(b) and clear(_middle([a, b]))):
                break
            kept.append(b)
        if len(kept) < 2:  # its first stretch already goes under: drawn as far as it shows
            runs = _outside([walk], hidden)
            kept = list(runs[0]) if runs and math.dist(runs[0][0], walk[0]) < 1e-6 else []
        walk = kept
    return {"lines": lines, "breaks": breaks, "walk": walk, "down": walk[0] if walk else None}


def _middle(line):
    return ((line[0][0] + line[-1][0]) / 2, (line[0][1] + line[-1][1]) / 2)


def drawn_once(symbols, tolerance=0.5):
    """Stair symbols' lines with each stretch drawn once: `symbols`, [{role: polylines}], their
    roles "below" (solid), "break" and "above" (dashed). A landing's edge and the run that
    starts at it, or a stair from below seen under a dashed one, share lines; the solid line
    keeps a shared stretch, then the break, then the dashed one. The same list, each role's
    lines as 2-point segments (plan mm; `tolerance` the distance that counts as the same)."""
    drawn = []  # the segments kept so far, as (a, b)
    out = [dict(symbol) for symbol in symbols]
    for role in ("below", "break", "above"):
        for index, symbol in enumerate(symbols):
            if role not in symbol:
                continue
            if role == "break":  # a symbol, kept whole: only an exact repeat goes
                kept = []
                for line in symbol[role]:
                    if not any(
                        len(line) == len(other)
                        and all(
                            math.dist(p, q) <= tolerance for p, q in zip(line, other, strict=True)
                        )
                        for other in kept + [b for s in out[:index] for b in s.get("break", [])]
                    ):
                        kept.append(line)
                out[index][role] = kept
                continue
            kept = []
            for line in symbol[role]:
                for a, b in pairwise(line):
                    for piece in _uncovered(a, b, drawn, tolerance):
                        kept.append(piece)
                        drawn.append(tuple(piece))
            out[index][role] = kept
    return out


def _uncovered(a, b, drawn, tolerance):
    """The stretches of segment a-b no segment in `drawn` runs along (collinear, overlapping)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length <= tolerance:
        return []
    ux, uy = dx / length, dy / length
    covered = []
    for p, q in drawn:
        # Both ends on a-b's line: then the stretch between them covers it.
        if any(abs((r[0] - a[0]) * uy - (r[1] - a[1]) * ux) > tolerance for r in (p, q)):
            continue
        t0 = (p[0] - a[0]) * ux + (p[1] - a[1]) * uy
        t1 = (q[0] - a[0]) * ux + (q[1] - a[1]) * uy
        low, high = max(min(t0, t1), 0), min(max(t0, t1), length)
        if high - low > tolerance:
            covered.append((low, high))
    pieces, at = [], 0.0
    for low, high in sorted(covered):
        if low - at > tolerance:
            pieces.append((at, low))
        at = max(at, high)
    if length - at > tolerance:
        pieces.append((at, length))
    return [
        [(a[0] + ux * t0, a[1] + uy * t0), (a[0] + ux * t1, a[1] + uy * t1)] for t0, t1 in pieces
    ]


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
