"""Deterministic drafting checks, in local millimetres; not a structural assessment."""

import math

from tetragon.models import Door, Opening, Project, Wall


def point_distance(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    t = max(
        0, min(1, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / (dx * dx + dy * dy))
    )
    return math.dist(point, (start[0] + t * dx, start[1] + t * dy))


def intersects_box(start, end, bounds):
    """Closed line segment against an axis-aligned rectangle, Liang–Barsky."""
    lo, hi = 0.0, 1.0
    for i in range(2):
        delta = end[i] - start[i]
        if abs(delta) < 1e-9:
            if not bounds[i] <= start[i] <= bounds[i + 2]:
                return False
        else:
            a, b = (bounds[i] - start[i]) / delta, (bounds[i + 2] - start[i]) / delta
            lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
            if lo > hi:
                return False
    return True


def check_layout(project: Project, tolerance_mm=5.0):
    if not math.isfinite(tolerance_mm) or not 0 <= tolerance_mm <= 100:
        raise ValueError("Layout tolerance must be 0–100 mm")
    walls = [e for e in project.elements if isinstance(e, Wall)]
    indexed = {w.id: w for w in walls}
    issues = []
    interiors = [w for w in walls if w.role == "interior"]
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
            support = [
                w.id
                for w in walls
                if w.id != wall.id
                and w.storey == wall.storey
                and point_distance(point, w.start, w.end) <= w.thickness_mm / 2 + tolerance_mm
            ]
            if not support:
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
