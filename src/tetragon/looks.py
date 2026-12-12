"""Looks: named, versioned render settings that turn Tetragon's physical parts into a good
image without an expert (photoreal render packs, step 4).

A look is a JSON file shipped with the package, `data/looks/<id>@<version>.json`: a gate and
metering profile, a rule for the sun (an elevation band, months, morning or evening) and plain
RenderOptions values. A released version is never edited; a change is a new version. Asked
for by `RenderOptions.look` ("summer-golden", or "summer-golden@1" for that version), a look
resolves into plain options before Blender runs: options the caller set win, the sun is
solved for the site's place, and the report records where every value came from.

Asset packs (render-packs/) stay immutable bundles of files; looks hold no files.
"""

from __future__ import annotations

import json
import math
import re
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from tetragon.models import Model

LOOKS = Path(__file__).with_name("data") / "looks"
LOOK_REF = re.compile(r"^([a-z0-9][a-z0-9-]{0,63})(?:@([1-9][0-9]{0,3}))?$")
PROFILE = Literal["daylight_street", "aerial_oblique", "overcast", "blue_hour", "interior"]


class SunRule(Model):
    """When the sun stands as a look wants it: its elevation within `elevation_deg`, on the
    21st of the first of `months` that has such a time, `prefer`ring the evening or the
    morning, then `fallback_months`. With a facade bearing (the direction the hero facade
    faces, from the camera), the sun must also stand `facade_incidence_deg` off it, to one
    side, so the light rakes across the facade instead of falling flat on it."""

    elevation_deg: tuple[
        Annotated[float, Field(ge=-18, le=80)], Annotated[float, Field(ge=-18, le=80)]
    ]
    months: Annotated[list[Annotated[int, Field(ge=1, le=12)]], Field(min_length=1, max_length=12)]
    fallback_months: list[Annotated[int, Field(ge=1, le=12)]] = Field(default_factory=list)
    prefer: Literal["evening", "morning"] = "evening"
    facade_incidence_deg: (
        tuple[Annotated[float, Field(ge=0, le=90)], Annotated[float, Field(ge=0, le=90)]] | None
    ) = None

    @model_validator(mode="after")
    def _bands(self):
        if self.elevation_deg[0] >= self.elevation_deg[1]:
            raise ValueError("elevation_deg runs from low to high")
        band = self.facade_incidence_deg
        if band and band[0] >= band[1]:
            raise ValueError("facade_incidence_deg runs from low to high")
        return self


class Look(Model):
    schema_version: Literal[1] = 1
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
    version: Annotated[int, Field(ge=1, le=9999)]
    title: Annotated[str, Field(min_length=1, max_length=80)]
    intent: Annotated[str, Field(min_length=1, max_length=400)]
    # The look gates' bands and exposure metering (tetragon.look_gates).
    profile: PROFILE
    sun: SunRule | None = None
    # Plain RenderOptions values (validated as such); no camera, sizes or the look itself.
    options: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def _options(self):
        from tetragon.rendering import RenderOptions

        banned = {
            "look",
            "width",
            "height",
            "samples",
            "camera_location_m",
            "camera_target_m",
            "sun",
            "gate_profile",
        } & set(self.options)
        if banned:
            raise ValueError(f"A look does not set {', '.join(sorted(banned))}")
        RenderOptions.model_validate(self.options)
        return self


@cache
def _catalogue():
    looks = {}
    for path in sorted(LOOKS.glob("*.json")):
        look = Look.model_validate(json.loads(path.read_text()))
        if path.stem != f"{look.id}@{look.version}":
            raise ValueError(f"{path.name} holds {look.id}@{look.version}")
        looks[(look.id, look.version)] = look
    return looks


def list_looks():
    """The shipped looks, latest versions first per id: id, version, title, intent, profile
    and whether the sun is solved."""
    rows = sorted(_catalogue().values(), key=lambda look: (look.id, -look.version))
    return [
        {
            "id": look.id,
            "version": look.version,
            "ref": f"{look.id}@{look.version}",
            "title": look.title,
            "intent": look.intent,
            "profile": look.profile,
            "sun": look.sun.model_dump(mode="json") if look.sun else None,
        }
        for look in rows
    ]


def load_look(ref):
    """A look by "id" (its latest version) or "id@version"."""
    match = LOOK_REF.match(ref or "")
    if not match:
        raise ValueError(f"Look reference {ref!r} is not id or id@version")
    name, version = match[1], match[2]
    versions = sorted(v for (i, v) in _catalogue() if i == name)
    if not versions:
        known = sorted({i for (i, _) in _catalogue()})
        raise ValueError(f"Unknown look {name!r}; one of {', '.join(known)}")
    chosen = int(version) if version else versions[-1]
    if chosen not in versions:
        raise ValueError(f"Look {name} has no version {chosen}; it has {versions}")
    return _catalogue()[(name, chosen)]


