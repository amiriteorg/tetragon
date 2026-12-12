"""Model-linked TechDraw pages and vector PDF output using FreeCAD's bundled Qt."""

import hashlib
import json

PAPER = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}

# Sheets already drawn from exactly their view's inputs, by document and view (see
# create_pages).
PREDRAWN = {}
# Why a sheet's view failed, by (document, view): FreeCAD keeps only its "Invalid" state.
FAILED = {}
# While set, sheet views keep the content they were saved with instead of drawing it again:
# a live session opens a build's model this way and then removes its sheets (see
# freecad_native.open_live_model).
HELD = {"sheets": False}


def sheet_inputs(obj):
    """What a sheet view draws: its source element ids, and its drawing and project with the
    view's own cut position and scale and the elements' current parameters."""
    project = json.loads(obj.ProjectSnapshot)
    drawing = json.loads(obj.DrawingDefinition)
    drawing["position_mm"], drawing["scale"] = obj.CutPosition.Value, obj.ViewScale
    current = {o.TetragonId: o.Proxy.current_spec(o) for o in obj.SourceObjects}
    project["elements"] = [current.get(e["id"], e) for e in project["elements"]]
    return list(current), drawing, project


def selection(ids, drawing):
    return [id for id in ids if drawing.get("element_ids") is None or id in drawing["element_ids"]]


def phase_selection(ids, drawing, project, proposal, existing=None):
    """The objects a view draws, by id, the styles its phase filter gives them
    (tetragon.phasing.view_elements) and what hides its demolished elements: `proposal` holds
    the model as proposed, `existing` the building as it stood (a build makes it where a view
    draws from it). A model without phases draws the view's selection of `ids`, as always.
    The view's Visibility/Graphics (tetragon.view_graphics) drops what it hides and draws
    its halftone categories halftone."""
    from tetragon import phasing
    from tetragon.view_graphics import filtered

    if not phasing.phased(project):
        selected = {id: proposal[id] for id in selection(ids, drawing)}
        return (*filtered(selected, None, drawing, project), None)
    chosen = drawing.get("element_ids")
    selected = {}
    for id, (source, _) in phasing.view_elements(project, drawing).items():
        if chosen is not None and id not in chosen:
            continue
        pool = existing if source == "existing" and existing is not None else proposal
        if id in pool:
            selected[id] = pool[id]
    styles = phasing.styles(project, drawing) or None
    # Revit's Visibility/Graphics, the view's own or its template's.
    selected, styles = filtered(selected, styles, drawing, project)
    # Demolished elements are hidden by the building as it stood, not as it is proposed.
    occluders = None
    if existing is not None and styles and "demolished" in styles.values():
        occluders = {
            id: obj for id, obj in existing.items() if id not in selected or selected[id] is not obj
        }
    return selected, styles, occluders


def inputs_digest(ids, drawing, project):
    return hashlib.sha256(json.dumps([ids, drawing, project]).encode()).hexdigest()


class SheetProxy:
    def __init__(self, obj, objects, drawing, project):
        obj.addProperty("App::PropertyLinkList", "SourceObjects", "Tetragon")
        obj.addProperty("App::PropertyString", "DrawingDefinition", "Tetragon")
        obj.addProperty("App::PropertyString", "ProjectSnapshot", "Tetragon")
        obj.addProperty("App::PropertyString", "TetragonDrawingId", "Tetragon")
        obj.addProperty("App::PropertyDistance", "CutPosition", "Drawing")
        obj.addProperty("App::PropertyIntegerConstraint", "ViewScale", "Drawing")
        obj.SourceObjects = list(objects.values())
        obj.DrawingDefinition = json.dumps(drawing)
        obj.ProjectSnapshot = json.dumps(project)
        obj.TetragonDrawingId = drawing["id"]
        obj.CutPosition = drawing["position_mm"]
        obj.ViewScale = (drawing["scale"], 1, 1000, 1)
        for name in ("DrawingDefinition", "ProjectSnapshot", "TetragonDrawingId"):
            obj.setEditorMode(name, 1)
        obj.Proxy = self

    def execute(self, obj):
        from tetragon.drawings import drawing_svg

        if HELD["sheets"]:
            return
        content = PREDRAWN.get((obj.Document.Name, obj.Name))
        if content is None:
            from tetragon import phasing

            ids, drawing, project = sheet_inputs(obj)
            if phasing.needs_existing(project, drawing):
                # Drawn by the build from the building as it stood, which this model (the
                # proposal) doesn't hold: the view keeps what the build drew.
                if obj.Symbol:
                    return
                FAILED[obj.Document.Name, obj.Name] = (
                    "a view of the building as it stood is drawn only by a build"
                )
                raise ValueError(FAILED[obj.Document.Name, obj.Name])
            all_objects = {o.TetragonId: o for o in obj.SourceObjects}
            selected, styles, occluders = phase_selection(ids, drawing, project, all_objects)
            try:
                content = drawing_svg(
                    selected, drawing, project["name"], project, styles, occluders
                )
            except Exception as error:
                # FreeCAD keeps only "Invalid" from a failed execute: the reason goes to the
                # caller through FAILED.
                FAILED[obj.Document.Name, obj.Name] = str(error)
                raise
        if obj.Symbol != content:
            obj.Symbol = content

    def dumps(self):
        return {"version": 1}

    def loads(self, state):
        pass


