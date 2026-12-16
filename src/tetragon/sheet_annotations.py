"""Portable paper-space annotation primitives, shared by SVG, PDF and TechDraw sheets."""

import html
import math


def grid_north_mark(site, width, view_turn_deg=0.0):
    """A plan sheet's orientation mark where the project's site has a map origin
    (EPSG:25832): an arrow in the top right corner to grid north, labelled "N (grid)". The
    local axes turn north_angle_deg from the map's, so grid north points up the sheet turned
    clockwise by that angle (adjusted by any plan view_turn_deg); it lies within about 3° of
    true north in Denmark. None without an origin: the sheet then keeps its local Y mark,
    which claims no north."""
    site = site or {}
    if site.get("origin_easting_m") is None or site.get("origin_northing_m") is None:
        return None
    x = width - 27
    angle = float(site.get("north_angle_deg") or 0) - float(view_turn_deg or 0)
    return (
        f'<g class="grid-north" transform="rotate({angle:g} {x} 29.5)">'
        f'<path d="M{x},38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"/></g>'
        f'<text x="{x}" y="42" text-anchor="middle" font-size="2.4">N (grid)</text>'
    )


def level_head_svg(cx, cy, r=2.0):
    """An architectural circular level datum head (target circle with crosshairs and
    alternating filled quadrants) centred at (cx, cy) on paper."""
    return (
        f'<g class="level-head">'
        f'<circle cx="{cx:.3f}" cy="{cy:.3f}" r="{r:g}" '
        f'fill="white" stroke="#24343b" stroke-width=".2"/>'
        f'<path d="M{cx:.3f},{cy:.3f} H{cx + r:.3f} '
        f"A{r:g},{r:g} 0 0 0 {cx:.3f},{cy - r:.3f} Z "
        f"M{cx:.3f},{cy:.3f} H{cx - r:.3f} "
        f'A{r:g},{r:g} 0 0 0 {cx:.3f},{cy + r:.3f} Z" '
        f'fill="#24343b" stroke="none"/>'
        f'<path d="M{cx - r:.3f},{cy:.3f} H{cx + r:.3f} '
        f'M{cx:.3f},{cy - r:.3f} V{cy + r:.3f}" '
        f'fill="none" stroke="#24343b" stroke-width=".18"/>'
        f"</g>"
    )


def hatch_segments(polygons, spacing=2):
    """Even-odd polygon clipping of diagonal lines, including holes; no SVG pattern dependency."""
    if not polygons:
        return []
    values = [x + y for polygon in polygons for x, y in polygon]
    segments = []
    for step in range(math.floor(min(values) / spacing), math.ceil(max(values) / spacing) + 1):
        diagonal = step * spacing
        crossings = []
        for polygon in polygons:
            for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
                sa, sb = a[0] + a[1], b[0] + b[1]
                if min(sa, sb) <= diagonal < max(sa, sb):
                    t = (diagonal - sa) / (sb - sa)
                    crossings.append(a[0] + t * (b[0] - a[0]))
        crossings.sort()
        for a, b in zip(crossings[::2], crossings[1::2], strict=True):
            if b - a > 1e-6:
                segments.append(((a, diagonal - a), (b, diagonal - b)))
    return segments


# A sheet number's series by the kind of view, when a drawing has none of its own.
SERIES = {"site": "A-0", "plan": "A-1", "elevation": "A-2", "section": "A-3", "axonometric": "A-9"}


def sheet_number(drawing, project):
    """A drawing's sheet number: its own, else the next free one of its kind's series (plans
    A-1xx, elevations A-2xx, sections A-3xx, callouts A-5xx, site A-0xx, views A-9xx) in the
    order the project lists its drawings."""
    if drawing.get("sheet_number"):
        return drawing["sheet_number"]

    def series(d):
        return "A-5" if d.get("callout_of") else SERIES.get(d.get("kind"), "A-9")

    drawings = project.get("drawings", [])
    taken = {d.get("sheet_number") for d in drawings if d.get("sheet_number")}
    taken |= {s.get("number") for s in project.get("sheets", [])}
    number = 0
    for d in drawings:
        if series(d) != series(drawing) or d.get("sheet_number"):
            continue
        number += 1
        while f"{series(d)}{number:02d}" in taken:
            number += 1
        if d.get("id") == drawing.get("id"):
            return f"{series(d)}{number:02d}"
    return f"{series(drawing)}01"


