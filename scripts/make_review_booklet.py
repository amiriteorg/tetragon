"""Assemble revision-matched rendered views and native sheets. Requires PyMuPDF."""

import argparse
import json
from pathlib import Path

import pymupdf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_report", type=Path)
    parser.add_argument("render_reports", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = json.loads(args.build_report.read_text())
    directory = Path(report["directory"])
    project = json.loads((directory / "project.json").read_text())
    document = pymupdf.open()
    labels = {
        "garden": "Boligblok med altaner",
        "street": "Ankomst og gadefacade",
        "detail": "Altaner, materialer og detaljer",
        "axonometric": "Bygningens sammenhæng",
    }
    for file in args.render_reports:
        render = json.loads(file.read_text())
        if (
            render["build_id"] != report["build_id"]
            or render["project_revision"] != report["project_revision"]
        ):
            raise ValueError(
                "Render and sheet build must match exactly; do not mix stale revisions"
            )
        page = document.new_page(width=841.89, height=595.28)
        page.draw_rect(page.rect, color=None, fill=(0.025, 0.16, 0.12))
        title = labels[render["options"]["view"]]
        page.insert_text((24, 35), title, fontsize=21, color=(1, 1, 1))
        page.insert_text((735, 35), "TETRAGON", fontsize=12, color=(1, 1, 1))
        page.insert_text(
            (24, 55),
            "Syntetisk boligstudie / geometri fra FreeCAD / illustrative materialer og beplantning",
            fontsize=8,
            color=(0.75, 0.83, 0.77),
        )
        page.insert_image(pymupdf.Rect(24, 72, 817.89, 568), filename=render["image"])
        page.insert_text(
            (24, 585),
            f"Modelrevision {report['project_revision']} | Cycles | Ikke opmålt / ikke til udførelse",
            fontsize=7,
            color=(0.8, 0.86, 0.81),
        )
    source = pymupdf.open(directory / "drawing-set.pdf")
    # The rendered views replace the old axonometric cover; technical page size/scale is retained.
    for index, drawing in enumerate(project["drawings"]):
        if drawing["kind"] != "axonometric":
            document.insert_pdf(source, from_page=index, to_page=index)
    document.set_metadata(
        {
            "title": project["name"] + " - visual review",
            "author": "Tetragon",
            "subject": "Illustrative design study; native technical sheet scales retained",
        }
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    document.save(args.output, garbage=4, deflate=True)
    print(
        json.dumps(
            {
                "output": str(args.output.resolve()),
                "pages": len(document),
                "build_id": report["build_id"],
            }
        )
    )


if __name__ == "__main__":
    main()
