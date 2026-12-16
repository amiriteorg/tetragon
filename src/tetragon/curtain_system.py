"""Revit's Curtain System by Face (Massing & Site › Model by Face › Curtain System): a curtain
grid laid on faces of an in-place form (models.CurtainSystem on a models.Form).

A form's faces are named by its own shape: "side:N" is the face over its outline's edge N
(corner N to corner N + 1), "top" its top. An extrusion's sides are upright rectangles; a
blend's are the quads between its base and top outlines and must be flat; a revolution has no
flat face for a grid. Its top is the outline (a blend's top outline) at its full height.

Each face gets its grid in its own frame: u level along it (anticlockwise round the form seen
from above on a side; along the plan's x on the top) and v up it (up the slope on a side; along
the plan's y on the top). As a curtain wall's (tetragon.curtain), the grid divides the face's extent into
equal bays no wider than u_spacing_mm and rows no taller than v_spacing_mm, from its lowest
corner. Mullions mullion_width_mm wide and depth_mm deep run on every grid line inside the face
and round its edges, centred on the face; glass panels panel_mm thick fill the cells between
the mullions, centred on the face too, as Revit sets a curtain system on its mass's faces.

Standard library only: layout gives the parts in model mm, freecad_native builds them.
"""

from __future__ import annotations

import json
import math

from tetragon.curtain import divisions

FLAT_MM = 1.0  # a face's corners lie this near its plane, or it isn't flat


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    length = math.sqrt(_dot(a, a))
    if length < 1e-9:
        raise ValueError("Degenerate curtain system face (zero-area or twisted)")
    return (a[0] / length, a[1] / length, a[2] / length)


def _area(ring):
    """A plan ring's signed area: positive anticlockwise."""
    return (
        sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1], strict=True)) / 2
    )


ROUND_CHORD_MM = 25.0  # a curved side's flat facets stand this far off the curve at most


def round_band(form):
    """A revolution's upright curved side: (radius, low, high) mm of the longest stretch of its
    profile standing straight up at its widest radius (a cylinder's band), or None."""
    profile = [tuple(map(float, p)) for p in form["profile"]]
    reach = max(r for r, _ in profile)
    bands = [(abs(z1 - z0), min(z0, z1), max(z0, z1))
             for (r0, z0), (r1, z1) in zip(profile, profile[1:] + profile[:1], strict=True)
             if abs(r0 - r1) < 1 and r0 >= reach - 1 and abs(z1 - z0) >= 100]  # fmt: skip
    if not bands:
        return None
    _, low, high = max(bands)
    return reach, low, high


def round_facets(form):
    """How many flat facets a revolution's upright curved side is laid in: enough that each
    stands within ROUND_CHORD_MM of the curve (0 without such a side)."""
    band = round_band(form)
    if band is None:
        return 0
    step = 2 * math.acos(max(-1.0, 1 - ROUND_CHORD_MM / band[0]))
    return min(360, max(8, math.ceil(2 * math.pi / step)))


def face_keys(form):
    """The faces of a form a curtain system can lie on, flat or not: "side:N" and "top"; a
    revolution's upright curved side as its flat facets "round:K" (round_facets), anticlockwise
    from its axis's east."""
    if form.get("shape", "extrusion") == "revolution":
        return [f"round:{k}" for k in range(round_facets(form))]
    return [f"side:{i}" for i in range(len(form["outline"]))] + ["top"]


