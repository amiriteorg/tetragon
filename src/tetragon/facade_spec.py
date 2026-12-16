"""Declarative facades (docs/quality-and-speed.md, "Any agent gets the same quality" 3; the MCP
audit's P3): a facade described as bays and, storey by storey, the openings in them, compiled
into hosted windows and doors in one batch. An agent states the rhythm it read from the photos
(bays counted, fag by fag) and the sizes; Tetragon places every opening, aligned from storey
to storey, and refuses what doesn't fit. A reviewer checks the short spec against the photos
instead of dozens of records.

The facade's walls are its walls on each storey (one each), straight. The bays run along the
first: `bays` equal bays between the margins, or their widths, centred on the wall. Every bay's
middle is carried onto each storey's wall square to it, so openings stand over one another even
where the walls differ in length or run the other way.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PIER_MM = 100.0  # the least wall left either side of an opening in its bay


class Row(BaseModel):
    """The openings of one storey's bays: a window or door of a size, in every bay or those
    listed. `like`: an element whose type (frames, divisions, family) the openings copy, as
    Revit's Create Similar; `fields`: other opening fields (columns, rows, head_arch, ...)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: Literal["window", "door", "none"] = "window"
    width_mm: Annotated[float, Field(gt=0, le=10000)] = 1200
    height_mm: Annotated[float, Field(gt=0, le=10000)] = 1500
    sill_mm: Annotated[float, Field(ge=0, le=10000)] | None = None  # window 900, door 0
    bays: list[Annotated[int, Field(ge=0)]] | None = Field(default=None, max_length=60)
    like: str | None = None
    fields: dict[str, Any] = Field(default_factory=dict)


class FacadeSpec(BaseModel):
    """A facade: its walls (one per storey), its bays and each storey's openings. `storeys`
    {storey id: [rows]}: the first row naming a bay sets it (a door in bay 2, windows in the
    rest: the door's row first)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    walls: list[str] = Field(min_length=1, max_length=30)
    bays: (
        Annotated[int, Field(ge=1, le=60)]
        | Annotated[list[Annotated[float, Field(gt=0)]], Field(min_length=1, max_length=60)]
    )
    margin_mm: Annotated[float, Field(ge=0, le=20000)] = 0
    storeys: dict[str, list[Row]] = Field(min_length=1)
    replace: bool = False


def _straight(wall):
    if wall.get("arc_mm"):
        raise ValueError(f"{wall['id']} is curved: a facade spec lays bays on straight walls")
    if wall.get("curtain") is not None:
        raise ValueError(f"{wall['id']} is a curtain wall: use curtain grid panels and doors")
    (ax, ay), (bx, by) = wall["start"][:2], wall["end"][:2]
    length = math.hypot(bx - ax, by - ay)
    if length < 1:
        raise ValueError(f"{wall['id']} has no length")
    return (ax, ay), ((bx - ax) / length, (by - ay) / length), length


def bay_middles(wall, bays, margin_mm):
    """The plan points of the bays' middles along a wall, and the bays' widths."""
    start, (ux, uy), length = _straight(wall)
    if isinstance(bays, int):
        inner = length - 2 * margin_mm
        if inner <= 0:
            raise ValueError(f"The margins leave no wall for bays on {wall['id']}")
        widths = [inner / bays] * bays
        first = margin_mm
    else:
        widths = [float(w) for w in bays]
        first = (length - sum(widths)) / 2
        if first < 0:
            raise ValueError(f"The bays ({sum(widths):.0f} mm) are longer than {wall['id']} "
                             f"({length:.0f} mm)")  # fmt: skip
    middles, along = [], first
    for width in widths:
        t = along + width / 2
        middles.append((start[0] + ux * t, start[1] + uy * t))
        along += width
    return middles, widths


def compiled(project, spec):
    """The facade `spec` (FacadeSpec or its dict) as records: {"elements": new openings,
    "remove": the walls' openings it replaces, "bays": [{"width_mm", "middle"}]}. A ValueError
    says what doesn't fit."""
    from tetragon.placing import new_id, type_values

    spec = FacadeSpec.model_validate(spec)
    elements = project["elements"]
    by_id = {e["id"]: e for e in elements}
    walls = []
    for wall_id in spec.walls:
        wall = by_id.get(wall_id)
        if wall is None or wall["kind"] != "wall":
            raise ValueError(f"{wall_id} is not a wall of the project")
        walls.append(wall)
    storeys = [w["storey"] for w in walls]
    if len(set(storeys)) != len(storeys):
        raise ValueError("A facade spec names one wall per storey")
    unknown = set(spec.storeys) - set(storeys)
    if unknown:
        raise ValueError(f"No wall of the facade stands on {', '.join(sorted(unknown))}")
    middles, widths = bay_middles(walls[0], spec.bays, spec.margin_mm)
    hosted = {w["id"]: [e for e in elements if e.get("host") == w["id"]
                        and e["kind"] in ("window", "door")] for w in walls}  # fmt: skip
    remove = [e["id"] for w in walls for e in hosted[w["id"]]] if spec.replace else []
    made = []
    for wall in walls:
        rows = spec.storeys.get(wall["storey"], [])
        if not rows:
            continue
        start, (ux, uy), length = _straight(wall)
        chosen = {}
        for row in rows:
            for bay in row.bays if row.bays is not None else range(len(widths)):
                if bay >= len(widths):
                    raise ValueError(f"There is no bay {bay}: the facade has {len(widths)}")
                chosen.setdefault(bay, row)
        for bay in sorted(chosen):
            row = chosen[bay]
            if row.kind == "none":
                continue
            if row.width_mm > widths[bay] - 2 * PIER_MM:
                raise ValueError(f"A {row.width_mm:.0f} mm {row.kind} doesn't fit bay {bay} "
                                 f"({widths[bay]:.0f} mm) with {PIER_MM:.0f} mm either side")  # fmt: skip
            mx, my = middles[bay]
            centre = (mx - start[0]) * ux + (my - start[1]) * uy  # along this wall
            offset = round(centre - row.width_mm / 2, 1)
            if offset < 0 or offset + row.width_mm > length + 1e-6:
                raise ValueError(f"Bay {bay} falls off {wall['id']}")
            template = by_id.get(row.like) if row.like else None
            if row.like and (template is None or template["kind"] != row.kind):
                raise ValueError(f"{row.like} is no {row.kind} to copy")
            sill = row.sill_mm if row.sill_mm is not None else (900.0 if row.kind == "window"
                                                                  else 0.0)  # fmt: skip
            record = {
                **type_values(template, row.kind),
                **row.fields,
                "kind": row.kind,
                "id": new_id([*elements, *made], row.kind),
                "storey": wall["storey"],
                "host": wall["id"],
                "offset_mm": round(offset, 1),
                "width_mm": row.width_mm,
                "height_mm": row.height_mm,
                "sill_mm": sill,
            }
            for other in hosted[wall["id"]] if not spec.replace else []:
                if (other["offset_mm"] < offset + row.width_mm
                        and offset < other["offset_mm"] + other["width_mm"]):  # fmt: skip
                    raise ValueError(f"Bay {bay} on {wall['id']} meets {other['id']}: pass "
                                     "replace=true to replace the wall's openings")  # fmt: skip
            made.append(record)
    return {
        "elements": made,
        "remove": remove,
        "bays": [
            {"width_mm": round(w, 1), "middle": [round(m[0], 1), round(m[1], 1)]}
            for w, m in zip(widths, middles, strict=True)
        ],  # fmt: skip
    }
