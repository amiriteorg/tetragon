"""Building heights from Danmarks Højdemodel (DHM): ground level, eave, ridge and roof pitch.

The DHM has two 0.4 m grids in DVR90 metres, measured by airborne laser scanning: the terrain
model (bare earth, interpolated under buildings) and the surface model (roofs, trees, chimneys).
GeoDanmark stores one roof height per outline vertex, which is often a chimney, a parapet or a
ridge seen from the side. The surface model measures the whole roof. Everything here is an
estimate for modelling from public data, not a survey.
"""

from __future__ import annotations

import io
import math
import statistics
from array import array
from dataclasses import dataclass

# DVR90 metres. Denmark's terrain lies between about -7 and 171 m; anything outside this band
# is a no-data marker (the DHM uses large negative values) or a sensor fault.
VALID_RANGE_M = (-50.0, 500.0)
METHOD = (
    "Cells are the DHM's 0.4 m surface and terrain grids inside the GeoDanmark outline (roof "
    "edge). Ground: median terrain inside the outline and within 3 m outside it. Roof cells: "
    "surface at least min_roof_m above terrain and at least inset_m in from the outline. Ridge: "
    "95th percentile of roof cells (chimneys are a small share); roof top: their maximum. Pitch "
    "and eave: a line fitted to the lower envelope (20th percentile) of roof height against the "
    "distance from the outline, over the part that rises; the eave is that line at the outline. "
    "A gable end or a dormer sits above the envelope and does not pull the fit."
)


@dataclass(frozen=True)
class HeightGrid:
    """A north-up grid in EPSG:25832. Row 0 is the north edge; values are DVR90 metres or None."""

    west: float
    north: float
    resolution_m: float
    width: int
    height: int
    values: tuple[float | None, ...]

    @classmethod
    def from_geotiff(cls, data: bytes, west: float, north: float, resolution_m: float):
        """Read a single-band float32 GeoTIFF as the WCS returns it for a snapped bbox."""
        if not data.startswith((b"II*\x00", b"MM\x00*")):
            raise ValueError("Expected a GeoTIFF height grid")
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            if image.mode != "F":
                raise ValueError(f"Expected a float32 height grid, not mode {image.mode}")
            width, height = image.size
            raw = array("f", image.tobytes())
        low, high = VALID_RANGE_M
        values = tuple(float(v) if math.isfinite(v) and low <= v <= high else None for v in raw)
        return cls(west, north, resolution_m, width, height, values)

    def centre(self, col: int, row: int) -> tuple[float, float]:
        return (
            self.west + (col + 0.5) * self.resolution_m,
            self.north - (row + 0.5) * self.resolution_m,
        )

    def at(self, easting: float, northing: float) -> float | None:
        """The value of the cell containing the point, or None outside the grid or on no data."""
        col = math.floor((easting - self.west) / self.resolution_m)
        row = math.floor((self.north - northing) / self.resolution_m)
        if 0 <= col < self.width and 0 <= row < self.height:
            return self.values[row * self.width + col]
        return None

    def cells(self):
        """Yield (easting, northing, value) for every cell with data."""
        for row in range(self.height):
            for col in range(self.width):
                value = self.values[row * self.width + col]
                if value is not None:
                    yield (*self.centre(col, row), value)


def snapped_bbox(bbox, resolution_m: float) -> tuple[float, float, float, float]:
    """Grow a bbox outward to whole cells, so the WCS returns the DHM's own cells unresampled."""
    e0, n0, e1, n1 = bbox
    r = resolution_m
    return (
        round(math.floor(e0 / r + 1e-9) * r, 3),
        round(math.floor(n0 / r + 1e-9) * r, 3),
        round(math.ceil(e1 / r - 1e-9) * r, 3),
        round(math.ceil(n1 / r - 1e-9) * r, 3),
    )


def open_ring(ring) -> list[tuple[float, float]]:
    """[easting, northing] pairs without a repeated closing point (extra ordinates dropped)."""
    points = [(float(x), float(y)) for x, y, *_ in ring]
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return points


def _inside(x, y, ring) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _edges(ring):
    return list(zip(ring, ring[1:] + ring[:1], strict=True))


def _edge_distance(x, y, ring, edges=None) -> float:
    best = math.inf
    for (x1, y1), (x2, y2) in edges if edges is not None else _edges(ring):
        dx, dy = x2 - x1, y2 - y1
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length2))
        best = min(best, math.hypot(x - x1 - t * dx, y - y1 - t * dy))
    return best


