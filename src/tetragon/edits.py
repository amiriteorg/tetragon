"""Editing a project's elements by what changes, as the workbench edits them: named parameters
set on records (Revit's Properties palette), a type switched (the Type Selector), elements
deleted with what they host, and Modify's operations (move, copy, rotate, mirror, array, offset,
split, align, trim to corner, paste aligned to levels).

Pure functions over the JSON form of a project (`Project.model_dump(mode="json")`). Each
returns what an edit saves: records to upsert, ids to remove and the drawings and grids it
changes, for `Tetragon.apply`, which validates them. The engine's own functions
(tetragon.properties, tetragon.placing) do the work, so an agent's edit is the workbench's.
"""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import Field

from tetragon.errors import UnknownIds
from tetragon.models import ID, Model, Point2

# Fields an edit names an element by; never set by a parameter edit.
FIXED = {"id", "kind"}
# Fields whose evidence isn't a measurement: a parameter edit's evidence leaves them out.
UNMEASURED = {"name", "pinned", "group", "design_option", "phase_created", "phase_demolished", "storey",
              "host", "family", "family_revision", "evidence", "parameter_evidence"}  # fmt: skip
HEAD_HEIGHT = "head_height"
# An opening's offset_mm said in a word: the middle of its wall.
CENTRE = ("center", "centre")


def _elements(project, ids, what="element"):
    """The elements of `ids` in project order; UnknownIds for ids the project hasn't got."""
    if not ids:
        raise ValueError(f"Name the {what}s")
    by_id = {e["id"]: e for e in project["elements"]}
    if missing := set(ids) - by_id.keys():
        raise UnknownIds("element", missing, f"Unknown element ids: {', '.join(sorted(missing))}")
    chosen = set(ids)
    return [e for e in project["elements"] if e["id"] in chosen]


def _changed(project, records):
    """The records that differ from the project's, in project order, then new ones."""
    by_id = {e["id"]: e for e in project["elements"]}
    return [r for r in records if by_id.get(r["id"]) != r]


# ---------------------------------------------------------------- parameters and types


def centred_openings(records, elements):
    """The records with "center" as a window's or door's offset_mm worked out: its middle at the
    middle of its wall, which stands among the records or in the project's elements."""
    from tetragon.wall_arcs import length

    walls = {e["id"]: e for e in [*elements, *records] if e.get("kind") == "wall" and e.get("id")}
    out = []
    for record in records:
        if record.get("offset_mm") in CENTRE and record.get("kind") in ("window", "door"):
            wall, width = walls.get(record.get("host")), record.get("width_mm")
            if wall is None or not isinstance(width, (int, float)):
                raise ValueError(
                    f'{record.get("id")}: offset_mm "center" needs a host wall and a width_mm'
                )
            record = {**record, "offset_mm": round((length(wall) - width) / 2, 3)}
        out.append(record)
    return out


