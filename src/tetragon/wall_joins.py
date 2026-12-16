"""How walls join where they meet, as Revit's Wall Joins.

Each end of a wall has a join (Wall.start_join, Wall.end_join):

- "auto": a corner of two walls of one role is mitred; at a corner of two roles the wall of
  lower priority butts against the other, which runs through (see priority).
- "miter": the corner is mitred.
- "butt": this wall stops at the other's face and the other runs through to the outside of
  the corner.
- "none": Revit's Disallow Join. Both walls end square at their end points.

A corner here is two walls meeting end to end, out of line. Where a wall's end meets the middle
of another, or more than one wall, it stops square at its end point and the wall of higher
priority keeps the overlap; "butt" there makes this wall give way whatever the priorities.

Standard library only: the project model, the native builder and the workbench use it. Walls
are records, as a validated wall dumps (joins left out are "auto").
"""

from __future__ import annotations

import math

JOINS = ("auto", "miter", "butt", "none")
ENDS = ("start", "end")
TOLERANCE_MM = 1e-6


def priority(spec):
    """Exterior walls own the junctions they make; between equals the longer wall, then the
    lower id. A lower value takes precedence."""
    return (
        {"exterior": 0, "unspecified": 1, "interior": 2}[spec.get("role", "unspecified")],
        -math.dist(spec["start"], spec["end"]),
        spec["id"],
    )


def join(spec, endpoint):
    return spec.get(f"{endpoint}_join", "auto")


def on_line(point, spec):
    """Whether `point` lies on the wall's centre line, between its ends."""
    ox, oy = spec["start"]
    dx, dy = spec["end"][0] - ox, spec["end"][1] - oy
    t = max(0, min(1, ((point[0] - ox) * dx + (point[1] - oy) * dy) / (dx * dx + dy * dy)))
    return math.dist(point, (ox + t * dx, oy + t * dy)) < TOLERANCE_MM


def end_at(spec, point):
    """The end of the wall at `point` ("start" or "end"), or None."""
    return next((k for k in ENDS if math.dist(point, spec[k]) < TOLERANCE_MM), None)


def in_line(a, b):
    """Whether two walls' centre lines run in one direction (or opposite ones)."""
    ux, uy = (a["end"][i] - a["start"][i] for i in range(2))
    vx, vy = (b["end"][i] - b["start"][i] for i in range(2))
    return abs(ux * vy - uy * vx) <= 1e-8 * math.hypot(ux, uy) * math.hypot(vx, vy)


def corner(a_join, b_join, same_role):
    """How a corner of two walls is made from their ends' joins: "none", "butt" or "miter".

    "none" wins over "butt", and "butt" over "miter"; the project model refuses ends that
    disagree (see problems), so this only decides between an explicit join and "auto".
    """
    joins = (a_join, b_join)
    for how in ("none", "butt", "miter"):
        if how in joins:
            return how
    return "miter" if same_role else "butt"


def yields(spec, other):
    """Whether `other` is cut out of `spec` where they meet: `spec` gives way.

    A wall whose end butts against the other gives way to it; otherwise the wall of lower
    priority does (see priority)."""
    mine = any(join(spec, k) == "butt" and on_line(spec[k], other) for k in ENDS)
    theirs = any(join(other, k) == "butt" and on_line(other[k], spec) for k in ENDS)
    if mine != theirs:
        return mine
    return priority(other) < priority(spec)


def _coexist(a, b, option_sets=None):
    """Whether two wall dicts stand together in some phase and design option."""
    opt_a, opt_b = a.get("design_option"), b.get("design_option")
    if (
        option_sets
        and opt_a
        and opt_b
        and opt_a != opt_b
        and option_sets.get(opt_a) == option_sets.get(opt_b)
    ):
        return False
    return (
        a.get("phase_created", "new") == "existing" and b.get("phase_created", "new") == "existing"
    ) or (
        a.get("phase_demolished", "none") == "none" and b.get("phase_demolished", "none") == "none"
    )


def problems(walls, option_sets=None):
    """What the project model refuses in the walls' explicit joins, as messages.

    `walls` holds (spec, bottom_mm) pairs: walls meet only where their heights overlap and the
    walls coexist in phasing and design options. An explicit join at a free end is kept for
    when a wall meets it."""
    found = []
    for spec, bottom in walls:
        top = bottom + spec["height_mm"]
        for endpoint in ENDS:
            mine = join(spec, endpoint)
            if mine == "auto":
                continue
            point = spec[endpoint]
            met = [
                other
                for other, z in walls
                if other["id"] != spec["id"]
                and _coexist(spec, other, option_sets)
                and min(top, z + other["height_mm"]) - max(bottom, z) > TOLERANCE_MM
                and on_line(point, other)
            ]
            if not met:
                continue
            other = met[0]
            other_end = end_at(other, point) if len(met) == 1 else None
            if other_end and not in_line(spec, other):
                theirs = join(other, other_end)
                if mine == theirs == "butt":
                    found.append(
                        f"Walls {spec['id']} and {other['id']} both butt at their corner: one "
                        "must run through, so set its join to auto"
                    )
                elif theirs not in ("auto", mine):
                    found.append(
                        f"Walls {spec['id']} and {other['id']} meet at a corner with "
                        f"different joins: {mine} and {theirs}"
                    )
            elif mine == "miter":
                found.append(
                    f"Wall {spec['id']}: its {endpoint} does not meet one other wall end to "
                    "end, so it cannot be mitred"
                )
    return list(dict.fromkeys(found))
