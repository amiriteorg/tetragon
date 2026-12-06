"""Revit's section and elevation markers in a Tetragon floor plan: double-click a section's head
or an elevation's marker, and its view opens, as in Revit. The markers are drawn by
tetragon_views.marker_node, which notes where their heads are; while no tool runs.
"""

from __future__ import annotations

import math

from PySide import QtCore

Qt = QtCore.Qt
MIN_PIXELS = 12  # a head drawn smaller than this still takes a double-click this close


def watch(record):
    """Open views from their markers in this view, if it is a floor plan (tetragon_views.register
    calls it once)."""
    if not record["spec"].get("level"):
        return
    viewport = record["view"].graphicsView().viewport()
    clicks = DoubleClicks(record, viewport)
    viewport.installEventFilter(clicks)
    record["marker_clicks"] = clicks


def marker_at(record, position):
    """The drawing id of the view whose marker head is under a click (device pixels from the
    bottom, as Coin counts them), among the markers the view last drew; or None. A head takes
    its circle and its arrow (1.8 radii out)."""
    import FreeCAD as App

    from tetragon.view_tools import screen_scale

    view = record["view"]
    least = MIN_PIXELS * screen_scale(view)
    best = None
    for drawing_id, heads, size in record.get("view_markers") or ():
        for head in heads:
            middle = view.getPointOnScreen(App.Vector(*head))
            rim = view.getPointOnScreen(App.Vector(head[0] + size, head[1], head[2]))
            reach = max(1.8 * math.dist(middle, rim), least)
            distance = math.dist(middle, position)
            if distance <= reach and (best is None or distance < best[0]):
                best = (distance, drawing_id)
    return best[1] if best else None


def open_view(record, drawing_id):
    """Open the view of a marker's drawing, as a double-click on it does."""
    import FreeCAD as App
    import tetragon_views

    project = tetragon_views.project_of(record) or {}
    drawing = next((d for d in project.get("drawings", []) if d["id"] == drawing_id), None)
    if drawing is None or record["doc"] not in App.listDocuments():
        return None
    return tetragon_views.open_drawing(App.getDocument(record["doc"]), drawing, project)


class DoubleClicks(QtCore.QObject):
    """The view's double-clicks on a marker's head: they open its view and go no further. Other
    events pass, so single clicks select and navigate as before."""

    def __init__(self, record, parent):
        super().__init__(parent)
        self.record = record

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down: say what failed and let the
        # event go on.
        try:
            return self.filtered(widget, event)
        except Exception:
            import traceback

            import FreeCAD as App

            App.Console.PrintError("Tetragon view marker: " + traceback.format_exc())
            return False

    def filtered(self, widget, event):
        import tetragon_place

        if event.type() != QtCore.QEvent.MouseButtonDblClick or event.button() != Qt.LeftButton:
            return False
        if not self.record.get("view_markers") or tetragon_place._state.get("tool") is not None:
            return False
        ratio = widget.devicePixelRatioF()
        point = event.position()
        position = (point.x() * ratio, (widget.height() - point.y()) * ratio)
        drawing_id = marker_at(self.record, position)
        if drawing_id is None:
            return False
        QtCore.QTimer.singleShot(0, lambda: open_view(self.record, drawing_id))
        return True