def parameters_set(project, ids, values, evidence=None, change_by=None):
    """The records of `ids` with `values` set, as Revit's Properties palette sets each value on
    every selected element (tetragon.properties.edited): "head_height" (Revit's Head Height,
    from the wall's base) moves a window's or door's sill, keeping its height; "phase_created"
    and "phase_demolished" phase what each element hosts too; "storey" takes a wall's doors
    and windows and a roof's dormers to the new level with it. With `evidence`, each value set
    records it as that field's parameter evidence ("head_height"'s as the sill's). `change_by`
    adds to each element's own value instead, after `values`. An opening's offset_mm "center"
    puts it in the middle of its wall. Returns the records that change, hosted ones included."""
    from tetragon.properties import edited

    values, change_by = dict(values or {}), dict(change_by or {})
    if not values and not change_by:
        raise ValueError("Give the values to set: {field: value}")
    if both := sorted(values.keys() & change_by.keys()):
        raise ValueError(f"{', '.join(both)}: set the value or change it by an amount, not both")
    if fixed := sorted(FIXED & {k.split(".")[0] for k in [*values, *change_by]}):
        raise ValueError(f"{', '.join(fixed)} name an element and can't be set; copy it instead")
    chosen = _elements(project, ids)
    current = {e["id"]: e for e in project["elements"]}
    for key, value in values.items():
        every = list(current.values())
        records = edited([current[e["id"]] for e in chosen], key, value, every)
        for record in records:
            current[record["id"]] = record
        if key == "storey":
            for element in every:
                if element.get("host") in {e["id"] for e in chosen}:
                    current[element["id"]] = {**current[element["id"]], "storey": value}
    for key, amount in change_by.items():
        for element in chosen:
            record = current[element["id"]]
            own = record["sill_mm"] + record["height_mm"] if key == HEAD_HEIGHT else record
            for part in key.split(".") if own is record else ():
                own = own.get(part) if isinstance(own, dict) else None
            numbers = (own, amount)
            if any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in numbers):
                raise ValueError(f"{record['id']}: {key} has no number to change by {amount}")
            (current[record["id"]],) = edited([record], key, own + amount)
    if values.get("offset_mm") in CENTRE:
        moved = [current[e["id"]] for e in chosen]
        for record in centred_openings(moved, list(current.values())):
            current[record["id"]] = record
    if evidence is not None:
        named = [k for k in [*values, *change_by] if k not in UNMEASURED]
        fields = ["sill_mm" if k == HEAD_HEIGHT else k for k in named]
        for element in chosen:
            record = current[element["id"]]
            proofs = dict(record.get("parameter_evidence") or {})
            proofs.update({field: evidence for field in fields})
            current[element["id"]] = {**record, "parameter_evidence": proofs}
    return _changed(project, list(current.values()))


def family_type(kind, family_record):
    """A family's type as a record the Type Selector switches to: every type field of the kind
    (tetragon.properties.type_fields), the family's value or the field's default, and the
    family and its revision."""
    from tetragon.library import family_schema
    from tetragon.properties import type_fields

    if family_record["kind"] != kind:
        raise ValueError(
            f"{family_record.get('family')} is a {family_record['kind']} family, not a {kind}'s"
        )
    values = {}
    for spec in type_fields(kind, family_schema(kind)):
        name = spec["name"]
        if name in family_record:
            values[name] = family_record[name]
        elif "default" in spec:
            values[name] = spec["default"]
    return {
        **values,
        "id": "__family_type__",
        "kind": kind,
        "family": family_record.get("family"),
        "family_revision": family_record.get("family_revision"),
    }


def type_switched(project, ids, source_id=None, family_record=None):
    """The records of `ids` switched to another type, as Revit's Type Selector switches them:
    to `source_id`'s (another element of the kind), or to a family's (`family_record`, as
    FamilyLibrary.instantiate gives it). Each keeps its own instance values (placement, level,
    host, joins, mark, phase) and takes the type's values, family and family revision
    (tetragon.properties.switched)."""
    from tetragon.properties import switched

    if (source_id is None) == (family_record is None):
        raise ValueError("Give exactly one of source_id (an element) or family_id")
    chosen = _elements(project, ids)
    elements = list(project["elements"])
    if source_id is not None:
        source = _elements(project, [source_id])[0]
    else:
        source = family_type(chosen[0]["kind"], family_record)
        elements.append(source)
    if others := [e["id"] for e in chosen if e["kind"] != source["kind"]]:
        raise ValueError(
            f"{', '.join(others)}: not {source['kind']}s; a type switch keeps the category"
        )
    return _changed(project, switched(elements, ids, source["id"]))


# ---------------------------------------------------------------- deleting


def group_updated(project, instance_id):
    """Revit's Finish Edit Group as one edit (tetragon.model_groups.synced): the group's other
    instances rebuilt from `instance_id` as it is now, each where it stands, their members
    keeping their ids; a member taken out of the source goes with what it hosted outside the
    group and the annotations on it (deleted). {"elements": records to save, "remove": ids,
    "drawings": changed drawings, "members": the rebuilt ids, "annotations": annotations
    removed, "others": how many other instances the group has}."""
    from tetragon import model_groups

    made, remove = model_groups.synced(project["elements"], instance_id)
    group_id, _ = model_groups.instance_of(project["elements"], instance_id)
    others = len(model_groups.groups(project["elements"])[group_id]["instances"]) - 1
    out = {"elements": made, "remove": [], "drawings": [], "members": [r["id"] for r in made],
           "annotations": [], "others": others}  # fmt: skip
    if remove:
        found = deleted(project, remove)
        gone = set(found["remove"])
        out.update(elements=[*[r for r in found["elements"] if r["id"] not in gone], *made],
                   remove=found["remove"], drawings=found["drawings"],
                   annotations=found["annotations"])  # fmt: skip
    return out


