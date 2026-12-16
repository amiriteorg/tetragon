"""Polygon rules and strict containment for voids; touching edges are deliberately rejected.

Standard library only: Studio's profile editor checks profiles with these same rules.
"""

import math


def validate_polygon(points):
    if len(set(points)) != len(points):
        raise ValueError("Polygon points must be unique; do not repeat the closing point")
    n = len(points)
    area = sum(
        points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1]
        for i in range(n)
    )
    if abs(area) < 1:
        raise ValueError("Polygon must have positive area")

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def on(a, b, c):
        return min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= c[1] <= max(
            a[1], b[1]
        )

    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        if math.dist(a, b) < 1:
            raise ValueError("Polygon edge is shorter than 1 mm")
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            c, d = points[j], points[(j + 1) % n]
            x, y, z, w = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
            if (x * y < 0 and z * w < 0) or any(
                abs(v) < 1e-8 and on(p, q, r)
                for v, p, q, r in [(x, a, b, c), (y, a, b, d), (z, c, d, a), (w, c, d, b)]
            ):
                raise ValueError("Polygon must not intersect itself")
    return points


def inside(p, ring):
    hit = False
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        if (a[1] > p[1]) != (b[1] > p[1]):
            if p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]:
                hit = not hit
    return hit


def rings_touch(a, b):
    if not a or not b:
        return False
    ax0, ax1 = min(p[0] for p in a), max(p[0] for p in a)
    bx0, bx1 = min(p[0] for p in b), max(p[0] for p in b)
    if ax1 < bx0 - 1e-7 or bx1 < ax0 - 1e-7:
        return False
    ay0, ay1 = min(p[1] for p in a), max(p[1] for p in a)
    by0, by1 = min(p[1] for p in b), max(p[1] for p in b)
    if ay1 < by0 - 1e-7 or by1 < ay0 - 1e-7:
        return False

    def cross(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def on(p, q, r):
        return (
            min(p[0], q[0]) - 1e-7 <= r[0] <= max(p[0], q[0]) + 1e-7
            and min(p[1], q[1]) - 1e-7 <= r[1] <= max(p[1], q[1]) + 1e-7
        )

    for p, q in zip(a, a[1:] + a[:1], strict=True):
        for r, s in zip(b, b[1:] + b[:1], strict=True):
            x, y, z, w = cross(p, q, r), cross(p, q, s), cross(r, s, p), cross(r, s, q)
            if (
                x * y < 0
                and z * w < 0
                or any(
                    math.isclose(value, 0, abs_tol=1e-7) and on(i, j, k)
                    for value, i, j, k in [(x, p, q, r), (y, p, q, s), (z, r, s, p), (w, r, s, q)]
                )
            ):
                return True
    return False


def validate_holes(outline, holes):
    for i, hole in enumerate(holes):
        if len(hole) < 3 or len(hole) > 500:
            raise ValueError("Slab opening requires 3..500 vertices")
        validate_polygon(hole)
        if rings_touch(outline, hole) or not all(inside(p, outline) for p in hole):
            raise ValueError("Slab opening must lie strictly inside its outline")
        for other in holes[:i]:
            if rings_touch(hole, other) or inside(hole[0], other) or inside(other[0], hole):
                raise ValueError("Slab openings must not overlap or touch")


def offset_ring(points, distance):
    """An anticlockwise ring moved `distance` out past every edge, its corners mitred: each
    corner where its two edges' moved lines meet. `distance` is one for every edge, or a list
    with one per edge (edge i from point i to i + 1; negative moves it in), e.g. a building's
    outline brought in to each wall's centre line. Edges running straight on keep their
    point, moved square to the second of them. A distance of 0 gives the ring back."""
    count = len(points)
    distances = list(distance) if isinstance(distance, (list, tuple)) else [distance] * count
    if len(distances) != count:
        raise ValueError("Give one offset per edge of the ring")
    if not any(distances):
        return [tuple(p) for p in points]
    lines = []
    for i in range(count):
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % count]
        size = math.hypot(x2 - x1, y2 - y1)
        nx, ny = (y2 - y1) / size, -(x2 - x1) / size  # outward, right of an anticlockwise edge
        d = distances[i]
        lines.append(((x1 + nx * d, y1 + ny * d), (x2 - x1, y2 - y1), (nx, ny)))
    out = []
    for i in range(count):
        (ax, ay), (adx, ady), _ = lines[i - 1]
        (bx, by), (bdx, bdy), (nx, ny) = lines[i]
        cross = adx * bdy - ady * bdx
        if abs(cross) <= 1e-9 * math.hypot(adx, ady) * math.hypot(bdx, bdy):
            d = distances[i]
            out.append((points[i][0] + nx * d, points[i][1] + ny * d))
            continue
        t = ((bx - ax) * bdy - (by - ay) * bdx) / cross
        out.append((ax + t * adx, ay + t * ady))
    return [(round(x, 6) + 0.0, round(y, 6) + 0.0) for x, y in out]
