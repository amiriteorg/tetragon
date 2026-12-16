"""Revit's schedules (View › Schedules › Schedule/Quantities) of a Tetragon project: its doors,
windows, walls, floors, stairs, railings, columns, dormers, plumbing fixtures and rooms as tables, and a Material Takeoff of its walls'
and floors' layers, worked out from the project's records.

Standard library only: the FreeCAD workbench imports this module. A schedule is a view of the
project, not saved in it (Tetragon's project format has no schedules): these are the schedules
Revit's templates start with. As in Revit, a cell of a row's own value (Mark, Sill Height, a
room's Name) edits that element, and a cell of its type's value (a door's Width) edits every
element of the type. Records here are complete (validated dumps), as `tetragon project` prints
them; edits come back as records for `tetragon apply`, which validates them.
"""

from __future__ import annotations

import csv
import io
import math
import re

from tetragon.live import opening_marks
from tetragon.placing import stair_of
from tetragon.properties import type_name
from tetragon.view_tools import all_instances

# Each schedule's title and columns: (key, Revit's field name, unit, what an edit changes:
# "instance" the row's elements, "type" every element of their type, None not editable).
SCHEDULES = {
    "door": (
        "Door Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Level", "", None),
            ("width_mm", "Width", "mm", "type"),
            ("height_mm", "Height", "mm", "type"),
            ("sill_mm", "Sill Height", "mm", "instance"),
            ("host", "Host", "", None),
        ),
    ),
    "window": (
        "Window Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Level", "", None),
            ("width_mm", "Width", "mm", "type"),
            ("height_mm", "Height", "mm", "type"),
            ("sill_mm", "Sill Height", "mm", "instance"),
            ("head", "Head Height", "mm", "instance"),
            ("host", "Host", "", None),
        ),
    ),
    "wall": (
        "Wall Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Level", "", None),
            ("length", "Length", "mm", None),
            ("height_mm", "Unconnected Height", "mm", "instance"),
            ("thickness_mm", "Width", "mm", None),
            ("area", "Area", "m²", None),
        ),
    ),
    "slab": (
        "Floor Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Level", "", None),
            ("thickness_mm", "Thickness", "mm", None),
            ("perimeter", "Perimeter", "mm", None),
            ("area", "Area", "m²", None),
        ),
    ),
    "stair": (
        "Stair Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Base Level", "", None),
            ("risers", "Actual Number of Risers", "", None),
            ("riser_mm", "Actual Riser Height", "mm", None),
            ("going_mm", "Actual Tread Depth", "mm", None),
            ("width_mm", "Actual Run Width", "mm", None),
        ),
    ),
    "column": (
        "Column Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Base Level", "", None),
            ("base_mm", "Base Offset", "mm", "instance"),
            ("height_mm", "Unconnected Height", "mm", "instance"),
            ("volume", "Volume", "m³", None),
        ),
    ),
    "railing": (
        "Railing Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Level", "", None),
            ("length", "Length", "mm", None),
            ("height_mm", "Railing Height", "mm", "type"),
        ),
    ),
    # Revit's Plumbing Fixture Schedule: the fixtures that are plumbing (PLUMBING), not the
    # kitchen's casework or its hob.
    "fixture": (
        "Plumbing Fixture Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Level", "", None),
            ("width_mm", "Width", "mm", "type"),
            ("depth_mm", "Depth", "mm", "type"),
            ("base_mm", "Elevation from Level", "mm", "instance"),
        ),
    ),
    "dormer": (
        "Dormer Schedule",
        (
            ("name", "Mark", "", "instance"),
            ("type", "Type", "", None),
            ("level", "Level", "", None),
            ("host", "Host", "", None),
            ("roof_type", "Roof Type", "", None),
            ("width_mm", "Width", "mm", "type"),
            ("front_height_mm", "Front Height", "mm", "type"),
            ("window", "Window", "", None),
        ),
    ),
    "room": (
        "Room Schedule",
        (
            ("number", "Number", "", "room"),
            ("name", "Name", "", "room"),
            ("level", "Level", "", None),
            ("perimeter", "Perimeter", "mm", None),
            ("area", "Area", "m²", None),
        ),
    ),
    # Revit's Material Takeoff: each wall's and floor's material layers (material_table).
    "material": (
        "Material Takeoff",
        (
            ("material", "Material", "", None),
            ("category", "Category", "", None),
            ("name", "Mark", "", None),
            ("area", "Area", "m²", None),
            ("volume", "Volume", "m³", None),
        ),
    ),
    # Revit's Area Schedule of the Gross Building area plan: a level's area to its exterior
    # walls' outer faces and its party walls' middles (tetragon.areas, area_table).
    "area": (
        "Area Schedule (Gross Building)",
        (
            ("level", "Level", "", None),
            ("area", "Area", "m²", None),
            ("note", "Note", "", None),
        ),
    ),
    # Revit's Sheet List: every sheet, a view printed alone or a sheet of several (sheet_table).
    "sheet": (
        "Sheet List",
        (
            ("number", "Sheet Number", "", None),
            ("name", "Sheet Name", "", None),
            ("revision", "Current Revision", "", None),
            ("date", "Current Revision Date", "", None),
            ("description", "Current Revision Description", "", None),
        ),
    ),
    # Vectorworks' plant schedule: the site's trees, hedges and lawns (plant_table).
    "plant": (
        "Plant Schedule",
        (
            ("plant", "Plant", "", None),
            ("form", "Form", "", None),
            ("height", "Height", "", None),
            ("spread", "Spread / Width", "", None),
            ("quantity", "Quantity", "", None),
        ),
    ),
}
# The categories a material takeoff counts, as Revit names them.
TAKEOFF = {
    "wall": "Walls", "slab": "Floors", "roof": "Roofs", "column": "Columns", "ceiling": "Ceilings"
}  # fmt: skip
# The fixture types Revit counts as Plumbing Fixtures.
PLUMBING = {"sink", "wc", "basin", "bath", "shower"}
# Summed under a schedule, as Revit's Calculate Totals does.
TOTALS = {"area", "length"}


