"""Revit's Detail Components and Repeating Details: 2D symbols drawn in a view, in its own frame
as the view is seen (x right, y up; tetragon.detailing.view_frame), alike live and on its sheet.

A detail component is one symbol at a point, turned by its rotation: a timber or steel section, a
brick, a block, a run of batt insulation, a gutter. A repeating detail lays one along a line from
its first point to its second, spaced at its spacing (by default its own length along the line),
sitting on the line's left side, as Revit repeats a brick or a block up a wall in section.

Standard library only. Each symbol is built in its own frame in model mm, about its insertion
point, and returned as `lines` (open polylines), `solids` (polygons filled solid black, as
Revit's steel and cut timber) and `hatches` ((polygon, fill pattern): tetragon.detailing's
patterns). `unit` is the frame's mm per model mm: 1 live, 1/scale on paper.
"""

from __future__ import annotations

import math

# name: (label, default size in model mm (along, across), insertion)
# insertion "centre": the point is the symbol's middle; "base": the middle of its bottom edge,
# so a repeating detail sits on its line.
COMPONENTS = {
    "timber_section": ("Timber section", (45.0, 195.0), "centre"),
    "steel_i_section": ("Steel I-section", (200.0, 190.0), "centre"),
    "steel_angle": ("Steel angle", (100.0, 100.0), "centre"),
    "steel_hollow_section": ("Steel hollow section", (100.0, 100.0), "centre"),
    "brick": ("Brick", (228.0, 54.0), "base"),
    "concrete_block": ("Concrete block", (390.0, 190.0), "base"),
    "batt_insulation": ("Batt insulation", (400.0, 100.0), "base"),
    "gutter_half_round": ("Half-round gutter", (125.0, 62.5), "base"),
}
KINDS = ("detail_component", "repeating_detail")
JOINT_MM = 10.0  # a brick's or block's mortar joint, left between repeats at their own length
MOST_REPEATS = 500  # a repeating detail draws at most this many symbols


def family_map(project):
    """The project's detail families by id (Project.detail_families), for `families`."""
    return {f["id"]: f for f in (project or {}).get("detail_families", [])}


def size_of(annotation, families=None):
    """A component's size (along, across) in model mm: its own, or its type's default (a
    library symbol's, or the project's detail family's from `families`)."""
    size = annotation.get("size_mm")
    if size:
        return tuple(size)
    name = annotation["component"]
    if name in COMPONENTS:
        return COMPONENTS[name][1]
    return tuple(_family(name, families)["size_mm"])


def _family(name, families):
    if not families or name not in families:
        raise ValueError(f"No detail component {name}")
    return families[name]


def label_of(name, families=None):
    """A component's name as the Type Selector shows it."""
    return COMPONENTS[name][0] if name in COMPONENTS else _family(name, families)["name"]


def _rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _closed(polygon):
    return [*polygon, polygon[0]]


