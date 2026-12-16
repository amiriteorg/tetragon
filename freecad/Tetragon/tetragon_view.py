"""The Tetragon workbench's view commands, as Revit's: zoom, temporary hide/isolate, hide in
view, Visibility/Graphics, visual styles, Select All Instances, Properties, Keyboard Shortcuts
and Revit navigation in Tetragon models (see tetragon.view_tools).

FreeCAD's GUI is reached through tetragon_live.FreeCADView, so these run without it in tests.
"""

from __future__ import annotations

import json

from PySide import QtCore, QtGui

from tetragon import view_tools

Qt = QtCore.Qt
PREFERENCES = "User parameter:BaseApp/Preferences/Mod/Tetragon"
_state = {"temporary": {}, "reveal": {}, "view": None}


def gui_view():
    if _state["view"] is None:
        import tetragon_live

        _state["view"] = tetragon_live.FreeCADView()
    return _state["view"]


def navigation_on():
    try:
        import FreeCAD as App

        return App.ParamGet(PREFERENCES).GetBool("RevitNavigation", True)
    except ImportError:
        return True


def set_navigation(on):
    import FreeCAD as App

    App.ParamGet(PREFERENCES).SetBool("RevitNavigation", bool(on))
    for doc in App.listDocuments().values():
        if is_model(doc):
            gui_view().navigate(doc, view_tools.NAVIGATION if on else None)


def is_model(doc):
    return doc is not None and any(hasattr(o, "TetragonId") for o in doc.Objects)


def apply_navigation(doc, view=None):
    """Revit navigation in a Tetragon model's 3D views, if it's on (the default). Other
    documents keep FreeCAD's own setting."""
    if navigation_on() and is_model(doc):
        (view or gui_view()).navigate(doc, view_tools.NAVIGATION)


def temporary(doc):
    return _state["temporary"].setdefault(doc.Name, view_tools.TemporaryVisibility())


def revealing(doc):
    return _state["reveal"].setdefault(doc.Name, view_tools.RevealHidden())


def summary(doc_name):
    reveal = _state["reveal"].get(doc_name)
    if reveal is not None and reveal.active:
        return reveal.summary()
    state = _state["temporary"].get(doc_name)
    return state.summary() if state else ""


def show(view, doc, objects, ids, on):
    """Show or hide these elements, as Revit's Reveal Hidden Elements has it while on: what is
    hidden then stays shown, in magenta, and what is shown again loses the magenta."""
    reveal = revealing(doc)
    present = [id for id in ids if id in objects]
    if not reveal.active:
        view.set_visible([objects[id] for id in present], on)
        return
    if on:
        view.set_visible([objects[id] for id in present], True)
        view.tint([objects[id] for id in reveal.unhidden(present)], None)
    else:
        view.tint([objects[id] for id in reveal.hidden(present)], view_tools.REVEAL_COLOR)


def reveal_hidden(view, doc, objects):
    """Revit's Reveal Hidden Elements (RH): on, the model's hidden elements show in magenta;
    off, those not unhidden meanwhile hide again."""
    reveal = revealing(doc)
    if reveal.active:
        hide = [objects[id] for id in reveal.conceal() if id in objects]
        view.tint(hide, None)
        view.set_visible(hide, False)
        changed(view, doc, summary(doc.Name) or "Reveal Hidden Elements off.")
        return
    visible = [id for id, obj in objects.items() if view.visible(obj)]
    shown = [objects[id] for id in reveal.reveal(list(objects), visible)]
    if not shown:
        reveal.conceal()
        view.message("Nothing is hidden in this model.")
        return
    view.set_visible(shown, True)
    view.tint(shown, view_tools.REVEAL_COLOR)
    changed(view, doc)


def model(view):
    """The active Tetragon model: (document, objects by id, element records)."""
    doc = view.active_document()
    if not is_model(doc):
        return None, {}, []
    objects = {
        o.TetragonId: o
        for o in doc.Objects
        if hasattr(o, "TetragonId") and hasattr(o, "Specification")
    }
    elements = []
    for obj in objects.values():
        proxy = getattr(obj, "Proxy", None)
        elements.append(
            proxy.current_spec(obj)
            if hasattr(proxy, "current_spec")
            else json.loads(obj.Specification)
        )
    return doc, objects, elements