def scale_bar(x, y, scale, room=100):
    """A segmented scale bar at (x, y), its top left on paper, at most `room` mm long: a 1, 2
    or 5 (× 10^n) m bar in five or four segments, alternately filled, its marks under it."""
    maximum = room * scale
    power = 10 ** math.floor(math.log10(maximum))
    bar_mm = max(value * power for value in (1, 2, 5) if value * power <= maximum)
    count = 4 if str(bar_mm / power).startswith("2") else 5
    step = bar_mm / count / scale
    out = ['<g class="scale-bar">']
    for i in range(count):
        fill = "#24343b" if i % 2 == 0 else "#ffffff"
        out.append(
            f'<rect x="{x + i * step:.3f}" y="{y:.3f}" width="{step:.3f}" height="1.2" '
            f'fill="{fill}" stroke="#24343b" stroke-width=".13"/>'
        )
    marks = [0, 1, 2, count] if count == 5 else [0, 1, 2, count]
    for i in sorted(set(marks)):
        metres = bar_mm * i / count / 1000
        label = f"{metres:g}" + (" m" if i == count else "")
        out.append(
            f'<text x="{x + i * step:.3f}" y="{y + 4:.3f}" text-anchor="middle" '
            f'font-size="1.8">{html.escape(label)}</text>'
        )
    out.append("</g>")
    return "".join(out)


def title_fields(left, top, fields):
    """An ISO 7200 title block's field grid: `fields` rows of cells [(label, value, width)],
    each cell its label small over its value, from (left, top) on paper; cells 7 mm high but
    the first row's 12, its value large (the drawing number). Empty values leave the cell
    blank for a hand to fill, as a printed title block does."""
    out = ['<g class="title-fields">']
    y = top
    for row, cells in enumerate(fields):
        height = 12 if row == 0 else 7
        x = left
        for label, value, width in cells:
            out.append(
                f'<rect x="{x:.3f}" y="{y:.3f}" width="{width:.3f}" height="{height}" '
                'fill="none" stroke="#24343b" stroke-width=".13"/>'
            )
            out.append(
                f'<text x="{x + 1.5:.3f}" y="{y + 2.6:.3f}" font-size="1.8" fill="#5f6b70">'
                f"{html.escape(label)}</text>"
            )
            if value:
                size, weight = (5, ' font-weight="700"') if row == 0 else (2.5, "")
                out.append(
                    f'<text x="{x + 1.5:.3f}" y="{y + height - 1.6:.3f}" font-size="{size}"'
                    f"{weight}>{html.escape(value)}</text>"
                )
            x += width
        y += height
    out.append("</g>")
    return "".join(out)


def hatch_lines(polygons, spacing, direction):
    """Even-odd clipping of parallel lines `spacing` apart along `direction` (a paper vector)
    to polygons with their holes: hatch_segments at any angle (a timber cut's grain)."""
    if not polygons:
        return []
    length = math.hypot(*direction)
    ux, uy = direction[0] / length, direction[1] / length
    # Turn the polygons so the lines run along x, hatch rows of constant y, turn back.
    turned = [[(x * ux + y * uy, -x * uy + y * ux) for x, y in polygon] for polygon in polygons]
    ys = [y for polygon in turned for _, y in polygon]
    segments = []
    for row in range(math.floor(min(ys) / spacing), math.ceil(max(ys) / spacing) + 1):
        level = (row + 0.5) * spacing
        crossings = []
        for polygon in turned:
            for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
                if min(a[1], b[1]) <= level < max(a[1], b[1]):
                    crossings.append(a[0] + (level - a[1]) / (b[1] - a[1]) * (b[0] - a[0]))
        crossings.sort()
        for a, b in zip(crossings[::2], crossings[1::2], strict=True):
            if b - a > 1e-6:
                segments.append(
                    ((a * ux - level * uy, a * uy + level * ux),
                     (b * ux - level * uy, b * uy + level * ux))
                )  # fmt: skip
    return segments


