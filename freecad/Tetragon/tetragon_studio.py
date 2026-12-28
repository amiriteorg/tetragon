"""Tetragon Studio: a dockable FreeCAD panel for projects, site data, sources and an assistant.

Qt lives here; decisions live in `tetragon.studio`, which is unit-tested without Qt. Every
backend call is an asynchronous QProcess running the project environment's
`python -m tetragon.cli --workspace <ws> ...`; the panel never blocks FreeCAD.
"""

from __future__ import annotations

import html
import json
import math
import os
import time
from pathlib import Path

from PySide import QtCore, QtGui, QtSvg

from tetragon import studio as logic
from tetragon.freecad_native import serial_booleans

Qt = QtCore.Qt
ICONS = Path(__file__).resolve().parent / "icons"
PAGES = (
    ("project", "Project", "tab-project"),
    ("site", "Site", "tab-site"),
    ("skraafoto", "Skråfoto", "tab-skraafoto"),
    ("sources", "Sources", "tab-sources"),
    ("families", "Families", "tab-families"),
    ("assistant", "Assistant", "tab-assistant"),
    ("settings", "Settings", "tab-settings"),
)
DIRECTION_LABELS = {
    "north": "North",
    "east": "East",
    "south": "South",
    "west": "West",
    "nadir": "Top-down",
}
DIRECTION_ANGLE = {"north": 0, "east": 90, "south": 180, "west": 270}

# ---------------------------------------------------------------- theme

# Tetragon's studio panels: white surfaces with #0070FF blue as the accent. (The ribbon's
# icons take tetragon.sh's glacier instead: icon_accent.)
LIGHT = {
    "surface": "#f4f6f9",
    "card": "#ffffff",
    "sunken": "#eef1f6",
    "border": "#e2e7ef",
    "border_strong": "#cbd3df",
    "text": "#141a24",
    "muted": "#5a6474",
    "faint": "#8a93a2",
    "brand": "#ffffff",
    "brand_2": "#eef4ff",
    "brand_text": "#141a24",
    "brand_muted": "#5a6474",
    "accent": "#0070ff",
    "accent_hover": "#1a80ff",
    "accent_pressed": "#005fd6",
    "on_accent": "#ffffff",
    "accent_soft": "#e8f1ff",
    "accent_soft_text": "#0056c7",
    "selection": "#eef5ff",
    "danger": "#b42318",
    "danger_soft": "#fde8e5",
    "warn": "#8a5300",
    "warn_soft": "#fcf0d6",
    "link": "#0062e0",
    "user_bubble": "#e6f0ff",
    "map_wash": "#eef1f6",
    "ink": "#1b2533",
    "tooltip_bg": "#141a24",
    "tooltip_text": "#ffffff",
}
DARK = {
    "surface": "#0f1216",
    "card": "#171b21",
    "sunken": "#1e232b",
    "border": "#262c35",
    "border_strong": "#353d49",
    "text": "#e7eaef",
    "muted": "#9aa3b1",
    "faint": "#6c7583",
    "brand": "#171b21",
    "brand_2": "#202631",
    "brand_text": "#e7eaef",
    "brand_muted": "#9aa3b1",
    "accent": "#2d86ff",
    "accent_hover": "#4a97ff",
    "accent_pressed": "#1c73eb",
    "on_accent": "#ffffff",
    "accent_soft": "#13243d",
    "accent_soft_text": "#8dbbff",
    "selection": "#152238",
    "danger": "#f19285",
    "danger_soft": "#3a1d19",
    "warn": "#efc06a",
    "warn_soft": "#382c14",
    "link": "#7fb1ff",
    "user_bubble": "#16305a",
    "map_wash": "#1e232b",
    "ink": "#1b2533",
    "tooltip_bg": "#e7eaef",
    "tooltip_text": "#0f1216",
}


def stylesheet(t):
    CHECK = (ICONS / "checkbox-on.svg").as_posix()  # noqa: N806
    return f"""
QWidget {{ font-size: 12px; color: {t["text"]}; }}
QWidget#StudioRoot, QDialog#TetragonStudioDialog {{ background: {t["surface"]}; }}
QScrollArea, QStackedWidget {{ background: transparent; border: none; }}
QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QToolTip {{ background: {t["tooltip_bg"]}; color: {t["tooltip_text"]}; border: none; padding: 4px 6px; }}

QFrame#StudioHeader, QFrame#StudioNav {{ background: {t["brand"]}; border: none; }}
QFrame#StudioNav {{ border-bottom: 1px solid {t["border"]}; }}
QLabel#HeaderTitle {{ color: {t["brand_text"]}; font-size: 14px; font-weight: 600; }}
QLabel#HeaderSubtitle {{ color: {t["brand_muted"]}; font-size: 11px; }}
QToolButton[nav="true"] {{
    background: transparent; border: none; border-bottom: 2px solid transparent;
    color: {t["brand_muted"]}; font-size: 11px; padding: 6px 0 5px 0; margin: 0;
}}
QToolButton[nav="true"]:hover {{ color: {t["brand_text"]}; background: {t["brand_2"]}; }}
QToolButton[nav="true"]:checked {{ color: {t["brand_text"]}; border-bottom: 2px solid {t["accent"]};
    font-weight: 600; }}
QToolButton[header="true"] {{ background: transparent; border: none; border-radius: 6px;
    padding: 4px; }}
QToolButton[header="true"]:hover {{ background: {t["brand_2"]}; }}

QFrame[card="true"] {{ background: {t["card"]}; border: 1px solid {t["border"]};
    border-radius: 10px; }}
QFrame[card="sunken"] {{ background: {t["sunken"]}; border: none; border-radius: 10px; }}
QFrame[card="drop"] {{ background: {t["card"]}; border: 1.5px dashed {t["border_strong"]};
    border-radius: 10px; }}
QFrame[card="drop"][active="true"] {{ background: {t["accent_soft"]};
    border: 1.5px dashed {t["accent"]}; }}
QFrame[divider="true"] {{ background: {t["border"]}; border: none; max-height: 1px;
    min-height: 1px; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 15px; font-weight: 600; }}
QLabel[role="heading"] {{ font-size: 13px; font-weight: 600; }}
QLabel[role="caption"] {{ font-size: 11px; font-weight: 600; color: {t["muted"]}; }}
QLabel[role="caption-changed"] {{ font-size: 11px; font-weight: 600;
    color: {t["accent_soft_text"]}; }}
QLabel[role="muted"] {{ color: {t["muted"]}; }}
QLabel[role="small"] {{ font-size: 11px; color: {t["muted"]}; }}
QLabel[role="faint"] {{ font-size: 11px; color: {t["faint"]}; }}
QLabel[role="mono"] {{ font-family: Menlo, monospace; font-size: 11px;
    color: {t["muted"]}; }}
QLabel[role="value"] {{ font-weight: 600; }}
QLabel[role="ok"] {{ font-size: 11px; color: {t["accent_soft_text"]}; }}
QLabel[role="error"] {{ font-size: 11px; color: {t["danger"]}; }}
QLabel[thumb="true"] {{ background: {t["sunken"]}; border-radius: 7px; }}
QLabel[role="empty-title"] {{ font-size: 14px; font-weight: 600; }}
QLabel[role="empty-body"] {{ color: {t["muted"]}; }}
QLabel[role="icon-bubble"] {{ background: {t["accent_soft"]}; border-radius: 24px; }}

QLabel[chip="ok"], QLabel[chip="warn"], QLabel[chip="error"], QLabel[chip="neutral"],
QLabel[chip="photo"] {{ border-radius: 9px; padding: 1px 8px; min-height: 18px;
    font-size: 11px; font-weight: 600; }}
QLabel[chip="ok"] {{ background: {t["accent_soft"]}; color: {t["accent_soft_text"]}; }}
QLabel[chip="warn"] {{ background: {t["warn_soft"]}; color: {t["warn"]}; }}
QLabel[chip="error"] {{ background: {t["danger_soft"]}; color: {t["danger"]}; }}
QLabel[chip="neutral"] {{ background: {t["sunken"]}; color: {t["muted"]}; }}
QLabel[chip="photo"] {{ background: rgba(15, 42, 31, 0.78); color: #ffffff; }}

QPushButton {{ border-radius: 7px; padding: 0 12px; min-height: 30px; min-width: 0;
    font-weight: 600;
    background: {t["card"]}; color: {t["text"]}; border: 1px solid {t["border_strong"]}; }}
QPushButton:hover {{ background: {t["sunken"]}; }}
QPushButton:pressed {{ background: {t["border"]}; }}
QPushButton:disabled {{ color: {t["faint"]}; background: {t["sunken"]};
    border-color: {t["border"]}; }}
QPushButton[variant="primary"] {{ background: {t["accent"]}; color: {t["on_accent"]};
    border: 1px solid {t["accent_pressed"]}; }}
QPushButton[variant="primary"]:hover {{ background: {t["accent_hover"]}; }}
QPushButton[variant="primary"]:pressed {{ background: {t["accent_pressed"]}; }}
QPushButton[variant="primary"]:disabled {{ background: {t["sunken"]}; color: {t["faint"]};
    border-color: {t["border"]}; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent;
    color: {t["link"]}; padding: 0 8px; }}
QPushButton[variant="ghost"]:hover {{ background: {t["sunken"]}; }}
QPushButton[variant="danger"] {{ background: {t["card"]}; color: {t["danger"]};
    border: 1px solid {t["danger"]}; }}
QPushButton[variant="danger"]:hover {{ background: {t["danger_soft"]}; }}
QPushButton[compact="true"] {{ min-height: 24px; padding: 0 9px; font-size: 11px;
    border-radius: 6px; }}
QPushButton[iconOnly="true"] {{ padding: 0; min-width: 30px; max-width: 30px; }}
QToolButton[section="true"] {{ background: transparent; border: none; padding: 5px 0;
    font-size: 12px; font-weight: 600; color: {t["text"]}; text-align: left; }}
QToolButton[section="true"]:hover {{ color: {t["link"]}; }}
QListWidget[checklist="true"] {{ background: {t["card"]}; border: 1px solid {t["border_strong"]};
    border-radius: 7px; padding: 2px; }}
QListWidget[checklist="true"]::item {{ padding: 3px 4px; }}
QPushButton[iconOnly="true"][compact="true"] {{ min-width: 24px; max-width: 24px; }}
QPushButton[segment="first"], QPushButton[segment="middle"],
QPushButton[segment="last"] {{ border-radius: 0; min-height: 26px; font-size: 11px; padding: 0 10px;
    background: {t["card"]}; color: {t["muted"]}; border: 1px solid {t["border_strong"]}; }}
QPushButton[segment="first"] {{ border-top-left-radius: 7px; border-bottom-left-radius: 7px; }}
QPushButton[segment="last"] {{ border-top-right-radius: 7px;
    border-bottom-right-radius: 7px; }}
QPushButton[segment="first"]:checked, QPushButton[segment="middle"]:checked,
QPushButton[segment="last"]:checked {{ background: {t["accent"]}; color: {t["on_accent"]};
    border-color: {t["accent"]}; }}
QFrame[suggestion="true"] {{ background: {t["card"]}; border: 1px solid {t["border"]};
    border-radius: 9px; }}
QFrame[suggestion="true"]:hover {{ border-color: {t["accent"]}; background: {t["selection"]}; }}

QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {t["card"]};
    border: 1px solid {t["border_strong"]}; border-radius: 7px; padding: 0 8px;
    min-height: 30px; selection-background-color: {t["accent"]};
    selection-color: {t["on_accent"]}; }}
QPlainTextEdit {{ padding: 6px 8px; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus {{ border: 1px solid {t["accent"]}; }}
QLineEdit[invalid="true"], QPlainTextEdit[invalid="true"], QSpinBox[invalid="true"],
QDoubleSpinBox[invalid="true"], QComboBox[invalid="true"] {{ border: 1px solid {t["danger"]}; }}
QLineEdit:disabled {{ color: {t["faint"]}; background: {t["sunken"]}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {t["card"]}; border: 1px solid {t["border_strong"]};
    selection-background-color: {t["selection"]}; selection-color: {t["text"]}; outline: 0; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button,
QDoubleSpinBox::down-button {{ width: 0; border: none; }}
QTableWidget {{ background: {t["card"]}; border: 1px solid {t["border_strong"]};
    border-radius: 7px; gridline-color: {t["border"]};
    selection-background-color: {t["selection"]}; selection-color: {t["text"]}; }}
QTableCornerButton::section {{ background: {t["sunken"]}; border: none; }}
QHeaderView::section {{ background: {t["sunken"]}; color: {t["muted"]}; border: none;
    border-bottom: 1px solid {t["border"]}; padding: 3px 6px; font-size: 11px;
    font-weight: 600; }}
QPlainTextEdit[composer="true"] {{ border-radius: 10px; padding: 7px 10px; }}

QListWidget {{ background: transparent; border: none; outline: 0; }}
QListWidget::item {{ border: none; padding: 0; margin: 0; }}
QListWidget::item:selected, QListWidget::item:hover {{ background: transparent; }}
QListWidget[suggestions="true"] {{ background: {t["card"]}; border: 1px solid {t["border"]};
    border-radius: 9px; padding: 4px; }}
QListWidget[suggestions="true"]::item {{ padding: 7px 8px; border-radius: 6px; }}
QListWidget[suggestions="true"]::item:hover {{ background: {t["sunken"]}; }}
QListWidget[suggestions="true"]::item:selected {{ background: {t["selection"]};
    color: {t["text"]}; }}

QFrame[row="project"] {{ background: {t["card"]}; border: 1px solid {t["border"]};
    border-radius: 9px; }}
QFrame[row="project"]:hover {{ border-color: {t["border_strong"]}; }}
QFrame[row="project"][selected="true"] {{ background: {t["selection"]};
    border: 1.5px solid {t["accent"]}; }}
QFrame[row="reference"] {{ background: {t["card"]}; border: 1px solid {t["border"]};
    border-radius: 9px; }}
QFrame[row="reference"]:hover {{ border-color: {t["border_strong"]}; }}
QFrame[row="pending"] {{ background: {t["sunken"]}; border-radius: 7px; }}

QFrame[banner="info"], QFrame[banner="loading"], QFrame[banner="success"],
QFrame[banner="warn"], QFrame[banner="error"] {{ border-radius: 9px; border: none; }}
QFrame[banner="info"], QFrame[banner="loading"] {{ background: {t["sunken"]}; }}
QFrame[banner="success"] {{ background: {t["accent_soft"]}; }}
QFrame[banner="warn"] {{ background: {t["warn_soft"]}; }}
QFrame[banner="error"] {{ background: {t["danger_soft"]}; }}
QFrame[banner="success"] QLabel {{ color: {t["accent_soft_text"]}; }}
QFrame[banner="warn"] QLabel {{ color: {t["warn"]}; }}
QFrame[banner="error"] QLabel {{ color: {t["danger"]}; }}

QFrame[bubble="user"] {{ background: {t["user_bubble"]}; border-radius: 12px;
    border-bottom-right-radius: 4px; }}
QFrame[bubble="assistant"] {{ background: {t["card"]}; border: 1px solid {t["border"]};
    border-radius: 12px; border-top-left-radius: 4px; }}
QFrame[bubble="error"] {{ background: {t["danger_soft"]}; border-radius: 10px; }}
QFrame[bubble="error"] QLabel {{ color: {t["danger"]}; }}
QFrame[bubble="tool"] {{ background: {t["sunken"]}; border-radius: 8px; }}
QFrame[bubble="status"] {{ background: transparent; }}
QPlainTextEdit[code="true"] {{ background: {t["card"]}; border: 1px solid {t["border"]};
    border-radius: 6px; font-family: Menlo, monospace; font-size: 11px;
    color: {t["muted"]}; padding: 4px 6px; }}

QProgressBar {{ background: {t["sunken"]}; border: none; border-radius: 3px; max-height: 6px;
    min-height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {t["accent"]}; border-radius: 3px; }}

QScrollBar:vertical {{ background: {t["surface"]}; width: 10px; margin: 0; border: none; }}
QScrollBar::handle:vertical {{ background: {t["border_strong"]}; border-radius: 3px;
    min-height: 32px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {t["faint"]}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; border: none;
    background: none; }}
QScrollBar::up-arrow:vertical, QScrollBar::down-arrow:vertical {{ width: 0; height: 0;
    border: none; background: none; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QPlainTextEdit QScrollBar:vertical {{ background: {t["card"]}; }}
QScrollBar:horizontal {{ height: 0; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid {t["border_strong"]}; background: {t["card"]}; }}
QCheckBox::indicator:checked {{ background: {t["accent"]}; border-color: {t["accent_pressed"]};
    image: url("{CHECK}"); }}
QCheckBox::indicator:disabled {{ background: {t["sunken"]}; border-color: {t["border"]}; }}
"""


_icon_cache = {}


def svg_pixmap(name, color, size, ratio=2.0, accent=None, opacity=1.0):
    """An icon drawn in color (its #000000), and its accent (#0070FF) in accent if given;
    below opacity 1 the whole drawing fades as one, so shapes over each other don't darken."""
    key = (name, color, size, ratio, accent, opacity)
    if key not in _icon_cache:
        try:
            data = (ICONS / f"{name}.svg").read_text().replace("#000000", color)
        except OSError:
            data = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"/>'
        if accent:
            data = data.replace("#0070FF", accent)
        renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(data.encode()))
        pixmap = QtGui.QPixmap(int(size * ratio), int(size * ratio))
        pixmap.fill(Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        renderer.render(painter)
        painter.end()
        if opacity < 1:
            whole = pixmap.toImage()
            pixmap.fill(Qt.transparent)
            painter = QtGui.QPainter(pixmap)
            painter.setOpacity(opacity)
            painter.drawImage(0, 0, whole)
            painter.end()
        pixmap.setDevicePixelRatio(ratio)
        _icon_cache[key] = pixmap
    return _icon_cache[key]


def svg_icon(name, color, size=16, checked_color=None, disabled_color=None, disabled_opacity=1.0,
             accent=None):  # fmt: skip
    """A QIcon of an SVG in color, its accent in `accent` where given; disabled, its ink and its
    accent both in disabled_color at disabled_opacity, so a greyed-out icon is one grey, not
    grey with the accent still in it."""
    icon = QtGui.QIcon()
    icon.addPixmap(svg_pixmap(name, color, size, accent=accent), QtGui.QIcon.Normal,
                   QtGui.QIcon.Off)  # fmt: skip
    if checked_color:
        icon.addPixmap(svg_pixmap(name, checked_color, size, accent=accent), QtGui.QIcon.Normal,
                       QtGui.QIcon.On)  # fmt: skip
    if disabled_color:
        faded = svg_pixmap(
            name, disabled_color, size, accent=disabled_color, opacity=disabled_opacity
        )
        icon.addPixmap(faded, QtGui.QIcon.Disabled, QtGui.QIcon.Off)
    return icon


def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def set_prop(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        repolish(widget)


def label(text="", role=None, wrap=False, selectable=False):
    widget = QtGui.QLabel(text)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
    return widget


class Button(QtGui.QPushButton):
    """Sized from its content; Qt's push buttons otherwise insist on about 80 px."""

    def sizeHint(self):
        hint = super().sizeHint()
        text = self.text().replace("&", "")
        if not text:
            return QtCore.QSize(hint.height(), hint.height())
        icon = 0 if self.icon().isNull() else self.iconSize().width() + 6
        padding = 18 if self.property("compact") else 24
        width = self.fontMetrics().horizontalAdvance(text) + icon + padding + 6
        return QtCore.QSize(width, hint.height())

    def minimumSizeHint(self):
        return self.sizeHint()


def button(text="", icon=None, variant="secondary", tip=None, small=False, slot=None):
    widget = Button(text)
    widget.setProperty("variant", variant)
    widget.setCursor(Qt.PointingHandCursor)
    # Content-sized unless a layout opts in: rows share space with eliding labels.
    widget.setSizePolicy(QtGui.QSizePolicy.Fixed, QtGui.QSizePolicy.Fixed)
    if small:
        widget.setProperty("compact", True)
    if icon:
        widget.setProperty("iconName", icon)
    if not text:
        widget.setProperty("iconOnly", True)
    if tip:
        widget.setToolTip(tip)
        widget.setAccessibleName(tip)
    if slot:
        widget.clicked.connect(slot)
    return widget


def card(kind="true", margins=12, spacing=8):
    frame = QtGui.QFrame()
    frame.setProperty("card", kind)
    layout = QtGui.QVBoxLayout(frame)
    layout.setContentsMargins(margins, margins, margins, margins)
    layout.setSpacing(spacing)
    return frame, layout


def hbox(*widgets, spacing=8, margins=(0, 0, 0, 0)):
    layout = QtGui.QHBoxLayout()
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    for widget in widgets:
        if widget is None:
            layout.addStretch(1)
        elif isinstance(widget, int):
            layout.addSpacing(widget)
        elif isinstance(widget, QtGui.QLayout):
            layout.addLayout(widget)
        else:
            layout.addWidget(widget)
    return layout


def chip(text, kind="neutral"):
    widget = QtGui.QLabel(text)
    widget.setProperty("chip", kind)
    widget.setSizePolicy(QtGui.QSizePolicy.Fixed, QtGui.QSizePolicy.Fixed)
    return widget


def set_chip(widget, text, kind):
    widget.setText(text)
    set_prop(widget, "chip", kind)


def icon_label(name, role="muted", size=16):
    widget = QtGui.QLabel()
    widget.setProperty("iconName", name)
    widget.setProperty("iconRole", role)
    widget.setProperty("iconSize", size)
    widget.setFixedSize(size, size)
    return widget


def divider():
    line = QtGui.QFrame()
    line.setProperty("divider", True)
    return line


class Switcher(QtGui.QWidget):
    """Shows one child at a time. Hidden children leave the layout, unlike a QStackedWidget,
    whose layout sizes every page to the tallest one."""

    def __init__(self):
        super().__init__()
        self.layout_ = QtGui.QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.pages = []
        self.current = None

    def addWidget(self, widget):
        self.pages.append(widget)
        self.layout_.addWidget(widget)
        widget.setVisible(len(self.pages) == 1)
        if self.current is None:
            self.current = widget

    def setCurrentWidget(self, widget):
        self.current = widget
        for page in self.pages:
            page.setVisible(page is widget)

    def currentWidget(self):
        return self.current


def open_path(path):
    QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))


def write_private(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(text)


class ElidedLabel(QtGui.QLabel):
    def __init__(self, text="", mode=Qt.ElideRight, role=None):
        super().__init__()
        self._full = ""
        self._mode = mode
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QtGui.QSizePolicy.Ignored, QtGui.QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self._elide()

    def text_full(self):
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange):
            self._elide()

    def _elide(self):
        width = max(0, self.width())
        text = self.fontMetrics().elidedText(self._full, self._mode, width)
        super().setText(text)
        self.setToolTip(self._full if text != self._full else "")

    def minimumSizeHint(self):
        return QtCore.QSize(16, self.fontMetrics().height())

    def sizeHint(self):
        return QtCore.QSize(
            min(self.fontMetrics().horizontalAdvance(self._full) + 2, 480),
            self.fontMetrics().height(),
        )


class Spinner(QtGui.QWidget):
    def __init__(self, size=16, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._color = QtGui.QColor(LIGHT["accent"])
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)

    def set_color(self, color):
        self._color = QtGui.QColor(color)

    def _tick(self):
        if self.isVisible():
            self._angle = (self._angle + 30) % 360
            self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        width = max(1.6, self.width() / 9)
        rect = QtCore.QRectF(self.rect()).adjusted(width, width, -width, -width)
        track = QtGui.QColor(self._color)
        track.setAlpha(50)
        painter.setPen(QtGui.QPen(track, width))
        painter.drawEllipse(rect)
        painter.setPen(QtGui.QPen(self._color, width, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(rect, int(-self._angle * 16), int(100 * 16))


class Banner(QtGui.QFrame):
    """Inline status: info, loading, success, warn or error, with an optional action."""

    ICONS = {
        "info": "info",
        "success": "check-circle",
        "warn": "alert",
        "error": "alert",
        "loading": None,
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("banner", "info")
        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 8, 8)
        layout.setSpacing(8)
        self.icon = icon_label("info", "muted", 16)
        self.spinner = Spinner(16)
        self.text = label(wrap=True, selectable=True)
        self.text.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Preferred)
        self.action = button(small=True)
        self.action.hide()
        self.close_button = button(icon="close", variant="ghost", small=True, tip="Dismiss")
        self.close_button.clicked.connect(self.hide)
        layout.addWidget(self.icon, 0, Qt.AlignTop)
        layout.addWidget(self.spinner, 0, Qt.AlignTop)
        layout.addWidget(self.text, 1)
        layout.addWidget(self.action, 0, Qt.AlignVCenter)
        layout.addWidget(self.close_button, 0, Qt.AlignTop)
        self._callback = None
        self.action.clicked.connect(self._act)
        self.hide()

    def _act(self):
        if self._callback:
            self._callback()

    def show_message(self, kind, text, action=None, callback=None, closable=True):
        set_prop(self, "banner", kind)
        role = {"error": "danger", "warn": "warn", "success": "accent_soft_text"}.get(kind, "muted")
        self.icon.setProperty("iconName", self.ICONS.get(kind) or "info")
        self.icon.setProperty("iconRole", role)
        studio = find_studio(self)
        if studio:
            studio.paint_icon(self.icon)
            self.spinner.set_color(studio.theme["accent"])
        self.icon.setVisible(kind != "loading")
        self.spinner.setVisible(kind == "loading")
        self.text.setText(text)
        self._callback = callback
        self.action.setText(action or "")
        self.action.setVisible(bool(action))
        self.close_button.setVisible(closable and kind != "loading")
        for child in self.findChildren(QtGui.QLabel):
            repolish(child)
        self.show()


class EmptyState(QtGui.QWidget):
    def __init__(self, icon, title, body, action=None, callback=None):
        super().__init__()
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(16, 28, 16, 28)
        layout.setSpacing(8)
        bubble = QtGui.QLabel()
        bubble.setProperty("role", "icon-bubble")
        bubble.setFixedSize(48, 48)
        bubble.setAlignment(Qt.AlignCenter)
        bubble.setProperty("iconName", icon)
        bubble.setProperty("iconRole", "accent_soft_text")
        bubble.setProperty("iconSize", 22)
        layout.addWidget(bubble, 0, Qt.AlignHCenter)
        layout.addSpacing(4)
        self.title = label(title, "empty-title", wrap=True)
        self.title.setAlignment(Qt.AlignCenter)
        self.body = label(body, "empty-body", wrap=True)
        self.body.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.title)
        layout.addWidget(self.body)
        self.action = None
        if action:
            self.action = button(action, variant="primary", slot=callback)
            layout.addSpacing(4)
            layout.addWidget(self.action, 0, Qt.AlignHCenter)
        layout.addStretch(1)
        self.setSizePolicy(QtGui.QSizePolicy.Preferred, QtGui.QSizePolicy.Maximum)

    def set_text(self, title, body):
        self.title.setText(title)
        self.body.setText(body)


def freecad_prefers_dark():
    """FreeCAD themes are stylesheets; the palette alone can stay light under a dark theme."""
    try:
        import FreeCAD as App

        group = App.ParamGet("User parameter:BaseApp/Preferences/MainWindow")
        names = (group.GetString("StyleSheet", ""), group.GetString("Theme", ""))
    except ImportError:
        return False
    return any("dark" in name.lower() for name in names)


def icon_ink():
    """The colour Tetragon's icons take in FreeCAD's theme (its text colour): the ribbon's,
    and the command icons' in FreeCAD's menus."""
    return "#e8e8e8" if freecad_prefers_dark() else "#202020"


# The icons' accent (drawn #0070FF, what a command makes) in FreeCAD's theme: tetragon.sh's
# glacier on a dark ribbon, a deeper glacier on a light one, where the pale one would fall
# under 3:1 (1.3:1 on FreeCAD's light grey; the deep one 3.8:1, the pale one 9:1 on dark).
GLACIER = "#a9d6e5"
GLACIER_DEEP = "#3d7f96"


def icon_accent():
    """The colour an icon's accent takes in FreeCAD's theme: the ribbon's and the menus'."""
    return GLACIER if freecad_prefers_dark() else GLACIER_DEEP


def find_studio(widget):
    while widget is not None:
        if isinstance(widget, Studio):
            return widget
        studio = widget.property("studio") if hasattr(widget, "property") else None
        if isinstance(studio, Studio):
            return studio
        widget = widget.parentWidget()
    return _instance["studio"]


# ---------------------------------------------------------------- processes


