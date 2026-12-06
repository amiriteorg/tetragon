"""The weighted straight skeleton of a simple polygon: one roof at one pitch over any outline.

Every edge's wavefront moves inward at the edge's weight: 1 for an eave, where the roof rises
from the edge, and 0 for a gable or a party wall, which stands still. A point's height above
the eave is tan(pitch) times the time the wavefront sweeps it, and the roof's facets are the
regions each eave's wavefront sweeps: they meet in ridges, hips and valleys.

Events are found by brute force at every step (outlines have tens of corners), the earliest is
advanced to, and the wavefront is then resolved geometrically: nodes that meet merge (edge
events), a reflex node that reaches another edge splits its wavefront (split events), and a
strip between two opposite edges that closes collapses into its ridge (spikes). The result is
checked (the facets tile the outline, each facet is planar) and None is returned when it is not
sound, so a caller never builds a wrong roof.

A roof's slopes can also change on the way up (a mansard, or a roof cut flat near the top):
its height is then a piecewise-linear function of the sweep time (`height`), and each facet is
cut into bands where the slope changes (`bands`), each band planar.

Pure geometry, no FreeCAD; any unit (the outline's own).
"""

from __future__ import annotations

import math


class _Node:
    __slots__ = ("x", "y", "left", "right", "dx", "dy", "sx", "sy", "st")

    def __init__(self, x, y, left, right, t):
        self.x, self.y, self.left, self.right = x, y, left, right
        self.dx = self.dy = None
        self.sx, self.sy, self.st = x, y, t


def _area(points):
    return (
        sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1], strict=True))
        / 2
    )


def skeleton(points, weights):
    """The facets of the roof over an anticlockwise outline, or None when unsound.

    Returns {edge index: [(x, y, t), ...]} for every edge of positive weight: the facet that
    rises from that edge, anticlockwise, t the sweep time (height over the eave / tan pitch).
    """
    n = len(points)
    if n < 3 or len(weights) != n or _area(points) <= 0:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    scale = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    eps = scale * 1e-7
    units, normals, offsets = [], [], []
    for i in range(n):
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % n]
        length = math.hypot(x2 - x1, y2 - y1)
        if length <= eps:
            return None
        u = ((x2 - x1) / length, (y2 - y1) / length)
        normal = (-u[1], u[0])  # inward: the outline runs anticlockwise
        units.append(u)
        normals.append(normal)
        offsets.append(normal[0] * x1 + normal[1] * y1)
    weights = [float(w) for w in weights]

    def velocity(node):
        (ax, ay), (bx, by) = normals[node.left], normals[node.right]
        wa, wb = weights[node.left], weights[node.right]
        det = ax * by - ay * bx
        if abs(det) < 1e-9:
            if ax * bx + ay * by > 0 and abs(wa - wb) < 1e-12:
                return (wa * ax, wa * ay)  # collinear edges moving together
            return None  # opposite edges: a spike, resolved geometrically
        return ((wa * by - wb * ay) / det, (ax * wb - bx * wa) / det)

    def reflex(node):
        (ax, ay), (bx, by) = units[node.left], units[node.right]
        return ax * by - ay * bx < -1e-9

    lavs = [[_Node(points[i][0], points[i][1], (i - 1) % n, i, 0.0) for i in range(n)]]
    arcs = []  # (left edge, right edge, start (x, y, t), end (x, y, t))
    now = 0.0

    def end(node, x, y):
        if math.hypot(x - node.sx, y - node.sy) > eps or now - node.st > eps:
            arcs.append((node.left, node.right, (node.sx, node.sy, node.st), (x, y, now)))

    def restart(node):
        node.sx, node.sy, node.st = node.x, node.y, now

    for _ in range(40 * n * n):
        if not lavs:
            break
        for lav in lavs:
            for node in lav:
                d = velocity(node)
                node.dx, node.dy = d if d else (0.0, 0.0)
        best = math.inf
        for lav in lavs:
            m = len(lav)
            for k in range(m):
                a, b = lav[k], lav[(k + 1) % m]
                ux, uy = units[a.right]
                gap = (b.x - a.x) * ux + (b.y - a.y) * uy
                closing = (b.dx - a.dx) * ux + (b.dy - a.dy) * uy
                if closing < -1e-12:
                    best = min(best, now + max(gap, 0.0) / -closing)
            for v in lav:
                if not reflex(v):
                    continue
                for k in range(m):
                    a, b = lav[k], lav[(k + 1) % m]
                    if v is a or v is b:
                        continue
                    e = a.right
                    nx, ny = normals[e]
                    ahead = nx * v.x + ny * v.y - (offsets[e] + weights[e] * now)
                    approach = nx * v.dx + ny * v.dy - weights[e]
                    if ahead <= eps or approach >= -1e-12:
                        continue
                    t = now + ahead / -approach
                    hx, hy = v.x + (t - now) * v.dx, v.y + (t - now) * v.dy
                    ux, uy = units[e]
                    ax_, ay_ = a.x + (t - now) * a.dx, a.y + (t - now) * a.dy
                    bx_, by_ = b.x + (t - now) * b.dx, b.y + (t - now) * b.dy
                    along_a = (hx - ax_) * ux + (hy - ay_) * uy
                    along_b = (bx_ - hx) * ux + (by_ - hy) * uy
                    if along_a > -eps and along_b > -eps:
                        best = min(best, t)
        if best == math.inf:
            return None
        step = best - now
        for lav in lavs:
            for node in lav:
                node.x += step * node.dx
                node.y += step * node.dy
        now = best
        if not _resolve(lavs, units, normals, end, restart, eps):
            return None
    else:
        return None
    if lavs:
        return None
    return _facets(points, weights, arcs, eps)


