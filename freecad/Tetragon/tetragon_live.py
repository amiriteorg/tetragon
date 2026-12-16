"""Tetragon's live link in FreeCAD: a session that keeps a model in step with its project, and the
project browser.

A session opens a private copy of the project's latest build, holding its elements only (see
freecad_native.open_live_model), brings it to the project's current revision, and then follows
every revision saved by the CLI, MCP or Studio, element by element (freecad_native.sync_document).
project.json stays the source of truth: a revision reaches the model only after the CLI has
validated it, and nothing here writes a project.

FreeCAD's GUI is reached only through FreeCADView, so the browser runs without it in tests.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from PySide import QtCore, QtGui

from tetragon import live
from tetragon import studio as logic

Qt = QtCore.Qt
DEBOUNCE_MS = 400
_state = {"dock": None, "sessions": {}, "observer": None}


def workspace():
    """Studio's workspace, or the one it would open with."""
    value = ""
    try:
        import tetragon_studio

        studio = tetragon_studio._instance.get("studio")
        if studio is not None:
            return Path(studio.workspace)
        value = tetragon_studio.Preferences().get("Workspace")
    except (ImportError, RuntimeError):
        pass
    return Path(
        value or os.environ.get("TETRAGON_WORKSPACE") or Path.home() / "Documents/Tetragon"
    ).expanduser()


def activate_document(doc):
    """Bring a document's window to the front. FreeCADGui has no call for it: a 3D view's
    window is titled with its document's label."""
    import FreeCAD as App
    import FreeCADGui as Gui

    App.setActiveDocument(doc.Name)
    area = Gui.getMainWindow().findChild(QtGui.QMdiArea)
    if area is None:
        return
    try:  # working views carry Revit's titles, not the document's label
        import tetragon_views

        for record in tetragon_views._views.values():
            if record["doc"] == doc.Name and record["window"] in area.subWindowList():
                area.setActiveSubWindow(record["window"])
                return
    except (ImportError, RuntimeError):
        pass
    for window in area.subWindowList():
        title = window.widget().windowTitle() if window.widget() else window.windowTitle()
        if title.startswith(f"{doc.Label} :") or title.rstrip("*").strip() == doc.Label:
            area.setActiveSubWindow(window)
            return


def model_project(doc):
    """The project stored in a Tetragon model, or None."""
    if doc is None:
        return None
    for obj in doc.Objects:
        if hasattr(obj, "TetragonProject"):
            try:
                return json.loads(obj.TetragonProject)
            except ValueError:
                return None
    return None


class FreeCADView:
    """The FreeCAD GUI calls the browser and sessions make."""

    def active_document(self):
        import FreeCAD as App

        return App.ActiveDocument

    def document(self, name):
        import FreeCAD as App

        return App.getDocument(name) if name and name in App.listDocuments() else None

    def selected_ids(self, doc_name):
        import FreeCADGui as Gui

        return [
            o.TetragonId for o in Gui.Selection.getSelection(doc_name) if hasattr(o, "TetragonId")
        ]

    def select(self, doc, objects):
        import FreeCADGui as Gui

        Gui.Selection.clearSelection()
        for obj in objects:
            Gui.Selection.addSelection(doc.Name, obj.Name)

    def fit_selection(self):
        import FreeCADGui as Gui

        Gui.SendMsgToActiveView("ViewSelection")

    def activate(self, doc):
        activate_document(doc)

    def show_model(self, doc):
        import FreeCADGui as Gui

        view = Gui.getDocument(doc.Name).activeView()
        view.viewAxonometric()
        view.fitAll()

    def mark_saved(self, doc):
        # A session's model is a working copy; it follows the project, so closing it loses
        # nothing and should not ask to save.
        try:
            import FreeCADGui as Gui

            Gui.getDocument(doc.Name).Modified = False
        except Exception:
            pass

    def open_file(self, path):
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))

    def open_model(self, path):
        import FreeCAD as App

        for doc in App.listDocuments().values():
            if doc.FileName == str(path):
                self.activate(doc)
                return doc
        doc = App.openDocument(str(path))
        self.show_model(doc)
        return doc

    def adopt(self, doc):
        try:
            import tetragon_views

            tetragon_views.adopt(doc)
        except Exception as exc:  # views are a convenience; the model still shows
            self.message(f"The {{3D}} view couldn't be set up: {exc}")

    def model_changed(self, doc):
        try:
            import tetragon_dimensions
            import tetragon_views

            tetragon_views.model_changed(doc.Name)
            tetragon_dimensions.later()  # the selection's temporary dimensions, remeasured
            import tetragon_sheets

            tetragon_sheets.model_changed(doc.Name)  # open sheets are drawn again
            import tetragon_schedules

            tetragon_schedules.model_changed(doc.Name)  # and open schedules filled again
        except ImportError:
            pass

    def open_drawing(self, doc, drawing, project):
        import tetragon_views

        tetragon_views.open_drawing(doc, drawing, project)

    def open_sheet(self, session, drawing_id):
        import tetragon_sheets

        return tetragon_sheets.open_sheet(session, drawing_id)

    def message(self, text):
        try:
            import FreeCADGui as Gui

            Gui.getMainWindow().statusBar().showMessage(f"Tetragon: {text}", 15000)
        except (ImportError, AttributeError, RuntimeError):
            pass

    def busy(self, on):
        if on:
            QtGui.QApplication.setOverrideCursor(Qt.WaitCursor)
        else:
            QtGui.QApplication.restoreOverrideCursor()

    # The view commands' calls (tetragon_view).

    def main_window(self):
        import FreeCADGui as Gui

        return Gui.getMainWindow()

    def run(self, command, index=0):
        import FreeCADGui as Gui

        Gui.runCommand(command, index)

    def draw_style(self, index):
        """Choose an item of FreeCAD's draw style menu, as a click does: the menu then shows
        it checked (running the command by index alone leaves it unchecked)."""
        import FreeCADGui as Gui

        Gui.Command.get("Std_DrawStyle").getAction()[index].trigger()

    def views(self, doc):
        import FreeCAD as App

        if not App.GuiUp:
            return []
        import FreeCADGui as Gui

        return Gui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")

    def fit_all_views(self):
        import FreeCAD as App

        for doc in App.listDocuments().values():
            for view in self.views(doc):
                view.fitAll()

    def navigate(self, doc, style):
        """Set the navigation of a document's 3D views: `style`, or FreeCAD's own setting."""
        import FreeCAD as App

        if style is None:
            style = App.ParamGet("User parameter:BaseApp/Preferences/View").GetString(
                "NavigationStyle", "Gui::CADNavigationStyle"
            )
        for view in self.views(doc):
            view.setNavigationType(style)

    def visible(self, obj):
        view = getattr(obj, "ViewObject", None)
        return bool(view.Visibility if view is not None else obj.Visibility)

    def set_visible(self, objects, on):
        for obj in objects:
            if obj.ViewObject is not None:
                obj.ViewObject.Visibility = on

    def tint(self, objects, color):
        """Draw these elements all in one colour (Reveal Hidden Elements' magenta), or, with
        None, in Tetragon's own colours again (style_object)."""
        from tetragon.freecad_native import style_object

        for obj in objects:
            view = obj.ViewObject
            if view is None:
                continue
            if color is None:
                try:
                    style_object(obj)
                except Exception:  # an object without its Specification: as it is
                    pass
                continue
            view.ShapeColor = color
            view.LineColor = color
            faces = len(obj.Shape.Faces) if not obj.Shape.isNull() else 0
            if faces:
                view.DiffuseColor = [color] * faces

    def properties_dock(self):
        """The dock holding FreeCAD's property editor: its own Property view, or (FreeCAD 1.1's
        default) the Model panel beside the tree."""
        window = self.main_window()
        dock = window.findChild(QtGui.QDockWidget, "Property view")
        widget = dock or window.findChild(QtGui.QTreeView, "propertyEditorView")
        while widget is not None and not isinstance(widget, QtGui.QDockWidget):
            widget = widget.parentWidget()
        return widget

    def toggle_properties(self):
        dock = self.properties_dock()
        if dock is None:
            self.message("FreeCAD's property editor is not available.")
            return
        dock.setVisible(not dock.isVisible())
        if dock.isVisible():
            dock.raise_()

    def shortcut(self, command):
        import FreeCADGui as Gui

        found = Gui.Command.get(command)
        return found.getShortcut() if found is not None else ""


