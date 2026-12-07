"""Revit's Design Options in the workbench (Manage › Design Options): the project's option sets
and their options, New Set, New Option, Make Primary, Delete and Accept Primary; and Add to Set
for the elements selected. Each runs the CLI command an agent would (tetragon.design_options),
saved at the model's revision as one edit that Undo takes back. The live model is the main
model and each set's primary option, as a build makes it, until Edit Selected makes an option
the one being edited: the live model shows it in its set and what is placed goes into it, until
Finish Editing.
"""

from __future__ import annotations

from PySide import QtCore, QtGui

from tetragon import design_options

Qt = QtCore.Qt


def session_and_project():
    """The live session in front and its project, or (None, None)."""
    import FreeCAD as App
    import tetragon_place

    session = tetragon_place.session_for(App.ActiveDocument)
    if session is None or not session.project:
        return None, None
    return session, session.project


def say(text, error=False):
    import tetragon_place

    tetragon_place.message(text, error=error)


def add_to_set(session, ids, option_id, done=None):
    """Revit's Add to Set: the elements, with what they host, into `option_id`, or back into
    the main model for None."""
    done = done or (lambda ok, text: say(text, error=not ok))
    if not ids:
        done(False, "Select the elements to put in a design option first.")
        return
    args = ["design-option", session.project_id, *ids]
    args += ["--main"] if option_id is None else ["--option", option_id]
    where = design_options.label(session.project, option_id)
    session.command(args, f"Add to Set: {len(ids)} to {where}", done)


def add_selection_to_set(view):
    """Manage › Add to Set: choose the option, as Revit's Add to Set dialog does."""
    session, project = session_and_project()
    if session is None:
        say("Open a project live to use design options.", error=True)
        return
    ids = view.selected_ids(session.doc_name)
    choices = design_options.choices(project)
    if len(choices) == 1:
        say("Make an option set first (Manage › Design Options).", error=True)
        return
    labels = [label for label, _ in choices]
    label, ok = QtGui.QInputDialog.getItem(
        view.main_window(), "Add to Set", f"Put {len(ids)} selected in:", labels, 1, False
    )
    if ok:
        add_to_set(session, ids, dict(choices)[label])


