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
}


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
BUILT_IN = "builtin:"


def built_in_types(kind, taken=()):
    """The built-in types of a kind the Type Selector adds to the project's: (name, source,
    0), source "builtin:<name>", leaving out names the project's types already have."""
    if kind != "wall":
        return []
    return [(name, BUILT_IN + name, 0) for name, _ in WALL_TYPES if name not in set(taken)]


def built_in_record(kind, source):
    """A built-in type as a template record (see type_values), or None."""
    if kind != "wall" or not str(source or "").startswith(BUILT_IN):
        return None
    values = dict(WALL_TYPES).get(source[len(BUILT_IN) :])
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
    return record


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
    elif kind == "slab":
        record["outline"] = [[x + dx, y + dy] for x, y in record["outline"]]
        record["openings"] = [
            [[x + dx, y + dy] for x, y in hole] for hole in record.get("openings", [])
        ]
    elif kind in ("roof", "balcony"):
        record["origin"] = [record["origin"][0] + dx, record["origin"][1] + dy]
    elif kind in ("sweep", "cornice", "gutter"):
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


def dimension(drawing, start, end, z=0.0):
    """The drawing with an aligned dimension between two model points; the sheet labels it
    with its length."""
    if math.dist(start, end) < 1:
        raise ValueError("A dimension needs two different points")
    annotation = {
        "id": annotation_id(drawing, "dimension"),
        "kind": "dimension",
        "space": "model",
        "points": [[float(start[0]), float(start[1]), z], [float(end[0]), float(end[1]), z]],
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def note(drawing, point, text, z=0.0):
    """The drawing with a text note at a model point."""
    text = text.strip()
    if not text:
        raise ValueError("A note needs text")
    annotation = {
        "id": annotation_id(drawing, "note"),
        "kind": "note",
        "text": text[:160],
        "space": "model",
        "points": [[float(point[0]), float(point[1]), z]],
    }
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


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
        elif kind == "slab":
            record["outline"] = [turn(x, y) for x, y in record["outline"]]
            record["openings"] = [[turn(x, y) for x, y in h] for h in record.get("openings", [])]
        elif kind in ("roof", "balcony"):
            record["origin"] = turn(*record["origin"])
            record["rotation_deg"] = round((record.get("rotation_deg", 0) + degrees) % 360, 6)
        elif kind in ("sweep", "cornice", "gutter"):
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
        elif kind == "slab":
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
        elif kind in ("sweep", "cornice", "gutter"):
            record["path"] = [[*reflect(x, y), z] for x, y, z in reversed(record["path"])]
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
    records, removed = [first, second], []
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
            if element_id in other.get(key, []):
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
                for i in ([e, second["id"]] if e == element_id else [e])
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


def floor_plan(project, storey_id, scale=100):
    """A new floor plan of a level, as Revit's View › Floor Plan makes one: named after the
    level (a second plan of it gets "(1)"), cut 1200 above it, or halfway up a low level."""
    storey = next(s for s in project["storeys"] if s["id"] == storey_id)
    titles = {d["title"] for d in project.get("drawings", [])}
    title, n = storey["name"], 1
    while title in titles:
        title = f"{storey['name']}({n})"
        n += 1
    cut = min(PLAN_CUT_MM, storey["height_mm"] / 2)
    return {
        "id": drawing_id(project, "plan"),
        "title": title,
        "kind": "plan",
        "axis": "z",
        "position_mm": round(storey["elevation_mm"] + cut, 1),
        "scale": scale,
        "detail": "architectural",
    }


def planned_levels(project):
    """The ids of levels that have a floor plan (a plan cut within them)."""
    storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    out = set()
    for drawing in project.get("drawings", []):
        if drawing["kind"] != "plan":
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


def roof_eaves(roof):
    """A roof's eave edges, which Revit's Roof: Gutter picks: where its slopes end low. A
    gable has two (its long sides), a mono-pitch roof one, a hip or flat roof four, an outline
    roof one per edge that is not a gable. Each is
    {"edge", "line": its plan ends, run with the roof on the left, "z": the roof's top there and
    "bottom": the foot of its plumb cut, above its level, "inward": the plan direction into the
    roof, "fascia": whether the plumb cut is a fascia (Revit's Two Cut - Plumb) rather than the
    slab's whole depth}. The geometry is tetragon.freecad_native.roof_shape's: slopes run out
    over the overhang and end in a plumb cut."""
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
                    "z": round(top, 1),
                    "bottom": round(bottom, 1),
                    "inward": (round(c * ix - s * iy, 9) + 0.0, round(s * ix + c * iy, 9) + 0.0),
                    "fascia": fascia,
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
                "z": round(top, 1),
                "bottom": round(bottom, 1),
                "inward": (round(c * ix - s * iy, 9) + 0.0, round(s * ix + c * iy, 9) + 0.0),
                "fascia": fascia,
            }
        )
    return out


def eave_gutter(eave, profile):
    """A gutter's path along an eave: its rim at the foot of the roof's plumb cut. On a fascia
    (Revit's Two Cut - Plumb) its back is against the fascia, as Revit hangs a gutter on a
    fascia; under a plumb cut through the slab its inner edge is a quarter of its width in
    under the roof's edge, so the roof drips into it. The profile's +x is toward the roof:
    left of the path, as Tetragon's sweeps take a profile."""
    xs, ys = [p[0] for p in profile], [p[1] for p in profile]
    # The path's distance outside the edge.
    outside = max(xs) if eave.get("fascia") else max(xs) - (max(xs) - min(xs)) / 4
    ix, iy = eave["inward"]
    z = round(eave["bottom"] - max(ys), 1)
    return [
        [round(x - ix * outside, 1) + 0.0, round(y - iy * outside, 1) + 0.0, z]
        for x, y in eave["line"]
    ]


def gutter_eave(roof, gutter):
    """The eave of a roof a gutter hangs on, as the Gutter tool hangs one (eave_gutter), or
    None. Tetragon records no host for a sweep: a gutter is the roof's while it lies where
    that roof's eave puts it."""
    if gutter.get("kind") != "gutter" or len(gutter.get("path") or ()) != 2:
        return None
    if gutter.get("storey") != roof["storey"]:
        return None
    for eave in roof_eaves(roof):
        expected = eave_gutter(eave, gutter["profile"])
        if all(math.dist(p, q) <= 1 for p, q in zip(gutter["path"], expected, strict=True)):
            return eave["edge"]
    return None


def hosted_gutters(elements, roof):
    """The gutters hung on a roof's eaves, as (gutter, eave)."""
    return [(e, edge) for e in elements if (edge := gutter_eave(roof, e)) is not None]


def gutters_following(elements, roofs):
    """Gutters hung on these roofs' eaves, moved to the same eaves of their new records, as
    Revit's gutters follow their roof. A gutter whose eave the roof no longer has (a gable
    made mono-pitch) stays where it was."""
    by_id = {e["id"]: e for e in elements}
    out = []
    for after in roofs:
        before = by_id.get(after["id"])
        if before is None or before["kind"] != "roof" or after.get("kind") != "roof":
            continue
        eaves = {eave["edge"]: eave for eave in roof_eaves(after)}
        for gutter, edge in hosted_gutters(elements, before):
            if edge not in eaves:
                continue
            path = eave_gutter(eaves[edge], gutter["profile"])
            if path != gutter["path"] or gutter["storey"] != after["storey"]:
                out.append({**gutter, "path": path, "storey": after["storey"]})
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
