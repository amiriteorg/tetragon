"""Reading a project's elements a page at a time: by id, kind, storey, host, family, phase,
design option, type or plan extent, with only the fields asked for.

Pure functions over the JSON form of a project (`Project.model_dump(mode="json")`).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter

from tetragon.errors import UnknownIds
from tetragon.live import CATEGORIES

KINDS = tuple(CATEGORIES)
PHASES = ("existing", "new", "demolished")
MAX_LIMIT = 1000


def _local(origin, rotation_deg, points):
    a = math.radians(rotation_deg or 0)
    c, s = math.cos(a), math.sin(a)
    ox, oy = origin
    return [(ox + c * x - s * y, oy + s * x + c * y) for x, y in points]


def _rectangle(width, depth, start=(0.0, 0.0)):
    x, y = start
    return [(x, y), (x + width, y), (x + width, y + depth), (x, y + depth)]


def plan_points(element: dict, by_id: dict) -> list[tuple[float, float]]:
    """Points spanning an element's plan extent: a wall's faces, an opening's jambs, a slab's
    or room-like outline, a path, a roof's footprint, a balcony's deck, a stair's runs and
    landings, a dormer's outline on its roof. Approximate where the build works the shape out
    (dormer cheeks on a roof of several pitches); empty where there is none to find."""
    from tetragon import placing

    kind = element["kind"]
    host = by_id.get(element.get("host"))
    if kind == "roof":
        if element.get("outline"):
            return placing.footprint(element)
        o = element.get("overhang_mm", 0)
        box = _rectangle(element["length_mm"] + 2 * o, element["width_mm"] + 2 * o, (-o, -o))
        return _local(element["origin"], element.get("rotation_deg"), box)
    if kind == "balcony":
        shape = element.get("outline") or _rectangle(
            element.get("width_mm", 3000), element.get("projection_mm", 1500)
        )
        return _local(element["origin"], element.get("rotation_deg"), shape)
    if kind == "stair":
        points = []
        for run in element.get("runs", []):
            box = _rectangle(element.get("width_mm", 980), run["risers"] * element["going_mm"])
            points += _local(run["origin"], run.get("rotation_deg"), box)
        for landing in element.get("landings", []):
            points += [tuple(p) for p in landing["outline"]]
        return points
    if kind in ("sweep", "cornice", "gutter"):
        return [tuple(p[:2]) for p in element.get("path", [])]
    if kind == "dormer":
        return placing.dormer_outline(element, host) if host else []
    if kind in ("window", "door") and not host:
        return []
    lines = placing.plan_outlines([element, host] if host else [element], [element["id"]])
    return [tuple(p[:2]) for line in lines for p in line]


def plan_extent(element: dict, by_id: dict) -> list[float] | None:
    """[min_x, min_y, max_x, max_y] of an element in plan, local mm, or None."""
    try:
        points = plan_points(element, by_id)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _overlaps(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _phase(element):
    if element.get("phase_demolished") == "new":
        return "demolished"
    return element.get("phase_created", "existing")


def _query_key(query: dict) -> str:
    """A short digest of a query's filters, so a cursor only continues its own query."""
    text = json.dumps(query, sort_keys=True, separators=(",", ":"), default=list)
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def _cursor(revision, offset, key):
    return f"{revision}:{offset}:{key}"


def _offset(cursor, revision, key):
    if not cursor:
        return 0
    try:
        at, offset, query = cursor.split(":")
        at, offset = int(at), int(offset)
    except ValueError:
        raise ValueError("Invalid cursor; pass next_cursor from the previous page") from None
    if at != revision:
        raise ValueError(
            f"The project changed since this cursor (revision {at}, now {revision}); "
            "start again without a cursor"
        )
    if query != key:
        raise ValueError("This cursor belongs to another query; pass the same filters")
    return max(0, offset)


