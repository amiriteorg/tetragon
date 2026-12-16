"""Revit's Properties palette and Type Properties for Tetragon models (see tetragon.properties).

The palette shows the selected elements' instance values under Revit's groups and names, with
the Type Selector and Edit Type above them. In a live model every value it changes is saved to
the project through the session (`tetragon apply`, revision-checked), and the model follows; in
a build snapshot it only shows them. FreeCAD's GUI is reached through tetragon_live.FreeCADView.
"""

from __future__ import annotations

import json
import re

from PySide import QtCore, QtGui

from tetragon import properties
from tetragon import studio as logic

Qt = QtCore.Qt
_state = {"dock": None, "schemas": {}}


def number_text(value):
    if value is None:
        return ""
    if isinstance(value, float):
        text = f"{value:.3f}".rstrip("0").rstrip(".")
        return text if text not in ("", "-0") else "0"
    return str(value)


def parse(spec, text):
    """A typed value from an editor's text, or raise ValueError with a reason."""
    kind = (spec or {}).get("type")
    text = text.strip()
    if kind in ("number", "integer"):
        value = float(text.replace(",", "."))
        if kind == "integer":
            if value != int(value):
                raise ValueError("a whole number")
            value = int(value)
        return value
    if kind == "list":  # a point: "x, y"
        parts = [p for p in re.split(r"[;,\s]+", text) if p]
        if len(parts) != 2:
            raise ValueError("two numbers, x and y")
        return [float(p.replace(",", ".")) for p in parts]
    return text


def shown(row):
    value = row["value"]
    if row["mixed"] or value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(number_text(v) for v in value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):  # a product reference: its maker and series, not its record
        named = [str(value[k]) for k in ("manufacturer", "series") if value.get(k)]
        return " · ".join(named) if named else "…"
    spec = row.get("spec") or {}
    if spec.get("labels") and value in spec.get("values", ()):  # a level by its name
        return spec["labels"][spec["values"].index(value)]
    return number_text(value)


