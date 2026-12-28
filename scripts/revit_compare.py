"""Hold what a Revit reader recovers to Revit's own IFC export of the same save (docs/revit-support.md).

    uv run --with ifcopenshell==0.9.0.post1 python scripts/revit_compare.py export.ifc \
        --probe probe.json --dll walls.json wall_types.json levels.json

The export is made by Revit, so it is independent of the readers. Two readers that agree with
each other prove nothing. Elements pair by ElementId alone (the IFC's Tag), never by name or
position.
"""

import argparse
import json
import math
from collections import Counter, defaultdict

FOOT = 304.8
TOLERANCE_MM = 1.0
_BASE64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"


def global_id(unique_id):
    """The IFC GlobalId Revit derives from an element's UniqueId: its episode GUID with the last
    eight digits XORed with the ElementId."""
    episode, element = unique_id[:36], unique_id[37:]
    digits = episode.replace("-", "")
    number = int(digits[:24] + f"{int(digits[24:], 16) ^ int(element, 16):08x}", 16)
    text = ""
    for _ in range(22):
        number, at = divmod(number, 64)
        text = _BASE64[at] + text
    return text


def along(point, start, end):
    """A plan point's distance along a line and to its left, in the line's unit."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    x, y = point[0] - start[0], point[1] - start[1]
    return (x * dx + y * dy) / length, (y * dx - x * dy) / length


def area(points):
    return abs(
        sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1], strict=True))
        / 2
    )


def turned(point, origin, angle):
    c, s = math.cos(angle or 0), math.sin(angle or 0)
    return origin[0] + c * point[0] - s * point[1], origin[1] + s * point[0] + c * point[1]


def box(points):
    """The least and greatest x, y and z of points."""
    return [(min(v), max(v)) for v in zip(*points, strict=True)]


# --- Revit's export -----------------------------------------------------------------------------
def truth(path):
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element as element_util
    import ifcopenshell.util.placement as placement
    import ifcopenshell.util.unit as units

    model = ifcopenshell.open(path)
    scale = units.calculate_unit_scale(model) * 1000
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("disable-opening-subtractions", True)
    cut = ifcopenshell.geom.settings()

    def vertices(product):
        flat = ifcopenshell.geom.create_shape(settings, product).geometry.verts
        return [
            tuple(v * 1000 for v in flat[i : i + 3]) for i in range(0, len(flat), 3)
        ]  # metres from the kernel

    out = {"walls": {}, "fills": {}, "slabs": {}, "voids": Counter()}
    for wall in model.by_type("IfcWall"):
        matrix = placement.get_local_placement(wall.ObjectPlacement)
        axis = next(
            r for r in wall.Representation.Representations if r.RepresentationIdentifier == "Axis"
        )
        curve = axis.Items[0]
        points = [(*p, 0)[:3] for p in curve.Points.CoordList]
        line = [tuple((matrix @ (*p, 1))[:2] * scale) for p in points]
        row = {
            "global_id": wall.GlobalId,
            "storey_mm": element_util.get_container(wall).Elevation * scale,
            "straight": len(line) == 2 and not curve.Segments,
            "line": line,
        }
        if row["straight"]:
            corners = vertices(wall)
            spread = [along(p, *line) for p in corners]
            (a, b), (right, left) = box(spread)
            row |= {
                "body": (a, b),
                "width_mm": left - right,
                "centre_mm": (left + right) / 2,
                "bottom_mm": min(p[2] for p in corners),
                "top_mm": max(p[2] for p in corners),
                "net_mm3": volume(ifcopenshell.geom.create_shape(cut, wall).geometry) * 1e9,
            }
        out["walls"][wall.Tag] = row
    for slab in model.by_type("IfcSlab"):
        corners = vertices(slab)
        shape = ifcopenshell.geom.create_shape(settings, slab).geometry
        top = max(p[2] for p in corners)
        out["slabs"][slab.Tag] = {
            "global_id": slab.GlobalId,
            "storey_mm": element_util.get_container(slab).Elevation * scale,
            "top_mm": top,
            # One solid per layer where a floor has several, so not one solid's depth.
            "thickness_mm": top - min(p[2] for p in corners),
            "area_mm2": _top_area(corners, shape.faces, top),
        }
    for opening in model.by_type("IfcOpeningElement"):
        host = opening.VoidsElements[0].RelatingBuildingElement
        fills = [r.RelatedBuildingElement for r in opening.HasFillings]
        if not fills:
            out["voids"][host.Tag] += 1
            continue
        corners = vertices(opening)
        for fill in fills:
            out["fills"].setdefault(fill.Tag, []).append(
                {
                    "class": fill.is_a(),
                    "global_id": fill.GlobalId,
                    "storey_mm": element_util.get_container(fill).Elevation * scale,
                    "host": host.Tag,
                    "corners": corners,
                    "width_mm": (fill.OverallWidth or 0) * scale,
                    "height_mm": (fill.OverallHeight or 0) * scale,
                }
            )
    return out


def volume(mesh):
    """A closed mesh's volume, from its triangles' signed tetrahedra."""
    verts, faces, total = mesh.verts, mesh.faces, 0.0
    for i in range(0, len(faces), 3):
        a, b, c = (verts[3 * k : 3 * k + 3] for k in faces[i : i + 3])
        total += (
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
        )
    return abs(total) / 6


def _top_area(corners, faces, top):
    total = 0
    for i in range(0, len(faces), 3):
        triangle = [corners[k] for k in faces[i : i + 3]]
        if all(abs(p[2] - top) < 0.01 for p in triangle):
            total += area([p[:2] for p in triangle])
    return total


# --- rvt-rs -------------------------------------------------------------------------------------
def rvt_rs(probe):
    """The probe's export model, each element joined to its saved record by ElementId."""
    saved = {str(e["id"]): e for e in probe["saved"] or []}
    # A wall whose profile was edited owns the sketch of it.
    sketched = {str(e.get("owner_id")) for e in saved.values() if e["class_name"] == "VarSketch"}
    out = {"walls": {}, "fills": {}, "slabs": {}, "voids": Counter(), "unjoined": 0}
    for element in probe["elements"]:
        tag, record = element["tag"], saved.get(element["tag"])
        kind = element["ifc_type"].upper()
        if kind not in {"IFCWALL", "IFCDOOR", "IFCWINDOW", "IFCSLAB"}:
            continue
        if record is None:
            out["unjoined"] += 1
            continue
        origin = [v * FOOT for v in element["location_ft"] or (math.nan,) * 3]
        angle, solid = element["rotation_rad"], element["extrusion"]
        row = {
            "saved_class": record["class_name"],
            "global_id": global_id(record["unique_id"]),
            "reader_global_id": element["global_id"],
            "storey_mm": element["storey"]["elevation_ft"] * FOOT if element["storey"] else None,
        }
        if kind == "IFCWALL":
            row["plain"] = bool(solid and not element["solid"]) and _is_box(solid)
            row["sketched"] = tag in sketched
            sides = wall_sides(solid, angle, element["layers"]) if solid else None
            if sides:
                (ux, uy), (first, last), width = sides
                row |= {
                    "line": [
                        (origin[0] + ux * at * FOOT, origin[1] + uy * at * FOOT)
                        for at in (first, last)
                    ],
                    "width_mm": width * FOOT,
                    "bottom_mm": origin[2],
                    "top_mm": origin[2] + solid["height_feet"] * FOOT,
                    "layers_mm": sum(
                        b["width_feet"] for b in (element["layers"] or {}).get("layers", [])
                    )
                    * FOOT,
                }
            out["walls"][tag] = row
        elif kind == "IFCSLAB":
            if solid:
                outer, holes = _outline(solid)
                row |= {
                    "thickness_mm": solid["height_feet"] * FOOT,
                    "top_mm": origin[2] + solid["height_feet"] * FOOT,
                    "area_mm2": (area(outer) - sum(map(area, holes))) * FOOT**2,
                }
            out["slabs"][tag] = row
        else:
            row["host"] = element["host_tag"]
            cut = element["opening_cut"]
            if cut and cut["z_range_feet"]:
                cx, cy = (v * FOOT for v in cut["centre_feet"])
                hx, hy = cut["x_dim_feet"] * FOOT / 2, cut["y_dim_feet"] * FOOT / 2
                plan = [
                    turned((cx + x, cy + y), origin, angle) for x in (-hx, hx) for y in (-hy, hy)
                ]
                row["corners"] = [
                    (*p, origin[2] + z * FOOT) for p in plan for z in cut["z_range_feet"]
                ]
            if element["size"]:
                row["width_mm"] = element["size"]["width_feet"] * FOOT
                row["height_mm"] = element["size"]["height_feet"] * FOOT
            out["fills"][tag] = row
    for void in probe["voids"]:
        out["voids"][void["host_tag"]] += 1
    return out