def _angle(a, b):
    """Signed difference a - b of two bearings, in -180..180 degrees."""
    return (a - b + 180) % 360 - 180


def solve_sun(rule, latitude_deg, longitude_deg, year, facade_bearing_deg=None):
    """The time (UTC) a SunRule asks for at a place: on the 21st of each of its months in
    turn (then its fallback months), the times every two minutes whose sun stands in the
    elevation band (and, with a facade bearing, off the facade by the incidence band, in front
    of it), in the preferred half of the day; the one nearest the band's middle wins. Without
    one anywhere, the facade rule is dropped (front light: the sun's raking angle is not
    met) and it searches again. Returns the time, the sun's azimuth and elevation, the month
    used and what was given up, or raises ValueError when no month has the band at all."""
    from tetragon.rendering import solar_position

    low, high = rule.elevation_deg
    middle = (low + high) / 2

    def search(months, facade):
        for month in months:
            # From the place's mean midnight: its evening stays in the day searched.
            day = datetime(year, month, 21, tzinfo=UTC) - timedelta(
                minutes=round(4 * longitude_deg)
            )
            noon = day + timedelta(hours=12)
            best = None
            for step in range(0, 24 * 30):
                when = day + timedelta(minutes=2 * step)
                azimuth, elevation = solar_position(when, latitude_deg, longitude_deg)
                if not low <= elevation <= high:
                    continue
                evening = when > noon
                if evening != (rule.prefer == "evening"):
                    continue
                if facade is not None and rule.facade_incidence_deg:
                    off = abs(_angle(azimuth, facade))
                    if not rule.facade_incidence_deg[0] <= off <= rule.facade_incidence_deg[1]:
                        continue
                score = abs(elevation - middle)
                if best is None or score < best[0]:
                    best = (score, when, azimuth, elevation)
            if best:
                return month, best
        return None

    months = list(rule.months) + [m for m in rule.fallback_months if m not in rule.months]
    given_up = []
    found = search(months, facade_bearing_deg)
    if found is None and facade_bearing_deg is not None and rule.facade_incidence_deg:
        given_up.append("facade_incidence")
        found = search(months, None)
    if found is None:
        raise ValueError(
            f"The sun never stands {low}..{high} degrees in the "
            f"{rule.prefer} in months {months} at latitude {latitude_deg:.2f}"
        )
    month, (_, when, azimuth, elevation) = found
    return {
        "time": when.isoformat(),
        "azimuth_deg": round(azimuth, 2),
        "elevation_deg": round(elevation, 2),
        "month": month,
        "fallback_month": month not in rule.months,
        "given_up": given_up,
        "facade_bearing_deg": facade_bearing_deg,
    }


LIT_WITHIN_DEG = 80.0  # a sun this far off a facade's bearing, or nearer, lights its face


def lighting_looks(look, facade_bearing_deg, latitude_deg, longitude_deg, year):
    """The other shipped looks (their latest versions) whose light reaches a facade of this
    bearing: those of `look`'s profile whose solved sun stands within LIT_WITHIN_DEG of it,
    and the overcast ones, whose soft light has no direction. Names, catalogue order."""
    out = []
    for name in sorted({i for (i, _) in _catalogue()}):
        if name == look.id:
            continue
        other = load_look(name)
        if other.sun is None or other.options.get("sky") == "overcast":
            out.append(f"{name} (no sun)")
            continue
        if other.profile != look.profile:
            continue
        try:
            sun = solve_sun(other.sun, latitude_deg, longitude_deg, year, facade_bearing_deg)
        except ValueError:
            continue
        if abs(_angle(sun["azimuth_deg"], facade_bearing_deg)) <= LIT_WITHIN_DEG:
            out.append(name)
    return out


def camera_facade_bearing(options, north_angle_deg):
    """The map bearing the hero facade faces, taken as from the camera's target back to the
    camera (the camera looks at it): None without an explicit camera."""
    location, target = options.get("camera_location_m"), options.get("camera_target_m")
    if not location or not target:
        return None
    dx, dy = location[0] - target[0], location[1] - target[1]
    if math.hypot(dx, dy) < 1e-6:
        return None
    a = math.radians(north_angle_deg)
    east = math.cos(a) * dx - math.sin(a) * dy
    north = math.sin(a) * dx + math.cos(a) * dy
    return round(math.degrees(math.atan2(east, north)) % 360, 2)


