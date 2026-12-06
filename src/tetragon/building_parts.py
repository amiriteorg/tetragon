"""The parts of a building whose roofs stand at different heights, from the DHM.

A GeoDanmark outline often holds more than one roof: a lower rear wing, an annex, or a lower
corner section under the same outline. The DHM surface's cells inside the outline are split
into low and high at the widest gap between their heights (Otsu's threshold), smoothed so
dormers, chimneys and cells straddling a step go with the roof round them, and joined into
regions. Two neighbouring regions stay apart only where the roof steps between them: adjacent
cells across their boundary differ by at least STEP_M at the median. A pitched roof's eave band
rises gradually into its ridge band, so it stays whole.

Each lower part is then cut off the outline along its boundary with the rest, lowest first.
The cut is a polyline through the boundary, simplified, squared to the outline's own
directions and run out to the outline. The last polygon is the tallest part. A part the rest
surrounds (a covered courtyard), or one whose boundary isn't a single line from outline to
outline, stays with the part around it.

Pure geometry, no FreeCAD; EPSG:25832 metres.
"""

from __future__ import annotations

import math
from collections import deque

STEP_M = 2.0  # the median step across a boundary between two parts
MIN_AREA_M2 = 25.0  # smaller regions are chimneys, dormers and edge cells
SIMPLIFY_M = 0.6  # the cut's tolerance: a cell and a half
SQUARE_DEG = 12.0  # a cut this close to an outline edge's direction runs parallel to it
SNAP_M = 1.0  # a cut ending this close to a corner of the outline ends in the corner
EDGE_M = 0.6  # cells this close to the outline are classed with the region they adjoin


def _area(ring):
    return (
        sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True)) / 2
    )


def _inside(x, y, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]


