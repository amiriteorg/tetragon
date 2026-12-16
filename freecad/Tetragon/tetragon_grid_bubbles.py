"""Revit's grid bubble in a live Tetragon view: click a grid's bubble, type its new name and press
Enter, and the grid is renamed (tetragon.grids.renamed), saved through the session like any edit;
Esc leaves it. Revit edits a selected grid's name in its bubble; Tetragon's grids are no FreeCAD
objects to select, so a click on the bubble opens the box. In plans, sections and elevations
alike, while no tool runs.
"""

from __future__ import annotations

import math

from PySide import QtCore

Qt = QtCore.Qt
MIN_PIXELS = 12  # a bubble drawn smaller than this still takes a click this close (screen px)


def watch(record):
    """Rename grids by their bubbles in this view (tetragon_views.register calls it once)."""
    viewport = record["view"].graphicsView().viewport()
    clicks = Clicks(record, viewport)
    viewport.installEventFilter(clicks)
    record["bubble_clicks"] = clicks


def bubble_at(record, position):
    """The name of the grid whose bubble is under a click (device pixels from the bottom, as
    Coin counts them), among the marks the view last drew (tetragon_views.datum_node); or None."""
    import FreeCAD as App
    import tetragon_views

    from tetragon.view_tools import screen_scale

    view = record["view"]
    least = MIN_PIXELS * screen_scale(view)
    best = None
    for _, _, centre, name in record.get("grid_marks") or ():
        middle = view.getPointOnScreen(App.Vector(*centre))
        # The bubble's radius on screen: along whichever model axis the view shows it in.
        radius = max(
            math.dist(middle, view.getPointOnScreen(App.Vector(*rim)))
            for rim in (
                [c + tetragon_views.GRID_BUBBLE * (axis == k) for k, c in enumerate(centre)]
                for axis in range(3)
            )
        )
        distance = math.dist(middle, position)
        if distance <= max(radius, least) and (best is None or distance < best[0]):
            best = (distance, name)
    return best[1] if best else None


def editable(record):
    """The session of the live model this view shows, if it can take an edit and no tool
    runs (a tool's clicks are its own); else None."""
    import FreeCAD as App
    import tetragon_place

    if tetragon_place._state.get("tool") is not None:
        return None
    if record["doc"] not in App.listDocuments():
        return None
    session = tetragon_place.session_for(App.getDocument(record["doc"]))
    return session if session is not None and session.can_edit() else None


class Clicks(QtCore.QObject):
    """The view's mouse clicks on a grid's bubble: they open its name's edit box and go no
    further, so they neither select nor navigate. Other clicks pass."""

    BUTTONS = (
        QtCore.QEvent.MouseButtonPress,
        QtCore.QEvent.MouseButtonRelease,
        QtCore.QEvent.MouseButtonDblClick,
    )

    def __init__(self, record, parent):
        super().__init__(parent)
        self.record = record

    def eventFilter(self, widget, event):
        try:
            if event.type() not in self.BUTTONS or event.button() != Qt.LeftButton:
                return False
            if not self.record.get("grid_marks"):
                return False
            ratio = widget.devicePixelRatioF()
            point = event.position()
            position = (point.x() * ratio, (widget.height() - point.y()) * ratio)
            name = bubble_at(self.record, position)
            if name is None or editable(self.record) is None:
                return False
            if event.type() == QtCore.QEvent.MouseButtonRelease:
                QtCore.QTimer.singleShot(0, lambda: edit(self.record, name))
            return True
        except Exception as exc:
            import FreeCAD as App

            App.Console.PrintError(f"Tetragon grid bubble filter error: {exc}\n")
            return False


def edit(record, name):
    """The edit box over grid `name`'s bubble, holding its name."""
    import FreeCAD as App
    import tetragon_dimensions

    mark = next((m for m in record.get("grid_marks") or () if m[3] == name), None)
    if mark is None:
        return
    clear(record)
    view = record["view"]
    viewport = view.graphicsView().viewport()
    ratio = viewport.devicePixelRatioF()
    sx, sy = view.getPointOnScreen(App.Vector(*mark[2]))
    box = tetragon_dimensions.Editor(viewport)
    box.setAccessibleName("Grid name")
    box.setText(name)
    width = 70
    box.setGeometry(
        round(sx / ratio - width / 2), round(viewport.height() - sy / ratio - 12), width, 24
    )
    box.returnPressed.connect(lambda: commit(record, name, box.text()))
    box.cancelled.connect(lambda: clear(record))
    record["grid_editor"] = box
    box.show()
    box.setFocus()
    box.selectAll()


def clear(record):
    box = record.pop("grid_editor", None)
    if box is not None:
        try:
            box.deleteLater()
        except RuntimeError:  # the view closed and took it with it
            pass


def commit(record, name, text):
    """Enter in the edit box: save the grid under its new name, or say why not."""
    import tetragon_place

    from tetragon.grids import renamed

    session = editable(record)
    if session is None:
        clear(record)
        return
    try:
        grid = renamed(session.project.get("grids", []), name, text)
    except ValueError as exc:
        tetragon_place.message(f"{exc}.", error=True)
        return
    clear(record)
    if grid["name"] == name:
        return
    session.edit(
        (),
        (),
        f"Grid {name} renamed {grid['name']}",
        lambda ok, text: tetragon_place.message(text, error=not ok),
        grids=[grid],
    )
