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
    """Revit's Railing › Place on Stair: a railing's path along each side of a stair's runs
    (models.Stair), on its side stringer's centre line and top, `clearance_mm` over it: up
    each run's slope from its first riser to its last, then level to the run's end, as the
    stringer runs. A side under a higher run (the lower flight's inner side of a U-stair whose
    flights touch) gets none: that run's own side guards it. Across a flat landing a side
    goes on round it, down on the landing and along its edge (_round_landing), so each side
    is one railing from the first run to the last; at an L-stair's inner corner, a winder
    turn, a sketched stair and a spiral each run keeps its own. On the stair's level: [[(x, y, z), ...], ...], the
    left side's railings, then the right's."""
    w, g, r = stair["width_mm"], stair["going_mm"], stair["riser_mm"]
    if stair["runs"][0].get("spiral"):
        return [spiral_path(stair, stair["runs"][0], clearance_mm)]
    if stair["runs"][0].get("sketch"):
        # Each sketched run: along each boundary, over each riser line at the tread above it.
        paths = []
        for run in stair["runs"]:
            lines, base = run["sketch"]["risers"], run.get("base_mm", 0)
            n = len(lines)
            paths += [[(*lines[k][side], base + min(k + 1, n) * r + clearance_mm)
                       for k in range(n)] for side in (0, 1)]  # fmt: skip
        return paths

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

    sides = []  # per run: {side: its path, or None where a higher run guards it}
    for run in stair["runs"]:
        at, base, count = frame(run), run.get("base_mm", 0), run["risers"]
        top = base + STRINGER_RISE_MM + clearance_mm
        higher = [o for o in stair["runs"] if o.get("base_mm", 0) > base]
        found = {}
        for side, x in (("left", -STRINGER_MM / 2), ("right", w + STRINGER_MM / 2)):
            stations = ((0, r), ((count - 1) * g, count * r), (count * g, count * r))
            points = [(*at(x, y), top + z) for y, z in stations]
            middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                       for a, b in zip(points, points[1:], strict=False)]  # fmt: skip
            # Under a higher run along it (a U-stair's lower inner side), not where it only
            # meets one at its top (an L-stair's inner side at the landing).
            hidden = any(under(p, o) for o in higher for p in [*points[:-1], *middles])
            if not hidden and any(under(points[-1], o) for o in higher):
                points = points[:-1]  # it ends at its last riser, short of the run it meets
            found[side] = None if hidden else [tuple(round(v, 3) for v in p) for p in points]
        sides.append(found)
    # Each side's runs joined round the flat landings between them into one railing, as
    # Revit's railing follows a stair's landings; a winder turn keeps each run's own.
    paths = []
    for side in ("left", "right"):
        current = None
        for n, found in enumerate(sides):
            path = found[side]
            landing = stair["landings"][n - 1] if n else None
            if path is None:
                if current:
                    paths.append(current)
                current = None
                continue
            joined = None
            if current is not None and landing is not None and not landing.get("winders"):
                joined = _round_landing(stair, landing, current[-1], path, stair["runs"][n - 1],
                                        stair["runs"][n], clearance_mm)  # fmt: skip
            if joined is not None:
                current = current + joined
            else:
                if current:
                    paths.append(current)
                current = list(path)
        if current:
            paths.append(current)
    return paths


def _offset_outline(outline, by):
    """A polygon's outline moved `by` outward, each corner where its moved edges meet."""
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1],
                                                          strict=True))  # fmt: skip
    sign = 1 if area > 0 else -1  # anticlockwise: outward is to the right of each edge
    lines = []
    for a, b in zip(outline, outline[1:] + outline[:1], strict=True):
        length = math.dist(a, b)
        nx, ny = sign * (b[1] - a[1]) / length, -sign * (b[0] - a[0]) / length
        lines.append(((a[0] + nx * by, a[1] + ny * by), (b[0] - a[0], b[1] - a[1])))
    corners = []
    for i in range(len(lines)):
        (p, d), (q, e) = lines[i - 1], lines[i]
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-9:
            corners.append(q)
            continue
        t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
        corners.append((p[0] + d[0] * t, p[1] + d[1] * t))
    return corners


