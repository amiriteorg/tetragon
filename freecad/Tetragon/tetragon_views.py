"""Revit's views in FreeCAD: floor plans, elevations, sections and 3D views of a Tetragon model,
each in a window of its own (see tetragon.view_tools.view_spec).

A view has Revit's tab title, a white background, an orthographic camera along the view's
direction, clip planes for its view range, a cut fill (poché) where it cuts walls, floors and
roofs, its visual style, and a View Control Bar at its foot: scale, visual style and temporary
hide/isolate. The cut fill is drawn again whenever a live model follows a new revision.
"""

from __future__ import annotations

import json
import math

from PySide import QtCore, QtGui

from tetragon import view_tools

Qt = QtCore.Qt
# Open views: id(view window widget) -> {"doc", "spec", "view", "nodes", "window"}.
_views = {}
_state = {"preferences": None}
STYLE_INDEX = {"Wireframe": 2, "Hidden Line": 3, "Consistent Colors": 4, "Shaded": 0}
WHITE = (1.0, 1.0, 1.0)
CUT_FILL = (0.24, 0.24, 0.24)
CUT_LINE = (0.0, 0.0, 0.0)


def mdi():
    import FreeCADGui as Gui

    return Gui.getMainWindow().findChild(QtGui.QMdiArea)


def open_view(doc, spec):
    """Open a working view of `doc` as `spec` describes, in a window of its own."""
    import FreeCAD as App
    import FreeCADGui as Gui

    for record in list(_views.values()):
        if record["doc"] == doc.Name and record["spec"]["title"] == spec["title"]:
            try:
                mdi().setActiveSubWindow(record["window"])
                return record
            except RuntimeError:
                pass
    App.setActiveDocument(doc.Name)
    import tetragon_live

    tetragon_live.activate_document(doc)
    Gui.runCommand("Std_ViewCreate")
    window = mdi().activeSubWindow()
    view = Gui.getDocument(doc.Name).activeView()
    window.widget().setWindowTitle(spec["title"])
    return register(doc, spec, view, window)


def register(doc, spec, view, window):
    record = {"doc": doc.Name, "spec": spec, "view": view, "nodes": [], "window": window}
    key = id(window.widget())
    _views[key] = record
    window.destroyed.connect(lambda *_: _views.pop(key, None))
    style(record)
    control_bar(record)
    cut(record)
    try:
        import tetragon_grid_bubbles

        tetragon_grid_bubbles.watch(record)  # a click on a grid's bubble renames it
    except (ImportError, AttributeError):  # a view with no Qt viewport
        pass
    try:
        import tetragon_datums

        tetragon_datums.watch(record)  # a click on a grid line, separator or room tag selects it
    except (ImportError, AttributeError):
        pass
    try:
        import tetragon_level_heads

        tetragon_level_heads.watch(record)  # a click on a level's head renames or moves it
    except (ImportError, AttributeError):
        pass
    try:
        import tetragon_view_markers

        tetragon_view_markers.watch(record)  # a double-click on a marker's head opens its view
    except (ImportError, AttributeError):
        pass
    try:
        import tetragon_crop

        tetragon_crop.watch(record)  # a drag on its crop region's edge moves the edge
    except (ImportError, AttributeError):
        pass
    try:
        import tetragon_view

        tetragon_view.apply_navigation(doc)
    except ImportError:
        pass
    return record


def background(record):
    """Revit's white view background. FreeCAD 1.1 takes the colour as three floats; its
    setGradientBackground accepts any name and puts FreeCAD's own background back, so the
    view keeps the gradient setting of the user's preferences."""
    record["view"].getViewer().setBackgroundColor(*WHITE)


class Preferences:
    """FreeCAD applies its View preferences to every view again whenever one changes: give
    the working views their own background back afterwards."""

    def onChange(self, group, reason):  # FreeCAD calls onChange, not OnChange
        QtCore.QTimer.singleShot(0, backgrounds)


def backgrounds():
    for key, record in list(_views.items()):
        try:
            background(record)
        except RuntimeError:  # the view closed
            _views.pop(key, None)


def watch_preferences():
    """Keep the working views' backgrounds: FreeCAD sets its own again on preference changes
    and some view changes, so they are given back then and whenever a view is activated."""
    if _state.get("preferences") is None:
        import FreeCAD as App

        _state["preferences"] = Preferences()
        # Keep the group: its observers go with it when it is collected.
        _state["group"] = App.ParamGet("User parameter:BaseApp/Preferences/View")
        _state["group"].Attach(_state["preferences"])
        area = mdi()
        if area is not None:
            area.subWindowActivated.connect(lambda _: QtCore.QTimer.singleShot(0, backgrounds))


def style(record):
    """Camera, background and visual style, as Revit's view of that kind."""
    spec, view = record["spec"], record["view"]
    viewer = view.getViewer()
    background(record)
    watch_preferences()
    view.setCameraType("Orthographic")
    # Revit's plans, sections and elevations are 2D views: no ViewCube, no axis cross.
    flat = spec["direction"] != (-1, 1, -1) and spec["title"] != "{3D}"
    try:
        viewer.setEnabledNaviCube(not flat)
        view.setAxisCross(False)
    except (AttributeError, TypeError):
        pass
    # A standard view's camera, set at once on Coin's camera node (fitAll then places it).
    # FreeCAD animates its own view commands (viewTop, setCameraOrientation), and the view's
    # switch to Revit's navigation as it opens stopped the animation part-way: a plan stayed
    # tilted wherever FreeCAD's own navigation setting isn't Revit's.
    direction = tuple(spec["direction"])
    rotation = view_tools.STANDARD_VIEWS.get(direction)
    if rotation is not None:
        from pivy import coin

        view.getCameraNode().orientation.setValue(coin.SbRotation(*rotation))
    else:
        view.setViewDirection(direction)
    visual_style(record, spec["style"])
    view.fitAll()


def visual_style(record, name):
    """Revit's visual style in this view only: FreeCAD's draw style menu acts on the active
    view."""
    import FreeCADGui as Gui

    try:
        mdi().setActiveSubWindow(record["window"])
    except RuntimeError:
        return
    Gui.Command.get("Std_DrawStyle").getAction()[STYLE_INDEX[name]].trigger()
    record["style"] = name
    button = record.get("style_button")
    if button is not None:
        button.setText(f"{name} ▾")


