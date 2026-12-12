"""Illustrative context massing: neighbouring buildings as plain volumes for renders, from
GeoDanmark roof-edge outlines (DataProvider.building_outlines, or a site snapshot's "outlines").
Nothing here downloads anything, and the volumes are not a survey: walls rise to the measured
roof edge and a simple roof caps them."""

import math
import statistics

# BBR's ydervæg codes (byg032YdervaeggensMateriale) as a photoreal render's facade kind
# (ContextHints.material): brick ("Mursten": tegl, kalksten, cementsten) reads as red brick,
# the rendered and panel walls as light render. Timber, glass and the rest have no kind.
BBR_FACADES = {"1": "red_brick", "2": "light_render", "3": "light_render", "6": "light_render",
               "10": "light_render"}  # fmt: skip


def facade_from_bbr(code):
    """The ContextHints material for a BBR ydervæg code (a str or int), or None."""
    return BBR_FACADES.get(str(code).strip()) if code is not None else None


def map_to_local(site, easting, northing):
    """EPSG:25832 metres to model metres: the inverse of tetragon.coordinates.model_to_map."""
    a = math.radians(site.north_angle_deg)
    dx, dy = easting - site.origin_easting_m, northing - site.origin_northing_m
    return (math.cos(a) * dx + math.sin(a) * dy, -math.sin(a) * dx + math.cos(a) * dy)


def _area(ring):
    return (
        sum(ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1] for i in range(len(ring))) / 2
    )


def _closest(p, a, b):
    """The point of segment ab closest to p, and its distance."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = (
        0.0
        if length < 1e-12
        else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    )
    q = (a[0] + t * dx, a[1] + t * dy)
    return q, math.dist(p, q)


def _faces(walls):
    """Both faces of each wall, given as (centre-line start, end, thickness) in metres."""
    for (ax, ay), (bx, by), thickness in walls:
        length = math.hypot(bx - ax, by - ay)
        if length < 1e-6:
            continue
        nx, ny = -(by - ay) / length * thickness / 2, (bx - ax) / length * thickness / 2
        yield (ax + nx, ay + ny), (bx + nx, by + ny)
        yield (ax - nx, ay - ny), (bx - nx, by - ny)


def _clean(ring):
    """Counter-clockwise, without repeated points (within 5 cm), straight-through points or
    spikes (a turn under 1 degree either way)."""
    points = []
    for p in ring:
        if not points or math.dist(p, points[-1]) > 0.05:
            points.append(p)
    if len(points) > 1 and math.dist(points[0], points[-1]) <= 0.05:
        points.pop()
    changed = True
    while changed and len(points) > 3:
        changed = False
        for i in range(len(points)):
            a, b, c = points[i - 1], points[i], points[(i + 1) % len(points)]
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            if abs(cross) <= math.dist(a, b) * math.dist(b, c) * math.sin(math.radians(1)):
                points.pop(i)
                changed = True
                break
    return points[::-1] if _area(points) < 0 else points


def _along(a, b, c, d, tolerance):
    """Segment ab lies on segment cd: both ends within tolerance of its line, overlapping it for
    at least half ab's length."""
    length = math.dist(c, d)
    if length < 1e-6 or math.dist(a, b) < 1e-6:
        return False
    ux, uy = (d[0] - c[0]) / length, (d[1] - c[1]) / length
    if any(abs((p[0] - c[0]) * uy - (p[1] - c[1]) * ux) > tolerance for p in (a, b)):
        return False
    s, t = sorted(((p[0] - c[0]) * ux + (p[1] - c[1]) * uy) for p in (a, b))
    return min(t, length) - max(s, 0.0) >= 0.5 * math.dist(a, b)


def _meet(a, b, c, d):
    """Where the lines through ab and cd cross; None if they are (nearly) parallel."""
    u, v = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1])
    den = u[0] * v[1] - u[1] * v[0]
    if abs(den) < 1e-9 * math.hypot(*u) * math.hypot(*v):
        return None
    t = ((c[0] - a[0]) * v[1] - (c[1] - a[1]) * v[0]) / den
    return (a[0] + u[0] * t, a[1] + u[1] * t)