def run(command, view=None):
    """Carry out one of view_tools.SHORTCUTS' commands on the active model."""
    view = view or gui_view()
    if command in view_tools.VISUAL_STYLES:
        view.draw_style(view_tools.VISUAL_STYLES[command])
        return
    simple = {
        "Tetragon_ZoomToFit": "Std_ViewFitAll",
        "Tetragon_ZoomRegion": "Std_ViewBoxZoom",
        "Tetragon_ZoomOut": "Std_ViewZoomOut",
    }
    if command in simple:
        view.run(simple[command])
        return
    if command == "Tetragon_ZoomAllToFit":
        view.fit_all_views()
        return
    if command == "Tetragon_EditFamily":
        import tetragon_family_editor

        tetragon_family_editor.open_editor(view)
        return
    if command == "Tetragon_Sheet":
        import tetragon_sheets

        tetragon_sheets.new_sheet()
        return
    if command == "Tetragon_PlaceView":
        import tetragon_sheets

        tetragon_sheets.place_view()
        return
    if command == "Tetragon_Schedule":
        import tetragon_schedules

        tetragon_schedules.new_schedule()
        return
    if command in ("Tetragon_FloorPlan", "Tetragon_CeilingPlan"):
        import tetragon_views

        tetragon_views.new_floor_plan(
            mode="ceiling" if command == "Tetragon_CeilingPlan" else "cut"
        )
        return
    if command == "Tetragon_Matchline":
        matchlines(view)
        return
    if command == "Tetragon_DuplicateDependent":
        import tetragon_views

        tetragon_views.duplicate_view(dependent=True)
        return
    if command in ("Tetragon_DuplicateView", "Tetragon_DuplicateViewDetailing"):
        import tetragon_views

        tetragon_views.duplicate_view(detailing=command == "Tetragon_DuplicateViewDetailing")
        return
    if command == "Tetragon_TagAll":
        import tetragon_views

        tetragon_views.tag_all()
        return
    if command == "Tetragon_KeyboardShortcuts":
        KeyboardShortcuts(view).exec_()
        return
    if command in ("Tetragon_DesignOptions", "Tetragon_AddToSet"):
        import tetragon_options

        if command == "Tetragon_DesignOptions":
            tetragon_options.show(view)
        else:
            tetragon_options.add_selection_to_set(view)
        return
    tools = {
        "Tetragon_Wall": "wall",
        "Tetragon_Door": "door",
        "Tetragon_Window": "window",
        "Tetragon_Floor": "slab",
        "Tetragon_Roof": "roof",
        "Tetragon_Dormer": "dormer",
        "Tetragon_ExtrudedRoof": "extruded_roof",
        "Tetragon_Stair": "stair",
        "Tetragon_Shaft": "shaft",
        "Tetragon_OpeningByFace": "roof_opening_face",
        "Tetragon_VerticalOpening": "roof_opening_vertical",
        "Tetragon_WallOpening": "wall_opening",
        "Tetragon_Ramp": "ramp",
        "Tetragon_Tree": "tree",
        "Tetragon_Hedge": "hedge",
        "Tetragon_Lawn": "lawn",
        "Tetragon_Column": "column",
        "Tetragon_Fixture": "fixture",
        "Tetragon_Railing": "railing",
        "Tetragon_RailingOnStair": "railing_stair",
        "Tetragon_Ceiling": "ceiling",
        "Tetragon_Callout": "callout",
        "Tetragon_Move": "move",
        "Tetragon_Align": "align",
        "Tetragon_Copy": "copy",
        "Tetragon_Rotate": "rotate",
        "Tetragon_Trim": "trim",
        "Tetragon_DefinesSlope": "slope",
        "Tetragon_Drain": "drain",
        "Tetragon_ModifySubElements": "sub_elements",
        "Tetragon_ModelInPlace": "in_place",
        "Tetragon_InPlaceMass": "in_place_mass",
        "Tetragon_InPlaceBlend": "in_place_blend",
        "Tetragon_InPlaceRevolve": "in_place_revolve",
        "Tetragon_CurtainSystem": "curtain_system",
        "Tetragon_WallByFace": "wall_by_face",
        "Tetragon_FloorByFace": "floor_by_face",
        "Tetragon_RoofByFace": "roof_by_face",
        "Tetragon_DoorPanel": "door_panel",
        "Tetragon_CurtainPanel": "curtain_panel",
        "Tetragon_CurtainGrid": "curtain_grid",
        "Tetragon_EditBoundary": "boundary",
        "Tetragon_AttachTopBase": "attach",
        "Tetragon_DetachTopBase": "detach",
        "Tetragon_WallJoins": "wall_joins",
        "Tetragon_JoinGeometry": "join_geometry",
        "Tetragon_Paint": "paint",
        "Tetragon_SplitFace": "split_face",
        "Tetragon_UnjoinGeometry": "unjoin_geometry",
        "Tetragon_SwitchJoinOrder": "switch_join_order",
        "Tetragon_Demolish": "demolish",
        "Tetragon_Section": "section",
        "Tetragon_Elevation": "elevation",
        "Tetragon_Level": "level",
        "Tetragon_Grid": "grid",
        "Tetragon_Room": "room",
        "Tetragon_RoomSeparator": "separator",
        "Tetragon_MatchType": "match",
        "Tetragon_Component": "component",
        "Tetragon_Gutter": "gutter",
        "Tetragon_Sweep": "sweep",
        "Tetragon_Mirror": "mirror",
        "Tetragon_MirrorPickAxis": "mirror_pick",
        "Tetragon_ArrayRadial": "array_radial",
        "Tetragon_TrimSingle": "trim_single",
        "Tetragon_TrimMultiple": "trim_multiple",
        "Tetragon_Offset": "offset",
        "Tetragon_Split": "split",
        "Tetragon_Array": "array",
        "Tetragon_Dimension": "dimension",
        "Tetragon_AngularDimension": "angular_dimension",
        "Tetragon_Text": "text",
        "Tetragon_Tag": "tag",
        "Tetragon_SpotElevation": "spot_elevation",
        "Tetragon_DetailLine": "detail_line",
        "Tetragon_DetailComponent": "detail_component",
        "Tetragon_RepeatingDetail": "repeating_detail",
        "Tetragon_DetailGroup": "place_detail_group",
        "Tetragon_CreateDetailGroup": "create_detail_group",
        "Tetragon_CreateDetailFamily": "create_detail_family",
        "Tetragon_CreateProfileFamily": "create_profile_family",
        "Tetragon_Legend": "legend",
        "Tetragon_ElementKeynote": "element_keynote",
        "Tetragon_UserKeynote": "user_keynote",
        "Tetragon_KeynoteLegend": "keynote_legend",
        "Tetragon_PlaceGroup": "place_group",
        "Tetragon_ModelText": "model_text",
        "Tetragon_ModelLine": "model_line",
        "Tetragon_ScopeBox": "scope_box",
        "Tetragon_Toposurface": "toposurface",
        "Tetragon_FilledRegion": "filled_region",
        "Tetragon_RevisionCloud": "revision_cloud",
        "Tetragon_MaskingRegion": "masking_region",
    }
    if command in tools or command in ("Tetragon_Modify", "Tetragon_Repeat"):
        import tetragon_place

        if command == "Tetragon_Modify":
            tetragon_place.finish()
        elif command == "Tetragon_Repeat":
            tetragon_place.repeat()
        else:
            tetragon_place.start(tools[command])
        return
    if command == "Tetragon_OpenProject":
        import tetragon_live

        tetragon_live.open_project()
        return
    if command in ("Tetragon_Properties", "Tetragon_TypeProperties"):
        import tetragon_properties

        if command == "Tetragon_Properties":
            tetragon_properties.toggle()
        else:
            palette = tetragon_properties.dock().palette
            palette.refresh()
            palette.open_type_properties()
        return
    if command == "Tetragon_PasteAlignedLevels":
        paste_aligned_to_levels(view)
        return
    if command == "Tetragon_PasteAlignedCurrentView":
        paste_aligned_to_current_view(view)
        return
    if command == "Tetragon_PasteAlignedPickedLevel":
        import tetragon_place

        tetragon_place.start("paste_level")
        return
    if command in view_tools.FALLBACKS:
        edit(command, view)
        return
    if command in view_tools.SNAP_COMMANDS:
        import tetragon_place

        tetragon_place.snap_override(view_tools.SNAP_COMMANDS[command])
        return
    if command in ("Tetragon_FlipHand", "Tetragon_FlipFacing"):
        flip(command, view)
        return
    if command == "Tetragon_WallReveal":
        wall_reveal(view)
        return
    if command == "Tetragon_MultistoryStairs":
        multistory_stairs(view)
        return
    if command in ("Tetragon_Pin", "Tetragon_Unpin"):
        pin(command, view)
        return
    if command == "Tetragon_UpdateToFace":
        update_to_face(view)
        return
    if command == "Tetragon_CreateSimilar":
        create_similar(view)
        return
    if command in ("Tetragon_CreateGroup", "Tetragon_Ungroup", "Tetragon_UpdateGroup",
                   "Tetragon_EditGroup"):  # fmt: skip
        model_group(command, view)
        return
    from tetragon.ribbon import DRAW_COMMANDS

    if command in DRAW_COMMANDS or command in (
        "Tetragon_FinishEditMode",
        "Tetragon_CancelEditMode",
    ):
        import tetragon_place

        if command in DRAW_COMMANDS:
            tetragon_place.draw_mode(DRAW_COMMANDS[command])
        elif command == "Tetragon_FinishEditMode":
            tetragon_place.finish_edit_mode()
        else:
            tetragon_place.cancel_edit_mode()
        return
    if command in ("Tetragon_Filter", "Tetragon_SelectPrevious", "Tetragon_SelectAllVisible"):
        import tetragon_select

        {
            "Tetragon_Filter": tetragon_select.filter_selection,
            "Tetragon_SelectPrevious": tetragon_select.select_previous,
            "Tetragon_SelectAllVisible": tetragon_select.select_all_visible,
        }[command](view)
        return
    doc, objects, elements = model(view)
    if doc is None:
        view.message("Open a Tetragon model first.")
        return
    if command == "Tetragon_Default3DView":
        import tetragon_views

        tetragon_views.open_default_3d(doc)
        return
    if command in ("Tetragon_SelectionBox", "Tetragon_SectionBox"):
        selection_box(command, view, doc, objects)
        return
    if command == "Tetragon_VisibilityGraphics":
        saved = saved_view(view, doc)
        if saved is not None:  # a project view: saved with it, as Revit's
            ViewGraphics(view, *saved, elements).exec_()
            return
        VisibilityGraphics(view, doc, objects, elements).exec_()
        changed(view, doc)
        return
    if command == "Tetragon_RevealHidden":
        reveal_hidden(view, doc, objects)
        return
    selected = [id for id in view.selected_ids(doc.Name) if id in objects]
    state = temporary(doc)
    if command == "Tetragon_ResetTemporary":
        show(view, doc, objects, state.reset(), True)
        changed(view, doc, summary(doc.Name) or "Temporary Hide/Isolate reset.")
        return
    if not selected:
        view.message("Select elements first.")
        return
    visible = [id for id, obj in objects.items() if view.visible(obj)]
    if command == "Tetragon_SelectAllInstances":
        ids = view_tools.all_instances(elements, selected)
        view.select(doc, [objects[id] for id in ids])
        view.message(f"Selected {len(ids)} instance{'s' if len(ids) != 1 else ''}.")
        return
    if command in ("Tetragon_HideInView", "Tetragon_UnhideInView"):
        on = command == "Tetragon_UnhideInView"
        saved = saved_view(view, doc)
        if saved is not None:
            # A project view's Hide in View is saved with it (Drawing.hidden_elements); the
            # model shows it once saved (tetragon_graphics).
            from tetragon import view_graphics

            session, drawing = saved
            key = "unhide_elements" if on else "hide_elements"
            record = view_graphics.graphics_set(session.project, drawing["id"], **{key: selected})
            what = "Unhide in View" if on else "Hide in View"
            session.edit((), (), f"{what}: {len(selected)} in {drawing['title']}",
                         lambda ok, text: view.message(text), drawings=[record])  # fmt: skip
            if revealing(doc).active:  # Reveal Hidden's magenta follows, as Revit's
                show(view, doc, objects, selected, on)
            return
        state.forget(selected)
        show(view, doc, objects, selected, on)
        changed(view, doc)
        return
    kinds = view_tools.categories(elements, selected)
    hide = {
        "Tetragon_HideElement": lambda: state.hide(visible, selected),
        "Tetragon_IsolateElement": lambda: state.isolate(visible, selected),
        "Tetragon_HideCategory": lambda: state.hide_categories(elements, visible, kinds),
        "Tetragon_IsolateCategory": lambda: state.isolate_categories(elements, visible, kinds),
    }[command]()
    show(view, doc, objects, hide, False)
    changed(view, doc)


