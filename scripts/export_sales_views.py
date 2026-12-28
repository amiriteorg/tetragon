"""Export unframed sales views from an immutable build, using FreeCAD's Python runtime.

The source model and its technical sheets are never saved or modified. The views' palette comes
from the client profile (tetragon.client_profile) unless --use-project-style keeps the project's.
"""

import argparse
import copy
import functools
import hashlib
import json
import re
import tempfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def exact_measure(annotation):
    """Levels and dimensions without the Ca. flag print exact values."""
    return annotation["kind"] == "level" or (
        annotation["kind"] == "dimension" and not annotation.get("approximate", False)
    )


def unframe(svg, label_backing=True):
    """Strip the sheet frame for a sales page. `label_backing=False` (elevations) gives
    dimension labels a translucent veil instead of the opaque box, which hid the window and
    door heads below; the veil keeps the text legible on dark brick."""
    namespace = "http://www.w3.org/2000/svg"
    ET.register_namespace("", namespace)
    root = ET.fromstring(svg)
    # The paper starts at the viewBox origin. Positioned white rectangles also
    # occur at the root for roof pitches and must survive on dark fills.
    frame = (root.get("viewBox") or "").split()

    def paper(rect):
        if len(frame) != 4:
            return rect.get("x") is None and rect.get("y") is None
        bounds = [rect.get(key, "0") for key in ("x", "y", "width", "height")]
        try:
            return all(float(a) == float(b) for a, b in zip(bounds, frame, strict=True))
        except ValueError:
            return bounds == ["0", "0", "100%", "100%"]

    for parent in root.iter():
        for child in list(parent):
            if child.get("class") == "annotation-street":
                child.set("text-anchor", "middle")
            if (
                child.get("class") in ("presentation-frame", "annotation-party_line")
                or (
                    child.get("class") in ("door-swing", "door-leaf")
                    and child.get("data-host-role") == "interior"
                )
                or (
                    parent is root
                    and child.tag == "{" + namespace + "}rect"
                    and child.get("fill") == "white"
                    and paper(child)
                )
            ):
                parent.remove(child)
            elif child.get("class") == "room-label" or (
                child.tag == "{" + namespace + "}text"
                and child.get("paint-order") == "stroke"
                and child.get("stroke-width") == "1"
                and re.fullmatch(r"(?:Ca\. )?\d+", child.text or "")
            ):
                # Qt SVG does not reliably paint the requested text halo behind
                # the glyphs. Use a real white backing, keeping the measured value.
                room_label = child.get("class") == "room-label"
                size = float(child.get("font-size", "2.5")) if room_label else 2.5
                child.set("font-size", str(size))
                child.set("stroke", "none")
                veil = not (room_label or label_backing)
                x, y = float(child.get("x")), float(child.get("y"))
                width = len(child.text) * size * 0.65 + 1.2
                backing = ET.Element(
                    "{" + namespace + "}rect",
                    {
                        "class": "dimension-label-veil"
                        if veil
                        else "room-label-backing"
                        if room_label
                        else "dimension-label-backing",
                        "x": str(x - width / 2),
                        "y": str(y - size - 0.2),
                        "width": str(width),
                        "height": str(size + 0.7),
                        "fill": "white",
                        "stroke": "none",
                        "transform": child.get("transform", ""),
                    },
                )
                if veil:
                    # A flat fill opacity, which Qt's PDF writer keeps (it drops gradient ones).
                    backing.set("fill-opacity", ".7")
                    backing.set("rx", ".6")
                parent.insert(list(parent).index(child), backing)
    return ET.tostring(root, encoding="unicode")


def light_plan(svg):
    """Reference-style wall cuts: the envelope white with its hatch, partitions solid light
    grey as in the client's reference plans. Every path, dimension and party line is retained."""
    root = ET.fromstring(svg)
    for node in root.iter():
        # The light window symbol (frame, glass) keeps its own hairline weights.
        if node.get("class") == "cut" and not node.get("data-role"):
            interior = node.get("data-wall-class") == "interior"
            node.set("fill", "#c4c6c2" if interior else "#ffffff")
            node.set("stroke-width", ".25")
        elif node.get("class") == "material-hatch":
            node.set("stroke", "#aaaaaa")
            node.set("stroke-width", ".10")
    return ET.tostring(root, encoding="unicode")