def _snap(ring, faces, tolerance):
    """Edges lying along a wall face (within tolerance of it, overlapping it for at least half
    their length) move onto its line, the nearest face if several; corners move to where the
    edges' lines meet, so the other edges keep their direction. Where two lines are parallel
    the corner moves square onto the snapped one."""
    n = len(ring)
    lines, snapped = [], []
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        near = [f for f in faces if _along(a, b, *f, tolerance)]
        snapped.append(bool(near))
        lines.append(
            min(near, key=lambda f: _closest(a, *f)[1] + _closest(b, *f)[1]) if near else (a, b)
        )
    out = []
    for i in range(n):
        if not (snapped[i - 1] or snapped[i]):
            out.append(ring[i])
            continue
        point = _meet(*lines[i - 1], *lines[i])
        if point is None or math.dist(point, ring[i]) > 4 * tolerance:
            c, d = lines[i] if snapped[i] else lines[i - 1]
            length = math.dist(c, d)
            ux, uy = (d[0] - c[0]) / length, (d[1] - c[1]) / length
            t = (ring[i][0] - c[0]) * ux + (ring[i][1] - c[1]) * uy
            point = (c[0] + ux * t, c[1] + uy * t)
        out.append(point)
    return out


def _simplify(ring, tolerance, pinned=()):
    """Douglas-Peucker on a closed ring: the fewest corners that keep every dropped one within
    tolerance of the outline left (bays and notches go); pinned corners stay."""
    n = len(ring)
    anchors = sorted(set(pinned))
    if len(anchors) < 2:
        first = anchors[0] if anchors else 0
        anchors = sorted({first, max(range(n), key=lambda k: math.dist(ring[first], ring[k]))})
    keep = set(anchors)

    def split(a, b):
        span = [(a + k) % n for k in range(1, (b - a) % n or n)]
        if not span:
            return
        far = max(span, key=lambda k: _closest(ring[k], ring[a], ring[b])[1])
        if _closest(ring[far], ring[a], ring[b])[1] > tolerance:
            keep.add(far)
            split(a, far)
            split(far, b)

    for a, b in zip(anchors, anchors[1:] + anchors[:1], strict=True):
        split(a, b)
    return [ring[k] for k in sorted(keep)]


def _crosses(p, q, r, s):
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    return side(p, q, r) * side(p, q, s) < 0 and side(r, s, p) * side(r, s, q) < 0


