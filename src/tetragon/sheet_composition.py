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
    r'|<path d="M[\d.]+,38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"'
    r'(?:\s+transform="rotate\([^)]*\)")?/>'
    r"|<text [^>]*>(?:local Y|Project north|N \(grid\))</text>"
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
        label = drawing.get("title") or drawing.get("id") or "view"
        raise ValueError(f"{label}: its sheet can't be placed on another sheet")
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


SCHEDULE_TEXT_MM = 2.2  # a schedule's text on a sheet
SCHEDULE_ROW_MM = 4.4
GRAPHIC_ROW_MM = 22.0  # a graphical schedule's row: its picture 18 mm
CHAR_MM = 0.56 * SCHEDULE_TEXT_MM  # an average character's width, for column widths


def _cell(x, y, text, bold=False, size=SCHEDULE_TEXT_MM):
    weight = ' font-weight="700"' if bold else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}"{weight}>'
            f"{html.escape(str(text))}</text>")  # fmt: skip


_sizes = {}  # the schedule last drawn's size, by its key (schedule_block)
_sheet_sizes = {}  # each sheet's schedules' sizes as compose() last drew them, by sheet id


def _key(placement):
    return f"schedule:{placement['kind']}" + (":graphical" if placement.get("graphical") else "")


def schedule_rects(sheet):
    """Each placed schedule's rectangle on the sheet as compose() last drew it, by its key
    ("schedule:<kind>[:graphical]"): (left, top, width, height) in paper mm, as placed() gives
    the views'. A schedule not drawn yet is left out."""
    out, sizes = {}, _sheet_sizes.get(sheet["id"], {})
    for placement in sheet.get("schedules", []):
        size = sizes.get(_key(placement))
        if size:
            out[_key(placement)] = (placement["x_mm"], placement["y_mm"], *size)
    return out