OVERLAY, CLIPS = "TetragonOverlay", "TetragonClips"


def selection_node(view):
    """FreeCAD's selection node (SoFCUnifiedSelection), whose selectionMode field turns its
    picking off: the scene graph's root up to 1.1; from 26.3 the root is a plain separator and
    the selection node one of its children. None in a viewer without one."""
    from pivy import coin  # noqa: F401  (getSceneGraph returns a pivy node)

    root = view.getSceneGraph()
    for node in (root, *(root.getChild(i) for i in range(root.getNumChildren()))):
        if node.getField("selectionMode") is not None:
            return node
    return None


def layers(view):
    """The two nodes Tetragon draws into at the head of a 3D view's scene graph, made once: an
    overlay (cut fills, symbols, labels, tool previews, temporary dimensions) and, after it, a
    group holding the view's clip planes, which clip what follows them but not the overlay
    (Coin drops an SoText2 drawn after an SoClipPlane, and a fill on the cut would be clipped).

    Everything Tetragon adds or removes goes inside these two, never into the scene graph's own
    list: FreeCAD keeps paths into it by child index while it works (picking, highlighting),
    and shifting them under it crashed FreeCAD."""
    from pivy import coin

    root = view.getSceneGraph()
    if root.getNumChildren() >= 2 and str(root.getChild(0).getName()) == OVERLAY:
        return root.getChild(0), root.getChild(1)
    overlay = coin.SoSeparator()
    overlay.setName(OVERLAY)
    clips = coin.SoGroup()  # a group, not a separator: its clip planes clip what follows
    clips.setName(CLIPS)
    root.insertChild(clips, 0)
    root.insertChild(overlay, 0)
    return overlay, clips


def cut(record):
    """Clip the view to its range and fill what its cut plane cuts. Drawn again after every
    revision a live model follows."""
    from pivy import coin

    overlay, clips = layers(record["view"])
    for node in record["nodes"]:
        index = overlay.findChild(node)
        if index >= 0:
            overlay.removeChild(index)
    record["nodes"] = []
    clips.removeAllChildren()
    spec = record["spec"]
    box = spec.get("section_box")  # Revit's section box (Selection Box, BX)
    crop = spec.get("crop")  # Revit's Crop View: the model clipped to the crop region
    cropping = view_tools.crop_planes(spec["crop_axes"], crop) if crop else []
    for normal, distance in [*spec["clips"], *view_tools.section_box_planes(box), *cropping]:
        clip = coin.SoClipPlane()
        clip.plane.setValue(coin.SbPlane(coin.SbVec3f(*normal), distance))
        clips.addChild(clip)
    if box:
        outline = box_outline(box)
        overlay.addChild(outline)
        record["nodes"].append(outline)
    record["fill"] = None
    if spec["cut"] is not None:
        fill = record["fill"] = cut_fill(record)
        if fill is not None:
            overlay.addChild(fill)
            record["nodes"].append(fill)
    cropped = [symbols_node(record), annotation_node(record)]
    if crop:  # the cut fill, symbols and annotations, as the model; datums and markers not
        for node in [record["fill"], *cropped]:
            if node is not None:
                crop_overlay(node, spec["crop_axes"], crop, cropping)
    for node in (*cropped, datum_node(record), marker_node(record), crop_node(record)):
        if node is not None:
            overlay.addChild(node)
            record["nodes"].append(node)


def crop_overlay(node, axes, region, planes):
    """Crop an overlay node to the crop region as the model is: clip planes at the head of each
    separator under it that holds no text (Coin drops text drawn after a clip plane), and its
    texts kept only where they stand in the region."""
    from pivy import coin

    clips = []
    for normal, distance in planes:
        clip = coin.SoClipPlane()
        clip.plane.setValue(coin.SbPlane(coin.SbVec3f(*normal), distance))
        clips.append(clip)
    separator, text = coin.SoSeparator.getClassTypeId(), coin.SoText2.getClassTypeId()

    def holds_text(child):
        search = coin.SoSearchAction()
        search.setType(text)
        search.setInterest(coin.SoSearchAction.FIRST)
        search.apply(child)
        return search.getPath() is not None

    def walk(group):
        index = 0
        while index < group.getNumChildren():
            child = group.getChild(index)
            if child.isOfType(separator):
                if not holds_text(child):
                    for at, clip in enumerate(clips):
                        child.insertChild(clip, at)
                elif child.getNumChildren() and child.getChild(0).isOfType(
                    coin.SoTranslation.getClassTypeId()
                ):  # a text, placed by its translation (text_node)
                    point = child.getChild(0).translation.getValue()
                    if not view_tools.inside(region, (point[axes[0]], point[axes[1]]), 1):
                        group.removeChild(index)
                        continue
                else:
                    walk(child)
            index += 1

    walk(node)


def crop_depth(record):
    """Where a view's crop region's boundary is drawn along the axis it leaves out: a plan's
    cut (or over the model in a site plan), a section's or elevation's front, toward the
    camera; None without a model."""
    spec = record["spec"]
    extent = model_extent(record["doc"])
    if extent is None:
        return None
    direction = tuple(spec["direction"])
    if spec["cut"] is not None and direction == (0, 0, -1):
        return -spec["cut"][1] - 0.5
    if direction == (0, 0, -1):
        return extent[5] + 1
    axis = next(i for i, v in enumerate(direction) if v)
    front = extent[axis] if direction[axis] > 0 else extent[axis + 3]
    return front - 500 * direction[axis]


def crop_node(record):
    """Revit's crop region boundary while Crop Region Visible is on: a thin rectangle round
    it, whose edges drag (tetragon_crop)."""
    from pivy import coin

    spec = record["spec"]
    record["crop_frame"] = None
    region = spec.get("crop_region")
    if not region or not spec.get("crop_visible"):
        return None
    depth = crop_depth(record)
    if depth is None:
        return None
    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = CUT_LINE
    material.emissiveColor = CUT_LINE
    width = coin.SoDrawStyle()
    width.lineWidth = 2
    coords = coin.SoCoordinate3()
    points = view_tools.crop_outline(spec["crop_axes"], region, depth)
    coords.point.setValues(0, len(points), points)
    line = coin.SoLineSet()
    line.numVertices.setValue(len(points))
    for child in (pick, material, width, coords, line):
        group.addChild(child)
    record["crop_frame"] = {"coords": coords, "depth": depth, "region": list(region)}
    return group


