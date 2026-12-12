"""Revit's Detail Groups (Annotate › Detail › Detail Group; Modify › Create Group): a view's
detailing (detail lines, filled and masking regions, detail components, repeating details and
text) made one group, placed again in that view or another seen the same way, and kept alike.

Each member carries its membership (models.GroupMembership), as a model group's members do:
its group's id and name, and its instance's id, origin and rotation, the origin in its view's
own frame (x right, y up, model mm: tetragon.detailing.view_frame), so a group placed in a
section or elevation moves across it as it is seen. A group's definition is any one of its
instances: edit an instance's members, then sync the group from it (Revit's Finish Edit
Group), and every other instance is rebuilt from it at its own placement, in its own view.

Annotations that name elements (tags, keynotes, associative dimensions) aren't grouped: their
copies would name the same elements.

Standard library only; project and drawing records are plain dicts."""

from __future__ import annotations

import math
import re

from tetragon.detailing import depth_of, view_frame

GROUPABLE = ("detail_line", "filled_region", "masking_region", "detail_component",
             "repeating_detail", "note")  # fmt: skip
PREFIX = "detail_group_"


def _drawing(project, drawing_id):
    for drawing in project.get("drawings", []):
        if drawing["id"] == drawing_id:
            return drawing
    raise ValueError(f"There is no view {drawing_id}")


def _seen(drawing):
    """How a view is seen: annotations move between views seen alike."""
    if drawing.get("axis", "z") == "z":  # plans and site plans
        return ("z", 1, 0.0)
    return (drawing.get("axis"), drawing.get("direction", 1), drawing.get("angle_deg") or 0.0)


def groups(project):
    """The project's detail groups: {group id: {"name", "instances": {instance id: {"drawing",
    "origin", "rotation_deg", "ids"}}}}, in the order their first members come."""
    found = {}
    for drawing in project.get("drawings", []):
        for annotation in drawing.get("annotations", []):
            g = annotation.get("group")
            if not g:
                continue
            group = found.setdefault(g["id"], {"name": g["name"], "instances": {}})
            instance = group["instances"].setdefault(
                g["instance"],
                {"drawing": drawing["id"], "origin": tuple(g["origin"]),
                 "rotation_deg": g.get("rotation_deg", 0.0), "ids": []},
            )  # fmt: skip
            instance["ids"].append(annotation["id"])
    return found


def instance_of(project, instance_id):
    """(group id, instance) of an instance id, or ValueError."""
    for group_id, group in groups(project).items():
        if instance_id in group["instances"]:
            return group_id, group["instances"][instance_id]
    raise ValueError(f"There is no detail group instance {instance_id}")


def _points(annotation):
    return [*annotation.get("points", []), *annotation.get("leader", [])]


def _with(project, drawing_id, change):
    """The project with `change(annotations)` -> annotations applied to one view."""
    drawings = [
        {**d, "annotations": change(list(d.get("annotations", [])))} if d["id"] == drawing_id
        else d
        for d in project.get("drawings", [])
    ]  # fmt: skip
    return {**project, "drawings": drawings}


def grouped(project, drawing_id, ids, name, origin=None):
    """Revit's Create Group on a view's detailing: the annotations `ids` of view `drawing_id`
    made one detail group named `name`, its first instance placed at `origin` (in the view's
    frame; by default the middle of their extent). Returns (the project, the membership)."""
    name = str(name or "").strip()
    if not name or len(name) > 80:
        raise ValueError("A detail group needs a name of at most 80 characters")
    drawing = _drawing(project, drawing_id)
    by_id = {a["id"]: a for a in drawing.get("annotations", [])}
    ids = list(dict.fromkeys(ids or []))
    if not ids:
        raise ValueError("Select the detailing to group")
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise ValueError(f"{drawing_id} has no annotations {', '.join(missing)}")
    for i in ids:
        a = by_id[i]
        if a["kind"] not in GROUPABLE:
            raise ValueError(f"{i} is a {a['kind']}: a detail group holds detail lines, "
                             "regions, detail components, repeating details and text")  # fmt: skip
        if a.get("element_id") or a.get("host_wall_id") or a.get("references"):
            raise ValueError(f"{i} names an element: its copies would name it too")
        if a.get("space", "model") != "model":
            raise ValueError(f"{i} is placed on paper: a detail group's detailing is in the view")
        if a.get("group"):
            raise ValueError(f"{i} already belongs to a detail group: ungroup it first")
    existing = groups(project)
    if any(g["name"] == name for g in existing.values()):
        raise ValueError(f"There is already a detail group named {name}")
    to2d, _ = view_frame(drawing)
    if origin is None:
        seen = [to2d(p) for i in ids for p in _points(by_id[i])]
        xs, ys = [p[0] for p in seen], [p[1] for p in seen]
        origin = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    if not all(math.isfinite(float(v)) for v in origin[:2]):
        raise ValueError("A detail group's origin is a finite point")
    n = 1
    while f"{PREFIX}{n}" in existing:
        n += 1
    group_id = f"{PREFIX}{n}"
    membership = {"id": group_id, "name": name, "instance": f"{group_id}_1",
                  "origin": [round(float(origin[0]), 3), round(float(origin[1]), 3)],
                  "rotation_deg": 0.0}  # fmt: skip
    chosen = set(ids)
    project = _with(project, drawing_id, lambda notes: [
        {**a, "group": dict(membership)} if a["id"] in chosen else a for a in notes])  # fmt: skip
    return project, membership


