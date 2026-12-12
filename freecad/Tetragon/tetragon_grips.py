"""Revit's grips on the one element selected in a live Tetragon model (tetragon.grips):

- blue squares on a wall's ends, an opening's middle and an outline's corners: drag one and a
  blue preview shows the drop, which is saved as one edit (one undo);
- a door's flip arrows: click one to flip the door.

They show beside the selection's temporary dimensions (tetragon_dimensions draws both and
passes the view's mouse events here) while no tool runs, in plans and 3D views seen from
above. Wall ends and corners snap as Revit's do (placing.snap).
"""

from __future__ import annotations

import math

from tetragon import grips, placing

BLUE = (0.0, 0.44, 1.0)
REACH_PIXELS = 12  # a press this near a grip takes it (screen pixels)
ARROW_MM = 360.0  # a flip control's length
HEAD_MM = 90.0


def node(handles, z):
    """The grips as Revit draws them: filled blue squares a fixed size on screen, and a door's
    flip controls as blue double arrows; plus an empty group the drag's preview goes in."""
    from pivy import coin

    root = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor = BLUE
    material.emissiveColor = BLUE
    style = coin.SoDrawStyle()
    style.lineWidth = 2
    root.addChild(material)
    root.addChild(style)
    squares = [g["point"] for g in handles if g["drag"]]
    if squares:
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(squares), [(x, y, z) for x, y in squares])
        markers = coin.SoMarkerSet()
        markers.markerIndex = marker_index()
        group = coin.SoSeparator()
        group.addChild(coords)
        group.addChild(markers)
        root.addChild(group)
    middle = next((g["point"] for g in handles if g["grip"] == "slide"), None)
    for handle in handles:
        origin = handle.get("from") or middle  # what the control points away from
        if handle["drag"] or origin is None:
            continue
        for segment in arrow(origin, handle["point"]):
            root.addChild(polyline([(x, y, z) for x, y in segment]))
    preview = coin.SoSeparator()
    root.addChild(preview)
    return root, preview


def marker_index():
    """FreeCAD's filled square, 11 pixels if it has one, else Coin's 9."""
    from pivy import coin

    try:
        import FreeCADGui as Gui

        return Gui.getMarkerIndex("SQUARE_FILLED", 11)
    except Exception:
        return coin.SoMarkerSet.SQUARE_FILLED_9_9


def arrow(middle, at):
    """A flip control: a double arrow through `at`, pointing away from the opening's middle
    and back, as plan segments."""
    dx, dy = at[0] - middle[0], at[1] - middle[1]
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    half = ARROW_MM / 2
    a = (at[0] - ux * half, at[1] - uy * half)
    b = (at[0] + ux * half, at[1] + uy * half)
    out = [[a, b]]
    for tip, sign in ((b, 1), (a, -1)):
        for turn in (1, -1):
            base = (tip[0] - ux * HEAD_MM * sign, tip[1] - uy * HEAD_MM * sign)
            out.append([tip, (base[0] - uy * HEAD_MM * 0.6 * turn,
                              base[1] + ux * HEAD_MM * 0.6 * turn)])  # fmt: skip
    return out


def polyline(points):
    from pivy import coin

    coords = coin.SoCoordinate3()
    coords.point.setValues(0, len(points), points)
    line = coin.SoLineSet()
    line.numVertices.setValue(len(points))
    group = coin.SoSeparator()
    group.addChild(coords)
    group.addChild(line)
    return group


def plan_point(view, position, z):
    """The plan point under a press at `position` (device pixels from the bottom), on the
    plane at height z; None in a view along it."""
    x, y = position
    point = view.getPoint(int(round(x)), int(round(y)))
    direction = view.getViewDirection()
    if abs(direction[2]) < 1e-6:
        return None
    t = (z - point[2]) / direction[2]
    return (point[0] + t * direction[0], point[1] + t * direction[1])


def reach_mm(view, position):
    from tetragon.view_tools import screen_scale

    x, y = int(round(position[0])), int(round(position[1]))
    pixels = round(REACH_PIXELS * screen_scale(view))
    a, b = view.getPoint(x, y), view.getPoint(x + pixels, y)
    return math.dist(tuple(a), tuple(b))


def press(shown, position):
    """Take the grip under a press, if any: True when the press is the grips'."""
    point = plan_point(shown["view"], position, shown["z"])
    if point is None:
        return False
    elements = shown["session"].project["elements"]
    grip = grips.grip_at(elements, shown["element"], point, reach_mm(shown["view"], position))
    if grip is None:
        return False
    shown["drag"] = {"grip": grip, "records": [], "moved": False, "start": point}
    return True


def snapped(shown, grip, point, position):
    """Where a dragged wall end or corner lands, snapped to other walls as Revit snaps; an
    opening's middle isn't snapped."""
    if grip["grip"] == "slide":
        return point
    element = shown["element"]
    project = shown["session"].project
    walls = [e for e in project["elements"] if e["kind"] == "wall" and e["id"] != element["id"]
             and e.get("storey") == element.get("storey")]  # fmt: skip
    tolerance = reach_mm(shown["view"], position)
    found, _ = placing.snap(point, walls, tolerance, None, project.get("grids", []))
    return found


def move(shown, position):
    """The drag's preview at the cursor."""
    drag = shown.get("drag")
    if drag is None or not drag["grip"]["drag"]:
        return
    point = plan_point(shown["view"], position, shown["z"])
    if point is None:
        return
    if (
        not drag["moved"]
        and math.dist(point, drag["start"]) < reach_mm(shown["view"], position) / 3
    ):
        return  # a click, so far
    drag["moved"] = True
    point = snapped(shown, drag["grip"], point, position)
    preview = shown["preview"]
    preview.removeAllChildren()
    try:
        drag["records"] = grips.dragged(
            shown["session"].project["elements"], shown["element"], drag["grip"], point
        )
        drag["error"] = None
    except ValueError as exc:
        drag["records"], drag["error"] = [], str(exc)
        import tetragon_place

        tetragon_place.message(str(exc), error=True)
        return
    lines = grips.preview(shown["session"].project["elements"], drag["records"])
    for line in lines:
        preview.addChild(polyline([(x, y, shown["z"] + 2) for x, y in line]))


def release(shown, position):
    """Drop the grip: save what the drag changed, or flip the door a control was clicked on."""
    import tetragon_place

    drag = shown.get("drag")
    if drag is None:
        return
    if drag["grip"]["drag"]:
        move(shown, position)  # the drop where the button came up
    shown["drag"] = None
    shown["preview"].removeAllChildren()
    grip, element = drag["grip"], shown["element"]
    elements = shown["session"].project["elements"]
    try:
        if not grip["drag"]:
            records = grips.dragged(elements, element, grip, drag["start"])
            label = {"flip_facing": "Flip Facing: ", "flip_hand": "Flip Hand: ",
                     "flip_wall": "Flip Wall: "}[grip["grip"]]  # fmt: skip
        else:
            if drag.get("error"):
                return
            records = drag["records"]
            label = "Drag: "
    except ValueError as exc:
        tetragon_place.message(str(exc), error=True)
        return
    if not records:
        return
    why = placing.pin_refusal(elements, records)
    if why:  # Revit's Pin: a pinned element's grips don't move it
        tetragon_place.message(f"{why}.", error=True)
        return
    shown["session"].edit(
        records,
        (),
        label + (element.get("name") or element["id"]),
        lambda ok, text: tetragon_place.message(text, error=not ok),
    )
