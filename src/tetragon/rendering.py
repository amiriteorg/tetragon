"""Bounded, credential-free Blender renders of immutable FreeCAD builds."""

import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AwareDatetime, Field, field_validator, model_validator

from tetragon.models import ID, Model
from tetragon.storage import atomic_json, contained, safe_build_id


class SunAt(Model):
    """When and where the sun stands: a local time with its UTC offset and the site's latitude
    and longitude, e.g. a Copenhagen summer afternoon, 2026-06-24T15:00:00+02:00 at 55.69 N,
    12.55 E."""

    time: AwareDatetime
    latitude_deg: Annotated[float, Field(ge=-90, le=90)]
    longitude_deg: Annotated[float, Field(ge=-180, le=180)]


Metres = Annotated[float, Field(ge=-5000, le=5000)]
# The weathering a photoreal render takes when neither it nor its look sets one: the looks'
# own (tetragon/data/looks), within looks.GUARDRAILS' 0.5. New balconies stay clean.
PHOTOREAL_WEATHERING = 0.3


class ContextHints(Model):
    """What a case knows about a neighbour, for a photoreal render's real-building dressing
    (RenderOptions.context_style "real"); anything left out is chosen from the neighbour's id,
    the same every render. `material`: its facade (red or yellow brick, light or dark render;
    tetragon.context_massing.facade_from_bbr maps BBR's ydervæg code onto it). `color`: its
    facade colour (#rrggbb, sRGB), over wall_color. `storeys`: above ground, the ground floor
    included. `shop_ground_floor`: shopfronts along its street faces, or a house's ground floor
    with entrance doors. `bays`: karnapper (canted bays) on its street faces, or none. `roof`:
    clay tile or slate."""

    material: Literal["red_brick", "yellow_brick", "light_render", "dark_render"] | None = None
    color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    storeys: Annotated[int, Field(ge=1, le=40)] | None = None
    shop_ground_floor: bool | None = None
    bays: bool | None = None
    roof: Literal["tile", "slate"] | None = None


class ContextBuilding(Model):
    """A neighbour's massing in model metres (tetragon.context_massing makes these from
    GeoDanmark outlines): walls from the ground up to eave_m round `ring`, flat at the eave, and
    a roof from `roof` (a simpler outline at the eave) up to `cap` at ridge_m (the same points,
    inset; `roof` itself for a flat roof). `party` flags each ring edge (ring[i] to ring[i + 1])
    on a party wall: a blank gable. `roof_color` and `wall_color` (#rrggbb, sRGB), where known
    (site_reference reads roofs from the orthophoto), replace the seeded context palette.
    `hints` steer a photoreal render's real-building dressing (ContextHints)."""

    id: Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,64}$")]
    ring: Annotated[list[tuple[Metres, Metres]], Field(min_length=3, max_length=400)]
    party: Annotated[list[bool], Field(max_length=400)]
    eave_m: Annotated[float, Field(ge=-100, le=500)]
    roof: Annotated[list[tuple[Metres, Metres]], Field(min_length=3, max_length=400)]
    cap: Annotated[list[tuple[Metres, Metres]], Field(min_length=3, max_length=400)]
    ridge_m: Annotated[float, Field(ge=-100, le=520)]
    roof_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    wall_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    hints: ContextHints | None = None

    @model_validator(mode="after")
    def _matching(self):
        if len(self.party) != len(self.ring) or len(self.cap) != len(self.roof):
            raise ValueError("A context building's party flags and cap must match its outlines")
        if self.ridge_m < self.eave_m:
            raise ValueError("A context building's ridge cannot be below its eave")
        return self


class StreetFront(Model):
    """A street along one facade, in model metres; illustrative, not surveyed. `line_m` runs along
    the facade's outer face, where the pavement starts, and `side` is the side of it the street
    lies on, walking from its first point to its second. Outward from the facade: the pavement
    (600 x 600 concrete slabs, its last `setts_m` granite setts by the kerb), an optional cycle
    track at kerb height behind a flush granite kerb, a 300 mm granite kerb standing 120 mm over
    the asphalt, then the carriageway with a dashed centre line, with an optional parking lane
    each side (asphalt, marked by a line). `symmetric` repeats the near side beyond the
    carriageway; otherwise a kerb ends it. The street runs `extend_m` past the line's ends, or to
    its mitre with another front (see street_layout)."""

    line_m: tuple[tuple[Metres, Metres], tuple[Metres, Metres]]
    side: Literal["left", "right"]
    pavement_m: Annotated[float, Field(ge=1, le=15)] = 3.5
    setts_m: Annotated[float, Field(ge=0, le=2)] = 0.3
    cycle_track_m: Annotated[float, Field(ge=1, le=5)] | None = None
    parking_m: Annotated[float, Field(ge=1.5, le=6)] | None = None
    carriageway_m: Annotated[float, Field(ge=3, le=40)] = 7
    symmetric: bool = True
    extend_m: Annotated[float, Field(ge=0, le=300)] = 50

    @model_validator(mode="after")
    def _section(self):
        if math.dist(*self.line_m) < 1:
            raise ValueError("A street front's line must be at least 1 m long")
        if self.setts_m > self.pavement_m - 0.6:
            raise ValueError("A street front's setts must leave the pavement a 600 mm slab")
        return self


class Planting(Model):
    """Front-garden planting in model metres; illustrative, not surveyed. A "hedge" is a clipped
    hedge on the ground along `points_m` (an open polyline), `width_m` thick and `height_m`
    tall, its top rounded: leaves over a dark core, its surface billowing up to `billow_m` in
    and out, and `flower_share` of its foliage flowers in `flower_color` (e.g. a forsythia in
    bloom). A "lawn" is mown grass inside `points_m` (a simple polygon, either winding), laid
    just over the ground."""

    kind: Literal["hedge", "lawn"]
    points_m: Annotated[list[tuple[Metres, Metres]], Field(min_length=2, max_length=200)]
    height_m: Annotated[float, Field(ge=0.2, le=4)] = 1.4
    width_m: Annotated[float, Field(ge=0.2, le=3)] = 0.7
    billow_m: Annotated[float, Field(ge=0, le=0.3)] | None = None  # a hedge's: None is 0.05
    flower_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    flower_share: Annotated[float, Field(ge=0, le=1)] = 0

    @model_validator(mode="after")
    def _shape(self):
        pairs = zip(self.points_m, self.points_m[1:], strict=False)
        if any(math.dist(a, b) < 0.1 for a, b in pairs):
            raise ValueError("A planting's points must be at least 0.1 m apart")
        if self.kind == "lawn" and (
            len(self.points_m) < 3 or abs(_signed_area(self.points_m)) < 0.25
        ):
            raise ValueError("A lawn needs a polygon of at least 0.25 m2")
        if (self.flower_share > 0) != (self.flower_color is not None):
            raise ValueError("A hedge's flowers need both a flower_color and a flower_share")
        if self.kind == "lawn" and (self.flower_share or self.billow_m is not None):
            raise ValueError("Flowers and billowing are a hedge's")
        return self


def _signed_area(points):
    return (
        sum(
            ax * by - bx * ay
            for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1], strict=True)
        )
        / 2
    )


def planting_layout(plantings):
    """The plantings (Planting or its fields) for the Blender worker. A hedge becomes one
    `segment` per polyline leg: its plan `centre_m`, `length_m` along `angle_deg`, `width_m` and
    `height_m`, each leg running on half the width past an inner corner so the legs close there.
    A lawn becomes plan `triangles` (ear clipping; counter-clockwise) that tile its polygon,
    with its `area_m2`."""
    layout = []
    for planting in (Planting.model_validate(p) for p in plantings):
        points = [tuple(p) for p in planting.points_m]
        if planting.kind == "hedge":
            segments = []
            last = len(points) - 2
            for i, (a, b) in enumerate(zip(points, points[1:], strict=False)):
                length = math.dist(a, b)
                tx, ty = (b[0] - a[0]) / length, (b[1] - a[1]) / length
                back = planting.width_m / 2 if i > 0 else 0
                ahead = planting.width_m / 2 if i < last else 0
                mid = (length + ahead - back) / 2
                segments.append(
                    dict(
                        centre_m=[a[0] + tx * mid, a[1] + ty * mid],
                        length_m=length + back + ahead,
                        angle_deg=math.degrees(math.atan2(ty, tx)),
                    )
                )
            layout.append(
                dict(
                    kind="hedge",
                    segments=segments,
                    width_m=planting.width_m,
                    height_m=planting.height_m,
                    billow_m=0.05 if planting.billow_m is None else planting.billow_m,
                    flower_color=planting.flower_color,
                    flower_share=planting.flower_share,
                )
            )
        else:
            if _signed_area(points) < 0:
                points = points[::-1]
            layout.append(
                dict(
                    kind="lawn",
                    triangles=[[list(p) for p in t] for t in _ear_clip(points)],
                    area_m2=round(_signed_area(points), 4),
                )
            )
    return layout


def _ear_clip(points):
    """Triangles tiling a simple counter-clockwise polygon."""

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    def inside(p, a, b, c):
        return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

    ring, triangles = list(points), []
    while len(ring) > 3:
        for i in range(len(ring)):
            a, b, c = ring[i - 1], ring[i], ring[(i + 1) % len(ring)]
            if cross(a, b, c) <= 1e-12:
                continue
            if any(inside(p, a, b, c) for p in ring if p not in (a, b, c)):
                continue
            triangles.append((a, b, c))
            del ring[i]
            break
        else:
            raise ValueError("A lawn's polygon must be simple")
    triangles.append(tuple(ring))
    return triangles


class Tree(Model):
    """Illustrative tree in model metres; not surveyed. Multi-level branching trunk and airy
    translucent leaf crown for courtyard or street renders."""

    position_m: tuple[Metres, Metres]
    height_m: Annotated[float, Field(ge=2.5, le=22)] = 7.0
    crown_radius_m: Annotated[float, Field(ge=1.0, le=7.5)] = 2.6
    species: Literal["deciduous", "linden", "elm", "plane", "birch", "blossom"] = "deciduous"
    seed: Annotated[int, Field(ge=0, le=65535)] = 0


