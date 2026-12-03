"""Revit's ribbon for the Tetragon workbench (see tetragon.ribbon): tabs of panels, large
buttons with their names under them and the panel's name at its foot. It shows while the
workbench is active. Icons take FreeCAD's text colour, so they read in light and dark themes.
"""

from __future__ import annotations

from PySide import QtCore, QtGui

from tetragon.ribbon import MENUS, RIBBON

Qt = QtCore.Qt
_state = {"ribbon": None}
ICON = 28


def shortcut_text(command):
    try:
        import FreeCADGui as Gui

        found = Gui.Command.get(command)
        keys = found.getShortcut() if found is not None else ""
    except (ImportError, AttributeError):
        keys = ""
    from tetragon.view_tools import keys_text

    return keys_text(keys) if keys else ""


class Ribbon(QtGui.QToolBar):
    def __init__(self, parent=None):
        super().__init__("Ribbon", parent)
        self.setObjectName("TetragonRibbon")
        self.setMovable(False)
        self.setFloatable(False)
        self.buttons = {}
        self.actions = {}  # split buttons' menu entries, by command
        self.tabs = QtGui.QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setAccessibleName("Ribbon")
        import tetragon_studio

        # FreeCAD themes with a stylesheet, so the palette still says black text: ask Studio,
        # which reads FreeCAD's theme.
        color = "#e8e8e8" if tetragon_studio.freecad_prefers_dark() else "#202020"
        from tetragon.view_tools import SHORTCUTS

        names = {command: name for command, name, _, _ in SHORTCUTS}

        for tab, panels in RIBBON:
            page = QtGui.QWidget()
            row = QtGui.QHBoxLayout(page)
            row.setContentsMargins(4, 2, 4, 0)
            row.setSpacing(2)
            for index, (panel, buttons) in enumerate(panels):
                if index:
                    line = QtGui.QFrame()
                    line.setFrameShape(QtGui.QFrame.VLine)
                    line.setFrameShadow(QtGui.QFrame.Sunken)
                    row.addWidget(line)
                box = QtGui.QWidget()
                column = QtGui.QVBoxLayout(box)
                column.setContentsMargins(2, 0, 2, 0)
                column.setSpacing(0)
                tools = QtGui.QHBoxLayout()
                tools.setSpacing(0)
                for command, label, icon in buttons:
                    button = QtGui.QToolButton()
                    button.setText(label)
                    button.setIcon(tetragon_studio.svg_icon(icon, color, ICON))
                    button.setIconSize(QtCore.QSize(ICON, ICON))
                    button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                    button.setAutoRaise(True)
                    button.setMinimumWidth(54)
                    button.clicked.connect(lambda _=False, c=command: self.run(c))
                    button.setAccessibleName(label.replace("\n", " "))
                    if command in MENUS:  # Revit's split button: its arrow opens the menu
                        menu = QtGui.QMenu(button)
                        for entry in MENUS[command]:
                            action = menu.addAction(names.get(entry, entry))
                            action.triggered.connect(lambda _=False, c=entry: self.run(c))
                            self.actions[entry] = action
                        button.setMenu(menu)
                        button.setPopupMode(QtGui.QToolButton.MenuButtonPopup)
                    tools.addWidget(button)
                    self.buttons.setdefault(command, []).append(button)
                column.addLayout(tools)
                title = QtGui.QLabel(panel)
                title.setAlignment(Qt.AlignCenter)
                font = title.font()
                font.setPointSizeF(font.pointSizeF() * 0.85)
                title.setFont(font)
                title.setEnabled(False)  # Revit's panel names are quiet
                column.addWidget(title)
                row.addWidget(box)
            row.addStretch(1)
            self.tabs.addTab(page, tab)
        self.addWidget(self.tabs)
        self.tips()

    def tips(self):
        """Tooltips as Revit's: the name, its keys, what it does."""
        from tetragon.view_tools import SHORTCUTS

        helps = {command: help for command, _, _, help in SHORTCUTS}
        for command, buttons in self.buttons.items():
            keys = shortcut_text(command)
            for button in buttons:
                name = button.text().replace("\n", " ")
                tip = f"{name} ({keys})" if keys else name
                if command in helps:
                    tip += f"\n{helps[command]}"
                button.setToolTip(tip)

    def run(self, command):
        import FreeCADGui as Gui

        Gui.runCommand(command)


def ribbon():
    import FreeCADGui as Gui

    current = _state["ribbon"]
    try:
        if current is not None:
            current.isVisible()
            return current
    except RuntimeError:
        pass
    window = Gui.getMainWindow()
    current = Ribbon(window)
    window.addToolBarBreak(Qt.TopToolBarArea)
    window.addToolBar(Qt.TopToolBarArea, current)
    _state["ribbon"] = current
    return current


def show():
    current = ribbon()
    current.tips()
    current.show()
    # The Options Bar's place under the ribbon, made now, before any working view: adding a
    # toolbar later can reset the views' backgrounds.
    import tetragon_place

    tetragon_place.options_bar()


def hide():
    current = _state["ribbon"]
    try:
        if current is not None:
            current.hide()
    except RuntimeError:
        pass
