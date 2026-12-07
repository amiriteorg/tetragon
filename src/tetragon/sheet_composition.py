"""Sheets of several views (tetragon.models.Sheet), as Revit places views on a sheet.

Each view is its drawing's own sheet SVG, as the build draws it, without that sheet's border
and title block: its content, its styles scoped to it, cropped to the area it inks and moved to
its place on the new sheet, with Revit's view title under it. The new sheet has a title block
of its own. Each view's own sheet is untouched.

Qt's SVG renderer, which writes Tetragon's PDFs, draws neither nested <svg> viewports nor clip
paths (SVG Tiny 1.2): a view is cropped by taking only its content, whose ink lies inside the
crop. Standard library only, but ink_box, which needs Qt to render the view once.
"""

from __future__ import annotations

import html
import re

PAPER = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}
MARGIN_MM = 3  # around a view's ink
TITLE_BLOCK_MM = 33  # a composed sheet's title block, above its border
# The orientation mark an architectural plan's sheet draws (sheet_annotations.orientation_mark):
# a grid-north arrow or a local Y mark.
ORIENTATION = (
    r'<g class="grid-north" transform="rotate\([^)]*\)">'
    r'<path d="M[\d.]+,38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"/></g>'
    r'|<path d="M[\d.]+,38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"/>'
    r"|<text [^>]*>(?:local Y|N \(grid\))</text>"
)
VIEW_TITLE_MM = 9  # Revit's view title under each view
_TEXT_TAG = re.compile(r"<text\b([^>]*?)(/?)>")
_ATTRIBUTE = re.compile(r'([\w:-]+)="([^"]*)"')
_TEXT = re.compile(r"<text\b([^>]*?)>(.*?)</text>", re.S)
_HALO_ONLY = re.compile(r'\s(?:paint-order|fill)="[^"]*"')
_GLYPHS_ONLY = re.compile(r'\s(?:paint-order|stroke(?:-[a-z]+)?)="[^"]*"')


def halos_under(svg):
    """`svg` with each label's white halo drawn under its glyphs. A label haloed with
    paint-order="stroke" is drawn as two runs, the halo alone and then the glyphs, since Qt's
    SVG renderer ignores paint-order and would stroke over the glyphs: in a PDF, eaten letters."""

    def split(match):
        attributes, content = match.groups()
        if 'paint-order="stroke"' not in attributes or 'stroke="' not in attributes:
            return match.group(0)
        halo = _HALO_ONLY.sub("", attributes) + ' fill="none"'
        glyphs = _GLYPHS_ONLY.sub("", attributes)
        return f"<text{halo}>{content}</text><text{glyphs}>{content}</text>"

    return _TEXT.sub(split, svg)


def qt_text(svg):
    """`svg` with each <text> that sets its own font-size drawn as Qt's SVG renderer up to 6.8
    drew every run: laid out at 100 units and scaled to its size. From 6.9 the renderer lays a run
    out at its nominal size, and sheet text is sized in paper mm (2.4–7): there macOS's system
    font takes its caption tracking, and a 7 mm title came out 26 % wider (Qt 6.11, FreeCAD
    26.3). Positions scale with the glyphs, under a scale() appended to the run's transform, so
    the run stands where it did; text without a numeric font-size is left as it is. A stroke
    keeps its width on paper, and a label's white halo is drawn under its glyphs
    (halos_under): inside the scaled run it was a hairline, and a PDF viewer draws a hairline a
    pixel wide over the glyphs, eating small letters at any zoom."""

    def number(value):
        return format(value, ".12g")

    def scaled(match):
        if _ATTRIBUTE.sub("", match.group(1)).strip():
            return match.group(0)  # an attribute it cannot read back as written
        attributes = dict(_ATTRIBUTE.findall(match.group(1)))
        try:
            size = float(attributes["font-size"])
            if not 0 < size < 100:
                return match.group(0)
            k = 100 / size
            for name in ("x", "y", "dx", "dy"):
                if name in attributes:
                    values = re.split(r"[\s,]+", attributes[name].strip())
                    attributes[name] = " ".join(number(float(v) * k) for v in values if v)
        except (KeyError, ValueError):
            return match.group(0)
        attributes["font-size"] = "100"
        if "stroke-width" in attributes:  # a halo keeps its width on paper
            try:
                attributes["stroke-width"] = number(float(attributes["stroke-width"]) * k)
            except ValueError:
                return match.group(0)
        attributes["transform"] = f"{attributes.get('transform', '')} scale({number(size / 100)})"
        attributes["transform"] = attributes["transform"].strip()
        written = " ".join(f'{name}="{value}"' for name, value in attributes.items())
        return f"<text {written}{match.group(2)}>"

    return _TEXT_TAG.sub(scaled, halos_under(svg))


def style_of(drawing):
    """Which sheet a drawing draws (tetragon.drawings, architectural_drawings, presentation)."""
    if drawing.get("detail") != "architectural":
        return "outline"
    return "presentation" if drawing.get("presentation") else "architectural"


