"""Revit's grips: the handles a selected element shows for editing it by dragging.

- A wall has a grip at each end. Dragging one moves that end. A wall joined end to end there
  moves its own end with it, so the corner stays a corner. A wall T-joined into this wall runs
  to its new centre line. Openings stay where they are.
- A door or window has a grip at its middle. Dragging it slides the opening along its wall.
- A door has two flip controls: Flip Facing, beyond the face it opens to, and Flip Hand, past
  its hinge jamb. Clicking one flips the door (placing.flipped). A wall has one beyond its
  exterior face: clicking it turns the wall round (placing.wall_flipped).
- A floor, ceiling or footprint roof has a grip at each corner. Dragging one moves that corner
  (placing.boundary_edited).

Plain data in and out (plan points in mm, element records), so the workbench's drags
(tetragon_grips) and the tests share it.
"""

from __future__ import annotations

import math

from tetragon import placing

FLIP_MM = 300.0  # how far beyond its face or jamb a door's flip control stands
MIN_WALL_MM = 100.0


def grips(elements, element):
    """The grips of one selected element: [{"grip": name, "point": (x, y), "drag": bool}].
    Names: "start" and "end" (a wall's ends), "slide" (an opening's middle), "flip_facing" and
    "flip_hand" (a door's controls, clicked, not dragged), "corner:<i>" (an outline's corner)."""
    kind = element["kind"]
    if kind == "wall":
        from tetragon.wall_arcs import at, length

        # Revit's wall flip arrows, beyond its exterior face (local -y) at its middle.
        (mx, my), (tx, ty) = at(element, length(element) / 2)
        reach = element["thickness_mm"] / 2 + FLIP_MM
        flip = {"grip": "flip_wall", "drag": False, "from": (mx, my),
                "point": (mx + ty * reach, my - tx * reach)}  # fmt: skip
        return [*({"grip": end, "point": tuple(element[end][:2]), "drag": True}
                  for end in ("start", "end")), flip]  # fmt: skip
    if kind in ("door", "window"):
        from tetragon.wall_arcs import local_host

        host = next((e for e in elements if e["id"] == element.get("host")), None)
        if host is None or host["kind"] != "wall":
            return []
        host = local_host(host, element)  # a curved wall's tangent at the opening
        ux, uy, _ = placing._unit(host)
        middle = element["offset_mm"] + element["width_mm"] / 2
        x, y = host["start"][0] + ux * middle, host["start"][1] + uy * middle
        out = [{"grip": "slide", "point": (x, y), "drag": True}]
        if kind == "door":
            # A door opens to its wall's interior (local +y, the left of start to end) unless
            # it swings out.
            side = 1 if element.get("swing", "in") == "in" else -1
            reach = host["thickness_mm"] / 2 + FLIP_MM
            out.append({"grip": "flip_facing", "drag": False,
                        "point": (x - uy * reach * side, y + ux * reach * side)})  # fmt: skip
            hinge = -1 if element.get("hinge", "left") == "left" else 1
            along = element["width_mm"] / 2 + FLIP_MM
            out.append({"grip": "flip_hand", "drag": False,
                        "point": (x + ux * along * hinge, y + uy * along * hinge)})  # fmt: skip
        return out
    ring = outline(element)
    return [{"grip": f"corner:{i}", "point": p, "drag": True} for i, p in enumerate(ring)]


def outline(element):
    """A floor's, ceiling's or footprint roof's corners in plan; [] for anything else."""
    if element["kind"] in ("slab", "ceiling") and element.get("outline"):
        return [tuple(p[:2]) for p in element["outline"]]
    if element["kind"] == "roof" and element.get("roof_type") == "outline":
        return placing.footprint(element)
    return []


def grip_at(elements, element, point, reach):
    """The grip of the element nearest a plan point within `reach` mm, or None."""
    best = None
    for grip in grips(elements, element):
        distance = math.dist(grip["point"], point[:2])
        if distance <= reach and (best is None or distance < best[0]):
            best = (distance, grip)
    return best[1] if best else None


def dragged(elements, element, grip, point):
    """The records that change when `grip` of `element` is dropped at a plan point; [] when
    nothing moves. A ValueError says why a drop can't be made."""
    point = placing.tidy(point)
    name = grip if isinstance(grip, str) else grip["grip"]
    if name in ("start", "end"):
        return _wall_end(elements, element, name, point)
    if name == "slide":
        return _slide(elements, element, point)
    if name in ("flip_facing", "flip_hand"):
        return placing.flipped(elements, [element["id"]], name.removeprefix("flip_"))
    if name == "flip_wall":
        return placing.wall_flipped(elements, element)
    if name.startswith("corner:"):
        ring = [list(p) for p in outline(element)]
        index = int(name.split(":")[1])
        if not 0 <= index < len(ring):
            raise ValueError(f"No corner {index}")
        if math.dist(ring[index], point) < 0.05:
            return []
        ring[index] = list(point)
        if len(ring) > 2 and any(math.dist(ring[index], ring[j]) < 1
                                 for j in ((index - 1) % len(ring), (index + 1) % len(ring))):  # fmt: skip
            raise ValueError("Two corners would meet: drag the corner elsewhere")
        return [placing.boundary_edited(element, ring, list(range(len(ring))))]
    raise ValueError(f"No grip {name}")


