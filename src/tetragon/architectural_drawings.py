"""Model-derived drawing annotation in paper millimetres, with exact geometric scale."""

import html
import math
import re

from tetragon.live import opening_marks
from tetragon.sheet_annotations import (
    earth_band,
    grain,
    hatch_lines,
    hatch_segments,
    level_head_svg,
    outside_boxes,
    render_annotations,
    render_legends,
    render_regions,
    runs_along,
    stipple,
)
from tetragon.wall_arcs import host_for

# The fixtures a plan's cut cuts, as Revit cuts Casework; it draws the others (Plumbing
# Fixtures, a hob) whole, seen from above, as Revit draws those categories.
CUT_FIXTURES = {"counter", "tall_unit", "sink"}


# Plans' and sections' wall cuts fuse their walls within this tolerance (fuse_for_cut).
FUSE_FUZZY_MM = 0.01


def fuse_for_cut(solids, normal, pos):
    """The solids as one shape whose cut at `pos` along `normal` still holds each of theirs.

    Fuzzy by FUSE_FUZZY_MM: walls that meet end to end leave corners microns apart (a mitre's
    rounding), and OCC's exact fuse then drops whole walls from the cut. The fuzzy one fails in its
    own ways where a roof caps the walls: it comes out invalid, or, where it leaves an edge about as
    short as the tolerance, empty and still "valid". So no fuse is taken on trust: the first that
    keeps every wall's cut is drawn, or else each cut on its own."""
    import Part

    from tetragon.geometry2d import inside

    if len(solids) == 1:
        return solids[0]

    def rings(shape):
        across = [i for i, n in enumerate(normal) if not n]
        for wire in shape.slice(normal, pos):
            if wire.isClosed():
                points = wire.discretize(Deflection=0.5)[:-1]
                yield [tuple(p[i] for i in across) for p in points]

    def covers(cut, point):
        return sum(inside(point, ring) for ring in cut) % 2  # even-odd: an outline and its holes

    # A point in each piece of each wall's own cut.
    pieces = []
    for solid in solids:
        cut = list(rings(solid))
        for ring in cut:
            ys = [y for _, y in ring]
            y = (min(ys) + max(ys)) / 2
            span = _span(ring, y, sum(x for x, _ in ring) / len(ring))
            if span and covers(cut, point := ((span[0] + span[1]) / 2, y)):
                pieces.append(point)
    total = sum(s.Volume for s in solids)
    for tolerance in (FUSE_FUZZY_MM, None):
        rest = solids[1:]
        joined = solids[0].fuse(rest, tolerance) if tolerance else solids[0].fuse(rest)
        if joined.isValid() and joined.Volume <= total + 1:
            # removeSplitter can spoil a good fuse too: the shape it leaves is the one checked.
            joined = joined.removeSplitter()
            cut = list(rings(joined))
            if all(covers(cut, point) for point in pieces):
                return joined
    return Part.makeCompound(solids)


def section_material(kind, material):
    """How a section hatches an element's cut: "timber" (a stair, a roof's timber, wood),
    "concrete" (floor slabs, concrete) or "masonry" (walls, and what else is cut solid)."""
    material = (material or "").lower()
    if any(m in material for m in ("timber", "wood", "træ")) or kind in ("stair", "roof"):
        return "concrete" if any(m in material for m in ("concrete", "beton")) else "timber"
    if kind == "slab" or any(m in material for m in ("concrete", "beton")):
        return "concrete"
    return "masonry"


def label_width(text, size):
    """Width in paper mm of a room name with its white backing (the sales views' estimate)."""
    return len(text) * size * 0.65 + 1.2


def roof_pitch_boxes(arrows):
    """Place horizontal pitch labels close to their own arrows, in paper mm."""
    from tetragon.label_collisions import overlap

    boxes = []
    shafts = [[a, b] for a, b, _ in arrows]
    for (x, y), (u, v), value in arrows:
        length = math.hypot(u - x, v - y)
        dx, dy = (u - x) / length, (v - y) / length
        w, h = label_width(value, 2.2) / 2, 1.65
        # Project the half extents onto the normal so even a vertical shaft clears the text.
        offset = abs(dy) * w + abs(dx) * h + 0.6
        # Only shafts within reach of the two label rows can obscure the pitch.
        nearby = [line for line in shafts if abs(line[0][0] - x) + abs(line[0][1] - y) < 60]
        choices = []
        for along in (0, -3, 3, -5, 5):
            for side in (offset, -offset):
                cx = (x + u) / 2 + dx * along + dy * side
                cy = (y + v) / 2 + dy * along - dx * side
                box = (cx - w, cy - h, cx + w, cy + h)
                quad = [(cx - w, cy - h), (cx + w, cy - h), (cx + w, cy + h), (cx - w, cy + h)]
                clashes = sum(overlap(quad, other) > -0.35 for other in nearby)
                clashes += sum(
                    not (
                        r + 0.4 < box[0]
                        or left > box[2] + 0.4
                        or b + 0.4 < box[1]
                        or t > box[3] + 0.4
                    )
                    for left, t, r, b in boxes
                )
                choices.append((clashes, box))
            if min(choices)[0] == 0:
                break
        boxes.append(min(choices, key=lambda pair: pair[0])[1])
    return boxes


def approximate_mm(mm):
    """The value a Ca. dimension prints: from a metre up the nearest 100 mm, halves up (client request:
    balcony sizes read in whole hundreds); a detail under a metre, e.g. a 160 mm deck, the nearest 10."""
    step = 100 if mm >= 950 else 10
    # Tiny epsilon prevents trig-rotated half-step values like 3949.9999999999995 dropping to 3900.
    return int(math.floor(mm / step + 0.5 + 1e-9) * step)


def depth_label_on_walls(dims, centre, walls, scale, size=2.5):
    """How much of a balcony's plan depth label (its "beside" depth dimension in `dims`, the
    balcony's plan centre `centre`) would stand on `walls` (wall specs, as their footprints):
    the share, 0 to 1, of a grid of points over the label, read across its line, outward of
    the balcony, past the line's offset, as render_annotations places it
    (dimension_label_beside)."""
    on, count = 0, 0
    for dim in dims:
        if not dim["id"].endswith("_depth"):
            continue
        (ax, ay, *_), (bx, by, *_) = dim["points"]
        length = math.hypot(bx - ax, by - ay)
        if length <= 0:
            continue
        ux, uy = (bx - ax) / length, (by - ay) / length
        nx, ny = -uy, ux
        mx, my = (ax + bx) / 2, (ay + by) / 2
        if nx * (mx - centre[0]) + ny * (my - centre[1]) < 0:
            nx, ny = -nx, -ny
        half = label_width(f"Ca. {approximate_mm(length)}", size) / 2
        reach = (abs(dim["offset_mm"][1]) + half + 1) * scale
        cx, cy = mx + nx * reach, my + ny * reach
        samples = [
            (cx + nx * a / 10 * half * scale + ux * b / 2 * 0.6 * size * scale,
             cy + ny * a / 10 * half * scale + uy * b / 2 * 0.6 * size * scale)
            for a in range(-10, 11) for b in range(-2, 3)
        ]  # fmt: skip
        for px, py in samples:
            count += 1
            for wall in walls:
                (sx, sy), (ex, ey) = wall["start"], wall["end"]
                run = math.hypot(ex - sx, ey - sy)
                if run <= 0:
                    continue
                wx, wy = (ex - sx) / run, (ey - sy) / run
                along = (px - sx) * wx + (py - sy) * wy
                across = -(px - sx) * wy + (py - sy) * wx
                if 0 <= along <= run and abs(across) <= wall["thickness_mm"] / 2:
                    on += 1
                    break
    return on / count if count else 0.0


# How far a short chain segment's value is raised out of the chain's row: a label's height and a
# little air, so a raised value clears the row's.
CHAIN_ROW_MM = 3.0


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


def fit_room_sublabel(polygon, text, size, centre, fallback_y=None, margin=0.4, smallest=1.0):
    """Shrink a secondary room-tag line (number, area or ceiling height) at `centre` so its
    text and white backing stay inside `polygon`'s horizontal span, never spilling over
    partition walls."""
    cx, cy = centre
    spans = [_span(polygon, h, cx) for h in (cy - size, cy - size / 2, cy + 0.4)]
    spans = [s for s in spans if s is not None]
    if not spans and fallback_y is not None:
        span = _span(polygon, fallback_y, cx)
        if span is not None:
            spans = [span]
    if not spans:
        return size
    lo, hi = max(s[0] for s in spans), min(s[1] for s in spans)
    if hi <= lo:
        return smallest
    available = 2 * min(cx - lo, hi - cx) if lo < cx < hi else hi - lo
    if available >= label_width(text, size) + 2 * margin:
        return size
    raw = (available - 2 * margin - 1.2) / (len(text) * 0.65)
    return max(smallest, min(size, math.floor(raw * 100) / 100))