def deleted(project, ids):
    """What deleting `ids` removes and changes, as Revit deletes a wall with what it hosts
    (tetragon.properties.deletion: its doors, windows and dormers, a roof's gutters; trims
    and caps naming them cleared), and with the annotations on it: a party-wall line on a
    deleted wall goes, and a view of selected elements no longer lists the deleted ones.

    {"remove": ids in project order, "hosted": those removed with their host (not asked
    for), "elements": records changed, "drawings": drawings changed, "annotations": [{drawing,
    id}] removed}. A ValueError names a view that would be left with none of its elements."""
    from tetragon.properties import deletion

    _elements(project, ids)
    remove, changed = deletion(project["elements"], ids)
    gone = set(remove)
    drawings, annotations, emptied = [], [], []
    for drawing in project.get("drawings", []):
        record = dict(drawing)
        if drawing.get("element_ids") and gone & set(drawing["element_ids"]):
            kept = [i for i in drawing["element_ids"] if i not in gone]
            if not kept:
                emptied.append(drawing["title"])
            record["element_ids"] = kept
        if gone & set(drawing.get("hidden_elements", [])):  # Hide in View of what's gone
            record["hidden_elements"] = [i for i in drawing["hidden_elements"] if i not in gone]
        kept_annotations = []
        for annotation in drawing.get("annotations", []):
            if annotation.get("host_wall_id") in gone:
                annotations.append({"drawing": drawing["id"], "id": annotation["id"]})
            else:
                kept_annotations.append(annotation)
        record["annotations"] = kept_annotations
        if record != drawing:
            drawings.append(record)
    if emptied:
        raise ValueError(
            f"{'; '.join(emptied)} would show none of its elements: delete the view "
            "(apply_building_changes remove_drawings) or keep one of them"
        )
    asked = set(ids)
    return {
        "remove": remove,
        "hosted": [i for i in remove if i not in asked],
        "elements": changed,
        "drawings": drawings,
        "annotations": annotations,
    }


# ---------------------------------------------------------------- the batch an edit saves


def batch(project, elements=(), remove=(), drawings=(), grids=()):
    """The apply() batch an edit saves, as the workbench's live session saves one: refused
    where it moves, reshapes or deletes a pinned element (Revit's Pin: placing.pin_refusal);
    in a phased project, new elements are New Construction (phasing.placed); the gutters hung
    on a changed roof follow it (placing.gutters_following); the copies of a changed
    multistory stair follow it.

    Returns (batch, notes): notes {"gutters_followed": ids, "downpipes_left": ids of
    followed gutters whose downpipes stay where they were, "stairs_followed": ids of the
    multistory stairs' copies (and their railings') that follow their base
    (placing.stacks_following)}."""
    from tetragon.gutter_runs import connected_downpipes
    from tetragon.phasing import placed
    from tetragon.placing import gutters_following, pin_refusal, stacks_following

    current = project["elements"]
    if why := pin_refusal(current, elements, remove):
        raise ValueError(why)
    elements = placed(project, elements)
    notes = {"gutters_followed": [], "downpipes_left": []}
    roofs = [e for e in elements if e.get("kind") == "roof"]
    if roofs:
        taken = {e["id"] for e in elements} | set(remove)
        followed = [g for g in gutters_following(current, roofs) if g["id"] not in taken]
        by_id = {e["id"]: e for e in current}
        notes["gutters_followed"] = [g["id"] for g in followed]
        notes["downpipes_left"] = [
            g["id"] for g in followed if connected_downpipes(current, by_id[g["id"]])
        ]
        elements = list(elements) + followed
    # Multistory stairs follow their base stair and its railings.
    stacked = stacks_following(current, elements, remove)
    notes["stairs_followed"] = [r["id"] for r in stacked]
    elements = list(elements) + stacked
    out = {}
    if elements:
        out["elements"] = list(elements)
    if remove:
        out["remove_elements"] = list(remove)
    if drawings:
        out["drawings"] = list(drawings)
    if grids:
        out["grids"] = list(grids)
    if not out:
        raise ValueError("Nothing would change")
    return out, notes


