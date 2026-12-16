"""Revit's Properties palette and Type Properties for Tetragon elements, and the edits they make.

Standard library only: the FreeCAD workbench imports this module. Fields and their editors come
from `tetragon family-schema`; which fields are an instance's own and which its type's come from
tetragon.element_fields. Elements are complete records (validated dumps), as `tetragon project`
prints them. Every edit here returns new records; the project saves them through `tetragon
apply`, which validates them.
"""

from __future__ import annotations

import copy
import math

from tetragon.element_fields import IDENTITY, INSTANCE_FIELDS, norm
from tetragon.fixture_types import FIXTURE_NAMES
from tetragon.live import CATEGORIES
from tetragon.view_tools import all_instances

GROUPS = (
    "Constraints",
    "Construction",
    "Graphics",
    "Materials and Finishes",
    "Dimensions",
    "Identity Data",
    "Phasing",
    "Other",
)

# Revit's group and name for Tetragon's fields, per kind ("*" for all). Fields without one keep
# their schema label: under Constraints if they place the element, else Other.
NAMES = {
    "*": {
        "name": ("Identity Data", "Mark"),
        "material": ("Materials and Finishes", "Material"),
        "display_color": ("Graphics", "Color"),
        "phase_created": ("Phasing", "Phase Created"),
        "phase_demolished": ("Phasing", "Phase Demolished"),
        "keynote": ("Identity Data", "Keynote"),
    },
    "wall": {
        "start": ("Constraints", "Start Point"),
        "end": ("Constraints", "End Point"),
        "base_mm": ("Constraints", "Base Offset"),
        "height_mm": ("Constraints", "Unconnected Height"),
        "top_storey": ("Constraints", "Top Constraint"),
        "top_offset_mm": ("Constraints", "Top Offset"),
        "cap_by": ("Constraints", "Top is Attached to"),
        "base_by": ("Constraints", "Base is Attached to"),
        "trim_by": ("Constraints", "Cut by"),
        "start_join": ("Constraints", "Start Join"),
        "end_join": ("Constraints", "End Join"),
        "role": ("Construction", "Function"),
        "thickness_mm": ("Construction", "Width"),
        "layers": ("Construction", "Structure"),
        "party_wall": ("Construction", "Party Wall"),
    },
    "window": {
        "offset_mm": ("Constraints", "Offset from Wall Start"),
        "sill_mm": ("Constraints", "Sill Height"),
        "width_mm": ("Dimensions", "Width"),
        "height_mm": ("Dimensions", "Height"),
        "depth_mm": ("Dimensions", "Frame Depth"),
        "frame_mm": ("Dimensions", "Frame Width"),
        "columns": ("Construction", "Columns"),
        "rows": ("Construction", "Rows"),
    },
    "slab": {
        "base_mm": ("Constraints", "Height Offset From Level"),
        "thickness_mm": ("Construction", "Thickness"),
        "outline": ("Constraints", "Boundary"),
    },
    "roof": {
        "eaves_mm": ("Constraints", "Base Offset From Level"),
        "origin": ("Constraints", "Origin"),
        "rotation_deg": ("Constraints", "Rotation"),
        "pitch_deg": ("Construction", "Slope"),
        "overhang_mm": ("Construction", "Overhang"),
        "thickness_mm": ("Construction", "Thickness"),
        "length_mm": ("Dimensions", "Length"),
        "width_mm": ("Dimensions", "Width"),
        # A roof over an outline is Revit's roof by footprint: its boundary, the edges that
        # don't define slope (gables and party walls), and Tetragon's slope breaks.
        "outline": ("Constraints", "Footprint"),
        "gable_edges": ("Constraints", "Edges Not Defining Slope"),
        "profile": ("Construction", "Slope Breaks"),
        "rafter_cut": ("Construction", "Rafter Cut"),
        "fascia_depth_mm": ("Construction", "Fascia Depth"),
    },
    "balcony": {
        "origin": ("Constraints", "Origin"),
        "rotation_deg": ("Constraints", "Rotation"),
        "base_mm": ("Constraints", "Base Offset"),
        "width_mm": ("Dimensions", "Width"),
        "depth_mm": ("Dimensions", "Depth"),
        "railing_height_mm": ("Dimensions", "Railing Height"),
        # A balcony of any shape: its sketched boundary and the edges against walls.
        "outline": ("Constraints", "Boundary"),
        "wall_edges": ("Constraints", "Edges Against Walls"),
    },
    # Revit's architectural column: its type's b and h, its own place and height.
    "column": {
        "position": ("Constraints", "Location"),
        "base_mm": ("Constraints", "Base Offset"),
        "height_mm": ("Constraints", "Unconnected Height"),
        "rotation_deg": ("Constraints", "Rotation"),
        "profile": ("Construction", "Profile"),
        "width_mm": ("Dimensions", "Width"),
        "depth_mm": ("Dimensions", "Depth"),
    },
    # Revit's casework and plumbing fixtures: their type's size, their own place and mounting.
    "fixture": {
        "position": ("Constraints", "Location"),
        "rotation_deg": ("Constraints", "Rotation"),
        "base_mm": ("Constraints", "Elevation from Level"),
        "fixture_type": ("Construction", "Fixture Type"),
        "width_mm": ("Dimensions", "Width"),
        "depth_mm": ("Dimensions", "Depth"),
        "height_mm": ("Dimensions", "Height"),
    },
    # Revit's ceiling: its boundary and height its own, its thickness its type's.
    "ceiling": {
        "outline": ("Constraints", "Boundary"),
        "height_mm": ("Constraints", "Height Offset From Level"),
        "thickness_mm": ("Construction", "Thickness"),
    },
    # Revit's railing: its path its own; its height, top rail and balusters its type's.
    "railing": {
        "path": ("Constraints", "Path"),
        "height_mm": ("Construction", "Railing Height"),
        "top_rail": ("Construction", "Top Rail Type"),
        "top_rail_mm": ("Construction", "Top Rail Size"),
        "baluster_mm": ("Construction", "Baluster Size"),
        "baluster_spacing_mm": ("Construction", "Baluster Spacing"),
    },
    # A dormer stands on its roof's slope: where along which eave, and how far up.
    "dormer": {
        "edge": ("Constraints", "Eave Edge"),
        "offset_mm": ("Constraints", "Offset along Eave"),
        "setback_mm": ("Constraints", "Setback from Eave"),
        "width_mm": ("Dimensions", "Width"),
        "front_height_mm": ("Dimensions", "Front Height"),
        "roof_type": ("Construction", "Roof Type"),
        "pitch_deg": ("Construction", "Slope"),
        "overhang_mm": ("Construction", "Overhang"),
        "roof_thickness_mm": ("Construction", "Roof Thickness"),
        "wall_thickness_mm": ("Construction", "Wall Thickness"),
        "window": ("Construction", "Window"),
        "material": ("Materials and Finishes", "Cladding"),
        "roof_material": ("Materials and Finishes", "Roof Material"),
        "roof_display_color": ("Graphics", "Roof Color"),
    },
}
NAMES["door"] = {**NAMES["window"]}

