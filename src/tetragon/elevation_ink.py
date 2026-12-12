"""A technical elevation's line work, as a good practice draws one at 1:50–1:200: a line
hierarchy by depth with the building's silhouette heaviest, a ground line under it, and the
roof's and walls' materials as thin coursing.

Each visible edge takes its pen (paper mm, ISO 128 widths) from how far apart in depth the
surfaces on its two sides lie: nothing of the building on one side (the silhouette) 0.5; a
step of DEEP_MM or more (a balcony against the facade, a garden wall before it) 0.35; of
STEP_MM or more (a reveal, a cornice's underside) 0.25; less (a slight set-back, a crease, a
glazing bar) 0.18 for the masses (walls, roofs, slabs, dormers, columns) and 0.13 for joinery
and details. Elements more than BEYOND_MM behind the facade's plane draw 0.18 at most. The
ground line is 0.7, coursing 0.09 in grey.
"""

import math

SILHOUETTE, DEEP, STEP, MASS, DETAIL = 0.5, 0.35, 0.25, 0.18, 0.13
DEEP_MM, STEP_MM, BEYOND_MM = 900, 120, 2000
GROUND_PEN, PATTERN_PEN = 0.7, 0.09
MASSES = {"wall", "roof", "slab", "dormer", "column"}
# Mouldings whose profile edges merge into a bar at coarse scales (1:100 and coarser): drawn
# by their outline and the edges further apart than MOULDING_GAP on paper (mm).
MOULDINGS = {"sweep", "cornice"}
MOULDING_GAP = 0.35
# Inside the building: left out of the depth samples (they lie behind its walls).
INTERIOR = {"fixture", "ceiling"}
DENSITY = 4  # depth samples per paper mm
GROUND_REACH_MM = 3000  # the ground line runs on past the building, model mm
SEAM_MM = 500  # a zinc roof's or cladding's standing seams


def facade_plane(faces):
    """The facade's plane, as a depth toward the viewer: the depth holding the most wall area
    facing the viewer (`faces`: [(depth, area)]), to 50 mm. A garden wall or a balcony in
    front of the facade, or a wing set back, has less of it. None without any."""
    totals = {}
    for depth, area in faces:
        key = round(depth / 50)
        totals[key] = totals.get(key, 0) + area
    if not totals:
        return None
    return max(totals, key=lambda k: (totals[k], k)) * 50


def pen(kind, jump, beyond):
    """The pen (paper mm) for an edge of an element of `kind` with surfaces `jump` mm apart
    in depth on its two sides (None: nothing on one side), `beyond` the facade's plane."""
    if jump is None:
        width = SILHOUETTE
    elif jump >= DEEP_MM:
        width = DEEP
    elif jump >= STEP_MM:
        width = STEP
    else:
        width = MASS if kind in MASSES else DETAIL
    return min(width, MASS) if beyond else width