def elements(
    project: dict,
    *,
    ids=None,
    kinds=None,
    storey=None,
    host=None,
    family=None,
    phase=None,
    design_option=None,
    same_type_as=None,
    within_bbox_mm=None,
    fields=None,
    cursor=None,
    limit=100,
) -> dict:
    """The project's elements matching every filter given, in project order, a page at a time.

    `design_option` "" selects the main model. `within_bbox_mm` [min_x, min_y, max_x, max_y]
    keeps the elements whose plan extent meets the box. `same_type_as` is Revit's Select All
    Instances. `fields` keeps only those fields (id and kind always). Ids asked for but not in
    the project come back as `missing`."""
    key = _query_key(dict(
        ids=ids, kinds=kinds, storey=storey, host=host, family=family, phase=phase,
        design_option=design_option, same_type_as=same_type_as, within_bbox_mm=within_bbox_mm,
        fields=fields, limit=limit,
    ))  # fmt: skip
    rows = project["elements"]
    by_id = {e["id"]: e for e in rows}
    if kinds is not None and set(kinds) - set(KINDS):
        unknown = sorted(set(kinds) - set(KINDS))
        raise ValueError(f"Unknown element kinds {unknown}; use {', '.join(KINDS)}")
    if phase is not None and phase not in PHASES:
        raise ValueError(f"Unknown phase {phase}; use {', '.join(PHASES)}")
    if storey is not None and storey not in {s["id"] for s in project["storeys"]}:
        raise UnknownIds("storey", [storey], f"Unknown storey {storey}")
    if within_bbox_mm is not None:
        if len(within_bbox_mm) != 4 or not all(math.isfinite(v) for v in within_bbox_mm):
            raise ValueError("within_bbox_mm is [min_x, min_y, max_x, max_y] in mm")
        x0, y0, x1, y1 = within_bbox_mm
        within_bbox_mm = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
    limit = max(1, min(int(limit), MAX_LIMIT))
    missing = []
    if ids is not None:
        missing = [i for i in ids if i not in by_id]
        wanted = set(ids)
        rows = [e for e in rows if e["id"] in wanted]
    if same_type_as is not None:
        if same_type_as not in by_id:
            raise UnknownIds("element", [same_type_as], f"Unknown element {same_type_as}")
        from tetragon.view_tools import all_instances

        same = set(all_instances(project["elements"], [same_type_as]))
        rows = [e for e in rows if e["id"] in same]
    if kinds is not None:
        rows = [e for e in rows if e["kind"] in set(kinds)]
    if storey is not None:
        rows = [e for e in rows if e.get("storey") == storey]
    if host is not None:
        rows = [e for e in rows if e.get("host") == host]
    if family is not None:
        rows = [e for e in rows if e.get("family") == family]
    if phase is not None:
        rows = [e for e in rows if _phase(e) == phase]
    if design_option is not None:
        rows = [e for e in rows if (e.get("design_option") or "") == design_option]
    if within_bbox_mm is not None:
        rows = [
            e
            for e in rows
            if (extent := plan_extent(e, by_id)) is not None and _overlaps(extent, within_bbox_mm)
        ]
    revision = project["revision"]
    start = _offset(cursor, revision, key)
    page = rows[start : start + limit]
    if fields:
        keep = {"id", "kind", *fields}
        page = [{k: v for k, v in e.items() if k in keep} for e in page]
    end = start + len(page)
    found = [f"{n} {kind}{'s' * (n > 1)}" for kind, n in Counter(e["kind"] for e in rows).items()]
    return {
        "project_id": project["id"],
        "revision": revision,
        "total": len(rows),
        "elements": page,
        "next_cursor": _cursor(revision, end, key) if end < len(rows) else None,
        "missing": missing,
        # In words and after the records: small models count those themselves, and miscount.
        "found": ", ".join(found) or "no elements",
    }


# ---------------------------------------------------------------- geometric queries & coordinates


FIND_KINDS = (*KINDS, "room")
FRAMES = ("local", "map")


def _point_segment_distance(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 < 1e-18:
        return math.dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def _point_polyline_distance(p: tuple[float, float], points: list[tuple[float, float]]) -> float:
    if not points:
        return math.inf
    if len(points) == 1:
        return math.dist(p, points[0])
    return min(_point_segment_distance(p, a, b) for a, b in zip(points, points[1:], strict=False))


def _point_polygon_distance(
    p: tuple[float, float],
    ring: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]] | tuple = (),
) -> tuple[float, bool]:
    from tetragon.geometry2d import inside

    pts = [(float(q[0]), float(q[1])) for q in ring]
    if len(pts) < 3:
        d = _point_polyline_distance(p, pts)
        return (0.0, True) if d <= 1e-6 else (d, False)
    edge_dist = min(
        _point_segment_distance(p, pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))
    )
    hole_rings = [[(float(q[0]), float(q[1])) for q in h] for h in holes if len(h) >= 3]
    for hole in hole_rings:
        h_dist = min(
            _point_segment_distance(p, hole[i], hole[(i + 1) % len(hole)]) for i in range(len(hole))
        )
        edge_dist = min(edge_dist, h_dist)
    in_outer = inside(p, pts)
    in_hole = any(inside(p, hole) for hole in hole_rings)
    if in_outer and not in_hole:
        return 0.0, True
    if edge_dist <= 1e-6:
        return 0.0, True
    return edge_dist, False


