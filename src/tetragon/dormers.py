"""Where a dormer sits on its roof, and what its solids are. Standard library only: FreeCAD's
Python and the workbench import this module.

A dormer stands over one eave edge of its host roof. The edges are numbered round the roof's
footprint: edge i runs from point i to point i + 1, anticlockwise, so the roof lies to the left
of every edge. A rectangular roof's footprint is (0, 0), (length, 0), (length, width), (0, width)
in its own frame (its origin, turned by rotation_deg), before any overhang: edge 0 is the eave on
the origin's side, edge 2 the one opposite, and edges 1 and 3 the ends. An outline roof's edges
are its outline's.

The dormer's own frame: u runs along its edge, from the edge's start to its end; v runs across
it into the roof, up the slope. Its origin is the middle of its front's outer face, in plan,
`offset_mm` along the edge and `setback_mm` in from it.
"""

import math

# The solids of a built dormer, in order; its window's follow its roof.
FRONT, LEFT_CHEEK, RIGHT_CHEEK, ROOF = range(4)
PARTS = 4


def roof_points(roof):
    """A roof's footprint in project plan coordinates, anticlockwise (see the module's doc)."""
    if roof["roof_type"] == "outline":
        points = roof["outline"]
    else:
        length, width = roof["length_mm"], roof["width_mm"]
        points = [(0, 0), (length, 0), (length, width), (0, width)]
    turn = math.radians(roof.get("rotation_deg", 0))
    cos, sin = math.cos(turn), math.sin(turn)
    ox, oy = roof.get("origin", (0, 0))
    return [(ox + x * cos - y * sin, oy + x * sin + y * cos) for x, y in points]


def roof_edges(roof):
    """Each edge of a roof's footprint as (start, end), edge i from point i to point i + 1."""
    points = roof_points(roof)
    return [(points[i], points[(i + 1) % len(points)]) for i in range(len(points))]


def eave_edges(roof):
    """The edges a roof slopes up from, where a dormer can stand: a gable roof's 0 and 2, a mono
    roof's 0 (its low side), a hip roof's four, an outline roof's every edge but its gables.
    A flat roof has none."""
    kind = roof["roof_type"]
    if kind == "gable":
        return [0, 2]
    if kind == "mono":
        return [0]
    if kind == "hip":
        return [0, 1, 2, 3]
    if kind == "outline" and (roof.get("pitch_deg") or roof.get("profile")):
        gables = set(roof.get("gable_edges", []))
        return [i for i in range(len(roof["outline"])) if i not in gables]
    return []


def host_pitch_deg(roof):
    """The pitch the host's slopes rise at from their eaves, or None where a profile changes it
    on the way up."""
    if roof["roof_type"] == "outline" and roof.get("profile"):
        return None
    return roof.get("pitch_deg", 0)


def dormer_frame(dormer, roof):
    """(origin, u, v): the plan point in the middle of the dormer's front, on its outer face, and
    unit vectors along the edge and across it into the roof."""
    (ax, ay), (bx, by) = roof_edges(roof)[dormer["edge"]]
    length = math.hypot(bx - ax, by - ay)
    u = ((bx - ax) / length, (by - ay) / length)
    v = (-u[1], u[0])  # the roof lies to the left of its anticlockwise edges
    along, inward = dormer["offset_mm"], dormer.get("setback_mm", 0)
    origin = (ax + u[0] * along + v[0] * inward, ay + u[1] * along + v[1] * inward)
    return origin, u, v


def dormer_part(spec, index):
    """What solid `index` of a built dormer is: "front", "cheek", "roof" or "window"."""
    if index == FRONT:
        return "front"
    if index in (LEFT_CHEEK, RIGHT_CHEEK):
        return "cheek"
    if index == ROOF:
        return "roof"
    return "window"


def window_record(spec):
    """A dormer's window as a window record, centred in its front, for the window joinery
    (freecad_native.opening_shape) and its layout checks; None without a window. Its host is the
    front wall (freecad_native.dormer_front), whose start is the dormer's left outer corner."""
    window = spec.get("window")
    if not window:
        return None
    return {
        **{k: v for k, v in window.items() if k not in ("material", "display_color")},
        "kind": "window",
        "id": spec["id"] + "_window",
        "material": window.get("material", "Timber window"),
        "display_color": window.get("display_color"),
        "offset_mm": (spec["width_mm"] - window["width_mm"]) / 2,
        "external_sill": None,
        "head_arch": None,
        "recess_mm": None,
    }


def window_part(spec, index, count):
    """A dormer solid's index among its window's solids, and how many they are; (None, 0) for
    the front, cheeks and roof."""
    if index < PARTS:
        return None, 0
    return index - PARTS, count - PARTS


def part_record(spec, index, count):
    """A record that stands for a dormer's solid under the colour and material rules of the
    other kinds, with the solid's index and count within it: its window's solids as the window's;
    its roof as a roof of its roof_material and roof_display_color; its front and cheeks as a
    sweep of its cladding (an exterior wall where the cladding is brick)."""
    part = dormer_part(spec, index)
    if part == "window":
        return window_record(spec), index - PARTS, count - PARTS
    if part == "roof":
        record = {
            "kind": "roof",
            "material": spec.get("roof_material", ""),
            "display_color": spec.get("roof_display_color"),
        }
        return record, 0, 1
    material = spec.get("material", "")
    brick = any(word in material.lower() for word in ("brick", "masonry"))
    record = {
        "kind": "wall" if brick else "sweep",
        "role": "exterior",
        "material": material,
        "display_color": spec.get("display_color"),
    }
    return record, 0, 1