class Runner(QtCore.QObject):
    """Asynchronous child processes, keyed so a new request can replace a stale one."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = {}
        self.processes = set()
        # QProcess destructors emit `finished`; callbacks must not run during teardown.
        life = self.life = {"closing": False}
        self.destroyed.connect(lambda *_: life.update(closing=True))
        app = QtCore.QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)
        # Before any child runs: its exit signal must not cut OCC's thread waits short.
        serial_booleans()

    def environment(self):
        env = QtCore.QProcessEnvironment.systemEnvironment()
        for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
            env.remove(name)
        current = [p for p in env.value("PATH", "").split(os.pathsep) if p]
        extra = [str(p) for p in logic.gui_search_path() if str(p) not in current]
        env.insert("PATH", os.pathsep.join(current + extra))
        if not env.contains("TETRAGON_FREECAD_PYTHON"):
            try:
                import FreeCAD as App

                runtime = Path(App.getHomePath()) / "bin/python"
                if runtime.is_file():
                    env.insert("TETRAGON_FREECAD_PYTHON", str(runtime))
            except ImportError:
                pass
        return env

    def start(
        self, program, args, done, key=None, stdin=None, cwd=None, on_stdout=None, environment=None
    ):
        """Run `program args`; `done(code, stdout, stderr)` runs once, unless cancelled.
        `environment`, a dict, replaces the process environment entirely (a FreeCAD process
        gets only what tetragon.subtasks.freecad_environment allows)."""
        if self.life["closing"]:
            return None
        if key is not None:
            self.cancel(key)
        process = QtCore.QProcess(self)
        process.setProgram(str(program))
        process.setArguments([str(a) for a in args])
        if environment is None:
            process.setProcessEnvironment(self.environment())
        else:
            clean = QtCore.QProcessEnvironment()
            for name, value in environment.items():
                clean.insert(name, value)
            process.setProcessEnvironment(clean)
        if cwd:
            process.setWorkingDirectory(str(cwd))
        state = {"done": False, "cancelled": False, "out": bytearray()}
        life = self.life

        def read():
            try:
                chunk = bytes(process.readAllStandardOutput())
            except RuntimeError:  # Qt already deleted the process during shutdown.
                return
            if on_stdout and not state["cancelled"]:
                on_stdout(chunk)
            else:
                state["out"] += chunk

        def settle():
            state["done"] = True
            self.processes.discard(process)
            if self.active.get(key) is process:
                del self.active[key]
            try:
                process.deleteLater()
            except RuntimeError:
                pass

        def finish(code, status=None):
            if state["done"]:
                return
            read()
            try:
                stderr = bytes(process.readAllStandardError()).decode("utf-8", "replace")
            except RuntimeError:
                stderr = ""
            settle()
            if state["cancelled"] or life["closing"]:
                return
            crashed = status == QtCore.QProcess.CrashExit
            done(-1 if crashed else code, bytes(state["out"]).decode("utf-8", "replace"), stderr)

        def failed(error):
            if error != QtCore.QProcess.FailedToStart or state["done"]:
                return
            settle()
            if not state["cancelled"] and not life["closing"]:
                done(-1, "", f"command not found: {Path(str(program)).name}")

        process.readyReadStandardOutput.connect(read)
        process.finished.connect(finish)
        process.errorOccurred.connect(failed)
        process._tetragon_state = state
        self.processes.add(process)
        if key is not None:
            self.active[key] = process
        serial_booleans()  # in case a boolean was running when the runner was made
        process.start()
        if stdin is not None:
            process.write(stdin.encode())
        process.closeWriteChannel()
        return process

    def _stop(self, process, wait=False):
        process._tetragon_state["cancelled"] = True
        try:
            process.kill()
            if wait:
                process.waitForFinished(1000)
        except RuntimeError:
            pass

    def cancel(self, key):
        process = self.active.pop(key, None)
        if process is None:
            return False
        self._stop(process)
        return True

    def running(self, key):
        return key in self.active

    def shutdown(self):
        """Stop every child, keyed or not, before Qt deletes them when FreeCAD quits.

        Hiding the panel does not call this: a running build keeps going."""
        self.life["closing"] = True
        self.active.clear()
        for process in list(self.processes):
            self._stop(process, wait=True)
        self.processes.clear()


class Preferences:
    PATH = "User parameter:BaseApp/Preferences/Mod/Tetragon/Studio"

    def __init__(self):
        self.memory = {}
        try:
            import FreeCAD as App

            self.group = App.ParamGet(self.PATH)
        except ImportError:
            self.group = None

    def get(self, name, default=""):
        if self.group is not None:
            return self.group.GetString(name, default)
        return self.memory.get(name, default)

    def set(self, name, value):
        if self.group is not None:
            self.group.SetString(name, str(value))
        else:
            self.memory[name] = str(value)


# ---------------------------------------------------------------- pages


class Page(QtGui.QScrollArea):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setWidgetResizable(True)
        self.setFrameShape(QtGui.QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        body = QtGui.QWidget()
        body.setAutoFillBackground(False)
        self.body = QtGui.QVBoxLayout(body)
        self.body.setContentsMargins(12, 12, 12, 12)
        self.body.setSpacing(10)
        self.setWidget(body)

    def cli(self, args, done, key=None, source_roots=()):
        return self.studio.cli(args, done, key=key, source_roots=source_roots)

    def shown(self):
        pass


class ProjectRow(QtGui.QFrame):
    def __init__(self, row):
        super().__init__()
        self.row = row
        self.setProperty("row", "project")
        self.setCursor(Qt.PointingHandCursor)
        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)
        self.dot = QtGui.QLabel()
        self.dot.setFixedSize(8, 8)
        text = QtGui.QVBoxLayout()
        text.setSpacing(1)
        self.name = ElidedLabel(row.get("name") or row["id"], role="value")
        build = row.get("build")
        if build and build.get("is_current"):
            status = f"built {build['built_at']}"
        elif build:
            status = f"rev {build.get('revision')} built {build['built_at']}"
        else:
            status = "not built yet"
        self.meta = ElidedLabel(f"{row['id']} · {status}", role="small")
        text.addWidget(self.name)
        text.addWidget(self.meta)
        layout.addWidget(self.dot, 0, Qt.AlignVCenter)
        layout.addLayout(text, 1)
        self.revision = chip(f"rev {row.get('revision', '?')}", "neutral")
        layout.addWidget(self.revision, 0, Qt.AlignVCenter)

    def paint(self, theme):
        build = self.row.get("build")
        color = (
            theme["accent"]
            if build and build.get("is_current")
            else theme["warn"]
            if build
            else theme["border_strong"]
        )
        self.dot.setStyleSheet(f"background: {color}; border-radius: 4px;")
        self.dot.setToolTip(
            "Latest build matches this revision"
            if build and build.get("is_current")
            else "Built from an older revision"
            if build
            else "Not built yet"
        )


class ProjectPage(Page):
    def __init__(self, studio):
        super().__init__(studio)
        chips = QtGui.QHBoxLayout()
        chips.setSpacing(6)
        self.freecad_chip = chip("FreeCAD …")
        self.keys_chip = chip("Keys …")
        self.blender_chip = chip("Blender …")
        for widget in (self.freecad_chip, self.keys_chip, self.blender_chip):
            chips.addWidget(widget)
        chips.addStretch(1)
        self.body.addLayout(chips)

        # Current project card: the things you act on stay at the top.
        self.current, layout = card(spacing=6)
        top = QtGui.QHBoxLayout()
        top.setSpacing(8)
        self.title = ElidedLabel("No project selected", role="title")
        self.status_chip = chip("", "neutral")
        self.status_chip.hide()
        top.addWidget(self.title, 1)
        top.addWidget(self.status_chip, 0, Qt.AlignVCenter)
        layout.addLayout(top)
        self.meta = ElidedLabel("Select or create a project below.", role="small")
        layout.addWidget(self.meta)
        address = QtGui.QHBoxLayout()
        address.setSpacing(6)
        self.address_icon = icon_label("pin", "faint", 14)
        self.address = ElidedLabel("", role="muted")
        address.addWidget(self.address_icon)
        address.addWidget(self.address, 1)
        layout.addLayout(address)
        self.build_line = ElidedLabel("", role="small")
        layout.addWidget(self.build_line)
        layout.addSpacing(2)
        self.build_button = button("Build", "refresh", "primary", "Build model and drawings")
        self.model_button = button("Model", "cube", tip="Open the latest building.FCStd")
        self.live_button = button(
            "Live", "link", tip="Open the model live: it follows every saved change to the project"
        )
        self.pdf_button = button("Drawings", "pdf", tip="Open the latest drawing-set PDF")
        self.folder_button = button("Folder", "folder", tip="Show the project folder")
        self.build_button.clicked.connect(self.build)
        self.model_button.clicked.connect(self.open_model)
        self.live_button.clicked.connect(self.go_live)
        self.pdf_button.clicked.connect(self.open_drawings)
        self.folder_button.clicked.connect(self.open_folder)
        # Two rows: in one they need 468 px, and the dock goes down to 340.
        layout.addLayout(hbox(self.build_button, self.model_button, self.live_button, None))
        layout.addLayout(hbox(self.pdf_button, self.folder_button, None))
        self.progress = QtGui.QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress_label = label("", "small")
        self.progress.hide()
        self.progress_label.hide()
        layout.addWidget(self.progress)
        layout.addWidget(self.progress_label)
        self.banner = Banner()
        layout.addWidget(self.banner)
        self.body.addWidget(self.current)

        heading = QtGui.QHBoxLayout()
        heading.setSpacing(6)
        self.heading = label("Projects", "heading")
        self.count = chip("0", "neutral")
        heading.addWidget(self.heading)
        heading.addWidget(self.count, 0, Qt.AlignVCenter)
        heading.addStretch(1)
        heading.addWidget(
            button(icon="refresh", variant="ghost", tip="Reload projects", slot=self.refresh)
        )
        heading.addWidget(button("New", "plus", small=True, slot=self.new_project))
        self.body.addSpacing(4)
        self.body.addLayout(heading)
        workspace = QtGui.QHBoxLayout()
        workspace.setSpacing(6)
        workspace.addWidget(icon_label("folder", "faint", 14))
        self.workspace = ElidedLabel("", Qt.ElideMiddle, role="small")
        workspace.addWidget(self.workspace, 1)
        workspace.addWidget(
            button("Change…", variant="ghost", small=True, slot=studio.choose_workspace)
        )
        self.body.addLayout(workspace)
        self.list_banner = Banner()
        self.body.addWidget(self.list_banner)
        self.list = QtGui.QListWidget()
        self.list.setAccessibleName("Projects")
        self.list.setSpacing(3)
        self.list.setVerticalScrollMode(QtGui.QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        self.list.currentRowChanged.connect(self._row_changed)
        self.list.setMinimumHeight(180)
        self.body.addWidget(self.list, 100)
        self.empty = EmptyState(
            "tab-project",
            "No projects in this workspace",
            "Search an address on the Site tab and create a project from its building "
            "outline, or start an empty one.",
            "New project",
            self.new_project,
        )
        self.empty.hide()
        self.body.addWidget(self.empty)
        # Leftover height goes to the list, or here when the list is hidden.
        self.body.addStretch(1)
        self.current.setSizePolicy(QtGui.QSizePolicy.Preferred, QtGui.QSizePolicy.Maximum)
        self.rows = []
        self.started = None
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.update_current()

    # data
    def refresh(self):
        self.workspace.setText(str(self.studio.workspace))
        self.list_banner.show_message("loading", "Loading projects…", closable=False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.list_banner.show_message("error", data, "Retry", self.refresh)
                return
            self.list_banner.hide()
            self.show_projects(logic.project_rows(self.studio.workspace, data))

        self.cli(["list"], done, key="list")

    def show_projects(self, rows, select=None):
        self.rows = rows
        self.studio.projects = rows
        self.count.setText(str(len(rows)))
        self.list.blockSignals(True)
        self.list.clear()
        wanted = select or (self.studio.project or {}).get("id") or self.studio.prefs.get("Project")
        current = -1
        for index, row in enumerate(rows):
            item = QtGui.QListWidgetItem()
            widget = ProjectRow(row)
            widget.paint(self.studio.theme)
            item.setSizeHint(QtCore.QSize(10, 52))
            self.list.addItem(item)
            self.list.setItemWidget(item, widget)
            if row["id"] == wanted:
                current = index
        self.list.blockSignals(False)
        self.list.setVisible(bool(rows))
        self.current.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        if current >= 0:
            self.list.setCurrentRow(current)
            self.list.scrollToItem(
                self.list.item(current), QtGui.QAbstractItemView.PositionAtCenter
            )
            self._row_changed(current)
        elif not rows:
            self.studio.set_project(None)
        self._mark_selection()

    def _row_changed(self, index):
        self._mark_selection()
        if 0 <= index < len(self.rows):
            self.studio.set_project(self.rows[index])

    def _mark_selection(self):
        for index in range(self.list.count()):
            widget = self.list.itemWidget(self.list.item(index))
            set_prop(widget, "selected", index == self.list.currentRow())

    def update_current(self):
        project = self.studio.project
        building = self.studio.runner.running("build")
        for widget in (self.model_button, self.live_button, self.pdf_button, self.folder_button):
            widget.setEnabled(False)
        if not project:
            self.title.setText("No project selected")
            self.meta.setText("Select a project below, or create one from an address on Site.")
            self.address.setText("")
            self.address.hide()
            self.address_icon.hide()
            self.build_line.setText("")
            self.build_line.hide()
            self.status_chip.hide()
            self.build_button.setEnabled(False)
            return
        self.title.setText(project.get("name") or project["id"])
        self.meta.setText(f"{project['id']} · revision {project.get('revision')}")
        address = (project.get("site") or {}).get("address") or ""
        self.address.setText(address or "No address bound")
        self.address.show()
        self.address_icon.show()
        self.build_line.show()
        build = project.get("build")
        if build and build.get("is_current"):
            set_chip(self.status_chip, "Up to date", "ok")
            self.build_line.setText(f"Built {build['built_at']} · {build['build_id'][-8:]}")
        elif build:
            set_chip(self.status_chip, "Needs build", "warn")
            self.build_line.setText(
                f"Latest build is from revision {build.get('revision')} ({build['built_at']})"
            )
        else:
            set_chip(self.status_chip, "Not built", "neutral")
            self.build_line.setText("Build to create the FreeCAD model and drawings.")
        self.status_chip.show()
        self.build_button.setEnabled(not building)
        self.model_button.setEnabled(bool(build and build.get("model")))
        self.live_button.setEnabled(True)
        self.pdf_button.setEnabled(bool(build and build.get("drawings")))
        self.folder_button.setEnabled(True)

    def apply_doctor(self, summary):
        if summary is None:
            for widget, name in (
                (self.freecad_chip, "FreeCAD"),
                (self.keys_chip, "Keys"),
                (self.blender_chip, "Blender"),
            ):
                set_chip(widget, f"{name} …", "neutral")
            return
        set_chip(
            self.freecad_chip,
            "✓ FreeCAD" if summary["freecad"] else "✕ FreeCAD runtime",
            "ok" if summary["freecad"] else "error",
        )
        self.freecad_chip.setToolTip(summary["freecad"] or "No FreeCAD Python configured")
        configured = sum(summary["keys"].values())
        set_chip(
            self.keys_chip,
            f"{'✓' if configured == 2 else '!'} Keys {configured}/2",
            "ok" if configured == 2 else "warn",
        )
        self.keys_chip.setToolTip(
            ", ".join(
                f"{logic.PROVIDER_LABELS[p]}: {'configured' if v else 'missing'}"
                for p, v in summary["keys"].items()
            )
        )
        set_chip(
            self.blender_chip,
            "✓ Blender" if summary["blender"] else "– Blender",
            "ok" if summary["blender"] else "neutral",
        )
        self.blender_chip.setToolTip(summary["blender"] or "Blender not found; renders unavailable")

    # actions
    def build(self):
        project = self.studio.project
        if not project:
            return
        self.banner.hide()
        self.started = time.monotonic()
        self.progress.show()
        self.progress_label.show()
        self._tick()
        self.timer.start(1000)
        self.update_current()
        self.build_button.setEnabled(False)

        def done(code, out, err):
            self.timer.stop()
            self.progress.hide()
            self.progress_label.hide()
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data, "Retry", self.build)
            else:
                count = data.get("element_count", "?")
                self.banner.show_message(
                    "success",
                    f"Built {count} elements. The model is open in FreeCAD; drawings are in the "
                    "build folder.",
                )
                self.studio.open_model(Path(data["directory"]) / "building.FCStd")
            self.studio.refresh_projects()

        self.cli(
            ["build", project["id"], "--formats", "fcstd", "step", "svg", "pdf"], done, key="build"
        )

    def _tick(self):
        if self.started is not None:
            seconds = int(time.monotonic() - self.started)
            self.progress_label.setText(
                f"Building solids and drawings in FreeCAD… {seconds // 60}:{seconds % 60:02d}"
            )

    def open_model(self):
        build = (self.studio.project or {}).get("build") or {}
        if build.get("model"):
            self.studio.open_model(build["model"])

    def go_live(self):
        if self.studio.project:
            import tetragon_live

            tetragon_live.go_live(self.studio.project["id"])

    def open_drawings(self):
        build = (self.studio.project or {}).get("build") or {}
        if build.get("drawings"):
            open_path(build["drawings"])

    def open_folder(self):
        if self.studio.project:
            open_path(self.studio.project["directory"])

    def new_project(self):
        dialog = ProjectDialog(self.studio, "New project", "Create")
        if dialog.exec_() != QtGui.QDialog.Accepted:
            return
        project_id, name = dialog.values()["id"], dialog.values()["name"]

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if ok:
                self.banner.show_message("success", f"Created {project_id}.")
                self.studio.refresh_projects(select=project_id)
            else:
                self.list_banner.show_message("error", data)

        self.cli(logic.create_args(project_id, name), done, key="create")


class ProjectDialog(QtGui.QDialog):
    def __init__(self, studio, title, action, name="", storeys=None, outline=False):
        super().__init__(studio)
        self.setObjectName("TetragonStudioDialog")
        self.setWindowTitle(title)
        self.setStyleSheet(stylesheet(studio.theme))
        self.setMinimumWidth(360)
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        layout.addWidget(label(title, "title"))
        form = QtGui.QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.name = QtGui.QLineEdit(name)
        self.name.setPlaceholderText("e.g. H.C. Andersens Boulevard 27")
        self.name.setAccessibleName("Project name")
        self.project_id = QtGui.QLineEdit(logic.slugify(name) if name else "")
        self.project_id.setPlaceholderText("letters, digits, - or _")
        self.project_id.setAccessibleName("Project ID")
        self._auto = True
        self.name.textEdited.connect(self._name_edited)
        self.project_id.textEdited.connect(self._id_edited)
        form.addRow(label("Name", "caption"), self.name)
        form.addRow(label("Project ID", "caption"), self.project_id)
        self.outline = outline
        if outline:
            self.use_bbr = QtGui.QCheckBox(
                f"Use BBR storeys ({storeys})" if storeys else "BBR has no storey count"
            )
            self.use_bbr.setChecked(bool(storeys))
            self.use_bbr.setEnabled(bool(storeys))
            self.storeys = QtGui.QSpinBox()
            self.storeys.setButtonSymbols(QtGui.QAbstractSpinBox.NoButtons)
            self.storeys.setRange(1, 60)
            self.storeys.setValue(storeys or 2)
            self.storeys.setEnabled(not storeys)
            self.use_bbr.toggled.connect(lambda checked: self.storeys.setEnabled(not checked))
            self.height = QtGui.QSpinBox()
            self.height.setButtonSymbols(QtGui.QAbstractSpinBox.NoButtons)
            self.height.setRange(2000, 6000)
            self.height.setSingleStep(50)
            self.height.setValue(2800)
            self.height.setSuffix(" mm")
            self.wall = QtGui.QSpinBox()
            self.wall.setButtonSymbols(QtGui.QAbstractSpinBox.NoButtons)
            self.wall.setRange(100, 1200)
            self.wall.setSingleStep(10)
            self.wall.setValue(360)
            self.wall.setSuffix(" mm")
            form.addRow(label("Storeys", "caption"), self.storeys)
            form.addRow("", self.use_bbr)
            form.addRow(label("Storey height", "caption"), self.height)
            form.addRow(label("Exterior wall", "caption"), self.wall)
            self.party_lines = QtGui.QCheckBox("Provisional party lines from BBR")
            self.party_lines.setToolTip(
                "Divides each floor by its flats' registered areas, for a building with one "
                "plain wing. Estimates: replace them from a floor plan."
            )
            form.addRow("", self.party_lines)
        layout.addLayout(form)
        self.hint = label("", "small", wrap=True)
        layout.addWidget(self.hint)
        if outline:
            note = label(
                "Walls follow the GeoDanmark roof outline, offset inward by half the wall "
                "thickness. All geometry is marked estimated until checked against plans.",
                "small",
                wrap=True,
            )
            layout.addWidget(note)
        layout.addSpacing(4)
        self.ok = button(action, variant="primary", slot=self.accept)
        layout.addLayout(hbox(None, button("Cancel", variant="ghost", slot=self.reject), self.ok))
        self._validate()

    def _name_edited(self, text):
        if self._auto:
            self.project_id.setText(logic.slugify(text))
        self._validate()

    def _id_edited(self, _):
        self._auto = False
        self._validate()

    def _validate(self):
        valid = logic.valid_project_id(self.project_id.text()) and bool(self.name.text().strip())
        taken = self.project_id.text() in {
            r["id"] for r in (find_studio(self.parent()) or Studio.dummy()).projects
        }
        self.ok.setEnabled(valid and not taken)
        self.hint.setText(
            "That project ID already exists."
            if taken
            else ""
            if valid
            else "The ID starts with a letter and uses letters, digits, - or _."
        )
        self.hint.setVisible(bool(self.hint.text()))

    def values(self):
        values = {"id": self.project_id.text(), "name": self.name.text().strip()}
        if self.outline:
            values.update(
                storeys=None if self.use_bbr.isChecked() else self.storeys.value(),
                storey_height_mm=self.height.value(),
                wall_mm=self.wall.value(),
                party_lines=self.party_lines.isChecked(),
            )
        return values


class MapCanvas(QtGui.QWidget):
    outlineClicked = QtCore.Signal(int)

    def __init__(self):
        super().__init__()
        self.pixmap = None
        self.bbox = None
        self.outlines = []
        self.point = None
        self.selected = None
        self.hover = None
        self.theme = LIGHT
        self.photo = False
        self.setMouseTracking(True)
        self.setMinimumHeight(200)
        policy = QtGui.QSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_data(self, pixmap, bbox, outlines, point, selected):
        self.pixmap, self.bbox, self.outlines = pixmap, bbox, outlines
        self.point, self.selected, self.hover = point, selected, None
        self.updateGeometry()
        self.update()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        if self.pixmap and not self.pixmap.isNull() and self.pixmap.width():
            return int(width * self.pixmap.height() / self.pixmap.width())
        return width

    def sizeHint(self):
        return QtCore.QSize(360, 360)

    def image_rect(self):
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if not self.pixmap or self.pixmap.isNull():
            return rect
        ratio = self.pixmap.height() / max(1, self.pixmap.width())
        height = min(rect.height(), rect.width() * ratio)
        width = height / ratio
        return QtCore.QRectF(rect.x() + (rect.width() - width) / 2, rect.y(), width, height)

    def to_widget(self, point, rect):
        x, y = logic.world_to_pixel(self.bbox, (rect.width(), rect.height()), point)
        return QtCore.QPointF(rect.x() + x, rect.y() + y)

    def to_world(self, pos):
        rect = self.image_rect()
        return logic.pixel_to_world(
            self.bbox, (rect.width(), rect.height()), (pos.x() - rect.x(), pos.y() - rect.y())
        )

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        t = self.theme
        rect = self.image_rect()
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(rect, 10, 10)
        painter.setClipPath(clip)
        painter.fillRect(rect, QtGui.QColor(t["map_wash"]))
        if self.pixmap and not self.pixmap.isNull() and self.bbox:
            painter.drawPixmap(rect, self.pixmap, QtCore.QRectF(self.pixmap.rect()))
            accent = QtGui.QColor(LIGHT["accent"])
            order = sorted(
                range(len(self.outlines)),
                key=lambda i: (i == self.selected, i == self.hover),
            )
            for index in order:
                outline = self.outlines[index]
                ring = outline.get("ring") or []
                if len(ring) < 3:
                    continue
                polygon = QtGui.QPolygonF([self.to_widget(p, rect) for p in ring])
                selected, hovered = index == self.selected, index == self.hover
                address = outline.get("is_address_building")
                if selected:
                    painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 230), 5))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPolygon(polygon)
                    fill = QtGui.QColor(accent)
                    fill.setAlpha(130)
                    painter.setPen(QtGui.QPen(QtGui.QColor(LIGHT["ink"]), 2.2))
                    painter.setBrush(fill)
                elif address:
                    fill = QtGui.QColor(accent)
                    fill.setAlpha(90 if not hovered else 120)
                    painter.setPen(QtGui.QPen(QtGui.QColor("#0050c8"), 1.8))
                    painter.setBrush(fill)
                else:
                    # Dark ink reads on the light base map; white reads on the photo.
                    ink = "#ffffff" if self.photo else LIGHT["ink"]
                    fill = QtGui.QColor(ink)
                    fill.setAlpha(
                        (70 if hovered else 34) if self.photo else (55 if hovered else 26)
                    )
                    line = QtGui.QColor(ink)
                    line.setAlpha(240 if hovered else 175 if self.photo else 150)
                    painter.setPen(QtGui.QPen(line, 1.8 if hovered else 1.2))
                    painter.setBrush(fill)
                painter.drawPolygon(polygon)
            if self.point:
                centre = self.to_widget(self.point, rect)
                painter.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2))
                painter.setBrush(QtGui.QColor(LIGHT["accent"]))
                painter.drawEllipse(centre, 5, 5)
            self._overlays(painter, rect)
        painter.setClipping(False)
        painter.setPen(QtGui.QPen(QtGui.QColor(t["border"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 10, 10)

    def _overlays(self, painter, rect):
        font = painter.font()
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)
        pill = QtGui.QColor(255, 255, 255, 225)
        ink = QtGui.QColor(LIGHT["ink"])
        # North arrow: WMS images are grid-north up.
        north = QtCore.QRectF(rect.right() - 34, rect.top() + 10, 24, 30)
        painter.setPen(Qt.NoPen)
        painter.setBrush(pill)
        painter.drawRoundedRect(north, 7, 7)
        arrow = QtGui.QPolygonF(
            [
                QtCore.QPointF(north.center().x(), north.top() + 5),
                QtCore.QPointF(north.center().x() + 4.5, north.top() + 15),
                QtCore.QPointF(north.center().x() - 4.5, north.top() + 15),
            ]
        )
        painter.setBrush(ink)
        painter.drawPolygon(arrow)
        painter.setPen(ink)
        painter.drawText(
            QtCore.QRectF(north.left(), north.top() + 15, north.width(), 13),
            int(Qt.AlignCenter),
            "N",
        )
        metres, pixels = logic.scale_bar(self.bbox, rect.width(), target_px=rect.width() * 0.22)
        bar = QtCore.QRectF(rect.left() + 10, rect.bottom() - 30, pixels + 50, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(pill)
        painter.drawRoundedRect(bar, 6, 6)
        y = bar.center().y()
        x0, x1 = bar.left() + 8, bar.left() + 8 + pixels
        painter.setPen(QtGui.QPen(ink, 2, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(QtCore.QPointF(x0, y), QtCore.QPointF(x1, y))
        painter.drawLine(QtCore.QPointF(x0, y - 4), QtCore.QPointF(x0, y + 4))
        painter.drawLine(QtCore.QPointF(x1, y - 4), QtCore.QPointF(x1, y + 4))
        painter.drawText(
            QtCore.QRectF(x1 + 4, bar.top(), 40, bar.height()),
            int(Qt.AlignVCenter | Qt.AlignLeft),
            f"{metres} m",
        )

    def mouseMoveEvent(self, event):
        if not self.bbox:
            return
        index = logic.pick_outline(self.outlines, self.to_world(event.position()))
        if index != self.hover:
            self.hover = index
            self.setCursor(Qt.PointingHandCursor if index is not None else Qt.ArrowCursor)
            if index is not None:
                outline = self.outlines[index]
                roof = logic.roof_range(outline)
                text = "Address building" if outline.get("is_address_building") else "Building"
                if roof:
                    text += f" · roof {roof[0]:.1f}–{roof[1]:.1f} m"
                self.setToolTip(text + " · click to select")
            else:
                self.setToolTip("")
            self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def mousePressEvent(self, event):
        if self.bbox and event.button() == Qt.LeftButton:
            index = logic.pick_outline(self.outlines, self.to_world(event.position()))
            if index is not None:
                self.outlineClicked.emit(index)


class SitePage(Page):
    def __init__(self, studio):
        super().__init__(studio)
        self.search = QtGui.QLineEdit()
        self.search.setAccessibleName("Search a Danish address")
        self.search.setPlaceholderText("Search a Danish address…")
        self.search.setClearButtonEnabled(True)
        self.search.setProperty("leadingIcon", "search")
        self.search_action = self.search.addAction(QtGui.QIcon(), QtGui.QLineEdit.LeadingPosition)
        self.search.textEdited.connect(self._typed)
        self.search.returnPressed.connect(self._choose_first)
        self.search.installEventFilter(self)
        self.body.addWidget(self.search)
        self.suggestions = QtGui.QListWidget()
        self.suggestions.setProperty("suggestions", True)
        self.suggestions.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.suggestions.itemClicked.connect(self._choose)
        self.suggestions.itemActivated.connect(self._choose)
        self.suggestions.hide()
        self.body.addWidget(self.suggestions)
        self.search_status = label("", "small")
        self.search_status.hide()
        self.body.addWidget(self.search_status)
        self.debounce = QtCore.QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(350)
        self.debounce.timeout.connect(self._lookup)

        self.stack = Switcher()
        self.empty = EmptyState(
            "tab-site",
            "Find a building",
            "Search for a Danish address to see the map, the GeoDanmark building outlines and "
            "the BBR facts.",
        )
        self.loading = QtGui.QWidget()
        loading = QtGui.QVBoxLayout(self.loading)
        loading.setContentsMargins(0, 24, 0, 24)
        self.loading_spinner = Spinner(22)
        self.loading_text = label("", "muted", wrap=True)
        self.loading_text.setAlignment(Qt.AlignCenter)
        loading.addWidget(self.loading_spinner, 0, Qt.AlignHCenter)
        loading.addWidget(self.loading_text)
        loading.addStretch(1)
        self.error = QtGui.QWidget()
        error = QtGui.QVBoxLayout(self.error)
        error.setContentsMargins(0, 0, 0, 0)
        self.error_banner = Banner()
        error.addWidget(self.error_banner)
        error.addStretch(1)
        self.content = self._content()
        for widget in (self.empty, self.loading, self.error, self.content):
            self.stack.addWidget(widget)
        self.body.addWidget(self.stack)
        self.body.addStretch(1)
        self.request = 0
        self.last_dar = None

    def _content(self):
        widget = QtGui.QWidget()
        layout = QtGui.QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        header = QtGui.QVBoxLayout()
        header.setSpacing(2)
        self.address_title = label("", "title", wrap=True)
        self.address_meta = ElidedLabel("", role="small")
        header.addWidget(self.address_title)
        header.addWidget(self.address_meta)
        layout.addLayout(header)
        self.site_warnings = Banner()  # What of the site couldn't be fetched, above the map.
        layout.addWidget(self.site_warnings)
        self.layer_buttons = {}
        layers = QtGui.QHBoxLayout()
        layers.setSpacing(0)
        for index, (key, text) in enumerate((("basis", "Map"), ("ortho", "Photo"))):
            choice = button(text, small=True)
            choice.setCheckable(True)
            choice.setProperty("variant", None)
            choice.setProperty("segment", "first" if index == 0 else "last")
            choice.clicked.connect(lambda _=False, key=key: self.set_layer(key))
            layers.addWidget(choice)
            self.layer_buttons[key] = choice
        self.legend = ElidedLabel("", role="small")
        layout.addLayout(hbox(self.legend, layers, spacing=6))
        self.layer = "basis"
        self.map = MapCanvas()
        self.map.outlineClicked.connect(self.select_outline)
        layout.addWidget(self.map)
        self.selection = label("", "small", wrap=True)
        layout.addWidget(self.selection)
        self.attribution = label(logic.ATTRIBUTION, "faint", wrap=True)
        layout.addWidget(self.attribution)

        self.facts_card, facts = card(spacing=6)
        facts.addLayout(hbox(label("BBR", "heading"), None, chip("Registry", "neutral")))
        self.facts = QtGui.QGridLayout()
        self.facts.setHorizontalSpacing(12)
        self.facts.setVerticalSpacing(5)
        self.facts.setColumnStretch(1, 1)
        facts.addLayout(self.facts)
        layout.addWidget(self.facts_card)

        self.archive_card, archive = card(spacing=6)
        self.archive_mode_chip = chip("Manual", "neutral")
        archive.addLayout(hbox(label("Municipal archive", "heading"), None, self.archive_mode_chip))
        self.archive_summary = label(
            "Select a building to inspect its entrances, inventory status and municipal archive route.",
            "small",
            wrap=True,
        )
        archive.addWidget(self.archive_summary)
        self.archive_entrances = label("", "small", wrap=True)
        self.archive_entrances.hide()
        archive.addWidget(self.archive_entrances)
        self.inventory_button = button("Inventory", small=True, slot=self.check_inventory)
        self.archive_action_button = button(
            "Add downloaded PDF", "upload", small=True, slot=self.run_archive_action
        )
        self.inventory_button.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
        self.archive_action_button.setSizePolicy(
            QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed
        )
        archive.addLayout(hbox(self.inventory_button, self.archive_action_button))
        self.archive_plan_data = None
        layout.addWidget(self.archive_card)

        self.create_button = button(
            "Create project from outline", "plus", "primary", slot=self.create_project
        )
        self.create_button.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
        layout.addWidget(self.create_button)
        self.create_hint = label("", "small", wrap=True)
        self.create_hint.hide()
        layout.addWidget(self.create_hint)
        self.bind_button = button("Bind to project", "link", slot=self.bind)
        self.draw_button = button("Draw in FreeCAD", "polygon", slot=self.draw)
        self.bind_button.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
        self.draw_button.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
        layout.addLayout(hbox(self.bind_button, self.draw_button))
        self.banner = Banner()
        layout.addWidget(self.banner)
        return widget

    def eventFilter(self, obj, event):
        # QScrollArea filters its own widget's resizes: always defer to it otherwise.
        if obj is getattr(self, "search", None) and event.type() == QtCore.QEvent.KeyPress:
            if event.key() == Qt.Key_Down and self.suggestions.isVisible():
                self.suggestions.setFocus()
                self.suggestions.setCurrentRow(0)
                return True
            if event.key() == Qt.Key_Escape:
                self.suggestions.hide()
        return super().eventFilter(obj, event)

    def _typed(self, text):
        self.debounce.stop()
        if len(text.strip()) >= 3:
            self.debounce.start()
        else:
            self.studio.runner.cancel("address")
            self.suggestions.hide()
            self.search_status.hide()

    def _lookup(self):
        prefix = self.search.text().strip()
        self.request += 1
        request = self.request
        self.search_status.setText("Searching…")
        self.search_status.show()

        def done(code, out, err):
            if request != self.request:
                return
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.suggestions.hide()
                self.search_status.setText(data)
                return
            self.show_suggestions(data.get("results") or [])

        self.cli(["address", prefix, "--limit", "8"], done, key="address")

    def show_suggestions(self, results):
        self.suggestions.clear()
        for row in results:
            item = QtGui.QListWidgetItem(row.get("adgangsadressebetegnelse") or "")
            item.setData(Qt.UserRole, row)
            self.suggestions.addItem(item)
        rows = min(len(results), 8)
        self.suggestions.setFixedHeight(rows * 31 + 10)
        self.suggestions.setVisible(bool(results))
        self.search_status.setVisible(not results)
        self.search_status.setText(
            "No matching active address. DAR matches the exact start of the official name, "
            "including punctuation, e.g. “H.C.Andersens Boulevard 27”."
            if not results
            else ""
        )

    def _choose_first(self):
        if self.suggestions.isVisible() and self.suggestions.count():
            self._choose(self.suggestions.item(0))

    def _choose(self, item):
        row = item.data(Qt.UserRole) or {}
        self.suggestions.hide()
        self.search_status.hide()
        self.search.setText(row.get("adgangsadressebetegnelse") or "")
        if row.get("id_lokalId"):
            self.load_site(row["id_lokalId"], row.get("adgangsadressebetegnelse") or "")

    def load_site(self, dar_id, text=""):
        self.last_dar = (dar_id, text)
        self.loading_spinner.set_color(self.studio.theme["accent"])
        self.loading_text.setText(f"Fetching map, building outlines and BBR for {text}…")
        self.stack.setCurrentWidget(self.loading)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.error_banner.show_message(
                    "error", data, "Retry", lambda: self.load_site(dar_id, text), closable=False
                )
                self.stack.setCurrentWidget(self.error)
                return
            self.studio.set_site(data)

        self.cli(logic.site_args(dar_id), done, key="site")

    def show_site(self, site):
        if not site:
            self.stack.setCurrentWidget(self.empty)
            return
        address = site.get("address") or {}
        self.address_title.setText(address.get("text") or "Selected address")
        meta = [f"E {address.get('easting', 0):,.0f} · N {address.get('northing', 0):,.0f}"]
        meta[0] = meta[0].replace(",", " ")
        if address.get("dar_id"):
            meta.append(f"DAR {address['dar_id'][:8]}…")
        self.address_meta.setText(" · ".join(meta) + " · EPSG:25832")
        maps = site.get("maps") or {}
        if self.layer not in maps:
            self.layer = "ortho" if "ortho" in maps and "basis" not in maps else "basis"
        for key, choice in self.layer_buttons.items():
            choice.setVisible(len(maps) > 1)
            choice.setEnabled(key in maps)
            choice.setChecked(key == self.layer)
        self.map.photo = self.layer == "ortho"
        pixmap = QtGui.QPixmap(maps.get(self.layer) or "")
        point = (
            (address["easting"], address["northing"])
            if address.get("easting") is not None
            else None
        )
        self.map.theme = self.studio.theme
        self.map.set_data(
            pixmap, site.get("bbox"), site.get("outlines") or [], point, self.studio.outline
        )
        count = len(site.get("outlines") or [])
        self.legend.setText(
            f"{count} GeoDanmark outline{'s' if count != 1 else ''} · click to select"
            if count
            else "No GeoDanmark outlines here"
        )
        warnings = list(site.get("warnings") or [])
        if pixmap.isNull():
            warnings.insert(0, "The map image is missing; outlines are still shown.")
        self.site_warnings.hide()
        if warnings:
            self.site_warnings.show_message("warn", "\n".join(warnings))
        self.attribution.setText(site.get("attribution") or logic.ATTRIBUTION)
        while self.facts.count():
            item = self.facts.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        facts = logic.bbr_facts(site.get("bbr"))
        if not facts:
            self.facts.addWidget(
                label("No BBR building is registered for this address.", "muted", wrap=True),
                0,
                0,
                1,
                2,
            )
        facts += logic.unit_facts(site.get("units"))
        for row, (name, value) in enumerate(facts):
            self.facts.addWidget(label(name, "small"), row, 0)
            self.facts.addWidget(label(value, "value", wrap=True, selectable=True), row, 1)
        self.update_selection()
        self.load_archive_plan(address)
        self.stack.setCurrentWidget(self.content)

    def load_archive_plan(self, address):
        bbr_id = address.get("bbr_id")
        if not bbr_id:
            self._apply_archive_plan(None)
            return
        self.archive_summary.setText("Checking local inventory and municipal archive route…")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self._apply_archive_plan(None)
                return
            self._apply_archive_plan(data)

        self.cli(
            logic.archive_plan_args(bbr_id, address=address.get("text")),
            done,
            key="archive-plan",
        )

    def _apply_archive_plan(self, plan):
        self.archive_plan_data = plan
        summary = logic.site_archive_summary(plan)
        self.archive_mode_chip.setText(summary["access_mode"].title())
        self.archive_action_button.setText(summary["primary_action"])
        meta = [
            f"Scope: {summary['scope']}",
            f"Snapshot: {summary['snapshot']}",
            f"Count: {summary['count']}",
            f"Unmatched entrances: {summary['unmatched_entrances']}",
            f"Portal: {summary['portal']}",
        ]
        self.archive_summary.setText(" · ".join(meta))
        entrances = summary["entrances"]
        if entrances:
            lines = [
                f"{e['address']}{' (primary)' if e['is_primary'] else ''}{' [check]' if e['conflict'] else ''}"
                for e in entrances
            ]
            self.archive_entrances.setText("Entrances: " + " · ".join(lines))
            self.archive_entrances.show()
        else:
            self.archive_entrances.hide()

    def check_inventory(self):
        self.banner.show_message("loading", "Reading local regional inventory status…")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data)
                return
            banner = data.get("status_banner") or "Inventory status loaded"
            total = data.get("total_unique_buildings", 0)
            unresolved = data.get("unresolved_buildings", 0)
            level = "success" if data.get("complete") else "warn"
            self.banner.show_message(
                level, f"{banner} · {total} buildings ({unresolved} unresolved entrances)."
            )

        self.cli(logic.inventory_status_args(), done, key="inventory-status")

    def run_archive_action(self):
        action = self.archive_action_button.text()
        plan = self.archive_plan_data or {}
        address = (self.studio.site or {}).get("address") or {}
        bbr_id = address.get("bbr_id")
        if action in ("Review matches", "Add downloaded PDF"):
            self.studio.go("sources")
            return
        if not bbr_id:
            self.studio.go("sources")
            return
        self.banner.show_message("loading", "Opening verified municipal archive route…")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data)
                return
            self.banner.show_message("info", data.get("instructions") or "Archive route prepared.")

        self.cli(
            logic.archive_open_args(
                bbr_id,
                municipality=plan.get("municipality"),
                address=address.get("text"),
            ),
            done,
            key="archive-open",
        )

    def set_layer(self, key):
        self.layer = key
        if self.studio.site:
            self.show_site(self.studio.site)

    def select_outline(self, index):
        self.studio.outline = index
        self.map.selected = index
        self.map.update()
        self.update_selection()
        self.studio.outline_changed()

    def update_selection(self):
        site = self.studio.site or {}
        outlines = site.get("outlines") or []
        index = self.studio.outline
        project = self.studio.project
        if index is None or index >= len(outlines):
            self.selection.setText(
                "GeoDanmark has no outline for this address building. Click a building to select it."
                if outlines
                else "No GeoDanmark building outlines within this map."
            )
            self.create_button.setEnabled(False)
            self.draw_button.setEnabled(False)
        else:
            outline = outlines[index]
            parts = [
                "Address building"
                if outline.get("is_address_building")
                else "Neighbouring building"
            ]
            parts.append(f"{logic.ring_area(outline.get('ring')):.0f} m² footprint")
            roof = logic.roof_range(outline)
            if roof:
                parts.append(f"roof {roof[0]:.1f}–{roof[1]:.1f} m")
            self.selection.setText(" · ".join(parts) + ". Click another building to switch.")
            address_index = logic.address_outline(outlines)
            self.create_button.setEnabled(address_index is not None)
            self.draw_button.setEnabled(True)
        address_index = logic.address_outline(outlines)
        if address_index is not None and index != address_index:
            self.create_hint.setText(
                "New projects use the address building's outline. Draw the selected one in "
                "FreeCAD instead."
            )
            self.create_hint.show()
        elif address_index is None and outlines:
            self.create_hint.setText("A project needs the address building's outline.")
            self.create_hint.show()
        else:
            self.create_hint.hide()
        dar_id = (site.get("address") or {}).get("dar_id")
        bound = bool(project and dar_id and (project.get("site") or {}).get("dar_id") == dar_id)
        self.bind_button.setEnabled(bool(project and dar_id and not bound))
        self.bind_button.setToolTip(
            f"{project['id']} is already bound to this address"
            if bound
            else f"Bind this address to {project['id']}"
            if project
            else "Open a project first"
        )

    def create_project(self):
        site = self.studio.site or {}
        address = site.get("address") or {}
        storeys = (site.get("bbr") or {}).get("storeys")
        name = (address.get("text") or "").split(",")[0]
        dialog = ProjectDialog(
            self.studio,
            "Create project from outline",
            "Create project",
            name=name,
            storeys=storeys if isinstance(storeys, int) and storeys > 0 else None,
            outline=True,
        )
        if dialog.exec_() == QtGui.QDialog.Accepted:
            self.create_from_outline(dialog.values())

    def create_from_outline(self, values):
        address = (self.studio.site or {}).get("address") or {}
        args = logic.outline_project_args(
            address["dar_id"],
            values["id"],
            values["name"],
            values["storeys"],
            values["storey_height_mm"],
            values["wall_mm"],
            values.get("party_lines", False),
        )
        self.banner.show_message("loading", f"Creating {values['id']} from the outline…")
        self.create_button.setEnabled(False)

        def done(code, out, err):
            self.update_selection()
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data)
                return
            party = ""
            if values.get("party_lines"):
                placed = (data.get("bbr_units") or {}).get("party_walls_placed", 0)
                left_out = (data.get("bbr_units") or {}).get("party_lines_left_out") or []
                party = f" {placed} provisional party walls" + (
                    f"; none on some floors: {left_out[0]['reason']}." if left_out else "."
                )
            self.banner.show_message(
                "success",
                f"Created {data.get('project_id')} with {data.get('storeys')} storeys and "
                f"{data.get('walls')} walls.{party} All geometry is estimated.",
                "Open project",
                lambda: self.studio.go("project"),
            )
            self.studio.refresh_projects(select=data.get("project_id"))

        self.cli(args, done, key="outline-project")

    def bind(self):
        project = self.studio.project
        address = (self.studio.site or {}).get("address") or {}
        if not project or not address.get("dar_id"):
            return
        answer = QtGui.QMessageBox.question(
            self.studio,
            "Bind address",
            f"Bind {address.get('text')} to {project['id']}?\n\nThis records the address and its "
            f"DAR/BBR/parcel IDs and creates revision {project['revision'] + 1}."
            + bind_warning(project.get("site") or {}, address),
        )
        if answer == QtGui.QMessageBox.Yes:
            self.bind_now()

    def bind_now(self):
        project = self.studio.project
        address = (self.studio.site or {}).get("address") or {}
        self.banner.show_message("loading", "Binding the address…")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data)
                return
            revision = (data.get("project") or {}).get("revision")
            self.banner.show_message("success", f"Bound to {project['id']} (revision {revision}).")
            self.studio.refresh_projects(select=project["id"])

        self.cli(
            logic.bind_address_args(project["id"], address["dar_id"], project["revision"]),
            done,
            key="bind",
        )

    def draw(self):
        site = self.studio.site or {}
        outlines = site.get("outlines") or []
        if self.studio.outline is None or self.studio.outline >= len(outlines):
            return
        outline = outlines[self.studio.outline]
        project_site = (self.studio.project or {}).get("site") or None
        try:
            points, origin = logic.outline_local_mm(outline["ring"], project_site)
            name = draw_outline(points, outline, origin)
        except Exception as exc:
            self.banner.show_message("error", f"Could not draw the outline: {exc}")
            return
        where = (
            f"in {self.studio.project['id']}'s local coordinates"
            if origin["kind"] == "project"
            else f"relative to its south-west corner (E {origin['easting']:.2f}, "
            f"N {origin['northing']:.2f})"
        )
        self.banner.show_message("success", f"Drew {name} {where}.")


def bind_warning(site, address):
    """Binding keeps an existing georeference; a project without one takes the address point."""
    if site.get("origin_easting_m") is not None:
        return (
            "\n\nThe project's georeference is kept, so its geometry stays where it is on the map."
        )
    if address.get("easting") is None:
        return ""
    return "\n\nThe project has no georeference yet: the address point becomes its site origin."


def draw_outline(points, outline, origin):
    """A closed Part polyline in the active document; returns the object's label."""
    import FreeCAD as App
    import FreeCADGui as Gui
    import Part

    doc = App.ActiveDocument or App.newDocument("Site")
    shape = Part.makePolygon([App.Vector(x, y, 0) for x, y in points])
    obj = doc.addObject("Part::Feature", "GeoDanmarkOutline")
    obj.Shape = shape
    obj.Label = "GeoDanmark outline " + str(outline.get("id") or "")[:8]
    obj.Label2 = "GeoDanmark roof outline (not the wall line); " + (
        "project local mm"
        if origin["kind"] == "project"
        else f"mm from E {origin['easting']:.3f} N {origin['northing']:.3f} EPSG:25832"
    )
    doc.recompute()
    if obj.ViewObject:
        obj.ViewObject.LineColor = (0.59, 0.74, 0.11)
        obj.ViewObject.LineWidth = 3.0
        obj.ViewObject.PointColor = (0.06, 0.24, 0.18)
        obj.ViewObject.PointSize = 5.0
    if Gui.ActiveDocument and Gui.ActiveDocument.ActiveView:
        Gui.ActiveDocument.ActiveView.viewTop()
        Gui.ActiveDocument.ActiveView.fitAll()
    return obj.Label


