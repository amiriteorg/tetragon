"""Benchmark: how well Tetragon turns public Danish addresses into building models.

For a seeded random sample of addressed buildings around public squares in Danish cities, this
does what an agent does: `outline-project --heights` (GeoDanmark outline, BBR storeys, DHM
heights, roof over the outline). It then measures the result:

- **Coverage:** whether a project came out, and with which roof: over the outline at one
  pitch (outline), over it with slopes that change (profile), wings, or none.
- **Roof accuracy:** the model's top surface against the DHM surface model (0.4 m laser-scanned
  grid), cell by cell inside the outline. The comparison is with two simpler models of the same
  footprint: a box of BBR storeys at 2.8 m, which is Tetragon without --heights, and a flat
  roof at the measured eave.
- **With --build:** a native FreeCAD build with IFC export, then the B-Rep clash audit.

It needs datafordeler credentials (`tetragon configure-key datafordeler`) and, for --build,
FreeCAD (`TETRAGON_FREECAD_PYTHON`). Results are written one JSON line per building; the
summary is printed as Markdown. Live registers change, so a later run with the same seed can
sample different buildings.

    uv run python scripts/benchmark_addresses.py --per-site 8 --seed 1 --out bench.jsonl --build
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

from tetragon.config import Settings
from tetragon.geodesy import to_utm32
from tetragon.heights import _inside, open_ring
from tetragon.roof_skeleton import height, skeleton
from tetragon.service import Tetragon

# Public squares and landmarks (WGS84); buildings are sampled within RADIUS_M of each.
SITES = {
    "copenhagen": (55.6759, 12.5691),  # Rådhuspladsen
    "aarhus": (56.1529, 10.2030),  # Rådhuspladsen, Aarhus
    "odense": (55.3958, 10.3886),  # Flakhaven
    "aalborg": (57.0480, 9.9187),  # Gammeltorv
    "roskilde": (55.6425, 12.0803),  # Domkirkepladsen
    "esbjerg": (55.4670, 8.4520),  # Torvet
}
RADIUS_M = 150  # a 300 m square: GeoDanmark's WFS returns at most 500 outlines
MIN_AREA_M2 = 60
INSET_M = 1.0  # cells this close to the outline are left out (eave overhangs, gutters)
NAIVE_STOREY_M = 2.8


def _area(ring):
    return (
        abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True)))
        / 2
    )


def _edge_distance(x, y, ring):
    best = math.inf
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        dx, dy = x2 - x1, y2 - y1
        t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(x - x1 - t * dx, y - y1 - t * dy))
    return best


def sample(service, rng, name, count):
    """Up to `count` (address id, GeoDanmark id) pairs drawn at random around a site."""
    easting, northing = to_utm32(*SITES[name])
    found = service.data.building_outlines(
        [easting - RADIUS_M, northing - RADIUS_M, easting + RADIUS_M, northing + RADIUS_M],
        limit=500,
    )["features"]
    candidates = sorted(
        (o for o in found if _area(open_ring(o["ring"])) >= MIN_AREA_M2), key=lambda o: o["id"]
    )
    rng.shuffle(candidates)
    picked = []
    for outline in candidates:
        if len(picked) == count:
            break
        rows = service.data._graphql(
            "DAR",
            "DAR_Husnummer",
            "id_lokalId",
            f'geoDanmarkBygning:{{eq:{json.dumps(outline["id"])}}},status:{{eq:"3"}}',
            20,
        )["results"]
        if rows:
            picked.append((sorted(r["id_lokalId"] for r in rows)[0], outline["id"]))
    return picked


def roof_surface(project):
    """A function (easting, northing) -> the model's top surface (DVR90 m) or None."""
    site = project.site
    e0, n0, z0 = site.origin_easting_m, site.origin_northing_m, site.origin_elevation_m
    storeys = {s.id: s for s in project.storeys}
    roofs = [e for e in project.elements if e.kind == "roof"]
    if not roofs:
        top = max(s.elevation_mm + s.height_mm for s in project.storeys)
        return "none", lambda x, y: z0 + top / 1000
    roof = roofs[0]
    if len(roofs) > 1 or roof.roof_type != "outline" or roof.rotation_deg:
        return "wings", None
    eave = z0 + (storeys[roof.storey].elevation_mm + roof.eaves_mm) / 1000
    points = [
        (x / 1000 + roof.origin[0] / 1000, y / 1000 + roof.origin[1] / 1000)
        for x, y in roof.outline
    ]
    knees = [(0.0, 0.0), *((r / 1000, z / 1000) for r, z in roof.profile)]
    kind = "profile" if roof.profile else "outline"
    if roof.pitch_deg == 0 and not roof.profile:
        return kind, lambda x, y: eave
    weights = [0.0 if i in roof.gable_edges else 1.0 for i in range(len(points))]
    facets = skeleton(points, weights)
    if facets is None:
        return kind, None
    tan = math.tan(math.radians(roof.pitch_deg))
    polygons = []
    for i, facet in facets.items():
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % len(points)]
        length = math.hypot(x2 - x1, y2 - y1)
        polygons.append(
            ([(x, y) for x, y, _ in facet], (x1, y1, (x2 - x1) / length, (y2 - y1) / length))
        )

    def surface(x, y):
        x, y = x - e0, y - n0
        for polygon, (x1, y1, ux, uy) in polygons:
            if _inside(x, y, polygon):
                return eave + height(-uy * (x - x1) + ux * (y - y1), knees, tan)
        return None

    return kind, surface


