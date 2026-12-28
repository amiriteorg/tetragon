"""Labels that print over each other on a drawing sheet (plain Python, paper millimetres).

Reads a sheet SVG as Tetragon writes it: each label a <text> at sheet coordinates, including rotations and translations
on enclosing groups and on the text itself. A label's box is estimated from its text and font size, as the sheets
estimate a room name's backing (architectural_drawings.label_width), its baseline at y:
three quarters of the size above it, a quarter below. Two labels collide where their turned
boxes overlap by more than `min_overlap_mm` both ways.
"""

import math
import re
import xml.etree.ElementTree as ET

_SVG = "{http://www.w3.org/2000/svg}"
_ROTATE = re.compile(r"rotate\(\s*([-\d.eE+]+)(?:[\s,]+([-\d.eE+]+)[\s,]+([-\d.eE+]+))?\s*\)")
_TRANSLATE = re.compile(r"translate\(\s*([-\d.eE+]+)(?:[\s,]+([-\d.eE+]+))?\s*\)")


_TRANSFORM = re.compile(_ROTATE.pattern + "|" + _TRANSLATE.pattern)


def _placement(transform, axis, origin):
    """Compose the sheet's SVG transforms in order. A point maps to origin + axis * point."""
    for match in _TRANSFORM.finditer(transform):
        angle, cx, cy, dx, dy = match.groups()
        if angle is None:
            origin += axis * complex(float(dx), float(dy or 0))
        else:
            radians = math.radians(float(angle))
            turn = complex(math.cos(radians), math.sin(radians))
            centre = complex(float(cx or 0), float(cy or 0))
            origin += axis * (centre - turn * centre)
            axis *= turn
    return axis, origin


def label_width(text, size):
    # As architectural_drawings.label_width, without the room tag's backing margin.
    return len(text) * size * 0.65


def labels(svg):
    """Each label on the sheet: {text, class, corners}, its corners in sheet mm."""
    root = ET.fromstring(svg)
    found = []

    def walk(node, axis, origin, font_size, anchor, note=False):
        if transform := node.get("transform"):
            axis, origin = _placement(transform, axis, origin)
        note = note or node.get("class") == "annotation-note"
        if node.get("font-size") is not None:
            font_size = float(node.get("font-size"))
        if node.get("text-anchor") is not None:
            anchor = node.get("text-anchor")
        if node.tag == f"{_SVG}text":
            text = "".join(node.itertext()).strip()
            if text and node.get("x") is not None and node.get("y") is not None:
                corners = box(float(node.get("x")), float(node.get("y")), text, font_size, anchor)
                points = [origin + axis * complex(x, y) for x, y in corners]
                found.append(
                    {
                        "text": text,
                        "class": node.get("class") or ("annotation-note" if note else ""),
                        "corners": [(p.real, p.imag) for p in points],
                    }
                )
            return
        for child in node:
            walk(child, axis, origin, font_size, anchor, note)

    walk(root, 1, 0, 2.5, "start")
    return found


def label_boxes(fragments, label_class, *also):
    """The upright box (x0, y0, x1, y1) round each `label_class` label in SVG fragments, as
    labels() estimates them: what another label is placed clear of."""
    svg = '<svg xmlns="http://www.w3.org/2000/svg">' + "".join(fragments) + "</svg>"
    return [
        (min(x for x, _ in c), min(y for _, y in c), max(x for x, _ in c), max(y for _, y in c))
        for found in labels(svg)
        if found["class"] in (label_class, *also)
        for c in [found["corners"]]
    ]


def box(x, y, text, size, anchor="start", rotate=None):
    """A label's estimated box on the sheet, its corners in order: `text` at size `size`, its
    anchor point (x, y) on the baseline, turned by rotate = (degrees, cx, cy) as SVG's
    rotate() turns it."""
    width = label_width(text, size)
    left = x - {"start": 0, "middle": width / 2, "end": width}.get(anchor, 0)
    corners = [
        (left, y - 0.75 * size),
        (left + width, y - 0.75 * size),
        (left + width, y + 0.25 * size),
        (left, y + 0.25 * size),
    ]
    if rotate:
        degrees, cx, cy = rotate
        c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
        corners = [
            (cx + c * (px - cx) - s * (py - cy), cy + s * (px - cx) + c * (py - cy))
            for px, py in corners
        ]
    return corners


def overlap(a, b):
    """How far two convex quads overlap along the axis that separates them best (SAT): <= 0
    where they don't."""
    depth = math.inf
    for quad in (a, b):
        for (x0, y0), (x1, y1) in zip(quad, quad[1:] + quad[:1], strict=True):
            length = math.hypot(x1 - x0, y1 - y0)
            if length < 1e-9:
                continue
            nx, ny = (y0 - y1) / length, (x1 - x0) / length
            pa = [nx * px + ny * py for px, py in a]
            pb = [nx * px + ny * py for px, py in b]
            depth = min(depth, min(max(pa), max(pb)) - max(min(pa), min(pb)))
    return depth


def collisions(svg, min_overlap_mm=0.3):
    """Each pair of labels that overlap by more than min_overlap_mm: {a, b, a_class, b_class,
    overlap_mm, at} (`at`: the first label's middle, sheet mm)."""
    found = labels(svg)
    boxes = []
    for label in found:
        xs = [x for x, _ in label["corners"]]
        ys = [y for _, y in label["corners"]]
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
    hits = []
    for i, a in enumerate(found):
        for j in range(i + 1, len(found)):
            ba, bb = boxes[i], boxes[j]
            if ba[2] <= bb[0] or bb[2] <= ba[0] or ba[3] <= bb[1] or bb[3] <= ba[1]:
                continue
            depth = overlap(a["corners"], found[j]["corners"])
            if depth > min_overlap_mm:
                hits.append(
                    {
                        "a": a["text"],
                        "b": found[j]["text"],
                        "a_class": a["class"],
                        "b_class": found[j]["class"],
                        "overlap_mm": round(depth, 2),
                        "at": [round((ba[0] + ba[2]) / 2, 1), round((ba[1] + ba[3]) / 2, 1)],
                    }
                )
    return hits
