"""Sweep-profile generators, transforms and checks for Studio's profile editor.

Standard library only: FreeCAD's Python and Studio import it. Profiles use the Sweep
convention: millimetres, x left of the path direction, y up, origin on the path. Every
generator returns a counter-clockwise list of [x, y] points without a repeated closing point.
Validity is decided by `tetragon.geometry2d`, the same rules the build applies.
"""

import math

from tetragon.geometry2d import inside, rings_touch, validate_holes, validate_polygon

CORNERS = ("bottom-left", "bottom-right", "top-left", "top-right", "bottom-center", "center")


def _clean(points, digits=3):
    """Round, drop consecutive duplicates and the closing repeat, and make it counter-clockwise."""
    out = []
    for x, y in points:
        p = [round(x + 0.0, digits) + 0.0, round(y + 0.0, digits) + 0.0]
        if not out or p != out[-1]:
            out.append(p)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out if signed_area(out) >= 0 else out[::-1]


def _arc(cx, cy, r, start, stop, segments):
    """Points from angle `start` to `stop` (radians) inclusive, `segments` chords."""
    return [
        (
            cx + r * math.cos(start + (stop - start) * i / segments),
            cy + r * math.sin(start + (stop - start) * i / segments),
        )
        for i in range(segments + 1)
    ]


def _positive(**values):
    for name, value in values.items():
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a positive number")


# ---------------------------------------------------------------- generators


def rectangle(width_mm=100, height_mm=50):
    _positive(width_mm=width_mm, height_mm=height_mm)
    return _clean([(0, 0), (width_mm, 0), (width_mm, height_mm), (0, height_mm)])


