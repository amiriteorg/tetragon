"""Revit's Join Geometry, Unjoin Geometry and Switch Join Order beyond walls' own joins: where
two elements meet, the first cuts the second (its `trim_by` names the first), as Revit's first
picked element cuts the second. Walls, floors, roofs, sweeps (cornices and gutters), ceilings,
columns, balconies and stairs take part; doors, windows, dormers, railings and fixtures don't.

Standard library only; element records are plain dicts, as tetragon.placing's.
"""

from __future__ import annotations

JOINABLE = ("wall", "slab", "roof", "sweep", "cornice", "gutter", "ceiling", "column", "balcony",
            "stair", "form")  # fmt: skip


def _pair(elements, first, second):
    by_id = {e["id"]: e for e in elements}
    if first == second:
        raise ValueError("Join two different elements")
    for element_id in (first, second):
        if element_id not in by_id:
            raise ValueError(f"There is no element {element_id}")
        kind = by_id[element_id]["kind"]
        if kind not in JOINABLE:
            raise ValueError(f"{element_id} is a {kind}: Join Geometry takes walls, floors, roofs, "
                             "sweeps, ceilings, columns, balconies and stairs")  # fmt: skip
    return by_id[first], by_id[second]


def _cut_by(record):
    return list(record.get("trim_by", []))


def _with(record, trims):
    out = {k: v for k, v in record.items() if k != "trim_by"}
    if trims or record["kind"] in ("wall", "slab", "roof", "sweep", "cornice", "gutter"):
        out["trim_by"] = trims  # those kinds always write it; the others only when set
    return out


def _reaches(elements, start, goal, skip=None):
    """Whether `start` depends on `goal` through trim_by, cap_by, base_by or hosted elements
    (so adding a cut the other way would close a loop). `skip` optionally ignores one (a, b)
    edge when testing a switch."""
    by_id = {e["id"]: e for e in elements}
    hosted = {}
    for e in elements:
        if e.get("kind") in ("window", "door", "dormer") and e.get("host"):
            hosted.setdefault(e["host"], []).append(e["id"])
    seen, todo = set(), [start]
    while todo:
        current = todo.pop()
        if current == goal:
            return True
        if current in seen:
            continue
        seen.add(current)
        rec = by_id.get(current, {})
        deps = [
            *rec.get("trim_by", []),
            *rec.get("cap_by", []),
            *rec.get("base_by", []),
            *hosted.get(current, []),
        ]
        for nxt in deps:
            if skip is not None and (current, nxt) == skip:
                continue
            todo.append(nxt)
    return False


def joined(elements, first, second):
    """Revit's Join Geometry: `first` cuts `second` where they meet. Returns the changed
    record (none when they're already joined that way)."""
    a, b = _pair(elements, first, second)
    if first in _cut_by(b):
        return []
    if second in _cut_by(a):
        raise ValueError(f"{first} and {second} are joined the other way: Switch Join Order")
    if _reaches(elements, first, second):
        raise ValueError(f"{first} is already cut through others by {second}: joining them "
                         "would make a loop")  # fmt: skip
    return [_with(b, [*_cut_by(b), first])]


def unjoined(elements, first, second):
    """Revit's Unjoin Geometry: neither cuts the other. Returns the changed records."""
    a, b = _pair(elements, first, second)
    out = []
    if second in _cut_by(a):
        out.append(_with(a, [i for i in _cut_by(a) if i != second]))
    if first in _cut_by(b):
        out.append(_with(b, [i for i in _cut_by(b) if i != first]))
    if not out:
        raise ValueError(f"{first} and {second} aren't joined")
    return out


def switched(elements, first, second):
    """Revit's Switch Join Order: whichever of the two cuts the other, the other cuts it now.
    Returns the changed records."""
    a, b = _pair(elements, first, second)
    if second in _cut_by(a):
        cutter, cut = b, a
    elif first in _cut_by(b):
        cutter, cut = a, b
    else:
        raise ValueError(f"{first} and {second} aren't joined: Join Geometry first")
    if _reaches(elements, cut["id"], cutter["id"], skip=(cut["id"], cutter["id"])):
        raise ValueError(
            f"Switching {first} and {second} would make a dependency loop through other joins"
        )
    return [
        _with(cut, [i for i in _cut_by(cut) if i != cutter["id"]]),
        _with(cutter, [*_cut_by(cutter), cut["id"]]),
    ]
