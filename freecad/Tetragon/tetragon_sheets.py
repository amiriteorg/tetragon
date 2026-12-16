"""Revit's sheets in a live Tetragon model: each opens in a window of its own ("Sheet: A-101 -
Ground plan"), drawn from the live model and drawn again after every revision.

A sheet is drawn as a build draws it, by the same job (tetragon.subtasks "sheet") in a FreeCAD
process of its own, from a snapshot of the live model's shapes and the project at its
revision: what it shows is what the next build's sheet will be, and FreeCAD stays responsive
while it is drawn. The job also writes the sheet's PDF page, which Export PDF saves.

A sheet of several views (tetragon.models.Sheet) is composed from its views' sheets
(tetragon.sheet_composition); drag a view on it to move it. *Sheet* (View › Sheet Composition)
makes one of the views ticked, as Revit's Sheet and Place View do. Each view keeps its own sheet.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from PySide import QtCore, QtGui, QtSvg

from tetragon import placing

Qt = QtCore.Qt
VIEW_MIME = "application/x-tetragon-view"  # a view dragged from the project browser
# Open sheets: (document, drawing id) -> SheetWindow.
_sheets = {}
_state = {"timer": None}
PAPER = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}
REDRAW_MS = 1200  # after a revision, open sheets are drawn again once edits pause


def freecad_python():
    """FreeCAD's own Python, which draws sheets as the build does."""
    import FreeCAD as App

    for name in ("bin/python", "bin/python3", "bin/python.exe"):
        path = Path(App.getHomePath()) / name
        if path.is_file():
            return path
    return None


def title(drawing):
    number = drawing.get("sheet_number")
    return f"Sheet: {number} - {drawing['title']}" if number else f"Sheet: {drawing['title']}"


def mdi():
    import FreeCADGui as Gui

    return Gui.getMainWindow().findChild(QtGui.QMdiArea)


def open_sheet(session, drawing_id):
    """Open (or bring forward) a drawing's sheet, drawn from the live model."""
    key = (session.doc_name, drawing_id)
    window = _sheets.get(key)
    try:
        if window is not None:
            mdi().setActiveSubWindow(window.frame)
            if window.stale:
                window.draw()
            return window
    except RuntimeError:  # its window was closed
        _sheets.pop(key, None)
    window = SheetWindow(session, drawing_id)
    frame = mdi().addSubWindow(window)
    frame.setAttribute(Qt.WA_DeleteOnClose)
    window.frame = frame
    frame.setWindowTitle(window.windowTitle())
    frame.show()
    mdi().setActiveSubWindow(frame)
    _sheets[key] = window
    window.destroyed.connect(lambda *_: _sheets.pop(key, None))
    window.draw()
    return window


def model_changed(doc_name):
    """The live model followed a revision: its open sheets are out of date. The one in front is
    drawn again once edits pause; the others when they are brought forward. A sheet whose view
    or sheet was deleted closes, as Revit closes a deleted view."""
    stale = False
    for (doc, _), window in list(_sheets.items()):
        if doc != doc_name:
            continue
        try:
            if window.gone():
                QtCore.QTimer.singleShot(0, window.frame.close)
                continue
        except RuntimeError:  # its window closed meanwhile
            continue
        window.stale = stale = True
    if not stale:
        return  # no sheet of it is open (and without FreeCAD's GUI there is none)
    timer = _state["timer"]
    if timer is None:
        timer = _state["timer"] = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(redraw_front)
        mdi().subWindowActivated.connect(lambda frame: redraw_front())
    timer.start(REDRAW_MS)


def redraw_front():
    area = mdi()
    front = area.activeSubWindow() if area is not None else None
    for window in list(_sheets.values()):
        try:
            if window.stale and window.frame is front:
                window.draw()
        except RuntimeError:
            pass


