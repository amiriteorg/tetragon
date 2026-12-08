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
                 "revision_cloud")  # fmt: skip
LEVEL_SNAP_MM = 50.0
_state = {"tool": None, "bar": None}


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


def start(kind):
    """Start placing walls, doors or windows in the active live model."""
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
        "stair": StairTool,
        "column": ColumnTool,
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
        "boundary": BoundaryTool,
        "attach": AttachTool,
        "detach": AttachTool,
        "wall_joins": WallJoinsTool,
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
        "spot_elevation": SpotElevationTool,
        "filled_region": RegionTool,
        "revision_cloud": RevisionCloudTool,
        "masking_region": RegionTool,
    }
    selected = tetragon_live.FreeCADView().selected_ids(session.doc_name)
    if kind in ("move", "copy") and held is not None and not selected:
        tool = DatumMoveTool(session, view, kind, held[:2])
    else:
        tool = tools[kind](session, view, kind)
    if not tool.ready():
        return None
    _state["last"] = kind
    _state["tool"] = tool
    tool.begin()
    return tool


def finish():
    if _state["tool"] is not None:
        _state["tool"].finish()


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

    def __init__(self, session, view, kind):
        self.session, self.view, self.kind = session, view, kind
        self.doc_name = session.doc_name
        self.callbacks, self.pending, self.snapped_to = [], [], ""
        self.mark = None  # the snap mark the next preview draws: (point, what, size)
        self.preview = None
        self.level = self.default_level()
        self.template = self.default_template()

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
            self.click(event.getPosition().getValue())
        elif event.getButton() == coin.SoMouseButtonEvent.BUTTON2:
            info.setHandled()
            self.escape()

    def on_move(self, info):
        self.move(info.getEvent().getPosition().getValue())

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
        point, self.snapped_to = placing.snap(point, self.walls(), tolerance, start, grids)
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

    def save(self, record, label):
        self.pending.append(record)

        def done(ok, text):
            if record in self.pending:
                self.pending.remove(record)
            message(text if not ok else f"{label} placed.", error=not ok)

        self.session.edit([record], (), label, done)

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

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.start_point = None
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
        if self.start_point is None:
            message("Wall: click the start point. Esc to finish.")
        else:
            message("Wall: click the end point. Esc ends the chain.")

    def pick(self, position):
        return self.snapped(position, self.start_point)

    def drawn(self, start, end):
        """The wall a line drawn from `start` to `end` places, at its location line."""
        record = placing.wall(
            self.known(), start, end, self.level, self.template_record(), self.height
        )
        record.setdefault("thickness_mm", 300.0)
        return placing.located(record, self.location)

    def move(self, position):
        point = self.pick(position)
        if point is None:
            return
        if self.start_point is None:
            self.draw(cross(point))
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
            self.start_point = None
            self.previous = self.first = None
            self.draw([])
            self.prompt()
        else:
            self.finish()


class OpeningTool(Tool):
    """Revit's Door and Window: point at a wall, click to place it there. A door opens to the
    side of the wall the cursor is on, its swing drawn as the cursor moves."""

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
        self.save(record, f"{SINGULAR[self.kind]} {record['id']}")