def check_drawings(project):
    """The sales drawings of a build snapshot, checked before any is drawn."""
    drawings = []
    for original in project["drawings"]:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", original["id"]):
            raise ValueError("Invalid drawing ID in build snapshot")
        if original["kind"] not in ("plan", "elevation", "section"):
            continue
        if original.get("detail") != "architectural":
            raise ValueError("Sales views require architectural drawing definitions")
        drawings.append(original)
    return drawings


def export_view(original, objects, project, args, source, stage):
    """Write one sales view (SVG and PDF) into `stage`; return its manifest entry."""
    from tetragon.balcony_documentation import dimension_annotations
    from tetragon.drawings import drawing_svg
    from tetragon.native_sheets import write_pdf
    from tetragon.sales_vectors import model_origin

    drawing = copy.deepcopy(original)
    drawing.update(paper="A3", show_sill_heights=False)
    if args.approximate_only:
        drawing["show_room_areas"] = False
    detail = bool(drawing.get("element_ids"))
    if not detail and not args.keep_scales:
        drawing["scale"] = (
            args.section_scale if drawing["kind"] == "section" else args.overview_scale
        )
    notes = [a["text"] for a in drawing["annotations"] if a["space"] == "paper"]
    drawing["annotations"] = [
        a
        for a in drawing["annotations"]
        if a["space"] == "model" and not (args.approximate_only and exact_measure(a))
    ]
    for annotation in drawing["annotations"]:
        if annotation["kind"] == "street":
            annotation["font_mm"] = 2.5
    style = drawing.get("presentation") or {}
    style.update(
        show_dimensions=False,
        show_opening_tags=False,
        show_levels=drawing["kind"] == "section" and not args.approximate_only,
        show_scale_bar=False,
        floor_patterns=False,
        glazing_shading=True,
        surface_patterns=True,
        **args.palette,
    )
    if args.use_project_style:
        for key in (
            "wall_color",
            "roof_color",
            "joinery_color",
            "glass_color",
            "accent_color",
            "surface_patterns",
            "glazing_shading",
        ):
            if key in (original.get("presentation") or {}):
                style[key] = original["presentation"][key]
    drawing["presentation"] = style
    selected = {
        id: obj
        for id, obj in objects.items()
        if drawing.get("element_ids") is None or id in drawing["element_ids"]
    }
    # Separate generated paper callouts from geometry before composing A4.
    # The same dimension generator remains the source of measured lengths.
    if drawing.get("show_balcony_dimensions") and len(selected) == 1:
        levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
        for element in project["elements"]:
            if element["id"] in selected and element["kind"] == "balcony":
                for annotation in dimension_annotations(
                    element, levels[element["storey"]], drawing, len(selected) == 1
                ):
                    if annotation["space"] == "paper":
                        notes.append(annotation["text"])
                    else:
                        drawing["annotations"].append(annotation)
        drawing["show_balcony_dimensions"] = False
    source_svg = source / (drawing["id"] + ".svg")
    if args.saved_vectors:
        from tetragon.sales_vectors import saved_sales_svg

        if not source_svg.resolve().is_relative_to(source.resolve()):
            raise ValueError("Saved SVG escapes the immutable build")
        svg, notes = saved_sales_svg(
            source_svg.read_text(),
            original,
            project,
            functools.partial(unframe, label_backing=original["kind"] != "elevation"),
        )
        drawing = original
    else:
        from tetragon.sales_vectors import mark_room_labels

        svg = unframe(
            mark_room_labels(
                drawing_svg(selected, drawing, project["name"], project), drawing, project
            ),
            label_backing=drawing["kind"] != "elevation",
        )
    if args.light_plans and drawing["kind"] == "plan" and not detail:
        svg = light_plan(svg)
    name = drawing["id"]
    (stage / (name + ".svg")).write_text(svg)
    pdf = stage / (name + ".pdf")
    write_pdf([(drawing, None, SimpleNamespace(Symbol=svg))], pdf, drawing["title"])
    return dict(
        id=name,
        kind=drawing["kind"],
        title=drawing["title"],
        scale=drawing["scale"],
        detail=detail,
        file=pdf.name,
        sha256=digest(pdf),
        notes=notes,
        source_overlay=bool(drawing.get("source_overlay")),
        **({"source_svg_sha256": digest(source_svg)} if args.saved_vectors else {}),
        party_lines=sum(a["kind"] == "party_line" for a in drawing["annotations"]),
        model_origin=model_origin(svg),
    )