def _outline(solid):
    """An extrusion's outer outline and its holes, in feet in its own axes."""
    profile = solid["profile_override"] or {}
    if "ArbitraryWithVoids" in profile:
        return profile["ArbitraryWithVoids"]["points"], profile["ArbitraryWithVoids"]["voids"]
    if "ArbitraryClosed" in profile:
        return profile["ArbitraryClosed"]["points"], []
    if profile:
        raise ValueError(f"Profile not handled: {sorted(profile)}")
    x, y = solid["width_feet"] / 2, solid["depth_feet"] / 2
    return [[-x, -y], [x, -y], [x, y], [-x, y]], []


def _is_box(solid):
    outer, holes = _outline(solid)
    (x0, x1), (y0, y1) = box(outer)
    return not holes and math.isclose(area(outer), (x1 - x0) * (y1 - y0), rel_tol=1e-9)


def wall_sides(solid, angle, layers):
    """A wall's direction, its ends along it and its width, in feet, or None where nothing says
    which side of the box is which.

    rvt-rs doesn't promise it: a wall along Y without a turn has its thickness in width_feet.
    Its layers' exterior normal points across it."""
    if not layers or layers["stacked"]:
        return None
    xs, ys = box(_outline(solid)[0])
    nx, ny = layers["exterior_normal"]
    x, y = turned((1, 0), (0, 0), angle)
    across_x = abs(nx * x + ny * y)
    if across_x < 1e-6:
        return (x, y), xs, ys[1] - ys[0]
    if across_x > 1 - 1e-6:
        return (-y, x), ys, xs[1] - xs[0]
    return None


