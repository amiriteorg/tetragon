"""Revit's ribbon for the Tetragon workbench (see tetragon.ribbon): tabs of panels, large
buttons with their names under them, small ones with their names beside them, three to a
column, and the panel's name at its foot. It shows while the workbench is active. Icons take
FreeCAD's text colour, so they read in light and dark themes, and tetragon.sh's glacier for
what a command makes (tetragon_studio.icon_accent).
"""

from __future__ import annotations

from PySide import QtCore, QtGui

from tetragon.ribbon import DRAW_COMMANDS, MENUS, RIBBON, SMALL, columns
from tetragon.ribbon import icon as command_icon

Qt = QtCore.Qt
_state = {"ribbon": None}
ICON = 32  # Revit's large buttons
SMALL_ICON = 16  # and its small ones
DISABLED = 0.35  # a greyed-out button's icon: its ink and its accent both ink, at 35 %
CONTEXT_COLOR = QtGui.QColor(52, 168, 83)  # Revit's contextual tab is marked in green


def shortcut_text(command):
    try:
        import FreeCADGui as Gui

        found = Gui.Command.get(command)
        keys = found.getShortcut() if found is not None else ""
    except (ImportError, AttributeError):
        keys = ""
    from tetragon.view_tools import keys_text

    return keys_text(keys) if keys else ""


def follow(command, widget):
    """Grey a button or menu entry out while its command is inactive, as FreeCAD greys its own
    toolbars: it follows the enabled state FreeCAD keeps on the command's action."""
    try:
        import FreeCADGui as Gui

        found = Gui.Command.get(command)
        actions = found.getAction() if found is not None else []
    except (ImportError, AttributeError, RuntimeError):
        actions = []
    if actions:
        link(actions[0], widget)