def ceiling_grid_lines(lo, hi, step=600):
    """Symmetric ceiling-tile grid positions strictly inside (`lo`, `hi`) at spacing `step`,
    centred on `(lo + hi) / 2`. Chooses either a line or a tile centre on the midpoint so
    opposite wall margins are equal and at least `step / 2` wide (no sliver strips)."""
    span = hi - lo
    if span <= step + 1e-6:
        return []
    mid = (lo + hi) / 2
    half = span / 2
    eps = 1e-6
    best = (-1.0, [])
    for offset in (0.0, step / 2):
        max_k = math.floor((half - eps - offset) / step)
        if max_k < 0:
            continue
        margin = half - (offset + max_k * step)
        if margin > best[0] + 1e-9:
            if offset == 0.0:
                lines = [mid + k * step for k in range(-max_k, max_k + 1)]
            else:
                lines = [mid + (k + 0.5) * step for k in range(-max_k - 1, max_k + 1)]
            best = (margin, lines)
    return best[1]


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
            if balcony.get("outline"):  # along its wall edges on the line y = 0
                from tetragon.render_mesh import wall_runs

                rear = [x for run in wall_runs(balcony) for edge in run for x, y in edge
                        if abs(y) < 1e-6]  # fmt: skip
                lo, hi = (
                    max(min(rear, default=0), min(a[0], b[0])),
                    min(max(rear, default=0), max(a[0], b[0])),
                )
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
    markup = re.sub(r'<path class="(material-hatch|wall-layer-hatch)"[^>]*/>', "", markup)
    if markup.startswith('<g class="projection" '):
        return markup.replace(
            '<g class="projection" ',
            f'<g class="projection" stroke-dasharray="{1.5 * scale:g} {scale:g}" ',
        )
    markup = re.sub(r' fill-opacity="[^"]*"', "", markup)
    markup = re.sub(r' fill="(?!none")[^"]*"', ' fill="none"', markup)
    markup = re.sub(
        r'<path class="(cut|cut-outline|wall-layer|surface[^"]*|window[^"]*)" ',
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

    from tetragon.dimension_refs import resolve_drawing
    from tetragon.drawings import solid_parts

    drawing = resolve_drawing(drawing, project)  # associative dimensions follow the model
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
    if plan and active_storey and not top_projection and not ceiling_plan:
        # Revit's View Range: what of the levels below rises over the View Depth plane, and
        # an Underlay level drawn halftone (tetragon.models.Drawing).
        depth = drawing.get("view_depth_mm")
        floor_z = active_storey["elevation_mm"]
        underlay = drawing.get("underlay")
        below = {s["id"] for s in project["storeys"] if s["elevation_mm"] < floor_z}
        styles = dict(styles)
        for id, obj in objects.items():
            if id in selected or specs[id]["storey"] not in below:
                continue
            if underlay and specs[id]["storey"] == underlay:
                selected[id] = obj
                styles.setdefault(id, "halftone")
            elif depth is not None and obj.Shape.BoundBox.ZMax > floor_z + depth + 1:
                selected[id] = obj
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
        if axon:  # from the front right, or turned round with direction -1
            x, y = sign * p[0], sign * p[1]
            return (x + y) / math.sqrt(2), (x - y - 2 * p[2]) / math.sqrt(6)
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
    lowest = min(project["storeys"], key=lambda s: s["elevation_mm"], default=None)
    ground_plan = (
        plan and active_storey is not None and lowest is not None
        and active_storey["id"] == lowest["id"]
    )  # fmt: skip
    landscaped = (site_plan or ground_plan) and not ceiling_plan and not roof_plan
    geometry_limits = (
        min(p[0] for p in corners),
        max(p[0] for p in corners),
        min(p[1] for p in corners),
        max(p[1] for p in corners),
    )
    if landscaped:
        # The site's planting is in the view's frame, as annotations are, but the building's
        # overall dimensions stay the building's (geometry_limits, above).
        for tree in project.get("trees", []):
            (x, y), r = tree["position"], tree["crown_radius_mm"]
            corners += [project_point((x + dx, y + dy, 0)) for dx in (-r, r) for dy in (-r, r)]
        corners += [project_point((x, y, 0)) for planting in project.get("plantings", [])
                    for x, y in planting["points"]]  # fmt: skip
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

    def visible_lines(shapes, hidden_by=(), widths=None):
        """{key: projection markup} of each oriented shape's visible lines, all of `shapes`
        and `hidden_by` hiding one another in one pass; `widths` {key: pen, paper mm}, else
        0.13."""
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
                    f'stroke-linejoin="miter" '
                    f'stroke-width="{(widths or {}).get(key, 0.13) * scale:g}" '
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
            for x in ceiling_grid_lines(min(xs), max(xs), 600):
                segments += clip_segment(rings, (x, min(ys) - 1), (x, max(ys) + 1))
            for y in ceiling_grid_lines(min(ys), max(ys), 600):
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

    def section_ground(cuts):
        """A section's ground: a band of earth 1 m deep below grade (the foot of the exterior
        walls of the storeys at and above ±0), across the drawing and 3 m on past it, less what the cut takes under
        grade (a basement), its 0.7 line drawn up to the building's cut faces, so the
        building and a cut garden wall stand on it. A detail of some elements with no such wall
        (a balcony on its facade) has no known ground, so it shows none."""
        standing = {s["id"] for s in project["storeys"] if s["elevation_mm"] >= 0}
        feet = [o.Shape.BoundBox.ZMin for id, o in selected.items()
                if specs[id]["kind"] == "wall" and specs[id].get("role") != "interior"
                and specs[id].get("storey") in standing]  # fmt: skip
        if not feet and drawing.get("element_ids"):
            return []
        grade_z = min(feet or [bounds.ZMin])
        grade = paper((0, 0, grade_z))[1] if axis != "z" else None
        if grade is None:
            return []
        x0 = max(15, left + (geometry_limits[0] - xmin) / scale - 3000 / scale)
        x1 = min(width - 15, left + (geometry_limits[1] - xmin) / scale + 3000 / scale)
        spans = [
            (min(p[0] for p in poly), max(p[0] for p in poly), max(p[1] for p in poly))
            for _, polygons in cuts
            for poly in polygons
        ]
        # Where the cut stands on the ground the ground line stops; where it goes under it
        # (a basement, a floor slab sunk in it) the earth leaves room for it.
        runs = runs_along([s for s in spans if s[2] >= grade - 0.05])
        sunk = runs_along([s for s in spans if s[2] > grade + 0.3])
        # Clear of the title block's rule, at whatever scale.
        room = (height - 24 if presentation else footer) - 2 - grade
        rings = earth_band((x0, x1), grade, max(1, min(1000 / scale, room)), sunk)
        hatch = " ".join(path(s) for s in hatch_lines(rings, 1.2, (1, 1)))
        out = [
            f'<path class="earth" d="{" ".join(path(r, True) for r in rings)}" fill="#ffffff" '
            'fill-rule="evenodd" stroke="none"/>',
            f'<path class="earth-hatch" d="{hatch}" fill="none" stroke="#9aa0a2" '
            'stroke-width=".09"/>',
        ]
        ground, at = [], x0
        for a, b, _ in runs:
            if a > at:
                ground.append(path([(at, grade), (a, grade)]))
            at = max(at, b)
        if at < x1:
            ground.append(path([(at, grade), (x1, grade)]))
        # Drawn over the cut, after it: kept here and appended by cut_outline's caller.
        ground_line.append(
            f'<path class="ground-line" d="{" ".join(ground)}" stroke="#000" '
            'stroke-width=".7" stroke-linecap="butt" fill="none"/>'
        )
        return out

    ground_line = []

    def cut_outline(cuts):
        """The outer outline of a section's material cuts, 0.45, drawn once round walls,
        floors, roof and stairs that meet: their own outlines, between materials, stay thin."""
        faces = []
        for shape, _ in cuts:
            for wire in shape.slice(normal, pos) if cut_by_plane(shape) else ():
                if wire.isClosed():
                    try:
                        faces.append(Part.Face(wire))
                    except Exception:
                        pass
        lines = []
        try:
            union = faces[0].fuse(faces[1:]).removeSplitter() if len(faces) > 1 else faces[0]
            edges = union.Edges
        except Exception:  # an awkward union: each cut's own outline
            edges = [e for f in faces for e in f.Edges]
        for edge in edges:
            points = [paper((p.x, p.y, p.z)) for p in edge.discretize(Deflection=0.5)]
            if len(points) > 1:
                lines.append(path(points))
        out = []
        if lines:
            out.append(
                f'<path class="cut-outline" d="{" ".join(lines)}" fill="none" stroke="#202b30" '
                'stroke-width=".45" stroke-linejoin="round"/>'
            )
        return out + ground_line

    parts = []
    if landscaped:
        # The site's trees, hedges and lawns (tetragon.landscape), first: under the building.
        from tetragon.landscape import landscape_svg

        shown = {**project, "trees": [t for t in project.get("trees", [])
                                      if in_crop((*t["position"], pos))]}  # fmt: skip
        markup = landscape_svg(shown, lambda p: paper((p[0], p[1], pos)), scale)
        # Revit's site plan draws its toposurfaces' contours, under the planting.
        from tetragon.topography import contours_svg

        contour_lines = contours_svg(project, lambda p: paper((p[0], p[1], pos)))
        if contour_lines:
            parts.append(contour_lines)
        if markup:
            parts.append(markup)
    nothing_cut = False
    if drawing["kind"] == "elevation" or top_projection or axon:
        if presentation:
            from tetragon.presentation import coloured_faces

            storey_levels = {s["id"]: s["elevation_mm"] for s in project.get("storeys", [])}
            standing = selected
            if styles:
                # Painted in one depth order, existing faces halftone in it; demolished
                # elements over it.
                groups = phase_groups(selected, styles)
                standing = {**groups["halftone"], **groups["by_category"]}
                if standing:
                    parts.append(
                        coloured_faces(
                            standing,
                            specs,
                            drawing,
                            paper,
                            path,
                            styles=styles,
                            levels=storey_levels,
                        )
                    )
                if groups["demolished"]:
                    shapes = [o.Shape for o in groups["demolished"].values()]
                    parts += phase_wrap({"demolished": demolished_lines(shapes)}, scale)
            else:
                parts.append(
                    coloured_faces(selected, specs, drawing, paper, path, levels=storey_levels)
                )
            if drawing["kind"] == "elevation" and presentation.get("profile_lines") and standing:
                # The building's outline and a ground line over the faces (tetragon.elevation_ink).
                from tetragon.elevation_ink import elevation_ink

                parts += elevation_ink(
                    standing, specs, project, oriented, projection_group, scale,
                    lambda p: (left + (p[0] - xmin) / scale, top + (-p[1] - ymin) / scale),
                    (15, width - 15), profile=(0.35, 0.5, "#202b30"),
                )  # fmt: skip
        elif styles:
            parts += phase_wrap(project_layers(shapes_of(phase_groups(selected, styles))), scale)
        elif drawing["kind"] == "elevation":
            # A technical elevation's line hierarchy, silhouette, ground line and coursing
            # (tetragon.elevation_ink).
            from tetragon.elevation_ink import elevation_ink

            parts += elevation_ink(
                selected, specs, project, oriented, projection_group, scale,
                lambda p: (left + (p[0] - xmin) / scale, top + (-p[1] - ymin) / scale),
                (15, width - 15),
            )  # fmt: skip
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
                or (
                    specs[id]["kind"] == "fixture"
                    and o.Shape.BoundBox.ZMin < pos
                    and (
                        o.Shape.BoundBox.ZMax < pos or specs[id]["fixture_type"] not in CUT_FIXTURES
                    )
                )
            }
            # Another level's elements, here by the plan's Underlay or View Depth (above).
            lower = {id for id in selected
                     if active_storey and specs[id]["storey"] != active_storey["id"]}  # fmt: skip
            below.update({id: selected[id] for id in lower})
            if ceiling_plan:  # it looks up: nothing under its cut shows
                below = {}
            background = [
                o.Shape for id, o in below.items() if id not in styles and id not in lower
            ]
            # Within the View Depth, what this level's floors cover is hidden, as in Revit; an
            # Underlay (halftone, in `styles`) draws whole, under everything.
            deep = [o.Shape for id, o in below.items() if id in lower and id not in styles]
            if deep:
                floors = [selected[id].Shape for id in selected if id not in lower
                          and specs[id]["kind"] == "slab"]  # fmt: skip
                if floors:
                    found = visible_lines({"deep": oriented(Part.makeCompound(deep))},
                                          [oriented(Part.makeCompound(floors))])  # fmt: skip
                    parts += [found["deep"]] if "deep" in found else []
                else:
                    parts.append(project_svg(Part.makeCompound(deep)))
            # Show the actual lower geometry visible through active-floor voids.
            # A shaft reveals only the clipped objects below it, not the whole lower floor.
            from tetragon.freecad_native import prism
            from tetragon.stair_details import stair_arrival, stairs_arriving

            # The stair climbing to this level is drawn by its symbol (its part above the
            # lower cut, DN): through the void it only hides what lies under it, so it is not
            # drawn a second time, as its real treads beside the symbol's.
            symbolised = {
                s["id"]
                for s in stairs_arriving(project, active_storey["id"])
                if stair_arrival(s, pos - levels[active_storey["id"]])["breaks"]
            }
            occluding = []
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
                            (occluding if lower_id in symbolised else background).append(clipped)
            if background and occluding:
                found = visible_lines(
                    {"background": oriented(Part.makeCompound(background))},
                    [oriented(Part.makeCompound(occluding))],
                )
                parts += [found["background"]] if "background" in found else []
            elif background:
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

                def clipped(group):
                    """The group within the clip box. Only what the cut plane crosses
                    goes through the boolean: an element wholly beyond it is kept whole,
                    one wholly in front of it is dropped (the box's other sides hold
                    the whole model)."""
                    whole, crossing = [], []
                    for shape in group:
                        bb = shape.BoundBox
                        low, high = (bb.XMin, bb.XMax) if index == 0 else (bb.YMin, bb.YMax)
                        if (high <= pos) if sign > 0 else (low >= pos):
                            whole.append(shape)
                        elif not ((low >= pos) if sign > 0 else (high <= pos)):
                            crossing.append(shape)
                    if crossing:
                        cut = Part.makeCompound(crossing).common(clip)
                        if not cut.isNull():
                            whole.append(cut)
                    return Part.makeCompound(whole) if whole else None

                if styles:
                    groups = {}
                    for style, group in shapes_of(phase_groups(selected, styles)).items():
                        shape = clipped(group) if group else None
                        groups[style] = [shape] if shape and not shape.isNull() else []
                    parts += phase_wrap(project_layers(groups), scale)
                elif drawing["kind"] == "section":
                    # What lies within 1.5 m beyond the cut draws 0.25, further back 0.13.
                    def reach(o):
                        bb = o.Shape.BoundBox
                        low, high = (bb.XMin, bb.XMax) if index == 0 else (bb.YMin, bb.YMax)
                        return pos - high if sign > 0 else low - pos

                    groups = {"near": [], "far": []}
                    for o in selected.values():
                        groups["near" if reach(o) <= 1500 else "far"].append(o.Shape)
                    shapes = {}
                    for key, group in groups.items():
                        shape = clipped(group)
                        if shape is not None and not shape.isNull() and shape.Edges:
                            shapes[key] = oriented(shape)
                    if shapes:
                        found = visible_lines(shapes, widths={"near": 0.25, "far": 0.13})
                        parts += [found[key] for key in ("far", "near") if key in found]
                else:
                    beyond = compound.common(clip)
                    if not beyond.isNull():
                        parts.append(project_svg(beyond))
        normal = vector({"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[axis])
        across = {"x": 0, "y": 1, "z": 2}[axis]

        def cut_by_plane(shape):
            """Whether the view's cut plane reaches the shape (its box along the view axis):
            a slice of one it misses is empty, so it isn't sliced."""
            bb = shape.BoundBox
            low = (bb.XMin, bb.YMin, bb.ZMin)[across]
            high = (bb.XMax, bb.YMax, bb.ZMax)[across]
            return low - 0.01 <= pos <= high + 0.01

        cut_count = 0
        # A section's material cuts, for its outer outline and the ground under them.
        section = drawing["kind"] == "section" and not styles
        sections_cut = []

        def fused(shapes):
            # Every solid fused, a layered wall's layers too, so the cut's outline is the
            # walls' outer one: layer boundaries are wall_layers' thin lines.
            return fuse_for_cut(
                [solid for shape in shapes for solid in (shape.Solids or [shape])], normal, pos
            )

        def cut_parts(selected):
            """The cut through `selected`: walls fused by role, every other element on its
            own (as one layer of phase_layers where a filter overrides elements)."""
            nonlocal cut_count
            parts = []
            envelope_outline = []  # this group's fused wall cut, drawn again over its layers
            # The envelope (exterior and unspecified walls) keeps the hatched cut. Partitions get
            # their own solid infill, cut back by the envelope so they butt against its inner
            # face, as the model's junction ownership does.
            # A curtain wall (tetragon.curtain) cuts as glazing, as a window does, not poché.
            solid_walls = {id for id in selected
                           if specs[id]["kind"] == "wall" and not specs[id].get("curtain")}  # fmt: skip
            walls = [
                obj.Shape
                for id, obj in selected.items()
                if id in solid_walls and specs[id].get("role") != "interior"
            ]
            partitions = [
                obj.Shape
                for id, obj in selected.items()
                if id in solid_walls and specs[id].get("role") == "interior"
            ]
            cuts = []
            for id, obj in selected.items():
                kind = specs[id]["kind"]
                # A plan draws a stair as Revit does (its symbol below), not as a cut through it.
                if id in solid_walls or (plan and kind == "stair"):
                    continue
                if plan and kind == "fixture" and specs[id]["fixture_type"] not in CUT_FIXTURES:
                    continue  # drawn whole from above, with what lies below the cut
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
                        kind in ("slab", "roof", "cornice", "column", "stair")
                        or (kind == "sweep" and "masonry" in specs[id].get("material", "").lower()),
                    )
                )
            walls = [s for s in walls if cut_by_plane(s)]
            partitions = [s for s in partitions if cut_by_plane(s)]
            joined_walls = fused(walls) if walls else None
            if partitions:
                inner = fused(partitions)
                if joined_walls is not None:
                    inner = inner.cut(joined_walls)
                cuts.insert(0, ("interior-walls", inner, "interior"))
            if joined_walls is not None:
                cuts.insert(0, ("joined-walls", joined_walls, True))
            for id, shape, material_cut in cuts:
                curtain = bool(specs.get(id, {}).get("curtain"))
                if plan and (specs.get(id, {}).get("kind") == "window" or curtain):
                    # A crisp plan window symbol: cut frame and glass hairline in the reveal,
                    # with wall-face sill and window-board lines across the opening.
                    from tetragon.render_mesh import material_role

                    spec = specs[id]
                    members, count = solid_parts(selected[id])
                    pieces = {"window-frame": [], "window-glass": []}
                    for index, solid in members:
                        glass = material_role(spec, index, count) == "glass"
                        for wire in solid.slice(normal, pos) if cut_by_plane(solid) else ():
                            pts = [paper((p.x, p.y, p.z)) for p in wire.discretize(Deflection=0.5)]
                            if len(pts) > 1:
                                role = "window-glass" if glass else "window-frame"
                                pieces[role].append(path(pts, wire.isClosed()))
                    frame_weight = ".13" if presentation else ".18"
                    for role, weight in (("window-frame", frame_weight), ("window-glass", ".09")):
                        if pieces[role]:
                            cut_count += 1
                            parts.append(
                                f'<path class="cut" data-element="{id}" data-role="{role}" d="{" ".join(pieces[role])}" fill="#ffffff" fill-rule="evenodd" stroke="#202b30" stroke-width="{weight}"/>'
                            )
                    if any(pieces.values()) and not curtain:  # a curtain wall has no sill
                        host = host_for(specs, spec)
                        run = math.dist(host["start"], host["end"])
                        ux, uy = ((host["end"][i] - host["start"][i]) / run for i in (0, 1))
                        sill_lines = []
                        for side in (-0.5, 0.5):
                            across = side * host["thickness_mm"]
                            sill_lines.append(
                                [
                                    (
                                        host["start"][0] + ux * along - uy * across,
                                        host["start"][1] + uy * along + ux * across,
                                    )
                                    for along in (
                                        spec["offset_mm"],
                                        spec["offset_mm"] + spec["width_mm"],
                                    )
                                ]
                            )
                        sill_lines = crop_lines(sill_lines)
                        if sill_lines:
                            faces = [path([paper((*p, pos)) for p in line]) for line in sill_lines]
                            parts.append(
                                f'<path class="window-sill" data-element="{id}" d="{" ".join(faces)}" fill="none" stroke="#202b30" stroke-width=".13"/>'
                            )
                    continue
                contours = []
                polygons = []
                for wire in shape.slice(normal, pos) if cut_by_plane(shape) else ():
                    pts = [paper((p.x, p.y, p.z)) for p in wire.discretize(Deflection=0.5)]
                    if len(pts) > 1:
                        contours.append(path(pts, wire.isClosed()))
                        if wire.isClosed():
                            polygons.append(pts)
                if contours:
                    cut_count += 1
                    if material_cut == "interior":
                        fill = "#a3a69e" if presentation else "#e2e5e5"
                    else:
                        fill = (
                            ("#45483f" if presentation else "#e6e8e8") if material_cut else "white"
                        )
                    role = ' data-wall-class="interior"' if material_cut == "interior" else ""
                    weight = (
                        0.35 if material_cut == "interior" else (0.45 if material_cut else 0.22)
                    )
                    material = None
                    if section and material_cut:
                        # Its own outline thin: the cut's outer outline is drawn once over all
                        # of them (cut_outline), the boundaries between materials narrow.
                        weight = 0.18
                        sections_cut.append((shape, polygons))
                        if material_cut is True:
                            spec = specs.get(id, {"kind": "wall"})
                            material = section_material(spec["kind"], spec.get("material", ""))
                            role += f' data-material="{material}"'
                            if spec["kind"] == "stair":
                                fill = "#c9cdcd"  # a stair's cut pochéd, apart from the floors
                    parts.append(
                        f'<path class="cut" data-element="{id}"{role} d="{" ".join(contours)}" fill="{fill}" fill-rule="evenodd" stroke="#202b30" stroke-width="{weight}"/>'
                    )
                    if material_cut is True:
                        stroke = "#777a70" if presentation else "#acb3b5"
                        if material == "concrete":
                            dots = "".join(f"M{x:.3f},{y:.3f}h.01" for x, y in stipple(polygons))
                            parts.append(
                                f'<path class="material-hatch" data-material="concrete" d="{dots}" fill="none" stroke="#8f969a" stroke-width=".22" stroke-linecap="round"/>'
                            )
                            continue
                        if material == "timber":
                            segments = grain(polygons)  # along its long sides
                        else:
                            segments = hatch_segments(polygons)
                        hatches = " ".join(path(segment) for segment in segments)
                        extra = f' data-material="{material}"' if material else ""
                        parts.append(
                            f'<path class="material-hatch"{extra} d="{hatches}" fill="none" stroke="{stroke}" stroke-width=".13"/>'
                        )
                if id == "joined-walls" and contours:
                    envelope_outline.append((" ".join(contours), weight))
            if plan and not presentation:
                parts += wall_layers(selected, envelope_outline)
            return parts

        def wall_layers(selected, envelope_outline):
            """Revit's and Vectorworks' Fine detail: each layer of a layered wall cut by the
            plan in its own material's pattern (sheet_annotations.layer_pattern), over the
            walls' poché, their outer outline drawn again over it. A solid's layer is the band
            across the wall its middle lies in."""
            from tetragon.sheet_annotations import layer_pattern, zigzag

            out = []
            for id, obj in selected.items():
                spec = specs[id]
                layers = spec.get("layers") or []
                if (spec["kind"] != "wall" or len(layers) < 2 or spec.get("curtain")
                        or spec.get("arc_mm") or id not in objects):  # fmt: skip
                    continue
                (ax, ay), (bx, by) = spec["start"][:2], spec["end"][:2]
                length = math.hypot(bx - ax, by - ay)
                ux, uy = (bx - ax) / length, (by - ay) / length
                bands, low = [], -spec["thickness_mm"] / 2
                for layer in layers:
                    bands.append((low, low + layer["thickness_mm"], layer))
                    low += layer["thickness_mm"]
                solids, _ = solid_parts(obj)
                for _, solid in solids:
                    centre = solid.CenterOfMass  # a closure's returns stretch its box
                    if not (solid.BoundBox.ZMin < pos < solid.BoundBox.ZMax):
                        continue
                    across = -(centre.x - ax) * uy + (centre.y - ay) * ux
                    band = next((b for b in bands if b[0] - 1 <= across <= b[1] + 1), None)
                    if band is None:
                        continue
                    pattern = layer_pattern(band[2].get("material", ""))
                    polygons = []
                    for wire in solid.slice(normal, pos):
                        if wire.isClosed():
                            polygons.append([paper((p.x, p.y, p.z))
                                             for p in wire.discretize(Deflection=0.5)])  # fmt: skip
                    if not polygons:
                        continue
                    d = " ".join(path(points, True) for points in polygons)
                    out.append(f'<path class="wall-layer" data-element="{id}" data-layer="{pattern}" '
                               f'd="{d}" fill="white" fill-rule="evenodd" stroke="#6f756c" '
                               'stroke-width=".1"/>')  # fmt: skip
                    if pattern == "brick":
                        lines = hatch_segments(polygons, spacing=0.8)
                    elif pattern == "block":
                        dots = "".join(f"M{x:.3f},{y:.3f}h.01" for x, y in stipple(polygons, 0.7))
                        out.append(f'<path class="wall-layer-hatch" data-layer="block" d="{dots}" '
                                   'fill="none" stroke="#8f969a" stroke-width=".2" '
                                   'stroke-linecap="round"/>')  # fmt: skip
                        continue
                    elif pattern == "insulation":
                        a, b = paper((ax, ay, pos)), paper((bx, by, pos))
                        span = math.dist(a, b) or 1.0
                        along = ((b[0] - a[0]) / span, (b[1] - a[1]) / span)
                        width = (band[1] - band[0]) / scale * 0.8
                        lines = [seg for polygon in polygons
                                 for seg in zigzag(polygon, along, (-along[1], along[0]), width)]  # fmt: skip
                    else:
                        lines = []
                    if lines:
                        d = " ".join(path(line) for line in lines)
                        out.append(f'<path class="wall-layer-hatch" data-layer="{pattern}" d="{d}" '
                                   'fill="none" stroke="#6f756c" stroke-width=".1"/>')  # fmt: skip
            if out:  # only where layers were drawn over the poché: its outline again
                for contours, weight in envelope_outline:
                    out.append(f'<path class="cut-outline" d="{contours}" fill="none" '
                               f'stroke="#202b30" stroke-width="{weight}"/>')  # fmt: skip
            return out

        if styles:
            parts += phase_layers(selected, styles, scale, lambda group: "".join(cut_parts(group)))
        elif section:
            cut = cut_parts(selected)
            parts += section_ground(sections_cut) + cut + cut_outline(sections_cut)
        else:
            parts += cut_parts(selected)
        if not cut_count:
            if drawing["kind"] != "plan":
                raise ValueError("Cut plane does not intersect model geometry")
            # A plan whose cut meets nothing, as an attic's whose walls end below it under a
            # low roof: drawn from above with nothing cut, as Revit draws it, and marked so
            # the build says so (its warnings).
            nothing_cut = True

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
            host = host_for(specs, spec)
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
    room_boxes = []  # (x0, y0, x1, y1) round each room tag's lines, paper mm
    tag_boxes = []  # (x0, y0, x1, y1) round each plan door and window mark, paper mm

    def text(x, y, value, size=2.5, anchor="middle", extra=""):
        return f'<text x="{x:.3f}" y="{y:.3f}" text-anchor="{anchor}" font-size="{size}" {extra}>{html.escape(str(value))}</text>'

    def dimension(a, b, offset, label=None, *, prefix="", position="auto", name=None, lift=0.0):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length < 3:
            return
        nx, ny = -dy / length, dx / length
        aa, bb = (a[0] + nx * offset, a[1] + ny * offset), (b[0] + nx * offset, b[1] + ny * offset)
        # Extension lines stand 1.5 mm off what they measure and run 2 mm past the line
        # (ISO 129-1); a line closer than that to it has none of the gap.
        side = 1 if offset >= 0 else -1
        gap = 1.5 * side if abs(offset) > 2.5 else 0
        annotations.append(
            f'<path class="dimension" d="M{a[0] + nx * gap},{a[1] + ny * gap} L{aa[0] + nx * 2 * side},{aa[1] + ny * 2 * side} M{b[0] + nx * gap},{b[1] + ny * gap} L{bb[0] + nx * 2 * side},{bb[1] + ny * 2 * side} M{aa[0]},{aa[1]} L{bb[0]},{bb[1]}"/>'
        )
        for p in (aa, bb):
            annotations.append(
                f'<path class="dimension" d="M{p[0] - 1},{p[1] + 1}l2,-2" style="stroke-width:.35"/>'
            )
        dimension_lines.append((aa, bb))
        x, y = (aa[0] + bb[0]) / 2, (aa[1] + bb[1]) / 2
        # Read from the bottom or the right of the sheet (ISO 129-1): a vertical line's label
        # turned -90°, whichever way the line runs.
        angle = math.degrees(math.atan2(dy, dx))
        while angle >= 90:
            angle -= 180
        while angle < -90:
            angle += 180
        mm = approximate_mm(length * scale) if prefix else length * scale
        value = prefix + (label if label is not None else f"{mm:.0f}")
        if name:  # Revit's labelled dimension: its parameter and its value
            value = f"{name} = {value}"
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
        if lift:
            # Centred on its line, `lift` mm further from it than the chain's other values, on
            # the side every value reads from (turned with the label, about the line's middle).
            annotations.append(label_text(x, y - 1 - lift, y, value, angle))
            return
        if position != "centre":
            x, y = dimension_label_point(aa, bb, value)
        annotations.append(label_text(x, y - 1, y, value, angle))

    def beyond_cut(id):
        """The extent of the part of an element a section shows, or None behind the viewer."""
        shape = selected[id].Shape
        box = shape.BoundBox
        low, high = (box.XMin, box.XMax) if axis == "x" else (box.YMin, box.YMax)
        if (high <= pos) if sign > 0 else (low >= pos):
            return box
        if (low >= pos) if sign > 0 else (high <= pos):
            return None
        near = [box.XMin - 1, box.YMin - 1, box.ZMin - 1]
        size = [box.XLength + 2, box.YLength + 2, box.ZLength + 2]
        index = "xy".index(axis)
        size[index] = pos - near[index] if sign > 0 else near[index] + size[index] - pos
        if sign < 0:
            near[index] = pos
        part = shape.common(Part.makeBox(*size, vector(near)))
        return None if part.isNull() or not part.Vertexes else part.BoundBox

    def building_limits():
        """The building's extent in the view (x0, x1, y0, y1, as geometry_limits): its
        exterior walls that join one another, the largest such group where a drawing holds
        several (a house, a shed, a garden wall), with the roofs and floors over it in a
        section or an elevation. A section's holds what it shows, not a wing behind the viewer.
        None without exterior walls."""
        walls = [(id, o.Shape.BoundBox) for id, o in selected.items()
                 if specs[id]["kind"] == "wall" and specs[id].get("role") == "exterior"]  # fmt: skip
        if not walls:
            return None
        groups = []
        for id, box in walls:
            touching = [g for g in groups if any(
                box.XMin <= b.XMax + 1 and b.XMin <= box.XMax + 1
                and box.YMin <= b.YMax + 1 and b.YMin <= box.YMax + 1 for _, b in g
            )]  # fmt: skip
            merged = [(id, box)] + [w for g in touching for w in g]
            groups = [g for g in groups if g not in touching] + [merged]

        def area(group):
            return (max(b.XMax for _, b in group) - min(b.XMin for _, b in group)) * (
                max(b.YMax for _, b in group) - min(b.YMin for _, b in group)
            )

        group = max(groups, key=area)
        boxes = dict(group)
        x0, x1 = min(b.XMin for _, b in group), max(b.XMax for _, b in group)
        y0, y1 = min(b.YMin for _, b in group), max(b.YMax for _, b in group)
        if not plan:
            for id, o in selected.items():
                b = o.Shape.BoundBox
                if (
                    specs[id]["kind"] in ("roof", "slab")
                    and x0 - 1 <= b.Center.x <= x1 + 1
                    and (y0 - 1 <= b.Center.y <= y1 + 1)
                ):
                    boxes[id] = b
        if drawing["kind"] == "section" and axis != "z":
            boxes = {id: box for id in boxes if (box := beyond_cut(id))} or boxes
        boxes = boxes.values()
        points = [project_point((x, y, z)) for b in boxes for x in (b.XMin, b.XMax)
                  for y in (b.YMin, b.YMax) for z in (b.ZMin, b.ZMax)]  # fmt: skip
        return (min(p[0] for p in points), max(p[0] for p in points),
                min(p[1] for p in points), max(p[1] for p in points))  # fmt: skip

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
        a label under each balcony stood on the window below it, "ligner et rod"); columns
        that overlap take further rows, 6 mm apart (the label above and the ticks below clear)."""
        # Columns that overlap on paper (a balcony standing in front of another) take the
        # next row down, as Revit stacks dimension strings, so their values don't print over
        # each other; each row holds its lines and its labels clear of one another.
        rows = []
        for x0, x1, value in sorted(set((round(a, 2), round(b, 2), v) for a, b, v in ca_columns)):
            half = len(value) * 2.3 * 0.65 / 2 + 0.5
            span = (min(x0, (x0 + x1) / 2 - half), max(x1, (x0 + x1) / 2 + half))
            row = next((i for i, taken in enumerate(rows)
                        if all(span[1] <= lo or hi <= span[0] for lo, hi in taken)), len(rows))  # fmt: skip
            if row == len(rows):
                rows.append([])
            rows[row].append(span)
            y = gt + gh + 6 + 6 * row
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
        # The overall dimensions measure the building, not all a drawing shows (a garden wall
        # or a shed beside it).
        bx0, bx1, by0, by1 = building_limits() or geometry_limits
        bl, bt = left + (bx0 - xmin) / scale, top + (by0 - ymin) / scale
        bw, bh = (bx1 - bx0) / scale, (by1 - by0) / scale
        dimension((bl, bt + bh), (bl + bw, bt + bh), 22 + (gt + gh - bt - bh),
                  f"{bx1 - bx0:.0f} overall")  # fmt: skip
        dimension((bl, bt), (bl, bt + bh), 22 + (bl - gl), f"{by1 - by0:.0f} overall")
    if plan and not top_projection:
        chains = []
        # A wall with an Entire Walls string of its own (placing.wall_dimension_string) is
        # dimensioned by it: no chain of the plan's beside it.
        strung = {a.get("element_id") for a in drawing.get("annotations", [])
                  if a.get("kind") == "dimension" and a.get("element_id")}  # fmt: skip
        for id in selected:
            spec = specs[id]
            if (
                show_dimensions
                and not ceiling_plan
                and id not in strung
                and spec["kind"] == "wall"
                and spec.get("role") == "exterior"
                and not spec.get("arc_mm")  # a curved wall's chord is no chain along it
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
                    if opening.get("host") != id:
                        continue
                    head = (
                        levels[spec["storey"]] + spec["base_mm"]
                        + opening.get("sill_mm", 0) + opening["height_mm"]
                    )  # fmt: skip
                    if head <= pos:
                        # Below the cut (a cellar window under the ground floor's), the plan
                        # shows wall there: dimensioned, its edges split the chain into
                        # segments too short for their values, which landed on their
                        # neighbours'.
                        continue
                    positions.extend(
                        [opening["offset_mm"], opening["offset_mm"] + opening["width_mm"]]
                    )
                start, end = paper((*spec["start"], pos)), paper((*spec["end"], pos))
                nx, ny = -(end[1] - start[1]) * scale / length, (end[0] - start[0]) * scale / length
                # From face to face: at an L corner the chain runs on to the corner wall's
                # outer face (or stops at its inner one, round a corner turning out), so the
                # chain adds up to the overall dimension measured over the faces.
                outward = (nx, -ny)  # the chain's side, in the model
                for index, (point, along) in enumerate(((spec["start"], -1), (spec["end"], 1))):
                    for other in specs.values():
                        if (
                            other is spec
                            or other["kind"] != "wall"
                            or other["storey"] != spec["storey"]
                        ):
                            continue
                        if other.get("role") == "interior":
                            continue
                        for near, far in (
                            (other["start"], other["end"]),
                            (other["end"], other["start"]),
                        ):
                            if (
                                math.dist(near, point)
                                > (other["thickness_mm"] + spec["thickness_mm"]) / 2
                            ):
                                continue
                            run = math.dist(near, far) or 1
                            d = ((far[0] - near[0]) / run, (far[1] - near[1]) / run)
                            if abs(d[0] * ux + d[1] * uy) > 0.3:
                                continue  # running on along this wall, not round a corner
                            turn = 1 if d[0] * outward[0] + d[1] * outward[1] < 0 else -1
                            positions[index] += along * turn * other["thickness_mm"] / 2
                            break
                        else:
                            continue
                        break
                positions = sorted(set(positions))
                # A chain sits outside its wall's own face and what stands against it within its
                # length: its openings, any balcony or stair part starting within 1 m of the face
                # (a balcony may stand off it), and stair parts and screens hanging off those,
                # up to 6 m out. A neighbouring wing's balcony further out does not count.
                # Measured to the plan's far edge instead, a court wall's or an oblique wall's
                # extension lines crossed the court or the sheet (e.g. an angled wing and neck).
                # A separate outer chain gives the overall dimensions. Only walls at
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
            # Measured on the wall's outer face, its extension lines starting off it.
            half = spec["thickness_mm"] / 2 / scale
            lifted = 0.0
            for a, b in zip(positions, positions[1:], strict=False):
                ends = [(spec["start"][0] + ux * t, spec["start"][1] + uy * t) for t in (a, b)]
                if not all(in_crop(end) for end in ends):
                    lifted = 0.0
                    continue  # a cropped plan dimensions what it shows
                pa, pb = (paper((*end, pos)) for end in ends)
                # A segment too short for its value (a pier between windows) has it raised a
                # row out from the chain, a second row where the one before was raised too, so
                # the values read staggered instead of one pushed onto its neighbour's.
                short = math.dist(pa, pb) < 0.75 * label_width(f"{(b - a):.0f}", 2.5)
                lifted = (
                    (CHAIN_ROW_MM if lifted != CHAIN_ROW_MM else 2 * CHAIN_ROW_MM) if short else 0.0
                )
                dimension(
                    (pa[0] + line[0] * half, pa[1] + line[1] * half),
                    (pb[0] + line[0] * half, pb[1] + line[1] * half),
                    10 + furthest[line] - half,
                    lift=lifted,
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
            paper_poly = [paper((*p, pos)) for p in poly]
            x, y = paper((*center, pos))
            # Narrow rooms (kitchens, baths) shrink or move the name so its backing stays
            # off the walls; an explicit label_position is kept.
            x, y, size = fit_room_label(
                paper_poly,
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
            cursor, last_size = y, size
            number = room.get("number")
            if number:
                num_y = cursor + min(2.2, size) + 0.8
                num_size = fit_room_sublabel(paper_poly, number, min(2.2, size), (x, num_y), y)
                annotations.append(
                    text(
                        x,
                        num_y,
                        number,
                        num_size,
                        extra=f'data-role="room-number" {label_style}',
                    )
                )
                cursor, last_size = num_y, num_size
            if drawing.get("show_room_areas", True):
                area_text = f"{area:.1f} m²"
                area_y = cursor + (min(2.5, size) + 0.8 if number else size + 1)
                area_size = fit_room_sublabel(paper_poly, area_text, min(2.5, size), (x, area_y), y)
                annotations.append(text(x, area_y, area_text, area_size, extra=label_style))
                cursor, last_size = area_y, area_size
            bottom = cursor + (last_size if cursor > y else 0)
            room_labels.append((x, y, size, bottom))
            lines = [(room["name"], size)]
            if drawing.get("show_room_areas", True):
                lines.append((area_text, area_size))
            reach = max(label_width(value, height) for value, height in lines) / 2
            room_boxes.append((x - reach, y - size, x + reach, max(bottom, y) + 0.5))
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

    def on_fixture(point, storey, margin):
        """Whether `point` (plan mm) lies on a fixture of `storey`, its turned footprint grown
        by `margin` all round."""
        for fixture in specs.values():
            if fixture["kind"] != "fixture" or fixture.get("storey") != storey:
                continue
            if not {"position", "width_mm", "depth_mm"} <= fixture.keys():
                continue
            turn = math.radians(fixture.get("rotation_deg", 0))
            dx, dy = point[0] - fixture["position"][0], point[1] - fixture["position"][1]
            u = dx * math.cos(turn) + dy * math.sin(turn)
            v = -dx * math.sin(turn) + dy * math.cos(turn)
            if (
                abs(u) <= fixture["width_mm"] / 2 + margin
                and abs(v) <= fixture["depth_mm"] / 2 + margin
            ):
                return True
        return False

    def sill_label(spec, host):
        """A window's sill height above its finished floor, "BK 900", starred unless the sill
        is documented or measured."""
        storey = next(s for s in project["storeys"] if s["id"] == spec["storey"])
        sill = host["base_mm"] + spec["sill_mm"] - storey.get("finished_floor_offset_mm", 0)
        proof = spec.get("parameter_evidence", {}).get("sill_mm", {})
        return f"BK {sill:.0f}{'' if proof.get('status') in ('documented', 'measured') else '*'}"

    def toward_viewer(p):
        """How far toward an elevation's viewer a model point lies."""
        return sign * p[0 if axis == "x" else 1]

    # What an elevation's tags keep clear of: the mouldings, gutters, railings, balconies and
    # eaves on the facade, its other openings and a wall standing before it, as paper boxes
    # with how far toward the viewer each comes. A building's other facades lie behind.
    tag_obstacles = []
    if drawing["kind"] == "elevation" and not axon:
        for oid, obj in selected.items():
            kind = specs[oid]["kind"]
            if kind not in ("sweep", "cornice", "gutter", "railing", "balcony", "roof",
                            "dormer", "window", "door", "wall"):  # fmt: skip
                continue
            bb = obj.Shape.BoundBox
            top_z = min(bb.ZMax, bb.ZMin + 400) if kind == "roof" else bb.ZMax  # its eave
            corners = [(cx, cy, cz) for cx in (bb.XMin, bb.XMax) for cy in (bb.YMin, bb.YMax)
                       for cz in (bb.ZMin, top_z)]  # fmt: skip
            points = [paper(c) for c in corners]
            box = (min(p[0] for p in points), min(p[1] for p in points),
                   max(p[0] for p in points), max(p[1] for p in points))  # fmt: skip
            tag_obstacles.append((box, max(toward_viewer(c) for c in corners), oid, kind))

    tag_requests = []  # an elevation's openings to tag, placed row by row after them all

    def elevation_tag(id, spec, host, middle, lines):
        """Queue an opening's tags on an elevation (`lines`: [(text, size)], its mark first),
        with its paper box and the obstacles that lie on or before its facade."""
        half_w, half_h = spec["width_mm"] / 2, spec["height_mm"] / 2
        length = math.dist(host["start"], host["end"])
        ux = (host["end"][0] - host["start"][0]) / length
        uy = (host["end"][1] - host["start"][1]) / length
        corners = [paper((middle[0] + ux * a, middle[1] + uy * a, middle[2] + b))
                   for a in (-half_w, half_w) for b in (-half_h, half_h)]  # fmt: skip
        box = (min(p[0] for p in corners), min(p[1] for p in corners),
               max(p[0] for p in corners), max(p[1] for p in corners))  # fmt: skip
        host_obj = selected.get(host["id"])
        if host_obj:
            hb = host_obj.Shape.BoundBox
            face = max(toward_viewer((x, y_, 0)) for x in (hb.XMin, hb.XMax)
                       for y_ in (hb.YMin, hb.YMax))  # fmt: skip
        else:
            face = toward_viewer(middle) + host["thickness_mm"] / 2
        obstacles = [
            o for o, near, oid, kind in tag_obstacles
            if oid != id and (near > face + 300 if kind == "wall" else near > face - 600)
        ]  # fmt: skip
        # An opening a third or more hidden by a wall standing before its facade (a garden
        # wall) is not tagged: its tags would stand on that wall.
        area = (box[2] - box[0]) * (box[3] - box[1])
        for o, near, _, kind in tag_obstacles:
            if kind == "wall" and near > face + 300 and area > 0:
                w = min(box[2], o[2]) - max(box[0], o[0])
                h = min(box[3], o[3]) - max(box[1], o[1])
                if w > 0 and h > 0 and w * h >= area / 3:
                    return
        if spec["kind"] == "door":
            # Its own frame: a tag on the leaf stays inside it, clear of the frame's lines.
            inset = 100 / scale
            obstacles += [
                (box[0], box[1], box[0] + inset, box[3]), (box[2] - inset, box[1], box[2], box[3]),
                (box[0], box[1], box[2], box[1] + inset), (box[0], box[3] - inset, box[2], box[3]),
            ]  # fmt: skip
        # The facade's own outline: a tag beside a window stays on the wall it is in.
        walls = [o for o, near, oid, kind in tag_obstacles
                 if kind == "wall" and abs(near - face) <= 300]  # fmt: skip
        if walls:
            x0, x1 = min(o[0] for o in walls), max(o[2] for o in walls)
            y0, y1 = min(o[1] for o in walls), max(o[3] for o in walls)
            obstacles += [(x0 - 50, y0, x0, y1), (x1, y0, x1 + 50, y1)]
        tag_requests.append(
            {"id": id, "door": spec["kind"] == "door", "box": box, "lines": lines,
             "obstacles": obstacles}
        )  # fmt: skip

    def tag_layout(request, layout, spot):
        """Where a queued tag stands in `layout` ("stacked", "inline" or "mark") at `spot`
        ("usual", "over", "right" or "left"): (box, [(x, y, text, size, anchor)]); None when
        that layout has nothing to show (a single line has no inline form)."""
        x0, head, x1, sill = request["box"]
        cx, cy = (x0 + x1) / 2, (head + sill) / 2
        lines, door, pad = request["lines"], request["door"], 0.4
        spacing = 3.2 if door else 2.8
        if layout == "inline" and len(lines) < 2:
            return None
        block = lines[:1] if layout == "mark" else lines
        if layout == "inline":
            (mark, size), rest = lines[0], [(t, 1.8) for t, _ in lines[1:]]
            left_w = len(mark) * size * 0.62
            right_w = sum(len(t) * 1.8 * 0.6 for t, _ in rest) + 1.2 * (len(rest) - 1)
            width = left_w + right_w + 1.2 + 2 * pad
            above, below = 0.75 * size + pad, 0.25 * size + pad
        else:
            width = max(len(t) * size * 0.62 for t, size in block) + 2 * pad
            above = 0.75 * block[0][1] + pad
            below = (len(block) - 1) * spacing + 0.25 * block[-1][1] + pad
        if spot == "usual":
            x, y = (cx, cy - 1.2) if door else (cx, sill + 3.2)
        elif spot == "over":
            x, y = cx, head - 1.0 - below
        elif spot == "right":
            x, y = x1 + 1.5 + width / 2, cy + (above - below) / 2
        else:
            x, y = x0 - 1.5 - width / 2, cy + (above - below) / 2
        box = (x - width / 2, y - above, x + width / 2, y + below)
        if layout == "inline":
            joint = box[0] + pad + left_w + 0.6
            items = [(joint - 0.6, y, mark, size, "end")]
            at = joint + 0.6
            for value, small in rest:
                items.append((at, y, value, small, "start"))
                at += len(value) * small * 0.6 + 1.2
            return box, items
        return box, [(x, y + n * spacing, t, size, "middle") for n, (t, size) in enumerate(block)]

    def tags_clear(box, obstacles):
        return not any(
            box[0] < o[2] and o[0] < box[2] and box[1] < o[3] and o[1] < box[3] for o in obstacles
        )

    def place_elevation_tags():
        """An elevation's tags, clear of the facade's mouldings, eaves, railings, other
        openings and each other, the same way along a row of openings: in a row (the same
        sill and head) the first of these clear for every opening is taken: the mark and size
        under a window's sill (on a door's leaf), over its head, then mark and size on one
        line there, then the mark alone. An opening no row form suits takes the first clear
        for it alone, beside it as well; else where it always stood. On a white ground that
        masks what runs under them."""
        rows = {}
        for request in tag_requests:
            x0, head, x1, sill = request["box"]
            rows.setdefault((request["door"], round(head, 1), round(sill, 1)), []).append(request)
        placed = []
        forms = [(layout, spot) for layout in ("stacked", "inline", "mark")
                 for spot in ("usual", "over")]  # fmt: skip
        alone = forms + [("mark", "right"), ("mark", "left")]
        chosen = {}
        for row in rows.values():
            for form in forms:
                found = [tag_layout(r, *form) for r in row]
                if any(f is None for f in found):
                    continue
                boxes = [f[0] for f in found]
                if all(tags_clear(b, r["obstacles"] + placed) for b, r in zip(boxes, row, strict=True)) and all(
                    tags_clear(b, boxes[:n]) for n, b in enumerate(boxes)
                ):  # fmt: skip
                    for r, f in zip(row, found, strict=True):
                        chosen[r["id"]] = f
                    placed += boxes
                    break
        for request in tag_requests:
            if request["id"] in chosen:
                continue
            found = None
            for form in alone:
                f = tag_layout(request, *form)
                if f and tags_clear(f[0], request["obstacles"] + placed):
                    found = f
                    break
            chosen[request["id"]] = found or tag_layout(request, "stacked", "usual")
            placed.append(chosen[request["id"]][0])
        for request in tag_requests:
            box, items = chosen[request["id"]]
            annotations.append(
                f'<rect class="text-background" data-element="{request["id"]}" '
                f'x="{box[0]:.3f}" y="{box[1]:.3f}" width="{box[2] - box[0]:.3f}" '
                f'height="{box[3] - box[1]:.3f}" fill="#ffffff"/>'
            )
            for x, y, value, size, anchor in items:
                annotations.append(text(x, y, value, size, anchor, 'class="opening-tag"'))

    for id in selected:
        if top_projection or axon or ceiling_plan:  # a ceiling plan tags its ceilings
            break
        spec = specs[id]
        if spec["kind"] not in ("window", "door"):
            continue
        host = host_for(specs, spec)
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
            if spec["kind"] == "window" and on_fixture(
                (host["start"][0] + ux * along - uy * inside,
                 host["start"][1] + uy * along + ux * inside),
                spec["storey"], 3 * scale,
            ):  # fmt: skip
                # A window over a bath, a shower or a worktop is tagged outside its wall,
                # where the mark doesn't sit on the fixture's lines.
                side = -1
                inside = -inside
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
        if not plan:
            lines = []
            if show_tags:
                size = f"{spec['width_mm']:.0f} × {spec['height_mm']:.0f}"
                lines += [(marks[id], 2.4), (size, 2.1)]
            if drawing.get("show_sill_heights") and spec["kind"] == "window":
                lines.append((sill_label(spec, host), 2.1))
            if lines:
                elevation_tag(id, spec, host, middle, lines)
            continue
        if show_tags:
            annotations.append(text(x, y - 1, marks[id], 2.4, extra=label_extra))
            if plan:
                from tetragon.label_collisions import box as label_box

                corners = label_box(x, y - 1, marks[id], 2.4, "middle", (angle, x, y))
                tag_boxes.append((min(c[0] for c in corners), min(c[1] for c in corners),
                                  max(c[0] for c in corners), max(c[1] for c in corners)))  # fmt: skip
        if drawing.get("show_sill_heights") and spec["kind"] == "window":
            annotations.append(text(x, y + 2, sill_label(spec, host), 2.1, extra=label_extra))
        if plan and spec["kind"] == "door":
            from tetragon.opening_layout import door_swings

            host_role = host.get("role", "exterior")
            for arc, hinge_point in door_swings(spec, host):
                if crop:
                    arc_runs = crop_lines([arc])
                    if arc_runs:
                        d = " ".join(path([paper((x, y, pos)) for x, y in r]) for r in arc_runs)
                        annotations.append(
                            f'<path class="door-swing" data-element="{id}" data-host-role="{host_role}" d="{d}"/>'
                        )
                    leaf_runs = crop_lines([[hinge_point, arc[-1]]])
                    if leaf_runs:
                        d = " ".join(path([paper((x, y, pos)) for x, y in r]) for r in leaf_runs)
                        annotations.append(
                            f'<path class="door-leaf" data-element="{id}" data-host-role="{host_role}" d="{d}"/>'
                        )
                    continue
                points = [paper((x, y, pos)) for x, y in arc]
                hp = paper((*hinge_point, pos))
                annotations.append(
                    f'<path class="door-swing" data-element="{id}" data-host-role="{host_role}" d="{path(points)}"/>'
                )
                annotations.append(
                    f'<path class="door-leaf" data-element="{id}" data-host-role="{host_role}" d="M{hp[0]:.4f},{hp[1]:.4f} L{points[-1][0]:.4f},{points[-1][1]:.4f}"/>'
                )
        if plan and spec["kind"] == "window":
            sill = levels[spec["storey"]] + host["base_mm"] + spec["sill_mm"]
            if sill > pos:
                # A window above the cut (a bathroom's high window) is drawn as it is overhead:
                # its jambs across the wall and its glass line along it, dashed, so the wall
                # the plan cuts shows where it is.
                half = host["thickness_mm"] / 2
                a0, a1 = spec["offset_mm"], spec["offset_mm"] + spec["width_mm"]

                def at(t, n, x0=host["start"][0], y0=host["start"][1], ux=ux, uy=uy):
                    return (x0 + ux * t - uy * n, y0 + uy * t + ux * n)

                lines = [[at(a0, -half), at(a0, half)], [at(a1, -half), at(a1, half)],
                         [at(a0, 0), at(a1, 0)]]  # fmt: skip
                if crop:
                    lines = crop_lines(lines)
                if lines:
                    d = " ".join(path([paper((x, y, pos)) for x, y in line]) for line in lines)
                    annotations.append(f'<path class="opening-above" data-element="{id}" d="{d}"/>')
    place_elevation_tags()
    if plan and not top_projection and not ceiling_plan:
        # Revit's curtain wall door panels swing in plan as doors do (tetragon.curtain).
        from tetragon.curtain import door_specs
        from tetragon.opening_layout import door_swings

        for id in selected:
            wall = specs[id]
            if wall["kind"] != "wall" or not (wall.get("curtain") or {}).get("doors"):
                continue
            if active_storey is None or wall["storey"] != active_storey["id"]:
                continue
            for door in door_specs(wall):
                for arc, hinge_point in door_swings(door, wall):
                    for cls, line in (("door-swing", arc), ("door-leaf", [hinge_point, arc[-1]])):
                        for run in crop_lines([line]) if crop else [line]:
                            d = path([paper((x, y, pos)) for x, y in run])
                            annotations.append(f'<path class="{cls}" data-element="{id}" '
                                               f'data-host-role="{wall.get("role", "exterior")}" '
                                               f'd="{d}"/>')  # fmt: skip
        # A curtain system's door panels too (tetragon.curtain_system), from its form's faces.
        from tetragon.curtain_system import door_specs as system_door_specs

        for id in selected:
            system = specs[id]
            if system["kind"] != "curtain_system" or not system.get("doors"):
                continue
            if active_storey is None or system["storey"] != active_storey["id"]:
                continue
            form = specs.get(system["host"])
            if form is None:
                continue
            for door, host in system_door_specs(system, form):
                for arc, hinge_point in door_swings(door, host):
                    for cls, line in (("door-swing", arc), ("door-leaf", [hinge_point, arc[-1]])):
                        for run in crop_lines([line]) if crop else [line]:
                            d = path([paper((x, y, pos)) for x, y in run])
                            annotations.append(f'<path class="{cls}" data-element="{id}" '
                                               f'data-host-role="exterior" d="{d}"/>')  # fmt: skip
    if plan and not top_projection and not ceiling_plan:
        # Revit's slope arrow on each sloped floor of the plan's level (tetragon.floor_slope),
        # its rise or fall in per cent beside it.
        from tetragon import floor_falls
        from tetragon.floor_slope import arrow as floor_arrow

        for id in selected:
            spec = specs[id]
            drains = floor_falls.drains_of(spec) if spec["kind"] == "slab" else []
            if not drains:
                continue
            if active_storey is None or spec["storey"] != active_storey["id"]:
                continue
            # Revit's floor laid to falls: its split lines to the drains, each drain and its
            # fall.
            lines = floor_falls.fall_lines(spec["outline"], drains)
            for point, _ in drains:
                lines += floor_falls.symbol(point, 2 * scale)  # 4 mm across on paper
            if crop:
                lines = crop_lines(lines)
            if lines:
                d = " ".join(path([paper((x, y, pos)) for x, y in line]) for line in lines)
                annotations.append(f'<path class="floor-falls" data-element="{id}" d="{d}" '
                                   'fill="none" stroke="#343c33" stroke-width=".13"/>')  # fmt: skip
            for (point, _), pct in zip(drains, floor_falls.falls_pct(spec["outline"], drains),
                                       strict=True):  # fmt: skip
                if in_crop((*point, pos)):
                    x, y = paper((point[0] + 3 * scale, point[1] - 3 * scale, pos))
                    annotations.append(text(x, y, f"FALL {pct:.1f} %", 2.0,
                                            extra=f'class="slope-label" data-element="{id}"'))  # fmt: skip
        for id in selected:
            spec = specs[id]
            if spec["kind"] != "slab" or not (spec.get("slope") or spec.get("vertex_offsets_mm")):
                continue
            if active_storey is None or spec["storey"] != active_storey["id"]:
                continue
            (tail, head), label, at = floor_arrow(spec, 12 * scale)  # 12 mm on paper
            if not in_crop((*tail, pos)):
                continue
            ux, uy = head[0] - tail[0], head[1] - tail[1]
            size = math.hypot(ux, uy) or 1.0
            ux, uy = ux / size, uy / size
            barb = 1.5 * scale
            strokes = [[tail, head],
                       [head, (head[0] - ux * barb - uy * barb / 2, head[1] - uy * barb + ux * barb / 2)],
                       [head, (head[0] - ux * barb + uy * barb / 2, head[1] - uy * barb - ux * barb / 2)]]  # fmt: skip
            d = " ".join(path([paper((x, y, pos)) for x, y in line]) for line in strokes)
            annotations.append(f'<path class="slope-arrow" data-element="{id}" d="{d}" '
                               'fill="none" stroke="#343c33" stroke-width=".18"/>')  # fmt: skip
            x, y = paper((*at, pos))
            annotations.append(
                text(x, y, label, 2.2, extra=f'class="slope-label" data-element="{id}"')
            )
    if roof_plan:
        # Revit's slope arrows: each sloped plane of each roof, an arrow down its slope and its
        # pitch beside it (tetragon.roof_slope), read from the built roof's faces.
        from tetragon.roof_slope import faces_of
        from tetragon.roof_slope import label as pitch_label
        from tetragon.roof_slope import marks as slope_marks

        pitches = []

        for id, obj in selected.items():
            # A Roof by Extrusion is built as a sweep (placing.extruded_roof): its planes too.
            extruded = specs[id]["kind"] == "sweep" and specs[id].get("name") == "Roof by Extrusion"
            if specs[id]["kind"] != "roof" and not extruded:
                continue
            solids = [solid for _, solid in solid_parts(obj)[0]]
            for (cx, cy), (dx, dy), pitch in slope_marks(faces_of(solids)):
                if not in_crop((cx, cy, pos)):
                    continue
                half, barb = 6 * scale, 1.5 * scale  # a 12 mm arrow on paper
                tail, head = (cx - dx * half, cy - dy * half), (cx + dx * half, cy + dy * half)
                strokes = [[tail, head],
                           [head, (head[0] - dx * barb - dy * barb / 2, head[1] - dy * barb + dx * barb / 2)],
                           [head, (head[0] - dx * barb + dy * barb / 2, head[1] - dy * barb - dx * barb / 2)]]  # fmt: skip
                d = " ".join(path([paper((x, y, pos)) for x, y in line]) for line in strokes)
                annotations.append(f'<path d="{d}" fill="none" stroke="white" stroke-width=".55"/>')
                annotations.append(f'<path class="slope-arrow roof-slope" data-element="{id}" '
                                   f'd="{d}" fill="none" stroke="#343c33" stroke-width=".18"/>')  # fmt: skip
                pitches.append((id, (paper((*tail, pos)), paper((*head, pos)), pitch_label(pitch))))
        boxes = roof_pitch_boxes([arrow for _, arrow in pitches])
        for (id, (_, _, value)), (x0, y0, x1, y1) in zip(pitches, boxes, strict=True):
            annotations.append(
                f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" fill="white" stroke="none"/>'
            )
            annotations.append(text((x0 + x1) / 2, y0 + 2.4, value, 2.2,
                                    extra=f'class="slope-label" data-element="{id}"'))  # fmt: skip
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
                label = f"CH {spec['height_mm']:.0f}"
                tag_size = fit_room_sublabel([paper((*p, pos)) for p in ring], label, 2.5, (x, y))
                annotations.append(
                    text(
                        x,
                        y,
                        label,
                        tag_size,
                        extra='class="ceiling-tag" paint-order="stroke" stroke="white" '
                        'stroke-width="1" stroke-linejoin="round"',
                    )
                )
    if plan and not top_projection and not ceiling_plan:
        from tetragon.stair_details import (
            drawn_once,
            stair_arrival,
            stair_footprints,
            stair_plan,
            stairs_arriving,
        )

        walk_colour = "#343c33" if presentation else "#4e676f"

        def zigzag(a, b):
            """A break line on paper with a zigzag across it, as a cut mark is drawn: off its
            middle, where the walk line's arrow stops."""
            length = math.dist(a, b)
            if length < 5:
                return [a, b]
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            mx, my = a[0] + ux * length * 0.72, a[1] + uy * length * 0.72
            step, rise = 0.6, 1.3
            return [
                a,
                (mx - ux * step, my - uy * step),
                (mx - ux * step / 3 - uy * rise, my - uy * step / 3 + ux * rise),
                (mx + ux * step / 3 + uy * rise, my + uy * step / 3 - ux * rise),
                (mx + ux * step, my + uy * step),
                b,
            ]

        def stair_lines(id, role, polylines):
            """A stair's lines of one role, cut to the crop region; paper segments of them."""
            polylines = [[paper((x, y, pos)) for x, y in line] for line in crop_lines(polylines)]
            if role == "break":
                polylines = [zigzag(*line) if len(line) == 2 else line for line in polylines]
            if polylines:
                d = " ".join(path(line) for line in polylines)
                annotations.append(f'<path class="stair-{role}" data-element="{id}" d="{d}"/>')
            return [(a, b) for line in polylines for a, b in zip(line, line[1:], strict=False)]

        def crosses(box, a, b):
            """Whether segment a-b (paper) passes through box (x0, y0, x1, y1)."""
            t0, t1 = 0.0, 1.0
            dx, dy = b[0] - a[0], b[1] - a[1]
            for p, q in ((-dx, a[0] - box[0]), (dx, box[2] - a[0]),
                         (-dy, a[1] - box[1]), (dy, box[3] - a[1])):  # fmt: skip
                if abs(p) < 1e-12:
                    if q < 0:
                        return False
                    continue
                t = q / p
                if p < 0:
                    t0 = max(t0, t)
                else:
                    t1 = min(t1, t)
                if t0 > t1:
                    return False
            return True

        def stair_walk(id, walk_line, label, obstacles):
            """A stair's walk line: a dot at its start, the arrow at its end, and `label` (UP
            or DN) before its start, clear of `obstacles` (paper segments: the stairs' lines,
            the floor's openings and section lines) where it can be."""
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
            # Its start marked with a dot, at the first riser it leaves from.
            annotations.append(
                f'<circle class="stair-walk" data-element="{id}" cx="{sx:.4f}" cy="{sy:.4f}" '
                f'r=".45" style="fill:{walk_colour};stroke:none"/>'
            )
            length = math.hypot(nx - sx, ny - sy) or 1
            ux, uy = (nx - sx) / length, (ny - sy) / length
            size = 2.2
            half_w, half_h = len(label) * size * 0.65 / 2, size * 0.36
            x, y = sx - ux * 2.5, sy - uy * 2.5
            # Before the start; else just past a room tag standing there (a stairwell's name
            # and area), back along the walk line from its far edge.
            past = sorted(
                max(-ux * (px - sx) - uy * (py - sy) for px, py in ((r[0], r[1]), (r[2], r[1]),
                                                                    (r[2], r[3]), (r[0], r[3])))
                + half_h + 0.6
                for r in room_boxes
                if r[0] - 15 < sx < r[2] + 15 and r[1] - 15 < sy < r[3] + 15
            )  # fmt: skip
            for along in (2.5, 3.5, 4.5, *(a for a in past if 4.5 < a < 25)):
                found = None
                for side in (0, 1, -1):
                    cx = sx - ux * along - uy * side * (half_w + 1)
                    cy = sy - uy * along + ux * side * (half_w + 1)
                    box = (
                        cx - half_w - 0.3,
                        cy - half_h - 0.3,
                        cx + half_w + 0.3,
                        cy + half_h + 0.3,
                    )
                    # Nor on a room's tag (a stairwell's name and area stood under its UP).
                    if not any(crosses(box, a, b) for a, b in obstacles) and not any(
                        box[0] < r[2] and r[0] < box[2] and box[1] < r[3] and r[1] < box[3]
                        for r in room_boxes
                    ):
                        found = (cx, cy)
                        break
                if found:
                    x, y = found
                    break
            css = "stair-up" if label == "UP" else "stair-down"
            annotations.append(
                text(x, y + 0.8, label, size, extra=f' data-element="{id}" class="{css}"')
            )

        # This level's stairs, UP, and the stairs climbing to it from the level below, DN: as
        # Revit draws them, the part of each above that level's cut (taken as high above it as
        # this plan's cut is above this level), less what lies under the flights going up.
        symbols, hidden = [], []
        for id in selected:
            spec = specs[id]
            if spec["kind"] != "stair":
                continue
            cut = pos - levels[spec["storey"]]
            symbol = stair_plan(spec, cut)
            hidden += stair_footprints(spec, cut)
            roles = {"below": symbol["below"], "above": symbol["above"], "break": symbol["breaks"]}
            symbols.append((id, roles, symbol["walk"], "UP"))
        if active_storey:
            cut_height = pos - levels[active_storey["id"]]
            for spec in stairs_arriving(project, active_storey["id"]):
                symbol = stair_arrival(spec, cut_height, hidden)
                roles = {"below": symbol["lines"], "break": symbol["breaks"]}
                symbols.append((spec["id"], roles, symbol["walk"], "DN"))
        # Each stretch once: a landing's edge and the run leaving it, or the stair below seen
        # under the dashed one above, share lines.
        obstacles = []
        for (id, _, _, _), roles in zip(symbols, drawn_once([s[1] for s in symbols]), strict=True):
            for role in ("below", "above", "break"):
                if role in roles:
                    obstacles += stair_lines(id, role, roles[role])
        if symbols:
            for id in selected:
                if specs[id]["kind"] == "slab":
                    for ring in specs[id].get("openings") or []:
                        points = [paper((*p, pos)) for p in [*ring, ring[0]]]
                        obstacles += list(zip(points, points[1:], strict=False))
            if not presentation or presentation.get("show_view_markers"):
                from tetragon.view_tools import MARKER_MM, view_markers

                extent = (bounds.XMin, bounds.YMin, bounds.XMax, bounds.YMax)
                for marker in view_markers(project, extent, MARKER_MM * scale, cut_mm=pos,
                                           plan=drawing):  # fmt: skip
                    if marker["line"]:
                        obstacles.append(tuple(paper((*p, pos)) for p in marker["line"]))
            for _, _, walk, _ in symbols:
                points = [paper((x, y, pos)) for x, y in walk]
                obstacles += list(zip(points, points[1:], strict=False))
        for id, _, walk, label in symbols:
            stair_walk(id, walk, label, obstacles)
    if not plan and not axon and (not presentation or presentation["show_levels"]):
        # Level datums stand outside both the building/facade extent [gl, gl + gw] and its
        # ground-line reach (3 m on each side in technical views) when sheet width permits,
        # never dashing across facade stringcourses or getting struck through by the ground line.
        gap, leader, head_r = 2.5, 5.5, 2.0
        ground_reach = 0.0 if presentation else 3000 / scale
        right_reach = (
            ground_reach
            if gl + gw + ground_reach + gap + leader + 2 * head_r + 28 <= width - 12
            else 0.0
        )
        right_start = gl + gw + right_reach + gap
        right_head = right_start + leader + head_r
        left_end = gl - ground_reach - gap
        if left_end - leader - 2 * head_r < 14:
            left_end = gl - gap
        left_head = left_end - leader - head_r
        show_left = left_head - head_r >= 14
        label_extra = (
            'class="level-label" paint-order="stroke" stroke="white" '
            'stroke-width="1" stroke-linejoin="round"'
        )
        for storey in project["storeys"]:
            finished = storey["elevation_mm"] + storey.get("finished_floor_offset_mm", 0)
            y = top + (-finished - ymin) / scale
            if top - 5 <= y <= top + view_h + 5:
                annotations.append(
                    f'<path class="level" d="M{right_start:.3f},{y:.3f} H{right_head - head_r:.3f}"/>'
                )
                annotations.append(level_head_svg(right_head, y, head_r))
                annotations.append(
                    text(
                        right_head + head_r + 1.5,
                        y + 0.85,
                        f"{finished / 1000:+.3f} · {storey['name']}",
                        2.5,
                        "start",
                        label_extra,
                    )
                )
                if show_left:
                    annotations.append(
                        f'<path class="level" d="M{left_head + head_r:.3f},{y:.3f} H{left_end:.3f}"/>'
                    )
                    annotations.append(level_head_svg(left_head, y, head_r))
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
            for point in marker.get("labels_at", [marker["label_at"]]):
                x, y = paper((*point, pos))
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
            label = view.get("sheet_number") or str(number)  # text() escapes it
            # Off the region's top right corner, as Revit puts it; else off the next corner
            # where the head and its name stay clear of the door and window marks and room
            # tags already drawn (a door's mark stood under a callout's name).
            name_w = len(view["title"]) * 2.5 * 0.65
            options = []
            for reach, (cx, cy, dx, dy) in [
                (r, c) for r in (5, 9)
                for c in ((x1, y0, 1, -1), (x0, y0, -1, -1), (x1, y1, 1, 1), (x0, y1, -1, 1))
            ]:  # fmt: skip
                head = (cx + reach * dx, cy + reach * dy)
                ends = (head[0] - 4, head[0] + 5.5 + name_w) if dx > 0 else (
                    head[0] - 5.5 - name_w, head[0] + 4)  # fmt: skip
                options.append(
                    ((cx, cy), head, dx, dy, (ends[0], head[1] - 4, ends[1], head[1] + 4))
                )

            def covered(area):
                return sum(
                    max(0, min(area[2], t[2]) - max(area[0], t[0]))
                    * max(0, min(area[3], t[3]) - max(area[1], t[1]))
                    for t in tag_boxes + room_boxes
                )

            # The first corner clear of them, else the one least over them.
            (cx, cy), head, dx, dy, _ = min(
                options, key=lambda o: (covered(o[4]) > 0, covered(o[4]), options.index(o))
            )
            annotations.append(
                f'<g class="callout" data-views="{html.escape(view["id"])}">'
                f'<rect class="callout-region" x="{x0:.3f}" y="{y0:.3f}" width="{x1 - x0:.3f}" '
                f'height="{y1 - y0:.3f}" rx="1.5" fill="none" stroke="#24343b" '
                'stroke-width=".18" stroke-dasharray="4 1.5 1 1.5"/>'
                f'<path class="callout-leader" d="M{cx:.3f},{cy:.3f} L{head[0] - 2.83 * dx:.3f},'
                f'{head[1] - 2.83 * dy:.3f}" stroke="#24343b" stroke-width=".18" fill="none"/>'
                f'<circle class="callout-head" cx="{head[0]:.3f}" cy="{head[1]:.3f}" r="4" '
                'stroke="#24343b" stroke-width=".25" fill="white"/>'
                + text(head[0], head[1] + 0.9, label, 2.5, "middle", 'class="callout-number"')
                + text(
                    head[0] + 5.5 * dx,
                    head[1] + 0.9,
                    view["title"],
                    2.5,
                    "start" if dx > 0 else "end",
                    'class="callout-name"',
                )
                + "</g>"
            )
    if plan and not presentation:
        # Grid north where the site has a map origin; else the project's north (its local y),
        # not an unverified true-north claim.
        from tetragon.sheet_annotations import grid_north_mark

        north = grid_north_mark(
            project.get("site"), width, view_turn_deg=drawing.get("view_turn_deg", 0.0)
        )
        if north:
            annotations.append(north)
        else:
            # A plan turned on its sheet turns its project north with the model.
            turn = -float(drawing.get("view_turn_deg") or 0.0)
            spin = f' transform="rotate({turn:g} {width - 27} 29.5)"' if turn else ""
            annotations.append(
                f'<path d="M{width - 27},38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" '
                f'fill="none"{spin}/>'
            )
            annotations.append(text(width - 27, 42, "Project north", 2.4))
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
                spec = specs[id]
                # Keep paired balcony depth labels away from central stair projections.
                # Isolated details retain their layout.
                side = (
                    "left"
                    if plan
                    and len(selected) > 1
                    and selected[id].Shape.BoundBox.Center.x < bounds.Center.x
                    else "right"
                )
                dims = dimension_annotations(
                    spec, levels[spec["storey"]], drawing, len(selected) == 1, depth_side=side
                )
                if plan and len(selected) > 1:
                    # A depth label that would stand on a wall (a bay beside the balcony) goes
                    # to the balcony's other end when less of it stands on a wall there (as on
                    # one street front: a bay one side, a stair risalit's shallow front the other).
                    walls = [s for s in specs.values()
                             if s["kind"] == "wall" and s["storey"] == spec["storey"]]  # fmt: skip
                    centre = (selected[id].Shape.BoundBox.Center.x,
                              selected[id].Shape.BoundBox.Center.y)  # fmt: skip
                    here = depth_label_on_walls(dims, centre, walls, scale)
                    if here:
                        other = dimension_annotations(
                            spec, levels[spec["storey"]], drawing, False,
                            depth_side="right" if side == "left" else "left",
                        )  # fmt: skip
                        if depth_label_on_walls(other, centre, walls, scale) < here:
                            dims = other
                generated.extend(dims)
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

    # Party lines after the rest, their labels kept off the dimension values drawn by then
    # (a balcony's "Ca. 1300" beside the wall head where a party line starts) as off notes and
    # room tags; their lines go in where the rest began, under it as before.
    from tetragon.label_collisions import label_boxes

    items = drawing.get("annotations", [])
    begin = len(annotations)
    annotations.extend(
        render_annotations(
            [a for a in items if a["kind"] != "party_line"],
            paper,
            text,
            dimension,
            path,
            width,
            height,
            gaps,
        )  # fmt: skip
    )
    annotations[begin:begin] = render_annotations(
        [a for a in items if a["kind"] == "party_line"], paper, text, dimension, path, width,
        height, gaps, avoid=room_boxes + label_boxes(annotations, "dimension-label", "annotation-note"),
    )  # fmt: skip
    # Revision clouds over the rest, each tagged with its revision's number.
    from tetragon.revisions import cloud_svg, current, on_sheet, schedule_svg

    numbers = {r["id"]: r["number"] for r in project.get("revisions", [])}
    annotations.extend(
        cloud_svg(a, [paper(p) for p in a["points"]], numbers.get(a["revision_id"], "?"))
        for a in drawing.get("annotations", [])
        if a["kind"] == "revision_cloud"
    )
    # Matchlines, each side saying the sheet the view across it is on (tetragon.matchlines).
    from tetragon.matchlines import svg as matchline_svg

    annotations.extend(
        matchline_svg(a, [paper(p) for p in a["points"]], project)
        for a in drawing.get("annotations", [])
        if a["kind"] == "matchline"
    )
    # Legends over the rest, as Revit places a legend view on a sheet (tetragon.legends).
    from tetragon.detail_components import family_map

    families = family_map(project)
    annotations.extend(render_legends(drawing.get("annotations", []), paper, scale, families))
    revisions = on_sheet(project, drawing=drawing)
    if ca_labels:
        place_balcony_labels()
    if ca_columns:
        place_balcony_columns()
    # Filled and masking regions lie over the model, under everything else annotated (after
    # the balcony labels, which are placed by their index in this list).
    regions = render_regions(drawing.get("annotations", []), paper, scale, families)
    annotations[:0] = regions
    # Revit's model lines: over the model, under the regions and annotations.
    from tetragon.model_lines import svg as model_line_svg

    annotations[:0] = model_line_svg(project, drawing, paper)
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
    if nothing_cut:
        view_frame += ' data-nothing-cut="1"'
    if presentation:
        from tetragon.presentation import presentation_frame

        return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}" {view_frame}>