def grain(polygons, spacing=0.8, long=4.0):
    """Timber's grain in a section's cut: lines `spacing` apart along its long sides (at
    least `long`, and a quarter of its longest), each part of the cut along the long side
    nearest it, so both legs of a roof's ridge, or a stair's flight and its landing, run their
    own way. Paper segments."""
    sides = [
        (a, b)
        for polygon in polygons
        for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True)
    ]
    longest = max((math.dist(*side) for side in sides), default=0)
    edges = [side for side in sides if math.dist(*side) >= max(long, longest / 4)]
    if not edges:
        ring = max(polygons, key=len)
        a, b = max(zip(ring, ring[1:] + ring[:1], strict=True), key=lambda e: math.dist(*e))
        return hatch_lines(polygons, spacing, (b[0] - a[0], b[1] - a[1]))

    def angle(edge):
        (ax, ay), (bx, by) = edge
        return math.degrees(math.atan2(by - ay, bx - ax)) % 180

    def distance(point, edge):
        (ax, ay), (bx, by) = edge
        dx, dy = bx - ax, by - ay
        t = max(0, min(1, ((point[0] - ax) * dx + (point[1] - ay) * dy) / (dx * dx + dy * dy)))
        return math.hypot(point[0] - ax - t * dx, point[1] - ay - t * dy)

    groups = []  # [angle, [edge indices]]
    for index, edge in enumerate(edges):
        a = angle(edge)
        for group in groups:
            if min(abs(a - group[0]), 180 - abs(a - group[0])) < 5:
                group[1].append(index)
                break
        else:
            groups.append([a, [index]])
    out = []
    for a, members in groups:
        direction = (math.cos(math.radians(a)), math.sin(math.radians(a)))
        for start, end in hatch_lines(polygons, spacing, direction):
            pieces = max(1, math.ceil(math.dist(start, end) / 0.5))
            run = None
            for k in range(pieces):
                t0, t1 = k / pieces, (k + 1) / pieces
                p0 = (start[0] + (end[0] - start[0]) * t0, start[1] + (end[1] - start[1]) * t0)
                p1 = (start[0] + (end[0] - start[0]) * t1, start[1] + (end[1] - start[1]) * t1)
                middle = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
                nearest = min(range(len(edges)), key=lambda i: distance(middle, edges[i]))
                if nearest in members:
                    run = (run[0], p1) if run else (p0, p1)
                elif run:
                    out.append(run)
                    run = None
            if run:
                out.append(run)
    return out


def stipple(polygons, spacing=1.0):
    """Dots on a staggered grid `spacing` apart inside polygons (even-odd, holes left out):
    concrete's aggregate in a section's cut. Paper points."""
    if not polygons:
        return []
    xs = [x for polygon in polygons for x, _ in polygon]
    ys = [y for polygon in polygons for _, y in polygon]
    dots = []
    for row in range(math.floor(min(ys) / spacing), math.ceil(max(ys) / spacing) + 1):
        y = (row + 0.5) * spacing
        shift = (0.75 if row % 2 else 0.25) * spacing  # off the grid's own lines
        for col in range(math.floor(min(xs) / spacing) - 1, math.ceil(max(xs) / spacing) + 1):
            x = col * spacing + shift
            hits = 0
            for polygon in polygons:
                for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
                    if (a[1] > y) != (b[1] > y):
                        if x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                            hits += 1
            if hits % 2:
                dots.append((x, y))
    return dots


def earth_band(extent, grade, depth, footings):
    """A section's earth below grade, as even-odd rings on paper: the band from `extent`
    (x0, x1) across and `depth` down from `grade` (paper y, down), less what the building's
    cut occupies under grade: `footings`, [(x0, x1, bottom)], one per run of cut along the
    ground (a building's walls and floor; a garden wall), each down to its lowest point."""
    x0, x1 = extent
    rings = [[(x0, grade), (x1, grade), (x1, grade + depth), (x0, grade + depth)]]
    for a, b, bottom in footings:
        a, b, bottom = max(a, x0), min(b, x1), min(bottom, grade + depth)
        if b - a > 1e-6 and bottom - grade > 1e-6:
            rings.append([(a, grade), (b, grade), (b, bottom), (a, bottom)])
    return rings


