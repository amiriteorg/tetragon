"""A synthetic facade with the four Danish steel balcony presets, as they build them.

The first floor carries Frederiksberg (long tension rods, privacy screen), Nørrebro (short
rods), Vesterbro (long rods) and Østerbro (short rods) in front of balcony doors. Writes the
project JSON; `--build OUT` also builds it, adds balcony detail sheets, renders it and writes
PNGs to OUT (needs FreeCAD, and Blender for the renders).
"""

import argparse
import json
from pathlib import Path

from tetragon.families import instantiate
from tetragon.models import Project

LENGTH, DEPTH, THICK, STOREY = 16000, 8000, 480, 3000
BALCONIES = [
    ("frederiksberg", "long_tension_rod", "right"),
    ("norrebro", "short_tension_rod", "none"),
    ("vesterbro", "long_tension_rod", "none"),
    ("osterbro", "short_tension_rod", "none"),
]
STYLE = {
    "wall_color": "#e6dccb",
    "roof_color": "#8c5a45",
    "joinery_color": "#3d4843",
    "glass_color": "#c7d8d6",
    "accent_color": "#193d32",
    "surface_patterns": True,
    "glazing_shading": True,
    "show_scale_bar": True,
}


def showcase():
    storeys = [
        {"id": sid, "name": name, "elevation_mm": i * STOREY, "height_mm": STOREY}
        for i, (sid, name) in enumerate(
            (("ground", "Stue"), ("first", "1. sal"), ("second", "2. sal"))
        )
    ]
    elements = []
    corners = [(0, 0), (LENGTH, 0), (LENGTH, DEPTH), (0, DEPTH)]
    for storey in storeys:
        sid = storey["id"]
        for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1], strict=True)):
            elements.append(
                instantiate(
                    "masonry-480",
                    id=f"{sid}_wall_{i}",
                    storey=sid,
                    start=list(a),
                    end=list(b),
                    height_mm=STOREY,
                    role="exterior",
                    material="Yellow facing brick masonry",
                )
            )
        for n in range(4):
            centre = 2000 + 4000 * n
            if sid == "first":
                elements.append(
                    instantiate(
                        "unikfunkis-tap48-balcony-door",
                        id=f"first_door_{n}",
                        storey=sid,
                        host="first_wall_0",
                        offset_mm=centre - 745,
                        sill_mm=0,
                    )
                )
            else:
                elements.append(
                    instantiate(
                        "dk-two-fag-small-pane",
                        id=f"{sid}_window_{n}",
                        storey=sid,
                        host=f"{sid}_wall_0",
                        offset_mm=centre - 594,
                        sill_mm=900,
                    )
                )
    for n, (style, mounting, screen) in enumerate(BALCONIES):
        right = 3500 + 4000 * n  # rotated 180°: the origin is the balcony's east end
        elements.append(
            instantiate(
                f"danish-steel-balcony-{style}",
                id=f"balcony_{style}",
                name=f"{style.title()} · {mounting.replace('_', ' ')}",
                storey="first",
                origin=[right, -THICK / 2],
                rotation_deg=180,
                mounting=mounting,
                screen_side=screen,
            )
        )
    elements.append(
        {
            "id": "roof",
            "kind": "roof",
            "storey": "second",
            "material": "Slate roof",
            "origin": [0, 0],
            "length_mm": LENGTH,
            "width_mm": DEPTH,
            "eaves_mm": STOREY,
            "pitch_deg": 40,
            "roof_type": "gable",
            "thickness_mm": 200,
            "overhang_mm": 400,
        }
    )
    common = {"detail": "architectural", "paper": "A3", "presentation": STYLE}
    return Project.model_validate(
        {
            "id": "balcony-showcase",
            "name": "Tetragon · Danish steel balconies",
            "storeys": storeys,
            "elements": elements,
            "drawings": [
                {
                    **common,
                    "id": "facade_100",
                    "title": "Facade · four railing types, tension rods and screen",
                    "kind": "elevation",
                    "axis": "y",
                    "direction": -1,
                    "scale": 100,
                },
                {
                    **common,
                    "id": "facade_150",
                    "title": "Facade · 1:150",
                    "kind": "elevation",
                    "axis": "y",
                    "direction": -1,
                    "scale": 150,
                },
                {
                    **common,
                    "id": "balconies_50",
                    "title": "Four balconies · 1:50",
                    "kind": "elevation",
                    "axis": "y",
                    "direction": -1,
                    "scale": 50,
                    "element_ids": [
                        e["id"]
                        for e in elements
                        if e["id"] in ("first_wall_0", "second_wall_0")
                        or e.get("host") in ("first_wall_0", "second_wall_0")
                        or e["kind"] == "balcony"
                    ],
                },
                {
                    **common,
                    "id": "first_plan",
                    "title": "1. sal · plan +1.0 m",
                    "kind": "plan",
                    "axis": "z",
                    "position_mm": STOREY + 1000,
                    "scale": 100,
                },
            ],
            "notes": "Synthetic showcase of the Danish steel balcony presets. Facade, "
            "openings and sizes are invented; anchorage, rod sizes and loads are not designed.",
        }
    )


def build_all(out):
    """Load, add detail sheets, build, render and rasterise into `out` (a fresh workspace)."""
    import shutil

    import pymupdf

    from tetragon.config import Settings
    from tetragon.service import Tetragon

    out.mkdir(parents=True, exist_ok=True)
    workspace = out / "workspace"
    shutil.rmtree(workspace, ignore_errors=True)
    service = Tetragon(Settings(workspace=workspace))
    project = service.workspace.save(showcase())
    for id in ("balcony_frederiksberg", "balcony_norrebro"):
        project = service.balcony_sheets(project.id, project.revision, id, 20)
    report = service.build(project.id, ["fcstd", "svg", "pdf", "mesh"])
    (out / "build-report.json").write_text(json.dumps(report, indent=1, default=str))
    for pdf in sorted(Path(report["directory"]).glob("*.pdf")):
        document = pymupdf.open(pdf)
        for number, page in enumerate(document):
            name = pdf.stem if len(document) == 1 else f"{pdf.stem}-{number + 1}"
            page.get_pixmap(dpi=150).save(out / f"{name}.png")
    renders = {
        # The garden view looks from -y, where this facade faces; "street" looks from +y.
        "render-facade": {
            "view": "garden",
            "context": "street",
            "metal_finish": "galvanised",
            "frame_building": True,
        },
        "render-detail-west": {
            "view": "detail",
            "context": "street",
            "metal_finish": "galvanised",
            "frame_element_ids": ["balcony_frederiksberg", "balcony_norrebro"],
        },
        "render-detail-east": {
            "view": "detail",
            "context": "street",
            "metal_finish": "galvanised",
            "frame_element_ids": ["balcony_vesterbro", "balcony_osterbro"],
        },
    }
    for name, options in renders.items():
        result = service.render(
            project.id,
            report["build_id"],
            {"width": 1600, "height": 1000, "samples": 64, "surface_detail": True, **options},
        )
        shutil.copy(result["image"], out / f"{name}.png")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Project JSON path")
    parser.add_argument("--build", type=Path, help="Build, render and rasterise into this folder")
    args = parser.parse_args()
    args.output.write_text(showcase().model_dump_json(indent=2) + "\n")
    print(args.output)
    if args.build:
        print(json.dumps(build_all(args.build)["warnings"], indent=1))