class LiveSession(QtCore.QObject):
    """One project followed by one open model.

    `state` is "starting", "live", "needs-build" (no usable build, or a change the model can't
    follow), "error" (the project didn't validate; the model keeps the last good revision) or
    "stopped".
    """

    changed = QtCore.Signal(object)
    state_changed = QtCore.Signal()

    def __init__(self, view, workspace, project_id, runner, parent=None):
        super().__init__(parent)
        self.view, self.runner = view, runner
        self.workspace, self.project_id = Path(workspace), project_id
        self.directory = self.workspace / project_id
        self.project = None
        self.doc_name = None
        self.copy = None  # the folder holding this session's copy of the build
        # A revision arriving while the model follows another waits for it (see apply).
        self.applying, self.deferred = False, None
        self.state, self.message = "starting", "Reading the project…"
        self.report = None
        self.fetching = self.pending = self.editing = False
        # Edits made here, as (revision before, revision after, what): Undo restores the one
        # before. Redo entries add the revision Undo made.
        self.undo_stack, self.redo_stack = [], []
        # Edits waiting for the one being saved, in order (a chain of walls, say).
        self.queue = []
        # Revit's active design option: the option being edited (its set shows it, and what is
        # placed goes into it), or None for the main model (each set shows its primary).
        self.active_option = None
        self.watcher = QtCore.QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._poke)
        self.watcher.fileChanged.connect(self._poke)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(DEBOUNCE_MS)
        self.timer.timeout.connect(self.refresh)

    # ---------------------------------------------------------------- plumbing

    def cli(self, args, done, key):
        python = logic.client_python()
        if not python.is_file():
            QtCore.QTimer.singleShot(
                0,
                lambda: done(
                    1,
                    "",
                    json.dumps({"error": logic.ENVIRONMENT_HINT}),
                ),
            )
            return
        command = logic.cli_command(python, self.workspace, *args)
        self.runner.start(command[0], command[1:], done, key=key, cwd=self.workspace)

    def _set(self, state, message):
        self.state, self.message = state, message
        self.state_changed.emit()

    def document(self):
        return self.view.document(self.doc_name)

    # ---------------------------------------------------------------- lifecycle

    def start(self):
        self._set("starting", "Reading the project…")
        self.cli(["project", self.project_id], self._read, key=f"live-{self.project_id}")

    def _read(self, code, out, err):
        ok, project = logic.parse_cli_result(code, out, err)
        if not ok:
            self._set("error", project)
            return
        self.open(project)

    def open(self, project):
        """Open the latest build's model and bring it to `project`."""
        build = logic.latest_build(self.directory, project.get("revision"))
        if not build or not build.get("model"):
            self.build("Building the model for the first time…")
            return
        from tetragon.freecad_native import live_ready, open_live_model

        self._set("starting", "Opening the latest build…")
        self.view.busy(True)
        try:
            path = live.live_copy(build)
            self.copy = path.parent
            doc = open_live_model(path)
            from tetragon.workbench import restore_providers

            # Its objects' view providers and colours: the document observer's restore runs
            # before the file has loaded, and misses them.
            restore_providers(doc)
            reason = live_ready(doc)
            if reason:
                import FreeCAD as App

                App.closeDocument(doc.Name)
                self.discard_copy()
                self.build(f"Building again: the latest build can't go live ({reason})…")
                return
        finally:
            self.view.busy(False)
        doc.Label = f"{project['name']} (live)"
        # The model follows the project: FreeCAD's own undo would part them (Tetragon's undoes
        # project revisions).
        doc.UndoMode = 0
        self.doc_name = doc.Name
        _state["sessions"][doc.Name] = self
        install_observer()
        import tetragon_view

        tetragon_view.watch_editing_keys()  # Ctrl+C and Ctrl+V are Tetragon's in it
        self.view.show_model(doc)
        self.view.adopt(doc)
        navigate(doc, self.view)
        self.apply(project)
        self._watch()

    def resume(self):
        """Follow the project again after stop(), in the same model."""
        if self.document() is None:
            self.start()
            return
        _state["sessions"][self.doc_name] = self
        self._set("live", "Following the project again.")
        self._watch()
        self.refresh()

    def discard_copy(self):
        if self.copy is not None:
            shutil.rmtree(self.copy, ignore_errors=True)
            self.copy = None

    def _watch(self):
        paths = [str(self.directory), str(self.directory / "project.json")]
        current = set(self.watcher.files()) | set(self.watcher.directories())
        missing = [p for p in paths if p not in current and Path(p).exists()]
        if missing:
            self.watcher.addPaths(missing)

    def _poke(self, *_):
        if self.state != "stopped":
            self.timer.start()

    def refresh(self):
        """Follow the project if a new revision has been saved."""
        if self.state == "stopped" or self.document() is None:
            return
        self._watch()  # project.json is replaced on save, so it must be watched again
        try:
            revision = logic.project_header(self.directory / "project.json").get("revision")
        except OSError:
            return
        if self.project is not None and revision == self.project.get("revision"):
            return
        if self.fetching:
            self.pending = True
            return
        self.fetching = True
        self.cli(["project", self.project_id], self._fetched, key=f"live-{self.project_id}")

    def _fetched(self, code, out, err):
        self.fetching = False
        ok, project = logic.parse_cli_result(code, out, err)
        if not ok:
            revision = (self.project or {}).get("revision")
            self._set("error", f"{project} The model stays at revision {revision}.")
        elif self.document() is not None and project.get("revision") != (self.project or {}).get(
            "revision"
        ):
            # The watcher sees this session's own saves too: its fetch of one can land after
            # the save has been followed, and the model already has that revision.
            self.apply(project)
        if self.pending:
            self.pending = False
            self.refresh()

    def apply(self, project):
        """Bring the model to `project`, a validated record from `tetragon project`.

        FreeCAD handles events while it recomputes, so a revision fetched meanwhile (the file
        watcher sees every save) would start a second sync inside the first. It waits instead,
        and is followed once the first is done, if it is still newer."""
        if self.applying:
            self.deferred = project
            return
        self.applying = True
        try:
            self._apply(project)
        finally:
            self.applying = False
        deferred, self.deferred = self.deferred, None
        if deferred is not None and deferred.get("revision") != (self.project or {}).get(
            "revision"
        ):
            self.apply(deferred)

    def _apply(self, project):
        from tetragon.design_options import editing
        from tetragon.freecad_native import sync_document

        doc = self.document()
        if doc is None:
            return
        try:
            design = editing(project, self.active_option)
        except ValueError:  # the option being edited is gone (deleted, or its set accepted)
            self.active_option, design = None, {}
        self.view.busy(True)
        try:
            report = sync_document(doc, project, design)
        except Exception as exc:  # FreeCAD's own errors; the model keeps its last revision
            self._set(
                "error", f"The model couldn't follow revision {project.get('revision')}: {exc}"
            )
            return
        finally:
            self.view.busy(False)
        if report["rebuild"]:
            self.build(f"Rebuilding the model: {report['rebuild']}…")
            return
        self.project, self.report = project, report
        self.label_model(doc)
        self.view.mark_saved(doc)
        self.view.model_changed(doc)
        summary = live.sync_summary(report)
        self.view.message(summary)
        self._set("live", summary)
        self.changed.emit(report)

    def edit_option(self, option_id):
        """Revit's Edit Selected (option_id) and Finish Editing (None) in Design Options: the
        live model shows the option being edited in its set, each other set's primary, and what
        is placed from now goes into it; with none, the main model and every primary, as a
        build makes it. Not an edit of the project: Undo doesn't take it back."""
        from tetragon.design_options import editing, label

        if self.project is None or self.document() is None:
            raise ValueError("Open a project live to edit its design options")
        editing(self.project, option_id)  # an option the project has, or ValueError
        if self.editing or self.queue:
            raise ValueError("Wait for the last edit to be saved")
        self.active_option = option_id
        self.apply(self.project)
        name = label(self.project, option_id)
        self.view.message(
            f"Editing {name}: what you place goes into it."
            if option_id
            else "Editing the main model: each option set shows its primary option."
        )

    def label_model(self, doc):
        """The model's tab names the design option being edited, as Revit's status bar does."""
        from tetragon.design_options import label

        name = self.project["name"]
        doc.Label = (
            f"{name} (live: {label(self.project, self.active_option)})"
            if self.active_option
            else f"{name} (live)"
        )

    def build(self, message="Building the model in FreeCAD…"):
        """Build the project's model, then reopen the session from that build. If the build
        fails, the browser offers it again."""
        self._set("starting", message)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self._set("needs-build", f"The build failed: {data}")
                return
            self.close_model()
            self.start()

        self.cli(
            ["build", self.project_id, "--formats", "fcstd"], done, key=f"build-{self.project_id}"
        )

    # ---------------------------------------------------------------- edits

    def can_edit(self):
        return (
            self.state == "live"
            and not self.editing
            and self.project is not None
            and self.document() is not None
        )

    def edit(
        self,
        elements=(),
        remove=(),
        label="Edit",
        done=None,
        drawings=(),
        storeys=(),
        sheets=(),
        rooms=(),
        grids=(),
        remove_grids=(),
        room_separators=(),
        remove_room_separators=(),
        remove_rooms=(),
        remove_drawings=(),
        remove_sheets=(),
        trees=(),
        plantings=(),
        remove_trees=(),
        remove_plantings=(),
        view_filters=(),
        scope_boxes=(),
        remove_scope_boxes=(),
        model_lines=(),
        remove_model_lines=(),
        detail_families=(),
    ):
        """Save changed element records (and removals) at the model's revision through
        `tetragon apply`, which validates them, then follow the new revision. `done(ok, text)`
        reports the outcome."""
        done = done or (lambda ok, text: None)
        if self.editing and self.state == "live":
            self.queue.append(
                dict(
                    elements=elements,
                    remove=remove,
                    label=label,
                    done=done,
                    drawings=drawings,
                    storeys=storeys,
                    sheets=sheets,
                    rooms=rooms,
                    grids=grids,
                    remove_grids=remove_grids,
                    room_separators=room_separators,
                    remove_room_separators=remove_room_separators,
                    remove_rooms=remove_rooms,
                    remove_drawings=remove_drawings,
                    remove_sheets=remove_sheets,
                    trees=trees,
                    plantings=plantings,
                    remove_trees=remove_trees,
                    remove_plantings=remove_plantings,
                    view_filters=view_filters,
                    scope_boxes=scope_boxes,
                    remove_scope_boxes=remove_scope_boxes,
                    model_lines=model_lines,
                    remove_model_lines=remove_model_lines,
                    detail_families=detail_families,
                )
            )
            return
        if not self.can_edit():
            done(False, "The model can't take edits now: " + self.message)
            return
        if elements and self.project:
            # In a phased project what is placed is new construction, as in a Revit view of
            # the proposal (tetragon.phasing.placed); a project without phases places as before.
            # While a design option is edited, what is placed goes into it.
            from tetragon import design_options
            from tetragon.phasing import placed

            elements = placed(self.project, elements)
            elements = design_options.placed(self.project, elements, self.active_option)
        if self.project and (elements or remove):  # Revit's multistory stairs follow their base
            from tetragon.placing import stacks_following

            elements = list(elements) + stacks_following(self.project["elements"], elements,
                                                          remove)  # fmt: skip
        roofs = [e for e in elements if e.get("kind") == "roof"]
        if roofs:  # Revit's gutters follow their roof
            from tetragon.gutter_runs import connected_downpipes
            from tetragon.placing import gutters_following

            taken = {e["id"] for e in elements}
            followed = [
                g
                for g in gutters_following(self.project["elements"], roofs)
                if g["id"] not in taken
            ]
            elements = list(elements) + followed
            # Their downpipes stay: say so, and how to hang the gutter again with them.
            by_id = {e["id"]: e for e in self.project["elements"]}
            stranded = [
                g["id"]
                for g in followed
                if connected_downpipes(self.project["elements"], by_id[g["id"]])
            ]
            if stranded:
                told = done

                def done(ok, text, told=told, stranded=stranded):
                    if ok:
                        text += (
                            f" The downpipes of {', '.join(stranded)} stay where they were: "
                            "click its eave with the Gutter tool to hang it again."
                        )
                    told(ok, text)

        batch = {}
        if elements:
            batch["elements"] = list(elements)
        if remove:
            batch["remove_elements"] = list(remove)
        if drawings:
            batch["drawings"] = list(drawings)
        if storeys:
            batch["storeys"] = list(storeys)
        if sheets:
            batch["sheets"] = list(sheets)
        if rooms:
            batch["rooms"] = list(rooms)
        if grids:
            batch["grids"] = list(grids)
        if remove_grids:
            batch["remove_grids"] = list(remove_grids)
        if room_separators:
            batch["room_separators"] = list(room_separators)
        if remove_room_separators:
            batch["remove_room_separators"] = list(remove_room_separators)
        if remove_rooms:
            batch["remove_rooms"] = list(remove_rooms)
        if remove_drawings:
            batch["remove_drawings"] = list(remove_drawings)
        if remove_sheets:
            batch["remove_sheets"] = list(remove_sheets)
        site = dict(trees=trees, plantings=plantings, remove_trees=remove_trees,
                    remove_plantings=remove_plantings, view_filters=view_filters,
                    scope_boxes=scope_boxes, remove_scope_boxes=remove_scope_boxes,
                    model_lines=model_lines, remove_model_lines=remove_model_lines,
                    detail_families=detail_families)  # fmt: skip
        batch.update({k: list(v) for k, v in site.items() if v})
        if not batch:
            done(True, "Nothing changed.")
            return
        before = self.project["revision"]
        path = self.scratch("batch.json")
        path.write_text(json.dumps(batch))

        def saved(project):
            self.undo_stack.append((before, project["revision"], label))
            self.redo_stack.clear()

        self.save(
            ["apply", self.project_id, str(path), "--revision", str(before)], label, done, saved
        )

    def command(self, args, label, done=None):
        """Run a CLI command that saves the project at the model's revision (`--revision` is
        added) and follow it, as an edit: Undo takes it back."""
        done = done or (lambda ok, text: None)
        if self.editing or self.queue:
            done(False, "Wait for the last edit to be saved.")
            return
        if not self.can_edit():
            done(False, "The model can't take edits now: " + self.message)
            return
        before = self.project["revision"]

        def saved(project):
            self.undo_stack.append((before, project["revision"], label))
            self.redo_stack.clear()

        self.save([*args, "--revision", str(before)], label, done, saved)

    def save(self, args, label, done, saved=None):
        """Run a CLI command that saves the project and prints it (or a result with it as
        "project"), then follow it."""
        self.editing = True
        self.state_changed.emit()

        def finished(code, out, err):
            self.editing = False
            ok, project = logic.parse_cli_result(code, out, err)
            if not ok:
                self.state_changed.emit()
                queued, self.queue = self.queue, []
                done(False, project)
                for later in queued:  # they were made on what failed
                    later["done"](False, "Not saved: an earlier edit failed.")
                if "conflict" in project.lower():
                    self.refresh()
                return
            if "elements" not in project and isinstance(project.get("project"), dict):
                project = project["project"]  # as add_roof_rainwater reports
            if saved:
                saved(project)
            self.apply(project)
            done(True, f"{label}: revision {project['revision']}.")
            if self.queue:
                self.edit(**self.queue.pop(0))

        self.cli(args, finished, key=f"edit-{self.project_id}")

    def scratch(self, name):
        folder = self.copy or Path(tempfile.gettempdir())
        return Path(folder) / name

    def undo(self, done=None):
        """Undo this session's last edit: the project's revision before it is saved again."""
        done = done or (lambda ok, text: None)
        if not self.can_edit() or self.editing or not self.project:
            done(False, "Wait for the current edit to finish before undoing.")
            return
        if not self.undo_stack:
            done(False, "Nothing to undo.")
            return
        before, after, label = self.undo_stack[-1]
        if self.project["revision"] != after:
            done(False, "The project changed outside FreeCAD since that edit; undo it there.")
            return

        def saved(project):
            self.undo_stack.pop()
            self.redo_stack.append((before, after, label, project["revision"]))
            # The project is as it was at `before` again, as a new revision: the edit before
            # this one undoes from there.
            if self.undo_stack and self.undo_stack[-1][1] == before:
                earlier, _, name = self.undo_stack[-1]
                self.undo_stack[-1] = (earlier, project["revision"], name)

        args = ["restore", self.project_id, str(before), "--revision", str(after)]
        self.save(args, f"Undo {label}", done, saved)

    def redo(self, done=None):
        done = done or (lambda ok, text: None)
        if not self.can_edit() or self.editing or not self.project:
            done(False, "Wait for the current edit to finish before redoing.")
            return
        if not self.redo_stack:
            done(False, "Nothing to redo.")
            return
        before, after, label, undone = self.redo_stack[-1]
        if self.project["revision"] != undone:
            done(False, "The project changed outside FreeCAD since the undo.")
            return

        def saved(project):
            self.redo_stack.pop()
            self.undo_stack.append((undone, project["revision"], label))
            # The project is as it was at `after` again, as a new revision: the next Redo
            # starts from there.
            if self.redo_stack and self.redo_stack[-1][3] == after:
                earlier, later, name, _ = self.redo_stack[-1]
                self.redo_stack[-1] = (earlier, later, name, project["revision"])

        args = ["restore", self.project_id, str(after), "--revision", str(undone)]
        self.save(args, f"Redo {label}", done, saved)

    def delete(self, ids, done=None):
        """Delete elements from the project, with the openings they host and their names in
        other elements' trims and caps, as Revit deletes a wall with its windows."""
        from tetragon.properties import deletion

        if not self.project or not self.can_edit():
            if done:
                done(False, "The model can't take edits now: " + self.message)
            return
        remove, changed = deletion(self.project["elements"], ids)
        count = len(remove)
        self.edit(changed, remove, f"Delete {count} element{'s' if count != 1 else ''}", done)

    def close_model(self):
        doc = self.document()
        _state["sessions"].pop(self.doc_name, None)
        self.doc_name = None
        if doc is not None:
            import FreeCAD as App

            App.closeDocument(doc.Name)
        self.discard_copy()

    def stop(self, message="Stopped following the project."):
        self.timer.stop()
        paths = self.watcher.files() + self.watcher.directories()
        if paths:
            self.watcher.removePaths(paths)
        queued, self.queue = self.queue, []
        for item in queued:
            cb = item.get("done")
            if cb:
                cb(False, message)
        _state["sessions"].pop(self.doc_name, None)
        self._set("stopped", message)


