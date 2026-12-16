"""Interior renders (RenderOptions.view "interior"): where the camera stands in a room and which
windows light it, as an architectural photographer frames a room. Standard library only.

The camera stands at eye height near the room's back, its far side from the wall that holds the
most window, and looks level at that wall, so the room reads toward its daylight. Where another
wall has windows too, it stands a quarter of the wall's length off to the other side and looks
an eighth toward them, so both walls and their light are in the frame. The
windows on the room's walls are the ones the worker opens to the sky: no illustrative room box
behind them, and a light portal over each (blender_worker.interior_portals).
"""

from __future__ import annotations

import math

EYE_MM = 1600.0  # the camera's height above the room's floor
BACK_MM = 500.0  # how far in from the back wall it stands
LENS_MM = 20.0  # a wide interior lens on the 36 mm sensor
WALL_GAP_MM = 60.0  # a wall's centre line within its half thickness plus this of a room edge


def _edges(outline):
    return list(zip(outline, outline[1:] + outline[:1], strict=True))


def _on_edge(wall, a, b):
    """The stretch of room edge a-b that wall's centre line runs along: (t0, t1) in mm along the
    edge from a, or None."""
    (ax, ay), (bx, by) = a, b
    length = math.hypot(bx - ax, by - ay)
    if length < 1:
        return None
    ux, uy = (bx - ax) / length, (by - ay) / length
    reach = wall.get("thickness_mm", 200) / 2 + WALL_GAP_MM
    ends = [wall["start"][:2], wall["end"][:2]]
    if any(abs((p[0] - ax) * uy - (p[1] - ay) * ux) > reach for p in ends):
        return None  # not along this edge
    ts = sorted((p[0] - ax) * ux + (p[1] - ay) * uy for p in ends)
    t0, t1 = max(0.0, ts[0]), min(length, ts[1])
    return (t0, t1) if t1 - t0 > 1 else None


def room_windows(project, room_id):
    """The room's windows and the edges they light: [(window, edge index)] for each window on a
    wall along one of the room's edges, its opening within the room's stretch of that wall."""
    room = next((r for r in project.get("rooms", []) if r["id"] == room_id), None)
    if room is None:
        raise ValueError(f"There is no room {room_id}")
    walls = {e["id"]: e for e in project["elements"]
             if e["kind"] == "wall" and e.get("storey") == room["storey"]}  # fmt: skip
    found = []
    for window in (e for e in project["elements"] if e["kind"] == "window"):
        wall = walls.get(window.get("host"))
        if wall is None:
            continue
        sx, sy = wall["start"][:2]
        ex, ey = wall["end"][:2]
        run = math.hypot(ex - sx, ey - sy)
        middle = window.get("offset_mm", 0) + window.get("width_mm", 0) / 2
        mx, my = sx + (ex - sx) * middle / run, sy + (ey - sy) * middle / run
        for k, (a, b) in enumerate(_edges(room["outline"])):
            if _on_edge(wall, a, b) is None:
                continue
            length = math.dist(a, b)
            t = ((mx - a[0]) * (b[0] - a[0]) + (my - a[1]) * (b[1] - a[1])) / length
            if 0 <= t <= length:
                found.append((window, k))
                break
    return room, found


def interior_shot(project, room_id):
    """The camera for an interior view of `room_id`: {"camera_location_m", "camera_target_m",
    "lens_mm", "window_ids", "edge"}: at eye height BACK_MM in from the room's far side, looking
    level at the middle of the edge whose windows are widest. Refused, naming the reason, for a
    room without windows."""
    room, windows = room_windows(project, room_id)
    if not windows:
        raise ValueError(f"Room {room_id} has no windows on its walls to light an interior view")
    width = {}
    for window, k in windows:
        width[k] = width.get(k, 0.0) + window.get("width_mm", 0)
    edge = max(width, key=lambda k: (width[k], -k))
    outline = room["outline"]
    (ax, ay), (bx, by) = _edges(outline)[edge]
    length = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / length, (by - ay) / length
    mx, my = (ax + bx) / 2, (ay + by) / 2
    # Inward normal from polygon signed area (CCW -> left normal points inward; CW -> right normal).
    area2 = sum(
        p[0] * q[1] - q[0] * p[1] for p, q in zip(outline, outline[1:] + outline[:1], strict=True)
    )
    nx, ny = (-uy, ux) if area2 >= 0 else (uy, -ux)
    # Cast a ray from (mx, my) inward along (nx, ny) against all other room edges to find true
    # interior depth even in concave (e.g. L-shaped) rooms.
    hits = []
    for k, (p, q) in enumerate(_edges(outline)):
        if k == edge:
            continue
        dx, dy = q[0] - p[0], q[1] - p[1]
        denom = nx * dy - ny * dx
        if abs(denom) < 1e-9:
            continue
        px, py = p[0] - mx, p[1] - my
        t = (px * dy - py * dx) / denom
        s = (px * ny - py * nx) / denom
        if t > 1e-3 and -1e-6 <= s <= 1.0 + 1e-6:
            hits.append(t)
    depth = min(hits) if hits else max((p[0] - mx) * nx + (p[1] - my) * ny for p in outline)
    stand = max(depth / 2, depth - BACK_MM)
    storey = next(s for s in project["storeys"] if s["id"] == room["storey"])
    eye = storey["elevation_mm"] + EYE_MM
    side = 0.0  # where along the window edge the next windowed edge lies: -1, 0 or +1
    others = sorted((k for k in width if k != edge), key=lambda k: (-width[k], k))
    if others:
        (px, py), (qx, qy) = _edges(outline)[others[0]]
        along = ((px + qx) / 2 - mx) * ux + ((py + qy) / 2 - my) * uy
        side = 0.0 if abs(along) < 1 else math.copysign(1.0, along)
    camera = (mx + nx * stand - ux * side * length / 4,
              my + ny * stand - uy * side * length / 4, eye)  # fmt: skip
    target = (mx + ux * side * length / 8, my + uy * side * length / 8, eye)
    return {"camera_location_m": tuple(round(v / 1000, 4) for v in camera),
            "camera_target_m": tuple(round(v / 1000, 4) for v in target),
            "lens_mm": LENS_MM, "edge": edge,
            "window_ids": sorted(w["id"] for w, _ in windows)}  # fmt: skip