def drawable_area(drawing):
    """Where a view's content can be on its own sheet, between that sheet's border and title
    block, in paper mm: (x0, y0, x1, y1)."""
    width, height = PAPER[drawing.get("paper", "A3")]
    style = style_of(drawing)
    if style == "outline":
        return (10.5, 10.5, width - 10.5, 251.5)
    if style == "presentation":
        return (12.0, 36.0, width - 12.0, height - 25.0)
    return (10.5, 10.5, width - 10.5, height - 43.5)


def content(svg, drawing):
    """A view's own sheet SVG without its border and title block: (defs and styles, content).
    Raises ValueError for a sheet whose layout isn't one Tetragon draws."""
    width, height = PAPER[drawing.get("paper", "A3")]
    style = style_of(drawing)
    head = "".join(re.findall(r"<defs>.*?</defs>|<style>.*?</style>", svg, flags=re.S))
    if style == "architectural":
        frame = (
            f'<rect x="10" y="10" width="{width - 20}" height="{height - 20}" fill="none" '
            'stroke="#24343b" stroke-width=".25"/>'
        )
        end = f'<path d="M10 {height - 43}H{width - 10}'
    elif style == "presentation":
        frame = f'<rect width="{width}" height="{height}" fill="white"/>'
        end = '<g class="presentation-frame">'
    else:
        frame = '<path d="M10 252H410 M300 252V287"/></g>'
        end = '<g font-family="sans-serif" fill="#24343b">'
    start, stop = svg.find(frame), svg.find(end)
    if start < 0 or stop < start:
        raise ValueError(f"{drawing['title']}: its sheet can't be placed on another sheet")
    body = svg[start + len(frame) : stop]
    # A plan's local Y mark stands in its sheet's corner: the composed sheet draws one of its own.
    body = re.sub(ORIENTATION, "", body)
    if style == "outline":
        # Its overall dimension's label stands in the title group: keep it with the view.
        body += "".join(re.findall(r"<text[^>]*>[^<]* mm overall</text>", svg[stop:]))
    return head, body


def scoped(head, body, scope):
    """A view's defs, styles and content scoped to it: its CSS selectors under `.scope`, its
    ids (and references to them) prefixed, so views of different styles share a sheet."""
    ids = set(re.findall(r'\bid="([^"]+)"', head + body))

    def rename(text):
        for name in ids:
            text = text.replace(f'id="{name}"', f'id="{scope}-{name}"')
            text = text.replace(f"url(#{name})", f"url(#{scope}-{name})")
            text = text.replace(f'href="#{name}"', f'href="#{scope}-{name}"')
        return text

    def style(match):
        rules = []
        for rule in match.group(1).split("}"):
            if "{" not in rule:
                continue
            selectors, declarations = rule.split("{", 1)
            prefixed = ",".join(f".{scope} {s.strip()}" for s in selectors.split(","))
            rules.append(f"{prefixed}{{{declarations}}}")
        return "<style>" + "".join(rules) + "</style>"

    head = re.sub(r"<style>(.*?)</style>", style, head, flags=re.S)
    return rename(head), rename(body)


def view_size(box):
    """The space a view takes on a sheet, its title under it."""
    _, _, w, h = box
    return w, h + VIEW_TITLE_MM


def placed(sheet, boxes):
    """Each view's rectangle on the sheet, its ink centred at its place: {drawing id: (left,
    top, width, height)} in paper mm. `boxes` are the views' ink (ink_box) on their own
    sheets."""
    out = {}
    for view in sheet["views"]:
        _, _, w, h = boxes[view["drawing"]]
        out[view["drawing"]] = (view["x_mm"] - w / 2, view["y_mm"] - h / 2, w, h)
    return out


def default_places(paper, count):
    """Where a new sheet's views go before they are dragged into place: side by side across
    the space above the title block, centred."""
    width, height = PAPER[paper]
    left, right = 10, width - 10
    top, bottom = 10, height - 10 - TITLE_BLOCK_MM
    column = (right - left) / max(1, count)
    middle = (top + bottom) / 2 - VIEW_TITLE_MM / 2
    return [(round(left + column * (i + 0.5), 1), round(middle, 1)) for i in range(count)]


