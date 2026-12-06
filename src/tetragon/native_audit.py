"""Read persisted BReps without restoring Python proxies or regenerating sheets.

Checks describe their scope explicitly. A passing contact test is not proof that
an entire roof is watertight; distributed probes must cover the intended joint.
"""

import hashlib
import json
import math
import zipfile
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_build_shapes(directory):
    """Validate an immutable build snapshot and read only its named BRep members."""
    import Part

    directory = Path(directory).resolve()

    def member_path(name):
        path = (directory / name).resolve()
        if not path.is_relative_to(directory):
            raise ValueError("Build member escapes its directory")
        return path

    project_path = member_path("project.json")
    report_path = member_path("report.json")
    native_path = member_path("building.FCStd")
    from tetragon.phasing import proposal

    # The build's model is the proposal: elements demolished in the new phase aren't in it.
    project = proposal(json.loads(project_path.read_text()))
    report = json.loads(report_path.read_text())
    if project["revision"] != report["project_revision"]:
        raise ValueError("Native build revision does not match project snapshot")
    expected = {row["id"]: row for row in report["elements"]}
    ids = [e["id"] for e in project["elements"]]
    if (
        len(set(ids)) != len(ids)
        or set(ids) != set(expected)
        or len(expected) != report["element_count"]
        or len(expected) != len(report["elements"])
    ):
        raise ValueError("Build element inventory mismatch or duplicate ID")
    objects = {}
    with zipfile.ZipFile(native_path) as archive:
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate native archive member")
        if len(entries) > 50000 or sum(e.file_size for e in entries) > 1_000_000_000:
            raise ValueError("Native archive exceeds audit size limits")

        def read(name, limit):
            if "/" in name or "\\" in name or name in (".", ".."):
                raise ValueError("Invalid native member name")
            member = archive.getinfo(name)
            if member.file_size > limit:
                raise ValueError("Native member exceeds audit size limit")
            return archive.read(member)

        # Per-member guard on what is parsed in memory; the whole archive stays capped at 1 GB.
        # 200 MB: a full facade-presentation document of a large building passed 50 MB.
        xml = read("Document.xml", 200_000_000)
        if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
            raise ValueError("Native document declarations are not allowed")
        for obj in ET.fromstring(xml).findall("./ObjectData/Object"):
            props = obj.find("Properties")
            ident = props.find("Property[@name='TetragonId']/String")
            if ident is None:
                continue
            id = ident.get("value")
            if id in objects or id not in expected:
                raise ValueError("Unexpected or duplicate native element ID")
            member = props.find("Property[@name='Shape']/Part")
            if member is None:
                raise ValueError(f"Native element has no persisted BRep: {id}")
            shape = Part.Shape()
            shape.importBrepFromString(read(member.get("file"), 100_000_000).decode(), False)
            row = expected[id]
            bb = shape.BoundBox
            bounds = [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]
            if shape.isNull() or not shape.isValid() or shape.Volume <= 0:
                raise ValueError(f"Invalid native shape: {id}")
            if (
                len(row["bounds_mm"]) != 6
                or not all(math.isfinite(v) for v in row["bounds_mm"])
                or not math.isfinite(row["volume_m3"])
            ):
                raise ValueError(f"Invalid build measurements: {id}")
            if (
                any(abs(a - b) > 1e-5 for a, b in zip(bounds, row["bounds_mm"], strict=True))
                or abs(shape.Volume / 1e9 - row["volume_m3"]) > 1e-7
            ):
                # FreeCAD 26.3 (OCC 8) bounds curved faces up to 3 mm differently from 1.1.
                import FreeCAD as App

                built, here = report.get("freecad_version"), ".".join(App.Version()[:3])
                hint = f" (built with FreeCAD {built}, read with {here}: build it again)"
                raise ValueError(
                    f"Persisted geometry differs from build report: {id}"
                    + (hint if built and built != here else "")
                )
            objects[id] = SimpleNamespace(Shape=shape)
    if set(objects) != set(expected):
        raise ValueError("Persisted native element inventory is incomplete")
    provenance = dict(
        build_id=report["build_id"],
        project_id=project["id"],
        project_revision=project["revision"],
        source_project_sha256=digest(project_path),
        source_fcstd_sha256=digest(native_path),
        source_report_sha256=digest(report_path),
    )
    return objects, project, report, provenance


