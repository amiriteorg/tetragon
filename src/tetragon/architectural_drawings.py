"""Model-derived drawing annotation in paper millimetres, with exact geometric scale."""

import html
import math
import re

from tetragon.live import opening_marks
from tetragon.sheet_annotations import (
    hatch_segments,
    outside_boxes,
    render_annotations,
    render_regions,
)


def label_width(text, size):
    """Width in paper mm of a room name with its white backing (the sales views' estimate)."""
    return len(text) * size * 0.65 + 1.2


def approximate_mm(mm):
    """The value a Ca. dimension prints: from a metre up the nearest 100 mm, halves up (client request:
    balcony sizes read in whole hundreds); a detail under a metre, e.g. a 160 mm deck, the nearest 10."""
    step = 100 if mm >= 950 else 10
    # Tiny epsilon prevents trig-rotated half-step values like 3949.9999999999995 dropping to 3900.
    return int(math.floor(mm / step + 0.5 + 1e-9) * step)


def dimension_label_point(a, b, value, size=2.5):
    """Where a dimension's label goes on paper: centred on its line (a to b), or, when the line
    is under three quarters of the label's length, past b along it, clear by 1.5 mm. A balcony
    depth runs from the facade to the front edge, so its label then sits out in front, off the
    edge it measures to; a label only a little longer than its line stays centred on it."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    half = label_width(value, size) / 2
    if length <= 0 or length >= 0.75 * 2 * half:
        return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    return b[0] + dx / length * (half + 1.5), b[1] + dy / length * (half + 1.5)


def dimension_label_beside(a, b, value, outward, size=2.5):
    """A label read across its line (a to b), beside the line's middle on the `outward` side
    (a unit vector on paper), clear by 1 mm: (x, y, angle) of its centre. A short balcony depth's
    label so stays clear of both edges it measures between and of the width out in front."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    angle = math.degrees(math.atan2(dy, dx))
    if angle > 90 or angle < -90:
        angle += 180
    angle -= 90
    if angle < -90:
        angle += 180
    reach = label_width(value, size) / 2 + 1
    return (a[0] + b[0]) / 2 + outward[0] * reach, (a[1] + b[1]) / 2 + outward[1] * reach, angle


def _span(polygon, y, x):
    """The inside interval of the horizontal line at y that contains x (or is nearest to it)."""
    xs = sorted(
        x0 + (y - y0) * (x1 - x0) / (y1 - y0)
        for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1], strict=True)
        if (y0 > y) != (y1 > y)
    )
    spans = list(zip(xs[0::2], xs[1::2], strict=True))
    return min(
        spans,
        key=lambda s: 0 if s[0] <= x <= s[1] else min(abs(x - s[0]), abs(x - s[1])),
        default=None,
    )


def fit_room_label(polygon, text, size, centre, fixed=False, margin=0.4, smallest=1.6):
    """Place a room name and its white backing inside the room on paper, clear of the walls.

    The centre and size are kept where the text fits. Otherwise the label moves to the nearest
    row inside the room where it fits whole; failing that, it shrinks to fit the widest row near
    the centre, but not below `smallest`. `fixed` keeps an explicit position and adapts the size.
    """
    cx, cy = centre

    def room(y, x, size):
        # Backing box from the text's top (y - size) to just below its baseline.
        spans = [_span(polygon, h, x) for h in (y - size - 0.1, y - size / 2, y + 0.4)]
        if None in spans:
            return None
        return max(s[0] for s in spans), min(s[1] for s in spans)

    def shrink(span):
        raw = (span[1] - span[0] - 2 * margin - 1.2) / (len(text) * 0.65)
        return max(smallest, min(size, math.floor(raw * 100) / 100))

    def place(span, size):
        half = label_width(text, size) / 2 + margin
        return min(max(cx, span[0] + half), span[1] - half)

    if fixed:
        span = room(cy, cx, size)
        return cx, cy, (shrink(span) if span else size)
    # Rows outward from the centre in half-text-height steps, inside the room's height.
    low, high = min(p[1] for p in polygon) + size, max(p[1] for p in polygon) - 0.5
    rows = [cy] + [cy + sign * step * size / 2 for step in range(1, 41) for sign in (1, -1)]
    best = None
    for y in (y for y in rows if low < y < high):
        span = room(y, cx, size)
        if not span:
            continue
        if span[1] - span[0] >= label_width(text, size) + 2 * margin:
            return place(span, size), y, size
        if best is None or span[1] - span[0] > best[1][1] - best[1][0] + 1e-9:
            best = (y, span)
    if best is None:
        return cx, cy, size
    y, span = best
    size = shrink(span)
    return (span[0] + span[1]) / 2, y, size


def balcony_support_ledges(objects, project, storey):
    """Visible masonry at a wall-thickness step, clipped from actual lower-wall faces."""
    import Part

    from tetragon.freecad_native import vector

    specs = {e["id"]: e for e in project["elements"]}
    walls = [e for e in specs.values() if e["kind"] == "wall" and e["id"] in objects]
    result = []
    for balcony in specs.values():
        if balcony["kind"] != "balcony" or balcony["storey"] != storey["id"]:
            continue
        if balcony["id"] not in objects:
            continue
        angle = math.radians(balcony["rotation_deg"])
        c, s = math.cos(angle), math.sin(angle)
        ox, oy = balcony["origin"]

        def local(p, ox=ox, oy=oy, c=c, s=s):
            dx, dy = p[0] - ox, p[1] - oy
            return c * dx + s * dy, -s * dx + c * dy

        candidates = []
        for wall in walls:
            if wall["storey"] != storey["id"] or wall.get("role") != "exterior":
                continue
            a, b = local(wall["start"]), local(wall["end"])
            lo, hi = max(0, min(a[0], b[0])), min(balcony["width_mm"], max(a[0], b[0]))
            gap = -a[1] - wall["thickness_mm"] / 2
            if abs(a[1] - b[1]) < 1e-5 and hi > lo and gap >= -0.01:
                candidates.append((gap, lo, hi))
        if not candidates:
            continue
        gap, lo, hi = min(candidates)
        if gap <= 0.01:
            continue

        def world(x, y, z, ox=ox, oy=oy, c=c, s=s):
            return vector((ox + c * x - s * y, oy + s * x + c * y, z))

        deck_z = storey["elevation_mm"] + balcony["base_mm"]
        for wall in walls:
            if wall["storey"] == storey["id"] or wall.get("role") != "exterior":
                continue
            for face in objects[wall["id"]].Shape.Faces:
                bb = face.BoundBox
                if (
                    bb.ZLength > 1e-5
                    or not deck_z - 0.01 <= bb.ZMin <= storey["elevation_mm"] + 0.01
                    or face.normalAt(0, 0).z < 0.99
                ):
                    continue
                points = [
                    world(x, y, bb.ZMin)
                    for x, y in [(lo, 0), (hi, 0), (hi, -gap), (lo, -gap), (lo, 0)]
                ]
                clipped = face.common(Part.Face(Part.makePolygon(points)))
                rear = Part.makeLine(points[0], points[1])
                for patch in clipped.Faces:
                    if patch.Area > 0.01 and patch.distToShape(rear)[0] <= 0.01:
                        result.append((balcony["id"], wall["id"], patch))
    return result


def phase_groups(selected, styles):
    """`selected` split by phase style (tetragon.phasing.styles), in drawing order: existing
    halftone, demolished dashed, then what draws by category on top."""
    groups = {"halftone": {}, "demolished": {}, "by_category": {}}
    for id, obj in selected.items():
        groups[styles.get(id, "by_category")][id] = obj
    return groups


def phase_wrap(markups, scale):
    """Each style's markup ({style: markup}) overridden as Revit's Phase Graphics Overrides
    draw it, in drawing order: existing halftone, demolished dashed, by category on top."""
    out = []
    for style in ("halftone", "demolished", "by_category"):
        markup = markups.get(style)
        if not markup:
            continue
        if style == "halftone":
            out.append(f'<g class="phase-existing">{halftone(markup)}</g>')
        elif style == "demolished":
            out.append(f'<g class="phase-demolished">{dashed(markup, scale)}</g>')
        else:
            out.append(markup)
    return out


def phase_layers(selected, styles, scale, draw):
    """A view's ink in layers by phase style, `draw(group)` giving one group's markup: for
    what doesn't hide (cuts), as each layer is drawn on its own."""
    groups = phase_groups(selected, styles)
    return phase_wrap({style: draw(group) for style, group in groups.items() if group}, scale)