class Grid(QtGui.QTreeWidget):
    """Revit's property grid: groups that fold, a parameter column and a value column."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHeaderLabels(["Parameter", "Value"])
        self.setRootIsDecorated(True)
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QtGui.QAbstractItemView.NoSelection)
        self.header().setSectionResizeMode(0, QtGui.QHeaderView.Interactive)
        self.header().setStretchLastSection(True)
        self.setColumnWidth(0, 150)
        self.folded = set()
        self.itemCollapsed.connect(lambda item: self.folded.add(item.text(0)))
        self.itemExpanded.connect(lambda item: self.folded.discard(item.text(0)))

    def fill(self, groups, editor):
        """`groups` as tetragon.properties makes them; `editor(row)` returns a value widget.
        Every row is as tall as the tallest editor, as Revit's palette rows hold their boxes:
        a row is sized to its text, and a combo box (View Scale) stands taller than that, so it
        overlapped the row below."""
        self.clear()
        items, widgets = [], []
        for group, rows in groups:
            head = QtGui.QTreeWidgetItem([group])
            head.setFirstColumnSpanned(True)
            font = head.font(0)
            font.setBold(True)
            head.setFont(0, font)
            self.addTopLevelItem(head)
            items.append(head)
            for row in rows:
                item = QtGui.QTreeWidgetItem([row["label"]])
                spec = row["spec"] or {}
                tip = spec.get("description") or ""
                if spec.get("unit"):
                    tip = f"{tip} ({spec['unit']})".strip()
                item.setToolTip(0, tip or row["key"])
                head.addChild(item)
                widget = editor(row)
                self.setItemWidget(item, 1, widget)
                items.append(item)
                widgets.append(widget)
            head.setExpanded(group not in self.folded)
        height = max([self.fontMetrics().height() + 4, *(w.sizeHint().height() for w in widgets)])
        for item in items:  # uniform rows: the view takes every row's height from the first
            item.setSizeHint(1, QtCore.QSize(1, height))


def editor(row, commit, enabled=True):
    """A value widget for a palette row; `commit(row, value)` runs when the value is set."""
    spec = row["spec"] or {}
    kind = spec.get("type")
    if not row["editable"] or not enabled:
        unit = spec.get("unit")
        space = "" if unit == "°" else " "  # 90°, but 6000 mm
        label = QtGui.QLabel(shown(row) + (f"{space}{unit}" if unit and shown(row) else ""))
        label.setEnabled(row["editable"] is False and enabled)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if not enabled and row["editable"]:
            label.setEnabled(False)
        return label
    if row["key"] in properties.STRUCTURE and kind == "list":
        return structure_button(row, commit)
    if kind == "enum":
        box = QtGui.QComboBox()
        labels = spec.get("labels") or spec["values"]
        for value, text in zip(spec["values"], labels, strict=True):
            box.addItem(str(text), value)
        if row["mixed"]:
            box.insertItem(0, "", None)
        box.setCurrentIndex(box.findData(row["value"]) if not row["mixed"] else 0)
        box.activated.connect(
            lambda index: box.itemData(index) is not None and commit(row, box.itemData(index))
        )
        return box
    if kind == "bool":
        box = QtGui.QCheckBox()
        box.setTristate(row["mixed"])
        box.setCheckState(
            Qt.PartiallyChecked if row["mixed"] else Qt.Checked if row["value"] else Qt.Unchecked
        )
        box.clicked.connect(lambda checked: commit(row, bool(checked)))
        return box
    field = QtGui.QLineEdit(shown(row))
    field.setFrame(False)
    if row["mixed"]:
        field.setPlaceholderText("varies")
    if spec.get("unit"):
        field.setToolTip(spec["unit"])
    original = field.text()

    def finished():
        if field.text() == original or (row["mixed"] and not field.text().strip()):
            return
        try:
            value = parse(spec, field.text())
        except ValueError as exc:
            field.setStyleSheet("color: #d64545;")
            field.setToolTip(f"Enter {exc}" if str(exc) else "Not a valid value")
            return
        commit(row, value)

    field.editingFinished.connect(finished)
    return field


def structure_button(row, commit):
    """Revit's Structure › Edit…: a wall's layers, or a stacked wall's parts, in Studio's own
    editor (tetragon_studio.LayersEditor, StackEditor) in a dialog; OK commits the value."""
    count = len(row["value"] or [])
    noun = "parts" if row["key"] == "stack" else "layers"
    edit = QtGui.QPushButton(f"Edit… ({count} {noun})" if count else "Edit…")
    edit.setAccessibleName(f"Edit {row['label']}")

    def opened():
        import tetragon_studio

        dialog = QtGui.QDialog(edit.window())
        dialog.setWindowTitle("Edit Assembly" if row["key"] == "layers" else "Edit Stacked Wall")
        layout = QtGui.QVBoxLayout(dialog)
        editor = (tetragon_studio.StackEditor() if row["key"] == "stack"
                  else tetragon_studio.LayersEditor())  # fmt: skip
        editor.set_value(row["value"])
        layout.addWidget(editor)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(560, 220)
        edit.dialog = dialog  # kept for tests and while it is open
        if dialog.exec_():
            value = editor.value()
            row["value"] = value
            edit.setText(f"Edit… ({len(value)} {noun})" if value else "Edit…")
            commit(row, value)

    edit.clicked.connect(opened)
    return edit


class PropertiesPalette(QtGui.QWidget):
    """Revit's Properties palette for the active Tetragon model's selection."""

    def __init__(self, view, runner, parent=None):
        super().__init__(parent)
        self.view, self.runner = view, runner
        self.elements, self.doc_name, self.session = [], None, None
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self.types = QtGui.QComboBox()
        self.types.setAccessibleName("Type Selector")
        self.types.setMinimumHeight(40)
        font = self.types.font()
        font.setPointSizeF(font.pointSizeF() * 1.15)
        self.types.setFont(font)
        self.types.activated.connect(self._type_chosen)
        layout.addWidget(self.types)
        row = QtGui.QHBoxLayout()
        self.category = QtGui.QLabel("")
        # Revit's drop-down for several categories: Common, or one category's elements.
        self.narrow = QtGui.QComboBox()
        self.narrow.setAccessibleName("Category filter")
        self.narrow.activated.connect(self._narrowed)
        self.narrow.hide()
        self.narrowed = (None, None)  # (the selection's ids, the category chosen for them)
        self.edit_type = QtGui.QPushButton("Edit Type")
        self.edit_type.clicked.connect(self.open_type_properties)
        row.addWidget(self.category, 1)
        row.addWidget(self.narrow, 1)
        row.addWidget(self.edit_type)
        layout.addLayout(row)
        self.grid = Grid()
        self.grid.setAccessibleName("Properties")
        layout.addWidget(self.grid, 1)
        self.status = QtGui.QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self.refresh)
        self.load_schemas()
        self.refresh()

    # ---------------------------------------------------------------- data

    def load_schemas(self):
        if _state["schemas"]:
            return
        python = logic.client_python()
        if not python.is_file():
            return
        import tetragon_live

        command = logic.cli_command(python, tetragon_live.workspace(), "family-schema")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if ok:
                _state["schemas"].update(data)
                self.refresh()

        self.runner.start(command[0], command[1:], done, key="palette-schemas")

    def later(self):
        self.timer.start()

    def selection(self):
        """(document, session, element records, model objects by id) of the selection."""
        import tetragon_live

        doc = self.view.active_document()
        if doc is None:
            return None, None, [], {}
        objects = {
            o.TetragonId: o
            for o in doc.Objects
            if hasattr(o, "TetragonId") and hasattr(o, "Specification")
        }
        ids = [i for i in self.view.selected_ids(doc.Name) if i in objects]
        session = tetragon_live._state["sessions"].get(doc.Name)
        if session is not None and session.project is not None:
            records = {e["id"]: e for e in session.project["elements"]}
            elements = [records[i] for i in ids if i in records]
        else:
            elements = [json.loads(objects[i].Specification) for i in ids]
        return doc, session, elements, objects

    def levels(self, doc, session):
        import tetragon_live

        project = session.project if session is not None else tetragon_live.model_project(doc)
        return (project or {}).get("storeys", [])

    def refresh(self):
        doc, session, elements, objects = self.selection()
        if session is not self.session:
            if self.session is not None:
                try:
                    self.session.changed.disconnect(self.later)
                    self.session.state_changed.disconnect(self.later)
                except (RuntimeError, TypeError):
                    pass
            self.session = session
            if session is not None:
                session.changed.connect(self.later)
                session.state_changed.connect(self.later)
        self.elements, self.doc_name = elements, doc.Name if doc else None
        self.drawing = self.annotation = None
        editable = bool(session and session.can_edit())
        self.types.clear()
        self.narrow.hide()
        self.category.show()
        if not elements and self.show_view(session, editable):
            return
        if not elements:
            self.category.setText("")
            self.edit_type.setEnabled(False)
            self.types.setEnabled(False)
            self.types.addItem("No selection")
            self.grid.clear()
            self.status.setText(
                "Select Tetragon elements to see their properties."
                if doc is not None
                else "Open a project to see properties."
            )
            return
        kinds = {e["kind"] for e in elements}
        if len(kinds) > 1:
            # Revit's drop-down: Common, or one category's elements, the selection as it is.
            ids = [e["id"] for e in elements]
            choices = properties.category_choices(elements)
            chosen = self.narrowed[1] if self.narrowed[0] == ids else None
            self.narrowed = (ids, chosen)
            self.narrow.clear()
            for label, kind in choices:
                self.narrow.addItem(label, kind)
            self.narrow.setCurrentIndex(max(0, self.narrow.findData(chosen)))
            self.narrow.show()
            self.category.hide()
            if chosen in kinds:
                elements = [e for e in elements if e["kind"] == chosen]
                self.elements = elements
                kinds = {chosen}
        project_elements = session.project["elements"] if session else elements
        if properties.is_stair(elements, project_elements):
            # A stair is one element, as in Revit, though Tetragon builds it from parts.
            self.types.addItem(properties.STAIR_TYPE, None)
            self.types.setEnabled(False)
            self.category.setText("Stairs (1)")
            self.edit_type.setEnabled(False)
            groups = properties.stair_palette(elements, self.levels(doc, session))
            self.grid.fill(groups, lambda row: editor(row, self.commit_stair, editable))
            self.status.setText("")
            return
        if len(kinds) == 1:
            kind = next(iter(kinds))
            names = {properties.type_name(e) for e in elements}
            for name, source, count in properties.project_types(project_elements, kind):
                self.types.addItem(f"{name}  ({count})", source)
            current = next(iter(names)) if len(names) == 1 else None
            index = next(
                (
                    i
                    for i in range(self.types.count())
                    if self.types.itemText(i).startswith(f"{current}  (")
                ),
                -1,
            )
            if index < 0:
                self.types.insertItem(0, "Multiple types", None)
                index = 0
            self.types.setCurrentIndex(index)
        else:
            self.types.addItem("Multiple categories", None)
        self.types.setEnabled(editable and len(kinds) == 1)
        self.category.setText(properties.category(elements))
        self.edit_type.setEnabled(len(kinds) == 1 and bool(_state["schemas"]))
        metrics = {}
        for element in elements:
            obj = objects.get(element["id"])
            metric = {}
            if element["kind"] == "wall":
                from tetragon.wall_arcs import length

                metric["length_mm"] = round(length(element), 1)  # along a curved wall's arc
            try:
                metric["volume_m3"] = round(obj.Shape.Volume / 1e9, 3)
            except (AttributeError, RuntimeError):
                pass
            metrics[element["id"]] = metric
        groups = properties.palette(elements, _state["schemas"], self.levels(doc, session), metrics)
        self.grid.fill(groups, lambda row: editor(row, self.commit, editable))
        if session is None:
            self.status.setText("A build snapshot: go live in the project browser to edit.")
        elif session.editing:
            self.status.setText("Saving…")
        elif not editable:
            self.status.setText(session.message)
        else:
            self.status.setText("")

    def show_view(self, session, editable):
        """Revit's Properties with nothing selected: the view in front's, if it shows one of
        the project's drawings. False if there is none to show."""
        try:
            import tetragon_views

            record = tetragon_views.active_record()
        except (ImportError, AttributeError, RuntimeError):  # FreeCAD without its main window
            return False
        drawing = tetragon_views.drawing_of(record) if record is not None else None
        project = tetragon_views.project_of(record) if drawing is not None else None
        if drawing is None or project is None:
            return False
        if self.show_annotation(record, editable):
            return True
        from tetragon.view_tools import VIEW_TITLES

        self.drawing = drawing["id"]
        kind = VIEW_TITLES.get(drawing["kind"], "View")
        self.types.addItem(kind)
        self.types.setEnabled(False)
        self.category.setText(f"{kind}: {drawing['title']}")
        self.edit_type.setEnabled(False)
        groups = properties.view_palette(drawing, project)
        self.grid.fill(groups, lambda row: editor(row, self.commit_view, editable))
        self.status.setText("" if editable else "Go live in the project browser to edit the view.")
        return True

    def show_annotation(self, record, editable):
        """Revit's Properties of an annotation selected in the view in front (tetragon_datums):
        a region's fill pattern, colour, line style and area, a note's text and size."""
        import tetragon_datums

        from tetragon.detailing import FILL_PATTERNS
        from tetragon.view_tools import ANNOTATION_NAMES

        held = tetragon_datums.selected_annotation(record)
        if held is None:
            return False
        annotation, drawing = held
        self.drawing, self.annotation = drawing["id"], annotation["id"]
        name = ANNOTATION_NAMES[annotation["kind"]]
        kind = annotation["kind"]
        self.types.addItem(
            FILL_PATTERNS[annotation["fill_pattern"]] if kind == "filled_region" else name
        )
        self.types.setEnabled(False)
        self.category.setText(f"{name} (1)")
        self.edit_type.setEnabled(False)
        project = self.session.project if self.session is not None else None
        groups = properties.annotation_palette(annotation, drawing, project)
        self.grid.fill(groups, lambda row: editor(row, self.commit_annotation, editable))
        self.status.setText("" if editable else "Go live in the project browser to edit it.")
        return True

    # ---------------------------------------------------------------- edits

    def commit_annotation(self, row, value):
        """A value of the annotation selected in the view in front changed: its view's drawing
        is saved with it, and it stays selected."""
        if self.session is None or self.drawing is None:
            return
        drawing = next(
            (d for d in self.session.project["drawings"] if d["id"] == self.drawing), None
        )
        try:
            if drawing is None:
                raise ValueError("Its view is gone")
            from tetragon.detail_components import family_map

            record = properties.annotation_edited(drawing, self.annotation, row["key"], value,
                                                  family_map(self.session.project))  # fmt: skip
        except (TypeError, ValueError) as exc:
            self.reported(False, f"{exc}.")
            return
        self.status.setText("Saving…")
        spec = row["spec"] or {}
        labels = dict(zip(spec.get("values", ()), spec.get("labels", ()), strict=False))
        shown = labels.get(value, value)
        self.session.edit((), (), f"{row['label']} = {shown}", self.reported, drawings=[record])

    def commit_view(self, row, value):
        """A value of the view in front changed: its drawing is saved with it."""
        if self.session is None or self.drawing is None:
            return
        extent = None
        if row["key"].startswith("crop_"):  # a first crop region goes round the model
            import tetragon_views

            extent = tetragon_views.model_extent(self.session.doc_name)
        try:
            record = properties.view_edited(
                self.session.project, self.drawing, row["key"], value, extent
            )
        except (TypeError, ValueError) as exc:
            self.reported(False, f"{exc}.")
            return
        self.status.setText("Saving…")
        spec = row["spec"] or {}
        labels = dict(zip(spec.get("values", ()), spec.get("labels", ()), strict=False))
        shown = labels.get(value, value)
        self.session.edit((), (), f"{row['label']} = {shown}", self.reported, drawings=[record])

    def commit_stair(self, row, value):
        """A stair's value changed: it is drawn again with it, keeping its runs, turns and
        name, and saved as one stair element (an older stair's parts give way to it); it stays
        selected."""
        from tetragon import placing

        session, chosen = self.session, list(self.elements)
        if session is None or not chosen:
            return
        stair = chosen[0] if len(chosen) == 1 and chosen[0]["kind"] == "stair" else chosen
        name = {"width": "width_mm", "going": "going_mm", "desired": "risers"}[row["key"]]
        try:
            value = int(value) if name == "risers" else float(value)
            record = placing.stair_record(
                placing.stair_redrawn(session.project, stair, **{name: value})
            )
        except (TypeError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.status.setText("Saving…")
        old = [e["id"] for e in chosen if e["id"] != record["id"]]
        label = f"{record['id'].replace('_', ' ').capitalize()}: {row['label']} = {value:g}"

        def saved(ok, text):
            self.reported(ok, text)
            doc = session.document()
            if ok and doc is not None:
                objects = [o for o in doc.Objects if getattr(o, "TetragonId", None) == record["id"]]
                self.view.select(doc, objects)

        session.edit([record], old, label, saved)

    def commit(self, row, value):
        if self.session is None or not self.elements:
            return
        try:
            records = properties.edited(
                self.elements, row["key"], value, self.session.project["elements"]
            )
        except ValueError as exc:  # a host of new work demolished
            self.reported(False, str(exc))
            return
        self.status.setText("Saving…")
        self.session.edit(records, (), f"{row['label']} = {value}", self.reported)

    def reported(self, ok, text):
        self.status.setText(text if not ok else "")
        if not ok:
            self.status.setStyleSheet("color: #d64545;")
        else:
            self.status.setStyleSheet("")
        self.view.message(text)
        self.later()

    def _narrowed(self, index):
        self.narrowed = (self.narrowed[0], self.narrow.itemData(index))
        self.refresh()

    def _type_chosen(self, index):
        source = self.types.itemData(index)
        if source is None or self.session is None:
            return
        ids = [e["id"] for e in self.elements]
        records = properties.switched(self.session.project["elements"], ids, source)
        name = self.types.itemText(index).rsplit("  (", 1)[0]
        self.session.edit(records, (), f"Type = {name}", self.reported)

    def open_type_properties(self):
        if not self.elements:
            return
        TypeProperties(self, self.elements[0]).exec_()


class TypeProperties(QtGui.QDialog):
    """Revit's Type Properties for one element's type. OK saves the type values on every
    instance of the type in the project: through its family when it has a saved one, else on
    each element of the same type."""

    def __init__(self, palette, element):
        super().__init__(palette.window())
        self.palette, self.element = palette, element
        self.session = palette.session
        self.values = {}
        self.setWindowTitle("Type Properties")
        kind = element["kind"]
        project = self.session.project["elements"] if self.session else palette.elements
        from tetragon.view_tools import all_instances

        self.instances = all_instances(project, [element["id"]])
        layout = QtGui.QVBoxLayout(self)
        form = QtGui.QFormLayout()
        family = element.get("family")
        from tetragon.live import CATEGORIES

        self.family = QtGui.QLabel(family or f"System Family: {CATEGORIES[kind]}")
        form.addRow("Family:", self.family)
        type_row = QtGui.QHBoxLayout()
        self.type = QtGui.QLabel(properties.type_name(element))
        self.duplicate = QtGui.QPushButton("Duplicate…")
        self.duplicate.clicked.connect(self.duplicated)
        type_row.addWidget(self.type, 1)
        type_row.addWidget(self.duplicate)
        form.addRow("Type:", type_row)
        layout.addLayout(form)
        layout.addWidget(QtGui.QLabel("Type Parameters"))
        self.grid = Grid()
        schema = _state["schemas"].get(kind, {})
        editable = bool(self.session and self.session.can_edit())
        self.grid.fill(
            properties.type_rows(element, schema), lambda row: editor(row, self.changed, editable)
        )
        layout.addWidget(self.grid, 1)
        count = len(self.instances)
        self.note = QtGui.QLabel(
            f"These values apply to {count} element{'s' if count != 1 else ''} of this type."
        )
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QtGui.QDialogButtonBox(
            QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel | QtGui.QDialogButtonBox.Apply
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QtGui.QDialogButtonBox.Apply).clicked.connect(self.apply)
        layout.addWidget(buttons)
        self.duplicate.setEnabled(editable)
        for button in (QtGui.QDialogButtonBox.Ok, QtGui.QDialogButtonBox.Apply):
            buttons.button(button).setEnabled(editable)
        self.resize(460, 600)

    def changed(self, row, value):
        self.values[row["key"]] = value

    def apply(self):
        if not self.values or self.session is None:
            return
        records = properties.with_type(
            self.session.project["elements"], self.instances, self.values
        )
        label = f"Type {self.type.text()}: " + ", ".join(self.values)
        self.session.edit(records, (), label, self.palette.reported)
        self.values = {}

    def accept(self):
        self.apply()
        super().accept()

    def duplicated(self):
        """Revit's Duplicate: a new type for the selected elements only."""
        name, ok = QtGui.QInputDialog.getText(self, "Name", "Name:", text=f"{self.type.text()} 2")
        if ok and name.strip():
            self.duplicate_as(name.strip())
            super().accept()

    def duplicate_as(self, name):
        """Give the selected elements this dialog's type values as a type of their own."""
        if self.session is None:
            return
        ids = [e["id"] for e in self.palette.elements]
        records = properties.with_type(self.session.project["elements"], ids, self.values)
        for record in records:
            record.pop("family", None)
            record.pop("family_revision", None)
        self.session.edit(records, (), f"Duplicate type {name}", self.palette.reported)
        self.values = {}


class PropertiesDock(QtGui.QDockWidget):
    def __init__(self, parent=None, view=None):
        super().__init__("Properties", parent)
        self.setObjectName("TetragonProperties")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        import tetragon_live
        import tetragon_studio

        self.runner = tetragon_studio.Runner(self)
        self.palette = PropertiesPalette(view or tetragon_live.FreeCADView(), self.runner, self)
        self.setWidget(self.palette)
        self.setMinimumWidth(260)
        self.observer = None

    def watch_gui(self):
        import FreeCADGui as Gui

        palette = self.palette

        class Selection:
            def _later(self, *_):
                palette.later()

            addSelection = removeSelection = setSelection = clearSelection = _later

        self.observer = Selection()
        Gui.Selection.addObserver(self.observer)
        area = Gui.getMainWindow().findChild(QtGui.QMdiArea)
        if area is not None:
            area.subWindowActivated.connect(lambda _: palette.later())
        self.destroyed.connect(lambda *_: self.unwatch())

    def unwatch(self):
        if self.observer is not None:
            try:
                import FreeCADGui as Gui

                Gui.Selection.removeObserver(self.observer)
            except (ImportError, RuntimeError):
                pass
            self.observer = None


def dock():
    import FreeCADGui as Gui

    current = _state["dock"]
    try:
        if current is not None:
            current.isVisible()
            return current
    except RuntimeError:
        pass
    window = Gui.getMainWindow()
    current = PropertiesDock(window)
    current.watch_gui()
    _state["dock"] = current
    window.addDockWidget(Qt.LeftDockWidgetArea, current)
    app = QtCore.QCoreApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(current.unwatch)
    return current


def toggle():
    """Show or hide the Properties palette (Revit's PP)."""
    current = _state["dock"]
    try:
        if current is not None and current.isVisible():
            current.hide()
            return current
    except RuntimeError:
        pass
    current = dock()
    current.show()
    current.raise_()
    current.palette.refresh()
    return current