def thinned(segments, gap):
    """A moulding's level edges ([((x0, y), (x1, y))]) with each run of them closer than
    `gap` to the next and overlapping along it reduced to its top and bottom edges: at a
    coarse scale a cornice's profile edges otherwise merge into a solid bar."""
    count = len(segments)
    parent = list(range(count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    spans = [(min(a[0], b[0]), max(a[0], b[0]), (a[1] + b[1]) / 2) for a, b in segments]
    order = sorted(range(count), key=lambda i: spans[i][2])
    for n, i in enumerate(order):
        for j in order[n + 1 :]:
            if spans[j][2] - spans[i][2] >= gap:
                break
            if min(spans[i][1], spans[j][1]) - max(spans[i][0], spans[j][0]) > -1e-6:
                parent[root(i)] = root(j)
    clusters = {}
    for i in range(count):
        clusters.setdefault(root(i), []).append(i)
    out = []
    for members in clusters.values():
        ys = [spans[i][2] for i in members]
        low, high = min(ys), max(ys)
        out += [segments[i] for i in members if min(abs(spans[i][2] - low), abs(spans[i][2] - high)) < 1e-6]  # fmt: skip
    return out


def above_grade(segment, ground):
    """The part of a segment ((x, y), (x, y), y up) at or above `ground`, or None."""
    (ax, ay), (bx, by) = segment
    if ay < ground - 1e-6 and by < ground - 1e-6:
        return None
    if ay >= ground - 1e-6 and by >= ground - 1e-6:
        return segment
    t = (ground - ay) / (by - ay)
    cut = (ax + (bx - ax) * t, ground)
    return (cut, (bx, by)) if ay < ground else ((ax, ay), cut)


def coursing(kind, material):
    """The coursing a face of this element shows in a technical elevation, or None: slate or
    tile courses on a roof, standing seams on zinc, brick courses on masonry."""
    if kind in ("roof", "dormer") and any(
        m in material for m in ("slate", "tile", "tegl", "skifer")
    ):
        return "tile"
    if kind in ("roof", "dormer", "wall") and "zinc" in material:
        return "seam"
    if kind == "wall" and any(m in material for m in ("brick", "masonry", "mursten", "tegl")):
        return "masonry"
    return None


def elevation_ink(selected, specs, project, oriented, group, scale, to_paper, frame):
    """The technical elevation's line work: [markup]. `selected` {id: object}; `oriented`
    turns a shape into the view's frame (x right, y up, z toward the viewer); `group(markup)`
    wraps markup in the view's frame (model mm) in its projection group; `to_paper((x, y))`
    maps a point of that frame to paper; `frame` is the sheet's drawable x range on paper."""
    import numpy as np
    import Part

    from tetragon.freecad_native import vector

    turned = {id: oriented(obj.Shape) for id, obj in selected.items()}
    kinds = {id: specs[id]["kind"] for id in turned}
    plane = facade_plane(
        (face.BoundBox.ZMax, face.Area)
        for id in turned
        if kinds[id] == "wall"
        for face in turned[id].Faces
        if isinstance(face.Surface, Part.Plane) and face.normalAt(0, 0).z > 0.99
    )
    if plane is None:
        plane = max(shape.BoundBox.ZMax for shape in turned.values())
    beyond = {id: plane - shape.BoundBox.ZMax > BEYOND_MM for id, shape in turned.items()}

    # One hidden-line pass over a few compounds, by the pen class an element draws with
    # (one shape per element would take three times as long). The walls of each class are
    # fused: a facade of storeys' walls reads as one wall, without a line at each joint.
    def role(id):
        kind = kinds[id]
        return "moulding" if kind in MOULDINGS else "mass" if kind in MASSES else "detail"

    classes = {}
    for id in turned:
        classes.setdefault((role(id), beyond[id]), []).append(id)
    shapes = {}
    for key, ids in classes.items():
        walls = [turned[id] for id in ids if kinds[id] == "wall"]
        others = [turned[id] for id in ids if kinds[id] != "wall"]
        if len(walls) > 1:
            try:
                fused = walls[0].fuse(walls[1:]).removeSplitter()
                if fused.isValid():
                    walls = [fused]
            except Exception:  # an awkward join: the walls as they are
                pass
        shapes[key] = Part.makeCompound(walls + others)
    algo = Part.HLRBRep.Algo()
    for shape in shapes.values():
        algo.add(shape)
    algo.setProjector(vector((0, 0, 0)), vector((0, 0, 1)), vector((1, 0, 0)))
    algo.update()
    algo.hide()
    lines = Part.HLRBRep.HLRToShape(algo)
    edges = {}  # pen class: [((x, y), (x, y))] in the view's frame, model mm
    for key, shape in shapes.items():
        segments = []
        for extract in (lines.vCompound, lines.outLineVCompound):
            compound = extract(shape)
            if compound is None or compound.isNull():
                continue
            for edge in compound.Edges:
                points = [(p.x, p.y) for p in edge.discretize(Deflection=0.05 * scale)]
                segments += [(a, b) for a, b in zip(points, points[1:], strict=False)]
        edges[key] = segments

    # How near the building comes at each point of the view: its faces toward the viewer
    # rasterised into a depth buffer, DENSITY samples per paper mm.
    triangles = []
    for id, shape in turned.items():
        if kinds[id] in INTERIOR:
            continue
        vertices, indices = shape.tessellate(0.5 * scale)
        if not indices:
            continue
        points = np.array([(v.x, v.y, v.z) for v in vertices])[np.array(indices)]
        normal = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
        # A solid's triangles facing away lie behind its own front; a loose face's may not.
        triangles.append(points[normal[:, 2] > -1e-9] if shape.Solids else points)
    triangles = np.concatenate(triangles) if triangles else np.zeros((0, 3, 3))
    if not len(triangles):
        return []
    low = triangles[:, :, :2].reshape(-1, 2).min(axis=0) - 2 * scale
    high = triangles[:, :, :2].reshape(-1, 2).max(axis=0) + 2 * scale
    cell = scale / DENSITY
    width, height = (np.ceil((high - low) / cell).astype(int) + 1).tolist()
    depth = np.full((height, width), -np.inf)
    for triangle in triangles:
        xy = (triangle[:, :2] - low) / cell
        lo = np.maximum(np.floor(xy.min(axis=0) - 0.5).astype(int), 0)
        hi = np.minimum(np.ceil(xy.max(axis=0) - 0.5).astype(int), [width - 1, height - 1])
        if np.any(hi < lo):
            continue
        (ax, ay), (bx, by), (cx, cy) = xy
        det = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(det) < 1e-9:
            continue
        y, x = np.mgrid[lo[1] : hi[1] + 1, lo[0] : hi[0] + 1] + 0.5
        wa = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / det
        wb = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / det
        wc = 1 - wa - wb
        inside = (wa >= -1e-6) & (wb >= -1e-6) & (wc >= -1e-6)
        if not inside.any():
            continue
        z = wa * triangle[0, 2] + wb * triangle[1, 2] + wc * triangle[2, 2]
        region = depth[lo[1] : hi[1] + 1, lo[0] : hi[0] + 1]
        np.copyto(region, np.maximum(region, np.where(inside, z, -np.inf)))

    def sample(points):
        """The depth buffer at points ([N, 2], the view's frame): -inf off the building."""
        j = np.floor((points[:, 0] - low[0]) / cell).astype(int)
        i = np.floor((points[:, 1] - low[1]) / cell).astype(int)
        ok = (i >= 0) & (i < height) & (j >= 0) & (j < width)
        out = np.full(len(points), -np.inf)
        out[ok] = depth[i[ok], j[ok]]
        return out

    def jumps(segments):
        """Each segment's depth step across it (median of three samples a side, 0.6 mm out
        on paper); NaN where nothing of the building lies on one side."""
        if not segments:
            return np.zeros(0)
        a = np.array([s[0] for s in segments])
        b = np.array([s[1] for s in segments])
        d = b - a
        length = np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)
        n = np.column_stack((-d[:, 1], d[:, 0])) / length[:, None] * 0.6 * scale
        steps = []
        for t in (0.25, 0.5, 0.75):
            m = a + d * t
            left, right = sample(m + n), sample(m - n)
            open_ = np.isinf(left) | np.isinf(right)
            steps.append(np.where(open_, np.nan, np.abs(left - right)))
        steps = np.array(steps)
        # A side open at two of the three samples: the silhouette.
        opened = np.isnan(steps).sum(axis=0) >= 2
        return np.where(opened, np.nan, np.nanmedian(np.where(np.isnan(steps), 0, steps), axis=0))

    # Grade: the foot of the exterior walls of the storeys at and above ±0, where the
    # building stands; nothing below it is drawn (it lies in the ground).
    standing = {s["id"] for s in project["storeys"] if s["elevation_mm"] >= 0}
    feet = [shape.BoundBox.YMin for id, shape in turned.items()
            if kinds[id] == "wall" and specs[id].get("role") != "interior"
            and specs[id].get("storey") in standing]  # fmt: skip
    ground = min(feet or [shape.BoundBox.YMin for shape in turned.values()])

    strokes = {}  # pen: [segments]
    for (kind, far), segments in edges.items():
        if kind == "moulding" and scale >= 100:
            level = [s for s in segments if abs(s[0][1] - s[1][1]) < 1e-3 * scale]
            other = [s for s in segments if abs(s[0][1] - s[1][1]) >= 1e-3 * scale]
            segments = thinned(level, MOULDING_GAP * scale) + other
        segments = [s for s in (above_grade(s, ground) for s in segments) if s]
        segments = [s for s in segments if math.dist(*s) > 1e-6]
        base = {"mass": "wall", "moulding": "cornice", "detail": "window"}[kind]
        for segment, jump in zip(segments, jumps(segments), strict=True):
            width_mm = pen(base, None if np.isnan(jump) else float(jump), far)
            strokes.setdefault(width_mm, []).append(segment)

    out = []
    # Coursing first, under the lines, where the face itself is what the elevation shows.
    pattern = []
    for id in turned:
        mode = coursing(kinds[id], (specs[id].get("material") or "").lower())
        if not mode:
            continue
        for face in turned[id].Faces:
            if not isinstance(face.Surface, Part.Plane):
                continue
            normal = face.normalAt(0, 0)
            if normal.z < 0.05 or (kinds[id] == "wall" and normal.z < 0.99):
                continue
            pattern += [
                s for s in (above_grade(s, ground)
                            for s in visible_pattern(face, normal, mode, sample, scale)) if s
            ]  # fmt: skip
    if pattern:
        d = " ".join(f"M{a[0]:.1f} {a[1]:.1f}L{b[0]:.1f} {b[1]:.1f}" for a, b in pattern)
        out.append(
            group(
                f'<g class="surface-pattern" fill="none" stroke="#7d868a" '
                f'stroke-width="{PATTERN_PEN * scale:g}" transform="scale(1, -1)">'
                f'<path d="{d}"/></g>'
            )
        )
    for width_mm in sorted(strokes):
        d = " ".join(f"M{a[0]:.2f} {a[1]:.2f}L{b[0]:.2f} {b[1]:.2f}" for a, b in strokes[width_mm])
        css = "silhouette" if width_mm == SILHOUETTE else f"pen-{width_mm:g}"
        out.append(
            group(
                f'<g class="{css}" fill="none" stroke="rgb(0, 0, 0)" stroke-linecap="round" '
                f'stroke-linejoin="round" stroke-width="{width_mm * scale:g}" '
                f'transform="scale(1, -1)"><path d="{d}"/></g>'
            )
        )

    # The ground line, at grade, on past the building.
    x0 = min(shape.BoundBox.XMin for shape in turned.values()) - GROUND_REACH_MM
    x1 = max(shape.BoundBox.XMax for shape in turned.values()) + GROUND_REACH_MM
    (ax, ay), (bx, _) = to_paper((x0, ground)), to_paper((x1, ground))
    ax, bx = max(ax, frame[0]), min(bx, frame[1])
    out.append(
        f'<path class="ground-line" d="M{ax:.3f},{ay:.3f} H{bx:.3f}" stroke="#000" '
        f'stroke-width="{GROUND_PEN}" stroke-linecap="butt" fill="none"/>'
    )
    return out


def visible_pattern(face, normal, mode, sample, scale):
    """A face's coursing, in the view's frame, where nothing stands in front of it: segments
    ((x, y), (x, y)). Courses closer than a millimetre on paper are thinned out."""
    import numpy as np

    from tetragon.presentation import COURSES, clip_segment, surface_pattern

    nx, ny, nz = normal.x, normal.y, normal.z
    # u along the face and level (the view's y is up), v up its slope.
    length = math.hypot(nz, nx)
    u = (-nz / length, 0.0, nx / length) if length > 1e-6 else (1.0, 0.0, 0.0)
    v = (ny * u[2] - nz * u[1], nz * u[0] - nx * u[2], nx * u[1] - ny * u[0])
    if v[1] < 0:
        u, v = tuple(-c for c in u), tuple(-c for c in v)
    origin = face.Vertexes[0].Point
    d0 = origin.x * nx + origin.y * ny + origin.z * nz
    rings = [
        [(p.x * u[0] + p.y * u[1] + p.z * u[2], p.x * v[0] + p.y * v[1] + p.z * v[2])
         for p in wire.discretize(Deflection=0.05 * scale)]
        for wire in face.Wires
    ]  # fmt: skip
    xs = [p[0] for ring in rings for p in ring]
    ys = [p[1] for ring in rings for p in ring]
    segments = []
    if mode == "seam":
        for k in range(math.ceil(min(xs) / SEAM_MM), math.floor(max(xs) / SEAM_MM) + 1):
            segments += clip_segment(rings, (k * SEAM_MM, min(ys) - 1), (k * SEAM_MM, max(ys) + 1))
    else:
        course = COURSES[mode][0]
        factor = max(1, math.ceil(1.0 * scale / course))
        if mode == "masonry" and factor == 1:
            segments = surface_pattern(rings, mode)  # bricks, at 1:50 and finer
        else:  # courses only: a slate or tile roof, or brick at 1:100
            step = course * factor
            for row in range(math.ceil(min(ys) / step), math.floor(max(ys) / step) + 1):
                segments += clip_segment(
                    rings, (min(xs) - 1, row * step), (max(xs) + 1, row * step)
                )
    if not segments:
        return []
    # Sampled every half millimetre on paper against the depth buffer: shown where the face
    # is the nearest thing there.
    base = np.array([d0 * nx, d0 * ny, d0 * nz])
    uu, vv = np.array(u), np.array(v)
    tolerance = 3 * scale / DENSITY
    out = []
    for a, b in segments:
        pa = base + uu * a[0] + vv * a[1]
        pb = base + uu * b[0] + vv * b[1]
        n = max(1, math.ceil(math.dist(pa[:2], pb[:2]) / (0.5 * scale)))
        t = np.linspace(0, 1, n + 1)[:, None]
        points = pa + (pb - pa) * t
        shown = sample(points[:, :2]) <= points[:, 2] + tolerance
        start = None
        for k in range(n + 1):
            if shown[k] and start is None:
                start = k
            if start is not None and (not shown[k] or k == n):
                end = k if shown[k] else k - 1
                if end > start:
                    out.append((tuple(points[start, :2]), tuple(points[end, :2])))
                start = None
    return out
