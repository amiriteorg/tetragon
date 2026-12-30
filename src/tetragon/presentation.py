"""Vector material illustrations derived from native faces, shared by PDF and TechDraw.

Colours and coursing are presentation choices, not physical product specifications.
Opaque faces are painted from back to front, and two planar faces that cross are cut where they
cross; crossing curved surfaces and longer cycles need explicit detailing.
"""

import html
import itertools
import math
from collections import Counter

from tetragon.wall_arcs import host_for

# Light galvanised zinc, the presentation default for gutters, downpipes and zinc cladding.
ZINC = "#a8aeb1"
# Frosted (matteret) glass, e.g. a privacy screen: a light panel that hides what stands behind it.
FROSTED = "#d8e8f4"  # white with a light-blue tint (user, 2026-11-19)
# Illustrative course height and unit length (mm), and the most cells a face is drawn with
# before surface_pattern coarsens its courses.
COURSES = {"masonry": (75, 240), "tile": (330, 210)}
BOARD_MM = 145  # timber cladding's boards, upright
PATTERN_CELLS = 12000


def timber_clad(material):
    """Whether a wall's material is timber boards: "Vertical timber cladding", "Træbeklædning"."""
    material = material.lower()
    return any(m in material for m in ("timber", "wood", "træ")) and any(
        m in material for m in ("clad", "board", "beklæd", "brædde")
    )


def shade(color, factor):
    values = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{min(255, max(0, round(v * factor))):02x}" for v in values)


def inside(rings, point):
    x, y = point
    hit = False
    for ring in rings:
        for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
            if (a[1] > y) != (b[1] > y):
                cross = a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                if x < cross:
                    hit = not hit
    return hit


def clip_segment(rings, a, b):
    """Clip a straight segment to even-odd polygons, preserving every opening."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    cuts = [0.0, 1.0]
    for ring in rings:
        for p, q in zip(ring, ring[1:] + ring[:1], strict=True):
            ex, ey = q[0] - p[0], q[1] - p[1]
            det = dx * ey - dy * ex
            if abs(det) < 1e-10:
                continue
            px, py = p[0] - a[0], p[1] - a[1]
            t, u = (px * ey - py * ex) / det, (px * dy - py * dx) / det
            if 0 < t < 1 and -1e-9 <= u <= 1 + 1e-9:
                cuts.append(t)
    cuts = sorted(set(round(t, 12) for t in cuts))
    result = []
    for lo, hi in zip(cuts, cuts[1:], strict=False):
        if hi - lo < 1e-10 or not inside(
            rings, (a[0] + dx * (lo + hi) / 2, a[1] + dy * (lo + hi) / 2)
        ):
            continue
        result.append(tuple((round(a[0] + dx * t, 8), round(a[1] + dy * t, 8)) for t in (lo, hi)))
    return result


def surface_pattern(rings, mode):
    """Illustrative staggered brick/tile courses, or upright boards' joints, in a face's
    model-space coordinates."""
    xmin = min(p[0] for ring in rings for p in ring)
    xmax = max(p[0] for ring in rings for p in ring)
    ymin = min(p[1] for ring in rings for p in ring)
    ymax = max(p[1] for ring in rings for p in ring)
    if mode == "boards":
        return [
            segment
            for col in range(math.ceil(xmin / BOARD_MM), math.floor(xmax / BOARD_MM) + 1)
            for segment in clip_segment(
                rings, (col * BOARD_MM, ymin - 1), (col * BOARD_MM, ymax + 1)
            )
        ]
    course, length = COURSES[mode]
    # Keep architectural overviews bounded; this is a graphic pattern, not model geometry.
    area = max(0, (xmax - xmin) * (ymax - ymin))
    factor = max(1, math.ceil(math.sqrt(area / (course * length * PATTERN_CELLS))))
    course, length = course * factor, length * factor
    result = []
    for row in range(math.floor(ymin / course), math.ceil(ymax / course) + 1):
        y = row * course
        result.extend(clip_segment(rings, (xmin - 1, y), (xmax + 1, y)))
        offset = (row % 2) * length / 2 if mode == "masonry" else 0
        for col in range(
            math.floor((xmin - offset) / length), math.ceil((xmax - offset) / length) + 1
        ):
            x = col * length + offset
            result.extend(clip_segment(rings, (x, y), (x, y + course)))
    return result


def stik_joints(spec, host, points, normal):
    """A head arch's (stik's) joints, for the face of its band that model `points` outline.

    Only the band's front face, the one along the host wall's exterior normal (local -y), has
    them; for its soffit, ends and back this is None. Otherwise it returns the wall's local
    frame, as a model-space origin and x axis, and `head_arch_bricks`'s joints in it (x along
    the wall, z up from its base). Specs carry no storey elevations, so the base is read off
    the face: its highest point lies on the extrados, or on a flat arch's top.
    """
    from tetragon.opening_layout import head_arch_bricks, head_arch_geometry

    length = math.dist(host["start"], host["end"])
    ux, uy = ((host["end"][i] - host["start"][i]) / length for i in range(2))
    if normal[0] * uy - normal[1] * ux < 1 - 1e-6:
        return None
    sx, sy = host["start"]
    top = max(points, key=lambda p: p[2])
    shape = head_arch_geometry(spec)
    if shape["centre"] is None:
        base = top[2] - shape["bounds"][3]
    else:
        (cx, cz), (_, outer) = shape["centre"], shape["radii"]
        x = (top[0] - sx) * ux + (top[1] - sy) * uy
        base = top[2] - cz - math.sqrt(max(0, outer * outer - (x - cx) ** 2))
    return (sx, sy, base), (ux, uy, 0), head_arch_bricks(spec)["joints"]


def _solid_material(spec, index, count, style):
    kind = spec["kind"]
    if kind == "wall" and "plinth" in spec.get("material", "").lower():
        return "#b0aca0", None
    if kind in ("window", "door"):
        from tetragon.render_mesh import opening_parts

        sill, arch = opening_parts(spec, count)
        if index in (sill, arch):
            part = spec["external_sill"] if index == sill else spec["head_arch"]
            material = part.get("material", "").lower()
            brick = index == arch and "rendered" not in material or "brick" in material
            own = (
                part.get("display_color")
                if style.get("element_wall_colors", True) or not brick
                else None
            )
            return (
                own or (style["wall_color"] if index == arch or brick else "#8d8c80"),
                # A brick arch's bricks stand on end: radial joints, not courses (stik_joints).
                ("stik" if index == arch else "masonry") if brick else None,
            )
        glass = index > 0 and (
            kind == "window"
            and (not spec.get("sash_mm") or index % 2 == 0)
            or kind == "door"
            and spec.get("door_type") == "glazed"
            and index % 2 == 0
        )
        return (style["glass_color"], "glass") if glass else (style["joinery_color"], None)
    if kind == "wall" or (kind == "sweep" and "masonry" in spec.get("material", "").lower()):
        return style["wall_color"], "masonry"
    if kind == "roof":
        return style["roof_color"], "tile"
    return {
        "cornice": ("#dcd7c7", None),
        "gutter": (ZINC, None),
        "slab": ("#b8b6ac", None),
        "balcony": ("#66685b", None),
    }.get(kind, ("#77796d", None))


def part_spec(obj, spec, solid, levels=None):
    """The record a solid of `obj` takes its colour from: a stacked wall's solid, the part it
    lies in (tetragon.stacked_walls), its material and colour; any other, the element's."""
    if spec["kind"] != "wall" or not spec.get("stack"):
        return spec
    from tetragon.stacked_walls import part_at, part_record

    base = getattr(obj, "StoreyElevation", None)
    if base is not None:
        elevation = base.Value
    else:
        elevation = (levels or {}).get(spec.get("storey"), 0.0)
    return part_record(
        spec, part_at(spec, solid.BoundBox.Center.z - (elevation + spec.get("base_mm", 0)))
    )