# --- revit-dll ----------------------------------------------------------------------------------
def revit_dll(walls, types, levels):
    """Its location lines, which end where the wall is drawn from, not where joins trim it."""
    elevation = {v["id"]: v["elevation"] for c in levels["chains"] for v in c["levels"]}
    width = {t["id"]: t["width"] for t in types["wall_types"]}
    out = {}
    # A wall can be in several chains. Copies that differ are ambiguous, and not guessed at.
    copies = defaultdict(list)
    for chain in walls["chains"]:
        for wall in chain["walls"]:
            copies[wall["id"]].append(wall)
    for wall in (same[0] for same in copies.values() if all(w == same[0] for w in same)):
        bottom = elevation.get(wall["base_level"], math.nan) + wall["base_offset"]
        top = elevation.get(wall["top_level"])
        # No height and no known top level: unread, which compares as a miss.
        unconnected = math.nan if wall["height"] is None else wall["height"]
        height = unconnected if top is None else top + wall["top_offset"] - bottom
        out[str(wall["id"])] = {
            "line": [tuple(v * FOOT for v in wall[p][:2]) for p in ("p0", "p1")],
            "curved": bool(wall.get("curve")),
            "bottom_mm": bottom * FOOT,
            "top_mm": (bottom + height) * FOOT,
            "width_mm": width.get(wall["type"], math.nan) * FOOT,
        }
    return out