class DesignOptionsDialog(QtGui.QDialog):
    """Revit's Design Options dialog: the option sets as a tree, each option under its set
    (the primary marked), with how many elements each holds."""

    def __init__(self, view, parent=None):
        super().__init__(parent or view.main_window())
        self.setWindowTitle("Design Options")
        self.setObjectName("TetragonDesignOptions")
        self.view = view
        layout = QtGui.QHBoxLayout(self)
        self.tree = QtGui.QTreeWidget()
        self.tree.setHeaderLabels(["Option Set / Option", "Elements"])
        self.tree.setAccessibleName("Design options")
        layout.addWidget(self.tree, 1)
        side = QtGui.QVBoxLayout()
        self.buttons = {}
        for key, text in (
            ("edit_selected", "Edit Selected"),
            ("finish_editing", "Finish Editing"),
            ("new_set", "New Set…"),
            ("new_option", "New Option"),
            ("make_primary", "Make Primary"),
            ("delete_option", "Delete"),
            ("accept_primary", "Accept Primary"),
        ):
            button = QtGui.QPushButton(text)
            button.clicked.connect(getattr(self, key))
            side.addWidget(button)
            self.buttons[key] = button
        # Revit's "Now editing": the option the live model shows and places into.
        self.now_editing = QtGui.QLabel("")
        self.now_editing.setWordWrap(True)
        side.addWidget(self.now_editing)
        side.addStretch(1)
        close = QtGui.QPushButton("Close")
        close.clicked.connect(self.accept)
        side.addWidget(close)
        layout.addLayout(side)
        self.tree.currentItemChanged.connect(lambda *_: self.enable())
        self.refresh()

    # ------------------------------------------------------------------ the tree

    def refresh(self, select=None):
        """The tree as the project has it now; `select` an id (a set's or an option's)."""
        session, project = session_and_project()
        self.tree.clear()
        counts = {}
        for element in (project or {}).get("elements", []):
            if element.get("design_option"):
                counts[element["design_option"]] = counts.get(element["design_option"], 0) + 1
        chosen = None
        for option_set in (project or {}).get("option_sets", []):
            top = QtGui.QTreeWidgetItem([option_set["name"], ""])
            top.setData(0, Qt.UserRole, ("set", option_set["id"]))
            self.tree.addTopLevelItem(top)
            for option in option_set["options"]:
                primary = " (primary)" if option["id"] == option_set["primary"] else ""
                item = QtGui.QTreeWidgetItem(
                    [option["name"] + primary, str(counts.get(option["id"], 0))]
                )
                if session is not None and option["id"] == session.active_option:
                    font = item.font(0)
                    font.setBold(True)  # the option being edited
                    item.setFont(0, font)
                item.setData(0, Qt.UserRole, ("option", option["id"]))
                top.addChild(item)
                if option["id"] == select:
                    chosen = item
            top.setExpanded(True)
            if option_set["id"] == select:
                chosen = top
        if chosen is not None:
            self.tree.setCurrentItem(chosen)
        active = session.active_option if session is not None else None
        self.now_editing.setText(
            "Now editing:\n" + design_options.label(project or {}, active).replace(" : ", " :\n")
        )
        self.enable()

    def current(self):
        """("set" or "option", id) of the row chosen, or (None, None)."""
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else (None, None)

    def set_of(self, project):
        """The option set the chosen row is or is in."""
        what, key = self.current()
        if what == "set":
            return next((s for s in project["option_sets"] if s["id"] == key), None)
        if what == "option":
            owner = design_options.option_sets(project).get(key)
            return next((s for s in project["option_sets"] if s["id"] == owner), None)
        return None

    def enable(self):
        what, key = self.current()
        session, _ = session_and_project()
        active = session.active_option if session is not None else None
        for name in ("new_option", "accept_primary"):
            self.buttons[name].setEnabled(what is not None)
        for name in ("make_primary", "delete_option"):
            self.buttons[name].setEnabled(what == "option")
        self.buttons["edit_selected"].setEnabled(what == "option" and key != active)
        self.buttons["finish_editing"].setEnabled(active is not None)

    def run(self, args, label, select=None):
        session, _ = session_and_project()
        if session is None:
            say("Open a project live to use design options.", error=True)
            return

        def done(ok, text):
            say(text, error=not ok)
            if ok:
                self.refresh(select)

        session.command(args, label, done)

    # ------------------------------------------------------------------ Revit's buttons

    def edit_selected(self):
        """Edit Selected: the option chosen becomes the one being edited."""
        self.edit(self.current()[1] if self.current()[0] == "option" else None)

    def finish_editing(self):
        """Finish Editing: back to the main model, each set showing its primary option."""
        self.edit(None)

    def edit(self, option_id):
        session, _ = session_and_project()
        if session is None:
            say("Open a project live to use design options.", error=True)
            return
        try:
            session.edit_option(option_id)
        except ValueError as exc:
            say(f"{exc}.", error=True)
            return
        self.refresh(self.current()[1])  # the same row stays chosen

    def new_set(self, name=None):
        """New Set: named as asked (or `name`), its first option primary."""
        session, project = session_and_project()
        if session is None:
            return
        if not isinstance(name, str):
            name, ok = QtGui.QInputDialog.getText(self, "New Option Set", "Name:")
            if not ok:
                return
        try:
            set_id, name, options = design_options.new_set(project, name)
        except ValueError as exc:
            say(str(exc), error=True)
            return
        args = design_options.option_set_args(session.project_id, set_id, name, options)
        self.run(args, f"New option set {name}", set_id)

    def new_option(self):
        session, project = session_and_project()
        option_set = self.set_of(project) if project else None
        if option_set is None:
            return
        options = design_options.new_option(project, option_set["id"])
        args = design_options.option_set_args(
            session.project_id, option_set["id"], option_set["name"], options,
            option_set["primary"],
        )  # fmt: skip
        self.run(args, f"New option in {option_set['name']}", options[-1]["id"])

    def make_primary(self):
        session, project = session_and_project()
        what, option_id = self.current()
        if session is None or what != "option":
            return
        args = ["make-primary", session.project_id, option_id]
        self.run(args, f"Make primary: {design_options.label(project, option_id)}", option_id)

    def delete_option(self, confirm=True):
        session, project = session_and_project()
        what, option_id = self.current()
        if session is None or what != "option":
            return
        if confirm and QtGui.QMessageBox.question(
            self, "Delete", f"Delete {design_options.label(project, option_id)} and its elements?"
        ) != QtGui.QMessageBox.Yes:  # fmt: skip
            return
        self.run(["delete-option", session.project_id, option_id], "Delete design option")

    def accept_primary(self, confirm=True):
        session, project = session_and_project()
        option_set = self.set_of(project) if project else None
        if option_set is None:
            return
        if confirm and QtGui.QMessageBox.question(
            self, "Accept Primary",
            f"Keep {option_set['name']}'s primary option in the main model and delete its other "
            "options and their elements?",
        ) != QtGui.QMessageBox.Yes:  # fmt: skip
            return
        args = ["accept-primary", session.project_id, option_set["id"]]
        self.run(args, f"Accept primary of {option_set['name']}")


def show(view):
    """Manage › Design Options."""
    session, _ = session_and_project()
    if session is None:
        say("Open a project live to use design options.", error=True)
        return None
    dialog = DesignOptionsDialog(view)
    dialog.show()
    return dialog
