"""Rectangular roof wings over a near-orthogonal building outline (L, T, U and stepped plans).

Tetragon's rectangular roof (a gable or hip over a rectangle) is the only roof its FreeCAD
builder makes exactly. Most Copenhagen outlines are not rectangles, but their edges run along two
perpendicular directions. Such an outline is split into wings: the deepest rectangle first (it
carries the highest ridge), then the deepest of what is left, and so on. Each further wing's ridge runs away from the wing it
joins, and the wing runs on into that wing as far as its middle, so the two roofs meet in
valleys and its end is buried under the other roof (the builder trims it by that roof, so the
two never overlap). Together the wings cover every part of the outline, which capping the walls
by the roofs needs.

Coordinates are metres in any plane frame (EPSG:25832 here). Pure geometry: no FreeCAD.
"""

from __future__ import annotations

import math

AXIS_TOLERANCE_DEG = 8.0  # edges this close to the outline's axes count as along them
SHORT_EDGE_M = 1.5  # shorter edges may run at any angle: chamfers, jogs, survey noise
MERGE_M = 1.2  # facade lines closer than this become one: steps this small are not wings
MAX_WINGS = 6
# A side wing narrower than this is a bay, a stair tower or a porch: its roof is a guess, and
# capping walls by small roof pieces proved fragile, so such outlines get no wings.
MIN_PITCHED_WIDTH_M = 4.5
# Each wing reaches this far past the outline on every side, so that no wall corner lies on a
# roof's edge: a skewed facade's outermost corner sits exactly on its wing's side, and capping a
# wall there leaves a sliver standing at full height.
MARGIN_M = 0.03


def _area(points):
    return (
        sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1], strict=True))
        / 2
    )


def _clip(points, a0, a1, b0, b1):
    """Sutherland–Hodgman: the polygon clipped to the box [a0, a1] x [b0, b1]."""

    def cut(points, inside, cross):
        out = []
        for i, p in enumerate(points):
            q = points[i - 1]
            if inside(p):
                if not inside(q):
                    out.append(cross(q, p))
                out.append(p)
            elif inside(q):
                out.append(cross(q, p))
        return out

    def at_a(value):
        def cross(q, p):
            t = (value - q[0]) / (p[0] - q[0])
            return (value, q[1] + t * (p[1] - q[1]))

        return cross

    def at_b(value):
        def cross(q, p):
            t = (value - q[1]) / (p[1] - q[1])
            return (q[0] + t * (p[0] - q[0]), value)

        return cross

    for inside, cross in (
        (lambda p: p[0] >= a0, at_a(a0)),
        (lambda p: p[0] <= a1, at_a(a1)),
        (lambda p: p[1] >= b0, at_b(b0)),
        (lambda p: p[1] <= b1, at_b(b1)),
    ):
        points = cut(points, inside, cross)
        if not points:
            return []
    return points


def _direction(p, q, tolerance):
    """("a" or "b", +1 or -1) for an edge along an axis, ("s", 0) for one at an angle."""
    da, db = q[0] - p[0], q[1] - p[1]
    length = math.hypot(da, db)
    if length < 1e-9:
        return None
    if abs(db) / length <= tolerance:
        return ("a", 1 if da > 0 else -1)
    if abs(da) / length <= tolerance:
        return ("b", 1 if db > 0 else -1)
    return ("s", 0)


def _snap_jogs(points, tolerance):
    """The outline with its small steps taken out: where an edge shorter than MERGE_M joins two
    parallel edges running the same way, the inner of them moves out to the outer, so the
    outline only grows and the roof over it still covers every wall."""
    points = [list(p) for p in points]
    changed = True
    while changed and len(points) > 4:
        changed = False
        n = len(points)
        for i in range(n):
            p0, p1, p2, p3 = points[i - 1], points[i], points[(i + 1) % n], points[(i + 2) % n]
            if math.dist(p1, p2) >= MERGE_M:
                continue
            before, after = _direction(p0, p1, tolerance), _direction(p2, p3, tolerance)
            if before is None or before != after or before[0] == "s":
                continue
            axis, sign = before
            # Anticlockwise, the outward side is to the right of each edge: -b along +a, +a along
            # +b. k is the coordinate constant along these edges.
            k, outward = (1, -sign) if axis == "a" else (0, sign)
            values = [p0[k], p1[k], p2[k], p3[k]]
            outer = min(values) if outward < 0 else max(values)
            for q in (p0, p1, p2, p3):
                q[k] = outer
            for index in sorted({i % n, (i + 1) % n}, reverse=True):
                del points[index]
            changed = True
            break
    return [tuple(p) for p in points]