def party_edges(ring, neighbours, tolerance_m: float = 0.6) -> list[int]:
    """Indices of the outline's edges that run along a neighbouring outline: shared walls.

    Edge i runs from point i to point i + 1 of the ring without its closing point.

    An edge counts when its quarter, middle and three-quarter points all lie within
    tolerance_m of one neighbour's boundary. GeoDanmark draws terraced buildings as separate
    outlines that meet on the party wall, so those edges are walls, not eaves.
    """
    ring = open_ring(ring)
    others = [open_ring(other) for other in neighbours]
    shared = []
    for index, ((x1, y1), (x2, y2)) in enumerate(_edges(ring)):
        if math.hypot(x2 - x1, y2 - y1) < 0.5:
            continue
        points = [(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t) for t in (0.25, 0.5, 0.75)]
        if any(
            all(_edge_distance(x, y, other) <= tolerance_m for x, y in points) for other in others
        ):
            shared.append(index)
    return shared


def _percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    position = fraction * (len(ordered) - 1)
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _fit_line(points):
    """Least-squares z = a + b·d; returns (a, b, rms) or None for fewer than three points."""
    if len(points) < 3:
        return None
    n = len(points)
    md = sum(d for d, _ in points) / n
    mz = sum(z for _, z in points) / n
    sdd = sum((d - md) ** 2 for d, _ in points)
    if sdd == 0:
        return None
    b = sum((d - md) * (z - mz) for d, z in points) / sdd
    a = mz - b * md
    rms = math.sqrt(sum((z - a - b * d) ** 2 for d, z in points) / n)
    return a, b, rms


def short_axis(ring):
    """Unit direction across the outline's narrowest width (rotating calipers over its edges)."""
    best = None
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        length = math.hypot(x2 - x1, y2 - y1)
        if length == 0:
            continue
        nx, ny = -(y2 - y1) / length, (x2 - x1) / length
        spread = [x * nx + y * ny for x, y in ring]
        width = max(spread) - min(spread)
        if best is None or width < best[0]:
            best = (width, (nx, ny))
    if best is None:
        raise ValueError("Outline has no edges")
    return best[1], best[0]


def min_area_rectangle(ring) -> dict:
    """The smallest rectangle round an outline, its long side first.

    corner: the rectangle's corner where both axes start; axis: unit vector along the length;
    the width runs 90° anticlockwise from it. fill: the outline's area over the rectangle's.
    """
    points = open_ring(ring)
    if len(points) < 3:
        raise ValueError("An outline needs at least three points")
    best = None
    for (x1, y1), (x2, y2) in _edges(points):
        length = math.hypot(x2 - x1, y2 - y1)
        if length == 0:
            continue
        u = ((x2 - x1) / length, (y2 - y1) / length)
        for axis in (u, (-u[1], u[0])):
            v = (-axis[1], axis[0])
            us = [x * axis[0] + y * axis[1] for x, y in points]
            vs = [x * v[0] + y * v[1] for x, y in points]
            span_u, span_v = max(us) - min(us), max(vs) - min(vs)
            if span_u + 1e-9 < span_v:
                continue
            area = span_u * span_v
            if best is None or area < best[0] - 1e-9:
                best = (area, axis, min(us), span_u, min(vs), span_v)
    area, (ux, uy), u0, length, v0, width = best
    shoelace = (
        abs(sum(points[i - 1][0] * p[1] - p[0] * points[i - 1][1] for i, p in enumerate(points)))
        / 2
    )
    return {
        "corner": (u0 * ux - v0 * uy, u0 * uy + v0 * ux),
        "axis": (ux, uy),
        "length_m": length,
        "width_m": width,
        "angle_deg": math.degrees(math.atan2(uy, ux)),
        "fill": shoelace / area if area else 0.0,
    }