def check_connections(objects, checks):
    """Check explicit pairs and sampled joint points; never silently ignore unknown IDs."""
    import FreeCAD as App
    import Part

    if set(checks) - {"pairs", "probes", "coverage", "components"}:
        raise ValueError("Unknown connection check category")
    result = []

    def tolerance(value):
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError("Check tolerances must be finite and non-negative")
        return value

    def shape(id):
        if id not in objects:
            raise ValueError(f"Unknown audit element: {id}")
        return objects[id].Shape

    for check in checks.get("components", []):
        if set(check) - {"id", "elements", "max_components", "tolerance_mm"}:
            raise ValueError("Unknown component check field")
        ids = check["elements"]
        maximum = check.get("max_components", 1)
        if (
            not isinstance(ids, list)
            or not ids
            or any(not isinstance(id, str) for id in ids)
            or len(set(ids)) != len(ids)
            or isinstance(maximum, bool)
            or not isinstance(maximum, int)
            or maximum < 1
        ):
            raise ValueError(
                "Component checks require distinct elements and a positive integer limit"
            )
        tol = tolerance(check.get("tolerance_mm", 0.01))
        solids = [(id, i, solid) for id in ids for i, solid in enumerate(shape(id).Solids)]
        if not solids:
            raise ValueError("Component check contains no solids")
        groups = []
        remaining = set(range(len(solids)))
        while remaining:
            frontier = [remaining.pop()]
            group = []
            while frontier:
                i = frontier.pop()
                group.append(
                    dict(
                        element=solids[i][0],
                        solid_index=solids[i][1],
                        volume_mm3=solids[i][2].Volume,
                    )
                )
                a = solids[i][2]
                for j in list(remaining):
                    b = solids[j][2]
                    ab, bb = a.BoundBox, b.BoundBox
                    if any(
                        getattr(ab, axis + "Min") > getattr(bb, axis + "Max") + tol
                        or getattr(bb, axis + "Min") > getattr(ab, axis + "Max") + tol
                        for axis in "XYZ"
                    ):
                        continue
                    if a.distToShape(b)[0] <= tol:
                        remaining.remove(j)
                        frontier.append(j)
            groups.append(group)
        result.append(
            dict(
                **check,
                component_count=len(groups),
                components=groups,
                passed=len(groups) <= maximum,
            )
        )
    for pair in checks.get("pairs", []):
        if set(pair) - {"a", "b", "max_gap_mm", "max_overlap_mm3"} or pair["a"] == pair["b"]:
            raise ValueError("Invalid audit pair")
        a, b = shape(pair["a"]), shape(pair["b"])
        max_overlap = tolerance(pair.get("max_overlap_mm3", 1))
        overlap = a.common(b).Volume if a.BoundBox.intersect(b.BoundBox) else 0
        row = dict(**pair, intersection_mm3=overlap, passed=overlap <= max_overlap)
        if "max_gap_mm" in pair:
            gap = a.distToShape(b)[0]
            row.update(gap_mm=gap, passed=row["passed"] and gap <= tolerance(pair["max_gap_mm"]))
        result.append(row)
    for probe in checks.get("probes", []):
        if (
            set(probe) - {"id", "targets", "points_mm", "tolerance_mm"}
            or not probe["targets"]
            or not probe["points_mm"]
        ):
            raise ValueError("Invalid coverage probe")
        target = Part.makeCompound([shape(id) for id in probe["targets"]])
        tol = tolerance(probe.get("tolerance_mm", 0.01))
        gaps = []
        for p in probe["points_mm"]:
            if len(p) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in p):
                raise ValueError("Probe points require three finite coordinates")
            gaps.append(Part.Vertex(App.Vector(*p)).distToShape(target)[0])
        result.append(
            dict(
                id=probe["id"],
                targets=probe["targets"],
                points_mm=probe["points_mm"],
                gaps_mm=gaps,
                passed=max(gaps) <= tol,
            )
        )
    for coverage in checks.get("coverage", []):
        if set(coverage) - {"id", "source", "targets", "axis", "position_mm", "max_uncovered_mm2"}:
            raise ValueError("Unknown surface coverage field")
        axis = coverage["axis"].upper()
        if axis not in ("X", "Y", "Z") or not coverage["targets"]:
            raise ValueError("Coverage requires a Cartesian plane and target solids")
        if coverage["source"] in coverage["targets"]:
            raise ValueError("A surface cannot verify its own coverage")
        position = coverage["position_mm"]
        if not isinstance(position, (int, float)) or not math.isfinite(position):
            raise ValueError("Coverage plane must be finite")
        faces = [
            face
            for face in shape(coverage["source"]).Faces
            if abs(getattr(face.BoundBox, axis + "Min") - position) < 1e-5
            and abs(getattr(face.BoundBox, axis + "Max") - position) < 1e-5
        ]
        target = Part.makeCompound([shape(id) for id in coverage["targets"]])
        uncovered = sum(face.cut(target).Area for face in faces)
        result.append(
            dict(
                **coverage,
                surface_area_mm2=sum(face.Area for face in faces),
                uncovered_mm2=uncovered,
                passed=bool(faces) and uncovered <= tolerance(coverage.get("max_uncovered_mm2", 1)),
            )
        )
    return dict(
        passed=bool(result) and all(r["passed"] for r in result),
        checks=result,
        scope="Only the listed solid groups, pairs, planar surfaces and sample points; other contacts and gaps remain unverified",
    )
