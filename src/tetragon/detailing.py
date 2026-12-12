"""Revit's detailing in a view: Filled Region and Masking Region, their fill patterns and their
boundaries' line styles, drawn alike in a live view and on the build's sheets.

Standard library only: the FreeCAD workbench draws a view's regions with these same lines, so
what is drawn live prints the same. A region's geometry here is 2D, in its view's own frame as
the view is seen: x to the right, y up (view_frame). Live, the frame is in model mm; on a sheet
it is in paper mm. `unit` is the frame's mm per paper mm (the view's scale live, 1 on paper), so
a drafting pattern keeps its size on paper at every scale, as Revit's do, while a model pattern
(brick) keeps its size in the building. Both anchor at the region's first point, so a pattern's
lines fall in the same places live and printed.
"""

from __future__ import annotations

import math

# Revit's Filled Region types: their fill patterns, by name. Each is drawn in the region's
# colour; Solid fills it.
FILL_PATTERNS = {
    "solid": "Solid fill",
    "diagonal_up": "Diagonal up",
    "diagonal_down": "Diagonal down",
    "crosshatch": "Crosshatch",
    "diagonal_crosshatch": "Diagonal crosshatch",
    "horizontal": "Horizontal",
    "vertical": "Vertical",
    "brick": "Brick",
    "concrete": "Concrete",
    "insulation": "Insulation",
}
DEFAULT_PATTERN = "diagonal_crosshatch"
# Hatches of parallel lines: (angle in degrees from the view's x axis, spacing in paper mm).
HATCHES = {
    "diagonal_up": ((45, 1.5),),
    "diagonal_down": ((135, 1.5),),
    "crosshatch": ((0, 2.0), (90, 2.0)),
    "diagonal_crosshatch": ((45, 2.0), (135, 2.0)),
    "horizontal": ((0, 1.5),),
    "vertical": ((90, 1.5),),
}
BRICK_MM = (75, 240)  # a course and a brick with its joint, model mm, in running bond
CONCRETE_CELL = 2.0  # paper mm: one stipple dot, or a small stone, per cell
INSULATION = (3.0, 2.0)  # paper mm: a zigzag's period along x, and its height (rows 3 apart)
SMALLEST_SPACING = 0.6  # paper mm: a model pattern coarsens rather than draw denser than this
PATTERN_LINE_MM = 0.1  # a pattern's lines on paper, as Revit's pen 1

# Revit's line styles for a region's boundary (and detail lines): its name, its width on paper
# (mm), its dashes (paper mm: dash, gap) and its width in a live view (device px).
LINE_STYLES = {
    "thin": ("Thin Lines", 0.13, (), 1.5),
    "medium": ("Medium Lines", 0.25, (), 2.5),
    "wide": ("Wide Lines", 0.5, (), 4.0),
    "dashed": ("Dash", 0.18, (2.0, 1.0), 2.0),
    "hidden": ("Hidden Lines", 0.18, (1.0, 0.6), 2.0),
    "invisible": ("<Invisible lines>", 0.0, (), 0.0),
}
REGIONS = ("filled_region", "masking_region")
MASKING_COLOR = "#ffffff"


def view_frame(drawing):
    """(to2d, to3d): a model point in its view's frame as the view is seen (x right, y up,
    model mm), and back, given the depth along the view. A plan sees x and y; an elevation or
    section along x or y sees across it and z, as its sheet draws it (architectural_drawings)."""
    axis, sign = drawing.get("axis", "z"), drawing.get("direction", 1)
    angle = drawing.get("angle_deg") or 0.0
    if angle:  # an oblique view (tetragon.oblique): its axis view's frame, turned
        from tetragon.oblique import turn_point

        to2d, to3d = view_frame({"axis": axis, "direction": sign})
        return (lambda p: to2d(turn_point(p, -angle))), (
            lambda q, depth: tuple(turn_point(to3d(q, depth), angle))
        )
    if axis == "x":
        return (lambda p: (sign * p[1], p[2])), (lambda q, depth: (depth, sign * q[0], q[1]))
    if axis == "y":
        return (lambda p: (-sign * p[0], p[2])), (lambda q, depth: (-sign * q[0], depth, q[1]))
    return (lambda p: (p[0], p[1])), (lambda q, depth: (q[0], q[1], depth))


