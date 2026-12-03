"""Explicit plan/planar-photo measurements, with replayable controls and no model mutation."""

import math
from typing import Annotated, Literal

from pydantic import Field, model_validator

from tetragon.models import ID, Evidence, Model, Point2, Positive
from tetragon.source_review import verified_reference


class PhotoPlane(Model):
    # Corners correspond to top-left, top-right, bottom-right, bottom-left of one rectangle.
    corners: list[Point2] = Field(min_length=4, max_length=4)
    width_mm: Positive
    height_mm: Positive
    coplanar: Literal[True]
    evidence: Evidence

    @model_validator(mode="after")
    def convex(self):
        c = self.corners
        crosses = [
            (b[0] - a[0]) * (d[1] - b[1]) - (b[1] - a[1]) * (d[0] - b[0])
            for a, b, d in zip(c, c[1:] + c[:1], c[2:] + c[:2], strict=True)
        ]
        span = max(math.dist(a, b) for a in c for b in c)
        if (
            span < 1
            or min(abs(v) for v in crosses) < span * span * 1e-5
            or not (all(v > 0 for v in crosses) or all(v < 0 for v in crosses))
        ):
            raise ValueError(
                "Photo controls must form a nondegenerate convex quadrilateral in perimeter order"
            )
        if not self.evidence.note:
            raise ValueError(
                "Describe the control dimensions and why the selected points are coplanar"
            )
        return self


class DimensionTarget(Model):
    kind: Literal["element", "storey"] = "element"
    id: ID
    parameter: Literal[
        "length_mm",
        "width_mm",
        "height_mm",
        "thickness_mm",
        "projection_mm",
        "railing_height_mm",
        "frame_height_mm",
        "clear_height_mm",
        "head_above_floor_mm",
        "sill_above_floor_mm",
    ]


class Measurement(Model):
    start: Point2
    end: Point2
    page: Annotated[int, Field(ge=1, le=100000)]
    unit: Literal["pixel", "pdf_point"]
    point_uncertainty: Annotated[float, Field(ge=0, le=50)] = 0.5
    scale_uncertainty_mm: Annotated[float, Field(ge=0, le=100000)] | None = None
    photo_plane: PhotoPlane | None = None
    target: DimensionTarget | None = None


def photo_transform(plane):
    """Normalized four-point homography; the destination is the unit rectangle."""
    points = plane.corners
    center = [sum(p[i] for p in points) / 4 for i in (0, 1)]
    scale = max(math.dist(a, b) for a in points for b in points)
    matrix = []
    for (px, py), (u, v) in zip(points, [(0, 0), (1, 0), (1, 1), (0, 1)], strict=True):
        x, y = (px - center[0]) / scale, (py - center[1]) / scale
        matrix.extend(
            [[x, y, 1, 0, 0, 0, -u * x, -u * y, u], [0, 0, 0, x, y, 1, -v * x, -v * y, v]]
        )
    for col in range(8):
        pivot = max(range(col, 8), key=lambda row: abs(matrix[row][col]))
        matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        divisor = matrix[col][col]
        if abs(divisor) < 1e-10:
            raise ValueError("Unstable photo controls; choose a less oblique plane")
        matrix[col] = [v / divisor for v in matrix[col]]
        for row in range(8):
            if row != col:
                factor = matrix[row][col]
                matrix[row] = [
                    a - factor * b for a, b in zip(matrix[row], matrix[col], strict=True)
                ]
    h = [row[-1] for row in matrix]

    def transform(p, require_inside=True):
        x, y = (p[0] - center[0]) / scale, (p[1] - center[1]) / scale
        denominator = h[6] * x + h[7] * y + 1
        if abs(denominator) < 1e-8:
            raise ValueError("Point lies near the projective horizon")
        u, v = (
            (h[0] * x + h[1] * y + h[2]) / denominator,
            (h[3] * x + h[4] * y + h[5]) / denominator,
        )
        if require_inside and not (-1e-8 <= u <= 1 + 1e-8 and -1e-8 <= v <= 1 + 1e-8):
            raise ValueError("Measurement points must lie inside the calibrated photo plane")
        return [u * plane.width_mm, (1 - v) * plane.height_mm]

    return transform


