"""Private FreeCAD worker entry point; receives filenames, never executable source."""

import json
import sys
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
    from tetragon.freecad_native import build_document
    from tetragon.subtasks import Parts, RoomAudit, Sheets

    request_path, result_path = map(Path, sys.argv[1:3])
    request = json.loads(request_path.read_text())
    project = request["project"]
    output = request_path.parent
    doc = parts = None
    try:
        # The room audit and the sheets run in processes of their own (see tetragon.subtasks).
        parts = Parts(output)
        rooms = RoomAudit(parts, request_path)
        doc, objects, report = build_document(project)
        report["room_audit"] = rooms.audit(project)
        exports = []
        doc.recompute()
        fcstd = output / "building.FCStd"
        doc.saveAs(str(fcstd))
        exports.append(fcstd.name)
        sheets = None
        if set(request["formats"]) & {"svg", "pdf"}:
            sheets = Sheets(parts, objects, project, "pdf" in request["formats"])
        if "mesh" in request["formats"]:
            from tetragon.render_mesh import export_mesh

            report["render_mesh"] = export_mesh(objects, project, output / "render-mesh.json")
            exports.append("render-mesh.json")
        if "step" in request["formats"]:
            import Part

            Part.export(list(objects.values()), str(output / "building.step"))
            exports.append("building.step")
        if "ifc" in request["formats"]:
            from tetragon.ifc_export import export_ifc

            report["ifc"] = export_ifc(doc, objects, project, output / "building.ifc")
            if not sheets:
                doc.save()  # Persist the stable IFC identities; the sheets' save does otherwise.
            exports.append("building.ifc")
        if set(request["formats"]) & {"svg", "pdf"}:
            from tetragon.native_sheets import create_pages, write_pdf

            pages = create_pages(doc, objects, project, output, sheets.wait())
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
            if "pdf" in request["formats"] and pages:
                if not sheets.place_set(pages, output / "drawing-set.pdf"):
                    write_pdf(pages, output / "drawing-set.pdf", project["name"])
                exports.append("drawing-set.pdf")
            if project.get("sheets"):
                # Sheets of several views: pages of their own, from the views' sheets above.
                report["composed_sheets"] = compose_sheets(
                    project, pages, output, request["formats"], exports
                )
            doc.save()
        report.update(
            {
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
        if parts:
            parts.close()
        if doc:
            App.closeDocument(doc.Name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
