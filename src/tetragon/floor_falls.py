"""Revit's floor laid to falls toward its drains (models.SlabDrain): a wet room's or a roof
terrace's floor whose top falls from its edges to one drain point or several, as Revit's Add
Point with a variable top layer does.

With one drain that sees the whole boundary from inside, the top layer's surface is the
drain-ward fan of planes: from each boundary edge, at the floor's height, down to the drain
`depth_mm` lower. Otherwise (several drains, or one an L-shaped floor's leg hides an edge from)
it is the floor's outline triangulated with its drains as inner points, each drain at its own
depth, the corners at the floor's height (surface): Revit's shape editing points, joined as
its split lines join them. The layers below stay flat. Plans draw the split lines (fall_lines)
and each drain's symbol. Standard library only: the builder and the plan symbols share it.
"""

from __future__ import annotations

import math


def _turning(ring):
    return 1 if sum(p[0] * q[1] - q[0] * p[1]
                    for p, q in zip(ring, ring[1:] + ring[:1], strict=True)) > 0 else -1  # fmt: skip


def check(outline, point):
    """Refuse a drain the floor's planes can't all fall to: outside the floor, or behind any
    of its edges (an L-shaped floor's drain must see both legs)."""
    ring = [tuple(p[:2]) for p in outline]
    turn = _turning(ring)
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        side = ((b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])) * turn
        if side <= 1e-6 * math.dist(a, b):
            raise ValueError(
                f"The drain at {tuple(point)} doesn't face the floor's edge {i}: every edge must "
                "fall to it (put it where it sees the whole floor, or split the floor)"
            )


def top(outline, point, z, depth):
    """The falls' triangles [(a, b, drain)] in 3D: each edge at height z, the drain at z - depth,
    in the boundary's turning (anticlockwise seen from above)."""
    ring = [tuple(p[:2]) for p in outline]
    if _turning(ring) < 0:
        ring = ring[::-1]
    low = (point[0], point[1], z - depth)
    return [((*a, z), (*ring[(i + 1) % len(ring)], z), low) for i, a in enumerate(ring)]


def split_lines(outline, point):
    """The plan's split lines: from each corner to the drain."""
    return [[tuple(p[:2]), tuple(point)] for p in outline]


def symbol(point, radius=60.0):
    """A drain's plan symbol: a circle and its cross, as polylines."""
    x, y = point
    circle = [(x + radius * math.cos(2 * math.pi * i / 24), y + radius * math.sin(2 * math.pi * i / 24))
              for i in range(25)]  # fmt: skip
    return [circle, [(x - radius, y), (x + radius, y)], [(x, y - radius), (x, y + radius)]]


def fall_pct(outline, point, depth):
    """The steepest fall to the drain, in per cent: from the nearest edge."""
    ring = [tuple(p[:2]) for p in outline]
    nearest = min(_to_segment(point, ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring)))
    return 100 * depth / nearest if nearest else 0.0


def _to_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ((dx * dx + dy * dy) or 1.0)
    t = max(0.0, min(1.0, t))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


# ---------------------------------------------------------------- several drains

MAX_DRAINS = 20
LEAST_APART_MM = 300.0  # drains closer than this are one
LEAST_EDGE_MM = 50.0  # a drain stands this far inside its floor's edge


def drains_of(slab):
    """A floor's drains as [(point, depth_mm)]: its `drains`, or its one `drain`."""
    found = slab.get("drains") or ([slab["drain"]] if slab.get("drain") else [])
    return [(tuple(d["point"][:2]), float(d.get("depth_mm", 20.0))) for d in found]


def _inside(ring, p):
    x, y = p
    inside = False
    for i, (ax, ay) in enumerate(ring):
        bx, by = ring[(i + 1) % len(ring)]
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def sees_all(outline, point):
    """Whether a drain sees every edge of the floor from inside (check passes): the fan."""
    try:
        check(outline, point)
    except ValueError:
        return False
    return True


