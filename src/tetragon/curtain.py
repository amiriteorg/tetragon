"""Revit's curtain walls: a wall whose body is a grid of glass panels between mullions.

A wall with `curtain` (models.CurtainGrid) is a curtain wall. Its grid divides it into equal
bays no wider than `u_spacing_mm` along it and equal rows no taller than `v_spacing_mm`, as
Revit's Maximum Spacing layout does, or at grid lines placed by hand (`u_lines_mm`,
`v_lines_mm`: Revit's Curtain Grid on a type whose Layout is None). Mullions `mullion_width_mm` wide and the wall's
thickness deep stand on every grid line and round the edge. Glass panels `panel_mm` thick
fill the cells, centred in the wall.

A cell listed in the grid's `panels` (models.CurtainPanel) is a Solid panel, an opaque
spandrel the glass's thickness, or Empty, no panel at all: Revit's System Panel Solid and
Empty System Panel. A bay listed in the grid's `doors` (models.CurtainDoor) is Revit's door
panel: below the first
grid line at DOOR_MIN_MM or above (the door head; the wall's top if none is) its glass and
horizontal mullions give way to a glazed door, its frame from the floor to the head mullion.

layout gives the parts in the wall's own frame: x along it from its start, y through it
(+ to its left), z up from its base. The builder (freecad_native.curtain_shape) and the
material roles (render_mesh.material_role: the panels come first, then the mullions) share it.
"""

from __future__ import annotations

import math

DOOR_MIN_MM = 2000.0  # a door panel reaches the first grid line at least this high
DOOR_STILE_MM = 70.0  # a door leaf's stiles and top rail
DOOR_BOTTOM_MM = 180.0  # its bottom rail
DOOR_DEPTH_MM = 50.0  # its frame's depth


def divisions(total, spacing):
    """Equal parts no longer than `spacing` that make up `total`: their boundaries."""
    n = max(1, math.ceil(total / spacing - 1e-9))
    return [total * i / n for i in range(n + 1)]


def grid_lines(total, spacing, layout="maximum_spacing", number=None, lines=None):
    """Grid lines over `total`, both ends included, as Revit's curtain type lays them out:
    placed by hand (`lines`), Maximum Spacing (equal parts no larger than `spacing`), Fixed
    Distance (parts of `spacing` from the start, the remainder last) or Fixed Number
    (`number` equal parts)."""
    total = float(total)
    if lines is not None:
        return [0.0, *(float(x) for x in lines), total]
    if layout == "fixed_number":
        return [total * i / number for i in range(number + 1)]
    if layout == "fixed_distance":
        n = math.floor(total / spacing + 1e-9)
        cuts = [spacing * i for i in range(n + 1)]
        return cuts if total - cuts[-1] < 1e-6 else [*cuts, total]
    return divisions(total, spacing)


def u_lines(wall):
    """A curtain wall's grid lines along it, its ends included (grid_lines)."""
    grid = wall["curtain"]
    return grid_lines(math.dist(wall["start"][:2], wall["end"][:2]), grid["u_spacing_mm"],
                      grid.get("u_layout", "maximum_spacing"), grid.get("u_number"),
                      grid.get("u_lines_mm"))  # fmt: skip


def v_lines(wall):
    """A curtain wall's grid lines up it, its base and top included (grid_lines)."""
    grid = wall["curtain"]
    return grid_lines(wall["height_mm"], grid["v_spacing_mm"],
                      grid.get("v_layout", "maximum_spacing"), grid.get("v_number"),
                      grid.get("v_lines_mm"))  # fmt: skip


def bays(wall):
    """How many bays a curtain wall's grid divides it into."""
    return len(u_lines(wall)) - 1


def door_head(wall):
    """The height of a door panel's head: the first grid line at DOOR_MIN_MM or above, or
    the wall's top."""
    zs = v_lines(wall)
    return next((z for z in zs if z >= DOOR_MIN_MM), wall["height_mm"])


def _cross(p, d, q, e):
    """Where the line through p along d crosses the line through q along e."""
    den = d[0] * e[1] - d[1] * e[0]
    t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
    return (p[0] + d[0] * t, p[1] + d[1] * t)