def box_outline(box):
    """A section box's edges, thin and grey, as Revit outlines it."""
    from pivy import coin

    node = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = (0.45, 0.45, 0.45)
    material.emissiveColor = (0.45, 0.45, 0.45)
    for child in (pick, material):
        node.addChild(child)
    points = [p for edge in view_tools.box_edges(box) for p in edge]
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, len(points), points)
    lines = coin.SoLineSet()
    lines.numVertices.setValues(0, len(points) // 2, [2] * (len(points) // 2))
    node.addChild(coords)
    node.addChild(lines)
    return node


def section_box(record, box):
    """Give a 3D view a section box, or take it off (None), and cut the view again."""
    if box:
        record["spec"]["section_box"] = box
    else:
        record["spec"].pop("section_box", None)
    cut(record)


def cut_fill(record):
    """Solid fill and outline of everything the view's cut plane cuts (Revit's poché)."""
    import FreeCAD as App
    from pivy import coin

    doc = App.getDocument(record["doc"]) if record["doc"] in App.listDocuments() else None
    if doc is None:
        return None
    normal, distance = record["spec"]["cut"]
    n = App.Vector(*normal)
    lift = n * -0.5  # toward the camera, so the fill draws over what lies beyond
    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    group.addChild(pick)
    fills = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor = CUT_FILL
    material.emissiveColor = CUT_FILL
    fills.addChild(material)
    lines = coin.SoSeparator()
    line_material = coin.SoMaterial()
    line_material.diffuseColor = CUT_LINE
    line_material.emissiveColor = CUT_LINE
    lines.addChild(line_material)
    width = coin.SoDrawStyle()
    width.lineWidth = 2
    lines.addChild(width)
    group.addChild(fills)
    group.addChild(lines)
    for obj in doc.Objects:
        if not hasattr(obj, "TetragonId") or not hasattr(obj, "Specification"):
            continue
        if obj.ViewObject is not None and not obj.ViewObject.Visibility:
            continue
        if tuple(normal) == (0, 0, -1) and json.loads(obj.Specification)["kind"] == "stair":
            continue  # a plan draws a stair as Revit does (symbols_node), not as a cut
        shape = obj.Shape
        if shape.isNull() or not crosses(shape.BoundBox, n, distance):
            continue
        try:
            wires = shape.slice(n, distance)
        except Exception:  # a shape OpenCascade can't slice: no fill, the model still shows
            continue
        if not wires:
            continue
        kind = json.loads(obj.Specification)["kind"]
        if kind in view_tools.CUT_FILLS:
            add_faces(fills, wires, lift)
        add_lines(lines, wires, lift)
    return group


def active_record():
    """The working view in the active window, or None."""
    area = mdi()
    window = area.activeSubWindow() if area is not None else None
    return next((r for r in _views.values() if r["window"] is window), None)


def project_of(record):
    """The project a view's model shows: its live session's, else the one stored in it."""
    import FreeCAD as App
    import tetragon_live

    if record["doc"] not in App.listDocuments():
        return None
    session = tetragon_live._state["sessions"].get(record["doc"])
    if session is not None and session.project:
        return session.project
    return tetragon_live.model_project(App.getDocument(record["doc"]))


def drawing_of(record):
    """The project drawing a view shows, or None."""
    drawing_id = record["spec"].get("drawing")
    project = project_of(record) if drawing_id else None
    return next((d for d in (project or {}).get("drawings", []) if d["id"] == drawing_id), None)


def symbols_node(record):
    """A floor plan's symbols, as Revit draws them over the cut: its level's door swings, its
    stairs (treads below the cut, a break, dashes above, the walk line and UP), and the stairs
    from the level below (their part above that level's cut, the break, the walk line and DN)."""
    from pivy import coin

    from tetragon.opening_layout import door_swings
    from tetragon.stair_details import stair_arrival, stair_plan, stairs_arriving

    spec = record["spec"]
    project = project_of(record)
    if not spec.get("level") or spec["cut"] is None or not project or spec.get("ceiling"):
        return None  # a ceiling plan draws no floor symbols
    walls = {e["id"]: e for e in project["elements"] if e["kind"] == "wall"}
    z = -spec["cut"][1] - 0.5
    lines = []
    for element in project["elements"]:
        if element["kind"] == "door" and element["storey"] == spec["level"]:
            host = walls.get(element.get("host"))
            if host is None:
                continue
            for arc, hinge in door_swings(element, host):
                lines.append(arc)
                lines.append([hinge, arc[-1]])
    elevation = next((s["elevation_mm"] for s in project["storeys"] if s["id"] == spec["level"]), 0)
    labels = []

    def walk_line(walk, label):
        """The walk line, its arrow at the end and `label` before its start."""
        if len(walk) < 2:
            return
        lines.append(walk)
        (ax, ay), (bx, by) = walk[-2], walk[-1]
        length = math.hypot(bx - ax, by - ay) or 1
        ux, uy = (bx - ax) / length, (by - ay) / length
        lines.append([(bx - ux * 200 - uy * 90, by - uy * 200 + ux * 90), (bx, by),
                      (bx - ux * 200 + uy * 90, by - uy * 200 - ux * 90)])  # fmt: skip
        (sx, sy), (nx, ny) = walk[0], walk[1]
        length = math.hypot(nx - sx, ny - sy) or 1
        labels.append(((sx - (nx - sx) / length * 250, sy - (ny - sy) / length * 250), label))

    height = -spec["cut"][1] - elevation
    for element in project["elements"]:
        if element["kind"] != "stair" or element["storey"] != spec["level"]:
            continue
        symbol = stair_plan(element, height)
        lines += symbol["below"] + symbol["breaks"]
        for line in symbol["above"]:
            for start, end in zip(line, line[1:], strict=False):
                cut = dashes(start, end, 120, 80)
                lines += [cut[i : i + 2] for i in range(0, len(cut), 2)]
        walk_line(symbol["walk"], "UP")
    for element in stairs_arriving(project, spec["level"]):
        symbol = stair_arrival(element, height)  # cut as high above its level as this view's
        lines += symbol["lines"] + symbol["breaks"]
        walk_line(symbol["walk"], "DN")
    if not lines:
        return None
    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = CUT_LINE
    material.emissiveColor = CUT_LINE
    width = coin.SoDrawStyle()
    width.lineWidth = 1.5
    for node in (pick, material, width):
        group.addChild(node)
    for points in lines:
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), [(x, y, z) for x, y in points])
        line = coin.SoLineSet()
        line.numVertices.setValue(len(points))
        node = coin.SoSeparator()
        node.addChild(coords)
        node.addChild(line)
        group.addChild(node)
    for (x, y), label in labels:
        group.addChild(text_node((x, y, z), label, 18))
    return group


