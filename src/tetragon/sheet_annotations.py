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


def render_annotations(items, paper, text, dimension, path, width, height, gaps=None):
    """`gaps(annotation, points)` may split a party line into the pieces to draw."""
    output = []
    for a in items:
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
            if a.get("approximate", False):
                dimension(
                    points[0],
                    points[1],
                    oy or 8,
                    prefix="Ca. ",
                    position=a.get("label_position", "auto"),
                )
            else:
                dimension(points[0], points[1], oy or 8)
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
