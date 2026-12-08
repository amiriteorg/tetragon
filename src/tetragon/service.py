"""The same transactional operations back the CLI and MCP tools."""

import hashlib
import json
import math
import os
import re
import statistics
import tempfile
from pathlib import Path
from uuid import UUID

from tetragon.config import Settings
from tetragon.engine import build
from tetragon.google_maps import GoogleMaps
from tetragon.models import (
    Calibration,
    Drawing,
    DrawingAnnotation,
    Evidence,
    Opening,
    Project,
    Roof,
    Site,
    Slab,
    Storey,
    Wall,
    validate_polygon,
)
from tetragon.providers import DanishData, ProviderError
from tetragon.storage import ConflictError, Workspace, atomic_json, contained

ATTRIBUTION = "Indeholder data fra Styrelsen for Dataforsyning og Infrastruktur / Datafordeler"
DIRECTIONS = ("north", "east", "south", "west", "nadir")
SLAB_MM = 200
ROOF_MM = 200  # Roof.thickness_mm's default, which outline_project's roofs keep
# BBR code lists (byg021, byg032, byg033). Unlisted codes are reported as "BBR code N".
BBR_USE = {
    "110": "Stuehus til landbrugsejendom",
    "120": "Fritliggende enfamiliehus",
    "121": "Sammenbygget enfamiliehus",
    "122": "Fritliggende enfamiliehus i tæt-lav bebyggelse",
    "130": "Række-, kæde- eller dobbelthus",
    "131": "Række-, kæde- og klyngehus",
    "132": "Dobbelthus",
    "140": "Etagebolig-bygning, flerfamiliehus eller to-familiehus",
    "150": "Kollegium",
    "160": "Boligbygning til døgninstitution",
    "185": "Anneks i tilknytning til helårsbolig",
    "190": "Anden bygning til helårsbeboelse",
    "321": "Bygning til kontor",
    "322": "Bygning til detailhandel",
    "323": "Bygning til lager",
    "510": "Sommerhus",
    "540": "Kolonihavehus",
    "585": "Anneks i tilknytning til fritids- og sommerhus",
    "910": "Garage",
    "920": "Carport",
    "930": "Udhus",
    "940": "Drivhus",
    "950": "Fritliggende overdækning",
    "960": "Fritliggende udestue",
    "970": "Tiloversbleven landbrugsbygning",
    "990": "Faldefærdig bygning",
    "999": "Ukendt bygning",
}
BBR_WALL = {
    "1": "Mursten (tegl, kalksten, cementsten)",
    "2": "Letbetonsten",
    "3": "Fibercement, herunder asbest",
    "4": "Bindingsværk",
    "5": "Træbeklædning",
    "6": "Betonelementer",
    "8": "Metalplader",
    "10": "Fibercement, uden asbest",
    "11": "PVC",
    "12": "Glas",
    "80": "Ingen",
    "90": "Andet materiale",
}
BBR_ROOF = {
    "1": "Built-up",
    "2": "Tagpap (med taghældning)",
    "3": "Fibercement, herunder asbest",
    "4": "Betontagsten",
    "5": "Tegl",
    "6": "Metal",
    "7": "Stråtag",
    "10": "Fibercement, uden asbest",
    "11": "PVC",
    "12": "Glas",
    "20": "Grønne tage",
    "80": "Ingen",
    "90": "Andet materiale",
}
OUTLINE_NOTE = (
    "Estimated from the GeoDanmark roof outline, which is measured at the roof edge and "
    "includes eaves: exterior wall faces may lie inside it. Storey height and wall thickness "
    "are assumptions. Not surveyed."
)


def _label(table, code):
    if code is None:
        return None
    return f"{table[str(code)]} ({code})" if str(code) in table else f"BBR code {code}"


def _bbr_summary(row):
    return {
        "year_built": row.get("byg026Opfoerelsesaar"),
        "storeys": row.get("byg054AntalEtager"),
        "use": _label(BBR_USE, row.get("byg021BygningensAnvendelse")),
        "built_area_m2": row.get("byg041BebyggetAreal"),
        "total_area_m2": row.get("byg038SamletBygningsareal"),
        "wall_material": _label(BBR_WALL, row.get("byg032YdervaeggensMateriale")),
        "roof_material": _label(BBR_ROOF, row.get("byg033Tagdaekningsmateriale")),
    }


def _roof_height(outline):
    z = outline.get("roof_z") if outline else None
    return sum(z) / len(z) if z else 10.0