def solid_material(spec, index, count, style, host=None):
    """A solid's colour and pattern in a presentation drawing. `host`: a curtain system's form."""
    from tetragon.render_mesh import material_role, opening_parts

    if spec["kind"] == "dormer":
        from tetragon.dormers import part_record

        return solid_material(*part_record(spec, index, count), style)

    sill, arch = opening_parts(spec, count)
    # A plain sill keeps its established path below; a brick or coloured one, and an arch, not.
    own = index == sill and (
        spec["external_sill"].get("material") or spec["external_sill"].get("display_color")
    )
    if index == arch or own:
        return _solid_material(spec, index, count, style)
    role = material_role(spec, index, count, host)
    if role == "soffit":
        return "#ffffff", None
    if role == "concrete" and spec["kind"] == "balcony":
        return _solid_material({"kind": "slab"}, 0, 1, style)  # the slab, as a floor slab
    if role == "deck":
        return "#998369", None
    if role == "glass":
        return style["glass_color"], "glass"
    if role == "frosted":
        return FROSTED, None
    color, pattern = _solid_material(spec, index, count, style)
    material = spec.get("material", "").lower()
    if "slate" in material or ("tile" in material and spec["kind"] in ("roof", "sweep")):
        color, pattern = style["roof_color"], "tile"
    elif "zinc" in material:
        color, pattern = ZINC, None
    elif "render" in material or "plaster" in material:
        pattern = None
    elif pattern == "masonry" and timber_clad(material):
        pattern = "boards"
    # A drawing may keep its own brick over the elements' colours (a render tint): element_wall_colors.
    own_brick = pattern == "masonry" and not style.get("element_wall_colors", True)
    if spec.get("display_color") and pattern != "glass" and not own_brick:
        if not (spec.get("external_sill") and index == count - 1):
            color = spec["display_color"]
    return color, pattern


def facing_normal(face, toward):
    """A normal of the face toward the viewer, or None when no part of it faces the viewer."""
    import Part

    u0, u1, v0, v1 = face.ParameterRange
    normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    if normal.dot(toward) > 1e-5 or isinstance(face.Surface, Part.Plane):
        return normal if normal.dot(toward) > 1e-5 else None
    # A round baluster or pipe seen side-on faces away at its parameter centre; sample around it.
    best = max(
        (
            face.normalAt(u0 + (u1 - u0) * (i + 0.5) / 8, v0 + (v1 - v0) * (j + 0.5) / 3)
            for i in range(8)
            for j in range(3)
        ),
        key=lambda n: n.dot(toward),
    )
    return best if best.dot(toward) > 1e-5 else None


def mounted(id, spec):
    """Elements hung on a facade: gutters, downpipes and balconies."""
    return (
        spec["kind"] in ("gutter", "balcony")
        or id.startswith("drain_")  # rainwater.downpipe_details
        or "downpipe" in spec.get("material", "").lower()
    )


def raise_mounted(faces, specs, toward, samples):
    """Draw facade-mounted elements after the wall surfaces they stand in front of.

    Faces are painted by their nearest point. An oblique facade's nearest end can lie in front
    of a pipe or balcony mounted near its far end, which hid the pipe below its gooseneck and
    part of the balcony railing. Each mounted element is shifted as a whole, keeping its own
    face order, until its lowest face paints just after the last-painted wall face that one of
    its sample points stands in front of. A balcony is never shifted past a face of another
    solid element that stands in front of it (e.g. the concrete bottom encasing its fixing
    carrier); see-through screens do not count.
    """
    from tetragon.freecad_native import vector

    side = toward.cross(vector((0, 0, 1)) if abs(toward.z) < 0.9 else vector((1, 0, 0)))
    side.normalize()
    up = side.cross(toward)

    def box(points):
        a = [p.dot(side) for p in points]
        b = [p.dot(up) for p in points]
        return min(a), max(a), min(b), max(b)

    # Free-standing glass (screens) is drawn see-through, so it never caps a balcony's raise.
    planes = [
        (f[0], f[2][0][0], f[5], box([p for ring in f[2] for p in ring]), f[1])
        for f in faces
        if f[6] and not (f[4] == "glass" and specs[f[1]]["kind"] not in ("window", "door"))
    ]
    low, high = {}, {}
    for f in faces:
        low[f[1]] = min(low.get(f[1], math.inf), f[0])
        high[f[1]] = max(high.get(f[1], -math.inf), f[0])
    shift = {}
    for id, points in samples.items():
        a0, a1, b0, b1 = box(points)
        coords = [(p, p.dot(side), p.dot(up)) for p in points]
        balcony = specs[id]["kind"] == "balcony"
        target, cap = -math.inf, math.inf
        for key, origin, normal, (p0, p1, q0, q1), other in planes:
            if other == id or key <= low[id] or p1 < a0 or p0 > a1 or q1 < b0 or q0 > b1:
                continue
            wall = specs[other]["kind"] == "wall"
            if not (wall and key > target) and not (balcony and key < cap):
                continue
            # How far each covered point stands in front of the plane, along the view.
            ahead = [
                (point - origin).dot(normal) / normal.dot(toward)
                for point, a, b in coords
                if p0 <= a <= p1 and q0 <= b <= q1
            ]
            if wall and any(d > 1 for d in ahead):
                target = max(target, key + 1e-3)
            elif balcony and any(d < -1 for d in ahead):
                cap = min(cap, key - 1e-3)
        if target > low[id]:
            shift[id] = max(0, min(target - low[id], cap - high[id]))
    return [(f[0] + shift.get(f[1], 0), *f[1:]) for f in faces]


def splittable(face):
    """Whether a face's pieces, cut apart, draw exactly what the whole face draws.

    A plain planar fill does. So do brick and tile courses, which surface_pattern anchors in
    model coordinates, on a face too small for it to coarsen them; a piece of a larger face could
    come out at another scale (its COURSES × PATTERN_CELLS bound, here on the face's
    bounding diagonal, which bounds any in-plane extent). Glass keeps all its edges stroked, so a
    cut would show, and a head arch's joints are placed from its face's own highest point.
    """
    _, _, rings, _, material, _, planar = face
    if not planar or material not in (None, "boards", *COURSES):
        return False
    if material not in COURSES:
        return True
    course, length = COURSES[material]
    points = [p for ring in rings for p in ring]
    low, high = ([bound(p[k] for p in points) for k in range(3)] for bound in (min, max))
    return math.dist(low, high) ** 2 <= course * length * PATTERN_CELLS