def _lines(values):
    """Grid lines from (value, outward sign) pairs: one per edge, near-duplicates (under 5 cm)
    merged at the outermost."""
    out = []
    for value, sign in sorted(values):
        if out and value - out[-1][0] < 0.05:
            if sign > 0 or out[-1][1] > 0:
                out[-1] = (max(value, out[-1][0]), 1)
            continue
        out.append((value, sign))
    return [v for v, _ in out]


def _deepest(free, widths, heights):
    """The rectangle of free cells to roof next: the deepest (its shorter side, to 0.1 m), then
    the largest. The deepest part of a plan carries the highest ridge, so narrower wings run
    into it, not the other way round. Returns (i0, i1, j0, j1), inclusive cell indices."""
    best = None
    n, m = len(widths), len(heights)
    for i0 in range(n):
        for i1 in range(i0, n):
            width, run = sum(widths[i0 : i1 + 1]), 0
            for j in range(m):
                if not all(free[i][j] for i in range(i0, i1 + 1)):
                    run = 0
                    continue
                run += 1
                for start in range(j - run + 1, j + 1):
                    height = sum(heights[start : j + 1])
                    key = (round(min(width, height), 1), width * height)
                    if best is None or key > best[0]:
                        best = (key, (i0, i1, start, j))
    return best[1]