def _wall_rect(wall: dict) -> list[tuple[float, float]] | None:
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1e-9:
        return None
    half = float(wall.get("thickness_mm", 300.0)) / 2.0
    nx, ny = -(y1 - y0) / length * half, (x1 - x0) / length * half
    return [
        (x0 + nx, y0 + ny),
        (x1 + nx, y1 + ny),
        (x1 - nx, y1 - ny),
        (x0 - nx, y0 - ny),
    ]


def _opening_rect(opening: dict, host: dict) -> list[tuple[float, float]] | None:
    (x0, y0), (x1, y1) = host["start"], host["end"]
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1e-9:
        return None
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    half = float(host.get("thickness_mm", 300.0)) / 2.0
    nx, ny = -uy * half, ux * half
    off = float(opening.get("offset_mm", 0.0))
    width = float(opening.get("width_mm", 0.0))
    ax, ay = x0 + ux * off, y0 + uy * off
    bx, by = x0 + ux * (off + width), y0 + uy * (off + width)
    return [
        (ax + nx, ay + ny),
        (bx + nx, by + ny),
        (bx - nx, by - ny),
        (ax - nx, ay - ny),
    ]


def _element_distance(
    element: dict, point: tuple[float, float], by_id: dict[str, dict]
) -> tuple[float, bool] | None:
    """Return (distance_mm, inside) from `point` to an element's plan footprint, or None."""
    from tetragon import placing

    kind = element["kind"]
    try:
        if kind == "wall":
            rect = _wall_rect(element)
            if rect is None:
                d = math.dist(point, element["start"])
                return (0.0, True) if d <= 1e-6 else (d, False)
            return _point_polygon_distance(point, rect)
        if kind in ("window", "door"):
            host = by_id.get(element.get("host"))
            if not host or host.get("kind") != "wall":
                return None
            rect = _opening_rect(element, host)
            if rect is None:
                return None
            return _point_polygon_distance(point, rect)
        if kind in ("slab", "ceiling"):
            return _point_polygon_distance(point, element["outline"], element.get("openings") or ())
        if kind == "roof":
            if element.get("outline"):
                poly = placing.footprint(element)
            else:
                overhang = float(element.get("overhang_mm", 0.0))
                box = _rectangle(
                    float(element["length_mm"]) + 2 * overhang,
                    float(element["width_mm"]) + 2 * overhang,
                    (-overhang, -overhang),
                )
                poly = _local(element["origin"], element.get("rotation_deg"), box)
            return _point_polygon_distance(point, poly)
        if kind == "balcony":
            shape = element.get("outline") or _rectangle(
                float(element.get("width_mm", 3000.0)),
                float(element.get("projection_mm", 1500.0)),
            )
            poly = _local(element["origin"], element.get("rotation_deg"), shape)
            return _point_polygon_distance(point, poly)
        if kind == "dormer":
            host = by_id.get(element.get("host"))
            if not host:
                return None
            poly = placing.dormer_outline(element, host)
            return _point_polygon_distance(point, poly)
        if kind == "column":
            if element.get("profile") == "round":
                radius = float(element.get("width_mm", 300.0)) / 2.0
                d_center = math.dist(point, element["position"])
                if d_center <= radius + 1e-9:
                    return 0.0, True
                return d_center - radius, False
            return _point_polygon_distance(point, placing.column_outline(element))
        if kind == "fixture":
            return _point_polygon_distance(point, placing.column_outline(element))
        if kind in ("railing", "sweep", "cornice", "gutter"):
            path = [(float(p[0]), float(p[1])) for p in element.get("path", [])]
            if not path:
                return None
            dist = _point_polyline_distance(point, path)
            return (0.0, True) if dist <= 1e-6 else (dist, False)
        if kind == "stair":
            polys: list[list[tuple[float, float]]] = []
            width = float(element.get("width_mm", 980.0))
            going = float(element.get("going_mm", 280.0))
            for run in element.get("runs", []):
                box = _rectangle(width, run["risers"] * going)
                polys.append(_local(run["origin"], run.get("rotation_deg"), box))
            for landing in element.get("landings", []):
                polys.append([(float(p[0]), float(p[1])) for p in landing["outline"]])
            if not polys:
                return None
            results = [_point_polygon_distance(point, poly) for poly in polys]
            best_dist = min(r[0] for r in results)
            is_inside = any(r[1] for r in results)
            return (0.0, True) if is_inside else (best_dist, False)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    return None