def cut_rings(rings, point, normal, axis):
    """A planar face's even-odd rings cut by the plane through `point` with `normal`.

    Returns the rings in front of the plane and those behind it, or None when the plane leaves
    the face whole. `axis` is the face's own normal. Each side keeps its parts of the edges and
    is closed along the cut line by the stretches of that line inside the face, which pair off
    consecutive crossings along it as the even-odd rule does, so a concave face or one with
    openings falls into clean pieces with no doubled edge. Points on the plane count as in front.
    """
    crossings, chains, whole = [], ([], []), ([], [])
    for ring in rings:
        offsets = [(p - point).dot(normal) for p in ring]
        sides = [int(d < 0) for d in offsets]
        n = len(ring)
        edges = [i for i in range(n) if sides[i] != sides[(i + 1) % n]]
        if not edges:
            whole[sides[0]].append(ring)
            continue
        first = len(crossings)
        for i in edges:
            a, b = ring[i], ring[(i + 1) % n]
            crossings.append(a + (b - a) * (offsets[i] / (offsets[i] - offsets[(i + 1) % n])))
        # Between two crossings the vertices all lie on one side: a chain from one to the next.
        for k, i in enumerate(edges):
            j = edges[(k + 1) % len(edges)]
            run = [ring[m % n] for m in range(i + 1, j + 1 if j > i else j + n + 1)]
            chains[sides[(i + 1) % n]].append((first + k, run, first + (k + 1) % len(edges)))
    line = axis.cross(normal)
    along = sorted(range(len(crossings)), key=lambda k: crossings[k].dot(line))
    partner = {}
    for a, b in zip(along[::2], along[1::2], strict=True):
        partner[a], partner[b] = b, a
    halves = []
    for side in (0, 1):
        # Every crossing ends one chain of each side, so chains and stretches close in loops.
        owner = {node: c for c, (start, _, end) in enumerate(chains[side]) for node in (start, end)}
        used, result = set(), list(whole[side])
        for first in range(len(chains[side])):
            ring, c, node = [], first, chains[side][first][0]
            while c not in used:
                used.add(c)
                start, run, end = chains[side][c]
                if node != start:
                    start, run, end = end, run[::-1], start
                ring += [crossings[start], *run, crossings[end]]
                node = partner[end]
                c = owner[node]
            ring = [p for k, p in enumerate(ring) if (p - ring[k - 1]).Length > 1e-6]
            area = sum(p.cross(q).dot(axis) for p, q in zip(ring, ring[1:] + ring[:1], strict=True))
            if len(ring) > 2 and abs(area) > 2:  # twice the area: over 1 mm²
                result.append(ring)
        if not result:
            return None
        halves.append(result)
    return halves


