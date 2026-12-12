"""Graphical door and window schedules, as Vectorworks and Revit present them: one row per
type with its elevation from outside drawn beside its marks, size, count and levels.

The elevations are the family previews' shapes (tetragon.studio.window_elevation and
door_elevation), fitted into each row's picture box. Standard library only: A3 SVG sheets,
paper millimetres.
"""

from __future__ import annotations

import html
import re

from tetragon.live import opening_marks
from tetragon.properties import type_name
from tetragon.view_tools import all_instances

PAPER = (420.0, 297.0)
ROW_MM = 34.0
LINE_MM = 4.2  # a mark line's height in a row
MARK_CHARS = 40  # a mark line's length: the Marks column's width
PICTURE_MM = 30.0
TOP_MM = 40.0
COLUMNS = ((15, "Elevation"), (55, "Marks"), (130, "Type"), (250, "W × H"), (290, "Count"),
           (310, "Levels"))  # fmt: skip
FILL = {"frame": "#e4e6e2", "sash": "#ecedea", "glass": "#cfe1ea", "bar": "#5b625c",
        "leaf": "#f1eee6", "sidelight": "#cfe1ea", "sill": "#b9bcb5"}  # fmt: skip
TITLES = {"window": "Window Schedule", "door": "Door Schedule"}


def types(project, kind, marks=None):
    """The project's doors or windows grouped by type, as Revit's Select All Instances groups
    them: [{"name", "spec", "ids", "marks", "levels"}], by name. `marks` {id: mark}, the
    project's own (tetragon.live.opening_marks) by default."""
    members = [e for e in project["elements"] if e["kind"] == kind]
    marks = marks if marks is not None else opening_marks(project)
    storeys = {s["id"]: s["name"] for s in project.get("storeys", [])}
    seen, out = set(), []
    for element in members:
        if element["id"] in seen:
            continue
        ids = all_instances(members, [element["id"]])
        seen.update(ids)
        group = [e for e in members if e["id"] in ids]
        out.append({
            "name": type_name(element),
            "spec": element,
            "ids": ids,
            "marks": sorted(marks.get(i, i) for i in ids),
            "levels": sorted({storeys.get(e["storey"], e["storey"]) for e in group}),
        })  # fmt: skip
    return sorted(out, key=lambda t: t["name"])


def mark_lines(marks, width=MARK_CHARS):
    """Every one of a type's marks, as lines of at most `width` characters: sorted, a run of
    consecutive numbers as a range ("W01–W03"), the runs comma-separated, a line that runs
    on ending in its comma."""

    def key(mark):
        m = re.fullmatch(r"(\D*)(\d+)", mark)
        return (m[1], int(m[2])) if m else (mark, -1)

    runs = []  # [first, last, prefix, number]
    for mark in sorted(marks, key=key):
        prefix, number = key(mark)
        last = runs[-1] if runs else None
        if last and number >= 0 and last[2] == prefix and last[3] + 1 == number:
            last[1], last[3] = mark, number
        else:
            runs.append([mark, mark, prefix, number])
    texts = [a if a == b else f"{a}–{b}" for a, b, *_ in runs]
    lines = []
    for text in texts:
        if lines and len(lines[-1]) + 2 + len(text) <= width:
            lines[-1] += ", " + text
        elif lines:
            lines[-1] += ","
            lines.append(text)
        else:
            lines.append(text)
    return lines


def row_height(row):
    """A row's height: ROW_MM, or more where its marks take more lines."""
    return max(ROW_MM, len(mark_lines(row["marks"])) * LINE_MM + 6)


def drawn(kind, spec):
    """A type's elevation shapes from outside (tetragon.studio), or [] where its parameters
    can't be drawn."""
    from tetragon.studio import door_elevation, window_elevation

    try:
        return (window_elevation if kind == "window" else door_elevation)(spec)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return []


def common_scale(kind, rows, size):
    """One scale for every elevation of a schedule (paper mm per mm), the largest type's
    fitting the picture box: sizes compare by eye, as on Vectorworks' schedules."""
    from tetragon.studio import shape_bounds

    largest = 1.0
    for row in rows:
        shapes = drawn(kind, row["spec"])
        if shapes:
            x0, y0, x1, y1 = shape_bounds(shapes)
            largest = max(largest, x1 - x0, y1 - y0)
    return size / largest