def runs_along(intervals, gap=0.5):
    """`intervals` [(x0, x1, bottom)] merged where they overlap or lie within `gap`: one run
    per piece of the building standing on the ground, its lowest bottom kept."""
    out = []
    for a, b, bottom in sorted(intervals):
        if out and a <= out[-1][1] + gap:
            out[-1] = (out[-1][0], max(out[-1][1], b), max(out[-1][2], bottom))
        else:
            out.append((a, b, bottom))
    return out


def outside_boxes(points, boxes):
    """The pieces of a paper polyline that lie outside axis-aligned boxes (x0, y0, x1, y1)."""
    pieces = []
    for a, b in zip(points, points[1:], strict=False):
        d = (b[0] - a[0], b[1] - a[1])
        covered = []
        for box in boxes:
            lo, hi = 0.0, 1.0
            for i in (0, 1):
                if abs(d[i]) < 1e-12:
                    if not box[i] <= a[i] <= box[i + 2]:
                        lo, hi = 1, 0
                    continue
                t0, t1 = sorted(((box[i] - a[i]) / d[i], (box[i + 2] - a[i]) / d[i]))
                lo, hi = max(lo, t0), min(hi, t1)
            if lo < hi:
                covered.append((lo, hi))
        start = 0.0
        for lo, hi in sorted(covered) + [(1.0, 1.0)]:
            if lo > start + 1e-9:
                p, q = (tuple(a[i] + d[i] * t for i in (0, 1)) for t in (start, lo))
                if pieces and pieces[-1][-1] == p:
                    pieces[-1].append(q)
                else:
                    pieces.append([p, q])
            start = max(start, hi)
    return pieces


def region_svg(a, points, scale):
    """A filled or masking region on paper: its fill (solid, or its pattern's lines in its
    colour), then its boundary in its line style. `points` are its boundary on paper."""
    from tetragon.detailing import LINE_STYLES, PATTERN_LINE_MM, pattern, region_fill

    ring = " ".join(f"{x:.4f},{y:.4f}" for x, y in points)
    output = [f'<g class="{a["kind"].replace("_", "-")}" data-annotation="{a["id"]}">']
    fill = region_fill(a)
    if fill:
        output.append(f'<path d="M {ring} Z" fill="{fill}" stroke="none"/>')
    else:
        # In the view's frame as seen (y up), so the pattern lies as it does live.
        up = [(x, -y) for x, y in points]
        lines = pattern(a["fill_pattern"], up, 1.0, scale)
        if lines:
            d = " ".join(f"M{x0:.4f},{-y0:.4f} L{x1:.4f},{-y1:.4f}" for (x0, y0), (x1, y1) in lines)
            output.append(
                f'<path class="fill-pattern" d="{d}" stroke="{a["fill_color"]}" '
                f'stroke-width="{PATTERN_LINE_MM}" fill="none"/>'
            )
    _, stroke, dash, _ = LINE_STYLES[a.get("line_style", "thin")]
    if stroke:
        dashes = f' stroke-dasharray="{dash[0]:g} {dash[1]:g}"' if dash else ""
        output.append(
            f'<path class="region-boundary" d="M {ring} Z" fill="none" stroke="#000000" '
            f'stroke-width="{stroke:g}" stroke-linejoin="round"{dashes}/>'
        )
    return "".join(output) + "</g>"


def line_svg(a, points):
    """A detail line on paper, in its line style: Revit's Thin, Medium or Wide Lines, Dash or
    Hidden Lines, black."""
    from tetragon.detailing import LINE_STYLES

    _, width, dash, _ = LINE_STYLES[a.get("line_style", "thin")]
    d = " L".join(f"{x:.4f},{y:.4f}" for x, y in points)
    dashes = f' stroke-dasharray="{dash[0]:g} {dash[1]:g}"' if dash else ""
    return (
        f'<path class="detail-line" data-annotation="{a["id"]}" d="M{d}" fill="none" '
        f'stroke="#000000" stroke-width="{width:g}" stroke-linejoin="round"{dashes}/>'
    )