class CourtyardProp(Model):
    """Illustrative Copenhagen courtyard or street furnishing in model metres; not surveyed.
    Supports slatted timber picnic tables, park benches, bicycle racks with parked city bikes,
    Christiania cargo bikes, cast-iron bollards, traffic lights, outdoor café parasols & sets,
    flagpoles, historic Copenhagen kiosks, pedestrian zebra crossings, planters, lamps & curbs.
    A `statue` is a standing figure `height_m` tall, cast in `finish` (gilt, bronze or stone),
    facing `rotation_deg` (0 along model +x) on a base `elevation_m` over the ground: a niche's
    or a pedestal's top."""

    kind: Literal[
        "picnic_table",
        "bench",
        "bike_rack",
        "cargo_bike",
        "bollard",
        "traffic_light",
        "cafe_set",
        "flagpole",
        "kiosk",
        "zebra_crossing",
        "planter",
        "curb",
        "street_lamp",
        "trash_can",
        "drain",
        "statue",
    ]
    position_m: tuple[Metres, Metres] | None = None
    rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0
    points_m: Annotated[list[tuple[Metres, Metres]], Field(min_length=2, max_length=200)] | None = (
        None
    )
    closed: bool = True
    width_m: Annotated[float, Field(ge=0.06, le=6.0)] = 0.14
    height_m: Annotated[float, Field(ge=0.03, le=12.0)] = 0.09
    count: Annotated[int, Field(ge=1, le=24)] = 4
    # A statue's base over the ground, and its finish.
    elevation_m: Annotated[float, Field(ge=0, le=200)] = 0
    finish: Literal["gilt", "bronze", "stone"] = "bronze"

    @model_validator(mode="after")
    def _shape(self):
        if self.kind == "curb":
            if not self.points_m:
                raise ValueError("A curb needs points_m")
            if self.position_m is not None:
                raise ValueError("A curb uses points_m, not position_m")
        else:
            if self.position_m is None:
                raise ValueError(f"A {self.kind} needs position_m")
            if self.points_m is not None:
                raise ValueError(f"A {self.kind} uses position_m, not points_m")
        return self


class Crowd(Model):
    """Illustrative passers-by in model metres, not surveyed: scale figures walking or standing
    on open ground inside `points_m` (a plaza, a pavement), about `per_100_m2` of them to
    100 m2, seeded. Each stands on the surface found under it; none lands on a bench, a step,
    a tree or another figure, or under or inside the building. They are modelled people,
    dressed and posed, made to read as people from about 10 m away; nearer, their faces and
    hands are simplified."""

    points_m: Annotated[list[tuple[Metres, Metres]], Field(min_length=3, max_length=200)]
    per_100_m2: Annotated[float, Field(gt=0, le=12)] = 1.0
    # The share standing still; the rest walk.
    standing_share: Annotated[float, Field(ge=0, le=1)] = 0.25
    # The way the walkers head (degrees from +x, counter-clockwise), half each way along it,
    # as on a pavement; None lets them cross in any direction, as on a plaza.
    heading_deg: Annotated[float, Field(ge=-360, le=360)] | None = None
    seed: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    # With an explicit camera, no figure nearer to it than this (m): the modelled figures hold
    # up from about 10 m; nearer, faces and hands are simplified.
    clear_of_camera_m: Annotated[float, Field(ge=8, le=200)] = 20.0


class TrafficLane(Model):
    """Illustrative traffic in model metres, not surveyed: cars, cyclists or mixed traffic along
    a lane's centre line `points_m`, all heading from its first point to its last (lay a lane
    per direction, on the side the country drives), about `per_100_m` of them every 100 m,
    seeded. "mixed" is cars with about one van in six and, on a lane of 80 m or more, one city
    bus. Each stands on the level road found under it, a car or van at least 8 m from the next,
    a bus 11 m and a bike 3 m; at dusk (lights_on) their lights glow. A `parked` lane is a
    parking lane instead: cars (on a "mixed" lane about one van in six, and no bus) parked nose
    to tail along it, 0.6-1.4 m apart, in bays of about 5.8 m of which about per_100_m in 100 m
    are taken, the empty ones seeded; each heading along the lane, within 0.1 m of it, unlit at
    dusk, and none within 12 m of an explicit camera."""

    kind: Literal["car", "bike", "mixed"]
    points_m: Annotated[list[tuple[Metres, Metres]], Field(min_length=2, max_length=200)]
    per_100_m: Annotated[float, Field(gt=0, le=30)] = 2.0
    seed: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    parked: bool = False

    @model_validator(mode="after")
    def _parked_cars(self):
        if self.parked and self.kind == "bike":
            raise ValueError("A parked lane parks cars and vans; bikes stand in bike racks")
        return self