def _resolve(lavs, units, normals, end, restart, eps):
    """Merge, split and collapse the wavefront at the current time; False if it breaks."""
    for _ in range(10_000):
        changed = False
        for index, lav in enumerate(lavs):
            m = len(lav)
            if m < 3:
                # A closed strip or point: its two nodes are the two ends of a ridge.
                if m == 2:
                    a, b = lav
                    end(a, b.x, b.y)
                    end(b, b.x, b.y)
                elif m == 1:
                    end(lav[0], lav[0].x, lav[0].y)
                del lavs[index]
                changed = True
                break
            # Edge events: neighbouring nodes that met become one.
            for k in range(m):
                a, b = lav[k], lav[(k + 1) % m]
                if math.hypot(a.x - b.x, a.y - b.y) <= eps * 10:
                    end(a, a.x, a.y)
                    end(b, a.x, a.y)
                    merged = _Node(a.x, a.y, a.left, b.right, 0.0)
                    restart(merged)
                    lav[k] = merged
                    del lav[(k + 1) % m]
                    changed = True
                    break
            if changed:
                break
            # Spikes: a node between two opposite edges is the tip of a closed strip.
            for k in range(m):
                tip = lav[k]
                (ax, ay), (bx, by) = normals[tip.left], normals[tip.right]
                if abs(ax * by - ay * bx) > 1e-9 or ax * bx + ay * by > 0:
                    continue
                prev, nxt = lav[k - 1], lav[(k + 1) % m]
                to_prev = math.hypot(prev.x - tip.x, prev.y - tip.y)
                to_next = math.hypot(nxt.x - tip.x, nxt.y - tip.y)
                end(tip, tip.x, tip.y)
                if to_next <= to_prev:
                    end(nxt, nxt.x, nxt.y)
                    nxt.left = tip.left
                    restart(nxt)
                else:
                    end(prev, prev.x, prev.y)
                    prev.right = tip.right
                    restart(prev)
                # The ridge from the tip to the nearer node lies between the two edges.
                near = nxt if to_next <= to_prev else prev
                del lav[k]
                _ridge(end, tip, near)
                changed = True
                break
            if changed:
                break
            # Split events: a reflex node lying on another edge splits its wavefront.
            for k in range(m):
                v = lav[k]
                (ax, ay), (bx, by) = units[v.left], units[v.right]
                if ax * by - ay * bx >= -1e-9:
                    continue
                for j in range(m):
                    a, b = lav[j], lav[(j + 1) % m]
                    if v is a or v is b:
                        continue
                    ux, uy = units[a.right]
                    length = (b.x - a.x) * ux + (b.y - a.y) * uy
                    along = (v.x - a.x) * ux + (v.y - a.y) * uy
                    off = abs(-(v.x - a.x) * uy + (v.y - a.y) * ux)
                    if off > eps * 10 or not eps < along < length - eps:
                        continue
                    end(v, v.x, v.y)
                    first = _Node(v.x, v.y, v.left, a.right, 0.0)
                    second = _Node(v.x, v.y, a.right, v.right, 0.0)
                    restart(first)
                    restart(second)
                    # first: v's incoming side then on along the hit edge to b.
                    jb = (j + 1) % m
                    cycle_one, cycle_two = [first], [second]
                    i = jb
                    while i != k:
                        cycle_one.append(lav[i])
                        i = (i + 1) % m
                    i = (k + 1) % m
                    while i != jb:
                        cycle_two.append(lav[i])
                        i = (i + 1) % m
                    lavs[index : index + 1] = [cycle_one, cycle_two]
                    changed = True
                    break
                if changed:
                    break
            if changed:
                break
        if not changed:
            return True
    return False


def _ridge(end, tip, near):
    """Record the ridge between a spike's tip and the node it collapses onto."""
    # The tip's own arc already ends at the tip; the ridge from it to `near` belongs to the
    # tip's two edges, as an arc of a node that ran from the tip to near.
    ghost = _Node(near.x, near.y, tip.left, tip.right, 0.0)
    ghost.sx, ghost.sy, ghost.st = tip.x, tip.y, near.st
    end(ghost, near.x, near.y)


