"""Revit's Legend in a view: a box of rows, each a swatch as the view draws it (a fill pattern in
a colour, a line style, a detail component) and what it means, under a title. It stands at its
point, its top left corner, and keeps its size on paper at every scale, as Revit's legend
components and text do.

Standard library only. layout() lays a legend out in paper mm in a y-up frame from its corner;
the sheet (svg) and the live view (tetragon_detailing.legend_node) both draw that, so a legend
prints as it is seen. entries_for() keys what a view draws: its filled regions by pattern and
colour, its detail lines by style and its detail components by component.
"""

from __future__ import annotations

import html

PAD_MM = 3.0  # round the rows, inside the box
ROW_MM = 7.0  # a row's height
SWATCH_MM = (12.0, 5.0)  # a swatch's width and height
GAP_MM = 3.0  # between a swatch and its label
TEXT_MM = 2.5  # a label's height
TITLE_MM = 3.5  # the title's height
FRAME_MM = 0.25  # the box's line on paper
SWATCH_LINE_MM = 0.13


def entries_for(drawing, families=None):
    """Legend rows keying what a view draws: each filled region's pattern and colour, each
    detail line style and each detail component, in the order first drawn. Empty when it draws
    none of them."""
    from tetragon.detail_components import label_of
    from tetragon.detailing import FILL_PATTERNS, LINE_STYLES

    rows, seen = [], set()
    for a in drawing.get("annotations", []):
        kind = a["kind"]
        if kind == "filled_region":
            key = (
                "fill",
                a.get("fill_pattern", "diagonal_crosshatch"),
                a.get("fill_color", "#000000"),
            )
            label = FILL_PATTERNS[key[1]]
            row = {"symbol": "fill", "label": label, "fill_pattern": key[1], "fill_color": key[2]}
        elif kind == "detail_line":
            key = ("line", a.get("line_style", "thin"))
            row = {"symbol": "line", "label": LINE_STYLES[key[1]][0], "line_style": key[1]}
        elif kind in ("detail_component", "repeating_detail"):
            key = ("component", a["component"])
            label = label_of(key[1], families)
            row = {"symbol": "component", "label": label, "component": key[1]}
        else:
            continue
        if key not in seen:
            seen.add(key)
            rows.append(row)
    return rows


def swatch_width(annotation):
    """Its swatches' width on paper, mm: SWATCH_MM's, or wider for a long keynote key."""
    from tetragon.detailing import GLYPH_WIDTH

    keys = [len(e["key"]) for e in annotation["entries"] if e.get("key")]
    return max(SWATCH_MM[0], max(keys, default=0) * GLYPH_WIDTH * TEXT_MM + 2 * 1.2)


def width_of(annotation):
    """A legend's width on paper, mm: its swatches and its longest label, or its title."""
    from tetragon.detailing import GLYPH_WIDTH

    labels = max((len(e["label"]) for e in annotation["entries"]), default=0) * GLYPH_WIDTH
    # The title is bold: its glyphs about an eighth wider than GLYPH_WIDTH's.
    title = len(annotation.get("text", "")) * GLYPH_WIDTH * 1.12 * TITLE_MM
    return 2 * PAD_MM + max(swatch_width(annotation) + GAP_MM + labels * TEXT_MM, title)


def height_of(annotation):
    title = TITLE_MM * 1.6 if annotation.get("text", "").strip() else 0.0
    return 2 * PAD_MM + title + len(annotation["entries"]) * ROW_MM


def _component(name, box, families=None):
    """A detail component's symbol fitted into a swatch box (x0, y0, x1, y1), paper mm."""
    from tetragon.detail_components import size_of, symbol

    along, across = size_of({"component": name}, families)
    shape = symbol(name, along, across, families)
    points = [p for line in shape["lines"] for p in line]
    points += [p for poly in shape["solids"] for p in poly]
    points += [p for poly, _ in shape["hatches"] for p in poly]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, y0, x1, y1 = box
    k = 0.9 * min(
        (x1 - x0) / max(max(xs) - min(xs), 1e-9), (y1 - y0) / max(max(ys) - min(ys), 1e-9)
    )
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2

    def fit(p):
        return (mx + (p[0] - cx) * k, my + (p[1] - cy) * k)

    return {
        "lines": [[fit(p) for p in line] for line in shape["lines"]],
        "solids": [[fit(p) for p in poly] for poly in shape["solids"]],
        "hatches": [([fit(p) for p in poly], pattern) for poly, pattern in shape["hatches"]],
    }


