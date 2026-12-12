"""Revit's detailing drawn in a live view: a view's filled and masking regions, with the same
fill patterns and line styles its sheet prints, and its notes as Revit's Text (tetragon.detailing).

A region lies over the model and under the view's other annotations: in a floor plan just above
its cut fill, so a masking region hides the walls it covers and dimensions and text stay on top.
"""

from __future__ import annotations

import math

from tetragon import detailing

# A floor plan's layers over its cut plane, mm: the cut fill lies 0.5 above it (tetragon_views).
FILL_LIFT = 1.0
LINE_LIFT = 1.2


def regions_node(drawing, plan_z=None, families=None):
    """A Coin separator drawing the drawing's regions in their order, or None without any.
    `plan_z`: a floor plan's cut height, where its regions lie; else they lie at their points'
    depth in the view."""
    from pivy import coin

    from tetragon import detail_components

    shown = (*detailing.REGIONS, *detail_components.KINDS)
    regions = [a for a in drawing.get("annotations", []) if a["kind"] in shown]
    if not regions:
        return None
    to2d, to3d = detailing.view_frame(drawing)
    scale = drawing.get("scale", 100)
    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    light = coin.SoLightModel()
    light.model = coin.SoLightModel.BASE_COLOR  # its colour as printed, unshaded
    group.addChild(pick)
    group.addChild(light)
    for annotation in regions:
        depth = detailing.depth_of(drawing, annotation["points"][0])
        ring = [to2d(p) for p in annotation["points"]]

        def place(q, lift, depth=depth):
            x, y, z = to3d(q, depth)
            return (x, y, plan_z + lift) if plan_z is not None else (x, y, z)

        node = coin.SoSeparator()
        if annotation["kind"] in detail_components.KINDS:
            # Revit's detail component: its symbols, hatched shapes masking what lies under
            # them, as on its sheet.
            shapes = detail_components.drawn(annotation, ring, families=families)
            for poly, name in shapes["hatches"]:
                placed = [place(q, FILL_LIFT) for q in poly]
                add_faces(node, placed, detailing.triangles(poly), "#ffffff")
                lines = detailing.pattern(name, poly, scale, scale)
                add_lines(node, [[place(a, LINE_LIFT), place(b, LINE_LIFT)] for a, b in lines],
                          "#000000", 1.0)  # fmt: skip
            for poly in shapes["solids"]:
                add_faces(node, [place(q, FILL_LIFT) for q in poly], detailing.triangles(poly),
                          "#000000")  # fmt: skip
            add_lines(node, [[place(q, LINE_LIFT) for q in line] for line in shapes["lines"]],
                      "#000000", 1.5)  # fmt: skip
            group.addChild(node)
            continue
        fill = detailing.region_fill(annotation)
        if fill:
            add_faces(node, [place(q, FILL_LIFT) for q in ring], detailing.triangles(ring), fill)
        else:
            lines = detailing.pattern(annotation["fill_pattern"], ring, scale, scale)
            segments = [[place(a, LINE_LIFT), place(b, LINE_LIFT)] for a, b in lines]
            add_lines(node, segments, annotation["fill_color"], 1.0)
        _, _, dash, pixels = detailing.LINE_STYLES[annotation.get("line_style", "thin")]
        if pixels:
            closed = [place(q, LINE_LIFT) for q in ring]
            if dash:
                pieces = detailing.dashes(ring, dash[0] * scale, dash[1] * scale, closed=True)
                segments = [[place(a, LINE_LIFT), place(b, LINE_LIFT)] for a, b in pieces]
            else:
                segments = [closed + closed[:1]]
            add_lines(node, segments, "#000000", pixels)
        group.addChild(node)
    return group


def rgb(colour):
    return tuple(int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))


def add_faces(parent, points, triangles, colour):
    from pivy import coin

    if not triangles:
        return
    node = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor = rgb(colour)
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, len(points), points)
    faces = coin.SoIndexedFaceSet()
    indices = [i for triangle in triangles for i in (*triangle, -1)]
    faces.coordIndex.setValues(0, len(indices), indices)
    for child in (material, coords, faces):
        node.addChild(child)
    parent.addChild(node)


def add_lines(parent, polylines, colour, pixels):
    """Polylines in one colour and width, as one line set."""
    from pivy import coin

    polylines = [p for p in polylines if len(p) >= 2]
    if not polylines:
        return
    node = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor = rgb(colour)
    style = coin.SoDrawStyle()
    style.lineWidth = pixels
    points = [p for line in polylines for p in line]
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, len(points), points)
    lines = coin.SoLineSet()
    counts = [len(line) for line in polylines]
    lines.numVertices.setValues(0, len(counts), counts)
    for child in (material, style, coords, lines):
        node.addChild(child)
    parent.addChild(node)