def depth_of(drawing, point):
    """A model point's coordinate along its view's direction (in an oblique view's turned
    frame)."""
    if len(point) <= 2:
        return 0.0
    if drawing.get("angle_deg"):
        from tetragon.oblique import turn_point

        point = turn_point(point, -drawing["angle_deg"])
    return point[{"x": 0, "y": 1}.get(drawing.get("axis", "z"), 2)]


def area(points):
    """A polygon's area (shoelace), in its units squared."""
    n = len(points)
    return abs(
        sum(points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1]
            for i in range(n))
    ) / 2  # fmt: skip


def inside(point, polygon):
    """Whether a point lies inside a polygon (even-odd)."""
    from tetragon.geometry2d import inside as within

    return within(point, list(polygon))


def triangles(points):
    """A simple polygon cut into triangles by ear clipping: index triples into `points`, for a
    live view's solid fill (Coin draws convex faces only)."""
    n = len(points)
    if n < 3:
        return []
    signed = sum(
        points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1]
        for i in range(n)
    )
    order = list(range(n)) if signed > 0 else list(range(n))[::-1]

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def contains(a, b, c, p):
        return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

    result = []
    guard = 0
    while len(order) > 3 and guard < n * n:
        guard += 1
        for k in range(len(order)):
            i, j, m = order[k - 1], order[k], order[(k + 1) % len(order)]
            a, b, c = points[i], points[j], points[m]
            if cross(a, b, c) <= 1e-12:
                continue  # a reflex or flat corner is no ear
            if any(contains(a, b, c, points[q]) for q in order if q not in (i, j, m)):
                continue
            result.append((i, j, m))
            del order[k]
            break
        else:
            break  # what is left cannot be clipped (it touches itself): fill it as a fan
    for k in range(1, len(order) - 1):
        result.append((order[0], order[k], order[k + 1]))
    return result


def _clip(polygon, a, b):
    from tetragon.presentation import clip_segment

    return clip_segment([list(polygon)], a, b)


def _parallel(polygon, origin, angle, spacing):
    """Lines at `angle` (degrees), `spacing` apart, one through `origin`, clipped to the
    polygon."""
    u = (math.cos(math.radians(angle)), math.sin(math.radians(angle)))
    n = (-u[1], u[0])
    across = [(p[0] - origin[0]) * n[0] + (p[1] - origin[1]) * n[1] for p in polygon]
    along = [(p[0] - origin[0]) * u[0] + (p[1] - origin[1]) * u[1] for p in polygon]
    lo, hi = min(along) - 1, max(along) + 1
    segments = []
    for k in range(math.floor(min(across) / spacing), math.ceil(max(across) / spacing) + 1):
        o = (origin[0] + n[0] * k * spacing, origin[1] + n[1] * k * spacing)
        a = (o[0] + u[0] * lo, o[1] + u[1] * lo)
        b = (o[0] + u[0] * hi, o[1] + u[1] * hi)
        segments.extend(_clip(polygon, a, b))
    return segments


def _cell(i, j):
    """A repeatable pseudo-random number in [0, 1) for a pattern's cell (i, j): the same in
    every view and on every sheet."""
    h = (i * 73856093) ^ (j * 19349663) ^ 0x5BD1E995
    h = (h * 2654435761) & 0xFFFFFFFF
    h ^= h >> 15
    return (h & 0xFFFFFF) / 0x1000000


MOST_CELLS = 20000  # a pattern coarsens rather than draw more lines or cells than this


def _factor(size, smallest, count, power):
    """How many times wider a pattern draws: the least power of two that keeps its `size` at
    least `smallest` and its `count` (of lines, power 1, or cells, power 2) within MOST_CELLS,
    so a large region at a small scale never draws without end."""
    factor = 1
    while size * factor < smallest or count / factor**power > MOST_CELLS:
        factor *= 2
    return factor


def _steps(low, high, origin, step):
    """The whole steps k from `origin` that cover [low, high]."""
    return range(math.floor((low - origin) / step) - 1, math.ceil((high - origin) / step) + 1)