def accuracy(service, project, measured, count):
    """Per-cell errors of the model's top and of two simpler models against the DHM."""
    kind, surface = roof_surface(project)
    if surface is None:
        return kind, None
    site = project.site
    slab = next(e for e in project.elements if e.kind == "slab")
    ring = [
        (site.origin_easting_m + x / 1000, site.origin_northing_m + y / 1000)
        for x, y in slab.outline
    ]
    xs, ys = [x for x, _ in ring], [y for _, y in ring]
    grid = service.data.elevation_grid([min(xs), min(ys), max(xs), max(ys)], "surface")["grid"]
    ground = measured["ground_z"]
    eave = measured.get("eave_height_m")
    model, naive, flat = [], [], []
    for x, y, z in grid.cells():
        if not _inside(x, y, ring) or _edge_distance(x, y, ring) < INSET_M:
            continue
        top = surface(x, y)
        if top is None:
            continue
        model.append(top - z)
        naive.append(ground + count * NAIVE_STOREY_M - z)
        if eave is not None:
            flat.append(ground + eave - z)
    if len(model) < 20:
        return kind, None

    def stats(errors):
        if not errors:
            return None
        absolute = [abs(e) for e in errors]
        return {
            "median_abs_m": round(statistics.median(absolute), 3),
            "p90_abs_m": round(statistics.quantiles(absolute, n=10)[-1], 3),
            "within_0_5_m": round(sum(a <= 0.5 for a in absolute) / len(absolute), 3),
            "within_1_m": round(sum(a <= 1.0 for a in absolute) / len(absolute), 3),
        }

    return kind, {
        "cells": len(model),
        "model": stats(model),
        "bbr_box": stats(naive),
        "flat_at_eave": stats(flat),
    }


def run(service, dar_id, project_id):
    row = {"project_id": project_id}
    started = time.perf_counter()
    try:
        result = service.outline_project(dar_id, project_id, project_id, heights=True)
    except Exception as error:  # noqa: BLE001 - a benchmark records every failure
        row.update(outcome="no project", error=f"{type(error).__name__}: {error}"[:300])
        return row
    row["project_s"] = round(time.perf_counter() - started, 2)
    project = service.workspace.load(project_id)
    measured = result.get("heights") or {}
    count = len(project.storeys)
    row.update(
        outcome="project",
        storeys=count,
        elements=len(project.elements),
        storey_height_source=result.get("storey_height_source"),
        pitch_deg=measured.get("pitch_deg"),
        warnings=measured.get("warnings", []),
    )
    row["roof"], row["accuracy"] = accuracy(service, project, measured, count)
    return row


def build(service, row):
    """Build the row's project in FreeCAD (with IFC) and run the clash audit on it."""
    if row["outcome"] != "project":
        return row
    started = time.perf_counter()
    try:
        report = service.build(row["project_id"], formats=["fcstd", "ifc"])
        row["build_s"] = round(time.perf_counter() - started, 2)
        row["ifc"] = any(str(p).endswith(".ifc") for p in report.get("exports", []))
        audit = service.audit_build(row["project_id"])
        row.update(
            built=True,
            clashes=audit["clash_count"],
            pairs=audit["pairs_checked"],
            validated=audit["geometry_validated"],
        )
    except Exception as error:  # noqa: BLE001
        row.update(built=False, build_error=f"{type(error).__name__}: {error}"[:300])
    return row