def snapshot(session, folder):
    """The live model's shapes and the project, as the build's sheet jobs read them: (brep,
    element ids in its order, project file)."""
    import Part

    doc = session.document()
    objects = {
        o.TetragonId: o
        for o in doc.Objects
        if hasattr(o, "TetragonId") and hasattr(o, "Specification") and not o.Shape.isNull()
    }
    ids = list(objects)
    folder.mkdir(parents=True, exist_ok=True)
    brep, model = folder / "model.brep", folder / "project.json"
    Part.makeCompound([objects[i].Shape for i in ids]).exportBinary(str(brep))
    model.write_text(json.dumps(session.project))
    return brep, ids, model


def draw_view(session, drawing, folder, model, key, done):
    """One view's sheet, drawn by the build's own job (tetragon.subtasks "sheet") in FreeCAD's
    Python: `done(svg bytes, pdf path, error)` once it ends."""
    from tetragon.subtasks import freecad_environment

    brep, ids, project = model
    folder.mkdir(parents=True, exist_ok=True)
    page = json.loads(json.dumps(drawing))
    page["position_mm"], page["scale"] = float(page["position_mm"]), int(page["scale"])
    job = {
        "index": 0,
        "snapshot": str(brep),
        "ids": ids,
        "project": str(project),
        "drawing": page,
        "page": page,
        "svg": str(folder / "sheet.svg"),
        "pdf": str(folder / "sheet.pdf"),
    }
    (folder / "job.json").write_text(json.dumps(job))
    result = folder / "job.done"
    result.unlink(missing_ok=True)

    def ended(code, out, err):
        try:
            outcome = json.loads(result.read_text())
            svg = Path(job["svg"]).read_bytes() if outcome.get("ok") else None
        except (OSError, ValueError):
            outcome, svg = {"error": (err or "").strip()[-300:] or "it stopped"}, None
        pdf = Path(job["pdf"]) if svg is not None and Path(job["pdf"]).is_file() else None
        done(svg, pdf, outcome.get("error"))

    session.runner.start(
        freecad_python(),
        ["-m", "tetragon.subtasks", "sheet", folder / "job.json", result],
        ended,
        key=key,
        cwd=folder,
        environment=freecad_environment(os.environ),
    )


