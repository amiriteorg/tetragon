"""Revit's schedules in a live Tetragon model: each opens in a window of its own ("Schedule:
Door Schedule"), a table of the project's doors, windows, walls, floors, stairs or rooms
(tetragon.schedules), filled again after every revision.

As in Revit, a cell of a row's own value (Mark, Sill Height, a room's Name) edits that element,
and a cell of its type's value (a door's Width) edits every element of the type; the edit is
saved through the live session (`tetragon apply`), so Undo takes it back. Selecting rows
selects their elements in the model; Highlight in Model shows them in the last view used.
Itemize every instance off lists each type once with its count. Export saves the schedule as
CSV. *Schedules* (View › Create) opens one by category.
"""

from __future__ import annotations

from pathlib import Path

from PySide import QtCore, QtGui

from tetragon import schedules

Qt = QtCore.Qt
# Open schedules: (document, kind) -> ScheduleWindow.
_open = {}


def mdi():
    import FreeCADGui as Gui

    return Gui.getMainWindow().findChild(QtGui.QMdiArea)


def open_schedule(session, kind):
    """Open (or bring forward) a schedule of the live model's project."""
    key = (session.doc_name, kind)
    window = _open.get(key)
    try:
        if window is not None:
            mdi().setActiveSubWindow(window.frame)
            return window
    except RuntimeError:  # its window was closed
        _open.pop(key, None)
    window = ScheduleWindow(session, kind)
    frame = mdi().addSubWindow(window)
    frame.setAttribute(Qt.WA_DeleteOnClose)
    window.frame = frame
    frame.setWindowTitle(window.windowTitle())
    frame.resize(760, 420)
    frame.show()
    mdi().setActiveSubWindow(frame)
    _open[key] = window
    window.destroyed.connect(lambda *_: _open.pop(key, None))
    return window


def model_changed(doc_name):
    """The live model followed a revision: its open schedules are filled again."""
    for (doc, kind), window in list(_open.items()):
        if doc != doc_name:
            continue
        try:
            window.fill()
        except RuntimeError:  # its window was closed
            _open.pop((doc, kind), None)


def new_schedule():
    """Revit's View › Schedules › Schedule/Quantities: choose a category; its schedule opens."""
    import FreeCAD as App
    import tetragon_live
    import tetragon_place

    view = tetragon_live.FreeCADView()
    session = tetragon_place.session_for(App.ActiveDocument)
    if session is None or session.project is None:
        view.message("Open a project live to see its schedules.")
        return None
    offered = schedules.available(session.project)
    if not offered:
        view.message("The project has nothing to schedule yet.")
        return None
    titles = [title for _, title in offered]
    title, ok = QtGui.QInputDialog.getItem(
        view.main_window(), "New Schedule", "Category:", titles, 0, False
    )
    if not ok:
        return None
    return open_schedule(session, offered[titles.index(title)][0])


