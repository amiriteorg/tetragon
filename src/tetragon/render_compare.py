"""Visual seeing & render-to-photo comparison helpers (Pillow + optional NumPy, no new deps).

Provides:
- `preview_image`: resolves a render_id, latest-build drawing_id, or contained project-relative
  image/PDF, rasterises PDFs via `pdftoppm` or `sips` when available, downscales to `max_px`,
  and writes a cached JPEG under `<project>/.cache/previews/`.
- `compare_render_to_photo`: computes Rec. 709 tonal/colourfulness metrics (matching
  `blender_worker.image_metrics`) on both a render and a reference photo, reports metric
  deltas and actionable lighting/exposure diagnostics, and optionally writes a labelled
  side-by-side contact PNG under `<project>/.cache/comparisons/`.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from tetragon.storage import UnknownProject, Workspace, contained, safe_build_id

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
PDF_SUFFIX = ".pdf"
METRIC_KEYS = (
    "mean_luma",
    "p5",
    "p50",
    "p95",
    "range",
    "clip_high",
    "clip_low",
    "mean_saturation",
    "colourfulness",
    "pale",
)
# When NumPy is absent, keep pure-Python metric computation responsive on 4K images while
# staying exact pixel-by-pixel for standard previews and synthetic test images.
_PURE_PYTHON_MAX_PIXELS = 262_144


def _to_rgb(image: Image.Image) -> Image.Image:
    """Convert any Pillow image to RGB, compositing transparency onto white."""
    if image.mode == "RGB":
        return image
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def _rasterise_pdf(pdf_path: Path) -> Image.Image:
    """Rasterise the first page of a PDF to an RGB Pillow image via pdftoppm or sips."""
    pdftoppm = shutil.which("pdftoppm")
    sips = shutil.which("sips")
    if not pdftoppm and not sips:
        raise ValueError(
            "Cannot rasterise PDF preview: neither pdftoppm nor sips is available on PATH"
        )
    with tempfile.TemporaryDirectory(prefix="tetragon-pdf-") as tmp:
        tmp_dir = Path(tmp)
        png_path = tmp_dir / "page.png"
        if pdftoppm:
            cmd = [
                pdftoppm,
                "-png",
                "-r",
                "150",
                "-singlefile",
                "-f",
                "1",
                "-l",
                "1",
                str(pdf_path),
                str(tmp_dir / "page"),
            ]
        else:
            cmd = [sips, "-s", "format", "png", str(pdf_path), "--out", str(png_path)]
        env = {
            k: v
            for k, v in os.environ.items()
            if k in {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT"}
        }
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False, timeout=60)
        if proc.returncode != 0 or not png_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[-400:]
            raise ValueError(f"Failed to rasterise PDF {pdf_path.name}: {detail}")
        with Image.open(png_path) as loaded:
            return _to_rgb(loaded.copy())


def _load_image(path: Path) -> Image.Image:
    if path.suffix.lower() == PDF_SUFFIX:
        return _rasterise_pdf(path)
    with Image.open(path) as loaded:
        return _to_rgb(loaded.copy())


def _save_atomic(image: Image.Image, dest: Path, fmt: str, **kwargs: Any) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".tetragon-img-", suffix=dest.suffix, dir=dest.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        image.save(temp_path, format=fmt, **kwargs)
        os.replace(temp_path, dest)
    finally:
        temp_path.unlink(missing_ok=True)


def _resolve_preview_target(workspace: Workspace, project_id: str, target: str) -> Path:
    """Resolve target as a render_id, latest-build drawing_id/sheet_id, or project-relative path."""
    if not target or not isinstance(target, str) or not target.strip():
        raise ValueError("target must be a non-empty render ID, drawing ID, or relative path")
    target = target.strip()
    project_dir = workspace.project_dir(project_id)
    if not (contained(workspace.root, project_dir / "project.json")).is_file():
        raise UnknownProject(project_id)

    simple_id = "/" not in target and "\\" not in target and ".." not in target
    if simple_id:
        renders_dir = contained(workspace.root, project_dir / "renders")
        for filename in ("render.png", "render.jpg", "render.jpeg"):
            candidate = contained(renders_dir, renders_dir / target / filename)
            if candidate.is_file():
                return candidate

        pointer = contained(workspace.root, project_dir / "latest-build.json")
        if pointer.is_file():
            try:
                build_id = json.loads(pointer.read_text()).get("build_id")
            except (OSError, ValueError):
                build_id = None
            if build_id:
                try:
                    safe_build_id(build_id)
                except ValueError:
                    build_id = None
            if build_id:
                builds_dir = contained(workspace.root, project_dir / "builds")
                build_dir = contained(builds_dir, builds_dir / build_id)
                for name in (
                    f"{target}.png",
                    f"{target}.jpg",
                    f"{target}.pdf",
                    f"sheet-{target}.png",
                    f"sheet-{target}.pdf",
                ):
                    candidate = contained(build_dir, build_dir / name)
                    if candidate.is_file():
                        return candidate

    raw_path = Path(target)
    if raw_path.is_absolute():
        raise ValueError("Path escapes the configured workspace")
    candidate = contained(project_dir, project_dir / raw_path)
    if candidate.is_file():
        suffix = candidate.suffix.lower()
        if suffix not in IMAGE_SUFFIXES and suffix != PDF_SUFFIX:
            raise ValueError(f"Unsupported preview file format: {suffix or '(none)'}")
        return candidate

    raise ValueError(
        f"Target '{target}' not found as a render ID, latest-build drawing, or project image"
    )


def preview_image(
    workspace: Workspace, project_id: str, target: str, max_px: int = 1200
) -> dict[str, Any]:
    """Generate a downscaled JPEG preview under `<project>/.cache/previews/` for a render,
    built drawing, or project-relative image."""
    if isinstance(max_px, bool) or not isinstance(max_px, int) or not 64 <= max_px <= 4096:
        raise ValueError("max_px must be an integer between 64 and 4096")

    project_dir = workspace.project_dir(project_id)
    resolved = _resolve_preview_target(workspace, project_id, target)
    source_rel = resolved.resolve().relative_to(project_dir.resolve()).as_posix()

    image = _load_image(resolved)
    orig_w, orig_h = image.size
    if max(orig_w, orig_h) > max_px:
        image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    prev_w, prev_h = image.size

    stat = resolved.stat()
    digest = hashlib.sha256(
        f"{source_rel}:{stat.st_mtime_ns}:{stat.st_size}:{max_px}".encode()
    ).hexdigest()[:16]
    previews_dir = contained(workspace.root, project_dir / ".cache" / "previews")
    preview_path = contained(previews_dir, previews_dir / f"{digest}.jpg")
    _save_atomic(image, preview_path, "JPEG", quality=85, optimize=True)

    return {
        "project_id": project_id,
        "source": source_rel,
        "preview_path": str(preview_path),
        "original_size": [orig_w, orig_h],
        "preview_size": [prev_w, prev_h],
        "bytes": preview_path.stat().st_size,
    }


def _percentile_sorted(sorted_values: list[float], pct: float) -> float:
    """Linear-interpolated percentile matching numpy.percentile."""
    n = len(sorted_values)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_values[0]
    pos = (pct / 100.0) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo])


def compute_image_metrics(image: Image.Image) -> dict[str, float]:
    """Compute Rec. 709 tonal & Hasler–Süsstrunk colourfulness metrics matching
    `blender_worker.image_metrics` (keys: mean_luma, p5, p50, p95, range, clip_high,
    clip_low, mean_saturation, colourfulness, pale)."""
    rgb_img = _to_rgb(image)
    try:
        import numpy
    except ImportError:
        numpy = None

    if numpy is not None:
        rgb = numpy.asarray(rgb_img, dtype=numpy.float64)[..., :3] / 255.0
        luma = rgb @ numpy.array([0.2126, 0.7152, 0.0722])
        high, low = rgb.max(axis=-1), rgb.min(axis=-1)
        saturation = numpy.where(high > 0, (high - low) / numpy.maximum(high, 1e-9), 0.0)
        p5, p50, p95 = numpy.percentile(luma, (5, 50, 95))
        rg = 255.0 * (rgb[..., 0] - rgb[..., 1])
        yb = 255.0 * (0.5 * (rgb[..., 0] + rgb[..., 1]) - rgb[..., 2])
        colourfulness = math.hypot(rg.std(), yb.std()) + 0.3 * math.hypot(rg.mean(), yb.mean())
        return {
            "mean_luma": round(float(luma.mean()), 4),
            "p5": round(float(p5), 4),
            "p50": round(float(p50), 4),
            "p95": round(float(p95), 4),
            "range": round(float(p95 - p5), 4),
            "clip_high": round(float((high >= 0.995).mean()), 4),
            "clip_low": round(float((luma <= 0.02).mean()), 4),
            "mean_saturation": round(float(saturation.mean()), 4),
            "colourfulness": round(float(colourfulness), 2),
            "pale": round(float(((high > 0.75) & (saturation < 0.12)).mean()), 4),
        }

    work = rgb_img
    if work.width * work.height > _PURE_PYTHON_MAX_PIXELS:
        work = work.copy()
        work.thumbnail((512, 512), Image.Resampling.BILINEAR)

    data = work.tobytes()
    n = len(data) // 3
    if n == 0:
        return {k: 0.0 for k in METRIC_KEYS}

    inv255 = 1.0 / 255.0
    lumas: list[float] = [0.0] * n
    sum_luma = 0.0
    sum_sat = 0.0
    clip_high = 0
    clip_low = 0
    pale = 0
    sum_rg = 0.0
    sum_rg2 = 0.0
    sum_yb = 0.0
    sum_yb2 = 0.0

    idx = 0
    for off in range(0, len(data), 3):
        r = data[off]
        g = data[off + 1]
        b = data[off + 2]
        y = (0.2126 * r + 0.7152 * g + 0.0722 * b) * inv255
        lumas[idx] = y
        idx += 1
        sum_luma += y
        if y <= 0.02:
            clip_low += 1
        hi = r if r >= g else g
        if b > hi:
            hi = b
        lo = r if r <= g else g
        if b < lo:
            lo = b
        if hi >= 254:
            clip_high += 1
        sat = (hi - lo) / hi if hi > 0 else 0.0
        sum_sat += sat
        if hi >= 192 and sat < 0.12:
            pale += 1
        rg = r - g
        yb = 0.5 * (r + g) - b
        sum_rg += rg
        sum_rg2 += rg * rg
        sum_yb += yb
        sum_yb2 += yb * yb

    lumas.sort()
    p5 = _percentile_sorted(lumas, 5.0)
    p50 = _percentile_sorted(lumas, 50.0)
    p95 = _percentile_sorted(lumas, 95.0)

    mean_rg = sum_rg / n
    mean_yb = sum_yb / n
    std_rg = math.sqrt(max(0.0, sum_rg2 / n - mean_rg * mean_rg))
    std_yb = math.sqrt(max(0.0, sum_yb2 / n - mean_yb * mean_yb))
    colourfulness = math.hypot(std_rg, std_yb) + 0.3 * math.hypot(mean_rg, mean_yb)

    return {
        "mean_luma": round(sum_luma / n, 4),
        "p5": round(p5, 4),
        "p50": round(p50, 4),
        "p95": round(p95, 4),
        "range": round(p95 - p5, 4),
        "clip_high": round(clip_high / n, 4),
        "clip_low": round(clip_low / n, 4),
        "mean_saturation": round(sum_sat / n, 4),
        "colourfulness": round(colourfulness, 2),
        "pale": round(pale / n, 4),
    }


def diagnose_comparison(
    render_metrics: dict[str, float],
    photo_metrics: dict[str, float],
    deltas: dict[str, float],
) -> list[str]:
    """Generate actionable lighting, exposure and colourfulness diagnostics from render vs photo."""
    notes: list[str] = []

    if deltas["mean_luma"] > 0.08:
        notes.append(
            f"Render is brighter than the photo (mean_luma {deltas['mean_luma']:+.3f}); "
            "lower exposure or sun strength."
        )
    elif deltas["mean_luma"] < -0.08:
        notes.append(
            f"Render is darker than the photo (mean_luma {deltas['mean_luma']:+.3f}); "
            "raise exposure or sky/sun illumination."
        )

    if deltas["range"] < -0.10:
        notes.append(
            f"Render has flatter tonal contrast than the photo (range {deltas['range']:+.3f}); "
            "check sun angle on the facade and reduce aerial_haze."
        )
    elif deltas["range"] > 0.12:
        notes.append(
            f"Render has higher contrast than the photo (range {deltas['range']:+.3f}); "
            "soften sun strength or increase ambient sky fill."
        )

    if deltas["p5"] > 0.08:
        notes.append(
            f"Render shadows are lifted relative to the photo (p5 {deltas['p5']:+.3f}); "
            "check dark anchors (roof/context albedo) and aerial_haze."
        )

    if render_metrics["clip_high"] > photo_metrics["clip_high"] + 0.01 or (
        render_metrics["clip_high"] > 0.02 and deltas["clip_high"] > 0
    ):
        notes.append(
            f"Render clips highlights (clip_high {render_metrics['clip_high']:.3f} vs photo "
            f"{photo_metrics['clip_high']:.3f}); lower exposure or sun strength."
        )

    if render_metrics["clip_low"] > photo_metrics["clip_low"] + 0.03 or (
        render_metrics["clip_low"] > 0.05 and deltas["clip_low"] > 0
    ):
        notes.append(
            f"Render crushes shadows (clip_low {render_metrics['clip_low']:.3f} vs photo "
            f"{photo_metrics['clip_low']:.3f}); raise exposure or fill light."
        )

    if deltas["colourfulness"] < -8.0 or deltas["mean_saturation"] < -0.08:
        notes.append(
            f"Render is washed out compared to the photo (colourfulness "
            f"{deltas['colourfulness']:+.1f}, saturation {deltas['mean_saturation']:+.3f}); "
            "reduce aerial_haze or enrich facade/roof albedos."
        )
    elif deltas["colourfulness"] > 12.0 or deltas["mean_saturation"] > 0.10:
        notes.append(
            f"Render is oversaturated compared to the photo (colourfulness "
            f"{deltas['colourfulness']:+.1f}, saturation {deltas['mean_saturation']:+.3f}); "
            "temper material saturation or white_balance_kelvin."
        )

    if deltas["pale"] > 0.12:
        notes.append(
            f"Render has a larger pale/grey share than the photo (pale {deltas['pale']:+.3f}); "
            "darken pale roofs/walls or reduce aerial_haze."
        )

    if not notes:
        notes.append("Exposure, tonal contrast and colourfulness closely match the photo.")
    return notes


def _build_contact_sheet(
    render_img: Image.Image,
    photo_img: Image.Image,
    render_label: str,
    photo_label: str,
) -> Image.Image:
    """Compose a labelled side-by-side contact PNG (render left, photo right)."""
    target_h = min(max(render_img.height, photo_img.height), 720)
    target_h = max(target_h, 64)

    def fit(img: Image.Image) -> Image.Image:
        scale = target_h / max(img.height, 1)
        new_w = max(1, int(round(img.width * scale)))
        if new_w > 1080:
            scale = 1080 / max(img.width, 1)
            new_w = 1080
            new_h = max(1, int(round(img.height * scale)))
            return img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        return img.resize((new_w, target_h), Image.Resampling.LANCZOS)

    left = fit(render_img)
    right = fit(photo_img)
    panel_h = max(left.height, right.height)
    header_h = 28
    divider_w = 4
    total_w = left.width + divider_w + right.width
    total_h = header_h + panel_h

    canvas = Image.new("RGB", (total_w, total_h), (24, 28, 34))
    canvas.paste(left, (0, header_h + (panel_h - left.height) // 2))
    canvas.paste(right, (left.width + divider_w, header_h + (panel_h - right.height) // 2))

    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    draw.text((8, 8), f"RENDER: {render_label}", fill=(240, 244, 248), font=font)
    draw.text(
        (left.width + divider_w + 8, 8),
        f"PHOTO: {photo_label}",
        fill=(240, 244, 248),
        font=font,
    )
    return canvas


def _resolve_photo_path(workspace: Workspace, project_dir: Path, photo_path: str) -> Path:
    if not photo_path or not isinstance(photo_path, str) or not photo_path.strip():
        raise ValueError("photo_path must be a non-empty file path")
    raw = Path(photo_path.strip()).expanduser()
    if not raw.is_absolute():
        proj_cand = (project_dir / raw).resolve()
        ws_cand = (workspace.root / raw).resolve()
        if proj_cand.is_file():
            resolved = proj_cand
        elif ws_cand.is_file():
            resolved = ws_cand
        else:
            resolved = raw.resolve()
    else:
        resolved = raw.resolve()

    if not any(resolved.is_relative_to(root) for root in workspace.source_roots):
        raise ValueError(
            "Photo path is outside the workspace and configured source roots; "
            "add a trusted --source-root"
        )
    if not resolved.is_file():
        raise ValueError("Photo file not found")
    if resolved.suffix.lower() not in IMAGE_SUFFIXES:
        raise ValueError(f"Unsupported photo image format: {resolved.suffix or '(none)'}")
    return resolved


def compare_render_to_photo(
    workspace: Workspace,
    project_id: str,
    render_id: str,
    photo_path: str,
    *,
    save_contact: bool = True,
) -> dict[str, Any]:
    """Compare a project render against a reference photo using Rec. 709 image metrics,
    actionable diagnostics, and an optional labelled side-by-side contact PNG."""
    project_dir = workspace.project_dir(project_id)
    if not contained(workspace.root, project_dir / "project.json").is_file():
        raise UnknownProject(project_id)
    if not render_id or "/" in render_id or "\\" in render_id or ".." in render_id:
        raise ValueError("Invalid render_id")

    renders_dir = contained(workspace.root, project_dir / "renders")
    render_path = contained(renders_dir, renders_dir / render_id / "render.png")
    if not render_path.is_file():
        raise ValueError(f"No render {render_id} found in project {project_id}")

    photo = _resolve_photo_path(workspace, project_dir, photo_path)
    render_img = _load_image(render_path)
    photo_img = _load_image(photo)

    render_metrics = compute_image_metrics(render_img)
    photo_metrics = compute_image_metrics(photo_img)
    deltas = {k: round(render_metrics[k] - photo_metrics[k], 4) for k in METRIC_KEYS}
    diagnostics = diagnose_comparison(render_metrics, photo_metrics, deltas)

    contact_path: Path | None = None
    if save_contact:
        r_stat = render_path.stat()
        p_stat = photo.stat()
        digest = hashlib.sha256(
            f"{render_id}:{r_stat.st_mtime_ns}:{photo}:{p_stat.st_mtime_ns}".encode()
        ).hexdigest()[:16]
        comparisons_dir = contained(workspace.root, project_dir / ".cache" / "comparisons")
        contact_path = contained(comparisons_dir, comparisons_dir / f"{digest}.png")
        contact_img = _build_contact_sheet(render_img, photo_img, render_id, photo.name)
        _save_atomic(contact_img, contact_path, "PNG")

    return {
        "render_id": render_id,
        "photo": str(photo),
        "render_metrics": render_metrics,
        "photo_metrics": photo_metrics,
        "deltas": deltas,
        "diagnostics": diagnostics,
        "contact_image": str(contact_path) if contact_path else None,
    }
