"""Private FreeCAD worker entry point; receives filenames, never executable source."""

import json
import sys
import time
from pathlib import Path


def compose_sheets(project, pages, output, formats, exports):
    """Each sheet of several views (tetragon.sheet_composition) as sheet-<id>.svg and .pdf."""
    from types import SimpleNamespace

    from tetragon.native_sheets import write_pdf
    from tetragon.sheet_composition import compose, ink_box

    drawings = {d["id"]: d for d in project["drawings"]}
    svgs = {d["id"]: view.Symbol for d, _, view in pages}
    boxes, report = {}, []
    for sheet in project["sheets"]:
        for view in sheet["views"]:
            if view["drawing"] not in boxes:
                boxes[view["drawing"]] = ink_box(svgs[view["drawing"]], drawings[view["drawing"]])
        svg = compose(sheet, drawings, svgs, boxes, project)
        name = f"sheet-{sheet['id']}"
        if "svg" in formats:
            (output / f"{name}.svg").write_text(svg)
            exports.append(f"{name}.svg")
        if "pdf" in formats:
            page = {"paper": sheet["paper"], "title": sheet["name"]}
            write_pdf([(page, None, SimpleNamespace(Symbol=svg))], output / f"{name}.pdf",
                      f"{sheet['number']} - {sheet['name']}")  # fmt: skip
            exports.append(f"{name}.pdf")
        report.append({"sheet_id": sheet["id"], "number": sheet["number"],
                       "views": [v["drawing"] for v in sheet["views"]]})  # fmt: skip
    return report


def main():
    from tetragon.freecad_native import bootstrap

    App = bootstrap()
    from tetragon import phasing
    from tetragon.freecad_native import build_document
    from tetragon.subtasks import Parts, RoomAudit, Sheets

    request_path, result_path = map(Path, sys.argv[1:3])
    request = json.loads(request_path.read_text())
    project = request["project"]
    # The model built, exported and audited is the proposal: every element not demolished
    # (tetragon.phasing). Views draw from the whole project, by their phase.
    model = phasing.proposal(project)
    output = request_path.parent
    doc = stood = parts = None
    # Where a build's time goes, stage by stage (the report's timings_s): the speed audit's
    # measure (docs/quality-and-speed.md).
    timings, started = {}, time.monotonic()

    def lap(name, since):
        timings[name] = round(time.monotonic() - since, 2)
        return time.monotonic()

    try:
        # The room audit and the sheets run in processes of their own (see tetragon.subtasks).
        parts = Parts(output)
        rooms = RoomAudit(parts, request_path)
        mark = time.monotonic()
        doc, objects, report = build_document(model)
        mark = lap("model", mark)
        report["room_audit"] = rooms.audit(model)
        mark = lap("room_audit", mark)
        exports = []
        doc.recompute()
        fcstd = output / "building.FCStd"
        doc.saveAs(str(fcstd))
        exports.append(fcstd.name)
        mark = lap("save", mark)
        sheets = existing = None
        if set(request["formats"]) & {"svg", "pdf", "dxf"}:
            if any(phasing.needs_existing(project, d) for d in project["drawings"]):
                # The building as it stood, for the views that draw from it: built on its
                # own, as a new door cuts an existing wall only in the proposal.
                try:
                    stood, existing, stood_report = build_document(
                        phasing.state(project, "existing")
                    )
                except Exception as error:
                    raise ValueError(
                        f"The building as it stood (existing phase): {error}"
                    ) from error
                report["existing_phase"] = {
                    "elements": len(existing),
                    "valid": stood_report["valid"],
                }
                mark = lap("existing_phase", mark)
            sheets = Sheets(parts, objects, project, "pdf" in request["formats"], existing)
        if "mesh" in request["formats"]:
            from tetragon.render_mesh import export_mesh

            report["render_mesh"] = export_mesh(objects, model, output / "render-mesh.json")
            exports.append("render-mesh.json")
            mark = lap("mesh", mark)
        if "step" in request["formats"]:
            import Part

            Part.export(list(objects.values()), str(output / "building.step"))
            exports.append("building.step")
            mark = lap("step", mark)
        if "ifc" in request["formats"]:
            from tetragon.ifc_export import export_ifc

            report["ifc"] = export_ifc(
                doc, objects, model, output / "building.ifc", phasing.phased(project)
            )
            if not sheets:
                doc.save()  # Persist the stable IFC identities; the sheets' save does otherwise.
            exports.append("building.ifc")
            mark = lap("ifc", mark)
        if set(request["formats"]) & {"svg", "pdf", "dxf"}:
            from tetragon.native_sheets import create_pages, write_pdf

            drawn = sheets.wait()  # the views drawn in their own processes, in parallel
            mark = lap("views", mark)
            timings["views_each"] = dict(sheets.seconds)
            pages = create_pages(doc, objects, project, output, drawn)
            report["sheets"] = [
                {
                    "drawing_id": d["id"],
                    "sheet_number": d.get("sheet_number", ""),
                    "page_object": p.Name,
                    "view_object": v.Name,
                    "paper": d["paper"],
                    "scale": d["scale"],
                }
                for d, p, v in pages
            ]
            report["warnings"] = [
                f"{d['id']}: its cut plane meets nothing (the storey's walls end below it, as "
                "under a low roof); drawn from above"
                for d, _p, v in pages
                if 'data-nothing-cut="1"' in v.Symbol
            ]
            for drawing, page, view in pages:
                name = drawing["id"] + ".svg"
                if "svg" in request["formats"]:
                    (output / name).write_text(view.Symbol)
                    exports.append(name)
                if "pdf" in request["formats"]:
                    name = drawing["id"] + ".pdf"
                    if not sheets.place_page(view, output / name):
                        write_pdf([(drawing, page, view)], output / name, drawing["title"])
                    exports.append(name)
                if "dxf" in request["formats"]:
                    # Revit's Export › CAD Formats › DXF: the view at full size (tetragon.dxf).
                    from tetragon import dxf

                    name = drawing["id"] + ".dxf"
                    dxf.write(output / name, dxf.drawing_dxf(view.Symbol, drawing, project))
                    exports.append(name)
            if "pdf" in request["formats"] and pages:
                if not sheets.place_set(pages, output / "drawing-set.pdf"):
                    write_pdf(pages, output / "drawing-set.pdf", project["name"])
                exports.append("drawing-set.pdf")
            mark = lap("pages", mark)
            if project.get("sheets") and set(request["formats"]) & {"svg", "pdf"}:
                # Sheets of several views: pages of their own, from the views' sheets above.
                report["composed_sheets"] = compose_sheets(
                    project, pages, output, request["formats"], exports
                )
                mark = lap("composed_sheets", mark)
            doc.save()
        timings["total"] = round(time.monotonic() - started, 2)
        report.update(
            {
                "timings_s": timings,
                "freecad_version": ".".join(App.Version()[:3]),
                "exports": exports,
                "project_revision": project["revision"],
            }
        )
        result_path.write_text(json.dumps({"ok": True, "report": report}, indent=2))
    except Exception as exc:
        import traceback

        traceback.print_exc(file=sys.stderr)
        result_path.write_text(
            json.dumps({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
        )
        return 1
    finally:
        if sheets:
            try:
                sheets.close()
            except Exception:
                pass
        if parts:
            try:
                parts.close()
            except Exception:
                pass
        if stood:
            try:
                App.closeDocument(stood.Name)
            except Exception:
                pass
        if doc:
            try:
                App.closeDocument(doc.Name)
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
