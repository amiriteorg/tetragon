"""The Tetragon workbench's view commands, as Revit's: zoom, temporary hide/isolate, hide in
view, Visibility/Graphics, visual styles, Select All Instances, Properties, Keyboard Shortcuts
and Revit navigation in Tetragon models (see tetragon.view_tools).

FreeCAD's GUI is reached through tetragon_live.FreeCADView, so these run without it in tests.
"""

from __future__ import annotations

import json

from PySide import QtCore, QtGui

from tetragon import view_tools

Qt = QtCore.Qt
PREFERENCES = "User parameter:BaseApp/Preferences/Mod/Tetragon"
_state = {"temporary": {}, "view": None}


def gui_view():
    if _state["view"] is None:
        import tetragon_live

        _state["view"] = tetragon_live.FreeCADView()
    return _state["view"]


def navigation_on():
    try:
        import FreeCAD as App

        return App.ParamGet(PREFERENCES).GetBool("RevitNavigation", True)
    except ImportError:
        return True


def set_navigation(on):
    import FreeCAD as App

    App.ParamGet(PREFERENCES).SetBool("RevitNavigation", bool(on))
    for doc in App.listDocuments().values():
        if is_model(doc):
            gui_view().navigate(doc, view_tools.NAVIGATION if on else None)


def is_model(doc):
    return doc is not None and any(hasattr(o, "TetragonId") for o in doc.Objects)


def apply_navigation(doc, view=None):
    """Revit navigation in a Tetragon model's 3D views, if it's on (the default). Other
    documents keep FreeCAD's own setting."""
    if navigation_on() and is_model(doc):
        (view or gui_view()).navigate(doc, view_tools.NAVIGATION)


def temporary(doc):
    return _state["temporary"].setdefault(doc.Name, view_tools.TemporaryVisibility())


def summary(doc_name):
    state = _state["temporary"].get(doc_name)
    return state.summary() if state else ""


def model(view):
    """The active Tetragon model: (document, objects by id, element records)."""
    doc = view.active_document()
    if not is_model(doc):
        return None, {}, []
    objects = {
        o.TetragonId: o
        for o in doc.Objects
        if hasattr(o, "TetragonId") and hasattr(o, "Specification")
    }
    elements = []
    for obj in objects.values():
        proxy = getattr(obj, "Proxy", None)
        elements.append(
            proxy.current_spec(obj)
            if hasattr(proxy, "current_spec")
            else json.loads(obj.Specification)
        )
    return doc, objects, elements


