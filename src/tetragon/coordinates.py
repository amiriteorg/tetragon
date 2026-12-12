"""Explicit transforms from calibrated references to millimetres, and model to map coordinates."""

import math

from tetragon.models import Calibration, Site


def trace_points(
    calibration: Calibration,
    points: list[tuple[float, float]],
    origin: tuple[float, float],
    rotation_deg=0.0,
):
    if not points or len(points) > 1000:
        raise ValueError("Supply 1–1000 trace points")
    if not all(math.isfinite(v) for p in points + [origin] for v in p) or not math.isfinite(
        rotation_deg
    ):
        raise ValueError("Trace coordinates must be finite")
    angle = math.radians(rotation_deg)
    c, s = math.cos(angle), math.sin(angle)
    result = []
    for x, y in points:
        x = (x - origin[0]) * calibration.mm_per_unit
        y = -(y - origin[1]) * calibration.mm_per_unit
        result.append([c * x - s * y, s * x + c * y])
    return result


def model_to_map(site: Site, point: tuple[float, float, float]):
    if site.origin_easting_m is None or site.origin_northing_m is None:
        raise ValueError("Site origin has not been georeferenced")
    a = math.radians(site.north_angle_deg)
    x, y, z = point
    return [
        site.origin_easting_m + (math.cos(a) * x - math.sin(a) * y) / 1000,
        site.origin_northing_m + (math.sin(a) * x + math.cos(a) * y) / 1000,
        site.origin_elevation_m + z / 1000,
    ]


def map_to_model(site: Site, point: tuple[float, float, float]):
    """Inverse of model_to_map: EPSG:25832 map metres (and DVR90 elevation) to local mm."""
    if site.origin_easting_m is None or site.origin_northing_m is None:
        raise ValueError("Site origin has not been georeferenced")
    a = math.radians(site.north_angle_deg)
    easting, northing, elevation = point
    de_mm = (easting - site.origin_easting_m) * 1000
    dn_mm = (northing - site.origin_northing_m) * 1000
    return [
        math.cos(a) * de_mm + math.sin(a) * dn_mm,
        -math.sin(a) * de_mm + math.cos(a) * dn_mm,
        (elevation - site.origin_elevation_m) * 1000,
    ]
