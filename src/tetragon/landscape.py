"""The site's trees, hedges and lawns on plans, as Vectorworks draws plants on a planting
plan: each tree a lobed canopy in its species' green over a soft shadow cast to the
south-east, a darker inner ring and its trunk; a hedge a rounded band of foliage; a lawn a
pale green field. Standard library only: SVG markup in paper millimetres.
"""

from __future__ import annotations

import math

# Canopy fill, rim and inner ring by species: muted, as presentation plans have them.
SPECIES = {
    "deciduous": ("#9dbb86", "#5f7d4c", "#86a872"),
    "linden": ("#a9c48c", "#68844f", "#90ad75"),
    "elm": ("#8fb07c", "#566f46", "#7a9a68"),
    "plane": ("#a3bf8f", "#62804f", "#8cab78"),
    "birch": ("#c2d6a0", "#7f9a62", "#a9c189"),
    "blossom": ("#e3c3cf", "#a2787f", "#d4a9b6"),
}
SHADOW = "#2c3a2a"


def lobed(cx, cy, r, lobes=14, depth=0.07, steps=6):
    """A canopy's outline: a circle of radius r scalloped into `lobes` lobes, as paper
    points."""
    out = []
    for i in range(lobes * steps):
        t = 2 * math.pi * i / (lobes * steps)
        bump = abs(math.sin(math.pi * (i % steps) / steps))  # each lobe a soft arch
        radius = r * (1 - depth + depth * bump)
        out.append((cx + radius * math.cos(t), cy + radius * math.sin(t)))
    return out


def _d(points, closed=True):
    head = " ".join(f"{x:.3f},{y:.3f}" for x, y in points)
    return f"M {head}{' Z' if closed else ''}"


def tree_svg(tree, to_paper, scale):
    """One tree's symbol: shadow, canopy, inner ring, trunk."""
    cx, cy = to_paper(tree["position"])
    r = tree["crown_radius_mm"] / scale
    fill, rim, inner = SPECIES.get(tree.get("species", "deciduous"), SPECIES["deciduous"])
    shift = r * 0.28  # the shadow falls south-east, as a summer noon sun casts it on a plan
    return (
        f'<g class="landscape-tree" data-tree="{tree["id"]}">'
        f'<path class="tree-shadow" d="{_d(lobed(cx + shift, cy + shift, r))}" fill="{SHADOW}" '
        'fill-opacity=".18" stroke="none"/>'
        f'<path class="tree-canopy" d="{_d(lobed(cx, cy, r))}" fill="{fill}" fill-opacity=".92" '
        f'stroke="{rim}" stroke-width=".18"/>'
        f'<path class="tree-ring" d="{_d(lobed(cx, cy, r * 0.62, 9, 0.1))}" fill="none" '
        f'stroke="{inner}" stroke-width=".15"/>'
        f'<circle class="tree-trunk" cx="{cx:.3f}" cy="{cy:.3f}" r="{max(r * 0.06, 0.4):.3f}" '
        f'fill="{rim}"/></g>'
    )


def planting_svg(planting, to_paper, scale):
    """A hedge's rounded band or a lawn's field."""
    points = [to_paper(p) for p in planting["points"]]
    if planting["kind"] == "lawn":
        return (f'<path class="landscape-lawn" d="{_d(points)}" fill="#dfe9cf" stroke="#b8c9a2" '
                'stroke-width=".13"/>')  # fmt: skip
    width = planting["width_mm"] / scale
    return (
        f'<g class="landscape-hedge"><path d="{_d(points, False)}" fill="none" stroke="#6f8f5a" '
        f'stroke-width="{width + 0.4:.3f}" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="{_d(points, False)}" fill="none" stroke="#97b680" stroke-width="{width:.3f}" '
        'stroke-linecap="round" stroke-linejoin="round"/></g>'
    )


def landscape_svg(project, to_paper, scale):
    """The site's lawns, then hedges, then trees (each over what lies under it), as one group
    a plan draws first, under the building."""
    lawns = [p for p in project.get("plantings", []) if p["kind"] == "lawn"]
    hedges = [p for p in project.get("plantings", []) if p["kind"] == "hedge"]
    trees = sorted(project.get("trees", []), key=lambda t: t["crown_radius_mm"])
    if not (lawns or hedges or trees):
        return ""
    body = "".join(planting_svg(p, to_paper, scale) for p in [*lawns, *hedges])
    body += "".join(tree_svg(t, to_paper, scale) for t in trees)
    return f'<g class="landscape">{body}</g>'


# ---------------------------------------------------------------- placing (the workbench's tools)

TREE_HEIGHT_PER_CROWN = 2.7  # a tree's height from its crown radius, as a young street tree


def _next_id(project, kind, taken=()):
    """The next free id of a kind (tree_1, ...): free of the project's planting and `taken`
    (ids placed but not saved yet)."""
    taken = {r["id"] for key in ("trees", "plantings") for r in project.get(key, [])} | set(taken)
    n = 1
    while f"{kind}_{n}" in taken:
        n += 1
    return f"{kind}_{n}"


