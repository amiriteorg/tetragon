"""A view as a DXF drawing, as Revit's Export › CAD Formats › DXF writes one.

The view is its own sheet as Tetragon draws it (tetragon.architectural_drawings, or
tetragon.drawings for an outline sheet), without that sheet's border and title block
(sheet_composition.content). Its lines, arcs, circles and text are written in model
millimetres at full size: a plan in the project's own x and y, so the plans of every level lie
over one another; a section or elevation across the view, left to right as it looks, and up
in z. The sheet records where its view lies on the paper in `data-view-frame` (paper mm left
and top, the scale, and the view's own minimum x and y there).

Each line goes on a layer by what it draws, in the AIA CAD layer names Revit's export uses
(A-WALL, A-DOOR, A-GLAZ, A-ANNO-DIMS, ...): a cut element by its category, an annotation by
its kind. Lines drawn of the building as it stood go on the same layers with -E, those
demolished with -D. Projected lines (seen beyond a cut, or in an elevation) are one layer per
view. Fills are written as their outlines; white fills (masks behind text) are left out, as
are raster images. Dashed lines get a line type of their own, at the dash lengths the sheet
prints them at times its scale. Text is TEXT at its cap height on the sheet (0.7 of its font
size) times the scale, turned and aligned as drawn.

The file is DXF R12 (AC1009), ASCII, in the ANSI_1252 code page: the version every CAD
program reads. Standard library only.
"""

from __future__ import annotations

import math
import re
from xml.etree import ElementTree as ET

SVG = "{http://www.w3.org/2000/svg}"
CAP_HEIGHT = 0.7  # a sans-serif's cap height in ems: DXF text height is a cap height

