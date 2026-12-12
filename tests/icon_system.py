"""The ribbon's icon system as rules a test can check, for the icons drawn to it.

Each command icon in freecad/Tetragon/icons is drawn for 32 and 16 px buttons, recoloured for
FreeCAD's theme (the ink, #000000, takes the theme's text colour) and greyed when disabled. The
rules that keep it readable that way:

- **Grid:** a 32 x 32 viewBox.
- **Two colours:** the ink #000000 and the logo blue #0070FF.
- **Three tones of ink:** 100 %, 45 % (context: hosts, neighbours, a "before") and 20 % (large
  faces inside an ink outline). The blue is always solid: a see-through blue turns navy.
- **No group opacity:** tones are set on the shape, so shapes over each other don't compound.
- **Strokes:** 2 units, or 3 for a heavy drafting mark (dimension ticks), never orthogonal.
  Butt caps; miter joins, or round on isometric solids.
- **Pixel grid:** an orthogonal 2-unit stroke runs on odd coordinates and a filled shape's
  orthogonal edge lies on even ones, or under such a stroke, so edges land on whole pixels at
  32 px and at 16 px.
- **Blue is what the command makes or changes:** app commands (Modify, Undo, Redo, Repeat, the
  zooms, Keyboard Shortcuts, Revit Navigation) draw none; every other command icon draws some.

Standard library only; tests/test_icons_*.py apply the rules to the icons of ribbon panels.
"""

import re
import xml.etree.ElementTree as ET

from tetragon import ribbon, workbench

INK = "#000000"
ACCENT = "#0070FF"
TONES = {1.0, 0.45, 0.2}
STROKES = {2.0, 3.0}
# App commands: they make or change no building data, so no blue.
APP_ICONS = {
    "ribbon-modify",
    "ribbon-undo",
    "ribbon-redo",
    "ribbon-repeat",
    "ribbon-zoom-fit",
    "ribbon-zoom-all",
    "ribbon-zoom-region",
    "ribbon-zoom-out",
    "ribbon-keys",
    "ribbon-navigation",
}
INHERITED = (
    "fill",
    "stroke",
    "stroke-width",
    "fill-opacity",
    "stroke-opacity",
    "stroke-linecap",
    "stroke-linejoin",
)
DEFAULTS = {
    "fill": INK,
    "stroke": "none",
    "stroke-width": "1",
    "fill-opacity": "1",
    "stroke-opacity": "1",
    "stroke-linecap": "butt",
    "stroke-linejoin": "miter",
}
NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "Z": 0, "A": 7, "C": 6, "S": 4, "Q": 4, "T": 2}


def panel_icons(tab, panels):
    """The icons of a tab's panels: their buttons' and their split buttons' menu entries'."""
    names = []
    for name, tab_panels in ribbon.RIBBON:
        for panel, buttons in tab_panels:
            if name == tab and panel in panels:
                for button in buttons:
                    names.append(button[2])
                    names += [ribbon.icon(entry) for entry in ribbon.MENUS.get(button[0], ())]
    return list(dict.fromkeys(names))


def referenced():
    """Every icon the ribbon, its split buttons' menus and the Tetragon menus name."""
    names = [ribbon.icon(command) for command in ribbon.commands()]
    return list(dict.fromkeys(names + list(ribbon.ICONS.values())))


def segments(d):
    """A path's straight segments as ((x0, y0), (x1, y1)); curves and arcs move the pen but
    give no segment."""
    tokens = re.findall(rf"[MmLlHhVvZzAaCcSsQqTt]|{NUMBER}", d)
    found, i, command = [], 0, None
    x = y = start_x = start_y = 0.0
    while i < len(tokens):
        if tokens[i].isalpha():
            command, i = tokens[i], i + 1
        if command is None:
            raise ValueError(f"path data starts without a command: {d!r}")
        upper, relative = command.upper(), command.islower()
        args = [float(t) for t in tokens[i : i + ARITY[upper]]]
        i += ARITY[upper]
        if upper == "Z":
            found.append(((x, y), (start_x, start_y)))
            x, y = start_x, start_y
            continue
        if upper == "H":
            new = (x + args[0] if relative else args[0], y)
        elif upper == "V":
            new = (x, y + args[0] if relative else args[0])
        else:
            dx, dy = (x, y) if relative else (0.0, 0.0)
            new = (args[-2] + dx, args[-1] + dy)
        if upper == "M":
            start_x, start_y = new
            command = "l" if relative else "L"  # further pairs are lines
        elif upper in "LHV":
            found.append(((x, y), new))
        x, y = new
    return found


