"""Version 1 public project contract. Model lengths are millimetres; angles are degrees."""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Plain Python, shared with Studio's profile editor; re-exported for existing importers.
from tetragon.geometry2d import validate_polygon  # noqa: F401

ID = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
Positive = Annotated[float, Field(gt=0, le=1_000_000)]
Coordinate = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
Point2 = tuple[Coordinate, Coordinate]
Point3 = tuple[Coordinate, Coordinate, Coordinate]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_default=True)


class Evidence(Model):
    status: Literal["measured", "documented", "estimated", "design"] = "design"
    source_ids: list[ID] = Field(default_factory=list, max_length=100)
    note: str = Field(default="", max_length=2000)
    uncertainty_mm: Annotated[float, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def require_source(self):
        if self.status in ("measured", "documented") and not self.source_ids:
            raise ValueError("Measured/documented geometry requires at least one source")
        return self


class Calibration(Model):
    """Two image/paper points and a known real distance. Coordinates must share one unit."""

    start: Point2
    end: Point2
    distance_mm: Positive
    unit: Literal["pixel", "pdf_point"] = "pixel"
    page: Annotated[int, Field(ge=1)] = 1
    note: str = ""

    @model_validator(mode="after")
    def distinct(self):
        if math.dist(self.start, self.end) < 1e-6:
            raise ValueError("Calibration points must be distinct")
        return self

    @property
    def mm_per_unit(self) -> float:
        return self.distance_mm / math.dist(self.start, self.end)


class Reference(Model):
    id: ID
    name: str
    kind: Literal["plan", "image", "regulation", "survey", "api"]
    relative_path: str
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    captured_at: str
    note: str = ""
    calibration: Calibration | None = None


class Site(Model):
    address: str = ""
    crs: Literal["EPSG:25832"] = "EPSG:25832"
    # Global coordinates stay separate from local CAD coordinates to preserve OCC precision.
    origin_easting_m: float | None = None
    origin_northing_m: float | None = None
    origin_elevation_m: float = 0
    north_angle_deg: float = 0
    vertical_datum: Literal["unknown", "DVR90", "local"] = "unknown"
    dar_id: str | None = None
    bbr_id: str | None = None
    parcel_id: str | None = None

    @model_validator(mode="after")
    def paired(self):
        if (self.origin_easting_m is None) != (self.origin_northing_m is None):
            raise ValueError("Easting and northing must be specified together")
        return self


class Storey(Model):
    id: ID
    name: str
    elevation_mm: Coordinate
    height_mm: Positive
    finished_floor_offset_mm: Coordinate = 0
    clear_height_mm: Positive | None = None
    parameter_evidence: dict[str, Evidence] = Field(default_factory=dict, max_length=20)

    @model_validator(mode="after")
    def evidence_fields(self):
        if set(self.parameter_evidence) - {
            "elevation_mm",
            "height_mm",
            "finished_floor_offset_mm",
            "clear_height_mm",
        }:
            raise ValueError("Unknown storey evidence parameter")
        return self


class ElementBase(Model):
    id: ID
    name: str = ""
    storey: ID
    material: str = "Unspecified"
    # Illustrative display swatch; never a certified material specification.
    display_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    evidence: Evidence = Field(default_factory=Evidence)
    family: ID | None = None
    # The revision of the saved (custom) family this instance follows: its type parameters are
    # that revision's, and a value that differs is the instance's own override. Left out when
    # unset, so records without the link serialise exactly as before.
    family_revision: Annotated[int, Field(ge=0)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    product: ProductReference | None = None
    parameter_evidence: dict[str, Evidence] = Field(default_factory=dict, max_length=100)
    # Revit's Phase Created and Phase Demolished, over two phases: the building as it stands
    # ("existing") and the work proposed ("new"). An existing element may be demolished in the
    # new phase. Left out at their defaults, so older files read and write as before: every
    # element existing and none demolished, built and drawn as it was (tetragon.phasing).
    phase_created: Literal["existing", "new"] = Field(
        default="existing", exclude_if=lambda v: v == "existing"
    )
    phase_demolished: Literal["none", "new"] = Field(
        default="none", exclude_if=lambda v: v == "none"
    )
    # Revit's Design Option: the option (Project.option_sets) the element belongs to, or none,
    # the main model. Left out for the main model, so older files read and write as before.
    design_option: ID | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def evidence_fields(self):
        if set(self.parameter_evidence) - type(self).model_fields.keys():
            raise ValueError("Unknown element evidence parameter")
        if self.family_revision is not None and self.family is None:
            raise ValueError("A family revision needs its family")
        if self.phase_demolished == "new" and self.phase_created == "new":
            raise ValueError(f"{self.id}: only an existing element is demolished in the new phase")
        return self


class ProductReference(Model):
    manufacturer: str = Field(max_length=100)
    series: str = Field(max_length=200)
    status: Literal["reference", "concept"] = "concept"
    urls: list[str] = Field(default_factory=list, max_length=10)
    published_dimensions: dict[str, float] = Field(default_factory=dict)
    note: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def links(self):
        from urllib.parse import urlsplit

        for url in self.urls:
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username:
                raise ValueError("Product references must be HTTPS URLs without credentials")
        if not all(math.isfinite(v) for v in self.published_dimensions.values()):
            raise ValueError("Published dimensions must be finite")
        return self


class Layer(Model):
    material: str
    thickness_mm: Positive


WallJoin = Literal["auto", "miter", "butt", "none"]


class Wall(ElementBase):
    kind: Literal["wall"] = "wall"
    start: Point2
    end: Point2
    height_mm: Positive
    thickness_mm: Positive = 300
    base_mm: Coordinate = 0
    layers: list[Layer] = Field(default_factory=list, max_length=20)
    role: Literal["unspecified", "exterior", "interior"] = "unspecified"
    grid_angle_deg: float = 0
    party_wall: bool = False
    adjacent_property: str = Field(default="", max_length=120)
    # Explicit solid ownership at roof/wall and trim junctions; empty preserves v1 geometry.
    trim_by: list[ID] = Field(default_factory=list, max_length=100)
    # Roofs (roof or sweep elements) whose underside caps the wall: everything above it is
    # removed, so a loft partition or knee wall follows the slope. Empty keeps the flat top.
    cap_by: list[ID] = Field(default_factory=list, max_length=20)
    # How each end joins the walls it meets, as Revit's Wall Joins (see tetragon.wall_joins):
    # "auto" mitres a corner of two walls of one role and butts the lesser of two roles
    # against the other; "miter"; "butt" stops this wall at the other's face; "none" is
    # Disallow Join. Left out when auto, so older files read and write as before.
    start_join: WallJoin = Field(default="auto", exclude_if=lambda v: v == "auto")
    end_join: WallJoin = Field(default="auto", exclude_if=lambda v: v == "auto")

    @model_validator(mode="after")
    def geometry(self):
        if math.dist(self.start, self.end) < 1:
            raise ValueError("Wall baseline must be at least 1 mm")
        if self.layers and abs(sum(x.thickness_mm for x in self.layers) - self.thickness_mm) > 0.01:
            raise ValueError("Wall layer thicknesses must sum to thickness_mm")
        return self


class HeadArch(Model):
    """A brick head (stik) over an opening: a segmental band on the host wall's exterior face.

    The intrados springs at the head at both jambs with `rise_mm` at mid-span (0 is a flat
    arch) and runs `extension_mm` past each jamb; the ends are cut radially. The band is
    `height_mm` deep (228 is one brick on end), set `depth_mm` into the wall and `proud_mm`
    out from its face.
    """

    rise_mm: Annotated[float, Field(ge=0, le=1000)] = 0
    height_mm: Annotated[float, Field(gt=0, le=600)] = 228
    extension_mm: Annotated[float, Field(ge=0, le=1000)] = 0
    proud_mm: Annotated[float, Field(ge=0, le=100)] = 0
    depth_mm: Annotated[float, Field(gt=0, le=1000)] = 108
    material: str = Field(default="Brick head arch (stik)", max_length=80)
    display_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None


class Opening(ElementBase):
    host: ID
    offset_mm: Annotated[float, Field(ge=0)]
    sill_mm: Annotated[float, Field(ge=0)] = 0
    width_mm: Positive
    height_mm: Positive
    depth_mm: Positive = 100
    frame_mm: Positive = 60
    recess_mm: Annotated[float, Field(ge=0, le=10000)] | None = None
    head_arch: HeadArch | None = None

    @model_validator(mode="after")
    def frame_fits(self):
        if 2 * self.frame_mm >= min(self.width_mm, self.height_mm):
            raise ValueError("Frame must leave a positive opening")
        if self.head_arch:
            from tetragon.opening_layout import head_arch_geometry

            head_arch_geometry(self.model_dump())
        return self


class ExternalSill(Model):
    projection_mm: Annotated[float, Field(gt=0, le=500)] = 70
    thickness_mm: Annotated[float, Field(gt=0, le=200)] = 35
    slope_deg: Annotated[float, Field(ge=0, le=30)] = 7
    side_overhang_mm: Annotated[float, Field(ge=0, le=300)] = 25
    embed_mm: Annotated[float, Field(ge=1, le=200)] = 30
    # A brick material (rulleskifte, brick on edge) takes the brick role and courses.
    material: str = Field(default="", max_length=80)
    display_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None


class GlazingBars(Model):
    """Applied sprosser on both glass faces; positions within clear glazing, 0–1."""

    vertical: list[Annotated[float, Field(gt=0, lt=1)]] = Field(default_factory=list, max_length=16)
    horizontal: list[Annotated[float, Field(gt=0, lt=1)]] = Field(
        default_factory=list, max_length=16
    )
    width_mm: Annotated[float, Field(ge=1, le=100)] = 24
    depth_mm: Annotated[float, Field(ge=1, le=50)] = 8

    @model_validator(mode="after")
    def ordered(self):
        for positions in (self.vertical, self.horizontal):
            if any(b <= a for a, b in zip(positions, positions[1:], strict=False)):
                raise ValueError("Glazing bar positions must be strictly increasing")
        return self


class PaneOverride(Model):
    """Zero-based column left-to-right, row bottom-to-top; null clears global bars."""

    column: Annotated[int, Field(ge=0, le=11)]
    row: Annotated[int, Field(ge=0, le=11)]
    glazing_bars: GlazingBars | None = None


class Window(Opening):
    kind: Literal["window"] = "window"
    sill_mm: Annotated[float, Field(ge=0)] = 900
    columns: Annotated[int, Field(ge=1, le=12)] = 2
    rows: Annotated[int, Field(ge=1, le=12)] = 2
    mullion_mm: Positive = 40
    glass_mm: Positive = 24
    sill_projection_mm: Annotated[float, Field(ge=0, le=1000)] = 40
    sash_mm: Annotated[float, Field(ge=0, le=200)] = 0
    row_ratios: list[Positive] | None = Field(default=None, max_length=12)
    column_ratios: list[Positive] | None = Field(default=None, max_length=12)
    glazing_bars: GlazingBars | None = None
    pane_overrides: list[PaneOverride] = Field(default_factory=list, max_length=144)
    external_sill: ExternalSill | None = None
    # A round-headed window (Revit's arched window families): the frame follows a circular
    # head rising `arch_rise_mm` over its spring line (half the width: a semicircle), and
    # the top row's sashes, glass and bars are cut to it. Left out when 0: rectangular.
    arch_rise_mm: Annotated[float, Field(ge=0, le=2000)] = Field(
        default=0, exclude_if=lambda v: not v
    )

    @model_validator(mode="after")
    def panes_fit(self):
        if self.sash_mm and self.depth_mm <= 4:
            raise ValueError("Sash frame depth must exceed 4 mm")
        if self.glass_mm > self.depth_mm:
            raise ValueError("Glass cannot be deeper than the frame")
        if self.width_mm - 2 * self.frame_mm - (self.columns - 1) * self.mullion_mm <= 0:
            raise ValueError("Mullions leave no glazing width")
        if self.height_mm - 2 * self.frame_mm - (self.rows - 1) * self.mullion_mm <= 0:
            raise ValueError("Transoms leave no glazing height")
        if self.arch_rise_mm:
            from tetragon.opening_layout import window_panes

            top = max(pane["z_mm"] for pane in window_panes(self.model_dump()))
            if self.arch_rise_mm > self.width_mm / 2:
                raise ValueError("An arched head rises at most half the window's width")
            if self.height_mm - self.arch_rise_mm < top:
                raise ValueError("An arched head stays within the window's top row of panes")
        from tetragon.opening_layout import validate_opening_layout

        validate_opening_layout(self.model_dump())
        return self


class Door(Opening):
    kind: Literal["door"] = "door"
    leaf_mm: Positive = 45
    panels: Annotated[int, Field(ge=1, le=8)] = 3
    panel_recess_mm: Annotated[float, Field(ge=0, le=20)] = 8
    # "opening": Revit's cased opening (Door - Opening), a hole through the wall in its frame
    # and no leaf, as a new opening knocked through between two rooms.
    door_type: Literal["panel", "glazed", "opening"] = "panel"
    leaves: Annotated[int, Field(ge=1, le=2)] = 1
    leaf_frame_mm: Positive = 60
    glass_mm: Positive = 24
    bottom_panel_mm: Annotated[float, Field(ge=0, le=1500)] = 0
    transom_height_mm: Annotated[float, Field(ge=0, le=1000)] = 0
    # Width includes the fixed panel's own frame, inside the outer door frame.
    sidelight_width_mm: Annotated[float, Field(ge=0, le=2000)] = 0
    sidelight_side: Literal["left", "right"] = "right"
    hinge: Literal["left", "right"] = "left"
    swing: Literal["in", "out"] = "in"
    arch_rise_mm: Annotated[float, Field(ge=0, le=2000)] = 0
    leaf_ratios: list[Positive] | None = Field(default=None, max_length=2)
    meeting_gap_mm: Annotated[float, Field(ge=0, le=20)] = 0
    glazing_bars: GlazingBars | None = None
    transom_glazing_bars: GlazingBars | None = None

    @model_validator(mode="after")
    def leaf_fits(self):
        if self.door_type == "opening":
            if (
                self.leaves != 1 or self.sidelight_width_mm or self.transom_height_mm
                or self.arch_rise_mm or self.glazing_bars or self.transom_glazing_bars
                or self.meeting_gap_mm
            ):  # fmt: skip
                raise ValueError(
                    "A cased opening has no leaves, sidelight, transom, arched head or glazing"
                )
            return self
        if self.arch_rise_mm and (
            self.door_type != "glazed"
            or self.leaves != 1
            or self.sidelight_width_mm
            or self.arch_rise_mm > self.width_mm / 2
            or self.transom_height_mm <= self.arch_rise_mm + self.leaf_frame_mm
        ):
            raise ValueError(
                "Arched heads require a single glazed leaf and a transom above the spring line"
            )
        if self.sidelight_width_mm and (
            self.door_type != "glazed" or self.sidelight_width_mm <= 2 * self.leaf_frame_mm
        ):
            raise ValueError("A sidelight requires a glazed door and positive glazing clearance")
        if self.transom_height_mm and (
            self.door_type != "glazed" or self.transom_height_mm <= 2 * self.leaf_frame_mm
        ):
            raise ValueError("A transom requires a glazed door and positive glazing clearance")
        if self.leaf_mm > self.depth_mm or self.panel_recess_mm * 2 >= self.leaf_mm:
            raise ValueError("Invalid door leaf/recess depth")
        if self.door_type == "glazed" and (
            (self.width_mm - 2 * self.frame_mm - self.sidelight_width_mm) / self.leaves
            <= 2 * self.leaf_frame_mm
            or self.height_mm - self.frame_mm - self.transom_height_mm
            <= 2 * self.leaf_frame_mm + self.bottom_panel_mm
            or self.glass_mm > self.leaf_mm
        ):
            raise ValueError("Glazed door leaf framing leaves no glass or is too shallow")
        from tetragon.opening_layout import validate_opening_layout

        validate_opening_layout(self.model_dump())
        return self


class Slab(ElementBase):
    trim_by: list[ID] = Field(default_factory=list, max_length=100)
    kind: Literal["slab"] = "slab"
    outline: list[Point2] = Field(min_length=3, max_length=500)
    thickness_mm: Positive = 200
    base_mm: Coordinate = 0
    layers: list[Layer] = Field(default_factory=list, max_length=20)
    openings: list[list[Point2]] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def geometry(self):
        validate_polygon(self.outline)
        from tetragon.geometry2d import validate_holes

        validate_holes(self.outline, self.openings)
        if (
            self.layers
            and abs(sum(layer.thickness_mm for layer in self.layers) - self.thickness_mm) > 0.01
        ):
            raise ValueError("Slab layers must sum to thickness_mm, ordered bottom to top")
        return self


class Ceiling(ElementBase):
    """Revit's ceiling: a board `thickness_mm` thick over `outline` (plan mm, less its
    `openings`), its underside `height_mm` above its level (Revit's Height Offset From Level).
    Placed in a room, its outline is the room's, at its walls' faces."""

    kind: Literal["ceiling"] = "ceiling"
    material: str = "Plasterboard ceiling"
    outline: list[Point2] = Field(min_length=3, max_length=500)
    openings: list[list[Point2]] = Field(default_factory=list, max_length=100)
    height_mm: Annotated[float, Field(gt=0, le=100_000)] = 2600
    thickness_mm: Annotated[float, Field(gt=0, le=1000)] = 25

    @model_validator(mode="after")
    def geometry(self):
        validate_polygon(self.outline)
        from tetragon.geometry2d import validate_holes

        validate_holes(self.outline, self.openings)
        return self


class Column(ElementBase):
    """Revit's architectural column: a shaft standing on its level at `position` (its centre,
    plan mm), `height_mm` tall from `base_mm` above the level. Rectangular, `width_mm` along
    its x and `depth_mm` along its y, turned by rotation_deg about its centre; or round,
    `width_mm` across (its depth the same)."""

    kind: Literal["column"] = "column"
    material: str = "Concrete"
    position: Point2
    profile: Literal["rectangular", "round"] = "rectangular"
    width_mm: Annotated[float, Field(gt=0, le=5000)] = 300
    depth_mm: Annotated[float, Field(gt=0, le=5000)] = 300
    height_mm: Annotated[float, Field(gt=0, le=100_000)] = 3000
    base_mm: Coordinate = 0
    rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0

    @model_validator(mode="before")
    @classmethod
    def round_depth(cls, data):
        # A round column's depth is its width: given only its width, it takes it.
        if isinstance(data, dict) and data.get("profile") == "round" and "depth_mm" not in data:
            data = {**data, "depth_mm": data.get("width_mm", 300)}
        return data

    @model_validator(mode="after")
    def round_column(self):
        if self.profile == "round" and abs(self.depth_mm - self.width_mm) > 0.01:
            raise ValueError("A round column is width_mm across both ways: its depth_mm is that")
        return self


class Railing(ElementBase):
    """Revit's railing: a top rail `height_mm` above its path, on balusters standing on the
    path no further apart than `baluster_spacing_mm` (centre to centre, a baluster at each end
    and corner). The path's points are plan mm with their height above the level, so a railing
    up a stair rises with it; its balusters stand plumb. The top rail is round, `top_rail_mm`
    across, or rectangular, `top_rail_mm` wide and high; the balusters are square,
    `baluster_mm` a side (tetragon.railings)."""

    kind: Literal["railing"] = "railing"
    material: str = "Steel railing"
    path: list[Point3] = Field(min_length=2, max_length=100)
    height_mm: Annotated[float, Field(ge=300, le=2000)] = 1000
    top_rail: Literal["round", "rectangular"] = "round"
    top_rail_mm: Annotated[float, Field(ge=20, le=200)] = 40
    baluster_mm: Annotated[float, Field(ge=8, le=100)] = 20
    baluster_spacing_mm: Annotated[float, Field(ge=50, le=3000)] = 100

    @model_validator(mode="after")
    def runs(self):
        for a, b in zip(self.path, self.path[1:], strict=False):
            if math.dist(a[:2], b[:2]) < 10:
                raise ValueError("A railing's path runs at least 10 mm in plan between its points")
        if self.baluster_spacing_mm < self.baluster_mm + 10:
            raise ValueError("A railing's balusters stand at least 10 mm apart")
        if self.top_rail_mm >= self.height_mm / 2:
            raise ValueError("A railing's top rail must be less than half its height")
        return self


class Roof(ElementBase):
    """A gable, hip, mono-pitch or flat roof on a rectangular footprint, rotated about origin;
    or, with roof_type "outline", a roof over any outline.

    An outline roof covers `outline` (mm from origin, anticlockwise, turned by rotation_deg).
    Every edge slopes up at pitch_deg, meeting the others at hips, valleys and ridges, except
    `gable_edges` (indices: edge i runs from point i to i + 1), which stand vertical: party
    walls and gable ends. At pitch 0 it is flat. length_mm and width_mm are its extents.
    eaves_mm is the roof's top at the outline (a wall's outer face, say); overhang_mm runs every
    edge out past it, the slopes going on down, as Revit's Roof by Footprint overhangs.

    `profile` gives an outline roof slopes that change on the way up: knees [run_mm, rise_mm]
    measured in from every eave and up from it, the roof running straight from one knee to the
    next and on at pitch_deg above the last. A mansard is one knee ([2500, 6900] then 20°);
    a roof cut flat at the top is a knee at the top and pitch_deg 0.
    """

    kind: Literal["roof"] = "roof"
    trim_by: list[ID] = Field(default_factory=list, max_length=100)
    origin: Point2 = (0, 0)
    length_mm: Positive
    width_mm: Positive
    eaves_mm: Coordinate
    pitch_deg: Annotated[float, Field(ge=0, lt=80)] = 35
    roof_type: Literal["gable", "hip", "mono", "flat", "outline"] = "gable"
    thickness_mm: Positive = 200
    overhang_mm: Annotated[float, Field(ge=0, le=5000)] = 400
    rotation_deg: float = 0
    outline: list[Point2] = Field(default_factory=list, max_length=200, exclude_if=lambda v: not v)
    gable_edges: list[int] = Field(default_factory=list, max_length=200, exclude_if=lambda v: not v)
    profile: list[Point2] = Field(default_factory=list, max_length=10, exclude_if=lambda v: not v)
    # Revit's Rafter Cut at the eaves: "plumb" cuts the slab plumb through its depth; with
    # "two_cut_plumb" the plumb cut is fascia_depth_mm deep and runs back level to the
    # underside, a flat seat for a cornice and a fascia for the gutter. Left out at their
    # defaults, so older files read and write as before.
    rafter_cut: Literal["plumb", "two_cut_plumb"] = Field(
        default="plumb", exclude_if=lambda v: v == "plumb"
    )
    fascia_depth_mm: Annotated[float, Field(gt=0, le=2000)] = Field(
        default=20, exclude_if=lambda v: v == 20
    )

    @model_validator(mode="before")
    @classmethod
    def outline_extents(cls, data):
        outline = data.get("outline") if isinstance(data, dict) else None
        if outline and data.get("roof_type") == "outline" and len(outline) >= 3:
            try:
                xs = [float(p[0]) for p in data["outline"]]
                ys = [float(p[1]) for p in data["outline"]]
            except (TypeError, ValueError, IndexError):
                return data
            data = {**data, "length_mm": max(xs) - min(xs), "width_mm": max(ys) - min(ys)}
        return data

    @model_validator(mode="after")
    def flat_pitch(self):
        if self.roof_type == "flat" and self.pitch_deg != 0:
            raise ValueError("A flat roof requires pitch_deg=0")
        if self.roof_type == "hip" and self.pitch_deg <= 0:
            raise ValueError("A hip roof requires a positive pitch")
        if self.rafter_cut != "plumb" and self.pitch_deg == 0 and not self.profile:
            raise ValueError("A flat roof has no rafter cut: its eave is cut plumb")
        if self.roof_type != "outline":
            if self.outline or self.gable_edges or self.profile:
                raise ValueError("outline, gable_edges and profile belong to roof_type outline")
            return self
        run, rise = 0.0, 0.0
        for knee_run, knee_rise in self.profile:
            if knee_run - run < 100 or knee_rise < rise:
                raise ValueError(
                    "profile knees must step in at least 100 mm each and never come down"
                )
            if knee_rise - rise > (knee_run - run) * math.tan(math.radians(80)):
                raise ValueError("profile slopes must be under 80°")
            run, rise = knee_run, knee_rise
        if len(self.outline) < 3:
            raise ValueError("An outline roof needs at least three points")
        validate_polygon(self.outline)
        area = sum(
            a[0] * b[1] - b[0] * a[1]
            for a, b in zip(self.outline, self.outline[1:] + self.outline[:1], strict=True)
        )
        if area <= 0:
            raise ValueError("An outline roof's outline must run anticlockwise")
        if len(set(self.gable_edges)) != len(self.gable_edges) or not all(
            0 <= i < len(self.outline) for i in self.gable_edges
        ):
            raise ValueError("gable_edges must be distinct edge indices of the outline")
        return self


class GutterOutlet(Model):
    offset_mm: Positive
    diameter_mm: Positive


# A roof's eave, as placing.roof_eaves names them: "low", "high", "start", "end", "edge3".
EaveName = Annotated[str, Field(pattern=r"^[a-z]+[0-9]*$", max_length=20)]


class Sweep(ElementBase):
    """Closed 2D profile swept along a horizontal or 3D polyline; profile x is left, y up."""

    kind: Literal["sweep", "cornice", "gutter"] = "sweep"
    path: list[Point3] = Field(min_length=2, max_length=500)
    profile: list[Point2] = Field(min_length=3, max_length=500)
    profile_voids: list[list[Point2]] = Field(default_factory=list, max_length=20)
    gutter_outlets: list[GutterOutlet] = Field(default_factory=list, max_length=100)
    trim_by: list[ID] = Field(default_factory=list, max_length=100)
    # A gutter run (Revit's Roof: Gutter along connected edges): the roof's eaves it runs along,
    # one per path segment, in order (placing.eave_runs). It is mitred at its corners, closed
    # by stop-ends at its free ends, and takes outlets anywhere along it clear of both
    # (tetragon.gutter_runs). Left out of other sweeps, so older files read, write and build
    # as before.
    gutter_eaves: list[EaveName] = Field(
        default_factory=list, max_length=200, exclude_if=lambda v: not v
    )

    @model_validator(mode="after")
    def geometry(self):
        validate_polygon(self.profile)
        from tetragon.geometry2d import validate_holes

        validate_holes(self.profile, self.profile_voids)
        for a, b in zip(self.path, self.path[1:], strict=False):
            if math.dist(a, b) < 1:
                raise ValueError("Sweep segments must be at least 1 mm")
        if self.gutter_eaves:
            from tetragon import gutter_runs

            if self.kind != "gutter":
                raise ValueError("Only a gutter runs along eaves")
            if len(self.path) != len(self.gutter_eaves) + 1:
                raise ValueError("A gutter run has one path segment per eave it runs along")
            if any(abs(p[2] - self.path[0][2]) > 1e-6 for p in self.path):
                raise ValueError("A gutter run is horizontal")
            xs = [p[0] for p in self.profile]
            gutter_runs.spans(self.path, min(xs), max(xs))
            gutter_runs.check_outlets(
                self.path, self.profile, [o.model_dump() for o in self.gutter_outlets]
            )
        elif self.gutter_outlets:
            if (
                self.kind != "gutter"
                or len(self.path) != 2
                or abs(self.path[0][2] - self.path[1][2]) > 1e-6
            ):
                raise ValueError("Outlets require a straight, horizontal gutter")
            length = math.dist(*self.path)
            width = max(p[0] for p in self.profile) - min(p[0] for p in self.profile)
            for i, outlet in enumerate(self.gutter_outlets):
                radius = outlet.diameter_mm / 2
                if not radius < outlet.offset_mm < length - radius or outlet.diameter_mm >= width:
                    raise ValueError("Gutter outlet must fit within gutter length and width")
                if any(
                    abs(outlet.offset_mm - other.offset_mm) <= radius + other.diameter_mm / 2
                    for other in self.gutter_outlets[:i]
                ):
                    raise ValueError("Gutter outlets must not overlap")
        return self


class RailingOpening(Model):
    edge: Literal["left", "front", "right"] = "front"
    offset_mm: Annotated[float, Field(ge=0)]
    width_mm: Positive


class Balcony(ElementBase):
    """Local X runs along the facade, +Y projects outwards; origin is the rear-left deck corner."""

    kind: Literal["balcony"] = "balcony"
    origin: Point2 = (0, 0)
    base_mm: Coordinate = 0
    rotation_deg: float = 0
    width_mm: Annotated[float, Field(ge=600, le=10000)] = 3000
    projection_mm: Annotated[float, Field(ge=400, le=4000)] = 1500
    frame_height_mm: Annotated[float, Field(ge=80, le=400)] = 160
    frame_width_mm: Annotated[float, Field(ge=40, le=150)] = 70
    steel_mm: Annotated[float, Field(ge=3, le=15)] = 6
    deck_mm: Annotated[float, Field(ge=15, le=100)] = 25
    board_mm: Annotated[float, Field(ge=60, le=250)] = 120
    board_gap_mm: Annotated[float, Field(ge=0, le=15)] = 6
    railing_height_mm: Annotated[float, Field(ge=600, le=1600)] = 1100
    railing_style: Literal["frederiksberg", "norrebro", "vesterbro", "osterbro"] = "frederiksberg"
    max_clear_gap_mm: Annotated[float, Field(ge=30, le=120)] = 90
    deck_material: str = "Cumaru hardwood"
    # "steel": a frame (channels, or a UPE) with the deck boards in it. "concrete": one solid
    # slab frame_height_mm thick over the whole outline, its top the deck and deck_material its
    # concrete; the railing (material) stands on it, with no frame, boards or soffit.
    construction: Literal["steel", "concrete"] = "steel"
    # Zero keeps existing projects open underneath. Enabled plates are white iBOND.
    soffit_mm: Annotated[float, Field(ge=0, le=10)] = 0
    soffit_fall_percent: Annotated[float, Field(ge=0, le=5)] = 0
    continuous_railing: bool = False
    railing_openings: list[RailingOpening] = Field(default_factory=list, max_length=10)
    # Zero keeps the steel top rail alone. A hardwood handrail (håndliste, e.g. cumaru) sits on
    # top of the railing within railing_height_mm and takes the deck material in renders.
    handrail_width_mm: Annotated[float, Field(ge=0, le=120)] = 0
    handrail_height_mm: Annotated[float, Field(ge=20, le=80)] = 45
    # Zero keeps the side square. A splayed side moves along the facade by splay_mm over
    # splay_depth_mm from the facade (0 = the whole projection), then runs straight to the front:
    # outward (positive) to follow an angled wall, inward (negative) to cut the balcony back along
    # a line such as a neighbouring wall's face extended.
    left_splay_mm: Annotated[float, Field(ge=-3000, le=3000)] = 0
    left_splay_depth_mm: Annotated[float, Field(ge=0, le=4000)] = 0
    right_splay_mm: Annotated[float, Field(ge=-3000, le=3000)] = 0
    right_splay_depth_mm: Annotated[float, Field(ge=0, le=4000)] = 0
    # Depth from the facade where the splay begins; the side runs square up to it.
    left_splay_start_mm: Annotated[float, Field(ge=0, le=4000)] = 0
    right_splay_start_mm: Annotated[float, Field(ge=0, le=4000)] = 0
    # False leaves a side without railing where a wall closes it (e.g. a splay along a wall).
    left_railing: bool = True
    right_railing: bool = True
    # On a side without railing, the front run continues past the deck edge by this much to
    # end against the wall (e.g. where the wall stands back from the deck's edge).
    left_railing_reach_mm: Annotated[float, Field(ge=0, le=300)] = 0
    right_railing_reach_mm: Annotated[float, Field(ge=0, le=300)] = 0
    # Frederiksberg detail: square balusters, post size, and a gap between the steel top rail
    # and the handrail that the posts bridge. Defaults keep the existing railing.
    baluster_profile: Literal["round", "square"] = "round"
    post_mm: Annotated[float, Field(ge=12, le=80)] = 40
    handrail_gap_mm: Annotated[float, Field(ge=0, le=250)] = 0
    # Balcony product detail. Every default keeps the simplified build above.
    # "upe160" is a true UPE 160 (160 × 70, web 5.5, parallel flanges 9.5, root radius 12),
    # mitred at every corner. The rear member is cut down by the deck's thickness so the
    # innermost board, fitted to the masonry, runs to the facade with no steel edge along the wall.
    frame_profile: Literal["channel", "upe160"] = "channel"
    # Underside of the lower flat (Frederiksberg, Vesterbro), or the foot of the balusters of
    # the other styles with posts, above the deck.
    bottom_rail_mm: Annotated[float, Field(ge=0, le=200)] = 80
    # Rounded top edges of the hardwood handrail; zero keeps them square.
    handrail_radius_mm: Annotated[float, Field(ge=0, le=20)] = 0
    # Fixing to the facade; "none" models none. Tension rods (trækstænger) run from lugs at the
    # frame's front corners to wall plates, a long one about a storey up and a short one at
    # railing height (tension_rod_rise_mm, 0 = 2400 or railing height - 150). "cantilever"
    # (indspænding) is concealed in the masonry; "bracket" (hyldeknægt) puts a knee bracket
    # under each end. A splayed or walled side gets no rod or bracket.
    mounting: Literal["none", "long_tension_rod", "short_tension_rod", "cantilever", "bracket"] = (
        "none"
    )
    tension_rod_rise_mm: Annotated[float, Field(ge=0, le=4000)] = 0
    # Privacy screen (indbliksværn), a glass panel 10 mm outside everything on its side: from
    # 10 mm off the facade to the front edge, the frame's underside to screen_height_mm above
    # the deck.
    screen_side: Literal["none", "left", "right", "both"] = "none"
    screen_height_mm: Annotated[float, Field(ge=1000, le=2500)] = 1800
    screen_material: str = (
        "Frosted laminated safety glass privacy screen (indbliksskærm, matteret glas)"
    )

    @model_validator(mode="after")
    def fit(self):
        if 2 * self.steel_mm >= min(self.frame_width_mm, self.frame_height_mm):
            raise ValueError("Balcony steel thickness leaves no channel opening")
        if self.deck_mm + 2 * self.steel_mm >= self.frame_height_mm:
            raise ValueError("Balcony deck must fit in the frame")
        if 2 * self.frame_width_mm >= min(self.width_mm, self.projection_mm):
            raise ValueError("Balcony frame leaves no deck")
        if self.soffit_mm:
            rise = (self.projection_mm - 2 * self.frame_width_mm) * self.soffit_fall_percent / 100
            vertical = self.soffit_mm * math.hypot(1, self.soffit_fall_percent / 100)
            if rise + vertical + self.deck_mm >= self.frame_height_mm:
                raise ValueError("Soffit fall and thickness must clear the underside of the deck")
        if 0 < self.handrail_width_mm < 30:
            raise ValueError("Balcony handrail must be at least 30 mm wide")
        for side in ("left", "right"):
            depth = getattr(self, side + "_splay_depth_mm")
            if depth > self.projection_mm:
                raise ValueError("A balcony splay cannot run deeper than the projection")
            if getattr(self, side + "_splay_start_mm") >= (depth or self.projection_mm):
                raise ValueError("A balcony splay must start before it ends")
            if getattr(self, side + "_splay_mm") and any(
                o.edge == side for o in self.railing_openings
            ):
                raise ValueError("Railing openings are not supported on a splayed side")
        for side in ("left", "right"):
            if not getattr(self, side + "_railing") and any(
                o.edge == side for o in self.railing_openings
            ):
                raise ValueError("A side without railing cannot have railing openings")
            if getattr(self, side + "_railing_reach_mm") and getattr(self, side + "_railing"):
                raise ValueError("Railing reach applies only to a side without railing")
        if self.width_mm + self.left_splay_mm + self.right_splay_mm < 600:
            raise ValueError("Cutting a balcony back must leave a front edge of at least 600 mm")
        if self.construction == "concrete":
            if self.frame_profile != "channel" or self.soffit_mm or self.handrail_width_mm:
                raise ValueError(
                    "A concrete balcony is one slab: no UPE frame, soffit or hardwood handrail"
                )
            if "concrete" not in self.deck_material.lower():
                raise ValueError("A concrete balcony's deck_material names its concrete")
        if self.baluster_profile == "square" and self.railing_style != "frederiksberg":
            raise ValueError("Square balusters apply to the Frederiksberg railing")
        if self.handrail_gap_mm and (not self.handrail_width_mm or self.continuous_railing):
            raise ValueError("A handrail gap needs a handrail and posts to carry it")
        if self.continuous_railing and self.railing_style not in ("norrebro", "osterbro"):
            raise ValueError(
                "Continuous railing currently supports the Nørrebro and Østerbro layouts only"
            )
        if self.frame_profile == "upe160" and (self.frame_height_mm, self.frame_width_mm) != (
            160,
            70,
        ):
            raise ValueError(
                "A UPE 160 frame is 160 × 70 mm; use frame_profile 'channel' for other sizes"
            )
        if self.handrail_radius_mm and (
            not self.handrail_width_mm
            or self.handrail_radius_mm >= min(self.handrail_width_mm / 2, self.handrail_height_mm)
        ):
            raise ValueError("A handrail radius needs a handrail larger than twice the radius")
        if self.tension_rod_rise_mm and not self.mounting.endswith("tension_rod"):
            raise ValueError("A tension-rod rise needs tension-rod mounting")
        if 0 < self.tension_rod_rise_mm < 500:
            raise ValueError("Tension rods must rise at least 500 mm above the deck")
        if self.screen_side != "none":
            from tetragon.render_mesh import balcony_fixings, screen_sides

            sides = screen_sides(self.model_dump())
            if any(getattr(self, side + "_splay_mm") for side in sides):
                raise ValueError("A privacy screen needs a square (unsplayed) side")
            if not all(getattr(self, side + "_railing") for side in sides):
                raise ValueError("A privacy screen stands outside a side with railing")
            for fixing in balcony_fixings(self.model_dump()):
                if fixing["side"] in sides and "rod" in fixing:
                    if fixing["wall_plate"][4] < self.screen_height_mm + 10:
                        raise ValueError(
                            "A tension rod's wall plate must stand at least 10 mm above the "
                            "privacy screen on its side"
                        )
        for edge in ("left", "front", "right"):
            length = (self.width_mm if edge == "front" else self.projection_mm) - 40
            end = 0
            for opening in sorted(
                (o for o in self.railing_openings if o.edge == edge), key=lambda o: o.offset_mm
            ):
                if opening.offset_mm < end or opening.offset_mm + opening.width_mm > length:
                    raise ValueError("Railing openings must fit their edge without overlapping")
                if 0 < opening.offset_mm - end < 80:
                    raise ValueError("Retained railing segments must be at least 80 mm")
                end = opening.offset_mm + opening.width_mm
            if 0 < length - end < 80:
                raise ValueError("Retained railing segments must be at least 80 mm")
        return self


class StairRun(Model):
    """One straight run: its origin the left corner of its first riser, climbing its local +y
    (rotation_deg turns local +x from the plan's +x), from base_mm above its storey."""

    origin: Point2
    rotation_deg: float = 0
    risers: Annotated[int, Field(ge=2, le=30)]
    base_mm: Coordinate = 0


class StairLanding(Model):
    outline: list[Point2] = Field(min_length=3, max_length=20)
    top_mm: Coordinate

    @model_validator(mode="after")
    def shape(self):
        validate_polygon(self.outline)
        return self


class Stair(ElementBase):
    """A stair of straight closed timber runs joined by landings, as Revit's Stair is drawn
    run by run. Each run climbs riser_mm per riser with goings of going_mm; landing n joins
    run n to run n + 1 at the top of run n. Built from treads, risers and side stringers
    (tetragon.stair_details.stair_parts): design geometry, not a structural or regulatory
    stair design."""

    kind: Literal["stair"] = "stair"
    material: str = "Timber stair - design"
    width_mm: Annotated[float, Field(ge=600, le=1800)] = 980
    going_mm: Annotated[float, Field(ge=220, le=360)] = 280
    riser_mm: Annotated[float, Field(ge=100, le=220)]
    runs: list[StairRun] = Field(min_length=1, max_length=10)
    landings: list[StairLanding] = Field(default_factory=list, max_length=9)
    landing_thickness_mm: Annotated[float, Field(ge=50, le=400)] = 150

    @model_validator(mode="after")
    def flights(self):
        if len(self.landings) != len(self.runs) - 1:
            raise ValueError("A stair has one landing between each two of its runs")
        top = self.runs[0].base_mm
        for number, run in enumerate(self.runs):
            if abs(run.base_mm - top) > 1:
                raise ValueError(f"Stair run {number + 1} must start where the one before ends")
            top = run.base_mm + run.risers * self.riser_mm
            if number < len(self.landings) and abs(self.landings[number].top_mm - top) > 1:
                raise ValueError(f"Stair landing {number + 1} must be at the top of its run")
        return self


class DormerWindow(Model):
    """A dormer's window, centred in its front (openings in dormers are centred), its sill
    `sill_mm` above the front's base, where the front's outer face meets the roof. Its joinery
    is a Window's, with the Window's checks."""

    width_mm: Positive = 1000
    height_mm: Positive = 1100
    sill_mm: Annotated[float, Field(ge=0)] = 300
    depth_mm: Positive = 100
    frame_mm: Positive = 60
    columns: Annotated[int, Field(ge=1, le=12)] = 2
    rows: Annotated[int, Field(ge=1, le=12)] = 1
    mullion_mm: Positive = 40
    glass_mm: Positive = 24
    sash_mm: Annotated[float, Field(ge=0, le=200)] = 0
    sill_projection_mm: Annotated[float, Field(ge=0, le=1000)] = 40
    row_ratios: list[Positive] | None = Field(default=None, max_length=12)
    column_ratios: list[Positive] | None = Field(default=None, max_length=12)
    glazing_bars: GlazingBars | None = None
    pane_overrides: list[PaneOverride] = Field(default_factory=list, max_length=144)
    material: str = Field(default="Timber window", max_length=80)
    display_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None

    @model_validator(mode="after")
    def joinery(self):
        # The Window's own checks, on the window this one builds as.
        Window.model_validate(
            {
                **self.model_dump(exclude={"material", "display_color"}),
                "id": "dormer_window",
                "storey": "dormer",
                "host": "dormer",
                "offset_mm": 0,
            }
        )
        return self


class Dormer(ElementBase):
    """A dormer (kvist) on a roof slope: a front wall standing on the slope, two cheeks whose
    feet follow the slope, its own roof running back into the slope, an opening in the host
    roof inside it, and optionally a window centred in its front.

    It stands over eave edge `edge` of roof `host` (see tetragon.dormers for the numbering: a
    rectangular roof's edge 0 is the eave on its origin's side, 2 the one opposite), its centre
    `offset_mm` along the edge from the edge's start, its front's outer face `setback_mm` in
    from the edge's line, in plan. It follows its roof when the roof changes. `width_mm` runs
    over its cheeks' outer faces; `front_height_mm` from the front's base (where its outer face
    meets the roof) to its eave, the underside of its roof at the front's outer face corners.

    Its roof: "gable" (ridge running back into the slope, a gable over the front), "hip" (a
    gable roof hipped at the front), "shed" (one slope falling to the front, flatter than the
    host's) or "flat", at `pitch_deg` (left out: 0 for flat, 15 for shed, 35 otherwise), with
    `overhang_mm` at the front and sides and `roof_thickness_mm` normal to its slopes. It must
    stand on one slope of its host: the build refuses one that crosses a ridge, hip, valley,
    verge or the eave.
    """

    kind: Literal["dormer"] = "dormer"
    # The front's and cheeks' cladding.
    material: str = "Zinc cladding"
    host: ID
    edge: Annotated[int, Field(ge=0, le=199)] = 0
    offset_mm: Annotated[float, Field(ge=0, le=1_000_000)]
    setback_mm: Annotated[float, Field(ge=-5000, le=100_000)] = 500
    width_mm: Annotated[float, Field(ge=300, le=20_000)] = 1800
    front_height_mm: Annotated[float, Field(ge=300, le=10_000)] = 1500
    roof_type: Literal["gable", "hip", "shed", "flat"] = "gable"
    pitch_deg: Annotated[float, Field(ge=0, le=75)] = 35
    overhang_mm: Annotated[float, Field(ge=0, le=2000)] = 150
    roof_thickness_mm: Annotated[float, Field(gt=0, le=1000)] = 150
    wall_thickness_mm: Annotated[float, Field(gt=0, le=1000)] = 150
    roof_material: str = Field(default="Zinc roofing", max_length=80)
    roof_display_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    window: DormerWindow | None = None

    @model_validator(mode="before")
    @classmethod
    def pitch_by_roof(cls, data):
        if isinstance(data, dict) and "pitch_deg" not in data:
            pitch = {"flat": 0, "shed": 15}.get(data.get("roof_type", "gable"), 35)
            data = {**data, "pitch_deg": pitch}
        return data

    @model_validator(mode="after")
    def fit(self):
        if self.roof_type == "flat" and self.pitch_deg != 0:
            raise ValueError("A flat dormer roof requires pitch_deg=0")
        if self.roof_type != "flat" and self.pitch_deg <= 0:
            raise ValueError(f"A {self.roof_type} dormer roof requires a positive pitch")
        if self.width_mm - 2 * self.wall_thickness_mm < 100:
            raise ValueError("A dormer's cheeks must leave at least 100 mm between them")
        window = self.window
        if window:
            if window.width_mm > self.width_mm - 2 * self.wall_thickness_mm:
                raise ValueError("A dormer's window must fit between its cheeks")
            if window.sill_mm + window.height_mm > self.front_height_mm:
                raise ValueError("A dormer's window must fit under its eave (front_height_mm)")
            if window.depth_mm > self.wall_thickness_mm:
                raise ValueError("A dormer's window frame is deeper than its front")
        return self

    def check_host(self, host):
        """What can be checked of the dormer's place without FreeCAD; the build checks that it
        stands on one slope (freecad_native.dormer_geometry)."""
        from tetragon.dormers import eave_edges, host_pitch_deg, roof_edges

        if not isinstance(host, Roof) or host.storey != self.storey:
            raise ValueError(f"{self.id}: a dormer must stand on a roof on its own storey")
        roof = host.model_dump()
        eaves = eave_edges(roof)
        if not eaves:
            raise ValueError(f"{self.id}: roof {host.id} is flat; a dormer needs a slope")
        if self.edge not in eaves:
            raise ValueError(
                f"{self.id}: edge {self.edge} of roof {host.id} is not an eave; "
                f"its eaves are edges {', '.join(map(str, eaves))}"
            )
        (ax, ay), (bx, by) = roof_edges(roof)[self.edge]
        if self.offset_mm > math.hypot(bx - ax, by - ay) + 1e-6:
            raise ValueError(f"{self.id}: offset_mm runs past the end of edge {self.edge}")
        if self.setback_mm < -host.overhang_mm - 1e-6:
            raise ValueError(f"{self.id}: its front stands past the eave of roof {host.id}")
        pitch = host_pitch_deg(roof)
        if pitch is None:
            return
        if self.roof_type == "shed" and self.pitch_deg >= pitch:
            raise ValueError(
                f"{self.id}: a shed dormer's roof must be flatter than its host's {pitch:g}°"
            )
        rise = self.wall_thickness_mm * math.tan(math.radians(pitch))
        if self.window and self.window.sill_mm <= rise:
            raise ValueError(
                f"{self.id}: the window's sill must clear the slope across the front: "
                f"over {rise:.0f} mm"
            )


Element = Annotated[
    Wall
    | Window
    | Door
    | Slab
    | Roof
    | Sweep
    | Balcony
    | Stair
    | Dormer
    | Column
    | Railing
    | Ceiling,
    Field(discriminator="kind"),
]


class Room(Model):
    id: ID
    name: str = Field(min_length=1, max_length=80)
    storey: ID
    outline: list[Point2] = Field(min_length=3, max_length=100)
    label_position: Point2 | None = None
    # Opt-in, never guessed from the name: presentation plans fill a stair well with a light
    # dotted stair hatch where no stair flight (a stair, or a sweep on its storey) is modelled
    # inside it.
    stair_well: bool = False
    # Revit's Department, which a view's color scheme may fill by (tetragon.color_fill). Left
    # out when blank.
    department: str = Field(default="", max_length=80, exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def boundary(self):
        validate_polygon(self.outline)
        return self


FillPattern = Literal[
    "solid", "diagonal_up", "diagonal_down", "crosshatch", "diagonal_crosshatch", "horizontal",
    "vertical", "brick", "concrete", "insulation",
]  # fmt: skip
LineStyle = Literal["thin", "medium", "wide", "dashed", "hidden", "invisible"]


class DrawingAnnotation(Model):
    id: ID
    kind: Literal[
        "note", "street", "address", "party_line", "dimension", "level", "section_marker",
        "filled_region", "masking_region", "detail_line", "revision_cloud", "angular_dimension",
    ]  # fmt: skip
    text: str = Field(default="", max_length=160)
    space: Literal["model", "paper"] = "model"
    points: list[Point3] = Field(min_length=1, max_length=100)
    offset_mm: Point2 = (0, 0)
    rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0
    font_mm: Annotated[float, Field(ge=1.5, le=8)] = 3
    evidence: Evidence = Field(default_factory=Evidence)
    boundary_type: Literal["party_wall", "parcel"] = "party_wall"
    host_wall_id: ID | None = None
    approximate: bool = False
    # A dimension's label when its text is longer than its line: "auto" centres it, or puts
    # it past the line's end when much longer; "centre" always centres it (a balcony width);
    # "beside" stands it across the line beside its middle (a short balcony depth).
    label_position: Literal["auto", "centre", "beside"] = "auto"
    # Revit's Filled Region: its boundary (points, closed) filled with a pattern in a colour
    # (tetragon.detailing.FILL_PATTERNS); a Masking Region is filled opaque white, hiding what
    # lies under it. Both draw their boundary in a line style ("invisible": none), as a Detail
    # Line (points, a polyline) draws itself.
    fill_pattern: FillPattern = "diagonal_crosshatch"
    fill_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#000000"
    line_style: LineStyle = "thin"
    # Revit's Text: a leader from the note to what it notes (its end, or an elbow then its end,
    # model points) with an arrowhead or a dot there; its type's bold and opaque background;
    # its lines aligned left, centred or right about its point. Notes only.
    leader: list[Point3] = Field(default_factory=list, max_length=2)
    arrowhead: Literal["arrow", "dot"] = "arrow"
    bold: bool = False
    background: Literal["transparent", "opaque"] = "transparent"
    align: Literal["left", "center", "right"] = "left"
    # Revit's Revision Cloud: a closed boundary (points) clouded round what a revision changed,
    # tagged with that revision (Project.revisions). Left out for other annotations.
    revision_id: ID | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def geometry(self):
        if self.kind != "note" and (
            self.leader or self.arrowhead != "arrow" or self.bold
            or self.background != "transparent" or self.align != "left"
        ):  # fmt: skip
            raise ValueError("Leaders, bold, backgrounds and alignment apply only to notes")
        if self.leader and self.space != "model":
            raise ValueError("A note's leader needs model points")
        if self.approximate and self.kind != "dimension":
            raise ValueError("Approximate labels apply only to dimensions")
        if self.label_position != "auto" and self.kind != "dimension":
            raise ValueError("Label positions apply only to dimensions")
        region = self.kind in ("filled_region", "masking_region")
        if self.kind != "filled_region" and (
            self.fill_pattern != "diagonal_crosshatch" or self.fill_color != "#000000"
        ):
            raise ValueError("Fill patterns and colours apply only to filled regions")
        if self.line_style != "thin" and not region and self.kind != "detail_line":
            raise ValueError("Line styles apply only to regions and detail lines")
        if (self.kind == "revision_cloud") != (self.revision_id is not None):
            raise ValueError("A revision cloud names its revision; nothing else does")
        if self.kind == "revision_cloud" and (self.space != "model" or len(self.points) < 3):
            raise ValueError("A revision cloud needs a boundary of at least three model points")
        if self.kind == "detail_line" and (self.space != "model" or self.line_style == "invisible"):
            raise ValueError("A detail line needs model points and a visible line style")
        if region and (self.space != "model" or len(self.points) < 3):
            raise ValueError("A region needs a boundary of at least three model points")
        if self.kind in ("party_line", "dimension", "section_marker", "detail_line"):
            if len(self.points) < 2 or any(
                math.dist(a, b) < 1e-6 for a, b in zip(self.points, self.points[1:], strict=False)
            ):
                raise ValueError("Line annotations need distinct consecutive points")
        if self.kind == "dimension":
            if self.space != "model" or len(self.points) < 2:
                raise ValueError(
                    "Dimensions require at least two model points; never label paper distance "
                    "as building distance"
                )
            # Revit's continuous dimension: a string of references along one line, in order.
            start, end = self.points[0], self.points[-1]
            length = math.dist(start, end)
            along = [
                sum((p[i] - start[i]) * (end[i] - start[i]) for i in range(3)) / length
                for p in self.points
            ]
            off = [
                math.sqrt(max(0.0, math.dist(p, start) ** 2 - t * t))
                for p, t in zip(self.points, along, strict=True)
            ]
            if max(off) > 1:
                raise ValueError("A dimension string's points lie on one line")
            if any(b - a < 1 for a, b in zip(along, along[1:], strict=False)):
                raise ValueError("A dimension string's points run in order along its line")
        if self.kind == "angular_dimension":
            # Revit's Angular Dimension: its vertex, a point on each of its two lines and one
            # on its arc (tetragon.detailing.angular), all model points.
            if self.space != "model" or len(self.points) != 4:
                raise ValueError(
                    "An angular dimension is four model points: its vertex, a point on each "
                    "line and one on its arc"
                )
            if any(math.dist(self.points[0], p) < 1 for p in self.points[1:]):
                raise ValueError("An angular dimension's points lie apart from its vertex")
        if self.kind == "level" and self.space != "model":
            raise ValueError("Level markers require a model elevation")
        if self.kind in ("note", "street", "address") and not self.text.strip():
            raise ValueError("Text annotation cannot be empty")
        return self


class SheetPresentation(Model):
    """Illustrative surface treatment, never a material specification or survey assertion."""

    wall_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#d9c89e"
    roof_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#ba704d"
    joinery_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#51473b"
    glass_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#c6d3d1"
    accent_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#0070ff"
    surface_patterns: bool = True
    show_dimensions: bool = False
    show_opening_tags: bool = False
    show_levels: bool = False
    floor_patterns: bool = False
    show_scale_bar: bool = False
    glazing_shading: bool = False
    # False: brick walls and brick arches take wall_color, not their elements' display_color (a
    # render tint), e.g. light house-style sales elevations over weathered-brick renders.
    element_wall_colors: bool = True
    # A plan draws the project's section and elevation markers, as working plans do. Left out
    # when False, so presentation styles without it read and write as before.
    show_view_markers: bool = Field(default=False, exclude_if=lambda v: not v)


class SourceOverlay(Model):
    """Registered PNG from the project's hashed references, using its pixel calibration."""

    reference_id: ID
    pixel_origin: Point2
    model_origin_mm: Point2 = (0, 0)
    crop_px: tuple[int, int, int, int]
    model_opacity: Annotated[float, Field(ge=0, le=1)] = 0.2

    @model_validator(mode="after")
    def crop(self):
        x0, y0, x1, y1 = self.crop_px
        if min(x0, y0) < 0 or x1 <= x0 or y1 <= y0:
            raise ValueError("Crop must be a positive rectangle in source pixels")
        return self


class Drawing(Model):
    id: ID
    title: str
    kind: Literal["plan", "site", "section", "elevation", "axonometric"]
    axis: Literal["x", "y", "z"]
    position_mm: Coordinate = 0
    direction: Literal[-1, 1] = 1
    scale: Annotated[int, Field(ge=1, le=1000)] = 100
    detail: Literal["outline", "architectural"] = "outline"
    paper: Literal["A4", "A3", "A2", "A1"] = "A3"
    presentation: SheetPresentation | None = None
    element_ids: list[ID] | None = Field(default=None, min_length=1, max_length=10000)
    sheet_number: str = Field(default="", max_length=30)
    revision_label: str = Field(default="", max_length=20)
    # Revit's Revisions on Sheet: revisions its schedule lists besides those clouded on it.
    revisions: list[ID] = Field(default_factory=list, max_length=50, exclude_if=lambda v: not v)
    issue_date: str = Field(default="", max_length=30)
    drawn_by: str = Field(default="", max_length=60)
    status: str = Field(default="Study / verify dimensions", max_length=100)
    annotations: list[DrawingAnnotation] = Field(default_factory=list, max_length=500)
    show_sill_heights: bool = False
    source_overlay: SourceOverlay | None = None
    show_rooms: bool = True
    # False keeps room names but omits their "≈ m²" areas, e.g. on visual sales sheets.
    show_room_areas: bool = True
    # Revit's Color Scheme: a plan's rooms filled by their name or department, with a Color
    # Fill Legend (tetragon.color_fill). Left out when none.
    color_scheme: Literal["name", "department"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Revit's Area Plan: a floor plan in an area scheme draws its level's areas, their
    # boundaries and a tag in each (tetragon.areas: Gross Building, to the exterior walls'
    # outer faces). Left out when none.
    area_scheme: Literal["gross"] | None = Field(default=None, exclude_if=lambda v: v is None)
    show_balcony_dimensions: bool = False
    # Elevations: a Ca. width under each balcony ("each"), or one per column of balconies of
    # one width, in a row under the facade ("column").
    balcony_dimension_layout: Literal["each", "column"] = "each"
    # A plan's mode: a floor plan cut ("cut"), a roof plan seen from above ("roof"), or
    # Revit's Reflected Ceiling Plan ("ceiling": its level's ceilings above its cut, as seen in
    # a mirror on the floor, with the walls it cuts).
    plan_mode: Literal["cut", "roof", "ceiling"] = "cut"
    # Revit's view Phase and Phase Filter (tetragon.phasing.FILTERS): the phase the view shows
    # the model in, and how it draws each element's status there (by category, overridden:
    # existing halftone, demolished dashed; or not at all). Left out at their defaults, the
    # proposal shown complete: as every view drew before.
    phase: Literal["existing", "new"] = Field(default="new", exclude_if=lambda v: v == "new")
    phase_filter: Literal[
        "show_all",
        "show_complete",
        "show_demo_new",
        "show_new",
        "show_previous_demo",
        "show_previous_new",
        "show_previous_phase",
        "none",
    ] = Field(default="show_complete", exclude_if=lambda v: v == "show_complete")
    # Revit's crop region: the view's extent in model mm along its two axes, (low, low, high,
    # high): x and y in a plan; across (x for a view along y, y for one along x) and z in a
    # section or elevation. Crop View clips the view to it, live and on its sheet; Crop Region
    # Visible draws its boundary in the live view. Each is left out of files while unset, so
    # views without them read, write and build as before (tetragon.view_tools.crop_axes).
    crop_view: bool = Field(default=False, exclude_if=lambda v: not v)
    crop_region_visible: bool = Field(default=False, exclude_if=lambda v: not v)
    crop_region_mm: tuple[Coordinate, Coordinate, Coordinate, Coordinate] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Revit's Callout: this view is a closer look at a region of the view `callout_of` (the
    # same kind of view at the same place, cropped to the region), which marks it. Left out
    # when the view is no callout.
    callout_of: ID | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def orientation(self):
        if self.crop_region_mm is not None:
            low_a, low_b, high_a, high_b = self.crop_region_mm
            if high_a - low_a < 100 or high_b - low_b < 100:
                raise ValueError("A crop region is at least 100 mm each way, its lows first")
        if (self.crop_view or self.crop_region_visible) and self.crop_region_mm is None:
            raise ValueError("Crop View and Crop Region Visible need a crop region")
        if self.callout_of and not (self.crop_view and self.crop_region_mm is not None):
            raise ValueError("A callout is cropped to its region: Crop View and a crop region")
        if self.kind == "axonometric" and (self.crop_view or self.crop_region_mm is not None):
            raise ValueError("A 3D view takes a section box, not a crop region")
        if self.plan_mode != "cut" and (
            self.kind != "plan"
            or self.detail != "architectural"
            or self.source_overlay
            or self.show_balcony_dimensions
        ):
            raise ValueError(
                ("Roof projection" if self.plan_mode == "roof" else "A reflected ceiling plan")
                + " requires an architectural plan without a floor overlay or balcony dimensions"
            )
        if self.area_scheme and (
            self.kind != "plan" or self.plan_mode != "cut" or self.detail != "architectural"
        ):
            raise ValueError("An area scheme is a floor plan's, cut and architectural")
        if self.show_balcony_dimensions and self.detail != "architectural":
            raise ValueError("Balcony dimensions require architectural detail")
        if self.source_overlay and (self.kind != "plan" or self.detail != "architectural"):
            raise ValueError("Source overlays require an architectural floor plan")
        if len({a.id for a in self.annotations}) != len(self.annotations):
            raise ValueError("Duplicate annotation IDs")
        from tetragon.detailing import REGIONS, angular, view_frame

        to2d = view_frame({"axis": self.axis, "direction": self.direction})[0]
        for a in self.annotations:
            if a.kind in REGIONS:
                try:
                    validate_polygon([to2d(p) for p in a.points])
                except ValueError as exc:
                    raise ValueError(f"Region {a.id} in its view: {exc}") from None
            if a.kind == "angular_dimension":
                seen = [to2d(p) for p in a.points]
                if any(math.dist(seen[0], q) < 1 for q in seen[1:]):
                    raise ValueError(f"Angular dimension {a.id} lies on its vertex in its view")
                try:
                    angular(seen)
                except ValueError as exc:
                    raise ValueError(f"Angular dimension {a.id} in its view: {exc}") from None
        if self.annotations and self.detail != "architectural":
            raise ValueError("Annotations require architectural detail")
        if self.detail == "outline" and self.paper != "A3":
            raise ValueError("Non-A3 sheets require architectural detail")
        if (self.presentation or self.kind == "axonometric") and self.detail != "architectural":
            raise ValueError("Presentation and axonometric views require architectural detail")
        if self.kind == "axonometric" and (self.axis != "z" or not self.presentation):
            raise ValueError("Axonometric views require axis z and a presentation style")
        if self.kind in ("plan", "site") and self.axis != "z":
            raise ValueError("Plan drawings use axis z")
        if self.kind == "site" and self.detail != "architectural":
            raise ValueError("Site plans require architectural detail")
        if (
            any(a.kind == "party_line" and a.boundary_type == "parcel" for a in self.annotations)
            and self.kind != "site"
        ):
            raise ValueError("Cadastral parcel boundaries belong only on site plans")
        if self.kind in ("section", "elevation") and self.axis == "z":
            raise ValueError("Sections/elevations use axis x or y")
        return self


PAPER_MM = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}


class SheetView(Model):
    """A view on a sheet: its drawing, centred at (x_mm, y_mm) on the paper, from its top left."""

    drawing: ID
    x_mm: Annotated[float, Field(ge=0)]
    y_mm: Annotated[float, Field(ge=0)]


class Sheet(Model):
    """A sheet of several views, as Revit places views on a sheet: each view's drawing, cropped
    to what it draws, at its place on the paper, under the sheet's title block. Each view's
    own sheet is drawn as before; this is a page of its own (tetragon.sheet_composition). A
    sheet whose last view was deleted stays, empty, as Revit's does."""

    id: ID
    number: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=100)
    paper: Literal["A4", "A3", "A2", "A1"] = "A3"
    views: list[SheetView] = Field(max_length=12)
    revision_label: str = Field(default="", max_length=20)
    # Revit's Revisions on Sheet, as a drawing's.
    revisions: list[ID] = Field(default_factory=list, max_length=50, exclude_if=lambda v: not v)
    issue_date: str = Field(default="", max_length=30)

    @model_validator(mode="after")
    def placed(self):
        if len({v.drawing for v in self.views}) != len(self.views):
            raise ValueError(f"Sheet {self.number} places a view twice")
        width, height = PAPER_MM[self.paper]
        if any(v.x_mm > width or v.y_mm > height for v in self.views):
            raise ValueError(f"Sheet {self.number} places a view off its {self.paper} paper")
        return self


class Grid(Model):
    """A grid line, as Revit's Grid: a named datum line in plan, on every level. Plans draw it
    from its start to its end with its bubble (head) beyond the end, and sections and
    elevations draw it where it crosses them (tetragon.grids)."""

    id: ID
    name: str = Field(min_length=1, max_length=10)
    start: Point2
    end: Point2

    @model_validator(mode="after")
    def line(self):
        if math.dist(self.start, self.end) < 100:
            raise ValueError(f"Grid {self.name} needs its ends at least 100 mm apart")
        return self


class RoomSeparator(Model):
    """A room separation line, as Revit's Room Separator: a line in a level's plan that bounds
    rooms where no wall does, as between an open kitchen and its living room. It builds
    nothing; rooms and the room audit take it as a boundary (tetragon.room_audit), and working
    plans draw it as a thin line."""

    id: ID
    storey: ID
    start: Point2
    end: Point2

    @model_validator(mode="after")
    def line(self):
        if math.dist(self.start, self.end) < 10:
            raise ValueError(f"Room separator {self.id} needs its ends at least 10 mm apart")
        return self


def coexist(a, b, sets=None):
    """Whether two elements stand together in some phase and design: both in the building as
    it stands, or both in the proposal, and not in two options of one option set (`sets`:
    {option: its set}). A demolished door and a new window in its place never do, nor the
    windows of two alternative designs for one facade."""
    if (
        sets
        and a.design_option
        and b.design_option
        and a.design_option != b.design_option
        and sets.get(a.design_option) == sets.get(b.design_option)
    ):
        return False
    return (a.phase_created == "existing" and b.phase_created == "existing") or (
        a.phase_demolished == "none" and b.phase_demolished == "none"
    )


def designs(element, host):
    """A hosted element (an opening, a dormer) is in its host's design: the main model's host
    takes the main model's or any option's, an option's host only that option's."""
    if host.design_option is not None and element.design_option != host.design_option:
        where = f"option {element.design_option}" if element.design_option else "the main model"
        raise ValueError(
            f"{element.id} is in {where} but its host {host.id} is in option "
            f"{host.design_option}: put it in that option"
        )


def phases(element, host):
    """A hosted element (an opening, a dormer) stands only while its host does: it isn't
    existing in a new host, and goes when its host is demolished, as in Revit."""
    if element.phase_created == "existing" and host.phase_created == "new":
        raise ValueError(f"{element.id}: an existing element can't stand in new {host.id}")
    if host.phase_demolished == "new" and element.phase_demolished != "new":
        raise ValueError(f"{element.id}: its host {host.id} is demolished; demolish it too")


class DesignOption(Model):
    id: ID
    name: str = Field(min_length=1, max_length=100)


class OptionSet(Model):
    """Revit's design option set: alternative designs for one part of the building (balconies
    full width or in pairs, say), one of them primary. The model, its schedules and views are
    the main model and each set's primary option, unless a build chooses others
    (tetragon.design_options)."""

    id: ID
    name: str = Field(min_length=1, max_length=100)
    options: list[DesignOption] = Field(min_length=1, max_length=20)
    primary: ID

    @model_validator(mode="after")
    def primary_option(self):
        ids = [o.id for o in self.options]
        if len(set(ids)) != len(ids):
            raise ValueError(f"{self.id}: its options' ids must be unique")
        if self.primary not in ids:
            raise ValueError(
                f"{self.id}: its primary option {self.primary} isn't one of its options"
            )
        return self


class Revision(Model):
    """Revit's Sheet Issues/Revisions: one revision of the drawings, in the project's sequence
    (tetragon.revisions). Its number (P01, A) tags its clouds and heads its row in a sheet's
    revision schedule."""

    id: ID
    number: str = Field(min_length=1, max_length=20)
    date: str = Field(default="", max_length=20)
    description: str = Field(default="", max_length=200)
    issued: bool = False


class Project(Model):
    schema_version: Literal[1] = 1
    id: ID
    name: str = Field(min_length=1, max_length=200)
    revision: Annotated[int, Field(ge=0)] = 0
    units: Literal["mm"] = "mm"
    site: Site = Field(default_factory=Site)
    storeys: list[Storey] = Field(default_factory=list, max_length=200)
    elements: list[Element] = Field(default_factory=list, max_length=10000)
    references: list[Reference] = Field(default_factory=list, max_length=1000)
    drawings: list[Drawing] = Field(default_factory=list, max_length=100)
    rooms: list[Room] = Field(default_factory=list, max_length=1000)
    notes: str = Field(default="", max_length=10000)
    # Sheets of several views. Left out when there are none, so projects without them read and
    # write exactly as before.
    sheets: list[Sheet] = Field(default_factory=list, max_length=100, exclude_if=lambda v: not v)
    # Grid lines, likewise left out when there are none.
    grids: list[Grid] = Field(default_factory=list, max_length=200, exclude_if=lambda v: not v)
    # Room separation lines, likewise.
    room_separators: list[RoomSeparator] = Field(
        default_factory=list, max_length=2000, exclude_if=lambda v: not v
    )
    # Revit's design option sets (tetragon.design_options), likewise.
    option_sets: list[OptionSet] = Field(
        default_factory=list, max_length=50, exclude_if=lambda v: not v
    )
    # Revit's revisions, in sequence (tetragon.revisions), likewise.
    revisions: list[Revision] = Field(
        default_factory=list, max_length=200, exclude_if=lambda v: not v
    )

    @model_validator(mode="after")
    def relationships(self):
        collections = [self.storeys, self.elements, self.references, self.drawings, self.rooms]
        for collection in [*collections, self.sheets, self.grids, self.room_separators]:
            ids = [x.id for x in collection]
            if len(set(ids)) != len(ids):
                raise ValueError("Duplicate IDs in project collection")
        names = [g.name for g in self.grids]
        if len(set(names)) != len(names):
            raise ValueError("Grid names must be unique")
        # Each option is named by its id across the project: an element says only its option.
        option_sets = {o.id: s.id for s in self.option_sets for o in s.options}
        named = [s.id for s in self.option_sets] + [
            o.id for s in self.option_sets for o in s.options
        ]
        if len(set(named)) != len(named):
            raise ValueError("Option set and design option ids must be unique")
        for element in self.elements:
            if element.design_option is not None and element.design_option not in option_sets:
                raise ValueError(f"{element.id}: unknown design option {element.design_option}")
        revisions = {r.id for r in self.revisions}
        if len(revisions) != len(self.revisions) or len({r.number for r in self.revisions}) != len(
            self.revisions
        ):
            raise ValueError("Revision ids and numbers must be unique")
        named = [r for d in [*self.drawings, *self.sheets] for r in d.revisions]
        named += [a.revision_id for d in self.drawings for a in d.annotations if a.revision_id]
        if set(named) - revisions:
            raise ValueError(f"Unknown revisions: {sorted(set(named) - revisions)}")
        drawings = {d.id for d in self.drawings}
        numbers = [d.sheet_number for d in self.drawings if d.sheet_number]
        for sheet in self.sheets:
            missing = {v.drawing for v in sheet.views} - drawings
            if missing:
                raise ValueError(f"Sheet {sheet.number} places unknown views: {sorted(missing)}")
            numbers.append(sheet.number)
        if len(set(numbers)) != len(numbers):
            raise ValueError("Sheet numbers must be unique")
        storeys = {x.id: x for x in self.storeys}
        elements = {x.id: x for x in self.elements}
        references = {x.id: x for x in self.references}
        from graphlib import CycleError, TopologicalSorter

        dependencies = {}
        for element in self.elements:
            cutters = getattr(element, "trim_by", [])
            if len(cutters) != len(set(cutters)):
                raise ValueError(f"{element.id}: duplicate trimming element")
            if set(cutters) - elements.keys():
                raise ValueError(f"{element.id}: unknown trimming element")
            dependencies[element.id] = set(cutters)
            caps = getattr(element, "cap_by", [])
            if len(caps) != len(set(caps)):
                raise ValueError(f"{element.id}: duplicate capping element")
            if set(caps) - elements.keys():
                raise ValueError(f"{element.id}: unknown capping element")
            if any(elements[c].kind not in ("roof", "sweep", "slab", "dormer") for c in caps):
                raise ValueError(
                    f"{element.id}: a wall is capped only by a roof, sweep or slab, or a dormer"
                )
            dependencies[element.id] |= set(caps)
        from tetragon.wall_joins import problems

        joins = problems(
            [
                (wall.model_dump(), storeys[wall.storey].elevation_mm + wall.base_mm)
                for wall in self.elements
                if isinstance(wall, Wall) and wall.storey in storeys
            ]
            if any(
                isinstance(e, Wall) and (e.start_join != "auto" or e.end_join != "auto")
                for e in self.elements
            )
            else []
        )
        if joins:
            raise ValueError(joins[0])
        # Walls also depend on their openings in the native document, and roofs on their
        # dormers.
        for element in self.elements:
            if isinstance(element, Opening | Dormer) and element.host in dependencies:
                dependencies[element.host].add(element.id)
        try:
            tuple(TopologicalSorter(dependencies).static_order())
        except CycleError:
            raise ValueError("Element trimming creates a dependency cycle") from None
        views = {d.id: d for d in self.drawings}
        for drawing in self.drawings:
            if drawing.callout_of is not None:
                parent = views.get(drawing.callout_of)
                if parent is None or parent.id == drawing.id:
                    raise ValueError(f"{drawing.id}: a callout of an unknown view")
                if (parent.kind, parent.axis) != (drawing.kind, drawing.axis):
                    raise ValueError(f"{drawing.id}: a callout is the same kind of view as its own")
            if drawing.source_overlay:
                ref = references.get(drawing.source_overlay.reference_id)
                if not ref or not ref.calibration or ref.calibration.unit != "pixel":
                    raise ValueError("Source overlay requires a reference calibrated in pixels")
            if drawing.element_ids and set(drawing.element_ids) - elements.keys():
                raise ValueError(f"{drawing.id}: unknown selected element IDs")
            for a in drawing.annotations:
                if a.kind == "party_line" and a.boundary_type == "party_wall":
                    wall = elements.get(a.host_wall_id)
                    if not isinstance(wall, Wall) or not wall.party_wall:
                        raise ValueError(
                            "Party-wall lines require a host explicitly identified as a separating wall or adjoining gable/brandmur"
                        )
                    if a.space != "model":
                        raise ValueError(
                            "Party-wall lines must use model coordinates on their host"
                        )
                    from tetragon.layout import point_distance

                    if any(
                        point_distance(p[:2], wall.start, wall.end) > wall.thickness_mm / 2 + 1e-6
                        for p in a.points
                    ):
                        raise ValueError("Party-wall annotation lies off its host wall")
        sources = {x.id for x in self.references}
        evidences = [e for s in self.storeys for e in s.parameter_evidence.values()]
        evidences += [e for element in self.elements for e in element.parameter_evidence.values()]
        evidences += [a.evidence for d in self.drawings for a in d.annotations]
        if any(set(e.source_ids) - sources for e in evidences):
            raise ValueError("Unknown parameter/annotation evidence source")
        openings: dict[str, list[Opening]] = {}
        for room in self.rooms:
            if room.storey not in storeys:
                raise ValueError(f"{room.id}: unknown storey")
        for separator in self.room_separators:
            if separator.storey not in storeys:
                raise ValueError(f"{separator.id}: unknown storey {separator.storey}")
        for element in self.elements:
            if element.storey not in storeys:
                raise ValueError(f"{element.id}: unknown storey {element.storey}")
            if set(element.evidence.source_ids) - sources:
                raise ValueError(f"{element.id}: unknown evidence source")
            if isinstance(element, Dormer):
                element.check_host(elements.get(element.host))
                phases(element, elements[element.host])
                designs(element, elements[element.host])
            if isinstance(element, Opening):
                host = elements.get(element.host)
                if isinstance(host, Wall):
                    phases(element, host)
                    designs(element, host)
                if not isinstance(host, Wall) or host.storey != element.storey:
                    raise ValueError(
                        f"{element.id}: opening must reference a wall on the same storey"
                    )
                if element.offset_mm + element.width_mm > math.dist(host.start, host.end) + 1e-6:
                    raise ValueError(f"{element.id}: opening extends past wall end")
                if element.sill_mm + element.height_mm > host.height_mm + 1e-6:
                    raise ValueError(f"{element.id}: opening extends above wall")
                if (
                    element.recess_mm is not None
                    and element.recess_mm + element.depth_mm > host.thickness_mm
                ):
                    raise ValueError(f"{element.id}: frame extends beyond host thickness")
                if element.head_arch:
                    from tetragon.layout import point_distance
                    from tetragon.opening_layout import head_arch_geometry

                    x0, x1, z0, z1 = head_arch_geometry(element.model_dump())["bounds"]
                    length = math.dist(host.start, host.end)
                    bottom = storeys[host.storey].elevation_mm + host.base_mm
                    for end, past in ((host.start, x0 < -1e-6), (host.end, x1 > length + 1e-6)):
                        # Past an end, the arch must meet a wall whose centre line passes
                        # through it, at the arch's height: the build trims the arch there and
                        # refuses what it cannot carry (freecad_native.head_arch_shape). Past a
                        # free end it would stand in the air.
                        if past and not any(
                            isinstance(w, Wall)
                            and w.id != host.id
                            and w.storey in storeys
                            and point_distance(end, w.start, w.end) < 1e-6
                            and storeys[w.storey].elevation_mm + w.base_mm < bottom + z1
                            and storeys[w.storey].elevation_mm + w.base_mm + w.height_mm
                            > bottom + z0
                            for w in self.elements
                        ):
                            raise ValueError(f"{element.id}: head arch extends past wall end")
                    if z1 > host.height_mm + 1e-6:
                        raise ValueError(f"{element.id}: head arch extends above wall")
                    if element.head_arch.depth_mm > host.thickness_mm:
                        raise ValueError(f"{element.id}: head arch is deeper than its host")

                def extent(opening):
                    # The opening and, above it, the box around its head arch.
                    boxes = [
                        (
                            opening.offset_mm,
                            opening.offset_mm + opening.width_mm,
                            opening.sill_mm,
                            opening.sill_mm + opening.height_mm,
                        )
                    ]
                    if opening.head_arch:
                        from tetragon.opening_layout import head_arch_geometry

                        boxes.append(head_arch_geometry(opening.model_dump())["bounds"])
                    return boxes

                for other in openings.setdefault(host.id, []):
                    if not coexist(element, other, option_sets):
                        continue  # a demolished opening and one made new in its place
                    if (
                        element.offset_mm < other.offset_mm + other.width_mm
                        and other.offset_mm < element.offset_mm + element.width_mm
                        and element.sill_mm < other.sill_mm + other.height_mm
                        and other.sill_mm < element.sill_mm + element.height_mm
                    ):
                        raise ValueError(f"Overlapping openings: {element.id} and {other.id}")
                    for a, b, archer, clear in (
                        (extent(element)[1:], extent(other), element, other),
                        (extent(other)[1:], extent(element), other, element),
                    ):
                        if any(
                            p0 < q1 and q0 < p1 and r0 < s1 and s0 < r1
                            for p0, p1, r0, r1 in a
                            for q0, q1, s0, s1 in b
                        ):
                            raise ValueError(f"The head arch of {archer.id} overlaps {clear.id}")
                openings[host.id].append(element)
        return self

    def quality_notes(self) -> list[str]:
        notes = []
        estimates = [x.id for x in self.elements if x.evidence.status == "estimated"]
        if estimates:
            notes.append(f"{len(estimates)} elements use estimated geometry; not survey verified")
        if self.site.origin_easting_m is None:
            notes.append("Local coordinates only: site origin has not been georeferenced")
        if self.site.vertical_datum == "unknown":
            notes.append("Vertical datum is unknown")
        if not self.elements:
            notes.append("No building geometry yet")
        if any(
            isinstance(e, Balcony) and e.mounting not in ("none", "cantilever")
            for e in self.elements
        ):
            from tetragon.balcony_documentation import fixing_conflicts

            notes += fixing_conflicts(self.model_dump(mode="json"))
        return notes