def polygon_area(points):
    """A polygon's area by the shoelace formula, in the square of its units."""
    return abs(
        sum(
            a[0] * b[1] - b[0] * a[1]
            for a, b in zip(points, list(points[1:]) + [points[0]], strict=True)
        )
        / 2
    )


def perimeter(points):
    return sum(math.dist(a, b) for a, b in zip(points, list(points[1:]) + [points[0]], strict=True))


def available(project):
    """The schedules a project has something for: [(kind, title)], in SCHEDULES' order."""
    kinds = {e["kind"] for e in project["elements"]}
    if not _members(project, "fixture"):
        kinds.discard("fixture")
    if project.get("rooms"):
        kinds.add("room")
    if kinds & TAKEOFF.keys():
        kinds.add("material")
    if "wall" in kinds:
        kinds.add("area")
    if project.get("sheets") or any(d.get("sheet_number") for d in project.get("drawings", [])):
        kinds.add("sheet")
    if project.get("trees") or project.get("plantings"):
        kinds.add("plant")
    return [(kind, title) for kind, (title, _) in SCHEDULES.items() if kind in kinds]


def _value(project, record, key, levels, marks=None, by_id=None, openings_by_host=None):
    """A row's value of one field: a number in mm or m², or text. An unnamed window's or
    door's Mark is the one the sheets tag it with (`marks`, live.opening_marks), as Revit
    numbers them when they're placed."""
    kind = record.get("kind", "room")
    if key == "level":
        return levels.get(record["storey"], {}).get("name", record["storey"])
    if key == "type":
        return type_name(record)
    if key == "name":
        return record.get("name") or (marks or {}).get(record.get("id"), "")
    if key == "head":
        return record["sill_mm"] + record["height_mm"]
    if key == "length" and kind == "railing":
        from tetragon.railings import length

        return length(record)
    if key == "length":
        if kind == "wall" and record.get("arc_mm"):
            from tetragon.wall_arcs import length as wall_length

            return wall_length(record)
        return math.dist(record["start"], record["end"])
    if key == "risers":
        return sum(run["risers"] for run in record["runs"]) + sum(
            landing.get("winders", 0) for landing in record.get("landings", [])
        )
    if key == "window" and kind == "dormer":
        window = record.get("window")
        return f"{window['width_mm']:g} x {window['height_mm']:g}" if window else "None"
    if key == "perimeter":
        return perimeter(record["outline"])
    if key == "volume" and kind == "column":
        return column_section(record) * record["height_mm"] / 1e9
    if key == "area":
        if kind == "wall":
            from tetragon.wall_arcs import length as wall_length

            hosted = (
                openings_by_host.get(record["id"], ())
                if openings_by_host is not None
                else (
                    e
                    for e in project["elements"]
                    if e.get("host") == record["id"] and e["kind"] in ("window", "door")
                )
            )
            holes = sum(e["width_mm"] * e["height_mm"] for e in hosted)
            holes += sum(c["width_mm"] * c["height_mm"] for c in record.get("cuts", []))
            return (wall_length(record) * record["height_mm"] - holes) / 1e6
        holes = sum(polygon_area(hole) for hole in record.get("openings", []))
        return (polygon_area(record["outline"]) - holes) / 1e6
    if key == "host":
        # As Revit names a host: the wall's own name where it has one, else its id.
        host_id = record.get("host")
        host = (
            by_id.get(host_id)
            if by_id is not None
            else next((e for e in project["elements"] if e["id"] == host_id), None)
        )
        return (host or {}).get("name") or host_id
    return record.get(key)