def selection_box(command, view, doc, objects):
    """Revit's Selection Box (BX): the 3D view in front, or the model's {3D} from a plan, section
    or elevation, cropped to a box a little clear of the selection. Section Box Off takes the
    box off the 3D view in front."""
    import tetragon_views

    record = tetragon_views.active_record()
    three_d = record is not None and record["spec"]["cut"] is None
    three_d = three_d and sum(1 for v in record["spec"].get("direction") or () if v) > 1
    if command == "Tetragon_SectionBox":
        if not three_d or not record["spec"].get("section_box"):
            view.message("This view has no section box.")
            return
        tetragon_views.section_box(record, None)
        view.message("Section box off.")
        return
    selected = [objects[i] for i in view.selected_ids(doc.Name) if i in objects]
    boxes = []
    for obj in selected:
        b = obj.Shape.BoundBox if not obj.Shape.isNull() else None
        if b is not None and b.isValid():
            boxes.append((b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))
    box = view_tools.section_box(boxes)
    if box is None:
        view.message("Select the elements to box first.")
        return
    if not three_d:
        record = tetragon_views.open_default_3d(doc)
    tetragon_views.section_box(record, box)
    count = f"{len(boxes)} element{'s' if len(boxes) != 1 else ''}"
    view.message(f"Section box round {count}: Section Box Off (Modify › View) takes it off.")


# Revit's clipboard: the elements of a live model copied with Copy to Clipboard (Ctrl+C).
_clipboard = {"doc": None, "ids": []}


def live_session(view, doing):
    """The live session of the model in front and its document, or (None, None) and a message
    that a project must be open live for `doing`."""
    import tetragon_live

    doc = view.active_document()
    session = tetragon_live._state["sessions"].get(doc.Name) if doc is not None else None
    if session is None or not session.project:
        view.message(f"Open a project live to {doing}.")
        return None, None
    return session, doc


def counted(records):
    """ "2 doors and 1 window", "3 elements": what records are, for a message."""
    from tetragon.live import CATEGORIES, SINGULAR

    kinds = {}
    for record in records:
        kinds[record["kind"]] = kinds.get(record["kind"], 0) + 1
    if len(kinds) > 2:
        return f"{len(records)} elements"
    return " and ".join(
        f"{n} {(SINGULAR[k] if n == 1 else CATEGORIES[k]).lower()}" for k, n in kinds.items()
    )


def flip(command, view):
    """Revit's Flip Hand and Flip Facing on the selected doors and windows of a live model, in
    one edit (tetragon.placing.flipped)."""
    session, doc = live_session(view, "flip its doors and windows")
    if session is None:
        return
    from tetragon import placing

    which = "hand" if command == "Tetragon_FlipHand" else "facing"
    try:
        records = placing.flipped(session.project["elements"], view.selected_ids(doc.Name), which)
    except ValueError as exc:
        view.message(str(exc))
        return
    label = f"Flip {'Hand' if which == 'hand' else 'Facing'}"
    count = counted(records)
    session.edit(
        records, (), label, lambda ok, text: view.message(f"{label}: {count}." if ok else text)
    )


def wall_reveal(view, dialog=None):
    """Revit's Wall Reveal, horizontal, on the selected walls of a live model: its height
    above the base, height, depth and face from a dialog, cut along each in one edit
    (tetragon.placing.wall_revealed)."""
    session, doc = live_session(view, "cut reveals in its walls")
    if session is None:
        return
    from tetragon import placing

    elements = {e["id"]: e for e in session.project["elements"]}
    walls = [elements[i] for i in view.selected_ids(doc.Name)
             if elements.get(i, {}).get("kind") == "wall"]  # fmt: skip
    if not walls:
        view.message("Wall Reveal: select the walls to cut it along.")
        return
    dialog = dialog or WallRevealDialog(view.main_window())
    if dialog.exec_() != QtGui.QDialog.Accepted:
        return
    z, height, depth, side, *shape = dialog.chosen()
    direction, offset, profile = shape if shape else ("horizontal", None, "rectangular")
    try:
        records = [placing.wall_revealed(w, z, height, depth, side, direction,
                                         offset if direction == "vertical" else None, profile)
                   for w in walls]  # fmt: skip
    except ValueError as exc:
        view.message(f"Wall Reveal: {exc}.")
        return
    session.edit(records, (), f"Wall Reveal on {len(records)} walls",
                 lambda ok, text: view.message(f"Reveal cut along {len(records)} walls."
                                               if ok else text))  # fmt: skip


