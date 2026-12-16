"""Revit's selection in a Tetragon model's views, while no tool runs (tetragon.view_tools):

- a box dragged left to right selects what lies wholly inside it (a window, drawn solid), right
  to left what it touches (a crossing, drawn dashed); Ctrl adds to the selection, Shift takes
  out. A plan tests its level's elements by their plan outlines, other views by their boxes;
- Tab steps through what lies under the cursor: the nearest element, a wall's chain of joined
  walls, then each element behind;
- Select Previous (Ctrl+Left) selects again what was selected before;
- Filter narrows a selection to the categories ticked.

The box's filter is the first a view's viewport gets (tetragon_views.register), so it is the
last of Tetragon's to see a press: the crop region's edges, datums, grid bubbles and level heads
take theirs first. A press it takes is held: a click is given to FreeCAD as it came on release,
a drag becomes the box, so FreeCAD sees a whole click or nothing.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

from PySide import QtCore, QtGui

from tetragon import placing, view_tools

Qt = QtCore.Qt
DRAG_PIXELS = 6  # how far a press moves before it is a box, screen pixels
BLUE = QtGui.QColor(0, 112, 255)  # Revit's selection
_state = {"keys": None, "observer": None, "current": {}, "previous": {}, "tab": None,
          "members": (), "editing": {}}  # fmt: skip


def edit_group(doc_name, instance_id):
    """Revit's Edit Group on a document's group instance (None ends it): while it lasts, a
    click selects one of the instance's members, not the whole instance (whole_groups)."""
    if instance_id is None:
        _state["editing"].pop(doc_name, None)
    else:
        _state["editing"][doc_name] = instance_id


def editing_group(doc_name):
    """The group instance being edited in a document (Edit Group), or None."""
    return _state["editing"].get(doc_name)


def watch(record):
    """Box selection in this view (tetragon_views.register calls it first, once)."""
    viewport = record["view"].graphicsView().viewport()
    boxes = Boxes(record, viewport)
    viewport.installEventFilter(boxes)
    record["select_boxes"] = boxes
    watch_keys()


def watch_keys():
    """Tab for the selection, and Select Previous's memory (once)."""
    if _state["keys"] is None:
        _state["keys"] = TabKey()
        QtGui.QApplication.instance().installEventFilter(_state["keys"])
    if _state["observer"] is None:
        import FreeCADGui as Gui

        class Selection:
            def _later(self, *_):
                QtCore.QTimer.singleShot(0, remember)

            def addSelection(self, *_):
                QtCore.QTimer.singleShot(0, whole_groups)
                QtCore.QTimer.singleShot(0, remember)

            removeSelection = setSelection = clearSelection = _later

        _state["observer"] = Selection()
        Gui.Selection.addObserver(_state["observer"])


def tool_running():
    import tetragon_place

    return tetragon_place._state.get("tool") is not None


def coin_position(widget, point):
    """A Qt position in a viewport as Coin counts it: device pixels from the bottom left."""
    ratio = widget.devicePixelRatioF()
    return (point.x() * ratio, (widget.height() - point.y()) * ratio)