def half_round_gutter(diameter_mm=150, wall_mm=2, segments=32, bead_mm=0):
    """Hollow semicircle below the path, rims at y=0. A bead rolls over the +x rim."""
    _positive(diameter_mm=diameter_mm, wall_mm=wall_mm)
    r = diameter_mm / 2
    if not 1 <= wall_mm < r or not 4 <= int(segments) <= 128:
        raise ValueError("Gutter wall must be 1 mm to the radius; segments 4–128")
    if bead_mm and not wall_mm < bead_mm <= r:
        raise ValueError("A bead must be wider than the wall and at most the radius")
    n = int(segments)
    outer = _arc(0, 0, r, math.pi, 2 * math.pi, n)
    inner = _arc(0, 0, r - wall_mm, 2 * math.pi, math.pi, n)
    bead = []
    if bead_mm:
        # A round bead of diameter bead_mm sitting on the rim, through both rim corners.
        rb, half = bead_mm / 2, wall_mm / 2
        h = math.sqrt(rb * rb - half * half)
        a = math.atan2(-h, half)
        bead = _arc(r - half, h, rb, a, math.pi - a, max(8, n // 2))[1:-1]
    return _clean(outer + bead + inner)


def box_gutter(width_mm=120, height_mm=90, wall_mm=2, back_upstand_mm=0):
    """Open-topped channel; the -x (back) side may rise higher, against the fascia."""
    _positive(width_mm=width_mm, height_mm=height_mm, wall_mm=wall_mm)
    w, h, t, b = width_mm, height_mm, wall_mm, back_upstand_mm
    if not 1 <= t < min(w / 2, h) or b < 0:
        raise ValueError("Box gutter wall must be at least 1 mm and leave a channel")
    return _clean([(0, 0), (w, 0), (w, h), (w - t, h), (w - t, t), (t, t), (t, h + b), (0, h + b)])


def stepped_cornice(steps=((60, 35), (100, 35), (140, 40), (180, 40))):
    """Corbelled courses from the bottom up: (projection from the wall face, course height)."""
    steps = [tuple(s) for s in steps]
    if not 1 <= len(steps) <= 50:
        raise ValueError("A stepped cornice needs 1–50 steps")
    points, y = [(0, 0)], 0
    for projection, height in steps:
        _positive(projection_mm=projection, height_mm=height)
        points += [(projection, y), (projection, y + height)]
        y += height
    return _clean(points + [(0, y)])


def ogee_cornice(height_mm=150, projection_mm=120, segments=16, form="recta", band_mm=20):
    """S-curved cyma moulding rising from the wall face, with a flat band on top.

    Recta bulges out at the bottom and hollows in at the top; reversa the other way round.
    """
    _positive(height_mm=height_mm, projection_mm=projection_mm)
    if form not in ("recta", "reversa") or not 2 <= int(segments) <= 128 or band_mm < 0:
        raise ValueError("Ogee form is recta or reversa, with 2–128 segments")
    h, p, n = height_mm, projection_mm, int(segments)

    def x(y):
        t = y / h
        if form == "recta":
            return p / 2 * math.sin(math.pi * t) if t <= 0.5 else p - p / 2 * math.sin(math.pi * t)
        return (
            p / 2 * (1 - math.cos(math.pi * t))
            if t <= 0.5
            else p - p / 2 * (1 + math.cos(math.pi * t))
        )

    curve = [(x(h * i / n), h * i / n) for i in range(n + 1)]
    top = [(p, h + band_mm), (0, h + band_mm)] if band_mm else [(0, h)]
    return _clean(curve + top)


def l_angle(leg_x_mm=50, leg_y_mm=50, thickness_mm=5, drip_mm=0):
    """Angle or flashing: a leg along +x and an upstand along +y. drip_mm turns the +x end down."""
    _positive(leg_x_mm=leg_x_mm, leg_y_mm=leg_y_mm, thickness_mm=thickness_mm)
    a, b, t, d = leg_x_mm, leg_y_mm, thickness_mm, drip_mm
    if t < 1 or t >= min(a, b) or d < 0:
        raise ValueError("Angle thickness must be at least 1 mm and less than both legs")
    lower = [(0, 0), (a - t, 0), (a - t, -d), (a, -d)] if d else [(0, 0), (a, 0)]
    return _clean(lower + [(a, t), (t, t), (t, b), (0, b)])


def handrail(width_mm=70, height_mm=45, chamfer_mm=0, radius_mm=0, edges="top", segments=6):
    """A rail centred on the path, standing on it; chamfered or rounded edges, e.g. cumaru 70 × 45."""
    _positive(width_mm=width_mm, height_mm=height_mm)
    w, h = width_mm / 2, height_mm
    if chamfer_mm and radius_mm:
        raise ValueError("Choose a chamfer or a radius, not both")
    if edges not in ("top", "all"):
        raise ValueError("Handrail edges are top or all")
    cut = chamfer_mm or radius_mm
    limit = min(w, h / (2 if edges == "all" else 1))
    if cut < 0 or cut >= limit:
        raise ValueError("The edge chamfer or radius must be smaller than half the rail")
    corners = [(w, 0, -math.pi / 2), (w, h, 0), (-w, h, math.pi / 2), (-w, 0, math.pi)]
    points = []
    for index, (cx, cy, angle) in enumerate(corners):
        if not cut or (edges == "top" and index in (0, 3)):
            points.append((cx, cy))
            continue
        # Corner centre for a radius; the two tangent points for a chamfer.
        ox = cx - math.copysign(cut, cx)
        oy = cy - cut if cy else cut
        if radius_mm:
            points += _arc(ox, oy, cut, angle, angle + math.pi / 2, max(1, int(segments)))
        else:
            points += [
                (ox + cut * math.cos(angle), oy + cut * math.sin(angle)),
                (
                    ox + cut * math.cos(angle + math.pi / 2),
                    oy + cut * math.sin(angle + math.pi / 2),
                ),
            ]
    return _clean(points)


def eave_kick(length_mm=600, high_mm=80, low_mm=0):
    """A wedge (eave kick, tapered firring) along +x from high_mm at the origin to low_mm."""
    _positive(length_mm=length_mm, high_mm=high_mm)
    if not 0 <= low_mm < high_mm:
        raise ValueError("The low end must be lower than the high end")
    return _clean(
        [(0, 0), (length_mm, 0)] + ([(length_mm, low_mm)] if low_mm else []) + [(0, high_mm)]
    )


def classical_cornice(height_mm=240, projection_mm=195, segments=10):
    """Multi-stepped Danish classical eaves cornice (hovedgesims): bed fillet, cyma reversa
    moulding, recessed soffit step, projecting corona fascia, and sloped watershed top."""
    _positive(height_mm=height_mm, projection_mm=projection_mm)
    if not 4 <= int(segments) <= 64:
        raise ValueError("Cornice segments must be 4–64")
    h, p, n = height_mm, projection_mm, int(segments)
    pts = [(0, 0), (p * 0.16, 0), (p * 0.16, h * 0.14)]
    # Cyma reversa curve rising smoothly from bed fillet to soffit step.
    for i in range(1, n + 1):
        t = i / n
        y = h * (0.14 + 0.30 * t)
        s = 0.5 * (1 - math.cos(math.pi * t))
        x = p * (0.16 + 0.34 * s)
        pts.append((x, y))
    pts += [
        (p * 0.62, h * 0.44),
        (p * 0.62, h * 0.56),
        (p, h * 0.56),
        (p, h * 0.85),
        (0, h),
    ]
    return _clean(pts)


def stringcourse(height_mm=175, projection_mm=85, segments=8):
    """Classical horizontal facade belt course (kordonbånd): lower fillet, cyma curve,
    projecting flat fascia, and sloped rain-shedding top bevel."""
    _positive(height_mm=height_mm, projection_mm=projection_mm)
    if not 4 <= int(segments) <= 64:
        raise ValueError("Stringcourse segments must be 4–64")
    h, p, n = height_mm, projection_mm, int(segments)
    pts = [(0, 0), (p * 0.28, 0), (p * 0.28, h * 0.16)]
    for i in range(1, n + 1):
        t = i / n
        y = h * (0.16 + 0.28 * t)
        s = 0.5 * (1 - math.cos(math.pi * t))
        x = p * (0.28 + 0.60 * s)
        pts.append((x, y))
    pts += [(p, h * 0.44), (p, h * 0.78), (0, h)]
    return _clean(pts)


def water_table(height_mm=75, projection_mm=42):
    """Sloped basement plinth cap (sokkelafslutning) shedding rainwater off a projecting plinth."""
    _positive(height_mm=height_mm, projection_mm=projection_mm)
    h, p = height_mm, projection_mm
    return _clean([(0, 0), (p, 0), (p, h * 0.42), (p * 0.18, h), (0, h)])


def window_hood(height_mm=145, projection_mm=115, segments=8):
    """Classical moulded window-head cornice hood (vinduesoverligger / fordakning)."""
    _positive(height_mm=height_mm, projection_mm=projection_mm)
    if not 4 <= int(segments) <= 64:
        raise ValueError("Window hood segments must be 4–64")
    h, p, n = height_mm, projection_mm, int(segments)
    pts = [(0, 0), (p * 0.30, 0), (p * 0.30, h * 0.18)]
    for i in range(1, n + 1):
        t = i / n
        # Concave cavetto cove flaring out under the projecting crown.
        ang = math.pi * 0.5 * t
        x = p * (0.30 + 0.54 * (1 - math.cos(ang)))
        y = h * (0.18 + 0.32 * math.sin(ang))
        pts.append((x, y))
    pts += [(p, h * 0.50), (p, h * 0.80), (0, h)]
    return _clean(pts)


def firewall_coping(width_mm=340, height_mm=130, overhang_mm=30):
    """Centred sloped saddle coping (brandmurindækning) with drip overhangs on both sides."""
    _positive(width_mm=width_mm, height_mm=height_mm)
    if overhang_mm < 0 or overhang_mm >= width_mm / 3:
        raise ValueError("Coping overhang must be non-negative and less than one third of width")
    hw = width_mm / 2
    iw = hw - overhang_mm
    h = height_mm
    pts = [
        (-iw, 0),
        (iw, 0),
        (iw, h * 0.42),
        (hw, h * 0.42),
        (hw, h * 0.68),
        (0, h),
        (-hw, h * 0.68),
        (-hw, h * 0.42),
        (-iw, h * 0.42),
    ]
    return _clean(pts)


GENERATORS = {
    "rectangle": rectangle,
    "half-round-gutter": half_round_gutter,
    "box-gutter": box_gutter,
    "stepped-cornice": stepped_cornice,
    "ogee-cornice": ogee_cornice,
    "classical-cornice": classical_cornice,
    "stringcourse": stringcourse,
    "water-table": water_table,
    "window-hood": window_hood,
    "firewall-coping": firewall_coping,
    "l-angle": l_angle,
    "handrail": handrail,
    "eave-kick": eave_kick,
}


def generate(name, **parameters):
    if name not in GENERATORS:
        raise ValueError(f"Unknown profile generator: {name}")
    return GENERATORS[name](**parameters)


# ---------------------------------------------------------------- transforms


def mirror_x(points):
    """Mirror across the y axis (left/right); order reverses so the ring stays counter-clockwise."""
    return [[-x + 0.0, y] for x, y in points][::-1]


def mirror_y(points):
    return [[x, -y + 0.0] for x, y in points][::-1]


def rotate90(points, turns=1):
    """Rotate counter-clockwise about the origin by 90° per turn."""
    for _ in range(turns % 4):
        points = [[-y + 0.0, x] for x, y in points]
    return [list(p) for p in points]


def translate(points, dx=0, dy=0):
    return [[x + dx, y + dy] for x, y in points]


def corner_offset(points, corner="bottom-left"):
    """The translation that moves a bounding-box corner (or centre) of points onto the origin."""
    if corner not in CORNERS:
        raise ValueError(f"Corner must be one of {', '.join(CORNERS)}")
    (x0, y0), (x1, y1) = bbox(points)
    x = {"left": x0, "right": x1}.get(corner.split("-")[-1], (x0 + x1) / 2)
    y = {"bottom": y0, "top": y1}.get(corner.split("-")[0], (y0 + y1) / 2)
    return -x, -y


def origin_to(points, corner="bottom-left", voids=()):
    """Move the bounding-box corner onto the path; voids move with their outline."""
    dx, dy = corner_offset(points, corner)
    return translate(points, dx, dy), [translate(v, dx, dy) for v in voids]


# ---------------------------------------------------------------- snapping and metrics


def snap(value, step):
    return round(value / step) * step + 0.0 if step else value


def snap_point(point, step):
    return [snap(point[0], step), snap(point[1], step)]


def signed_area(points):
    n = len(points)
    return (
        sum(
            points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1]
            for i in range(n)
        )
        / 2
    )


def bbox(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs), min(ys)), (max(xs), max(ys))