def find_elements_at(
    project: dict,
    point_mm: list[float] | tuple[float, ...],
    *,
    storey: str | None = None,
    radius_mm: float = 50.0,
    kinds: list[str] | None = None,
) -> dict:
    """Find all elements (and rooms) whose plan footprint contains or lies within `radius_mm`
    of `point_mm` [x, y] in local millimetres, sorted by distance_mm ascending."""
    if len(point_mm) != 2 or not all(math.isfinite(float(v)) for v in point_mm):
        raise ValueError("point_mm must be [x, y] in finite local millimetres")
    if not math.isfinite(float(radius_mm)) or float(radius_mm) < 0:
        raise ValueError("radius_mm must be finite and non-negative")
    if kinds is not None and set(kinds) - set(FIND_KINDS):
        unknown = sorted(set(kinds) - set(FIND_KINDS))
        raise ValueError(f"Unknown kinds {unknown}; use {', '.join(FIND_KINDS)}")
    if storey is not None and storey not in {s["id"] for s in project.get("storeys", [])}:
        raise UnknownIds("storey", [storey], f"Unknown storey {storey}")

    px, py = float(point_mm[0]), float(point_mm[1])
    radius = float(radius_mm)
    wanted_kinds = set(kinds) if kinds is not None else None
    rows = project.get("elements", [])
    by_id = {e["id"]: e for e in rows}

    found = []
    for elem in rows:
        if wanted_kinds is not None and elem["kind"] not in wanted_kinds:
            continue
        if storey is not None and elem.get("storey") != storey:
            continue
        hit = _element_distance(elem, (px, py), by_id)
        if hit is None:
            continue
        dist, is_inside = hit
        if is_inside or dist <= radius + 1e-9:
            found.append(
                {
                    "id": elem["id"],
                    "kind": elem["kind"],
                    "storey": elem.get("storey"),
                    "name": elem.get("name", ""),
                    "distance_mm": round(float(dist), 3),
                    "inside": bool(is_inside),
                }
            )

    if wanted_kinds is None or "room" in wanted_kinds:
        for room in project.get("rooms", []):
            if storey is not None and room.get("storey") != storey:
                continue
            dist, is_inside = _point_polygon_distance((px, py), room["outline"])
            if is_inside or dist <= radius + 1e-9:
                found.append(
                    {
                        "id": room["id"],
                        "kind": "room",
                        "storey": room.get("storey"),
                        "name": room.get("name", ""),
                        "distance_mm": round(float(dist), 3),
                        "inside": bool(is_inside),
                    }
                )

    found.sort(key=lambda item: (item["distance_mm"], 0 if item["inside"] else 1, item["id"]))
    return {
        "project_id": project["id"],
        "point_mm": [px, py],
        "radius_mm": radius,
        "count": len(found),
        "elements": found,
    }


