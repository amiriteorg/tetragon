"""ETRS89 latitude/longitude and EPSG:25832 (UTM zone 32N on GRS80), both ways, without PROJ.

Krüger's series to third order in n, as in the UTM definition: within a few millimetres across
Denmark, Bornholm included. ETRS89 and WGS84 differ by well under a metre in Denmark, which is
far below what Street View or a geocoder resolves, so WGS84 inputs are taken as ETRS89.
"""

from __future__ import annotations

import math

A_AXIS = 6378137.0
FLATTENING = 1 / 298.257222101  # GRS80
K0 = 0.9996
FALSE_EASTING = 500000.0
CENTRAL_MERIDIAN_DEG = 9.0

_N = FLATTENING / (2 - FLATTENING)
_A = A_AXIS / (1 + _N) * (1 + _N**2 / 4 + _N**4 / 64)
_ALPHA = (
    _N / 2 - 2 * _N**2 / 3 + 5 * _N**3 / 16,
    13 * _N**2 / 48 - 3 * _N**3 / 5,
    61 * _N**3 / 240,
)
_BETA = (
    _N / 2 - 2 * _N**2 / 3 + 37 * _N**3 / 96,
    _N**2 / 48 + _N**3 / 15,
    17 * _N**3 / 480,
)
_DELTA = (
    2 * _N - 2 * _N**2 / 3 - 2 * _N**3,
    7 * _N**2 / 3 - 8 * _N**3 / 5,
    56 * _N**3 / 15,
)
_E = 2 * math.sqrt(_N) / (1 + _N)


def to_utm32(latitude: float, longitude: float) -> tuple[float, float]:
    """(easting, northing) in EPSG:25832 metres for ETRS89 degrees."""
    if (
        not (math.isfinite(latitude) and math.isfinite(longitude))
        or abs(latitude) >= 84
        or abs(longitude - CENTRAL_MERIDIAN_DEG) >= 85
    ):
        raise ValueError("Latitude and longitude must be finite, within ±84° and ±85° of 9°E")
    phi = math.radians(latitude)
    dlam = math.radians(longitude - CENTRAL_MERIDIAN_DEG)
    t = math.sinh(math.atanh(math.sin(phi)) - _E * math.atanh(_E * math.sin(phi)))
    xi_p = math.atan2(t, math.cos(dlam))
    arg = math.sin(dlam) / math.sqrt(1 + t * t)
    if abs(arg) >= 1.0:
        raise ValueError("Coordinate lies outside UTM zone 32N projection domain")
    eta_p = math.atanh(arg)
    xi, eta = xi_p, eta_p
    for j, alpha in enumerate(_ALPHA, start=1):
        xi += alpha * math.sin(2 * j * xi_p) * math.cosh(2 * j * eta_p)
        eta += alpha * math.cos(2 * j * xi_p) * math.sinh(2 * j * eta_p)
    return FALSE_EASTING + K0 * _A * eta, K0 * _A * xi


def from_utm32(easting: float, northing: float) -> tuple[float, float]:
    """(latitude, longitude) in ETRS89 degrees for EPSG:25832 metres."""
    if not (math.isfinite(easting) and math.isfinite(northing)):
        raise ValueError("Easting and northing must be finite")
    if abs(easting - FALSE_EASTING) > 10_000_000 or abs(northing) > 10_000_000:
        raise ValueError("Easting and northing are outside UTM zone 32N bounds")
    xi = northing / (K0 * _A)
    eta = (easting - FALSE_EASTING) / (K0 * _A)
    xi_p, eta_p = xi, eta
    for j, beta in enumerate(_BETA, start=1):
        xi_p -= beta * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= beta * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    chi = math.asin(max(-1.0, min(1.0, math.sin(xi_p) / math.cosh(eta_p))))
    phi = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(_DELTA, start=1))
    lam = math.atan2(math.sinh(eta_p), math.cos(xi_p))
    return math.degrees(phi), CENTRAL_MERIDIAN_DEG + math.degrees(lam)


def azimuth_deg(from_point: tuple[float, float], to_point: tuple[float, float]) -> float:
    """True bearing in degrees from north, clockwise, between two nearby (lat, lon) points."""
    p1, p2 = math.radians(from_point[0]), math.radians(to_point[0])
    dl = math.radians(to_point[1] - from_point[1])
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360