def text(value, unit):
    """A value as Revit's schedules show it: lengths in whole mm, areas in m² to 2 places."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int | float):
        if unit in ("m²", "m³"):
            return f"{value:.2f} {unit}"
        return f"{round(value):d}"
    return str(value)


def _members(project, kind):
    if kind == "room":
        return list(project.get("rooms", []))
    if kind == "fixture":
        return [
            e for e in project["elements"] if e["kind"] == kind and e["fixture_type"] in PLUMBING
        ]
    # An older stair's treads and landings are floors by kind, and a stair by name.
    return [e for e in project["elements"] if e["kind"] == kind and stair_of(e["id"]) is None]


def table(project, kind, itemize=True):
    """A schedule: {"kind", "title", "itemize", "columns", "rows", "total"}. A column is {"key", "label",
    "unit", "edit"}; a row is {"ids", "cells" (text), "values", "count"}, by level (lowest
    first), then type, then mark. Without `itemize`, a row is a type and its count, as Revit's
    "Itemize every instance" off: a value its elements don't share is left blank."""
    if kind == "material":
        return material_table(project, itemize)
    if kind == "sheet":
        return sheet_table(project)
    if kind == "area":
        return area_table(project)
    if kind == "plant":
        return plant_table(project, itemize)
    title, fields = SCHEDULES[kind]
    columns = [{"key": k, "label": label, "unit": u, "edit": e} for k, label, u, e in fields]
    levels = {s["id"]: s for s in project["storeys"]}
    by_id = {e["id"]: e for e in project["elements"]}
    openings_by_host: dict[str, list[dict]] = {}
    for e in project["elements"]:
        if e["kind"] in ("window", "door") and e.get("host"):
            openings_by_host.setdefault(e["host"], []).append(e)
    members = _members(project, kind)
    marks = opening_marks(project) if kind in ("door", "window") else {}

    def order(record):
        level = levels.get(record["storey"], {}).get("elevation_mm", 0)
        kind_type = type_name(record) if kind != "room" else ""
        mark = _value(project, record, "name", levels, marks, by_id, openings_by_host)
        # Natural order, so W100 follows W99 as a schedule lists marks.
        natural = [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", mark)]
        return (level, kind_type, natural, record["id"])

    members.sort(key=order)
    groups = []
    if itemize or kind == "room":
        groups = [[record] for record in members]
    else:
        seen = set()
        for record in members:
            if record["id"] in seen:
                continue
            ids = set(all_instances(members, [record["id"]]))
            seen |= ids
            groups.append([m for m in members if m["id"] in ids])
    rows = []
    totals: dict[str, float] = {}
    for group in groups:
        values = []
        for column in columns:
            ck = column["key"]
            each = [_value(project, r, ck, levels, marks, by_id, openings_by_host) for r in group]
            if ck in TOTALS:
                totals[ck] = totals.get(ck, 0.0) + sum(each)
            same = all(_close(v, each[0]) for v in each)
            values.append(each[0] if same else None)
        rows.append(
            {
                "ids": [r["id"] for r in group],
                "values": values,
                "cells": [text(v, c["unit"]) for v, c in zip(values, columns, strict=True)],
                "count": len(group),
            }
        )
    total = f"Grand total: {len(members)}"
    for column in columns:
        if column["key"] in TOTALS:
            summed = totals.get(column["key"], 0.0)
            total += f"   {column['label']}: {text(summed, column['unit'])}"
    itemize = itemize or kind == "room"
    return {
        "kind": kind,
        "title": title,
        "itemize": itemize,
        "columns": columns,
        "rows": rows,
        "total": total,
    }


def layers_of(record):
    """An element's materials and their thickness in it: [(material, mm)] in layer order, a
    material's layers together (a brick cavity wall's two leaves); the element's own material
    and thickness where it has no layers."""
    if not record.get("layers"):
        return [(record.get("material") or "Unspecified", record["thickness_mm"])]
    out = {}
    for layer in record["layers"]:
        out[layer["material"]] = out.get(layer["material"], 0) + layer["thickness_mm"]
    return list(out.items())


def column_section(record):
    """A column's cross-section in mm²: its width by its depth, or a round one's circle."""
    if record.get("profile") == "round":
        return math.pi * (record["width_mm"] / 2) ** 2
    return record["width_mm"] * record["depth_mm"]


def column_area(record):
    """A column's area in m² as Revit's takeoff measures it: its sides, round its section up
    its height."""
    if record.get("profile") == "round":
        around = math.pi * record["width_mm"]
    else:
        around = 2 * (record["width_mm"] + record["depth_mm"])
    return around * record["height_mm"] / 1e6


def roof_area(record):
    """A roof's area in m² as Revit's takeoff measures it, its sloped top: each slope's plan
    area, out to the eaves' overhang, over the cosine of its pitch, and a mansard's or a
    cut-off roof's slopes (an outline roof's `profile`) each at their own, cut where the slope
    changes as the builder cuts them. Dormer and skylight openings aren't taken off."""
    overhang = float(record.get("overhang_mm") or 0)
    rise = math.hypot(1, math.tan(math.radians(record["pitch_deg"])))
    if record["roof_type"] != "outline":
        plan = (record["length_mm"] + 2 * overhang) * (record["width_mm"] + 2 * overhang)
        return plan * (1 if record["roof_type"] == "flat" else rise) / 1e6
    from tetragon.geometry2d import offset_ring
    from tetragon.roof_skeleton import bands, skeleton

    points = offset_ring([(float(x), float(y)) for x, y in record["outline"]], overhang)
    knees = [(0.0, 0.0), *((float(r), float(z)) for r, z in record.get("profile", []))]
    gables = set(record.get("gable_edges", []))
    facets = skeleton(points, [0.0 if i in gables else 1.0 for i in range(len(points))])
    if len(knees) == 1 or facets is None:
        # One pitch: every slope's area is its plan over the same cosine. (A roof whose facets
        # can't be worked out doesn't build either.)
        return polygon_area(points) * rise / 1e6
    cuts = [t for t, _ in knees[1:]]
    slopes = [(z1 - z0) / (t1 - t0) for (t0, z0), (t1, z1) in zip(knees, knees[1:], strict=False)]
    slopes.append(math.tan(math.radians(record["pitch_deg"])))
    total = 0.0
    for i, facet in facets.items():
        # Each point's sweep time is its distance from its eave's line, less the overhang, as
        # the builder takes it (tetragon.freecad_native.outline_roof_shape).
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % len(points)]
        length = math.hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        timed = [(x, y, max(0.0, -uy * (x - x1) + ux * (y - y1)) - overhang) for x, y, _ in facet]
        for band in bands(timed, cuts):
            middle = sum(t for *_, t in band) / len(band)
            slope = slopes[sum(1 for cut in cuts if cut < middle)]
            total += polygon_area([(x, y) for x, y, _ in band]) * math.hypot(1, slope)
    return total / 1e6


