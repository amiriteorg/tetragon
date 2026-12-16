"""Audit an immutable native build without executing document proxies.

Run with FreeCAD's Python. Optional explicit connection checks are JSON with
`pairs` (a, b, max_overlap_mm3, optional max_gap_mm) and `probes` (id, targets,
points_mm, tolerance_mm). Scans report intersections for review, not certification.

--reuse PREVIOUS takes an all-storey audit of an earlier build of the same project:
a pair whose two persisted BReps are byte-identical to two elements of that build, in
the same order, takes its result there; only pairs with a changed element are
recomputed. --jobs spreads the recomputed pairs over worker processes. Either way the
findings equal those of a full sequential audit.
"""

import argparse
import hashlib
import io
import json
import os
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from xml.etree import ElementTree as ET

THRESHOLD_MM3 = 1
# Pairs per worker task: small enough to balance a few expensive pairs (stairs, roofs).
CHUNK = 8
# A worker first reads and checks the BReps it needs: about 8 s for a 1,211-element building, the
# time of some 1,000 intersections in process (measured 2026-11-19). Fewer pairs stay in process.
PARALLEL_MIN = int(os.environ.get("TETRAGON_AUDIT_PARALLEL_MIN", "1000"))


def brep_members(xml):
    """TetragonId -> persisted BRep member, found as native_audit.read_build_shapes finds it."""
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise ValueError("Native document declarations are not allowed")
    members = {}
    for obj in ET.fromstring(xml).findall("./ObjectData/Object"):
        props = obj.find("Properties")
        ident = props.find("Property[@name='TetragonId']/String")
        if ident is None:
            continue
        member = props.find("Property[@name='Shape']/Part")
        if member is None or ident.get("value") in members:
            raise ValueError(f"Native element without one persisted BRep: {ident.get('value')}")
        members[ident.get("value")] = member.get("file")
    return members


def native_archive(directory, fcstd_sha256):
    """The build's FCStd, read once and checked against the digest its audit recorded."""
    data = (Path(directory) / "building.FCStd").read_bytes()
    if hashlib.sha256(data).hexdigest() != fcstd_sha256:
        raise ValueError(f"Native archive differs from its recorded digest: {directory}")
    return zipfile.ZipFile(io.BytesIO(data))


def element_digests(directory, fcstd_sha256):
    """SHA-256 of each element's persisted BRep text: the exact input of its intersections."""
    with native_archive(directory, fcstd_sha256) as archive:
        members = brep_members(archive.read("Document.xml"))
        return {id: hashlib.sha256(archive.read(name)).hexdigest() for id, name in members.items()}


def previous_results(path, build_directory, provenance, runtime):
    """Element order, BRep digests and findings of an earlier all-storey audit of this project."""
    previous = json.loads(Path(path).read_text())
    scan = previous.get("intersection_scan")
    if (
        previous.get("schema_version") != 1
        or previous.get("project_id") != provenance["project_id"]
    ):
        raise ValueError("Reuse needs a schema 1 audit of the same project")
    if not scan or scan["storey"] != "all" or scan["threshold_mm3"] != THRESHOLD_MM3:
        raise ValueError("Reuse needs an all-storey intersection scan with the same threshold")
    if previous["build_id"] == provenance["build_id"]:
        raise ValueError("Reuse needs an audit of an earlier build")
    from tetragon.storage import contained, safe_build_id

    prev_id = safe_build_id(previous["build_id"])
    builds_root = Path(build_directory).resolve().parent
    directory = contained(builds_root, builds_root / prev_id)
    project_path = directory / "project.json"
    if hashlib.sha256(project_path.read_bytes()).hexdigest() != previous["source_project_sha256"]:
        raise ValueError("Previous build's project differs from its audited digest")
    from tetragon.phasing import proposal

    # Its model is the proposal: elements demolished in the new phase aren't in it.
    order = [e["id"] for e in proposal(json.loads(project_path.read_text()))["elements"]]
    report = json.loads((directory / "report.json").read_text())
    recorded = (previous.get("reuse") or {}).get("runtime") or report.get("freecad_version")
    if recorded != runtime:
        raise ValueError(f"Previous audit ran on FreeCAD {recorded}, this one on {runtime}")
    digests = element_digests(directory, previous["source_fcstd_sha256"])
    if set(digests) != set(order) or len(order) != len(set(order)):
        raise ValueError("Previous build's element inventory differs from its project")
    volumes = {(digests[f["a"]], digests[f["b"]]): f["intersection_mm3"] for f in scan["findings"]}
    return dict(build_id=previous["build_id"], order=order, digests=digests, volumes=volumes)