def run(command, view=None):
    """Carry out one of view_tools.SHORTCUTS' commands on the active model."""
    view = view or gui_view()
    if command in view_tools.VISUAL_STYLES:
        view.draw_style(view_tools.VISUAL_STYLES[command])
        return
    simple = {
        "Tetragon_ZoomToFit": "Std_ViewFitAll",
        "Tetragon_ZoomRegion": "Std_ViewBoxZoom",
        "Tetragon_ZoomOut": "Std_ViewZoomOut",
    }
    if command in simple:
        view.run(simple[command])
        return
    if command == "Tetragon_ZoomAllToFit":
        view.fit_all_views()
        return
    if command == "Tetragon_Properties":
        view.toggle_properties()
        return
    if command == "Tetragon_EditFamily":
        import tetragon_family_editor

        tetragon_family_editor.open_editor(view)
        return
    if command == "Tetragon_Sheet":
        import tetragon_sheets

        tetragon_sheets.new_sheet()
        return
    if command == "Tetragon_PlaceView":
        import tetragon_sheets

        tetragon_sheets.place_view()
        return
    if command == "Tetragon_Schedule":
        import tetragon_schedules

        tetragon_schedules.new_schedule()
        return
    if command in ("Tetragon_FloorPlan", "Tetragon_CeilingPlan"):
        import tetragon_views

        tetragon_views.new_floor_plan(
            mode="ceiling" if command == "Tetragon_CeilingPlan" else "cut"
        )
        return
    if command in ("Tetragon_DuplicateView", "Tetragon_DuplicateViewDetailing"):
        import tetragon_views

        tetragon_views.duplicate_view(detailing=command == "Tetragon_DuplicateViewDetailing")
        return
    if command == "Tetragon_KeyboardShortcuts":
        KeyboardShortcuts(view).exec_()
        return
    if command in ("Tetragon_DesignOptions", "Tetragon_AddToSet"):
        import tetragon_options

        if command == "Tetragon_DesignOptions":
            tetragon_options.show(view)
        else:
            tetragon_options.add_selection_to_set(view)
        return
    tools = {
        "Tetragon_Wall": "wall",
        "Tetragon_Door": "door",
        "Tetragon_Window": "window",
        "Tetragon_Floor": "slab",
        "Tetragon_Roof": "roof",
        "Tetragon_Dormer": "dormer",
        "Tetragon_Stair": "stair",
        "Tetragon_Column": "column",
        "Tetragon_Railing": "railing",
        "Tetragon_RailingOnStair": "railing_stair",
        "Tetragon_Ceiling": "ceiling",
        "Tetragon_Callout": "callout",
        "Tetragon_Move": "move",
        "Tetragon_Align": "align",
        "Tetragon_Copy": "copy",
        "Tetragon_Rotate": "rotate",
        "Tetragon_Trim": "trim",
        "Tetragon_DefinesSlope": "slope",
        "Tetragon_EditBoundary": "boundary",
        "Tetragon_AttachTopBase": "attach",
        "Tetragon_DetachTopBase": "detach",
        "Tetragon_WallJoins": "wall_joins",
        "Tetragon_Demolish": "demolish",
        "Tetragon_Section": "section",
        "Tetragon_Elevation": "elevation",
        "Tetragon_Level": "level",
        "Tetragon_Grid": "grid",
        "Tetragon_Room": "room",
        "Tetragon_RoomSeparator": "separator",
        "Tetragon_MatchType": "match",
        "Tetragon_Component": "component",
        "Tetragon_Gutter": "gutter",
        "Tetragon_Sweep": "sweep",
        "Tetragon_Mirror": "mirror",
        "Tetragon_Offset": "offset",
        "Tetragon_Split": "split",
        "Tetragon_Array": "array",
        "Tetragon_Dimension": "dimension",
        "Tetragon_AngularDimension": "angular_dimension",
        "Tetragon_Text": "text",
        "Tetragon_Tag": "tag",
        "Tetragon_SpotElevation": "spot_elevation",
        "Tetragon_DetailLine": "detail_line",
        "Tetragon_FilledRegion": "filled_region",
        "Tetragon_RevisionCloud": "revision_cloud",
        "Tetragon_MaskingRegion": "masking_region",
    }
    if command in tools or command in ("Tetragon_Modify", "Tetragon_Repeat"):
        import tetragon_place

        if command == "Tetragon_Modify":
            tetragon_place.finish()
        elif command == "Tetragon_Repeat":
            tetragon_place.repeat()
        else:
            tetragon_place.start(tools[command])
        return
    if command == "Tetragon_OpenProject":
        import tetragon_live

        tetragon_live.open_project()
        return
    if command in ("Tetragon_Properties", "Tetragon_TypeProperties"):
        import tetragon_properties

        if command == "Tetragon_Properties":
            tetragon_properties.toggle()
        else:
            palette = tetragon_properties.dock().palette
            palette.refresh()
            palette.open_type_properties()
        return
    if command == "Tetragon_PasteAlignedLevels":
        paste_aligned_to_levels(view)
        return
    if command == "Tetragon_PasteAlignedCurrentView":
        paste_aligned_to_current_view(view)
        return
    if command == "Tetragon_PasteAlignedPickedLevel":
        import tetragon_place

        tetragon_place.start("paste_level")
        return
    if command in view_tools.FALLBACKS:
        edit(command, view)
        return
    if command in ("Tetragon_FlipHand", "Tetragon_FlipFacing"):
        flip(command, view)
        return
    doc, objects, elements = model(view)
    if doc is None:
        view.message("Open a Tetragon model first.")
        return
    if command == "Tetragon_Default3DView":
        import tetragon_views

        tetragon_views.open_default_3d(doc)
        return
    if command in ("Tetragon_SelectionBox", "Tetragon_SectionBox"):
        selection_box(command, view, doc, objects)
        return
    if command == "Tetragon_VisibilityGraphics":
        VisibilityGraphics(view, doc, objects, elements).exec_()
        changed(view, doc)
        return
    selected = [id for id in view.selected_ids(doc.Name) if id in objects]
    state = temporary(doc)
    if command == "Tetragon_ResetTemporary":
        view.set_visible([objects[id] for id in state.reset() if id in objects], True)
        changed(view, doc, "Temporary Hide/Isolate reset.")
        return
    if not selected:
        view.message("Select elements first.")
        return
    visible = [id for id, obj in objects.items() if view.visible(obj)]
    if command == "Tetragon_SelectAllInstances":
        ids = view_tools.all_instances(elements, selected)
        view.select(doc, [objects[id] for id in ids])
        view.message(f"Selected {len(ids)} instance{'s' if len(ids) != 1 else ''}.")
        return
    if command in ("Tetragon_HideInView", "Tetragon_UnhideInView"):
        on = command == "Tetragon_UnhideInView"
        state.forget(selected)
        view.set_visible([objects[id] for id in selected], on)
        changed(view, doc)
        return
    kinds = view_tools.categories(elements, selected)
    hide = {
        "Tetragon_HideElement": lambda: state.hide(visible, selected),
        "Tetragon_IsolateElement": lambda: state.isolate(visible, selected),
        "Tetragon_HideCategory": lambda: state.hide_categories(elements, visible, kinds),
        "Tetragon_IsolateCategory": lambda: state.isolate_categories(elements, visible, kinds),
    }[command]()
    view.set_visible([objects[id] for id in hide], False)
    changed(view, doc)