def symbol(name, along, across, families=None):
    """A component's drawing in its own frame (x along, y across, model mm), about its
    insertion point: {"lines": [...], "solids": [...], "hatches": [(polygon, pattern)]}. A
    project's detail family (from `families`) is its drawing stretched from its size to
    this one."""
    if name not in COMPONENTS:
        family = _family(name, families)
        sx, sy = along / family["size_mm"][0], across / family["size_mm"][1]

        def fit(points):
            return [(p[0] * sx, p[1] * sy) for p in points]

        return {"lines": [fit(line) for line in family.get("lines", [])],
                "solids": [fit(poly) for poly in family.get("solids", [])],
                "hatches": [(fit(h["points"]), h.get("pattern", "diagonal_crosshatch"))
                            for h in family.get("hatches", [])]}  # fmt: skip
    w, h = along, across
    lines, solids, hatches = [], [], []
    if name == "timber_section":
        # Revit's Nominal Cut Lumber: its outline and a cross corner to corner.
        box = _rect(-w / 2, -h / 2, w / 2, h / 2)
        lines += [_closed(box), [box[0], box[2]], [box[1], box[3]]]
    elif name == "steel_i_section":
        tf, tw = max(h * 0.05, 4.0), max(w * 0.035, 3.0)
        solids += [
            _rect(-w / 2, h / 2 - tf, w / 2, h / 2),
            _rect(-w / 2, -h / 2, w / 2, -h / 2 + tf),
            _rect(-tw / 2, -h / 2 + tf, tw / 2, h / 2 - tf),
        ]
    elif name == "steel_angle":
        t = max(min(w, h) * 0.1, 3.0)
        solids += [
            _rect(-w / 2, -h / 2, w / 2, -h / 2 + t),
            _rect(-w / 2, -h / 2 + t, -w / 2 + t, h / 2),
        ]
    elif name == "steel_hollow_section":
        t = max(min(w, h) * 0.06, 3.0)
        solids += [
            _rect(-w / 2, -h / 2, w / 2, -h / 2 + t),
            _rect(-w / 2, h / 2 - t, w / 2, h / 2),
            _rect(-w / 2, -h / 2 + t, -w / 2 + t, h / 2 - t),
            _rect(w / 2 - t, -h / 2 + t, w / 2, h / 2 - t),
        ]
    elif name in ("brick", "concrete_block"):
        box = _rect(-w / 2, 0.0, w / 2, h)
        lines.append(_closed(box))
        hatches.append((box, "diagonal_up" if name == "brick" else "concrete"))
    elif name == "batt_insulation":
        # Revit's Batt Insulation: loops across its thickness, here a zigzag of half-thickness
        # pitch between its faces, with its faces drawn.
        pitch = h / 2
        count = max(1, round(w / pitch))
        step = w / count
        zig = [(-w / 2 + i * step, h if i % 2 else 0.0) for i in range(count + 1)]
        lines += [zig, [(-w / 2, 0.0), (w / 2, 0.0)], [(-w / 2, h), (w / 2, h)]]
    elif name == "gutter_half_round":
        r = w / 2
        arc = [
            (r * math.cos(math.pi + math.pi * i / 16), h + h * math.sin(math.pi + math.pi * i / 16))
            for i in range(17)
        ]
        lines.append(arc)
    else:
        raise ValueError(f"No detail component {name}")
    return {"lines": lines, "solids": solids, "hatches": hatches}


def _placed(drawn, origin, angle, unit):
    """`drawn` moved to `origin` (in the target frame), turned by `angle` (radians), scaled by
    `unit`."""
    c, s = math.cos(angle), math.sin(angle)

    def move(p):
        x, y = p[0] * unit, p[1] * unit
        return (origin[0] + x * c - y * s, origin[1] + x * s + y * c)

    return {
        "lines": [[move(p) for p in line] for line in drawn["lines"]],
        "solids": [[move(p) for p in poly] for poly in drawn["solids"]],
        "hatches": [([move(p) for p in poly], name) for poly, name in drawn["hatches"]],
    }


def instances(annotation, points, unit=1.0, families=None):
    """Where a detail component or repeating detail draws its symbols: [(origin, angle)] in the
    frame of `points` (its points there, x right, y up), `unit` that frame's mm per model mm."""
    along, _ = size_of(annotation, families)
    if annotation["kind"] == "detail_component":
        return [(tuple(points[0][:2]), math.radians(annotation.get("rotation_deg", 0.0)))]
    (x0, y0), (x1, y1) = points[0][:2], points[-1][:2]
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1e-9:
        return []
    joint = JOINT_MM if annotation["component"] in ("brick", "concrete_block") else 0.0
    spacing = (annotation.get("spacing_mm") or along + joint) * unit
    count = min(MOST_REPEATS, int(length / spacing + 1e-6))
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    angle = math.atan2(uy, ux)
    half = along * unit / 2
    # Symbols sit on the line from its start, the first one's end at the start.
    return [
        ((x0 + ux * (half + i * spacing), y0 + uy * (half + i * spacing)), angle)
        for i in range(count)
    ]


def drawn(annotation, points, unit=1.0, families=None):
    """A detail component's or repeating detail's drawing in the frame of its `points` (2D,
    y up), `unit` that frame's mm per model mm: {"lines", "solids", "hatches"}. `families`:
    the project's detail families (family_map), for components that name one."""
    along, across = size_of(annotation, families)
    shape = symbol(annotation["component"], along, across, families)
    out = {"lines": [], "solids": [], "hatches": []}
    for origin, angle in instances(annotation, points, unit, families):
        placed = _placed(shape, origin, angle, unit)
        for key in out:
            out[key] += placed[key]
    return out


