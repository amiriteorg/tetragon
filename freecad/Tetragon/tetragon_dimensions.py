"""Revit's temporary dimensions on a selected wall, door or window in a live Tetragon model;
and a stair selected whole, whichever of its parts is clicked.

Select one, and blue dimensions show to the walls beside it (tetragon.placing's
selection_dimensions). Click a number, type a new one and press Enter: the element moves there
(placing.dimension_edit), saved through the session like any edit. They show in plans and 3D
views while no tool runs, and follow each revision.
"""

from __future__ import annotations

import math

from PySide import QtCore, QtGui

from tetragon import placing

Qt = QtCore.Qt
BLUE = (0.0, 0.44, 1.0)
LINE = (0.35, 0.6, 1.0)
LABEL_PIXELS = 28  # a click this close to a number edits it (screen pixels)
TICK_MM = 150.0
LABEL_LIFT_MM = 120.0
_state = {"observer": None, "shown": None, "pending": False}


def watch():
    """Follow the selection (once): its temporary dimensions show in the active view."""
    if _state["observer"] is not None:
        return
    import FreeCADGui as Gui

    class Selection:
        def _later(self, *_):
            later()

        addSelection = removeSelection = setSelection = clearSelection = _later

    _state["observer"] = Selection()
    Gui.Selection.addObserver(_state["observer"])
    area = Gui.getMainWindow().findChild(QtGui.QMdiArea)
    if area is not None:
        area.subWindowActivated.connect(lambda _: later())


def later():
    """Refresh once the selection settles: one change can come as several events."""
    if not _state["pending"]:
        _state["pending"] = True
        QtCore.QTimer.singleShot(0, refresh)


def selected():
    """(session, view, element) for one Tetragon element selected in the active live model,
    in a plan or 3D view, while no tool runs; else None."""
    import FreeCAD as App
    import FreeCADGui as Gui
    import tetragon_live
    import tetragon_place

    if tetragon_place._state.get("tool") is not None:
        return None
    doc = App.ActiveDocument
    session = tetragon_place.session_for(doc)
    if session is None or not session.can_edit():
        return None
    gui = Gui.getDocument(doc.Name)
    view = gui.activeView() if gui is not None else None
    if view is None or not hasattr(view, "getSceneGraph"):
        return None
    if abs(view.getViewDirection()[2]) < 0.1:  # sections and elevations: not yet
        return None
    ids = tetragon_live.FreeCADView().selected_ids(doc.Name)
    if len(ids) != 1:
        return None
    element = next((e for e in session.project["elements"] if e["id"] == ids[0]), None)
    if element is None:
        return None
    return session, view, element


def whole_stairs():
    """A click on a stair's tread selects the stair, as Revit selects a stair element: its
    other parts (stair_<n>_…, tetragon.placing.stairs) join the selection. True if any did."""
    import FreeCAD as App
    import FreeCADGui as Gui
    import tetragon_live
    import tetragon_place

    doc = App.ActiveDocument
    session = tetragon_place.session_for(doc)
    if session is None:
        return False
    ids = set(tetragon_live.FreeCADView().selected_ids(doc.Name))
    chosen = {placing.stair_of(id) for id in ids} - {None}
    if not chosen:
        return False
    groups = placing.stairs(session.project["elements"])
    missing = {id for stair in chosen for id in groups.get(stair, ()) if id not in ids}
    objects = [o for o in doc.Objects if getattr(o, "TetragonId", None) in missing]
    for obj in objects:
        Gui.Selection.addSelection(doc.Name, obj.Name)
    return bool(objects)


def refresh():
    _state["pending"] = False
    clear()
    try:
        if whole_stairs():
            return  # the selection changes again: this runs once more
        found = selected()
    except (ImportError, RuntimeError, AttributeError):
        return
    if found is None:
        return
    session, view, element = found
    import tetragon_grips

    from tetragon import grips

    dims = placing.selection_dimensions(session.project["elements"], element)
    handles = grips.grips(session.project["elements"], element)
    if not dims and not handles:
        return
    storeys = session.project["storeys"]
    storey = next((s for s in storeys if s["id"] == element.get("storey")), storeys[0])
    z = storey["elevation_mm"] + 5
    node = drawing(dims, z)
    grip_node, preview = tetragon_grips.node(handles, z)
    node.addChild(grip_node)  # Revit's grips, over the temporary dimensions
    import tetragon_views

    # In the view's overlay, ahead of a plan's clip planes (tetragon_views.layers).
    tetragon_views.layers(view)[0].addChild(node)
    # A click on a number goes to its edit box, not to FreeCAD: Coin's event callbacks see the
    # press but not the release, on which FreeCAD selects what lies under the cursor.
    viewport = view.graphicsView().viewport()
    clicks = Clicks(viewport)
    viewport.installEventFilter(clicks)
    _state["shown"] = {
        "session": session,
        "view": view,
        "element": element,
        "dims": dims,
        "z": z,
        "node": node,
        "clicks": clicks,
        "editor": None,
        "preview": preview,
        "drag": None,
    }