def _new_id(taken, old):
    stem = re.sub(r"_\d+$", "", old)
    n = 2
    while f"{stem}_{n}" in taken:
        n += 1
    taken.add(f"{stem}_{n}")
    return f"{stem}_{n}"


def _copies(project, source, target_drawing, at, rotation_deg, membership):
    """Copies of the instance `source`'s members (new ids, unique in the target view) moved
    from its placement in its view to `at`, turned to `rotation_deg`, in `target_drawing`."""
    view = _drawing(project, source["drawing"])
    target = _drawing(project, target_drawing)
    if _seen(view) != _seen(target):
        raise ValueError(f"{target_drawing} isn't seen as {source['drawing']} is: a detail "
                         "group goes in plans, or in views looking the same way")  # fmt: skip
    to2d, _ = view_frame(view)
    _, to3d = view_frame(target)
    (ox, oy), (ax, ay) = source["origin"], at
    turn = (float(rotation_deg) - source["rotation_deg"] + 180) % 360 - 180
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))

    def moved(point):
        x, y = to2d(point)[0] - ox, to2d(point)[1] - oy
        q = (ax + x * c - y * s, ay + x * s + y * c)
        return [round(v, 3) for v in to3d(q, depth_of(view, point))]

    taken = {a["id"] for a in target.get("annotations", [])}
    by_id = {a["id"]: a for a in view.get("annotations", [])}
    made = []
    for i in source["ids"]:
        a = by_id[i]
        copy = {**a, "id": _new_id(taken, i), "points": [moved(p) for p in a["points"]],
                "group": dict(membership)}  # fmt: skip
        if a.get("leader"):
            copy["leader"] = [moved(p) for p in a["leader"]]
        if turn:
            copy["rotation_deg"] = round((a.get("rotation_deg", 0.0) + turn + 180) % 360 - 180, 6)
        made.append(copy)
    return made


def placed(project, group_id, drawing_id, at, rotation_deg=0.0, source=None):
    """Revit's Place Detail Group: a new instance of `group_id` in view `drawing_id` at `at`
    (its frame) turned by `rotation_deg`, copied from its instance `source` (its first by
    default). Returns (the project, the new instance's id)."""
    found = groups(project)
    if group_id not in found:
        raise ValueError(f"There is no detail group {group_id}")
    group = found[group_id]
    source = source or next(iter(group["instances"]))
    if source not in group["instances"]:
        raise ValueError(f"{source} is not an instance of {group_id}")
    if not all(math.isfinite(float(v)) for v in (*at[:2], rotation_deg)):
        raise ValueError("A detail group is placed at a finite point and angle")
    n = 1
    while f"{group_id}_{n}" in group["instances"]:
        n += 1
    instance_id = f"{group_id}_{n}"
    rotation = round((float(rotation_deg) + 180) % 360 - 180, 6)
    membership = {"id": group_id, "name": group["name"], "instance": instance_id,
                  "origin": [round(float(at[0]), 3), round(float(at[1]), 3)],
                  "rotation_deg": rotation}  # fmt: skip
    made = _copies(project, group["instances"][source], drawing_id, (float(at[0]), float(at[1])),
                   rotation, membership)  # fmt: skip
    return _with(project, drawing_id, lambda notes: [*notes, *made]), instance_id


def synced(project, instance_id):
    """Revit's Finish Edit Group: every other instance of the group rebuilt from
    `instance_id`'s members as they are now, at its own placement in its own view. Returns
    (the project, the instances rebuilt)."""
    group_id, source = instance_of(project, instance_id)
    group = groups(project)[group_id]
    rebuilt = []
    for other_id, other in group["instances"].items():
        if other_id == instance_id:
            continue
        gone = set(other["ids"])
        project = _with(project, other["drawing"],
                        lambda notes, gone=gone: [a for a in notes if a["id"] not in gone])  # fmt: skip
        membership = {"id": group_id, "name": group["name"], "instance": other_id,
                      "origin": list(other["origin"]), "rotation_deg": other["rotation_deg"]}  # fmt: skip
        made = _copies(project, source, other["drawing"], other["origin"],
                       other["rotation_deg"], membership)  # fmt: skip
        project = _with(project, other["drawing"], lambda notes, made=made: [*notes, *made])
        rebuilt.append(other_id)
    return project, rebuilt


def ungrouped(project, instance_id):
    """Revit's Ungroup: an instance's members as plain annotations, out of the group. Returns
    (the project, their ids)."""
    _, instance = instance_of(project, instance_id)
    ids = set(instance["ids"])
    project = _with(project, instance["drawing"], lambda notes: [
        {k: v for k, v in a.items() if k != "group"} if a["id"] in ids else a for a in notes])  # fmt: skip
    return project, sorted(ids)


def summary(project):
    """The detail groups as a tool reports them: [{"id", "name", "instances": [{"id",
    "drawing", "origin", "rotation_deg", "members"}]}]."""
    return [
        {"id": group_id, "name": group["name"], "instances": [
            {"id": i, "drawing": inst["drawing"], "origin": list(inst["origin"]),
             "rotation_deg": inst["rotation_deg"], "members": len(inst["ids"])}
            for i, inst in group["instances"].items()
        ]}
        for group_id, group in groups(project).items()
    ]  # fmt: skip