def depth_order(faces, clear, curved, toward, paper, density=4.0):
    """Painter order from what actually hides what, with the nearest-point key as tie-break.

    Sorting by each face's nearest point alone let a roof slope, whose eave overhang stands
    proud of a corner gable, paint over the gable although the gable is in front of the
    rest of the slope. Every face is rasterised at `density` pixels per paper mm with its depth
    along the view: its plane for planar faces, its tessellation for a curved face of some
    depth. Where a face is hidden at a pixel by the front-most opaque face there, it must paint
    first. Free-standing clear glass hides nothing and paints over what stands behind it. The
    constraints are sorted topologically, the old key deciding between free faces, so faces
    whose order is consistent with the key keep their old order.

    Two planar faces that each hide part of the other (interpenetration: a street slope
    through its north gable, dormer roofs through the main slopes) have no painter order.
    Where each hides at least a square millimetre of paper of the other, the one covering fewer
    pixels is cut where their planes cross, if `splittable`, else the other; each piece then
    lies wholly in front of or behind the other face, and the pieces are ordered as faces of
    their own, until no such pair is left or 64 cuts are made. In the case builds every crossing
    of roofs, gables and dormers hides 21 px or more each way; pairs hiding 10 px or fewer are
    rasterisation along a shared edge or slivers under an outline. For those, for curved faces
    and for faces that may not be cut, the larger hidden area wins; a longer cycle is broken at
    the face with the least hidden area still unpainted. A face too thin to cover a pixel centre
    (rustication joints, 2 mm proud and 4 mm tall, are a tenth of a pixel at 1:150) is
    sampled every half pixel along its outline instead, at its own depth, and paints after the
    front-most faces it lies in front of there: left to the key, such a joint painted before a
    wall that was still waiting on a face it hides. Returns the faces, with any pieces in place
    of the faces cut, and the order to paint them in.
    """
    import heapq

    import numpy as np

    count = len(faces)
    rings = [[np.array([paper((p.x, p.y, p.z)) for p in ring]) for ring in f[2]] for f in faces]
    depths = [np.array([p.dot(toward) for ring in f[2] for p in ring]) for f in faces]
    points = np.vstack([ring for face in rings for ring in face])
    origin = points.min(axis=0) - 1
    width, height = np.ceil((points.max(axis=0) - origin + 1) * density).astype(int)
    # mm along the view under which two depths count as equal, so that touching and coplanar
    # faces add no constraint: a tessellated or fitted curved face is good to about a
    # millimetre. Two planes are exact, but models carry millimetre trims (neck walls can
    # stand a millimetre or two through valley roofs), while modelled relief starts at
    # 2 mm: 2 mm everywhere let rustication joints, exactly 2 mm proud, go under the
    # wall wherever they covered a pixel centre; 0.5 mm drew trims over the roof.
    tolerance, exact_tolerance = 2.0, 1.5

    def plane_cover(index):
        outline = [(ring - origin) * density for ring in rings[index]]
        a = np.vstack(outline)
        b = np.vstack([np.roll(ring, -1, axis=0) for ring in outline])
        c0, r0 = np.maximum(np.floor(a.min(axis=0)).astype(int), 0)
        c1, r1 = np.minimum(np.ceil(a.max(axis=0)).astype(int), (width, height))
        if c1 <= c0 or r1 <= r0:
            return None
        # Even-odd scanline fill at pixel centres: crossings toggle the inside parity.
        ys = np.arange(r0, r1) + 0.5
        rows, edges = np.nonzero((a[:, 1] > ys[:, None]) != (b[:, 1] > ys[:, None]))
        y = ys[rows]
        x = a[edges, 0] + (y - a[edges, 1]) * (b[edges, 0] - a[edges, 0]) / (
            b[edges, 1] - a[edges, 1]
        )
        grid = np.zeros((r1 - r0, c1 - c0 + 1), np.int32)
        np.add.at(grid, (rows, np.clip(np.floor(x - 0.5).astype(int) + 1, c0, c1) - c0), 1)
        rr, cc = np.nonzero(np.cumsum(grid, axis=1)[:, :-1] & 1)
        if not len(rr):
            return None
        rr, cc = rr + r0, cc + c0
        depth = depths[index]
        fit = np.linalg.lstsq(np.column_stack((a, np.ones(len(a)))), depth, rcond=None)[0]
        if curved[index] is None:
            fits[index] = fit, depth.min(), depth.max()
        z = np.clip(fit[0] * (cc + 0.5) + fit[1] * (rr + 0.5) + fit[2], depth.min(), depth.max())
        return rr * width + cc, z

    def mesh_cover(index):
        vertices, triangles = curved[index].tessellate(1.0)
        xy = (np.array([paper((v.x, v.y, v.z)) for v in vertices]) - origin) * density
        zs = np.array([v.dot(toward) for v in vertices])
        found, values = [], []
        for tri in triangles:
            covered = triangle_pixels(
                np.column_stack((xy[list(tri)], zs[list(tri)])), width, height
            )
            if covered is None:
                continue
            (rows, cols), weights, inside = covered
            r, c = np.nonzero(inside)
            found.append((r + rows.start) * width + c + cols.start)
            values.append(sum(w[inside] * zs[v] for w, v in zip(weights, tri, strict=True)))
        found, values = np.concatenate(found or [[]]).astype(int), np.concatenate(values or [[]])
        if not len(found):
            return None
        order = np.argsort(found, kind="stable")
        found, values = found[order], values[order]
        starts = np.flatnonzero(np.r_[True, found[1:] != found[:-1]])
        return found[starts], np.maximum.reduceat(values, starts)

    fits = [None] * count
    covers = [
        mesh_cover(i) if curved[i] is not None and np.ptp(depths[i]) > 20 else plane_cover(i)
        for i in range(count)
    ]

    def occlusion():
        """Hidden pixels per (hidden, hiding) pair, and the front-most face and its depth."""
        front = np.full(width * height, -np.inf)
        top = np.full(width * height, -1, dtype=np.int64)
        for i, cover in enumerate(covers):
            if cover is not None and not clear[i]:
                found, z = cover
                nearer = z > front[found]
                front[found[nearer]], top[found[nearer]] = z[nearer], i
        hidden = {}
        exact = np.array([fit is not None for fit in fits] + [False])
        for i, cover in enumerate(covers):
            if cover is None:
                continue
            found, z = cover
            owner, nearest = top[found], front[found]
            # Owner -1 (no face there) reads the trailing False.
            slack = np.where(exact[owner] & exact[i], exact_tolerance, tolerance)
            pairs = [((owner >= 0) & (owner != i) & (nearest > z + slack), False)]
            if clear[i]:
                pairs.append(((owner >= 0) & (z > nearest + slack), True))
            for mask, ahead in pairs:
                for other, pixels in zip(*np.unique(owner[mask], return_counts=True), strict=True):
                    edge = (int(other), i) if ahead else (i, int(other))
                    hidden[edge] = hidden.get(edge, 0) + int(pixels)
        return hidden, front, top

    def thin(hidden, front, top):
        """Order each face too thin to cover a pixel centre after the faces it stands in front of,
        and give one mostly behind a face a key just under that face's. Returns the keys."""
        keys = [f[0] for f in faces]
        for i, cover in enumerate(covers):
            if cover is not None:
                continue
            xy, z = [], []
            for ring, outline in zip(rings[i], faces[i][2], strict=True):
                a = (ring - origin) * density
                da = np.array([p.dot(toward) for p in outline])
                b, db = np.roll(a, -1, axis=0), np.roll(da, -1)
                steps = np.maximum(np.ceil(2 * np.hypot(*(b - a).T)).astype(int), 1)
                edge = np.repeat(np.arange(len(a)), steps)
                t = (np.arange(steps.sum()) - np.repeat(np.cumsum(steps) - steps, steps)) / steps[
                    edge
                ]
                xy.append(a[edge] + (b[edge] - a[edge]) * t[:, None])
                z.append(da[edge] + (db[edge] - da[edge]) * t)
            xy, z = np.vstack(xy), np.concatenate(z)
            cells = np.clip(np.floor(xy).astype(int), 1, (width - 2, height - 2))
            found = cells[:, 1] * width + cells[:, 0]
            # The front-most faces at each sample's pixel and its four neighbours: a sliver lying
            # in front of one paints after it. It is never moved before a face: that face would
            # then wait on it, and every face waiting on that one would shift with it.
            near = np.stack([top[found + step] for step in (0, -1, 1, -width, width)])
            inner = (near == near[0]).all(axis=0)
            for other in np.unique(near[near >= 0]):
                other = int(other)
                if fits[other] is None:
                    # A curved face's depth comes from its tessellation, to within ~1 mm.
                    mask = near[0] == other
                    nearest, slack = front[found[mask]], tolerance
                else:
                    # A plane's depth at each sample itself: the pixel centre can be a whole
                    # pixel's worth of depth away on a face seen obliquely.
                    mask = (near == other).any(axis=0)
                    fit, low, high = fits[other]
                    nearest = np.clip(xy[mask] @ fit[:2] + fit[2], low, high)
                    slack = exact_tolerance
                ahead = int(np.sum(z[mask] > nearest + slack))
                # Only where the sliver lies in front of that face more than behind it: one
                # face has one paint position, and an eave gutter, running 13 m behind its
                # gable but out past the gable's corner at one end, painted over the gable.
                # Behind counts only well inside the face, at a pixel it covers with its four
                # neighbours: a sill's back edge lies in the window opening, within a fraction of
                # a pixel of the wall's edge, behind the wall's plane but not behind the wall.
                own = ((near[0] == other) & inner)[mask]
                behind = int(np.sum((z[mask] < nearest - slack) & own))
                if ahead > behind:
                    hidden[(other, i)] = hidden.get((other, i), 0) + ahead
                elif behind:
                    # Mostly hidden by it: paint first when both are free. A constraint would
                    # make that face wait on the sliver, shifting every face waiting on it.
                    keys[i] = min(keys[i], keys[other] - 1e-3)
        return keys

    def cut(i, j):
        """Face i as its pieces in front of and behind face j's plane, or None."""
        face = faces[i]
        if not splittable(face) or curved[j] is not None:
            return None
        halves = cut_rings(face[2], faces[j][2][0][0], faces[j][5], face[5])
        nearest = max(p.dot(toward) for ring in face[2] for p in ring)
        # A piece keeps its parent's key offset (raise_mounted's shift) from its nearest point.
        return halves and [
            (face[0] - nearest + max(p.dot(toward) for r in half for p in r), face[1], half)
            + face[3:]
            for half in halves
        ]

    faces, clear, curved = list(faces), list(clear), list(curved)
    (hidden, front, top), kept, cuts = occlusion(), set(), 0
    while cuts < 64:
        mutual = sorted(
            ((min(pixels, hidden.get((b, a), 0)), a, b) for (a, b), pixels in hidden.items()),
            reverse=True,
        )
        changed = set()
        for pixels, a, b in mutual:
            if pixels < density**2 or cuts == 64:
                break
            if a > b or changed & {a, b} or (id(faces[a]), id(faces[b])) in kept:
                continue
            for i, j in sorted(((a, b), (b, a)), key=lambda pair: len(covers[pair[0]][0])):
                pieces = cut(i, j)
                if pieces:
                    break
            else:
                kept.add((id(faces[a]), id(faces[b])))
                continue
            faces[i] = pieces[0]
            faces.append(pieces[1])
            clear.append(clear[i])
            curved.append(None)
            for values in (rings, depths, covers, fits):
                values.append(None)
            for index in (i, len(faces) - 1):
                outline = faces[index][2]
                rings[index] = [np.array([paper((p.x, p.y, p.z)) for p in r]) for r in outline]
                depths[index] = np.array([p.dot(toward) for r in outline for p in r])
                fits[index] = None
                covers[index] = plane_cover(index)
            changed.add(i)
            cuts += 1
        if not changed:
            break
        hidden, front, top = occlusion()
    keys = thin(hidden, front, top)
    count = len(faces)
    after = {}
    for (a, b), pixels in hidden.items():
        against = hidden.get((b, a), 0)
        if pixels > against or (pixels == against and (keys[a], a) < (keys[b], b)):
            after.setdefault(a, []).append((b, pixels))
    waiting, pending = [0] * count, [0] * count
    for outs in after.values():
        for b, pixels in outs:
            waiting[b] += 1
            pending[b] += pixels
    ready = [(keys[i], i) for i in range(count) if not waiting[i]]
    stuck = [(pending[i], keys[i], i) for i in range(count)]
    heapq.heapify(ready)
    heapq.heapify(stuck)
    done, order = [False] * count, []
    while len(order) < count:
        if not ready:
            while True:
                pixels, key, i = heapq.heappop(stuck)
                if not done[i] and pixels == pending[i]:
                    break
            heapq.heappush(ready, (key, i))
        _, i = heapq.heappop(ready)
        if done[i]:
            continue
        done[i] = True
        order.append(i)
        for b, pixels in after.get(i, ()):
            waiting[b] -= 1
            pending[b] -= pixels
            if not done[b]:
                if not waiting[b]:
                    heapq.heappush(ready, (keys[b], b))
                heapq.heappush(stuck, (pending[b], keys[b], b))
    return faces, order


