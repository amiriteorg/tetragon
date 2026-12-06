"""FreeCAD tessellation for rendering. CAD solids remain the geometry authority."""

import json
import math


def line_meet(p, u, q, v):
    """Intersection of the 2D lines p + t u and q + s v."""
    t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / (u[0] * v[1] - u[1] * v[0])
    return (p[0] + u[0] * t, p[1] + u[1] * t)


def balcony_outline(spec):
    """Deck outline in balcony coordinates, rear-left round to rear-right; the rear edge closes it.

    Returns the points and one edge label per edge ("left", "front", "right").
    """
    w, p = spec["width_mm"], spec["projection_mm"]
    sl, sr = spec.get("left_splay_mm", 0), spec.get("right_splay_mm", 0)
    dl = spec.get("left_splay_depth_mm", 0) or p
    dr = spec.get("right_splay_depth_mm", 0) or p
    al, ar = spec.get("left_splay_start_mm", 0), spec.get("right_splay_start_mm", 0)
    left = (
        [(0, 0)]
        + ([(0, al)] if sl and al else [])
        + ([(-sl, dl)] if sl and dl < p else [])
        + [(-sl, p)]
    )
    right = (
        [(w + sr, p)]
        + ([(w + sr, dr)] if sr and dr < p else [])
        + ([(w, ar)] if sr and ar else [])
        + [(w, 0)]
    )
    labels = ["left"] * (len(left) - 1) + ["front"] + ["right"] * (len(right) - 1)
    return left + right, labels


def railing_segments(spec):
    """Railing runs (left, front, right) between the openings, in balcony coordinates.

    The railing follows the deck outline 20 mm inside its side and front edges, starting
    20 mm in front of the facade.
    """
    points, labels = balcony_outline(spec)
    lines = []
    for a, b in zip(points, points[1:], strict=False):
        length = math.dist(a, b)
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        lines.append(((a[0] + 20 * u[1], a[1] - 20 * u[0]), u))  # inward is to the right

    def meet(first, second):
        return line_meet(*first, *second)

    rear = ((0, 20), (1, 0))
    path = [meet(rear, lines[0])]
    path += [meet(a, b) for a, b in zip(lines, lines[1:], strict=False)]
    path.append(meet(lines[-1], rear))
    path = list(path)
    front = labels.index("front")
    for side, end, inner in (("left", front, front + 1), ("right", front + 1, front)):
        reach = spec.get(side + "_railing_reach_mm", 0)
        if reach and not spec.get(side + "_railing", True):
            # Carry the front run on past the deck edge to the wall that closes this side.
            (ex, ey), (ix, iy) = path[end], path[inner]
            length = math.dist(path[end], path[inner])
            path[end] = (ex + (ex - ix) / length * reach, ey + (ey - iy) / length * reach)
    segments = []
    for edge, a, b in zip(labels, path[:-1], path[1:], strict=True):
        if not spec.get(edge + "_railing", True):
            continue  # a wall closes this side
        length = math.dist(a, b)
        cursor = 0
        openings = sorted(
            (o for o in spec.get("railing_openings", []) if o["edge"] == edge),
            key=lambda o: o["offset_mm"],
        )
        for opening in openings + [{"offset_mm": length, "width_mm": 0}]:
            stop = opening["offset_mm"]
            if stop < cursor or stop + opening["width_mm"] > length + 1e-6:
                raise ValueError("Railing opening no longer fits the edited balcony")
            if 0 < stop - cursor < 80:
                raise ValueError("Edited balcony leaves a railing segment shorter than 80 mm")
            if stop - cursor > 1e-6:
                segments.append(
                    tuple(
                        tuple(a[i] + (b[i] - a[i]) * d / length for i in (0, 1))
                        for d in (cursor, stop)
                    )
                )
            cursor = stop + opening["width_mm"]
    return segments


def railing_members(spec):
    """A railing style's steel members (mm), as balcony_shape builds them.

    Flats are (width across the run, height); the baluster is (shape, along the run, across it).
    """
    style = spec.get("railing_style", "frederiksberg")
    continuous = spec.get("continuous_railing", False)
    square = spec.get("baluster_profile") == "square"
    if style == "norrebro":
        top = (60, 15)  # published: one 60 × 15 flat
    elif style == "osterbro":
        # None published. A continuous run ties the baluster tops with a 40 × 10 flat.
        top = (40, 10) if continuous else (40, 40)
    else:
        top = (50, 10)  # published: two 50 × 10 flats, the top one and the lower one
    if style == "frederiksberg":
        baluster = ("square", 16, 16) if square else ("round", 12, 12)
    else:
        baluster = ("flat", 30, 6)  # published 30 × 6
    return {
        "top": top,
        "bottom": (50, 10) if style in ("frederiksberg", "vesterbro") else None,
        "bottom_z": 0.0 if continuous else spec.get("bottom_rail_mm", 80.0),
        "baluster": baluster,
        "post": 0.0 if continuous else spec.get("post_mm", 40.0),
    }