def parts(ring, surface, *, ground, min_roof_m=2.0, min_edge_m=SNAP_M):
    """The outline's parts, lowest first, the tallest last: [{"ring", "whole", "low_z",
    "top_z", "area_m2"}], each ring anticlockwise in EPSG:25832 metres. `whole` is the polygon
    the part was cut from: the outline for the first, what the earlier cuts left for the rest
    (the tallest part's own ring for the last). None for a single roof."""
    ring = [(float(x), float(y)) for x, y in ring]
    if _area(ring) < 0:
        ring = ring[::-1]
    res = surface.resolution_m
    cells = {}
    for row in range(surface.height):
        for col in range(surface.width):
            x, y = surface.centre(col, row)
            if _inside(x, y, ring):
                cells[(col, row)] = surface.values[row * surface.width + col]
    roof = {k: z for k, z in cells.items() if z is not None and z - ground >= min_roof_m}
    if len(roof) * res * res < 2 * MIN_AREA_M2:
        return None
    threshold = _otsu([z for z in roof.values()])
    # Cells along the outline straddle eaves, gutters and wall tops: they are classed last,
    # with the region they adjoin.
    core = {k for k in cells if _boundary_distance(surface.centre(*k), ring) >= EDGE_M}
    high = {k: (k in roof and roof[k] > threshold) for k in core}
    for _ in range(2):  # a majority filter: dormers, chimneys and mixed cells go with their roof
        high = {
            (col, row): sum(
                high.get((col + dc, row + dr), value) for dc in (-1, 0, 1) for dr in (-1, 0, 1)
            )
            >= 5
            for (col, row), value in high.items()
        }
    label = _regions(high)
    # Regions too small to be a part go to the neighbour they border most, until none is left.
    while True:
        sizes = {}
        for v in label.values():
            sizes[v] = sizes.get(v, 0) + 1
        small = [v for v, n in sizes.items() if n * res * res < MIN_AREA_M2]
        if not small or len(sizes) == 1:
            break
        v = min(small, key=sizes.get)
        borders = {}
        for (col, row), w in label.items():
            if w != v:
                continue
            for k in ((col + 1, row), (col - 1, row), (col, row + 1), (col, row - 1)):
                u = label.get(k)
                if u is not None and u != v:
                    borders[u] = borders.get(u, 0) + 1
        if not borders:
            break
        into = max(borders, key=borders.get)
        label = {k: (into if w == v else w) for k, w in label.items()}
    # Neighbouring regions without a step between them are one roof.
    steps = {}
    for (col, row), a in label.items():
        for k in ((col + 1, row), (col, row + 1)):
            b = label.get(k)
            if b is None or b == a or (col, row) not in roof or k not in roof:
                continue
            steps.setdefault((min(a, b), max(a, b)), []).append(abs(roof[(col, row)] - roof[k]))
    parent = {v: v for v in set(label.values())}

    def find(v):
        while parent[v] != v:
            parent[v] = parent[parent[v]]
            v = parent[v]
        return v

    for (a, b), jumps in steps.items():
        if _percentile(jumps, 0.5) < STEP_M:
            parent[find(a)] = find(b)
    label = {k: find(v) for k, v in label.items()}
    names = sorted(set(label.values()))
    if len(names) < 2:
        return None
    queue = deque(label)
    while queue:
        col, row = queue.popleft()
        for k in ((col + 1, row), (col - 1, row), (col, row + 1), (col, row - 1)):
            if k in cells and k not in label:
                label[k] = label[(col, row)]
                queue.append(k)
    members = {n: [k for k, v in label.items() if v == n] for n in names}
    heights = {n: [roof[k] for k in members[n] if k in roof] for n in names}
    order = sorted(names, key=lambda n: _percentile(heights[n] or [ground], 0.5))
    remainder, out = ring, []
    for n in order[:-1]:
        cut = _cut(remainder, n, label, surface, res, max(SNAP_M, min_edge_m + 0.1))
        if cut is None:
            # Not a single line from outline to outline: it stays with the part around it.
            for k in members[n]:
                label[k] = order[-1]
            continue
        piece, rest = _split(remainder, cut)
        own = [surface.centre(*k) for k in members[n]]
        if sum(_inside(x, y, rest) for x, y in own) > sum(_inside(x, y, piece) for x, y in own):
            piece, rest = rest, piece
        if min(_area(piece), _area(rest)) < MIN_AREA_M2 / 2 or not (
            _simple(piece) and _simple(rest)
        ):
            for k in members[n]:
                label[k] = order[-1]
            continue
        out.append({**_summary(piece, heights[n] or [ground]), "whole": _rounded(remainder)})
        remainder = rest
    if not out:
        return None
    rest_heights = [roof[k] for k, v in label.items() if k in roof and v not in order[:-1]]
    rest_heights = rest_heights or heights[order[-1]]
    out.append({**_summary(remainder, rest_heights), "whole": _rounded(remainder)})
    return out


def _rounded(ring):
    return [(round(x, 3), round(y, 3)) for x, y in ring]


def _otsu(values, bin_m=0.25):
    """The height that splits values into two classes with the widest gap between their means
    (Otsu's threshold over bin_m bins)."""
    low, high = min(values), max(values)
    if high - low < bin_m:
        return high
    bins = int((high - low) / bin_m) + 1
    counts = [0] * bins
    for v in values:
        counts[int((v - low) / bin_m)] += 1
    total, mean_all = len(values), sum(values) / len(values)
    best, threshold, below, sum_below = -1.0, low, 0, 0.0
    for i in range(bins - 1):
        below += counts[i]
        sum_below += counts[i] * (low + (i + 0.5) * bin_m)
        above = total - below
        if not below or not above:
            continue
        mean_below = sum_below / below
        mean_above = (mean_all * total - sum_below) / above
        spread = below * above * (mean_above - mean_below) ** 2
        if spread > best:
            best, threshold = spread, low + (i + 1) * bin_m
    return threshold


def _regions(classes):
    """Connected regions (4-neighbours) of cells of one class: {cell: region number}."""
    label, count = {}, 0
    for start, value in classes.items():
        if start in label:
            continue
        label[start] = count
        queue = deque([start])
        while queue:
            col, row = queue.popleft()
            for k in ((col + 1, row), (col - 1, row), (col, row + 1), (col, row - 1)):
                if k in classes and k not in label and classes[k] == value:
                    label[k] = count
                    queue.append(k)
        count += 1
    return label