def halftone(markup):
    """Every colour in `markup` blended halfway to white, as Revit's halftone: attributes only,
    which every SVG renderer here draws (QtSvg has no group opacity)."""

    def blend(value):
        return round(value + (255 - value) / 2)

    def hex_colour(match):
        r, g, b = (int(match.group(1)[i : i + 2], 16) for i in (0, 2, 4))
        return f"#{blend(r):02x}{blend(g):02x}{blend(b):02x}"

    def rgb_colour(match):
        r, g, b = (blend(int(v)) for v in match.groups())
        return f"rgb({r}, {g}, {b})"

    markup = re.sub(r"#([0-9a-fA-F]{6})\b", hex_colour, markup)
    return re.sub(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", rgb_colour, markup)


def dashed(markup, scale):
    """Demolished: lines dashed, areas unfilled and hatches left out. A projection group draws
    in model units (scaled by 1/scale), so its dashes are scaled to match; everything else is
    drawn in paper millimetres."""
    markup = re.sub(r'<path class="material-hatch"[^>]*/>', "", markup)
    if markup.startswith('<g class="projection" '):
        return markup.replace(
            '<g class="projection" ',
            f'<g class="projection" stroke-dasharray="{1.5 * scale:g} {scale:g}" ',
        )
    markup = re.sub(r' fill-opacity="[^"]*"', "", markup)
    markup = re.sub(r' fill="(?!none")[^"]*"', ' fill="none"', markup)
    markup = re.sub(
        r'<path class="(cut|surface[^"]*|window[^"]*)" ',
        r'<path class="\1" stroke-dasharray="1.5 1" ',
        markup,
    )
    return re.sub(r"<path (?!class=)", '<path stroke-dasharray="1.5 1" ', markup)


def sheet(objects, drawing, project, *, partial=False, styles=None, occluders=None):
    """A drawing's sheet SVG. `partial`: its crop region left out or cut some of the model
    (tetragon.drawings.cropped), so it gives no overall dimensions. `styles`: the elements
    its phase filter overrides, {id: "halftone" or "demolished"} (tetragon.phasing.styles),
    drawn in layers of their own (phase_wrap). `occluders`: the building as it stood, what
    hides demolished elements in a projection ([shapes])."""
    import FreeCAD as App
    import Part
    import TechDraw

    from tetragon.drawings import solid_parts
    from tetragon.freecad_native import vector
    from tetragon.native_sheets import PAPER
    from tetragon.view_tools import (
        clip_polygon,
        clip_polyline,
        clip_segment,
        crop_axes,
        crop_region,
    )
    from tetragon.view_tools import inside as in_region

    width, height = PAPER[drawing["paper"]]
    scale, axis, sign, pos = (drawing[k] for k in ("scale", "axis", "direction", "position_mm"))
    styles = styles or {}
    presentation = drawing.get("presentation")
    axon = drawing["kind"] == "axonometric"
    show_dimensions = not axon and (not presentation or presentation["show_dimensions"])
    show_tags = not presentation or presentation["show_opening_tags"]
    site_plan = drawing["kind"] == "site"
    roof_plan = drawing["kind"] == "plan" and drawing.get("plan_mode") == "roof"
    top_projection = site_plan or roof_plan
    # Revit's Reflected Ceiling Plan: the walls it cuts, and its level's ceilings above the cut.
    ceiling_plan = drawing["kind"] == "plan" and drawing.get("plan_mode") == "ceiling"
    plan = drawing["kind"] in ("plan", "site")
    # Revit's Crop View: the elements come cut to its region; what is drawn from records
    # (rooms, swings, stairs, grids, tags, dimension chains) is cut to it here.
    crop = crop_region(drawing)
    axes = crop_axes(drawing) if crop else (0, 1)

    def in_crop(point):
        return not crop or in_region(crop, (point[axes[0]], point[axes[1]]), 1)

    def crop_lines(lines):
        """Plan polylines [(x, y), ...] cut to the crop region."""
        if not crop or not plan:
            return [list(line) for line in lines]
        return [run for line in lines for run in clip_polyline(line, crop)]

    # Revit's Color Scheme: a plan's rooms filled by name or department (tetragon.color_fill).
    from tetragon.color_fill import colors, legend, legend_svg
    from tetragon.color_fill import value as color_value

    scheme = drawing.get("color_scheme") if drawing["kind"] == "plan" else None
    scheme_colors = colors(project, scheme) if scheme else {}

    def room_value(room):
        return color_value(room, scheme) if scheme else None

    specs = {e["id"]: e for e in project["elements"]}
    levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
    active_storey = (
        max(
            (s for s in project["storeys"] if s["elevation_mm"] <= pos),
            key=lambda s: s["elevation_mm"],
            default=None,
        )
        if plan
        else None
    )
    selected = {
        id: obj
        for id, obj in objects.items()
        if top_projection
        or not plan
        or (active_storey and specs[id]["storey"] == active_storey["id"])
    }
    if roof_plan:
        # Keep lower roof extensions, but only show balconies on this roof level.
        selected = {
            id: obj
            for id, obj in selected.items()
            if specs[id]["kind"] != "balcony"
            or (active_storey and specs[id]["storey"] == active_storey["id"])
        }
    if not selected:
        raise ValueError("Drawing has no elements on its selected storey")
    compound = Part.makeCompound([o.Shape for o in selected.values()])
    bounds = compound.BoundBox

    def project_point(p):
        if axon:
            return (p[0] + p[1]) / math.sqrt(2), (p[0] - p[1] - 2 * p[2]) / math.sqrt(6)
        if axis == "z":
            return p[0], -p[1]
        if axis == "x":
            return sign * p[1], -p[2]
        return -sign * p[0], -p[2]

    corners = [
        project_point((x, y, z))
        for x in (bounds.XMin, bounds.XMax)
        for y in (bounds.YMin, bounds.YMax)
        for z in (bounds.ZMin, bounds.ZMax)
    ]
    geometry_limits = (
        min(p[0] for p in corners),
        max(p[0] for p in corners),
        min(p[1] for p in corners),
        max(p[1] for p in corners),
    )
    corners += [
        project_point(p)
        for a in drawing.get("annotations", [])
        if a["space"] == "model"
        for p in [*a["points"], *a.get("leader", [])]
    ]
    if drawing.get("source_overlay"):
        from tetragon.source_overlays import registration

        sx, sy, sw, sh = registration(drawing, project)
        corners.extend([project_point((sx, sy, pos)), project_point((sx + sw, sy - sh, pos))])
    # Grid lines, as Revit draws them in working views: in a plan from start to end, in a
    # section or elevation where they cross it, from below the model to above it; each with
    # its bubble beyond its end. Not in presentation, axonometric or site drawings.
    grid_lines, bubble = [], 4.0  # the bubble's radius on paper, mm
    if project.get("grids") and not presentation and not axon and not site_plan:
        from tetragon.grids import crossing

        if plan:
            for g in project["grids"]:
                ends = (tuple(g["start"]), tuple(g["end"]))
                if crop:  # a cropped plan's grid runs to its crop region's edge
                    ends = clip_segment(*ends, crop)
                if ends:
                    grid_lines.append(((*ends[0], pos), (*ends[1], pos), g["name"]))
        elif axis in ("x", "y"):
            middle = (
                (bounds.YMin + bounds.YMax) / 2 if axis == "y" else (bounds.XMin + bounds.XMax) / 2
            )
            at = pos if drawing["kind"] == "section" else middle
            low, high = bounds.ZMin - 1000, bounds.ZMax + 1000
            if crop:  # within a cropped view's region
                low, high = max(low, crop[1]), min(high, crop[3])
            for grid in project["grids"]:
                across = crossing(grid, axis, at)
                if across is not None and (not crop or crop[0] <= across <= crop[2]):
                    point = (across, at) if axis == "y" else (at, across)
                    grid_lines.append(((*point, low), (*point, high), grid["name"]))
    for start, end, _ in grid_lines:
        length = math.dist(start, end)
        reach = 2 * bubble * scale / length
        beyond = tuple(e + (e - s) * reach for s, e in zip(start, end, strict=True))
        corners += [project_point(start), project_point(beyond)]
    xmin, xmax = min(p[0] for p in corners), max(p[0] for p in corners)
    ymin, ymax = min(p[1] for p in corners), max(p[1] for p in corners)
    view_w, view_h = (xmax - xmin) / scale, (ymax - ymin) / scale
    margin_x = (70 if show_dimensions else 40) if presentation else 100
    margin_y = (110 if show_dimensions else 72) if presentation else 125
    if view_w > width - margin_x or view_h > height - margin_y:
        raise ValueError(f"Drawing {drawing['id']} needs larger paper or scale denominator")
    left, top = (
        (width - view_w) / 2,
        (44 if presentation and show_dimensions else 36 if presentation else 35)
        + (height - margin_y - view_h) / 2,
    )

    footer = height - 43  # the title block's top edge

    def paper(p):
        x, y = project_point(p)
        return left + (x - xmin) / scale, top + (y - ymin) / scale

    def path(points, close=False):
        return "M " + " L ".join(f"{x:.4f},{y:.4f}" for x, y in points) + (" Z" if close else "")

    def oriented(shape):
        matrix = App.Matrix()
        if axis == "x":
            matrix.A11, matrix.A12, matrix.A13 = 0, sign, 0
            matrix.A21, matrix.A22, matrix.A23 = 0, 0, 1
            matrix.A31, matrix.A32, matrix.A33 = sign, 0, 0
        elif axis == "y":
            matrix.A11, matrix.A12, matrix.A13 = -sign, 0, 0
            matrix.A21, matrix.A22, matrix.A23 = 0, 0, 1
            matrix.A31, matrix.A32, matrix.A33 = 0, sign, 0
        # This basis is a rigid rotation. General geometry transforms turn planes
        # and cylinders into B-splines, needlessly complicating native HLR.
        turned = shape.copy()
        turned.transformShape(matrix)
        return turned

    def projection_group(content):
        return f'<g class="projection" transform="translate({left},{top}) scale({1 / scale}) translate({-xmin},{-ymin})">{content}</g>'

    def project_svg(shape):
        content = TechDraw.projectToSVG(oriented(shape), vector((0, 0, 1)), "NoHiddenLines")
        content = content.replace('stroke-width="1.0"', f'stroke-width="{0.13 * scale}"')
        return projection_group(content)

    def project_layers(groups):
        """{style: markup} for `groups` ({style: [shapes]}, tetragon.phasing styles): the
        existing and the by-category groups hide each other's lines in one hidden-line pass
        (OCC's HLRBRep, as TechDraw's), as a single projection would; demolished elements,
        which stand inside what replaced them (a window in a wall made whole), are drawn over
        it, by their own."""
        out = {}
        if groups.get("demolished"):
            out["demolished"] = demolished_lines(groups["demolished"])
        shapes = {
            style: oriented(Part.makeCompound(group))
            for style, group in groups.items()
            if group and style != "demolished"
        }
        if not shapes:
            return out
        return {**out, **visible_lines(shapes)}

    def visible_lines(shapes, hidden_by=()):
        """{key: projection markup} of each oriented shape's visible lines, all of `shapes`
        and `hidden_by` hiding one another in one pass."""
        algo = Part.HLRBRep.Algo()
        for shape in [*shapes.values(), *hidden_by]:
            algo.add(shape)
        algo.setProjector(vector((0, 0, 0)), vector((0, 0, 1)), vector((1, 0, 0)))
        algo.update()
        algo.hide()
        lines = Part.HLRBRep.HLRToShape(algo)
        out = {}
        for key, shape in shapes.items():
            edges = []
            for extract in (lines.vCompound, lines.outLineVCompound):
                found = extract(shape)
                if found is not None and not found.isNull():
                    edges += found.Edges
            runs = []
            for edge in edges:
                points = edge.discretize(Deflection=0.05 * scale)
                runs.append("M " + " L ".join(f"{p.x:.2f} {p.y:.2f}" for p in points))
            if runs:
                # As TechDraw writes a projection: model units, y up (flipped).
                out[key] = projection_group(
                    f'<g fill="none" stroke="rgb(0, 0, 0)" stroke-linecap="butt" '
                    f'stroke-linejoin="miter" stroke-width="{0.13 * scale}" '
                    f'transform="scale(1, -1)"><path d="{" ".join(runs)}"/></g>'
                )
        return out

    def demolished_lines(shapes):
        """Demolished elements' visible lines in the building as it stood: a window seen in
        its opening, a partition behind the facade hidden by it. Without that building (no
        occluders), they draw over what replaced them, by their own."""
        if not occluders:
            return project_svg(Part.makeCompound(shapes))
        found = visible_lines(
            {"demolished": oriented(Part.makeCompound(shapes))},
            [oriented(Part.makeCompound(list(occluders)))],
        )
        return found.get("demolished", "")

    def shapes_of(groups):
        return {style: [o.Shape for o in group.values()] for style, group in groups.items()}

    def ceilings_seen():
        """Revit's Reflected Ceiling Plan: the level's ceilings above the cut, their edges and
        openings where they lie in plan (as a mirror on the floor shows them), and an acoustic
        tile ceiling's 600 mm grid in it."""
        from tetragon.presentation import clip_segment

        out = []
        for id in selected:
            spec = specs[id]
            if spec["kind"] != "ceiling" or levels[spec["storey"]] + spec["height_mm"] <= pos:
                continue
            rings = [[tuple(p) for p in ring] for ring in [spec["outline"], *spec["openings"]]]
            lines = crop_lines([[*ring, ring[0]] for ring in rings])
            d = " ".join(path([paper((*p, pos)) for p in line]) for line in lines)
            out.append(
                f'<path class="ceiling" data-element="{id}" d="{d}" fill="none" '
                'stroke="#202b30" stroke-width=".25"/>'
            )
            if "tile" not in spec.get("material", "").lower():
                continue
            xs, ys = [p[0] for p in rings[0]], [p[1] for p in rings[0]]
            segments = []
            for x in range(math.ceil(min(xs) / 600) * 600, math.floor(max(xs)) + 1, 600):
                segments += clip_segment(rings, (x, min(ys) - 1), (x, max(ys) + 1))
            for y in range(math.ceil(min(ys) / 600) * 600, math.floor(max(ys)) + 1, 600):
                segments += clip_segment(rings, (min(xs) - 1, y), (max(xs) + 1, y))
            grid = " ".join(path([paper((*p, pos)) for p in line]) for line in crop_lines(segments))
            if grid:
                out.append(
                    f'<path class="ceiling-grid" data-element="{id}" d="{grid}" fill="none" '
                    'stroke="#8e918c" stroke-width=".13"/>'
                )
        return out

    def stair_hatch(room, points):
        """A light dotted fill for a flagged stair well whose flights are not modelled."""
        from tetragon.presentation import inside

        # A flight is a sweep over the well that starts near its storey's floor and rises;
        # roof pieces and dormers of a loft storey lie over the well but higher up.
        floor = levels[room["storey"]]
        for id, obj in selected.items():
            box = obj.Shape.BoundBox
            if (
                specs[id]["kind"] in ("sweep", "stair")
                and box.ZMin < floor + 500
                and box.ZMax > floor + 400
                and inside([room["outline"]], (box.Center.x, box.Center.y))
            ):
                return ""
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        marks = []
        for row in range(math.floor(min(ys) / 1.2), math.ceil(max(ys) / 1.2) + 1):
            for col in range(math.floor(min(xs) / 1.2), math.ceil(max(xs) / 1.2) + 1):
                x, y = (col + (row % 2) / 2) * 1.2, row * 1.2
                if inside([points], (x, y)):
                    marks.append(f"M{x:.3f},{y:.3f}l.22,-.22")
        return f'<path class="stair-hatch" data-room="{room["id"]}" d="{"".join(marks)}" fill="none" stroke="#8e918c" stroke-width=".1" stroke-linecap="round"/>'

    parts = []
    if drawing["kind"] == "elevation" or top_projection or axon:
        if presentation:
            from tetragon.presentation import coloured_faces

            if styles:
                # Painted in one depth order, existing faces halftone in it; demolished
                # elements over it.
                groups = phase_groups(selected, styles)
                standing = {**groups["halftone"], **groups["by_category"]}
                if standing:
                    parts.append(
                        coloured_faces(standing, specs, drawing, paper, path, styles=styles)
                    )
                if groups["demolished"]:
                    shapes = [o.Shape for o in groups["demolished"].values()]
                    parts += phase_wrap({"demolished": demolished_lines(shapes)}, scale)
            else:
                parts.append(coloured_faces(selected, specs, drawing, paper, path))
        elif styles:
            parts += phase_wrap(project_layers(shapes_of(phase_groups(selected, styles))), scale)
        else:
            parts.append(project_svg(compound))
    else:
        if plan:
            if (
                presentation
                and not drawing.get("source_overlay")
                and drawing.get("show_rooms", True)
            ):
                for room in project.get("rooms", []):
                    outline = room["outline"]
                    if crop and room["storey"] == active_storey["id"]:
                        outline = clip_polygon(outline, crop)
                    if room["storey"] == active_storey["id"] and len(outline) >= 3:
                        room = dict(room, outline=[list(p) for p in outline])
                        points = [paper((*p, pos)) for p in room["outline"]]
                        wet = "bad" in room["name"].lower()
                        fill = scheme_colors.get(room_value(room), "#ffffff")
                        parts.append(
                            f'<path class="room-wash" d="{path(points, True)}" fill="{fill}"/>'
                        )
                        if room.get("stair_well"):
                            parts.append(stair_hatch(room, points))
                        if presentation.get("floor_patterns"):
                            from tetragon.presentation import clip_segment

                            polygon = [list(p) for p in room["outline"]]
                            x0, x1 = min(p[0] for p in polygon), max(p[0] for p in polygon)
                            y0, y1 = min(p[1] for p in polygon), max(p[1] for p in polygon)
                            spacing = 300 if wet else 180
                            segments = []
                            for y in range(
                                math.floor(y0 / spacing) * spacing,
                                math.ceil(y1 / spacing) * spacing + 1,
                                spacing,
                            ):
                                segments.extend(clip_segment([polygon], (x0 - 1, y), (x1 + 1, y)))
                            if wet:
                                for x in range(
                                    math.floor(x0 / spacing) * spacing,
                                    math.ceil(x1 / spacing) * spacing + 1,
                                    spacing,
                                ):
                                    segments.extend(
                                        clip_segment([polygon], (x, y0 - 1), (x, y1 + 1))
                                    )
                            strokes = " ".join(
                                path([paper((*p, pos)) for p in segment]) for segment in segments
                            )
                            parts.append(
                                f'<path class="floor-surface" d="{strokes}" stroke="#d6d6d6" stroke-width=".08" fill="none"/>'
                            )
            ledges = [] if ceiling_plan else balcony_support_ledges(objects, project, active_storey)
            for balcony_id, wall_id, face in ledges:
                contours = " ".join(
                    path([paper((v.x, v.y, v.z)) for v in wire.discretize(Deflection=0.5)], True)
                    for wire in face.Wires
                )
                parts.append(
                    f'<g class="projection" data-role="balcony-support-ledge" data-element="{balcony_id}" data-support="{wall_id}" data-area-mm2="{face.Area:.4f}"><path d="{contours}" fill="#eeeeee" fill-rule="evenodd" stroke="#74796e" stroke-width=".13"/></g>'
                )
            below = {
                id: o
                for id, o in selected.items()
                if specs[id]["kind"] == "balcony"
                or (
                    specs[id]["kind"] in ("slab", "sweep", "railing")
                    and o.Shape.BoundBox.ZMax < pos
                )
            }
            if ceiling_plan:  # it looks up: nothing under its cut shows
                below = {}
            background = [o.Shape for id, o in below.items() if id not in styles]
            # Show the actual lower geometry visible through active-floor voids.
            # A shaft reveals only the clipped objects below it, not the whole lower floor.
            from tetragon.freecad_native import prism

            for id in () if ceiling_plan else selected:
                spec = specs[id]
                if spec["kind"] != "slab" or not spec.get("openings"):
                    continue
                floor_z = levels[spec["storey"]] + spec["base_mm"]
                lower_z = min(levels.values()) - 1000
                if floor_z <= lower_z:
                    continue
                for hole in spec["openings"]:
                    mask = prism([(x, y, lower_z) for x, y in hole], (0, 0, floor_z - lower_z))
                    bb = mask.BoundBox
                    for lower_id, obj in objects.items():
                        ob = obj.Shape.BoundBox
                        if lower_id in selected or any(
                            getattr(ob, a + "Max") <= getattr(bb, a + "Min")
                            or getattr(ob, a + "Min") >= getattr(bb, a + "Max")
                            for a in ("X", "Y", "Z")
                        ):
                            continue
                        clipped = obj.Shape.common(mask)
                        if not clipped.isNull():
                            background.append(clipped)
            if background:
                parts.append(project_svg(Part.makeCompound(background)))
            overridden = {id: o for id, o in below.items() if id in styles}
            if overridden:
                groups = shapes_of(phase_groups(overridden, styles))
                parts += phase_wrap(project_layers(groups), scale)
            if ceiling_plan:
                parts += ceilings_seen()
        else:
            mins, maxs = (
                [bounds.XMin - 1, bounds.YMin - 1, bounds.ZMin - 1],
                [bounds.XMax + 1, bounds.YMax + 1, bounds.ZMax + 1],
            )
            index = {"x": 0, "y": 1}[axis]
            if sign > 0:
                maxs[index] = min(maxs[index], pos)
            else:
                mins[index] = max(mins[index], pos)
            if all(b > a for a, b in zip(mins, maxs, strict=True)):
                clip = Part.makeBox(*(b - a for a, b in zip(mins, maxs, strict=True)), vector(mins))
                if styles:
                    groups = {}
                    for style, group in shapes_of(phase_groups(selected, styles)).items():
                        shape = Part.makeCompound(group).common(clip) if group else None
                        groups[style] = [shape] if shape and not shape.isNull() else []
                    parts += phase_wrap(project_layers(groups), scale)
                else:
                    beyond = compound.common(clip)
                    if not beyond.isNull():
                        parts.append(project_svg(beyond))
        normal = vector({"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[axis])
        cut_count = 0

        def fused(shapes):
            return (
                shapes[0].multiFuse(shapes[1:]).removeSplitter() if len(shapes) > 1 else shapes[0]
            )

        def cut_parts(selected):
            """The cut through `selected`: walls fused by role, every other element on its
            own (as one layer of phase_layers where a filter overrides elements)."""
            nonlocal cut_count
            parts = []
            # The envelope (exterior and unspecified walls) keeps the hatched cut. Partitions get
            # their own solid infill, cut back by the envelope so they butt against its inner
            # face, as the model's junction ownership does.
            walls = [
                obj.Shape
                for id, obj in selected.items()
                if specs[id]["kind"] == "wall" and specs[id].get("role") != "interior"
            ]
            partitions = [
                obj.Shape
                for id, obj in selected.items()
                if specs[id]["kind"] == "wall" and specs[id].get("role") == "interior"
            ]
            cuts = []
            for id, obj in selected.items():
                kind = specs[id]["kind"]
                # A plan draws a stair as Revit does (its symbol below), not as a cut through it.
                if kind == "wall" or (plan and kind == "stair"):
                    continue
                if kind == "dormer":
                    # Its front, cheeks and roof cut as construction, its window as joinery.
                    from tetragon.dormers import PARTS

                    members, _ = solid_parts(obj)  # `parts` is the sheet's own
                    construction = [solid for index, solid in members if index < PARTS]
                    joinery = [solid for index, solid in members if index >= PARTS]
                    if construction:
                        cuts.append((id, Part.makeCompound(construction), True))
                    if joinery:
                        cuts.append((id, Part.makeCompound(joinery), False))
                    continue
                cuts.append(
                    (
                        id,
                        obj.Shape,
                        kind in ("slab", "roof", "cornice", "column")
                        or (kind == "sweep" and "masonry" in specs[id].get("material", "").lower()),
                    )
                )
            if partitions:
                inner = fused(partitions)
                if walls:
                    inner = inner.cut(fused(walls))
                cuts.insert(0, ("interior-walls", inner, "interior"))
            if walls:
                cuts.insert(0, ("joined-walls", fused(walls), True))
            for id, shape, material_cut in cuts:
                if presentation and specs.get(id, {}).get("kind") == "window":
                    # A light symbol, as in the reference plans: a thin frame and a glass hairline
                    # in the reveal, with the sill and window-board lines across it. A heavy dark
                    # cut of every frame member read as a railing, heavier than the walls.
                    from tetragon.presentation import solid_material

                    spec = specs[id]
                    members, count = solid_parts(selected[id])
                    pieces = {"window-frame": [], "window-glass": []}
                    for index, solid in members:
                        glass = solid_material(spec, index, count, presentation)[1] == "glass"
                        for wire in solid.slice(normal, pos):
                            pts = [paper((p.x, p.y, p.z)) for p in wire.discretize(Deflection=0.5)]
                            if len(pts) > 1:
                                role = "window-glass" if glass else "window-frame"
                                pieces[role].append(path(pts, wire.isClosed()))
                    for role, weight in (("window-frame", ".13"), ("window-glass", ".09")):
                        if pieces[role]:
                            cut_count += 1
                            parts.append(
                                f'<path class="cut" data-element="{id}" data-role="{role}" d="{" ".join(pieces[role])}" fill="#ffffff" fill-rule="evenodd" stroke="#202b30" stroke-width="{weight}"/>'
                            )
                    if any(pieces.values()):
                        host = specs[spec["host"]]
                        run = math.dist(host["start"], host["end"])
                        ux, uy = ((host["end"][i] - host["start"][i]) / run for i in (0, 1))
                        faces = []
                        for side in (-0.5, 0.5):
                            across = side * host["thickness_mm"]
                            ends = [
                                paper(
                                    (
                                        host["start"][0] + ux * along - uy * across,
                                        host["start"][1] + uy * along + ux * across,
                                        pos,
                                    )
                                )
                                for along in (
                                    spec["offset_mm"],
                                    spec["offset_mm"] + spec["width_mm"],
                                )
                            ]
                            faces.append(path(ends))
                        parts.append(
                            f'<path class="window-sill" data-element="{id}" d="{" ".join(faces)}" fill="none" stroke="#202b30" stroke-width=".13"/>'
                        )
                    continue
                contours = []
                polygons = []
                for wire in shape.slice(normal, pos):
                    pts = [paper((p.x, p.y, p.z)) for p in wire.discretize(Deflection=0.5)]
                    if len(pts) > 1:
                        contours.append(path(pts, wire.isClosed()))
                        if wire.isClosed():
                            polygons.append(pts)
                if contours:
                    cut_count += 1
                    if material_cut == "interior":
                        fill = "#a3a69e" if presentation else "#c9cdcd"
                    else:
                        fill = (
                            ("#45483f" if presentation else "#e6e8e8") if material_cut else "white"
                        )
                    role = ' data-wall-class="interior"' if material_cut == "interior" else ""
                    parts.append(
                        f'<path class="cut" data-element="{id}"{role} d="{" ".join(contours)}" fill="{fill}" fill-rule="evenodd" stroke="#202b30" stroke-width="{0.45 if material_cut else 0.22}"/>'
                    )
                    if material_cut is True:
                        hatches = " ".join(path(segment) for segment in hatch_segments(polygons))
                        parts.append(
                            f'<path class="material-hatch" d="{hatches}" fill="none" stroke="{"#777a70" if presentation else "#acb3b5"}" stroke-width=".13"/>'
                        )
            return parts

        if styles:
            parts += phase_layers(selected, styles, scale, lambda group: "".join(cut_parts(group)))
        else:
            parts += cut_parts(selected)
        if not cut_count:
            raise ValueError("Cut plane does not intersect model geometry")

    # Elevation windows and doors: their extent along the view, paper box and whether their
    # host wall faces the viewer.
    openings = []
    if drawing["kind"] == "elevation":
        depth = "xy".index(axis)
        for id, obj in selected.items():
            spec = specs[id]
            if spec["kind"] not in ("window", "door"):
                continue
            bb = obj.Shape.BoundBox
            corners = [paper(p) for p in [(bb.XMin, bb.YMin, bb.ZMin), (bb.XMax, bb.YMax, bb.ZMax)]]
            xs, ys = zip(*corners, strict=True)
            host = specs[spec["host"]]
            run = math.dist(host["start"], host["end"])
            facing = (host["end"][1] - host["start"][1], host["start"][0] - host["end"][0])
            openings.append(
                (
                    ((bb.XMin, bb.XMax), (bb.YMin, bb.YMax))[depth],
                    (min(xs), min(ys), max(xs), max(ys)),
                    facing[depth] * sign / run >= 0.5,
                )
            )

    annotations = []
    dimension_lines = []  # each dimension string's line on paper, which markers stand outside

    room_labels = []  # (x, y, size, bottom) of each room tag drawn, paper mm

    def text(x, y, value, size=2.5, anchor="middle", extra=""):
        return f'<text x="{x:.3f}" y="{y:.3f}" text-anchor="{anchor}" font-size="{size}" {extra}>{html.escape(str(value))}</text>'

    def dimension(a, b, offset, label=None, *, prefix="", position="auto"):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length < 3:
            return
        nx, ny = -dy / length, dx / length
        aa, bb = (a[0] + nx * offset, a[1] + ny * offset), (b[0] + nx * offset, b[1] + ny * offset)
        annotations.append(
            f'<path class="dimension" d="M{a[0]},{a[1]} L{aa[0] + nx * 2},{aa[1] + ny * 2} M{b[0]},{b[1]} L{bb[0] + nx * 2},{bb[1] + ny * 2} M{aa[0]},{aa[1]} L{bb[0]},{bb[1]}"/>'
        )
        for p in (aa, bb):
            annotations.append(f'<path class="dimension" d="M{p[0] - 1},{p[1] + 1}l2,-2"/>')
        dimension_lines.append((aa, bb))
        x, y = (aa[0] + bb[0]) / 2, (aa[1] + bb[1]) / 2
        angle = math.degrees(math.atan2(dy, dx))
        if angle > 90 or angle < -90:
            angle += 180
        mm = approximate_mm(length * scale) if prefix else length * scale
        value = prefix + (label if label is not None else f"{mm:.0f}")
        if prefix and drawing["kind"] == "elevation" and abs(dy) < 1e-6:
            if drawing.get("balcony_dimension_layout", "each") == "column":
                # One label per column of balconies of one width, under the facade (see
                # place_balcony_columns): this balcony's own line and ticks are dropped.
                del annotations[-3:]
                ca_columns.append((min(aa[0], bb[0]), max(aa[0], bb[0]), value))
                return
            # Ca. labels in an elevation are placed together once all are known, so every
            # balcony on the facade reads the same way (see place_balcony_labels).
            ca_labels.append((len(annotations), x, y, value, angle))
            annotations.append("")
            return
        if position == "beside" and length < 0.75 * label_width(value, 2.5):
            out = (nx, ny) if offset >= 0 else (-nx, -ny)
            x, y, across = dimension_label_beside(aa, bb, value, out)
            annotations.append(label_text(x, y + 0.8, y, value, across))
            return
        if position != "centre":
            x, y = dimension_label_point(aa, bb, value)
        annotations.append(label_text(x, y - 1, y, value, angle))

    def label_text(x, baseline, y, value, angle):
        return text(
            x,
            baseline,
            value,
            2.3,
            extra=f'class="dimension-label" transform="rotate({angle} {x} {y})" paint-order="stroke" stroke="white" stroke-width="1" stroke-linejoin="round"',
        )

    ca_labels = []
    ca_columns = []

    def place_balcony_labels():
        """Centre every Ca. label on its balcony. They hang below their lines when every one
        is clear of the facing windows and doors there (sales pages print them unboxed at
        2.5 mm); otherwise all keep the place above the line, nearest the balcony. One rule
        per facade, never a label slid along its line on its own."""
        boxes = [box for _, box, facing in openings if facing]

        def clear(x, y, value):
            half = label_width(value, 2.5) / 2
            return gl + half <= x <= gl + gw - half and all(
                x + half <= x0 or x - half >= x1 or y + 3.5 <= y0 or y + 0.6 >= y1
                for x0, y0, x1, y1 in boxes
            )

        below = all(clear(x, y, value) for _, x, y, value, _ in ca_labels)
        for index, x, y, value, angle in ca_labels:
            annotations[index] = label_text(x, y + 2.9 if below else y - 1, y, value, angle)

    def place_balcony_columns():
        """One Ca. width per column of balconies of one width (the same span on the facade),
        in a row 6 mm under the facade, its label hanging under the line (user, 2026-11-24:
        a label under each balcony stood on the window below it, "ligner et rod")."""
        y = gt + gh + 6
        for x0, x1, value in sorted(set((round(a, 2), round(b, 2), v) for a, b, v in ca_columns)):
            annotations.append(
                f'<path class="dimension" d="M{x0},{y - 1.5} L{x0},{y + 1.5} M{x1},{y - 1.5} L{x1},{y + 1.5} M{x0},{y} L{x1},{y}"/>'
            )
            for p in (x0, x1):
                annotations.append(f'<path class="dimension" d="M{p - 1},{y + 1}l2,-2"/>')
            annotations.append(label_text((x0 + x1) / 2, y + 2.9, y, value, 0))

    gx0, gx1, gy0, gy1 = geometry_limits
    gl, gt = left + (gx0 - xmin) / scale, top + (gy0 - ymin) / scale
    gw, gh = (gx1 - gx0) / scale, (gy1 - gy0) / scale
    if show_dimensions and not axon and not partial:
        dimension((gl, gt + gh), (gl + gw, gt + gh), 22, f"{gx1 - gx0:.0f} overall")
        dimension((gl, gt), (gl, gt + gh), 22, f"{gy1 - gy0:.0f} overall")
    if plan and not top_projection:
        chains = []
        for id in selected:
            spec = specs[id]
            if (
                show_dimensions
                and spec["kind"] == "wall"
                and spec.get("role") == "exterior"
                and levels[spec["storey"]] + spec["base_mm"]
                < pos
                < levels[spec["storey"]] + spec["base_mm"] + spec["height_mm"]
            ):
                length = math.dist(spec["start"], spec["end"])
                ux, uy = (
                    (spec["end"][0] - spec["start"][0]) / length,
                    (spec["end"][1] - spec["start"][1]) / length,
                )
                positions = [0, length]
                for opening in specs.values():
                    if opening.get("host") == id:
                        positions.extend(
                            [opening["offset_mm"], opening["offset_mm"] + opening["width_mm"]]
                        )
                positions = sorted(set(positions))
                start, end = paper((*spec["start"], pos)), paper((*spec["end"], pos))
                nx, ny = -(end[1] - start[1]) * scale / length, (end[0] - start[0]) * scale / length
                # A chain sits outside its wall's own face and what stands against it within its
                # length: its openings, any balcony or stair part starting within 1 m of the face
                # (a balcony may stand off it), and stair parts and screens hanging off those,
                # up to 6 m out. A neighbouring wing's balcony further out does not count.
                # Measured to the plan's far edge instead, a court wall's or an oblique wall's
                # extension lines crossed the court or the sheet (a middle wing, 9° wing
                # and neck). A separate outer chain gives the overall dimensions. Only walls at
                # the cut.
                run = math.dist(start, end)
                reach, ahead = 0, []
                for other, obj in selected.items():
                    if other != id and not (
                        specs[other].get("host") == id
                        or specs[other]["kind"] in ("balcony", "sweep")
                    ):
                        continue
                    outs = []
                    for vertex in obj.Shape.Vertexes:
                        x, y = paper((vertex.X, vertex.Y, pos))
                        along = (
                            (x - start[0]) * (end[0] - start[0])
                            + (y - start[1]) * (end[1] - start[1])
                        ) / run
                        out = nx * (x - start[0]) + ny * (y - start[1])
                        # The wall's own face counts in full: a corner joint can carry it
                        # past the wall's length.
                        if (other == id or -1e-6 <= along <= run + 1e-6) and out <= 6000 / scale:
                            outs.append(out)
                    if outs and (other == id or specs[other].get("host") == id):
                        reach = max(reach, *outs)
                    elif outs:
                        ahead.append((min(outs), max(outs), specs[other]["kind"] == "sweep"))
                face = reach
                for near, far, hung in sorted(ahead):
                    if near <= face + 1000 / scale or (hung and near <= reach + 300 / scale):
                        reach = max(reach, far)
                line = (round(nx, 3), round(ny, 3), round(nx * start[0] + ny * start[1], 1))
                chains.append((line, reach, spec, positions, ux, uy))
        # Collinear segments of one facade share the furthest reach, so their chains align.
        furthest = {}
        for line, reach, *_ in chains:
            furthest[line] = max(furthest.get(line, 0), reach)
        for line, _, spec, positions, ux, uy in chains:
            for a, b in zip(positions, positions[1:], strict=False):
                ends = [(spec["start"][0] + ux * t, spec["start"][1] + uy * t) for t in (a, b)]
                if not all(in_crop(end) for end in ends):
                    continue  # a cropped plan dimensions what it shows
                dimension(
                    paper((spec["start"][0] + ux * a, spec["start"][1] + uy * a, pos)),
                    paper((spec["start"][0] + ux * b, spec["start"][1] + uy * b, pos)),
                    10 + furthest[line],
                )
        shown_rooms = []
        for room in (
            []
            if drawing.get("source_overlay") or not drawing.get("show_rooms", True)
            else project.get("rooms", [])
        ):
            if room["storey"] != active_storey["id"]:
                continue
            # A room's area and label point are the whole room's, as Revit's room tag gives
            # them in a callout or a cropped view: the tag shows where its point is in the
            # region, with the room's own area, not the area of the part the crop leaves.
            whole = room["outline"]
            cross = [
                a[0] * b[1] - b[0] * a[1] for a, b in zip(whole, whole[1:] + whole[:1], strict=True)
            ]
            area = abs(sum(cross)) / 2e6
            center = room.get("label_position") or [
                sum(
                    (a[i] + b[i]) * c
                    for a, b, c in zip(whole, whole[1:] + whole[:1], cross, strict=True)
                )
                / (3 * sum(cross))
                for i in (0, 1)
            ]
            if crop:  # filled as far as the region shows it, tagged if its point is there
                cut = clip_polygon(whole, crop)
                if len(cut) < 3:
                    continue
                room = dict(room, outline=[list(p) for p in cut])
            shown_rooms.append(room)
            if crop and not in_crop(center):
                continue
            poly = room["outline"]
            x, y = paper((*center, pos))
            # Narrow rooms (kitchens, baths) shrink or move the name so its backing stays
            # off the walls; an explicit label_position is kept.
            x, y, size = fit_room_label(
                [paper((*p, pos)) for p in poly],
                room["name"],
                3,
                (x, y),
                fixed=bool(room.get("label_position")),
            )
            # A white halo masks the hatch, grid and stair lines under a room's name, as on any
            # architect's sheet, presentation or not.
            label_style = (
                'class="room-tag" paint-order="stroke" stroke="white" stroke-width="1"'
                ' stroke-linejoin="round"'
            )
            annotations.append(text(x, y, room["name"], size, extra=label_style))
            bottom = y + (size + 1 + min(2.5, size) if drawing.get("show_room_areas", True) else 0)
            room_labels.append((x, y, size, bottom))
            if drawing.get("show_room_areas", True):
                annotations.append(
                    text(x, y + size + 1, f"≈ {area:.1f} m²", min(2.5, size), extra=label_style)
                )
        if scheme and shown_rooms:
            # Revit's Color Fill: each room in its value's colour under the walls (a
            # presentation plan's room washes take it already), and the legend in the corner.
            if not presentation:
                parts[:0] = [
                    f'<path class="color-fill" d="{path([paper((*p, pos)) for p in r["outline"]], True)}" '
                    f'fill="{scheme_colors[room_value(r)]}" stroke="none"/>'
                    for r in shown_rooms
                ]
            annotations.append(
                legend_svg(legend(shown_rooms, scheme, scheme_colors), scheme, 16, 18)
            )
    marks = opening_marks(project)  # as the project browser names them
    # The envelope: exterior walls, and walls of no stated role, as the cut draws them.
    facades = [s for s in specs.values()
               if s["kind"] == "wall" and s.get("role") != "interior"]  # fmt: skip

    def behind_facade(point, host):
        """Whether another exterior wall stands between `point` (an opening's middle, model
        mm) and an elevation's viewer: its centre line crossed by the line of sight in plan,
        nearer the viewer, and its height covering the point's."""
        toward = (sign, 0.0) if axis == "x" else (0.0, sign)
        for wall in facades:
            if wall["id"] == host["id"]:
                continue
            bottom = levels[wall["storey"]] + wall.get("base_mm", 0)
            if not bottom <= point[2] <= bottom + wall["height_mm"]:
                continue
            (ax, ay), (bx, by) = wall["start"], wall["end"]
            ex, ey = bx - ax, by - ay
            det = toward[0] * -ey - toward[1] * -ex
            if abs(det) < 1e-9:
                continue  # along the line of sight
            px, py = ax - point[0], ay - point[1]
            ahead = (px * -ey - py * -ex) / det  # along the sight line, toward the viewer
            along = (toward[0] * py - toward[1] * px) / det  # along the wall, 0 to 1
            if ahead > wall["thickness_mm"] and 0 <= along <= 1:
                return True
        return False

    for id in selected:
        if top_projection or axon or ceiling_plan:  # a ceiling plan tags its ceilings
            break
        spec = specs[id]
        if spec["kind"] not in ("window", "door"):
            continue
        host = specs[spec["host"]]
        length = math.dist(host["start"], host["end"])
        ux, uy = (
            (host["end"][0] - host["start"][0]) / length,
            (host["end"][1] - host["start"][1]) / length,
        )
        along = spec["offset_mm"] + spec["width_mm"] / 2
        z = levels[spec["storey"]] + host["base_mm"] + spec["sill_mm"] + spec["height_mm"] / 2
        middle = (host["start"][0] + ux * along, host["start"][1] + uy * along, z)
        if not in_crop(middle):
            continue  # tagged where it shows
        x, y = paper(middle)
        angle = 0
        if plan:
            # Beside the wall, on the side the door doesn't swing into, so the mark stays
            # clear of the swing's arc; a window's mark on the inside.
            side = 1
            if spec["kind"] == "door" and spec.get("door_type") != "opening":
                side = -1 if spec.get("swing", "in") == "in" else 1
            inside = side * (host["thickness_mm"] / 2 + 5 * scale)
            x, y = paper(
                (
                    host["start"][0] + ux * along - uy * inside,
                    host["start"][1] + uy * along + ux * inside,
                    z,
                )
            )
            angle = math.degrees(math.atan2(-uy, ux))
            if angle > 90 or angle < -90:
                angle += 180
        label_extra = f'class="opening-tag" transform="rotate({angle} {x} {y})" paint-order="stroke" stroke="white" stroke-width="1.2" stroke-linejoin="round"'
        if drawing["kind"] == "section":
            continue
        # Elevations tag only what the viewer sees: openings in the envelope facing the
        # viewer, not behind a nearer wall of it (a shed's window behind the building), so
        # no label stands on the facade for a door inside it.
        facing = (uy, -ux)
        if not plan and (
            facing[0 if axis == "x" else 1] * sign < 0.5
            or host.get("role") == "interior"
            or behind_facade(middle, host)
        ):
            continue
        tag_y, size_y = y - 1, y + 4
        if not plan:
            # On an elevation a window's tags stand in the wall under its sill, clear of its
            # frame and bars; a door's on its own leaf, half way up, since over its head they
            # would meet the tags of the window above.
            half = spec["height_mm"] / 2
            if spec["kind"] == "door":
                tag_y, size_y = y - 1.2, y + 2.0
            else:
                _, sill = paper((middle[0], middle[1], z - half))
                tag_y, size_y = sill + 3.2, sill + 6.0
        if show_tags:
            annotations.append(
                text(
                    x,
                    tag_y,
                    marks[id],
                    2.4,
                    extra=label_extra,
                )
            )
        if not plan and show_tags:
            annotations.append(
                text(
                    x,
                    size_y,
                    f"{spec['width_mm']:.0f} × {spec['height_mm']:.0f}",
                    2.1,
                    extra=label_extra,
                )
            )
        if drawing.get("show_sill_heights") and spec["kind"] == "window":
            storey = next(s for s in project["storeys"] if s["id"] == spec["storey"])
            sill = host["base_mm"] + spec["sill_mm"] - storey.get("finished_floor_offset_mm", 0)
            proof = spec.get("parameter_evidence", {}).get("sill_mm", {})
            mark = "" if proof.get("status") in ("documented", "measured") else "*"
            annotations.append(
                text(
                    x,
                    y + 2 if plan else size_y + 2.8,
                    f"BK {sill:.0f}{mark}",
                    2.1,
                    extra=label_extra,
                )
            )
        if plan and spec["kind"] == "door":
            from tetragon.opening_layout import door_swings

            for arc, hinge_point in door_swings(spec, host):
                if crop:
                    runs = crop_lines([arc, [hinge_point, arc[-1]]])
                    if runs:
                        d = " ".join(path([paper((x, y, pos)) for x, y in r]) for r in runs)
                        annotations.append(
                            f'<path class="door-swing" data-element="{id}" data-host-role="{host.get("role", "exterior")}" d="{d}"/>'
                        )
                    continue
                points = [paper((x, y, pos)) for x, y in arc]
                hp = paper((*hinge_point, pos))
                annotations.append(
                    f'<path class="door-swing" data-element="{id}" data-host-role="{host.get("role", "exterior")}" d="{path(points)} M{hp[0]},{hp[1]} L{points[-1][0]},{points[-1][1]}"/>'
                )
    if ceiling_plan:  # each ceiling's height above its level, tagged in it as Revit's does
        for id in selected:
            spec = specs[id]
            if spec["kind"] != "ceiling" or levels[spec["storey"]] + spec["height_mm"] <= pos:
                continue
            ring = spec["outline"]
            middle = (sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))
            if in_crop((*middle, pos)):
                x, y = paper((*middle, pos))
                for rx, ry, rsize, bottom in room_labels:
                    if abs(rx - x) < 4 * rsize and ry - 2 * rsize < y < bottom + 3:
                        x, y = rx, bottom + 3.2  # under the room's name and area
                        break
                annotations.append(
                    text(
                        x,
                        y,
                        f"{spec['height_mm']:g}",
                        2.5,
                        extra='class="ceiling-tag" paint-order="stroke" stroke="white" '
                        'stroke-width="1" stroke-linejoin="round"',
                    )
                )
    if plan and not top_projection and not ceiling_plan:
        from tetragon.stair_details import stair_arrival, stair_plan, stairs_arriving

        def stair_symbol(id, roles, walk_line, label):
            """Draw a stair's lines by role, and its walk line with the arrow at its end and
            `label` (UP or DN) before its start."""
            for role, polylines in roles:
                polylines = crop_lines(polylines)
                if polylines:
                    d = " ".join(path([paper((x, y, pos)) for x, y in line]) for line in polylines)
                    annotations.append(f'<path class="stair-{role}" data-element="{id}" d="{d}"/>')
            if crop and not all(in_crop(p) for p in walk_line):
                runs = crop_lines([walk_line])  # its walk line where it shows, unlabelled
                if runs:
                    d = " ".join(path([paper((x, y, pos)) for x, y in r]) for r in runs)
                    annotations.append(f'<path class="stair-walk" data-element="{id}" d="{d}"/>')
                return
            walk = [paper((x, y, pos)) for x, y in walk_line]
            if len(walk) < 2:
                return
            (ax, ay), (bx, by) = walk[-2], walk[-1]
            length = math.hypot(bx - ax, by - ay) or 1
            ux, uy = (bx - ax) / length, (by - ay) / length
            head = [
                (bx - ux * 2 - uy * 0.9, by - uy * 2 + ux * 0.9),
                (bx, by),
                (bx - ux * 2 + uy * 0.9, by - uy * 2 - ux * 0.9),
            ]
            annotations.append(
                f'<path class="stair-walk" data-element="{id}" d="{path(walk)} {path(head)}"/>'
            )
            (sx, sy), (nx, ny) = walk[0], walk[1]
            length = math.hypot(nx - sx, ny - sy) or 1
            css = "stair-up" if label == "UP" else "stair-down"
            annotations.append(
                text(
                    sx - (nx - sx) / length * 2.5,
                    sy - (ny - sy) / length * 2.5 + 0.8,
                    label,
                    2.2,
                    extra=f' data-element="{id}" class="{css}"',
                )  # fmt: skip
            )

        for id in selected:
            spec = specs[id]
            if spec["kind"] != "stair":
                continue
            symbol = stair_plan(spec, pos - levels[spec["storey"]])
            roles = (("below", symbol["below"]), ("above", symbol["above"]),
                     ("break", symbol["breaks"]))  # fmt: skip
            stair_symbol(id, roles, symbol["walk"], "UP")
        if active_storey:
            # The stair from the level below, as Revit draws it here: its part above that
            # level's cut (taken as high above it as this plan's cut is above this level).
            cut_height = pos - levels[active_storey["id"]]
            for spec in stairs_arriving(project, active_storey["id"]):
                symbol = stair_arrival(spec, cut_height)
                roles = (("below", symbol["lines"]), ("break", symbol["breaks"]))
                stair_symbol(spec["id"], roles, symbol["walk"], "DN")
    if not plan and not axon and (not presentation or presentation["show_levels"]):
        for storey in project["storeys"]:
            finished = storey["elevation_mm"] + storey.get("finished_floor_offset_mm", 0)
            y = top + (-finished - ymin) / scale
            if top - 5 <= y <= top + view_h + 5:
                annotations.append(
                    f'<path class="level" d="M{left - 5},{y} H{left + view_w + 6}"/>'
                )
                annotations.append(
                    text(
                        left + view_w + 8,
                        y - 1,
                        f"{finished / 1000:+.3f} · {storey['name']}",
                        2.5,
                        "start",
                        'class="level-label"',
                    )
                )
    for start, end, name in grid_lines:
        a, b = paper(start), paper(end)
        length = math.dist(a, b) or 1
        cx, cy = b[0] + (b[0] - a[0]) / length * bubble, b[1] + (b[1] - a[1]) / length * bubble
        label = html.escape(name)
        annotations.append(f'<path class="grid" data-grid="{label}" d="{path([a, b])}"/>')
        annotations.append(f'<circle class="grid-head" cx="{cx:.4f}" cy="{cy:.4f}" r="{bubble}"/>')
        annotations.append(text(cx, cy + 1.25, name, 3.5, extra='class="grid-name"'))
    if plan and not presentation and not top_projection and active_storey is not None:
        # Room separation lines, thin and solid, as Revit draws them in working plans; styled
        # on the line, so sheets without them stay as they were, byte for byte.
        for separator in project.get("room_separators", []):
            if separator["storey"] == active_storey["id"]:
                line = (tuple(separator["start"]), tuple(separator["end"]))
                line = clip_segment(*line, crop) if crop else line
                if line is None:
                    continue
                ends = [paper((*line[0], pos)), paper((*line[1], pos))]
                annotations.append(
                    f'<path class="room-separator" d="{path(ends)}" stroke="#4e676f" '
                    'stroke-width=".13" fill="none"/>'
                )
    if (
        plan
        and not top_projection
        and active_storey is not None
        and (not presentation or presentation.get("show_view_markers"))
    ):
        # Revit's section and elevation markers (tetragon.view_tools.view_markers), as working
        # plans draw them; a presentation plan only when it opts in. They stand in the margin
        # round the plan, its own annotations and dimension strings, 4 mm heads, section heads
        # 8 mm and elevation markers 20 mm clear of them, and widen none of its extents, so a
        # plan that fitted its paper still does.
        # Styled on each mark: plans without any stay as they were.
        from tetragon.view_tools import MARKER_MM, marker_box, marker_shapes, view_markers

        size = MARKER_MM * scale
        box = marker_box((bounds.XMin, bounds.YMin, bounds.XMax, bounds.YMax), drawing)
        if dimension_lines:
            # Outside the dimension strings, as Revit's drawings set them: the box grows past
            # each side's strings and their labels (3 mm), as far as the frame leaves room for
            # a marker and its name (9 heads' radii).
            (x0, y0), (x1, y1) = paper((box[0], box[3], pos)), paper((box[2], box[1], pos))
            ends = [p for line in dimension_lines for p in line]
            beyond = (
                x0 - min(p[0] for p in ends),
                y0 - min(p[1] for p in ends),
                max(p[0] for p in ends) - x1,
                max(p[1] for p in ends) - y1,
            )
            room = (x0 - 10, y0 - 10, width - 10 - x1, footer - y1)
            grow = [
                min(max(far + 3, 0), max(free - 9 * MARKER_MM, 0))
                for far, free in zip(beyond, room, strict=True)
            ]
            box = (
                box[0] - grow[0] * scale,
                box[1] - grow[3] * scale,
                box[2] + grow[2] * scale,
                box[3] + grow[1] * scale,
            )
        anchors = {"CENTER": "middle", "LEFT": "start", "RIGHT": "end"}
        for marker in view_markers(project, box, size, reach=5 * size, cut_mm=pos, plan=drawing):
            lines, fills = marker_shapes(marker, size)
            ink = []
            if marker["line"]:
                ends = path([paper((*p, pos)) for p in lines.pop(0)])
                ink.append(
                    f'<path class="section-line" d="{ends}" stroke="#24343b" stroke-width=".3" '
                    'stroke-dasharray="6 1.5 1.5 1.5" fill="none"/>'
                )
            circles = " ".join(path([paper((*p, pos)) for p in line], True) for line in lines)
            arrows = " ".join(path([paper((*p, pos)) for p in tri], True) for tri in fills)
            ink.append(
                f'<path class="marker-head" d="{circles}" stroke="#24343b" stroke-width=".25" '
                'fill="white"/>'
            )
            ink.append(f'<path class="marker-arrow" d="{arrows}" fill="#24343b"/>')
            x, y = paper((*marker["label_at"], pos))
            ink.append(
                text(
                    x,
                    y + 0.9,
                    marker["label"],
                    2.5,
                    anchors[marker["justify"]],
                    'class="marker-name"',
                )  # fmt: skip
            )
            views = html.escape(" ".join(marker["drawings"]))
            annotations.append(
                f'<g class="view-marker" data-kind="{marker["kind"]}" data-views="{views}">'
                + "".join(ink)
                + "</g>"
            )
    if not axon and not top_projection:
        # Revit's callouts of this view: each one's region, a rounded rectangle, and its head,
        # a bubble with its number (its sheet number, or its place among them) off the
        # region's top right corner on a leader, its name beside it.
        from tetragon.view_tools import crop_axes

        callouts = [d for d in project.get("drawings", []) if d.get("callout_of") == drawing["id"]]
        for number, view in enumerate(callouts, 1):
            low_a, low_b, high_a, high_b = view["crop_region_mm"]
            a, b = crop_axes(drawing)
            corners = []
            for u, v in ((low_a, low_b), (high_a, high_b)):
                point = [0.0, 0.0, 0.0]
                point[3 - a - b], point[a], point[b] = pos, u, v
                corners.append(paper(point))
            x0, x1 = sorted(c[0] for c in corners)
            y0, y1 = sorted(c[1] for c in corners)
            head = (x1 + 5, y0 - 5)
            label = view.get("sheet_number") or str(number)  # text() escapes it
            annotations.append(
                f'<g class="callout" data-views="{html.escape(view["id"])}">'
                f'<rect class="callout-region" x="{x0:.3f}" y="{y0:.3f}" width="{x1 - x0:.3f}" '
                f'height="{y1 - y0:.3f}" rx="1.5" fill="none" stroke="#24343b" '
                'stroke-width=".35"/>'
                f'<path class="callout-leader" d="M{x1:.3f},{y0:.3f} L{head[0] - 2.83:.3f},'
                f'{head[1] + 2.83:.3f}" stroke="#24343b" stroke-width=".25" fill="none"/>'
                f'<circle class="callout-head" cx="{head[0]:.3f}" cy="{head[1]:.3f}" r="4" '
                'stroke="#24343b" stroke-width=".25" fill="white"/>'
                + text(head[0], head[1] + 0.9, label, 2.5, "middle", 'class="callout-number"')
                + text(
                    head[0] + 5.5,
                    head[1] + 0.9,
                    view["title"],
                    2.5,
                    "start",
                    'class="callout-name"',
                )
                + "</g>"
            )
    if plan and not presentation:
        # Grid north where the site has a map origin; else a LOCAL Y orientation mark, not an
        # unverified true-north claim.
        from tetragon.sheet_annotations import grid_north_mark

        north = grid_north_mark(project.get("site"), width)
        if north:
            annotations.append(north)
        else:
            annotations.append(
                f'<path d="M{width - 27},38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"/>'
            )
            annotations.append(text(width - 27, 42, "local Y", 2.4))
    if drawing.get("source_overlay"):
        from tetragon.source_overlays import svg_image

        opacity = drawing["source_overlay"]["model_opacity"]
        parts = [
            svg_image(drawing, project, paper),
            f'<g opacity="{opacity}">' + "".join(parts) + "</g>",
        ]
        # Door swings and generated tags are part of the provisional trace, too.
        annotations = [f'<g opacity="{opacity}">' + "".join(annotations) + "</g>"]
    if drawing.get("show_balcony_dimensions"):
        from tetragon.balcony_documentation import dimension_annotations

        generated = []
        for id in selected:
            if specs[id]["kind"] == "balcony":
                generated.extend(
                    dimension_annotations(
                        specs[id],
                        levels[specs[id]["storey"]],
                        drawing,
                        len(selected) == 1,
                        # Keep paired balcony depth labels away from central
                        # stair projections. Isolated details retain their layout.
                        depth_side=(
                            "left"
                            if plan
                            and len(selected) > 1
                            and selected[id].Shape.BoundBox.Center.x < bounds.Center.x
                            else "right"
                        ),
                    )
                )
        annotations.extend(
            render_annotations(generated, paper, text, dimension, path, width, height)
        )
    gaps = None
    if drawing["kind"] == "elevation":

        def gaps(annotation, points):
            # A party line stops at the facing windows and doors of its own facade and of any
            # part standing in front of it (a stair tower), as if they hid it; openings in a
            # facade further back only overlap it on paper.
            if annotation["space"] != "model":
                return [points]
            at = annotation["points"][0][depth]
            return outside_boxes(
                points,
                [
                    box
                    for (lo, hi), box, facing in openings
                    if facing and (hi >= at - 300 if sign > 0 else lo <= at + 300)
                ],
            )

    annotations.extend(
        render_annotations(
            drawing.get("annotations", []), paper, text, dimension, path, width, height, gaps
        )
    )
    # Revision clouds over the rest, each tagged with its revision's number.
    from tetragon.revisions import cloud_svg, current, on_sheet, schedule_svg

    numbers = {r["id"]: r["number"] for r in project.get("revisions", [])}
    annotations.extend(
        cloud_svg(a, [paper(p) for p in a["points"]], numbers.get(a["revision_id"], "?"))
        for a in drawing.get("annotations", [])
        if a["kind"] == "revision_cloud"
    )
    revisions = on_sheet(project, drawing=drawing)
    if ca_labels:
        place_balcony_labels()
    if ca_columns:
        place_balcony_columns()
    # Filled and masking regions lie over the model, under everything else annotated (after
    # the balcony labels, which are placed by their index in this list).
    regions = render_regions(drawing.get("annotations", []), paper, scale)
    annotations[:0] = regions
    # Revit's Area Plan: the level's areas in the view's scheme, their boundaries over the
    # regions and a tag in each, under the rest annotated (tetragon.areas).
    from tetragon.areas import area_plan, plan_svg

    areas_shown = area_plan(project, drawing)
    if areas_shown is not None:
        if crop:
            areas_shown = dict(
                areas_shown,
                boundaries=crop_lines([[*ring, ring[0]] for ring in areas_shown["boundaries"]]),
                tags=[t for t in areas_shown["tags"] if in_crop(t["point"])],
            )
        annotations.insert(
            len(regions),
            plan_svg(
                areas_shown,
                lambda x, y: paper((x, y, pos)),
                (gl + gw / 2, gt + gh / 2),
                closed=not crop,
            ),
        )
    # Where the view lies on the paper (paper(p)), which tetragon.dxf reads to write it at
    # full size.
    view_frame = f'data-view-frame="{left:.6f} {top:.6f} {scale:g} {xmin:.6f} {ymin:.6f}"'
    if presentation:
        from tetragon.presentation import presentation_frame

        return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}" {view_frame}>
<title>{html.escape(project["name"])} — {html.escape(drawing["title"])}</title>
<defs><linearGradient id="glass-tone" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e8eeeb"/><stop offset=".6" stop-color="{presentation["glass_color"]}"/><stop offset="1" stop-color="#a8b8b3"/></linearGradient></defs>
<style>text{{font-family:sans-serif;fill:#252b26}}.dimension{{stroke:#74796e;stroke-width:.16;fill:none}}.door-swing{{stroke:#343c33;stroke-width:.25;fill:none}}.stair-below{{stroke:#343c33;stroke-width:.18;fill:none}}.stair-above{{stroke:#343c33;stroke-width:.13;stroke-dasharray:1.2 .8;fill:none}}.stair-break{{stroke:#343c33;stroke-width:.25;fill:none}}.stair-walk{{stroke:#343c33;stroke-width:.18;fill:none}}.level{{stroke:#8f999e;stroke-width:.13;stroke-dasharray:3 2;fill:none}}.grid{{stroke:#343c33;stroke-width:.18;stroke-dasharray:8 1.5 1.5 1.5;fill:none}}.grid-head{{stroke:#343c33;stroke-width:.25;fill:white}}</style>
<rect width="{width}" height="{height}" fill="white"/>
{"".join(parts)}{"".join(annotations)}
{presentation_frame(drawing, project, width, height, text)}
</svg>'''
    # Fit a conventional 1/2/5 scale bar inside the title block at every scale.
    maximum = 90 * scale
    power = 10 ** math.floor(math.log10(maximum))
    bar_mm = max(value * power for value in (1, 2, 5) if value * power <= maximum)
    bar = bar_mm / scale
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}" {view_frame}>
<title>{html.escape(project["name"])} — {html.escape(drawing["title"])}</title>
<defs><pattern id="masonry" width="2" height="2" patternUnits="userSpaceOnUse"><rect width="2" height="2" fill="#e6e8e8"/><path d="M0 2L2 0" stroke="#acb3b5" stroke-width=".13"/></pattern></defs>
<style>text{{font-family:sans-serif;fill:#23333b}}.dimension{{stroke:#718086;stroke-width:.15;fill:none}}.door-swing{{stroke:#4e676f;stroke-width:.18;fill:none}}.stair-below{{stroke:#4e676f;stroke-width:.15;fill:none}}.stair-above{{stroke:#4e676f;stroke-width:.11;stroke-dasharray:1.2 .8;fill:none}}.stair-break{{stroke:#4e676f;stroke-width:.2;fill:none}}.stair-walk{{stroke:#4e676f;stroke-width:.15;fill:none}}.level{{stroke:#8f999e;stroke-width:.13;stroke-dasharray:3 2;fill:none}}.grid{{stroke:#343c33;stroke-width:.18;stroke-dasharray:8 1.5 1.5 1.5;fill:none}}.grid-head{{stroke:#343c33;stroke-width:.25;fill:white}}</style>
<rect width="{width}" height="{height}" fill="white"/><rect x="10" y="10" width="{width - 20}" height="{height - 20}" fill="none" stroke="#24343b" stroke-width=".25"/>
{"".join(parts)}{"".join(annotations)}
<path d="M10 {footer}H{width - 10} M{width - 125} {footer}V{height - 10}" stroke="#24343b" stroke-width=".25"/>
{text(16, footer + 8, project["name"], 4, "start")}{text(16, footer + 16, drawing["title"], 3.5, "start")}
{text(16, footer + 23, f"{'CEILING PLAN' if ceiling_plan else drawing['kind'].upper()} · {axis.upper()} = {pos:g} mm · model rev. {project['revision']} · {drawing.get('issue_date', '')} · {drawing.get('drawn_by', '')}", 2.5, "start")}
{text(16, footer + 29, drawing.get("status", "Source-guided study") + (" · BK* = unverified sill above finished floor" if drawing.get("show_sill_heights") else " · dimensions in mm"), 2.5, "start")}
{schedule_svg(revisions, width - 10, footer)}
{text(width - 118, footer + 8, drawing.get("sheet_number") or "TETRAGON", 4, "start")}{text(width - 118, footer + 15, f"{drawing['paper']} · 1:{scale} · {current(revisions, drawing.get('revision_label', ''))}", 3, "start")}
<path d="M{width - 118} {footer + 22}h{bar}" stroke="#24343b" stroke-width=".6"/>
{text(width - 118, footer + 28, "0", 2.5, "start")}{text(width - 118 + bar, footer + 28, f"{bar_mm / 1000:g} m", 2.5)}
</svg>'''