class WallRevealDialog(QtGui.QDialog):
    """A wall reveal's direction, place, size, profile and face, as Revit's Horizontal and
    Vertical Reveal: a horizontal one's underside above the wall's base and its height; a
    vertical one's offset along the wall from its start, its base and its width."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Wall Reveal")
        form = QtGui.QFormLayout(self)
        self.direction = QtGui.QComboBox()
        self.direction.addItem("Horizontal", "horizontal")
        self.direction.addItem("Vertical", "vertical")
        form.addRow("Direction:", self.direction)
        self.z, self.height, self.depth, self.offset = (QtGui.QDoubleSpinBox() for _ in range(4))
        for box, top, value in ((self.z, 20000, 1000), (self.height, 1000, 20),
                                (self.depth, 200, 20), (self.offset, 100000, 1000)):  # fmt: skip
            box.setRange(0, top)
            box.setDecimals(0)
            box.setSuffix(" mm")
            box.setValue(value)
        self.z_label, self.size_label = QtGui.QLabel(), QtGui.QLabel()
        form.addRow("Offset along wall:", self.offset)
        form.addRow(self.z_label, self.z)
        form.addRow(self.size_label, self.height)
        form.addRow("Depth:", self.depth)
        self.profile = QtGui.QComboBox()
        for label, key in (("Rectangular", "rectangular"), ("V", "v"), ("Round", "round")):
            self.profile.addItem(label, key)
        form.addRow("Profile:", self.profile)
        self.side = QtGui.QComboBox()
        self.side.addItem("Exterior face", "exterior")
        self.side.addItem("Interior face", "interior")
        form.addRow("Face:", self.side)
        self.direction.currentIndexChanged.connect(self.directed)
        self.directed()
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def directed(self, *_):
        """Its fields as its direction names them: a vertical reveal's offset along the wall."""
        vertical = self.direction.currentData() == "vertical"
        self.offset.setEnabled(vertical)
        if _:  # switched: a vertical reveal runs up from the base, a horizontal one at 1000
            self.z.setValue(0 if vertical else 1000)
        self.z_label.setText("Base offset:" if vertical else "Offset from base:")
        self.size_label.setText("Width:" if vertical else "Height:")

    def chosen(self):
        return (
            self.z.value(),
            self.height.value(),
            self.depth.value(),
            self.side.currentData(),
            self.direction.currentData(),
            self.offset.value(),
            self.profile.currentData(),
        )


def multistory_stairs(view, choose=None):
    """Revit's Multistory Stairs › Select Levels on the selected stair of a live model: the top
    level chosen from those two or more above its own, the stair and its railings repeated on
    each level up to it in one edit (tetragon.placing.stacked_stairs). `choose(names)` picks
    the level's name (a dialog by default)."""
    session, doc = live_session(view, "repeat its stair over levels")
    if session is None:
        return
    from tetragon import placing

    elements = {e["id"]: e for e in session.project["elements"]}
    stairs = [elements[i] for i in view.selected_ids(doc.Name)
              if elements.get(i, {}).get("kind") == "stair"]  # fmt: skip
    if len(stairs) != 1:
        view.message("Multistory Stairs: select one stair.")
        return
    stair = stairs[0]
    levels = sorted(session.project["storeys"], key=lambda s: s["elevation_mm"])
    own = next(i for i, s in enumerate(levels) if s["id"] == stair["storey"])
    above = levels[own + 2 :]
    if not above:
        view.message("Multistory Stairs: there is no level two or more above the stair's own.")
        return
    names = [s["name"] for s in above]
    if choose is None:
        from PySide import QtGui

        name, ok = QtGui.QInputDialog.getItem(None, "Multistory Stairs", "Top level:", names,
                                              len(names) - 1, False)  # fmt: skip
        if not ok:
            return
    else:
        name = choose(names)
    top = above[names.index(name)]["id"]
    try:
        records = placing.stacked_stairs(session.project, stair["id"], top)
    except ValueError as exc:
        view.message(f"Multistory Stairs: {exc}.")
        return
    count = sum(r["kind"] == "stair" for r in records)
    session.edit(records, (), f"Multistory Stairs to {name}",
                 lambda ok, text: view.message(f"{stair['id']} repeated on {count} levels up to "
                                               f"{name}." if ok else text))  # fmt: skip


def pin(command, view):
    """Revit's Pin (PN) and Unpin (UP) on the selected elements of a live model, in one edit."""
    session, doc = live_session(view, "pin its elements")
    if session is None:
        return
    from tetragon import placing

    on = command == "Tetragon_Pin"
    try:
        records = placing.pinned(session.project["elements"], view.selected_ids(doc.Name), on)
    except ValueError as exc:
        view.message(f"{exc}.")
        return
    label = "Pin" if on else "Unpin"
    count = counted(records)
    session.edit(
        records,
        (),
        label,
        lambda ok, text: view.message(f"{'Pinned' if on else 'Unpinned'} {count}." if ok else text),
    )


def update_to_face(view):
    """Revit's Update to Face on the selected walls, floors and roofs made by face: each made
    again from its form as it is now, in one edit (placing.updated_to_face)."""
    session, doc = live_session(view, "update elements to their faces")
    if session is None:
        return
    from tetragon import placing

    ids = view.selected_ids(doc.Name)
    if not ids:
        view.message("Update to Face: select walls, floors or roofs made by face.")
        return
    try:
        records = placing.updated_to_face(session.project, ids)
    except ValueError as exc:
        view.message(f"{exc}.")
        return
    if not records:
        view.message("Update to Face: they already match their faces.")
        return
    count = counted(records)
    session.edit(records, (), "Update to Face",
                 lambda ok, text: view.message(f"Updated {count} to their faces." if ok
                                               else text))  # fmt: skip


def matchlines(view):
    """Revit's Matchline on the view in front (or its parent, from a dependent): matchlines
    where its dependents meet, in one edit (tetragon.matchlines)."""
    session, doc = live_session(view, "place matchlines")
    if session is None:
        return
    import tetragon_views

    from tetragon.matchlines import placed

    record = tetragon_views.active_record()
    drawing_id = (record or {}).get("spec", {}).get("drawing")
    drawing = next((d for d in session.project.get("drawings", []) if d["id"] == drawing_id), None)
    if drawing is None:
        view.message("Matchline: open a view whose dependents to match.")
        return
    parent_id = drawing.get("dependent_of") or drawing["id"]
    try:
        parent, lines = placed(session.project, parent_id)
    except ValueError as exc:
        view.message(f"Matchline: {exc}.")
        return
    count = len(lines)
    session.edit((), (), "Matchline", lambda ok, text: view.message(
        f"{count} matchline{'s' if count != 1 else ''} placed." if ok else text),
        drawings=[parent])  # fmt: skip


