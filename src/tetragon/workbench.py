"""Native GUI commands, imported only inside FreeCAD. No MCP or Pydantic dependency here."""

import json
import os
import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parents[2] / "freecad" / "Tetragon"
ICONS = ADDON / "icons"


def icon(name):
    return str(ICONS / f"{name}.svg")


def pixmap(command):
    """A command's icon for FreeCAD's menus, toolbars and Customize dialog: the ribbon's
    (tetragon.ribbon.icon). The icons are drawn in #000000 and #0070FF for the ribbon to
    recolour, and FreeCAD draws a Pixmap as it is, so it gets a copy in the theme's text colour
    and accent (tetragon_studio.icon_accent: tetragon.sh's glacier), kept in FreeCAD's cache.
    Without FreeCAD or that cache, the icon as drawn."""
    from tetragon.ribbon import icon as icon_name

    name = icon_name(command)
    try:
        import FreeCAD as App

        panel = studio_panel()
        ink = panel.icon_ink()
        folder = Path(App.getUserCachePath()) / "Tetragon" / "icons" / ink.lstrip("#")
        themed = (ICONS / f"{name}.svg").read_text().replace("#000000", ink)
        if hasattr(panel, "icon_accent"):
            themed = themed.replace("#0070FF", panel.icon_accent())
        path = folder / f"{name}.svg"
        if not path.is_file() or path.read_text() != themed:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(themed)
        return str(path)
    except (ImportError, AttributeError, OSError):
        return icon(name)


def qt():
    from PySide import QtCore, QtGui

    # FreeCAD provides QtWidgets through this backwards-compatible PySide shim.
    return QtCore, QtGui


def parent():
    import FreeCADGui as Gui

    return Gui.getMainWindow()


def message(title, text, error=False):
    _, widgets = qt()
    function = widgets.QMessageBox.warning if error else widgets.QMessageBox.information
    function(parent(), title, text)


class OpenBuild:
    def GetResources(self):
        return {
            "MenuText": "Open building…",
            "ToolTip": "Open a Tetragon FreeCAD model",
            "Pixmap": pixmap("Tetragon_Open"),
        }

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui

        _, widgets = qt()
        path, _ = widgets.QFileDialog.getOpenFileName(
            parent(),
            "Open building",
            str(Path.home() / "Documents/Tetragon"),
            "FreeCAD model (*.FCStd)",
        )
        if path:
            doc = App.openDocument(path)
            Gui.activeDocument().activeView().viewAxonometric()
            Gui.activeDocument().activeView().fitAll()
            App.setActiveDocument(doc.Name)