def selection_box(command, view, doc, objects):
    """Revit's Selection Box (BX): the 3D view in front, or the model's {3D} from a plan, section
    or elevation, cropped to a box a little clear of the selection. Section Box Off takes the
    box off the 3D view in front."""
    import tetragon_views

    record = tetragon_views.active_record()
    three_d = record is not None and record["spec"]["cut"] is None
    three_d = three_d and sum(1 for v in record["spec"].get("direction") or () if v) > 1
    if command == "Tetragon_SectionBox":
        if not three_d or not record["spec"].get("section_box"):
            view.message("This view has no section box.")
            return
        tetragon_views.section_box(record, None)
        view.message("Section box off.")
        return
    selected = [objects[i] for i in view.selected_ids(doc.Name) if i in objects]
    boxes = []
    for obj in selected:
        b = obj.Shape.BoundBox if not obj.Shape.isNull() else None
        if b is not None and b.isValid():
            boxes.append((b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))
    box = view_tools.section_box(boxes)
    if box is None:
        view.message("Select the elements to box first.")
        return
    if not three_d:
        record = tetragon_views.open_default_3d(doc)
    tetragon_views.section_box(record, box)
    count = f"{len(boxes)} element{'s' if len(boxes) != 1 else ''}"
    view.message(f"Section box round {count}: Section Box Off (Modify › View) takes it off.")


# Revit's clipboard: the elements of a live model copied with Copy to Clipboard (Ctrl+C).
_clipboard = {"doc": None, "ids": []}


def flip(command, view):
    """Revit's Flip Hand and Flip Facing on the selected doors of a live model, in one edit."""
    import tetragon_live

    doc = view.active_document()
    session = tetragon_live._state["sessions"].get(doc.Name) if doc is not None else None
    if session is None or not session.project:
        view.message("Open a project live to flip its doors.")
        return
    from tetragon import placing

    which = "hand" if command == "Tetragon_FlipHand" else "facing"
    try:
        records = placing.flipped(session.project["elements"], view.selected_ids(doc.Name), which)
    except ValueError as exc:
        view.message(str(exc))
        return
    label = f"Flip {'Hand' if which == 'hand' else 'Facing'}"
    count = f"{len(records)} door{'s' if len(records) != 1 else ''}"
    session.edit(
        records, (), label, lambda ok, text: view.message(f"{label}: {count}." if ok else text)
    )


