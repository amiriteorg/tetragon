"""The website's images from a build of the showcase block (scripts/showcase.py) and its
renders: the drawings as Tetragon draws them, without their sheets' borders and title blocks,
trimmed to their ink; and the street elevation drawn over the straight-on render, pixel for
pixel, for the page's comparison.

    python scripts/showcase_images.py BUILD_DIR ELEVATION_RENDER_REPORT OUT_DIR

Needs Google Chrome (headless) to draw the SVGs, and ImageMagick to trim them.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tetragon.sheet_composition import PAPER, content  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DRAWINGS = {"first": "plan", "aa": "section", "south": "elevation", "first_rcp": "rcp",
            "stair_callout": "callout"}  # fmt: skip
PIXELS_PER_MM = 6  # a drawing's paper millimetre on the page


def screenshot(svg, width, height, out):
    """Draw an SVG document in headless Chrome at width x height px."""
    with tempfile.TemporaryDirectory() as folder:
        page = Path(folder) / "page.html"
        page.write_text(
            "<!doctype html><html><head><style>html,body{margin:0;background:#fff}"
            f"svg{{display:block}}</style></head><body>{svg}</body></html>"
        )
        subprocess.run(
            [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
             f"--window-size={width},{height}", f"--screenshot={out}", page.as_uri()],
            check=True, capture_output=True,
        )  # fmt: skip


def drawing(svg, sheet, out):
    """A sheet's drawing without its border and title block, trimmed to its ink."""
    head, body = content(svg, sheet)
    width, height = PAPER[sheet.get("paper", "A3")]
    w, h = width * PIXELS_PER_MM, height * PIXELS_PER_MM
    screenshot(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {width} {height}">{head}{body}</svg>',
        w,
        h,
        out,
    )
    subprocess.run(
        ["magick", str(out), "-fuzz", "2%", "-trim", "+repage", "-bordercolor", "white",
         "-border", "5%", str(out)],
        check=True,
    )  # fmt: skip


def detail(svg, sheet, out, box, pixels_per_mm=20):
    """Part of a sheet's drawing at full resolution, so its line weights, poché and lettering
    can be read: the drawing at `pixels_per_mm`, trimmed to its ink, then cropped to `box`,
    (left, top, right, bottom) as shares of the trimmed drawing."""
    head, body = content(svg, sheet)
    width, height = PAPER[sheet.get("paper", "A3")]
    w, h = width * pixels_per_mm, height * pixels_per_mm
    screenshot(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {width} {height}">{head}{body}</svg>',
        w,
        h,
        out,
    )
    subprocess.run(["magick", str(out), "-fuzz", "2%", "-trim", "+repage", str(out)], check=True)
    size = subprocess.run(
        ["magick", "identify", "-format", "%w %h", str(out)], check=True, capture_output=True,
        text=True,
    ).stdout.split()  # fmt: skip
    tw, th = int(size[0]), int(size[1])
    left, top, right, bottom = box
    crop = f"{round((right - left) * tw)}x{round((bottom - top) * th)}+{round(left * tw)}+{round(top * th)}"
    subprocess.run(["magick", str(out), "-crop", crop, "+repage", str(out)], check=True)


def elevation_over_render(svg, sheet, report, out):
    """The street elevation drawn where the straight-on render shows the facade: the render's
    camera looks square at the facade from far off with a long lens, so a model metre on the
    facade is the same number of pixels everywhere (pixels / (distance * sensor / lens))."""
    head, body = content(svg, sheet)
    frame = re.search(r'data-view-frame="([^"]+)"', svg)
    left, top, scale, xmin, ymin = map(float, frame.group(1).split())
    options = report["options"]
    size = options["width"]
    (cx, cy, cz), (tx, ty, tz) = options["camera_location_m"], options["camera_target_m"]
    distance = ((tx - cx) ** 2 + (ty - cy) ** 2 + (tz - cz) ** 2) ** 0.5
    per_m = size / (distance * 36.0 / options["camera_lens_mm"])  # Blender's 36 mm sensor
    # Paper mm -> view mm (u across, v up) -> render px, as one SVG matrix.
    a = scale / 1000 * per_m
    e = size / 2 + ((xmin - left * scale) / 1000 - tx) * per_m
    f = size / 2 + ((ymin - top * scale) / 1000 + tz) * per_m
    screenshot(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 {size} {size}">{head}<rect width="{size}" height="{size}" fill="#fff"/>'
        f'<g transform="matrix({a} 0 0 {a} {e} {f})">{body}</g></svg>',
        size,
        size,
        out,
    )


def main():
    build, report, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    project = json.loads((build / "project.json").read_text())
    sheets = {d["id"]: d for d in project["drawings"]}
    for id, name in DRAWINGS.items():
        drawing((build / f"{id}.svg").read_text(), sheets[id], out / f"{name}.png")
    # The first floor plan at full resolution round the stair and the left flat's kitchen.
    detail((build / "first.svg").read_text(), sheets["first"], out / "plan-detail.png",
           (0.27, 0.12, 0.66, 0.6))  # fmt: skip
    elevation_over_render(
        (build / "south.svg").read_text(),
        sheets["south"],
        json.loads(report.read_text()),
        out / "elevation-drawing.png",
    )


if __name__ == "__main__":
    main()
