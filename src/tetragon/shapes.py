"""What a record of each element kind takes, in a line a language model can follow.

The whole JSON schema of a kind is a few KB and an MCP resource, which many clients never show
their model. `shape` says the same in a line, made from the record itself: the batch tool's
description carries the common kinds', and a refused record's error carries its own kind's.
"""

from __future__ import annotations

import types
from typing import Annotated, Literal, Union, get_args, get_origin

from pydantic import BaseModel
from pydantic_core import PydanticUndefined

from tetragon.models import Coordinate, Element, ElementBase, Point2, Point3

# Every kind an element can be, by the record it takes.
KINDS = {
    kind: record
    for record in get_args(get_args(Element)[0])
    for kind in get_args(record.model_fields["kind"].annotation)
}

# The optional fields worth knowing before the first try. An error lists them all.
COMMON = {
    "wall": ("thickness_mm", "base_mm", "material"),
    "window": ("sill_mm", "columns", "rows"),
    "door": ("leaves", "hinge", "swing"),
    "slab": ("thickness_mm", "base_mm"),
    "roof": ("origin", "pitch_deg", "roof_type", "overhang_mm", "thickness_mm", "outline"),
}
# What the names alone don't say.
NOTES = {
    "wall": "start and end are the ends of its centre line; x runs east and y north, so a "
    "building's south wall has its lowest y",
    "window": "host is its wall's id; offset_mm runs along the wall from its start to the "
    "window's near edge, or \"center\" for the middle of the wall; sill_mm from the wall's base",
    "door": "host is its wall's id; offset_mm runs along the wall from its start to the door's "
    'near edge, or "center" for the middle of the wall',
    "slab": "its top is at base_mm + thickness_mm, so a floor level with its storey has "
    "base_mm = -thickness_mm",
    "roof": "it takes no host; origin is the corner of its footprint, length_mm runs along x and "
    "width_mm along y from there; eaves_mm is the height of its top at the footprint's edge "
    "above the storey, so walls' height + thickness_mm / cos(pitch_deg) sits it on them; a gable's "
    "ridge runs along length_mm",
    "dormer": "host is its roof's id",
}


def _values(annotation) -> str:
    """The form of a value, where its name doesn't say it: "[x, y]", "gable|hip"."""
    if get_origin(annotation) is Annotated:
        return _values(get_args(annotation)[0])
    if annotation == Point2:
        return "[x, y]"
    if annotation == Point3:
        return "[x, y, z]"
    if get_origin(annotation) is Literal:
        return "|".join(str(v) for v in get_args(annotation))
    if get_origin(annotation) in (Union, types.UnionType):
        return _values(next(a for a in get_args(annotation) if a is not type(None)))
    if get_origin(annotation) is list:
        inner = _values(get_args(annotation)[0])
        return f"[{inner}, ...]" if inner else "[...]"
    if annotation is Coordinate or annotation in (int, float, str):
        return ""
    if annotation is bool:
        return "true|false"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        needed = [n for n, f in annotation.model_fields.items() if f.is_required()]
        return "{" + ", ".join(needed or annotation.model_fields) + "}"
    return ""


def _field(name, field) -> str:
    form = _values(field.annotation)
    text = f"{name} {form}" if form else name
    default = field.default
    if default is PydanticUndefined or default is None or default == "" or default is False:
        return text
    return f"{text} (default {list(default) if isinstance(default, tuple) else default})"


def shape(kind: str, *, brief: bool = False) -> str:
    """One kind's record in a line: what it needs, what it may have and what the names leave
    out. `brief` keeps the common optional fields."""
    fields = KINDS[kind].model_fields
    needs = ["id", "kind", *(n for n, f in fields.items() if f.is_required() and n != "id")]
    if brief:
        may = COMMON.get(kind, ())
    else:
        may = [n for n in fields if n not in needs and n not in ElementBase.model_fields]
        may += ["name", "material"]
    text = f"{kind} needs {', '.join(n if n == 'kind' else _field(n, fields[n]) for n in needs)}"
    if may:
        text += f"; may have {', '.join(_field(n, fields[n]) for n in may)}"
    if note := NOTES.get(kind):
        text += f"; {note}"
    return text + "."


# A point in plan as pydantic writes it. It stands in nearly every tool.
_POINT = {
    "maxItems": 2,
    "minItems": 2,
    "prefixItems": [{"maximum": 1e6, "minimum": -1e6, "type": "number"}] * 2,
    "type": "array",
}


def compact_schema(schema: dict) -> dict:
    """The same JSON schema in fewer words: without the titles pydantic makes of the names, and
    with the plan point defined once. It accepts exactly what the long one does."""
    points = 0

    def walk(node):
        nonlocal points
        if isinstance(node, list):
            return [walk(item) for item in node]
        if not isinstance(node, dict):
            return node
        if node == _POINT and "Point" not in schema.get("$defs", {}):
            points += 1
            return {"$ref": "#/$defs/Point"}
        return {
            key: value if key in ("default", "const", "enum", "examples") else walk(value)
            for key, value in node.items()
            if not (key == "title" and isinstance(value, str))
        }

    out = walk({k: v for k, v in schema.items() if k != "$defs"})
    defs = {name: walk(node) for name, node in schema.get("$defs", {}).items()}
    if points:
        defs["Point"] = {**_POINT, "description": "[x, y] in plan, mm"}
    return {**({"$defs": defs} if defs else {}), **out}


def element_guide() -> str:
    """The common kinds, for the batch tool's description."""
    return " ".join(shape(kind, brief=True).capitalize() for kind in COMMON)