def elevation(kind, spec, x, y, size, scale=None):
    """A type's elevation from outside, centred in the square box at (x, y) (paper mm, y
    down), at `scale` (or filling the box): its shapes filled by role, outlined thin."""
    from tetragon.studio import shape_bounds

    shapes = drawn(kind, spec)
    if not shapes:
        return ""
    x0, y0, x1, y1 = shape_bounds(shapes)
    scale = scale or size / max(x1 - x0, y1 - y0, 1.0)
    ox = x + (size - (x1 - x0) * scale) / 2
    oy = y + (size + (y1 - y0) * scale) / 2  # the shapes' y runs up: flipped

    def at(px, py):
        return ox + (px - x0) * scale, oy - (py - y0) * scale

    out = []
    for shape in shapes:
        fill = FILL.get(shape.get("role"), "#ffffff")
        if shape["type"] == "rect":
            rx, ry, rw, rh = shape["rect"]
            ax, ay = at(rx, ry + rh)
            out.append(f'<rect x="{ax:.3f}" y="{ay:.3f}" width="{rw * scale:.3f}" '
                       f'height="{rh * scale:.3f}" fill="{fill}" stroke="#3a403b" '
                       'stroke-width=".12"/>')  # fmt: skip
        elif shape["type"] == "poly":
            points = " ".join(f"{a:.3f},{b:.3f}" for a, b in (at(*p) for p in shape["points"]))
            tag = "polygon" if shape.get("closed", True) else "polyline"
            filled = fill if shape.get("closed", True) else "none"
            # A dashed line (an inward door's swing) dashed, as the family preview draws it.
            dash = ' stroke-dasharray=".8 .5"' if shape.get("dash") else ""
            out.append(f'<{tag} points="{points}" fill="{filled}" stroke="#3a403b" '
                       f'stroke-width=".12"{dash}/>')  # fmt: skip
    return f'<g class="schedule-elevation">{"".join(out)}</g>'


def sheets(project, kind, marks=None):
    """The graphical schedule of the project's doors or windows as A3 SVG sheets: a title,
    a header row, then a row per type, as many rows as fit a sheet. `marks` as types()."""
    if kind not in TITLES:
        raise ValueError("A graphical schedule is of doors or windows")
    rows = types(project, kind, marks)
    if not rows:
        raise ValueError(f"The project has no {kind}s to schedule")
    room = PAPER[1] - TOP_MM - 15
    scale = common_scale(kind, rows, PICTURE_MM)
    pages, used = [[]], 0.0
    for row in rows:  # as many rows as fit; a row taller than a sheet has one to itself
        if pages[-1] and used + row_height(row) > room:
            pages.append([])
            used = 0.0
        pages[-1].append(row)
        used += row_height(row)
    out = []
    for number, page in enumerate(pages, 1):
        body = []
        title = f"{TITLES[kind]} — {project['name']}"
        if len(pages) > 1:
            title += f" ({number}/{len(pages)})"
        body.append(
            f'<text x="15" y="22" font-size="6" font-weight="600">{html.escape(title)}</text>'
        )
        for x, label in COLUMNS:
            body.append(
                f'<text x="{x}" y="{TOP_MM - 4}" font-size="2.6" fill="#5b625c">{label}</text>'
            )
        body.append(f'<line x1="15" y1="{TOP_MM - 2}" x2="{PAPER[0] - 15}" y2="{TOP_MM - 2}" '
                    'stroke="#202b30" stroke-width=".35"/>')  # fmt: skip
        y = TOP_MM
        for row in page:
            spec, height = row["spec"], row_height(row)
            body.append(elevation(kind, spec, 15, y + 2, PICTURE_MM, scale))
            middle = y + ROW_MM / 2 + 1
            lines = mark_lines(row["marks"])
            top = middle - (len(lines) - 1) * LINE_MM / 2 if height == ROW_MM else y + 6
            for number, line in enumerate(lines):
                body.append(f'<text x="55" y="{top + number * LINE_MM:.2f}" font-size="3">'
                            f"{html.escape(line)}</text>")  # fmt: skip
            cells = (
                (130, row["name"]),
                (250, f"{spec['width_mm']:.0f} × {spec['height_mm']:.0f}"),
                (290, str(len(row["ids"]))), (310, ", ".join(row["levels"])),
            )  # fmt: skip
            for x, value in cells:
                body.append(f'<text x="{x}" y="{middle:.2f}" font-size="3">'
                            f"{html.escape(value)}</text>")  # fmt: skip
            body.append(f'<line x1="15" y1="{y + height:.2f}" x2="{PAPER[0] - 15}" '
                        f'y2="{y + height:.2f}" stroke="#c4c8c2" stroke-width=".15"/>')  # fmt: skip
            y += height
        out.append(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{PAPER[0]:g}mm" '
            f'height="{PAPER[1]:g}mm" viewBox="0 0 {PAPER[0]:g} {PAPER[1]:g}" '
            f'data-schedule="{kind}"><rect width="100%" height="100%" fill="white"/>'
            "<style>text{font-family:sans-serif;fill:#252b26}</style>"
            f"{''.join(body)}</svg>"
        )
    return out