class Rebuild:
    process = None

    def GetResources(self):
        return {
            "MenuText": "Build project…",
            "ToolTip": "Validate and rebuild a project.json into a new model and drawing set",
            "Pixmap": pixmap("Tetragon_Build"),
        }

    def IsActive(self):
        return self.process is None

    def Activated(self):
        core, widgets = qt()
        path, _ = widgets.QFileDialog.getOpenFileName(
            parent(),
            "Build Tetragon project",
            str(Path.home() / "Documents/Tetragon"),
            "Tetragon project (project.json)",
        )
        if not path:
            return
        path = Path(path).resolve()
        from tetragon.studio import ENVIRONMENT_HINT, client_python

        python = client_python()
        if not python.is_file():
            message("Tetragon needs its Python environment", ENVIRONMENT_HINT, True)
            return
        try:
            data = json.loads(path.read_text())
            project_id = data["id"]
            if path.name != "project.json" or path.parent.name != project_id:
                raise ValueError("Select project.json from a Tetragon workspace project folder")
        except (ValueError, KeyError, OSError) as exc:
            message("Cannot read project", str(exc), True)
            return
        self.process = core.QProcess(parent())
        self.progress = widgets.QProgressDialog(
            "Building solids and drawings in FreeCAD…", None, 0, 0, parent()
        )
        self.progress.setWindowTitle("Tetragon")
        self.progress.setMinimumDuration(0)
        self.progress.setAutoClose(False)
        env = core.QProcessEnvironment.systemEnvironment()
        if not env.contains("TETRAGON_FREECAD_PYTHON"):
            import FreeCAD as App

            runtime = Path(App.getHomePath()) / "bin/python"
            if runtime.is_file():
                env.insert("TETRAGON_FREECAD_PYTHON", str(runtime))
        self.process.setProcessEnvironment(env)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        from tetragon.freecad_native import serial_booleans

        serial_booleans()  # the build's exit signal must not cut OCC's thread waits short
        self.process.start(
            str(python),
            ["-m", "tetragon.cli", "--workspace", str(path.parent.parent), "build", project_id],
        )

    def failed(self, error):
        core, _ = qt()
        if self.process is not None and error == core.QProcess.FailedToStart:
            self.progress.close()
            self.progress.deleteLater()
            message(
                "Could not start build",
                "Check the Tetragon Python environment and configured FreeCAD runtime, then try again.",
                True,
            )
            self.process.deleteLater()
            self.process = None

    def finished(self, code, status):
        if self.process is None:
            return
        try:
            output = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
            errors = bytes(self.process.readAllStandardError()).decode("utf-8", "replace")
        finally:
            self.progress.close()
            self.progress.deleteLater()
            self.process.deleteLater()
            self.process = None
        if code:
            try:
                detail = json.loads(errors)["error"]
            except (ValueError, KeyError):
                detail = "Build failed. Run tetragon doctor in the project environment and retry."
            message("Building was not generated", detail, True)
            return
        try:
            result = json.loads(output)
            import FreeCAD as App
            import FreeCADGui as Gui

            App.openDocument(str(Path(result["directory"]) / "building.FCStd"))
            Gui.activeDocument().activeView().viewAxonometric()
            Gui.activeDocument().activeView().fitAll()
            parent().statusBar().showMessage(
                f"Tetragon: {result['element_count']} valid elements. Drawings saved in {result['directory']}",
                20000,
            )
        except (ValueError, KeyError) as exc:
            message("Cannot open build result", str(exc), True)