def material_table(project, itemize=False):
    """Revit's Material Takeoff of the project's walls, floors, roofs and columns: a row per
    material and category, its area (the element's, net of openings; a roof's sloped,
    `roof_area`; a column's sides, `column_area`) and volume summed; itemized, a row per
    element's layer. Totalled by volume: a layered wall's area is each layer's."""
    title, fields = SCHEDULES["material"]
    columns = [{"key": k, "label": label, "unit": u, "edit": e} for k, label, u, e in fields]
    levels = {s["id"]: s for s in project["storeys"]}
    items = []
    for record in project["elements"]:
        if record["kind"] not in TAKEOFF or stair_of(record["id"]) is not None:
            continue
        level = levels.get(record["storey"], {}).get("elevation_mm", 0)
        if record["kind"] == "column":
            items.append(
                {"material": record.get("material") or "Unspecified", "category": "Columns",
                 "record": record, "area": column_area(record),
                 "volume": column_section(record) * record["height_mm"] / 1e9,
                 "order": (level, record.get("name") or "", record["id"])}
            )  # fmt: skip
            continue
        if record["kind"] == "wall" and record.get("stack"):
            # A stacked wall's parts, each its own materials over its own net area.
            from tetragon.stacked_walls import part_areas, part_record

            hosted = [e for e in project["elements"]
                      if e.get("host") == record["id"] and e["kind"] in ("window", "door")]  # fmt: skip
            for part, area in part_areas(record, hosted):
                for material, thickness in layers_of(part_record(record, part)):
                    items.append(
                        {"material": material, "category": TAKEOFF["wall"], "record": record,
                         "area": area / 1e6, "volume": area / 1e6 * thickness / 1000,
                         "order": (level, record.get("name") or "", record["id"])}
                    )  # fmt: skip
            continue
        if record["kind"] == "roof":
            area = roof_area(record)
        else:
            area = _value(project, record, "area", levels)
        for material, thickness in layers_of(record):
            items.append(
                {"material": material, "category": TAKEOFF[record["kind"]], "record": record,
                 "area": area, "volume": area * thickness / 1000,
                 "order": (level, record.get("name") or "", record["id"])}
            )  # fmt: skip
    items.sort(key=lambda i: (i["material"].casefold(), i["category"], i["order"]))
    if itemize:
        groups = [[item] for item in items]
    else:
        keyed = {}
        for item in items:
            keyed.setdefault((item["material"], item["category"]), []).append(item)
        groups = list(keyed.values())
    rows = []
    for group in groups:
        first = group[0]
        mark = (first["record"].get("name") or first["record"]["id"]) if itemize else None
        values = [first["material"], first["category"], mark,
                  sum(i["area"] for i in group), sum(i["volume"] for i in group)]  # fmt: skip
        rows.append(
            {
                "ids": sorted({i["record"]["id"] for i in group}),
                "values": values,
                "cells": [text(v, c["unit"]) for v, c in zip(values, columns, strict=True)],
                "count": len(group),
            }
        )
    volume = sum(i["volume"] for i in items)
    return {
        "kind": "material",
        "title": title,
        "itemize": itemize,
        "columns": columns,
        "rows": rows,
        "total": f"Grand total: {len(items)}   Volume: {text(volume, 'm³')}",
    }