def _facets(points, weights, arcs, eps):
    """Chain each eave's boundary (its edge and the arcs beside it) into its facet, and check
    the facets tile the outline and are planar."""
    n = len(points)
    facets = {}
    tolerance = eps * 1000

    def key(p):
        return (round(p[0] / tolerance), round(p[1] / tolerance))

    for i in range(n):
        if weights[i] <= 0:
            continue
        segments = []
        for left, right, start, stop in arcs:
            if i in (left, right) and math.hypot(start[0] - stop[0], start[1] - stop[1]) > eps:
                segments.append((start, stop))
        a, b = points[i], points[(i + 1) % n]
        start = (b[0], b[1], 0.0)
        goal = key(a)
        chain, current, used = [start], start, set()
        for _ in range(len(segments) + 1):
            if key(current) == goal:
                break
            for s, (p, q) in enumerate(segments):
                if s in used:
                    continue
                if key(p) == key(current):
                    current = q
                elif key(q) == key(current):
                    current = p
                else:
                    continue
                used.add(s)
                chain.append(current)
                break
            else:
                return None
        if key(current) != goal:
            return None
        chain = chain[:-1] + [(a[0], a[1], 0.0)]
        facet = [chain[-1]] + chain[:-1]  # from a: a, b, then up and back
        # Drop repeated points (several arcs can end at one node).
        clean = []
        for p in facet:
            if not clean or key(p) != key(clean[-1]):
                clean.append(p)
        if len(clean) > 1 and key(clean[0]) == key(clean[-1]):
            clean.pop()
        if len(clean) < 3:
            return None
        facets[i] = clean
    # Sound: the facets tile the outline (party-wall facets have no area), each is planar.
    total = sum(abs(_area([(p[0], p[1]) for p in f])) for f in facets.values())
    if abs(total - _area(points)) > 1e-3 * _area(points):
        return None
    for i, facet in facets.items():
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % n]
        length = math.hypot(x2 - x1, y2 - y1)
        for x, y, t in facet:
            distance = (-(y2 - y1) * (x - x1) + (x2 - x1) * (y - y1)) / length
            if abs(distance - weights[i] * t) > tolerance:
                return None
    return facets


def height(t, points, tan_top):
    """A roof profile's height at sweep time t.

    points: [(t, z), ...] from t = 0 with t increasing; the height runs straight between them
    and rises at tan_top beyond the last.
    """
    for (t0, z0), (t1, z1) in zip(points, points[1:], strict=False):
        if t <= t1:
            return z0 + (z1 - z0) * (t - t0) / (t1 - t0)
    t0, z0 = points[-1]
    return z0 + (t - t0) * tan_top


def underside(points, tan_top, thickness):
    """The profile of a roof's underside, `thickness` under each slope (normal to it).

    Each slope's line is lowered by thickness / cos(slope) and the lines are met in turn.
    Returns (points, tan_top) of the underside, or None when a slope is too short for the
    thickness (its lowered line is passed by both its neighbours').
    """
    slopes = [(z1 - z0) / (t1 - t0) for (t0, z0), (t1, z1) in zip(points, points[1:], strict=False)]
    slopes.append(tan_top)
    starts = [*points]
    lines = [
        (t0, z0 - thickness * math.hypot(1, s), s)
        for (t0, z0), s in zip(starts, slopes, strict=True)
    ]
    out = [(0.0, lines[0][1] + lines[0][2] * (0.0 - lines[0][0]))]
    for (ta, za, sa), (tb, zb, sb) in zip(lines, lines[1:], strict=False):
        if abs(sa - sb) < 1e-12:
            return None
        # za + sa (t - ta) = zb + sb (t - tb)
        t = (zb - za + sa * ta - sb * tb) / (sa - sb)
        if t <= out[-1][0]:
            return None
        out.append((t, za + sa * (t - ta)))
    return out, tan_top


def bands(facet, cuts):
    """A facet [(x, y, t)] cut where the sweep time crosses each of `cuts` (ascending): the
    parts from the eave up, each [(x, y, t)] anticlockwise. The sweep time is linear over a
    facet, so each cut is a straight line across it."""
    out = []
    bounds = [-math.inf, *cuts, math.inf]
    for low, high in zip(bounds, bounds[1:], strict=False):
        part = _clip(_clip(facet, low, True), high, False)
        if len(part) >= 3 and abs(_area([(x, y) for x, y, _ in part])) > 1e-9:
            out.append(part)
    return out


def _clip(polygon, level, above):
    """The part of a polygon [(x, y, t)] with t at or above (or at or below) a level."""
    out = []
    for i, p in enumerate(polygon):
        q = polygon[(i + 1) % len(polygon)]
        p_in = p[2] >= level if above else p[2] <= level
        q_in = q[2] >= level if above else q[2] <= level
        if p_in:
            out.append(p)
        if p_in != q_in:
            f = (level - p[2]) / (q[2] - p[2])
            out.append((p[0] + f * (q[0] - p[0]), p[1] + f * (q[1] - p[1]), level))
    clean = []
    for p in out:
        if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-9:
            clean.append(p)
    if (
        len(clean) > 1
        and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) <= 1e-9
    ):
        clean.pop()
    return clean