# ---------------------------------------------------------------- Modify's operations

Ids = Annotated[list[ID], Field(min_length=1, max_length=10000)]
Line = tuple[Point2, Point2]


class Move(Model):
    """Revit's Move (MV): the elements moved by (dx_mm, dy_mm) in plan. Doors and windows
    slide along their wall (with their wall when it moves too); dormers along their eave. The
    walls joined to a moved wall stretch to stay joined, unless disjoin."""

    op: Literal["move"]
    ids: Ids
    dx_mm: float = Field(0, ge=-1_000_000, le=1_000_000)
    dy_mm: float = Field(0, ge=-1_000_000, le=1_000_000)
    disjoin: bool = False


class Copy(Model):
    """Revit's Copy (CO): copies moved by (dx_mm, dy_mm), with new ids; copied openings go
    into the copy of their wall when it is copied too."""

    op: Literal["copy"]
    ids: Ids
    dx_mm: float = Field(ge=-1_000_000, le=1_000_000)
    dy_mm: float = Field(ge=-1_000_000, le=1_000_000)


class CopyToLevels(Model):
    """Revit's Paste Aligned to Selected Levels: copies of elements of one level in the same
    place on each level of level_ids. A door or window copied without its wall goes into the
    wall standing in its wall's place there; what already stands there is skipped."""

    op: Literal["copy_to_levels"]
    ids: Ids
    level_ids: Annotated[list[ID], Field(min_length=1, max_length=200)]


class Rotate(Model):
    """Revit's Rotate (RO): the elements turned degrees counterclockwise in plan about centre
    (default: the middle of their plan extent). Openings ride their walls."""

    op: Literal["rotate"]
    ids: Ids
    degrees: float = Field(ge=-360, le=360)
    centre: Point2 | None = None


class Mirror(Model):
    """Revit's Mirror - Draw Axis (DM): the elements mirrored about the line axis[0] to
    axis[1]; walls stay outside out, doors change hand. copy keeps the originals (as Revit's
    Copy option, on by default) and gives the mirror images new ids."""

    op: Literal["mirror"]
    ids: Ids
    axis: Line
    make_copy: bool = Field(True, alias="copy")


class Array(Model):
    """Revit's linear Array (AR): number members in all, the selection the first, each the
    next moved by (dx_mm, dy_mm); with last, (dx_mm, dy_mm) runs to the last member and the
    others are spaced between (Move To: Last)."""

    op: Literal["array"]
    ids: Ids
    dx_mm: float = Field(ge=-1_000_000, le=1_000_000)
    dy_mm: float = Field(ge=-1_000_000, le=1_000_000)
    number: int = Field(ge=2, le=200)
    last: bool = False


class OffsetWall(Model):
    """Revit's Offset (OF) on a wall: copied (copy, the default) or moved distance_mm square
    to itself, toward side ("exterior", right of its start to end as Tetragon draws walls;
    "interior", left) or toward the plan point toward. Moved, its joined walls follow and its
    openings go with it; copied, the copy is the wall alone."""

    op: Literal["offset_wall"]
    wall_id: ID
    distance_mm: float = Field(gt=0, le=1_000_000)
    side: Literal["exterior", "interior"] | None = None
    toward: Point2 | None = None
    make_copy: bool = Field(True, alias="copy")


class Split(Model):
    """Revit's Split Element (SL): a wall, sweep, cornice or gutter cut at the point of it
    nearest at; the part from its start keeps its id, the rest is a new element with the
    doors and windows standing in it. With until (Delete Inner Segment), the part between the
    two points goes, with the openings in it."""

    op: Literal["split"]
    element_id: ID
    at: Point2
    until: Point2 | None = None


class Align(Model):
    """Revit's Align (AL): the target's line nearest target_near (a wall face or centre line,
    a door's or window's jamb, a grid) moved onto the reference line, given as two points or
    as reference_id's line nearest reference_near. A wall moves square to itself and its
    joined walls follow; a door or window slides along its wall; a grid moves square to
    itself. prefer picks wall faces or centre lines."""

    op: Literal["align"]
    target_id: ID
    target_near: Point2
    reference_line: Line | None = None
    reference_id: ID | None = None
    reference_near: Point2 | None = None
    prefer: Literal["faces", "centerlines"] = "faces"