def edge_lengths(points):
    return [math.dist(a, b) for a, b in zip(points, points[1:] + points[:1], strict=True)]


def metrics(points, voids=()):
    """Net area (outline minus voids), bounding box and edge lengths, in mm and mm²."""
    (x0, y0), (x1, y1) = bbox(points)
    return {
        "area_mm2": abs(signed_area(points)) - sum(abs(signed_area(v)) for v in voids),
        "orientation": "ccw" if signed_area(points) > 0 else "cw",
        "bbox": [[x0, y0], [x1, y1]],
        "width_mm": x1 - x0,
        "height_mm": y1 - y0,
        "edge_lengths_mm": edge_lengths(points),
        "min_edge_mm": min(edge_lengths(points)),
    }


# ---------------------------------------------------------------- validation


def _rings(points):
    return [tuple(float(v) for v in p) for p in points]


def _in_range(points):
    # The model's Coordinate bound; NaN and infinity fail it too.
    return all(len(p) == 2 and all(abs(v) <= 1_000_000 for v in p) for p in points)


def validate(points, voids=()):
    """The build's verdict: None, or the error message `Sweep` validation would raise."""
    try:
        if not 3 <= len(points) <= 500:
            raise ValueError("A profile requires 3..500 vertices")
        if len(voids) > 20:
            raise ValueError("A profile has at most 20 voids")
        if not all(_in_range(ring) for ring in [points, *voids]):
            raise ValueError("Profile coordinates must be finite and within ±1,000,000 mm")
        outline = _rings(points)
        validate_polygon(outline)
        validate_holes(outline, [_rings(v) for v in voids])
    except (ValueError, TypeError, IndexError) as exc:
        return str(exc)
    return None