class PhotoTile(QtGui.QWidget):
    """An image painted with cover-fit and rounded corners, plus overlay badges."""

    clicked = QtCore.Signal()

    def __init__(self, ratio=0.75, radius=9, cover=True):
        super().__init__()
        self.pixmap = None
        self.ratio = ratio
        self.radius = radius
        self.cover = cover
        self.state = "empty"
        self.message = ""
        self.direction = None
        self.badge = ""
        self.theme = LIGHT
        self.spinner = Spinner(20, self)
        self.spinner.hide()
        policy = QtGui.QSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumHeight(90)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return int(width * self.ratio)

    def sizeHint(self):
        return QtCore.QSize(180, int(180 * self.ratio))

    def set_state(self, state, pixmap=None, message=""):
        self.state, self.message = state, message
        if pixmap is not None:
            self.pixmap = pixmap
        self.spinner.set_color(self.theme["accent"])
        self.spinner.setVisible(state == "loading")
        self.setCursor(Qt.PointingHandCursor if state == "ready" else Qt.ArrowCursor)
        # Reachable with Tab once there is something to open (or retry).
        self.setFocusPolicy(Qt.StrongFocus if state in ("ready", "error") else Qt.NoFocus)
        self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def resizeEvent(self, event):
        self.spinner.move(
            (self.width() - self.spinner.width()) // 2, (self.height() - self.spinner.height()) // 2
        )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        rect = QtCore.QRectF(self.rect())
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)
        painter.setClipPath(path)
        painter.fillRect(rect, QtGui.QColor(self.theme["sunken"]))
        if self.state == "ready" and self.pixmap and not self.pixmap.isNull():
            source = QtCore.QRectF(self.pixmap.rect())
            if self.cover:
                scale = max(rect.width() / source.width(), rect.height() / source.height())
                width, height = rect.width() / scale, rect.height() / scale
                source = QtCore.QRectF(
                    source.center().x() - width / 2, source.center().y() - height / 2, width, height
                )
                painter.drawPixmap(rect, self.pixmap, source)
            else:
                scale = min(rect.width() / source.width(), rect.height() / source.height())
                target = QtCore.QRectF(0, 0, source.width() * scale, source.height() * scale)
                target.moveCenter(rect.center())
                painter.drawPixmap(target, self.pixmap, source)
        elif self.state in ("error", "empty") and self.message:
            painter.setPen(QtGui.QColor(self.theme["muted"]))
            font = painter.font()
            font.setPixelSize(11)
            painter.setFont(font)
            painter.drawText(
                rect.adjusted(10, 10, -10, -10),
                int(Qt.AlignCenter) | int(Qt.TextWordWrap),
                self.message,
            )
        if self.direction:
            self._badge(painter, rect)
        if self.hasFocus():
            painter.setClipping(False)
            painter.setPen(QtGui.QPen(QtGui.QColor(self.theme["accent"]), 2.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(
                rect.adjusted(1.25, 1.25, -1.25, -1.25), self.radius, self.radius
            )

    def _badge(self, painter, rect):
        font = painter.font()
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)
        text = DIRECTION_LABELS.get(self.direction, self.direction)
        width = painter.fontMetrics().horizontalAdvance(text) + 28
        pill = QtCore.QRectF(rect.left() + 8, rect.top() + 8, width, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QtGui.QColor(15, 42, 31, 200))
        painter.drawRoundedRect(pill, 10, 10)
        centre = QtCore.QPointF(pill.left() + 11, pill.center().y())
        painter.setBrush(QtGui.QColor(LIGHT["accent"]))
        if self.direction in DIRECTION_ANGLE:
            painter.save()
            painter.translate(centre)
            painter.rotate(DIRECTION_ANGLE[self.direction])
            painter.drawPolygon(
                QtGui.QPolygonF(
                    [QtCore.QPointF(0, -5.5), QtCore.QPointF(4, 4.5), QtCore.QPointF(-4, 4.5)]
                )
            )
            painter.restore()
        else:
            painter.drawEllipse(centre, 3.5, 3.5)
        painter.setPen(QtGui.QColor("#ffffff"))
        painter.drawText(
            QtCore.QRectF(pill.left() + 20, pill.top(), width - 22, pill.height()),
            int(Qt.AlignVCenter | Qt.AlignLeft),
            text,
        )
        if self.badge:
            bw = painter.fontMetrics().horizontalAdvance(self.badge) + 14
            right = QtCore.QRectF(rect.right() - bw - 8, rect.top() + 8, bw, 20)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor(15, 42, 31, 200))
            painter.drawRoundedRect(right, 10, 10)
            painter.setPen(QtGui.QColor("#ffffff"))
            painter.drawText(right, int(Qt.AlignCenter), self.badge)


class PhotoCard(QtGui.QFrame):
    def __init__(self, page, group):
        super().__init__()
        self.page = page
        self.group = group
        self.setProperty("card", "true")
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 8)
        layout.setSpacing(6)
        self.tile = PhotoTile()
        self.tile.direction = group["direction"]
        self.tile.clicked.connect(self.open)
        layout.addWidget(self.tile)
        photo = group["photos"][0]
        self.caption = ElidedLabel("", role="small")
        self.retry = button("Retry", variant="ghost", small=True, slot=self.load)
        self.retry.hide()
        layout.addLayout(hbox(self.caption, self.retry, margins=(4, 0, 2, 0)))
        self.photo = photo
        self.update_caption()

    def update_caption(self):
        photo = self.photo
        when = logic.format_date(photo.get("datetime"))
        gsd = photo.get("gsd")
        extra = f" · {gsd * 100:.1f} cm".replace(".0 cm", " cm") if gsd else ""
        count = logic.photo_years(self.group["photos"])
        more = f" · {count} years" if count > 1 else ""
        self.caption.setText(f"{when}{extra}{more}")
        self.tile.badge = logic.photo_year(photo)
        direction = DIRECTION_LABELS.get(self.group["direction"], self.group["direction"])
        self.tile.setAccessibleName(f"{direction} Skråfoto, {when}; press Enter to open")

    def load(self):
        self.retry.hide()
        self.tile.theme = self.page.studio.theme
        self.tile.set_state("loading")
        self.page.request_view(self.photo, self._loaded)

    def _loaded(self, ok, data):
        if not ok:
            self.tile.set_state("error", message=data)
            self.retry.show()
            return
        pixmap = QtGui.QPixmap(data["image"])
        if pixmap.isNull():
            self.tile.set_state("error", message="The photo could not be decoded.")
            self.retry.show()
            return
        self.tile.set_state("ready", pixmap)

    def open(self):
        if self.tile.state == "ready":
            PhotoDialog(self.page, self.group, self.photo).show()
        elif self.tile.state == "error":
            self.load()


class PhotoDialog(QtGui.QDialog):
    def __init__(self, page, group, photo):
        super().__init__(page.studio)
        self.page, self.group, self.photo = page, group, photo
        self.setObjectName("TetragonStudioDialog")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setStyleSheet(stylesheet(page.studio.theme))
        self.setWindowTitle(f"Skråfoto · {DIRECTION_LABELS.get(group['direction'], '')}")
        self.resize(920, 760)
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.title = label("", "title")
        self.years = QtGui.QHBoxLayout()
        self.years.setSpacing(0)
        self.year_buttons = []
        labels = logic.photo_labels(group["photos"])
        for index, item in enumerate(group["photos"]):
            year = button(labels[index], small=True)
            year.setCheckable(True)
            year.setProperty(
                "segment",
                "first"
                if index == 0
                else "last"
                if index == len(group["photos"]) - 1
                else "middle",
            )
            if len(group["photos"]) == 1:
                year.setProperty("segment", "first")
                year.setStyleSheet("border-radius: 7px;")
            year.clicked.connect(lambda _=False, item=item: self.show_photo(item))
            self.years.addWidget(year)
            self.year_buttons.append((item, year))
        layout.addLayout(hbox(self.title, None, self.years))
        self.tile = PhotoTile(ratio=0.7, radius=10, cover=False)
        self.tile.theme = page.studio.theme
        self.tile.direction = group["direction"]
        layout.addWidget(self.tile, 1)
        self.meta = label("", "small", wrap=True)
        layout.addWidget(self.meta)
        layout.addWidget(label(logic.ATTRIBUTION, "faint", wrap=True))
        self.banner = Banner()
        layout.addWidget(self.banner)
        self.add_button = button("Add to sources", "plus", "primary", slot=self.add)
        self.open_button = button("Open image", "external", slot=self.open_image)
        layout.addLayout(
            hbox(
                self.open_button,
                None,
                button("Close", variant="ghost", slot=self.close),
                self.add_button,
            )
        )
        page.studio.paint_icons(self)
        self.data = None
        self.show_photo(photo)

    def show_photo(self, photo):
        self.photo = photo
        for item, year in self.year_buttons:
            year.setChecked(item is photo)
        when = str(photo.get("datetime") or "")[:16].replace("T", " ")
        self.title.setText(
            f"{DIRECTION_LABELS.get(self.group['direction'], '')} · {logic.photo_year(photo)}"
        )
        self.tile.badge = ""
        self.tile.set_state("loading")
        self.meta.setText(f"Captured {when} UTC · {photo.get('item_id')}")
        self.add_button.setEnabled(False)
        self.open_button.setEnabled(False)

        def loaded(ok, data):
            if self.photo is not photo:
                return
            if not ok:
                self.tile.set_state("error", message=data)
                return
            self.data = data
            self.tile.set_state("ready", QtGui.QPixmap(data["image"]))
            window = data.get("window_px")
            details = [f"Captured {when} UTC", photo.get("item_id")]
            if window:
                details.append(f"window {window[2] - window[0]}×{window[3] - window[1]} px")
            if data.get("overview") is not None:
                details.append(f"overview {data['overview']}")
            details.append(data.get("note") or logic.SKRAAFOTO_NOTE)
            self.meta.setText(" · ".join(str(d) for d in details if d))
            self.add_button.setEnabled(bool(self.page.studio.project))
            self.add_button.setToolTip(
                "" if self.page.studio.project else "Open a project to add sources"
            )
            self.open_button.setEnabled(True)

        self.page.request_view(photo, loaded)

    def open_image(self):
        if self.data:
            open_path(self.data["image"])

    def add(self):
        project = self.page.studio.project
        if not project or not self.data:
            return
        self.banner.show_message("loading", "Adding the photo to the project's sources…")

        def done(ok, message):
            self.banner.show_message("success" if ok else "error", message)

        self.page.studio.add_sources([(self.data["image"], "image")], done)