def model_group(command, view, name=None):
    """Revit's Create Group (GP), Ungroup and Finish Edit Group on the selection in a live
    model (tetragon.model_groups), each one edit. Create Group asks the group's name unless
    `name` is given; Update Group rebuilds the other instances of the selected element's group
    from its instance, what their old members hosted and the annotations on them going too."""
    session, doc = live_session(view, "group its elements")
    if session is None:
        return
    import tetragon_select

    from tetragon import model_groups

    elements = session.project["elements"]
    ids = view.selected_ids(doc.Name)
    editing = tetragon_select.editing_group(doc.Name)
    if command == "Tetragon_UpdateGroup" and editing and editing in {
            (e.get("group") or {}).get("instance") for e in elements}:  # fmt: skip
        # Revit's Finish Edit Group: the instance being edited, whatever is selected now.
        ids = [e["id"] for e in elements if (e.get("group") or {}).get("instance") == editing]
    if not ids and command != "Tetragon_CreateGroup" and detail_group(command, view, session):
        return
    if not ids:
        view.message("Select the elements first.")
        return
    instances = sorted({e["group"]["instance"] for e in elements
                        if e["id"] in set(ids) and e.get("group")})  # fmt: skip
    try:
        if command == "Tetragon_CreateGroup":
            if name is None:
                taken = {g["name"] for g in model_groups.groups(elements).values()}
                n = 1
                while f"Group {n}" in taken:
                    n += 1
                name, ok = QtGui.QInputDialog.getText(None, "Create Model Group", "Name:",
                                                      text=f"Group {n}")  # fmt: skip
                if not ok:
                    return
            records = model_groups.grouped(elements, ids, name)
            done = f"Grouped {counted(records)} as {records[0]['group']['name']}."
            session.edit(records, (), "Create Group",
                         lambda ok, text: view.message(done if ok else text))  # fmt: skip
            return
        if not instances:
            view.message("Select an element of a model group.")
            return
        if command == "Tetragon_EditGroup":
            if len(instances) > 1:
                view.message("Select one group instance to edit.")
                return
            tetragon_select.edit_group(doc.Name, instances[0])
            name = next(e["group"]["name"] for e in elements
                        if (e.get("group") or {}).get("instance") == instances[0])  # fmt: skip
            view.message(f"Edit Group: {name} ({instances[0]}). Click a member to change it; "
                         "Update Group finishes and updates the other instances.")  # fmt: skip
            return
        if command == "Tetragon_Ungroup":
            records = [r for i in instances for r in model_groups.ungrouped(elements, i)]
            session.edit(records, (), "Ungroup",
                         lambda ok, text: view.message(f"Ungrouped {counted(records)}."
                                                       if ok else text))  # fmt: skip
            return
        if len(instances) > 1:
            view.message("Select the members of one group instance to update its group from.")
            return
        from tetragon.edits import group_updated

        # One edit, shared with sync_model_group: the members keep their ids (#413).
        update = group_updated(session.project, instances[0])
        count = update["others"]
        if not count:
            view.message("This group has no other instances to update.")
            return
        tetragon_select.edit_group(doc.Name, None)  # Finish Edit Group ends the mode
        session.edit(update["elements"], update["remove"], "Update Group",
                     lambda ok, text: view.message(f"Updated {count} other instance"
                                                   f"{'s' if count != 1 else ''}." if ok else text),
                     drawings=update["drawings"])  # fmt: skip
    except ValueError as exc:
        view.message(f"{exc}.")


def detail_group(command, view, session):
    """Ungroup and Update Group (Finish Edit Group) on the detail group of the annotation
    selected in the view in front (tetragon.detail_groups), one edit. False when no annotation
    of a detail group is selected."""
    import tetragon_datums
    import tetragon_views

    held = tetragon_datums.selected_annotation(tetragon_views.active_record())
    if held is None or not held[0].get("group"):
        return False
    from tetragon import detail_groups

    instance = held[0]["group"]["instance"]
    before = {d["id"]: d for d in session.project["drawings"]}
    try:
        if command == "Tetragon_Ungroup":
            project, ids = detail_groups.ungrouped(session.project, instance)
            title, done = (
                "Ungroup",
                f"Ungrouped {len(ids)} annotation{'s' if len(ids) != 1 else ''}.",
            )
        else:
            project, rebuilt = detail_groups.synced(session.project, instance)
            if not rebuilt:
                view.message("This detail group has no other instances to update.")
                return True
            count = len(rebuilt)
            title = "Update Group"
            done = f"Updated {count} other instance{'s' if count != 1 else ''}."
    except ValueError as exc:
        view.message(f"{exc}.")
        return True
    changed = [d for d in project["drawings"] if before.get(d["id"]) != d]
    session.edit((), (), title, lambda ok, text: view.message(done if ok else text),
                 drawings=changed)  # fmt: skip
    return True


def create_similar(view):
    """Revit's Create Similar (CS): the selected element's tool starts with its type chosen in
    the Type Selector (tetragon.placing.similar_tool)."""
    session, doc = live_session(view, "create similar elements")
    if session is None:
        return
    from tetragon import placing

    ids = view.selected_ids(doc.Name)
    try:
        kind, template = placing.similar_tool(session.project["elements"], ids)
    except ValueError as exc:
        view.message(f"{exc}.")
        return
    import tetragon_place

    tetragon_place.start(kind, template=template)


def edit(command, view):
    """Undo, Redo, Delete, Copy to Clipboard and Paste in a live Tetragon model work on the
    project; elsewhere they are FreeCAD's own."""
    import tetragon_live

    doc = view.active_document()
    session = tetragon_live._state["sessions"].get(doc.Name) if doc is not None else None
    ids = view.selected_ids(doc.Name) if session is not None else []
    known = {e["id"] for e in (session.project or {}).get("elements", [])} if session else set()
    ids = [i for i in ids if i in known]
    if session is not None and command == "Tetragon_Delete" and not ids:
        import tetragon_datums

        if tetragon_datums.delete_selected(session):  # a grid, room separator or room
            return
    if session is None or (command == "Tetragon_Delete" and not ids):
        view.run(view_tools.FALLBACKS[command])
        return
    if command == "Tetragon_Paste":
        import tetragon_place

        tetragon_place.start("paste")
        return
    if command == "Tetragon_CopyToClipboard":
        if not ids:
            view.message("Select the elements to copy first.")
            return
        _clipboard.update(doc=doc.Name, ids=list(ids))
        count = f"{len(ids)} element{'s' if len(ids) != 1 else ''}"
        view.message(
            f"Copied {count} to the clipboard: Paste (Ctrl+V) places copies where you click; "
            "Paste ▸ Aligned to Selected Levels, in the same place on other levels."
        )
        return

    def done(ok, text):
        view.message(text)

    if command == "Tetragon_Undo":
        session.undo(done)
    elif command == "Tetragon_Redo":
        session.redo(done)
    else:
        from tetragon import placing

        why = placing.pin_refusal(session.project["elements"], (), ids)
        if why:  # Revit won't delete a pinned element
            view.message(f"{why}.")
            return
        session.delete(ids, done)


