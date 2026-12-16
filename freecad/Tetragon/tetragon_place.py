"""Revit's placing tools in a live Tetragon model: Wall (WA), Door (DR), Window (WN), Dormer
and the rest.

A tool takes clicks in the active 3D view: on the level's plane for walls, on a wall for doors
and windows. It previews in blue with Revit's temporary dimensions, snaps as tetragon.placing
does, and saves each new element to the project through the session (`tetragon apply`), which
the model then follows. The Options Bar under the ribbon holds Revit's choices for the tool:
level, type, height and chain. Esc ends a chain, a second Esc (or Modify) ends the tool.
"""

from __future__ import annotations

import math

from PySide import QtCore, QtGui

from tetragon import placing, properties, view_tools
from tetragon.element_fields import same_type
from tetragon.live import CATEGORIES, SINGULAR

Qt = QtCore.Qt
BLUE = (0.0, 0.44, 1.0)
SNAP_PIXELS = 12
# The annotation tools that work in a section or elevation's plane as in a plan.
SECTION_TOOLS = ("dimension", "text", "detail_line", "filled_region", "masking_region",
                 "revision_cloud", "detail_component", "repeating_detail", "legend",
                 "user_keynote", "keynote_legend", "create_detail_group",
                 "place_detail_group", "create_detail_family",
                 "create_profile_family")  # fmt: skip
LEVEL_SNAP_MM = 50.0
# site_pending: ids of trees, hedges and lawns placed whose edit isn't saved yet (SiteTool).
_state = {"tool": None, "bar": None, "site_pending": []}


def dimensions():
    import tetragon_dimensions

    return tetragon_dimensions


def active_view():
    import FreeCADGui as Gui

    doc = Gui.activeDocument()
    return doc.activeView() if doc is not None else None


def session_for(doc):
    import tetragon_live

    return tetragon_live._state["sessions"].get(doc.Name) if doc is not None else None


def start(kind, template=None):
    """Start placing walls, doors or windows in the active live model; with `template`, the
    Type Selector's type to start with (Create Similar's)."""
    import FreeCAD as App
    import tetragon_live

    doc = App.ActiveDocument
    session = session_for(doc)
    view = active_view()
    held = None  # a grid, separator or room selected in the plan in front: Move takes it
    try:  # other tools work on FreeCAD's selection: a selected grid, separator or room lets go
        import tetragon_datums
        import tetragon_views

        held = (tetragon_views.active_record() or {}).get("datum")
        for record in list(tetragon_views._views.values()):
            tetragon_datums.clear(record)
    except ImportError:
        pass
    if session is None or not session.can_edit() or view is None:
        tetragon_live.FreeCADView().message(
            "Open a project live to place elements (Open, or Go live in the project browser)."
        )
        return None
    if _state["tool"] is not None:
        _state["tool"].finish()
    tools = {
        "wall": WallTool,
        "door": OpeningTool,
        "window": OpeningTool,
        "slab": FloorTool,
        "roof": RoofTool,
        "dormer": DormerTool,
        "extruded_roof": ExtrudedRoofTool,
        "place_group": PlaceGroupTool,
        "scope_box": ScopeBoxTool,
        "model_text": ModelTextTool,
        "model_line": ModelLineTool,
        "toposurface": ToposurfaceTool,
        "stair": StairTool,
        "shaft": ShaftTool,
        "roof_opening_face": RoofOpeningTool,
        "roof_opening_vertical": RoofOpeningTool,
        "wall_opening": WallOpeningTool,
        "ramp": RampTool,
        "tree": TreeTool,
        "hedge": PlantingTool,
        "lawn": PlantingTool,
        "column": ColumnTool,
        "fixture": FixtureTool,
        "railing": RailingTool,
        "railing_stair": RailingStairTool,
        "ceiling": CeilingTool,
        "callout": CalloutTool,
        "move": MoveTool,
        "copy": MoveTool,
        "align": AlignTool,
        "paste": PasteTool,
        "rotate": RotateTool,
        "trim": TrimTool,
        "slope": SlopeTool,
        "drain": DrainTool,
        "sub_elements": SubElementsTool,
        "in_place": InPlaceFormTool,
        "in_place_mass": InPlaceMassTool,
        "in_place_blend": BlendTool,
        "in_place_revolve": RevolveTool,
        "curtain_system": CurtainSystemTool,
        "wall_by_face": WallByFaceTool,
        "floor_by_face": FloorByFaceTool,
        "roof_by_face": RoofByFaceTool,
        "door_panel": DoorPanelTool,
        "curtain_panel": CurtainPanelTool,
        "curtain_grid": CurtainGridTool,
        "boundary": BoundaryTool,
        "attach": AttachTool,
        "detach": AttachTool,
        "wall_joins": WallJoinsTool,
        "join_geometry": JoinGeometryTool,
        "paint": PaintTool,
        "split_face": PaintTool,
        "unjoin_geometry": JoinGeometryTool,
        "switch_join_order": JoinGeometryTool,
        "demolish": DemolishTool,
        "section": SectionTool,
        "elevation": ElevationTool,
        "grid": GridTool,
        "room": RoomTool,
        "separator": SeparatorTool,
        "match": MatchTool,
        "paste_level": PickLevelTool,
        "level": LevelTool,
        "mirror": MirrorTool,
        "mirror_pick": MirrorPickTool,
        "array_radial": RadialArrayTool,
        "trim_single": TrimSingleTool,
        "trim_multiple": TrimSingleTool,
        "offset": OffsetTool,
        "split": SplitTool,
        "array": ArrayTool,
        "component": ComponentTool,
        "gutter": SweepTool,
        "sweep": SweepTool,
        "dimension": AnnotationTool,
        "angular_dimension": AngularTool,
        "text": TextTool,
        "tag": AnnotationTool,
        "detail_line": DetailLineTool,
        "create_detail_group": DetailGroupTool,
        "create_detail_family": DetailGroupTool,
        "create_profile_family": DetailGroupTool,
        "place_detail_group": DetailGroupTool,
        "detail_component": DetailComponentTool,
        "repeating_detail": DetailComponentTool,
        "legend": LegendTool,
        "element_keynote": KeynoteTool,
        "user_keynote": KeynoteTool,
        "keynote_legend": KeynoteTool,
        "spot_elevation": SpotElevationTool,
        "filled_region": RegionTool,
        "revision_cloud": RevisionCloudTool,
        "masking_region": RegionTool,
    }
    selected = tetragon_live.FreeCADView().selected_ids(session.doc_name)
    if kind in ("move", "copy") and held is not None and not selected:
        tool = DatumMoveTool(session, view, kind, held[:2])
    else:
        _state["similar"] = template  # Tool.__init__ takes it as its template
        try:
            tool = tools[kind](session, view, kind)
        finally:
            _state["similar"] = None
    if not tool.ready():
        return None
    _state["last"] = kind
    _state["tool"] = tool
    tool.begin()
    return tool


def finish():
    if _state["tool"] is not None:
        _state["tool"].finish()


def draw_mode(mode):
    """The contextual tab's Draw panel: how the running tool draws (tetragon.ribbon)."""
    tool = _state["tool"]
    if tool is None:
        message("Start a tool that draws first (Wall, Floor, Roof, Detail Line…).", error=True)
        return
    tool.set_draw_mode(mode)


def finish_edit_mode():
    """Revit's Finish Edit Mode: the sketch finished and saved, as Enter."""
    if _state["tool"] is not None:
        _state["tool"].enter()


def cancel_edit_mode():
    """Revit's Cancel Edit Mode: the sketch dropped, the tool ended, nothing saved."""
    if _state["tool"] is not None:
        _state["tool"].finish()
        message("Edit mode cancelled: nothing saved.")


def ribbon_context(tool):
    """The running tool's contextual tab on the ribbon: "Modify | Place Wall", its Draw panel."""
    try:
        import tetragon_ribbon

        tetragon_ribbon.show_tool(tool, options_bar().title.text())
    except (ImportError, RuntimeError):
        pass


def snap_override(kind):
    """Revit's snap override keys (SE, SM, SI, SN, SP, SO; SS for none) on the running tool."""
    tool = _state["tool"]
    if tool is None:
        message("A snap override takes a running tool's next click: start one first.", error=True)
        return
    tool.override_snap(kind)


def repeat():
    """Revit's Repeat Last Command (RC)."""
    if _state.get("last"):
        start(_state["last"])
    else:
        message("No tool to repeat yet.")


class Tool:
    kind = None
    typed = ""  # Revit's listening dimension: a length typed while drawing (mm)
    cursor = None  # the last snapped point under the cursor
    draw_modes = ()  # the Draw panel's ways this tool draws (tetragon.ribbon.DRAW_BUTTONS)
    draw_mode = None
    sketch = False  # a sketch: Finish and Cancel Edit Mode on its contextual tab
    snap_override = None  # Revit's snap override (SE, SM, SI, SN, SP, SO) for the next click
    snap_turn = 0  # Tab's step through the snaps in reach, until the cursor moves on
    ortho = False  # Shift held: square to the last point, as Revit's Shift constrains
    position = None  # the cursor's last place in the view
    _tab_at = None

    def __init__(self, session, view, kind):
        self.session, self.view, self.kind = session, view, kind
        self.doc_name = session.doc_name
        self.callbacks, self.pending, self.snapped_to = [], [], ""
        self.mark = None  # the snap mark the next preview draws: (point, what, size)
        self.preview = None
        self.level = self.default_level()
        self.template = _state.get("similar") or self.default_template()

    # ---------------------------------------------------------------- setup

    def default_level(self):
        import tetragon_views

        record = tetragon_views.active_record()
        if record is not None and record["spec"].get("level"):
            return record["spec"]["level"]
        return self.session.project["storeys"][0]["id"]

    def types(self):
        """The Type Selector's types: the project's, then the built-in ones it hasn't (Revit's
        basic wall types)."""
        own = properties.project_types(self.session.project["elements"], self.kind)
        return own + placing.built_in_types(self.kind, [name for name, _, _ in own])

    def default_template(self):
        types = self.types()
        return max(types, key=lambda t: t[2])[1] if types else None

    def template_record(self):
        if self.template is None:
            return None
        found = next(
            (e for e in self.session.project["elements"] if e["id"] == self.template), None
        )
        return found or placing.built_in_record(self.kind, self.template)

    def elevation(self):
        storey = next(s for s in self.session.project["storeys"] if s["id"] == self.level)
        return storey["elevation_mm"]

    def begin(self):
        from pivy import coin

        for kind, handler in (
            (coin.SoMouseButtonEvent.getClassTypeId(), self.on_button),
            (coin.SoLocation2Event.getClassTypeId(), self.on_move),
            (coin.SoKeyboardEvent.getClassTypeId(), self.on_key),
        ):
            self.callbacks.append((kind, self.view.addEventCallbackPivy(kind, handler)))
        import tetragon_views

        self.preview = coin.SoSeparator()
        # In the view's overlay, ahead of a plan's clip planes (tetragon_views.layers).
        tetragon_views.layers(self.view)[0].addChild(self.preview)
        options_bar().show_for(self)
        ribbon_context(self)
        dimensions().clear()  # a tool draws its own
        self.selecting(False)
        self.prompt()

    def selecting(self, on):
        """Revit's tools don't select what they click. FreeCAD selects on a click's release,
        before any Coin callback sees it, so its selection node is off while a tool runs; the
        selection itself stays (Move and Copy use it)."""
        try:
            import tetragon_views

            mode = tetragon_views.selection_node(self.view).getField("selectionMode")
            if on:
                if getattr(self, "_selection_mode", None) is not None:
                    mode.setValue(self._selection_mode)
            else:
                self._selection_mode = mode.getValue()
                mode.set("OFF")
        except Exception:  # the view closed, or a viewer without FreeCAD's selection node
            pass

    def finish(self):
        self.selecting(True)
        for kind, callback in self.callbacks:
            try:
                self.view.removeEventCallbackPivy(kind, callback)
            except Exception:  # the view closed
                pass
        self.callbacks = []
        if self.preview is not None:
            try:
                import tetragon_views

                tetragon_views.layers(self.view)[0].removeChild(self.preview)
            except Exception:
                pass
            self.preview = None
        if _state["tool"] is self:
            _state["tool"] = None
        options_bar().hide_tool()
        try:  # the contextual tab goes, or the selection's comes back
            import tetragon_ribbon

            tetragon_ribbon.hide_context()
            QtCore.QTimer.singleShot(0, tetragon_ribbon.selection_changed)
        except ImportError:
            pass
        message("")
        QtCore.QTimer.singleShot(0, dimensions().refresh)

    # ---------------------------------------------------------------- picking

    def plan_point(self, position, elevation=None):
        """The picked point on this level's plane (or at `elevation`), in plan, or None in a
        view along it."""
        x, y = position
        point = self.view.getPoint(x, y)
        direction = self.view.getViewDirection()
        if abs(direction[2]) < 1e-6:
            return None
        height = self.elevation() if elevation is None else elevation
        t = (height - point[2]) / direction[2]
        return (point[0] + t * direction[0], point[1] + t * direction[1])

    def tolerance(self, position):
        """SNAP_PIXELS on screen, in mm."""
        x, y = position
        pixels = round(SNAP_PIXELS * view_tools.screen_scale(self.view))
        a, b = self.view.getPoint(x, y), self.view.getPoint(x + pixels, y)
        return math.dist(tuple(a), tuple(b))

    def walls(self):
        return [
            e
            for e in self.session.project["elements"] + self.pending
            if e["kind"] == "wall" and e["storey"] == self.level
        ]

    def known(self):
        return self.session.project["elements"] + self.pending

    def on_button(self, info):
        from pivy import coin

        event = info.getEvent()
        if event.getState() != coin.SoButtonEvent.DOWN:
            return
        if event.getButton() == coin.SoMouseButtonEvent.BUTTON1:
            info.setHandled()
            self.ortho = bool(event.wasShiftDown())
            self.click(event.getPosition().getValue())
            if self.snap_override is not None or self.snap_turn:  # good for one click
                self.snap_override, self.snap_turn, self._tab_at = None, 0, None
        elif event.getButton() == coin.SoMouseButtonEvent.BUTTON2:
            info.setHandled()
            self.escape()

    def on_move(self, info):
        event = info.getEvent()
        position = event.getPosition().getValue()
        self.ortho = bool(event.wasShiftDown())
        if self._tab_at is not None and math.dist(position, self._tab_at) > 3:
            self.snap_turn, self._tab_at = 0, None  # Tab's choice holds only where it was made
        self.position = position
        self.move(position)

    def cycle_snap(self):
        """Revit's Tab: the next of the snaps in reach of the cursor (tetragon_view's keys)."""
        if self.position is None:
            return
        self.snap_turn += 1
        self._tab_at = self.position
        self.move(self.position)
        count = getattr(self, "snap_count", 1)
        message(f"Tab: {self.snapped_to or 'as picked'} ({self.snap_turn % count + 1} of {count}).")

    def override_snap(self, kind):
        """Revit's snap overrides: the next click snaps only to `kind` (placing.SNAP_OVERRIDES),
        or as usual again with None."""
        self.snap_override = kind
        names = {"endpoint": "endpoints", "midpoint": "midpoints", "intersection":
                 "intersections", "nearest": "the nearest line", "perpendicular":
                 "perpendicular", "off": "nothing: the point as picked"}  # fmt: skip
        if kind is None:
            message("Snap override off.")
        else:
            message(f"The next click snaps to {names[kind]}. SS turns it off.")
        if self.position is not None:
            self.move(self.position)

    def snap_others(self):
        """Other elements' plan outlines on this level, for snapping (placing.snap_outlines),
        worked out once a revision."""
        key = (self.session.project.get("revision"), self.level, len(self.pending))
        if getattr(self, "_others", (None, None))[0] != key:
            self._others = (key, placing.snap_outlines(self.known(), self.level))
        return self._others[1]

    def on_key(self, info):
        from pivy import coin

        event = info.getEvent()
        if event.getState() != coin.SoButtonEvent.DOWN:
            return
        if event.getKey() == coin.SoKeyboardEvent.ESCAPE:
            info.setHandled()
            if self.typed:  # Esc drops a typed length first, as in Revit
                self.typed = ""
                self.prompt()
                return
            self.escape()
        elif event.getKey() in (coin.SoKeyboardEvent.RETURN, coin.SoKeyboardEvent.PAD_ENTER):
            info.setHandled()
            self.enter()

    def ready(self):
        return True

    def set_draw_mode(self, mode):
        """The Draw panel's choice: by lines, a rectangle, picked lines or picked walls."""
        if mode not in self.draw_modes:
            message(f"{options_bar().title.text()} doesn't draw that way.", error=True)
            return
        self.draw_mode = mode
        self.drawing_changed()

    def drawing_changed(self):
        """The way to draw changed: the sketch starts again, the bars show the choice."""
        self.draw([])
        options_bar().show_for(self)
        ribbon_context(self)
        self.prompt()

    def picked_line(self, position):
        """The line a Pick Lines click takes: a wall's face or centre line, a jamb or a grid
        line near the cursor, or None."""
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.line_near(
            self.session.project["elements"], point, self.tolerance(position), self.level,
            "faces", self.session.project.get("grids", []),
        )[1]  # fmt: skip

    def value_set(self):
        """The Options Bar's number changed."""

    def escape(self):
        self.finish()

    def enter(self):
        pass

    def anchor(self):
        """The point a typed length runs from (a wall's start), or None: nothing to type."""
        return None

    def place(self, point):
        """A click at a plan point, or a typed length's end."""

    def type_key(self, text):
        """A key typed in the view while the tool runs: digits, a decimal point and Backspace
        make a length, as Revit's listening dimension takes one. True if taken."""
        if self.anchor() is None:
            return False
        if text.isdigit():
            self.typed += text
        elif text in ".," and "." not in self.typed:
            self.typed += "."
        elif text == "\b":
            self.typed = self.typed[:-1]
        else:
            return False
        if self.typed:
            message(f"Length: {self.typed} mm. Enter places it; Esc drops it.")
        else:
            self.prompt()
        return True

    def apply_typed(self):
        """Enter after a typed length: the point that far from the anchor, where the cursor
        points."""
        typed, self.typed = self.typed, ""
        try:
            point = placing.toward(self.anchor(), self.cursor or self.anchor(), float(typed))
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.place(point)

    def snapped(self, position, start=None):
        """The plan point under the cursor, snapped as Revit snaps; None in a view along the
        level's plane."""
        point = self.plan_point(position)
        if point is None:
            message("Pick points in a plan or 3D view.", error=True)
            return None
        tolerance = self.tolerance(position)
        grids = self.session.project.get("grids", [])
        candidates = placing.snaps(
            point, self.walls(), tolerance, start, grids, others=self.snap_others(),
            override=self.snap_override, ortho=self.ortho and start is not None,
        )  # fmt: skip
        self.snap_count = len(candidates)
        point, self.snapped_to = candidates[self.snap_turn % len(candidates)]
        self.mark = (point, self.snapped_to, tolerance / 2)
        self.cursor = point
        return point

    def rubber_band(self, start, point, extra=()):
        length = math.dist(start, point)
        middle = ((start[0] + point[0]) / 2, (start[1] + point[1]) / 2)
        note = f"  ({self.snapped_to})" if self.snapped_to not in ("increment", "") else ""
        self.draw([[start, point], *extra], [(middle, f"{length:.0f}{note}")])

    def preview_point(self, p, z, label=False):
        """Where draw() puts a preview's point: a plan point at height `z` (a label 10 over
        it), or a point at its own height (a dormer's outline on a slope)."""
        return (p[0], p[1], (p[2] if len(p) > 2 else z) + (10 if label else 0))

    def pinned(self, records=(), removed=()):
        """Revit's Pin: whether these records would move a pinned element (saying so), which
        refuses the edit."""
        why = placing.pin_refusal(self.session.project["elements"], records, removed)
        if why:
            message(f"{why}.", error=True)
        return why is not None

    def save(self, record, label, drawings=()):
        """Save a new record (and, in the same edit, `drawings` it changes: its tag)."""
        self.pending.append(record)

        def done(ok, text):
            if record in self.pending:
                self.pending.remove(record)
            message(text if not ok else f"{label} placed.", error=not ok)

        self.session.edit([record], (), label, done, drawings=drawings)

    def save_all(self, records, label):
        """Save several new records in one edit (one undo), as `save` saves one."""
        self.pending.extend(records)

        def done(ok, text):
            for record in records:
                if record in self.pending:
                    self.pending.remove(record)
            message(text if not ok else f"{label} placed.", error=not ok)

        self.session.edit(records, (), label, done)

    # ---------------------------------------------------------------- preview

    def draw(self, lines, labels=(), z=None):
        """Blue preview lines [(points)] at the level (or at `z` in a view that isn't a
        plan), and temporary dimension labels."""
        from pivy import coin

        if self.preview is None:
            return
        self.preview.removeAllChildren()
        if self.mark is not None:  # Revit's snap mark where the cursor snapped
            lines = [*lines, *view_tools.snap_glyph(*self.mark)]
            self.mark = None
        if z is None or abs(self.view.getViewDirection()[2]) > 0.99:
            z = self.elevation() + 2  # a plan draws it at its level, under its cut
        material = coin.SoMaterial()
        material.diffuseColor = BLUE
        material.emissiveColor = BLUE
        style = coin.SoDrawStyle()
        style.lineWidth = 2
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        for node in (pick, material, style):
            self.preview.addChild(node)
        for points in lines:
            coords = coin.SoCoordinate3()
            xyz = [self.preview_point(p, z) for p in points]
            coords.point.setValues(0, len(points), xyz)
            line = coin.SoLineSet()
            line.numVertices.setValue(len(points))
            group = coin.SoSeparator()
            group.addChild(coords)
            group.addChild(line)
            self.preview.addChild(group)
        for point, text in labels:
            group = coin.SoSeparator()
            move = coin.SoTranslation()
            move.translation = self.preview_point(point, z, label=True)
            font = coin.SoFont()
            font.name = "Sans"  # Coin's default font is a monospace one
            font.size = 22  # screen points; Retina halves the drawn size
            label = coin.SoText2()
            label.string = text
            label.justification = coin.SoText2.CENTER
            for node in (move, font, label):
                group.addChild(node)
            self.preview.addChild(group)


class ColumnTool(Tool):
    """Revit's Column (Architecture › Build › Column: Architectural): its type chosen in the
    Type Selector (the project's, then Revit's rectangular and round concrete columns), its
    height in the Options Bar (the level's height to start with); its outline follows the
    cursor, snapped as walls are (grid crossings, wall ends), and each click places one,
    until Esc. Space turns the next one 90°, as in Revit."""

    value_label, value_name = "Height", "height"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        record = self.template_record()
        storey = next(s for s in session.project["storeys"] if s["id"] == self.level)
        self.height = float((record or {}).get("height_mm") or storey["height_mm"])
        self.turn = 0.0

    def prompt(self):
        message("Column: click where it stands. Space turns it 90°; Esc to finish.")

    def record_at(self, point):
        return placing.column(
            self.known(), self.level, point, self.template_record(), self.height, self.turn
        )

    def move(self, position):
        point = self.snapped(position)
        if point is None:
            return
        outline = placing.column_outline(self.record_at(point))
        self.draw([[*outline, outline[0]]])

    def click(self, position):
        point = self.snapped(position)
        if point is None:
            return
        record = self.record_at(point)
        self.save(record, f"Column {record['id']}")

    def space(self):
        """Space turns the column being placed 90°, as in Revit (tetragon_view.EditingKeys)."""
        self.turn = (self.turn + 90.0) % 180.0
        if self.cursor is not None:
            outline = placing.column_outline(self.record_at(self.cursor))
            self.draw([[*outline, outline[0]]])


class FixtureTool(Tool):
    """Revit's casework and plumbing fixtures (Architecture › Build › Component ▾ Fixture):
    its type chosen in the Type Selector (the project's, then a counter, tall unit, sink unit,
    hob, WC, basin, bath and shower at their standard sizes). Near a wall its back goes to the
    wall's face, square to it, and its side to a corner or to a fixture already on that face
    (placing.fixture_on_wall), so a kitchen's units run on; elsewhere it stands where clicked,
    snapped as walls are, and Space turns it 90°. A tick marks its front. Each click places
    one, until Esc."""

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.turn = 0.0
        self.position = None  # the cursor's last place, for Space to turn the preview there

    def prompt(self):
        message(
            "Fixture: click where it stands; near a wall its back goes to the wall. Space turns "
            "it; Esc to finish."
        )

    def record_at(self, position):
        """The fixture a click here would place, or None in a view along the level."""
        point = self.plan_point(position)
        if point is None:
            message("Pick points in a plan or 3D view.", error=True)
            return None
        known = self.known()
        record = placing.fixture(known, self.level, point, self.template_record(), self.turn)
        fixtures = [e for e in known if e["kind"] == "fixture" and e["storey"] == self.level]
        tolerance = self.tolerance(position)
        on_wall = placing.fixture_on_wall(record, self.walls(), point, 2 * tolerance, fixtures)
        if on_wall is not None:
            self.mark, self.snapped_to = None, "wall face"
            return on_wall
        point = self.snapped(position)
        return placing.fixture(known, self.level, point, self.template_record(), self.turn)

    def show(self, record):
        outline = placing.column_outline(record)
        front = midpoint(outline[0], outline[1])
        x, y = record["position"]
        self.draw([[*outline, outline[0]], [front, (x, y)]])

    def move(self, position):
        self.position = position
        record = self.record_at(position)
        if record is not None:
            self.show(record)

    def click(self, position):
        record = self.record_at(position)
        if record is None:
            return
        label = properties.type_name(record)
        self.save(record, f"{label} ({record['id']})")

    def space(self):
        """Space turns the fixture being placed 90°, as in Revit (tetragon_view.EditingKeys);
        against a wall it stays square to it."""
        self.turn = (self.turn + 90.0) % 360.0
        if self.position is not None:
            self.move(self.position)


class RailingTool(Tool):
    """Revit's Railing (Architecture › Circulation › Railing: Sketch Path): its type chosen in
    the Type Selector (the project's, then Revit's 1000, 1100 and 900 mm railings); click its
    path point by point, snapped as walls are, then Enter finishes it (Revit's Finish Edit
    Mode); Esc drops the sketch, or ends the tool with none."""

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points = []

    def prompt(self):
        if not self.points:
            message("Railing: click where its path starts.")
        else:
            message("Railing: click its next point; Enter finishes it, Esc drops it.")

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        self.draw([self.points + [point]] if self.points else cross(point))

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None or (self.points and math.dist(point, self.points[-1]) < 10):
            return
        self.points.append(point)
        self.prompt()

    def enter(self):
        try:
            record = placing.railing(self.known(), self.level, self.points, self.template_record())
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.save(record, f"Railing {record['id']}")
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class RailingStairTool(Tool):
    """Revit's Railing › Place on Stair: its type chosen in the Type Selector, as Railing's;
    point at a stair and the railings it would get show along both sides of each run, on its
    stringers; a click places them, until Esc."""

    title = "Place Railing on Stair"

    def __init__(self, session, view, kind):
        super().__init__(session, view, "railing")  # the railing's types and records

    def prompt(self):
        message("Place on Stair: click a stair; its runs get a railing each side. Esc to finish.")

    def stair_at(self, position):
        element = element_at(self, position)
        return element if element is not None and element["kind"] == "stair" else None

    def move(self, position):
        stair = self.stair_at(position)
        if stair is None:
            self.draw([])
            return
        records = placing.stair_railings(self.known(), stair, self.template_record())
        self.draw([[p[:2] for p in r["path"]] for r in records])

    def click(self, position):
        stair = self.stair_at(position)
        if stair is None:
            message("Click on a stair.", error=True)
            return
        records = placing.stair_railings(self.known(), stair, self.template_record())
        self.save_all(records, f"Railings on {stair.get('name') or stair['id']}")


