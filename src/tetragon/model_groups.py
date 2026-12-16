"""Revit's Model Groups: a set of elements made one group, placed again as instances, and kept
alike. Each member carries its membership (models.GroupMembership): its group's id and name, and
its instance's id, origin and rotation. A group's definition is any one of its instances: edit
an instance's members, then sync the group from it (Revit's Finish Edit Group), and every other
instance is rebuilt from it at its own placement.

Standard library only; element records are plain dicts, as tetragon.placing's.
"""

from __future__ import annotations

import math
import re

HOSTED = ("window", "door", "dormer")
POINT_KEYS = ("start", "end", "position", "origin", "outline", "path", "points", "centre")


def _points(value):
    """Plan points in a record's value: a point ([x, y] or [x, y, z]) or a list of them."""
    if isinstance(value, (list, tuple)) and value:
        if all(isinstance(v, (int, float)) for v in value) and len(value) in (2, 3):
            return [(float(value[0]), float(value[1]))]
        return [p for v in value for p in _points(v)]
    return []


def plan_points(record):
    """The plan points a record is placed by (its ends, position, outline or path)."""
    found = [p for key in POINT_KEYS for p in _points(record.get(key))]
    for run in record.get("runs", []) or []:
        found += _points(run.get("start")) + _points(run.get("end"))
    return found


def groups(elements):
    """The project's model groups: {group id: {"name", "instances": {instance id: {"origin",
    "rotation_deg", "ids"}}}}, instances in the order their first members come."""
    found = {}
    for element in elements:
        g = element.get("group")
        if not g:
            continue
        group = found.setdefault(g["id"], {"name": g["name"], "instances": {}})
        instance = group["instances"].setdefault(
            g["instance"],
            {"origin": tuple(g["origin"]), "rotation_deg": g.get("rotation_deg", 0.0), "ids": []},
        )
        instance["ids"].append(element["id"])
    return found


def instance_ids(elements, element_id):
    """The ids of the group instance an element is a member of (itself first), or [] when it
    is in none."""
    by_id = {e["id"]: e for e in elements}
    g = (by_id.get(element_id) or {}).get("group")
    if not g:
        return []
    return [element_id] + [e["id"] for e in elements if e["id"] != element_id and e.get("group")
                           and e["group"]["id"] == g["id"]
                           and e["group"]["instance"] == g["instance"]]  # fmt: skip


def with_groups(elements, ids, members=()):
    """Revit's selection of a model group: each selected member brings its whole instance with
    it, as a click on a group selects the group, except the `members` picked on their own (Tab
    to a member). In order, once each."""
    out = []
    for id in ids:
        for i in [id] if id in members else (instance_ids(elements, id) or [id]):
            if i not in out:
                out.append(i)
    return out


def instance_of(elements, instance_id):
    """(group id, instance) of an instance id, or ValueError."""
    for group_id, group in groups(elements).items():
        if instance_id in group["instances"]:
            return group_id, group["instances"][instance_id]
    raise ValueError(f"There is no group instance {instance_id}")


def _next(taken, prefix):
    n = 1
    while f"{prefix}{n}" in taken:
        n += 1
    return f"{prefix}{n}"


def grouped(elements, ids, name, origin=None):
    """Revit's Create Group: the records of `ids` (with the doors, windows and dormers their
    walls and roofs host) made one model group named `name`, its first instance placed at
    `origin` (by default the middle of their plan extent). Returns the changed records."""
    name = str(name or "").strip()
    if not name:
        raise ValueError("A group needs a name")
    if len(name) > 80:
        raise ValueError("A group's name is at most 80 characters")
    by_id = {e["id"]: e for e in elements}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise ValueError(f"No elements {', '.join(missing)}")
    chosen = set(ids)
    chosen |= {e["id"] for e in elements if e["kind"] in HOSTED and e.get("host") in chosen}
    if not chosen:
        raise ValueError("Select the elements to group")
    already = sorted(i for i in chosen if by_id[i].get("group"))
    if already:
        raise ValueError(f"{', '.join(already)} already belong to a group: ungroup them first")
    existing = groups(elements)
    if any(g["name"] == name for g in existing.values()):
        raise ValueError(f"There is already a group named {name}")
    members = [e for e in elements if e["id"] in chosen]
    if origin is None:
        points = [p for e in members for p in plan_points(e)]
        if not points:
            raise ValueError("These elements have no plan position to group them by")
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        origin = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    group_id = _next(set(existing) | set(by_id), "group_")
    membership = {"id": group_id, "name": name, "instance": f"{group_id}_1",
                  "origin": [round(float(origin[0]), 3), round(float(origin[1]), 3)],
                  "rotation_deg": 0.0}  # fmt: skip
    return [{**e, "group": dict(membership)} for e in members]


def _instance_ids(group_id, group):
    taken = set(group["instances"])
    n = 1
    while f"{group_id}_{n}" in taken:
        n += 1
    return f"{group_id}_{n}"


def _copies(elements, source, target, membership):
    """Copies of the instance `source`'s members (new ids) moved from its placement to
    `target` ((x, y), degrees), each tagged with `membership`."""
    from tetragon.placing import copied, rotated_all

    (ox, oy), turn = source["origin"], source["rotation_deg"]
    (tx, ty), to = target
    copies = copied(elements, source["ids"], tx - ox, ty - oy)
    degrees = (to - turn + 180) % 360 - 180
    if abs(degrees) > 1e-9:
        copies = rotated_all([*elements, *copies], [c["id"] for c in copies], (tx, ty), degrees)
    return [{**c, "group": dict(membership)} for c in copies]