def note_node(annotation, drawing, plan_z=None):
    """A note as Revit draws text in a view: at its size on paper times the view's scale, so it
    zooms with the model and stands where its sheet prints it, its lines aligned about its
    point, bold or on an opaque box as its type says, with its leader. `plan_z`: a floor plan's
    height for it; else it lies at its point's depth in the view, facing the viewer."""
    from pivy import coin

    to2d, to3d = detailing.view_frame(drawing)
    scale = drawing.get("scale", 100)
    size = annotation.get("font_mm", 3) * scale
    depth = detailing.depth_of(drawing, annotation["points"][0])
    ox, oy = annotation.get("offset_mm", (0, 0))  # on paper, its y down
    at = to2d(annotation["points"][0])
    origin = (at[0] + ox * scale, at[1] - oy * scale)

    def place(q, lift=0.0, depth=depth):
        x, y, z = to3d(q, depth)
        return (x, y, plan_z + lift) if plan_z is not None else (x, y, z)

    group = coin.SoSeparator()
    light = coin.SoLightModel()
    light.model = coin.SoLightModel.BASE_COLOR
    group.addChild(light)
    box = detailing.text_box(annotation, size, origin)
    turn = math.radians(annotation.get("rotation_deg", 0))

    def turned(q):  # about the note's point, as its sheet turns it
        dx, dy = q[0] - origin[0], q[1] - origin[1]
        c, s = math.cos(turn), math.sin(turn)
        return (origin[0] + dx * c - dy * s, origin[1] + dx * s + dy * c)

    if annotation.get("background") == "opaque":
        pad = 0.3 * size
        x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
        corners = [turned(q) for q in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        add_faces(group, [place(q, -0.1) for q in corners], [(0, 1, 2), (0, 2, 3)], "#ffffff")
        if annotation.get("boxed"):  # a keynote's key, boxed as Revit's keynote tag
            add_lines(group, [[place(q) for q in [*corners, corners[0]]]], "#000000", 1.5)
    leader = detailing.leader(
        annotation, box, scale, [to2d(p) for p in annotation.get("leader", [])]
    )
    if leader:
        path, head = leader
        add_lines(group, [[place(turned(q)) for q in path]], "#000000", 1.5)
        ring = [place(turned(q)) for q in head]
        add_faces(group, ring, [(0, k, k + 1) for k in range(1, len(ring) - 1)], "#000000")
    # The text's own frame: x along the view's right, y up it, turned by its rotation.
    a, b = place(turned((origin[0] + 1, origin[1]))), place(turned((origin[0], origin[1] + 1)))
    o = place(origin)
    right = [a[i] - o[i] for i in range(3)]
    up = [b[i] - o[i] for i in range(3)]
    normal = [right[1] * up[2] - right[2] * up[1], right[2] * up[0] - right[0] * up[2],
              right[0] * up[1] - right[1] * up[0]]  # fmt: skip
    frame = coin.SoMatrixTransform()
    frame.matrix = coin.SbMatrix(*right, 0, *up, 0, *normal, 0, *o, 1)
    material = coin.SoMaterial()
    material.diffuseColor = (0, 0, 0)
    font = coin.SoFont()
    font.name = "Sans"
    font.size = size
    text = coin.SoAsciiText()
    lines = detailing.text_lines(annotation)
    text.string.setValues(0, len(lines), lines)
    text.spacing = detailing.LINE_SPACING
    text.justification = {
        "left": coin.SoAsciiText.LEFT,
        "center": coin.SoAsciiText.CENTER,
        "right": coin.SoAsciiText.RIGHT,
    }[annotation.get("align", "left")]
    words = coin.SoSeparator()
    for child in (frame, material, font, text):
        words.addChild(child)
    group.addChild(words)
    # Coin has no bold font to ask for: bold text is drawn again, a hair to the right.
    if annotation.get("bold"):
        bolder = coin.SoSeparator()
        shift = coin.SoTranslation()
        shift.translation = (0.04 * size, 0, 0)
        for child in (frame, shift, material, font, text):
            bolder.addChild(child)
        group.addChild(bolder)
    return group


def line_node(annotation, drawing, plan_z=None):
    """A detail line in its line style, as its sheet prints it: dashes a dash and gap on paper
    times the view's scale apart (drawn as segments: GL's line stipple crashes on macOS)."""
    from pivy import coin

    to2d, to3d = detailing.view_frame(drawing)
    scale = drawing.get("scale", 100)
    depth = detailing.depth_of(drawing, annotation["points"][0])
    points = [to2d(p) for p in annotation["points"]]

    def place(q):
        x, y, z = to3d(q, depth)
        return (x, y, plan_z) if plan_z is not None else (x, y, z)

    _, _, dash, pixels = detailing.LINE_STYLES[annotation.get("line_style", "thin")]
    if dash:
        pieces = detailing.dashes(points, dash[0] * scale, dash[1] * scale)
        polylines = [[place(a), place(b)] for a, b in pieces]
    else:
        polylines = [[place(q) for q in points]]
    group = coin.SoSeparator()
    add_lines(group, polylines, "#000000", pixels)
    return group


def angular_node(annotation, drawing, plan_z=None):
    """An angular dimension as its sheet prints it (tetragon.detailing.angular): its arc,
    witness lines and ticks at paper size times the view's scale, and its angle along the arc."""
    from pivy import coin

    to2d, to3d = detailing.view_frame(drawing)
    scale = drawing.get("scale", 100)
    depth = detailing.depth_of(drawing, annotation["points"][0])
    drawn = detailing.angular([to2d(p) for p in annotation["points"]], scale)

    def place(q):
        x, y, z = to3d(q, depth)
        return (x, y, plan_z) if plan_z is not None else (x, y, z)

    group = coin.SoSeparator()
    lines = [drawn["arc"], *drawn["witnesses"], *drawn["ticks"]]
    # 2 px, as the view's other dimensions: 1.5 rounds to one device pixel on Retina.
    add_lines(group, [[place(q) for q in line] for line in lines], "#000000", 2)
    x, y, turn = drawn["label"]
    note = {**annotation, "kind": "note", "text": drawn["text"], "offset_mm": (0, 0),
            "leader": [], "align": "center", "rotation_deg": turn,
            "font_mm": detailing.DIMENSION_TEXT_MM, "points": [[*to3d((x, y), depth)]]}  # fmt: skip
    group.addChild(note_node(note, drawing, plan_z))
    return group


def spot_node(annotation, drawing, plan_z=None):
    """A spot elevation as its sheet prints it: its marker at paper size times the view's
    scale, and its height in metres over it."""
    from pivy import coin

    to2d, to3d = detailing.view_frame(drawing)
    scale = drawing.get("scale", 100)
    point = annotation["points"][0]
    depth = detailing.depth_of(drawing, point)
    ox, oy = annotation.get("offset_mm", (0, 0))
    x, y = to2d(point)
    lines, label = detailing.spot_marker(x + ox * scale, y - oy * scale, scale)

    def place(q):
        x, y, z = to3d(q, depth)
        return (x, y, plan_z) if plan_z is not None else (x, y, z)

    group = coin.SoSeparator()
    add_lines(group, [[place(q) for q in line] for line in lines], "#000000", 1.5)
    text = f"{point[2] / 1000:+.3f}" + (
        f" · {annotation['text']}" if annotation.get("text") else ""
    )
    note = {**annotation, "kind": "note", "text": text, "offset_mm": (0, 0), "leader": [],
            "points": [[*to3d(label, depth)]]}  # fmt: skip
    group.addChild(note_node(note, drawing, plan_z))
    return group


def legend_node(annotation, drawing, plan_z=None):
    """Revit's Legend in a view, as its sheet prints it (tetragon.legends.layout): its box, its
    swatches and their labels at their size on paper times the view's scale, its top left
    corner at its point. In a floor plan its box is filled white over the model."""
    from pivy import coin

    from tetragon import legends

    to2d, to3d = detailing.view_frame(drawing)
    scale = drawing.get("scale", 100)
    depth = detailing.depth_of(drawing, annotation["points"][0])
    ax, ay = to2d(annotation["points"][0])
    ox, oy = annotation.get("offset_mm", (0, 0))  # on paper, its y down
    ax, ay = ax + ox * scale, ay - oy * scale
    drawn = legends.layout(annotation)

    def view(q):
        return (ax + q[0] * scale, ay + q[1] * scale)

    def place(q, lift=0.0):
        x, y, z = to3d(view(q), depth)
        return (x, y, plan_z + lift) if plan_z is not None else (x, y, z)

    group = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    light = coin.SoLightModel()
    light.model = coin.SoLightModel.BASE_COLOR
    group.addChild(pick)
    group.addChild(light)
    frame = drawn["frame"]
    if plan_z is not None:
        add_faces(group, [place(q, -0.3) for q in frame], [(0, 1, 2), (0, 2, 3)], "#ffffff")
    add_lines(group, [[place(q) for q in [*frame, frame[0]]]], "#000000", 2.0)
    for poly, colour in drawn["fills"]:
        add_faces(group, [place(q, -0.2) for q in poly], detailing.triangles(poly), colour)
    for poly in drawn["solids"]:
        add_faces(group, [place(q, -0.2) for q in poly], detailing.triangles(poly), "#000000")
    for poly, name, colour in drawn["hatches"]:
        lines = detailing.pattern(name, poly, 1.0, scale)
        add_lines(group, [[place(a, -0.1), place(b, -0.1)] for a, b in lines], colour, 1.0)
    for line, style in drawn["lines"]:
        _, _, dash, pixels = detailing.LINE_STYLES[style]
        if dash:
            pieces = detailing.dashes(line, dash[0], dash[1])
            add_lines(group, [[place(a, -0.1), place(b, -0.1)] for a, b in pieces], "#000000",
                      pixels)  # fmt: skip
        else:
            add_lines(group, [[place(q, -0.1) for q in line]], "#000000", pixels)
    for tx, ty, text, size, bold in drawn["texts"]:
        point = to3d(view((tx, ty)), depth)
        note = {"kind": "note", "text": text, "font_mm": size, "bold": bold,
                "points": [list(point)]}  # fmt: skip
        group.addChild(note_node(note, drawing, plan_z))
    return group
