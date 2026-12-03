"""Hashed, contained raster intake and metric registration for native plan sheets."""

import base64
import hashlib
import math
import struct


def stage_sources(workspace, project):
    from tetragon.storage import contained

    images = {}
    refs = {r.id: r for r in project.references}
    for drawing in project.drawings:
        overlay = drawing.source_overlay
        if not overlay or overlay.reference_id in images:
            continue
        ref = refs[overlay.reference_id]
        directory = workspace.project_dir(project.id)
        path = contained(directory, directory / ref.relative_path)
        if path.stat().st_size > 25 * 1024 * 1024:
            raise ValueError("Source overlay exceeds 25 MiB")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != ref.sha256:
            raise ValueError("Source overlay hash mismatch")
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("Source overlays require PNG references")
        width, height = struct.unpack(">II", data[16:24])
        if not 0 < width <= 20000 or not 0 < height <= 20000 or width * height > 60_000_000:
            raise ValueError("Source overlay pixel count exceeds limit")
        images[ref.id] = base64.b64encode(data).decode("ascii")
    return images


def registration(drawing, project):
    overlay = drawing["source_overlay"]
    ref = next(r for r in project["references"] if r["id"] == overlay["reference_id"])
    calibration = ref["calibration"]
    scale = calibration["distance_mm"] / math.dist(calibration["start"], calibration["end"])
    x0, y0, x1, y1 = overlay["crop_px"]
    ox, oy = overlay["pixel_origin"]
    mx, my = overlay["model_origin_mm"]
    return (mx + (x0 - ox) * scale, my - (y0 - oy) * scale, (x1 - x0) * scale, (y1 - y0) * scale)


def svg_image(drawing, project, paper):
    from PySide import QtCore, QtGui

    overlay = drawing["source_overlay"]
    encoded = project.get("_source_images", {}).get(overlay["reference_id"])
    if not encoded:
        raise ValueError("Source image not staged; rebuild from the workspace")
    data = base64.b64decode(encoded, validate=True)
    image = QtGui.QImage.fromData(data, "PNG")
    x0, y0, x1, y1 = overlay["crop_px"]
    if image.isNull() or x1 > image.width() or y1 > image.height():
        raise ValueError("Source overlay crop extends outside the PNG")
    crop = image.copy(x0, y0, x1 - x0, y1 - y0)
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.WriteOnly)
    if not crop.save(buffer, "PNG"):
        raise ValueError("Cannot prepare source overlay")
    image_data = base64.b64encode(bytes(buffer.data())).decode("ascii")
    x, y, w, h = registration(drawing, project)
    px, py = paper((x, y, drawing["position_mm"]))
    scale = drawing["scale"]
    return f'<image class="original-plan" x="{px}" y="{py}" width="{w / scale}" height="{h / scale}" preserveAspectRatio="none" xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="data:image/png;base64,{image_data}"/>'