def _along(ring, point):
    """Where on a closed ring (corners) a point's nearest point lies: (distance round it from
    corner 0, the nearest point)."""
    best, walked = None, 0.0
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        length = math.dist(a, b)
        t = 0.0 if length < 1e-9 else max(0.0, min(1.0, ((point[0] - a[0]) * (b[0] - a[0])
                                                         + (point[1] - a[1]) * (b[1] - a[1]))
                                                        / length**2))  # fmt: skip
        near = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        gap = math.dist(near, point)
        if best is None or gap < best[0]:
            best = (gap, walked + t * length, near)
        walked += length
    return best[1], best[2]


def _arc(ring, start, end, forward):
    """The ring's corners passed going from distance `start` round to `end` (forward: the
    ring's own order), in order."""
    lengths, total, out = [], 0.0, []
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        lengths.append(total)
        total += math.dist(a, b)
    corners = list(zip(lengths, ring, strict=True))
    if forward:
        span = (end - start) % total
        out = [c for at, c in sorted(corners, key=lambda x: (x[0] - start) % total)
               if 1e-6 < (at - start) % total < span - 1e-6]  # fmt: skip
    else:
        span = (start - end) % total
        out = [c for at, c in sorted(corners, key=lambda x: (start - x[0]) % total)
               if 1e-6 < (start - at) % total < span - 1e-6]  # fmt: skip
    return out


def _round_landing(stair, landing, end, path, below, above, clearance_mm):
    """The railing from one run's end (`end`, on its stringer's top) round a flat landing to
    the next run's side (`path`, its stations): down onto the landing's top, along its
    outline STRINGER_MM / 2 outside it (on the stringers' line) the way round that keeps
    off both runs, and up onto the next run's stringer over the going before its first
    riser. Returns the points to append (the next run's included), or None where the way
    round is shorter than a going (an L-stair's inner corner): there each run keeps its own
    railing, the two meeting as at a newel."""
    w, g = stair["width_mm"], stair["going_mm"]
    ring = _offset_outline([tuple(p) for p in landing["outline"]], STRINGER_MM / 2)
    floor = landing["top_mm"] + 1 + clearance_mm  # balusters stand on the landing
    start, a = _along(ring, end[:2])
    finish, b = _along(ring, path[0][:2])

    def on_run(point, run):
        angle = math.radians(run.get("rotation_deg", 0))
        dx, dy = point[0] - run["origin"][0], point[1] - run["origin"][1]
        x = dx * math.cos(angle) + dy * math.sin(angle)
        y = -dx * math.sin(angle) + dy * math.cos(angle)
        return 5 < x < w - 5 and -5 < y < run["risers"] * g + 5

    def crossings(corners):
        line = [a, *corners, b]
        samples = []
        for p, q in zip(line, line[1:], strict=False):
            samples += [(p[0] + (q[0] - p[0]) * k / 8, p[1] + (q[1] - p[1]) * k / 8)
                        for k in range(1, 8)]  # fmt: skip
        samples = [s for s in samples if math.dist(s, a) > 60 and math.dist(s, b) > 60]
        return sum(on_run(s, run) for s in samples for run in (below, above))

    def length(corners):
        line = [a, *corners, b]
        return sum(math.dist(p, q) for p, q in zip(line, line[1:], strict=False))

    ways = [_arc(ring, start, finish, True), _arc(ring, start, finish, False)]
    corners = min(ways, key=lambda c: (crossings(c), length(c)))
    if length(corners) < g + 10:
        return None  # an inner corner: the two runs' railings meet there, as at a newel
    plan = [a, *corners, b]
    # Up onto the next run over the going before its first riser, along the last stretch.
    last, before = plan[-1], plan[-2]
    stretch = math.dist(before, last)
    if stretch > g + 10:
        k = (stretch - g) / stretch
        plan.insert(-1, (before[0] + (last[0] - before[0]) * k,
                         before[1] + (last[1] - before[1]) * k))  # fmt: skip
    out, previous = [], end[:2]
    for point in plan[:-1]:
        if math.dist(point, previous) >= 10:
            out.append((round(point[0], 3), round(point[1], 3), round(floor, 3)))
            previous = point
    nxt = [p for p in path if math.dist(p[:2], previous) >= 10] if out else list(path)
    return out + [tuple(p) for p in nxt]


def stair_clearance(stair, spec):
    """How far over a stair's stringers its railings' path must run for their balusters,
    standing plumb, to clear the stringer's slope under their uphill side (and 1 mm more)."""
    return spec["baluster_mm"] / 2 * stair["riser_mm"] / stair["going_mm"] + 1
