"""The same transactional operations back the CLI and MCP tools."""

import hashlib
import json
import math
import os
import re
import statistics
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from tetragon.config import Settings
from tetragon.engine import build
from tetragon.errors import HostInUse, UnknownIds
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
from tetragon.providers import DanishData, ProviderError, redact_payload
from tetragon.storage import ConflictError, Workspace, atomic_json, contained, safe_build_id

ATTRIBUTION = "Indeholder data fra Styrelsen for Dataforsyning og Infrastruktur / Datafordeler"
DIRECTIONS = ("north", "east", "south", "west", "nadir")
# Where an oblique Skråfoto camera looks, as a compass bearing: it sees the facades facing the
# other way (a "north" photo looks north, at south-facing walls).
LOOKING = {"north": 0.0, "east": 90.0, "south": 180.0, "west": 270.0}


def facing_photos(choices, facing_deg, limit=3, least=0.25):
    """The oblique photos of _skraafoto_choices that see a facade facing `facing_deg` (its
    exterior normal's compass bearing), most squarely first, the newest first among those
    looking the same way: [photo + {"facing": cosine, 1 square on}]. Photos seeing it at a
    glance (cosine under `least`), from behind or from above (nadir) are left out."""
    seen = []
    for photo in choices:
        looking = LOOKING.get(photo.get("direction"))
        if looking is None:
            continue
        facing = math.cos(math.radians(facing_deg - (looking + 180.0)))
        if facing >= least:
            seen.append({**photo, "facing": round(facing, 3)})
    order = {id(p): i for i, p in enumerate(seen)}  # choices come newest first per direction
    seen.sort(key=lambda p: (-p["facing"], order[id(p)]))
    return seen[:limit]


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


def _unknown(kind, ids):
    return f"Cannot remove unknown {kind} IDs: {', '.join(sorted(ids))}"


