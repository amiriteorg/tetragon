"""Measured parts from the laser scan (docs/quality-and-speed.md, Accuracy 1; the MCP audit's
P3): a tower's plan, band by band down from its top, and a building's open courtyards, read
from Danmarks Højdemodel's surface and terrain grids (tetragon.heights.HeightGrid), each with
how well the scan fits it. These were read by hand; now a tool reads them and the agent models
what they say.

A tower is grown from the highest cell near a point: down from its top, one band at a time, the
cells joined to it that stand above each band's floor. It ends where the region jumps to more
than `JUMP` times the band above's area and past `MERGE_AREA_M2` (it has run into the roof
round it; a spire widening to its shaft jumps too, but stays small) or past `MAX_AREA_M2`. Each
band's plan is the smallest rectangle round its cells.

A courtyard is the outline's cells whose surface stands within `rise_m` of the terrain, in
joined groups of at least `min_area_m2`.

Pure geometry on the grids; the service fetches them. EPSG:25832 metres, DVR90 heights.
"""

from __future__ import annotations

import math
import statistics

from tetragon.heights import _inside, min_area_rectangle

JUMP = 4.0
MERGE_AREA_M2 = 150.0  # a jump to more than this is the roof round the tower, not its shaft
MAX_AREA_M2 = 900.0


def _cell(grid, easting, northing):
    col = math.floor((easting - grid.west) / grid.resolution_m)
    row = math.floor((grid.north - northing) / grid.resolution_m)
    return col, row


def _value(grid, col, row):
    if 0 <= col < grid.width and 0 <= row < grid.height:
        return grid.values[row * grid.width + col]
    return None


def _region(grid, seeds, keep):
    """The cells joined (side to side) to `seeds` for which keep(value) holds."""
    seen, todo = set(seeds), list(seeds)
    while todo:
        col, row = todo.pop()
        for c, r in ((col + 1, row), (col - 1, row), (col, row + 1), (col, row - 1)):
            if (c, r) in seen:
                continue
            value = _value(grid, c, r)
            if value is not None and keep(value):
                seen.add((c, r))
                todo.append((c, r))
    return seen


def _footprint(grid, cells):
    """The smallest rectangle round the cells (their squares, not their centres)."""
    half = grid.resolution_m / 2
    corners = {(x + dx, y + dy) for col, row in cells
               for x, y in [grid.centre(col, row)] for dx in (-half, half) for dy in (-half, half)}  # fmt: skip
    hull = _hull(sorted(corners))
    rect = min_area_rectangle(hull)
    (ux, uy), (cx, cy) = rect["axis"], rect["corner"]
    vx, vy = -uy, ux
    middle = (cx + ux * rect["length_m"] / 2 + vx * rect["width_m"] / 2,
              cy + uy * rect["length_m"] / 2 + vy * rect["width_m"] / 2)  # fmt: skip
    return {
        "centre": [round(middle[0], 2), round(middle[1], 2)],
        "length_m": round(rect["length_m"], 2),
        "width_m": round(rect["width_m"], 2),
        "angle_deg": round(rect["angle_deg"], 1),
        "area_m2": round(len(cells) * grid.resolution_m**2, 1),
    }


def _hull(points):
    """The convex hull, anticlockwise (Andrew's monotone chain)."""
    if len(points) < 3:
        return points

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in points:
        while len(lower) >= 2 and turn(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper) >= 2 and turn(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def tower(surface, near=None, search_m=15.0, band_m=1.0, max_bands=60, within=None):
    """A tower's plan band by band from the highest surface cell within `search_m` of `near`,
    or inside the outline `within` (a large building's tower can stand far from its middle):
    {"top_z", "seed", "bands": [{"z", "centre", "length_m", "width_m", "angle_deg",
    "area_m2"}], "base_z", "stopped"}. Each band holds the cells above its floor `z`."""
    best = None
    if within is not None:
        candidates = ((col, row) for row in range(surface.height) for col in range(surface.width)
                      if _inside(*surface.centre(col, row), within))  # fmt: skip
    else:
        reach = math.ceil(search_m / surface.resolution_m)
        col0, row0 = _cell(surface, *near)
        candidates = ((col, row) for row in range(row0 - reach, row0 + reach + 1)
                      for col in range(col0 - reach, col0 + reach + 1)
                      if math.dist(surface.centre(col, row), near) <= search_m)  # fmt: skip
    for col, row in candidates:
        value = _value(surface, col, row)
        if value is not None and (best is None or value > best[0]):
            best = (value, col, row)
    if best is None:
        raise ValueError("The scan has no surface within search_m of the point"
                         if within is None else "The scan has no surface inside the outline")  # fmt: skip
    top, col, row = best
    bands, previous, stopped = [], None, "max_bands"
    for k in range(1, max_bands + 1):
        floor = top - k * band_m
        cells = _region(surface, [(col, row)], lambda v, floor=floor: v >= floor)
        area = len(cells) * surface.resolution_m**2
        if previous is not None and area > JUMP * previous and area > MERGE_AREA_M2:
            stopped = "merged into the roof below"
            break
        if area > MAX_AREA_M2:
            stopped = "larger than a tower"
            break
        bands.append({"z": round(floor, 2), **_footprint(surface, cells)})
        previous = area
    base = bands[-1]["z"] if bands else top
    return {"top_z": round(top, 2), "seed": [round(v, 2) for v in surface.centre(col, row)],
            "bands": bands, "base_z": round(base, 2), "stopped": stopped}  # fmt: skip


def courtyards(surface, terrain, ring, rise_m=2.0, min_area_m2=20.0):
    """The outline's open courtyards: joined cells inside `ring` whose surface stands within
    `rise_m` of the terrain, each of at least `min_area_m2`, largest first: [{"centre",
    "length_m", "width_m", "angle_deg", "area_m2", "ground_z", "rise_m"}] (rise_m: the median
    surface over terrain in it, how open it reads)."""
    low = set()
    for row in range(surface.height):
        for col in range(surface.width):
            z = _value(surface, col, row)
            x, y = surface.centre(col, row)
            if z is None or not _inside(x, y, ring):
                continue
            ground = terrain.at(x, y)
            if ground is not None and z - ground <= rise_m:
                low.add((col, row))
    found, left = [], set(low)
    while left:
        seed = left.pop()
        cells = {seed}
        todo = [seed]
        while todo:
            col, row = todo.pop()
            for c, r in ((col + 1, row), (col - 1, row), (col, row + 1), (col, row - 1)):
                if (c, r) in left:
                    left.discard((c, r))
                    cells.add((c, r))
                    todo.append((c, r))
        area = len(cells) * surface.resolution_m**2
        if area < min_area_m2:
            continue
        points = [surface.centre(c, r) for c, r in cells]
        grounds = [terrain.at(x, y) for x, y in points]
        rises = [_value(surface, c, r) - g for (c, r), g in zip(cells, grounds, strict=True)
                 if g is not None]  # fmt: skip
        found.append({**_footprint(surface, cells),
                      "ground_z": round(statistics.median(g for g in grounds if g is not None), 2),
                      "rise_m": round(statistics.median(rises), 2)})  # fmt: skip
    return sorted(found, key=lambda c: -c["area_m2"])