def edit(command, view):
    """Undo, Redo, Delete, Copy to Clipboard and Paste in a live Tetragon model work on the
    project; elsewhere they are FreeCAD's own."""
    import tetragon_live

    doc = view.active_document()
    session = tetragon_live._state["sessions"].get(doc.Name) if doc is not None else None
    ids = view.selected_ids(doc.Name) if session is not None else []
    known = {e["id"] for e in (session.project or {}).get("elements", [])} if session else set()
    ids = [i for i in ids if i in known]
    if session is not None and command == "Tetragon_Delete" and not ids:
        import tetragon_datums

        if tetragon_datums.delete_selected(session):  # a grid, room separator or room
            return
    if session is None or (command == "Tetragon_Delete" and not ids):
        view.run(view_tools.FALLBACKS[command])
        return
    if command == "Tetragon_Paste":
        import tetragon_place

        tetragon_place.start("paste")
        return
    if command == "Tetragon_CopyToClipboard":
        if not ids:
            view.message("Select the elements to copy first.")
            return
        _clipboard.update(doc=doc.Name, ids=list(ids))
        count = f"{len(ids)} element{'s' if len(ids) != 1 else ''}"
        view.message(
            f"Copied {count} to the clipboard: Paste (Ctrl+V) places copies where you click; "
            "Paste ▸ Aligned to Selected Levels, in the same place on other levels."
        )
        return

    def done(ok, text):
        view.message(text)

    if command == "Tetragon_Undo":
        session.undo(done)
    elif command == "Tetragon_Redo":
        session.redo(done)
    else:
        session.delete(ids, done)


class EditingKeys(QtCore.QObject):
    """Ctrl+C and Ctrl+V in a view of a live Tetragon model are Revit's Copy to Clipboard and
    Paste. FreeCAD's Copy and Paste share the keys, and FreeCAD gives a shared key to one of
    the enabled commands sharing it by priority (Gui::ShortcutManager); its Paste is enabled
    always, and Ctrl+V went to it whatever the priority. So these two keys are taken before any
    shortcut is tried, only while a live model's view has the focus (not a text field in it):
    the override is accepted, and the key press runs the command."""

    COMMANDS = {QtCore.Qt.Key_C: "Tetragon_CopyToClipboard", QtCore.Qt.Key_V: "Tetragon_Paste"}

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            return False
        turning = spacing_tool(event)
        if turning is not None:  # Revit's Space while placing: not FreeCAD's Toggle Visibility
            if kind == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                turning.space()
            event.accept()
            return True
        tool = typing_tool(event)
        if tool is not None:  # a length typed while drawing: not FreeCAD's 1, 2, 3 views
            if kind == QtCore.QEvent.ShortcutOverride:
                event.accept()
                return True
            if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                tool.apply_typed()
                return True
            text = "\b" if event.key() == QtCore.Qt.Key_Backspace else event.text()
            return tool.type_key(text)
        command = self.COMMANDS.get(event.key())
        if command is None or event.modifiers() != QtCore.Qt.ControlModifier:
            return False
        if not live_view_focused():
            return False
        if kind == QtCore.QEvent.ShortcutOverride:
            event.accept()  # no shortcut: the key press comes here instead
            return True
        if not event.isAutoRepeat():
            run(command)
        return True


TYPED_KEYS = {
    *(getattr(QtCore.Qt, f"Key_{n}") for n in range(10)),
    QtCore.Qt.Key_Period,
    QtCore.Qt.Key_Comma,
    QtCore.Qt.Key_Backspace,
}


def spacing_tool(event):
    """The placing tool Space goes to, as Revit's Space turns or flips what is being placed:
    a tool with a space() of its own, the focus in a live model's view. None otherwise."""
    import tetragon_place

    tool = tetragon_place._state.get("tool")
    if tool is None or not hasattr(tool, "space") or event.key() != QtCore.Qt.Key_Space:
        return None
    if event.modifiers() & ~QtCore.Qt.KeypadModifier:
        return None
    return tool if live_view_focused() else None


def typing_tool(event):
    """The placing tool a key goes to as a typed length (Revit's listening dimension): a digit,
    a decimal point or Backspace while a tool has its first point, or Enter after one; with
    the focus in a live model's view, not a text field. None otherwise."""
    import tetragon_place

    tool = tetragon_place._state.get("tool")
    if tool is None or tool.anchor() is None:
        return None
    if event.modifiers() & ~QtCore.Qt.KeypadModifier:
        return None
    key = event.key()
    enter = key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and tool.typed
    if key not in TYPED_KEYS and not enter:
        return None
    return tool if live_view_focused() else None


