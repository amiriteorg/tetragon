"""Revit's curtain walls: a wall whose body is a grid of glass panels between mullions.

A wall with `curtain` (models.CurtainGrid) is a curtain wall. Its grid divides it into equal
bays no wider than `u_spacing_mm` along it and equal rows no taller than `v_spacing_mm`, as
Revit's Maximum Spacing layout does. Mullions `mullion_width_mm` wide and the wall's
thickness deep stand on every grid line and round the edge. Glass panels `panel_mm` thick
fill the cells, centred in the wall.

A cell listed in the grid's `panels` (models.CurtainPanel) is a Solid panel, an opaque
spandrel the glass's thickness, or Empty, no panel at all: Revit's System Panel Solid and
Empty System Panel. A bay listed in the grid's `doors` (models.CurtainDoor) is Revit's door
panel: below the first
grid line at DOOR_MIN_MM or above (the door head; the wall's top if none is) its glass and
horizontal mullions give way to a glazed door, its frame from the floor to the head mullion.

layout gives the parts in the wall's own frame: x along it from its start, y through it
(+ to its left), z up from its base. The builder (freecad_native.curtain_shape) and the
material roles (render_mesh.material_role: the panels come first, then the mullions) share it.
"""

from __future__ import annotations

import math

DOOR_MIN_MM = 2000.0  # a door panel reaches the first grid line at least this high
DOOR_STILE_MM = 70.0  # a door leaf's stiles and top rail
DOOR_BOTTOM_MM = 180.0  # its bottom rail
DOOR_DEPTH_MM = 50.0  # its frame's depth


def divisions(total, spacing):
    """Equal parts no longer than `spacing` that make up `total`: their boundaries."""
    n = max(1, math.ceil(total / spacing - 1e-9))
    return [total * i / n for i in range(n + 1)]


def bays(wall):
    """How many bays a curtain wall's grid divides it into."""
    length = math.dist(wall["start"][:2], wall["end"][:2])
    return len(divisions(length, wall["curtain"]["u_spacing_mm"])) - 1


def door_head(wall):
    """The height of a door panel's head: the first grid line at DOOR_MIN_MM or above, or
    the wall's top."""
    zs = divisions(wall["height_mm"], wall["curtain"]["v_spacing_mm"])
    return next((z for z in zs if z >= DOOR_MIN_MM), wall["height_mm"])


def layout(wall):
    """{"panels": [(x0, x1, z0, z1)], "mullions": [(x0, x1, z0, z1)], "doors": [door], "depth",
    "panel", "solid": [(x0, x1, z0, z1)]}: a curtain wall's glass panels and mullions in its
    frame, its door panels' glass among the panels and their frames among the mullions, and
    its Solid panels (the grid's `panels`; Empty cells have none). Vertical mullions run the full
    height; horizontal ones run between them. A door is {"bay", "x0", "x1", "z1", "leaves",
    "hinge", "swing"}: its opening between the mullions, from the floor to the head mullion."""
    grid = wall["curtain"]
    length = math.dist(wall["start"][:2], wall["end"][:2])
    height = wall["height_mm"]
    w = grid["mullion_width_mm"]
    xs = divisions(length, grid["u_spacing_mm"])
    zs = divisions(height, grid["v_spacing_mm"])
    doors = {d["bay"]: d for d in grid.get("doors", [])}
    # Revit's panel types: a cell's own (bay, row), else its bay's (bay, None), else glass.
    kinds = {(p["bay"], p.get("row")): p["panel"] for p in grid.get("panels", [])}
    head = door_head(wall)

    def span(at, total):
        """A mullion centred on its grid line; one on the edge stands whole inside it."""
        low, high = at - w / 2, at + w / 2
        if low < 0:
            return 0.0, w
        if high > total:
            return total - w, total
        return low, high

    xm = [span(x, length) for x in xs]
    zm = [span(z, height) for z in zs]
    mullions = [(a, b, 0.0, height) for a, b in xm]
    panels, frames, opened, solid = [], [], [], []
    for bay, ((_, left), (right, _)) in enumerate(zip(xm, xm[1:], strict=False)):
        door = doors.get(bay)
        top = span(head, height)[0] if door else 0.0  # the head mullion's underside
        for row, ((_, low), (high, _)) in enumerate(zip(zm, zm[1:], strict=False)):
            if high <= top + 1e-6:
                continue  # the door's
            kind = kinds.get((bay, row)) or kinds.get((bay, None)) or "glass"
            if kind == "glass":
                panels.append((left, right, low, high))
            elif kind == "solid":
                solid.append((left, right, low, high))
        mullions += [(left, right, a, b) for a, b in zm if not door or a >= top - 1e-6]
        if door:
            opened.append({"bay": bay, "x0": left, "x1": right, "z1": top,
                           "leaves": door.get("leaves", 1), "hinge": door.get("hinge", "left"),
                           "swing": door.get("swing", "out")})  # fmt: skip
            glass, rails = _door_leaf(left, right, top, door.get("leaves", 1))
            panels += glass
            frames += rails
    return {"panels": panels, "mullions": mullions + frames, "doors": opened,
            "depth": wall["thickness_mm"], "panel": grid["panel_mm"],
            "frames": len(frames), "solid": solid}  # fmt: skip


def _door_leaf(left, right, top, leaves):
    """A door panel's glass [(x0, x1, z0, z1)] and leaf frames (stiles and rails), one leaf or
    two meeting in the middle."""
    s, b = DOOR_STILE_MM, DOOR_BOTTOM_MM
    edges = [left, (left + right) / 2, right] if leaves == 2 else [left, right]
    glass, rails = [], []
    for x0, x1 in zip(edges, edges[1:], strict=False):
        rails += [(x0, x0 + s, 0.0, top), (x1 - s, x1, 0.0, top),
                  (x0 + s, x1 - s, top - s, top), (x0 + s, x1 - s, 0.0, b)]  # fmt: skip
        glass.append((x0 + s, x1 - s, b, top - s))
    return glass, rails


def door_specs(wall):
    """A curtain wall's door panels as door records a plan's swing reads
    (opening_layout.door_swings): offset, width, height, leaves, hinge and swing, no frame."""
    out = []
    for door in layout(wall)["doors"]:
        out.append({"id": f"{wall['id']}-door{door['bay']}", "kind": "door",
                    "storey": wall.get("storey"), "host": wall["id"], "offset_mm": door["x0"],
                    "width_mm": door["x1"] - door["x0"], "height_mm": door["z1"],
                    "frame_mm": 0.0, "leaves": door["leaves"], "hinge": door["hinge"],
                    "swing": door["swing"], "door_type": "glazed"})  # fmt: skip
    return out


def panel_count(wall):
    return len(layout(wall)["panels"])