class ScheduleWindow(QtGui.QWidget):
    def __init__(self, session, kind, parent=None):
        super().__init__(parent)
        self.session, self.kind = session, kind
        self.frame, self.schedule, self.filling = None, None, False
        self.title = schedules.SCHEDULES[kind][0]
        self.setWindowTitle(f"Schedule: {self.title}")
        self.setAccessibleName(self.title)
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # FreeCAD themes with a stylesheet its palette doesn't show: colour the bars as the
        # sheets' are, from the theme Studio reads.
        import tetragon_studio

        dark = tetragon_studio.freecad_prefers_dark()
        background, colour = ("#2a2a2a", "#e8e8e8") if dark else ("#f2f2f2", "#202020")
        style = (
            f"#ScheduleBar, #ScheduleFooter {{ background: {background}; }}"
            f" #ScheduleBar QLabel, #ScheduleBar QCheckBox, #ScheduleFooter QLabel"
            f" {{ color: {colour}; }}"
        )
        strip = QtGui.QWidget()
        strip.setObjectName("ScheduleBar")
        strip.setStyleSheet(style)
        bar = QtGui.QHBoxLayout(strip)
        bar.setContentsMargins(8, 4, 8, 4)
        heading = QtGui.QLabel(f"<{self.title}>")  # as Revit heads a schedule
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)
        bar.addWidget(heading)
        bar.addStretch(1)
        self.itemize = QtGui.QCheckBox("Itemize every instance")
        self.itemize.setChecked(True)
        self.itemize.setEnabled(kind != "room")
        self.itemize.toggled.connect(lambda _: self.fill())
        bar.addWidget(self.itemize)
        highlight = QtGui.QPushButton("Highlight in Model")
        highlight.clicked.connect(self.highlight)
        bar.addWidget(highlight)
        export = QtGui.QPushButton("Export…")
        export.clicked.connect(self.export)
        bar.addWidget(export)
        layout.addWidget(strip)
        self.table = QtGui.QTableWidget()
        self.table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self.changed)
        self.table.itemSelectionChanged.connect(self.selected)
        layout.addWidget(self.table, 1)
        bottom = QtGui.QWidget()
        bottom.setObjectName("ScheduleFooter")
        bottom.setStyleSheet(style)
        footer = QtGui.QHBoxLayout(bottom)
        footer.setContentsMargins(8, 4, 8, 4)
        self.total = QtGui.QLabel("")
        footer.addWidget(self.total)
        footer.addStretch(1)
        self.status = QtGui.QLabel("")
        footer.addWidget(self.status)
        layout.addWidget(bottom)
        self.fill()

    # ---------------------------------------------------------------- the table

    def fill(self):
        """The table from the project as the session has it now; selected rows stay selected."""
        if self.session.project is None:
            return
        keep = set(self.selected_ids())
        self.filling = True
        try:
            itemize = self.itemize.isChecked() or self.kind == "room"
            self.schedule = schedules.table(self.session.project, self.kind, itemize)
            columns = self.schedule["columns"]
            labels = [c["label"] + (f" ({c['unit']})" if c["unit"] else "") for c in columns]
            if not itemize:
                labels.append("Count")
            self.table.clear()
            self.table.setColumnCount(len(labels))
            self.table.setHorizontalHeaderLabels(labels)
            rows = self.schedule["rows"]
            self.table.setRowCount(len(rows))
            for r, row in enumerate(rows):
                for c, column in enumerate(columns):
                    item = QtGui.QTableWidgetItem(row["cells"][c])
                    flags = Qt.ItemIsSelectable | Qt.ItemIsEnabled
                    # Without itemizing, a row is a type: only its type's values are its own.
                    if column["edit"] and (itemize or column["edit"] == "type"):
                        flags |= Qt.ItemIsEditable
                    item.setFlags(flags)
                    if column["unit"]:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    item.setData(Qt.UserRole, (r, column["key"]))
                    self.table.setItem(r, c, item)
                if not itemize:
                    count = QtGui.QTableWidgetItem(str(row["count"]))
                    count.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                    count.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.table.setItem(r, len(columns), count)
                if keep & set(row["ids"]):
                    self.table.selectRow(r)
            self.table.resizeColumnsToContents()
            self.total.setText(self.schedule["total"])
        finally:
            self.filling = False

    def selected_ids(self):
        if self.schedule is None:
            return []
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [id for r in rows for id in self.schedule["rows"][r]["ids"]]

    def say(self, text, error=False):
        self.status.setText(text)
        self.status.setStyleSheet("color: #d64545;" if error else "")

    # ---------------------------------------------------------------- edits

    def changed(self, item):
        if self.filling or self.schedule is None:
            return
        r, key = item.data(Qt.UserRole)
        row = self.schedule["rows"][r]
        try:
            batch = schedules.edited(self.session.project, self.kind, row["ids"], key, item.text())
        except ValueError as exc:
            self.say(str(exc), True)
            QtCore.QTimer.singleShot(0, self.fill)  # the cell shows the saved value again
            return
        if not self.session.can_edit():
            self.say("The model can't take edits now.", True)
            QtCore.QTimer.singleShot(0, self.fill)
            return
        label = next(c["label"] for c in self.schedule["columns"] if c["key"] == key)
        changed = len(batch["elements"]) + len(batch["rooms"])
        what = f"{changed} element{'s' if changed != 1 else ''}"
        self.say("Saving…")

        def saved(ok, text):
            self.say(text, not ok)
            if not ok:
                self.fill()

        self.session.edit(
            batch["elements"], (), f"{self.title}: {label} of {what}", saved, rooms=batch["rooms"]
        )

    # ---------------------------------------------------------------- the model

    def objects(self, ids):
        doc = self.session.document()
        if doc is None:
            return None, []
        by_id = {o.TetragonId: o for o in doc.Objects if hasattr(o, "TetragonId")}
        return doc, [by_id[i] for i in ids if i in by_id]

    def selected(self):
        """Selecting rows selects their elements in the model, as in Revit."""
        if self.filling:
            return
        import tetragon_live

        doc, objects = self.objects(self.selected_ids())
        if doc is None or not objects:
            return
        area = mdi()
        front = area.activeSubWindow() if area is not None else None
        tetragon_live.FreeCADView().select(doc, objects)
        if front is None:
            return

        def stay():
            # FreeCAD's tree brings the model's view forward on a selection (its Sync view),
            # which would close a cell's editor: the schedule stays in front, as Revit's does.
            try:
                if area.activeSubWindow() is not front:
                    area.setActiveSubWindow(front)
                    self.table.setFocus()
            except RuntimeError:  # the schedule was closed
                pass

        stay()
        QtCore.QTimer.singleShot(0, stay)

    def highlight(self):
        """Revit's Highlight in Model: the selected rows' elements, selected and fitted in the
        view of the model used last."""
        import tetragon_live
        import tetragon_views

        doc, objects = self.objects(self.selected_ids())
        if doc is None or not objects:
            self.say("Select rows of elements to highlight.", True)
            return
        frames = [r["window"] for r in tetragon_views._views.values() if r["doc"] == doc.Name]
        history = mdi().subWindowList(QtGui.QMdiArea.ActivationHistoryOrder)
        frame = next((f for f in reversed(history) if any(f == w for w in frames)), None)
        if frame is not None:
            mdi().setActiveSubWindow(frame)
        view = tetragon_live.FreeCADView()
        view.select(doc, objects)
        view.fit_selection()

    def export(self):
        """Revit's Export › Reports › Schedule, as CSV."""
        name = self.title.lower().replace(" ", "-") + ".csv"
        path, _ = QtGui.QFileDialog.getSaveFileName(
            self, "Export Schedule", str(Path.home() / name), "CSV (*.csv)"
        )
        if path:
            self.write(path)

    def write(self, path):
        Path(path).write_text(schedules.delimited(self.schedule), encoding="utf-8")
        self.say(f"Exported to {Path(path).name}.")
        return Path(path)
