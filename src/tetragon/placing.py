"""Placing new elements as Revit does: walls from picked points, doors and windows on a wall,
with snapping. Standard library only: the FreeCAD workbench imports this module.

Records come out complete enough for `tetragon apply` to validate; a type comes from an element
of the project (the Type Selector's choice), so a new wall or window has that type's values.
"""

from __future__ import annotations

import copy
import math
import re

from tetragon.element_fields import IDENTITY, INSTANCE_FIELDS, norm
from tetragon.fixture_types import FIXTURE_MATERIALS, FIXTURE_NAMES, FIXTURE_SIZES

GRID_MM = 10.0  # free points round to this, as Revit's increment snaps
ANGLE_STEP_DEG = 15.0  # a wall's angle snaps to these within ANGLE_SNAP_DEG
ANGLE_SNAP_DEG = 3.0
DEFAULT_TYPES = {
    "wall": {"thickness_mm": 300.0, "height_mm": 3000.0, "role": "exterior"},
    "window": {"width_mm": 1200.0, "height_mm": 1500.0, "sill_mm": 900.0},
    "door": {"width_mm": 1000.0, "height_mm": 2100.0, "sill_mm": 0.0},
    "dormer": {"width_mm": 1800.0, "front_height_mm": 1500.0, "roof_type": "gable"},
    "column": {"profile": "rectangular", "width_mm": 300.0, "depth_mm": 300.0,
               "height_mm": 3000.0},
    "ceiling": {"height_mm": 2600.0, "thickness_mm": 25.0, "material": "Plasterboard ceiling"},
    "railing": {"height_mm": 1000.0, "top_rail": "round", "top_rail_mm": 40.0,
                "baluster_mm": 20.0, "baluster_spacing_mm": 100.0},
    "fixture": {"fixture_type": "counter"},
}  # fmt: skip


# Revit's basic wall types, offered by the Wall tool's Type Selector beside the project's own,
# as a new Revit project's template offers its walls: (name, the type's values).
WALL_TYPES = (
    ("Exterior - 360 mm Masonry", {"role": "exterior", "thickness_mm": 360.0,
                                   "material": "Masonry"}),
    ("Exterior - 408 mm Brick Cavity", {
        "role": "exterior", "thickness_mm": 408.0, "material": "Brick / insulation / block",
        "layers": [{"material": "Facing brick", "thickness_mm": 108.0},
                   {"material": "Insulation", "thickness_mm": 200.0},
                   {"material": "Blockwork", "thickness_mm": 100.0}]}),
    ("Interior - 120 mm Brick", {"role": "interior", "thickness_mm": 120.0,
                                 "material": "Brick, plastered"}),
    ("Interior - 100 mm Partition", {"role": "interior", "thickness_mm": 100.0,
                                     "material": "Plasterboard on studs"}),
    # Revit's Curtain Wall types (tetragon.curtain): glass between aluminium mullions.
    ("Curtain Wall - Storefront 1500 mm", {
        "role": "exterior", "thickness_mm": 150.0, "material": "Aluminium and glass",
        "curtain": {"u_spacing_mm": 1500.0, "v_spacing_mm": 1500.0, "mullion_width_mm": 60.0,
                    "panel_mm": 24.0}}),
    ("Curtain Wall - Glazed Balcony 900 mm", {
        "role": "exterior", "thickness_mm": 80.0, "material": "Aluminium and glass",
        "curtain": {"u_spacing_mm": 900.0, "v_spacing_mm": 6000.0, "mullion_width_mm": 40.0,
                    "panel_mm": 10.0}}),
)  # fmt: skip
# Revit's cased opening (Door - Opening), offered by the Door tool: a hole through the wall in
# its frame, no leaf.
DOOR_TYPES = (
    ("Opening 900 x 2100 mm", {"door_type": "opening", "width_mm": 900.0, "height_mm": 2100.0}),
)
# Revit's architectural columns, offered by the Column tool: rectangular and round, concrete.
COLUMN_TYPES = (
    ("Rectangular Column - 300 x 300 mm", {"profile": "rectangular", "width_mm": 300.0,
                                           "depth_mm": 300.0, "material": "Concrete"}),
    ("Rectangular Column - 450 x 450 mm", {"profile": "rectangular", "width_mm": 450.0,
                                           "depth_mm": 450.0, "material": "Concrete"}),
    ("Round Column - 300 mm", {"profile": "round", "width_mm": 300.0, "depth_mm": 300.0,
                               "material": "Concrete"}),
    ("Round Column - 450 mm", {"profile": "round", "width_mm": 450.0, "depth_mm": 450.0,
                               "material": "Concrete"}),
)  # fmt: skip
# Revit's railings, offered by the Railing tool: a guard rail and a lower one, in steel.
RAILING_TYPES = (
    ("Railing - 1000 mm", {"height_mm": 1000.0, "top_rail": "round", "top_rail_mm": 40.0,
                           "baluster_mm": 20.0, "baluster_spacing_mm": 100.0,
                           "material": "Steel railing"}),
    ("Railing - 1100 mm", {"height_mm": 1100.0, "top_rail": "rectangular", "top_rail_mm": 50.0,
                           "baluster_mm": 20.0, "baluster_spacing_mm": 100.0,
                           "material": "Steel railing"}),
    ("Railing - 900 mm", {"height_mm": 900.0, "top_rail": "round", "top_rail_mm": 40.0,
                          "baluster_mm": 20.0, "baluster_spacing_mm": 100.0,
                          "material": "Steel railing"}),
)  # fmt: skip
# Revit's ceilings, offered by the Ceiling tool: plasterboard, and acoustic tiles in a grid.
CEILING_TYPES = (
    ("Plasterboard ceiling - 25 mm", {"thickness_mm": 25.0, "material": "Plasterboard ceiling"}),
    ("Acoustic tile ceiling - 20 mm", {"thickness_mm": 20.0,
                                       "material": "Acoustic tile ceiling"}),
)  # fmt: skip
# Revit's casework and plumbing fixtures, offered by the Fixture tool: each type at its standard
# size (tetragon.fixture_types), named as the Type Selector names a project's (properties).
FIXTURE_TYPES = tuple(
    (f"{FIXTURE_NAMES[kind]} - {w:g} x {d:g} mm",
     {"fixture_type": kind, "width_mm": float(w), "depth_mm": float(d), "height_mm": float(h),
      "material": FIXTURE_MATERIALS[kind]})
    for kind, ((w, d, h, _), _) in FIXTURE_SIZES.items()
)  # fmt: skip
BUILT_INS = {
    "wall": WALL_TYPES, "door": DOOR_TYPES, "column": COLUMN_TYPES, "railing": RAILING_TYPES,
    "ceiling": CEILING_TYPES, "fixture": FIXTURE_TYPES,
}  # fmt: skip
BUILT_IN = "builtin:"


def built_in_types(kind, taken=()):
    """The built-in types of a kind the Type Selector adds to the project's: (name, source,
    0), source "builtin:<name>", leaving out names the project's types already have."""
    return [
        (name, BUILT_IN + name, 0) for name, _ in BUILT_INS.get(kind, ()) if name not in set(taken)
    ]


def built_in_record(kind, source):
    """A built-in type as a template record (see type_values), or None."""
    if kind not in BUILT_INS or not str(source or "").startswith(BUILT_IN):
        return None
    values = dict(BUILT_INS[kind]).get(source[len(BUILT_IN) :])
    return None if values is None else {"kind": kind, **copy.deepcopy(values)}


def new_id(elements, kind):
    """The next free id for a kind: wall_1, wall_2, …"""
    taken = {e["id"] for e in elements}
    numbers = [int(m.group(1)) for e in elements if (m := re.fullmatch(rf"{kind}_(\d+)", e["id"]))]
    n = max(numbers, default=0) + 1
    while f"{kind}_{n}" in taken:
        n += 1
    return f"{kind}_{n}"


def type_values(template, kind):
    """A template element's type values (none for the default type)."""
    if not template:
        return copy.deepcopy(DEFAULT_TYPES.get(kind, {}))
    skip = IDENTITY | INSTANCE_FIELDS.get(kind, set()) | {"name"}
    values = {k: copy.deepcopy(v) for k, v in template.items() if k not in skip}
    for key in ("family", "family_revision"):
        if template.get(key) is not None:
            values[key] = template[key]
    return values


# Revit's snap overrides (SE, SM, SI, SN, SP, SO): the one kind of snap the next pick takes.
SNAP_OVERRIDES = ("endpoint", "midpoint", "intersection", "nearest", "perpendicular", "off")
EXTENSION_MM = 6000.0  # how far past a line's end its extension snaps, as Revit tracks one
_SNAP_RANK = {"endpoint": 0, "intersection": 1}


def snap_lines(walls, grids=(), others=(), faces=True):
    """The lines snapping follows, each ((x, y), (x, y), what a point on it is): walls' centre
    lines and, for walls with a thickness, their faces ("on wall"); grid lines ("on grid");
    and the edges of other elements' plan outlines (`others`, polylines: "nearest")."""
    lines = []
    for wall in walls:
        lines.append((tuple(wall["start"]), tuple(wall["end"]), "on wall"))
        if faces and wall.get("thickness_mm") and math.dist(wall["start"], wall["end"]) > 0:
            lines += [(*face, "on wall") for face in element_lines({**wall, "kind": "wall"})]
    lines += [(*grid_line(g), "on grid") for g in grids]
    for outline in others:
        points = [tuple(p[:2]) for p in outline]
        lines += [(a, b, "nearest") for a, b in zip(points, points[1:], strict=False) if a != b]
    return lines


def snap_outlines(elements, storey):
    """The plan outlines of a level's other elements that snaps catch, as Revit's snap to any
    element's edges: floors', columns', fixtures', railings' and balconies' (not ceilings',
    which a floor plan doesn't show). Polylines, a closed one ending where it starts."""
    out = []
    for element in elements:
        if element.get("storey") != storey:
            continue
        kind = element["kind"]
        if kind in ("column", "fixture"):
            outline = column_outline(element, steps=16)
            out.append([*outline, outline[0]])
        elif kind == "railing":
            out.append([tuple(p[:2]) for p in element["path"]])
        elif kind == "slab" or (kind == "balcony" and element.get("outline")):
            outline = [tuple(p) for p in element["outline"]]
            out.append([*outline, outline[0]])
    return out


def _segment_point(a, b, point):
    """The point of segment a→b nearest `point`, and where along it (0 to 1)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if not length2 else ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2
    t = max(0.0, min(1.0, t))
    return (a[0] + t * dx, a[1] + t * dy), t


def _on_line_at_increment(a, b, t):
    """The point at fraction `t` along a→b, its distance from a rounded to the increment."""
    length = math.dist(a, b)
    if not length:
        return a
    distance = min(length, max(0.0, round(t * length / GRID_MM) * GRID_MM))
    return (a[0] + (b[0] - a[0]) * distance / length, a[1] + (b[1] - a[1]) * distance / length)


def _ray_crossing(start, direction, a, b):
    """Where the ray from `start` along `direction` meets segment a→b, or None."""
    ex, ey = b[0] - a[0], b[1] - a[1]
    dx, dy = direction
    denominator = dx * ey - dy * ex
    if abs(denominator) < 1e-9:
        return None
    s = ((a[0] - start[0]) * ey - (a[1] - start[1]) * ex) / denominator
    t = ((a[0] - start[0]) * dy - (a[1] - start[1]) * dx) / denominator
    if s <= 0 or not 0 <= t <= 1:
        return None
    return (start[0] + s * dx, start[1] + s * dy)


def snaps(point, walls, tolerance_mm, start=None, grids=(), *, others=(), override=None,
          ortho=False, faces=True, extend=True):  # fmt: skip
    """Every snap in reach of a picked plan point, best first, as Revit ranks them (Tab steps
    through them): (point, what), coordinates to 0.001 mm.

    1. an end of a wall (its centre line or a face), a grid or another element's edge
       ("endpoint"), or where two lines cross ("intersection"), the nearer first;
    2. a wall's or another element's edge's midpoint;
    3. onto a line: where the nearest 15° direction from `start` meets it ("intersection"),
       the foot of the perpendicular from `start` ("perpendicular"), else at the increment
       along it, a wall's line first ("on wall"), then another element's edge ("nearest"),
       then a grid's ("on grid");
    4. along that 15° direction ("<angle>°"), where it meets a line's extension past its end
       ("intersection"), or the extension alone ("extension");
    5. else the increment.

    `others` are other elements' plan outlines (snap_outlines). `override` is Revit's snap
    override for one pick (SNAP_OVERRIDES): only that kind, in three times the reach; "off",
    the point as picked. `ortho` (Shift) keeps the point square to `start`: horizontal or
    vertical, on what that line meets, else at the increment ("orthogonal"). Without
    `faces` walls snap by their centre lines only; without `extend`, no line's extension."""
    x, y = point
    if override == "off":
        return [(tidy(point), "")]
    lines = snap_lines(walls, grids, others, faces)
    reach = 3 * tolerance_mm if override else tolerance_mm
    direction, label = None, None
    if start is not None and ortho:
        dx, dy = x - start[0], y - start[1]
        if dx or dy:
            direction = (1.0 if dx >= 0 else -1.0, 0.0) if abs(dx) >= abs(dy) else (
                0.0, 1.0 if dy >= 0 else -1.0)  # fmt: skip
            label = "orthogonal"
            x, y = (x, start[1]) if direction[1] == 0 else (start[0], y)
    elif start is not None:
        snapped = angle_snap(start, (x, y))
        if snapped is not None:
            direction, angle = snapped
            label = f"{angle % 360:g}°"
    found = []  # (tier, distance, rank, point, what)

    def add(tier, at, what):
        d = math.dist((x, y), at)
        if d <= reach and (not ortho or start is None or _on_axis(start, direction, at)):
            found.append((tier, round(d, 6), _SNAP_RANK.get(what, 2), tidy(at), what))

    ends = [end for item in (*walls, *grids) for end in (item["start"], item["end"])]
    ends += [p for a, b, what in lines if what != "on grid" for p in (a, b)]
    for end in ends:
        add(1, (float(end[0]), float(end[1])), "endpoint")
    near = [(a, b) for a, b, _ in lines if segment_distance((a, b), (x, y)) <= reach]
    for i, first in enumerate(near):
        for second in near[i + 1 :]:
            meet = segment_crossing(first, second)
            if meet is not None:
                add(1, meet, "intersection")
    for a, b, what in lines:
        if what != "on grid":
            add(2, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), "midpoint")
    for order, kinds in enumerate((("on wall",), ("nearest",), ("on grid",))):
        for a, b, what in (line for line in lines if line[2] in kinds):
            on, t = _segment_point(a, b, (x, y))
            if math.dist((x, y), on) > reach or not 0 < t < 1:
                continue
            if direction is not None:
                meet = _ray_crossing(start, direction, a, b)
                if meet is not None and math.dist(meet, (x, y)) <= 2 * reach:
                    found.append((3, round(math.dist((x, y), meet), 6), order, tidy(meet),
                                  "intersection"))  # fmt: skip
                    continue
            if start is not None and not ortho:
                foot, u = _segment_point(a, b, start)
                if 0 < u < 1 and math.dist(foot, (x, y)) <= reach and math.dist(foot, start) > 1:
                    found.append((3.5, round(math.dist((x, y), foot), 6), order, tidy(foot),
                                  "perpendicular"))  # fmt: skip
            add(4 + order / 10, _on_line_at_increment(a, b, t), "nearest" if override else what)
    extensions = []
    for a, b, what in lines if extend else ():
        if what == "on grid":
            continue
        for end, other in ((b, a), (a, b)):  # past each end, away from the line
            length = math.dist(a, b)
            if not length:
                continue
            ux, uy = (end[0] - other[0]) / length, (end[1] - other[1]) / length
            past = (x - end[0]) * ux + (y - end[1]) * uy
            off = abs((x - end[0]) * -uy + (y - end[1]) * ux)
            if 0 < past <= EXTENSION_MM and off <= reach:
                extensions.append((end, (ux, uy), off))
    if direction is not None:
        for end, (ux, uy), _ in extensions:
            far = (end[0] + ux * EXTENSION_MM, end[1] + uy * EXTENSION_MM)
            meet = _ray_crossing(start, direction, end, far)
            if meet is not None and math.dist(meet, (x, y)) <= 2 * reach:
                found.append((5, round(math.dist((x, y), meet), 6), 1, tidy(meet), "intersection"))
        length = round(math.hypot(x - start[0], y - start[1]) / GRID_MM) * GRID_MM
        found.append((6, 0.0, 2, tidy((start[0] + length * direction[0],
                                       start[1] + length * direction[1])), label))  # fmt: skip
    for end, (ux, uy), off in extensions:
        past = round(((x - end[0]) * ux + (y - end[1]) * uy) / GRID_MM) * GRID_MM
        found.append((7, round(off, 6), 2, tidy((end[0] + ux * past, end[1] + uy * past)),
                      "extension"))  # fmt: skip
    if override:
        kinds = {"nearest": {"nearest"}, "perpendicular": {"perpendicular"}}.get(
            override, {override}
        )
        found = [f for f in found if f[4] in kinds]
    out, seen = [], set()
    for *_, at, what in sorted(found, key=lambda f: f[:3]):
        if at not in seen:
            seen.add(at)
            out.append((at, what))
    if not override:
        out.append(((round(x / GRID_MM) * GRID_MM, round(y / GRID_MM) * GRID_MM), "increment"))
    return out or [(tidy(point), "")]


def _on_axis(start, direction, at):
    """Whether a point lies on the line through `start` along `direction` (within 1 mm)."""
    return abs((at[0] - start[0]) * direction[1] - (at[1] - start[1]) * direction[0]) <= 1


def snap(point, walls, tolerance_mm, start=None, grids=(), **options):
    """A picked plan point snapped as Revit snaps: the best of snaps(). Returns (point, what
    it snapped to), coordinates to 0.001 mm."""
    return snaps(point, walls, tolerance_mm, start, grids, **options)[0]


def toward(start, cursor, length):
    """Revit's listening dimension: the point `length` from `start` toward `cursor` (where the
    cursor points, angle snap included), to 0.001 mm. ValueError if the cursor is on the start
    or the length isn't positive."""
    span = math.dist(start, cursor)
    if span < 1e-6:
        raise ValueError("Point the way first, then type the length.")
    if not length > 0:
        raise ValueError("Type a length above 0.")
    return tidy(
        (
            start[0] + (cursor[0] - start[0]) * length / span,
            start[1] + (cursor[1] - start[1]) * length / span,
        )
    )


def segment_crossing(a, b):
    """Where two line segments ((x, y), (x, y)) cross, their ends included; None if they are
    parallel or don't reach each other."""
    (ax, ay), (bx, by) = a
    (cx, cy), (dx, dy) = b
    rx, ry, sx, sy = bx - ax, by - ay, dx - cx, dy - cy
    denominator = rx * sy - ry * sx
    if abs(denominator) < 1e-9:
        return None
    t = ((cx - ax) * sy - (cy - ay) * sx) / denominator
    u = ((cx - ax) * ry - (cy - ay) * rx) / denominator
    if not (-1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9):
        return None
    return (ax + t * rx, ay + t * ry)


def along_grid(wall, t):
    """The point at fraction `t` along a wall's centre line, its distance from the wall's start
    rounded to the grid, as Revit's increment snaps along a reference."""
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    length = math.dist((x0, y0), (x1, y1))
    if not length:
        return (x0, y0)
    distance = min(length, max(0.0, round(t * length / GRID_MM) * GRID_MM))
    return (x0 + (x1 - x0) * distance / length, y0 + (y1 - y0) * distance / length)


def tidy(point):
    return (round(point[0], 3) + 0.0, round(point[1], 3) + 0.0)


def angle_snap(start, point):
    """The nearest 15° direction from `start` toward `point`, if within ANGLE_SNAP_DEG:
    ((dx, dy), degrees), else None."""
    dx, dy = point[0] - start[0], point[1] - start[1]
    if not dx and not dy:
        return None
    angle = math.degrees(math.atan2(dy, dx))
    nearest = round(angle / ANGLE_STEP_DEG) * ANGLE_STEP_DEG
    if abs(angle - nearest) > ANGLE_SNAP_DEG:
        return None
    a = math.radians(nearest)
    return (math.cos(a), math.sin(a)), nearest


def crossing(start, direction, wall):
    """Where the ray from `start` along `direction` meets a wall's centre line, or None."""
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    ex, ey = x1 - x0, y1 - y0
    dx, dy = direction
    denominator = dx * ey - dy * ex
    if abs(denominator) < 1e-9:
        return None
    s = ((x0 - start[0]) * ey - (y0 - start[1]) * ex) / denominator
    t = ((x0 - start[0]) * dy - (y0 - start[1]) * dx) / denominator
    if s <= 0 or not 0 <= t <= 1:
        return None
    return (start[0] + s * dx, start[1] + s * dy)


def closest_on_wall(wall, point):
    """The point of a wall's centre line nearest `point`, and where along it (0 to 1)."""
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    dx, dy = x1 - x0, y1 - y0
    length2 = dx * dx + dy * dy
    t = 0.0 if not length2 else ((point[0] - x0) * dx + (point[1] - y0) * dy) / length2
    t = max(0.0, min(1.0, t))
    return (x0 + t * dx, y0 + t * dy), t


def wall(elements, start, end, storey, template=None, height_mm=None):
    """A new wall record from `start` to `end` on a storey, of the template's type."""
    if math.dist(start, end) < 1:
        raise ValueError("A wall needs two different points")
    record = {
        "kind": "wall",
        "id": new_id(elements, "wall"),
        "storey": storey,
        "start": [float(start[0]), float(start[1])],
        "end": [float(end[0]), float(end[1])],
        **type_values(template, "wall"),
    }
    if height_mm is not None:
        record["height_mm"] = float(height_mm)
    record.setdefault("height_mm", DEFAULT_TYPES["wall"]["height_mm"])
    return record


# Revit's Location Line for walls: the line a wall is drawn along. Tetragon's walls have no
# core layer, so Revit's Core Centerline and Core Face options aren't offered.
LOCATION_LINES = (
    ("Wall Centerline", "centerline"),
    ("Finish Face: Exterior", "finish-exterior"),
    ("Finish Face: Interior", "finish-interior"),
)


def located(wall, location):
    """A wall drawn along its `location` line (LOCATION_LINES) with its centre line moved to
    where that puts it: half its thickness in from an exterior face drawn (Tetragon's exterior
    is to the right, from start to end), or out from an interior face."""
    if location == "centerline":
        return wall
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    length = math.dist((x0, y0), (x1, y1))
    half = wall["thickness_mm"] / 2 * (1 if location == "finish-exterior" else -1)
    lx, ly = -(y1 - y0) / length * half, (x1 - x0) / length * half  # toward its left
    return {
        **wall,
        "start": list(tidy((x0 + lx, y0 + ly))),
        "end": list(tidy((x1 + lx, y1 + ly))),
    }


def chain_corner(previous, wall):
    """Two walls drawn one after the other along a face, from the end of one to the start of the
    next: each run to where their centre lines meet, as Revit joins a chain drawn along a
    face. (previous, wall), unchanged if they run straight on."""
    corner = line_crossing(previous, wall)
    if corner is None:
        return previous, wall
    point = [corner[0] + 0.0, corner[1] + 0.0]
    return {**previous, "end": point}, {**wall, "start": point}


def rectangle_walls(elements, a, b, storey, template=None, height_mm=None, location="centerline"):
    """Revit's Wall drawn as a Rectangle: four walls round two opposite corners, anticlockwise
    so their exteriors (Tetragon's: right of start to end) face out, along the Location Line;
    drawn along a face, each runs to where its centre line meets the next's (chain_corner)."""
    corners = rectangle(a, b)[:4]
    area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(corners, corners[1:] + corners[:1],
                                                         strict=True))  # fmt: skip
    if area < 0:
        corners.reverse()
    out = []
    for p, q in zip(corners, corners[1:] + corners[:1], strict=True):
        record = wall([*elements, *out], p, q, storey, template, height_mm)
        record.setdefault("thickness_mm", 300.0)
        out.append(located(record, location))
    if location != "centerline":
        for i in range(4):
            out[i], out[(i + 1) % 4] = chain_corner(out[i], out[(i + 1) % 4])
    return out


def wall_on_line(elements, line, storey, template=None, height_mm=None, location="centerline"):
    """Revit's Wall by Pick Lines: a wall whose Location Line lies on a picked line ((x, y),
    (x, y)): another wall's face or centre line, a jamb or a grid."""
    record = wall(elements, line[0], line[1], storey, template, height_mm)
    record.setdefault("thickness_mm", 300.0)
    return located(record, location)


def outline_from_lines(lines):
    """A sketch's boundary from lines picked round it in order (Revit's Pick Lines): each corner
    where one picked line, taken as long as it needs, meets the next."""
    if len(lines) < 3:
        raise ValueError("Pick at least three lines round it")
    corners = []
    for (a, b), (c, d) in zip(lines, lines[1:] + lines[:1], strict=True):
        meet = line_crossing({"start": a, "end": b}, {"start": c, "end": d})
        if meet is None:
            raise ValueError("Two lines in a row are parallel: pick the lines in order round it")
        corners.append([meet[0], meet[1]])
    return corners


def column(elements, storey, point, template=None, height_mm=None, rotation_deg=0.0):
    """A new architectural column record standing at `point` on `storey`, of the template's
    type (or the default, 300 x 300 mm), its height the template's unless given: Revit's Column
    placed by a click."""
    values = type_values(template, "column")
    record = {
        "kind": "column",
        "id": new_id(elements, "column"),
        "storey": storey,
        **dict(DEFAULT_TYPES["column"], **values),
        "position": [round(float(point[0]), 3), round(float(point[1]), 3)],
    }
    if height_mm is not None:
        record["height_mm"] = float(height_mm)
    if rotation_deg:
        record["rotation_deg"] = float(rotation_deg)
    return record


def railing(elements, storey, points, template=None):
    """A new railing record along `points` (plan, on its level; with a height above it, or 0)
    on `storey`, of the template's type (or the default, 1000 mm): Revit's Railing sketched by
    its path."""
    if len(points) < 2:
        raise ValueError("A railing's path needs two points or more")
    path = [[round(float(x), 3), round(float(y), 3), round(float(z[0]) if z else 0.0, 3)]
            for x, y, *z in points]  # fmt: skip
    return {
        "kind": "railing",
        "id": new_id(elements, "railing"),
        "storey": storey,
        **dict(DEFAULT_TYPES["railing"], **type_values(template, "railing")),
        "path": path,
    }


RAMP_WIDTH_MM = 1200.0
RAMP_MAX_PCT = 25.0  # a sloped floor's steepest (models.SlabSlope); steeper is a stair
RAMP_ADVISED_PCT = 100 / 12  # 1:12, the usual most for a ramp people walk


def ramp(project, storey_id, start, end, width_mm=RAMP_WIDTH_MM, rise_mm=None,
         thickness_mm=200.0, railings=True, template=None):  # fmt: skip
    """Revit's Ramp, by its run (Architecture › Circulation › Ramp): a sloped floor
    (models.SlabSlope) `width_mm` wide from `start` to `end` (the middles of its foot and
    head), rising `rise_mm` (to the level above by default) from the floor at its foot, and,
    with `railings`, a railing along each side following its slope. Returns (records, notes):
    a note where it is steeper than 1:12. Refused, with the reason, steeper than 25 %."""
    from tetragon.floor_slope import rise as slope_rise

    levels = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    index = next((i for i, s in enumerate(levels) if s["id"] == storey_id), None)
    if index is None:
        raise ValueError(f"There is no level {storey_id}")
    if rise_mm is None:
        if index + 1 >= len(levels):
            raise ValueError("A ramp to the level above needs a level above: give its rise")
        rise_mm = levels[index + 1]["elevation_mm"] - levels[index]["elevation_mm"]
    run = math.dist(start[:2], end[:2])
    if run < 600:
        raise ValueError("A ramp runs 600 mm or more")
    if rise_mm <= 0:
        raise ValueError("A ramp rises: give a rise above 0")
    pct = 100 * rise_mm / run
    if pct > RAMP_MAX_PCT:
        raise ValueError(f"A ramp rising {rise_mm:g} over {run:.0f} is {pct:.0f} %: steeper "
                         f"than {RAMP_MAX_PCT:g} % is a stair; lengthen its run")  # fmt: skip
    ux, uy = (end[0] - start[0]) / run, (end[1] - start[1]) / run
    nx, ny = -uy, ux  # to the left of its run
    half = width_mm / 2

    def at(along, across):
        return (start[0] + ux * along + nx * across, start[1] + uy * along + ny * across)

    # Anticlockwise from the foot's right corner: edge 0 is its foot, the slope rises from it.
    outline = [at(0, -half), at(run, -half), at(run, half), at(0, half)]
    outline = [outline[3], outline[0], outline[1], outline[2]]  # foot first: left to right
    outline = [[round(x, 3), round(y, 3)] for x, y in outline]
    elements = project["elements"]
    slab = {"kind": "slab", "id": new_id(elements, "ramp"), "storey": storey_id,
            "name": "Ramp", "material": "Concrete ramp", "outline": outline,
            "thickness_mm": float(thickness_mm), "base_mm": -float(thickness_mm),
            "slope": {"edge": 0, "slope_pct": round(pct, 4)}}  # fmt: skip
    if slope_rise(slab, outline[2]) < 0:  # the ring the other way round: rise from edge 0 up
        slab["outline"] = outline[::-1][-1:] + outline[::-1][:-1]
    records = [slab]
    if railings:
        known = [*elements, slab]
        for across in (half - 50, -(half - 50)):
            path = [(*at(d, across), round(rise_mm * d / run, 3)) for d in (0, run)]
            record = railing(known, storey_id, path, template)
            known.append(record)
            records.append(record)
    notes = []
    if pct > RAMP_ADVISED_PCT + 1e-9:
        notes.append(f"The ramp is {pct:.1f} %, steeper than 1:12 (8.3 %): lengthen it where "
                     "people walk or wheel up it")  # fmt: skip
    return records, notes


RAMP_ARC_STEP_DEG = 7.5  # a curved ramp's outline: a corner on each arc every so many degrees


def curved_ramp(project, storey_id, start, end, centre, clockwise=False,
                width_mm=RAMP_WIDTH_MM, rise_mm=None, thickness_mm=200.0, railings=True,
                template=None):  # fmt: skip
    """Revit's Ramp by a Center-ends Arc run: a ramp `width_mm` wide whose centre line runs on
    the arc about `centre` from `start` to `end` (the middles of its foot and head; as far
    from the centre, anticlockwise unless `clockwise`), rising `rise_mm` (to the level above
    by default) evenly along it. Its floor is warped through its corners' heights
    (models.Slab.vertex_offsets_mm): a corner on each side every RAMP_ARC_STEP_DEG, each its
    share of the rise. With `railings`, a railing along each side follows the arc and the
    rise. Returns (records, notes) as ramp() does: a note steeper than 1:12 along its centre
    line; refused steeper than 25 %."""
    levels = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    index = next((i for i, s in enumerate(levels) if s["id"] == storey_id), None)
    if index is None:
        raise ValueError(f"There is no level {storey_id}")
    if rise_mm is None:
        if index + 1 >= len(levels):
            raise ValueError("A ramp to the level above needs a level above: give its rise")
        rise_mm = levels[index + 1]["elevation_mm"] - levels[index]["elevation_mm"]
    if rise_mm <= 0:
        raise ValueError("A ramp rises: give a rise above 0")
    cx, cy = centre[:2]
    radius = math.dist(start[:2], (cx, cy))
    if abs(math.dist(end[:2], (cx, cy)) - radius) > 10:
        raise ValueError("A curved ramp's foot and head stand as far from its centre: "
                         f"{radius:.0f} and {math.dist(end[:2], (cx, cy)):.0f}")  # fmt: skip
    half = width_mm / 2
    if radius - half < 300:
        raise ValueError(f"A curved ramp {width_mm:g} wide needs a centre-line radius of "
                         f"{half + 300:g} or more")  # fmt: skip
    a0 = math.atan2(start[1] - cy, start[0] - cx)
    a1 = math.atan2(end[1] - cy, end[0] - cx)
    sweep = (a1 - a0) % (2 * math.pi)
    if clockwise:
        sweep -= 2 * math.pi
    if abs(sweep) < math.radians(5) or abs(sweep) > math.radians(355):
        raise ValueError("A curved ramp turns between 5 and 355 degrees: for a straight one, "
                         "leave out its centre")  # fmt: skip
    run = abs(sweep) * radius
    pct = 100 * rise_mm / run
    if pct > RAMP_MAX_PCT:
        raise ValueError(f"A ramp rising {rise_mm:g} over {run:.0f} is {pct:.0f} %: steeper "
                         f"than {RAMP_MAX_PCT:g} % is a stair; lengthen its run")  # fmt: skip
    steps = max(2, math.ceil(math.degrees(abs(sweep)) / RAMP_ARC_STEP_DEG))
    fractions = [i / steps for i in range(steps + 1)]

    def on(r, t):
        angle = a0 + sweep * t
        return [round(cx + r * math.cos(angle), 3), round(cy + r * math.sin(angle), 3)]

    # The outside arc from the foot to the head, then the inside back to the foot.
    outer = radius + half if sweep > 0 else radius - half
    inner = radius - half if sweep > 0 else radius + half
    outline = [on(outer, t) for t in fractions] + [on(inner, t) for t in reversed(fractions)]
    offsets = [round(rise_mm * t, 3) for t in fractions]
    offsets += list(reversed(offsets))
    elements = project["elements"]
    slab = {"kind": "slab", "id": new_id(elements, "ramp"), "storey": storey_id,
            "name": "Ramp", "material": "Concrete ramp", "outline": outline,
            "thickness_mm": float(thickness_mm), "base_mm": -float(thickness_mm),
            "vertex_offsets_mm": offsets}  # fmt: skip
    records = [slab]
    if railings:
        known = [*elements, slab]
        for r in (radius + half - 50, radius - half + 50):
            path = [(*on(r, t), round(rise_mm * t, 3)) for t in fractions]
            record = railing(known, storey_id, path, template)
            known.append(record)
            records.append(record)
    notes = []
    if pct > RAMP_ADVISED_PCT + 1e-9:
        notes.append(f"The ramp is {pct:.1f} % along its centre line, steeper than 1:12 "
                     "(8.3 %): lengthen it where people walk or wheel up it")  # fmt: skip
    if 100 * rise_mm / (abs(sweep) * (radius - half)) > RAMP_MAX_PCT:
        notes.append("Its inside edge is steeper than 25 %: widen its radius")
    return records, notes


RAMP_LANDING_MM = 1500.0  # a landing's length between two flights on a straight run


def _hull(points):
    """The convex hull of plan points, anticlockwise (monotone chain)."""
    pts = sorted(set((round(x, 6), round(y, 6)) for x, y in points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for q in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 1e-9:
            lower.pop()
        lower.append(q)
    for q in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 1e-9:
            upper.pop()
        upper.append(q)
    return lower[:-1] + upper[:-1]


def ramp_run(project, storey_id, points, width_mm=RAMP_WIDTH_MM, rise_mm=None,
             thickness_mm=200.0, railings=True, max_flight_mm=None,
             landing_mm=RAMP_LANDING_MM, template=None):  # fmt: skip
    """Revit's Ramp with landings, by its runs: a ramp `width_mm` wide along the plan path
    `points` (the middle of its foot, each turn, the middle of its head), rising `rise_mm` (to
    the level above by default) evenly over its sloped flights. Each turn is a flat landing,
    the width of the ramp each way past it; with `max_flight_mm` (Revit's Maximum Incline
    Length), a longer straight run is split into equal flights with flat landings
    `landing_mm` long between them. With `railings`, a railing along each side follows the
    flights and landings. Returns (records, notes) as ramp() does; refused, with the reason,
    where a flight is steeper than 25 %."""
    pts = [(float(p[0]), float(p[1])) for p in points]
    pts = [q for i, q in enumerate(pts) if i == 0 or math.dist(q, pts[i - 1]) > 1]
    if len(pts) < 2:
        raise ValueError("A ramp needs its foot and its head: two different points")
    levels = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    index = next((i for i, s in enumerate(levels) if s["id"] == storey_id), None)
    if index is None:
        raise ValueError(f"There is no level {storey_id}")
    if rise_mm is None:
        if index + 1 >= len(levels):
            raise ValueError("A ramp to the level above needs a level above: give its rise")
        rise_mm = levels[index + 1]["elevation_mm"] - levels[index]["elevation_mm"]
    if rise_mm <= 0:
        raise ValueError("A ramp rises: give a rise above 0")
    if max_flight_mm is not None and max_flight_mm < 600:
        raise ValueError("A ramp's flights are at most 600 mm or more long")
    if landing_mm < width_mm / 2 and max_flight_mm is not None:
        raise ValueError("A landing between flights is at least half the ramp's width long")
    half = width_mm / 2
    dirs = []
    for a, b in zip(pts, pts[1:], strict=False):
        length = math.dist(a, b)
        dirs.append(((b[0] - a[0]) / length, (b[1] - a[1]) / length))
    for u1, u2 in zip(dirs, dirs[1:], strict=False):
        if u1[0] * u2[0] + u1[1] * u2[1] < -0.999:
            raise ValueError("A ramp can't turn straight back on itself: draw the landing "
                             "across, a ramp's width")  # fmt: skip
    # Each segment's sloped part: from half the width past a turn to half the width before
    # the next, split into flights by max_flight_mm; the rest is landing.
    pieces = []  # ("flight", a, b, u) or ("landing", polygon)
    for i, ((a, b), u) in enumerate(zip(zip(pts, pts[1:], strict=False), dirs, strict=True)):
        start_cut = half if i > 0 else 0.0
        end_cut = half if i < len(dirs) - 1 else 0.0
        length = math.dist(a, b) - start_cut - end_cut
        if length > 1:
            count = 1
            if max_flight_mm is not None and length > max_flight_mm:
                count = math.ceil((length + landing_mm) / (max_flight_mm + landing_mm))
            flight = (length - (count - 1) * landing_mm) / count
            if flight < 300:
                raise ValueError("The run is too short for its landings: lengthen it or "
                                 "raise the maximum flight")  # fmt: skip
            d = start_cut
            for k in range(count):
                fa = (a[0] + u[0] * d, a[1] + u[1] * d)
                fb = (a[0] + u[0] * (d + flight), a[1] + u[1] * (d + flight))
                pieces.append(("flight", fa, fb, u))
                d += flight
                if k < count - 1:
                    la = (a[0] + u[0] * d, a[1] + u[1] * d)
                    lb = (a[0] + u[0] * (d + landing_mm), a[1] + u[1] * (d + landing_mm))
                    n = (-u[1], u[0])
                    pieces.append(("landing", [
                        (la[0] - n[0] * half, la[1] - n[1] * half),
                        (lb[0] - n[0] * half, lb[1] - n[1] * half),
                        (lb[0] + n[0] * half, lb[1] + n[1] * half),
                        (la[0] + n[0] * half, la[1] + n[1] * half),
                    ], None))  # fmt: skip
                    d += landing_mm
        if i < len(dirs) - 1:  # the turn at b: a landing over it
            u2 = dirs[i + 1]
            n1, n2 = (-u[1], u[0]), (-u2[1], u2[0])
            e = (b[0] - u[0] * half, b[1] - u[1] * half)
            s2 = (b[0] + u2[0] * half, b[1] + u2[1] * half)
            corners = [(e[0] + n1[0] * half, e[1] + n1[1] * half),
                       (e[0] - n1[0] * half, e[1] - n1[1] * half),
                       (s2[0] + n2[0] * half, s2[1] + n2[1] * half),
                       (s2[0] - n2[0] * half, s2[1] - n2[1] * half)]  # fmt: skip
            left = u[0] * u2[1] - u[1] * u2[0] > 0
            side = -1 if left else 1  # the outside of the turn: right of a left turn
            o1 = (b[0] + side * n1[0] * half, b[1] + side * n1[1] * half)
            o2 = (b[0] + side * n2[0] * half, b[1] + side * n2[1] * half)
            denom = u[0] * u2[1] - u[1] * u2[0]
            outer = None
            if abs(denom) > 1e-9:  # the outer edges' meeting, the landing's outer corner
                t = ((o2[0] - o1[0]) * u2[1] - (o2[1] - o1[1]) * u2[0]) / denom
                outer = (o1[0] + u[0] * t, o1[1] + u[1] * t)
                corners.append(outer)
            pieces.append(("landing", _hull(corners), (b, side, outer)))
    flights = [p for p in pieces if p[0] == "flight"]
    sloped = sum(math.dist(p[1], p[2]) for p in flights)
    if sloped < 600:
        raise ValueError("A ramp's flights run 600 mm or more in all")
    pct = 100 * rise_mm / sloped
    if pct > RAMP_MAX_PCT:
        raise ValueError(f"A ramp rising {rise_mm:g} over {sloped:.0f} of flights is {pct:.0f} "
                         f"%: steeper than {RAMP_MAX_PCT:g} % is a stair; lengthen its run")  # fmt: skip
    elements = project["elements"]
    known, records, z = list(elements), [], 0.0
    sides = {1: [], -1: []}  # left (+1) and right (-1) railing points, with their heights
    inset = half - 50
    for piece in pieces:
        if piece[0] == "flight":
            _, a, b, u = piece
            n = (-u[1], u[0])
            run = math.dist(a, b)
            rise = rise_mm * run / sloped
            outline = [[round(a[0] + n[0] * half, 3), round(a[1] + n[1] * half, 3)],
                       [round(a[0] - n[0] * half, 3), round(a[1] - n[1] * half, 3)],
                       [round(b[0] - n[0] * half, 3), round(b[1] - n[1] * half, 3)],
                       [round(b[0] + n[0] * half, 3), round(b[1] + n[1] * half, 3)]]  # fmt: skip
            slab = {"kind": "slab", "id": new_id(known, "ramp"), "storey": storey_id,
                    "name": "Ramp", "material": "Concrete ramp", "outline": outline,
                    "thickness_mm": float(thickness_mm),
                    "base_mm": round(z - float(thickness_mm), 3),
                    "slope": {"edge": 0, "slope_pct": round(pct, 4)}}  # fmt: skip
            # Its outline runs foot first, anticlockwise: edge 0 is the foot, rising away.
            known.append(slab)
            records.append(slab)
            for sign in (1, -1):
                sides[sign] += [((a[0] + sign * n[0] * inset, a[1] + sign * n[1] * inset), z),
                                ((b[0] + sign * n[0] * inset, b[1] + sign * n[1] * inset),
                                 z + rise)]  # fmt: skip
            z += rise
        else:
            _, polygon, turn = piece
            ring = [[round(x, 3), round(y, 3)] for x, y in polygon]
            slab = {"kind": "slab", "id": new_id(known, "ramp_landing"), "storey": storey_id,
                    "name": "Ramp landing", "material": "Concrete ramp", "outline": ring,
                    "thickness_mm": float(thickness_mm),
                    "base_mm": round(z - float(thickness_mm), 3)}  # fmt: skip
            known.append(slab)
            records.append(slab)
            if turn is not None and turn[2] is not None:
                # The outside railing rounds the landing's outer corner, inset as its sides.
                b, side, corner = turn
                toward = math.dist(corner, b) or 1.0
                shrink = (toward - 50 * toward / half) / toward
                inner = (b[0] + (corner[0] - b[0]) * shrink, b[1] + (corner[1] - b[1]) * shrink)
                sides[side].append((inner, z))
    if railings:
        for sign in (1, -1):
            path, last = [], None
            for (x, y), h in sides[sign]:
                if last is None or math.dist((x, y), last) > 1:
                    path.append((x, y, round(h, 3)))
                    last = (x, y)
            if len(path) >= 2:
                record = railing(known, storey_id, path, template)
                known.append(record)
                records.append(record)
    notes = []
    if pct > RAMP_ADVISED_PCT + 1e-9:
        notes.append(f"The ramp is {pct:.1f} %, steeper than 1:12 (8.3 %): lengthen it where "
                     "people walk or wheel up it")  # fmt: skip
    return records, notes


# Paint's materials, as the Options Bar offers them, and the colour each shows unless given one.
PAINT_COLOURS = {
    "Painted render": "#d8d0bf",
    "White render": "#f0ede5",
    "Red brick slips": "#9a4a35",
    "Dark grey paint": "#4b4e51",
    "Timber cladding": "#8a6440",
    "Zinc cladding": "#7d8286",
}
PAINT_MATERIALS = tuple(PAINT_COLOURS)


def painted(project, wall_id, face="exterior", material="Painted render", display_color=None,
            region_mm=None, outline_mm=None):  # fmt: skip
    """Revit's Paint (and Split Face: on a wall with `region_mm`, on a floor, roof or ceiling
    with a plan `outline_mm`): a new paint record (models.Paint) on one face of a wall
    (exterior, interior), floor or roof (top, bottom) or ceiling (bottom), in a material and an
    optional display colour (#rrggbb). Refused, with the reason, where it doesn't fit."""
    from pydantic import ValidationError

    from tetragon.models import Paint, Project

    wall = next((e for e in project["elements"] if e["id"] == wall_id), None)
    if wall is None or wall["kind"] not in ("wall", "slab", "roof", "ceiling"):
        raise ValueError(f"There is no wall, floor, roof or ceiling {wall_id}")
    record = {"kind": "paint", "id": new_id(project["elements"], "paint"), "storey": wall["storey"],
              "host": wall_id, "face": face, "material": str(material).strip() or "Painted render"}  # fmt: skip
    colour = display_color or PAINT_COLOURS.get(record["material"])
    if colour:
        record["display_color"] = colour
    if region_mm is not None:
        record["region_mm"] = [round(float(v), 1) for v in region_mm]
    if outline_mm is not None:
        record["outline_mm"] = [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in outline_mm]
    try:
        Paint.model_validate(record)
        Project.model_validate({**project, "elements": [*project["elements"], record]})
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def void_cuts(project, void):
    """Revit's Cut Geometry for an in-place void (models.Form.void): the records of the
    elements on its level it cuts, each with the void added to its trim_by: the joinable ones
    (model_joins.JOINABLE) whose plan extent its outline's overlaps and whose height range its
    own does. No element cuts itself, and a void cuts no void."""
    from tetragon.model_joins import JOINABLE
    from tetragon.query import plan_extent

    by_id = {e["id"]: e for e in project["elements"]}
    xs = [p[0] for p in void["outline"]]
    ys = [p[1] for p in void["outline"]]
    low, high = void["base_mm"], void["base_mm"] + void["height_mm"]
    out = []
    for element in project["elements"]:
        if (element["kind"] not in JOINABLE or element["id"] == void["id"]
                or element.get("storey") != void["storey"] or element.get("void")):  # fmt: skip
            continue
        box = plan_extent(element, by_id)  # a wall's faces, a roof's footprint, ...
        if box is None:
            continue
        if box[2] < min(xs) or box[0] > max(xs) or box[3] < min(ys) or box[1] > max(ys):
            continue
        kind = element["kind"]
        if kind == "slab":  # from its underside at base_mm up its thickness
            base = element.get("base_mm", 0)
            top = base + element.get("thickness_mm", 200)
        elif kind == "ceiling":  # its underside at height_mm, its board above
            base = element.get("height_mm", 2600)
            top = base + element.get("thickness_mm", 20)
        elif kind in ("wall", "column", "form"):
            base = element.get("base_mm", 0)
            top = base + element.get("height_mm", 1e9)
        else:  # roofs, sweeps, balconies, stairs: their heights are their own to work out
            base, top = -1e9, 1e9
        if top < low or base > high:
            continue
        if void["id"] in element.get("trim_by", []):
            continue
        out.append({**element, "trim_by": [*element.get("trim_by", []), void["id"]]})
    return out


def in_place_blend(project, storey_id, outline, top_outline, height_mm=1000.0, base_mm=0.0,
                   material="Concrete", void=False, mass=False):  # fmt: skip
    """Revit's Model In-Place, a Blend: the base `outline` lofted up `height_mm` to
    `top_outline` (as many corners), from `base_mm` above `storey_id`'s level (in_place_form's
    record, shape "blend"). Refused, with the reason, where it doesn't fit."""
    from pydantic import ValidationError

    from tetragon.models import Form

    record = in_place_form(project, storey_id, outline, height_mm, base_mm, material, void, mass)
    top = [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in top_outline]
    if len(top) > 3 and top[0] == top[-1]:
        top = top[:-1]
    record.update(shape="blend", top_outline=top)
    try:
        Form.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


REVOLVE_PROFILES = ("dome", "cone", "cylinder")


def revolve_profile(kind, radius_mm, height_mm, steps=6):
    """A Revolve's profile ([radius, height] from its axis and base, anticlockwise) for a click
    of its radius in plan: a "dome" (a quarter ellipse, `steps` arcs, as wide as the radius
    and as high as the height), a "cone" or a "cylinder"."""
    if radius_mm <= 0 or height_mm <= 0:
        raise ValueError("A revolve reaches out from its axis and up from its base")
    r, h = float(radius_mm), float(height_mm)
    if kind == "cone":
        return [[0.0, 0.0], [r, 0.0], [0.0, h]]
    if kind == "cylinder":
        return [[0.0, 0.0], [r, 0.0], [r, h], [0.0, h]]
    if kind != "dome":
        raise ValueError(f"A revolve's profile is one of {', '.join(REVOLVE_PROFILES)}")
    arc = [[round(r * math.cos(math.pi / 2 * i / steps), 1),
            round(h * math.sin(math.pi / 2 * i / steps), 1)] for i in range(steps + 1)]  # fmt: skip
    return [[0.0, 0.0], *arc[:-1], [0.0, h]]


def section_revolve(drawing, level_mm, axis_u, points):
    """A Revolve sketched in a section or elevation, as Revit sketches one on a work plane: its
    vertical axis at `axis_u` across the view, its profile `points` ((u, v) in the view's frame,
    v the height) on one side of it. (the axis in plan, on the view's plane at its position;
    the profile as [radius, height above `level_mm`]). Refused, with the reason, where the
    profile crosses its axis."""
    from tetragon.detailing import view_frame

    if len(points) < 3:
        raise ValueError("A revolve's profile needs three points or more")
    sides = {math.copysign(1.0, u - axis_u) for u, _ in points if abs(u - axis_u) > 1}
    if len(sides) > 1:
        raise ValueError("A revolve's profile lies on one side of its axis")
    profile = [[round(abs(u - axis_u), 1), round(v - level_mm, 1)] for u, v in points]
    x, y, _ = view_frame(drawing)[1]((axis_u, level_mm), float(drawing.get("position_mm", 0)))
    return (round(x, 1), round(y, 1)), profile


def in_place_revolution(project, storey_id, axis, profile, base_mm=0.0, material="Concrete",
                        void=False, mass=False):  # fmt: skip
    """Revit's Model In-Place, a Revolve: `profile` ([radius, height] mm from the axis and
    `base_mm`) turned a full turn about the vertical axis at `axis` (plan mm) on `storey_id`;
    its outline the square round its widest radius, its height its profile's highest point.
    Refused, with the reason, where it doesn't fit."""
    from pydantic import ValidationError

    from tetragon.models import Form

    points = [[round(float(r), 1), round(float(h), 1)] for r, h in profile]
    if len(points) > 3 and points[0] == points[-1]:
        points = points[:-1]
    if not points or max(r for r, _ in points) <= 0 or max(h for _, h in points) <= 0:
        raise ValueError("A revolution's profile reaches out from its axis and up from its base")
    reach = max(r for r, _ in points)
    ax, ay = round(float(axis[0]), 1), round(float(axis[1]), 1)
    square = [(ax - reach, ay - reach), (ax + reach, ay - reach), (ax + reach, ay + reach),
              (ax - reach, ay + reach)]  # fmt: skip
    record = in_place_form(project, storey_id, square, max(h for _, h in points), base_mm,
                           material, void, mass)  # fmt: skip
    record.update(shape="revolution", profile=points, axis=[ax, ay])
    try:
        Form.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def in_place_form(project, storey_id, outline, height_mm=1000.0, base_mm=0.0,
                  material="Concrete", void=False, mass=False):  # fmt: skip
    """Revit's Model In-Place, an Extrusion: a new form record (models.Form) on `storey_id`,
    its plan `outline` (model mm; a last point on the first is dropped) extruded from
    `base_mm` above the level up `height_mm`; with `void`, a void form that cuts what it meets
    (void_cuts); with `mass`, Revit's In-Place Mass, to model by face (curtain_system_by_face).
    Refused, with the reason, where it doesn't fit."""
    from pydantic import ValidationError

    from tetragon.models import Form

    if storey_id not in {s["id"] for s in project["storeys"]}:
        raise ValueError(f"There is no level {storey_id}")
    ring = [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in outline]
    if len(ring) > 3 and ring[0] == ring[-1]:
        ring = ring[:-1]
    record = {"kind": "form", "id": new_id(project["elements"], "form"), "storey": storey_id,
              "name": "Model In-Place", "material": str(material).strip() or "Concrete",
              "outline": ring, "base_mm": round(float(base_mm), 1),
              "height_mm": round(float(height_mm), 1)}  # fmt: skip
    if void:
        record.update(name="Model In-Place void", void=True)
    if mass:
        record.update(name="In-Place Mass", mass=True)
    try:
        Form.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def curtain_system_by_face(project, form_id, faces, u_spacing_mm=1500.0, v_spacing_mm=1500.0,
                           mullion_width_mm=60.0, panel_mm=24.0, depth_mm=150.0):  # fmt: skip
    """Revit's Curtain System by Face: a new curtain system record (models.CurtainSystem) on
    `faces` of the in-place form `form_id` ("side:N", "top"; tetragon.curtain_system), on the
    form's level. Refused, with the reason, where it doesn't fit: no such form, a void, a
    revolution, a face it hasn't or one that isn't flat."""
    from pydantic import ValidationError

    from tetragon.curtain_system import face
    from tetragon.models import CurtainSystem

    form = next((e for e in project["elements"] if e["id"] == form_id), None)
    if form is None or form["kind"] != "form":
        raise ValueError(f"{form_id} is no in-place form: a curtain system lies on a form's faces")
    if form.get("void"):
        raise ValueError(f"{form_id} is a void: it has no faces to see")
    faces = list(dict.fromkeys(str(f) for f in faces))
    if faces == ["round"]:  # a revolution's whole upright curved side: every facet of it
        from tetragon.curtain_system import face_keys

        faces = [k for k in face_keys(form) if k.startswith("round:")]
    for key in faces:
        face(form, key, 0.0)
    record = {"kind": "curtain_system", "id": new_id(project["elements"], "curtain_system"),
              "storey": form["storey"], "name": "Curtain System", "host": form_id,
              "faces": faces, "depth_mm": round(float(depth_mm), 1),
              "grid": {"u_spacing_mm": round(float(u_spacing_mm), 1),
                       "v_spacing_mm": round(float(v_spacing_mm), 1),
                       "mullion_width_mm": round(float(mullion_width_mm), 1),
                       "panel_mm": round(float(panel_mm), 1)}}  # fmt: skip
    try:
        CurtainSystem.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def _mass(project, form_id):
    """The in-place form or mass `form_id`, to model by its faces."""
    form = next((e for e in project["elements"] if e["id"] == form_id), None)
    if form is None or form["kind"] != "form":
        raise ValueError(f"{form_id} is no in-place form or mass")
    if form.get("void"):
        raise ValueError(f"{form_id} is a void: it has no faces to model by")
    return form


def walls_by_face(project, form_id, faces, template=None, location="finish-exterior"):
    """Revit's Wall by Face (Massing & Site › Model by Face › Wall): a wall of the template's
    type on each upright side face of a form or mass ("side:N", tetragon.curtain_system), from
    its base up its height, its Location Line on the face (its exterior finish, by default),
    facing out. Walls on neighbouring faces run to where they meet, as a chain drawn along
    them does. `template` may be a list, one for each face. Each records its face (by_face), so
    Update to Face (updated_to_face) makes it again from the form as it is then."""
    from tetragon.curtain_system import face

    form = _mass(project, form_id)
    if form.get("shape") == "revolution":
        return _round_walls(project, form, faces, template, location)
    keys = list(dict.fromkeys(str(f) for f in faces))
    if not keys or any(not k.startswith("side:") for k in keys):
        raise ValueError("Walls go on a form's sides (side:N), not on its top")
    elevation = next(s["elevation_mm"] for s in project["storeys"] if s["id"] == form["storey"])
    templates = template if isinstance(template, list) else [template] * len(keys)
    if len(templates) != len(keys):
        raise ValueError("One wall type for each face")
    out = []
    for key, template in zip(keys, templates, strict=True):
        f = face(form, key, elevation)
        if abs(f["normal"][2]) > 1e-6:
            raise ValueError(f"{form_id}'s {key} leans: a wall stands on an upright face")
        # The face's ring runs along its base first, anticlockwise seen from outside: a wall
        # from there to there has its exterior (to its right) outward.
        a, b = f["points"][0][:2], f["points"][1][:2]
        record = wall([*project["elements"], *out], a, b, form["storey"], template,
                      form["height_mm"])  # fmt: skip
        record.setdefault("thickness_mm", 300.0)
        record["base_mm"] = float(form.get("base_mm", 0))
        record["by_face"] = {"form": form_id, "face": key, "location": location}
        out.append(located(record, location))
    if location != "centerline":
        count = len(form["outline"])
        index = {int(k.split(":")[1]): i for i, k in enumerate(keys)}
        for n, i in index.items():
            # Neighbours round the outline: the next edge's wall, whichever way it runs.
            m = (n + 1) % count if _area(form["outline"]) > 0 else (n - 1) % count
            if m in index and m != n:
                out[i], out[index[m]] = chain_corner(out[i], out[index[m]])
    return out


def _round_band(form):
    """A revolution's upright curved side (curtain_system.round_band), or a ValueError."""
    from tetragon.curtain_system import round_band

    band = round_band(form)
    if band is None:
        raise ValueError(f"{form['id']} has no upright curved side at its widest: its profile "
                         "doesn't stand straight up there")  # fmt: skip
    return band


def _round_walls(project, form, faces, template, location):
    """Walls by face on a revolution's upright curved side (_round_band), Revit's Wall by Face
    on a cylinder: two curved walls, each a half circle ("round:0" north of the axis, "round:1"
    south; "round" both), running anticlockwise so their exteriors face out, their Location
    Line on the face. They join where they meet, as curved walls sharing ends do."""
    keys = list(dict.fromkeys(str(f) for f in faces))
    if keys == ["round"]:
        keys = ["round:0", "round:1"]
    if not keys or any(k not in ("round:0", "round:1") for k in keys):
        raise ValueError(f"{form['id']} is a revolution: walls go on its curved side "
                         "(round, or its halves round:0 and round:1)")  # fmt: skip
    radius, low, high = _round_band(form)
    templates = template if isinstance(template, list) else [template] * len(keys)
    if len(templates) != len(keys):
        raise ValueError("One wall type for each face")
    cx, cy = (float(v) for v in form["axis"])
    out = []
    for key, template in zip(keys, templates, strict=True):
        record = wall([*project["elements"], *out], (cx, cy), (cx + 1000, cy), form["storey"],
                      template, high - low)  # fmt: skip
        record.setdefault("thickness_mm", 300.0)
        half = record["thickness_mm"] / 2
        centre = {"finish-exterior": radius - half, "finish-interior": radius + half,
                  "centerline": radius}.get(location)  # fmt: skip
        if centre is None:
            raise ValueError(f"No Location Line {location} for a wall on a curved side")
        if centre <= half:
            raise ValueError(f"{form['id']}'s curved side is too tight for a "
                             f"{record['thickness_mm']:g} mm wall")  # fmt: skip
        east, west = [round(cx + centre, 1), round(cy, 1)], [round(cx - centre, 1), round(cy, 1)]
        start, end = (east, west) if key == "round:0" else (west, east)
        # A half circle: its sagitta half its chord, as the rounded ends make it.
        record.update(start=start, end=end, arc_mm=-(east[0] - west[0]) / 2,
                      base_mm=float(form.get("base_mm", 0)) + low,
                      by_face={"form": form["id"], "face": key, "location": location})  # fmt: skip
        out.append(record)
    return out


def _area(ring):
    return sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1],
                                                         strict=True)) / 2  # fmt: skip


def _frustum(form):
    """A blend whose sides are planes (each top edge parallel to its base edge): (its base
    outline anticlockwise, each side's inset in order); else a ValueError."""
    if form.get("shape") != "blend":
        raise ValueError(f"{form['id']}'s sides stand upright: a roof on sloped faces needs a "
                         "blend narrowing to its top")  # fmt: skip
    base = [tuple(map(float, p)) for p in form["outline"]]
    top = [tuple(map(float, p)) for p in form["top_outline"]]
    if _area(base) < 0:
        base, top = base[::-1], top[::-1]
    insets = []
    for i in range(len(base)):
        (ax, ay), (bx, by) = base[i], base[(i + 1) % len(base)]
        (cx, cy), (dx, dy) = top[i], top[(i + 1) % len(top)]
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        run = math.hypot(dx - cx, dy - cy)
        if run < 1 or abs(ux * (dy - cy) - uy * (dx - cx)) / run > 0.002:
            raise ValueError(f"{form['id']}'s side {i} twists: a roof on its sides needs each "
                             "top edge parallel to its base edge")  # fmt: skip
        # Inward is to the left of an anticlockwise edge.
        insets.append(-uy * (cx - ax) + ux * (cy - ay))
    if min(insets) < 100:
        raise ValueError(f"{form['id']}'s sides rise too steeply (set in "
                         f"{', '.join(f'{d:.0f}' for d in insets)} mm): a roof on them needs "
                         "each set in 100 mm or more")  # fmt: skip
    return [[round(x, 3), round(y, 3)] for x, y in base], insets


def _stepped_in(outline, distances):
    """An anticlockwise outline with each edge moved in by its own distance, its corners where
    the moved edges meet."""
    n = len(outline)
    lines = []
    for i in range(n):
        (ax, ay), (bx, by) = outline[i], outline[(i + 1) % n]
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        nx, ny = -uy, ux  # inward: left of an anticlockwise edge
        d = distances[i]
        lines.append(((ax + nx * d, ay + ny * d), (ux, uy)))
    out = []
    for i in range(n):
        (px, py), (ux, uy) = lines[i - 1]
        (qx, qy), (vx, vy) = lines[i]
        cross = ux * vy - uy * vx
        if abs(cross) < 1e-9:  # straight on: the moved edge's own start
            out.append([round(qx, 3), round(qy, 3)])
            continue
        s = ((qx - px) * vy - (qy - py) * vx) / cross
        out.append([round(px + ux * s, 3), round(py + uy * s, 3)])
    return out


REVOLUTION_CHORD_MM = 25.0  # a roof on a revolution: its facets this far off the face at most


def _revolution_tiers(form, thickness):
    """Outline roofs `thickness` thick on a revolution's top, their undersides on the face: one
    per tier of it, the tiers parted where it steps straight up (a lantern on a dome).

    The top is the profile's chain from its widest point (the highest there) in to the axis.
    It must rise steadily inward, or step straight or steeply up: no overhang or dip. Where it
    rises at 80° or more (a dome's foot, a lantern's drum), no roof follows it: the tier below
    ends there and the next starts above it. Each segment of a
    tier is a slope of its roof's profile, raised by the thickness square to it; the knees are
    where the raised lines meet, and the roof keeps rising at the last slope to its apex. Its
    outline is a polygon round the axis whose sides touch the tier's foot circle, with as many
    sides (a multiple of 4, 16 to 64) as keep its corners within REVOLUTION_CHORD_MM of the
    circle. A tier with one above it has an opening, the same polygon round the step's circle,
    so the step (a lantern's drum) stands through it. Every facet's middle lies on the face; out
    at its hips it stands as much over it at most. Returns a list of (outline, eave height over
    the form's base, profile knees, pitch_deg, opening or None), the lowest tier first."""
    points = [(float(r), float(h)) for r, h in form["profile"]]
    if _area(points) < 0:
        points.reverse()  # anticlockwise in (radius, height): onward from the widest point is up
    n = len(points)
    reach = max(r for r, _ in points)
    start = max((i for i in range(n) if points[i][0] == reach), key=lambda i: points[i][1])
    refusal = (f"{form['id']}'s top must rise in to its axis, steadily or in upright steps "
               "(no overhang or dip), for a roof on it")  # fmt: skip
    steep = math.tan(math.radians(80))
    chains, chain, i = [], [points[start]], start
    while chain[-1][0] > 0:
        i = (i + 1) % n
        r, h = points[i]
        if i == start or r > chain[-1][0] or h <= chain[-1][1] and r == chain[-1][0]:
            raise ValueError(refusal)
        # An upright step, or a stretch at 80° or more (a roof slopes under 80°): the next tier
        # starts on top of it, the stretch the form's own face between them.
        if h - chain[-1][1] >= steep * (chain[-1][0] - r):
            if len(chain) == 1:
                chain[0] = (r, h)  # straight on up
            else:
                chains.append(chain)
                chain = [(r, h)]
            continue
        if h < chain[-1][1]:
            raise ValueError(refusal)
        if len(chain) > 1:
            (r0, h0), (r1, h1) = chain[-2], chain[-1]
            if abs((h1 - h0) * (r1 - r) - (h - h1) * (r0 - r1)) < 1e-6 * (r0 - r) ** 2:
                chain.pop()  # straight on: one slope
        chain.append((r, h))
    spire = len(chain) == 1  # it rose steeply to its apex: the spire through the top hole
    if not spire:
        chains.append(chain)
    if not chains:
        raise ValueError(f"{form['id']}'s top rises at 80° or more all the way to its axis: a "
                         "roof slopes under 80°")  # fmt: skip
    tiers = []
    for index, chain in enumerate(chains):
        if len(chain) - 1 > 11:
            raise ValueError(f"{form['id']}'s top has {len(chain) - 1} slopes in a tier: a roof "
                             "on it takes 11 at most")  # fmt: skip
        foot_r, foot_h = chain[0]
        # The underside: run in from the foot, height over it.
        runs = [foot_r - r for r, _ in chain]
        rises = [h - foot_h for _, h in chain]
        slopes = [(z1 - z0) / (t1 - t0)
                  for t0, t1, z0, z1 in zip(runs, runs[1:], rises, rises[1:], strict=False)]  # fmt: skip
        # The top: each slope's line raised by the thickness over cos(slope), met in turn.
        lines = [(t, z + thickness * math.hypot(1, s), s)
                 for t, z, s in zip(runs, rises, slopes, strict=False)]  # fmt: skip
        lift = lines[0][1]
        knees = []
        for (ta, za, sa), (tb, zb, sb) in zip(lines, lines[1:], strict=False):
            t = (zb - za + sa * ta - sb * tb) / (sa - sb)
            if t - (knees[-1][0] if knees else 0.0) < 100:
                raise ValueError(f"{form['id']}'s top bends too tightly for a roof "
                                 f"{thickness:g} mm thick: its slopes need 100 mm or more "
                                 "between bends")  # fmt: skip
            knees.append((t, za + sa * (t - ta) - lift))
        sides = 16
        while sides < 64 and foot_r * (1 / math.cos(math.pi / sides) - 1) > REVOLUTION_CHORD_MM:
            sides += 4

        def polygon(radius, sides=sides):
            ax, ay = form["axis"]
            corner = radius / math.cos(math.pi / sides)
            return [[round(ax + corner * math.cos((2 * k + 1) * math.pi / sides), 3),
                     round(ay + corner * math.sin((2 * k + 1) * math.pi / sides), 3)]
                    for k in range(sides)]  # fmt: skip

        step = chain[-1][0] if index + 1 < len(chains) or spire else 0.0
        profile = [[round(t, 3), round(z, 3)] for t, z in knees]
        tiers.append((polygon(foot_r), foot_h + lift, profile,
                      round(math.degrees(math.atan(slopes[-1])), 4),
                      polygon(step) if step > 0 else None))  # fmt: skip
    return tiers


def roof_by_face(project, form_id, template=None, faces=None, tier=0):
    """Revit's Roof by Face (Massing & Site › Model by Face › Roof) on a form's or mass's top:
    a flat roof of the template's type (its thickness and material) over the top's outline,
    its underside on the face, no overhang (a flat face makes a flat roof). On a blend's sloped
    sides (`faces` all its "side:N"), each its own slope: a roof over its base outline
    rising along them to its top and flat there (a knee, then pitch 0), its underside on the
    faces. On a revolution's curved top, a dome or a cone: facets round its axis, their middles
    on the face, the profile's knees following its curve (_revolution_tiers); where the top
    steps straight up (a lantern on a dome), `tier` picks the roof: 0 the lowest, with an
    opening for the step, as its first. It records its form (by_face, with its tier above 0,
    and step where its first opening is the step's): Update to Face (updated_to_face) remakes
    it. roofs_by_face makes every tier's."""
    from tetragon.curtain_system import face, face_keys

    form = _mass(project, form_id)
    curved = form.get("shape") == "revolution"
    sides = [] if curved else sorted(k for k in face_keys(form) if k != "top")
    wanted = sorted(set(faces or ["top"]))
    if wanted not in (["top"], sides):
        raise ValueError(f"A roof by face lies on {form_id}'s top, or on all its sides together")
    sloped = wanted != ["top"]
    if sloped:
        outline, insets = _frustum(form)
    elif curved:
        outline = [[0.0, 0.0]]  # made below, once the roof's thickness is known
    else:
        top = face(form, "top", 0.0)  # anticlockwise from above, at the form's top
        outline = [[round(p[0], 3), round(p[1], 3)] for p in top["points"]]
    values = type_values(template, "roof")
    for key in ("roof_type", "profile", "rafter_cut", "gable_edges", "fascia_depth_mm",
                "openings", "outline"):  # fmt: skip
        values.pop(key, None)
    thickness = float(values.get("thickness_mm", 200))
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    record = {
        **values,
        "kind": "roof",
        "id": new_id(project["elements"], "roof"),
        "storey": form["storey"],
        "roof_type": "outline",
        "origin": [0.0, 0.0],
        "rotation_deg": 0.0,
        "outline": outline,
        "pitch_deg": 0.0,
        "thickness_mm": thickness,
        "length_mm": round(max(xs) - min(xs), 3),
        "width_mm": round(max(ys) - min(ys), 3),
        "eaves_mm": round(form.get("base_mm", 0) + form["height_mm"] + thickness, 3),
        "overhang_mm": 0.0,
        "by_face": {"form": form_id, "face": "top"},
    }
    if sloped:
        # The faces offset by its thickness: its top at the outline a thickness square to the
        # slope above the faces' foot, rising with them to where the top face offset by the
        # thickness is, flat on from there (its underside on the top face).
        height = float(form["height_mm"])
        tans = [height / d for d in insets]
        lifts = [thickness * math.hypot(1, t) for t in tans]
        lift = max(lifts)
        if max(insets) - min(insets) > 1.0:
            # Sides sloping differently: each edge its own pitch, the outline stepped in where
            # a gentler side's thickness lifts less, so every underside lies on its face.
            record["outline"] = outline = _stepped_in(
                outline, [(lift - h) / t for h, t in zip(lifts, tans, strict=True)]
            )
            xs, ys = [p[0] for p in outline], [p[1] for p in outline]
            record.update(length_mm=round(max(xs) - min(xs), 3),
                          width_mm=round(max(ys) - min(ys), 3),
                          edge_pitches_deg=[round(math.degrees(math.atan(t)), 4) for t in tans])  # fmt: skip
        first = max(tans)  # the profile's first slope: the steepest side's (its weight 1)
        rise = height + thickness - lift
        record.update(profile=[[round(rise / first, 3), round(rise, 3)]],
                      eaves_mm=round(form.get("base_mm", 0) + lift, 3),
                      by_face={"form": form_id, "sloped": True})  # fmt: skip
    elif curved:
        # A revolution's top: facets round its axis, the profile's knees following its curve.
        tiers = _revolution_tiers(form, thickness)
        if not 0 <= tier < len(tiers):
            raise ValueError(f"{form_id}'s top has {len(tiers)} tier(s), no tier {tier + 1}")
        outline, eave, profile, pitch, step = tiers[tier]
        xs, ys = [p[0] for p in outline], [p[1] for p in outline]
        record.update(outline=outline, profile=profile, pitch_deg=pitch,
                      length_mm=round(max(xs) - min(xs), 3), width_mm=round(max(ys) - min(ys), 3),
                      eaves_mm=round(form.get("base_mm", 0) + eave, 3))  # fmt: skip
        if tier:
            record["by_face"]["tier"] = tier
        if step:
            record["openings"] = [{"outline": step, "cut": "vertical"}]
            record["by_face"]["step"] = True
    return record


def roofs_by_face(project, form_id, template=None, faces=None):
    """roof_by_face's roofs: one, or on a revolution's top that steps straight up, one per
    tier, the lowest first, each with an id of its own."""
    form = _mass(project, form_id)
    count = 1
    if form.get("shape") == "revolution" and not faces:
        thickness = float(type_values(template, "roof").get("thickness_mm", 200))
        count = len(_revolution_tiers(form, thickness))
    made = []
    for tier in range(count):
        scope = {**project, "elements": [*project["elements"], *made]}
        made.append(roof_by_face(scope, form_id, template, faces, tier))
    return made


def updated_to_face(project, ids):
    """Revit's Update to Face: walls, floors and roofs made by face (their by_face) made again
    from their form as it is now, each keeping its id, type and what it hosts. Walls made on the
    same form are remade together, so they still meet at its corners; a floor keeps its level
    (and goes nowhere new: a form now short of its level refuses). The changed records, or a
    ValueError naming what can't be updated (no longer made by face, its form gone or no longer
    having its face)."""
    by_id = {e["id"]: e for e in project["elements"]}
    chosen = [by_id[i] for i in ids if i in by_id]
    if missing := [i for i in ids if i not in by_id]:
        raise ValueError(f"No elements {missing}")
    if plain := [e["id"] for e in chosen if not e.get("by_face")]:
        raise ValueError(f"{', '.join(plain)}: not made by face")
    out = []
    walls = {}
    for element in chosen:
        link = element["by_face"]
        if link["form"] not in by_id:
            raise ValueError(f"{element['id']}: its form {link['form']} is gone")
        if element["kind"] == "wall":
            walls.setdefault((link["form"], link.get("location") or "finish-exterior"),
                             []).append(element)  # fmt: skip
        elif element["kind"] == "slab":
            made = {f["storey"]: f for f in floors_by_face(project, link["form"], element)}
            if element["storey"] not in made:
                raise ValueError(f"{element['id']}: {link['form']} no longer spans its level")
            out.append({**element, "outline": made[element["storey"]]["outline"]})
        else:  # a roof on the top, or on a blend's sloped sides
            from tetragon.curtain_system import face_keys

            form = by_id[link["form"]]
            sides = [k for k in face_keys(form) if k != "top"]
            try:
                made = roof_by_face(project, link["form"], element,
                                    sides if link.get("sloped") else None,
                                    link.get("tier", 0))  # fmt: skip
            except ValueError as exc:
                raise ValueError(f"{element['id']}: {exc}") from None
            # A roof on a revolution's top also takes the pitch of its last slope, and the
            # opening for the step above it (its first): the others are the roof's own.
            keys = ("outline", "length_mm", "width_mm", "eaves_mm", "storey", "profile")
            updated = {**element, **{k: made[k] for k in keys if k in made}}
            if form.get("shape") == "revolution":
                updated["pitch_deg"] = made["pitch_deg"]
                own = list(element.get("openings", []))[1 if link.get("step") else 0 :]
                updated["openings"] = [*made.get("openings", []), *own]
                updated["by_face"] = made["by_face"]
                if not updated["openings"]:
                    updated.pop("openings")
            out.append(updated)
    for (form_id, location), group in walls.items():
        faces = [w["by_face"]["face"] for w in group]
        if len(set(faces)) != len(faces):
            raise ValueError(f"{', '.join(w['id'] for w in group)}: two walls on one face of "
                             f"{form_id}; update them one at a time")  # fmt: skip
        try:
            made = walls_by_face(project, form_id, faces, group, location)
        except ValueError as exc:
            raise ValueError(f"{', '.join(w['id'] for w in group)}: {exc}") from None
        for wall, remade in zip(group, made, strict=True):
            out.append({**wall, **{k: remade[k] for k in ("start", "end", "base_mm", "height_mm",
                                                         "storey", "arc_mm") if k in remade}})  # fmt: skip
    return [r for r in out if r != by_id[r["id"]]]


def floors_by_face(project, form_id, template=None):
    """Revit's Mass Floors and Floor by Face (Massing & Site › Model by Face › Floor): a floor
    of the template's type at each level the form or mass spans, from its base up to (not at)
    its top, its boundary the form's section there (a blend's corners part way to its top
    outline; a revolution's, its profile's widest radius at that height, faceted round its axis
    within REVOLUTION_CHORD_MM of the circle). Each records its form (by_face): Update to Face
    (updated_to_face) remakes it."""
    form = _mass(project, form_id)
    elevation = next(s["elevation_mm"] for s in project["storeys"] if s["id"] == form["storey"])
    if form.get("shape") == "revolution":
        return _revolution_floors(project, form, elevation, template)
    z0 = elevation + form.get("base_mm", 0)
    z1 = z0 + form["height_mm"]
    top = form.get("top_outline") or form["outline"]
    out = []
    for storey in sorted(project["storeys"], key=lambda s: s["elevation_mm"]):
        z = storey["elevation_mm"]
        if not z0 - 1e-6 <= z < z1 - 1e-6:
            continue
        t = (z - z0) / (z1 - z0)
        outline = [[round(a[0] + (b[0] - a[0]) * t, 1), round(a[1] + (b[1] - a[1]) * t, 1)]
                   for a, b in zip(form["outline"], top, strict=True)]  # fmt: skip
        record = floor([*project["elements"], *out], outline, storey["id"], template)
        record["by_face"] = {"form": form_id}
        out.append(record)
    if not out:
        raise ValueError(f"No level lies within {form_id}'s height: add a level it spans")
    return out


def _revolution_section(profile, height):
    """A revolution's widest radius at `height` above its base: where its profile's edges cross
    that height, the outermost; None where they don't."""
    found = []
    for (r0, z0), (r1, z1) in zip(profile, profile[1:] + profile[:1], strict=True):
        if min(z0, z1) - 1e-6 <= height <= max(z0, z1) + 1e-6:
            if abs(z1 - z0) < 1e-9:
                found += [r0, r1]
            else:
                found.append(r0 + (r1 - r0) * (height - z0) / (z1 - z0))
    return max(found) if found else None


def _revolution_floors(project, form, elevation, template):
    """floors_by_face in a revolution: at each level it spans, from its base up to (not at) its
    top, a floor whose boundary is the circle of its profile's widest radius there, faceted
    round the axis with its corners on the circle and its edges within REVOLUTION_CHORD_MM of
    it."""
    profile = [tuple(map(float, p)) for p in form["profile"]]
    cx, cy = (float(v) for v in form["axis"])
    z0 = elevation + form.get("base_mm", 0)
    top = max(z for _, z in profile)
    out = []
    for storey in sorted(project["storeys"], key=lambda s: s["elevation_mm"]):
        height = storey["elevation_mm"] - z0
        if not -1e-6 <= height < top - 1e-6:
            continue
        radius = _revolution_section(profile, height)
        if not radius or radius < 100:
            continue
        step = 2 * math.acos(max(-1.0, 1 - REVOLUTION_CHORD_MM / radius))
        count = min(480, max(12, math.ceil(2 * math.pi / step)))
        outline = [[round(cx + radius * math.cos(2 * math.pi * k / count), 1),
                    round(cy + radius * math.sin(2 * math.pi * k / count), 1)]
                   for k in range(count)]  # fmt: skip
        record = floor([*project["elements"], *out], outline, storey["id"], template)
        record["by_face"] = {"form": form["id"]}
        out.append(record)
    if not out:
        raise ValueError(f"No level lies within {form['id']}'s height: add a level it spans")
    return out


def toposurface(project, storey_id, points, depth_mm=500.0, contour_interval_mm=500.0):
    """Revit's Toposurface: a new toposurface record (models.Toposurface) on `storey_id` from
    surveyed points (x, y, z: z above the level, model mm). Refused, with the reason, where
    they don't make a surface."""
    from pydantic import ValidationError

    from tetragon.models import Toposurface
    from tetragon.topography import triangles

    if storey_id not in {s["id"] for s in project["storeys"]}:
        raise ValueError(f"There is no level {storey_id}")
    triangles(points)  # refused, plainly, where the points make no surface
    record = {
        "kind": "toposurface", "id": new_id(project["elements"], "toposurface"),
        "storey": storey_id,
        "points": [[round(float(p[0]), 1), round(float(p[1]), 1),
                    round(float(p[2]) if len(p) > 2 else 0.0, 1)] for p in points],
        "depth_mm": round(float(depth_mm), 1),
        "contour_interval_mm": round(float(contour_interval_mm), 1),
    }  # fmt: skip
    try:
        Toposurface.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def model_text(project, storey_id, position, text, height_mm=300.0, depth_mm=20.0,
               rotation_deg=0.0, orientation="vertical", align="left", base_mm=0.0):  # fmt: skip
    """Revit's Model Text: a new model_text record (models.ModelText) on `storey_id` at plan
    `position`, its letters `height_mm` high and `depth_mm` deep, standing or lying. Refused,
    with the reason, where it doesn't validate."""
    from pydantic import ValidationError

    from tetragon.models import ModelText

    if storey_id not in {s["id"] for s in project["storeys"]}:
        raise ValueError(f"There is no level {storey_id}")
    if not str(text).strip():
        raise ValueError("Model text needs letters")
    record = {
        "kind": "model_text", "id": new_id(project["elements"], "model_text"),
        "storey": storey_id, "text": str(text).strip(),
        "position": [round(float(position[0]), 3), round(float(position[1]), 3)],
        "base_mm": round(float(base_mm), 1), "height_mm": round(float(height_mm), 1),
        "depth_mm": round(float(depth_mm), 1), "rotation_deg": round(float(rotation_deg), 6),
        "orientation": orientation, "align": align,
    }  # fmt: skip
    try:
        ModelText.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def roof_opened(roof, outline, cut="vertical"):
    """Revit's roof opening (Architecture › Opening › Vertical, By Face): the roof record with
    a plan outline cut through it, straight down ("vertical") or square to its slope
    ("face", a skylight's). Refused, with the reason, where it doesn't lie on the roof."""
    from tetragon.dormers import roof_points
    from tetragon.geometry2d import inside, validate_polygon

    if roof.get("kind") != "roof":
        raise ValueError(f"{roof.get('id')} is not a roof")
    if cut not in ("vertical", "face"):
        raise ValueError("A roof opening is cut vertical or by face")
    ring = [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in outline]
    if len(ring) > 3 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        raise ValueError("A roof opening's outline needs three points or more")
    validate_polygon([tuple(q) for q in ring])
    footprint = roof_points({"roof_type": "gable", **roof})  # the model's default type
    outside = [p for p in ring if not inside(p, footprint)]
    if outside:
        raise ValueError(f"The opening runs off roof {roof['id']} at {outside[0]}: draw it inside "
                         "its footprint")  # fmt: skip
    if len(roof.get("openings", [])) >= 50:
        raise ValueError(f"Roof {roof['id']} has its 50 openings")
    return {**roof, "openings": [*roof.get("openings", []), {"outline": ring, "cut": cut}]}


EXTRUDED_ROOF = "Roof by Extrusion"  # the name extruded_roof gives its sweep
ROOF_OPENING = "Roof opening"  # the name of the void a Roof by Extrusion's opening is


def is_extruded_roof(element):
    return element.get("kind") == "sweep" and element.get("name") == EXTRUDED_ROOF


def extruded_roof_footprint(roof):
    """A Roof by Extrusion's plan footprint: its run from start to end, as wide as its line
    spans across it (to the left of start→end)."""
    (sx, sy, _), (ex, ey, _) = roof["path"][0], roof["path"][-1]
    length = math.hypot(ex - sx, ey - sy)
    nx, ny = -(ey - sy) / length, (ex - sx) / length
    lo = min(a for a, _ in roof["profile"])
    hi = max(a for a, _ in roof["profile"])
    return [(sx + nx * lo, sy + ny * lo), (ex + nx * lo, ey + ny * lo),
            (ex + nx * hi, ey + ny * hi), (sx + nx * hi, sy + ny * hi)]  # fmt: skip


def extruded_roof_openings(elements, roof):
    """A Roof by Extrusion's openings: the voids it is cut by that are its roof openings, in
    the order cut."""
    by_id = {e["id"]: e for e in elements}
    return [by_id[i] for i in roof.get("trim_by", [])
            if by_id.get(i, {}).get("void") and by_id[i].get("name") == ROOF_OPENING]  # fmt: skip


def extruded_roof_opened(project, roof, outline, cut="vertical"):
    """Revit's Vertical and By Face Openings in a Roof by Extrusion (a sweep,
    placing.extruded_roof): a void form that the roof names in its trim_by (Cut Geometry). Cut
    "vertical", over the plan outline straight down through the roof's whole height; cut "face"
    (a skylight's well), square to the slope under the outline's middle: a blend whose top is
    its base moved along the slope's normal, so its section on the roof's top is the plan
    outline (_face_void). Returns (the void, the roof record). Refused, with the reason, where
    the outline runs off the roof."""
    from tetragon.geometry2d import inside, validate_polygon

    if not is_extruded_roof(roof):
        raise ValueError(f"{roof.get('id')} is not a Roof by Extrusion")
    if cut not in ("vertical", "face"):
        raise ValueError("A roof opening is cut vertical or by face")
    ring = [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in outline]
    if len(ring) > 3 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        raise ValueError("A roof opening's outline needs three points or more")
    validate_polygon([tuple(q) for q in ring])
    footprint = extruded_roof_footprint(roof)
    outside = [p for p in ring if not inside(tuple(p), footprint)]
    if outside:
        raise ValueError(f"The opening runs off roof {roof['id']} at {outside[0]}: draw it inside "
                         "its footprint")  # fmt: skip
    eaves = roof["path"][0][2]
    if cut == "face":
        void = _face_void(project, roof, ring)
    else:
        low = eaves + min(u for _, u in roof["profile"]) - 10
        high = eaves + max(u for _, u in roof["profile"]) + 10
        void = in_place_form(project, roof["storey"], ring, high - low, low, void=True)
    void["name"] = ROOF_OPENING
    return void, {**roof, "trim_by": [*roof.get("trim_by", []), void["id"]]}


def _face_void(project, roof, ring):
    """A By Face opening's void in a Roof by Extrusion, as Revit's Opening by Face cuts: the
    piece of the roof's top over the plan outline (the slope under its middle, the roof's top
    line the first half of its profile), cut square to that slope through the roof's thickness:
    an oblique prism whose every corner's edge runs along the slope's normal from where that
    corner meets the slope."""
    from pydantic import ValidationError

    from tetragon.models import Form

    (sx, sy, eaves), (ex, ey, _) = roof["path"][0], roof["path"][-1]
    length = math.hypot(ex - sx, ey - sy)
    nx, ny = -(ey - sy) / length, (ex - sx) / length  # across: to the left of start to end
    profile = [tuple(map(float, p)) for p in roof["profile"]]
    half = len(profile) // 2
    top, under = profile[:half], profile[half:][::-1]

    def on(line, a):
        """(height, slope) of a line [(across, up)] at `a` across."""
        for (a0, u0), (a1, u1) in zip(line, line[1:], strict=False):
            if min(a0, a1) - 1e-6 <= a <= max(a0, a1) + 1e-6 and abs(a1 - a0) > 1e-9:
                s = (u1 - u0) / (a1 - a0)
                return u0 + s * (a - a0), s
        raise ValueError("The opening's middle isn't over the roof's slope")

    across = [(x - sx) * nx + (y - sy) * ny for x, y in ring]
    middle = sum(across) / len(across)
    up, slope = on(top, middle)
    down, _ = on(under, middle)
    rise = abs(slope) * (max(across) - min(across))  # the top's rise across the outline
    surface = eaves + up
    low, high = surface - (up - down) - rise - 100, surface + rise + 100

    def shifted(z):
        out = []
        for (x, y), a in zip(ring, across, strict=True):
            on_top = surface + slope * (a - middle)  # where this corner meets the slope
            d = -slope * (z - on_top)  # along the normal: across by -slope per mm up
            out.append([round(x + nx * d, 1), round(y + ny * d, 1)])
        return out

    record = {"kind": "form", "id": new_id(project["elements"], "form"), "storey": roof["storey"],
              "name": ROOF_OPENING, "material": "Concrete", "void": True, "shape": "blend",
              "outline": shifted(low), "top_outline": shifted(high),
              "base_mm": round(low, 1), "height_mm": round(high - low, 1)}  # fmt: skip
    try:
        Form.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def wall_cut(wall, a=None, b=None, sill_mm=0.0, height_mm=2100.0, offset_mm=None,
             width_mm=None):  # fmt: skip
    """Revit's Wall Opening: the wall record with a rectangular hole (models.WallCut) between
    plan points `a` and `b` on it (held to the wall), or at `offset_mm` along it `width_mm`
    wide, from `sill_mm` above its base, `height_mm` high. Refused, with the reason, where it
    doesn't fit the wall."""
    from pydantic import ValidationError

    from tetragon.models import Wall
    from tetragon.wall_arcs import along

    if wall.get("kind") != "wall":
        raise ValueError("A wall opening is cut in a wall")
    if offset_mm is None:
        t0, t1 = sorted((along(wall, a), along(wall, b)))
        offset_mm, width_mm = t0, t1 - t0
    if width_mm < 100:
        raise ValueError("A wall opening is 100 mm wide or more")
    cut = {"offset_mm": round(float(offset_mm), 1), "width_mm": round(float(width_mm), 1),
           "sill_mm": round(float(sill_mm), 1), "height_mm": round(float(height_mm), 1)}  # fmt: skip
    record = {**wall, "cuts": [*wall.get("cuts", []), cut]}
    try:
        Wall.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def wall_revealed(wall, z_mm, height_mm=20.0, depth_mm=20.0, side="exterior",
                  direction="horizontal", offset_mm=None, profile="rectangular"):  # fmt: skip
    """Revit's Wall Reveal: the wall record with a groove in its face (models.WallReveal).
    Horizontal, along its length, its underside `z_mm` above the wall's base, `height_mm`
    high; vertical, `offset_mm` along it from its start, up from `z_mm` to its top, `height_mm`
    wide; its profile rectangular, a V or round. Refused, with the reason, where it doesn't
    fit."""
    from pydantic import ValidationError

    from tetragon.models import Wall

    if wall.get("kind") != "wall":
        raise ValueError("A reveal is cut in a wall")
    reveal = {"z_mm": round(float(z_mm), 1), "height_mm": round(float(height_mm), 1),
              "depth_mm": round(float(depth_mm), 1), "side": side}  # fmt: skip
    if direction != "horizontal":
        reveal["direction"] = direction
    if offset_mm is not None:
        reveal["offset_mm"] = round(float(offset_mm), 1)
    if profile != "rectangular":
        reveal["profile"] = profile
    record = {**wall, "reveals": [*wall.get("reveals", []), reveal]}
    try:
        Wall.model_validate(record)
    except ValidationError as exc:
        raise ValueError(f"{wall['id']}: {refusal(exc)}") from None
    return record


def reveal_profile(reveal):
    """A wall reveal's groove across, [(along, into)] in mm: `along` across the groove from its
    one edge, `into` the wall from its face (a millimetre out past it, so the cut is clean):
    rectangular, a V to its depth at its middle, or a half ellipse (models.WallReveal)."""
    w, d = reveal["height_mm"], reveal["depth_mm"]
    profile = reveal.get("profile", "rectangular")
    if profile == "v":
        return [(0.0, -1.0), (w, -1.0), (w, 0.0), (w / 2, d), (0.0, 0.0)]
    if profile == "round":
        arc = [(w / 2 + w / 2 * math.cos(math.pi * k / 16), d * math.sin(math.pi * k / 16))
               for k in range(17)]  # fmt: skip
        return [(0.0, -1.0), (w, -1.0), *arc]
    return [(0.0, -1.0), (w, -1.0), (w, d), (0.0, d)]


EXTRUDED_ROOF_SHAPES = ("barrel", "gable", "shed")


def roof_line(shape, span_mm, rise_mm, segments=16):
    """A Roof by Extrusion's top line across its span (Revit sketches it in elevation), as
    [(across, up)] from one eave (-span/2) to the other (+span/2), up from the eaves: a barrel
    vault's arc, a gable's two slopes, or a shed's one."""
    if span_mm <= 0:
        raise ValueError("A roof by extrusion needs a positive span")
    half = span_mm / 2
    if shape == "barrel":
        if rise_mm <= 0 or rise_mm > half + 1e-6:
            raise ValueError("A barrel roof's rise must be positive and at most half its span")
        # The circle through both eaves and the crown `rise_mm` up.
        radius = (half * half + rise_mm * rise_mm) / (2 * rise_mm)
        start = 2.0 * math.atan2(rise_mm, half)
        return [(radius * math.sin(-start + 2 * start * k / segments),
                 radius * math.cos(-start + 2 * start * k / segments) - (radius - rise_mm))
                for k in range(segments + 1)]  # fmt: skip
    if shape == "gable":
        return [(-half, 0.0), (0.0, rise_mm), (half, 0.0)]
    if shape == "shed":
        return [(-half, 0.0), (half, rise_mm)]
    raise ValueError(f"A roof by extrusion is one of {', '.join(EXTRUDED_ROOF_SHAPES)}, or a line")


def extruded_roof(project, storey_id, start, end, line, eaves_mm, thickness_mm=200.0,
                  material="Standing seam zinc roof (Roof by Extrusion)"):  # fmt: skip
    """Revit's Roof by Extrusion: the roof whose top follows `line` ([(across, up)], across to
    the left of start→end, up from `eaves_mm` above the level), `thickness_mm` deep below it,
    run from `start` to `end`. Tetragon builds it as a sweep (models.Sweep): the line closed
    down by the thickness, along the run at the eaves. Refused, with the reason, where the
    line doubles back or the run is too short."""
    from pydantic import ValidationError

    from tetragon.models import Sweep

    if math.dist(start[:2], end[:2]) < 300:
        raise ValueError("A roof by extrusion runs 300 mm or more")
    if len(line) < 2:
        raise ValueError("A roof by extrusion's line has two points or more")
    top = [(float(a), float(u)) for a, u in line]
    if any(b[0] <= a[0] for a, b in zip(top, top[1:], strict=False)):
        raise ValueError("A roof by extrusion's line runs across from one eave to the other")
    under = [(a, u - thickness_mm) for a, u in reversed(top)]
    record = {"kind": "sweep", "id": new_id(project["elements"], "roof_extrusion"),
              "storey": storey_id, "name": "Roof by Extrusion", "material": material,
              "path": [[float(start[0]), float(start[1]), float(eaves_mm)],
                       [float(end[0]), float(end[1]), float(eaves_mm)]],
              "profile": [[round(a, 3), round(u, 3)] for a, u in [*top, *under]]}  # fmt: skip
    try:
        Sweep.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def ceiling(elements, storey, outline, template=None, height_mm=None):
    """A new ceiling record over `outline` on `storey`, of the template's type (or the
    default, 25 mm plasterboard), its underside `height_mm` above the level (the type's, or
    2600): Revit's Ceiling placed in a room."""
    if len(outline) < 3:
        raise ValueError("A ceiling needs at least three boundary points")
    record = {
        "kind": "ceiling",
        "id": new_id(elements, "ceiling"),
        "storey": storey,
        **dict(DEFAULT_TYPES["ceiling"], **type_values(template, "ceiling")),
        "outline": [[round(float(x), 3), round(float(y), 3)] for x, y in outline],
    }
    if height_mm is not None:
        record["height_mm"] = float(height_mm)
    return record


def ceiling_placed(
    project, storey_id, room_id=None, wall_ids=None, outline=None, like_id=None, height_mm=None
):
    """Revit's Ceiling on storey_id, its boundary one of: a room's outline (`room_id`, at its
    walls' faces, as Revit's Automatic Ceiling finds it), Pick Walls (`wall_ids` around it in
    order, outline_from_walls) or a sketch (`outline`). `like_id` names a ceiling whose type it
    takes, else the default; `height_mm` sets its underside above the level. Returns the new
    ceiling record."""
    if not any(s["id"] == storey_id for s in project["storeys"]):
        raise ValueError(f"There is no level {storey_id}")
    if sum(v is not None for v in (room_id, wall_ids, outline)) != 1:
        raise ValueError("Give the ceiling's room, its walls in order or its outline: one of them")
    elements = project["elements"]
    by_id = {e["id"]: e for e in elements}
    if room_id is not None:
        room = next((r for r in project.get("rooms", []) if r["id"] == room_id), None)
        if room is None:
            raise ValueError(f"There is no room {room_id}")
        if room["storey"] != storey_id:
            raise ValueError(f"Room {room_id} is on level {room['storey']}, not {storey_id}")
        outline = room["outline"]
    elif wall_ids is not None:
        missing = [i for i in wall_ids if by_id.get(i, {}).get("kind") != "wall"]
        if missing:
            raise ValueError(f"These are not walls: {', '.join(missing)}")
        outline = outline_from_walls([by_id[i] for i in wall_ids])
    template = None
    if like_id is not None:
        template = by_id.get(like_id)
        if template is None or template["kind"] != "ceiling":
            raise ValueError(f"{like_id} is not a ceiling")
    return ceiling(elements, storey_id, outline, template, height_mm)


def room_placed(project, storey_id, name, wall_ids=None, outline=None, number=""):
    """Revit's Room on storey_id named `name` (Number `number`), its outline one of: the inside
    faces of the walls around it (`wall_ids`: each wall's centre line moved half its
    thickness into the room, corners where neighbours' faces meet, as Revit's Room finds the
    boundary its walls enclose) or `outline` ([[x, y], ...] local mm). With neither, the walls
    are the level's own, where they make one ring. Returns the new room record."""
    if not any(s["id"] == storey_id for s in project["storeys"]):
        raise ValueError(f"There is no level {storey_id}")
    if wall_ids and outline:
        raise ValueError("Give the room's walls (wall_ids) or its outline, not both")
    if not wall_ids and not outline:
        wall_ids = [e["id"] for e in walls_in_ring(project["elements"], storey_id)]
    if wall_ids:
        by_id = {e["id"]: e for e in project["elements"]}
        missing = [i for i in wall_ids if by_id.get(i, {}).get("kind") != "wall"]
        if missing:
            raise ValueError(f"These are not walls: {', '.join(missing)}")
        walls = [by_id[i] for i in wall_ids]
        if len(walls) > 2:  # in any order, as walls are picked
            walls = walls_in_order(walls)
        centre = outline_from_walls(walls)  # corner i: where wall i meets wall i + 1
        n = len(centre)
        area = sum(centre[i - 1][0] * centre[i][1] - centre[i][0] * centre[i - 1][1]
                   for i in range(n))  # fmt: skip
        faces = []
        for i, wall in enumerate(walls):
            (ax, ay), (bx, by) = centre[i - 1], centre[i]
            length = math.hypot(bx - ax, by - ay)
            if length < 1:
                raise ValueError(f"Wall {wall['id']} has no length between its neighbours")
            nx, ny = -(by - ay) / length, (bx - ax) / length  # left of the way round
            if area < 0:
                nx, ny = -nx, -ny  # clockwise: the room is on the right
            half = wall["thickness_mm"] / 2
            faces.append(((ax + nx * half, ay + ny * half), (bx - ax, by - ay)))
        outline = []
        for i in range(n):
            (p, d), (q, e) = faces[i], faces[(i + 1) % n]
            den = d[0] * e[1] - d[1] * e[0]
            t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
            outline.append([round(p[0] + d[0] * t, 3), round(p[1] + d[1] * t, 3)])
    rooms = project.get("rooms", [])
    record = {"id": new_id(rooms, "room"), "name": name, "storey": storey_id,
              "outline": [[float(x), float(y)] for x, y in outline]}  # fmt: skip
    if number:
        record["number"] = number
    return record


def fixture(elements, storey, point, template=None, rotation_deg=0.0):
    """A new fixture record centred at `point` on `storey`, of the template's type (or a
    counter), turned `rotation_deg` (its back to +y at 0): Revit's casework or plumbing fixture
    placed by a click. It stands at its template's height above the level, or its type's (a
    hob on its counter, a basin on its wall)."""
    values = type_values(template, "fixture")
    kind = values.get("fixture_type", "counter")
    (width, depth, height, base), _ = FIXTURE_SIZES[kind]
    record = {
        "kind": "fixture",
        "id": new_id(elements, "fixture"),
        "storey": storey,
        "fixture_type": kind,
        "width_mm": float(width),
        "depth_mm": float(depth),
        "height_mm": float(height),
        "material": FIXTURE_MATERIALS[kind],
        **values,
        "position": [round(float(point[0]), 3), round(float(point[1]), 3)],
    }
    base = (template or {}).get("base_mm", base)
    if base:
        record["base_mm"] = float(base)
    if rotation_deg % 360:
        record["rotation_deg"] = round(float(rotation_deg) % 360, 6)
    return record


def fixture_on_wall(record, walls, point, tolerance_mm, fixtures=()):
    """Revit's casework placed against a wall: `record` turned so its back is to the wall face
    nearest `point` (within its depth, on the face's open side) and standing on that face, its
    middle along the face where the cursor is; within `tolerance_mm`, its side goes to a
    corner (another wall's face crossing this one), the face's end or the side of a fixture
    already on that face, so units run on from each other. None when no face is that near."""
    half, depth = record["width_mm"] / 2, record["depth_mm"]
    best = None
    for wall in walls:
        centre = ((wall["start"][0] + wall["end"][0]) / 2, (wall["start"][1] + wall["end"][1]) / 2)
        for a, b in element_lines(wall):
            length = math.dist(a, b)
            if length < 1:
                continue
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            nx, ny = -uy, ux  # the face's open side: away from the wall's centre line
            if (a[0] - centre[0]) * nx + (a[1] - centre[1]) * ny < 0:
                nx, ny = -nx, -ny
            along = (point[0] - a[0]) * ux + (point[1] - a[1]) * uy
            away = (point[0] - a[0]) * nx + (point[1] - a[1]) * ny
            if -tolerance_mm <= along <= length + tolerance_mm and 0 <= away <= depth:
                if best is None or away < best[0]:
                    best = (away, wall, a, (ux, uy), (nx, ny), along, length)
    if best is None:
        return None
    _, host, a, (ux, uy), (nx, ny), along, length = best
    stops = [0.0, length]
    for wall in walls:  # where other walls' faces cross this face: its corners
        if wall["id"] == host["id"]:
            continue
        for c, d in element_lines(wall):
            dx, dy = d[0] - c[0], d[1] - c[1]
            denominator = ux * dy - uy * dx
            if abs(denominator) < 1e-9:
                continue
            t = ((c[0] - a[0]) * dy - (c[1] - a[1]) * dx) / denominator
            s = ((c[0] - a[0]) * uy - (c[1] - a[1]) * ux) / denominator
            reach = wall["thickness_mm"]
            if -reach <= t <= length + reach and -0.01 <= s <= 1.01:
                stops.append(t)
    for other in fixtures:  # the sides of fixtures standing on this face
        turn = math.radians(other.get("rotation_deg", 0))
        back = (other["position"][0] - math.sin(turn) * other["depth_mm"] / 2,
                other["position"][1] + math.cos(turn) * other["depth_mm"] / 2)  # fmt: skip
        if abs((back[0] - a[0]) * nx + (back[1] - a[1]) * ny) > 1:
            continue
        middle = (back[0] - a[0]) * ux + (back[1] - a[1]) * uy
        stops += [middle - other["width_mm"] / 2, middle + other["width_mm"] / 2]
    shift = min(
        (stop - (along + side) for stop in stops for side in (-half, half)),
        key=abs,
    )
    if abs(shift) <= tolerance_mm:
        along += shift
    x = a[0] + ux * along + nx * depth / 2
    y = a[1] + uy * along + ny * depth / 2
    turn = math.degrees(math.atan2(nx, -ny)) % 360  # its back, local +y, to the wall
    placed = {**record, "position": [round(x, 3), round(y, 3)]}
    placed.pop("rotation_deg", None)
    if round(turn, 6) % 360:
        placed["rotation_deg"] = round(turn, 6)
    return placed


def stair_railings(elements, stair, template=None):
    """Revit's Railing › Place on Stair: new railing records, of the template's type (or the
    default), along both sides of each of the stair's runs, on its stringers
    (tetragon.railings.stair_paths), their balusters clear of the stringers' slope."""
    from tetragon import railings

    if stair.get("kind") != "stair":
        raise ValueError("Place on Stair takes a stair")
    spec = dict(DEFAULT_TYPES["railing"], **type_values(template, "railing"))
    known, made = list(elements), []
    for path in railings.stair_paths(stair, railings.stair_clearance(stair, spec)):
        record = railing(known, stair["storey"], path, template)
        known.append(record)
        made.append(record)
    return made


def stacked_stairs(project, stair_id, top_storey, railings=True):
    """Revit's Multistory Stairs (Connect Levels up to a top level): the stair, and the
    railings along it (on its level, inside its plan reach), repeated on each level above its
    own whose stair would climb to a level no higher than `top_storey`, as new records. Every
    floor-to-floor height it repeats over must be the stair's rise (within half a riser), as
    Revit's must; one that isn't is refused, naming it."""
    from tetragon.stair_details import stair_footprints, stair_top_mm

    elements = project["elements"]
    stair = next((e for e in elements if e["id"] == stair_id and e["kind"] == "stair"), None)
    if stair is None:
        raise ValueError(f"There is no stair {stair_id}")
    levels = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    index = {s["id"]: i for i, s in enumerate(levels)}
    if top_storey not in index:
        raise ValueError(f"There is no level {top_storey}")
    base = index[stair["storey"]]
    top = index[top_storey]
    if top <= base + 1:
        raise ValueError("Choose a top level at least two levels above the stair's own: it "
                         "climbs to the next one already")  # fmt: skip
    rise = stair_top_mm(stair)
    for i in range(base + 1, top):
        height = levels[i + 1]["elevation_mm"] - levels[i]["elevation_mm"]
        if abs(height - rise) > stair["riser_mm"] / 2:
            raise ValueError(
                f"{levels[i]['name']} is {height:g} floor to floor, the stair rises {rise:g}: a "
                "multistory stair repeats over levels of its own rise"
            )
    reach = [p for ring in stair_footprints(stair, math.inf) for p in ring]
    x0, x1 = min(p[0] for p in reach) - 300, max(p[0] for p in reach) + 300
    y0, y1 = min(p[1] for p in reach) - 300, max(p[1] for p in reach) + 300
    along = [e for e in elements if railings and e["kind"] == "railing"
             and e["storey"] == stair["storey"]
             and all(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for p in e["path"])]  # fmt: skip
    known, made = list(elements), []
    for i in range(base + 1, top):
        level = levels[i]["id"]
        for record in (stair, *along):
            # Selecting levels again refreshes a level's copy rather than adding another.
            existing = next((e for e in elements if e.get("stacked_from") == record["id"]
                             and e["storey"] == level), None)  # fmt: skip
            copy_id = existing["id"] if existing else unique_id(known, f"{record['id']}_{level}")
            copy = {**record, "id": copy_id, "storey": level, "stacked_from": record["id"]}
            known.append(copy)
            made.append(copy)
    return made


def stacks_following(current, records, remove=()):
    """Revit's Multistory Stairs following their base: for each stair or railing changed in
    `records`, its copies on the levels above (stacked_from) as it is now, each on its own
    level; for one removed, its copies freed as stairs of their own. Copies changed or
    removed in the same edit are left as the edit has them."""
    changed = {r["id"]: r for r in records if r.get("kind") in ("stair", "railing")}
    gone = set(remove)
    taken = {r["id"] for r in records} | gone
    out = []
    for element in current:
        base_id = element.get("stacked_from")
        if base_id is None or element["id"] in taken:
            continue
        if base_id in changed and not changed[base_id].get("stacked_from"):
            base = changed[base_id]
            out.append({**base, "id": element["id"], "storey": element["storey"],
                        "stacked_from": base_id})  # fmt: skip
        elif base_id in gone:
            out.append({k: v for k, v in element.items() if k != "stacked_from"})
    return out


def unique_id(elements, wanted):
    """`wanted`, or `wanted_2`, `wanted_3`, … where it is taken."""
    taken = {e["id"] for e in elements}
    if wanted not in taken:
        return wanted
    n = 2
    while f"{wanted}_{n}" in taken:
        n += 1
    return f"{wanted}_{n}"


def column_outline(record, steps=24):
    """A column's footprint in plan: its turned rectangle's corners, or a round one's circle
    as `steps` points, anticlockwise."""
    x, y = record["position"]
    if record.get("profile") == "round":
        r = record["width_mm"] / 2
        return [(x + r * math.cos(math.tau * k / steps), y + r * math.sin(math.tau * k / steps))
                for k in range(steps)]  # fmt: skip
    w, d = record["width_mm"] / 2, record["depth_mm"] / 2
    turn = math.radians(record.get("rotation_deg", 0))
    cos, sin = math.cos(turn), math.sin(turn)
    return [(x + u * cos - v * sin, y + u * sin + v * cos)
            for u, v in ((-w, -d), (w, -d), (w, d), (-w, d))]  # fmt: skip


def opening_offset(host, point, width_mm):
    """Where an opening of this width centred at `point` starts along its host wall: the
    offset from the wall's start, kept inside the wall (along a curved wall's arc:
    tetragon.wall_arcs)."""
    from tetragon import wall_arcs

    if wall_arcs.is_curved(host):
        length = wall_arcs.length(host)
        offset = wall_arcs.along(host, point) - width_mm / 2
        return round(max(0.0, min(length - width_mm, offset)), 1)
    length = math.dist(host["start"], host["end"])
    _, t = closest_on_wall(host, point)
    offset = t * length - width_mm / 2
    return round(max(0.0, min(length - width_mm, offset)), 1)


def opening(elements, kind, host, point, template=None):
    """A new door or window record centred at `point` on its host wall. A door opens to the
    side of the wall `point` is on, as Revit's door faces the side the cursor is on: "in"
    left of the wall's start to end, "out" right of it (its exterior). On the centre line it
    keeps its type's swing."""
    from tetragon import wall_arcs

    values = type_values(template, kind)
    defaults = DEFAULT_TYPES[kind]
    width = float(values.get("width_mm", defaults["width_mm"]))
    if width > wall_arcs.length(host):
        raise ValueError(f"The wall {host['id']} is shorter than the {kind}")
    record = {
        "kind": kind,
        "id": new_id(elements, kind),
        "storey": host["storey"],
        "host": host["id"],
        **values,
    }
    record.setdefault("width_mm", width)
    record.setdefault("height_mm", defaults["height_mm"])
    record["sill_mm"] = float((template or {}).get("sill_mm", defaults["sill_mm"]))
    record["offset_mm"] = opening_offset(host, point, width)
    if kind == "door":
        local = wall_arcs.local_host(host, record)  # a curved wall's tangent at the door
        (x0, y0), (x1, y1) = local["start"], local["end"]
        side = (x1 - x0) * (point[1] - y0) - (y1 - y0) * (point[0] - x0)
        if abs(side) > math.dist((x0, y0), (x1, y1)):  # more than a millimetre off its line
            record["swing"] = "in" if side > 0 else "out"
    return record


def window_flipped(window):
    """A window's panes mirrored left to right, as Revit's Flip Hand mirrors a window family:
    its bays' widths swap sides, and so do its vertical glazing bars and each pane's own."""

    def bars(glazing):
        if not glazing or not glazing.get("vertical"):
            return glazing
        return {**glazing, "vertical": sorted(round(1 - v, 6) for v in glazing["vertical"])}

    record = dict(window)
    if record.get("column_ratios"):
        record["column_ratios"] = list(reversed(record["column_ratios"]))
    if record.get("glazing_bars"):
        record["glazing_bars"] = bars(record["glazing_bars"])
    if record.get("pane_overrides"):
        columns = record.get("columns", 2)
        record["pane_overrides"] = [
            {**o, "column": columns - 1 - o["column"], "glazing_bars": bars(o.get("glazing_bars"))}
            for o in record["pane_overrides"]
        ]
    return record


def wall_flipped(elements, wall):
    """Revit's wall flip (its flip arrows; Flip Facing): the wall the other way round on its
    own line, its exterior face (local -y) on the other side, its layers mirrored through it
    and its end joins with the ends. Its doors and windows turn with it, as Revit's inserts
    follow their wall: each re-measured from the new start, facing the new exterior.
    [the wall's record, its openings' records]."""
    from tetragon.wall_arcs import length

    record = {**wall, "start": list(wall["end"]), "end": list(wall["start"])}
    if wall.get("arc_mm"):
        record["arc_mm"] = -wall["arc_mm"]  # the same arc, run the other way
    start_join, end_join = record.pop("start_join", None), record.pop("end_join", None)
    record.update({"end_join": start_join} if start_join else {})
    record.update({"start_join": end_join} if end_join else {})
    total = length(wall)
    openings = [{**e, "offset_mm": round(total - e["offset_mm"] - e["width_mm"], 1)}
                for e in elements if e.get("host") == wall["id"]
                and e["kind"] in ("window", "door")]  # fmt: skip
    return [record, *openings]


def flipped(elements, ids, which):
    """Revit's Flip Hand and Flip Facing for the selected doors, windows and walls. "hand"
    swaps the side a door's hinges are on (left, right) and mirrors a window's panes
    (window_flipped); "facing" swaps the side a door opens to (in, out) and turns a wall the
    other way round (wall_flipped, its doors and windows with it). A window faces its wall's
    exterior, so Flip Facing leaves it. Other elements, and windows the same either way, are
    left out. Returns the new records; a ValueError when nothing flips, saying why."""
    if which not in ("hand", "facing"):
        raise ValueError("Flip the hand or the facing")
    chosen = set(ids)
    out, windows = [], 0
    walls = [e for e in elements if e["id"] in chosen and e["kind"] == "wall"]
    if which == "facing":
        for wall in walls:
            out += wall_flipped(elements, wall)
    turned = {w["id"] for w in walls} if which == "facing" else set()
    for element in elements:
        if element["id"] not in chosen or element["kind"] not in ("door", "window"):
            continue
        if element.get("host") in turned:
            continue  # it turned with its wall
        record = dict(element)
        if element["kind"] == "window":
            windows += 1
            if which == "facing":
                continue
            record = window_flipped(element)
            if record == element:
                continue
        elif which == "hand":
            record["hinge"] = "right" if element.get("hinge", "left") == "left" else "left"
        else:
            record["swing"] = "out" if element.get("swing", "in") == "in" else "in"
        out.append(record)
    if not out and windows and which == "facing":
        raise ValueError(
            "A window faces its wall's exterior: Flip Facing takes doors; Flip Hand mirrors a "
            "window's panes"
        )
    if not out and windows:
        raise ValueError("The selected windows are the same either way: nothing to flip")
    if not out:
        raise ValueError(
            "Select doors, windows or walls to flip" if which == "facing"
            else "Select doors or windows to flip"
        )  # fmt: skip
    return out


# Where an element is, as against what it is: Revit's Pin keeps these as they are.
LOCATION_FIELDS = ("start", "end", "outline", "openings", "origin", "position", "path", "runs",
                   "landings", "offset_mm", "host", "edge", "setback_mm", "rotation_deg")  # fmt: skip


def pinned(elements, ids, on=True):
    """Revit's Pin (PN) and Unpin (UP): the records of `ids` pinned, or unpinned. A pinned
    element can't be moved, rotated, mirrored, aligned, trimmed, split or deleted until it is
    unpinned (pin_refusal); copies of it aren't pinned. Returns the records that change; a
    ValueError when none does."""
    chosen = set(ids)
    out = []
    for element in elements:
        if element["id"] not in chosen or bool(element.get("pinned")) == on:
            continue
        record = dict(element)
        if on:
            record["pinned"] = True
        else:
            record.pop("pinned", None)
        out.append(record)
    if not out:
        if not any(e["id"] in chosen for e in elements):
            raise ValueError("Select elements to pin" if on else "Select pinned elements")
        raise ValueError("Pinned already" if on else "Not pinned")
    return out


def pinned_changed(elements, records=(), removed=()):
    """The pinned elements, of `elements`, that these new records would move or reshape (a
    LOCATION_FIELDS value changes) or that `removed` would delete, in project order."""
    new = {r["id"]: r for r in records}
    gone = set(removed)
    out = []
    for element in elements:
        if not element.get("pinned"):
            continue
        record = new.get(element["id"])
        moved = record is not None and any(
            norm(record.get(k)) != norm(element.get(k)) for k in LOCATION_FIELDS
        )
        if moved or element["id"] in gone:
            out.append(element)
    return out


def pin_refusal(elements, records=(), removed=()):
    """Why an edit is refused, as Revit refuses to move a pinned element, or None."""
    found = pinned_changed(elements, records, removed)
    if not found:
        return None
    names = ", ".join(e.get("name") or e["id"] for e in found[:3])
    more = f" and {len(found) - 3} more" if len(found) > 3 else ""
    verb = "is" if len(found) == 1 else "are"
    return f"{names}{more} {verb} pinned: Unpin (UP) first"


def copy_unpinned(record):
    """A copy of a pinned element isn't pinned, as in Revit."""
    record.pop("pinned", None)
    return record


# Revit's Create Similar: the placing tool (tetragon_place.start's kind) for each kind it takes.
SIMILAR_TOOLS = {"wall": "wall", "door": "door", "window": "window", "slab": "slab",
                 "roof": "roof", "dormer": "dormer", "column": "column", "railing": "railing",
                 "ceiling": "ceiling", "fixture": "fixture"}  # fmt: skip


def similar_tool(elements, ids):
    """Revit's Create Similar (CS) on one selected element: (the tool that places its kind, the
    Type Selector's entry for its type: the id of the element the selector lists it by). A
    ValueError says why not."""
    from tetragon.live import CATEGORIES
    from tetragon.properties import project_types
    from tetragon.view_tools import all_instances

    chosen = [e for e in elements if e["id"] in set(ids)]
    if len(chosen) != 1:
        raise ValueError(
            f"Select {'one element' if chosen else 'an element'} to create one like it"
        )
    element = chosen[0]
    kind = element["kind"]
    if kind not in SIMILAR_TOOLS:
        raise ValueError(f"Create Similar doesn't take {CATEGORIES[kind].lower()} yet")
    members = [e for e in elements if e["kind"] == kind]
    for _, source, _ in project_types(elements, kind):
        if element["id"] in all_instances(members, [source]):
            return SIMILAR_TOOLS[kind], source
    return SIMILAR_TOOLS[kind], element["id"]


def swing_preview(door, host, steps=12):
    """A door's swing while it is placed, as Revit shows it under the cursor: each leaf a line
    from its hinge to its open edge and the quarter arc back to the closed leaf, in plan. The
    leaves share the opening's width; frames are left out."""
    (x0, y0), (x1, y1) = host["start"], host["end"]
    length = math.dist((x0, y0), (x1, y1))
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    side = 1 if door.get("swing", "in") == "in" else -1  # "in": left of start to end
    leaves = door.get("leaves", 1)
    width = door["width_mm"] / leaves

    def plan(along, out):
        return (x0 + ux * along - uy * out, y0 + uy * along + ux * out)

    lines = []
    for leaf in range(leaves):
        right = leaves == 2 and leaf == 1 or leaves == 1 and door.get("hinge") == "right"
        hinge = door["offset_mm"] + width * (leaf + (1 if right else 0))
        sign = -1 if right else 1
        arc = [
            plan(hinge + sign * width * math.cos(a), side * width * math.sin(a))
            for a in (math.pi / 2 * i / steps for i in range(steps + 1))
        ]
        lines.append([plan(hinge, 0), arc[-1], *reversed(arc)])
    return lines


def dormer(elements, host, point, template=None, width_mm=None, roof_type=None, window=None):
    """A new dormer on roof `host`, its front's middle at plan `point`: over the eave whose
    slope the point lies on (the nearest eave it lies in from, along its length), its offset
    along that eave and its setback from it read off the point. Its type is the template's,
    with the Options Bar's width, roof type and window (True keeps the type's window or adds
    the default one, False leaves it out) over it. Whether it stands on one slope is the
    build's to say (freecad_native.dormer_geometry)."""
    from tetragon.dormers import eave_edges, roof_edges

    edges = roof_edges(host)
    overhang = host.get("overhang_mm") or 0
    x, y = point
    inside = False  # in the footprint (even-odd), or on its overhang
    for (ax, ay), (bx, by) in edges:
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    if not inside and min(segment_distance((a, b), point) for a, b in edges) > overhang:
        raise ValueError(f"Click on a slope of the roof {host['id']}")
    best = None
    for i in eave_edges(host):
        (ax, ay), (bx, by) = edges[i]
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        along = (point[0] - ax) * ux + (point[1] - ay) * uy
        inward = (point[0] - ax) * -uy + (point[1] - ay) * ux
        if 0 <= along <= length and inward >= -overhang and (best is None or inward < best[0]):
            best = (inward, i, along)
    if best is None:
        raise ValueError(f"Click on a slope of the roof {host['id']}")
    inward, edge, along = best
    values = type_values(template, "dormer")
    if roof_type is not None and roof_type != values.get("roof_type", "gable"):
        values.pop("pitch_deg", None)  # the new roof type's own pitch
        values["roof_type"] = roof_type
    if width_mm is not None:
        values["width_mm"] = float(width_mm)
    if window is not None:
        values["window"] = (values.get("window") or {}) if window else None
    record = {
        "kind": "dormer",
        "id": new_id(elements, "dormer"),
        "storey": host["storey"],
        "host": host["id"],
        "edge": edge,
        "offset_mm": round(along, 1),
        "setback_mm": round(inward, 1),
        **values,
    }
    for key, value in DEFAULT_TYPES["dormer"].items():
        record.setdefault(key, value)
    record.setdefault("window", {})
    if record["window"] is not None:
        record["window"] = fitted_window(record)
    return record


# A dormer window's defaults (models.DormerWindow), which fitted_window shrinks to fit.
DORMER_WINDOW = {"width_mm": 1000.0, "height_mm": 1100.0, "sill_mm": 300.0}


def fitted_window(dormer):
    """A dormer's window with the sizes it leaves to its type's defaults made to fit its front:
    no wider than between its cheeks less 100 mm each side, and its head 100 mm under the
    front's eave, its sill lowered first (to 150) and then its height. Sizes the window gives
    stay as they are, so a window that can't fit is still refused."""
    window = dict(dormer.get("window") or {})
    clear = dormer.get("width_mm", 1800) - 2 * dormer.get("wall_thickness_mm", 150) - 200
    front = dormer.get("front_height_mm", 1500) - 100
    if "width_mm" not in window and DORMER_WINDOW["width_mm"] > clear:
        window["width_mm"] = round(max(300.0, clear), 1)
    sill = window.get("sill_mm", DORMER_WINDOW["sill_mm"])
    height = window.get("height_mm", DORMER_WINDOW["height_mm"])
    if sill + height > front and "sill_mm" not in window:
        sill = window["sill_mm"] = max(150.0, front - height)
    if sill + height > front and "height_mm" not in window:
        window["height_mm"] = round(max(300.0, front - sill), 1)
    return window


def dormer_outline(record, host):
    """A dormer's outline in plan for a preview: its front's outer face across its width, and
    its cheeks running up the slope about as far as its roof reaches at the host's pitch (exact
    only on one pitch: the build works the slope out from the roof itself)."""
    from tetragon.dormers import dormer_frame, host_pitch_deg

    (ox, oy), (ux, uy), (vx, vy) = dormer_frame(record, host)
    half = record.get("width_mm", DEFAULT_TYPES["dormer"]["width_mm"]) / 2
    height = record.get("front_height_mm", DEFAULT_TYPES["dormer"]["front_height_mm"])
    kind = record.get("roof_type", "gable")
    pitch = record.get("pitch_deg", {"flat": 0, "shed": 15}.get(kind, 35))
    rise = math.tan(math.radians(host_pitch_deg(host) or 45))
    tilt = math.tan(math.radians(pitch))
    if kind == "shed":
        depth = height / max(rise - tilt, 0.05)
    else:
        depth = (height + (half * tilt if kind != "flat" else 0)) / max(rise, 0.05)

    def at(a, b):
        return (ox + a * ux + b * vx, oy + a * uy + b * vy)

    return [at(-half, depth), at(-half, 0), at(half, 0), at(half, depth)]


def floor(elements, outline, storey, template=None):
    """A new floor (slab) from a sketched boundary. Its top is at the level, as Revit's floor
    is, unless its type places it otherwise."""
    if len(outline) < 3:
        raise ValueError("A floor needs at least three boundary points")
    values = type_values(template, "slab")
    record = {
        "kind": "slab",
        "id": new_id(elements, "slab"),
        "storey": storey,
        "outline": [[float(x), float(y)] for x, y in outline],
        **values,
    }
    record.setdefault("thickness_mm", 200.0)
    if template is None or "base_mm" not in (template or {}):
        record["base_mm"] = -float(record["thickness_mm"])
    else:
        record["base_mm"] = float(template["base_mm"])
    return record


def floor_placed(project, storey_id, wall_ids=None, outline=None, like_id=None, thickness_mm=None):
    """Revit's Floor on storey_id, its boundary by Pick Walls (wall_ids around it in order,
    each corner where one wall's centre line meets the next's, outline_from_walls) or sketched
    (`outline`, [[x, y], ...] local mm), one of the two. `like_id` names a floor whose type it
    takes, else the default; `thickness_mm` changes its thickness, keeping its top where the
    type puts it (at the level by default). Returns the new floor record."""
    if not any(s["id"] == storey_id for s in project["storeys"]):
        raise ValueError(f"There is no level {storey_id}")
    if (wall_ids is None) == (outline is None):
        raise ValueError("Give the floor's walls in order (wall_ids) or its outline, not both")
    elements = project["elements"]
    by_id = {e["id"]: e for e in elements}
    if wall_ids is not None:
        missing = [i for i in wall_ids if by_id.get(i, {}).get("kind") != "wall"]
        if missing:
            raise ValueError(f"These are not walls: {', '.join(missing)}")
        outline = outline_from_walls([by_id[i] for i in wall_ids])
    template = None
    if like_id is not None:
        template = by_id.get(like_id)
        if template is None or template["kind"] != "slab":
            raise ValueError(f"{like_id} is not a floor")
    record = floor(elements, outline, storey_id, template)
    if thickness_mm is not None:
        record["base_mm"] += record["thickness_mm"] - float(thickness_mm)
        record["thickness_mm"] = float(thickness_mm)
    return record


def roof(
    elements, first, second, third, storey, template=None, eaves_mm=3000.0, rafter_cut="plumb"
):
    """A new roof on a rectangular footprint: `first` to `second` is one edge (its length and
    direction), `third` gives the width to either side, as Revit's Roof by Footprint sketches
    it. `rafter_cut` is Revit's Rafter Cut at its eaves (Roof.rafter_cut)."""
    dx, dy = second[0] - first[0], second[1] - first[1]
    length = math.hypot(dx, dy)
    if length < 1:
        raise ValueError("A roof's footprint needs two different corners")
    ux, uy = dx / length, dy / length
    width = (third[0] - first[0]) * -uy + (third[1] - first[1]) * ux
    if abs(width) < 1:
        raise ValueError("A roof's footprint needs a width")
    origin = first if width > 0 else (first[0] - uy * width, first[1] + ux * width)
    record = {
        "kind": "roof",
        "id": new_id(elements, "roof"),
        "storey": storey,
        "origin": [round(origin[0], 3), round(origin[1], 3)],
        "length_mm": round(length, 3),
        "width_mm": round(abs(width), 3),
        "rotation_deg": round(math.degrees(math.atan2(uy, ux)), 6),
        "eaves_mm": float(eaves_mm),
        **type_values(template, "roof"),
    }
    if rafter_cut != "plumb" and (record.get("pitch_deg", 35) > 0 or record.get("profile")):
        record["rafter_cut"] = rafter_cut
    return record


def walls_in_order(walls, tolerance_mm=None):
    """The walls in the order a run passes them, each meeting the next end to end or at a
    corner: as given, if they already run so, else chained from a wall with a free end (or the
    first, round a loop). Walls meet where an end of each lies within `tolerance_mm` (default:
    the thicker wall's thickness) of the other's end or of where their centre lines cross. A
    ValueError where they branch or break."""
    walls = list(walls)
    if len(walls) < 2:
        return walls

    def meet(a, b):
        reach = tolerance_mm
        if reach is None:
            reach = max(a["thickness_mm"], b["thickness_mm"])
        ends = [(a[k], b[j]) for k in ("start", "end") for j in ("start", "end")]
        if any(math.dist(p, q) <= reach for p, q in ends):
            return True
        crossing = line_crossing(a, b)
        return (
            crossing is not None
            and any(math.dist(a[k], crossing) <= reach for k in ("start", "end"))
            and any(math.dist(b[k], crossing) <= reach for k in ("start", "end"))
        )

    if all(meet(a, b) for a, b in zip(walls, walls[1:], strict=False)):
        return walls
    links = {w["id"]: [o for o in walls if o["id"] != w["id"] and meet(w, o)] for w in walls}
    if any(len(found) > 2 for found in links.values()):
        raise ValueError("The walls branch: pass them in order along the run")
    start = next((w for w in walls if len(links[w["id"]]) == 1), walls[0])
    order, seen = [start], {start["id"]}
    while len(order) < len(walls):
        following = [o for o in links[order[-1]["id"]] if o["id"] not in seen]
        if not following:
            gap, near, far = min(
                (math.dist(a[k], b[j]), a["id"], b["id"])
                for a in order
                for b in walls
                if b["id"] not in seen
                for k in ("start", "end")
                for j in ("start", "end")
            )
            raise ValueError(
                f"The walls don't run on from one to the next: the ends of {near} and {far} are "
                f"{gap:.0f} mm apart. Move them together, or leave out the walls beyond the gap"
            )
        order.append(following[0])
        seen.add(following[0]["id"])
    return order


def walls_in_ring(elements, storey):
    """The standing walls of `storey`, in order, where they make one ring. A ValueError naming
    them where they don't, as where a partition divides the storey."""
    walls = [
        e
        for e in elements
        if e["kind"] == "wall"
        and e["storey"] == storey
        and e.get("phase_demolished", "none") == "none"
    ]
    try:
        order = walls_in_order(walls)
        corners = outline_from_walls(order)
        for i, corner in enumerate(corners):
            for wall in (order[i], order[(i + 1) % len(order)]):
                reach = max(order[i]["thickness_mm"], order[(i + 1) % len(order)]["thickness_mm"])
                if min(math.dist(corner, wall[k]) for k in ("start", "end")) > reach:
                    raise ValueError
    except ValueError:
        named = ", ".join(w["id"] for w in walls[:20]) or "none"
        raise ValueError(
            f"{storey}'s walls don't make one ring, so give the ones around it (wall_ids) or an "
            f"outline. Its walls: {named}"
        ) from None
    return order


def roof_by_walls(elements, walls, storey, template=None, overhang_mm=600.0, rafter_cut="plumb"):
    """Revit's Roof by Footprint with Pick Walls: a roof over the outer faces of `walls`,
    picked around it in order, every edge defining slope, running `overhang_mm` out past them.
    Its underside meets the highest wall top at the walls' outer faces. As Revit offers when
    the roof is finished, the walls are attached to it: each is capped by the roof and raised
    to reach it, so gables and knee walls follow the slopes.

    Returns (the roof's record, the walls' records); a ValueError if the walls make no roof."""
    from tetragon.roof_skeleton import height, skeleton

    centre = outline_from_walls(walls)  # corner i: where wall i meets wall i + 1
    count = len(walls)
    area = sum(
        a[0] * b[1] - b[0] * a[1] for a, b in zip(centre, centre[1:] + centre[:1], strict=True)
    )
    if abs(area) < 1:
        raise ValueError("The walls picked enclose no area")
    turn = 1 if area > 0 else -1
    lines = []
    for i, wall in enumerate(walls):  # wall i runs from corner i - 1 to corner i
        (x1, y1), (x2, y2) = centre[i - 1], centre[i]
        size = math.hypot(x2 - x1, y2 - y1)
        if size < 1:
            raise ValueError(f"Wall {wall['id']} has no length between its neighbours")
        out = wall["thickness_mm"] / 2 / size * turn  # its outer face, away from the inside
        lines.append(((x1 + (y2 - y1) * out, y1 - (x2 - x1) * out), (x2 - x1, y2 - y1)))
    outline = []  # point i starts wall i's face: picked anticlockwise, edge i is wall i's
    for i in range(count):
        (ax, ay), (adx, ady) = lines[i - 1]
        (bx, by), (bdx, bdy) = lines[i]
        cross = adx * bdy - ady * bdx
        if abs(cross) < 1e-9:
            raise ValueError(f"Walls {walls[i - 1]['id']} and {walls[i]['id']} run in line")
        t = ((bx - ax) * bdy - (by - ay) * bdx) / cross
        outline.append([round(ax + t * adx, 3) + 0.0, round(ay + t * ady, 3) + 0.0])
    if turn < 0:
        outline.reverse()
    values = type_values(template, "roof")
    values.pop("roof_type", None)
    flat = values.get("pitch_deg", 35) == 0 and not values.get("profile")
    pitch = math.radians(values.get("pitch_deg", 35))
    thickness = values.get("thickness_mm", 200)
    knees = values.get("profile") or []
    slope = math.atan2(knees[0][1], knees[0][0]) if knees else pitch
    top = max(w.get("base_mm", 0) + w["height_mm"] for w in walls)
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    record = {
        **values,
        "kind": "roof",
        "id": new_id(elements, "roof"),
        "storey": storey,
        "roof_type": "outline",
        "origin": [0.0, 0.0],
        "rotation_deg": 0.0,
        "outline": outline,
        "pitch_deg": values.get("pitch_deg", 35),
        "thickness_mm": thickness,
        "length_mm": round(max(xs) - min(xs), 3),
        "width_mm": round(max(ys) - min(ys), 3),
        "eaves_mm": round(top + thickness / math.cos(slope), 3),
        "overhang_mm": float(overhang_mm),
    }
    if rafter_cut != "plumb" and not flat:
        record["rafter_cut"] = rafter_cut
    # The highest the roof reaches over its outline, which the walls are raised to.
    facets = skeleton([tuple(p) for p in outline], [1.0] * count)
    if facets is None:
        raise ValueError("The roof's slopes over these walls would not meet")
    reach = max(t for facet in facets.values() for _, _, t in facet)
    rise = height(reach, [(0.0, 0.0), *map(tuple, knees)], math.tan(pitch)) if not flat else 0
    attached = []
    for wall in walls:
        caps = list(dict.fromkeys([*wall.get("cap_by", []), record["id"]]))
        needed = record["eaves_mm"] + rise - wall.get("base_mm", 0)
        attached.append(
            {**wall, "cap_by": caps, "height_mm": max(wall["height_mm"], round(needed + 1, 1))}
        )
    return record, attached


def moved(element, dx, dy, host=None):
    """An element moved by (dx, dy) in plan. A door or window moves along its host wall (given
    as `host`), as Revit moves hosted elements, and stays inside it; a dormer moves on its
    roof's slope: along its eave, its centre kept on the edge, and in from it."""
    record = dict(element)
    kind = record["kind"]
    if kind == "wall":
        record["start"] = [record["start"][0] + dx, record["start"][1] + dy]
        record["end"] = [record["end"][0] + dx, record["end"][1] + dy]
    elif kind in ("slab", "ceiling", "form"):
        record["outline"] = [[x + dx, y + dy] for x, y in record["outline"]]
        if record.get("top_outline"):  # a blend's top
            record["top_outline"] = [[x + dx, y + dy] for x, y in record["top_outline"]]
        if record.get("axis"):  # a revolution's axis
            record["axis"] = [record["axis"][0] + dx, record["axis"][1] + dy]
        if kind != "form":
            record["openings"] = [
                [[x + dx, y + dy] for x, y in hole] for hole in record.get("openings", [])
            ]
        for key in ("drain", "drains"):  # its drains go with it
            if record.get(key):
                found = record[key] if key == "drains" else [record[key]]
                moved_drains = [
                    {**d, "point": [d["point"][0] + dx, d["point"][1] + dy]} for d in found
                ]
                record[key] = moved_drains if key == "drains" else moved_drains[0]
    elif kind in ("roof", "balcony"):
        record["origin"] = [record["origin"][0] + dx, record["origin"][1] + dy]
    elif kind in ("column", "fixture"):
        record["position"] = [record["position"][0] + dx, record["position"][1] + dy]
    elif kind in ("sweep", "cornice", "gutter", "railing"):
        record["path"] = [[x + dx, y + dy, z] for x, y, z in record["path"]]
    elif kind == "stair":
        record["runs"] = [
            {**run, "origin": [run["origin"][0] + dx, run["origin"][1] + dy]}
            for run in record["runs"]
        ]
        record["landings"] = [
            {**landing, "outline": [[x + dx, y + dy] for x, y in landing["outline"]]}
            for landing in record.get("landings", [])
        ]
    elif kind in ("window", "door") and host is not None:
        length = math.dist(host["start"], host["end"])
        ux = (host["end"][0] - host["start"][0]) / length
        uy = (host["end"][1] - host["start"][1]) / length
        along = dx * ux + dy * uy
        record["offset_mm"] = round(
            max(0.0, min(length - record["width_mm"], record["offset_mm"] + along)), 1
        )
    elif kind == "paint" and record.get("outline_mm"):  # a split face's plan outline
        record["outline_mm"] = [[x + dx, y + dy] for x, y in record["outline_mm"]]
    elif kind == "dormer" and host is not None:
        from tetragon.dormers import dormer_frame, roof_edges

        _, (ux, uy), (vx, vy) = dormer_frame(record, host)
        length = math.dist(*roof_edges(host)[record["edge"]])
        offset = record["offset_mm"] + dx * ux + dy * uy
        record["offset_mm"] = round(max(0.0, min(length, offset)), 1)
        record["setback_mm"] = round(record.get("setback_mm", 0) + dx * vx + dy * vy, 1)
    return record


def moved_all(elements, ids, dx, dy):
    """The records of `ids` moved by (dx, dy). Openings whose host moves with them keep their
    offset; the others slide along their host. A split face's outline goes with its host."""
    ids = set(ids)
    by_id = {e["id"]: e for e in elements}
    out = []
    for element in elements:
        if element["id"] not in ids and not following_paint(element, ids):
            continue
        hosted = element["kind"] in ("window", "door", "dormer")
        if hosted and element.get("host") in ids:
            out.append(dict(element))  # its offset is along its host, which moves with it
            continue
        out.append(moved(element, dx, dy, by_id.get(element.get("host"))))
    return out


def following_paint(element, ids):
    """Whether `element` is a split face drawn in plan (a floor's, roof's or ceiling's paint
    with an outline) on one of `ids`: it moves, turns and mirrors with its host."""
    return (element["kind"] == "paint" and bool(element.get("outline_mm"))
            and element["host"] in ids and element["id"] not in ids)  # fmt: skip


def copied(elements, ids, dx, dy):
    """Copies of `ids`, moved by (dx, dy), with new ids. Copied openings go into the copy of
    their host if it is copied too; trims and caps between copies follow the copies."""
    ids = [e["id"] for e in elements if e["id"] in set(ids)]
    renamed = fresh_ids(elements, [e for e in elements if e["id"] in set(ids)])
    out = []
    for record in moved_all(elements, ids, dx, dy):
        if record["id"] not in renamed:
            continue  # a split face following its host: the copy is the host's alone
        record["id"] = renamed[record["id"]]
        record.pop("name", None)
        record.pop("group", None)  # a copy of a group's member is not in the group
        copy_unpinned(record)
        if record.get("host") in renamed:
            record["host"] = renamed[record["host"]]
        for key in ("trim_by", "cap_by", "base_by"):
            if key in record:
                record[key] = [renamed.get(i, i) for i in record[key]]
        out.append(record)
    return out


def fresh_ids(elements, records):
    """New ids for copies of these records: the next free id of each kind, and a stair's
    parts together under the next free stair's name (stair_<n>_…)."""
    known = list(elements)
    taken = {e["id"] for e in elements}
    renamed, stairs_renamed = {}, {}
    for record in records:
        stair = stair_of(record["id"])
        if stair is not None:
            if stair not in stairs_renamed:
                n = 1
                while any(i == f"stair_{n}" or i.startswith(f"stair_{n}_") for i in taken):
                    n += 1
                stairs_renamed[stair] = f"stair_{n}"
                taken.add(f"stair_{n}_")
            renamed[record["id"]] = stairs_renamed[stair] + record["id"][len(stair) :]
        else:
            renamed[record["id"]] = new_id(known, record["kind"])
        known.append({"id": renamed[record["id"]], "kind": record["kind"]})
        taken.add(renamed[record["id"]])
    return renamed


# ---------------------------------------------------------------- paste to levels

# Fields that say where an element is rather than what it is: a pasted copy differs in these.
PLACE_FREE = {"id", "name", "storey", "host", "trim_by", "cap_by", "base_by"}


def _same_wall(a, b):
    """Whether two walls stand on the same centre line, either way round (within 1 mm)."""
    ends = (tuple(a["start"]), tuple(a["end"]))
    return all(
        math.dist(p, q) <= 1 for p, q in zip(ends, (b["start"], b["end"]), strict=True)
    ) or all(math.dist(p, q) <= 1 for p, q in zip(ends, (b["end"], b["start"]), strict=True))


def _wall_in_place(elements, wall, level):
    """The wall on `level` standing where `wall` stands, the same way round, or None."""
    for other in elements:
        if (
            other["kind"] == "wall"
            and other["storey"] == level
            and math.dist(other["start"], wall["start"]) <= 1
            and math.dist(other["end"], wall["end"]) <= 1
        ):
            return other
    return None


def _host_in_place(elements, opening, host, level):
    """The wall on `level` a door or window of `host` goes into, at the same point: one on the
    same line running the same way that takes its whole width. (wall, offset) or None."""
    length = math.dist(host["start"], host["end"])
    ux, uy = (
        (host["end"][0] - host["start"][0]) / length,
        (host["end"][1] - host["start"][1]) / length,
    )
    left = (
        host["start"][0] + ux * opening["offset_mm"],
        host["start"][1] + uy * opening["offset_mm"],
    )
    for other in elements:
        if other["kind"] != "wall" or other["storey"] != level:
            continue
        span = math.dist(other["start"], other["end"])
        if span < 1:
            continue
        vx, vy = (
            (other["end"][0] - other["start"][0]) / span,
            (other["end"][1] - other["start"][1]) / span,
        )
        if ux * vx + uy * vy < 0.9999:
            continue  # another direction, or the same line the other way round
        dx, dy = left[0] - other["start"][0], left[1] - other["start"][1]
        if abs(dx * vy - dy * vx) > 1:
            continue  # not on its centre line
        offset = round(dx * vx + dy * vy, 1)
        if offset >= -0.05 and offset + opening["width_mm"] <= span + 0.05:
            return other, max(0.0, offset)
    return None


def _standing(present, record):
    """The element of `present` that is the same as `record`, where it stands, or None."""
    fields = {k: v for k, v in record.items() if k not in PLACE_FREE}
    for e in present:
        if (
            e["kind"] == record["kind"]
            and {k: v for k, v in e.items() if k not in PLACE_FREE} == fields
            and (record["kind"] != "wall" or _same_wall(e, record))
            and e.get("host") == record.get("host")
        ):
            return e
    return None


def top_moved(project, record, source, level):
    """A wall copied from level `source` to `level` with its Top Constraint moved by as many
    levels, as Revit's paste moves it; with no level there, Unconnected at its height."""
    if not record.get("top_storey"):
        return record
    order = [s["id"] for s in sorted(project["storeys"], key=lambda s: s["elevation_mm"])]
    index = order.index(record["top_storey"]) + order.index(level) - order.index(source)
    if 0 <= index < len(order) and index > order.index(level):
        record["top_storey"] = order[index]
    else:
        record.pop("top_storey", None)
        record.pop("top_offset_mm", None)
    return record


def pasted_to_levels(project, ids, level_ids):
    """Revit's Paste Aligned to Selected Levels: copies of `ids` (all of one level) in the same
    place on each level of `level_ids`, with new ids. A door or window copied without its wall
    goes into the wall standing in its wall's place there, the same way round, at the same
    point; a wall's join (trim_by, cap_by) to a wall left behind goes to the wall in that
    wall's place there, and other joins to elements left behind are dropped. What already
    stands there, the same, is not pasted again.

    Returns (records, skipped): the new elements, and [(id, level id, reason)] for the copies
    that could not be placed."""
    elements = project["elements"]
    chosen = [e for e in elements if e["id"] in set(ids)]
    levels = {s["id"]: s for s in project["storeys"]}
    if not chosen:
        raise ValueError("Copy elements to the clipboard first")
    sources = {e["storey"] for e in chosen}
    if len(sources) != 1:
        raise ValueError("Copy elements of one level to paste them aligned to other levels")
    (source,) = sources
    by_id = {e["id"]: e for e in elements}
    out, skipped = [], []
    for level in level_ids:
        if level not in levels:
            raise ValueError(f"No level {level}")
        if level == source:
            continue
        present = [e for e in elements + out if e["storey"] == level]
        records = copied(elements + out, [e["id"] for e in chosen], 0, 0)
        renamed = {e["id"]: r["id"] for e, r in zip(chosen, records, strict=True)}
        placed = {}
        for original, record in zip(chosen, records, strict=True):
            record["storey"] = level
            top_moved(project, record, source, level)
            if record["kind"] in ("window", "door") and original["host"] not in renamed:
                found = _host_in_place(present, original, by_id[original["host"]], level)
                if found is None:
                    skipped.append((original["id"], level, "no wall in its wall's place"))
                    continue
                record["host"], record["offset_mm"] = found[0]["id"], found[1]
            for key in ("trim_by", "cap_by", "base_by"):
                if key not in record:
                    continue
                refs = []
                for ref, old in zip(record[key], original[key], strict=True):
                    if old in renamed:
                        refs.append(ref)
                    elif by_id.get(old, {}).get("kind") == "wall":
                        there = _wall_in_place(present, by_id[old], level)
                        if there is not None:
                            refs.append(there["id"])
                record[key] = refs
            placed[original["id"]] = record

        # What stands there already is not pasted again; the copies refer to it instead.
        alias = {}
        for original_id, record in list(placed.items()):
            there = None if record["kind"] in ("window", "door") else _standing(present, record)
            if there is not None:
                alias[record["id"]] = there["id"]
                skipped.append((original_id, level, f"{there['id']} stands there already"))
                del placed[original_id]
        for original_id, record in list(placed.items()):
            if record.get("host") in alias:
                record["host"] = alias[record["host"]]
            for key in ("trim_by", "cap_by", "base_by"):
                if key in record:
                    record[key] = [alias.get(ref, ref) for ref in record[key]]
            there = _standing(present, record) if record["kind"] in ("window", "door") else None
            if there is not None:
                skipped.append((original_id, level, f"{there['id']} stands there already"))
                del placed[original_id]
        out.extend(placed.values())
    return out, skipped


def pasted_at(project, ids, level, dx, dy):
    """Revit's Paste from Clipboard (Ctrl+V): copies of `ids` (all of one level) moved by
    (dx, dy) onto `level`. On their own level they are copied as Copy (CO) copies them. On
    another, a door or window copied without its wall goes into the wall of that level standing
    where its wall would be moved to, the same way round; joins (trim_by, cap_by) to elements
    left behind are dropped. Returns (records, skipped) as pasted_to_levels does."""
    elements = project["elements"]
    chosen = [e for e in elements if e["id"] in set(ids)]
    if not chosen:
        raise ValueError("Copy elements to the clipboard first")
    sources = {e["storey"] for e in chosen}
    if len(sources) != 1:
        raise ValueError("Copy elements of one level to paste them")
    if level not in {s["id"] for s in project["storeys"]}:
        raise ValueError(f"No level {level}")
    records = copied(elements, [e["id"] for e in chosen], dx, dy)
    if level in sources:
        return records, []
    by_id = {e["id"]: e for e in elements}
    renamed = {e["id"]: r["id"] for e, r in zip(chosen, records, strict=True)}
    present = [e for e in elements if e["storey"] == level]
    out, skipped = [], []
    for original, record in zip(chosen, records, strict=True):
        record["storey"] = level
        top_moved(project, record, original["storey"], level)
        if record["kind"] in ("window", "door") and original["host"] not in renamed:
            host = by_id[original["host"]]
            moved_host = {
                **host,
                "start": [host["start"][0] + dx, host["start"][1] + dy],
                "end": [host["end"][0] + dx, host["end"][1] + dy],
            }
            found = _host_in_place(present, original, moved_host, level)
            if found is None:
                skipped.append((original["id"], level, "no wall where its wall would go"))
                continue
            record["host"], record["offset_mm"] = found[0]["id"], found[1]
        for key in ("trim_by", "cap_by", "base_by"):
            if key in record:
                record[key] = [
                    ref
                    for ref, old in zip(record[key], original[key], strict=True)
                    if old in renamed
                ]
        out.append(record)
    return out, skipped


def plan_outlines(elements, ids):
    """What Paste shows of `ids` under the cursor, as Revit's paste preview: each wall's two
    faces and ends, each door's or window's jambs, and the outline of anything else that has
    one (floors, roofs, rooms). Plan polylines."""
    by_id = {e["id"]: e for e in elements}
    lines = []
    for element in (e for e in elements if e["id"] in set(ids)):
        if element["kind"] == "wall":
            left, right = element_lines(element)
            lines.append([left[0], left[1], right[1], right[0], left[0]])
        elif element["kind"] in ("window", "door"):
            lines += [list(line) for line in element_lines(element, by_id.get(element["host"]))]
        elif element["kind"] in ("column", "fixture"):  # a fixture's footprint is a rectangle
            outline = column_outline(element)
            lines.append([*outline, outline[0]])
        elif element["kind"] == "railing":
            lines.append([tuple(p[:2]) for p in element["path"]])
        elif element.get("outline"):
            outline = [tuple(p) for p in element["outline"]]
            lines.append([*outline, outline[0]])
    return lines


# ---------------------------------------------------------------- annotation


def annotation_id(drawing, prefix):
    taken = {a["id"] for a in drawing.get("annotations", [])}
    n = 1
    while f"{prefix}_{n}" in taken:
        n += 1
    return f"{prefix}_{n}"


def annotatable(drawing):
    """Why a view's drawing can't take annotations, or None. Tetragon draws them on
    architectural sheets only."""
    if drawing.get("detail") != "architectural":
        return (
            f"{drawing['title']} is an outline sheet: set its Detail to architectural to "
            "annotate it"
        )
    return None


def in_view(drawing, point, depth):
    """A point in a view's frame (tetragon.detailing.view_frame: a plan point in a plan; across
    and up in a section or elevation) as the model point it annotates, `depth` along the view:
    a plan's height, a section's or elevation's position."""
    from tetragon.detailing import view_frame

    return [float(v) for v in view_frame(drawing)[1]((float(point[0]), float(point[1])), depth)]


def dimension(drawing, start, end, z=0.0):
    """The drawing with an aligned dimension between two points in the view (in_view; `z` its
    depth); the sheet labels it with its length."""
    if math.dist(start[:2], end[:2]) < 1:
        raise ValueError("A dimension needs two different points")
    annotation = {
        "id": annotation_id(drawing, "dimension"),
        "kind": "dimension",
        "space": "model",
        "points": [in_view(drawing, start, z), in_view(drawing, end, z)],
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def wall_dimension_string(
    elements, drawing, wall, openings="widths", intersecting=True, offset_mm=1000.0
):
    """Revit's Aligned Dimension picking Entire Walls: one associative dimension string along a
    straight wall of a plan, `offset_mm` out past its exterior face (negative: past its interior
    face). Its references (tetragon.dimension_refs), in order along the wall:

    - each end: the face of the wall it meets there, the outer one at a corner (the overall
      dimension a facade takes) and the near one where it stops against a wall's side; its own
      end where it meets none;
    - with `intersecting`, the centre line of each wall that meets or crosses it in between;
    - its doors and windows: both jambs ("widths"), their centres ("centers") or none (None).

    Each point follows its reference when the walls and openings move. The annotation, or a
    ValueError where it measures nothing."""
    from tetragon import wall_arcs
    from tetragon.dimension_refs import _wall_line

    if wall["kind"] != "wall" or wall_arcs.is_curved(wall):
        raise ValueError(f"{wall['id']}: Entire Walls dimensions a straight wall")
    if openings not in ("widths", "centers", None):
        raise ValueError("Openings are dimensioned by their widths, their centers or not")
    ux, uy, length = _unit(wall)
    x0, y0 = wall["start"]
    level = [e for e in elements if e["kind"] == "wall" and e["id"] != wall["id"]
             and e["storey"] == wall["storey"] and not wall_arcs.is_curved(e)]  # fmt: skip

    def crossing(line):
        """Where a plan line ((x, y), (x, y)) meets the wall's centre line: its distance along."""
        (ax, ay), (bx, by) = line
        dx, dy = bx - ax, by - ay
        det = ux * dy - uy * dx
        if abs(det) < 1e-9:
            return None
        return ((ax - x0) * dy - (ay - y0) * dx) / det

    stops = []  # (distance along, reference)
    middle = length / 2
    for end, at in (("start", 0.0), ("end", length)):
        point = (x0 + ux * at, y0 + uy * at)
        meeting = [o for o in level if not _parallel(wall, o) and _on_line(o, point)]
        if not meeting:
            stops.append((at, {"element_id": wall["id"], "anchor": end}))
            continue
        other = meeting[0]
        corner = any(math.dist(point, o) <= JOIN_MM for o in (other["start"], other["end"]))
        faces = [(crossing(_wall_line(other, side)), name)
                 for side, name in ((1, "interior_face"), (-1, "exterior_face"))]  # fmt: skip
        faces = [(t, name) for t, name in faces if t is not None]
        # At a corner, the face away from the wall's middle (outside it); against a wall's
        # side, the face toward it.
        t, name = (max if corner else min)(faces, key=lambda f: abs(f[0] - middle))
        stops.append((t, {"element_id": other["id"], "anchor": name}))
    if intersecting:
        ends = {r["element_id"] for _, r in stops}
        for other in level:
            if other["id"] in ends or _parallel(wall, other):
                continue
            meet = line_crossing(wall, other)
            if meet is None or not _on_line(other, meet) or not _on_line(wall, meet):
                continue
            t = _along(wall, meet)[1]
            if 1 < t < length - 1:
                stops.append((t, {"element_id": other["id"], "anchor": "centre"}))
    if openings:
        anchors = ("left", "right") if openings == "widths" else ("centre",)
        for opening in elements:
            if opening["kind"] not in ("window", "door") or opening.get("host") != wall["id"]:
                continue
            for name in anchors:
                share = {"left": 0.0, "right": 1.0, "centre": 0.5}[name]
                stops.append((opening["offset_mm"] + share * opening["width_mm"],
                              {"element_id": opening["id"], "anchor": name}))  # fmt: skip
    stops.sort(key=lambda s: s[0])
    kept = []
    for t, reference in stops:
        if kept and t - kept[-1][0] < 1:
            continue
        kept.append((t, reference))
    if len(kept) < 2:
        raise ValueError(f"{wall['id']} has nothing to dimension")
    # The string's line, out past the face: Tetragon's exterior is the wall's right.
    side = -1 if offset_mm >= 0 else 1
    out = side * (wall["thickness_mm"] / 2 + abs(float(offset_mm)))
    nx, ny = -uy * out, ux * out
    points = [in_view(drawing, (round(x0 + ux * t + nx, 3), round(y0 + uy * t + ny, 3)), 0.0)
              for t, _ in kept]  # fmt: skip
    return {"id": annotation_id(drawing, "dimension"), "kind": "dimension", "space": "model",
            "points": points, "references": [r for _, r in kept],
            "element_id": wall["id"]}  # fmt: skip


def walls_dimensioned(
    project, drawing, wall_ids=None, openings="widths", intersecting=True, offset_mm=1000.0
):
    """A floor plan with an Entire Walls dimension string (wall_dimension_string) along each of
    `wall_ids`, or, left out, each exterior wall of its level (not interior walls): the plan's
    exterior dimensions, as Revit's are drawn. (drawing, [annotation ids])."""
    if drawing.get("kind") != "plan":
        raise ValueError(f"{drawing['title']} isn't a floor plan: Entire Walls dimensions plans")
    reason = annotatable(drawing)
    if reason:
        raise ValueError(reason)
    elements = project["elements"]
    if wall_ids is None:
        level = plan_level(project["storeys"], drawing.get("position_mm", 0))
        if level is None:
            raise ValueError(f"{drawing['title']} cuts below every level")
        from tetragon import wall_arcs

        walls = [e for e in elements if e["kind"] == "wall" and e["storey"] == level["id"]
                 and e.get("role") != "interior" and not wall_arcs.is_curved(e)]  # fmt: skip
    else:
        by_id = {e["id"]: e for e in elements}
        missing = [i for i in wall_ids if i not in by_id or by_id[i]["kind"] != "wall"]
        if missing:
            raise ValueError(f"No walls {missing}")
        walls = [by_id[i] for i in wall_ids]
    if not walls:
        raise ValueError(f"{drawing['title']} has no walls to dimension")
    added = []
    for wall in walls:
        annotation = wall_dimension_string(elements, drawing, wall, openings, intersecting,
                                           offset_mm)  # fmt: skip
        drawing = {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}
        added.append(annotation["id"])
    return drawing, added


def dimension_added(drawing, annotation_id, point):
    """The drawing with a reference added to a dimension string, as Revit's Aligned Dimension
    takes one click after another: `point`, a model point, squared onto the string's line,
    between the references it falls between or past either end. A point already dimensioned
    is refused."""
    annotation = next((a for a in drawing.get("annotations", []) if a["id"] == annotation_id), None)
    if annotation is None or annotation["kind"] != "dimension":
        raise ValueError(f"No dimension {annotation_id} on {drawing['title']}")
    points = [list(map(float, p)) for p in annotation["points"]]
    start, end = points[0], points[-1]
    length = math.dist(start, end)
    unit = [(b - a) / length for a, b in zip(start, end, strict=True)]
    point = [float(v) for v in point] + [start[2]] * (3 - len(point))
    t = sum((p - s) * u for p, s, u in zip(point, start, unit, strict=True))
    along = [sum((p[i] - start[i]) * unit[i] for i in range(3)) for p in points]
    if min(abs(t - a) for a in along) < 1:
        raise ValueError("That point is dimensioned already")
    squared = [round(s + t * u, 3) for s, u in zip(start, unit, strict=True)]
    index = sum(a < t for a in along)
    points.insert(index, squared)
    changed = {**annotation, "points": points}
    if annotation.get("references") is not None:
        refs = list(annotation["references"])
        refs.insert(index, None)
        changed["references"] = refs
    return {
        **drawing,
        "annotations": [
            changed if a["id"] == annotation_id else a for a in drawing.get("annotations", [])
        ],
    }


def angular_dimension(drawing, first, second, at, z=0.0):
    """The drawing with an angular dimension between two lines, as Revit's Angular Dimension
    places one: `first` and `second` are each a line picked in plan ((x, y), (x, y)) and the
    point the click picked on it, `at` where the arc goes. Its vertex is where the lines meet;
    each reference is its click squared onto its line (or the line's far end, a click on the
    vertex); `at`'s side of the vertex picks which of the four angles it dimensions."""
    from tetragon.detailing import angular

    (p0, p1), (q0, q1) = first[0], second[0]
    d1 = (p1[0] - p0[0], p1[1] - p0[1])
    d2 = (q1[0] - q0[0], q1[1] - q0[1])
    if math.hypot(*d1) < 1 or math.hypot(*d2) < 1:
        raise ValueError("An angular dimension needs two lines, not points")
    if parallel(first[0], second[0]):
        raise ValueError("Pick two lines that aren't parallel to dimension the angle between")
    cross = d1[0] * d2[1] - d1[1] * d2[0]
    t = ((q0[0] - p0[0]) * d2[1] - (q0[1] - p0[1]) * d2[0]) / cross
    vertex = (p0[0] + t * d1[0], p0[1] + t * d1[1])

    def reference(line, picked):
        (x0, y0), (x1, y1) = line
        dx, dy = x1 - x0, y1 - y0
        u = ((picked[0] - x0) * dx + (picked[1] - y0) * dy) / (dx * dx + dy * dy)
        point = (x0 + u * dx, y0 + u * dy)
        if math.dist(point, vertex) < 1:  # a click on the vertex: the line's far end
            point = max(line, key=lambda end: math.dist(end, vertex))
        return point

    points = [vertex, reference(*first), reference(*second), tuple(at[:2])]
    if math.dist(points[3], vertex) < 1:
        raise ValueError("Place the arc away from where the lines meet")
    angular(points)
    annotation = {
        "id": annotation_id(drawing, "angular_dimension"),
        "kind": "angular_dimension",
        "space": "model",
        "points": [[round(float(x), 3), round(float(y), 3), z] for x, y in points],
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def parallel(first, second):
    """Whether two plan lines ((x, y), (x, y)) are too near parallel to make an angle to
    dimension: within PARALLEL_DEG, as Align takes lines to be parallel."""
    (p0, p1), (q0, q1) = first, second
    d1 = (p1[0] - p0[0], p1[1] - p0[1])
    d2 = (q1[0] - q0[0], q1[1] - q0[1])
    cross = d1[0] * d2[1] - d1[1] * d2[0]
    return abs(cross) < math.sin(math.radians(PARALLEL_DEG)) * math.hypot(*d1) * math.hypot(*d2)


def note(drawing, point, text, z=0.0, *, text_type=None, leader=(), align="left"):
    """The drawing with a text note at a point in the view (in_view; `z` its depth): Revit's
    Text, of a text type (detailing.TEXT_TYPES' name: its size, bold and background), with a
    leader to its points (its end, or an elbow then its end), its lines aligned about the
    point."""
    from tetragon.detailing import TEXT_ALIGNS, TEXT_TYPES

    text = "\n".join(line.rstrip() for line in text.strip().splitlines())
    if not text:
        raise ValueError("A note needs text")
    if align not in TEXT_ALIGNS:
        raise ValueError(f"No alignment {align}")
    annotation = {
        "id": annotation_id(drawing, "note"),
        "kind": "note",
        "text": text[:160],
        "space": "model",
        "points": [in_view(drawing, point, z)],
    }
    if text_type is not None:
        found = next((t for t in TEXT_TYPES if t[0] == text_type), None)
        if found is None:
            raise ValueError(f"No text type {text_type}")
        _, annotation["font_mm"], bold, background = found
        if bold:
            annotation["bold"] = True
        if background != "transparent":
            annotation["background"] = background
    if len(leader) > 2:
        raise ValueError("A leader has one or two segments")
    if leader:
        annotation["leader"] = [in_view(drawing, p, z) for p in leader]
    if align != "left":
        annotation["align"] = align
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def tag(drawing, elements, element_id, point=None, z=0.0, label="mark"):
    """The drawing with Revit's tag of an element (dimension_refs.resolve_tag): it shows the
    element's mark, name or width × height as the element is then, at the element's anchor
    plus the offset to `point` (a plan point); with no point, at its default offset
    (dimension_refs.default_offset: an opening's tag clear of its wall). `elements` are the
    project's, with the element (a new one too)."""
    from tetragon.dimension_refs import TAGGABLE, anchor, default_offset

    if drawing.get("kind") != "plan":
        raise ValueError("Tags go on plans")
    by_id = {e["id"]: e for e in elements}
    element = by_id.get(element_id)
    if element is None:
        raise ValueError(f"No element {element_id}")
    if element["kind"] not in TAGGABLE:
        raise ValueError(f"A {element['kind']} can't be tagged")
    at = anchor(by_id, element)
    if at is None:
        raise ValueError(f"{element_id} has no place to tag")
    if point is None:
        ox, oy = default_offset(by_id, element)
        point = (at[0] + ox, at[1] + oy)
    annotation = {
        "id": annotation_id(drawing, "tag"),
        "kind": "tag",
        "space": "model",
        "element_id": element_id,
        "tag_label": label,
        "offset_mm": [round(point[0] - at[0], 1), round(point[1] - at[1], 1)],
        "points": [in_view(drawing, point, z)],
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def region(drawing, points, kind="filled_region", *, fill_pattern=None, fill_color=None,
           line_style="thin", z=0.0):  # fmt: skip
    """The drawing with Revit's Filled Region (or a Masking Region, `kind` "masking_region")
    sketched by its boundary's points in the view (in_view; `z` their depth), closed back to
    the first (a last point on the first is dropped). A filled region takes a fill pattern and
    colour."""
    from tetragon.detailing import DEFAULT_PATTERN, FILL_PATTERNS, LINE_STYLES
    from tetragon.geometry2d import validate_polygon

    ring = [(float(p[0]), float(p[1])) for p in points]
    if len(ring) > 3 and math.dist(ring[0], ring[-1]) < 1:
        ring = ring[:-1]
    if len(ring) < 3:
        raise ValueError("A region needs at least three points")
    if len(ring) > 100:
        raise ValueError("A region's boundary has at most 100 points")
    validate_polygon(ring)
    if line_style not in LINE_STYLES:
        raise ValueError(f"No line style {line_style}")
    annotation = {
        "id": annotation_id(drawing, kind),
        "kind": kind,
        "space": "model",
        "points": [in_view(drawing, p, z) for p in ring],
        "line_style": line_style,
    }
    if kind == "filled_region":
        fill_pattern = fill_pattern or DEFAULT_PATTERN
        if fill_pattern not in FILL_PATTERNS:
            raise ValueError(f"No fill pattern {fill_pattern}")
        annotation.update(fill_pattern=fill_pattern, fill_color=fill_color or "#000000")
    elif kind != "masking_region":
        raise ValueError(f"{kind} is not a region")
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def revision_cloud(drawing, points, revision_id, z=0.0):
    """The drawing with Revit's Revision Cloud round its boundary's points in the view
    (in_view; `z` their depth), closed back to the first (a last point on the first is
    dropped), tagged with a revision of the project (tetragon.revisions)."""
    from tetragon.geometry2d import validate_polygon

    ring = [(float(p[0]), float(p[1])) for p in points]
    if len(ring) > 3 and math.dist(ring[0], ring[-1]) < 1:
        ring = ring[:-1]
    if len(ring) < 3:
        raise ValueError("A revision cloud needs at least three points")
    if len(ring) > 100:
        raise ValueError("A revision cloud's boundary has at most 100 points")
    validate_polygon(ring)
    if not revision_id:
        raise ValueError("A revision cloud needs its revision")
    annotation = {
        "id": annotation_id(drawing, "revision_cloud"),
        "kind": "revision_cloud",
        "space": "model",
        "points": [in_view(drawing, p, z) for p in ring],
        "revision_id": revision_id,
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def detail_line(drawing, points, line_style="thin", z=0.0):
    """The drawing with Revit's Detail Line through points in the view (in_view; `z` their
    depth): a line, a chain's segment, or a rectangle's five corners round."""
    from tetragon.detailing import LINE_STYLES

    if line_style not in LINE_STYLES or line_style == "invisible":
        raise ValueError(f"No line style {line_style} for a detail line")
    path = [(float(p[0]), float(p[1])) for p in points]
    if len(path) < 2 or any(math.dist(a, b) < 1 for a, b in zip(path, path[1:], strict=False)):
        raise ValueError("A detail line needs two different points")
    annotation = {
        "id": annotation_id(drawing, "detail_line"),
        "kind": "detail_line",
        "space": "model",
        "points": [in_view(drawing, p, z) for p in path],
        "line_style": line_style,
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def detail_component(drawing, point, component, rotation_deg=0.0, size=None, z=0.0,
                     families=None):  # fmt: skip
    """The drawing with Revit's Detail Component: a symbol from tetragon.detail_components'
    library, or one of the project's detail families (`families`: family_map), at a point in
    the view (in_view; `z` its depth), turned by `rotation_deg`, at its type's size or `size`
    (along, across; model mm)."""
    _known_component(component, families)
    annotation = {
        "id": annotation_id(drawing, "detail_component"),
        "kind": "detail_component",
        "space": "model",
        "points": [in_view(drawing, point, z)],
        "component": component,
        "rotation_deg": round(float(rotation_deg), 6),
    }
    if size is not None:
        annotation["size_mm"] = [float(size[0]), float(size[1])]
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def _known_component(component, families):
    from tetragon.detail_components import COMPONENTS

    if component not in COMPONENTS and component not in (families or {}):
        names = [*COMPONENTS, *(families or {})]
        raise ValueError(f"No detail component {component}; one of {', '.join(names)}")


def repeating_detail(drawing, start, end, component, spacing=None, size=None, z=0.0,
                     families=None):  # fmt: skip
    """The drawing with Revit's Repeating Detail: a component's symbol (the library's or a
    project detail family's, `families`) laid along the line from `start` to `end` in the view
    (in_view; `z` their depth), on its left, at `spacing` apart (model mm; by default its
    length, and a joint for bricks and blocks)."""
    _known_component(component, families)
    if math.dist(start[:2], end[:2]) < 1:
        raise ValueError("A repeating detail needs two different points")
    annotation = {
        "id": annotation_id(drawing, "repeating_detail"),
        "kind": "repeating_detail",
        "space": "model",
        "points": [in_view(drawing, start, z), in_view(drawing, end, z)],
        "component": component,
    }
    if size is not None:
        annotation["size_mm"] = [float(size[0]), float(size[1])]
    if spacing is not None:
        annotation["spacing_mm"] = float(spacing)
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def legend(drawing, point, entries=None, title="Legend", z=0.0, families=None):
    """The drawing with Revit's Legend, its top left corner at a point in the view (in_view;
    `z` its depth): its rows `entries` ({"symbol", "label", ...}: tetragon.models.LegendEntry),
    by default the rows keying what the view draws (tetragon.legends.entries_for), under
    `title`."""
    from tetragon.legends import entries_for

    rows = entries_for(drawing, families) if entries is None else [dict(e) for e in entries]
    if not rows:
        raise ValueError(
            f"{drawing['title']} draws no filled regions, detail lines or detail components to "
            "key: give the legend its rows"
        )
    if len(rows) > 40:
        raise ValueError("A legend has at most 40 rows")
    annotation = {
        "id": annotation_id(drawing, "legend"),
        "kind": "legend",
        "space": "model",
        "points": [in_view(drawing, point, z)],
        "text": str(title or "").strip()[:160],
        "entries": rows,
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def spot_elevation(drawing, point):
    """The drawing with Revit's Spot Elevation at a picked model point: its marker there, its
    label the point's height (z, model mm) in metres, as the sheet prints a level marker."""
    annotation = {
        "id": annotation_id(drawing, "spot_elevation"),
        "kind": "level",
        "space": "model",
        "points": [
            [round(float(point[0]), 1), round(float(point[1]), 1), round(float(point[2]), 1)]
        ],
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def rectangle(a, b):
    """Revit's Rectangle draw option: the plan rectangle on two opposite corners, closed."""
    (x0, y0), (x1, y1) = a[:2], b[:2]
    if abs(x1 - x0) < 1 or abs(y1 - y0) < 1:
        raise ValueError("A rectangle needs two corners apart in both directions")
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


# ---------------------------------------------------------------- rotate and mirror


def rotated_all(elements, ids, centre, degrees):
    """The records of `ids` rotated about `centre` in plan by `degrees` (counterclockwise).
    Openings ride their walls; a door or window alone stays where it is."""
    a = math.radians(degrees)
    cos, sin = math.cos(a), math.sin(a)

    def turn(x, y):
        dx, dy = x - centre[0], y - centre[1]
        return [
            round(centre[0] + dx * cos - dy * sin, 3),
            round(centre[1] + dx * sin + dy * cos, 3),
        ]

    ids, out = set(ids), []
    for element in elements:
        if element["id"] not in ids and not following_paint(element, ids):
            continue
        record = dict(element)
        kind = record["kind"]
        if kind == "paint" and record.get("outline_mm"):
            record["outline_mm"] = [turn(x, y) for x, y in record["outline_mm"]]
        elif kind == "wall":
            record["start"], record["end"] = turn(*record["start"]), turn(*record["end"])
        elif kind in ("slab", "ceiling", "form"):
            record["outline"] = [turn(x, y) for x, y in record["outline"]]
            if record.get("top_outline"):
                record["top_outline"] = [turn(x, y) for x, y in record["top_outline"]]
            if record.get("axis"):
                record["axis"] = turn(*record["axis"])
            if kind != "form":
                record["openings"] = [[turn(x, y) for x, y in h]
                                      for h in record.get("openings", [])]  # fmt: skip
            for key in ("drain", "drains"):  # its drains go with it
                if record.get(key):
                    found = record[key] if key == "drains" else [record[key]]
                    moved_drains = [{**d, "point": turn(*d["point"][:2])} for d in found]
                    record[key] = moved_drains if key == "drains" else moved_drains[0]
        elif kind in ("roof", "balcony"):
            record["origin"] = turn(*record["origin"])
            record["rotation_deg"] = round((record.get("rotation_deg", 0) + degrees) % 360, 6)
        elif kind in ("column", "fixture"):
            record["position"] = turn(*record["position"])
            record["rotation_deg"] = round((record.get("rotation_deg", 0) + degrees) % 360, 6)
        elif kind in ("sweep", "cornice", "gutter", "railing"):
            record["path"] = [[*turn(x, y), z] for x, y, z in record["path"]]
        elif kind == "stair":
            record["runs"] = [
                {
                    **run,
                    "origin": turn(*run["origin"]),
                    "rotation_deg": round((run.get("rotation_deg", 0) + degrees) % 360, 6),
                }
                for run in record["runs"]
            ]
            record["landings"] = [
                {**landing, "outline": [turn(x, y) for x, y in landing["outline"]]}
                for landing in record.get("landings", [])
            ]
        out.append(record)
    return out


def rotated_copies(elements, ids, centre, degrees):
    """Revit's Rotate with Copy: copies of `ids` (new ids, their openings with them) rotated
    about `centre` by `degrees`; the originals stay."""
    copies = copied(elements, ids, 0, 0)
    return rotated_all([*elements, *copies], [r["id"] for r in copies], centre, degrees)


def arrayed_radial(elements, ids, centre, degrees, number, last=True):
    """Revit's radial Array (without Group and Associate): `number` members in all, the
    selection the first, each the last rotated about `centre`; `degrees` the angle to the
    second member, or with `last` (Move To: Last, Revit's default) to the last, the others
    spaced between. A full turn with Last spaces `number` members round it."""
    number = int(number)
    if not 2 <= number <= MAX_ARRAY:
        raise ValueError(f"An array has 2 to {MAX_ARRAY} members")
    if abs(degrees) < 0.01:
        raise ValueError("A radial array needs an angle")
    step = degrees
    if last:
        step = degrees / number if abs(abs(degrees) - 360) < 0.01 else degrees / (number - 1)
    out = []
    for i in range(1, number):
        out += rotated_copies(elements + out, ids, centre, round(step * i, 6))
    return out


def mirrored_all(elements, ids, a, b, copy=True):
    """The records of `ids` mirrored about the line a→b, as Revit mirrors: walls reversed so
    their outside stays out, their doors and windows re-measured from the new start and doors
    changing hand; roofs and balconies on the mirrored footprint; sweeps reversed so their
    profile keeps its side. With `copy` the originals stay and the mirror images get new ids
    (with their openings, if selected)."""
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length = math.hypot(dx, dy)
    if length < 1:
        raise ValueError("A mirror axis needs two different points")
    ux, uy = dx / length, dy / length
    axis_deg = math.degrees(math.atan2(uy, ux))

    def reflect(x, y):
        px, py = x - ax, y - ay
        along = px * ux + py * uy
        return [round(ax + 2 * along * ux - px, 3), round(ay + 2 * along * uy - py, 3)]

    chosen = set(ids)
    walls_moved = {e["id"] for e in elements if e["id"] in chosen and e["kind"] == "wall"}
    roofs_moved = {e["id"] for e in elements if e["id"] in chosen and e["kind"] == "roof"}
    by_id = {e["id"]: e for e in elements}
    targets = [e for e in elements if e["id"] in chosen]
    if not copy:  # openings go with their wall and dormers with their roof, as in Revit
        targets += [
            e
            for e in elements
            if (e.get("host") in walls_moved | roofs_moved and e["id"] not in chosen)
            or following_paint(e, chosen - walls_moved - roofs_moved)
        ]
    out = []
    for element in targets:
        record = dict(element)
        kind = record["kind"]
        if kind == "paint" and record.get("outline_mm"):
            record["outline_mm"] = [reflect(x, y) for x, y in reversed(record["outline_mm"])]
        elif kind == "wall":
            record["start"], record["end"] = reflect(*record["end"]), reflect(*record["start"])
            start_join, end_join = record.pop("start_join", None), record.pop("end_join", None)
            record.update({"end_join": start_join} if start_join else {})
            record.update({"start_join": end_join} if end_join else {})
        elif kind in ("slab", "ceiling", "form"):
            record["outline"] = [reflect(x, y) for x, y in reversed(record["outline"])]
            if record.get("top_outline"):  # reversed as the base, corner by corner
                record["top_outline"] = [reflect(x, y)
                                         for x, y in reversed(record["top_outline"])]  # fmt: skip
            if record.get("axis"):
                record["axis"] = reflect(*record["axis"])
            if kind != "form":
                record["openings"] = [
                    [reflect(x, y) for x, y in reversed(h)] for h in record.get("openings", [])
                ]
            if record.get("vertex_offsets_mm"):  # a warped floor's heights stay at their corners
                record["vertex_offsets_mm"] = list(reversed(record["vertex_offsets_mm"]))
            if record.get("slope"):  # reversed, edge i runs between corners n-1-i and n-2-i
                n = len(record["outline"])
                record["slope"] = {**record["slope"], "edge": (n - 2 - record["slope"]["edge"]) % n}
            for key in ("drain", "drains"):  # its drains go with it
                if record.get(key):
                    found = record[key] if key == "drains" else [record[key]]
                    moved_drains = [{**d, "point": reflect(*d["point"][:2])} for d in found]
                    record[key] = moved_drains if key == "drains" else moved_drains[0]
        elif kind == "roof" and record.get("roof_type") == "outline":
            # Mirror the outline in plan; reversed, it runs anticlockwise again, and edge i
            # becomes edge n - 2 - i.
            r = math.radians(record.get("rotation_deg", 0))
            ox, oy = record["origin"]
            world = [
                reflect(
                    ox + x * math.cos(r) - y * math.sin(r), oy + x * math.sin(r) + y * math.cos(r)
                )
                for x, y in record["outline"]
            ]
            count = len(world)
            record["outline"] = [list(p) for p in reversed(world)]
            record["gable_edges"] = sorted(
                (count - 2 - i) % count for i in record.get("gable_edges", [])
            )
            record["origin"], record["rotation_deg"] = [0, 0], 0
        elif kind in ("roof", "balcony"):
            r = math.radians(record.get("rotation_deg", 0))
            far = (
                record["origin"][0]
                + record["length_mm" if kind == "roof" else "width_mm"] * math.cos(r),
                record["origin"][1]
                + record["length_mm" if kind == "roof" else "width_mm"] * math.sin(r),
            )
            record["origin"] = reflect(*far)
            record["rotation_deg"] = round((2 * axis_deg - math.degrees(r) + 180) % 360, 6)
        elif kind == "column":  # a rectangle, square to its mirror image
            record["position"] = reflect(*record["position"])
            turned = 2 * axis_deg - record.get("rotation_deg", 0)
            record["rotation_deg"] = round(turned % 180, 6)
        elif kind == "fixture":  # the same either side of its middle: its back stays to its wall
            record["position"] = reflect(*record["position"])
            turned = 2 * axis_deg - record.get("rotation_deg", 0) + 180
            record["rotation_deg"] = round(turned % 360, 6)
        elif kind in ("sweep", "cornice", "gutter", "railing"):
            record["path"] = [[*reflect(x, y), z] for x, y, z in reversed(record["path"])]
            if record.get("gutter_eaves"):  # still one per segment, in order along it
                record["gutter_eaves"] = list(reversed(record["gutter_eaves"]))
            if record.get("gutter_outlets"):
                total = sum(
                    math.dist(p[:2], q[:2])
                    for p, q in zip(element["path"], element["path"][1:], strict=False)
                )
                record["gutter_outlets"] = [
                    {**o, "offset_mm": round(total - o["offset_mm"], 1)}
                    for o in record["gutter_outlets"]
                ]
        elif kind == "stair":
            # A run's origin is the left corner of its first riser: mirrored, its right corner
            # is the new left one, and it climbs the mirrored way.
            runs = []
            for run in record["runs"]:
                if run.get("sketch"):
                    # A sketched run mirrored: each riser line reflected, its ends swapped so
                    # each still runs from its left end to its right.
                    lines = [[reflect(*b), reflect(*a)] for a, b in run["sketch"]["risers"]]
                    runs.append({**run, "origin": lines[0][0], "sketch": {"risers": lines}})
                    continue
                if run.get("spiral"):
                    # A spiral mirrored: its centre reflected, its first riser's direction
                    # mirrored, and it winds the other way.
                    spiral = run["spiral"]
                    runs.append({**run, "origin": reflect(*run["origin"]),
                                 "rotation_deg": round((2 * axis_deg - run.get("rotation_deg", 0))
                                                       % 360, 6),
                                 "spiral": {**spiral, "clockwise": not spiral.get("clockwise")}})  # fmt: skip
                    continue
                r = math.radians(run.get("rotation_deg", 0))
                right = (math.cos(r), math.sin(r))
                corner = (
                    run["origin"][0] + right[0] * record["width_mm"],
                    run["origin"][1] + right[1] * record["width_mm"],
                )
                climb = math.degrees(r) + 90
                mirrored = 2 * axis_deg - climb
                runs.append(
                    {
                        **run,
                        "origin": reflect(*corner),
                        "rotation_deg": round((mirrored - 90) % 360, 6),
                    }
                )
            record["runs"] = runs
            record["landings"] = [
                {**landing, "outline": [reflect(x, y) for x, y in reversed(landing["outline"])]}
                for landing in record.get("landings", [])
            ]
        elif kind in ("window", "door") and record.get("host") in walls_moved:
            host = by_id[record["host"]]
            wall_length = math.dist(host["start"], host["end"])
            record["offset_mm"] = round(wall_length - record["offset_mm"] - record["width_mm"], 1)
            if kind == "door":
                record["hinge"] = "right" if record.get("hinge", "left") == "left" else "left"
        elif kind == "dormer" and record.get("host") in roofs_moved:
            # Mirrored, the roof's footprint runs anticlockwise again from another corner: a
            # rectangle's ends swap (edges 1 and 3), an outline's edge i becomes n - 2 - i, and
            # every edge runs the other way.
            from tetragon.dormers import roof_edges

            host = by_id[record["host"]]
            edges = roof_edges(host)
            count = len(edges)
            edge = record["edge"]
            record["offset_mm"] = round(math.dist(*edges[edge]) - record["offset_mm"], 1)
            if host["roof_type"] == "outline":
                record["edge"] = (count - 2 - edge) % count
            else:
                record["edge"] = {0: 0, 1: 3, 2: 2, 3: 1}[edge]
        out.append(record)
    if not copy:
        return out
    renamed = fresh_ids(elements, out)
    for record in out:
        record["id"] = renamed[record["id"]]
        record.pop("name", None)
        record.pop("group", None)  # a copy of a group's member is not in the group
        copy_unpinned(record)
        if record.get("host") in renamed:
            record["host"] = renamed[record["host"]]
        for key in ("trim_by", "cap_by", "base_by"):
            if key in record:
                record[key] = [renamed.get(i, i) for i in record[key]]
    return out


# ---------------------------------------------------------------- components


def balcony_placement(host, point, width_mm):
    """Where a balcony of this width goes on its wall, centred at `point`: its origin (the rear
    left corner of its deck) on the wall's exterior face and its rotation, so it projects
    outward. Tetragon's exterior is a wall's local -y: right of start→end."""
    (x0, y0), (x1, y1) = host["start"], host["end"]
    length = math.dist((x0, y0), (x1, y1))
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    _, t = closest_on_wall(host, point)
    centre = max(width_mm / 2, min(length - width_mm / 2, t * length))
    half = host["thickness_mm"] / 2
    # Facing out, the balcony's local x runs against the wall's: its left corner is further on.
    along = centre + width_mm / 2
    origin = (x0 + ux * along + uy * half, y0 + uy * along - ux * half)
    rotation = (math.degrees(math.atan2(uy, ux)) + 180) % 360
    return {
        "origin": [round(origin[0], 1), round(origin[1], 1)],
        "rotation_deg": round(rotation, 6),
    }


def balcony_on_path(path, depth_mm, axis_edge=None, clearance_mm=0.01):
    """A balcony that follows wall faces at a constant depth, as an outline balcony's placement
    and shape: bent round a bay's corner, say, or along a run of facade.

    `path` is plan points on the walls' exterior faces, left to right as seen from inside
    looking out (the exterior to the left of travel); `depth_mm` the depth out from them, one
    for all or one per segment. The front runs parallel to each wall, mitred where they meet,
    and the ends stand square to the end walls. The balcony stands clearance_mm off the faces:
    floating point cannot put two oblique faces exactly on each other, and a hair's gap keeps
    them from overlapping. Its local x runs along segment `axis_edge` (default the longest),
    its origin at that segment's start. Returns its origin, rotation_deg, outline and
    wall_edges (the path's segments: edges 0 to len(path) - 2).
    """
    from tetragon.render_mesh import line_meet

    points = [tuple(map(float, p)) for p in path]
    if len(points) < 2:
        raise ValueError("A balcony path needs at least two points")
    depths = [depth_mm] * (len(points) - 1) if isinstance(depth_mm, int | float) else depth_mm
    if len(depths) != len(points) - 1 or not all(400 <= d <= 4000 for d in depths):
        raise ValueError("A balcony path takes a depth of 400 to 4000 mm for each segment")
    if not 0 <= clearance_mm <= 10:
        raise ValueError("A balcony stands 0 to 10 mm off its walls")
    segments = []
    for a, b in zip(points, points[1:], strict=False):
        length = math.dist(a, b)
        if length < 1:
            raise ValueError("A balcony path's segments must be at least 1 mm")
        segments.append((a, ((b[0] - a[0]) / length, (b[1] - a[1]) / length), length))

    def offset(distances):
        """The path moved out (to the left) by each segment's distance, mitred at its turns."""
        lines = [((a[0] - u[1] * d, a[1] + u[0] * d), u) for (a, u, _), d in zip(segments, distances, strict=True)]  # fmt: skip
        out = [lines[0][0]]
        for (p, u), (q, v) in zip(lines, lines[1:], strict=False):
            if abs(u[0] * v[1] - u[1] * v[0]) < 1e-9:
                raise ValueError("A balcony path turns at every point; leave out points in line")
            out.append(line_meet(p, u, q, v))
        (end, u), length = lines[-1], segments[-1][2]
        return out + [(end[0] + u[0] * length, end[1] + u[1] * length)]

    rear = offset([clearance_mm] * len(segments))
    front = offset([clearance_mm + d for d in depths])
    axis = (
        max(range(len(segments)), key=lambda i: segments[i][2]) if axis_edge is None else axis_edge
    )
    if not 0 <= axis < len(segments):
        raise ValueError("axis_edge names one of the path's segments")
    (ox, oy), (cx, cy) = rear[axis], segments[axis][1]

    def local(point):
        dx, dy = point[0] - ox, point[1] - oy
        return [round(cx * dx + cy * dy, 4), round(-cy * dx + cx * dy, 4)]

    return {
        "origin": [round(ox, 4), round(oy, 4)],
        "rotation_deg": round(math.degrees(math.atan2(cy, cx)) % 360, 6),
        "outline": [local(p) for p in rear + front[::-1]],
        "wall_edges": list(range(len(segments))),
    }


def component_instance(kind, host, point, width_mm):
    """A component's instance values on the wall it is placed on: an opening's host and offset,
    or a balcony's origin and rotation."""
    if kind in ("window", "door"):
        return {"host": host["id"], "offset_mm": opening_offset(host, point, width_mm)}
    if kind == "balcony":
        return balcony_placement(host, point, width_mm)
    raise ValueError(f"A {kind} is not placed on a wall")


# ---------------------------------------------------------------- trim and pick walls


def line_crossing(a, b):
    """Where two walls' centre lines meet, extended as needed; None if they are parallel."""
    (ax, ay), (bx, by) = a["start"], a["end"]
    (cx, cy), (dx, dy) = b["start"], b["end"]
    rx, ry, sx, sy = bx - ax, by - ay, dx - cx, dy - cy
    denominator = rx * sy - ry * sx
    if abs(denominator) < 1e-9:
        return None
    t = ((cx - ax) * sy - (cy - ay) * sx) / denominator
    return (round(ax + t * rx, 3), round(ay + t * ry, 3))


def trimmed_to(wall, corner, keep):
    """The wall trimmed or extended to `corner`, keeping its part on `keep`'s side of it."""
    _, t_corner = _along(wall, corner)
    _, t_keep = _along(wall, keep)
    record = dict(wall)
    if t_keep < t_corner:
        record["end"] = [corner[0], corner[1]]
    else:
        record["start"] = [corner[0], corner[1]]
    return record


def _along(wall, point):
    """(the point projected on the wall's centre line, its distance from the start)."""
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    length = math.dist((x0, y0), (x1, y1))
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    t = (point[0] - x0) * ux + (point[1] - y0) * uy
    return (x0 + ux * t, y0 + uy * t), t


def extended_to(elements, wall, boundary, pick):
    """Revit's Trim/Extend Single (and Multiple) Element: the wall trimmed or extended to where
    its centre line meets the boundary line ((x, y), (x, y), taken as long as it needs), keeping
    its part on `pick`'s side; its doors and windows stay where they are. A ValueError when it
    runs parallel to the boundary or would vanish."""
    (ax, ay), (bx, by) = boundary
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    rx, ry, sx, sy = x1 - x0, y1 - y0, bx - ax, by - ay
    denominator = rx * sy - ry * sx
    if abs(denominator) < 1e-9 * math.hypot(rx, ry) * math.hypot(sx, sy):
        raise ValueError(f"Wall {wall['id']} runs parallel to the boundary")
    t = ((ax - x0) * sy - (ay - y0) * sx) / denominator
    meet = (round(x0 + t * rx, 3), round(y0 + t * ry, 3))
    record = trimmed_to(wall, meet, pick)
    if math.dist(record["start"], record["end"]) < 1:
        raise ValueError(f"Wall {wall['id']} would vanish at the boundary")
    return [record, *openings_kept(elements, wall, record)]


def corner(elements, first, first_pick, second, second_pick):
    """Revit's Trim/Extend to Corner: both walls trimmed or extended to where their centre
    lines meet, each keeping the part clicked. Doors and windows stay where they are: a moved
    start shifts their offsets."""
    meet = line_crossing(first, second)
    if meet is None:
        raise ValueError("Parallel walls have no corner")
    out = []
    for wall, pick in ((first, first_pick), (second, second_pick)):
        record = trimmed_to(wall, meet, pick)
        if math.dist(record["start"], record["end"]) < 1:
            raise ValueError(f"Wall {wall['id']} would vanish at the corner")
        out += [record, *openings_kept(elements, wall, record)]
    return out


def outline_from_walls(walls):
    """A floor's boundary from walls picked around it in order: each corner where one wall's
    centre line meets the next's, as Revit's Pick Walls sketches it."""
    if len(walls) < 3:
        raise ValueError("Pick at least three walls around the floor")
    corners = []
    for a, b in zip(walls, walls[1:] + walls[:1], strict=True):
        meet = line_crossing(a, b)
        if meet is None:
            raise ValueError(f"Walls {a['id']} and {b['id']} are parallel: pick the walls in order")
        corners.append([meet[0], meet[1]])
    return corners


# ---------------------------------------------------------------- wall joins

# Revit's Wall Joins configurations, as the Options Bar offers them: (label, join).
JOIN_CHOICES = (("Butt", "butt"), ("Miter", "miter"), ("Disallow Join", "none"), ("Auto", "auto"))


def join_corner(walls, point, tolerance):
    """The corner nearest `point`, within `tolerance`, where two of `walls` meet end to end
    out of line, as Revit's Wall Joins picks a join: (corner point, (wall, end), (wall, end)),
    or None."""
    from tetragon.wall_joins import ENDS, end_at, in_line, on_line

    best = None
    for wall in walls:
        for end in ENDS:
            at = wall[end]
            distance = math.dist(at, point)
            if distance > tolerance or (best is not None and distance >= best[0]):
                continue
            met = [o for o in walls if o["id"] != wall["id"] and on_line(at, o)]
            other_end = end_at(met[0], at) if len(met) == 1 else None
            if other_end and not in_line(wall, met[0]):
                best = (distance, list(at), (wall, end), (met[0], other_end))
    return best[1:] if best else None


def join_of(corner):
    """How the corner's two walls join now: ("miter" | "none" | "butt", the id of the wall
    that butts or None)."""
    from tetragon.wall_joins import corner as made
    from tetragon.wall_joins import join, priority

    _, (a, a_end), (b, b_end) = corner
    ja, jb = join(a, a_end), join(b, b_end)
    how = made(ja, jb, a.get("role", "unspecified") == b.get("role", "unspecified"))
    if how != "butt":
        return how, None
    if "butt" in (ja, jb):
        return how, a["id"] if ja == "butt" else b["id"]
    return how, max((a, b), key=priority)["id"]


def joined_as(corner, how):
    """The corner's two walls' records with their join set to `how` ("butt", "miter", "none"
    or "auto"), as Revit's Wall Joins sets one. Butt at a butt joint swaps the wall that
    butts, as Revit's Next does; a first Butt makes the wall of lower priority butt."""
    from tetragon.wall_joins import priority

    _, (a, a_end), (b, b_end) = corner
    joins = {a["id"]: how, b["id"]: how}
    if how == "butt":
        now, butting = join_of(corner)
        if now == "butt":
            butting = a["id"] if butting == b["id"] else b["id"]
        else:
            butting = max((a, b), key=priority)["id"]
        joins = {w["id"]: "butt" if w["id"] == butting else "auto" for w in (a, b)}
    out = []
    for wall, end in ((a, a_end), (b, b_end)):
        record = dict(wall)
        record.pop(f"{end}_join", None)
        if joins[wall["id"]] != "auto":
            record[f"{end}_join"] = joins[wall["id"]]
        out.append(record)
    return out


# ---------------------------------------------------------------- attach top


def element_top(element, storeys):
    """The highest an element reaches above the project's datum: a roof's ridge, a floor's
    top, a sweep's highest profile point. A bound for walls attached to it."""
    elevation = {s["id"]: s["elevation_mm"] for s in storeys}[element["storey"]]
    kind = element["kind"]
    if kind == "slab":
        return elevation + element.get("base_mm", 0) + element["thickness_mm"]
    if kind in ("sweep", "cornice", "gutter"):
        rise = max(p[1] for p in element["profile"])
        return elevation + max(p[2] for p in element["path"]) + rise
    if kind != "roof":
        raise ValueError(f"A wall's top attaches to a roof, floor or sweep, not {element['id']}")
    from tetragon.roof_skeleton import height, skeleton

    pitch = math.tan(math.radians(element.get("pitch_deg", 35)))
    knees = [(0.0, 0.0), *map(tuple, element.get("profile") or [])]
    roof_type = element.get("roof_type", "gable")
    length, width = element.get("length_mm", 0), element.get("width_mm", 0)
    if roof_type == "outline":
        points = [tuple(p) for p in element["outline"]]
        gables = set(element.get("gable_edges", []))
        facets = skeleton(points, [0.0 if i in gables else 1.0 for i in range(len(points))])
        reach = max((t for f in (facets or {}).values() for _, _, t in f), default=0.0)
        rise = height(reach, knees, pitch) if element.get("pitch_deg") or len(knees) > 1 else 0
    else:
        run = {"flat": 0, "mono": width, "hip": min(length, width) / 2}.get(roof_type, width / 2)
        rise = run * pitch
    return elevation + element["eaves_mm"] + rise


def element_bottom(element, storeys):
    """The lowest an element reaches above the project's datum: a floor's underside, a roof's
    eaves, a sweep's lowest profile point. The bound a wall's base attached to it reaches."""
    elevation = {s["id"]: s["elevation_mm"] for s in storeys}[element["storey"]]
    kind = element["kind"]
    if kind == "slab":
        return elevation + element.get("base_mm", 0)
    if kind in ("sweep", "cornice", "gutter"):
        drop = min(p[1] for p in element["profile"])
        return elevation + min(p[2] for p in element["path"]) + drop
    if kind != "roof":
        raise ValueError(f"A wall's base attaches to a roof, floor or sweep, not {element['id']}")
    return elevation + element["eaves_mm"]


def attached_bases(walls, target, storeys):
    """The walls with their bases attached to `target`, as Revit's Attach Top/Base with Base:
    each standing on it (Wall.base_by), everything below its top surface cut away, and its
    base lowered to reach it with its top kept, so a wall on a sloped floor, a ramp or a lower
    roof follows it."""
    reach = element_bottom(target, storeys)
    elevation = {s["id"]: s["elevation_mm"] for s in storeys}
    out = []
    for wall in walls:
        if wall["kind"] != "wall":
            continue
        if target["id"] in wall.get("cap_by", []):
            raise ValueError(f"{wall['id']}'s top is attached to {target['id']} already")
        level = elevation[wall["storey"]]
        base = wall.get("base_mm", 0)
        lowered = min(base, round(reach - level - 1, 1))
        bases = list(dict.fromkeys([*wall.get("base_by", []), target["id"]]))
        out.append({**wall, "base_by": bases, "base_mm": lowered,
                    "height_mm": round(wall["height_mm"] + base - lowered, 1)})  # fmt: skip
    return out


def detached_bases(walls, target, storeys):
    """The walls with their bases detached from `target`, as Revit's Detach Top/Base with
    Base. A wall left standing on nothing goes back to its level, its top kept."""
    out = []
    for wall in walls:
        if target["id"] not in wall.get("base_by", []):
            continue
        bases = [b for b in wall["base_by"] if b != target["id"]]
        record = {**wall, "base_by": bases}
        if not bases and wall.get("base_mm", 0) < 0:
            record["base_mm"] = 0
            record["height_mm"] = max(1.0, round(wall["height_mm"] + wall["base_mm"], 1))
        out.append(record)
    return out


def attached_tops(walls, target, storeys):
    """The walls with their tops attached to `target`, as Revit's Attach Top/Base: each capped
    by it (Wall.cap_by), everything above its underside cut away, and raised to reach it, so
    a partition or knee wall follows the roof or floor over it."""
    top = element_top(target, storeys)
    elevation = {s["id"]: s["elevation_mm"] for s in storeys}
    out = []
    for wall in walls:
        if wall["kind"] != "wall":
            continue
        bottom = elevation[wall["storey"]] + wall.get("base_mm", 0)
        caps = list(dict.fromkeys([*wall.get("cap_by", []), target["id"]]))
        height = max(wall["height_mm"], round(top - bottom + 1, 1))
        out.append({**wall, "cap_by": caps, "height_mm": height})
    return out


def detached_tops(walls, target, storeys):
    """The walls with their tops detached from `target`, as Revit's Detach Top/Base. A wall
    left attached to nothing goes back to its level's height (Revit's unconnected height)."""
    heights = {s["id"]: s["height_mm"] for s in storeys}
    out = []
    for wall in walls:
        if target["id"] not in wall.get("cap_by", []):
            continue
        caps = [c for c in wall["cap_by"] if c != target["id"]]
        record = {**wall, "cap_by": caps}
        if not caps:
            record["height_mm"] = max(1.0, heights[wall["storey"]] - wall.get("base_mm", 0))
        out.append(record)
    return out


# ---------------------------------------------------------------- views and levels


def drawing_id(project, prefix):
    taken = {d["id"] for d in project.get("drawings", [])}
    n = 1
    while f"{prefix}_{n}" in taken:
        n += 1
    return f"{prefix}_{n}"


def next_sheet_number(project):
    """The next sheet number, as Revit numbers a new sheet: one more than the highest number of
    the commonest prefix ("A-101", "A-102" → "A-103", zero padding kept), else A-101."""
    found = {}
    numbers = [d.get("sheet_number") or "" for d in project.get("drawings", [])]
    numbers += [s["number"] for s in project.get("sheets", [])]
    for number in numbers:
        match = re.fullmatch(r"(.*?)(\d+)", number)
        if match:
            found.setdefault(match.group(1), []).append(match.group(2))
    if not found:
        return "A-101"
    prefix = max(found, key=lambda p: (len(found[p]), p))
    digits = max(found[prefix], key=int)
    taken = set(numbers)
    n = int(digits) + 1
    while f"{prefix}{n:0{len(digits)}d}" in taken:
        n += 1
    return f"{prefix}{n:0{len(digits)}d}"


def new_sheet(project, drawing_ids, number, name, paper="A3"):
    """A sheet of several views, as Revit's Sheet and Place View make one: the views side by
    side above its title block, to be dragged into place."""
    from tetragon.sheet_composition import default_places

    if not drawing_ids:
        raise ValueError("Choose the views to place on the sheet")
    for id in drawing_ids:
        sheet_of_view(project, id, refuse=True)
    taken = {s["id"] for s in project.get("sheets", [])}
    n = 1
    while f"sheet_{n}" in taken:
        n += 1
    places = default_places(paper, len(drawing_ids))
    return {
        "id": f"sheet_{n}",
        "number": number.strip(),
        "name": name.strip() or "Unnamed",
        "paper": paper,
        "views": [
            {"drawing": id, "x_mm": x, "y_mm": y}
            for id, (x, y) in zip(drawing_ids, places, strict=True)
        ],
    }


def sheet_of_view(project, view_id, refuse=False):
    """The sheet of views a view is placed on, or None. `refuse` raises ValueError if it is on
    one: a view sits on one sheet only, as in Revit."""
    for sheet in project.get("sheets", []):
        if any(v["drawing"] == view_id for v in sheet["views"]):
            if refuse:
                title = next(
                    (d["title"] for d in project.get("drawings", []) if d["id"] == view_id), view_id
                )
                raise ValueError(
                    f"{title} is on sheet {sheet['number']} already: a view sits on one sheet"
                )
            return sheet
    return None


def unplaced_views(project):
    """The views on no sheet of views, in project order: what Revit's Place View offers."""
    placed = {v["drawing"] for s in project.get("sheets", []) for v in s["views"]}
    return [d for d in project.get("drawings", []) if d["id"] not in placed]


SHEET_VIEWS = 12  # tetragon.models.Sheet holds this many views at most


def view_placed(project, sheet_id, view_id, x_mm=None, y_mm=None):
    """Revit's Place View: the sheet with a view added, centred at (x_mm, y_mm) on its paper
    (where it was dropped), or else beside the views there. A view sits on one sheet only."""
    from tetragon.sheet_composition import PAPER, default_places

    sheet = next((s for s in project.get("sheets", []) if s["id"] == sheet_id), None)
    if sheet is None:
        raise ValueError(f"There is no sheet {sheet_id}")
    if not any(d["id"] == view_id for d in project.get("drawings", [])):
        raise ValueError(f"There is no view {view_id}")
    sheet_of_view(project, view_id, refuse=True)
    if len(sheet["views"]) >= SHEET_VIEWS:
        raise ValueError(f"Sheet {sheet['number']} holds {SHEET_VIEWS} views at most")
    if x_mm is None or y_mm is None:
        x_mm, y_mm = default_places(sheet["paper"], len(sheet["views"]) + 1)[-1]
    width, height = PAPER[sheet["paper"]]
    place = {
        "drawing": view_id,
        "x_mm": round(min(max(float(x_mm), 0), width), 1),
        "y_mm": round(min(max(float(y_mm), 0), height), 1),
    }
    return {**sheet, "views": [*sheet["views"], place]}


def schedule_placed(project, sheet_id, kind, x_mm=None, y_mm=None, graphical=False,
                    itemize=True, remove=False):  # fmt: skip
    """Revit's schedule dragged onto a sheet: the sheet with the schedule placed, its top left at
    (x_mm, y_mm) from the paper's top left (or the space's top left beside the views), or moved
    there when it is placed already; with `remove`, taken off. Validated as the sheet is saved
    (models.SheetSchedule)."""
    from tetragon.schedules import SCHEDULES
    from tetragon.sheet_composition import PAPER

    sheet = next((s for s in project.get("sheets", []) if s["id"] == sheet_id), None)
    if sheet is None:
        raise ValueError(f"There is no sheet {sheet_id}")
    if kind not in SCHEDULES:
        raise ValueError(f"There is no {kind} schedule; schedules: {', '.join(SCHEDULES)}")
    others = [t for t in sheet.get("schedules", [])
              if (t["kind"], t.get("graphical", False)) != (kind, graphical)]  # fmt: skip
    if remove:
        if len(others) == len(sheet.get("schedules", [])):
            raise ValueError(f"Sheet {sheet['number']} has no {kind} schedule to take off")
        return {**sheet, "schedules": others}
    width, height = PAPER[sheet["paper"]]
    if x_mm is None or y_mm is None:
        x_mm, y_mm = 16.0, 16.0
    place = {"kind": kind, "x_mm": round(min(max(float(x_mm), 0), width), 1),
             "y_mm": round(min(max(float(y_mm), 0), height), 1), "graphical": bool(graphical),
             "itemize": bool(itemize)}  # fmt: skip
    return {**sheet, "schedules": [*others, place]}


def legend_on_sheet(project, sheet_id, x_mm=None, y_mm=None, drawing_id=None, legend_id=None,
                    keynotes=False, title="Keynote Legend", remove=False):  # fmt: skip
    """Revit's Legend placed on a sheet: a view's legend (`drawing_id`, `legend_id`), which may
    go on any number of sheets, or with `keynotes` a Keynote Legend by sheet keying the sheet's
    own views' keynotes, its top left at (x_mm, y_mm) from the paper's top left (default 16,
    16), or moved there when the sheet has it; with `remove`, taken off. The sheet as saved
    (models.SheetLegend)."""
    from tetragon.sheet_composition import PAPER

    sheet = next((s for s in project.get("sheets", []) if s["id"] == sheet_id), None)
    if sheet is None:
        raise ValueError(f"There is no sheet {sheet_id}")
    if keynotes == (drawing_id is not None or legend_id is not None):
        raise ValueError("Place a view's legend (drawing_id and legend_id) or the sheet's "
                         "keynotes, one of them")  # fmt: skip
    if not keynotes:
        drawing = next((d for d in project["drawings"] if d["id"] == drawing_id), None)
        if drawing is None:
            raise ValueError(f"There is no view {drawing_id}")
        legends = [a["id"] for a in drawing.get("annotations", []) if a["kind"] == "legend"]
        if legend_id is None and len(legends) == 1:
            legend_id = legends[0]
        if legend_id not in legends:
            raise ValueError(f"{drawing['title']} has no legend {legend_id}; its legends: "
                             f"{', '.join(legends) or 'none'}")  # fmt: skip

    def same(g):
        return (g.get("keynotes", False), g.get("drawing"), g.get("legend")) == (
            bool(keynotes),
            None if keynotes else drawing_id,
            None if keynotes else legend_id,
        )

    others = [g for g in sheet.get("legends", []) if not same(g)]
    if remove:
        if len(others) == len(sheet.get("legends", [])):
            raise ValueError(f"Sheet {sheet['number']} has no such legend to take off")
        return {**sheet, "legends": others}
    width, height = PAPER[sheet["paper"]]
    if x_mm is None or y_mm is None:
        x_mm, y_mm = 16.0, 16.0
    place = {"x_mm": round(min(max(float(x_mm), 0), width), 1),
             "y_mm": round(min(max(float(y_mm), 0), height), 1)}  # fmt: skip
    if keynotes:
        place.update(keynotes=True, title=str(title or "").strip()[:160])
    else:
        place.update(drawing=drawing_id, legend=legend_id)
    return {**sheet, "legends": [*others, place]}


def on_sheet(drawing, number, paper="A3"):
    """A view put on a sheet, as Revit's Sheet places one: Tetragon draws each view as a sheet
    of its own, so it takes the number and paper. A sheet larger than A3 needs the view's
    architectural detail."""
    record = {**drawing, "sheet_number": number.strip(), "paper": paper}
    if paper != "A3":
        record["detail"] = "architectural"
    return record


# Revit names views uniquely within their view type, as the Project Browser groups them.
VIEW_TYPE = {"plan": "plan", "site": "plan", "elevation": "elevation", "section": "section"}


def view_renamed(project, drawing_id, title):
    """Revit's Rename View: the drawing under its new name, unique among views of its type."""
    drawing = next((d for d in project.get("drawings", []) if d["id"] == drawing_id), None)
    if drawing is None:
        raise ValueError(f"There is no view {drawing_id}")
    title = title.strip()
    if not title:
        raise ValueError("A view needs a name")
    kind = VIEW_TYPE.get(drawing["kind"], drawing["kind"])
    if any(
        d["title"] == title
        and d["id"] != drawing_id
        and VIEW_TYPE.get(d["kind"], d["kind"]) == kind
        for d in project.get("drawings", [])
    ):
        raise ValueError(f"{title} is in use already: enter a unique name")
    return {**drawing, "title": title}


def view_duplicated(project, view_id, detailing=False):
    """Revit's Duplicate View: a copy of a view named "<name> Copy 1" (the next number free in
    its view type), on no sheet. Duplicate leaves its annotations (dimensions, notes, tags)
    behind; Duplicate with Detailing copies them too."""
    drawing = next((d for d in project.get("drawings", []) if d["id"] == view_id), None)
    if drawing is None:
        raise ValueError(f"There is no view {view_id}")
    kind = VIEW_TYPE.get(drawing["kind"], drawing["kind"])
    titles = {
        d["title"]
        for d in project.get("drawings", [])
        if VIEW_TYPE.get(d["kind"], d["kind"]) == kind
    }
    n = 1
    while f"{drawing['title']} Copy {n}" in titles:
        n += 1
    copy = {
        **drawing,
        "id": drawing_id(project, drawing["kind"] if drawing["kind"] in VIEW_TYPE else "view"),
        "title": f"{drawing['title']} Copy {n}",
        "sheet_number": "",
        "revision_label": "",
        "issue_date": "",
    }
    if not detailing:
        copy["annotations"] = []
    return copy


def sheet_renamed(project, sheet_id, number, name, view=False):
    """Revit's Sheet Title: a sheet's number and name, the number unique among the sheets.
    `view` renames a view's own sheet (drawing `sheet_id`): its name is the view's, and its
    number may be left empty."""
    number, name = number.strip(), name.strip()
    sheets = project.get("sheets", [])
    if view:
        record = view_renamed(project, sheet_id, name)
        if len(number) > 30:
            raise ValueError("A sheet number is up to 30 characters")
        record["sheet_number"] = number
    else:
        sheet = next((s for s in sheets if s["id"] == sheet_id), None)
        if sheet is None:
            raise ValueError(f"There is no sheet {sheet_id}")
        if not 1 <= len(number) <= 30:
            raise ValueError("A sheet number is 1 to 30 characters")
        if not 1 <= len(name) <= 100:
            raise ValueError("A sheet name is 1 to 100 characters")
        record = {**sheet, "number": number, "name": name}
    taken = [
        d.get("sheet_number")
        for d in project.get("drawings", [])
        if not view or d["id"] != sheet_id
    ]
    taken += [s["number"] for s in sheets if view or s["id"] != sheet_id]
    if number and number in taken:
        raise ValueError(f"Sheet number {number} is in use already: enter a unique number")
    return record


def views_deleted(project, drawing_ids=(), sheet_ids=()):
    """Revit's Delete on views and sheets in the Project Browser: (the batch's removals, its
    label). A deleted view also leaves the sheets of views it sits on (the project's apply
    takes it off them), and a view's own sheet is the view; a deleted sheet of views leaves
    its views in the project."""
    drawings = {d["id"]: d for d in project.get("drawings", [])}
    sheets = {s["id"]: s for s in project.get("sheets", [])}
    drawing_ids, sheet_ids = list(dict.fromkeys(drawing_ids)), list(dict.fromkeys(sheet_ids))
    unknown = [i for i in drawing_ids if i not in drawings]
    unknown += [i for i in sheet_ids if i not in sheets]
    if unknown:
        raise ValueError(f"There is no view or sheet {unknown[0]}")
    if not drawing_ids and not sheet_ids:
        raise ValueError("Select the views or sheets to delete")
    if len(drawing_ids) + len(sheet_ids) == 1:
        if drawing_ids:
            label = f"Delete View: {drawings[drawing_ids[0]]['title']}"
        else:
            sheet = sheets[sheet_ids[0]]
            label = f"Delete Sheet: {sheet['number']} - {sheet['name']}"
    else:
        counts = [
            f"{n} {word}{'s' if n != 1 else ''}"
            for n, word in ((len(drawing_ids), "view"), (len(sheet_ids), "sheet"))
            if n
        ]
        label = "Delete " + " and ".join(counts)
    return {"remove_drawings": drawing_ids, "remove_sheets": sheet_ids}, label


SQUARE_SECTION_DEG = 1.0  # a section line this near an axis cuts square to it


def section(project, start, end, scale=100, square=False):
    """A new section drawing from a line drawn in plan, as Revit's Section tool makes one: it
    cuts along the line, at its angle (tetragon.oblique.view_line), and looks to the left of
    the line as drawn (drawn left to right, it looks north). A line within
    SQUARE_SECTION_DEG of an axis, or any with `square`, cuts square to the axes, the line's
    main direction choosing the cut."""
    from tetragon.oblique import view_line

    axis, angle, position, sign = view_line(start, end)
    if square or abs(angle) < SQUARE_SECTION_DEG:  # a hand's wobble off an axis stays square
        axis, angle, position, sign = view_line(*_squared_line(start, end))
    sections = [d for d in project.get("drawings", []) if d["kind"] == "section"]
    number = len(sections) + 1
    record = {
        "id": drawing_id(project, "section"),
        "title": f"Section {number}",
        "kind": "section",
        "axis": axis,
        "position_mm": position,
        "direction": sign,
        "scale": scale,
        "detail": "architectural",
    }
    if angle:
        record["angle_deg"] = angle
    return record


def _squared_line(start, end):
    """The line turned onto its main axis about its middle."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    mx, my = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
    if abs(dx) >= abs(dy):
        half = math.copysign(math.hypot(dx, dy) / 2, dx)
        return (mx - half, my), (mx + half, my)
    half = math.copysign(math.hypot(dx, dy) / 2, dy)
    return (mx, my - half), (mx, my + half)


def elevation_along(project, start, end, scale=100):
    """A new elevation looking to the left of a plan line, at its angle (tetragon.oblique), as
    Revit's elevation marker turned to a facade: its position on the line."""
    section_like = section(project, start, end, scale)
    titles = {d["title"] for d in project.get("drawings", []) if d["kind"] == "elevation"}
    n = 1
    while f"Elevation {n} - a" in titles:
        n += 1
    return {**section_like, "id": drawing_id(project, "elevation"), "kind": "elevation",
            "title": f"Elevation {n} - a"}  # fmt: skip


def elevation_facing(box, point):
    """Which way an elevation placed at a plan point looks, as Revit's elevation marker turns
    to the building: square to the side of the model's plan box (xmin, ymin, xmax, ymax) that
    the point lies furthest out from, toward it; inside the box, from the nearest side."""
    xmin, ymin, xmax, ymax = box
    x, y = point
    outside = {(0, 1): ymin - y, (0, -1): y - ymax, (1, 0): xmin - x, (-1, 0): x - xmax}
    return max(outside, key=outside.get)


def elevation(project, point, box, scale=100):
    """A new elevation drawing from a click in plan, as Revit's Elevation tool places one:
    looking at the model's side facing the click (elevation_facing), named on from the
    elevations there are ("Elevation 1 - a"). Tetragon's elevations are square to the axes."""
    look = elevation_facing(box, point)
    axis = "y" if look[1] else "x"
    # A view along axis x or y with direction s looks toward -s (tetragon.view_tools.view_spec).
    sign = -(look[1] or look[0])
    titles = {d["title"] for d in project.get("drawings", []) if d["kind"] == "elevation"}
    n = 1
    while f"Elevation {n} - a" in titles:
        n += 1
    return {
        "id": drawing_id(project, "elevation"),
        "title": f"Elevation {n} - a",
        "kind": "elevation",
        "axis": axis,
        "position_mm": round(point[0] if axis == "x" else point[1], 1),
        "direction": sign,
        "scale": scale,
        "detail": "architectural",
    }


def level_at(project, height_mm, tolerance_mm):
    """The level whose line a click at `height_mm` in a section or elevation picks: the
    nearest within the tolerance, or None."""
    storeys = [s for s in project["storeys"] if abs(s["elevation_mm"] - height_mm) <= tolerance_mm]
    return min(storeys, key=lambda s: abs(s["elevation_mm"] - height_mm), default=None)


def level(project, elevation_mm, name=None):
    """A new level (storey) at an elevation, as Revit's Level tool adds one: its height runs
    to the level above, or keeps the one below's."""
    storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    if any(abs(s["elevation_mm"] - elevation_mm) < 1 for s in storeys):
        raise ValueError("A level is already at that height")
    above = [s for s in storeys if s["elevation_mm"] > elevation_mm]
    below = [s for s in storeys if s["elevation_mm"] < elevation_mm]
    if above:
        height = above[0]["elevation_mm"] - elevation_mm
    else:
        height = below[-1]["height_mm"] if below else 3000.0
    taken = {s["id"] for s in storeys}
    n = len(storeys) + 1
    while f"level_{n}" in taken:
        n += 1
    return {
        "id": f"level_{n}",
        "name": name or f"Level {n}",
        "elevation_mm": round(float(elevation_mm), 1),
        "height_mm": round(float(height), 1),
    }


def plan_level(storeys, position_mm):
    """The level a floor plan cut at `position_mm` shows: the highest at or below its cut."""
    below = [s for s in storeys if s["elevation_mm"] <= position_mm]
    return max(below, key=lambda s: s["elevation_mm"], default=None)


def level_edited(project, storey_id, name=None, head_mm=None):
    """Revit's level head edited in a section or elevation: the level renamed, or moved to the
    height its head shows (`head_mm`, its elevation plus its finished floor offset).

    Renamed, its floor plans named after it take the new name, as Revit renames corresponding
    views. Moved, the level's floor plans move with it, the level below runs up to it and it
    still runs to the level above; walls whose tops met it (on the level below, and its own
    that met the level above) keep meeting it, as Revit's walls up to a level do, and stairs
    climb to it with their risers. A level stays between its neighbours.
    {"storeys", "drawings", "elements"}: the changed records only."""
    storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    storey = next((s for s in storeys if s["id"] == storey_id), None)
    if storey is None:
        raise ValueError(f"There is no level {storey_id}")
    changed = {"storeys": {}, "drawings": {}, "elements": {}}
    drawings = {d["id"]: d for d in project.get("drawings", [])}
    elements = {e["id"]: e for e in project["elements"]}
    new = dict(storey)
    if name is not None and name.strip() != storey["name"]:
        name = name.strip()
        if not name:
            raise ValueError("A level needs a name")
        if any(s["name"] == name for s in storeys if s["id"] != storey_id):
            raise ValueError(f"A level is named {name} already")
        new["name"] = name
        titles = {d["title"] for d in drawings.values() if d["kind"] == "plan"}
        for drawing in drawings.values():
            if (
                drawing["kind"] == "plan"
                and drawing["title"] == storey["name"]
                and name not in titles
                and plan_level(storeys, drawing["position_mm"]) is storey
            ):
                changed["drawings"][drawing["id"]] = {**drawing, "title": name}
    offset = storey.get("finished_floor_offset_mm", 0)
    if head_mm is not None and abs(head_mm - offset - storey["elevation_mm"]) >= 0.05:
        old, elevation = storey["elevation_mm"], round(float(head_mm) - offset, 1)
        index = storeys.index(storey)
        below = storeys[index - 1] if index > 0 else None
        above = storeys[index + 1] if index + 1 < len(storeys) else None
        for neighbour, passed in ((below, below and elevation <= below["elevation_mm"]),
                                  (above, above and elevation >= above["elevation_mm"])):  # fmt: skip
            if passed:
                raise ValueError(f"A level can't move past {neighbour['name']}")
        delta = elevation - old

        def reaches(record, top):
            return abs(record["elevation_mm"] + record["height_mm"] - top) < 1

        new["elevation_mm"] = elevation
        if above is not None and reaches(storey, above["elevation_mm"]):
            new["height_mm"] = round(above["elevation_mm"] - elevation, 1)
        if below is not None and reaches(below, old):
            changed["storeys"][below["id"]] = {
                **below,
                "height_mm": round(elevation - below["elevation_mm"], 1),
            }
        # Walls up to the moved level, below it, and walls of it up to the level above.
        for wall in elements.values():
            if wall["kind"] != "wall":
                continue
            top = wall.get("base_mm", 0) + wall["height_mm"]
            if below is not None and wall["storey"] == below["id"]:
                if abs(below["elevation_mm"] + top - old) < 1:
                    changed["elements"][wall["id"]] = {
                        **wall,
                        "height_mm": round(wall["height_mm"] + delta, 1),
                    }
            elif above is not None and wall["storey"] == storey_id:
                if abs(old + top - above["elevation_mm"]) < 1:
                    if wall["height_mm"] - delta <= 0:
                        raise ValueError(f"Wall {wall['id']} would have no height left")
                    changed["elements"][wall["id"]] = {
                        **wall,
                        "height_mm": round(wall["height_mm"] - delta, 1),
                    }
        # Floor plans keep their cut above their level, within it.
        for drawing in drawings.values():
            if drawing["kind"] != "plan":
                continue
            shown = plan_level(storeys, drawing["position_mm"])
            record = changed["drawings"].get(drawing["id"], drawing)
            if shown is storey:
                cut = drawing["position_mm"] - old
                room = (above["elevation_mm"] - elevation) if above else math.inf
                position = elevation + (cut if cut < room else room / 2)
            elif below is not None and shown is below and drawing["position_mm"] >= elevation:
                position = below["elevation_mm"] + (elevation - below["elevation_mm"]) / 2
            else:
                continue
            changed["drawings"][drawing["id"]] = {**record, "position_mm": round(position, 1)}
        # Stairs up to it, and from it to the level above, climb the new height.
        edited = {**project, "storeys": [{**s, **changed["storeys"].get(s["id"], {})}
                                         for s in project["storeys"] if s["id"] != storey_id]
                  + [new]}  # fmt: skip
        for stair in elements.values():
            if stair["kind"] != "stair" or stair["storey"] not in {
                storey_id,
                (below or {}).get("id"),
            }:
                continue
            try:
                record = {**stair, **stair_record(stair_redrawn(edited, stair))}
            except ValueError as exc:
                raise ValueError(f"{stair['id'].replace('_', ' ').capitalize()}: {exc}") from None
            if record != stair:
                changed["elements"][stair["id"]] = record
    if new != storey:
        changed["storeys"][storey_id] = new
    return {key: list(rows.values()) for key, rows in changed.items()}


# ---------------------------------------------------------------- joins, align, temporary dimensions

JOIN_MM = 1.0  # a wall's end this close to another's centre line is joined to it
PARALLEL_DEG = 0.5


def _unit(wall):
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    length = math.dist((x0, y0), (x1, y1))
    return (x1 - x0) / length, (y1 - y0) / length, length


def _parallel(a, b):
    ax, ay, _ = _unit(a)
    bx, by, _ = _unit(b)
    return abs(ax * by - ay * bx) < math.sin(math.radians(PARALLEL_DEG))


def _on_line(wall, point):
    """Whether a point is on a wall's centre line, its ends included."""
    ux, uy, length = _unit(wall)
    px, py = point[0] - wall["start"][0], point[1] - wall["start"][1]
    along, across = px * ux + py * uy, -px * uy + py * ux
    return abs(across) <= JOIN_MM and -JOIN_MM <= along <= length + JOIN_MM


def joined(elements, wall):
    """The walls joined to a wall as Revit joins them: those of its level with an end on its
    centre line, at a corner or a T-junction, as (wall, "start" or "end")."""
    out = []
    for other in elements:
        if other["kind"] != "wall" or other["id"] == wall["id"]:
            continue
        if other["storey"] != wall["storey"]:
            continue
        out += [(other, end) for end in ("start", "end") if _on_line(wall, other[end])]
    return out


def wall_chain(elements, wall):
    """The walls joined end to end with `wall` on its level, as Revit's Tab highlights a chain
    of walls: the wall first, then each wall with an end on an end of one already in the
    chain, outward. Ids."""
    walls = [e for e in elements if e["kind"] == "wall" and e["storey"] == wall["storey"]]
    chain, ends = [wall["id"]], [tuple(wall["start"]), tuple(wall["end"])]
    added = True
    while added:
        added = False
        for other in walls:
            if other["id"] in chain:
                continue
            mine = (tuple(other["start"]), tuple(other["end"]))
            if any(math.dist(p, q) <= JOIN_MM for p in mine for q in ends):
                chain.append(other["id"])
                ends += mine
                added = True
    return chain


def openings_kept(elements, before, after):
    """The doors, windows and wall paint regions of a wall whose ends moved, re-measured so
    they stay where they were; a ValueError if one no longer fits."""
    shift = _along(before, after["start"])[1]  # how far the start moved along the wall
    length = math.dist(after["start"], after["end"])
    out = []
    for opening in elements:
        if opening.get("host") != before["id"]:
            continue
        kind = opening.get("kind")
        if kind in ("window", "door"):
            offset = round(opening["offset_mm"] - shift, 1)
            if offset < 0 or offset + opening["width_mm"] > length:
                raise ValueError(f"{opening['id']} would no longer fit in {before['id']}")
            if offset != opening["offset_mm"]:
                out.append({**opening, "offset_mm": offset})
        elif kind == "paint" and opening.get("region_mm") is not None:
            a0, z0, a1, z1 = opening["region_mm"]
            na0, na1 = round(a0 - shift, 1), round(a1 - shift, 1)
            if na0 < -1e-6 or na1 > length + 1e-6:
                raise ValueError(f"{opening['id']} would no longer fit in {before['id']}")
            if na0 != a0 or na1 != a1:
                out.append({**opening, "region_mm": [na0, z0, na1, z1]})
    return out


def followed(elements, moves):
    """The walls joined to moved walls, stretched as Revit keeps walls joined: each joined end
    runs along its own wall to the moved wall's new centre line (a wall in line with it moves
    its end with it). `moves` maps the moved walls' ids to their moved records; those walls are
    not stretched. Doors and windows in a stretched wall stay where they were."""
    by_id = {e["id"]: e for e in elements}
    changed = {}
    for id, after in moves.items():
        before = by_id.get(id)
        if before is None or before["kind"] != "wall":
            continue
        dx = after["start"][0] - before["start"][0]
        dy = after["start"][1] - before["start"][1]
        for other, end in joined(elements, before):
            if other["id"] in moves:
                continue
            record = changed.setdefault(other["id"], dict(other))
            meet = None if _parallel(other, after) else line_crossing(other, after)
            if meet is None:
                meet = (other[end][0] + dx, other[end][1] + dy)
            record[end] = [round(meet[0], 3) + 0.0, round(meet[1], 3) + 0.0]
    out = []
    for id, record in changed.items():
        if math.dist(record["start"], record["end"]) < 1:
            raise ValueError(f"Wall {id} would vanish")
        out.append(record)
        out += openings_kept(elements, by_id[id], record)
    return out


def element_lines(element, host=None, prefer="faces"):
    """The plan lines Align picks on an element: a wall's two faces (or its centre line,
    preferring centrelines, as Revit's Options Bar offers), a door's or window's jambs."""
    if element["kind"] == "wall":
        (x0, y0), (x1, y1) = element["start"], element["end"]
        if prefer == "centerlines":
            return [((x0, y0), (x1, y1))]
        ux, uy, _ = _unit(element)
        h = element["thickness_mm"] / 2
        return [
            ((x0 - uy * s * h, y0 + ux * s * h), (x1 - uy * s * h, y1 + ux * s * h))
            for s in (1, -1)
        ]
    if element["kind"] in ("window", "door") and host is not None:
        ux, uy, _ = _unit(host)
        h = host["thickness_mm"] / 2
        x0, y0 = host["start"]
        lines = []
        for along in (element["offset_mm"], element["offset_mm"] + element["width_mm"]):
            px, py = x0 + ux * along, y0 + uy * along
            lines.append(((px - uy * h, py + ux * h), (px + uy * h, py - ux * h)))
        return lines
    return []


def line_distance(line, point):
    """A point's distance from a line, extended."""
    (ax, ay), (bx, by) = line
    length = math.dist((ax, ay), (bx, by))
    return abs((bx - ax) * (point[1] - ay) - (by - ay) * (point[0] - ax)) / length


def nearest_line(element, point, host=None, prefer="faces"):
    """The element's line (element_lines) nearest a picked point, or None."""
    lines = element_lines(element, host, prefer)
    return min(lines, key=lambda line: line_distance(line, point)) if lines else None


def segment_distance(line, point):
    """A point's distance from a line segment."""
    (ax, ay), (bx, by) = line
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if not length2 else ((point[0] - ax) * dx + (point[1] - ay) * dy) / length2
    t = max(0.0, min(1.0, t))
    return math.dist(point, (ax + t * dx, ay + t * dy))


def line_near(elements, point, tolerance_mm, storey, prefer="faces", grids=()):
    """The line Align picks at a plan point, as Revit highlights it under the cursor: the
    nearest wall face (or centre line) or door or window jamb of the level, or grid line
    (grids cross every level), within the tolerance, as (element, line); (None, None) if
    there is none. A grid comes back as {"kind": "grid", **grid}."""
    by_id = {e["id"]: e for e in elements}
    best = None
    candidates = [
        (element, line)
        for element in elements
        if element.get("storey") == storey and element["kind"] in ("wall", "window", "door")
        for line in element_lines(element, by_id.get(element.get("host")), prefer)
    ]
    candidates += [({"kind": "grid", **grid}, grid_line(grid)) for grid in grids]
    for element, line in candidates:
        distance = segment_distance(line, point)
        if distance <= tolerance_mm and (best is None or distance < best[0]):
            best = (distance, element, line)
    return (best[1], best[2]) if best else (None, None)


def grid_line(grid):
    """A grid's line in plan, start to end."""
    return (tuple(grid["start"]), tuple(grid["end"]))


def aligned(elements, reference, target, line):
    """Revit's Align (AL): `target` moved so its `line` (one of its element_lines) lies on the
    `reference` line. A wall moves square to itself onto a parallel reference, and the walls
    joined to it follow; a door or window slides along its wall to a reference across it; a
    grid (as line_near returns one) moves square to itself and comes back as a grid record.
    Returns the records that change."""
    (rx0, ry0), (rx1, ry1) = reference
    (lx0, ly0), (lx1, ly1) = line
    rl, ll = math.dist((rx0, ry0), (rx1, ry1)), math.dist((lx0, ly0), (lx1, ly1))
    if rl < 1 or ll < 1:
        raise ValueError("Align needs lines, not points")
    rux, ruy = (rx1 - rx0) / rl, (ry1 - ry0) / rl
    lux, luy = (lx1 - lx0) / ll, (ly1 - ly0) / ll
    if abs(rux * luy - ruy * lux) > math.sin(math.radians(PARALLEL_DEG)):
        raise ValueError("Align lines that are parallel: pick a reference parallel to the target")
    nx, ny = -ruy, rux
    gap = (rx0 - lx0) * nx + (ry0 - ly0) * ny  # how far the line must move, square to it
    if abs(gap) < 0.05:
        return []
    if target["kind"] == "wall":
        record = moved(target, gap * nx, gap * ny)
        record["start"] = list(tidy(record["start"]))
        record["end"] = list(tidy(record["end"]))
        return [record, *followed(elements, {target["id"]: record})]
    if target["kind"] in ("window", "door"):
        host = next(e for e in elements if e["id"] == target["host"])
        hux, huy, length = _unit(host)
        along = gap / (hux * nx + huy * ny)  # the jambs are square to the wall
        offset = round(target["offset_mm"] + along, 1)
        if offset < 0 or offset + target["width_mm"] > length:
            raise ValueError(f"{target['id']} would leave its wall {host['id']}")
        return [{**target, "offset_mm": offset}]
    if target["kind"] == "grid":
        grid = {key: value for key, value in target.items() if key != "kind"}
        dx, dy = gap * nx, gap * ny
        ends = {end: list(tidy((grid[end][0] + dx, grid[end][1] + dy))) for end in ("start", "end")}
        return [{**grid, **ends}]
    raise ValueError(f"Align moves walls, doors, windows and grids, not a {target['kind']}")


def wall_dimensions(elements, wall):
    """Revit's temporary dimensions for a selected wall: from its centre line to the centre
    line of the nearest parallel wall of its level on each side, where they overlap. Each is
    {"element", "value", "start", "end", "to", "across"}: typing a new value moves the wall."""
    ux, uy, length = _unit(wall)
    x0, y0 = wall["start"]
    nearest = {}
    for other in elements:
        if other["kind"] != "wall" or other["id"] == wall["id"]:
            continue
        if other["storey"] != wall["storey"] or not _parallel(wall, other):
            continue
        ends = [(p[0] - x0) * ux + (p[1] - y0) * uy for p in (other["start"], other["end"])]
        low, high = max(0.0, min(ends)), min(length, max(ends))
        across = -(other["start"][0] - x0) * uy + (other["start"][1] - y0) * ux
        if high - low < 1 or abs(across) < 1:
            continue
        side = across > 0
        if side not in nearest or abs(across) < abs(nearest[side][0]):
            nearest[side] = (across, (low + high) / 2, other["id"])
    out = []
    for across, at, to in (nearest[s] for s in (True, False) if s in nearest):
        start = (x0 + ux * at, y0 + uy * at)
        end = (start[0] - uy * across, start[1] + ux * across)
        out.append(
            {
                "element": wall["id"],
                "value": round(abs(across), 1),
                "start": tidy(start),
                "end": tidy(end),
                "to": to,
                "across": across,
            }
        )
    return out


def opening_stops(elements, host):
    """Where the walls meeting a wall cross its centre line, as distances from its start; its
    own ends included."""
    _, _, length = _unit(host)
    stops = {0.0, round(length, 3)}
    for other in elements:
        if other["kind"] != "wall" or other["id"] == host["id"]:
            continue
        if other["storey"] != host["storey"] or _parallel(host, other):
            continue
        meet = line_crossing(host, other)
        if meet is None or not _on_line(other, meet):
            continue
        along = _along(host, meet)[1]
        if 0 < along < length:
            stops.add(round(along, 3))
    return sorted(stops)


def opening_dimensions(elements, opening, host=None, outside_mm=600.0):
    """Revit's temporary dimensions for a door or window: from the centre lines of the nearest
    walls on either side (or its wall's ends) to its own centre line, drawn outside the wall.
    Each is {"element", "value", "start", "end", "stop", "before"}: typing a new value slides
    it along its wall."""
    from tetragon import wall_arcs

    host = host or next(e for e in elements if e["id"] == opening["host"])
    if wall_arcs.is_curved(host):
        # Along a curved wall: from its ends, drawn on the tangent at the opening.
        stops = [0.0, round(wall_arcs.length(host), 3)]
        host = wall_arcs.local_host(host, opening)
    else:
        stops = opening_stops(elements, host)
    ux, uy, _ = _unit(host)
    x0, y0 = host["start"]
    a, b = opening["offset_mm"], opening["offset_mm"] + opening["width_mm"]
    centre = (a + b) / 2
    before = max((s for s in stops if s <= a + JOIN_MM), default=None)
    after = min((s for s in stops if s >= b - JOIN_MM), default=None)
    out_by = host["thickness_mm"] / 2 + outside_mm  # the exterior is right of start→end

    def at(along):
        return tidy((x0 + ux * along + uy * out_by, y0 + uy * along - ux * out_by))

    out = []
    for stop, is_before in ((before, True), (after, False)):
        if stop is None:
            continue
        out.append(
            {
                "element": opening["id"],
                "value": round(abs(centre - stop), 1),
                "start": at(stop),
                "end": at(centre),
                "stop": stop,
                "before": is_before,
            }
        )
    return out


def selection_dimensions(elements, element):
    """Revit's temporary dimensions for one selected wall, door or window; none for others
    (nor for a curved wall: its parallel walls are no straight walls' measure)."""
    if element["kind"] == "wall" and element.get("arc_mm"):
        return []
    if element["kind"] == "wall":
        return wall_dimensions(elements, element)
    if element["kind"] in ("window", "door") and element.get("host"):
        return opening_dimensions(elements, element)
    return []


def dimension_edit(elements, dimension, value):
    """The records that change when a temporary dimension is given a new value, as Revit moves
    the selected element: a wall square to itself (its joined walls follow), a door or window
    along its wall."""
    if value <= 0:
        raise ValueError("A dimension must be positive")
    by_id = {e["id"]: e for e in elements}
    element = by_id[dimension["element"]]
    if element["kind"] == "wall":
        ux, uy, _ = _unit(element)
        across = dimension["across"]
        shift = across - math.copysign(value, across)  # along the wall's left normal
        if abs(shift) < 0.05:
            return []
        record = moved(element, -uy * shift, ux * shift)
        record["start"] = list(tidy(record["start"]))
        record["end"] = list(tidy(record["end"]))
        return [record, *followed(elements, {element["id"]: record})]
    from tetragon.wall_arcs import length as wall_length

    host = by_id[element["host"]]
    length = wall_length(host)
    stop = dimension["stop"]
    centre = stop + value if dimension["before"] else stop - value
    offset = round(centre - element["width_mm"] / 2, 1)
    if offset < 0 or offset + element["width_mm"] > length:
        raise ValueError(f"{element['id']} would leave its wall {host['id']}")
    return [] if offset == element["offset_mm"] else [{**element, "offset_mm": offset}]


def with_joins(elements, records):
    """Moved walls' records with the walls joined to them stretched to follow (Revit's Move
    without Disjoin), and those walls' openings kept in place."""
    moves = {r["id"]: r for r in records if r["kind"] == "wall"}
    taken = {r["id"] for r in records}
    return records + [r for r in followed(elements, moves) if r["id"] not in taken]


# ---------------------------------------------------------------- split, offset and array

SPLIT_KINDS = ("wall", "sweep", "cornice", "gutter")
MAX_ARRAY = 200  # members of one array, the selection included


def _vertices(element):
    """An element's plan line as 3D points: a wall's centre line, a sweep's path."""
    if element["kind"] == "wall":
        return [(*element["start"], 0.0), (*element["end"], 0.0)]
    return [tuple(p) for p in element["path"]]


def _distance_along(points, pick):
    """How far along a polyline (in 3D) the point of it nearest `pick` in plan lies."""
    best, walked, along = None, 0.0, 0.0
    for a, b in zip(points, points[1:], strict=False):
        dx, dy = b[0] - a[0], b[1] - a[1]
        plan = dx * dx + dy * dy
        t = 0.0 if not plan else ((pick[0] - a[0]) * dx + (pick[1] - a[1]) * dy) / plan
        t = max(0.0, min(1.0, t))
        off = math.dist(pick, (a[0] + t * dx, a[1] + t * dy))
        if best is None or off < best - 1e-9:
            best, along = off, walked + t * math.dist(a, b)
        walked += math.dist(a, b)
    return along


def _between(points, s0, s1):
    """The part of a polyline from distance s0 to s1 along it."""
    out, walked = [], 0.0
    for a, b in zip(points, points[1:], strict=False):
        length = math.dist(a, b)
        if walked + length >= s0 - 1e-9 and walked <= s1 + 1e-9:
            for s in (max(s0, walked), min(s1, walked + length)):
                t = 0.0 if not length else (s - walked) / length
                p = tuple(round(a[i] + t * (b[i] - a[i]), 3) + 0.0 for i in range(3))
                if not out or math.dist(out[-1], p) > 1e-6:
                    out.append(p)
        walked += length
    return out


def _cuts(element, picks):
    """Where Split Element cuts an element: distances along it, sorted, each within 1 mm of a
    corner snapped to it. A cut at an end splits nothing."""
    points = _vertices(element)
    corners, walked = [0.0], 0.0
    for a, b in zip(points, points[1:], strict=False):
        walked += math.dist(a, b)
        corners.append(walked)
    cuts = []
    for pick in picks:
        s = _distance_along(points, pick)
        s = next((c for c in corners if abs(c - s) < 1), s)
        if s < 1 or s > walked - 1:
            raise ValueError(f"Split {element['id']} between its ends")
        cuts.append(s)
    cuts.sort()
    if len(cuts) == 2 and cuts[1] - cuts[0] < 1:
        raise ValueError("Pick two different points to delete the segment between them")
    return points, cuts, walked


def split_mark(element, pick):
    """Where Split Element would cut an element at `pick`, for its preview: (the point in plan,
    the distance from its start, the distance to its end); a ValueError at an end."""
    points, (cut,), length = _cuts(element, [pick])
    point = _between(points, cut, length)[0]
    return (point[0], point[1]), cut, length - cut


def _segments_between(points, s0, s1):
    """The indices of a polyline's segments with some of their length between s0 and s1 along
    it: the segments _between's part runs along."""
    out, walked = [], 0.0
    for i, (a, b) in enumerate(zip(points, points[1:], strict=False)):
        size = math.dist(a, b)
        if min(s1, walked + size) - max(s0, walked) > 1e-6:
            out.append(i)
        walked += size
    return out


def _split_run(element, first, second, points, cuts, length, until):
    """Split Element on a gutter run: each part keeps the eaves of the segments it runs along,
    and a stop-end closes it at the cut. A run round a roof has no ends: it opens at the cut
    (with Delete Inner Segment, the part between the cuts goes) and stays one run, from the
    last cut round to the first. Returns the parts."""
    from tetragon.gutter_runs import closed

    eaves = element["gutter_eaves"]
    outlets = element.get("gutter_outlets", [])

    def part(s0, s1):
        return [list(p) for p in _between(points, s0, s1)], [
            eaves[i] for i in _segments_between(points, s0, s1)
        ]

    def outside(outlet):  # clear of every cut, else refused
        radius = outlet["diameter_mm"] / 2
        if all(abs(outlet["offset_mm"] - cut) > radius for cut in cuts):
            return True
        raise ValueError(f"An outlet of {element['id']} is at the split: split beside it")

    def kept(outlet):
        return until is None or not cuts[0] < outlet["offset_mm"] < cuts[1]

    if closed(element["path"]):
        (tail, tail_eaves), (head, head_eaves) = part(cuts[-1], length), part(0, cuts[0])
        first["path"], first["gutter_eaves"] = tail + head[1:], tail_eaves + head_eaves
        if outlets:
            first["gutter_outlets"] = [
                {**o, "offset_mm": round((o["offset_mm"] - cuts[-1]) % length, 1) + 0.0}
                for o in outlets
                if outside(o) and kept(o)
            ]
        return [first]
    first["path"], first["gutter_eaves"] = part(0, cuts[0])
    second["path"], second["gutter_eaves"] = part(cuts[-1], length)
    if outlets:
        first["gutter_outlets"] = [o for o in outlets if outside(o) and o["offset_mm"] < cuts[0]]
        second["gutter_outlets"] = [
            {**o, "offset_mm": round(o["offset_mm"] - cuts[-1], 1) + 0.0}
            for o in outlets
            if outside(o) and o["offset_mm"] > cuts[-1]
        ]
    return [first, second]


def split(elements, element_id, pick, until=None, drawings=()):
    """Revit's Split Element (SL): a wall, sweep, cornice or gutter cut in two at the point of
    it nearest `pick`. The part from its start keeps its id; the rest is a new element of the
    same type. Doors and windows go with the part they stand in, elements cut or capped by it
    are cut or capped by both parts, and a party-wall line goes to the part it lies on. With
    `until` (Delete Inner Segment), the part between the two points goes, with the doors and
    windows in it.

    Returns (records, ids removed, drawings changed); a ValueError if something stands across
    a cut."""
    by_id = {e["id"]: e for e in elements}
    element = by_id[element_id]
    if element["kind"] not in SPLIT_KINDS:
        raise ValueError(f"Split Element cuts walls, sweeps and gutters, not {element['id']}")
    points, cuts, length = _cuts(element, [pick] if until is None else [pick, until])
    first, second = dict(element), dict(element)
    second["id"] = new_id(elements, element["kind"])
    second.pop("name", None)
    head, tail = _between(points, 0, cuts[0]), _between(points, cuts[-1], length)
    if element["kind"] == "wall":
        first["end"], second["start"] = list(head[-1][:2]), list(tail[0][:2])
        # Each part keeps the join at the end it keeps; the cut joins nothing yet.
        first.pop("end_join", None)
        second.pop("start_join", None)
    elif element.get("gutter_eaves"):
        parts = _split_run(element, first, second, points, cuts, length, until)
    else:
        first["path"], second["path"] = [list(p) for p in head], [list(p) for p in tail]
        outlets = ([], [])
        for outlet in element.get("gutter_outlets", []):
            radius = outlet["diameter_mm"] / 2
            if outlet["offset_mm"] + radius < cuts[0]:
                outlets[0].append(outlet)
            elif outlet["offset_mm"] - radius > cuts[-1]:
                outlets[1].append({**outlet, "offset_mm": outlet["offset_mm"] - cuts[-1]})
            elif until is None or not cuts[0] < outlet["offset_mm"] < cuts[1]:
                raise ValueError(f"An outlet of {element['id']} is at the split: split beside it")
        if element.get("gutter_outlets"):
            first["gutter_outlets"], second["gutter_outlets"] = outlets
    if not element.get("gutter_eaves"):
        parts = [first, second]
    records, removed = list(parts), []
    two = any(part is second for part in parts)  # a run round a roof opens as one
    for other in elements:
        if other.get("host") == element_id and other["kind"] in ("window", "door"):
            start, end = other["offset_mm"], other["offset_mm"] + other["width_mm"]
            if end <= cuts[0] + 1e-6:
                continue
            if start >= cuts[-1] - 1e-6:
                records.append(
                    {**other, "host": second["id"], "offset_mm": round(start - cuts[-1], 3) + 0.0}
                )
            elif until is not None and start >= cuts[0] - 1e-6 and end <= cuts[1] + 1e-6:
                removed.append(other["id"])
            else:
                raise ValueError(f"{other['id']} stands across the split: split beside it")
            continue
        joined = {}
        for key in ("trim_by", "cap_by", "base_by"):
            if two and element_id in other.get(key, []):
                ids = other[key]
                at = ids.index(element_id) + 1
                joined[key] = ids[:at] + [second["id"]] + ids[at:]
        if joined:
            records.append({**other, **joined})
    changed = []
    gone = set(removed)
    for drawing in drawings:
        record, touched = dict(drawing), False
        selected = drawing.get("element_ids") or []
        if element_id in selected or gone & set(selected):
            record["element_ids"] = [
                i
                for e in selected
                if e not in gone
                for i in ([e, second["id"]] if e == element_id and two else [e])
            ]
            touched = True
        annotations = []
        for annotation in drawing.get("annotations", []):
            if (
                annotation.get("kind") == "party_line"
                and annotation.get("host_wall_id") == element_id
            ):
                reach = element["thickness_mm"] / 2 + 1e-6
                on = [
                    all(
                        segment_distance((part["start"], part["end"]), p[:2]) <= reach
                        for p in annotation["points"]
                    )
                    for part in (first, second)
                ]
                if not on[0] and on[1]:
                    annotation = {**annotation, "host_wall_id": second["id"]}
                    touched = True
                elif not on[0]:
                    raise ValueError(
                        f"The party-wall line {annotation['id']} in {drawing['title']} runs "
                        "across the split"
                    )
            annotations.append(annotation)
        if touched:
            changed.append({**record, "annotations": annotations})
    return records, removed, changed


def offset(elements, wall_id, side, distance_mm, copy=True):
    """Revit's Offset (OF) on a wall: moved, or copied, `distance_mm` square to itself toward
    the side the point `side` is on. Moved, the walls joined to it follow and its doors and
    windows go with it; copied, the copy is the wall alone, under a new id."""
    wall = next(e for e in elements if e["id"] == wall_id)
    if wall["kind"] != "wall":
        raise ValueError(f"Offset moves walls, not {wall_id}")
    if not distance_mm > 0:
        raise ValueError("Offset needs a distance above 0")
    ux, uy, _ = _unit(wall)
    across = (side[0] - wall["start"][0]) * -uy + (side[1] - wall["start"][1]) * ux
    sign = 1 if across >= 0 else -1
    dx, dy = -uy * distance_mm * sign, ux * distance_mm * sign
    dx, dy = round(dx, 3) + 0.0, round(dy, 3) + 0.0
    if copy:
        return copied(elements, [wall_id], dx, dy)
    return with_joins(elements, moved_all(elements, [wall_id], dx, dy))


def arrayed(elements, ids, dx, dy, number, last=False):
    """Revit's linear Array (AR), without Group and Associate: `number` members in all, the
    selection the first, each the next moved by (dx, dy); with `last` (Move To: Last), (dx,
    dy) runs to the last member and the others are spaced between."""
    number = int(number)
    if not 2 <= number <= MAX_ARRAY:
        raise ValueError(f"An array has 2 to {MAX_ARRAY} members")
    if math.hypot(dx, dy) < 1:
        raise ValueError("An array needs two different points")
    if last:
        dx, dy = dx / (number - 1), dy / (number - 1)
    out = []
    for i in range(1, number):
        step = (round(dx * i, 3) + 0.0, round(dy * i, 3) + 0.0)
        out += copied(elements + out, ids, *step)
    return out


# ---------------------------------------------------------------- plan views


PLAN_CUT_MM = 1200.0  # Revit's default cut plane above the level
CEILING_CUT_MM = 2300.0  # and a reflected ceiling plan's


def floor_plan(project, storey_id, scale=100, mode="cut"):
    """A new floor plan of a level, as Revit's View › Floor Plan makes one: named after the
    level (a second plan of it gets "(1)"), cut 1200 above it, or halfway up a low level. With
    `mode` "ceiling", Revit's Reflected Ceiling Plan: cut 2300 above it (or 300 under the
    level above), named after the level among the ceiling plans."""
    storey = next(s for s in project["storeys"] if s["id"] == storey_id)
    ceiling = mode == "ceiling"
    titles = {d["title"] for d in project.get("drawings", [])
              if (d.get("plan_mode") == "ceiling") == ceiling}  # fmt: skip
    title, n = storey["name"], 1
    while title in titles:
        title = f"{storey['name']}({n})"
        n += 1
    if ceiling:
        cut = min(CEILING_CUT_MM, storey["height_mm"] - 300)
    else:
        cut = min(PLAN_CUT_MM, storey["height_mm"] / 2)
    return {
        "id": drawing_id(project, "ceiling_plan" if ceiling else "plan"),
        "title": title,
        "kind": "plan",
        "axis": "z",
        "position_mm": round(storey["elevation_mm"] + cut, 1),
        "scale": scale,
        "detail": "architectural",
        **({"plan_mode": "ceiling"} if ceiling else {}),
    }


CALLOUT_SCALES = (20, 25, 50, 100, 200)  # a new callout's: the closest its region fits at


def callout(project, parent_id, first, second, paper=None):
    """Revit's Callout: a new view of the view `parent_id`'s region between two corners
    (points in the parent's own frame, as its tools pick them: tetragon.detailing.view_frame),
    closer: the same kind of view at the same place, cropped to the region (Crop View on, its
    crop region shown), at the largest of CALLOUT_SCALES its region fits its paper at, named
    "Callout of <parent>". Its parent marks it (architectural_drawings)."""
    from tetragon.detailing import view_frame
    from tetragon.sheet_composition import PAPER
    from tetragon.view_tools import crop_axes

    drawings = project.get("drawings", [])
    parent = next((d for d in drawings if d["id"] == parent_id), None)
    if parent is None or parent["kind"] not in ("plan", "section", "elevation"):
        raise ValueError("A callout is of a floor plan, section or elevation")
    to3d, depth = view_frame(parent)[1], parent.get("position_mm", 0)
    a, b = crop_axes(parent)
    corners = [to3d(p, depth) for p in (first, second)]
    low = [min(c[axis] for c in corners) for axis in (a, b)]
    high = [max(c[axis] for c in corners) for axis in (a, b)]
    if high[0] - low[0] < 100 or high[1] - low[1] < 100:
        raise ValueError("A callout's region is at least 100 mm each way")
    paper = paper or parent.get("paper", "A3")
    width, height = PAPER[paper]
    # Room on the paper for the view, as architectural_drawings leaves it (and some to spare).
    room = (width - 140, height - 165)
    scale = next((s for s in CALLOUT_SCALES
                  if (high[0] - low[0]) / s <= room[0] and (high[1] - low[1]) / s <= room[1]),
                 CALLOUT_SCALES[-1])  # fmt: skip
    titles = {d["title"] for d in drawings}
    title, n = f"Callout of {parent['title']}", 1
    while title in titles:
        title = f"Callout of {parent['title']} ({n})"
        n += 1
    kept = ("kind", "axis", "position_mm", "direction", "detail", "plan_mode", "phase",
            "phase_filter", "element_ids", "area_scheme", "color_scheme")  # fmt: skip
    return {
        **{key: parent[key] for key in kept if parent.get(key) is not None},
        "id": drawing_id(project, "callout"),
        "title": title,
        "scale": scale,
        "paper": paper,
        "crop_view": True,
        "crop_region_visible": True,
        "crop_region_mm": [round(v, 1) for v in (*low, *high)],
        "callout_of": parent_id,
    }


def planned_levels(project, mode="cut"):
    """The ids of levels that have a floor plan (a plan cut within them), or with `mode`
    "ceiling" a reflected ceiling plan."""
    storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    out = set()
    for drawing in project.get("drawings", []):
        if drawing["kind"] != "plan":
            continue
        if (drawing.get("plan_mode") == "ceiling") != (mode == "ceiling"):
            continue
        below = [s for s in storeys if s["elevation_mm"] <= drawing.get("position_mm", 0)]
        if below:
            out.add(below[-1]["id"])
    return out


# ---------------------------------------------------------------- roof gutters


def sweep_along_walls(walls, height_mm):
    """A wall sweep's path along picked walls, as Revit's Wall Sweep runs: on each wall's
    exterior face (right of its start to end, Tetragon's local -y) at `height_mm` above the
    level, turning where one wall's face meets the next's, closed where the last wall meets
    the first. The walls lie on the path's right, so a profile's +x (left of the path, as
    sweeps take a profile) projects out from the faces: a cornice's projection.

    `walls` are picked in order along the run. Returns [[x, y, z], ...]; a ValueError where
    one wall doesn't meet the next."""
    if not walls:
        raise ValueError("Pick at least one wall")
    count = len(walls)
    runs = []  # each wall's face, from the end the run comes in at to the end it leaves by
    for i, wall in enumerate(walls):
        ends = ("start", "end")
        if count > 1:
            other = walls[i + 1] if i + 1 < count else walls[i - 1]
            near = min(
                ends, key=lambda k: segment_distance((other["start"], other["end"]), wall[k])
            )
            if segment_distance((other["start"], other["end"]), wall[near]) > other["thickness_mm"]:
                raise ValueError(
                    f"Walls {wall['id']} and {other['id']} don't meet: pick them in order"
                )
            leave = near if i + 1 < count else ("end" if near == "start" else "start")
            ends = ("end", "start") if leave == "start" else ("start", "end")
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        size = math.hypot(x2 - x1, y2 - y1)
        half = wall["thickness_mm"] / 2
        rx, ry = (y2 - y1) / size * half, -(x2 - x1) / size * half  # to its exterior face
        face = {k: (wall[k][0] + rx, wall[k][1] + ry) for k in ("start", "end")}
        runs.append((face[ends[0]], face[ends[1]]))

    def meet(a, b):
        (ax, ay), (bx, by) = a
        (cx, cy), (dx, dy) = b
        rx, ry, sx, sy = bx - ax, by - ay, dx - cx, dy - cy
        denominator = rx * sy - ry * sx
        if abs(denominator) < 1e-9 * math.hypot(rx, ry) * math.hypot(sx, sy):
            return (bx, by)  # in line: the faces run straight on
        t = ((cx - ax) * sy - (cy - ay) * sx) / denominator
        return (ax + t * rx, ay + t * ry)

    first, last = walls[0], walls[-1]
    # Closed where the last wall comes back to the first.
    line = (first["start"], first["end"])
    closed = (
        count > 2
        and min(segment_distance(line, last[k]) for k in ("start", "end"))
        <= (first["thickness_mm"])
    )
    points = [meet(runs[i], runs[i + 1]) for i in range(count - 1)]
    if closed:
        points = [meet(runs[-1], runs[0]), *points]
        points.append(points[0])
    else:
        points = [runs[0][0], *points, runs[-1][1]]
    # Keep the walls on the right: a run passing a wall from its start to its end has it on
    # the left (its exterior is on its right), so turn the path round.
    if math.dist(runs[0][0], (first["start"][0], first["start"][1])) < math.dist(
        runs[0][1], (first["start"][0], first["start"][1])
    ):
        points.reverse()
    return [[round(x, 3) + 0.0, round(y, 3) + 0.0, float(height_mm)] for x, y in points]


def footprint(roof):
    """A roof by footprint's outline in plan (its origin and rotation applied)."""
    a = math.radians(roof.get("rotation_deg", 0))
    c, s = math.cos(a), math.sin(a)
    ox, oy = roof["origin"]
    return [(ox + c * x - s * y, oy + s * x + c * y) for x, y in roof["outline"]]


# Revit's Edit Boundary (a floor) and Edit Footprint (a roof by footprint): the sketch is the
# boundary's plan points and, for each edge, the edge of the element it came from (None for
# none), so a roof's gables stay on their edges as corners are added and removed.


def boundary(element):
    """The sketch of a floor's or ceiling's boundary or a roof by footprint's footprint: (plan
    points, edges), edge i running from point i to i + 1 and coming from the element's edge
    i."""
    if element["kind"] in ("slab", "ceiling"):
        points = [(float(x), float(y)) for x, y in element["outline"]]
    elif element["kind"] == "roof" and element.get("roof_type") == "outline":
        points = footprint(element)
    else:
        raise ValueError("Edit Boundary edits a floor, a ceiling or a roof by footprint")
    return points, list(range(len(points)))


def vertex_inserted(points, edges, edge, point):
    """The sketch with a corner added at `point` on edge `edge`: both halves come from it."""
    return [*points[: edge + 1], tuple(point), *points[edge + 1 :]], [
        *edges[: edge + 1],
        edges[edge],
        *edges[edge + 1 :],
    ]


def vertex_removed(points, edges, index):
    """The sketch without corner `index`: the edges either side of it become one, which comes
    from the first of them. A boundary keeps three corners."""
    if len(points) <= 3:
        raise ValueError("A boundary needs at least three corners")
    return [p for i, p in enumerate(points) if i != index], [
        e for i, e in enumerate(edges) if i != index
    ]


def boundary_edited(element, points, edges):
    """The floor, ceiling or roof by footprint with its boundary set to the sketch's plan
    points. A roof keeps its origin and rotation, and its gables on the edges they came from; a
    roof whose slopes would no longer meet is refused."""
    if element["kind"] in ("slab", "ceiling"):
        outline = [[round(x, 1) + 0.0, round(y, 1) + 0.0] for x, y in points]
        return {**element, "outline": outline}
    from tetragon.roof_skeleton import skeleton

    a = math.radians(element.get("rotation_deg", 0))
    c, s = math.cos(a), math.sin(a)
    ox, oy = element["origin"]
    local = [(c * (x - ox) + s * (y - oy), -s * (x - ox) + c * (y - oy)) for x, y in points]
    area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(local, local[1:] + local[:1], strict=True))
    if area <= 0:
        raise ValueError("The footprint turned inside out: keep its corners in order")
    gables = set(element.get("gable_edges", []))
    gable_edges = sorted(i for i, old in enumerate(edges) if old in gables)
    if len(gable_edges) == len(local) and element.get("pitch_deg", 35) > 0:
        raise ValueError("At least one edge must define the roof's slope")
    if (element.get("pitch_deg", 35) > 0 or element.get("profile")) and skeleton(
        local, [0.0 if i in gable_edges else 1.0 for i in range(len(local))]
    ) is None:
        raise ValueError("The roof's slopes over this footprint would not meet")
    xs, ys = [p[0] for p in local], [p[1] for p in local]
    record = {
        **element,
        "outline": [[round(x, 1) + 0.0, round(y, 1) + 0.0] for x, y in local],
        "length_mm": round(max(xs) - min(xs), 1),
        "width_mm": round(max(ys) - min(ys), 1),
    }
    record.pop("gable_edges", None)
    if gable_edges:
        record["gable_edges"] = gable_edges
    return record


def floor_edge(elements, point, tolerance, storey=None):
    """The boundary edge of a floor (of `storey`, if given) nearest a plan point and within
    `tolerance` of it: (floor, edge index; edge i runs from point i to i + 1) or None."""
    best = None
    for slab in elements:
        if slab["kind"] != "slab" or (storey is not None and slab.get("storey") != storey):
            continue
        ring = [tuple(p[:2]) for p in slab["outline"]]
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = dx * dx + dy * dy
            t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length))
            d = math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, slab, i)
    return (best[1], best[2]) if best else None


def floor_sloped(slab, edge, slope_pct):
    """Revit's Defines Slope on a floor's boundary edge (tetragon.floor_slope): the floor
    rising `slope_pct` per cent away from `edge` (falling where negative). The edge that
    defines its slope already, at that slope, makes it flat again."""
    current = slab.get("slope") or {}
    record = dict(slab)
    if current.get("edge") == edge and current.get("slope_pct") == slope_pct or not slope_pct:
        record.pop("slope", None)
        return record
    record["slope"] = {"edge": edge, "slope_pct": float(slope_pct)}
    return record


def refusal(exc):
    """A record's validation error as a tool says it: its first problem, plainly."""
    error = exc.errors()[0]
    where = ".".join(str(part) for part in error.get("loc", ()))
    text = error["msg"].removeprefix("Value error, ")
    return f"{where}: {text}" if where and error.get("type") != "value_error" else text


def floor_under(elements, point, storey=None):
    """The floor (of `storey`, if given) a plan point lies on, not in one of its openings: the
    smallest such floor, or None."""
    from tetragon.geometry2d import inside

    found = []
    for slab in elements:
        if slab["kind"] != "slab" or (storey is not None and slab.get("storey") != storey):
            continue
        ring = [tuple(p[:2]) for p in slab["outline"]]
        if not inside(point, ring):
            continue
        if any(inside(point, [tuple(p[:2]) for p in hole]) for hole in slab.get("openings", [])):
            continue
        from tetragon.schedules import polygon_area

        found.append((polygon_area(ring), slab))
    return min(found, key=lambda f: f[0])[1] if found else None


def floor_drained(slab, point, depth_mm=20.0, tolerance=300.0):
    """Revit's Add Point for a floor laid to falls (tetragon.floor_falls): the floor with a
    drain added at `point`, `depth_mm` deep, beside those it has; a click on one of its drains
    (within `tolerance`) takes that one away. One drain is the floor's `drain`, several its
    `drains`. Refused, with the reason, where the floor can't fall to it."""
    from pydantic import ValidationError

    from tetragon.models import Slab

    record = {k: v for k, v in slab.items() if k not in ("drain", "drains")}
    current = list(slab.get("drains") or ([slab["drain"]] if slab.get("drain") else []))
    near = [d for d in current if math.dist(d["point"], point) <= tolerance]
    if near:
        current.remove(min(near, key=lambda d: math.dist(d["point"], point)))
    else:
        current.append({"point": [round(point[0], 1), round(point[1], 1)],
                        "depth_mm": float(depth_mm)})  # fmt: skip
    if len(current) == 1:
        record["drain"] = current[0]
    elif current:
        record["drains"] = current
    try:
        Slab.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def floor_corner_at(elements, point, storey, tolerance):
    """The floor of `storey` with an outline corner within `tolerance` of a plan point, and the
    corner's index: (floor, index), the nearest, or None."""
    best = None
    for slab in elements:
        if slab["kind"] != "slab" or slab.get("storey") != storey:
            continue
        for i, corner in enumerate(slab["outline"]):
            d = math.dist(corner[:2], point[:2])
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, slab, i)
    return (best[1], best[2]) if best else None


def floor_corner_raised(slab, index, height_mm):
    """Revit's Modify Sub Elements on a floor: its outline corner `index` set `height_mm` above
    the floor (models.Slab.vertex_offsets_mm), the floor warped through its corners; with every
    corner back at 0 it is flat again. Refused, with the reason, on a sloped or drained floor
    or where the floor can't take it."""
    from pydantic import ValidationError

    from tetragon.models import Slab

    if slab.get("slope"):
        raise ValueError("The floor slopes by Defines Slope: take its slope off to move corners")
    if slab.get("drain") or slab.get("drains"):
        raise ValueError("The floor falls to drains: take them off to move corners")
    if not 0 <= index < len(slab["outline"]):
        raise ValueError(f"The floor has no corner {index}")
    offsets = list(slab.get("vertex_offsets_mm") or [0.0] * len(slab["outline"]))
    offsets[index] = round(float(height_mm), 1)
    record = {k: v for k, v in slab.items() if k != "vertex_offsets_mm"}
    if any(offsets):
        record["vertex_offsets_mm"] = offsets
    try:
        Slab.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def curtain_bay_at(elements, point, tolerance, storey=None):
    """The curtain wall (of `storey`, if given) within `tolerance` of a plan point and the bay
    the point lies in, between the wall's own grid lines (curtain.u_lines): (wall, bay index)
    or None."""
    from tetragon.curtain import u_lines

    best = None
    for wall in elements:
        if wall["kind"] != "wall" or not wall.get("curtain"):
            continue
        if storey is not None and wall.get("storey") != storey:
            continue
        (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
        length = math.dist((ax, ay), (bx, by))
        t = ((point[0] - ax) * (bx - ax) + (point[1] - ay) * (by - ay)) / length
        if not 0 <= t <= length:
            continue
        d = abs((bx - ax) * (point[1] - ay) - (by - ay) * (point[0] - ax)) / length
        if d <= tolerance + wall["thickness_mm"] / 2 and (best is None or d < best[0]):
            lines = u_lines(wall)
            bay = next((k for k in range(len(lines) - 1) if t < lines[k + 1]), len(lines) - 2)
            best = (d, wall, bay)
    return (best[1], best[2]) if best else None


def curtain_bay_span(wall, bay):
    """Where a curtain wall's bay runs along it: (from, to) mm from its start, between its
    grid lines (curtain.u_lines)."""
    from tetragon.curtain import u_lines

    lines = u_lines(wall)
    return lines[bay], lines[bay + 1]


def curtain_walls(
    project,
    storey_id,
    points,
    grid,
    height_mm=None,
    thickness_mm=150.0,
    closed=False,
    role="exterior",
):
    """Revit's Curtain Wall drawn as a chain: a straight curtain wall on each leg of `points`
    ([[x, y], ...] local mm, 2 to 50, legs 300 mm or longer) on storey_id, its base at the
    level, height_mm high (the storey's height when left out), each taking the curtain grid
    `grid` (models.CurtainGrid's fields). Consecutive legs share their ends, so they meet at
    their corners on an L join or the grid's corner mullion (tetragon.curtain.curtain_corners);
    `closed` adds the leg back to the first point. Returns the new wall records."""
    storey = next((s for s in project["storeys"] if s["id"] == storey_id), None)
    if storey is None:
        raise ValueError(f"There is no level {storey_id}")
    corners = [tuple(float(v) for v in p[:2]) for p in points]
    if not 2 <= len(corners) <= 50:
        raise ValueError("A curtain wall chain takes 2 to 50 points")
    legs = list(zip(corners, corners[1:] + corners[:1] if closed else corners[1:], strict=False))
    if closed and len(corners) < 3:
        raise ValueError("A closed curtain wall chain takes 3 points or more")
    if short := [i for i, (a, b) in enumerate(legs) if math.dist(a, b) < 300]:
        raise ValueError(f"Legs {short} are shorter than 300 mm")
    elements = list(project["elements"])
    records = []
    for a, b in legs:
        record = {"id": new_id(elements, "wall"), "kind": "wall", "storey": storey_id,
                  "start": list(a), "end": list(b),
                  "height_mm": height_mm or storey["height_mm"],
                  "thickness_mm": thickness_mm, "role": role, "curtain": dict(grid)}  # fmt: skip
        elements.append(record)
        records.append(record)
    return records


def curtain_grid_line(wall, at_mm, axis="u", remove=False, tolerance_mm=100.0):
    """Revit's Curtain Grid: the curtain wall record with a grid line added `at_mm` along it
    ("u": from its start) or up it ("v": from its base), or, with `remove`, its grid line
    nearest there (within `tolerance_mm`) taken away. Its grid's lines become ones placed by
    hand (its layout's, then this change), as Revit's do once a line is placed. Refused, with
    the reason, where the line doesn't fit."""
    from pydantic import ValidationError

    from tetragon.curtain import u_lines, v_lines
    from tetragon.models import Wall

    if wall.get("kind") != "wall" or not wall.get("curtain"):
        raise ValueError(f"{wall.get('id')} is not a curtain wall")
    if axis not in ("u", "v"):
        raise ValueError("A curtain grid line runs up (u) or along (v) the wall")
    lines = (u_lines if axis == "u" else v_lines)(wall)
    inner = [round(x, 1) for x in lines[1:-1]]
    at = round(float(at_mm), 1)
    if remove:
        if not inner:
            raise ValueError(f"{wall['id']} has no {'vertical' if axis == 'u' else 'horizontal'} "
                             "grid lines to remove")  # fmt: skip
        nearest = min(inner, key=lambda x: abs(x - at))
        if abs(nearest - at) > tolerance_mm:
            raise ValueError(f"No grid line within {tolerance_mm:g} mm of {at:g}")
        inner.remove(nearest)
    else:
        if not 0 < at < lines[-1]:
            raise ValueError(f"A grid line lies inside the wall (0 to {lines[-1]:g})")
        if any(abs(x - at) < 1 for x in inner):
            raise ValueError(f"There is a grid line at {at:g} already")
        inner = sorted([*inner, at])
    grid = {k: v for k, v in wall["curtain"].items()
            if k not in (f"{axis}_layout", f"{axis}_number")}  # fmt: skip
    record = {**wall, "curtain": {**grid, f"{axis}_lines_mm": inner}}
    try:
        Wall.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def form_face_at(elements, point, tolerance, storey=None, curved=False):
    """The face of an in-place form (of `storey`, if given) a plan click picks, as Revit's
    Curtain System by Face picks a mass's faces: (form, "side:N") for the side over the outline
    edge N within `tolerance` of the point, else (form, "top") inside its outline; None off
    every form. A click within `tolerance` of a revolution's upright curved side picks its
    facet there (form, "round:K"). Voids have no faces to pick. With `curved` (Roof by Face),
    a click within a revolution's widest circle picks its curved top."""
    from tetragon.curtain_system import face_keys, round_band, round_facets

    forms = [f for f in elements if f["kind"] == "form" and not f.get("void") and face_keys(f)
             and f.get("shape") != "revolution"  # its outline is no face of it
             and (storey is None or f.get("storey") == storey)]  # fmt: skip
    if curved:
        for f in elements:
            if (
                f["kind"] == "form"
                and not f.get("void")
                and f.get("shape") == "revolution"
                and (storey is None or f.get("storey") == storey)
                and math.dist(f["axis"], point[:2]) <= max(r for r, _ in f["profile"])
            ):
                return f, "top"
    best = None
    for form in elements:  # a drum's facet: near its upright curved side, at the click's angle
        if (form["kind"] != "form" or form.get("void") or form.get("shape") != "revolution"
                or (storey is not None and form.get("storey") != storey)):  # fmt: skip
            continue
        band = round_band(form)
        if band is None:
            continue
        (cx, cy), n = form["axis"], round_facets(form)
        d = abs(math.dist((cx, cy), point[:2]) - band[0])
        if d <= tolerance and (best is None or d < best[0]):
            angle = math.atan2(point[1] - cy, point[0] - cx) % (2 * math.pi)
            best = (d, form, f"round:{int(angle / (2 * math.pi / n)) % n}")
    for form in forms:
        ring = [tuple(p[:2]) for p in form["outline"]]
        for i, (a, b) in enumerate(zip(ring, ring[1:] + ring[:1], strict=True)):
            d = segment_distance((a, b), point[:2])
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, form, f"side:{i}")
    if best:
        return best[1], best[2]
    return next(((f, "top") for f in forms
                 if inside([tuple(p[:2]) for p in f["outline"]], point[:2])), None)  # fmt: skip


def system_cell_at(elements, point, tolerance, storey=None):
    """The curtain system cell a plan click picks: near a side of its form, that face's bay
    there (every row); inside its form, the top's cell there when the system lies on its top.
    (system, form, face, bay, row or None), or None."""
    from tetragon.curtain_system import cell_at

    found = form_face_at(elements, point, tolerance, storey)
    if found is None:
        return None
    form, key = found
    systems = [e for e in elements if e["kind"] == "curtain_system" and e["host"] == form["id"]
               and key in e["faces"]]  # fmt: skip
    if not systems:
        return None
    system = systems[0]
    x, y = point[:2]
    if key == "top":
        cell = cell_at(system, form, key, x, y)
    else:
        from tetragon.curtain_system import face

        f = face(form, key, 0.0)
        cell = cell_at(system, form, key, x * f["u"][0] + y * f["u"][1])
    return (system, form, key, *cell) if cell else None


def system_door_set(system, form, face, bay, leaves=1):
    """A curtain system's bay on an upright side face made a door panel of one or two
    `leaves` (tetragon.curtain_system; models.SystemDoor), or glass again with `leaves` None.
    Its panel types in the bay go; refused, with the reason, where the face isn't the system's
    or leans, the bay isn't there or its cells below the door head are trimmed."""
    from pydantic import ValidationError

    from tetragon.curtain_system import panel_cells
    from tetragon.models import CurtainSystem

    if system.get("kind") != "curtain_system":
        raise ValueError(f"{system['id']} is no curtain system")
    if face not in system["faces"]:
        raise ValueError(f"{system['id']} lies on {', '.join(system['faces'])}, not {face}")
    if not face.startswith(("side:", "round:")):
        raise ValueError("A door panel stands in a side face, not the top")
    doors = [d for d in system.get("doors", []) if (d["face"], d["bay"]) != (face, bay)]
    panels = system.get("panels", [])
    if leaves is not None:
        doors.append({"face": face, "bay": bay, "leaves": int(leaves), "hinge": "left",
                      "swing": "out"})  # fmt: skip
        panels = [p for p in panels if (p["face"], p["bay"]) != (face, bay)]
    order = {key: i for i, key in enumerate(system["faces"])}
    doors.sort(key=lambda d: (order[d["face"]], d["bay"]))
    record = {**system, "doors": doors, "panels": panels}
    for key in ("doors", "panels"):
        if not record[key]:
            record.pop(key)
    try:
        CurtainSystem.model_validate(record)
        panel_cells(record, form)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def system_panel_set(system, form, face, bay, panel, row=None):
    """A curtain system's panel type changed (tetragon.curtain_system): the whole cell (face,
    bay, row; every row of the bay when row is None) made "solid", "empty" or "glass" again.
    Refused, with the reason, where the face isn't the system's, the face has no such bay or
    row, or a cell is trimmed by the face's edge."""
    from pydantic import ValidationError

    from tetragon.curtain_system import panel_cells
    from tetragon.models import CurtainSystem

    if system.get("kind") != "curtain_system":
        raise ValueError(f"{system['id']} is no curtain system")
    if panel not in ("solid", "empty", "glass"):
        raise ValueError("A curtain panel is solid, empty or glass")
    if face not in system["faces"]:
        raise ValueError(f"{system['id']} lies on {', '.join(system['faces'])}, not {face}")
    kept = [p for p in system.get("panels", [])
            if p["face"] != face or p["bay"] != bay
            or (row is not None and p.get("row") != row)]  # fmt: skip
    if panel != "glass":
        place = {"face": face, "bay": bay, "panel": panel}
        if row is not None:
            place["row"] = row
        kept.append(place)
    order = {key: i for i, key in enumerate(system["faces"])}
    kept.sort(key=lambda p: (order[p["face"]], p["bay"], p.get("row") is not None,
                             p.get("row") or 0))  # fmt: skip
    record = {**system, "panels": kept}
    if not kept:
        record.pop("panels")
    try:
        CurtainSystem.model_validate(record)
        panel_cells(record, form)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def curtain_panel_set(wall, bay, panel, row=None):
    """Revit's curtain panel type changed (tetragon.curtain): the cell (bay, row; every row of
    the bay when row is None) made "solid", "empty" or "glass" again. Refused, with the
    reason, where the bay is a door's or the wall has no such bay."""
    from pydantic import ValidationError

    from tetragon.curtain import bays
    from tetragon.models import Wall

    if not wall.get("curtain"):
        raise ValueError(f"{wall['id']} is no curtain wall")
    if panel not in ("solid", "empty", "glass"):
        raise ValueError("A curtain panel is solid, empty or glass")
    if not 0 <= bay < bays(wall):
        raise ValueError(f"{wall['id']} has bays 0 to {bays(wall) - 1}")
    grid = dict(wall["curtain"])
    # The bay's own types go when the whole bay is set; a cell's when that cell is.
    kept = [p for p in grid.get("panels", [])
            if p["bay"] != bay or (row is not None and p.get("row") != row)]  # fmt: skip
    if panel != "glass":
        place = {"bay": bay, "panel": panel}
        if row is not None:
            place["row"] = row
        kept.append(place)
    grid["panels"] = sorted(kept, key=lambda p: (p["bay"], p.get("row") is not None,
                                                 p.get("row") or 0))  # fmt: skip
    if not grid["panels"]:
        grid.pop("panels")
    record = {**wall, "curtain": grid}
    try:
        Wall.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def door_panel_toggled(wall, bay, leaves=1):
    """Revit's curtain panel changed to a door panel (tetragon.curtain), or back to glass
    where it is a door already. Refused, with the reason, where the bay can't take it."""
    from pydantic import ValidationError

    from tetragon.models import Wall

    grid = dict(wall["curtain"])
    doors = [d for d in grid.get("doors", []) if d["bay"] != bay]
    if len(doors) == len(grid.get("doors", [])):
        doors.append({"bay": bay, "leaves": leaves, "hinge": "left", "swing": "out"})
    grid["doors"] = sorted(doors, key=lambda d: d["bay"])
    if not grid["doors"]:
        grid.pop("doors")
    record = {**wall, "curtain": grid}
    try:
        Wall.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def footprint_edge(elements, point, tolerance):
    """The edge of a roof by footprint (an outline roof) nearest a plan point and within
    `tolerance` of it: (roof, edge index; edge i runs from point i to i + 1) or None."""
    best = None
    for roof in elements:
        if roof["kind"] != "roof" or roof.get("roof_type") != "outline":
            continue
        ring = footprint(roof)
        for i, a in enumerate(ring):
            b = ring[(i + 1) % len(ring)]
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = dx * dx + dy * dy
            t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length))
            d = math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, roof, i)
    return None if best is None else best[1:]


def slope_toggled(roof, index):
    """The roof by footprint with one edge toggled, as Revit's Defines Slope does: an edge
    that sloped up from its eave stands as a gable, a gable slopes. Raises ValueError where the
    roof can't take it: a flat roof, no edge left sloping, or slopes that would not meet."""
    from tetragon.roof_skeleton import skeleton

    if roof.get("pitch_deg", 0) == 0 and not roof.get("profile"):
        raise ValueError("A flat roof has no slopes: give it a slope first")
    count = len(roof["outline"])
    gables = set(roof.get("gable_edges", [])) ^ {index}
    if len(gables) == count:
        raise ValueError("At least one edge must define the roof's slope")
    points = [(float(x), float(y)) for x, y in roof["outline"]]
    if skeleton(points, [0.0 if i in gables else 1.0 for i in range(count)]) is None:
        raise ValueError(
            f"The roof's slopes would not meet with edge {index + 1} "
            + ("as a gable" if index in gables else "sloping")
        )
    return {**roof, "gable_edges": sorted(gables)}


def roof_eaves(roof, exact=False):
    """A roof's eave edges, which Revit's Roof: Gutter picks: where its slopes end low. A
    gable has two (its long sides), a mono-pitch roof one, a hip or flat roof four, an outline
    roof one per edge that is not a gable. Each is
    {"edge", "line": its plan ends, run with the roof on the left, "z": the roof's top there and
    "bottom": the foot of its plumb cut, above its level, "inward": the plan direction into the
    roof, "fascia": whether the plumb cut is a fascia (Revit's Two Cut - Plumb) rather than the
    slab's whole depth}. The geometry is tetragon.freecad_native.roof_shape's: slopes run out
    over the overhang and end in a plumb cut. Heights are to 0.1 mm, as gutters hang; `exact`
    keeps them unrounded, for a cornice the roof's seat must lie on without a gap."""
    o = roof.get("overhang_mm", 400)
    length, width = roof["length_mm"], roof["width_mm"]
    kind = roof.get("roof_type", "gable")
    pitch = math.radians(roof.get("pitch_deg", 35) if kind != "flat" else 0)
    knees = roof.get("profile") or []
    if knees:
        # A profile roof meets its eaves at the slope up to its first knee.
        pitch = math.atan2(knees[0][1], knees[0][0])
    top = roof["eaves_mm"] - o * math.tan(pitch)
    bottom = top - roof.get("thickness_mm", 200) / math.cos(pitch)
    fascia = roof.get("rafter_cut", "plumb") == "two_cut_plumb"
    if fascia:  # freecad_native.rafter_cut: the plumb cut is the fascia's depth at most
        bottom = max(bottom, top - roof.get("fascia_depth_mm", 20))
    a = math.radians(roof.get("rotation_deg", 0))
    c, s = math.cos(a), math.sin(a)
    ox, oy = roof["origin"]

    def world(x, y):
        return (round(ox + c * x - s * y, 3) + 0.0, round(oy + s * x + c * y, 3) + 0.0)

    if kind == "outline":
        # Each sloped edge of the outline is an eave (a flat outline roof: every edge); its
        # line runs out over the overhang, the roof on its left (the outline is anticlockwise),
        # between the overhang's mitred corners.
        from tetragon.geometry2d import offset_ring

        points = roof["outline"]
        drip = offset_ring(points, o)
        gables = set(roof.get("gable_edges", [])) if pitch > 0 or knees else set()
        out = []
        for i, (x1, y1) in enumerate(points):
            if i in gables:
                continue
            x2, y2 = points[(i + 1) % len(points)]
            size = math.hypot(x2 - x1, y2 - y1)
            ix, iy = -(y2 - y1) / size, (x2 - x1) / size
            out.append(
                {
                    "edge": f"edge{i}",
                    "line": (world(*drip[i]), world(*drip[(i + 1) % len(points)])),
                    "z": top if exact else round(top, 1),
                    "bottom": bottom if exact else round(bottom, 1),
                    "inward": (round(c * ix - s * iy, 9) + 0.0, round(s * ix + c * iy, 9) + 0.0),
                    "fascia": fascia,
                    "overhang": o,
                }
            )
        return out
    edges = {
        "low": ((-o, -o), (length + o, -o), (0, 1)),
        "high": ((length + o, width + o), (-o, width + o), (0, -1)),
        "start": ((-o, width + o), (-o, -o), (1, 0)),
        "end": ((length + o, -o), (length + o, width + o), (-1, 0)),
    }
    names = {"gable": ("low", "high"), "mono": ("low",)}.get(kind, tuple(edges))
    out = []
    for name in names:
        first, last, (ix, iy) = edges[name]
        out.append(
            {
                "edge": name,
                "line": (world(*first), world(*last)),
                "z": top if exact else round(top, 1),
                "bottom": bottom if exact else round(bottom, 1),
                "inward": (round(c * ix - s * iy, 9) + 0.0, round(s * ix + c * iy, 9) + 0.0),
                "fascia": fascia,
                "overhang": o,
            }
        )
    return out


def eave_gutter(eave, profile):
    """A gutter's path along an eave: its rim at the foot of the roof's plumb cut. On a fascia
    (Revit's Two Cut - Plumb) its back is against the fascia, as Revit hangs a gutter on a
    fascia; under a plumb cut through the slab its inner edge is a quarter of its width in
    under the roof's edge, so the roof drips into it, but no further in than the roof overhangs
    the walls: a roof without an overhang (one over an address's outline) hangs it outside its
    edge, clear of the facade. The profile's +x is toward the roof: left of the path, as
    Tetragon's sweeps take a profile."""
    xs, ys = [p[0] for p in profile], [p[1] for p in profile]
    # The path's distance outside the edge.
    tuck = min((max(xs) - min(xs)) / 4, max(0.0, eave.get("overhang", math.inf)))
    outside = max(xs) if eave.get("fascia") else max(xs) - tuck
    ix, iy = eave["inward"]
    z = round(eave["bottom"] - max(ys), 1)
    return [
        [round(x - ix * outside, 1) + 0.0, round(y - iy * outside, 1) + 0.0, z]
        for x, y in eave["line"]
    ]


def eave_runs(roof, names=None):
    """A roof's eaves in runs, as Revit's Roof: Gutter runs one gutter along edges that meet:
    round a hip or flat roof, along each of a gable's two eaves, and along the eave edges of an
    outline roof between its gables. Gables and verges break a run. With `names`, only those
    eaves (the others break runs too).

    Returns [(eaves, closed), ...]: each run's roof_eaves entries in order along it, the roof
    on its left, and whether it comes back to its first (then it starts at the first eave in
    roof_eaves' order); runs in the order of their first eave."""
    eaves = roof_eaves(roof)
    if names is not None:
        missing = [n for n in names if n not in {e["edge"] for e in eaves}]
        if missing:
            raise ValueError(f"Roof {roof['id']} has no eave {missing[0]}")
        eaves = [e for e in eaves if e["edge"] in set(names)]
    following, leading = {}, {}
    for a in eaves:
        for b in eaves:
            if a is not b and math.dist(a["line"][1], b["line"][0]) <= 1:
                following[a["edge"]], leading[b["edge"]] = b, a
    runs, seen = [], set()
    for eave in eaves:
        if eave["edge"] in seen:
            continue
        first, is_closed = eave, False
        while first["edge"] in leading:
            first = leading[first["edge"]]
            if first is eave:  # round the roof: start at the first in roof_eaves' order
                is_closed = True
                break
        run = [first]
        while run[-1]["edge"] in following and following[run[-1]["edge"]] is not first:
            run.append(following[run[-1]["edge"]])
        seen |= {e["edge"] for e in run}
        runs.append((run, is_closed))
    return runs


def run_gutter(eaves, is_closed, profile):
    """A gutter run's path along connected eaves (one of eave_runs): each eave's gutter where
    eave_gutter hangs it (on a fascia or tucked under the roof's edge), meeting the next where
    their lines cross, so the run is mitred at every corner, outer and inner, with no gap or
    overlap. A closed run starts and ends at the corner before its first eave. One path
    segment per eave, in order."""
    lines = [eave_gutter(e, profile) for e in eaves]

    def meet(p, q):
        (ax, ay, z), (bx, by, _) = p
        (cx, cy, _), (dx, dy, _) = q
        rx, ry, sx, sy = bx - ax, by - ay, dx - cx, dy - cy
        denominator = rx * sy - ry * sx
        if abs(denominator) < 1e-9 * math.hypot(rx, ry) * math.hypot(sx, sy):
            return [bx, by, z]  # straight on
        t = ((cx - ax) * sy - (cy - ay) * sx) / denominator
        return [round(ax + t * rx, 1) + 0.0, round(ay + t * ry, 1) + 0.0, z]

    corners = [meet(a, b) for a, b in zip(lines, lines[1:], strict=False)]
    if is_closed:
        first = meet(lines[-1], lines[0])
        return [first, *corners, list(first)]
    return [lines[0][0], *corners, lines[-1][1]]


def eave_run_gutters(roof, profile, names=None):
    """The gutter runs Revit's Roof: Gutter would hang along a roof's eaves (eave_runs, with
    `names` only those eaves): [{"path", "gutter_eaves"}, ...], the fields of a run's record."""
    return [
        {"path": run_gutter(run, is_closed, profile), "gutter_eaves": [e["edge"] for e in run]}
        for run, is_closed in eave_runs(roof, names)
    ]


def _eave_chain(roof, names, is_closed):
    """The roof's eaves by these names, if they run on one from the next (and the last back to
    the first, closed); else None."""
    eaves = {e["edge"]: e for e in roof_eaves(roof)}
    if not names or any(n not in eaves for n in names):
        return None
    chain = [eaves[n] for n in names]
    pairs = list(zip(chain, chain[1:], strict=False)) + (
        [(chain[-1], chain[0])] if is_closed else []
    )
    if any(math.dist(a["line"][1], b["line"][0]) > 1 for a, b in pairs):
        return None
    return chain


def gutter_eave(roof, gutter):
    """The eave of a roof a gutter hangs on, as the Gutter tool hangs one (eave_gutter), or
    None. Tetragon records no host for a sweep: a gutter is the roof's while it lies where
    that roof's eave puts it. A gutter run's eaves: gutter_run_eaves."""
    if gutter.get("kind") != "gutter" or len(gutter.get("path") or ()) != 2:
        return None
    if gutter.get("gutter_eaves") or gutter.get("storey") != roof["storey"]:
        return None
    for eave in roof_eaves(roof):
        expected = eave_gutter(eave, gutter["profile"])
        if all(math.dist(p, q) <= 1 for p, q in zip(gutter["path"], expected, strict=True)):
            return eave["edge"]
    return None


def gutter_run_eaves(roof, gutter):
    """The eaves of a roof a gutter run hangs along (its gutter_eaves), while it lies where
    run_gutter puts a run along them: the whole run round a roof, or part of one. Else None."""
    names = gutter.get("gutter_eaves")
    if gutter.get("kind") != "gutter" or not names or gutter.get("storey") != roof["storey"]:
        return None
    from tetragon.gutter_runs import closed

    is_closed = closed(gutter["path"])
    chain = _eave_chain(roof, names, is_closed)
    if chain is None:
        return None
    expected = run_gutter(chain, is_closed, gutter["profile"])
    if len(expected) != len(gutter["path"]) or any(
        math.dist(p, q) > 1 for p, q in zip(gutter["path"], expected, strict=True)
    ):
        return None
    return tuple(names)


def hosted_gutters(elements, roof):
    """The gutters hung on a roof's eaves, as (gutter, its eaves' names): one for a gutter on an
    eave, a run's in order along it."""
    out = []
    for element in elements:
        if element.get("gutter_eaves"):
            names = gutter_run_eaves(roof, element)
        else:
            edge = gutter_eave(roof, element)
            names = None if edge is None else (edge,)
        if names is not None:
            out.append((element, names))
    return out


def _outlets_following(outlets, before, after, profile):
    """A run's outlets on its new path: each the same distance from the nearer end of its
    segment, kept clear of the corners and stop-ends (gutter_runs.outlet_places); one that no
    longer fits its segment is dropped."""
    from tetragon import gutter_runs

    out = []
    for outlet in outlets:
        i, d, _ = gutter_runs.along(before, outlet["offset_mm"])
        was = math.dist(before[i][:2], before[i + 1][:2])
        size = math.dist(after[i][:2], after[i + 1][:2])
        d = d if d <= was - d else size - (was - d)
        start = gutter_runs.length(after[: i + 1])
        low, high = gutter_runs.outlet_places(after, profile, outlet["diameter_mm"] / 2)[i]
        if low <= high:
            offset = min(max(start + d, low), high)
            out.append({**outlet, "offset_mm": round(offset, 1) + 0.0})
    return out


def gutters_following(elements, roofs):
    """Gutters hung on these roofs' eaves, moved to the same eaves of their new records, as
    Revit's gutters follow their roof. A gutter run follows while its eaves still run on one
    from the next (and round, if it went round), its outlets keeping their distance from the
    nearer corner or end. A gutter whose eaves the roof no longer has (a gable made
    mono-pitch, an edge made a gable) stays where it was."""
    by_id = {e["id"]: e for e in elements}
    out = []
    for after in roofs:
        before = by_id.get(after["id"])
        if before is None or before["kind"] != "roof" or after.get("kind") != "roof":
            continue
        eaves = {eave["edge"]: eave for eave in roof_eaves(after)}
        for gutter, names in hosted_gutters(elements, before):
            record = None
            if gutter.get("gutter_eaves"):
                from tetragon.gutter_runs import closed

                is_closed = closed(gutter["path"])
                chain = _eave_chain(after, list(names), is_closed)
                if chain is None:
                    continue
                path = run_gutter(chain, is_closed, gutter["profile"])
                record = {**gutter, "path": path}
                if gutter.get("gutter_outlets"):
                    record["gutter_outlets"] = _outlets_following(
                        gutter["gutter_outlets"], gutter["path"], path, gutter["profile"]
                    )
            elif names[0] in eaves:
                record = {**gutter, "path": eave_gutter(eaves[names[0]], gutter["profile"])}
            if record is None:
                continue
            record["storey"] = after["storey"]
            if record != gutter:
                out.append(record)
    return out


# ---------------------------------------------------------------- stairs


MAX_RISER_MM = 180.0  # Revit's default Maximum Riser Height (7")
GOING_MM = 280.0  # Revit's default Minimum Tread Depth (11")
STAIR_WIDTH_MM = 980.0


def stair_rise(project, storey_id):
    """How far a stair from a level climbs: to the level above, or the level's own height."""
    storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    index = next(i for i, s in enumerate(storeys) if s["id"] == storey_id)
    if index + 1 < len(storeys):
        return storeys[index + 1]["elevation_mm"] - storeys[index]["elevation_mm"]
    return storeys[index]["height_mm"]


LANDING_MM = 150.0  # a landing's thickness under its top
STAIR = re.compile(r"^(stair_\d+)_")


def stair_of(element_id):
    """The stair an element is part of (stair_<n>_…, as the Stair tool names its parts)."""
    found = STAIR.match(element_id)
    return found.group(1) if found else None


def stairs(elements):
    """Each stair's parts: {stair id: [element ids]}, in the elements' order."""
    out = {}
    for element in elements:
        stair = stair_of(element["id"])
        if stair is not None:
            out.setdefault(stair, []).append(element["id"])
    return out


def _turned(d, degrees):
    a = math.radians(degrees)
    return (d[0] * math.cos(a) - d[1] * math.sin(a), d[0] * math.sin(a) + d[1] * math.cos(a))


def stair_layout(
    project,
    storey_id,
    start,
    picks,
    width_mm=STAIR_WIDTH_MM,
    complete=True,
    going_mm=GOING_MM,
    risers=None,
    counts=None,
    prefix=None,
):
    """A stair laid out as Revit's Stair sketches it, run by run. The first run climbs from
    the middle of its first riser at `start` toward picks[0], with as many whole risers as
    reach the pick (at least two); a landing as deep as the stair is wide follows, and the
    next run leaves it straight on, to the left or to the right, whichever side of the
    landing the next pick lies, again as far as the pick. The last pick's run takes what
    risers remain, so the stair always reaches the level above; unless `complete` is False
    (a preview, or a run clicked on the way): then it too stops at its pick. Risers are no
    taller than 180, goings 280 (Revit's defaults).

    A stair drawn again (stair_definition) gives its own `going_mm`, number of `risers`, each
    run's riser `counts` (the last run still takes what remains) and its `prefix`.

    Returns {"prefix", "storey", "risers", "placed", "riser_mm", "going_mm", "width_mm",
    "runs": [one
    `tetragon stair` flight each: prefix, origin_mm, risers, rise_mm, rotation_deg, …],
    "landings": [slab records]}."""
    if not picks:
        raise ValueError("A stair needs a run: click a point along it")
    rise = stair_rise(project, storey_id)
    total = int(risers) if risers else max(2, math.ceil(rise / MAX_RISER_MM - 1e-9))
    riser = rise / total
    if not 100 <= riser <= 220:
        raise ValueError(f"{total} risers make each {riser:.0f} high: keep them 100 to 220")
    if prefix is None:
        ids = {e["id"] for e in project["elements"]}
        n = 1
        while any(i == f"stair_{n}" or i.startswith(f"stair_{n}_") for i in ids):
            n += 1
        prefix = f"stair_{n}"
    w, g = float(width_mm), float(going_mm)
    first = (picks[0][0] - start[0], picks[0][1] - start[1])
    length = math.hypot(*first)
    if length < 1:
        raise ValueError("A stair needs a direction: click a point along its run")
    d = (first[0] / length, first[1] / length)
    right = (d[1], -d[0])
    origin = (start[0] - right[0] * w / 2, start[1] - right[1] * w / 2)
    runs, landings, done = [], [], 0
    for index, pick in enumerate(picks):
        right = (d[1], -d[0])
        middle = (origin[0] + right[0] * w / 2, origin[1] + right[1] * w / 2)
        along = (pick[0] - middle[0]) * d[0] + (pick[1] - middle[1]) * d[1]
        remaining = total - done
        last = complete and index == len(picks) - 1
        if counts is not None and index < len(counts) and not last:
            count = max(2, min(remaining, int(counts[index])))
        else:
            count = remaining if last else max(2, min(remaining, round(along / g)))
        if remaining - count < 2:
            count = remaining  # a run needs two risers: the last one takes them
        runs.append(
            {
                "prefix": f"{prefix}_run_{len(runs) + 1}",
                "storey": storey_id,
                "origin_mm": [round(origin[0], 1) + 0.0, round(origin[1], 1) + 0.0,
                              round(done * riser, 1)],
                "width_mm": w,
                "rise_mm": round(count * riser, 3),
                "risers": count,
                "going_mm": g,
                "rotation_deg": round(math.degrees(math.atan2(-d[0], d[1])) % 360, 6),
            }
        )  # fmt: skip
        done += count
        if done >= total:
            break

        def local(x, y, o=origin, r=right, d=d):
            return (o[0] + r[0] * x + d[0] * y, o[1] + r[1] * x + d[1] * y)

        end = count * g
        top = round(done * riser, 1)
        landings.append(
            {
                "kind": "slab",
                "id": f"{prefix}_landing_{len(landings) + 1}",
                "storey": storey_id,
                "outline": [
                    [round(c, 1) + 0.0 for c in local(x, y)]
                    for x, y in ((0, end), (w, end), (w, end + w), (0, end + w))
                ],
                "base_mm": round(top - LANDING_MM, 1),
                "thickness_mm": LANDING_MM,
                "material": "Stair landing - design",
            }
        )
        if index + 1 == len(picks):
            break  # a run clicked on the way: the next one isn't drawn yet
        # The next run leaves the landing on the side of the next pick.
        following = picks[index + 1]
        centre = local(w / 2, end + w / 2)
        vx = (following[0] - centre[0]) * right[0] + (following[1] - centre[1]) * right[1]
        vy = (following[0] - centre[0]) * d[0] + (following[1] - centre[1]) * d[1]
        if vy > 0 and vy >= abs(vx):
            origin = local(0, end + w)
        elif vx < 0:
            origin, d = local(0, end), _turned(d, 90)
        else:
            origin, d = local(w, end + w), _turned(d, -90)
    return {
        "prefix": prefix,
        "storey": storey_id,
        "risers": total,
        "placed": done,
        "riser_mm": round(riser, 3),
        "going_mm": g,
        "width_mm": w,
        "runs": runs,
        "landings": landings,
    }


def stair_definition(parts):
    """How a stair was drawn, read back from its parts (as `tetragon stair` made them): the
    middle of its first riser, a pick along each run, each run's risers, its width, going and
    name, for stair_layout to draw it again with other values."""
    runs = {}
    for part in parts:
        found = re.match(r"^(stair_\d+)_run_(\d+)_riser_(\d+)$", part["id"])
        if found and part["kind"] == "slab":
            runs.setdefault(int(found.group(2)), {})[int(found.group(3))] = part
    if not runs:
        raise ValueError("Not a stair the Stair tool drew")
    prefix = re.match(r"^(stair_\d+)_", parts[0]["id"]).group(1)
    starts, picks, counts, width, going = None, [], [], None, None
    for number in sorted(runs):
        risers = runs[number]
        first = risers[0]["outline"]
        (x0, y0), (x1, y1) = first[0], first[1]
        width = math.dist((x0, y0), (x1, y1))
        ux, uy = (x1 - x0) / width, (y1 - y0) / width
        d = (-uy, ux)  # its climb: its local +y
        if 1 in risers and going is None:
            nx, ny = risers[1]["outline"][0]
            going = (nx - x0) * d[0] + (ny - y0) * d[1]
        middle = (x0 + ux * width / 2, y0 + uy * width / 2)
        starts = starts or middle
        count = len(risers)
        length = count * (going or GOING_MM)
        picks.append((middle[0] + d[0] * length, middle[1] + d[1] * length))
        counts.append(count)
    return {
        "prefix": prefix,
        "storey": parts[0]["storey"],
        "start": (round(starts[0], 3), round(starts[1], 3)),
        "picks": [(round(x, 3), round(y, 3)) for x, y in picks],
        "counts": counts,
        "risers": sum(counts),
        "width_mm": round(width, 1),
        "going_mm": round(going or GOING_MM, 1),
    }


SPIRAL_GOING_MM = 230.0  # a spiral's going on its walk line


def landing_between(last, first):
    """A sketched stair's landing between a run's last riser line and the next run's first
    (each [left, right], plan mm): the rectangle, square to the last line, from it to as far
    as the first reaches and as wide as both span. Straight on, it is the space between them;
    turned a quarter or a half (an L or a U), it is the turn's square or half landing."""
    (ax, ay), (bx, by) = last
    length = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / length, (by - ay) / length
    nx, ny = -uy, ux  # climbing: to the left of the line as it runs left to right
    frame = [((x - ax) * ux + (y - ay) * uy, (x - ax) * nx + (y - ay) * ny)
             for x, y in (*last, *first)]  # fmt: skip
    u0, u1 = min(u for u, _ in frame), max(u for u, _ in frame)
    depth = max(n for _, n in frame)
    if depth < 1:
        raise ValueError("A sketched stair's next run starts behind its last riser line")
    return [[round(ax + ux * u + nx * n, 1) + 0.0, round(ay + uy * u + ny * n, 1) + 0.0]
            for u, n in ((u0, 0), (u1, 0), (u1, depth), (u0, depth))]  # fmt: skip


def riser_runs(lines, factor=1.75, turn_deg=30):
    """Riser lines sketched in climbing order split into runs, as Revit reads a sketch's
    landings: a line further from the last than `factor` times the run's going so far, or
    turned more than `turn_deg` from it, starts the next run."""
    runs = [[lines[0]]] if lines else []
    for line in lines[1:]:
        run = runs[-1]
        (a0, b0), (a1, b1) = run[-1], line
        m0 = ((a0[0] + b0[0]) / 2, (a0[1] + b0[1]) / 2)
        m1 = ((a1[0] + b1[0]) / 2, (a1[1] + b1[1]) / 2)
        step = math.dist(m0, m1)
        goings = [math.dist(((p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2),
                            ((q[0][0] + q[1][0]) / 2, (q[0][1] + q[1][1]) / 2))
                  for p, q in zip(run, run[1:], strict=False)]  # fmt: skip
        going = sum(goings) / len(goings) if goings else None
        turn = abs(math.degrees(math.atan2(b1[1] - a1[1], b1[0] - a1[0])
                                - math.atan2(b0[1] - a0[1], b0[0] - a0[0])))  # fmt: skip
        turn = min(turn % 360, 360 - turn % 360)
        if len(run) >= 2 and ((going and step > factor * going) or turn > turn_deg):
            runs.append([line])
        else:
            run.append(line)
    return runs


def sketched_stair(project, storey_id, lines, stair_id=None, runs=None, landings=None):
    """Revit's stair by sketch (Stair › Create Sketch): a stair of one run whose riser lines
    are `lines` ([[left end, right end], ...] in climbing order, plan mm), or of `runs` (each
    its own riser lines; `lines` then left empty) with a landing between each two, rising from
    `storey_id` to the level above in as many equal risers as it has lines. A landing's
    outline is `landings[k]` or, left out, the quadrilateral between run k's last riser line
    and run k + 1's first (a straight landing; a turn's is given). Its width and going are
    its lines' mean length and spacing (for schedules); refused, with the reason, where its
    risers come out of range, its lines cross or a landing has no outline."""
    from pydantic import ValidationError

    from tetragon.models import Stair

    levels = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    index = next((i for i, s in enumerate(levels) if s["id"] == storey_id), None)
    if index is None:
        raise ValueError(f"There is no level {storey_id}")
    height = (levels[index + 1]["elevation_mm"] - levels[index]["elevation_mm"]
              if index + 1 < len(levels) else levels[index]["height_mm"])  # fmt: skip
    from tetragon.geometry2d import validate_polygon

    groups = [[[[float(a[0]), float(a[1])], [float(b[0]), float(b[1])]] for a, b in run]
              for run in (runs if runs else [lines])]  # fmt: skip
    if any(len(run) < 2 for run in groups):
        raise ValueError("A sketched stair's runs have two riser lines or more each")
    n = sum(len(run) for run in groups)
    riser = round(height / n, 3)
    every = [line for run in groups for line in run]
    width = sum(math.dist(a, b) for a, b in every) / n
    goings = [math.dist(((a0[0] + b0[0]) / 2, (a0[1] + b0[1]) / 2),
                        ((a1[0] + b1[0]) / 2, (a1[1] + b1[1]) / 2))
              for run in groups for (a0, b0), (a1, b1) in zip(run, run[1:], strict=False)]  # fmt: skip
    going = sum(goings) / len(goings)
    stair_runs, stair_landings, base = [], [], 0.0
    for k, run in enumerate(groups):
        stair_runs.append({"origin": run[0][0], "risers": len(run), "base_mm": round(base, 3),
                           "sketch": {"risers": run}})  # fmt: skip
        base += len(run) * riser
        if k + 1 < len(groups):
            given = landings[k] if landings and k < len(landings) else None
            if given:
                outline = [[float(x), float(y)] for x, y in given]
            else:
                outline = landing_between(run[-1], groups[k + 1][0])
            try:
                validate_polygon([tuple(q) for q in outline])
            except ValueError:
                raise ValueError(f"Landing {k + 1} between runs {k + 1} and {k + 2} has no "
                                 "outline from their riser lines: give its outline") from None  # fmt: skip
            stair_landings.append({"outline": outline, "top_mm": round(base, 3)})
    record = {"id": stair_id or new_id(project["elements"], "stair"), "kind": "stair",
              "storey": storey_id, "riser_mm": riser,
              "width_mm": round(min(max(width, 600), 1800), 1),
              "going_mm": round(min(max(going, 220), 360), 1),
              "runs": stair_runs, "landings": stair_landings}  # fmt: skip
    try:
        Stair.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record


def spiral_stair(project, storey_id, centre, start, width_mm=None, clockwise=False,
                 going_mm=SPIRAL_GOING_MM):  # fmt: skip
    """Revit's spiral stair (Stair › Spiral Full-Step), as one stair element of one spiral
    run: its centre, and its first riser's outer end (the radius and where it starts),
    climbing to the level above in risers no taller than MAX_RISER_MM. Its width is the
    radius less a 100 mm post unless given."""
    radius = math.dist(centre, start)
    if radius < 600:
        raise ValueError("A spiral stair's radius is 600 mm or more")
    rise = stair_rise(project, storey_id)
    risers = max(2, math.ceil(rise / MAX_RISER_MM - 1e-9))
    width = float(width_mm) if width_mm else round(radius - 100.0, 1)
    if width > radius - 60:
        raise ValueError("A spiral stair's treads leave a centre post of 60 mm or more")
    taken = {e["id"] for e in project["elements"]}
    n = 1
    while f"stair_{n}" in taken or any(i.startswith(f"stair_{n}_") for i in taken):
        n += 1
    angle = math.degrees(math.atan2(start[1] - centre[1], start[0] - centre[0]))
    return {
        "kind": "stair",
        "id": f"stair_{n}",
        "storey": storey_id,
        "width_mm": width,
        "going_mm": float(going_mm),
        "riser_mm": round(rise / risers, 3),
        "runs": [{"origin": [float(centre[0]), float(centre[1])], "rotation_deg": round(angle, 3),
                  "risers": risers, "base_mm": 0.0,
                  "spiral": {"radius_mm": round(radius, 1), "clockwise": bool(clockwise)}}],
        "landings": [],
    }  # fmt: skip


def with_winders(stair):
    """The stair with each quarter-turn landing made Revit's winder turn
    (models.StairLanding.winders): as many winders as the walk line round the corner takes
    goings (2 to 4), and each half-turn landing of a U stair twice as many (4 to 6, fanned
    from both runs' inner corners, symmetric), the runs above starting that much higher, the last run that
    many risers shorter so the stair still arrives where it did. Straight-on landings stay."""
    record = {**stair, "runs": [dict(r) for r in stair["runs"]],
              "landings": [dict(landing) for landing in stair["landings"]]}  # fmt: skip
    if any(run.get("spiral") for run in record["runs"]):
        raise ValueError("A spiral stair has no landings to wind")
    if any(run.get("sketch") for run in record["runs"]):
        raise ValueError("A sketched stair winds as it is sketched: draw its winders' riser lines")
    r, w, g = record["riser_mm"], record["width_mm"], record["going_mm"]
    count = max(2, min(4, round(math.pi * w / 4 / g)))  # the walk line round a quarter turn
    climbed = 0
    for number, landing in enumerate(record["landings"]):
        lower, upper = record["runs"][number], record["runs"][number + 1]
        turn = (upper.get("rotation_deg", 0) - lower.get("rotation_deg", 0)) % 360
        landing["top_mm"] = round(landing["top_mm"] + climbed * r, 3)
        upper["base_mm"] = round(upper.get("base_mm", 0) + climbed * r, 3)
        if abs(turn - 90) < 1 or abs(turn - 270) < 1:
            winders = count
        elif abs(turn - 180) < 1:  # a U stair's half landing: two quarter turns' worth, even
            winders = min(6, 2 * count)
        else:
            continue
        landing["winders"] = winders
        climbed += winders
        upper["base_mm"] = round(upper["base_mm"] + winders * r, 3)
    if not climbed:
        raise ValueError("The stair turns no quarter or half at a landing: nothing to wind")
    last = record["runs"][-1]
    if last["risers"] - climbed < 2:
        raise ValueError(f"Its last run is too short for {climbed} winders")
    last["risers"] -= climbed
    return record


def shaft_cut(project, outline, base_storey, top_storey):
    """Revit's Shaft Opening (Architecture › Opening › Shaft), as holes: the floors of the
    levels above `base_storey` up to and including `top_storey` and the ceilings of the levels
    from `base_storey` up to below `top_storey` get the outline as an opening. The base
    level's own floor stays, as a shaft from a floor up leaves the floor it stands on.
    Floors and ceilings it misses are left; one it only partly lies over is refused, naming it.
    Returns the changed records."""
    from tetragon.geometry2d import inside, rings_touch, validate_holes

    ring = [tuple(map(float, p[:2])) for p in outline]
    area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1], strict=True))
    if len(ring) < 3 or abs(area) < 2:
        raise ValueError("A shaft needs a closed outline")
    if area < 0:
        ring.reverse()  # anticlockwise, as an opening's
    levels = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    order = [s["id"] for s in levels]
    if base_storey not in order or top_storey not in order:
        raise ValueError("A shaft runs between two of the project's levels")
    low, high = order.index(base_storey), order.index(top_storey)
    if high <= low:
        raise ValueError("A shaft's top level is above its base level")
    floors = set(order[low + 1 : high + 1])
    ceilings = set(order[low:high])
    out = []
    for element in project["elements"]:
        kind, storey = element["kind"], element.get("storey")
        if not (
            (kind == "slab" and storey in floors) or (kind == "ceiling" and storey in ceilings)
        ):
            continue
        host = [tuple(p[:2]) for p in element["outline"]]
        within = all(inside(p, host) for p in ring) and not rings_touch(host, ring)
        clear = (
            not rings_touch(host, ring)
            and not any(inside(p, host) for p in ring)
            and not any(inside(p, ring) for p in host)
        )
        if clear:
            continue
        if not within:
            raise ValueError(
                f"The shaft lies partly over {element['id']}: draw it inside that "
                f"{'floor' if kind == 'slab' else 'ceiling'} or clear of it"
            )
        holes = [*element.get("openings", []), [list(p) for p in ring]]
        try:
            validate_holes(host, [[tuple(p[:2]) for p in hole] for hole in holes])
        except ValueError as exc:
            raise ValueError(f"{element['id']}: {exc}") from None
        out.append({**element, "openings": holes})
    if not out:
        raise ValueError("The shaft cuts no floor or ceiling between those levels")
    return out


def stair_record(layout):
    """A stair layout as one stair element (tetragon.models.Stair), named as the layout is."""
    return {
        "kind": "stair",
        "id": layout["prefix"],
        "storey": layout["storey"],
        "width_mm": layout["width_mm"],
        "going_mm": layout["going_mm"],
        "riser_mm": layout["riser_mm"],
        "runs": [
            {
                "origin": list(run["origin_mm"][:2]),
                "rotation_deg": run["rotation_deg"],
                "risers": run["risers"],
                "base_mm": run["origin_mm"][2],
            }
            for run in layout["runs"]
        ],
        "landings": [
            {"outline": landing["outline"], "top_mm": round(landing["base_mm"] + LANDING_MM, 1)}
            for landing in layout["landings"]
        ],
    }


def stair_element_definition(stair):
    """How a stair element was drawn (as stair_definition reads an older stair's parts)."""
    if any(run.get("spiral") for run in stair["runs"]):
        raise ValueError("A spiral stair is redrawn with the Stair tool's Spiral, not run by run")
    w, g = stair["width_mm"], stair["going_mm"]
    start, picks, counts = None, [], []
    for run in stair["runs"]:
        r = math.radians(run.get("rotation_deg", 0))
        right, climb = (math.cos(r), math.sin(r)), (-math.sin(r), math.cos(r))
        middle = (run["origin"][0] + right[0] * w / 2, run["origin"][1] + right[1] * w / 2)
        start = start or middle
        length = run["risers"] * g
        picks.append((middle[0] + climb[0] * length, middle[1] + climb[1] * length))
        counts.append(run["risers"])
    return {
        "prefix": stair["id"],
        "storey": stair["storey"],
        "start": (round(start[0], 3), round(start[1], 3)),
        "picks": [(round(x, 3), round(y, 3)) for x, y in picks],
        "counts": counts,
        "risers": sum(counts),
        "width_mm": w,
        "going_mm": g,
    }


def stair_redrawn(project, parts, width_mm=None, going_mm=None, risers=None):
    """A stair's layout with new values (Revit's Actual Run Width, Actual Tread Depth, Desired
    Number of Risers), drawn as it was: its runs keep their risers and turns, the last takes
    what the new count leaves, and it keeps its name. `parts` is a stair element, or an older
    stair's parts."""
    if isinstance(parts, dict):
        definition, ids = stair_element_definition(parts), {parts["id"]}
    else:
        definition, ids = stair_definition(parts), {p["id"] for p in parts}
    others = {**project, "elements": [e for e in project["elements"] if e["id"] not in ids]}
    return stair_layout(
        others,
        definition["storey"],
        definition["start"],
        definition["picks"],
        width_mm if width_mm is not None else definition["width_mm"],
        complete=True,
        going_mm=going_mm if going_mm is not None else definition["going_mm"],
        risers=risers if risers is not None else definition["risers"],
        counts=definition["counts"],
        prefix=definition["prefix"],
    )


def stair_outline(layout):
    """A stair's plan for a preview: each run's outline and risers, each landing's outline."""
    lines = []
    for run in layout["runs"]:
        a = math.radians(run["rotation_deg"])
        c, s = math.cos(a), math.sin(a)
        ox, oy, _ = run["origin_mm"]
        width, going = run["width_mm"], run["going_mm"]
        length = run["risers"] * going

        def point(x, y, ox=ox, oy=oy, c=c, s=s):
            return (ox + c * x - s * y, oy + s * x + c * y)

        lines.append([point(0, 0), point(width, 0), point(width, length), point(0, length),
                      point(0, 0)])  # fmt: skip
        lines += [[point(0, i * going), point(width, i * going)] for i in range(1, run["risers"])]
    for landing in layout["landings"]:
        lines.append([tuple(p) for p in landing["outline"]] + [tuple(landing["outline"][0])])
    return lines


# ---------------------------------------------------------------- rooms


def next_room_name(rooms):
    """Revit numbers rooms as it places them; Tetragon's rooms have a name only, so the next is
    "Room <n>", one past the highest such name."""
    numbers = [int(m.group(1)) for r in rooms if (m := re.fullmatch(r"Room (\d+)", r["name"]))]
    return f"Room {max(numbers, default=0) + 1}"


def next_room_number(rooms):
    """Revit's next room number: one past the last room placed that has a number, keeping its
    prefix and its digits' width ("101" then "102", "1.09" then "1.10", "A1" then "A2"), and
    past any number taken; "1" for the first."""
    numbered = [r["number"] for r in rooms if r.get("number")]
    taken = set(numbered)
    last = numbered[-1] if numbered else "0"
    match = re.fullmatch(r"(.*?)(\d+)", last)
    prefix, digits = (match.group(1), match.group(2)) if match else (f"{last}-", "0")
    n = int(digits) + 1
    while f"{prefix}{n:0{len(digits)}d}" in taken:
        n += 1
    return f"{prefix}{n:0{len(digits)}d}"


def clean_outline(points, step=0.1):
    """A region's outline as a room keeps it: rounded to `step` mm, without repeated points or
    points on a straight run between their neighbours."""
    out = []
    for x, y in points:
        point = [round(x / step) * step + 0.0, round(y / step) * step + 0.0]
        point = [round(v, 3) + 0.0 for v in point]
        if not out or math.dist(out[-1], point) >= 1:
            out.append(point)
    if len(out) > 1 and math.dist(out[0], out[-1]) < 1:
        out.pop()
    changed = True
    while changed and len(out) > 3:
        changed = False
        for i in range(len(out)):
            a, b, c = out[i - 1], out[i], out[(i + 1) % len(out)]
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            if abs(cross) <= 0.5 * max(math.dist(a, b), math.dist(b, c)):  # under 0.5 mm off
                out.pop(i)
                changed = True
                break
    return out


def inside(polygon, point):
    """Whether a plan point lies inside a polygon (ray casting)."""
    x, y = point
    hit = False
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def room_in(rooms, storey, outline):
    """The room of `storey` whose tag stands inside `outline` (its label point, or else its
    outline's middle, as the plans tag it), or None: Revit places one room per region."""
    for room in rooms:
        if room["storey"] != storey:
            continue
        points = room["outline"]
        tag = room.get("label_position") or (
            sum(x for x, _ in points) / len(points),
            sum(y for _, y in points) / len(points),
        )
        if inside(outline, tag):
            return room
    return None