def seam_free_edges(faces):
    """Per face, the outline pieces to stroke, or None to stroke the whole outline.

    Each storey and wall segment is its own solid, so a plain facade is a patchwork of coplanar
    faces. An edge, or the part of one, shared with a coplanar face of the same fill is a joint
    between solids, not a drawn break; silhouettes, creases, colour changes and reveals keep
    their line. Collinear partial overlaps (one long wall over two short ones) are subtracted.
    """

    def segments(face):
        _, _, rings, color, material, normal, planar = face
        if not planar or material == "glass":
            return
        plane = (color, material, *(round(c, 3) for c in normal))
        for ring in rings:
            for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
                d = b - a
                if d.Length < 1e-6:
                    continue
                d.normalize()
                if max((d.x, d.y, d.z), key=abs) < 0:
                    d = -d
                # The line's point nearest the origin, which collinear edges share.
                foot = a - d * a.dot(d)
                yield (plane, *(round(c, 4) for c in d)), foot, d, sorted((a.dot(d), b.dot(d)))

    lines = {}
    for index, face in enumerate(faces):
        for key, foot, _, span in segments(face):
            lines.setdefault((key, *(round(c) for c in foot)), []).append((index, foot, span))
    result = []
    for index, face in enumerate(faces):
        pieces, trimmed = [], False
        for key, foot, d, (t0, t1) in segments(face):
            # Probing the neighbouring 1 mm cells absorbs rounding at a cell boundary.
            cells = itertools.product(*((math.floor(c), math.ceil(c)) for c in foot))
            covers = sorted(
                {
                    (s0, s1)
                    for cell in cells
                    for other, other_foot, (s0, s1) in lines.get((key, *cell), ())
                    if other != index and (other_foot - foot).Length < 0.5 and s0 < t1 and s1 > t0
                }
            )
            kept, start = ([] if covers else [(t0, t1)]), t0
            for s0, s1 in covers:
                if s0 > start + 1:
                    kept.append((start, s0))
                start = max(start, s1)
            if covers and t1 > start + 1:
                kept.append((start, t1))
            trimmed = trimmed or bool(covers)
            pieces.extend((foot + d * s, foot + d * e) for s, e in kept)
        result.append(pieces if trimmed else None)
    return result


def coloured_faces(objects, specs, drawing, paper, path, styles=None, levels=None):
    """`styles`: elements a phase filter shows halftone ({id: "halftone"},
    tetragon.phasing.styles), their faces recoloured where they fall in the depth order."""
    import Part

    from tetragon.drawings import solid_parts
    from tetragon.freecad_native import vector

    style = drawing["presentation"]
    axon = drawing["kind"] == "axonometric"
    if axon:
        return raster_model(objects, specs, drawing, paper, levels=levels)
    axis, sign = drawing["axis"], drawing["direction"]
    toward = (
        vector((1, -1, 1))
        if axon
        else vector({"x": (sign, 0, 0), "y": (0, sign, 0), "z": (0, 0, 1)}[axis])
    )
    toward.normalize()
    roof_plan = drawing["kind"] == "plan" and drawing.get("plan_mode") == "roof"
    # A fixed light from the south-west and above, so roof slopes facing different ways read
    # apart in a roof plan; flat roofs, decks and balconies keep their colour.
    light = vector((-1, -1, 2))
    light.normalize()
    faces, samples, curved = [], {}, []
    for id, obj in objects.items():
        parts, count = solid_parts(obj)  # a solid's index keeps its material, cropped or not
        for index, solid in parts:
            color, material = solid_material(
                part_spec(obj, specs[id], solid, levels=levels), index, count, style,
                specs.get(specs[id].get("host")),
            )  # fmt: skip
            for face in solid.Faces:
                normal = facing_normal(face, toward)
                if normal is None:
                    continue
                rings = [list(wire.discretize(Deflection=2)) for wire in face.Wires]
                if not rings or any(len(ring) < 3 for ring in rings):
                    continue
                if mounted(id, specs[id]):
                    samples.setdefault(id, []).extend(
                        p for wire in face.Wires for p in wire.discretize(Distance=250)
                    )
                planar = isinstance(face.Surface, Part.Plane)
                curved.append(None if planar else face)
                shade_factor = (
                    0.82 + 0.18 * max(0, normal.z) + 0.12 * max(0, -normal.y)
                    if axon
                    else 1 + 0.4 * (max(0, normal.dot(light)) - light.z)
                    if roof_plan
                    else 1
                )
                faces.append(
                    (
                        # A roof slope's centroid lies deep inside the footprint.
                        # Its near edge must cover recessed ceilings in a facade.
                        max(p.dot(toward) for ring in rings for p in ring),
                        id,
                        rings,
                        shade(color, shade_factor),
                        material,
                        normal,
                        planar,
                    )
                )

    def see_through(face):
        # Upright free-standing glass (screens, balustrades; within ~11° of vertical) shows what
        # stands behind it; panes and roof glazing, even in a steep mansard, do not. It takes a
        # flat tone: Qt's PDF writer paints gradient fills opaque.
        _, id, _, _, material, normal, _ = face
        return (
            material == "glass"
            and specs[id]["kind"] not in ("window", "door")
            and abs(normal.z) < 0.2
        )

    result = []
    faces = raise_mounted(faces, specs, toward, samples)
    if faces:
        faces, order = depth_order(faces, [see_through(f) for f in faces], curved, toward, paper)
        faces = [faces[i] for i in order]
    for face, edges in zip(faces, seam_free_edges(faces), strict=True):
        _, id, rings, color, material, normal, planar = face
        start = len(result)
        contours = " ".join(path([paper((p.x, p.y, p.z)) for p in ring], True) for ring in rings)
        clear = see_through(face)
        fill = (
            "url(#glass-tone)"
            if material == "glass" and style.get("glazing_shading") and not clear
            else color
        )
        opacity = ' fill-opacity=".35"' if clear else ""
        # Rainwater goods are light galvanised metal; a polygonal pipe's facets are each a
        # fraction of a millimetre on paper, so a dark outline would read as a charcoal pipe.
        rainwater = mounted(id, specs[id]) and specs[id]["kind"] != "balcony"
        outline, weight = (shade(color, 0.8), ".06") if rainwater else (shade(color, 0.62), ".12")
        if roof_plan and not rainwater:
            # Ridges, hips and valleys: a darker line is lost on dark slate, so draw it lighter.
            dark = sum(int(color[i : i + 2], 16) for i in (1, 3, 5)) < 3 * 0x70
            outline, weight = (tint(color, 0.45) if dark else outline), ".18"
        # With seams left out, a fill-coloured stroke keeps abutting faces from showing a
        # hairline gap; the remaining edges are stroked over it at the same width.
        result.append(
            f'<g class="surface" data-element="{id}" data-material="{material or "solid"}"><path d="{contours}" fill="{fill}"{opacity} fill-rule="evenodd" stroke="{outline if edges is None else color}" stroke-width="{weight}" stroke-linejoin="round"/>'
        )
        if edges:
            strokes = " ".join(path([paper((p.x, p.y, p.z)) for p in edge]) for edge in edges)
            result.append(
                f'<path class="surface-edge" d="{strokes}" fill="none" stroke="{outline}" stroke-width="{weight}" stroke-linecap="round"/>'
            )
        if (
            planar
            and material in ("boards", *COURSES)
            and style["surface_patterns"]
            and abs(normal.z) < 0.98
        ):
            # Wall courses, upright boards and slope-aligned roof rows, anchored in the model.
            u = vector((-normal.y, normal.x, 0))
            u.normalize()
            v = normal.cross(u)
            if v.z < 0:
                u, v = -u, -v
            origin = normal * rings[0][0].dot(normal)
            uv = [[(p.dot(u), p.dot(v)) for p in ring] for ring in rings]
            lines = []
            for a, b in surface_pattern(uv, material):
                points = [origin + u * p[0] + v * p[1] for p in (a, b)]
                lines.append(path([paper((p.x, p.y, p.z)) for p in points]))
            result.append(
                f'<path class="surface-pattern" d="{" ".join(lines)}" fill="none" stroke="{shade(color, 0.82)}" stroke-width=".055"/>'
            )
        if planar and material == "stik" and style["surface_patterns"]:
            # A head arch's bricks stand on end: joints radial to the arch centre, on its front
            # face only, each run on past the face and clipped to its outline as drawn.
            host = host_for(specs, specs[id])
            frame = stik_joints(specs[id], host, [p for r in rings for p in r], normal)
            if frame:
                origin, axis, up = vector(frame[0]), vector(frame[1]), vector((0, 0, 1))
                plane = normal * (rings[0][0] - origin).dot(normal)
                local = [[((p - origin).dot(axis), p.z - origin.z) for p in r] for r in rings]
                lines = []
                for (x0, z0), (x1, z1) in frame[2]:
                    run = math.hypot(x1 - x0, z1 - z0) / 10
                    dx, dz = (x1 - x0) / run, (z1 - z0) / run
                    for a, b in clip_segment(local, (x0 - dx, z0 - dz), (x1 + dx, z1 + dz)):
                        points = [origin + plane + axis * x + up * z for x, z in (a, b)]
                        lines.append(path([paper((p.x, p.y, p.z)) for p in points]))
                result.append(
                    f'<path class="surface-pattern" data-pattern="stik" d="{" ".join(lines)}" fill="none" stroke="{shade(color, 0.82)}" stroke-width=".055"/>'
                )
        result.append("</g>")
        if styles and styles.get(id) == "halftone":
            from tetragon.architectural_drawings import halftone

            result[start:] = [halftone("".join(result[start:]))]
    return "".join(result)