def create_pages(doc, objects, project, output, sheets=None):
    """`sheets` (tetragon.subtasks.Sheets) holds the sheets drawn outside this process from a
    snapshot of the built shapes; each view takes the one drawn from its exact inputs."""
    result = []
    for drawing in project["drawings"]:
        width, height = PAPER[drawing["paper"]]
        page = doc.addObject("TechDraw::DrawPage", "Sheet_" + drawing["id"])
        page.Label = (drawing.get("sheet_number") or drawing["id"]) + " - " + drawing["title"]
        template = doc.addObject("TechDraw::DrawSVGTemplate", "Template_" + drawing["id"])
        filename = output / ("template_" + drawing["paper"] + ".svg")
        if not filename.exists():
            filename.write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:freecad="http://www.freecadweb.org/wiki/index.php?title=Svg_Namespace" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}"><g id="drawing-border"/></svg>'
            )
        template.Template = str(filename)
        page.Template = template
        view = doc.addObject("TechDraw::DrawViewSymbolPython", "View_" + drawing["id"])
        SheetProxy(view, objects, drawing, project)
        page.Views = page.Views + [view]
        view.ScaleType = "Custom"
        view.Scale = 1
        view.X, view.Y = width / 2, height / 2
        view.LockPosition = True
        result.append((drawing, page, view))
    try:
        if sheets is not None:
            for _drawing, _page, view in result:
                inputs = sheet_inputs(view)
                content = sheets.drawn.get(inputs_digest(*inputs)) or sheets.draw(*inputs)
                if content is not None:
                    PREDRAWN[doc.Name, view.Name] = content
        doc.recompute()
    finally:
        PREDRAWN.clear()
    for drawing, _page, view in result:
        if not view.Symbol or "Invalid" in view.State:
            reason = FAILED.pop((doc.Name, view.Name), None)
            raise ValueError(
                f"Native sheet {drawing['id']} failed to generate"
                + (f": {reason}" if reason else "")
            )
    return result


def write_pdf(pages, path, title):
    from PySide import QtCore, QtGui, QtSvg

    from tetragon.sheet_composition import qt_text

    # The worker is headless; QPdfWriter needs fonts but not FreeCADGui.
    app = QtGui.QApplication.instance() or QtGui.QApplication([])
    writer = QtGui.QPdfWriter(str(path))
    writer.setResolution(254)
    writer.setTitle(title)
    writer.setCreator("Tetragon / FreeCAD")
    painter = QtGui.QPainter()
    try:
        for i, (drawing, _, view) in enumerate(pages):
            width, height = PAPER[drawing["paper"]]
            writer.setPageSize(
                QtGui.QPageSize(QtCore.QSizeF(width, height), QtGui.QPageSize.Millimeter)
            )
            writer.setPageMargins(QtCore.QMarginsF(0, 0, 0, 0))
            if i == 0:
                if not painter.begin(writer):
                    raise RuntimeError("Cannot initialize PDF painter")
            elif not writer.newPage():
                raise RuntimeError("Cannot add PDF page")
            renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(qt_text(view.Symbol).encode()))
            if not renderer.isValid():
                raise ValueError("Invalid sheet SVG; PDF not published")
            renderer.render(painter, QtCore.QRectF(0, 0, width * 10, height * 10))
    finally:
        if painter.isActive():
            painter.end()
    # Keep the application alive throughout writing, including font finalization.
    app.processEvents()