def annotation_node(record):
    """The view's dimensions and notes from its drawing, in black over the model, and its
    filled and masking regions under them (tetragon_detailing)."""

    from pivy import coin

    from tetragon.areas import area_plan

    drawing = drawing_of(record)
    shown_areas = area_plan(project_of(record) or {}, drawing) if drawing else None
    if not drawing or (not drawing.get("annotations") and shown_areas is None):
        return None
    normal, distance = record["spec"]["cut"] or ((0, 0, 1), 0)
    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = CUT_LINE
    material.emissiveColor = CUT_LINE
    width = coin.SoDrawStyle()
    width.lineWidth = 2  # a 1 px line can vanish on a Retina screen
    for node in (pick, material, width):
        group.addChild(node)
    plan = tuple(normal) == (0, 0, -1)
    # In a plan, over its cut fill and its regions, as Revit draws dimensions and text.
    lift = -1.5 if plan else 0.5 if record["spec"]["cut"] else 0.0
    if not plan:  # a section's or elevation's, drawn just in front of its plane
        toward = coin.SoTranslation()
        toward.translation = tuple(-5 * d for d in record["spec"]["direction"])
        group.addChild(toward)
    import tetragon_detailing

    regions = tetragon_detailing.regions_node(drawing, -distance if plan else None)
    if regions is not None:
        group.addChild(regions)

    def at(point):
        x, y = point[0], point[1]
        z = (-distance - lift) if plan else (point[2] if len(point) > 2 else 0)
        return (x, y, z)

    if shown_areas is not None and plan:
        group.addChild(area_plan_node(shown_areas, at))
    for annotation in drawing["annotations"]:
        points = [at(p) for p in annotation["points"]]
        if annotation["kind"] == "dimension" and len(points) >= 2:
            # A string: a segment between each pair of its references, each labelled, as
            # Revit's continuous dimension.
            for start, end in zip(points, points[1:], strict=False):
                group.addChild(dimension_segment(start, end, record["spec"]["direction"]))
        elif annotation["kind"] == "level" and plan:  # a spot elevation
            group.addChild(tetragon_detailing.spot_node(annotation, drawing, points[0][2]))
        elif annotation["kind"] == "detail_line":
            line = tetragon_detailing.line_node(annotation, drawing, points[0][2] if plan else None)
            group.addChild(line)
        elif annotation["kind"] == "angular_dimension":
            angle = tetragon_detailing.angular_node(
                annotation, drawing, points[0][2] if plan else None
            )
            group.addChild(angle)
        elif annotation["kind"] == "revision_cloud":
            # Revit's revision cloud, its scallops as on the sheet, and its revision's number,
            # in the view's plane.
            from tetragon.detailing import depth_of, view_frame
            from tetragon.revisions import CLOUD_ARC_MM, cloud_polyline

            to2d, to3d = view_frame(drawing)
            depth = depth_of(drawing, annotation["points"][0])
            arc = CLOUD_ARC_MM * drawing.get("scale", 100)
            ring = cloud_polyline([to2d(p) for p in annotation["points"]], arc)
            ring = [at(to3d(q, depth)) for q in ring]
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(ring), ring)
            line = coin.SoLineSet()
            line.numVertices.setValue(len(ring))
            node = coin.SoSeparator()
            node.addChild(coords)
            node.addChild(line)
            group.addChild(node)
            number = next(
                (r["number"] for r in (project_of(record) or {}).get("revisions", [])
                 if r["id"] == annotation["revision_id"]),
                "?",
            )  # fmt: skip
            group.addChild(text_node(points[0], number))
        elif annotation["kind"] == "note" and points:
            # At its size on paper, as its sheet prints it (tetragon_detailing).
            note = tetragon_detailing.note_node(annotation, drawing, points[0][2] if plan else None)
            group.addChild(note)
    return group


def area_plan_node(shown, at):
    """Revit's Area Plan in a live floor plan, as its sheet prints it (tetragon.areas): the
    level's area boundaries, violet, and a tag in each area, its type and its area."""
    import tetragon_detailing
    from pivy import coin

    from tetragon.areas import BOUNDARY_COLOR

    node = coin.SoSeparator()
    rings = [[at(p) for p in [*ring, ring[0]]] for ring in shown["boundaries"]]
    tetragon_detailing.add_lines(node, rings, BOUNDARY_COLOR, 3)
    for tag in shown["tags"]:  # in the annotations' black
        node.addChild(text_node(at(tag["point"]), "\n".join(tag["lines"]), 18))
    return node


