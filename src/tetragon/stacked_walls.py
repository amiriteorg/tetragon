"""Revit's Stacked Wall: a wall of parts one above another (models.StackedPart), each with its
own thickness, offset across the wall, material and layers. Plain Python: the parts' heights
and bands, which the native model builds (freecad_native.stacked_shape) and the render mesh
colours (render_mesh.export_mesh)."""


def parts(wall):
    """Each part of a stacked wall as (bottom, height, part): `bottom` from the wall's base,
    the last part taking the rest of its height. [] for a basic wall."""
    out, bottom = [], 0.0
    stack = wall.get("stack") or []
    for index, part in enumerate(stack):
        height = part.get("height_mm")
        if height is None or index == len(stack) - 1:
            height = wall["height_mm"] - bottom
        out.append((bottom, height, part))
        bottom += height
    return out


def band(part):
    """The part's band across the wall (lower, upper), + to the wall's left: its centre line
    `offset_mm` off the wall's location line, `thickness_mm` wide."""
    offset, half = part.get("offset_mm", 0.0), part["thickness_mm"] / 2
    return offset - half, offset + half


def part_at(wall, z):
    """The part of the stacked wall at height `z` above its base (the top one above its top,
    the bottom one below its base); None for a basic wall."""
    found = parts(wall)
    if not found:
        return None
    for bottom, height, part in found:
        if z < bottom + height:
            return part
    return found[-1][2]


def part_record(wall, part):
    """The wall as one part of it renders and schedules: its material and colour, the wall's
    where the part has none."""
    return {
        **wall,
        "material": part.get("material") or wall.get("material", ""),
        "display_color": part.get("display_color") or wall.get("display_color"),
        "layers": part.get("layers") or [],
        "thickness_mm": part["thickness_mm"],
        "stack": [],
    }


def part_areas(wall, openings):
    """Each part's face area in mm², as Revit's takeoff measures a stacked wall's parts: its
    height along the wall's length, less the doors and windows (`openings`, their sills from
    the wall's base) over that height. [] for a basic wall."""
    import math

    length = math.dist(wall["start"][:2], wall["end"][:2])
    out = []
    for bottom, height, part in parts(wall):
        top = bottom + height
        holes = 0.0
        for o in openings:
            low = o.get("sill_mm", 0)
            overlap = min(top, low + o["height_mm"]) - max(bottom, low)
            if overlap > 0:
                holes += o["width_mm"] * overlap
        out.append((part, length * height - holes))
    return out


def shifted(wall, lower, upper):
    """The wall moved across onto the band (lower, upper) of it, + to its left, and as thick
    as the band: its base, height, length and run kept, so an opening's offset and sill mean
    the same in it. How a part's openings, holes and reveals cut its faces."""
    import math

    (sx, sy), (ex, ey) = wall["start"][:2], wall["end"][:2]
    length = math.hypot(ex - sx, ey - sy)
    nx, ny = -(ey - sy) / length, (ex - sx) / length
    centre = (lower + upper) / 2
    return {**wall, "stack": [], "thickness_mm": upper - lower,
            "start": [sx + nx * centre, sy + ny * centre],
            "end": [ex + nx * centre, ey + ny * centre]}  # fmt: skip


def part_host(wall, opening):
    """The wall a door or window in a stacked wall is set in: the part at its middle height
    (`sill_mm` from the wall's base), as a basic wall in that part's band, its layers."""
    middle = opening.get("sill_mm", 0) + opening["height_mm"] / 2
    part = part_at(wall, middle)
    host = shifted(wall, *band(part))
    host["layers"] = part.get("layers") or []
    return host
