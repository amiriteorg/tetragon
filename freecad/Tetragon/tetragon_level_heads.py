"""Revit's level head in a live Tetragon section or elevation: click a level's head (its name and
height at the end of its line), and its name and elevation open for editing in place. Enter saves
them (tetragon.placing.level_edited): renamed, the level's floor plans named after it follow;
moved, its floor plans and the walls up to it move with it. Esc leaves it. While no tool runs.
"""

from __future__ import annotations

from PySide import QtCore, QtGui

Qt = QtCore.Qt
HORIZONTAL = ((0, 1, 0), (0, -1, 0), (1, 0, 0), (-1, 0, 0))


def watch(record):
    """Edit levels by their heads in this view, if it is a section or elevation
    (tetragon_views.register calls it once)."""
    if tuple(record["spec"]["direction"]) not in HORIZONTAL:
        return
    viewport = record["view"].graphicsView().viewport()
    clicks = Clicks(record, viewport)
    viewport.installEventFilter(clicks)
    record["head_clicks"] = clicks


def label_box(record, point, label):
    """Where a head's label lies on screen, device pixels from the bottom: (its middle x, y,
    half its width). It ends at its point and stands on it (tetragon_views.datum_node); its
    width is estimated from its letters."""
    import FreeCAD as App
    import tetragon_views

    font = tetragon_views.LEVEL_HEAD_FONT
    x, y = record["view"].getPointOnScreen(App.Vector(*point))
    half = max(30, len(label) * font * 0.3 + 6)
    return x - half, y + font / 2, half


def head_at(record, position):
    """The storey id of the level whose head is under a click (device pixels from the bottom,
    as Coin counts them), among the heads the view last drew; or None."""
    import tetragon_views

    font = tetragon_views.LEVEL_HEAD_FONT
    best = None
    for storey_id, point, label in record.get("level_heads") or ():
        x, y, half = label_box(record, point, label)
        dx, dy = position[0] - x, position[1] - y
        if abs(dx) <= half + font / 2 and abs(dy) <= font:
            distance = abs(dx) + abs(dy)
            if best is None or distance < best[0]:
                best = (distance, storey_id)
    return best[1] if best else None


class Clicks(QtCore.QObject):
    """The view's mouse clicks on a level's head: they open its editor and go no further, so
    they neither select nor navigate. Other clicks pass."""

    BUTTONS = (
        QtCore.QEvent.MouseButtonPress,
        QtCore.QEvent.MouseButtonRelease,
        QtCore.QEvent.MouseButtonDblClick,
    )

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

            App.Console.PrintError("Tetragon level head: " + traceback.format_exc())
            return False

    def filtered(self, widget, event):
        import tetragon_grid_bubbles

        if event.type() not in self.BUTTONS or event.button() != Qt.LeftButton:
            return False
        if not self.record.get("level_heads"):
            return False
        ratio = widget.devicePixelRatioF()
        point = event.position()
        position = (point.x() * ratio, (widget.height() - point.y()) * ratio)
        storey_id = head_at(self.record, position)
        if storey_id is None or tetragon_grid_bubbles.editable(self.record) is None:
            return False
        if event.type() == QtCore.QEvent.MouseButtonRelease:
            QtCore.QTimer.singleShot(0, lambda: edit(self.record, storey_id))
        return True


class Field(QtGui.QLineEdit):
    """One of the head's two boxes: Enter saves both, Esc leaves them."""

    cancelled = QtCore.Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)


class HeadEditor(QtGui.QFrame):
    """The level's name and elevation in two boxes over its head, as Revit edits them there."""

    def __init__(self, parent, name, head_mm):
        super().__init__(parent)
        self.setObjectName("TetragonLevelHead")
        self.setFrameShape(QtGui.QFrame.Box)
        self.setAutoFillBackground(True)
        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(4)
        self.name = Field(name)
        self.name.setAccessibleName("Level name")
        self.elevation = Field(f"{head_mm / 1000:+.3f}")
        self.elevation.setAccessibleName("Level elevation")
        self.elevation.setToolTip("Elevation in metres, as the head shows it")
        self.elevation.setAlignment(Qt.AlignRight)
        layout.addWidget(self.name, 3)
        layout.addWidget(self.elevation, 2)
        layout.addWidget(QtGui.QLabel("m"))


def edit(record, storey_id):
    """The editor over a level's head, holding its name and elevation."""
    import tetragon_views

    head = next((h for h in record.get("level_heads") or () if h[0] == storey_id), None)
    project = tetragon_views.project_of(record) or {}
    storey = next((s for s in project.get("storeys", []) if s["id"] == storey_id), None)
    if head is None or storey is None:
        return
    clear(record)
    view = record["view"]
    viewport = view.graphicsView().viewport()
    ratio = viewport.devicePixelRatioF()
    x, y, _ = label_box(record, head[1], head[2])
    level = storey["elevation_mm"] + storey.get("finished_floor_offset_mm", 0)
    box = HeadEditor(viewport, storey["name"], level)
    width = 230
    box.setGeometry(
        round(x / ratio - width / 2), round(viewport.height() - y / ratio - 14), width, 28
    )
    for field in (box.name, box.elevation):
        field.returnPressed.connect(lambda: commit(record, storey_id, box))
        field.cancelled.connect(lambda: clear(record))
    record["head_editor"] = box
    box.show()
    box.name.setFocus()
    box.name.selectAll()


def clear(record):
    box = record.pop("head_editor", None)
    if box is not None:
        try:
            box.deleteLater()
        except RuntimeError:  # the view closed and took it with it
            pass


def commit(record, storey_id, box):
    """Enter in the editor: save the level under its new name and height, or say why not."""
    import tetragon_grid_bubbles
    import tetragon_place

    from tetragon import placing
    from tetragon.view_tools import head_elevation

    session = tetragon_grid_bubbles.editable(record)
    if session is None:
        clear(record)
        return
    try:
        head_mm = head_elevation(box.elevation.text())
    except ValueError as exc:
        tetragon_place.message(f"Enter {exc}.", error=True)
        return
    try:
        edit = placing.level_edited(session.project, storey_id, box.name.text(), head_mm)
    except ValueError as exc:
        tetragon_place.message(f"{exc}.", error=True)
        return
    clear(record)
    if not edit["storeys"]:
        return
    storey = next(s for s in edit["storeys"] if s["id"] == storey_id)
    level = storey["elevation_mm"] + storey.get("finished_floor_offset_mm", 0)
    session.edit(
        edit["elements"],
        (),
        f"{storey['name']} at {level / 1000:+.2f}",
        lambda ok, text: tetragon_place.message(text, error=not ok),
        drawings=edit["drawings"],
        storeys=edit["storeys"],
    )