def angular_svg(a, points, stroke="#74796e"):
    """An angular dimension on paper, as Revit's Angular Dimension (tetragon.detailing.angular):
    its arc, its witness lines out past the arc, a tick across each end and its value read
    along the arc, upright. `points` are its four points on paper (y down)."""
    import html

    from tetragon.detailing import DIMENSION_TEXT_MM, angular

    # detailing's geometry is y-up: paper y is flipped into it and back.
    drawn = angular([(x, -y) for x, y in points])
    polylines = [drawn["arc"], *drawn["witnesses"], *drawn["ticks"]]
    d = " ".join("M" + " L".join(f"{x:.4f},{-y:.4f}" for x, y in line) for line in polylines)
    x, y, turn = drawn["label"]
    return (
        f'<g class="angular-dimension" data-annotation="{a["id"]}">'
        f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width=".16"/>'
        f'<text x="{x:.3f}" y="{-y:.3f}" text-anchor="middle" font-size="{DIMENSION_TEXT_MM}" '
        f'transform="rotate({-turn:.3f} {x:.3f} {-y:.3f})" paint-order="stroke" stroke="white" '
        f'stroke-width="1" stroke-linejoin="round">{html.escape(drawn["text"])}</text></g>'
    )


def styled(a):
    """Whether a note uses Revit's text options (more than one line, a leader, bold, an opaque
    background, alignment): plain notes print as they always have."""
    return (
        "\n" in a["text"] or a.get("leader") or a.get("bold") or a.get("align", "left") != "left"
        or a.get("background", "transparent") != "transparent"
    )  # fmt: skip


def note_svg(a, x, y, leader_points):
    """A note on paper, as Revit's Text: its lines a line and a half apart from its point down,
    aligned about it; bold, on an opaque white box, or haloed white as a plain note is; its
    leader from the box's nearer side to its points, ending in an arrowhead or a dot. It turns
    by its rotation about its point."""
    import html

    from tetragon.detailing import LINE_SPACING, leader, text_box, text_lines

    size, align = a["font_mm"], a.get("align", "left")
    anchor = {"left": "start", "center": "middle", "right": "end"}[align]
    # detailing's geometry is y-up: paper y is flipped into it and back.
    x0, y0, x1, y1 = text_box(a, size, (x, -y))
    output = [f'<g class="annotation-note" data-annotation="{a["id"]}" '
              f'transform="rotate({a["rotation_deg"]:g} {x:.3f} {y:.3f})">']  # fmt: skip
    drawn = leader(a, (x0, y0, x1, y1), 1.0, [(px, -py) for px, py in leader_points])
    if drawn:
        path, head = drawn
        d = " L".join(f"{px:.4f},{-py:.4f}" for px, py in path)
        ring = " L".join(f"{px:.4f},{-py:.4f}" for px, py in head)
        output.append(
            f'<path class="leader" d="M{d}" fill="none" stroke="#000000" stroke-width=".18"/>'
        )
        output.append(f'<path class="leader-head" d="M{ring} Z" fill="#000000" stroke="none"/>')
    opaque = a.get("background") == "opaque"
    if opaque:
        pad = 0.3 * size
        output.append(
            f'<rect class="text-background" x="{x0 - pad:.3f}" y="{-y1 - pad:.3f}" '
            f'width="{x1 - x0 + 2 * pad:.3f}" height="{y1 - y0 + 2 * pad:.3f}" fill="#ffffff"/>'
        )
    if a.get("boxed"):  # a keynote's key, boxed as Revit's keynote tag
        pad = 0.3 * size
        output.append(
            f'<rect class="keynote-box" x="{x0 - pad:.3f}" y="{-y1 - pad:.3f}" '
            f'width="{x1 - x0 + 2 * pad:.3f}" height="{y1 - y0 + 2 * pad:.3f}" fill="none" '
            f'stroke="#000000" stroke-width=".18"/>'
        )
    style = (' font-weight="bold"' if a.get("bold") else "") + (
        "" if opaque else ' paint-order="stroke" stroke="white" stroke-width=".6" '
        'stroke-linejoin="round"'
    )  # fmt: skip
    for i, line in enumerate(text_lines(a)):
        output.append(
            f'<text x="{x:.3f}" y="{y + i * LINE_SPACING * size:.3f}" text-anchor="{anchor}" '
            f'font-size="{size}"{style}>{html.escape(line)}</text>'
        )
    return "".join(output) + "</g>"