def _summary(ring, heights):
    return {
        "ring": [(round(x, 3), round(y, 3)) for x, y in ring],
        "low_z": round(_percentile(heights, 0.1), 2),
        "top_z": round(_percentile(heights, 0.95), 2),
        "area_m2": round(_area(ring), 1),
    }


def _cut(polygon, name, label, surface, res, snap):
    """The polyline between part `name` and the rest, run out to the polygon's boundary at
    both ends, or None."""
    points = set()
    for (col, row), v in label.items():
        for k in ((col + 1, row), (col, row + 1)):
            w = label.get(k)
            if w is None or (v == name) == (w == name):
                continue
            a, b = surface.centre(col, row), surface.centre(*k)
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if _inside(mid[0], mid[1], polygon):
                points.add((round(mid[0], 3), round(mid[1], 3)))
    if len(points) < 3:
        return None
    # Order the boundary from its end nearest the polygon's boundary, step by step.
    link = res * 1.05
    start = min(points, key=lambda p: _boundary_distance(p, polygon))
    chain, left = [start], set(points) - {start}
    while left:
        nearest = min(left, key=lambda p: math.dist(p, chain[-1]))
        if math.dist(nearest, chain[-1]) > link * 2.5:
            break
        chain.append(nearest)
        left.discard(nearest)
    if len(left) > 0.1 * len(points):
        return None  # more than one boundary, or a loop
    if _boundary_distance(chain[-1], polygon) > res * 2.5:
        return None  # a loop round an enclosed part, not a cut across
    line = _square(_simplify(chain, SIMPLIFY_M), polygon)
    if line is None or len(line) < 2:
        return None
    first = _run_out(line[1], line[0], polygon, snap)
    last = _run_out(line[-2], line[-1], polygon, snap)
    if first is None or last is None:
        return None
    cut = [first, *line[1:-1], last]
    # No piece of the cut shorter than a wall can be: drop the corner at its shorter end.
    while len(cut) > 2:
        lengths = [math.dist(a[:2], b[:2]) for a, b in zip(cut, cut[1:], strict=False)]
        k = min(range(len(lengths)), key=lengths.__getitem__)
        if lengths[k] >= snap:
            break
        if k == 0:
            del cut[1]
        elif k == len(lengths) - 1:
            del cut[-2]
        else:
            del cut[k if lengths[k - 1] < lengths[k + 1] else k + 1]
    if math.dist(cut[0][:2], cut[-1][:2]) < snap:
        return None
    return cut


def _boundary_distance(p, polygon):
    best = math.inf
    for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy))
    return best


def _simplify(points, tolerance):
    """Douglas-Peucker."""
    if len(points) < 3:
        return list(points)
    a, b = points[0], points[-1]
    length = math.dist(a, b) or 1e-9
    far, index = 0.0, 0
    for i, p in enumerate(points[1:-1], 1):
        d = abs((b[0] - a[0]) * (a[1] - p[1]) - (a[0] - p[0]) * (b[1] - a[1])) / length
        if d > far:
            far, index = d, i
    if far <= tolerance:
        return [a, b]
    return _simplify(points[: index + 1], tolerance)[:-1] + _simplify(points[index:], tolerance)