class TrimToCorner(Model):
    """Revit's Trim/Extend to Corner (TR): two walls trimmed or extended to where their centre
    lines meet, each keeping its part on the side of its keep point. Their doors and windows
    stay where they are."""

    op: Literal["trim_to_corner"]
    first_id: ID
    first_keep: Point2
    second_id: ID
    second_keep: Point2


class ArrayRadial(Model):
    """Revit's radial Array (AR, Radial): number members in all, the selection the first, each
    the last rotated about centre (default the middle of their plan extent) by degrees; with
    last (Move To: Last, the default) degrees runs to the last member, the others spaced
    between, and a full turn spaces number members round it."""

    op: Literal["array_radial"]
    ids: Ids
    degrees: float = Field(ge=-360, le=360)
    number: int = Field(ge=2, le=200)
    centre: Point2 | None = None
    last: bool = True


class TrimWall(Model):
    id: ID
    keep: Point2


class TrimExtend(Model):
    """Revit's Trim/Extend Single and Multiple Elements (TR): each wall trimmed or extended to
    where its centre line meets the boundary, keeping its part on its keep point's side. The
    boundary is boundary_line, or boundary_id's line nearest boundary_near (a wall face or
    centre line, a door's or window's jamb, a grid), as Align takes its reference."""

    op: Literal["trim_extend"]
    walls: list[TrimWall] = Field(min_length=1, max_length=100)
    boundary_line: Line | None = None
    boundary_id: ID | None = None
    boundary_near: Point2 | None = None
    prefer: Literal["faces", "centerlines"] = "faces"


Operation = Annotated[
    Move
    | Copy
    | CopyToLevels
    | Rotate
    | Mirror
    | Array
    | ArrayRadial
    | OffsetWall
    | Split
    | Align
    | TrimToCorner
    | TrimExtend,
    Field(discriminator="op"),
]


def _wall(project, wall_id):
    wall = _elements(project, [wall_id])[0]
    if wall["kind"] != "wall":
        raise ValueError(f"{wall_id} is a {wall['kind']}, not a wall")
    return wall


def _centre(project, ids):
    """The middle of the plan extent of these elements."""
    from tetragon.query import plan_extent

    by_id = {e["id"]: e for e in project["elements"]}
    boxes = [b for i in ids if (b := plan_extent(by_id[i], by_id)) is not None]
    if not boxes:
        raise ValueError("These elements have no plan extent: give the centre to rotate about")
    return (
        (min(b[0] for b in boxes) + max(b[2] for b in boxes)) / 2,
        (min(b[1] for b in boxes) + max(b[3] for b in boxes)) / 2,
    )


def _line_of(project, element_id, near, prefer):
    """(element, its line nearest `near`) for Align: a wall's face or centre line, a door's or
    window's jamb, or a grid's line (the grid as {"kind": "grid", ...})."""
    from tetragon import placing

    grids = {g["id"]: g for g in project.get("grids", [])}
    if element_id in grids:
        grid = grids[element_id]
        return {"kind": "grid", **grid}, placing.grid_line(grid)
    element = _elements(project, [element_id])[0]
    by_id = {e["id"]: e for e in project["elements"]}
    line = placing.nearest_line(element, near, by_id.get(element.get("host")), prefer)
    if line is None:
        raise ValueError(
            f"Align moves walls, doors, windows and grids, not a {element['kind']} ({element_id})"
        )
    return element, line