_BUILD = {}


def _load_build(source, project, report):
    """Worker initializer: the build's shapes, read and checked as the parent would."""
    _BUILD.update(objects=load_build(Path(source), project, report), project=project)


def _export(task):
    original, args, source, stage = task
    return export_view(
        original, _BUILD["objects"], _BUILD["project"], args, Path(source), Path(stage)
    )


def load_build(source, project, report):
    """The build's shapes, read only from its persisted BReps and checked against its report."""
    from tetragon.freecad_native import bootstrap

    bootstrap()
    from tetragon.native_audit import read_build_shapes

    objects, native_project, native_report, _ = read_build_shapes(source)
    if native_project != project or any(
        native_report[k] != report[k] for k in ("build_id", "project_revision", "element_count")
    ):
        raise ValueError("Build report differs from the immutable native snapshot")
    return objects


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--light-plans",
        action="store_true",
        help="White wall cuts with fine grey hatching; geometry and annotations retained",
    )
    parser.add_argument("build_report", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--overview-scale", type=int, default=100)
    parser.add_argument("--section-scale", type=int, default=75)
    parser.add_argument("--keep-scales", action="store_true")
    parser.add_argument("--use-project-style", action="store_true")
    parser.add_argument(
        "--profile",
        type=Path,
        help="Client profile JSON for the palette (default: $TETRAGON_PROFILE, else "
        "~/.config/tetragon/profile.json, else Tetragon's neutral profile)",
    )
    parser.add_argument(
        "--saved-vectors",
        action="store_true",
        help="Reuse immutable sheet vectors; requires --keep-scales",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="Worker processes, one view each; the views are the same as with one",
    )
    parser.add_argument(
        "--approximate-only",
        action="store_true",
        help="Visual sales material: drop exact dimensions, levels and room areas; keep Ca. dimensions",
    )
    args = parser.parse_args()
    from tetragon import client_profile

    args.palette = client_profile.load(args.profile)["sales_views"]
    if args.saved_vectors and not args.keep_scales:
        raise ValueError(
            "Saved vectors require --keep-scales; rescaling would change source geometry"
        )
    if args.saved_vectors and args.approximate_only:
        raise ValueError("Saved vectors keep their baked dimensions; use native projection")
    if args.output.exists():
        raise ValueError("View pack already exists; use a new output directory")
    if not all(1 <= s <= 1000 for s in (args.overview_scale, args.section_scale)):
        raise ValueError("Scale denominators must be between 1 and 1000")
    report = json.loads(args.build_report.read_text())
    source = Path(report["directory"])
    if args.output.resolve().is_relative_to(source.resolve()):
        raise ValueError("Sales output must be outside the immutable build")
    project = json.loads((source / "project.json").read_text())
    if project["revision"] != report["project_revision"]:
        raise ValueError("Build report revision differs from its project snapshot")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    drawings = check_drawings(project)
    with tempfile.TemporaryDirectory(prefix=".sales-views-", dir=args.output.parent) as temp:
        stage = Path(temp)
        if args.jobs > 1 and len(drawings) > 1:
            # One view per task; each worker reads and checks the build itself.
            with ProcessPoolExecutor(
                max_workers=min(args.jobs, len(drawings)),
                mp_context=get_context("spawn"),
                initializer=_load_build,
                initargs=(str(source), project, report),
            ) as pool:
                entries = list(
                    pool.map(_export, [(d, args, str(source), str(stage)) for d in drawings])
                )
        else:
            objects = load_build(source, project, report)
            entries = [export_view(d, objects, project, args, source, stage) for d in drawings]
        manifest = dict(
            schema_version=1,
            project_id=project["id"],
            build_id=report["build_id"],
            project_revision=project["revision"],
            source_project_sha256=digest(source / "project.json"),
            source_fcstd_sha256=digest(source / "building.FCStd"),
            views=entries,
            status="Sales graphics derived from the named build; source geometry unchanged",
            method="saved_vectors" if args.saved_vectors else "native_projection",
            light_plans=args.light_plans,
            approximate_only=args.approximate_only,
        )
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
        stage.rename(args.output)
    print(
        json.dumps(
            dict(
                directory=str(args.output.resolve()),
                views=len(entries),
                build_id=report["build_id"],
            )
        )
    )


if __name__ == "__main__":
    main()