class SkraafotoPage(Page):
    def __init__(self, studio):
        super().__init__(studio)
        self.title = label("Skråfoto", "title")
        self.subtitle = ElidedLabel("", role="small")
        self.reload_button = button(
            icon="refresh", variant="ghost", tip="Reload photos", slot=self.reload
        )
        self.body.addLayout(hbox(self.title, None, self.reload_button))
        self.body.addWidget(self.subtitle)
        self.grid_widget = QtGui.QWidget()
        self.grid = QtGui.QGridLayout(self.grid_widget)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        self.body.addWidget(self.grid_widget)
        self.empty = EmptyState(
            "tab-skraafoto",
            "No building selected",
            "Choose an address on the Site tab to see oblique aerial photos of the building "
            "from every direction.",
            "Go to Site",
            lambda: studio.go("site"),
        )
        self.body.addWidget(self.empty)
        self.none = EmptyState(
            "tab-skraafoto",
            "No photos here",
            "The Skråfoto catalogue has no photos covering this building.",
        )
        self.none.hide()
        self.body.addWidget(self.none)
        self.body.addStretch(1)
        footer = QtGui.QFrame()
        footer.setProperty("card", "sunken")
        footer_layout = QtGui.QHBoxLayout(footer)
        footer_layout.setContentsMargins(10, 8, 10, 8)
        footer_layout.setSpacing(8)
        footer_layout.addWidget(icon_label("info", "muted", 14), 0, Qt.AlignTop)
        footer_layout.addWidget(
            label(
                f"{logic.SKRAAFOTO_NOTE}: photos are centred on the selected building with the "
                f"camera model. Skråfoto © SDFI. {logic.ATTRIBUTION}.",
                "small",
                wrap=True,
            ),
            1,
        )
        self.body.addWidget(footer)
        self.cards = []
        self.queue = []
        self.active = 0
        self.cache = {}
        self.waiting = {}
        self.stale = True
        self.grid_widget.hide()

    def target(self):
        site = self.studio.site or {}
        outlines = site.get("outlines") or []
        index = self.studio.outline
        address = site.get("address") or {}
        if index is not None and index < len(outlines):
            ring = logic._open_ring(outlines[index]["ring"])
            easting = sum(p[0] for p in ring) / len(ring)
            northing = sum(p[1] for p in ring) / len(ring)
            roof = logic.roof_range(outlines[index])
            return round(easting, 1), round(northing, 1), roof[1] if roof else None
        if address.get("easting") is not None:
            return round(address["easting"], 1), round(address["northing"], 1), None
        return None

    def site_changed(self):
        self.stale = True
        self.cache.clear()
        if self.isVisible() or self.studio.site:
            self.populate()

    def shown(self):
        if self.stale:
            self.populate()

    def reload(self):
        self.cache.clear()
        self.populate()

    def populate(self):
        self.stale = False
        for widget in self.cards:
            widget.deleteLater()
        self.cards = []
        site = self.studio.site
        address = (site or {}).get("address") or {}
        self.subtitle.setText(
            f"{address.get('text', '')} · newest photo per direction" if site else ""
        )
        groups = logic.photo_directions((site or {}).get("skraafoto"))
        self.empty.setVisible(not site)
        self.none.setVisible(bool(site) and not groups)
        self.grid_widget.setVisible(bool(groups))
        self.reload_button.setEnabled(bool(groups))
        for index, group in enumerate(groups):
            widget = PhotoCard(self, group)
            self.grid.addWidget(widget, index // 2, index % 2)
            self.cards.append(widget)
            widget.load()

    def request_view(self, photo, callback):
        target = self.target()
        if target is None:
            callback(False, "Select a building on the Site tab first.")
            return
        key = (photo.get("collection"), photo.get("item_id"), target)
        if key in self.cache:
            callback(True, self.cache[key])
            return
        if key in self.waiting:
            self.waiting[key].append(callback)
            return
        self.waiting[key] = [callback]
        self.queue.append((key, photo, target))
        self._pump()

    def _pump(self):
        # COG reads are network-heavy: at most two at a time.
        while self.queue and self.active < 2:
            key, photo, target = self.queue.pop(0)
            self.active += 1
            try:
                args = logic.skraafoto_view_args(
                    photo.get("collection"), photo.get("item_id"), target[0], target[1], target[2]
                )
            except ValueError as exc:
                self._finish(key, False, str(exc))
                continue

            def done(code, out, err, key=key):
                ok, data = logic.parse_cli_result(code, out, err)
                if ok and not isinstance(data, dict):
                    ok, data = False, "Unexpected Skråfoto response."
                self._finish(key, ok, data)

            self.cli(args, done)

    def _finish(self, key, ok, data):
        self.active = max(0, self.active - 1)
        if ok:
            self.cache[key] = data
        for callback in self.waiting.pop(key, []):
            try:
                callback(ok, data)
            except RuntimeError:
                pass  # The card was replaced while its photo loaded.
        self._pump()


class ThumbnailLoader(QtCore.QObject):
    loaded = QtCore.Signal(str, QtGui.QImage)

    class Job(QtCore.QRunnable):
        def __init__(self, loader, path, size):
            super().__init__()
            self.loader, self.path, self.size = loader, path, size

        def run(self):
            reader = QtGui.QImageReader(self.path)
            reader.setAutoTransform(True)
            original = reader.size()
            if original.isValid() and original.width() > 0:
                scale = self.size * 2 / max(original.width(), original.height())
                if scale < 1:
                    reader.setScaledSize(original * scale)
            image = reader.read()
            try:
                self.loader.loaded.emit(self.path, image)
            except RuntimeError:
                pass

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QtCore.QThreadPool(self)
        self.pool.setMaxThreadCount(2)

    def request(self, path, size=52):
        self.pool.start(self.Job(self, str(path), size))


class ReferenceRow(QtGui.QFrame):
    def __init__(self, page, reference, path):
        super().__init__()
        self.page, self.reference, self.path = page, reference, path
        self.setProperty("row", "reference")
        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(10)
        self.thumb = QtGui.QLabel()
        self.thumb.setFixedSize(52, 52)
        self.thumb.setAlignment(Qt.AlignCenter)
        suffix = Path(reference.get("relative_path", "")).suffix.lower()
        kind = reference.get("kind")
        icon = "pdf" if suffix == ".pdf" else "image" if suffix in logic.IMAGE_SUFFIXES else "link"
        self.thumb.setProperty("iconName", icon)
        self.thumb.setProperty("iconRole", "muted")
        self.thumb.setProperty("iconSize", 22)
        self.thumb.setProperty("thumb", True)
        layout.addWidget(self.thumb, 0, Qt.AlignTop)
        text = QtGui.QVBoxLayout()
        text.setSpacing(2)
        self.name = ElidedLabel(
            reference.get("name") or reference.get("id"), Qt.ElideMiddle, "value"
        )
        text.addWidget(self.name)
        kinds = {"plan": "Plan", "image": "Image", "api": "Registry", "survey": "Survey"}
        meta = QtGui.QHBoxLayout()
        meta.setSpacing(6)
        meta.addWidget(
            chip(kinds.get(kind, str(kind).title()), "ok" if kind == "plan" else "neutral")
        )
        sha = label(logic.short_hash(reference.get("sha256")), "mono", selectable=True)
        sha.setToolTip("SHA-256 " + str(reference.get("sha256")))
        meta.addWidget(sha)
        meta.addWidget(label(str(reference.get("captured_at") or "")[:10], "faint"))
        meta.addStretch(1)
        text.addLayout(meta)
        note = reference.get("note") or ""
        if note:
            self.note = label(note, "small", wrap=True, selectable=True)
            self.note.setMaximumHeight(self.note.fontMetrics().lineSpacing() * 3 + 2)
            text.addWidget(self.note)
        layout.addLayout(text, 1)
        actions = QtGui.QVBoxLayout()
        actions.setSpacing(2)
        self.open_button = button(icon="external", variant="ghost", small=True, tip="Open file")
        self.open_button.clicked.connect(lambda: open_path(self.path))
        self.open_button.setEnabled(bool(path))
        copy = button(icon="copy", variant="ghost", small=True, tip="Copy SHA-256")
        copy.clicked.connect(
            lambda: QtGui.QApplication.clipboard().setText(str(reference.get("sha256")))
        )
        actions.addWidget(self.open_button)
        actions.addWidget(copy)
        actions.addStretch(1)
        layout.addLayout(actions)
        if path and Path(path).suffix.lower() in logic.IMAGE_SUFFIXES - {".heic"}:
            page.thumbnails.request(path)

    def set_thumbnail(self, image):
        if image.isNull():
            return
        pixmap = QtGui.QPixmap.fromImage(image)
        side = min(pixmap.width(), pixmap.height())
        square = pixmap.copy(
            (pixmap.width() - side) // 2, (pixmap.height() - side) // 2, side, side
        ).scaled(104, 104, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        rounded = QtGui.QPixmap(104, 104)
        rounded.fill(Qt.transparent)
        painter = QtGui.QPainter(rounded)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        path = QtGui.QPainterPath()
        path.addRoundedRect(QtCore.QRectF(0, 0, 104, 104), 14, 14)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, square)
        painter.end()
        rounded.setDevicePixelRatio(2)
        self.thumb.setProperty("iconName", None)
        self.thumb.setPixmap(rounded)


class FilArkivDialog(QtGui.QDialog):
    """Keep municipal authentication and document selection in the system browser."""

    def __init__(self, studio):
        super().__init__(studio)
        self.setWindowTitle("Import a FilArkiv case")
        self.setMinimumWidth(420)
        self.files = []
        self.note = ""
        project = studio.project
        address = (project.get("site") or {}).get("address") or ""
        layout = QtGui.QVBoxLayout(self)
        layout.addWidget(label("Project " + project["id"], "heading"))
        if address:
            field = QtGui.QLineEdit(address)
            field.setReadOnly(True)
            layout.addWidget(field)
            layout.addWidget(
                button("Copy address", slot=lambda: QtGui.QApplication.clipboard().setText(address))
            )
        self.city = QtGui.QComboBox()
        self.city.addItem("Select municipality")
        self.city.addItems(list(logic.FILARKIV_PORTALS))
        layout.addWidget(self.city)
        self.launch = button("Open FilArkiv in browser", slot=self.open_portal)
        layout.addWidget(self.launch)
        layout.addWidget(
            label(
                "Sign in with MitID in your browser. Verify the property and download the "
                "plan PDFs for a single case. Only choose files you may keep in this project.",
                "small",
                wrap=True,
            )
        )
        self.number = QtGui.QLineEdit()
        self.number.setPlaceholderText("Case number (sagsnummer)")
        layout.addWidget(self.number)
        self.pick = button("Choose downloaded PDFs…", slot=self.choose)
        layout.addWidget(self.pick)
        self.names = QtGui.QListWidget()
        self.names.setMaximumHeight(135)
        layout.addWidget(self.names)
        layout.addWidget(
            label("Existing copies keep their original source notes.", "small", wrap=True)
        )
        self.confirm = button("Import plans", variant="primary", slot=self.review)
        layout.addLayout(hbox(None, button("Cancel", slot=self.reject), self.confirm))
        self.city.currentIndexChanged.connect(self.reset_case)
        self.number.textChanged.connect(self.clear_files)
        self.reset_case()

    def reset_case(self, *_):
        self.launch.setEnabled(self.city.currentIndex() > 0)
        self.number.clear()
        self.clear_files()

    def clear_files(self, *_):
        self.files = []
        self.names.clear()
        self.confirm.setEnabled(False)
        self.pick.setEnabled(self.city.currentIndex() > 0 and bool(self.number.text().strip()))

    def open_portal(self):
        url = logic.FILARKIV_PORTALS[self.city.currentText()]
        if not QtGui.QDesktopServices.openUrl(QtCore.QUrl(url)):
            QtGui.QMessageBox.warning(self, "FilArkiv", "Open this address in your browser: " + url)

    def choose(self):
        paths, _ = QtGui.QFileDialog.getOpenFileNames(
            self, "Plans from one case", str(Path.home() / "Downloads"), "PDF plans (*.pdf *.PDF)"
        )
        if not paths:
            return
        self.clear_files()
        try:
            self.note = logic.filarkiv_note(self.city.currentText(), self.number.text())
            self.files = logic.case_files(paths)
        except (ValueError, OSError) as exc:
            QtGui.QMessageBox.warning(self, "FilArkiv", str(exc))
            return
        for path, _ in self.files:
            self.names.addItem(path)
        self.confirm.setEnabled(True)

    def review(self):
        if self.files:
            self.accept()


class CloudStorageDialog(QtGui.QDialog):
    """Browse, import from, publish to, and configure Dropbox, Google Drive, S3 and Nextcloud."""

    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.setWindowTitle("Cloud storage · Dropbox, Google Drive, S3, Nextcloud")
        self.setMinimumWidth(560)
        self.setMinimumHeight(460)
        self.remotes = []
        self.current_path = ""
        self.entries = []
        self.next_cursor = None
        self.imported_count = 0

        layout = QtGui.QVBoxLayout(self)
        project = studio.project
        heading = f"Cloud storage · Project {project['id']}" if project else "Cloud storage"
        layout.addWidget(label(heading, "heading"))

        self.tabs = QtGui.QTabWidget()
        layout.addWidget(self.tabs, 1)

        # ---- Tab 1: Browse & Import ----
        browse_tab = QtGui.QWidget()
        bl = QtGui.QVBoxLayout(browse_tab)
        top = QtGui.QHBoxLayout()
        self.remote_combo = QtGui.QComboBox()
        self.refresh_btn = button("Refresh", small=True, slot=self.browse_current)
        self.up_btn = button("Up", small=True, slot=self.go_up)
        top.addWidget(label("Remote", "small"))
        top.addWidget(self.remote_combo, 1)
        top.addWidget(self.up_btn)
        top.addWidget(self.refresh_btn)
        bl.addLayout(top)

        self.path_label = label("/", "small")
        bl.addWidget(self.path_label)

        self.file_list = QtGui.QListWidget()
        self.file_list.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        self.file_list.itemDoubleClicked.connect(self._open_item)
        self.file_list.currentRowChanged.connect(self._selection_changed)
        bl.addWidget(self.file_list, 1)

        self.browse_status = label("", "small", wrap=True)
        bl.addWidget(self.browse_status)

        self.import_btn = button(
            "Import selected into project", variant="primary", slot=self.pull_selected
        )
        self.import_btn.setEnabled(False)
        self.more_btn = button("Show more", small=True, slot=self.show_more)
        self.more_btn.setVisible(False)
        bl.addLayout(hbox(self.more_btn, None, self.import_btn))
        self.tabs.addTab(browse_tab, "Browse & Import")

        # ---- Tab 2: Publish Project / Package ----
        pub_tab = QtGui.QWidget()
        pl = QtGui.QVBoxLayout(pub_tab)
        self.pub_remote = QtGui.QComboBox()
        self.pub_include = QtGui.QComboBox()
        self.pub_include.addItem("Proposal package (.zip)", "package")
        self.pub_include.addItem("Project model (.tetragon)", "project")
        self.pub_include.addItem("Latest build exports", "latest-build")
        self.pub_prefix = QtGui.QLineEdit()
        self.pub_prefix.setPlaceholderText(
            f"Destination folder (default: {project['id']})" if project else "Destination folder"
        )
        pl.addWidget(label("Target remote", "small"))
        pl.addWidget(self.pub_remote)
        pl.addWidget(label("What to publish", "small"))
        pl.addWidget(self.pub_include)
        pl.addWidget(label("Remote folder / prefix", "small"))
        pl.addWidget(self.pub_prefix)
        self.pub_status = label(
            "Uploads are hashed with SHA-256 and never include credentials.", "small", wrap=True
        )
        pl.addWidget(self.pub_status)
        self.push_btn = button("Publish to cloud", variant="primary", slot=self.push_project)
        self.push_btn.setEnabled(bool(project))
        pl.addLayout(hbox(None, self.push_btn))
        pl.addStretch(1)
        self.tabs.addTab(pub_tab, "Publish")

        # ---- Tab 3: Remotes & Setup ----
        setup_tab = QtGui.QWidget()
        sl = QtGui.QVBoxLayout(setup_tab)
        self.remotes_list = QtGui.QListWidget()
        self.remotes_list.setMaximumHeight(110)
        sl.addWidget(self.remotes_list)
        rem_actions = QtGui.QHBoxLayout()
        self.test_btn = button("Test selected", small=True, slot=self.test_selected_remote)
        self.remove_btn = button("Remove selected", small=True, slot=self.remove_selected_remote)
        rem_actions.addWidget(self.test_btn)
        rem_actions.addWidget(self.remove_btn)
        rem_actions.addStretch(1)
        sl.addLayout(rem_actions)

        form = QtGui.QFormLayout()
        self.add_name = QtGui.QLineEdit()
        self.add_name.setPlaceholderText("e.g. studio-dropbox, client-gdrive, r2-archive, nc")
        self.add_provider = QtGui.QComboBox()
        for pid in logic.CLOUD_PROVIDERS:
            self.add_provider.addItem(logic.CLOUD_PROVIDER_LABELS[pid], pid)
        self.add_target = QtGui.QLineEdit()
        self.add_region_or_root = QtGui.QLineEdit()
        self.add_endpoint = QtGui.QLineEdit()
        self.add_secret_a = QtGui.QLineEdit()
        self.add_secret_a.setEchoMode(QtGui.QLineEdit.Password)
        self.add_secret_b = QtGui.QLineEdit()
        self.add_secret_b.setEchoMode(QtGui.QLineEdit.Password)

        form.addRow("Remote name", self.add_name)
        form.addRow("Provider", self.add_provider)
        self.lbl_target = QtGui.QLabel("Root path")
        self.lbl_extra = QtGui.QLabel("Extra")
        self.lbl_endpoint = QtGui.QLabel("Endpoint URL")
        self.lbl_sec_a = QtGui.QLabel("Access token")
        self.lbl_sec_b = QtGui.QLabel("Secret / password")
        form.addRow(self.lbl_target, self.add_target)
        form.addRow(self.lbl_extra, self.add_region_or_root)
        form.addRow(self.lbl_endpoint, self.add_endpoint)
        form.addRow(self.lbl_sec_a, self.add_secret_a)
        form.addRow(self.lbl_sec_b, self.add_secret_b)
        sl.addLayout(form)

        self.setup_status = label(
            "Credentials are stored privately outside projects (~/.config/tetragon/cloud/, mode 0600).",
            "small",
            wrap=True,
        )
        sl.addWidget(self.setup_status)
        self.save_remote_btn = button("Save remote", variant="primary", slot=self.save_remote)
        sl.addLayout(hbox(None, self.save_remote_btn))
        self.tabs.addTab(setup_tab, "Remotes & Setup")

        layout.addLayout(hbox(None, button("Close", slot=self.accept)))

        self.remote_combo.currentIndexChanged.connect(self._remote_changed)
        self.add_provider.currentIndexChanged.connect(self._update_provider_fields)
        self._update_provider_fields()
        self.load_remotes()

    def _run(self, args, callback, key="cloud"):
        self.studio.cli(args, callback, key=key)

    def _update_provider_fields(self, *_):
        pid = self.add_provider.currentData()
        self.add_target.clear()
        self.add_region_or_root.clear()
        self.add_endpoint.clear()
        self.add_secret_a.clear()
        self.add_secret_b.clear()
        if pid == "dropbox":
            self.lbl_target.setText("Root folder (optional)")
            self.add_target.setPlaceholderText("e.g. Tetragon Cases")
            self.lbl_extra.setVisible(False)
            self.add_region_or_root.setVisible(False)
            self.lbl_endpoint.setVisible(False)
            self.add_endpoint.setVisible(False)
            self.lbl_sec_a.setText("Access token")
            self.add_secret_a.setPlaceholderText("Dropbox OAuth2 access token")
            self.lbl_sec_b.setVisible(False)
            self.add_secret_b.setVisible(False)
        elif pid == "gdrive":
            self.lbl_target.setText("Root folder ID")
            self.add_target.setPlaceholderText("root (or Drive folder ID)")
            self.lbl_extra.setVisible(True)
            self.add_region_or_root.setVisible(True)
            self.lbl_extra.setText("Shared Drive ID (opt)")
            self.add_region_or_root.setPlaceholderText("Optional Shared Drive ID")
            self.lbl_endpoint.setVisible(False)
            self.add_endpoint.setVisible(False)
            self.lbl_sec_a.setText("Access token")
            self.add_secret_a.setPlaceholderText("Google OAuth2 access token")
            self.lbl_sec_b.setVisible(False)
            self.add_secret_b.setVisible(False)
        elif pid == "s3":
            self.lbl_target.setText("Bucket name")
            self.add_target.setPlaceholderText("my-architecture-bucket")
            self.lbl_extra.setVisible(True)
            self.add_region_or_root.setVisible(True)
            self.lbl_extra.setText("Region / prefix")
            self.add_region_or_root.setPlaceholderText("eu-north-1 (empty with an endpoint)")
            self.lbl_endpoint.setVisible(True)
            self.add_endpoint.setVisible(True)
            self.lbl_endpoint.setText("HTTPS endpoint (opt)")
            self.add_endpoint.setPlaceholderText("https://<account>.r2.cloudflarestorage.com")
            self.lbl_sec_a.setText("Access key ID")
            self.add_secret_a.setPlaceholderText("AKIA... or R2 key ID")
            self.lbl_sec_b.setVisible(True)
            self.add_secret_b.setVisible(True)
            self.lbl_sec_b.setText("Secret access key")
            self.add_secret_b.setPlaceholderText("S3 secret access key")
        elif pid == "nextcloud":
            self.lbl_target.setText("Nextcloud HTTPS URL")
            self.add_target.setPlaceholderText("https://cloud.example.dk")
            self.lbl_extra.setVisible(True)
            self.add_region_or_root.setVisible(True)
            self.lbl_extra.setText("Root folder (opt)")
            self.add_region_or_root.setPlaceholderText("e.g. Projects")
            self.lbl_endpoint.setVisible(False)
            self.add_endpoint.setVisible(False)
            self.lbl_sec_a.setText("Username")
            self.add_secret_a.setEchoMode(QtGui.QLineEdit.Normal)
            self.add_secret_a.setPlaceholderText("Nextcloud username")
            self.lbl_sec_b.setVisible(True)
            self.add_secret_b.setVisible(True)
            self.lbl_sec_b.setText("App Password")
            self.add_secret_b.setPlaceholderText("Nextcloud App Password")
        if pid != "nextcloud":
            self.add_secret_a.setEchoMode(QtGui.QLineEdit.Password)

    def load_remotes(self):
        self.browse_status.setText("Loading cloud remotes…")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.browse_status.setText(str(data))
                return
            self.remotes = data.get("remotes") or []
            self.remote_combo.blockSignals(True)
            self.remote_combo.clear()
            self.pub_remote.clear()
            self.remotes_list.clear()
            for r in self.remotes:
                title = f"{r['name']} ({r.get('provider_label', r['provider'])})"
                if r.get("configured"):
                    self.remote_combo.addItem(title, r["name"])
                    self.pub_remote.addItem(title, r["name"])
                state = "configured" if r.get("configured") else "missing credentials"
                state = r.get("problem") or state
                self.remotes_list.addItem(f"{title} · {state}")
            self.remote_combo.blockSignals(False)
            has_remotes = self.remote_combo.count() > 0
            self.refresh_btn.setEnabled(has_remotes)
            self.up_btn.setEnabled(False)
            self.push_btn.setEnabled(has_remotes and bool(self.studio.project))
            if has_remotes:
                self.current_path = ""
                self.browse_current()
            else:
                self.file_list.clear()
                self.browse_status.setText(
                    "No cloud remotes configured yet. Open 'Remotes & Setup' to connect "
                    "Dropbox, Google Drive, S3, or Nextcloud."
                )

        self._run(logic.cloud_list_args(), done, key="cloud-list")

    def _remote_changed(self, *_):
        self.current_path = ""
        if self.remote_combo.currentData():
            self.browse_current()

    def browse_current(self):
        self.entries = []
        self.next_cursor = None
        self.file_list.clear()
        self.import_btn.setEnabled(False)
        self.show_more()

    def show_more(self):
        """The folder's next files, after those already listed."""
        name = self.remote_combo.currentData()
        if not name:
            return
        self.browse_status.setText(f"Listing {name}:/{self.current_path}…")
        self.more_btn.setVisible(False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.browse_status.setText(str(data))
                return
            entries = data.get("entries") or []
            self.entries += entries
            self.next_cursor = data.get("next_cursor")
            self.more_btn.setVisible(bool(self.next_cursor))
            self.path_label.setText(f"{name}:/{self.current_path}")
            self.up_btn.setEnabled(bool(self.current_path))
            for item in entries:
                prefix = "[DIR] " if item.get("is_dir") else ""
                size = f" ({item['size']} B)" if item.get("size") is not None else ""
                self.file_list.addItem(f"{prefix}{item['name']}{size}")
            more = "; the folder has more" if self.next_cursor else ""
            self.browse_status.setText(f"{len(self.entries)} items{more}")

        args = logic.cloud_ls_args(name, self.current_path, cursor=self.next_cursor)
        self._run(args, done, key="cloud-ls")

    def go_up(self):
        if "/" in self.current_path:
            self.current_path = self.current_path.rsplit("/", 1)[0]
        else:
            self.current_path = ""
        self.browse_current()

    def _open_item(self, _item):
        row = self.file_list.currentRow()
        if 0 <= row < len(self.entries) and self.entries[row].get("is_dir"):
            self.current_path = self.entries[row]["path"]
            self.browse_current()

    def _selection_changed(self, row):
        ok = (
            bool(self.studio.project)
            and 0 <= row < len(self.entries)
            and not self.entries[row].get("is_dir")
        )
        self.import_btn.setEnabled(ok)

    def pull_selected(self):
        row = self.file_list.currentRow()
        project = self.studio.project
        name = self.remote_combo.currentData()
        if not (project and name and 0 <= row < len(self.entries)):
            return
        entry = self.entries[row]
        if entry.get("is_dir"):
            return
        self.import_btn.setEnabled(False)
        self.browse_status.setText(f"Downloading and hashing {entry['name']}…")

        def done(code, out, err):
            self.import_btn.setEnabled(True)
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.browse_status.setText(str(data))
                return
            self.imported_count += 1
            if self.studio.project:
                self.studio.project["revision"] = data.get("revision", project["revision"])
            sha = (data.get("sha256") or "")[:12]
            self.browse_status.setText(
                f"Imported {entry['name']} (SHA-256 {sha}…, rev {data.get('revision')})."
            )

        self._run(
            logic.cloud_pull_reference_args(
                name, entry["path"], project["id"], project["revision"]
            ),
            done,
            key="cloud-pull",
        )

    def push_project(self):
        project = self.studio.project
        name = self.pub_remote.currentData()
        if not (project and name):
            return
        self.push_btn.setEnabled(False)
        include = self.pub_include.currentData()
        prefix = self.pub_prefix.text().strip()
        self.pub_status.setText(f"Uploading {include} to {name}…")

        def done(code, out, err):
            self.push_btn.setEnabled(True)
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.pub_status.setText(str(data))
                return
            uploads = data.get("uploads") or []
            said = "Published."
            if uploads:
                first = uploads[0]
                said = (
                    f"Published {len(uploads)} file(s) to {name}:/{first['path']} "
                    f"(SHA-256 {first['sha256'][:12]}…)."
                )
            self.pub_status.setText("\n".join([said, *data.get("warnings", [])]))

        self._run(
            logic.cloud_push_args(project["id"], name, prefix=prefix, include=include),
            done,
            key="cloud-push",
        )

    def save_remote(self):
        name = self.add_name.text().strip().lower()
        pid = self.add_provider.currentData()
        if not name:
            self.setup_status.setText("Enter a remote name (e.g. studio-dropbox).")
            return
        cfg = {}
        sec = {}
        if pid == "dropbox":
            if self.add_target.text().strip():
                cfg["root_path"] = self.add_target.text().strip()
            sec["access_token"] = self.add_secret_a.text().strip()
        elif pid == "gdrive":
            cfg["root_folder_id"] = self.add_target.text().strip() or "root"
            if self.add_region_or_root.text().strip():
                cfg["drive_id"] = self.add_region_or_root.text().strip()
            sec["access_token"] = self.add_secret_a.text().strip()
        elif pid == "s3":
            cfg["bucket"] = self.add_target.text().strip()
            if self.add_region_or_root.text().strip():
                cfg["region"] = self.add_region_or_root.text().strip()
            if self.add_endpoint.text().strip():
                cfg["endpoint"] = self.add_endpoint.text().strip()
            sec["access_key_id"] = self.add_secret_a.text().strip()
            sec["secret_access_key"] = self.add_secret_b.text().strip()
        elif pid == "nextcloud":
            cfg["url"] = self.add_target.text().strip()
            if self.add_region_or_root.text().strip():
                cfg["root_path"] = self.add_region_or_root.text().strip()
            sec["username"] = self.add_secret_a.text().strip()
            sec["password"] = self.add_secret_b.text().strip()
        try:
            secret_path, temp_dir = logic.write_cloud_secret_temp(sec)
        except OSError as exc:
            self.setup_status.setText(f"Could not stage private credentials: {exc}")
            return
        self.save_remote_btn.setEnabled(False)
        self.setup_status.setText(f"Saving {name}…")

        def done(code, out, err):
            logic._remove_key_file(secret_path, temp_dir)
            self.save_remote_btn.setEnabled(True)
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.setup_status.setText(str(data))
                return
            self.add_secret_a.clear()
            self.add_secret_b.clear()
            self.setup_status.setText(f"Saved remote '{name}' ({pid}).")
            self.load_remotes()

        self._run(
            logic.cloud_add_args(name, pid, config=cfg, secret_file=secret_path),
            done,
            key="cloud-add",
        )

    def test_selected_remote(self):
        row = self.remotes_list.currentRow()
        if not (0 <= row < len(self.remotes)):
            return
        name = self.remotes[row]["name"]
        self.setup_status.setText(f"Testing {name}…")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if ok:
                acct = data.get("account") or data.get("bucket") or "connected"
                self.setup_status.setText(f"Connection OK: {name} ({acct}).")
            else:
                self.setup_status.setText(f"Test failed: {data}")

        self._run(logic.cloud_test_args(name), done, key="cloud-test")

    def remove_selected_remote(self):
        row = self.remotes_list.currentRow()
        if not (0 <= row < len(self.remotes)):
            return
        name = self.remotes[row]["name"]

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            self.setup_status.setText(f"Removed '{name}'." if ok else str(data))
            self.load_remotes()

        self._run(logic.cloud_remove_args(name), done, key="cloud-remove")


class SourcesPage(Page):
    def __init__(self, studio):
        super().__init__(studio)
        self.thumbnails = ThumbnailLoader(self)
        self.thumbnails.loaded.connect(self._thumbnail)
        self.title = label("Sources", "title")
        self.count = chip("0", "neutral")
        self.add_button = button("Add files…", "upload", "primary", small=True, slot=self.choose)
        self.body.addLayout(hbox(self.title, self.count, None, self.add_button, spacing=6))
        self.subtitle = ElidedLabel("", role="small")
        self.body.addWidget(self.subtitle)
        self.case_button = button("Import FilArkiv case…", slot=self.import_case)
        self.cloud_button = button("Cloud storage…", slot=self.open_cloud_storage)
        self.body.addLayout(hbox(self.case_button, self.cloud_button, None, spacing=6))

        self.drop, drop = card("drop", margins=14, spacing=4)
        self.drop.setAcceptDrops(True)
        self.drop.installEventFilter(self)
        drop_icon = icon_label("upload", "muted", 22)
        drop.addWidget(drop_icon, 0, Qt.AlignHCenter)
        heading = label("Drop PDFs or images here", "heading")
        heading.setAlignment(Qt.AlignCenter)
        drop.addWidget(heading)
        hint = label(
            "PDFs, scans and drawings become plans; photos become images. Each file is hashed "
            "and copied into the project, where it stays unchanged as evidence.",
            "small",
            wrap=True,
        )
        hint.setAlignment(Qt.AlignCenter)
        drop.addWidget(hint)
        self.body.addWidget(self.drop)

        self.pending_card, pending = card(spacing=6)
        pending.addWidget(label("Ready to add", "heading"))
        self.pending_list = QtGui.QVBoxLayout()
        self.pending_list.setSpacing(4)
        pending.addLayout(self.pending_list)
        self.pending_status = label("", "small", wrap=True)
        pending.addWidget(self.pending_status)
        self.confirm = button("Add sources", "plus", "primary", slot=self.import_pending)
        self.cancel = button("Cancel", variant="ghost", slot=self.clear_pending)
        pending.addLayout(hbox(None, self.cancel, self.confirm))
        self.pending_card.hide()
        self.body.addWidget(self.pending_card)
        self.banner = Banner()
        self.body.addWidget(self.banner)

        self.pages_card, pages = card(spacing=6)
        self.pages_origin_chip = chip("Local evidence", "neutral")
        pages.addLayout(
            hbox(label("Archive drawing pages", "heading"), None, self.pages_origin_chip)
        )
        self.page_filter = "all"
        self.page_filter_buttons = {}
        filter_row = QtGui.QHBoxLayout()
        filter_row.setSpacing(4)
        for key, text in logic.ARCHIVE_PAGE_FILTERS:
            btn = button(text, small=True)
            btn.setCheckable(True)
            btn.setChecked(key == "all")
            btn.clicked.connect(lambda _=False, key=key: self.set_page_filter(key))
            filter_row.addWidget(btn)
            self.page_filter_buttons[key] = btn
        pages.addLayout(filter_row)
        self.pages_banner = Banner()
        pages.addWidget(self.pages_banner)
        self.pages_list = QtGui.QVBoxLayout()
        self.pages_list.setSpacing(4)
        pages.addLayout(self.pages_list)
        self.pages_card.hide()
        self.body.addWidget(self.pages_card)
        self.archive_pages_data = []
        self.archive_acquisition_id = None

        self.list = QtGui.QVBoxLayout()
        self.list.setSpacing(6)
        self.body.addLayout(self.list)
        self.empty = EmptyState(
            "tab-sources",
            "No sources yet",
            "Add the original plans, PDFs and photographs for this building. They stay hashed "
            "and unchanged as evidence.",
        )
        self.body.addWidget(self.empty)
        self.no_project = EmptyState(
            "tab-project",
            "Open a project first",
            "Sources belong to a project. Select or create one on the Project tab.",
            "Go to Project",
            lambda: studio.go("project"),
        )
        self.body.addWidget(self.no_project)
        self.body.addStretch(1)
        self.rows = {}
        self.pending = []
        self.stale = True
        self.references = []

    def eventFilter(self, obj, event):
        if obj is getattr(self, "drop", None):
            kind = event.type()
            if kind in (QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove):
                if event.mimeData().hasUrls() and self.studio.project:
                    event.acceptProposedAction()
                    set_prop(self.drop, "active", True)
                    return True
            elif kind == QtCore.QEvent.DragLeave:
                set_prop(self.drop, "active", False)
            elif kind == QtCore.QEvent.Drop:
                set_prop(self.drop, "active", False)
                paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
                self.queue_files(paths)
                event.acceptProposedAction()
                return True
        return super().eventFilter(obj, event)

    def project_changed(self):
        self.stale = True
        if self.isVisible():
            self.refresh()
        else:
            self._layout_state()

    def shown(self):
        if self.stale:
            self.refresh()

    def _layout_state(self):
        project = self.studio.project
        self.no_project.setVisible(not project)
        self.drop.setVisible(bool(project))
        self.add_button.setEnabled(bool(project))
        self.case_button.setVisible(bool(project))
        self.cloud_button.setVisible(bool(project))
        # The drop zone already invites the first file; a second empty message only repeats it.
        self.empty.setVisible(False)
        self.subtitle.setText(
            f"{project['id']} · revision {project.get('revision')}" if project else ""
        )

    def refresh(self):
        self.stale = False
        self.clear_rows()
        self.references = []
        self._layout_state()
        project = self.studio.project
        if not project:
            return
        self.banner.show_message("loading", "Reading the project's sources…", closable=False)

        def done(code, out, err):
            if (self.studio.project or {}).get("id") != project["id"]:
                return
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data, "Retry", self.refresh)
                return
            self.banner.hide()
            self.show_references(data.get("project", {}).get("references") or [])

        self.cli(["inspect", project["id"]], done, key="inspect")

    def clear_rows(self):
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.rows = {}

    def show_references(self, references):
        self.clear_rows()
        self.references = references
        directory = (self.studio.project or {}).get("directory")
        self.count.setText(str(len(references)))
        for reference in reversed(references):
            path = logic.reference_file(directory, reference) if directory else None
            row = ReferenceRow(self, reference, str(path) if path else None)
            self.studio.paint_icons(row)
            self.list.addWidget(row)
            if path:
                self.rows[str(path)] = row
        self._layout_state()
        self.refresh_archive_pages()

    def set_page_filter(self, category):
        self.page_filter = category
        for key, btn in self.page_filter_buttons.items():
            btn.setChecked(key == category)
        self._render_archive_pages()

    def refresh_archive_pages(self):
        project = self.studio.project
        if not project:
            self.pages_card.hide()
            return
        args = [
            "call",
            "archive_candidates",
            json.dumps({"project_id": project["id"], "limit": 10}),
        ]

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                level, msg = logic.sources_archive_banner("offline", str(data))
                self.pages_banner.show_message(level, msg)
                return
            candidates = data.get("candidates") or []
            if not candidates:
                self.pages_card.hide()
                return
            acq = candidates[0]
            self.archive_acquisition_id = acq.get("acquisition_id")
            self.pages_origin_chip.setText(
                f"{acq.get('provider', 'manual')} · {acq.get('review_status', 'staged')}"
            )
            self.pages_card.show()
            if acq.get("locked"):
                level, msg = logic.sources_archive_banner("locked")
                self.pages_banner.show_message(level, msg)
            else:
                self.pages_banner.hide()
            self._load_pages_for(self.archive_acquisition_id)

        self.cli(args, done, key="archive-candidates")

    def _load_pages_for(self, acquisition_id):
        if not acquisition_id:
            return

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                level, msg = logic.sources_archive_banner("incomplete", str(data))
                self.pages_banner.show_message(level, msg)
                return
            self.archive_pages_data = data.get("pages") or []
            self._render_archive_pages()

        self.cli(
            logic.archive_pages_args(acquisition_id, include_correspondence=True),
            done,
            key="archive-pages",
        )

    def _render_archive_pages(self):
        while self.pages_list.count():
            item = self.pages_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        visible = logic.filter_archive_pages(self.archive_pages_data, self.page_filter)
        if not visible:
            level, msg = logic.sources_archive_banner("no_results")
            self.pages_banner.show_message(level, msg)
            return
        self.pages_banner.hide()
        for page in visible:
            row = QtGui.QFrame()
            row.setProperty("row", "pending")
            rl = QtGui.QHBoxLayout(row)
            rl.setContentsMargins(8, 4, 6, 4)
            rl.setSpacing(6)
            desc = f"p.{page.get('page_number')} · {', '.join(page.get('labels') or ['unknown'])}"
            if page.get("scale_text"):
                desc += f" · {page['scale_text']}"
            if page.get("preferred"):
                desc += " ★"
            rl.addWidget(ElidedLabel(desc, Qt.ElideRight), 1)
            page_num = page.get("page_number")
            use_btn = button(
                "Use page",
                small=True,
                slot=lambda _=False, pnum=page_num: self._attach_page(pnum),
            )
            rl.addWidget(use_btn)
            self.pages_list.addWidget(row)

    def _attach_page(self, page_number):
        project = self.studio.project
        if not project or not self.archive_acquisition_id:
            return
        self.pages_banner.show_message("loading", f"Attaching drawing page {page_number}…")

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                state = "stale" if "revision" in str(data).lower() else "incomplete"
                level, msg = logic.sources_archive_banner(state, str(data))
                self.pages_banner.show_message(level, msg)
                return
            self.pages_banner.show_message(
                "success",
                f"Attached page {page_number} as reference {data.get('reference_id')} (parent PDF preserved).",
            )
            self.studio.refresh_projects(select=project["id"])

        self.cli(
            logic.archive_attach_args(
                self.archive_acquisition_id,
                project["id"],
                project["revision"],
                page=page_number,
            ),
            done,
            key="archive-attach",
        )

    def _thumbnail(self, path, image):
        row = self.rows.get(path)
        if row is not None:
            try:
                row.set_thumbnail(image)
            except RuntimeError:
                pass

    def import_case(self):
        project = self.studio.project
        if not project:
            return
        target = (project["id"], project["revision"])
        dialog = FilArkivDialog(self.studio)
        if dialog.exec_() != QtGui.QDialog.Accepted:
            return
        current = self.studio.project
        if not current or target != (current["id"], current["revision"]):
            self.banner.show_message("warn", "Project changed. Review the case again.")
            return
        self.case_button.setEnabled(False)
        self.banner.show_message("loading", "Importing selected plans…", closable=False)

        def done(ok, message):
            self.case_button.setEnabled(True)
            if ok:
                self.banner.show_message("success", "Case processed. Existing PDFs were kept.")
            else:
                self.banner.show_message("error", message + " Check Sources before retrying.")

        self.studio.add_sources(dialog.files, done, note=dialog.note)

    def open_cloud_storage(self):
        if not self.studio.project:
            return
        dialog = CloudStorageDialog(self.studio)
        dialog.exec()
        if dialog.imported_count:
            self.refresh()

    def choose(self):
        paths, _ = QtGui.QFileDialog.getOpenFileNames(
            self.studio,
            "Add PDFs or images",
            str(Path.home()),
            "PDFs and images (*.pdf *.png *.jpg *.jpeg *.heic *.tif *.tiff)",
        )
        self.queue_files(paths)

    def queue_files(self, paths):
        rejected = []
        for path in paths:
            kind = logic.reference_kind(path)
            if kind is None or not Path(path).is_file():
                rejected.append(Path(path).name)
                continue
            if all(p["path"] != path for p in self.pending):
                self.pending.append({"path": path, "kind": kind})
        if rejected:
            self.banner.show_message(
                "warn",
                "Skipped " + ", ".join(rejected) + ". Only PDF, PNG, JPEG, HEIC and TIFF files "
                "can be added here.",
            )
        self.render_pending()

    def render_pending(self):
        while self.pending_list.count():
            item = self.pending_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for entry in self.pending:
            row = QtGui.QFrame()
            row.setProperty("row", "pending")
            layout = QtGui.QHBoxLayout(row)
            layout.setContentsMargins(8, 4, 4, 4)
            layout.setSpacing(6)
            suffix = Path(entry["path"]).suffix.lower()
            layout.addWidget(icon_label("pdf" if suffix == ".pdf" else "image", "muted", 14))
            layout.addWidget(ElidedLabel(Path(entry["path"]).name, Qt.ElideMiddle), 1)
            kind = QtGui.QComboBox()
            kind.addItems(["plan", "image"])
            kind.setCurrentText(entry["kind"])
            kind.setFixedWidth(78)
            kind.currentTextChanged.connect(lambda text, entry=entry: entry.update(kind=text))
            layout.addWidget(kind)
            remove = button(icon="close", variant="ghost", small=True, tip="Remove")
            remove.clicked.connect(lambda _=False, entry=entry: self._remove(entry))
            layout.addWidget(remove)
            self.studio.paint_icons(row)
            self.pending_list.addWidget(row)
        count = len(self.pending)
        self.confirm.setText(f"Add {count} source{'s' if count != 1 else ''}")
        self.pending_status.setText("")
        self.confirm.setEnabled(bool(count))
        self.pending_card.setVisible(bool(count))

    def _remove(self, entry):
        self.pending.remove(entry)
        self.render_pending()

    def clear_pending(self):
        self.pending = []
        self.render_pending()

    def import_pending(self):
        files = [(p["path"], p["kind"]) for p in self.pending]
        self.confirm.setEnabled(False)
        self.cancel.setEnabled(False)

        def progress(index, total):
            self.pending_status.setText(f"Adding {index} of {total}…")

        def done(ok, message):
            self.cancel.setEnabled(True)
            if ok:
                self.clear_pending()
                self.banner.show_message("success", message)
            else:
                self.confirm.setEnabled(True)
                self.pending_status.setText("")
                self.banner.show_message("error", message)

        self.studio.add_sources(files, done, progress)


class ChatItem(QtGui.QFrame):
    def __init__(self, page, item):
        super().__init__()
        self.page = page
        self.kind = item["kind"]
        layout = QtGui.QVBoxLayout(self)
        layout.setSpacing(4)
        if self.kind == "tool":
            self.setProperty("bubble", "tool")
            layout.setContentsMargins(8, 5, 8, 5)
            header = QtGui.QHBoxLayout()
            header.setSpacing(6)
            self.status = icon_label("tool", "muted", 13)
            self.spinner = Spinner(12)
            self.title = ElidedLabel("", role="small")
            self.chevron = icon_label("chevron-right", "faint", 12)
            header.addWidget(self.spinner)
            header.addWidget(self.status)
            header.addWidget(self.title, 1)
            header.addWidget(self.chevron)
            layout.addLayout(header)
            self.details = QtGui.QPlainTextEdit()
            self.details.setAccessibleName("Tool call input and result")
            self.details.setProperty("code", True)
            self.details.setReadOnly(True)
            self.details.setMaximumHeight(180)
            self.details.hide()
            layout.addWidget(self.details)
            self.setCursor(Qt.PointingHandCursor)
        elif self.kind == "user":
            self.setProperty("bubble", "user")
            layout.setContentsMargins(11, 8, 11, 8)
            self.text = label(wrap=True, selectable=True)
            self.text.setTextFormat(Qt.PlainText)
            layout.addWidget(self.text)
        elif self.kind == "error":
            self.setProperty("bubble", "error")
            layout.setContentsMargins(10, 8, 10, 8)
            row = QtGui.QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(icon_label("alert", "danger", 15), 0, Qt.AlignTop)
            self.text = label(wrap=True, selectable=True)
            self.text.setTextFormat(Qt.MarkdownText)
            row.addWidget(self.text, 1)
            layout.addLayout(row)
        else:
            self.setProperty("bubble", "assistant")
            layout.setContentsMargins(12, 9, 12, 10)
            self.who = label("", "caption")
            layout.addWidget(self.who)
            self.text = label(wrap=True, selectable=True)
            self.text.setTextFormat(Qt.MarkdownText)
            self.text.setOpenExternalLinks(True)
            layout.addWidget(self.text)
        self.expanded = False
        self.refresh(item)

    def mouseReleaseEvent(self, event):
        if self.kind == "tool" and event.button() == Qt.LeftButton:
            self.expanded = not self.expanded
            self.details.setVisible(self.expanded)
            self.chevron.setProperty(
                "iconName", "chevron-down" if self.expanded else "chevron-right"
            )
            self.page.studio.paint_icon(self.chevron)

    def refresh(self, item):
        self.item = item
        if self.kind == "tool":
            running = item["status"] == "running"
            self.spinner.setVisible(running)
            self.spinner.set_color(self.page.studio.theme["accent"])
            self.status.setVisible(not running)
            icon, role = {
                "done": ("check", "accent_soft_text"),
                "error": ("alert", "danger"),
                "stopped": ("close", "faint"),
            }.get(item["status"], ("tool", "muted"))
            self.status.setProperty("iconName", icon)
            self.status.setProperty("iconRole", role)
            self.page.studio.paint_icon(self.status)
            suffix = {"running": " …", "error": " · failed", "stopped": " · stopped"}.get(
                item["status"], ""
            )
            self.title.setText(f"{item['title']}{suffix}")
            text = json.dumps(item.get("input") or {}, ensure_ascii=False, indent=1)
            if len(text) > 1500:
                text = text[:1500] + "…"
            self.details.setPlainText(
                f"Input\n{text}\n\nResult\n{item.get('result') or ('…' if running else '')}"
            )
        elif self.kind == "assistant":
            source = item.get("source")
            self.who.setText("T3 Code" if source == "t3" else "Claude")
            self.text.setText(item["text"] + (" ▍" if item.get("streaming") else ""))
        else:
            self.text.setText(item["text"])


class Suggestion(QtGui.QFrame):
    """A clickable prompt card whose text wraps at any dock width."""

    clicked = QtCore.Signal()

    def __init__(self, text):
        super().__init__()
        self.setProperty("suggestion", True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(text)
        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.addWidget(label(text, wrap=True), 1)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()


class Composer(QtGui.QPlainTextEdit):
    submitted = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setProperty("composer", True)
        self.setPlaceholderText("Ask about this project…")
        self.setToolTip("Enter sends · Shift+Enter starts a new line")
        self.setAccessibleName("Message to the assistant")
        self.setTabChangesFocus(True)
        self.document().contentsChanged.connect(self._fit)
        self._fit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (
            event.modifiers() & Qt.ShiftModifier
        ):
            self.submitted.emit()
            return
        super().keyPressEvent(event)

    def _fit(self):
        lines = max(1, min(6, int(self.document().size().height())))
        height = self.fontMetrics().lineSpacing() * lines + 18
        self.setFixedHeight(max(40, height))


class AssistantPage(QtGui.QWidget):
    SUGGESTIONS = (
        "Summarise the current project and what still needs evidence",
        "Check the building layout for problems",
        "What do BBR and GeoDanmark say about the selected address?",
    )

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        self.claude_toggle = button("Claude Code", small=True)
        self.t3_toggle = button("T3 Code", small=True)
        for index, toggle in enumerate((self.claude_toggle, self.t3_toggle)):
            toggle.setCheckable(True)
            toggle.setProperty("segment", "first" if index == 0 else "last")
            toggle.setProperty("variant", None)
        self.claude_toggle.clicked.connect(lambda: self.set_backend("claude"))
        self.t3_toggle.clicked.connect(lambda: self.set_backend("t3"))
        segments = QtGui.QHBoxLayout()
        segments.setSpacing(0)
        segments.addWidget(self.claude_toggle)
        segments.addWidget(self.t3_toggle)
        self.open_t3 = button(icon="external", variant="ghost", tip="Open the project in T3 Code")
        self.open_t3.clicked.connect(self.open_in_t3)
        self.new_chat = button("New chat", "plus", "ghost", small=True, slot=self.reset)
        layout.addLayout(hbox(segments, None, self.open_t3, self.new_chat, spacing=4))
        info = QtGui.QHBoxLayout()
        info.setSpacing(6)
        info.addWidget(icon_label("shield", "accent_soft_text", 14), 0, Qt.AlignTop)
        self.info = label("", "small", wrap=True)
        info.addWidget(self.info, 1)
        layout.addLayout(info)

        self.scroll = QtGui.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtGui.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QtGui.QWidget()
        self.messages = QtGui.QVBoxLayout(holder)
        self.messages.setContentsMargins(0, 4, 2, 4)
        self.messages.setSpacing(8)
        self.empty = QtGui.QWidget()
        empty = QtGui.QVBoxLayout(self.empty)
        empty.setContentsMargins(0, 8, 0, 0)
        empty.setSpacing(8)
        self.empty_state = EmptyState(
            "sparkle",
            "Ask Tetragon",
            "The assistant reads and changes this project through Tetragon's tools: layouts, "
            "sources, site data and builds.",
        )
        empty.addWidget(self.empty_state)
        for text in self.SUGGESTIONS:
            suggestion = Suggestion(text)
            suggestion.clicked.connect(lambda text=text: self.send(text))
            empty.addWidget(suggestion)
        self.messages.addWidget(self.empty)
        self.messages.addStretch(1)
        self.scroll.setWidget(holder)
        layout.addWidget(self.scroll, 1)
        self.working = QtGui.QWidget()
        working = QtGui.QHBoxLayout(self.working)
        working.setContentsMargins(4, 0, 4, 0)
        working.setSpacing(6)
        self.working_spinner = Spinner(12)
        self.working_text = label("", "small")
        working.addWidget(self.working_spinner)
        working.addWidget(self.working_text, 1)
        self.working.hide()
        layout.addWidget(self.working)
        self.context = ElidedLabel("", role="faint")
        layout.addWidget(self.context)
        self.composer = Composer()
        self.composer.submitted.connect(self.send)
        self.send_button = button(
            icon="send", variant="primary", tip="Send (Enter)", slot=self.send
        )
        self.stop_button = button(icon="stop", variant="danger", tip="Stop", slot=self.stop)
        self.stop_button.hide()
        composer = QtGui.QHBoxLayout()
        composer.setSpacing(6)
        composer.addWidget(self.composer, 1)
        buttons = QtGui.QVBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.send_button)
        buttons.addWidget(self.stop_button)
        composer.addLayout(buttons)
        layout.addLayout(composer)
        self.transcript = logic.Transcript()
        self.widgets = []
        self.parser = None
        self.thread_id = None
        self.backend = studio.prefs.get("Backend", "claude") or "claude"
        self.set_backend(self.backend)

    def shown(self):
        self.update_context()
        self.composer.setFocus()

    def set_backend(self, backend):
        if self.studio.runner.running("assistant"):
            backend = self.backend
        self.backend = backend
        self.studio.prefs.set("Backend", backend)
        self.claude_toggle.setChecked(backend == "claude")
        self.t3_toggle.setChecked(backend == "t3")
        if backend == "claude":
            self.info.setText(
                "Claude Code runs here with Tetragon's tools only: no shell, file or web access. "
                "Follow-ups continue the same session."
            )
        else:
            self.info.setText(
                f"Sends to a T3 Code thread in {self.studio.t3_project()}. T3's own agent "
                "settings and permissions apply there."
            )
        self.open_t3.setVisible(backend == "t3")
        self.update_context()

    def update_context(self):
        project = self.studio.project
        address = ((self.studio.site or {}).get("address") or {}).get("text")
        parts = [f"{project['id']} · rev {project.get('revision')}" if project else "No project"]
        if address:
            parts.append(address)
        session = self.transcript.session_id if self.backend == "claude" else self.thread_id
        if session:
            parts.append("continuing " + ("session" if self.backend == "claude" else "thread"))
        self.context.setText("Context: " + " · ".join(parts))

    def reset(self):
        self.stop()
        for widget in self.widgets:
            # Hide now: deleteLater only runs when control returns to the event loop.
            self.messages.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self.widgets = []
        self.transcript = logic.Transcript()
        self.thread_id = None
        self.empty.show()
        self.update_context()

    def apply(self, changes):
        follow = (
            self.scroll.verticalScrollBar().value()
            >= self.scroll.verticalScrollBar().maximum() - 40
        )
        for action, index in changes:
            item = self.transcript.items[index]
            if action == "add":
                widget = ChatItem(self, item)
                self.studio.paint_icons(widget)
                row = QtGui.QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                container = QtGui.QWidget()
                container.setLayout(row)
                if item["kind"] == "user":
                    row.addStretch(1)
                    row.addWidget(widget, 0)
                    self._fit_user(widget)
                else:
                    row.addWidget(widget, 1)
                self.messages.insertWidget(self.messages.count() - 1, container)
                self.widgets.append(container)
                container.chat = widget
            else:
                self.widgets[index].chat.refresh(item)
        self.empty.setVisible(not self.transcript.items)
        if follow:
            QtCore.QTimer.singleShot(
                0,
                lambda: self.scroll.verticalScrollBar().setValue(
                    self.scroll.verticalScrollBar().maximum()
                ),
            )

    def _fit_user(self, chat):
        widest = max(220, int(self.scroll.viewport().width() * 0.86))
        metrics = chat.text.fontMetrics()
        lines = chat.text.text().splitlines() or [""]
        natural = max(metrics.horizontalAdvance(line) for line in lines) + 22 + 6
        chat.setFixedWidth(min(widest, natural))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for container in self.widgets:
            if container.chat.kind == "user":
                self._fit_user(container.chat)

    def set_running(self, running, text=""):
        self.send_button.setVisible(not running)
        self.stop_button.setVisible(running)
        self.working.setVisible(running)
        self.working_spinner.set_color(self.studio.theme["accent"])
        self.working_text.setText(text)
        self.claude_toggle.setEnabled(not running)
        self.t3_toggle.setEnabled(not running)

    def send(self, text=None):
        message = (text if isinstance(text, str) else self.composer.toPlainText()).strip()
        if not message or self.studio.runner.running("assistant"):
            return
        self.composer.clear()
        self.apply(self.transcript.add_user(message))
        if self.backend == "t3":
            self.send_t3(message)
        else:
            self.send_claude(message)

    # Claude Code
    def send_claude(self, message):
        claude = logic.find_executable("claude")
        if not claude:
            self.apply(self.transcript.add_error(logic.claude_failure_message("missing")))
            return
        self.set_running(True, "Claude is working…")
        self.studio.mcp_config(lambda ok, value: self._start_claude(claude, message, ok, value))

    def _start_claude(self, claude, message, ok, config):
        if not ok:
            self.set_running(False)
            self.apply(self.transcript.add_error(f"Could not prepare the Tetragon tools: {config}"))
            return
        context = logic.claude_context(
            self.studio.workspace, self.studio.project, (self.studio.site or {}).get("address")
        )
        try:
            command = logic.claude_command(claude, config, context, self.transcript.session_id)
        except ValueError as exc:
            self.set_running(False)
            self.apply(self.transcript.add_error(str(exc)))
            return
        self.parser = logic.StreamJsonParser()
        self.stopped = False

        def chunk(data):
            for event in self.parser.feed(data):
                self.apply(self.transcript.apply(event))
                if event["type"] == "tool_use":
                    self.working_text.setText(f"Using {event['title']}…")
                elif event["type"] in ("text_delta", "text"):
                    self.working_text.setText("Claude is writing…")

        def done(code, out, err):
            for event in self.parser.flush():
                self.apply(self.transcript.apply(event))
            self.set_running(False)
            if self.transcript.running:
                self.apply(self.transcript.stop())
                kind = logic.classify_claude_failure("", err)
                self.apply(
                    self.transcript.add_error(logic.claude_failure_message(kind, err[-300:]))
                )
            self.update_context()
            self.studio.assistant_finished()

        self.studio.runner.start(
            command[0],
            command[1:],
            done,
            key="assistant",
            stdin=message,
            cwd=self.studio.workspace,
            on_stdout=chunk,
        )
        self.update_context()

    def stop(self):
        if self.studio.runner.cancel("assistant"):
            self.apply(self.transcript.stop())
            self.apply(self.transcript.add_assistant("_Stopped._", self.backend))
            self.set_running(False)

    # T3 Code
    def send_t3(self, message):
        t3 = logic.find_executable("t3")
        if not t3:
            self.apply(
                self.transcript.add_error(
                    "The T3 Code CLI (`t3`) was not found. Install T3 Code, then try again."
                )
            )
            return
        project = self.studio.t3_project()
        if not Path(project).is_dir():
            self.apply(
                self.transcript.add_error(
                    f"The T3 Code project folder {project} does not exist. Set it in Settings."
                )
            )
            return
        if self.thread_id:
            command = logic.t3_send_command(t3, self.thread_id)
            body = message
        else:
            title = "Tetragon: " + ((self.studio.project or {}).get("name") or message)
            command = logic.t3_start_command(t3, project, title)
            body = (
                logic.claude_context(
                    self.studio.workspace,
                    self.studio.project,
                    (self.studio.site or {}).get("address"),
                )
                + "\n\n"
                + message
            )
        self.set_running(True, "Waiting for T3 Code to finish. This can take a few minutes…")

        def done(code, out, err):
            self.set_running(False)
            reply = logic.t3_reply(logic.parse_t3_output(out))
            if reply["thread_id"]:
                self.thread_id = reply["thread_id"]
            if reply["reply"]:
                self.apply(self.transcript.add_assistant(reply["reply"], "t3"))
            if code == 2:
                self.apply(
                    self.transcript.add_error(
                        "T3 Code is waiting for your answer. Open the thread in T3 Code to reply."
                    )
                )
            elif code != 0 or (reply["status"] and reply["status"] != "completed"):
                detail = reply["error"] or err.strip().splitlines()[-1:] or ["no details"]
                if isinstance(detail, list):
                    detail = detail[0]
                if "command not found" in str(detail):
                    detail = "The T3 Code CLI could not start."
                self.apply(self.transcript.add_error(f"T3 Code did not finish: {detail}"))
            self.transcript.running = False
            self.update_context()

        self.studio.runner.start(
            command[0], command[1:], done, key="assistant", stdin=body, cwd=project
        )

    def open_in_t3(self):
        t3 = logic.find_executable("t3")
        if not t3:
            self.apply(self.transcript.add_error("The T3 Code CLI (`t3`) was not found."))
            return
        command = logic.t3_app_command(t3, self.studio.t3_project())
        serial_booleans()  # its launcher's exit signal must not cut OCC's thread waits short
        QtCore.QProcess.startDetached(command[0], command[1:])


class NumberBox(QtGui.QDoubleSpinBox):
    """A spin box that ignores the wheel unless focused, so scrolling the page never edits.

    Shows 1188 rather than 1188,0: C-locale digits without trailing zeros."""

    def __init__(self):
        super().__init__()
        self.setLocale(QtCore.QLocale.c())

    def textFromValue(self, value):
        text = f"{value:.{self.decimals()}f}"
        return text.rstrip("0").rstrip(".") if "." in text else text

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class IntegerBox(QtGui.QSpinBox):
    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


def number_box(spec, value=None):
    """Spin box for a schema number: bounds, unit suffix and an optional "Not set" value."""
    integer = spec["type"] == "integer"
    box = IntegerBox() if integer else NumberBox()
    box.setButtonSymbols(QtGui.QAbstractSpinBox.NoButtons)
    box.setKeyboardTracking(False)
    step = 1 if integer else (0.01 if spec.get("max", 1e6) <= 1 else 1)
    if not integer:
        box.setDecimals(3 if step < 1 else 1)
    low = spec.get("min", -1_000_000)
    if spec.get("exclusive_min"):
        low += 1 if integer else 0.1 ** box.decimals()
    high = spec.get("max", 1_000_000)
    if spec.get("exclusive_max"):
        high -= 1 if integer else 0.1 ** box.decimals()
    if spec.get("nullable"):
        low -= step
        box.setSpecialValueText("Not set")
    box.setRange(low, high)
    box.setSingleStep(step)
    box.setSuffix({"mm": " mm", "%": " %", "deg": "°"}.get(spec.get("unit"), ""))
    box.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
    if value is not None:
        box.setValue(value)
    return box


class LayersEditor(QtGui.QWidget):
    """Wall layers from outside in: material and thickness rows with add and remove."""

    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.layout_ = QtGui.QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(4)
        self.rows = []
        self.add = button("Add layer", "plus", "ghost", small=True, slot=self._add)
        self.total = label("", "small")
        self.layout_.addLayout(hbox(self.add, None, self.total))

    def _add(self, layer=None):
        layer = layer or {"material": "", "thickness_mm": 100}
        material = QtGui.QLineEdit(layer["material"])
        material.setPlaceholderText("Material")
        material.setAccessibleName("Layer material")
        thickness = number_box({"type": "number", "min": 0, "exclusive_min": True, "unit": "mm"})
        thickness.setValue(layer["thickness_mm"])
        thickness.setAccessibleName("Layer thickness")
        thickness.setMaximumWidth(96)
        remove = button(icon="close", variant="ghost", small=True, tip="Remove layer")
        row = QtGui.QWidget()
        row.setLayout(hbox(material, thickness, remove, spacing=4))
        entry = (row, material, thickness)
        remove.clicked.connect(lambda: self._remove(entry))
        material.textEdited.connect(lambda _: self.changed.emit())
        thickness.valueChanged.connect(lambda _: (self.show_total(), self.changed.emit()))
        self.rows.append(entry)
        self.layout_.insertWidget(len(self.rows) - 1, row)
        studio = find_studio(self)
        if studio:
            studio.paint_icons(row)
        self.show_total()
        self.changed.emit()

    def _remove(self, entry):
        self.rows.remove(entry)
        entry[0].deleteLater()
        self.show_total()
        self.changed.emit()

    def value(self):
        return [{"material": m.text().strip(), "thickness_mm": t.value()} for _, m, t in self.rows]

    def set_value(self, layers):
        self.blockSignals(True)
        for entry in list(self.rows):
            self.rows.remove(entry)
            entry[0].deleteLater()
        for layer in layers or []:
            self._add(layer)
        self.blockSignals(False)
        self.show_total()

    def show_total(self):
        total = sum(t.value() for _, _, t in self.rows)
        self.total.setText(f"Total {total:g} mm" if self.rows else "No layers: build-up unknown")


class StackEditor(QtGui.QWidget):
    """Revit's stacked wall structure (tetragon.stacked_walls): its parts as rows, the top one
    first as Revit lists them, each its material, height (Variable: the rest of the wall),
    thickness and offset (+ inward), with add and remove. A part's layers and colour, which
    the rows don't show, are kept as they were."""

    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.layout_ = QtGui.QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(4)
        self.rows = []  # bottom part first, as Wall.stack holds them
        # Column headings over the rows, as Revit's stacked wall table has them.
        heads = [label(text, "small") for text in ("Material", "Height", "Thickness", "Offset")]
        for head in heads[1:]:
            head.setFixedWidth(96)
        spacer = QtGui.QWidget()
        spacer.setFixedWidth(24)
        self.heads = QtGui.QWidget()
        self.heads.setLayout(hbox(*heads, spacer, spacing=4))
        self.heads.layout().setStretch(0, 1)
        self.layout_.addWidget(self.heads)
        self.add = button("Add part", "plus", "ghost", small=True, slot=self._add)
        self.note = label("", "small")
        self.layout_.addLayout(hbox(self.add, None, self.note))

    def _add(self, part=None):
        top = part is None
        part = dict(part or {"thickness_mm": 300})
        material = QtGui.QLineEdit(part.get("material", ""))
        material.setPlaceholderText("Wall's material")
        material.setAccessibleName("Part material")
        height = number_box({"type": "number", "min": 0, "unit": "mm"})
        height.setSpecialValueText("Variable")
        height.setValue(part.get("height_mm") or 0)
        height.setAccessibleName("Part height")
        thickness = number_box({"type": "number", "min": 0, "exclusive_min": True, "unit": "mm"})
        thickness.setValue(part["thickness_mm"])
        thickness.setAccessibleName("Part thickness")
        offset = number_box({"type": "number", "min": -2000, "max": 2000, "unit": "mm"})
        offset.setValue(part.get("offset_mm", 0))
        offset.setAccessibleName("Part offset")
        offset.setToolTip("Its centre line off the wall's, + toward the inside")
        for box in (height, thickness, offset):
            box.setFixedWidth(96)
        remove = button(icon="close", variant="ghost", small=True, tip="Remove part")
        row = QtGui.QWidget()
        row.setLayout(hbox(material, height, thickness, offset, remove, spacing=4))
        entry = (row, part, material, height, thickness, offset)
        remove.clicked.connect(lambda: self._remove(entry))
        material.textEdited.connect(lambda _: self.changed.emit())
        for box in (height, thickness, offset):
            box.valueChanged.connect(lambda _: (self.show_note(), self.changed.emit()))
        if top and self.rows and not self.rows[-1][3].value():
            # A new part goes on top, taking the rest of the wall: the old top gets a height.
            self.rows[-1][3].setValue(1000)
        self.rows.append(entry)
        self.layout_.insertWidget(1, row)  # the top part first, under the headings
        studio = find_studio(self)
        if studio:
            studio.paint_icons(row)
        self.show_note()
        self.changed.emit()

    def _remove(self, entry):
        self.rows.remove(entry)
        entry[0].deleteLater()
        self.show_note()
        self.changed.emit()

    def value(self):
        out = []
        for _, part, material, height, thickness, offset in self.rows:
            record = {k: v for k, v in part.items()
                      if k not in ("material", "height_mm", "thickness_mm", "offset_mm")}  # fmt: skip
            if height.value():
                record["height_mm"] = height.value()
            record["thickness_mm"] = thickness.value()
            if offset.value():
                record["offset_mm"] = offset.value()
            if material.text().strip():
                record["material"] = material.text().strip()
            out.append(record)
        return out

    def set_value(self, stack):
        self.blockSignals(True)
        for entry in list(self.rows):
            self.rows.remove(entry)
            entry[0].deleteLater()
        for part in stack or []:
            self._add(part)
        self.blockSignals(False)
        self.show_note()

    def show_note(self):
        self.heads.setVisible(bool(self.rows))
        if not self.rows:
            self.note.setText("A basic wall: add parts to stack it")
            return
        fixed = sum(row[3].value() for row in self.rows)
        top = "" if self.rows[-1][3].value() else ", the top one taking the rest"
        self.note.setText(f"{len(self.rows)} parts, {fixed:g} mm given{top}")


class FieldRow(QtCore.QObject):
    """One parameter: its editor, a changed-from-family marker, a reset button and errors."""

    changed = QtCore.Signal()

    def __init__(self, spec, base, choices=None, editing=False):
        super().__init__()
        self.spec, self.base = spec, base
        self.name = spec["name"]
        self.parse_error = None
        kind = spec["type"]
        items = spec.get("items") or {}
        if choices is not None:
            self.editor = IdChecklist(choices)
            self.editor.changed.connect(self._edited)
        elif self.name in ("profile", "profile_voids"):
            self.editor = ProfileField(voids=self.name == "profile_voids")
        elif kind in ("number", "integer"):
            self.editor = number_box(spec)
            self.editor.valueChanged.connect(self._edited)
        elif kind == "bool":
            self.editor = QtGui.QCheckBox(spec["label"])
            self.editor.toggled.connect(self._edited)
        elif kind == "enum":
            self.editor = QtGui.QComboBox()
            if spec.get("nullable"):
                self.editor.addItem("Not set", None)
            for value in spec["values"]:
                self.editor.addItem(str(value).replace("_", " ").capitalize(), value)
            self.editor.currentIndexChanged.connect(self._edited)
        elif kind == "string":
            self.editor = QtGui.QLineEdit()
            if spec.get("pattern"):
                self.editor.setPlaceholderText("#RRGGBB" if "#" in spec["pattern"] else "")
            self.editor.textEdited.connect(self._edited)
        elif kind == "list" and items.get("type") in ("number", "integer"):
            self.editor = QtGui.QLineEdit()
            self.editor.setPlaceholderText("e.g. 2, 1 — empty for equal")
            self.editor.textEdited.connect(self._edited)
        elif self.name == "layers" and items.get("type") == "object":
            self.editor = LayersEditor()
            self.editor.changed.connect(self._edited)
        elif self.name == "stack" and items.get("type") == "object":
            self.editor = StackEditor()
            self.editor.changed.connect(self._edited)
        else:
            self.editor = QtGui.QPlainTextEdit()
            self.editor.setProperty("code", True)
            self.editor.setTabChangesFocus(True)
            self.editor.setFixedHeight(56)
            self.editor.setPlaceholderText("JSON")
            self.editor.textChanged.connect(self._edited)
        self.editor.setAccessibleName(spec["label"])
        tip = spec.get("description") or ""
        self.editor.setToolTip(tip)
        self.caption = label(spec["label"], "caption")
        self.caption.setToolTip(tip)
        self.caption.setBuddy(self.editor)
        self.marker = QtGui.QLabel("●")
        self.marker.setProperty("role", "ok")
        self.marker.setToolTip(
            "Changed from the element's value" if editing else "Changed from the family's value"
        )
        self.marker.setFixedWidth(10)
        self.reset = button(
            icon="refresh", variant="ghost", small=True, tip=f"Reset {spec['label']}"
        )
        self.reset.clicked.connect(self.restore)
        self.error = label("", "error", wrap=True)
        self.error.hide()
        self.set_value(base.get(self.name))

    def value(self):
        """The current value; ValueError for text that does not parse."""
        kind, editor = self.spec["type"], self.editor
        if kind in ("number", "integer"):
            if self.spec.get("nullable") and editor.value() == editor.minimum():
                return None
            return editor.value()
        if kind == "bool":
            return editor.isChecked()
        if kind == "enum":
            return editor.currentData()
        if isinstance(editor, (LayersEditor, StackEditor, IdChecklist, ProfileField)):
            return editor.value()
        if isinstance(editor, QtGui.QLineEdit) and kind == "string":
            text = editor.text().strip()
            return None if not text and self.spec.get("nullable") else text
        if isinstance(editor, QtGui.QLineEdit):
            values = logic.parse_number_list(editor.text(), self.spec["items"]["type"] == "integer")
            return None if not values and self.spec.get("nullable") else values
        text = editor.toPlainText().strip()
        if not text:
            return None if self.spec.get("nullable") else self.spec.get("default")
        try:
            return json.loads(text)
        except ValueError:
            raise ValueError("Not valid JSON") from None

    def set_value(self, value):
        editor = self.editor
        editor.blockSignals(True)
        kind = self.spec["type"]
        if kind in ("number", "integer"):
            editor.setValue(editor.minimum() if value is None else value)
        elif kind == "bool":
            editor.setChecked(bool(value))
        elif kind == "enum":
            editor.setCurrentIndex(max(0, editor.findData(value)))
        elif isinstance(editor, (LayersEditor, StackEditor, IdChecklist, ProfileField)):
            editor.set_value(value)
        elif isinstance(editor, QtGui.QLineEdit):
            text = (value or "") if kind == "string" else logic.format_number_list(value)
            editor.setText(text)
            editor.setCursorPosition(0)  # show the start of long values, not the end
        else:
            editor.setPlainText("" if value is None else json.dumps(value))
        editor.blockSignals(False)
        self._mark()

    def restore(self):
        self.set_value(self.base.get(self.name))
        self.changed.emit()

    def edited_to(self, value):
        """Set a value from outside the form (e.g. the Profiles mode) as a user edit."""
        self.set_value(value)
        self.changed.emit()

    def _edited(self, *_):
        self._mark()
        self.changed.emit()

    def _mark(self):
        try:
            value, self.parse_error = self.value(), None
        except ValueError as exc:
            value, self.parse_error = object(), str(exc)
        modified = value != self.base.get(self.name)
        self.marker.setText("●" if modified else "")
        self.reset.setVisible(modified)
        set_prop(self.caption, "role", "caption-changed" if modified else "caption")

    def show_errors(self, messages):
        messages = ([self.parse_error] if self.parse_error else []) + list(messages or [])
        self.error.setText("\n".join(messages))
        self.error.setVisible(bool(messages))
        set_prop(self.editor, "invalid", bool(messages))


ROLE_STYLE = {
    # role: (fill token or None, alpha, line token, width, dash)
    "frame": ("card", 255, "text", 1.2, False),
    "sash": ("sunken", 255, "text", 1.0, False),
    "leaf": ("card", 255, "text", 1.0, False),
    "sidelight": ("card", 255, "text", 1.0, False),
    "glass": ("accent", 48, "muted", 0.8, False),
    "bar": ("card", 255, "text", 0.8, False),
    "panel": ("sunken", 255, "muted", 0.8, False),
    "sill": ("sunken", 255, "text", 1.0, False),
    "swing": (None, 0, "muted", 1.0, False),
    "deck": ("warn_soft", 255, "text", 1.2, False),
    "frame-plan": (None, 0, "text", 1.0, False),
    "railing": ("text", 255, "text", 1.6, False),
    "baluster": ("muted", 255, "muted", 0.6, False),
    "handrail": ("warn", 200, "text", 0.8, False),
    "fixing": ("muted", 255, "text", 0.8, False),
    "wall": (None, 0, "text", 4.0, False),
    "facade": (None, 0, "faint", 1.0, True),
    "layer": ("sunken", 255, "text", 1.0, False),
    "profile": ("accent_soft", 255, "accent", 1.6, False),
    "void": ("surface", 255, "accent", 1.2, True),
    "path": (None, 0, "danger", 1.2, False),
    "roof": ("sunken", 255, "text", 1.2, False),
}
LAYER_FILLS = ("warn_soft", "accent_soft", "sunken", "card")


class FamilyPreview(QtGui.QWidget):
    """Draws one preview view (logic.family_preview), fitted to the widget, y up. Click, then
    scroll to zoom; drag to pan; double-click to fit again."""

    def __init__(self):
        super().__init__()
        self.view = None
        self.message = ""
        self.theme = LIGHT
        self.viewport = logic.Viewport()
        self.user_view = False
        self.tall = False
        self.drag = None
        self.setMinimumHeight(180)
        self.setFocusPolicy(Qt.ClickFocus)
        policy = QtGui.QSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAccessibleName("Family preview")
        self.setToolTip("Click, then scroll to zoom; drag to pan; double-click to fit")

    def set_view(self, view, message=""):
        self.view, self.message = view, message
        self.updateGeometry()
        self.update()

    def set_tall(self, tall):
        self.tall = tall
        self.user_view = False
        self.updateGeometry()
        self.update()

    def fit(self, update=True):
        if self.view:
            labels = any(s["type"] == "label" for s in self.view["shapes"])
            x0, y0, x1, y1 = self.view["bounds"]
            # Room on the right for layer labels, below for the caption line.
            width = self.width() - (100 if labels else 0)
            self.viewport.fit([x0, y0, x1, y1], width, self.height() - 14, margin=18)
        self.user_view = False
        if update:
            self.update()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        if not self.view:
            return 180
        x0, y0, x1, y1 = self.view["bounds"]
        ratio = (y1 - y0) / max(1e-6, x1 - x0)
        tallest = 640 if self.tall else 340
        return int(min(tallest, max(180 if not self.tall else 420, (width - 32) * ratio + 40)))

    def sizeHint(self):
        return QtCore.QSize(360, self.heightForWidth(360))

    def mousePressEvent(self, event):
        self.drag = event.pos()

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            delta = event.pos() - self.drag
            self.viewport.pan(delta.x(), delta.y())
            self.drag = event.pos()
            self.user_view = True
            self.update()

    def mouseReleaseEvent(self, event):
        self.drag = None

    def mouseDoubleClickEvent(self, event):
        self.fit()

    def wheelEvent(self, event):
        if not self.hasFocus() or not self.view:
            event.ignore()  # the page scrolls until the preview is clicked
            return
        position = event.position() if hasattr(event, "position") else event.posF()
        self.viewport.zoom(1.0015 ** event.angleDelta().y(), position.x(), position.y())
        self.user_view = True
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        t = self.theme
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QtGui.QPen(QtGui.QColor(t["border"]), 1))
        painter.setBrush(QtGui.QColor(t["sunken"]))
        painter.drawRoundedRect(rect, 10, 10)
        if not self.view:
            painter.setPen(QtGui.QColor(t["muted"]))
            painter.drawText(
                rect.adjusted(16, 16, -16, -16),
                int(Qt.AlignCenter | Qt.TextWordWrap),
                self.message or "No preview",
            )
            return
        x0, y0, x1, y1 = self.view["bounds"]
        if not self.user_view:
            self.fit(update=False)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(rect, 10, 10)
        painter.setClipPath(clip)

        def point(p):
            return QtCore.QPointF(*self.viewport.to_screen(p))

        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        for shape in self.view["shapes"]:
            role = shape["role"]
            fill, alpha, line, width, dash = ROLE_STYLE.get(role, ("card", 255, "text", 1, False))
            if role == "layer":
                fill = LAYER_FILLS[shape.get("index", 0) % len(LAYER_FILLS)]
            pen = QtGui.QPen(QtGui.QColor(t[line]), width)
            if dash or shape.get("dash"):
                pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            if fill:
                color = QtGui.QColor(t[fill])
                color.setAlpha(alpha)
                painter.setBrush(color)
            else:
                painter.setBrush(Qt.NoBrush)
            if shape["type"] == "rect":
                x, y, w, h = shape["rect"]
                painter.drawRect(QtCore.QRectF(point((x, y + h)), point((x + w, y))))
            elif shape["type"] == "poly":
                polygon = QtGui.QPolygonF([point(p) for p in shape["points"]])
                if shape.get("closed", True):
                    painter.drawPolygon(polygon)
                else:
                    painter.drawPolyline(polygon)
            else:
                painter.setPen(QtGui.QColor(t["muted"]))
                at = point(shape["at"])
                painter.drawText(at + QtCore.QPointF(4, 4), shape["text"])
        painter.setPen(QtGui.QColor(t["muted"]))
        size = f"{x1 - x0:,.0f} × {y1 - y0:,.0f} mm".replace(",", " ")
        painter.drawText(rect.adjusted(12, 0, -12, -8), int(Qt.AlignRight | Qt.AlignBottom), size)
        painter.drawText(
            rect.adjusted(12, 0, -12, -8), int(Qt.AlignLeft | Qt.AlignBottom), self.view["title"]
        )


