"""Revit's Family Editor for the selected element's family, in a live Tetragon model.

*Edit Family* (Modify tab) opens it on a door, window, balcony, gutter or sweep that is an
instance of a family. Its type parameters (Revit's Family Types) stand beside a live preview of
the element (Studio's family preview). *Load into Project* saves the family as a new revision
of Tetragon's saved family library and moves its instances in this project to it, keeping each
instance's overrides (`tetragon update-family-instances`, as Revit asks to overwrite the
existing version). A built-in family changes only with Tetragon: *Save As New Family* saves a
custom family built on it, and the selected instances take it.

Every write goes through the library's and the project's revision checks: the family through
`save-family --revision`, the instances through the live session, so Undo takes them back.
"""

from __future__ import annotations

import json
import re

from PySide import QtCore, QtGui

from tetragon import properties

Qt = QtCore.Qt
_state = {"editor": None}


def editable_family(session, ids):
    """The one element to edit the family of, or a reason why there is none."""
    if session is None or not session.can_edit():
        return None, "Open a project live to edit its families."
    elements = [e for e in session.project["elements"] if e["id"] in set(ids)]
    if len(elements) != 1:
        return None, "Select one instance of a family to edit its family."
    element = elements[0]
    if not element.get("family"):
        return None, (
            f"{element['id']} is of a system family: edit its type in Type Properties (Edit Type)."
        )
    return element, None


def open_editor(view=None):
    import FreeCAD as App
    import tetragon_live
    import tetragon_place
    import tetragon_properties

    view = view or tetragon_live.FreeCADView()
    doc = App.ActiveDocument
    session = tetragon_place.session_for(doc)
    ids = view.selected_ids(doc.Name) if doc is not None else []
    element, reason = editable_family(session, ids)
    if element is None:
        view.message(reason)
        return None
    schema = tetragon_properties._state["schemas"].get(element["kind"], {})
    editor = FamilyEditor(session, element, schema, view.main_window())
    _state["editor"] = editor
    editor.show()
    editor.load()
    return editor