class RenderOptions(Model):
    # A named look (tetragon.looks), "id" for its latest version or "id@version": its values
    # under the options given here, its profile as gate_profile and its sun solved for the
    # site. The report's `look` gives where each value came from.
    look: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}(@[1-9][0-9]{0,3})?$")] | None = (
        None
    )
    view: Literal["garden", "street", "detail", "axonometric", "interior"] = "garden"
    # An interior view (tetragon.interiors): the room it is of. The camera stands at eye height
    # at the room's back, looking level at its widest windows, which open to the sky (no
    # illustrative room behind them, a light portal over each: open_window_ids).
    room: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    # The windows an interior view sees out of (set from `room`): no illustrative room box
    # behind them, and a light portal over each.
    open_window_ids: Annotated[list[str], Field(max_length=200)] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    # A camera solved from the model's facades (tetragon.shots) instead of placed by hand:
    # "street_eye" (a pedestrian's corner view on the sun's side), "elevation" (straight on,
    # 100 mm) or "aerial_oblique" (from above, side-lit, the horizon out of frame), of the
    # hero facade or of the facade holding wall `facade`. Its walls become the framed
    # elements. Not with an explicit camera; the report's `shot` gives the choice.
    shot: Literal["street_eye", "elevation", "aerial_oblique"] | None = None
    facade: ID | None = None
    # "courtyard" is paved ground only: no road or kerb, for balconies facing a courtyard.
    context: Literal["studio", "garden", "street", "courtyard"] = "studio"
    # The courtyard's ground (context "courtyard"): the pack's paving slabs, or asphalt for an
    # asphalted yard (scanned asphalt when photoreal, grained flat asphalt otherwise).
    courtyard_ground: Literal["paving", "asphalt"] = "paving"
    width: Annotated[int, Field(ge=320, le=3840)] = 1600
    height: Annotated[int, Field(ge=240, le=2160)] = 1000
    # Up to 256; an interior view, lit through its windows, up to 1024.
    samples: Annotated[int, Field(ge=8, le=1024)] = 64
    device: Literal["auto", "cpu"] = "auto"
    seed: Annotated[int, Field(ge=0, le=65535)] = 79
    # "paving" tints the courtyard or street ground (opt-in, for scanned paving).
    material_colors: dict[
        Literal["joinery", "metal", "zinc", "stone", "concrete", "plaster", "paving"],
        Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")],
    ] = Field(default_factory=dict, max_length=7)
    asset_pack: ID | None = None
    environment_rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0
    environment_strength: Annotated[float, Field(gt=0, le=10)] = 1
    # The view transform's exposure in EV: a number; None for the default (0 with an HDRI,
    # -2.3 without); or "auto", metered on a low-resolution probe render in the same Blender
    # run (see look_gates.METERING): the EV whose weighted median luma of sky, model and
    # context reads exposure_target, or the metering profile's. The report gives `exposure`.
    exposure: Annotated[float, Field(ge=-8, le=8)] | Literal["auto"] | None = None
    exposure_target: Annotated[float, Field(ge=0.15, le=0.75)] | None = None
    tone_mapping: Literal["agx", "neutral"] = "agx"
    terrain_elevation_m: Annotated[float, Field(ge=-1000, le=10000)] | None = None
    balcony_staging: bool = False
    frame_building: bool = False
    white_balance_kelvin: Annotated[float, Field(ge=2000, le=10000)] | None = None
    camera_azimuth_deg: Annotated[float, Field(ge=-80, le=80)] | None = None
    camera_height_m: Annotated[float, Field(ge=0.5, le=100)] | None = None
    # Frame these elements (e.g. a balcony stack) instead of the whole building.
    frame_element_ids: Annotated[list[ID], Field(min_length=1, max_length=500)] | None = None
    # Opt-in realism; the defaults keep the earlier look. Galvanised is metallic zinc
    # with spangle; surface detail adds render grain and keeps textures under swatches.
    metal_finish: Literal["powder_coat", "galvanised"] = "powder_coat"
    surface_detail: bool = False
    # Old roof zinc. "weathered" is the earlier, fairly glossy metallic zinc, which mirrors the
    # sky; "patinated" is zinc under its matte grey carbonate patina, rough and mostly diffuse,
    # so dormer cheeks and fronts in shade read grey instead of sky-blue.
    zinc_finish: Literal["weathered", "patinated"] = "weathered"
    # Framed views: a lens override (the default is 48 mm, detail 45 mm) and converging
    # verticals, which tilt the camera instead of shifting the frame.
    camera_lens_mm: Annotated[float, Field(ge=12, le=200)] | None = None
    # The sensor's width (mm; 36 when unset): narrower, the same lens sees a narrower angle, as
    # a photo-matched oblique (tetragon.photo_match) does from a kilometre or two away.
    camera_sensor_mm: Annotated[float, Field(ge=1, le=36)] | None = None
    vertical_lines: Literal["parallel", "converging"] = "parallel"
    # Fit factor for framed views: 1.18 leaves the earlier breathing room; lower is tighter.
    frame_margin: Annotated[float, Field(ge=1.0, le=2.0)] = 1.18
    # Framed views: raise the building by this share of the frame height and refit it, leaving
    # ground below it (a cover page fades its bottom into text). 0 centres it, as before.
    frame_lift: Annotated[float, Field(ge=0, le=0.3)] = 0
    # Opt-in photographic finish; the defaults keep the earlier look. Rounded edges: a Cycles
    # bevel of this radius (thin parts at most 2 mm), so corners and cornices catch the light.
    edge_bevel_mm: Annotated[float, Field(gt=0, le=20)] | None = None
    # Contact shading: ambient occlusion darkens the albedo by up to this fraction where
    # surfaces meet (balcony slab on the wall, window reveals, the plinth on the paving).
    occlusion: Annotated[float, Field(ge=0, le=0.8)] = 0
    # "reflective" glazing reads as double glazing: twice a single pane's reflection over a
    # darker interior. "clear" is the earlier glass.
    glazing: Literal["clear", "reflective"] = "clear"
    # Opt-in photoreal glass (needs photoreal), whatever the weathering: "double_low_e" is
    # modern double glazing, "clear_single" historic single float glass (lightly green, wavy),
    # "reflective" solar-control office glazing. Each pane (a connected piece of a window's
    # glass) is tilted at random by up to pane_tilt_deg and bowed by pillow_mm at its centre,
    # so neighbouring panes mirror different slices of the street, as real panes do; None takes
    # the preset's. None keeps the earlier glass.
    glass_preset: Literal["clear_single", "double_low_e", "reflective"] | None = None
    pane_tilt_deg: Annotated[float, Field(ge=0, le=3)] | None = None
    pillow_mm: Annotated[float, Field(ge=0, le=6)] | None = None
    # The daylight in the rooms behind the windows (photoreal), as a multiple of the earlier:
    # about 2-3 lets rooms read through the glass by day. Lit rooms (lights_on) keep theirs.
    room_brightness: Annotated[float, Field(gt=0, le=4)] = 1
    # Windows (element ids) whose room behind is a stair or a hall: its box drawn plain, with no
    # art, lamps or plants, as a stairwell seen through its landing windows.
    plain_interior_ids: Annotated[list[str], Field(max_length=2000)] = Field(default_factory=list)
    # Compositor finish, in scene light before the view transform: a vignette darkening the
    # frame's sides and corners by about this fraction, and bloom over bright highlights.
    vignette: Annotated[float, Field(ge=0, le=0.5)] = 0
    bloom: Annotated[float, Field(ge=0, le=1)] = 0
    # Render at this multiple of the size and average down in linear light: crisper bars.
    supersample: Literal[1, 2] = 1
    # Opt-in summer daylight; the defaults keep the earlier look. The sun at this date, time and
    # place, turned into the model by the project's site.north_angle_deg. With an HDRI, its own
    # sun is clamped out of the sky, which turns to put its glow there, and a sun lamp carries
    # that measured energy, for crisp shadows; the sky texture's sun moves there otherwise.
    sun: SunAt | None = None
    # The sky: "auto" is the asset pack's HDRI by day and the physical sky without one or at
    # twilight, as before; "physical" the physical sky even with a pack (its materials stay);
    # "overcast" a CIE standard overcast sky, its zenith three times as bright as its horizon,
    # with no sun.
    sky: Literal["auto", "physical", "overcast"] = "auto"
    # The physical sky's air, dust and ozone (Blender's Sky Texture densities: dust about 1
    # clear, 2-3 a city's haze, 5 a city). None keeps Blender's.
    sky_air: Annotated[float, Field(ge=0, le=10)] | None = None
    sky_dust: Annotated[float, Field(ge=0, le=10)] | None = None
    sky_ozone: Annotated[float, Field(ge=0, le=10)] | None = None
    # A look for the AgX view transform (tone_mapping "agx"); None is AgX's base look. "auto"
    # chooses on exposure "auto"'s probe the least contrast of AUTO_CONTRAST_LOOKS that gives
    # the frame the tonal range photographs of its kind have (look_gates.PROFILES' range floor,
    # calibrated on photographs, plus AUTO_CONTRAST_MARGIN) without clipping its highlights.
    agx_look: (
        Literal[
            "auto",
            "punchy",
            "very_high_contrast",
            "high_contrast",
            "medium_high_contrast",
            "base_contrast",
            "medium_low_contrast",
            "low_contrast",
            "very_low_contrast",
        ]
        | None
    ) = None
    # Node weathering of the existing fabric, 0..1 (0.5 is subtle): grime in crevices and
    # corners, rain streaks below ledges, a splash zone at the foot of walls, tone variation and
    # patchiness in textured surfaces (the swatch keeps the mean colour), lichen on slates
    # facing north, zinc patina, grime along walls and joints in the paving, and varied rooms
    # behind the glass. Balcony steel, decks and screens stay clean. 0 is the earlier look; a
    # photoreal render that leaves it (and its look) unset weathers at PHOTOREAL_WEATHERING.
    weathering: Annotated[float, Field(ge=0, le=1)] = 0
    # Opt-in context massing: neighbouring buildings as plain volumes in a muted render grey,
    # with darker roofs, so the subject no longer stands alone on the paving. With
    # context_windows their non-party walls carry a faint window rhythm. Massing that holds the
    # camera or stands between it and the balconies or framed elements is cut away (listed in
    # the report's context_cut_away). Illustrative only. Up to 2000, for a city's worth round
    # a civic building (prepare_site_reference's context_radius_m); in a photoreal render
    # those past context_detail_m stay massing (context_style).
    context_buildings: Annotated[list[ContextBuilding], Field(max_length=2000)] | None = None
    context_windows: bool = False
    # Photoreal renders dress the neighbours within context_detail_m of the subject (plan
    # metres) as real buildings ("real", the default): brick in a block bond or render, per
    # building and weathered; shopfronts or entrance doors on street faces over a dark plinth;
    # holed windows with reveals, sills and lintels; belt courses and a corbelled or moulded
    # eave cornice; seeded karnapper and balconies on some facades (never on party walls);
    # zinc gutters and downpipes; tile or slate roofs with dormers, skylights and chimneys.
    # Those further out stay massing with painted windows. "plain" keeps every neighbour
    # massing (context_windows still paints windows). Illustrative, not surveyed; ContextHints
    # steer each building.
    context_style: Literal["real", "plain"] = "real"
    context_detail_m: Annotated[float, Field(ge=0, le=500)] = 90.0
    # The share of its roof_color (the orthophoto's colour, photographed in sun) a neighbour's
    # roof reflects: the photo already holds the light, so about 0.55 keeps a city's roofs from
    # going white in a sunlit aerial. 1 takes the colour as it is.
    context_roof_albedo: Annotated[float, Field(ge=0.2, le=1)] = 1.0
    # The sun lamp's strength as a multiple of the HDRI sun it replaces (or of the sky texture's
    # sun): more for harder summer light against the same sky fill. 1 keeps the measured sun.
    sun_strength: Annotated[float, Field(gt=0, le=5)] = 1
    # The share of rooms behind the windows with their lights on, and street lamps lit when
    # any are: 0 by day; about 0.4-0.7 at dusk, with a sun just below the horizon (which turns
    # the sky into the physical twilight sky).
    lights_on: Annotated[float, Field(ge=0, le=1)] = 0
    # Facade floodlighting at night: warm uplights in the ground below the ground-floor windows,
    # and washers across the street lighting the wall above them.
    floodlights: bool = False
    # Recolour element display colours in this render only (drawings keep the project's):
    # e.g. {"#8c8270": "#a58a55"} warms a facade brick swatch for a summer look.
    display_color_map: Annotated[
        dict[
            Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")],
            Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")],
        ],
        Field(max_length=64),
    ] = Field(default_factory=dict)
    # Even out a scanned brick, slate or paving map's row-to-row and column-to-column tone (a
    # course lighter than the next reads as stripes up a tall wall); each unit's own tone stays.
    flatten_banding: bool = False
    # Even out the patches of darker and lighter units in a scanned brick, slate or paving map
    # over a quarter of the map (repeated, a cluster of darker bricks lines up into diagonal
    # bands across a wall); after flatten_banding when both are on. Each unit's own tone and the
    # joints stay.
    flatten_tone: bool = False
    # With a scanned brick, head arches (stik) as bricks on end with radial joints in tones
    # taken from the scan; otherwise they keep the scan's horizontal courses, as before.
    stik_on_end: bool = False
    # Colour saturation, scaled in scene light before the view transform (AgX greys colours a
    # little); greys and whites stay neutral. 1 leaves colours as they are.
    saturation: Annotated[float, Field(ge=0.5, le=2)] = 1
    # An explicit perspective camera (model metres) aimed at a target, instead of fitting a
    # framing: e.g. a corner of a closed courtyard that no framing distance reaches. With
    # vertical_lines "parallel" the camera stays level and the frame shifts onto the target.
    # camera_lens_mm sets the lens; framed elements still feed the report's framing.
    camera_location_m: tuple[Metres, Metres, Metres] | None = None
    camera_target_m: tuple[Metres, Metres, Metres] | None = None
    # Opt-in streets along the listed facades for context "street", instead of the one road in
    # front of the facade the balconies face: a corner building gets both its streets, joined at
    # the corner (see street_layout). Illustrative, not surveyed.
    street_fronts: Annotated[list[StreetFront], Field(min_length=1, max_length=8)] | None = None
    # Opt-in photographic camera. Depth of field at this f-number (Blender's 36 mm sensor), in
    # focus at focus_distance_m from the camera or, by default, on the camera's target: the
    # framed elements, or camera_target_m. None keeps everything sharp.
    aperture_fstop: Annotated[float, Field(ge=1, le=32)] | None = None
    focus_distance_m: Annotated[float, Field(gt=0, le=2000)] | None = None
    # The lens's character, in the compositor (Blender's Lens Distortion): barrel distortion
    # (positive; negative is pincushion) and lateral chromatic aberration. 0 is a perfect lens.
    lens_distortion: Annotated[float, Field(ge=-0.05, le=0.05)] = 0
    chromatic_aberration: Annotated[float, Field(ge=0, le=0.05)] = 0
    # Reflections of a street instead of the empty sky: glossy rays (glass, metal) see the asset
    # pack's reflection_environment, while the camera, diffuse light and the sun keep its
    # environment. Needs an asset pack that has one.
    street_reflections: bool = False
    # The reflection HDRI's own turn about the vertical (it decides what the glass catches: a
    # sunlit facade, the street, the sky), independent of the sky's.
    reflection_rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0
    # Opt-in front gardens on the street or courtyard ground: clipped hedges and lawns where
    # the site has them (e.g. traced from photos and an orthophoto). Illustrative, not surveyed.
    plantings: Annotated[list[Planting], Field(min_length=1, max_length=200)] | None = None
    # Opt-in photorealistic shader, multi-bounce Cycles lighting, anti-tiled plaster, Danish clay
    # pantile relief, 3D parallax window interiors and float-glass waviness. False keeps prior look.
    photoreal: bool = False
    # Opt-in illustrative trees and courtyard furnishings (picnic tables, benches, bike racks,
    # planters, granite lawn curbs, street lamps). Illustrative only, not surveyed.
    trees: Annotated[list[Tree], Field(min_length=1, max_length=60)] | None = None
    courtyard_props: Annotated[list[CourtyardProp], Field(min_length=1, max_length=200)] | None = (
        None
    )
    # Opt-in passers-by (see Crowd): illustrative scale figures for the middle distance.
    crowds: Annotated[list[Crowd], Field(min_length=1, max_length=20)] | None = None
    # Opt-in traffic (see TrafficLane): illustrative cars and cyclists along their lanes.
    traffic: Annotated[list[TrafficLane], Field(min_length=1, max_length=40)] | None = None
    # Street life (tetragon.street_life), on by default for photoreal renders: along each of
    # the street_fronts, parked cars and vans, sparse moving cars and cyclists, passers-by,
    # street trees in kerbed bulb-outs, lamp posts, bins, bike racks and corner bollards; in a
    # courtyard, bikes in racks, bins, planters and a tree. None stands between the camera and a
    # balcony or a framed element, in the camera's near field, or in the building; the report's
    # street_life gives what was laid, what was left out for the view and the balconies'
    # visibility with and without it. It comes on top of the case's own trees, crowds, traffic
    # and props. "fixtures", the default, lays the trees, furniture and courtyard props only:
    # no cars, cyclists or passers-by (user, 2026-12-11: the generated people and cars let a
    # sales render down). "auto" adds them; "off" leaves the street as before.
    street_life: Literal["auto", "fixtures", "off"] = "fixtures"
    # How busy "auto"'s street is: its moving cars, cyclists and passers-by at this many times
    # their usual density (parked cars and the fixtures stay as they are). 0.3 a quiet evening
    # street, 2 a busy shopping street. Only with street_life "auto".
    street_density: Annotated[float, Field(ge=0.1, le=3)] = 1.0
    # Physics-based camera & atmospheric finishing (opt-in): subtle full-frame sensor micro-grain,
    # Cycles atmospheric mist haze over distance, and physical aperture iris blade count.
    film_grain: Annotated[float, Field(ge=0, le=0.1)] = 0
    aerial_haze: Annotated[float, Field(ge=0, le=0.2)] = 0
    # Koschmieder meteorological optical range in km (0.5..80): physically based exponential
    # transmittance T = exp(-3.912 * Z / (visibility_km * 1000)) blended toward sky-matched
    # horizon airlight in the compositor (including twilight). When set, replaces aerial_haze.
    visibility_km: Annotated[float, Field(ge=0.5, le=80)] | None = None
    # Keep the render's Blender scene (scene.blend, ~1 GB for a city scene) beside its image.
    # False skips it: the image and report are published without a scene file or its hash, for
    # frames, previews and pipelines that only need the picture.
    keep_scene: bool = True
    # Look gates (see tetragon.look_gates): "report" measures the final image (luma, clipping,
    # contrast, colourfulness, the pale share; through an object index pass, the model and its
    # glass) and records it against draft bands in the report's look_gates. It never blocks,
    # and the image is unchanged. "off" skips it. gate_profile picks the bands; None infers
    # them from the sun and camera (see look_gates.infer_profile).
    gates: Literal["report", "off"] = "report"
    # Guardrails (looks.GUARDRAILS), the photographic ranges: a sun over 1.5x, weathering over
    # 0.5, or wider than f/4 on architecture. "warn" renders past them and says so in the
    # look's warnings, as before; "refuse" refuses a render set past them unless
    # override_reason says why, which the report keeps.
    guardrails: Literal["warn", "refuse"] = "warn"
    override_reason: Annotated[str, Field(min_length=3, max_length=300)] | None = None
    gate_profile: (
        Literal["daylight_street", "aerial_oblique", "overcast", "blue_hour", "interior"] | None
    ) = None
    aperture_blades: Annotated[int, Field(ge=0, le=16)] = 0
    # Optional model-aligned georeferenced orthophoto ground plane (from site_reference.py)
    # placed seamlessly around the building for realistic distant street/garden surroundings.
    ortho_ground_image: str | None = None
    ortho_ground_extent_m: tuple[Metres, Metres, Metres, Metres] | None = None
    # De-lighting the orthophoto: it was taken in sun, and the render lights it again, so its
    # sunlit paving reads near white and its baked shadows near black. At strength s its albedo
    # is 0.4^s * photo^(1 - s/2) (linear), its saturation raised by 0.3 s: at 1, sunlit paving
    # (0.5) becomes 0.28 and shade (0.04) 0.08, nearer real asphalt and stone. 0 keeps the
    # photo as it was.
    ortho_ground_delight: Annotated[float, Field(ge=0, le=1)] = 0.0
    # Read the project's prepared site reference (prepare_site_reference writes
    # site-reference/site_reference.json): its orthophoto ground and GeoDanmark neighbours fill
    # ortho_ground_image, ortho_ground_extent_m and context_buildings where they aren't given,
    # so they needn't be pasted in (with_site_reference).
    site_reference: bool = False

    @model_validator(mode="after")
    def _ortho_pair(self):
        if (self.ortho_ground_image is None) != (self.ortho_ground_extent_m is None):
            raise ValueError("ortho_ground_image and ortho_ground_extent_m go together")
        return self

    @model_validator(mode="after")
    def _streets(self):
        if self.street_fronts is not None:
            if self.context != "street":
                raise ValueError("street_fronts need context 'street'")
            street_separators(self.street_fronts)  # fronts that cannot be joined raise
        if self.plantings is not None and self.context not in ("street", "courtyard"):
            raise ValueError("plantings need context 'street' or 'courtyard'")
        if self.trees is not None and self.context not in ("street", "courtyard", "garden"):
            raise ValueError("trees need context 'street', 'courtyard' or 'garden'")
        if self.courtyard_props is not None and self.context not in ("street", "courtyard"):
            raise ValueError("courtyard_props need context 'street' or 'courtyard'")
        return self

    @model_validator(mode="after")
    def _photographic(self):
        if self.focus_distance_m is not None and self.aperture_fstop is None:
            raise ValueError("focus_distance_m needs aperture_fstop (depth of field)")
        if self.street_reflections and not self.asset_pack:
            raise ValueError("street_reflections need an asset pack with a reflection_environment")
        return self

    @model_validator(mode="after")
    def _glass(self):
        if self.glass_preset is None:
            if self.pane_tilt_deg is not None or self.pillow_mm is not None:
                raise ValueError("pane_tilt_deg and pillow_mm need a glass_preset")
            return self
        if not self.photoreal:
            raise ValueError("glass_preset needs photoreal")
        if self.glazing != "clear":
            raise ValueError("glass_preset replaces glazing 'reflective'; give one of them")
        return self

    @model_validator(mode="after")
    def _camera_pair(self):
        if (self.camera_location_m is None) != (self.camera_target_m is None):
            raise ValueError("camera_location_m and camera_target_m go together")
        if self.camera_location_m:
            if math.dist(self.camera_location_m, self.camera_target_m) < 0.1:
                raise ValueError("The camera target must be away from the camera")
            if (
                self.vertical_lines == "parallel"
                and math.hypot(
                    self.camera_target_m[0] - self.camera_location_m[0],
                    self.camera_target_m[1] - self.camera_location_m[1],
                )
                < 1e-4
            ):
                raise ValueError(
                    "vertical_lines 'parallel' cannot look straight up or down; use 'converging'"
                )
        return self

    @field_validator("display_color_map")
    @classmethod
    def _lower_keys(cls, value):
        return {k.lower(): v.lower() for k, v in value.items()}

    @model_validator(mode="after")
    def _interior(self):
        if (self.view == "interior") != (self.room is not None):
            raise ValueError("An interior view is of a room: give room with view 'interior'")
        if self.view == "interior" and self.shot is not None:
            raise ValueError("An interior view places its own camera in its room: leave shot out")
        if self.samples > 256 and self.view != "interior":
            raise ValueError("samples go up to 256; an interior view's up to 1024")
        return self

    @model_validator(mode="after")
    def _shot(self):
        if self.facade is not None and self.shot is None:
            raise ValueError("facade needs a shot")
        if self.shot is not None:
            placed = [
                name
                for name in (
                    "camera_location_m",
                    "camera_target_m",
                    "camera_lens_mm",
                    "camera_sensor_mm",
                    "camera_azimuth_deg",
                    "camera_height_m",
                    "frame_element_ids",
                )
                if getattr(self, name) is not None
            ]
            if placed:
                raise ValueError(f"A shot places the camera; leave out {', '.join(placed)}")
        return self

    @model_validator(mode="after")
    def _street_density(self):
        if self.street_density != 1.0 and self.street_life != "auto":
            raise ValueError(
                "street_density sets how busy street_life 'auto' is; it lays no cars, cyclists "
                f"or passers-by at '{self.street_life}'"
            )
        return self

    @model_validator(mode="after")
    def _sky(self):
        if self.sky == "overcast" and self.sun is not None:
            raise ValueError("An overcast sky has no sun; leave sun out")
        if self.sky == "overcast" and any(
            v is not None for v in (self.sky_air, self.sky_dust, self.sky_ozone)
        ):
            raise ValueError("sky_air, sky_dust and sky_ozone are the physical sky's")
        return self

    @model_validator(mode="after")
    def _metering(self):
        # With a look named and exposure left to it, the look supplies exposure: the merged
        # options are checked again once it is resolved (looks.resolve).
        left_to_look = self.look is not None and "exposure" not in self.model_fields_set
        if self.exposure_target is not None and self.exposure != "auto" and not left_to_look:
            raise ValueError("exposure_target needs exposure 'auto'")
        return self

    @model_validator(mode="after")
    def _look_needs_agx(self):
        # With a look named, what the caller left unset is the look's to give: these are
        # checked again once it is resolved (looks.resolve validates the merged options).
        unset = set() if self.look is None else {"tone_mapping", "exposure"} - self.model_fields_set
        if self.agx_look and self.tone_mapping != "agx" and "tone_mapping" not in unset:
            raise ValueError("agx_look needs tone_mapping 'agx'")
        if self.agx_look == "auto" and self.exposure != "auto" and "exposure" not in unset:
            raise ValueError("agx_look 'auto' is chosen on exposure 'auto''s probe")
        return self