class BoxOverlay(QtGui.QWidget):
    """The selection box over the view: solid for a window, dashed for a crossing."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.resize(parent.size())
        self.corners = None
        self.show()

    def set(self, start, end):
        self.corners = (start, end)
        self.update()

    def paintEvent(self, _event):
        if self.corners is None:
            return
        start, end = self.corners
        painter = QtGui.QPainter(self)
        pen = QtGui.QPen(BLUE, 1)
        if view_tools.drag_mode((start.x(), 0), (end.x(), 0)) == "crossing":
            pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.drawRect(QtCore.QRectF(start, end).normalized())
        painter.end()


class Boxes(QtCore.QObject):
    """A view's left presses while no tool runs: a click passes to FreeCAD whole, a drag is
    Revit's selection box."""

    def __init__(self, record, parent):
        super().__init__(parent)
        self.record = record
        self.pressed = None  # (position, global position, modifiers)
        self.box = None
        self.replaying = False

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down: say what failed, let it pass.
        try:
            return self.filtered(widget, event)
        except Exception:
            import traceback

            import FreeCAD as App

            self.pressed, self.box = None, None
            _state["error"] = traceback.format_exc()
            App.Console.PrintError("Tetragon selection box: " + _state["error"])
            return False

    def filtered(self, widget, event):
        kind = event.type()
        if self.replaying or kind not in (
            QtCore.QEvent.MouseButtonPress,
            QtCore.QEvent.MouseMove,
            QtCore.QEvent.MouseButtonRelease,
        ):
            return False
        if kind == QtCore.QEvent.MouseButtonPress:
            if event.button() != Qt.LeftButton or tool_running():
                return False
            self.pressed = (event.position(), event.globalPosition(), event.modifiers())
            self.box = None
            return True  # held: given back on release if it was a click
        if self.pressed is None:
            return False
        start = self.pressed[0]
        if kind == QtCore.QEvent.MouseMove:
            if not event.buttons() & Qt.LeftButton:
                return False
            moved = event.position() - start
            if self.box is None and abs(moved.x()) + abs(moved.y()) < DRAG_PIXELS:
                return True
            if self.box is None:
                self.box = BoxOverlay(widget)
            self.box.set(start, event.position())
            return True
        if event.button() != Qt.LeftButton:
            return False
        pressed, box = self.pressed, self.box
        self.pressed, self.box = None, None
        if box is None:
            self.replay(widget, pressed, event)
            return True
        box.hide()
        box.deleteLater()
        how = modifiers_how(pressed[2])
        select_box(self.record, widget, start, event.position(), how)
        return True

    def replay(self, widget, pressed, release):
        """The click as it came, to FreeCAD: its press, then its release."""
        position, global_position, modifiers = pressed
        press = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress,
            position,
            global_position,
            Qt.LeftButton,
            Qt.LeftButton,
            modifiers,
        )
        again = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonRelease,
            release.position(),
            release.globalPosition(),
            Qt.LeftButton,
            Qt.NoButton,
            release.modifiers(),
        )
        self.replaying = True
        try:
            QtGui.QApplication.sendEvent(widget, press)
            QtGui.QApplication.sendEvent(widget, again)
        finally:
            self.replaying = False


def modifiers_how(modifiers):
    """Revit's keys with a selection: Ctrl adds ("add"), Shift takes out ("remove")."""
    if modifiers & Qt.ControlModifier:
        return "add"
    if modifiers & Qt.ShiftModifier:
        return "remove"
    return None


def model(record):
    """(document, its Tetragon objects by id, the project's element records)."""
    import FreeCAD as App
    import tetragon_live

    name = record["doc"]
    doc = App.getDocument(name) if name in App.listDocuments() else None
    if doc is None:
        return None, {}, []
    objects = {o.TetragonId: o for o in doc.Objects if hasattr(o, "TetragonId")}
    session = tetragon_live._state["sessions"].get(name)
    project = (session.project if session is not None else None) or tetragon_live.model_project(doc)
    return doc, objects, (project or {}).get("elements", [])