def element_relations(project: dict, element_id: str) -> dict:
    """Return host, hosted elements, wall joins, cap_by/capped, trim_by/trimmed, phasing,
    design option and family metadata for one element."""
    from tetragon import wall_joins as wj

    rows = project.get("elements", [])
    by_id = {e["id"]: e for e in rows}
    element = by_id.get(element_id)
    if element is None:
        raise UnknownIds("element", [element_id], f"Unknown element {element_id}")

    hosted = [e["id"] for e in rows if e.get("host") == element_id]
    cap_by = list(element.get("cap_by") or [])
    capped_elements = [e["id"] for e in rows if element_id in (e.get("cap_by") or ())]
    base_by = list(element.get("base_by") or [])
    based_elements = [e["id"] for e in rows if element_id in (e.get("base_by") or ())]
    trim_by = list(element.get("trim_by") or [])
    trimmed_elements = [e["id"] for e in rows if element_id in (e.get("trim_by") or ())]

    joins = []
    if element["kind"] == "wall":
        storey_elev = {
            s["id"]: float(s.get("elevation_mm", 0.0)) for s in project.get("storeys", [])
        }

        def z_span(wall: dict) -> tuple[float, float]:
            base = storey_elev.get(wall.get("storey"), 0.0) + float(wall.get("base_mm", 0.0))
            return base, base + float(wall.get("height_mm", 0.0))

        my_z = z_span(element)
        other_walls = [e for e in rows if e["kind"] == "wall" and e["id"] != element_id]

        def z_overlaps(other: dict) -> bool:
            oz = z_span(other)
            return min(my_z[1], oz[1]) - max(my_z[0], oz[0]) > wj.TOLERANCE_MM

        for endpoint in wj.ENDS:
            point = element[endpoint]
            my_join = wj.join(element, endpoint)
            for other in other_walls:
                if not z_overlaps(other) or not wj.on_line(point, other):
                    continue
                other_end = wj.end_at(other, point)
                if other_end and not wj.in_line(element, other):
                    theirs = wj.join(other, other_end)
                    same_role = element.get("role", "unspecified") == other.get(
                        "role", "unspecified"
                    )
                    effective = wj.corner(my_join, theirs, same_role)
                else:
                    effective = my_join
                joins.append(
                    {
                        "endpoint": endpoint,
                        "other_wall_id": other["id"],
                        "other_endpoint": other_end or "middle",
                        "join": effective,
                        "configured_join": my_join,
                    }
                )

        # Also capture T-junctions where another wall ends on this wall's interior span.
        for other in other_walls:
            if not z_overlaps(other):
                continue
            for other_end in wj.ENDS:
                pt = other[other_end]
                if wj.on_line(pt, element) and wj.end_at(element, pt) is None:
                    their_join = wj.join(other, other_end)
                    joins.append(
                        {
                            "endpoint": "middle",
                            "other_wall_id": other["id"],
                            "other_endpoint": other_end,
                            "join": their_join,
                            "configured_join": their_join,
                        }
                    )

    return {
        "element_id": element["id"],
        "kind": element["kind"],
        "storey": element.get("storey"),
        "host": element.get("host"),
        "hosted": hosted,
        "wall_joins": joins,
        "cap_by": cap_by,
        "capped_elements": capped_elements,
        "base_by": base_by,
        "based_elements": based_elements,
        "trim_by": trim_by,
        "trimmed_elements": trimmed_elements,
        "phase_created": element.get("phase_created", "existing"),
        "phase_demolished": element.get("phase_demolished", "none"),
        "design_option": element.get("design_option"),
        "family": element.get("family"),
    }


def convert_coordinates(
    project: dict,
    points: list[list[float]],
    from_frame: str,
    to_frame: str,
) -> dict:
    """Convert points between local model millimetres ('local') and EPSG:25832 map metres
    with DVR90 elevation ('map') using project.site."""
    from tetragon.coordinates import map_to_model, model_to_map
    from tetragon.models import Site

    if from_frame not in FRAMES or to_frame not in FRAMES:
        raise ValueError(f"Frames must be one of {', '.join(FRAMES)}")
    if not points or len(points) > 10000:
        raise ValueError("Supply between 1 and 10,000 points")

    site = Site.model_validate(project.get("site") or {})
    if site.origin_easting_m is None or site.origin_northing_m is None:
        raise ValueError("Site origin has not been georeferenced")

    converted: list[list[float]] = []
    for pt in points:
        if len(pt) not in (2, 3) or not all(math.isfinite(float(v)) for v in pt):
            raise ValueError("Each point must have 2 or 3 finite coordinates")
        has_z = len(pt) == 3
        coords = (float(pt[0]), float(pt[1]), float(pt[2]) if has_z else 0.0)
        if from_frame == to_frame:
            out = list(coords[: 3 if has_z else 2])
        elif from_frame == "local":
            mapped = model_to_map(site, coords)
            out = mapped if has_z else mapped[:2]
        else:
            z_in = float(pt[2]) if has_z else site.origin_elevation_m
            local = map_to_model(site, (coords[0], coords[1], z_in))
            out = local if has_z else local[:2]
        converted.append(out)

    return {
        "project_id": project["id"],
        "from_frame": from_frame,
        "to_frame": to_frame,
        "crs": site.crs,
        "vertical_datum": site.vertical_datum,
        "origin": {
            "easting_m": site.origin_easting_m,
            "northing_m": site.origin_northing_m,
            "elevation_m": site.origin_elevation_m,
            "north_angle_deg": site.north_angle_deg,
        },
        "points": converted,
    }