# Fields Revit shows as an instance's though Tetragon's families count them as the type's: a
# wall's height. Edited in the palette, they become that instance's overrides.
PALETTE_INSTANCE = {"wall": {"height_mm"}}

# Revit's names for the phases (tetragon.phasing): the building as it stands is Existing, the
# work proposed New Construction; a phase filter's names as Revit's default filters.
PHASE_LABELS = {"existing": "Existing", "new": "New Construction", "none": "None"}
PHASE_LABELS_FOR = {"phase_created", "phase_demolished"}
PHASE_FILTER_LABELS = {
    "show_all": "Show All",
    "show_complete": "Show Complete",
    "show_demo_new": "Show Demo + New",
    "show_new": "Show New",
    "show_previous_demo": "Show Previous + Demo",
    "show_previous_new": "Show Previous + New",
    "show_previous_phase": "Show Previous Phase",
    "none": "None",
}


# Values the palette works out; they aren't fields of the record.
HEAD_HEIGHT = "head_height"
LEVEL = "storey"


def name_of(kind, field, spec=None):
    """Revit's (group, name) for a field."""
    named = NAMES.get(kind, {}).get(field) or NAMES["*"].get(field)
    if named:
        return named
    label = (spec or {}).get("label") or field.replace("_mm", "").replace("_", " ").capitalize()
    return ("Constraints" if (spec or {}).get("placement") else "Other", label)


def category(elements):
    """The palette's category line: "Windows (3)", or "Common (5)" for mixed kinds."""
    kinds = {e["kind"] for e in elements}
    label = CATEGORIES[next(iter(kinds))] if len(kinds) == 1 else "Common"
    return f"{label} ({len(elements)})"


def category_choices(elements):
    """Revit's Properties drop-down for a selection of several categories: Common, then each
    category with its count, as (label, kind or None for Common)."""
    counts = {}
    for element in elements:
        counts[element["kind"]] = counts.get(element["kind"], 0) + 1
    choices = [(f"Common ({len(elements)})", None)]
    return choices + [(f"{name} ({counts[k]})", k) for k, name in CATEGORIES.items() if k in counts]


def type_name(element):
    """A type's name, as Revit's Type Selector shows "Family: Type"."""
    if element.get("family"):
        return element["family"]
    kind = element["kind"]
    if kind == "wall":
        return (
            f"{str(element.get('role') or 'wall').title()} - {norm(element['thickness_mm']):g} mm"
        )
    if kind in ("window", "door"):
        size = f"{norm(element['width_mm']):g} x {norm(element['height_mm']):g} mm"
        return f"Opening {size}" if element.get("door_type") == "opening" else size
    if kind == "slab":
        return f"Floor - {norm(element['thickness_mm']):g} mm"
    if kind == "stair":
        return f"Closed timber - {norm(element['width_mm']):g} mm"
    if kind == "dormer":
        return f"{element['roof_type'].title()} - {norm(element['width_mm']):g} mm"
    if kind == "ceiling":  # as Revit's "Compound Ceiling: Plain"
        return f"{element.get('material') or 'Ceiling'} - {norm(element['thickness_mm']):g} mm"
    if kind == "railing":  # as Revit's "Railing: 1100mm"
        return f"Railing - {norm(element['height_mm']):g} mm"
    if kind == "fixture":  # as Revit's "Sink Kitchen-Single: 600 x 500mm"
        label = FIXTURE_NAMES[element["fixture_type"]]
        return f"{label} - {norm(element['width_mm']):g} x {norm(element['depth_mm']):g} mm"
    if kind == "column":  # as Revit's "Rectangular Column: 457 x 610mm"
        if element.get("profile") == "round":
            return f"Round Column - {norm(element['width_mm']):g} mm"
        return (
            f"Rectangular Column - {norm(element['width_mm']):g} x {norm(element['depth_mm']):g} mm"
        )
    return CATEGORIES[kind]


def project_types(elements, kind):
    """The types of a category in the project, as the Type Selector lists them: (name, the id
    of one of its elements, how many), by name."""
    seen, types = set(), []
    members = [e for e in elements if e["kind"] == kind]
    for element in members:
        if element["id"] in seen:
            continue
        ids = all_instances(members, [element["id"]])
        seen.update(ids)
        types.append((type_name(element), element["id"], len(ids)))
    return sorted(types)


def _value(elements, key):
    values = [e.get(key) for e in elements]
    first = values[0]
    return (first, False) if all(norm(v) == norm(first) for v in values) else (None, True)


