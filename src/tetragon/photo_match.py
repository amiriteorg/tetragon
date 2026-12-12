"""Photo-matched renders (docs/quality-and-speed.md, Accuracy 2): the model rendered from a
Skråfoto oblique's own camera, under the sun at the photo's own date and time, beside the
photo, with their difference measured: how real the model looks, not an opinion.

The render camera stands at the photo's perspective centre (its STAC camera model,
tetragon.imagery.Camera) looking through the building's middle, its lens the angle the photo
window spans there. It stands level, so the photo's roll about its axis (a degree or two on
an oblique) is reported, not rendered; and it looks at the window's middle where the photo's
sensor was shifted, so the edges of a wide window drift a little. Both are measured in the
result.

Standard library only: the camera arithmetic, from the camera model's numbers."""

from __future__ import annotations

import math

SENSOR_MM = 36.0  # the render camera's sensor width (rendering's)


def matched_camera(camera, target_map, window_px):
    """The render camera for a photo window: {"lens_mm" (on a 36 mm sensor), "aspect" (its
    height over width), "roll_deg" (how far the photo's vertical through the target leans
    from its image's vertical; positive clockwise), "distance_m"}. `camera` an imagery.Camera,
    `target_map` (easting, northing, height) the point the window centres on, `window_px` its
    full-resolution [x0, y0, x1, y1]."""
    e, n, h = target_map
    col, row = camera.project(e, n, h)
    # The target's image point in the sensor plane (mm, x right, y up), from the principal
    # point: its ray's length there to the projection centre is the window's focal distance.
    x = (col - camera.columns / 2) * camera.pixel_mm[0] - camera.principal_mm[0]
    y = (camera.rows / 2 - row) * camera.pixel_mm[1] - camera.principal_mm[1]
    focal = math.sqrt(camera.focal_mm**2 + x * x + y * y)
    width_px = window_px[2] - window_px[0]
    height_px = window_px[3] - window_px[1]
    if width_px <= 0 or height_px <= 0:
        raise ValueError("An empty photo window")
    half = width_px / 2 * camera.pixel_mm[0]
    fov = 2 * math.atan(half / focal)
    up_col, up_row = camera.project(e, n, h + 10.0)
    roll = math.degrees(math.atan2(up_col - col, row - up_row))
    distance = math.dist(camera.centre, target_map)
    return {"lens_mm": round(SENSOR_MM / 2 / math.tan(fov / 2), 2),
            "aspect": round(height_px / width_px, 4), "roll_deg": round(roll, 2),
            "distance_m": round(distance, 1)}  # fmt: skip


def luma_difference(render_path, photo_path):
    """The mean absolute difference of Rec. 709 luma (0-1) between a render and a photo, the
    render resized to the photo's size: 0 for the same picture."""
    from PIL import Image, ImageChops

    photo = Image.open(photo_path).convert("RGB")
    render = Image.open(render_path).convert("RGB").resize(photo.size, Image.Resampling.LANCZOS)
    to_luma = (0.2126, 0.7152, 0.0722, 0) * 3

    def luma(image):
        return image.convert("L", to_luma[:12])

    diff = ImageChops.difference(luma(photo), luma(render))
    histogram = diff.histogram()
    total = sum(histogram)
    return round(sum(i * c for i, c in enumerate(histogram)) / total / 255, 4)


def overlay(render_path, photo_path, out_path, roll_deg=0.0):
    """The render laid half over the photo (at the photo's size), written as a JPEG: where the
    model's edges and the photo's meet, the camera matches. The render, rendered level, is
    turned by the photo's roll first (matched_camera), as edge_alignment compares it.
    Returns the path."""
    from PIL import Image

    photo = Image.open(photo_path).convert("RGB")
    render = Image.open(render_path).convert("RGB").resize(photo.size, Image.Resampling.LANCZOS)
    if roll_deg:
        render = render.rotate(-roll_deg, Image.Resampling.BICUBIC, fillcolor=(128, 128, 128))
    Image.blend(photo, render, 0.5).save(out_path, quality=90)
    return out_path


WORK_WIDTH = 480  # px: both pictures' edges are compared at this width
MAX_SHIFT = 24  # px at WORK_WIDTH: the furthest shift tried (5 % of the width)
REACH = 12  # px at WORK_WIDTH: an edge further than this from any other is unmatched
KEEP = 0.04  # the strongest share of each picture's gradient kept as its edges


def _edges(image, keep=KEEP):
    """A picture's edges (mode "1"): the strongest `keep` share of its gradient, softened
    first so texture and noise don't count."""
    from PIL import ImageFilter

    gradient = image.filter(ImageFilter.GaussianBlur(1.2)).filter(ImageFilter.FIND_EDGES)
    histogram = gradient.histogram()
    wanted, total, level = keep * sum(histogram), 0, 255
    for level in range(255, 0, -1):
        total += histogram[level]
        if total >= wanted:
            break
    cut = max(level, 8)
    return gradient.point(lambda v: 255 if v >= cut else 0).convert("1", dither=None)