class FamilyRow(QtGui.QFrame):
    def __init__(self, row):
        super().__init__()
        self.row = row
        self.setProperty("row", "project")
        self.setCursor(Qt.PointingHandCursor)
        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 8, 6)
        layout.setSpacing(6)
        text = QtGui.QVBoxLayout()
        text.setSpacing(0)
        self.title = ElidedLabel(row["title"], role="value")
        meta = row["id"] + (f" · rev {row['revision']}" if row["revision"] is not None else "")
        self.meta = ElidedLabel(meta, role="small")
        text.addWidget(self.title)
        text.addWidget(self.meta)
        layout.addLayout(text, 1)
        if row["status"]:
            status = chip(
                row["status"].capitalize(), "ok" if row["status"] == "reference" else "warn"
            )
            status.setToolTip(
                "Supplier reference: published facts are separated from modelling assumptions"
                if row["status"] == "reference"
                else "Concept: dimensions are editable design parameters, not supplier data"
            )
            layout.addWidget(status, 0, Qt.AlignVCenter)
        source = chip("Custom" if row["source"] == "custom" else "Built-in", "neutral")
        layout.addWidget(source, 0, Qt.AlignVCenter)
        self.setAccessibleName(f"{row['title']}, {row['kind']}, {source.text()}")


class Section(QtGui.QWidget):
    """A titled, collapsible group of form rows; the header shows how many values changed."""

    def __init__(self, title, advanced=False, expanded=True):
        super().__init__()
        self.title = title
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(4)
        self.header = QtGui.QToolButton()
        self.header.setProperty("section", True)
        self.header.setCheckable(True)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setText(title + ("  ·  advanced" if advanced else ""))
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
        self.header.setAccessibleName(f"{title} section")
        self.count = chip("", "ok")
        self.count.hide()
        layout.addLayout(hbox(self.header, self.count, spacing=6))
        self.body = QtGui.QWidget()
        self.grid = QtGui.QGridLayout(self.body)
        self.grid.setContentsMargins(0, 0, 0, 4)
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(4)
        self.grid.setColumnStretch(2, 1)
        self.grid.setColumnMinimumWidth(1, 96)
        layout.addWidget(self.body)
        self.header.toggled.connect(self.set_open)
        self.set_open(expanded)

    def set_open(self, expanded):
        self.header.blockSignals(True)
        self.header.setChecked(expanded)
        self.header.blockSignals(False)
        self.body.setVisible(expanded)
        self.header.setProperty("iconName", "chevron-down" if expanded else "chevron-right")
        studio = find_studio(self)
        if studio:
            studio.paint_icon(self.header)

    def set_changed(self, count):
        self.count.setText(f"{count} changed")
        self.count.setVisible(bool(count))
        if count and not self.header.isChecked():
            self.set_open(True)

    def add_row(self, row):
        line = self.grid.rowCount()
        self.grid.addWidget(row.marker, line, 0, Qt.AlignVCenter)
        if row.spec["type"] == "bool":
            self.grid.addWidget(row.editor, line, 1, 1, 2)
            row.caption.hide()
        else:
            self.grid.addWidget(row.caption, line, 1, Qt.AlignVCenter)
            self.grid.addWidget(row.editor, line, 2)
        self.grid.addWidget(row.reset, line, 3, Qt.AlignVCenter)
        self.grid.addWidget(row.error, line + 1, 1, 1, 3)


class IdChecklist(QtGui.QListWidget):
    """Pick element IDs from a project, e.g. the roofs and sweeps that cap a wall."""

    changed = QtCore.Signal()

    def __init__(self, choices):
        super().__init__()
        self.setProperty("checklist", True)
        for value, text in choices:
            item = QtGui.QListWidgetItem(text)
            item.setData(Qt.UserRole, value)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.addItem(item)
        rows = max(1, min(5, len(choices)))
        self.setFixedHeight(rows * 26 + 8)
        self.itemChanged.connect(lambda _: self.changed.emit())

    def value(self):
        return [
            self.item(i).data(Qt.UserRole)
            for i in range(self.count())
            if self.item(i).checkState() == Qt.Checked
        ]

    def set_value(self, values):
        self.blockSignals(True)
        known = {self.item(i).data(Qt.UserRole) for i in range(self.count())}
        for value in values or []:
            if value not in known:  # keep a listed ID even if the project no longer has it
                item = QtGui.QListWidgetItem(f"{value} · missing")
                item.setData(Qt.UserRole, value)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                self.addItem(item)
        for i in range(self.count()):
            item = self.item(i)
            checked = item.data(Qt.UserRole) in (values or [])
            item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.blockSignals(False)


class ProfileField(QtGui.QWidget):
    """A profile or its voids in the family form: a summary and a link to the Profiles mode."""

    changed = QtCore.Signal()
    edit = QtCore.Signal()

    def __init__(self, voids=False):
        super().__init__()
        self.voids = voids
        self.data = []
        self.summary = label("", "small", wrap=True)
        self.summary.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Preferred)
        self.open = button("Edit in Profiles", "polygon", "ghost", small=True)
        self.open.clicked.connect(self.edit.emit)
        self.open.setVisible(not voids)
        self.setLayout(hbox(self.summary, self.open, spacing=4))

    def value(self):
        return [[list(p) for p in ring] for ring in self.data] if self.voids else self.data

    def set_value(self, value):
        if self.voids:
            self.data = [logic_profiles().tidy(ring) for ring in value or []]
            self.summary.setText(
                f"{len(self.data)} void{'s' if len(self.data) != 1 else ''}"
                if self.data
                else "No voids"
            )
            return
        self.data = logic_profiles().tidy(value or [])
        if len(self.data) >= 3:
            m = logic_profiles().metrics(self.data)
            self.summary.setText(
                f"{len(self.data)} vertices · {m['width_mm']:g} × {m['height_mm']:g} mm"
            )
        else:
            self.summary.setText("No profile yet")