def clear():
    shown, _state["shown"] = _state["shown"], None
    if shown is None:
        return
    try:
        import tetragon_views

        tetragon_views.layers(shown["view"])[0].removeChild(shown["node"])
    except Exception:  # the view closed
        pass
    try:
        shown["clicks"].parent().removeEventFilter(shown["clicks"])
        shown["clicks"].deleteLater()
        if shown.get("editor") is not None:
            shown["editor"].deleteLater()
    except RuntimeError:  # the view closed and took them with it
        pass


def drawing(dims, z):
    """The dimensions as Revit draws temporary ones: thin blue lines with witness ticks, the
    numbers in blue, over the model."""
    from pivy import coin

    root = coin.SoAnnotation()  # drawn last, over walls and floors
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    root.addChild(pick)
    lines = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor = LINE
    material.emissiveColor = LINE
    style = coin.SoDrawStyle()
    style.lineWidth = 2  # device pixels: one point on a Retina screen
    lines.addChild(material)
    lines.addChild(style)
    points = []
    for dim in dims:
        (x0, y0), (x1, y1) = dim["start"], dim["end"]
        points.append([(x0, y0, z), (x1, y1, z)])
        length = math.dist((x0, y0), (x1, y1)) or 1
        nx, ny = -(y1 - y0) / length * TICK_MM, (x1 - x0) / length * TICK_MM
        for x, y in ((x0, y0), (x1, y1)):
            points.append([(x - nx, y - ny, z), (x + nx, y + ny, z)])
    for segment in points:
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, 2, segment)
        line = coin.SoLineSet()
        line.numVertices.setValue(2)
        group = coin.SoSeparator()
        group.addChild(coords)
        group.addChild(line)
        lines.addChild(group)
    root.addChild(lines)
    labels = coin.SoSeparator()
    text_material = coin.SoMaterial()
    text_material.diffuseColor = BLUE
    text_material.emissiveColor = BLUE
    labels.addChild(text_material)
    for dim in dims:
        x, y = label_point(dim)
        group = coin.SoSeparator()
        move = coin.SoTranslation()
        move.translation = (x, y, z)
        font = coin.SoFont()
        font.name = "Sans"  # Coin's default font is a monospace one
        font.size = 22
        text = coin.SoText2()
        text.string = f"{dim['value']:.0f}"
        text.justification = coin.SoText2.CENTER
        for child in (move, font, text):
            group.addChild(child)
        labels.addChild(group)
    root.addChild(labels)
    return root


def label_point(dim):
    """Where a dimension's number stands: over its middle, on the side of its line up the
    page (or to the left of an upright one), as Revit writes it."""
    (x0, y0), (x1, y1) = dim["start"], dim["end"]
    length = math.dist((x0, y0), (x1, y1)) or 1
    nx, ny = -(y1 - y0) / length, (x1 - x0) / length
    if ny < -1e-9 or (abs(ny) <= 1e-9 and nx > 0):
        nx, ny = -nx, -ny
    return ((x0 + x1) / 2 + nx * LABEL_LIFT_MM, (y0 + y1) / 2 + ny * LABEL_LIFT_MM)


def dimension_at(shown, position):
    """The dimension whose number is under a click (in the view's device pixels, from the
    bottom, as Coin counts them), or None."""
    import FreeCAD as App

    from tetragon.view_tools import screen_scale

    scale = screen_scale(shown["view"])
    best = None
    for dim in shown["dims"]:
        x, y = label_point(dim)
        sx, sy = shown["view"].getPointOnScreen(App.Vector(x, y, shown["z"]))
        # The number stands on its point: aim a little above it.
        distance = math.dist((sx, sy + 8 * scale), tuple(position))
        if distance <= LABEL_PIXELS * scale and (best is None or distance < best[0]):
            best = (distance, dim)
    return best[1] if best else None