def placed_tree(project, point, species="deciduous", crown_radius_mm=2600.0, height_mm=None,
                taken=()):  # fmt: skip
    """A tree record clicked at `point` (Vectorworks' Plant tool, Revit's Site Component): the
    next free id (tree_1, ...; not one of `taken`), its height from its crown unless given.
    Validated."""
    from tetragon.models import SiteTree

    if height_mm is None:
        height_mm = round(min(max(crown_radius_mm * TREE_HEIGHT_PER_CROWN, 1500.0), 30000.0))
    record = {"id": _next_id(project, "tree", taken), "position": [float(point[0]), float(point[1])],
              "crown_radius_mm": float(crown_radius_mm), "height_mm": float(height_mm),
              "species": species}  # fmt: skip
    return SiteTree.model_validate(record).model_dump(mode="json")


def placed_planting(project, kind, points, width_mm=700.0, height_mm=1400.0, taken=()):
    """A hedge along `points` or a lawn inside them, sketched (Vectorworks' Landscape Area):
    the next free id (hedge_1, lawn_1, ...; not one of `taken`). Validated: a lawn's outline
    must be a polygon."""
    from tetragon.models import SitePlanting

    record = {"id": _next_id(project, kind, taken), "kind": kind,
              "points": [[float(x), float(y)] for x, y, *_ in points],
              "width_mm": float(width_mm), "height_mm": float(height_mm)}  # fmt: skip
    return SitePlanting.model_validate(record).model_dump(mode="json")


def band(points, half, cap_steps=8):
    """A hedge's outline in plan: its line widened `half` to each side, corners mitred, ends
    rounded, as a closed list of points."""

    def side(pts, d):
        out = []
        for i, (x, y) in enumerate(pts):
            normals = []
            for a, b in ((pts[i - 1], pts[i]) if i else (None, None),
                         (pts[i], pts[i + 1]) if i + 1 < len(pts) else (None, None)):  # fmt: skip
                if a is None:
                    continue
                length = math.dist(a, b) or 1.0
                normals.append((-(b[1] - a[1]) / length, (b[0] - a[0]) / length))
            nx, ny = (sum(n[0] for n in normals), sum(n[1] for n in normals))
            size = math.hypot(nx, ny) or 1.0
            nx, ny = nx / size, ny / size
            # The mitre: as far out as both edges' offset lines meet, held to 3 widths.
            cos = max(abs(nx * normals[0][0] + ny * normals[0][1]), 1 / 3)
            out.append((x + nx * d / cos, y + ny * d / cos))
        return out

    pts = [tuple(p[:2]) for p in points]
    left, right = side(pts, half), side(pts, -half)

    def cap(centre, from_angle):  # a half circle, clockwise from `from_angle`
        return [(centre[0] + half * math.cos(from_angle - math.pi * k / cap_steps),
                 centre[1] + half * math.sin(from_angle - math.pi * k / cap_steps))
                for k in range(1, cap_steps)]  # fmt: skip

    (ax, ay), (bx, by) = pts[-2], pts[-1]
    end = math.atan2(by - ay, bx - ax) + math.pi / 2  # round the end from left to right
    (cx, cy), (dx, dy) = pts[0], pts[1]
    start = math.atan2(dy - cy, dx - cx) - math.pi / 2  # and the start from right to left
    return [*left, *cap(pts[-1], end), *reversed(right), *cap(pts[0], start)]


def plan_lines(project):
    """The site's planting as the live plan draws it, as polylines in plan mm: each lawn's
    outline, each hedge's band, each tree's lobed canopy, inner ring and trunk."""
    lines = []
    for planting in project.get("plantings", []):
        if planting["kind"] == "lawn":
            ring = [tuple(p[:2]) for p in planting["points"]]
            lines.append([*ring, ring[0]])
        else:
            outline = band(planting["points"], planting["width_mm"] / 2)
            lines.append([*outline, outline[0]])
    for tree in project.get("trees", []):
        (x, y), r = tree["position"], tree["crown_radius_mm"]
        for ring in (lobed(x, y, r), lobed(x, y, r * 0.62, 9, 0.1), lobed(x, y, 120, 8, 0, 1)):
            lines.append([*ring, ring[0]])
    return lines


def planting_at(project, point, tolerance=0.0):
    """(collection, id) of the tree, hedge or lawn at a plan point ("trees" or "plantings"; a
    tree and a hedge may share an id), or None: the smallest tree whose crown holds it, else a
    hedge within its width (and `tolerance`), else a lawn round it."""
    from tetragon.geometry2d import inside

    trees = [t for t in project.get("trees", [])
             if math.dist(t["position"], point) <= t["crown_radius_mm"] + tolerance]  # fmt: skip
    if trees:
        return "trees", min(trees, key=lambda t: t["crown_radius_mm"])["id"]
    for planting in project.get("plantings", []):
        if planting["kind"] != "hedge":
            continue
        pts = planting["points"]
        for a, b in zip(pts, pts[1:], strict=False):
            if _to_segment(point, a, b) <= planting["width_mm"] / 2 + tolerance:
                return "plantings", planting["id"]
    for planting in project.get("plantings", []):
        if planting["kind"] == "lawn" and inside(point, [tuple(p) for p in planting["points"]]):
            return "plantings", planting["id"]
    return None


def _to_segment(p, a, b):
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    t = ((px - ax) * dx + (py - ay) * dy) / ((dx * dx + dy * dy) or 1.0)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)