def midpoint(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def cross(point, size=150):
    x, y = point
    return [[(x - size, y), (x + size, y)], [(x, y - size), (x, y + size)]]


class FloorTool(Tool):
    """Revit's Floor: sketch the boundary point by point (the first point again or Enter
    finishes it), or tick Pick Walls and click the walls around it in order, then Enter. Esc
    drops the sketch."""

    check_label, check_name = "Pick Walls", "pick_walls"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        self.points, self.walls_picked = [], []
        self.pick_walls = False

    def prompt(self):
        if self.pick_walls:
            message(
                f"Floor: click the walls around it in order ({len(self.walls_picked)}); Enter finishes."
            )
        elif not self.points:
            message("Floor: click the boundary's first point.")
        else:
            message("Floor: click the next point; the first point or Enter finishes, Esc drops it.")

    def move(self, position):
        if self.pick_walls:
            self.draw([[w["start"], w["end"]] for w in self.walls_picked])
            return
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
            return
        closing = [[point, self.points[0]]] if len(self.points) >= 2 else []
        self.draw([self.points + [point], *closing])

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
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if len(self.points) >= 3 and math.dist(point, self.points[0]) <= self.tolerance(position):
            self.enter()
            return
        self.points.append(point)
        self.prompt()

    def enter(self):
        try:
            outline = (
                placing.outline_from_walls(self.walls_picked) if self.pick_walls else self.points
            )
            record = placing.floor(self.known(), outline, self.level, self.template_record())
        except ValueError as exc:
            message(str(exc), error=True)
            return
        self.points, self.walls_picked = [], []
        self.draw([])
        self.save(record, f"Floor {record['id']}")
        self.prompt()

    def escape(self):
        if self.points or self.walls_picked:
            self.points, self.walls_picked = [], []
            self.draw([])
            self.prompt()
        else:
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
        return True

    def types(self):
        return []

    def default_template(self):
        return None

    def count(self):
        n = len(self.ids)
        return f"{n} element{'s' if n != 1 else ''}"

    def commit(self, records, label):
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
    Doors and windows slide along their walls."""

    def __init__(self, session, view, kind):
        self.base = None
        self.verb = kind
        self.disjoin = False
        if kind == "move":  # Revit's Move keeps joined walls joined unless Disjoin is ticked
            self.check_label, self.check_name = "Disjoin", "disjoin"
        super().__init__(session, view, kind)

    def prompt(self):
        verb = "Move" if self.kind == "move" else "Copy"
        count = len(self.ids)
        step = "the start point" if self.base is None else "the end point"
        message(f"{verb} {count} element{'s' if count != 1 else ''}: click {step}.")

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
        verb = "Moved" if self.kind == "move" else "Copied"
        count = len(self.ids)
        label = f"{verb} {count} element{'s' if count != 1 else ''}"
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
            lines = view_tools.annotation_lines(self.moved(point), self.drawing())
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
    ends the string), a note by one point and its text."""

    def __init__(self, session, view, kind):
        import tetragon_views

        self.record = tetragon_views.active_record()
        self.points = []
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
            names = "Aligned Dimension, Text, Detail Line, Region and Revision Cloud"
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

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        try:
            if self.kind == "tag":
                element = element_at(self, position)
                if element is None:
                    message("Click on a Tetragon element to tag it.", error=True)
                    return
                from tetragon.properties import type_name

                drawing = placing.note(
                    self.drawing(), point, element.get("name") or type_name(element)
                )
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
        if self.points:
            self.points, self.string = [], None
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


class RegionTool(AnnotationTool):
    """Revit's Filled Region and Masking Region, saved with the view's drawing: sketch the
    boundary point by point (the first point again, or Enter, finishes it; Esc drops it). A
    filled region's type (its fill pattern) is chosen in the Type Selector, the boundary's
    Line Style in the Options Bar."""

    choice_label, choice_name = "Line Style", "line_style"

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

    def move(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
            return
        if not self.points:
            self.draw(cross(point))
            return
        closing = [[point, self.points[0]]] if len(self.points) >= 2 else []
        self.draw([self.points + [point], *closing])

    def click(self, position):
        point = self.snapped(position, self.points[-1] if self.points else None)
        if point is None:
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
    """Revit's Defines Slope for a roof by footprint (Edit Footprint): click an edge of an
    outline roof to make it slope up from its eave, or stand as a gable; Esc to finish."""

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self):
        message(
            "Defines Slope: click an edge of a roof by footprint to make it slope, or stand as "
            "a gable."
        )

    def edge_at(self, position):
        point = self.plan_point(position)
        if point is None:
            return None
        return placing.footprint_edge(self.known(), point, 2 * self.tolerance(position))

    def move(self, position):
        found = self.edge_at(position)
        if found is None:
            self.draw([])
            return
        roof, index = found
        ring = placing.footprint(roof)
        self.draw([[ring[index], ring[(index + 1) % len(ring)]]])

    def click(self, position):
        found = self.edge_at(position)
        if found is None:
            message("Click on an edge of a roof by footprint.", error=True)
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
    goes back to its level's height. Esc to finish."""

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
        verb = "attach their tops to" if self.kind == "attach" else "detach their tops from"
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
            message("Click on a wall, or on the roof, floor or sweep over them.", error=True)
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
            if self.kind == "attach":
                records = placing.attached_tops(self.walls, element, storeys)
            else:
                records = placing.detached_tops(self.walls, element, storeys)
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
            f"{'Attach' if self.kind == 'attach' else 'Detach'} Top {element['id']}",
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
    """Revit's Edit Boundary (a floor) and Edit Footprint (a roof by footprint): the selected
    floor or roof, or the one clicked, shows its boundary with a square at each corner and a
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
            message("Edit Boundary: click a floor or a roof by footprint.")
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
                    raise ValueError("Click a floor or a roof by footprint.")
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
    at their faces and its area; click to place it, named on (Room 1, Room 2, …) and tagged
    where clicked. One room per space, as Revit places them; the tool stays on. The spaces are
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
        name = placing.next_room_name(self.session.project.get("rooms", []))
        message(f"{name}: click inside walls to place it.")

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


class CeilingTool(RoomTool):
    """Revit's Ceiling (Architecture › Build), as its Automatic Ceiling: point inside walls to
    see the ceiling a click would place over the room they bound (the room audit's space, as
    Room's, at the walls' faces); its type in the Type Selector (the project's, then Revit's
    plasterboard and acoustic tile ceilings), its underside's height above the level in the
    Options Bar. Each click places one, until Esc; a room with a ceiling gets no second."""

    value_label, value_name = "Height Offset", "height"

    def __init__(self, session, view, kind):
        super().__init__(session, view, kind)
        record = self.template_record() or {}
        self.height = float(
            record.get("height_mm") or placing.DEFAULT_TYPES["ceiling"]["height_mm"]
        )

    def types(self):
        return Tool.types(self)

    def default_template(self):
        return Tool.default_template(self)

    def prompt(self):
        message("Ceiling: click inside walls to place one over the room they bound; Esc ends.")

    def move(self, position):
        _, outline, _ = self.region(position)
        self.draw([[tuple(p) for p in outline + outline[:1]]] if outline else [])

    def click(self, position):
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

    def __init__(self, session, view, kind):
        self.angle = None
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
            plan, _ = placing.snap(plan, others, self.tolerance(position))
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

    def __init__(self, session, view, kind):
        self.start_point = None
        self.picks = []
        self.width = placing.STAIR_WIDTH_MM
        super().__init__(session, view, kind)

    def types(self):
        return []

    def default_template(self):
        return None

    def prompt(self, layout=None):
        if self.start_point is None:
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
        if self.start_point is None:
            self.draw(cross(point))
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
        if self.start_point is None:
            self.start_point = point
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
        if not self.picks:
            message("Click where the first run ends.", error=True)
            return
        self.place(self.layout(self.picks, complete=True))

    def place(self, layout):
        """Save the stair as one stair element (tetragon.models.Stair)."""
        self.start_point, self.picks = None, []
        self.draw([])
        record = placing.stair_record(layout)
        label = f"Stair {record['id'].split('_')[-1]}"
        self.session.edit([record], (), label, lambda ok, text: message(text, error=not ok))
        self.prompt()

    def escape(self):
        if self.start_point is not None:
            self.start_point, self.picks = None, []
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

    def place(self, parameters, label):
        """Instantiate the chosen family with these instance values and save it."""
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
            self.save(record, f"{label} {record_id}")

        self.session.cli(
            ["instantiate-family", row[1], "--parameters", str(path)],
            done,
            key=f"family-{record_id}",
        )


class ComponentTool(LibraryTool):
    """Revit's Place a Component (CM): a door, window or balcony family from the library,
    hosted on the wall clicked, centred there."""

    kinds = ("window", "door", "balcony")

    def prompt(self):
        row = self.family()
        name = row[0] if row else "a family"
        message(f"Component ({name}): click on a wall. Esc to finish.")

    def host_at(self, position):
        return OpeningTool.host_at(self, position)

    def move(self, position):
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