def area_table(project):
    """Revit's Area Schedule (Gross Building): a row per level with walls, lowest first, its
    gross area (tetragon.areas), or none where its exterior walls don't close a loop, the note
    naming them; totalled over the levels measured."""
    from tetragon.areas import gross_areas

    title, fields = SCHEDULES["area"]
    columns = [{"key": k, "label": label, "unit": u, "edit": e} for k, label, u, e in fields]
    rows = []
    for level in gross_areas(project):
        loose = level["loose"]
        if level["area_m2"] is None:
            note = (
                "Exterior walls don't close: "
                + ", ".join(loose[:4])
                + ("…" if len(loose) > 4 else "")
            )
        else:
            note = f"{len(loose)} exterior walls in no loop" if loose else ""
        values = [level["name"], level["area_m2"], note]
        rows.append(
            {
                "ids": [level["storey"]],
                "values": values,
                "cells": [text(v, c["unit"]) for v, c in zip(values, columns, strict=True)],
                "count": 1,
            }
        )
    measured = sum(r["values"][1] for r in rows if r["values"][1] is not None)
    return {
        "kind": "area",
        "title": title,
        "itemize": True,
        "columns": columns,
        "rows": rows,
        "total": f"Grand total: {len(rows)}   Area: {text(measured, 'm²')}",
    }