class SheetWindow(QtGui.QWidget):
    def __init__(self, session, drawing_id, parent=None):
        super().__init__(parent)
        self.session, self.drawing_id = session, drawing_id
        self.frame = None
        self.stale = False
        self.revision = None
        self.pdf = None
        self.svg = None
        self.started = 0.0
        layout = QtGui.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        strip = QtGui.QWidget()
        strip.setObjectName("SheetBar")
        # FreeCAD themes with a stylesheet its palette doesn't show: colour the bar as the
        # ribbon is, from the theme Studio reads.
        import tetragon_studio

        dark = tetragon_studio.freecad_prefers_dark()
        strip.setStyleSheet(
            "#SheetBar { background: %s; } #SheetBar QLabel { color: %s; }"
            % (("#2a2a2a", "#e8e8e8") if dark else ("#f2f2f2", "#202020"))
        )
        bar = QtGui.QHBoxLayout(strip)
        bar.setContentsMargins(8, 4, 8, 4)
        self.status = QtGui.QLabel("")
        bar.addWidget(self.status, 1)
        self.refresh = QtGui.QPushButton("Refresh")
        self.refresh.clicked.connect(self.draw)
        bar.addWidget(self.refresh)
        self.export = QtGui.QPushButton("Export PDF…")
        self.export.setEnabled(False)
        self.export.clicked.connect(lambda: self.export_pdf())
        bar.addWidget(self.export)
        self.export_cad = QtGui.QPushButton("Export DXF…")
        self.export_cad.setEnabled(False)
        self.export_cad.clicked.connect(lambda: self.export_dxf())
        bar.addWidget(self.export_cad)
        layout.addWidget(strip)
        self.canvas = SheetCanvas()
        layout.addWidget(self.canvas, 1)
        drawing = self.drawing()
        self.setWindowTitle(title(drawing) if drawing else str(self.drawing_id or ""))
        self.setAccessibleName("Sheet")

    def drawing(self):
        return next(
            (d for d in self.session.project.get("drawings", []) if d["id"] == self.drawing_id),
            None,
        )

    def gone(self):
        """Its view is no longer in the project (deleted, or an undone duplicate)."""
        return self.session.project is not None and self.drawing() is None

    def draw(self):
        """Draw the sheet from the live model, as the build would, in a process of its own."""
        drawing = self.drawing()
        if drawing is None or self.session.document() is None or freecad_python() is None:
            self.status.setText("This sheet can't be drawn: its view or the model is gone.")
            return
        self.stale = False
        if self.frame is not None:
            self.frame.setWindowTitle(title(drawing))
        self.revision = self.session.project["revision"]
        folder = self.session.scratch(f"sheet-{self.drawing_id}")
        model = snapshot(self.session, folder)
        self.started = time.monotonic()
        self.status.setText(f"Drawing the sheet from revision {self.revision}…")
        self.refresh.setEnabled(False)
        draw_view(
            self.session,
            drawing,
            folder,
            model,
            f"sheet-{self.session.doc_name}-{self.drawing_id}",
            self.drawn,
        )

    def drawn(self, svg, pdf, error):
        try:
            self.refresh.setEnabled(True)
        except RuntimeError:  # the window closed meanwhile
            return
        if svg is None:
            self.status.setText(f"The sheet couldn't be drawn: {error}")
            return
        drawing = self.drawing() or {}
        self.canvas.set_svg(svg, PAPER.get(drawing.get("paper", "A3"), PAPER["A3"]))
        self.pdf = pdf
        self.svg = svg.decode("utf-8") if isinstance(svg, bytes) else svg  # as the job wrote it
        self.export.setEnabled(self.pdf is not None)
        self.export_cad.setEnabled(True)
        seconds = time.monotonic() - self.started
        note = " (out of date: drawing again…)" if self.stale else ""
        self.status.setText(
            f"Drawn from revision {self.revision} in {seconds:.0f} s, as a build draws it.{note}"
        )

    def export_pdf(self, path=None):
        """Save the sheet's PDF page, as drawn."""
        if self.pdf is None:
            return None
        if path is None:
            drawing = self.drawing() or {}
            name = title(drawing).removeprefix("Sheet: ") + ".pdf"
            path, _ = QtGui.QFileDialog.getSaveFileName(
                self, "Export PDF", str(Path.home() / name), "PDF (*.pdf)"
            )
            if not path:
                return None
        shutil.copyfile(self.pdf, path)
        self.status.setText(f"Exported {Path(path).name}.")
        return Path(path)

    def export_dxf(self, path=None):
        """Revit's Export › CAD Formats › DXF: the view as drawn, at full size (tetragon.dxf)."""
        from tetragon import dxf

        drawing = self.drawing()
        if self.svg is None or drawing is None:
            return None
        if path is None:
            name = title(drawing).removeprefix("Sheet: ") + ".dxf"
            path, _ = QtGui.QFileDialog.getSaveFileName(
                self, "Export DXF", str(Path.home() / name), "DXF (*.dxf)"
            )
            if not path:
                return None
        try:
            dxf.write(path, dxf.drawing_dxf(self.svg, drawing, self.session.project))
        except (OSError, ValueError) as error:
            self.status.setText(f"The DXF couldn't be written: {error}")
            return None
        self.status.setText(f"Exported {Path(path).name}.")
        return Path(path)


def sheet_title(sheet):
    return f"Sheet: {sheet['number']} - {sheet['name']}"


def views_digest(project):
    """What a project's views draw: all of it but its sheets, revision and notes. A sheet whose
    views drew from the same is composed again without drawing them."""
    import hashlib

    kept = {k: v for k, v in project.items() if k not in ("sheets", "revision", "notes")}
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()


def open_composed(session, sheet_id):
    """Open (or bring forward) a sheet of several views, drawn from the live model."""
    key = (session.doc_name, f"sheet:{sheet_id}")
    window = _sheets.get(key)
    try:
        if window is not None:
            mdi().setActiveSubWindow(window.frame)
            if window.stale:
                window.draw()
            return window
    except RuntimeError:
        _sheets.pop(key, None)
    window = ComposedSheetWindow(session, sheet_id)
    frame = mdi().addSubWindow(window)
    frame.setAttribute(Qt.WA_DeleteOnClose)
    window.frame = frame
    frame.setWindowTitle(window.windowTitle())
    frame.show()
    mdi().setActiveSubWindow(frame)
    _sheets[key] = window
    window.destroyed.connect(lambda *_: _sheets.pop(key, None))
    window.draw()
    return window