def triangle_pixels(points, width, height):
    """Pixel-centre barycentric coverage for a projected triangle."""
    import numpy as np

    lo = np.maximum(np.floor(points[:, :2].min(axis=0)).astype(int), [0, 0])
    hi = np.minimum(np.ceil(points[:, :2].max(axis=0)).astype(int), [width - 1, height - 1])
    if np.any(hi < lo):
        return None
    a, b, c = points[:, :2]
    det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(det) < 1e-8:
        return None
    y, x = np.mgrid[lo[1] : hi[1] + 1, lo[0] : hi[0] + 1]
    x, y = x + 0.5, y + 0.5
    wa = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / det
    wb = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / det
    wc = 1 - wa - wb
    covered = (wa >= -1e-8) & (wb >= -1e-8) & (wc >= -1e-8)
    return (slice(lo[1], hi[1] + 1), slice(lo[0], hi[0] + 1)), (wa, wb, wc), covered


def draw_triangles(points, width, height, *, owners=False):
    """The nearest of the triangles at each pixel's centre: a depth buffer and, asked for, the
    triangles' indices (-1 where there is none). Each triangle is (x, y, depth) three times."""
    import numpy as np

    depth = np.full(width * height, -np.inf, dtype=np.float32)
    owner = np.full(width * height, -1, dtype=np.int32) if owners else None
    for index, triangle in enumerate(points):
        a, b, c = triangle[:, :2]
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(det) < 1e-8:
            continue
        rows = np.arange(
            max(0, math.ceil(triangle[:, 1].min() - 0.5)),
            min(height - 1, math.floor(triangle[:, 1].max() - 0.5)) + 1,
        )
        if not len(rows):
            continue
        # Each corner's weight is linear across the sheet: x * gx + y * gy + g0. A row's pixels
        # lie where none of the three is negative. Walking them, not the triangle's box, keeps
        # the long thin triangles of a wall round its windows cheap.
        gx = np.array([b[1] - c[1], c[1] - a[1]]) / det
        gy = np.array([c[0] - b[0], a[0] - c[0]]) / det
        g0 = -gx * c[0] - gy * c[1]
        gx, gy = np.append(gx, -gx.sum()), np.append(gy, -gy.sum())
        g0 = np.append(g0, 1 - g0.sum())
        y = rows + 0.5
        first, last = np.zeros(len(rows)), np.full(len(rows), width - 1.0)
        for x_, y_, o in zip(gx, gy, g0, strict=True):
            rest = y_ * y + o + 1e-8
            if abs(x_) < 1e-12:
                last = np.where(rest < 0, -1, last)
            elif x_ > 0:
                first = np.maximum(first, np.ceil(-rest / x_ - 0.5))
            else:
                last = np.minimum(last, np.floor(-rest / x_ - 0.5))
        lengths = np.maximum(last - first + 1, 0).astype(int)
        total = lengths.sum()
        if not total:
            continue
        ends = np.cumsum(lengths)
        x = np.arange(total) + np.repeat(first.astype(int) - ends + lengths, lengths)
        z = triangle[:, 2]
        across, start = gx @ z, np.repeat((gy @ z) * y + g0 @ z, lengths)
        z = ((x + 0.5) * across + start).astype(np.float32)
        at = np.repeat(rows, lengths) * width + x
        nearer = z > depth[at]
        at = at[nearer]
        depth[at] = z[nearer]
        if owners:
            owner[at] = index
    depth = depth.reshape(height, width)
    return (depth, owner.reshape(height, width)) if owners else depth


# Faces narrower than this many pixels on a model view keep their colour clear of lines.
THIN_PIXELS = 12


def drawn_width(points, triangles):
    """How wide a face looks on the sheet, by its triangles facing the viewer: a strip's or a
    window frame's width, also where the face is folded round (a pipe)."""
    edges, area = Counter(), 0
    for i, j, k in triangles:
        (ax, ay), (bx, by), (cx, cy) = points[i], points[j], points[k]
        area += abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
        edges.update(map(frozenset, ((i, j), (j, k), (k, i))))
    border = sum(math.dist(*(points[i] for i in edge)) for edge, n in edges.items() if n == 1)
    xs, ys = zip(*(points[i] for corners in triangles for i in corners), strict=True)
    across = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    return min(2 * area / border if border else math.inf, area / across if across else 0)


# Towards the sun of a model view: over the left shoulder, high enough to keep the shadow short.
SUN = (-0.5, -0.7, 1.6)