def dimension_segment(start, end, direction):
    """One segment of a dimension string between two model points, in a view looking along
    `direction`: its line, Revit's ticks (short 45° strokes across each end) and its length
    over the line, as Revit sets dimension text. In plans, sections and elevations alike."""
    from pivy import coin

    d = [b - a for a, b in zip(start, end, strict=True)]
    length = math.sqrt(sum(v * v for v in d)) or 1
    d = [v / length for v in d]
    look = list(direction)
    # Across the line, in the view's plane: to its left as the view sees it.
    across = [d[1] * look[2] - d[2] * look[1], d[2] * look[0] - d[0] * look[2],
              d[0] * look[1] - d[1] * look[0]]  # fmt: skip
    size = math.sqrt(sum(v * v for v in across)) or 1
    across = [v / size for v in across]
    tick = [(a + b) * 120 for a, b in zip(d, across, strict=True)]
    node = coin.SoSeparator()
    for p, q in (
        (start, end),
        *(
            ([c - t for c, t in zip(point, tick, strict=True)],
             [c + t for c, t in zip(point, tick, strict=True)])
            for point in (start, end)
        ),
    ):  # fmt: skip
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, 2, [tuple(p), tuple(q)])
        line = coin.SoLineSet()
        line.numVertices.setValue(2)
        piece = coin.SoSeparator()
        piece.addChild(coords)
        piece.addChild(line)
        node.addChild(piece)
    text = coin.SoSeparator()
    move = coin.SoTranslation()
    move.translation = tuple(
        (a + b) / 2 + c * 180 for a, b, c in zip(start, end, across, strict=True)
    )
    font = coin.SoFont()
    font.name = "Sans"  # Coin's default font is a monospace one
    font.size = 22  # screen points; Retina halves the drawn size
    words = coin.SoText2()
    words.string = f"{length:.0f}"
    words.justification = coin.SoText2.CENTER
    for child in (move, font, words):
        text.addChild(child)
    node.addChild(text)
    return node


def text_node(point, text, size=20, justification="CENTER"):
    """Screen-sized text at a model point: centred on it, or ending at it (RIGHT)."""
    from pivy import coin

    group = coin.SoSeparator()
    move = coin.SoTranslation()
    move.translation = point
    font = coin.SoFont()
    font.name = "Sans"  # Coin's default font is a monospace one
    font.size = size
    words = coin.SoText2()
    lines = text.split("\n")
    words.string.setValues(0, len(lines), lines)  # a list can't be assigned
    words.spacing = 1.8  # Retina draws the default too tight
    words.justification = getattr(coin.SoText2, justification)
    for node in (move, font, words):
        group.addChild(node)
    return group


def dashes(start, end, dash, gap):
    """A dashed line's segment end points, pairwise."""
    import math

    length = math.dist(start, end)
    points, at = [], 0.0
    while at < length:
        stop = min(at + dash, length)
        points += [
            tuple(a + (b - a) * at / length for a, b in zip(start, end, strict=True)),
            tuple(a + (b - a) * stop / length for a, b in zip(start, end, strict=True)),
        ]
        at = stop + gap
    return points


GRID_BUBBLE = 400  # a grid bubble's radius in a live view, mm: 4 mm at 1:100, as on paper
LEVEL_HEAD_FONT = 22  # a level head's text, device pixels: as dimension text, to read and click


def grid_marks(project, spec, box=None, near=None):
    """The grid lines a view shows, as Revit does: in a floor plan at its cut, from start to
    end; in a section or elevation (looking along x or y) where they cross it, from below the
    model (`box`) to above it, drawn at `near` in front of it. [(start, end, centre, name)]:
    3D segments and their bubble's centre beyond the end."""
    from tetragon.grids import crossing

    grids, marks = project.get("grids", []), []
    crop = spec.get("crop")  # a cropped view draws its datums within its crop region
    if spec.get("level") and spec["cut"] is not None:
        z = -spec["cut"][1] - 0.5
        for grid in grids:
            (x0, y0), (x1, y1) = grid["start"], grid["end"]
            if crop:
                part = view_tools.clip_segment((x0, y0), (x1, y1), crop)
                if part is None:
                    continue
                (x0, y0), (x1, y1) = part
            length = math.hypot(x1 - x0, y1 - y0)
            ux, uy = (x1 - x0) / length, (y1 - y0) / length
            centre = (x1 + ux * GRID_BUBBLE, y1 + uy * GRID_BUBBLE, z)
            marks.append(((x0, y0, z), (x1, y1, z), centre, grid["name"]))
        return marks
    direction = tuple(spec.get("direction") or ())
    if box is None or direction not in ((0, 1, 0), (0, -1, 0), (1, 0, 0), (-1, 0, 0)):
        return marks
    axis = "y" if direction[1] else "x"
    if spec["cut"] is not None:  # a section: where its plane cuts
        normal, distance = spec["cut"]
        at = distance / normal[1] if axis == "y" else distance / normal[0]
    else:
        at = (box.YMin + box.YMax) / 2 if axis == "y" else (box.XMin + box.XMax) / 2
    low, high = box.ZMin - 1000, box.ZMax + 1000
    if crop:
        low, high = crop[1], crop[3]
    for grid in grids:
        across = crossing(grid, axis, at)
        if across is None or (crop and not crop[0] <= across <= crop[2]):
            continue
        x, y = (across, near) if axis == "y" else (near, across)
        marks.append(((x, y, low), (x, y, high), (x, y, high + GRID_BUBBLE), grid["name"]))
    return marks