def layout(annotation, families=None):
    """A legend laid out in paper mm, y up, from its top left corner (0, 0): {"frame": its box,
    "fills": [(polygon, colour)], "hatches": [(polygon, pattern, colour)], "lines": [(polyline,
    line style)], "solids": [polygon], "texts": [(x, y, text, size, bold)] (y a baseline)}."""
    width, height = width_of(annotation), height_of(annotation)
    out = {"frame": [(0.0, 0.0), (width, 0.0), (width, -height), (0.0, -height)],
           "fills": [], "hatches": [], "lines": [], "solids": [], "texts": []}  # fmt: skip
    y = -PAD_MM
    title = annotation.get("text", "").strip()
    if title:
        out["texts"].append((PAD_MM, y - TITLE_MM, title, TITLE_MM, True))
        y -= TITLE_MM * 1.6
    sw, sh = swatch_width(annotation), SWATCH_MM[1]
    for entry in annotation["entries"]:
        top = y - (ROW_MM - sh) / 2
        box = (PAD_MM, top - sh, PAD_MM + sw, top)
        x0, y0, x1, y1 = box
        rect = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if entry["symbol"] == "fill":
            pattern = entry.get("fill_pattern", "solid")
            colour = entry.get("fill_color", "#000000")
            if pattern == "solid":
                out["fills"].append((rect, colour))
            else:
                out["hatches"].append((rect, pattern, colour))
            out["lines"].append(([*rect, rect[0]], "thin"))
        elif entry["symbol"] == "line":
            mid = (y0 + y1) / 2
            out["lines"].append(([(x0, mid), (x1, mid)], entry.get("line_style", "thin")))
        elif entry["symbol"] == "keynote":  # its key boxed, as its keynotes print
            from tetragon.detailing import GLYPH_WIDTH

            out["lines"].append(([*rect, rect[0]], "thin"))
            half = len(entry["key"]) * GLYPH_WIDTH * TEXT_MM / 2
            out["texts"].append(
                ((x0 + x1) / 2 - half, (y0 + y1) / 2 - TEXT_MM * 0.35, entry["key"], TEXT_MM, False)
            )
        else:
            shape = _component(entry["component"], box, families)
            out["lines"] += [(line, "thin") for line in shape["lines"]]
            out["solids"] += shape["solids"]
            out["hatches"] += [(poly, pattern, "#000000") for poly, pattern in shape["hatches"]]
        out["texts"].append(
            (x1 + GAP_MM, (y0 + y1) / 2 - TEXT_MM * 0.35, entry["label"], TEXT_MM, False)
        )
        y -= ROW_MM
    return out


def svg(annotation, x, y, scale, families=None):
    """A legend on paper, its top left corner at (x, y) (paper mm, y down). `families`: the
    project's detail families (detail_components.family_map)."""
    from tetragon.detailing import LINE_STYLES, PATTERN_LINE_MM, pattern

    drawn = layout(annotation, families)

    def pt(p):
        return f"{x + p[0]:.3f},{y - p[1]:.3f}"

    def ring(poly):
        return " ".join(pt(p) for p in poly)

    output = [f'<g class="legend" data-annotation="{annotation["id"]}">',
              f'<path class="legend-frame" d="M {ring(drawn["frame"])} Z" fill="#ffffff" '
              f'stroke="#000000" stroke-width="{FRAME_MM}"/>']  # fmt: skip
    for poly, colour in drawn["fills"]:
        output.append(f'<path d="M {ring(poly)} Z" fill="{colour}" stroke="none"/>')
    for poly, name, colour in drawn["hatches"]:
        output.append(f'<path d="M {ring(poly)} Z" fill="#ffffff" stroke="none"/>')
        lines = pattern(name, poly, 1.0, scale)
        if lines:
            d = " ".join(f"M{pt(a)} L{pt(b)}" for a, b in lines)
            output.append(f'<path class="fill-pattern" d="{d}" stroke="{colour}" '
                          f'stroke-width="{PATTERN_LINE_MM}" fill="none"/>')  # fmt: skip
    for poly in drawn["solids"]:
        output.append(f'<path d="M {ring(poly)} Z" fill="#000000" stroke="none"/>')
    for line, style in drawn["lines"]:
        _, width, dash, _ = LINE_STYLES[style]
        dashes = f' stroke-dasharray="{dash[0]:g} {dash[1]:g}"' if dash else ""
        d = "M" + " L".join(pt(p) for p in line)
        output.append(f'<path d="{d}" fill="none" stroke="#000000" '
                      f'stroke-width="{max(width, SWATCH_LINE_MM):g}"{dashes}/>')  # fmt: skip
    for tx, ty, text, size, bold in drawn["texts"]:
        weight = ' font-weight="bold"' if bold else ""
        output.append(f'<text x="{x + tx:.3f}" y="{y - ty:.3f}" font-size="{size}"{weight}>'
                      f"{html.escape(text)}</text>")  # fmt: skip
    return "".join(output) + "</g>"