def solar_position(when, latitude_deg, longitude_deg):
    """The sun's azimuth (degrees clockwise from true north) and elevation (degrees above the
    horizon, without refraction) at an aware datetime: NOAA's solar position equations, well
    within 0.1 degree of the ephemeris for 1950-2050."""
    utc = when.astimezone(UTC)
    day = utc.toordinal() + 1721424.5  # Julian day at 0h UTC
    minutes = utc.hour * 60 + utc.minute + utc.second / 60 + utc.microsecond / 6e7
    t = (day + minutes / 1440 - 2451545) / 36525
    rad = math.radians
    mean_longitude = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    centre = (
        math.sin(rad(anomaly)) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(rad(2 * anomaly)) * (0.019993 - 0.000101 * t)
        + math.sin(rad(3 * anomaly)) * 0.000289
    )
    node = rad(125.04 - 1934.136 * t)
    longitude = mean_longitude + centre - 0.00569 - 0.00478 * math.sin(node)
    obliquity = (
        23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
    ) + 0.00256 * math.cos(node)
    declination = math.asin(math.sin(rad(obliquity)) * math.sin(rad(longitude)))
    y = math.tan(rad(obliquity) / 2) ** 2
    l0, m = rad(mean_longitude), rad(anomaly)
    equation_of_time = 4 * math.degrees(
        y * math.sin(2 * l0)
        - 2 * eccentricity * math.sin(m)
        + 4 * eccentricity * y * math.sin(m) * math.cos(2 * l0)
        - 0.5 * y * y * math.sin(4 * l0)
        - 1.25 * eccentricity * eccentricity * math.sin(2 * m)
    )
    solar_minutes = (minutes + equation_of_time + 4 * longitude_deg) % 1440
    hour_angle = rad(solar_minutes / 4 - 180)
    latitude = rad(latitude_deg)
    elevation = math.asin(
        math.sin(latitude) * math.sin(declination)
        + math.cos(latitude) * math.cos(declination) * math.cos(hour_angle)
    )
    # Measured from south towards west, then turned to a bearing from north.
    azimuth = math.atan2(
        math.sin(hour_angle),
        math.cos(hour_angle) * math.sin(latitude) - math.tan(declination) * math.cos(latitude),
    )
    return (math.degrees(azimuth) + 180) % 360, math.degrees(elevation)


