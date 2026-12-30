"""Version 1 public project contract. Model lengths are millimetres; angles are degrees."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tetragon.fixture_types import FIXTURE_FIELDS, FIXTURE_MATERIALS, FIXTURE_SIZES

# Plain Python, shared with Studio's profile editor; re-exported for existing importers.
from tetragon.geometry2d import validate_polygon  # noqa: F401

ID = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
Positive = Annotated[float, Field(gt=0, le=1_000_000)]
Coordinate = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
Point2 = tuple[Coordinate, Coordinate]
# A keynote's key, as Revit's keynote table has them: "04 21 13.A1", "B2010", "1.3".
KeynoteKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 .\-_/]{0,23}$")]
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


class GroupMembership(Model):
    """An element's place in Revit's Model Group (tetragon.model_groups): its group and that
    group's name, and the instance it belongs to, placed at `origin` (plan, model mm) turned by
    `rotation_deg`. Every member of an instance says the same instance placement; every member
    of a group says the same name. An annotation's place in a Detail Group
    (tetragon.detail_groups) says the same, its origin in its view's frame."""

    id: ID
    name: str = Field(min_length=1, max_length=80)
    instance: ID
    origin: Point2
    rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0.0


class ByFace(Model):
    """Revit's by-face elements' link to their mass (Model by Face; tetragon.placing's
    walls_by_face, floors_by_face, roof_by_face): the in-place form `form` and, for a wall, its
    face ("side:N"; on a revolution's curved side, its half "round:0" or "round:1") and the
    Location Line put on it. Update to Face (placing.updated_to_face)
    makes the element again from the form as it is now."""

    form: ID
    face: Annotated[str, Field(pattern=r"^(top|side:\d{1,3}|round:[01])$")] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    location: Literal["centerline", "finish-exterior", "finish-interior"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # A roof on a blend's sloped sides, not its top.
    sloped: bool = Field(default=False, exclude_if=lambda v: not v)
    # A roof on a revolution's top that steps straight up (a lantern on a dome): its tier,
    # 0 the lowest, and whether its first opening is the step's (Update to Face remakes it).
    tier: int = Field(default=0, ge=0, le=20, exclude_if=lambda v: not v)
    step: bool = Field(default=False, exclude_if=lambda v: not v)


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
    # Revit's Pin: the workbench won't move, rotate, mirror, align, trim, split or delete a
    # pinned element until it is unpinned (tetragon.placing.pin_refusal). Left out when
    # unpinned, so older files read and write as before.
    pinned: bool = Field(default=False, exclude_if=lambda v: not v)
    # Revit's Model Group: the group instance the element is a member of. Left out when it is
    # in none, so older files read and write as before.
    group: GroupMembership | None = Field(default=None, exclude_if=lambda v: v is None)
    # Made by face of an in-place form or mass (ByFace): walls, floors and roofs only. Left out
    # otherwise, so older files read and write as before.
    by_face: ByFace | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's Keynote type parameter: a key of the project's keynote table (Project.keynotes)
    # that its Element Keynote tags show (tetragon.keynotes). Left out when unset.
    keynote: KeynoteKey | None = Field(default=None, exclude_if=lambda v: v is None)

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


class CurtainDoor(Model):
    """Revit's curtain wall door panel (tetragon.curtain): bay `bay` (0 at the wall's start)
    opens as a glazed door from the floor to the first grid line at door height."""

    bay: Annotated[int, Field(ge=0, le=200)]
    leaves: Literal[1, 2] = 1
    hinge: Literal["left", "right"] = "left"
    # "in" swings to the wall's left (local +y), as a door's; "out" to its exterior.
    swing: Literal["in", "out"] = "out"


class CurtainPanel(Model):
    """Revit's curtain panel type for a cell of the grid (tetragon.curtain): bay `bay` (0 at the
    wall's start) in row `row` (0 at its base; every row when left out) is a Solid panel (an
    opaque spandrel, the glass's thickness) or Empty (no panel; its mullions stay)."""

    bay: Annotated[int, Field(ge=0, le=200)]
    row: Annotated[int, Field(ge=0, le=200)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    panel: Literal["solid", "empty"]


class CurtainGrid(Model):
    """Revit's curtain wall type (tetragon.curtain): bays and rows no larger than the
    spacings, mullions on every grid line, glass panels between; door panels in `doors`."""

    u_spacing_mm: Annotated[float, Field(ge=300, le=6000)] = 1500.0
    v_spacing_mm: Annotated[float, Field(ge=300, le=6000)] = 1500.0
    mullion_width_mm: Annotated[float, Field(ge=20, le=300)] = 60.0
    # Revit's mullion type: Rectangular (the wall's depth through, mullion_width_mm across) or
    # Circular (a round bar mullion_width_mm across). A door panel's frame stays rectangular.
    mullion_profile: Literal["rectangular", "circular"] = Field(
        default="rectangular", exclude_if=lambda v: v == "rectangular"
    )
    # Revit's corner mullion, where this wall's end meets at an angle the end of another
    # curtain wall taking the same one (tetragon.curtain.corner_post): "quad", a square post;
    # "l", two legs along the walls, the panels meeting their ends; "trapezoid", a side square
    # to each wall, the panels meeting them; "v", a leg square to each wall across its end
    # (mullion_width_mm thick), the two meeting in a V on the inside, the panels meeting the
    # legs' sides. Neither wall keeps its own edge mullion there.
    # "none" (or two different ones): the walls meet as an L, one edge mullion between them.
    corner_mullion: Literal["none", "quad", "l", "trapezoid", "v"] = Field(
        default="none", exclude_if=lambda v: v == "none"
    )
    # Its size: a quad's side, an L's Leg (from where the centre lines meet), a trapezoid's
    # Center Width, a V's Leg (from the inner joint). Left out: the larger wall thickness as the side, and as the distance
    # from the corner of an L's leg ends and a trapezoid's sides. The wall sorting first sets it.
    corner_mullion_mm: Annotated[float, Field(ge=10, le=2000)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    panel_mm: Annotated[float, Field(ge=4, le=100)] = 24.0
    doors: list[CurtainDoor] = Field(default_factory=list, max_length=50,
                                     exclude_if=lambda v: not v)  # fmt: skip
    # Cells whose panel is not glass: Solid or Empty (CurtainPanel).
    panels: list[CurtainPanel] = Field(default_factory=list, max_length=400,
                                       exclude_if=lambda v: not v)  # fmt: skip
    # Revit's Curtain Grid placed by hand (the type's Layout: None): grid lines at these
    # distances (mm) from the wall's start (u) or base (v), in order; left out, equal bays
    # (rows) no larger than the spacing. A curtain wall's only, not a curtain system's.
    u_lines_mm: list[Annotated[float, Field(gt=0, le=100000)]] | None = Field(
        default=None, max_length=200, exclude_if=lambda v: v is None
    )
    v_lines_mm: list[Annotated[float, Field(gt=0, le=100000)]] | None = Field(
        default=None, max_length=200, exclude_if=lambda v: v is None
    )
    # Revit's type Layout along (u) and up (v): Maximum Spacing (equal bays no larger than the
    # spacing), Fixed Distance (bays of the spacing from the start or base, the remainder at
    # the end or top) or Fixed Number (`u_number`/`v_number` equal bays).
    u_layout: Literal["maximum_spacing", "fixed_distance", "fixed_number"] = Field(
        default="maximum_spacing", exclude_if=lambda v: v == "maximum_spacing"
    )
    v_layout: Literal["maximum_spacing", "fixed_distance", "fixed_number"] = Field(
        default="maximum_spacing", exclude_if=lambda v: v == "maximum_spacing"
    )
    u_number: Annotated[int, Field(ge=1, le=200)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    v_number: Annotated[int, Field(ge=1, le=200)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def one_door_a_bay(self):
        for axis in ("u", "v"):
            layout, number = getattr(self, f"{axis}_layout"), getattr(self, f"{axis}_number")
            if (layout == "fixed_number") != (number is not None):
                raise ValueError(f"A Fixed Number layout gives {axis}_number, and only it does")
            if layout != "maximum_spacing" and getattr(self, f"{axis}_lines_mm") is not None:
                raise ValueError(f"Grid lines placed by hand ({axis}_lines_mm) are a grid's "
                                 "without a layout: leave its layout Maximum Spacing")  # fmt: skip
        for lines in (self.u_lines_mm, self.v_lines_mm):
            if lines and any(b <= a for a, b in zip(lines, lines[1:], strict=False)):
                raise ValueError("A curtain grid's lines run in order, each past the last")
        if len({d.bay for d in self.doors}) != len(self.doors):
            raise ValueError("A curtain wall bay holds one door panel")
        cells = [(p.bay, p.row) for p in self.panels]
        if len(set(cells)) != len(cells):
            raise ValueError("A curtain wall cell has one panel type")
        doors = {d.bay for d in self.doors}
        if any(p.bay in doors for p in self.panels):
            raise ValueError("A door bay's panels are its door's: change the door back first")
        return self


class WallCut(Model):
    """Revit's Wall Opening (Architecture › Opening › Wall): a rectangular hole through the
    wall, `offset_mm` along it from its start (along the arc on a curved wall), `width_mm`
    wide, from `sill_mm` above the wall's base, `height_mm` high. No frame: a hole."""

    offset_mm: Annotated[float, Field(ge=0)]
    width_mm: Annotated[float, Field(gt=0)]
    sill_mm: Annotated[float, Field(ge=0)] = 0.0
    height_mm: Annotated[float, Field(gt=0)]


class StackedPart(Model):
    """One part of Revit's stacked wall (tetragon.stacked_walls): `height_mm` high, the next
    part on top of it, the last left out to take the rest of the wall (Revit's Variable);
    `thickness_mm` thick, its centre line `offset_mm` off the wall's location line, + to the
    wall's left (its interior side), e.g. a brick plinth standing proud of the rendered wall
    above. Its own material, colour and layers; left out, the wall's."""

    height_mm: Positive | None = Field(default=None, exclude_if=lambda v: v is None)
    thickness_mm: Positive
    offset_mm: Coordinate = Field(default=0.0, exclude_if=lambda v: not v)
    material: str = Field(default="", max_length=120, exclude_if=lambda v: not v)
    display_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    layers: list[Layer] = Field(default_factory=list, max_length=20, exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def layered(self):
        if self.layers and abs(sum(x.thickness_mm for x in self.layers) - self.thickness_mm) > 0.01:
            raise ValueError("A stacked part's layers add up to its thickness")
        return self


class WallReveal(Model):
    """Revit's Wall Reveal (Architecture › Wall › Reveal): a groove `depth_mm` deep cut into the
    wall's exterior (local -y) or interior face. Horizontal, it runs the wall's whole length,
    `height_mm` high, its underside `z_mm` above the wall's base; vertical, it runs from `z_mm`
    up to the wall's top, `height_mm` wide (its size across), its left edge `offset_mm` along
    the wall from its start. Its profile across is rectangular, a V or round (a half ellipse)."""

    z_mm: Annotated[float, Field(ge=0)] = 0.0
    height_mm: Annotated[float, Field(gt=0, le=1000)] = 20.0
    depth_mm: Annotated[float, Field(gt=0, le=200)] = 20.0
    side: Literal["exterior", "interior"] = "exterior"
    # Left out at their defaults, so horizontal rectangular reveals read and write as before.
    direction: Literal["horizontal", "vertical"] = Field(
        default="horizontal", exclude_if=lambda v: v == "horizontal"
    )
    offset_mm: Annotated[float, Field(ge=0)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    profile: Literal["rectangular", "v", "round"] = Field(
        default="rectangular", exclude_if=lambda v: v == "rectangular"
    )

    @model_validator(mode="after")
    def placed(self):
        if (self.direction == "vertical") != (self.offset_mm is not None):
            raise ValueError("A vertical reveal stands at its offset along the wall; a "
                             "horizontal one runs the wall's length")  # fmt: skip
        return self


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
    # Floors, roofs or sweeps whose top the wall stands on, as Revit's Attach Base: everything
    # below their top surface is removed, so a wall on a sloped floor or a lower roof follows
    # it. Left out when empty, so older files read and write as before.
    base_by: list[ID] = Field(default_factory=list, max_length=20, exclude_if=lambda v: not v)
    # How each end joins the walls it meets, as Revit's Wall Joins (see tetragon.wall_joins):
    # "auto" mitres a corner of two walls of one role and butts the lesser of two roles
    # against the other; "miter"; "butt" stops this wall at the other's face; "none" is
    # Disallow Join. Left out when auto, so older files read and write as before.
    start_join: WallJoin = Field(default="auto", exclude_if=lambda v: v == "auto")
    end_join: WallJoin = Field(default="auto", exclude_if=lambda v: v == "auto")
    # Revit's curved wall (tetragon.wall_arcs): its location line an arc from start to end,
    # its middle arc_mm off the chord, to the wall's left (+) or right (-). Left out when
    # straight, so older files read and write as before.
    arc_mm: Coordinate = Field(default=0.0, exclude_if=lambda v: not v)
    # Revit's Top Constraint and Top Offset: the wall's top at that level's elevation plus the
    # offset, its height_mm kept to match whenever the project is validated (a level moved,
    # the wall's own level or base changed). None is Unconnected: height_mm as given.
    top_storey: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    top_offset_mm: Coordinate = Field(default=0.0, exclude_if=lambda v: not v)
    # Revit's curtain wall (tetragon.curtain): glass panels between mullions as deep as the
    # wall, in place of its layers. Left out for a basic wall.
    curtain: CurtainGrid | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's Wall Openings: rectangular holes through it (WallCut). Left out when none.
    cuts: list[WallCut] = Field(default_factory=list, max_length=50, exclude_if=lambda v: not v)

    # Revit's horizontal Wall Reveals: grooves along its face (WallReveal). Left out when none.
    reveals: list[WallReveal] = Field(
        default_factory=list, max_length=20, exclude_if=lambda v: not v
    )
    # Revit's Stacked Wall: parts one above another, each its own thickness, offset, material
    # and layers (StackedPart, tetragon.stacked_walls). Left out for a basic wall.
    stack: list[StackedPart] = Field(default_factory=list, max_length=8, exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def geometry(self):
        if math.dist(self.start, self.end) < 1:
            raise ValueError("Wall baseline must be at least 1 mm")
        if self.arc_mm:
            chord = math.dist(self.start, self.end)
            if abs(self.arc_mm) > chord / 2 + 1e-6:
                raise ValueError(
                    "A curved wall's arc is at most a half circle: |arc_mm| <= chord/2"
                )
            radius = (chord * chord / 4 + self.arc_mm**2) / (2 * abs(self.arc_mm))
            if radius <= self.thickness_mm / 2:
                raise ValueError("A curved wall's radius must exceed half its thickness")
        if self.stack:
            if len(self.stack) < 2:
                raise ValueError("A stacked wall has at least two parts")
            if self.curtain is not None or self.arc_mm:
                raise ValueError("A stacked wall is a straight basic wall")
            if self.layers:
                raise ValueError("A stacked wall's parts carry its layers, not the wall")
            heights = [p.height_mm for p in self.stack]
            if any(h is None for h in heights[:-1]):
                raise ValueError("Only a stacked wall's top part takes the rest of its height")
            fixed = sum(h for h in heights if h is not None)
            if heights[-1] is None and fixed >= self.height_mm - 1e-6:
                raise ValueError("A stacked wall's parts below its top fill the whole wall")
            if heights[-1] is not None and abs(fixed - self.height_mm) > 0.01:
                raise ValueError("A stacked wall's parts add up to its height")
        if self.curtain is not None:
            if self.arc_mm:
                raise ValueError("A curtain wall runs straight")
            if self.layers:
                raise ValueError("A curtain wall has panels and mullions, not layers")
            if self.curtain.panel_mm >= self.thickness_mm:
                raise ValueError("A curtain wall's panels are thinner than its mullions' depth")
            if (self.curtain.mullion_profile == "circular"
                    and self.curtain.panel_mm >= self.curtain.mullion_width_mm):  # fmt: skip
                raise ValueError("A curtain wall's panels are thinner than its round mullions")
            from tetragon import curtain

            record = {"start": self.start, "end": self.end, "height_mm": self.height_mm,
                      "curtain": self.curtain.model_dump()}  # fmt: skip
            length = math.dist(self.start, self.end)
            for lines, total, along in ((self.curtain.u_lines_mm, length, "length"),
                                        (self.curtain.v_lines_mm, self.height_mm, "height")):  # fmt: skip
                if lines and lines[-1] >= total:
                    raise ValueError(f"A curtain grid line at {lines[-1]:g} lies past the wall's "
                                     f"{along} ({total:g})")  # fmt: skip
            xs, zs = curtain.u_lines(record), curtain.v_lines(record)
            bays = [
                min(b - a for a, b in zip(xs, xs[1:], strict=False)),
                min(b - a for a, b in zip(zs, zs[1:], strict=False)),
            ]
            if self.curtain.mullion_width_mm * 3 > min(bays) + 1e-6:
                raise ValueError("A curtain wall's mullions take at most a third of a bay")
            if self.curtain.doors:
                count = len(xs) - 1
                if any(d.bay >= count for d in self.curtain.doors):
                    raise ValueError(f"A curtain wall door panel's bay is one of its {count} "
                                     f"bays (0..{count - 1})")  # fmt: skip
                for d in self.curtain.doors:
                    bay = xs[d.bay + 1] - xs[d.bay] - self.curtain.mullion_width_mm
                    if bay / d.leaves < 2 * curtain.DOOR_STILE_MM + 300:
                        raise ValueError("A curtain wall's bay is too narrow for its door "
                                         "leaves")  # fmt: skip
                if self.height_mm < 1800:
                    raise ValueError("A curtain wall with doors stands at least 1800 high")
        if self.layers and abs(sum(x.thickness_mm for x in self.layers) - self.thickness_mm) > 0.01:
            raise ValueError("Wall layer thicknesses must sum to thickness_mm")
        if self.cuts:
            from tetragon.wall_arcs import length

            if self.curtain is not None:
                raise ValueError("A curtain wall takes no wall openings: use a door panel")
            run = length({"start": self.start, "end": self.end, "arc_mm": self.arc_mm})
            for k, cut in enumerate(self.cuts, 1):
                if cut.offset_mm + cut.width_mm > run + 1e-6:
                    raise ValueError(f"Wall opening {k} runs past the wall's end ({run:.0f})")
                if cut.sill_mm + cut.height_mm > self.height_mm + 1e-6:
                    raise ValueError(
                        f"Wall opening {k} reaches above the wall ({self.height_mm:g})"
                    )
        for k, reveal in enumerate(self.reveals, 1):
            if self.curtain is not None or self.arc_mm:
                raise ValueError("Wall reveals run along straight basic walls")
            if reveal.direction == "vertical":
                run = math.dist(self.start, self.end)
                if reveal.offset_mm + reveal.height_mm > run + 1e-6:
                    raise ValueError(f"Wall reveal {k} runs past the wall's end ({run:.0f})")
                if reveal.z_mm >= self.height_mm:
                    raise ValueError(f"Wall reveal {k} starts above the wall ({self.height_mm:g})")
            elif reveal.z_mm + reveal.height_mm > self.height_mm + 1e-6:
                raise ValueError(f"Wall reveal {k} reaches above the wall ({self.height_mm:g})")
            if reveal.depth_mm >= self.thickness_mm / 2:
                raise ValueError(f"Wall reveal {k} cuts half the wall's thickness or more")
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
    # Vectorworks' Wall Closure: "exterior" returns the host wall's outer layer (facing brick)
    # round the opening's jambs, head and sill, closure_mm wide, through the layers between
    # it and the inner leaf, closing the cavity (freecad_native.closure_returns). Left out
    # when "none".
    wall_closure: Literal["none", "exterior"] = Field(
        default="none", exclude_if=lambda v: v == "none"
    )
    closure_mm: Annotated[float, Field(ge=20, le=500)] = Field(
        default=108.0, exclude_if=lambda v: v == 108.0
    )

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


class SlabSlope(Model):
    """Revit's Defines Slope on a floor's boundary line (tetragon.floor_slope): the top
    rises slope_pct per cent across the floor away from boundary edge `edge` (edge i runs
    from outline point i to i + 1), falling where negative."""

    edge: Annotated[int, Field(ge=0)]
    slope_pct: Annotated[float, Field(ge=-25, le=25)]


class SlabDrain(Model):
    """Revit's floor laid to falls (tetragon.floor_falls): its top layer's surface falls from
    the floor's edges to a drain at `point` (plan mm), `depth_mm` lower there."""

    point: Point2
    depth_mm: Annotated[float, Field(ge=5, le=100)] = 20.0


class Slab(ElementBase):
    trim_by: list[ID] = Field(default_factory=list, max_length=100)
    kind: Literal["slab"] = "slab"
    outline: list[Point2] = Field(min_length=3, max_length=500)
    thickness_mm: Positive = 200
    base_mm: Coordinate = 0
    layers: list[Layer] = Field(default_factory=list, max_length=20)
    openings: list[list[Point2]] = Field(default_factory=list, max_length=100)
    # Revit's sloped floor (tetragon.floor_slope); left out when flat.
    slope: SlabSlope | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's floor laid to falls toward a drain (tetragon.floor_falls); left out when flat.
    drain: SlabDrain | None = Field(default=None, exclude_if=lambda v: v is None)
    # Several drains (Revit's several shape editing points); `drain` holds one alone.
    drains: list[SlabDrain] = Field(default_factory=list, max_length=20, exclude_if=lambda v: not v)
    # Revit's Modify Sub Elements: each outline corner's own height above the floor's (mm),
    # the whole floor warped through them at its thickness (a curved ramp:
    # tetragon.floor_falls.warped). Left out when flat.
    vertex_offsets_mm: list[Coordinate] = Field(
        default_factory=list, max_length=500, exclude_if=lambda v: not v
    )

    @model_validator(mode="after")
    def geometry(self):
        validate_polygon(self.outline)
        if self.vertex_offsets_mm:
            if len(self.vertex_offsets_mm) != len(self.outline):
                raise ValueError("A warped floor gives each outline corner its height: as many "
                                 "vertex offsets as corners")  # fmt: skip
            if self.slope is not None or self.drain is not None or self.drains:
                raise ValueError("A floor is warped, sloped or laid to a drain: one of them")
            if not any(self.vertex_offsets_mm):
                raise ValueError("A warped floor's corners don't all stand at 0: leave the "
                                 "offsets out for a flat one")  # fmt: skip
        from tetragon.geometry2d import validate_holes

        validate_holes(self.outline, self.openings)
        if self.slope is not None:
            if self.slope.edge >= len(self.outline):
                raise ValueError(
                    f"A floor of {len(self.outline)} edges has no edge {self.slope.edge}"
                )
            if not self.slope.slope_pct:
                raise ValueError("A sloped floor's slope is not 0: leave slope out for a flat one")
        if self.drain is not None and self.drains:
            raise ValueError("A floor's one drain is its drain, several its drains: not both")
        if len(self.drains) == 1:
            raise ValueError("One drain is the floor's drain; drains are two or more")
        drains = self.drains or ([self.drain] if self.drain is not None else [])
        if drains:
            from tetragon.floor_falls import placed_check

            if self.slope is not None:
                raise ValueError("A floor is sloped or laid to a drain, not both")
            placed_check(self.outline, self.openings, [tuple(d.point) for d in drains])
            top = self.layers[-1].thickness_mm if self.layers else self.thickness_mm
            for drain in drains:
                if drain.depth_mm >= top:
                    raise ValueError(
                        f"A drain's fall ({drain.depth_mm:g}) must stay within the floor's top "
                        f"layer ({top:g} thick)"
                    )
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
    # Revit's Join Geometry: the elements that cut this one where they meet (tetragon
    # .model_joins). Left out when none, so older files read and write as before.
    trim_by: list[ID] = Field(default_factory=list, max_length=100, exclude_if=lambda v: not v)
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
    # Revit's Join Geometry: the elements that cut this one where they meet (tetragon
    # .model_joins). Left out when none, so older files read and write as before.
    trim_by: list[ID] = Field(default_factory=list, max_length=100, exclude_if=lambda v: not v)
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
    # Revit's Multistory Stairs: the stair (or the railing along it) this one repeats on its
    # level; edits to that one carry over to it (tetragon.placing.stacks_following). Left out
    # for a stair of its own.
    stacked_from: ID | None = Field(default=None, exclude_if=lambda v: v is None)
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


# A fixture's types: their standard sizes, least sizes and materials (tetragon.fixture_types).


class Fixture(ElementBase):
    """A kitchen's or bathroom's fixture, as Revit's Casework and Plumbing Fixtures: a box
    `width_mm` along its front by `depth_mm` from its front to its back, centred on `position`
    (plan mm), turned by rotation_deg about it, `height_mm` tall from `base_mm` above the
    level. Turned 0°, its front faces -y and its back, against a wall, +y.

    By `fixture_type`: a "counter" (base units under a worktop overhanging their fronts by
    20 mm, on a recessed plinth), a "tall_unit" (a fridge or oven column), a "sink" (a sink
    unit: a counter with its bowl set in), a "hob" (a ceramic hob lying on a counter's
    worktop), a wall-hung "wc" (its pan and the cistern behind it), a wall-hung "basin", a
    "bath" and a "shower" (a tray with a glass screen along its front). Sizes and material
    left out are the type's (FIXTURE_SIZES, FIXTURE_MATERIALS)."""

    kind: Literal["fixture"] = "fixture"
    fixture_type: Literal["counter", "tall_unit", "sink", "hob", "wc", "basin", "bath", "shower"]
    material: str = "Kitchen units"
    position: Point2
    rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0
    width_mm: Annotated[float, Field(gt=0, le=10_000)] = 600
    depth_mm: Annotated[float, Field(gt=0, le=5000)] = 600
    height_mm: Annotated[float, Field(gt=0, le=5000)] = 900
    base_mm: Coordinate = 0

    @model_validator(mode="before")
    @classmethod
    def type_sizes(cls, data):
        # A fixture's size and material, where not given, are its type's.
        if isinstance(data, dict) and data.get("fixture_type") in FIXTURE_SIZES:
            sizes, _ = FIXTURE_SIZES[data["fixture_type"]]
            data = {**dict(zip(FIXTURE_FIELDS, sizes, strict=True)), **data}
            data.setdefault("material", FIXTURE_MATERIALS[data["fixture_type"]])
        return data

    @model_validator(mode="after")
    def builds(self):
        _, least = FIXTURE_SIZES[self.fixture_type]
        for field, smallest in zip(FIXTURE_FIELDS, least, strict=False):
            if getattr(self, field) < smallest:
                raise ValueError(
                    f"A {self.fixture_type.replace('_', ' ')}'s {field} is at least {smallest}"
                )
        return self


class ModelText(ElementBase):
    """Revit's Model Text (Architecture › Model › Model Text): letters `height_mm` high and
    `depth_mm` deep, built in 3D. Standing ("vertical"), its baseline runs along local x from
    `position` (plan) at `base_mm` above its level, its face toward local -y, its back against
    whatever stands at local +y (a facade's sign or house number); lying ("horizontal"), it
    reads in plan, its top `depth_mm` above `base_mm`. `align` places the text's left end,
    middle or right end at `position`; `rotation_deg` turns it about it."""

    kind: Literal["model_text"] = "model_text"
    material: str = "Painted metal letters"
    text: str = Field(min_length=1, max_length=60)
    position: Point2
    base_mm: Coordinate = 0
    height_mm: Annotated[float, Field(ge=20, le=5000)] = 300
    depth_mm: Annotated[float, Field(gt=0, le=1000)] = 20
    rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0
    orientation: Literal["vertical", "horizontal"] = "vertical"
    align: Literal["left", "center", "right"] = "left"

    @model_validator(mode="after")
    def letters(self):
        if not self.text.strip():
            raise ValueError("Model text needs letters")
        if "\n" in self.text:
            raise ValueError("Model text is one line")
        return self


class FormPlane(Model):
    """A reference plane of a parametric form family, as Revit's Family Editor draws one and
    labels its dimension with a parameter: across `axis` ("x": a line x = value, "y": y = value)
    at `factor` times the family's dimension `of` plus `offset_mm`, about the insertion point
    (no dimension: `offset_mm` alone, a fixed plane). A revolution's planes are in its section:
    across "r" (a radius from its axis) or "z" (a height above its base). No expression is
    evaluated: a plane is only that product and sum."""

    axis: Literal["x", "y", "r", "z"]
    of: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    factor: Annotated[float, Field(ge=-10, le=10)] = 0.0
    offset_mm: Coordinate = 0.0


class FormPlacement(Model):
    """Where a parametric form family's instance stands: its insertion point `at` (plan mm)
    and its turn (degrees, anticlockwise). Its outline is its sketch there."""

    at: Point2
    rotation_deg: Annotated[float, Field(ge=-360, le=360)] = 0.0


SketchRef = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")] | Coordinate


class Form(ElementBase):
    """Revit's Model In-Place (Architecture › Component › Model In-Place): a one-off element
    modelled in the project without a family, as an Extrusion: its plan `outline` (model mm)
    extruded from `base_mm` above its level up `height_mm`. It joins as walls and floors do
    (trim_by: Join Geometry), so it can be cut by, or cut, the elements it meets. A `void` form
    is no element to see: it only cuts the elements that name it in their trim_by (Revit's Cut
    Geometry), so it stays out of drawings, renders and exports (freecad_native.build_document).
    A `mass` form is Revit's In-Place Mass: a shape to model by face (a CurtainSystem on its
    faces), seen in the workbench but, as a void, in no drawing, render or export; it cuts
    nothing."""

    kind: Literal["form"] = "form"
    material: str = "Concrete"
    outline: list[Point2] = Field(min_length=3, max_length=200)
    base_mm: Coordinate = 0
    height_mm: Annotated[float, Field(gt=0, le=100000)] = 1000
    trim_by: list[ID] = Field(default_factory=list, max_length=100, exclude_if=lambda v: not v)
    void: bool = Field(default=False, exclude_if=lambda v: not v)
    mass: bool = Field(default=False, exclude_if=lambda v: not v)
    # Revit's Blend: the outline at base_mm lofted to `top_outline` (as many corners) at the
    # top. Revit's Revolve: `profile` ([radius, height above base_mm] mm) turned a full turn
    # about the vertical axis at `axis` (plan mm); its outline the square round it.
    shape: Literal["extrusion", "blend", "revolution"] = Field(
        default="extrusion", exclude_if=lambda v: v == "extrusion"
    )
    top_outline: list[Point2] | None = Field(default=None, exclude_if=lambda v: v is None)
    profile: list[Point2] | None = Field(default=None, exclude_if=lambda v: v is None)
    axis: Point2 | None = Field(default=None, exclude_if=lambda v: v is None)
    # A parametric form family (Revit's Family Editor: sketch lines locked to reference planes
    # whose dimensions are the family's parameters): its length `dimensions`, its reference
    # `planes`, and its `sketch`, the outline's corners about the insertion point, each
    # coordinate a plane's name (locked to it) or mm (fixed). An instance's `placement` puts the
    # sketch in the project. The outline is derived from these whenever the form is validated,
    # so a changed dimension, on the type or the instance, reshapes it. A revolution's sketch is
    # its profile ([radius, height] refs on "r" and "z" planes), turned about `placement.at`.
    dimensions: dict[ID, Annotated[float, Field(gt=0, le=100000)]] | None = Field(
        default=None, max_length=20, exclude_if=lambda v: v is None
    )
    planes: dict[ID, FormPlane] | None = Field(
        default=None, max_length=40, exclude_if=lambda v: v is None
    )
    sketch: list[tuple[SketchRef, SketchRef]] | None = Field(
        default=None, min_length=3, max_length=200, exclude_if=lambda v: v is None
    )
    # A parametric form's height as one of its dimensions (Revit's Height parameter).
    height_from: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    # A parametric blend's top: its corners as `sketch`'s, at the same planes.
    sketch_top: list[tuple[SketchRef, SketchRef]] | None = Field(
        default=None, min_length=3, max_length=200, exclude_if=lambda v: v is None
    )
    placement: FormPlacement | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def parametric(self):
        """The outline of a parametric form: its sketch's corners at its planes, by its
        dimensions, placed."""
        if self.sketch is None:
            if (self.dimensions is not None or self.planes is not None or self.sketch_top
                    or self.height_from):  # fmt: skip
                raise ValueError("A form's dimensions and planes drive its sketch: give one")
            return self
        revolution = self.shape == "revolution"
        if revolution and self.height_from is not None:
            raise ValueError("A revolution's height is its profile's top: lock that to a z "
                             "plane instead of height_from")  # fmt: skip
        if (self.shape == "blend") != (self.sketch_top is not None):
            raise ValueError("A parametric blend sketches its top too (sketch_top); an "
                             "extrusion has none")  # fmt: skip
        dimensions, planes = self.dimensions or {}, self.planes or {}
        for name, plane in planes.items():
            if (plane.axis in ("r", "z")) != revolution:
                raise ValueError(f"Plane {name} runs across {plane.axis}: a revolution's planes "
                                 "run across r or z, an extrusion's or a blend's across x or y")  # fmt: skip
            if plane.of is not None and plane.of not in dimensions:
                raise ValueError(f"Plane {name} is set by dimension {plane.of}, which the "
                                 f"form has not got (it has {', '.join(dimensions) or 'none'})")  # fmt: skip

        def at(ref, axis):
            if not isinstance(ref, str):
                return float(ref)
            plane = planes.get(ref)
            if plane is None:
                raise ValueError(f"The sketch names plane {ref}, which the form has not got")
            if plane.axis != axis:
                raise ValueError(f"Plane {ref} runs across {plane.axis}: it can't set a corner's "
                                 f"{axis}")  # fmt: skip
            size = dimensions[plane.of] if plane.of is not None else 0.0
            return plane.factor * size + plane.offset_mm

        place = self.placement or FormPlacement(at=(0.0, 0.0))
        c, s = (
            math.cos(math.radians(place.rotation_deg)),
            math.sin(math.radians(place.rotation_deg)),
        )
        ax, ay = place.at

        def placed(sketch):
            local = [(at(x, "x"), at(y, "y")) for x, y in sketch]
            return [
                (round(ax + x * c - y * s, 1) + 0.0, round(ay + x * s + y * c, 1) + 0.0)
                for x, y in local
            ]

        if revolution:
            self.profile = [(round(at(r, "r"), 1) + 0.0, round(at(z, "z"), 1) + 0.0)
                            for r, z in self.sketch]  # fmt: skip
            reach, top = max(r for r, _ in self.profile), max(z for _, z in self.profile)
            if reach <= 0 or top <= 0:
                raise ValueError("A revolution's profile reaches out from its axis and up from "
                                 "its base")  # fmt: skip
            self.axis = (ax, ay)
            self.outline = [(ax - reach, ay - reach), (ax + reach, ay - reach),
                            (ax + reach, ay + reach), (ax - reach, ay + reach)]  # fmt: skip
            self.height_mm = top
            return self
        if self.height_from is not None:
            if self.height_from not in dimensions:
                raise ValueError(f"Its height is dimension {self.height_from}, which the form "
                                 "has not got")  # fmt: skip
            self.height_mm = dimensions[self.height_from]
        self.outline = placed(self.sketch)
        if self.sketch_top is not None:
            self.top_outline = placed(self.sketch_top)
        return self

    @model_validator(mode="after")
    def geometry(self):
        validate_polygon(self.outline)
        if self.void and self.mass:
            raise ValueError("A form is a void or a mass, not both")
        if (self.shape == "blend") != (self.top_outline is not None):
            raise ValueError("A blend has its top_outline; no other form does")
        if self.top_outline is not None:
            validate_polygon(self.top_outline)
            if len(self.top_outline) != len(self.outline):
                raise ValueError("A blend's top outline has as many corners as its base")
        if (self.shape == "revolution") != (self.profile is not None and self.axis is not None):
            raise ValueError("A revolution has its profile and axis; no other form does")
        if self.profile is not None:
            if len(self.profile) < 3 or any(r < 0 for r, _ in self.profile):
                raise ValueError("A revolution's profile is 3 or more points at radius 0 or more")
            validate_polygon(self.profile)
        return self


class SystemPanel(Model):
    """A curtain system's panel type for a whole cell of one of its faces
    (tetragon.curtain_system): bay `bay` (0 at the face's low u) in row `row` (0 at its low v;
    every row of the bay when left out) is Solid (an opaque panel, the glass's thickness) or
    Empty (none; its mullions stay). Cells a face's edge trims stay glass."""

    face: Annotated[str, Field(pattern=r"^(top|side:\d{1,3}|round:\d{1,3})$")]
    bay: Annotated[int, Field(ge=0, le=200)]
    row: Annotated[int, Field(ge=0, le=200)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    panel: Literal["solid", "empty"]


class SystemDoor(Model):
    """A curtain system's door panel (tetragon.curtain_system), as a curtain wall's
    (CurtainDoor): bay `bay` of an upright side face opens as a glazed door from the face's
    foot to its first grid line at door height (its top, if none is)."""

    face: Annotated[str, Field(pattern=r"^(side|round):\d{1,3}$")]
    bay: Annotated[int, Field(ge=0, le=200)]
    leaves: Literal[1, 2] = 1
    hinge: Literal["left", "right"] = "left"
    swing: Literal["in", "out"] = "out"


class CurtainSystem(ElementBase):
    """Revit's Curtain System by Face (Massing & Site › Model by Face › Curtain System): a
    curtain grid laid on `faces` of the in-place form `host` (tetragon.curtain_system): "side:N"
    the face over its outline's edge N, "top" its top. Its grid's bays and rows, no larger than
    the spacings, have mullions on every grid line and round each face's edges, `depth_mm`
    deep, and glass panels between, all centred on the face. It follows its form: a form
    changed, moved or reshaped carries its curtain system with it. Host it on a mass form
    (models.Form.mass) to see only the glass."""

    kind: Literal["curtain_system"] = "curtain_system"
    material: str = "Glass"
    host: ID
    faces: list[Annotated[str, Field(pattern=r"^(top|side:\d{1,3}|round:\d{1,3})$")]] = Field(
        min_length=1, max_length=200
    )
    grid: CurtainGrid = Field(default_factory=CurtainGrid)
    depth_mm: Annotated[float, Field(ge=20, le=500)] = 150.0
    # Its cells whose panel is not glass (SystemPanel).
    panels: list[SystemPanel] = Field(default_factory=list, max_length=400,
                                      exclude_if=lambda v: not v)  # fmt: skip
    # Its door panels (SystemDoor).
    doors: list[SystemDoor] = Field(default_factory=list, max_length=50,
                                    exclude_if=lambda v: not v)  # fmt: skip

    @model_validator(mode="after")
    def its_grid(self):
        if (self.grid.u_lines_mm is not None or self.grid.v_lines_mm is not None
                or self.grid.u_layout != "maximum_spacing"
                or self.grid.v_layout != "maximum_spacing"):  # fmt: skip
            raise ValueError("A curtain system's grid is spaced on each face: grid lines placed "
                             "by hand (u_lines_mm, v_lines_mm) and other layouts are a "
                             "curtain wall's")  # fmt: skip
        if len(set(self.faces)) != len(self.faces):
            raise ValueError("A curtain system lies on a face once")
        cells = [(p.face, p.bay, p.row) for p in self.panels]
        if len(set(cells)) != len(cells):
            raise ValueError("A curtain system's cell has one panel type")
        if any(p.face not in self.faces for p in self.panels):
            raise ValueError("A curtain system's panels lie on its own faces")
        bays = [(d.face, d.bay) for d in self.doors]
        if len(set(bays)) != len(bays):
            raise ValueError("A curtain system's bay holds one door panel")
        if any(d.face not in self.faces for d in self.doors):
            raise ValueError("A curtain system's doors lie on its own faces")
        if any((p.face, p.bay) in set(bays) for p in self.panels):
            raise ValueError("A door bay's panels are its door's: change the door back first")
        if self.grid.doors or self.grid.panels:
            raise ValueError("A curtain system's grid is glass: door and Solid/Empty panels are "
                             "a curtain wall's")  # fmt: skip
        return self


class Toposurface(ElementBase):
    """Revit's Toposurface (Massing & Site › Toposurface): the site's ground from surveyed
    `points` (x, y, z in model mm, z above its level), triangulated into a surface
    (tetragon.topography), standing `depth_mm` deep below its lowest point. Site plans draw
    its contours every `contour_interval_mm`."""

    kind: Literal["toposurface"] = "toposurface"
    material: str = "Grass topography"
    points: list[Point3] = Field(min_length=3, max_length=2000)
    depth_mm: Annotated[float, Field(gt=0, le=50_000)] = 500
    contour_interval_mm: Annotated[float, Field(ge=50, le=10_000)] = 500

    @model_validator(mode="after")
    def surface(self):
        from tetragon.topography import triangles

        triangles(self.points)
        return self


class Paint(ElementBase):
    """Revit's Paint and Split Face (Modify › Geometry › Paint, Split Face): a material on one
    face of its host wall (its exterior, local -y, or interior), over the whole face or, split,
    over `region_mm` (along the wall from its start, low and high; up from its base, low and
    high), built as a 2 mm layer on the face that follows its openings and joins
    (freecad_native.paint_shape), so renders, elevations and the IFC show it."""

    kind: Literal["paint"] = "paint"
    material: str = "Painted render"
    host: ID
    # A wall's exterior (local -y) or interior face; a floor's or roof's top or bottom, a
    # ceiling's bottom (its soffit).
    face: Literal["exterior", "interior", "top", "bottom"] = "exterior"
    region_mm: tuple[Coordinate, Coordinate, Coordinate, Coordinate] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # A floor's, roof's or ceiling's Split Face: the part's outline sketched in plan (model mm,
    # absolute), painted where it lies over the face (on a roof, up its slopes).
    outline_mm: list[Point2] | None = Field(
        default=None, min_length=3, max_length=100, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def region(self):
        if self.region_mm is not None:
            a0, z0, a1, z1 = self.region_mm
            if a1 - a0 < 10 or z1 - z0 < 10:
                raise ValueError("A split face region is at least 10 mm each way, its lows first")
        if self.outline_mm is not None:
            if self.region_mm is not None:
                raise ValueError("A split face has a region (a wall's) or an outline, not both")
            xs, ys = [p[0] for p in self.outline_mm], [p[1] for p in self.outline_mm]
            ring = self.outline_mm
            twice = sum(x0 * y1 - x1 * y0
                        for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]], strict=True))  # fmt: skip
            if max(xs) - min(xs) < 10 or max(ys) - min(ys) < 10 or abs(twice) < 200:
                raise ValueError("A split face outline is at least 10 mm each way, not a line")
        return self


class RoofOpening(Model):
    """Revit's opening in a roof (Architecture › Opening › Vertical, By Face): a plan outline
    (model mm) cut through the roof straight down ("vertical": a chimney or shaft's hole), or
    square to the slope it lies on ("face": a skylight's)."""

    outline: list[Point2] = Field(min_length=3, max_length=100)
    cut: Literal["vertical", "face"] = "vertical"

    @model_validator(mode="after")
    def boundary(self):
        validate_polygon(self.outline)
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
    # An outline roof whose edges slope differently: each edge's pitch for its first slope (the
    # profile's first, or pitch_deg without one), None for the roof's own. The skeleton weighs
    # each edge so every slope reaches a height at the same sweep, and a profile's knees (a flat
    # top) hold for all of them. Left out when empty.
    edge_pitches_deg: list[Annotated[float, Field(gt=0, lt=80)] | None] = Field(
        default_factory=list, max_length=200, exclude_if=lambda v: not v
    )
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
    # Revit's roof openings, vertical or by face (RoofOpening). Left out when none.
    openings: list[RoofOpening] = Field(
        default_factory=list, max_length=50, exclude_if=lambda v: not v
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
            if self.outline or self.gable_edges or self.profile or self.edge_pitches_deg:
                raise ValueError("outline, gable_edges, profile and edge_pitches_deg belong to "
                                 "roof_type outline")  # fmt: skip
            return self
        if self.edge_pitches_deg and len(self.edge_pitches_deg) != len(self.outline):
            raise ValueError("edge_pitches_deg gives one pitch (or null) per outline edge")
        if self.edge_pitches_deg and not (self.pitch_deg or self.profile):
            raise ValueError("A roof with its own edge pitches needs a pitch or a profile")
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
    # Revit's Swept Blend: the profile at the path's end, as many corners as `profile`, the
    # sweep blending from one to the other along a single straight segment. Left out of other
    # sweeps, so older files read, write and build as before.
    profile_end: list[Point2] | None = Field(
        default=None, min_length=3, max_length=500, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def geometry(self):
        validate_polygon(self.profile)
        if self.profile_end is not None:
            validate_polygon(self.profile_end)
            if self.kind != "sweep":
                raise ValueError("A swept blend is a sweep, not a cornice or a gutter")
            if len(self.path) != 2:
                raise ValueError("A swept blend runs along one straight segment")
            if len(self.profile_end) != len(self.profile):
                raise ValueError("A swept blend's end profile has as many corners as its start")
            if self.profile_voids or self.gutter_outlets:
                raise ValueError("A swept blend has no voids or outlets")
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
    # A side of the rectangle, or an outline balcony's edge by its index (Balcony.outline).
    edge: Literal["left", "front", "right"] | Annotated[int, Field(ge=0, le=39)] = "front"
    offset_mm: Annotated[float, Field(ge=0)]
    width_mm: Positive


class Balcony(ElementBase):
    """Local X runs along the facade, +Y projects outwards; origin is the rear-left deck corner."""

    kind: Literal["balcony"] = "balcony"
    # Revit's Join Geometry: the elements that cut this one where they meet (tetragon
    # .model_joins). Left out when none, so older files read and write as before.
    trim_by: list[ID] = Field(default_factory=list, max_length=100, exclude_if=lambda v: not v)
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
    # A concrete balcony's slab colour in renders (its railing takes display_color), e.g. a
    # darker grey precast concrete slab. Left out: the render's concrete. Concrete balconies only.
    slab_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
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
    # The Frederiksberg railing as it is built on Copenhagen streets: a second flat, of the top
    # rail's size, this far under it (its top to the top rail's underside), and posts only at
    # each run's ends and corners, the balusters running between. Left out at their defaults,
    # so other railings read and write as before.
    upper_flat_mm: Annotated[float, Field(ge=0, le=400)] = Field(
        default=0.0, exclude_if=lambda v: not v
    )
    corner_posts_only: bool = Field(default=False, exclude_if=lambda v: not v)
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
    # Any shape, as Revit sketches a floor and runs a railing along a path: `outline` (mm from
    # origin, turned by rotation_deg, drawn either way round) takes the place of the
    # width × projection rectangle and its splays, and `wall_edges` (indices: edge i runs from
    # point i to i + 1) stand against walls. The frame runs round the whole outline, mitred at
    # every corner, a wall edge's member as the rear one (with the UPE detail the fitted board
    # covers every wall edge). The railing runs 20 mm inside every other edge and ends 20 mm in
    # front of the walls; a railing opening names its edge by index, its offset from the
    # edge's first point. The boards run along the walls: where the walls turn round a corner
    # of the building, the deck splits on the corner's mitre into zones whose boards meet
    # there, over a frame member (render_mesh.board_zones). width_mm and projection_mm become
    # the outline's extents along local x and y. Left out, the balcony is the rectangle as
    # before. placing.balcony_on_path draws one along wall faces: bent round a bay, say.
    outline: list[Point2] = Field(default_factory=list, max_length=40, exclude_if=lambda v: not v)
    wall_edges: list[Annotated[int, Field(ge=0, le=39)]] = Field(
        default_factory=list, max_length=40, exclude_if=lambda v: not v
    )

    def _shaped(self):
        """Check an outline balcony and set its extents (see `outline`)."""
        from tetragon.geometry2d import validate_polygon
        from tetragon.render_mesh import (
            balcony_outline,
            board_zones,
            offset_corners,
            railing_segments,
        )

        if len(self.outline) < 3:
            raise ValueError("An outline balcony needs an outline of at least three points")
        validate_polygon(self.outline)
        count = len(self.outline)
        walls = self.wall_edges
        if not walls or len(set(walls)) != len(walls) or max(walls) >= count:
            raise ValueError("wall_edges name at least one of the outline's edges, each once")
        if len(walls) == count:
            raise ValueError("An outline balcony needs an edge clear of walls for its railing")
        squared = ("left_splay_mm", "right_splay_mm", "left_splay_depth_mm",
                   "right_splay_depth_mm", "left_splay_start_mm", "right_splay_start_mm",
                   "left_railing_reach_mm", "right_railing_reach_mm")  # fmt: skip
        if any(getattr(self, k) for k in squared) or not (self.left_railing and self.right_railing):
            raise ValueError(
                "An outline balcony takes its shape and walls from outline and wall_edges, "
                "not from splays, railing reach or side railings"
            )
        if self.mounting not in ("none", "cantilever") or self.screen_side != "none":
            raise ValueError(
                "Tension rods, brackets and privacy screens fit a rectangular balcony only"
            )
        if any(isinstance(o.edge, str) or o.edge >= count or o.edge in walls
               for o in self.railing_openings):  # fmt: skip
            raise ValueError("An outline balcony's railing openings name a railed edge by index")
        xs, ys = [x for x, _ in self.outline], [y for _, y in self.outline]
        width, projection = max(xs) - min(xs), max(ys) - min(ys)
        if not (600 <= width <= 10000 and 400 <= projection <= 4000):
            raise ValueError(
                "An outline balcony spans 600 to 10000 mm along local x and 400 to 4000 mm across"
            )
        self.width_mm, self.projection_mm = round(width, 3), round(projection, 3)
        dump = self.model_dump()
        points, _ = balcony_outline(dump)
        for distance, problem in (
            (self.frame_width_mm, "Balcony frame leaves no deck"),
            (20, "An outline balcony's edges are too short for its railing to follow"),
        ):
            inner = offset_corners(points, distance)
            for a, b, c, d in zip(points, points[1:] + points[:1], inner, inner[1:] + inner[:1],
                                  strict=True):  # fmt: skip
                if (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) <= 0:
                    raise ValueError(problem)
        board_zones(dump)
        railing_segments(dump)

    @model_validator(mode="after")
    def fit(self):
        if 2 * self.steel_mm >= min(self.frame_width_mm, self.frame_height_mm):
            raise ValueError("Balcony steel thickness leaves no channel opening")
        if self.deck_mm + 2 * self.steel_mm >= self.frame_height_mm:
            raise ValueError("Balcony deck must fit in the frame")
        if self.outline or self.wall_edges:
            self._shaped()
        elif any(isinstance(o.edge, int) for o in self.railing_openings):
            raise ValueError("Only an outline balcony names a railing opening's edge by index")
        elif 2 * self.frame_width_mm >= min(self.width_mm, self.projection_mm):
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
        elif self.slab_color:
            raise ValueError("slab_color applies to a concrete balcony's slab")
        if self.baluster_profile == "square" and self.railing_style != "frederiksberg":
            raise ValueError("Square balusters apply to the Frederiksberg railing")
        if self.upper_flat_mm and self.railing_style != "frederiksberg":
            raise ValueError(
                "A second flat under the top rail applies to the Frederiksberg railing"
            )
        if self.corner_posts_only and self.continuous_railing:
            raise ValueError("A continuous railing has no posts to keep at its corners")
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
        for edge in () if self.outline else ("left", "front", "right"):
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


class SpiralRun(Model):
    """Revit's spiral run (tetragon.stair_details.spiral_geometry): its treads wind round its
    run's origin, the stair's width in from radius_mm, anticlockwise climbing unless
    clockwise. Its first riser lies along rotation_deg from the centre; its going is measured
    on the walk line, halfway across the treads."""

    radius_mm: Annotated[float, Field(ge=600, le=3000)]
    clockwise: bool = False


class SketchRun(Model):
    """Revit's stair run by sketch (tetragon.stair_details.sketch_treads): its riser lines in
    climbing order, each from its left end to its right (plan mm), its boundaries joining their
    ends. A tread lies between each two lines; the last line is where it arrives. Tapered,
    curved and irregular flights are sketched so."""

    risers: list[tuple[Point2, Point2]] = Field(min_length=2, max_length=31)

    @model_validator(mode="after")
    def treads(self):
        for k, (a, b) in enumerate(self.risers):
            if math.dist(a, b) < 300:
                raise ValueError(f"A sketched stair's riser line {k + 1} is 300 mm or longer")
        for k in range(len(self.risers) - 1):
            (a0, b0), (a1, b1) = self.risers[k], self.risers[k + 1]
            try:
                validate_polygon([a0, b0, b1, a1])
            except ValueError:
                raise ValueError(f"A sketched stair's riser lines {k + 1} and {k + 2} cross: draw "
                                 "each from its left end to its right, in climbing order") from None  # fmt: skip
        return self


class StairRun(Model):
    """One straight run: its origin the left corner of its first riser, climbing its local +y
    (rotation_deg turns local +x from the plan's +x), from base_mm above its storey. A spiral
    run (`spiral`) winds round its origin instead."""

    origin: Point2
    rotation_deg: float = 0
    risers: Annotated[int, Field(ge=2, le=40)]
    base_mm: Coordinate = 0
    spiral: SpiralRun | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's stair by sketch (tetragon.stair_details.sketch_treads); its risers its lines.
    sketch: SketchRun | None = Field(default=None, exclude_if=lambda v: v is None)


class StairLanding(Model):
    """A landing between two runs, its top at the lower run's top. With `winders` it is
    Revit's winder turn instead (tetragon.stair_details.winder_treads): that many tapered
    treads fanned from the turn's inner corner, the next run starting that many risers
    higher. Winders turn a quarter (the runs meet it on two sides that share that corner) or,
    on a U stair's half landing (both runs meeting one side), half, fanned from each run's
    inner corner."""

    outline: list[Point2] = Field(min_length=3, max_length=20)
    top_mm: Coordinate
    winders: int = Field(default=0, ge=0, le=6, exclude_if=lambda v: not v)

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
    # Revit's Join Geometry: the elements that cut this one where they meet (tetragon
    # .model_joins). Left out when none, so older files read and write as before.
    trim_by: list[ID] = Field(default_factory=list, max_length=100, exclude_if=lambda v: not v)
    # Revit's Multistory Stairs: the stair (or the railing along it) this one repeats on its
    # level; edits to that one carry over to it (tetragon.placing.stacks_following). Left out
    # for a stair of its own.
    stacked_from: ID | None = Field(default=None, exclude_if=lambda v: v is None)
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
        sketched = [run for run in self.runs if run.sketch is not None]
        if sketched:
            # Revit's stair by sketch: each run its riser lines, landings between them.
            if len(sketched) != len(self.runs) or any(r.spiral is not None for r in sketched):
                raise ValueError("A sketched stair's runs are all sketched")
            if any(landing.winders for landing in self.landings):
                raise ValueError("A sketched stair's landings are flat: sketch winders as "
                                 "riser lines instead")  # fmt: skip
            for number, run in enumerate(sketched, 1):
                if run.risers != len(run.sketch.risers):
                    raise ValueError(f"Sketched run {number} rises once at each of its riser "
                                     "lines")  # fmt: skip
        spirals = [run for run in self.runs if run.spiral is not None]
        if spirals:
            if len(self.runs) != 1:
                raise ValueError("A spiral stair is one spiral run")
            radius = spirals[0].spiral.radius_mm
            if radius - self.width_mm < 60:
                raise ValueError("A spiral stair's treads leave a centre post of 60 mm or more")
            step = math.degrees(self.going_mm / (radius - self.width_mm / 2))
            if step > 45:
                raise ValueError("A spiral stair's treads turn at most 45° each: widen its radius")
        elif any(run.risers > 30 and run.sketch is None for run in self.runs):
            raise ValueError("A straight run has at most 30 risers")
        top = self.runs[0].base_mm
        for number, run in enumerate(self.runs):
            if abs(run.base_mm - top) > 1:
                raise ValueError(f"Stair run {number + 1} must start where the one before ends")
            top = run.base_mm + run.risers * self.riser_mm
            if number < len(self.landings):
                landing = self.landings[number]
                if abs(landing.top_mm - top) > 1:
                    raise ValueError(f"Stair landing {number + 1} must be at the top of its run")
                if landing.winders == 1:
                    raise ValueError("A winder turn has 2 winders or more")
                top += landing.winders * self.riser_mm  # its winders climb on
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
    | Ceiling
    | Fixture
    | ModelText
    | Form
    | CurtainSystem
    | Toposurface
    | Paint,
    Field(discriminator="kind"),
]


class Room(Model):
    id: ID
    name: str = Field(min_length=1, max_length=80)
    storey: ID
    # Revit's room Number, shown with the name in a plan's room tag and the Room Schedule. Left
    # out when blank, so older files read and write as before.
    number: str = Field(default="", max_length=20, exclude_if=lambda v: not v)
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


BuiltInDetailComponent = Literal[
    "timber_section", "steel_i_section", "steel_angle", "steel_hollow_section", "brick",
    "concrete_block", "batt_insulation", "gutter_half_round",
]  # fmt: skip
# A detail component: one from the library (tetragon.detail_components.COMPONENTS), or one of
# the project's own detail families (Project.detail_families) by its id.
DetailComponentName = (
    BuiltInDetailComponent | Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
)


class DetailHatch(Model):
    """A detail family's hatched area: a polygon filled with one of tetragon.detailing's
    patterns."""

    points: list[Point2] = Field(min_length=3, max_length=200)
    pattern: FillPattern = "diagonal_crosshatch"


class DetailFamily(Model):
    """Revit's Detail Item family made by the user (tetragon.detail_components): a 2D symbol of
    lines, solid fills and hatches drawn in its own frame (x along, y across, model mm) about
    its insertion point, at its size. Instances (detail components and repeating details naming
    its id) draw it stretched to their own size."""

    id: ID
    name: str = Field(min_length=1, max_length=80)
    size_mm: tuple[Annotated[float, Field(gt=0, le=10000)], Annotated[float, Field(gt=0, le=10000)]]
    insertion: Literal["centre", "base"] = "centre"
    lines: list[list[Point2]] = Field(default_factory=list, max_length=500)
    solids: list[list[Point2]] = Field(default_factory=list, max_length=200)
    hatches: list[DetailHatch] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def drawn(self):
        if not (self.lines or self.solids or self.hatches):
            raise ValueError(f"Detail family {self.id} draws nothing")
        if any(len(line) < 2 for line in self.lines) or any(len(p) < 3 for p in self.solids):
            raise ValueError(f"Detail family {self.id}: a line has two points, a fill three")
        return self


class LegendEntry(Model):
    """One row of Revit's Legend (tetragon.legends): a swatch, as the view draws it (a fill
    pattern in a colour, a line style or a detail component), and what it means."""

    symbol: Literal["fill", "line", "component", "keynote"]
    label: str = Field(min_length=1, max_length=80)
    fill_pattern: FillPattern = "solid"
    fill_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = "#000000"
    line_style: LineStyle = "thin"
    component: DetailComponentName | None = Field(default=None, exclude_if=lambda v: v is None)
    # A keynote legend's row: the key, boxed as its keynotes print, beside its text.
    key: KeynoteKey | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def swatch(self):
        if (self.symbol == "component") != (self.component is not None):
            raise ValueError("A component row names its component; no other row does")
        if (self.symbol == "keynote") != (self.key is not None):
            raise ValueError("A keynote row names its key; no other row does")
        if self.symbol == "line" and self.line_style == "invisible":
            raise ValueError("A line row shows a visible line style")
        if not self.label.strip():
            raise ValueError("A legend row says what its swatch means")
        return self


class DimensionReference(Model):
    """What a dimension point measures to (Revit's dimension references): an element and an
    anchor on it. Walls: start, end, centre, exterior_face, interior_face; windows and doors:
    left, right, centre along their host; columns and fixtures: centre."""

    element_id: ID
    anchor: Literal["start", "end", "centre", "exterior_face", "interior_face", "left", "right"]


class DrawingAnnotation(Model):
    id: ID
    kind: Literal[
        "note", "street", "address", "party_line", "dimension", "level", "section_marker",
        "filled_region", "masking_region", "detail_line", "revision_cloud", "angular_dimension",
        "tag", "detail_component", "repeating_detail", "legend", "matchline", "keynote",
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
    # Revit's associative dimension: one reference per point (None for a free point), so the
    # drawn dimension follows the elements it measures (tetragon.dimension_refs). Left out
    # when empty, so older files read and write unchanged.
    references: list[DimensionReference | None] = Field(
        default_factory=list, max_length=100, exclude_if=lambda v: not v
    )
    # Revit's tag: hosted on an element, it shows that element's mark, name or size as it is
    # now and stands at its anchor (an opening's middle, a wall's middle, a column's or
    # fixture's centre) plus offset_mm; its point is where it stood when placed, used only if
    # the element can't be found. Tags only; left out otherwise.
    element_id: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    tag_label: Literal["mark", "name", "width_height"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Revit's Detail Component and Repeating Detail (tetragon.detail_components): its symbol
    # from the library, its size (along, across; model mm, its type's when unset) and, for a
    # repeating detail, the spacing of its symbols along its line. Left out otherwise.
    component: DetailComponentName | None = Field(default=None, exclude_if=lambda v: v is None)
    size_mm: (
        tuple[Annotated[float, Field(gt=0, le=10000)], Annotated[float, Field(gt=0, le=10000)]]
        | None
    ) = Field(default=None, exclude_if=lambda v: v is None)
    spacing_mm: Annotated[float, Field(gt=0, le=10000)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Revit's Matchline: the two dependent views (Drawing.dependent_of) it divides, the one on
    # its left (looking from its first point to its second) first; each side's sheet prints
    # "SEE" the other (tetragon.matchlines). Left out otherwise.
    matched_views: list[ID] = Field(default_factory=list, max_length=2, exclude_if=lambda v: not v)
    # Revit's Legend: its rows, under its title (text) from its point, its top left corner, at
    # its size on paper (tetragon.legends). Left out otherwise.
    entries: list[LegendEntry] = Field(
        default_factory=list, max_length=40, exclude_if=lambda v: not v
    )
    # Revit's Keynote (Annotate › Tag › Keynote): an Element keynote names its element
    # (element_id) and shows the element's keynote, a User keynote its own key; either shows
    # the key, boxed, or its text from the keynote table, with a leader to what it notes
    # (tetragon.keynotes). A Keynote Legend is a legend keying the view's keynotes, its rows
    # drawn from them as they are. Left out otherwise.
    keynote_key: KeynoteKey | None = Field(default=None, exclude_if=lambda v: v is None)
    keynote_display: Literal["key", "text"] = Field(default="key", exclude_if=lambda v: v == "key")
    keynote_legend: bool = Field(default=False, exclude_if=lambda v: not v)
    # Revit's Detail Group: the group instance this detailing is a member of
    # (tetragon.detail_groups). Left out when it is in none.
    group: GroupMembership | None = Field(default=None, exclude_if=lambda v: v is None)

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
            if length < 1:
                raise ValueError("A dimension's ends must be apart")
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
        # A tag's or keynote's element; an Entire Walls dimension string's wall
        # (placing.wall_dimension_string), whose plan chain it replaces.
        hosted = self.kind in ("tag", "keynote", "dimension")
        if (self.kind == "tag" and self.element_id is None) or (
            self.element_id is not None and not hosted
        ) or (self.tag_label is not None and self.kind != "tag"):  # fmt: skip
            raise ValueError("A tag names its element; nothing else does but a keynote and an "
                             "Entire Walls dimension")  # fmt: skip
        if self.kind == "keynote":
            if (self.element_id is None) == (self.keynote_key is None):
                raise ValueError("A keynote names its element (an Element keynote) or its key "
                                 "(a User keynote), one of them")  # fmt: skip
            if self.space != "model" or len(self.points) > 2:
                raise ValueError("A keynote stands at a model point, with its leader's end")
        elif self.keynote_key is not None or self.keynote_display != "key":
            raise ValueError("Keynote keys and displays are keynotes' alone")
        if self.keynote_legend and self.kind != "legend":
            raise ValueError("Only a legend keys keynotes")
        if self.kind == "tag" and self.space != "model":
            raise ValueError("A tag stands in model space, at its element")
        if self.references and (
            self.kind != "dimension" or len(self.references) != len(self.points)
        ):
            raise ValueError("A dimension's references are one per point, on dimensions only")
        detail = self.kind in ("detail_component", "repeating_detail")
        if detail != (self.component is not None) or (self.size_mm is not None and not detail):
            raise ValueError("A detail component or repeating detail names its component; "
                             "nothing else does")  # fmt: skip
        if self.spacing_mm is not None and self.kind != "repeating_detail":
            raise ValueError("Only a repeating detail has a spacing")
        if self.kind == "detail_component" and (self.space != "model" or len(self.points) != 1):
            raise ValueError("A detail component stands at one model point")
        if self.kind == "repeating_detail" and (
            self.space != "model" or len(self.points) != 2
            or math.dist(self.points[0], self.points[1]) < 1
        ):  # fmt: skip
            raise ValueError("A repeating detail runs between two different model points")
        if (self.kind == "matchline") != bool(self.matched_views):
            raise ValueError("A matchline names the two views it divides; nothing else does")
        if self.kind == "matchline" and (
            len(self.matched_views) != 2 or self.space != "model" or len(self.points) != 2
            or math.dist(self.points[0], self.points[1]) < 1
        ):  # fmt: skip
            raise ValueError("A matchline runs between two different model points and divides "
                             "two views")  # fmt: skip
        if self.kind != "legend" and self.entries:
            raise ValueError("A legend has its rows; nothing else does")
        if self.kind == "legend" and bool(self.entries) == self.keynote_legend:
            raise ValueError("A legend has its rows, or keys its view's keynotes (no rows)")
        if self.kind == "legend" and (self.space != "model" or len(self.points) != 1):
            raise ValueError("A legend stands at one model point, its top left corner")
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
    # An elevation draws the building's outline (0.35 mm) and a ground line (0.5 mm) over its
    # coloured faces, as Revit's and ISO 128's profile lines; off, every edge has one weight.
    profile_lines: bool = Field(default=False, exclude_if=lambda v: not v)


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
    # The title block's Checked field (ISO 7200's approval); left out of files where empty.
    checked_by: str = Field(default="", max_length=60, exclude_if=lambda v: not v)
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
    # Revit's Scope Box: the box (Project.scope_boxes) the view is cropped to; its crop region
    # follows the box (tetragon.scope_boxes). Left out when none.
    scope_box: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's Dependent View: the view this one depends on, whose graphics and annotations it
    # shows; it keeps its own name, sheet and crop (tetragon.scope_boxes.dependents_following).
    # Left out for a view of its own.
    dependent_of: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's Visibility/Graphics, saved with the view (tetragon.view_graphics): categories
    # (tetragon.live.CATEGORIES) it hides or draws halftone, and elements hidden in it (Hide
    # in View). A view template (Project.view_templates) replaces the view's categories with
    # its own while assigned. All left out when unused.
    hidden_categories: list[str] = Field(
        default_factory=list, max_length=50, exclude_if=lambda v: not v
    )
    halftone_categories: list[str] = Field(
        default_factory=list, max_length=50, exclude_if=lambda v: not v
    )
    hidden_elements: list[ID] = Field(
        default_factory=list, max_length=10000, exclude_if=lambda v: not v
    )
    view_template: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's view filters in Visibility/Graphics › Filters (tetragon.view_graphics): each
    # filter's matches hidden or halftone in this view. Left out when none.
    filters: list[ViewFilterUse] = Field(
        default_factory=list, max_length=30, exclude_if=lambda v: not v
    )
    # Revit's View Range for a plan (tetragon.view_tools.view_spec, architectural_drawings):
    # view_depth_mm is how far below the plan's level it sees (Revit's View Depth offset,
    # 0 or less; None at the level); underlay is a level drawn halftone under it (Revit's
    # Underlay), a level below the plan's. Left out when unset.
    view_depth_mm: Annotated[float, Field(le=0, ge=-20000)] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    underlay: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    # Revit's section or elevation at an angle (tetragon.oblique): the axis view of the model
    # turned by -angle_deg about the origin, so it looks along its axis turned by angle_deg;
    # position_mm and the crop region are measured in that turned frame. 0 left out.
    angle_deg: Annotated[float, Field(gt=-45, le=45)] = Field(
        default=0.0, exclude_if=lambda v: not v
    )
    # A plan drawn turned on its sheet (Revit's rotated crop region): its sheet shows the
    # model turned by -rotation_deg about the origin, so a street along the model's y axis can
    # run along the sheet's bottom (rotation_deg 90 or -90); its crop region is measured in
    # that turned frame. The workbench's view turns its camera the same way (view_tools
    # .view_spec), showing it uncropped. 0 left out.
    rotation_deg: Annotated[float, Field(gt=-180, le=180)] = Field(
        default=0.0, exclude_if=lambda v: not v
    )

    @model_validator(mode="after")
    def graphics(self):
        from tetragon.view_graphics import check_categories

        check_categories(self.hidden_categories, self.halftone_categories)
        if (self.view_depth_mm is not None or self.underlay) and self.kind != "plan":
            raise ValueError("View depth and underlay are a plan's")
        if self.angle_deg and (self.kind not in ("section", "elevation") or self.axis == "z"):
            raise ValueError("Only sections and elevations along x or y take an angle")
        if self.rotation_deg and self.kind not in ("plan", "site"):
            raise ValueError("Only plans turn on their sheet (rotation_deg)")
        return self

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
        if self.scope_box and not (self.crop_view and self.crop_region_mm is not None):
            raise ValueError("A view on a scope box is cropped to it: Crop View and a crop region")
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

        to2d = view_frame({"axis": self.axis, "direction": self.direction,
                           "angle_deg": self.angle_deg})[0]  # fmt: skip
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


class SheetSchedule(Model):
    """A schedule on a sheet, as Revit drags one onto a sheet (tetragon.sheet_composition): its
    table (tetragon.schedules), or for doors and windows with `graphical` its graphical
    schedule (tetragon.graphical_schedule), its top left at (x_mm, y_mm) from the paper's top
    left. It lists what the other schedules do: the proposal (schedules.scheduled)."""

    kind: Literal["door", "window", "wall", "slab", "stair", "column", "railing", "fixture",
                  "dormer", "room", "material", "area", "sheet", "plant"]  # fmt: skip
    x_mm: Annotated[float, Field(ge=0)]
    y_mm: Annotated[float, Field(ge=0)]
    graphical: bool = False
    # Revit's "Itemize every instance": a row per element, or (off) a row per type and its count.
    itemize: bool = True

    @model_validator(mode="after")
    def drawn(self):
        if self.graphical and self.kind not in ("door", "window"):
            raise ValueError("A graphical schedule is of doors or windows")
        return self


class SheetLegend(Model):
    """Revit's Legend placed on a sheet, as a legend view goes on several sheets: a view's
    legend (`drawing` and its legend annotation `legend`), drawn from it as it is now, or with
    `keynotes` a Keynote Legend by sheet keying the keynotes of the sheet's own views
    (tetragon.keynotes), under `title`. Its top left at (x_mm, y_mm) from the paper's top left
    (tetragon.sheet_composition)."""

    drawing: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    legend: ID | None = Field(default=None, exclude_if=lambda v: v is None)
    keynotes: bool = Field(default=False, exclude_if=lambda v: not v)
    title: str = Field(default="Keynote Legend", max_length=160)
    x_mm: Annotated[float, Field(ge=0)]
    y_mm: Annotated[float, Field(ge=0)]

    @model_validator(mode="after")
    def source(self):
        if self.keynotes == (self.drawing is not None or self.legend is not None):
            raise ValueError("A sheet's legend is a view's legend (drawing and legend) or the "
                             "sheet's keynotes, one of them")  # fmt: skip
        if not self.keynotes and (self.drawing is None or self.legend is None):
            raise ValueError("A view's legend on a sheet names its view and its legend")
        return self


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
    # Revit's schedules placed on the sheet.
    schedules: list[SheetSchedule] = Field(
        default_factory=list, max_length=6, exclude_if=lambda v: not v
    )
    # Revit's legends placed on the sheet: views' legends, or its keynotes keyed.
    legends: list[SheetLegend] = Field(
        default_factory=list, max_length=10, exclude_if=lambda v: not v
    )

    @model_validator(mode="after")
    def placed(self):
        if len({v.drawing for v in self.views}) != len(self.views):
            raise ValueError(f"Sheet {self.number} places a view twice")
        width, height = PAPER_MM[self.paper]
        if any(v.x_mm > width or v.y_mm > height for v in self.views):
            raise ValueError(f"Sheet {self.number} places a view off its {self.paper} paper")
        if any(t.x_mm > width or t.y_mm > height for t in self.schedules):
            raise ValueError(f"Sheet {self.number} places a schedule off its {self.paper} paper")
        if any(g.x_mm > width or g.y_mm > height for g in self.legends):
            raise ValueError(f"Sheet {self.number} places a legend off its {self.paper} paper")
        if len({(t.kind, t.graphical) for t in self.schedules}) != len(self.schedules):
            raise ValueError(f"Sheet {self.number} places a schedule twice")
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


class SiteTree(Model):
    """A tree on the site (tetragon.landscape): drawn on site and ground-floor plans as
    Vectorworks draws a plant, its canopy with its shadow, and set in renders. Illustrative,
    not surveyed."""

    id: ID
    position: Point2
    crown_radius_mm: Annotated[float, Field(ge=500, le=10000)] = 2600
    height_mm: Annotated[float, Field(ge=1500, le=30000)] = 7000
    species: Literal["deciduous", "linden", "elm", "plane", "birch", "blossom"] = "deciduous"


class SitePlanting(Model):
    """A hedge along `points` (`width_mm` wide, `height_mm` tall) or a lawn inside them, on
    the site (tetragon.landscape). Illustrative, not surveyed."""

    id: ID
    kind: Literal["hedge", "lawn"]
    points: list[Point2] = Field(min_length=2, max_length=200)
    width_mm: Annotated[float, Field(ge=200, le=3000)] = 700
    height_mm: Annotated[float, Field(ge=200, le=4000)] = 1400

    @model_validator(mode="after")
    def shape(self):
        if self.kind == "lawn":
            validate_polygon(self.points)
        return self


class FilterRule(Model):
    """One of a view filter's rules (tetragon.view_graphics.matches): an element parameter, an
    operator and a value. Parameters are the element's own fields (material, width_mm,
    phase_created, name…), "type" (its type's name) and "level" (its level's name)."""

    parameter: str = Field(min_length=1, max_length=60)
    operator: Literal["equals", "not_equals", "contains", "not_contains", "greater", "less"]
    value: str | float


class Keynote(Model):
    """A row of Revit's keynote table (Manage › Settings › Keynoting Settings): a key, its text
    and the key of the heading it sits under (none for a heading)."""

    key: KeynoteKey
    text: str = Field(min_length=1, max_length=80)
    parent: KeynoteKey | None = Field(default=None, exclude_if=lambda v: v is None)


class ModelLine(Model):
    """Revit's Model Line (Architecture › Model › Model Line): a 3D line in the model, on a
    level (`points` x, y, z above it, model mm), that every view draws in its line style: a plan
    of its level, and sections and elevations it lies before (tetragon.model_lines). It has no
    thickness, so it builds, renders and exports as nothing."""

    id: ID
    storey: ID
    points: list[Point3] = Field(min_length=2, max_length=200)
    line_style: LineStyle = "thin"

    @model_validator(mode="after")
    def path(self):
        if any(math.dist(a, b) < 1 for a, b in zip(self.points, self.points[1:], strict=False)):
            raise ValueError("A model line's points are apart")
        if self.line_style == "invisible":
            raise ValueError("A model line is drawn: give it a visible line style")
        return self


class ScopeBox(Model):
    """Revit's Scope Box (View › Create › Scope Box): a named box, its plan extent from
    `min_mm` to `max_mm` and its height from `bottom_mm` to `top_mm`, that views are cropped to
    (Drawing.scope_box): a plan to its plan extent, a section or elevation to its extent across
    and its height."""

    id: ID
    name: str = Field(min_length=1, max_length=80)
    min_mm: Point2
    max_mm: Point2
    bottom_mm: Coordinate = -1000
    top_mm: Coordinate = 30000

    @model_validator(mode="after")
    def extent(self):
        if any(b - a < 100 for a, b in zip(self.min_mm, self.max_mm, strict=True)):
            raise ValueError("A scope box is at least 100 mm each way in plan, its lows first")
        if self.top_mm - self.bottom_mm < 100:
            raise ValueError("A scope box is at least 100 mm high, its bottom below its top")
        return self


class ViewFilter(Model):
    """Revit's view filter (Project.view_filters): the elements of `categories` (all, where
    empty) that meet every rule. Views hide or halftone what it matches (Drawing.filters)."""

    id: ID
    name: str = Field(min_length=1, max_length=120)
    categories: list[str] = Field(default_factory=list, max_length=50)
    rules: list[FilterRule] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def known(self):
        from tetragon.view_graphics import check_categories

        check_categories(self.categories)
        return self


class ViewFilterUse(Model):
    """A view filter's override in one view (Drawing.filters): whether what it matches is
    drawn, and whether halftone."""

    filter: ID
    visible: bool = True
    halftone: bool = False


class ViewTemplate(Model):
    """Revit's view template: Visibility/Graphics that every view assigned to it shows
    (tetragon.view_graphics.effective)."""

    id: ID
    name: str = Field(min_length=1, max_length=120)
    hidden_categories: list[str] = Field(default_factory=list, max_length=50)
    halftone_categories: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def graphics(self):
        from tetragon.view_graphics import check_categories

        check_categories(self.hidden_categories, self.halftone_categories)
        return self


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
    # The title block's owner (ISO 7200's legal owner) and the project's own number; left out
    # of files where empty, so older files read and save as before.
    client: str = Field(default="", max_length=120, exclude_if=lambda v: not v)
    number: str = Field(default="", max_length=40, exclude_if=lambda v: not v)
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
    # The site's trees, hedges and lawns (tetragon.landscape), likewise.
    trees: list[SiteTree] = Field(default_factory=list, max_length=500, exclude_if=lambda v: not v)
    plantings: list[SitePlanting] = Field(
        default_factory=list, max_length=500, exclude_if=lambda v: not v
    )
    # Revit's view templates (tetragon.view_graphics), likewise.
    view_templates: list[ViewTemplate] = Field(
        default_factory=list, max_length=100, exclude_if=lambda v: not v
    )
    # Revit's view filters (tetragon.view_graphics.matches), used by views' `filters`.
    view_filters: list[ViewFilter] = Field(
        default_factory=list, max_length=100, exclude_if=lambda v: not v
    )
    # Revit's model lines (tetragon.model_lines), drawn in every view; never built.
    model_lines: list[ModelLine] = Field(
        default_factory=list, max_length=2000, exclude_if=lambda v: not v
    )
    # Revit's scope boxes (tetragon.scope_boxes), used by views' `scope_box`.
    scope_boxes: list[ScopeBox] = Field(
        default_factory=list, max_length=100, exclude_if=lambda v: not v
    )
    # Revit's keynote table (tetragon.keynotes): the keys elements' Keynote parameters and
    # views' keynotes name.
    keynotes: list[Keynote] = Field(
        default_factory=list, max_length=5000, exclude_if=lambda v: not v
    )
    # Revit's Detail Item families made in the project (tetragon.detail_components), drawn by
    # detail components and repeating details naming their ids. Left out when none.
    detail_families: list[DetailFamily] = Field(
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
        storeys = {x.id: x for x in self.storeys}
        elements = {x.id: x for x in self.elements}
        for element in self.elements:
            if isinstance(element, Wall) and element.top_storey is not None:
                # Top Constraint: the wall reaches its top level, plus its offset.
                top = storeys.get(element.top_storey)
                own = storeys.get(element.storey)
                if top is None:
                    raise ValueError(f"{element.id}: unknown top constraint {element.top_storey}")
                if own is not None:
                    height = (
                        top.elevation_mm
                        + element.top_offset_mm
                        - own.elevation_mm
                        - element.base_mm
                    )
                    if height < 1 or height > 1_000_000:
                        raise ValueError(
                            f"{element.id}: its top constraint {top.id} is not above its base"
                        )
                    new_height = round(height, 3)
                    if new_height != element.height_mm:
                        element.height_mm = new_height
                        element.geometry()
        # Multistory stairs: a copy repeats a stair (or railing) of its own kind that is no
        # copy itself.
        for element in self.elements:
            base_id = getattr(element, "stacked_from", None)
            if base_id is None:
                continue
            base = elements.get(base_id)
            if base is None or base.kind != element.kind or getattr(base, "stacked_from", None):
                raise ValueError(f"{element.id}: it repeats {base_id}, which is no {element.kind} "
                                 "of its own")  # fmt: skip
        # Paint lies on a straight basic wall of its level, within it.
        for element in self.elements:
            if element.kind != "paint":
                continue
            host = elements.get(element.host)
            faces = {"wall": ("exterior", "interior"), "slab": ("top", "bottom"),
                     "roof": ("top", "bottom"), "ceiling": ("bottom",)}  # fmt: skip
            if host is None or host.kind not in faces:
                raise ValueError(f"{element.id}: paint is on a wall, floor, roof or ceiling, "
                                 f"not {element.host}")  # fmt: skip
            if element.face not in faces[host.kind]:
                raise ValueError(f"{element.id}: a {host.kind}'s paint is on its "
                                 f"{' or '.join(faces[host.kind])}")  # fmt: skip
            if host.storey != element.storey:
                raise ValueError(f"{element.id}: paint is on its own level's {host.kind}")
            if host.kind != "wall":
                if element.region_mm is not None:
                    raise ValueError(f"{element.id}: Split Face is on walls by region_mm; on "
                                     "floors, roofs and ceilings by a plan outline_mm")  # fmt: skip
                continue
            if element.outline_mm is not None:
                raise ValueError(f"{element.id}: a wall's Split Face is a region_mm along it, "
                                 "not a plan outline")  # fmt: skip
            if host.curtain is not None or host.arc_mm:
                raise ValueError(f"{element.id}: paint is on a straight basic wall of its level")
            if element.region_mm is not None:
                a0, z0, a1, z1 = element.region_mm
                run = math.dist(host.start, host.end)
                if a0 < -1e-6 or a1 > run + 1e-6 or z0 < -1e-6 or z1 > host.height_mm + 1e-6:
                    raise ValueError(f"{element.id}: its region runs off wall {host.id}")
        # Walls, floors and roofs only are made by face (ByFace).
        for element in self.elements:
            if element.by_face is not None and element.kind not in ("wall", "slab", "roof"):
                raise ValueError(f"{element.id}: only walls, floors and roofs are made by face")
        # A curtain system lies on faces of an in-place form of its level, flat ones.
        for element in self.elements:
            if element.kind != "curtain_system":
                continue
            host = elements.get(element.host)
            if host is None or host.kind != "form" or host.void:
                raise ValueError(f"{element.id}: a curtain system lies on an in-place form's "
                                 f"faces, not on {element.host}")  # fmt: skip
            if host.storey != element.storey:
                raise ValueError(f"{element.id}: a curtain system is on its own level's form")
            from tetragon.curtain_system import face, panel_cells

            for key in element.faces:
                face(host.model_dump(mode="json"), key, 0.0)
            if element.panels or element.doors:
                panel_cells(element.model_dump(mode="json"), host.model_dump(mode="json"))
        # Model groups: an instance's members agree on its placement, a group's on its name,
        # and an instance belongs to one group.
        groups, instances = {}, {}
        for element in self.elements:
            g = element.group
            if g is None:
                continue
            if groups.setdefault(g.id, g.name) != g.name:
                raise ValueError(f"{element.id}: group {g.id} is named {groups[g.id]}")
            placed = (g.id, tuple(g.origin), g.rotation_deg)
            if instances.setdefault(g.instance, placed) != placed:
                raise ValueError(
                    f"{element.id}: its group instance {g.instance} is placed differently by "
                    "its other members"
                )
        # Detail groups: the same, and an instance's members all in one view, each of them
        # detailing (tetragon.detail_groups.GROUPABLE).
        from tetragon.detail_groups import GROUPABLE

        details, placings = {}, {}
        for drawing in self.drawings:
            for a in drawing.annotations:
                g = a.group
                if g is None:
                    continue
                if a.kind not in GROUPABLE or a.space != "model" or a.element_id:
                    raise ValueError(f"{drawing.id}: {a.id} can't be in a detail group")
                if g.id in groups or g.instance in instances:
                    raise ValueError(f"{drawing.id}: {a.id}'s group {g.id} is a model group's")
                if details.setdefault(g.id, g.name) != g.name:
                    raise ValueError(f"{drawing.id}: {a.id}'s group {g.id} is named "
                                     f"{details[g.id]}")  # fmt: skip
                placed = (g.id, drawing.id, tuple(g.origin), g.rotation_deg)
                if placings.setdefault(g.instance, placed) != placed:
                    raise ValueError(
                        f"{drawing.id}: {a.id}'s group instance {g.instance} is placed "
                        "differently, or in another view, by its other members"
                    )
        revisions = {r.id for r in self.revisions}
        if len(revisions) != len(self.revisions) or len({r.number for r in self.revisions}) != len(
            self.revisions
        ):
            raise ValueError("Revision ids and numbers must be unique")
        named = [r for d in [*self.drawings, *self.sheets] for r in d.revisions]
        named += [a.revision_id for d in self.drawings for a in d.annotations if a.revision_id]
        if set(named) - revisions:
            raise ValueError(f"Unknown revisions: {sorted(set(named) - revisions)}")
        for drawing in self.drawings:
            if drawing.underlay and drawing.underlay not in {x.id for x in self.storeys}:
                raise ValueError(f"{drawing.id}: unknown underlay level {drawing.underlay}")
        lines = [line.id for line in self.model_lines]
        if len(set(lines)) != len(lines):
            raise ValueError("Model line ids must be unique")
        keys = {k.key for k in self.keynotes}
        if len(keys) != len(self.keynotes):
            raise ValueError("Keynote keys must be unique")
        orphans = sorted({k.parent for k in self.keynotes if k.parent} - keys)
        if orphans or any(k.parent == k.key for k in self.keynotes):
            raise ValueError(f"Keynotes sit under headings of the table: {orphans or 'itself'}")
        # Detail components name the library's symbols or the project's detail families.
        from tetragon.detail_components import COMPONENTS

        families = [f.id for f in self.detail_families]
        if len(set(families)) != len(families) or set(families) & set(COMPONENTS):
            raise ValueError("Detail family ids are unique and none is a library component's")
        known = set(COMPONENTS) | set(families)
        named = {a.component for d in self.drawings for a in d.annotations if a.component}
        named |= {e.component for d in self.drawings for a in d.annotations
                  for e in a.entries if e.component}  # fmt: skip
        if named - known:
            raise ValueError(f"Unknown detail components: {sorted(named - known)}")
        unkeyed = sorted({e.keynote for e in self.elements if e.keynote} - keys)
        unkeyed += sorted({a.keynote_key for d in self.drawings for a in d.annotations
                           if a.keynote_key} - keys - set(unkeyed))  # fmt: skip
        if unkeyed:
            raise ValueError(f"Keynotes not in the keynote table: {unkeyed}")
        levels = {s.id for s in self.storeys}
        for line in self.model_lines:
            if line.storey not in levels:
                raise ValueError(f"{line.id}: unknown level {line.storey}")
        boxes = [b.id for b in self.scope_boxes]
        if len(set(boxes)) != len(boxes):
            raise ValueError("Scope box ids must be unique")
        if len({b.name for b in self.scope_boxes}) != len(boxes):
            raise ValueError("Scope box names must be unique")
        views = {d.id: d for d in self.drawings}
        for drawing in self.drawings:
            if drawing.scope_box and drawing.scope_box not in boxes:
                raise ValueError(f"{drawing.id}: unknown scope box {drawing.scope_box}")
            for annotation in drawing.annotations:
                if annotation.kind == "matchline" and set(annotation.matched_views) - set(views):
                    raise ValueError(f"{drawing.id}: {annotation.id} divides unknown views")
            if drawing.dependent_of:
                parent = views.get(drawing.dependent_of)
                if parent is None or parent.dependent_of or parent.kind != drawing.kind:
                    raise ValueError(f"{drawing.id}: it depends on {drawing.dependent_of}, which "
                                     "is no view of its kind and its own")  # fmt: skip
        templates = [t.id for t in self.view_templates]
        if len(set(templates)) != len(templates):
            raise ValueError("View template ids must be unique")
        unknown = {d.view_template for d in self.drawings if d.view_template} - set(templates)
        if unknown:
            raise ValueError(f"Unknown view templates: {sorted(unknown)}")
        drawings = {d.id for d in self.drawings}
        legends = {d.id: {a.id for a in d.annotations if a.kind == "legend"} for d in self.drawings}
        numbers = [d.sheet_number for d in self.drawings if d.sheet_number]
        for sheet in self.sheets:
            missing = {v.drawing for v in sheet.views} - drawings
            if missing:
                raise ValueError(f"Sheet {sheet.number} places unknown views: {sorted(missing)}")
            for placed in sheet.legends:
                if not placed.keynotes and placed.legend not in legends.get(placed.drawing, ()):
                    raise ValueError(f"Sheet {sheet.number} places a legend {placed.legend} "
                                     f"that view {placed.drawing} doesn't have")  # fmt: skip
            numbers.append(sheet.number)
        if len(set(numbers)) != len(numbers):
            raise ValueError("Sheet numbers must be unique")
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
            bases = getattr(element, "base_by", [])
            if len(bases) != len(set(bases)):
                raise ValueError(f"{element.id}: duplicate base element")
            if set(bases) - elements.keys():
                raise ValueError(f"{element.id}: unknown base element")
            if any(elements[b].kind not in ("roof", "sweep", "slab") for b in bases):
                raise ValueError(
                    f"{element.id}: a wall's base attaches only to a roof, sweep or slab"
                )
            if set(bases) & set(caps):
                raise ValueError(f"{element.id}: an element is both its top and its base")
            dependencies[element.id] |= set(bases)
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
            else [],
            option_sets,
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
                if host.curtain is not None:
                    raise ValueError(
                        f"{element.id}: curtain wall {host.id} takes no doors or windows: "
                        "its panels are its glazing"
                    )
                from tetragon.wall_arcs import length as wall_length

                # Along a curved wall's arc, not its chord.
                length = wall_length(host.model_dump())
                if element.offset_mm + element.width_mm > length + 1e-6:
                    raise ValueError(
                        f"{element.id}: opening extends past wall end: offset_mm "
                        f"{element.offset_mm:g} + width_mm {element.width_mm:g} is more than "
                        f"{host.id}'s length, {length:g}"
                    )
                if element.sill_mm + element.height_mm > host.height_mm + 1e-6:
                    raise ValueError(
                        f"{element.id}: opening extends above wall: sill_mm {element.sill_mm:g} + "
                        f"height_mm {element.height_mm:g} is more than {host.id}'s height_mm, "
                        f"{host.height_mm:g}"
                    )
                if element.wall_closure != "none" and len(host.layers) < 3:
                    raise ValueError(
                        f"{element.id}: a wall closure returns the outer layer through the "
                        f"cavity: {host.id} needs an outer layer, a cavity and an inner leaf"
                    )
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
            notes.append("No building geometry yet: add it with apply_building_changes")
        from tetragon.layout import doubled_walls, rooms_through_walls

        walls = [e for e in self.elements if e.kind == "wall"]
        if through := rooms_through_walls(self.rooms, walls):
            crossed = defaultdict(list)
            for room, wall in through:
                crossed[room].append(wall)
            shown = "; ".join(f"{r} through {', '.join(w[:5])}" for r, w in [*crossed.items()][:5])
            more = f"; and {len(crossed) - 5} more rooms" if len(crossed) > 5 else ""
            notes.append(f"Room outlines that run through walls: {shown}{more}")
        if doubled := doubled_walls(walls):
            shown = ", ".join(f"{b} on {a}" for a, b in doubled[:5])
            more = f" and {len(doubled) - 5} more" if len(doubled) > 5 else ""
            notes.append(f"Walls drawn twice in the same place: {shown}{more}. Remove one of each")
        if any(
            isinstance(e, Balcony) and e.mounting not in ("none", "cantilever")
            for e in self.elements
        ):
            from tetragon.balcony_documentation import fixing_conflicts

            notes += fixing_conflicts(self.model_dump(mode="json"))
        return notes