def palette(elements, schemas, levels, metrics=None):
    """The Properties palette for these elements: [(group, [row])], groups in Revit's order.

    A row is {"key", "label", "value", "mixed", "spec", "editable"}. `schemas` are `family-
    schema` results by kind; `levels` the project's storeys; `metrics` per element id the
    model's {"length_mm", "volume_m3"}. Mixed kinds show only what they share, as in Revit.
    """
    kinds = {e["kind"] for e in elements}
    kind = next(iter(kinds)) if len(kinds) == 1 else None
    groups = {group: [] for group in GROUPS}

    def add(group, key, label, value, mixed, spec, editable):
        groups[group].append(
            {
                "key": key,
                "label": label,
                "value": value,
                "mixed": mixed,
                "spec": spec,
                "editable": editable,
            }
        )

    level, mixed = _value(elements, "storey")
    level_spec = {
        "type": "enum",
        "values": [s["id"] for s in levels],
        "labels": [s["name"] for s in levels],
    }
    # Openings stand in their wall and dormers on their roof, on its level.
    hosted = kind in ("window", "door", "dormer")
    add(
        "Constraints",
        LEVEL,
        "Level" if hosted or kind is None else "Base Constraint",
        level,
        mixed,
        level_spec,
        not hosted,  # an opening stays on its host's level
    )
    if kind is not None:
        schema = {f["name"]: f for f in schemas.get(kind, {}).get("fields", [])}
        instance = INSTANCE_FIELDS.get(kind, set()) | PALETTE_INSTANCE.get(kind, set())
        for field, spec in schema.items():
            if field not in instance or field in ("host", "design_option"):
                continue
            group, label = name_of(kind, field, spec)
            value, mixed = _value(elements, field)
            if field in PHASE_LABELS_FOR:
                # Left out of a record at its default (existing, not demolished): show that.
                spec = {**spec, "labels": [PHASE_LABELS[v] for v in spec.get("values", [])]}
                if value is None and not mixed:
                    value = "existing" if field == "phase_created" else "none"
            simple = spec.get("type") in ("number", "integer", "enum", "bool", "string")
            point = spec.get("type") == "list" and field in ("start", "end", "origin")
            add(group, field, label, value, mixed, spec, simple or point)
        if kind in ("window", "door"):
            heads = {norm(e["sill_mm"] + e["height_mm"]) for e in elements}
            head = next(iter(heads)) if len(heads) == 1 else None
            spec = {"type": "number", "min": 0, "unit": "mm", "label": "Head Height"}
            add("Constraints", HEAD_HEIGHT, "Head Height", head, len(heads) > 1, spec, True)
        if hosted:
            host, mixed = _value(elements, "host")
            add("Constraints", "host", "Host", host, mixed, None, False)
    for id in (e["id"] for e in elements):
        metric = (metrics or {}).get(id) or {}
        if len(elements) == 1 and metric:
            if kind == "wall" and "length_mm" in metric:
                spec = {"type": "number", "unit": "mm"}
                add("Dimensions", "length", "Length", metric["length_mm"], False, spec, False)
            if "volume_m3" in metric:
                spec = {"type": "number", "unit": "m³"}
                add("Dimensions", "volume", "Volume", metric["volume_m3"], False, spec, False)
    if kind == "wall":
        # Revit's Top Constraint: Unconnected, or a level above the wall's; while a wall has
        # one, its height follows it and Unconnected Height can't be typed.
        own = {e["storey"] for e in elements}
        lowest = min((s["elevation_mm"] for s in levels if s["id"] in own), default=None)
        above = [s for s in levels if lowest is None or s["elevation_mm"] > lowest]
        for row in groups["Constraints"]:
            if row["key"] == "top_storey":
                row["value"] = row["value"] or ""
                row["spec"] = {"type": "enum", "values": ["", *(s["id"] for s in above)],
                               "labels": ["Unconnected", *(s["name"] for s in above)]}  # fmt: skip
                row["editable"] = True
            if row["key"] == "height_mm" and any(e.get("top_storey") for e in elements):
                row["editable"] = False
    mark, mixed = _value(elements, "name")
    add("Identity Data", "name", "Mark", mark, mixed, {"type": "string"}, True)
    pins = {bool(e.get("pinned")) for e in elements}
    if True in pins:  # set by Pin (PN); unticked here, as Unpin (UP)
        add("Identity Data", "pinned", "Pinned", True if pins == {True} else None, len(pins) > 1,
            {"type": "bool", "label": "Pinned"}, True)  # fmt: skip
    if any(e.get("design_option") for e in elements):  # set by Add to Set, as in Revit
        option, mixed = _value(elements, "design_option")
        add("Identity Data", "design_option", "Design Option", option or "Main Model", mixed,
            None, False)  # fmt: skip
    if any(e.get("group") for e in elements):  # set by Create Group and Place Model Group
        names = {(e.get("group") or {}).get("name", "") for e in elements}
        instances = {(e.get("group") or {}).get("instance", "") for e in elements}
        shown = f"{next(iter(names))} ({next(iter(instances))})" if len(instances) == 1 else ""
        add("Identity Data", "group", "Model Group", shown, len(instances) > 1, None, False)
    if len(elements) == 1:
        element = elements[0]
        add("Identity Data", "id", "Element ID", element["id"], False, None, False)
        if element.get("family"):
            family = element["family"]
            revision = element.get("family_revision")
            text = family if revision is None else f"{family} (revision {revision})"
            add("Identity Data", "family", "Family", text, False, None, False)
        status = (element.get("evidence") or {}).get("status")
        if status:
            add("Identity Data", "evidence", "Source", status, False, None, False)
    return [(group, rows) for group, rows in groups.items() if rows]


def edited(elements, key, value, every=None):
    """The records with one palette value set on each: Head Height moves the sill, as in
    Revit. A dotted key ("curtain.corner_mullion") sets one field of a nested record, keeping
    its others; an element without that record is refused. Phase Created and Phase Demolished, given `every` element of the model, set the
    phase of what each element hosts too (tetragon.phasing.phase_records): demolishing a wall
    demolishes its windows."""
    if key in PHASE_LABELS_FOR and every is not None:
        from tetragon.phasing import phase_records

        which = "created" if key == "phase_created" else "demolished"
        return phase_records(every, [e["id"] for e in elements], **{which: value})
    out = []
    for element in elements:
        record = dict(element)
        if key == HEAD_HEIGHT:
            record["sill_mm"] = value - record["height_mm"]
        elif key == "top_storey":
            # Unconnected keeps the wall's height; a level sets it on save (models.Project).
            if value:
                record["top_storey"] = value
            else:
                record.pop("top_storey", None)
                record.pop("top_offset_mm", None)
        elif "." in key:
            # One field of a nested record (e.g. "curtain.corner_mullion"), the rest kept.
            head, field = key.split(".", 1)
            inner = record.get(head)
            if not isinstance(inner, dict):
                raise ValueError(f"{record['id']} has no {head} to set {field} in")
            record[head] = {**inner, field: value}
        else:
            record[key] = value
        out.append(record)
    return out