def face(form, key, elevation):
    """A form's face `key`: {"points": [(x, y, z)] round it, "normal": outward unit vector,
    "u", "v": its grid's directions}. ValueError for a face the form hasn't or that isn't flat."""
    if key not in face_keys(form):
        if form.get("shape") == "revolution":
            raise ValueError(f"{form['id']} is a revolution: a curtain system lies on its upright "
                             "curved side's facets (round, or round:0 to round:"
                             f"{max(0, round_facets(form) - 1)})")  # fmt: skip
        raise ValueError(f"{form['id']} has no face {key}: its faces are side:0 to "
                         f"side:{len(form['outline']) - 1} and top")  # fmt: skip
    if key.startswith("round:"):  # a facet of a revolution's upright curved side
        radius, low, high = round_band(form)
        n, k = round_facets(form), int(key.split(":")[1])
        (cx, cy), z0 = form["axis"], elevation + form.get("base_mm", 0)
        a, b = 2 * math.pi * k / n, 2 * math.pi * (k + 1) / n
        p, q = ((cx + radius * math.cos(t), cy + radius * math.sin(t)) for t in (a, b))
        points = [(*p, z0 + low), (*q, z0 + low), (*q, z0 + high), (*p, z0 + high)]
        mid = (a + b) / 2
        normal = (math.cos(mid), math.sin(mid), 0.0)
        u = _unit((-normal[1], normal[0], 0.0))
        return {"points": points, "normal": normal, "u": u, "v": _cross(normal, u)}
    z0 = elevation + form.get("base_mm", 0)
    z1 = z0 + form["height_mm"]
    base = [tuple(p) for p in form["outline"]]
    top = [tuple(p) for p in (form.get("top_outline") or form["outline"])]
    turn = 1 if _area(base) > 0 else -1
    if key == "top":
        ring = top if _area(top) > 0 else top[::-1]
        points = [(x, y, z1) for x, y in ring]
        normal, u, v = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    else:
        i = int(key.split(":")[1])
        j = (i + 1) % len(base)
        points = [(*base[i], z0), (*base[j], z0), (*top[j], z1), (*top[i], z1)]
        if turn < 0:  # the outline runs clockwise: its outside lies to the edge's left
            points = [points[1], points[0], points[3], points[2]]
        # Newell's normal: the ring runs anticlockwise seen from outside.
        n = [0.0, 0.0, 0.0]
        for p, q in zip(points, points[1:] + points[:1], strict=True):
            n[0] += (p[1] - q[1]) * (p[2] + q[2])
            n[1] += (p[2] - q[2]) * (p[0] + q[0])
            n[2] += (p[0] - q[0]) * (p[1] + q[1])
        normal = _unit(n)
        centre = tuple(sum(p[k] for p in points) / len(points) for k in range(3))
        if max(abs(_dot(_sub(p, centre), normal)) for p in points) > FLAT_MM:
            raise ValueError(f"{form['id']}'s {key} isn't flat: a curtain system lies on flat "
                             "faces (a blend's side is flat where its edges at the base and the "
                             "top are parallel)")  # fmt: skip
        if abs(normal[2]) > 0.999:
            raise ValueError(f"{form['id']}'s {key} lies flat: lay the grid on its top")
        u = _unit((-normal[1], normal[0], 0.0))  # level, along the face
        v = _cross(normal, u)  # up the face
    return {"points": points, "normal": normal, "u": u, "v": v}


def _inside(ring, p):
    """Even-odd point in polygon."""
    x, y = p
    hit = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            hit = not hit
    return hit


def _clip_line(ring, a, b):
    """The parts of segment a-b inside the ring: [(a, b)]."""
    from tetragon.presentation import clip_segment

    return clip_segment([ring], a, b)


def _whole(ring, cell):
    """Whether a cell (u0, u1, v0, v1) lies inside the ring with no edge of it crossing."""
    u0, u1, v0, v1 = cell
    corners = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
        parts = _clip_line(ring, a, b)
        if len(parts) != 1 or math.dist(*parts[0]) < math.dist(a, b) - 1e-6:
            return False
    return not any(u0 + 1e-6 < x < u1 - 1e-6 and v0 + 1e-6 < y < v1 - 1e-6 for x, y in ring)