def navigate(doc, view):
    try:
        import tetragon_view
    except ImportError:
        return
    tetragon_view.apply_navigation(doc, view)


def view_changed():
    """The view commands changed what the model shows: the browser says so."""
    current = _state["dock"]
    try:
        if current is not None:
            current.browser.show_status()
    except RuntimeError:
        pass


def shutdown():
    """Before FreeCAD quits: stop every session and drop this module's FreeCAD observers,
    which must not be called while FreeCAD tears itself down."""
    for session in list(_state["sessions"].values()):
        session.stop()
        session.discard_copy()
    current = _state["dock"]
    try:
        if current is not None:
            current.unwatch()
    except RuntimeError:
        pass
    if _state["observer"] is not None:
        import FreeCAD as App

        App.removeDocumentObserver(_state["observer"])
        _state["observer"] = None


def install_observer():
    """End a session when its model is closed."""
    if _state["observer"] is not None:
        return
    import FreeCAD as App

    class Observer:
        def slotDeletedDocument(self, doc):
            try:
                import tetragon_place

                tool = tetragon_place._state.get("tool")
                if tool is not None and getattr(tool, "doc_name", None) == doc.Name:
                    tetragon_place.finish()
            except Exception:
                pass
            session = _state["sessions"].pop(doc.Name, None)
            if session is not None:
                session.doc_name = None
                session.stop("The live model was closed.")
                session.discard_copy()

    _state["observer"] = Observer()
    App.addDocumentObserver(_state["observer"])


