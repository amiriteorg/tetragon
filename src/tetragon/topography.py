"""Revit's Toposurface: a site's ground from surveyed points (x, y, z in model mm), triangulated
(Delaunay) into a surface, and its contour lines.

Standard library only: the FreeCAD builder makes the toposurface's solid from triangles() and
outline(); site plans draw contours() over it.
"""

from __future__ import annotations

import math

MOST_POINTS = 2000


def _circumcircle(a, b, c):
    """(centre x, centre y, radius squared) of the circle through three plan points, or None
    for points in a line."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d  # fmt: skip
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d  # fmt: skip
    return ux, uy, (ax - ux) ** 2 + (ay - uy) ** 2


def triangles(points):
    """The Delaunay triangulation of points' plan positions (Bowyer-Watson): index triples,
    each anticlockwise in plan. Points must be at least three, not all in a line, and apart."""
    plan = [(float(p[0]), float(p[1])) for p in points]
    if len(plan) < 3:
        raise ValueError("A toposurface needs three points or more")
    if len(plan) > MOST_POINTS:
        raise ValueError(f"A toposurface has at most {MOST_POINTS} points")
    if len(set((round(x, 1), round(y, 1)) for x, y in plan)) != len(plan):
        raise ValueError("A toposurface's points stand apart in plan: two share a place")
    xs, ys = [p[0] for p in plan], [p[1] for p in plan]
    span = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    # A super-triangle round them all, its corners the last three points.
    big = 20 * span
    work = [*plan, (mx - big, my - big), (mx + big, my - big), (mx, my + big)]
    n = len(plan)
    super_tri = (n, n + 1, n + 2)
    circles = {super_tri: _circumcircle(*(work[i] for i in super_tri))}
    for i, (px, py) in enumerate(plan):
        bad = [
            t for t, c in circles.items() if c and (px - c[0]) ** 2 + (py - c[1]) ** 2 < c[2] - 1e-9
        ]
        edges = {}
        for t in bad:
            for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                key = tuple(sorted(e))
                edges[key] = edges.get(key, 0) + 1
        for t in bad:
            circles.pop(t, None)
        for (a, b), count in edges.items():
            if count == 1:
                t = (a, b, i)
                circle = _circumcircle(work[a], work[b], work[i])
                if circle is not None:
                    circles[t] = circle
    out = []
    for t in circles:
        if max(t) >= n:
            continue
        (ax, ay), (bx, by), (cx, cy) = (plan[i] for i in t)
        if (bx - ax) * (cy - ay) - (by - ay) * (cx - ax) < 0:
            t = (t[0], t[2], t[1])
        out.append(t)
    if not out:
        raise ValueError("A toposurface's points can't all lie in a line")
    return out


def outline(tris):
    """The triangulation's boundary as edges (i, j) running anticlockwise round it."""
    count = {}
    for t in tris:
        for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            count[e] = count.get(e, 0) + 1
    return [e for e in count if (e[1], e[0]) not in count]


def contours(points, tris, interval_mm=500.0):
    """Contour lines every `interval_mm` across the surface: [(height, (x, y), (x, y))], a
    segment per triangle each crosses."""
    if interval_mm <= 0:
        raise ValueError("A contour interval is above 0")
    zs = [float(p[2]) for p in points]
    first = math.ceil(min(zs) / interval_mm) * interval_mm
    tri_spans = [
        (t, min(zs[t[0]], zs[t[1]], zs[t[2]]), max(zs[t[0]], zs[t[1]], zs[t[2]])) for t in tris
    ]
    out = []
    level = first
    z_max = max(zs)
    while level <= z_max + 1e-9:
        for t, lo, hi in tri_spans:
            if level < lo or level > hi:
                continue
            crossings = []
            for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                za, zb = zs[a], zs[b]
                # A point at the level counts as above it, so a contour through a surveyed
                # point is drawn once, not lost.
                if (za >= level) != (zb >= level):
                    s = (level - za) / (zb - za)
                    crossings.append((points[a][0] + s * (points[b][0] - points[a][0]),
                                      points[a][1] + s * (points[b][1] - points[a][1])))  # fmt: skip
            # Two crossings make a segment; where they meet at a point (a summit) there is none.
            if len(crossings) == 2 and math.dist(*crossings) > 1e-6:
                out.append((round(level, 3), crossings[0], crossings[1]))
        level += interval_mm
    return out