def add_grids(group, marks, across_x=True):
    """Grid lines (dashed in segments, as level lines are) with their bubbles and names."""
    from pivy import coin

    for start, end, centre, name in marks:
        points = dashes(start, end, 900, 150)
        plan = start[2] == end[2]
        ring = [
            (
                centre[0] + GRID_BUBBLE * math.cos(t) * (1 if plan or across_x else 0),
                centre[1] + GRID_BUBBLE * (math.sin(t) if plan else 0 if across_x else math.cos(t)),
                centre[2] + (0 if plan else GRID_BUBBLE * math.sin(t)),
            )
            for t in (2 * math.pi * i / 32 for i in range(33))
        ]
        for line, pairs in ((points, True), (ring, False)):
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(line), line)
            shape = coin.SoLineSet()
            if pairs:
                shape.numVertices.setValues(0, len(line) // 2, [2] * (len(line) // 2))
            else:
                shape.numVertices.setValue(len(line))
            node = coin.SoSeparator()
            node.addChild(coords)
            node.addChild(shape)
            group.addChild(node)
        group.addChild(text_node(centre, name, 18))


def datum_node(record):
    """Revit's datums and tags: room tags (name and area), room separation lines and grid
    lines in a floor plan;
    level lines with their names and heights, and the grid lines crossing them, in sections
    and elevations."""
    import FreeCAD as App
    from pivy import coin

    from tetragon.view_tools import level_heads, room_tags

    spec, project = record["spec"], project_of(record)
    record["grid_marks"] = []  # what it draws, for clicks on the bubbles (tetragon_grid_bubbles)
    record["level_heads"] = []  # and its level heads, for clicks on them (tetragon_level_heads)
    if not project:
        return None
    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = CUT_LINE
    material.emissiveColor = CUT_LINE
    for node in (pick, material):
        group.addChild(node)
    direction = tuple(spec["direction"])
    crop = spec.get("crop")  # a cropped view draws its datums and tags within its region
    if spec.get("level"):
        z = -spec["cut"][1] - 0.5 if spec["cut"] else 0
        for (x, y), name, area in room_tags(project, spec["level"]):
            if not crop or view_tools.inside(crop, (x, y)):
                group.addChild(text_node((x, y, z), f"{name}\n{area:g} m²", 18))
        separators = [
            (tuple(s["start"]), tuple(s["end"]))
            for s in project.get("room_separators", [])
            if s["storey"] == spec["level"]
        ]
        if crop:
            separators = [
                part for a, b in separators if (part := view_tools.clip_segment(a, b, crop))
            ]
        if separators:  # Revit's room separation lines: thin, solid
            points = [(*p, z) for ends in separators for p in ends]
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(points), points)
            shape = coin.SoLineSet()
            shape.numVertices.setValues(0, len(separators), [2] * len(separators))
            node = coin.SoSeparator()
            node.addChild(coords)
            node.addChild(shape)
            group.addChild(node)
        record["grid_marks"] = grid_marks(project, spec)
        add_grids(group, record["grid_marks"])
    elif direction in ((0, 1, 0), (0, -1, 0), (1, 0, 0), (-1, 0, 0)):
        doc = App.getDocument(record["doc"])
        shapes = [o.Shape for o in doc.Objects if hasattr(o, "TetragonId") and not o.Shape.isNull()]
        if not shapes:
            return None
        box = shapes[0].BoundBox
        for shape in shapes[1:]:
            box.add(shape.BoundBox)
        across_x = direction[1] != 0  # looking along y, levels run along x
        low, high = (box.XMin, box.XMax) if across_x else (box.YMin, box.YMax)
        low, high = low - 1500, high + 500
        if crop:  # its levels across its crop region, their heads at its edge, as Revit's
            low, high = crop[0], crop[2]
        # In front of the model, toward the camera.
        near = (
            min(box.YMin, box.YMax, key=lambda v: v * direction[1])
            if across_x
            else min(box.XMin, box.XMax, key=lambda v: v * direction[0])
        )
        near -= 200 * (direction[1] if across_x else direction[0])
        width = coin.SoDrawStyle()
        width.lineWidth = 1.5
        group.addChild(width)
        for storey_id, level, label in level_heads(project):
            if crop and not crop[1] <= level <= crop[3]:
                continue
            ends = (
                [(low, near, level), (high, near, level)]
                if across_x
                else [
                    (near, low, level),
                    (near, high, level),
                ]
            )
            # Dashed as Revit's level lines, in segments: GL line stipple falls back to
            # software on macOS, and FreeCAD crashed drawing it.
            points = dashes(ends[0], ends[1], 600, 250)
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(points), points)
            line = coin.SoLineSet()
            line.numVertices.setValues(0, len(points) // 2, [2] * (len(points) // 2))
            node = coin.SoSeparator()
            node.addChild(coords)
            node.addChild(line)
            group.addChild(node)
            head = (ends[0][0], ends[0][1], level + 250)
            # The head ends where its line starts, clear of the model, as Revit's.
            group.addChild(text_node(head, label, LEVEL_HEAD_FONT, "RIGHT"))
            record["level_heads"].append((storey_id, head, label))
        record["grid_marks"] = grid_marks(project, spec, box, near)
        add_grids(group, record["grid_marks"], across_x)
    return group if group.getNumChildren() > 2 else None


def model_extent(doc_name):
    """The extent of the model's elements (xmin, ymin, zmin, xmax, ymax, zmax), or None."""
    import FreeCAD as App

    if doc_name not in App.listDocuments():
        return None
    doc = App.getDocument(doc_name)
    shapes = [o.Shape for o in doc.Objects if hasattr(o, "TetragonId") and not o.Shape.isNull()]
    if not shapes:
        return None
    box = shapes[0].BoundBox
    for shape in shapes[1:]:
        box.add(shape.BoundBox)
    return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)


def model_box(doc_name):
    """The plan extent of the model's elements (xmin, ymin, xmax, ymax), or None."""
    extent = model_extent(doc_name)
    return (extent[0], extent[1], extent[3], extent[4]) if extent else None


def marker_node(record):
    """Revit's section and elevation markers in a floor plan (tetragon.view_tools.view_markers):
    each section's line with a head at each end, each elevation's marker outside the side it
    looks at, named by its view, a head's radius 4 mm at the view's scale. A double-click on a
    head opens its view (tetragon_view_markers)."""
    from pivy import coin

    spec, project = record["spec"], project_of(record)
    record["view_markers"] = []  # (drawing id, head centres, radius), for double-clicks
    if not project or not spec.get("level") or spec["cut"] is None:
        return None
    plan = drawing_of(record)
    box = model_box(record["doc"])
    box = view_tools.marker_box(box, plan) if box else None
    size = view_tools.MARKER_MM * spec["scale"]
    cut = -spec["cut"][1]
    markers = view_tools.view_markers(project, box, size, cut_mm=cut, plan=plan) if box else []
    if not markers:
        return None
    z = -spec["cut"][1] - 0.5
    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    material = coin.SoMaterial()
    material.diffuseColor = CUT_LINE
    material.emissiveColor = CUT_LINE
    width = coin.SoDrawStyle()
    width.lineWidth = 2  # 1.5 rounds to one device pixel on a Retina screen, and vanishes
    for node in (pick, material, width):
        group.addChild(node)
    for marker in markers:
        lines, fills = view_tools.marker_shapes(marker, size)
        if marker["line"]:  # a section's line, dashed in segments as grid lines are
            lines[0] = dashes(*marker["line"], 8 * size, size)
        for index, points in enumerate(lines):
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(points), [(x, y, z) for x, y in points])
            shape = coin.SoLineSet()
            if index == 0 and marker["line"]:
                shape.numVertices.setValues(0, len(points) // 2, [2] * (len(points) // 2))
            else:
                shape.numVertices.setValue(len(points))
            node = coin.SoSeparator()
            node.addChild(coords)
            node.addChild(shape)
            group.addChild(node)
        for triangle in fills:  # the arrows, solid
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, 3, [(x, y, z) for x, y in triangle])
            face = coin.SoFaceSet()
            face.numVertices.setValue(3)
            node = coin.SoSeparator()
            node.addChild(coords)
            node.addChild(face)
            group.addChild(node)
        x, y = marker["label_at"]
        group.addChild(text_node((x, y, z), marker["label"], 18, marker["justify"]))
        heads = [(hx, hy, z) for hx, hy in marker["heads"]]
        record["view_markers"].append((marker["drawings"][0], heads, size))
    return group