def live_view_focused():
    """Whether the keyboard focus is in a 3D view of a live Tetragon model that can take an
    edit, and not in a text field there (a temporary dimension's box, a grid's name)."""
    import FreeCADGui as Gui
    import tetragon_live

    focus = QtGui.QApplication.focusWidget()
    if focus is None or isinstance(focus, (QtGui.QLineEdit, QtGui.QAbstractSpinBox)):
        return False
    area = Gui.getMainWindow().findChild(QtGui.QMdiArea)
    window = area.activeSubWindow() if area is not None else None
    if window is None or not window.isAncestorOf(focus):
        return False
    gui = Gui.activeDocument()
    if gui is None or not hasattr(gui.activeView(), "getSceneGraph"):
        return False
    session = tetragon_live._state["sessions"].get(gui.Document.Name)
    return session is not None and session.can_edit()


def watch_editing_keys():
    """Take Ctrl+C and Ctrl+V for live models (once): installed after FreeCAD's shortcut
    manager, the filter sees the keys first."""
    if _state.get("keys") is None:
        _state["keys"] = EditingKeys()
        QtGui.QApplication.instance().installEventFilter(_state["keys"])


def paste_aligned_to_current_view(view):
    """Revit's Paste ▸ Aligned to Current View: the clipboard's elements in the same place on
    the level of the floor plan in front."""
    import tetragon_views

    record = tetragon_views.active_record()
    level = record["spec"].get("level") if record is not None else None
    if not level:
        view.message("Open a level's floor plan to paste aligned to it.")
        return

    def choose(_, levels):
        if level in {s["id"] for s in levels}:
            return [level]
        view.message(
            "The clipboard's elements are on this plan's level already: Paste (Ctrl+V) places "
            "copies where you click."
        )
        return []

    paste_aligned_to_levels(view, choose, "Paste Aligned to Current View")


def paste_aligned_to_levels(view, choose=None, label="Paste Aligned to Selected Levels"):
    """Revit's Paste ▸ Aligned to Selected Levels: the clipboard's elements in the same place
    on the levels picked in Select Levels (`choose(view, levels)` for a test, or Aligned to
    Current View), saved as one edit, so one Undo takes them all back."""
    import tetragon_live

    from tetragon import placing

    doc = view.active_document()
    session = tetragon_live._state["sessions"].get(doc.Name) if doc is not None else None
    if session is None or not session.project:
        view.message("Open a project live to paste on its levels.")
        return
    elements = {e["id"]: e for e in session.project["elements"]}
    ids = [i for i in _clipboard["ids"] if i in elements] if _clipboard["doc"] == doc.Name else []
    if not ids:
        view.message("Copy elements to the clipboard first (Ctrl+C).")
        return
    sources = {elements[i]["storey"] for i in ids}
    if len(sources) != 1:
        view.message("Copy elements of one level to paste them aligned to other levels.")
        return
    levels = [s for s in session.project["storeys"] if s["id"] not in sources]
    chosen = (choose or select_levels)(view, levels)
    if not chosen:
        return
    try:
        records, skipped = placing.pasted_to_levels(session.project, ids, chosen)
    except ValueError as exc:
        view.message(str(exc))
        return
    names = {s["id"]: s["name"] for s in session.project["storeys"]}
    notes = "; ".join(f"{i} on {names[level]}: {why}" for i, level, why in skipped)
    if not records:
        view.message(f"Nothing pasted: {notes}." if notes else "Nothing pasted.")
        return

    def done(ok, text):
        view.message(f"{text} Not pasted: {notes}." if ok and notes else text)

    session.edit(records, (), label, done)


