"""Fetch and MD5-verify a reusable CC0 Poly Haven 3D model & PBR texture library for Option C
photoreal Cycles renders into `<workspace>/render-assets/photoreal-lib/`.

All assets are CC0 1.0 (https://polyhaven.com/license). Re-running is idempotent and skips
already verified files.
"""

import hashlib
import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MAX_DOWNLOAD_BYTES = 250 * 1024 * 1024
ALLOWED_HOSTS = {"api.polyhaven.com", "dl.polyhaven.org"}

MODELS = [
    "tree_small_02",
    "island_tree_01",
    "island_tree_02",
    "shrub_04",
    "grass_medium_02",
    "grass_bermuda_01",
    "celandine_01",
    "wooden_picnic_table",
    "outdoor_table_chair_set_01",
    "modular_street_seating",
    "potted_plant_01",
    "potted_plant_02",
    "potted_plant_04",
    "planter_box_01",
    "street_lamp_01",
    "metal_trash_can",
]

TEXTURES = {
    "clay_tile": ("clay_roof_tiles_02", [2.5, 2.5], 0.025),
    "roof_slate": ("roof_slates_03", [1.8, 1.8], 0.012),
    "painted_plaster": ("painted_plaster_wall", [2.0, 2.0], 0.0012),
    "grass": ("leafy_grass", [2.0, 2.0], 0.006),
    "asphalt": ("asphalt_02", [3.2, 3.2], 0.008),
    "pavement_slabs": ("pavement_02", [2.4, 2.4], 0.006),
    "cobblestone": ("cobblestone_floor_04", [1.6, 1.6], 0.010),
    "context_brick": ("red_brick", [2.0, 2.0], 0.006),
}

HEADERS = {"User-Agent": "tetragon-freecad/1.0"}


def _checked_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in ALLOWED_HOSTS:
        raise ValueError(f"Disallowed asset URL: {url}")
    return url


def _contained(root: Path, path: Path) -> Path:
    root, path = root.resolve(), path.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Asset path escapes target directory: {path}")
    return path


def fetch_json(url):
    req = urllib.request.Request(_checked_url(url), headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read(10 * 1024 * 1024))


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, expected_md5: str | None = None):
    _checked_url(url)
    if dest.exists() and (not expected_md5 or md5_file(dest) == expected_md5):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers=HEADERS)
    total = 0
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
            while True:
                chunk = resp.read(1 << 18)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise RuntimeError(f"Download exceeds size limit for {url}")
                out.write(chunk)
        if expected_md5 and md5_file(tmp) != expected_md5:
            raise RuntimeError(f"MD5 mismatch for {url}")
        tmp.replace(dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return True


def main():
    workspace = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".tetragon")
    root = workspace / "render-assets" / "photoreal-lib"
    root.mkdir(parents=True, exist_ok=True)
    tasks = []
    manifest = {"license": "CC0-1.0 (Poly Haven)", "models": {}, "textures": {}}

    for aid in MODELS:
        files = fetch_json(f"https://api.polyhaven.com/files/{aid}")
        g = files["gltf"]
        res = "1k" if "1k" in g else next(iter(g))
        entry = g[res]["gltf"]
        mdir = root / "models" / aid
        main_name = Path(entry["url"]).name
        tasks.append((entry["url"], _contained(mdir, mdir / main_name), entry.get("md5")))
        for rel, inc in entry.get("include", {}).items():
            tasks.append((inc["url"], _contained(mdir, mdir / rel), inc.get("md5")))
        manifest["models"][aid] = {
            "gltf": str((mdir / main_name).relative_to(root)),
            "resolution": res,
            "source": f"https://polyhaven.com/a/{aid}",
        }

    for role, (aid, repeat_m, bump_m) in TEXTURES.items():
        files = fetch_json(f"https://api.polyhaven.com/files/{aid}")
        tdir = root / "textures" / aid
        spec = {"repeat_m": repeat_m, "bump_m": bump_m, "source": f"https://polyhaven.com/a/{aid}"}
        for key, ph_key in (
            ("albedo", "Diffuse"),
            ("normal", "nor_gl"),
            ("roughness", "Rough"),
            ("displacement", "Displacement"),
        ):
            if ph_key not in files:
                continue
            res = "2k" if "2k" in files[ph_key] else "1k"
            fmt = "jpg" if "jpg" in files[ph_key][res] else next(iter(files[ph_key][res]))
            entry = files[ph_key][res][fmt]
            dest = tdir / Path(entry["url"]).name
            tasks.append((entry["url"], dest, entry.get("md5")))
            spec[key] = str(dest.relative_to(root))
        manifest["textures"][role] = spec

    print(f"Fetching {len(tasks)} files into {root}...", flush=True)
    downloaded = 0

    def run_task(t):
        url, dest, expected = t
        changed = download(url, dest, expected)
        if changed:
            print(f"  + {dest.relative_to(root)}", flush=True)
        return changed

    with ThreadPoolExecutor(max_workers=6) as pool:
        for changed in pool.map(run_task, tasks):
            downloaded += int(changed)

    (root / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(
        f"Done: {downloaded} downloaded, {len(tasks) - downloaded} cached -> {root / 'manifest.json'}",
        flush=True,
    )


if __name__ == "__main__":
    main()
