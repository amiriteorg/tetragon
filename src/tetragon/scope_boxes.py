"""Revit's Scope Boxes and Dependent Views.

A scope box (models.ScopeBox) is a named box in the model; a view on it (Drawing.scope_box) is
cropped to it: a plan to its plan extent, a section or elevation to its extent across the view
and its height. Change the box and every view on it is cropped again.

A dependent view (Drawing.dependent_of) shows its parent view: the parent's scale, graphics,
detail and annotations, as Revit's dependents do, with its own name, sheet and crop (a part
of the parent, often on a scope box). Change the parent and its dependents follow; delete it
and they go with it.

Standard library only; records are plain dicts, as tetragon.placing's.
"""

from __future__ import annotations

# What a dependent view keeps of its own; the rest is its parent's.
OWN = (
    "id", "title", "sheet_number", "revision_label", "revisions", "issue_date", "drawn_by",
    "checked_by", "status", "crop_view", "crop_region_mm", "crop_region_visible", "scope_box",
    "dependent_of", "callout_of",
)  # fmt: skip


def box_crop(drawing, box):
    """The crop region (low, low, high, high) a scope box gives a view, along the view's crop
    axes (tetragon.view_tools.crop_axes); refused for a turned or 3D view."""
    from tetragon.view_tools import crop_axes

    if drawing["kind"] == "axonometric":
        raise ValueError("A 3D view takes a section box, not a scope box")
    if drawing.get("angle_deg"):
        raise ValueError("A scope box crops views square to the model, not turned ones")
    low = (*box["min_mm"], box.get("bottom_mm", -1000))
    high = (*box["max_mm"], box.get("top_mm", 30000))
    a, b = crop_axes(drawing)
    return [round(float(low[a]), 1), round(float(low[b]), 1), round(float(high[a]), 1),
            round(float(high[b]), 1)]  # fmt: skip


def cropped_to(drawing, box):
    """The view on the box, cropped to it (Crop View on)."""
    return {**drawing, "scope_box": box["id"], "crop_view": True,
            "crop_region_mm": box_crop(drawing, box)}  # fmt: skip


def _box_id(boxes, name):
    taken = {b["id"] for b in boxes}
    n = 1
    while f"scope_box_{n}" in taken:
        n += 1
    return f"scope_box_{n}"


def box_set(project, box):
    """A scope box added or changed (by its id; a new one without): (the project's boxes, the
    views on it cropped again to it, the box as saved)."""
    from tetragon.models import ScopeBox

    boxes = list(project.get("scope_boxes", []))
    record = dict(box)
    if not record.get("id"):
        record["id"] = _box_id(boxes, record.get("name", ""))
    record = ScopeBox.model_validate(record).model_dump(mode="json")
    if any(b["name"] == record["name"] and b["id"] != record["id"] for b in boxes):
        raise ValueError(f"There is already a scope box named {record['name']}")
    boxes = [record if b["id"] == record["id"] else b for b in boxes]
    if record["id"] not in {b["id"] for b in boxes}:
        boxes.append(record)
    views = [cropped_to(d, record) for d in project.get("drawings", [])
             if d.get("scope_box") == record["id"]]  # fmt: skip
    return boxes, views, record


def box_removed(project, box_id):
    """A scope box deleted: (the boxes left, the views that were on it, off it but cropped
    as they were)."""
    boxes = project.get("scope_boxes", [])
    if box_id not in {b["id"] for b in boxes}:
        raise ValueError(f"There is no scope box {box_id}")
    views = [{k: v for k, v in d.items() if k != "scope_box"}
             for d in project.get("drawings", []) if d.get("scope_box") == box_id]  # fmt: skip
    return [b for b in boxes if b["id"] != box_id], views


def box_assigned(project, view_ids, box_id):
    """Views put on a scope box (cropped to it), or with `box_id` None taken off theirs (their
    crop kept): the changed views."""
    drawings = {d["id"]: d for d in project.get("drawings", [])}
    missing = [i for i in view_ids if i not in drawings]
    if missing:
        raise ValueError(f"No views {', '.join(missing)}")
    if box_id is None:
        return [{k: v for k, v in drawings[i].items() if k != "scope_box"} for i in view_ids]
    box = next((b for b in project.get("scope_boxes", []) if b["id"] == box_id), None)
    if box is None:
        raise ValueError(f"There is no scope box {box_id}")
    return [cropped_to(drawings[i], box) for i in view_ids]


def dependent_duplicated(project, view_id):
    """Revit's Duplicate as Dependent: a dependent of the view, "<name> - Dependent n", on no
    sheet, its crop the parent's (if any) to crop down to its part."""
    from tetragon.placing import drawing_id

    drawings = project.get("drawings", [])
    parent = next((d for d in drawings if d["id"] == view_id), None)
    if parent is None:
        raise ValueError(f"There is no view {view_id}")
    if parent.get("dependent_of"):
        raise ValueError(f"{parent['title']} is a dependent view: duplicate its parent")
    if parent["kind"] == "axonometric":
        raise ValueError("A 3D view has no dependents")
    titles = {d["title"] for d in drawings}
    n = 1
    while f"{parent['title']} - Dependent {n}" in titles:
        n += 1
    copy = {**parent, "id": drawing_id(project, parent["kind"]),
            "title": f"{parent['title']} - Dependent {n}", "dependent_of": parent["id"],
            "sheet_number": "", "revision_label": "", "issue_date": ""}  # fmt: skip
    copy.pop("revisions", None)
    copy.pop("callout_of", None)
    return copy


def dependents_following(drawings, changed, removed=()):
    """The dependents of the views in `changed`, each as its parent is now with its own name,
    sheet and crop (OWN). Dependents changed or removed in the same edit are left as the edit
    has them; a removed parent's dependents go with it (service.merged_batch)."""
    parents = {d["id"]: d for d in changed if not d.get("dependent_of")}
    taken = {d["id"] for d in changed} | set(removed)
    out = []
    for view in drawings:
        parent_id = view.get("dependent_of")
        if parent_id in parents and view["id"] not in taken:
            own = {k: view[k] for k in OWN if k in view}
            shared = {k: v for k, v in parents[parent_id].items() if k not in OWN}
            out.append({**shared, **own})
    return out