def sun_direction(azimuth_deg, elevation_deg, north_angle_deg):
    """Unit vector towards the sun in model coordinates. The map's east and north turn into the
    model by the site's north angle (clockwise from model +Y to north): the inverse of
    tetragon.coordinates.model_to_map."""
    a, azimuth, elevation = map(math.radians, (north_angle_deg, azimuth_deg, elevation_deg))
    east = math.sin(azimuth) * math.cos(elevation)
    north = math.cos(azimuth) * math.cos(elevation)
    return (
        math.cos(a) * east + math.sin(a) * north,
        -math.sin(a) * east + math.cos(a) * north,
        math.sin(elevation),
    )


def frame_target_ids(model, ids):
    known = {m["element_id"] for m in model["meshes"]}
    missing = sorted(set(ids) - known)
    if missing:
        raise ValueError(
            "Framing targets are unknown in the render mesh: " + ", ".join(missing[:5])
        )
    return list(ids)


def find_blender():
    configured = os.environ.get("TETRAGON_BLENDER")
    if configured:
        return Path(configured) if Path(configured).is_file() else None
    for value in (shutil.which("blender"), "/Applications/Blender.app/Contents/MacOS/Blender"):
        if value and Path(value).is_file():
            return Path(value)
    return None


def balcony_staging_plan(balconies, seed, include_compact=False):
    """Balanced visual occupancy, deterministic across camera views and input order."""
    min_width = 1.5 if include_compact else 2.8
    eligible = [b for b in balconies if b["width_m"] >= min_width and b["projection_m"] >= 1.2]
    ranked = sorted(eligible, key=lambda b: hashlib.sha256(f"{seed}:{b['id']}".encode()).digest())
    styles = ("empty", "plants", "bistro", "empty", "lounge", "herbs", "bistro", "minimal")
    compact_styles = ("empty", "plants", "empty", "herbs", "minimal", "plants")
    output = []
    for i, b in enumerate(ranked):
        digest = hashlib.sha256(f"balcony:{seed}:{b['id']}".encode()).digest()
        if b["width_m"] < 2.8:
            style = compact_styles[i % len(compact_styles)]
        elif b["projection_m"] < 1.4:
            style = ("empty", "plants", "empty", "herbs", "minimal")[i % 5]
        else:
            style = styles[i % len(styles)]
        output.append(
            dict(
                id=b["id"],
                style=style,
                seed=int.from_bytes(digest[:4], "big"),
                variation=digest[4] / 255,
            )
        )
    return sorted(output, key=lambda row: row["id"])


# Street layout, in metres. Granite kerbs: 300 mm at the asphalt, 150 mm between pavement and
# cycle track. Heights are against the pavement, which lies at the terrain: the asphalt a kerb
# below it, the paving round the street 10 mm below as the urban ground was, and every piece
# down into the urban ground, which drops 20 mm under the asphalt. Slabs run 3 m behind the
# facade line (chamfered corners and recesses are paved), plain paving to 100 m behind it and
# 50 m beyond the far side. Dashes of 3 m with 6 m gaps; 100 mm lines, 3 mm proud.
KERB_M, DIVIDER_M, KERB_HEIGHT_M = 0.3, 0.15, 0.12
GROUND_TOP_M, PIECE_BOTTOM_M = -0.01, -0.2
SLABS_BEHIND_M, BEHIND_M, BEYOND_M = 3.0, 100.0, 50.0
DASH_M, GAP_M, LINE_M, PAINT_M = 3.0, 6.0, 0.1, 0.003
# Markings stop this short of a crossing street's asphalt.
JUNCTION_CLEAR_M = 2.0
# Fronts within this angle of parallel and facing the same way lie on one street line.
PARALLEL_SIN = math.sin(math.radians(5))


def _frame(front):
    """A front's line start, unit direction along it, unit normal towards its street, length."""
    (ax, ay), (bx, by) = front.line_m
    length = math.hypot(bx - ax, by - ay)
    tx, ty = (bx - ax) / length, (by - ay) / length
    normal = (ty, -tx) if front.side == "right" else (-ty, tx)
    return (ax, ay), (tx, ty), normal, length


def _affine(a, point):
    return a[0] * point[0] + a[1] * point[1] + a[2]


def _distance_out(front):
    """d(p) = a . p + b: how far p lies out from a front's line towards its street."""
    (ox, oy), _, (nx, ny), _ = _frame(front)
    return (nx, ny, -(ox * nx + oy * ny))


def _one_street(first, second):
    """Whether two fronts lie on one street line: near parallel, facing the same way."""
    _, a, an, _ = _frame(first)
    _, b, bn, _ = _frame(second)
    return abs(a[0] * b[1] - a[1] * b[0]) < PARALLEL_SIN and an[0] * bn[0] + an[1] * bn[1] > 0


def street_separators(fronts):
    """For each front, the half-planes (a_x, a_y, b, keeping a . p + b >= 0) that part it from
    every other front. Two fronts meeting at a corner part along the mitre through the facade
    corner and the pavements' corner (where the facade lines, moved out by their pavements,
    cross): the corner's bisector for equal pavements. Fronts on opposite sides of a block part
    the same way, between them; fronts on one street line part half way between their ends.
    Raises ValueError for fronts that cannot be parted: overlapping on one street line, facing
    across one street, or lying on the same side of their mitre."""
    keep = [[] for _ in fronts]
    for i in range(len(fronts)):
        for j in range(i + 1, len(fronts)):
            first, second = fronts[i], fronts[j]
            (ao, at, _, al), (bo, bt, _, bl) = _frame(first), _frame(second)
            if _one_street(first, second):
                ends = sorted(
                    (at[0] * x + at[1] * y, k)
                    for k, (x, y) in enumerate(
                        (
                            ao,
                            (ao[0] + at[0] * al, ao[1] + at[1] * al),
                            bo,
                            (bo[0] + bt[0] * bl, bo[1] + bt[1] * bl),
                        )
                    )
                )
                if {k for _, k in ends[:2]} not in ({0, 1}, {2, 3}):
                    raise ValueError(f"Street fronts {i} and {j} overlap on one street line")
                cut = (ends[1][0] + ends[2][0]) / 2
                # The first front keeps its own end of the line.
                sign = 1 if ends[0][1] in (0, 1) else -1
                separator = (-sign * at[0], -sign * at[1], sign * cut)
            else:
                mid_a = (ao[0] + at[0] * al / 2, ao[1] + at[1] * al / 2)
                mid_b = (bo[0] + bt[0] * bl / 2, bo[1] + bt[1] * bl / 2)
                da, db = _distance_out(first), _distance_out(second)
                if abs(at[0] * bt[1] - at[1] * bt[0]) < PARALLEL_SIN and _affine(da, mid_b) > 0:
                    raise ValueError(
                        f"Street fronts {i} and {j} face each other across one street; give one "
                        "front (its symmetric far side lays the other side)"
                    )
                # Points where both lie equally far out, in pavements: the line through the
                # facade corner (both 0) and the pavements' corner (both 1).
                g = [
                    u / first.pavement_m - v / second.pavement_m
                    for u, v in zip(da, db, strict=True)
                ]
                norm = math.hypot(g[0], g[1])
                g = [v / norm for v in g]
                own, other = _affine(g, mid_a), _affine(g, mid_b)
                if own * other >= 0:
                    raise ValueError(
                        f"Street fronts {i} and {j} do not meet: each front's line must lie, "
                        "for the most part, on its own side of their corner"
                    )
                separator = tuple(g) if own > 0 else tuple(-v for v in g)
            keep[i].append(separator)
            keep[j].append(tuple(-v for v in separator))
    return keep


def _clip(polygon, half_plane):
    """The part of a convex polygon where a . p + b >= 0 (Sutherland-Hodgman)."""
    output = []
    for p, q in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        fp, fq = _affine(half_plane, p), _affine(half_plane, q)
        if fp >= 0:
            output.append(p)
        if (fp >= 0) != (fq >= 0):
            k = fp / (fp - fq)
            output.append((p[0] + k * (q[0] - p[0]), p[1] + k * (q[1] - p[1])))
    kept = [p for i, p in enumerate(output) if math.dist(p, output[i - 1]) > 1e-9]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(kept, kept[1:] + kept[:1], strict=True))
    return kept if len(kept) >= 3 and area > 2e-6 else []


def street_section(front):
    """A front's layers outward from its facade line, as (role, inner d, outer d, the d its
    texture starts from), and its asphalt's inner and outer d, in metres towards its street."""
    near = [("setts", front.setts_m)] if front.setts_m else []
    if front.cycle_track_m:
        near += [("kerb", DIVIDER_M), ("cycle_track", front.cycle_track_m)]
    near.append(("kerb", KERB_M))
    parking = front.parking_m or 0
    width = front.carriageway_m + parking * (2 if front.symmetric else 1)
    slabs = front.pavement_m - front.setts_m
    layers = [
        ("ground", -BEHIND_M, -SLABS_BEHIND_M, -SLABS_BEHIND_M),
        ("slabs", -SLABS_BEHIND_M, slabs, 0.0),
    ]
    d = slabs
    for role, size in near:
        layers.append((role, d, d + size, d))
        d += size
    asphalt = (d, d + width)
    layers.append(("asphalt", d, d + width, d))
    d += width
    # The far side mirrors the near: its courses start from the far building line.
    for role, size in (near[::-1] + [("slabs", slabs)]) if front.symmetric else [("kerb", KERB_M)]:
        layers.append((role, d, d + size, d + size))
        d += size
    layers.append(("ground", d, d + BEYOND_M, d))
    return layers, asphalt


def street_layout(fronts):
    """The street surfaces along `fronts` (StreetFront or its fields) for the Blender worker, as
    pieces: a convex counter-clockwise plan `polygon` in model metres with metre `uv` per vertex
    (slabs, setts and kerbs along the front from its line's start and across from the layer's
    own edge, so their courses follow each street and turn at a corner; model x and y for the
    rest, so asphalt grain runs on across a corner), `top_m` and `bottom_m` against the
    pavement, the material `role` of its top and of its `sides` (granite for every raised
    surface) and its `front`. Each front is a band of layers along its line, which every other
    front's separator cuts, so surfaces neither overlap nor leave gaps. At a corner the cycle
    track and kerb between a front's pavement and its asphalt end on the crossing street's kerb
    line, the asphalt running on into the junction, and markings stop short of the crossing
    street's asphalt. Nothing rises above the pavement."""
    fronts = [StreetFront.model_validate(f) for f in fronts]
    keep = street_separators(fronts)
    sections = [street_section(f) for f in fronts]
    return [p for i in range(len(fronts)) for p in _front_pieces(i, fronts, keep, sections)]


