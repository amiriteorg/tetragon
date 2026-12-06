"""Revit's Project North for a model made from the map: local axes square to the building.

A building's walls seldom run along the map grid. With the model's axes on the grid, its plans
stand askew on the sheet and its elevations and sections, which look along the axes, see the
facades at a slant. Revit draws on Project North, turned from True North to the building; here
the model turns about its origin by the main walls' angle and the site's north angle turns back
by as much (tetragon.coordinates.model_to_map), so everything keeps its place on the map and the
sheets' north mark shows the turn.
"""

import math

from tetragon.placing import rotated_all

SQUARE_WITHIN_DEG = 0.5  # axes this close to the main walls stay as they are


def fold(degrees):
    """An angle as a direction of square walls: in (-45, 45]."""
    folded = math.fmod(degrees, 90)
    if folded > 45:
        folded -= 90
    elif folded <= -45:
        folded += 90
    return folded


def main_direction(ring, within_deg=3.0):
    """The direction of a plan outline's main walls, degrees anticlockwise from the x axis in
    (-45, 45]: of its edges' directions (square ones counting as one), the one with the most
    outline length within `within_deg` of it, refined to their length-weighted mean. A wing at
    another angle doesn't pull it."""
    points = [tuple(p[:2]) for p in ring]
    if len(points) > 1 and points[0] == points[-1]:
        points = points[:-1]
    edges = []
    for a, b in zip(points, points[1:] + points[:1], strict=True):
        length = math.dist(a, b)
        if length > 0:
            edges.append((fold(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))), length))
    if not edges:
        return 0.0

    def support(direction):
        return sum(length for d, length in edges if abs(fold(d - direction)) <= within_deg)

    best = max((d for d, _ in edges), key=support)
    near = [(fold(d - best), length) for d, length in edges if abs(fold(d - best)) <= within_deg]
    return round(fold(best + sum(d * w for d, w in near) / sum(w for _, w in near)), 4)


def squared(project, degrees):
    """`project` (a dict, as Project.model_dump gives it) with its local axes turned `degrees`
    anticlockwise: its model turned about the origin by -`degrees` and its site's
    north_angle_deg turned by +`degrees`, so every element keeps its place on the map. Outline
    roofs take the turn into their outline (rotation_deg stays 0); rectangular roofs,
    balconies and stair runs into rotation_deg. Rooms, grids and room separators turn too.

    For a model made from the map, before its views exist: sections and elevations look along
    the axes and can't turn with it, so drawings and model-calibrated references are refused."""
    if project.get("drawings") or project.get("sheets"):
        raise ValueError("Turn the axes before making views: sections and elevations can't turn")
    if any(reference.get("calibration") for reference in project.get("references", [])):
        raise ValueError("A reference calibrated to the model can't turn with it")
    a = math.radians(-degrees)
    cos, sin = math.cos(a), math.sin(a)

    def turn(x, y):
        return [round(x * cos - y * sin, 3), round(x * sin + y * cos, 3)]

    elements = project.get("elements", [])
    outline_roofs = {
        e["id"] for e in elements if e["kind"] == "roof" and e.get("roof_type") == "outline"
    }
    others = [e["id"] for e in elements if e["id"] not in outline_roofs]
    turned = {e["id"]: e for e in rotated_all(elements, others, (0, 0), -degrees)}
    out = []
    for element in elements:
        if element["id"] in outline_roofs:
            # Its outline is measured from origin, turned by rotation_deg: the whole turn goes
            # into the outline's points.
            r = math.radians(element.get("rotation_deg", 0) - degrees)
            rc, rs = math.cos(r), math.sin(r)
            element = dict(
                element,
                origin=turn(*element.get("origin", (0, 0))),
                rotation_deg=0,
                outline=[
                    [round(x * rc - y * rs, 3), round(x * rs + y * rc, 3)]
                    for x, y in element["outline"]
                ],
            )
        out.append(turned.get(element["id"], element))
    site = dict(project.get("site") or {})
    site["north_angle_deg"] = round((site.get("north_angle_deg") or 0) + degrees, 6)
    rooms = [
        dict(
            room,
            outline=[turn(*p) for p in room["outline"]],
            label_position=turn(*room["label_position"]) if room.get("label_position") else None,
        )
        for room in project.get("rooms", [])
    ]
    lines = {
        key: [
            dict(line, start=turn(*line["start"]), end=turn(*line["end"]))
            for line in project.get(key, [])
        ]
        for key in ("grids", "room_separators")
    }
    return dict(project, elements=out, site=site, rooms=rooms, **lines)