def corner_post(kind, size, point, a, ta, b, tb, plate=60.0):
    """Revit's corner mullion where two curtain walls' centre lines meet at `point`, running
    away from it along unit directions `a` and `b`, `ta` and `tb` thick: (outline, stop_a,
    stop_b), its plan outline and how far from the point each wall's panels stop.

    quad: Quad Corner Mullion, a square `size` across on the point, square to wall a, each
    wall's panels meeting a side of it.
    l: L Corner Mullion, the panels meeting its legs' ends: each wall's band, its own thickness
    deep, from the mitred joint out `size` (the Leg) from the point along it.
    trapezoid: Trapezoid Corner Mullion, the panels meeting its sides: a side square to each
    wall, the wall's thickness deep (the Depth), `size` (the Center Width) apart across the
    corner's middle; on a square corner its outer and inner faces are parallel.
    v: V Corner Mullion, the panels meeting its legs' sides: a leg `plate` thick square to each
    wall across its end, the two meeting in a V whose point is at the inner joint (where
    the walls' inside faces cross); each runs `size` (the Leg) out from there, through the
    wall's thickness to its outside face when left at the thickness.
    A leg or width too short to clear the joint where the walls' faces cross grows until the
    panels stop 1 mm past it."""
    na = (-a[1], a[0])
    if na[0] * b[0] + na[1] * b[1] < 0:
        na = (-na[0], -na[1])  # towards the corner's inside
    nb = (-b[1], b[0])
    if nb[0] * a[0] + nb[1] * a[1] < 0:
        nb = (-nb[0], -nb[1])

    def off(d, n, t, s, side):  # the point s along d, side * t/2 across
        return (point[0] + d[0] * s + n[0] * side * t / 2,
                point[1] + d[1] * s + n[1] * side * t / 2)  # fmt: skip

    if kind == "quad":
        h = size / 2
        return [off(a, na, size, s, side) for s, side in ((-h, -1), (h, -1), (h, 1), (-h, 1))], h, h
    inner = _cross(off(a, na, ta, 0, 1), a, off(b, nb, tb, 0, 1), b)
    outer = _cross(off(a, na, ta, 0, -1), a, off(b, nb, tb, 0, -1), b)

    def clear(d):
        return max((q[0] - point[0]) * d[0] + (q[1] - point[1]) * d[1] for q in (inner, outer)) + 1

    if kind == "l":
        sa, sb = max(size, clear(a)), max(size, clear(b))
        outline = [outer, off(a, na, ta, sa, -1), off(a, na, ta, sa, 1), inner,
                   off(b, nb, tb, sb, 1), off(b, nb, tb, sb, -1)]  # fmt: skip
        return outline, sa, sb
    if kind == "v":
        ia = (inner[0] - point[0]) * a[0] + (inner[1] - point[1]) * a[1]
        ib = (inner[0] - point[0]) * b[0] + (inner[1] - point[1]) * b[1]
        h = plate / 2
        # Each leg's two sides, square to its wall, `plate` apart round the inner joint.
        near_a, far_a = off(a, na, 0, ia - h, 0), off(a, na, 0, ia + h, 0)
        near_b, far_b = off(b, nb, 0, ib - h, 0), off(b, nb, 0, ib + h, 0)
        notch = _cross(near_a, na, near_b, nb)  # inside the V, towards the corner
        point_ = _cross(far_a, na, far_b, nb)  # the V's point, on the inside

        def leg_end(side, n):
            # Along a leg's side (through `side`, along n) to `size` out from the inner joint,
            # and at least 1 mm past the notch.
            reach = max(size, (inner[0] - notch[0]) * n[0] + (inner[1] - notch[1]) * n[1] + 1)
            t = (inner[0] - side[0]) * n[0] + (inner[1] - side[1]) * n[1] - reach
            return (side[0] + n[0] * t, side[1] + n[1] * t)

        outline = [point_, leg_end(far_a, na), leg_end(near_a, na), notch,
                   leg_end(near_b, nb), leg_end(far_b, nb)]  # fmt: skip
        return outline, ia + h, ib + h
    half = math.acos(max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1]))) / 2
    s = size / (2 * math.sin(half))
    sa, sb = max(s, clear(a)), max(s, clear(b))
    outline = [off(a, na, ta, sa, -1), off(a, na, ta, sa, 1),
               off(b, nb, tb, sb, 1), off(b, nb, tb, sb, -1)]  # fmt: skip
    return outline, sa, sb