def _inside(x, y, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _area(points):
    return (
        sum(
            points[i - 1][0] * points[i][1] - points[i][0] * points[i - 1][1]
            for i in range(len(points))
        )
        / 2
    )


def _clean_ring(points, tolerance_mm=5.0):
    """Counter-clockwise ring without repeated or nearly collinear vertices."""
    ring = []
    for point in points:
        if not ring or math.dist(point, ring[-1]) >= 1:
            ring.append(point)
    if len(ring) > 1 and math.dist(ring[0], ring[-1]) < 1:
        ring.pop()
    removed = True
    while removed and len(ring) > 3:
        removed = False
        for i in range(len(ring)):
            a, b, c = ring[i - 1], ring[i], ring[(i + 1) % len(ring)]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if abs(cross) / max(math.dist(a, c), 1e-9) < tolerance_mm:
                ring.pop(i)
                removed = True
                break
    if len(ring) < 3:
        raise ValueError("Building outline has fewer than three corners")
    return ring if _area(ring) > 0 else ring[::-1]


def _collapse_short_edges(ring, minimum):
    """The ring with every edge shorter than `minimum` (local mm) collapsed into the corner
    where its neighbours meet, or into its midpoint where they run parallel. GeoDanmark outlines
    carry 150-300 mm steps and pointed bays of a metre or less: a wall shorter than its own
    thickness has no solid, and short walls at sharp turns mitre away to nothing."""
    ring = [(float(x), float(y)) for x, y in ring]
    while len(ring) > 3:
        n = len(ring)
        lengths = [math.dist(ring[i], ring[(i + 1) % n]) for i in range(n)]
        i = min(range(n), key=lengths.__getitem__)
        if lengths[i] >= minimum:
            break
        p0, p1, p2, p3 = ring[i - 1], ring[i], ring[(i + 1) % n], ring[(i + 2) % n]
        point = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
        d1 = (p1[0] - p0[0], p1[1] - p0[1])
        d2 = (p3[0] - p2[0], p3[1] - p2[1])
        denominator = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(denominator) > 1e-9:
            t = ((p2[0] - p0[0]) * d2[1] - (p2[1] - p0[1]) * d2[0]) / denominator
            corner = (p0[0] + t * d1[0], p0[1] + t * d1[1])
            if math.dist(corner, point) <= 2 * minimum:
                point = corner
        ring[i] = point
        del ring[(i + 1) % n]
    return [(round(x), round(y)) for x, y in ring]


def _split_ring(ring, parts, keep_mm=600):
    """The ring with a vertex added wherever an edge crosses a side of one of the parts (local
    mm), unless that lands within keep_mm of a vertex (no wall shorter than that is made)."""
    out = []
    for i, p in enumerate(ring):
        q = ring[(i + 1) % len(ring)]
        dx, dy = q[0] - p[0], q[1] - p[1]
        length = math.hypot(dx, dy)
        cuts = []
        for part in parts:
            for a, b in zip(part, part[1:] + part[:1], strict=True):
                ex, ey = b[0] - a[0], b[1] - a[1]
                denominator = dx * ey - dy * ex
                if abs(denominator) < 1e-9:
                    continue
                t = ((a[0] - p[0]) * ey - (a[1] - p[1]) * ex) / denominator
                u = ((a[0] - p[0]) * dy - (a[1] - p[1]) * dx) / denominator
                if -1e-6 <= u <= 1 + 1e-6 and keep_mm < t * length < length - keep_mm:
                    cuts.append(t)
        out.append(p)
        last = 0.0
        for t in sorted(cuts):
            if (t - last) * length >= keep_mm:
                out.append((round(p[0] + dx * t, 1), round(p[1] + dy * t, 1)))
                last = t
    return out


def _wing_rectangle(wing, e0, n0):
    """A roof wing's rectangle in local mm: (origin, unit axis, length, width)."""
    a = math.radians(wing["angle_deg"])
    origin = ((wing["corner"][0] - e0) * 1000, (wing["corner"][1] - n0) * 1000)
    return origin, (math.cos(a), math.sin(a)), wing["length_m"] * 1000, wing["width_m"] * 1000


def _in_rectangle(point, rectangle, slack=1.0):
    (ox, oy), (ux, uy), length, width = rectangle
    dx, dy = point[0] - ox, point[1] - oy
    along, across = dx * ux + dy * uy, -dx * uy + dy * ux
    return -slack <= along <= length + slack and -slack <= across <= width + slack


def _nearest_part(point, parts):
    """The index of the part (a polygon) containing the point, else of the nearest one."""
    from tetragon.heights import _edge_distance

    for k, part in enumerate(parts):
        if _inside(point[0], point[1], part):
            return k
    return min(range(len(parts)), key=lambda k: _edge_distance(*point, parts[k]))


def _plan_parts(outer, e0, n0, outline, found, measured, grids, wall_mm):
    """A stepped building's parts (tetragon.building_parts), lowest first, each measured in
    the DHM on its own: a lower part's edges against a taller one are its party walls. None
    when the outline is one roof, or a part's eave stands under 2 m (a terrace, not a roof)."""
    from tetragon.building_parts import parts
    from tetragon.heights import _edge_distance, building_heights

    if not grids:
        return None
    surface, terrain = grids["surface"]["grid"], grids["terrain"]["grid"]
    ring = [(e0 + x / 1000, n0 + y / 1000) for x, y in outer]
    minimum = max(1000, 3 * wall_mm)
    found_parts = parts(ring, surface, ground=measured["ground_z"], min_edge_m=minimum / 1000)
    if not found_parts:
        return None
    neighbours = [o["ring"] for o in found["features"] if o is not outline]
    # Every ring the model will use must come through to local mm unchanged (no edge short
    # enough to collapse, so the parts still meet the storeys' rings) and stay a valid polygon,
    # its walls' centre lines included.
    try:
        for part in found_parts:
            for key in ("ring", "whole"):
                local = _local_ring(part[key], e0, n0, minimum)
                if len(local) != len(_clean_ring(_rounded_mm(part[key], e0, n0))):
                    return None
                validate_polygon(local)
                validate_polygon(_offset_inward(local, wall_mm / 2))
                if _unmitred_corners(local, wall_mm):
                    return None  # a cut meeting the outline too sharply for mitred walls
    except ValueError:
        return None
    # Cells along a cut straddle the step: the taller part's wall face, mixed cells. Each part
    # is measured without them.
    cuts = [
        (a, b)
        for part in found_parts
        for a, b in zip(part["ring"], part["ring"][1:] + part["ring"][:1], strict=True)
        if _edge_distance((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, ring) > 0.05
    ]
    masked = _masked(surface, cuts, 1.2)
    plan = []
    for i, part in enumerate(found_parts):
        taller = [p["ring"] for p in found_parts[i + 1 :]]
        heights = building_heights(part["ring"], masked, terrain, neighbours=neighbours + taller)
        if heights["eave_height_m"] is None or heights["eave_height_m"] < 2.0:
            return None
        plan.append({**part, "measured": heights, "roof": heights["roof_suggestion"]})
    for lower, upper in zip(plan, plan[1:], strict=False):
        # A lower part's roof rising over the next part's eave is a misreading, not a roof.
        if lower["roof"] and upper["measured"]["eave_z"] is not None:
            if lower["roof"]["top_bound_z"] > upper["measured"]["eave_z"] + 1.0:
                lower["roof"] = None
    return plan


def _rounded_mm(ring, e0, n0):
    return [(round((x - e0) * 1000), round((y - n0) * 1000)) for x, y in ring]


def _local_ring(ring, e0, n0, minimum):
    """A ring in EPSG:25832 metres as the model's: local mm, short edges collapsed."""
    return _clean_ring(_collapse_short_edges(_clean_ring(_rounded_mm(ring, e0, n0)), minimum))


def _masked(grid, segments, distance):
    """The height grid with the cells within `distance` of any segment left empty."""
    from dataclasses import replace

    from tetragon.heights import _edge_distance

    values = list(grid.values)
    for row in range(grid.height):
        for col in range(grid.width):
            x, y = grid.centre(col, row)
            if any(_edge_distance(x, y, None, [segment]) <= distance for segment in segments):
                values[row * grid.width + col] = None
    return replace(grid, values=tuple(values))


def _planning_lines(planning):
    """The package README's lines for the plans governing the site (plandata.json)."""
    if not planning:
        return []
    lines = []
    for key, kind in (
        ("local_plans", "Local plan"),
        ("municipal_frameworks", "Municipal plan area"),
    ):
        for plan in planning.get(key, []):
            limits = ", ".join(
                text
                for value, text in (
                    (plan.get("max_height_m"), f"max {plan.get('max_height_m')} m"),
                    (plan.get("max_storeys"), f"max {plan.get('max_storeys')} storeys"),
                    (plan.get("plot_ratio_pct"), f"plot ratio {plan.get('plot_ratio_pct')}%"),
                )
                if value is not None
            )
            lines.append(
                f"{kind} {plan.get('number')} {plan.get('name') or ''}".rstrip()
                + (f" ({limits})" if limits else "")
                + (f": {plan['document']}" if plan.get("document") else "")
            )
    if not lines:
        return ["No adopted local plan or municipal plan area at the address (Plandata.dk)."]
    return lines + ["The plans' own text governs."]


def _slopes_in_words(roof):
    """A roof suggestion's slopes for the project notes (its profile in metres): 'at 45°',
    'at 70°, then 20°', or 'at 60°, flat 2.2 m above the eave' for one cut flat at the top."""
    knees = roof.get("profile") or []
    if not knees:
        return f"at {roof['pitch_deg']}°"
    slopes, prior = [], (0.0, 0.0)
    for run, rise in knees:
        slopes.append(f"{math.degrees(math.atan2(rise - prior[1], run - prior[0])):.0f}°")
        prior = (run, rise)
    if not roof["pitch_deg"]:
        return f"at {', then '.join(slopes)}, flat {prior[1]:.1f} m above the eave"
    slopes.append(f"{roof['pitch_deg']}°")
    return f"at {', then '.join(slopes)}"


def _roof_summary(roof):
    """A roof suggestion as the outline result reports it (None for no roof)."""
    if roof is None:
        return None
    if roof["roof_type"] == "outline":
        return {
            "roof_type": "outline",
            "pitch_deg": roof["pitch_deg"],
            **({"profile": roof["profile"]} if roof.get("profile") else {}),
            **({"approximate": True} if roof.get("approximate") else {}),
        }
    return {
        "roof_type": "wings",
        "pitch_deg": roof["pitch_deg"],
        "wings": [{k: w[k] for k in ("roof_type", "length_m", "width_m")} for w in roof["wings"]],
    }


def _part_storeys(plan, count, storey_height_mm, measured):
    """Each part's storey count: the tallest has the building's; a lower part as many as stand
    1.2 m under its eave. Returns (plan, notes), the notes for the measurement's warnings once
    the parts are accepted; plan is None when a lower part reaches the tallest's count, or a
    lower part has more storeys than a taller one cut after it."""
    ground = measured["ground_z"]
    for part in plan[:-1]:
        eave = part["measured"]["eave_height_m"] * 1000
        part["storeys"] = max(1, math.floor((eave - 1200) / storey_height_mm) + 1)
    plan[-1]["storeys"] = count
    counts = [part["storeys"] for part in plan]
    if counts[-2] >= count or any(a > b for a, b in zip(counts, counts[1:], strict=False)):
        return None, []
    notes = []
    main = plan[-1]
    if (
        main["roof"]
        and (main["roof"]["eave_z"] - ground) * 1000 - (count - 1) * storey_height_mm < 1500
    ):
        main["roof"] = None
        notes.append(
            "The tallest part gets no roof: its top storey's floor is less than 1.5 m below its "
            "measured eave"
        )
    notes.append(
        "The roof steps down: the outline is split into "
        f"{len(plan)} parts ({', '.join(str(p['storeys']) for p in plan)} storeys), each with "
        "its own roof where one fits"
    )
    for i, part in enumerate(plan):
        notes += [f"Part {i + 1}: {w}" for w in part["measured"]["warnings"]]
    return plan, notes


def _part_elements(
    plan, e0, n0, count, storey_height_mm, wall_mm, neighbours, ground, evidence, assumed, sources
):
    """Storeys, slabs, walls and roofs of a stepped building. Each storey's slab and walls
    follow the parts that reach it (the polygon left after cutting off the parts that end
    below it); a part's walls on its top storey are capped by its roof. A lower part's roof
    is trimmed by the taller parts' walls and slabs it runs into."""
    from tetragon.heights import _edge_distance, party_edges

    minimum = max(1000, 3 * wall_mm)
    outline_ring = _local_ring(plan[0]["whole"], e0, n0, minimum)

    def local(ring):
        return _local_ring(ring, e0, n0, minimum)

    def _roof_ring(ring, outline):
        """30 mm past the outline as every roof; past a cut, also over the walls that end
        there (the taller part's walls and slabs trim what runs on). Where that would fold a
        short edge, 30 mm all round."""
        reach = [
            -30
            if _edge_distance((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, outline) <= 50
            else -(wall_mm / 2 + 30)
            for a, b in zip(ring, ring[1:] + ring[:1], strict=True)
        ]
        try:
            return _offset_edges(ring, reach)
        except ValueError:
            return _offset_inward(ring, -30)

    def world(ring):
        return [(e0 + x / 1000, n0 + y / 1000) for x, y in ring]

    parts_local = [local(part["ring"]) for part in plan]
    roof_ids = {
        i: ("roof" if i == len(plan) - 1 else f"roof_part_{i + 1}")
        for i, part in enumerate(plan)
        if part["roof"]
    }
    levels, elements, walls_at = [], [], {}
    for k in range(count):
        storey_id = "ground" if k == 0 else f"floor_{k}"
        levels.append(
            Storey(
                id=storey_id,
                name="Ground floor" if k == 0 else f"Floor {k}",
                elevation_mm=k * storey_height_mm,
                height_mm=storey_height_mm,
                parameter_evidence={"elevation_mm": assumed, "height_mm": assumed},
            )
        )
        gone = sum(1 for part in plan[:-1] if part["storeys"] <= k)
        ring = local(plan[gone]["whole"])
        present = list(range(gone, len(plan)))
        split = _split_ring(ring, [parts_local[i] for i in present]) if len(present) > 1 else ring
        centre = _offset_inward(split, wall_mm / 2)
        inner = _offset_inward(split, wall_mm)
        party = set(party_edges(world(split), neighbours))
        elements.append(
            Slab(
                id=f"{storey_id}_slab",
                storey=storey_id,
                outline=ring,
                thickness_mm=SLAB_MM,
                base_mm=-SLAB_MM,
                evidence=evidence,
            )
        )
        for e, start in enumerate(centre):
            end = centre[(e + 1) % len(centre)]
            middle = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
            owner = present[_nearest_part(middle, [parts_local[i] for i in present])]
            wall = Wall(
                id=f"{storey_id}_wall_{e + 1:02d}",
                storey=storey_id,
                start=start,
                end=end,
                height_mm=storey_height_mm - SLAB_MM,
                thickness_mm=wall_mm,
                role="exterior",
                party_wall=e in party,
                evidence=evidence,
            )
            if owner in roof_ids and plan[owner]["storeys"] - 1 == k:
                top = (plan[owner]["roof"]["top_bound_z"] - ground) * 1000 - k * storey_height_mm
                wall.height_mm = round(max(wall.height_mm, top + 500))
                # Raised to its roof, a lower part's wall ending at a cut reaches under the
                # taller part's floor above, where the taller part's walls trim the lower roof
                # away: that floor's slab caps it there too, and the floors above trim it.
                wall.cap_by = [roof_ids[owner], *([f"floor_{k + 1}_slab"] if k + 1 < count else [])]
                wall.trim_by = [f"floor_{m}_slab" for m in range(k + 2, count)]
            elements.append(wall)
            # Its corners, mitred: on the storey's ring outside, a wall's thickness in inside.
            corners = [split[e], split[(e + 1) % len(split)], inner[e], inner[(e + 1) % len(split)]]
            walls_at.setdefault(k, []).append((wall, owner, corners))
    for i, roof_id in roof_ids.items():
        part, roof = plan[i], plan[i]["roof"]
        k = part["storeys"] - 1
        ring = parts_local[i]
        ring_world = world(ring)
        taller = [plan[m]["ring"] for m in range(i + 1, len(plan))]
        gables = set(party_edges(ring_world, neighbours + taller))
        gables |= set(party_edges(ring_world, roof["gable_segments"]))
        trims = []
        for kk in range(k, count):
            for wall, owner, _ in walls_at.get(kk, []):
                # Only taller parts' walls: their own roofs never trim this one, so no cycle.
                if owner > i and any(
                    _inside(*q, ring) or _edge_distance(*q, ring) <= wall_mm / 2 + 1000
                    for q in (wall.start, wall.end)
                ):
                    trims.append(wall.id)
            if kk > k:
                trims.append(levels[kk].id + "_slab")
        elements.append(
            Roof(
                id=roof_id,
                storey=levels[k].id,
                roof_type="outline",
                outline=[(round(x, 1), round(y, 1)) for x, y in _roof_ring(ring, outline_ring)],
                gable_edges=sorted(gables) if roof["pitch_deg"] or roof.get("profile") else [],
                eaves_mm=round((roof["eave_z"] - ground) * 1000 - levels[k].elevation_mm),
                pitch_deg=roof["pitch_deg"],
                profile=[
                    (round(run * 1000, 1), round(rise * 1000, 1))
                    for run, rise in roof.get("profile", [])
                ],
                overhang_mm=0,
                length_mm=1,
                width_mm=1,
                trim_by=trims,
                evidence=Evidence(
                    status="estimated",
                    source_ids=sources,
                    note=f"Roof of part {i + 1} of a stepped building, from the DHM over its "
                    "part of the GeoDanmark outline; its edges against taller parts are gables",
                ),
            )
        )
    caps = {e.id: e for e in elements if isinstance(e, (Roof, Slab))}
    for walls in walls_at.values():
        for wall, _, corners in walls:
            if not wall.cap_by:
                continue
            outlines = [caps[c].outline for c in wall.cap_by]
            if not all(
                any(_inside(x, y, o) or _edge_distance(x, y, o) <= 2 for o in outlines)
                for x, y in corners
            ):
                raise ValueError(f"Wall {wall.id} is not under its roof {wall.cap_by[0]}")
    return levels, elements


SCALES = (50, 100, 200, 250, 500, 1000)


def _fitting_scale(project, paper):
    """The smallest standard scale at which every standard view of the project fits the
    paper (_fitting_scales, the plans' and the elevations' larger)."""
    return max(_fitting_scales(project, paper).values())


def _fitting_scales(project, paper):
    """The smallest standard scale at which the project's standard plans fit the paper (the
    elements' extent, x across and y up), and the one for its elevations and sections (that
    extent's longer side across, the storeys and roofs up), each inside the sheet's margins
    with 10% to spare: {"plan": scale, "elevation": scale}."""
    from tetragon.models import PAPER_MM

    points = []
    for element in project.elements:
        for key in ("start", "end", "origin"):
            if getattr(element, key, None) is not None:
                points.append(tuple(getattr(element, key)))
        points += [tuple(p) for p in getattr(element, "outline", None) or []]
    if not points:
        return {"plan": 100, "elevation": 100}
    dx = max(x for x, _ in points) - min(x for x, _ in points)
    dy = max(y for _, y in points) - min(y for _, y in points)
    levels = {storey.id: storey for storey in project.storeys}
    top = max((s.elevation_mm + s.height_mm for s in project.storeys), default=0)
    for element in project.elements:
        if element.kind == "roof":
            rise = min(dx, dy) / 2 * math.tan(math.radians(min(element.pitch_deg, 60)))
            rise += sum(z for _, z in element.profile)
            top = max(top, levels[element.storey].elevation_mm + element.eaves_mm + rise)
    width, height = PAPER_MM[paper]
    usable_w, usable_h = (width - 100) / 1.1, (height - 125) / 1.1

    def fitting(across, up):
        return next(
            (s for s in SCALES if across <= usable_w * s and up <= usable_h * s), SCALES[-1]
        )

    # A plan is dx across and dy up; an elevation or a section dx or dy across and the top up.
    return {"plan": fitting(dx, dy), "elevation": fitting(max(dx, dy), top)}


def _segment_distance(p, a, b):
    """The distance from point p to the segment a–b (2D)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = (
        0.0
        if length2 == 0
        else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    )
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def _plot_scale(project, paper, plot):
    """The smallest standard scale at which the site plan fits the paper with the plot's
    boundary on it (the elements' and the plot's extent), or None where not even the
    coarsest does."""
    from tetragon.models import PAPER_MM

    points = [tuple(p[:2]) for p in plot]
    for element in project.elements:
        for key in ("start", "end", "origin"):
            if getattr(element, key, None) is not None:
                points.append(tuple(getattr(element, key))[:2])
        points += [tuple(p)[:2] for p in getattr(element, "outline", None) or []]
    dx = max(x for x, _ in points) - min(x for x, _ in points)
    dy = max(y for _, y in points) - min(y for _, y in points)
    width, height = PAPER_MM[paper]
    usable_w, usable_h = (width - 100) / 1.1, (height - 125) / 1.1
    return next((s for s in SCALES if dx <= usable_w * s and dy <= usable_h * s), None)


def _offset_inward(ring, distance):
    """Offset a counter-clockwise ring inward; every edge must keep its direction."""
    return _offset_edges(ring, [distance] * len(ring))


def _offset_edges(ring, distances):
    """Offset each edge of a counter-clockwise ring inward by its own distance (negative:
    outward); every edge must keep its direction."""
    result = _offset_points(ring, distances)
    if _turned_edges(ring, result):
        raise ValueError("Building outline is too narrow for this wall thickness")
    return result


def _turned_edges(ring, offset):
    """Indices of the edges whose offset runs against them (or has no length)."""
    turned = []
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        c, d = offset[i], offset[(i + 1) % len(ring)]
        if (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) <= 0:
            turned.append(i)
    return turned


def _offset_points(ring, distances):
    """The corners of a counter-clockwise ring with each edge offset inward by its distance,
    unchecked."""
    lines = []
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        length = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        distance = distances[i]
        lines.append(((a[0] - uy * distance, a[1] + ux * distance), (ux, uy)))
    result = []
    for i in range(len(ring)):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        denominator = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(denominator) < 1e-9:
            point = p2
        else:
            t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / denominator
            point = (p1[0] + t * d1[0], p1[1] + t * d1[1])
        result.append((round(point[0], 1), round(point[1], 1)))
    return result


def _unmitred_corners(ring, wall_mm):
    """Indices of the corners of a counter-clockwise ring whose walls FreeCAD can't mitre.

    freecad_native.wall_footprint mitres two walls only where the mitre runs no further along
    either centre line than four half-thicknesses or half that centre line (a turn sharper than
    about 150°, or a short wall), and an edge whose centre line turns over has none."""
    half = wall_mm / 2
    n = len(ring)
    centre = _offset_points(ring, [half] * n)
    along = []  # each centre line's length, signed along its edge
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        c, d = centre[i], centre[(i + 1) % n]
        along.append(
            ((b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1])) / math.dist(a, b)
        )
    corners = []
    for i in range(n):
        a, v, b = ring[i - 1], ring[i], ring[(i + 1) % n]
        cross = (v[0] - a[0]) * (b[1] - v[1]) - (v[1] - a[1]) * (b[0] - v[0])
        dot = (v[0] - a[0]) * (b[0] - v[0]) + (v[1] - a[1]) * (b[1] - v[1])
        reach = half * math.tan(abs(math.atan2(cross, dot)) / 2)
        if reach > min(4 * half, along[i - 1] / 2, along[i] / 2):
            corners.append(i)
    return corners


def _mitred_corners(ring, wall_mm):
    """The ring with every corner its walls can't mitre (_unmitred_corners) made one they can,
    and the area that took (m²): (cut off, filled in).

    GeoDanmark outlines turn back on themselves at spikes along a gutter, slits between wings,
    wedge tips and digitising slips: 19 of 566 around six city squares had such a corner, and
    their models failed to build. Sharpest first (a corner beside it may fail only because of
    it), each is cut square to its bisector where the cut and what is left of both edges are at
    least the shortest wall (three thicknesses, and a metre); otherwise its two edges become
    one, cutting off a spike or filling in a slit. A ring whose corners all mitre is returned
    as it is."""
    minimum = max(1000, 3 * wall_mm)
    cut = filled = 0.0
    for _ in range(4 * len(ring)):
        options = []
        for i in _unmitred_corners(ring, wall_mm):
            a, v, b = ring[i - 1], ring[i], ring[(i + 1) % len(ring)]
            la, lb = math.dist(a, v), math.dist(v, b)
            cross = (v[0] - a[0]) * (b[1] - a[1]) - (v[1] - a[1]) * (b[0] - a[0])
            angle = abs(
                math.atan2(
                    (a[0] - v[0]) * (b[1] - v[1]) - (a[1] - v[1]) * (b[0] - v[0]),
                    (a[0] - v[0]) * (b[0] - v[0]) + (a[1] - v[1]) * (b[1] - v[1]),
                )
            )
            s = minimum / (2 * math.sin(angle / 2)) if angle > 1e-6 else math.inf
            if s + minimum <= min(la, lb):
                p = (v[0] + (a[0] - v[0]) * s / la, v[1] + (a[1] - v[1]) * s / la)
                q = (v[0] + (b[0] - v[0]) * s / lb, v[1] + (b[1] - v[1]) * s / lb)
                tip = s * s * math.sin(angle) / 2
                options.append((angle, cross > 0, tip, [*ring[:i], p, q, *ring[i + 1 :]]))
            elif len(ring) > 3:
                options.append((angle, cross > 0, abs(cross) / 2, ring[:i] + ring[i + 1 :]))
        if not options:
            break
        _, convex, area, points = min(options, key=lambda option: option[0])
        ring = _clean_ring([(round(x), round(y)) for x, y in points])
        if convex:
            cut += area / 1e6
        else:
            filled += area / 1e6
    return ring, cut, filled


class Tetragon:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()
        self.workspace = Workspace(self.settings.workspace, self.settings.source_roots)
        self.data = DanishData(self.settings)
        self.maps = GoogleMaps(self.settings)

    def create(self, project_id: str, name: str, address: str = "") -> Project:
        return self.workspace.save(Project(id=project_id, name=name, site=Site(address=address)))

    def apply(
        self,
        project_id: str,
        expected_revision: int,
        *,
        storeys=None,
        elements=None,
        drawings=None,
        rooms=None,
        sheets=None,
        grids=None,
        room_separators=None,
        remove_elements=None,
        remove_drawings=None,
        remove_sheets=None,
        remove_grids=None,
        remove_room_separators=None,
        remove_rooms=None,
        notes=None,
    ) -> Project:
        project = self.workspace.load(project_id)
        data = project.model_dump(mode="json")
        for name, incoming in [
            ("storeys", storeys),
            ("elements", elements),
            ("drawings", drawings),
            ("rooms", rooms),
            ("sheets", sheets),
            ("grids", grids),
            ("room_separators", room_separators),
        ]:
            if incoming is not None:
                indexed = {row["id"]: row for row in data.get(name, [])}
                if len({row["id"] for row in incoming}) != len(incoming):
                    raise ValueError(f"Duplicate {name} IDs in batch")
                indexed.update({row["id"]: row for row in incoming})
                data[name] = list(indexed.values())
        if remove_elements:
            missing = set(remove_elements) - {row["id"] for row in data["elements"]}
            if missing:
                raise ValueError("Cannot remove unknown element IDs")
            data["elements"] = [row for row in data["elements"] if row["id"] not in remove_elements]
        if remove_drawings:
            missing = set(remove_drawings) - {row["id"] for row in data["drawings"]}
            if missing:
                raise ValueError("Cannot remove unknown drawing IDs")
            # A view's callouts go with it, as Revit deletes them with their parent view.
            removed, grown = set(remove_drawings), True
            while grown:
                callouts = {row["id"] for row in data["drawings"]
                            if row.get("callout_of") in removed}  # fmt: skip
                grown = not callouts <= removed
                removed |= callouts
            remove_drawings = removed
            data["drawings"] = [row for row in data["drawings"] if row["id"] not in remove_drawings]
            # A deleted view leaves the sheets it was placed on, as Revit's does; a sheet left
            # without views stays, empty.
            for sheet in data.get("sheets", []):
                sheet["views"] = [v for v in sheet["views"] if v["drawing"] not in remove_drawings]
        if remove_sheets:
            missing = set(remove_sheets) - {row["id"] for row in data.get("sheets", [])}
            if missing:
                raise ValueError("Cannot remove unknown sheet IDs")
            data["sheets"] = [row for row in data["sheets"] if row["id"] not in remove_sheets]
        if remove_grids:
            missing = set(remove_grids) - {row["id"] for row in data.get("grids", [])}
            if missing:
                raise ValueError("Cannot remove unknown grid IDs")
            data["grids"] = [row for row in data["grids"] if row["id"] not in remove_grids]
        if remove_room_separators:
            rows = data.get("room_separators", [])
            if set(remove_room_separators) - {row["id"] for row in rows}:
                raise ValueError("Cannot remove unknown room separator IDs")
            data["room_separators"] = [r for r in rows if r["id"] not in remove_room_separators]
        if remove_rooms:
            if set(remove_rooms) - {row["id"] for row in data["rooms"]}:
                raise ValueError("Cannot remove unknown room IDs")
            data["rooms"] = [row for row in data["rooms"] if row["id"] not in remove_rooms]
        if notes is not None:
            data["notes"] = notes
        return self.workspace.save(Project.model_validate(data), expected_revision)

    # ---------------------------------------------------------------- the saved family library

    @property
    def families(self):
        from tetragon.library import FamilyLibrary

        return FamilyLibrary(self.workspace)

    def _at_revision(self, project_id, expected_revision) -> dict:
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before changing it")
        return project.model_dump(mode="json")

    def family_from_element(
        self,
        project_id,
        element_id,
        family_id,
        name,
        extends=None,
        description="",
        tags=(),
        expected_revision=None,
    ) -> dict:
        """Save a project element's type as a library family; the project is not changed."""
        project = self.workspace.load(project_id).model_dump(mode="json")
        element = next((e for e in project["elements"] if e["id"] == element_id), None)
        if element is None:
            raise ValueError(f"Unknown element: {element_id}")
        family = self.families.capture(
            element, family_id, name, extends, description, tags, expected_revision
        )
        return family.model_dump(mode="json")

    def place_family(self, project_id, expected_revision, family_id, instances, replace=False):
        """Place instances of a family in one revision; openings may be centred on a point."""
        project = self._at_revision(project_id, expected_revision)
        elements = self.families.place(project, family_id, instances, replace)
        saved = self.apply(project_id, expected_revision, elements=elements)
        return {
            "revision": saved.revision,
            "placed": [e["id"] for e in elements],
            "elements": elements,
        }

    def link_family(self, project_id, expected_revision, family_id, element_ids):
        """Make existing elements instances of a family; their differences become overrides."""
        project = self._at_revision(project_id, expected_revision)
        changed, report = self.families.link_instances(project, family_id, element_ids)
        saved = self.apply(project_id, expected_revision, elements=changed)
        return {"revision": saved.revision, "family": family_id, "instances": report}

    def update_family_instances(
        self, project_id, expected_revision, family_id, element_ids=None, dry_run=False
    ):
        """Move a family's instances to its current revision, keeping their overrides. A dry
        run also returns the records it would save, as `elements`, for a client to save itself
        (the FreeCAD workbench's Load into Project, through its live session)."""
        project = self._at_revision(project_id, expected_revision)
        changed, report = self.families.update_instances(project, family_id, element_ids)
        revision = expected_revision
        if changed and not dry_run:
            revision = self.apply(project_id, expected_revision, elements=changed).revision
        result = {
            "revision": revision,
            "applied": bool(changed) and not dry_run,
            "family": family_id,
            "instances": report,
        }
        if dry_run:
            result["elements"] = changed
        return result

    def calibrate(
        self, project_id: str, reference_id: str, expected_revision: int, calibration: Calibration
    ):
        project = self.workspace.load(project_id)
        source = next((r for r in project.references if r.id == reference_id), None)
        if not source:
            raise ValueError("Unknown reference")
        source.calibration = calibration
        return self.workspace.save(project, expected_revision)

    def bind_address(self, project_id: str, dar_id: str, expected_revision: int):
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before binding an address")
        detail = self.data.address_detail(dar_id)
        # Preserve local north and vertical datum if already surveyed. An existing origin stays
        # too: it anchors modelled geometry, which the address point would shift on the map.
        site = dict(detail["site"])
        if project.site.origin_easting_m is not None:
            site.pop("origin_easting_m")
            site.pop("origin_northing_m")
        project.site = Site.model_validate({**project.site.model_dump(), **site})
        directory = self.workspace.project_dir(project_id)
        source = contained(self.workspace.root, directory / "site-data" / "address.json")
        atomic_json(source, detail)
        project = self.workspace.save(project, expected_revision)
        return {"project": project.model_dump(mode="json"), "address_data": detail}

    def collect_site_context(self, project_id: str, expected_revision: int, radius_m: float = 100):
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before collecting site data")
        site = project.site
        if site.origin_easting_m is None:
            raise ValueError("Resolve a site address before collecting data")
        if not 10 <= radius_m <= 1000:
            raise ValueError("Site radius must be 10–1000 metres")
        x, y = site.origin_easting_m, site.origin_northing_m
        bbox = [x - radius_m, y - radius_m, x + radius_m, y + radius_m]
        photos = self.data.skraafoto(bbox)
        map_image = self.data.map_image(bbox)
        records = {"skraafoto.json": photos}
        if site.bbr_id:
            records["bbr.json"] = self.data.building(site.bbr_id)
        for name, data in records.items():
            self.workspace.attach_bytes(
                project,
                json.dumps(data, ensure_ascii=False, indent=2).encode(),
                name,
                "api",
                "Registry/image catalogue snapshot; not surveyed geometry",
            )
        self.workspace.attach_bytes(
            project,
            map_image,
            "site-map.png",
            "image",
            f"Dataforsyningen WMS forvaltning2/basis_kort; EPSG:25832 bbox {bbox}; 1200×1200 px",
        )
        return self.workspace.save(project, expected_revision)

    def _cache(self, name: str, data: bytes) -> str:
        """Write a Studio artefact under <workspace>/.cache/studio/ and return its path."""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name):
            raise ValueError("Invalid cache file name")
        path = contained(self.workspace.root, self.workspace.root / ".cache" / "studio" / name)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".tetragon-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
        return str(path)

    def _skraafoto_choices(self, easting, northing, height):
        """Per collection and direction, the photo that shows the point nearest its centre."""
        from tetragon.imagery import Camera
        from tetragon.providers import ITEM_ID

        box = [easting - 1, northing - 1, easting + 1, northing + 1]
        best = {}
        for collection in self.data.skraafoto_collections():
            for item in self.data.skraafoto(box, 100, collection)["items"]:
                props = item.get("properties") if isinstance(item, dict) else None
                item_id = item.get("id") if isinstance(item, dict) else None
                if (
                    not isinstance(props, dict)
                    or props.get("direction") not in DIRECTIONS
                    or not isinstance(item_id, str)
                    or not ITEM_ID.fullmatch(item_id)
                ):
                    continue
                try:
                    camera = Camera.from_item(item)
                    col, row = camera.project(easting, northing, height)
                except ValueError:
                    continue
                offset = max(abs(col / camera.columns - 0.5), abs(row / camera.rows - 0.5))
                if offset >= 0.5:
                    continue
                key = (collection, props["direction"])
                gsd = props.get("gsd")
                if key not in best or offset < best[key][0]:
                    best[key] = (
                        offset,
                        {
                            "collection": collection,
                            "item_id": item_id,
                            "direction": props["direction"],
                            "datetime": props.get("datetime"),
                            "gsd": gsd if isinstance(gsd, (int, float)) else None,
                        },
                    )
        photos = sorted(
            (row for _, row in best.values()),
            key=lambda r: (r["collection"], str(r["datetime"] or "")),
            reverse=True,
        )
        newest = {}
        for photo in photos:
            newest.setdefault(photo["direction"], photo)
        first = [newest[d] for d in DIRECTIONS if d in newest]
        rest = sorted(
            (p for p in photos if p not in first),
            key=lambda p: (-int(p["collection"][-4:]), DIRECTIONS.index(p["direction"])),
        )
        return first + rest

    def site(self, dar_id: str, radius_m: float = 60):
        """Address, BBR facts, maps, GeoDanmark outlines and Skråfoto choices for the Studio."""
        if (
            isinstance(radius_m, bool)
            or not isinstance(radius_m, (int, float))
            or not math.isfinite(radius_m)
            or not 10 <= radius_m <= 500
        ):
            raise ValueError("Site radius must be 10–500 metres")
        detail = self.data.address_detail(dar_id)
        row, site = detail["address"], detail["site"]
        easting, northing = site["origin_easting_m"], site["origin_northing_m"]
        bbox = [easting - radius_m, northing - radius_m, easting + radius_m, northing + radius_m]
        geodanmark_id = row.get("geoDanmarkBygning")
        outlines = self.data.building_outlines(bbox, limit=500)["features"]
        own = next((o for o in outlines if geodanmark_id and o["id"] == geodanmark_id), None)
        bbr = None
        if site.get("bbr_id"):
            records = self.data.building(site["bbr_id"])["results"]
            bbr = _bbr_summary(records[0]) if records else None
        stem = f"site-{UUID(dar_id)}-{radius_m:g}m"
        maps = {"basis": self._cache(stem + "-basis.png", self.data.map_image(bbox))}
        try:
            maps["ortho"] = self._cache(
                stem + "-ortho.jpg", self.data.map_image(bbox, layer="ortho")
            )
        except ProviderError:
            pass  # The orthophoto is optional context; the basis map and outlines remain.
        return {
            "address": {
                "text": site["address"],
                "dar_id": site["dar_id"],
                "easting": easting,
                "northing": northing,
                "bbr_id": site["bbr_id"],
                "parcel_id": site["parcel_id"],
                "geodanmark_id": geodanmark_id,
            },
            "bbr": bbr,
            "bbox": bbox,
            "maps": maps,
            "outlines": [
                {
                    "id": o["id"],
                    "ring": o["ring"],
                    "roof_z": o["roof_z"],
                    "is_address_building": o is own,
                }
                for o in outlines
            ],
            "skraafoto": self._skraafoto_choices(easting, northing, _roof_height(own)),
            "attribution": ATTRIBUTION,
        }

    def _height_at(self, easting, northing):
        """Mean GeoDanmark roof height of the building containing the point, else 10 m."""
        box = [easting - 1, northing - 1, easting + 1, northing + 1]
        for outline in self.data.building_outlines(box, limit=20)["features"]:
            if outline["roof_z"] and _inside(easting, northing, outline["ring"]):
                return _roof_height(outline)
        return 10.0

    def skraafoto_view(
        self, collection, item_id, easting, northing, height_m=None, size_m=60, max_px=1280
    ):
        """A Skråfoto crop centred on a ground point, written to the Studio cache."""
        item = self.data.skraafoto_item(collection, item_id)
        if height_m is None:
            height_m = self._height_at(easting, northing)
        view = self.data.skraafoto_view(
            item, easting, northing, height_m, size_m=size_m, max_px=max_px
        )
        key = json.dumps([easting, northing, height_m, size_m, max_px]).encode()
        name = f"skraafoto-{item_id}-{hashlib.sha256(key).hexdigest()[:12]}.jpg"
        return {
            "image": self._cache(name, view["jpeg"]),
            "direction": view["direction"],
            "datetime": view["datetime"],
            "window_px": view["window_px"],
            "overview": view["overview"],
            "note": view["note"],
        }

    def _address_outline(self, dar_id: str, radius_m: float = 60):
        """The address building's GeoDanmark outline, the outlines around it and the address."""
        detail = self.data.address_detail(dar_id)
        site = detail["site"]
        geodanmark_id = detail["address"].get("geoDanmarkBygning")
        if not geodanmark_id:
            raise ValueError("The address has no GeoDanmark building")
        easting, northing = site["origin_easting_m"], site["origin_northing_m"]
        found = self.data.building_outlines(
            [easting - radius_m, northing - radius_m, easting + radius_m, northing + radius_m],
            limit=500,
        )
        outline = next((o for o in found["features"] if o["id"] == geodanmark_id), None)
        if outline is None:
            raise ValueError(
                f"The address building's GeoDanmark outline is not within {radius_m:g} m"
            )
        return detail, outline, found

    def site_planning(self, dar_id: str | None = None, project_id: str | None = None):
        """The adopted local plans (lokalplaner) and municipal plan framework areas
        (kommuneplanrammer) that govern an address or a project's site, from Plandata.dk:
        each plan's number, name, use, adoption date, document and the limits its register
        gives (plot ratio, storeys, height). The plan's own text governs."""
        site = self.workspace.load(project_id).site if project_id else None
        if dar_id is None and site is not None:
            dar_id = site.dar_id
        if dar_id is not None:
            detail = self.data.address_detail(dar_id)["site"]
            point = (detail["origin_easting_m"], detail["origin_northing_m"])
        elif site is not None and site.origin_easting_m is not None:
            point = (site.origin_easting_m, site.origin_northing_m)
        else:
            raise ValueError("Pass a DAR address ID, or a project with an address or a site origin")
        return self.data.planning(*point)

    def parcels(
        self, dar_id: str | None = None, project_id: str | None = None, radius_m: float = 60
    ):
        """Cadastral parcels around an address, or a project's site, its own parcel flagged.

        With a project, every ring is also given in the project's local millimetres (origin and
        north angle applied), ready for a site plan's parcel lines.
        """
        if (
            isinstance(radius_m, bool)
            or not isinstance(radius_m, (int, float))
            or not 10 <= radius_m <= 500
        ):
            raise ValueError("Parcel radius must be 10–500 metres")
        site = self.workspace.load(project_id).site if project_id else None
        if site is not None and site.origin_easting_m is None:
            raise ValueError("The project's site has no origin: bind its address first")
        if dar_id is None and site is not None:
            dar_id = site.dar_id
        if dar_id is not None:
            detail = self.data.address_detail(dar_id)["site"]
            centre = (detail["origin_easting_m"], detail["origin_northing_m"])
            own = detail.get("parcel_id")
        elif site is not None:
            centre, own = (site.origin_easting_m, site.origin_northing_m), site.parcel_id
        else:
            raise ValueError("Pass a DAR address ID, or a project with an address or a site origin")
        e, n = centre
        found = self.data.parcels([e - radius_m, n - radius_m, e + radius_m, n + radius_m], 200)
        local = None
        if site is not None:
            a = math.radians(site.north_angle_deg)
            ca, sa = math.cos(a), math.sin(a)

            def local(point):
                dx = (point[0] - site.origin_easting_m) * 1000
                dy = (point[1] - site.origin_northing_m) * 1000
                return [round(ca * dx + sa * dy, 1), round(-sa * dx + ca * dy, 1)]

        rows = []
        for parcel in found["features"]:
            row = {**parcel, "is_address_parcel": bool(own) and parcel["id"] == own}
            if local is not None:
                row["polygons_local_mm"] = [
                    {
                        "exterior": [local(p) for p in polygon["exterior"]],
                        "holes": [[local(p) for p in hole] for hole in polygon["holes"]],
                    }
                    for polygon in parcel["polygons"]
                ]
            rows.append(row)
        rows.sort(key=lambda r: not r["is_address_parcel"])
        return {
            "parcels": rows,
            "address_parcel": own,
            "provenance": found["provenance"],
            "attribution": ATTRIBUTION,
        }

    def street_view(
        self,
        easting: float,
        northing: float,
        height_m: float = 6.0,
        from_easting: float | None = None,
        from_northing: float | None = None,
        radius_m: int = 50,
        fov_deg: float = 60.0,
        size_px: int = 640,
    ):
        """A Google Street View JPEG aimed at an EPSG:25832 point, for reference only.

        The nearest outdoor panorama to (from_easting, from_northing), or to the target when no
        viewpoint is given, is turned toward the target; height_m is the target's height above
        the street, which sets the pitch from the 2.5 m camera.
        """
        from tetragon.geodesy import azimuth_deg, from_utm32, to_utm32
        from tetragon.google_maps import TERMS

        if (from_easting is None) != (from_northing is None):
            raise ValueError("Give both from_easting and from_northing, or neither")
        if not (math.isfinite(height_m) and -20 <= height_m <= 200):
            raise ValueError("Target height must be -20–200 m above the street")
        maps = self.maps
        target = from_utm32(easting, northing)
        search = from_utm32(from_easting, from_northing) if from_easting is not None else target
        pano = maps.streetview_metadata(*search, radius_m=radius_m)
        if pano is None:
            raise ValueError(f"No outdoor Street View panorama within {radius_m} m")
        camera = (pano["latitude"], pano["longitude"])
        cam_e, cam_n = to_utm32(*camera)
        distance = math.hypot(easting - cam_e, northing - cam_n)
        heading = azimuth_deg(camera, target)
        pitch = math.degrees(math.atan2(height_m - 2.5, max(distance, 0.1)))
        jpeg = maps.streetview_image(pano["pano_id"], heading, pitch, fov_deg, size_px)
        # Google's own panoramas carry its copyright; a visitor's photo sphere carries theirs and
        # can stand indoors (a covered hall counts as outdoor) or off the street.
        google = "google" in str(pano.get("copyright") or "").lower()
        key = json.dumps([pano["pano_id"], round(heading, 2), round(pitch, 2), fov_deg, size_px])
        name = f"streetview-{hashlib.sha256(key.encode()).hexdigest()[:16]}.jpg"
        return {
            "image": self._cache(name, jpeg),
            "pano_id": pano["pano_id"],
            "date": pano["date"],
            "copyright": pano["copyright"],
            "camera": {"easting": round(cam_e, 2), "northing": round(cam_n, 2)},
            "distance_m": round(distance, 1),
            "heading_deg": round(heading, 1),
            "pitch_deg": round(pitch, 1),
            "fov_deg": fov_deg,
            "source": "Google Street View" if google else "user photo sphere",
            "terms": TERMS,
            "note": "Panorama positions can be a metre or more off: calibrate distances on a "
            "known storey height before reading positions from the image."
            + (
                ""
                if google
                else " This is a user's photo sphere, not Google's street imagery: it may stand "
                "indoors or off the street. Give from_easting/from_northing on the street in "
                "front of the facade to get Google's own."
            ),
        }

    def geocode(self, address: str, region: str | None = None):
        """Google geocoding with EPSG:25832 coordinates added for results inside Denmark."""
        from tetragon.geodesy import to_utm32

        result = self.maps.geocode(address, region)
        for row in result["results"]:
            if 54.4 <= row["latitude"] <= 57.9 and 7.9 <= row["longitude"] <= 15.3:
                e, n = to_utm32(row["latitude"], row["longitude"])
                row["easting"], row["northing"] = round(e, 2), round(n, 2)
        return result

    def building_heights(
        self,
        dar_id: str | None = None,
        easting: float | None = None,
        northing: float | None = None,
        _found=None,
        _grids: dict | None = None,
    ):
        """Ground, eave and ridge heights, roof pitch and party walls of one building from the DHM.

        Pass a DAR address ID, or an EPSG:25832 point inside the building's GeoDanmark outline.
        """
        if _found is not None:
            outline, found = _found
        elif dar_id is not None:
            _, outline, found = self._address_outline(dar_id)
        elif easting is not None and northing is not None:
            found = self.data.building_outlines(
                [easting - 60, northing - 60, easting + 60, northing + 60], limit=500
            )
            outline = next(
                (o for o in found["features"] if _inside(easting, northing, o["ring"])), None
            )
            if outline is None:
                raise ValueError("No GeoDanmark building outline contains the point")
        else:
            raise ValueError("Pass a DAR address ID or an easting and northing")
        from tetragon.heights import building_heights, open_ring, profile, short_axis

        ring = open_ring(outline["ring"])
        xs, ys = [x for x, _ in ring], [y for _, y in ring]
        bbox = [min(xs) - 4, min(ys) - 4, max(xs) + 4, max(ys) + 4]
        grids = {model: self.data.elevation_grid(bbox, model) for model in ("surface", "terrain")}
        if _grids is not None:
            _grids.update(grids)
        neighbours = [o["ring"] for o in found["features"] if o is not outline]
        heights = building_heights(
            ring,
            grids["surface"]["grid"],
            grids["terrain"]["grid"],
            neighbours=neighbours,
            edge_z=outline.get("roof_z"),
        )
        (nx, ny), width = short_axis(ring)
        cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
        half = width / 2 + 3
        start = (cx - nx * half, cy - ny * half)
        end = (cx + nx * half, cy + ny * half)
        surface = profile(grids["surface"]["grid"], start, end)
        terrain = profile(grids["terrain"]["grid"], start, end)
        files = {
            model: self._cache(f"dhm-{outline['id']}-{model}.tif", grids[model]["geotiff"])
            for model in grids
        }
        return {
            "geodanmark_id": outline["id"],
            "ring": [[round(x, 3), round(y, 3)] for x, y in ring],
            "geodanmark_roof_z": outline.get("roof_z"),
            **heights,
            "profile": {
                "note": "Across the outline's narrowest width, through its vertex centroid; "
                "[distance_m, surface_z, terrain_z] every 0.4 m, DVR90.",
                "start": [round(v, 3) for v in start],
                "end": [round(v, 3) for v in end],
                "samples": [[d, z, t] for (d, z), (_, t) in zip(surface, terrain, strict=True)],
            },
            "files": files,
            "provenance": {
                "outline": found["provenance"],
                "surface": grids["surface"]["provenance"],
                "terrain": grids["terrain"]["provenance"],
            },
            "attribution": ATTRIBUTION,
        }

    def outline_project(
        self,
        dar_id: str,
        project_id: str,
        name: str,
        storeys: int | None = None,
        storey_height_mm: float | None = None,
        wall_mm: float = 360,
        heights: bool = False,
        grid_axes: bool = False,
    ):
        """Create a new estimated project from the address building's GeoDanmark outline.

        heights=True measures the building in the DHM: the storey height becomes the eave height
        over the storey count (unless given) and walls on shared outline edges become party walls.
        The local axes run square to the main walls (Revit's Project North, the turn from the
        map grid in site.north_angle_deg), so plans stand square and elevations face the
        facades; grid_axes=True keeps them on the map grid.
        """
        path = contained(
            self.workspace.root, self.workspace.project_dir(project_id) / "project.json"
        )
        if path.exists():
            raise ValueError("Project already exists; choose another project ID")
        if storeys is not None and (
            isinstance(storeys, bool) or not isinstance(storeys, int) or not 1 <= storeys <= 50
        ):
            raise ValueError("Storeys must be 1–50")
        if storey_height_mm is not None and not (
            math.isfinite(storey_height_mm) and 2000 <= storey_height_mm <= 6000
        ):
            raise ValueError("Storey height must be 2000–6000 mm")
        if not (math.isfinite(wall_mm) and 100 <= wall_mm <= 1000):
            raise ValueError("Wall thickness must be 100–1000 mm")
        detail, outline, found = self._address_outline(dar_id)
        site = detail["site"]
        geodanmark_id = outline["id"]
        bbr = self.data.building(site["bbr_id"]) if site.get("bbr_id") else None
        record = bbr["results"][0] if bbr and bbr["results"] else {}
        count = storeys if storeys is not None else record.get("byg054AntalEtager")
        count_source = "given" if storeys is not None else "BBR byg054AntalEtager"
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 50:
            if not heights:
                raise ValueError("BBR has no usable storey count; pass --storeys")
            count, count_source = None, "DHM eave at about 3 m a storey"  # counted below
        # Geometry first, so an unusable outline leaves nothing behind.
        e0 = min(x for x, _ in outline["ring"])
        n0 = min(y for _, y in outline["ring"])
        outer = _clean_ring(
            _collapse_short_edges(
                _clean_ring(
                    [(round((x - e0) * 1000), round((y - n0) * 1000)) for x, y in outline["ring"]]
                ),
                max(1000, 3 * wall_mm),
            )
        )
        outer, cut_m2, filled_m2 = _mitred_corners(outer, wall_mm)
        # Revit's Project North: the local axes turn square to the main walls (the model is
        # made on the map grid, then turned, the site's north angle turning back by as much).
        from tetragon.project_north import SQUARE_WITHIN_DEG, main_direction, squared

        turn = 0.0 if grid_axes else main_direction(outer)
        if abs(turn) < SQUARE_WITHIN_DEG:
            turn = 0.0
        cos_t, sin_t = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        corners_note = (
            "Corners of the outline too sharp for mitred walls are cut or filled: "
            + ", ".join(
                [f"{cut_m2:.1f} m² cut off"] * bool(cut_m2)
                + [f"{filled_m2:.1f} m² filled in"] * bool(filled_m2)
            )
            if cut_m2 or filled_m2
            else None
        )
        centre = _offset_inward(outer, wall_mm / 2)
        validate_polygon(outer)
        validate_polygon(centre)
        measured, party, plan = None, set(), None
        height_source = "given" if storey_height_mm is not None else "assumed"
        if heights:
            from tetragon.heights import (
                approximate_roofs,
                open_ring,
                party_edges,
                suggested_storey_height_mm,
            )

            # Measure on the outline the walls follow, so the roof covers every wall.
            simplified = {**outline, "ring": [[e0 + x / 1000, n0 + y / 1000] for x, y in outer]}
            grids = {}
            measured = self.building_heights(
                _found=(
                    simplified,
                    {
                        **found,
                        "features": [simplified if o is outline else o for o in found["features"]],
                    },
                ),
                _grids=grids,
            )
            if count is None:
                # BBR has no storey count: as many storeys as stand about 3 m each under the
                # measured eave (the storey height then follows from the eave as ever).
                eave = measured["eave_height_m"]
                if eave is None or eave < 2.0:
                    raise ValueError(
                        "BBR has no usable storey count, and the DHM no eave to count storeys "
                        "under; pass --storeys"
                    )
                count = max(1, min(50, round(eave / 3.0)))
                measured["warnings"].append(
                    f"BBR has no storey count: {count} estimated from the eave {eave:.1f} m up, "
                    "at about 3 m a storey; pass --storeys if you know it"
                )
            whole = measured["roof_suggestion"]
            # A roof whose profile starts level and whose eave can't hold BBR's storeys is a
            # step read as one roof: a lower part's roof for the eave, the rise to a taller part
            # for the slope.
            knees = (whole or {}).get("profile") or []
            stepped = (
                whole is not None
                and storey_height_mm is None
                and knees
                and knees[0][1] < math.tan(math.radians(10)) * knees[0][0]
                and suggested_storey_height_mm(measured["eave_height_m"], count) is None
            )
            if (whole is None or whole.get("approximate") or stepped) and measured[
                "roof_cells"
            ] >= 20:
                # Roofs at different heights under one outline, which no roof over the whole
                # outline fits: a part each, measured alone. They replace the whole outline's
                # measurement only once each part has its storeys and the model is sound.
                plan = _plan_parts(outer, e0, n0, outline, found, measured, grids, wall_mm)
                if plan:
                    height = storey_height_mm or suggested_storey_height_mm(
                        plan[-1]["measured"]["eave_height_m"], count
                    )
                    plan, notes = _part_storeys(plan, count, height or 2800, measured)
                if plan:
                    # A dry run of the model: it declines (ValueError) where a capped wall
                    # would stand out from under its roof; the whole outline is modelled then.
                    estimate = Evidence(status="estimated")
                    try:
                        _part_elements(
                            plan,
                            e0,
                            n0,
                            count,
                            height or 2800,
                            wall_mm,
                            [o["ring"] for o in found["features"] if o is not outline],
                            measured["ground_z"],
                            estimate,
                            estimate,
                            [],
                        )
                    except ValueError:
                        plan = None
                if plan and whole is not None:
                    # Parts replace one roof over the whole outline only where they lie closer
                    # to the scan, by 5 cm at least: closest to the scan wins, as for stand-ins.
                    from tetragon.heights import _inside, roof_errors

                    surface = grids["surface"]["grid"]
                    whole_errors = roof_errors(outline["ring"], whole, surface)
                    part_errors = []
                    for part in plan:
                        if part["roof"]:
                            part_errors += roof_errors(part["ring"], part["roof"], surface)
                        else:
                            eave_z = part["measured"]["eave_z"]
                            part_errors += [
                                abs(eave_z - z)
                                for x, y, z in surface.cells()
                                if _inside(x, y, part["ring"])
                            ]
                    if (
                        whole_errors
                        and part_errors
                        and statistics.median(part_errors) > statistics.median(whole_errors) - 0.05
                    ):
                        plan = None
                if plan:
                    measured["roof_suggestion"] = None
                    measured["warnings"] += notes
            roof = measured.get("roof_suggestion")
            eave_mm = lift_mm = None
            if roof:
                eave_mm = (roof["eave_z"] - measured["ground_z"]) * 1000
                # The roof's underside at the eave: its 200 mm square to the first slope.
                knees = roof.get("profile") or []
                first = (
                    knees[0][1] / knees[0][0]
                    if knees
                    else math.tan(math.radians(roof["pitch_deg"]))
                )
                lift_mm = ROOF_MM * math.hypot(1, first)
            sloped = bool(
                roof
                and roof["roof_type"] == "outline"
                and (roof["pitch_deg"] or roof.get("profile"))
            )
            if storey_height_mm is None:
                storey_height_mm = suggested_storey_height_mm(
                    plan[-1]["measured"]["eave_height_m"] if plan else measured["eave_height_m"],
                    count,
                )
                if storey_height_mm is not None:
                    height_source = "DHM"
                elif sloped and count >= 2:
                    # BBR counts the storey in the roof: the storeys below share the height up
                    # to the roof's underside at the eave (rounded down, so the top floor stays
                    # under it), and the top storey sits in the roof.
                    below = math.floor((eave_mm - lift_mm) / (count - 1) / 10) * 10
                    if 2400 <= below <= 4500:
                        storey_height_mm = below
                        height_source = "DHM, top storey in the roof"
            top_floor = (count - 1) * (storey_height_mm or 2800)
            in_roof = False
            if roof and eave_mm - top_floor < 1500:
                if sloped and top_floor <= eave_mm - lift_mm:
                    # Under the roof's underside at the eave: its walls are knee walls capped
                    # by the roof, or, within 300 mm of it, the slopes are the storey's walls.
                    in_roof = top_floor > eave_mm - lift_mm - 300
                    if in_roof:
                        measured["warnings"].append(
                            "The top storey stands in the roof (BBR counts it): its floor is at "
                            "the roof's underside at the eave, only its gable and party walls "
                            "stand, and the slopes enclose it"
                        )
                else:
                    # The top storey stands above the eave: the fitted eave may stand too low
                    # (lean-tos, bays and trees along the edges pull it down), BBR may count an
                    # attic storey, or the storey height is a guess. The simple roofs that come
                    # closest to the scan are tried, closest first: the first whose eave the
                    # storeys fit under (1.5 m over the top floor) stands in, marked approximate.
                    alternative = None
                    for candidate, note in approximate_roofs(
                        open_ring(simplified["ring"]),
                        measured,
                        grids["surface"]["grid"],
                        measured["party_edges"],
                        measured["ground_z"],
                        outline.get("roof_z"),
                        upper_levels=True,
                    ):
                        eave_m = candidate["eave_z"] - measured["ground_z"]
                        height = (
                            storey_height_mm
                            if height_source == "given"
                            else suggested_storey_height_mm(eave_m, count)
                        )
                        if height and eave_m * 1000 - (count - 1) * height >= 1500:
                            alternative = (candidate, note, height)
                            break
                    if alternative:
                        candidate, note, height = alternative
                        if height_source != "given":
                            storey_height_mm, height_source = height, "DHM"
                        measured["roof_suggestion"] = candidate
                        measured["eave_z"] = candidate["eave_z"]
                        measured["eave_height_m"] = round(
                            candidate["eave_z"] - measured["ground_z"], 2
                        )
                        measured["warnings"].append(
                            "The fitted roof's eave stands too low for the storeys under it. "
                            + note
                        )
                    else:
                        measured["warnings"].append(
                            "No roof"
                            + (", not even the approximate one" if roof.get("approximate") else "")
                            + ": the top storey's floor is less than 1.5 m below the measured "
                            "eave. BBR may count an attic storey; pass --storeys and "
                            "--storey-height-mm, or model the roof by hand"
                        )
                        measured["roof_suggestion"] = None
            elif roof and roof["roof_type"] == "wings":
                # Walls are capped by the roof of the wing they stand under, so split the
                # outline where one wing's part of it ends and the next begins.
                outer = _split_ring(
                    outer,
                    [
                        [((x - e0) * 1000, (y - n0) * 1000) for x, y in wing["own"]]
                        for wing in roof["wings"]
                    ],
                )
                centre = _offset_inward(outer, wall_mm / 2)
            party = set(
                party_edges(
                    [(e0 + x / 1000, n0 + y / 1000) for x, y in outer],
                    [o["ring"] for o in found["features"] if o is not outline],
                )
            )
        if storey_height_mm is None:
            storey_height_mm = 2800
        project = Project(
            id=project_id,
            name=name,
            site=Site(
                address=site["address"],
                origin_easting_m=e0,
                origin_northing_m=n0,
                origin_elevation_m=measured["ground_z"] if measured else 0,
                vertical_datum="DVR90" if measured else "local",
                dar_id=site["dar_id"],
                bbr_id=site["bbr_id"],
                parcel_id=site["parcel_id"],
            ),
        )
        record_json = {
            "feature": outline,
            "provenance": found["provenance"],
            "derivation": {
                "origin_easting_m": e0,
                "origin_northing_m": n0,
                "wall_mm": wall_mm,
                "rule": "Exterior wall centre lines are the outline offset inward by half the "
                "wall thickness; the outline is the GeoDanmark roof edge.",
            },
        }
        if turn:
            record_json["derivation"]["north_angle_deg"] = turn
            record_json["derivation"]["rule"] += (
                " Local axes turned anticlockwise from the map grid by north_angle_deg, square "
                "to the main walls (tetragon.coordinates.model_to_map)."
            )
        sources = [
            self.workspace.attach_bytes(
                project,
                json.dumps(record_json, ensure_ascii=False, indent=2).encode(),
                "geodanmark-outline.json",
                "api",
                "GeoDanmark building outline (roof edge, DVR90 roof heights); not surveyed walls",
            ).id
        ]
        if bbr:
            sources.append(
                self.workspace.attach_bytes(
                    project,
                    json.dumps(bbr, ensure_ascii=False, indent=2).encode(),
                    "bbr.json",
                    "api",
                    "Registry snapshot; storey count and areas are not survey dimensions",
                ).id
            )
        if measured:
            sources.append(
                self.workspace.attach_bytes(
                    project,
                    json.dumps(measured, ensure_ascii=False, indent=2).encode(),
                    "dhm-heights.json",
                    "api",
                    "Danmarks Højdemodel ground, eave and ridge heights and roof pitch; estimates "
                    "from airborne laser scanning, not a survey",
                ).id
            )
        half = max(max(x for x, _ in outer), max(y for _, y in outer)) / 2000 + 20
        mid_e, mid_n = e0 + max(x for x, _ in outer) / 2000, n0 + max(y for _, y in outer) / 2000
        map_bbox = [mid_e - half, mid_n - half, mid_e + half, mid_n + half]
        self.workspace.attach_bytes(
            project,
            self.data.map_image(map_bbox),
            "site-map.png",
            "image",
            f"Dataforsyningen WMS forvaltning2/basis_kort; EPSG:25832 bbox {map_bbox}; 1200×1200 px",
        )
        # The plans governing the address (Plandata.dk), for the package: kept where the open
        # service answers, else the project is made without them, with a warning.
        planning_warning = None
        try:
            plans = self.data.planning(site["origin_easting_m"], site["origin_northing_m"])
        except ProviderError as error:
            plans, planning_warning = (
                None,
                (f"Plandata.dk gave no plans ({error}): the package names no local plan"),
            )
        if plans is not None:
            self.workspace.attach_bytes(
                project,
                json.dumps(plans, ensure_ascii=False, indent=2).encode(),
                "plandata.json",
                "api",
                "Plandata.dk: the adopted local plans and municipal plan framework areas at the "
                "address; the plans' own text governs",
            )
            limits = [
                (p["max_height_m"], p["number"])
                for p in plans["local_plans"]
                if isinstance(p.get("max_height_m"), (int, float))
            ]
            if measured and measured.get("ridge_height_m") is not None and limits:
                height, number = min(limits)
                if measured["ridge_height_m"] > height + 0.5:
                    planning_warning = (
                        f"The building's ridge stands {measured['ridge_height_m']:.1f} m up, above "
                        f"local plan {number}'s maximum height of {height:g} m: check the plan's "
                        "text before adding to it"
                    )
        # The address's registered parcel (Matriklen), for the site plan's plot boundary. A
        # project is made without it where Matriklen can't give it, with a warning.
        parcel_warning = None
        if site.get("parcel_id"):
            ring_xs = [x for x, _ in outline["ring"]]
            ring_ys = [y for _, y in outline["ring"]]
            bbox = [min(ring_xs) - 60, min(ring_ys) - 60, max(ring_xs) + 60, max(ring_ys) + 60]
            try:
                found_parcels = self.data.parcels(bbox, 200)
            except ProviderError as error:
                found_parcels = None
                parcel_warning = (
                    f"Matriklen gave no parcels ({error}): the site plan shows no plot boundary"
                )
            own = next(
                (
                    p
                    for p in (found_parcels or {}).get("features", [])
                    if p["id"] == site["parcel_id"]
                ),
                None,
            )
            if own is not None:
                exterior = max(
                    (polygon["exterior"] for polygon in own["polygons"]),
                    key=lambda ring: abs(_area(ring)),
                )
                if exterior[0] == exterior[-1]:
                    exterior = exterior[:-1]
                self.workspace.attach_bytes(
                    project,
                    json.dumps(
                        {
                            "parcel": own,
                            "exterior_local_mm": [
                                [
                                    round(((x - e0) * cos_t + (y - n0) * sin_t) * 1000, 1),
                                    round((-(x - e0) * sin_t + (y - n0) * cos_t) * 1000, 1),
                                ]
                                for x, y in exterior
                            ],
                            "provenance": found_parcels["provenance"],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ).encode(),
                    "matrikel-parcel.json",
                    "api",
                    "Matriklen parcel (jordstykke) of the address: the registered boundary; only "
                    "a surveyor fixes the legal one on site",
                )
            elif found_parcels is not None:
                parcel_warning = (
                    "The address's parcel is not among Matriklen's parcels around the building: "
                    "the site plan shows no plot boundary"
                )
        evidence = Evidence(status="estimated", source_ids=sources, note=OUTLINE_NOTE)
        assumed = {
            "assumed": Evidence(
                status="estimated",
                source_ids=sources[1:2] if bbr else [],
                note="Assumed storey height",
            ),
            "given": Evidence(status="estimated", source_ids=[], note="Given storey height"),
            "DHM": Evidence(
                status="estimated",
                source_ids=sources[-1:],
                note="DHM eave height over the storey count; includes the plinth and cornice",
            ),
            "DHM, top storey in the roof": Evidence(
                status="estimated",
                source_ids=sources[-1:],
                note="DHM eave height, less the roof's thickness, over the storeys below the "
                "roof; BBR counts the storey in the roof",
            ),
        }[height_source]
        levels, elements = [], []
        if plan:
            levels, elements = _part_elements(
                plan,
                e0,
                n0,
                count,
                storey_height_mm,
                wall_mm,
                [o["ring"] for o in found["features"] if o is not outline],
                measured["ground_z"],
                evidence,
                assumed,
                sources[:1] + sources[-1:],
            )
        for index in range(0 if not plan else count, count):
            storey_id = "ground" if index == 0 else f"floor_{index}"
            levels.append(
                Storey(
                    id=storey_id,
                    name="Ground floor" if index == 0 else f"Floor {index}",
                    elevation_mm=index * storey_height_mm,
                    height_mm=storey_height_mm,
                    parameter_evidence={"elevation_mm": assumed, "height_mm": assumed},
                )
            )
            elements.append(
                Slab(
                    id=f"{storey_id}_slab",
                    storey=storey_id,
                    outline=outer,
                    thickness_mm=SLAB_MM,
                    base_mm=-SLAB_MM,
                    evidence=evidence,
                )
            )
            for i, start in enumerate(centre):
                elements.append(
                    Wall(
                        id=f"{storey_id}_wall_{i + 1:02d}",
                        storey=storey_id,
                        start=start,
                        end=centre[(i + 1) % len(centre)],
                        height_mm=storey_height_mm - SLAB_MM,
                        thickness_mm=wall_mm,
                        role="exterior",
                        party_wall=i in party,
                        evidence=evidence,
                    )
                )
        roof = (measured or {}).get("roof_suggestion")
        roof_ids = []
        if roof and roof["roof_type"] == "outline":
            # One roof over the whole outline (its straight skeleton): the GeoDanmark outline
            # is the roof edge, so no further overhang. Party walls and measured high ends are
            # its gables; the top storey's walls stand to its top and are capped by it.
            from tetragon.heights import party_edges as edges_along

            top = levels[-1]
            ground = measured["ground_z"]
            in_metres = [(e0 + x / 1000, n0 + y / 1000) for x, y in outer]
            gables = party | set(edges_along(in_metres, roof["gable_segments"]))
            roof_ids = ["roof"]
            elements.append(
                Roof(
                    id="roof",
                    storey=top.id,
                    roof_type="outline",
                    # 30 mm past the outline, so no wall corner lies on the roof's edge (capping
                    # a wall there leaves a sliver standing); offsetting keeps every edge's index.
                    outline=[(round(x, 1), round(y, 1)) for x, y in _offset_inward(outer, -30)],
                    gable_edges=(
                        sorted(gables) if roof["pitch_deg"] or roof.get("profile") else []
                    ),
                    eaves_mm=round((roof["eave_z"] - ground) * 1000 - top.elevation_mm),
                    pitch_deg=roof["pitch_deg"],
                    profile=[
                        (round(run * 1000, 1), round(rise * 1000, 1))
                        for run, rise in roof.get("profile", [])
                    ],
                    overhang_mm=0,
                    length_mm=1,
                    width_mm=1,
                    evidence=Evidence(
                        status="estimated",
                        source_ids=sources[:1] + sources[-1:],
                        note=(
                            "Approximate roof: no roof form fits the laser-scanned surface "
                            "evenly, so the simple roof that comes closest to it stands in "
                            "(flat, or hipped with its pitch and flat top fitted to the scan); "
                            "model the real roof"
                            if roof.get("approximate")
                            else "Roof from the DHM over the GeoDanmark outline (its straight "
                            "skeleton): eave height, pitch and any change of slope (profile) "
                            "fitted to the laser-scanned surface, party walls and measured high "
                            "ends as gables"
                        ),
                    ),
                )
            )
            reach = (roof["top_bound_z"] - ground) * 1000 - top.elevation_mm + 500
            if in_roof:
                # The storey in the roof keeps only its walls under gables and on party lines;
                # the slopes are its other walls.
                elements = [
                    e
                    for e in elements
                    if not (
                        isinstance(e, Wall)
                        and e.storey == top.id
                        and int(e.id.rsplit("_", 1)[1]) - 1 not in gables
                    )
                ]
            for element in elements:
                if isinstance(element, Wall) and element.storey == top.id:
                    element.height_mm = round(max(element.height_mm, reach))
                    element.cap_by = ["roof"]
        elif roof:
            # The GeoDanmark outline is the roof edge, so the wings cover it with no further
            # overhang. A wing that runs into another is trimmed by it, so the two meet in
            # valleys without overlapping; the top storey's walls stand to the roofs' top and
            # are capped by them, filling gables and meeting the eaves.
            top = levels[-1]
            ground = measured["ground_z"]
            roof_ids = ["roof" if k == 0 else f"roof_{k + 1}" for k in range(len(roof["wings"]))]
            for k, wing in enumerate(roof["wings"]):
                elements.append(
                    Roof(
                        id=roof_ids[k],
                        storey=top.id,
                        origin=(
                            round((wing["corner"][0] - e0) * 1000),
                            round((wing["corner"][1] - n0) * 1000),
                        ),
                        length_mm=round(wing["length_m"] * 1000),
                        width_mm=round(wing["width_m"] * 1000),
                        eaves_mm=round((roof["eave_z"] - ground) * 1000 - top.elevation_mm),
                        pitch_deg=0 if wing["roof_type"] == "flat" else roof["pitch_deg"],
                        roof_type=wing["roof_type"],
                        overhang_mm=0,
                        rotation_deg=wing["angle_deg"],
                        trim_by=[roof_ids[wing["parent"]]] if wing["trim"] else [],
                        evidence=Evidence(
                            status="estimated",
                            source_ids=sources[:1] + sources[-1:],
                            note="Roof from the DHM: eave height and pitch fitted to the "
                            "laser-scanned surface, ends from party walls and the surface, "
                            "wings over the GeoDanmark outline",
                        ),
                    )
                )
            reach = (roof["top_bound_z"] - ground) * 1000 - top.elevation_mm + 500
            owns = [
                [((x - e0) * 1000, (y - n0) * 1000) for x, y in wing["own"]]
                for wing in roof["wings"]
            ]
            # Each wing's whole roof, its run into its parent included, in local mm.
            spans = [_wing_rectangle(wing, e0, n0) for wing in roof["wings"]]
            parents = [wing["parent"] for wing in roof["wings"]]

            def line(k):
                """Wing k and the wings it runs into, nearest first."""
                out = []
                while k is not None:
                    out.append(k)
                    k = parents[k]
                return out

            roofs_by_id = {e.id: e for e in elements if isinstance(e, Roof)}
            for element in elements:
                if not (isinstance(element, Wall) and element.storey == top.id):
                    continue
                element.height_mm = round(max(element.height_mm, reach))
                (x1, y1), (x2, y2) = element.start, element.end
                length = math.hypot(x2 - x1, y2 - y1)
                inset = min(wall_mm / length, 0.5) if length else 0.5
                # The wings whose part of the outline the wall stands in, one wall thickness in
                # from its ends (at a corner its end reaches that far into the next part).
                own = {
                    _nearest_part((x1 + (x2 - x1) * t, y1 + (y2 - y1) * t), owns)
                    for t in (inset, 0.5, 1 - inset)
                }
                samples = [
                    (x1 + (x2 - x1) * t, y1 + (y2 - y1) * t) for t in (0, 0.25, 0.5, 0.75, 1)
                ]
                caps = set(own)
                for k in own:
                    # A wing it joins reaches over its end at the junction: capped by that too.
                    for a in line(k)[1:]:
                        if any(_in_rectangle(q, spans[a]) for q in samples):
                            caps.add(a)
                element.cap_by = [roof_ids[k] for k in sorted(caps)]
                # A wing that runs on into this one passes through the wall above its own
                # roof: that roof is cut by the wall, which keeps its full height (the gable).
                for d in range(len(spans)):
                    if d not in caps and any(k in line(d) for k in own):
                        if any(_in_rectangle(q, spans[d]) for q in samples):
                            roofs_by_id[roof_ids[d]].trim_by.append(element.id)
        project.storeys, project.elements = levels, elements
        project.notes = (
            f"Created from GeoDanmark building {geodanmark_id}"
            + (f" and BBR building {site['bbr_id']}" if bbr else "")
            + f": {count} storeys ({count_source}), "
            f"{storey_height_mm:g} mm storey height ({height_source}), {wall_mm:g} mm exterior "
            f"walls, {SLAB_MM} mm slabs. {OUTLINE_NOTE}"
            + (f" {corners_note}." if corners_note else "")
        )
        if measured:
            project.notes += (
                f" DHM: ground {measured['ground_z']} m DVR90 (the model's zero), eave "
                f"{measured['eave_height_m']} m, ridge {measured['ridge_height_m']} m above ground, "
                f"roof {measured['roof_form']}"
                + (f" at about {measured['pitch_deg']}°" if measured["pitch_deg"] else "")
                + f"; {len(party)} walls on shared outline edges marked as party walls."
                + (
                    f" The roof steps down: {len(plan)} parts, each with its own storeys and "
                    "roof where one fits, the walls under each capped by it."
                    if plan
                    else (
                        (
                            " Roof over the outline"
                            if roof["roof_type"] == "outline"
                            else f" Roof: {len(roof_ids)} wing(s)"
                        )
                        + f" {_slopes_in_words(roof)}, eave "
                        f"{round(roof['eave_z'] - measured['ground_z'], 2)} m, the top storey's "
                        "walls capped by it."
                        + (
                            " It is an approximate stand-in: model the real roof."
                            if roof.get("approximate")
                            else ""
                        )
                    )
                    if roof
                    else " No roof: the roof doesn't rise evenly, or the outline suits neither "
                    "a roof over it nor rectangular wings; see dhm-heights.json."
                )
            )
        if turn:  # made on the map grid; now turned square to the main walls
            project = Project.model_validate(squared(project.model_dump(mode="json"), turn))
            project.notes += (
                f" Local axes square to the main walls, turned {turn:.1f}° anticlockwise from the "
                "map grid (the site's north angle): plans stand square on the sheet and "
                "elevations face the facades."
            )
        project = Project.model_validate(project.model_dump())
        from tetragon.layout import check_layout

        layout = check_layout(project)
        if not layout["valid"]:
            raise ValueError("Generated layout failed its check")
        saved = self.workspace.save(project)
        walls = sum(1 for e in saved.elements if isinstance(e, Wall))
        result = {
            "project_id": saved.id,
            "revision": saved.revision,
            "storeys": len(saved.storeys),
            "walls": walls,
        }
        if turn:
            result["north_angle_deg"] = turn
        if measured is not None:
            result["storey_height_mm"] = storey_height_mm
            result["storey_height_source"] = height_source
            result["party_walls"] = sum(
                1 for e in saved.elements if isinstance(e, Wall) and e.party_wall
            )
            result["heights"] = {
                key: measured[key]
                for key in (
                    "ground_z",
                    "eave_height_m",
                    "ridge_height_m",
                    "roof_top_height_m",
                    "pitch_deg",
                    "roof_form",
                    "warnings",
                )
            }
            result["roof"] = (
                {
                    "roof_type": "parts",
                    "parts": [
                        {
                            "storeys": part["storeys"],
                            "area_m2": part["area_m2"],
                            "roof": _roof_summary(part["roof"]),
                        }
                        for part in plan
                    ],
                }
                if plan
                else _roof_summary(roof)
            )
            notes = [n for n in (corners_note, parcel_warning, planning_warning) if n]
            if notes:
                result["heights"]["warnings"] = [*notes, *result["heights"]["warnings"]]
        elif corners_note or parcel_warning or planning_warning:
            result["warnings"] = [n for n in (corners_note, parcel_warning, planning_warning) if n]
        return result

    def inspect(self, project_id: str):
        project = self.workspace.load(project_id)
        directory = self.workspace.project_dir(project_id)
        pointer = contained(self.workspace.root, directory / "latest-build.json")
        result = {
            "project": project.model_dump(mode="json"),
            "warnings": project.quality_notes(),
            "build": None,
        }
        from tetragon.design_options import state
        from tetragon.layout import check_layout

        result["layout"] = check_layout(
            Project.model_validate(state(project.model_dump(mode="json")))
        )
        if pointer.exists():
            latest = json.loads(pointer.read_text())
            path = contained(
                self.workspace.root, directory / "builds" / latest["build_id"] / "report.json"
            )
            result["build"] = {
                **json.loads(path.read_text()),
                "is_current_revision": latest["revision"] == project.revision,
            }
        return result

    def build(self, project_id: str, formats=None, design=None):
        """A build of the project's current revision: the main model and each option set's
        primary option, or the options `design` ({set id: option id}) chooses."""
        return build(
            self.settings, self.workspace, self.workspace.load(project_id), formats, design
        )

    def package(
        self,
        project_id: str,
        *,
        sheets: bool = True,
        scale: int | None = None,
        paper: str = "A3",
        render: bool = False,
        design: dict | None = None,
    ):
        """A proposal package of the project's current revision: one folder and its zip, of
        one design (each option set's primary option, or those `design` chooses).

        It holds the model (FreeCAD and IFC), the drawing set and each sheet as PDF (with
        sheets=True the standard views are added first when the project has none, at the given
        scale, or the plans and the elevations and sections each at the largest standard scale
        that fits the paper), the
        schedules as CSV, the building schedule, optionally a Cycles render, and a manifest:
        the site, every source with its hash (sources are listed, not copied), how many
        elements are measured, documented or estimated, the model's warnings, the clash audit,
        the data attribution and every file's SHA-256. Nothing in it is a survey.
        """
        import shutil
        import zipfile

        from tetragon import __version__, schedules
        from tetragon.documentation import building_schedule

        project = self.workspace.load(project_id)
        if sheets and not project.drawings and project.elements:
            scales = scale or _fitting_scales(project, paper)
            self.create_sheets(project_id, project.revision, scale=scales, paper=paper)
            project = self.workspace.load(project_id)
        formats = ["fcstd", "ifc"] + (["pdf"] if project.drawings else [])
        if render:
            formats.append("mesh")
        built = self.build(project_id, formats, design)
        audit = self.audit_build(project_id, build_id=built["build_id"])
        directory = contained(
            self.workspace.root,
            self.workspace.project_dir(project_id) / "packages" / built["build_id"],
        )
        if directory.exists():
            shutil.rmtree(directory)
        (directory / "sheets").mkdir(parents=True)
        files = {}
        for export in map(Path, built["exports"]):
            if export.suffix.lower() == ".pdf" and export.name != "drawing-set.pdf":
                target = directory / "sheets" / export.name
            elif export.suffix.lower() in (".pdf", ".ifc", ".fcstd"):
                target = directory / export.name
            else:
                continue
            shutil.copyfile(export, target)
        from tetragon import design_options, phasing

        # The design built: the main model and the option of each set it chose.
        everything = design_options.state(project.model_dump(mode="json"), design)
        # The schedules are the proposal's; a phased project's building as it stood gets its
        # own, under schedules/existing (what is demolished is in those, not the proposal's).
        record = phasing.proposal(everything)
        sets = {"schedules": record}
        if phasing.phased(everything):
            sets["schedules/existing"] = phasing.state(everything, "existing")
        for folder, data in sets.items():
            (directory / folder).mkdir(parents=True)
            for kind, _ in schedules.available(data):
                text = schedules.delimited(schedules.table(data, kind))
                (directory / folder / f"{kind}.csv").write_text(text, encoding="utf-8")
        proposed = (
            project
            if record is everything
            else Project.model_validate(dict(record, drawings=[], sheets=[]))
        )
        atomic_json(directory / "building-schedule.json", building_schedule(proposed))
        if render:
            image = Path(self.render(project_id, built["build_id"])["image"])
            shutil.copyfile(image, directory / "render.png")
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                files[str(path.relative_to(directory))] = {
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "bytes": path.stat().st_size,
                }
        evidence = {}
        for element in project.elements:
            evidence[element.evidence.status] = evidence.get(element.evidence.status, 0) + 1
        danish = any(r.kind == "api" for r in project.references)
        # The laser-scan measurement's own warnings (an approximate roof, an estimated storey
        # count, corners cut): the reader of a package needs them as much as the build's.
        measured, planning = [], None
        folder = self.workspace.project_dir(project_id)
        for reference in project.references:
            if reference.name not in ("dhm-heights.json", "plandata.json"):
                continue
            try:
                data = json.loads(contained(folder, folder / reference.relative_path).read_text())
            except (OSError, ValueError):
                continue
            if reference.name == "dhm-heights.json":
                measured += [f"Laser scan: {w}" for w in data.get("warnings", [])]
            else:
                planning = {
                    key: data.get(key, []) for key in ("local_plans", "municipal_frameworks")
                }
                planning["note"] = (data.get("provenance") or {}).get("note")
        manifest = {
            "package": built["build_id"],
            **(
                {
                    "design": {
                        k: design_options.label(everything, v) for k, v in built["design"].items()
                    }
                }
                if built.get("design")
                else {}
            ),
            "project": {
                "id": project.id,
                "name": project.name,
                "revision": project.revision,
                "storeys": len(project.storeys),
                "elements": len(project.elements),
                **(
                    {
                        "phases": {
                            status: sorted(
                                e["id"]
                                for e in everything["elements"]
                                if phasing.status(e, "new") == status
                            )
                            for status in ("existing", "demolished", "new")
                        }
                    }
                    if phasing.phased(everything)
                    else {}
                ),
            },
            "site": project.site.model_dump(mode="json"),
            "evidence": evidence,
            "warnings": [*built.get("warnings", []), *measured],
            **({"planning": planning} if planning is not None else {}),
            "audit": {
                "status": audit["status"],
                "pairs_checked": audit["pairs_checked"],
                "clash_count": audit["clash_count"],
            },
            "sources": [
                {"name": r.name, "kind": r.kind, "sha256": r.sha256, "note": r.note}
                for r in project.references
            ],
            "attribution": [ATTRIBUTION] if danish else [],
            "note": "A proposal from registers, laser scans and photographs: every estimated "
            "dimension needs a survey before it is built.",
            "files": files,
            "made_with": f"Tetragon {__version__}",
        }
        atomic_json(directory / "manifest.json", manifest)
        lines = [
            f"{project.name} ({project.site.address or project.id})",
            f"Revision {project.revision}, package {built['build_id']}.",
            "",
            "building.ifc / building.FCStd  the model",
            "drawing-set.pdf, sheets/       plans, elevations and sections",
            "schedules/                     doors, windows, walls, floors, rooms",
            "building-schedule.json         levels, heights and unverified dimensions",
            "manifest.json                  sources, evidence, audit, file hashes",
            "",
            f"Elements: {', '.join(f'{n} {k}' for k, n in sorted(evidence.items())) or 'none'}.",
            f"Clash audit: {audit['clash_count']} clashes in {audit['pairs_checked']} pairs.",
            *[f"Note: {w}" for w in manifest["warnings"]],
            *_planning_lines(planning),
            manifest["note"],
            *manifest["attribution"],
        ]
        (directory / "README.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        archive = directory.with_suffix(".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    bundle.write(path, Path(built["build_id"]) / path.relative_to(directory))
        return {
            "project_id": project_id,
            "revision": project.revision,
            "build_id": built["build_id"],
            "directory": str(directory),
            "zip": str(archive),
            "files": sorted(files),
            "clash_count": audit["clash_count"],
            "warnings": manifest["warnings"],
        }

    def render(self, project_id: str, build_id: str, options=None):
        from tetragon.rendering import render

        return render(self.workspace, project_id, build_id, options)

    def inspect_sources(self, project_id):
        from tetragon.source_review import inspect_sources

        return inspect_sources(self.workspace, self.workspace.load(project_id))

    def measure_reference(self, project_id, reference_id, measurement):
        from tetragon.source_measurements import measure_reference

        return measure_reference(
            self.workspace, self.workspace.load(project_id), reference_id, measurement
        )

    def import_skraafoto_preview(
        self, project_id, expected_revision, catalogue_reference_id, item_id
    ):
        from tetragon.source_review import catalog_item, image_metadata

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before importing imagery")
        ref, item = catalog_item(self.workspace, project, catalogue_reference_id, item_id)
        try:
            url = item["assets"]["data"]["href"]
        except (KeyError, TypeError):
            raise ValueError("Catalogue item has no original image asset") from None
        if not isinstance(url, str):
            raise ValueError("Invalid original image asset URL")
        data = self.data.skraafoto_thumbnail(url)
        original = image_metadata(item)
        image = self.workspace.attach_bytes(
            project,
            data,
            "skraafoto-preview.jpg",
            "image",
            f"Skråfoto visual-selection preview; original item {item_id}; {original['direction']}; captured {original['captured_at']}. Not original resolution; original GSD must not be applied to preview pixels.",
        )
        metadata = {
            "kind": "skraafoto_preview",
            "catalogue_reference_id": ref.id,
            "catalogue_sha256": ref.sha256,
            "image_reference_id": image.id,
            "original": original,
            "original_data_url": url,
            "resolution_status": "Downsampled preview; not a full-resolution source",
        }
        self.workspace.attach_bytes(
            project,
            json.dumps(metadata, ensure_ascii=False).encode(),
            "skraafoto-preview-metadata.json",
            "api",
            "Preview provenance and original-image metadata",
        )
        updated = self.workspace.save(project, expected_revision)
        return {
            "project_id": project_id,
            "project_revision": updated.revision,
            "image_reference_id": image.id,
            "provenance": metadata,
        }

    def annotate(self, project_id, expected_revision, drawing_id, annotations, remove_ids=()):
        project = self.workspace.load(project_id)
        drawing = next((d for d in project.drawings if d.id == drawing_id), None)
        if drawing is None:
            raise ValueError("Unknown drawing ID")
        incoming = [DrawingAnnotation.model_validate(a) for a in annotations]
        if len({a.id for a in incoming}) != len(incoming):
            raise ValueError("Duplicate annotation IDs in batch")
        current = {a.id: a for a in drawing.annotations}
        if set(remove_ids) - current.keys():
            raise ValueError("Cannot remove unknown annotation IDs")
        for id in remove_ids:
            del current[id]
        current.update({a.id: a for a in incoming})
        drawing.annotations = list(current.values())
        return self.workspace.save(Project.model_validate(project.model_dump()), expected_revision)

    def _site_parcel(self, project):
        """The address's parcel from the project's matrikel-parcel.json, for a site plan:
        {"points": [[x, y], ...] closed, at most 100, "label", "source_id"}, or None."""
        reference = next((r for r in project.references if r.name == "matrikel-parcel.json"), None)
        if reference is None:
            return None
        folder = self.workspace.project_dir(project.id)
        try:
            data = json.loads(contained(folder, folder / reference.relative_path).read_text())
            ring = [tuple(p) for p in data["exterior_local_mm"]]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if len(ring) < 3:
            return None
        if len(ring) > 99:
            ring = _clean_ring([(round(x), round(y)) for x, y in ring], tolerance_mm=200.0)
            ring = ring[:: -(-len(ring) // 99)]
        # The label stands at the line's first corner: start at the corner furthest from any
        # wall, in the yard rather than on the building.
        walls = [(e.start, e.end) for e in project.elements if isinstance(e, Wall)]
        if walls:

            def clearance(point):
                return min(_segment_distance(point, a, b) for a, b in walls)

            start = max(range(len(ring)), key=lambda i: clearance(ring[i]))
            ring = ring[start:] + ring[:start]
        number = (data.get("parcel") or {}).get("matrikelnummer")
        return {
            "points": [[x, y] for x, y in [*ring, ring[0]]],
            "label": f"Matr.nr. {number}" if number else "Parcel boundary",
            "source_id": reference.id,
        }

    def create_sheets(
        self, project_id, expected_revision, scale=100, paper="A1", prefix="A", presentation=None
    ):
        from tetragon.documentation import standard_views

        project = self.workspace.load(project_id)
        # The address's parcel (outline-project's matrikel-parcel.json) on the site plan: at
        # the given scale, or a coarser one where the plot needs it; left off where it fits on
        # no standard scale.
        parcel = self._site_parcel(project)
        scales = dict(scale) if isinstance(scale, dict) else {"plan": scale, "elevation": scale}
        if parcel is not None:
            needed = _plot_scale(project, paper, parcel["points"])
            if needed is None:
                parcel = None
            else:
                scales["site"] = max(scales["plan"], needed)
        drawings = [
            Drawing.model_validate(d).model_dump(mode="json")
            for d in standard_views(project, scales, paper, prefix, presentation, parcel=parcel)
        ]
        collisions = {d["id"] for d in drawings} & {d.id for d in project.drawings}
        if collisions:
            raise ValueError(
                "View IDs already exist; update their definitions with apply_building_changes"
            )
        return self.apply(project_id, expected_revision, drawings=drawings)

    def set_sills(self, project_id, expected_revision, opening_ids, sill_above_floor_mm, evidence):
        import math

        if not math.isfinite(sill_above_floor_mm) or not 0 <= sill_above_floor_mm <= 10000:
            raise ValueError("Sill height must be 0–10000 mm above finished floor")
        project = self.workspace.load(project_id)
        selected = set(opening_ids)
        if not selected or len(selected) != len(opening_ids):
            raise ValueError("Select unique opening IDs")
        elements = {e.id: e for e in project.elements}
        storeys = {s.id: s for s in project.storeys}
        proof = Evidence.model_validate(evidence)
        for id in selected:
            e = elements.get(id)
            if not isinstance(e, Opening):
                raise ValueError("Unknown opening ID")
            e.sill_mm = (
                sill_above_floor_mm
                + storeys[e.storey].finished_floor_offset_mm
                - elements[e.host].base_mm
            )
            e.parameter_evidence["sill_mm"] = proof
        return self.workspace.save(Project.model_validate(project.model_dump()), expected_revision)

    def set_heads(self, project_id, expected_revision, opening_ids, head_above_floor_mm, evidence):
        """Preserve each sill and adjust opening height to a common head above its finished floor."""
        import math

        if not math.isfinite(head_above_floor_mm) or not 0 < head_above_floor_mm <= 10000:
            raise ValueError("Head height must be 0–10000 mm above finished floor")
        project = self.workspace.load(project_id)
        selected = set(opening_ids)
        if not selected or len(selected) != len(opening_ids):
            raise ValueError("Select unique opening IDs")
        elements = {e.id: e for e in project.elements}
        storeys = {s.id: s for s in project.storeys}
        proof = Evidence.model_validate(evidence)
        for id in selected:
            opening = elements.get(id)
            if not isinstance(opening, Opening):
                raise ValueError("Unknown opening ID")
            opening.height_mm = (
                head_above_floor_mm
                + storeys[opening.storey].finished_floor_offset_mm
                - elements[opening.host].base_mm
                - opening.sill_mm
            )
            opening.parameter_evidence["height_mm"] = proof
        return self.workspace.save(Project.model_validate(project.model_dump()), expected_revision)

    def balcony_sheets(self, project_id, expected_revision, balcony_id, scale=20):
        from tetragon.balcony_documentation import detail_views

        project = self.workspace.load(project_id)
        drawings = detail_views(project, balcony_id, scale)
        if {d["id"] for d in drawings} & {d.id for d in project.drawings}:
            raise ValueError(
                "Balcony detail IDs already exist; update their definitions explicitly"
            )
        return self.apply(project_id, expected_revision, drawings=drawings)

    def roof_edge_details(
        self,
        project_id,
        expected_revision,
        roof_id,
        wall_ids,
        projection_mm=180,
        depth_mm=300,
        replace_existing=False,
    ):
        from tetragon.roof_details import eaves_details

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before fitting roof details")
        elements = eaves_details(project, roof_id, wall_ids, projection_mm, depth_mm)
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Roof detail IDs already exist; explicitly request replacement to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def gutter_downpipes(
        self,
        project_id,
        expected_revision,
        gutter_id,
        offsets_mm,
        terrain_mm,
        setback_mm=0,
        bend_drop_mm=300,
        diameter_mm=90,
        wall_mm=2,
        replace_existing=False,
        add_fittings=False,
    ):
        from tetragon.rainwater import downpipe_details, rainwater_fittings

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before fitting downpipes")
        elements = downpipe_details(
            project,
            gutter_id,
            offsets_mm,
            terrain_mm,
            setback_mm,
            bend_drop_mm,
            diameter_mm,
            wall_mm,
        )
        if add_fittings:
            elements.extend(rainwater_fittings(elements[0], elements[1:]))
        if not replace_existing and {e["id"] for e in elements[1:]} & {
            e.id for e in project.elements
        }:
            raise ValueError(
                "Downpipe IDs already exist; explicitly request replacement to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def add_roof_rainwater(
        self,
        project_id,
        expected_revision,
        roof_id,
        *,
        eaves=None,
        outlets=None,
        family=None,
        downpipes=True,
        diameter_mm=90.0,
        wall_mm=2.0,
        terrain_mm=None,
        drain_mm=12000.0,
        replace_existing=False,
    ):
        """A roof's rainwater that connects, in one revision: a gutter run along each run of its
        eaves, with outlets and a downpipe from each down the facade to the ground
        (rainwater.roof_rainwater). `family`: the runs' gutter family, from the library. The
        roof's gutters along these eaves and the pipes in their outlets are replaced only with
        replace_existing."""
        from tetragon.library import FamilyLibrary
        from tetragon.properties import deletion
        from tetragon.rainwater import roof_rainwater

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding rainwater")
        gutter = FamilyLibrary(self.workspace).instantiate(family) if family else None
        result = roof_rainwater(
            project,
            roof_id,
            eaves=eaves,
            outlets=outlets,
            gutter=gutter,
            downpipes=downpipes,
            diameter_mm=diameter_mm,
            wall_mm=wall_mm,
            terrain_mm=terrain_mm,
            drain_mm=drain_mm,
        )
        if result["existing"] and not replace_existing:
            raise ValueError(
                f"Roof {roof_id} has gutters or downpipes already "
                f"({', '.join(result['existing'])}); pass replace_existing=true to regenerate"
            )
        new = {e["id"] for e in result["elements"]}
        data = project.model_dump(mode="json")
        gone = [i for i in result["existing"] if i not in new]
        removed, changed = deletion(data["elements"], gone) if gone else ([], [])
        saved = self.apply(
            project_id,
            expected_revision,
            elements=[*result["elements"], *(c for c in changed if c["id"] not in new)],
            remove_elements=sorted(removed) or None,
        )
        return {
            "project": saved.model_dump(mode="json"),
            "runs": result["runs"],
            "removed": sorted(removed),
        }

    def add_facade_mouldings(
        self,
        project_id,
        expected_revision,
        prefix,
        storey,
        z_mm,
        *,
        profile=None,
        profile_name="classical-cornice",
        profile_params=None,
        host_wall_id=None,
        side="left",
        perimeter_xy=None,
        breaks_mm=(),
        trim_start_mm=0.0,
        trim_end_mm=0.0,
        face_offset_mm=0.0,
        material="Rendered classical cornice",
        display_color=None,
        replace_existing=False,
    ):
        from tetragon.facade_details import facade_moulding_runs

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding mouldings")
        elements = facade_moulding_runs(
            project,
            prefix,
            storey,
            z_mm,
            profile=profile,
            profile_name=profile_name,
            profile_params=profile_params,
            host_wall_id=host_wall_id,
            side=side,
            perimeter_xy=perimeter_xy,
            breaks_mm=breaks_mm,
            trim_start_mm=trim_start_mm,
            trim_end_mm=trim_end_mm,
            face_offset_mm=face_offset_mm,
            material=material,
            display_color=display_color,
        )
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError("Moulding IDs already exist; pass replace_existing=true to regenerate")
        return self.apply(project_id, expected_revision, elements=elements)

    def add_window_hoods(
        self,
        project_id,
        expected_revision,
        opening_ids,
        side,
        *,
        prefix="whood",
        height_mm=145.0,
        projection_mm=115.0,
        ear_mm=110.0,
        gap_mm=20.0,
        material="Rendered window hood cornice",
        display_color=None,
        replace_existing=False,
    ):
        from tetragon.facade_details import window_hoods

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding window hoods")
        elements = window_hoods(
            project,
            opening_ids,
            side,
            prefix=prefix,
            height_mm=height_mm,
            projection_mm=projection_mm,
            ear_mm=ear_mm,
            gap_mm=gap_mm,
            material=material,
            display_color=display_color,
        )
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Window hood IDs already exist; pass replace_existing=true to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def add_entrance_portals(
        self,
        project_id,
        expected_revision,
        door_ids,
        side,
        *,
        prefix="portal",
        include_pilasters=True,
        step_height_mm=220.0,
        step_depth_mm=380.0,
        step_color="#9a958d",
        portal_color=None,
        replace_existing=False,
    ):
        from tetragon.facade_details import entrance_portals

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding entrance portals")
        elements, clear_zones = entrance_portals(
            project,
            door_ids,
            side,
            prefix=prefix,
            include_pilasters=include_pilasters,
            step_height_mm=step_height_mm,
            step_depth_mm=step_depth_mm,
            step_color=step_color,
            portal_color=portal_color,
        )
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Entrance portal IDs already exist; pass replace_existing=true to regenerate"
            )
        saved = self.apply(project_id, expected_revision, elements=elements)
        return {
            "project": saved.model_dump(mode="json"),
            "added": [e["id"] for e in elements],
            "clear_zones": {wid: [list(z) for z in zs] for wid, zs in clear_zones.items()},
        }

    def _walls(self, project, wall_ids):
        """The wall records of a project by id, in the order given; a ValueError naming any
        that is missing or not a wall."""
        by_id = {e["id"]: e for e in project["elements"]}
        missing = [w for w in wall_ids if w not in by_id or by_id[w]["kind"] != "wall"]
        if missing:
            raise ValueError(f"Not walls of this project: {', '.join(missing)}")
        if len(set(wall_ids)) != len(wall_ids):
            raise ValueError("A wall is named twice")
        return [by_id[w] for w in wall_ids]

    def roof_over_walls(
        self,
        project_id,
        expected_revision,
        wall_ids,
        *,
        pitch_deg=35.0,
        overhang_mm=400.0,
        rafter_cut="two_cut_plumb",
        fascia_depth_mm=20.0,
        thickness_mm=200.0,
        gable_wall_ids=(),
        roof_id=None,
        attach_walls=True,
        material=None,
        display_color=None,
    ):
        """Revit's Roof by Footprint with Pick Walls, for agents (placing.roof_by_walls): a roof
        on the outer faces of walls enclosing it, in any order, every edge sloping but those
        over `gable_wall_ids`, running `overhang_mm` past the faces, its underside meeting the
        walls' top there. With `attach_walls` the walls are capped by it and raised to reach
        it, so the gable walls become gables."""
        from tetragon import placing

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding a roof")
        data = project.model_dump(mode="json")
        walls = placing.walls_in_order(self._walls(data, list(wall_ids)))
        storeys = {w["storey"] for w in walls}
        if len(storeys) != 1:
            raise ValueError("The walls under a roof stand on one level")
        unknown = set(gable_wall_ids) - {w["id"] for w in walls}
        if unknown:
            raise ValueError(
                f"Gable walls not among the roof's walls: {', '.join(sorted(unknown))}"
            )
        template = {"kind": "roof", "pitch_deg": pitch_deg, "thickness_mm": thickness_mm}
        if pitch_deg == 0:
            template["roof_type"] = "flat"
        if material:
            template["material"] = material
        if display_color:
            template["display_color"] = display_color
        roof, attached = placing.roof_by_walls(
            data["elements"], walls, storeys.pop(), template, overhang_mm, rafter_cut
        )
        if roof_id:
            if roof_id in {e["id"] for e in data["elements"]}:
                raise ValueError(f"Element {roof_id} exists already")
            for wall in attached:
                wall["cap_by"] = [roof_id if c == roof["id"] else c for c in wall["cap_by"]]
            roof["id"] = roof_id
        if roof.get("rafter_cut") and fascia_depth_mm != 20:
            roof["fascia_depth_mm"] = fascia_depth_mm
        # Picked in order round the roof, edge i of its outline is wall i's.
        for index, wall in enumerate(walls):
            if wall["id"] in gable_wall_ids:
                roof = placing.slope_toggled(roof, index)
        elements = [roof, *attached] if attach_walls else [roof]
        return self.apply(project_id, expected_revision, elements=elements)

    def sweep_along_walls(
        self,
        project_id,
        expected_revision,
        wall_ids,
        height_mm=None,
        *,
        family=None,
        profile=None,
        kind="cornice",
        sweep_id=None,
        material=None,
        display_color=None,
        under_roof_id=None,
    ):
        """Revit's Wall Sweep along walls, for agents (placing.sweep_along_walls): a cornice
        or sweep on the walls' exterior faces at `height_mm` above their level (its profile's
        base), in any order along the run, mitred where they meet and closed round a building.
        Its section is a library family (`family`, e.g. "masonry-cornice") or an explicit
        `profile` [[x, y], ...] (x out from the face, y up). With `under_roof_id` instead of a
        height, its top is at that roof's lowest eave foot: a Two Cut - Plumb roof's level seat
        lies on it, the fascia over its front."""
        from tetragon import placing

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding a sweep")
        if (family is None) == (profile is None):
            raise ValueError("Give a sweep family or a profile, one of them")
        data = project.model_dump(mode="json")
        walls = placing.walls_in_order(self._walls(data, list(wall_ids)))
        storeys = {w["storey"] for w in walls}
        if len(storeys) != 1:
            raise ValueError("A wall sweep runs along walls of one level")
        storey = storeys.pop()
        if (height_mm is None) == (under_roof_id is None):
            raise ValueError("Give the sweep's height or the roof it runs under, one of them")
        record_id = sweep_id or placing.new_id(data["elements"], kind)
        values = {"id": record_id, "storey": storey, "path": []}
        if material:
            values["material"] = material
        if display_color:
            values["display_color"] = display_color
        if family is not None:
            record = self.families.instantiate(family, **values)
            if record["kind"] not in ("cornice", "sweep"):
                raise ValueError(f"{family} is a {record['kind']} family, not a sweep or cornice")
        else:
            record = {"kind": kind, "profile": profile, **values}
        if under_roof_id is not None:
            roof = next((e for e in data["elements"] if e["id"] == under_roof_id), None)
            if roof is None or roof["kind"] != "roof":
                raise ValueError(f"No roof {under_roof_id}")
            levels = {s["id"]: s["elevation_mm"] for s in data["storeys"]}
            feet = [e["bottom"] for e in placing.roof_eaves(roof, exact=True)]
            if not feet:
                raise ValueError(f"Roof {under_roof_id} has no eave")
            rise = max(y for _, y in record["profile"])
            height_mm = min(feet) + levels[roof["storey"]] - levels[storey] - rise
        record["path"] = placing.sweep_along_walls(walls, height_mm)
        return self.apply(project_id, expected_revision, elements=[record])

    def attach_walls(self, project_id, expected_revision, wall_ids, target_id, *, detach=False):
        """Revit's Attach Top/Base (or Detach Top/Base) for agents: the walls capped by the
        roof, floor or sweep `target_id` and raised to reach it, or let go of it and back to
        their level's height (placing.attached_tops, detached_tops)."""
        from tetragon import placing

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before attaching walls")
        data = project.model_dump(mode="json")
        walls = self._walls(data, list(wall_ids))
        target = next((e for e in data["elements"] if e["id"] == target_id), None)
        if target is None:
            raise ValueError(f"No element {target_id}")
        if detach:
            records = placing.detached_tops(walls, target, data["storeys"])
            if not records:
                raise ValueError(f"None of these walls is attached to {target_id}")
        else:
            records = placing.attached_tops(walls, target, data["storeys"])
        return self.apply(project_id, expected_revision, elements=records)

    def add_dormers(
        self,
        project_id,
        expected_revision,
        roof_id,
        points,
        *,
        width_mm=None,
        front_height_mm=None,
        roof_type=None,
        pitch_deg=None,
        window=True,
        window_width_mm=None,
        window_height_mm=None,
        material=None,
        roof_material=None,
        display_color=None,
        roof_display_color=None,
    ):
        """Dormers on roof `roof_id`, each with its front's middle at a plan point [x, y]
        (mm, the project's coordinates), as the workbench's Dormer tool places them
        (placing.dormer): the eave it stands over, its offset along it and its set-back read
        off the point. One batch, ids dormer_1, dormer_2, …; the build refuses a dormer that
        crosses a ridge, hip, valley or the eave, naming it."""
        from tetragon import placing

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding dormers")
        data = project.model_dump(mode="json")
        roof = next((e for e in data["elements"] if e["id"] == roof_id), None)
        if roof is None or roof["kind"] != "roof":
            raise ValueError(f"No roof {roof_id}")
        if not points:
            raise ValueError("Give at least one point")
        known, records = list(data["elements"]), []
        for point in points:
            record = placing.dormer(known, roof, tuple(point), None, width_mm, roof_type, window)
            for key, value in (
                ("front_height_mm", front_height_mm),
                ("pitch_deg", pitch_deg),
                ("material", material),
                ("roof_material", roof_material),
                ("display_color", display_color),
                ("roof_display_color", roof_display_color),
            ):
                if value is not None:
                    record[key] = value
            if record.get("window") is not None:
                if window_width_mm is not None:
                    record["window"]["width_mm"] = window_width_mm
                if window_height_mm is not None:
                    record["window"]["height_mm"] = window_height_mm
                record["window"] = placing.fitted_window(record)  # to this front and width
            records.append(record)
            known.append(record)
        return self.apply(project_id, expected_revision, elements=records)

    def set_wall_join(self, project_id, expected_revision, wall_id, other_id, join, butting=None):
        """Revit's Wall Joins for agents: the corner where two walls meet end to end joined
        `join` ("miter", "butt", "none" for Disallow Join, or "auto"); with "butt", `butting`
        names the wall that stops at the other's face (default: the one of lower priority)."""
        from tetragon import placing
        from tetragon.wall_joins import end_at, priority

        if join not in ("miter", "butt", "none", "auto"):
            raise ValueError("A join is miter, butt, none or auto")
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before setting a join")
        data = project.model_dump(mode="json")
        a, b = self._walls(data, [wall_id, other_id])
        point = next((a[k] for k in ("start", "end") if end_at(b, a[k])), None)
        corner = placing.join_corner([a, b], point, 1e-3) if point is not None else None
        if corner is None:
            raise ValueError(f"Walls {wall_id} and {other_id} don't meet end to end at a corner")
        if join == "butt":
            if butting is None:
                butting = max((a, b), key=priority)["id"]
            if butting not in (wall_id, other_id):
                raise ValueError("The butting wall is one of the two")
            records = []
            for wall, end in corner[1:]:
                record = dict(wall)
                record.pop(f"{end}_join", None)
                if wall["id"] == butting:
                    record[f"{end}_join"] = "butt"
                records.append(record)
        else:
            records = placing.joined_as(corner, join)
        return self.apply(project_id, expected_revision, elements=records)

    def set_phase(self, project_id, expected_revision, element_ids, created=None, demolished=None):
        """Revit's Phase Created and Phase Demolished for agents (tetragon.phasing): the
        elements built in `created` ("existing", the building as it stands, or "new", the work
        proposed) and demolished in `demolished` ("new", or "none" to keep them). A hosted
        element stands only while its host does, as in Revit: demolishing a wall demolishes its
        doors and windows (a roof, its dormers), and a new wall's openings are new."""
        from tetragon.phasing import phase_records

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before setting phases")
        data = project.model_dump(mode="json")
        records = phase_records(data["elements"], element_ids, created, demolished)
        return self.apply(project_id, expected_revision, elements=records)

    def demolish(self, project_id, expected_revision, element_ids):
        """Revit's Demolish: existing elements demolished in the new phase, with the doors,
        windows and dormers they host. They stay in the building as it stands and leave the
        proposal (tetragon.phasing)."""
        return self.set_phase(project_id, expected_revision, element_ids, demolished="new")

    # ---------------------------------------------------------------- design options

    def set_revisions(self, project_id, expected_revision, revisions=(), remove_ids=()):
        """Revit's Sheet Issues/Revisions (tetragon.revisions): revisions added or changed, in
        sequence (a new one after the last), and removed. A revision still clouded on a view
        or named by a sheet is refused: remove those first."""
        data = self._at_revision(project_id, expected_revision)
        rows = {r["id"]: r for r in data.get("revisions", [])}
        unknown = sorted(set(remove_ids) - rows.keys())
        if unknown:
            raise ValueError(f"Unknown revisions: {unknown}")
        for row in revisions:
            rows[row["id"]] = {**rows.get(row["id"], {}), **row}
        for revision_id in remove_ids:
            rows.pop(revision_id)
        data["revisions"] = list(rows.values())
        return self.workspace.save(Project.model_validate(data), expected_revision)

    def set_option_set(self, project_id, expected_revision, set_id, name, options, primary=None):
        """Revit's design options for agents (tetragon.design_options): an option set added or
        changed (New Option Set, New Option, Rename). `options` [{id, name}]; `primary` one of
        them, the first by default, or as it was."""
        from tetragon.design_options import with_set

        data = self._at_revision(project_id, expected_revision)
        changed = with_set(data, set_id, name, options, primary)
        return self.workspace.save(Project.model_validate(changed), expected_revision)

    def set_design_option(self, project_id, expected_revision, element_ids, option_id=None):
        """Revit's Add to Set: elements, and what they host, into a design option, or back into
        the main model for None."""
        from tetragon.design_options import assigned

        data = self._at_revision(project_id, expected_revision)
        return self.apply(
            project_id, expected_revision, elements=assigned(data, element_ids, option_id)
        )

    def make_primary_option(self, project_id, expected_revision, option_id):
        """Revit's Make Primary: the option its set's primary, the one builds make."""
        from tetragon.design_options import made_primary

        data = self._at_revision(project_id, expected_revision)
        return self.workspace.save(
            Project.model_validate(made_primary(data, option_id)), expected_revision
        )

    def accept_primary_option(self, project_id, expected_revision, set_id):
        """Revit's Accept Primary: the set's primary option joins the main model, its other
        options and their elements are deleted, and the set is gone."""
        from tetragon.design_options import accepted

        data = self._at_revision(project_id, expected_revision)
        return self.workspace.save(
            Project.model_validate(accepted(data, set_id)), expected_revision
        )

    def delete_design_option(self, project_id, expected_revision, option_id):
        """Revit's Delete option: an option that isn't primary, with its elements."""
        from tetragon.design_options import deleted

        data = self._at_revision(project_id, expected_revision)
        return self.workspace.save(
            Project.model_validate(deleted(data, option_id)), expected_revision
        )

    def add_roof_furniture(
        self,
        project_id,
        expected_revision,
        kind,
        params,
        *,
        replace_existing=False,
    ):
        from tetragon.roof_details import eave_gutter_assembly, firewall_parapet, roof_skylight

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding roof details")
        if kind == "gutter":
            elements = eave_gutter_assembly(**params)
        elif kind == "skylight":
            elements = roof_skylight(**params)
        elif kind == "firewall":
            elements = firewall_parapet(**params)
        else:
            raise ValueError("Roof furniture kind must be 'gutter', 'skylight', or 'firewall'")
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Roof furniture IDs already exist; pass replace_existing=true to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def audit_build(
        self,
        project_id,
        *,
        build_id=None,
        scan_storey="all",
        reuse_previous=True,
        jobs=4,
        include_rooms=False,
    ):
        """Run native FreeCAD B-Rep clash and optional room-enclosure QA on an immutable build.

        Automatically reuses the newest prior all-storey audit JSON of this project when
        `reuse_previous=True` so repeated checks recompute only changed solids.
        """
        import subprocess
        import time

        directory = self.workspace.project_dir(project_id)
        if not build_id:
            pointer = contained(self.workspace.root, directory / "latest-build.json")
            if not pointer.exists():
                raise ValueError("No build found; run build_project first")
            build_id = json.loads(pointer.read_text())["build_id"]
        build_dir = contained(self.workspace.root, directory / "builds" / build_id)
        if not (build_dir / "building.FCStd").is_file():
            raise ValueError(f"Build {build_id} has no building.FCStd archive")
        freecad = self.settings.find_freecad()
        if not freecad:
            raise RuntimeError("No FreeCAD Python runtime found; configure TETRAGON_FREECAD_PYTHON")
        audit_script = Path(__file__).resolve().parents[2] / "scripts" / "audit_build.py"
        if not audit_script.is_file():
            raise RuntimeError(f"Audit script missing: {audit_script}")

        audits_dir = contained(self.workspace.root, directory / "audits")
        audits_dir.mkdir(parents=True, exist_ok=True)
        reuse_path = None
        if reuse_previous and scan_storey == "all":
            candidates = sorted(
                (
                    p
                    for p in audits_dir.glob("*.json")
                    if p.is_file() and not p.name.startswith(f"{build_id}-")
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for cand in candidates:
                try:
                    prev = json.loads(cand.read_text())
                    if (
                        prev.get("build_id") != build_id
                        and (prev.get("intersection_scan") or {}).get("storey") == "all"
                    ):
                        reuse_path = cand
                        break
                except (ValueError, OSError):
                    continue

        out_path = audits_dir / f"{build_id}-{int(time.time() * 1000)}.json"
        cmd = [
            str(freecad),
            str(audit_script),
            str(build_dir),
            str(out_path),
            "--scan-storey",
            str(scan_storey),
            "--jobs",
            str(max(1, min(int(jobs), 16))),
        ]
        if include_rooms:
            cmd.append("--rooms")
        if reuse_path is not None:
            cmd += ["--reuse", str(reuse_path)]

        env = dict(os.environ)
        src_dir = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = (
            f"{src_dir}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_dir
        )
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not out_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(f"Native geometry audit failed: {detail}")
        report = json.loads(out_path.read_text())
        scan = report.get("intersection_scan") or {}
        findings = scan.get("findings") or []
        return {
            "project_id": project_id,
            "build_id": build_id,
            "audit_path": str(out_path),
            "geometry_validated": report.get("geometry_validated", 0),
            "status": scan.get("status", "unknown"),
            "pairs_checked": scan.get("pairs", 0),
            "clash_count": len(findings),
            "findings": findings[:50],
            "truncated": len(findings) > 50,
            "reuse": report.get("reuse"),
            "room_audit": report.get("room_audit"),
        }

    def prepare_site_reference(self, project_id, *, fetch_live=False, context_radius_m=None):
        """Generate model-aligned orthophoto ground, GeoDanmark 3D context buildings, and
        detected courtyard lawn/tree hints for Option C photoreal rendering."""
        from tetragon.site_reference import build_site_reference

        project_dir = self.workspace.project_dir(project_id)
        project_json = contained(self.workspace.root, project_dir / "project.json")
        if not project_json.is_file():
            raise ValueError(f"Unknown project: {project_id}")
        # Look for cached site directory in workspace cache or project directory.
        site_dir = project_dir / "site"
        if not (site_dir / "site.json").exists():
            alt_case = self.workspace.root / f"case-{project_id}" / "site"
            if (alt_case / "site.json").exists():
                site_dir = alt_case
        out_dir = contained(self.workspace.root, project_dir / "site-reference")
        bundle = build_site_reference(
            project_json,
            site_dir,
            out_dir,
            fetch_live=fetch_live,
            settings=self.settings,
            context_radius_m=context_radius_m,
        )
        return {
            "project_id": project_id,
            "bundle_path": str(out_dir / "site_reference.json"),
            "ortho_ground_image": bundle["ortho_ground"]["image"],
            "ortho_ground_extent_m": bundle["ortho_ground"]["extent_m"],
            "context_buildings_count": bundle["context_buildings_count"],
            "detected_greens": bundle["detected_greens"],
        }

    def restore(self, project_id: str, revision: int, expected_revision: int):
        if revision < 0:
            raise ValueError("Revision must be nonnegative")
        path = contained(
            self.workspace.root,
            self.workspace.project_dir(project_id) / "history" / f"{revision}.json",
        )
        project = Project.model_validate_json(path.read_text())
        if project.id != project_id:
            raise ValueError("History project ID mismatch")
        return self.workspace.save(project, expected_revision)
