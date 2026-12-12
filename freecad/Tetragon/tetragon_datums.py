"""Revit's selection of what a live Tetragon floor plan draws but FreeCAD has no objects for: a
click on a grid line, a room separation line or a room's tag selects it, highlighted in Revit's
blue, and Delete (or the Delete key) removes it from the project, saved through the session like
any edit. Esc, or a click anywhere else, lets it go. Only while no tool runs; a click on a grid's
bubble still renames the grid (tetragon_grid_bubbles).

So do the view's annotations: a click on a note's text, a dimension or a region's edge selects
it, as does a click inside a filled or masking region with nothing else there. Properties shows
what it has to edit; Move (MV) and Copy (CO) take it, and Delete removes it from the view.
"""

from __future__ import annotations

import math

from PySide import QtCore

Qt = QtCore.Qt
PICK_PIXELS = 8  # how close to a line a click selects it (screen px)
BLUE = (0.0, 0.44, 1.0)  # Revit's selection


def watch(record):
    """Select datums and rooms by a click in this view, if it is a floor plan, and annotations
    in a section or elevation too (tetragon_views.register calls it once)."""
    import tetragon_views

    from tetragon.view_tools import in_section

    if not record["spec"].get("level") and not in_section(tetragon_views.drawing_of(record) or {}):
        return
    viewport = record["view"].graphicsView().viewport()
    picks = Picks(record, viewport)
    viewport.installEventFilter(picks)
    record["datum_picks"] = picks


def plan_point(record, position):
    """The plan point at the level's height under a click (device px from the bottom)."""
    view = record["view"]
    point = view.getPoint(*position)
    direction = view.getViewDirection()
    if abs(direction[2]) < 1e-6:
        return None
    t = (level_height(record) - point[2]) / direction[2]
    return (point[0] + t * direction[0], point[1] + t * direction[1])


def level_height(record):
    import tetragon_views

    project = tetragon_views.project_of(record) or {}
    storey = next(
        (s for s in project.get("storeys", []) if s["id"] == record["spec"]["level"]), None
    )
    return storey["elevation_mm"] if storey else 0.0


def hit_at(record, position):
    """(kind, record) of what a click selects, or None: the view's annotations ("annotation")
    first, then datums and rooms, then the region it falls inside. In a section or elevation,
    its annotations only, picked in its plane."""
    import tetragon_views

    from tetragon.view_tools import (
        annotation_at,
        datum_at,
        in_section,
        region_at,
        screen_scale,
        view_point,
    )

    project = tetragon_views.project_of(record)
    drawing = tetragon_views.drawing_of(record) or {}
    view = record["view"]
    x, y = position
    if in_section(drawing):
        point = view_point(drawing, tuple(view.getPoint(x, y)), tuple(view.getViewDirection()))
    else:
        point = plan_point(record, position)
    if not project or point is None:
        return None
    pixels = round(PICK_PIXELS * screen_scale(view))
    tolerance = math.dist(tuple(view.getPoint(x, y)), tuple(view.getPoint(x + pixels, y)))
    from tetragon.detail_components import family_map

    found = annotation_at(drawing, point, tolerance, family_map(project)) or keynote_at(
        project, drawing, point, tolerance)  # fmt: skip
    if found is not None:
        return "annotation", found
    if in_section(drawing):
        found = region_at(drawing, point)
        return ("annotation", found) if found is not None else None
    found = datum_at(project, record["spec"]["level"], point, tolerance)
    if found is None and region_at(drawing, point) is not None:
        found = "annotation", region_at(drawing, point)
    return found


def keynote_at(project, drawing, point, tolerance):
    """The keynote whose box or leader a click falls on, as the view draws it now (an Element
    keynote at its element: tetragon.keynotes.resolve), or None."""
    from tetragon.dimension_refs import resolve_drawing
    from tetragon.view_tools import annotation_at

    keyed = {a["id"]: a for a in drawing.get("annotations", []) if a["kind"] == "keynote"}
    if not keyed:
        return None
    drawn = resolve_drawing(drawing, project)
    notes = [a for a in drawn["annotations"] if a["id"] in keyed]
    found = annotation_at({**drawn, "annotations": notes}, point, tolerance)
    return keyed[found["id"]] if found is not None else None