def layout(system, form, elevation):
    """A curtain system's parts on its form's faces, in model mm: [{"key", "points", "normal",
    "u", "v", "ring", "cells", "solid", "grid", "mullions"}] a face each, where "ring" is the
    face in its grid's (u, v) frame, "cells" its glass panels as (u0, u1, v0, v1) and whether
    each lies whole in the face (else the builder trims it to the face), "solid" its Solid
    panels' cells (whole ones: models.SystemPanel), "grid" {(bay, row): whole} for every cell
    in the face, "mullions" its grid lines and edges as ((u, v), (u, v)) segments, and
    "frames" its door panels' stiles and rails as (u0, u1, v0, v1). Empty cells have no panel.
    A door bay (models.SystemDoor) opens from the face's foot to its door head (door_head):
    its glass and horizontal mullions below give way to a glazed door, its glass among the
    cells. `to_model(f, (u, v))` puts a point of a face back in the model."""
    from tetragon.curtain import _door_leaf

    grid = system["grid"]
    w = grid["mullion_width_mm"]
    out = []
    # Its panel types: a cell's own (face, bay, row), else its bay's (face, bay, None).
    kinds = {(p["face"], p["bay"], p.get("row")): p["panel"] for p in system.get("panels", [])}
    doors = {(d["face"], d["bay"]): d for d in system.get("doors", [])}
    for key in system["faces"]:
        f = face(form, key, elevation)
        ring = [(_dot(p, f["u"]), _dot(p, f["v"])) for p in f["points"]]
        us, vs = [p[0] for p in ring], [p[1] for p in ring]
        u_lo, v_lo = min(us), min(vs)
        xs = [u_lo + t for t in divisions(max(us) - u_lo, grid["u_spacing_mm"])]
        ys = [v_lo + t for t in divisions(max(vs) - v_lo, grid["v_spacing_mm"])]
        cells, solid, cell_grid, frames, openings = [], [], {}, [], []
        head = door_head(ys)
        for bay, (a, b) in enumerate(zip(xs, xs[1:], strict=False)):
            door = doors.get((key, bay))
            if door is not None:
                if abs(f["normal"][2]) > 1e-6:
                    raise ValueError(f"{system['id']}: {key} leans; a door panel stands in an "
                                     "upright face")  # fmt: skip
                left, right, top = a + w / 2, b - w / 2, head - w / 2  # under the head mullion
                glass, rails = _door_leaf(left, right, top - v_lo, door.get("leaves", 1))
                cells += [((x0, x1, v_lo + z0, v_lo + z1), True) for x0, x1, z0, z1 in glass]
                frames += [(x0, x1, v_lo + z0, v_lo + z1) for x0, x1, z0, z1 in rails]
                openings.append((left, right))
            for row, (c, d) in enumerate(zip(ys, ys[1:], strict=False)):
                cell = (a + w / 2, b - w / 2, c + w / 2, d - w / 2)
                if cell[1] - cell[0] < 1 or cell[3] - cell[2] < 1:
                    continue
                whole = _whole(ring, cell)
                if not whole and not _touches(ring, cell):
                    continue  # wholly outside the face (a top's notch)
                cell_grid[bay, row] = whole
                if door is not None and d <= head + 1e-6:
                    if not whole:
                        raise ValueError(f"{system['id']}: bay {bay} of {key} is trimmed by the "
                                         "face's edge below its door head: a door panel "
                                         "takes whole cells")  # fmt: skip
                    continue  # the door's
                kind = kinds.get((key, bay, row)) or kinds.get((key, bay, None)) or "glass"
                if kind == "glass":
                    cells.append((cell, whole))
                elif not whole:
                    raise ValueError(f"{system['id']}: bay {bay}, row {row} of {key} is trimmed "
                                     "by the face's edge: only whole cells take a Solid or "
                                     "Empty panel")  # fmt: skip
                elif kind == "solid":
                    solid.append(cell)
        mullions = []
        for x in xs[1:-1]:
            mullions += _clip_line(ring, (x, ys[0] - 1), (x, ys[-1] + 1))
        for y in ys[1:-1]:
            mullions += _clip_line(ring, (xs[0] - 1, y), (xs[-1] + 1, y))
        mullions += list(zip(ring, ring[1:] + ring[:1], strict=True))
        # Horizontal mullions below a door's head give way across its opening (a threshold).
        for left, right in openings:
            kept = []
            for a, b in mullions:
                level = abs(a[1] - b[1]) < 1e-6 and a[1] < head - 1e-6
                lo, hi = sorted((a[0], b[0]))
                if not level or hi <= left or lo >= right:
                    kept.append((a, b))
                    continue
                if lo < left:
                    kept.append(((lo, a[1]), (left, a[1])))
                if hi > right:
                    kept.append(((right, a[1]), (hi, a[1])))
            mullions = kept
        out.append({"key": key, **f, "ring": ring, "cells": cells, "solid": solid,
                    "grid": cell_grid, "mullions": mullions, "frames": frames})  # fmt: skip
    return out


def door_specs(system, form, elevation=0.0):
    """A curtain system's door panels as door records a plan's swing reads
    (opening_layout.door_swings), each with the host it swings in: [(door, host)], the host a
    wall along its face's foot (start to end the face's u; Tetragon's exterior, its right, the
    face's outside), as deep as the system, the door its opening along it, no frame."""
    out = []
    by_key = {f["key"]: f for f in layout(system, form, elevation)}
    grid = system["grid"]
    w = grid["mullion_width_mm"]
    for door in system.get("doors", []):
        f = by_key[door["face"]]
        (ax, ay, _), (bx, by, _) = f["points"][0], f["points"][1]
        start_u = _dot(f["points"][0], f["u"])
        us = [p[0] for p in f["ring"]]
        vs = [p[1] for p in f["ring"]]
        xs = [min(us) + t for t in divisions(max(us) - min(us), grid["u_spacing_mm"])]
        ys = [min(vs) + t for t in divisions(max(vs) - min(vs), grid["v_spacing_mm"])]
        left, right = xs[door["bay"]] + w / 2, xs[door["bay"] + 1] - w / 2
        host = {"id": f"{system['id']}-{door['face']}", "kind": "wall",
                "storey": system["storey"], "start": [ax, ay], "end": [bx, by],
                "thickness_mm": system["depth_mm"], "height_mm": max(vs) - min(vs),
                "base_mm": 0.0}  # fmt: skip
        out.append(({"id": f"{system['id']}-{door['face']}-door{door['bay']}", "kind": "door",
                     "storey": system["storey"], "host": host["id"],
                     "offset_mm": left - start_u, "width_mm": right - left,
                     "height_mm": door_head(ys) - w / 2 - min(vs), "frame_mm": 0.0,
                     "leaves": door.get("leaves", 1), "hinge": door.get("hinge", "left"),
                     "swing": door.get("swing", "out"), "door_type": "glazed"}, host))  # fmt: skip
    return out


