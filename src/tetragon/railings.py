"""Revit's railing (models.Railing) as its parts: the top rail's centre line and the
balusters, in the railing's level's coordinates (plan mm, and height above the level).
Standard library only: the workbench and the schedules use it as the builder does."""

from __future__ import annotations

import math


def length(spec):
    """The railing's length in mm, along its path (up a stair's slope, as it runs)."""
    path = spec["path"]
    return sum(math.dist(a, b) for a, b in zip(path, path[1:], strict=False))


def top_rail(spec):
    """The top rail's centre line: the path raised to the rail's middle, its top at the
    railing's height."""
    rise = spec["height_mm"] - spec["top_rail_mm"] / 2
    return [(x, y, z + rise) for x, y, z in spec["path"]]


def balusters(spec):
    """Each baluster as (x, y, z, height, angle_deg): standing plumb on the path at (x, y) and
    its height there, up into the top rail to its centre line, square to its run. One stands
    at each end and corner, and those between them no further apart than the spacing, evenly."""
    path, spacing = spec["path"], spec["baluster_spacing_mm"]
    height = spec["height_mm"] - spec["top_rail_mm"] / 2
    out = []
    for i, (a, b) in enumerate(zip(path, path[1:], strict=False)):
        run = math.dist(a[:2], b[:2])
        count = max(1, math.ceil(run / spacing - 1e-9))
        angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        for k in range(0 if i == 0 else 1, count + 1):
            t = k / count
            point = [a[j] + (b[j] - a[j]) * t for j in range(3)]
            out.append((point[0], point[1], point[2], height, angle))
    if len(path) > 2 and math.dist(path[0], path[-1]) < 1e-6:
        out.pop()  # a closed railing's last baluster is its first
    return out


def baluster_outline(spec, baluster):
    """A baluster's square in plan, turned to its run: four (x, y) corners."""
    x, y, _, _, angle = baluster
    s = spec["baluster_mm"] / 2
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return [(x + u * cos - v * sin, y + u * sin + v * cos)
            for u, v in ((-s, -s), (s, -s), (s, s), (-s, s))]  # fmt: skip


def rail_profile(spec, steps=24):
    """The top rail's section about its centre line: a round rail's circle as `steps` points,
    or a rectangular rail's square, (across, up) in mm."""
    r = spec["top_rail_mm"] / 2
    if spec.get("top_rail", "round") == "rectangular":
        return [(-r, -r), (r, -r), (r, r), (-r, r)]
    return [(r * math.cos(math.tau * k / steps), r * math.sin(math.tau * k / steps))
            for k in range(steps)]  # fmt: skip


STRINGER_MM = 40  # a stair's side stringers (stair_details.flight_parts): this thick,
STRINGER_RISE_MM = 40  # their top this far over the treads' nosings


def spiral_path(stair, run, clearance_mm=0.0):
    """A spiral run's railing path: a helix just inside its outer edge, rising a riser a
    tread from its first riser to its last, `clearance_mm` over the treads' top."""
    from tetragon.stair_details import spiral_geometry

    g = spiral_geometry(stair, run)
    radius = g["outer"] - STRINGER_MM / 2
    base, rise = run.get("base_mm", 0), stair["riser_mm"]
    top = base + STRINGER_RISE_MM + clearance_mm
    out = []
    for half in range(2 * run["risers"] + 1):
        t = half / 2
        a = g["start"] + t * g["step"]
        out.append((round(g["centre"][0] + radius * math.cos(a), 3),
                    round(g["centre"][1] + radius * math.sin(a), 3),
                    round(top + min(t + 0.5, run["risers"]) * rise, 3)))  # fmt: skip
    return out


def stair_paths(stair, clearance_mm=0.0):
    """Revit's Railing › Place on Stair: a railing's path along each side of each of a stair's
    runs (models.Stair), on its side stringer's centre line and top, `clearance_mm` over it:
    up the run's slope from its first riser to its last, then level to the run's end, as the
    stringer runs. A side under a higher run (the lower flight's inner side of a U-stair whose
    flights touch) gets none: that run's own side guards it. On the stair's level:
    [[(x, y, z), ...], ...], each run's left side, then its right."""
    w, g, r = stair["width_mm"], stair["going_mm"], stair["riser_mm"]
    if stair["runs"][0].get("spiral"):
        return [spiral_path(stair, stair["runs"][0], clearance_mm)]
    if stair["runs"][0].get("sketch"):
        # A sketched run: along each boundary, over each riser line at the tread above it.
        run = stair["runs"][0]
        lines, base = run["sketch"]["risers"], run.get("base_mm", 0)
        n = len(lines)
        return [[(*lines[k][side], base + min(k + 1, n) * r + clearance_mm) for k in range(n)]
                for side in (0, 1)]  # fmt: skip

    def frame(run):
        angle = math.radians(run.get("rotation_deg", 0))
        c, s = math.cos(angle), math.sin(angle)
        ox, oy = run["origin"]
        return lambda x, y: (ox + c * x - s * y, oy + s * x + c * y)

    def under(point, run):
        """Whether a plan point lies over `run` with its stringers (1 mm in from their edges)."""
        angle = math.radians(run.get("rotation_deg", 0))
        dx, dy = point[0] - run["origin"][0], point[1] - run["origin"][1]
        x = dx * math.cos(angle) + dy * math.sin(angle)
        y = -dx * math.sin(angle) + dy * math.cos(angle)
        return (-STRINGER_MM + 1 < x < w + STRINGER_MM - 1
                and -29 < y < run["risers"] * g + 59)  # fmt: skip

    paths = []
    for run in stair["runs"]:
        at, base, count = frame(run), run.get("base_mm", 0), run["risers"]
        top = base + STRINGER_RISE_MM + clearance_mm
        higher = [o for o in stair["runs"] if o.get("base_mm", 0) > base]
        for x in (-STRINGER_MM / 2, w + STRINGER_MM / 2):
            stations = ((0, r), ((count - 1) * g, count * r), (count * g, count * r))
            points = [(*at(x, y), top + z) for y, z in stations]
            middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                       for a, b in zip(points, points[1:], strict=False)]  # fmt: skip
            if any(under(p, o) for o in higher for p in [*points, *middles]):
                continue
            paths.append([tuple(round(v, 3) for v in p) for p in points])
    return paths


def stair_clearance(stair, spec):
    """How far over a stair's stringers its railings' path must run for their balusters,
    standing plumb, to clear the stringer's slope under their uphill side (and 1 mm more)."""
    return spec["baluster_mm"] / 2 * stair["riser_mm"] / stair["going_mm"] + 1