def schedule_block(project, placement, bottom):
    """A schedule placed on a sheet (models.SheetSchedule) as SVG, its top left at its place:
    its title, header and rows, as Revit draws a schedule on a sheet, as many rows as fit above
    `bottom` (paper mm), a last line saying how many more were left off. With `graphical`, a
    door's or window's type rows each with its elevation (tetragon.graphical_schedule)."""
    from tetragon.schedules import scheduled, table

    data = scheduled(project)
    x0, y0 = placement["x_mm"], placement["y_mm"]
    if placement.get("graphical"):
        return _graphical_block(project, data, placement, bottom)
    t = table(data, placement["kind"], placement.get("itemize", True))
    labels = [c["label"] for c in t["columns"]]
    rows = [r["cells"] for r in t["rows"]]
    if not placement.get("itemize", True) and t["rows"] and "count" in t["rows"][0]:
        labels.append("Count")
        rows = [[*r["cells"], str(r["count"])] for r in t["rows"]]
    widths = [max(len(label), *(len(r[i]) for r in rows), 3) * CHAR_MM + 3
              for i, label in enumerate(labels)]  # fmt: skip
    total = sum(widths)
    room = int((bottom - y0 - 2 * SCHEDULE_ROW_MM - 4) // SCHEDULE_ROW_MM)
    shown = rows if len(rows) <= room else rows[: max(room - 1, 0)]
    out = [_cell(x0, y0 + 3.2, t["title"], bold=True, size=3)]
    y = y0 + 5
    head = y + SCHEDULE_ROW_MM
    x = x0
    for label, width in zip(labels, widths, strict=True):
        out.append(_cell(x + 1.2, head - 1.3, label, bold=True))
        x += width
    for k, row in enumerate(shown):
        x, base = x0, head + (k + 1) * SCHEDULE_ROW_MM
        for value, width in zip(row, widths, strict=True):
            out.append(_cell(x + 1.2, base - 1.3, value))
            x += width
    end = head + len(shown) * SCHEDULE_ROW_MM
    lines = [f"M{x0:.2f} {y:.2f}h{total:.2f}v{end - y:.2f}h{-total:.2f}z",
             f"M{x0:.2f} {head:.2f}h{total:.2f}"]  # fmt: skip
    thin = [f"M{x0:.2f} {head + (k + 1) * SCHEDULE_ROW_MM:.2f}h{total:.2f}"
            for k in range(len(shown) - 1)]  # fmt: skip
    x = x0
    for width in widths[:-1]:
        x += width
        thin.append(f"M{x:.2f} {y:.2f}V{end:.2f}")
    out.append(f'<path d="{" ".join(lines)}" fill="none" stroke="#24343b" stroke-width=".3"/>')
    out.append(f'<path d="{" ".join(thin)}" fill="none" stroke="#9aa3a7" stroke-width=".13"/>')
    note = t.get("total") or ""
    if len(shown) < len(rows):
        note = f"{len(rows) - len(shown)} more rows not shown (sheet full) · {note}".rstrip(" ·")
    if note:
        out.append(_cell(x0, end + 3.4, note, size=2))
    _sizes[_key(placement)] = (total, end + (4 if note else 0) - y0)
    return f'<g class="sheet-schedule" data-schedule="{placement["kind"]}">{"".join(out)}</g>'


def _graphical_block(project, data, placement, bottom):
    from tetragon.graphical_schedule import common_scale, elevation, mark_lines, types
    from tetragon.live import opening_marks

    kind, x0, y0 = placement["kind"], placement["x_mm"], placement["y_mm"]
    title = {"door": "Door Schedule", "window": "Window Schedule"}[kind]
    rows = types(data, kind, opening_marks(project))
    picture = GRAPHIC_ROW_MM - 4
    scale = common_scale(kind, rows, picture) if rows else 1.0
    columns = ((0, "Elevation"), (24, "Marks"), (84, "Type"), (124, "W × H"), (148, "Count"))
    total = 160.0
    room = int((bottom - y0 - SCHEDULE_ROW_MM - 9) // GRAPHIC_ROW_MM)
    shown = rows[: max(room, 0)]
    out = [_cell(x0, y0 + 3.2, title, bold=True, size=3)]
    head = y0 + 5 + SCHEDULE_ROW_MM
    out += [_cell(x0 + dx + 1.2, head - 1.3, label, bold=True) for dx, label in columns]
    for k, row in enumerate(shown):
        top = head + k * GRAPHIC_ROW_MM
        middle = top + GRAPHIC_ROW_MM / 2 + 0.8
        out.append(elevation(kind, row["spec"], x0 + 2, top + 2, picture, scale))
        lines = mark_lines(row["marks"], 34)
        for n, line in enumerate(lines[:4]):
            out.append(_cell(x0 + 25.2, middle + (n - (min(len(lines), 4) - 1) / 2) * 3, line))
        spec = row["spec"]
        out.append(_cell(x0 + 85.2, middle, row["name"]))
        out.append(_cell(x0 + 125.2, middle, f"{spec['width_mm']:.0f} × {spec['height_mm']:.0f}"))
        out.append(_cell(x0 + 149.2, middle, len(row["ids"])))
    end = head + len(shown) * GRAPHIC_ROW_MM
    y = y0 + 5
    frame = f"M{x0:.2f} {y:.2f}h{total}v{end - y:.2f}h{-total}z M{x0:.2f} {head:.2f}h{total}"
    thin = " ".join(f"M{x0:.2f} {head + (k + 1) * GRAPHIC_ROW_MM:.2f}h{total}"
                    for k in range(len(shown) - 1))  # fmt: skip
    out.append(f'<path d="{frame}" fill="none" stroke="#24343b" stroke-width=".3"/>')
    if thin:
        out.append(f'<path d="{thin}" fill="none" stroke="#9aa3a7" stroke-width=".13"/>')
    if len(shown) < len(rows):
        out.append(_cell(x0, end + 3.4, f"{len(rows) - len(shown)} more types not shown "
                                         "(sheet full)", size=2))  # fmt: skip
    _sizes[_key(placement)] = (total, end + (4 if len(shown) < len(rows) else 0) - y0)
    return f'<g class="sheet-schedule" data-schedule="{kind}" data-graphical="1">{"".join(out)}</g>'


def _placed_legends(sheet, project):
    """The sheet's placed legends as drawn now: [(key, placement, legend annotation, scale)],
    each keyed "legend:<view>:<legend>" or "legend:keynotes"; a view's legend from its view as
    it is now, the Keynote Legend by sheet keying the keynotes of the sheet's own views in key
    order (none, left out)."""
    from tetragon import keynotes
    from tetragon.dimension_refs import resolve_drawing

    by_id = {d["id"]: d for d in project.get("drawings", [])}
    elements = {e["id"]: e for e in project.get("elements", [])}
    table = keynotes.texts(project)
    out = []
    for index, placed in enumerate(sheet.get("legends", []), 1):
        if placed.get("keynotes"):
            rows, seen = [], set()
            for view in sheet.get("views", []):
                drawing = by_id.get(view["drawing"])
                for row in keynotes.entries_for(drawing or {}, elements, table):
                    if row["key"] not in seen:
                        seen.add(row["key"])
                        rows.append(row)
            if not rows:
                continue
            annotation = {"id": f"sheet-legend-{index}", "kind": "legend",
                          "text": placed.get("title", "Keynote Legend"),
                          "entries": sorted(rows, key=lambda r: r["key"])}  # fmt: skip
            out.append(("legend:keynotes", placed, annotation, 100))
            continue
        drawing = by_id.get(placed["drawing"])
        if drawing is None:
            continue
        drawn = resolve_drawing(drawing, project)
        annotation = next((a for a in drawn.get("annotations", [])
                           if a["id"] == placed["legend"] and a.get("entries")), None)  # fmt: skip
        if annotation is not None:
            key = f"legend:{placed['drawing']}:{placed['legend']}"
            out.append((key, placed, annotation, drawing.get("scale", 100)))
    return out


def legend_blocks(sheet, project):
    """The sheet's placed legends on paper (models.SheetLegend, _placed_legends)."""
    from tetragon import legends
    from tetragon.detail_components import family_map

    families = family_map(project)
    return "".join(
        f'<g class="sheet-legend">'
        f"{legends.svg(annotation, p['x_mm'], p['y_mm'], scale, families)}</g>"
        for _, p, annotation, scale in _placed_legends(sheet, project)
    )


def legend_rects(sheet, project):
    """Each placed legend's rectangle on the sheet, by its key (_placed_legends): (left, top,
    width, height) in paper mm, as schedule_rects gives the schedules', so it drags to move."""
    from tetragon import legends

    return {key: (p["x_mm"], p["y_mm"], legends.width_of(a), legends.height_of(a))
            for key, p, a, _ in _placed_legends(sheet, project)}  # fmt: skip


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
    placed_schedules = ""
    _sheet_sizes[sheet["id"]] = {}
    for placement in sheet.get("schedules", []):
        placed_schedules += schedule_block(project, placement, footer - 2)
        _sheet_sizes[sheet["id"]][_key(placement)] = _sizes[_key(placement)]
    count = len(sheet.get("schedules", []))
    schedules_note = f" · {count} schedule{'s' if count > 1 else ''}" if count else ""
    orientation = ""
    if any(
        drawings[v["drawing"]].get("kind") == "plan" and style_of(drawings[v["drawing"]])
        == "architectural" for v in sheet["views"]
    ):  # fmt: skip
        from tetragon.sheet_annotations import grid_north_mark

        orientation = grid_north_mark(project.get("site"), width) or (
            f'<path d="M{width - 27},38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none"/>'
            f'<text x="{width - 27}" y="42" text-anchor="middle" font-size="2.4">Project north</text>'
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
{"".join(views)}<g class="sheet">{placed_schedules}{legend_blocks(sheet, project)}</g>
<g class="sheet">{"".join(titles)}{orientation}
<rect x="10" y="10" width="{width - 20}" height="{height - 20}" fill="none" stroke="#24343b" stroke-width=".25"/>
<path d="M10 {footer}H{width - 10} M{width - 125} {footer}V{height - 10}" stroke="#24343b" stroke-width=".25"/>
{schedule_svg(revisions, width - 10, footer)}
<text x="16" y="{footer + 9}" font-size="4">{name}</text>
<text x="16" y="{footer + 17}" font-size="3.5">{title}</text>
<text x="16" y="{footer + 25}" font-size="2.5">SHEET · {len(views)} views{schedules_note} · {html.escape(detail)}</text>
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