# Tension rods: diameter, the rod axis' distance outside the frame's end face, and the lower
# pin's place on the end face (from the front edge, above the frame's underside).
ROD_MM, ROD_OFFSET_MM, ROD_PIN_MM = 20, 40, (50, 45)


def fixing_sides(spec):
    """The ends a rod or bracket can fix: railed and square (no splay); a wall closes the others."""
    if spec.get("mounting", "none") in ("none", "cantilever"):
        return []
    return [
        side
        for side in ("left", "right")
        if spec.get(side + "_railing", True) and not spec.get(side + "_splay_mm", 0)
    ]


def balcony_fixings(spec):
    """Rods with their lugs and wall plates, or brackets, per end, in balcony coordinates.

    Boxes are (x0, x1, y0, y1, z0, z1) in mm with z up from the deck; the facade is y = 0. A rod
    is its two pins and diameter; it is trimmed where it enters its lugs. A bracket's strut is
    its centre line, a 40 mm square section trimmed by its leg and the frame's underside.
    """
    w, p = spec["width_mm"], spec["projection_mm"]
    h, fw = spec.get("frame_height_mm", 160), spec.get("frame_width_mm", 70)
    method = spec.get("mounting", "none")
    rise = spec.get("tension_rod_rise_mm", 0) or (
        2400 if method == "long_tension_rod" else spec.get("railing_height_mm", 1100) - 150
    )
    result = []
    for side in fixing_sides(spec):

        def x(local, side=side):  # outward from the left end face; mirrored on the right
            return -local if side == "left" else w + local

        def box(a, b, y0, y1, z0, z1, x=x):
            return (min(x(a), x(b)), max(x(a), x(b)), y0, y1, z0, z1)

        if method.endswith("tension_rod"):
            o, r = ROD_OFFSET_MM, ROD_MM / 2
            result.append(
                {
                    "side": side,
                    "lug": box(0, o + r, p - 90, p - 10, -h + 10, -h + 80),
                    "wall_plate": box(o - 30, o + 30, 0, 15, rise - 130, rise + 70),
                    "wall_lug": box(o - r, o + r, 15, 60, rise - 30, rise + 30),
                    "rod": (
                        (x(o), p - ROD_PIN_MM[0], -h + ROD_PIN_MM[1]),
                        (x(o), 40, rise),
                        ROD_MM,
                    ),
                }
            )
        else:
            drop = round(0.6 * p)  # a strut about 31° to the horizontal
            centre = -fw / 2  # under the side member: inward from the end face
            result.append(
                {
                    "side": side,
                    "wall_plate": box(centre - 40, centre + 40, 0, 10, -h - drop - 60, -h),
                    "leg": box(centre - 20, centre + 20, 10, 50, -h - drop - 40, -h),
                    "strut": ((x(centre), 30, -h - drop - 20), (x(centre), p - 120, -h + 30), 40),
                }
            )
    return result


def screen_sides(spec):
    side = spec.get("screen_side", "none")
    return {"none": [], "both": ["left", "right"]}.get(side, [side])


def screen_panels(spec):
    """Privacy screens per side: the 10 mm glass box and its clamps, in balcony coordinates.

    The glass stands 10 mm clear of the outermost of frame, rails, handrail and rod on its side,
    from 10 mm off the facade to the front edge, and from the frame's underside to
    screen_height_mm above the deck. Two clamps hold it to the frame's end, two to the facade.
    """
    w, p = spec["width_mm"], spec["projection_mm"]
    h = spec.get("frame_height_mm", 160)
    top = spec.get("screen_height_mm", 1800)
    members = railing_members(spec)
    rods = {f["side"] for f in balcony_fixings(spec) if "rod" in f}
    panels = []
    for side in screen_sides(spec):
        # The railing's centre line is 20 mm inside the frame's end face.
        overhang = [
            0,
            members["top"][0] / 2 - 20,
            members["post"] / 2 - 20,
            spec.get("handrail_width_mm", 0) / 2 - 20,
        ]
        if members["bottom"]:
            overhang.append(members["bottom"][0] / 2 - 20)
        if side in rods:
            overhang.append(ROD_OFFSET_MM + ROD_MM / 2)
        inner = max(overhang) + 10

        def span(a, b, side=side):
            return (-b, -a) if side == "left" else (w + a, w + b)

        x0, x1 = span(inner, inner + 10)
        clamps = [
            (*span(0, inner), y - 20, y + 20, -h / 2 - 20, -h / 2 + 20) for y in (150, p - 200)
        ]
        clamps += [(x0, x1, 0, 10, z - 25, z + 25) for z in (0.3 * top, 0.8 * top)]
        panels.append({"side": side, "glass": (x0, x1, 10, p, -h, top), "clamps": clamps})
    return panels