def placed_check(outline, openings, points):
    """Refuse drains a floor can't fall to: outside it or in an opening, closer than
    LEAST_EDGE_MM to its edge, closer than LEAST_APART_MM to each other, more than
    MAX_DRAINS."""
    ring = [tuple(p[:2]) for p in outline]
    if len(points) > MAX_DRAINS:
        raise ValueError(f"A floor has at most {MAX_DRAINS} drains")
    for p in points:
        if not _inside(ring, p):
            raise ValueError(f"The drain at {tuple(p)} lies outside its floor")
        near = min(_to_segment(p, ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring)))
        if near < LEAST_EDGE_MM:
            raise ValueError(f"The drain at {tuple(p)} stands {LEAST_EDGE_MM:g} mm or more "
                             "inside its floor's edge")  # fmt: skip
        if any(_inside([tuple(q[:2]) for q in hole], p) for hole in openings or ()):
            raise ValueError(f"The drain at {tuple(p)} lies in an opening of its floor")
    for i, p in enumerate(points):
        for q in points[i + 1 :]:
            if math.dist(p, q) < LEAST_APART_MM:
                raise ValueError(f"Drains stand {LEAST_APART_MM:g} mm apart or more")


def _area2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _ear_clip(points, ring):
    """Triangles (index triples, anticlockwise) of a simple anticlockwise ring of indices."""
    left = list(ring)
    out = []
    guard = 0
    while len(left) > 3 and guard < 10000:
        guard += 1
        for k in range(len(left)):
            a, b, c = left[k - 1], left[k], left[(k + 1) % len(left)]
            if _area2(points[a], points[b], points[c]) <= 1e-9:
                continue
            if any(
                _area2(points[a], points[b], points[q]) >= 0
                and _area2(points[b], points[c], points[q]) >= 0
                and _area2(points[c], points[a], points[q]) >= 0
                for q in left
                if q not in (a, b, c)
            ):
                continue
            out.append((a, b, c))
            left.pop(k)
            break
        else:
            raise ValueError("The floor's outline can't be triangulated for its falls")
    out.append(tuple(left))
    return out


def _in_circle(a, b, c, d):
    """Whether d lies inside the circle through the anticlockwise triangle a, b, c."""
    rows = [(p[0] - d[0], p[1] - d[1]) for p in (a, b, c)]
    m = [(x, y, x * x + y * y) for x, y in rows]
    det = (m[0][0] * (m[1][1] * m[2][2] - m[2][1] * m[1][2])
           - m[0][1] * (m[1][0] * m[2][2] - m[2][0] * m[1][2])
           + m[0][2] * (m[1][0] * m[2][1] - m[2][0] * m[1][1]))  # fmt: skip
    return det > 1e-6


def _triangulation(outline, drain_points):
    """The floor's outline (anticlockwise) and its drains as inner points: (points, triangles
    as anticlockwise index triples), drains last, flipped towards Delaunay so its planes run
    from the edges to the nearest drains."""
    ring = [tuple(p[:2]) for p in outline]
    if _turning(ring) < 0:
        ring = ring[::-1]
    points = [*ring, *[tuple(p) for p in drain_points]]
    n = len(ring)
    tris = _ear_clip(points, list(range(n)))
    for k in range(n, len(points)):
        p = points[k]
        for t in tris:
            a, b, c = (points[i] for i in t)
            if min(_area2(a, b, p), _area2(b, c, p), _area2(c, a, p)) >= -1e-9:
                tris.remove(t)
                for edge in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                    if _area2(points[edge[0]], points[edge[1]], p) > 1e-9:
                        tris.append((edge[0], edge[1], k))
                    else:  # on that edge: its neighbour across it splits too
                        other = next((u for u in tris if edge[1] in u and edge[0] in u), None)
                        if other is not None:
                            tris.remove(other)
                            far = next(i for i in other if i not in edge)
                            tris += [(edge[1], k, far), (k, edge[0], far)]
                break
    boundary = {(i, (i + 1) % n) for i in range(n)} | {((i + 1) % n, i) for i in range(n)}
    for _ in range(2000):
        flipped = False
        edges = {}
        for t in tris:
            for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                edges[e] = t
        for (a, b), t in list(edges.items()):
            if (a, b) in boundary or (b, a) not in edges:
                continue
            u = edges[(b, a)]
            c = next(i for i in t if i not in (a, b))
            d = next(i for i in u if i not in (a, b))
            pa, pb, pc, pd = (points[i] for i in (a, b, c, d))
            if not _in_circle(pa, pb, pc, pd):
                continue
            # Flip only a convex quad: the new diagonal c-d must cross a-b.
            if _area2(pc, pd, pa) * _area2(pc, pd, pb) >= 0:
                continue
            if _area2(pa, pd, pc) <= 1e-9 or _area2(pd, pb, pc) <= 1e-9:
                continue
            tris.remove(t)
            tris.remove(u)
            tris += [(a, d, c), (d, b, c)]
            flipped = True
            break
        if not flipped:
            break
    return points, tris