def outlines(element, tag):
    """A shape's orthogonal edges as (axis, coordinate, low, high): a horizontal edge is
    ("y", y, x0, x1). A circle gives its four extremes."""
    get = element.get
    if tag == "path":
        edges = []
        for (x0, y0), (x1, y1) in segments(get("d", "")):
            if y0 == y1 and x0 != x1:
                edges.append(("y", y0, min(x0, x1), max(x0, x1)))
            elif x0 == x1 and y0 != y1:
                edges.append(("x", x0, min(y0, y1), max(y0, y1)))
        return edges
    if tag == "rect":
        x, y = float(get("x", 0)), float(get("y", 0))
        right, bottom = x + float(get("width", 0)), y + float(get("height", 0))
        return [
            ("x", x, y, bottom),
            ("x", right, y, bottom),
            ("y", y, x, right),
            ("y", bottom, x, right),
        ]
    if tag == "circle":
        cx, cy, r = float(get("cx", 0)), float(get("cy", 0)), float(get("r", 0))
        return [
            ("x", cx - r, cy, cy),
            ("x", cx + r, cy, cy),
            ("y", cy - r, cx, cx),
            ("y", cy + r, cx, cx),
        ]
    return []


def covered(edge, strokes):
    """Whether 2-unit strokes on the same line cover a filled edge, as an outline drawn over
    a face does."""
    axis, value, low, high = edge
    reach = low
    for lo, hi in sorted((lo, hi) for a, v, lo, hi in strokes if (a, v) == (axis, value)):
        if lo > reach:
            break
        reach = max(reach, hi)
    return reach >= high


def styled(root):
    """Each shape with its inherited presentation attributes, and any opacity attributes."""
    shapes, opacities = [], []

    def walk(element, style):
        tag = element.tag.rpartition("}")[2]
        if element.get("opacity") is not None:
            opacities.append(f"{tag}: opacity {element.get('opacity')}; set tones on the shape")
        style = dict(style, **{k: element.get(k) for k in INHERITED if element.get(k)})
        if tag in ("path", "rect", "circle"):
            shapes.append((element, tag, style))
        for child in element:
            walk(child, style)

    walk(root, DEFAULTS)
    return shapes, opacities


def problems(path):
    """What in one icon file breaks the system's rules, as readable strings."""
    root = ET.fromstring(path.read_text())
    found = []
    if root.get("viewBox") != "0 0 32 32":
        found.append(f"viewBox {root.get('viewBox')!r}, not '0 0 32 32'")
    shapes, opacities = styled(root)
    found += opacities
    strokes = [
        edge
        for element, tag, style in shapes
        if style["stroke"] != "none" and float(style["stroke-width"]) == 2.0
        for edge in outlines(element, tag)
    ]
    colours = set()
    for element, tag, style in shapes:
        what = f"{tag} {element.get('d') or dict(element.attrib)}"[:60]
        if tag == "path":
            try:
                if not element.get("d", "").strip():
                    raise ValueError("no data")
                segments(element.get("d"))
            except (ValueError, IndexError) as error:
                found.append(f"{what}: path data Qt can't draw ({error})")
                continue
        fill, stroke = style["fill"], style["stroke"]
        for paint, opacity in ((fill, "fill-opacity"), (stroke, "stroke-opacity")):
            if paint == "none":
                continue
            colours.add(paint.upper())
            value = float(style[opacity])
            if paint.upper() == ACCENT and value != 1.0:
                found.append(f"{what}: blue at {opacity} {value:g}; the accent is solid")
            if paint.upper() == INK and value not in TONES:
                found.append(f"{what}: ink at {opacity} {value:g}, not 1, 0.45 or 0.2")
        if stroke != "none":
            width = float(style["stroke-width"])
            edges = outlines(element, tag)
            if width not in STROKES:
                found.append(f"{what}: stroke-width {width:g}, not 2 or 3")
            if style["stroke-linecap"] != "butt":
                found.append(f"{what}: {style['stroke-linecap']} caps, not butt")
            if style["stroke-linejoin"] not in ("miter", "round"):
                found.append(f"{what}: {style['stroke-linejoin']} joins, not miter or round")
            if width == 3.0 and (tag != "path" or edges):
                found.append(f"{what}: a 3-unit stroke is for diagonal drafting marks only")
            if width == 2.0:
                for axis, value, _, _ in edges:
                    if value % 2 != 1:
                        found.append(f"{what}: 2-unit stroke on {axis}={value:g}, not odd")
        elif fill != "none":
            for edge in outlines(element, tag):
                if edge[1] % 2 != 0 and not covered(edge, strokes):
                    found.append(f"{what}: filled edge on {edge[0]}={edge[1]:g}, not even")
    if colours - {INK, ACCENT}:
        found.append(f"colours {sorted(colours - {INK, ACCENT})}, not ink and accent")
    blue = ACCENT in colours
    if path.stem in APP_ICONS and blue:
        found.append("an app command's icon draws blue")
    if path.stem not in APP_ICONS and not blue:
        found.append("no blue: draw what the command makes or changes in #0070FF")
    return list(dict.fromkeys(found))


def missing(names):
    """The named icons that have no file."""
    return [name for name in names if not (workbench.ICONS / f"{name}.svg").is_file()]


def broken(names):
    """{icon: problems} for the named icons that are missing or break a rule."""
    report = {}
    for name in names:
        path = workbench.ICONS / f"{name}.svg"
        if not path.is_file():
            report[name] = ["missing"]
        elif found := problems(path):
            report[name] = found
    return report
