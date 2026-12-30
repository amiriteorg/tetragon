"""Deterministic drafting checks, in local millimetres; not a structural assessment."""

import math
from collections import defaultdict

from tetragon.models import Door, Opening, Project, Wall


def point_distance(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    t = max(
        0, min(1, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / (dx * dx + dy * dy))
    )
    return math.dist(point, (start[0] + t * dx, start[1] + t * dy))


def doubled_walls(walls, tolerance=25):
    """Pairs of ids of straight walls where one runs inside the other, in plan and in height:
    Revit's "highlighted walls overlap". Walls of different phases or design options may."""
    pairs = []
    standing = [w for w in walls if not w.arc_mm and w.phase_demolished == "none"]
    for i, a in enumerate(standing):
        for b in standing[i + 1 :]:
            if (
                a.storey != b.storey
                or min(a.base_mm + a.height_mm, b.base_mm + b.height_mm)
                <= max(a.base_mm, b.base_mm) + tolerance
                or a.design_option
                and b.design_option
                and a.design_option != b.design_option
            ):
                continue
            inner, outer = sorted((a, b), key=lambda w: math.dist(w.start, w.end))
            if all(
                point_distance(p, outer.start, outer.end) <= tolerance
                for p in (inner.start, inner.end)
            ):
                pairs.append((a.id, b.id))
    return pairs


def rooms_through_walls(rooms, walls, reach=500):
    """Pairs of (room id, wall id) where a room's outline runs through a straight wall of its
    storey, from beyond one face to beyond the other. Within `reach` mm of the wall's end it
    doesn't count: a wall that ends in the next one's thickness crosses that one's face there."""
    standing = [
        w
        for w in walls
        if not w.arc_mm
        and w.phase_demolished == "none"
        and w.height_mm >= 1500
        and w.start != w.end
    ]
    pairs = []
    for room in rooms:
        edges = list(zip(room.outline, room.outline[1:] + room.outline[:1], strict=True))
        for wall in standing:
            if wall.storey != room.storey:
                continue
            (x, y), length = wall.start, math.dist(wall.start, wall.end)
            ux, uy = (wall.end[0] - x) / length, (wall.end[1] - y) / length
            for (ax, ay), (bx, by) in edges:
                a, b = (ay - y) * ux - (ax - x) * uy, (by - y) * ux - (bx - x) * uy
                if a * b >= 0 or min(abs(a), abs(b)) <= wall.thickness_mm / 2 + 25:
                    continue
                t = a / (a - b)
                along = (ax + t * (bx - ax) - x) * ux + (ay + t * (by - ay) - y) * uy
                if reach < along < length - reach:
                    pairs.append((room.id, wall.id))
                    break
    return pairs


def clip_box(start, end, bounds):
    """Where a closed line segment enters an axis-aligned rectangle, as a fraction along it
    (Liang–Barsky); None if it misses."""
    lo, hi = 0.0, 1.0
    for i in range(2):
        delta = end[i] - start[i]
        if abs(delta) < 1e-9:
            if not bounds[i] <= start[i] <= bounds[i + 2]:
                return None
        else:
            a, b = (bounds[i] - start[i]) / delta, (bounds[i + 2] - start[i]) / delta
            lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
            if lo > hi:
                return None
    return lo


def intersects_box(start, end, bounds):
    """Closed line segment against an axis-aligned rectangle, Liang–Barsky."""
    return clip_box(start, end, bounds) is not None


# A wall end that stops this close to another wall, looking on along the wall, is a drafting
# slip ("short_end"): the walls were meant to meet.
SHORT_REACH_MM = 500.0


_CELL_MM = 2000.0


def nearby(walls, pad_mm):
    """around(storey, point): the walls on that storey that may come within pad_mm of the point
    (a coarse grid, so a check needn't look at every wall from every end)."""
    grid = defaultdict(list)
    for w in walls:
        pad = pad_mm + abs(w.arc_mm)
        (x0, x1), (y0, y1) = sorted((w.start[0], w.end[0])), sorted((w.start[1], w.end[1]))
        for i in range(math.floor((x0 - pad) / _CELL_MM), math.floor((x1 + pad) / _CELL_MM) + 1):
            for j in range(
                math.floor((y0 - pad) / _CELL_MM), math.floor((y1 + pad) / _CELL_MM) + 1
            ):
                grid[w.storey, i, j].append(w)

    def around(storey, point):
        return grid.get(
            (storey, math.floor(point[0] / _CELL_MM), math.floor(point[1] / _CELL_MM)), ()
        )

    return around


def joined_ends(walls, tolerance_mm, around=None):
    """{wall id: (start joined, end joined)}: an end whose point lies on another wall's centre line
    (a corner or a T), where the built wall fills out past its end. `around` is
    nearby(walls, pad >= tolerance_mm), to look only at walls near each end."""
    around = around or (lambda storey, point: walls)
    return {
        wall.id: tuple(
            any(
                w.id != wall.id
                and w.storey == wall.storey
                and point_distance(point, w.start, w.end) <= tolerance_mm
                for w in around(wall.storey, point)
            )
            for point in (wall.start, wall.end)
        )
        for wall in walls
    }


def _footprints(wall, walls, joined, tolerance_mm):
    """Each other straight wall on the wall's storey that stands beside it in height: (id, to its
    local frame, its footprint box there: along from its start, across its centre line). The box
    reaches half the wall's thickness past an end that joins another wall."""
    for other in walls:
        span = math.dist(other.start, other.end)
        if other.id == wall.id or other.storey != wall.storey or other.arc_mm or span < 1e-6:
            continue
        top = min(wall.base_mm + wall.height_mm, other.base_mm + other.height_mm)
        if top - max(wall.base_mm, other.base_mm) <= tolerance_mm:
            continue  # one stands on the other, or they pass at different heights
        vx, vy = (other.end[0] - other.start[0]) / span, (other.end[1] - other.start[1]) / span

        def local(p, other=other, vx=vx, vy=vy):
            dx, dy = p[0] - other.start[0], p[1] - other.start[1]
            return (vx * dx + vy * dy, -vy * dx + vx * dy)

        half = other.thickness_mm / 2
        at_start, at_end = joined.get(other.id, (False, False))
        yield other.id, local, (-half * at_start, -half, span + half * at_end, half)


def short_of(wall, label, walls, tolerance_mm, joined=None):
    """The wall a straight wall's end stops short of, and the gap to its face along the wall:
    (wall id, gap mm, the point on its face) for the nearest wall within SHORT_REACH_MM, else
    None. An end inside
    another wall's footprint (within the tolerance) meets it. Only walls that overlap it in
    height count; curved walls are left out, as ends and as walls ended on. `joined` is
    joined_ends(walls, tolerance_mm), worked out once for a whole check."""
    point, back = (wall.start, wall.end) if label == "start" else (wall.end, wall.start)
    length = math.dist(point, back)
    if wall.arc_mm or length < 1e-6:
        return None
    if joined is None:
        joined = joined_ends(walls, tolerance_mm)
    ux, uy = (point[0] - back[0]) / length, (point[1] - back[1]) / length
    ahead = (point[0] + ux * SHORT_REACH_MM, point[1] + uy * SHORT_REACH_MM)
    nearest = None
    for other, local, box in _footprints(wall, walls, joined, tolerance_mm):
        x, y = local(point)
        if (box[0] - tolerance_mm <= x <= box[2] + tolerance_mm
                and abs(y) <= box[3] + tolerance_mm):  # fmt: skip
            return None
        entry = clip_box((x, y), local(ahead), box)
        if entry is not None and (nearest is None or entry * SHORT_REACH_MM < nearest[1]):
            gap = entry * SHORT_REACH_MM
            hit = [round(point[0] + ux * gap, 1), round(point[1] + uy * gap, 1)]
            nearest = (other, round(gap, 1), hit)
    return nearest


def check_layout(project: Project, tolerance_mm=5.0):
    if not math.isfinite(tolerance_mm) or not 0 <= tolerance_mm <= 100:
        raise ValueError("Layout tolerance must be 0–100 mm")
    walls = [e for e in project.elements if isinstance(e, Wall)]
    indexed = {w.id: w for w in walls}
    issues = []
    interiors = [w for w in walls if w.role == "interior"]

    def supported(wall, point):
        return any(
            w.id != wall.id
            and w.storey == wall.storey
            and point_distance(point, w.start, w.end) <= w.thickness_mm / 2 + tolerance_mm
            for w in walls
        )

    # Any wall's end that stops just short of another wall, looking on along it.
    thickest = max((w.thickness_mm for w in walls), default=0.0)
    around = nearby(walls, thickest / 2 + SHORT_REACH_MM + tolerance_mm)
    joined = joined_ends(walls, tolerance_mm, around)
    shorts = {}
    for wall in walls:
        for label, point, far in (("start", wall.start, wall.end), ("end", wall.end, wall.start)):
            short = shorts[wall.id, label] = short_of(
                wall, label, around(wall.storey, point), tolerance_mm, joined
            )
            if short:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "short_end",
                        "element": wall.id,
                        "endpoint": label,
                        "short_of": short[0],
                        "gap_mm": short[1],
                        "message": f"Wall ends {short[1]:g} mm short of wall '{short[0]}'",
                        # modify_elements' Trim/Extend onto that face, keeping the far end.
                        "fix": {
                            "op": "trim_extend",
                            "walls": [{"id": wall.id, "keep": list(far)}],
                            "boundary_id": short[0],
                            "boundary_near": short[2],
                        },
                    }
                )
    for wall in interiors:
        angle = math.degrees(math.atan2(wall.end[1] - wall.start[1], wall.end[0] - wall.start[0]))
        deviation = abs((angle - wall.grid_angle_deg + 45) % 90 - 45)
        if deviation > 0.1:
            issues.append(
                {
                    "severity": "error",
                    "code": "off_grid",
                    "element": wall.id,
                    "deviation_deg": deviation,
                    "message": "Interior wall is not parallel/perpendicular to its declared grid",
                }
            )
        for label, point in (("start", wall.start), ("end", wall.end)):
            if not supported(wall, point) and not shorts[wall.id, label]:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "free_end",
                        "element": wall.id,
                        "endpoint": label,
                        "message": "Interior partition ends without meeting another wall",
                    }
                )
        for opening in project.elements:
            if (
                not isinstance(opening, Opening)
                or opening.storey != wall.storey
                or opening.host == wall.id
            ):
                continue
            host = indexed[opening.host]
            if (
                wall.base_mm >= host.base_mm + opening.sill_mm + opening.height_mm
                or wall.base_mm + wall.height_mm <= host.base_mm + opening.sill_mm
            ):
                continue
            length = math.dist(host.start, host.end)
            ux, uy = (host.end[0] - host.start[0]) / length, (host.end[1] - host.start[1]) / length

            def local(p, host=host, ux=ux, uy=uy):
                dx, dy = p[0] - host.start[0], p[1] - host.start[1]
                return (ux * dx + uy * dy, -uy * dx + ux * dy)

            padding = wall.thickness_mm / 2
            box = (
                opening.offset_mm - padding,
                -host.thickness_mm / 2 - padding,
                opening.offset_mm + opening.width_mm + padding,
                host.thickness_mm / 2 + padding,
            )
            if intersects_box(local(wall.start), local(wall.end), box):
                issues.append(
                    {
                        "severity": "error",
                        "code": "opening_conflict",
                        "element": wall.id,
                        "opening": opening.id,
                        "message": f"Interior wall intersects another wall's {'door' if isinstance(opening, Door) else 'window'} opening",
                    }
                )
    return {
        "valid": not any(i["severity"] == "error" for i in issues),
        "interior_walls": len(interiors),
        "tolerance_mm": tolerance_mm,
        "issues": issues,
    }