def _median_grey(image):
    """A greyscale picture's median level."""
    histogram, half, seen = image.histogram(), image.width * image.height / 2, 0
    for level, count in enumerate(histogram):
        seen += count
        if seen >= half:
            return level
    return 128


def edge_alignment(render_path, photo_path, roll_deg=0.0):
    """How well the model's edges lie on the photo's: the render's and the photo's edges
    compared at WORK_WIDTH, the render turned by the photo's roll (matched_camera; it is
    rendered level). Finds the shift that lays the render's edges best on the photo's and
    reports, at the photo's size:

    - "shift_px" [right, down]: the shift that moves the render onto the photo, so the model
      stands that far left and up of where the photo shows the building;
    - "median_px", "p90_px": how far the render's edges lie from the nearest photo edge once
      shifted (REACH and beyond count as REACH), and "unshifted_median_px" before;
    - "matched_share": the share of the render's edges within 2 px (at WORK_WIDTH) of one;
    - "at_limit": the best shift is the furthest tried, so it may lie further still.

    The photo's edges include what the model lacks (neighbours, trees, cars), so only the
    render's edges are measured against the photo's, not the reverse. Pillow only."""
    import math

    from PIL import Image, ImageChops, ImageFilter

    photo = Image.open(photo_path).convert("L")
    photo_width = photo.width
    scale = photo.width / WORK_WIDTH
    size = (WORK_WIDTH, max(1, round(photo.height / scale)))
    photo = photo.resize(size, Image.Resampling.LANCZOS)
    render = Image.open(render_path).convert("L").resize(size, Image.Resampling.LANCZOS)
    if roll_deg:
        # Turned as the photo's verticals lean (clockwise for a positive roll), its corners
        # filled with its own median grey so they make no edge of their own.
        render = render.rotate(-roll_deg, Image.Resampling.BICUBIC, fillcolor=_median_grey(render))
    # Edges within the furthest shift, and the band a turn sweeps, of the border are left out.
    margin = MAX_SHIFT + 4 + math.ceil(abs(math.sin(math.radians(roll_deg))) * max(size) / 2)
    if 2 * margin + 8 > min(size):
        raise ValueError("The photo is too small to compare edges")
    box = (margin, margin, size[0] - margin, size[1] - margin)
    ours, theirs = _edges(render), _edges(photo)
    # Each pixel's distance to the nearest photo edge, to REACH: the edges grown a pixel at a
    # time, the nearest ring written last.
    rings = [theirs]
    for _ in range(REACH):
        rings.append(rings[-1].filter(ImageFilter.MaxFilter(3)))
    distance = Image.new("L", size, REACH)
    for r in range(REACH, -1, -1):
        distance.paste(r, mask=rings[r])
    distance = distance.crop(box)

    def spread(dx, dy):
        """How many of the render's edges, shifted by dx, dy, lie 0, 1, ... REACH px from a
        photo edge."""
        return distance.histogram(mask=ImageChops.offset(ours, dx, dy).crop(box))[: REACH + 1]

    def mean(counts):
        total = sum(counts)
        return sum(d * c for d, c in enumerate(counts)) / total if total else float(REACH)

    best, scores = (0, 0), {}
    for step, reach in ((4, MAX_SHIFT), (1, 4)):
        cx, cy = best
        for dx in range(cx - reach, cx + reach + 1, step):
            for dy in range(cy - reach, cy + reach + 1, step):
                if max(abs(dx), abs(dy)) <= MAX_SHIFT and (dx, dy) not in scores:
                    scores[(dx, dy)] = mean(spread(dx, dy))
        best = min(scores, key=lambda k: (scores[k], abs(k[0]) + abs(k[1])))

    def quantile(counts, q):
        """The distance (px at WORK_WIDTH) within which a share q of the edges lie."""
        total, seen = sum(counts), 0
        for d, c in enumerate(counts):
            seen += c
            if total and seen >= q * total:
                return d
        return REACH

    shifted = spread(*best)
    return {
        "shift_px": [round(best[0] * scale, 1), round(best[1] * scale, 1)],
        "median_px": round(quantile(shifted, 0.5) * scale, 1),
        "p90_px": round(quantile(shifted, 0.9) * scale, 1),
        "unshifted_median_px": round(quantile(spread(0, 0), 0.5) * scale, 1),
        "matched_share": round(sum(shifted[:3]) / max(1, sum(shifted)), 3),
        "at_limit": max(abs(best[0]), abs(best[1])) == MAX_SHIFT,
        "render_edges": sum(shifted),
        "work_width_px": WORK_WIDTH,
        "photo_width_px": photo_width,
    }


def in_metres(alignment, matched):
    """An edge_alignment in metres at the building's middle as well: a photo pixel there spans
    the photo window's width (from matched_camera's lens and distance) over its pixels."""
    across = 2 * matched["distance_m"] * (SENSOR_MM / 2) / matched["lens_mm"]
    per_px = across / alignment["photo_width_px"]
    return {
        **alignment,
        "metres_per_px": round(per_px, 4),
        "shift_m": [round(v * per_px, 2) for v in alignment["shift_px"]],
        "median_m": round(alignment["median_px"] * per_px, 2),
        "p90_m": round(alignment["p90_px"] * per_px, 2),
    }