def _wall_end(elements, wall, end, point):
    other_end = "end" if end == "start" else "start"
    if math.dist(wall[end][:2], point) < 0.05:
        return []
    if math.dist(wall[other_end][:2], point) < MIN_WALL_MM:
        raise ValueError(f"Wall {wall['id']} would be shorter than {MIN_WALL_MM:.0f}")
    record = {**wall, end: list(point)}
    out = [record]
    # The dragged wall's openings stay where they are (as Revit's); one that no longer fits
    # refuses the drag.
    out += placing.openings_kept(elements, wall, record)
    corner, fixed = tuple(wall[end][:2]), tuple(wall[other_end][:2])
    partners = []
    for other in elements:
        if other["kind"] != "wall" or other["id"] == wall["id"]:
            continue
        if other.get("storey") != wall.get("storey"):
            continue
        for side in ("start", "end"):
            if math.dist(other[side][:2], corner) <= placing.JOIN_MM:
                partners.append((other, side))
    taken = {wall["id"]}
    for other, side in partners:  # the corner's other walls: their end goes with it
        moved = {**other, side: list(point)}
        if math.dist(moved["start"][:2], moved["end"][:2]) < MIN_WALL_MM:
            raise ValueError(f"Wall {other['id']} would be shorter than {MIN_WALL_MM:.0f}")
        out.append(moved)
        out += placing.openings_kept(elements, other, moved)
        taken.add(other["id"])
    # Walls T-joined into the dragged wall's length run to its new centre line; those at its
    # ends are the corner's (above) or stay with the end that stays.
    by_id = {e["id"]: e for e in elements}
    for other, side in placing.joined(elements, wall):
        if other["id"] in taken or any(
            math.dist(other[side][:2], p) <= placing.JOIN_MM for p in (corner, fixed)
        ):
            continue
        meet = placing.line_crossing(other, record)
        if meet is None:
            continue
        stretched = {**by_id[other["id"]], side: list(placing.tidy(meet))}
        if stretched == by_id[other["id"]]:
            continue
        if math.dist(stretched["start"][:2], stretched["end"][:2]) < MIN_WALL_MM:
            raise ValueError(f"Wall {other['id']} would be shorter than {MIN_WALL_MM:.0f}")
        out.append(stretched)
        out += placing.openings_kept(elements, other, stretched)
        taken.add(other["id"])
    return out


def _slide(elements, opening, point):
    host = next((e for e in elements if e["id"] == opening.get("host")), None)
    if host is None:
        raise ValueError(f"{opening['id']} has no wall to slide along")
    from tetragon import wall_arcs

    along = wall_arcs.along(host, point)
    length = wall_arcs.length(host)
    offset = round(along - opening["width_mm"] / 2, 1)
    offset = min(max(offset, 0.0), length - opening["width_mm"])
    if offset < 0:
        raise ValueError(f"{opening['id']} is wider than its wall")
    if abs(offset - opening["offset_mm"]) < 0.05:
        return []
    return [{**opening, "offset_mm": offset}]


def preview(elements, records):
    """Plan lines that show the records as a drop would leave them, for the drag's preview:
    a wall's centre line, an opening's span on its wall, an outline's ring."""
    by_id = {e["id"]: e for e in elements}
    for record in records:
        if record["kind"] == "wall":
            by_id[record["id"]] = record
    lines = []
    for record in records:
        if record["kind"] == "wall":
            lines.append([tuple(record["start"][:2]), tuple(record["end"][:2])])
        elif record["kind"] in ("door", "window"):
            host = by_id.get(record.get("host"))
            if host is None:
                continue
            ux, uy, _ = placing._unit(host)
            a, b = record["offset_mm"], record["offset_mm"] + record["width_mm"]
            nx, ny = -uy * host["thickness_mm"] / 2, ux * host["thickness_mm"] / 2
            sx, sy = host["start"][:2]
            corners = [(sx + ux * s + nx * h, sy + uy * s + ny * h)
                       for s, h in ((a, -1), (b, -1), (b, 1), (a, 1), (a, -1))]  # fmt: skip
            lines.append(corners)
        else:
            ring = outline(record)
            if ring:
                lines.append([*ring, ring[0]])
    return lines