def _square(line, polygon):
    """The polyline with each segment turned parallel to the outline edge direction within
    SQUARE_DEG of it (about its midpoint), corners where the turned segments meet."""
    directions = []
    for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        directions.append(math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi)
    segments = []
    for a, b in zip(line, line[1:], strict=False):
        angle = math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi
        for d in directions:
            turn = (angle - d + math.pi / 2) % math.pi - math.pi / 2
            if abs(turn) < math.radians(SQUARE_DEG):
                angle = d
                break
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        segments.append((mid, (math.cos(angle), math.sin(angle))))
    out = [segments[0][0]]
    for (p1, d1), (p2, d2) in zip(segments, segments[1:], strict=False):
        denominator = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(denominator) < 1e-6:
            out.append(((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2))
            continue
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / denominator
        out.append((p1[0] + t * d1[0], p1[1] + t * d1[1]))
    out.append(segments[-1][0])
    # The ends keep their segment's direction: a point on each end segment's line.
    if len(segments) >= 1:
        (pa, da), (pb, db) = segments[0], segments[-1]
        out[0] = (pa[0] - da[0], pa[1] - da[1])
        out[-1] = (pb[0] + db[0], pb[1] + db[1])
    return out


def _run_out(inner, end, polygon, snap=SNAP_M):
    """Where the ray from inner through end meets the polygon's boundary nearest `end`:
    (x, y, edge index, along) or None. A corner of the polygon the ray passes within `snap` of
    on its way ends it there: run on, it would leave a strip that narrow beside the edge."""
    dx, dy = end[0] - inner[0], end[1] - inner[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return None
    dx, dy = dx / length, dy / length
    best = None
    for i, (a, b) in enumerate(zip(polygon, polygon[1:] + polygon[:1], strict=True)):
        ex, ey = b[0] - a[0], b[1] - a[1]
        denominator = dx * ey - dy * ex
        if abs(denominator) < 1e-12:
            continue
        t = ((a[0] - inner[0]) * ey - (a[1] - inner[1]) * ex) / denominator
        u = ((a[0] - inner[0]) * dy - (a[1] - inner[1]) * dx) / denominator
        if 0 <= u <= 1 and t > 1e-6 and (best is None or t < best[0]):
            best = (t, i, u)
    if best is None:
        return None
    t, i, u = best
    passed = [
        (along, k)
        for k, v in enumerate(polygon)
        if 1e-6 < (along := (v[0] - inner[0]) * dx + (v[1] - inner[1]) * dy) < t - snap
        and abs((v[0] - inner[0]) * dy - (v[1] - inner[1]) * dx) <= snap
    ]
    if passed:
        k = min(passed)[1]
        return (polygon[k][0], polygon[k][1], k, 0.0)
    a, b = polygon[i], polygon[(i + 1) % len(polygon)]
    length = math.dist(a, b)
    if u * length <= snap:
        return (a[0], a[1], i, 0.0)
    if (1 - u) * length <= snap:
        return (b[0], b[1], i, 1.0)
    return (inner[0] + t * dx, inner[1] + t * dy, i, u)


def _split(polygon, cut):
    """The two polygons a cut [(x, y, edge, along), (x, y), ..., (x, y, edge, along)] makes of
    an anticlockwise polygon: the side ahead of the cut's start, then the other."""
    n = len(polygon)
    a, b = cut[0], cut[-1]
    middle = [(p[0], p[1]) for p in cut[1:-1]]
    pa, pb = a[2] + a[3], b[2] + b[3]

    def forward(p_from, p_to):
        """Vertices passed walking the boundary forward from position p_from to p_to."""
        if p_to <= p_from:
            p_to += n
        return [polygon[k % n] for k in range(math.floor(p_from) + 1, math.ceil(p_to))]

    one = [(b[0], b[1]), *forward(pb, pa), (a[0], a[1]), *middle]
    two = [(a[0], a[1]), *forward(pa, pb), (b[0], b[1]), *middle[::-1]]
    return _clean(one), _clean(two)


def _clean(ring, tolerance=1e-6):
    out = []
    for p in ring:
        if not out or math.dist(p, out[-1]) > tolerance:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) <= tolerance:
        out.pop()
    return out


def _simple(ring):
    """True when no two non-neighbouring edges of the ring cross or touch."""
    n = len(ring)
    if n < 3 or _area(ring) <= 0:
        return False
    edges = list(zip(ring, ring[1:] + ring[:1], strict=True))
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            if _crosses(*edges[i], *edges[j]):
                return False
    return True


def _crosses(p1, p2, p3, p4):
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    d1, d2 = side(p3, p4, p1), side(p3, p4, p2)
    d3, d4 = side(p1, p2, p3), side(p1, p2, p4)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)