def pattern(name, polygon, unit=1.0, scale=100):
    """A fill pattern's lines inside a polygon, [(a, b)] in the polygon's frame (x right, y
    up), anchored at its first point. `unit`: the frame's mm per paper mm; `scale`: the view's
    1:n, for a model pattern. Solid fill has none."""
    polygon = [tuple(p[:2]) for p in polygon]
    if name not in FILL_PATTERNS or name == "solid" or len(polygon) < 3:
        return []
    (ox, oy) = origin = polygon[0]
    xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
    (x0, x1), (y0, y1) = (min(xs), max(xs)), (min(ys), max(ys))
    width, height = x1 - x0, y1 - y0
    segments = []
    if name in HATCHES:
        for angle, spacing in HATCHES[name]:
            step = spacing * unit
            step *= _factor(step, 0, (width + height) / step, 1)
            segments += _parallel(polygon, origin, angle, step)
    elif name == "brick":
        course, length = (mm * unit / scale for mm in BRICK_MM)
        factor = _factor(course, SMALLEST_SPACING * unit, width * height / (course * length), 2)
        course, length = course * factor, length * factor
        segments += _parallel(polygon, origin, 0, course)
        for row in _steps(y0, y1, oy, course):
            y, shift = oy + row * course, (row % 2) * length / 2
            for col in _steps(x0, x1, ox + shift, length):
                x = ox + shift + col * length
                segments += _clip(polygon, (x, y), (x, y + course))
    elif name == "concrete":
        cell = CONCRETE_CELL * unit
        cell *= _factor(cell, 0, width * height / (cell * cell), 2)
        for i in _steps(x0, x1, ox, cell):
            for j in _steps(y0, y1, oy, cell):
                r, s, t = _cell(i, j), _cell(j + 7919, i), _cell(i + 104729, j)
                x, y = ox + (i + 0.15 + 0.7 * r) * cell, oy + (j + 0.15 + 0.7 * s) * cell
                if not inside((x, y), polygon):
                    continue
                if t < 0.3:  # a small stone: a triangle a third of a cell across
                    size, turn = cell / 3, t * 20
                    corners = [
                        (x + size * math.cos(turn + k * 2 * math.pi / 3),
                         y + size * math.sin(turn + k * 2 * math.pi / 3))
                        for k in range(3)
                    ]  # fmt: skip
                    for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
                        segments += _clip(polygon, a, b)
                else:  # a dot: a stroke a twentieth of a cell long
                    segments += _clip(polygon, (x, y), (x + cell / 20, y + cell / 20))
    else:  # insulation: rows of zigzags, a period apart
        period = INSULATION[0] * unit
        period *= _factor(period, 0, width * height / (period * period), 2)
        rise, half = period * INSULATION[1] / INSULATION[0], period / 2
        for row in _steps(y0, y1, oy, period):
            y = oy + row * period
            for k in _steps(x0, x1, ox, half):
                x = ox + k * half
                low, high = (x, y), (x + half, y + rise)
                a, b = (low, high) if k % 2 == 0 else ((x, y + rise), (x + half, y))
                segments += _clip(polygon, a, b)
    return segments


def dashes(points, dash, gap, closed=False):
    """A polyline's dashes as segments [(a, b)], from its first point, the dash running on
    round its corners as SVG's stroke-dasharray does: a live view draws a dashed line so (GL's
    line stipple crashes on macOS)."""
    points = [tuple(p) for p in points] + ([tuple(points[0])] if closed else [])
    segments, walked, cycle = [], 0.0, dash + gap
    for a, b in zip(points, points[1:], strict=False):
        length = math.dist(a, b)
        at = 0.0
        while at < length - 1e-9:
            within = walked % cycle
            stop = min(length, at + (dash - within if within < dash else cycle - within))
            if within < dash:
                segments.append(
                    tuple(
                        tuple(a[i] + (b[i] - a[i]) * t / length for i in range(len(a)))
                        for t in (at, stop)
                    )
                )
            walked += stop - at
            at = stop
    return segments


def region_fill(annotation):
    """The colour a region is filled with where it is solid, else None (a hatch)."""
    if annotation["kind"] == "masking_region":
        return MASKING_COLOR
    return (
        annotation.get("fill_color", "#000000")
        if annotation.get("fill_pattern") == "solid"
        else None
    )


def region_area_mm2(annotation, drawing):
    """A region's area in its view, mm², as Revit's Properties show it."""
    to2d, _ = view_frame(drawing)
    return area([to2d(p) for p in annotation["points"]])