def render_regions(items, paper, scale, families=None):
    """A view's filled and masking regions and its detail components, on paper, in their
    order: drawn over the model and under every other annotation (tags, grids, dimensions,
    text), as Revit draws its detail items."""
    from tetragon import detail_components
    from tetragon.detailing import REGIONS

    output = []
    for a in items:
        if a["kind"] in REGIONS:
            output.append(region_svg(a, [paper(p) for p in a["points"]], scale))
        elif a["kind"] in detail_components.KINDS:
            output.append(
                detail_components.svg(a, [paper(p) for p in a["points"]], scale, families)
            )
    return output


def render_legends(items, paper, scale, families=None):
    """A view's legends on paper, over everything else annotated (tetragon.legends), each at
    its top left corner."""
    from tetragon import legends

    output = []
    for a in items:
        if a["kind"] == "legend":
            x, y = paper(a["points"][0])
            ox, oy = a.get("offset_mm", (0, 0))
            output.append(legends.svg(a, x + ox, y + oy, scale, families))
    return output


def render_annotations(items, paper, text, dimension, path, width, height, gaps=None, avoid=()):
    """`gaps(annotation, points)` may split a party line into the pieces to draw. Regions are
    render_regions'. `avoid` holds paper boxes (x0, y0, x1, y1), a plan's room tags, that a party
    line's label keeps off where another place along its line is clear."""
    from tetragon.detailing import REGIONS
    from tetragon.label_collisions import box, overlap

    output, party_labels = [], []
    for a in items:
        if a["kind"] in REGIONS or a["kind"] in (
            "revision_cloud",  # tetragon.revisions draws clouds
            "detail_component",  # and render_regions detail items
            "repeating_detail",
            "legend",  # and render_legends legends, over the rest
            "matchline",  # and tetragon.matchlines, with their views' sheets
        ):
            continue
        points = [paper(p) if a["space"] == "model" else (p[0], p[1]) for p in a["points"]]
        ox, oy = a["offset_mm"]
        x, y = points[0][0] + ox, points[0][1] + oy
        if a["space"] == "paper" and any(
            not (10 <= p[0] <= width - 10 and 10 <= p[1] <= height - 10) for p in points
        ):
            raise ValueError(f"Paper annotation {a['id']} lies outside the sheet border")
        kind = a["kind"]
        provisional = a["evidence"]["status"] not in ("documented", "measured")
        label = a["text"]
        if kind == "party_line":
            # A pale-red hairline, as in the reference sets; it must not compete with walls.
            pieces = gaps(a, points) if gaps else [points]
            output.append(
                f'<path class="party-line" data-annotation="{a["id"]}" d="{" ".join(path(p) for p in pieces)}" stroke="#e3727c" stroke-width=".13" stroke-dasharray="8 2 1 2" fill="none"/>'
            )
            label = (
                label
                or ("Parcel boundary" if a.get("boundary_type") == "parcel" else "Party-wall line")
            ) + (" [provisional]" if provisional else "")
        elif kind == "dimension":
            # A string draws a segment, with its witness lines and label, between each pair
            # of its references, as Revit's continuous dimension.
            for start, end in zip(points, points[1:], strict=False):
                if a.get("approximate", False):
                    dimension(
                        start, end, oy or 8, prefix="Ca. ",
                        position=a.get("label_position", "auto"),
                    )  # fmt: skip
                else:  # a labelled one (Revit's Label) shows its parameter's name too
                    dimension(start, end, oy or 8, name=(label.strip() or None)
                              if len(points) == 2 else None)  # fmt: skip
            continue
        elif kind == "level":
            output.append(
                f'<path d="M{x},{y}l-2,-2h4Z m0,0h12" fill="none" stroke="#24343b" stroke-width=".2"/>'
            )
            label = f"{a['points'][0][2] / 1000:+.3f}" + (f" · {label}" if label else "")
            y -= 3
        elif kind == "section_marker":
            output.append(
                f'<path class="section-marker" d="{path(points)}" fill="none" stroke="#24343b" stroke-width=".3" stroke-dasharray="10 2 2 2"/>'
            )
            for px, py in (points[0], points[-1]):
                output.append(
                    f'<circle cx="{px}" cy="{py}" r="3" fill="white" stroke="#24343b" stroke-width=".3"/>'
                )
                output.append(text(px, py + 1, label or "A", 2.5))
            continue
        if kind == "detail_line":
            output.append(line_svg(a, points))
            continue
        if kind == "angular_dimension":
            output.append(angular_svg(a, points))
            continue
        if kind == "note" and styled(a):
            output.append(note_svg(a, x, y, [paper(p) for p in a.get("leader", [])]))
            continue
        if label and kind == "party_line":
            # At its first point, else the middle of a segment or another corner of its line
            # clear of the room tags (a party line's label stood on a room's area); where none
            # is, at its first point still.
            def on_tag(px, py, label=label, a=a):
                c = box(px, py, label, a["font_mm"], "start", (a["rotation_deg"], px, py))
                xs, ys = [q[0] for q in c], [q[1] for q in c]
                return any(min(xs) < r[2] and r[0] < max(xs) and min(ys) < r[3] and r[1] < max(ys)
                           for r in avoid)  # fmt: skip

            if avoid and on_tag(x, y):
                places = [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                          for p, q in zip(points, points[1:], strict=False)] + points[1:]  # fmt: skip
                clear = [(px + ox, py + oy) for px, py in places if not on_tag(px + ox, py + oy)]
                if clear:
                    x, y = clear[0]
            # Party lines a few metres apart (a stair hall's, each house's) all said "Party-wall
            # line" at their first points, printing over each other; a label overlapping one
            # already drawn with the same text is left out: its line's dash-dot says the rest.
            corners = box(x, y, label, a["font_mm"], "start", (a["rotation_deg"], x, y))
            if any(t == label and overlap(c, corners) > 0 for t, c in party_labels):
                continue
            party_labels.append((label, corners))
        if label:
            output.append(
                text(
                    x,
                    y,
                    label,
                    a["font_mm"],
                    "start",
                    extra=f'class="annotation-{kind}" transform="rotate({a["rotation_deg"]} {x} {y})" paint-order="stroke" stroke="white" stroke-width=".6" stroke-linejoin="round"',
                )
            )
    return output