def surface(outline, drains, z):
    """The top layer's surface laid to its drains [(point, depth)], as 3D triangles
    (anticlockwise seen from above): the fan for one drain that sees every edge (top), else
    the outline triangulated with the drains, the corners at z and each drain its depth
    lower."""
    if len(drains) == 1 and sees_all(outline, drains[0][0]):
        ((point, depth),) = drains
        return top(outline, point, z, depth)
    points, tris = _triangulation(outline, [p for p, _ in drains])
    n = len(points) - len(drains)
    heights = [z] * n + [z - depth for _, depth in drains]
    return [tuple((*points[i], heights[i]) for i in t) for t in tris]


def fall_lines(outline, drains):
    """The plan's split lines of a floor laid to its drains: the fan's corner-to-drain lines,
    or the triangulation's inner edges."""
    if len(drains) == 1 and sees_all(outline, drains[0][0]):
        return split_lines(outline, drains[0][0])
    points, tris = _triangulation(outline, [p for p, _ in drains])
    ring = len(points) - len(drains)
    boundary = {frozenset((i, (i + 1) % ring)) for i in range(ring)}
    edges = {frozenset(e) for t in tris for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))}
    return [[points[i] for i in sorted(e)] for e in sorted(edges - boundary, key=sorted)]


def falls_pct(outline, drains):
    """Each drain's steepest fall, in per cent: its depth over the way to the nearest edge."""
    return [fall_pct(outline, point, depth) for point, depth in drains]


# ---------------------------------------------------------------- warped floors


def warped(outline, offsets):
    """A floor warped by its vertex heights (models.Slab.vertex_offsets_mm, Revit's Modify Sub
    Elements): its outline triangulated, anticlockwise, each corner at its offset. Returns 3D
    triangles [(a, b, c)] with z the offset."""
    ring = [(float(p[0]), float(p[1])) for p in outline]
    heights = [float(z) for z in offsets]
    if _turning(ring) < 0:
        ring, heights = ring[::-1], heights[::-1]
    points, tris = _triangulation(ring, [])
    return [tuple((*points[i], heights[i]) for i in t) for t in tris]


def warped_height(outline, offsets, point):
    """A warped floor's top above its level's height at a plan point: linear across the
    triangle it falls in; the nearest corner's off the floor."""
    x, y = point[:2]
    for a, b, c in warped(outline, offsets):
        d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(d) < 1e-12:
            continue
        u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / d
        v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / d
        w = 1 - u - v
        if min(u, v, w) >= -1e-6:
            return u * a[2] + v * b[2] + w * c[2]
    nearest = min(range(len(outline)), key=lambda i: math.dist(outline[i][:2], (x, y)))
    return float(offsets[nearest])


def steepest_pct(outline, offsets):
    """A warped floor's steepest slope, in per cent: its steepest triangle's."""
    best = 0.0
    for a, b, c in warped(outline, offsets):
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        if abs(nz) > 1e-9:
            best = max(best, 100 * math.hypot(nx, ny) / abs(nz))
    return best
