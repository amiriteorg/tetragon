"""A gutter run's plan geometry: one gutter along a roof's connected eaves, mitred at its
corners and closed by stop-ends at its free ends (`Sweep.gutter_eaves`).

The project's checks, the FreeCAD build and the rainwater tools share these rules. Standard
library only.
"""

import math

# A stop-end closes a free end of a run: a plate this thick, over the profile's convex hull,
# inside the run's length.
STOP_END_MM = 2.0


def closed(path):
    """Whether a run's path comes back to its first point: round a hip roof, say."""
    return len(path) > 3 and math.dist(path[0][:2], path[-1][:2]) < 1e-3


def mitres(path, is_closed=None):
    """How a profile swept along a plan polyline is cut at each vertex, as a run turns its
    corners: [(m, c), ...] per vertex, m the unit direction of the mitre line (the two
    segments' left normals bisected) and c the cosine of half the turn. The profile's point x
    left of the path meets the mitre at vertex + m * x / c. An open run's ends are cut square:
    m its left normal, c 1. A ValueError where the path turns back on itself."""
    points = [(p[0], p[1]) for p in path]
    is_closed = closed(path) if is_closed is None else is_closed
    units = []
    for a, b in zip(points, points[1:], strict=False):
        length = math.dist(a, b)
        if length < 1:
            raise ValueError("A gutter run's segments must be at least 1 mm")
        units.append(((b[0] - a[0]) / length, (b[1] - a[1]) / length))
    count = len(units)
    out = []
    for k in range(count + 1):
        if is_closed:
            before, after = units[k - 1] if k else units[-1], units[k % count]
        else:
            before, after = units[max(0, k - 1)], units[min(k, count - 1)]
        sx, sy = -before[1] - after[1], before[0] + after[0]  # the two left normals added
        size = math.hypot(sx, sy)
        if size < 1e-6:
            raise ValueError("A gutter run must not turn back on itself")
        m = (sx / size, sy / size)
        out.append((m, -m[0] * after[1] + m[1] * after[0]))
    return out


def spans(path, xmin, xmax, is_closed=None):
    """Each segment's straight part for the profile's points from x = xmin to xmax (left of
    the path): [(start, end), ...] in mm from the segment's start, cut by neither mitre. A
    free end is square, so a profile reaches it. A ValueError where a segment is too short to
    turn both its corners: the mitres would cross."""
    corners = mitres(path, is_closed)
    out = []
    for i, (a, b) in enumerate(zip(path, path[1:], strict=False)):
        length = math.dist(a[:2], b[:2])
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        (m0, c0), (m1, c1) = corners[i], corners[i + 1]
        begin = (m0[0] * u[0] + m0[1] * u[1]) / c0  # the profile's point x starts x * begin
        finish = (m1[0] * u[0] + m1[1] * u[1]) / c1  # and ends at length + x * finish along
        if min(length + x * (finish - begin) for x in (xmin, xmax)) < 1:
            raise ValueError(
                f"Segment {i + 1} of the gutter run is too short for its profile to turn its "
                "corners"
            )
        out.append(
            (max(x * begin for x in (xmin, xmax)), min(length + x * finish for x in (xmin, xmax)))
        )
    return out


def along(path, offset):
    """(segment index, distance from that segment's start, unit direction) of the point
    `offset` mm along a plan polyline from its start; a ValueError off its ends."""
    walked, last = 0.0, len(path) - 2
    for i, (a, b) in enumerate(zip(path, path[1:], strict=False)):
        size = math.dist(a[:2], b[:2])
        if offset <= walked + size + 1e-6 or i == last:
            d = offset - walked
            if -1e-6 <= d <= size + 1e-6:
                return i, min(max(d, 0.0), size), ((b[0] - a[0]) / size, (b[1] - a[1]) / size)
            break
        walked += size
    raise ValueError(f"{offset:g} mm is off the gutter run")


def length(path):
    return sum(math.dist(a[:2], b[:2]) for a, b in zip(path, path[1:], strict=False))


