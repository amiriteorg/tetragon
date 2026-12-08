"""Bounded, credential-free Blender renders of immutable FreeCAD builds."""

import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AwareDatetime, Field, field_validator, model_validator

from tetragon.models import ID, Model
from tetragon.storage import atomic_json, contained, safe_id


class SunAt(Model):
    """When and where the sun stands: a local time with its UTC offset and the site's latitude
    and longitude, e.g. a Copenhagen summer afternoon, 2026-06-24T15:00:00+02:00 at 55.69 N,
    12.55 E."""

    time: AwareDatetime
    latitude_deg: Annotated[float, Field(ge=-90, le=90)]
    longitude_deg: Annotated[float, Field(ge=-180, le=180)]


Metres = Annotated[float, Field(ge=-5000, le=5000)]


class ContextBuilding(Model):
    """A neighbour's massing in model metres (tetragon.context_massing makes these from
    GeoDanmark outlines): walls from the ground up to eave_m round `ring`, flat at the eave, and
    a roof from `roof` (a simpler outline at the eave) up to `cap` at ridge_m (the same points,
    inset; `roof` itself for a flat roof). `party` flags each ring edge (ring[i] to ring[i + 1])
    on a party wall: a blank gable. `roof_color` and `wall_color` (#rrggbb, sRGB), where known
    (site_reference reads roofs from the orthophoto), replace the seeded context palette."""

    id: Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,64}$")]
    ring: Annotated[list[tuple[Metres, Metres]], Field(min_length=3, max_length=400)]
    party: Annotated[list[bool], Field(max_length=400)]
    eave_m: Annotated[float, Field(ge=-100, le=500)]
    roof: Annotated[list[tuple[Metres, Metres]], Field(min_length=3, max_length=400)]
    cap: Annotated[list[tuple[Metres, Metres]], Field(min_length=3, max_length=400)]
    ridge_m: Annotated[float, Field(ge=-100, le=520)]
    roof_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    wall_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None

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
    a bus 11 m and a bike 3 m; at dusk (lights_on) their lights glow."""

    kind: Literal["car", "bike", "mixed"]
    points_m: Annotated[list[tuple[Metres, Metres]], Field(min_length=2, max_length=200)]
    per_100_m: Annotated[float, Field(gt=0, le=30)] = 2.0
    seed: Annotated[int, Field(ge=0, le=1_000_000)] = 0


class RenderOptions(Model):
    view: Literal["garden", "street", "detail", "axonometric"] = "garden"
    # "courtyard" is paved ground only: no road or kerb, for balconies facing a courtyard.
    context: Literal["studio", "garden", "street", "courtyard"] = "studio"
    # The courtyard's ground (context "courtyard"): the pack's paving slabs, or asphalt for an
    # asphalted yard (scanned asphalt when photoreal, grained flat asphalt otherwise).
    courtyard_ground: Literal["paving", "asphalt"] = "paving"
    width: Annotated[int, Field(ge=320, le=3840)] = 1600
    height: Annotated[int, Field(ge=240, le=2160)] = 1000
    samples: Annotated[int, Field(ge=8, le=256)] = 64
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
    exposure: Annotated[float, Field(ge=-8, le=8)] | None = None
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
    # A look for the AgX view transform (tone_mapping "agx"); None is AgX's base look.
    agx_look: (
        Literal[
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
    # behind the glass. Balcony steel, decks and screens stay clean. 0 is the earlier look.
    weathering: Annotated[float, Field(ge=0, le=1)] = 0
    # Opt-in context massing: neighbouring buildings as plain volumes in a muted render grey,
    # with darker roofs, so the subject no longer stands alone on the paving. With
    # context_windows their non-party walls carry a faint window rhythm. Massing that holds the
    # camera or stands between it and the balconies or framed elements is cut away (listed in
    # the report's context_cut_away). Illustrative only. Up to 2000, for a city's worth round
    # a civic building (prepare_site_reference's context_radius_m); those past 125 m are plain.
    context_buildings: Annotated[list[ContextBuilding], Field(max_length=2000)] | None = None
    context_windows: bool = False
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
    # Physics-based camera & atmospheric finishing (opt-in): subtle full-frame sensor micro-grain,
    # Cycles atmospheric mist haze over distance, and physical aperture iris blade count.
    film_grain: Annotated[float, Field(ge=0, le=0.1)] = 0
    aerial_haze: Annotated[float, Field(ge=0, le=0.2)] = 0
    aperture_blades: Annotated[int, Field(ge=0, le=16)] = 0
    # Optional model-aligned georeferenced orthophoto ground plane (from site_reference.py)
    # placed seamlessly around the building for realistic distant street/garden surroundings.
    ortho_ground_image: str | None = None
    ortho_ground_extent_m: tuple[Metres, Metres, Metres, Metres] | None = None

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
    def _camera_pair(self):
        if (self.camera_location_m is None) != (self.camera_target_m is None):
            raise ValueError("camera_location_m and camera_target_m go together")
        if self.camera_location_m and math.dist(self.camera_location_m, self.camera_target_m) < 0.1:
            raise ValueError("The camera target must be away from the camera")
        return self

    @field_validator("display_color_map")
    @classmethod
    def _lower_keys(cls, value):
        return {k.lower(): v.lower() for k, v in value.items()}

    @model_validator(mode="after")
    def _look_needs_agx(self):
        if self.agx_look and self.tone_mapping != "agx":
            raise ValueError("agx_look needs tone_mapping 'agx'")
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


def render(workspace, project_id, build_id, options=None):
    options = RenderOptions.model_validate(options or {})
    executable = find_blender()
    if not executable:
        raise RuntimeError("Blender missing; set TETRAGON_BLENDER to its executable")
    directory = workspace.project_dir(project_id)
    # Build IDs start with a timestamp, unlike project IDs.
    safe_id("b" + build_id)
    source = contained(directory, directory / "builds" / build_id)
    mesh = contained(source, source / "render-mesh.json")
    if not mesh.is_file():
        raise ValueError("Build has no render mesh; build with the mesh export first")
    if mesh.stat().st_size > 512 * 1024 * 1024:
        raise ValueError("Render mesh exceeds 512 MiB")
    report = json.loads(contained(source, source / "report.json").read_text())
    model = json.loads(mesh.read_text())
    if model["project_id"] != project_id or model["project_revision"] != report["project_revision"]:
        raise ValueError("Render mesh provenance does not match the build")
    if options.frame_element_ids:
        frame_target_ids(model, options.frame_element_ids)
    # The build's own site fixes the model's orientation: north for the sun and the lichen.
    snapshot = contained(source, source / "project.json")
    site = (
        json.loads(snapshot.read_text())["site"]
        if snapshot.is_file()
        else workspace.load(project_id).site.model_dump()
    )
    north_angle = float(site.get("north_angle_deg") or 0)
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
    renders = contained(directory, directory / "renders")
    renders.mkdir(exist_ok=True)
    render_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]
    with tempfile.TemporaryDirectory(prefix=".rendering-", dir=renders) as stage_name:
        stage = Path(stage_name)
        # Copy the input to bind the digest to exactly what the worker reads.
        shutil.copyfile(mesh, stage / "mesh.json")
        digest = hashlib.sha256((stage / "mesh.json").read_bytes()).hexdigest()
        worker = stage / "blender_worker.py"
        worker.write_bytes(Path(__file__).with_name("blender_worker.py").read_bytes())
        worker_sha256 = hashlib.sha256(worker.read_bytes()).hexdigest()
        assets = None
        if options.asset_pack:
            from tetragon.render_assets import stage_pack

            assets = stage_pack(workspace, options.asset_pack, stage)
        staging = balcony_staging_plan(
            model.get("balconies", []), options.seed, include_compact=options.photoreal
        )
        photoreal_lib = None
        if options.photoreal:
            lib_dir = workspace.root / "render-assets" / "photoreal-lib"
            if (lib_dir / "manifest.json").is_file():
                photoreal_lib = str(lib_dir.resolve())
        atomic_json(
            stage / "request.json",
            {
                **options.model_dump(mode="json"),
                "assets": assets,
                "photoreal_lib": photoreal_lib,
                "balcony_layout": staging if options.balcony_staging else [],
                "street_layout": street_layout(options.street_fronts)
                if options.street_fronts
                else [],
                "planting_layout": planting_layout(options.plantings) if options.plantings else [],
                "tree_layout": [t.model_dump(mode="json") for t in options.trees]
                if options.trees
                else [],
                "courtyard_prop_layout": [
                    p.model_dump(mode="json") for p in options.courtyard_props
                ]
                if options.courtyard_props
                else [],
                "north_angle_deg": north_angle,
                "sun_position": sun_position,
            },
        )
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
                    str(worker),
                    "--",
                    str(stage),
                ],
                cwd=stage,
                env=env,
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("Render exceeded 900 seconds; no render published") from None
        if result.returncode or not (stage / "result.json").is_file():
            raise RuntimeError("Blender render failed; no render published")
        for name in ("render.png", "scene.blend"):
            if not (stage / name).is_file() or not (stage / name).stat().st_size:
                raise RuntimeError("Blender returned an incomplete render")
        png = (stage / "render.png").read_bytes()
        with (stage / "scene.blend").open("rb") as stream:
            blend_header = stream.read(7)
        if (
            len(png) < 24
            or png[:8] != b"\x89PNG\r\n\x1a\n"
            or struct.unpack(">II", png[16:24]) != (options.width, options.height)
            or blend_header != b"BLENDER"
        ):
            raise RuntimeError("Blender returned invalid image or scene data")
        metadata = json.loads((stage / "result.json").read_text())
        metadata.update(
            render_id=render_id,
            build_id=build_id,
            project_id=project_id,
            project_revision=report["project_revision"],
            mesh_sha256=digest,
            worker_sha256=worker_sha256,
            options=options.model_dump(mode="json"),
            assets=assets,
            context_status="Illustrative landscape, not surveyed"
            if options.context == "garden"
            else "Illustrative streetscape, not surveyed"
            if options.context == "street"
            else "Illustrative paved courtyard, not surveyed"
            if options.context == "courtyard"
            else "Studio ground",
            material_status="Illustrative materials; not manufacturer verified",
            image_sha256=hashlib.sha256(png).hexdigest(),
            scene_sha256=hashlib.sha256((stage / "scene.blend").read_bytes()).hexdigest(),
            is_current_revision=workspace.load(project_id).revision == report["project_revision"],
        )
        if sun_position:
            metadata["sun_position"] = sun_position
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
        "scene": str(final / "scene.blend"),
    }
