"""Revit's schedules (View › Schedules › Schedule/Quantities) of a Tetragon project: its doors,
windows, walls, floors, stairs, dormers and rooms as tables, worked out from the project's records.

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
            ("name", "Name", "", "room"),
            ("level", "Level", "", None),
            ("perimeter", "Perimeter", "mm", None),
            ("area", "Area", "m²", None),
        ),
    ),
}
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
    if project.get("rooms"):
        kinds.add("room")
    return [(kind, title) for kind, (title, _) in SCHEDULES.items() if kind in kinds]


def _value(project, record, key, levels):
    """A row's value of one field: a number in mm or m², or text."""
    kind = record.get("kind", "room")
    if key == "level":
        return levels.get(record["storey"], {}).get("name", record["storey"])
    if key == "type":
        return type_name(record)
    if key == "name":
        return record.get("name") or ""
    if key == "head":
        return record["sill_mm"] + record["height_mm"]
    if key == "length":
        return math.dist(record["start"], record["end"])
    if key == "risers":
        return sum(run["risers"] for run in record["runs"])
    if key == "window" and kind == "dormer":
        window = record.get("window")
        return f"{window['width_mm']:g} x {window['height_mm']:g}" if window else "None"
    if key == "perimeter":
        return perimeter(record["outline"])
    if key == "area":
        if kind == "wall":
            holes = sum(
                e["width_mm"] * e["height_mm"]
                for e in project["elements"]
                if e.get("host") == record["id"] and e["kind"] in ("window", "door")
            )
            return (math.dist(record["start"], record["end"]) * record["height_mm"] - holes) / 1e6
        holes = sum(polygon_area(hole) for hole in record.get("openings", []))
        return (polygon_area(record["outline"]) - holes) / 1e6
    return record.get(key)


def text(value, unit):
    """A value as Revit's schedules show it: lengths in whole mm, areas in m² to 2 places."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int | float):
        return f"{value:.2f} m²" if unit == "m²" else f"{round(value):d}"
    return str(value)


def _members(project, kind):
    if kind == "room":
        return list(project.get("rooms", []))
    # An older stair's treads and landings are floors by kind, and a stair by name.
    return [e for e in project["elements"] if e["kind"] == kind and stair_of(e["id"]) is None]


def table(project, kind, itemize=True):
    """A schedule: {"kind", "title", "itemize", "columns", "rows", "total"}. A column is {"key", "label",
    "unit", "edit"}; a row is {"ids", "cells" (text), "values", "count"}, by level (lowest
    first), then type, then mark. Without `itemize`, a row is a type and its count, as Revit's
    "Itemize every instance" off: a value its elements don't share is left blank."""
    title, fields = SCHEDULES[kind]
    columns = [{"key": k, "label": label, "unit": u, "edit": e} for k, label, u, e in fields]
    levels = {s["id"]: s for s in project["storeys"]}
    members = _members(project, kind)

    def order(record):
        level = levels.get(record["storey"], {}).get("elevation_mm", 0)
        kind_type = type_name(record) if kind != "room" else ""
        return (level, kind_type, record.get("name") or "", record["id"])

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
    for group in groups:
        values = []
        for column in columns:
            each = [_value(project, r, column["key"], levels) for r in group]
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
            summed = sum(_value(project, r, column["key"], levels) for r in members)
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
        if value < 0 or (value == 0 and key != "sill_mm"):
            raise ValueError(f"{label}: enter a value above 0")
    else:
        value = typed.strip()
    ids = set(ids)
    if scope == "room":
        if not value:
            raise ValueError("A room needs a name")
        rooms = [dict(r, name=value) for r in project.get("rooms", []) if r["id"] in ids]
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
        return round(value, 2) if unit == "m²" else round(value)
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