# ---------------------------------------------------------------- text

# Revit's Text: its lines, a line apart in its size; glyphs average 0.6 of the size across, cap
# height 0.75 of it, descenders a quarter. Its leader's arrowhead (Arrow Filled 15 Degree) or
# dot, paper mm.
LINE_SPACING = 1.5
GLYPH_WIDTH = 0.6
ARROW_MM = (2.4, 0.64)  # length, half width
DOT_MM = 0.6  # radius
TEXT_ALIGNS = {"left": "Left", "center": "Center", "right": "Right"}
TEXT_TYPES = (  # Revit's text types: (name, size on paper mm, bold, background)
    ("2.5 mm", 2.5, False, "transparent"),
    ("3 mm", 3.0, False, "transparent"),
    ("3.5 mm", 3.5, False, "transparent"),
    ("5 mm", 5.0, False, "transparent"),
    ("3 mm Bold", 3.0, True, "transparent"),
    ("3 mm Opaque", 3.0, False, "opaque"),
)


def text_lines(annotation):
    return annotation.get("text", "").split("\n")


def text_box(annotation, size, at=None):
    """A note's text box in a y-up frame, at `size` units a line, its first baseline at `at`
    (else its point): (x0, y0, x1, y1). It runs right from the point aligned left, either side
    of it centred, left of it aligned right, and down a line at a time."""
    x, y = at if at is not None else annotation["points"][0][:2]
    lines = text_lines(annotation)
    width = max(len(line) for line in lines) * GLYPH_WIDTH * size
    align = annotation.get("align", "left")
    x0 = x if align == "left" else x - width / 2 if align == "center" else x - width
    bottom = y - (len(lines) - 1) * LINE_SPACING * size - 0.25 * size
    return (x0, bottom, x0 + width, y + 0.75 * size)


def leader(annotation, box, unit, points=None):
    """A note's leader in a y-up frame: (its polyline from the text box, its arrowhead's or
    dot's outline), or None without one. It leaves the box's side nearer its first point, a
    third of a line up, and ends at its last point. `unit`: the frame's units per paper mm.
    `points`: the leader's points in the frame (else its model points' x and y)."""
    points = [
        tuple(p[:2]) for p in (points if points is not None else annotation.get("leader", []))
    ]
    if not points:
        return None
    x0, _, x1, top = box
    size = annotation.get("font_mm", 3) * unit
    y = top - 0.75 * size + 0.3 * size
    start = (x0 - 0.3 * size, y) if points[0][0] < (x0 + x1) / 2 else (x1 + 0.3 * size, y)
    path = [start, *points]
    (ax, ay), (bx, by) = path[-2], path[-1]
    length = math.dist((ax, ay), (bx, by)) or 1
    ux, uy = (bx - ax) / length, (by - ay) / length
    if annotation.get("arrowhead", "arrow") == "dot":
        r = DOT_MM * unit
        head = [(bx + r * math.cos(k * math.pi / 8), by + r * math.sin(k * math.pi / 8))
                for k in range(16)]  # fmt: skip
    else:
        long, half = (v * unit for v in ARROW_MM)
        base = (bx - ux * long, by - uy * long)
        head = [(bx, by), (base[0] - uy * half, base[1] + ux * half),
                (base[0] + uy * half, base[1] - ux * half)]  # fmt: skip
    return path, head


def spot_marker(x, y, unit):
    """A spot elevation's marker in a y-up frame at its point: a triangle down onto it, 2 mm
    across its top, and a 12 mm shelf to the right; its label's baseline 3 mm above the point.
    ([polylines], label point). As the sheet prints a level marker (sheet_annotations)."""
    s = unit
    triangle = [(x, y), (x - 2 * s, y + 2 * s), (x + 2 * s, y + 2 * s), (x, y)]
    return [triangle, [(x, y), (x + 12 * s, y)]], (x, y + 3 * s)


# ---------------------------------------------------------------- angular dimensions

# Revit's Angular Dimension, drawn as the view's aligned dimensions are: its witness lines run
# 2 mm past its arc, a diagonal tick 2 mm each way crosses each end, its value in 2.3 mm text
# 1 mm off the arc. Paper mm.
DIMENSION_TEXT_MM = 2.3
WITNESS_PAST_MM = 2.0
TICK_MM = 1.0 * math.sqrt(2)
PARALLEL_DEG = 0.5  # lines closer to parallel than this make no angle to dimension


