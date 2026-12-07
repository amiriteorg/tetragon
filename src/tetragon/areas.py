"""Revit's Area Plan, Gross Building scheme: each level's floor area to the outside of its
exterior walls and the middle of its party walls, the measuring rule BR18 (Bilag 2) gives for a
building's areas.

A level's exterior and party walls are chained end to end into closed loops. Each loop's centre
line is set out to its walls' outer faces (half a wall's thickness; nothing for a party wall,
measured to its middle). A loop inside another is a courtyard: its walls' outer faces are on
its side, and its area is taken off. Walls that don't close a loop are reported, never guessed
round. Standard library only, but for the level a plan shows (tetragon.placing).
"""

import math

TOLERANCE_MM = 1.0


def signed_area(ring):
    return (
        sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, [*ring[1:], ring[0]], strict=True)) / 2
    )


def inside(point, ring):
    x, y = point
    hit = False
    for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def bounding(wall):
    """Whether a wall bounds the gross area: an exterior wall, a party wall to a neighbour
    among them. An interior party wall (between two flats) is inside the area."""
    return wall.get("role", "exterior") == "exterior"


def loops(walls, tolerance=TOLERANCE_MM):
    """The walls chained end to end into closed loops: ([[(wall, start, end)], ...], the ids of
    walls in no loop). A node where more than two walls meet ends a chain."""
    nodes = []

    def node(point):
        for i, other in enumerate(nodes):
            if math.dist(point, other) <= tolerance:
                return i
        nodes.append(tuple(point))
        return len(nodes) - 1

    ends = {w["id"]: (node(w["start"][:2]), node(w["end"][:2])) for w in walls}
    at = {}
    for w in walls:
        for n in ends[w["id"]]:
            at.setdefault(n, []).append(w)
    by_id = {w["id"]: w for w in walls}
    used, found = set(), []
    for first in walls:
        if first["id"] in used or ends[first["id"]][0] == ends[first["id"]][1]:
            continue
        chain, start, here, wall = [], ends[first["id"]][0], ends[first["id"]][1], first
        chain.append((wall, nodes[start], nodes[here]))
        seen = {wall["id"]}
        while here != start:
            nxt = [w for w in at.get(here, []) if w["id"] not in seen]
            if len(at.get(here, [])) != 2 or len(nxt) != 1:
                chain = None
                break
            wall = nxt[0]
            a, b = ends[wall["id"]]
            there = b if a == here else a
            chain.append((wall, nodes[here], nodes[there]))
            seen.add(wall["id"])
            here = there
        if chain:
            used |= seen
            found.append(chain)
    loose = sorted(set(by_id) - used)
    return found, loose


def _offset_ring(chain, outward_sign):
    """The loop's polygon set out from its centre line: each wall by half its thickness (none
    for a party wall) to the side `outward_sign` says (+1: right of travel)."""
    lines = []
    for wall, a, b in chain:
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        nx, ny = dy / length * outward_sign, -dx / length * outward_sign
        d = 0.0 if wall.get("party_wall") else wall["thickness_mm"] / 2
        lines.append(((a[0] + nx * d, a[1] + ny * d), (dx, dy)))
    ring = []
    for (p, u), (q, v) in zip([lines[-1], *lines[:-1]], lines, strict=True):
        cross = u[0] * v[1] - u[1] * v[0]
        if abs(cross) < 1e-9:  # straight on: the joint is where the next wall's line starts
            ring.append(q)
            continue
        t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / cross
        ring.append((p[0] + u[0] * t, p[1] + u[1] * t))
    return ring


def level_area(walls):
    """A level's gross area from its walls: {"area_m2", "outlines" (outer rings), "courtyards"
    (rings taken off), "loose" (bounding walls in no loop)}."""
    bounding_walls = [w for w in walls if bounding(w)]
    chains, loose = loops(bounding_walls)
    centres = [[a for _, a, _ in chain] for chain in chains]
    outlines, courtyards = [], []
    for chain, centre in zip(chains, centres, strict=True):
        hole = any(
            other is not centre and inside(centre[0], other) and abs(signed_area(other))
            > abs(signed_area(centre))
            for other in centres
        )  # fmt: skip
        # Travelling anticlockwise, the outside is to the right; a courtyard's outer faces are
        # on its own side, inside its centre line.
        ccw = signed_area(centre) > 0
        sign = (1 if ccw else -1) * (-1 if hole else 1)
        ring = _offset_ring(chain, sign)
        (courtyards if hole else outlines).append(ring)
    area = sum(abs(signed_area(r)) for r in outlines) - sum(abs(signed_area(r)) for r in courtyards)
    return {
        # None where no walls close a loop (a roof storey's dormer cheeks): not measured.
        "area_m2": round(area / 1e6, 2) if outlines else None,
        "outlines": outlines,
        "courtyards": courtyards,
        "loose": loose,
    }


def gross_areas(project):
    """Each level's gross area, lowest first: [{"storey", "name", "area_m2", "loose"}], for the
    levels with walls."""
    out = []
    for storey in sorted(project.get("storeys", []), key=lambda s: s["elevation_mm"]):
        walls = [
            e for e in project.get("elements", [])
            if e["kind"] == "wall" and e["storey"] == storey["id"]
        ]  # fmt: skip
        if not walls:
            continue
        measured = level_area(walls)
        out.append({"storey": storey["id"], "name": storey["name"],
                    "area_m2": measured["area_m2"], "loose": measured["loose"]})  # fmt: skip
    return out