def opening_parts(spec, count):
    """Indices of an opening's trailing solids: its external sill last, a head arch before it."""
    if spec["kind"] not in ("window", "door"):
        return None, None
    sill = count - 1 if spec.get("external_sill") else None
    arch = count - 1 - (sill is not None) if spec.get("head_arch") else None
    return sill, arch


def own_colour(spec, role):
    """Whether a solid of this role keeps its material's colour over the element's display
    colour: glass, deck boards and handrails, the soffit, and a concrete balcony's slab (the
    display colour is its railing's)."""
    return role in ("glass", "frosted", "deck", "soffit") or (
        spec["kind"] == "balcony" and role == "concrete"
    )


def material_role(spec, index, count):
    kind = spec["kind"]
    if kind == "dormer":
        from tetragon.dormers import part_record

        return material_role(*part_record(spec, index, count))
    material = spec.get("material", "").lower()
    if kind in ("window", "door"):
        sill, arch = opening_parts(spec, count)
        if index == sill:
            return (
                "brick" if "brick" in spec["external_sill"].get("material", "").lower() else "stone"
            )
        if index == arch:
            return "plaster" if "rendered" in spec["head_arch"]["material"].lower() else "brick"
        if index > 0 and (
            kind == "window"
            and (not spec.get("sash_mm") or index % 2 == 0)
            or kind == "door"
            and spec.get("door_type") == "glazed"
            and index % 2 == 0
        ):
            return "glass"
        return "joinery"
    if kind == "balcony":
        soffit = spec.get("soffit_mm", 0) > 0
        if soffit and index == count - 1:
            return "soffit"
        # Privacy screens are the last solids before the soffit.
        screens = len(screen_sides(spec))
        if count - soffit - screens <= index < count - soffit:
            return "frosted" if "frosted" in spec.get("screen_material", "").lower() else "glass"
        if spec.get("construction", "steel") == "concrete":
            if index == 0:
                return "concrete"  # the slab; the railing follows it
            boards = 0
        else:
            available = spec["projection_mm"] - 2 * spec["frame_width_mm"]
            boards = math.ceil(
                (available + spec["board_gap_mm"]) / (spec["board_mm"] + spec["board_gap_mm"])
            )
            # A UPE frame's fitted rear board follows the boards.
            if spec.get("frame_profile", "channel") == "upe160":
                boards += 1
        # Hardwood handrails follow the deck boards, one per railing run.
        if spec.get("handrail_width_mm", 0) > 0:
            boards += len(railing_segments(spec))
        return "deck" if 1 <= index <= boards else "metal"
    if kind == "cornice" and "brick" in material:
        return "brick"  # a brick band, e.g. a plinth cornice (sokkelgesims)
    if "plinth" in material or "concrete" in material:
        return "concrete"
    if "glass" in material:
        # Frosted (matteret) glass, e.g. a privacy screen: light passes, but it is not seen through.
        return "frosted" if "frosted" in material else "glass"
    if "rendered" in material or "plaster" in material:
        return "plaster"
    if "zinc" in material:
        return "zinc"
    if "slate" in material or ("tile" in material and kind in ("roof", "sweep")):
        return "tile"
    if kind == "wall" and ("rendered" in material or "plaster" in material):
        return "plaster"
    if kind == "wall":
        return "brick" if spec.get("role") == "exterior" else "plaster"
    if kind == "cornice":
        return "stone"
    if "masonry" in material:
        return "brick"
    if kind == "roof":
        return "tile"
    if "timber" in material or "wood" in material:
        return "deck"
    if kind == "gutter" or "zinc" in material:
        return "zinc"
    if "steel" in material:
        return "metal"
    return "plaster" if kind == "slab" else "stone"