def _inside(p, ring):
    """Inside or on the ring (within 1 mm)."""
    if any(_closest(p, ring[i - 1], ring[i])[1] < 1e-3 for i in range(len(ring))):
        return True
    inside = False
    for i in range(len(ring)):
        (ax, ay), (bx, by) = ring[i - 1], ring[i]
        if (ay > p[1]) != (by > p[1]) and p[0] < ax + (p[1] - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def _inset(ring, distances):
    """The ring with each edge moved inwards (to the left of a counter-clockwise ring) by its
    distance, consecutive edges meeting where their lines cross; None if that folds the ring
    (an edge reversing, the ring crossing itself or leaving the outline)."""
    n = len(ring)
    lines = []
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        length = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        lines.append(((a[0] - uy * distances[i], a[1] + ux * distances[i]), (ux, uy)))
    out = []
    for i in range(n):
        (p, u), (q, v) = lines[i - 1], lines[i]
        den = u[0] * v[1] - u[1] * v[0]
        if abs(den) < 1e-9:
            return None
        t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / den
        out.append((p[0] + u[0] * t, p[1] + u[1] * t))
    for i in range(n):
        a, b, c, d = out[i], out[(i + 1) % n], ring[i], ring[(i + 1) % n]
        if (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) <= 1e-9:
            return None
    edges = [(out[i], out[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 2, n):
            if (i, j) != (0, n - 1) and _crosses(*edges[i], *edges[j]):
                return None
    if _area(out) <= 0 or not all(_inside(p, ring) for p in out):
        return None
    return out


def massing(
    site,
    outlines,
    bounds_m,
    exclude_ids,
    *,
    walls=(),
    radius_m=70.0,
    pitch_deg=40.0,
    max_rise_m=4.5,
    min_area_m2=0.0,
    ground_m=0.0,
    min_height_m=2.5,
    part_m=1.5,
    snap_m=0.6,
):
    """Render context_buildings for every outline within radius_m of the model's plan bounds
    (x0, y0, x1, y1 in metres) except exclude_ids (the case's own buildings).

    Rings turn into the model with the project's site (origin and north angle). Walls rise to the
    outline's median roof edge (roof_z, DVR90, less the site's origin elevation). Points within
    snap_m of a face of one of the case's `walls` ((x, y) centre-line start, end, thickness in
    metres) move onto it, so a neighbour meets a party wall flush. Edges along a party wall (with
    the case or another outline) stay vertical gables; the others carry a roof of pitch_deg
    rising at most max_rise_m to a flat top, as on Copenhagen perimeter blocks. The roof stands
    on the outline simplified to 1.5 m (bays and notches go; corners on the case's walls stay), so
    a bay keeps a flat top at the eave. Left out: parts
    of the case (an outline centred within part_m of one of its own, e.g. a bay or a tower
    registered apart), outlines without heights or under min_area_m2, and those whose roof edge
    is less than min_height_m above ground_m (sheds, ramps). Outbuildings under 25 m2 stay flat.
    """
    x0, y0, x1, y1 = bounds_m
    excluded = set(exclude_ids)
    faces = list(_faces(walls))
    rings = {
        o["id"]: _clean([map_to_local(site, e, n) for e, n in o["ring"]])
        for o in outlines
        if o["id"] in excluded
    }
    own = list(rings.values())
    heights = {}
    for outline in outlines:
        if outline["id"] in excluded or not outline.get("roof_z"):
            continue
        ring = [map_to_local(site, e, n) for e, n in outline["ring"]]
        centre = (sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))
        if any(
            _inside(centre, r)
            or min(_closest(centre, r[i - 1], r[i])[1] for i in range(len(r))) < part_m
            for r in own
        ):
            continue
        height = statistics.median(outline["roof_z"]) - site.origin_elevation_m
        if height - ground_m < min_height_m:
            continue
        near = min(math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1)) for x, y in ring)
        if near > radius_m:
            continue
        ring = _clean(_snap(_clean(ring), faces, snap_m))
        if len(ring) < 3 or abs(_area(ring)) < max(min_area_m2, 1.0):
            continue
        rings[outline["id"]] = ring
        heights[outline["id"]] = height
    tan = math.tan(math.radians(pitch_deg))
    boxes = {
        k: (min(p[0] for p in r), min(p[1] for p in r), max(p[0] for p in r), max(p[1] for p in r))
        for k, r in rings.items()
    }
    result = []
    for identifier, eave in heights.items():
        ring, (bx0, by0, bx1, by1) = rings[identifier], boxes[identifier]
        others = [
            (r[i - 1], r[i])
            for k, r in rings.items()
            if k != identifier
            and boxes[k][0] <= bx1 + 1
            and bx0 - 1 <= boxes[k][2]
            and boxes[k][1] <= by1 + 1
            and by0 - 1 <= boxes[k][3]
            for i in range(len(r))
        ] + faces
        n = len(ring)
        party = [
            any(_along(ring[i], ring[(i + 1) % n], c, d, 0.35) for c, d in others) for i in range(n)
        ]
        # Corners on the case's walls stay put, so no roof reaches into the case.
        pinned = {
            k
            for i in range(n)
            if any(_along(ring[i], ring[(i + 1) % n], c, d, 0.05) for c, d in faces)
            for k in (i, (i + 1) % n)
        }
        roof, cap, rise = ring, ring, 0.0
        for tolerance in (1.5, 3.0):
            base = _clean(_simplify(ring, tolerance, pinned)) if n > 4 else ring
            if len(base) < 3 or _area(base) < 25:
                break
            m = len(base)
            gable = [
                any(_along(base[i], base[(i + 1) % m], c, d, 0.5) for c, d in others)
                for i in range(m)
            ]
            if all(gable):
                break
            area = _area(base)
            perimeter = sum(math.dist(base[i - 1], base[i]) for i in range(m))
            depth = min(max_rise_m / tan, 0.45 * 2 * area / perimeter)
            for share in (1.0, 0.7, 0.5, 0.35, 0.25):
                inset = _inset(base, [0.0 if g else depth * share for g in gable])
                if inset:
                    roof, cap, rise = base, inset, depth * share * tan
                    break
            if rise:
                break

        def points(ring):
            return [[round(x, 4), round(y, 4)] for x, y in ring]

        result.append(
            dict(
                id=identifier,
                ring=points(ring),
                party=party,
                eave_m=round(eave, 3),
                roof=points(roof),
                cap=points(cap),
                ridge_m=round(eave + rise, 3),
            )
        )
    return result
