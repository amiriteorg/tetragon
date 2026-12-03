"""Draw an immutable build's technical sheets again with the current drawing code.

Run with FreeCAD's Python. The build is never modified: its persisted shapes and project
snapshot are checked against the build report, and every sheet is drawn outside it exactly as
the build worker draws it. `--revision-label` and `--issue-date` reissue the sheets under a new
title-block issue; the model revision printed on each sheet stays the build's own.
"""

import argparse
import copy
import hashlib
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest():
    """One hash over the drawing code (the tetragon package) that drew these sheets."""
    import tetragon

    package = Path(tetragon.__file__).resolve().parent
    combined = hashlib.sha256()
    for path in sorted(package.rglob("*.py")):
        combined.update(path.relative_to(package).as_posix().encode() + b"\0")
        combined.update(path.read_bytes() + b"\0")
    return combined.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_report", type=Path)
    parser.add_argument("output", type=Path)
    # The project schema's own limits for these drawing fields.
    parser.add_argument("--revision-label", help="Title-block issue, e.g. P06 (at most 20)")
    parser.add_argument("--issue-date", help="Title-block issue date (at most 30 characters)")
    args = parser.parse_args()
    for value, limit, name in ((args.revision_label, 20, "label"), (args.issue_date, 30, "date")):
        if value is not None and (len(value) > limit or not value.isprintable()):
            raise ValueError(f"Revision {name} must be printable and at most {limit} characters")
    if args.output.exists():
        raise ValueError("Sheet set already exists; use a new output directory")
    report = json.loads(args.build_report.read_text())
    source = Path(report["directory"])
    if args.output.resolve().is_relative_to(source.resolve()):
        raise ValueError("Sheet output must be outside the immutable build")
    project = json.loads((source / "project.json").read_text())
    if project["revision"] != report["project_revision"]:
        raise ValueError("Build report revision differs from its project snapshot")
    if any(d.get("source_overlay") for d in project["drawings"]):
        # The registered source plan is staged from the workspace only at build time.
        raise ValueError("Sheets with a source overlay must be rebuilt from the workspace")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    from tetragon.freecad_native import bootstrap

    bootstrap()
    from tetragon.drawings import drawing_svg
    from tetragon.native_audit import read_build_shapes
    from tetragon.native_sheets import write_pdf

    objects, native_project, native_report, _ = read_build_shapes(source)
    if native_project != project or any(
        native_report[k] != report[k] for k in ("build_id", "project_revision", "element_count")
    ):
        raise ValueError("Build report differs from the immutable native snapshot")
    with tempfile.TemporaryDirectory(prefix=".sheets-", dir=args.output.parent) as temp:
        stage = Path(temp)
        pages, entries = [], []
        for original in project["drawings"]:
            drawing = copy.deepcopy(original)
            if args.revision_label is not None:
                drawing["revision_label"] = args.revision_label
            if args.issue_date is not None:
                drawing["issue_date"] = args.issue_date
            selected = {
                id: obj
                for id, obj in objects.items()
                if drawing.get("element_ids") is None or id in drawing["element_ids"]
            }
            svg = drawing_svg(selected, drawing, project["name"], project)
            view = SimpleNamespace(Symbol=svg)
            name = drawing["id"]
            (stage / (name + ".svg")).write_text(svg)
            write_pdf([(drawing, None, view)], stage / (name + ".pdf"), drawing["title"])
            pages.append((drawing, None, view))
            built = source / (name + ".svg")
            entries.append(
                dict(
                    id=name,
                    sheet_number=drawing.get("sheet_number", ""),
                    title=drawing["title"],
                    kind=drawing["kind"],
                    paper=drawing["paper"],
                    scale=drawing["scale"],
                    file=name + ".pdf",
                    sha256=digest(stage / (name + ".pdf")),
                    svg_sha256=digest(stage / (name + ".svg")),
                    # Without an issue override, equal hashes mean the drawing code is unchanged.
                    build_svg_sha256=digest(built) if built.is_file() else None,
                )
            )
        if pages:
            write_pdf(pages, stage / "drawing-set.pdf", project["name"])
        manifest = dict(
            schema_version=1,
            project_id=project["id"],
            build_id=report["build_id"],
            project_revision=project["revision"],
            source_project_sha256=digest(source / "project.json"),
            source_fcstd_sha256=digest(source / "building.FCStd"),
            tetragon_source_sha256=source_digest(),
            revision_label=args.revision_label,
            issue_date=args.issue_date,
            sheets=entries,
            drawing_set="drawing-set.pdf" if pages else None,
            drawing_set_sha256=digest(stage / "drawing-set.pdf") if pages else None,
            status="Technical sheets drawn again from the named build; source geometry unchanged",
        )
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
        stage.rename(args.output)
    print(json.dumps(dict(directory=str(args.output.resolve()), sheets=len(entries))))


if __name__ == "__main__":
    main()