def reuse_index(previous):
    """Previous position of each BRep digest that occurs once in the previous build."""
    counts = Counter(previous["digests"].values())
    return {
        previous["digests"][id]: k
        for k, id in enumerate(previous["order"])
        if counts[previous["digests"][id]] == 1
    }


def known_volume(a, b, digests, position, previous):
    """(True, volume or None) when pair (a, b) was computed, in this order, on identical BReps."""
    da, db = digests[a], digests[b]
    pa, pb = position.get(da), position.get(db)
    if pa is None or pb is None or pa >= pb:
        return False, None
    # Absent from the previous findings: its volume was at most the threshold.
    return True, previous["volumes"].get((da, db))


_SHAPES = {}


def _load_shapes(directory, fcstd_sha256, ids):
    """Worker initializer: the named BReps, with the queries read_build_shapes makes on each."""
    from tetragon.freecad_native import bootstrap, serial_parts
    from tetragon.subtasks import watch_parent

    watch_parent()
    bootstrap()
    serial_parts()
    import Part

    with native_archive(directory, fcstd_sha256) as archive:
        members = brep_members(archive.read("Document.xml"))
        for id in ids:
            shape = Part.Shape()
            shape.importBrepFromString(archive.read(members[id]).decode(), False)
            shape.BoundBox  # noqa: B018 - read_build_shapes makes the same query
            if shape.isNull() or not shape.isValid() or shape.Volume <= 0:
                raise ValueError(f"Invalid native shape: {id}")
            _SHAPES[id] = shape


def _volumes(pairs):
    return [_SHAPES[a].common(_SHAPES[b]).Volume for a, b in pairs]


def intersection_volumes(objects, pairs, jobs, directory, fcstd_sha256):
    """Common volume of each pair, in order; in worker processes when that pays off."""
    if jobs <= 1 or len(pairs) < max(PARALLEL_MIN, 2 * CHUNK):
        return [objects[a].Shape.common(objects[b].Shape).Volume for a, b in pairs]
    chunks = [pairs[k : k + CHUNK] for k in range(0, len(pairs), CHUNK)]
    ids = sorted({id for pair in pairs for id in pair})
    with ProcessPoolExecutor(
        max_workers=min(jobs, len(chunks)),
        mp_context=get_context("spawn"),
        initializer=_load_shapes,
        initargs=(str(directory), fcstd_sha256, ids),
    ) as pool:
        return [v for chunk in pool.map(_volumes, chunks) for v in chunk]