def screen_outlines(record, objects, elements):
    """Each shown element's outline in Coin's screen pixels: in a plan, the plan outlines of its
    level's elements (tetragon.placing.plan_outlines) at the level's height, leaving out what
    lies wholly above its cut (a ceiling); elsewhere, and for what has none, its box's
    corners."""
    import FreeCAD as App

    view = record["view"]
    level = record["spec"].get("level")
    plan = bool(level) and abs(view.getViewDirection()[2]) > 0.99
    height, above = 0.0, None
    if plan:
        import tetragon_datums

        height = tetragon_datums.level_height(record)
        cut = record["spec"].get("cut")
        if cut is not None and tuple(cut[0]) == (0, 0, -1):
            above = -cut[1]  # what lies wholly over the cut isn't drawn

    def screen(x, y, z):
        return tuple(view.getPointOnScreen(App.Vector(x, y, z)))

    out = {}
    for element in elements:
        obj = objects.get(element["id"])
        if obj is None or obj.ViewObject is None or not obj.ViewObject.Visibility:
            continue
        if plan and element.get("storey") != level:
            continue
        if above is not None and not obj.Shape.isNull() and obj.Shape.BoundBox.ZMin > above:
            continue
        lines = placing.plan_outlines(elements, [element["id"]]) if plan else []
        if lines:
            out[element["id"]] = [[screen(x, y, height) for x, y in line] for line in lines]
            continue
        if obj.Shape.isNull():
            continue
        box = obj.Shape.BoundBox
        corners = [
            screen(x, y, z)
            for x in (box.XMin, box.XMax)
            for y in (box.YMin, box.YMax)
            for z in (box.ZMin, box.ZMax)
        ]
        xs, ys = [p[0] for p in corners], [p[1] for p in corners]
        hull = [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys))]
        out[element["id"]] = [corners, [*hull, hull[0]]]
    return out


def select_box(record, widget, start, end, how=None):
    """Select what a box from `start` to `end` (Qt positions in the viewport) takes."""
    import FreeCADGui as Gui
    import tetragon_live

    doc, objects, elements = model(record)
    if doc is None:
        return []
    crossing = view_tools.drag_mode((start.x(), 0), (end.x(), 0)) == "crossing"
    outlines = screen_outlines(record, objects, elements)
    picked = view_tools.boxed(
        outlines, coin_position(widget, start), coin_position(widget, end), crossing
    )
    current = tetragon_live.FreeCADView().selected_ids(doc.Name)
    chosen = view_tools.combined(current, picked, how)
    select(doc, objects, chosen)
    count = len(chosen)
    kind = "Crossing" if crossing else "Window"
    tetragon_live.FreeCADView().message(
        f"{kind} selection: {count} element{'s' if count != 1 else ''} selected."
    )
    Gui.updateGui()
    return chosen


def select(doc, objects, ids):
    import FreeCADGui as Gui

    Gui.Selection.clearSelection()
    for id in ids:
        obj = objects.get(id)
        if obj is not None:
            Gui.Selection.addSelection(doc.Name, obj.Name)


# ---------------------------------------------------------------- Tab


class TabKey(QtCore.QObject):
    """Revit's Tab with no tool running, the cursor over a live model's view: the next of what
    lies under it is selected (tab_select)."""

    def eventFilter(self, obj, event):
        try:
            kind = event.type()
            if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                return False
            if event.key() != Qt.Key_Tab or event.modifiers() & ~Qt.KeypadModifier:
                return False
            if tool_running():
                return False
            record = view_under_cursor()
            if record is None:
                return False
            if kind == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                tab_select(record)
            event.accept()
            return True
        except Exception:
            import traceback

            import FreeCAD as App

            App.Console.PrintError("Tetragon Tab: " + traceback.format_exc())
            return False


def cursor():
    """Where the mouse pointer is, on the screen."""
    return QtGui.QCursor.pos()


def view_under_cursor():
    """The record of the Tetragon view whose viewport the cursor is over, in front, or None."""
    import tetragon_views

    record = tetragon_views.active_record()
    if record is None:
        return None
    try:
        viewport = record["view"].graphicsView().viewport()
    except (AttributeError, RuntimeError):
        return None
    inside = viewport.rect().contains(viewport.mapFromGlobal(cursor()))
    return record if inside else None