# --- the comparison -----------------------------------------------------------------------------
class Table:
    """For each field, whether each element matches and how far off it is where that is a number."""

    def __init__(self):
        self.rows = defaultdict(list)
        self.units = {}

    def number(self, field, tag, got, want, tolerance=TOLERANCE_MM, unit="mm"):
        off = None if got is None or math.isnan(got) else float(abs(got - want))
        self.units[field] = unit
        self.rows[field].append((off is not None and off <= tolerance, off, tag))

    def same(self, field, tag, got, want):
        self.rows[field].append((got == want, None, tag))

    def report(self):
        for field, rows in self.rows.items():
            misses = [(off, tag) for ok, off, tag in rows if not ok]
            matched, missed = (
                max((off for ok, off, _ in rows if ok is kept and off is not None), default=None)
                for kept in (True, False)
            )
            yield {
                "field": field,
                "unit": self.units.get(field),
                "compared": len(rows),
                "match": len(rows) - len(misses),
                "largest_match": matched,
                "largest_miss": missed,
                "misses": [t for _, t in sorted(misses, key=lambda m: -(m[0] or 0))[:5]],
            }


def _net_mm3(wall, line, fills):
    """The wall's box less its doors' and windows' openings."""
    low, high = sorted(along(p, *line)[0] for p in wall["line"])
    face = (high - low) * (wall["top_mm"] - wall["bottom_mm"])
    for fill in fills:
        (a, b), _, (bottom, top) = box([(*along(p, *line), p[2]) for p in fill["corners"]])
        face -= max(0, min(b, high) - max(a, low)) * max(
            0, min(top, wall["top_mm"]) - max(bottom, wall["bottom_mm"])
        )
    return face * wall["width_mm"]


def compare(want, got, dll=None):
    table, coverage = Table(), {}
    for name in ("walls", "fills", "slabs"):
        coverage[name] = {
            "revit": len(want[name]),
            "reader": len(got[name]),
            "missing": sorted(set(want[name]) - set(got[name]))[:10],
            "extra": sorted(set(got[name]) - set(want[name]))[:10],
        }
    for tag, w in want["walls"].items():
        g = got["walls"].get(tag)
        if g is None:
            continue
        _identity(table, "wall", tag, w, g)
        table.same(
            "wall: straight in Revit, a box in the reader", tag, g["plain"] and w["straight"], True
        )
        if not w["straight"]:
            continue
        table.same("wall: direction known", tag, "line" in g, True)
        if "line" not in g:
            continue
        ends = [along(p, *w["line"]) for p in g["line"]]
        low, high = sorted(e[0] for e in ends)
        table.number("wall: body start along Revit's line", tag, low, w["body"][0])
        table.number("wall: body end along Revit's line", tag, high, w["body"][1])
        table.number("wall: body centre across Revit's line", tag, ends[0][1], w["centre_mm"])
        table.number("wall: width", tag, g["width_mm"], w["width_mm"])
        table.number("wall: bottom", tag, g["bottom_mm"], w["bottom_mm"])
        table.number("wall: top", tag, g["top_mm"], w["top_mm"])
        table.number("wall: layers add up to its width", tag, g["layers_mm"], g["width_mm"], 0.01)
        fills = [f for f in got["fills"].values() if f["host"] == tag and "corners" in f]
        table.number(
            f"wall{' with an edited profile' if g['sketched'] else ''}: net volume, 0.5 %",
            tag,
            _net_mm3(g, w["line"], fills) / 1e9,
            w["net_mm3"] / 1e9,
            w["net_mm3"] / 1e9 * 0.005,
            "m³",
        )
    for tag, openings in want["fills"].items():
        g = got["fills"].get(tag)
        if g is None:
            continue
        w, kind = openings[0], openings[0]["class"][3:].lower()
        _identity(table, kind, tag, w, g)
        table.same(f"{kind}: host wall", tag, g["host"], w["host"])
        table.number(f"{kind}: width", tag, g.get("width_mm"), w["width_mm"])
        table.number(f"{kind}: height", tag, g.get("height_mm"), w["height_mm"])
        host = want["walls"].get(w["host"])
        if host is None or not host["straight"]:
            table.same(f"{kind}: host is a straight wall", tag, False, True)
            continue
        table.same(f"{kind}: host is a straight wall", tag, True, True)
        if "corners" not in g:
            table.same(f"{kind}: opening read", tag, False, True)
            continue
        table.same(f"{kind}: opening read", tag, True, True)
        cuts = [
            box([(*along(p, *host["line"]), p[2]) for p in c]) for c in (g["corners"], w["corners"])
        ]
        for name, axis, end in (
            ("first jamb along Revit's line", 0, 0),
            ("second jamb along Revit's line", 0, 1),
            ("bottom", 2, 0),
            ("top", 2, 1),
        ):
            table.number(f"{kind}: opening's {name}", tag, cuts[0][axis][end], cuts[1][axis][end])
        table.number(
            f"{kind}: opening's top, from its bottom and the {kind}'s height",
            tag,
            cuts[0][2][0] + g.get("height_mm", math.nan),
            cuts[1][2][1],
        )
    for tag, w in want["slabs"].items():
        g = got["slabs"].get(tag)
        if g is None:
            continue
        _identity(table, "slab", tag, w, g)
        table.number("slab: top", tag, g.get("top_mm"), w["top_mm"])
        table.number("slab: thickness", tag, g.get("thickness_mm"), w["thickness_mm"])
        table.number(
            "slab: outline area less its holes, 0.1 %",
            tag,
            g.get("area_mm2", math.nan) / 1e6,
            w["area_mm2"] / 1e6,
            w["area_mm2"] / 1e9,
            "m²",
        )
    for tag in sorted(set(want["voids"]) | set(got["voids"])):
        kind = "wall" if tag in want["walls"] else "slab" if tag in want["slabs"] else "other"
        table.same(
            f"{kind}: number of unfilled openings", tag, got["voids"][tag], want["voids"][tag]
        )
    for tag, g in (dll or {}).items():
        w = want["walls"].get(tag)
        if w is None or not w["straight"]:
            continue
        for name, at in (("start", 0), ("end", 1)):
            table.number(
                f"revit-dll wall: location line's {name}",
                tag,
                math.dist(g["line"][at], w["line"][at]),
                0,
            )
        for name in ("bottom", "top", "width"):
            table.number(f"revit-dll wall: {name}", tag, g[f"{name}_mm"], w[f"{name}_mm"])
    return {"coverage": coverage, "unjoined": got["unjoined"], "fields": list(table.report())}


