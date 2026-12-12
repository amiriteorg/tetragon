"""Revit's sloped floors: Defines Slope on one of a floor's boundary lines (models.SlabSlope).

The floor's top is the inclined plane through that edge, at the floor's own height there,
rising `slope_pct` per cent across the floor away from the edge (falling where negative): a
balcony or terrace laid to falls, or a ramp. Its thickness stays vertical, so its layers stay
parallel. Standard library only: the builder and the plan symbols share it.
"""

from __future__ import annotations

import math


def _turning(ring):
    return 1 if sum(p[0] * q[1] - q[0] * p[1]
                    for p, q in zip(ring, ring[1:] + ring[:1], strict=True)) > 0 else -1  # fmt: skip


def rise(slab, point):
    """How far a sloped floor's top stands above its height at its sloping edge, at a plan
    point (mm; negative where it falls). 0 for a flat floor."""
    if slab.get("vertex_offsets_mm"):  # warped by its vertex heights (a curved ramp)
        from tetragon.floor_falls import warped_height

        return warped_height(slab["outline"], slab["vertex_offsets_mm"], point)
    slope = slab.get("slope")
    if not slope:
        return 0.0
    ring = [tuple(p[:2]) for p in slab["outline"]]
    a, b = ring[slope["edge"]], ring[(slope["edge"] + 1) % len(ring)]
    length = math.dist(a, b)
    # Distance from the edge's line toward the floor's inside (left of an anticlockwise ring).
    across = ((b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])) / length
    return across * _turning(ring) * slope["slope_pct"] / 100


def arrow(slab, size=600.0):
    """A sloped floor's plan arrow, as Revit's slope arrow: from its sloping edge's middle
    across the floor, pointing up the slope (down it where it falls), with its label. None
    for a flat floor. ((tail, head), label, label point)."""
    slope = slab.get("slope")
    offsets = slab.get("vertex_offsets_mm")
    if offsets:
        # Warped (a curved ramp): the arrow from its lowest edge, at its steepest per cent.
        from tetragon.floor_falls import steepest_pct

        ring = [tuple(p[:2]) for p in slab["outline"]]
        n = len(ring)
        edge = min(range(n), key=lambda i: (offsets[i] + offsets[(i + 1) % n],
                                             -math.dist(ring[i], ring[(i + 1) % n])))  # fmt: skip
        slope = {"edge": edge, "slope_pct": steepest_pct(slab["outline"], offsets)}
    if not slope:
        return None
    ring = [tuple(p[:2]) for p in slab["outline"]]
    a, b = ring[slope["edge"]], ring[(slope["edge"] + 1) % len(ring)]
    length = math.dist(a, b)
    nx, ny = (-(b[1] - a[1]) / length * _turning(ring), (b[0] - a[0]) / length * _turning(ring))
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    up = 1 if slope["slope_pct"] > 0 else -1
    tail = (mx + nx * size * 0.4, my + ny * size * 0.4)
    head = (tail[0] + nx * size * up, tail[1] + ny * size * up)
    if up < 0:
        tail, head = (tail[0] + nx * size, tail[1] + ny * size), tail
    # To two decimals, as Revit's slope rounding: a ramp's shared rise gives 4.5918 % flights.
    label = f"{round(abs(slope['slope_pct']), 2):g} %"
    # The label beside the arrow's middle, half its length aside: clear of its shaft.
    aside = size * 0.5
    middle = ((tail[0] + head[0]) / 2, (tail[1] + head[1]) / 2)
    return (tail, head), label, (middle[0] + ny * aside, middle[1] - nx * aside)