def layer_pattern(material):
    """How a plan at Fine detail patterns a wall layer's cut, by its material: "brick"
    (dense diagonals), "insulation" (a zigzag batt), "block" (stipple), "board" (plain)."""
    m = (material or "").lower()
    if any(k in m for k in ("insul", "isol", "wool", "mineral", "eps", "pir")):
        return "insulation"
    if any(k in m for k in ("block", "beton", "concrete", "letbeton", "gasbeton")):
        return "block"
    if any(k in m for k in ("plaster", "gips", "board", "puds", "timber", "stud")):
        return "board"
    return "brick"


def zigzag(polygon, along, across, width, pitch=None):
    """A batt's zigzag inside a layer's cut `polygon` (paper points): running `along` (a unit
    paper direction) through the polygon's middle, `width` across it (along `across`, the
    unit normal), a tooth every `pitch` (default the width). Segments whose middle lies outside
    the polygon are left out."""
    from tetragon.geometry2d import inside

    pitch = pitch or width
    cx = sum(p[0] for p in polygon) / len(polygon)
    cy = sum(p[1] for p in polygon) / len(polygon)
    ts = [(p[0] - cx) * along[0] + (p[1] - cy) * along[1] for p in polygon]
    low, high = min(ts), max(ts)
    points, t, side = [], low, 1
    while t <= high + 1e-9:
        points.append((cx + along[0] * t + across[0] * side * width / 2,
                       cy + along[1] * t + across[1] * side * width / 2))  # fmt: skip
        t += pitch / 2
        side = -side
    out = []
    for a, b in zip(points, points[1:], strict=False):
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if inside(middle, polygon):
            out.append([a, b])
    return out