def placed(elements, group_id, at, rotation_deg=0.0, source=None):
    """Revit's Place Model Group: a new instance of `group_id` at `at` (plan, model mm) turned
    by `rotation_deg`, copied from its instance `source` (by default its first). Returns the
    new records (new ids)."""
    found = groups(elements)
    if group_id not in found:
        raise ValueError(f"There is no group {group_id}")
    group = found[group_id]
    source = source or next(iter(group["instances"]))
    if source not in group["instances"]:
        raise ValueError(f"{source} is not an instance of {group_id}")
    if not all(math.isfinite(float(v)) for v in (*at[:2], rotation_deg)):
        raise ValueError("A group is placed at a finite point and angle")
    rotation = (float(rotation_deg) + 180) % 360 - 180
    instance_id = _instance_ids(group_id, group)
    membership = {"id": group_id, "name": group["name"], "instance": instance_id,
                  "origin": [round(float(at[0]), 3), round(float(at[1]), 3)],
                  "rotation_deg": round(rotation, 6)}  # fmt: skip
    return _copies(
        elements, group["instances"][source], ((float(at[0]), float(at[1])), rotation), membership
    )


def _kept_ids(copies, old):
    """`copies` (new ids) given the ids of the `old` members they replace, as Revit keeps a
    group's members through Finish Edit Group: each copy takes the old member of its kind
    nearest it in plan (an unchanged member lies where its old one did), one each. Their
    hosts, trims and caps follow. Returns (the copies, the old ids no copy took)."""

    def centre(record):
        points = plan_points(record)
        if not points:
            return None
        return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))

    pairs = []
    for c in copies:
        for o in old:
            a, b = centre(c), centre(o)
            if c["kind"] == o["kind"] and a is not None and b is not None:
                pairs.append((math.dist(a, b), c["id"], o["id"]))
    renamed, taken = {}, set()
    for _, new, was in sorted(pairs):
        if new not in renamed and was not in taken:
            renamed[new] = was
            taken.add(was)
    # Hosted members (doors, windows, dormers) by their host's match, nearest along it.
    hosted = []
    for c in copies:
        if c["id"] in renamed or c.get("host") not in renamed:
            continue
        for o in old:
            if o["kind"] == c["kind"] and o.get("host") == renamed[c["host"]]:
                gap = abs(float(c.get("offset_mm") or 0) - float(o.get("offset_mm") or 0))
                hosted.append((gap, c["id"], o["id"]))
    for _, new, was in sorted(hosted):
        if new not in renamed and was not in taken:
            renamed[new] = was
            taken.add(was)
    out = []
    for c in copies:
        record = {**c, "id": renamed.get(c["id"], c["id"])}
        if record.get("host") in renamed:
            record["host"] = renamed[record["host"]]
        for key in ("trim_by", "cap_by", "base_by"):
            if key in record:
                record[key] = [renamed.get(i, i) for i in record[key]]
        out.append(record)
    return out, [o["id"] for o in old if o["id"] not in taken]


def synced(elements, instance_id):
    """Revit's Finish Edit Group: every other instance of the group rebuilt from `instance_id`'s
    members as they are now, at its own placement. Returns (records, ids to remove): each
    other instance's members rebuilt keep their ids, matched to the copies by kind and place
    (_kept_ids); a member added to the source comes with a new id, one taken away goes."""
    group_id, source = instance_of(elements, instance_id)
    group = groups(elements)[group_id]
    remove, made = [], []
    for other_id, other in group["instances"].items():
        if other_id == instance_id:
            continue
        remove += other["ids"]
        membership = {"id": group_id, "name": group["name"], "instance": other_id,
                      "origin": list(other["origin"]), "rotation_deg": other["rotation_deg"]}  # fmt: skip
        # New ids past every id the project has now, the old members' too: none is reused
        # until _kept_ids gives each copy the old member's it replaces.
        kept = [*elements, *made]
        copies = _copies(kept, source, (other["origin"], other["rotation_deg"]), membership)
        by_id = {e["id"]: e for e in elements}
        copies, _ = _kept_ids(copies, [by_id[i] for i in other["ids"]])
        made += copies
        remove = [i for i in remove if i not in {c["id"] for c in copies}]
    return made, remove


def ungrouped(elements, instance_id):
    """Revit's Ungroup: an instance's members as plain elements, out of the group."""
    _, instance = instance_of(elements, instance_id)
    ids = set(instance["ids"])
    return [{k: v for k, v in e.items() if k != "group"} for e in elements if e["id"] in ids]


def summary(elements):
    """The groups as a tool reports them: [{"id", "name", "instances": [{"id", "origin",
    "rotation_deg", "members"}]}]."""
    return [
        {"id": group_id, "name": group["name"], "instances": [
            {"id": i, "origin": list(inst["origin"]), "rotation_deg": inst["rotation_deg"],
             "members": len(inst["ids"])}
            for i, inst in group["instances"].items()
        ]}
        for group_id, group in sorted(groups(elements).items(), key=lambda kv: _order(kv[0]))
    ]  # fmt: skip


def _order(group_id):
    match = re.search(r"(\d+)$", group_id)
    return (int(match.group(1)) if match else 0, group_id)