# ---------------------------------------------------------------- project browser


class ProjectBrowser(QtGui.QWidget):
    """Views, levels and their elements, families in use and builds of one project.

    It shows the active model's project (live, or a build snapshot), else the project chosen
    above it. Selecting rows selects their elements in the model, and selecting in the model
    selects their rows.
    """

    def __init__(self, view, runner, parent=None):
        super().__init__(parent)
        self.view, self.runner = view, runner
        self.workspace = workspace()
        self.rows = []
        self.project = None  # the project shown
        self.doc_name = None  # the model its elements are selected in
        self.session = None
        self.items = {}  # element id -> its tree item
        self.expanded = {"views", "views/plan"}  # as Revit's browser opens
        self._syncing = False
        self._pushed = None  # the ids this browser last selected in the model
        self.selection_timer = QtCore.QTimer(self)
        self.selection_timer.setSingleShot(True)
        self.selection_timer.setInterval(50)
        self.selection_timer.timeout.connect(self.model_selected)
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        top = QtGui.QHBoxLayout()
        top.setSpacing(4)
        self.projects = QtGui.QComboBox()
        self.projects.setAccessibleName("Project")
        self.projects.activated.connect(self._chosen)
        self.live_button = QtGui.QPushButton("Go live")
        self.live_button.setToolTip(
            "Open the latest build and keep it in step with every saved change to the project"
        )
        self.live_button.clicked.connect(self.toggle_live)
        reload = QtGui.QToolButton()
        reload.setText("↻")
        reload.setToolTip("Reload projects")
        reload.setAccessibleName("Reload projects")
        reload.clicked.connect(self.load_projects)
        top.addWidget(self.projects, 1)
        top.addWidget(self.live_button)
        top.addWidget(reload)
        layout.addLayout(top)
        status = QtGui.QHBoxLayout()
        self.status = QtGui.QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.action = QtGui.QPushButton("Build")
        self.action.setToolTip("Build the project's model in FreeCAD, then go live")
        self.action.clicked.connect(self._build)
        self.action.hide()
        status.addWidget(self.status, 1)
        status.addWidget(self.action, 0, Qt.AlignTop)
        layout.addLayout(status)
        self.filter = QtGui.QLineEdit()
        self.filter.setPlaceholderText("Filter by name or id")
        self.filter.setAccessibleName("Filter")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _: self.populate())
        layout.addWidget(self.filter)
        self.tree = BrowserTree()
        self.tree.setAccessibleName("Project browser")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QtGui.QAbstractItemView.ExtendedSelection)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QtGui.QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QtGui.QHeaderView.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._tree_selected)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        # Revit's right-click menu on a view, sheet or level, F2 to rename it and Delete to
        # delete views and sheets.
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.context_menu)
        self.rename_key = RenameKey(self)
        self.tree.installEventFilter(self.rename_key)
        self.delete_key = DeleteKey(self)
        self.tree.installEventFilter(self.delete_key)
        self.tree.itemExpanded.connect(
            lambda item: self.expanded.add(item.data(0, Qt.UserRole)["key"])
        )
        self.tree.itemCollapsed.connect(
            lambda item: self.expanded.discard(item.data(0, Qt.UserRole)["key"])
        )
        layout.addWidget(self.tree, 1)
        self.show_status()

    # ---------------------------------------------------------------- data

    def cli(self, args, done, key):
        python = logic.client_python()
        if not python.is_file():
            self.status.setText(logic.ENVIRONMENT_HINT)
            return
        command = logic.cli_command(python, self.workspace, *args)
        self.runner.start(command[0], command[1:], done, key=key, cwd=self.workspace)

    def load_projects(self):
        self.workspace = workspace()

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.status.setText(data)
                return
            self.set_projects(logic.project_rows(self.workspace, data))

        self.cli(["list"], done, key="browser-list")

    def set_projects(self, rows, select=None):
        self.rows = rows
        wanted = select or (self.project or {}).get("id") or self.current_id()
        self.projects.blockSignals(True)
        self.projects.clear()
        for row in rows:
            self.projects.addItem(f"{row['name']} · {row['id']}", row["id"])
        index = self.projects.findData(wanted) if wanted else -1
        self.projects.setCurrentIndex(max(index, 0) if rows else -1)
        self.projects.blockSignals(False)
        self.follow_document()

    def current_id(self):
        return self.projects.currentData()

    def _chosen(self, _index):
        self.follow_document(prefer_choice=True)

    def follow_document(self, prefer_choice=False):
        """Show the active model's project, else the chosen one's."""
        doc = self.view.active_document()
        session = _state["sessions"].get(doc.Name) if doc is not None else None
        project = model_project(doc) if doc is not None else None
        chosen = self.current_id()
        opening = self.session is not None and self.session.state == "starting"
        if session is None and opening and (project or {}).get("id") == self.session.project_id:
            return  # the session's own model, still opening: it shows itself once it follows
        if project is not None and (not prefer_choice or project["id"] == chosen):
            if session is not None:
                project = session.project or project
            self.show(project, doc.Name, session)
            index = self.projects.findData(project["id"])
            if index >= 0 and index != self.projects.currentIndex():
                self.projects.blockSignals(True)
                self.projects.setCurrentIndex(index)
                self.projects.blockSignals(False)
            return
        session = self.session_for(chosen)
        if session is not None and session.document() is not None:
            self.show(session.project, session.doc_name, session)
            return
        if not chosen:
            self.show(None, None, None)
            return

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if ok and self.current_id() == data.get("id"):
                self.show(data, None, self.session_for(chosen))
            elif not ok:
                self.status.setText(data)

        self.cli(["project", chosen], done, key="browser-project")

    def session_for(self, project_id):
        for session in _state["sessions"].values():
            if session.project_id == project_id:
                return session
        if self.session is not None and self.session.project_id == project_id:
            return self.session
        return None

    def live_session(self):
        """The live session of the project shown, if its model is open and following it."""
        if self.project is None:
            return None
        session = self.session_for(self.project["id"])
        if session is None or session.state != "live" or session.document() is None:
            return None
        return session

    def show(self, project, doc_name, session):
        self.project, self.doc_name = project, doc_name
        if session is not self.session:
            if self.session is not None:
                self.session.changed.disconnect(self._synced)
                self.session.state_changed.disconnect(self.show_status)
            self.session = session
            if session is not None:
                session.changed.connect(self._synced)
                session.state_changed.connect(self.show_status)
        self.populate()
        self.show_status()

    def _synced(self, _report):
        if self.session is not None and self.session.project is not None:
            self.project, self.doc_name = self.session.project, self.session.doc_name
            self.populate()

    def show_status(self):
        session, project = self.session, self.project
        self.action.setVisible(bool(session and session.state == "needs-build"))
        following = bool(session and session.state in ("starting", "live", "needs-build", "error"))
        self.live_button.setText("Stop" if following else "Go live")
        self.live_button.setEnabled(bool(self.current_id()))
        if session is not None and session.state != "stopped":
            self.status.setText(
                f"Live · {session.message}" if session.state == "live" else session.message
            )
        elif project is None:
            self.status.setText("Choose a project, or open a Tetragon model.")
        elif self.doc_name:
            self.status.setText(f"Build snapshot · revision {project.get('revision')}")
        else:
            self.status.setText(
                f"Revision {project.get('revision')} · no model open. Go live to open it."
            )
        try:
            import tetragon_view

            hidden = tetragon_view.summary(self.doc_name) if self.doc_name else ""
        except ImportError:
            hidden = ""
        if hidden:
            self.status.setText(f"{self.status.text()}\n{hidden}")

    # ---------------------------------------------------------------- tree

    def populate(self):
        selected = self.view_ids()
        self.items = {}
        self.tree.blockSignals(True)
        self.tree.clear()
        if self.project is not None:
            directory = self.workspace / self.project["id"]
            latest = logic.latest_build(directory, self.project.get("revision"))
            tree = live.browser_tree(
                self.project,
                live.project_builds(directory),
                sheets_from=(latest or {}).get("directory"),
                built_at=logic.format_build_time,
            )
            text = self.filter.text()
            for row in live.filter_tree(tree, text):
                item = self._item(row)
                self.tree.addTopLevelItem(item)
                self._expand(item, bool(text))
        self.tree.blockSignals(False)
        self.select_ids(selected)

    def _expand(self, item, everything):
        # Only an item already in the tree can expand.
        item.setExpanded(everything or item.data(0, Qt.UserRole)["key"] in self.expanded)
        for index in range(item.childCount()):
            self._expand(item.child(index), everything)

    def _item(self, row):
        item = QtGui.QTreeWidgetItem([row["label"], row["detail"]])
        item.setData(0, Qt.UserRole, row)
        # Views, legends and schedules drag onto sheets.
        if not row["key"].startswith(("view/", "schedule/", "legend/")):
            item.setFlags(item.flags() & ~Qt.ItemIsDragEnabled)
        item.setForeground(1, QtGui.QBrush(self.palette().color(QtGui.QPalette.PlaceholderText)))
        tips = [row["key"]]
        if row["open"]:
            tips.append(f"Double-click to open {Path(row['open']).name}")
        elif row["key"].startswith("view/"):
            tips.append("Double-click to open it; drag it onto an open sheet to place it there")
        elif row["key"].startswith("schedule/"):
            tips.append("Double-click to open it; drag it onto an open sheet to place it there")
        elif row["key"].startswith("legend/"):
            tips.append("Drag it onto an open sheet to place it there; it may go on several")
        item.setToolTip(0, "\n".join(tips))
        if row["key"].startswith("element/"):
            self.items[row["ids"][0]] = item
        elif row["key"].startswith("stair/"):  # its parts all select the stair's row
            for id in row["ids"]:
                self.items[id] = item
        for child in row["children"]:
            item.addChild(self._item(child))
        return item

    def view_ids(self):
        return [
            row["ids"][0]
            for item in self.tree.selectedItems()
            if (row := item.data(0, Qt.UserRole))["key"].startswith("element/")
        ]

    def selected_ids(self):
        ids = []
        for item in self.tree.selectedItems():
            ids.extend(item.data(0, Qt.UserRole)["ids"])
        return list(dict.fromkeys(ids))

    def model(self):
        """The open model the shown project's elements are selected in."""
        doc = self.view.document(self.doc_name)
        if doc is None:
            return None, {}
        return doc, {o.TetragonId: o for o in doc.Objects if hasattr(o, "TetragonId")}

    def _tree_selected(self):
        if self._syncing:
            return
        doc, objects = self.model()
        if doc is None:
            return
        chosen = [objects[id] for id in self.selected_ids() if id in objects]
        self._pushed = sorted(o.TetragonId for o in chosen)
        self._syncing = True
        try:
            self.view.select(doc, chosen)
        finally:
            self._syncing = False

    def select_ids(self, ids):
        """Select the rows of these elements, as the model's selection changed."""
        self._syncing = True
        self.tree.blockSignals(True)
        try:
            self.tree.clearSelection()
            first = None
            for id in ids:
                item = self.items.get(id)
                if item is None:
                    continue
                item.setSelected(True)
                parent = item.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent = parent.parent()
                first = first or item
            if first is not None:
                self.tree.scrollToItem(first)
        finally:
            self.tree.blockSignals(False)
            self._syncing = False

    def selection_later(self):
        """The model's selection changed: follow it once FreeCAD has finished changing it."""
        self.selection_timer.start()

    def model_selected(self):
        if self._syncing or self.view.document(self.doc_name) is None:
            return
        ids = self.view.selected_ids(self.doc_name)
        if sorted(ids) == self._pushed:
            return  # this browser's own selection, which may be a group's row
        self._pushed = None
        self.select_ids(ids)

    def _double_clicked(self, item, _column):
        row = item.data(0, Qt.UserRole)
        doc = self.view.document(self.doc_name)
        if row["key"].startswith("view/") and doc is not None and self.project:
            # Revit opens a view in the model; the sheet is under Sheets (all).
            drawing_id = row["key"].split("/", 1)[1]
            drawing = next(d for d in self.project["drawings"] if d["id"] == drawing_id)
            self.view.open_drawing(doc, drawing, self.project)
        elif row["key"].startswith("sheet/") and self.live_session() is not None:
            # In a live model, Revit's sheet: drawn from the model as it is now.
            self.view.open_sheet(self.live_session(), row["key"].split("/", 1)[1])
        elif row["key"].startswith("composed/") and self.live_session() is not None:
            import tetragon_sheets

            tetragon_sheets.open_composed(self.live_session(), row["key"].split("/", 1)[1])
        elif row["key"].startswith("schedule/"):
            if self.live_session() is None:
                self.view.message("Go live to open the project's schedules.")
                return
            import tetragon_schedules

            tetragon_schedules.open_schedule(self.live_session(), row["key"].split("/", 1)[1])
        elif row["open"] and row["key"].startswith("build/"):
            self.view.open_model(row["open"])
        elif row["open"]:
            self.view.open_file(row["open"])
        elif row["ids"] and self.view.document(self.doc_name) is not None:
            self.view.fit_selection()

    # ---------------------------------------------------------------- menu

    def menu_actions(self, item):
        """The right-click menu of a row, as Revit's: [(label, action)]; none for most rows."""
        if item is None:
            return []
        key = item.data(0, Qt.UserRole)["key"]
        kind, _, rest = key.partition("/")
        if kind == "view":
            return [
                ("Open", lambda: self._double_clicked(item, 0)),
                (
                    "Duplicate View",
                    [
                        ("Duplicate", lambda: self.duplicate(item)),
                        ("Duplicate with Detailing", lambda: self.duplicate(item, True)),
                    ],
                ),
                ("Rename…", lambda: self.rename(item)),
                ("Delete", lambda: self.delete(self.deletable(item))),
            ]
        if kind in ("sheet", "composed"):
            return [
                ("Open", lambda: self._double_clicked(item, 0)),
                ("Rename…", lambda: self.rename(item)),
                ("Delete", lambda: self.delete(self.deletable(item))),
            ]
        if kind == "level" and rest and "/" not in rest:
            return [("Rename…", lambda: self.rename(item))]
        return []

    def context_menu(self, point):
        item = self.tree.itemAt(point)
        actions = self.menu_actions(item)
        if not actions:
            return
        menu = QtGui.QMenu(self.tree)
        menu.setAccessibleName("Project browser menu")
        self.fill_menu(menu, actions)
        menu.exec_(self.tree.viewport().mapToGlobal(point))

    def fill_menu(self, menu, actions):
        for label, action in actions:
            if isinstance(action, list):  # a submenu, as Revit's Duplicate View
                self.fill_menu(menu.addMenu(label), action)
                continue
            # After the menu has closed: an action may open a dialog of its own.
            menu.addAction(label, lambda action=action: QtCore.QTimer.singleShot(0, action))

    def duplicate(self, item, detailing=False):
        """Revit's Duplicate View on a view's row: the copy is saved and opens."""
        session = self.live_session()
        if session is None:
            self.view.message("Go live to duplicate the project's views.")
            return
        import tetragon_views

        id = item.data(0, Qt.UserRole)["key"].partition("/")[2]
        tetragon_views.duplicate_view(session, id, detailing)

    def deletable(self, item=None):
        """The views and sheets Delete takes: the selected rows that are views or sheets, with
        `item` (the row right-clicked) among them; [] if there are none."""
        items = self.tree.selectedItems()
        if item is not None and item not in items:
            items = [item]
        keys = [i.data(0, Qt.UserRole)["key"] for i in items]
        return [k for k in keys if k.partition("/")[0] in ("view", "sheet", "composed")]

    def delete(self, keys):
        """Revit's Delete on views and sheets: a view (its own sheet is the view) leaves the
        project and the sheets of views it sits on; a sheet of views goes, its views stay.
        Saved to the project, so Ctrl+Z puts them back; their open windows close."""
        from tetragon import placing

        if not keys:
            return
        session = self.live_session()
        if session is None or not session.can_edit():
            self.view.message("Go live to delete the project's views and sheets.")
            return
        drawings = [k.partition("/")[2] for k in keys if not k.startswith("composed/")]
        sheets = [k.partition("/")[2] for k in keys if k.startswith("composed/")]
        try:
            batch, label = placing.views_deleted(session.project, drawings, sheets)
        except ValueError as exc:
            self.view.message(f"{exc}.")
            self.status.setText(f"{exc}.")
            return
        session.edit((), (), label, lambda ok, text: self.view.message(text), **batch)

    def rename(self, item):
        """Revit's Rename: a view's name, a sheet's number and name (Sheet Title) or a level's
        name, saved to the project; open views and sheets take it."""
        from tetragon import placing

        if item is None or not self.menu_actions(item):
            return
        session = self.live_session()
        if session is None or not session.can_edit():
            self.view.message("Go live to rename the project's views, sheets and levels.")
            return
        project = session.project
        kind, _, id = item.data(0, Qt.UserRole)["key"].partition("/")
        drawing = next((d for d in project.get("drawings", []) if d["id"] == id), None)
        sheet = next((s for s in project.get("sheets", []) if s["id"] == id), None)
        storey = next((s for s in project["storeys"] if s["id"] == id), None)
        if kind == "view" and drawing:
            dialog = Rename("Rename View", [("Name", drawing["title"])], self)
        elif kind == "sheet" and drawing:
            fields = [("Number", drawing.get("sheet_number", "")), ("Name", drawing["title"])]
            dialog = Rename("Sheet Title", fields, self)
        elif kind == "composed" and sheet:
            dialog = Rename(
                "Sheet Title", [("Number", sheet["number"]), ("Name", sheet["name"])], self
            )
        elif kind == "level" and storey:
            dialog = Rename("Rename Level", [("Name", storey["name"])], self)
        else:
            return
        if dialog.exec_() != QtGui.QDialog.Accepted:
            return
        values = dialog.values()
        try:
            if kind == "view":
                record = placing.view_renamed(project, id, values[0])
                change, label = {"drawings": [record]}, f"View renamed {record['title']}"
            elif kind == "level":
                edit = placing.level_edited(project, id, name=values[0])
                change = {"storeys": edit["storeys"], "drawings": edit["drawings"]}
                label = f"Level renamed {values[0].strip()}"
            else:
                record = placing.sheet_renamed(project, id, *values, view=kind == "sheet")
                change = {"drawings" if kind == "sheet" else "sheets": [record]}
                label = f"Sheet renamed {values[0].strip()} - {values[1].strip()}"
        except ValueError as exc:
            self.view.message(f"{exc}.")
            self.status.setText(f"{exc}.")
            return
        if not any(change.values()):
            return
        session.edit((), (), label, lambda ok, text: self.view.message(text), **change)

    # ---------------------------------------------------------------- live

    def toggle_live(self):
        project_id = self.current_id()
        session = self.session_for(project_id)
        if session is not None and session.state != "stopped":
            session.stop()
            self.show_status()
            return
        self.go_live(project_id)

    def go_live(self, project_id):
        session = self.session_for(project_id)
        if session is not None and session.document() is not None:
            if session.state == "stopped":
                session.resume()
            self.show(session.project, session.doc_name, session)
            return
        session = LiveSession(self.view, self.workspace, project_id, self.runner, self)
        shown = self.project if (self.project or {}).get("id") == project_id else None
        self.show(shown, None, session)
        session.start()

    def _build(self):
        if self.session is not None:
            self.session.build()


