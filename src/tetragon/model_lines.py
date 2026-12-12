"""Revit's Model Lines (Architecture › Model › Model Line): 3D lines in the model, on a level
(models.ModelLine), that views draw in their line style: a floor plan the lines of its level,
a section the lines beyond its cut, an elevation every one; with no thickness, they build,
render and export as nothing.

Standard library only; records are plain dicts, as tetragon.placing's.
"""

from __future__ import annotations

import math


def absolute(project, line):
    """A model line's points in the model (their level's elevation added)."""
    level = next((s["elevation_mm"] for s in project["storeys"] if s["id"] == line["storey"]), 0)
    return [(x, y, level + z) for x, y, z in line["points"]]


def shown(project, drawing):
    """The model lines a view draws, each with its points in the model: a plan's are its
    level's, a section's those lying beyond its cut, an elevation's and a 3D view's all of
    them."""
    from tetragon.detailing import depth_of
    from tetragon.placing import plan_level

    lines = project.get("model_lines", [])
    if not lines:
        return []
    if drawing["kind"] in ("plan", "site", "axonometric"):
        if drawing["kind"] != "plan":
            return [(line, absolute(project, line)) for line in lines]
        level = plan_level(project["storeys"], drawing.get("position_mm", 0))
        return [(line, absolute(project, line)) for line in lines
                if level is not None and line["storey"] == level["id"]]  # fmt: skip
    out = []
    for line in lines:
        points = absolute(project, line)
        if drawing["kind"] == "section":
            sign, cut = drawing.get("direction", 1), drawing.get("position_mm", 0)
            if any((depth_of(drawing, p) - cut) * sign < -1 for p in points):
                continue  # in front of the cut: cut away, as the model there is
        out.append((line, points))
    return out


def svg(project, drawing, paper):
    """A view's model lines on paper, in their line styles, black, as Revit's: `paper` maps a
    model point to paper."""
    from tetragon.detailing import LINE_STYLES

    parts = []
    for line, points in shown(project, drawing):
        _, width, dash, _ = LINE_STYLES[line.get("line_style", "thin")]
        ends = [paper(p) for p in points]
        if all(math.dist(ends[0], e) < 1e-6 for e in ends[1:]):
            continue  # seen end on: a point
        d = " L".join(f"{x:.3f},{y:.3f}" for x, y in ends)
        dashes = f' stroke-dasharray="{dash[0]:g} {dash[1]:g}"' if dash else ""
        parts.append(f'<path class="model-line" data-line="{line["id"]}" d="M{d}" fill="none" '
                     f'stroke="#000000" stroke-width="{width:g}"{dashes}/>')  # fmt: skip
    return parts


def placed(project, storey_id, points, line_style="thin"):
    """A new model line (models.ModelLine) on a level through points (x, y, z above it; plan
    points at the level); refused, with the reason, where it isn't one."""
    from pydantic import ValidationError

    from tetragon.models import ModelLine
    from tetragon.placing import refusal

    if storey_id not in {s["id"] for s in project["storeys"]}:
        raise ValueError(f"There is no level {storey_id}")
    taken = {line["id"] for line in project.get("model_lines", [])}
    n = 1
    while f"model_line_{n}" in taken:
        n += 1
    record = {"id": f"model_line_{n}", "storey": storey_id, "line_style": line_style,
              "points": [[round(float(p[0]), 1), round(float(p[1]), 1),
                          round(float(p[2]) if len(p) > 2 else 0.0, 1)] for p in points]}  # fmt: skip
    try:
        ModelLine.model_validate(record)
    except ValidationError as exc:
        raise ValueError(refusal(exc)) from None
    return record