class WallTool(Tool):
    """Revit's Wall: click the start, then each end; walls chain until Esc. The Options Bar's
    Location Line is the line of the wall the clicks draw: its centre line or a finish face
    (placing.located). Along a face, each wall of a chain runs to where its centre line meets
    the last one's, as does the last to the first's when the chain closes."""

    value_label, value_name = "Height", "height"
    check_label, check_name = "Chain", "chain"
    choice_label, choice_name = "Location Line", "location"
    choices = placing.LOCATION_LINES
    draw_modes = ("line", "arc", "rectangle", "pick_lines")
    draw_mode = "line"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.start_point = None
        self.arc_end = None  # Start-End-Radius Arc: the end, before the bulge is clicked
        self.chain = True
        self.previous = None  # the chain's last wall: (its id, the point it was drawn to)
        self.first = None  # and its first: (its id, the point it was drawn from)
        record = self.template_record()
        self.height = float(
            (record or {}).get("height_mm")
            or next(s for s in session.project["storeys"] if s["id"] == self.level)["height_mm"]
        )

    @property
    def location(self):
        """Revit remembers the Location Line from one wall tool to the next."""
        return _state.get("wall_location", "centerline")

    @location.setter
    def location(self, value):
        _state["wall_location"] = value

    def prompt(self):
        if self.draw_mode == "pick_lines":
            message("Wall, Pick Lines: click a line to put a wall on it. Esc to finish.")
        elif self.draw_mode == "rectangle":
            corner = "the first corner" if self.start_point is None else "the opposite corner"
            message(f"Wall, Rectangle: click {corner}. Esc to finish.")
        elif self.draw_mode == "arc":
            step = ("the start" if self.start_point is None else "the end"
                    if self.arc_end is None else "how far its middle bulges")  # fmt: skip
            message(f"Wall, Start-End-Radius Arc: click {step}. Esc to finish.")
        elif self.start_point is None:
            message("Wall: click the start point. Esc to finish.")
        else:
            message("Wall: click the end point. Esc ends the chain.")

    def drawing_changed(self):
        self.start_point = self.arc_end = None
        self.previous = self.first = None
        super().drawing_changed()

    def arced(self, start, end, through):
        """The curved wall from `start` to `end` whose middle stands where `through` is off the
        chord (tetragon.wall_arcs), on its centre line; a half circle at most."""
        record = placing.wall(
            self.known(), start, end, self.level, self.template_record(), self.height
        )
        record.setdefault("thickness_mm", 300.0)
        chord = math.dist(start, end)
        nx, ny = -(end[1] - start[1]) / chord, (end[0] - start[0]) / chord
        bulge = (through[0] - start[0]) * nx + (through[1] - start[1]) * ny
        bulge = max(-chord / 2, min(chord / 2, bulge))
        if abs(bulge) < 1:
            raise ValueError("Click off the line for the arc's bulge")
        record["arc_mm"] = round(bulge, 1)
        return record

    def rectangle(self, a, b):
        """The four walls round a rectangle from corner `a` to `b` (placing.rectangle_walls)."""
        return placing.rectangle_walls(
            self.known(), a, b, self.level, self.template_record(), self.height, self.location
        )

    def pick(self, position):
        if self.draw_mode == "arc" and self.arc_end is not None:
            # An arc's bulge: no angle from the start to snap to, only the model's points.
            return self.snapped(position, None)
        return self.snapped(position, self.start_point)

    def drawn(self, start, end):
        """The wall a line drawn from `start` to `end` places, at its location line."""
        record = placing.wall(
            self.known(), start, end, self.level, self.template_record(), self.height
        )
        record.setdefault("thickness_mm", 300.0)
        return placing.located(record, self.location)

    def move(self, position):
        if self.draw_mode == "pick_lines":
            line = self.picked_line(position)
            self.draw([list(line)] if line is not None else [])
            return
        point = self.pick(position)
        if point is None:
            return
        if self.start_point is None:
            self.draw(cross(point))
            return
        if self.draw_mode == "arc":
            if self.arc_end is None:
                self.rubber_band(self.start_point, point)
                return
            from tetragon import wall_arcs

            try:
                record = self.arced(self.start_point, self.arc_end, point)
            except ValueError:
                self.draw([[self.start_point, self.arc_end]])
                return
            half = record["thickness_mm"] / 2
            lines = [wall_arcs.polyline(record, across) for across in (-half, 0, half)]
            radius = wall_arcs.circle(record)[1]
            self.draw(lines, [(wall_arcs.at(record, wall_arcs.length(record) / 2)[0],
                               f"R {radius:.0f}")])  # fmt: skip
            return
        if self.draw_mode == "rectangle":
            try:
                records = self.rectangle(self.start_point, point)
            except ValueError:
                self.draw(cross(point))
                return
            self.draw([line for r in records for line in placing.element_lines(r)])
            return
        faces = []
        if math.dist(self.start_point, point) >= 1:  # the wall's faces, as Revit previews it
            faces = placing.element_lines(self.drawn(self.start_point, point))
        self.rubber_band(self.start_point, point, faces)

    def latest(self, ref, point):
        """The chain's wall `ref` refers to, as last sent, if it was drawn at `point`."""
        if ref is None or tuple(ref[1]) != tuple(point):
            return None
        return next((e for e in reversed(self.known()) if e["id"] == ref[0]), None)

    def click(self, position):
        if self.draw_mode == "pick_lines":
            line = self.picked_line(position)
            if line is None:
                message("Click on a wall's face or centre line, a jamb or a grid.", error=True)
                return
            record = placing.wall_on_line(
                self.known(), line, self.level, self.template_record(), self.height,
                self.location,
            )  # fmt: skip
            self.save(record, f"Wall {record['id']}")
            return
        point = self.pick(position)
        if point is not None:
            self.place(point)

    def anchor(self):
        return self.start_point

    def place(self, point):
        if self.start_point is None:
            self.start_point = point
            self.prompt()
            return
        if self.draw_mode == "arc":
            if self.arc_end is None:
                if math.dist(self.start_point, point) < 1:
                    message("Click the arc's end away from its start.", error=True)
                    return
                self.arc_end = point
                self.prompt()
                return
            try:
                record = self.arced(self.start_point, self.arc_end, point)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.save(record, f"Wall {record['id']}")
            # Chained, the next arc or line starts where this one ends.
            self.start_point = self.arc_end if self.chain else None
            self.arc_end = None
            self.draw([])
            self.prompt()
            return
        if self.draw_mode == "rectangle":
            try:
                records = self.rectangle(self.start_point, point)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.save_all(records, f"Walls {records[0]['id']}–{records[-1]['id']}")
            self.start_point = None
            self.draw([])
            self.prompt()
            return
        try:
            record = self.drawn(self.start_point, point)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        records = [record]
        if self.location != "centerline":
            previous = self.latest(self.previous, self.start_point)
            if previous is not None:
                previous, record = placing.chain_corner(previous, record)
                records = [previous, record]
            first = self.latest(self.first, point)
            if first is not None and first["id"] != records[0]["id"]:
                record, first = placing.chain_corner(record, first)
                records = [*records[:-1], record, first]
        self.save_all(records, f"Wall {record['id']}")
        if self.first is None or not self.chain:
            self.first = (record["id"], self.start_point)
        self.previous = (record["id"], point)
        self.start_point = point if self.chain else None
        self.prompt()

    def escape(self):
        if self.start_point is not None:
            self.start_point = self.arc_end = None
            self.previous = self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class OpeningTool(Tool):
    """Revit's Door and Window: point at a wall, click to place it there. A door opens to the
    side of the wall the cursor is on, its swing drawn as the cursor moves. With Tag on
    Placement (on, as in Revit, and kept between uses) the plan in front gets a live tag of
    it in the same edit (placing.tag)."""

    check_label, check_name = "Tag on Placement", "tag_on_placement"

    @property
    def tag_on_placement(self):
        return _state.get("tag_on_placement", True)

    @tag_on_placement.setter
    def tag_on_placement(self, on):
        _state["tag_on_placement"] = on

    def tagged(self, record):
        """The plan in front with a tag of the new record, as a list, or [] where there's no
        plan to tag on (a 3D view, a section, an outline drawing) or the box is off."""
        import tetragon_views

        if not self.tag_on_placement:
            return []
        drawing_id = (tetragon_views.active_record() or {}).get("spec", {}).get("drawing")
        drawing = next((d for d in self.session.project["drawings"] if d["id"] == drawing_id), None)
        if drawing is None or drawing.get("kind") != "plan" or placing.annotatable(drawing):
            return []
        elements = [*self.session.project["elements"], record]
        return [placing.tag(drawing, elements, record["id"])]

    def prompt(self):
        if self.kind == "door":
            message("Door: click on a wall, on the side it opens to. Esc to finish.")
            return
        message(f"{SINGULAR[self.kind]}: click on a wall. Esc to finish.")

    def host_at(self, position):
        """(the wall under the cursor, the plan point on it), or (None, None): a wall of the
        tool's level first, as Revit places on the view's level. In a plan the pick ray also
        meets the walls below it (its walls are picked by their bottom faces, level with the
        tops of the walls below), so the first wall along it may be a storey down."""
        walls = [(e, p) for e, _, p in hits(self, position) if e["kind"] == "wall"]
        for element, point in walls:
            if element["storey"] == self.level:
                return element, point[:2]
        return (walls[0][0], walls[0][1][:2]) if walls else (None, None)

    def move(self, position):
        host, point = self.host_at(position)
        if host is None:
            self.draw([])
            return
        try:
            record = placing.opening(self.known(), self.kind, host, point, self.template_record())
        except ValueError as exc:
            message(str(exc), error=True)
            return
        (x0, y0), (x1, y1) = host["start"], host["end"]
        length = math.dist((x0, y0), (x1, y1))
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        nx, ny = -uy, ux
        half = host["thickness_mm"] / 2
        a, b = record["offset_mm"], record["offset_mm"] + record["width_mm"]
        corners = [
            (x0 + ux * s + nx * h, y0 + uy * s + ny * h)
            for s, h in ((a, -half), (b, -half), (b, half), (a, half), (a, -half))
        ]
        dims = placing.opening_dimensions(self.known(), record, host)
        lines = [corners] + [[d["start"], d["end"]] for d in dims]
        if self.kind == "door":  # its swing, to the side the cursor is on
            lines += placing.swing_preview(record, host)
        labels = [(midpoint(d["start"], d["end"]), f"{d['value']:.0f}") for d in dims]
        self.draw(lines, labels)

    def click(self, position):
        host, point = self.host_at(position)
        if host is None:
            message(f"Click on a wall to place the {self.kind}.", error=True)
            return
        try:
            record = placing.opening(self.known(), self.kind, host, point, self.template_record())
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.save(record, f"{SINGULAR[self.kind]} {record['id']}", self.tagged(record))


