"""Revit's Matchlines (View › Sheet Composition › Matchline): where two dependent views of one
parent (tetragon.scope_boxes) meet, a heavy dash-dot line on the parent, which its dependents
show, labelled MATCH LINE, each side saying where the other part is: "SEE A-102" (the other
dependent's sheet number, else its name), resolved when the sheet is drawn.

Standard library only; records are plain dicts, as tetragon.placing's.
"""

from __future__ import annotations

import html
import math

LINE_MM = 0.5  # on paper, as Revit's heavy matchline
DASH_MM = (6.0, 1.0, 1.0, 1.0)  # dash, gap, dot, gap
TEXT_MM = 2.5
LEAST_RUN_MM = 100.0  # shared edges shorter than this get no matchline


def _rect(view):
    low_a, low_b, high_a, high_b = view["crop_region_mm"]
    return low_a, low_b, high_a, high_b


def _model_point(parent, a, b):
    from tetragon.view_tools import crop_axes

    first, second = crop_axes(parent)
    point = [0.0, 0.0, 0.0]
    point[3 - first - second] = float(parent.get("position_mm", 0.0))
    point[first], point[second] = a, b
    return [round(v, 1) for v in point]


def placed(project, parent_id):
    """The parent view with matchlines where its cropped dependents meet, replacing those it
    had: for each two whose crop regions meet or overlap along one side (and run past each
    other along it), a matchline across the middle of their overlap, the length of their shared
    side. Returns (the parent, the matchlines)."""
    drawings = {d["id"]: d for d in project.get("drawings", [])}
    parent = drawings.get(parent_id)
    if parent is None:
        raise ValueError(f"There is no view {parent_id}")
    if parent.get("dependent_of"):
        raise ValueError(f"{parent['title']} is a dependent: place matchlines on its parent")
    parts = [d for d in project.get("drawings", [])
             if d.get("dependent_of") == parent_id and d.get("crop_region_mm")]  # fmt: skip
    if len(parts) < 2:
        raise ValueError(f"{parent['title']} has fewer than two cropped dependents to match")
    lines = []
    for i, first in enumerate(parts):
        for second in parts[i + 1 :]:
            a0, b0, a1, b1 = _rect(first)
            c0, d0, c1, d1 = _rect(second)
            over_a = (max(a0, c0), min(a1, c1))
            over_b = (max(b0, d0), min(b1, d1))
            run_a, run_b = over_a[1] - over_a[0], over_b[1] - over_b[0]
            if run_b >= LEAST_RUN_MM and -1.0 <= run_a < min(a1 - a0, c1 - c0) / 2:
                # Side by side along a: a line of constant a, from low b to high b.
                a = (over_a[0] + over_a[1]) / 2
                left, right = (first, second) if a0 + a1 < c0 + c1 else (second, first)
                points = [_model_point(parent, a, over_b[0]), _model_point(parent, a, over_b[1])]
            elif run_a >= LEAST_RUN_MM and -1.0 <= run_b < min(b1 - b0, d1 - d0) / 2:
                # One above the other along b: a line of constant b, from high a to low a.
                b = (over_b[0] + over_b[1]) / 2
                left, right = (first, second) if b0 + b1 < d0 + d1 else (second, first)
                points = [_model_point(parent, over_a[1], b), _model_point(parent, over_a[0], b)]
            else:
                continue
            lines.append({"id": f"matchline_{len(lines) + 1}", "kind": "matchline",
                          "space": "model", "points": points,
                          "matched_views": [left["id"], right["id"]]})  # fmt: skip
    if not lines:
        raise ValueError(f"No two of {parent['title']}'s dependents meet along a side")
    kept = [a for a in parent.get("annotations", []) if a["kind"] != "matchline"]
    taken = {a["id"] for a in kept}
    for line in lines:
        n = 1
        while f"matchline_{n}" in taken:
            n += 1
        line["id"] = f"matchline_{n}"
        taken.add(line["id"])
    return {**parent, "annotations": [*kept, *lines]}, lines


def reference(project, view_id):
    """What a matchline says of the view on its other side: its sheet's number, else its
    name."""
    from tetragon.placing import sheet_of_view

    view = next((d for d in project.get("drawings", []) if d["id"] == view_id), None)
    if view is None:
        return "?"
    sheet = sheet_of_view(project, view_id)
    return (sheet["number"] if sheet else view.get("sheet_number")) or view["title"]


def svg(annotation, points, project):
    """A matchline on paper: its heavy dash-dot line, MATCH LINE along its middle, and beside
    it on each side SEE the view on the other side. `points` are its two ends on paper."""
    (x0, y0), (x1, y1) = points
    length = math.dist((x0, y0), (x1, y1)) or 1.0
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    # Paper is y down: the left of the line, as the model sees it, is (uy, -ux) here.
    lx, ly = uy, -ux
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    angle = math.degrees(math.atan2(uy, ux))
    if angle > 90 or angle <= -90:
        angle -= 180 if angle > 0 else -180
    left, right = annotation["matched_views"]
    dash = " ".join(f"{v:g}" for v in DASH_MM)
    parts = [
        f'<g class="matchline" data-annotation="{annotation["id"]}">',
        f'<path d="M{x0:.3f},{y0:.3f} L{x1:.3f},{y1:.3f}" stroke="#000000" '
        f'stroke-width="{LINE_MM}" stroke-dasharray="{dash}" fill="none"/>',
    ]
    for side, view_id, offset in (("left", right, 3.5), ("right", left, -3.5)):
        # Each side's label names the view across the line from it.
        x, y = mx + lx * offset, my + ly * offset
        text = f"SEE {reference(project, view_id)}"
        parts.append(
            f'<text class="matchline-{side}" x="{x:.3f}" y="{y:.3f}" font-size="{TEXT_MM}" '
            f'text-anchor="middle" transform="rotate({angle:.2f} {x:.3f} {y:.3f})">'
            f"{html.escape(text)}</text>"
        )
    parts.append(
        f'<text class="matchline-title" x="{mx:.3f}" y="{my - 1:.3f}" font-size="{TEXT_MM}" '
        f'text-anchor="middle" font-weight="bold" paint-order="stroke" stroke="white" '
        f'stroke-width=".8" transform="rotate({angle:.2f} {mx:.3f} {my:.3f})">MATCH LINE</text>'
    )
    return "".join(parts) + "</g>"