def height_at(points, tris, x, y):
    """The surface's height at a plan point (linear across its triangle), or None off it."""
    for t in tris:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (points[i][:3] for i in t)
        d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(d) < 1e-12:
            continue
        u = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / d
        v = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / d
        w = 1 - u - v
        if min(u, v, w) >= -1e-9:
            return u * az + v * bz + w * cz
    return None


def contours_svg(project, to_paper):
    """A site plan's contour lines over its toposurfaces: thin every interval, wider every
    fifth (an index contour), their heights in levels' frame. `to_paper` maps a model point
    (x, y) to paper."""
    storeys = {s["id"]: s["elevation_mm"] for s in project.get("storeys", [])}
    body = []
    for element in project.get("elements", []):
        if element["kind"] != "toposurface":
            continue
        base = storeys.get(element["storey"], 0.0)
        points = [(x, y, base + z) for x, y, z in element["points"]]
        interval = element.get("contour_interval_mm", 500)
        for height, a, b in contours(points, triangles(points), interval):
            index = abs(round(height / interval)) % 5 == 0
            (x0, y0), (x1, y1) = to_paper(a), to_paper(b)
            body.append(
                f'<path class="contour{" index" if index else ""}" '
                f'd="M{x0:.3f},{y0:.3f} L{x1:.3f},{y1:.3f}" stroke="#7a6a4f" '
                f'stroke-width="{0.25 if index else 0.13}" fill="none"/>'
            )
    return f'<g class="contours">{"".join(body)}</g>' if body else ""


def sampled_points(site, terrain_at, box_mm, spacing_mm, base_mm=0.0):
    """Survey points sampled from a terrain model over a plan box (x0, y0, x1, y1, model mm)
    every `spacing_mm`: each grid point's height from `terrain_at(easting, northing)` (DVR90
    metres, or None where it has no data; skipped), placed in the model by its site
    (coordinates.map_to_model) and given above `base_mm` (its level's elevation)."""
    from tetragon.coordinates import map_to_model, model_to_map

    x0, y0, x1, y1 = box_mm
    if spacing_mm <= 0 or x1 <= x0 or y1 <= y0:
        raise ValueError("Sample a box with its lows first, at a spacing above 0")
    columns = int((x1 - x0) // spacing_mm) + 1
    rows = int((y1 - y0) // spacing_mm) + 1
    if columns * rows > MOST_POINTS:
        raise ValueError(f"{columns * rows} points: at most {MOST_POINTS}; sample further apart")
    points = []
    for row in range(rows):
        for column in range(columns):
            x, y = x0 + column * spacing_mm, y0 + row * spacing_mm
            easting, northing, _ = model_to_map(site, (x, y, 0.0))
            height = terrain_at(easting, northing)
            if height is None:
                continue
            z = map_to_model(site, (easting, northing, height))[2] - base_mm
            points.append((round(x, 1), round(y, 1), round(z, 1)))
    return points


def survey_box(elements, margin_mm):
    """The plan box (x0, y0, x1, y1) round a project's elements' plan points, `margin_mm` clear
    of them."""
    from tetragon.model_groups import plan_points

    found = [p for e in elements if e["kind"] != "toposurface" for p in plan_points(e)]
    if not found:
        raise ValueError("The project has no elements to survey the ground round")
    xs, ys = [p[0] for p in found], [p[1] for p in found]
    return (min(xs) - margin_mm, min(ys) - margin_mm, max(xs) + margin_mm, max(ys) + margin_mm)
