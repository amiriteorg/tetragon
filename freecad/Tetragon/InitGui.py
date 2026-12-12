"""A small native FreeCAD workbench: standard controls, no web runtime."""

import FreeCADGui as Gui

from tetragon.workbench import ICONS, install_observer


# FreeCAD injects this base into the InitGui execution namespace.
class TetragonWorkbench(globals()["Workbench"]):
    MenuText = "Tetragon"
    ToolTip = "Source-aware building models, architectural families and drawings"

    def Initialize(self):
        from tetragon.workbench import bare_toolbars, register, register_view

        # Revit's ribbon carries the buttons (tetragon_ribbon); the menus list every command.
        bare_toolbars(self)
        commands = register()
        self.appendMenu("Tetragon", commands)
        self.appendMenu(["Tetragon", "View"], register_view())

    def Activated(self):
        from tetragon.workbench import activated

        activated()

    def Deactivated(self):
        from tetragon.workbench import deactivated

        deactivated()

    def GetClassName(self):
        return "Gui::PythonWorkbench"


# Class bodies cannot see names imported into FreeCAD's exec namespace; assign here.
TetragonWorkbench.Icon = str(ICONS / "Tetragon.svg")
Gui.addWorkbench(TetragonWorkbench())

install_observer()