def whole_groups():
    """Revit's click on a model group: a selected member brings the rest of its group instance
    (model_groups.with_groups), unless Tab picked it on its own."""
    import FreeCAD as App
    import tetragon_live

    from tetragon import model_groups

    try:
        doc = App.ActiveDocument
        if doc is None:
            return
        ids = tetragon_live.FreeCADView().selected_ids(doc.Name)
        if not set(_state["members"]) <= set(ids):
            _state["members"] = ()  # the member Tab picked isn't selected any more
        session = tetragon_live._state["sessions"].get(doc.Name)
        elements = ((session.project if session is not None else None) or {}).get("elements", [])
        members = set(_state["members"])
        editing = editing_group(doc.Name)
        if editing:  # Edit Group: the edited instance's members are picked one by one
            members |= {e["id"] for e in elements
                        if (e.get("group") or {}).get("instance") == editing}  # fmt: skip
        wanted = model_groups.with_groups(elements, ids, tuple(members))
        if wanted != ids and set(wanted) != set(ids):
            objects = {o.TetragonId: o for o in doc.Objects if hasattr(o, "TetragonId")}
            select(doc, objects, wanted)
    except Exception:
        import traceback

        App.Console.PrintError("Tetragon group selection: " + traceback.format_exc())


def tab_select(record):
    """Select the next of what lies under the cursor: Revit's Tab (view_tools.tab_groups)."""
    import tetragon_live
    import tetragon_place

    doc, objects, elements = model(record)
    session = tetragon_live._state["sessions"].get(record["doc"])
    if doc is None or session is None or session.project is None:
        return
    viewport = record["view"].graphicsView().viewport()
    point = viewport.mapFromGlobal(cursor())
    position = tuple(round(v) for v in coin_position(viewport, point))
    picker = SimpleNamespace(view=record["view"], session=session, doc_name=doc.Name)
    found = [element for element, _, _ in tetragon_place.hits(picker, position)]
    level = record["spec"].get("level")
    if level and abs(record["view"].getViewDirection()[2]) > 0.99:
        # A plan shows its own level: the pick ray runs on to the walls below, which it doesn't.
        found = [e for e in found if e.get("storey") == level]
    chains = {
        e["id"]: placing.wall_chain(session.project["elements"], e)
        for e in found
        if e["kind"] == "wall"
    }
    from tetragon import model_groups

    instances = {e["id"]: model_groups.instance_ids(session.project["elements"], e["id"])
                 for e in found if e.get("group")}  # fmt: skip
    groups = view_tools.tab_groups([e["id"] for e in found], chains, instances)
    if not groups:
        return
    current = tetragon_live.FreeCADView().selected_ids(doc.Name)
    state = _state["tab"]
    if state and math.dist(state[0], position) <= 3 and state[1] == groups:
        index = state[2] + 1
    else:  # what is selected there already counts as the first
        index = next((i + 1 for i, g in enumerate(groups) if set(g) == set(current)), 0)
    index %= len(groups)
    _state["tab"] = (position, groups, index)
    group = groups[index]
    # A group's member picked on its own stays alone (whole_groups).
    _state["members"] = tuple(group) if len(group) == 1 and group[0] in instances else ()
    select(doc, objects, group)
    by_id = {e["id"]: e for e in found}
    if len(group) > 1 and group == instances.get(group[0]):
        what = f"group {by_id[group[0]]['group']['name']} ({len(group)} elements)"
    elif len(group) == 1:
        what = group[0] + (" in its group" if group[0] in instances else "")
    else:
        what = f"{group[0]} and {len(group) - 1} joined walls"
    tetragon_live.FreeCADView().message(f"Tab: {what} ({index + 1} of {len(groups)}).")


# ---------------------------------------------------------------- Select Previous


def remember():
    """Keep the selection before the last change, for Select Previous."""
    import FreeCAD as App
    import tetragon_live

    doc = App.ActiveDocument
    if doc is None:
        return
    ids = tetragon_live.FreeCADView().selected_ids(doc.Name)
    current = _state["current"].get(doc.Name, [])
    if ids != current:
        if current:
            _state["previous"][doc.Name] = current
        _state["current"][doc.Name] = ids


