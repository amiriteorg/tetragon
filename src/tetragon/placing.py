"""Placing new elements as Revit does: walls from picked points, doors and windows on a wall,
with snapping. Standard library only: the FreeCAD workbench imports this module.

Records come out complete enough for `tetragon apply` to validate; a type comes from an element
of the project (the Type Selector's choice), so a new wall or window has that type's values.
"""

from __future__ import annotations

import math
import re

from tetragon.element_fields import IDENTITY, INSTANCE_FIELDS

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
BUILT_INS = {
    "wall": WALL_TYPES, "door": DOOR_TYPES, "column": COLUMN_TYPES, "railing": RAILING_TYPES,
    "ceiling": CEILING_TYPES,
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
    return None if values is None else {"kind": kind, **values}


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
        return dict(DEFAULT_TYPES.get(kind, {}))
    skip = IDENTITY | INSTANCE_FIELDS.get(kind, set()) | {"name"}
    values = {k: v for k, v in template.items() if k not in skip}
    for key in ("family", "family_revision"):
        if template.get(key) is not None:
            values[key] = template[key]
    return values


def snap(point, walls, tolerance_mm, start=None, grids=()):
    """A picked plan point snapped as Revit snaps, the nearest within each step, in order:
    1. a wall's or grid's end, or where two lines cross (walls' centre lines, grid lines);
    2. a wall's midpoint;
    3. onto a wall, then a grid line: where the nearest 15° direction from `start` meets it if
       there is one, else at the increment along it;
    4. along that direction;
    5. else to the increment.
    Returns (point, what it snapped to), coordinates to 0.001 mm."""
    x, y = point
    best = None
    for item in (*walls, *grids):
        for end in (item["start"], item["end"]):
            d = math.dist((x, y), end)
            if d <= tolerance_mm and (best is None or d < best[0]):
                best = (d, (float(end[0]), float(end[1])), "endpoint")
    lines = [(tuple(w["start"]), tuple(w["end"])) for w in walls] + [grid_line(g) for g in grids]
    near = [line for line in lines if segment_distance(line, (x, y)) <= tolerance_mm]
    for i, a in enumerate(near):
        for b in near[i + 1 :]:
            meet = segment_crossing(a, b)
            if meet is None:
                continue
            meet = tidy(meet)
            d = math.dist((x, y), meet)
            # An end where lines meet stays an end (a corner, a T): it is the same point.
            if d <= tolerance_mm and (best is None or d < best[0] - 1e-6):
                best = (d, meet, "intersection")
    if best:
        return best[1], best[2]
    for wall in walls:
        (x0, y0), (x1, y1) = wall["start"], wall["end"]
        middle = tidy(((x0 + x1) / 2, (y0 + y1) / 2))
        d = math.dist((x, y), middle)
        if d <= tolerance_mm and (best is None or d < best[0]):
            best = (d, middle, "midpoint")
    if best:
        return best[1], best[2]
    direction = angle_snap(start, (x, y)) if start is not None else None
    for line, what in [(w, "on wall") for w in walls] + [(g, "on grid") for g in grids]:
        on, t = closest_on_wall(line, (x, y))
        if math.dist((x, y), on) > tolerance_mm or not 0 < t < 1:
            continue
        if direction is not None:
            meet = crossing(start, direction[0], line)
            if meet is not None and math.dist(meet, (x, y)) <= 2 * tolerance_mm:
                return tidy(meet), "intersection"
        return tidy(along_grid(line, t)), what
    if direction is not None:
        (dx, dy), angle = direction
        length = round(math.hypot(x - start[0], y - start[1]) / GRID_MM) * GRID_MM
        return tidy((start[0] + length * dx, start[1] + length * dy)), f"{angle % 360:g}°"
    return (round(x / GRID_MM) * GRID_MM, round(y / GRID_MM) * GRID_MM), "increment"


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
    offset from the wall's start, kept inside the wall."""
    length = math.dist(host["start"], host["end"])
    _, t = closest_on_wall(host, point)
    offset = t * length - width_mm / 2
    return round(max(0.0, min(length - width_mm, offset)), 1)


def opening(elements, kind, host, point, template=None):
    """A new door or window record centred at `point` on its host wall. A door opens to the
    side of the wall `point` is on, as Revit's door faces the side the cursor is on: "in"
    left of the wall's start to end, "out" right of it (its exterior). On the centre line it
    keeps its type's swing."""
    values = type_values(template, kind)
    defaults = DEFAULT_TYPES[kind]
    width = float(values.get("width_mm", defaults["width_mm"]))
    if width > math.dist(host["start"], host["end"]):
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
        (x0, y0), (x1, y1) = host["start"], host["end"]
        side = (x1 - x0) * (point[1] - y0) - (y1 - y0) * (point[0] - x0)
        if abs(side) > math.dist((x0, y0), (x1, y1)):  # more than a millimetre off its line
            record["swing"] = "in" if side > 0 else "out"
    return record


def flipped(elements, ids, which):
    """Revit's Flip Hand and Flip Facing for the selected doors: "hand" swaps the side the
    hinges are on (left, right), "facing" the side the door opens to (in, out). Elements that
    aren't doors are left out. Returns the doors' new records; a ValueError when none is a
    door."""
    if which not in ("hand", "facing"):
        raise ValueError("Flip the hand or the facing")
    chosen = set(ids)
    out = []
    for element in elements:
        if element["id"] not in chosen or element["kind"] != "door":
            continue
        record = dict(element)
        if which == "hand":
            record["hinge"] = "right" if element.get("hinge", "left") == "left" else "left"
        else:
            record["swing"] = "out" if element.get("swing", "in") == "in" else "in"
        out.append(record)
    if not out:
        raise ValueError("Select doors to flip")
    return out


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
            raise ValueError("The walls don't run on from one to the next: pass them in order")
        order.append(following[0])
        seen.add(following[0]["id"])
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
    elif kind in ("slab", "ceiling"):
        record["outline"] = [[x + dx, y + dy] for x, y in record["outline"]]
        record["openings"] = [
            [[x + dx, y + dy] for x, y in hole] for hole in record.get("openings", [])
        ]
    elif kind in ("roof", "balcony"):
        record["origin"] = [record["origin"][0] + dx, record["origin"][1] + dy]
    elif kind == "column":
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
    offset; the others slide along their host."""
    ids = set(ids)
    by_id = {e["id"]: e for e in elements}
    out = []
    for element in elements:
        if element["id"] not in ids:
            continue
        hosted = element["kind"] in ("window", "door", "dormer")
        if hosted and element.get("host") in ids:
            out.append(dict(element))  # its offset is along its host, which moves with it
            continue
        out.append(moved(element, dx, dy, by_id.get(element.get("host"))))
    return out


def copied(elements, ids, dx, dy):
    """Copies of `ids`, moved by (dx, dy), with new ids. Copied openings go into the copy of
    their host if it is copied too; trims and caps between copies follow the copies."""
    ids = [e["id"] for e in elements if e["id"] in set(ids)]
    renamed = fresh_ids(elements, [e for e in elements if e["id"] in set(ids)])
    out = []
    for record in moved_all(elements, ids, dx, dy):
        record["id"] = renamed[record["id"]]
        record.pop("name", None)
        if record.get("host") in renamed:
            record["host"] = renamed[record["host"]]
        for key in ("trim_by", "cap_by"):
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
PLACE_FREE = {"id", "name", "storey", "host", "trim_by", "cap_by"}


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
            if record["kind"] in ("window", "door") and original["host"] not in renamed:
                found = _host_in_place(present, original, by_id[original["host"]], level)
                if found is None:
                    skipped.append((original["id"], level, "no wall in its wall's place"))
                    continue
                record["host"], record["offset_mm"] = found[0]["id"], found[1]
            for key in ("trim_by", "cap_by"):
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
            for key in ("trim_by", "cap_by"):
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
        for key in ("trim_by", "cap_by"):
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
        elif element["kind"] == "column":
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
        if element["id"] not in ids:
            continue
        record = dict(element)
        kind = record["kind"]
        if kind == "wall":
            record["start"], record["end"] = turn(*record["start"]), turn(*record["end"])
        elif kind in ("slab", "ceiling"):
            record["outline"] = [turn(x, y) for x, y in record["outline"]]
            record["openings"] = [[turn(x, y) for x, y in h] for h in record.get("openings", [])]
        elif kind in ("roof", "balcony"):
            record["origin"] = turn(*record["origin"])
            record["rotation_deg"] = round((record.get("rotation_deg", 0) + degrees) % 360, 6)
        elif kind == "column":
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
            if e.get("host") in walls_moved | roofs_moved and e["id"] not in chosen
        ]
    out = []
    for element in targets:
        record = dict(element)
        kind = record["kind"]
        if kind == "wall":
            record["start"], record["end"] = reflect(*record["end"]), reflect(*record["start"])
            start_join, end_join = record.pop("start_join", None), record.pop("end_join", None)
            record.update({"end_join": start_join} if start_join else {})
            record.update({"start_join": end_join} if end_join else {})
        elif kind in ("slab", "ceiling"):
            record["outline"] = [reflect(x, y) for x, y in reversed(record["outline"])]
            record["openings"] = [
                [reflect(x, y) for x, y in reversed(h)] for h in record.get("openings", [])
            ]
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
        if record.get("host") in renamed:
            record["host"] = renamed[record["host"]]
        for key in ("trim_by", "cap_by"):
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


def section(project, start, end, scale=100):
    """A new section drawing from a line drawn in plan, as Revit's Section tool makes one.
    Tetragon's sections are square to the axes: the line's main direction chooses the cut, and
    the view looks to the left of the line as drawn (drawn left to right, it looks north)."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    if math.hypot(dx, dy) < 1:
        raise ValueError("A section needs a line, not a point")
    if abs(dx) >= abs(dy):
        axis, position = "y", (start[1] + end[1]) / 2
        sign = -1 if dx > 0 else 1  # looking +y is direction -1 (tetragon.view_tools.view_spec)
    else:
        axis, position = "x", (start[0] + end[0]) / 2
        sign = 1 if dy > 0 else -1  # drawn up the page, it looks -x
    sections = [d for d in project.get("drawings", []) if d["kind"] == "section"]
    number = len(sections) + 1
    return {
        "id": drawing_id(project, "section"),
        "title": f"Section {number}",
        "kind": "section",
        "axis": axis,
        "position_mm": round(position, 1),
        "direction": sign,
        "scale": scale,
        "detail": "architectural",
    }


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


def openings_kept(elements, before, after):
    """The doors and windows of a wall whose ends moved, re-measured so they stay where they
    were; a ValueError if one no longer fits."""
    shift = _along(before, after["start"])[1]  # how far the start moved along the wall
    length = math.dist(after["start"], after["end"])
    out = []
    for opening in elements:
        if opening.get("host") != before["id"]:
            continue
        offset = round(opening["offset_mm"] - shift, 1)
        if offset < 0 or offset + opening["width_mm"] > length:
            raise ValueError(f"{opening['id']} would no longer fit in {before['id']}")
        if offset != opening["offset_mm"]:
            out.append({**opening, "offset_mm": offset})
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
    host = host or next(e for e in elements if e["id"] == opening["host"])
    ux, uy, _ = _unit(host)
    x0, y0 = host["start"]
    stops = opening_stops(elements, host)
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
    """Revit's temporary dimensions for one selected wall, door or window; none for others."""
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
    host = by_id[element["host"]]
    _, _, length = _unit(host)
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
        for key in ("trim_by", "cap_by"):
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
    """The sketch of a floor's boundary or a roof by footprint's footprint: (plan points,
    edges), edge i running from point i to i + 1 and coming from the element's edge i."""
    if element["kind"] == "slab":
        points = [(float(x), float(y)) for x, y in element["outline"]]
    elif element["kind"] == "roof" and element.get("roof_type") == "outline":
        points = footprint(element)
    else:
        raise ValueError("Edit Boundary edits a floor or a roof by footprint")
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
    """The floor or roof by footprint with its boundary set to the sketch's plan points. A
    roof keeps its origin and rotation, and its gables on the edges they came from; a roof
    whose slopes would no longer meet is refused."""
    if element["kind"] == "slab":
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
