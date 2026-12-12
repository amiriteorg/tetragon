"""Revit's associative dimensions: a dimension point may name what it measures to (an element
and an anchor on it, models.DimensionReference), and is then drawn where that element is now,
not where it stood when the dimension was placed. The dimension keeps its line: each
referenced point slides along it to the foot of its reference, so moving a wall or widening a
window moves its witness lines and the measured value with it. A reference that no longer
resolves (its element removed) keeps its stored point.
"""

from __future__ import annotations

import copy
import math

ANCHORS = ("start", "end", "centre", "exterior_face", "interior_face", "left", "right")


def _foot(p, a, b):
    """The point of the line through a and b closest to p (plan)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 < 1e-9:
        return a
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2
    return (a[0] + t * dx, a[1] + t * dy)


def _wall_line(wall, side):
    """A wall's centre line (side 0) or a face (+1 its interior, the left of start to end;
    -1 its exterior, Tetragon's local -y), as two plan points."""
    (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
    length = math.hypot(bx - ax, by - ay) or 1.0
    nx, ny = -(by - ay) / length, (bx - ax) / length
    half = side * wall.get("thickness_mm", 0) / 2
    return (ax + nx * half, ay + ny * half), (bx + nx * half, by + ny * half)


def reference_point(elements, reference, near):
    """The plan point a reference names, or None when it no longer resolves. `near` is the
    dimension's stored point: a face or a centre line is a line, and the point on it is the
    one closest to where the dimension measured it."""
    element = elements.get(reference["element_id"])
    if element is None:
        return None
    anchor, kind = reference["anchor"], element["kind"]
    if kind == "wall":
        if anchor == "start":
            return tuple(element["start"][:2])
        if anchor == "end":
            return tuple(element["end"][:2])
        side = {"centre": 0, "interior_face": 1, "exterior_face": -1}.get(anchor)
        if side is None:
            return None
        return _foot(near, *_wall_line(element, side))
    if kind in ("window", "door"):
        host = elements.get(element.get("host"))
        if host is None or anchor not in ("left", "right", "centre"):
            return None
        (ax, ay), (bx, by) = host["start"][:2], host["end"][:2]
        length = math.hypot(bx - ax, by - ay) or 1.0
        ux, uy = (bx - ax) / length, (by - ay) / length
        along = (
            element["offset_mm"]
            + {"left": 0.0, "right": 1.0, "centre": 0.5}[anchor] * element["width_mm"]
        )
        return (ax + ux * along, ay + uy * along)
    if "position" in element and anchor == "centre":  # columns and fixtures
        return tuple(element["position"][:2])
    return None


def resolve(annotation, elements):
    """The annotation with its referenced points moved to their references, and the ids of
    references that didn't resolve. A dimension whose points would no longer run in order
    along its line keeps its stored points."""
    references = annotation.get("references") or []
    if annotation.get("kind") != "dimension" or not references:
        return annotation, []
    points = annotation["points"]
    start, end = points[0], points[-1]
    length = math.hypot(end[0] - start[0], end[1] - start[1])
    if length < 1e-9:
        return annotation, []
    ux, uy = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    moved, missing = [], []
    for point, reference in zip(points, references, strict=False):
        target = reference_point(elements, reference, point[:2]) if reference else None
        if reference and target is None:
            missing.append(reference["element_id"])
        if target is None:
            moved.append(list(point))
            continue
        t = (target[0] - start[0]) * ux + (target[1] - start[1]) * uy
        moved.append([start[0] + ux * t, start[1] + uy * t, *point[2:]])
    moved += [list(p) for p in points[len(moved) :]]
    along = [(p[0] - start[0]) * ux + (p[1] - start[1]) * uy for p in moved]
    if any(b - a < 1 for a, b in zip(along, along[1:], strict=False)):
        return annotation, missing
    out = dict(annotation)
    out["points"] = moved
    return out, missing


def anchor(elements, element):
    """Where an element's tag stands before its offset: an opening's middle on its host's
    centre line, a wall's middle, a column's or fixture's centre, a slab's or roof's centroid."""
    kind = element["kind"]
    if kind in ("window", "door"):
        host = elements.get(element.get("host"))
        if host is None:
            return None
        return reference_point(elements, {"element_id": element["id"], "anchor": "centre"}, (0, 0))
    if kind == "wall":
        (ax, ay), (bx, by) = element["start"][:2], element["end"][:2]
        return ((ax + bx) / 2, (ay + by) / 2)
    if "position" in element:
        return tuple(element["position"][:2])
    ring = element.get("outline") or element.get("footprint")
    if ring:
        return (sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring))
    return None


def default_offset(elements, element):
    """Where a tag stands from its anchor unless placed elsewhere, so it doesn't print on its
    wall: a window 400 outside its host's exterior face (Tetragon's local -y), a door 400
    past the other face; anything else at its anchor."""
    host = elements.get(element.get("host"))
    if element["kind"] not in ("window", "door") or host is None or host["kind"] != "wall":
        return (0.0, 0.0)
    (ax, ay), (bx, by) = host["start"][:2], host["end"][:2]
    length = math.dist((ax, ay), (bx, by)) or 1.0
    out = (host["thickness_mm"] / 2 + 400) * (1 if element["kind"] == "window" else -1)
    return (round((by - ay) / length * out, 1), round(-(bx - ax) / length * out, 1))