class BrowserTree(QtGui.QTreeWidget):
    """The project browser's tree: a view's or a schedule's row drags onto an open sheet, as in
    Revit, where it is placed (tetragon_sheets.SheetCanvas)."""

    MIME = "application/x-tetragon-view"  # tetragon_sheets.VIEW_MIME

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setDragDropMode(QtGui.QAbstractItemView.DragOnly)

    def mimeTypes(self):
        return [self.MIME]

    def mimeData(self, items):
        # A view by its id; a schedule as "schedule:<kind>", a legend as "legend:<view>:<id>"
        # or "legend:keynotes" (tetragon_sheets places each).
        def dragged(key):
            kind, rest = key.split("/", 1)
            if kind == "view":
                return rest
            return f"{kind}:" + rest.replace("/", ":")

        views = [
            dragged(key)
            for item in items
            if (key := item.data(0, Qt.UserRole)["key"]).startswith(
                ("view/", "schedule/", "legend/")
            )  # fmt: skip
        ]
        data = QtCore.QMimeData()
        if views:
            data.setData(self.MIME, QtCore.QByteArray(views[0].encode("utf-8")))
            data.setText(views[0])
        return data


class RenameKey(QtCore.QObject):
    """F2 in the project browser renames the row in front, as in Revit; FreeCAD's own F2 (its
    tree's rename) gives way while the browser has the keyboard."""

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down.
        try:
            kind = event.type()
            if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                return False
            held = Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
            if event.key() != Qt.Key_F2 or event.modifiers() & held:
                return False
            browser = self.parent()
            if not browser.menu_actions(browser.tree.currentItem()):
                return False
            event.accept()
            if kind == QtCore.QEvent.KeyPress:
                item = browser.tree.currentItem()
                QtCore.QTimer.singleShot(0, lambda: browser.rename(item))
            return True
        except Exception:
            return False