class EditingKeys(QtCore.QObject):
    """Ctrl+C and Ctrl+V in a view of a live Tetragon model are Revit's Copy to Clipboard and
    Paste. FreeCAD's Copy and Paste share the keys, and FreeCAD gives a shared key to one of
    the enabled commands sharing it by priority (Gui::ShortcutManager); its Paste is enabled
    always, and Ctrl+V went to it whatever the priority. So these two keys are taken before any
    shortcut is tried, only while a live model's view has the focus (not a text field in it):
    the override is accepted, and the key press runs the command."""

    COMMANDS = {QtCore.Qt.Key_C: "Tetragon_CopyToClipboard", QtCore.Qt.Key_V: "Tetragon_Paste"}

    def eventFilter(self, obj, event):
        try:
            kind = event.type()
            if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                return False
            cycling = tab_tool(event)
            if cycling is not None:  # Revit's Tab: the next snap in reach, not Qt's next field
                if kind == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                    cycling.cycle_snap()
                event.accept()
                return True
            turning = spacing_tool(event)
            if turning is not None:  # Revit's Space while placing: not FreeCAD's Toggle Visibility
                if kind == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                    turning.space()
                event.accept()
                return True
            tool = typing_tool(event)
            if tool is not None:  # a length typed while drawing: not FreeCAD's 1, 2, 3 views
                if kind == QtCore.QEvent.ShortcutOverride:
                    event.accept()
                    return True
                if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                    tool.apply_typed()
                    return True
                text = "\b" if event.key() == QtCore.Qt.Key_Backspace else event.text()
                return tool.type_key(text)
            command = self.COMMANDS.get(event.key())
            if command is None or event.modifiers() != QtCore.Qt.ControlModifier:
                return False
            if not live_view_focused():
                return False
            if kind == QtCore.QEvent.ShortcutOverride:
                event.accept()  # no shortcut: the key press comes here instead
                return True
            if not event.isAutoRepeat():
                run(command)
            return True
        except Exception as exc:
            import FreeCAD as App

            App.Console.PrintError(f"Tetragon key filter error: {exc}\n")
            return False


TYPED_KEYS = {
    *(getattr(QtCore.Qt, f"Key_{n}") for n in range(10)),
    QtCore.Qt.Key_Period,
    QtCore.Qt.Key_Comma,
    QtCore.Qt.Key_Backspace,
}


def spacing_tool(event):
    """The placing tool Space goes to, as Revit's Space turns or flips what is being placed:
    a tool with a space() of its own, the focus in a live model's view. None otherwise."""
    import tetragon_place

    tool = tetragon_place._state.get("tool")
    if tool is None or not hasattr(tool, "space") or event.key() != QtCore.Qt.Key_Space:
        return None
    if event.modifiers() & ~QtCore.Qt.KeypadModifier:
        return None
    return tool if live_view_focused() else None


def tab_tool(event):
    """The placing tool Tab goes to, as Revit's Tab steps through the snaps under the cursor:
    a running tool, the focus in a live model's view. None otherwise."""
    import tetragon_place

    tool = tetragon_place._state.get("tool")
    if tool is None or not hasattr(tool, "cycle_snap") or event.key() != QtCore.Qt.Key_Tab:
        return None
    if event.modifiers() & ~QtCore.Qt.KeypadModifier:
        return None
    return tool if live_view_focused() else None


def typing_tool(event):
    """The placing tool a key goes to as a typed length (Revit's listening dimension): a digit,
    a decimal point or Backspace while a tool has its first point, or Enter after one; with
    the focus in a live model's view, not a text field. None otherwise."""
    import tetragon_place

    tool = tetragon_place._state.get("tool")
    if tool is None or tool.anchor() is None:
        return None
    if event.modifiers() & ~QtCore.Qt.KeypadModifier:
        return None
    key = event.key()
    enter = key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and tool.typed
    if key not in TYPED_KEYS and not enter:
        return None
    return tool if live_view_focused() else None


def live_view_focused():
    """Whether the keyboard focus is in a 3D view of a live Tetragon model that can take an
    edit, and not in a text field there (a temporary dimension's box, a grid's name)."""
    import FreeCADGui as Gui
    import tetragon_live

    focus = QtGui.QApplication.focusWidget()
    if focus is None or isinstance(focus, (QtGui.QLineEdit, QtGui.QAbstractSpinBox)):
        return False
    main_window = Gui.getMainWindow()
    if main_window is None:
        return False
    area = main_window.findChild(QtGui.QMdiArea)
    window = area.activeSubWindow() if area is not None else None
    if window is None or not window.isAncestorOf(focus):
        return False
    gui = Gui.activeDocument()
    if gui is None or gui.Document is None or not hasattr(gui.activeView(), "getSceneGraph"):
        return False
    session = tetragon_live._state["sessions"].get(gui.Document.Name)
    return session is not None and session.can_edit()


def watch_editing_keys():
    """Take Ctrl+C and Ctrl+V for live models (once): installed after FreeCAD's shortcut
    manager, the filter sees the keys first."""
    if _state.get("keys") is None:
        _state["keys"] = EditingKeys()
        QtGui.QApplication.instance().installEventFilter(_state["keys"])


def paste_aligned_to_current_view(view):
    """Revit's Paste ▸ Aligned to Current View: the clipboard's elements in the same place on
    the level of the floor plan in front."""
    import tetragon_views

    record = tetragon_views.active_record()
    level = record["spec"].get("level") if record is not None else None
    if not level:
        view.message("Open a level's floor plan to paste aligned to it.")
        return

    def choose(_, levels):
        if level in {s["id"] for s in levels}:
            return [level]
        view.message(
            "The clipboard's elements are on this plan's level already: Paste (Ctrl+V) places "
            "copies where you click."
        )
        return []

    paste_aligned_to_levels(view, choose, "Paste Aligned to Current View")


def paste_aligned_to_levels(view, choose=None, label="Paste Aligned to Selected Levels"):
    """Revit's Paste ▸ Aligned to Selected Levels: the clipboard's elements in the same place
    on the levels picked in Select Levels (`choose(view, levels)` for a test, or Aligned to
    Current View), saved as one edit, so one Undo takes them all back."""
    import tetragon_live

    from tetragon import placing

    doc = view.active_document()
    session = tetragon_live._state["sessions"].get(doc.Name) if doc is not None else None
    if session is None or not session.project:
        view.message("Open a project live to paste on its levels.")
        return
    elements = {e["id"]: e for e in session.project["elements"]}
    ids = [i for i in _clipboard["ids"] if i in elements] if _clipboard["doc"] == doc.Name else []
    if not ids:
        view.message("Copy elements to the clipboard first (Ctrl+C).")
        return
    sources = {elements[i]["storey"] for i in ids}
    if len(sources) != 1:
        view.message("Copy elements of one level to paste them aligned to other levels.")
        return
    levels = [s for s in session.project["storeys"] if s["id"] not in sources]
    chosen = (choose or select_levels)(view, levels)
    if not chosen:
        return
    try:
        records, skipped = placing.pasted_to_levels(session.project, ids, chosen)
    except ValueError as exc:
        view.message(str(exc))
        return
    names = {s["id"]: s["name"] for s in session.project["storeys"]}
    notes = "; ".join(f"{i} on {names[level]}: {why}" for i, level, why in skipped)
    if not records:
        view.message(f"Nothing pasted: {notes}." if notes else "Nothing pasted.")
        return

    def done(ok, text):
        view.message(f"{text} Not pasted: {notes}." if ok and notes else text)

    session.edit(records, (), label, done)