<title>{html.escape(project["name"])} — {html.escape(drawing["title"])}</title>
<defs><linearGradient id="glass-tone" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e8eeeb"/><stop offset=".6" stop-color="{presentation["glass_color"]}"/><stop offset="1" stop-color="#a8b8b3"/></linearGradient></defs>
<style>text{{font-family:sans-serif;fill:#252b26}}.dimension{{stroke:#74796e;stroke-width:.16;fill:none}}.door-swing{{stroke:#343c33;stroke-width:.13;fill:none}}.door-leaf{{stroke:#343c33;stroke-width:.25;fill:none}}.stair-below{{stroke:#343c33;stroke-width:.18;fill:none}}.stair-above{{stroke:#343c33;stroke-width:.13;stroke-dasharray:1.2 .8;fill:none}}.opening-above{{stroke:#343c33;stroke-width:.18;stroke-dasharray:1.2 .8;fill:none}}.stair-break{{stroke:#343c33;stroke-width:.25;fill:none}}.stair-walk{{stroke:#343c33;stroke-width:.18;fill:none}}.level{{stroke:#8f999e;stroke-width:.13;stroke-dasharray:3 2;fill:none}}.grid{{stroke:#343c33;stroke-width:.18;stroke-dasharray:8 1.5 1.5 1.5;fill:none}}.grid-head{{stroke:#343c33;stroke-width:.25;fill:white}}</style>
<rect width="{width}" height="{height}" fill="white"/>
{"".join(parts)}{"".join(annotations)}
{presentation_frame(drawing, project, width, height, text)}
</svg>'''
    # The title block (ISO 7200): the project, the view and what it shows on the left, only
    # what is filled joined; the field grid on the right, the drawing number largest, and a
    # segmented 1/2/5 scale bar under it at every scale.
    from tetragon.sheet_annotations import scale_bar, sheet_number, title_fields

    kind = "CEILING PLAN" if ceiling_plan else drawing["kind"].upper()
    where = (
        "" if drawing["kind"] in ("elevation", "axonometric") else f"{axis.upper()} = {pos:g} mm"
    )
    meta = " · ".join(v for v in (kind, where, f"model rev. {project['revision']}") if v)
    name = " · ".join(v for v in (project["name"], project.get("number", "")) if v)
    grid = title_fields(width - 125, footer, [
        [("Drawing no.", sheet_number(drawing, project), 90),
         ("Rev.", current(revisions, drawing.get("revision_label", "")), 25)],
        [("Scale", f"1:{scale}", 30), ("Paper", drawing["paper"], 30),
         ("Date", drawing.get("issue_date", ""), 55)],
        [("Drawn", drawing.get("drawn_by", ""), 30), ("Checked", drawing.get("checked_by", ""), 30),
         ("Client", project.get("client", ""), 55)],
    ]) + scale_bar(width - 122, footer + 27, scale)  # fmt: skip
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}" {view_frame}>
<title>{html.escape(project["name"])} — {html.escape(drawing["title"])}</title>
<defs><pattern id="masonry" width="2" height="2" patternUnits="userSpaceOnUse"><rect width="2" height="2" fill="#e6e8e8"/><path d="M0 2L2 0" stroke="#acb3b5" stroke-width=".13"/></pattern></defs>
<style>text{{font-family:sans-serif;fill:#23333b}}.dimension{{stroke:#718086;stroke-width:.15;fill:none}}.door-swing{{stroke:#4e676f;stroke-width:.13;fill:none}}.door-leaf{{stroke:#4e676f;stroke-width:.25;fill:none}}.stair-below{{stroke:#4e676f;stroke-width:.15;fill:none}}.stair-above{{stroke:#4e676f;stroke-width:.11;stroke-dasharray:1.2 .8;fill:none}}.opening-above{{stroke:#4e676f;stroke-width:.15;stroke-dasharray:1.2 .8;fill:none}}.stair-break{{stroke:#4e676f;stroke-width:.3;fill:none}}.stair-walk{{stroke:#4e676f;stroke-width:.15;fill:none}}.level{{stroke:#8f999e;stroke-width:.13;stroke-dasharray:3 2;fill:none}}.grid{{stroke:#343c33;stroke-width:.18;stroke-dasharray:8 1.5 1.5 1.5;fill:none}}.grid-head{{stroke:#343c33;stroke-width:.25;fill:white}}</style>
<rect width="{width}" height="{height}" fill="white"/><rect x="10" y="10" width="{width - 20}" height="{height - 20}" fill="none" stroke="#24343b" stroke-width=".25"/>
{"".join(parts)}{"".join(annotations)}
<path d="M10 {footer}H{width - 10} M{width - 125} {footer}V{height - 10}" stroke="#24343b" stroke-width=".25"/>
{text(16, footer + 9, name, 5, "start")}{text(16, footer + 17, drawing["title"], 3.5, "start")}
{text(16, footer + 23, meta, 2.5, "start")}
{text(16, footer + 29, drawing.get("status", "Source-guided study") + (" · BK* = unverified sill above finished floor" if drawing.get("show_sill_heights") else " · dimensions in mm"), 2.5, "start")}
{schedule_svg(revisions, width - 10, footer)}
{grid}
</svg>'''