def crosses(box, normal, distance):
    corners = [
        (x, y, z)
        for x in (box.XMin, box.XMax)
        for y in (box.YMin, box.YMax)
        for z in (box.ZMin, box.ZMax)
    ]
    sides = {(normal.x * x + normal.y * y + normal.z * z) >= distance for x, y, z in corners}
    return len(sides) == 2


def add_faces(parent, wires, lift):
    import Part
    from pivy import coin

    try:
        face = Part.makeFace(wires, "Part::FaceMakerBullseye")
    except Exception:
        return
    points, triangles = face.tessellate(1.0)
    if not triangles:
        return
    coords = coin.SoCoordinate3()
    coords.point.setValues(
        0, len(points), [(p.x + lift.x, p.y + lift.y, p.z + lift.z) for p in points]
    )
    faces = coin.SoIndexedFaceSet()
    indices = []
    for a, b, c in triangles:
        indices += [a, b, c, -1]
    faces.coordIndex.setValues(0, len(indices), indices)
    node = coin.SoSeparator()
    node.addChild(coords)
    node.addChild(faces)
    parent.addChild(node)


def add_lines(parent, wires, lift):
    from pivy import coin

    for wire in wires:
        points = wire.discretize(Deflection=0.5)
        if len(points) < 2:
            continue
        coords = coin.SoCoordinate3()
        coords.point.setValues(
            0, len(points), [(p.x + lift.x, p.y + lift.y, p.z + lift.z) for p in points]
        )
        line = coin.SoLineSet()
        line.numVertices.setValue(len(points))
        node = coin.SoSeparator()
        node.addChild(coords)
        node.addChild(line)
        parent.addChild(node)


def control_bar(record):
    """Revit's View Control Bar at the foot of the view: scale, visual style and temporary
    hide/isolate."""
    window = record["window"].widget()
    if not isinstance(window, QtGui.QMainWindow):
        return
    bar = QtGui.QToolBar("View Control Bar", window)
    bar.setObjectName("TetragonViewControlBar")
    bar.setMovable(False)
    bar.setIconSize(QtCore.QSize(16, 16))
    # Revit's View Scale pop-up: a scale chosen is saved to the view's drawing.
    scale = QtGui.QToolButton()
    scale.setText(f"1 : {record['spec']['scale']} ▾")
    scale.setToolTip("View Scale")
    scale.setAccessibleName("View Scale")
    scale.setPopupMode(QtGui.QToolButton.InstantPopup)
    menu = QtGui.QMenu(scale)
    from tetragon.properties import VIEW_SCALES

    for value in VIEW_SCALES:
        menu.addAction(f"1 : {value}", lambda value=value: set_scale(record, value))
    scale.setMenu(menu)
    scale.setEnabled(bool(record["spec"].get("drawing")))
    bar.addWidget(scale)
    record["scale_button"] = scale
    bar.addSeparator()
    styles = QtGui.QToolButton()
    styles.setText(f"{record['spec']['style']} ▾")
    styles.setToolTip("Visual Style")
    styles.setPopupMode(QtGui.QToolButton.InstantPopup)
    menu = QtGui.QMenu(styles)
    for name in STYLE_INDEX:
        menu.addAction(name, lambda name=name: visual_style(record, name))
    styles.setMenu(menu)
    bar.addWidget(styles)
    record["style_button"] = styles
    bar.addSeparator()
    hide = QtGui.QToolButton()
    hide.setText("Temporary Hide/Isolate ▾")
    hide.setPopupMode(QtGui.QToolButton.InstantPopup)
    menu = QtGui.QMenu(hide)
    for command, name, keys, _ in view_tools.SHORTCUTS:
        if "Temporary" in name:
            label = f"{name.replace('Temporary ', '')}\t{view_tools.keys_text(keys)}"
            menu.addAction(label, lambda command=command: run(record, command))
    hide.setMenu(menu)
    bar.addWidget(hide)
    window.addToolBar(Qt.BottomToolBarArea, bar)
    record["bar"] = bar


def set_scale(record, scale):
    """The View Control Bar's View Scale: the view's drawing saved at the scale chosen."""
    import FreeCAD as App
    import tetragon_place

    from tetragon.properties import view_edited

    drawing = drawing_of(record)
    session = tetragon_place.session_for(App.getDocument(record["doc"]))
    if drawing is None or session is None or not session.can_edit():
        tetragon_place.message("Open the project live to set its views' scales.", error=True)
        return
    try:
        changed = view_edited(session.project, drawing["id"], "scale", scale)
    except ValueError as exc:
        tetragon_place.message(f"{exc}.", error=True)
        return
    session.edit(
        (),
        (),
        f"View Scale = 1 : {scale}",
        lambda ok, text: tetragon_place.message(text, error=not ok),
        drawings=[changed],
    )


def run(record, command):
    import FreeCADGui as Gui

    try:
        mdi().setActiveSubWindow(record["window"])
    except RuntimeError:
        return
    Gui.runCommand(command)