# A cut element's layer, by its kind (tetragon.models).
CATEGORY_LAYERS = {
    "wall": "A-WALL",
    "door": "A-DOOR",
    "window": "A-GLAZ",
    "slab": "A-FLOR",
    "column": "A-COLS",
    "roof": "A-ROOF",
    "dormer": "A-ROOF-DORM",
    "stair": "A-FLOR-STRS",
    "balcony": "A-BALC",
    "sweep": "A-WALL-TRIM",
    "cornice": "A-WALL-TRIM",
    "gutter": "A-ROOF-GUTR",
    "railing": "A-FLOR-HRAL",
    "ceiling": "A-CLNG",
    "model_text": "A-GENM",  # Revit's Generic Models
    "form": "A-GENM",
    "curtain_system": "A-GLAZ-CWMG",  # curtain wall mullions and glass
    "toposurface": "C-TOPO",  # Revit's Topography
    "paint": "A-WALL-FINI",  # a wall's finish
    "fixture": "A-FLOR-CASE",  # what plans cut of fixtures is their casework (CUT_FIXTURES)
}
# What a plan cuts as one: its walls joined, its interior walls (architectural_drawings).
CUT_GROUPS = {"joined-walls": "wall", "interior-walls": "wall"}
# Everything else, by the class it is drawn with (its own, or the nearest group's).
CLASS_LAYERS = {
    "material-hatch": "A-WALL-PATT",
    "earth-hatch": "A-WALL-PATT",
    "cut-outline": "A-WALL",
    "door-swing": "A-DOOR",
    "door-leaf": "A-DOOR",
    "window-sill": "A-GLAZ",
    "opening-above": "A-GLAZ",
    "opening-tag": "A-ANNO-TEXT",
    "dimension": "A-ANNO-DIMS",
    "dimension-label": "A-ANNO-DIMS",
    "angular-dimension": "A-ANNO-DIMS",
    "annotation-note": "A-ANNO-TEXT",
    "annotation-street": "A-ANNO-TEXT",
    "annotation-address": "A-ANNO-TEXT",
    "leader": "A-ANNO-TEXT",
    "leader-head": "A-ANNO-TEXT",
    "grid": "S-GRID",
    "grid-head": "S-GRID",
    "grid-name": "S-GRID",
    "level": "A-ANNO-LEVL",
    "level-head": "A-ANNO-LEVL",
    "level-label": "A-ANNO-LEVL",
    "annotation-level": "A-ANNO-LEVL",
    "stair-below": "A-FLOR-STRS",
    "stair-above": "A-FLOR-STRS",
    "stair-break": "A-FLOR-STRS",
    "stair-walk": "A-FLOR-STRS",
    "stair-hatch": "A-FLOR-STRS",
    "stair-up": "A-FLOR-STRS",
    "stair-down": "A-FLOR-STRS",
    "room-tag": "A-AREA-IDEN",
    "room-wash": "A-AREA-PATT",
    "room-separator": "A-AREA-BNDY",
    "color-fill": "A-AREA-PATT",
    "color-fill-legend": "A-ANNO-LGND",
    "area-boundary": "A-AREA-BNDY",
    "area-tag": "A-AREA-IDEN",
    "floor-surface": "A-FLOR-PATT",
    "surface": "A-FLOR-PATT",
    "surface-edge": "A-FLOR-PATT",
    "surface-pattern": "A-FLOR-PATT",
    "detail-line": "A-DETL",
    "filled-region": "A-DETL-PATT",
    "masking-region": "A-DETL-PATT",
    "revision-cloud": "A-ANNO-REVS",
    "revision-tag": "A-ANNO-REVS",
    "section-marker": "A-ANNO-SYMB",
    "section-line": "A-ANNO-SYMB",
    "view-marker": "A-ANNO-SYMB",
    "grid-north": "A-ANNO-SYMB",
    "party-line": "C-PROP-LINE",
    "annotation-party_line": "C-PROP-LINE",
    "ceiling": "A-CLNG",
    "ceiling-grid": "A-CLNG-GRID",
    "ceiling-tag": "A-CLNG-IDEN",
    "callout": "A-ANNO-SYMB",
    "ground-line": "A-ELEV-OTLN",
}
# Projected lines: one layer for the view's kind.
PROJECTION_LAYERS = {"plan": "A-FLOR-OTLN", "site": "A-FLOR-OTLN", "section": "A-SECT-OTLN"}
STATUS = {"phase-existing": "-E", "phase-demolished": "-D"}
LAYER_COLORS = {  # AutoCAD colour index, by layer name's first parts
    "A-WALL": 7, "A-WALL-PATT": 8, "A-WALL-TRIM": 7, "A-DOOR": 3, "A-GLAZ": 4, "A-FLOR": 2,
    "A-FLOR-STRS": 2, "A-FLOR-PATT": 8, "A-FLOR-OTLN": 8, "A-COLS": 7, "A-ROOF": 6,
    "A-ROOF-DORM": 6, "A-ROOF-GUTR": 6, "A-BALC": 5, "A-ANNO-DIMS": 1, "A-ANNO-TEXT": 7,
    "A-ANNO-LEVL": 1, "A-ANNO-SYMB": 1, "A-ANNO-REVS": 1, "A-ANNO-LGND": 7, "S-GRID": 1,
    "A-AREA-IDEN": 7, "A-AREA-BNDY": 6, "A-AREA-PATT": 8, "A-DETL": 7, "A-DETL-PATT": 8,
    "A-SECT-OTLN": 8, "A-ELEV-OTLN": 7, "C-PROP-LINE": 1, "A-FLOR-HRAL": 5, "A-CLNG": 4,
    "A-CLNG-GRID": 8, "A-CLNG-IDEN": 7, "A-FLOR-CASE": 2, "A-GRND": 7,
}  # fmt: skip
# ISO 128-20 lineweights in 1/100 mm (DXF group code 370), by AIA layer base.
LAYER_LINEWEIGHTS = {
    "A-WALL": 50, "A-GRND": 50,
    "A-FLOR": 35, "A-ROOF": 35, "A-ROOF-DORM": 35, "A-COLS": 35, "A-ELEV-OTLN": 35,
    "A-DOOR": 25, "A-FLOR-STRS": 25, "A-BALC": 25, "A-FLOR-CASE": 25, "A-WALL-TRIM": 25,
    "A-GLAZ": 18, "A-FLOR-HRAL": 18, "A-CLNG": 18, "A-SECT-OTLN": 18, "A-ROOF-GUTR": 18,
    "A-DETL": 18,
    "A-WALL-PATT": 13, "A-FLOR-PATT": 13, "A-FLOR-OTLN": 13, "A-ANNO-DIMS": 13,
    "A-ANNO-TEXT": 13, "A-ANNO-LEVL": 13, "A-ANNO-SYMB": 13, "A-ANNO-REVS": 13,
    "A-ANNO-LGND": 13, "S-GRID": 13, "A-AREA-IDEN": 13, "A-AREA-BNDY": 13, "A-AREA-PATT": 13,
    "A-DETL-PATT": 13, "A-CLNG-GRID": 13, "A-CLNG-IDEN": 13, "C-PROP-LINE": 13,
}  # fmt: skip
SKIPPED = {"defs", "pattern", "clipPath", "mask", "symbol", "marker", "title", "desc", "style",
           "linearGradient", "radialGradient", "image", "use", "metadata"}  # fmt: skip