# A wall's type parameters edited in their own dialog from Type Properties (Revit's Structure
# › Edit…): its layers, and a stacked wall's parts.
STRUCTURE = ("layers", "stack")


def type_fields(kind, schema):
    """A kind's type parameters, as Type Properties lists them: every schema field but the
    instance's own and its identity."""
    skip = IDENTITY | INSTANCE_FIELDS.get(kind, set()) | PALETTE_INSTANCE.get(kind, set())
    return [f for f in schema.get("fields", []) if f["name"] not in skip | {"name"}]


def type_rows(element, schema):
    """Type Properties' rows for an element's type: [(group, [row])]."""
    kind = element["kind"]
    groups = {group: [] for group in GROUPS}
    for spec in type_fields(kind, schema):
        group, label = name_of(kind, spec["name"], spec)
        if group == "Constraints":
            group = "Construction"
        # A wall's Structure (its layers, or a stacked wall's parts) opens its own editor, as
        # Revit's Edit… button does.
        editable = spec.get("type") in ("number", "integer", "enum", "bool", "string") or (
            kind == "wall" and spec["name"] in STRUCTURE
        )
        groups[group].append(
            {
                "key": spec["name"],
                "label": label,
                "value": element.get(spec["name"]),
                "mixed": False,
                "spec": spec,
                "editable": editable,
            }
        )
    return [(group, rows) for group, rows in groups.items() if rows]


def with_type(elements, ids, values):
    """The records of `ids` with these type values: what OK in Type Properties saves."""
    ids = set(ids)
    return [{**e, **values} for e in elements if e["id"] in ids]


def switched(elements, ids, source_id):
    """The records of `ids` switched to the type of `source_id` (the Type Selector): its
    type values and family, each keeping its own instance values."""
    source = next(e for e in elements if e["id"] == source_id)
    kind = source["kind"]
    keep = (
        IDENTITY | INSTANCE_FIELDS.get(kind, set()) | PALETTE_INSTANCE.get(kind, set()) | {"name"}
    )
    values = {k: v for k, v in source.items() if k not in keep}
    for key in ("family", "family_revision"):
        values[key] = source.get(key)
    ids, out = set(ids), []
    for element in elements:
        if element["id"] in ids and element["kind"] == kind:
            base = {k: v for k, v in element.items() if k in keep}
            record = {**base, **copy.deepcopy(values)}
            if record.get("family_revision") is None:
                record.pop("family_revision", None)
            out.append(record)
    return out


def deletion(elements, ids):
    """What deleting these elements removes and changes, as Revit deletes a wall with what it
    hosts (its doors and windows; a roof's gutters): (ids to remove, records whose trims and
    caps named them)."""
    from tetragon.placing import hosted_gutters

    ids = set(ids)
    remove = {e["id"] for e in elements if e["id"] in ids}
    remove |= {e["id"] for e in elements if e.get("host") in remove}
    for roof in [e for e in elements if e["id"] in remove and e["kind"] == "roof"]:
        remove |= {gutter["id"] for gutter, _ in hosted_gutters(elements, roof)}
    changed = []
    for element in elements:
        if element["id"] in remove:
            continue
        record = dict(element)
        for key in ("trim_by", "cap_by", "base_by"):
            if any(id in remove for id in record.get(key) or ()):
                record[key] = [id for id in record[key] if id not in remove]
        if record.get("stacked_from") in remove:
            record.pop("stacked_from", None)
        if record != element:
            changed.append(record)
    order = [e["id"] for e in elements if e["id"] in remove]
    return order, changed


STAIR_TYPE = "Stair: Closed timber - design"


def whole_stair(elements, project_elements):
    """The stair these elements are, all its parts and nothing else (as a click selects a
    stair), or None."""
    from tetragon.placing import stair_of, stairs

    ids = {e["id"] for e in elements}
    found = {stair_of(id) for id in ids}
    if len(found) != 1 or None in found:
        return None
    (stair,) = found
    return stair if set(stairs(project_elements).get(stair, ())) == ids else None


def is_stair(elements, project_elements):
    """Whether these elements are one stair: a stair element, or an older stair's parts."""
    if len(elements) == 1 and elements[0]["kind"] == "stair":
        return True
    return whole_stair(elements, project_elements) is not None


def stair_palette(elements, levels):
    """Revit's Stairs properties for one stair (a stair element, or an older stair's parts):
    its base and top level, risers, riser height, tread depth, run width, runs and landings.
    Desired Number of Risers, Actual Tread Depth and Actual Run Width are editable: the stair
    is drawn again with them (tetragon.placing.stair_redrawn)."""
    import math
    import re

    if len(elements) == 1 and elements[0]["kind"] == "stair":
        stair = elements[0]
        count = sum(run["risers"] for run in stair["runs"])
        bottom = stair["runs"][0].get("base_mm", 0)
        return _stair_rows(
            stair["storey"], levels, bottom, bottom + count * stair["riser_mm"], count,
            stair["going_mm"], stair["width_mm"], len(stair["runs"]), len(stair["landings"]),
        )  # fmt: skip
    risers = [e for e in elements if "_riser_" in e["id"] and e["kind"] == "slab"]
    treads = [e for e in elements if "_tread_" in e["id"] and e["kind"] == "slab"]
    landings = [e for e in elements if "_landing_" in e["id"]]
    runs = {m.group(1) for e in elements if (m := re.search(r"_run_(\d+)_", e["id"]))}
    first = sorted(risers, key=lambda e: (e["base_mm"], e["id"]))
    width = math.dist(*first[0]["outline"][:2]) if first else None
    going = math.dist(first[0]["outline"][0], first[1]["outline"][0]) if len(first) > 1 else None
    bottom = first[0]["base_mm"] if first else 0
    top = max((t["base_mm"] + t["thickness_mm"] for t in treads), default=bottom)
    return _stair_rows(
        elements[0]["storey"], levels, bottom, top, len(risers), going, width,
        len(runs) or 1, len(landings),
    )  # fmt: skip