def angle_text(degrees):
    """An angle as Revit's default angle units show it, to a hundredth of a degree: 90°,
    33.69°."""
    text = f"{degrees:.2f}".rstrip("0").rstrip(".")
    return f"{text}°"


def angular(points, unit=1.0):
    """An angular dimension in a y-up frame (view_frame), as Revit draws one between two lines:
    `points` are its vertex (where the lines meet), a point on the first line and one on the
    second (their references), and a point the arc passes through. The arc's side of the vertex
    picks which of the four angles the two lines make it dimensions, as the cursor picks it in
    Revit; its distance from the vertex is the arc's radius. `unit`: the frame's units per paper
    mm. {"degrees", "text", "arc": polyline, "witnesses": [polylines] from the references out
    past the arc where it misses them, "ticks": [segments], "label": (x, y, turn): the text's
    centre on its baseline and its turn, degrees anticlockwise, upright}. ValueError for
    parallel lines or a point on the vertex."""
    (vx, vy), *rest = [tuple(p[:2]) for p in points]
    if len(rest) != 3:
        raise ValueError("An angular dimension is a vertex, a point on each line and the arc's")
    lengths = [math.hypot(x - vx, y - vy) for x, y in rest]
    if min(lengths) < 1e-6 * unit:
        raise ValueError("An angular dimension's points lie apart from its vertex")
    (ax, ay), (bx, by), (cx, cy) = rest
    la, lb, radius = lengths
    ua, ub = ((ax - vx) / la, (ay - vy) / la), ((bx - vx) / lb, (by - vy) / lb)
    if abs(ua[0] * ub[1] - ua[1] * ub[0]) < math.sin(math.radians(PARALLEL_DEG)):
        raise ValueError("An angular dimension needs two lines that aren't parallel")
    # The four half-lines from the vertex, by direction: (angle, reference length along it).
    halves = sorted(
        (math.atan2(d[1] * s, d[0] * s) % math.tau, length if s > 0 else 0.0)
        for d, length in ((ua, la), (ub, lb))
        for s in (1, -1)
    )
    at = math.atan2(cy - vy, cx - vx) % math.tau
    index = max((i for i, (angle, _) in enumerate(halves) if angle <= at), default=3)
    (start, near), (end, far) = halves[index], halves[(index + 1) % 4]
    sweep = (end - start) % math.tau
    steps = max(8, math.ceil(math.degrees(sweep) / 3))

    def on(angle, r=radius):
        return (vx + r * math.cos(angle), vy + r * math.sin(angle))

    arc = [on(start + sweep * k / steps) for k in range(steps + 1)]
    witnesses = [
        [on(angle, reach), on(angle, radius + WITNESS_PAST_MM * unit)]
        for angle, reach in ((start, near), (end, far))
        if reach < radius
    ]
    ticks = []
    for angle in (start, end):
        x, y = on(angle)
        # Across the end at 45°, between the witness line and the arc, as the sheet's ticks.
        dx, dy = math.cos(angle) - math.sin(angle), math.sin(angle) + math.cos(angle)
        size = TICK_MM * unit / math.hypot(dx, dy)
        ticks.append([(x - dx * size, y - dy * size), (x + dx * size, y + dy * size)])
    middle = start + sweep / 2
    turn = math.degrees(middle) + 90
    turn = (turn + 180) % 360 - 180
    if turn > 90 or turn <= -90:
        turn -= 180 if turn > 90 else -180
    # The text stands outside the arc: its baseline 1 mm out where it reads outward, else a
    # cap height further, so its glyphs' tops keep 1 mm off the arc.
    up = math.radians(turn + 90)
    outward = math.cos(up) * math.cos(middle) + math.sin(up) * math.sin(middle) > 0
    off = 1.0 + (0.0 if outward else 0.75 * DIMENSION_TEXT_MM)
    degrees = math.degrees(sweep)
    return {
        "degrees": degrees,
        "text": angle_text(degrees),
        "arc": arc,
        "witnesses": witnesses,
        "ticks": ticks,
        "label": (*on(middle, radius + off * unit), turn),
    }