def raster_model(objects, specs, drawing, paper, levels=None):
    """Depth-buffered orthographic model rendering using FreeCAD's bundled NumPy: sunlit
    faces, their cast shadows, and lines where the model's surfaces fold or end.

    Tessellation uses native model solids including window voids. Only this model-view
    image is raster; floor plans, facade material paths and sheet text remain vector.
    """
    import base64
    import struct
    import zlib

    import numpy as np
    import Part

    from tetragon.drawings import solid_parts
    from tetragon.models import PAPER_MM

    style = drawing["presentation"]
    sign = drawing.get("direction", 1)
    # A balcony by itself hangs on a wall. Its shadow would lay it on the ground.
    grounded = any(specs[id]["kind"] != "balcony" for id in objects)
    # One row per triangle: its corners, sheet corners, colour, normal, face and pattern.
    worlds, sheet, base, normals, owners, group = [], [], [], [], [], []
    patterns, widths = [], []
    turn = np.array((sign, sign, 1))
    toward = np.array([1, -1, 1]) * turn / math.sqrt(3)
    for id, obj in objects.items():
        parts, count = solid_parts(obj)  # a solid's index keeps its material, cropped or not
        for index, solid in parts:
            color, material = solid_material(
                part_spec(obj, specs[id], solid, levels=levels), index, count, style,
                specs.get(specs[id].get("host")),
            )  # fmt: skip
            rgb = np.array([int(color[i : i + 2], 16) for i in (1, 3, 5)], dtype=float)
            for face in solid.Faces:
                vertices, indices = face.tessellate(3)
                if not indices:
                    continue
                vertices = np.array([(v.x, v.y, v.z) for v in vertices])
                u0, u1, v0, v1 = face.ParameterRange
                n = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
                normal = np.array([n.x, n.y, n.z])
                pattern = -1
                if style["surface_patterns"]:
                    stik = material == "stik" and stik_joints(
                        specs[id], host_for(specs, specs[id]), vertices, normal
                    )
                    courses = material in ("boards", *COURSES) and abs(n.z) < 0.98
                    if stik or courses:
                        pattern = len(patterns)
                        patterns.append((material, normal, stik))
                flat = isinstance(face.Surface, Part.Plane)
                drawn, front = [paper(p) for p in vertices], []
                for corners in indices:
                    world = vertices[list(corners)]
                    own = normal
                    if not flat:  # a curved face is lit facet by facet
                        cross = np.cross(world[1] - world[0], world[2] - world[0])
                        if np.linalg.norm(cross) > 1e-9:
                            own = cross / np.linalg.norm(cross)
                    lit = 0.74 + 0.26 * max(0, own[2]) + 0.16 * max(0, -own[1] * sign)
                    if own @ toward > 1e-6:
                        front.append(corners)
                    worlds.append(world)
                    sheet.append([drawn[i] for i in corners])
                    base.append(rgb * min(1, lit - 0.04 * max(0, own[0] * sign)))
                    normals.append(own)
                    owners.append(len(widths))
                    group.append(pattern)
                widths.append(drawn_width(drawn, front) if front else 0)
    if not worlds:
        return ""
    worlds, sheet, base, normals = map(np.array, (worlds, sheet, base, normals))
    owners, group = np.array(owners), np.array(group)
    ground = worlds[..., 2].min()
    sun = np.array(SUN) * turn / np.linalg.norm(SUN)
    # Where the model's shadow ends on the ground. The sheet's margin cuts a tall one short.
    cast = worlds - (worlds[..., 2:] - ground) / sun[2] * sun
    ends = np.array([paper(p) for p in cast.reshape(-1, 3)])
    page = np.array(PAPER_MM[drawing.get("paper", "A3")])
    low, high = sheet.min(axis=(0, 1)) - 0.5, sheet.max(axis=(0, 1)) + 0.5
    low = np.minimum(low, np.maximum(ends.min(axis=0) - 0.5, 16))
    high = np.maximum(high, np.minimum(ends.max(axis=0) + 0.5, page - (16, 28)))
    # About 200 dpi, bounded to avoid unbounded memory on large-format sheets, and drawn
    # twice as fine for smooth edges.
    density = 2 * min(8, 2400 / max(high - low))
    width, height = 2 * np.ceil((high - low) * density / 2).astype(int)
    depth, owner = draw_triangles(
        np.dstack(((sheet - low) * density, worlds @ toward)), width, height, owners=True
    )

    # The sun's own depth buffer, to 12 mm.
    across = np.cross((0, 0, 1), sun)
    across /= np.linalg.norm(across)
    seen = np.array([across, np.cross(sun, across)])
    flat = worlds @ seen.T
    start, end = flat.min(axis=(0, 1)), flat.max(axis=(0, 1))
    fine = min(1 / 12, 4000 / max(end - start))
    columns, rows = np.ceil((end - start) * fine).astype(int) + 1
    facing = normals @ sun > 1e-6
    sunlit = draw_triangles(np.dstack(((flat - start) * fine, worlds @ sun))[facing], columns, rows)

    def shaded(points, margin):
        """How much of each point something stands between it and the sun: 0 to 1."""
        at, high = (points @ seen.T - start) * fine, points @ sun + margin
        total = np.zeros(len(points))
        for shift in ((-0.7, -0.3), (0.3, -0.7), (0.7, 0.3), (-0.3, 0.7)):
            cell = np.floor(at + shift).astype(int)
            inside = np.all((cell >= 0) & (cell < (columns, rows)), axis=-1)
            cell = np.clip(cell, 0, (columns - 1, rows - 1))
            total += inside & (sunlit[cell[:, 1], cell[:, 0]] > high)
        return total / 4

    def patterned(points, kinds):
        """The bricks', tiles' and boards' joints and their shades, as factors of the colour."""
        factor = np.ones(len(points))
        order = np.argsort(kinds, kind="stable")
        ends = np.flatnonzero(np.diff(kinds[order])) + 1
        for at in np.split(order, ends):
            if not len(at) or kinds[at[0]] < 0:
                continue
            material, normal, stik = patterns[kinds[at[0]]]
            if stik:
                # A head arch's front face: its radial joints, and a shade per brick.
                (sx, sy, foot), (ux, uy, _), joints = stik
                x = (points[at, 0] - sx) * ux + (points[at, 1] - sy) * uy
                up = points[at, 2] - foot
                row, col, mortar = 0, np.zeros(len(at)), np.zeros(len(at), bool)
                # A 4 mm joint, but at least a pixel wide: thinner, it breaks into dots.
                half = max(2, drawing["scale"] / density / 2)
                for (x0, z0), (x1, z1) in joints:
                    # Which side of the joint, in mm: bricks left of a pixel count its column.
                    side = (x1 - x0) * (up - z0) - (z1 - z0) * (x - x0)
                    side /= math.hypot(x1 - x0, z1 - z0)
                    col += side < 0
                    mortar |= np.abs(side) < half
            else:
                u = np.array([-normal[1], normal[0], 0.0])
                u /= np.linalg.norm(u)
                v = np.cross(normal, u)
                if v[2] < 0:
                    u, v = -u, -v
                uu, vv = points[at] @ u, points[at] @ v
                if material == "boards":
                    row, col = 0, np.floor(uu / BOARD_MM)
                    mortar = np.mod(uu, BOARD_MM) < max(8, drawing["scale"] / density)
                else:
                    course, length = COURSES[material]
                    row = np.floor(vv / course)
                    offset = (row % 2) * length / 2 if material == "masonry" else 0
                    col = np.floor((uu + offset) / length)
                    mortar = (np.mod(vv, course) < 4) | (np.mod(uu + offset, length) < 4)
            factor[at] = (0.96 + ((row * 17 + col * 13) % 11) / 140) * np.where(mortar, 0.84, 1)
        return factor

    # paper() is affine: where each pixel's sight line meets the model, or the ground.
    origin = np.array(paper((0, 0, 0)))
    axes = np.array([np.array(paper(e)) - origin for e in np.eye(3)]).T
    on_model = np.linalg.inv(np.vstack((axes, toward)))
    on_ground = np.linalg.inv(np.vstack((axes, (0, 0, 1))))
    image = np.full((height, width, 3), 255, dtype=np.uint8)
    position = np.zeros((height, width), dtype=np.float32)  # along each pixel's own normal
    for y in range(0, height, 512):
        band = slice(y, min(y + 512, height))
        yy, xx = np.mgrid[band, 0:width] + 0.5
        px, py = xx / density + low[0] - origin[0], yy / density + low[1] - origin[1]
        hit = owner[band] >= 0
        bare = ~hit
        points = np.stack((px[bare], py[bare], np.full(bare.sum(), ground)), axis=-1) @ on_ground.T
        image[band][bare] = np.rint(255 - 29 * grounded * shaded(points, 1))[:, None]
        points = np.stack((px[hit], py[hit], depth[band][hit]), axis=-1) @ on_model.T
        which = owner[band][hit]
        own = normals[which]
        # A face turned from the sun is dark already. The rest step off themselves first.
        dark = (own @ sun > 0.02) * shaded(points + own * 30, 30)
        factor = patterned(points, group[which]) * (1 - 0.3 * dark)
        image[band][hit] = np.minimum(base[which] * factor[:, None], 255).astype(np.uint8)
        position[band][hit] = np.einsum("ij,ij->i", points, own)

    # Lines: the model's outline, and where one face ends against another at an angle or in
    # front of it. Walls standing in one plane, storey on storey, have none between them, and a
    # thin part (a baluster, a downpipe) has them beside it, not over it.
    thin = np.array(widths)[owners] * density < THIN_PIXELS
    ink = np.zeros((height, width), dtype=np.uint8)
    for a, b in (
        ((slice(None), slice(None, -1)), (slice(None), slice(1, None))),
        ((slice(None, -1), slice(None)), (slice(1, None), slice(None))),
    ):
        one, two = owner[a], owner[b]
        outline = (one < 0) != (two < 0)
        both = (one >= 0) & (two >= 0)
        both &= owners[one] != owners[two]
        turned = np.einsum("...i,...i->...", normals[one], normals[two]) < 0.97
        apart = np.abs(position[a] - position[b]) > 15
        fold = both & (turned | apart)
        slight = np.where(one < 0, thin[two], thin[one])
        for side, own in ((a, one), (b, two)):
            line = np.where(outline & ~slight, 2, outline | fold)
            ink[side] = np.maximum(ink[side], np.where((own >= 0) & thin[own], 0, line))
    heavy = ink == 2
    for _ in range(2):  # the outline is drawn wider than the folds
        grown = heavy.copy()
        grown[1:] |= heavy[:-1]
        grown[:-1] |= heavy[1:]
        grown[:, 1:] |= heavy[:, :-1]
        grown[:, :-1] |= heavy[:, 1:]
        heavy = grown
    fold = (ink == 1) & ~heavy
    image[fold] = (image[fold] * 0.5).astype(np.uint8)
    image[heavy] = (0x26, 0x2E, 0x34)
    image = image.reshape(height // 2, 2, width // 2, 2, 3).mean(axis=(1, 3))
    image = np.rint(image).astype(np.uint8)
    height, width, density = height // 2, width // 2, density / 2

    def chunk(kind, payload):
        return (
            struct.pack("!I", len(payload))
            + kind
            + payload
            + struct.pack("!I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\0" + row.tobytes() for row in image)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack("!2I5B", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )
    encoded = base64.b64encode(png).decode("ascii")
    return f'<image xmlns:xlink="http://www.w3.org/1999/xlink" class="model-render" x="{low[0]}" y="{low[1]}" width="{width / density}" height="{height / density}" xlink:href="data:image/png;base64,{encoded}"/>'


def tetragon_mark(x, y, size):
    """The Tetragon mark (tetragon.brand), size mm square, its top-left corner at x, y."""
    from tetragon import brand

    return (
        f'<g class="tetragon-mark" transform="translate({x} {y}) scale({size / 1024})">'
        f'<rect width="1024" height="1024" rx="{brand.CORNER}" fill="{brand.GRAPHITE}"/>'
        f"{brand.svg_paths()}</g>"
    )


def tint(color, amount):
    """Mix a #RRGGBB colour towards white."""
    rgb = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(v + (255 - v) * amount):02x}" for v in rgb)


def presentation_frame(drawing, project, width, height, text):
    accent = drawing["presentation"]["accent_color"]
    axon = drawing["kind"] == "axonometric"
    scale = "Axonometric model view" if axon else f"{drawing['paper']} · 1:{drawing['scale']}"
    number = drawing.get("sheet_number") or drawing["id"]
    title = html.escape(drawing["title"])
    name = html.escape(project["name"])
    # Text lengths are bounded visually without changing the displayed characters.
    title_size = min(7, (width - 78) / max(1, len(drawing["title"]) * 0.55))
    scale_bar = ""
    if drawing["presentation"].get("show_scale_bar") and not axon:
        maximum = 45 * drawing["scale"]
        power = 10 ** math.floor(math.log10(maximum))
        length = max(n * power for n in (1, 2, 5) if n * power <= maximum)
        paper_length = length / drawing["scale"]
        x = width - 16 - paper_length
        y = 32
        scale_bar = f'<g class="scale-bar" data-length-mm="{length}" data-paper-mm="{paper_length}"><path d="M{x},{y}h{paper_length}m0,-1v2M{x},{y - 1}v2M{x + paper_length / 2},{y - 1}v2" stroke="{accent}" stroke-width=".35" fill="none"/>{text(x, y + 4, "0", 2, "middle")}{text(x + paper_length, y + 4, f"{length / 1000:g} m", 2, "end")}</g>'
    return f'''<g class="presentation-frame">
<text x="16" y="22" font-size="{title_size}" font-weight="700">{title}</text>
<text x="16" y="30" font-size="2.8" fill="#60645c">{name}</text>
{tetragon_mark(width - 20.2, 17.4, 4.2)}
<text x="{width - 21.6}" y="21" text-anchor="end" font-size="4.2" font-weight="700" fill="#23272c" style="fill:#23272c">TETRAGON</text>
{scale_bar}
<path d="M16 {height - 24}H{width - 16}" stroke="#d8dbd3" stroke-width=".25"/>
{text(16, height - 18, drawing.get("status", "Study / verify dimensions"), 2.4, "start")}
{text(16, height - 12, "Illustrative materials · geometry from model" if drawing["kind"] in ("elevation", "axonometric", "site") else "Dimensions in mm · source accuracy governs the model", 2.2, "start")}
{text(width - 16, height - 18, number + " · " + scale, 2.8, "end")}
{text(width - 16, height - 12, " · ".join(filter(None, (drawing.get("issue_date"), drawing.get("revision_label")))), 2.4, "end")}
<rect x="0" y="{height - 2}" width="{width}" height="2" fill="{accent}"/>
<rect x="0" y="{height - 2}" width="24" height="2" fill="{tint(accent, 0.65)}"/>
</g>'''