class Picks(QtCore.QObject):
    """A floor plan's clicks on its grid lines, room separation lines and room tags: they select
    it and go no further, so FreeCAD neither selects nor navigates. Other clicks pass, and let
    the selection go."""

    BUTTONS = (
        QtCore.QEvent.MouseButtonPress,
        QtCore.QEvent.MouseButtonRelease,
        QtCore.QEvent.MouseButtonDblClick,
    )

    def __init__(self, record, parent):
        super().__init__(parent)
        self.record = record
        self.pressed = None

    def eventFilter(self, widget, event):
        # An exception out of an event filter takes FreeCAD down (PySide 6.8 crashes reporting
        # it): say what failed and let the event go on.
        try:
            return self.filtered(widget, event)
        except Exception:
            import traceback

            import FreeCAD as App

            App.Console.PrintError("Tetragon datum selection: " + traceback.format_exc())
            return False

    def filtered(self, widget, event):
        import tetragon_grid_bubbles

        kind = event.type()
        if kind == QtCore.QEvent.KeyPress and event.key() == Qt.Key_Escape:
            clear(self.record)
            return False
        if kind not in self.BUTTONS or event.button() != Qt.LeftButton:
            return False
        if tetragon_grid_bubbles.editable(self.record) is None:
            return False
        ratio = widget.devicePixelRatioF()
        point = event.position()
        # Whole device pixels from the bottom, as Coin counts them: View3D's getPoint takes
        # no fractions.
        position = (round(point.x() * ratio), round((widget.height() - point.y()) * ratio))
        if tetragon_grid_bubbles.bubble_at(self.record, position) is not None:
            return False  # the bubble's: it renames the grid
        if kind == QtCore.QEvent.MouseButtonDblClick:
            hit = hit_at(self.record, position)
            if hit is None or hit[0] != "annotation" or hit[1]["kind"] != "note":
                return False
            note_id = hit[1]["id"]
            QtCore.QTimer.singleShot(0, lambda: edit_text(self.record, note_id))
            return True
        if kind == QtCore.QEvent.MouseButtonPress:
            self.pressed = hit_at(self.record, position)
            if self.pressed is None:
                clear(self.record)
                return False
            return True
        if self.pressed is None:
            return False
        if kind == QtCore.QEvent.MouseButtonRelease:
            datum, self.pressed = self.pressed, None
            QtCore.QTimer.singleShot(0, lambda: select(self.record, *datum))
        return True


def select(record, kind, datum):
    """Select a datum or room in this view: highlight it, and let FreeCAD's selection go."""
    import FreeCADGui as Gui
    import tetragon_place
    import tetragon_views
    from pivy import coin

    from tetragon.detailing import depth_of, view_frame
    from tetragon.view_tools import (
        ANNOTATION_NAMES,
        annotation_lines,
        datum_lines,
        datum_name,
        in_section,
    )

    clear(record)
    Gui.Selection.clearSelection()
    drawing = tetragon_views.drawing_of(record) or {}
    # Over the cut fill, the regions and the annotations (tetragon_detailing); in a section or
    # elevation, in its plane at the annotation's depth, a little nearer the viewer.
    z = -record["spec"]["cut"][1] + 2 if record["spec"].get("cut") else level_height(record)
    if in_section(drawing) and kind == "annotation":
        to3d, depth = view_frame(drawing)[1], depth_of(drawing, datum["points"][0])
        look = record["spec"]["direction"]

        def placed(q):
            return tuple(m - 8 * d for m, d in zip(to3d(q, depth), look, strict=True))
    else:

        def placed(q):
            return (q[0], q[1], z)

    node = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = BLUE
    material.emissiveColor = BLUE
    style = coin.SoDrawStyle()
    style.lineWidth = 3
    for child in (pick, material, style):
        node.addChild(child)
    if kind == "annotation":
        from tetragon.detail_components import family_map

        lines = annotation_lines(datum, drawing, family_map(tetragon_views.project_of(record)))
        name = ANNOTATION_NAMES[datum["kind"]]
    else:
        lines, name = datum_lines(kind, datum), datum_name(kind, datum)
    for line in lines:
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(line), [placed(q) for q in line])
        shape = coin.SoLineSet()
        shape.numVertices.setValue(len(line))
        group = coin.SoSeparator()
        group.addChild(coords)
        group.addChild(shape)
        node.addChild(group)
    tetragon_views.layers(record["view"])[0].addChild(node)
    record["datum"] = (kind, datum["id"], node)
    tetragon_place.message(f"{name} selected. Delete removes it; Esc lets it go.")
    properties_later()