# The species tetragon.landscape draws, as a plant schedule names them.
PLANT_NAMES = {
    "deciduous": "Deciduous tree", "linden": "Tilia (linden)", "elm": "Ulmus (elm)",
    "plane": "Platanus (plane)", "birch": "Betula (birch)", "blossom": "Prunus (flowering cherry)",
}  # fmt: skip


def plant_table(project, itemize=False):
    """Vectorworks' plant schedule: the site's trees (tetragon.landscape), a row per species and
    size with its count (or per tree with `itemize`), then its hedges (their length) and lawns
    (their area), each a row per size."""
    title, fields = SCHEDULES["plant"]
    columns = [{"key": k, "label": label, "unit": u, "edit": e} for k, label, u, e in fields]
    groups = {}
    for tree in project.get("trees", []):
        species = tree.get("species", "deciduous")
        key = ("tree", tree["id"]) if itemize else ("tree", species,
                                                    tree["crown_radius_mm"], tree["height_mm"])  # fmt: skip
        group = groups.setdefault(key, {"ids": [], "record": tree})
        group["ids"].append(tree["id"])
    for planting in project.get("plantings", []):
        if planting["kind"] == "hedge":
            key = ("hedge", planting["id"]) if itemize else (
                "hedge", planting["width_mm"], planting["height_mm"])  # fmt: skip
        else:
            key = ("lawn", planting["id"]) if itemize else ("lawn",)
        group = groups.setdefault(key, {"ids": [], "record": planting, "amount": 0.0})
        group["ids"].append(planting["id"])
        pts = planting["points"]
        if planting["kind"] == "hedge":
            group["amount"] += sum(math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False))
        else:
            group["amount"] += polygon_area(pts) / 1e6
    rows = []
    order = {"tree": 0, "hedge": 1, "lawn": 2}
    for key, group in sorted(groups.items(), key=lambda kv: (order[kv[0][0]], str(kv[0][1:]))):
        record, form = group["record"], key[0]
        if form == "tree":
            values = [PLANT_NAMES.get(record.get("species"), record.get("species", "")), "Tree",
                      f"{record['height_mm'] / 1000:.1f} m",
                      f"{2 * record['crown_radius_mm'] / 1000:.1f} m", str(len(group["ids"]))]  # fmt: skip
        elif form == "hedge":
            values = ["Hedge", "Hedge", f"{record['height_mm'] / 1000:.1f} m",
                      f"{record['width_mm'] / 1000:.1f} m", f"{group['amount'] / 1000:.1f} m"]  # fmt: skip
        else:
            values = ["Lawn", "Lawn", "", "", f"{group['amount']:.2f} m²"]
        rows.append({"ids": group["ids"], "values": values, "cells": values,
                     "count": len(group["ids"])})  # fmt: skip
    trees = len(project.get("trees", []))
    return {"kind": "plant", "title": title, "itemize": itemize, "columns": columns,
            "rows": rows, "total": f"Trees: {trees}"}  # fmt: skip