WHITE = {"white", "#fff", "#ffffff", "rgb(255,255,255)", "rgb(255, 255, 255)"}
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PATH_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TRANSFORM = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")


def drawing_dxf(svg, drawing, project):
    """The DXF (text) of a drawing's view, from the drawing's own sheet SVG."""
    from tetragon.sheet_composition import content

    head, body = content(svg, drawing)
    frame = re.search(r'<svg\b[^>]*\bdata-view-frame="([^"]+)"', svg)
    if frame is None:
        raise ValueError(f"{drawing['title']}: its sheet doesn't say where its view lies")
    left, top, scale, xmin, ymin = map(float, frame.group(1).split())
    # Paper mm -> the view's own mm, y up (see the module's docstring).
    to_view = (scale, 0.0, 0.0, -scale, (xmin - left * scale), -(ymin - top * scale))
    root = ET.fromstring(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        f"{body}</svg>"
    )
    kinds = {**CUT_GROUPS, **{e["id"]: e["kind"] for e in project.get("elements", [])}}
    projected = PROJECTION_LAYERS.get(drawing["kind"], "A-ELEV-OTLN")
    writer = Writer(css_rules(head))
    writer.walk(root, to_view, {}, "", "", kinds, projected)
    return writer.dxf()


def css_rules(head):
    """{class: {property: value}} of a sheet's <style> rules that select one class."""
    rules = {}
    for style in re.findall(r"<style>(.*?)</style>", head, flags=re.S):
        for selectors, declarations in re.findall(r"([^{}]+)\{([^}]*)\}", style):
            values = dict(
                (k.strip(), v.strip())
                for k, _, v in (d.partition(":") for d in declarations.split(";"))
                if k.strip()
            )
            for selector in selectors.split(","):
                selector = selector.strip()
                if re.fullmatch(r"\.[\w-]+", selector):
                    rules.setdefault(selector[1:], {}).update(values)
    return rules


def multiply(a, b):
    """The affine a after b, each (a, b, c, d, e, f) as SVG's matrix()."""
    return (
        a[0] * b[0] + a[2] * b[1],
        a[1] * b[0] + a[3] * b[1],
        a[0] * b[2] + a[2] * b[3],
        a[1] * b[2] + a[3] * b[3],
        a[0] * b[4] + a[2] * b[5] + a[4],
        a[1] * b[4] + a[3] * b[5] + a[5],
    )