def logic_profiles():
    from tetragon import profiles

    return profiles


class ProfileCanvas(QtGui.QWidget):
    """Edit a profile's outline and voids on an mm grid: drag vertices with snapping, click an
    edge to add one, Delete to remove it. Click first, then scroll to zoom; drag empty space
    or use the middle button to pan; double-click to fit. The origin is the sweep path."""

    moved = QtCore.Signal()
    committed = QtCore.Signal()
    picked = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.rings = [[]]
        self.active = 0
        self.vertex = None
        self.snap = 5
        self.problems = []
        self.view = logic.Viewport()
        self.user_view = False
        self.theme = LIGHT
        self.drag = None
        self.tall = False
        self.setMinimumHeight(280)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Profile canvas")
        self.setToolTip(
            "Drag a vertex to move it; click an edge to add one; Delete removes the selected "
            "vertex; arrow keys nudge it. Click, then scroll to zoom; drag to pan; "
            "double-click to fit."
        )
        self.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
        self.set_tall(False)

    def set_tall(self, tall):
        self.tall = tall
        self.setFixedHeight(520 if tall else 300)
        self.user_view = False
        QtCore.QTimer.singleShot(0, self.fit)

    def set_rings(self, rings, problems=(), refit=False):
        self.rings = [[list(p) for p in ring] for ring in rings]
        self.problems = list(problems)
        self.active = min(self.active, len(self.rings) - 1)
        if self.vertex is not None and self.vertex >= len(self.rings[self.active]):
            self.vertex = None
        if refit or not self.user_view:
            self.fit()
        self.update()

    def bounds(self):
        points = [p for ring in self.rings for p in ring] + [[0, 0]]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        pad = max(10, 0.12 * max(max(xs) - min(xs), max(ys) - min(ys)))
        return [min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad]

    def fit(self):
        if self.width() > 40:
            self.view.fit(self.bounds(), self.width(), self.height(), margin=28)
        self.user_view = False
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.user_view:
            self.fit()

    def world(self, pos):
        return list(self.view.to_world(pos.x(), pos.y()))

    def snapped(self, pos):
        x, y = self.world(pos)
        profiles = logic_profiles()
        if self.snap:
            return profiles.snap_point([x, y], self.snap)
        return [round(x, 1) + 0.0, round(y, 1) + 0.0]

    def hit(self, pos):
        """("vertex", ring, index) or ("edge", ring, index, foot) under the cursor, or None."""
        profiles = logic_profiles()
        p, tolerance = self.world(pos), 8 / self.view.scale
        order = [self.active] + [i for i in range(len(self.rings)) if i != self.active]
        for ring in order:
            index = profiles.nearest_vertex(self.rings[ring], p, tolerance)
            if index is not None:
                return ("vertex", ring, index)
        ring = self.rings[self.active]
        if len(ring) >= 2:
            edge = profiles.nearest_edge(ring, p, 6 / self.view.scale)
            if edge:
                return ("edge", self.active, edge[0], edge[1])
        return None

    # input
    def mousePressEvent(self, event):
        self.setFocus()
        if event.button() != Qt.LeftButton:
            self.drag = ("pan", event.pos())
            return
        target = self.hit(event.pos())
        if target and target[0] == "vertex":
            _, self.active, self.vertex = target
            self.drag = ("vertex", [list(p) for p in self.rings[self.active]])
            self.picked.emit()
        elif target:
            _, ring, edge, foot = target
            profiles = logic_profiles()
            point = profiles.snap_point(foot, self.snap) if self.snap else foot
            self.rings[ring] = profiles.insert_vertex(self.rings[ring], edge, point)
            self.active, self.vertex = ring, edge + 1
            self.drag = ("vertex", None)  # inserting already changed the ring
            self.picked.emit()
            self.moved.emit()
        else:
            self.vertex = None
            self.picked.emit()
            self.drag = ("pan", event.pos())
        self.update()

    def mouseMoveEvent(self, event):
        if self.drag and self.drag[0] == "vertex" and self.vertex is not None:
            point = self.snapped(event.pos())
            if point != self.rings[self.active][self.vertex]:
                self.rings[self.active][self.vertex] = point
                self.moved.emit()
                self.update()
            return
        if self.drag and self.drag[0] == "pan":
            delta = event.pos() - self.drag[1]
            self.view.pan(delta.x(), delta.y())
            self.drag = ("pan", event.pos())
            self.user_view = True
            self.update()
            return
        target = self.hit(event.pos())
        self.setCursor(
            Qt.SizeAllCursor
            if target and target[0] == "vertex"
            else Qt.CrossCursor
            if target
            else Qt.OpenHandCursor
        )

    def mouseReleaseEvent(self, event):
        drag, self.drag = self.drag, None
        if drag and drag[0] == "vertex" and (drag[1] is None or drag[1] != self.rings[self.active]):
            self.committed.emit()

    def mouseDoubleClickEvent(self, event):
        if not self.hit(event.pos()):
            self.fit()

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()  # let the page scroll until the canvas is clicked
            return
        delta = event.angleDelta().y()
        position = event.position() if hasattr(event, "position") else event.posF()
        self.view.zoom(1.0015**delta, position.x(), position.y())
        self.user_view = True
        self.update()

    def keyPressEvent(self, event):
        if event.matches(QtGui.QKeySequence.Undo) or event.matches(QtGui.QKeySequence.Redo):
            event.ignore()  # the editor owns undo and redo
            return
        key = event.key()
        ring = self.rings[self.active]
        if self.vertex is not None and key in (Qt.Key_Delete, Qt.Key_Backspace):
            if len(ring) > 3:
                self.rings[self.active] = logic_profiles().remove_vertex(ring, self.vertex)
                self.vertex = min(self.vertex, len(self.rings[self.active]) - 1)
                self.committed.emit()
                self.update()
            return
        steps = {
            Qt.Key_Left: (-1, 0),
            Qt.Key_Right: (1, 0),
            Qt.Key_Up: (0, 1),
            Qt.Key_Down: (0, -1),
        }
        if self.vertex is not None and key in steps:
            step = self.snap or 1
            dx, dy = steps[key]
            x, y = ring[self.vertex]
            ring[self.vertex] = [round(x + dx * step, 1) + 0.0, round(y + dy * step, 1) + 0.0]
            self.committed.emit()
            self.update()
            return
        if key == Qt.Key_Escape:
            self.vertex = None
            self.picked.emit()
            self.update()
            return
        if key == Qt.Key_F:
            self.fit()
            return
        super().keyPressEvent(event)

    # drawing
    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        t = self.theme
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(rect, 10, 10)
        painter.setClipPath(clip)
        painter.fillRect(rect, QtGui.QColor(t["sunken"]))
        view = self.view
        step = logic.grid_step(view.scale, 14)
        x0, y1 = view.to_world(0, 0)
        x1, y0 = view.to_world(self.width(), self.height())
        minor, major = QtGui.QColor(t["border"]), QtGui.QColor(t["border_strong"])
        i = math.floor(x0 / step)
        while i * step <= x1:
            sx, _ = view.to_screen((i * step, 0))
            painter.setPen(QtGui.QPen(major if i % 5 == 0 else minor, 1))
            painter.drawLine(QtCore.QPointF(sx, 0), QtCore.QPointF(sx, self.height()))
            i += 1
        j = math.floor(y0 / step)
        while j * step <= y1:
            _, sy = view.to_screen((0, j * step))
            painter.setPen(QtGui.QPen(major if j % 5 == 0 else minor, 1))
            painter.drawLine(QtCore.QPointF(0, sy), QtCore.QPointF(self.width(), sy))
            j += 1
        bad_rings = {
            p["ring"]
            for p in self.problems
            if p["code"] in ("void-outside", "void-overlap", "count", "area", "range")
        }
        bad_edges = {
            (p["ring"], e)
            for p in self.problems
            if p["code"] in ("crossing", "short")
            for e in p["edges"]
        }
        bad_vertices = {
            (p["ring"], v) for p in self.problems if p["code"] == "duplicate" for v in p["vertices"]
        }

        def point(p):
            return QtCore.QPointF(*view.to_screen(p))

        danger = QtGui.QColor(t["danger"])
        for index, ring in enumerate(self.rings):
            if len(ring) < 2:
                continue
            key = None if index == 0 else index - 1
            polygon = QtGui.QPolygonF([point(p) for p in ring])
            if index == 0:
                fill = QtGui.QColor(t["accent"])
                fill.setAlpha(46)
                pen = QtGui.QPen(QtGui.QColor(t["accent"]), 1.6)
            else:
                fill = QtGui.QColor(t["sunken"])
                pen = QtGui.QPen(QtGui.QColor(t["accent"]), 1.3, Qt.DashLine)
            if key in bad_rings:
                pen.setColor(danger)
            painter.setPen(pen)
            painter.setBrush(fill)
            painter.drawPolygon(polygon)
            for edge in range(len(ring)):
                if (key, edge) in bad_edges:
                    painter.setPen(QtGui.QPen(danger, 3))
                    painter.drawLine(point(ring[edge]), point(ring[(edge + 1) % len(ring)]))
        # The sweep path runs through the origin, into the screen.
        o = point((0, 0))
        painter.setPen(QtGui.QPen(danger, 1.4))
        painter.drawLine(o + QtCore.QPointF(-16, 0), o + QtCore.QPointF(16, 0))
        painter.drawLine(o + QtCore.QPointF(0, -16), o + QtCore.QPointF(0, 16))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(o, 5, 5)
        for index, ring in enumerate(self.rings):
            key = None if index == 0 else index - 1
            for v, p in enumerate(ring):
                c = point(p)
                selected = index == self.active and v == self.vertex
                size = 9 if selected else 7 if index == self.active else 5
                square = QtCore.QRectF(c.x() - size / 2, c.y() - size / 2, size, size)
                bad = (key, v) in bad_vertices
                painter.setPen(QtGui.QPen(danger if bad else QtGui.QColor(t["accent"]), 1.4))
                painter.setBrush(QtGui.QColor(t["accent"] if selected else t["card"]))
                painter.drawRect(square)
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(QtGui.QColor(t["muted"]))
        inner = rect.adjusted(10, 8, -10, -8)
        painter.drawText(
            inner,
            int(Qt.AlignLeft | Qt.AlignTop),
            "Origin ⊕ = sweep path · +x left of the path direction · +y up",
        )
        painter.drawText(inner, int(Qt.AlignLeft | Qt.AlignBottom), f"Grid {step:g} mm")
        painter.setClipping(False)
        painter.setPen(QtGui.QPen(QtGui.QColor(t["border"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 10, 10)


class ProfileEditor(QtGui.QWidget):
    """The Profiles mode: canvas, vertex table, generators, transforms, undo and redo, saving
    a sweep, cornice or gutter family and creating a sweep in the current project."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.studio = page.studio
        self.target = None  # (outline row, voids row) when opened from a family form
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        top = QtGui.QHBoxLayout()
        top.setSpacing(6)
        self.title = ElidedLabel("Profile", role="title")
        self.state_chip = chip("", "neutral")
        self.undo_button = button(icon="undo", variant="ghost", tip="Undo (⌘Z)", slot=self.undo)
        self.redo_button = button(icon="redo", variant="ghost", tip="Redo (⇧⌘Z)", slot=self.redo)
        top.addWidget(self.title, 1)
        top.addWidget(self.state_chip, 0, Qt.AlignVCenter)
        top.addWidget(self.undo_button)
        top.addWidget(self.redo_button)
        layout.addLayout(top)
        self.from_family = label("", "small", wrap=True)
        self.from_family.hide()
        layout.addWidget(self.from_family)

        self.canvas = ProfileCanvas()
        self.canvas.moved.connect(lambda: self.refresh(push=False))
        self.canvas.committed.connect(lambda: self.refresh(push=True))
        self.canvas.picked.connect(self.sync_selection)
        layout.addWidget(self.canvas)
        self.snap_buttons = []
        snap_row = QtGui.QHBoxLayout()
        snap_row.setSpacing(0)
        snap_row.addWidget(label("Snap ", "caption"))
        for index, (text, value) in enumerate((("Off", 0), ("1", 1), ("5", 5), ("10 mm", 10))):
            tab = button(text)
            tab.setProperty(
                "segment", "first" if index == 0 else "last" if index == 3 else "middle"
            )
            tab.setCheckable(True)
            tab.setChecked(value == 5)
            tab.setAccessibleName(f"Snap {text}")
            tab.clicked.connect(lambda _=False, v=value: self.set_snap(v))
            snap_row.addWidget(tab)
            self.snap_buttons.append((value, tab))
        snap_row.addStretch(1)
        snap_row.addWidget(
            button(icon="fit", variant="ghost", tip="Fit the profile (F)", slot=self.canvas.fit)
        )
        self.tall_button = button(
            icon="expand", variant="ghost", tip="Taller canvas", slot=self.toggle_tall
        )
        snap_row.addWidget(self.tall_button)
        layout.addLayout(snap_row)
        self.metrics = label("", "small", wrap=True)
        self.check = label("", "small", wrap=True)
        layout.addWidget(self.metrics)
        layout.addWidget(self.check)

        rings, ring_layout = card(spacing=6)
        self.ring = QtGui.QComboBox()
        self.ring.setAccessibleName("Ring to edit")
        self.ring.currentIndexChanged.connect(self.choose_ring)
        ring_layout.addLayout(
            hbox(
                label("Editing", "caption"),
                self.ring,
                button("Add void", "plus", "ghost", small=True, slot=self.add_void),
                button("Remove", variant="ghost", small=True, slot=self.remove_void),
                spacing=6,
            )
        )
        self.table = QtGui.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["x mm", "y mm"])
        self.table.horizontalHeader().setSectionResizeMode(QtGui.QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setFixedHeight(170)
        self.table.setAccessibleName("Vertices of the ring being edited")
        self.table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        self.table.itemChanged.connect(self.table_edited)
        self.table.itemSelectionChanged.connect(self.table_selected)
        ring_layout.addWidget(self.table)
        vertex_row = hbox(
            label("Click an edge on the canvas to add a vertex.", "faint", wrap=True),
            button("Delete vertex", variant="ghost", small=True, slot=self.delete_vertex),
        )
        vertex_row.setStretch(0, 1)
        ring_layout.addLayout(vertex_row)
        layout.addWidget(rings)

        generators, gen_layout = card(spacing=6)
        gen_layout.addWidget(label("Generate", "heading"))
        self.generator = QtGui.QComboBox()
        self.generator.setAccessibleName("Profile generator")
        profiles = logic_profiles()
        for name in profiles.GENERATORS:
            self.generator.addItem(profiles.GENERATOR_TITLES[name], name)
        self.generator.currentIndexChanged.connect(lambda _: self.build_generator())
        gen_layout.addWidget(self.generator)
        self.gen_form = QtGui.QFormLayout()
        self.gen_form.setSpacing(6)
        self.gen_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        gen_layout.addLayout(self.gen_form)
        self.gen_error = label("", "error", wrap=True)
        self.gen_error.hide()
        gen_layout.addWidget(self.gen_error)
        gen_layout.addLayout(
            hbox(None, button("Replace profile", "refresh", small=True, slot=self.generate))
        )
        layout.addWidget(generators)
        self.gen_inputs = {}

        transforms, tr_layout = card(spacing=6)
        tr_layout.addWidget(label("Transform", "heading"))
        tr_layout.addLayout(
            hbox(
                button(
                    "Mirror ↔",
                    small=True,
                    tip="Mirror left–right",
                    slot=lambda: self.transform("mirror_x"),
                ),
                button(
                    "Mirror ↕",
                    small=True,
                    tip="Mirror up–down",
                    slot=lambda: self.transform("mirror_y"),
                ),
                button(
                    "Rotate 90°",
                    small=True,
                    tip="Rotate anticlockwise",
                    slot=lambda: self.transform("rotate"),
                ),
                None,
                spacing=6,
            )
        )
        self.corner = QtGui.QComboBox()
        self.corner.setAccessibleName("Corner to move onto the path")
        for corner in profiles.CORNERS:
            self.corner.addItem(corner.replace("-", " ").capitalize(), corner)
        tr_layout.addLayout(
            hbox(
                label("Origin to", "caption"),
                self.corner,
                button("Move", small=True, slot=lambda: self.transform("origin")),
                spacing=6,
            )
        )
        self.dx = number_box({"type": "number", "unit": "mm"}, 0)
        self.dy = number_box({"type": "number", "unit": "mm"}, 0)
        self.dx.setAccessibleName("Move along x")
        self.dy.setAccessibleName("Move along y")
        tr_layout.addLayout(
            hbox(
                label("Move by", "caption"),
                self.dx,
                self.dy,
                button("Move", small=True, slot=lambda: self.transform("translate")),
                spacing=6,
            )
        )
        layout.addWidget(transforms)

        self.use_button = button("Use in family", "check", "primary", slot=self.use_in_family)
        self.use_button.hide()
        self.save_button = button(
            "Save as family…", tip="Save a sweep, cornice or gutter family", slot=self.save
        )
        self.create_button = button(
            "Create in project…", "plus", tip="Sweep this profile along a path", slot=self.create
        )
        layout.addLayout(
            hbox(self.use_button, self.save_button, self.create_button, None, spacing=6)
        )
        self.banner = Banner()
        layout.addWidget(self.banner)
        layout.addStretch(1)

        for keys, slot in (
            (QtGui.QKeySequence.Undo, self.undo),
            (QtGui.QKeySequence.Redo, self.redo),
        ):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(keys), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        self.build_generator()
        self.load(profiles.stepped_cornice(), [])

    def keyPressEvent(self, event):
        # Shortcuts need an active window; key events reach here from the focused canvas too.
        if event.matches(QtGui.QKeySequence.Undo):
            self.undo()
        elif event.matches(QtGui.QKeySequence.Redo):
            self.redo()
        else:
            super().keyPressEvent(event)

    # state
    def state(self):
        return [[list(p) for p in ring] for ring in self.canvas.rings]

    def load(self, outline, voids, title="Profile", target=None):
        profiles = logic_profiles()
        rings = [profiles.tidy(outline)] + [profiles.tidy(v) for v in voids]
        self.history = profiles.History(rings)
        self.target = target
        self.title.setText(title)
        self.use_button.setVisible(target is not None)
        self.from_family.setVisible(target is not None)
        if target is not None:
            self.from_family.setText(
                "Editing the profile of the family in the form. Use in family returns it there; "
                "nothing is saved until you save or insert the family."
            )
        self.canvas.active, self.canvas.vertex = 0, None
        self.apply_state(rings, refit=True)

    def apply_state(self, rings, refit=False):
        profiles = logic_profiles()
        outline, voids = rings[0], rings[1:]
        problems = profiles.diagnose(outline, voids)
        self.canvas.set_rings(rings, problems, refit)
        self.fill_rings()
        self.fill_table()
        self.show_status(outline, voids, problems)

    def refresh(self, push):
        rings = self.state()
        if push:
            self.history.push(rings)
        self.apply_state(rings)

    def show_status(self, outline, voids, problems):
        profiles = logic_profiles()
        verdict = profiles.validate(outline, voids)
        if len(outline) >= 3:
            m = profiles.metrics(outline, voids)
            self.metrics.setText(
                f"{m['width_mm']:g} × {m['height_mm']:g} mm · area "
                f"{m['area_mm2']:,.0f} mm² · {len(outline)} vertices".replace(",", " ")
                + (f" · {len(voids)} void{'s' if len(voids) != 1 else ''}" if voids else "")
            )
        warnings = [p for p in problems if p.get("warning")]
        if verdict is None:
            set_chip(self.state_chip, "Valid", "ok")
            self.check.setText(
                "✓ The build accepts this profile."
                + (" It runs clockwise; that is allowed." if warnings else "")
            )
            set_prop(self.check, "role", "ok")
        else:
            set_chip(self.state_chip, "Invalid", "error")
            where = profiles.describe([p for p in problems if not p.get("warning")])
            # The located description leads; the build's own verdict stays visible.
            self.check.setText("✕ " + ("; ".join(where) or verdict) + f". Build: “{verdict}”")
            set_prop(self.check, "role", "error")
        self.undo_button.setEnabled(self.history.can_undo())
        self.redo_button.setEnabled(self.history.can_redo())
        self.save_button.setEnabled(verdict is None)
        self.create_button.setEnabled(verdict is None)
        self.use_button.setEnabled(verdict is None)

    def fill_rings(self):
        count = len(self.canvas.rings)
        names = ["Outline"] + [f"Void {i}" for i in range(1, count)]
        if [self.ring.itemText(i) for i in range(self.ring.count())] != names:
            self.ring.blockSignals(True)
            self.ring.clear()
            self.ring.addItems(names)
            self.ring.blockSignals(False)
        self.ring.blockSignals(True)
        self.ring.setCurrentIndex(self.canvas.active)
        self.ring.blockSignals(False)

    def fill_table(self):
        ring = self.canvas.rings[self.canvas.active]
        self.table.blockSignals(True)
        self.table.setRowCount(len(ring))
        for row, (x, y) in enumerate(ring):
            for column, value in enumerate((x, y)):
                self.table.setItem(row, column, QtGui.QTableWidgetItem(f"{value:g}"))
        self.table.blockSignals(False)
        self.sync_selection()

    def sync_selection(self):
        self.fill_rings()
        vertex = self.canvas.vertex
        self.table.blockSignals(True)
        if self.table.rowCount() != len(self.canvas.rings[self.canvas.active]):
            self.table.blockSignals(False)
            self.fill_table()
            return
        if vertex is None:
            self.table.clearSelection()
        else:
            self.table.selectRow(vertex)
        self.table.blockSignals(False)

    # edits
    def set_snap(self, value):
        self.canvas.snap = value
        for v, tab in self.snap_buttons:
            tab.setChecked(v == value)

    def toggle_tall(self):
        self.canvas.set_tall(not self.canvas.tall)

    def choose_ring(self, index):
        self.canvas.active, self.canvas.vertex = max(0, index), None
        self.fill_table()
        self.canvas.update()

    def table_edited(self, item):
        ring = self.canvas.rings[self.canvas.active]
        try:
            value = float(item.text().replace(",", "."))
            if not math.isfinite(value):
                raise ValueError
        except ValueError:
            self.fill_table()
            self.banner.show_message("warn", f"“{item.text()}” is not a number in mm.")
            return
        ring[item.row()][item.column()] = round(value, 1) + 0.0
        self.canvas.vertex = item.row()
        self.refresh(push=True)

    def table_selected(self):
        rows = self.table.selectionModel().selectedRows()
        self.canvas.vertex = rows[0].row() if rows else None
        self.canvas.update()

    def delete_vertex(self):
        ring = self.canvas.rings[self.canvas.active]
        if self.canvas.vertex is None:
            self.banner.show_message("info", "Select a vertex on the canvas or in the table first.")
            return
        if len(ring) <= 3:
            self.banner.show_message("warn", "A ring needs at least three vertices.")
            return
        self.canvas.rings[self.canvas.active] = logic_profiles().remove_vertex(
            ring, self.canvas.vertex
        )
        self.canvas.vertex = None
        self.refresh(push=True)

    def add_void(self):
        profiles = logic_profiles()
        outline = self.canvas.rings[0]
        (x0, y0), (x1, y1) = profiles.bbox(outline)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        half = max(1, min(x1 - x0, y1 - y0) / 8)
        square = [
            [cx - half, cy - half],
            [cx + half, cy - half],
            [cx + half, cy + half],
            [cx - half, cy + half],
        ]
        self.canvas.rings.append(profiles.tidy(square))
        self.canvas.active, self.canvas.vertex = len(self.canvas.rings) - 1, None
        self.refresh(push=True)

    def remove_void(self):
        if self.canvas.active == 0:
            self.banner.show_message("info", "Choose a void to remove; the outline stays.")
            return
        del self.canvas.rings[self.canvas.active]
        self.canvas.active, self.canvas.vertex = 0, None
        self.refresh(push=True)

    def undo(self):
        self.canvas.vertex = None
        self.apply_state(self.history.undo())

    def redo(self):
        self.canvas.vertex = None
        self.apply_state(self.history.redo())

    def transform(self, name):
        profiles = logic_profiles()
        rings = self.state()
        if name == "mirror_x":
            rings = [profiles.mirror_x(r) for r in rings]
        elif name == "mirror_y":
            rings = [profiles.mirror_y(r) for r in rings]
        elif name == "rotate":
            rings = [profiles.rotate90(r) for r in rings]
        elif name == "origin":
            outline, voids = profiles.origin_to(rings[0], self.corner.currentData(), rings[1:])
            rings = [outline] + voids
        else:
            rings = [profiles.translate(r, self.dx.value(), self.dy.value()) for r in rings]
        rings = [profiles.tidy(r) for r in rings]
        self.canvas.vertex = None
        self.history.push(rings)
        self.apply_state(rings, refit=True)

    def build_generator(self):
        profiles = logic_profiles()
        while self.gen_form.rowCount():
            self.gen_form.removeRow(0)
        self.gen_inputs = {}
        for key, text, default, low, high, kind in profiles.GENERATOR_PARAMS[
            self.generator.currentData()
        ]:
            if isinstance(kind, tuple):
                widget = QtGui.QComboBox()
                for choice in kind:
                    widget.addItem(choice.capitalize(), choice)
                widget.setCurrentIndex(kind.index(default))
            elif kind == "steps":
                widget = QtGui.QLineEdit("; ".join(f"{a:g} × {b:g}" for a, b in default))
                widget.setPlaceholderText("projection × height; …")
                widget.setToolTip(
                    "Courses from the bottom up: projection from the wall × course height, in mm"
                )
            else:
                widget = number_box(
                    {
                        "type": "integer" if kind == "int" else "number",
                        "min": low,
                        "max": high,
                        "unit": "mm" if kind == "mm" else None,
                    },
                    default,
                )
            widget.setAccessibleName(text)
            self.gen_form.addRow(label(text, "caption"), widget)
            self.gen_inputs[key] = (widget, kind)

    def generator_values(self):
        values = {}
        for key, (widget, kind) in self.gen_inputs.items():
            if isinstance(kind, tuple):
                values[key] = widget.currentData()
            elif kind == "steps":
                steps = []
                for part in widget.text().split(";"):
                    if part.strip():
                        a, _, b = part.replace("x", "×").partition("×")
                        steps.append([float(a), float(b)])
                values[key] = steps
            else:
                values[key] = widget.value()
        return values

    def generate(self):
        profiles = logic_profiles()
        try:
            outline = profiles.generate(self.generator.currentData(), **self.generator_values())
        except (ValueError, TypeError) as exc:
            self.gen_error.setText(str(exc) or "Check the generator values")
            self.gen_error.show()
            return
        self.gen_error.hide()
        rings = [profiles.tidy(outline)]
        self.canvas.active, self.canvas.vertex = 0, None
        self.history.push(rings)
        self.apply_state(rings, refit=True)

    # actions
    def use_in_family(self):
        outline_row, voids_row = self.target
        rings = self.state()
        outline_row.set_value(rings[0])
        if voids_row is not None:
            voids_row.set_value(rings[1:])
        self.page.set_mode("families")
        self.page.changed()
        self.page.banner.show_message(
            "success", "The edited profile is in the form; save or insert to keep it."
        )

    def save(self):
        listing = self.page.listing or {}
        dialog = SaveProfileDialog(
            self.studio,
            listing.get("custom") or {},
            set(listing.get("builtins") or {}),
            self.page.profile_defaults(),
        )
        if dialog.exec_() == QtGui.QDialog.Accepted:
            self.save_as(*dialog.values())

    def save_as(self, family_id, name, kind, material, color):
        rings = self.state()
        custom = (self.page.listing or {}).get("custom") or {}
        payload = logic.profile_family_payload(
            family_id, name, kind, rings[0], rings[1:], material, color
        )
        revision = custom[family_id]["revision"] if family_id in custom else None
        path = logic.studio_cache(self.studio.workspace) / "profile-family.json"
        write_private(path, json.dumps(payload))
        self.banner.show_message("loading", f"Saving {family_id}…", closable=False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data)
                return
            self.saved = data
            self.banner.show_message(
                "success",
                f"Saved {data['kind']} family {data['id']} (revision {data['revision']}).",
                "Show in Families",
                lambda: (self.page.set_mode("families"), self.page.refresh(select=data["id"])),
            )
            self.page.stale = True
            self.page.listing = None
            self.page.refresh()

        self.page.cli(logic.save_family_args(path, revision), done, key="profile-save")

    def create(self):
        project = self.studio.project
        if not project:
            self.banner.show_message(
                "warn", "Select a project first.", "Projects", lambda: self.studio.go("project")
            )
            return
        self.banner.show_message("loading", f"Reading {project['id']}…", closable=False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data, "Retry", self.create)
                return
            self.banner.hide()
            if not data["project"].get("storeys"):
                self.banner.show_message(
                    "warn", f"{project['id']} has no storeys to place a sweep on."
                )
                return
            rings = self.state()
            dialog = SweepDialog(
                self.studio, data["project"], rings[0], rings[1:], self.page.profile_defaults()
            )
            dialog.on_apply = lambda element: self.page.apply_element(
                data["project"], element, dialog, self.banner
            )
            self.sweep_dialog = dialog
            dialog.exec_()

        self.page.cli(["inspect", project["id"]], done, key="profile-inspect")


class SaveProfileDialog(QtGui.QDialog):
    def __init__(self, studio, custom, builtins, defaults):
        super().__init__(studio)
        self.setObjectName("TetragonStudioDialog")
        self.setWindowTitle("Save profile as family")
        self.setStyleSheet(stylesheet(studio.theme))
        self.setMinimumWidth(380)
        self.custom, self.builtins = custom, builtins
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        layout.addWidget(label("Save profile as family", "title"))
        layout.addWidget(
            label(
                "Stores the profile (rounded to 0.1 mm) and its voids in this workspace's family "
                "library. The path is chosen for each element.",
                "small",
                wrap=True,
            )
        )
        form = QtGui.QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.kind = QtGui.QComboBox()
        for kind in ("sweep", "cornice", "gutter"):
            self.kind.addItem(kind.capitalize(), kind)
        self.kind.setCurrentIndex(max(0, self.kind.findData(defaults.get("kind", "sweep"))))
        self.name = QtGui.QLineEdit(defaults.get("name", "Custom profile"))
        self.family_id = QtGui.QLineEdit(logic.slugify(self.name.text()))
        self.material = QtGui.QLineEdit(defaults.get("material", ""))
        self.material.setPlaceholderText("e.g. Zinc, Rendered masonry, Cumaru")
        self.color = QtGui.QLineEdit(defaults.get("display_color") or "")
        self.color.setPlaceholderText("#RRGGBB, optional")
        self.swatch = button(icon="sparkle", tip="Choose a display colour", slot=self.pick_color)
        for widget, name in (
            (self.kind, "Family kind"),
            (self.name, "Family name"),
            (self.family_id, "Family ID"),
            (self.material, "Material"),
            (self.color, "Display colour"),
        ):
            widget.setAccessibleName(name)
        self._auto = True
        self.name.textEdited.connect(self._name_edited)
        self.family_id.textEdited.connect(lambda _: self._id_edited())
        self.color.textEdited.connect(lambda _: self._validate())
        form.addRow(label("Kind", "caption"), self.kind)
        form.addRow(label("Name", "caption"), self.name)
        form.addRow(label("Family ID", "caption"), self.family_id)
        form.addRow(label("Material", "caption"), self.material)
        form.addRow(label("Display colour", "caption"), hbox(self.color, self.swatch, spacing=4))
        layout.addLayout(form)
        self.hint = label("", "small", wrap=True)
        layout.addWidget(self.hint)
        self.ok = button("Save", variant="primary", slot=self.accept)
        layout.addLayout(hbox(None, button("Cancel", variant="ghost", slot=self.reject), self.ok))
        studio.paint_icons(self)
        self._validate()

    def pick_color(self):
        color = QtGui.QColorDialog.getColor(QtGui.QColor(self.color.text() or "#8a8f98"), self)
        if color.isValid():
            self.color.setText(color.name())
            self._validate()

    def _name_edited(self, text):
        if self._auto:
            self.family_id.setText(logic.slugify(text))
        self._validate()

    def _id_edited(self):
        self._auto = False
        self._validate()

    def _validate(self):
        import re

        family_id, color = self.family_id.text(), self.color.text().strip()
        valid = logic.valid_project_id(family_id) and bool(self.name.text().strip())
        colour_ok = not color or bool(re.fullmatch(r"#[0-9a-fA-F]{6}", color))
        builtin = family_id in self.builtins
        existing = self.custom.get(family_id)
        self.ok.setEnabled(valid and colour_ok and not builtin)
        self.ok.setText(f"Update to revision {existing['revision'] + 1}" if existing else "Save")
        self.swatch.setStyleSheet(f"background: {color};" if colour_ok and color else "")
        self.hint.setText(
            "Built-in families cannot be replaced; choose a new ID."
            if builtin
            else "The display colour is #RRGGBB, e.g. #8a5a3c."
            if not colour_ok
            else f"{family_id} exists at revision {existing['revision']}; saving updates it."
            if existing and valid
            else ""
            if valid
            else "The ID starts with a letter and uses letters, digits, - or _."
        )
        self.hint.setVisible(bool(self.hint.text()))

    def values(self):
        return (
            self.family_id.text(),
            self.name.text().strip(),
            self.kind.currentData(),
            self.material.text(),
            self.color.text().strip() or None,
        )


class ApplyDialog(QtGui.QDialog):
    """A placement dialog that applies its batch itself and stays open when it fails, with the
    error under the input it names. `on_apply(element)` starts the batch; the page reports
    back through `applied()` or `failed(message)`."""

    def setup(self, studio, title):
        self.setObjectName("TetragonStudioDialog")
        self.setWindowTitle(title)
        self.setStyleSheet(stylesheet(studio.theme))
        self.setMinimumWidth(400)
        self.on_apply = None
        self.outcome = None
        self.errors = {}
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        return layout

    def error_label(self, name):
        widget = label("", "error", wrap=True)
        widget.hide()
        self.errors[name] = widget
        return widget

    def clear_errors(self):
        for widget in self.errors.values():
            widget.hide()
        self.failure.hide()

    def start_apply(self):
        self.clear_errors()
        try:
            element = self.build_element()
        except (ValueError, KeyError, TypeError) as exc:
            self.failed(str(exc))
            return
        self.ok.setEnabled(False)
        self.failure.show_message("loading", "Applying…", closable=False)
        self.on_apply(element)

    def applied(self):
        self.outcome = "applied"
        self.accept()

    def failed(self, message):
        self.outcome = "failed"
        self.ok.setEnabled(True)
        fields = [f for f in logic.insert_error_fields(message) if f in self.errors]
        for name in fields:
            self.errors[name].setText(message)
            self.errors[name].show()
        self.failure.show_message(
            "error",
            ("Not applied: " + message)
            if not fields
            else "Not applied; see the highlighted input.",
        )


class SweepDialog(ApplyDialog):
    """Create a sweep, cornice or gutter from the profile editor along a typed or picked path."""

    def __init__(self, studio, project, outline, voids, defaults):
        super().__init__(studio)
        layout = self.setup(studio, "Create sweep in project")
        self.studio, self.project = studio, project
        self.outline, self.voids, self.defaults = outline, voids, defaults
        layout.addWidget(label("Create sweep in project", "title"))
        layout.addWidget(
            label(
                f"{project.get('name') or project['id']} · revision {project['revision']}", "small"
            )
        )
        form = QtGui.QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.existing = {e["id"] for e in project.get("elements") or []}
        self.kind = QtGui.QComboBox()
        for kind in ("sweep", "cornice", "gutter"):
            self.kind.addItem(kind.capitalize(), kind)
        self.kind.setCurrentIndex(max(0, self.kind.findData(defaults.get("kind", "sweep"))))
        self.element_id = QtGui.QLineEdit(
            logic.unique_element_id(self.existing, self.kind.currentData())
        )
        self.storey = QtGui.QComboBox()
        for storey in project["storeys"]:
            self.storey.addItem(storey.get("name") or storey["id"], storey["id"])
        self.material = QtGui.QLineEdit(defaults.get("material", ""))
        self.material.setPlaceholderText("Unspecified")
        for widget, name in (
            (self.kind, "Element kind"),
            (self.element_id, "Element ID"),
            (self.storey, "Storey"),
            (self.material, "Material"),
        ):
            widget.setAccessibleName(name)
        form.addRow(label("Kind", "caption"), self.kind)
        form.addRow(label("Element ID", "caption"), self.element_id)
        form.addRow("", self.error_label("element_id"))
        form.addRow(label("Storey", "caption"), self.storey)
        form.addRow(label("Material", "caption"), self.material)
        self.path = PathTable([[0, 0, 0], [5000, 0, 0]])
        self.path.changed.connect(self.update_summary)
        form.addRow(label("Path", "caption"), self.path)
        form.addRow("", self.error_label("path"))
        self.pick = button(
            "From FreeCAD selection", "polygon", small=True, slot=self.from_selection
        )
        form.addRow(
            "",
            hbox(
                button("Add point", "plus", "ghost", small=True, slot=lambda: self.path.add()),
                button("Remove point", variant="ghost", small=True, slot=self.path.remove),
                None,
                self.pick,
            ),
        )
        self.pick_note = label("x, y in project mm; z above the storey.", "small", wrap=True)
        form.addRow("", self.pick_note)
        layout.addLayout(form)
        self.summary = label("", "muted", wrap=True)
        summary, summary_layout = card("sunken", 10, 4)
        summary_layout.addWidget(label("Batch", "caption"))
        summary_layout.addWidget(self.summary)
        layout.addWidget(summary)
        self.failure = Banner()
        layout.addWidget(self.failure)
        self.ok = button("Apply to project", variant="primary", slot=self.start_apply)
        layout.addLayout(hbox(None, button("Cancel", variant="ghost", slot=self.reject), self.ok))
        self.element_id.textEdited.connect(lambda _: self.update_summary())
        self.storey.currentIndexChanged.connect(lambda _: self.update_summary())
        self.kind.currentIndexChanged.connect(lambda _: self.update_summary())
        studio.paint_icons(self)
        self.update_summary()

    def from_selection(self):
        storey = next(s for s in self.project["storeys"] if s["id"] == self.storey.currentData())
        try:
            points = selected_path_points()
            path = logic.path_from_points(points, storey.get("elevation_mm", 0))
        except (ValueError, ImportError) as exc:
            self.pick_note.setText(f"⚠ {exc}")
            return
        self.path.blockSignals(True)
        self.path.setRowCount(0)
        for point in path:
            self.path.add(point)
        self.path.blockSignals(False)
        self.pick_note.setText(
            f"Picked {len(path)} points from the selection; z is above {storey.get('name') or storey['id']}."
        )
        self.update_summary()

    def build_element(self):
        element = {
            "profile": self.outline,
            "profile_voids": self.voids,
            "path": self.path.points(),
        }
        if self.material.text().strip():
            element["material"] = self.material.text().strip()
        if self.defaults.get("display_color"):
            element["display_color"] = self.defaults["display_color"]
        element.update(
            id=self.element_id.text(),
            storey=self.storey.currentData(),
            kind=self.kind.currentData(),
        )
        if not logic.valid_project_id(element["id"]):
            raise ValueError("Duplicate or invalid element ID: start with a letter")
        return element

    def update_summary(self):
        try:
            text = logic.insert_summary(self.build_element(), self.project)
            problem = (
                f"{self.element_id.text()} already exists; the batch would replace it."
                if self.element_id.text() in self.existing
                else ""
            )
            self.summary.setText(text + (f"\n\n⚠ {problem}" if problem else ""))
            self.ok.setEnabled(True)
        except (ValueError, KeyError, TypeError) as exc:
            self.summary.setText(f"⚠ {exc}")
            self.ok.setEnabled(False)


def selected_path_points():
    """The FreeCAD selection (a wire, sketch or edges) as ordered global points in mm."""
    import FreeCADGui as Gui
    import Part

    edges = []
    for selection in Gui.Selection.getSelectionEx():
        obj = selection.Object
        shapes = [s for s in selection.SubObjects if isinstance(s, Part.Edge)]
        shape = Part.Compound(shapes) if shapes else getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            continue
        # Sub-objects and shapes are in the object's own frame; place them in the model.
        parent = obj.getGlobalPlacement().multiply(obj.Placement.inverse())
        shape = shape.copy()
        shape.Placement = parent.multiply(shape.Placement)
        edges += shape.Edges
    if not edges:
        raise ValueError("Select a wire, sketch or edges in the 3D view or the tree first")
    points = []
    sort = getattr(Part, "sortEdges", None)
    groups = sort(edges) if sort else [Part.__sortEdges__(edges)]
    for group in groups:
        wire = Part.Wire(group)
        if all(isinstance(edge.Curve, Part.Line) for edge in group):
            chain = [v.Point for v in wire.OrderedVertexes]
        else:
            chain = wire.discretize(Distance=max(10.0, wire.Length / 200))
        points += [(v.x, v.y, v.z) for v in chain]
    return points


class FamiliesPage(Page):
    """Families mode: browse built-in and custom families, edit parameters in sections with a
    live preview, save variants, insert instances and edit a placed element from the FreeCAD
    selection. Profiles mode: the sweep-profile editor. Writes are revision-checked batches."""

    def __init__(self, studio):
        super().__init__(studio)
        self.listing = None
        self.schemas = {}
        self.rows = []
        self.family = None
        self.editing = None
        self.fields = []
        self.base = {}
        self.field_rows = []
        self.sections = []
        self.view_index = 0
        self.errors = []
        self.stale = True
        self._views = []

        modes = QtGui.QHBoxLayout()
        modes.setSpacing(0)
        self.mode_buttons = {}
        for index, (key, text) in enumerate((("families", "Families"), ("profiles", "Profiles"))):
            tab = button(text)
            tab.setProperty("segment", "first" if index == 0 else "last")
            tab.setCheckable(True)
            tab.setAccessibleName(f"{text} mode")
            tab.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            modes.addWidget(tab)
            self.mode_buttons[key] = tab
        modes.addStretch(1)
        self.body.addLayout(modes)
        self.switch = Switcher()
        self.families_view = QtGui.QWidget()
        view = QtGui.QVBoxLayout(self.families_view)
        view.setContentsMargins(0, 0, 0, 0)
        view.setSpacing(10)
        self.profile_editor = ProfileEditor(self)
        self.switch.addWidget(self.families_view)
        self.switch.addWidget(self.profile_editor)
        self.body.addWidget(self.switch)
        self.body.addStretch(1)

        self.search = QtGui.QLineEdit()
        self.search.setPlaceholderText("Search families, products, materials…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search families")
        self.search_action = self.search.addAction(QtGui.QIcon(), QtGui.QLineEdit.LeadingPosition)
        self.search.textChanged.connect(lambda _: self.populate())
        heading = QtGui.QHBoxLayout()
        heading.setSpacing(6)
        heading.addWidget(label("Families", "heading"))
        self.count = chip("0", "neutral")
        heading.addWidget(self.count, 0, Qt.AlignVCenter)
        heading.addStretch(1)
        self.edit_selection_button = button(
            "Edit selection",
            "edit",
            "ghost",
            "Edit the Tetragon element selected in the FreeCAD model",
            small=True,
            slot=self.edit_selection,
        )
        heading.addWidget(self.edit_selection_button)
        heading.addWidget(
            button(icon="refresh", variant="ghost", tip="Reload families", slot=self.refresh)
        )
        view.addLayout(heading)
        view.addWidget(self.search)
        self.list_banner = Banner()
        view.addWidget(self.list_banner)
        self.list = QtGui.QListWidget()
        self.list.setSpacing(2)
        self.list.setVerticalScrollMode(QtGui.QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setAccessibleName("Family list")
        self.list.currentRowChanged.connect(self._row_changed)
        view.addWidget(self.list)
        self.no_match = label("No family matches that search.", "muted")
        self.no_match.hide()
        view.addWidget(self.no_match)

        # Editor: everything about the selected family or placed element.
        self.editor, layout = card(spacing=8)
        top = QtGui.QHBoxLayout()
        top.setSpacing(6)
        self.title = ElidedLabel("", role="title")
        self.kind_chip = chip("", "neutral")
        self.source_chip = chip("", "neutral")
        top.addWidget(self.title, 1)
        top.addWidget(self.kind_chip, 0, Qt.AlignVCenter)
        top.addWidget(self.source_chip, 0, Qt.AlignVCenter)
        layout.addLayout(top)
        self.meta = ElidedLabel("", role="small")
        layout.addWidget(self.meta)
        self.product = label("", "small", wrap=True, selectable=True)
        self.product.setOpenExternalLinks(True)
        layout.addWidget(self.product)
        self.views = QtGui.QHBoxLayout()
        self.views.setSpacing(0)
        self.view_buttons = []
        tools = QtGui.QHBoxLayout()
        tools.setSpacing(2)
        tools.addLayout(self.views)
        tools.addStretch(1)
        tools.addWidget(
            button(
                icon="fit",
                variant="ghost",
                small=True,
                tip="Fit the drawing",
                slot=lambda: self.preview.fit(),
            )
        )
        self.tall_button = button(
            icon="expand", variant="ghost", small=True, tip="Larger preview", slot=self.toggle_tall
        )
        tools.addWidget(self.tall_button)
        layout.addLayout(tools)
        self.preview = FamilyPreview()
        layout.addWidget(self.preview)
        self.check = label("", "small", wrap=True)
        self.valid = True
        layout.addWidget(self.check)
        self.form_banner = Banner()
        layout.addWidget(self.form_banner)
        self.form = QtGui.QVBoxLayout()
        self.form.setSpacing(2)
        layout.addLayout(self.form)
        self.reset_all = button("Reset all", "refresh", "ghost", small=True, slot=self.reset)
        self.changes = label("", "small")
        layout.addLayout(hbox(self.changes, None, self.reset_all))
        layout.addWidget(divider())
        self.insert_button = button(
            "Insert…", "plus", "primary", "Insert an instance into the current project",
            slot=self.insert,
        )  # fmt: skip
        self.save_button = button(
            "Save as custom…", tip="Save these parameters as a custom family", slot=self.save
        )
        self.copy_button = button(icon="copy", tip="Copy the element JSON", slot=self.copy_json)
        self.apply_button = button(
            "Apply changes",
            "check",
            "primary",
            "Apply the edits to the project",
            slot=self.apply_edit,
        )
        self.done_button = button(
            "Done", variant="ghost", tip="Stop editing this element", slot=self.exit_edit
        )
        self.family_actions = QtGui.QWidget()
        self.family_actions.setLayout(
            hbox(self.insert_button, self.save_button, None, self.copy_button, spacing=6)
        )
        self.edit_actions = QtGui.QWidget()
        self.edit_actions.setLayout(hbox(self.apply_button, self.done_button, None, spacing=6))
        self.edit_actions.hide()
        layout.addWidget(self.family_actions)
        layout.addWidget(self.edit_actions)
        self.banner = Banner()
        layout.addWidget(self.banner)
        self.editor.hide()
        view.addWidget(self.editor)
        self.empty = EmptyState(
            "tab-families",
            "Choose a family",
            "Pick a window, door, balcony, wall or sweep to edit its parameters with a live "
            "preview, save a variant or insert it into the current project. Or select an "
            "element in the model and choose Edit selection.",
        )
        view.addWidget(self.empty)

        self.debounce = QtCore.QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(400)
        self.debounce.timeout.connect(self.validate)
        self.set_mode("families")

    # modes
    def set_mode(self, mode):
        self.mode = mode
        for key, tab in self.mode_buttons.items():
            tab.setChecked(key == mode)
        self.switch.setCurrentWidget(
            self.profile_editor if mode == "profiles" else self.families_view
        )
        if mode == "profiles":
            self.profile_editor.canvas.theme = self.studio.theme
            QtCore.QTimer.singleShot(0, self.profile_editor.canvas.fit)

    def toggle_tall(self):
        self.preview.set_tall(not self.preview.tall)

    # data
    def shown(self):
        if self.stale:
            self.refresh()

    def refresh(self, select=None):
        self.stale = False
        self.list_banner.show_message("loading", "Loading families…", closable=False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.list_banner.show_message("error", data, "Retry", self.refresh)
                return
            self.list_banner.hide()
            self.listing = data
            self.populate(select or (None if self.editing else (self.family or {}).get("id")))

        self.cli(logic.family_args(), done, key="families")

    def populate(self, select=None):
        if self.listing is None:
            return
        groups = logic.family_rows(self.listing, self.search.text())
        wanted = select or (None if self.editing else (self.family or {}).get("id"))
        self.list.blockSignals(True)
        self.list.clear()
        self.rows = []
        current = -1
        for _, title, rows in groups:
            header = QtGui.QListWidgetItem()
            header.setFlags(Qt.NoItemFlags)
            caption = label(f"{title.upper()} · {len(rows)}", "caption")
            caption.setContentsMargins(4, 6, 0, 0)
            header.setSizeHint(QtCore.QSize(10, 24))
            self.list.addItem(header)
            self.list.setItemWidget(header, caption)
            self.rows.append(None)
            for row in rows:
                item = QtGui.QListWidgetItem()
                item.setSizeHint(QtCore.QSize(10, 46))
                self.list.addItem(item)
                self.list.setItemWidget(item, FamilyRow(row))
                self.rows.append(row)
                if row["id"] == wanted:
                    current = len(self.rows) - 1
        self.list.blockSignals(False)
        height = sum(self.list.item(i).sizeHint().height() + 4 for i in range(self.list.count()))
        self.list.setFixedHeight(min(260, height + 4))
        total = sum(len(rows) for _, _, rows in groups)
        self.count.setText(str(total))
        self.no_match.setVisible(not total)
        self.list.setVisible(bool(total))
        if current >= 0:
            self.list.setCurrentRow(current)
            self.list.scrollToItem(self.list.item(current))
        self._mark_selection()
        self.studio.paint_icons(self.list)

    def _mark_selection(self):
        for index in range(self.list.count()):
            widget = self.list.itemWidget(self.list.item(index))
            if isinstance(widget, FamilyRow):
                set_prop(widget, "selected", index == self.list.currentRow())

    def _row_changed(self, index):
        self._mark_selection()
        row = self.rows[index] if 0 <= index < len(self.rows) else None
        if row and (self.editing or row["id"] != (self.family or {}).get("id")):
            self.editing = None
            self.open_family(row)

    def with_schema(self, kind, then):
        """Run `then()` once the kind's schema is loaded; hide the form meanwhile."""
        if kind in self.schemas:
            then()
            return
        # The previous kind's form must not stay editable under this family.
        self.editor.hide()
        self.list_banner.show_message("loading", f"Reading the {kind} parameters…", closable=False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.list_banner.show_message(
                    "error", data, "Retry", lambda: self.with_schema(kind, then)
                )
                return
            self.list_banner.hide()
            self.schemas[kind] = data["fields"]
            then()

        self.cli(logic.family_schema_args(kind), done, key="family-schema")

    def open_family(self, row):
        self.family = row
        self.debounce.stop()  # pending checks belong to the previous family
        self.with_schema(
            row["kind"],
            lambda: self.show_family() if (self.family or {}).get("id") == row["id"] else None,
        )

    def show_family(self):
        row, editing = self.family, self.editing
        self.fields = self.schemas[row["kind"]]
        self.base = (
            logic.edit_values(self.fields, row["parameters"])
            if editing
            else logic.form_values(self.fields, row["parameters"])
        )
        # Profiles are shown, compared and saved at 0.1 mm, without -0.0.
        profiles = logic_profiles()
        if self.base.get("profile"):
            self.base["profile"] = profiles.tidy(self.base["profile"])
        if self.base.get("profile_voids"):
            self.base["profile_voids"] = [profiles.tidy(v) for v in self.base["profile_voids"]]
        self.empty.hide()
        self.editor.show()
        self.title.setText(row["title"])
        set_chip(self.kind_chip, row["kind"].capitalize(), "neutral")
        if editing:
            set_chip(self.source_chip, "Placed", "warn")
            project = editing["project"]
            built = editing.get("built")
            note = (
                f" · model built from revision {built}"
                if built is not None and built != project["revision"]
                else ""
            )
            self.meta.setText(
                f"{row['parameters']['id']} in {project['id']} · revision {project['revision']}{note}"
            )
        else:
            set_chip(
                self.source_chip,
                "Custom" if row["source"] == "custom" else "Built-in",
                "ok" if row["source"] == "custom" else "neutral",
            )
            meta = row["id"]
            if row["revision"] is not None:
                meta += f" · revision {row['revision']}"
            self.meta.setText(meta)
        product = row["parameters"].get("product") or {}
        if product:
            links = " ".join(
                f'<a href="{u}">{html.escape(u.split("/")[2])}</a>'
                for u in product.get("urls", [])[:2]
            )
            status = "Supplier reference" if product.get("status") == "reference" else "Concept"
            self.product.setText(f"<b>{status}.</b> {html.escape(product.get('note', ''))} {links}")
        self.product.setVisible(bool(product))
        self.family_actions.setVisible(not editing)
        self.edit_actions.setVisible(bool(editing))
        self.edit_selection_button.setText("Edit selection")
        self.banner.hide()
        self.build_form()
        self.view_index = 0
        self.preview.user_view = False
        self.changed()

    def choices_for(self, spec):
        if not self.editing or spec["type"] != "list":
            return None
        project, element = self.editing["project"], self.editing["element"]
        if spec["name"] == "cap_by":
            return logic.cap_choices(project)
        if spec["name"] == "trim_by":
            return [
                (e["id"], f"{e['id']} · {e['kind']}")
                for e in project.get("elements") or []
                if e["id"] != element["id"]
            ]
        return None

    def build_form(self):
        while self.form.count():
            item = self.form.takeAt(0)
            if item.widget():
                # Detach now: deferred deletion would leave the old rows drawn under the new.
                item.widget().hide()
                item.widget().setParent(None)
                item.widget().deleteLater()
        self.field_rows, self.sections = [], []
        editing = bool(self.editing)
        rows = {}
        for section in logic.form_sections(
            self.family["kind"], self.fields, editing=editing, values=self.base
        ):
            widget = Section(section["title"], section["advanced"], section["open"])
            for spec in section["fields"]:
                row = FieldRow(spec, self.base, self.choices_for(spec), editing)
                row.changed.connect(self.changed)
                widget.add_row(row)
                self.field_rows.append(row)
                rows[spec["name"]] = row
            self.form.addWidget(widget)
            self.sections.append((widget, [f["name"] for f in section["fields"]]))
        profile = rows.get("profile")
        if profile is not None:
            profile.editor.edit.connect(
                lambda: self.edit_profile(profile, rows.get("profile_voids"))
            )
        self.studio.paint_icons(self.editor)

    def values(self):
        """(values, parse problems) from the form; values lack fields that do not parse."""
        values, problems = dict(self.base), []
        for row in self.field_rows:
            try:
                values[row.name] = row.value()
            except ValueError as exc:
                problems.append(f"{row.spec['label']}: {exc}")
        return values, problems

    def element(self):
        values, _ = self.values()
        if self.editing:
            return logic.edited_element(self.editing["element"], values)
        return {
            **{
                k: v
                for k, v in self.family["parameters"].items()
                if k not in logic.INSTANCE_KEYS - {"evidence"}
            },
            **values,
            "kind": self.family["kind"],
            "family": self.family["id"],
            # A saved family's instance follows the revision it was placed from.
            **(
                {"family_revision": self.family["revision"]}
                if self.family.get("source") == "custom" and self.family.get("revision") is not None
                else {}
            ),
        }

    def profile_defaults(self):
        """Kind, name, material and colour for a profile saved or swept from this family."""
        family = self.family or {}
        if family.get("kind") not in ("sweep", "cornice", "gutter"):
            return {}
        values, _ = self.values()
        return {
            "kind": family["kind"],
            "name": f"{family['title']} variant",
            "material": values.get("material") or "",
            "display_color": values.get("display_color"),
        }

    # editing
    def changed(self):
        values, problems = self.values()
        changed = logic.changed_fields(values, self.base)
        source = "the element" if self.editing else "the family"
        self.changes.setText(
            f"{len(changed)} changed from {source}" if changed else f"Values of {source}"
        )
        self.reset_all.setVisible(bool(changed))
        for widget, names in self.sections:
            widget.set_changed(len(changed & set(names)))
        self.draw()
        for row in self.field_rows:
            row.show_errors([])
        if problems:
            self.show_check(False, problems)
            self.debounce.stop()
            return
        self.check.setText("Checking…")
        set_prop(self.check, "role", "small")
        self.debounce.start()

    def draw(self):
        kind = self.family["kind"]
        try:
            spec = logic.with_defaults(self.fields, self.element())
            if kind == "wall":
                spec.setdefault("start", [0, 0])
                spec.setdefault("end", [5000, 0])
            views = logic.family_preview(kind, spec)
        except (ValueError, TypeError) as exc:
            views, message = [], f"Preview unavailable: {exc}"
        else:
            message = ""
        titles = [v["title"] for v in views] if len(views) > 1 else []
        if titles != [b.text() for b in self.view_buttons]:
            while self.views.count():
                item = self.views.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            self.view_buttons = []
            for index, view in enumerate(views if titles else []):
                segment = "first" if index == 0 else "last" if index == len(views) - 1 else "middle"
                tab = button(view["title"])
                tab.setProperty("segment", segment)
                tab.setCheckable(True)
                tab.setChecked(index == self.view_index)
                tab.clicked.connect(lambda _=False, i=index: self.set_view(i))
                self.views.addWidget(tab)
                self.view_buttons.append(tab)
        self.view_index = min(self.view_index, max(0, len(views) - 1))
        self._views = views
        self.preview.theme = self.studio.theme
        self.preview.set_view(views[self.view_index] if views else None, message)

    def set_view(self, index):
        self.view_index = index
        for i, tab in enumerate(self.view_buttons):
            tab.setChecked(i == index)
        self.preview.user_view = False
        self.preview.set_view(self._views[index])

    def reset(self):
        for row in self.field_rows:
            row.set_value(self.base.get(row.name))
        self.changed()

    def validate(self):
        family = self.family
        if not family:
            return
        values, problems = self.values()
        if problems:
            return
        cache = logic.studio_cache(self.studio.workspace)
        try:
            if self.editing:
                path = cache / "element-check.json"
                write_private(path, json.dumps(self.element()))
                args = logic.validate_element_args(path)
            else:
                path = cache / "family-parameters.json"
                write_private(path, json.dumps(values))
                args = logic.validate_family_args(family["id"], path)
        except OSError as exc:
            self.show_check(False, [str(exc)])
            return

        def done(code, out, err):
            if self.family is not family:
                return
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.show_check(False, [data])
                return
            self.errors = data["errors"]
            by_field, general = logic.field_errors(data["errors"])
            for row in self.field_rows:
                row.show_errors(by_field.pop(row.name, []))
            # Errors on fields without an editor here (placement) read as general ones.
            general += [f"{name}: {'; '.join(m)}" for name, m in by_field.items()]
            self.show_check(data["valid"], general)

        self.cli(args, done, key="family-validate")

    def show_check(self, valid, messages=()):
        self.valid = valid
        if valid:
            self.check.setText("✓ Valid: the build accepts these parameters.")
            set_prop(self.check, "role", "ok")
        else:
            self.check.setText("✕ " + ("\n".join(messages) or "Some parameters are invalid."))
            set_prop(self.check, "role", "error")
        for widget in (self.insert_button, self.save_button, self.apply_button):
            widget.setEnabled(valid)

    # actions
    def copy_json(self):
        QtGui.QApplication.clipboard().setText(json.dumps(self.element(), indent=2))
        self.banner.show_message(
            "success", "Copied the element JSON. Add an ID, storey and placement to use it."
        )

    def save(self):
        family = self.family
        custom = (self.listing or {}).get("custom") or {}
        values, _ = self.values()
        dims = logic.product_dimensions_changed(
            family["parameters"], logic.changed_fields(values, self.base)
        )
        dialog = SaveFamilyDialog(
            self.studio, family, custom, set((self.listing or {}).get("builtins") or {}), dims
        )
        if dialog.exec_() == QtGui.QDialog.Accepted:
            self.save_as(*dialog.values())

    def save_as(self, family_id, name, keep=True):
        family = self.family
        custom = (self.listing or {}).get("custom") or {}
        values, _ = self.values()
        payload = logic.save_family_payload(
            family_id, name, family["kind"], family["parameters"], values, self.fields, keep
        )
        revision = custom[family_id]["revision"] if family_id in custom else None
        path = logic.studio_cache(self.studio.workspace) / "family-save.json"
        write_private(path, json.dumps(payload))
        self.banner.show_message("loading", f"Saving {family_id}…", closable=False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                conflict = "revision conflict" in data.lower()
                self.banner.show_message(
                    "error",
                    f"{data}. Someone else saved {family_id} since you loaded it."
                    if conflict
                    else data,
                    "Reload" if conflict else None,
                    self.refresh if conflict else None,
                )
                return
            verb = "Updated" if revision is not None else "Saved"
            self.banner.show_message(
                "success", f"{verb} custom family {data['id']} (revision {data['revision']})."
            )
            self.family = None
            self.refresh(select=data["id"])

        self.cli(logic.save_family_args(path, revision), done, key="family-save")

    def insert(self):
        project = self.studio.project
        if not project:
            self.banner.show_message(
                "warn", "Select a project first.", "Projects", lambda: self.studio.go("project")
            )
            return
        self.banner.show_message("loading", f"Reading {project['id']}…", closable=False)

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.banner.show_message("error", data, "Retry", self.insert)
                return
            self.banner.hide()
            self.open_insert(data["project"])

        self.cli(["inspect", project["id"]], done, key="family-inspect")

    def open_insert(self, project):
        if not project.get("storeys"):
            self.banner.show_message(
                "warn", f"{project['id']} has no storeys to place an element on."
            )
            return
        dialog = InsertDialog(self.studio, self.family, self.element(), project)
        dialog.on_apply = lambda element: self.apply_element(project, element, dialog, self.banner)
        self.insert_dialog = dialog
        dialog.exec_()

    def apply_element(self, project, element, dialog, banner, verb="Inserted"):
        """Apply one element at the project's revision; a dialog stays open when it fails."""
        path = logic.studio_cache(self.studio.workspace) / "family-batch.json"
        write_private(path, json.dumps({"elements": [element]}))

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                if "revision conflict" in data.lower():
                    data += ". The project changed since it was read; close and try again."
                if dialog is not None:
                    dialog.failed(data)
                else:
                    banner.show_message("error", data)
                return data
            self.last_applied = {
                "project": data["id"],
                "element": element["id"],
                "revision": data["revision"],
            }
            if dialog is not None:
                dialog.applied()
            banner.show_message(
                "success",
                f"{verb} {element['id']} in {data['id']} (revision {data['revision']}). "
                "Build to see it in FreeCAD.",
                "Build",
                self.build,
            )
            self.studio.refresh_projects(select=data["id"])
            self.applied_project = data

        self.cli(
            logic.apply_args(project["id"], path, project["revision"]), done, key="family-apply"
        )

    # placed elements
    def edit_selection(self):
        try:
            import FreeCADGui as Gui
        except ImportError:
            self.list_banner.show_message("warn", "Editing a selection needs FreeCAD's GUI.")
            return
        selected = [o for o in Gui.Selection.getSelection() if hasattr(o, "TetragonId")]
        if not selected:
            self.list_banner.show_message(
                "info", "Select a Tetragon wall, opening, balcony or sweep in the model first."
            )
            return
        obj = selected[0]
        record = next(
            (o.TetragonProject for o in obj.Document.Objects if hasattr(o, "TetragonProject")), None
        )
        try:
            project_id, built = logic.selection_target(record, obj.TetragonId)
        except ValueError as exc:
            self.list_banner.show_message("error", str(exc))
            return
        if project_id not in {p["id"] for p in self.studio.projects}:
            self.list_banner.show_message(
                "error", f"The model belongs to {project_id}, which is not in this workspace."
            )
            return
        self.edit_element(project_id, obj.TetragonId, built)

    def edit_element(self, project_id, element_id, built=None):
        self.list_banner.show_message(
            "loading", f"Reading {element_id} in {project_id}…", closable=False
        )

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                self.list_banner.show_message("error", data)
                return
            project = data["project"]
            element = next((e for e in project["elements"] if e["id"] == element_id), None)
            if element is None:
                self.list_banner.show_message(
                    "error", f"{element_id} is no longer in {project_id}; rebuild the model."
                )
                return
            if element["kind"] not in logic.FAMILY_KINDS:
                self.list_banner.show_message(
                    "warn", f"{element['kind']} elements are not editable here."
                )
                return
            self.list_banner.hide()
            self.enter_edit(project, element, built)

        self.cli(["inspect", project_id], done, key="family-inspect")

    def enter_edit(self, project, element, built=None):
        self.set_mode("families")
        self.editing = {"project": project, "element": element, "built": built}
        self.family = {
            "id": element.get("family") or element["id"],
            "kind": element["kind"],
            "title": element.get("name") or element["id"],
            "source": "element",
            "status": None,
            "revision": None,
            "parameters": element,
        }
        self.debounce.stop()
        self.list.blockSignals(True)
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        self._mark_selection()
        family = self.family
        self.with_schema(
            element["kind"], lambda: self.show_family() if self.family is family else None
        )

    def apply_edit(self):
        editing = self.editing
        element = self.element()
        project = editing["project"]
        self.banner.show_message("loading", f"Applying to {project['id']}…", closable=False)
        path = logic.studio_cache(self.studio.workspace) / "family-batch.json"
        write_private(path, json.dumps({"elements": [element]}))

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                names = logic.insert_error_fields(data)
                for row in self.field_rows:
                    if row.name in names:
                        row.show_errors([data])
                conflict = "revision conflict" in data.lower()
                self.banner.show_message(
                    "error",
                    data + (". Reload the element and edit again." if conflict else ""),
                    "Reload" if conflict else None,
                    (lambda: self.edit_element(project["id"], element["id"])) if conflict else None,
                )
                return
            self.last_applied = {
                "project": data["id"],
                "element": element["id"],
                "revision": data["revision"],
            }
            updated = next(e for e in data["elements"] if e["id"] == element["id"])
            self.enter_edit(data, updated, editing.get("built"))
            self.banner.show_message(
                "success",
                f"Updated {element['id']} in {data['id']} (revision {data['revision']}).",
                "Build",
                self.build,
            )
            self.studio.refresh_projects(select=data["id"])

        self.cli(
            logic.apply_args(project["id"], path, project["revision"]), done, key="family-apply"
        )

    def exit_edit(self):
        self.editing = None
        self.family = None
        self.editor.hide()
        self.empty.show()
        self.populate()

    def edit_profile(self, outline_row, voids_row):
        voids = voids_row.value() if voids_row is not None else []
        self.profile_editor.load(
            outline_row.value(),
            voids,
            title=f"{self.family['title']} · profile",
            target=(outline_row, voids_row),
        )
        self.set_mode("profiles")

    def build(self):
        self.studio.go("project")
        page = self.studio.pages["project"]
        if not self.studio.runner.running("list"):
            page.build()
        else:
            QtCore.QTimer.singleShot(400, self.build)


class SaveFamilyDialog(QtGui.QDialog):
    def __init__(self, studio, family, custom, builtins, changed_dimensions=()):
        super().__init__(studio)
        self.setObjectName("TetragonStudioDialog")
        self.setWindowTitle("Save as custom family")
        self.setStyleSheet(stylesheet(studio.theme))
        self.setMinimumWidth(380)
        self.custom, self.builtins = custom, builtins
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        layout.addWidget(label("Save as custom family", "title"))
        layout.addWidget(
            label(
                f"Saves the edited {family['kind']} parameters in this workspace's family "
                "library. Placement, IDs and evidence stay with each element.",
                "small",
                wrap=True,
            )
        )
        form = QtGui.QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        custom_source = family["source"] == "custom"
        self.name = QtGui.QLineEdit(
            family["title"] if custom_source else f"{family['title']} variant"
        )
        self.family_id = QtGui.QLineEdit(
            family["id"] if custom_source else logic.slugify(self.name.text())
        )
        self.family_id.setPlaceholderText("letters, digits, - or _")
        self.name.setAccessibleName("Family name")
        self.family_id.setAccessibleName("Family ID")
        self._auto = not custom_source
        self.name.textEdited.connect(self._name_edited)
        self.family_id.textEdited.connect(lambda _: self._id_edited())
        form.addRow(label("Name", "caption"), self.name)
        form.addRow(label("Family ID", "caption"), self.family_id)
        layout.addLayout(form)
        product = family["parameters"].get("product")
        self.keep = QtGui.QCheckBox("Keep the supplier reference")
        # Off once a published dimension changed: the reference would no longer be true.
        self.keep.setChecked(bool(product) and not changed_dimensions)
        self.keep.setVisible(bool(product))
        self.keep.setToolTip("Edited dimensions may no longer match the supplier's published data")
        layout.addWidget(self.keep)
        self.reason = label(
            "Dimensions changed from the supplier's published values: "
            + ", ".join(changed_dimensions),
            "small",
            wrap=True,
        )
        self.reason.setVisible(bool(product) and bool(changed_dimensions))
        layout.addWidget(self.reason)
        self.hint = label("", "small", wrap=True)
        layout.addWidget(self.hint)
        self.ok = button("Save", variant="primary", slot=self.accept)
        layout.addLayout(hbox(None, button("Cancel", variant="ghost", slot=self.reject), self.ok))
        self._validate()

    def _name_edited(self, text):
        if self._auto:
            self.family_id.setText(logic.slugify(text))
        self._validate()

    def _id_edited(self):
        self._auto = False
        self._validate()

    def _validate(self):
        family_id = self.family_id.text()
        valid = logic.valid_project_id(family_id) and bool(self.name.text().strip())
        builtin = family_id in self.builtins
        existing = self.custom.get(family_id)
        self.ok.setEnabled(valid and not builtin)
        self.ok.setText(f"Update to revision {existing['revision'] + 1}" if existing else "Save")
        self.hint.setText(
            "Built-in families cannot be replaced; choose a new ID."
            if builtin
            else f"{family_id} exists at revision {existing['revision']}; saving updates it."
            if existing and valid
            else ""
            if valid
            else "The ID starts with a letter and uses letters, digits, - or _."
        )
        self.hint.setVisible(bool(self.hint.text()))

    def values(self):
        return self.family_id.text(), self.name.text().strip(), self.keep.isChecked()


class PathTable(QtGui.QTableWidget):
    """Sweep path points in project millimetres, z relative to the storey."""

    changed = QtCore.Signal()

    def __init__(self, points):
        super().__init__(0, 3)
        self.setHorizontalHeaderLabels(["x mm", "y mm", "z mm"])
        self.verticalHeader().setDefaultSectionSize(26)
        self.horizontalHeader().setSectionResizeMode(QtGui.QHeaderView.Stretch)
        self.setFixedHeight(150)
        self.setAccessibleName("Sweep path points")
        for point in points:
            self.add(point)
        self.itemChanged.connect(lambda _: self.changed.emit())

    def add(self, point=None):
        if point is None:
            last = self.points() or [[0, 0, 0]]
            point = [last[-1][0] + 1000, last[-1][1], last[-1][2]]
        row = self.rowCount()
        self.insertRow(row)
        for column, value in enumerate(point):
            self.setItem(row, column, QtGui.QTableWidgetItem(f"{value:g}"))
        self.changed.emit()

    def remove(self):
        if self.rowCount() > 2:
            self.removeRow(self.currentRow() if self.currentRow() >= 0 else self.rowCount() - 1)
            self.changed.emit()

    def points(self):
        out = []
        for row in range(self.rowCount()):
            values = []
            for column in range(3):
                item = self.item(row, column)
                text = item.text().strip().replace(",", ".") if item else ""
                try:
                    values.append(float(text) if text else 0.0)
                except ValueError:
                    raise ValueError(f"Path point {row + 1}: “{text}” is not a number") from None
            out.append(values)
        return out


class InsertDialog(ApplyDialog):
    """Storey and kind-specific placement for one instance, with the batch summary. It applies
    the batch itself and stays open, with the error under its input, when that fails."""

    def __init__(self, studio, family, element, project):
        super().__init__(studio)
        layout = self.setup(studio, "Insert into project")
        self.family, self.template, self.project = family, element, project
        self.kind = family["kind"]
        layout.addWidget(label(f"Insert {family['title']}", "title", wrap=True))
        layout.addWidget(
            label(
                f"{project.get('name') or project['id']} · revision {project['revision']}", "small"
            )
        )
        form = QtGui.QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        existing = [e["id"] for e in project.get("elements") or []]
        self.element_id = QtGui.QLineEdit(logic.unique_element_id(existing, family["kind"]))
        self.element_id.setAccessibleName("Element ID")
        self.existing = set(existing)
        self.storey = QtGui.QComboBox()
        self.storey.setAccessibleName("Storey")
        for storey in project["storeys"]:
            self.storey.addItem(storey.get("name") or storey["id"], storey["id"])
        form.addRow(label("Element ID", "caption"), self.element_id)
        form.addRow("", self.error_label("element_id"))
        form.addRow(label("Storey", "caption"), self.storey)
        form.addRow("", self.error_label("storey"))
        self.inputs = {}

        def spin(name, low, high, value, unit="mm"):
            box = number_box({"type": "number", "min": low, "max": high, "unit": unit}, value)
            box.setAccessibleName(name)
            box.valueChanged.connect(lambda _: self.update_summary())
            return box

        def row(caption, widget, error=None):
            form.addRow(label(caption, "caption"), widget)
            if error:
                form.addRow("", self.error_label(error))

        kind = self.kind
        if kind in ("window", "door"):
            self.host = QtGui.QComboBox()
            self.host.setAccessibleName("Host wall")
            self.inputs["offset_mm"] = spin(
                "Offset along wall", 0, 1_000_000, element.get("offset_mm") or 0
            )
            sill = element.get("sill_mm", 900 if kind == "window" else 0)
            self.inputs["sill_mm"] = spin("Sill above wall base", 0, 100_000, sill)
            self.host_hint = label("", "small", wrap=True)
            row("Host wall", self.host, "host")
            row("Offset", self.inputs["offset_mm"], "offset_mm")
            row("Sill", self.inputs["sill_mm"], "sill_mm")
            form.addRow("", self.host_hint)
            self.storey.currentIndexChanged.connect(lambda _: self.fill_walls())
            self.host.currentIndexChanged.connect(lambda _: self.update_summary())
        elif kind in ("balcony", "roof"):
            x, y = element.get("origin") or (0, 0)
            self.inputs["x"] = spin("Origin x", -1_000_000, 1_000_000, x)
            self.inputs["y"] = spin("Origin y", -1_000_000, 1_000_000, y)
            self.inputs["rotation_deg"] = spin(
                "Rotation", -360, 360, element.get("rotation_deg", 0), "deg"
            )
            row("Origin x", self.inputs["x"])
            row("Origin y", self.inputs["y"], "origin")
            row("Rotation", self.inputs["rotation_deg"], "rotation_deg")
            if kind == "balcony":
                self.inputs["base_mm"] = spin(
                    "Deck above storey", -100_000, 100_000, element.get("base_mm", 0)
                )
                row("Deck level", self.inputs["base_mm"])
            else:
                self.inputs["eaves_mm"] = spin(
                    "Eaves above storey", -100_000, 100_000, element.get("eaves_mm") or 2800
                )
                row("Eaves", self.inputs["eaves_mm"])
        elif kind == "wall":
            for key, value in (("start_x", 0), ("start_y", 0), ("end_x", 5000), ("end_y", 0)):
                self.inputs[key] = spin(
                    key.replace("_", " ").capitalize(), -1_000_000, 1_000_000, value
                )
            row("Start x", self.inputs["start_x"])
            row("Start y", self.inputs["start_y"], "start")
            row("End x", self.inputs["end_x"])
            row("End y", self.inputs["end_y"], "end")
            self.inputs["base_mm"] = spin(
                "Base above storey", -100_000, 100_000, element.get("base_mm", 0)
            )
            row("Base", self.inputs["base_mm"])
            self.role = QtGui.QComboBox()
            self.role.setAccessibleName("Wall role")
            for value, text in (
                ("exterior", "Exterior: hatched envelope cut in plans"),
                ("interior", "Interior: solid grey partition, butts the envelope"),
                ("unspecified", "Unspecified: drawn as envelope"),
            ):
                self.role.addItem(text, value)
            self.role.setCurrentIndex(max(0, self.role.findData(element.get("role") or "exterior")))
            self.role.currentIndexChanged.connect(lambda _: self.update_summary())
            row("Role", self.role)
            self.caps = IdChecklist(logic.cap_choices(project))
            self.caps.setAccessibleName("Roofs and sweeps that cap the wall")
            self.caps.changed.connect(self.update_summary)
            row(
                "Capped by",
                self.caps
                if self.caps.count()
                else label("No roof or sweep in this project yet.", "faint"),
                "cap_by",
            )
            form.addRow(
                "",
                label(
                    "The wall is cut off above each checked roof's underside, for loft "
                    "partitions and knee walls; give it a height that reaches the roof.",
                    "small",
                    wrap=True,
                ),
            )
        elif kind in ("sweep", "cornice", "gutter"):
            self.path = PathTable(element.get("path") or [[0, 0, 2800], [5000, 0, 2800]])
            self.path.changed.connect(self.update_summary)
            row("Path", self.path, "path")
            form.addRow(
                "",
                hbox(
                    button("Add point", "plus", "ghost", small=True, slot=lambda: self.path.add()),
                    button("Remove point", variant="ghost", small=True, slot=self.path.remove),
                    None,
                ),
            )
            form.addRow("", label("x, y in project mm; z above the storey.", "small", wrap=True))
        elif kind == "slab":
            self.inputs["base_mm"] = spin(
                "Base above storey", -100_000, 100_000, element.get("base_mm", 0)
            )
            row("Base", self.inputs["base_mm"])
        layout.addLayout(form)
        self.summary = label("", "muted", wrap=True)
        summary, summary_layout = card("sunken", 10, 4)
        summary_layout.addWidget(label("Batch", "caption"))
        summary_layout.addWidget(self.summary)
        layout.addWidget(summary)
        self.failure = Banner()
        layout.addWidget(self.failure)
        self.ok = button("Apply to project", variant="primary", slot=self.start_apply)
        layout.addLayout(hbox(None, button("Cancel", variant="ghost", slot=self.reject), self.ok))
        self.element_id.textEdited.connect(lambda _: self.update_summary())
        self.storey.currentIndexChanged.connect(lambda _: self.update_summary())
        if kind in ("window", "door"):
            self.fill_walls()
        studio.paint_icons(self)
        self.update_summary()

    def fill_walls(self):
        self.host.blockSignals(True)
        self.host.clear()
        for wall in logic.walls_on(self.project, self.storey.currentData()):
            self.host.addItem(f"{wall['id']} · {logic.wall_length(wall) / 1000:.2f} m", wall["id"])
        self.host.blockSignals(False)
        self.update_summary()

    def placement(self):
        kind, inputs = self.kind, self.inputs
        if kind in ("window", "door"):
            return {
                "host": self.host.currentData(),
                "offset_mm": inputs["offset_mm"].value(),
                "sill_mm": inputs["sill_mm"].value(),
            }
        if kind in ("balcony", "roof"):
            extra = {k: inputs[k].value() for k in ("base_mm", "eaves_mm") if k in inputs}
            return {
                "origin": [inputs["x"].value(), inputs["y"].value()],
                "rotation_deg": inputs["rotation_deg"].value(),
                **extra,
            }
        if kind == "wall":
            return {
                "start": [inputs["start_x"].value(), inputs["start_y"].value()],
                "end": [inputs["end_x"].value(), inputs["end_y"].value()],
                "base_mm": inputs["base_mm"].value(),
                "role": self.role.currentData(),
                "cap_by": self.caps.value(),
            }
        if kind in ("sweep", "cornice", "gutter"):
            return {"path": self.path.points()}
        return {"base_mm": inputs["base_mm"].value()}

    def build_element(self):
        values = {k: v for k, v in self.template.items() if k not in ("kind", "family")}
        return logic.instance_element(
            self.kind,
            self.family["id"],
            {},
            values,
            self.placement(),
            self.element_id.text(),
            self.storey.currentData(),
            self.template.get("name") or self.family["title"],
        )

    def update_summary(self):
        problem = None
        element_id = self.element_id.text()
        if not logic.valid_project_id(element_id):
            problem = "The element ID starts with a letter and uses letters, digits, - or _."
        elif element_id in self.existing:
            problem = f"{element_id} already exists; the batch would replace it."
        if self.kind in ("window", "door"):
            wall = next(
                (w for w in logic.walls_on(self.project, self.storey.currentData())
                 if w["id"] == self.host.currentData()),
                None,
            )  # fmt: skip
            if wall is None:
                problem = "This storey has no wall to host the opening."
                self.host_hint.setText("")
            else:
                length, width = logic.wall_length(wall), self.template.get("width_mm", 0)
                free = length - width
                self.host_hint.setText(
                    f"Wall {logic._mm(length)} long; the opening is {logic._mm(width)} wide, "
                    f"so the offset can be 0–{logic._mm(max(0, free))}."
                )
                if self.inputs["offset_mm"].value() > free:
                    problem = "The opening would run past the wall's end."
        blocking = problem and "replace" not in problem
        try:
            element = self.build_element()
            text = logic.insert_summary(element, self.project, self.family["title"])
        except (ValueError, KeyError, TypeError) as exc:
            text, blocking, problem = "", True, problem or str(exc)
        self.summary.setText(text + (f"\n\n⚠ {problem}" if problem else ""))
        self.ok.setEnabled(not blocking)


class KeyRow(QtGui.QWidget):
    def __init__(self, page, provider, description):
        super().__init__()
        self.page, self.provider = page, provider
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.status = chip("…", "neutral")
        title = label(logic.PROVIDER_LABELS[provider], "heading")
        layout.addLayout(hbox(title, self.status, None, spacing=8))
        layout.addWidget(label(description, "small", wrap=True))
        self.edit = QtGui.QLineEdit()
        self.edit.setEchoMode(QtGui.QLineEdit.Password)
        self.edit.setPlaceholderText("Paste a new key")
        self.edit.setAccessibleName(f"{logic.PROVIDER_LABELS[provider]} key")
        self.edit.setContextMenuPolicy(Qt.NoContextMenu)
        self.edit.textChanged.connect(lambda text: self.save_button.setEnabled(bool(text.strip())))
        self.edit.returnPressed.connect(self.save)
        self.save_button = button("Save", variant="primary", slot=self.save)
        self.save_button.setEnabled(False)
        self.test_button = button("Test", slot=self.test)
        layout.addLayout(hbox(self.edit, self.save_button, self.test_button, spacing=6))
        self.result = label("", "small", wrap=True)
        self.result.hide()
        layout.addWidget(self.result)

    def set_configured(self, configured):
        if configured is None:
            set_chip(self.status, "Checking…", "neutral")
        else:
            set_chip(
                self.status,
                "Configured" if configured else "Missing",
                "ok" if configured else "warn",
            )
        self.test_button.setEnabled(bool(configured))

    def say(self, text, kind="muted"):
        set_prop(self.result, "role", {"ok": "ok", "error": "error"}.get(kind, "small"))
        self.result.setText(text)
        self.result.show()

    def save(self):
        value = self.edit.text()
        self.edit.clear()  # The key never stays in the widget.
        try:
            keyfile = logic.PrivateKeyFile(value)
        except (ValueError, OSError) as exc:
            self.say(str(exc), "error")
            return
        finally:
            value = None
        self.save_button.setEnabled(False)
        self.say("Saving…")

        def done(code, out, err):
            try:
                ok, data = logic.parse_cli_result(code, out, err)
                if ok:
                    self.say("Saved with mode 0600. Use Test to check it live.", "ok")
                else:
                    self.say(data, "error")
                self.page.studio.refresh_doctor()
            finally:
                keyfile.cleanup()

        try:
            self.page.cli(logic.configure_key_args(self.provider, keyfile.path), done)
        except Exception:
            keyfile.cleanup()
            raise

    def test(self):
        self.test_button.setEnabled(False)
        self.say("Testing with a tiny live request…")

        def done(code, out, err):
            self.test_button.setEnabled(True)
            ok, data = logic.parse_cli_result(code, out, err)
            if ok:
                self.say("Works: the service accepted the key.", "ok")
            else:
                self.say(data, "error")

        self.page.cli(logic.key_test_args(self.provider), done, key=f"test-{self.provider}")


class SettingsPage(Page):
    def __init__(self, studio):
        super().__init__(studio)
        keys, layout = card(spacing=10)
        layout.addLayout(hbox(label("API keys", "title"), None))
        self.datafordeler = KeyRow(
            self, "datafordeler", "Addresses (DAR), buildings (BBR) and GeoDanmark outlines."
        )
        self.dataforsyningen = KeyRow(
            self, "dataforsyningen", "Maps (WMS) and Skråfoto oblique photos."
        )
        layout.addWidget(self.datafordeler)
        layout.addWidget(divider())
        layout.addWidget(self.dataforsyningen)
        note = QtGui.QHBoxLayout()
        note.setSpacing(6)
        note.addWidget(icon_label("shield", "accent_soft_text", 14), 0, Qt.AlignTop)
        note.addWidget(
            label(
                "Saving hands the key to tetragon configure-key through a private 0600 file "
                "that is deleted straight away. Keys live in Tetragon's private credentials "
                "folder (~/.config/tetragon by default) and are "
                "never shown, logged or given to the assistant.",
                "small",
                wrap=True,
            ),
            1,
        )
        layout.addLayout(note)
        self.body.addWidget(keys)

        environment, layout = card(spacing=8)
        layout.addLayout(
            hbox(
                label("Environment", "title"),
                None,
                button(
                    icon="refresh", variant="ghost", tip="Check again", slot=studio.refresh_doctor
                ),
            )
        )
        self.paths = QtGui.QGridLayout()
        self.paths.setHorizontalSpacing(8)
        self.paths.setVerticalSpacing(6)
        self.paths.setColumnStretch(2, 1)
        layout.addLayout(self.paths)
        self.path_rows = {}
        for row, (key, name) in enumerate(
            (
                ("workspace", "Workspace"),
                ("python", "Tetragon Python"),
                ("freecad", "FreeCAD runtime"),
                ("blender", "Blender"),
                ("claude", "Claude Code"),
                ("t3", "T3 Code"),
            )
        ):
            dot = QtGui.QLabel()
            dot.setFixedSize(8, 8)
            value = ElidedLabel("", Qt.ElideMiddle, role="small")
            self.paths.addWidget(dot, row, 0, Qt.AlignVCenter)
            self.paths.addWidget(label(name, "value"), row, 1)
            self.paths.addWidget(value, row, 2)
            self.path_rows[key] = (dot, value)
        layout.addLayout(
            hbox(
                button("Change workspace…", "folder", small=True, slot=studio.choose_workspace),
                None,
            )
        )
        self.body.addWidget(environment)

        assistant, layout = card(spacing=8)
        layout.addWidget(label("Assistant", "title"))
        layout.addWidget(label("T3 Code project folder", "caption"))
        self.t3_path = QtGui.QLineEdit(studio.t3_project())
        self.t3_path.setAccessibleName("T3 Code project folder")
        self.t3_path.editingFinished.connect(
            lambda: studio.prefs.set("T3Project", self.t3_path.text().strip())
        )
        layout.addWidget(self.t3_path)
        layout.addWidget(
            label(
                "Claude Code works in the workspace with Tetragon's MCP tools only. T3 Code "
                "threads start in this folder, which must be a T3 Code project.",
                "small",
                wrap=True,
            )
        )
        self.body.addWidget(assistant)

        appearance, layout = card(spacing=8)
        layout.addWidget(label("Appearance", "title"))
        segments = QtGui.QHBoxLayout()
        segments.setSpacing(0)
        self.theme_buttons = {}
        for index, (value, text) in enumerate(
            (("auto", "Match FreeCAD"), ("light", "Light"), ("dark", "Dark"))
        ):
            choice = button(text, small=True)
            choice.setCheckable(True)
            choice.setProperty("variant", None)
            choice.setProperty("segment", ("first", "middle", "last")[index])
            choice.clicked.connect(lambda _=False, value=value: studio.set_theme_mode(value))
            segments.addWidget(choice)
            self.theme_buttons[value] = choice
        segments.addStretch(1)
        layout.addLayout(segments)
        self.body.addWidget(appearance)
        self.body.addStretch(1)
        self.body.addWidget(label(f"Tetragon Studio · {logic.REPOSITORY}", "faint", wrap=True))

    def apply_doctor(self, summary):
        keys = (summary or {}).get("keys") or {}
        self.datafordeler.set_configured(keys.get("datafordeler") if summary else None)
        self.dataforsyningen.set_configured(keys.get("dataforsyningen") if summary else None)
        python = logic.client_python()
        values = {
            "workspace": (str(self.studio.workspace), self.studio.workspace.is_dir()),
            "python": (str(python), python.is_file()),
            "freecad": (
                (summary or {}).get("freecad") or "Not found",
                bool((summary or {}).get("freecad")),
            ),
            "blender": (
                (summary or {}).get("blender") or "Not found (renders unavailable)",
                bool((summary or {}).get("blender")),
            ),
            "claude": (
                logic.find_executable("claude") or "Not found",
                bool(logic.find_executable("claude")),
            ),
            "t3": (logic.find_executable("t3") or "Not found", bool(logic.find_executable("t3"))),
        }
        t = self.studio.theme
        for key, (text, ok) in values.items():
            dot, value = self.path_rows[key]
            value.setText(text)
            color = (
                t["accent"] if ok else (t["warn"] if summary is not None else t["border_strong"])
            )
            dot.setStyleSheet(f"background: {color}; border-radius: 4px;")
        for value, choice in self.theme_buttons.items():
            choice.setChecked(value == self.studio.theme_mode)


# ---------------------------------------------------------------- studio


_instance = {"studio": None, "dock": None}


class Studio(QtGui.QWidget):
    """The panel's state and services; pages call back into it."""

    def __init__(self, parent=None, workspace=None):
        super().__init__(parent)
        _instance["studio"] = self
        self.setObjectName("StudioRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.prefs = Preferences()
        self.runner = Runner(self)
        self.workspace = Path(
            workspace
            or self.prefs.get("Workspace")
            or os.environ.get("TETRAGON_WORKSPACE")
            or Path.home() / "Documents/Tetragon"
        ).expanduser()
        self.theme_mode = self.prefs.get("Theme", "auto") or "auto"
        self.theme = LIGHT
        self.projects = []
        self.project = None
        self.site = None
        self.outline = None
        self.doctor = None
        self._mcp = None

        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.nav = QtGui.QFrame()
        self.nav.setObjectName("StudioNav")
        nav = QtGui.QHBoxLayout(self.nav)
        nav.setContentsMargins(4, 0, 4, 0)
        nav.setSpacing(0)
        self.tabs = {}
        group = QtGui.QButtonGroup(self)
        group.setExclusive(True)
        for key, text, icon in PAGES:
            tab = QtGui.QToolButton()
            tab.setText(text)
            tab.setProperty("nav", True)
            tab.setProperty("iconName", icon)
            tab.setCheckable(True)
            tab.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            tab.setIconSize(QtCore.QSize(18, 18))
            tab.setSizePolicy(QtGui.QSizePolicy.Expanding, QtGui.QSizePolicy.Fixed)
            tab.setMinimumWidth(48)
            tab.setCursor(Qt.PointingHandCursor)
            tab.setToolTip(text)
            tab.clicked.connect(lambda _=False, key=key: self.go(key))
            group.addButton(tab)
            nav.addWidget(tab)
            self.tabs[key] = tab
        layout.addWidget(self.nav)
        self.stack = QtGui.QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.pages = {
            "project": ProjectPage(self),
            "site": SitePage(self),
            "skraafoto": SkraafotoPage(self),
            "sources": SourcesPage(self),
            "families": FamiliesPage(self),
            "assistant": AssistantPage(self),
            "settings": SettingsPage(self),
        }
        for key, _, _ in PAGES:
            self.stack.addWidget(self.pages[key])
        self.apply_theme()
        self.go(self.prefs.get("Tab", "project") or "project")

    @staticmethod
    def dummy():
        return type("Dummy", (), {"projects": []})()

    # ------------------------------------------------------------ theme
    def resolved_theme(self):
        if self.theme_mode in ("light", "dark"):
            return DARK if self.theme_mode == "dark" else LIGHT
        if freecad_prefers_dark():
            return DARK
        host = self.parentWidget() or QtGui.QApplication.instance()
        palette = host.palette() if host else self.palette()
        return DARK if palette.color(QtGui.QPalette.Window).lightness() < 128 else LIGHT

    def set_theme_mode(self, mode):
        self.theme_mode = mode
        self.prefs.set("Theme", mode)
        self.apply_theme()

    def apply_theme(self):
        self.theme = self.resolved_theme()
        sheet = stylesheet(self.theme)
        self.setStyleSheet(sheet)
        header = _instance.get("header")
        if header is not None:
            try:
                header.setStyleSheet(sheet)
            except RuntimeError:
                pass
        self.paint_icons(self)
        if header is not None:
            try:
                self.paint_icons(header)
            except RuntimeError:
                pass
        for page in self.pages.values():
            if isinstance(page, ProjectPage):
                for index in range(page.list.count()):
                    page.list.itemWidget(page.list.item(index)).paint(self.theme)
        site = self.pages["site"]
        site.map.theme = self.theme
        site.map.update()
        families = self.pages["families"]
        families.preview.theme = self.theme
        families.preview.update()
        families.profile_editor.canvas.theme = self.theme
        families.profile_editor.canvas.update()
        self.pages["settings"].apply_doctor(self.doctor)

    def changeEvent(self, event):
        super().changeEvent(event)
        if not hasattr(self, "pages"):
            return
        if event.type() == QtCore.QEvent.PaletteChange and self.theme_mode == "auto":
            if self.resolved_theme() is not self.theme:
                QtCore.QTimer.singleShot(0, self.apply_theme)

    def icon_color(self, widget):
        role = widget.property("iconRole")
        if role:
            return self.theme.get(role, self.theme["muted"])
        variant = widget.property("variant")
        return {
            "primary": self.theme["on_accent"],
            "ghost": self.theme["link"],
            "danger": self.theme["danger"],
        }.get(variant, self.theme["text"])

    def paint_icon(self, widget):
        name = widget.property("iconName")
        if not name:
            return
        if isinstance(widget, QtGui.QToolButton) and widget.property("nav"):
            widget.setIcon(
                svg_icon(name, self.theme["brand_muted"], 18, checked_color=self.theme["accent"])
            )
        elif isinstance(widget, QtGui.QToolButton) and widget.property("header"):
            widget.setIcon(svg_icon(name, self.theme["brand_text"], 16))
        elif isinstance(widget, QtGui.QAbstractButton):
            size = 13 if widget.property("compact") else 15
            widget.setIcon(
                svg_icon(name, self.icon_color(widget), size, disabled_color=self.theme["faint"])
            )
            widget.setIconSize(QtCore.QSize(size, size))
        elif isinstance(widget, QtGui.QLabel):
            size = int(widget.property("iconSize") or 16)
            widget.setPixmap(svg_pixmap(name, self.icon_color(widget), size))
        elif isinstance(widget, QtGui.QLineEdit):
            pass

    def paint_icons(self, root):
        for widget in [root, *root.findChildren(QtGui.QWidget)]:
            self.paint_icon(widget)
        pages = self.pages if hasattr(self, "pages") else {}
        for key in ("site", "families"):
            page = pages.get(key)
            if page is not None and root in (self, page):
                page.search_action.setIcon(svg_icon("search", self.theme["faint"], 15))

    # ------------------------------------------------------------ navigation
    def go(self, key):
        if key not in self.pages:
            key = "project"
        self.tabs[key].setChecked(True)
        self.stack.setCurrentWidget(self.pages[key])
        self.prefs.set("Tab", key)
        self.pages[key].shown()

    # ------------------------------------------------------------ services
    def cli(self, args, done, key=None, source_roots=()):
        python = logic.client_python()
        command = logic.cli_command(python, self.workspace, *args, source_roots=source_roots)
        if not python.is_file():
            QtCore.QTimer.singleShot(
                0,
                lambda: done(
                    1,
                    "",
                    json.dumps(
                        {
                            "error": logic.ENVIRONMENT_HINT,
                            "type": "Setup",
                        }
                    ),
                ),
            )
            return None
        cwd = self.workspace if self.workspace.is_dir() else Path.home()
        return self.runner.start(command[0], command[1:], done, key=key, cwd=cwd)

    def refresh_all(self):
        self.refresh_doctor()
        self.refresh_projects()

    def refresh_doctor(self):
        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            self.set_doctor(logic.doctor_summary(data, logic.find_blender()) if ok else None)

        self.cli(["doctor"], done, key="doctor")

    def set_doctor(self, summary):
        self.doctor = summary
        self.pages["project"].apply_doctor(summary)
        self.pages["settings"].apply_doctor(summary)

    def refresh_projects(self, select=None):
        page = self.pages["project"]
        page.workspace.setText(str(self.workspace))

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                page.list_banner.show_message("error", data, "Retry", self.refresh_projects)
                return
            page.list_banner.hide()
            page.show_projects(logic.project_rows(self.workspace, data), select=select)

        self.cli(["list"], done, key="list")

    def set_project(self, row):
        changed = (row or {}).get("id") != (self.project or {}).get("id")
        self.project = row
        if row:
            self.prefs.set("Project", row["id"])
        update_header(self)
        self.pages["project"].update_current()
        self.pages["site"].update_selection()
        self.pages["assistant"].update_context()
        if changed or row is None:
            self.pages["sources"].project_changed()
        else:
            self.pages["sources"].subtitle.setText(f"{row['id']} · revision {row.get('revision')}")

    def set_site(self, site):
        self.site = site
        outlines = (site or {}).get("outlines") or []
        self.outline = logic.address_outline(outlines)
        self.pages["site"].show_site(site)
        self.pages["skraafoto"].site_changed()
        self.pages["assistant"].update_context()

    def outline_changed(self):
        self.pages["skraafoto"].stale = True

    def assistant_finished(self):
        # The assistant may have changed projects through MCP.
        self.refresh_projects()

    def choose_workspace(self):
        path = QtGui.QFileDialog.getExistingDirectory(
            self, "Choose a Tetragon workspace", str(self.workspace)
        )
        if path:
            self.set_workspace(path)

    def set_workspace(self, path):
        self.workspace = Path(path)
        self.prefs.set("Workspace", str(self.workspace))
        self._mcp = None
        self.project = None
        families = self.pages["families"]
        families.stale = True
        if families.isVisible():
            families.refresh()
        self.refresh_all()

    def t3_project(self):
        return self.prefs.get("T3Project") or str(logic.REPOSITORY)

    def mcp_config(self, callback):
        """Write `tetragon mcp-config` to <workspace>/.cache/studio/mcp.json with mode 0600."""
        if self._mcp and Path(self._mcp).is_file():
            callback(True, self._mcp)
            return

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                callback(False, data)
                return
            path = logic.studio_cache(self.workspace) / "mcp.json"
            try:
                write_private(path, json.dumps(data, indent=2))
            except OSError as exc:
                callback(False, str(exc))
                return
            self._mcp = str(path)
            callback(True, self._mcp)

        self.cli(["mcp-config"], done, key="mcp-config")

    def add_sources(self, files, done, progress=None, *, note=""):
        """Import (path, kind) pairs one by one; each import advances the project revision."""
        project = self.project
        if not project:
            done(False, "Open a project first.")
            return
        files = list(files)
        total = len(files)
        state = {"revision": project["revision"], "added": 0}

        def step():
            if not files:
                self.refresh_projects(select=project["id"])
                self.pages["sources"].stale = True
                if self.pages["sources"].isVisible():
                    self.pages["sources"].refresh()
                done(True, f"Added {state['added']} source{'s' if state['added'] != 1 else ''}.")
                return
            path, kind = files.pop(0)
            if progress:
                progress(total - len(files), total)

            def finished(code, out, err):
                ok, data = logic.parse_cli_result(code, out, err)
                if not ok:
                    self.refresh_projects(select=project["id"])
                    done(False, f"{Path(path).name}: {data}")
                    return
                state["revision"] = data.get("revision", state["revision"])
                project["revision"] = state["revision"]
                state["added"] += 1
                step()

            # The user picked this file, so its folder is trusted for this import only.
            self.cli(
                logic.reference_args(project["id"], path, kind, state["revision"])
                + (["--note", note] if note else []),
                finished,
                key="reference",
                source_roots=[Path(path).parent],
            )

        step()

    def open_model(self, path):
        import FreeCAD as App
        import FreeCADGui as Gui

        path = str(path)
        for doc in App.listDocuments().values():
            if doc.FileName == path:
                # FreeCADGui has no activateDocument; this raised for a model already open.
                import tetragon_live

                tetragon_live.activate_document(doc)
                return
        doc = App.openDocument(path)
        Gui.activeDocument().activeView().viewAxonometric()
        Gui.activeDocument().activeView().fitAll()
        App.setActiveDocument(doc.Name)


def update_header(studio):
    header = _instance.get("header")
    if header is None:
        return
    try:
        project = studio.project
        header.subtitle.setText(
            f"{project['id']} · revision {project.get('revision')}"
            if project
            else "No project open"
        )
    except RuntimeError:
        pass


class Header(QtGui.QFrame):
    """Custom dock title bar: brand mark, project context, float and close."""

    def __init__(self, dock):
        super().__init__()
        self.dock = dock
        self.setObjectName("StudioHeader")
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(12, 9, 6, 8)
        layout.setSpacing(10)
        mark = QtGui.QLabel()
        mark.setPixmap(QtGui.QIcon(str(ICONS / "Tetragon.svg")).pixmap(28, 28))
        mark.setFixedSize(28, 28)
        layout.addWidget(mark)
        text = QtGui.QVBoxLayout()
        text.setSpacing(0)
        title = QtGui.QLabel("Tetragon Studio")
        title.setObjectName("HeaderTitle")
        self.subtitle = QtGui.QLabel("No project open")
        self.subtitle.setObjectName("HeaderSubtitle")
        text.addWidget(title)
        text.addWidget(self.subtitle)
        layout.addLayout(text, 1)
        for icon, tip, slot in (
            ("float", "Float or dock the panel", lambda: dock.setFloating(not dock.isFloating())),
            ("close", "Close Tetragon Studio", dock.close),
        ):
            tool = QtGui.QToolButton()
            tool.setProperty("header", True)
            tool.setProperty("iconName", icon)
            tool.setToolTip(tip)
            tool.setAccessibleName(tip)
            tool.setCursor(Qt.PointingHandCursor)
            tool.clicked.connect(slot)
            layout.addWidget(tool, 0, Qt.AlignVCenter)


class StudioDock(QtGui.QDockWidget):
    def __init__(self, parent=None, workspace=None):
        super().__init__("Tetragon Studio", parent)
        self.setObjectName("TetragonStudio")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.header = Header(self)
        _instance["header"] = self.header
        self.setTitleBarWidget(self.header)
        self.studio = Studio(self, workspace)
        self.setWidget(self.studio)
        self.setMinimumWidth(340)
        update_header(self.studio)
        QtCore.QTimer.singleShot(0, self.studio.refresh_all)


def toggle(workspace=None):
    """Show the Studio dock, creating it on first use; a second call hides it."""
    import FreeCADGui as Gui

    window = Gui.getMainWindow()
    dock = _instance.get("dock")
    try:
        if dock is not None:
            dock.setVisible(not dock.isVisible())
            if dock.isVisible():
                dock.raise_()
            return dock
    except RuntimeError:
        dock = None
    dock = StudioDock(window, workspace)
    _instance["dock"] = dock
    window.addDockWidget(Qt.RightDockWidgetArea, dock)
    window.resizeDocks([dock], [420], Qt.Horizontal)
    dock.show()
    dock.raise_()
    return dock