def _front_pieces(index, fronts, keep, sections):
    """One front's pieces for street_layout."""
    front = fronts[index]
    origin, along, out, length = _frame(front)
    start, end = -front.extend_m, length + front.extend_m
    pieces = []

    def rectangle(s0, s1, d0, d1):
        corners = [(s0, d0), (s1, d0), (s1, d1), (s0, d1)]
        points = [
            (origin[0] + s * along[0] + d * out[0], origin[1] + s * along[1] + d * out[1])
            for s, d in corners
        ]
        turn = along[0] * out[1] - along[1] * out[0]
        return points if turn > 0 else points[::-1]

    def add(role, polygon, top, ref, cuts=()):
        for half_plane in (*keep[index], *cuts):
            polygon = _clip(polygon, half_plane) if polygon else []
        if not polygon:
            return
        pieces.append(
            dict(
                front=index,
                role=role,
                sides="kerb" if top > -KERB_HEIGHT_M else role,
                top_m=top,
                bottom_m=PIECE_BOTTOM_M if role != "marking" else -KERB_HEIGHT_M - 0.01,
                polygon=[list(p) for p in polygon],
                uv=[
                    [
                        (x - origin[0]) * along[0] + (y - origin[1]) * along[1],
                        (x - origin[0]) * out[0] + (y - origin[1]) * out[1] - ref,
                    ]
                    if role in ("slabs", "setts", "kerb")
                    else [x, y]
                    for x, y in polygon
                ],
            )
        )

    # Other streets crossing this one, unless on one street line with it. Their asphalt lies
    # beyond `near` from their facade; this front's facade lies before it at a corner, beyond
    # `far` round an inner corner.
    layers, (inner, outer) = sections[index]
    middle = (origin[0] + along[0] * length / 2, origin[1] + along[1] * length / 2)
    crossings, clear = [], []
    for j, other in enumerate(fronts):
        if j == index or _one_street(front, other):
            continue
        distance, (near, far) = _distance_out(other), sections[j][1]
        nx, ny, b = distance
        if _affine(distance, middle) < near:
            crossings.append((nx, ny, b - near))
            clear.append((-nx, -ny, near - JUNCTION_CLEAR_M - b))
        else:
            clear.append((nx, ny, b - far - JUNCTION_CLEAR_M))
    for role, d0, d1, ref in layers:
        top = -KERB_HEIGHT_M if role == "asphalt" else GROUND_TOP_M if role == "ground" else 0.0
        polygon = rectangle(start, end, d0, d1)
        if role in ("kerb", "cycle_track") and d1 <= inner + 1e-9:
            # The cycle track and kerbs before the asphalt end on a crossing street's kerb line,
            # as a raised track ends at a junction: beyond it the asphalt runs on.
            for crossing in crossings:
                add("asphalt", _clip(polygon, crossing), -KERB_HEIGHT_M, inner)
                polygon = _clip(polygon, tuple(-v for v in crossing))
        add(role, polygon, top, ref)
    # A dashed centre line and solid lines along the parking lanes. They stop short of a
    # crossing street's asphalt, on the side of it this front's facade lies on (fronts on one
    # street line keep theirs).
    parking, period = front.parking_m or 0, DASH_M + GAP_M
    centre = inner + parking + front.carriageway_m / 2
    lines = [
        (centre, k * period, k * period + DASH_M)
        for k in range(math.floor(start / period), math.ceil(end / period))
    ]
    if parking:
        lines.append((inner + parking, start, end))
        if front.symmetric:
            lines.append((outer - parking, start, end))
    marks = [
        rectangle(max(s0, start), min(s1, end), d - LINE_M / 2, d + LINE_M / 2)
        for d, s0, s1 in lines
        if min(s1, end) - max(s0, start) > 0.01
    ]
    for mark in marks:
        add("marking", mark, -KERB_HEIGHT_M + PAINT_M, 0.0, clear)
    return pieces


# AgX looks agx_look "auto" tries, from the least contrast up, and how far past the profile's
# range floor it aims the final render. The probe (at most 480 px, 16 samples, denoised)
# reads a narrower range than the final render: by 0.035 and 0.037 on the Rådhus hero plaza
# (high and very high contrast, 2026-12-10), so the probe aims that much lower.
AUTO_CONTRAST_LOOKS = ("medium_high_contrast", "high_contrast", "very_high_contrast")
AUTO_CONTRAST_MARGIN = 0.02
AUTO_CONTRAST_PROBE_BIAS = 0.035


def exposure_meter(options, sun_position=None):
    """How the worker meters exposure "auto": the profile (gate_profile, else inferred), its
    target luma (exposure_target, else the profile's) and class weights; with agx_look "auto",
    the looks to try and the probe's tonal range and highlight clipping to choose one by (the
    profile's range floor plus AUTO_CONTRAST_MARGIN, less AUTO_CONTRAST_PROBE_BIAS; its
    clip_high ceiling). None otherwise."""
    if options.exposure != "auto":
        return None
    from tetragon.look_gates import METERING, PROFILES, infer_profile

    profile = options.gate_profile or infer_profile(options.model_dump(mode="json"), sun_position)
    target, weights = METERING[profile]
    meter = {
        "profile": profile,
        "target": options.exposure_target or target,
        "weights": weights,
    }
    if options.agx_look == "auto":
        bands = PROFILES[profile]
        meter["contrast"] = {
            "looks": list(AUTO_CONTRAST_LOOKS),
            "range": round(bands["range"][0] + AUTO_CONTRAST_MARGIN - AUTO_CONTRAST_PROBE_BIAS, 3),
            "clip_high": bands.get("clip_high", (None, 0.005))[1],
        }
    return meter


def with_site_planting(options: RenderOptions, project) -> RenderOptions:
    """The options with the project's own trees, hedges and lawns (models.SiteTree,
    SitePlanting) where they name none and their context takes them: the site the plans draw
    (tetragon.landscape) is the site the render shows."""
    changes = {}
    if (
        options.trees is None
        and project.get("trees")
        and options.context in ("street", "courtyard", "garden")
    ):
        changes["trees"] = [
            Tree(position_m=(t["position"][0] / 1000, t["position"][1] / 1000),
                 height_m=min(22.0, max(2.5, t.get("height_mm", 7000) / 1000)),
                 crown_radius_m=min(7.5, max(1.0, t.get("crown_radius_mm", 2600) / 1000)),
                 species=t.get("species", "deciduous"))
            for t in project["trees"][:60]
        ]  # fmt: skip
    if (
        options.plantings is None
        and project.get("plantings")
        and options.context in ("street", "courtyard")
    ):
        changes["plantings"] = [
            Planting(kind=p["kind"], points_m=[(x / 1000, y / 1000) for x, y in p["points"]],
                     height_m=min(4.0, p.get("height_mm", 1400) / 1000),
                     width_m=min(3.0, p.get("width_mm", 700) / 1000))
            for p in project["plantings"][:200]
        ]  # fmt: skip
    return options.model_copy(update=changes) if changes else options


def with_site_reference(options: RenderOptions, workspace, project_id) -> RenderOptions:
    """The options with the project's site reference bundle filling the orthophoto ground and
    the context buildings they don't give themselves."""
    directory = workspace.project_dir(project_id)
    path = contained(workspace.root, directory / "site-reference" / "site_reference.json")
    if not path.is_file():
        raise ValueError(
            "This project has no site reference; run prepare_site_reference first, or leave "
            "site_reference out"
        )
    bundle = json.loads(path.read_text())
    update = {}
    ground = bundle.get("ortho_ground") or {}
    if options.ortho_ground_image is None and ground.get("image"):
        image = Path(ground["image"])
        if not image.is_file():  # the project moved: the image sits beside its bundle
            image = path.parent / image.name
        update["ortho_ground_image"] = str(contained(workspace.root, image))
        update["ortho_ground_extent_m"] = ground["extent_m"]
    if options.context_buildings is None and bundle.get("context_buildings"):
        update["context_buildings"] = bundle["context_buildings"]
    return RenderOptions.model_validate(
        {**options.model_dump(mode="json", include=options.model_fields_set), **update}
    )


def _load_build(workspace, project_id, build_id):
    """A build's render mesh, report and site, checked: what every render of it reads."""
    directory = workspace.project_dir(project_id)
    safe_build_id(build_id)
    builds_dir = contained(directory, directory / "builds")
    source = contained(builds_dir, builds_dir / build_id)
    mesh = contained(source, source / "render-mesh.json")
    if not mesh.is_file():
        raise ValueError("Build has no render mesh; build with the mesh export first")
    if mesh.stat().st_size > 512 * 1024 * 1024:
        raise ValueError("Render mesh exceeds 512 MiB")
    report = json.loads(contained(source, source / "report.json").read_text())
    model = json.loads(mesh.read_text())
    if model["project_id"] != project_id or model["project_revision"] != report["project_revision"]:
        raise ValueError("Render mesh provenance does not match the build")
    # The build's own site fixes the model's orientation: north for the sun and the lichen.
    snapshot = contained(source, source / "project.json")
    site = (
        json.loads(snapshot.read_text())["site"]
        if snapshot.is_file()
        else workspace.load(project_id).site.model_dump()
    )
    return dict(
        directory=directory,
        source=source,
        mesh=mesh,
        report=report,
        model=model,
        snapshot=snapshot,
        site=site,
        north_angle=float(site.get("north_angle_deg") or 0),
    )


def _checked_ortho_ground(workspace, raw_path: str) -> Path:
    """Validate that an orthophoto ground image stays inside the workspace."""
    path = contained(workspace.root, Path(raw_path).expanduser())
    if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".tif", ".tiff"}:
        raise ValueError("ortho_ground_image must be a JPEG, PNG or TIFF image")
    if not path.is_file() or path.stat().st_size > 200_000_000:
        raise ValueError("ortho_ground_image must be an existing regular file under 200 MB")
    return path