def midpoint(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def cross(point, size=150):
    x, y = point
    return [[(x - size, y), (x + size, y)], [(x, y - size), (x, y + size)]]


class PolygonSketch:
    """A boundary sketched point by point, as Revit's Boundary Line: each click a corner,
    snapped as walls are; the first corner again (or Enter) closes it. The tool keeps the
    corners in `self.points`."""

    def sketch_move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
            return
        closing = [[point, self.points[0]]] if len(self.points) >= 2 else []
        self.draw([self.points + [point], *closing])

    def sketch_click(self, position):
        """Add the corner clicked; True when the click closes the boundary instead."""
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return False
        if len(self.points) >= 3 and math.dist(point, self.points[0]) <= self.tolerance(position):
            return True
        self.points.append(point)
        self.prompt()
        return False


class FloorTool(PolygonSketch, Tool):
    """Revit's Floor: sketch the boundary point by point (the first point again or Enter
    finishes it), or tick Pick Walls and click the walls around it in order, then Enter. Esc
    drops the sketch."""

    check_label, check_name = "Pick Walls", "pick_walls"
    draw_modes = ("line", "rectangle", "pick_lines", "pick_walls")
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points, self.walls_picked, self.lines = [], [], []
        self.pick_walls = False
        self.shape = "line"  # how the boundary is sketched when not by Pick Walls

    @property
    def draw_mode(self):
        return "pick_walls" if self.pick_walls else self.shape

    @draw_mode.setter
    def draw_mode(self, mode):
        self.pick_walls = mode == "pick_walls"
        if mode != "pick_walls":
            self.shape = mode

    def drawing_changed(self):
        self.points, self.walls_picked, self.lines = [], [], []
        super().drawing_changed()

    def check_set(self):
        """Pick Walls ticked or cleared in the Options Bar: as the Draw panel's choice."""
        self.drawing_changed()

    def prompt(self):
        if self.pick_walls:
            message(
                f"Floor: click the walls around it in order ({len(self.walls_picked)}); Enter finishes."
            )
        elif self.shape == "pick_lines":
            message(
                f"Floor: click the lines round it in order ({len(self.lines)}); Enter finishes."
            )
        elif self.shape == "rectangle":
            corner = "the first corner" if not self.points else "the opposite corner"
            message(f"Floor, Rectangle: click {corner}.")
        elif not self.points:
            message("Floor: click the boundary's first point.")
        else:
            message("Floor: click the next point; the first point or Enter finishes, Esc drops it.")

    def move(self, position):
        if self.pick_walls:
            self.draw([[w["start"], w["end"]] for w in self.walls_picked])
            return
        if self.shape == "pick_lines":
            line = self.picked_line(position)
            self.draw([*(list(p) for p in self.lines), *([list(line)] if line else [])])
            return
        if self.shape == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.draw([placing.rectangle(self.points[0], point)])
            except ValueError:
                self.draw(cross(point))
            return
        self.sketch_move(position)

    def click(self, position):
        if self.pick_walls:
            # The wall itself, even where a door or window in it is nearer the cursor.
            wall, _ = OpeningTool.host_at(self, position)
            if wall is None:
                message("Click on a wall.", error=True)
                return
            if wall not in self.walls_picked:
                self.walls_picked.append(wall)
            self.move(position)
            self.prompt()
            return
        if self.shape == "pick_lines":
            line = self.picked_line(position)
            if line is None:
                message("Click on a wall's face or centre line, a jamb or a grid.", error=True)
                return
            self.lines.append(line)
            self.move(position)
            self.prompt()
            return
        if self.shape == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.points = placing.rectangle(self.points[0], point)[:4]
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.enter()
            return
        if self.sketch_click(position):
            self.enter()

    def enter(self):
        try:
            if self.pick_walls:
                outline = placing.outline_from_walls(self.walls_picked)
            elif self.shape == "pick_lines":
                outline = placing.outline_from_lines(self.lines)
            else:
                outline = self.points
            record = placing.floor(self.known(), outline, self.level, self.template_record())
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points, self.walls_picked, self.lines = [], [], []
        self.draw([])
        self.save(record, f"Floor {record['id']}")
        self.prompt()

    def escape(self):
        if self.points or self.walls_picked or self.lines:
            self.points, self.walls_picked, self.lines = [], [], []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class InPlaceFormTool(PolygonSketch, Tool):
    """Revit's Model In-Place, an Extrusion (Architecture › Component › Model In-Place): sketch
    its outline point by point or as a rectangle (the first point again or Enter finishes it),
    and it is extruded from the level up the Options Bar's Height (placing.in_place_form): a
    plinth, a planter, a chimney stack. With the Options Bar's Form at Void it cuts what it
    meets instead (placing.void_cuts): a niche, a notch, a hole; at Mass it is Revit's In-Place
    Mass, to model by face (CurtainSystemTool). Esc drops the sketch."""

    value_label, value_name = "Height", "height_mm"
    choice_label, choice_name = "Form", "form"
    choices = [("Solid", "solid"), ("Void", "void"), ("Mass", "mass")]
    start_form = "solid"
    draw_modes = ("line", "rectangle")
    draw_mode = "line"
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points, self.height_mm, self.form = [], 1000.0, self.start_form

    @property
    def title(self):
        return "In-Place Mass" if self.form == "mass" else "Model In-Place"

    def types(self):
        return []

    def default_template(self):
        return None

    def drawing_changed(self):
        self.points = []
        super().drawing_changed()

    def prompt(self):
        if self.draw_mode == "rectangle":
            corner = "the first corner" if not self.points else "the opposite corner"
            message(f"Model In-Place, Rectangle: click {corner}.")
        elif not self.points:
            message("Model In-Place: click its outline's first point.")
        else:
            message("Model In-Place: click the next point; the first point or Enter extrudes it.")

    def move(self, position):
        if self.draw_mode == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.draw([placing.rectangle(self.points[0], point)])
            except ValueError:
                self.draw(cross(point))
            return
        self.sketch_move(position)

    def click(self, position):
        if self.draw_mode == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.points = placing.rectangle(self.points[0], point)[:4]
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.enter()
            return
        if self.draw_mode == "rectangle":
            point = self.snapped(position)
            if point is not None:
                self.points = [point]
                self.prompt()
            return
        if self.sketch_click(position):
            self.enter()

    def enter(self):
        void = self.form == "void"
        try:
            record = placing.in_place_form(self.session.project, self.level,
                                           [p[:2] for p in self.points],
                                           float(self.height_mm or 0), void=void,
                                           mass=self.form == "mass")  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        cut = placing.void_cuts(self.session.project, record) if void else []
        self.points = []
        self.draw([])
        note = f" It cuts {', '.join(r['id'] for r in cut)}." if cut else (
            " It meets nothing to cut." if void else "")  # fmt: skip
        self.session.edit([record, *cut], (), f"Model In-Place {record['id']}",
                          lambda ok, text: message(text + note if ok else text,
                                                   error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class BlendTool(PolygonSketch, Tool):
    """Revit's Model In-Place, a Blend (Create › Blend): sketch its base boundary point by
    point (the first point again or Enter closes it), then its top boundary with as many
    corners, and it lofts from the one at its level to the other the Options Bar's Height
    above (placing.in_place_blend): a tapering chimney, a hopper, a massing frustum. Its Form
    is Solid, Void (it cuts what it meets) or Mass. Esc drops the sketch."""

    value_label, value_name = "Height", "height_mm"
    choice_label, choice_name = "Form", "form"
    choices = [("Solid", "solid"), ("Void", "void"), ("Mass", "mass")]
    sketch = True
    title = "Blend"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points, self.base, self.height_mm, self.form = [], None, 3000.0, "solid"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.base is None:
            message("Blend: sketch its base boundary; the first point again or Enter closes it.")
        else:
            message(f"Blend: sketch its top boundary, {len(self.base)} corners in the base's "
                    "order; the first point again or Enter closes it.")  # fmt: skip

    def move(self, position):
        self.sketch_move(position)
        if self.base is not None and self.preview is not None:
            base = [*self.base, self.base[0]]
            point = self.snapped(position, self.points[-1] if self.points else None)
            lines = [base]
            if point is not None:
                lines.append([*self.points, point] if self.points else [point, point])
            self.draw(lines)

    def click(self, position):
        if self.sketch_click(position):
            self.enter()

    def enter(self):
        if len(self.points) < 3:
            message("A boundary needs three corners or more.", error=True)
            return
        if self.base is None:
            self.base, self.points = [p[:2] for p in self.points], []
            self.prompt()
            return
        top = [p[:2] for p in self.points]
        if len(top) != len(self.base):
            message(f"The top needs {len(self.base)} corners, as its base: it has {len(top)}.",
                    error=True)  # fmt: skip
            return
        void = self.form == "void"
        try:
            record = placing.in_place_blend(self.session.project, self.level, self.base, top,
                                            float(self.height_mm or 0), void=void,
                                            mass=self.form == "mass")  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        cut = placing.void_cuts(self.session.project, record) if void else []
        self.points, self.base = [], None
        self.draw([])
        self.session.edit([record, *cut], (), f"Blend {record['id']}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points or self.base is not None:
            self.points, self.base = [], None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class InPlaceMassTool(InPlaceFormTool):
    """Revit's In-Place Mass (Massing & Site › Conceptual Mass): Model In-Place with its Form
    at Mass. A massing shape, seen through, to lay curtain systems on (CurtainSystemTool); no
    drawing, render or export shows it."""

    start_form = "mass"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.height_mm = 6000.0


class CurtainSystemTool(Tool):
    """Revit's Curtain System by Face (Massing & Site › Model by Face › Curtain System): click
    the faces of an in-place form or mass to select them (near an edge of its outline: that
    side; inside it: its top; again: off), then Enter (Create System) lays a curtain grid on
    them, its bays and rows no larger than the Options Bar's Spacing
    (placing.curtain_system_by_face). Faces of one form at a time. Esc drops the selection."""

    value_label, value_name = "Spacing", "spacing_mm"
    title = "Curtain System"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.form, self.faces, self.spacing_mm = None, [], 1500.0

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if not self.faces:
            message("Curtain System: click a form's faces (near an edge: its side; inside: its "
                    "top). Enter creates the system.")  # fmt: skip
        else:
            message(f"Curtain System: {', '.join(self.faces)} of {self.form['id']} selected. "
                    "Click more faces, or Enter to create the system.")  # fmt: skip

    def move(self, position):
        self.show()

    def show(self):
        """The selected faces in blue: a side's edge, the top's outline, drawn over the form's
        top (at the level they would lie inside it, under its cut)."""
        if self.form is None:
            self.draw([])
            return
        top = self.elevation() + self.form.get("base_mm", 0) + self.form["height_mm"] + 10
        ring = [(p[0], p[1], top) for p in self.form["outline"]]
        lines = []
        for key in self.faces:
            if key == "top":
                lines.append([*ring, ring[0]])
            elif key.startswith("round:"):  # a drum's facet: its own edge, over the form
                from tetragon.curtain_system import face

                points = face(self.form, key, self.elevation())["points"]
                lines.append([(p[0], p[1], top) for p in points[:2]])
            else:
                i = int(key.split(":")[1])
                lines.append([ring[i], ring[(i + 1) % len(ring)]])
        self.draw(lines)

    def click(self, position):
        point = self.plan_point(position)
        found = placing.form_face_at(self.known(), point, self.tolerance(position),
                                     self.level) if point else None  # fmt: skip
        if found is None:
            message("Click a face of an in-place form or mass.", error=True)
            return
        form, key = found
        if self.form is None or form["id"] != self.form["id"]:
            self.form, self.faces = form, []
        if key in self.faces:
            self.faces.remove(key)
        else:
            from tetragon.curtain_system import face

            try:
                face(form, key, 0.0)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.faces.append(key)
        self.show()
        self.prompt()

    def enter(self):
        if self.form is None or not self.faces:
            message("Select a form's faces first.", error=True)
            return
        spacing = float(self.spacing_mm or 0)
        try:
            record = placing.curtain_system_by_face(self.session.project, self.form["id"],
                                                    self.faces, spacing, spacing)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = self.form.get("name") or self.form["id"]
        self.form, self.faces = None, []
        self.draw([])
        self.session.edit([record], (), f"Curtain System on {name}",
                          lambda ok, text: message(f"{record['id']} lies on {name}." if ok
                                                   else text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.faces:
            self.form, self.faces = None, []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class WallByFaceTool(CurtainSystemTool):
    """Revit's Wall by Face (Massing & Site › Model by Face › Wall): click the side faces of an
    in-place form or mass (near an edge of its outline; again: off), then Enter puts a wall of
    the Type Selector's type on each, from its base up its height, its Options Bar's Location
    Line on the face (placing.walls_by_face). Esc drops the selection."""

    value_label = None
    choice_label, choice_name = "Location Line", "location"
    choices = placing.LOCATION_LINES
    title = "Wall by Face"
    element = "wall"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.location = "finish-exterior"

    def types(self):
        own = properties.project_types(self.session.project["elements"], self.element)
        return own + placing.built_in_types(self.element, [name for name, _, _ in own])

    def default_template(self):
        return Tool.default_template(self)

    def template_record(self):
        if self.template is None:
            return None
        found = next((e for e in self.session.project["elements"] if e["id"] == self.template),
                     None)  # fmt: skip
        return found or placing.built_in_record(self.element, self.template)

    def prompt(self):
        picked = f" {', '.join(self.faces)} of {self.form['id']} selected." if self.faces else ""
        message(f"Wall by Face: click a form's sides (near an edge of its outline).{picked} Enter "
                "places the walls.")  # fmt: skip

    def click(self, position):
        point = self.plan_point(position)
        found = placing.form_face_at(self.known(), point, self.tolerance(position),
                                     self.level) if point else None  # fmt: skip
        if found is None or found[1] == "top":
            message("Click near an edge of an in-place form or mass: its side.", error=True)
            return
        super().click(position)

    def enter(self):
        if self.form is None or not self.faces:
            message("Select a form's sides first.", error=True)
            return
        try:
            records = placing.walls_by_face(self.session.project, self.form["id"], self.faces,
                                            self.template_record(), self.location)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = self.form.get("name") or self.form["id"]
        self.form, self.faces = None, []
        self.draw([])
        self.session.edit(records, (), f"Wall by Face on {name}",
                          lambda ok, text: message(f"{len(records)} walls on {name}." if ok
                                                   else text, error=not ok))  # fmt: skip
        self.prompt()


class FloorByFaceTool(WallByFaceTool):
    """Revit's Floor by Face (Massing & Site › Model by Face › Floor) on Mass Floors: click
    inside an in-place form or mass and a floor of the Type Selector's type goes in at each
    level it spans, its boundary the form's section there (placing.floors_by_face)."""

    choice_label = None
    title = "Floor by Face"
    element = "slab"

    def prompt(self):
        message("Floor by Face: click inside a form or mass: a floor at each level it spans.")

    def move(self, position):
        pass

    def click(self, position):
        point = self.plan_point(position)
        found = placing.form_face_at(self.known(), point, self.tolerance(position),
                                     self.level) if point else None  # fmt: skip
        if found is None:
            message("Click inside an in-place form or mass.", error=True)
            return
        form = found[0]
        try:
            records = placing.floors_by_face(self.session.project, form["id"],
                                             self.template_record())  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = form.get("name") or form["id"]
        self.session.edit(records, (), f"Floor by Face in {name}",
                          lambda ok, text: message(f"{len(records)} floors in {name}." if ok
                                                   else text, error=not ok))  # fmt: skip

    def enter(self):
        pass


class RoofByFaceTool(FloorByFaceTool):
    """Revit's Roof by Face (Massing & Site › Model by Face › Roof): click inside an in-place
    form or mass and a roof of the Type Selector's type goes on the Options Bar's Faces: its
    top (flat), or a blend's sloped sides (rising along them, flat over the top), its
    underside on them (placing.roof_by_face). On a revolution, its curved top: a dome or a
    cone, faceted round its axis."""

    title = "Roof by Face"
    element = "roof"
    choice_label, choice_name = "Faces", "faces"
    choices = [("Top", "top"), ("Sloped Sides", "sides")]

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.faces = "top"

    def prompt(self):
        message("Roof by Face: click inside a form or mass: a roof on its top.")

    def click(self, position):
        point = self.plan_point(position)
        found = placing.form_face_at(self.known(), point, self.tolerance(position),
                                     self.level, curved=True) if point else None  # fmt: skip
        if found is None:
            message("Click inside an in-place form or mass.", error=True)
            return
        form = found[0]
        from tetragon.curtain_system import face_keys

        faces = (None if self.faces == "top"
                 else [k for k in face_keys(form) if k != "top"])  # fmt: skip
        try:
            records = placing.roofs_by_face(self.session.project, form["id"],
                                            self.template_record(), faces)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = form.get("name") or form["id"]
        made = ", ".join(r["id"] for r in records)
        self.session.edit(records, (), f"Roof by Face on {name}",
                          lambda ok, text: message(f"{made} on {name}." if ok
                                                   else text, error=not ok))  # fmt: skip


class ShaftTool(PolygonSketch, Tool):
    """Revit's Shaft Opening (Architecture › Opening › Shaft): sketch its outline point by point
    or as a rectangle (the first point again or Enter finishes it), and it cuts the floors and
    ceilings from the view's level up to the Options Bar's Top Constraint
    (placing.shaft_cut) in one edit. Esc drops the sketch."""

    choice_label, choice_name = "Top Constraint", "top"
    draw_modes = ("line", "rectangle")
    draw_mode = "line"
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points = []
        above = self.levels_above()
        self.top = above[0][1] if above else None

    def types(self):
        return []

    def default_template(self):
        return None

    def levels_above(self):
        levels = sorted(self.session.project["storeys"], key=lambda s: s["elevation_mm"])
        base = next(s["elevation_mm"] for s in levels if s["id"] == self.level)
        return [(s["name"], s["id"]) for s in levels if s["elevation_mm"] > base]

    @property
    def choices(self):
        return self.levels_above()

    def drawing_changed(self):
        self.points = []
        super().drawing_changed()

    def prompt(self):
        if self.draw_mode == "rectangle":
            corner = "the first corner" if not self.points else "the opposite corner"
            message(f"Shaft, Rectangle: click {corner}.")
        elif not self.points:
            message("Shaft: click its outline's first point.")
        else:
            message("Shaft: click the next point; the first point or Enter finishes it.")

    def move(self, position):
        if self.draw_mode == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.draw([placing.rectangle(self.points[0], point)])
            except ValueError:
                self.draw(cross(point))
            return
        self.sketch_move(position)

    def click(self, position):
        if self.draw_mode == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.points = placing.rectangle(self.points[0], point)[:4]
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.enter()
            return
        if self.draw_mode == "rectangle":
            point = self.snapped(position)
            if point is not None:
                self.points = [point]
                self.prompt()
            return
        if self.sketch_click(position):
            self.enter()

    def enter(self):
        if self.top is None:
            message("A shaft needs a level above this one to run up to.", error=True)
            return
        try:
            records = placing.shaft_cut(self.session.project, self.points, self.level, self.top)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        ids = ", ".join(r["id"] for r in records)
        self.session.edit(records, (), f"Shaft through {ids}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class RoofOpeningTool(PolygonSketch, Tool):
    """Revit's By Face and Vertical openings in a roof (Architecture › Opening): sketch the
    opening's outline over a roof point by point or as a rectangle (the first point again or
    Enter finishes it); it is cut through the roof under it, square to the slope (By Face, a
    skylight's) or straight down (Vertical), in one edit (placing.roof_opened). Esc drops the
    sketch."""

    draw_modes = ("line", "rectangle")
    draw_mode = "line"
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points = []

    @property
    def cut(self):
        return "face" if self.kind == "roof_opening_face" else "vertical"

    @property
    def title(self):
        return "Create Opening by Face" if self.cut == "face" else "Create Vertical Opening"

    def types(self):
        return []

    def default_template(self):
        return None

    def ready(self):
        if not any(e["kind"] == "roof" or placing.is_extruded_roof(e)
                   for e in self.session.project["elements"]):  # fmt: skip
            message("There is no roof to open: place a roof first.", error=True)
            return False
        return super().ready()

    def prompt(self):
        name = "Opening by Face" if self.cut == "face" else "Vertical Opening"
        if self.draw_mode == "rectangle":
            corner = "the first corner" if not self.points else "the opposite corner"
            message(f"{name}, Rectangle: click {corner} over a roof.")
        elif not self.points:
            message(f"{name}: click its outline's first point over a roof.")
        else:
            message(f"{name}: click the next point; the first point or Enter finishes it.")

    def roof_under(self, points):
        """The roof whose footprint holds the whole outline, the lowest first."""
        from tetragon.dormers import roof_points
        from tetragon.geometry2d import inside

        levels = {s["id"]: s["elevation_mm"] for s in self.session.project["storeys"]}

        def eaves(r):  # a Roof by Extrusion runs at its path's height
            return r["path"][0][2] if placing.is_extruded_roof(r) else r.get("eaves_mm", 0)

        roofs = sorted((e for e in self.session.project["elements"]
                        if e["kind"] == "roof" or placing.is_extruded_roof(e)),
                       key=lambda r: levels.get(r["storey"], 0) + eaves(r))  # fmt: skip
        for roof in roofs:
            footprint = (placing.extruded_roof_footprint(roof) if placing.is_extruded_roof(roof)
                         else roof_points({"roof_type": "gable", **roof}))  # fmt: skip
            if all(inside(tuple(p[:2]), footprint) for p in points):
                return roof
        return None

    def move(self, position):
        if self.draw_mode == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.draw([placing.rectangle(self.points[0], point)])
            except ValueError:
                self.draw(cross(point))
            return
        self.sketch_move(position)

    def click(self, position):
        if self.draw_mode == "rectangle" and self.points:
            point = self.snapped(position, self.points[0])
            if point is None:
                return
            try:
                self.points = placing.rectangle(self.points[0], point)[:4]
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.enter()
            return
        if self.draw_mode == "rectangle":
            point = self.snapped(position)
            if point is not None:
                self.points = [point]
                self.prompt()
            return
        if self.sketch_click(position):
            self.enter()

    def enter(self):
        if len(self.points) < 3:
            message("An opening's outline needs three points or more.", error=True)
            return
        roof = self.roof_under(self.points)
        if roof is None:
            message("Sketch the opening inside one roof's footprint.", error=True)
            return
        try:
            if placing.is_extruded_roof(roof):  # its opening a void it is cut by
                records = list(placing.extruded_roof_opened(
                    self.session.project, roof, [p[:2] for p in self.points], self.cut))  # fmt: skip
            else:
                records = [placing.roof_opened(roof, [p[:2] for p in self.points], self.cut)]
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.session.edit(records, (), f"Opening in {roof['id']}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class SiteTool(Tool):
    """What the site's tools share: no Type Selector, the ground floor's plan, and the Options
    Bar's Remove, which makes a click take away the tree, hedge or lawn under it."""

    check_label, check_name = "Remove", "removing"
    removing = False

    @property
    def title(self):
        """The Options Bar's "Modify | ..." for each site tool."""
        return {"tree": "Place Tree", "hedge": "Sketch Hedge",
                "lawn": "Create Lawn Boundary"}[self.kind]  # fmt: skip

    def types(self):
        return []

    def default_template(self):
        return None

    def default_level(self):
        """Site planting stands on the ground: the lowest level, whichever plan is in front
        (only the ground floor's plan draws it, as its sheets do)."""
        return min(self.session.project["storeys"], key=lambda s: s["elevation_mm"])["id"]

    def check_set(self):
        self.drawing_changed()

    def taken(self):
        """Ids placed and not saved yet, by any site tool since (held in the module's state,
        so a tool started again mid-save still sees them): a click before the last is saved
        takes the next id."""
        return set(_state["site_pending"])

    def plant(self, label, **batch):
        """Save new site records (`trees` or `plantings`) in one edit, their ids held as
        pending until it is saved or refused."""
        ids = [r["id"] for rows in batch.values() for r in rows]
        _state["site_pending"].extend(ids)

        def done(ok, text):
            for id in ids:
                if id in _state["site_pending"]:
                    _state["site_pending"].remove(id)
            message(f"{label} placed." if ok else text, error=not ok)

        self.session.edit(label=label, done=done, **batch)

    def remove_at(self, position):
        """Remove's click: the planting under the cursor taken away, in one edit."""
        from tetragon.landscape import planting_at

        point = self.plan_point(position)
        if point is None:
            return
        hit = planting_at(self.session.project, point, self.tolerance(position))
        if hit is None:
            message("Remove: click on a tree, hedge or lawn.", error=True)
            return
        collection, found = hit
        self.session.edit(label=f"Remove {found}", **{"remove_" + collection: [found]},
                          done=lambda ok, text: message(f"{found} removed." if ok else text,
                                                        error=not ok))  # fmt: skip


class TreeTool(SiteTool):
    """Vectorworks' Plant tool, Revit's Site Component (Massing & Site › Model Site › Tree):
    the species in the Options Bar, its crown radius beside it; the canopy follows the cursor,
    snapped as walls are, and each click plants one, until Esc. Plans and renders show it
    (tetragon.landscape)."""

    value_label, value_name = "Crown Radius", "crown"
    choice_label, choice_name = "Species", "species"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.crown, self.species = 2600.0, "deciduous"

    @property
    def choices(self):
        from tetragon.landscape import SPECIES

        return [(name.capitalize(), name) for name in SPECIES]

    def prompt(self):
        if self.removing:
            message("Tree, Remove: click a tree, hedge or lawn to take it away; Esc to finish.")
        else:
            message("Tree: click where it stands; Esc to finish.")

    def value_set(self):
        if self.cursor is not None:
            self.preview_at(self.cursor)

    def preview_at(self, point):
        from tetragon.landscape import lobed

        ring = lobed(point[0], point[1], self.crown)
        self.draw([[*ring, ring[0]], *cross(point)])

    def move(self, position):
        if self.removing:
            return
        point = self.snapped(position)
        if point is not None:
            self.preview_at(point)

    def click(self, position):
        from tetragon.landscape import placed_tree

        if self.removing:
            self.remove_at(position)
            return
        point = self.snapped(position)
        if point is None:
            return
        try:
            tree = placed_tree(self.session.project, point, self.species, self.crown,
                               taken=self.taken())  # fmt: skip
        except ValueError as exc:
            message(str(exc).splitlines()[-1], error=True)
            return
        self.plant(f"Tree {tree['id']}", trees=[tree])


class PlantingTool(PolygonSketch, SiteTool):
    """Vectorworks' Landscape Area and hedge (Massing & Site › Model Site › Hedge, Lawn): a
    hedge sketched along its line point by point, Enter (or Finish) planting it, its width in
    the Options Bar; a lawn's outline sketched as a floor's, the first point again or Enter
    closing it. Esc drops the sketch."""

    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points, self.width = [], 700.0

    @property
    def value_label(self):
        return "Width" if self.kind == "hedge" else None

    value_name = "width"

    def drawing_changed(self):
        self.points = []
        super().drawing_changed()

    def prompt(self):
        name = self.kind.capitalize()
        if self.removing:
            message(f"{name}, Remove: click a tree, hedge or lawn to take it away.")
        elif not self.points:
            message(f"{name}: click its first point.")
        elif self.kind == "hedge":
            message("Hedge: click the next point; Enter finishes it.")
        else:
            message("Lawn: click the next point; the first point or Enter closes it.")

    def show(self, point=None):
        """The sketch so far, to `point`: a hedge's band, a lawn's outline."""
        from tetragon.landscape import band

        points = [*self.points, *([point] if point is not None else [])]
        if self.kind == "hedge" and len(points) >= 2 and math.dist(points[-2], points[-1]) > 1:
            outline = band(points, self.width / 2)
            self.draw([points, [*outline, outline[0]]])
        elif points:
            closing = [[points[-1], points[0]]] if self.kind == "lawn" and len(points) > 2 else []
            self.draw([points, *closing] if len(points) > 1 else cross(points[0]))

    def move(self, position):
        if self.removing:
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is not None:
            self.show(point)

    def click(self, position):
        if self.removing:
            self.remove_at(position)
            return
        if self.kind == "lawn":
            if self.sketch_click(position):
                self.enter()
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is not None and (not self.points or math.dist(point, self.points[-1]) > 1):
            self.points.append(point)
            self.prompt()

    def enter(self):
        from tetragon.landscape import placed_planting

        least = 2 if self.kind == "hedge" else 3
        if len(self.points) < least:
            message(f"A {self.kind} needs {least} points or more.", error=True)
            return
        try:
            record = placed_planting(self.session.project, self.kind, self.points, self.width,
                                     taken=self.taken())  # fmt: skip
        except ValueError as exc:
            message(str(exc).splitlines()[-1], error=True)
            return
        self.points = []
        self.draw([])
        self.plant(f"{self.kind.capitalize()} {record['id']}", plantings=[record])
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class RampTool(Tool):
    """Revit's Ramp by its runs (Architecture › Circulation › Ramp): click the middle of its
    foot, then each turn, then the middle of its head, and Enter (or Finish) to place it; each
    turn is a flat landing (placing.ramp_run). By Center-ends Arc (the Draw panel): click the
    arc's centre, the middle of its foot, then the middle of its head, which places it
    (placing.curved_ramp; the side the head is clicked on turns it). Width, Rise (to the level
    above, or a height) and Railings in the Options Bar. It places a sloped floor per flight
    (a warped one round an arc), its landings and a railing each side, and says where it is
    steeper than 1:12. Esc drops the run, then finishes."""

    draw_modes = ("line", "center_arc")
    draw_mode = "line"

    value_label, value_name = "Width", "width"
    check_label, check_name = "Railings", "railings"
    choice_label, choice_name = "Rise", "rise"
    # The Options Bar's combo keeps text data: "level" (to the level above) or millimetres.
    choices = [
        ("To level above", "level"),
        *((f"{r} mm", str(r)) for r in (150, 300, 450, 600, 900)),
    ]
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points = []
        self.width, self.railings, self.rise = placing.RAMP_WIDTH_MM, True, "level"

    @property
    def title(self):
        return "Create Ramp"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.draw_mode == "center_arc":
            step = ("its arc's centre", "the middle of its foot",
                    "the middle of its head")[min(len(self.points), 2)]  # fmt: skip
            message(f"Ramp, Center-ends Arc: click {step}. Esc to finish.")
        elif not self.points:
            message("Ramp: click the middle of its foot. Esc to finish.")
        else:
            message("Ramp: click a turn (a landing) or the middle of its head; Enter places it. "
                    "Esc drops it.")  # fmt: skip

    def drawing_changed(self):
        self.points = []
        super().drawing_changed()

    def made(self, points):
        rise = None if self.rise == "level" else float(self.rise)
        if self.draw_mode == "center_arc":
            centre, foot, head = points
            radius = math.dist(centre[:2], foot[:2])
            far = math.dist(centre[:2], head[:2]) or 1.0
            # The head on the arc, where its click points from the centre; the side of the
            # foot's radius it is on turns the ramp that way.
            end = (centre[0] + (head[0] - centre[0]) * radius / far,
                   centre[1] + (head[1] - centre[1]) * radius / far)  # fmt: skip
            clockwise = ((foot[0] - centre[0]) * (head[1] - centre[1])
                         - (foot[1] - centre[1]) * (head[0] - centre[0])) < 0  # fmt: skip
            return placing.curved_ramp(self.session.project, self.level, foot[:2], end,
                                       centre[:2], clockwise, self.width, rise,
                                       railings=self.railings)  # fmt: skip
        if len(points) == 2:
            return placing.ramp(self.session.project, self.level, points[0], points[1],
                                self.width, rise, railings=self.railings)  # fmt: skip
        return placing.ramp_run(self.session.project, self.level, points, self.width, rise,
                                railings=self.railings)  # fmt: skip

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points or (self.draw_mode == "center_arc" and len(self.points) == 1):
            if self.points:
                self.rubber_band(self.points[-1], point)
            else:
                self.draw(cross(point))
            return
        try:
            records, _ = self.made([*self.points, point])
        except ValueError:
            self.rubber_band(self.points[-1], point)
            return
        rings = [[*r["outline"], r["outline"][0]] for r in records if r["kind"] == "slab"]
        from tetragon.floor_slope import arrow

        sloped = next(r for r in records if r.get("slope") or r.get("vertex_offsets_mm"))
        label = arrow(sloped)[1]
        self.draw([*rings, [*self.points, point]], [(point, label)])

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if self.points and math.dist(point[:2], self.points[-1][:2]) < 1:
            return
        self.points.append(point)
        if self.draw_mode == "center_arc" and len(self.points) == 3:
            self.enter()  # its head clicked: the arc is placed
            return
        self.prompt()

    def enter(self):
        if self.draw_mode == "center_arc" and len(self.points) != 3:
            message("A curved ramp needs its centre, its foot and its head.", error=True)
            return
        if len(self.points) < 2:
            message("A ramp needs its foot and its head: click both, then Enter.", error=True)
            return
        try:
            records, notes = self.made(self.points)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        label = f"Ramp {records[0]['id'].split('_')[-1]}"
        note = (" " + notes[0] + ".") if notes else ""
        self.session.edit(records, (), label,
                          lambda ok, text: message(text + note if ok else text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class WallOpeningTool(Tool):
    """Revit's Wall Opening (Architecture › Opening › Wall): click a wall where the hole's one
    side is, then its other side along the same wall; the Options Bar's Height and Sill size
    it (placing.wall_cut). Esc to finish."""

    value_label, value_name = "Height", "height"
    choice_label, choice_name = "Sill", "sill"
    # The Options Bar's combo keeps text data: the sill in millimetres.
    choices = [(f"{s} mm", str(s)) for s in (0, 300, 600, 900, 1200)]

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.first = None  # (wall, point) of the first click
        self.height, self.sill = 2100.0, "0"

    @property
    def title(self):
        return "Wall Opening"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        side = "one side" if self.first is None else "its other side, along the same wall"
        message(f"Wall Opening: click {side}. Esc to finish.")

    def wall_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None, None
        walls = [e for e in self.known() if e["kind"] == "wall"]
        element, _ = placing.line_near(walls, point, self.tolerance(position) * 2, self.level)
        return element, point

    def move(self, position):
        wall, point = self.wall_at(position)
        if wall is None:
            self.draw([])
            return
        if self.first is None or self.first[0]["id"] != wall["id"]:
            self.draw(cross(point))
            return
        self.draw([[self.first[1], point]], [(point, f"{math.dist(self.first[1], point):.0f}")])

    def click(self, position):
        wall, point = self.wall_at(position)
        if wall is None:
            message("Click on a wall.", error=True)
            return
        if self.first is None or self.first[0]["id"] != wall["id"]:
            self.first = (wall, point)
            self.prompt()
            return
        try:
            record = placing.wall_cut(wall, self.first[1], point, float(self.sill), self.height)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.first = None
        self.draw([])
        name = wall.get("name") or wall["id"]
        self.session.edit([record], (), f"Wall Opening in {name}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.first is not None:
            self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class ExtrudedRoofTool(Tool):
    """Revit's Roof by Extrusion: click where the roof's run starts and ends, then a point to
    one side for its span (across the run, centred on it); the Options Bar's Shape (barrel,
    gable, shed) and Rise give its section, its eaves at the level's height. It is placed as a
    sweep in roofing material (placing.extruded_roof). Esc to finish."""

    value_label, value_name = "Rise", "rise"
    choice_label, choice_name = "Shape", "shape"
    choices = [("Barrel", "barrel"), ("Gable", "gable"), ("Shed", "shed")]

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points, self.rise, self.shape = [], 1500.0, "barrel"

    @property
    def title(self):
        return "Roof by Extrusion"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        step = ("where its run starts", "where its run ends",
                "to one side, for its span")[len(self.points)]  # fmt: skip
        message(f"Roof by Extrusion: click {step}. Esc to finish.")

    def made(self, point):
        (a, b), span = self.points, 2 * self.across(point)
        storey = next(s for s in self.session.project["storeys"] if s["id"] == self.level)
        line = placing.roof_line(self.shape, span, self.rise)
        return placing.extruded_roof(self.session.project, self.level, a, b, line,
                                     storey["height_mm"])  # fmt: skip

    def across(self, point):
        (ax, ay), (bx, by) = self.points
        run = math.dist((ax, ay), (bx, by)) or 1.0
        return abs((bx - ax) * (point[1] - ay) - (by - ay) * (point[0] - ax)) / run

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
        elif len(self.points) == 1:
            self.rubber_band(self.points[0], point)
        else:
            (ax, ay), (bx, by) = self.points
            run = math.dist((ax, ay), (bx, by)) or 1.0
            nx, ny = -(by - ay) / run, (bx - ax) / run
            h = self.across(point)
            ring = [(ax + nx * h, ay + ny * h), (bx + nx * h, by + ny * h),
                    (bx - nx * h, by - ny * h), (ax - nx * h, ay - ny * h)]  # fmt: skip
            self.draw([[*ring, ring[0]], [(ax, ay), (bx, by)]], [(point, f"span {2 * h:.0f}")])

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if len(self.points) < 2:
            self.points.append(point)
            self.prompt()
            return
        try:
            record = self.made(point)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.session.edit([record], (), f"Roof by Extrusion {record['id'].split('_')[-1]}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class ToposurfaceTool(Tool):
    """Revit's Toposurface (Massing & Site › Toposurface, Place Point): click each surveyed
    point at the Options Bar's Elevation (above the level), and Enter (or Finish) to make the
    surface from them, at least three (placing.toposurface). Esc drops the points, then
    finishes."""

    value_label, value_name = "Elevation", "point_height"
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        # Its points' height above the level (not Tool.elevation, the level's own height).
        self.points, self.point_height = [], 0.0

    @property
    def title(self):
        return "Edit Surface"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message(f"Toposurface: click a point at elevation {float(self.point_height or 0):g} "
                f"({len(self.points)} so far); Enter makes the surface. Esc drops them.")  # fmt: skip

    def move(self, position):
        point = self.snapped(position)
        if point is not None:
            marks = [line for p in self.points for line in cross(p[:2], 60)]
            self.draw([*marks, *cross(point)])

    def click(self, position):
        point = self.snapped(position)
        if point is None:
            return
        self.points.append((point[0], point[1], float(self.point_height or 0)))
        self.prompt()

    def enter(self):
        try:
            record = placing.toposurface(self.session.project, self.level, self.points)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.session.edit([record], (), "Toposurface", lambda ok, text: message(text, error=not ok))
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class ModelLineTool(Tool):
    """Revit's Model Line (LI): click point after point on the plan's level, Enter (or Finish)
    to make the line, its Line Style in the Options Bar (tetragon.model_lines). Esc drops the
    points, then finishes."""

    choice_label, choice_name = "Line Style", "line_style"
    choices = [("Thin Lines", "thin"), ("Medium Lines", "medium"), ("Wide Lines", "wide"),
               ("Dash", "dashed"), ("Hidden Lines", "hidden")]  # fmt: skip
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points, self.line_style = [], "thin"

    @property
    def title(self):
        return "Place Lines"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        step = "its first point" if not self.points else "the next point; Enter finishes it"
        message(f"Model Line: click {step}. Esc to finish.")

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if self.points:
            self.draw([[*self.points, point]])
        else:
            self.draw(cross(point))

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points or math.dist(point[:2], self.points[-1][:2]) > 1:
            self.points.append(point)
        self.prompt()

    def enter(self):
        from tetragon.model_lines import placed

        try:
            record = placed(self.session.project, self.level,
                            [(p[0], p[1], 0.0) for p in self.points], self.line_style)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.session.edit((), (), f"Model Line {record['id']}",
                          lambda ok, text: message(text, error=not ok), model_lines=[record])  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class ModelTextTool(Tool):
    """Revit's Model Text (Architecture › Model › Model Text): type the text, then click where
    its baseline starts (standing, facing down the plan: turn it with Rotate) or where it lies;
    the Options Bar's Height and Orientation size and stand it (placing.model_text). Esc to
    finish."""

    value_label, value_name = "Height", "height"
    choice_label, choice_name = "Orientation", "orientation"
    choices = [("Standing", "vertical"), ("Lying", "horizontal")]

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.height, self.orientation, self.text = 300.0, "vertical", None

    @property
    def title(self):
        return "Place Model Text"

    def types(self):
        return []

    def default_template(self):
        return None

    def ask(self):
        """The text to place, from a dialog; None when cancelled."""
        text, ok = QtGui.QInputDialog.getText(None, "Model Text", "Text:", text=self.text or "")
        return text.strip() if ok and text.strip() else None

    def prompt(self):
        message("Model Text: click where its baseline starts. Esc to finish.")

    def move(self, position):
        point = self.snapped(position)
        if point is not None:
            width = 0.6 * float(self.height or 300) * max(len(self.text or "Text"), 1)
            self.draw([*cross(point), [point, (point[0] + width, point[1])]])

    def click(self, position):
        point = self.snapped(position)
        if point is None:
            return
        text = self.ask()
        if text is None:
            return
        self.text = text
        try:
            record = placing.model_text(self.session.project, self.level, point, text,
                                        float(self.height or 300), orientation=self.orientation)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.draw([])
        self.session.edit([record], (), f"Model Text {text!r}",
                          lambda ok, done: message(done, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        self.finish()


class ScopeBoxTool(Tool):
    """Revit's Scope Box (View › Create › Scope Box): two opposite corners in a plan, then its
    name; views put on it in Properties (Scope Box) crop to it and follow it
    (tetragon.scope_boxes). Esc to finish."""

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.first = None

    @property
    def title(self):
        return "Scope Box"

    def types(self):
        return []

    def default_template(self):
        return None

    def ask(self):
        """The box's name, from a dialog; None when cancelled."""
        taken = {b["name"] for b in self.session.project.get("scope_boxes", [])}
        n = 1
        while f"Scope Box {n}" in taken:
            n += 1
        name, ok = QtGui.QInputDialog.getText(None, "Scope Box", "Name:", text=f"Scope Box {n}")
        return name.strip() if ok and name.strip() else None

    def prompt(self):
        corner = "its first corner" if self.first is None else "the opposite corner"
        message(f"Scope Box: click {corner}. Esc to finish.")

    def move(self, position):
        point = self.snapped(position, self.first)
        if point is None:
            return
        if self.first is None:
            self.draw(cross(point))
            return
        try:
            self.draw([placing.rectangle(self.first, point)])
        except ValueError:
            self.draw(cross(point))

    def click(self, position):
        from tetragon.scope_boxes import box_set

        point = self.snapped(position, self.first)
        if point is None:
            return
        if self.first is None:
            self.first = point
            self.prompt()
            return
        (x0, x1), (y0, y1) = sorted((self.first[0], point[0])), sorted((self.first[1], point[1]))
        name = self.ask()
        if name is None:
            return
        self.first = None
        self.draw([])
        try:
            _, views, box = box_set(self.session.project, {
                "name": name, "min_mm": [round(x0, 1), round(y0, 1)],
                "max_mm": [round(x1, 1), round(y1, 1)]})  # fmt: skip
        except ValueError as exc:
            message(str(exc).splitlines()[-1], error=True)
            self.prompt()
            return
        self.session.edit((), (), f"Scope Box {name}", lambda ok, text: message(text, error=not ok),
                          drawings=views, scope_boxes=[box])  # fmt: skip
        self.prompt()

    def escape(self):
        if self.first is not None:
            self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class PlaceGroupTool(Tool):
    """Revit's Place Model Group: the Options Bar's Group chooses the group and its Rotation
    turns it; each click places another instance with its origin there, copied from the
    group's first instance (tetragon.model_groups.placed). Its walls preview as lines. Esc to
    finish."""

    value_label, value_name = "Rotation", "rotation"
    choice_label, choice_name = "Group", "group"

    def __init__(self, session, view, kind):
        from tetragon import model_groups

        found = model_groups.groups(session.project["elements"])
        self.choices = [(g["name"], group_id) for group_id, g in found.items()]
        self.group = self.choices[0][1] if self.choices else None
        self.rotation = 0.0
        super().__init__(session, view, kind)

    @property
    def title(self):
        return "Place Model Group"

    def types(self):
        return []

    def default_template(self):
        return None

    def ready(self):
        if not self.choices:
            message("There are no model groups: select elements and Create Group first.",
                    error=True)  # fmt: skip
            return False
        return super().ready()

    def prompt(self):
        message("Place Model Group: click where its origin goes. Esc to finish.")

    def placed(self, point):
        from tetragon import model_groups

        return model_groups.placed(self.session.project["elements"], self.group, point,
                                   float(self.rotation or 0))  # fmt: skip

    def move(self, position):
        point = self.snapped(position)
        if point is None:
            return
        try:
            records = self.placed(point)
        except ValueError:
            self.draw(cross(point))
            return
        lines = [[r["start"], r["end"]] for r in records if r["kind"] == "wall"]
        lines += [[*r["outline"], r["outline"][0]] for r in records if r.get("outline")]
        self.draw([*cross(point), *[[tuple(p[:2]) for p in line] for line in lines]])

    def click(self, position):
        point = self.snapped(position)
        if point is None:
            return
        try:
            records = self.placed(point)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.draw([])
        instance = records[0]["group"]["instance"]
        self.session.edit(records, (), f"Place Model Group {instance}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        self.finish()


class RoofTool(Tool):
    """Revit's Roof by Footprint. With Pick Walls, as Revit starts it, click the walls around
    it in order and Enter: its footprint on their outer faces, every edge defining slope, the
    Options Bar's Overhang past them, and the walls attached to it (capped by it and raised to
    reach it, so gables and knee walls follow the slopes). Without, a rectangle: two corners
    along one edge, then its width, its eaves at the Options Bar's height. Rafter Cut shapes
    its eaves: Two Cut - Plumb (a 20 mm fascia and a level seat, the gutter hung on the
    fascia) or Plumb Cut."""

    choice_label, choice_name = "Rafter Cut", "rafter"
    choices = (("Two Cut - Plumb", "two_cut_plumb"), ("Plumb Cut", "plumb"))
    check_label, check_name = "Pick Walls", "pick_walls"
    draw_modes = ("rectangle", "pick_walls")
    sketch = True

    @property
    def draw_mode(self):
        return "pick_walls" if self.pick_walls else "rectangle"

    @draw_mode.setter
    def draw_mode(self, mode):
        self.pick_walls = mode == "pick_walls"

    def drawing_changed(self):
        self.check_set()

    def __init__(self, session, view, kind):
        self.rafter = "two_cut_plumb"
        self.pick_walls = True
        self.walls_picked = []
        super().__init__(session, view, kind)
        self.points = []
        storey = next(s for s in session.project["storeys"] if s["id"] == self.level)
        record = self.template_record()
        self.height = float((record or {}).get("eaves_mm") or storey["height_mm"])
        self.overhang = float((record or {}).get("overhang_mm") or 400)

    # The Options Bar's number: the overhang past picked walls, or a rectangle's eaves.
    @property
    def value_label(self):
        return "Overhang" if self.pick_walls else "Eaves"

    @property
    def value_name(self):
        return "overhang" if self.pick_walls else "height"

    def check_set(self):
        """Pick Walls was ticked or cleared: start the sketch again, the number relabelled."""
        self.points, self.walls_picked = [], []
        self.draw([])
        options_bar().show_for(self)
        ribbon_context(self)
        self.prompt()

    def prompt(self):
        if self.pick_walls:
            message(
                f"Roof: click the walls around it in order ({len(self.walls_picked)}); Enter "
                "finishes. Untick Pick Walls to draw a rectangle."
            )
            return
        steps = ("the first corner", "the other end of that edge", "the width")
        message(f"Roof: click {steps[len(self.points)]}. Esc to start again.")

    def enter(self):
        if not self.pick_walls:
            return
        try:
            record, walls = placing.roof_by_walls(
                self.known(),
                self.walls_picked,
                self.level,
                self.template_record(),
                self.overhang,
                self.rafter,
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.walls_picked = []
        self.draw([])
        count = len(walls)
        self.session.edit(
            [record, *walls],
            (),
            f"Roof {record['id']}",
            lambda ok, text: message(
                f"Roof {record['id']} placed; its {count} walls are attached to it."
                if ok
                else text,
                error=not ok,
            ),
        )
        self.prompt()

    def corners(self, third):
        record = placing.roof(self.known(), *self.points, third, self.level)
        a = math.radians(record["rotation_deg"])
        ux, uy, (x0, y0) = math.cos(a), math.sin(a), record["origin"]
        length, width = record["length_mm"], record["width_mm"]
        return [
            (x0, y0),
            (x0 + ux * length, y0 + uy * length),
            (x0 + ux * length - uy * width, y0 + uy * length + ux * width),
            (x0 - uy * width, y0 + ux * width),
            (x0, y0),
        ]

    def move(self, position):
        if self.pick_walls:
            wall, _ = OpeningTool.host_at(self, position)
            lines = [[w["start"], w["end"]] for w in self.walls_picked]
            self.draw(lines + ([[wall["start"], wall["end"]]] if wall else []))
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
        elif len(self.points) == 1:
            self.rubber_band(self.points[0], point)
        else:
            try:
                self.draw([self.corners(point)])
            except ValueError:
                self.draw([self.points])

    def click(self, position):
        if self.pick_walls:
            # The wall itself, even where a door or window in it is nearer the cursor.
            wall, _ = OpeningTool.host_at(self, position)
            if wall is None:
                message("Click on a wall.", error=True)
                return
            if wall["id"] not in {w["id"] for w in self.walls_picked}:
                self.walls_picked.append(wall)
            self.move(position)
            self.prompt()
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if len(self.points) < 2:
            self.points.append(point)
            self.prompt()
            return
        try:
            record = placing.roof(
                self.known(),
                *self.points,
                point,
                self.level,
                self.template_record(),
                self.height,
                self.rafter,
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.save(record, f"Roof {record['id']}")
        self.prompt()

    def escape(self):
        if self.points or self.walls_picked:
            self.points, self.walls_picked = [], []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class DormerTool(Tool):
    """Revit's Dormer: point at a roof slope and click where the dormer's front goes; it opens
    the roof itself. The Options Bar takes its type, width, roof and whether it has a window
    (centred in its front). A dormer that would not stand on one slope is refused with the
    build's reason."""

    value_label, value_name = "Width", "width"
    choice_label, choice_name = "Roof", "roof_type"
    check_label, check_name = "Window", "window"
    choices = (("Gable", "gable"), ("Hip", "hip"), ("Shed", "shed"), ("Flat", "flat"))

    @property
    def template(self):
        return self._template

    @template.setter
    def template(self, value):
        """The Type Selector's choice brings its width, roof and window to the Options Bar."""
        self._template = value
        record = self.template_record() or placing.DEFAULT_TYPES["dormer"]
        self.width = float(record["width_mm"])
        self.roof_type = record["roof_type"]
        self.window = self.template_record() is None or record.get("window") is not None
        bar = _state.get("bar")
        if bar is not None and bar.tool is self:
            bar.show_for(self)

    def prompt(self):
        message("Dormer: click on a roof slope where its front goes. Esc to finish.")

    def host_at(self, position):
        """(the roof under the cursor, the picked point on it), or (None, None): a roof of the
        tool's level first. A plan cuts its roofs away above its cut, as it cuts Defines Slope's,
        so there the roof is the level's whose footprint holds the plan point, the point's
        height unknown (None)."""
        roofs = [(e, p) for e, _, p in hits(self, position) if e["kind"] == "roof"]
        for element, point in roofs:
            if element["storey"] == self.level:
                return element, point
        if roofs:
            return roofs[0]
        point = self.plan_point(position)
        if point is None:
            return None, None
        for roof in self.known():
            if roof["kind"] == "roof" and roof["storey"] == self.level:
                try:
                    placing.dormer(self.known(), roof, point)
                except ValueError:
                    continue
                return roof, (*point, None)
        return None, None

    def record(self, position):
        roof, point = self.host_at(position)
        if roof is None:
            return None, None, None
        record = placing.dormer(
            self.known(), roof, point[:2], self.template_record(), self.width, self.roof_type,
            self.window,
        )  # fmt: skip
        return record, roof, point

    def move(self, position):
        try:
            record, roof, point = self.record(position)
        except ValueError as exc:
            message(str(exc), error=True)
            self.draw([])
            return
        if record is None:
            self.draw([])
            return
        from tetragon.dormers import host_pitch_deg

        back_left, front_left, front_right, back_right = placing.dormer_outline(record, roof)
        outline = [back_left, front_left, front_right, back_right]
        plan = point[2] is None or abs(self.view.getViewDirection()[2]) > 0.99
        z = None if point[2] is None else point[2] + 20  # just above the slope
        if not plan:  # up the slope with it
            up = z + math.dist(back_left, front_left) * math.tan(
                math.radians(host_pitch_deg(roof) or 45)
            )
            outline = [(*back_left, up), (*front_left, z), (*front_right, z), (*back_right, up)]
        middle = midpoint(front_left, front_right)
        offset, setback = record["offset_mm"], record["setback_mm"]
        label = f"{offset:.0f} along edge {record['edge']}, {setback:.0f} in"
        self.draw([outline], [(middle, label)], None if plan else z)

    def click(self, position):
        try:
            record, roof, _ = self.record(position)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        if record is None:
            message("Click on a roof slope to place the dormer.", error=True)
            return
        # The build's own check, before the record is saved: on one slope, nothing crossed.
        from tetragon.freecad_native import dormer_geometry

        storey = next(s for s in self.session.project["storeys"] if s["id"] == roof["storey"])
        try:
            dormer_geometry(record, roof, storey["elevation_mm"])
        except ValueError as exc:
            message(str(exc), error=True)
            return
        except Exception as exc:  # an OCC failure on odd input: say so, place nothing
            message(f"The dormer could not be built there: {exc}", error=True)
            return
        self.save(record, f"Dormer {record['id']}")


class SelectionTool(Tool):
    """A Modify tool on the selection (Move, Copy, Rotate, Mirror)."""

    verb = "modify"

    def __init__(self, session, view, kind):
        import tetragon_live

        selected = tetragon_live.FreeCADView().selected_ids(session.doc_name)
        known = {e["id"] for e in session.project["elements"]}
        self.ids = [i for i in selected if i in known]
        self.points = []
        super().__init__(session, view, kind)

    def ready(self):
        if not self.ids:
            message(f"Select the elements to {self.verb} first.", error=True)
            return False
        if self.kind in ("move", "rotate"):  # Revit's Pin: they stay where they are
            return not self.pinned(removed=self.ids)
        return True

    def types(self):
        return []

    def default_template(self):
        return None

    def count(self):
        n = len(self.ids)
        return f"{n} element{'s' if n != 1 else ''}"

    def commit(self, records, label):
        if self.pinned(records):
            return
        self.session.edit(records, (), label, lambda ok, text: message(text, error=not ok))
        self.finish()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class MoveTool(SelectionTool):
    """Revit's Move (MV) and Copy (CO) on the selection: click the start point, then the end.
    Doors and windows slide along their walls. Copy's Multiple, as Revit's, keeps the start
    point: each click places another copy, until Esc."""

    def __init__(self, session, view, kind):
        self.base = None
        self.verb = kind
        self.disjoin = False
        self.multiple = False
        if kind == "move":  # Revit's Move keeps joined walls joined unless Disjoin is ticked
            self.check_label, self.check_name = "Disjoin", "disjoin"
        else:
            self.check_label, self.check_name = "Multiple", "multiple"
        super().__init__(session, view, kind)

    def prompt(self):
        verb = "Move" if self.kind == "move" else "Copy"
        count = len(self.ids)
        step = "the start point" if self.base is None else "the end point"
        more = "; Esc to finish" if self.kind == "copy" and self.multiple and self.base else ""
        message(f"{verb} {count} element{'s' if count != 1 else ''}: click {step}{more}.")

    def move(self, position):
        point = self.snapped(position, self.base)
        if point is None:
            return
        if self.base is None:
            self.draw(cross(point))
        else:
            self.rubber_band(self.base, point)

    def click(self, position):
        point = self.snapped(position, self.base)
        if point is not None:
            self.place(point)

    def anchor(self):
        return self.base

    def place(self, point):
        if self.base is None:
            self.base = point
            self.prompt()
            return
        dx, dy = point[0] - self.base[0], point[1] - self.base[1]
        if self.kind == "move":
            elements = self.session.project["elements"]
            records = placing.moved_all(elements, self.ids, dx, dy)
            if not self.disjoin:
                try:
                    records = placing.with_joins(elements, records)
                except ValueError as exc:
                    message(f"{exc}: tick Disjoin to move it alone.", error=True)
                    return
        else:
            records = placing.copied(self.known(), self.ids, dx, dy)
        if self.pinned(records):
            return
        verb = "Moved" if self.kind == "move" else "Copied"
        count = len(self.ids)
        label = f"{verb} {count} element{'s' if count != 1 else ''}"
        if self.kind == "copy" and self.multiple:  # the start stays for the next copy
            self.save_all(records, label)
            self.prompt()
            return
        self.session.edit(records, (), label, lambda ok, text: message(text, error=not ok))
        self.finish()


class ViewPlane:
    """A tool's picks in its view's own plane, for a tool with the view's drawing: a plan's at
    its level, as Tool picks them; a section's or elevation's where the pick ray meets its
    plane at its position, in its frame (x across, y up: tetragon.detailing.view_frame),
    snapped to its levels and grids, as Revit annotates a section."""

    def section(self):
        """The view's drawing when it is a section or an elevation, else None (a plan)."""
        drawing = self.drawing()
        return drawing if drawing is not None and view_tools.in_section(drawing) else None

    def depth(self):
        """Where the view's annotations lie along it: a section's or elevation's position; a
        plan's at 0, as they always have."""
        section = self.section()
        return float(section.get("position_mm", 0)) if section is not None else 0.0

    def snapped(self, position, start=None):
        section = self.section()
        if section is None:
            return super().snapped(position, start)
        x, y = position
        point = view_tools.view_point(
            section, tuple(self.view.getPoint(x, y)), tuple(self.view.getViewDirection())
        )
        if point is None:
            return None
        tolerance = self.tolerance(position)
        point, self.snapped_to = view_tools.section_snap(
            point, section, self.session.project, tolerance, start
        )
        self.mark = (point, self.snapped_to, tolerance / 2)
        self.cursor = point
        return point

    def preview_point(self, p, z, label=False):
        section = self.section()
        if section is None or len(p) > 2:
            return super().preview_point(p, z, label)
        from tetragon.detailing import view_frame

        model = view_frame(section)[1](p, self.depth())
        look = tuple(self.view.getViewDirection())
        return tuple(m - 5 * d for m, d in zip(model, look, strict=True))  # toward the viewer


class RevolveTool(ViewPlane, Tool):
    """Revit's Model In-Place, a Revolve (Create › Revolve). In plan: click its axis, then its
    radius, and the Options Bar's Profile (a dome, a cone or a cylinder) turns a full turn
    about the axis up to the Options Bar's Height (placing.revolve_profile,
    in_place_revolution): a cupola, a finial's cone, a round column base. In a section or
    elevation, as Revit sketches one on a work plane: click its axis, then its profile's
    corners on one side of it, and Enter turns that profile about the axis
    (placing.section_revolve). Esc to start over."""

    value_label, value_name = "Height", "height_mm"
    choice_label, choice_name = "Profile", "profile"
    choices = [("Dome", "dome"), ("Cone", "cone"), ("Cylinder", "cylinder")]
    title = "Revolve"

    def __init__(self, session, view, kind):
        import tetragon_views

        self.record = tetragon_views.active_record()
        super().__init__(session, view, kind)
        self.axis, self.height_mm, self.profile, self.points = None, 2000.0, "dome", []

    def drawing(self):
        drawing_id = (self.record or {}).get("spec", {}).get("drawing")
        return next((d for d in self.session.project["drawings"] if d["id"] == drawing_id), None)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.section() is not None:
            message("Revolve: click its axis." if self.axis is None else
                    "Revolve: click its profile's corners on one side of the axis; Enter turns "
                    "it.")  # fmt: skip
            return
        message("Revolve: click its axis." if self.axis is None else
                "Revolve: click its radius.")  # fmt: skip

    def move(self, position):
        point = self.snapped(position, self.axis)
        if point is None:
            return
        if self.section() is not None:  # the axis line, the profile so far
            if self.axis is None:
                self.draw([[(point[0], point[1] - 3000), (point[0], point[1] + 3000)]])
                return
            axis = [(self.axis[0], self.axis[1] - 3000), (self.axis[0], self.axis[1] + 9000)]
            self.draw([axis, [*self.points, point[:2]]])
            return
        if self.axis is None:
            self.draw(cross(point))
            return
        r = math.dist(self.axis[:2], point[:2])
        ring = [(self.axis[0] + r * math.cos(t / 24 * 2 * math.pi),
                 self.axis[1] + r * math.sin(t / 24 * 2 * math.pi)) for t in range(25)]  # fmt: skip
        self.draw([ring, [self.axis, point]], [(point, f"{r:.0f}")])

    def click(self, position):
        point = self.snapped(position, self.axis)
        if point is None:
            return
        if self.axis is None:
            self.axis = point
            self.prompt()
            return
        if self.section() is not None:
            self.points.append(tuple(point[:2]))
            return
        try:
            profile = placing.revolve_profile(self.profile, math.dist(self.axis[:2], point[:2]),
                                              float(self.height_mm or 0))  # fmt: skip
            record = placing.in_place_revolution(self.session.project, self.level,
                                                 self.axis[:2], profile)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.axis = None
        self.draw([])
        self.session.edit([record], (), f"Revolve {record['id']}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def enter(self):
        """In a section or elevation: the profile sketched turned about its axis."""
        if self.section() is None or self.axis is None:
            return
        try:
            axis, profile = placing.section_revolve(self.section(), self.elevation(),
                                                    self.axis[0], self.points)  # fmt: skip
            record = placing.in_place_revolution(self.session.project, self.level, axis,
                                                 profile)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.axis, self.points = None, []
        self.draw([])
        self.session.edit([record], (), f"Revolve {record['id']}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.axis is not None or self.points:
            self.axis, self.points = None, []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class CalloutTool(ViewPlane, Tool):
    """Revit's Callout (View › Create › Callout, Rectangle): in a floor plan, section or
    elevation opened from the project browser, click one corner of the region, then the
    opposite one; a callout view of it is saved (placing.callout), closer, and the view marks
    it. Esc drops the first corner, or ends the tool."""

    def __init__(self, session, view, kind):
        import tetragon_views

        self.record = tetragon_views.active_record()
        self.first = None
        super().__init__(session, view, kind)

    def drawing(self):
        drawing_id = (self.record or {}).get("spec", {}).get("drawing")
        return next((d for d in self.session.project["drawings"] if d["id"] == drawing_id), None)

    def ready(self):
        drawing = self.drawing()
        if drawing is None or drawing["kind"] not in ("plan", "section", "elevation"):
            message("Make a callout in a floor plan, section or elevation opened from the "
                    "project browser.", error=True)  # fmt: skip
            return False
        return True

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.first is None:
            message("Callout: click one corner of its region. Esc to finish.")
        else:
            message("Callout: click the opposite corner. Esc to start again.")

    @staticmethod
    def rectangle(a, b):
        return [[a, (b[0], a[1]), b, (a[0], b[1]), a]]

    def move(self, position):
        point = self.snapped(position, self.first)
        if point is None:
            return
        self.draw(self.rectangle(self.first, point) if self.first else cross(point, 80))

    def click(self, position):
        point = self.snapped(position, self.first)
        if point is None:
            return
        if self.first is None:
            self.first = point
            self.prompt()
            return
        try:
            record = placing.callout(self.session.project, self.drawing()["id"], self.first, point)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.first = None
        self.draw([])

        def done(ok, text):
            message(text if not ok else f"{record['title']} made, 1 : {record['scale']}.",
                    error=not ok)  # fmt: skip

        self.session.edit((), (), record["title"], done, drawings=[record])
        self.prompt()

    def escape(self):
        if self.first is not None:
            self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class DatumMoveTool(ViewPlane, Tool):
    """Revit's Move (MV) and Copy (CO) on a grid line, a room separation line, a room or an
    annotation selected in a plan: click the start point, then the end. A room moves by its tag
    (its outline is where its walls are) and isn't copied; a copied grid is named on from the
    last grid; an annotation moves, or is copied, in its view."""

    def __init__(self, session, view, kind, datum):
        import tetragon_views

        self.datum_kind, self.datum_id = datum
        self.view_record = tetragon_views.active_record()
        self.base = None
        super().__init__(session, view, kind)

    def drawing(self):
        drawing_id = (self.view_record or {}).get("spec", {}).get("drawing")
        return next((d for d in self.session.project["drawings"] if d["id"] == drawing_id), None)

    def record(self):
        if self.datum_kind == "annotation":
            rows = (self.drawing() or {}).get("annotations", [])
        else:
            rows = self.session.project.get(view_tools.DATUM_FIELDS[self.datum_kind], [])
        return next((r for r in rows if r["id"] == self.datum_id), None)

    def ready(self):
        if self.record() is None:
            message("It is gone already.", error=True)
            return False
        if self.kind == "copy" and self.datum_kind == "room":
            message("Place another room with Room (RM): a room is where its walls are.", error=True)
            return False
        return True

    def types(self):
        return []

    def default_template(self):
        return None

    def verb(self):
        return "Move" if self.kind == "move" else "Copy"

    def name(self):
        if self.datum_kind == "annotation":
            return view_tools.ANNOTATION_NAMES[self.record()["kind"]]
        return view_tools.datum_name(self.datum_kind, self.record())

    def prompt(self):
        step = "the start point" if self.base is None else "the end point"
        message(f"{self.verb()} {self.name()}: click {step}.")

    def moved(self, point):
        dx, dy = point[0] - self.base[0], point[1] - self.base[1]
        if self.datum_kind == "annotation":
            return view_tools.annotation_moved(self.record(), dx, dy, self.drawing())
        return view_tools.datum_moved(self.datum_kind, self.record(), dx, dy)

    def move(self, position):
        point = self.snapped(position, self.base)
        if point is None:
            return
        if self.base is None:
            self.draw(cross(point))
            return
        if self.datum_kind == "annotation":
            from tetragon.detail_components import family_map

            lines = view_tools.annotation_lines(self.moved(point), self.drawing(),
                                                family_map(self.session.project))  # fmt: skip
            self.rubber_band(self.base, point, lines)
            return
        lines = view_tools.datum_lines(self.datum_kind, self.moved(point))
        if self.datum_kind == "room":  # the tag, not the room, moves
            lines = cross(tuple(self.moved(point)["label_position"]))
        self.rubber_band(self.base, point, lines)

    def click(self, position):
        point = self.snapped(position, self.base)
        if point is not None:
            self.place(point)

    def anchor(self):
        return self.base

    def place(self, point):
        if self.base is None:
            self.base = point
            self.prompt()
            return
        name = self.name()
        if self.datum_kind == "annotation":
            dx, dy = point[0] - self.base[0], point[1] - self.base[1]
            drawing = self.drawing()
            if self.kind == "copy":
                record = view_tools.annotation_copied(drawing, self.record(), dx, dy)
            else:
                record = self.moved(point)
            result = f"{name} {'copied' if self.kind == 'copy' else 'moved'}."
            self.session.edit(
                (),
                (),
                f"{self.verb()} {name} in {drawing['title']}",
                lambda ok, text: message(text if not ok else result, error=not ok),
                drawings=[view_tools.with_annotation(drawing, record)],
            )
            self.finish()
            return
        field = view_tools.DATUM_FIELDS[self.datum_kind]
        if self.kind == "copy":
            dx, dy = point[0] - self.base[0], point[1] - self.base[1]
            record = view_tools.datum_copied(
                self.session.project, self.datum_kind, self.record(), dx, dy
            )
            result = f"{name} copied: {view_tools.datum_name(self.datum_kind, record)}."
        else:
            record, result = self.moved(point), f"{name} moved."

        def done(ok, text):
            message(text if not ok else result, error=not ok)

        self.session.edit((), (), f"{self.verb()} {name}", done, **{field: [record]})
        self.finish()


class AnnotationTool(ViewPlane, Tool):
    """Revit's Aligned Dimension (DI) and Text (TX), saved with the view's drawing: a
    dimension by two points, then a string as each click after adds a reference to it (Esc
    ends the string), a note by one point and its text. The dimension's Options Bar Pick at
    Entire Walls dimensions a whole wall instead: click it, then where its string goes, and
    one string runs along it through its ends, openings and the walls it meets
    (placing.wall_dimension_string), following them as they move."""

    choice_name = "pick"
    choices = [("Individual References", "references"), ("Entire Walls", "walls")]

    @property
    def choice_label(self):
        return "Pick" if self.kind == "dimension" else None

    def __init__(self, session, view, kind):
        import tetragon_views

        self.record = tetragon_views.active_record()
        self.points = []
        self.pick, self.wall = "references", None  # Entire Walls: the wall picked
        # The string being drawn: the drawing as last sent with it (the next reference adds to
        # that, whether or not its save is done) and its id.
        self.string = None
        super().__init__(session, view, kind)

    def drawing(self):
        drawing_id = (self.record or {}).get("spec", {}).get("drawing")
        return next((d for d in self.session.project["drawings"] if d["id"] == drawing_id), None)

    def ready(self):
        drawing = self.drawing()
        if drawing is None:
            message("Annotate in a view opened from the project browser.", error=True)
            return False
        reason = placing.annotatable(drawing)
        if reason:
            message(reason, error=True)
            return False
        if self.section() is not None and self.kind not in SECTION_TOOLS:
            names = (
                "Aligned Dimension, Text, Detail Line, Region, Revision Cloud and Detail Component"
            )
            message(f"{self.name()} works in floor plans. In a section or elevation: {names}.",
                    error=True)  # fmt: skip
            return False
        return True

    def name(self):
        return {"tag": "Tag by Category", "spot_elevation": "Spot Elevation",
                "angular_dimension": "Angular Dimension"}.get(self.kind, "This tool")  # fmt: skip

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.kind == "tag":
            message("Tag by Category: click an element to tag it. Esc to finish.")
        elif self.kind == "dimension" and self.pick == "walls":
            message("Aligned Dimension, Entire Walls: click where the string goes."
                    if self.wall else "Aligned Dimension, Entire Walls: click a wall.")  # fmt: skip
        elif self.string is not None:
            message("Aligned Dimension: click the next reference to add it to the string. "
                    "Esc to end the string.")  # fmt: skip
        else:
            step = "the first point" if not self.points else "the second point"
            message(f"Aligned Dimension: click {step}. Esc to finish.")

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if self.points:
            self.rubber_band(self.points[-1], point)
        else:
            self.draw(cross(point, 80))

    def entire_wall(self, position):
        """Entire Walls: the first click picks a wall, the second places its string there."""
        if self.wall is None:
            element = element_at(self, position)
            if element is None or element["kind"] != "wall":
                message("Click a wall to dimension it.", error=True)
                return
            self.wall = element
            self.prompt()
            return
        point = self.plan_point(position)
        if point is None:
            return
        wall, self.wall = self.wall, None
        (x0, y0), (x1, y1) = wall["start"][:2], wall["end"][:2]
        length = math.dist((x0, y0), (x1, y1))
        # Past which face, how far: the click's distance from the centre line, to its right
        # (Tetragon's exterior) positive.
        right = ((point[0] - x0) * (y1 - y0) - (point[1] - y0) * (x1 - x0)) / length
        offset = (abs(right) - wall["thickness_mm"] / 2) * (1 if right >= 0 else -1)
        if abs(right) <= wall["thickness_mm"] / 2:
            message("Click outside the wall, where its string goes.", error=True)
            self.prompt()
            return
        try:
            annotation = placing.wall_dimension_string(self.session.project["elements"],
                                                       self.drawing(), wall,
                                                       offset_mm=offset)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        drawing = self.drawing()
        drawing = {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}
        self.session.edit(
            (),
            (),
            f"Dimension on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.prompt()

    def click(self, position):
        if self.kind == "dimension" and self.pick == "walls":
            self.entire_wall(position)
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        try:
            if self.kind == "tag":
                element = element_at(self, position)
                if element is None:
                    message("Click on a Tetragon element to tag it.", error=True)
                    return
                at = None if element["kind"] in ("window", "door") else point  # clear of it
                drawing = placing.tag(self.drawing(), self.session.project["elements"],
                                      element["id"], at, self.depth())  # fmt: skip
            elif not self.points:
                self.points = [point]
                self.prompt()
                return
            elif self.string is None:
                drawing = placing.dimension(self.drawing(), self.points[0], point, self.depth())
                self.string = (drawing, drawing["annotations"][-1]["id"])
                self.points.append(point)
            else:  # the next reference of the string
                at = placing.in_view(self.string[0], point, self.depth())
                drawing = placing.dimension_added(*self.string, at)
                self.string = (drawing, self.string[1])
                self.points.append(point)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.draw([])
        noun = "Tag" if self.kind == "tag" else "Dimension"

        def done(ok, text):
            message(text, error=not ok)
            if not ok and self.string is not None:  # what follows would build on it
                self.string, self.points = None, []
                self.prompt()

        self.session.edit((), (), f"{noun} on {drawing['title']}", done, drawings=[drawing])
        self.prompt()

    def escape(self):
        if self.points or self.wall is not None:
            self.points, self.string, self.wall = [], None, None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class AngularTool(AnnotationTool):
    """Revit's Angular Dimension (Annotate › Dimension), saved with the view's drawing: click a
    line (a wall's face, a door's or window's jamb or a grid), then a second line, then where
    the arc goes; the side of the vertex the cursor is on picks which of the four angles the
    lines make it dimensions, as the preview shows (placing.angular_dimension). The tool stays
    on for the next one until Esc."""

    def __init__(self, session, view, kind):
        self.lines = []  # the lines picked so far: (line, the point clicked on it)
        super().__init__(session, view, kind)

    def prompt(self):
        if not self.lines:
            message("Angular Dimension: click the first line (a wall's face, a door's or "
                    "window's edge or a grid). Esc to finish.")  # fmt: skip
        elif len(self.lines) == 1:
            message("Angular Dimension: click the second line. Esc to start again.")
        else:
            message("Angular Dimension: click where the arc goes; the side you click picks "
                    "the angle. Esc to start again.")  # fmt: skip

    def line_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None, None
        _, line = placing.line_near(
            self.session.project["elements"],
            point,
            self.tolerance(position),
            self.level,
            "faces",
            self.session.project.get("grids", []),
        )
        return line, point

    def placed(self, point):
        """The drawing with the angular dimension the arc at `point` makes, or ValueError."""
        return placing.angular_dimension(self.drawing(), *self.lines, point)

    def move(self, position):
        from tetragon.detailing import angular

        picked = [list(line) for line, _ in self.lines]
        if len(self.lines) < 2:
            line, _ = self.line_at(position)
            self.draw(picked + ([list(line)] if line is not None else []))
            return
        point = self.plan_point(position)
        if point is None:
            return
        try:
            drawing = self.placed(point)
        except ValueError:
            self.draw(picked)
            return
        scale = drawing.get("scale", 100)
        drawn = angular(drawing["annotations"][-1]["points"], scale)
        lines = [drawn["arc"], *drawn["witnesses"], *drawn["ticks"]]
        self.draw(picked + lines, [(drawn["label"][:2], drawn["text"])])

    def click(self, position):
        if len(self.lines) < 2:
            line, point = self.line_at(position)
            if line is None:
                message("Click on a wall's face, a door's or window's edge or a grid.", error=True)
                return
            if self.lines and placing.parallel(self.lines[0][0], line):
                message("That line is parallel to the first: click one at an angle to it.",
                        error=True)  # fmt: skip
                return
            self.lines.append((line, point))
            self.draw([list(picked) for picked, _ in self.lines])
            self.prompt()
            return
        point = self.plan_point(position)
        if point is None:
            return
        try:
            drawing = self.placed(point)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.lines = []
        self.draw([])
        self.session.edit(
            (),
            (),
            f"Angular Dimension on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.prompt()

    def escape(self):
        if self.lines:
            self.lines = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class TextTool(AnnotationTool):
    """Revit's Text (TX), saved with the view's drawing. Its type (size, bold, background) is
    chosen in the Type Selector and its Leader in the Options Bar: with none, a click places the
    text; with one segment, click what it points to, then where the text goes; with two, the
    leader's end, its elbow, then the text. The text, of as many lines as it needs, is typed in
    a box; double-click a placed note to edit it."""

    choice_label, choice_name = "Leader", "segments"

    def __init__(self, session, view, kind):
        self.segments = 0
        self.choices = [("No Leader", 0), ("One Segment", 1), ("Two Segments", 2)]
        self.type_selector = True
        super().__init__(session, view, kind)

    def types(self):
        from tetragon.detailing import TEXT_TYPES

        used = [
            (a.get("font_mm"), a.get("bold", False), a.get("background", "transparent"))
            for a in (self.drawing() or {}).get("annotations", [])
            if a["kind"] == "note"
        ]
        return [(name, name, used.count((size, bold, back)))
                for name, size, bold, back in TEXT_TYPES]  # fmt: skip

    def default_template(self):
        types = [t for t in self.types() if t[2]]
        return max(types, key=lambda t: t[2])[1] if types else "3 mm"

    def prompt(self):
        if len(self.points) < self.segments:
            step = "the leader's end" if not self.points else "the leader's elbow"
            message(f"Text: click {step}. Esc to finish.")
        else:
            message("Text: click where the text goes. Esc to finish.")

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        self.draw([self.points + [point]] if self.points else cross(point, 80))

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if len(self.points) < self.segments:
            self.points.append(point)
            self.prompt()
            return
        text, ok = QtGui.QInputDialog.getMultiLineText(None, "Text", "Text:")
        leader, self.points = self.points[::-1], []  # from the text out to what it notes
        self.draw([])
        if not ok:
            self.prompt()
            return
        try:
            drawing = placing.note(
                self.drawing(), point, text, self.depth(), text_type=self.template,
                leader=leader,
            )  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.session.edit(
            (),
            (),
            f"Text on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.prompt()


class SpotElevationTool(AnnotationTool):
    """Revit's Spot Elevation (EL), saved with the view's drawing: click a floor, roof or other
    element in a plan, and its height there is marked, in metres, as its sheet prints it."""

    def prompt(self):
        message("Spot Elevation: click a floor, roof or other element. Esc to finish.")

    def move(self, position):
        point = self.plan_point(position)
        if point is not None:
            self.draw(cross(point, 80))

    def click(self, position):
        element, point = pick_at(self, position)
        if element is None:
            message("Click on a Tetragon element: its height is marked there.", error=True)
            return
        drawing = placing.spot_elevation(self.drawing(), point)
        self.session.edit(
            (),
            (),
            f"Spot Elevation on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )

    def escape(self):
        self.finish()


class DetailLineTool(AnnotationTool):
    """Revit's Detail Line (DL), saved with the view's drawing: its Line Style chosen in the
    Type Selector, Line or Rectangle in the Options Bar's Draw. A line is two clicks; with
    Chain, as Revit starts it, the next runs on from its end until Esc. A rectangle is two
    opposite corners."""

    choice_label, choice_name = "Draw", "shape"
    check_label, check_name = "Chain", "chain"
    draw_modes = ("line", "rectangle")

    @property
    def draw_mode(self):
        return self.shape

    @draw_mode.setter
    def draw_mode(self, mode):
        self.shape = mode
        self.points = []

    def __init__(self, session, view, kind):
        self.shape, self.chain = "line", True
        self.choices = [("Line", "line"), ("Rectangle", "rectangle")]
        self.type_selector = True
        self.added = []  # lines saved but maybe not yet in the session's project
        super().__init__(session, view, kind)

    def drawing(self):
        """The view's drawing with this tool's lines a queued edit has yet to save: each edit
        saves the whole drawing, so a quick second line must keep the first."""
        drawing = super().drawing()
        if drawing is None:
            return None
        have = {a["id"] for a in drawing.get("annotations", [])}
        self.added = [a for a in self.added if a["id"] not in have]
        return {**drawing, "annotations": [*drawing.get("annotations", []), *self.added]}

    def types(self):
        from tetragon.detailing import LINE_STYLES

        used = [
            a.get("line_style", "thin")
            for a in (super().drawing() or {}).get("annotations", [])
            if a["kind"] == "detail_line"
        ]
        return [(name, key, used.count(key)) for key, (name, *_) in LINE_STYLES.items()
                if key != "invisible"]  # fmt: skip

    def default_template(self):
        types = [t for t in self.types() if t[2]]
        return max(types, key=lambda t: t[2])[1] if types else "thin"

    def prompt(self):
        if self.shape == "rectangle":
            step = "its first corner" if not self.points else "the opposite corner"
            message(f"Detail Line, Rectangle: click {step}. Esc to finish.")
        else:
            step = "the start point" if not self.points else "the end point"
            message(f"Detail Line: click {step}. Esc to finish.")

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
        elif self.shape == "rectangle":
            try:
                self.draw([placing.rectangle(self.points[0], point)])
            except ValueError:
                self.draw([[self.points[0], point]])
        else:
            self.rubber_band(self.points[0], point)

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.points = [point]
            self.prompt()
            return
        try:
            path = (
                placing.rectangle(self.points[0], point)
                if self.shape == "rectangle"
                else [self.points[0], point]
            )
            drawing = placing.detail_line(
                self.drawing(), path, self.template or "thin", self.depth()
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.added.append(drawing["annotations"][-1])
        self.points = [point] if self.chain and self.shape == "line" else []
        self.draw([])
        self.session.edit(
            (),
            (),
            f"Detail Line on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.prompt()


class DetailComponentTool(AnnotationTool):
    """Revit's Detail Component (CM) and Repeating Detail Component, saved with the view's
    drawing: the component chosen in the Type Selector (a timber or steel section, a brick, a
    block, batt insulation, a gutter; tetragon.detail_components). A detail component is one
    click, turned by the Options Bar's Rotation; a repeating detail is two, the line its
    components are laid along, on its left."""

    def __init__(self, session, view, kind):
        self.type_selector = True
        self.rotation = 0.0
        if kind == "detail_component":
            self.value_label, self.value_name = "Rotation", "rotation"
        super().__init__(session, view, kind)

    @property
    def title(self):
        return "Detail Component" if self.kind == "detail_component" else "Repeating Detail"

    def families(self):
        from tetragon.detail_components import family_map

        return family_map(self.session.project)

    def types(self):
        """The library's components, then the project's own detail families."""
        from tetragon.detail_components import COMPONENTS

        used = [
            a.get("component")
            for a in (self.drawing() or {}).get("annotations", [])
            if a["kind"] == self.kind  # each tool keeps to its own, as Revit's do
        ]
        names = [(key, label) for key, (label, *_) in COMPONENTS.items()]
        names += [(key, family["name"]) for key, family in self.families().items()]
        return [(label, key, used.count(key)) for key, label in names]

    def default_template(self):
        types = [t for t in self.types() if t[2]]
        if types:
            return max(types, key=lambda t: t[2])[1]
        return "timber_section" if self.kind == "detail_component" else "brick"

    def prompt(self):
        if self.kind == "detail_component":
            message("Detail Component: click where it goes. Esc to finish.")
        else:
            step = "the start point" if not self.points else "the end point"
            message(f"Repeating Detail: click {step}. Esc to finish.")

    def symbols_at(self, point):
        """The component's symbols as they would be placed, as lines in the view."""
        from tetragon.view_tools import detail_lines

        drawing = self.drawing()
        try:
            if self.kind == "detail_component":
                placed = placing.detail_component(
                    drawing, point, self.template or "timber_section", float(self.rotation or 0),
                    z=self.depth(), families=self.families(),
                )  # fmt: skip
            else:
                placed = placing.repeating_detail(
                    drawing, self.points[0], point, self.template or "brick", z=self.depth(),
                    families=self.families(),
                )  # fmt: skip
        except ValueError:
            return None
        return detail_lines(placed["annotations"][-1], drawing, self.families())

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if self.kind == "repeating_detail" and not self.points:
            self.draw(cross(point, 80))
            return
        lines = self.symbols_at(point)
        if lines:
            lines = lines + ([[self.points[0], point]] if self.points else [])
            self.draw([list(line) for line in lines])
        elif self.points:
            self.rubber_band(self.points[0], point)

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if self.kind == "repeating_detail" and not self.points:
            self.points = [point]
            self.prompt()
            return
        try:
            if self.kind == "detail_component":
                drawing = placing.detail_component(
                    self.drawing(), point, self.template or "timber_section",
                    float(self.rotation or 0), z=self.depth(), families=self.families(),
                )  # fmt: skip
            else:
                drawing = placing.repeating_detail(
                    self.drawing(), self.points[0], point, self.template or "brick",
                    z=self.depth(), families=self.families(),
                )  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.session.edit(
            (),
            (),
            f"{self.title} on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class LegendTool(AnnotationTool):
    """Revit's Legend, saved with the view's drawing: a click places a legend keying what the
    view draws (its fill patterns, line styles and detail components), its top left corner
    there, at its size on paper; its title and rows are edited in Properties or over MCP."""

    title = "Legend"

    def prompt(self):
        message("Legend: click where its top left corner goes. Esc to finish.")

    def move(self, position):
        point = self.snapped(position)
        if point is not None:
            self.draw(cross(point, 80))

    def click(self, position):
        point = self.snapped(position)
        if point is None:
            return
        try:
            drawing = placing.legend(self.drawing(), point, z=self.depth())
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.draw([])
        self.session.edit(
            (),
            (),
            f"Legend on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.finish()

    def escape(self):
        self.finish()


class KeynoteTool(AnnotationTool):
    """Revit's Keynote (Annotate › Tag › Keynote), saved with the view's drawing
    (tetragon.keynotes). Element Keynote: click an element, then where its keynote stands; it
    shows the element's Keynote type parameter and follows it. User Keynote: the Options Bar's
    Key from the keynote table, then click what it notes (its leader's end) and where it
    stands. Keynote Legend: a click places a legend of the view's keynotes, its top left
    corner there. Esc drops a first click, then finishes."""

    choice_label, choice_name = "Key", "key"

    def __init__(self, session, view, kind):
        rows = (session.project or {}).get("keynotes", [])
        if kind == "user_keynote":
            self.choices = [(f"{r['key']}  {r['text']}", r["key"]) for r in rows]
            self.key = rows[0]["key"] if rows else None
        else:
            self.choice_label = self.choice_name = None
        self.first = None  # the element keynoted, or what a user keynote notes
        super().__init__(session, view, kind)

    @property
    def title(self):
        return {"element_keynote": "Element Keynote", "user_keynote": "User Keynote",
                "keynote_legend": "Keynote Legend"}[self.kind]  # fmt: skip

    def name(self):
        return self.title

    def ready(self):
        if self.kind == "user_keynote" and not self.choices:
            message("User Keynote: the project has no keynote table yet (Manage › Keynoting "
                    "Settings, or MCP set_keynote_table).", error=True)  # fmt: skip
            return False
        return super().ready()

    def prompt(self):
        if self.kind == "keynote_legend":
            message("Keynote Legend: click where its top left corner goes. Esc to finish.")
        elif self.first is None:
            what = "an element to keynote" if self.kind == "element_keynote" else "what it notes"
            message(f"{self.title}: click {what}. Esc to finish.")
        else:
            message(f"{self.title}: click where the keynote goes.")

    def move(self, position):
        point = self.snapped(position)
        if point is None:
            return
        if self.first is not None and self.kind == "user_keynote":
            self.rubber_band(self.first, point)
        else:
            self.draw(cross(point, 80))

    def click(self, position):
        from tetragon import keynotes

        point = self.snapped(position)
        if point is None:
            return
        elements = self.session.project["elements"]
        try:
            if self.kind == "keynote_legend":
                drawing = keynotes.legend_placed(self.drawing(), point, z=self.depth())
            elif self.first is None:
                if self.kind == "element_keynote":
                    element = element_at(self, position)
                    if element is None:
                        message("Click on a Tetragon element to keynote it.", error=True)
                        return
                    self.first = element["id"]
                else:
                    self.first = point
                self.prompt()
                return
            elif self.kind == "element_keynote":
                drawing = keynotes.placed(self.drawing(), elements, point,
                                          element_id=self.first, z=self.depth())  # fmt: skip
            else:
                drawing = keynotes.placed(self.drawing(), elements, point, key=self.key,
                                          leader_end=self.first, z=self.depth())  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.first = None
        self.draw([])
        self.session.edit((), (), f"{self.title} on {drawing['title']}",
                          lambda ok, text: message(text, error=not ok), drawings=[drawing])  # fmt: skip
        if self.kind == "keynote_legend":
            self.finish()
        else:
            self.prompt()

    def escape(self):
        if self.first is not None:
            self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class DetailGroupTool(AnnotationTool):
    """Revit's Detail Groups in a view (tetragon.detail_groups). Create Detail Group: click two
    corners of a window, and the detailing wholly inside it (detail lines, regions, detail
    components, repeating details and text not yet in a group) becomes one group, named in a
    dialog, its origin the window's middle. Place Detail Group: the Options Bar's Group
    chooses one and its Rotation turns it; each click places another instance with its origin
    there, in this view or any seen the same way. Esc drops a first corner, then finishes."""

    choice_name = "group"

    def __init__(self, session, view, kind):
        from tetragon import detail_groups

        self.group, self.rotation = None, 0.0
        if kind == "place_detail_group":
            found = detail_groups.groups(session.project)
            self.choices = [(g["name"], group_id) for group_id, g in found.items()]
            self.group = self.choices[0][1] if self.choices else None
            self.value_label, self.value_name = "Rotation", "rotation"
        else:
            self.choices = []
        super().__init__(session, view, kind)

    @property
    def choice_label(self):
        return "Group" if self.kind == "place_detail_group" else None

    @property
    def title(self):
        return {"place_detail_group": "Place Detail Group",
                "create_detail_family": "Create Detail Family",
                "create_profile_family": "Create Profile Family"}.get(self.kind,
                                                                      "Create Detail Group")  # fmt: skip

    def name(self):
        return self.title

    def ready(self):
        if self.kind == "place_detail_group" and not self.choices:
            message("There are no detail groups: Create Detail Group round a view's detailing "
                    "first.", error=True)  # fmt: skip
            return False
        return super().ready()

    def prompt(self):
        if self.kind == "place_detail_group":
            message("Place Detail Group: click where its origin goes. Esc to finish.")
        elif self.kind == "create_profile_family" and getattr(self, "sketch_ids", None):
            message("Create Profile Family: click its insertion point (its origin, which a "
                    "sweep's path runs through). Esc to finish.")  # fmt: skip
        else:
            step = "a first corner" if not self.points else "the opposite corner"
            what = {"create_detail_family": "the detail lines and regions to draw it from",
                    "create_profile_family": "the profile's closed detail lines (and the "
                                             "dimensions labelled with its parameters)"}.get(
                        self.kind, "the detailing")  # fmt: skip
            message(f"{self.title}: click {step} of a window round {what}. Esc to finish.")

    def inside(self, first, second):
        """The ids of the view's detailing wholly inside the window, not in a group yet."""
        from tetragon.detail_groups import GROUPABLE
        from tetragon.detailing import view_frame

        drawing = self.drawing()
        to2d = view_frame(drawing)[0]
        (x0, x1), (y0, y1) = sorted((first[0], second[0])), sorted((first[1], second[1]))
        found = []
        # A profile family's sketch takes its labelled dimensions too (Revit's Label).
        sketched = ("detail_line", "filled_region", *(
            ("dimension",) if self.kind == "create_profile_family" else ()))  # fmt: skip
        for a in drawing.get("annotations", []):
            if ((a["kind"] not in GROUPABLE and a["kind"] not in sketched) or a.get("group")
                    or a.get("element_id") or a.get("space", "model") != "model"):  # fmt: skip
                continue
            if self.kind in ("create_detail_family", "create_profile_family") and a[
                    "kind"] not in sketched:  # fmt: skip
                continue
            seen = [to2d(p) for p in [*a["points"], *a.get("leader", [])]]
            if all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in seen):
                found.append(a["id"])
        return found

    def placed(self, point):
        from tetragon import detail_groups

        project, _ = detail_groups.placed(self.session.project, self.group, self.drawing()["id"],
                                          point, float(self.rotation or 0))  # fmt: skip
        return next(d for d in project["drawings"] if d["id"] == self.drawing()["id"])

    def move(self, position):
        point = self.snapped(position)
        if point is None:
            return
        if self.kind == "create_profile_family" and getattr(self, "sketch_ids", None):
            self.draw(cross(point, 80))
            return
        if self.kind in ("create_detail_group", "create_detail_family", "create_profile_family"):
            if self.points:
                (ax, ay), (bx, by) = self.points[0], point
                self.draw([[(ax, ay), (bx, ay), (bx, by), (ax, by), (ax, ay)]])
            else:
                self.draw(cross(point, 80))
            return
        from tetragon.view_tools import annotation_lines

        try:
            drawing = self.placed(point)
        except ValueError:
            self.draw(cross(point, 80))
            return
        old = {a["id"] for a in self.drawing().get("annotations", [])}
        lines = [list(line) for a in drawing["annotations"] if a["id"] not in old
                 for line in annotation_lines(a, drawing)]  # fmt: skip
        self.draw([*cross(point, 80), *lines])

    def click(self, position):
        point = self.snapped(position)
        if point is None:
            return
        if self.kind == "place_detail_group":
            try:
                drawing = self.placed(point)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.draw([])
            self.session.edit((), (), f"Place Detail Group on {drawing['title']}",
                              lambda ok, text: message(text, error=not ok),
                              drawings=[drawing])  # fmt: skip
            self.prompt()
            return
        if self.kind == "create_profile_family" and getattr(self, "sketch_ids", None):
            ids, self.sketch_ids = self.sketch_ids, None
            self.draw([])
            self.create_profile_family(ids, self.sketch_vertex(ids, point, position))
            return
        if not self.points:
            self.points = [point]
            self.prompt()
            return
        first, self.points = self.points[0], []
        self.draw([])
        ids = self.inside(first, point)
        middle = ((first[0] + point[0]) / 2, (first[1] + point[1]) / 2)
        if not ids:
            what = ("detail lines or filled regions" if self.kind == "create_detail_family"
                    else "detail lines, regions, detail components and text not in a group yet")  # fmt: skip
            message(f"No {what} lie wholly inside that window.", error=True)
            self.prompt()
            return
        if self.kind == "create_detail_family":
            self.create_family(ids, middle)
            return
        if self.kind == "create_profile_family":
            self.sketch_ids = ids
            self.prompt()
            return
        self.create(ids, middle)

    def sketch_vertex(self, ids, point, position):
        """`point`, or the sketch's line end within the snap distance of it: an insertion
        point picked on the profile's corner is that corner exactly."""
        from tetragon.detailing import view_frame

        to2d = view_frame(self.drawing())[0]
        ends = [to2d(p) for a in self.drawing().get("annotations", []) if a["id"] in ids
                for p in a["points"]]  # fmt: skip
        near = min(ends, key=lambda e: math.dist(e, point[:2]), default=None)
        if near is not None and math.dist(near, point[:2]) <= self.tolerance(position):
            return (near[0], near[1])
        return point

    def create_profile_family(self, ids, insertion, name=None, kind=None, height=None,
                              height_from=None):  # fmt: skip
        """Revit's profile family sketched in this view: `ids` joined into a closed profile and
        its voids about `insertion` (tetragon.profiles.profile_from_detailing), named `name`
        and of `kind` (sweep, cornice or gutter) or as the dialogs ask, saved to the library
        (save-family, as Studio's profile editor saves). Of kind "form", sketched in a plan:
        a Generic Model family, the outline extruded `height`; of kind "revolve", sketched in a
        section or elevation with the insertion point on its axis at its foot: the profile
        turned about it (studio.form_family_payload). Dimensions in the sketch labelled with a
        parameter's name (Revit's Label) make a form, blend or revolve family parametric; a
        form's or a blend's height then may be a parameter too, `height_from`."""
        import json
        import re

        from tetragon import studio as logic
        from tetragon.profiles import profile_from_detailing

        kinds = {a["id"]: a["kind"] for a in self.drawing().get("annotations", [])}
        labels = [i for i in ids if kinds.get(i) == "dimension"]
        ids = [i for i in ids if kinds.get(i) != "dimension"]
        try:
            profile, voids = profile_from_detailing(self.drawing(), ids, insertion)
        except ValueError as exc:
            message(str(exc), error=True)
            self.prompt()
            return
        if name is None:
            name, ok = QtGui.QInputDialog.getText(None, "Create Profile Family", "Name:",
                                                  text="Profile 1")  # fmt: skip
            if not ok or not name.strip():
                self.prompt()
                return
        if kind is None:
            kind, ok = QtGui.QInputDialog.getItem(None, "Create Profile Family", "Family:",
                                                  ["sweep", "cornice", "gutter", "form",
                                                   "blend", "revolve"], 0, False)  # fmt: skip
            if not ok:
                self.prompt()
                return
        if labels and kind not in ("form", "blend", "revolve"):
            message("Only a form, blend or revolve family takes labelled dimensions: leave them "
                    "out of a profile's sketch.", error=True)  # fmt: skip
            self.prompt()
            return
        if kind in ("form", "blend") and height is None:
            height, ok = QtGui.QInputDialog.getDouble(None, "Create Profile Family",
                                                      "Height (mm):", 1000.0, 1.0, 100000.0, 0)  # fmt: skip
            if not ok:
                self.prompt()
                return
        if labels and kind in ("form", "blend") and height_from is None:
            height_from, ok = QtGui.QInputDialog.getText(
                None, "Create Profile Family",
                "Height parameter (blank keeps the height fixed):", text="height_mm")  # fmt: skip
            if not ok:
                self.prompt()
                return
        stem = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_") or "profile"
        family_id = (stem if stem[0].isalpha() else f"profile_{stem}")[:56]
        try:
            if kind in ("form", "blend", "revolve"):
                shape = {"form": "extrusion", "revolve": "revolution"}.get(kind, kind)
                payload = logic.form_family_payload(
                    family_id, str(name), self.drawing(), ids, insertion, height, shape=shape,
                    dimension_ids=labels, height_from=str(height_from or "").strip() or None)  # fmt: skip
            else:
                payload = logic.profile_family_payload(family_id, str(name), kind, profile,
                                                       voids)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        path = self.session.scratch(f"profile-{payload['id']}.json")
        path.write_text(json.dumps(payload))

        def done(code, out, err):
            ok, data = logic.parse_cli_result(code, out, err)
            tool = "Component" if ok and data["kind"] == "form" else "Sweep"
            driven = ", ".join((data.get("parameters", {}).get("dimensions") or {}) if ok else ())
            message(f"{data['name']} is a {data['kind']} family ({data['id']})"
                    f"{f', driven by {driven}' if driven else ''}: place it with {tool}."
                    if ok else data, error=not ok)  # fmt: skip
            self.saved_family = data if ok else None

        self.session.cli(["save-family", str(path)], done, key=f"save-family-{payload['id']}")
        self.prompt()

    def create_family(self, ids, insertion, name=None):
        """Revit's Detail Item family from the view's detailing: `ids` about `insertion` (the
        window's middle), named `name` or as the dialog asks; its id made from the name."""
        import re

        from tetragon.detail_components import COMPONENTS, family_from_detailing

        families = {f["id"] for f in self.session.project.get("detail_families", [])}
        if name is None:
            n = 1
            while f"Detail Family {n}" in {f["name"] for f in
                                           self.session.project.get("detail_families", [])}:  # fmt: skip
                n += 1
            name, ok = QtGui.QInputDialog.getText(None, "Create Detail Family", "Name:",
                                                  text=f"Detail Family {n}")  # fmt: skip
            if not ok:
                self.prompt()
                return
        stem = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_") or "detail"
        stem = stem if stem[0].isalpha() else f"detail_{stem}"
        family_id, n = stem[:56], 2
        while family_id in families or family_id in COMPONENTS:
            family_id, n = f"{stem[:52]}_{n}", n + 1
        try:
            family = family_from_detailing(self.drawing(), ids, family_id, str(name), insertion)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.session.edit((), (), f"Create Detail Family {name}",
                          lambda ok, text: message(
                              f"{name} is a detail family: place it with Component." if ok
                              else text, error=not ok),
                          detail_families=[family])  # fmt: skip
        self.prompt()

    def create(self, ids, origin, name=None):
        """Group `ids` round `origin`, named `name` or as the dialog asks."""
        from tetragon import detail_groups

        if name is None:
            taken = {g["name"] for g in detail_groups.groups(self.session.project).values()}
            n = 1
            while f"Detail Group {n}" in taken:
                n += 1
            name, ok = QtGui.QInputDialog.getText(None, "Create Detail Group", "Name:",
                                                  text=f"Detail Group {n}")  # fmt: skip
            if not ok:
                self.prompt()
                return
        try:
            project, membership = detail_groups.grouped(self.session.project,
                                                        self.drawing()["id"], ids, name, origin)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        drawing = next(d for d in project["drawings"] if d["id"] == self.drawing()["id"])
        count = len(ids)
        self.session.edit((), (), f"Create Detail Group {membership['name']}",
                          lambda ok, text: message(
                              f"Grouped {count} as {membership['name']}." if ok else text,
                              error=not ok),
                          drawings=[drawing])  # fmt: skip
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
            return
        self.finish()


class RegionTool(AnnotationTool):
    """Revit's Filled Region and Masking Region, saved with the view's drawing: sketch the
    boundary point by point (the first point again, or Enter, finishes it; Esc drops it). A
    filled region's type (its fill pattern) is chosen in the Type Selector, the boundary's
    Line Style in the Options Bar."""

    choice_label, choice_name = "Line Style", "line_style"
    draw_modes = ("line", "rectangle")
    draw_mode = "line"
    sketch = True

    def __init__(self, session, view, kind):
        from tetragon.detailing import LINE_STYLES

        self.line_style = "thin"
        self.choices = [(name, key) for key, (name, *_) in LINE_STYLES.items()]
        self.type_selector = kind == "filled_region"
        super().__init__(session, view, kind)

    def name(self):
        return "Filled Region" if self.kind == "filled_region" else "Masking Region"

    def types(self):
        """The fill patterns, each with how many of the view's regions use it."""
        from tetragon.detailing import FILL_PATTERNS

        if self.kind != "filled_region":
            return []
        used = [
            a.get("fill_pattern")
            for a in (self.drawing() or {}).get("annotations", [])
            if a["kind"] == "filled_region"
        ]
        return [(label, key, used.count(key)) for key, label in FILL_PATTERNS.items()]

    def default_template(self):
        from tetragon.detailing import DEFAULT_PATTERN

        types = [t for t in self.types() if t[2]]
        return max(types, key=lambda t: t[2])[1] if types else DEFAULT_PATTERN

    def prompt(self):
        if not self.points:
            message(f"{self.name()}: click the boundary's first point.")
        else:
            message(
                f"{self.name()}: click the next point; the first point or Enter finishes, "
                "Esc drops it."
            )

    def drawing_changed(self):
        self.points = []
        super().drawing_changed()

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
            return
        if self.draw_mode == "rectangle":
            try:
                self.draw([placing.rectangle(self.points[0], point)])
            except ValueError:
                self.draw(cross(point))
            return
        closing = [[point, self.points[0]]] if len(self.points) >= 2 else []
        self.draw([self.points + [point], *closing])

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if self.draw_mode == "rectangle" and self.points:
            try:
                self.points = placing.rectangle(self.points[0], point)[:4]
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.enter()
            return
        if len(self.points) >= 3 and math.dist(point, self.points[0]) <= self.tolerance(position):
            self.enter()
            return
        self.points.append(point)
        self.prompt()

    def enter(self):
        if len(self.points) < 3:
            message(f"{self.name()}: a boundary needs at least three points.", error=True)
            return
        try:
            drawing = placing.region(
                self.drawing(),
                self.points,
                self.kind,
                fill_pattern=self.template if self.kind == "filled_region" else None,
                line_style=self.line_style,
                z=self.depth(),
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.session.edit(
            (),
            (),
            f"{self.name()} on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.prompt()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class RevisionCloudTool(RegionTool):
    """Revit's Revision Cloud (Annotate › Detail): sketch the boundary round what a revision
    changed, point by point (the first point again, or Enter, finishes it; Esc drops it). The
    Options Bar's Revision says which, the latest by default (tetragon.revisions)."""

    choice_label, choice_name = "Revision", "revision_id"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        revisions = self.session.project.get("revisions", [])
        self.choices = [
            (f"Seq. {i}: {r['number']}" + (f" - {r['description']}" if r.get("description") else ""),
             r["id"])
            for i, r in enumerate(revisions, 1)
        ]  # fmt: skip
        self.revision_id = revisions[-1]["id"] if revisions else None
        self.type_selector = False

    def name(self):
        return "Revision Cloud"

    def types(self):
        return []

    def default_template(self):
        return None

    def ready(self):
        if not self.session.project.get("revisions"):
            message(
                "Add a revision first: a cloud says what a revision changed (set_revisions, "
                "or tetragon revision).",
                error=True,
            )
            return False
        return super().ready()

    def enter(self):
        if len(self.points) < 3:
            message(f"{self.name()}: a boundary needs at least three points.", error=True)
            return
        try:
            drawing = placing.revision_cloud(
                self.drawing(), self.points, self.revision_id, self.depth()
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.session.edit(
            (),
            (),
            f"{self.name()} on {drawing['title']}",
            lambda ok, text: message(text, error=not ok),
            drawings=[drawing],
        )
        self.prompt()


def hits(tool, position):
    """The Tetragon elements along the pick ray, nearest first, as (record, model object,
    picked point). Clipped parts don't pick, so in a plan a wall is picked by its bottom face,
    level with the floor's top: the caller chooses among them."""
    import FreeCAD as App

    infos = tool.view.getObjectsInfo(tuple(position)) or []
    records = {e["id"]: e for e in tool.session.project["elements"]}
    doc = App.getDocument(tool.doc_name)
    found, seen = [], set()
    for info in infos:
        if info.get("Document") != tool.doc_name:
            continue
        obj = doc.getObject(info["Object"])
        record = records.get(getattr(obj, "TetragonId", None))
        if record is not None and record["id"] not in seen:
            seen.add(record["id"])
            found.append((record, obj, (info["x"], info["y"], info["z"])))
    return found


def pick_at(tool, position):
    """The element under the cursor and the point picked on it, as Revit picks: in a view with
    a cut, an element the cut passes through before what lies below it; else the nearest.
    (None, None) over nothing."""
    import tetragon_views

    found = hits(tool, position)
    record = tetragon_views.active_record()
    cut = (record or {}).get("spec", {}).get("cut")
    if cut is not None and tuple(cut[0]) == (0, 0, -1):
        height = -cut[1]
        for element, obj, point in found:
            box = obj.Shape.BoundBox
            if box.ZMin < height < box.ZMax:
                return element, point
    return (found[0][0], found[0][2]) if found else (None, None)


def element_at(tool, position):
    """The element under the cursor (pick_at)."""
    return pick_at(tool, position)[0]


class MatchTool(Tool):
    """Revit's Match Type Properties (MA): click the element whose type to match, then each
    element to give it that type (properties.switched, as the Type Selector switches one);
    Esc to pick another, Esc again to finish."""

    def __init__(self, session, view, kind):
        self.source = None
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.source is None:
            message("Match Type Properties: click the element whose type to match.")
        else:
            name = properties.type_name(self.source)
            message(
                f"Match Type Properties: click an element to make it {name}. Esc to pick another."
            )

    def move(self, position):
        pass

    def click(self, position):
        element = element_at(self, position)
        if element is None:
            message("Click on a Tetragon element.", error=True)
            return
        if element["kind"] == "stair" or placing.stair_of(element["id"]):
            message("Match Type Properties doesn't take stairs.", error=True)
            return
        if self.source is None:
            self.source = element
            self.prompt()
            return
        if element["kind"] != self.source["kind"]:
            message(
                f"A {SINGULAR[element['kind']].lower()} can't take the type of a "
                f"{SINGULAR[self.source['kind']].lower()}.",
                error=True,
            )
            return
        if same_type(element, self.source):
            message(f"{element.get('name') or element['id']} is that type already.")
            return
        # The source as picked, should it have changed or gone since.
        known = [e for e in self.session.project["elements"] if e["id"] != self.source["id"]]
        records = properties.switched([*known, self.source], [element["id"]], self.source["id"])
        name = properties.type_name(self.source)
        self.session.edit(
            records, (), f"Match Type {name}", lambda ok, text: message(text, error=not ok)
        )

    def escape(self):
        if self.source is not None:
            self.source = None
            self.prompt()
        else:
            self.finish()


class TrimTool(Tool):
    """Revit's Trim/Extend to Corner (TR): click the part of one wall to keep, then the part of
    the other; both run to where they meet."""

    def __init__(self, session, view, kind):
        self.first = None
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        step = (
            "the part of a wall to keep"
            if self.first is None
            else "the part of the other wall to keep"
        )
        message(f"Trim/Extend to Corner: click {step}.")

    def move(self, position):
        if self.first is not None:
            wall = self.first[0]
            self.draw([[wall["start"], wall["end"]]])

    def click(self, position):
        wall = element_at(self, position)
        point = self.plan_point(position)
        if wall is None or wall["kind"] != "wall" or point is None:
            message("Click on a wall, on the part to keep.", error=True)
            return
        if self.first is None:
            self.first = (wall, point)
            self.prompt()
            return
        try:
            records = placing.corner(
                self.session.project["elements"], self.first[0], self.first[1], wall, point
            )
        except ValueError as exc:
            message(str(exc), error=True)
            self.first = None
            self.draw([])
            return
        self.first = None
        self.draw([])
        if self.pinned(records):
            return
        ids = ", ".join(r["id"] for r in records if r["kind"] == "wall")
        self.session.edit(
            records, (), f"Corner {ids}", lambda ok, text: message(text, error=not ok)
        )
        self.prompt()

    def escape(self):
        if self.first is not None:
            self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class DemolishTool(Tool):
    """Revit's Demolish (Modify › Geometry): click an element to demolish it in the new phase,
    with the doors, windows and dormers it hosts (tetragon.phasing.phase_records). It leaves the
    live model, the proposal, and stays in the building as it stands: the existing and
    demolition views draw it. New work isn't demolished: delete it."""

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message("Demolish: click an element to demolish it.")

    def move(self, position):
        # What a click would demolish: a wall's line under the cursor.
        element = element_at(self, position)
        if element is not None and element.get("kind") == "wall":
            self.draw([[element["start"], element["end"]]])
        else:
            self.draw([])

    def click(self, position):
        from tetragon import phasing

        element = element_at(self, position)
        if element is None:
            message("Click an element to demolish it.", error=True)
            return
        if element.get("phase_created") == "new":
            message(f"{element['id']} is new work, not demolished: delete it.", error=True)
            return
        try:
            records = phasing.phase_records(
                self.session.project["elements"], [element["id"]], demolished="new"
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        hosted = [r["id"] for r in records if r["id"] != element["id"]]
        label = f"Demolish {element['id']}" + (f" and {', '.join(hosted)}" if hosted else "")

        def done(ok, text):
            message(text if not ok else label + ": it stays in the building as it stands.",
                    error=not ok)  # fmt: skip

        self.session.edit(records, (), label, done)

    def escape(self):
        self.finish()


class SlopeTool(Tool):
    """Revit's Defines Slope: click an edge of a roof by footprint to make it slope up from its
    eave, or stand as a gable; or an edge of a floor of this level to make the floor rise the
    Options Bar's Slope (per cent; falling where negative) away from it, or flat again
    (placing.floor_sloped). Esc to finish."""

    value_label, value_name = "Slope %", "slope_pct"

    def __init__(self, session, view, kind):
        self.slope_pct = 1.5  # a balcony's or terrace's usual fall, in per cent
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message(
            "Defines Slope: click an edge of a roof by footprint to make it slope, or stand as "
            "a gable; or an edge of a floor to slope it by the Options Bar's Slope %."
        )

    def edge_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.footprint_edge(self.known(), point, 2 * self.tolerance(position))

    def floor_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.floor_edge(self.known(), point, 2 * self.tolerance(position), self.level)

    def move(self, position):
        found = self.edge_at(position)
        if found is None:
            floor = self.floor_at(position)
            if floor is None:
                self.draw([])
                return
            slab, index = floor
            ring = slab["outline"]
            self.draw([[ring[index], ring[(index + 1) % len(ring)]]],
                      [(ring[index], f"{self.slope_pct:g} %")])  # fmt: skip
            return
        roof, index = found
        ring = placing.footprint(roof)
        self.draw([[ring[index], ring[(index + 1) % len(ring)]]])

    def click(self, position):
        found = self.edge_at(position)
        if found is None:
            floor = self.floor_at(position)
            if floor is None:
                message("Click on an edge of a roof by footprint or of a floor.", error=True)
                return
            slab, index = floor
            record = placing.floor_sloped(slab, index, self.slope_pct)
            name = slab.get("name") or slab["id"]
            what = (f"slopes {self.slope_pct:g} % from edge {index + 1}" if record.get("slope")
                    else "is flat again")  # fmt: skip
            self.session.edit([record], (), f"Defines Slope {name} edge {index + 1}",
                              lambda ok, text: message(f"{name} {what}." if ok else text,
                                                       error=not ok))  # fmt: skip
            return
        roof, index = found
        try:
            record = placing.slope_toggled(roof, index)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = roof.get("name") or roof["id"]
        what = "stands as a gable" if index in record["gable_edges"] else "defines the slope"
        self.session.edit(
            [record],
            (),
            f"Defines Slope {name} edge {index + 1}",
            lambda ok, text: message(
                f"Edge {index + 1} of {name} {what}." if ok else text, error=not ok
            ),
        )


class DrainTool(Tool):
    """Revit's Add Point on a floor laid to falls (Modify | Floors › Shape Editing): click on a
    floor of this level where a drain goes, the Options Bar's Depth the fall there; a click
    elsewhere on it adds another. The top layer then falls from its edges to its drains
    (tetragon.floor_falls). A click on a drain takes it away. Esc to finish."""

    title = "Add Drain"  # the Options Bar's "Modify | Add Drain"
    value_label, value_name = "Depth", "depth_mm"

    def __init__(self, session, view, kind):
        self.depth_mm = 20.0
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message("Drain: click on a floor where its drain goes (on a drain: take it away). "
                "Esc to finish.")  # fmt: skip

    def move(self, position):
        from tetragon import floor_falls

        point = self.plan_point(position)  # not snapped: a drain sits in the floor, off walls
        slab = placing.floor_under(self.known(), point, self.level) if point else None
        if slab is None:
            self.draw([] if point is None else cross(point))
            return
        drains = [*floor_falls.drains_of(slab), (tuple(point[:2]), self.depth_mm)]
        try:  # the falls as they would be with this drain too
            lines = floor_falls.fall_lines(slab["outline"], drains)
        except ValueError:
            lines = []
        for at, _ in drains:
            lines += floor_falls.symbol(at)
        self.draw(lines, [(point, f"−{self.depth_mm:g}")])

    def click(self, position):
        point = self.plan_point(position)  # not snapped: a drain sits in the floor, off walls
        slab = placing.floor_under(self.known(), point, self.level) if point else None
        if slab is None:
            message("Click on a floor of this level.", error=True)
            return
        try:
            record = placing.floor_drained(slab, point, self.depth_mm,
                                           2 * self.tolerance(position))  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = slab.get("name") or slab["id"]
        count = len(record.get("drains") or ([1] if record.get("drain") else []))
        what = (f"falls to its {count} drains" if count > 1
                else "falls to its drain" if count else "has no drain")  # fmt: skip
        self.session.edit([record], (), f"Drain {name}",
                          lambda ok, text: message(f"{name} {what}." if ok else text,
                                                   error=not ok))  # fmt: skip


class SubElementsTool(Tool):
    """Revit's Modify Sub Elements on a floor (Modify | Floors › Shape Editing): click near a
    floor's corner on this level and it stands the Options Bar's Elevation above the floor, the
    floor warped through its corners (placing.floor_corner_raised); 0 puts it back. Esc to
    finish."""

    title = "Modify Sub Elements"
    value_label, value_name = "Elevation", "elevation_mm"

    def __init__(self, session, view, kind):
        self.elevation_mm = 0.0
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message("Modify Sub Elements: click near a floor's corner to set its Elevation. Esc to "
                "finish.")  # fmt: skip

    def found(self, position):
        point = self.plan_point(position)
        if point is None:
            return None, None
        hit = placing.floor_corner_at(self.known(), point, self.level,
                                      3 * self.tolerance(position))  # fmt: skip
        return point, hit

    def move(self, position):
        point, hit = self.found(position)
        if hit is None:
            self.draw([] if point is None else cross(point))
            return
        slab, index = hit
        corner = tuple(slab["outline"][index][:2])
        now = (slab.get("vertex_offsets_mm") or [0] * len(slab["outline"]))[index]
        self.draw(cross(corner), [(corner, f"{now:g} → {float(self.elevation_mm):g}")])

    def click(self, position):
        _, hit = self.found(position)
        if hit is None:
            message("Click near a corner of a floor of this level.", error=True)
            return
        slab, index = hit
        try:
            record = placing.floor_corner_raised(slab, index, float(self.elevation_mm))
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = slab.get("name") or slab["id"]
        what = (f"corner {index + 1} at {float(self.elevation_mm):g}"
                if record.get("vertex_offsets_mm") else "flat again")  # fmt: skip
        self.session.edit([record], (), f"Modify Sub Elements {name}",
                          lambda ok, text: message(f"{name}: {what}." if ok else text,
                                                   error=not ok))  # fmt: skip


class CurtainPanelTool(Tool):
    """Revit's curtain panel type changed (select a panel, its Type Selector): click a curtain
    wall's bay and its panels become the Options Bar's Panel: Solid (an opaque spandrel), Empty
    (none) or Glass again (placing.curtain_panel_set). A door's bay stays its door's. On a
    curtain system: near its form's side, that face's bay; inside, its top's cell there
    (placing.system_panel_set). Esc to finish."""

    title = "Curtain Panel"
    choice_label, choice_name = "Panel", "panel"
    choices = [("Solid", "solid"), ("Empty", "empty"), ("Glass", "glass")]

    def __init__(self, session, view, kind):
        self.panel = "solid"
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message(f"Curtain Panel: click a curtain wall's or curtain system's bay to make it "
                f"{self.panel}. Esc to finish.")  # fmt: skip

    def move(self, position):
        pass

    def click(self, position):
        point = self.plan_point(position)
        found = placing.curtain_bay_at(self.known(), point, self.tolerance(position),
                                       self.level) if point else None  # fmt: skip
        if found is None and point is not None:
            self.system_click(point, self.tolerance(position))
            return
        if found is None:
            message("Click on a curtain wall's bay.", error=True)
            return
        wall, bay = found
        try:
            record = placing.curtain_panel_set(wall, bay, self.panel)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = wall.get("name") or wall["id"]
        self.session.edit([record], (), f"Curtain Panel {name} bay {bay + 1}",
                          lambda ok, text: message(f"Bay {bay + 1} of {name} is {self.panel}."
                                                   if ok else text, error=not ok))  # fmt: skip

    def system_click(self, point, tolerance):
        """A curtain system's cell: near its form's side, that face's bay; inside it, the top's
        cell there (placing.system_cell_at, system_panel_set)."""
        found = placing.system_cell_at(self.known(), point, tolerance, self.level)
        if found is None:
            message("Click on a curtain wall's bay, or a curtain system's.", error=True)
            return
        system, form, face, bay, row = found
        try:
            record = placing.system_panel_set(system, form, face, bay, self.panel, row)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        where = f"{face} bay {bay + 1}" + ("" if row is None else f" row {row + 1}")
        self.session.edit([record], (), f"Curtain Panel {system['id']} {where}",
                          lambda ok, text: message(f"{where} of {system['id']} is {self.panel}."
                                                   if ok else text, error=not ok))  # fmt: skip


class CurtainGridTool(Tool):
    """Revit's Curtain Grid: click a curtain wall and a grid line is placed there, its mullion
    and the panels either side following (placing.curtain_grid_line; the wall's grid becomes
    one of lines placed by hand): in plan a vertical one where the click falls along it; in a
    section, elevation or 3D view the Options Bar's Line, Vertical or Horizontal, where the
    click meets the wall's face. With the Options Bar's Remove, a click takes away the grid
    line nearest it. Esc to finish."""

    title = "Curtain Grid"
    check_label, check_name = "Remove", "removing"
    removing = False
    choice_label, choice_name = "Line", "axis"
    choices = [("Vertical", "u"), ("Horizontal", "v")]
    axis = "u"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        what = "take away its grid line nearest there" if self.removing else "place a grid line"
        message(f"Curtain Grid: click a curtain wall to {what}. Esc to finish.")

    def on_face(self, position):
        """In a view along the walls (a section, an elevation, 3D): (wall, mm along it, mm up
        it from its base, the model point) where the pick ray meets the nearest curtain wall's
        centre plane within it, or None."""
        x, y = position
        p = tuple(self.view.getPoint(x, y))
        d = tuple(self.view.getViewDirection())
        levels = {s["id"]: s["elevation_mm"] for s in self.session.project["storeys"]}
        best = None
        for wall in self.known():
            if wall["kind"] != "wall" or not wall.get("curtain"):
                continue
            (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
            length = math.dist((ax, ay), (bx, by))
            ux, uy = (bx - ax) / length, (by - ay) / length
            denom = d[0] * -uy + d[1] * ux
            if abs(denom) < 1e-9:
                continue  # the view looks along the wall
            s = ((ax - p[0]) * -uy + (ay - p[1]) * ux) / denom
            q = (p[0] + s * d[0], p[1] + s * d[1], p[2] + s * d[2])
            t = (q[0] - ax) * ux + (q[1] - ay) * uy
            z = q[2] - levels.get(wall["storey"], 0) - wall.get("base_mm", 0)
            if 0 <= t <= length and 0 <= z <= wall["height_mm"] and (best is None or s < best[0]):
                best = (s, wall, t, z, q)
        return best[1:] if best else None

    def along(self, position):
        """(wall, mm along it from its start, the plan point there) under the cursor, or
        None."""
        point = self.plan_point(position)
        if point is None:
            return None
        found = placing.curtain_bay_at(self.known(), point, 2 * self.tolerance(position),
                                       self.level)  # fmt: skip
        if found is None:
            return None
        wall = found[0]
        (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
        length = math.dist((ax, ay), (bx, by))
        t = ((point[0] - ax) * (bx - ax) + (point[1] - ay) * (by - ay)) / length
        return wall, round(t / 10) * 10, (ax + (bx - ax) * t / length, ay + (by - ay) * t / length)

    def move(self, position):
        if self.plan_point(position) is None or abs(self.view.getViewDirection()[2]) < 0.99:
            self.move_on_face(position)
            return
        found = self.along(position)
        if found is None:
            self.draw([])
            return
        wall, t, (x, y) = found
        (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
        length = math.dist((ax, ay), (bx, by))
        nx, ny = -(by - ay) / length, (bx - ax) / length
        half = wall["thickness_mm"] / 2 + 200
        self.draw([[(x - nx * half, y - ny * half), (x + nx * half, y + ny * half)]],
                  [((x + nx * half, y + ny * half), "Remove" if self.removing else f"{t:.0f}")])  # fmt: skip

    def move_on_face(self, position):
        """The line the click would place, across the wall's face at the cursor."""
        found = self.on_face(position)
        if found is None:
            self.draw([])
            return
        wall, t, z, (qx, qy, qz) = found
        (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
        base = qz - z
        if self.axis == "u":
            line = [(qx, qy, base), (qx, qy, base + wall["height_mm"])]
            label = f"{round(t / 10) * 10:.0f}"
        else:
            line = [(ax, ay, qz), (bx, by, qz)]
            label = f"{round(z / 10) * 10:.0f}"
        self.draw([line], [(line[1], "Remove" if self.removing else label)])

    def click(self, position):
        in_plan = self.plan_point(position) is not None and abs(
            self.view.getViewDirection()[2]) >= 0.99  # fmt: skip
        if in_plan:
            found = self.along(position)
            axis, at = "u", found[1] if found else None
        else:
            found = self.on_face(position)
            axis = self.axis
            at = (round((found[1] if axis == "u" else found[2]) / 10) * 10) if found else None
        if found is None:
            message("Click a curtain wall.", error=True)
            return
        wall = found[0]
        try:
            record = placing.curtain_grid_line(wall, at, axis, remove=self.removing,
                                               tolerance_mm=4 * self.tolerance(position))  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        name = wall.get("name") or wall["id"]
        kind = "grid line" if axis == "u" else "horizontal grid line"
        done = f"a {kind} taken away" if self.removing else f"a {kind} at {at:.0f}"
        self.session.edit([record], (), f"Curtain Grid {name}",
                          lambda ok, text: message(f"{name}: {done}." if ok else text,
                                                   error=not ok))  # fmt: skip


class DoorPanelTool(Tool):
    """Revit's curtain panel changed to a door panel: click a curtain wall's bay to make it a
    glazed door (the Options Bar's Leaves: one or two), or glass again where it is a door
    (tetragon.curtain). Esc to finish."""

    title = "Door Panel"  # the Options Bar's "Modify | Door Panel"
    choice_label, choice_name = "Leaves", "leaves"
    # The Options Bar's combo keeps text data: "1" or "2" leaves.
    choices = [("Single", "1"), ("Double", "2")]

    def __init__(self, session, view, kind):
        self.leaves = "1"
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message("Door Panel: click a curtain wall's bay to make it a door, or glass again. "
                "Esc to finish.")  # fmt: skip

    def hit(self, position):
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.curtain_bay_at(self.known(), point, 2 * self.tolerance(position), self.level)

    def move(self, position):
        found = self.hit(position)
        if found is None:
            self.draw([])
            return
        wall, bay = found
        (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
        length = math.dist((ax, ay), (bx, by))
        ux, uy = (bx - ax) / length, (by - ay) / length
        a, b = placing.curtain_bay_span(wall, bay)  # between its own grid lines
        half = wall["thickness_mm"] / 2 + 100
        box = [(ax + ux * t - uy * n, ay + uy * t + ux * n)
               for t, n in ((a, -half), (b, -half), (b, half), (a, half), (a, -half))]  # fmt: skip
        is_door = any(d["bay"] == bay for d in wall["curtain"].get("doors", []))
        self.draw([box], [(box[0], "Glass" if is_door else "Door")])

    def click(self, position):
        found = self.hit(position)
        if found is None:
            self.system_click(position)
            return
        wall, bay = found
        try:
            record = placing.door_panel_toggled(wall, bay, int(self.leaves))
        except ValueError as exc:
            message(str(exc), error=True)
            return
        door = any(d["bay"] == bay for d in record["curtain"].get("doors", []))
        name = wall.get("name") or wall["id"]
        what = "a door" if door else "glass again"
        self.session.edit([record], (), f"Door Panel {name} bay {bay + 1}",
                          lambda ok, text: message(f"Bay {bay + 1} of {name} is {what}."
                                                   if ok else text, error=not ok))  # fmt: skip

    def system_click(self, position):
        """Door Panel on a curtain system: near its form's side, that face's bay made a door
        panel of the Options Bar's Leaves, or glass again where it is one
        (placing.system_cell_at, system_door_set)."""
        point = self.plan_point(position)
        found = placing.system_cell_at(self.known(), point, 2 * self.tolerance(position),
                                       self.level) if point else None  # fmt: skip
        if found is None or found[2] == "top":
            message("Click a curtain wall's bay, or near a curtain system's side.", error=True)
            return
        system, form, face, bay, _ = found
        is_door = any((d["face"], d["bay"]) == (face, bay) for d in system.get("doors", []))
        try:
            record = placing.system_door_set(system, form, face, bay,
                                             None if is_door else int(self.leaves))  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            return
        what = "glass again" if is_door else "a door"
        self.session.edit([record], (), f"Door Panel {system['id']} {face} bay {bay + 1}",
                          lambda ok, text: message(f"{face} bay {bay + 1} of {system['id']} is "
                                                   f"{what}." if ok else text, error=not ok))  # fmt: skip


class PaintTool(PolygonSketch, Tool):
    """Revit's Paint and Split Face (Modify › Geometry › Paint, Split Face): the Options Bar's
    Material painted on a wall's face, the side clicked, or a floor's or roof's top or a
    ceiling's soffit. Paint is one click. Split Face on a wall is two clicks along it, where
    the part starts and where it ends, from its base up to the Options Bar's Height (0: its
    top); on a floor, roof or ceiling, a click on it and then its part's outline sketched in
    plan, corner by corner (the first corner again, Enter or Finish closes it). Each is one
    edit (placing.painted). Esc drops a sketch, then finishes."""

    choice_label, choice_name = "Material", "material"
    choices = [(m, m) for m in placing.PAINT_MATERIALS]

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.material, self.first = placing.PAINT_MATERIALS[0], None
        self.part_height = 0.0
        self.host, self.points = None, []  # a floor's, roof's or ceiling's split face sketch
        if kind == "split_face":
            self.value_label, self.value_name = "Height", "part_height"
            self.sketch = True

    @property
    def title(self):
        return "Split Face" if self.kind == "split_face" else "Paint"

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.kind == "paint":
            message("Paint: click a wall on the side to paint. Esc to finish.")
        elif self.host is not None:
            step = "its first corner" if not self.points else "the next corner; Enter closes it"
            message(f"Split Face: sketch the part of {self.host[0]['id']}: click {step}.")
        elif self.first is None:
            message("Split Face: click a wall, on the side to paint, where the part starts; "
                    "or a floor, roof or ceiling to sketch its part.")  # fmt: skip
        else:
            message("Split Face: click where the part ends along the wall.")

    def move(self, position):
        if self.host is not None:
            self.sketch_move(position)

    def side_and_along(self, wall, point):
        """The face clicked (exterior: the wall's local -y side) and how far along it."""
        (x0, y0), (x1, y1) = wall["start"], wall["end"]
        length = math.dist((x0, y0), (x1, y1)) or 1.0
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        left = -uy * (point[0] - x0) + ux * (point[1] - y0)
        along = ux * (point[0] - x0) + uy * (point[1] - y0)
        return ("exterior" if left < 0 else "interior"), max(0.0, min(length, along))

    def click(self, position):
        if self.host is not None:  # sketching a floor's, roof's or ceiling's part
            if self.sketch_click(position):
                self.enter()
            return
        element, point = pick_at(self, position)
        if element is not None and element["kind"] == "paint":  # painted over: its host
            element = next((e for e in self.session.project["elements"]
                            if e["id"] == element["host"]), None)  # fmt: skip
        if element is not None and element["kind"] in ("slab", "roof", "ceiling"):
            # A floor or roof is painted on its top, a ceiling on its soffit.
            face = "bottom" if element["kind"] == "ceiling" else "top"
            if self.kind == "split_face":
                self.host, self.points, self.first = (element, face), [], None
                self.prompt()
                return
            self.paint(element, face, None)
            return
        if element is None or element["kind"] != "wall" or point is None:
            message("Click on a wall (the side to paint), a floor, a roof or a ceiling.",
                    error=True)  # fmt: skip
            return
        face, along = self.side_and_along(element, point)
        region = None
        if self.kind == "split_face":
            if self.first is None or self.first[0] != element["id"]:
                self.first = (element["id"], along)
                self.prompt()
                return
            low, high = sorted((self.first[1], along))
            top = float(self.part_height or 0) or element["height_mm"]
            region = (low, 0.0, high, min(top, element["height_mm"]))
            self.first = None
        self.paint(element, face, region)

    def enter(self):
        if self.host is None:
            return
        if len(self.points) < 3:
            message("Split Face: sketch three corners or more.", error=True)
            return
        (element, face), outline = self.host, [p[:2] for p in self.points]
        self.host, self.points = None, []
        self.draw([])
        self.paint(element, face, None, outline)

    def paint(self, element, face, region, outline=None):
        try:
            record = placing.painted(self.session.project, element["id"], face, self.material,
                                     region_mm=region, outline_mm=outline)  # fmt: skip
        except ValueError as exc:
            message(str(exc), error=True)
            self.prompt()
            return
        self.session.edit([record], (), f"{self.title} {element['id']} {face}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.host is not None:
            self.host, self.points = None, []
            self.draw([])
            self.prompt()
        elif self.first is not None:
            self.first = None
            self.prompt()
        else:
            self.finish()


class JoinGeometryTool(Tool):
    """Revit's Join Geometry (JG), Unjoin Geometry and Switch Join Order: click the first
    element, then the second; joined, the first cuts the second where they meet
    (tetragon.model_joins). Each pair is one edit; the tool stays for the next. Esc to
    finish."""

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.first = None

    @property
    def title(self):
        return {"join_geometry": "Join Geometry", "unjoin_geometry": "Unjoin Geometry",
                "switch_join_order": "Switch Join Order"}[self.kind]  # fmt: skip

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.first is None:
            which = "the element that cuts" if self.kind == "join_geometry" else "one element"
            message(f"{self.title}: click {which}. Esc to finish.")
        else:
            which = "the element it cuts" if self.kind == "join_geometry" else "the other"
            message(f"{self.title}: click {which}.")

    def move(self, position):
        pass

    def click(self, position):
        from tetragon import model_joins

        element = element_at(self, position)
        if element is None:
            message("Click on a Tetragon element.", error=True)
            return
        if self.first is None:
            if element["kind"] not in model_joins.JOINABLE:
                message(f"A {element['kind']} doesn't join: pick a wall, floor, roof, sweep, "
                        "ceiling, column, balcony or stair.", error=True)  # fmt: skip
                return
            self.first = element["id"]
            self.prompt()
            return
        action = {"join_geometry": model_joins.joined, "unjoin_geometry": model_joins.unjoined,
                  "switch_join_order": model_joins.switched}[self.kind]  # fmt: skip
        first, self.first = self.first, None
        try:
            records = action(self.session.project["elements"], first, element["id"])
        except ValueError as exc:
            message(str(exc), error=True)
            self.prompt()
            return
        if not records:
            message(f"{first} already cuts {element['id']}.")
            self.prompt()
            return
        self.session.edit(records, (), f"{self.title}: {first} and {element['id']}",
                          lambda ok, text: message(text, error=not ok))  # fmt: skip
        self.prompt()

    def escape(self):
        if self.first is not None:
            self.first = None
            self.prompt()
        else:
            self.finish()


class WallJoinsTool(Tool):
    """Revit's Wall Joins: click a corner where two walls meet to set its join to the Options
    Bar's configuration: Butt, Miter, Disallow Join or Auto. Butt on a butt joint swaps the
    wall that runs through, as Revit's Next. Esc to finish."""

    choice_label = "Configuration"
    choice_name = "how"
    choices = placing.JOIN_CHOICES

    def __init__(self, session, view, kind):
        self.how = "butt"  # Revit's default join
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message(
            "Wall Joins: click a corner where two walls meet. Butt again swaps the wall that "
            "runs through."
        )

    def corner_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.join_corner(self.walls(), point, 2 * self.tolerance(position))

    def move(self, position):
        found = self.corner_at(position)
        if found is None:
            self.draw([])
            return
        (x, y), (a, _), (b, _) = found
        r = max(a["thickness_mm"], b["thickness_mm"])  # Revit's square round the join
        square = [(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r), (x - r, y - r)]
        how, butting = placing.join_of(found)
        label = how.title() if butting is None else f"Butt: {butting} butts"
        self.draw([square], [((x, y + 1.5 * r), label)])

    def click(self, position):
        found = self.corner_at(position)
        if found is None:
            message("Click near a corner where two walls meet end to end.", error=True)
            return
        try:
            records = placing.joined_as(found, self.how)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        a, b = (r["id"] for r in records)
        done = placing.join_of((found[0], *zip(records, (found[1][1], found[2][1]), strict=True)))
        what = done[0] if done[1] is None else f"butt, {done[1]} butting"
        self.session.edit(
            records,
            (),
            f"Wall Joins {a}/{b}",
            lambda ok, text: message(
                f"The corner of {a} and {b}: {what}." if ok else text, error=not ok
            ),
        )
        self.draw([])


class AttachTool(Tool):
    """Revit's Attach Top/Base and Detach Top/Base for walls: the walls selected, or clicked
    one by one, then a click on the roof, floor or sweep over them. Attached, a wall is capped
    by it and raised to reach it, so a partition or knee wall follows the slope; detached, it
    goes back to its level's height. With Base on the Options Bar (Revit's Attach Wall: Base,
    kept between uses) the walls' bases attach to the floor, roof or sweep under them instead,
    lowered to reach it. Esc to finish."""

    check_label, check_name = "Base", "attach_base"

    @property
    def attach_base(self):
        return _state.get("attach_base", False)

    @attach_base.setter
    def attach_base(self, on):
        _state["attach_base"] = on
        self.prompt()

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        import tetragon_live

        chosen = set(tetragon_live.FreeCADView().selected_ids(session.doc_name))
        self.walls = [e for e in session.project["elements"]
                      if e["id"] in chosen and e["kind"] == "wall"]  # fmt: skip

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        end = "bases" if self.attach_base else "tops"
        verb = f"attach their {end} to" if self.kind == "attach" else f"detach their {end} from"
        if self.walls:
            ids = ", ".join(w["id"] for w in self.walls)
            message(f"{len(self.walls)} walls ({ids}): click the roof, floor or sweep to {verb}.")
        else:
            message(f"Click the walls, then the roof, floor or sweep to {verb}.")

    def move(self, position):
        self.draw([[w["start"], w["end"]] for w in self.walls])

    def click(self, position):
        element = element_at(self, position)
        if element is None:
            message(
                "Click on a wall, or on the roof, floor or sweep over or under them.", error=True
            )
            return
        if element["kind"] == "wall":
            ids = [w["id"] for w in self.walls]
            if element["id"] in ids:
                self.walls = [w for w in self.walls if w["id"] != element["id"]]
            else:
                self.walls.append(element)
            self.move(position)
            self.prompt()
            return
        if not self.walls:
            message("Click the walls first.", error=True)
            return
        storeys = self.session.project["storeys"]
        try:
            base = self.attach_base
            if self.kind == "attach":
                attached = placing.attached_bases if base else placing.attached_tops
                records = attached(self.walls, element, storeys)
            else:
                detached = placing.detached_bases if base else placing.detached_tops
                records = detached(self.walls, element, storeys)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        if not records:
            message(f"None of these walls is attached to {element['id']}.", error=True)
            return
        what = "attached to" if self.kind == "attach" else "detached from"
        text = f"{len(records)} walls {what} {element['id']}."
        self.session.edit(
            records,
            (),
            f"{'Attach' if self.kind == 'attach' else 'Detach'} "
            f"{'Base' if self.attach_base else 'Top'} {element['id']}",
            lambda ok, out: message(text if ok else out, error=not ok),
        )
        self.walls = []
        self.draw([])
        self.prompt()

    def escape(self):
        if self.walls:
            self.walls = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class BoundaryTool(Tool):
    """Revit's Edit Boundary (a floor or a ceiling) and Edit Footprint (a roof by footprint):
    the selected floor, ceiling or roof, or the one clicked, shows its boundary with a square at each corner and a
    plus at each edge's middle. Click a corner, then where it goes; click a plus to add a
    corner there and place it; with Remove Vertex ticked, a click on a corner removes it.
    Enter (or Finish) saves the boundary in one edit; Esc cancels the edit."""

    check_label, check_name = "Remove Vertex", "removing"

    def __init__(self, session, view, kind):
        self.target, self.points, self.edges, self.picked = None, [], [], None
        self.removing = False
        super().__init__(session, view, kind)
        import tetragon_live

        chosen = tetragon_live.FreeCADView().selected_ids(session.doc_name)
        for element in session.project["elements"]:
            if element["id"] in chosen:
                try:
                    self.start_on(element)
                    break
                except ValueError:
                    continue

    def types(self):
        return []

    def default_template(self):
        return None

    def start_on(self, element):
        self.points, self.edges = placing.boundary(element)
        self.target, self.picked = element, None
        try:  # the floor's or roof's own level, so the sketch draws there
            self.level = element["storey"]
        except KeyError:
            pass

    def check_set(self):
        self.picked = None
        self.prompt()

    def prompt(self):
        if self.target is None:
            message("Edit Boundary: click a floor, a ceiling or a roof by footprint.")
        elif self.picked is not None:
            message("Edit Boundary: click where the corner goes. Esc leaves it.")
        elif self.removing:
            message("Edit Boundary: click a corner to remove it; Enter finishes, Esc cancels.")
        else:
            message(
                "Edit Boundary: click a corner to move it, or a + to add one; Enter finishes, "
                "Esc cancels."
            )

    def marks(self, size):
        lines = [[*self.points, self.points[0]]]
        for x, y in self.points:
            lines.append([(x - size, y - size), (x + size, y - size), (x + size, y + size),
                          (x - size, y + size), (x - size, y - size)])  # fmt: skip
        for (x, y), (u, v) in zip(self.points, self.points[1:] + self.points[:1], strict=True):
            lines += cross(((x + u) / 2, (y + v) / 2), size)
        return lines

    def nearest(self, point, tolerance):
        """("vertex", index) or ("edge", index) under the point, or None."""
        best = None
        for i, p in enumerate(self.points):
            d = math.dist(p, point)
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, "vertex", i)
        if best is None:
            for i, (p, q) in enumerate(
                zip(self.points, self.points[1:] + self.points[:1], strict=True)
            ):
                d = math.dist(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), point)
                if d <= tolerance and (best is None or d < best[0]):
                    best = (d, "edge", i)
        return None if best is None else best[1:]

    def move(self, position):
        if self.target is None:
            self.draw([])
            return
        size = self.tolerance(position) / 2
        if self.picked is not None:
            point = self.snapped(position)
            if point is None:
                return
            shown = list(self.points)
            shown[self.picked] = point
            self.draw([[*shown, shown[0]]])
            return
        self.draw(self.marks(size))

    def click(self, position):
        if self.target is None:
            element = element_at(self, position)
            try:
                if element is None:
                    raise ValueError("Click a floor, a ceiling or a roof by footprint.")
                self.start_on(element)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.move(position)
            self.prompt()
            return
        if self.picked is not None:
            point = self.snapped(position)
            if point is None:
                return
            self.points[self.picked] = (float(point[0]), float(point[1]))
            self.picked = None
            self.move(position)
            self.prompt()
            return
        point = self.plan_point(position)
        found = None if point is None else self.nearest(point, 1.5 * self.tolerance(position))
        if found is None:
            message("Click a corner or a + on the boundary.", error=True)
            return
        what, index = found
        try:
            if what == "vertex" and self.removing:
                self.points, self.edges = placing.vertex_removed(self.points, self.edges, index)
            elif what == "vertex":
                self.picked = index
            else:
                (x, y), (u, v) = self.points[index], self.points[(index + 1) % len(self.points)]
                self.points, self.edges = placing.vertex_inserted(
                    self.points, self.edges, index, ((x + u) / 2, (y + v) / 2)
                )
                self.picked = index + 1
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.move(position)
        self.prompt()

    def enter(self):
        if self.target is None:
            return
        try:
            record = placing.boundary_edited(self.target, self.points, self.edges)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        if self.pinned([record]):
            return
        name = self.target.get("name") or self.target["id"]
        label = "Edit Footprint" if self.target["kind"] == "roof" else "Edit Boundary"
        self.session.edit(
            [record], (), f"{label} {name}",
            lambda ok, text: message(f"{label}: {name} saved." if ok else text, error=not ok),
        )  # fmt: skip
        self.target, self.picked = None, None
        self.draw([])
        self.finish()

    def escape(self):
        if self.picked is not None:
            self.picked = None
            self.prompt()
            return
        self.target = None  # Revit's Cancel Edit Mode: nothing is saved
        self.finish()


class SectionTool(Tool):
    """Revit's Section: draw its line in a plan; the view looks to the left of the line as
    drawn, and opens once saved."""

    def __init__(self, session, view, kind):
        self.points = []
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        step = "the section line's start" if not self.points else "its end"
        message(f"Section: click {step}.")

    def move(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if self.points:
            self.rubber_band(self.points[0], point)
        else:
            self.draw(cross(point))

    def click(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.points = [point]
            self.prompt()
            return
        try:
            drawing = placing.section(self.session.project, self.points[0], point)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        session = self.session

        def done(ok, text):
            message(text, error=not ok)
            if ok:
                import FreeCAD as App
                import tetragon_views

                saved = next(d for d in session.project["drawings"] if d["id"] == drawing["id"])
                tetragon_views.open_drawing(
                    App.getDocument(session.doc_name), saved, session.project
                )

        self.session.edit((), (), f"{drawing['title']}", done, drawings=[drawing])
        self.finish()

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class ElevationTool(Tool):
    """Revit's Elevation: in a plan, its marker follows the cursor, its arrow turned to the
    side of the building it would look at; a click places it, and its view opens."""

    MARKER_PIXELS = 14  # the marker's circle on screen

    def __init__(self, session, view, kind):
        self.box = None
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def ready(self):
        import FreeCAD as App

        if abs(self.view.getViewDirection()[2]) < 0.99:
            message("Place elevations in a floor plan.", error=True)
            return False
        doc = App.getDocument(self.session.doc_name)
        boxes = [
            o.Shape.BoundBox
            for o in doc.Objects
            if hasattr(o, "TetragonId") and hasattr(o, "Shape") and not o.Shape.isNull()
        ]
        if not boxes:
            message("The model has nothing to look at yet.", error=True)
            return False
        self.box = (
            min(b.XMin for b in boxes),
            min(b.YMin for b in boxes),
            max(b.XMax for b in boxes),
            max(b.YMax for b in boxes),
        )
        return True

    def prompt(self):
        message("Elevation: click where to look at the building from.")

    def marker(self, position):
        point = self.plan_point(position)
        if point is None:
            return None, None
        x, y = position
        # Whole pixels: View3D's getPoint takes no fractions.
        pixels = round(self.MARKER_PIXELS * view_tools.screen_scale(self.view))
        size = math.dist(tuple(self.view.getPoint(x, y)), tuple(self.view.getPoint(x + pixels, y)))
        look = placing.elevation_facing(self.box, point)
        return point, view_tools.elevation_marker(point, look, size)

    def move(self, position):
        point, lines = self.marker(position)
        if point is not None:
            self.draw(lines)

    def click(self, position):
        point, _ = self.marker(position)
        if point is None:
            return
        drawing = placing.elevation(self.session.project, point, self.box)
        self.draw([])
        session = self.session

        def done(ok, text):
            message(text, error=not ok)
            if ok:
                import FreeCAD as App
                import tetragon_views

                saved = next(d for d in session.project["drawings"] if d["id"] == drawing["id"])
                tetragon_views.open_drawing(
                    App.getDocument(session.doc_name), saved, session.project
                )

        self.session.edit((), (), drawing["title"], done, drawings=[drawing])
        self.finish()


class GridTool(Tool):
    """Revit's Grid (GR): click its start, then its end, in a plan. It is named on from the
    last grid (1, 2, 3; A, B, C), and the tool stays on for the next, as in Revit."""

    def __init__(self, session, view, kind):
        self.points = []
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        from tetragon.grids import next_name

        name = next_name(self.session.project.get("grids", []))
        step = "its start" if not self.points else "its end"
        message(f"Grid {name}: click {step}.")

    def move(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if self.points:
            self.rubber_band(self.points[0], point)
        else:
            self.draw(cross(point))

    def click(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is not None:
            self.place(point)

    def anchor(self):
        return self.points[0] if self.points else None

    def place(self, point):
        from tetragon.grids import next_name

        if not self.points:
            self.points = [point]
            self.prompt()
            return
        start = self.points[0]
        if math.dist(start, point) < 100:
            message("A grid's ends must be at least 100 mm apart.", error=True)
            return
        existing = self.session.project.get("grids", [])
        grid = {
            "id": placing.new_id(existing, "grid"),
            "name": next_name(existing),
            "start": [float(start[0]), float(start[1])],
            "end": [float(point[0]), float(point[1])],
        }
        self.points = []
        self.draw([])

        def done(ok, text):
            message(text, error=not ok)
            if ok and _state["tool"] is self:
                self.prompt()

        self.session.edit((), (), f"Grid {grid['name']}", done, grids=[grid])

    def escape(self):
        if self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()


class RoomTool(Tool):
    """Revit's Room (RM): point inside walls to see the room a click would place, its outline
    at their faces and its area; click to place it, named on (Room 1, Room 2, …), numbered on
    from the last room's number (1, 2, …; 101, 102, …) and tagged where clicked. One room per space, as Revit places them; the tool stays on. The spaces are
    the room audit's (tetragon.room_audit.RoomRegions), so a placed room passes it; they are
    worked out once for the level's walls as they stand."""

    def __init__(self, session, view, kind):
        self.regions = {}
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        rooms = self.session.project.get("rooms", [])
        name, number = placing.next_room_name(rooms), placing.next_room_number(rooms)
        message(f"{name} (number {number}): click inside walls to place it.")

    def region(self, position):
        """(point, outline, why): the space under the cursor, or None and why no room fits."""
        import json

        from tetragon.room_audit import RoomRegions

        point = self.plan_point(position)
        if point is None:
            return None, None, "Place rooms in a plan"
        walls = [e for e in self.session.project["elements"] if e["kind"] == "wall"]
        separators = self.session.project.get("room_separators", [])
        key = (
            self.level,
            json.dumps([w for w in walls if w["storey"] == self.level]),
            json.dumps([s for s in separators if s["storey"] == self.level]),
        )
        if key not in self.regions:
            self.regions = {key: RoomRegions(self.session.project, self.level)}
        try:
            return point, self.regions[key].at(point), None
        except ValueError as exc:
            return point, None, str(exc)

    def move(self, position):
        from tetragon.view_tools import polygon_area

        point, outline, _ = self.region(position)
        if outline is None:
            self.draw([])
            return
        area = polygon_area(outline) / 1e6
        self.draw([[tuple(p) for p in outline + outline[:1]]], [(point, f"{area:.1f} m²")])

    def click(self, position):
        point, outline, why = self.region(position)
        if outline is None:
            message(f"{why}.", error=True)
            return
        rooms = self.session.project.get("rooms", [])
        there = placing.room_in(rooms, self.level, outline)
        if there is not None:
            message(f"{there['name']} is in this space already: one room per space.", error=True)
            return
        name = placing.next_room_name(rooms)
        room = {
            "id": placing.new_id(rooms, "room"),
            "name": name,
            "number": placing.next_room_number(rooms),
            "storey": self.level,
            "outline": outline,
            "label_position": [round(point[0], 1), round(point[1], 1)],
        }
        self.draw([])

        def done(ok, text):
            message(text, error=not ok)
            if ok and _state["tool"] is self:
                self.prompt()

        self.session.edit((), (), name, done, rooms=[room])


class CeilingTool(PolygonSketch, RoomTool):
    """Revit's Ceiling (Architecture › Build), as its Automatic Ceiling: point inside walls to
    see the ceiling a click would place over the room they bound (the room audit's space, as
    Room's, at the walls' faces); its type in the Type Selector (the project's, then Revit's
    plasterboard and acoustic tile ceilings), its underside's height above the level in the
    Options Bar. Each click places one, until Esc; a room with a ceiling gets no second. With
    Sketch ticked, Revit's Sketch Ceiling: its boundary point by point, the first point again
    or Enter finishing it, Esc dropping it."""

    value_label, value_name = "Height Offset", "height"
    check_label, check_name = "Sketch", "sketching"
    draw_modes = ("line", "rectangle")
    sketch = True

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.sketching, self.points = False, []
        self.shape = "line"
        record = self.template_record() or {}
        self.height = float(
            record.get("height_mm") or placing.DEFAULT_TYPES["ceiling"]["height_mm"]
        )

    @property
    def draw_mode(self):
        return self.shape if self.sketching else None

    @draw_mode.setter
    def draw_mode(self, mode):
        self.sketching = True
        self.shape = mode

    def drawing_changed(self):
        self.points = []
        super().drawing_changed()

    def types(self):
        return Tool.types(self)

    def default_template(self):
        return Tool.default_template(self)

    def check_set(self):
        """Sketch was ticked or cleared: start again."""
        self.drawing_changed()

    def prompt(self):
        if not self.sketching:
            message("Ceiling: click inside walls to place one over the room they bound; Esc ends.")
        elif self.shape == "rectangle":
            corner = "the first corner" if not self.points else "the opposite corner"
            message(f"Sketch Ceiling, Rectangle: click {corner}.")
        elif not self.points:
            message("Sketch Ceiling: click the boundary's first point.")
        else:
            message(
                "Sketch Ceiling: click the next point; the first point or Enter finishes, Esc "
                "drops it."
            )

    def move(self, position):
        if self.sketching:
            if self.shape == "rectangle" and self.points:
                point = self.snapped(position, self.points[0])
                if point is None:
                    return
                try:
                    self.draw([placing.rectangle(self.points[0], point)])
                except ValueError:
                    self.draw(cross(point))
                return
            self.sketch_move(position)
            return
        _, outline, _ = self.region(position)
        self.draw([[tuple(p) for p in outline + outline[:1]]] if outline else [])

    def enter(self):
        if not self.sketching:
            return
        try:
            record = placing.ceiling(
                self.known(), self.level, self.points, self.template_record(), self.height
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points = []
        self.draw([])
        self.save(record, f"Ceiling {record['id']}")
        self.prompt()

    def escape(self):
        if self.sketching and self.points:
            self.points = []
            self.draw([])
            self.prompt()
        else:
            self.finish()

    def click(self, position):
        if self.sketching:
            if self.shape == "rectangle" and self.points:
                point = self.snapped(position, self.points[0])
                if point is None:
                    return
                try:
                    self.points = placing.rectangle(self.points[0], point)[:4]
                except ValueError as exc:
                    message(str(exc), error=True)
                    return
                self.enter()
                return
            if self.sketch_click(position):
                self.enter()
            return
        _, outline, why = self.region(position)
        if outline is None:
            message(f"{why}.", error=True)
            return
        known = self.known()
        ceilings = [e for e in known if e["kind"] == "ceiling"]
        there = placing.room_in(ceilings, self.level, outline)
        if there is not None:
            message(f"This room has a ceiling already ({there['id']}).", error=True)
            return
        record = placing.ceiling(known, self.level, outline, self.template_record(), self.height)
        self.save(record, f"Ceiling {record['id']}")


class SeparatorTool(Tool):
    """Revit's Room Separator (Architecture › Room & Area): in a plan, click the start, then
    each end; the lines chain until Esc, as with Revit's Chain on. Each bounds rooms where no
    wall does, as between an open kitchen and its living room (tetragon.room_audit)."""

    def __init__(self, session, view, kind):
        self.start_point = None
        self.placed = []  # sent, not saved yet: their ids are taken
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.start_point is None:
            message("Room Separator: click the start point.")
        else:
            message("Room Separator: click the end point. Esc ends the chain.")

    def move(self, position):
        point = self.snapped(position, self.start_point)
        if point is None:
            return
        if self.start_point is None:
            self.draw(cross(point))
        else:
            self.rubber_band(self.start_point, point)

    def click(self, position):
        point = self.snapped(position, self.start_point)
        if point is not None:
            self.place(point)

    def anchor(self):
        return self.start_point

    def place(self, point):
        if self.start_point is None:
            self.start_point = point
            self.prompt()
            return
        start = self.start_point
        if math.dist(start, point) < 10:
            message("A room separator's ends must be at least 10 mm apart.", error=True)
            return
        existing = self.session.project.get("room_separators", []) + self.placed
        record = {
            "id": placing.new_id(existing, "separator"),
            "storey": self.level,
            "start": [float(start[0]), float(start[1])],
            "end": [float(point[0]), float(point[1])],
        }
        self.placed.append(record)

        def done(ok, text):
            if record in self.placed:
                self.placed.remove(record)
            message(text, error=not ok)

        self.session.edit((), (), "Room Separator", done, room_separators=[record])
        self.start_point = point
        self.prompt()

    def escape(self):
        if self.start_point is not None:
            self.start_point = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class PickLevelTool(Tool):
    """Revit's Paste ▸ Aligned to Picked Level: click a level's line in a section or elevation,
    and the clipboard's elements stand in the same place on that level
    (tetragon_view.paste_aligned_to_levels)."""

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message("Paste Aligned to Picked Level: click a level's line in a section or elevation.")

    def picked(self, position):
        """The level whose line is under the cursor, or None (and why not)."""
        if abs(self.view.getViewDirection()[2]) > 0.5:
            return None, "Pick the level in a section or elevation."
        x, y = position
        height = self.view.getPoint(x, y)[2]
        level = placing.level_at(self.session.project, height, self.tolerance(position))
        return level, None if level else "Click on a level's line."

    def move(self, position):
        level, why = self.picked(position)
        message(f"Paste on {level['name']}: click." if level else why, error=level is None)

    def click(self, position):
        import tetragon_live
        import tetragon_view

        level, why = self.picked(position)
        if level is None:
            message(why, error=True)
            return
        self.finish()
        view = tetragon_live.FreeCADView()

        def choose(_, levels):
            if level["id"] in {s["id"] for s in levels}:
                return [level["id"]]
            view.message(f"The clipboard's elements are on {level['name']} already.")
            return []

        tetragon_view.paste_aligned_to_levels(view, choose, "Paste Aligned to Picked Level")


class LevelTool(Tool):
    """Revit's Level (LL): click at its height in a section or elevation. It is named as
    Revit names a new level, and the model is rebuilt for it. Make Plan View, on by default as
    in Revit, adds its floor plan."""

    check_label, check_name = "Make Plan View", "make_plan"

    def __init__(self, session, view, kind):
        self.make_plan = True
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message("Level: click at the new level's height in a section or elevation.")

    def height(self, position):
        direction = self.view.getViewDirection()
        if abs(direction[2]) > 0.5:
            return None
        x, y = position
        # Levels are round heights: snap to 50 mm, past a click's pixel or two.
        return round(self.view.getPoint(x, y)[2] / LEVEL_SNAP_MM) * LEVEL_SNAP_MM

    def move(self, position):
        pass

    def click(self, position):
        z = self.height(position)
        if z is None:
            message("Place levels in a section or elevation view.", error=True)
            return
        project = self.session.project
        try:
            level = placing.level(project, z)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        plans = []
        if self.make_plan:
            with_level = {**project, "storeys": [*project["storeys"], level]}
            plans = [placing.floor_plan(with_level, level["id"])]
        self.session.edit(
            (),
            (),
            f"{level['name']} at {z / 1000:+.2f}",
            lambda ok, text: message(text, error=not ok),
            storeys=[level],
            drawings=plans,
        )
        self.finish()


class RotateTool(SelectionTool):
    """Revit's Rotate (RO): click the centre, then a start ray and an end ray (snapped to 15°);
    or type the angle in the Options Bar once the centre is set."""

    verb = "rotate"
    value_label, value_name = "Angle", "angle"
    check_label, check_name = "Copy", "copy"

    def __init__(self, session, view, kind):
        self.angle = None
        self.copy = False  # Revit's Rotate moves the selection unless Copy is ticked
        super().__init__(session, view, kind)

    def prompt(self):
        steps = ("the centre of rotation", "the start ray", "the end ray")
        message(f"Rotate {self.count()}: click {steps[len(self.points)]}, or type the angle.")

    def move(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
        elif len(self.points) == 1:
            self.rubber_band(self.points[0], point)
        else:
            centre, start = self.points
            self.draw([[start, centre, point]], [(point, f"{self.between(point):.0f}°")])

    def between(self, end):
        (cx, cy), (sx, sy) = self.points
        a = math.degrees(math.atan2(end[1] - cy, end[0] - cx) - math.atan2(sy - cy, sx - cx))
        a = (a + 180) % 360 - 180
        nearest = round(a / placing.ANGLE_STEP_DEG) * placing.ANGLE_STEP_DEG
        return nearest if abs(a - nearest) <= placing.ANGLE_SNAP_DEG else round(a, 1)

    def click(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if len(self.points) < 2:
            self.points.append(point)
            self.prompt()
            return
        self.rotate(self.between(point))

    def value_set(self):
        if self.points and self.angle is not None:
            self.rotate(self.angle)

    def enter(self):
        self.value_set()

    def rotate(self, degrees):
        if self.copy:
            records = placing.rotated_copies(self.known(), self.ids, self.points[0], degrees)
            self.commit(records, f"Rotated copies of {self.count()} {degrees:g}°")
            return
        records = placing.rotated_all(
            self.session.project["elements"], self.ids, self.points[0], degrees
        )
        self.commit(records, f"Rotated {self.count()} {degrees:g}°")


class MirrorTool(SelectionTool):
    """Revit's Mirror - Draw Axis (DM): two clicks draw the axis. Copy is on by default, as in
    Revit; off, the selection itself is mirrored."""

    verb = "mirror"
    check_label, check_name = "Copy", "copy"

    def __init__(self, session, view, kind):
        self.copy = True
        super().__init__(session, view, kind)

    def prompt(self):
        step = "the axis's first point" if not self.points else "the axis's second point"
        message(f"Mirror {self.count()}: click {step}.")

    def move(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if self.points:
            self.rubber_band(self.points[0], point)
        else:
            self.draw(cross(point))

    def click(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.points = [point]
            self.prompt()
            return
        try:
            records = placing.mirrored_all(
                self.known(), self.ids, self.points[0], point, copy=self.copy
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.commit(records, f"Mirrored {self.count()}")


class ArrayTool(SelectionTool):
    """Revit's linear Array (AR) on the selection: click the start point, then the end. Number
    counts the members, the selection the first; Move To: 2nd puts the second member at the
    end point, Last puts the last there and spaces the others between. Each member is a copy
    of its own: Tetragon has no groups, so Revit's Group and Associate isn't offered."""

    verb = "array"
    value_label, value_name = "Number", "number"
    choice_label, choice_name = "Move To", "last"
    choices = (("2nd", False), ("Last", True))

    def __init__(self, session, view, kind):
        self.number = 2.0
        self.last = False
        super().__init__(session, view, kind)

    def prompt(self):
        step = "the start point" if not self.points else "the end point"
        message(f"Array {self.count()}: click {step}.")

    def step(self, point):
        (x, y), n = self.points[0], max(2, int(self.number or 2))
        dx, dy = point[0] - x, point[1] - y
        return (dx / (n - 1), dy / (n - 1)) if self.last else (dx, dy)

    def move(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
            return
        (x, y), (dx, dy) = self.points[0], self.step(point)
        n = max(2, int(self.number or 2))
        marks = [line for i in range(1, n) for line in cross((x + dx * i, y + dy * i), 100)]
        self.rubber_band(self.points[0], point, marks)

    def click(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.points = [point]
            self.prompt()
            return
        dx, dy = point[0] - self.points[0][0], point[1] - self.points[0][1]
        try:
            records = placing.arrayed(
                self.known(), self.ids, dx, dy, self.number or 0, last=self.last
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.commit(records, f"Arrayed {self.count()}, {int(self.number)} members")


class MirrorPickTool(SelectionTool):
    """Revit's Mirror - Pick Axis (MM): click a line, a wall's face or centre line, a door's or
    window's jamb or a grid, and the selection is mirrored about it. Copy is on by default, as
    in Revit."""

    verb = "mirror"
    check_label, check_name = "Copy", "copy"
    title = "Mirror - Pick Axis"

    def __init__(self, session, view, kind):
        self.copy = True
        super().__init__(session, view, kind)

    def prompt(self):
        message(f"Mirror {self.count()}: click the line to mirror about.")

    def line_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.line_near(
            self.session.project["elements"], point, self.tolerance(position), self.level,
            "faces", self.session.project.get("grids", []),
        )[1]  # fmt: skip

    def move(self, position):
        line = self.line_at(position)
        self.draw([list(line)] if line is not None else [])

    def click(self, position):
        line = self.line_at(position)
        if line is None:
            message("Click on a wall's face, a door's or window's edge or a grid.", error=True)
            return
        try:
            records = placing.mirrored_all(self.known(), self.ids, *line, copy=self.copy)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.commit(records, f"Mirrored {self.count()}")


class RadialArrayTool(SelectionTool):
    """Revit's radial Array: click the centre, then a start ray and an end ray (snapped to
    15°); Number counts the members, the selection the first; Move To: Last, Revit's default,
    puts the last at the end ray and spaces the others between (a full turn spaces them round
    it), 2nd the second. Each member is a copy of its own, as the linear Array's."""

    verb = "array"
    title = "Radial Array"
    value_label, value_name = "Number", "number"
    choice_label, choice_name = "Move To", "last"
    choices = (("Last", True), ("2nd", False))

    def __init__(self, session, view, kind):
        self.number = 4.0
        self.last = True
        super().__init__(session, view, kind)

    def prompt(self):
        steps = ("the centre", "the start ray", "the end ray")
        message(f"Radial Array {self.count()}: click {steps[len(self.points)]}.")

    between = RotateTool.between

    def move(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
        elif len(self.points) == 1:
            self.rubber_band(self.points[0], point)
        else:
            centre, start = self.points
            self.draw([[start, centre, point]], [(point, f"{self.between(point):.0f}°")])

    def click(self, position):
        point = self.snapped(position, self.points[0] if self.points else None)
        if point is None:
            return
        if len(self.points) < 2:
            self.points.append(point)
            self.prompt()
            return
        degrees = self.between(point)
        if abs(degrees) < 0.01:  # back where the start ray began: once round
            degrees = 360.0
        try:
            records = placing.arrayed_radial(
                self.known(), self.ids, self.points[0], degrees, self.number or 0, self.last
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.commit(records, f"Radial array of {self.count()}, {int(self.number)} members")


class TrimSingleTool(Tool):
    """Revit's Trim/Extend Single Element and Trim/Extend Multiple Elements: click the boundary
    (a wall's face or centre line, a door's or window's jamb or a grid), then the part of a wall
    to keep: it is trimmed or extended to where its centre line meets the boundary. Single
    picks a new boundary after each wall; Multiple keeps it for every wall clicked, until Esc.
    """

    def __init__(self, session, view, kind):
        self.boundary = None
        super().__init__(session, view, kind)

    @property
    def title(self):
        return "Trim/Extend " + ("Multiple Elements" if self.kind == "trim_multiple" else
                                 "Single Element")  # fmt: skip

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.boundary is None:
            message(f"{self.title}: click the boundary to trim or extend to.")
        else:
            message(f"{self.title}: click the part of a wall to keep. Esc for another boundary.")

    def line_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.line_near(
            self.session.project["elements"], point, self.tolerance(position), self.level,
            "faces", self.session.project.get("grids", []),
        )[1]  # fmt: skip

    def move(self, position):
        line = self.line_at(position) if self.boundary is None else None
        lines = [list(self.boundary)] if self.boundary is not None else []
        if line is not None:
            lines.append(list(line))
        self.draw(lines)

    def click(self, position):
        if self.boundary is None:
            line = self.line_at(position)
            if line is None:
                message("Click on a wall's face, a door's or window's edge or a grid.", error=True)
                return
            self.boundary = line
            self.draw([list(line)])
            self.prompt()
            return
        wall = element_at(self, position)
        point = self.plan_point(position)
        if wall is None or wall["kind"] != "wall" or point is None:
            message("Click on a wall, on the part to keep.", error=True)
            return
        try:
            records = placing.extended_to(
                self.session.project["elements"], wall, self.boundary, point
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        if self.pinned(records):  # Revit's Pin: a pinned wall keeps its ends
            return
        name = wall.get("name") or wall["id"]
        self.session.edit(
            records, (), f"Trim/Extend {name}", lambda ok, text: message(text, error=not ok)
        )
        if self.kind != "trim_multiple":
            self.boundary = None
            self.draw([])
        self.prompt()

    def escape(self):
        if self.boundary is not None:
            self.boundary = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class SplitTool(Tool):
    """Revit's Split Element (SL): click a wall, sweep or gutter where it is to be cut; the part
    beyond the cut becomes an element of its own, with the doors and windows standing in it.
    With Delete Inner Segment, two clicks on one element take out the part between them. The
    cut snaps to the ends of walls joined to a wall, and to the grid; the tool stays on."""

    check_label, check_name = "Delete Inner Segment", "inner"

    def __init__(self, session, view, kind):
        self.inner = False
        self.first = None  # Delete Inner Segment's first pick: (element, point)
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.first is None:
            message("Split Element: click a wall, sweep or gutter where to split it.")
        else:
            message(
                f"Delete Inner Segment: click the other end of the part of "
                f"{self.first[0]['id']} to delete."
            )

    def cut_at(self, position):
        """(element, plan point to cut at, the pick's height) under the cursor."""
        element, point = pick_at(self, position)
        if element is None or element["kind"] not in placing.SPLIT_KINDS:
            return None, None, None
        if self.first is not None and element["id"] != self.first[0]["id"]:
            return None, None, None
        plan = (point[0], point[1])
        if element["kind"] == "wall":
            others = [
                e
                for e in self.session.project["elements"]
                if e["kind"] == "wall" and e["storey"] == element["storey"]
                and e["id"] != element["id"]
            ]  # fmt: skip
            plan, _ = placing.snap(
                plan, others, self.tolerance(position), faces=False, extend=False
            )
        return element, plan, point[2]

    def move(self, position):
        element, point, z = self.cut_at(position)
        lines, labels = [], []
        if self.first is not None:
            lines += cross(self.first[1], 120)
        if element is not None:
            try:
                mark, before, after = placing.split_mark(element, point)
            except ValueError:
                mark = None
            if mark is not None:
                lines += cross(mark, 120)
                labels.append((mark, f"{before:.0f} | {after:.0f}"))
        self.draw(lines, labels, z)

    def click(self, position):
        if not self.session.can_edit():
            message("Wait for the last edit to be saved.", error=True)
            return
        element, point, _ = self.cut_at(position)
        if element is None:
            what = self.first[0]["id"] if self.first else "a wall, sweep or gutter"
            message(f"Click on {what}.", error=True)
            return
        if self.inner and self.first is None:
            try:
                placing.split_mark(element, point)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.first = (element, point)
            self.prompt()
            return
        pick, until = (point, None) if self.first is None else (self.first[1], point)
        self.first = None
        self.draw([])
        project = self.session.project
        try:
            records, removed, drawings = placing.split(
                project["elements"], element["id"], pick, until, project.get("drawings", [])
            )
        except ValueError as exc:
            message(str(exc), error=True)
            self.prompt()
            return
        if self.pinned(records, removed):
            self.prompt()
            return
        label = f"Split {element.get('name') or element['id']}"
        self.session.edit(
            records,
            removed,
            label,
            lambda ok, text: message(text, error=not ok),
            drawings=drawings,
        )
        self.prompt()

    def escape(self):
        if self.first is not None:
            self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class OffsetTool(Tool):
    """Revit's Offset (OF), numerically: over a wall, the Options Bar's distance shows toward
    the face the cursor is on; a click copies the wall there (Copy, on as in Revit) or moves
    it, its joined walls following. The tool stays on for the next wall."""

    value_label, value_name = "Offset", "distance"
    check_label, check_name = "Copy", "copy"

    def __init__(self, session, view, kind):
        self.distance = 1000.0
        self.copy = True
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        verb = "copy" if self.copy else "move"
        message(f"Offset: click a wall's face to {verb} it {self.distance:g} mm that way.")

    def value_set(self):
        self.prompt()

    def offset_at(self, position):
        """(wall, its offset records) under the cursor, or (None, None)."""
        element, point = pick_at(self, position)
        if element is None or element["kind"] != "wall":
            return None, None
        elements = self.session.project["elements"]
        try:
            return element, placing.offset(
                elements, element["id"], point[:2], self.distance or 0, copy=self.copy
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return None, None

    def move(self, position):
        wall, records = self.offset_at(position)
        if wall is None:
            self.draw([])
            return
        moved = records[0]
        middle = midpoint(moved["start"], moved["end"])
        self.draw([[moved["start"], moved["end"]]], [(middle, f"{self.distance:g}")])

    def click(self, position):
        if not self.session.can_edit():
            message("Wait for the last edit to be saved.", error=True)
            return
        wall, records = self.offset_at(position)
        if wall is None:
            message("Click on a wall's face, on the side to offset it to.", error=True)
            return
        if self.pinned(records):
            return
        verb = "Offset a copy of" if self.copy else "Offset"
        label = f"{verb} {wall.get('name') or wall['id']} {self.distance:g} mm"
        self.session.edit(records, (), label, lambda ok, text: message(text, error=not ok))
        self.draw([])


class AlignTool(Tool):
    """Revit's Align (AL): click the reference line, a wall's face (or centre line), a door's
    or window's jamb or a grid line, then the line to bring onto it. A wall moves square to
    itself and its joined walls follow; a door or window slides along its wall; a grid moves
    square to itself. Prefer picks wall faces or centrelines, as in Revit's Options Bar; with
    Multiple Alignment the reference stays."""

    check_label, check_name = "Multiple Alignment", "multiple"
    choice_label, choice_name = "Prefer", "prefer"
    choices = (("Wall faces", "faces"), ("Wall centerlines", "centerlines"))

    def __init__(self, session, view, kind):
        self.reference = None
        self.multiple = False
        self.prefer = "faces"
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        if self.reference is None:
            message("Align: click the reference line to align to.")
        else:
            message("Align: click the line to move onto the reference. Esc for another one.")

    def line_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None, None
        return placing.line_near(
            self.session.project["elements"],
            point,
            self.tolerance(position),
            self.level,
            self.prefer,
            self.session.project.get("grids", []),
        )

    def move(self, position):
        _, line = self.line_at(position)
        lines = [list(self.reference)] if self.reference else []
        if line is not None:
            lines.append(list(line))
        self.draw(lines)

    def click(self, position):
        element, line = self.line_at(position)
        if line is None:
            message("Click on a wall's face, a door's or window's edge or a grid.", error=True)
            return
        if self.reference is None:
            self.reference = line
            self.draw([list(line)])
            self.prompt()
            return
        try:
            records = placing.aligned(
                self.session.project["elements"], self.reference, element, line
            )
        except ValueError as exc:
            message(str(exc), error=True)
            return
        grid = element["kind"] == "grid"
        name = f"Grid {element['name']}" if grid else element.get("name") or element["id"]
        if records and not grid and self.pinned(records):
            return
        if records:
            self.session.edit(
                () if grid else records,
                (),
                f"Aligned {name}",
                lambda ok, text: message(text, error=not ok),
                grids=records if grid else (),
            )
        else:
            message(f"{name} is aligned already.")
        if not self.multiple:
            self.reference = None
            self.draw([])
        self.prompt()

    def escape(self):
        if self.reference is not None:
            self.reference = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class PasteTool(Tool):
    """Revit's Paste from Clipboard (Ctrl+V): the clipboard's elements follow the cursor as
    outlines, the middle of their extent under it, and a click places copies there on the
    view's level (the Options Bar's), in one edit. On another level, a door or window copied
    without its wall goes into the wall standing where its wall would go (placing.pasted_at)."""

    def __init__(self, session, view, kind):
        import tetragon_view

        clipboard = tetragon_view._clipboard
        known = {e["id"] for e in session.project["elements"]}
        same = clipboard["doc"] == session.doc_name
        self.ids = [i for i in clipboard["ids"] if i in known] if same else []
        self.lines = placing.plan_outlines(session.project["elements"], self.ids)
        points = [p for line in self.lines for p in line]
        xs, ys = [p[0] for p in points] or [0], [p[1] for p in points] or [0]
        self.middle = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def ready(self):
        if not self.ids:
            message("Copy elements to the clipboard first (Ctrl+C).", error=True)
            return False
        levels = {e["storey"] for e in self.session.project["elements"] if e["id"] in self.ids}
        if len(levels) != 1:
            message("Copy elements of one level to paste them.", error=True)
            return False
        return True

    def prompt(self):
        count = len(self.ids)
        message(
            f"Paste {count} element{'s' if count != 1 else ''}: click where they go. Esc to cancel."
        )

    def offset(self, position):
        """How far the copies move for the cursor here, in whole grid steps; None off the plan."""
        point = self.plan_point(position)
        if point is None:
            return None
        step = placing.GRID_MM
        return tuple(round((p - m) / step) * step for p, m in zip(point, self.middle, strict=True))

    def move(self, position):
        offset = self.offset(position)
        if offset is not None:
            dx, dy = offset
            self.draw([[(x + dx, y + dy) for x, y in line] for line in self.lines])

    def click(self, position):
        offset = self.offset(position)
        if offset is None:
            message("Paste in a plan or 3D view.", error=True)
            return
        try:
            records, skipped = placing.pasted_at(
                self.session.project, self.ids, self.level, *offset
            )
        except ValueError as exc:
            message(f"{exc}.", error=True)
            return
        notes = "; ".join(f"{i}: {why}" for i, _, why in skipped)
        if not records:
            message(f"Nothing pasted: {notes}." if notes else "Nothing pasted.", error=True)
            return

        def done(ok, text):
            message(f"{text} Not pasted: {notes}." if ok and notes else text, error=not ok)

        self.session.edit(records, (), "Paste", done)
        self.finish()


class StairTool(Tool):
    """Revit's Stair, sketched run by run: click the middle of its first riser, then where the
    run ends; whole risers fill it and Revit's "N risers created, M remaining" shows. A run
    short of the top ends at a landing as deep as the stair is wide, and the next click turns
    the next run off it, straight on, left or right. The run that reaches the level above
    finishes the stair; Enter gives the current run all the risers that remain. Risers are no
    taller than 180, goings 280 (Revit's defaults); Actual Run Width sets the width. It is
    saved as one stair element (tetragon.models.Stair), which the build makes of closed
    treads, risers, stringers and landing slabs."""

    value_label, value_name = "Actual Run Width", "width"
    draw_modes = ("line", "spiral", "risers")
    draw_mode = "line"

    def __init__(self, session, view, kind):
        self.start_point = None
        self.picks = []
        self.lines = []  # Riser Lines: the riser lines sketched so far, each [left, right]
        self.width = placing.STAIR_WIDTH_MM
        self.clockwise = False
        super().__init__(session, view, kind)

    @property
    def check_label(self):
        """The Options Bar's check box: Clockwise for a spiral (it turns either way); Winders
        for runs (each quarter-turn landing a winder turn, placing.with_winders)."""
        return "Clockwise" if self.draw_mode == "spiral" else "Winders"

    @property
    def check_name(self):
        return "clockwise" if self.draw_mode == "spiral" else "winders"

    @property
    def winders(self):
        """Revit remembers the stair's turn type from one stair to the next."""
        return _state.get("stair_winders", False)

    @winders.setter
    def winders(self, on):
        _state["stair_winders"] = on

    def drawing_changed(self):
        self.start_point, self.picks, self.lines = None, [], []
        super().drawing_changed()

    @property
    def sketch(self):
        """Riser Lines is a sketch: Finish and Cancel Edit Mode on its contextual tab."""
        return self.draw_mode == "risers"

    def sketched(self):
        """The stair the riser lines sketched so far make (placing.sketched_stair): runs split
        where a landing's gap or a turn comes (placing.riser_runs), a landing between each."""
        return placing.sketched_stair(self.session.project, self.level, [],
                                      runs=placing.riser_runs(self.lines))  # fmt: skip

    def spiral(self, start):
        """The spiral stair from the clicked centre to `start` (placing.spiral_stair): the
        Actual Run Width where it leaves a post, else the radius less a 100 mm post."""
        radius = math.dist(self.start_point, start)
        width = self.width if self.width <= radius - 100 else None
        return placing.spiral_stair(self.session.project, self.level, self.start_point, start,
                                    width, self.clockwise)  # fmt: skip

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self, layout=None):
        if self.draw_mode == "risers":
            end = "left" if self.start_point is None else "right"
            message(f"Stair, Riser Lines: click riser {len(self.lines) + 1}'s {end} end, in "
                    "climbing order; Enter or Finish places the stair.")  # fmt: skip
            return
        if self.draw_mode == "spiral":
            step = "its centre" if self.start_point is None else "its first riser's outer end"
            message(f"Stair, Spiral Full-Step: click {step}. Esc to finish.")
        elif self.start_point is None:
            message("Stair: click the middle of its first riser.")
        elif layout is None:
            message("Stair: click where the run ends.")
        else:
            left = layout["risers"] - layout["placed"]
            message(
                f"Stair: {layout['placed']} risers created, {left} remaining. Click where the "
                "next run ends, or Enter to finish."
            )

    def layout(self, picks, complete):
        return placing.stair_layout(
            self.session.project, self.level, self.start_point, picks, self.width, complete
        )

    def move(self, position):
        point = self.snapped(position, self.start_point if not self.picks else self.picks[-1])
        if point is None:
            return
        if self.draw_mode == "risers":
            lines = [*self.lines, *([[self.start_point, point]] if self.start_point else [])]
            runs = placing.riser_runs(lines)
            sides = [[line[side] for line in run] for run in runs for side in (0, 1)]
            label = (f"{len(lines)} risers" + (f", {len(runs)} runs" if len(runs) > 1 else "")
                     if lines else "")  # fmt: skip
            self.draw([*lines, *(side for side in sides if len(side) > 1),
                       *(cross(point) if self.start_point is None else [])],
                      [(point, label)] if label else [])  # fmt: skip
            return
        if self.start_point is None:
            self.draw(cross(point))
            return
        if self.draw_mode == "spiral":
            from tetragon.stair_details import stair_plan

            try:
                record = self.spiral(point)
            except ValueError:
                self.rubber_band(self.start_point, point)
                return
            symbol = stair_plan(record, math.inf)
            run = record["runs"][0]
            label = f"R {run['spiral']['radius_mm']:.0f}, {run['risers']} risers"
            self.draw([*symbol["below"], symbol["walk"]], [(point, label)])
            return
        try:
            layout = self.layout([*self.picks, point], complete=False)
        except ValueError:
            self.draw([])
            return
        left = layout["risers"] - layout["placed"]
        label = f"{layout['placed']} risers created, {left} remaining"
        self.draw(placing.stair_outline(layout), [(point, label)])

    def click(self, position):
        point = self.snapped(position, self.start_point if not self.picks else self.picks[-1])
        if point is None:
            return
        if self.draw_mode == "risers":
            if self.start_point is None:
                self.start_point = point
            else:
                if math.dist(self.start_point, point) < 300:
                    message("A riser line is 300 mm or longer.", error=True)
                    return
                self.lines.append([self.start_point, point])
                self.start_point = None
            self.prompt()
            return
        if self.start_point is None:
            self.start_point = point
            self.prompt()
            return
        if self.draw_mode == "spiral":
            try:
                record = self.spiral(point)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.start_point = None
            self.draw([])
            label = f"Spiral Stair {record['id'].split('_')[-1]}"
            self.session.edit([record], (), label, lambda ok, text: message(text, error=not ok))
            self.prompt()
            return
        try:
            layout = self.layout([*self.picks, point], complete=False)
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.picks.append(point)
        if layout["placed"] >= layout["risers"]:
            self.place(layout)
        else:
            self.prompt(layout)

    def enter(self):
        if self.draw_mode == "risers":
            try:
                record = self.sketched()
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.start_point, self.lines = None, []
            self.draw([])
            label = f"Stair {record['id'].split('_')[-1]}"
            self.session.edit([record], (), label, lambda ok, text: message(text, error=not ok))
            self.prompt()
            return
        if not self.picks:
            message("Click where the first run ends.", error=True)
            return
        self.place(self.layout(self.picks, complete=True))

    def place(self, layout):
        """Save the stair as one stair element (tetragon.models.Stair), its quarter turns wound
        with Winders on."""
        self.start_point, self.picks = None, []
        self.draw([])
        record = placing.stair_record(layout)
        if self.winders and record["landings"]:
            try:
                record = placing.with_winders(record)
            except ValueError as exc:
                message(f"{exc}; placed with landings.", error=True)
        label = f"Stair {record['id'].split('_')[-1]}"
        self.session.edit([record], (), label, lambda ok, text: message(text, error=not ok))
        self.prompt()

    def escape(self):
        if self.start_point is not None or self.lines:
            self.start_point, self.picks, self.lines = None, [], []
            self.draw([])
            self.prompt()
        else:
            self.finish()


_library = {"families": None}


class LibraryTool(Tool):
    """A tool placing families from Tetragon's library (built-in and saved), through
    `tetragon instantiate-family`, which resolves and validates them."""

    kinds = ()

    def __init__(self, session, view, kind):
        self.families = []
        super().__init__(session, view, kind)
        self.load()

    def load(self):
        if _library["families"] is not None:
            self.loaded(_library["families"])
            return
        message("Loading the family library…")

        def done(code, out, err):
            from tetragon import studio as logic

            ok, data = logic.parse_cli_result(code, out, err)
            if not ok:
                message(data, error=True)
                return
            _library["families"] = data
            self.loaded(data)

        self.session.cli(["families", "--all"], done, key="library")

    def loaded(self, data):
        rows = []
        for source in ("custom", "builtins"):
            for family_id, parameters in sorted((data.get(source) or {}).items()):
                if parameters.get("kind") in self.kinds:
                    label = f"{SINGULAR[parameters['kind']]}: {family_id}"
                    rows.append((label, family_id, parameters))
        self.families = rows
        if self.template is None and rows:
            self.template = rows[0][1]
        if _state["tool"] is self:
            options_bar().show_for(self)
            self.prompt()

    def types(self):
        return [(label, family_id, None) for label, family_id, _ in self.families]

    def default_template(self):
        return None

    def family(self):
        return next((row for row in self.families if row[1] == self.template), None)

    def place(self, parameters, label, after=None):
        """Instantiate the chosen family with these instance values and save it (`after`
        maps the instantiated record to the one saved)."""
        import json

        from tetragon import studio as logic

        row = self.family()
        if row is None:
            message("Choose a family in the Options Bar first.", error=True)
            return
        kind = row[2]["kind"]
        record_id = placing.new_id(self.known(), kind)
        parameters = {"id": record_id, "storey": self.level, **parameters}
        self.pending.append({"id": record_id, "kind": kind})
        path = self.session.scratch(f"{record_id}.json")
        path.write_text(json.dumps(parameters))

        def done(code, out, err):
            self.pending = [p for p in self.pending if p["id"] != record_id]
            ok, record = logic.parse_cli_result(code, out, err)
            if not ok:
                message(record, error=True)
                return
            self.save(after(record) if after else record, f"{label} {record_id}")

        self.session.cli(
            ["instantiate-family", row[1], "--parameters", str(path)],
            done,
            key=f"family-{record_id}",
        )


class ComponentTool(LibraryTool):
    """Revit's Place a Component (CM): a door, window or balcony family from the library,
    hosted on the wall clicked, centred there; or a form family (Revit's loadable Generic
    Model, saved from an in-place form) placed where clicked, its shape about its insertion
    point there, Space turning it 90° as in Revit."""

    kinds = ("window", "door", "balcony", "form")
    turn = 0.0
    position = None

    def is_form(self):
        row = self.family()
        return row is not None and row[2].get("kind") == "form"

    def prompt(self):
        row = self.family()
        name = row[0] if row else "a family"
        where = "click where it goes (Space turns it)" if self.is_form() else "click on a wall"
        message(f"Component ({name}): {where}. Esc to finish.")

    def space(self):
        """Space turns the form being placed 90°, as in Revit (tetragon_view.EditingKeys)."""
        if self.is_form():
            self.turn = (self.turn + 90.0) % 360.0
            if self.position is not None:
                self.move(self.position)

    def form_values(self):
        """The chosen family's values: a saved family's record holds them in `parameters`."""
        row = self.family()
        return dict(row[2].get("parameters", row[2])) if row else {}

    def form_at(self, point):
        """The chosen form family's shape placed at `point`, turned by the tool's turn."""
        from tetragon.library import placed_form

        return placed_form(self.form_values(), point[:2], self.turn)

    def host_at(self, position):
        return OpeningTool.host_at(self, position)

    def move(self, position):
        if self.is_form():
            self.position = position
            point = self.plan_point(position)
            outline = (self.form_at(point).get("outline") or []) if point else []
            self.draw([[*map(tuple, outline), tuple(outline[0])]] if outline else [])
            return
        host, point = self.host_at(position)
        row = self.family()
        if host is None or row is None:
            self.draw([])
            return
        width = float(row[2].get("width_mm", 1000))
        try:
            placed = placing.component_instance(row[2]["kind"], host, point, width)
        except ValueError:
            return
        if "offset_mm" in placed:
            (x0, y0), (x1, y1) = host["start"], host["end"]
            length = math.dist((x0, y0), (x1, y1))
            ux, uy = (x1 - x0) / length, (y1 - y0) / length
            a, b = placed["offset_mm"], placed["offset_mm"] + width
            self.draw([[(x0 + ux * a, y0 + uy * a), (x0 + ux * b, y0 + uy * b)]])
        else:
            (x, y), r = placed["origin"], math.radians(placed["rotation_deg"])
            depth = float(row[2].get("depth_mm", 1000))
            ux, uy = math.cos(r), math.sin(r)
            corners = [
                (x, y),
                (x + ux * width, y + uy * width),
                (x + ux * width - uy * depth, y + uy * width + ux * depth),
                (x - uy * depth, y + ux * depth),
                (x, y),
            ]
            self.draw([corners])

    def click(self, position):
        if self.is_form():
            from tetragon.library import placed_form

            point = self.plan_point(position)
            if point is None:
                return
            if not self.form_values().get("outline"):
                message("This form family keeps no shape of its own: save it again from an "
                        "in-place form (Save Family from Element).", error=True)  # fmt: skip
                return
            at, turn = (point[0], point[1]), self.turn
            self.place({}, "Form", after=lambda record: placed_form(record, at, turn))
            return
        host, point = self.host_at(position)
        row = self.family()
        if host is None or row is None:
            message("Click on a wall to place the component.", error=True)
            return
        width = float(row[2].get("width_mm", 1000))
        placed = placing.component_instance(row[2]["kind"], host, point, width)
        self.level = host["storey"]  # a hosted component stands on its wall's level
        self.place(placed, SINGULAR[row[2]["kind"]])


class SweepTool(LibraryTool):
    """Revit's Wall Sweep and Gutter. A sweep or cornice, as Revit's Wall Sweep, runs along
    walls: with Pick Walls (as it starts) click the walls along its run in order, and Enter;
    it runs on their exterior faces at the Options Bar's height, mitred where they meet and
    closed round a building. Without Pick Walls, or for a gutter, click the path's points
    (snapping to wall ends) at that height; Enter finishes it. A gutter, as Revit's Roof:
    Gutter, also hangs on a roof's eaves: point at any eave and click, and one gutter runs
    along every eave connected to it (round a hip roof, along a gable's eave, between an
    outline roof's gables), mitred at its corners with stop-ends at its ends. With Downpipes
    (as it starts) it gets outlets and a downpipe from each down the facade
    (`tetragon rainwater`); clicking a run that has a gutter hangs it again."""

    value_label, value_name = "Height", "height"

    def __init__(self, session, view, kind):
        self.kinds = ("gutter",) if kind == "gutter" else ("cornice", "sweep")
        self.points, self.walls_picked = [], []
        if kind != "gutter":
            self.check_label, self.check_name = "Pick Walls", "pick_walls"
        else:
            self.check_label, self.check_name = "Downpipes", "downpipes"
        self.pick_walls = kind != "gutter"
        self.downpipes = True
        super().__init__(session, view, kind)
        storey = next(s for s in session.project["storeys"] if s["id"] == self.level)
        self.height = float(storey["height_mm"])

    def check_set(self):
        self.points, self.walls_picked = [], []
        self.draw([])
        self.prompt()

    def prompt(self):
        if self.pick_walls:
            row = self.family()
            name = row[0] if row else "a profile"
            message(
                f"{name}: click the walls along its run in order ({len(self.walls_picked)}); "
                "Enter finishes."
            )
            return
        row = self.family()
        name = row[0] if row else "a profile"
        step = "the path's first point" if not self.points else "the next point; Enter finishes"
        message(f"{name}: click {step}.")

    def eave_at(self, position):
        """(roof, eave) whose eave edge is under the cursor, for a gutter; else (None, None)."""
        if self.kind != "gutter" or self.points:
            return None, None
        tolerance = self.tolerance(position)
        heights = {s["id"]: s["elevation_mm"] for s in self.session.project["storeys"]}
        best = None
        for roof in self.session.project["elements"]:
            if roof["kind"] != "roof":
                continue
            for eave in placing.roof_eaves(roof):
                point = self.plan_point(position, heights[roof["storey"]] + eave["z"])
                if point is None:
                    continue
                distance = placing.segment_distance(eave["line"], point)
                if distance <= tolerance and (best is None or distance < best[0]):
                    best = (distance, roof, eave)
        return (best[1], best[2]) if best else (None, None)

    def run_at(self, position):
        """(roof, its run of eaves under the cursor, whether it goes round) for a gutter, as
        placing.eave_runs chains them; else (None, None, None)."""
        roof, eave = self.eave_at(position)
        if eave is None:
            return None, None, None
        for run, closed in placing.eave_runs(roof):
            if eave["edge"] in {e["edge"] for e in run}:
                return roof, run, closed
        return None, None, None

    def run_path(self, run, closed):
        row = self.family()
        profile = (row[2] if row else {}).get("profile") or [[-75, -75], [75, -75], [75, 0]]
        return placing.run_gutter(run, closed, profile)

    @staticmethod
    def run_text(roof, run, closed):
        """The run, as messages name it: "the eaves round roof_1", "roof_1's eave low"."""
        if closed:
            return f"the eaves round {roof['id']}"
        names = ", ".join(e["edge"] for e in run)
        return f"{roof['id']}'s eave{'s' if len(run) > 1 else ''} {names}"

    def move(self, position):
        if self.pick_walls:
            wall, _ = OpeningTool.host_at(self, position)
            picked = self.walls_picked + ([wall] if wall and wall not in self.walls_picked else [])
            try:
                path = placing.sweep_along_walls(picked, self.height) if picked else []
            except ValueError:
                path = []
            self.draw([[p[:2] for p in path]] if path else [])
            return
        roof, run, closed = self.run_at(position)
        if run is not None:
            path = self.run_path(run, closed)
            pipes = " with downpipes" if self.downpipes else ""
            message(f"Gutter: click to hang it along {self.run_text(roof, run, closed)}{pipes}.")
            z = next(
                s["elevation_mm"]
                for s in self.session.project["storeys"]
                if s["id"] == roof["storey"]
            )
            lines = [list(e["line"]) for e in run] + [[p[:2] for p in path]]
            self.draw(lines, z=z + run[0]["z"])
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if self.points:
            self.draw([self.points + [point]])
        else:
            self.draw(cross(point))

    def click(self, position):
        if self.pick_walls:
            # The wall itself, even where a door or window in it is nearer the cursor.
            wall, _ = OpeningTool.host_at(self, position)
            if wall is None:
                message("Click on a wall.", error=True)
                return
            if wall["id"] not in {w["id"] for w in self.walls_picked}:
                try:
                    placing.sweep_along_walls([*self.walls_picked, wall], self.height)
                except ValueError as exc:
                    message(str(exc), error=True)
                    return
                self.walls_picked.append(wall)
            self.move(position)
            self.prompt()
            return
        roof, run, closed = self.run_at(position)
        if run is not None:
            self.hang(roof, run, closed)
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is not None:
            self.points.append(point)
            self.prompt()

    def hang(self, roof, run, closed):
        """Hang a gutter run along these eaves, with its outlets and downpipes unless Downpipes
        is off, as `tetragon rainwater` does, replacing a gutter along them: one edit."""
        row = self.family()
        if row is None:
            message("Choose a family in the Options Bar first.", error=True)
            return
        self.draw([])
        names = [e["edge"] for e in run]
        args = ["rainwater", self.session.project_id, roof["id"], "--eaves", *names]
        args += ["--family", row[1], "--replace"]
        if not self.downpipes:
            args.append("--no-downpipes")
        label = f"Gutter along {self.run_text(roof, run, closed)}"
        self.session.command(args, label, lambda ok, text: message(text, error=not ok))

    def enter(self):
        if self.pick_walls:
            try:
                path = placing.sweep_along_walls(self.walls_picked, self.height)
            except ValueError as exc:
                message(str(exc), error=True)
                return
            self.walls_picked = []
            self.draw([])
            self.place({"path": path}, self.kind.capitalize())
            return
        if len(self.points) < 2:
            message("A path needs at least two points.", error=True)
            return
        path = [[x, y, self.height] for x, y in self.points]
        self.points = []
        self.draw([])
        self.place({"path": path}, self.kind.capitalize())

    def escape(self):
        if self.points or self.walls_picked:
            self.points, self.walls_picked = [], []
            self.draw([])
            self.prompt()
        else:
            self.finish()


def message(text, error=False):
    bar = _state.get("bar")
    if bar is not None:
        try:
            bar.say(text, error)
        except RuntimeError:
            pass
    try:
        import FreeCADGui as Gui

        Gui.getMainWindow().statusBar().showMessage(text, 0 if text else 1)
    except (ImportError, AttributeError, RuntimeError):
        pass


class OptionsBar(QtGui.QToolBar):
    """Revit's Options Bar under the ribbon while a tool runs: "Modify | Place Wall", then
    level, type, height and chain, and Finish."""

    def __init__(self, parent=None):
        super().__init__("Options Bar", parent)
        self.setObjectName("TetragonOptionsBar")
        self.setMovable(False)
        self.tool = None
        self.title = QtGui.QLabel("")
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.addWidget(self.title)
        self.addSeparator()
        self.level = QtGui.QComboBox()
        self.level.activated.connect(self._level)
        self.level_actions = [self.addWidget(QtGui.QLabel(" Level: ")), self.addWidget(self.level)]
        self.type = QtGui.QComboBox()
        self.type.setMinimumWidth(180)
        self.type.activated.connect(self._type)
        self.type_actions = [self.addWidget(QtGui.QLabel("  Type: ")), self.addWidget(self.type)]
        self.height_label = QtGui.QLabel("  Height: ")
        self.height_action = self.addWidget(self.height_label)
        self.height = QtGui.QLineEdit()
        self.height.setMaximumWidth(80)
        self.height.editingFinished.connect(self._height)
        self.height_box = self.addWidget(self.height)
        self.choice_label = QtGui.QLabel("")
        self.choice = QtGui.QComboBox()
        self.choice.activated.connect(self._choice)
        self.choice_actions = [self.addWidget(self.choice_label), self.addWidget(self.choice)]
        self.chain = QtGui.QCheckBox("Chain")
        self.chain.toggled.connect(self._chain)
        self.chain_action = self.addWidget(self.chain)
        self.addSeparator()
        finish_button = QtGui.QPushButton("Finish")
        finish_button.clicked.connect(finish)
        self.addWidget(finish_button)
        self.status = QtGui.QLabel("")
        self.addWidget(self.status)

    def setVisible(self, visible):
        super().setVisible(visible)
        # Laying the window out again can reset FreeCAD's 3D views to its own background.
        try:
            import tetragon_views

            QtCore.QTimer.singleShot(0, tetragon_views.backgrounds)
        except ImportError:
            pass

    def show_for(self, tool):
        self.tool = tool
        names = {
            "slab": "Floor",
            "move": "Move",
            "copy": "Copy",
            "rotate": "Rotate",
            "trim": "Trim/Extend to Corner",
            "slope": "Defines Slope",
            "boundary": "Edit Boundary",
            "attach": "Attach Top/Base",
            "detach": "Detach Top/Base",
            "wall_joins": "Wall Joins",
            "demolish": "Demolish",
            "section": "Section",
            "elevation": "Elevation",
            "grid": "Place Grid",
            "room": "Place Room",
            "separator": "Place Room Separation",
            "match": "Match Type Properties",
            "paste_level": "Paste Aligned to Picked Level",
            "level": "Level",
            "component": "Component",
            "gutter": "Gutter",
            "sweep": "Sweep",
            "mirror": "Mirror - Draw Axis",
            "align": "Align",
            "paste": "Paste",
            "offset": "Offset",
            "split": "Split Element",
            "array": "Array",
            "stair": "Create Stair",
            "railing": "Create Railing Path",
            "callout": "Callout",
            "fixture": "Fixture",
            "dimension": "Aligned Dimension",
            "angular_dimension": "Angular Dimension",
            "tag": "Tag by Category",
            "text": "Text",
            "detail_line": "Place Detail Lines",
            "spot_elevation": "Spot Elevation",
            "filled_region": "Create Filled Region Boundary",
            "revision_cloud": "Revision Cloud Sketch",
            "masking_region": "Create Masking Region Boundary",
        }
        noun = getattr(tool, "title", None) or names.get(tool.kind) or SINGULAR[tool.kind]
        # Revit's Stair is "Create Stair", its level chosen here and its type in Properties;
        # its Railing is sketched, "Create Railing Path".
        sketched = tool.kind in ("stair", "railing")
        verb = "Place " if tool.kind in CATEGORIES and not sketched else ""
        self.title.setText(f"Modify | {verb}{noun}")
        self.level.clear()
        for storey in tool.session.project["storeys"]:
            self.level.addItem(storey["name"], storey["id"])
        self.level.setCurrentIndex(self.level.findData(tool.level))
        self.type.clear()
        for name, source, count in tool.types():
            self.type.addItem(f"{name}  ({count})" if count else name, source)
        if not self.type.count():
            self.type.addItem(f"Default {noun.lower()}", None)
        self.type.setCurrentIndex(max(0, self.type.findData(tool.template)))
        placing_tool = tool.kind in CATEGORIES
        for action in self.level_actions:
            action.setVisible(placing_tool)
        # A placing tool's types, or a detail tool's own (a filled region's fill patterns).
        typed = placing_tool or getattr(tool, "type_selector", False)
        for action in self.type_actions:
            action.setVisible(typed and not sketched)
        # A tool's own number (Height, Eaves, Angle) and check box (Chain, Copy).
        value = getattr(tool, "value_label", None)
        for action in (self.height_action, self.height_box):
            action.setVisible(bool(value))
        if value:
            self.height_label.setText(f"  {value}: ")
            current = getattr(tool, tool.value_name)
            self.height.setText("" if current is None else f"{current:g}")
        choice = getattr(tool, "choice_label", None)
        for action in self.choice_actions:
            action.setVisible(bool(choice))
        if choice:
            self.choice_label.setText(f"  {choice}: ")
            self.choice.clear()
            for text, value in tool.choices:
                self.choice.addItem(text, value)
            self.choice.setCurrentIndex(
                max(0, self.choice.findData(getattr(tool, tool.choice_name)))
            )
        check = getattr(tool, "check_label", None)
        self.chain_action.setVisible(bool(check))
        if check:
            self.chain.setText(check)
            self.chain.setChecked(getattr(tool, tool.check_name))
        self.show()

    def hide_tool(self):
        self.tool = None
        self.hide()

    def say(self, text, error=False):
        self.status.setText(f"   {text}")
        self.status.setStyleSheet("color: #d64545;" if error else "")

    def _level(self, index):
        if self.tool:
            self.tool.level = self.level.itemData(index)

    def _type(self, index):
        if self.tool:
            self.tool.template = self.type.itemData(index)

    def _height(self):
        tool = self.tool
        if tool is None or not getattr(tool, "value_label", None) or not self.height.text():
            return
        try:
            setattr(tool, tool.value_name, float(self.height.text().replace(",", ".")))
        except ValueError:
            self.say(f"{tool.value_label}: enter a number", True)
            return
        tool.value_set()

    def _choice(self, index):
        if self.tool is not None and getattr(self.tool, "choice_label", None):
            setattr(self.tool, self.tool.choice_name, self.choice.itemData(index))
            if self.tool.draw_modes:  # Detail Line's Draw: the ribbon's Draw panel follows
                ribbon_context(self.tool)

    def _chain(self, on):
        if self.tool is not None and getattr(self.tool, "check_label", None):
            if getattr(self.tool, self.tool.check_name) == on:
                return
            setattr(self.tool, self.tool.check_name, on)
            changed = getattr(self.tool, "check_set", None)
            if changed is not None:
                changed()


def options_bar():
    import FreeCADGui as Gui

    bar = _state["bar"]
    try:
        if bar is not None:
            bar.isVisible()
            return bar
    except RuntimeError:
        pass
    window = Gui.getMainWindow()
    bar = OptionsBar(window)
    window.addToolBarBreak(Qt.TopToolBarArea)
    window.addToolBar(Qt.TopToolBarArea, bar)
    bar.hide()
    _state["bar"] = bar
    return bar