def stik_mesh(solid, spec, host, elevation):
    """A brick head arch's (stik's) tessellation, with metre UVs that follow its bricks on end.

    u runs along the arch, one STIK_PITCH_MM per brick, so its radial joints lie at whole
    multiples of that pitch (see `head_arch_bricks`); v runs across it: radially on its front
    and back, into the wall on its intrados and extrados. An end cut keeps to its end brick.
    Each face is tessellated on its own, since faces meeting at an edge differ in UV there.
    """
    from tetragon.opening_layout import STIK_PITCH_MM, head_arch_bricks, head_arch_geometry

    shape, bricks = head_arch_geometry(spec), head_arch_bricks(spec)
    length = math.dist(host["start"], host["end"])
    ux, uy = ((host["end"][i] - host["start"][i]) / length for i in range(2))
    (sx, sy), base, pitch = host["start"], elevation + host["base_mm"], STIK_PITCH_MM / 1000

    def local(p):
        return (p.x - sx) * ux + (p.y - sy) * uy, (p.y - sy) * ux - (p.x - sx) * uy, p.z - base

    def radial(x, z):
        """The unit radial direction at a wall-local point, and its mm from the intrados."""
        if shape["centre"] is None:
            return (0, 1), z - shape["bounds"][2]
        cx, cz = shape["centre"]
        r = math.hypot(x - cx, z - cz)
        return ((x - cx) / r, (z - cz) / r), r - shape["radii"][0]

    vertices, triangles, uv = [], [], []
    for face in solid.Faces:
        points, facets = face.tessellate(0.5)
        u0, u1, v0, v1 = face.ParameterRange
        n = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        x, _, z = local(face.valueAt((u0 + u1) / 2, (v0 + v1) / 2))
        (rx, rz), _ = radial(x, z)
        nx, nz = n.x * ux + n.y * uy, n.z
        facing = abs(n.y * ux - n.x * uy), abs(nx * rx + nz * rz), abs(nz * rx - nx * rz)
        kind = facing.index(max(facing))  # front or back, intrados or extrados, an end cut
        offset = len(vertices)
        for p in points:
            x, y, z = local(p)
            along, across = bricks["along"](x, z), radial(x, z)[1]
            if kind == 2:
                along = min(max(along, 0.5), bricks["count"] - 0.5)
            uv.append([along * pitch, (y if kind == 1 else across) / 1000])
        vertices.extend(points)
        triangles.extend([[offset + i for i in f] for f in facets])
    return vertices, triangles, uv


def export_mesh(objects, project, path):
    from tetragon.dormers import part_record
    from tetragon.opening_layout import STIK_PITCH_MM

    specs = {e["id"]: e for e in project["elements"]}
    levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
    meshes = []
    triangles = 0
    for spec in project["elements"]:
        groups = {}
        solids = objects[spec["id"]].Shape.Solids
        for index, solid in enumerate(solids):
            role = material_role(spec, index, len(solids))
            # A sill or head arch takes its own colour, never the opening's; a dormer's roof
            # and window theirs, never its cladding's.
            sill, arch = opening_parts(spec, len(solids))
            own = spec if spec["kind"] != "dormer" else part_record(spec, index, len(solids))[0]
            color = (
                spec["external_sill"].get("display_color")
                if index == sill
                else spec["head_arch"].get("display_color")
                if index == arch
                else own.get("display_color")
                if not own_colour(own, role) and not (own.get("external_sill") and role == "stone")
                else None
            )
            # A brick head arch is its own mesh, with UVs for its radial joints (stik_mesh).
            stik = index == arch and role == "brick"
            group = groups.setdefault((role, color, stik), {"vertices": [], "triangles": []})
            if stik:
                vertices, faces, uv = stik_mesh(
                    solid, spec, specs[spec["host"]], levels[spec["storey"]]
                )
                group.setdefault("uv", []).extend(uv)
            else:
                vertices, faces = solid.tessellate(0.5)
            offset = len(group["vertices"])
            group["vertices"].extend([[v.x / 1000, v.y / 1000, v.z / 1000] for v in vertices])
            group["triangles"].extend([[offset + i for i in f] for f in faces])
            triangles += len(faces)
            if triangles > 5_000_000:
                raise ValueError("Render mesh exceeds five million triangles")
        for (role, color, stik), geometry in groups.items():
            entry = {"element_id": spec["id"], "role": role, **geometry}
            if color:
                entry["display_color"] = color
            if stik:
                # The worker's stik texture: joints across u at whole multiples of this.
                entry["joint_pitch_m"] = STIK_PITCH_MM / 1000
            meshes.append(entry)
    payload = {
        "schema_version": 1,
        "units": "m",
        "project_id": project["id"],
        "project_revision": project["revision"],
        "meshes": meshes,
        "balconies": [
            {
                "id": e["id"],
                "origin_m": [v / 1000 for v in e["origin"]],
                "rotation_deg": e["rotation_deg"],
                "width_m": e["width_mm"] / 1000,
                "projection_m": e["projection_mm"] / 1000,
                "deck_elevation_m": (
                    next(s["elevation_mm"] for s in project["storeys"] if s["id"] == e["storey"])
                    + e["base_mm"]
                )
                / 1000,
                "railing_height_m": e["railing_height_mm"] / 1000,
            }
            for e in project["elements"]
            if e["kind"] == "balcony"
        ],
        "tessellation_mm": 0.5,
    }
    path.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False))
    return {
        "elements": len(objects),
        "meshes": len(meshes),
        "triangles": triangles,
        "units": "m",
        "tessellation_mm": 0.5,
    }