def sheet_table(project):
    """Revit's Sheet List: a row per sheet in number order, a sheet of several views and each
    view numbered to print alone, with its current revision (tetragon.revisions: the latest
    on it, or its own label) and that revision's date and description."""
    from tetragon.revisions import current, on_sheet

    title, fields = SCHEDULES["sheet"]
    columns = [{"key": k, "label": label, "unit": u, "edit": e} for k, label, u, e in fields]
    revisions = {r["number"]: r for r in project.get("revisions", [])}
    sheets = [
        (s["number"], s["name"], s, on_sheet(project, sheet=s)) for s in project.get("sheets", [])
    ]
    sheets += [
        (d["sheet_number"], d["title"], d, on_sheet(project, drawing=d))
        for d in project.get("drawings", [])
        if d.get("sheet_number")
    ]
    rows = []
    for number, name, record, listed in sorted(sheets, key=lambda s: s[0].casefold()):
        label = current(listed, record.get("revision_label", ""))
        revision = revisions.get(label, {})
        values = [number, name, label, revision.get("date", ""), revision.get("description", "")]
        rows.append(
            {
                "ids": [record["id"]],
                "values": values,
                "cells": [text(v, c["unit"]) for v, c in zip(values, columns, strict=True)],
                "count": 1,
            }
        )
    return {
        "kind": "sheet",
        "title": title,
        "itemize": True,
        "columns": columns,
        "rows": rows,
        "total": f"Grand total: {len(rows)}",
    }


def _close(a, b):
    if isinstance(a, int | float) and isinstance(b, int | float):
        return abs(a - b) < 1e-3
    return a == b


def number(text_value, label):
    """A typed number, as Revit takes it: "1 200", "1200,5" and "1200 mm" all read."""
    cleaned = text_value.replace("mm", "").replace(" ", "").replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        raise ValueError(f"{label}: enter a number") from None
    if not math.isfinite(value):
        raise ValueError(f"{label}: enter a number")
    return value


def edited(project, kind, ids, key, typed):
    """What typing `typed` into a schedule's cell saves: {"elements": records, "rooms":
    records}. A type's value goes to every element of the type, as in Revit; a ValueError if
    the cell can't be edited or the text isn't a value."""
    column = next((c for c in SCHEDULES[kind][1] if c[0] == key), None)
    if column is None or column[3] is None:
        raise ValueError(f"{SCHEDULES[kind][0]}: that cell can't be edited")
    _, label, unit, scope = column
    if unit:
        value = number(typed, label)
        # An offset from the level may be 0 or below it (a column's base); a sill 0; a size not.
        if key != "base_mm" and (value < 0 or (value == 0 and key != "sill_mm")):
            raise ValueError(f"{label}: enter a value above 0")
    else:
        value = typed.strip()
    ids = set(ids)
    if scope == "room":
        if not value and key == "name":
            raise ValueError("A room needs a name")
        rooms = [dict(r, **{key: value}) for r in project.get("rooms", []) if r["id"] in ids]
        return {"elements": [], "rooms": rooms}
    members = _members(project, kind)
    if scope == "type":
        ids = set(all_instances(members, list(ids)))
    out = []
    for record in members:
        if record["id"] not in ids:
            continue
        record = dict(record)
        if key == "head":
            record["sill_mm"] = value - record["height_mm"]
            if record["sill_mm"] < 0:
                raise ValueError(f"Head Height: {record['id']} is {record['height_mm']:g} tall")
        elif key == "name":
            record["name"] = value
        else:
            record[key] = value
        out.append(record)
    return {"elements": out, "rooms": []}


