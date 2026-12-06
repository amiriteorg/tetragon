# /// script
# requires-python = "==3.11.*"
# dependencies = ["pillow==13.0.0", "numpy==2.4.6"]
# ///
"""Regenerate the render maps that are not downloadable, byte for byte.

uv run --script scripts/derive_render_maps.py RECIPE OUT_DIR [INPUT]

  slate         no input; seeded procedural slate: slate-height.jpg, slate-albedo.jpg,
                slate-albedo-v2.jpg, slate-colour-p04.png, slate-roughness-p04.png
  brick-p04     INPUT Poly Haven yellow_brick_diff_2k.jpg: brick-colour-p04-v2.png
  grass-summer  INPUT Poly Haven leafy_grass_diff_2k.jpg: leafy_grass_summer_grade_2k.jpg

The recipes are the original authoring steps, unchanged. Encoded bytes depend on the Pillow and
NumPy builds, so both are pinned above; scripts/fetch_render_assets.py runs this script and checks
every output against the SHA-256 in render-packs/.
"""

import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps


def slate(out):
    # Seamless overlapping small slate texture, illustrative rather than sampled site evidence.
    size, cols, rows, rng = 2048, 8, 8, random.Random(5737)
    albedo = Image.new("RGB", (size, size))
    height = Image.new("L", (size, size), 110)
    ad, hd = ImageDraw.Draw(albedo), ImageDraw.Draw(height)
    for r in range(-1, rows + 1):
        for c in range(-1, cols + 1):
            x = c * size // cols + (r % 2) * size // cols // 2
            y = r * size // rows
            value = rng.randrange(88, 115)
            ad.rectangle(
                (x, y, x + size // cols, y + size // rows), fill=(value + 3, value + 4, value)
            )
            hd.rectangle((x, y, x + size // cols, y + size // rows), fill=155)
            ad.line((x, y, x + size // cols, y), fill=(48, 49, 46), width=4)
            ad.line((x, y, x, y + size // rows), fill=(49, 51, 48), width=3)
            hd.line((x, y, x + size // cols, y), fill=70, width=6)
            hd.line((x, y, x, y + size // rows), fill=100, width=3)
    albedo.save(out / "slate-albedo.jpg", quality=95)
    height.filter(ImageFilter.GaussianBlur(1)).save(out / "slate-height.jpg")

    # v2: darker, near-neutral grey, decoded from the saved JPEG as originally.
    grey = ImageOps.grayscale(Image.open(out / "slate-albedo.jpg"))
    grey = grey.point(lambda x: round(45 + (x - 128) * 0.12))
    v2 = Image.merge("RGB", (grey, grey.point(lambda x: x + 3), grey.point(lambda x: x + 7)))
    v2.save(out / "slate-albedo-v2.jpg", quality=95)

    # P04: course geometry and metric repeat kept; fine stone colour and roughness variation added.
    a = np.array(Image.open(out / "slate-albedo-v2.jpg").convert("RGB"), dtype=float)
    rng = np.random.default_rng(5737)
    h, w = a.shape[:2]
    noise = Image.fromarray(np.uint8(rng.uniform(0, 255, (128, 128))))
    noise = noise.resize((w, h), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(2))
    n = np.array(noise, dtype=float) / 255 - 0.5
    fine = rng.normal(0, 0.6, (h, w))
    a = a + (n * 10 + fine)[:, :, None]
    Image.fromarray(np.uint8(np.clip(a, 0, 255))).save(out / "slate-colour-p04.png")
    Image.fromarray(np.uint8(np.clip(170 + n * 30, 0, 255))).save(out / "slate-roughness-p04.png")


def brick_p04(out, source):
    # Original photographic colour, muted toward buff; light neutral mortar isolated by colour,
    # not by the height channel (painting displacement into colour turned dents into stains).
    im = Image.open(source).convert("RGB")
    a = np.array(im, dtype=float)
    lum, chroma = a.mean(2), a.max(2) - a.min(2)
    mortar = np.clip((lum - 140) / 50, 0, 1) * np.clip((70 - chroma) / 20, 0, 1)
    base = np.array(ImageEnhance.Color(im).enhance(0.35), dtype=float)
    base = base * 0.25 + np.array([204, 193, 163]) * 0.75
    base = (
        base * (1 - mortar[:, :, None] * 0.9) + np.array([102, 101, 94]) * mortar[:, :, None] * 0.9
    )
    Image.fromarray(np.uint8(np.clip(base, 0, 255))).save(out / "brick-colour-p04-v2.png")


def grass_summer(out, source):
    r, g, b = Image.open(source).convert("RGB").split()
    image = Image.merge(
        "RGB",
        (
            r.point(lambda v: round(v * 0.60)),
            g.point(lambda v: round(v * 0.94)),
            b.point(lambda v: round(v * 0.60)),
        ),
    )
    image.save(out / "leafy_grass_summer_grade_2k.jpg", quality=95)


RECIPES = {"slate": (slate, 0), "brick-p04": (brick_p04, 1), "grass-summer": (grass_summer, 1)}


def main(argv):
    if not argv or argv[0] not in RECIPES:
        raise SystemExit(f"usage: derive_render_maps.py {{{','.join(RECIPES)}}} OUT_DIR [INPUT]")
    recipe, inputs = RECIPES[argv[0]]
    if len(argv) != 2 + inputs:
        raise SystemExit(f"{argv[0]} takes OUT_DIR and {inputs} input file(s)")
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    recipe(out, *map(Path, argv[2:]))


if __name__ == "__main__":
    main(sys.argv[1:])
