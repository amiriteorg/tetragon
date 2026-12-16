"""Universal site-reference extractor for photoreal renders across all Tetragon buildings.

Bridges georeferenced Danish API data (Dataforsyningen 12.5 cm orthophoto tiles, GeoDanmark
3D roof-edge building outlines, and Skråfoto crops) into model-coordinate render context:
  - Model-aligned georeferenced orthophoto ground tile (for real surrounding street/garden ground)
  - Automatic courtyard lawn polygons + granite curbs extracted from the 12.5 cm orthophoto
  - Automatic courtyard/garden tree canopy detection (position + crown radius + species hint)
  - GeoDanmark neighbouring building massing (`context_buildings`) with subject auto-exclusion

Works offline from cached site snapshots (`site.json`, `map_ortho.jpg`, `outlines.json`) or live
via `tetragon.providers.DataProvider` for any georeferenced Tetragon project.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from collections import deque
from pathlib import Path
from typing import Any

from PIL import Image

from tetragon.context_massing import map_to_local, massing
from tetragon.coordinates import model_to_map
from tetragon.models import Site
from tetragon.storage import atomic_json


def _atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".tetragon-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _project_footprint_boxes(
    project: dict[str, Any],
) -> tuple[tuple[float, float, float, float], list[tuple[float, float, float, float]]]:
    """Axis-aligned footprint boxes (metres) of structural walls & slabs in the project."""
    xs, ys = [], []
    boxes = []
    for el in project.get("elements", []):
        kind = el.get("kind")
        if kind == "wall":
            a, b = el["start"], el["end"]
            t = el.get("thickness_mm", 300) / 2000.0
            x0, x1 = min(a[0], b[0]) / 1000.0 - t, max(a[0], b[0]) / 1000.0 + t
            y0, y1 = min(a[1], b[1]) / 1000.0 - t, max(a[1], b[1]) / 1000.0 + t
            if "_nb_" not in el.get("id", ""):
                xs.extend([x0, x1])
                ys.extend([y0, y1])
            boxes.append((x0, y0, x1, y1))
        elif kind == "slab":
            pts = el.get("outline") or []
            if pts:
                sx = [p[0] / 1000.0 for p in pts]
                sy = [p[1] / 1000.0 for p in pts]
                if "_nb_" not in el.get("id", ""):
                    xs.extend([min(sx), max(sx)])
                    ys.extend([min(sy), max(sy)])
                boxes.append((min(sx), min(sy), max(sx), max(sy)))
    if not xs:
        return (0.0, 0.0, 20.0, 20.0), boxes
    return (min(xs), min(ys), max(xs), max(ys)), boxes


def _point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _project_polygons_m(project: dict[str, Any]) -> list[list[tuple[float, float]]]:
    """Slab footprint polygons (metres) of ground/upper storeys to mask occupied building area."""
    polys = []
    for el in project.get("elements", []):
        if el.get("kind") == "slab" and el.get("outline"):
            poly = [(p[0] / 1000.0, p[1] / 1000.0) for p in el["outline"]]
            if len(poly) >= 3:
                polys.append(poly)
    return polys


def warp_ortho_to_model(
    ortho_path: Path,
    bbox_epsg25832: list[float],
    site: Site,
    extent_m: tuple[float, float, float, float],
    out_path: Path,
    px_per_m: float = 8.0,
) -> dict[str, Any]:
    """Warp a north-up EPSG:25832 orthophoto into model coordinates `(x0, y0, x1, y1)` so X runs
    right and Y runs up (standard Blender UV orientation), using Pillow's C affine resampler."""
    x0, y0, x1, y1 = extent_m
    w_px = max(64, min(GROUND_MAX_PX, int(round((x1 - x0) * px_per_m))))
    h_px = max(64, min(GROUND_MAX_PX, int(round((y1 - y0) * px_per_m))))
    src = Image.open(ortho_path).convert("RGB")
    sw, sh = src.size
    min_e, min_n, max_e, max_n = bbox_epsg25832
    inv_e = sw / max(max_e - min_e, 1e-6)
    inv_n = sh / max(max_n - min_n, 1e-6)

    # Output pixel (col, row) -> model (mx, my) -> map (east, north) -> source pixel (u, v).
    dx_m = (x1 - x0) / w_px
    dy_m = (y1 - y0) / h_px
    a_rad = math.radians(site.north_angle_deg)
    ca, sa = math.cos(a_rad), math.sin(a_rad)
    # mx = x0 + col * dx_m ; my = y1 - row * dy_m
    # east  = ox + ca*mx - sa*my = (ox + ca*x0 - sa*y1) + (ca*dx_m)*col + (sa*dy_m)*row
    # north = oy + sa*mx + ca*my = (oy + sa*x0 + ca*y1) + (sa*dx_m)*col + (-ca*dy_m)*row
    e0 = site.origin_easting_m + ca * x0 - sa * y1
    n0 = site.origin_northing_m + sa * x0 + ca * y1
    coeffs = (
        ca * dx_m * inv_e,
        sa * dy_m * inv_e,
        (e0 - min_e) * inv_e,
        -sa * dx_m * inv_n,
        ca * dy_m * inv_n,
        (max_n - n0) * inv_n,
    )
    warped = src.transform(
        (w_px, h_px), Image.Transform.AFFINE, coeffs, resample=Image.Resampling.BILINEAR
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    warped.save(out_path, quality=92)
    return {
        "image": str(out_path.resolve()),
        "extent_m": [round(v_, 3) for v_ in (x0, y0, x1, y1)],
        "width_px": w_px,
        "height_px": h_px,
        "px_per_m": round(w_px / max(x1 - x0, 1e-6), 3),
    }


def extract_courtyard_greens(
    warped_ortho_path: Path,
    extent_m: list[float],
    building_polys_m: list[list[tuple[float, float]]],
    subject_bounds_m: tuple[float, float, float, float],
    wall_margin_m: float = 2.0,
) -> dict[str, Any]:
    """Deterministically detect courtyard lawn polygons and tree canopies from a model-aligned
    12.5 cm Danish orthophoto inside the subject's courtyard bounds (pure Pillow, no numpy)."""
    x0, y0, x1, y1 = extent_m
    bx0, by0, bx1, by1 = subject_bounds_m
    im = Image.open(warped_ortho_path).convert("RGB")
    w, h = im.size
    pix = im.load()
    dx = (x1 - x0) / w
    dy = (y1 - y0) / h

    step = 0.25
    gx0, gy0, gx1, gy1 = bx0, by0, bx1, by1
    nx = max(4, int((gx1 - gx0) / step))
    ny = max(4, int((gy1 - gy0) / step))
    occupied = [[False] * nx for _ in range(ny)]
    xs_grid = [gx0 + (ix + 0.5) * step for ix in range(nx)]
    ys_grid = [gy0 + (iy + 0.5) * step for iy in range(ny)]
    for poly in building_polys_m:
        px0 = min(p[0] for p in poly)
        px1 = max(p[0] for p in poly)
        py0 = min(p[1] for p in poly)
        py1 = max(p[1] for p in poly)
        ix0 = max(0, int((px0 - gx0) / step))
        ix1 = min(nx, int((px1 - gx0) / step) + 1)
        iy0 = max(0, int((py0 - gy0) / step))
        iy1 = min(ny, int((py1 - gy0) / step) + 1)
        for iy in range(iy0, iy1):
            yy = ys_grid[iy]
            row = occupied[iy]
            for ix in range(ix0, ix1):
                if not row[ix] and _point_in_poly(xs_grid[ix], yy, poly):
                    row[ix] = True

    rad = max(1, int(round(wall_margin_m / step)))
    offsets = [
        (oy, ox)
        for oy in range(-rad, rad + 1)
        for ox in range(-rad, rad + 1)
        if ox * ox + oy * oy <= rad * rad
    ]
    open_court = [[True] * nx for _ in range(ny)]
    for iy in range(ny):
        for ix in range(nx):
            if occupied[iy][ix]:
                for oy, ox in offsets:
                    ny_, nx_ = iy + oy, ix + ox
                    if 0 <= ny_ < ny and 0 <= nx_ < nx:
                        open_court[ny_][nx_] = False

    lum = [[0.0] * nx for _ in range(ny)]
    exg = [[0.0] * nx for _ in range(ny)]
    rgb_grid = [[(0.0, 0.0, 0.0)] * nx for _ in range(ny)]
    for iy in range(ny):
        row_px = max(0, min(h - 1, int((y1 - ys_grid[iy]) / dy)))
        for ix in range(nx):
            col_px = max(0, min(w - 1, int((xs_grid[ix] - x0) / dx)))
            r_, g_, b_ = pix[col_px, row_px]
            r, g, b = r_ / 255.0, g_ / 255.0, b_ / 255.0
            rgb_grid[iy][ix] = (r, g, b)
            exg[iy][ix] = 2.0 * g - r - b
            lum[iy][ix] = 0.2126 * r + 0.7152 * g + 0.0722 * b

    std_l = [[0.0] * nx for _ in range(ny)]
    for iy in range(ny):
        for ix in range(nx):
            vals = [
                lum[max(0, min(ny - 1, iy + dy_))][max(0, min(nx - 1, ix + dx_))]
                for dy_ in (-1, 0, 1)
                for dx_ in (-1, 0, 1)
            ]
            m = sum(vals) / 9.0
            std_l[iy][ix] = math.sqrt(sum((v - m) ** 2 for v in vals) / 9.0)

    green_mask = [[False] * nx for _ in range(ny)]
    blossom_cells = []
    for iy in range(ny):
        for ix in range(nx):
            if not open_court[iy][ix]:
                continue
            r, g, b = rgb_grid[iy][ix]
            l_ = lum[iy][ix]
            if exg[iy][ix] > 0.035 and g > b * 1.06 and 0.10 < l_ < 0.85:
                green_mask[iy][ix] = True
            if r > 0.62 and g > 0.52 and r > b * 1.04 and std_l[iy][ix] > 0.045:
                blossom_cells.append((iy, ix))

    visited = [[False] * nx for _ in range(ny)]
    lawns = []
    trees = []
    for iy in range(ny):
        for ix in range(nx):
            if not green_mask[iy][ix] or visited[iy][ix]:
                continue
            q = deque([(iy, ix)])
            visited[iy][ix] = True
            cells = []
            while q:
                cy, cx = q.popleft()
                cells.append((cy, cx))
                for ny_, nx_ in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if (
                        0 <= ny_ < ny
                        and 0 <= nx_ < nx
                        and green_mask[ny_][nx_]
                        and not visited[ny_][nx_]
                    ):
                        visited[ny_][nx_] = True
                        q.append((ny_, nx_))
            area_m2 = len(cells) * step * step
            if area_m2 < 4.0:
                continue
            mean_std = sum(std_l[cy][cx] for cy, cx in cells) / len(cells)
            cxs = [xs_grid[cx] for _, cx in cells]
            cys = [ys_grid[cy] for cy, _ in cells]
            lx0, lx1 = min(cxs), max(cxs)
            ly0, ly1 = min(cys), max(cys)
            if area_m2 >= 14.0 and mean_std < 0.085:
                poly = [
                    [round(lx0, 2), round(ly0, 2)],
                    [round(lx1, 2), round(ly0, 2)],
                    [round(lx1, 2), round(ly1, 2)],
                    [round(lx0, 2), round(ly1, 2)],
                ]
                lawns.append({"kind": "lawn", "points_m": poly, "area_m2": round(area_m2, 1)})
            elif 4.0 <= area_m2 <= 38.0:
                cx_m = sum(cxs) / len(cxs)
                cy_m = sum(cys) / len(cys)
                rad_m = max(1.4, min(2.8, math.sqrt(area_m2 / math.pi) * 1.15))
                trees.append(
                    {
                        "position_m": [round(cx_m, 2), round(cy_m, 2)],
                        "height_m": round(min(6.2, max(4.2, rad_m * 2.5)), 2),
                        "crown_radius_m": round(rad_m, 2),
                        "species": "deciduous",
                        "seed": len(trees) * 17 + 11,
                    }
                )

    if len(blossom_cells) * step * step >= 3.0:
        cx_m = sum(xs_grid[cx] for _, cx in blossom_cells) / len(blossom_cells)
        cy_m = sum(ys_grid[cy] for cy, _ in blossom_cells) / len(blossom_cells)
        if all(
            math.hypot(cx_m - t["position_m"][0], cy_m - t["position_m"][1]) > 2.5 for t in trees
        ):
            trees.append(
                {
                    "position_m": [round(cx_m, 2), round(cy_m, 2)],
                    "height_m": 4.4,
                    "crown_radius_m": 1.8,
                    "species": "blossom",
                    "seed": 51,
                }
            )

    curbs = [
        {
            "kind": "curb",
            "points_m": lw["points_m"],
            "closed": True,
            "width_m": 0.12,
            "height_m": 0.08,
        }
        for lw in lawns
    ]
    return {"lawns": lawns, "curbs": curbs, "trees": trees}


def extract_context_buildings(
    site: Site,
    outlines: list[dict[str, Any]],
    subject_bounds_m: tuple[float, float, float, float],
    building_polys_m: list[list[tuple[float, float]]],
    exclude_ids: tuple[str, ...] = (),
    radius_m: float = 130.0,
) -> list[dict[str, Any]]:
    """Build GeoDanmark neighbour massing excluding any outline overlapping the subject building
    (including concave L- or U-shaped wings and multi-parcel roof polygons whose outer eave edges
    extend slightly beyond the subject's inset floor slabs)."""
    auto_exclude = set(exclude_ids)
    # Precompute subject slab bounding boxes for fast interior grid overlap rejection.
    subj_boxes = [
        (
            min(p[0] for p in poly),
            min(p[1] for p in poly),
            max(p[0] for p in poly),
            max(p[1] for p in poly),
        )
        for poly in building_polys_m
    ]
    for feat in outlines:
        ring = feat.get("ring") or []
        if len(ring) < 3:
            continue
        local = [map_to_local(site, p[0], p[1]) for p in ring]
        lx0 = min(p[0] for p in local)
        lx1 = max(p[0] for p in local)
        ly0 = min(p[1] for p in local)
        ly1 = max(p[1] for p in local)
        if not any(
            lx0 <= bx1 and lx1 >= bx0 and ly0 <= by1 and ly1 >= by0
            for bx0, by0, bx1, by1 in subj_boxes
        ):
            continue
        # Sample interior 1.0 m grid points of the GeoDanmark roof outline to measure real area
        # overlap with subject floor slabs (robust to roof eave overhangs & inset slabs!).
        step = 1.0
        nx = max(3, min(80, int(math.ceil((lx1 - lx0) / step))))
        ny = max(3, min(80, int(math.ceil((ly1 - ly0) / step))))
        dx = (lx1 - lx0) / nx
        dy = (ly1 - ly0) / ny
        inside_feat = 0
        overlap = 0
        for iy in range(ny):
            sy = ly0 + (iy + 0.5) * dy
            for ix in range(nx):
                sx = lx0 + (ix + 0.5) * dx
                if not _point_in_poly(sx, sy, local):
                    continue
                inside_feat += 1
                if any(_point_in_poly(sx, sy, poly) for poly in building_polys_m):
                    overlap += 1
        if inside_feat > 0 and (overlap / inside_feat >= 0.25 or overlap * dx * dy >= 12.0):
            auto_exclude.add(str(feat.get("id")))
    built = massing(
        site,
        outlines,
        subject_bounds_m,
        exclude_ids=tuple(auto_exclude),
        radius_m=radius_m,
    )
    # RenderOptions.ContextBuilding enforces <= 400 vertices per neighbour ring; skip ultra-dense
    # distant superblocks (or keep every valid neighbour).
    return [b for b in built if len(b.get("ring", ())) <= 400 and len(b.get("roof", ())) <= 400]


def roof_colors(
    neighbours: list[dict[str, Any]],
    site: Site,
    ortho_path: Path,
    bbox: list[float],
    step_m: float = 0.75,
) -> list[dict[str, Any]]:
    """The neighbours, each with the colour of its roof as the north-up orthophoto (`bbox`,
    EPSG:25832) shows it, as `roof_color` (#rrggbb): the median of its pixels inside the roof's
    outline, of the brighter half, so a slope or a part in shadow doesn't darken it. A
    neighbour with fewer than 12 pixels in the photo keeps the seeded palette."""
    image = Image.open(ortho_path).convert("RGB")
    width, height = image.size
    e0, n0, e1, n1 = bbox
    pixels = image.load()
    out = []
    for building in neighbours:
        roof = building.get("roof") or building.get("ring") or []
        xs, ys = [p[0] for p in roof], [p[1] for p in roof]
        samples = []
        if roof:
            nx = max(1, min(160, int((max(xs) - min(xs)) / step_m)))
            ny = max(1, min(160, int((max(ys) - min(ys)) / step_m)))
            for iy in range(ny):
                y = min(ys) + (iy + 0.5) * (max(ys) - min(ys)) / ny
                for ix in range(nx):
                    x = min(xs) + (ix + 0.5) * (max(xs) - min(xs)) / nx
                    if not _point_in_poly(x, y, roof):
                        continue
                    east, north, _ = model_to_map(site, (x * 1000.0, y * 1000.0, 0.0))
                    px = int((east - e0) / (e1 - e0) * width)
                    py = int((n1 - north) / (n1 - n0) * height)
                    if 0 <= px < width and 0 <= py < height:
                        samples.append(pixels[px, py])
        if len(samples) < 12:
            out.append(building)
            continue
        samples.sort(key=lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2])
        lit = samples[len(samples) // 2 :]
        rgb = [sorted(c[i] for c in lit)[len(lit) // 2] for i in range(3)]
        out.append({**building, "roof_color": "#{:02x}{:02x}{:02x}".format(*rgb)})
    return out


def fetch_outlines_tiled(provider, bbox, tile_m=250.0, limit=500, depth=0):
    """GeoDanmark outlines over `bbox` (EPSG:25832) in tiles of at most `tile_m`, so a city
    block's worth of neighbours isn't cut off by one request's cap: a tile that reports more
    buildings than it returned is split in four, up to three times. Buildings crossing tiles
    come back once, by id."""
    e0, n0, e1, n1 = bbox
    nx = max(1, math.ceil((e1 - e0) / tile_m - 1e-9))
    ny = max(1, math.ceil((n1 - n0) / tile_m - 1e-9))
    found: dict[str, dict[str, Any]] = {}
    for i in range(nx):
        for j in range(ny):
            tile = [
                e0 + (e1 - e0) * i / nx,
                n0 + (n1 - n0) * j / ny,
                e0 + (e1 - e0) * (i + 1) / nx,
                n0 + (n1 - n0) * (j + 1) / ny,
            ]
            got = provider.building_outlines(tile, limit=limit)
            more = isinstance(got, dict) and bool((got.get("provenance") or {}).get("has_more"))
            if more and depth < 3:
                rows = fetch_outlines_tiled(
                    provider, tile, tile_m=(tile[2] - tile[0]) / 2, limit=limit, depth=depth + 1
                )
            else:
                rows = got.get("features", []) if isinstance(got, dict) else list(got)
            for row in rows:
                if not isinstance(row, dict):
                    continue
                key = str(row.get("id")) if row.get("id") is not None else f"anon-{len(found)}"
                found.setdefault(key, row)
    return list(found.values())


GROUND_MAX_PX = 2048  # the ground photo's longest side, so a wide one stays a usable texture


def build_site_reference(
    project_json_path: Path,
    site_dir: Path,
    out_dir: Path,
    fetch_live: bool = False,
    settings=None,
    provider=None,
    context_radius_m: float | None = None,
) -> dict[str, Any]:
    """Build a complete model-aligned site reference bundle for any georeferenced Tetragon project.

    Reads cached `site.json`, `map_ortho.jpg`, and `outlines.json` from `site_dir` (or fetches
    fresh orthophoto + GeoDanmark outlines via `DanishData` when `fetch_live=True`).

    `context_radius_m` widens the neighbours to that distance from the building (30-600 m, so
    an aerial or a long street view doesn't run out of city at the frame's edge): their outlines
    are fetched live in tiles and their roofs coloured from an orthophoto of the same width,
    which the ground photo is cut from too, as far out (at most GROUND_MAX_PX a side). Without
    it the neighbours stop 130 m out and the ground 55 m, from the cached site or one request.
    """
    if context_radius_m is not None and not 30.0 <= context_radius_m <= 600.0:
        raise ValueError("context_radius_m must be between 30 and 600 m")
    project = json.loads(Path(project_json_path).read_text())
    site = Site.model_validate(project["site"])
    subject_bounds, _ = _project_footprint_boxes(project)
    building_polys = _project_polygons_m(project)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    site_meta_path = Path(site_dir) / "site.json"
    site_meta = json.loads(site_meta_path.read_text()) if site_meta_path.exists() else {}
    bbox = site_meta.get("bbox")
    ortho_path = Path(site_dir) / "map_ortho.jpg"
    outlines_raw = list(site_meta.get("outlines") or [])
    if not outlines_raw and (Path(site_dir) / "outlines.json").exists():
        raw = json.loads((Path(site_dir) / "outlines.json").read_text())
        outlines_raw = list(raw.get("features", raw) if isinstance(raw, dict) else raw)

    def data():
        nonlocal provider
        if provider is None:
            from tetragon.config import Settings
            from tetragon.providers import DanishData

            provider = DanishData(settings or Settings())
        return provider

    if fetch_live or not ortho_path.exists() or not bbox:
        data()
        cx = (subject_bounds[0] + subject_bounds[2]) / 2.0 * 1000.0
        cy = (subject_bounds[1] + subject_bounds[3]) / 2.0 * 1000.0
        ce, cn, _ = model_to_map(site, (cx, cy, 0.0))
        half = max(
            95.0,
            max(subject_bounds[2] - subject_bounds[0], subject_bounds[3] - subject_bounds[1]) * 1.4,
        )
        bbox = [ce - half, cn - half, ce + half, cn + half]
        ortho_bytes = provider.map_image(bbox, width=1600, height=1600, layer="ortho")
        ortho_path = out_dir / "live_ortho.jpg"
        _atomic_bytes(ortho_path, ortho_bytes)
        if fetch_live or not outlines_raw:
            fetched = provider.building_outlines(bbox, limit=150)
            fresh = fetched.get("features", []) if isinstance(fetched, dict) else list(fetched)
            seen = {
                str(f.get("id"))
                for f in outlines_raw
                if isinstance(f, dict) and f.get("id") is not None
            }
            for feat in fresh:
                fid = (
                    str(feat.get("id"))
                    if isinstance(feat, dict) and feat.get("id") is not None
                    else None
                )
                if fid is None or fid not in seen:
                    outlines_raw.append(feat)
                    if fid is not None:
                        seen.add(fid)

    roofs_ortho, roofs_bbox, radius = ortho_path, bbox, 130.0
    if context_radius_m is not None:
        radius = context_radius_m
        cx = (subject_bounds[0] + subject_bounds[2]) / 2.0 * 1000.0
        cy = (subject_bounds[1] + subject_bounds[3]) / 2.0 * 1000.0
        ce, cn, _ = model_to_map(site, (cx, cy, 0.0))
        span = max(subject_bounds[2] - subject_bounds[0], subject_bounds[3] - subject_bounds[1])
        # The model's plan may be turned against the map: its half-diagonal covers either way.
        half = span / 2.0 * math.sqrt(2.0) + context_radius_m
        roofs_bbox = [ce - half, cn - half, ce + half, cn + half]
        outlines_raw = fetch_outlines_tiled(data(), roofs_bbox)
        side = max(64, min(4096, int(round(2 * half / 0.25))))
        roofs_ortho = out_dir / "wide_ortho.jpg"
        _atomic_bytes(
            roofs_ortho,
            data().map_image(roofs_bbox, width=side, height=side, layer="ortho"),
        )
    # Warp georeferenced orthophoto into a generous model-space square around the subject
    # building: 55 m about it, or as far as the neighbours reach (from the wide photo), so an
    # aerial's ground runs as far as its city does. At most GROUND_MAX_PX a side.
    bx0, by0, bx1, by1 = subject_bounds
    pad_m = 55.0 if context_radius_m is None else max(55.0, context_radius_m)
    extent_m = (bx0 - pad_m, by0 - pad_m, bx1 + pad_m, by1 + pad_m)
    side_m = max(extent_m[2] - extent_m[0], extent_m[3] - extent_m[1])
    warped = warp_ortho_to_model(
        roofs_ortho, roofs_bbox, site, extent_m, out_dir / "ortho_ground.jpg",
        px_per_m=min(8.0, GROUND_MAX_PX / side_m),
    )  # fmt: skip
    greens = extract_courtyard_greens(
        Path(warped["image"]), warped["extent_m"], building_polys, subject_bounds
    )
    neighbours = extract_context_buildings(
        site, outlines_raw, subject_bounds, building_polys, radius_m=radius
    )
    neighbours = roof_colors(neighbours, site, roofs_ortho, roofs_bbox)
    bundle = {
        "project_id": project.get("id"),
        "subject_bounds_m": [round(v, 3) for v in subject_bounds],
        "ortho_ground": warped,
        "detected_greens": greens,
        "context_buildings_count": len(neighbours),
        "context_buildings": neighbours,
    }
    atomic_json(out_dir / "site_reference.json", bundle)
    return bundle