def _segments_cross(a, b, c, d):
    def cross(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def on(p, q, r):
        return min(p[0], q[0]) <= r[0] <= max(p[0], q[0]) and min(p[1], q[1]) <= r[1] <= max(
            p[1], q[1]
        )

    x, y, z, w = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
    return (x * y < 0 and z * w < 0) or any(
        abs(v) < 1e-8 and on(p, q, r)
        for v, p, q, r in [(x, a, b, c), (y, a, b, d), (z, c, d, a), (w, c, d, b)]
    )


def diagnose(points, voids=()):
    """Every problem with its location, for highlighting. `validate` stays the verdict.

    Codes: count, range, duplicate (vertex), short (edge), area, crossing (edge pair), orientation
    (a clockwise ring, a warning only), void-outside, void-overlap. Each carries `ring`
    (None for the outline, else the void index) and `vertices` or `edges`.
    """
    problems = []

    def ring(points, which):
        if not _in_range(points):
            problems.append(dict(code="range", ring=which, msg="Coordinate out of range"))
            return
        points = _rings(points)
        n = len(points)
        if not 3 <= n <= 500:
            problems.append(dict(code="count", ring=which, msg="A ring needs 3–500 vertices"))
            return
        seen = {}
        for i, p in enumerate(points):
            if p in seen:
                problems.append(
                    dict(code="duplicate", ring=which, vertices=[seen[p], i], msg="Repeated vertex")
                )
            seen.setdefault(p, i)
        if abs(signed_area(points)) * 2 < 1:
            problems.append(dict(code="area", ring=which, msg="No enclosed area"))
        elif signed_area(points) < 0:
            problems.append(
                dict(code="orientation", ring=which, warning=True, msg="Clockwise; still valid")
            )
        for i in range(n):
            a, b = points[i], points[(i + 1) % n]
            if math.dist(a, b) < 1:
                problems.append(dict(code="short", ring=which, edges=[i], msg="Edge under 1 mm"))
            for j in range(i + 1, n):
                if j == i + 1 or (i == 0 and j == n - 1):
                    continue
                if _segments_cross(a, b, points[j], points[(j + 1) % n]):
                    problems.append(
                        dict(code="crossing", ring=which, edges=[i, j], msg="Edges cross")
                    )

    ring(points, None)
    outline = _rings(points)
    for k, void in enumerate(voids):
        ring(void, k)
        void = _rings(void)
        if len(void) >= 3 and len(outline) >= 3:
            if rings_touch(outline, void) or not all(inside(p, outline) for p in void):
                problems.append(
                    dict(code="void-outside", ring=k, msg="Void must lie strictly inside")
                )
            for m, other in enumerate(voids[:k]):
                other = _rings(other)
                if len(other) >= 3 and (
                    rings_touch(void, other) or inside(void[0], other) or inside(other[0], void)
                ):
                    problems.append(
                        dict(code="void-overlap", ring=k, other=m, msg="Voids overlap or touch")
                    )
    if len(voids) > 20:
        problems.append(dict(code="count", ring=None, msg="At most 20 voids"))
    return problems


def errors(points, voids=()):
    """Blocking problems only (orientation is a warning)."""
    return [p for p in diagnose(points, voids) if not p.get("warning")]


# ---------------------------------------------------------------- editing


def tidy(points, digits=1):
    """Coordinates rounded to 0.1 mm, with -0.0 shown and saved as 0."""
    return [[round(v, digits) + 0.0 for v in p] for p in points]


# Generator fields for the editor: name, label, default, low, high, and a type or choices.
GENERATOR_PARAMS = {
    "rectangle": [
        ("width_mm", "Width", 100, 1, 10000, "mm"),
        ("height_mm", "Height", 50, 1, 10000, "mm"),
    ],
    "half-round-gutter": [
        ("diameter_mm", "Diameter", 150, 10, 1000, "mm"),
        ("wall_mm", "Wall", 2, 1, 50, "mm"),
        ("segments", "Segments", 32, 4, 128, "int"),
        ("bead_mm", "Bead", 0, 0, 100, "mm"),
    ],
    "box-gutter": [
        ("width_mm", "Width", 120, 10, 2000, "mm"),
        ("height_mm", "Height", 90, 10, 2000, "mm"),
        ("wall_mm", "Wall", 2, 1, 50, "mm"),
        ("back_upstand_mm", "Back upstand", 0, 0, 1000, "mm"),
    ],
    "stepped-cornice": [
        ("steps", "Steps", [[60, 35], [100, 35], [140, 40], [180, 40]], 1, 50, "steps")
    ],
    "ogee-cornice": [
        ("height_mm", "Height", 150, 10, 2000, "mm"),
        ("projection_mm", "Projection", 120, 10, 2000, "mm"),
        ("segments", "Segments", 16, 2, 128, "int"),
        ("form", "Form", "recta", None, None, ("recta", "reversa")),
        ("band_mm", "Top band", 20, 0, 500, "mm"),
    ],
    "classical-cornice": [
        ("height_mm", "Height", 240, 60, 2000, "mm"),
        ("projection_mm", "Projection", 195, 40, 1000, "mm"),
        ("segments", "Segments", 10, 4, 64, "int"),
    ],
    "stringcourse": [
        ("height_mm", "Height", 175, 40, 1000, "mm"),
        ("projection_mm", "Projection", 85, 20, 500, "mm"),
        ("segments", "Segments", 8, 4, 64, "int"),
    ],
    "water-table": [
        ("height_mm", "Height", 75, 20, 500, "mm"),
        ("projection_mm", "Projection", 42, 10, 300, "mm"),
    ],
    "window-hood": [
        ("height_mm", "Height", 145, 40, 800, "mm"),
        ("projection_mm", "Projection", 115, 25, 500, "mm"),
        ("segments", "Segments", 8, 4, 64, "int"),
    ],
    "firewall-coping": [
        ("width_mm", "Width", 340, 100, 1200, "mm"),
        ("height_mm", "Height", 130, 40, 600, "mm"),
        ("overhang_mm", "Overhang", 30, 0, 100, "mm"),
    ],
    "l-angle": [
        ("leg_x_mm", "Leg along x", 50, 2, 2000, "mm"),
        ("leg_y_mm", "Leg along y", 50, 2, 2000, "mm"),
        ("thickness_mm", "Thickness", 5, 1, 100, "mm"),
        ("drip_mm", "Drip", 0, 0, 500, "mm"),
    ],
    "handrail": [
        ("width_mm", "Width", 70, 10, 500, "mm"),
        ("height_mm", "Height", 45, 10, 500, "mm"),
        ("chamfer_mm", "Chamfer", 0, 0, 100, "mm"),
        ("radius_mm", "Radius", 0, 0, 100, "mm"),
        ("edges", "Edges", "top", None, None, ("top", "all")),
        ("segments", "Segments", 6, 1, 32, "int"),
    ],
    "eave-kick": [
        ("length_mm", "Length", 600, 10, 5000, "mm"),
        ("high_mm", "High end", 80, 1, 1000, "mm"),
        ("low_mm", "Low end", 0, 0, 1000, "mm"),
    ],
}
GENERATOR_TITLES = {
    "rectangle": "Rectangle",
    "half-round-gutter": "Half-round gutter",
    "box-gutter": "Box gutter",
    "stepped-cornice": "Stepped cornice",
    "ogee-cornice": "Ogee (cyma) cornice",
    "classical-cornice": "Classical eaves cornice",
    "stringcourse": "Stringcourse belt",
    "water-table": "Plinth water table",
    "window-hood": "Window head hood",
    "firewall-coping": "Firewall saddle coping",
    "l-angle": "L-angle / flashing",
    "handrail": "Handrail",
    "eave-kick": "Eave kick / wedge",
}


def nearest_vertex(points, p, tolerance):
    """Index of the vertex within `tolerance` of p, nearest first, or None."""
    best = min(range(len(points)), key=lambda i: math.dist(points[i], p), default=None)
    return best if best is not None and math.dist(points[best], p) <= tolerance else None


def nearest_edge(points, p, tolerance):
    """(edge index, foot point) of the closest edge within `tolerance` of p, or None."""
    best = None
    for i, a in enumerate(points):
        b = points[(i + 1) % len(points)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length2 = dx * dx + dy * dy
        t = (
            0
            if not length2
            else max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
        )
        foot = [a[0] + t * dx, a[1] + t * dy]
        distance = math.dist(foot, p)
        if distance <= tolerance and (best is None or distance < best[2]):
            best = (i, foot, distance)
    return None if best is None else best[:2]


def insert_vertex(points, edge, point):
    """A copy with `point` inserted after vertex `edge`, on the edge to the next vertex."""
    return (
        [list(q) for q in points[: edge + 1]]
        + [list(point)]
        + [list(q) for q in points[edge + 1 :]]
    )


def remove_vertex(points, index):
    if len(points) <= 3:
        raise ValueError("A profile needs at least three vertices")
    return [list(q) for i, q in enumerate(points) if i != index]


class History:
    """Undo and redo over immutable snapshots; pushing after an undo drops the redo branch."""

    def __init__(self, state, limit=200):
        self.states, self.index, self.limit = [state], 0, limit

    @property
    def state(self):
        return self.states[self.index]

    def push(self, state):
        if state == self.state:
            return False
        self.states = self.states[: self.index + 1] + [state]
        if len(self.states) > self.limit:
            self.states.pop(0)
        self.index = len(self.states) - 1
        return True

    def can_undo(self):
        return self.index > 0

    def can_redo(self):
        return self.index < len(self.states) - 1

    def undo(self):
        if self.can_undo():
            self.index -= 1
        return self.state

    def redo(self):
        if self.can_redo():
            self.index += 1
        return self.state


def describe(problems):
    """Plain sentences for `diagnose` problems, naming the ring and 1-based edges/vertices."""
    out = []
    for p in problems:
        ring = "Outline" if p["ring"] is None else f"Void {p['ring'] + 1}"
        code = p["code"]
        if code == "crossing":
            a, b = (e + 1 for e in p["edges"])
            text = f"{ring}: edges {a} and {b} cross"
        elif code == "short":
            text = f"{ring}: edge {p['edges'][0] + 1} is shorter than 1 mm"
        elif code == "duplicate":
            a, b = (v + 1 for v in p["vertices"])
            text = f"{ring}: vertices {a} and {b} coincide"
        elif code == "void-outside":
            text = f"{ring} must lie strictly inside the outline"
        elif code == "void-overlap":
            text = f"{ring} overlaps or touches void {p['other'] + 1}"
        elif code == "area":
            text = f"{ring} encloses no area"
        elif code == "range":
            text = f"{ring}: a coordinate is beyond ±1,000,000 mm"
        elif code == "orientation":
            text = f"{ring} runs clockwise (allowed)"
        else:
            text = f"{ring}: {p['msg']}"
        if text not in out:
            out.append(text)
    return out


SKETCH_JOIN_MM = 0.5  # line ends this close are one point of a sketched profile


def profile_from_detailing(drawing, ids, insertion_point):
    """Revit's profile family sketched in a view: the detail lines and filled regions `ids` of
    `drawing`, in its frame about `insertion_point` (x right, y up, model mm), joined end to end
    into closed loops (ends within SKETCH_JOIN_MM meet). The largest loop is the profile, the
    loops inside it its voids. Returns (profile, voids), each tidied to 0.1 mm; a ValueError
    names an open end, a branch, or a loop outside the profile."""
    from tetragon.detailing import view_frame
    from tetragon.geometry2d import inside, validate_holes, validate_polygon

    by_id = {a["id"]: a for a in drawing.get("annotations", [])}
    missing = [i for i in ids if i not in by_id]
    if missing or not ids:
        raise ValueError(
            f"{drawing['id']} has no detail lines {', '.join(missing) or '(none chosen)'}"
        )
    to2d = view_frame(drawing)[0]
    px, py = float(insertion_point[0]), float(insertion_point[1])
    loops, segments = [], []
    for i in ids:
        a = by_id[i]
        points = [(to2d(p)[0] - px, to2d(p)[1] - py) for p in a["points"]]
        if a["kind"] == "filled_region":
            loops.append(points)
        elif a["kind"] == "detail_line":
            segments += [(p, q) for p, q in zip(points, points[1:], strict=False)
                         if math.dist(p, q) > SKETCH_JOIN_MM]  # fmt: skip
        else:
            raise ValueError(f"{i} is a {a['kind']}: a profile is sketched in detail lines and "
                             "filled regions")  # fmt: skip
    # Join the lines' ends: one node per point, every node met by exactly two lines.
    nodes = []

    def node(p):
        for k, q in enumerate(nodes):
            if math.dist(p, q) <= SKETCH_JOIN_MM:
                return k
        nodes.append(p)
        return len(nodes) - 1

    edges = [(node(p), node(q)) for p, q in segments]
    meeting = {}
    for e, (a, b) in enumerate(edges):
        if a == b:
            continue
        meeting.setdefault(a, []).append(e)
        meeting.setdefault(b, []).append(e)
    for k, es in meeting.items():
        if len(es) != 2:
            x, y = nodes[k]
            what = "an open end" if len(es) == 1 else f"{len(es)} lines meeting"
            raise ValueError(f"The sketch has {what} at ({x + px:.0f}, {y + py:.0f}): a "
                             "profile's lines join end to end in closed loops")  # fmt: skip
    used = set()
    for start in meeting:
        free = [e for e in meeting[start] if e not in used]
        if not free:
            continue
        ring, at, e = [start], start, free[0]
        while True:
            used.add(e)
            a, b = edges[e]
            at = b if a == at else a
            if at == start:
                break
            ring.append(at)
            e = next(x for x in meeting[at] if x not in used)
        loops.append([nodes[k] for k in ring])
    if not loops:
        raise ValueError("The sketch holds no closed loop")

    def area(ring):
        return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1],
                                                             strict=True)) / 2  # fmt: skip

    loops = [tidy(ring) for ring in loops]
    loops = [[tuple(p) for p in ring] for ring in loops]
    loops.sort(key=lambda ring: -abs(area(ring)))
    profile, voids = loops[0], loops[1:]
    if area(profile) < 0:
        profile.reverse()
    voids = [ring[::-1] if area(ring) > 0 else ring for ring in voids]
    validate_polygon(profile)
    outside = [ring for ring in voids if not all(inside(p, profile) for p in ring)]
    if outside:
        x, y = outside[0][0]
        raise ValueError(f"A loop at ({x + px:.0f}, {y + py:.0f}) lies outside the profile: one "
                         "profile per family, its voids inside it")  # fmt: skip
    validate_holes(profile, voids)
    return [list(p) for p in profile], [[list(p) for p in ring] for ring in voids]
