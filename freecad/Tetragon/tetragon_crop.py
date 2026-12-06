"""Revit's crop region in a live Tetragon view: while Crop Region Visible is on, drag an edge of
its boundary and the edge follows the cursor; let go, and the view's drawing is saved with its
new crop region (tetragon.view_tools.crop_dragged), cropping the view and its sheet if Crop View
is on. The boundary is drawn by tetragon_views.crop_node. While no tool runs.
"""

from __future__ import annotations

import math

from PySide import QtCore

from tetragon import view_tools

Qt = QtCore.Qt
PIXELS = 8  # how near an edge a press takes it, screen pixels


def watch(record):
    """Drag this view's crop region by its edges (tetragon_views.register calls it once)."""
    viewport = record["view"].graphicsView().viewport()
    drags = Drags(record, viewport)
    viewport.installEventFilter(drags)
    record["crop_drags"] = drags


def edges(record, region):
    """The crop region's four edges as 3D segments, by their index in the region (0 and 1 the
    lows of its two axes, 2 and 3 the highs)."""
    frame = record["crop_frame"]
    a, b, c, d = view_tools.crop_outline(record["spec"]["crop_axes"], region, frame["depth"])[:4]
    # The outline runs (low, low), (high, low), (high, high), (low, high).
    return {0: (a, d), 1: (a, b), 2: (b, c), 3: (d, c)}


def edge_at(record, position):
    """The index of the crop region's edge a press at `position` (device pixels from the bottom,
    as Coin counts them) takes, or None."""
    import FreeCAD as App

    view = record["view"]
    reach = PIXELS * view_tools.screen_scale(view)
    best = None
    for index, (start, end) in edges(record, record["crop_frame"]["region"]).items():
        p = view.getPointOnScreen(App.Vector(*start))
        q = view.getPointOnScreen(App.Vector(*end))
        length = math.dist(p, q)
        if length < 1:
            continue
        t = ((position[0] - p[0]) * (q[0] - p[0]) + (position[1] - p[1]) * (q[1] - p[1])) / (
            length * length
        )
        t = min(1.0, max(0.0, t))
        foot = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
        distance = math.dist(foot, position)
        if distance <= reach and (best is None or distance < best[0]):
            best = (distance, index)
    return best[1] if best else None


def value_at(record, position, edge):
    """Where the cursor is along the dragged edge's axis, in model mm."""
    point = record["view"].getPoint(int(round(position[0])), int(round(position[1])))
    return float(point[record["spec"]["crop_axes"][edge % 2]])


def save(record, region):
    """The view's drawing saved with its crop region dragged."""
    import tetragon_grid_bubbles
    import tetragon_place
    import tetragon_views

    session = tetragon_grid_bubbles.editable(record)
    drawing = tetragon_views.drawing_of(record)
    if session is None or drawing is None:
        tetragon_views.cut(record)  # the boundary back where the drawing has it
        return
    changed = {**drawing, "crop_region_mm": region}
    session.edit(
        (),
        (),
        "Crop Region",
        lambda ok, text: tetragon_place.message(text, error=not ok),
        drawings=[changed],
    )


class Drags(QtCore.QObject):
    """The view's left drags on its crop region's edges: they move the edge and go no further,
    so they neither select nor navigate. Other events pass."""

    def __init__(self, record, parent):
        super().__init__(parent)
        self.record = record
        self.edge = None
        self.region = None

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down: say what failed and let the
        # event go on.
        try:
            return self.filtered(widget, event)
        except Exception:
            import traceback

            import FreeCAD as App

            self.edge = None
            App.Console.PrintError("Tetragon crop region: " + traceback.format_exc())
            return False

    def position(self, widget, event):
        ratio = widget.devicePixelRatioF()
        point = event.position()
        return (point.x() * ratio, (widget.height() - point.y()) * ratio)

    def filtered(self, widget, event):
        import tetragon_grid_bubbles

        kind = event.type()
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            frame = self.record.get("crop_frame")
            if frame is None or tetragon_grid_bubbles.editable(self.record) is None:
                return False
            edge = edge_at(self.record, self.position(widget, event))
            if edge is None:
                return False
            self.edge, self.region = edge, list(frame["region"])
            widget.setCursor(Qt.SizeHorCursor if edge % 2 == 0 else Qt.SizeVerCursor)
            return True
        if self.edge is None:
            return False
        if kind == QtCore.QEvent.MouseMove:
            self.region = self.dragged(widget, event)
            frame = self.record["crop_frame"]
            points = view_tools.crop_outline(
                self.record["spec"]["crop_axes"], self.region, frame["depth"]
            )
            frame["coords"].point.setValues(0, len(points), points)
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            region = self.dragged(widget, event)
            self.edge = None
            widget.unsetCursor()
            if region != list(self.record["crop_frame"]["region"]):
                QtCore.QTimer.singleShot(0, lambda: save(self.record, region))
            return True
        return kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick)

    def dragged(self, widget, event):
        value = value_at(self.record, self.position(widget, event), self.edge)
        return view_tools.crop_dragged(self.record["crop_frame"]["region"], self.edge, value)