def curtain_corners(wall, others):
    """Where curtain wall `wall` meets another curtain wall's end at an angle (more than 10
    degrees off straight on): {"start": mm, "end": mm} how far short of each end its panels
    stop, with no edge mullion of its own there (0 where it keeps it), and "build": [(end,
    outline)] the corner mullions it builds, each a plan outline in the wall's frame (x along
    it from its start, y to its left). Two walls whose grids take the same corner mullion
    (CurtainGrid.corner_mullion "quad", "l", "trapezoid" or "v", corner_post) share one, sized
    by the grid of the one whose id sorts first (corner_mullion_mm, else the larger thickness
    as a quad's side, an L's or V's legs and a trapezoid's stops; a V's legs its mullion
    width thick), which builds it. Any other pair
    meet as an L: the one sorting first keeps its edge mullion and the other stops at its
    face, so their mullions never cross."""
    out = {"start": 0.0, "end": 0.0, "build": []}
    if wall.get("arc_mm"):
        return out
    kind = (wall.get("curtain") or {}).get("corner_mullion", "none")
    (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
    length = math.hypot(bx - ax, by - ay)
    u = ((bx - ax) / length, (by - ay) / length)
    for end, point, away in (("start", (ax, ay), u), ("end", (bx, by), (-u[0], -u[1]))):
        for other in others:
            if other["id"] == wall["id"] or not other.get("curtain") or other.get("arc_mm"):
                continue
            (cx, cy), (dx, dy) = other["start"][:2], other["end"][:2]
            near = min(math.dist(point, (cx, cy)), math.dist(point, (dx, dy)))
            if near > 1:
                continue
            run = math.hypot(dx - cx, dy - cy)
            sine = abs((bx - ax) * (dy - cy) - (by - ay) * (dx - cx)) / (length * run)
            if sine < 0.17:  # within 10 degrees of straight on: no corner
                continue
            first = wall["id"] < other["id"]
            if kind != "none" and other["curtain"].get("corner_mullion", "none") == kind:
                sign = 1 if math.dist(point, (cx, cy)) <= math.dist(point, (dx, dy)) else -1
                there = ((dx - cx) * sign / run, (dy - cy) * sign / run)
                lead, follow = (wall, other) if first else (other, wall)
                da, db = (away, there) if first else (there, away)
                size = lead["curtain"].get("corner_mullion_mm") or max(
                    wall["thickness_mm"], other["thickness_mm"]
                )
                if kind == "trapezoid" and not lead["curtain"].get("corner_mullion_mm"):
                    half = math.acos(max(-1.0, min(1.0, da[0] * db[0] + da[1] * db[1]))) / 2
                    size *= 2 * math.sin(half)  # its sides stop the thickness from the point
                outline, sa, sb = corner_post(kind, size, point, da, lead["thickness_mm"],
                                              db, follow["thickness_mm"],
                                              lead["curtain"]["mullion_width_mm"])  # fmt: skip
                out[end] = sa if first else sb
                if first:
                    local = [((x - ax) * u[0] + (y - ay) * u[1],
                              (y - ay) * u[0] - (x - ax) * u[1]) for x, y in outline]  # fmt: skip
                    out["build"].append((end, local))
            elif not first:
                out[end] = other["thickness_mm"] / 2  # stop at the other wall's face
            break
    return out


def layout(wall, corners=None):
    """{"panels": [(x0, x1, z0, z1)], "mullions": [(x0, x1, z0, z1)], "doors": [door], "depth",
    "panel", "solid": [(x0, x1, z0, z1)]}: a curtain wall's glass panels and mullions in its
    frame, its door panels' glass among the panels and their frames among the mullions, and
    its Solid panels (the grid's `panels`; Empty cells have none). Vertical mullions run the full
    height; horizontal ones run between them. A door is {"bay", "x0", "x1", "z1", "leaves",
    "hinge", "swing"}: its opening between the mullions, from the floor to the head mullion.
    `corners` (curtain_corners) stop an end's panels short where a corner mullion or another
    wall's edge mullion stands, the wall keeping no edge mullion there; the corner mullions
    it builds itself are "posts", plan outlines in its frame."""
    grid = wall["curtain"]
    length = math.dist(wall["start"][:2], wall["end"][:2])
    height = wall["height_mm"]
    w = grid["mullion_width_mm"]
    xs, zs = u_lines(wall), v_lines(wall)
    doors = {d["bay"]: d for d in grid.get("doors", [])}
    # Revit's panel types: a cell's own (bay, row), else its bay's (bay, None), else glass.
    kinds = {(p["bay"], p.get("row")): p["panel"] for p in grid.get("panels", [])}
    head = door_head(wall)

    def span(at, total):
        """A mullion centred on its grid line; one on the edge stands whole inside it."""
        low, high = at - w / 2, at + w / 2
        if low < 0:
            return 0.0, w
        if high > total:
            return total - w, total
        return low, high

    xm = [span(x, length) for x in xs]
    zm = [span(z, height) for z in zs]
    corners = corners or {"start": 0.0, "end": 0.0, "build": []}
    edges = [True] * len(xm)  # the verticals the wall keeps
    if corners["start"]:  # a corner: no edge mullion, the panels stopping short of it
        xm[0], edges[0] = (0.0, corners["start"]), False
    if corners["end"]:
        xm[-1], edges[-1] = (length - corners["end"], length), False
    mullions = [(a, b, 0.0, height) for (a, b), keep in zip(xm, edges, strict=True) if keep]
    panels, frames, opened, solid = [], [], [], []
    for bay, ((_, left), (right, _)) in enumerate(zip(xm, xm[1:], strict=False)):
        door = doors.get(bay)
        top = span(head, height)[0] if door else 0.0  # the head mullion's underside
        for row, ((_, low), (high, _)) in enumerate(zip(zm, zm[1:], strict=False)):
            if high <= top + 1e-6:
                continue  # the door's
            kind = kinds.get((bay, row)) or kinds.get((bay, None)) or "glass"
            if kind == "glass":
                panels.append((left, right, low, high))
            elif kind == "solid":
                solid.append((left, right, low, high))
        mullions += [(left, right, a, b) for a, b in zm if not door or a >= top - 1e-6]
        if door:
            opened.append({"bay": bay, "x0": left, "x1": right, "z1": top,
                           "leaves": door.get("leaves", 1), "hinge": door.get("hinge", "left"),
                           "swing": door.get("swing", "out")})  # fmt: skip
            glass, rails = _door_leaf(left, right, top, door.get("leaves", 1))
            panels += glass
            frames += rails
    posts = [outline for _, outline in corners["build"]]
    return {"panels": panels, "mullions": mullions + frames, "doors": opened,
            "depth": wall["thickness_mm"], "panel": grid["panel_mm"],
            "frames": len(frames), "solid": solid, "posts": posts}  # fmt: skip


def _door_leaf(left, right, top, leaves):
    """A door panel's glass [(x0, x1, z0, z1)] and leaf frames (stiles and rails), one leaf or
    two meeting in the middle."""
    s, b = DOOR_STILE_MM, DOOR_BOTTOM_MM
    edges = [left, (left + right) / 2, right] if leaves == 2 else [left, right]
    glass, rails = [], []
    for x0, x1 in zip(edges, edges[1:], strict=False):
        rails += [(x0, x0 + s, 0.0, top), (x1 - s, x1, 0.0, top),
                  (x0 + s, x1 - s, top - s, top), (x0 + s, x1 - s, 0.0, b)]  # fmt: skip
        glass.append((x0 + s, x1 - s, b, top - s))
    return glass, rails


def door_specs(wall):
    """A curtain wall's door panels as door records a plan's swing reads
    (opening_layout.door_swings): offset, width, height, leaves, hinge and swing, no frame."""
    out = []
    for door in layout(wall)["doors"]:
        out.append({"id": f"{wall['id']}-door{door['bay']}", "kind": "door",
                    "storey": wall.get("storey"), "host": wall["id"], "offset_mm": door["x0"],
                    "width_mm": door["x1"] - door["x0"], "height_mm": door["z1"],
                    "frame_mm": 0.0, "leaves": door["leaves"], "hinge": door["hinge"],
                    "swing": door["swing"], "door_type": "glazed"})  # fmt: skip
    return out


def panel_count(wall):
    return len(layout(wall)["panels"])