# ---------------------------------------------------------------- area plans

# Revit's Area Plan drawn: a floor plan in an area scheme shows its level's areas, their
# boundary lines violet as Revit's <Area Boundary> lines, and an area tag in each, in the
# sheet's text colour: its type and its area. Paper mm.
SCHEMES = {"gross": "Gross Building"}
AREA_TYPES = {"gross": "Gross Building Area"}
BOUNDARY_COLOR = "#7f3fbf"
BOUNDARY_MM = 0.35
TAG_MM = 2.5


def _edge_distance(point, rings):
    best = math.inf
    for ring in rings:
        for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]], strict=True):
            dx, dy = x1 - x0, y1 - y0
            length = dx * dx + dy * dy
            t = (
                0.0
                if not length
                else max(0.0, min(1.0, ((point[0] - x0) * dx + (point[1] - y0) * dy) / length))
            )
            best = min(best, math.dist(point, (x0 + t * dx, y0 + t * dy)))
    return best


def tag_point(ring, holes=()):
    """Where an area's tag goes: its centroid where that lies in it, clear of its courtyards
    and a fifth of the way across from its edges; else the point of a 24 × 24 grid over it
    farthest from its edges."""

    def within(p):
        return inside(p, ring) and not any(inside(p, h) for h in holes)

    a = signed_area(ring)
    cx = sum((p[0] + q[0]) * (p[0] * q[1] - q[0] * p[1])
             for p, q in zip(ring, [*ring[1:], ring[0]], strict=True)) / (6 * a)  # fmt: skip
    cy = sum((p[1] + q[1]) * (p[0] * q[1] - q[0] * p[1])
             for p, q in zip(ring, [*ring[1:], ring[0]], strict=True)) / (6 * a)  # fmt: skip
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    span = min(max(xs) - min(xs), max(ys) - min(ys))
    rings = [ring, *holes]
    if within((cx, cy)) and _edge_distance((cx, cy), rings) >= span / 5:
        return (cx, cy)
    steps = 24
    grid = [
        (min(xs) + (max(xs) - min(xs)) * (i + 0.5) / steps,
         min(ys) + (max(ys) - min(ys)) * (j + 0.5) / steps)
        for i in range(steps) for j in range(steps)
    ]  # fmt: skip
    inner = [p for p in grid if within(p)]
    return max(inner, key=lambda p: _edge_distance(p, rings)) if inner else (cx, cy)


def area_plan(project, drawing):
    """The areas a floor plan in an area scheme shows, or None for a view in none:
    {"scheme", "type", "boundaries": [rings, outlines then courtyards], "tags": [{"area_m2",
    "point", "lines"}], "loose": [the ids of bounding walls in no loop]}."""
    from tetragon.placing import plan_level

    scheme = drawing.get("area_scheme")
    if not scheme or drawing.get("kind") != "plan":
        return None
    storey = plan_level(project.get("storeys", []), drawing.get("position_mm", 0))
    walls = [
        e for e in project.get("elements", [])
        if storey and e["kind"] == "wall" and e["storey"] == storey["id"]
    ]  # fmt: skip
    measured = level_area(walls) if walls else {"outlines": [], "courtyards": [], "loose": []}
    tags = []
    for ring in measured["outlines"]:
        holes = [h for h in measured["courtyards"] if inside(h[0], ring)]
        net = abs(signed_area(ring)) - sum(abs(signed_area(h)) for h in holes)
        area = round(net / 1e6, 2)
        tags.append({"area_m2": area, "point": tag_point(ring, holes),
                     "lines": [AREA_TYPES[scheme], f"{area:.2f} m²"]})  # fmt: skip
    return {
        "scheme": scheme,
        "type": AREA_TYPES[scheme],
        "boundaries": [*measured["outlines"], *measured["courtyards"]],
        "tags": tags,
        "loose": measured["loose"],
    }


def plan_svg(plan, paper, fallback=None, closed=True):
    """An area plan on its sheet: its boundary lines and a tag in each area, its lines centred
    on its point, haloed white as room labels are. `paper(x, y)` places a plan point;
    `fallback`, a paper point, says there when no area is measured. `closed`: the boundaries
    are rings (else polylines, as a crop region cuts them)."""
    import html

    out = [f'<g class="area-plan" data-scheme="{plan["scheme"]}">']
    if plan["boundaries"]:
        d = " ".join(
            "M "
            + " L ".join(f"{x:.3f},{y:.3f}" for x, y in (paper(*p[:2]) for p in ring))
            + (" Z" if closed else "")
            for ring in plan["boundaries"]
        )
        out.append(
            f'<path class="area-boundary" d="{d}" fill="none" stroke="{BOUNDARY_COLOR}" '
            f'stroke-width="{BOUNDARY_MM}" stroke-linejoin="round"/>'
        )
    tags = [(paper(*t["point"]), t["lines"]) for t in plan["tags"]]
    if not tags and fallback is not None:
        tags = [(fallback, [plan["type"], "not measured: no exterior walls close a loop"])]
    for (x, y), lines in tags:
        for i, line in enumerate(lines):
            out.append(
                f'<text class="area-tag" x="{x:.3f}" y="{y + (i - 0.5) * 1.4 * TAG_MM:.3f}" '
                f'text-anchor="middle" font-size="{TAG_MM}" '
                f'paint-order="stroke" stroke="white" stroke-width=".85" '
                f'stroke-linejoin="round">{html.escape(line)}</text>'
            )
    return "".join(out) + "</g>"