def door_head(ys):
    """A door panel's head on a face whose rows run between `ys` (its grid lines, from its
    foot): the first grid line at DOOR_MIN_MM or more above the foot, or the face's top."""
    from tetragon.curtain import DOOR_MIN_MM

    return next((y for y in ys if y - ys[0] >= DOOR_MIN_MM - 1e-6), ys[-1])


def cell_at(system, form, key, u, v=None):
    """The (bay, row) of a face's grid that a point of it ((u, v) in the face's frame) lies in;
    row None when v is left out (a side picked in plan: its whole bay). None off the grid."""
    grid = system["grid"]
    f = face(form, key, 0.0)
    ring = [(_dot(p, f["u"]), _dot(p, f["v"])) for p in f["points"]]
    us, vs = [p[0] for p in ring], [p[1] for p in ring]
    xs = [min(us) + t for t in divisions(max(us) - min(us), grid["u_spacing_mm"])]
    ys = [min(vs) + t for t in divisions(max(vs) - min(vs), grid["v_spacing_mm"])]

    def index(at, edges):
        return next((i for i, (a, b) in enumerate(zip(edges, edges[1:], strict=False))
                     if a - 1e-6 <= at <= b + 1e-6), None)  # fmt: skip

    bay = index(u, xs)
    row = None if v is None else index(v, ys)
    if bay is None or (v is not None and row is None):
        return None
    return bay, row


def panel_cells(system, form):
    """Check a curtain system's panel types and doors against its faces' cells: each names a
    bay (and row) its face has, and only whole cells; a ValueError says which doesn't."""
    faces = {f["key"]: f["grid"] for f in layout(system, form, 0.0)}
    for door in system.get("doors", []):
        bays = sorted({bay for bay, _ in faces[door["face"]]})
        if not bays:
            raise ValueError(f"{system['id']}: {door['face']} has no bays for a door")
        if door["bay"] not in bays:
            raise ValueError(f"{system['id']}: {door['face']} has bays {bays[0]} to {bays[-1]}")
    for panel in system.get("panels", []):
        cells = faces[panel["face"]]
        bays = sorted({bay for bay, _ in cells})
        if not bays:
            raise ValueError(f"{system['id']}: {panel['face']} has no bays")
        if panel["bay"] not in bays:
            raise ValueError(f"{system['id']}: {panel['face']} has bays {bays[0]} to {bays[-1]}")
        row = panel.get("row")
        if row is not None and (panel["bay"], row) not in cells:
            rows = sorted(r for b, r in cells if b == panel["bay"])
            if not rows:
                raise ValueError(
                    f"{system['id']}: bay {panel['bay']} of {panel['face']} has no rows"
                )
            raise ValueError(f"{system['id']}: bay {panel['bay']} of {panel['face']} has rows "
                             f"{rows[0]} to {rows[-1]}")  # fmt: skip


def _touches(ring, cell):
    """Whether any of a cell lies inside the ring: a corner or centre inside, or an edge of
    the ring through it."""
    u0, u1, v0, v1 = cell
    probes = [(u0, v0), (u1, v0), (u1, v1), (u0, v1), ((u0 + u1) / 2, (v0 + v1) / 2)]
    if any(_inside(ring, p) for p in probes):
        return True
    return any(u0 < x < u1 and v0 < y < v1 for x, y in ring)


def to_model(f, p, out=0.0):
    """A point (u, v) of face f in model mm, `out` mm off it along its normal."""
    u, v = p
    # The face's plane: its points' distance along the normal.
    d = _dot(f["points"][0], f["normal"])
    return tuple(f["u"][k] * u + f["v"][k] * v + f["normal"][k] * (d + out) for k in range(3))


_COUNTS = {}


def opaque_count(system, form):
    """How many of a curtain system's solids are opaque: its Solid panels and its mullions, the
    last of them (its glass comes first, as many as its cells' glass trimmed to its faces
    makes; a Solid panel is one whole cell)."""
    key = json.dumps([system, form], sort_keys=True)
    if key not in _COUNTS:
        if len(_COUNTS) > 256:
            _COUNTS.clear()
        faces = layout(system, form, 0.0)
        _COUNTS[key] = sum(len(f["solid"]) + len(f["frames"]) for f in faces) + sum(
            1 for f in faces for a, b in f["mullions"] if math.dist(a, b) >= 1
        )
    return _COUNTS[key]