def scan_intersections(objects, ids, args, provenance):
    """All-pairs intersections of `ids`, in pair order, reusing a previous audit if given."""
    boxes = {id: objects[id].Shape.BoundBox for id in ids}
    previous = digests = None
    position = {}
    if args.reuse:
        import FreeCAD as App

        runtime = ".".join(App.Version()[:3])
        previous = previous_results(args.reuse, args.build_directory, provenance, runtime)
        digests = element_digests(args.build_directory, provenance["source_fcstd_sha256"])
        position = reuse_index(previous)
    # Each bounding-box contact in pair order, with its reused volume or its place in `pending`.
    contacts, pending = [], []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if not boxes[a].intersect(boxes[b]):
                continue
            reused, volume = (
                known_volume(a, b, digests, position, previous) if previous else (False, None)
            )
            if reused:
                contacts.append((a, b, volume, None))
            else:
                contacts.append((a, b, None, len(pending)))
                pending.append((a, b))
    computed = intersection_volumes(
        objects, pending, args.jobs, args.build_directory, provenance["source_fcstd_sha256"]
    )
    hits = []
    for a, b, volume, k in contacts:
        if k is not None:
            volume = computed[k]
        if volume is not None and volume > THRESHOLD_MM3:
            hits.append(dict(a=a, b=b, intersection_mm3=volume))
    reuse = None
    if previous:
        reuse = dict(
            previous_build_id=previous["build_id"],
            previous_audit_sha256=hashlib.sha256(Path(args.reuse).read_bytes()).hexdigest(),
            runtime=runtime,
            elements=len(ids),
            unchanged_elements=sum(digests[id] in position for id in ids),
            contacts=len(contacts),
            reused_contacts=len(contacts) - len(pending),
            recomputed_contacts=len(pending),
        )
    return hits, reuse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_directory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--checks", type=Path)
    parser.add_argument(
        "--scan-storey", help="Scan every pair on this storey, or all, for intersections"
    )
    parser.add_argument(
        "--rooms", action="store_true", help="Audit room polygons against modeled wall enclosures"
    )
    parser.add_argument(
        "--require-clear",
        action="store_true",
        help="Fail if the requested intersection scan or room audit has findings",
    )
    parser.add_argument(
        "--reuse",
        type=Path,
        help="Previous all-storey audit of this project; recompute only pairs with a changed BRep",
    )
    parser.add_argument(
        "--jobs", type=int, default=1, help="Worker processes for the intersection scan"
    )
    args = parser.parse_args()
    if args.require_clear and not (args.scan_storey or args.rooms or args.checks):
        parser.error("--require-clear requires a scan, room audit or connection checks")
    if args.reuse and not args.scan_storey:
        parser.error("--reuse requires --scan-storey")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.output.exists() or args.output.resolve().is_relative_to(args.build_directory.resolve()):
        raise ValueError("Use a new audit path outside the immutable build")
    from tetragon.freecad_native import bootstrap

    bootstrap()
    from tetragon.native_audit import check_connections, digest, read_build_shapes

    objects, project, report, provenance = read_build_shapes(args.build_directory)
    result = dict(
        schema_version=1,
        **provenance,
        geometry_validated=len(objects),
        connections=None,
        intersection_scan=None,
        limitations=[
            "Shape validity is not building accuracy.",
            "Unlisted contacts and unsampled gaps remain unverified.",
        ],
    )
    if args.checks:
        result["checks_sha256"] = digest(args.checks)
        result["connections"] = check_connections(objects, json.loads(args.checks.read_text()))
    if args.rooms:
        from tetragon.room_audit import audit_rooms

        result["room_audit"] = audit_rooms(project)
    if args.scan_storey:
        if args.scan_storey != "all" and args.scan_storey not in {
            s["id"] for s in project["storeys"]
        }:
            raise ValueError("Unknown storey")
        ids = [
            e["id"]
            for e in project["elements"]
            if args.scan_storey == "all" or e["storey"] == args.scan_storey
        ]
        hits, reuse = scan_intersections(objects, ids, args, provenance)
        result["intersection_scan"] = dict(
            storey=args.scan_storey,
            pairs=len(ids) * (len(ids) - 1) // 2,
            threshold_mm3=THRESHOLD_MM3,
            findings=hits,
            status="requires_review" if hits else "clear",
        )
        if reuse:
            result["reuse"] = reuse
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(
        json.dumps(
            dict(
                output=str(args.output.resolve()),
                geometry_validated=len(objects),
                connection_status="unverified"
                if result["connections"] is None
                else "passed"
                if result["connections"]["passed"]
                else "failed",
            )
        )
    )
    failed = result["connections"] is not None and not result["connections"]["passed"]
    if args.require_clear:
        failed = failed or bool(
            result["intersection_scan"] and result["intersection_scan"]["findings"]
        )
        failed = failed or bool(args.rooms and not result["room_audit"]["passed"])
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