class SelectLevels(QtGui.QDialog):
    """Revit's Select Levels, for Paste ▸ Aligned to Selected Levels: Ctrl or Shift picks
    more than one."""

    def __init__(self, levels, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select Levels")
        layout = QtGui.QVBoxLayout(self)
        self.list = QtGui.QListWidget()
        self.list.setAccessibleName("Levels")
        self.list.setSelectionMode(QtGui.QAbstractItemView.ExtendedSelection)
        for level in levels:
            item = QtGui.QListWidgetItem(level["name"])
            item.setData(Qt.UserRole, level["id"])
            self.list.addItem(item)
        layout.addWidget(self.list)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(280, 320)

    def chosen(self):
        """The picked levels' ids, in the list's order."""
        items = [self.list.item(i) for i in range(self.list.count())]
        return [item.data(Qt.UserRole) for item in items if item.isSelected()]


def select_levels(view, levels):
    dialog = SelectLevels(levels, view.main_window())
    return dialog.chosen() if dialog.exec_() == QtGui.QDialog.Accepted else []


def changed(view, doc, text=None):
    view.message(text or summary(doc.Name) or "Visibility changed.")
    try:
        import tetragon_live

        tetragon_live.view_changed()
        import tetragon_views

        tetragon_views.revealing(doc.Name, revealing(doc).active)
    except ImportError:
        pass


class VisibilityGraphics(QtGui.QDialog):
    """Revit's Visibility/Graphics, Model Categories: show or hide each category."""

    def __init__(self, view, doc, objects, elements, parent=None):
        super().__init__(parent or view.main_window())
        self.view, self.doc, self.objects, self.elements = view, doc, objects, elements
        self.setWindowTitle(f"Visibility/Graphics Overrides for {doc.Label}")
        layout = QtGui.QVBoxLayout(self)
        layout.addWidget(QtGui.QLabel("Model Categories"))
        self.table = QtGui.QTreeWidget()
        self.table.setAccessibleName("Model categories")
        self.table.setHeaderLabels(["Visibility", "Elements"])
        self.table.setRootIsDecorated(False)
        visible = {id for id, obj in objects.items() if view.visible(obj)}
        self.rows = {}
        for kind, name, count, shown in view_tools.category_rows(elements, visible):
            item = QtGui.QTreeWidgetItem([name, str(count)])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(
                0,
                Qt.Checked if shown else Qt.PartiallyChecked if shown is None else Qt.Unchecked,
            )
            self.table.addTopLevelItem(item)
            self.rows[kind] = item
        self.table.resizeColumnToContents(0)
        layout.addWidget(self.table)
        buttons = QtGui.QDialogButtonBox(
            QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel | QtGui.QDialogButtonBox.Apply
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QtGui.QDialogButtonBox.Apply).clicked.connect(self.apply)
        layout.addWidget(buttons)
        self.resize(360, 420)

    def apply(self):
        state = temporary(self.doc)
        for kind, item in self.rows.items():
            mark = item.checkState(0)
            if mark == Qt.PartiallyChecked:
                continue
            ids = [e["id"] for e in self.elements if e["kind"] == kind]
            state.forget(ids)
            show(self.view, self.doc, self.objects, ids, mark == Qt.Checked)

    def accept(self):
        self.apply()
        super().accept()


def saved_view(view, doc):
    """(live session, drawing) for the working view in front when it shows a project drawing
    of a model open live, where Visibility/Graphics and Hide in View are saved with the view;
    else None (a model's {3D} view, a model not open live)."""
    try:
        import tetragon_place
        import tetragon_views
    except ImportError:
        return None
    record = tetragon_views.active_record()
    if record is None or record["doc"] != doc.Name:
        return None
    drawing = tetragon_views.drawing_of(record)
    session = tetragon_place.session_for(doc)
    if drawing is None or session is None or not session.can_edit():
        return None
    return session, drawing


class ViewGraphics(QtGui.QDialog):
    """Revit's Visibility/Graphics Overrides for the view in front, saved with its drawing
    (tetragon.view_graphics): each category shown or hidden, and drawn halftone or not. A view
    with a view template shows the template's, greyed, with Remove Template to take it off."""

    def __init__(self, view, session, drawing, elements, parent=None):
        super().__init__(parent or view.main_window())
        from tetragon import view_graphics
        from tetragon.live import CATEGORIES

        self.view, self.session, self.drawing = view, session, drawing
        graphics = view_graphics.effective(drawing, session.project)
        self.template = view_graphics.template_of(session.project, drawing)
        self.setWindowTitle(f"Visibility/Graphics Overrides for {drawing['title']}")
        layout = QtGui.QVBoxLayout(self)
        if self.template is not None:
            note = QtGui.QLabel(
                f"Controlled by view template “{self.template['name']}”: its categories show "
                "here. Remove the template to set this view's own."
            )
            note.setWordWrap(True)
            layout.addWidget(note)
        self.table = QtGui.QTreeWidget()
        self.table.setAccessibleName("Model categories")
        self.table.setHeaderLabels(["Category", "Visible", "Halftone", "Elements"])
        self.table.setRootIsDecorated(False)
        counts = {}
        for element in elements:
            counts[element["kind"]] = counts.get(element["kind"], 0) + 1
        self.rows = {}
        for kind, name in CATEGORIES.items():
            if not counts.get(kind):
                continue
            item = QtGui.QTreeWidgetItem([name, "", "", str(counts[kind])])
            flags = item.flags() | Qt.ItemIsUserCheckable
            if self.template is not None:
                flags &= ~Qt.ItemIsEnabled
            item.setFlags(flags)
            shown = kind not in graphics["hidden_categories"]
            item.setCheckState(1, Qt.Checked if shown else Qt.Unchecked)
            half = kind in graphics["halftone_categories"]
            item.setCheckState(2, Qt.Checked if half else Qt.Unchecked)
            self.table.addTopLevelItem(item)
            self.rows[kind] = item
        for column in range(4):
            self.table.resizeColumnToContents(column)
        # Revit's tabs: Model Categories, and Filters (each project view filter's override).
        tabs = QtGui.QTabWidget()
        tabs.addTab(self.table, "Model Categories")
        filters_page = QtGui.QWidget()
        filters_layout = QtGui.QVBoxLayout(filters_page)
        self.filters = QtGui.QTreeWidget()
        self.filters.setAccessibleName("View filters")
        self.filters.setHeaderLabels(["Filter", "Rules", "Visible", "Halftone"])
        self.filters.setRootIsDecorated(False)
        filters_layout.addWidget(self.filters)
        new = QtGui.QPushButton("New Filter…")
        new.clicked.connect(self.new_filter)
        filters_layout.addWidget(new, 0, Qt.AlignLeft)
        tabs.addTab(filters_page, "Filters")
        self.tabs = tabs
        self.fill_filters()
        layout.addWidget(tabs)
        hidden = len(graphics["hidden_elements"])
        if hidden:
            layout.addWidget(QtGui.QLabel(
                f"{hidden} element{'s' if hidden != 1 else ''} hidden in this view "
                "(Unhide in View, EU, shows them again)."
            ))  # fmt: skip
        buttons = QtGui.QDialogButtonBox(
            QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel | QtGui.QDialogButtonBox.Apply
        )
        if self.template is not None:
            remove = buttons.addButton("Remove Template", QtGui.QDialogButtonBox.ActionRole)
            remove.clicked.connect(self.remove_template)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QtGui.QDialogButtonBox.Apply).clicked.connect(self.apply)
        layout.addWidget(buttons)
        self.resize(440, 460)

    def fill_filters(self):
        """The project's view filters, each ticked as this view overrides it."""
        uses = {u["filter"]: u for u in self.drawing.get("filters", [])}
        self.filters.clear()
        self.filter_rows = {}
        for view_filter in self.session.project.get("view_filters", []):
            rules = " and ".join(
                f"{r['parameter']} {r['operator'].replace('_', ' ')} "
                f"{format(r['value'], 'g') if isinstance(r['value'], float) else r['value']}"
                for r in view_filter["rules"]
            )
            item = QtGui.QTreeWidgetItem([view_filter["name"], rules, "", ""])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            use = uses.get(view_filter["id"], {})
            item.setCheckState(2, Qt.Checked if use.get("visible", True) else Qt.Unchecked)
            item.setCheckState(3, Qt.Checked if use.get("halftone") else Qt.Unchecked)
            self.filters.addTopLevelItem(item)
            self.filter_rows[view_filter["id"]] = item
        for column in range(4):
            self.filters.resizeColumnToContents(column)

    def chosen_filters(self):
        """The view's filter overrides as ticked: those not visible or halftone."""
        out = []
        for id, item in self.filter_rows.items():
            visible = item.checkState(2) == Qt.Checked
            halftone = item.checkState(3) == Qt.Checked
            if not visible or halftone:
                out.append({"filter": id, "visible": visible, "halftone": halftone})
        return out

    def new_filter(self, dialog=None):
        """Revit's Filters › New: a named filter of one rule on a category, saved with the
        project and listed here to override."""
        dialog = dialog or NewFilter(self.session.project, self)
        if dialog.exec_() != QtGui.QDialog.Accepted:
            return None
        name, categories, rule = dialog.chosen()
        from tetragon import view_graphics

        filters, _, id = view_graphics.filter_set(self.session.project, None, name, categories,
                                                  [rule])  # fmt: skip

        def done(ok, text):
            self.view.message(text)
            if ok:
                self.fill_filters()

        new = next(f for f in filters if f["id"] == id)
        self.session.edit(label=f"New Filter: {name}", done=done, view_filters=[new])
        return id

    def chosen(self):
        """(hidden categories, halftone categories) as ticked."""
        hidden = [k for k, item in self.rows.items() if item.checkState(1) != Qt.Checked]
        halftone = [k for k, item in self.rows.items() if item.checkState(2) == Qt.Checked]
        return hidden, halftone

    def apply(self):
        """Save the view's categories and filter overrides as ticked; a view with a template
        saves its filters only."""
        from tetragon import view_graphics

        own = self.drawing
        filters = self.chosen_filters()
        if self.template is not None:  # its categories are the template's; filters are its own
            record = view_graphics.graphics_set(self.session.project, own["id"], filters=filters)
        else:
            hidden, halftone = self.chosen()
            record = view_graphics.graphics_set(
                self.session.project, own["id"],
                hide=[k for k in hidden if k not in own.get("hidden_categories", [])],
                show=[k for k in own.get("hidden_categories", []) if k in self.rows and k not in hidden],
                halftone=[k for k in halftone if k not in own.get("halftone_categories", [])],
                full=[k for k in own.get("halftone_categories", [])
                      if k in self.rows and k not in halftone],
                filters=filters,
            )  # fmt: skip
        if not record.get("filters"):
            record.pop("filters", None)
        if record == own:
            return None
        self.drawing = record
        self.session.edit((), (), f"Visibility/Graphics: {own['title']}",
                          lambda ok, text: self.view.message(text), drawings=[record])  # fmt: skip
        return record

    def remove_template(self):
        from tetragon import view_graphics

        (record,) = view_graphics.template_assigned(
            self.session.project, None, [self.drawing["id"]]
        )
        self.session.edit((), (), f"Remove View Template: {self.drawing['title']}",
                          lambda ok, text: self.view.message(text), drawings=[record])  # fmt: skip
        self.reject()

    def accept(self):
        self.apply()
        super().accept()