class ComposedSheetWindow(SheetWindow):
    """A sheet of several views (tetragon.sheet_composition): each view drawn by the build's
    job, cropped to its ink and placed; drag a view to move it on the sheet."""

    def __init__(self, session, sheet_id, parent=None):
        self.sheet_id = sheet_id
        self.views, self.boxes, self.digest, self.svg = {}, {}, None, None
        super().__init__(session, None, parent)
        self.canvas.dragged.connect(self.moved)
        self.canvas.dropped.connect(self.place)
        self.canvas.setAcceptDrops(True)  # a view dragged from the project browser
        sheet = self.sheet()
        self.setWindowTitle(sheet_title(sheet) if sheet else sheet_id)
        self.setAccessibleName("Sheet of views")

    def sheet(self):
        return next(
            (s for s in self.session.project.get("sheets", []) if s["id"] == self.sheet_id), None
        )

    def drawing(self):
        return None

    def gone(self):
        return self.session.project is not None and self.sheet() is None

    def draw(self):
        sheet = self.sheet()
        if sheet is None or self.session.document() is None or freecad_python() is None:
            self.status.setText("This sheet can't be drawn: it or the model is gone.")
            return
        self.stale = False
        if self.frame is not None:
            self.frame.setWindowTitle(sheet_title(sheet))
        project = self.session.project
        self.revision = project["revision"]
        digest = views_digest(project)
        if digest != self.digest:
            self.views, self.boxes, self.digest = {}, {}, digest
        drawings = {d["id"]: d for d in project["drawings"]}
        missing = [v["drawing"] for v in sheet["views"] if v["drawing"] not in self.views]
        if not missing:
            self.compose()
            return
        folder = self.session.scratch(f"composed-{self.sheet_id}")
        model = snapshot(self.session, folder)
        self.started = time.monotonic()
        self.status.setText(f"Drawing {len(missing)} views from revision {self.revision}…")
        self.refresh.setEnabled(False)
        pending = set(missing)
        for id in missing:
            draw_view(
                self.session,
                drawings[id],
                folder / id,
                model,
                f"composed-{self.session.doc_name}-{self.sheet_id}-{id}",
                lambda svg, pdf, error, id=id: self.view_drawn(id, svg, error, pending, digest),
            )

    def view_drawn(self, id, svg, error, pending, digest):
        from tetragon.sheet_composition import ink_box

        try:
            self.refresh.setEnabled(True)
        except RuntimeError:
            return
        if digest != self.digest:
            return  # drawn from an older revision; a newer drawing is on its way
        if svg is None:
            self.status.setText(f"A view couldn't be drawn: {error}")
            return
        drawing = next(d for d in self.session.project["drawings"] if d["id"] == id)
        self.views[id] = svg.decode("utf-8")
        try:
            self.boxes[id] = ink_box(self.views[id], drawing)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        pending.discard(id)
        if not pending:
            self.compose()

    def compose(self):
        from tetragon.sheet_composition import compose, legend_rects, placed, schedule_rects

        sheet, project = self.sheet(), self.session.project
        drawings = {d["id"]: d for d in project["drawings"]}
        try:
            self.svg = compose(sheet, drawings, self.views, self.boxes, project)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.canvas.set_svg(self.svg.encode("utf-8"), PAPER[sheet["paper"]])
        # Views by their drawing id, schedules by "schedule:<kind>", legends by
        # "legend:<view>:<legend>" or "legend:keynotes": each drags to move.
        self.canvas.rects = {**placed(sheet, self.boxes), **schedule_rects(sheet),
                             **legend_rects(sheet, project)}  # fmt: skip
        self.export.setEnabled(True)
        seconds = time.monotonic() - self.started if self.started else 0
        self.status.setText(
            f"Drawn from revision {self.revision} in {seconds:.0f} s. Drag a view, schedule or "
            "legend to move it."
        )

    def moved(self, id, x, y):
        """A view (or a schedule) dragged to a new place on the sheet: saved, and composed again
        there. `x, y` is its middle's new place."""
        sheet = self.sheet()
        width, height = PAPER[sheet["paper"]]
        if id.startswith(("schedule:", "legend:")):
            _, _, w, h = self.canvas.rects[id]
            self.place(id, x - w / 2, y - h / 2, verb="moved")
            return
        x, y = round(min(max(x, 0), width), 1), round(min(max(y, 0), height), 1)
        views = [{**v, "x_mm": x, "y_mm": y} if v["drawing"] == id else v for v in sheet["views"]]
        record = {**sheet, "views": views}
        self.started = 0
        title = next(d["title"] for d in self.session.project["drawings"] if d["id"] == id)

        def done(ok, text):
            if not ok:
                self.status.setText(text)

        self.session.edit((), (), f"{sheet['number']}: {title} moved", done, sheets=[record])

    def place(self, drawing_id, x=None, y=None, verb="placed"):
        """Revit's Place View: a view put on this sheet (where it was dropped), saved, and the
        sheet composed again with it. A view on another sheet stays there. A schedule
        ("schedule:<kind>[:graphical]") is placed with its top left where it was dropped, or
        moved there (placing.schedule_placed)."""
        sheet = self.sheet()
        if sheet is None:
            return
        if drawing_id.startswith("legend:"):
            # Revit's Legend dragged onto a sheet: a view's legend or the Keynote Legend by
            # sheet, its top left where it was dropped (placing.legend_on_sheet).
            parts = drawing_id.split(":")[1:]
            keynotes = parts == ["keynotes"]
            try:
                record = placing.legend_on_sheet(
                    self.session.project, self.sheet_id, x, y,
                    None if keynotes else parts[0], None if keynotes else parts[1],
                    keynotes=keynotes,
                )  # fmt: skip
            except (ValueError, IndexError) as exc:
                self.status.setText(f"{exc}.")
                return
            title = "Keynote Legend" if keynotes else "Legend"
            self.status.setText(f"Placing {title}…")

            def placed(ok, text):
                if not ok:
                    self.status.setText(text)

            self.session.edit((), (), f"{sheet['number']}: {title} {verb}", placed,
                              sheets=[record])  # fmt: skip
            return
        if drawing_id.startswith("schedule:"):
            _, kind, *rest = drawing_id.split(":")
            graphical = rest == ["graphical"]
            try:
                record = placing.schedule_placed(self.session.project, self.sheet_id, kind, x, y,
                                                 graphical=graphical)  # fmt: skip
            except ValueError as exc:
                self.status.setText(f"{exc}.")
                return
            from tetragon.schedules import SCHEDULES

            title = SCHEDULES[kind][0]
            self.status.setText(f"Placing {title}…")

            def done(ok, text):
                if not ok:
                    self.status.setText(text)

            self.session.edit((), (), f"{sheet['number']}: {title} {verb}", done, sheets=[record])
            return
        try:
            record = placing.view_placed(self.session.project, self.sheet_id, drawing_id, x, y)
        except ValueError as exc:
            self.status.setText(f"{exc}.")
            import tetragon_place

            tetragon_place.message(f"{exc}.", error=True)
            return
        title = next(d["title"] for d in self.session.project["drawings"] if d["id"] == drawing_id)
        self.status.setText(f"Placing {title}…")

        def done(ok, text):
            if not ok:
                self.status.setText(text)

        self.session.edit((), (), f"{sheet['number']}: {title} placed", done, sheets=[record])

    def export_pdf(self, path=None):
        """Write the sheet's PDF page, as composed."""
        from types import SimpleNamespace

        from tetragon.native_sheets import write_pdf

        sheet = self.sheet()
        if self.svg is None or sheet is None:
            return None
        if path is None:
            name = f"{sheet['number']} - {sheet['name']}.pdf"
            path, _ = QtGui.QFileDialog.getSaveFileName(
                self, "Export PDF", str(Path.home() / name), "PDF (*.pdf)"
            )
            if not path:
                return None
        page = {"paper": sheet["paper"], "title": sheet["name"]}
        write_pdf([(page, None, SimpleNamespace(Symbol=self.svg))], Path(path), sheet["name"])
        self.status.setText(f"Exported {Path(path).name}.")
        return Path(path)


