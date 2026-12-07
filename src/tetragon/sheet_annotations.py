"""Portable paper-space annotation primitives, shared by SVG, PDF and TechDraw sheets."""

import math


def grid_north_mark(site, width):
    """A plan sheet's orientation mark where the project's site has a map origin
    (EPSG:25832): an arrow in the top right corner to grid north, labelled "N (grid)". The
    local axes turn north_angle_deg from the map's, so grid north points up the sheet turned
    clockwise by that angle; it lies within about 3° of true north in Denmark. None without
    an origin: the sheet then keeps its local Y mark, which claims no north."""
    site = site or {}
    if site.get("origin_easting_m") is None or site.get("origin_northing_m") is None:
        return None
    x, angle = width - 27, float(site.get("north_angle_deg") or 0)
    return (
        f'<g class="grid-north" transform="rotate({angle:g} {x} 29.5)">'
        f'<path d="M{x},38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"/></g>'
        f'<text x="{x}" y="42" text-anchor="middle" font-size="2.4">N (grid)</text>'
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


def render_regions(items, paper, scale):
    """A view's filled and masking regions on paper, in their order: drawn over the model and
    under every other annotation (tags, grids, dimensions, text), as Revit draws them."""
    from tetragon.detailing import REGIONS

    return [region_svg(a, [paper(p) for p in a["points"]], scale) for a in items
            if a["kind"] in REGIONS]  # fmt: skip


def render_annotations(items, paper, text, dimension, path, width, height, gaps=None):
    """`gaps(annotation, points)` may split a party line into the pieces to draw. Regions are
    render_regions'."""
    from tetragon.detailing import REGIONS

    output = []
    for a in items:
        if a["kind"] in REGIONS or a["kind"] == "revision_cloud":  # tetragon.revisions draws clouds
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
                else:
                    dimension(start, end, oy or 8)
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