def summary(rows, build):
    lines = []
    total = len(rows)
    projects = [r for r in rows if r["outcome"] == "project"]
    roofs = {}
    for r in projects:
        roofs[r["roof"]] = roofs.get(r["roof"], 0) + 1
    lines.append(
        f"Buildings sampled: {total}; projects made: {len(projects)} ({len(projects) / max(total, 1):.0%})."
    )
    lines.append("Roofs: " + ", ".join(f"{k} {v}" for k, v in sorted(roofs.items())) + ".")
    measured = [r for r in projects if r.get("accuracy")]
    if measured:
        lines.append("")
        lines.append(
            f"Top surface against the DHM, {len(measured)} buildings, {sum(r['accuracy']['cells'] for r in measured):,} cells (median over buildings):"
        )
        lines.append("")
        lines.append(
            "| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |"
        )
        lines.append("|---|---|---|---|---|")
        for key, label in (
            ("model", "Tetragon (--heights)"),
            ("flat_at_eave", "Flat roof at the measured eave"),
            ("bbr_box", "BBR storeys × 2.8 m (no --heights)"),
        ):
            values = [r["accuracy"][key] for r in measured if r["accuracy"].get(key)]
            if not values:
                continue

            def med(field, values=values):
                return statistics.median(v[field] for v in values)

            lines.append(
                f"| {label} | {med('median_abs_m'):.2f} m | {med('p90_abs_m'):.2f} m | {med('within_0_5_m'):.0%} | {med('within_1_m'):.0%} |"
            )
        for kind in sorted({r["roof"] for r in measured}):
            errors = [r["accuracy"]["model"]["median_abs_m"] for r in measured if r["roof"] == kind]
            lines.append(
                f"- Tetragon, roof {kind}: {len(errors)} buildings, median abs. error "
                f"{statistics.median(errors):.2f} m."
            )
    if projects:
        times = [r["project_s"] for r in projects]
        lines.append("")
        lines.append(
            f"Project from an address: median {statistics.median(times):.1f} s, max {max(times):.1f} s (network included)."
        )
    if build:
        built = [r for r in projects if r.get("built")]
        lines.append(
            f"Native builds: {len(built)} of {len(projects)} built, {sum(1 for r in built if r.get('ifc'))} with IFC, "
            f"{sum(1 for r in built if r.get('clashes') == 0)} clash-free; "
            f"median build {statistics.median([r['build_s'] for r in built]) if built else 0:.0f} s."
        )
    failures = [r for r in rows if r["outcome"] != "project"] + [
        r for r in projects if r.get("built") is False
    ]
    if failures:
        lines.append("")
        lines.append("Failures:")
        for r in failures:
            lines.append(f"- {r['site']}: {r.get('error') or r.get('build_error')}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sites", nargs="+", default=list(SITES), choices=list(SITES))
    parser.add_argument("--per-site", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--build", action="store_true", help="also build in FreeCAD and audit")
    parser.add_argument(
        "--build-from",
        type=Path,
        help="build the projects of an earlier run's results (in its --workspace) instead of "
        "sampling: the data and the FreeCAD build can run on different machines",
    )
    parser.add_argument("--out", type=Path, required=True, help="JSON lines, one per building")
    parser.add_argument("--workspace", type=Path, help="defaults to a temporary directory")
    args = parser.parse_args(argv)
    if args.build_from and not args.workspace:
        parser.error("--build-from needs the --workspace the projects were made in")
    workspace = args.workspace or Path(tempfile.mkdtemp(prefix="tetragon-bench-"))
    service = Tetragon(dataclasses.replace(Settings(), workspace=workspace))
    if args.build_from:
        earlier = [json.loads(line) for line in args.build_from.read_text().splitlines() if line]
        rows = (build(service, row) for row in earlier)
    else:
        rng = random.Random(args.seed)
        rows = (
            {"site": name, **run(service, dar_id, f"{name}-{k + 1:02d}")}
            for name in args.sites
            for k, (dar_id, _) in enumerate(sample(service, rng, name, args.per_site))
        )
        if args.build:
            rows = (build(service, row) for row in rows)
    done = []
    with args.out.open("w") as out:
        for row in rows:
            done.append(row)
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(
                row["project_id"],
                row["outcome"],
                row.get("roof"),
                row.get("built", ""),
                row.get("error") or row.get("build_error") or "",
                file=sys.stderr,
            )
    print(summary(done, args.build or bool(args.build_from)))


if __name__ == "__main__":
    main()