def _roof_suggestion(ring, result, surface, shared, inset_m):
    """Rectangular roof wings over the outline matching the measurement, or (None, reason).

    The outline is split into wings (tetragon.roof_wings). A wing's free end closes as a gable
    where it lies on a party wall or where the surface just inside it stands high (a gable
    end); else it is hipped.
    """
    from tetragon.roof_wings import wings

    eave, ridge, pitch = result["eave_z"], result["ridge_z"], result["pitch_deg"]
    if result["roof_form"] == "flat":
        pitch = 0.0
    elif result["roof_form"] != "pitched" or eave is None or (result["fit_rms_m"] or 0) > 0.5:
        return None, "The roof does not rise evenly (mansard, stepped or mixed): read the profile"
    points = open_ring(ring)
    party = [_edges(points)[i] for i in shared]
    rise = max((ridge or eave) - eave, 0.1)
    cells = [(x, y, z) for x, y, z in surface.cells() if _inside(x, y, points)]

    def gable_end(p, q):
        length = math.hypot(q[0] - p[0], q[1] - p[1])
        marks = [(p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t) for t in (0.25, 0.5, 0.75)]
        if any(all(_edge_distance(x, y, None, [e]) <= 0.8 for x, y in marks) for e in party):
            return True
        if length < 3.0:
            return False
        band = []
        for x, y, z in cells:
            along = ((x - p[0]) * (q[0] - p[0]) + (y - p[1]) * (q[1] - p[1])) / length
            if 0.2 * length <= along <= 0.8 * length:
                d = _edge_distance(x, y, None, [(p, q)])
                if inset_m <= d <= inset_m + 1.0:
                    band.append(z)
        return len(band) >= 4 and (statistics.median(band) - eave) / rise >= 0.5

    # One roof over the whole outline from its straight skeleton: party walls and high ends
    # are gables (they stand still), every other edge an eave rising at the pitch.
    from tetragon.roof_skeleton import _area as signed_area
    from tetragon.roof_skeleton import skeleton

    oriented = points if signed_area(points) > 0 else points[::-1]
    edges = _edges(oriented)
    shared_here = set(party_edges(oriented, [[a, b] for a, b in party])) if party else set()
    gables = [i for i, (a, b) in enumerate(edges) if i in shared_here or gable_end(a, b)]
    tan = math.tan(math.radians(pitch))
    facets = (
        {}
        if pitch == 0
        else skeleton(oriented, [0 if i in gables else 1 for i in range(len(edges))])
    )
    if facets is not None:
        top = eave + max((t for f in facets.values() for _, _, t in f), default=0.0) * tan
        suggestion = {
            "roof_type": "outline",
            "pitch_deg": pitch,
            "eave_z": eave,
            "gable_segments": [
                [[round(v, 3) for v in edges[i][0]], [round(v, 3) for v in edges[i][1]]]
                for i in gables
            ],
            "top_bound_z": round(max(top, ridge or eave), 2),
        }
        note = None
        if pitch > 0 and top - (ridge or eave) > 1.0:
            note = (
                f"A roof at {pitch}° over the outline would top out about "
                f"{top - ridge:.1f} m over the measured ridge: the real roof is cut flat or set "
                "back near the top"
            )
        return suggestion, note
    rect = min_area_rectangle(points)
    parts, reason = wings(points, axis=rect["axis"], gable_end=gable_end)
    if parts is None:
        return None, reason
    top = eave + max(w["width_m"] for w in parts) / 2 * tan
    suggestion = {
        "roof_type": "wings",
        "pitch_deg": pitch,
        "eave_z": eave,
        "wings": [
            {
                "corner": [round(v, 3) for v in w["corner"]],
                "angle_deg": round(math.degrees(math.atan2(w["axis"][1], w["axis"][0])), 3),
                "length_m": round(w["length_m"], 3),
                "width_m": round(w["width_m"], 3),
                "roof_type": "flat" if pitch == 0 else w["roof_type"],
                "parent": w["parent"],
                "trim": w["trim"],
                "own": [[round(v, 3) for v in corner] for corner in w["own"]],
            }
            for w in parts
        ],
        # No point of the wings' roofs stands higher than this.
        "top_bound_z": round(max(top, ridge or eave), 2),
    }
    note = None
    if pitch > 0 and top - (ridge or eave) > 1.0:
        note = (
            f"Roofs at {pitch}° over these wings would top out about {top - ridge:.1f} m over the "
            "measured ridge: the real roof is cut flat or set back near the top"
        )
    return suggestion, note


def profile(grid: HeightGrid, start, end, step_m: float | None = None):
    """Samples [distance_m, z] along a line; z is None where the grid has no data."""
    step = step_m or grid.resolution_m
    length = math.hypot(end[0] - start[0], end[1] - start[1])
    count = max(1, round(length / step))
    out = []
    for i in range(count + 1):
        t = i / count
        x = start[0] + (end[0] - start[0]) * t
        y = start[1] + (end[1] - start[1]) * t
        z = grid.at(x, y)
        out.append([round(t * length, 2), None if z is None else round(z, 2)])
    return out