class SheetCanvas(QtGui.QWidget):
    """The sheet on its paper: the wheel zooms about the cursor, a drag pans, a double-click
    fits it, as Revit's sheet views do. On a sheet of several views a view drags to a new
    place (`dragged(drawing id, its new centre x, y)` in paper mm)."""

    dragged = QtCore.Signal(str, float, float)
    dropped = QtCore.Signal(str, float, float)  # a view dropped on the paper: its id, x, y mm

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rects = {}  # draggable views: drawing id -> (left, top, width, height), paper mm
        self.moving = None  # (drawing id, where the drag started, its offset so far)
        self.setMouseTracking(True)
        self.renderer = None
        self.paper = PAPER["A3"]
        self.zoom = None  # pixels per paper mm; None fits the sheet
        self.offset = QtCore.QPointF(0, 0)
        self.drag = None
        self.cache = None  # (zoom, pixmap)
        self.setMinimumSize(320, 240)
        self.setAccessibleName("Sheet canvas")

    def set_svg(self, svg, paper):
        from tetragon.sheet_composition import qt_text

        text = svg.decode("utf-8") if isinstance(svg, bytes) else svg
        renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(qt_text(text).encode("utf-8")))
        if not renderer.isValid():
            return
        first = self.renderer is None or paper != self.paper
        self.renderer, self.paper, self.cache = renderer, paper, None
        if first:
            self.fit()
        self.update()

    def fit(self):
        if not self.paper:
            return
        w, h = self.paper
        margin = 24
        self.zoom = max(0.05, min((self.width() - margin) / w, (self.height() - margin) / h))
        self.offset = QtCore.QPointF(
            (self.width() - w * self.zoom) / 2, (self.height() - h * self.zoom) / 2
        )
        self.cache = None
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.renderer is not None and self.cache is None:
            self.fit()

    def page(self):
        w, h = self.paper
        return QtCore.QRectF(self.offset.x(), self.offset.y(), w * self.zoom, h * self.zoom)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor("#8c8c8c"))
        if self.renderer is None or self.zoom is None:
            painter.setPen(QtGui.QColor("#f0f0f0"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Drawing the sheet…")
            return
        target = self.page()
        ratio = self.devicePixelRatioF()
        pixels = target.width() * target.height() * ratio * ratio
        if pixels > 60e6:  # very close in: draw the vectors straight
            painter.fillRect(target, Qt.white)
            self.renderer.render(painter, target)
            self.paint_moving(painter)
            return
        if self.cache is None or self.cache[0] != self.zoom:
            image = QtGui.QPixmap(int(target.width() * ratio), int(target.height() * ratio))
            image.setDevicePixelRatio(ratio)
            image.fill(Qt.white)
            sheet = QtGui.QPainter(image)
            sheet.setRenderHint(QtGui.QPainter.Antialiasing)
            self.renderer.render(sheet, QtCore.QRectF(0, 0, target.width(), target.height()))
            sheet.end()
            self.cache = (self.zoom, image)
        painter.drawPixmap(target.topLeft(), self.cache[1])
        self.paint_moving(painter)

    def paint_moving(self, painter):
        """Where the view being dragged will go, outlined in blue as Revit outlines it."""
        if self.moving is None:
            return
        view, _, (dx, dy) = self.moving
        rect = self.rects.get(view)
        if rect is None:
            self.moving = None
            return
        left, top, w, h = rect
        pen = QtGui.QPen(QtGui.QColor("#0070ff"))
        pen.setWidthF(1.5)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.drawRect(
            QtCore.QRectF(
                self.offset.x() + (left + dx) * self.zoom,
                self.offset.y() + (top + dy) * self.zoom,
                w * self.zoom,
                h * self.zoom,
            )
        )

    def wheelEvent(self, event):
        if self.zoom is None:
            return
        factor = 1.0015 ** event.angleDelta().y()
        point = event.position()
        zoom = max(0.05, min(60.0, self.zoom * factor))
        scale = zoom / self.zoom
        self.offset = QtCore.QPointF(
            point.x() - (point.x() - self.offset.x()) * scale,
            point.y() - (point.y() - self.offset.y()) * scale,
        )
        self.zoom = zoom
        self.update()

    def on_paper(self, point):
        return (
            (point.x() - self.offset.x()) / self.zoom,
            (point.y() - self.offset.y()) / self.zoom,
        )

    def view_at(self, point):
        if self.zoom is None:
            return None
        x, y = self.on_paper(point)
        for id, (left, top, w, h) in self.rects.items():
            if left <= x <= left + w and top <= y <= top + h:
                return id
        return None

    def mousePressEvent(self, event):
        view = self.view_at(event.position())
        if view is not None and event.button() == Qt.LeftButton:
            self.moving = (view, self.on_paper(event.position()), (0.0, 0.0))
            return
        self.drag = (event.position(), QtCore.QPointF(self.offset))

    def mouseMoveEvent(self, event):
        if self.moving is not None:
            view, (x0, y0), _ = self.moving
            x, y = self.on_paper(event.position())
            self.moving = (view, (x0, y0), (x - x0, y - y0))
            self.update()
            return
        if self.drag is not None:
            start, offset = self.drag
            self.offset = offset + (event.position() - start)
            self.update()
            return
        hover = self.view_at(event.position()) is not None
        self.setCursor(Qt.OpenHandCursor if hover else Qt.ArrowCursor)

    def mouseReleaseEvent(self, event):
        self.drag = None
        if self.moving is not None:
            view, _, (dx, dy) = self.moving
            self.moving = None
            self.update()
            if abs(dx) > 0.5 or abs(dy) > 0.5:
                rect = self.rects.get(view)
                if rect is not None:
                    left, top, w, h = rect
                    self.dragged.emit(view, left + w / 2 + dx, top + h / 2 + dy)

    def mouseDoubleClickEvent(self, event):
        self.fit()

    def dropped_view(self, event):
        """The view a drag carries from the project browser, if it can land here."""
        data = event.mimeData()
        if self.zoom is None or data is None or not data.hasFormat(VIEW_MIME):
            return None
        return bytes(data.data(VIEW_MIME)).decode("utf-8") or None

    def dragEnterEvent(self, event):
        try:
            if self.dropped_view(event):
                event.acceptProposedAction()
        except Exception:  # an exception out of a Qt event handler can take FreeCAD down
            event.ignore()

    def dragMoveEvent(self, event):
        try:
            if self.dropped_view(event):
                event.acceptProposedAction()
        except Exception:
            event.ignore()

    def dropEvent(self, event):
        try:
            view = self.dropped_view(event)
            if view is None:
                return
            event.acceptProposedAction()
            x, y = self.on_paper(event.position())
            QtCore.QTimer.singleShot(0, lambda: self.dropped.emit(view, x, y))
        except Exception:
            event.ignore()


class NewSheet(QtGui.QDialog):
    """Revit's Sheet with Place View: its number (the next one), name and title block size, and
    the views to place on it, ticked in a list; they go side by side, to be dragged."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New Sheet")
        self.project = project
        form = QtGui.QFormLayout(self)
        self.number = QtGui.QLineEdit(placing.next_sheet_number(project))
        self.number.setAccessibleName("Sheet Number")
        form.addRow("Sheet Number:", self.number)
        self.name = QtGui.QLineEdit("Unnamed")
        self.name.setAccessibleName("Sheet Name")
        form.addRow("Sheet Name:", self.name)
        self.paper = QtGui.QComboBox()
        self.paper.addItems(list(PAPER))
        self.paper.setCurrentText("A3")
        form.addRow("Title block:", self.paper)
        self.views = QtGui.QListWidget()
        self.views.setAccessibleName("Views")
        # Views on no other sheet: a view sits on one sheet, as in Revit.
        for drawing in placing.unplaced_views(project):
            item = QtGui.QListWidgetItem(drawing["title"])
            item.setData(Qt.UserRole, drawing["id"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.views.addItem(item)
        form.addRow("Place views:", self.views)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def chosen(self):
        return [
            self.views.item(i).data(Qt.UserRole)
            for i in range(self.views.count())
            if self.views.item(i).checkState() == Qt.Checked
        ]

    def sheet(self):
        return placing.new_sheet(
            self.project,
            self.chosen(),
            self.number.text(),
            self.name.text(),
            self.paper.currentText(),
        )


def new_sheet(dialog=None):
    """View › Sheet: a sheet of the views chosen, saved to the project; it opens, drawn."""
    import FreeCAD as App
    import tetragon_place

    session = tetragon_place.session_for(App.ActiveDocument)
    if session is None or not session.can_edit():
        tetragon_place.message("Open a project live to make sheets of its views.", error=True)
        return None
    if not session.project.get("drawings"):
        tetragon_place.message("The project has no views to put on a sheet.", error=True)
        return None
    if not placing.unplaced_views(session.project):
        tetragon_place.message(
            "Every view is on a sheet already: a view sits on one sheet. Duplicate one to place "
            "it again.",
            error=True,
        )
        return None
    dialog = dialog or NewSheet(session.project)
    if dialog.exec_() != QtGui.QDialog.Accepted or not dialog.number.text().strip():
        return None
    try:
        sheet = dialog.sheet()
    except ValueError as exc:
        tetragon_place.message(str(exc), error=True)
        return None

    def done(ok, text):
        tetragon_place.message(text, error=not ok)
        if ok:
            open_composed(session, sheet["id"])

    session.edit((), (), sheet_title(sheet), done, sheets=[sheet])
    return sheet


class PlaceView(QtGui.QDialog):
    """Revit's Place View: the views on no sheet, one to add to the sheet in front."""

    def __init__(self, project, sheet, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Views")
        layout = QtGui.QVBoxLayout(self)
        layout.addWidget(QtGui.QLabel(f"Add a view to {sheet['number']} - {sheet['name']}:"))
        self.views = QtGui.QListWidget()
        self.views.setAccessibleName("Views")
        for drawing in placing.unplaced_views(project):
            item = QtGui.QListWidgetItem(drawing["title"])
            item.setData(Qt.UserRole, drawing["id"])
            self.views.addItem(item)
        if self.views.count():
            self.views.setCurrentRow(0)
        self.views.itemDoubleClicked.connect(lambda _: self.accept())
        layout.addWidget(self.views)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Cancel)
        add = buttons.addButton("Add View to Sheet", QtGui.QDialogButtonBox.AcceptRole)
        add.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def chosen(self):
        item = self.views.currentItem()
        return item.data(Qt.UserRole) if item is not None else None


def front_sheet():
    """The sheet of views in front, or None."""
    area = mdi()
    front = area.activeSubWindow() if area is not None else None
    for window in list(_sheets.values()):
        try:
            if isinstance(window, ComposedSheetWindow) and window.frame is front:
                return window
        except RuntimeError:  # its window closed
            continue
    return None


def place_view(dialog=None):
    """View › Sheet Composition › Place View: a view on no sheet added to the sheet in front."""
    import tetragon_place

    window = front_sheet()
    if window is None:
        tetragon_place.message(
            "Open a sheet to place views on it: double-click it under Sheets (all).", error=True
        )
        return None
    session = window.session
    if not session.can_edit():
        tetragon_place.message("Open the project live to place views on its sheets.", error=True)
        return None
    if not placing.unplaced_views(session.project):
        tetragon_place.message(
            "Every view is on a sheet already: a view sits on one sheet.", error=True
        )
        return None
    dialog = dialog or PlaceView(session.project, window.sheet(), window)
    if dialog.exec_() != QtGui.QDialog.Accepted or dialog.chosen() is None:
        return None
    window.place(dialog.chosen())
    return dialog.chosen()