def _resolve(workspace, project_id, options, build):
    """Options with their shot and look resolved and their sun placed: the options the worker
    renders, the report's look and shot records, and the sun's position."""
    if options.ortho_ground_image is not None:
        _checked_ortho_ground(workspace, options.ortho_ground_image)
    model, site, north_angle, snapshot = (
        build["model"],
        build["site"],
        build["north_angle"],
        build["snapshot"],
    )
    if options.frame_element_ids:
        frame_target_ids(model, options.frame_element_ids)
    hero, shot = None, None
    if options.view == "interior" and not options.camera_location_m:
        from tetragon.interiors import interior_shot

        project = (
            json.loads(snapshot.read_text())
            if snapshot.is_file()
            else workspace.load(project_id).model_dump(mode="json")
        )
        placed = interior_shot(project, options.room)
        update = {"camera_location_m": placed["camera_location_m"],
                  "camera_target_m": placed["camera_target_m"],
                  "open_window_ids": placed["window_ids"]}  # fmt: skip
        if options.camera_lens_mm is None:
            update["camera_lens_mm"] = placed["lens_mm"]
        explicit = options.model_dump(mode="json", include=options.model_fields_set)
        options = RenderOptions.model_validate({**explicit, **update})
        shot = {"interior": options.room, "edge": placed["edge"],
                "window_ids": placed["window_ids"]}  # fmt: skip
    if options.shot:
        from tetragon.shots import facades, hero_facade

        project = (
            json.loads(snapshot.read_text())
            if snapshot.is_file()
            else workspace.load(project_id).model_dump(mode="json")
        )
        runs = facades(project, north_angle)
        hero = hero_facade(runs, options.facade)
    given = options.model_dump(mode="json", include=options.model_fields_set)
    look = None
    if options.look:
        from tetragon.looks import resolve

        options, look = resolve(
            options, site, facade_bearing_deg=hero["bearing_deg"] if hero else None
        )
    elif options.photoreal and "weathering" not in given:
        # A photoreal sales render weathers the existing fabric as the looks do.
        options = options.model_copy(update={"weathering": PHOTOREAL_WEATHERING})
    if options.guardrails == "refuse" and not options.override_reason:
        from tetragon.looks import past_guardrails

        past = past_guardrails(given, options.view)
        if past:
            raise ValueError(
                "Refused past the photographic guardrails: " + "; ".join(past) + ". Bring "
                "them within, or give override_reason saying why"
            )
    sun_position = None
    if options.sun:
        azimuth, elevation = solar_position(
            options.sun.time, options.sun.latitude_deg, options.sun.longitude_deg
        )
        sun_position = dict(
            azimuth_deg=round(azimuth, 4),
            elevation_deg=round(elevation, 4),
            north_angle_deg=north_angle,
            direction=list(sun_direction(azimuth, elevation, north_angle)),
        )
    if hero:
        from tetragon.shots import facade_top, place

        kind = options.shot
        top = facade_top(model["meshes"], hero)
        placed, record = place(
            kind,
            hero,
            options.width,
            options.height,
            sun_position["direction"] if sun_position else None,
            options.terrain_elevation_m,
            top,
        )
        record["top_m"] = round(top, 3) if top is not None else None
        known = {m["element_id"] for m in model["meshes"]}
        framed = [wall for wall in hero["walls"] if wall in known]
        if framed:
            placed["frame_element_ids"] = framed
        # The placed camera reproduces the render without the shot.
        options = RenderOptions.model_validate(
            {**options.model_dump(mode="json", exclude={"shot", "facade"}), **placed}
        )
        shot = {
            "shot": kind,
            "facade": {
                k: hero[k]
                for k in ("id", "walls", "bearing_deg", "length_m", "z", "glazed_share", "score")
            },
            "alternatives": [
                {k: run[k] for k in ("id", "bearing_deg", "length_m", "score")}
                for run in runs
                if run["id"] != hero["id"]
            ][:3],
            **record,
        }
    return options, look, shot, sun_position


def _shot_request(options, north_angle, sun_position):
    """The per-shot part of the worker's request."""
    return {
        **options.model_dump(mode="json"),
        "north_angle_deg": north_angle,
        "sun_position": sun_position,
        "exposure_meter": exposure_meter(options, sun_position),
    }


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _stage(workspace, options, build, stage, request):
    """The worker, the mesh, the assets and request.json in the stage: the mesh's and
    worker's digests and the staged assets."""
    # Copy the input to bind the digest to exactly what the worker reads.
    shutil.copyfile(build["mesh"], stage / "mesh.json")
    digest = _file_sha256(stage / "mesh.json")
    worker = stage / "blender_worker.py"
    worker.write_bytes(Path(__file__).with_name("blender_worker.py").read_bytes())
    worker_sha256 = hashlib.sha256(worker.read_bytes()).hexdigest()
    assets = None
    if options.asset_pack:
        from tetragon.render_assets import stage_pack

        assets = stage_pack(workspace, options.asset_pack, stage)
    staging = balcony_staging_plan(
        build["model"].get("balconies", []), options.seed, include_compact=options.photoreal
    )
    photoreal_lib = None
    if options.photoreal:
        lib_dir = workspace.root / "render-assets" / "photoreal-lib"
        if (lib_dir / "manifest.json").is_file():
            photoreal_lib = str(lib_dir.resolve())
    from tetragon.street_life import plan as street_life_plan

    # A series' other shots look elsewhere: build all of it for them.
    life = street_life_plan(options, build["model"], cull=not request.get("series"))
    streets = street_layout(options.street_fronts) if options.street_fronts else []
    request = dict(request)
    if options.ortho_ground_image is not None:
        ortho_src = _checked_ortho_ground(workspace, options.ortho_ground_image)
        staged_ortho = contained(stage, stage / f"ortho_ground{ortho_src.suffix.lower()}")
        shutil.copyfile(ortho_src, staged_ortho)
        request["ortho_ground_image"] = str(staged_ortho)
    atomic_json(
        stage / "request.json",
        {
            **request,
            "assets": assets,
            "photoreal_lib": photoreal_lib,
            "balcony_layout": staging if options.balcony_staging else [],
            # The street life's kerbed bulb-outs are street pieces like the rest.
            "street_layout": streets + life.pop("pieces", []),
            "street_life_layout": life,
            "planting_layout": planting_layout(options.plantings) if options.plantings else [],
            "tree_layout": [t.model_dump(mode="json") for t in options.trees]
            if options.trees
            else [],
            "courtyard_prop_layout": [p.model_dump(mode="json") for p in options.courtyard_props]
            if options.courtyard_props
            else [],
        },
    )
    return digest, worker_sha256, assets