def compose(sheet, drawings, svgs, boxes, project):
    """The sheet's SVG: its views (each its drawing's sheet content, scoped and cropped to its
    ink box) at their places, each with Revit's view title, inside a border and title block.
    `drawings` and `svgs` map drawing ids to drawings and their own sheets' SVGs."""
    width, height = PAPER[sheet["paper"]]
    heads, views, titles = [], [], []
    rects = placed(sheet, boxes)
    for index, view in enumerate(sheet["views"], 1):
        drawing = drawings[view["drawing"]]
        head, body = scoped(*content(svgs[view["drawing"]], drawing), f"v{index}")
        heads.append(head)
        left, top, w, h = rects[view["drawing"]]
        bx, by, _, _ = boxes[view["drawing"]]
        views.append(
            f'<g class="v{index}" data-drawing="{html.escape(view["drawing"])}" '
            f'transform="translate({left - bx:.3f},{top - by:.3f})">{body}</g>'
        )
        label = f"{index}  {drawing['title']}"
        y = top + h + 4.5
        titles.append(
            f'<text x="{left:.3f}" y="{y:.3f}" font-size="3.2" font-weight="700">'
            f"{html.escape(label)}</text>"
            f'<path d="M{left:.3f} {y + 1.4:.3f}h{max(30, len(label) * 1.9):.1f}" '
            'stroke="#24343b" stroke-width=".25"/>'
            f'<text x="{left:.3f}" y="{y + 4.6:.3f}" font-size="2.4">'
            f"1 : {drawing.get('scale', 100)}</text>"
        )
    footer = height - 10 - TITLE_BLOCK_MM
    orientation = ""
    if any(
        drawings[v["drawing"]].get("kind") == "plan" and style_of(drawings[v["drawing"]])
        == "architectural" for v in sheet["views"]
    ):  # fmt: skip
        from tetragon.sheet_annotations import grid_north_mark

        orientation = grid_north_mark(project.get("site"), width) or (
            f'<path d="M{width - 27},38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"/>'
            f'<text x="{width - 27}" y="42" text-anchor="middle" font-size="2.4">local Y</text>'
        )
    from tetragon.revisions import current, on_sheet, schedule_svg

    revisions = on_sheet({**project, "drawings": list(drawings.values())}, sheet=sheet)
    name, number = html.escape(project["name"]), html.escape(sheet["number"])
    title = html.escape(sheet["name"])
    detail = " · ".join(
        part
        for part in (
            f"model rev. {project.get('revision', 0)}",
            sheet.get("issue_date", ""),
            current(revisions, sheet.get("revision_label", "")),
        )
        if part
    )
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}">
<title>{name} — {number} {title}</title>
{"".join(heads)}<style>.sheet text{{font-family:sans-serif;fill:#23333b}}</style>
<rect width="{width}" height="{height}" fill="white"/>
{"".join(views)}
<g class="sheet">{"".join(titles)}{orientation}
<rect x="10" y="10" width="{width - 20}" height="{height - 20}" fill="none" stroke="#24343b" stroke-width=".25"/>
<path d="M10 {footer}H{width - 10} M{width - 125} {footer}V{height - 10}" stroke="#24343b" stroke-width=".25"/>
{schedule_svg(revisions, width - 10, footer)}
<text x="16" y="{footer + 9}" font-size="4">{name}</text>
<text x="16" y="{footer + 17}" font-size="3.5">{title}</text>
<text x="16" y="{footer + 25}" font-size="2.5">SHEET · {len(views)} views · {html.escape(detail)}</text>
<text x="{width - 119}" y="{footer + 12}" font-size="7" font-weight="700">{number}</text>
<text x="{width - 119}" y="{footer + 21}" font-size="2.8">{sheet["paper"]} · as indicated</text>
</g>
</svg>'''


def ink_box(svg, drawing, pixels_per_mm=2.0):
    """The area a view's content inks on its own sheet (content(): no border, title block or
    orientation mark), inside its drawable area, with a margin: (x, y, width, height) in paper
    mm. Renders it once with Qt; FreeCAD's Python has it."""
    import numpy

    try:
        from PySide import QtCore, QtGui, QtSvg

        application = QtGui.QApplication
    except ImportError:
        from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

        application = QtWidgets.QApplication
    # Text needs fonts, which need an application; the build's worker is headless.
    app = application.instance() or application([])  # noqa: F841

    width, height = PAPER[drawing.get("paper", "A3")]
    image = QtGui.QImage(
        round(width * pixels_per_mm), round(height * pixels_per_mm), QtGui.QImage.Format_RGB32
    )
    image.fill(0xFFFFFFFF)
    head, body = content(svg, drawing)
    alone = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" '
        f'viewBox="0 0 {width} {height}">{head}{body}</svg>'
    )
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(qt_text(alone).encode("utf-8")))
    painter = QtGui.QPainter(image)
    renderer.render(painter)
    painter.end()
    pixels = numpy.frombuffer(image.constBits(), numpy.uint8).reshape(
        image.height(), image.bytesPerLine() // 4, 4
    )[:, : image.width(), :3]
    x0, y0, x1, y1 = drawable_area(drawing)
    a, b = int(y0 * pixels_per_mm) + 1, int(y1 * pixels_per_mm) - 1
    c, d = int(x0 * pixels_per_mm) + 1, int(x1 * pixels_per_mm) - 1
    inked = pixels[a:b, c:d].min(axis=2) < 245
    rows, columns = numpy.nonzero(inked.any(axis=1))[0], numpy.nonzero(inked.any(axis=0))[0]
    if not len(rows):
        raise ValueError(f"{drawing['title']} draws nothing to place on a sheet")
    top = max(y0, (a + rows[0]) / pixels_per_mm - MARGIN_MM)
    bottom = min(y1, (a + rows[-1] + 1) / pixels_per_mm + MARGIN_MM)
    left = max(x0, (c + columns[0]) / pixels_per_mm - MARGIN_MM)
    right = min(x1, (c + columns[-1] + 1) / pixels_per_mm + MARGIN_MM)
    return (round(left, 2), round(top, 2), round(right - left, 2), round(bottom - top, 2))