def _stair_rows(storey_id, levels, bottom, top, count, going, width, runs, landings):
    storey = next((s for s in levels if s["id"] == storey_id), None)
    above = [
        s for s in levels
        if storey and abs(s["elevation_mm"] - (storey["elevation_mm"] + top)) < 1
    ]  # fmt: skip

    def row(key, label, value, unit=None, editable=False, kind="number"):
        spec = {"type": kind, "unit": unit} if unit or kind == "integer" else {"type": "text"}
        return {"key": key, "label": label, "value": value, "mixed": False, "spec": spec,
                "editable": editable}  # fmt: skip

    def mm(value):
        return None if value is None else round(value, 1)

    return [
        ("Constraints", [
            row("base_level", "Base Level", storey["name"] if storey else storey_id),
            row("top_level", "Top Level", above[0]["name"] if above else "Unconnected"),
            row("height", "Desired Stair Height", mm(top - bottom), "mm"),
        ]),
        ("Dimensions", [
            row("desired", "Desired Number of Risers", count, editable=True, kind="integer"),
            row("risers", "Actual Number of Risers", count),
            row("riser", "Actual Riser Height", mm((top - bottom) / count if count else None), "mm"),
            row("going", "Actual Tread Depth", mm(going), "mm", editable=True),
            row("width", "Actual Run Width", mm(width), "mm", editable=True),
            row("runs", "Runs", runs),
            row("landings", "Landings", landings),
        ]),
    ]  # fmt: skip


# ---------------------------------------------------------------- views

# The scales Revit's View Scale offers, as Tetragon draws them (1 : n).
VIEW_SCALES = (1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000)
# Revit's Detail Level for Tetragon's drawing detail: outlines only, or walls' layers, door
# swings, annotations and the rest.
DETAIL_LEVELS = (("outline", "Coarse"), ("architectural", "Fine"))


def view_palette(drawing, project):
    """Revit's Properties of a view with nothing selected: [(group, [row])], rows as palette()
    makes them. View Scale, Detail Level, Crop View, Crop Region Visible, a floor plan's Cut
    Plane Offset and View Depth (its View Range), Rotation on Sheet and Underlay, Phase Filter,
    Phase and View Name are editable (view_edited)."""
    from tetragon.placing import plan_level

    def row(key, label, value, spec=None, editable=False):
        return {"key": key, "label": label, "value": value, "mixed": False, "spec": spec,
                "editable": editable}  # fmt: skip

    scales = sorted({*VIEW_SCALES, drawing.get("scale", 100)})
    scale = {"type": "enum", "values": scales, "labels": [f"1 : {n}" for n in scales]}
    detail = {
        "type": "enum",
        "values": [value for value, _ in DETAIL_LEVELS],
        "labels": [label for _, label in DETAIL_LEVELS],
    }
    groups = [
        (
            "Graphics",
            [
                row("scale", "View Scale", drawing.get("scale", 100), scale, True),
                row("detail", "Detail Level", drawing.get("detail", "outline"), detail, True),
            ],
        )
    ]
    if drawing["kind"] == "plan":  # Revit's Color Scheme (tetragon.color_fill)
        schemes = {"type": "enum", "values": ["none", "name", "department"],
                   "labels": ["<none>", "Name", "Department"]}  # fmt: skip
        groups[0][1].append(
            row("color_scheme", "Color Scheme", drawing.get("color_scheme") or "none", schemes,
                True)
        )  # fmt: skip
        if drawing.get("plan_mode", "cut") == "cut":  # Revit's Area Plan (tetragon.areas)
            area_schemes = {"type": "enum", "values": ["none", "gross"],
                            "labels": ["<none>", "Gross Building"]}  # fmt: skip
            groups[0][1].append(
                row("area_scheme", "Area Scheme", drawing.get("area_scheme") or "none",
                    area_schemes, drawing.get("detail") == "architectural")
            )  # fmt: skip
    extents, last = [], []
    if drawing["kind"] != "axonometric":
        crop = {"type": "bool", "description": "Clip the view to its crop region"}
        shown = {"type": "bool", "description": "Show the crop region's boundary; drag its "
                 "edges to move them"}  # fmt: skip
        extents += [
            row("crop_view", "Crop View", bool(drawing.get("crop_view")), crop, True),
            row(
                "crop_region_visible",
                "Crop Region Visible",
                bool(drawing.get("crop_region_visible")),
                shown,
                True,
            ),  # fmt: skip
        ]
        # Revit's Scope Box (the box it is cropped to) and Dependency, last in Extents.
        if not drawing.get("angle_deg"):
            boxes = project.get("scope_boxes", [])
            scope = {"type": "enum", "values": ["", *(b["id"] for b in boxes)],
                     "labels": ["None", *(b["name"] for b in boxes)]}  # fmt: skip
            last.append(row("scope_box", "Scope Box", drawing.get("scope_box") or "", scope,
                            True))  # fmt: skip
        if drawing.get("dependent_of"):
            parent = next((d for d in project.get("drawings", [])
                           if d["id"] == drawing["dependent_of"]), None)  # fmt: skip
            last.append(row("dependent_of", "Dependency",
                            f"Dependent on {parent['title'] if parent else '?'}"))  # fmt: skip
    if drawing["kind"] == "plan":
        level = plan_level(project["storeys"], drawing.get("position_mm", 0))
        offset = drawing.get("position_mm", 0) - (level["elevation_mm"] if level else 0)
        groups.append(
            (
                "Extents",
                [
                    *extents,
                    row("level", "Associated Level", level["name"] if level else ""),
                    row(
                        "cut",
                        "Cut Plane Offset",
                        round(offset, 1),
                        {
                            "type": "number",
                            "unit": "mm",
                            "description": "View Range: the cut "
                            "plane's height above the associated level",
                        },
                        True,
                    ),  # fmt: skip
                    row(
                        "view_depth",
                        "View Depth",
                        drawing.get("view_depth_mm") or 0,
                        {
                            "type": "number",
                            "unit": "mm",
                            "max": 0,
                            "description": "View Range: how far below the associated level the "
                            "plan sees (0 at the level)",
                        },
                        True,
                    ),  # fmt: skip
                    row(
                        "rotation",
                        "Rotation on Sheet",
                        drawing.get("rotation_deg") or 0,
                        {
                            "type": "number",
                            "unit": "°",
                            "description": "Turn the plan on its sheet: 90 turns the model a "
                            "quarter clockwise, so a street along its y axis runs along the "
                            "sheet's bottom. Sheets only; the live view stays as it lies",
                        },
                        True,
                    ),  # fmt: skip
                ],
            )
        )
        below = [s for s in project["storeys"]
                 if level is not None and s["elevation_mm"] < level["elevation_mm"]]  # fmt: skip
        underlay = {"type": "enum", "values": ["", *(s["id"] for s in below)],
                    "labels": ["None", *(s["name"] for s in below)]}  # fmt: skip
        groups[0][1].append(
            row("underlay", "Underlay", drawing.get("underlay") or "", underlay, True)
        )
    elif extents:
        groups.append(("Extents", extents))
    for name, rows in groups:
        if name == "Extents":
            rows.extend(last)
    groups.append(
        (
            "Identity Data",
            [
                row("title", "View Name", drawing["title"], {"type": "string"}, True),
                row("sheet_number", "Sheet Number", drawing.get("sheet_number", "")),
            ],
        )
    )
    phases = ["existing", "new"]
    groups.append(
        (
            "Phasing",
            [
                row(
                    "phase_filter",
                    "Phase Filter",
                    drawing.get("phase_filter", "show_complete"),
                    {
                        "type": "enum",
                        "values": list(PHASE_FILTER_LABELS),
                        "labels": list(PHASE_FILTER_LABELS.values()),
                    },
                    True,
                ),
                row(
                    "phase",
                    "Phase",
                    drawing.get("phase", "new"),
                    {"type": "enum", "values": phases, "labels": [PHASE_LABELS[p] for p in phases]},
                    True,
                ),
            ],  # fmt: skip
        )
    )
    return groups