def tag_text(element, label, marks):
    """A tag's text as the element is now: its mark (an opening's W01; another element's name,
    else its id), its name, or an opening's width × height."""
    if label == "width_height" and "width_mm" in element and "height_mm" in element:
        return f"{element['width_mm']:.0f} × {element['height_mm']:.0f}"
    if label == "name":
        return element.get("name") or element["id"]
    return marks.get(element["id"]) or element.get("name") or element["id"]


def resolve_tag(annotation, elements, marks):
    """A tag as the note it draws as, at its element now with the element's text now; None for
    a tag whose element is gone (Revit deletes a tag with its host)."""
    element = elements.get(annotation.get("element_id"))
    if element is None:
        return None
    at = anchor(elements, element)
    if at is None:
        return None
    ox, oy = annotation.get("offset_mm") or (0, 0)
    z = annotation["points"][0][2] if len(annotation["points"][0]) > 2 else 0
    note = {k: v for k, v in annotation.items() if k not in ("element_id", "tag_label")}
    note.update(kind="note", points=[[at[0] + ox, at[1] + oy, z]], offset_mm=(0, 0),
                align="center",  # a tag's text is centred on its point, as Revit's
                text=tag_text(element, annotation.get("tag_label") or "mark", marks))  # fmt: skip
    return note


def resolve_drawing(drawing, project):
    """A copy of the drawing with every associative dimension drawn where its references are,
    and every tag drawn as a note at its element with the element's text; a tag of an element
    the view hides (tetragon.view_graphics) is left out, as Revit hides it with its host."""
    if not drawing or not any(
        a.get("references") or a.get("kind") in ("tag", "keynote") or a.get("keynote_legend")
        for a in drawing.get("annotations", [])
    ):
        return drawing
    from tetragon import keynotes
    from tetragon.live import opening_marks
    from tetragon.view_graphics import live_ids

    elements = {e["id"]: e for e in project.get("elements", [])}
    marks = opening_marks({"elements": project.get("elements", [])})
    hidden, _ = live_ids(drawing, project)
    annotations = []
    table = keynotes.texts(project)
    for a in drawing["annotations"]:
        if a.get("kind") in ("tag", "keynote"):
            if a.get("element_id") in hidden:
                continue
            if a["kind"] == "tag":
                note = resolve_tag(a, elements, marks)
            else:  # Revit's Keynote: a boxed key (or its text) with its leader
                note = keynotes.resolve(a, elements, table)
            if note is not None:
                annotations.append(note)
        elif a.get("keynote_legend"):  # its rows the view's keynotes, as they are now
            rows = keynotes.entries_for(drawing, elements, table)
            if rows:
                annotations.append({**a, "entries": rows})
        else:
            annotations.append(resolve(a, elements)[0])
    out = copy.copy(drawing)
    out["annotations"] = annotations
    return out


TAGGABLE = ("window", "door", "wall", "column", "fixture", "stair", "slab", "roof", "ceiling")


def tag_all(project, drawing, kinds, label="mark", offset_mm=None):
    """Revit's Tag All Not Tagged: a tag for every element of these kinds on a plan's storey
    that the plan doesn't tag yet. Tags stand at plan points, so only plans take them."""
    if drawing.get("kind") != "plan":
        raise ValueError("Tags go on plans")
    unknown = set(kinds) - set(TAGGABLE)
    if unknown:
        raise ValueError(f"Can't tag {sorted(unknown)}; taggable kinds: {list(TAGGABLE)}")
    tagged = {a.get("element_id") for a in drawing.get("annotations", []) if a.get("kind") == "tag"}
    taken = {a["id"] for a in drawing.get("annotations", [])}
    levels = sorted(project.get("storeys", []), key=lambda s: s["elevation_mm"])
    below = [s for s in levels if s["elevation_mm"] <= drawing.get("position_mm", 0)]
    storey = below[-1]["id"] if below else None
    elements = {e["id"]: e for e in project["elements"]}
    out = []
    for element in project["elements"]:
        if element["kind"] not in kinds or element["id"] in tagged:
            continue
        if storey is not None and element.get("storey") != storey:
            continue
        at = anchor(elements, element)
        if at is None:
            continue
        id = f"tag_{element['id']}"[:64]
        n = 2
        while id in taken:
            id = f"tag{n}_{element['id']}"[:64]
            n += 1
        taken.add(id)
        out.append({"id": id, "kind": "tag", "space": "model", "element_id": element["id"],
                    "tag_label": label,
                    "offset_mm": list(offset_mm or default_offset(elements, element)),
                    "points": [[at[0], at[1], 0]]})  # fmt: skip
    return out
