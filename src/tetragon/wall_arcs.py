"""Revit's curved walls: a wall whose location line is a circular arc from its start to its end.

`Wall.arc_mm` is the arc's sagitta: how far the middle of the arc stands off the chord from
start to end. It is signed: positive to the wall's left (local +y), negative to its right.
0 is a straight wall.

Distances along a curved wall, such as an opening's `offset_mm`, are measured along its
centre line (the arc). At an end it shares with another wall, it joins as Revit's do: the
other wall sees it as the straight wall along its tangent there (tangent_proxy), and its own
end runs on along that tangent to the same mitre or butt line. A door or window in a curved wall is flat, as Revit's are. It stands on
the tangent at its middle: local_host gives the straight wall it is set in, so the straight
walls' opening code (cutters, swings, tags, dimensions) serves it unchanged.
"""

from __future__ import annotations

import math

SEGMENT_MM = 150.0  # a plan polyline's step along a curved wall


def is_curved(wall):
    return bool(wall.get("arc_mm"))


def circle(wall):
    """(centre, radius, start angle, sweep), the sweep signed (anticlockwise positive), of a
    curved wall's centre line."""
    (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
    chord = math.dist((ax, ay), (bx, by))
    s = wall["arc_mm"]
    radius = (chord * chord / 4 + s * s) / (2 * abs(s))
    mx, my = (ax + bx) / 2, (ay + by) / 2
    # The left normal of the chord; the centre lies on the side away from the bulge.
    nx, ny = -(by - ay) / chord, (bx - ax) / chord
    offset = radius - abs(s)  # from the chord's middle to the centre, away from the bulge
    side = -1 if s > 0 else 1
    cx, cy = mx + nx * offset * side, my + ny * offset * side
    start = math.atan2(ay - cy, ax - cx)
    # Exact signed sweep from sagitta (avoids atan2 cancellation for very flat arcs).
    # Positive bulge (to the chord's left) sweeps clockwise (negative angle).
    sweep = -4.0 * math.atan2(s, chord / 2.0)
    return (cx, cy), radius, start, sweep


def length(wall):
    """A wall's length along its centre line."""
    if not is_curved(wall):
        return math.dist(wall["start"][:2], wall["end"][:2])
    _, radius, _, sweep = circle(wall)
    return radius * abs(sweep)


def at(wall, distance, across=0.0):
    """(point, tangent direction) at `distance` along a wall's centre line, `across` toward
    its left (local +y)."""
    if not is_curved(wall):
        (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
        chord = math.dist((ax, ay), (bx, by))
        ux, uy = (bx - ax) / chord, (by - ay) / chord
        return (ax + ux * distance - uy * across, ay + uy * distance + ux * across), (ux, uy)
    (cx, cy), radius, start, sweep = circle(wall)
    turn = 1 if sweep > 0 else -1
    angle = start + turn * distance / radius
    # Left of the direction of travel: toward the centre when turning anticlockwise.
    r = radius - turn * across
    point = (cx + r * math.cos(angle), cy + r * math.sin(angle))
    tangent = (-math.sin(angle) * turn, math.cos(angle) * turn)
    return point, tangent


def along(wall, point):
    """How far along a wall's centre line lies the point of it nearest `point`, held to the
    wall."""
    if not is_curved(wall):
        (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
        chord = math.dist((ax, ay), (bx, by))
        t = ((point[0] - ax) * (bx - ax) + (point[1] - ay) * (by - ay)) / chord
        return max(0.0, min(chord, t))
    (cx, cy), radius, start, sweep = circle(wall)
    angle = math.atan2(point[1] - cy, point[0] - cx)
    turned = (angle - start) * (1 if sweep > 0 else -1)
    turned %= 2 * math.pi
    if turned > abs(sweep):  # past an end: the nearer one
        turned = abs(sweep) if turned - abs(sweep) < 2 * math.pi - turned else 0.0
    return radius * turned


def polyline(wall, across=0.0, step=SEGMENT_MM):
    """A wall's centre line (or the line `across` to its left) as plan points, its ends
    included."""
    total = length(wall)
    n = max(1, math.ceil(total / step)) if is_curved(wall) else 1
    return [at(wall, total * i / n, across)[0] for i in range(n + 1)]


def local_host(wall, opening, extra_mm=0.0):
    """The straight wall a door or window in a curved wall is set in: tangent to the arc at
    the opening's middle, placed so the opening's offset_mm means the same along it, and
    `extra_mm` thicker (a cutter's room for the arc's bulge across the opening). In a stacked
    wall, the part it stands in (stacked_walls.part_host). A straight wall is its own."""
    if wall.get("stack") and "height_mm" in opening:
        from tetragon.stacked_walls import part_host

        return part_host(wall, opening)
    if not is_curved(wall):
        return wall
    middle = opening["offset_mm"] + opening["width_mm"] / 2
    (px, py), (tx, ty) = at(wall, middle)
    start = (px - tx * middle, py - ty * middle)
    end = (start[0] + tx * length(wall), start[1] + ty * length(wall))
    host = {k: v for k, v in wall.items() if k != "arc_mm"}
    host.update(start=[start[0], start[1]], end=[end[0], end[1]],
                thickness_mm=wall["thickness_mm"] + extra_mm)  # fmt: skip
    return host


PROXY_MM = 3000.0  # a curved wall's tangent stand-in's length at a joined end


def tangent_proxy(wall, endpoint):
    """A curved wall as the walls it joins at `endpoint` ("start" or "end") see it: the
    straight wall along its tangent there, ending at that end (its own `endpoint` there), as
    long as the arc or PROXY_MM, whichever is shorter. A straight wall is its own."""
    if not is_curved(wall):
        return wall
    run = min(length(wall), PROXY_MM)
    if endpoint == "start":
        (x, y), (tx, ty) = at(wall, 0.0)
        ends = {"start": [x, y], "end": [x + tx * run, y + ty * run]}
    else:
        (x, y), (tx, ty) = at(wall, length(wall))
        ends = {"start": [x - tx * run, y - ty * run], "end": [x, y]}
    # The arc and the end it stands in for, so a mitre can meet the arc's true faces.
    return {**{k: v for k, v in wall.items() if k != "arc_mm"}, **ends,
            "_arc": wall, "_arc_end": endpoint}  # fmt: skip


def face_circle(wall, across):
    """A curved wall's face (or any line `across` to the left of its centre line) as a circle:
    (centre, radius)."""
    centre, radius, _, sweep = circle(wall)
    return centre, radius - (1 if sweep > 0 else -1) * across


def line_circle(point, direction, centre, radius):
    """Where a line (point + t * unit direction) crosses a circle: its t values, nearer first
    to 0 (none where it misses)."""
    px, py = point[0] - centre[0], point[1] - centre[1]
    b = px * direction[0] + py * direction[1]
    c = px * px + py * py - radius * radius
    disc = b * b - c
    if disc < 0:
        return []
    root = math.sqrt(disc)
    return sorted((-b - root, -b + root), key=abs)


def circle_circle(c1, r1, c2, r2):
    """Where two circles cross: their points (none where they miss or coincide)."""
    d = math.dist(c1, c2)
    if d < 1e-9 or d > r1 + r2 or d < abs(r1 - r2):
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2 * d)
    h = math.sqrt(max(r1 * r1 - a * a, 0.0))
    ux, uy = (c2[0] - c1[0]) / d, (c2[1] - c1[1]) / d
    mx, my = c1[0] + ux * a, c1[1] + uy * a
    return [(mx - uy * h, my + ux * h), (mx + uy * h, my - ux * h)]


def bulge(wall, width):
    """How far an arc wall's centre line stands off a chord of `width` across it: the room a
    flat opening's cutter needs beyond the wall's thickness."""
    if not is_curved(wall):
        return 0.0
    _, radius, _, _ = circle(wall)
    half = min(width / 2, radius)
    return radius - math.sqrt(radius * radius - half * half)


def host_for(specs, element, through=False):
    """An element's host wall as its own geometry sees it: a door's or window's in a curved
    wall, the tangent wall it is set in (local_host; `through`: thick enough for a void to
    pass the arc's bulge across it); else the host itself."""
    host = specs[element["host"]]
    if element.get("kind") in ("window", "door") and host.get("stack"):
        return local_host(host, element)
    if element.get("kind") in ("window", "door") and is_curved(host):
        extra = 2 * bulge(host, element["width_mm"]) + 2 if through else 0.0
        return local_host(host, element, extra)
    return host