def view_edited(project, drawing_id, key, value, extent=None):
    """A view's drawing with one of view_palette()'s values changed, or ValueError. Crop View
    or Crop Region Visible turned on for a view without a crop region gives it Revit's first
    one, round the model's `extent` (xmin, ymin, zmin, xmax, ymax, zmax)."""
    from tetragon.placing import plan_level, view_renamed

    drawing = next((d for d in project.get("drawings", []) if d["id"] == drawing_id), None)
    if drawing is None:
        raise ValueError(f"There is no view {drawing_id}")
    if key in ("crop_view", "crop_region_visible"):
        from tetragon.view_tools import crop_default

        if drawing["kind"] == "axonometric":
            raise ValueError("A 3D view takes a section box, not a crop region")
        record = {**drawing, key: bool(value)}
        if value and not drawing.get("crop_region_mm"):
            if extent is None:
                raise ValueError("The model has no extent to crop the view round")
            record["crop_region_mm"] = crop_default(drawing, extent)
        return record
    if key == "title":
        return view_renamed(project, drawing_id, str(value))
    if key == "scope_box":
        from tetragon.scope_boxes import box_assigned

        return box_assigned(project, [drawing_id], str(value) if value else None)[0]
    if key == "rotation":
        if drawing["kind"] not in ("plan", "site"):
            raise ValueError("Only plans turn on their sheet")
        new = (float(value or 0) + 180) % 360 - 180
        if new == -180:
            new = 180.0
        old = float(drawing.get("rotation_deg") or 0)
        record = {k: v for k, v in drawing.items() if k != "rotation_deg"}
        if new:
            record["rotation_deg"] = round(new, 6)
        crop = drawing.get("crop_region_mm")
        if crop and new != old:
            # The crop region is measured in the turned frame: the box round its corners
            # turned into the new one, so nothing it showed is lost.
            from tetragon.oblique import turn_point

            corners = [turn_point(turn_point((x, y), old), -new)
                       for x in (crop[0], crop[2]) for y in (crop[1], crop[3])]  # fmt: skip
            xs, ys = [c[0] for c in corners], [c[1] for c in corners]
            record["crop_region_mm"] = [min(xs), min(ys), max(xs), max(ys)]
        return record
    if key in ("view_depth", "underlay"):
        if drawing["kind"] != "plan":
            raise ValueError("View depth and underlay are a plan's")
        record = dict(drawing)
        field = "view_depth_mm" if key == "view_depth" else "underlay"
        if key == "view_depth" and float(value) > 0:
            raise ValueError("A view depth is at or below the plan's level: 0 or less")
        if value in ("", None, 0, 0.0):
            record.pop(field, None)
        else:
            record[field] = float(value) if key == "view_depth" else str(value)
        return record
    if key == "phase":
        if value not in ("existing", "new"):
            raise ValueError("A view's phase is Existing or New Construction")
        return {**drawing, "phase": value}
    if key == "phase_filter":
        if value not in PHASE_FILTER_LABELS:
            raise ValueError("A phase filter is one of " + ", ".join(PHASE_FILTER_LABELS.values()))
        return {**drawing, "phase_filter": value}
    if key == "area_scheme":
        if drawing["kind"] != "plan" or value not in ("none", "gross"):
            raise ValueError("A floor plan's area scheme is <none> or Gross Building")
        if value == "none":
            return {k: v for k, v in drawing.items() if k != "area_scheme"}
        if drawing.get("detail") != "architectural":
            raise ValueError("Set the plan's Detail Level to architectural to show its areas")
        return {**drawing, "area_scheme": value}
    if key == "color_scheme":
        if drawing["kind"] != "plan" or value not in ("none", "name", "department"):
            raise ValueError("A floor plan's color scheme is <none>, Name or Department")
        if value == "none":
            return {k: v for k, v in drawing.items() if k != "color_scheme"}
        return {**drawing, "color_scheme": value}
    if key == "scale":
        scale = int(value)
        if not 1 <= scale <= 1000:
            raise ValueError("A view's scale is 1 : 1 to 1 : 1000")
        return {**drawing, "scale": scale}
    if key == "detail":
        if value not in dict(DETAIL_LEVELS):
            raise ValueError(f"Detail Level is {' or '.join(n for _, n in DETAIL_LEVELS)}")
        if value == "outline":
            needs = (
                "annotations" if drawing.get("annotations")
                else f"{drawing.get('paper')} paper" if drawing.get("paper", "A3") != "A3"
                else "presentation" if drawing.get("presentation")
                else "kind" if drawing["kind"] in ("site", "axonometric")
                else None
            )  # fmt: skip
            if needs == "kind":
                raise ValueError("A site plan or 3D view is drawn Fine only")
            if needs:
                raise ValueError(f"Coarse draws outlines only: this view's {needs} take Fine")
        return {**drawing, "detail": value}
    if key == "cut":
        if drawing["kind"] != "plan":
            raise ValueError("Only a floor plan has a cut plane")
        storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
        level = plan_level(storeys, drawing.get("position_mm", 0))
        if level is None:
            raise ValueError("This plan has no level below its cut")
        above = [s for s in storeys if s["elevation_mm"] > level["elevation_mm"]]
        top = above[0]["elevation_mm"] - level["elevation_mm"] if above else level["height_mm"]
        offset = float(value)
        if not 0 < offset < top:
            raise ValueError(f"The cut plane stays within {level['name']}: above 0, below {top:g}")
        return {**drawing, "position_mm": round(level["elevation_mm"] + offset, 1)}
    raise ValueError(f"A view has no {key} to set")