def merged_batch(
    data: dict,
    *,
    storeys=None,
    elements=None,
    drawings=None,
    rooms=None,
    sheets=None,
    grids=None,
    room_separators=None,
    trees=None,
    plantings=None,
    view_filters=None,
    scope_boxes=None,
    remove_scope_boxes=None,
    model_lines=None,
    remove_model_lines=None,
    detail_families=None,
    remove_elements=None,
    remove_drawings=None,
    remove_sheets=None,
    remove_grids=None,
    remove_room_separators=None,
    remove_rooms=None,
    remove_trees=None,
    remove_plantings=None,
    notes=None,
) -> dict:
    """A project's JSON with a batch applied: whole records upserted by id, then removals. Not
    validated; unknown ids to remove and duplicate ids in the batch are refused."""
    for name, incoming in [
        ("storeys", storeys),
        ("elements", elements),
        ("drawings", drawings),
        ("rooms", rooms),
        ("sheets", sheets),
        ("grids", grids),
        ("room_separators", room_separators),
        ("trees", trees),
        ("plantings", plantings),
        ("view_filters", view_filters),
        ("scope_boxes", scope_boxes),
        ("model_lines", model_lines),
        ("detail_families", detail_families),
    ]:
        if incoming is not None:
            indexed = {row["id"]: row for row in data.get(name, [])}
            times = Counter(row["id"] for row in incoming)
            if twice := [i for i, n in times.items() if n > 1]:
                raise ValueError(f"Duplicate {name} IDs in batch: {', '.join(twice[:20])}")
            indexed.update({row["id"]: row for row in incoming})
            data[name] = list(indexed.values())
    if drawings:  # dependent views follow their parent, whichever way it is saved
        from tetragon.scope_boxes import dependents_following

        followers = {row["id"]: row for row in dependents_following(data["drawings"], drawings)}
        data["drawings"] = [followers.get(row["id"], row) for row in data["drawings"]]
    if remove_model_lines:
        missing = set(remove_model_lines) - {row["id"] for row in data.get("model_lines", [])}
        if missing:
            raise UnknownIds("model line", missing, _unknown("model line", missing))
        data["model_lines"] = [row for row in data.get("model_lines", [])
                               if row["id"] not in remove_model_lines]  # fmt: skip
    if remove_scope_boxes:
        missing = set(remove_scope_boxes) - {row["id"] for row in data.get("scope_boxes", [])}
        if missing:
            raise UnknownIds("scope box", missing, _unknown("scope box", missing))
        data["scope_boxes"] = [row for row in data.get("scope_boxes", [])
                               if row["id"] not in remove_scope_boxes]  # fmt: skip
    if remove_elements:
        missing = set(remove_elements) - {row["id"] for row in data["elements"]}
        if missing:
            raise UnknownIds("element", missing, _unknown("element", missing))
        data["elements"] = [row for row in data["elements"] if row["id"] not in remove_elements]
        # An opening or dormer can't stand without its host (as validation would refuse).
        orphans = {}
        for row in data["elements"]:
            if row.get("host") in remove_elements:
                orphans.setdefault(row["host"], []).append(row["id"])
        if orphans:
            raise HostInUse(orphans)
    if remove_drawings:
        missing = set(remove_drawings) - {row["id"] for row in data["drawings"]}
        if missing:
            raise UnknownIds("drawing", missing, _unknown("drawing", missing))
        # A view's callouts and dependents go with it, as Revit deletes them with their parent.
        removed, grown = set(remove_drawings), True
        while grown:
            callouts = {row["id"] for row in data["drawings"]
                        if row.get("callout_of") in removed
                        or row.get("dependent_of") in removed}  # fmt: skip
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
            raise UnknownIds("sheet", missing, _unknown("sheet", missing))
        data["sheets"] = [row for row in data["sheets"] if row["id"] not in remove_sheets]
    if remove_grids:
        missing = set(remove_grids) - {row["id"] for row in data.get("grids", [])}
        if missing:
            raise UnknownIds("grid", missing, _unknown("grid", missing))
        data["grids"] = [row for row in data["grids"] if row["id"] not in remove_grids]
    if remove_room_separators:
        rows = data.get("room_separators", [])
        if missing := set(remove_room_separators) - {row["id"] for row in rows}:
            raise UnknownIds("room separator", missing, _unknown("room separator", missing))
        data["room_separators"] = [r for r in rows if r["id"] not in remove_room_separators]
    if remove_rooms:
        if missing := set(remove_rooms) - {row["id"] for row in data["rooms"]}:
            raise UnknownIds("room", missing, _unknown("room", missing))
        data["rooms"] = [row for row in data["rooms"] if row["id"] not in remove_rooms]
    for name, label, removed in (("trees", "tree", remove_trees),
                                 ("plantings", "planting", remove_plantings)):  # fmt: skip
        if removed:
            rows = data.get(name, [])
            if missing := set(removed) - {row["id"] for row in rows}:
                raise UnknownIds(label, missing, _unknown(label, missing))
            data[name] = [row for row in rows if row["id"] not in removed]
    if notes is not None:
        data["notes"] = notes
    return data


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
        trees=None,
        plantings=None,
        view_filters=None,
        scope_boxes=None,
        remove_scope_boxes=None,
        model_lines=None,
        remove_model_lines=None,
        detail_families=None,
        remove_elements=None,
        remove_drawings=None,
        remove_sheets=None,
        remove_grids=None,
        remove_room_separators=None,
        remove_rooms=None,
        remove_trees=None,
        remove_plantings=None,
        notes=None,
    ) -> Project:
        project = self.workspace.load(project_id)
        data = merged_batch(
            project.model_dump(mode="json"),
            storeys=storeys,
            elements=elements,
            drawings=drawings,
            rooms=rooms,
            sheets=sheets,
            grids=grids,
            room_separators=room_separators,
            trees=trees,
            plantings=plantings,
            view_filters=view_filters,
            scope_boxes=scope_boxes,
            remove_scope_boxes=remove_scope_boxes,
            model_lines=model_lines,
            remove_model_lines=remove_model_lines,
            detail_families=detail_families,
            remove_elements=remove_elements,
            remove_drawings=remove_drawings,
            remove_sheets=remove_sheets,
            remove_grids=remove_grids,
            remove_room_separators=remove_room_separators,
            remove_rooms=remove_rooms,
            remove_trees=remove_trees,
            remove_plantings=remove_plantings,
            notes=notes,
        )
        return self.workspace.save(Project.model_validate(data), expected_revision)

    def _saved(self, project_id, data, expected_revision, dry_run=False):
        """workspace.save() of a whole changed project (`data`, its JSON), or with `dry_run` the
        same answer preview_apply gives a batch: whether it validates, its errors and what it
        would change, saving nothing. A stale revision is refused either way."""
        from pydantic import ValidationError

        if not dry_run:
            return self.workspace.save(Project.model_validate(data), expected_revision)
        from tetragon.changes import summary
        from tetragon.errors import validation_errors

        current = self.workspace.load(project_id)
        if current.revision != expected_revision:
            raise ConflictError(
                f"Revision conflict: expected {expected_revision}, the project is at "
                f"{current.revision}; reload the project before changing it"
            )
        result = {"dry_run": True, "valid": True, "errors": []}
        try:
            new = Project.model_validate(data)
        except ValidationError as error:
            return {**result, "project_id": project_id, "revision": current.revision,
                    "valid": False, "errors": validation_errors(error)}  # fmt: skip
        old = current.model_dump(mode="json")
        changes = summary(old, new.model_dump(mode="json"), new.quality_notes())
        # The project's revision as it stands, which a dry run leaves; a restored snapshot
        # carries its own.
        return {**result, **changes, "revision": current.revision}

    def preview_apply(self, project_id: str, expected_revision: int, **batch) -> dict:
        """apply() without saving: whether the batch would validate, its errors, and what it
        would change (tetragon.changes.summary). A stale revision is still refused."""
        from pydantic import ValidationError

        from tetragon.changes import summary
        from tetragon.errors import validation_errors

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError(
                f"Revision conflict: expected {expected_revision}, the project is at "
                f"{project.revision}; reload the project before changing it"
            )
        old = project.model_dump(mode="json")
        result = {"dry_run": True, "valid": True, "errors": []}
        try:
            new = Project.model_validate(merged_batch(project.model_dump(mode="json"), **batch))
        except ValidationError as error:
            return {**result, "project_id": project_id, "revision": project.revision,
                    "valid": False, "errors": validation_errors(error)}  # fmt: skip
        except ValueError as error:
            return {**result, "project_id": project_id, "revision": project.revision,
                    "valid": False, "errors": [{"loc": [], "msg": str(error)}]}  # fmt: skip
        return {**result, **summary(old, new.model_dump(mode="json"), new.quality_notes())}

    # ---------------------------------------------------------------- editing by what changes

    def _editing(self, project_id, expected_revision):
        """The project, refused as a conflict unless it is at `expected_revision`."""
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before changing it")
        return project

    def _save_edit(
        self, project, expected_revision, elements=(), remove=(), drawings=(), grids=(),
        dry_run=False, **extras,
    ) -> dict:  # fmt: skip
        """Save an edit (tetragon.edits.batch: pins, phases, gutters following their roof),
        or with `dry_run` say what it would change. Records equal to the project's are left
        out; an edit that changes nothing saves nothing (`unchanged`). Returns {"project",
        **notes, **extras}, or the dry run's result (preview_apply) with the same extras."""
        from tetragon.changes import summary
        from tetragon.edits import batch

        data = project.model_dump(mode="json")

        def new(records, current):
            by_id = {r["id"]: r for r in current}
            return [r for r in records if by_id.get(r["id"]) != r]

        elements = new(elements, data["elements"])
        drawings = new(drawings, data["drawings"])
        grids = new(grids, data.get("grids", []))
        if not (elements or remove or drawings or grids):
            if dry_run:
                return {"dry_run": True, "valid": True, "errors": [], "unchanged": True,
                        **summary(data, data, project.quality_notes()), **extras}  # fmt: skip
            return {"project": data, "unchanged": True, **extras}
        changes, notes = batch(data, elements, remove, drawings, grids)
        if dry_run:
            preview = self.preview_apply(project.id, expected_revision, **changes)
            return {**preview, **notes, **extras}
        saved = self.apply(project.id, expected_revision, **changes)
        return {"project": saved.model_dump(mode="json"), **notes, **extras}

    def set_parameters(
        self, project_id, expected_revision, ids, values, evidence=None, dry_run=False,
        change_by=None,
    ):  # fmt: skip
        """Set named fields on elements without resending their records (tetragon.edits
        .parameters_set), as Revit's Properties palette sets them."""
        from tetragon.edits import parameters_set

        project = self._editing(project_id, expected_revision)
        if evidence is not None:
            evidence = Evidence.model_validate(evidence).model_dump(mode="json")
        records = parameters_set(project.model_dump(mode="json"), ids, values, evidence, change_by)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run)

    def cut_shaft(self, project_id, expected_revision, outline, base_level, top_level,
                  dry_run=False):  # fmt: skip
        """Revit's Shaft Opening: the outline cut as an opening into the floors and ceilings
        between two levels (tetragon.placing.shaft_cut)."""
        from tetragon.placing import shaft_cut

        project = self._editing(project_id, expected_revision)
        records = shaft_cut(project.model_dump(mode="json"), outline, base_level, top_level)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               cut=[r["id"] for r in records])  # fmt: skip

    def stack_stair(self, project_id, expected_revision, stair_id, top_level, railings=True,
                    dry_run=False):  # fmt: skip
        """Revit's Multistory Stairs: the stair (and its railings) repeated on each level up to
        the top level (tetragon.placing.stacked_stairs)."""
        from tetragon.placing import stacked_stairs

        project = self._editing(project_id, expected_revision)
        records = stacked_stairs(project.model_dump(mode="json"), stair_id, top_level, railings)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               added=[r["id"] for r in records])  # fmt: skip

    def add_stair(self, project_id, expected_revision, storey_id, start=None, picks=None,
                  width_mm=None, winders=False, riser_lines=None, runs=None, landings=None,
                  centre=None, clockwise=False, railings=True, dry_run=False):  # fmt: skip
        """Revit's Stair, as the workbench draws one: by its runs (`start` and `picks`,
        placing.stair_layout, its quarter turns wound with `winders`), by sketch (riser lines,
        placing.sketched_stair, split into runs with landings where they gap or turn, or `runs`
        given), or spiral (`centre` and `start`, placing.spiral_stair); with railings on both
        sides of each run (placing.stair_railings) unless `railings` is False."""
        from tetragon import placing

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        ways = [picks is not None, bool(riser_lines or runs), centre is not None]
        if sum(ways) != 1:
            raise ValueError("Give one way to draw the stair: start and picks (by its runs), "
                             "riser_lines or runs (by sketch), or centre and start (spiral)")  # fmt: skip
        if picks is not None:
            if start is None:
                raise ValueError("A stair by its runs starts at the middle of its first riser")
            layout = placing.stair_layout(data, storey_id, start, picks,
                                          width_mm or placing.STAIR_WIDTH_MM)  # fmt: skip
            stair = placing.stair_record(layout)
            if winders and stair["landings"]:
                stair = placing.with_winders(stair)
        elif centre is not None:
            if start is None:
                raise ValueError("A spiral stair needs its first riser's outer end (start)")
            stair = placing.spiral_stair(data, storey_id, centre, start, width_mm, clockwise)
        else:
            groups = runs or placing.riser_runs(riser_lines)
            stair = placing.sketched_stair(data, storey_id, [], runs=groups, landings=landings)
        records = [stair]
        if railings:
            records += placing.stair_railings([*data["elements"], stair], stair)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               added=[r["id"] for r in records])  # fmt: skip

    def add_ramp(self, project_id, expected_revision, storey_id, start, end, width_mm=1200.0,
                 rise_mm=None, railings=True, dry_run=False, via=None, max_flight_mm=None,
                 landing_mm=1500.0, arc_centre=None, arc_clockwise=False):  # fmt: skip
        """Revit's Ramp by its runs: a sloped floor and its railings (tetragon.placing.ramp),
        or, turning at `via` or split by `max_flight_mm`, flights with flat landings between
        them (tetragon.placing.ramp_run), or along the arc about `arc_centre`
        (tetragon.placing.curved_ramp)."""
        from tetragon.placing import curved_ramp, ramp, ramp_run

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        if arc_centre is not None:
            if via or max_flight_mm is not None:
                raise ValueError("A curved ramp is one arc: no via or max_flight_mm")
            records, notes = curved_ramp(data, storey_id, start, end, arc_centre,
                                         arc_clockwise, width_mm, rise_mm,
                                         railings=railings)  # fmt: skip
        elif via or max_flight_mm is not None:
            points = [start, *(via or []), end]
            records, notes = ramp_run(data, storey_id, points, width_mm, rise_mm,
                                      railings=railings, max_flight_mm=max_flight_mm,
                                      landing_mm=landing_mm)  # fmt: skip
        else:
            records, notes = ramp(data, storey_id, start, end, width_mm, rise_mm,
                                  railings=railings)  # fmt: skip
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               added=[r["id"] for r in records], ramp_notes=notes)  # fmt: skip

    def cut_roof_opening(self, project_id, expected_revision, roof_id, outline=None,
                         cut="vertical", remove=None, dry_run=False):  # fmt: skip
        """Revit's roof opening (tetragon.placing.roof_opened): a plan outline cut through a
        roof, vertical or by face, or its opening number `remove` (from 1) taken away. A Roof by
        Extrusion's opening is a void it is cut by (placing.extruded_roof_opened)."""
        from tetragon import placing
        from tetragon.placing import roof_opened

        project = self._editing(project_id, expected_revision)
        elements = project.model_dump(mode="json")["elements"]
        roof = next((e for e in elements if e["id"] == roof_id
                     and (e["kind"] == "roof" or placing.is_extruded_roof(e))), None)  # fmt: skip
        if roof is None:
            raise ValueError(f"There is no roof {roof_id}")
        if placing.is_extruded_roof(roof):
            voids = placing.extruded_roof_openings(elements, roof)
            if remove is not None:
                if not 1 <= remove <= len(voids):
                    raise ValueError(f"Roof {roof_id} has {len(voids)} openings: no opening "
                                     f"{remove}")  # fmt: skip
                gone = voids[remove - 1]["id"]
                record = {**roof, "trim_by": [i for i in roof["trim_by"] if i != gone]}
                return self._save_edit(project, expected_revision, [record], remove=[gone],
                                       dry_run=dry_run, openings=len(voids) - 1)  # fmt: skip
            if not outline:
                raise ValueError("Give the opening's plan outline, or remove=n")
            void, record = placing.extruded_roof_opened({"storeys": project.model_dump(
                mode="json")["storeys"], "elements": elements}, roof, outline, cut)  # fmt: skip
            return self._save_edit(project, expected_revision, [void, record], dry_run=dry_run,
                                   openings=len(voids) + 1)  # fmt: skip
        if remove is not None:
            openings = roof.get("openings", [])
            if not 1 <= remove <= len(openings):
                raise ValueError(
                    f"Roof {roof_id} has {len(openings)} openings: no opening {remove}"
                )
            record = {**roof, "openings": openings[: remove - 1] + openings[remove:]}
            if not record["openings"]:
                record.pop("openings")
        else:
            if not outline:
                raise ValueError("Give the opening's plan outline, or remove=n")
            record = roof_opened(roof, outline, cut)
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               openings=len(record.get("openings", [])))  # fmt: skip

    def cut_wall_opening(self, project_id, expected_revision, wall_id, offset_mm=None,
                         width_mm=None, sill_mm=0.0, height_mm=2100.0, remove=None,
                         dry_run=False):  # fmt: skip
        """Revit's Wall Opening (tetragon.placing.wall_cut): a rectangular hole cut in a wall,
        or its opening number `remove` (from 1) taken away."""
        from tetragon.placing import wall_cut

        project = self._editing(project_id, expected_revision)
        wall = next((e for e in project.model_dump(mode="json")["elements"]
                     if e["id"] == wall_id and e["kind"] == "wall"), None)  # fmt: skip
        if wall is None:
            raise ValueError(f"There is no wall {wall_id}")
        if remove is not None:
            cuts = wall.get("cuts", [])
            if not 1 <= remove <= len(cuts):
                raise ValueError(f"Wall {wall_id} has {len(cuts)} openings: no opening {remove}")
            record = {**wall, "cuts": cuts[: remove - 1] + cuts[remove:]}
            if not record["cuts"]:
                record.pop("cuts")
        else:
            record = wall_cut(wall, sill_mm=sill_mm, height_mm=height_mm, offset_mm=offset_mm,
                              width_mm=width_mm)  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               cuts=len(record.get("cuts", [])))  # fmt: skip

    def add_wall_reveal(self, project_id, expected_revision, wall_ids, z_mm, height_mm=20.0,
                        depth_mm=20.0, side="exterior", remove=False, dry_run=False,
                        direction="horizontal", offset_mm=None, profile="rectangular"):  # fmt: skip
        """Revit's Wall Reveal, horizontal along each of the walls or vertical at an offset
        along each (tetragon.placing.wall_revealed), or, with `remove`, their reveals taken
        away."""
        from tetragon.placing import wall_revealed

        project = self._editing(project_id, expected_revision)
        walls = {e["id"]: e for e in project.model_dump(mode="json")["elements"]
                 if e["kind"] == "wall"}  # fmt: skip
        missing = [w for w in wall_ids if w not in walls]
        if missing:
            raise ValueError(f"No walls {missing}")
        records = []
        for wall_id in wall_ids:
            wall = walls[wall_id]
            if remove:
                records.append({k: v for k, v in wall.items() if k != "reveals"})
            else:
                records.append(wall_revealed(wall, z_mm, height_mm, depth_mm, side, direction,
                                             offset_mm, profile))  # fmt: skip
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               walls=[r["id"] for r in records])  # fmt: skip

    def add_extruded_roof(self, project_id, expected_revision, storey_id, start, end, eaves_mm,
                          shape="barrel", span_mm=None, rise_mm=None, line=None,
                          thickness_mm=200.0, material=None, dry_run=False):  # fmt: skip
        """Revit's Roof by Extrusion (tetragon.placing.extruded_roof): a preset shape's line
        (barrel, gable, shed over span_mm rising rise_mm) or a given `line`, run start→end."""
        from tetragon.placing import extruded_roof, roof_line

        if line is None:
            if not span_mm or not rise_mm:
                raise ValueError("Give span_mm and rise_mm for a shape, or the roof's line")
            line = roof_line(shape, span_mm, rise_mm)
        project = self._editing(project_id, expected_revision)
        extra = {"material": material} if material else {}
        record = extruded_roof(project.model_dump(mode="json"), storey_id, start, end, line,
                               eaves_mm, thickness_mm, **extra)  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               added=[record["id"]])  # fmt: skip

    def list_model_groups(self, project_id):
        """Revit's Model Groups in a project (tetragon.model_groups.summary): each group's
        name and instances, their placements and member counts."""
        from tetragon.model_groups import summary

        return {
            "groups": summary(self.workspace.load(project_id).model_dump(mode="json")["elements"])
        }

    def list_detail_groups(self, project_id):
        """Revit's Detail Groups in a project (tetragon.detail_groups.summary): each group's
        name and instances, their views, placements and member counts."""
        from tetragon.detail_groups import summary

        return {"groups": summary(self.workspace.load(project_id).model_dump(mode="json"))}

    def detail_group(self, project_id, expected_revision, action, *, drawing_id=None, ids=None,
                     name=None, origin=None, group_id=None, at=None, rotation_deg=0.0,
                     instance_id=None, source_instance=None, dry_run=False):  # fmt: skip
        """Revit's Detail Groups (tetragon.detail_groups): "create" a group of a view's
        detailing, "place" an instance of it in a view seen the same way, "sync" its other
        instances from one, or "ungroup" one."""
        from tetragon import detail_groups as dg

        def needs(**given):
            missing = [k for k, v in given.items() if v in (None, [], "")]
            if missing:
                raise ValueError(f"A detail group's {action} needs {', '.join(missing)}")

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        if action == "create":
            needs(drawing_id=drawing_id, ids=ids, name=name)
            data, membership = dg.grouped(data, drawing_id, ids, name, origin)
            extras = {"group_id": membership["id"], "instance_id": membership["instance"],
                      "members": list(dict.fromkeys(ids))}  # fmt: skip
        elif action == "place":
            needs(group_id=group_id, drawing_id=drawing_id, at=at)
            data, instance = dg.placed(data, group_id, drawing_id, at, rotation_deg,
                                       source_instance)  # fmt: skip
            extras = {"instance_id": instance}
        elif action == "sync":
            needs(instance_id=instance_id)
            data, rebuilt = dg.synced(data, instance_id)
            extras = {"rebuilt": rebuilt}
        elif action == "ungroup":
            needs(instance_id=instance_id)
            data, members = dg.ungrouped(data, instance_id)
            extras = {"ungrouped": members}
        else:
            raise ValueError("action is create, place, sync or ungroup")
        return self._save_edit(project, expected_revision, drawings=data["drawings"],
                               dry_run=dry_run, **extras)  # fmt: skip

    def create_model_group(self, project_id, expected_revision, ids, name, origin=None,
                           dry_run=False):  # fmt: skip
        """Revit's Create Group (tetragon.model_groups.grouped): `ids`, with what their walls
        and roofs host, made a model group named `name`, its first instance."""
        from tetragon.model_groups import grouped

        project = self._editing(project_id, expected_revision)
        records = grouped(project.model_dump(mode="json")["elements"], ids, name, origin)
        membership = records[0]["group"]
        return self._save_edit(
            project, expected_revision, records, dry_run=dry_run, group_id=membership["id"],
            instance_id=membership["instance"], members=[r["id"] for r in records],
        )  # fmt: skip

    def place_model_group(self, project_id, expected_revision, group_id, at, rotation_deg=0.0,
                          source=None, dry_run=False):  # fmt: skip
        """Revit's Place Model Group (tetragon.model_groups.placed): a new instance of a group
        at a plan point, turned, copied from one of its instances."""
        from tetragon.model_groups import placed

        project = self._editing(project_id, expected_revision)
        records = placed(project.model_dump(mode="json")["elements"], group_id, at,
                         rotation_deg, source)  # fmt: skip
        return self._save_edit(
            project, expected_revision, records, dry_run=dry_run,
            instance_id=records[0]["group"]["instance"], members=[r["id"] for r in records],
        )  # fmt: skip

    def sync_model_group(self, project_id, expected_revision, instance_id, dry_run=False):
        """Revit's Finish Edit Group (tetragon.model_groups.synced): the group's other
        instances rebuilt from `instance_id` as it is now, each at its own placement; what
        their old members hosted and the annotations on them go with them (edits.deleted)."""
        from tetragon.edits import group_updated

        project = self._editing(project_id, expected_revision)
        update = group_updated(project.model_dump(mode="json"), instance_id)
        if not update["elements"] and not update["remove"]:
            return self._save_edit(project, expected_revision, dry_run=dry_run, rebuilt=[])
        return self._save_edit(
            project, expected_revision, update["elements"], update["remove"], update["drawings"],
            dry_run=dry_run, removed=update["remove"], members=update["members"],
            annotations_removed=update["annotations"],
        )  # fmt: skip

    def ungroup_model_group(self, project_id, expected_revision, instance_id, dry_run=False):
        """Revit's Ungroup (tetragon.model_groups.ungrouped): an instance's members as plain
        elements."""
        from tetragon.model_groups import ungrouped

        project = self._editing(project_id, expected_revision)
        records = ungrouped(project.model_dump(mode="json")["elements"], instance_id)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               ungrouped=[r["id"] for r in records])  # fmt: skip

    def join_geometry(self, project_id, expected_revision, first, second, action="join",
                      dry_run=False):  # fmt: skip
        """Revit's Join Geometry, Unjoin Geometry and Switch Join Order on two elements
        (tetragon.model_joins): `first` cuts `second` where they meet."""
        from tetragon import model_joins

        project = self._editing(project_id, expected_revision)
        elements = project.model_dump(mode="json")["elements"]
        actions = {"join": model_joins.joined, "unjoin": model_joins.unjoined,
                   "switch": model_joins.switched}  # fmt: skip
        if action not in actions:
            raise ValueError(f"action is one of {', '.join(actions)}")
        records = actions[action](elements, first, second)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               changed=[r["id"] for r in records])  # fmt: skip

    def add_paint(self, project_id, expected_revision, wall_ids, face="exterior",
                  material="Painted render", display_color=None, region_mm=None, dry_run=False,
                  outline_mm=None):  # fmt: skip
        """Revit's Paint (and Split Face with a wall's `region_mm` or a floor's, roof's or
        ceiling's plan `outline_mm`) on a face of each host (tetragon.placing.painted)."""
        from tetragon.placing import painted

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        records = []
        for wall_id in wall_ids:
            record = painted({**data, "elements": [*data["elements"], *records]}, wall_id, face,
                             material, display_color, region_mm, outline_mm)  # fmt: skip
            records.append(record)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               added=[r["id"] for r in records])  # fmt: skip

    def toposurface_from_dhm(self, project_id, expected_revision, storey_id, margin_m=20.0,
                             spacing_m=2.0, depth_mm=500.0, dry_run=False):  # fmt: skip
        """Revit's Toposurface from imported survey data: the ground round the project's
        elements, `margin_m` clear of them, sampled every `spacing_m` from Danmarks
        Højdemodel's terrain model (bare earth, DVR90) at the georeferenced site, as a
        toposurface on `storey_id` (tetragon.topography.sampled_points)."""
        from tetragon.coordinates import model_to_map
        from tetragon.placing import toposurface
        from tetragon.topography import sampled_points, survey_box

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        storey = next((s for s in data["storeys"] if s["id"] == storey_id), None)
        if storey is None:
            raise ValueError(f"There is no level {storey_id}")
        if not 0.4 <= spacing_m <= 10:
            raise ValueError("Sample the terrain every 0.4 to 10 m")
        box = survey_box(data["elements"], margin_m * 1000)
        corners = [model_to_map(project.site, (x, y, 0.0))
                   for x in (box[0], box[2]) for y in (box[1], box[3])]  # fmt: skip
        bbox = [min(c[0] for c in corners) - spacing_m, min(c[1] for c in corners) - spacing_m,
                max(c[0] for c in corners) + spacing_m, max(c[1] for c in corners) + spacing_m]  # fmt: skip
        fetched = self.data.elevation_grid(bbox, "terrain", min(spacing_m, 2.0))
        points = sampled_points(project.site, fetched["grid"].at, box, spacing_m * 1000,
                                storey["elevation_mm"])  # fmt: skip
        record = toposurface(data, storey_id, points, depth_mm)
        source = fetched["provenance"]
        record["evidence"] = {
            "status": "estimated",
            "note": (f"Sampled every {spacing_m:g} m from {source['provider']} "
                     f"({source['dataset']}, {source['height_datum']}), retrieved "
                     f"{source['retrieved_at'][:10]}"),
        }  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               added=[record["id"]], points=len(points),
                               provenance=source)  # fmt: skip

    def add_toposurface(self, project_id, expected_revision, storey_id, points, depth_mm=500.0,
                        contour_interval_mm=500.0, dry_run=False):  # fmt: skip
        """Revit's Toposurface (tetragon.placing.toposurface): the site's ground from points."""
        from tetragon.placing import toposurface

        project = self._editing(project_id, expected_revision)
        record = toposurface(project.model_dump(mode="json"), storey_id, points, depth_mm,
                             contour_interval_mm)  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               added=[record["id"]])  # fmt: skip

    def add_model_text(self, project_id, expected_revision, storey_id, position, text,
                       height_mm=300.0, depth_mm=20.0, rotation_deg=0.0,
                       orientation="vertical", align="left", base_mm=0.0, dry_run=False):  # fmt: skip
        """Revit's Model Text (tetragon.placing.model_text): letters built in 3D."""
        from tetragon.placing import model_text

        project = self._editing(project_id, expected_revision)
        record = model_text(project.model_dump(mode="json"), storey_id, position, text,
                            height_mm, depth_mm, rotation_deg, orientation, align, base_mm)  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               added=[record["id"]])  # fmt: skip

    def add_in_place_form(self, project_id, expected_revision, storey_id, outline=None,
                          height_mm=1000.0, base_mm=0.0, material="Concrete",
                          dry_run=False, void=False, top_outline=None, profile=None,
                          axis=None, mass=False):  # fmt: skip
        """Revit's Model In-Place: an Extrusion (tetragon.placing.in_place_form), a Blend with
        `top_outline` (in_place_blend) or a Revolve with `profile` and `axis`
        (in_place_revolution); a void cuts what it meets (tetragon.placing.void_cuts)."""
        from tetragon.placing import (
            in_place_blend,
            in_place_form,
            in_place_revolution,
            void_cuts,
        )

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        if profile is not None or axis is not None:
            if profile is None or axis is None or top_outline is not None:
                raise ValueError("A revolve takes its profile and axis, and no top_outline")
            record = in_place_revolution(data, storey_id, axis, profile, base_mm, material, void,
                                         mass)  # fmt: skip
        elif outline is None:
            raise ValueError("Give the form's outline (or a revolve's profile and axis)")
        elif top_outline is not None:
            record = in_place_blend(data, storey_id, outline, top_outline, height_mm, base_mm,
                                    material, void, mass)  # fmt: skip
        else:
            record = in_place_form(data, storey_id, outline, height_mm, base_mm, material, void,
                                   mass)  # fmt: skip
        cut = void_cuts(data, record) if void else []
        return self._save_edit(project, expected_revision, [record, *cut], dry_run=dry_run,
                               added=[record["id"]], cut=[r["id"] for r in cut])  # fmt: skip

    def add_ceiling(self, project_id, expected_revision, storey_id, room_id=None, wall_ids=None,
                    outline=None, like_id=None, height_mm=None, dry_run=False):  # fmt: skip
        """Revit's Ceiling in a room, by Pick Walls or a sketch (placing.ceiling_placed)."""
        from tetragon.placing import ceiling_placed

        project = self._editing(project_id, expected_revision)
        record = ceiling_placed(project.model_dump(mode="json"), storey_id, room_id, wall_ids,
                                outline, like_id, height_mm)  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               added=[record["id"]])  # fmt: skip

    def add_floor(self, project_id, expected_revision, storey_id, wall_ids=None, outline=None,
                  like_id=None, thickness_mm=None, dry_run=False):  # fmt: skip
        """Revit's Floor by Pick Walls or a sketch (tetragon.placing.floor_placed)."""
        from tetragon.placing import floor_placed

        project = self._editing(project_id, expected_revision)
        record = floor_placed(project.model_dump(mode="json"), storey_id, wall_ids, outline,
                              like_id, thickness_mm)  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               added=[record["id"]])  # fmt: skip

    def add_curtain_wall(
        self,
        project_id,
        expected_revision,
        storey_id,
        points,
        grid,
        height_mm=None,
        thickness_mm=150.0,
        closed=False,
        dry_run=False,
    ):
        """Revit's Curtain Wall drawn as a chain (tetragon.placing.curtain_walls)."""
        from tetragon.placing import curtain_walls

        project = self._editing(project_id, expected_revision)
        records = curtain_walls(project.model_dump(mode="json"), storey_id, points, grid,
                                height_mm, thickness_mm, closed)  # fmt: skip
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               added=[r["id"] for r in records])  # fmt: skip

    def add_curtain_system(self, project_id, expected_revision, form_id, faces,
                           u_spacing_mm=1500.0, v_spacing_mm=1500.0, mullion_width_mm=60.0,
                           panel_mm=24.0, depth_mm=150.0, dry_run=False):  # fmt: skip
        """Revit's Curtain System by Face (tetragon.placing.curtain_system_by_face)."""
        from tetragon.placing import curtain_system_by_face

        project = self._editing(project_id, expected_revision)
        record = curtain_system_by_face(project.model_dump(mode="json"), form_id, faces,
                                        u_spacing_mm, v_spacing_mm, mullion_width_mm, panel_mm,
                                        depth_mm)  # fmt: skip
        return self._save_edit(project, expected_revision, [record], dry_run=dry_run,
                               added=[record["id"]])  # fmt: skip

    def update_to_face(self, project_id, expected_revision, element_ids, dry_run=False):
        """Revit's Update to Face (tetragon.placing.updated_to_face)."""
        from tetragon.placing import updated_to_face

        project = self._editing(project_id, expected_revision)
        records = updated_to_face(project.model_dump(mode="json"), element_ids)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               updated=[r["id"] for r in records])  # fmt: skip

    def add_by_face(self, project_id, expected_revision, form_id, element, faces=None,
                    like_id=None, location="finish-exterior", dry_run=False):  # fmt: skip
        """Revit's Model by Face: walls on a form's sides (tetragon.placing.walls_by_face),
        floors at the levels it spans (floors_by_face) or a roof on its top (roofs_by_face: one
        per tier of a stepped revolution), of `like_id`'s type if given."""
        from tetragon.placing import floors_by_face, roofs_by_face, walls_by_face

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        like = None
        if like_id is not None:
            like = next((e for e in data["elements"] if e["id"] == like_id), None)
            wanted = {"wall": "wall", "floor": "slab", "roof": "roof"}.get(element)
            if like is None or like["kind"] != wanted:
                raise ValueError(f"{like_id} is no {element} to take the type of")
        if element == "wall":
            records = walls_by_face(data, form_id, faces or [], like, location)
        elif element == "floor":
            if faces:
                raise ValueError("Floors by face go in at the levels a form spans: no faces")
            records = floors_by_face(data, form_id, like)
        elif element == "roof":
            records = roofs_by_face(data, form_id, like, faces)
        else:
            raise ValueError("Model by Face makes walls, floors or roofs (curtain systems: "
                             "add_curtain_system)")  # fmt: skip
        return self._save_edit(project, expected_revision, records, dry_run=dry_run,
                               added=[r["id"] for r in records])  # fmt: skip

    def flip_elements(self, project_id, expected_revision, ids, which, dry_run=False):
        """Revit's Flip Hand and Flip Facing (tetragon.placing.flipped): doors' hinges or
        swing, windows' panes, walls turned round with their doors and windows."""
        from tetragon.placing import flipped

        project = self._editing(project_id, expected_revision)
        records = flipped(project.model_dump(mode="json")["elements"], ids, which)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run)

    def change_type(
        self, project_id, expected_revision, ids, source_id=None, family_id=None, dry_run=False
    ):
        """Revit's Type Selector: elements switched to another element's type or a family's,
        keeping their instance values (tetragon.edits.type_switched)."""
        from tetragon.edits import type_switched

        project = self._editing(project_id, expected_revision)
        if (source_id is None) == (family_id is None):
            raise ValueError("Give exactly one of source_id (an element) or family_id")
        family = self.families.instantiate(family_id) if family_id is not None else None
        data = project.model_dump(mode="json")
        records = type_switched(data, ids, source_id=source_id, family_record=family)
        return self._save_edit(project, expected_revision, records, dry_run=dry_run)

    def delete_elements(self, project_id, expected_revision, ids, dry_run=True):
        """Delete elements with what they host and the annotations on them, as Revit deletes
        a wall with its windows (tetragon.edits.deleted). A dry run (the default) lists the
        cascade and saves nothing."""
        from tetragon.edits import deleted

        project = self._editing(project_id, expected_revision)
        found = deleted(project.model_dump(mode="json"), ids)
        return self._save_edit(
            project, expected_revision, found["elements"], found["remove"], found["drawings"],
            dry_run=dry_run, removed=found["remove"], hosted=found["hosted"],
            annotations_removed=found["annotations"],
        )  # fmt: skip

    def modify_elements(self, project_id, expected_revision, operation, dry_run=False):
        """One of Modify's operations (move, copy, copy_to_levels, rotate, mirror, array,
        offset_wall, split, align, trim_to_corner: tetragon.edits.Operation), as the
        workbench's tools make it."""
        from pydantic import TypeAdapter

        from tetragon.edits import Operation, modified

        project = self._editing(project_id, expected_revision)
        if isinstance(operation, dict):
            operation = TypeAdapter(Operation).validate_python(operation)
        found = modified(project.model_dump(mode="json"), operation)
        return self._save_edit(
            project, expected_revision, found["elements"], found["remove"], found["drawings"],
            found["grids"], dry_run=dry_run, operation=operation.op, created=found["created"],
            skipped=found["skipped"],
        )  # fmt: skip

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
        dry_run=False,
    ) -> dict:
        """Save a project element's type as a library family; the project is not changed. With
        `dry_run`, the library's preview (FamilyLibrary.save)."""
        project = self.workspace.load(project_id).model_dump(mode="json")
        element = next((e for e in project["elements"] if e["id"] == element_id), None)
        if element is None:
            raise ValueError(f"Unknown element: {element_id}")
        family = self.families.capture(
            element, family_id, name, extends, description, tags, expected_revision, dry_run
        )
        return family if dry_run else family.model_dump(mode="json")

    def profile_family_from_view(self, project_id, view_id, ids, insertion_point, family_id,
                                 name, kind="sweep", material="", expected_revision=None,
                                 dry_run=False):  # fmt: skip
        """Revit's profile family sketched in a view: the view's detail lines and filled
        regions `ids` joined into a closed profile (and its voids) about `insertion_point`
        (tetragon.profiles.profile_from_detailing), saved to the library as a sweep, cornice
        or gutter family. The project is not changed."""
        from tetragon.library import Family
        from tetragon.profiles import profile_from_detailing
        from tetragon.studio import profile_family_payload

        project = self.workspace.load(project_id).model_dump(mode="json")
        drawing = next((d for d in project["drawings"] if d["id"] == view_id), None)
        if drawing is None:
            raise ValueError(f"Unknown view: {view_id}")
        profile, voids = profile_from_detailing(drawing, list(ids), insertion_point)
        payload = profile_family_payload(family_id, name, kind, profile, voids, material)
        family = self.families.save(Family.model_validate(payload), expected_revision, dry_run)
        return family if dry_run else family.model_dump(mode="json")

    def form_family_from_view(self, project_id, view_id, ids, insertion_point, family_id, name,
                              height_mm=None, material="", expected_revision=None,
                              shape="extrusion", dimension_ids=(), height_from=None,
                              dry_run=False):  # fmt: skip
        """Revit's Generic Model family sketched in a plan (studio.form_family_payload),
        saved to the library; its labelled dimensions `dimension_ids` make it parametric. The
        project is not changed."""
        from tetragon.library import Family
        from tetragon.studio import form_family_payload

        project = self.workspace.load(project_id).model_dump(mode="json")
        drawing = next((d for d in project["drawings"] if d["id"] == view_id), None)
        if drawing is None:
            raise ValueError(f"Unknown view: {view_id}")
        payload = form_family_payload(family_id, name, drawing, list(ids), insertion_point,
                                      height_mm, material, shape, list(dimension_ids),
                                      height_from)  # fmt: skip
        family = self.families.save(Family.model_validate(payload), expected_revision, dry_run)
        return family if dry_run else family.model_dump(mode="json")

    def parametrize_form_family(self, family_id, dimensions, planes, expected_revision,
                                tolerance_mm=0.5, height_from=None, dry_run=False):  # fmt: skip
        """A form family made parametric (library.parametrized_form): its dimensions and
        reference planes saved with its sketch, each corner locked to the plane it lies on. Its
        instances follow when updated (update_family_instances); a dimension given to
        place_family_instances or set on an instance reshapes that one."""
        from tetragon.library import Family, parametrized_form

        family = self.families.load(family_id)
        if family.kind != "form":
            raise ValueError(f"{family_id} is a {family.kind} family, not a form")
        if family.extends:
            raise ValueError(f"{family_id} extends {family.extends}: make the parent parametric")
        parameters, locks = parametrized_form(family.parameters, dimensions, planes, tolerance_mm,
                                              height_from)  # fmt: skip
        saved = self.families.save(
            Family.model_validate({**family.model_dump(mode="json"), "parameters": parameters}),
            expected_revision,
            dry_run,
        )
        if dry_run:
            return {**saved, "locks": locks}
        return {"family": saved.model_dump(mode="json"), "locks": locks}

    def place_family(
        self, project_id, expected_revision, family_id, instances, replace=False, dry_run=False
    ):
        """Place instances of a family in one revision; openings may be centred on a point."""
        project = self._at_revision(project_id, expected_revision)
        elements = self.families.place(project, family_id, instances, replace)
        if dry_run:
            preview = self.preview_apply(project_id, expected_revision, elements=elements)
            return {**preview, "placed": [e["id"] for e in elements], "elements": elements}
        saved = self.apply(project_id, expected_revision, elements=elements)
        return {
            "revision": saved.revision,
            "placed": [e["id"] for e in elements],
            "elements": elements,
        }

    def link_family(self, project_id, expected_revision, family_id, element_ids, dry_run=False):
        """Make existing elements instances of a family; their differences become overrides."""
        project = self._at_revision(project_id, expected_revision)
        changed, report = self.families.link_instances(project, family_id, element_ids)
        if dry_run:
            preview = self.preview_apply(project_id, expected_revision, elements=changed)
            return {**preview, "family": family_id, "instances": report}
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
        self,
        project_id: str,
        reference_id: str,
        expected_revision: int,
        calibration: Calibration,
        dry_run=False,
    ):
        """A reference's calibration set, as a new revision; with `dry_run` its preview."""
        project = self.workspace.load(project_id)
        source = next((r for r in project.references if r.id == reference_id), None)
        if not source:
            raise ValueError("Unknown reference")
        source.calibration = calibration
        if dry_run:
            return self._saved(project_id, project.model_dump(mode="json"), expected_revision, True)
        return self.workspace.save(project, expected_revision)

    def bind_address(self, project_id: str, dar_id: str, expected_revision: int, dry_run=False):
        """The project bound to a DAR address: its site's address, ids and (where it has none)
        origin, the register's answer kept as site-data/address.json. With `dry_run` the
        address is still fetched, and the site's change previewed with nothing written."""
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
        if dry_run:
            preview = self._saved(project_id, project.model_dump(mode="json"), expected_revision,
                                  True)  # fmt: skip
            return {**preview, "address_data": detail}
        directory = self.workspace.project_dir(project_id)
        source = contained(self.workspace.root, directory / "site-data" / "address.json")
        project = self.workspace.save(project, expected_revision)
        atomic_json(source, detail)
        return {"project": project.model_dump(mode="json"), "address_data": detail}

    def collect_site_context(
        self, project_id: str, expected_revision: int, radius_m: float = 100, dry_run=False
    ):
        """The site's Skråfoto catalogue, building record and base map fetched and attached as
        references, as a new revision. With `dry_run` they are still fetched, and what would
        be attached is listed (name, size, hash, already there) with nothing written."""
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
        if dry_run:
            files = [(json.dumps(d, ensure_ascii=False, indent=2).encode(), n, "api")
                     for n, d in records.items()] + [(map_image, "site-map.png", "image")]  # fmt: skip
            return {"dry_run": True, "valid": True, "project_id": project_id,
                    "revision": project.revision,
                    "would_attach": [self.workspace.would_attach(project, data, name, kind)
                                     for data, name, kind in files]}  # fmt: skip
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
                stream.flush()
                os.fsync(stream.fileno())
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

    def _bbr_units(self, bbr_id: str | None):
        """The building's registered units (tetragon.bbr_units) and a warning where a register
        didn't answer; both None where it has none."""
        from tetragon.bbr_units import fetch_building_units

        if not bbr_id:
            return None, None
        try:
            return fetch_building_units(self.data, bbr_id), None
        except ProviderError as error:
            return None, f"BBR's units could not be read ({error})"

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
        units = None
        warnings: list[str] = []
        if site.get("bbr_id"):
            records = self.data.building(site["bbr_id"])["results"]
            bbr = _bbr_summary(records[0]) if records else None
            units, units_warning = self._bbr_units(site["bbr_id"])
            if units_warning:
                warnings.append(units_warning)
        stem = f"site-{UUID(dar_id)}-{radius_m:g}m"
        maps = {}
        try:
            maps["basis"] = self._cache(stem + "-basis.png", self.data.map_image(bbox))
        except ProviderError as error:
            warnings.append(f"Dataforsyningen basis map unavailable ({error})")
        try:
            maps["ortho"] = self._cache(
                stem + "-ortho.jpg", self.data.map_image(bbox, layer="ortho")
            )
        except ProviderError:
            pass  # The orthophoto is optional context; the basis map and outlines remain.
        try:
            skraafoto = self._skraafoto_choices(easting, northing, _roof_height(own))
        except ProviderError as error:
            skraafoto = []
            warnings.append(f"Dataforsyningen Skråfoto unavailable ({error})")
        out = {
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
            "skraafoto": skraafoto,
            "attribution": ATTRIBUTION,
        }
        if units is not None:
            out["units"] = units["summary"]
        if warnings:
            out["warnings"] = warnings
        return out

    def _height_at(self, easting, northing):
        """Mean GeoDanmark roof height of the building containing the point, else 10 m."""
        box = [easting - 1, northing - 1, easting + 1, northing + 1]
        for outline in self.data.building_outlines(box, limit=20)["features"]:
            if outline["roof_z"] and _inside(easting, northing, outline["ring"]):
                return _roof_height(outline)
        return 10.0

    def render_from_photo(self, project_id, build_id, collection, item_id, size_m=None,
                          samples=32, progress=None):  # fmt: skip
        """A photo-matched render (tetragon.photo_match): the build rendered from a Skråfoto
        oblique's own camera, under the sun at the photo's date and time, beside a crop of the
        photo round the building's middle, and their difference."""
        from tetragon.coordinates import map_to_model, model_to_map
        from tetragon.imagery import Camera
        from tetragon.model_groups import plan_points
        from tetragon.photo_match import (
            edge_alignment,
            in_metres,
            luma_difference,
            matched_camera,
            overlay,
        )
        from tetragon.render_compare import compare_render_to_photo
        from tetragon.rendering import render

        project = self.workspace.load(project_id)
        site = project.site
        if site.origin_easting_m is None:
            raise ValueError("A photo-matched render needs the project's site origin")
        data = project.model_dump(mode="json")
        # The building's middle: its walls' (site plantings and toposurfaces reach further).
        walls = [p for e in data["elements"] if e["kind"] == "wall" for p in plan_points(e)]
        points = walls or [p for e in data["elements"] for p in plan_points(e)]
        if not points:
            raise ValueError("The project has no elements to render")
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        bottom = min(s["elevation_mm"] for s in data["storeys"]) if data["storeys"] else 0.0
        top = max((s["elevation_mm"] + s["height_mm"] for s in data["storeys"]), default=6000.0)
        middle = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (bottom + top) / 2)
        target_map = model_to_map(site, middle)
        reach = max(max(xs) - min(xs), max(ys) - min(ys), top - bottom) / 1000
        size = float(size_m) if size_m is not None else min(500.0, max(20.0, 1.6 * reach))
        item = self.data.skraafoto_item(collection, item_id)
        view = self.skraafoto_view(collection, item_id, *target_map, size_m=size, item=item)
        camera = Camera.from_item(item)
        matched = matched_camera(camera, target_map, view["window_px"])
        if not view.get("datetime"):
            raise ValueError("The photo has no date and time to place the sun")
        from tetragon.geodesy import from_utm32

        latitude, longitude = from_utm32(site.origin_easting_m, site.origin_northing_m)
        location = [v / 1000 for v in map_to_model(site, camera.centre)]
        width = 1280
        options = {
            "photoreal": True, "site_reference": True, "context": "studio",
            "camera_location_m": location,
            "camera_target_m": [v / 1000 for v in middle],
            # Past 200 mm, a 200 mm lens on a narrower sensor: the same angle.
            "camera_lens_mm": min(200.0, matched["lens_mm"]),
            "camera_sensor_mm": (
                None if matched["lens_mm"] <= 200 else round(36.0 * 200 / matched["lens_mm"], 3)
            ),
            "vertical_lines": "converging",
            "width": width, "height": max(240, min(2160, round(width * matched["aspect"]))),
            "samples": samples, "exposure": "auto", "tone_mapping": "agx", "sky": "physical",
            "sun": {"time": view["datetime"], "latitude_deg": latitude,
                    "longitude_deg": longitude},
            "keep_scene": False, "gates": "off",
        }  # fmt: skip
        rendered = render(self.workspace, project_id, build_id, options, progress=progress)
        render_id = Path(rendered["image"]).parent.name
        blended = overlay(rendered["image"], view["image"],
                          Path(rendered["image"]).parent / "photo-overlay.jpg",
                          matched["roll_deg"])  # fmt: skip
        compared = compare_render_to_photo(self.workspace, project_id, render_id, view["image"])
        return {
            "project_id": project_id,
            "photo": {
                "collection": collection,
                "item_id": item_id,
                "image": view["image"],
                "datetime": view["datetime"],
                "direction": view["direction"],
                "window_px": view["window_px"],
                "size_m": size,
            },
            "render": {
                "render_id": render_id,
                "image": rendered["image"],
                "overlay": str(blended),
            },  # fmt: skip
            "camera": {**matched, "location_m": [round(v, 2) for v in location]},
            "luma_difference": luma_difference(rendered["image"], view["image"]),
            "edges": in_metres(
                edge_alignment(rendered["image"], view["image"], matched["roll_deg"]), matched
            ),
            "comparison": compared,
            "note": "The render stands level: the photo's roll (camera.roll_deg) isn't "
            "rendered; the overlay and edges turn the render by it. edges.shift_m is how far "
            "the model stands from where the photo shows it (right, down in the photo), "
            "edges.median_m how far its edges then lie from the photo's. Compare shapes and "
            "tones, not single pixels.",
        }

    def photos_of_element(self, project_id, element_id, limit=3, size_m=None, max_px=1280):
        """The Skråfoto obliques that see a wall's exterior (or a door's or window's), most
        squarely first, each cropped on its middle: Revit has no such thing; it is how a
        facade is read from the photos, wall by wall."""
        from tetragon.coordinates import model_to_map

        project = self.workspace.load(project_id).model_dump(mode="json")
        specs = {e["id"]: e for e in project["elements"]}
        element = specs.get(element_id)
        if element is None:
            raise ValueError(f"There is no element {element_id}")
        wall, along, z = element, None, None
        if element["kind"] in ("window", "door"):
            wall = specs[element["host"]]
            along = element["offset_mm"] + element["width_mm"] / 2
            z = element.get("sill_mm", 0) + element["height_mm"] / 2
        if wall["kind"] != "wall" or wall.get("arc_mm"):
            raise ValueError(f"{element_id}: photos are found for straight walls and their "
                             "doors and windows")  # fmt: skip
        (x0, y0), (x1, y1) = wall["start"][:2], wall["end"][:2]
        length = math.dist((x0, y0), (x1, y1))
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        along = length / 2 if along is None else along
        z = wall["height_mm"] / 2 if z is None else z
        level = next(s["elevation_mm"] for s in project["storeys"] if s["id"] == wall["storey"])
        site = self.workspace.load(project_id).site
        # Its exterior face (Tetragon's: right of start to end), on the map.
        out = wall["thickness_mm"] / 2
        point = (x0 + ux * along + uy * out, y0 + uy * along - ux * out,
                 level + wall.get("base_mm", 0) + z)  # fmt: skip
        easting, northing, elevation = model_to_map(site, point)
        a = math.radians(site.north_angle_deg)
        nx, ny = uy, -ux
        east, north = math.cos(a) * nx - math.sin(a) * ny, math.sin(a) * nx + math.cos(a) * ny
        facing = math.degrees(math.atan2(east, north)) % 360
        photos = facing_photos(self._skraafoto_choices(easting, northing, elevation),
                               facing, limit)  # fmt: skip
        size = size_m or max(20.0, round(length / 1000 * 1.4, 1))
        for photo in photos:
            photo.update(self.skraafoto_view(photo["collection"], photo["item_id"], easting,
                                             northing, elevation, size, max_px))  # fmt: skip
        return {"element_id": element_id, "wall_id": wall["id"],
                "point_map": [round(easting, 2), round(northing, 2), round(elevation, 2)],
                "facing_deg": round(facing, 1), "photos": photos}  # fmt: skip

    def skraafoto_view(
        self,
        collection,
        item_id,
        easting,
        northing,
        height_m=None,
        size_m=60,
        max_px=1280,
        *,
        item=None,
    ):
        """A Skråfoto crop centred on a ground point, written to the Studio cache."""
        if item is None:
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

    def _in_model(self, project_id, result, items):
        """`result` with a "model" copy of `items` (each with centre, angle_deg and, where
        given, z): their centres and heights in the project's model millimetres, their angles
        from its x axis (tetragon.coordinates.map_to_model)."""
        from tetragon.coordinates import map_to_model

        site = self.workspace.load(project_id).site
        if site.origin_easting_m is None:
            raise ValueError(f"{project_id}'s site origin has not been georeferenced")
        turn = site.north_angle_deg or 0.0
        model = []
        for item in items:
            z = item.get("z", item.get("ground_z", site.origin_elevation_m))
            x, y, h = map_to_model(site, (*item["centre"], z))
            angle = (item["angle_deg"] - turn + 180) % 360 - 180
            model.append({**item, "centre_mm": [round(x), round(y)], "z_mm": round(h),
                          "angle_deg": round(angle, 1)})  # fmt: skip
        return {**result, "model": model}

    def tower_from_dhm(self, easting=None, northing=None, project_id=None, search_m=15.0,
                       band_m=1.0, dar_id=None):  # fmt: skip
        """A tower read from Danmarks Højdemodel (tetragon.dhm_parts.tower): its top, and its
        plan band by band down to the roof round it, in map metres and, with a project, in
        its model's millimetres. From the highest cell within search_m of a point, or, with
        `dar_id`, inside that address building's GeoDanmark outline."""
        from tetragon.dhm_parts import tower
        from tetragon.heights import open_ring

        if not (1 <= search_m <= 60) or not (0.2 <= band_m <= 10):
            raise ValueError("search_m is 1-60 m and band_m 0.2-10 m")
        ring = None
        if dar_id is not None:
            _, outline, _ = self._address_outline(dar_id)
            ring = open_ring(outline["ring"])
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            bbox = [min(xs) - 40, min(ys) - 40, max(xs) + 40, max(ys) + 40]
        elif easting is not None and northing is not None:
            reach = search_m + 40
            bbox = [easting - reach, northing - reach, easting + reach, northing + reach]
        else:
            raise ValueError("Pass an easting and northing, or a DAR address ID")
        grids = {model: self.data.elevation_grid(bbox, model) for model in ("surface", "terrain")}
        found = tower(grids["surface"]["grid"], None if ring else (easting, northing), search_m,
                      band_m, within=ring)  # fmt: skip
        ground = grids["terrain"]["grid"].at(*found["seed"])
        result = {
            **found,
            "ground_z": None if ground is None else round(ground, 2),
            "height_m": None if ground is None else round(found["top_z"] - ground, 2),
            "provenance": {m: grids[m]["provenance"] for m in grids},
            "attribution": ATTRIBUTION,
            "note": "Measured from the laser scan's surface: a spire's tip, a lightning rod or "
            "a crane stands in it too. Each band holds the cells above its z.",
        }
        if project_id:
            result = self._in_model(project_id, result, found["bands"])
        return result

    def courtyard_from_dhm(self, dar_id=None, easting=None, northing=None, project_id=None,
                           rise_m=2.0, min_area_m2=20.0):  # fmt: skip
        """A building's open courtyards read from Danmarks Højdemodel
        (tetragon.dhm_parts.courtyards): its GeoDanmark outline's cells whose surface stands
        within rise_m of the terrain, in joined groups, largest first; with a project, in its
        model's millimetres too."""
        from tetragon.dhm_parts import courtyards
        from tetragon.heights import open_ring

        if dar_id is not None:
            _, outline, _ = self._address_outline(dar_id)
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
        if not (0.2 <= rise_m <= 20) or not (1 <= min_area_m2 <= 100000):
            raise ValueError("rise_m is 0.2-20 m and min_area_m2 1-100000")
        ring = open_ring(outline["ring"])
        xs, ys = [x for x, _ in ring], [y for _, y in ring]
        bbox = [min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2]
        grids = {model: self.data.elevation_grid(bbox, model) for model in ("surface", "terrain")}
        found = courtyards(grids["surface"]["grid"], grids["terrain"]["grid"], ring, rise_m,
                           min_area_m2)  # fmt: skip
        result = {
            "geodanmark_id": outline["id"],
            "courtyards": found,
            "provenance": {m: grids[m]["provenance"] for m in grids},
            "attribution": ATTRIBUTION,
        }
        if project_id:
            result = self._in_model(project_id, result, found)
        return result

    def wing_roofs_from_dhm(self, wings, project_id=None):
        """Each wing's roof read from Danmarks Højdemodel (tetragon.heights.building_heights on
        its footprint): ground, eave, ridge, pitch, roof form, fit and a suggested roof. The
        other wings and the neighbouring buildings count as neighbours, so an edge a wing
        shares is a party wall, not an eave. `wings` [{"name", "ring"}]: rings in the project's
        model millimetres with `project_id`, else EPSG:25832 metres."""
        from tetragon.coordinates import map_to_model, model_to_map
        from tetragon.heights import building_heights, open_ring

        if not 1 <= len(wings) <= 20:
            raise ValueError("Give 1-20 wings")
        site = self.workspace.load(project_id).site if project_id else None
        if site is not None and site.origin_easting_m is None:
            raise ValueError(f"{project_id}'s site origin has not been georeferenced")
        rings = []
        for wing in wings:
            ring = wing.get("ring") or []
            if len(ring) < 3:
                raise ValueError(f"Wing {wing.get('name', len(rings))} needs at least 3 points")
            if site is not None:
                ring = [model_to_map(site, (p[0], p[1], 0.0))[:2] for p in ring]
            rings.append(open_ring(ring))
        xs = [p[0] for r in rings for p in r]
        ys = [p[1] for r in rings for p in r]
        bbox = [min(xs) - 6, min(ys) - 6, max(xs) + 6, max(ys) + 6]
        grids = {model: self.data.elevation_grid(bbox, model) for model in ("surface", "terrain")}
        others = self.data.building_outlines(bbox, limit=500)["features"]
        measured = []
        for i, (wing, ring) in enumerate(zip(wings, rings, strict=True)):
            # Neighbouring buildings: outlines not round this wing's own middle.
            cx, cy = sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)
            neighbours = [r for j, r in enumerate(rings) if j != i]
            neighbours += [o["ring"] for o in others if not _inside(cx, cy, o["ring"])]
            heights = building_heights(ring, grids["surface"]["grid"], grids["terrain"]["grid"],
                                       neighbours=neighbours)  # fmt: skip
            row = {"name": wing.get("name", f"wing {i + 1}"), **heights}
            if site is not None:
                row["model"] = {
                    key.replace("_z", "_mm"): round(
                        map_to_model(
                            site, (site.origin_easting_m, site.origin_northing_m, row[key])
                        )[2]
                    )  # fmt: skip
                    for key in ("ground_z", "eave_z", "ridge_z", "roof_top_z")
                    if row.get(key) is not None
                }
            measured.append(row)
        return {"wings": measured,
                "provenance": {m: grids[m]["provenance"] for m in grids},
                "attribution": ATTRIBUTION}  # fmt: skip

    def _place_units(self, project: Project, units: dict, place: bool) -> dict:
        """Attach the building's registered units and, with `place`, wall in the party lines
        they give (tetragon.bbr_units.plan_party_lines) where both ends meet a storey's exterior
        walls. Returns the counts, what to check, and the floors left without a line and why."""
        from tetragon.bbr_units import (
            compact_floor_lines,
            plan_party_lines,
            storeys_above_ground,
        )
        from tetragon.coordinates import map_to_model
        from tetragon.layout import point_distance

        summary = units["summary"]
        storeys = storeys_above_ground(project)
        exterior = {
            s.id: [
                e
                for e in project.elements
                if isinstance(e, Wall) and e.role == "exterior" and e.storey == s.id
            ]
            for s in storeys
        }
        ground = exterior[storeys[0].id] if storeys else []
        entrances = {
            s["id"]: tuple(
                map_to_model(
                    project.site,
                    (s["easting_m"], s["northing_m"], project.site.origin_elevation_m),
                )[:2]
            )
            for s in summary["stairwells"]
            if s["easting_m"] is not None
        }
        lines, skipped = plan_party_lines(
            [w.start for w in ground], summary, entrances, [not w.party_wall for w in ground]
        )
        reference = self.workspace.attach_bytes(
            project,
            json.dumps(
                {**units, "party_lines_local_mm": lines, "party_lines_left_out": skipped},
                ensure_ascii=False,
                indent=2,
            ).encode(),
            "bbr-units.json",
            "api",
            "BBR_Enhed, BBR_Etage, BBR_Opgang and DAR_Adresse; party lines placed by area are "
            "estimates, not measured walls",
        )
        placed = Counter()
        for line in lines if place else ():
            index = line["floor_index"]
            if index >= len(storeys):
                skipped.append(
                    {"floors": [line["floor"]], "reason": "the model has no storey for it"}
                )
                continue
            storey = storeys[index]
            ends = [tuple(line["start_mm"]), tuple(line["end_mm"])]
            if not all(
                any(
                    point_distance(p, w.start, w.end) <= w.thickness_mm / 2 + 5
                    for w in exterior[storey.id]
                )
                for p in ends
            ):
                skipped.append(
                    {
                        "floors": [line["floor"]],
                        "reason": "its line doesn't meet exterior walls at both ends",
                    }
                )
                continue
            placed[storey.id] += 1
            project.elements.append(
                Wall(
                    id=f"{storey.id}_party_{placed[storey.id]:02d}",
                    storey=storey.id,
                    start=ends[0],
                    end=ends[1],
                    height_mm=storey.height_mm - SLAB_MM,
                    thickness_mm=200,
                    role="interior",
                    party_wall=True,
                    # Square to its facade, which can stand off the model's grid.
                    grid_angle_deg=math.degrees(
                        math.atan2(ends[1][1] - ends[0][1], ends[1][0] - ends[0][0])
                    ),
                    cap_by=["roof"]
                    if storey is storeys[-1] and any(e.id == "roof" for e in project.elements)
                    else [],
                    evidence=Evidence(
                        status="estimated",
                        source_ids=[reference.id],
                        note=f"{line['label']} — {line['source']}",
                    ),
                )
            )
        return {
            "total_units": summary["total_units"],
            "residential_units": summary["residential_units"],
            "commercial_units": summary["commercial_units"],
            "stairwell_count": summary["stairwell_count"],
            "floors_summary": compact_floor_lines(summary),
            "to_check": summary["anomalies"],
            "party_lines_found": len(lines),
            "party_walls_placed": placed.total(),
            "party_lines_left_out": skipped,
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
        party_lines: bool = False,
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
        units, units_warning = self._bbr_units(site.get("bbr_id"))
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
        map_warning = None
        try:
            map_bytes = self.data.map_image(map_bbox)
        except ProviderError as error:
            map_bytes = None
            map_warning = (
                f"Dataforsyningen site map unavailable ({error}): project created without "
                "background map"
            )
        if map_bytes is not None:
            self.workspace.attach_bytes(
                project,
                map_bytes,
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
                        and e.role == "exterior"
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
        units_result = None
        if units is not None:
            units_result = self._place_units(project, units, party_lines)
        elif party_lines and not units_warning:
            units_warning = "BBR has no units for this building, so no party lines were placed"
        project = Project.model_validate(project.model_dump())
        from tetragon.layout import check_layout

        layout = check_layout(project)
        if not layout["valid"]:
            raise ValueError(
                "Generated layout failed its check: "
                + "; ".join(
                    f"{i['element']}: {i['message']}"
                    for i in layout["issues"]
                    if i["severity"] == "error"
                )[:500]
            )
        saved = self.workspace.save(project)
        walls = sum(1 for e in saved.elements if isinstance(e, Wall))
        result = {
            "project_id": saved.id,
            "revision": saved.revision,
            "storeys": len(saved.storeys),
            "walls": walls,
        }
        if units_result is not None:
            result["bbr_units"] = units_result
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
            notes = [
                n
                for n in (
                    corners_note,
                    map_warning,
                    parcel_warning,
                    planning_warning,
                    units_warning,
                )
                if n
            ]
            if notes:
                result["heights"]["warnings"] = [*notes, *result["heights"]["warnings"]]
        elif corners_note or map_warning or parcel_warning or planning_warning or units_warning:
            result["warnings"] = [
                n
                for n in (
                    corners_note,
                    map_warning,
                    parcel_warning,
                    planning_warning,
                    units_warning,
                )
                if n
            ]
        return result

    def inspect(self, project_id: str, detail: str = "full"):
        """The project, its warnings, layout check and latest build; detail="summary" gives
        counts and ids in place of the records (inspect_summary)."""
        project = self.workspace.load(project_id)
        directory = self.workspace.project_dir(project_id)
        pointer = contained(self.workspace.root, directory / "latest-build.json")
        result = {
            "project": project.model_dump(mode="json"),
            "warnings": project.quality_notes(),
            "build": None,
        }
        units_ref = next((r for r in project.references if r.name == "bbr-units.json"), None)
        if units_ref is not None:
            from tetragon.bbr_units import reconcile_project_units

            try:
                path = contained(self.workspace.root, directory / units_ref.relative_path)
                summary = json.loads(path.read_text(encoding="utf-8"))["summary"]
                result["warnings"] += reconcile_project_units(project, summary)
            except (OSError, ValueError, KeyError, TypeError) as error:
                result["warnings"].append(
                    f"The saved BBR units ({units_ref.id}) can't be read: {error}"
                )
        from tetragon.design_options import state
        from tetragon.layout import check_layout

        result["layout"] = check_layout(
            Project.model_validate(state(project.model_dump(mode="json")))
        )
        if pointer.exists():
            try:
                latest = json.loads(pointer.read_text())
                build_id = safe_build_id(latest["build_id"])
                builds_dir = contained(self.workspace.root, directory / "builds")
                path = contained(builds_dir, builds_dir / build_id / "report.json")
                result["build"] = {
                    **json.loads(path.read_text()),
                    "is_current_revision": latest["revision"] == project.revision,
                }
            except (OSError, ValueError, KeyError):
                result["build"] = None
                result["warnings"].append("Latest build record is missing or unreadable")
        if detail == "summary":
            return self.inspect_summary(project_id, result)
        return result

    def _latest_audit(self, project_id, build_id):
        """The newest clash audit of a build: {status, clash_count, audit_path}, or None."""
        safe_build_id(build_id)
        audits = contained(self.workspace.root, self.workspace.project_dir(project_id) / "audits")
        found = sorted(audits.glob(f"{build_id}-*.json"), key=lambda p: p.stat().st_mtime)
        for path in reversed(found):
            try:
                scan = json.loads(path.read_text()).get("intersection_scan") or {}
            except (ValueError, OSError):
                continue
            return {
                "status": scan.get("status", "unknown"),
                "storey": scan.get("storey"),
                "clash_count": len(scan.get("findings") or []),
                "audit_path": path.name,
            }
        return None

    def inspect_summary(self, project_id, inspected):
        """inspect()'s answer in counts and ids, a few KB however large the project."""

        from tetragon.changes import counts

        data = inspected["project"]
        elements = data["elements"]
        build = inspected["build"]
        layout = inspected["layout"]
        return {
            "project_id": data["id"],
            "name": data["name"],
            "revision": data["revision"],
            "site": data["site"],
            "counts": counts(data),
            "storeys": [
                {
                    **{k: s[k] for k in ("id", "name", "elevation_mm", "height_mm")},
                    "elements": dict(
                        Counter(e["kind"] for e in elements if e["storey"] == s["id"])
                    ),
                }
                for s in data["storeys"]
            ],
            "drawings": [{k: d.get(k) for k in ("id", "title", "kind")} for d in data["drawings"]],
            "sheets": [
                {"id": s["id"], "number": s["number"], "name": s["name"], "views": len(s["views"])}
                for s in data.get("sheets", [])
            ],
            "option_sets": [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "primary": s["primary"],
                    "options": [o["id"] for o in s["options"]],
                }
                for s in data.get("option_sets", [])
            ],  # fmt: skip
            "revisions": [
                {k: r.get(k) for k in ("id", "number", "date", "issued")}
                for r in data.get("revisions", [])
            ],
            "phases": {
                "created_new": sum(e.get("phase_created") == "new" for e in elements),
                "demolished": sum(e.get("phase_demolished") == "new" for e in elements),
            },
            "evidence": dict(Counter(e.get("evidence", {}).get("status") for e in elements)),
            "layout": {
                "valid": layout["valid"],
                "issue_count": len(layout["issues"]),
                "issues": layout["issues"][:10],
            },
            "build": build
            and {
                "build_id": build["build_id"],
                "project_revision": build.get("project_revision"),
                "is_current_revision": build["is_current_revision"],
                "exports": build.get("exports", []),
                "audit": self._latest_audit(project_id, build["build_id"]),
            },
            "warnings": inspected["warnings"],
        }

    def build(self, project_id: str, formats=None, design=None, progress=None):
        """A build of the project's current revision: the main model and each option set's
        primary option, or the options `design` ({set id: option id}) chooses."""
        return build(
            self.settings, self.workspace, self.workspace.load(project_id), formats, design,
            progress=progress,
        )  # fmt: skip

    def standard_views(self, project_id: str, scale: int | None = None, paper: str = "A3"):
        """The project's standard views, added when it has none and has elements (at the given
        scale, or the plans and the elevations and sections each at the largest standard scale
        that fits the paper). Returns whether it added them."""
        project = self.workspace.load(project_id)
        if project.drawings or not project.elements:
            return False
        scales = scale or _fitting_scales(project, paper)
        self.create_sheets(project_id, project.revision, scale=scales, paper=paper)
        return True

    def existing_build(self, project_id: str, build_id: str, formats=(), design=None):
        """A build already made, as build() returns it, when it is of the project's current
        revision and design and has every format asked for: a package can be made of it
        without building again."""
        safe_build_id(build_id)
        project = self.workspace.load(project_id)
        builds_dir = contained(
            self.workspace.root, self.workspace.project_dir(project_id) / "builds"
        )
        directory = contained(builds_dir, builds_dir / build_id)
        if not (directory / "report.json").is_file():
            raise ValueError(f"Build {build_id} of project {project_id} not found")
        report = json.loads((directory / "report.json").read_text())
        if report.get("project_revision") != project.revision:
            raise ValueError(f"Build {build_id} is of revision {report.get('project_revision')}, "
                             f"not the current {project.revision}: build again")  # fmt: skip
        if (design or None) != (report.get("design") or None):
            raise ValueError(f"Build {build_id} is of another design")
        suffixes = {"fcstd": ".fcstd", "ifc": ".ifc", "pdf": ".pdf", "mesh": ".json"}
        have = {Path(name).suffix.lower() for name in report["exports"]}
        missing = [f for f in formats if suffixes.get(f, "." + f) not in have]
        if missing:
            raise ValueError(f"Build {build_id} has no {', '.join(missing)}: build again with them")
        return {**report, "build_id": build_id, "directory": str(directory),
                "exports": [str(directory / name) for name in report["exports"]]}  # fmt: skip

    def package(
        self,
        project_id: str,
        *,
        sheets: bool = True,
        scale: int | None = None,
        paper: str = "A3",
        render: bool = False,
        design: dict | None = None,
        build_id: str | None = None,
        progress=None,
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
        `progress(message)`, if given, hears each stage (and the build's and render's) as it
        starts. With `build_id`, the package is made of that build of the current revision
        (existing_build), with its views already in it, instead of building again.
        """
        import shutil
        import zipfile

        from tetragon import __version__, schedules
        from tetragon.documentation import building_schedule

        stage = progress or (lambda message: None)
        # The build's and render's own stages, passed only when asked for.
        staged = {"progress": progress} if progress else {}
        project = self.workspace.load(project_id)
        if sheets and build_id is None and not project.drawings and project.elements:
            stage("Adding the standard views")
            self.standard_views(project_id, scale, paper)
            project = self.workspace.load(project_id)
        formats = ["fcstd", "ifc"] + (["pdf"] if project.drawings else [])
        if render:
            formats.append("mesh")
        if build_id is None:
            built = self.build(project_id, formats, design, **staged)
        else:
            built = self.existing_build(project_id, build_id, formats, design)
        stage("Auditing clashes")
        audit = self.audit_build(project_id, build_id=built["build_id"])
        stage("Writing the schedules")
        safe_build_id(built["build_id"])
        packages_dir = contained(
            self.workspace.root, self.workspace.project_dir(project_id) / "packages"
        )
        packages_dir.mkdir(parents=True, exist_ok=True)
        directory = contained(packages_dir, packages_dir / built["build_id"])
        archive = directory.with_suffix(".zip")
        with tempfile.TemporaryDirectory(prefix=".packaging-", dir=packages_dir) as tmp_name:
            stage_dir = Path(tmp_name) / "package"
            (stage_dir / "sheets").mkdir(parents=True)
            files = {}
            for export in map(Path, built["exports"]):
                if export.suffix.lower() == ".pdf" and export.name != "drawing-set.pdf":
                    target = stage_dir / "sheets" / export.name
                elif export.suffix.lower() in (".pdf", ".ifc", ".fcstd"):
                    target = stage_dir / export.name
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
                (stage_dir / folder).mkdir(parents=True)
                for kind, _ in schedules.available(data):
                    text = schedules.delimited(schedules.table(data, kind))
                    (stage_dir / folder / f"{kind}.csv").write_text(text, encoding="utf-8")
            proposed = (
                project
                if record is everything
                else Project.model_validate(dict(record, drawings=[], sheets=[]))
            )
            atomic_json(stage_dir / "building-schedule.json", building_schedule(proposed))
            if render:
                image = Path(self.render(project_id, built["build_id"], **staged)["image"])
                shutil.copyfile(image, stage_dir / "render.png")
            for path in sorted(stage_dir.rglob("*")):
                if path.is_file():
                    with path.open("rb") as stream:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    files[str(path.relative_to(stage_dir))] = {
                        "sha256": digest,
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
                    data = json.loads(
                        contained(folder, folder / reference.relative_path).read_text()
                    )
                except (OSError, ValueError):
                    continue
                if reference.name == "dhm-heights.json":
                    measured += [f"Laser scan: {w}" for w in data.get("warnings", [])]
                else:
                    planning = {
                        key: data.get(key, []) for key in ("local_plans", "municipal_frameworks")
                    }
                    planning["note"] = (data.get("provenance") or {}).get("note")
            stage("Writing the manifest and zip")
            manifest = {
                "package": built["build_id"],
                **(
                    {
                        "design": {
                            k: design_options.label(everything, v)
                            for k, v in built["design"].items()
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
                    {
                        "name": r.name,
                        "kind": r.kind,
                        "sha256": r.sha256,
                        "note": redact_payload(r.note, ""),
                    }
                    for r in project.references
                ],
                "attribution": [ATTRIBUTION] if danish else [],
                "note": "A proposal from registers, laser scans and photographs: every estimated "
                "dimension needs a survey before it is built.",
                "files": files,
                "made_with": f"Tetragon {__version__}",
            }
            atomic_json(stage_dir / "manifest.json", manifest)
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
            (stage_dir / "README.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
            stage_zip = Path(tmp_name) / "package.zip"
            with zipfile.ZipFile(stage_zip, "w", zipfile.ZIP_DEFLATED) as bundle:
                for path in sorted(stage_dir.rglob("*")):
                    if path.is_file():
                        bundle.write(path, Path(built["build_id"]) / path.relative_to(stage_dir))
            with self.workspace.lock(project_id):
                backup = Path(tmp_name) / "previous"
                if directory.exists():
                    directory.rename(backup)
                stage_dir.rename(directory)
                os.replace(stage_zip, archive)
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

    def render(self, project_id: str, build_id: str, options=None, progress=None):
        from tetragon.rendering import render

        return render(self.workspace, project_id, build_id, options, progress=progress)

    def inspect_sources(self, project_id):
        from tetragon.source_review import inspect_sources

        return inspect_sources(self.workspace, self.workspace.load(project_id))

    def measure_reference(self, project_id, reference_id, measurement):
        from tetragon.source_measurements import measure_reference

        return measure_reference(
            self.workspace, self.workspace.load(project_id), reference_id, measurement
        )

    def import_skraafoto_preview(
        self, project_id, expected_revision, catalogue_reference_id, item_id, dry_run=False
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
        if dry_run:
            image = self.workspace.would_attach(project, data, "skraafoto-preview.jpg", "image")
            return {"dry_run": True, "valid": True, "project_id": project_id,
                    "project_revision": project.revision, "would_attach": [image],
                    "original": original}  # fmt: skip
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

    def annotate(
        self, project_id, expected_revision, drawing_id, annotations, remove_ids=(), dry_run=False
    ):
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
        return self._saved(project_id, project.model_dump(), expected_revision, dry_run)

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
        self,
        project_id,
        expected_revision,
        scale=100,
        paper="A1",
        prefix="A",
        presentation=None,
        dry_run=False,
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, drawings=drawings)
        return self.apply(project_id, expected_revision, drawings=drawings)

    def set_sills(
        self,
        project_id,
        expected_revision,
        opening_ids,
        sill_above_floor_mm,
        evidence,
        dry_run=False,
    ):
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
        return self._saved(project_id, project.model_dump(), expected_revision, dry_run)

    def align_door_lines(self, project_id, expected_revision, door_ids=None, dry_run=False):
        """Move each glazed door's transom and horizontal glazing bars onto the window
        transoms they just miss on its facade (facade_lines.door_lines_off_transoms, 10-150 mm
        off), as lint's door_line_off_transom fix gives them: the transom first, then the bars
        again against the moved glass. `door_ids` limits it to those doors. Returns the project
        (or a dry run's preview) and `aligned`: each line moved, from where, by how much."""
        from tetragon.facade_lines import door_lines_off_transoms

        project = self.workspace.load(project_id)
        data = project.model_dump(mode="json")
        doors = {e["id"]: e for e in data["elements"] if e["kind"] == "door"}
        if door_ids is not None:
            unknown = sorted(set(door_ids) - set(doors))
            if unknown or len(set(door_ids)) != len(door_ids):
                raise ValueError(f"Select unique door IDs; not doors: {unknown}")
        wanted = set(door_ids) if door_ids is not None else set(doors)
        aligned = []
        for _ in range(3):  # the transom, then each bar against the glass it leaves
            misses = [m for m in door_lines_off_transoms(data) if m["door"] in wanted]
            if not misses:
                break
            moved = set()
            for miss in sorted(misses, key=lambda m: m["line"] != "transom"):
                if miss["door"] in moved:
                    continue  # its glass changed: measured again next pass
                doors[miss["door"]].update(miss["fix"])
                moved.add(miss["door"])
                aligned.append({k: miss[k] for k in ("door", "line", "z_mm", "window",
                                                     "transom_z_mm", "off_mm", "fix")})  # fmt: skip
        if not aligned:
            raise ValueError("No glazed door line is 10-150 mm off a window transom on its facade")
        saved = self._saved(project_id, data, expected_revision, dry_run)
        return {**saved, "aligned": aligned} if dry_run else {"project": saved, "aligned": aligned}

    def set_heads(
        self,
        project_id,
        expected_revision,
        opening_ids,
        head_above_floor_mm,
        evidence,
        dry_run=False,
    ):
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
        return self._saved(project_id, project.model_dump(), expected_revision, dry_run)

    def balcony_sheets(self, project_id, expected_revision, balcony_id, scale=20, dry_run=False):
        from tetragon.balcony_documentation import detail_views

        project = self.workspace.load(project_id)
        drawings = detail_views(project, balcony_id, scale)
        if {d["id"] for d in drawings} & {d.id for d in project.drawings}:
            raise ValueError(
                "Balcony detail IDs already exist; update their definitions explicitly"
            )
        if dry_run:
            return self.preview_apply(project_id, expected_revision, drawings=drawings)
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
        dry_run=False,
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=elements)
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
        dry_run=False,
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
        batch = dict(
            elements=[*result["elements"], *(c for c in changed if c["id"] not in new)],
            remove_elements=sorted(removed) or None,
        )
        extras = {"runs": result["runs"], "removed": sorted(removed)}
        if dry_run:
            return {**self.preview_apply(project_id, expected_revision, **batch), **extras}
        saved = self.apply(project_id, expected_revision, **batch)
        return {"project": saved.model_dump(mode="json"), **extras}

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
        dry_run=False,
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=elements)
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
        dry_run=False,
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
        extras = {
            "added": [e["id"] for e in elements],
            "clear_zones": {wid: [list(z) for z in zs] for wid, zs in clear_zones.items()},
        }
        if dry_run:
            return {
                **self.preview_apply(project_id, expected_revision, elements=elements),
                **extras,
            }
        saved = self.apply(project_id, expected_revision, elements=elements)
        return {"project": saved.model_dump(mode="json"), **extras}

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
        dry_run=False,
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=elements)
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
        dry_run=False,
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=[record])
        return self.apply(project_id, expected_revision, elements=[record])

    def attach_walls(
        self, project_id, expected_revision, wall_ids, target_id, *, detach=False, end="top",
        dry_run=False,
    ):  # fmt: skip
        """Revit's Attach Top/Base (or Detach Top/Base) for agents. `end` "top": the walls
        capped by the roof, floor or sweep `target_id` and raised to reach it, or let go of it
        and back to their level's height (placing.attached_tops, detached_tops). "base": the
        walls standing on it, lowered to reach it, or back on their level
        (placing.attached_bases, detached_bases)."""
        from tetragon import placing

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before attaching walls")
        data = project.model_dump(mode="json")
        walls = self._walls(data, list(wall_ids))
        target = next((e for e in data["elements"] if e["id"] == target_id), None)
        if target is None:
            raise ValueError(f"No element {target_id}")
        if end not in ("top", "base"):
            raise ValueError('end is "top" or "base"')
        top = end == "top"
        if detach:
            detached = placing.detached_tops if top else placing.detached_bases
            records = detached(walls, target, data["storeys"])
            if not records:
                raise ValueError(f"None of these walls' {end}s is attached to {target_id}")
        else:
            attached = placing.attached_tops if top else placing.attached_bases
            records = attached(walls, target, data["storeys"])
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=records)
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
        dry_run=False,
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=records)
        return self.apply(project_id, expected_revision, elements=records)

    def set_wall_join(
        self, project_id, expected_revision, wall_id, other_id, join, butting=None, dry_run=False
    ):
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=records)
        return self.apply(project_id, expected_revision, elements=records)

    def set_phase(
        self,
        project_id,
        expected_revision,
        element_ids,
        created=None,
        demolished=None,
        dry_run=False,
    ):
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=records)
        return self.apply(project_id, expected_revision, elements=records)

    def demolish(self, project_id, expected_revision, element_ids, dry_run=False):
        """Revit's Demolish: existing elements demolished in the new phase, with the doors,
        windows and dormers they host. They stay in the building as it stands and leave the
        proposal (tetragon.phasing)."""
        return self.set_phase(project_id, expected_revision, element_ids, demolished="new",
                              dry_run=dry_run)  # fmt: skip

    # ---------------------------------------------------------------- design options

    def detail_family(self, project_id, expected_revision, action, family_id, *, name=None,
                      drawing_id=None, annotation_ids=None, insertion_point=None,
                      insertion="centre", geometry=None, replace=False,
                      dry_run=False):  # fmt: skip
        """Revit's Detail Item families made in the project (Project.detail_families): "save"
        one drawn from a view's detail lines and filled regions about an insertion point
        (detail_components.family_from_detailing), or from its geometry {size_mm, lines,
        solids, hatches}; "delete" one no view uses."""
        from tetragon.detail_components import family_from_detailing

        data = self._at_revision(project_id, expected_revision)
        families = list(data.get("detail_families", []))
        exists = any(f["id"] == family_id for f in families)
        if action == "delete":
            if not exists:
                raise ValueError(f"There is no detail family {family_id}")
            users = sorted({f"{d['id']}:{a['id']}" for d in data["drawings"]
                            for a in d.get("annotations", [])
                            if a.get("component") == family_id
                            or any(e.get("component") == family_id
                                   for e in a.get("entries", []))})  # fmt: skip
            if users:
                raise ValueError(f"Detail family {family_id} is used by {', '.join(users)}: "
                                 "delete those first")  # fmt: skip
            data["detail_families"] = [f for f in families if f["id"] != family_id]
        elif action == "save":
            if exists and not replace:
                raise ValueError(f"There is already a detail family {family_id}: pass "
                                 "replace=true to redraw it")  # fmt: skip
            if not name:
                raise ValueError("A detail family needs a name")
            if drawing_id is not None:
                drawing = next((d for d in data["drawings"] if d["id"] == drawing_id), None)
                if drawing is None:
                    raise ValueError(f"There is no view {drawing_id}")
                if insertion_point is None:
                    raise ValueError("A detail family drawn from a view needs its insertion_point")
                family = family_from_detailing(drawing, annotation_ids or [], family_id, name,
                                               insertion_point, insertion)  # fmt: skip
            elif geometry is not None:
                family = {**geometry, "id": family_id, "name": name, "insertion": insertion}
            else:
                raise ValueError("A detail family is drawn from a view's detailing (drawing_id, "
                                 "annotation_ids, insertion_point) or given its geometry")  # fmt: skip
            data["detail_families"] = [family if f["id"] == family_id else f for f in families]
            if not exists:
                data["detail_families"].append(family)
        else:
            raise ValueError("action is save or delete")
        return self._saved(project_id, data, expected_revision, dry_run)

    def apply_facade_spec(self, project_id, expected_revision, spec, dry_run=False):
        """A declarative facade (tetragon.facade_spec) compiled into hosted windows and doors
        and saved in one batch: {"project", "added", "removed", "bays"}; with `dry_run` the
        records it would add, saving nothing."""
        from tetragon.facade_spec import compiled

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before changing it")
        made = compiled(project.model_dump(mode="json"), spec)
        extras = {"added": [e["id"] for e in made["elements"]], "removed": made["remove"],
                  "bays": made["bays"]}  # fmt: skip
        if dry_run:
            return {**extras, "elements": made["elements"], "dry_run": True}
        saved = self.apply(project_id, expected_revision, elements=made["elements"],
                           remove_elements=made["remove"])  # fmt: skip
        return {"project": saved, **extras}

    def set_revisions(
        self, project_id, expected_revision, revisions=(), remove_ids=(), dry_run=False
    ):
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
        return self._saved(project_id, data, expected_revision, dry_run)

    def set_view_template(self, project_id, expected_revision, template_id=None, name=None,
                          hidden_categories=None, halftone_categories=None,
                          from_drawing_id=None, remove=False, dry_run=False):  # fmt: skip
        """Revit's view templates (tetragon.view_graphics): one added from a view's
        Visibility/Graphics (Create Template from Current View) or from categories, changed,
        or removed (the views assigned to it keep its categories as their own). Returns
        (the saved project, the template's id)."""
        from tetragon import view_graphics

        data = self._at_revision(project_id, expected_revision)
        rows = {t["id"]: t for t in data.get("view_templates", [])}
        if remove:
            template = rows.pop(template_id, None)
            if template is None:
                raise ValueError(f"No view template {template_id}")
            for drawing in data["drawings"]:
                if drawing.get("view_template") == template_id:
                    drawing.pop("view_template")
                    drawing["hidden_categories"] = list(template["hidden_categories"])
                    drawing["halftone_categories"] = list(template["halftone_categories"])
        elif template_id in rows:
            row = dict(rows[template_id])
            for key, value in (("name", name), ("hidden_categories", hidden_categories),
                               ("halftone_categories", halftone_categories)):  # fmt: skip
                if value is not None:
                    row[key] = value
            rows[template_id] = row
        else:
            if not name:
                raise ValueError("A new view template needs a name")
            if from_drawing_id is not None:
                row = view_graphics.template_from(data, from_drawing_id, name)
            else:
                row = {"id": view_graphics.template_id(data, name), "name": name,
                       "hidden_categories": list(hidden_categories or []),
                       "halftone_categories": list(halftone_categories or [])}  # fmt: skip
            if template_id:
                row["id"] = template_id
            template_id = row["id"]
            rows[template_id] = row
        data["view_templates"] = list(rows.values())
        return self._saved(project_id, data, expected_revision, dry_run), template_id

    def add_model_line(self, project_id, expected_revision, storey_id, points,
                       line_style="thin", dry_run=False):  # fmt: skip
        """Revit's Model Line (tetragon.model_lines.placed). Returns (the saved project, its
        id)."""
        from tetragon.model_lines import placed

        data = self._at_revision(project_id, expected_revision)
        record = placed(data, storey_id, points, line_style)
        if dry_run:
            return self.preview_apply(project_id, expected_revision, model_lines=[record]), record[
                "id"
            ]
        saved = self.apply(project_id, expected_revision, model_lines=[record])
        return saved, record["id"]

    def remove_model_lines(self, project_id, expected_revision, ids, dry_run=False):
        """Model lines deleted by id."""
        if dry_run:
            return self.preview_apply(project_id, expected_revision, remove_model_lines=list(ids))
        return self.apply(project_id, expected_revision, remove_model_lines=list(ids))

    def place_matchlines(self, project_id, expected_revision, view_id, dry_run=False):
        """Revit's Matchlines on a parent view where its dependents meet (tetragon.matchlines),
        replacing those it had; its dependents show them."""
        from tetragon.matchlines import placed

        project = self._editing(project_id, expected_revision)
        parent, lines = placed(project.model_dump(mode="json"), view_id)
        return self._save_edit(project, expected_revision, drawings=[parent], dry_run=dry_run,
                               matchlines=[{"id": a["id"], "views": a["matched_views"]}
                                           for a in lines])  # fmt: skip

    def set_keynote_table(self, project_id, expected_revision, table_text=None, entries=None,
                          dry_run=False):  # fmt: skip
        """Revit's Keynoting Settings: the project's keynote table replaced, from Revit's keynote
        file (`table_text`, tetragon.keynotes.parsed) or `entries` ({key, text, parent}).
        Refused while an element's Keynote or a view's keynote names a key it drops."""
        from pydantic import ValidationError

        from tetragon.keynotes import parsed
        from tetragon.placing import refusal

        data = self._at_revision(project_id, expected_revision)
        if (table_text is None) == (entries is None):
            raise ValueError("Give the keynote table as text (Revit's keynote file) or entries")
        data["keynotes"] = (
            parsed(table_text) if table_text is not None else [dict(e) for e in entries]
        )
        try:
            Project.model_validate(data)  # refused with the table's own words, not pydantic's
        except ValidationError as exc:
            raise ValueError(refusal(exc)) from None
        return self._saved(project_id, data, expected_revision, dry_run)

    def keynote_table(self, project_id):
        """The project's keynote table, as rows and as Revit's keynote file, and what uses each
        key: the elements whose Keynote it is and the views keynoting it."""
        from tetragon.keynotes import table_text

        data = self.workspace.load(project_id).model_dump(mode="json")
        rows = data.get("keynotes", [])
        used = {}
        for element in data["elements"]:
            if element.get("keynote"):
                used.setdefault(element["keynote"], {"elements": [], "views": []})
                used[element["keynote"]]["elements"].append(element["id"])
        elements = {e["id"]: e for e in data["elements"]}
        from tetragon.keynotes import key_of

        for drawing in data["drawings"]:
            for a in drawing.get("annotations", []):
                key = key_of(a, elements) if a["kind"] == "keynote" else None
                if key:
                    views = used.setdefault(key, {"elements": [], "views": []})["views"]
                    if drawing["id"] not in views:
                        views.append(drawing["id"])
        return {"keynotes": rows, "table_text": table_text(rows), "used": used}

    def add_keynote(self, project_id, expected_revision, drawing_id, point, element_id=None,
                    key=None, leader_end=None, display="key", dry_run=False):  # fmt: skip
        """Revit's Keynote in a view: an Element keynote of `element_id` or a User keynote of
        `key` (tetragon.keynotes.placed)."""
        from tetragon import keynotes

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        drawing = next((d for d in data["drawings"] if d["id"] == drawing_id), None)
        if drawing is None:
            raise ValueError(f"There is no view {drawing_id}")
        if key is not None and key not in keynotes.texts(data):
            raise ValueError(f"{key} is not in the keynote table (set_keynote_table)")
        changed = keynotes.placed(drawing, data["elements"], point, element_id=element_id,
                                  key=key, leader_end=leader_end, display=display,
                                  z=float(drawing.get("position_mm", 0.0)))  # fmt: skip
        annotation = changed["annotations"][-1]
        shows = keynotes.key_of(annotation, {e["id"]: e for e in data["elements"]})
        return self._save_edit(project, expected_revision, drawings=[changed], dry_run=dry_run,
                               annotation_id=annotation["id"], key=shows)  # fmt: skip

    def add_wall_dimensions(self, project_id, expected_revision, drawing_id, wall_ids=None,
                            openings="widths", intersecting=True, offset_mm=1000.0,
                            dry_run=False):  # fmt: skip
        """Revit's Aligned Dimension by Entire Walls on a floor plan: a string along each wall
        (tetragon.placing.walls_dimensioned), its exterior walls by default."""
        from tetragon.placing import walls_dimensioned

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        drawing = next((d for d in data["drawings"] if d["id"] == drawing_id), None)
        if drawing is None:
            raise ValueError(f"There is no view {drawing_id}")
        changed, added = walls_dimensioned(data, drawing, wall_ids, openings, intersecting,
                                           offset_mm)  # fmt: skip
        return self._save_edit(project, expected_revision, drawings=[changed], dry_run=dry_run,
                               annotation_ids=added)  # fmt: skip

    def add_keynote_legend(self, project_id, expected_revision, drawing_id, point,
                           title="Keynote Legend", dry_run=False):  # fmt: skip
        """Revit's Keynote Legend in a view (tetragon.keynotes.legend_placed)."""
        from tetragon import keynotes

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        drawing = next((d for d in data["drawings"] if d["id"] == drawing_id), None)
        if drawing is None:
            raise ValueError(f"There is no view {drawing_id}")
        changed = keynotes.legend_placed(drawing, point, title,
                                         z=float(drawing.get("position_mm", 0.0)))  # fmt: skip
        return self._save_edit(project, expected_revision, drawings=[changed], dry_run=dry_run,
                               annotation_id=changed["annotations"][-1]["id"])  # fmt: skip

    def set_scope_box(self, project_id, expected_revision, box=None, remove_id=None, dry_run=False):
        """Revit's Scope Box (tetragon.scope_boxes): one added or changed (`box`; the views on
        it cropped to it again) or deleted (`remove_id`; its views keep their crop). Returns
        (the saved project, the box's id)."""
        from tetragon import scope_boxes

        data = self._at_revision(project_id, expected_revision)
        if (box is None) == (remove_id is None):
            raise ValueError("Give a scope box to add or change, or remove_id")
        if remove_id is not None:
            boxes, views = scope_boxes.box_removed(data, remove_id)
            box_id = remove_id
        else:
            boxes, views, record = scope_boxes.box_set(data, box)
            box_id = record["id"]
        data["scope_boxes"] = boxes
        changed = {v["id"]: v for v in views}
        data["drawings"] = [changed.get(d["id"], d) for d in data["drawings"]]
        return self._saved(project_id, data, expected_revision, dry_run), box_id

    def assign_scope_box(self, project_id, expected_revision, view_ids, box_id=None,
                         dry_run=False):  # fmt: skip
        """Views put on a scope box (cropped to it), or taken off theirs with `box_id` None
        (tetragon.scope_boxes.box_assigned)."""
        from tetragon.scope_boxes import box_assigned

        project = self._editing(project_id, expected_revision)
        views = box_assigned(project.model_dump(mode="json"), view_ids, box_id)
        return self._save_edit(project, expected_revision, drawings=views, dry_run=dry_run,
                               views=[v["id"] for v in views])  # fmt: skip

    def duplicate_dependent(self, project_id, expected_revision, view_id, box_id=None,
                            dry_run=False):  # fmt: skip
        """Revit's Duplicate as Dependent (tetragon.scope_boxes.dependent_duplicated), on a
        scope box with `box_id`."""
        from tetragon.scope_boxes import cropped_to, dependent_duplicated

        project = self._editing(project_id, expected_revision)
        data = project.model_dump(mode="json")
        view = dependent_duplicated(data, view_id)
        if box_id is not None:
            box = next((b for b in data.get("scope_boxes", []) if b["id"] == box_id), None)
            if box is None:
                raise ValueError(f"There is no scope box {box_id}")
            view = cropped_to(view, box)
        return self._save_edit(project, expected_revision, drawings=[view], dry_run=dry_run,
                               view_id=view["id"])  # fmt: skip

    def set_view_filter(self, project_id, expected_revision, filter_id=None, name=None,
                        categories=None, rules=None, remove=False, dry_run=False):  # fmt: skip
        """Revit's view filters (tetragon.view_graphics.filter_set): one added, changed or
        removed (and taken out of the views using it). Returns (the saved project, its id)."""
        from tetragon import view_graphics

        data = self._at_revision(project_id, expected_revision)
        filters, views, filter_id = view_graphics.filter_set(data, filter_id, name, categories,
                                                             rules, remove)  # fmt: skip
        data["view_filters"] = filters
        changed = {v["id"]: v for v in views}
        data["drawings"] = [changed.get(d["id"], d) for d in data["drawings"]]
        return self._saved(project_id, data, expected_revision, dry_run), filter_id

    def set_site_landscape(self, project_id, expected_revision, trees=(), plantings=(),
                           remove_ids=(), dry_run=False):  # fmt: skip
        """The site's trees, hedges and lawns (tetragon.landscape): added or changed by id,
        and removed."""
        data = self._at_revision(project_id, expected_revision)
        rows = {key: {r["id"]: r for r in data.get(key, [])} for key in ("trees", "plantings")}
        unknown = sorted(set(remove_ids) - rows["trees"].keys() - rows["plantings"].keys())
        if unknown:
            raise ValueError(f"No trees or plantings {unknown}")
        for key, given in (("trees", trees), ("plantings", plantings)):
            for row in given:
                rows[key][row["id"]] = {**rows[key].get(row["id"], {}), **row}
        for id in remove_ids:
            rows["trees"].pop(id, None)
            rows["plantings"].pop(id, None)
        data["trees"], data["plantings"] = (
            list(rows["trees"].values()),
            list(rows["plantings"].values()),
        )
        return self._saved(project_id, data, expected_revision, dry_run)

    def graphical_schedule(self, project_id, kind):
        """Vectorworks' and Revit's graphical door or window schedule
        (tetragon.graphical_schedule): its A3 SVG sheets written to the project's
        schedules folder. Returns {"kind", "types", "sheets": [paths]}. It schedules what the
        other schedules do (tetragon.schedules.scheduled: the proposal, each option set's
        primary option), marked as the project's sheets and browser mark them."""
        from tetragon.graphical_schedule import sheets, types
        from tetragon.live import opening_marks
        from tetragon.schedules import scheduled
        from tetragon.storage import contained

        stored = self.workspace.load(project_id).model_dump(mode="json")
        marks = opening_marks(stored)
        project = scheduled(stored)
        pages = sheets(project, kind, marks)
        directory = contained(
            self.workspace.root, self.workspace.project_dir(project_id) / "schedules"
        )
        directory.mkdir(parents=True, exist_ok=True)
        paths = []
        for number, svg in enumerate(pages, 1):
            path = directory / f"{kind}-schedule-{number}.svg"
            path.write_text(svg, encoding="utf-8")
            paths.append(str(path))
        return {"kind": kind, "types": len(types(project, kind, marks)), "sheets": paths,
                "revision": project["revision"]}  # fmt: skip

    def set_option_set(
        self, project_id, expected_revision, set_id, name, options, primary=None, dry_run=False
    ):
        """Revit's design options for agents (tetragon.design_options): an option set added or
        changed (New Option Set, New Option, Rename). `options` [{id, name}]; `primary` one of
        them, the first by default, or as it was."""
        from tetragon.design_options import with_set

        data = self._at_revision(project_id, expected_revision)
        changed = with_set(data, set_id, name, options, primary)
        return self._saved(project_id, changed, expected_revision, dry_run)

    def set_design_option(
        self, project_id, expected_revision, element_ids, option_id=None, dry_run=False
    ):
        """Revit's Add to Set: elements, and what they host, into a design option, or back into
        the main model for None."""
        from tetragon.design_options import assigned

        data = self._at_revision(project_id, expected_revision)
        records = assigned(data, element_ids, option_id)
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=records)
        return self.apply(project_id, expected_revision, elements=records)

    def make_primary_option(self, project_id, expected_revision, option_id, dry_run=False):
        """Revit's Make Primary: the option its set's primary, the one builds make."""
        from tetragon.design_options import made_primary

        data = self._at_revision(project_id, expected_revision)
        return self._saved(project_id, made_primary(data, option_id), expected_revision, dry_run)

    def accept_primary_option(self, project_id, expected_revision, set_id, dry_run=False):
        """Revit's Accept Primary: the set's primary option joins the main model, its other
        options and their elements are deleted, and the set is gone."""
        from tetragon.design_options import accepted

        data = self._at_revision(project_id, expected_revision)
        return self._saved(project_id, accepted(data, set_id), expected_revision, dry_run)

    def delete_design_option(self, project_id, expected_revision, option_id, dry_run=False):
        """Revit's Delete option: an option that isn't primary, with its elements."""
        from tetragon.design_options import deleted

        data = self._at_revision(project_id, expected_revision)
        return self._saved(project_id, deleted(data, option_id), expected_revision, dry_run)

    def add_roof_furniture(
        self,
        project_id,
        expected_revision,
        kind,
        params,
        *,
        replace_existing=False,
        dry_run=False,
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
        if dry_run:
            return self.preview_apply(project_id, expected_revision, elements=elements)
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
        safe_build_id(build_id)
        builds_dir = contained(self.workspace.root, directory / "builds")
        build_dir = contained(builds_dir, builds_dir / build_id)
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

        out_path = contained(audits_dir, audits_dir / f"{build_id}-{int(time.time() * 1000)}.json")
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

        from tetragon.subtasks import freecad_environment

        env = freecad_environment(os.environ)
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=self.settings.build_timeout_s,
            check=False,
        )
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

    def get_audit_findings(
        self,
        project_id: str,
        *,
        build_id: str | None = None,
        severity: str | None = None,
        category: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        """Read the latest (or named build's) geometry audit JSON on disk and paginate past
        the 50-finding cap, optionally filtering by severity and category."""
        import hashlib

        self.workspace.load(project_id)
        directory = self.workspace.project_dir(project_id)
        audits_dir = contained(self.workspace.root, directory / "audits")

        latest_build_id = None
        pointer = contained(self.workspace.root, directory / "latest-build.json")
        if pointer.is_file():
            try:
                latest_build_id = json.loads(pointer.read_text()).get("build_id")
            except (OSError, ValueError):
                latest_build_id = None

        candidates = []
        if build_id is not None:
            safe_build_id(build_id)
            contained(audits_dir, audits_dir / f"{build_id}.json")
            if audits_dir.is_dir():
                candidates = sorted(
                    audits_dir.glob(f"{build_id}-*.json"),
                    key=lambda p: (p.stat().st_mtime, p.name),
                )
                exact = audits_dir / f"{build_id}.json"
                if not candidates and exact.is_file():
                    candidates = [exact]
            if not candidates:
                raise ValueError(
                    f"No geometry audit found for build {build_id}; run audit_build_geometry first"
                )
        else:
            if audits_dir.is_dir():
                if latest_build_id:
                    candidates = sorted(
                        audits_dir.glob(f"{latest_build_id}-*.json"),
                        key=lambda p: (p.stat().st_mtime, p.name),
                    )
                    exact = audits_dir / f"{latest_build_id}.json"
                    if not candidates and exact.is_file():
                        candidates = [exact]
                if not candidates:
                    candidates = sorted(
                        audits_dir.glob("*.json"),
                        key=lambda p: (p.stat().st_mtime, p.name),
                    )
            if not candidates:
                raise ValueError("No geometry audit found; run audit_build_geometry first")

        audit_path = None
        report = None
        for cand in reversed(candidates):
            try:
                report = json.loads(cand.read_text())
                audit_path = cand
                break
            except (OSError, ValueError):
                continue
        if audit_path is None or report is None:
            raise ValueError("No readable geometry audit JSON found")

        resolved_build_id = report.get("build_id") or build_id or latest_build_id or audit_path.stem
        rows: list[dict] = []
        scan = report.get("intersection_scan")
        if isinstance(scan, dict):
            for row in scan.get("findings") or []:
                if isinstance(row, dict):
                    rows.append(
                        {
                            "category": row.get("category", "intersection"),
                            "severity": row.get("severity", "error"),
                            **row,
                        }
                    )
        elif isinstance(report.get("findings"), list):
            for row in report["findings"]:
                if isinstance(row, dict):
                    rows.append(
                        {
                            "category": row.get("category", "intersection"),
                            "severity": row.get("severity", "error"),
                            **row,
                        }
                    )

        room_audit = report.get("room_audit")
        if isinstance(room_audit, dict):
            for room in room_audit.get("rooms") or []:
                if isinstance(room, dict) and room.get("issues"):
                    rows.append(
                        {
                            "category": "room",
                            "severity": "warning",
                            "room_id": room.get("id"),
                            "issues": room["issues"],
                            **{k: v for k, v in room.items() if k not in ("id", "issues")},
                        }
                    )

        connections = report.get("connections")
        if isinstance(connections, dict):
            for chk in connections.get("checks") or []:
                if isinstance(chk, dict) and not chk.get("passed", True):
                    rows.append({"category": "connection", "severity": "error", **chk})

        if severity is not None:
            wanted_sev = severity.lower()
            rows = [r for r in rows if str(r.get("severity", "")).lower() == wanted_sev]
        if category is not None:
            wanted_cat = category.lower()
            rows = [r for r in rows if str(r.get("category", "")).lower() == wanted_cat]

        limit = max(1, min(int(limit), 1000))
        key = hashlib.sha256(
            json.dumps([audit_path.name, severity, category, limit]).encode()
        ).hexdigest()[:10]
        start = 0
        if cursor:
            try:
                cur_key, cur_offset = cursor.split(":", 1)
                start = int(cur_offset)
            except ValueError:
                raise ValueError(
                    "Invalid cursor; pass next_cursor from the previous page"
                ) from None
            if cur_key != key:
                raise ValueError(
                    "This cursor belongs to another audit query; start again without a cursor"
                )
            start = max(0, start)

        page = rows[start : start + limit]
        end = start + len(page)
        return {
            "project_id": project_id,
            "build_id": resolved_build_id,
            "audit_path": audit_path.name,
            "total": len(rows),
            "count": len(page),
            "next_cursor": f"{key}:{end}" if end < len(rows) else None,
            "findings": page,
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

    def restore(self, project_id: str, revision: int, expected_revision: int, dry_run=False):
        if revision < 0:
            raise ValueError("Revision must be nonnegative")
        path = contained(
            self.workspace.root,
            self.workspace.project_dir(project_id) / "history" / f"{revision}.json",
        )
        project = Project.model_validate_json(path.read_text())
        if project.id != project_id:
            raise ValueError("History project ID mismatch")
        return self._saved(project_id, project.model_dump(mode="json"), expected_revision, dry_run)

    # ------------------------------------------------- regional inventory & municipal archives

    def _inventory_store(self):
        from tetragon.inventory.store import InventoryStore

        return InventoryStore(self.workspace.root)

    def _archive_catalogue(self):
        from tetragon.archives.catalogue import ArchiveCatalogue

        return ArchiveCatalogue(self.workspace.root)

    def _archive_policy(self):
        from tetragon.archives.policy import ArchivePolicy

        return ArchivePolicy.load(self.workspace.root)

    def inventory_sync(
        self,
        preset: str = "greater-copenhagen-1850-1970",
        *,
        run_id: str | None = None,
        snapshot_utc: str | None = None,
        municipalities: list[str] | None = None,
        extract_dir: Path | None = None,
        page_size: int = 1000,
    ) -> dict:
        """Run or resume a snapshot-pinned regional building inventory (online GraphQL or extracts)."""
        from tetragon.inventory.preset import get_preset
        from tetragon.inventory.registry import sync_from_extracts, sync_inventory

        resolved = get_preset(preset)
        if municipalities:
            resolved = resolved.with_municipalities(municipalities)
        rid = run_id or f"inv-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
        if extract_dir is None:
            self.settings.credential("datafordeler")  # Without it no municipality can be read.
        store = self._inventory_store()
        if extract_dir is not None:
            edir = Path(extract_dir).expanduser().resolve()
            if not any(edir.is_relative_to(root) for root in self.workspace.source_roots):
                raise ValueError(
                    "Extract directory is outside configured source roots; add --source-root"
                )
            b_file = edir / "bygning.json"
            if not b_file.is_file():
                b_file = edir / "bygning.ndjson"
            if not b_file.is_file():
                raise ValueError(f"Expected bygning.json or bygning.ndjson in {edir.name}")
            op_file = next(
                (p for p in (edir / "opgang.json", edir / "opgang.ndjson") if p.is_file()), None
            )
            hn_file = next(
                (p for p in (edir / "husnummer.json", edir / "husnummer.ndjson") if p.is_file()),
                None,
            )
            return sync_from_extracts(
                store=store,
                preset=resolved,
                run_id=rid,
                buildings_path=b_file,
                opgang_path=op_file,
                husnummer_path=hn_file,
                snapshot_utc=snapshot_utc,
            )
        return sync_inventory(
            store=store,
            data=self.data,
            preset=resolved,
            run_id=rid,
            snapshot_utc=snapshot_utc,
            page_size=page_size,
        )

    def inventory_status(self, run_id: str | None = None) -> dict:
        """Return status, counts and missing-field audit for one run, or without one for the newest
        complete run of the largest area (else the newest)."""
        store = self._inventory_store()
        if run_id is not None:
            return store.run_status(run_id)
        runs = store.list_runs(limit=20)
        if not runs:
            return {
                "run_id": None,
                "preset_id": "greater-copenhagen-1850-1970",
                "state": "empty",
                "complete": False,
                "status_banner": "NO INVENTORY RUNS STORED",
                "total_unique_buildings": 0,
                "address_complete_buildings": 0,
                "unresolved_buildings": 0,
                "runs": [],
            }
        latest = store.run_status(store.latest_run_id())
        return {**latest, "runs": runs}

    def inventory_search(
        self,
        *,
        run_id: str | None = None,
        municipality: str | None = None,
        query: str | None = None,
        building_id: str | None = None,
        year_min: int | None = None,
        year_max: int | None = None,
        unresolved_only: bool = False,
        limit: int = 25,
        cursor: str | None = None,
    ) -> dict:
        """Bounded paginated search over stored inventory buildings and entrances."""
        return self._inventory_store().search_buildings(
            run_id=run_id,
            municipality=municipality,
            query=query,
            building_id=building_id,
            year_min=year_min,
            year_max=year_max,
            unresolved_only=unresolved_only,
            limit=limit,
            cursor=cursor,
        )

    def inventory_export(self, run_id: str, fmt: str = "csv", output: Path | None = None) -> dict:
        """Export one inventory run as UTF-8 CSV tables + run.json or an OOXML XLSX workbook."""
        from tetragon.inventory.export import export_inventory_csv, export_inventory_xlsx

        store = self._inventory_store()
        if fmt == "csv":
            return export_inventory_csv(store, run_id, output_dir=output)
        if fmt == "xlsx":
            return export_inventory_xlsx(store, run_id, output_path=output)
        raise ValueError("Export format must be 'csv' or 'xlsx'")

    def archive_plan(
        self,
        building_id: str,
        *,
        municipality: str | None = None,
        address: str | None = None,
        parcel_id: str | None = None,
        previous_names: list[str] | None = None,
    ) -> dict:
        """Plan municipal archive retrieval for a building using local inventory, catalogue and policy."""
        from tetragon.archives.jobs import ArchiveBatchQueue

        inv = self._inventory_store()
        cat = self._archive_catalogue()
        policy = self._archive_policy()
        building = inv.get_building(building_id)
        muni = municipality or (building.get("municipality") if building else None)
        route = policy.route_for(muni)
        entrances = list((building or {}).get("entrances") or [])
        if address and not any(e.get("address_text") == address for e in entrances):
            entrances.insert(
                0,
                {
                    "husnummer_id": "",
                    "address_text": address,
                    "parcel_id": parcel_id,
                    "is_primary": True,
                },
            )
        candidates = cat.list_candidates(building_id=building_id, limit=25)
        jobs = ArchiveBatchQueue(cat, policy).list_jobs(building_id=building_id, limit=25)
        inv_status = self.inventory_status()

        if any(j["state"] == "login_required" for j in jobs):
            primary_action = "Resume after login"
        elif candidates["total"] > 0:
            primary_action = "Review matches"
        elif route.landing_url and route.provider not in policy.disabled_providers:
            primary_action = "Open archive"
        else:
            primary_action = "Add downloaded PDF"

        return {
            "building_id": building_id,
            "municipality": route.municipality,
            "municipality_name": route.municipality_name,
            "provider": route.provider,
            "landing_url": route.landing_url,
            "verified_date": route.verified_date,
            "access_mode": route.permitted_mode,
            "provider_disabled": route.provider in policy.disabled_providers,
            "primary_action": primary_action,
            "manual_intake_available": True,
            "building": building,
            "entrances": entrances,
            "previous_names": list(previous_names or ()),
            "inventory": {
                "run_id": inv_status.get("run_id"),
                "scope": inv_status.get("preset_id"),
                "snapshot_utc": inv_status.get("snapshot_utc"),
                "complete": inv_status.get("complete", False),
                "total_unique_buildings": inv_status.get("total_unique_buildings", 0),
                "unmatched_entrances": inv_status.get("unresolved_buildings", 0),
            },
            "candidates_total": candidates["total"],
            "candidates": candidates["candidates"],
            "jobs": jobs,
        }

    def archive_open(
        self,
        building_id: str,
        *,
        municipality: str | None = None,
        address: str | None = None,
        previous_names: list[str] | None = None,
        launch_browser: bool = False,
    ) -> dict:
        """Return verified municipal search instructions and optionally open local browser."""
        from tetragon.archives.adapters import adapter_for_municipality

        plan = self.archive_plan(
            building_id,
            municipality=municipality,
            address=address,
            previous_names=previous_names,
        )
        policy = self._archive_policy()
        cat = self._archive_catalogue()
        adapter = adapter_for_municipality(plan["municipality"], policy, cat)
        if adapter is None:
            return {
                "provider": "manual",
                "municipality": plan["municipality"],
                "municipality_name": plan["municipality_name"],
                "mode": "manual",
                "browser_opened": False,
                "landing_url": None,
                "search_addresses": [
                    e["address_text"] for e in plan["entrances"] if e.get("address_text")
                ],
                "instructions": (
                    "No verified connector for this municipality yet; obtain drawings manually "
                    "and import the local PDF."
                ),
            }
        building_payload = plan["building"] or {
            "building_id": building_id,
            "municipality": plan["municipality"],
            "primary_address": address or "",
        }
        target = adapter.resolve_target(
            building_payload,
            plan["entrances"],
            previous_names=previous_names,
        )
        return adapter.open_case_search(target, launch_browser=launch_browser)

    def archive_intake_manual(
        self,
        source_path: Path,
        building_id: str,
        municipality: str,
        *,
        case_title: str = "",
        external_case_id: str = "",
        document_title: str = "",
        external_document_id: str = "",
        document_date: str | None = None,
        landing_url: str | None = None,
        cadastral_id: str | None = None,
        address_summary: str = "",
        dry_run: bool = False,
    ) -> dict:
        """Stage a locally downloaded municipal PDF with bounded validation and provenance."""
        from tetragon.archives.intake import stage_manual_pdf

        return stage_manual_pdf(
            workspace=self.workspace,
            catalogue=self._archive_catalogue(),
            policy=self._archive_policy(),
            source_path=source_path,
            building_id=building_id,
            municipality=municipality,
            case_title=case_title,
            external_case_id=external_case_id,
            document_title=document_title,
            external_document_id=external_document_id,
            document_date=document_date,
            landing_url=landing_url,
            cadastral_id=cadastral_id,
            address_summary=address_summary,
            dry_run=dry_run,
        )

    def _resolve_candidate_acquisition_id(self, candidate_id: str) -> str:
        from tetragon.archives.jobs import ArchiveBatchQueue

        cat = self._archive_catalogue()
        if candidate_id.startswith("ajob_"):
            job = ArchiveBatchQueue(cat, self._archive_policy()).get_job(candidate_id)
            if not job.get("acquisition_id"):
                raise ValueError(
                    f"Archive job {candidate_id} has no staged acquisition yet (state={job['state']})"
                )
            return job["acquisition_id"]
        cat.get_acquisition(candidate_id)
        return candidate_id

    def archive_review(
        self,
        job_or_acquisition_id: str,
        *,
        source_path: Path | None = None,
        render_previews: bool = True,
        allow_ocr: bool = False,
    ) -> dict:
        """Inspect and classify every page of a staged archive PDF (by job_id or acquisition_id)."""
        from tetragon.archives.intake import stage_manual_pdf
        from tetragon.archives.jobs import ArchiveBatchQueue
        from tetragon.archives.pages import review_acquisition_pages

        cat = self._archive_catalogue()
        policy = self._archive_policy()
        if job_or_acquisition_id.startswith("ajob_"):
            queue = ArchiveBatchQueue(cat, policy)
            job = queue.get_job(job_or_acquisition_id)
            acq_id = job.get("acquisition_id")
            if not acq_id:
                if source_path is None:
                    raise ValueError(
                        f"Archive job {job_or_acquisition_id} has no staged PDF; pass --file PATH to stage manually"
                    )
                staged = stage_manual_pdf(
                    workspace=self.workspace,
                    catalogue=cat,
                    policy=policy,
                    source_path=source_path,
                    building_id=job["building_id"],
                    municipality=job["municipality"],
                    external_case_id=job["case_id"],
                    external_document_id=job["document_id"],
                )
                acq_id = staged["acquisition"]["acquisition_id"]
                queue._set_state(
                    job["job_id"],
                    "staged",
                    reason="Manually staged PDF attached to job",
                    acquisition_id=acq_id,
                    sha256=staged["acquisition"]["sha256"],
                )
            review = review_acquisition_pages(
                catalogue=cat,
                acquisition_id=acq_id,
                render_previews=render_previews,
                allow_ocr=allow_ocr,
            )
            # Reviewing again doesn't undo an attachment, or make a withdrawn document usable.
            state = queue.get_job(job["job_id"])["state"]
            if state not in ("attached", "withdrawn", "retention_expired"):
                queue._set_state(job["job_id"], "reviewed", reason="Pages reviewed")
            return {**review, "job_id": job["job_id"]}

        return review_acquisition_pages(
            catalogue=cat,
            acquisition_id=job_or_acquisition_id,
            render_previews=render_previews,
            allow_ocr=allow_ocr,
        )

    def archive_candidates(
        self,
        *,
        building_id: str | None = None,
        case_id: str | None = None,
        project_id: str | None = None,
        municipality: str | None = None,
        limit: int = 25,
        cursor: str | None = None,
    ) -> dict:
        """Bounded paginated read of local archive candidates (no PDF bytes, no secrets)."""
        cat = self._archive_catalogue()
        res = cat.list_candidates(
            building_id=building_id,
            case_id=case_id,
            project_id=project_id,
            municipality=municipality,
            limit=limit,
            cursor=cursor,
        )
        return {**res, "warnings": []}

    def archive_pages(
        self,
        acquisition_id: str,
        *,
        include_correspondence: bool = False,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict:
        """Bounded paginated read of reviewed drawing pages for one acquisition."""
        from tetragon.archives.pages import list_reviewed_pages

        acq_id = self._resolve_candidate_acquisition_id(acquisition_id)
        res = list_reviewed_pages(
            self._archive_catalogue(),
            acq_id,
            include_correspondence=include_correspondence,
            category=category,
            limit=limit,
            cursor=cursor,
        )
        return {**res, "warnings": []}

    def archive_attach(
        self,
        candidate_id: str,
        project_id: str,
        expected_revision: int,
        *,
        page_index: int | None = None,
        crop_norm: list[float] | None = None,
        rotation_deg: int = 0,
        note: str = "",
        dry_run: bool = False,
    ) -> dict:
        """Attach a reviewed local archive PDF or selected drawing page derivative to a project."""
        from tetragon.archives.intake import attach_acquisition
        from tetragon.archives.jobs import ArchiveBatchQueue
        from tetragon.archives.pages import create_page_derivative

        cat = self._archive_catalogue()
        acq_id = self._resolve_candidate_acquisition_id(candidate_id)
        if page_index is not None:
            res = create_page_derivative(
                workspace=self.workspace,
                catalogue=cat,
                acquisition_id=acq_id,
                page_index=page_index,
                project_id=project_id,
                expected_revision=expected_revision,
                crop_norm=crop_norm,
                rotation_deg=rotation_deg,
                attach_to_project=True,
                dry_run=dry_run,
                policy=self._archive_policy(),
                note=note,
            )
            if not dry_run and candidate_id.startswith("ajob_"):
                ArchiveBatchQueue(cat, self._archive_policy())._set_state(
                    candidate_id,
                    "attached",
                    reason=f"Attached page {page_index} derivative {res['derivative_id']}",
                )
            return {
                "dry_run": bool(dry_run),
                "valid": bool(res["valid"]),
                "candidate_id": candidate_id,
                "acquisition_id": acq_id,
                "project_id": project_id,
                "revision": (
                    expected_revision if dry_run else res.get("project_revision", expected_revision)
                ),
                "reference_id": (
                    (res.get("attach_preview") or {}).get("reference", {}).get("id")
                    if dry_run
                    else res.get("reference_id")
                ),
                "sha256": res.get("derivative_sha256") or res.get("parent_sha256"),
                "page_index": page_index,
                "derivative_id": res.get("derivative_id"),
                "duplicate": bool(
                    (res.get("attach_preview") or {}).get("duplicate", False) if dry_run else False
                ),
                "warnings": res["warnings"],
            }

        res = attach_acquisition(
            workspace=self.workspace,
            catalogue=cat,
            acquisition_id=acq_id,
            project_id=project_id,
            expected_revision=expected_revision,
            note=note,
            dry_run=dry_run,
            policy=self._archive_policy(),
        )
        if not dry_run and candidate_id.startswith("ajob_"):
            ArchiveBatchQueue(cat, self._archive_policy())._set_state(
                candidate_id,
                "attached",
                reason=f"Attached reference {res['reference_id']}",
            )
        ref_id = res["reference"]["id"] if dry_run else res["reference_id"]
        sha = res["reference"]["sha256"] if dry_run else res["sha256"]
        return {
            "dry_run": bool(dry_run),
            "valid": bool(res["valid"]),
            "candidate_id": candidate_id,
            "acquisition_id": acq_id,
            "project_id": project_id,
            "revision": res["revision"],
            "reference_id": ref_id,
            "sha256": sha,
            "page_index": None,
            "derivative_id": None,
            "duplicate": bool(res.get("duplicate", False)),
            "warnings": [],
        }

    def archive_calibrate_page(
        self,
        derivative_id: str,
        start: tuple[float, float],
        end: tuple[float, float],
        distance_mm: float,
        *,
        check_start: tuple[float, float] | None = None,
        check_end: tuple[float, float] | None = None,
        check_distance_mm: float | None = None,
        expected_revision: int | None = None,
        unit: str | None = None,
        note: str = "",
        dry_run: bool = False,
    ) -> dict:
        """Calibrate a selected archive page derivative with optional orthogonal check span."""
        from tetragon.archives.pages import calibrate_page_derivative

        return calibrate_page_derivative(
            workspace=self.workspace,
            catalogue=self._archive_catalogue(),
            derivative_id=derivative_id,
            start=start,
            end=end,
            distance_mm=distance_mm,
            unit=unit,
            check_start=check_start,
            check_end=check_end,
            check_distance_mm=check_distance_mm,
            expected_revision=expected_revision,
            note=note,
            dry_run=dry_run,
            policy=self._archive_policy(),
        )

    def archive_coverage(self) -> dict:
        """Return the per-municipality manual, assisted and batch permission matrix."""
        policy = self._archive_policy()
        return {
            "disabled_providers": sorted(policy.disabled_providers),
            "municipalities": policy.coverage_matrix(),
        }

    # ------------------------------------------------------------------ cloud storage

    def _cloud_store(self):
        from tetragon.cloud import CloudStore

        return CloudStore(self.settings.credentials_dir)

    def _cloud_client(self, remote_name: str, *, transport=None, allow_private: bool = False):
        from tetragon.cloud import client_for

        store = self._cloud_store()
        remote = store.get_remote(remote_name, allow_private=allow_private)
        secrets = store.load_secrets(remote.name, remote.provider)
        return client_for(remote, secrets, transport=transport, allow_private=allow_private)

    def cloud_list_remotes(self) -> dict:
        """List configured cloud remotes (non-secret metadata only) and supported providers."""
        from tetragon.cloud import PROVIDER_META, PROVIDERS

        store = self._cloud_store()
        remotes = store.list_remotes()
        return {
            "providers": [
                {
                    "id": pid,
                    "label": PROVIDER_META[pid]["label"],
                    "summary": PROVIDER_META[pid]["summary"],
                    "config_fields": list(PROVIDER_META[pid]["config_fields"]),
                    "auth_fields": list(PROVIDER_META[pid]["auth_fields"]),
                    "portal_url": PROVIDER_META[pid]["portal_url"],
                }
                for pid in PROVIDERS
            ],
            "remotes": remotes,
        }

    def cloud_configure_remote(
        self,
        name: str,
        provider: str,
        *,
        config: dict | None = None,
        secrets: dict | None = None,
        allow_private: bool = False,
    ) -> dict:
        """Save one named cloud remote (metadata in remotes.json, secrets in mode-0600 cloud/<name>.json)."""
        return self._cloud_store().save_remote(
            name, provider, config=config, secrets=secrets, allow_private=allow_private
        )

    def cloud_remove_remote(self, name: str) -> dict:
        """Remove a configured cloud remote and its private credential file."""
        return self._cloud_store().remove_remote(name)

    def cloud_test_remote(self, name: str, *, transport=None, allow_private: bool = False) -> dict:
        """Verify credentials and folder access for one configured cloud remote."""
        client = self._cloud_client(name, transport=transport, allow_private=allow_private)
        try:
            return client.test()
        finally:
            client.close()

    def cloud_browse(
        self,
        remote: str,
        path: str = "",
        *,
        limit: int = 100,
        cursor: str | None = None,
        transport=None,
        allow_private: bool = False,
    ) -> dict:
        """Browse folders and files on a configured Dropbox, Google Drive, S3 or Nextcloud remote."""
        client = self._cloud_client(remote, transport=transport, allow_private=allow_private)
        try:
            page = client.list(path, limit=limit, cursor=cursor)
            return page.to_dict()
        finally:
            client.close()

    def cloud_pull_file(
        self,
        remote: str,
        remote_path: str,
        dest_dir: Path | str,
        *,
        transport=None,
        allow_private: bool = False,
    ) -> dict:
        """Download one bounded file from a cloud remote into a workspace-contained directory."""
        from tetragon.cloud import normalize_remote_path

        clean_path = normalize_remote_path(remote_path, allow_empty=False)
        target_dir = contained(self.workspace.root, Path(dest_dir).expanduser())
        target_dir.mkdir(parents=True, exist_ok=True)
        client = self._cloud_client(remote, transport=transport, allow_private=allow_private)
        try:
            dl = client.download(clean_path)
        finally:
            client.close()
        filename = Path(dl.name).name
        if not filename or filename in (".", ".."):
            raise ValueError("Invalid remote filename")
        out_path = contained(target_dir, target_dir / filename)
        fd, tmp_name = tempfile.mkstemp(prefix=".tetragon-pull-", dir=target_dir)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(dl.data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, out_path)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        return {
            "remote": dl.remote,
            "provider": dl.provider,
            "remote_path": dl.path,
            "local_path": str(out_path),
            "name": filename,
            "size": len(dl.data),
            "sha256": dl.sha256,
        }

    def cloud_pull_reference(
        self,
        project_id: str,
        remote: str,
        remote_path: str,
        *,
        expected_revision: int,
        kind: str = "auto",
        note: str = "",
        dry_run: bool = False,
        transport=None,
        allow_private: bool = False,
    ) -> dict:
        """Download one file from Dropbox/GDrive/S3/Nextcloud and attach it as a hashed project reference."""
        from tetragon.cloud import normalize_remote_path, provenance_note

        clean_path = normalize_remote_path(remote_path, allow_empty=False)
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before importing a source")
        client = self._cloud_client(remote, transport=transport, allow_private=allow_private)
        try:
            dl = client.download(clean_path)
            remote_meta = client.remote
        finally:
            client.close()
        filename = Path(dl.name).name
        suffix = Path(filename).suffix.lower()
        resolved_kind = kind
        if resolved_kind == "auto":
            if suffix == ".pdf":
                resolved_kind = "plan"
            elif suffix in {".png", ".jpg", ".jpeg", ".heic", ".tif", ".tiff"}:
                resolved_kind = "image"
            else:
                resolved_kind = "survey"
        source_note = (note or provenance_note(remote_meta, clean_path)).strip()[:120]
        # A folder of its own for each pull, so two files of the same name never meet.
        with tempfile.TemporaryDirectory(
            prefix=".cloud-", dir=self.workspace.project_dir(project_id)
        ) as staging:
            staged = contained(Path(staging), Path(staging) / filename)
            staged.write_bytes(dl.data)
            res = self.workspace.import_reference(
                project_id,
                staged,
                resolved_kind,
                note=source_note,
                expected_revision=expected_revision,
                dry_run=dry_run,
            )
        if dry_run:
            return {
                "dry_run": True,
                "valid": True,
                "project_id": project_id,
                "revision": res["revision"],
                "remote": dl.remote,
                "provider": dl.provider,
                "remote_path": dl.path,
                "reference_id": res["reference"]["id"],
                "sha256": dl.sha256,
                "size": len(dl.data),
                "note": source_note,
                "duplicate": bool(res["duplicate"]),
            }
        ref = next((r for r in res.references if r.sha256 == dl.sha256), None)
        return {
            "dry_run": False,
            "valid": True,
            "project_id": project_id,
            "revision": res.revision,
            "remote": dl.remote,
            "provider": dl.provider,
            "remote_path": dl.path,
            "reference_id": ref.id if ref else None,
            "sha256": dl.sha256,
            "size": len(dl.data),
            "note": ref.note if ref else source_note,
            "duplicate": res.revision == expected_revision,
        }

    def _latest_build(self, project_id: str) -> tuple[Path, int] | None:
        """The folder and model revision of the build the project points to, if it has one.
        Only a finished build is ever pointed to."""
        directory = self.workspace.project_dir(project_id)
        pointer = contained(self.workspace.root, directory / "latest-build.json")
        if not pointer.is_file():
            return None
        latest = json.loads(pointer.read_text(encoding="utf-8"))
        builds = contained(self.workspace.root, directory / "builds")
        folder = contained(builds, builds / safe_build_id(latest["build_id"]))
        return (folder, int(latest["revision"])) if folder.is_dir() else None

    def cloud_push_project(
        self,
        project_id: str,
        remote: str,
        *,
        remote_prefix: str = "",
        include: str = "project",
        dry_run: bool = False,
        transport=None,
        allow_private: bool = False,
    ) -> dict:
        """Push project JSON, latest build exports, or proposal packages to a configured cloud remote.

        `revision` is the model revision of what is sent, and `warnings` says when that is older
        than the model now."""
        import io
        import zipfile

        from tetragon.cloud import join_remote_path, normalize_remote_path

        if include not in ("project", "latest-build", "package"):
            raise ValueError("include must be 'project', 'latest-build', or 'package'")
        project = self.workspace.load(project_id)
        proj_dir = self.workspace.project_dir(project_id)
        prefix = normalize_remote_path(remote_prefix or project.id, allow_empty=True)

        files_to_push: list[tuple[str, bytes, str]] = []
        warnings: list[str] = []
        revision = project.revision

        def older(what: str, made: int) -> None:
            if made != project.revision:
                warnings.append(
                    f"{what} is of revision {made}; the model is now at revision {project.revision}"
                )

        proj_file = contained(proj_dir, proj_dir / "project.json")
        if include == "project":
            files_to_push.append(
                (f"{project.id}.tetragon", proj_file.read_bytes(), "application/json")
            )
        elif include == "latest-build":
            built = self._latest_build(project_id)
            if built is None:
                raise ValueError(f"Project {project_id} has no completed build to push")
            latest, revision = built
            older(f"Build {latest.name}", revision)
            for path in sorted(latest.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                rel = path.relative_to(latest).as_posix()
                suffix = path.suffix.lower()
                if suffix not in {
                    ".pdf",
                    ".svg",
                    ".dxf",
                    ".ifc",
                    ".fcstd",
                    ".json",
                    ".png",
                    ".jpg",
                }:
                    continue
                ctype = (
                    "application/pdf"
                    if suffix == ".pdf"
                    else "application/json"
                    if suffix == ".json"
                    else "image/png"
                    if suffix == ".png"
                    else "image/jpeg"
                    if suffix == ".jpg"
                    else "application/octet-stream"
                )
                files_to_push.append((f"builds/{latest.name}/{rel}", path.read_bytes(), ctype))
            if not files_to_push:
                raise ValueError(f"Latest build {latest.name} contains no export files")
        elif include == "package":
            pkg_root = contained(proj_dir, proj_dir / "packages")
            # The finished packages; one being written is in a folder of its own.
            zips = sorted(pkg_root.glob("*.zip")) if pkg_root.is_dir() else []
            if zips:
                newest = max(zips, key=lambda p: p.stat().st_mtime)
                try:
                    with zipfile.ZipFile(newest) as bundle:
                        manifest = json.loads(bundle.read(f"{newest.stem}/manifest.json"))
                    revision = int(manifest["project"]["revision"])
                except (zipfile.BadZipFile, KeyError, TypeError, ValueError) as error:
                    raise ValueError(
                        f"Package {newest.name} can't be read; make it again"
                    ) from error
                older(f"Package {newest.name}", revision)
                files_to_push.append((newest.name, newest.read_bytes(), "application/zip"))
            else:
                # Assemble a clean ZIP of project.json + latest build artifacts in memory
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("project.json", proj_file.read_bytes())
                    built = self._latest_build(project_id)
                    if built is None:
                        warnings.append(
                            "There is no completed build: only the project file is sent"
                        )
                    else:
                        latest, made = built
                        older(f"Build {latest.name}", made)
                        for path in sorted(latest.rglob("*")):
                            if path.is_file() and not path.is_symlink():
                                zf.writestr(
                                    f"builds/{latest.name}/{path.relative_to(latest).as_posix()}",
                                    path.read_bytes(),
                                )
                files_to_push.append(
                    (f"{project.id}-r{project.revision}.zip", buf.getvalue(), "application/zip")
                )

        if dry_run:
            return {
                "dry_run": True,
                "project_id": project_id,
                "revision": revision,
                "remote": remote,
                "include": include,
                "warnings": warnings,
                "uploads": [
                    {
                        "path": join_remote_path(prefix, rel, allow_empty=False),
                        "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                    for rel, data, _ in files_to_push
                ],
            }

        client = self._cloud_client(remote, transport=transport, allow_private=allow_private)
        receipts = []
        try:
            for rel, data, ctype in files_to_push:
                dest = join_remote_path(prefix, rel, allow_empty=False)
                receipts.append(client.upload(dest, data, content_type=ctype).to_dict())
        finally:
            client.close()
        return {
            "dry_run": False,
            "project_id": project_id,
            "revision": revision,
            "remote": remote,
            "provider": client.remote.provider,
            "include": include,
            "warnings": warnings,
            "uploads": receipts,
        }