def select_previous(view):
    """Revit's Select Previous (Ctrl+Left)."""
    doc = view.active_document()
    previous = _state["previous"].get(doc.Name) if doc is not None else None
    if not previous:
        view.message("Nothing was selected before.")
        return
    objects = {o.TetragonId: o for o in doc.Objects if hasattr(o, "TetragonId")}
    view.select(doc, [objects[i] for i in previous if i in objects])
    view.message(f"Selected the {len(previous)} element{'s' if len(previous) != 1 else ''} before.")


# ---------------------------------------------------------------- Filter


class FilterDialog(QtGui.QDialog):
    """Revit's Filter: the selection's categories, each with its count, ticked to keep."""

    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Filter")
        layout = QtGui.QVBoxLayout(self)
        self.table = QtGui.QTreeWidget()
        self.table.setAccessibleName("Categories")
        self.table.setHeaderLabels(["Category", "Count"])
        self.table.setRootIsDecorated(False)
        self.items = {}
        for kind, name, count in rows:
            item = QtGui.QTreeWidgetItem([name, str(count)])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(0, Qt.Checked)
            self.table.addTopLevelItem(item)
            self.items[kind] = item
        self.table.resizeColumnToContents(0)
        layout.addWidget(self.table)
        row = QtGui.QHBoxLayout()
        for text, state in (("Check All", Qt.Checked), ("Check None", Qt.Unchecked)):
            button = QtGui.QPushButton(text)
            button.clicked.connect(lambda _=False, state=state: self.check(state))
            row.addWidget(button)
        row.addStretch(1)
        self.total = QtGui.QLabel("")
        row.addWidget(self.total)
        layout.addLayout(row)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.itemChanged.connect(lambda *_: self.count())
        self.counts = {kind: count for kind, _, count in rows}
        self.count()
        self.resize(320, 360)

    def check(self, state):
        for item in self.items.values():
            item.setCheckState(0, state)

    def kinds(self):
        return [k for k, item in self.items.items() if item.checkState(0) == Qt.Checked]

    def count(self):
        self.total.setText(f"Total selected items: {sum(self.counts[k] for k in self.kinds())}")


def filter_selection(view, choose=None):
    """Revit's Filter on the selection: keep the categories ticked (`choose(rows)` for a test
    gives the kinds)."""
    import tetragon_view

    doc, objects, elements = tetragon_view.model(view)
    ids = [i for i in view.selected_ids(doc.Name) if i in objects] if doc is not None else []
    if not ids:
        view.message("Select elements to filter first.")
        return
    rows = view_tools.filter_rows(elements, ids)
    if choose is None:
        dialog = FilterDialog(rows, view.main_window())
        if dialog.exec_() != QtGui.QDialog.Accepted:
            return
        kinds = dialog.kinds()
    else:
        kinds = choose(rows)
    kept = view_tools.filtered(elements, ids, kinds)
    _state["members"] = tuple(kept)  # what the Filter keeps stays as kept (whole_groups)
    view.select(doc, [objects[i] for i in kept])
    view.message(f"Filter: {len(kept)} of {len(ids)} elements kept.")


def select_all_visible(view):
    """Revit's Select All Instances › Visible in View: the selected elements' types' instances
    the view in front shows (a plan: on its level)."""
    import tetragon_view
    import tetragon_views

    doc, objects, elements = tetragon_view.model(view)
    if doc is None:
        view.message("Open a Tetragon model first.")
        return
    selected = [i for i in view.selected_ids(doc.Name) if i in objects]
    if not selected:
        view.message("Select elements first.")
        return
    record = tetragon_views.active_record()
    level = (record or {}).get("spec", {}).get("level")
    shown = {
        e["id"]
        for e in elements
        if e["id"] in objects
        and view.visible(objects[e["id"]])
        and (not level or e.get("storey") == level)
    }
    ids = [i for i in view_tools.all_instances(elements, selected) if i in shown]
    view.select(doc, [objects[i] for i in ids])
    view.message(f"Selected {len(ids)} instance{'s' if len(ids) != 1 else ''} in this view.")