class Inspect:
    def GetResources(self):
        return {
            "MenuText": "Inspect selected element",
            "ToolTip": "Inspect model dimensions, material and source evidence",
            "Pixmap": pixmap("Tetragon_Inspect"),
        }

    def IsActive(self):
        import FreeCADGui as Gui

        return bool(Gui.Selection.getSelection())

    def Activated(self):
        import FreeCADGui as Gui

        from tetragon.freecad_native import inspect_objects

        selected = [o for o in Gui.Selection.getSelection() if hasattr(o, "TetragonId")]
        if not selected:
            message(
                "Select a building element",
                "Select a Tetragon wall, opening, roof or detail in the model tree.",
            )
            return
        report = inspect_objects({o.TetragonId: o for o in selected})
        _, widgets = qt()
        dialog = widgets.QDialog(parent())
        dialog.setWindowTitle("Tetragon · element evidence")
        layout = widgets.QVBoxLayout(dialog)
        output = widgets.QPlainTextEdit()
        output.setReadOnly(True)
        output.setPlainText(
            json.dumps(
                {
                    "geometry": report,
                    "evidence": {o.TetragonId: json.loads(o.SourceEvidence) for o in selected},
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        layout.addWidget(output)
        buttons = widgets.QDialogButtonBox(widgets.QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(680, 540)
        dialog.exec_()


class Families:
    def GetResources(self):
        return {
            "MenuText": "Architectural families…",
            "ToolTip": "Browse reusable window, door, wall and moulding parameters",
            "Pixmap": pixmap("Tetragon_Families"),
        }

    def Activated(self):
        from tetragon.families import catalog

        _, widgets = qt()
        presets = catalog()
        dialog = widgets.QDialog(parent())
        dialog.setWindowTitle("Tetragon · architectural families")
        layout = widgets.QVBoxLayout(dialog)
        label = widgets.QLabel(
            "Choose a family to inspect its dimensions in millimetres.\nCopy parameters into a project element, or instantiate it through MCP."
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        choice = widgets.QComboBox()
        choice.addItems(list(presets))
        choice.setAccessibleName("Architectural family")
        layout.addWidget(choice)
        output = widgets.QPlainTextEdit()
        output.setReadOnly(True)
        output.setAccessibleName("Family parameters")

        def update(name):
            output.setPlainText(json.dumps(presets[name], ensure_ascii=False, indent=2))

        choice.currentTextChanged.connect(update)
        update(choice.currentText())
        layout.addWidget(output)
        copy = widgets.QPushButton("Copy parameters")
        copy.clicked.connect(lambda: widgets.QApplication.clipboard().setText(output.toPlainText()))
        layout.addWidget(copy)
        buttons = widgets.QDialogButtonBox(widgets.QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(600, 540)
        dialog.exec_()


class Audit:
    process = None

    def GetResources(self):
        return {
            "MenuText": "Audit geometry QA…",
            "ToolTip": "Run native FreeCAD B-Rep clash & geometry audit on a project build",
            "Pixmap": pixmap("Tetragon_Audit"),
        }

    def IsActive(self):
        return self.process is None

    def Activated(self):
        core, widgets = qt()
        path, _ = widgets.QFileDialog.getOpenFileName(
            parent(),
            "Audit Tetragon project",
            str(Path.home() / "Documents/Tetragon"),
            "Tetragon project (project.json)",
        )
        if not path:
            return
        path = Path(path).resolve()
        from tetragon.studio import ENVIRONMENT_HINT, client_python

        python = client_python()
        if not python.is_file():
            message("Tetragon needs its Python environment", ENVIRONMENT_HINT, True)
            return
        try:
            data = json.loads(path.read_text())
            project_id = data["id"]
            if path.name != "project.json" or path.parent.name != project_id:
                raise ValueError("Select project.json from a Tetragon workspace project folder")
        except (ValueError, KeyError, OSError) as exc:
            message("Cannot read project", str(exc), True)
            return
        self.process = core.QProcess(parent())
        self.progress = widgets.QProgressDialog(
            "Running native FreeCAD B-Rep clash audit…", None, 0, 0, parent()
        )
        self.progress.setWindowTitle("Tetragon QA")
        self.progress.setMinimumDuration(0)
        self.progress.setAutoClose(False)
        env = core.QProcessEnvironment.systemEnvironment()
        if not env.contains("TETRAGON_FREECAD_PYTHON"):
            import FreeCAD as App

            runtime = Path(App.getHomePath()) / "bin/python"
            if runtime.is_file():
                env.insert("TETRAGON_FREECAD_PYTHON", str(runtime))
        self.process.setProcessEnvironment(env)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        from tetragon.freecad_native import serial_booleans

        serial_booleans()  # the audit's exit signal must not cut OCC's thread waits short
        self.process.start(
            str(python),
            [
                "-m",
                "tetragon.cli",
                "--workspace",
                str(path.parent.parent),
                "audit",
                project_id,
                "--jobs",
                "4",
            ],
        )

    def failed(self, error):
        core, _ = qt()
        if self.process is not None and error == core.QProcess.FailedToStart:
            self.progress.close()
            self.progress.deleteLater()
            message("Could not start audit", "Check the Tetragon Python and FreeCAD runtime.", True)
            self.process.deleteLater()
            self.process = None

    def finished(self, code, status):
        if self.process is None:
            return
        try:
            output = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
            errors = bytes(self.process.readAllStandardError()).decode("utf-8", "replace")
        finally:
            self.progress.close()
            self.progress.deleteLater()
            self.process.deleteLater()
            self.process = None
        if code:
            try:
                detail = json.loads(errors)["error"]
            except (ValueError, KeyError):
                detail = "Native geometry audit failed."
            message("Geometry audit failed", detail, True)
            return
        try:
            result = json.loads(output)
        except ValueError as exc:
            message("Cannot read audit result", str(exc), True)
            return
        _, widgets = qt()
        dialog = widgets.QDialog(parent())
        dialog.setWindowTitle(
            f"Tetragon QA · {result['clash_count']} clashes ({result['geometry_validated']} solids)"
        )
        layout = widgets.QVBoxLayout(dialog)
        summary = widgets.QLabel(
            f"Build {result['build_id']}: {result['geometry_validated']} validated solids, "
            f"{result['pairs_checked']:,} pairs checked, {result['clash_count']} clashes."
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)
        body = widgets.QPlainTextEdit()
        body.setReadOnly(True)
        body.setPlainText(json.dumps(result, ensure_ascii=False, indent=2))
        layout.addWidget(body)
        buttons = widgets.QDialogButtonBox(widgets.QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(680, 520)
        dialog.exec_()


class Package:
    """Revit's File › Export for a proposal: `tetragon package` on a project, in the background."""

    process = None

    def GetResources(self):
        return {
            "MenuText": "Package…",
            "ToolTip": "Build a project's proposal package: model, IFC, drawing set, schedules "
            "and a manifest, zipped",
            "Pixmap": pixmap("Tetragon_Package"),
        }

    def IsActive(self):
        return self.process is None

    def Activated(self):
        core, widgets = qt()
        path, _ = widgets.QFileDialog.getOpenFileName(
            parent(),
            "Package Tetragon project",
            str(Path.home() / "Documents/Tetragon"),
            "Tetragon project (project.json)",
        )
        if not path:
            return
        path = Path(path).resolve()
        from tetragon.studio import ENVIRONMENT_HINT, client_python

        python = client_python()
        if not python.is_file():
            message("Tetragon needs its Python environment", ENVIRONMENT_HINT, True)
            return
        try:
            data = json.loads(path.read_text())
            project_id = data["id"]
            if path.name != "project.json" or path.parent.name != project_id:
                raise ValueError("Select project.json from a Tetragon workspace project folder")
        except (ValueError, KeyError, OSError) as exc:
            message("Cannot read project", str(exc), True)
            return
        self.process = core.QProcess(parent())
        self.progress = widgets.QProgressDialog(
            "Building, auditing and packaging in FreeCAD…", None, 0, 0, parent()
        )
        self.progress.setWindowTitle("Tetragon")
        self.progress.setMinimumDuration(0)
        self.progress.setAutoClose(False)
        env = core.QProcessEnvironment.systemEnvironment()
        if not env.contains("TETRAGON_FREECAD_PYTHON"):
            import FreeCAD as App

            runtime = Path(App.getHomePath()) / "bin/python"
            if runtime.is_file():
                env.insert("TETRAGON_FREECAD_PYTHON", str(runtime))
        self.process.setProcessEnvironment(env)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        from tetragon.freecad_native import serial_booleans

        serial_booleans()  # the build's exit signal must not cut OCC's thread waits short
        self.process.start(
            str(python),
            ["-m", "tetragon.cli", "--workspace", str(path.parent.parent), "package", project_id],
        )

    def failed(self, error):
        core, _ = qt()
        if self.process is not None and error == core.QProcess.FailedToStart:
            self.progress.close()
            self.progress.deleteLater()
            message(
                "Could not start packaging", "Check the Tetragon Python and FreeCAD runtime.", True
            )
            self.process.deleteLater()
            self.process = None

    def finished(self, code, status):
        if self.process is None:
            return
        try:
            output = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
            errors = bytes(self.process.readAllStandardError()).decode("utf-8", "replace")
        finally:
            self.progress.close()
            self.progress.deleteLater()
            self.process.deleteLater()
            self.process = None
        if code:
            try:
                detail = json.loads(errors)["error"]
            except (ValueError, KeyError):
                detail = "Packaging failed. Run tetragon doctor in the project environment."
            message("No package was made", detail, True)
            return
        try:
            result = json.loads(output)
        except ValueError as exc:
            message("Cannot read the package result", str(exc), True)
            return
        message(
            "Package made",
            f"{len(result['files'])} files, {result['clash_count']} clashes.\n{result['zip']}"
            + "".join(f"\n· {w}" for w in result.get("warnings", [])),
            bool(result["clash_count"]),
        )
        core, gui = qt()
        gui.QDesktopServices.openUrl(core.QUrl.fromLocalFile(result["directory"]))


class SetupEnvironment:
    """Create or update the Python environment that builds, audits and the Studio run in."""

    process = None

    def GetResources(self):
        return {
            "MenuText": "Set up Python environment…",
            "ToolTip": "Install Tetragon's Python packages (uv sync, or a venv and pip) so "
            "builds, audits, live models and the Studio can run",
            "Pixmap": pixmap("Tetragon_SetupEnvironment"),
        }

    def IsActive(self):
        return self.process is None

    def Activated(self):
        from tetragon.studio import REPOSITORY, environment_setup

        steps = environment_setup()
        if steps is None:
            message(
                "Tetragon needs uv or Python 3.11+",
                "Install uv (docs.astral.sh/uv) or Python 3.11 or newer, then try again.",
                True,
            )
            return
        core, widgets = qt()
        answer = widgets.QMessageBox.question(
            parent(),
            "Set up Tetragon",
            "This downloads Tetragon's Python packages from PyPI into "
            f"{REPOSITORY / '.venv'} by running:\n\n"
            + "\n".join(" ".join(step) for step in steps)
            + "\n\nContinue?",
        )
        if answer != widgets.QMessageBox.Yes:
            return
        self.steps, self.log = list(steps), []
        self.progress = widgets.QProgressDialog(
            "Setting up Tetragon's Python environment…", None, 0, 0, parent()
        )
        self.progress.setWindowTitle("Tetragon")
        self.progress.setMinimumDuration(0)
        self.progress.setAutoClose(False)
        self.next()

    def next(self):
        core, _ = qt()
        from tetragon.studio import gui_search_path

        program, *arguments = self.steps.pop(0)
        self.log.append("$ " + " ".join([program, *arguments]))
        self.process = core.QProcess(parent())
        env = core.QProcessEnvironment.systemEnvironment()
        current = [p for p in env.value("PATH", "").split(os.pathsep) if p]
        extra = [str(p) for p in gui_search_path() if str(p) not in current]
        env.insert("PATH", os.pathsep.join(current + extra))
        self.process.setProcessEnvironment(env)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        self.process.start(program, arguments)

    def failed(self, error):
        # FailedToStart (0) never emits finished; later errors are reported there.
        if self.process is not None and error == 0:
            self.done(f"Could not start {self.log[-1][2:]}.")

    def finished(self, code, status):
        if self.process is None:
            return
        for read in (self.process.readAllStandardOutput, self.process.readAllStandardError):
            text = bytes(read()).decode(errors="replace").strip()
            if text:
                self.log.append(text)
        if code:
            self.done("A step failed:\n\n" + "\n".join(self.log)[-1500:])
        elif self.steps:
            self.process.deleteLater()
            self.process = None
            self.next()
        else:
            self.done(None)

    def done(self, error):
        self.progress.close()
        if self.process is not None:
            self.process.deleteLater()
        self.process = None
        if error:
            message("Tetragon's Python environment was not set up", error, True)
        else:
            message(
                "Tetragon is ready",
                "Its Python environment is set up: builds, audits, live models and the "
                "Studio can run now.",
            )


class Studio:
    def GetResources(self):
        return {
            "MenuText": "Tetragon Studio",
            "ToolTip": "Show or hide the Studio panel: projects, site, Skråfoto, sources and assistant",
            "Pixmap": pixmap("Tetragon_Studio"),
        }

    def Activated(self):
        studio_panel().toggle()


class ProjectBrowser:
    def GetResources(self):
        return {
            "MenuText": "Project browser",
            "ToolTip": "Show or hide the project browser: views, levels and elements, families "
            "and builds. Go live to keep a model in step with every saved change",
            "Pixmap": pixmap("Tetragon_Browser"),
        }

    def Activated(self):
        live_panel().toggle()


class ViewCommand:
    """One of tetragon.view_tools.SHORTCUTS: Revit's name, Revit's keys."""

    def __init__(self, command, name, keys, help):
        self.command, self.name, self.keys, self.help = command, name, keys, help

    def GetResources(self):
        tip = f"{self.help} ({self.keys.replace(', ', '')})" if self.keys else self.help
        resources = {"MenuText": self.name, "ToolTip": tip, "Pixmap": pixmap(self.command)}
        if self.keys:
            resources["Accel"] = self.keys
        return resources

    def Activated(self):
        view_panel().run(self.command)


class RevitNavigation:
    def GetResources(self):
        try:
            import FreeCAD as App

            on = App.ParamGet("User parameter:BaseApp/Preferences/Mod/Tetragon").GetBool(
                "RevitNavigation", True
            )
        except (ImportError, AttributeError):
            on = True
        return {
            "MenuText": "Revit navigation",
            "ToolTip": "In Tetragon models: wheel zooms, middle drag pans, Shift and middle "
            "drag orbit. Other documents keep FreeCAD's navigation",
            "Pixmap": pixmap("Tetragon_RevitNavigation"),
            "Checkable": on,
        }

    def Activated(self, checked):
        view_panel().set_navigation(checked)


def view_panel():
    """The view commands live in the add-on folder beside the Studio panel."""
    studio_panel()
    import tetragon_view

    return tetragon_view


def live_panel():
    """The project browser lives in the add-on folder beside the Studio panel."""
    studio_panel()
    import tetragon_live

    return tetragon_live


def studio_panel():
    """The Qt panel lives in the add-on folder, which FreeCAD puts on sys.path."""
    try:
        import tetragon_studio
    except ImportError:
        sys.path.insert(0, str(ADDON))
        import tetragon_studio
    return tetragon_studio


def register():
    import FreeCADGui as Gui

    commands = {
        "Tetragon_Studio": Studio(),
        "Tetragon_Browser": ProjectBrowser(),
        "Tetragon_Open": OpenBuild(),
        "Tetragon_Build": Rebuild(),
        "Tetragon_Inspect": Inspect(),
        "Tetragon_Audit": Audit(),
        "Tetragon_Package": Package(),
        "Tetragon_Families": Families(),
        "Tetragon_SetupEnvironment": SetupEnvironment(),
    }
    for name, command in commands.items():
        Gui.addCommand(name, command)
    return list(commands)


def register_view():
    """The view commands with Revit's names and keys, for the Tetragon › View menu: their
    shortcuts work while the Tetragon workbench is active."""
    import FreeCADGui as Gui

    from tetragon.view_tools import SHORTCUTS

    names = []
    for command, name, keys, help in SHORTCUTS:
        Gui.addCommand(command, ViewCommand(command, name, keys, help))
        names.append(command)
    Gui.addCommand("Tetragon_RevitNavigation", RevitNavigation())
    prefer([command for command, _, keys, _ in SHORTCUTS if keys])
    return names + ["Tetragon_RevitNavigation"]


SHORTCUT_PRIORITY = 100


def prefer(commands):
    """Let Revit's keys reach these commands where FreeCAD's own share them (TG is FreeCAD's
    Std_TreeSelection too, Ctrl+Z its Undo): FreeCAD gives a shared key to the command with
    the highest priority in Shortcut/Priorities, the list its Customize dialog edits. A
    priority the user has set is kept. Tetragon's commands only have keys in its workbench."""
    try:
        import FreeCAD as App
    except ImportError:
        return
    group = App.ParamGet("User parameter:BaseApp/Preferences/Shortcut/Priorities")
    chosen = set(group.GetInts())
    for command in commands:
        if command not in chosen:
            group.SetInt(command, SHORTCUT_PRIORITY)


_layout = {"switcher": False}


def bare_toolbars(workbench):
    """Leave FreeCAD's standard toolbars (File, Edit, Workbench, Macro, View, Structure, Help:
    a Python workbench starts with a copy of them) out of Tetragon's, as Revit has only its
    ribbon: the ribbon and the Options Bar stand in for them, and Undo is the project's, not
    the FreeCAD document's. FreeCAD's toolbar manager shows them again in the next workbench,
    and no toolbar's own visibility is changed. When FreeCAD's workbench switcher was one of
    them, the ribbon offers its own (tetragon_ribbon)."""
    names = list(workbench.listToolbars())
    for name in names:
        workbench.removeToolbar(name)
    _layout["switcher"] = "Workbench" in names
    return names


def activated():
    """The Tetragon workbench came up: its open models get Revit navigation."""
    import FreeCAD as App

    for doc in App.listDocuments().values():
        try:
            view_panel().apply_navigation(doc)
        except Exception:  # a document without views, or one closing
            pass
    try:
        live_panel().revit_layout()
        ribbon_panel().show()
        dimensions_panel().watch()
    except Exception:  # the layout is a convenience; never fail the workbench
        pass


def deactivated():
    """Leaving the Tetragon workbench: its ribbon and any running tool go."""
    try:
        ribbon_panel().hide()
        place = sys.modules.get("tetragon_place")
        if place is not None:
            place.finish()
    except Exception:
        pass


def ribbon_panel():
    studio_panel()
    import tetragon_ribbon

    return tetragon_ribbon


def dimensions_panel():
    """Revit's temporary dimensions on the selection, in the add-on folder."""
    studio_panel()
    import tetragon_dimensions

    return tetragon_dimensions


_observer = None


def restore_providers(doc):
    """Give a model built without the GUI its objects' view providers and Tetragon's
    colours (style_object), as the GUI would have: its file has no GUI state. Objects that
    have theirs are left as they are."""
    # Import after FreeCAD has initialized its module search paths.
    from tetragon.freecad_native import bootstrap, style_object

    bootstrap()
    import ArchBuildingPart
    import ArchComponent
    import ArchSite

    restored = []
    for obj in doc.Objects:
        if obj.TypeId.startswith("TechDraw::"):
            continue
        if (
            not obj.ViewObject
            or not hasattr(obj.ViewObject, "Proxy")
            or not isinstance(obj.ViewObject.Proxy, (int, type(None)))
        ):
            continue
        if hasattr(obj, "TetragonId"):
            # Recompute notifications can arrive during document restore,
            # before later BReps are loaded. Keep their providers pending
            # so the final restore pass can assign per-face materials.
            if obj.Shape.isNull() or not obj.Shape.Solids:
                continue
            ArchComponent.ViewProviderComponent(obj.ViewObject)
            style_object(obj)
            restored.append(obj)
        elif hasattr(obj, "TetragonGeoreference"):
            # A proxy set on an existing view provider is never attached, and the
            # site reads the Object that attach would set, from its own constructor
            # on and in every recompute: give it first, or both raise.
            proxy = ArchSite._ViewProviderSite.__new__(ArchSite._ViewProviderSite)
            proxy.Object = obj
            proxy.__init__(obj.ViewObject)
            restored.append(obj)
        elif hasattr(obj, "TetragonStoreyId") or hasattr(obj, "TetragonProject"):
            ArchBuildingPart.ViewProviderBuildingPart(obj.ViewObject)
            restored.append(obj)
    # Headless files have no saved GUI state. Initializing group extensions
    # hides their children; show these newly restored providers afterwards.
    # Existing GUI providers (including user-hidden objects) stay untouched.
    for obj in restored:
        obj.ViewObject.Visibility = True
    if any(hasattr(obj, "TetragonId") for obj in restored):
        try:
            view_panel().apply_navigation(doc)
        except Exception:  # navigation is a convenience; never fail a restore
            pass


def install_observer():
    """Restore GUI providers for models generated by the headless worker."""
    global _observer
    if _observer is not None:
        return
    import FreeCAD as App

    class Observer:
        def slotCreatedDocument(self, doc):
            # App's Python observer has no finish-restore event. The new-document
            # event precedes restoration; its queued callback runs after loading.
            core, _ = qt()
            name = doc.Name
            core.QTimer.singleShot(
                0,
                lambda: (
                    self.restore(App.getDocument(name)) if name in App.listDocuments() else None
                ),
            )

        def slotRecomputedDocument(self, doc):
            self.restore(doc)

        def restore(self, doc):
            restore_providers(doc)

    _observer = Observer()
    App.addDocumentObserver(_observer)