def properties_later():
    """Let Properties show what is selected now (it follows FreeCAD's selection itself)."""
    try:
        import tetragon_properties

        current = tetragon_properties._state["dock"]
        if current is not None:
            current.palette.later()
    except (ImportError, RuntimeError, AttributeError):
        pass


def edit_text(record, note_id):
    """Revit's text edit in place: a double-click on a note opens its lines to edit; OK saves
    them with its view."""
    import tetragon_grid_bubbles
    import tetragon_place
    import tetragon_views
    from PySide import QtGui

    from tetragon.properties import annotation_edited

    session = tetragon_grid_bubbles.editable(record)
    drawing = tetragon_views.drawing_of(record)
    note = next((a for a in (drawing or {}).get("annotations", []) if a["id"] == note_id), None)
    if session is None or note is None:
        return
    text, ok = QtGui.QInputDialog.getMultiLineText(None, "Edit Text", "Text:", note["text"])
    if not ok or text.strip() == note["text"]:
        return
    try:
        edited = annotation_edited(drawing, note_id, "text", text)
    except ValueError as exc:
        tetragon_place.message(str(exc), error=True)
        return
    session.edit(
        (),
        (),
        f"Edit Text in {drawing['title']}",
        lambda ok, message: tetragon_place.message(
            message if not ok else "Text edited.", error=not ok
        ),
        drawings=[edited],
    )


def selected_annotation(record):
    """The annotation selected in a view, and its drawing: (annotation, drawing), or None."""
    import tetragon_views

    held = (record or {}).get("datum")
    if held is None or held[0] != "annotation":
        return None
    drawing = tetragon_views.drawing_of(record)
    found = next((a for a in (drawing or {}).get("annotations", []) if a["id"] == held[1]), None)
    return (found, drawing) if found is not None else None


def clear(record):
    """Let the selected datum go, if there is one."""
    selected = record.pop("datum", None)
    if selected is None:
        return
    try:
        import tetragon_views

        tetragon_views.layers(record["view"])[0].removeChild(selected[2])
    except Exception:  # the view closed
        pass
    properties_later()


def delete_selected(session):
    """Delete (Revit's Delete) for a datum or room selected in the plan in front: remove it from
    the project. False if none is selected there."""
    import tetragon_place
    import tetragon_views

    from tetragon.view_tools import DATUM_FIELDS, datum_name

    record = tetragon_views.active_record()
    if record is None or record.get("datum") is None:
        return False
    kind, datum_id, _ = record["datum"]
    held = selected_annotation(record)
    clear(record)
    if kind == "annotation":
        from tetragon.view_tools import ANNOTATION_NAMES, with_annotation

        if held is None:
            tetragon_place.message("It is gone already.", error=True)
            return True
        annotation, drawing = held
        name = ANNOTATION_NAMES[annotation["kind"]]
        session.edit(
            (),
            (),
            f"Delete {name} in {drawing['title']}",
            lambda ok, text: tetragon_place.message(
                text if not ok else f"{name} deleted.", error=not ok
            ),
            drawings=[with_annotation(drawing, annotation, remove=True)],
        )
        return True
    datum = next(
        (r for r in session.project.get(DATUM_FIELDS[kind], []) if r["id"] == datum_id), None
    )
    if datum is None:
        tetragon_place.message("It is gone already.", error=True)
        return True
    name = datum_name(kind, datum)
    removal = {f"remove_{DATUM_FIELDS[kind]}": [datum_id]}
    session.edit(
        (),
        (),
        f"Delete {name}",
        lambda ok, text: tetragon_place.message(
            text if not ok else f"{name} deleted.", error=not ok
        ),
        **removal,
    )
    return True