def wings(points, *, axis, gable_end=lambda p, q: False):
    """The roof wings over an outline, or (None, reason).

    points: the outline (metres, open ring); axis: the unit vector of its main direction;
    gable_end(p, q): whether the wing end from p to q (map coordinates) closes as a gable
    (a party wall, or measured high); otherwise free ends are hipped.

    Each wing: corner and ridge axis (map), length along the ridge and width across it (m),
    roof_type gable or hip, parent: the index of the wing it joins, or None, trim: whether it
    overlaps that wing's roof and must be trimmed by it, and own: the corners of the part of
    the outline it roofs.
    """
    ux, uy = axis
    vx, vy = -uy, ux
    frame = [(x * ux + y * uy, x * vx + y * vy) for x, y in points]
    if _area(frame) < 0:
        frame = frame[::-1]
    tolerance = math.sin(math.radians(AXIS_TOLERANCE_DEG))
    frame = _snap_jogs(frame, tolerance)
    a_values, b_values = [], []
    for p, q in zip(frame, frame[1:] + frame[:1], strict=True):
        da, db = q[0] - p[0], q[1] - p[1]
        length = math.hypot(da, db)
        if length < 1e-6:
            continue
        # The outline runs anticlockwise: its outward normal is to the right of each edge.
        if abs(db) / length <= tolerance:  # along the main axis: a line of constant b
            b_values.append((min(p[1], q[1]) if da > 0 else max(p[1], q[1]), -1 if da > 0 else 1))
        elif abs(da) / length <= tolerance:  # across it: a line of constant a
            a_values.append((max(p[0], q[0]) if db > 0 else min(p[0], q[0]), 1 if db > 0 else -1))
        elif length >= SHORT_EDGE_M:
            return None, (
                "The outline has edges at an angle to its main directions: model the roof from "
                "facets over the real outline"
            )
    a_min, a_max = min(p[0] for p in frame), max(p[0] for p in frame)
    b_min, b_max = min(p[1] for p in frame), max(p[1] for p in frame)
    a_lines = _lines(a_values + [(a_min, -1), (a_max, 1)])
    b_lines = _lines(b_values + [(b_min, -1), (b_max, 1)])
    a_lines = [v for v in a_lines if a_min - 1e-6 <= v <= a_max + 1e-6]
    b_lines = [v for v in b_lines if b_min - 1e-6 <= v <= b_max + 1e-6]
    widths = [a_lines[i + 1] - a_lines[i] for i in range(len(a_lines) - 1)]
    heights = [b_lines[j + 1] - b_lines[j] for j in range(len(b_lines) - 1)]
    if not widths or not heights or len(widths) * len(heights) > 400:
        return None, "The outline is too intricate for rectangular roof wings"
    inside = [
        [
            abs(_area(_clip(frame, a_lines[i], a_lines[i + 1], b_lines[j], b_lines[j + 1]))) > 1e-4
            for j in range(len(heights))
        ]
        for i in range(len(widths))
    ]
    free = [row[:] for row in inside]
    rects = []
    while any(any(row) for row in free):
        if len(rects) == MAX_WINGS:
            return None, f"The outline needs more than {MAX_WINGS} roof wings"
        i0, i1, j0, j1 = _deepest(free, widths, heights)
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                free[i][j] = False
        rects.append([a_lines[i0], a_lines[i1 + 1], b_lines[j0], b_lines[j1 + 1]])

    def to_map(a, b):
        return (a * ux + b * vx, a * uy + b * vy)

    out = []
    for k, (a0, a1, b0, b1) in enumerate(rects):
        own = [to_map(a0, b0), to_map(a1, b0), to_map(a1, b1), to_map(a0, b1)]
        parent, side = None, None
        for p, (pa0, pa1, pb0, pb1) in enumerate(rects[:k]):
            # Touching along a line of constant a or b, with this wing's side within the other's.
            if b0 >= pb0 - 1e-6 and b1 <= pb1 + 1e-6:
                if abs(a0 - pa1) < 1e-6:
                    parent, side = p, "a-"
                elif abs(a1 - pa0) < 1e-6:
                    parent, side = p, "a+"
            if parent is None and a0 >= pa0 - 1e-6 and a1 <= pa1 + 1e-6:
                if abs(b0 - pb1) < 1e-6:
                    parent, side = p, "b-"
                elif abs(b1 - pb0) < 1e-6:
                    parent, side = p, "b+"
            if parent is not None:
                break
        if k and parent is None:
            return None, "A part of the outline joins no other wing along a whole side"
        if parent is None:
            along_a = a1 - a0 >= b1 - b0
            ends = (
                [((a0, b0), (a0, b1)), ((a1, b0), (a1, b1))]
                if along_a
                else [
                    ((a0, b0), (a1, b0)),
                    ((a0, b1), (a1, b1)),
                ]
            )
        else:
            pa0, pa1, pb0, pb1 = rects[parent]
            along_a = side.startswith("a")
            if ((b1 - b0) if along_a else (a1 - a0)) < MIN_PITCHED_WIDTH_M:
                return None, (
                    "A side wing narrower than "
                    f"{MIN_PITCHED_WIDTH_M:g} m (a bay or a stair tower): model its roof by hand"
                )
            # Run into the parent as far as its middle, across the shared side.
            if side == "a-":
                reach = (pa1 - pa0) / 2
                ends = [((a1, b0), (a1, b1))]
                a0 -= reach
            elif side == "a+":
                reach = (pa1 - pa0) / 2
                ends = [((a0, b0), (a0, b1))]
                a1 += reach
            elif side == "b-":
                reach = (pb1 - pb0) / 2
                ends = [((a0, b1), (a1, b1))]
                b0 -= reach
            else:
                reach = (pb1 - pb0) / 2
                ends = [((a0, b0), (a1, b0))]
                b1 += reach
        a0, a1, b0, b1 = a0 - MARGIN_M, a1 + MARGIN_M, b0 - MARGIN_M, b1 + MARGIN_M
        width = (b1 - b0) if along_a else (a1 - a0)
        # A side wing is a gable: a rectangular roof is hipped at both ends or neither, and a
        # hip at its buried end opens a gap under the parent's slope where the two meet.
        hipped = parent is None and all(not gable_end(to_map(*p), to_map(*q)) for p, q in ends)
        if along_a:
            corner, ridge, length = to_map(a0, b0), (ux, uy), a1 - a0
        else:
            # Ridge along +v; the width runs 90° anticlockwise from it, toward -u.
            corner, ridge, length = to_map(a1, b0), (vx, vy), b1 - b0
        out.append(
            {
                "corner": corner,
                "axis": ridge,
                "length_m": length,
                "width_m": width,
                "roof_type": "hip" if hipped else "gable",
                "parent": parent,
                # Whether the builder must trim this roof by its parent's (they overlap).
                "trim": parent is not None,
                # The part of the outline this wing roofs (map coordinates, anticlockwise):
                # walls standing there are capped by this wing's roof alone. Where a wing runs
                # on into its parent it lies under the parent's higher roof, and capping a wall
                # there by both would cut it down to the lower.
                "own": own,
            }
        )
    return out, None