def _identity(table, kind, tag, w, g):
    table.same(
        f"{kind}: GlobalId made from the saved UniqueId", tag, g["global_id"], w["global_id"]
    )
    table.same(f"{kind}: reader's own GlobalId", tag, g["reader_global_id"], w["global_id"])
    table.number(f"{kind}: storey", tag, g["storey_mm"], w["storey_mm"])


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("ifc")
    p.add_argument("--probe", required=True, help="native/revit-probe's output")
    p.add_argument(
        "--dll",
        nargs=3,
        metavar=("WALLS", "TYPES", "LEVELS"),
        help="revit-dll's rvt walls, wall_types, levels",
    )
    p.add_argument("--json", action="store_true")
    args = p.parse_args()

    def load(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    dll = revit_dll(*map(load, args.dll)) if args.dll else None
    result = compare(truth(args.ifc), rvt_rs(load(args.probe)), dll)
    if args.json:
        print(json.dumps(result, indent=1))
        return
    for name, c in result["coverage"].items():
        print(
            f"{name}: {c['revit']} in Revit's export, {c['reader']} read, missing {c['missing']}, extra {c['extra']}"
        )
    print(f"without a saved record: {result['unjoined']}\n")
    print("| Field | Compared | Match | Largest difference in a match | Largest miss | Misses |")
    print("|---|---:|---:|---:|---:|---|")
    for r in result["fields"]:
        within, miss = (
            "" if r[k] is None else f"{r[k]:.3f} {r['unit']}"
            for k in ("largest_match", "largest_miss")
        )
        print(
            f"| {r['field']} | {r['compared']} | {r['match']} | {within} | {miss} | {', '.join(r['misses'])} |"
        )


if __name__ == "__main__":
    main()