# ---------------------------------------------------------------- annotations


def annotation_palette(annotation, drawing, project=None):
    """Revit's Properties of an annotation selected in a view: [(group, [row])], rows as
    palette() makes them. A filled region's Fill Pattern and Color, a region's Line Style and
    a note's Text and Size are editable (annotation_edited); a region shows its Area, a
    dimension its Value (a string its overall value and each segment's), an angular dimension
    its angle in its view."""
    from tetragon.detailing import (
        FILL_PATTERNS,
        LINE_STYLES,
        REGIONS,
        TEXT_ALIGNS,
        angular,
        region_area_mm2,
        view_frame,
    )
    from tetragon.view_tools import TEXT_KINDS

    def row(key, label, value, spec=None, editable=False):
        return {"key": key, "label": label, "value": value, "mixed": False, "spec": spec,
                "editable": editable}  # fmt: skip

    def choices(names):
        return {"type": "enum", "values": list(names), "labels": list(names.values())}

    kind, groups = annotation["kind"], []
    if kind in REGIONS:
        graphics = []
        if kind == "filled_region":
            graphics += [
                row("fill_pattern", "Fill Pattern", annotation["fill_pattern"],
                    choices(FILL_PATTERNS), True),
                row("fill_color", "Color", annotation["fill_color"],
                    {"type": "string", "description": "#rrggbb"}, True),
            ]  # fmt: skip
        styles = {key: name for key, (name, *_) in LINE_STYLES.items()}
        graphics.append(
            row("line_style", "Line Style", annotation.get("line_style", "thin"),
                choices(styles), True)
        )  # fmt: skip
        groups.append(("Graphics", graphics))
        area = region_area_mm2(annotation, drawing) / 1e6
        groups.append(("Dimensions", [row("area", "Area", round(area, 3), {"unit": "m²"})]))
    elif kind in TEXT_KINDS:
        size = {"type": "number", "unit": "mm", "description": "On paper: 1.5 to 8"}
        text = annotation.get("text", "")
        lines = {"type": "string", "description": "Double-click the text in the view to edit"
                 " its lines" if "\n" in text else "The note's text"}  # fmt: skip
        groups.append(("Text", [
            row("text", "Text", text.replace("\n", " / "), lines, "\n" not in text),
            row("font_mm", "Text Size", annotation.get("font_mm", 3), size, True),
        ]))  # fmt: skip
        if kind == "note":
            graphics = [
                row("align", "Horizontal Align", annotation.get("align", "left"),
                    choices(TEXT_ALIGNS), True),
                row("bold", "Bold", annotation.get("bold", False), {"type": "bool"}, True),
                row("background", "Background", annotation.get("background", "transparent"),
                    choices({"opaque": "Opaque", "transparent": "Transparent"}), True),
            ]  # fmt: skip
            if annotation.get("leader"):
                graphics.append(
                    row("arrowhead", "Leader Arrowhead", annotation.get("arrowhead", "arrow"),
                        choices({"arrow": "Arrow Filled 15 Degree", "dot": "Dot"}), True)
                )  # fmt: skip
            groups.append(("Graphics", graphics))
    elif kind == "detail_line":
        styles = {key: name for key, (name, *_) in LINE_STYLES.items() if key != "invisible"}
        points = annotation["points"]
        length = sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))
        groups.append(("Graphics", [
            row("line_style", "Line Style", annotation.get("line_style", "thin"),
                choices(styles), True),
        ]))  # fmt: skip
        groups.append(("Dimensions", [row("length", "Length", round(length, 1), {"unit": "mm"})]))
    elif kind == "dimension":
        points, plan = annotation["points"], drawing.get("axis", "z") == "z"
        lengths = [
            math.dist(a[:2], b[:2]) if plan else math.dist(a, b)
            for a, b in zip(points, points[1:], strict=False)
        ]
        shown = [row("value", "Value", round(sum(lengths), 1), {"unit": "mm"})]
        if len(lengths) > 1:  # a string: its overall value, then each segment's
            shown.append(row("segments", "Segments", " · ".join(f"{v:.0f}" for v in lengths)))
        else:  # Revit's Label: the parameter it sets in a family's sketch
            shown.append(row("text", "Label", annotation.get("text", ""), {"type": "string"},
                             True))  # fmt: skip
        groups.append(("Other", shown))
    elif kind == "legend":
        rows = " · ".join(e["label"] for e in annotation["entries"])
        groups.append(("Text", [
            row("text", "Title", annotation.get("text", ""), {"type": "string"}, True),
            row("entries", "Rows", rows),
        ]))  # fmt: skip
    elif kind in ("detail_component", "repeating_detail"):
        from tetragon.detail_components import COMPONENTS, family_map, size_of

        families = family_map(project)
        along, across = size_of(annotation, families)
        names = {key: label for key, (label, *_) in COMPONENTS.items()}
        names.update({key: family["name"] for key, family in families.items()})
        length = {"type": "number", "unit": "mm"}
        groups.append(("Graphics", [
            row("component", "Component", annotation["component"], choices(names), True),
        ]))  # fmt: skip
        dimensions = [
            row("size_along", "Length", round(along, 1), length, True),
            row("size_across", "Width", round(across, 1), length, True),
        ]
        if kind == "detail_component":
            dimensions.append(row("rotation_deg", "Rotation", annotation.get("rotation_deg", 0),
                                  {"type": "number", "unit": "°"}, True))  # fmt: skip
        else:
            spacing = annotation.get("spacing_mm")
            dimensions.append(row("spacing_mm", "Spacing", round(spacing, 1) if spacing else 0,
                                  {**length, "description": "0: the component's length"}, True))  # fmt: skip
        groups.append(("Dimensions", dimensions))
    elif kind == "keynote":
        # Revit's Keynote: its Key Value and Keynote Text from the table (an Element keynote's
        # from its element's Keynote), and whether it shows its key or its text.
        from tetragon.keynotes import MISSING, key_of, texts

        project = project or {}
        key = key_of(annotation, {e["id"]: e for e in project.get("elements", [])})
        user = annotation.get("keynote_key") is not None
        groups.append(("Text", [
            row("keynote_key", "Key Value", key or MISSING,
                {"type": "string", "description": "A key of the keynote table"}, user),
            row("keynote_text", "Keynote Text", texts(project).get(key, MISSING)),
            row("keynote_display", "Display", annotation.get("keynote_display", "key"),
                choices({"key": "Keynote Number - Boxed", "text": "Keynote Text"}), True),
        ]))  # fmt: skip
        if not user:
            groups.append(("Other", [row("element_id", "Keynoted", annotation["element_id"])]))
    elif kind == "angular_dimension":
        to2d = view_frame(drawing)[0]
        degrees = angular([to2d(p) for p in annotation["points"]])["degrees"]
        groups.append(("Other", [row("value", "Value", round(degrees, 2), {"unit": "°"})]))
    groups.append(("Identity Data", [row("id", "Mark", annotation["id"])]))
    return groups