class SelectLevels(QtGui.QDialog):
    """Revit's Select Levels, for Paste ▸ Aligned to Selected Levels: Ctrl or Shift picks
    more than one."""

    def __init__(self, levels, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select Levels")
        layout = QtGui.QVBoxLayout(self)
        self.list = QtGui.QListWidget()
        self.list.setAccessibleName("Levels")
        self.list.setSelectionMode(QtGui.QAbstractItemView.ExtendedSelection)
        for level in levels:
            item = QtGui.QListWidgetItem(level["name"])
            item.setData(Qt.UserRole, level["id"])
            self.list.addItem(item)
        layout.addWidget(self.list)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(280, 320)

    def chosen(self):
        """The picked levels' ids, in the list's order."""
        items = [self.list.item(i) for i in range(self.list.count())]
        return [item.data(Qt.UserRole) for item in items if item.isSelected()]


def select_levels(view, levels):
    dialog = SelectLevels(levels, view.main_window())
    return dialog.chosen() if dialog.exec_() == QtGui.QDialog.Accepted else []


def changed(view, doc, text=None):
    view.message(text or summary(doc.Name) or "Visibility changed.")
    try:
        import tetragon_live

        tetragon_live.view_changed()
    except ImportError:
        pass


class VisibilityGraphics(QtGui.QDialog):
    """Revit's Visibility/Graphics, Model Categories: show or hide each category."""

    def __init__(self, view, doc, objects, elements, parent=None):
        super().__init__(parent or view.main_window())
        self.view, self.doc, self.objects, self.elements = view, doc, objects, elements
        self.setWindowTitle(f"Visibility/Graphics Overrides for {doc.Label}")
        layout = QtGui.QVBoxLayout(self)
        layout.addWidget(QtGui.QLabel("Model Categories"))
        self.table = QtGui.QTreeWidget()
        self.table.setAccessibleName("Model categories")
        self.table.setHeaderLabels(["Visibility", "Elements"])
        self.table.setRootIsDecorated(False)
        visible = {id for id, obj in objects.items() if view.visible(obj)}
        self.rows = {}
        for kind, name, count, shown in view_tools.category_rows(elements, visible):
            item = QtGui.QTreeWidgetItem([name, str(count)])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(
                0,
                Qt.Checked if shown else Qt.PartiallyChecked if shown is None else Qt.Unchecked,
            )
            self.table.addTopLevelItem(item)
            self.rows[kind] = item
        self.table.resizeColumnToContents(0)
        layout.addWidget(self.table)
        buttons = QtGui.QDialogButtonBox(
            QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel | QtGui.QDialogButtonBox.Apply
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QtGui.QDialogButtonBox.Apply).clicked.connect(self.apply)
        layout.addWidget(buttons)
        self.resize(360, 420)

    def apply(self):
        state = temporary(self.doc)
        for kind, item in self.rows.items():
            mark = item.checkState(0)
            if mark == Qt.PartiallyChecked:
                continue
            ids = [e["id"] for e in self.elements if e["kind"] == kind]
            state.forget(ids)
            self.view.set_visible([self.objects[id] for id in ids], mark == Qt.Checked)

    def accept(self):
        self.apply()
        super().accept()


class KeyboardShortcuts(QtGui.QDialog):
    """The Revit keys this workbench answers to, as FreeCAD has them bound now."""

    def __init__(self, view, parent=None):
        super().__init__(parent or view.main_window())
        self.setWindowTitle("Keyboard Shortcuts")
        layout = QtGui.QVBoxLayout(self)
        note = QtGui.QLabel(
            "Type the two letters one after the other, as in Revit. Navigation in Tetragon "
            "models: wheel to zoom, middle drag to pan, Shift and middle drag to orbit."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        table = QtGui.QTreeWidget()
        table.setAccessibleName("Keyboard shortcuts")
        table.setHeaderLabels(["Keys", "Command", "Does"])
        table.setRootIsDecorated(False)
        for command, name, keys, help in view_tools.SHORTCUTS:
            bound = view.shortcut(command)
            shown = view_tools.keys_text(bound) if bound else "—"
            item = QtGui.QTreeWidgetItem([shown, name, help])
            if keys and bound != keys:
                item.setToolTip(0, f"Revit's keys {view_tools.keys_text(keys)} are bound elsewhere")
            table.addTopLevelItem(item)
        for column in range(3):
            table.resizeColumnToContents(column)
        layout.addWidget(table)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Close)
        customize = buttons.addButton("Customize…", QtGui.QDialogButtonBox.ActionRole)
        customize.clicked.connect(lambda: view.run("Std_DlgCustomize"))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(620, 560)