def parse_transform(text):
    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for name, args in _TRANSFORM.findall(text or ""):
        v = [float(n) for n in _NUMBER.findall(args)]
        if name == "matrix" and len(v) == 6:
            step = tuple(v)
        elif name == "translate":
            step = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            step = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate":
            a = math.radians(v[0])
            c, s = math.cos(a), math.sin(a)
            step = (c, s, -s, c, 0, 0)
            if len(v) == 3:
                step = multiply(
                    multiply((1, 0, 0, 1, v[1], v[2]), step), (1, 0, 0, 1, -v[1], -v[2])
                )
        elif name == "skewX":
            step = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewY":
            step = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        else:
            continue
        matrix = multiply(matrix, step)
    return matrix


def apply(m, p):
    return m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5]


def similarity(m):
    """The uniform scale of a matrix that keeps circles circles, else None."""
    a, b, c, d = m[:4]
    sx, sy = math.hypot(a, b), math.hypot(c, d)
    if sx == 0 or abs(sx - sy) > 1e-6 * sx or abs(a * c + b * d) > 1e-6 * sx * sy:
        return None
    return sx


def determinant(m):
    return m[0] * m[3] - m[1] * m[2]


def arc_centre(start, end, rx, ry, rotation, large, sweep):
    """SVG's elliptical arc in centre form (SVG 1.1 F.6.5): centre, radii, start angle and
    sweep (radians, in the arc's own y-down frame)."""
    phi = math.radians(rotation)
    cos, sin = math.cos(phi), math.sin(phi)
    dx, dy = (start[0] - end[0]) / 2, (start[1] - end[1]) / 2
    x1, y1 = cos * dx + sin * dy, -sin * dx + cos * dy
    rx, ry = abs(rx), abs(ry)
    grow = (x1 * x1) / (rx * rx) + (y1 * y1) / (ry * ry)
    if grow > 1:
        rx, ry = rx * math.sqrt(grow), ry * math.sqrt(grow)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    k = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        k = -k
    cx1, cy1 = k * rx * y1 / ry, -k * ry * x1 / rx
    cx = cos * cx1 - sin * cy1 + (start[0] + end[0]) / 2
    cy = sin * cx1 + cos * cy1 + (start[1] + end[1]) / 2

    def angle(ux, uy, vx, vy):
        return math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)

    theta = angle(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    delta = angle((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    return (cx, cy), rx, ry, phi, theta, delta


def subpaths(d):
    """A path's subpaths, each ([[x, y, bend]], closed) in its own units. A vertex's bend is 0
    for a straight segment to the next, or the arc to it in centre form (arc_centre, tagged
    "arc"); curves come as the points of their flattening."""
    tokens = _PATH_TOKEN.findall(d or "")
    out, points, closed = [], [], False
    x = y = sx = sy = 0.0
    last_control = None
    command = None
    i = 0

    def take(n):
        nonlocal i
        values = [float(t) for t in tokens[i : i + n]]
        i += n
        return values

    def flush():
        nonlocal points, closed
        if len(points) > 1:
            out.append((points, closed))
        points, closed = [], False

    while i < len(tokens):
        token = tokens[i]
        if token.isalpha():
            command = token
            i += 1
            if command in "Zz":
                if points:
                    closed = True
                    x, y = sx, sy
                    flush()
                last_control = None
                continue
        elif command is None:
            break
        relative = command.islower()
        c = command.upper()
        ox, oy = (x, y) if relative else (0.0, 0.0)
        if c == "M":
            flush()
            px, py = take(2)
            x, y = ox + px, oy + py
            sx, sy = x, y
            points = [[x, y, 0.0]]
            command = "l" if relative else "L"  # pairs after a moveto are linetos
            last_control = None
        elif c in "LHV":
            if c == "L":
                px, py = take(2)
                x, y = ox + px, oy + py
            elif c == "H":
                (px,) = take(1)
                x = ox + px if relative else px
            else:
                (py,) = take(1)
                y = oy + py if relative else py
            if not points:
                points = [[sx, sy, 0.0]]
            points.append([x, y, 0.0])
            last_control = None
        elif c in "CSQT":
            start = (x, y)
            if c == "C":
                v = take(6)
                c1, c2, end = (ox + v[0], oy + v[1]), (ox + v[2], oy + v[3]), (ox + v[4], oy + v[5])
            elif c == "S":
                v = take(4)
                c1 = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control else start
                c2, end = (ox + v[0], oy + v[1]), (ox + v[2], oy + v[3])
            elif c == "Q":
                v = take(4)
                q, end = (ox + v[0], oy + v[1]), (ox + v[2], oy + v[3])
                c1 = (start[0] + 2 / 3 * (q[0] - start[0]), start[1] + 2 / 3 * (q[1] - start[1]))
                c2 = (end[0] + 2 / 3 * (q[0] - end[0]), end[1] + 2 / 3 * (q[1] - end[1]))
            else:
                v = take(2)
                q = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control else start
                end = (ox + v[0], oy + v[1])
                c1 = (start[0] + 2 / 3 * (q[0] - start[0]), start[1] + 2 / 3 * (q[1] - start[1]))
                c2 = (end[0] + 2 / 3 * (q[0] - end[0]), end[1] + 2 / 3 * (q[1] - end[1]))
            if not points:
                points = [[x, y, 0.0]]
            for k in range(1, 17):
                t = k / 16
                u = 1 - t
                points.append([
                    u**3 * start[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t**3 * end[0],
                    u**3 * start[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t**3 * end[1],
                    0.0,
                ])  # fmt: skip
            x, y = end
            last_control = c2 if c in "CS" else q
        elif c == "A":
            rx, ry, rotation, large, sweep, px, py = take(7)
            end = (ox + px, oy + py)
            if not points:
                points = [[x, y, 0.0]]
            if rx == 0 or ry == 0 or (x, y) == end:
                points.append([*end, 0.0])
            else:
                centre, rx, ry, phi, theta, delta = arc_centre(
                    (x, y), end, rx, ry, rotation, bool(large), bool(sweep)
                )
                points[-1][2] = ("arc", centre, rx, ry, phi, theta, delta)
                points.append([*end, 0.0])
            x, y = end
            last_control = None
        else:
            break
    flush()
    return out


class Writer:
    def __init__(self, css):
        self.css = css
        self.entities = []
        self.layers = {}
        self.linetypes = {}
        self.extent = [math.inf, math.inf, -math.inf, -math.inf]

    # The tree ------------------------------------------------------------------------------

    def walk(self, node, matrix, style, layer, status, kinds, projected):
        tag = node.tag.removeprefix(SVG)
        if tag in SKIPPED:
            return
        classes = (node.get("class") or "").split()
        style = dict(style)
        for name in classes:  # CSS over presentation attributes, style="" over both
            style.update(self.css.get(name, {}))
        for key in ("stroke", "fill", "stroke-dasharray", "display", "visibility"):
            if node.get(key) is not None and not any(key in self.css.get(n, {}) for n in classes):
                style[key] = node.get(key)
        for declaration in (node.get("style") or "").split(";"):
            key, _, value = declaration.partition(":")
            if key.strip():
                style[key.strip()] = value.strip()
        if style.get("display") == "none" or style.get("visibility") == "hidden":
            return
        matrix = multiply(matrix, parse_transform(node.get("transform")))
        for name in classes:
            if name in STATUS:
                status = STATUS[name]
            elif name == "projection":
                layer = projected
            elif name in CLASS_LAYERS:
                layer = CLASS_LAYERS[name]
        element = node.get("data-element")
        own = any(name in CLASS_LAYERS or name == "projection" for name in classes)
        if element and not own and kinds.get(element) in CATEGORY_LAYERS:
            # A cut element by its category; what is drawn of it by a class of its own (a
            # door's swing, a ceiling's grid) on that class's layer.
            layer = CATEGORY_LAYERS[kinds[element]]
        name = (layer or ("A-ANNO-TEXT" if tag == "text" else "A-ANNO-SYMB")) + status
        if tag == "text":
            self.text(node, matrix, style, name)
            return
        self.shape(node, tag, matrix, style, name)
        for child in node:
            self.walk(child, matrix, style, layer, status, kinds, projected)

    def shape(self, node, tag, matrix, style, layer):
        stroke = style.get("stroke", "none") not in ("none", "")
        fill = style.get("fill", "black")
        if not stroke and (fill in ("none", "") or fill.lower().replace(" ", "") in WHITE):
            return

        def number(key):
            match = _NUMBER.match(node.get(key) or "")
            return float(match.group()) if match else 0.0

        if tag == "path":
            runs = subpaths(node.get("d"))
        elif tag in ("polyline", "polygon"):
            values = [float(v) for v in _NUMBER.findall(node.get("points") or "")]
            pts = [[values[k], values[k + 1], 0.0] for k in range(0, len(values) - 1, 2)]
            runs = [(pts, tag == "polygon")] if len(pts) > 1 else []
        elif tag == "line":
            pts = [[number("x1"), number("y1"), 0.0], [number("x2"), number("y2"), 0.0]]
            runs = [(pts, False)]
        elif tag == "rect":
            x, y, w, h = number("x"), number("y"), number("width"), number("height")
            if w <= 0 or h <= 0:
                return
            runs = [([[x, y, 0.0], [x + w, y, 0.0], [x + w, y + h, 0.0], [x, y + h, 0.0]], True)]
        elif tag in ("circle", "ellipse"):
            cx, cy = number("cx"), number("cy")
            rx = number("r") if tag == "circle" else number("rx")
            ry = number("r") if tag == "circle" else number("ry")
            if rx <= 0 or ry <= 0:
                return
            size = similarity(matrix)
            if size is not None and rx == ry:
                self.add_circle(apply(matrix, (cx, cy)), rx * size, layer, style, matrix)
                return
            pts = [[cx + rx * math.cos(a), cy + ry * math.sin(a), 0.0]
                   for a in (2 * math.pi * k / 72 for k in range(72))]  # fmt: skip
            runs = [(pts, True)]
        else:
            return
        for points, closed in runs:
            self.add_run(points, closed, matrix, layer, style)

    # Entities ------------------------------------------------------------------------------

    def linetype(self, style, matrix):
        """The line type of a dashed line, by its dashes at full size; None for a solid line."""
        dashes = [float(v) for v in _NUMBER.findall(style.get("stroke-dasharray") or "")]
        if not dashes or not any(dashes) or style.get("stroke-dasharray") == "none":
            return None
        if len(dashes) % 2:
            dashes *= 2
        size = math.sqrt(abs(determinant(matrix)))
        full = [round(d * size, 1) for d in dashes]
        name = "DASH_" + "_".join(f"{d:g}".replace(".", "P") for d in full)
        self.linetypes[name] = full
        return name

    def add_run(self, points, closed, matrix, layer, style):
        size = similarity(matrix)
        flip = determinant(matrix) < 0
        vertices = []
        for px, py, bend in points:
            x, y = apply(matrix, (px, py))
            bulge = 0.0
            if isinstance(bend, tuple):
                _, centre, rx, ry, phi, theta, delta = bend
                if size is not None and abs(rx - ry) <= 1e-9 * max(rx, ry):
                    bulge = math.tan(delta / 4) * (-1 if flip else 1)
                else:  # an ellipse, or a circle drawn out of round: as points
                    vertices.append((x, y, 0.0))
                    cos, sin = math.cos(phi), math.sin(phi)
                    steps = max(8, int(abs(delta) / math.radians(5)))
                    for s in range(1, steps):
                        a = theta + delta * s / steps
                        ex, ey = rx * math.cos(a), ry * math.sin(a)
                        point = (centre[0] + cos * ex - sin * ey, centre[1] + sin * ex + cos * ey)
                        vertices.append((*apply(matrix, point), 0.0))
                    continue
            vertices.append((x, y, bulge))
        # A segment that closes back onto its start: the closing vertex is the start's.
        if closed and len(vertices) > 2 and math.dist(vertices[0][:2], vertices[-1][:2]) < 1e-6:
            vertices.pop()
        if len(vertices) < 2:
            return
        ltype = self.linetype(style, matrix)
        for x, y, _ in vertices:
            self.extend(x, y)
        self.layers.setdefault(layer, None)
        if len(vertices) == 2 and not closed and not vertices[0][2]:
            (x1, y1, _), (x2, y2, _) = vertices
            self.entities.append(
                [
                    (0, "LINE"),
                    (8, layer),
                    *self.ltype(ltype),
                    (10, x1),
                    (20, y1),
                    (30, 0.0),
                    (11, x2),
                    (21, y2),
                    (31, 0.0),
                ]
            )
            return
        entity = [(0, "POLYLINE"), (8, layer), *self.ltype(ltype), (66, 1),
                  (10, 0.0), (20, 0.0), (30, 0.0), (70, 1 if closed else 0)]  # fmt: skip
        for x, y, bulge in vertices:
            entity += [(0, "VERTEX"), (8, layer), (10, x), (20, y), (30, 0.0)]
            if bulge:
                entity.append((42, bulge))
        entity += [(0, "SEQEND"), (8, layer)]
        self.entities.append(entity)

    def add_circle(self, centre, radius, layer, style, matrix):
        self.layers.setdefault(layer, None)
        ltype = self.linetype(style, matrix)
        self.extend(centre[0] - radius, centre[1] - radius)
        self.extend(centre[0] + radius, centre[1] + radius)
        self.entities.append(
            [
                (0, "CIRCLE"),
                (8, layer),
                *self.ltype(ltype),
                (10, centre[0]),
                (20, centre[1]),
                (30, 0.0),
                (40, radius),
            ]
        )

    def text(self, node, matrix, style, layer):
        value = "".join(node.itertext()).strip()
        if not value:
            return
        size_text = node.get("font-size") or style.get("font-size") or "16"
        match = _NUMBER.match(size_text)
        size = float(match.group()) if match else 16.0
        x = float((_NUMBER.findall(node.get("x") or "0") or ["0"])[0])
        y = float((_NUMBER.findall(node.get("y") or "0") or ["0"])[0])
        px, py = apply(matrix, (x, y))
        ax, ay = apply(matrix, (x + 1, y))
        ux, uy = apply(matrix, (x, y - 1))
        rotation = math.degrees(math.atan2(ay - py, ax - px))
        height = CAP_HEIGHT * size * math.hypot(ux - px, uy - py)
        if height <= 0:
            return
        anchor = node.get("text-anchor") or style.get("text-anchor") or "start"
        align = {"start": 0, "middle": 1, "end": 2}.get(anchor, 0)
        baseline = node.get("dominant-baseline") or style.get("dominant-baseline") or ""
        vertical = 2 if baseline in ("middle", "central") else 0
        self.layers.setdefault(layer, None)
        self.extend(px, py)
        entity = [(0, "TEXT"), (8, layer), (10, px), (20, py), (30, 0.0), (40, height),
                  (1, value), (50, rotation % 360)]  # fmt: skip
        if align or vertical:
            entity += [(72, align), (11, px), (21, py), (31, 0.0), (73, vertical)]
        self.entities.append(entity)

    @staticmethod
    def ltype(name):
        return [(6, name)] if name else []

    def extend(self, x, y):
        e = self.extent
        e[0], e[1], e[2], e[3] = min(e[0], x), min(e[1], y), max(e[2], x), max(e[3], y)

    # The file ------------------------------------------------------------------------------

    def dxf(self):
        low = self.extent[:2] if self.entities else [0.0, 0.0]
        high = self.extent[2:] if self.entities else [0.0, 0.0]
        out = [(0, "SECTION"), (2, "HEADER"),
               (9, "$ACADVER"), (1, "AC1009"),
               (9, "$DWGCODEPAGE"), (3, "ANSI_1252"),
               (9, "$INSBASE"), (10, 0.0), (20, 0.0), (30, 0.0),
               (9, "$EXTMIN"), (10, low[0]), (20, low[1]), (30, 0.0),
               (9, "$EXTMAX"), (10, high[0]), (20, high[1]), (30, 0.0),
               (9, "$LUNITS"), (70, 2), (9, "$INSUNITS"), (70, 4),
               (0, "ENDSEC"),
               (0, "SECTION"), (2, "TABLES"),
               (0, "TABLE"), (2, "LTYPE"), (70, len(self.linetypes) + 1),
               (0, "LTYPE"), (2, "CONTINUOUS"), (70, 0), (3, "Solid line"), (72, 65), (73, 0),
               (40, 0.0)]  # fmt: skip
        for name, dashes in sorted(self.linetypes.items()):
            out += [(0, "LTYPE"), (2, name), (70, 0), (3, " ".join(f"{d:g}" for d in dashes)),
                    (72, 65), (73, len(dashes)), (40, sum(dashes))]  # fmt: skip
            out += [(49, d if k % 2 == 0 else -d) for k, d in enumerate(dashes)]
        out += [(0, "ENDTAB"), (0, "TABLE"), (2, "LAYER"), (70, len(self.layers) + 1),
                (0, "LAYER"), (2, "0"), (70, 0), (62, 7), (6, "CONTINUOUS"), (370, 25)]  # fmt: skip
        for name in sorted(self.layers):
            base = name.removesuffix("-E").removesuffix("-D")
            color = 8 if name.endswith("-E") else LAYER_COLORS.get(base, 7)
            weight = LAYER_LINEWEIGHTS.get(base, 18)
            out += [
                (0, "LAYER"), (2, name), (70, 0), (62, color), (6, "CONTINUOUS"), (370, weight),
            ]  # fmt: skip
        out += [(0, "ENDTAB"), (0, "TABLE"), (2, "STYLE"), (70, 1),
                (0, "STYLE"), (2, "STANDARD"), (70, 0), (40, 0.0), (41, 1.0), (50, 0.0),
                (71, 0), (42, 2.5), (3, "arial.ttf"), (4, ""),
                (0, "ENDTAB"), (0, "ENDSEC"),
                (0, "SECTION"), (2, "ENTITIES")]  # fmt: skip
        for entity in self.entities:
            out += entity
        out += [(0, "ENDSEC"), (0, "EOF")]
        return "".join(f"{code:>3}\n{value_text(value)}\n" for code, value in out)


def value_text(value):
    if isinstance(value, float):
        text = f"{value:.4f}".rstrip("0").rstrip(".")
        return "0.0" if text in ("-0", "0", "") else text
    if isinstance(value, int):
        return str(value)
    return encoded(value)


def encoded(text):
    """Text for an ANSI_1252 DXF: what that code page lacks as AutoCAD's \\U+XXXX.
    Strips line breaks and ASCII control characters that would break DXF group-code framing."""
    out = []
    for ch in text:
        if ch in ("\r", "\n"):
            out.append(" ")
            continue
        if ord(ch) < 0x20:
            continue
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            out.append(f"\\U+{ord(ch):04X}")
    return "".join(out)


def write(path, text):
    """Write a DXF made by drawing_dxf, in its code page."""
    with open(path, "w", encoding="cp1252", newline="\r\n") as handle:
        handle.write(text)