def annotation_edited(drawing, annotation_id, key, value, families=None):
    """A view's drawing with one of annotation_palette()'s values changed, or ValueError."""
    import re

    from tetragon.detailing import FILL_PATTERNS, LINE_STYLES
    from tetragon.view_tools import TEXT_KINDS, with_annotation

    annotation = next((a for a in drawing.get("annotations", []) if a["id"] == annotation_id), None)
    if annotation is None:
        raise ValueError(f"There is no annotation {annotation_id} in {drawing['title']}")
    kind = annotation["kind"]
    if key == "fill_pattern" and kind == "filled_region":
        if value not in FILL_PATTERNS:
            raise ValueError(f"No fill pattern {value}")
    elif key == "fill_color" and kind == "filled_region":
        value = str(value).strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("A colour is #rrggbb, e.g. #808080")
        value = value.lower()
    elif key == "line_style" and kind in ("filled_region", "masking_region", "detail_line"):
        if value not in LINE_STYLES or (kind == "detail_line" and value == "invisible"):
            raise ValueError(f"No line style {value} for this")
    elif key == "text" and kind == "legend":
        value = str(value).strip()[:160]
    elif key == "text" and kind == "dimension":
        from tetragon.studio import PARAMETER_LABEL

        value = str(value).strip()
        if len(annotation["points"]) != 2:
            raise ValueError("A dimension string has no label: label a dimension of two "
                             "references")  # fmt: skip
        if value and not PARAMETER_LABEL.match(value):
            raise ValueError(f"{value!r} isn't a parameter's name: a letter, then letters, "
                             "digits or _ (such as width_mm)")  # fmt: skip
    elif key == "keynote_display" and kind == "keynote":
        if value not in ("key", "text"):
            raise ValueError("A keynote shows its key or its text")
    elif key == "keynote_key" and kind == "keynote" and annotation.get("keynote_key"):
        from tetragon.keynotes import KEY

        value = str(value).strip()
        if not KEY.match(value):
            raise ValueError(f"{value!r} isn't a keynote key")
    elif key == "text" and kind in TEXT_KINDS:
        value = "\n".join(line.rstrip() for line in str(value).strip().splitlines())
        if not value:
            raise ValueError("Text cannot be empty")
        value = value[:160]
    elif key == "font_mm" and kind in TEXT_KINDS:
        value = float(value)
        if not 1.5 <= value <= 8:
            raise ValueError("Text Size is 1.5 to 8 mm on paper")
    elif key in ("align", "bold", "background", "arrowhead") and kind == "note":
        allowed = {"align": ("left", "center", "right"), "bold": (True, False),
                   "background": ("opaque", "transparent"), "arrowhead": ("arrow", "dot")}[key]  # fmt: skip
        if value not in allowed:
            raise ValueError(f"{key} is one of {', '.join(map(str, allowed))}")
    elif kind in ("detail_component", "repeating_detail") and key in (
        "component", "size_along", "size_across", "rotation_deg", "spacing_mm",
    ):  # fmt: skip
        from tetragon.detail_components import COMPONENTS, size_of

        if key == "component":
            if value not in COMPONENTS and value not in (families or {}):
                raise ValueError(f"No detail component {value}")
            # A new component takes its own type's size.
            return with_annotation(
                drawing, {**{k: v for k, v in annotation.items() if k != "size_mm"},
                          "component": value},
            )  # fmt: skip
        value = float(value)
        if not math.isfinite(value):
            raise ValueError(f"{key} must be a number")
        if key in ("size_along", "size_across"):
            if not 0 < value <= 10000:
                raise ValueError("A component's size is above 0 and at most 10000 mm")
            along, across = size_of(annotation, families)
            size = [value, across] if key == "size_along" else [along, value]
            return with_annotation(drawing, {**annotation, "size_mm": size})
        if key == "rotation_deg" and kind == "detail_component":
            return with_annotation(
                drawing, {**annotation, "rotation_deg": ((value + 360) % 720) - 360}
            )
        if key == "spacing_mm" and kind == "repeating_detail":
            if not 0 <= value <= 10000:
                raise ValueError("Spacing is 0 (the component's length) to 10000 mm")
            kept = {k: v for k, v in annotation.items() if k != "spacing_mm"}
            return with_annotation(drawing, {**kept, **({"spacing_mm": value} if value else {})})
        raise ValueError(f"This annotation has no {key} to set")
    else:
        raise ValueError(f"This annotation has no {key} to set")
    return with_annotation(drawing, {**annotation, key: value})