def building_heights(
    ring,
    surface: HeightGrid,
    terrain: HeightGrid,
    *,
    neighbours=(),
    inset_m: float = 0.6,
    min_roof_m: float = 2.0,
) -> dict:
    """Ground, eave, ridge and pitch of one building from the DHM grids.

    ring: the GeoDanmark outline (roof edge) as EPSG:25832 [easting, northing] pairs.
    neighbours: the outlines around it. Edges shared with them are party walls, and the roof's
    rise is measured from the free edges (the eaves) only.
    """
    ring = open_ring(ring)
    if len(ring) < 3:
        raise ValueError("A building outline needs at least three points")
    shared = party_edges(ring, neighbours)
    free = [edge for i, edge in enumerate(_edges(ring)) if i not in shared] or _edges(ring)
    ground_cells, roof, inside_cells = [], [], 0
    for x, y, zs in surface.cells():
        zt = terrain.at(x, y)
        inside = _inside(x, y, ring)
        d = _edge_distance(x, y, ring, free)
        if zt is not None and (inside or d <= 3.0):
            ground_cells.append(zt)
        if not inside or d < inset_m:
            continue
        inside_cells += 1
        if zt is not None and zs - zt >= min_roof_m:
            roof.append((d, zs))
    if not ground_cells:
        raise ValueError("The terrain grid has no data around the outline")
    ground = statistics.median(ground_cells)
    result = {
        "ground_z": round(ground, 2),
        "ground_range_z": [round(min(ground_cells), 2), round(max(ground_cells), 2)],
        "party_edges": shared,
        "roof_suggestion": None,
        "roof_cells": len(roof),
        "roof_share": round(len(roof) / inside_cells, 3) if inside_cells else 0.0,
        "eave_z": None,
        "ridge_z": None,
        "roof_top_z": None,
        "pitch_deg": None,
        "fit_rms_m": None,
        "roof_form": "unknown",
        "warnings": [],
        "method": METHOD,
        "inset_m": inset_m,
        "min_roof_m": min_roof_m,
    }
    if len(roof) < 20:
        result["warnings"].append(
            "Fewer than 20 roof cells: the outline may be wrong, or the building low or new."
        )
        return _heights_above(result, ground)
    heights = [z for _, z in roof]
    ridge = _percentile(heights, 0.95)
    result["ridge_z"] = round(ridge, 2)
    result["roof_top_z"] = round(max(heights), 2)
    step = surface.resolution_m
    bins: dict[int, list[float]] = {}
    for d, z in roof:
        bins.setdefault(math.floor((d - inset_m) / step), []).append(z)
    envelope = sorted(
        (inset_m + (k + 0.5) * step, _percentile(zs, 0.2)) for k, zs in bins.items() if len(zs) >= 4
    )
    edge = _percentile([z for d, z in roof if d < inset_m + 1.0], 0.25)
    rising = []
    for d, z in envelope:
        if z >= ridge - 0.3:
            break
        rising.append((d, z))
    fit = _fit_line(rising)
    if edge is not None and ridge - edge < 0.6:
        result.update(roof_form="flat", pitch_deg=0.0, eave_z=round(edge, 2))
    elif fit and fit[1] > 0.05:
        a, b, rms = fit
        result.update(
            roof_form="pitched",
            pitch_deg=round(math.degrees(math.atan(b)), 1),
            eave_z=round(a, 2),
            fit_rms_m=round(rms, 2),
        )
        if rms > 0.5:
            result["warnings"].append(
                "The roof does not rise evenly from its edges (a mansard, a stepped or a mixed "
                "roof): the pitch is an average. Read the profile."
            )
    else:
        result["eave_z"] = None if edge is None else round(edge, 2)
        result["warnings"].append(
            "No even rise from the edges: the eave is the edge band's height and the pitch is "
            "unknown. Read the profile."
        )
    if result["roof_top_z"] - ridge > 1.5:
        result["warnings"].append(
            "Points stand more than 1.5 m above the ridge: chimneys, a tower or trees over the roof."
        )
    result["roof_suggestion"], note = _roof_suggestion(ring, result, surface, shared, inset_m)
    if note:
        result["warnings"].append(note)
    return _heights_above(result, ground)


def _heights_above(result, ground):
    for key in ("eave", "ridge", "roof_top"):
        z = result[key + "_z"]
        result[key + "_height_m"] = None if z is None else round(z - ground, 2)
    return result


def suggested_storey_height_mm(eave_height_m: float | None, storeys: int) -> int | None:
    """Eave height over the storey count, to 10 mm, when it lands in 2.4–4.5 m; else None.

    The eave height includes the plinth and the cornice, so this runs high on raised ground floors.
    """
    if eave_height_m is None or storeys < 1:
        return None
    value = round(eave_height_m * 1000 / storeys, -1)
    return int(value) if 2400 <= value <= 4500 else None