def target_value(project, target):
    collection = project.elements if target.kind == "element" else project.storeys
    obj = next((e for e in collection if e.id == target.id), None)
    if obj is None:
        raise ValueError("Unknown measurement target")
    if target.parameter == "length_mm" and getattr(obj, "kind", None) == "wall":
        value = math.dist(obj.start, obj.end)
    elif target.parameter in ("head_above_floor_mm", "sill_above_floor_mm") and getattr(
        obj, "kind", None
    ) in ("window", "door"):
        wall = next(e for e in project.elements if e.id == obj.host)
        storey = next(s for s in project.storeys if s.id == obj.storey)
        value = wall.base_mm + obj.sill_mm - storey.finished_floor_offset_mm
        if target.parameter == "head_above_floor_mm":
            value += obj.height_mm
    else:
        value = getattr(obj, target.parameter, None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Target has no numeric value for this dimension")
    return value


def measure_reference(workspace, project, reference_id, measurement):
    request = Measurement.model_validate(measurement)
    ref, path = verified_reference(workspace, project, reference_id)
    if ref.kind not in ("plan", "image", "survey"):
        raise ValueError("Measure a plan, image or survey reference")
    if math.dist(request.start, request.end) < 1e-6:
        raise ValueError("Measurement points must be distinct")
    limits = []
    interval = None
    if request.photo_plane:
        if request.page != 1:
            raise ValueError(
                "A photo reference uses page 1; extract other raster frames explicitly"
            )
        if request.scale_uncertainty_mm is not None:
            raise ValueError(
                "Scalar scale uncertainty applies to plans; photo control uncertainty requires separate assessment"
            )
        if request.unit != "pixel" or path.suffix.lower() not in (
            ".png",
            ".jpg",
            ".jpeg",
            ".tif",
            ".tiff",
        ):
            raise ValueError(
                "Photo-plane measurements require a raster reference and pixel coordinates"
            )
        if set(request.photo_plane.evidence.source_ids) - {r.id for r in project.references}:
            raise ValueError("Photo control evidence refers to an unknown source")
        transform = photo_transform(request.photo_plane)
        a, b = transform(request.start), transform(request.end)
        distance = math.dist(a, b)
        samples = [distance]
        for index, p in enumerate((request.start, request.end)):
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                pt = transform(
                    (p[0] + dx * request.point_uncertainty, p[1] + dy * request.point_uncertainty),
                    False,
                )
                samples.append(math.dist(pt, b if index == 0 else a))
        sensitivity = max(abs(d - distance) for d in samples)
        limits += [
            "Valid only on the explicitly controlled plane; not for recesses, roof depth or other planes.",
            "Click sensitivity is local, not a confidence interval; control-point, lens and scale errors are not estimated.",
        ]
        method = "planar_photo_homography"
    else:
        cal = ref.calibration
        if cal is None or ref.kind == "image":
            raise ValueError(
                "Calibrate a plan first; perspective photos require explicit plane controls"
            )
        if request.page != cal.page or request.unit != cal.unit:
            raise ValueError("Measurement page/unit must match the stored calibration")
        length = math.dist(request.start, request.end)
        scale_length = math.dist(cal.start, cal.end)
        error = 2 * math.sqrt(2) * request.point_uncertainty
        if scale_length <= error:
            raise ValueError("Calibration span is too short for the stated point uncertainty")
        distance = length * cal.mm_per_unit
        sensitivity = error * cal.mm_per_unit
        if request.scale_uncertainty_mm is not None:
            known_error = request.scale_uncertainty_mm
            if known_error >= cal.distance_mm:
                raise ValueError("Scale uncertainty must be smaller than the known distance")
            interval = [
                max(0, length - error) * (cal.distance_mm - known_error) / (scale_length + error),
                (length + error) * (cal.distance_mm + known_error) / (scale_length - error),
            ]
        else:
            limits.append(
                "Scale-length uncertainty was not supplied; total uncertainty is unknown."
            )
        limits.append(
            "Interval assumes stated coordinate/scale error bounds and an undistorted plan; it is not survey certification."
        )
        method = "calibrated_plan"
    comparison = None
    if request.target:
        value = target_value(project, request.target)
        comparison = {
            **request.target.model_dump(),
            "model_value_mm": value,
            "difference_mm": distance - value,
            "within_assumed_interval": interval[0] <= value <= interval[1] if interval else None,
        }
    return dict(
        project_id=project.id,
        project_revision=project.revision,
        reference_id=ref.id,
        reference_sha256=ref.sha256,
        method=method,
        distance_mm=distance,
        click_sensitivity_mm=sensitivity,
        assumed_interval_mm=interval,
        comparison=comparison,
        replay=request.model_dump(mode="json"),
        evidence={
            "status": "estimated",
            "source_ids": list(
                dict.fromkeys(
                    [ref.id]
                    + (request.photo_plane.evidence.source_ids if request.photo_plane else [])
                )
            ),
            "note": "Source-derived measurement; review controls and applicability before applying.",
        },
        limits=limits,
        geometry_changed=False,
    )