def svg(annotation, points, scale, families=None):
    """A detail component or repeating detail on paper; `points` its points on paper (y
    down)."""
    from tetragon.detailing import PATTERN_LINE_MM, pattern

    up = [(x, -y) for x, y in points]
    shapes = drawn(annotation, up, 1.0 / scale, families)

    def ring(poly):
        return " ".join(f"{x:.4f},{-y:.4f}" for x, y in poly)

    kind = annotation["kind"].replace("_", "-")
    output = [f'<g class="{kind}" data-annotation="{annotation["id"]}">']
    for poly, name in shapes["hatches"]:
        output.append(f'<path d="M {ring(poly)} Z" fill="#ffffff" stroke="none"/>')
        lines = pattern(name, poly, 1.0, scale)
        if lines:
            d = " ".join(f"M{a:.4f},{-b:.4f} L{c:.4f},{-e:.4f}" for (a, b), (c, e) in lines)
            output.append(
                f'<path class="fill-pattern" d="{d}" stroke="#000000" '
                f'stroke-width="{PATTERN_LINE_MM}" fill="none"/>'
            )
    for poly in shapes["solids"]:
        output.append(f'<path d="M {ring(poly)} Z" fill="#000000" stroke="none"/>')
    if shapes["lines"]:
        d = " ".join(
            "M" + " L".join(f"{x:.4f},{-y:.4f}" for x, y in line) for line in shapes["lines"]
        )
        output.append(
            f'<path d="{d}" fill="none" stroke="#000000" stroke-width=".18" '
            'stroke-linejoin="round"/>'
        )
    return "".join(output) + "</g>"


def family_from_detailing(drawing, ids, family_id, name, insertion_point, insertion="centre"):
    """Revit's Detail Item family drawn from a view's detailing: the detail lines and filled
    regions `ids` of `drawing`, in its frame about `insertion_point` (x right, y up, model mm),
    as a detail family's lines, solid fills (solid regions) and hatches (patterned ones), its
    size their extent about the point (twice the larger reach each way, so a centred symbol's
    box holds them). Returns the family record."""
    from tetragon.detailing import view_frame

    by_id = {a["id"]: a for a in drawing.get("annotations", [])}
    missing = [i for i in ids if i not in by_id]
    if missing or not ids:
        raise ValueError(
            f"{drawing['id']} has no detailing {', '.join(missing) or '(none chosen)'}"
        )
    to2d = view_frame(drawing)[0]
    px, py = float(insertion_point[0]), float(insertion_point[1])
    lines, solids, hatches = [], [], []
    for i in ids:
        a = by_id[i]
        points = [(round(to2d(p)[0] - px, 3), round(to2d(p)[1] - py, 3)) for p in a["points"]]
        if a["kind"] == "detail_line":
            lines.append(points)
        elif a["kind"] == "filled_region":
            if a.get("line_style", "thin") != "invisible":
                lines.append([*points, points[0]])
            if a.get("fill_pattern") == "solid":
                solids.append(points)
            else:
                hatches.append({"points": points,
                                "pattern": a.get("fill_pattern", "diagonal_crosshatch")})  # fmt: skip
        else:
            raise ValueError(f"{i} is a {a['kind']}: a detail family is drawn from detail lines "
                             "and filled regions")  # fmt: skip
    every = [p for line in lines for p in line] + [p for poly in solids for p in poly]
    every += [p for h in hatches for p in h["points"]]
    reach_x = max(abs(p[0]) for p in every)
    reach_y = max(abs(p[1]) for p in every) if insertion == "centre" else max(p[1] for p in every)
    size = (round(max(2 * reach_x, 1.0), 3),
            round(max(2 * reach_y if insertion == "centre" else reach_y, 1.0), 3))  # fmt: skip
    return {"id": family_id, "name": name, "size_mm": list(size), "insertion": insertion,
            "lines": lines, "solids": solids, "hatches": hatches}  # fmt: skip