class NewFilter(QtGui.QDialog):
    """Revit's view filter, one rule: its name, its category (or all), and parameter, operator
    and value (tetragon.view_graphics.matches)."""

    OPERATORS = ("equals", "not_equals", "contains", "not_contains", "greater", "less")

    def __init__(self, project, parent=None):
        super().__init__(parent)
        from tetragon.live import CATEGORIES

        self.setWindowTitle("New Filter")
        form = QtGui.QFormLayout(self)
        self.name = QtGui.QLineEdit("")
        form.addRow("Name:", self.name)
        self.category = QtGui.QComboBox()
        self.category.addItem("All categories", "")
        for kind, title in CATEGORIES.items():
            self.category.addItem(title, kind)
        form.addRow("Category:", self.category)
        self.parameter = QtGui.QComboBox()
        self.parameter.setEditable(True)
        for name in (
            "material",
            "type",
            "level",
            "name",
            "width_mm",
            "height_mm",
            "thickness_mm",
            "phase_created",
            "phase_demolished",
            "role",
        ):
            self.parameter.addItem(name)
        form.addRow("Parameter:", self.parameter)
        self.operator = QtGui.QComboBox()
        for op in self.OPERATORS:
            self.operator.addItem(op.replace("_", " "), op)
        form.addRow("Rule:", self.operator)
        self.value = QtGui.QLineEdit("")
        form.addRow("Value:", self.value)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def chosen(self):
        """(name, categories, rule): a number where the value reads as one."""
        text = self.value.text().strip()
        try:
            value = float(text.replace(",", "."))
        except ValueError:
            value = text
        kind = self.category.currentData()
        rule = {"parameter": self.parameter.currentText().strip(),
                "operator": self.operator.currentData(), "value": value}  # fmt: skip
        return self.name.text().strip() or "Filter", [kind] if kind else [], rule


class KeyboardShortcuts(QtGui.QDialog):
    """The Revit keys this workbench answers to, as FreeCAD has them bound now."""

    def __init__(self, view, parent=None):
        super().__init__(parent or view.main_window())
        self.setWindowTitle("Keyboard Shortcuts")
        layout = QtGui.QVBoxLayout(self)
        note = QtGui.QLabel(
            "Type the two letters one after the other, as in Revit. Navigation in Tetragon "
            "models: wheel to zoom, middle drag to pan, Shift and middle drag to orbit."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        table = QtGui.QTreeWidget()
        table.setAccessibleName("Keyboard shortcuts")
        table.setHeaderLabels(["Keys", "Command", "Does"])
        table.setRootIsDecorated(False)
        for command, name, keys, help in view_tools.SHORTCUTS:
            bound = view.shortcut(command)
            shown = view_tools.keys_text(bound) if bound else "—"
            item = QtGui.QTreeWidgetItem([shown, name, help])
            if keys and bound != keys:
                item.setToolTip(0, f"Revit's keys {view_tools.keys_text(keys)} are bound elsewhere")
            table.addTopLevelItem(item)
        for column in range(3):
            table.resizeColumnToContents(column)
        layout.addWidget(table)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Close)
        customize = buttons.addButton("Customize…", QtGui.QDialogButtonBox.ActionRole)
        customize.clicked.connect(lambda: view.run("Std_DlgCustomize"))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(620, 560)
