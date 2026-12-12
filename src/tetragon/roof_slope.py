"""Revit's slope arrows on roof plans: each sloped roof plane marked with an arrow pointing
down its slope and its pitch in degrees beside it.

The planes come from the built roof (its faces), so every roof Tetragon builds (gable, hip,
shed, mansard or a straight-skeleton outline roof) is marked the same way. Standard library
only; architectural_drawings reads the faces from FreeCAD.
"""

from __future__ import annotations

import math

MIN_AREA_MM2 = 0.8e6  # a plane smaller than this (a fascia, a cut sliver) gets no arrow
FLAT_NZ = 0.995  # steeper than this is a slope (about 5.7°); flatter is a flat roof
WALL_NZ = 0.08  # flatter than this is a face standing up, not a roof plane


def marks(faces):
    """[(centre (x, y), downhill (dx, dy) unit, pitch degrees)] for sloped roof planes, from
    faces [(normal (x, y, z), centre (x, y, z), area mm²)]: upward faces only, one mark per
    plane (its largest piece, where dormers or cuts split it)."""
    planes = {}
    for normal, centre, area in faces:
        nx, ny, nz = normal
        size = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        nx, ny, nz = nx / size, ny / size, nz / size
        if not WALL_NZ < nz < FLAT_NZ or area < MIN_AREA_MM2:
            continue
        offset = nx * centre[0] + ny * centre[1] + nz * centre[2]
        key = (round(nx, 2), round(ny, 2), round(nz, 2), round(offset / 100))
        if key not in planes or area > planes[key][2]:
            planes[key] = ((nx, ny, nz), centre, area)
    out = []
    for (nx, ny, nz), centre, _ in planes.values():
        flat = math.hypot(nx, ny)
        pitch = math.degrees(math.acos(max(-1.0, min(1.0, nz))))
        out.append(((centre[0], centre[1]), (nx / flat, ny / flat), round(pitch, 1)))
    return sorted(out, key=lambda m: (round(m[0][1]), round(m[0][0])))


def faces_of(solids):
    """A built roof's faces as marks() takes them: [(normal, centre, area)], from FreeCAD solids
    (anything with Faces), each face's normal at the middle of its parameter range."""
    out = []
    for solid in solids:
        for face in solid.Faces:
            try:
                u0, u1, v0, v1 = face.ParameterRange
                n = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            except Exception:  # a face without a normal there: no plane to mark
                continue
            c = face.CenterOfMass
            out.append(((n.x, n.y, n.z), (c.x, c.y, c.z), face.Area))
    return out


def label(pitch):
    """A pitch as a roof plan writes it: whole degrees, a half where it has one."""
    whole = round(pitch * 2) / 2
    return f"{whole:g}°"