# Values past these, set by hand over a look, are reported as warnings (research report 5.2).
GUARDRAILS = {
    "sun_strength": ("max", 1.5),
    "weathering": ("max", 0.5),
    "aperture_fstop": ("min", 4.0),
}


def past_guardrails(given: dict, view=None) -> list[str]:
    """The values in `given` (the options a caller set) past GUARDRAILS, the photographic
    ranges: a sun over 1.5x, weathering over 0.5, or wider than f/4 except on a detail view."""
    past = []
    for key, (kind, limit) in GUARDRAILS.items():
        value = given.get(key)
        if value is None:
            continue
        if (kind == "max" and value > limit) or (
            kind == "min" and value < limit and view != "detail"
        ):
            past.append(f"{key} {value} is past the look's guardrail ({kind} {limit})")
    return past


def resolve(options, site, year=None, facade_bearing_deg=None):
    """RenderOptions with their look (options.look) resolved: the look's values under those
    the caller set (options.model_fields_set), its profile as gate_profile, and the sun solved
    for the site (its origin to latitude and longitude), raking the facade of bearing
    `facade_bearing_deg` (a shot's hero facade) or else the one the camera faces. Returns the resolved RenderOptions
    and the report's `look` record: id, version, title, where each set value came from, the
    solved sun and warnings. A caller's glazing replaces the look's glass_preset."""
    from tetragon.geodesy import from_utm32
    from tetragon.rendering import RenderOptions

    look = load_look(options.look)
    source = f"look:{look.id}@{look.version}"
    given = options.model_dump(mode="json", include=options.model_fields_set)
    merged = dict(look.options)
    if "glazing" in given:
        for key in ("glass_preset", "pane_tilt_deg", "pillow_mm"):
            merged.pop(key, None)
    merged.update(given)
    merged["look"] = f"{look.id}@{look.version}"
    resolved_from = {key: source for key in look.options if key in merged}
    resolved_from.update({key: "user" for key in given if key != "look"})
    if "gate_profile" not in given:
        merged["gate_profile"] = look.profile
        resolved_from["gate_profile"] = source
    sun = None
    shade = None  # (the facade's bearing, the place, the year) where the look's sun misses it
    if look.sun and "sun" not in given and look.options.get("sky") != "overcast":
        if site.get("origin_easting_m") is None:
            raise ValueError(
                f"Look {look.id} solves the sun for the site's place: give the project's "
                "site origin, or the sun"
            )
        latitude, longitude = from_utm32(site["origin_easting_m"], site["origin_northing_m"])
        north = float(site.get("north_angle_deg") or 0)
        bearing = (
            facade_bearing_deg
            if facade_bearing_deg is not None
            else camera_facade_bearing(merged, north)
        )
        sun = solve_sun(look.sun, latitude, longitude, year or datetime.now(UTC).year, bearing)
        if sun["given_up"]:
            shade = (bearing, latitude, longitude, year or datetime.now(UTC).year)
        merged["sun"] = {
            "time": sun["time"],
            "latitude_deg": round(latitude, 6),
            "longitude_deg": round(longitude, 6),
        }
        resolved_from["sun"] = source + " (solved)"
    result = RenderOptions.model_validate(merged)
    # What a look leaves unset was let through before it was resolved: settle it now.
    if result.agx_look and result.tone_mapping != "agx":
        raise ValueError("agx_look needs tone_mapping 'agx'")
    if result.agx_look == "auto" and result.exposure != "auto":
        raise ValueError("agx_look 'auto' is chosen on exposure 'auto''s probe")
    warnings = past_guardrails(given, result.view)
    if shade is not None:
        # No time of the look's lights the facade as it asks: say where its sun stands, and
        # which looks' light reaches the facade instead.
        bearing, latitude, longitude, year_used = shade
        off = abs(_angle(sun["azimuth_deg"], bearing))
        where = (
            "behind it: the facade stands in shade and the exposure lifts it, so the frame "
            "reads bright and pale"
            if off >= 90
            else "glancing across it"
        )
        lit = lighting_looks(look, bearing, latitude, longitude, year_used)
        warnings.append(
            f"No {look.id} sun rakes the facade facing {bearing % 360:.0f}°: its sun stands "
            f"{off:.0f}° off it, {where}. "
            + (f"Looks whose light reaches it: {', '.join(lit)}." if lit
               else "No other look's sun reaches it either.")
        )  # fmt: skip
    record = {
        "id": look.id,
        "version": look.version,
        "title": look.title,
        "profile": look.profile,
        "resolved_from": dict(sorted(resolved_from.items())),
        "sun": sun,
        "warnings": warnings,
    }
    return result, record