def modified(project, operation) -> dict:
    """What one of Modify's operations saves (tetragon.placing does the work, as the
    workbench's tools call it): {"elements": records, "remove": ids, "drawings": records,
    "grids": records, "created": new element ids, "skipped": [{id, level, reason}]}."""
    from tetragon import placing

    op = operation if isinstance(operation, dict) else operation.model_dump()
    elements = project["elements"]
    out = {"elements": [], "remove": [], "drawings": [], "grids": [], "skipped": []}
    kind = op["op"]
    if "ids" in op:
        _elements(project, op["ids"])
    if kind == "move":
        records = placing.moved_all(elements, op["ids"], op["dx_mm"], op["dy_mm"])
        if not op["disjoin"]:
            records = placing.with_joins(elements, records)
    elif kind == "copy":
        records = placing.copied(elements, op["ids"], op["dx_mm"], op["dy_mm"])
    elif kind == "copy_to_levels":
        records, skipped = placing.pasted_to_levels(project, op["ids"], op["level_ids"])
        out["skipped"] = [{"id": i, "level": lv, "reason": why} for i, lv, why in skipped]
    elif kind == "rotate":
        centre = op["centre"] or _centre(project, op["ids"])
        records = placing.rotated_all(elements, op["ids"], centre, op["degrees"])
    elif kind == "mirror":
        a, b = op["axis"]
        records = placing.mirrored_all(elements, op["ids"], a, b, copy=op["make_copy"])
    elif kind == "array":
        records = placing.arrayed(
            elements, op["ids"], op["dx_mm"], op["dy_mm"], op["number"], last=op["last"]
        )
    elif kind == "offset_wall":
        wall = _wall(project, op["wall_id"])
        if (op["side"] is None) == (op["toward"] is None):
            raise ValueError("Give exactly one of side (exterior or interior) or toward")
        toward = op["toward"]
        if toward is None:  # Tetragon's exterior is right of a wall's start to end
            (x0, y0), (x1, y1) = wall["start"], wall["end"]
            length = math.dist((x0, y0), (x1, y1))
            ux, uy = (x1 - x0) / length, (y1 - y0) / length
            sign = 1 if op["side"] == "exterior" else -1
            toward = ((x0 + x1) / 2 + uy * sign, (y0 + y1) / 2 - ux * sign)
        records = placing.offset(
            elements, op["wall_id"], toward, op["distance_mm"], copy=op["make_copy"]
        )
    elif kind == "split":
        _elements(project, [op["element_id"]])
        records, out["remove"], out["drawings"] = placing.split(
            elements, op["element_id"], op["at"], op["until"], project.get("drawings", [])
        )
    elif kind == "align":
        if op["reference_line"] is not None:
            reference = op["reference_line"]
            if op["reference_id"] is not None or op["reference_near"] is not None:
                raise ValueError("Give reference_line or reference_id with reference_near")
        elif op["reference_id"] is not None and op["reference_near"] is not None:
            _, reference = _line_of(project, op["reference_id"], op["reference_near"],
                                    op["prefer"])  # fmt: skip
        else:
            raise ValueError("Give reference_line or reference_id with reference_near")
        target, line = _line_of(project, op["target_id"], op["target_near"], op["prefer"])
        records = placing.aligned(elements, reference, target, line)
        if target["kind"] == "grid":
            out["grids"], records = records, []
    elif kind == "array_radial":
        centre = op["centre"] or _centre(project, op["ids"])
        records = placing.arrayed_radial(elements, op["ids"], centre, op["degrees"],
                                         op["number"], last=op["last"])  # fmt: skip
    elif kind == "trim_extend":
        if op["boundary_line"] is not None:
            if op["boundary_id"] is not None or op["boundary_near"] is not None:
                raise ValueError("Give boundary_line or boundary_id with boundary_near")
            boundary = op["boundary_line"]
        elif op["boundary_id"] is not None and op["boundary_near"] is not None:
            _, boundary = _line_of(project, op["boundary_id"], op["boundary_near"],
                                   op["prefer"])  # fmt: skip
        else:
            raise ValueError("Give boundary_line or boundary_id with boundary_near")
        records, current = [], list(elements)
        for wall in op["walls"]:
            done = placing.extended_to(current, _wall({"elements": current}, wall["id"]),
                                       boundary, wall["keep"])  # fmt: skip
            changed = {r["id"]: r for r in done}
            current = [changed.get(e["id"], e) for e in current]
            records = [r for r in records if r["id"] not in changed] + done
    elif kind == "trim_to_corner":
        first, second = _wall(project, op["first_id"]), _wall(project, op["second_id"])
        records = placing.corner(elements, first, op["first_keep"], second, op["second_keep"])
    else:
        raise ValueError(f"Unknown operation {kind}")
    known = {e["id"] for e in elements}
    out["elements"] = records
    out["created"] = [r["id"] for r in records if r["id"] not in known]
    return out
