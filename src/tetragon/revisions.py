"""Revit's revisions: Sheet Issues/Revisions, revision clouds and the revision schedule.

The project lists its revisions in sequence (Project.revisions: number, date, description,
issued). A revision cloud (a `revision_cloud` annotation) rings what a revision changed in a
view, tagged with its number. A sheet's revision schedule, over its title block, lists the
revisions clouded on its views and those it names itself (Revit's Revisions on Sheet), in the
project's sequence; its title block's revision is the latest of them unless it has a label of
its own. Standard library only: the FreeCAD workbench draws clouds too.
"""

import html
import math

CLOUD_ARC_MM = 6.0  # a cloud's scallop on paper, as Revit's default
ROW_MM = 4.5
SCHEDULE_MM = 115.0  # the schedule's width: the title block's right-hand box


def on_sheet(project, sheet=None, drawing=None):
    """The revisions a sheet lists, in the project's sequence: those it names and those
    clouded on its views. `sheet` is a sheet of several views; `drawing`, a view printed on a
    sheet of its own."""
    drawings = {d["id"]: d for d in project.get("drawings", [])}
    if sheet is not None:
        named = set(sheet.get("revisions", []))
        views = [drawings[v["drawing"]] for v in sheet.get("views", []) if v["drawing"] in drawings]
    else:
        named = set(drawing.get("revisions", []))
        views = [drawing]
    named |= {
        a["revision_id"] for d in views for a in d.get("annotations", []) if a.get("revision_id")
    }
    return [r for r in project.get("revisions", []) if r["id"] in named]


def current(revisions, label=""):
    """The title block's revision: its own label, else the latest revision on the sheet."""
    return label or (revisions[-1]["number"] if revisions else "")


def signed_area(points):
    return (
        sum(
            a[0] * b[1] - b[0] * a[1] for a, b in zip(points, [*points[1:], points[0]], strict=True)
        )
        / 2
    )


def scallops(points, arc):
    """The cloud's arcs round a closed outline: [(start, end)] of about `arc` each, every edge
    divided evenly."""
    out = []
    for a, b in zip(points, [*points[1:], points[0]], strict=True):
        length = math.dist(a[:2], b[:2])
        if length < 1e-9:
            continue
        n = max(1, round(length / arc))
        for i in range(n):
            out.append(
                (
                    (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n),
                    (a[0] + (b[0] - a[0]) * (i + 1) / n, a[1] + (b[1] - a[1]) * (i + 1) / n),
                )
            )
    return out


def cloud_path(points, arc=CLOUD_ARC_MM):
    """The SVG path of a cloud round paper points (y down): arcs bulging outward, whichever
    way the outline runs."""
    pieces = scallops(points, arc)
    if not pieces:
        return ""
    # On paper a positive area runs clockwise, its outside to the left: sweep 1 bulges there.
    sweep = 1 if signed_area(points) > 0 else 0
    d = [f"M{pieces[0][0][0]:.3f},{pieces[0][0][1]:.3f}"]
    for start, end in pieces:
        r = math.dist(start, end) * 0.6
        d.append(f"A{r:.3f},{r:.3f} 0 0 {sweep} {end[0]:.3f},{end[1]:.3f}")
    return " ".join(d) + " Z"


def cloud_polyline(points, arc, steps=6):
    """A cloud round model points (y up) as a polyline: each arc sampled in `steps`, bulging
    outward. For views that draw lines, not arcs."""
    out = []
    inside_left = signed_area(points) > 0  # anticlockwise: the inside to the left
    for start, end in scallops(points, arc):
        dx, dy = end[0] - start[0], end[1] - start[1]
        chord = math.hypot(dx, dy)
        left = (-dy / chord, dx / chord)
        outward = (-left[0], -left[1]) if inside_left else left
        radius = chord * 0.6
        rise = math.sqrt(radius * radius - (chord / 2) ** 2)
        middle = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        centre = (middle[0] - outward[0] * rise, middle[1] - outward[1] * rise)
        a0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
        a1 = math.atan2(end[1] - centre[1], end[0] - centre[0])
        top = math.atan2(outward[1], outward[0])
        sweep = (a1 - a0) % (2 * math.pi)
        if (top - a0) % (2 * math.pi) > sweep:  # the short way misses the bulge: go round
            sweep -= 2 * math.pi
        if not out:
            out.append(start)
        for k in range(1, steps + 1):
            angle = a0 + sweep * k / steps
            out.append((centre[0] + radius * math.cos(angle), centre[1] + radius * math.sin(angle)))
    return out


def cloud_svg(annotation, paper_points, number):
    """A revision cloud on paper and its tag: the revision's number in a triangle at the
    cloud's first point, as Revit's revision tag."""
    x, y = paper_points[0]
    tag = (
        f'<path class="revision-tag" d="M{x:.3f},{y - 4.2:.3f} L{x + 3.6:.3f},{y + 2.1:.3f} '
        f'L{x - 3.6:.3f},{y + 2.1:.3f} Z" fill="#ffffff" stroke="#000000" stroke-width=".25"/>'
        f'<text x="{x:.3f}" y="{y + 1.2:.3f}" text-anchor="middle" font-size="2.2">'
        f"{html.escape(number)}</text>"
    )
    return (
        f'<g class="revision-cloud" data-annotation="{html.escape(annotation["id"])}">'
        f'<path d="{cloud_path(paper_points)}" fill="none" stroke="#000000" '
        f'stroke-width=".35"/>{tag}</g>'
    )


def schedule_svg(revisions, right, bottom, width=SCHEDULE_MM):
    """Revit's revision schedule standing on the title block at its right: Rev, Date and
    Description, a row per revision, the latest last. Empty without revisions."""
    if not revisions:
        return ""
    rows = [("Rev", "Date", "Description")]
    rows += [(r["number"], r.get("date", ""), r.get("description", "")) for r in revisions]
    left, top = right - width, bottom - ROW_MM * len(rows)
    columns = (left, left + 14, left + 38)
    fit = int((right - columns[2] - 2) / 1.25)  # characters at 2.4 mm
    out = [
        f'<g class="revision-schedule"><rect x="{left:.3f}" y="{top:.3f}" width="{width:.3f}" '
        f'height="{ROW_MM * len(rows):.3f}" fill="#ffffff" stroke="#24343b" stroke-width=".25"/>'
    ]
    for i, row in enumerate(rows):
        y = top + ROW_MM * i
        if i:
            out.append(
                f'<path d="M{left:.3f} {y:.3f}H{right:.3f}" stroke="#24343b" stroke-width=".13"/>'
            )
        weight = ' font-weight="700"' if i == 0 else ""
        for x, value in zip(columns, row, strict=True):
            value = value if len(value) <= fit else value[: fit - 1] + "…"
            out.append(
                f'<text x="{x + 1.5:.3f}" y="{y + 3.3:.3f}" font-size="2.4"{weight}>'
                f"{html.escape(value)}</text>"
            )
    for x in columns[1:]:
        out.append(
            f'<path d="M{x:.3f} {top:.3f}V{bottom:.3f}" stroke="#24343b" stroke-width=".13"/>'
        )
    return "".join(out) + "</g>"