class Clicks(QtCore.QObject):
    """The view's mouse clicks on a temporary dimension's number (they open its edit box) and
    drags of a grip (tetragon_grips): both go no further, so they neither select nor
    navigate."""

    BUTTONS = (
        QtCore.QEvent.MouseButtonPress,
        QtCore.QEvent.MouseButtonRelease,
        QtCore.QEvent.MouseButtonDblClick,
    )

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down: say what failed and let the
        # event go on.
        try:
            return self.filtered(widget, event)
        except Exception:
            import traceback

            import FreeCAD as App

            if _state["shown"] is not None:
                _state["shown"]["drag"] = None
            App.Console.PrintError("Tetragon grips: " + traceback.format_exc())
            return False

    def filtered(self, widget, event):
        import tetragon_grips

        shown = _state["shown"]
        if shown is None:
            return False
        kind = event.type()
        dragging = shown.get("drag") is not None
        if kind == QtCore.QEvent.MouseMove and dragging:
            tetragon_grips.move(shown, self.position(widget, event))
            return True
        if kind not in self.BUTTONS or event.button() != Qt.LeftButton:
            return False
        position = self.position(widget, event)
        # Revit's grips: a press on one drags it until the button comes up.
        if kind == QtCore.QEvent.MouseButtonPress and tetragon_grips.press(shown, position):
            return True
        if dragging:
            if kind == QtCore.QEvent.MouseButtonRelease:
                QtCore.QTimer.singleShot(0, lambda: tetragon_grips.release(shown, position))
            return True
        dim = dimension_at(shown, position)
        if dim is None:
            return False
        if event.type() == QtCore.QEvent.MouseButtonRelease:
            QtCore.QTimer.singleShot(0, lambda: edit(dim))
        return True

    @staticmethod
    def position(widget, event):
        ratio = widget.devicePixelRatioF()
        point = event.position()
        return (point.x() * ratio, (widget.height() - point.y()) * ratio)


def edit(dim):
    """Revit's in-place box on a temporary dimension: Enter moves the element, Esc leaves it."""
    import FreeCAD as App

    shown = _state["shown"]
    if shown is None or dim not in shown["dims"]:
        return
    view = shown["view"]
    viewport = view.graphicsView().viewport()
    ratio = viewport.devicePixelRatioF()
    x, y = label_point(dim)
    sx, sy = view.getPointOnScreen(App.Vector(x, y, shown["z"]))
    box = Editor(viewport)
    box.setText(f"{dim['value']:g}")
    box.adjustSize()
    width = max(70, box.width())
    box.setGeometry(
        round(sx / ratio - width / 2), round(viewport.height() - sy / ratio - 24), width, 24
    )
    box.returnPressed.connect(lambda: commit(dim, box.text()))
    box.cancelled.connect(clear_editor)
    shown["editor"] = box
    box.show()
    box.setFocus()
    box.selectAll()


class Editor(QtGui.QLineEdit):
    cancelled = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setAccessibleName("Temporary dimension")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)


def clear_editor():
    shown = _state["shown"]
    if shown is not None and shown.get("editor") is not None:
        shown["editor"].deleteLater()
        shown["editor"] = None


def commit(dim, text):
    import tetragon_place

    shown = _state["shown"]
    if shown is None:
        return
    try:
        value = float(text.replace(",", ".").strip())
    except ValueError:
        tetragon_place.message("Enter a length in mm.", error=True)
        return
    try:
        records = placing.dimension_edit(shown["session"].project["elements"], dim, value)
    except ValueError as exc:
        tetragon_place.message(str(exc), error=True)
        return
    clear_editor()
    if not records:
        return
    why = placing.pin_refusal(shown["session"].project["elements"], records)
    if why:  # Revit's Pin: a pinned element's temporary dimensions don't move it
        tetragon_place.message(f"{why}.", error=True)
        return
    element = shown["element"]
    label = f"{element.get('name') or element['id']} to {value:g}"
    shown["session"].edit(
        records, (), label, lambda ok, text: tetragon_place.message(text, error=not ok)
    )