def centre(profile):
    """The middle of a profile's width: where an outlet in a run goes across it."""
    xs = [p[0] for p in profile]
    return (min(xs) + max(xs)) / 2


def outlet_places(path, profile, radius):
    """Where an outlet bore of `radius` fits along a run, as [(start, end), ...] in mm along
    the whole path (one interval per segment, maybe empty): clear of its corners' mitres and of
    the stop-ends at its free ends, centred across the profile."""
    x = centre(profile)
    is_closed = closed(path)
    out, walked = [], 0.0
    parts = spans(path, x - radius, x + radius, is_closed)
    for i, (start, end) in enumerate(parts):
        if not is_closed and i == 0:
            start = max(start, STOP_END_MM)
        if not is_closed and i == len(parts) - 1:
            end = min(end, math.dist(path[i][:2], path[i + 1][:2]) - STOP_END_MM)
        out.append((walked + start + radius, walked + end - radius))
        walked += math.dist(path[i][:2], path[i + 1][:2])
    return out


def check_outlets(path, profile, outlets):
    """A ValueError where an outlet ({offset_mm, diameter_mm}) of a run doesn't fit: across a
    corner or a stop-end, off the run, wider than the gutter, or over another outlet."""
    xs = [p[0] for p in profile]
    width = max(xs) - min(xs)
    for i, outlet in enumerate(outlets):
        radius = outlet["diameter_mm"] / 2
        if outlet["diameter_mm"] >= width:
            raise ValueError("Gutter outlet must fit within gutter length and width")
        places = outlet_places(path, profile, radius)
        if not any(lo - 1e-6 <= outlet["offset_mm"] <= hi + 1e-6 for lo, hi in places):
            raise ValueError(
                f"Gutter outlet at {outlet['offset_mm']:g} mm must lie along one segment of the "
                "run, clear of its corners and ends"
            )
        if any(
            abs(outlet["offset_mm"] - other["offset_mm"]) <= radius + other["diameter_mm"] / 2
            for other in outlets[:i]
        ):
            raise ValueError("Gutter outlets must not overlap")


def hull(points):
    """The convex hull of plan points, anticlockwise: a stop-end's outline."""
    points = sorted({(float(x), float(y)) for x, y in points})
    if len(points) < 3:
        return points

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def floor(profile, x=None):
    """(outside, inside) heights of a gutter's floor on the vertical line x across its
    profile (its middle by default): the lowest two crossings of the profile's outline. An
    outlet's pipe rises through the floor to the inside."""
    # Nudged off the profile's vertices, so each crossing counts once.
    x = (centre(profile) if x is None else x) + 1e-6
    ys = []
    count = len(profile)
    for i in range(count):
        (x1, y1), (x2, y2) = profile[i], profile[(i + 1) % count]
        if (x1 - x) * (x2 - x) < 0:
            ys.append(y1 + (y2 - y1) * (x - x1) / (x2 - x1))
    ys.sort()
    if len(ys) < 2:
        raise ValueError("The gutter's profile has no floor across its middle")
    return ys[0], ys[1]


def connected_downpipes(elements, gutter):
    """The sweeps standing in a gutter's outlets: their first point within an outlet's bore, a
    downpipe as connect_gutter_downpipes and roof_rainwater make them."""
    path = gutter["path"]
    centres = []
    for outlet in gutter.get("gutter_outlets") or ():
        i, d, u = along(path, outlet["offset_mm"])
        x = centre(gutter["profile"]) if gutter.get("gutter_eaves") else 0.0
        a = path[i]
        point = (a[0] + u[0] * d - u[1] * x, a[1] + u[1] * d + u[0] * x)
        centres.append((point, outlet["diameter_mm"] / 2 + 1))
    return [
        e
        for e in elements
        if e["kind"] == "sweep"
        and e["id"] != gutter["id"]
        and e["storey"] == gutter["storey"]
        and any(math.dist(e["path"][0][:2], c) <= r for c, r in centres)
    ]