class FamilyEditor(QtGui.QDialog):
    def __init__(self, session, element, schema, parent=None):
        super().__init__(parent)
        import tetragon_properties
        import tetragon_studio

        self.session, self.element, self.schema = session, element, schema
        self.family_id = element["family"]
        self.info = None  # `tetragon family`: source, resolved parameters, own record
        self.values = {}
        self.setWindowTitle(f"Family Editor - {self.family_id}")
        self.setAccessibleName("Family Editor")
        layout = QtGui.QVBoxLayout(self)
        self.heading = QtGui.QLabel(f"Family: {self.family_id}")
        font = self.heading.font()
        font.setBold(True)
        self.heading.setFont(font)
        layout.addWidget(self.heading)
        split = QtGui.QHBoxLayout()
        left = QtGui.QVBoxLayout()
        left.addWidget(QtGui.QLabel("Family Types"))
        self.grid = tetragon_properties.Grid()
        left.addWidget(self.grid, 1)
        split.addLayout(left, 1)
        self.preview = tetragon_studio.FamilyPreview()
        self.preview.setMinimumWidth(320)
        split.addWidget(self.preview, 1)
        layout.addLayout(split, 1)
        self.note = QtGui.QLabel("Loading the family…")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QtGui.QDialogButtonBox()
        self.load_button = buttons.addButton("Load into Project", QtGui.QDialogButtonBox.AcceptRole)
        self.load_button.clicked.connect(self.load_into_project)
        self.load_button.setEnabled(False)
        close = buttons.addButton(QtGui.QDialogButtonBox.Close)
        close.clicked.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(820, 560)

    # ---------------------------------------------------------------- loading

    def load(self):
        """The family (`tetragon family`), after its kind's parameter schema if the Properties
        palette hasn't loaded the schemas yet."""
        from tetragon import studio as logic

        def family(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.note.setText(data)
                return
            self.loaded(data)

        def schema(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if ok:
                self.schema = data
            self.session.cli(["family", self.family_id], family, key=f"family-{self.family_id}")

        if self.schema:
            self.session.cli(["family", self.family_id], family, key=f"family-{self.family_id}")
        else:
            kind = self.element["kind"]
            self.session.cli(["family-schema", kind], schema, key=f"family-schema-{kind}")

    def loaded(self, info):
        import tetragon_properties

        self.info = info
        builtin = info["source"] != "custom"
        revision = (info.get("family") or {}).get("revision")
        self.heading.setText(
            f"Family: {self.family_id}" + (" (built in)" if builtin else f" (revision {revision})")
        )
        self.load_button.setText("Save As New Family…" if builtin else "Load into Project")
        self.load_button.setEnabled(True)
        shown = {**self.element, **info["parameters"]}
        self.grid.fill(
            properties.type_rows(shown, self.schema),
            lambda row: tetragon_properties.editor(row, self.changed, True),
        )
        count = sum(
            1 for e in self.session.project["elements"] if e.get("family") == self.family_id
        )
        if builtin:
            self.note.setText(
                "A built-in family changes only with Tetragon. Save As New Family saves a "
                "family built on it, and the selected instance takes it."
            )
        else:
            self.note.setText(
                f"Load into Project saves revision {revision + 1} of {self.family_id} and moves "
                f"its {count} instance{'s' if count != 1 else ''} in this project to it; values "
                "an instance overrides stay."
            )
        self.draw()

    def changed(self, row, value):
        self.values[row["key"]] = value
        self.draw()

    def spec(self):
        return {**self.element, **(self.info or {}).get("parameters", {}), **self.values}

    def draw(self):
        from tetragon import studio as logic

        try:
            views = logic.family_preview(self.element["kind"], self.spec())
            self.preview.set_view(views[0] if views else None)
        except ValueError as exc:
            self.preview.set_view(None, str(exc))

    # ---------------------------------------------------------------- saving

    def load_into_project(self):
        if self.info is None:
            return
        if self.info["source"] != "custom":
            self.save_as()
            return
        if not self.values:
            self.note.setText("Nothing changed.")
            return
        own = self.info["family"]
        record = {**own, "parameters": {**own["parameters"], **self.values}}
        record.pop("saved_at", None)
        self.save_family(record, own["revision"], self.update_instances)

    def save_as(self):
        name, ok = QtGui.QInputDialog.getText(
            self, "Save As New Family", "Name:", text=f"{self.family_id} (edited)"
        )
        if not ok or not name.strip():
            return
        family_id = family_id_from(name)
        record = {
            "id": family_id,
            "name": name.strip(),
            "kind": self.info["kind"],
            "extends": self.family_id,
            "parameters": dict(self.values),
        }
        self.save_family(record, None, lambda saved: self.take_new_family(saved))

    def save_family(self, record, revision, then):
        from tetragon import studio as logic

        path = self.session.scratch(f"family-{record['id']}.json")
        path.write_text(json.dumps(record))
        args = ["save-family", str(path)]
        if revision is not None:
            args += ["--revision", str(revision)]
        self.note.setText("Saving the family…")
        self.load_button.setEnabled(False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.note.setText(data)
                self.load_button.setEnabled(True)
                return
            then(data)

        self.session.cli(args, done, key=f"save-family-{record['id']}")

    def update_instances(self, saved):
        """Revit's Load into Project: the family's instances here move to the new revision."""
        from tetragon import studio as logic

        session = self.session
        args = [
            "update-family-instances",
            session.project_id,
            self.family_id,
            "--revision",
            str(session.project["revision"]),
            "--dry-run",
        ]

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.note.setText(data)
                self.load_button.setEnabled(True)
                return
            records = data.get("elements") or []
            label = f"Load {self.family_id} revision {saved['revision']} into project"
            session.edit(records, (), label, self.reported)

        session.cli(args, done, key=f"update-family-{self.family_id}")

    def take_new_family(self, saved):
        """The selected instance takes the new family, with the values it was given."""
        record = {
            **self.element,
            **self.values,
            "family": saved["id"],
            "family_revision": saved["revision"],
        }
        label = f"{self.element['id']} takes family {saved['id']}"
        self.session.edit([record], (), label, self.reported)

    def reported(self, ok, text):
        self.note.setText(text)
        if ok:
            self.values = {}
            self.accept()
        else:
            self.load_button.setEnabled(True)


def family_id_from(name):
    """A family id from its name, as the library's ids are: lower case, words joined by -."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:60] or "family"
