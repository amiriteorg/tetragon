"""Revit's selection of what a live Tetragon floor plan draws but FreeCAD has no objects for: a
click on a grid line, a room separation line or a room's tag selects it, highlighted in Revit's
blue, and Delete (or the Delete key) removes it from the project, saved through the session like
any edit. Esc, or a click anywhere else, lets it go. Only while no tool runs; a click on a grid's
bubble still renames the grid (tetragon_grid_bubbles).
"""

from __future__ import annotations

import math

from PySide import QtCore

Qt = QtCore.Qt
PICK_PIXELS = 8  # how close to a line a click selects it (screen px)
BLUE = (0.0, 0.44, 1.0)  # Revit's selection


def watch(record):
    """Select datums and rooms by a click in this view, if it is a floor plan
    (tetragon_views.register calls it once)."""
    if not record["spec"].get("level"):
        return
    viewport = record["view"].graphicsView().viewport()
    picks = Picks(record, viewport)
    viewport.installEventFilter(picks)
    record["datum_picks"] = picks


def plan_point(record, position):
    """The plan point at the level's height under a click (device px from the bottom)."""
    view = record["view"]
    point = view.getPoint(*position)
    direction = view.getViewDirection()
    if abs(direction[2]) < 1e-6:
        return None
    t = (level_height(record) - point[2]) / direction[2]
    return (point[0] + t * direction[0], point[1] + t * direction[1])


def level_height(record):
    import tetragon_views

    project = tetragon_views.project_of(record) or {}
    storey = next(
        (s for s in project.get("storeys", []) if s["id"] == record["spec"]["level"]), None
    )
    return storey["elevation_mm"] if storey else 0.0


def hit_at(record, position):
    """(kind, record) of what a click selects, or None."""
    import tetragon_views

    from tetragon.view_tools import datum_at, screen_scale

    project = tetragon_views.project_of(record)
    point = plan_point(record, position)
    if not project or point is None:
        return None
    view = record["view"]
    x, y = position
    pixels = round(PICK_PIXELS * screen_scale(view))
    tolerance = math.dist(tuple(view.getPoint(x, y)), tuple(view.getPoint(x + pixels, y)))
    return datum_at(project, record["spec"]["level"], point, tolerance)


class Picks(QtCore.QObject):
    """A floor plan's clicks on its grid lines, room separation lines and room tags: they select
    it and go no further, so FreeCAD neither selects nor navigates. Other clicks pass, and let
    the selection go."""

    BUTTONS = (
        QtCore.QEvent.MouseButtonPress,
        QtCore.QEvent.MouseButtonRelease,
        QtCore.QEvent.MouseButtonDblClick,
    )

    def __init__(self, record, parent):
        super().__init__(parent)
        self.record = record
        self.pressed = None

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down (PySide 6.8 crashes reporting
        # it): say what failed and let the event go on.
        try:
            return self.filtered(widget, event)
        except Exception:
            import traceback

            import FreeCAD as App

            App.Console.PrintError("Tetragon datum selection: " + traceback.format_exc())
            return False

    def filtered(self, widget, event):
        import tetragon_grid_bubbles

        kind = event.type()
        if kind == QtCore.QEvent.KeyPress and event.key() == Qt.Key_Escape:
            clear(self.record)
            return False
        if kind not in self.BUTTONS or event.button() != Qt.LeftButton:
            return False
        if tetragon_grid_bubbles.editable(self.record) is None:
            return False
        ratio = widget.devicePixelRatioF()
        point = event.position()
        # Whole device pixels from the bottom, as Coin counts them: View3D's getPoint takes
        # no fractions.
        position = (round(point.x() * ratio), round((widget.height() - point.y()) * ratio))
        if tetragon_grid_bubbles.bubble_at(self.record, position) is not None:
            return False  # the bubble's: it renames the grid
        if kind == QtCore.QEvent.MouseButtonPress:
            self.pressed = hit_at(self.record, position)
            if self.pressed is None:
                clear(self.record)
                return False
            return True
        if self.pressed is None:
            return False
        if kind == QtCore.QEvent.MouseButtonRelease:
            datum, self.pressed = self.pressed, None
            QtCore.QTimer.singleShot(0, lambda: select(self.record, *datum))
        return True


def select(record, kind, datum):
    """Select a datum or room in this view: highlight it, and let FreeCAD's selection go."""
    import FreeCADGui as Gui
    import tetragon_place
    import tetragon_views
    from pivy import coin

    from tetragon.view_tools import datum_lines, datum_name

    clear(record)
    Gui.Selection.clearSelection()
    z = -record["spec"]["cut"][1] - 0.3 if record["spec"].get("cut") else level_height(record)
    node = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = BLUE
    material.emissiveColor = BLUE
    style = coin.SoDrawStyle()
    style.lineWidth = 3
    for child in (pick, material, style):
        node.addChild(child)
    for line in datum_lines(kind, datum):
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(line), [(x, y, z) for x, y in line])
        shape = coin.SoLineSet()
        shape.numVertices.setValue(len(line))
        group = coin.SoSeparator()
        group.addChild(coords)
        group.addChild(shape)
        node.addChild(group)
    tetragon_views.layers(record["view"])[0].addChild(node)
    record["datum"] = (kind, datum["id"], node)
    tetragon_place.message(
        f"{datum_name(kind, datum)} selected. Delete removes it; Esc lets it go."
    )


def clear(record):
    """Let the selected datum go, if there is one."""
    selected = record.pop("datum", None)
    if selected is None:
        return
    try:
        import tetragon_views

        tetragon_views.layers(record["view"])[0].removeChild(selected[2])
    except Exception:  # the view closed
        pass


def delete_selected(session):
    """Delete (Revit's Delete) for a datum or room selected in the plan in front: remove it from
    the project. False if none is selected there."""
    import tetragon_place
    import tetragon_views

    from tetragon.view_tools import DATUM_FIELDS, datum_name

    record = tetragon_views.active_record()
    if record is None or record.get("datum") is None:
        return False
    kind, datum_id, _ = record["datum"]
    clear(record)
    datum = next(
        (r for r in session.project.get(DATUM_FIELDS[kind], []) if r["id"] == datum_id), None
    )
    if datum is None:
        tetragon_place.message("It is gone already.", error=True)
        return True
    name = datum_name(kind, datum)
    removal = {f"remove_{DATUM_FIELDS[kind]}": [datum_id]}
    session.edit(
        (),
        (),
        f"Delete {name}",
        lambda ok, text: tetragon_place.message(
            text if not ok else f"{name} deleted.", error=not ok
        ),
        **removal,
    )
    return True