def _run_worker(executable, stage, timeout):
    env = {
        k: v
        for k, v in os.environ.items()
        if k in {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT"}
    }
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    try:
        result = subprocess.run(
            [
                str(executable),
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                "--python",
                str(stage / "blender_worker.py"),
                "--",
                str(stage),
            ],
            cwd=stage,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Render exceeded {timeout} seconds; no render published") from None
    if result.returncode or not (stage / "result.json").is_file():
        raise RuntimeError("Blender render failed; no render published")


def _checked_png(path, options, scene=None):
    """The render's PNG bytes, checked to be a PNG of the asked size (and its scene a .blend)."""
    expected = (path, scene) if scene else (path,)
    for item in expected:
        if not item.is_file() or not item.stat().st_size:
            raise RuntimeError("Blender returned an incomplete render")
    png = path.read_bytes()
    valid_blend = True
    if scene:
        with scene.open("rb") as stream:
            blend_header = stream.read(7)
        valid_blend = (
            blend_header == b"BLENDER"
            or blend_header.startswith(b"\x28\xb5\x2f\xfd")  # zstd-compressed .blend
            or blend_header.startswith(b"\x1f\x8b")  # gzip-compressed .blend
        )
    if (
        len(png) < 24
        or png[:8] != b"\x89PNG\r\n\x1a\n"
        or struct.unpack(">II", png[16:24]) != (options.width, options.height)
        or not valid_blend
    ):
        raise RuntimeError("Blender returned invalid image or scene data")
    return png


def _report(workspace, project_id, build_id, build, result, options, extra):
    """A render's report: the worker's result, provenance, the resolved options and its look
    gates. `extra` holds render_id, digests, assets, png, scene hash, sun, look and shot."""
    metadata = dict(result)
    metadata.update(
        render_id=extra["render_id"],
        build_id=build_id,
        project_id=project_id,
        project_revision=build["report"]["project_revision"],
        mesh_sha256=extra["digest"],
        worker_sha256=extra["worker_sha256"],
        options=options.model_dump(mode="json"),
        assets=extra["assets"],
        context_status="Illustrative landscape, not surveyed"
        if options.context == "garden"
        else "Illustrative streetscape, not surveyed"
        if options.context == "street"
        else "Illustrative paved courtyard, not surveyed"
        if options.context == "courtyard"
        else "Studio ground",
        material_status="Illustrative materials; not manufacturer verified",
        image_sha256=hashlib.sha256(extra["png"]).hexdigest(),
        scene_sha256=extra["scene_sha256"],
        is_current_revision=workspace.load(project_id).revision
        == build["report"]["project_revision"],
    )
    sun_position, look, shot = extra["sun_position"], extra["look"], extra["shot"]
    if sun_position:
        metadata["sun_position"] = sun_position
    if look:
        metadata["look"] = look
    if shot:
        metadata["shot"] = shot
    metrics = metadata.pop("look_metrics", None)
    if options.gates == "report":
        from tetragon.look_gates import infer_profile
        from tetragon.look_gates import report as gate_report

        profile = options.gate_profile or infer_profile(
            options.model_dump(mode="json"), sun_position
        )
        metadata["look_gates"] = gate_report(
            metrics, profile, "user" if options.gate_profile else "inferred"
        )
    return metadata


def _new_render_id():
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]


def render(workspace, project_id, build_id, options=None, progress=None):
    """Render a mesh build in Blender Cycles. `progress(message)`, if given, hears each stage
    as it starts."""
    progress = progress or (lambda message: None)
    progress("Preparing the scene")
    options = RenderOptions.model_validate(options or {})
    if options.site_reference:
        options = with_site_reference(options, workspace, project_id)
    build = _load_build(workspace, project_id, build_id)  # the build id checked first
    options = with_site_planting(options, workspace.load(project_id).model_dump(mode="json"))
    options, look, shot, sun_position = _resolve(workspace, project_id, options, build)
    executable = find_blender()
    if not executable:
        raise RuntimeError("Blender missing; set TETRAGON_BLENDER to its executable")
    directory = build["directory"]
    renders = contained(directory, directory / "renders")
    renders.mkdir(exist_ok=True)
    render_id = _new_render_id()
    with tempfile.TemporaryDirectory(prefix=".rendering-", dir=renders) as stage_name:
        stage = Path(stage_name)
        request = _shot_request(options, build["north_angle"], sun_position)
        digest, worker_sha256, assets = _stage(workspace, options, build, stage, request)
        progress("Rendering in Blender")
        _run_worker(executable, stage, 900)
        progress("Saving the render")
        scene = stage / "scene.blend" if options.keep_scene else None
        png = _checked_png(stage / "render.png", options, scene)
        metadata = _report(
            workspace,
            project_id,
            build_id,
            build,
            json.loads((stage / "result.json").read_text()),
            options,
            dict(
                render_id=render_id,
                digest=digest,
                worker_sha256=worker_sha256,
                assets=assets,
                png=png,
                scene_sha256=_file_sha256(scene) if scene else None,
                sun_position=sun_position,
                look=look,
                shot=shot,
            ),
        )
        atomic_json(stage / "report.json", metadata)
        for name in ("request.json", "mesh.json", "result.json"):
            (stage / name).unlink()
        if assets:
            shutil.rmtree(stage / "assets")  # All image assets are packed into the .blend.
        final = renders / render_id
        stage.rename(final)
    return {
        **metadata,
        "directory": str(final),
        "image": str(final / "render.png"),
        "scene": str(final / "scene.blend") if options.keep_scene else None,
    }


# What may differ between the shots of a series: the camera, the light and the tone. The
# scene itself (the model, its materials, the context, people and traffic) is built once.
SERIES_FIELDS = frozenset(
    {
        "look",
        "shot",
        "facade",
        "camera_location_m",
        "camera_target_m",
        "camera_lens_mm",
        "camera_sensor_mm",
        "vertical_lines",
        "aperture_fstop",
        "focus_distance_m",
        "frame_element_ids",
        "sun",
        "sky",
        "sky_air",
        "sky_dust",
        "sky_ozone",
        "environment_strength",
        "environment_rotation_deg",
        "sun_strength",
        "exposure",
        "exposure_target",
        "white_balance_kelvin",
        "agx_look",
        "gate_profile",
        "visibility_km",
    }
)
CAMERA_FIELDS = (
    "camera_location_m",
    "camera_target_m",
    "camera_lens_mm",
    "camera_sensor_mm",
    "vertical_lines",
    "aperture_fstop",
    "focus_distance_m",
    "frame_element_ids",
)
# The worker's result keys that describe the scene, shared by every shot's report.
SCENE_RESULT_KEYS = (
    "blender_version",
    "engine",
    "device",
    "cad_meshes",
    "cad_bounds_m",
    "width",
    "height",
    "samples",
    "context_objects",
    "balcony_staging",
    "packed_images",
    "hdri",
    "pbr_roles",
    "people",
    "traffic",
    "night",
    "glass",
    "context_buildings",
)


def render_series(
    workspace, project_id, build_id, options=None, shots=(), exposure_lock="none", video_fps=None
):
    """Several shots of one scene in one Blender run (photoreal render packs, step 6): the
    scene is built once from `options` and the first shot, then each shot renders it from its
    own camera, sun, sky and tone (SERIES_FIELDS of RenderOptions over `options`; looks and
    shots resolve per shot), so a deck's views, the times of a day or several looks of one
    light share the scene build and Cycles' synced scene. A shot without a camera of its own
    keeps the one before. `exposure_lock` "series" gives every shot the first shot's exposure
    (metered or given); "none" lets each meter its own. With `video_fps`, the shots are also
    encoded, in order, into an H.264 timelapse.mp4. Each shot is published as its own render
    (its report says its place in the series); the series' record is
    renders/<series_id>/series.json, beside the video. Returns the series id, its renders and
    the video's path."""
    raw = dict(options or {})
    if raw.get("site_reference"):
        enriched = with_site_reference(RenderOptions.model_validate(raw), workspace, project_id)
        raw = enriched.model_dump(mode="json", include=enriched.model_fields_set)
    if not 1 <= len(shots) <= 120:
        raise ValueError("A series has 1 to 120 shots")
    if exposure_lock not in ("none", "series"):
        raise ValueError("exposure_lock is 'none' or 'series'")
    if video_fps is not None and not 1 <= video_fps <= 60:
        raise ValueError("video_fps runs from 1 to 60")
    for index, overrides in enumerate(shots):
        unknown = sorted(set(overrides) - SERIES_FIELDS)
        if unknown:
            raise ValueError(
                f"Shot {index} sets {', '.join(unknown)}: a series shot changes only the "
                "camera, the light and the tone"
            )
    build = _load_build(workspace, project_id, build_id)
    project_data = workspace.load(project_id).model_dump(mode="json")
    resolved = []
    for index, overrides in enumerate(shots):
        options_i = RenderOptions.model_validate({**raw, **overrides})
        options_i = with_site_planting(options_i, project_data)
        options_i, look, shot, sun_position = _resolve(workspace, project_id, options_i, build)
        if index and options_i.camera_location_m is None:
            before = resolved[-1][0]
            options_i = RenderOptions.model_validate(
                {
                    **options_i.model_dump(mode="json"),
                    **before.model_dump(mode="json", include=set(CAMERA_FIELDS)),
                }
            )
        resolved.append((options_i, look, shot, sun_position))
    first = resolved[0][0]
    fixed = set(RenderOptions.model_fields) - SERIES_FIELDS
    for index, (options_i, *_) in enumerate(resolved[1:], start=1):
        changed = sorted(f for f in fixed if getattr(options_i, f) != getattr(first, f))
        if changed:
            raise ValueError(
                f"Shot {index} changes the scene ({', '.join(changed)}): only the camera, the "
                "light and the tone may differ between the shots of a series"
            )
    executable = find_blender()
    if not executable:
        raise RuntimeError("Blender missing; set TETRAGON_BLENDER to its executable")
    north_angle = build["north_angle"]
    request = _shot_request(first, north_angle, resolved[0][3])
    request["series"] = [
        _shot_request(options_i, north_angle, sun_position)
        for options_i, _, _, sun_position in resolved[1:]
    ]
    request["exposure_lock"] = exposure_lock
    if video_fps:
        request["video"] = {"fps": video_fps}
    directory = build["directory"]
    renders = contained(directory, directory / "renders")
    renders.mkdir(exist_ok=True)
    series_id = _new_render_id()
    timeout = min(7200, 900 + 240 * (len(shots) - 1))
    published = []
    with tempfile.TemporaryDirectory(prefix=".rendering-", dir=renders) as stage_name:
        stage = Path(stage_name)
        digest, worker_sha256, assets = _stage(workspace, first, build, stage, request)
        _run_worker(executable, stage, timeout)
        result = json.loads((stage / "result.json").read_text())
        records = result.pop("series", [])
        video = result.pop("video", None)
        if len(records) != len(shots) - 1:
            raise RuntimeError("Blender returned an incomplete series; no render published")
        shared = {k: result[k] for k in SCENE_RESULT_KEYS if k in result}
        scene = stage / "scene.blend" if first.keep_scene else None
        outputs = []
        for index, (options_i, look, shot, sun_position) in enumerate(resolved):
            folder = stage if index == 0 else stage / "series" / f"{index:03d}"
            png = _checked_png(folder / "render.png", options_i, scene if index == 0 else None)
            result_i = result if index == 0 else {**shared, **records[index - 1]}
            result_i.pop("index", None)
            result_i.pop("image", None)
            render_id = _new_render_id()
            metadata = _report(
                workspace,
                project_id,
                build_id,
                build,
                result_i,
                options_i,
                dict(
                    render_id=render_id,
                    digest=digest,
                    worker_sha256=worker_sha256,
                    assets=assets,
                    png=png,
                    scene_sha256=_file_sha256(scene) if scene and index == 0 else None,
                    sun_position=sun_position,
                    look=look,
                    shot=shot,
                ),
            )
            metadata["series"] = {"id": series_id, "index": index, "count": len(shots)}
            outputs.append((render_id, folder, metadata))
        series_dir = renders / series_id
        series_dir.mkdir()
        if video:
            video_name = Path(video["file"]).name
            src_video = contained(stage, stage / video["file"])
            dst_video = contained(series_dir, series_dir / video_name)
            src_video.rename(dst_video)
            video["file"] = video_name
        for render_id, folder, metadata in outputs:
            final = renders / render_id
            final.mkdir()
            (folder / "render.png").rename(final / "render.png")
            if folder == stage and scene:
                scene.rename(final / "scene.blend")
            atomic_json(final / "report.json", metadata)
            published.append(
                {
                    **metadata,
                    "directory": str(final),
                    "image": str(final / "render.png"),
                    "scene": str(final / "scene.blend") if folder == stage and scene else None,
                }
            )
        record = {
            "series_id": series_id,
            "project_id": project_id,
            "build_id": build_id,
            "renders": [r["render_id"] for r in published],
            "exposure_lock": exposure_lock,
            "video": video,
            "timings_s": result.get("timings_s"),
        }
        atomic_json(series_dir / "series.json", record)
    return {
        **record,
        "directory": str(series_dir),
        "video": str(series_dir / video["file"]) if video else None,
        "renders": published,
    }


def render_timelapse(
    workspace, project_id, build_id, options=None, start=None, end=None, step_minutes=10, fps=12
):
    """A timelapse of the sun from `start` to `end` (aware datetimes or ISO 8601 text, at most
    120 frames, `step_minutes` apart) from one camera: a series (render_series) of the same
    scene at each time, every frame metering its own exposure if exposure is "auto", encoded
    into an H.264 timelapse.mp4 at `fps`. The place is the options' sun's, else the site's
    origin. People and traffic stand still between frames."""
    from tetragon.geodesy import from_utm32

    raw = dict(options or {})
    if raw.get("site_reference"):
        enriched = with_site_reference(RenderOptions.model_validate(raw), workspace, project_id)
        raw = enriched.model_dump(mode="json", include=enriched.model_fields_set)
    start, end = (datetime.fromisoformat(t) if isinstance(t, str) else t for t in (start, end))
    if start is None or end is None or start.tzinfo is None or end.tzinfo is None:
        raise ValueError("A timelapse needs a start and an end with their UTC offsets")
    if end <= start or not 1 <= step_minutes <= 240:
        raise ValueError("A timelapse runs forwards, 1 to 240 minutes a step")
    count = int((end - start).total_seconds() // (60 * step_minutes)) + 1
    if count > 120:
        raise ValueError(f"{count} frames: a timelapse has at most 120")
    if raw.get("sun"):
        place = RenderOptions.model_validate(raw).sun
        latitude, longitude = place.latitude_deg, place.longitude_deg
    else:
        site = _load_build(workspace, project_id, build_id)["site"]
        if site.get("origin_easting_m") is None:
            raise ValueError(
                "A timelapse needs the options' sun or the site's origin for its place"
            )
        latitude, longitude = from_utm32(site["origin_easting_m"], site["origin_northing_m"])
    # Resolve a shot preset on frame 0 only so later frames keep the exact same camera
    # even when the sun crosses the facade normal during the timelapse.
    shot_kind = raw.pop("shot", None)
    shot_facade = raw.pop("facade", None)
    shots = [
        {
            "sun": {
                "time": (start + timedelta(minutes=step_minutes * i)).isoformat(),
                "latitude_deg": round(latitude, 6),
                "longitude_deg": round(longitude, 6),
            }
        }
        for i in range(count)
    ]
    if shot_kind is not None:
        shots[0]["shot"] = shot_kind
        if shot_facade is not None:
            shots[0]["facade"] = shot_facade
    return render_series(
        workspace, project_id, build_id, raw, shots, exposure_lock="none", video_fps=fps
    )
