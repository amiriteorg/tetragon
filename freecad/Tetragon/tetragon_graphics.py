"""Revit's Visibility/Graphics per view in a live Tetragon model: the view in front shows its
drawing's saved categories and Hide in View (tetragon.view_graphics), the others theirs when
they come in front.

FreeCAD shares one scene between a document's views, so a view's visibility is applied when
it is activated and after each revision: what it hides is hidden and its halftone categories
are drawn see-through; what the last view hid is shown again. Only what this module changed is
given back, so elements the user hid otherwise stay hidden.
"""

from __future__ import annotations

from PySide import QtCore

from tetragon import view_graphics

HALFTONE_TRANSPARENCY = 60
_state = {"applied": {}, "watching": False, "pending": False}


def watch():
    """Follow the active view (once)."""
    if _state["watching"]:
        return
    import tetragon_views

    area = tetragon_views.mdi()
    if area is None:
        return
    area.subWindowActivated.connect(lambda _: later())
    _state["watching"] = True


def later():
    if not _state["pending"]:
        _state["pending"] = True
        QtCore.QTimer.singleShot(0, apply_active)


def apply_active():
    """The active working view's visibility, applied to its model."""
    _state["pending"] = False
    try:
        import FreeCAD as App
        import tetragon_views

        record = tetragon_views.active_record()
        if record is None or record["doc"] not in App.listDocuments():
            return
        doc = App.getDocument(record["doc"])
        project = tetragon_views.project_of(record) or {}
        apply(doc, tetragon_views.drawing_of(record), project)
    except Exception:  # a convenience: never take a view switch down
        import traceback

        import FreeCAD as App

        App.Console.PrintError("Tetragon view graphics: " + traceback.format_exc())


def apply(doc, drawing, project):
    """Show `drawing`'s Visibility/Graphics in the model `doc` (None: a {3D} view's: none)."""
    objects = {o.TetragonId: o for o in doc.Objects if getattr(o, "TetragonId", None)}
    hidden, halftone = view_graphics.live_ids(drawing, project)
    applied = _state["applied"].get(doc.Name, {"hidden": set(), "halftone": set(), "was": {}})
    visible = {id for id, o in objects.items()
               if o.ViewObject is not None and o.ViewObject.Visibility}  # fmt: skip
    # A revision can make an element's object again, shown and opaque: what this module did
    # counts only where it still holds.
    applied = {
        "hidden": {id for id in applied["hidden"] if id in objects and id not in visible},
        "halftone": {
            id
            for id in applied["halftone"]
            if id in objects
            and getattr(objects[id].ViewObject, "Transparency", 0) >= HALFTONE_TRANSPARENCY
        },  # fmt: skip
        "was": applied.get("was", {}),
    }
    change = view_graphics.live_changes(applied, {"hidden": hidden, "halftone": halftone}, visible)
    was = dict(applied.get("was", {}))
    for id in change["show"]:
        if id in objects and objects[id].ViewObject is not None:
            objects[id].ViewObject.Visibility = True
    for id in change["hide"]:
        objects[id].ViewObject.Visibility = False
    for id in change["unhalftone"]:
        if id in objects and objects[id].ViewObject is not None and id in was:
            objects[id].ViewObject.Transparency = was.pop(id)
    for id in change["halftone"]:
        view = objects[id].ViewObject if id in objects else None
        if view is not None and hasattr(view, "Transparency"):
            was[id] = view.Transparency
            view.Transparency = max(view.Transparency, HALFTONE_TRANSPARENCY)
    _state["applied"][doc.Name] = {**change["applied"], "was": was}
    return change


def hidden_by_views(doc_name):
    """The elements hidden only to show the view in front's Visibility/Graphics: other views
    draw them as theirs has them (tetragon_views.cut_fill)."""
    return set(_state["applied"].get(doc_name, {}).get("hidden", ()))
