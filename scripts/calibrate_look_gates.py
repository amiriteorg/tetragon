"""Calibrate the look gates (tetragon.look_gates) on reference photographs.

The gates' bands were drafts set after four renders. This measures real photographs with the
very metric code a render is measured with (blender_worker.image_metrics, run in Blender on
each image read as the worker reads render.png) and proposes each frame gate's band from what
the photographs span, so "photoreal" means "measures like a photograph of the kind".

Reference sets, each a folder of JPEGs with a sources.json naming every photo's origin:

  aerial   Skråfoto obliques (Dataforsyningen, open data): for each benchmark site
           (scripts/benchmark_addresses.SITES), buildings drawn at random and the newest
           oblique of each, cropped to `--size-m` round it.
  street   Daylight facade photographs from Wikimedia Commons categories (freely licensed;
           the licence and author of each are recorded).
  overcast, blue-hour
           The same from Commons' overcast and blue-hour categories of north European
           cities (OVERCAST_CATEGORIES, BLUE_HOUR_CATEGORIES).

Usage (from the repository root; the aerial set needs Tetragon's Dataforsyningen and
Datafordeler credentials, the measuring step Blender):

  uv run python scripts/calibrate_look_gates.py aerial --per-site 8 --seed 1 --out REF/aerial_oblique
  uv run python scripts/calibrate_look_gates.py street --out REF/daylight_street
  uv run python scripts/calibrate_look_gates.py overcast --out REF/overcast
  uv run python scripts/calibrate_look_gates.py blue-hour --out REF/blue_hour
  uv run python scripts/calibrate_look_gates.py measure REF --blender /Applications/Blender.app/Contents/MacOS/Blender
  uv run python scripts/calibrate_look_gates.py bands REF/metrics.json

`measure` writes REF/metrics.json ({profile: {photo: metrics}}), a folder per profile; `bands`
prints each frame gate's distribution and proposed band per profile as JSON.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

COMMONS = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "tetragon-look-gate-calibration/1.0 (architectural render research)"
STREET_CATEGORIES = (
    "Category:Facades in Copenhagen",
    "Category:Apartment buildings in Copenhagen",
    "Category:Facades in Denmark",
)
OVERCAST_CATEGORIES = (
    "Category:Overcast in Denmark",
    "Category:Overcast in Berlin",
    "Category:Overcast in the Netherlands",
)
BLUE_HOUR_CATEGORIES = (
    "Category:Blue hour in Copenhagen",
    "Category:Blue hour in Denmark",
    "Category:Blue hour in Stockholm",
    "Category:Blue hour in Amsterdam",
    "Category:Blue hour in Flensburg",
)
# Commons pages in those categories that are material or detail close-ups (a brick bond, art
# panels, a door), not a building seen as a render frames one: left out, by page id.
DETAIL_CLOSEUPS = {10680666, 35205202, 35205205, 37331695, 37331702, 66142066, 66142076,
                   66142129, 66142132, 66142258, 73696511, 73964212, 74202124}  # fmt: skip
OBLIQUE = ("north", "south", "east", "west")

# How each frame gate's band is drawn from the photographs: two-sided gates span the middle
# 90 % of them, a ceiling sits at the 95th percentile and a floor at the 5th, so a render
# passes where nineteen photographs in twenty would.
RULES = {
    "mean_luma": "both",
    "p5": "ceiling",
    "range": "floor",
    "clip_high": "ceiling",
    "clip_low": "ceiling",
    "colourfulness": "floor",
    "pale": "ceiling",
}


def percentile(values, q):
    """The q-th percentile (0-100) of values, linear between ranks (numpy's default)."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("No values")
    at = (len(ordered) - 1) * q / 100
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def proposed(values, rule):
    """A gate's band (low, high) from the photographs' values by its rule."""
    if rule == "both":
        return (round(percentile(values, 5), 3), round(percentile(values, 95), 3))
    if rule == "ceiling":
        return (None, round(percentile(values, 95), 4))
    return (round(percentile(values, 5), 3), None)


def bands(metrics):
    """Per profile, each frame gate's distribution (n, p5, p50, p95) and proposed band."""
    out = {}
    for profile, photos in metrics.items():
        rows = [m["frame"] for m in photos.values()]
        gates = {}
        for name, rule in RULES.items():
            values = [row[name] for row in rows if row.get(name) is not None]
            if len(values) < 10:
                continue
            gates[name] = {
                "n": len(values),
                "p5": round(percentile(values, 5), 4),
                "p50": round(percentile(values, 50), 4),
                "p95": round(percentile(values, 95), 4),
                "band": proposed(values, rule),
            }
        out[profile] = gates
    return out


def _get(url, params=None, timeout=60):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if attempt == 5 or exc.code not in (429, 500, 502, 503, 504):
                raise
            # Commons asks a client it limits to slow down: as long as it says, else longer.
            wait = exc.headers.get("Retry-After") if exc.headers else None
            time.sleep(float(wait) if wait and wait.isdigit() else 15 * (attempt + 1))
        except OSError:
            if attempt == 5:
                raise
            time.sleep(2 * (attempt + 1))
    raise AssertionError("unreachable")


def fetch_street(out, width=1024, categories=STREET_CATEGORIES, pause=0.2):
    """Commons photographs of `categories` (facades by default): each file's thumbnail `width`
    px wide, with its licence, author and page recorded in sources.json. Files under 800 px
    wide are skipped; files already in `out` (a fetch cut short) are kept, not fetched again.
    `pause` seconds between files."""
    out.mkdir(parents=True, exist_ok=True)
    sources = {}
    for category in categories:
        data = json.loads(_get(COMMONS, {
            "action": "query", "generator": "categorymembers", "gcmtitle": category,
            "gcmtype": "file", "gcmlimit": 500, "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata", "iiurlwidth": width, "format": "json",
        }))  # fmt: skip
        for page in (data.get("query") or {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            if info.get("mime") != "image/jpeg" or info.get("width", 0) < 800:
                continue
            if page["pageid"] in DETAIL_CLOSEUPS:
                continue
            meta = info.get("extmetadata") or {}
            name = f"commons-{page['pageid']}.jpg"
            if name in sources:
                continue
            if not (out / name).is_file():
                (out / name).write_bytes(_get(info["thumburl"]))
            sources[name] = {
                "title": page["title"],
                "page": info.get("descriptionurl"),
                "licence": (meta.get("LicenseShortName") or {}).get("value"),
                "author": (meta.get("Artist") or {}).get("value"),
                "category": category,
            }
            time.sleep(pause)
    (out / "sources.json").write_text(json.dumps(sources, indent=2, ensure_ascii=False))
    return sources


def fetch_aerial(out, per_site, seed, size_m=120, max_px=1024):
    """Skråfoto obliques of buildings drawn at random round each benchmark site: for each, the
    newest oblique whose camera sees its centre, cropped to `size_m` round it."""
    from benchmark_addresses import MIN_AREA_M2, RADIUS_M, SITES, _area

    from tetragon.config import Settings
    from tetragon.geodesy import to_utm32
    from tetragon.heights import open_ring
    from tetragon.service import Tetragon

    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    sources = {}
    with tempfile.TemporaryDirectory() as workspace:
        service = Tetragon(dataclasses.replace(Settings(), workspace=Path(workspace)))
        for site in SITES:
            easting, northing = to_utm32(*SITES[site])
            found = service.data.building_outlines(
                [easting - RADIUS_M, northing - RADIUS_M, easting + RADIUS_M, northing + RADIUS_M],
                limit=500,
            )["features"]
            candidates = sorted(
                (o for o in found if _area(open_ring(o["ring"])) >= MIN_AREA_M2),
                key=lambda o: o["id"],
            )
            rng.shuffle(candidates)
            taken = 0
            for outline in candidates:
                if taken == per_site:
                    break
                ring = open_ring(outline["ring"])
                x = sum(p[0] for p in ring) / len(ring)
                y = sum(p[1] for p in ring) / len(ring)
                items = service.data.skraafoto([x - 5, y - 5, x + 5, y + 5], limit=40)["items"]
                items = [i for i in items
                         if (i.get("properties") or {}).get("direction") in OBLIQUE]  # fmt: skip
                if not items:
                    continue
                newest = max(i.get("collection") or "" for i in items)
                items = [i for i in items if i.get("collection") == newest]
                item = rng.choice(sorted(items, key=lambda i: i["id"]))
                try:
                    view = service.data.skraafoto_view(item, x, y, None, size_m, max_px)
                except ValueError:
                    continue
                name = f"{site}-{taken + 1:02d}.jpg"
                (out / name).write_bytes(view["jpeg"])
                sources[name] = {
                    "provider": "Dataforsyningen Skråfoto (open data)",
                    "collection": view["collection"], "item_id": view["item_id"],
                    "direction": view["direction"], "datetime": view["datetime"],
                    "building": outline["id"], "centre_epsg25832": [round(x, 1), round(y, 1)],
                    "size_m": size_m,
                }  # fmt: skip
                taken += 1
    (out / "sources.json").write_text(json.dumps(sources, indent=2, ensure_ascii=False))
    return sources


MEASURE = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[-3])
from tetragon.blender_worker import image_metrics
import numpy
import OpenImageIO as oiio
root, out = Path(sys.argv[-2]), Path(sys.argv[-1])
metrics = {}
for folder in sorted(p for p in root.iterdir() if p.is_dir()):
    photos = {}
    for photo in sorted(folder.glob("*.jpg")):
        rgb = oiio.ImageBuf(str(photo)).get_pixels(oiio.FLOAT)
        if rgb.shape[-1] == 1:  # a greyscale photograph: as RGB
            rgb = numpy.repeat(rgb, 3, axis=-1)
        photos[photo.name] = image_metrics(rgb[..., :3])
    metrics[folder.name] = photos
out.write_text(json.dumps(metrics, indent=1))
"""


def measure(root, blender):
    """Each profile folder's photographs measured in Blender, as the worker measures a
    render's published image: REF/metrics.json."""
    out = root / "metrics.json"
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as script:
        script.write(MEASURE)
    env = {
        k: v
        for k, v in os.environ.items()
        if k in {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT"}
    }
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    try:
        subprocess.run(
            [blender, "--background", "--factory-startup", "--python-exit-code", "1",
             "--python", script.name, "--",
             str(ROOT / "src"), str(root), str(out)],
            env=env, check=True, capture_output=True, text=True,
        )  # fmt: skip
    finally:
        Path(script.name).unlink(missing_ok=True)
    return json.loads(out.read_text())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    aerial = sub.add_parser("aerial")
    aerial.add_argument("--per-site", type=int, default=8)
    aerial.add_argument("--seed", type=int, default=1)
    aerial.add_argument("--size-m", type=float, default=120)
    aerial.add_argument("--out", type=Path, required=True)
    street = sub.add_parser("street")
    street.add_argument("--out", type=Path, required=True)
    for name in ("overcast", "blue-hour"):
        sub.add_parser(name).add_argument("--out", type=Path, required=True)
    measured = sub.add_parser("measure")
    measured.add_argument("root", type=Path)
    measured.add_argument("--blender", default="blender")
    banded = sub.add_parser("bands")
    banded.add_argument("metrics", type=Path)
    args = parser.parse_args(argv)
    if args.command == "aerial":
        found = fetch_aerial(args.out, args.per_site, args.seed, args.size_m)
        print(f"{len(found)} obliques in {args.out}")
    elif args.command in ("street", "overcast", "blue-hour"):
        categories = {"street": STREET_CATEGORIES, "overcast": OVERCAST_CATEGORIES,
                      "blue-hour": BLUE_HOUR_CATEGORIES}[args.command]  # fmt: skip
        # Commons' standard thumbnail width, and a pause it can live with, for the sets added
        # after the street set (fetched at 1024).
        found = (fetch_street(args.out) if args.command == "street"
                 else fetch_street(args.out, 960, categories, pause=1.0))  # fmt: skip
        print(f"{len(found)} photographs in {args.out}")
    elif args.command == "measure":
        found = measure(args.root, args.blender)
        print({profile: len(photos) for profile, photos in found.items()})
    else:
        print(json.dumps(bands(json.loads(args.metrics.read_text())), indent=2))


if __name__ == "__main__":
    main()