def link(action, widget):
    """Keep widget enabled as action is."""

    def update():
        try:
            widget.setEnabled(action.isEnabled())
        except RuntimeError:  # the widget is gone
            pass

    update()
    action.changed.connect(update)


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
        color = tetragon_studio.icon_ink()
        from tetragon.view_tools import SHORTCUTS

        names = {command: name for command, name, _, _ in SHORTCUTS}
        # A large button holds its icon and two lines of its name; three small ones, each a
        # row, stand as tall.
        large = ICON + 2 * self.fontMetrics().height() + 10
        row_height = max(22, (large + 2) // 3)

        self.color, self.names, self.row_height = color, names, row_height
        self.context = None  # the contextual tab: (title, panels, its page)
        self.before_context = 0  # the tab in front before it came
        for tab, panels in RIBBON:  # "&&": a tab's "&" (Massing & Site) shown, not a mnemonic
            self.tabs.addTab(self.page(panels), tab.replace("&", "&&"))
        self.addWidget(self.tabs)
        self.switcher = None
        from tetragon.workbench import _layout

        if _layout["switcher"]:  # FreeCAD's switcher was a toolbar, left out of Tetragon's
            self.switcher = WorkbenchSwitcher()
            self.tabs.setCornerWidget(self.switcher, Qt.TopRightCorner)
        self.tips()

    def page(self, panels, registry=None):
        """A tab's page: its panels, each its buttons over its name, divided by rules."""
        color, names, row_height = self.color, self.names, self.row_height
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
            strip = QtGui.QWidget()  # every panel's buttons stand as tall
            strip.setFixedHeight(3 * row_height)
            tools = QtGui.QHBoxLayout(strip)
            tools.setContentsMargins(0, 0, 0, 0)
            tools.setSpacing(2)
            for size, stack in columns(buttons):
                if size == SMALL:
                    holder = QtGui.QVBoxLayout()
                    holder.setSpacing(0)
                    for button in stack:
                        tool = self.button(button, color, names, row_height, registry)
                        holder.addWidget(tool, 0, Qt.AlignLeft)
                    holder.addStretch(1)
                    tools.addLayout(holder)
                else:
                    tools.addWidget(self.button(stack[0], color, names, 3 * row_height, registry))
            column.addWidget(strip)
            title = QtGui.QLabel(panel)
            title.setAlignment(Qt.AlignCenter)
            font = title.font()
            font.setPointSizeF(font.pointSizeF() * 0.85)
            title.setFont(font)
            title.setEnabled(False)  # Revit's panel names are quiet
            column.addWidget(title)
            row.addWidget(box)
        row.addStretch(1)
        return page

    def button(self, button, color, names, height, registry=None):
        """One of the ribbon's buttons: large, its icon over its name, or small, its icon and
        name in a row. A command in MENUS gets Revit's split button."""
        import tetragon_studio

        command, label, icon = button[:3]
        small = len(button) > 3 and button[3] == SMALL
        tool = QtGui.QToolButton()
        size = SMALL_ICON if small else ICON
        accent = tetragon_studio.icon_accent()
        tool.setIcon(
            tetragon_studio.svg_icon(
                icon, color, size, disabled_color=color, disabled_opacity=DISABLED, accent=accent
            )
        )
        tool.setIconSize(QtCore.QSize(size, size))
        if small:
            tool.setText(label.replace("/\n", "/").replace("\n", " "))
            tool.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        else:
            tool.setText(label)
            tool.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            tool.setMinimumWidth(54)
        tool.setFixedHeight(height)
        tool.setAutoRaise(True)
        tool.clicked.connect(lambda _=False, c=command: self.run(c))
        tool.setAccessibleName(label.replace("\n", " "))
        if command in MENUS:  # Revit's split button: its arrow opens the menu
            menu = QtGui.QMenu(tool)
            for entry in MENUS[command]:
                action = menu.addAction(
                    tetragon_studio.svg_icon(
                        command_icon(entry),
                        color,
                        SMALL_ICON,
                        disabled_color=color,
                        disabled_opacity=DISABLED,
                        accent=accent,
                    ),
                    names.get(entry, entry),
                )
                action.triggered.connect(lambda _=False, c=entry: self.run(c))
                follow(entry, action)
                self.actions[entry] = action
            tool.setMenu(menu)
            tool.setPopupMode(QtGui.QToolButton.MenuButtonPopup)
        follow(command, tool)
        (self.buttons if registry is None else registry).setdefault(command, []).append(tool)
        return tool

    def show_context(self, title, panels, checked=()):
        """Revit's contextual tab after Modify, in front: `panels` as the ribbon lays them out;
        the commands in `checked` (a Draw panel's way to draw) shown pressed."""
        if self.context is not None and self.context[:2] == (title, panels):
            page, buttons = self.context[2], self.context[3]
        else:
            self.hide_context(restore=False)
            buttons = {}
            page = self.page(panels, registry=buttons)
            after = next(
                (i for i in range(self.tabs.count()) if self.tabs.tabText(i) == "Modify"),
                self.tabs.count() - 1,
            )
            if self.context is None:
                self.before_context = self.tabs.currentIndex()
            self.tabs.insertTab(after + 1, page, title)
            self.tabs.tabBar().setTabTextColor(after + 1, CONTEXT_COLOR)
            self.context = (title, panels, page, buttons)
            self.tips(registry=buttons)
        for command, tools in buttons.items():
            for tool in tools:
                tool.setCheckable(command in DRAW_COMMANDS)
                tool.setChecked(command in checked)
        self.tabs.setCurrentWidget(page)

    def hide_context(self, restore=True):
        """The contextual tab goes; the tab that was in front comes back."""
        if self.context is None:
            return
        page = self.context[2]
        index = self.tabs.indexOf(page)
        if index >= 0:
            self.tabs.removeTab(index)
        page.deleteLater()
        self.context = None
        if restore:
            self.tabs.setCurrentIndex(min(self.before_context, self.tabs.count() - 1))

    def tips(self, registry=None):
        """Tooltips as Revit's: the name, its keys, what it does."""
        from tetragon.view_tools import SHORTCUTS

        helps = {command: help for command, _, _, help in SHORTCUTS}
        for command, buttons in (self.buttons if registry is None else registry).items():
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


class WorkbenchSwitcher(QtGui.QComboBox):
    """FreeCAD's workbench switcher in the ribbon's corner, for its toolbar isn't shown in
    Tetragon's workbench (tetragon.workbench.bare_toolbars)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Workbench")
        self.setToolTip("Switch workbench: FreeCAD's own toolbars show in the others")
        self.setSizeAdjustPolicy(QtGui.QComboBox.AdjustToContents)
        self.activated.connect(self._chosen)

    def fill(self):
        import FreeCADGui as Gui

        self.blockSignals(True)
        self.clear()
        benches = Gui.listWorkbenches()
        for name in sorted(benches, key=lambda n: str(getattr(benches[n], "MenuText", n))):
            self.addItem(str(getattr(benches[name], "MenuText", name)), name)
        active = Gui.activeWorkbench()
        self.setCurrentIndex(max(0, self.findData(active.name() if active else "")))
        self.blockSignals(False)

    def _chosen(self, index):
        import FreeCADGui as Gui

        name = self.itemData(index)
        if name:
            Gui.activateWorkbench(name)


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


def show_tool(tool, title):
    """A running tool's contextual tab (tetragon.ribbon.tool_context), its way to draw pressed."""
    from tetragon.ribbon import DRAW_BUTTONS, tool_context

    modes = tuple(getattr(tool, "draw_modes", ()))
    name, panels = tool_context(title, modes, bool(getattr(tool, "sketch", False)))
    current = _state["ribbon"]
    if current is None or not panels:
        hide_context()
        return
    mode = getattr(tool, "draw_mode", None)
    checked = (DRAW_BUTTONS[mode][0],) if mode in DRAW_BUTTONS else ()
    try:
        current.show_context(name, panels, checked)
    except RuntimeError:
        pass


def hide_context():
    current = _state["ribbon"]
    try:
        if current is not None:
            current.hide_context()
    except RuntimeError:
        pass


def selection_changed():
    """No tool running: the selection's contextual tab, as Revit's "Modify | Walls", or none."""
    import FreeCAD as App
    import FreeCADGui as Gui
    import tetragon_place

    from tetragon.ribbon import selection_context

    _state["pending"] = False
    if tetragon_place._state.get("tool") is not None or _state["ribbon"] is None:
        return
    doc = App.ActiveDocument
    kinds = set()
    if doc is not None:
        for obj in Gui.Selection.getSelection(doc.Name):
            spec = getattr(obj, "Specification", None)
            if spec and hasattr(obj, "TetragonId"):
                import json

                kinds.add(json.loads(spec).get("kind"))
    context = selection_context(kinds)
    if context is None:
        hide_context()
        return
    try:
        _state["ribbon"].show_context(*context)
    except RuntimeError:
        pass


def watch_selection():
    """Follow the selection for its contextual tab (once)."""
    if _state.get("observer") is not None:
        return
    import FreeCADGui as Gui

    class Selection:
        def _later(self, *_):
            if not _state.get("pending"):
                _state["pending"] = True
                QtCore.QTimer.singleShot(0, selection_changed)

        addSelection = removeSelection = setSelection = clearSelection = _later

    _state["observer"] = Selection()
    Gui.Selection.addObserver(_state["observer"])


def show():
    current = ribbon()
    current.tips()
    if current.switcher is not None:
        current.switcher.fill()
    current.show()
    watch_selection()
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