class DeleteKey(QtCore.QObject):
    """Delete (or the Mac's backspace) in the project browser deletes the selected views and
    sheets, as in Revit; with elements' rows selected, FreeCAD's Delete has the key."""

    KEYS = (Qt.Key_Delete, Qt.Key_Backspace)

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down.
        try:
            kind = event.type()
            if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                return False
            held = Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
            if event.key() not in self.KEYS or event.modifiers() & held:
                return False
            browser = self.parent()
            keys = browser.deletable()
            if not keys:
                return False
            event.accept()
            if kind == QtCore.QEvent.KeyPress:
                QtCore.QTimer.singleShot(0, lambda: browser.delete(keys))
            return True
        except Exception:
            return False


class Rename(QtGui.QDialog):
    """Revit's Rename View, Sheet Title or a level's name: a box for each value."""

    def __init__(self, title, fields, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        form = QtGui.QFormLayout(self)
        self.fields = []
        for label, value in fields:
            field = QtGui.QLineEdit(value)
            field.setAccessibleName(label)
            field.setMinimumWidth(260)
            form.addRow(f"{label}:", field)
            self.fields.append(field)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.fields[-1].setFocus()
        self.fields[-1].selectAll()

    def values(self):
        return [field.text() for field in self.fields]


class BrowserDock(QtGui.QDockWidget):
    def __init__(self, parent=None, view=None):
        super().__init__("Tetragon project browser", parent)
        self.setObjectName("TetragonProjectBrowser")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        import tetragon_studio

        self.runner = tetragon_studio.Runner(self)
        self.browser = ProjectBrowser(view or FreeCADView(), self.runner, self)
        self.setWidget(self.browser)
        self.setMinimumWidth(260)
        self.observer = None
        QtCore.QTimer.singleShot(0, self.browser.load_projects)

    def watch_gui(self):
        """Follow the active model and the model's selection."""
        import FreeCADGui as Gui

        browser = self.browser

        class Selection:
            def _later(self, *_):
                browser.selection_later()

            addSelection = removeSelection = setSelection = clearSelection = _later

        self.observer = Selection()
        Gui.Selection.addObserver(self.observer)
        area = Gui.getMainWindow().findChild(QtGui.QMdiArea)
        if area is not None:
            area.subWindowActivated.connect(lambda _: browser.follow_document())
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
    """The project browser dock, created on first use."""
    import FreeCADGui as Gui

    current = _state["dock"]
    try:
        if current is not None:
            current.isVisible()
            return current
    except RuntimeError:
        pass
    window = Gui.getMainWindow()
    current = BrowserDock(window)
    current.watch_gui()
    _state["dock"] = current
    app = QtCore.QCoreApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(shutdown)
    window.addDockWidget(Qt.LeftDockWidgetArea, current)
    return current


def toggle():
    """Show the project browser; a second call hides it."""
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
    return current


class OpenProject(QtGui.QDialog):
    """Revit's Open: the workspace's projects, with a search box. The chosen one opens live."""

    def __init__(self, runner, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Open")
        self.chosen, self.freecad_file = None, False
        self.workspace, self.rows = workspace(), []
        layout = QtGui.QVBoxLayout(self)
        self.search = QtGui.QLineEdit()
        self.search.setPlaceholderText("Search projects by name, id or address")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.populate())
        layout.addWidget(self.search)
        self.list = QtGui.QListWidget()
        self.list.setAccessibleName("Projects")
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        layout.addWidget(self.list, 1)
        self.status = QtGui.QLabel("Loading the workspace's projects…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QtGui.QDialogButtonBox(
            QtGui.QDialogButtonBox.Open | QtGui.QDialogButtonBox.Cancel
        )
        other = buttons.addButton("Open FreeCAD File…", QtGui.QDialogButtonBox.ActionRole)
        other.clicked.connect(self.open_file)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(560, 520)
        python = logic.client_python()
        if python.is_file():
            command = logic.cli_command(python, self.workspace, "list")
            runner.start(command[0], command[1:], self.loaded, key="open-list", cwd=self.workspace)
        else:
            self.status.setText(logic.ENVIRONMENT_HINT)

    def loaded(self, code, out, err):
        ok, data = logic.parse_cli_result(code, out, err)
        if not ok:
            self.status.setText(data)
            return
        self.rows = logic.project_rows(self.workspace, data)
        self.status.setText(f"{len(self.rows)} projects in {self.workspace}")
        self.populate()

    def populate(self):
        text = self.search.text().strip().lower()
        self.list.clear()
        for row in self.rows:
            address = (row.get("site") or {}).get("address") or ""
            if text and not any(text in str(v).lower() for v in (row["name"], row["id"], address)):
                continue
            build = row.get("build") or {}
            built = f"built {build['built_at']}" if build.get("built_at") else "not built yet"
            detail = " · ".join(
                x for x in (row["id"], address, f"revision {row['revision']}", built) if x
            )
            item = QtGui.QListWidgetItem(f"{row['name']}\n{detail}")
            item.setData(Qt.UserRole, row["id"])
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def open_file(self):
        self.freecad_file = True
        super().accept()

    def accept(self):
        item = self.list.currentItem()
        if item is None:
            return
        self.chosen = item.data(Qt.UserRole)
        super().accept()


def open_project():
    """Revit's Open: choose a workspace project and open it live."""
    import FreeCADGui as Gui

    current = dock()
    dialog = OpenProject(current.runner, Gui.getMainWindow())
    if dialog.exec_() != QtGui.QDialog.Accepted:
        return
    if dialog.freecad_file:
        Gui.runCommand("Std_Open")
        return
    go_live(dialog.chosen)


def revit_layout():
    """Revit's layout, once a FreeCAD session: the Properties palette above the project
    browser on the left, and FreeCAD's Model panel as a tab behind the browser."""
    if _state.get("arranged"):
        return
    import FreeCADGui as Gui
    import tetragon_properties

    window = Gui.getMainWindow()
    browser, palette = dock(), tetragon_properties.dock()
    window.addDockWidget(Qt.LeftDockWidgetArea, palette)
    window.splitDockWidget(palette, browser, Qt.Vertical)
    model = window.findChild(QtGui.QDockWidget, "Model")
    if model is not None and window.dockWidgetArea(model) == Qt.LeftDockWidgetArea:
        window.tabifyDockWidget(browser, model)
    for widget in (palette, browser):
        widget.show()
    browser.raise_()
    # Once laid out: Properties takes its share of the column, as Revit's does.
    QtCore.QTimer.singleShot(0, lambda: share_column(window, palette, browser))
    _state["arranged"] = True


PROPERTIES_SHARE = 0.5  # Revit's Properties palette has about half the column over the browser


def share_column(window, palette, browser):
    """Give the Properties palette its share of the column it shares with the browser (it had
    two or three rows' height: splitDockWidget splits by the docks' own size hints)."""
    try:
        total = palette.height() + browser.height()
        if total > 0:
            top = round(total * PROPERTIES_SHARE)
            window.resizeDocks([palette, browser], [top, total - top], Qt.Vertical)
    except RuntimeError:  # a dock closed meanwhile
        pass


def go_live(project_id):
    """Show the browser and start following `project_id` (Studio's Live button)."""
    current = dock()
    current.show()
    current.raise_()
    browser = current.browser
    browser.workspace = workspace()
    index = browser.projects.findData(project_id)
    if index < 0:
        browser.projects.addItem(project_id, project_id)
        index = browser.projects.findData(project_id)
    browser.projects.setCurrentIndex(index)
    browser.go_live(project_id)
    try:
        revit_layout()
    except Exception:  # the layout is a convenience
        pass
    return current