def follow_drawing(record):
    """A view's spec from its drawing as the project has it now: renamed, its tab follows; a
    plan whose level moved, its view range. The section box stays. A view whose drawing is
    gone from the project (an undone Duplicate View) closes, as Revit closes a deleted view."""
    drawing = drawing_of(record)
    if drawing is None:
        if record["spec"].get("drawing") and project_of(record) is not None:
            QtCore.QTimer.singleShot(0, record["window"].close)
        return
    spec = view_tools.view_spec(drawing, project_of(record))
    if record["spec"].get("section_box"):
        spec["section_box"] = record["spec"]["section_box"]
    if spec["title"] != record["spec"]["title"]:
        record["window"].widget().setWindowTitle(spec["title"])
    if record.get("scale_button") is not None:
        record["scale_button"].setText(f"1 : {spec['scale']} ▾")
    record["spec"] = spec


def model_changed(doc_name):
    """A live model followed a revision: cut its open views again."""
    for record in list(_views.values()):
        if record["doc"] == doc_name:
            try:
                follow_drawing(record)
                cut(record)
                background(record)
            except RuntimeError:  # the view closed
                _views.pop(id(record["window"].widget()), None)


def open_drawing(doc, drawing, project):
    return open_view(doc, view_tools.view_spec(drawing, project))


def open_default_3d(doc):
    return open_view(doc, view_tools.default_3d_spec())


def adopt(doc):
    """Make a model's first window Revit's {3D} view. It is found by its title, the document's
    label: just after opening, the active window can still be FreeCAD's Start page."""
    import FreeCAD as App
    import FreeCADGui as Gui

    if not App.GuiUp or mdi() is None:
        return None
    views = Gui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")
    windows = [
        w
        for w in mdi().subWindowList()
        if w.widget() is not None and w.widget().windowTitle().startswith(f"{doc.Label} :")
    ]
    if not views or not windows:
        return None
    window = windows[0]
    window.widget().setWindowTitle(view_tools.default_3d_spec()["title"])
    return register(doc, view_tools.default_3d_spec(), views[0], window)


class NewFloorPlan(QtGui.QDialog):
    """Revit's New Floor Plan: the levels to make plans of, those without one listed unless
    Do not duplicate existing views is cleared. With `mode` "ceiling", its New RCP: the levels
    to make reflected ceiling plans of."""

    def __init__(self, project, parent=None, mode="cut"):
        super().__init__(parent)
        from tetragon import placing

        ceiling = mode == "ceiling"
        self.setWindowTitle("New RCP" if ceiling else "New Floor Plan")
        self.project = project
        self.planned = placing.planned_levels(project, mode)
        layout = QtGui.QVBoxLayout(self)
        layout.addWidget(
            QtGui.QLabel("Reflected Ceiling Plan views:" if ceiling else "Floor Plan views:")
        )
        self.levels = QtGui.QListWidget()
        self.levels.setSelectionMode(QtGui.QAbstractItemView.ExtendedSelection)
        self.levels.setAccessibleName("Levels")
        layout.addWidget(self.levels)
        self.unique = QtGui.QCheckBox("Do not duplicate existing views")
        self.unique.setChecked(True)
        self.unique.toggled.connect(self.fill)
        layout.addWidget(self.unique)
        buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.fill()

    def fill(self):
        self.levels.clear()
        storeys = sorted(self.project["storeys"], key=lambda s: s["elevation_mm"])
        for storey in storeys:
            if self.unique.isChecked() and storey["id"] in self.planned:
                continue
            item = QtGui.QListWidgetItem(storey["name"])
            item.setData(Qt.UserRole, storey["id"])
            self.levels.addItem(item)
        if self.levels.count():
            self.levels.item(0).setSelected(True)

    def chosen(self):
        return [item.data(Qt.UserRole) for item in self.levels.selectedItems()]


def duplicate_view(session=None, drawing_id=None, detailing=False):
    """Revit's Duplicate View (or Duplicate with Detailing): a copy of the view in front, or
    of `drawing_id`, saved to the project; the copy opens."""
    import FreeCAD as App
    import tetragon_place

    from tetragon import placing

    session = session or tetragon_place.session_for(App.ActiveDocument)
    if session is None or not session.can_edit():
        tetragon_place.message("Open a project live to duplicate its views.", error=True)
        return None
    if drawing_id is None:
        record = active_record()
        drawing_id = (record or {}).get("spec", {}).get("drawing")
    if drawing_id is None:
        tetragon_place.message(
            "Open a floor plan, section or elevation to duplicate it.", error=True
        )
        return None
    try:
        copy = placing.view_duplicated(session.project, drawing_id, detailing)
    except ValueError as exc:
        tetragon_place.message(f"{exc}.", error=True)
        return None
    doc_name = session.doc_name

    def done(ok, text):
        tetragon_place.message(text, error=not ok)
        if ok:
            saved = next(d for d in session.project["drawings"] if d["id"] == copy["id"])
            open_drawing(App.getDocument(doc_name), saved, session.project)

    session.edit((), (), f"Duplicate View: {copy['title']}", done, drawings=[copy])
    return copy


def new_floor_plan(dialog=None, mode="cut"):
    """View › Floor Plan: plans of the levels chosen, saved to the project; the first opens.
    With `mode` "ceiling", View › Reflected Ceiling Plan."""
    import FreeCAD as App
    import tetragon_place

    from tetragon import placing

    doc = App.ActiveDocument
    session = tetragon_place.session_for(doc)
    if session is None or not session.can_edit():
        tetragon_place.message("Open a project live to make views of it.", error=True)
        return None
    dialog = dialog or NewFloorPlan(session.project, mode=mode)
    if dialog.exec_() != QtGui.QDialog.Accepted or not dialog.chosen():
        return None
    project, plans = session.project, []
    for storey_id in dialog.chosen():
        plan = placing.floor_plan(project, storey_id, mode=mode)
        plans.append(plan)
        project = {**project, "drawings": [*project.get("drawings", []), plan]}
    doc_name = session.doc_name

    def done(ok, text):
        tetragon_place.message(text, error=not ok)
        if ok:
            saved = next(d for d in session.project["drawings"] if d["id"] == plans[0]["id"])
            open_drawing(App.getDocument(doc_name), saved, session.project)

    names = ", ".join(p["title"] for p in plans)
    what = "Ceiling Plan" if mode == "ceiling" else "Floor Plan"
    session.edit((), (), f"{what}: {names}", done, drawings=plans)
    return plans