def _cell(value, unit):
    """A value as a CSV cell: lengths in whole mm, areas in m² to 2 places, blank for none."""
    if value is None:
        return ""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return round(value, 2) if unit in ("m²", "m³") else round(value)
    return value


def delimited(schedule):
    """A schedule as CSV text, its title, header, rows and total, as Revit exports one."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([schedule["title"]])
    header = [c["label"] + (f" ({c['unit']})" if c["unit"] else "") for c in schedule["columns"]]
    itemized = schedule["itemize"]
    writer.writerow(header + ([] if itemized else ["Count"]))
    for row in schedule["rows"]:
        cells = [
            _cell(v, c["unit"]) for v, c in zip(row["values"], schedule["columns"], strict=True)
        ]
        writer.writerow(cells + ([] if itemized else [row["count"]]))
    writer.writerow([schedule["total"]])
    return buffer.getvalue()


# ---------------------------------------------------------------- reading schedules a page at a time

MAX_ROWS = 1000


def scheduled(project, phase="new", design=None):
    """The project (a dict) its schedules count, as a package writes them: one design (the
    main model and each option set's primary option, or the option `design` {set id: option
    id} chooses), in a phase: "new" the proposal (what stands at its end), "existing" the
    building as it stood. A project without phases has one state."""
    from tetragon import design_options, phasing

    if phase not in ("new", "existing"):
        raise ValueError("A schedule's phase is new (the proposal) or existing")
    everything = design_options.state(project, design)
    if phase == "existing" and phasing.phased(everything):
        return phasing.state(everything, "existing")
    return phasing.proposal(everything)


def listed(project, phase="new", design=None):
    """The schedules the project has something for: [{kind, title, rows}]."""
    data = scheduled(project, phase, design)
    return [
        {"kind": kind, "title": title, "rows": len(table(data, kind)["rows"])}
        for kind, title in available(data)
    ]


def page(project, kind, itemize=True, phase="new", design=None, cursor=None, limit=200,
         csv_text=False):  # fmt: skip
    """One schedule, `limit` (1-1000) rows at a time from `cursor` (the next_cursor of the
    page before; refused once the project has changed): {kind, title, itemize, columns,
    rows, total (Revit's Grand total line, over every row), row_count, next_cursor}, or
    with `csv_text` the page as CSV (title, header, its rows, the total) under "csv" in place
    of columns and rows."""
    kinds = [k for k in SCHEDULES]
    if kind not in kinds:
        raise ValueError(f"Unknown schedule {kind}; use {', '.join(kinds)}")
    data = scheduled(project, phase, design)
    schedule = table(data, kind, itemize)
    revision = project.get("revision", 0)
    design_tag = ",".join(f"{k}={v}" for k, v in sorted(design.items())) if design else ""
    key = f"{kind}-{'items' if itemize else 'types'}-{phase}" + (
        f"-{design_tag}" if design_tag else ""
    )
    start = 0
    if cursor:
        try:
            at, offset, query = cursor.split(":")
            at, start = int(at), max(0, int(offset))
        except ValueError:
            raise ValueError("Invalid cursor; pass next_cursor from the previous page") from None
        if at != revision:
            raise ValueError(
                f"The project changed since this cursor (revision {at}, now {revision}); "
                "start again without a cursor"
            )
        if query != key:
            raise ValueError("This cursor belongs to another schedule; pass the same arguments")
    limit = max(1, min(int(limit), MAX_ROWS))
    rows = schedule["rows"][start : start + limit]
    end = start + len(rows)
    out = {
        "kind": schedule["kind"],
        "title": schedule["title"],
        "itemize": schedule["itemize"],
        "columns": schedule["columns"],
        "rows": rows,
        "total": schedule["total"],
        "row_count": len(schedule["rows"]),
        "next_cursor": f"{revision}:{end}:{key}" if end < len(schedule["rows"]) else None,
    }
    if csv_text:
        out["csv"] = delimited({**schedule, "rows": rows})
        del out["columns"], out["rows"]
    return out
