"""Revit's Curtain System by Face (tetragon.curtain_system) on in-place forms and masses."""

import math

import pytest
from pydantic import ValidationError

from tetragon.curtain_system import face, layout, opaque_count
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000},
           {"id": "u", "name": "U", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip
BOX = {"id": "m", "kind": "form", "storey": "g", "outline": [[0, 0], [6000, 0], [6000, 4000],
       [0, 4000]], "height_mm": 7000, "mass": True}  # fmt: skip
SYSTEM = {"id": "cs", "kind": "curtain_system", "storey": "g", "host": "m",
          "faces": ["side:0", "top"]}  # fmt: skip


def project(*elements):
    return {"id": "p", "name": "Curtain systems", "storeys": STOREYS, "elements": list(elements)}


def grid(**change):
    return {"u_spacing_mm": 1500.0, "v_spacing_mm": 1500.0, "mullion_width_mm": 60.0,
            "panel_mm": 24.0, **change}  # fmt: skip


def test_a_forms_faces_face_outward_with_their_grid_level_and_up_them():
    side = face(BOX, "side:0", 3000)
    assert side["points"][0] == (0, 0, 3000) and side["points"][2] == (6000, 0, 10000)
    assert side["normal"] == pytest.approx((0, -1, 0)) and side["u"] == pytest.approx((1, 0, 0))
    assert side["v"] == pytest.approx((0, 0, 1))
    # A clockwise outline: the same face still looks out, its grid still runs anticlockwise.
    turned = {**BOX, "outline": BOX["outline"][::-1]}
    back = face(turned, "side:2", 0)  # (6000, 0) to (0, 0): the same face, the other way round
    assert back["normal"] == pytest.approx((0, -1, 0)) and back["u"] == pytest.approx((1, 0, 0))
    east = face(BOX, "side:1", 0)
    assert east["normal"] == pytest.approx((1, 0, 0)) and east["u"] == pytest.approx((0, 1, 0))
    top = face(BOX, "top", 0)
    assert top["normal"] == (0.0, 0.0, 1.0) and {p[2] for p in top["points"]} == {7000}
    # A blend narrowing to its top: its sides lean in, looking out and up; a twisted one
    # isn't flat.
    hopper = {**BOX, "shape": "blend", "top_outline": [[1000, 1000], [5000, 1000], [5000, 3000],
                                                       [1000, 3000]]}  # fmt: skip
    leaning = face(hopper, "side:0", 0)
    assert leaning["normal"] == pytest.approx((0, -0.98995, 0.141421), abs=1e-5)
    assert leaning["v"][2] > 0.98 and leaning["v"][1] > 0  # up the slope, inward
    twisted = {**hopper, "top_outline": [[1000, 1000], [5000, 2000], [5000, 3000], [1000, 3000]]}
    with pytest.raises(ValueError, match="isn't flat"):
        face(twisted, "side:0", 0)
    with pytest.raises(ValueError, match="no face side:4"):
        face(BOX, "side:4", 0)
    dome = {**BOX, "shape": "revolution", "profile": [[0, 0], [3000, 0], [0, 3000]],
            "axis": [3000, 2000]}  # fmt: skip
    with pytest.raises(ValueError, match="revolution"):
        face(dome, "top", 0)


def test_the_grid_divides_each_face_into_equal_bays_and_rows_with_mullions_on_every_line():
    side, top = layout({**SYSTEM, "grid": grid()}, BOX, 0)
    # 6000 wide in 4 bays, 7000 high in 5 rows; glass between the mullions' faces.
    assert len(side["cells"]) == 20 and all(whole for _, whole in side["cells"])
    (u0, u1, v0, v1), _ = side["cells"][0]
    assert (u0, u1, v0, v1) == pytest.approx((30, 1470, 30, 1370))
    assert len(side["mullions"]) == 3 + 4 + 4  # vertical lines, horizontal lines, edges
    assert len(top["cells"]) == 4 * 3 and len(top["mullions"]) == 3 + 2 + 4
    # An L's top: the cells in its notch go, those its edge crosses are trimmed to it.
    l_shape = {**BOX, "outline": [[0, 0], [6000, 0], [6000, 2000], [3000, 2000], [3000, 4000],
                                  [0, 4000]]}  # fmt: skip
    (top,) = layout({**SYSTEM, "faces": ["top"], "grid": grid(u_spacing_mm=2000,
                                                               v_spacing_mm=1600)}, l_shape, 0)  # fmt: skip
    assert len(top["cells"]) == 3 * 3 - 1  # the notch's cell (4000-6000, 2667-4000) is gone
    trimmed = [cell[0] for cell, whole in top["cells"] if not whole]
    assert trimmed == pytest.approx([2030, 2030, 4030])
    # The grid lines stop at the notch's edges.
    vertical = [m for m in top["mullions"] if m[0][0] == m[1][0] == pytest.approx(4000)]
    assert vertical and max(max(a[1], b[1]) for a, b in vertical) == pytest.approx(2000)


def test_a_curtain_system_lies_on_flat_faces_of_a_form_of_its_level():
    Project.model_validate(project(BOX, {**SYSTEM}))
    wall = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [6000, 0],
            "height_mm": 3000, "thickness_mm": 300}  # fmt: skip
    void = {**BOX, "mass": False, "void": True}
    for elements, message in (
        ([wall, {**SYSTEM, "host": "w"}], "an in-place form's faces"),
        ([void, SYSTEM], "an in-place form's faces"),
        ([BOX, {**SYSTEM, "storey": "u"}], "own level's form"),
        ([BOX, {**SYSTEM, "faces": ["side:9"]}], "no face side:9"),
        ([BOX, {**SYSTEM, "faces": ["top", "top"]}], "on a face once"),
        ([BOX, {**SYSTEM, "faces": ["front"]}], "String should match"),
        ([BOX, {**SYSTEM, "grid": {"panels": [{"bay": 0, "panel": "solid"}]}}], "is glass"),
        ([{**BOX, "void": True}], "a void or a mass"),
    ):
        with pytest.raises(ValidationError, match=message):
            Project.model_validate(project(*elements))


def test_its_render_materials_are_glass_then_its_mullions_metal():
    from tetragon.render_mesh import material_role

    system = Project.model_validate(project(BOX, SYSTEM)).model_dump(mode="json")["elements"][1]
    mullions = opaque_count(system, BOX)  # no Solid panels: its mullions
    assert mullions == 11 + 9
    count = 32 + mullions
    roles = [material_role(system, i, count, BOX) for i in range(count)]
    assert roles == ["glass"] * 32 + ["metal"] * mullions
    assert material_role(system, 0, count) == "metal"  # no form to read it from


def test_placed_by_face_it_follows_its_form_and_goes_with_it(tmp_path):
    from tetragon.config import Settings
    from tetragon.placing import curtain_system_by_face, mirrored_all, moved_all
    from tetragon.properties import deletion
    from tetragon.service import Tetragon

    data = project(BOX)
    record = curtain_system_by_face(data, "m", ["side:0", "top", "side:0"], 1200, 1800)
    assert record["faces"] == ["side:0", "top"] and record["storey"] == "g"
    assert record["grid"]["u_spacing_mm"] == 1200 and record["depth_mm"] == 150
    for form_id, faces, message in (("x", ["top"], "no in-place form"),
                                    ("m", ["side:7"], "no face side:7")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            curtain_system_by_face(data, form_id, faces)
    with pytest.raises(ValueError, match="is a void"):
        curtain_system_by_face(project({**BOX, "mass": False, "void": True}), "m", ["top"])
    # Moved or mirrored, the form carries its system: the record keeps its faces, which the
    # mirrored (clockwise) outline still has.
    elements = [BOX, record]
    for changed in (moved_all(elements, ["m", record["id"]], 500, 0),
                    mirrored_all(elements, ["m", record["id"]], (0, 0), (0, 1))):  # fmt: skip
        Project.model_validate(project(*changed))
    assert deletion(elements, ["m"])[0] == ["m", record["id"]]

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project()))
    service.add_in_place_form("p", 0, "g", BOX["outline"], 7000, mass=True)
    result = service.add_curtain_system("p", 1, "form_1", ["side:1"], depth_mm=200)
    assert result["added"] == ["curtain_system_1"]
    form, system = service.workspace.load("p").elements
    assert form.mass and form.name == "In-Place Mass"
    assert system.host == "form_1" and system.faces == ["side:1"] and system.depth_mm == 200


def test_a_plan_click_picks_a_forms_side_near_its_edge_or_its_top_inside():
    from tetragon.placing import form_face_at

    other = {**BOX, "id": "n", "outline": [[8000, 0], [9000, 0], [9000, 1000], [8000, 1000]]}
    void = {**BOX, "id": "v", "mass": False, "void": True,
            "outline": [[0, 6000], [1000, 6000], [1000, 7000]]}  # fmt: skip
    elements = [BOX, other, void]
    assert form_face_at(elements, (3000, 80), 100)[1] == "side:0"
    assert form_face_at(elements, (6050, 2000), 100)[1] == "side:1"
    found = form_face_at(elements, (3000, 2000), 100)
    assert found[0]["id"] == "m" and found[1] == "top"
    assert form_face_at(elements, (8500, 500), 100)[0]["id"] == "n"
    assert form_face_at(elements, (8500, 500), 100, storey="u") is None
    assert form_face_at(elements, (500, 6300), 100) is None  # a void has no faces
    assert form_face_at(elements, (7000, 3000), 100) is None


THREE = [*STOREYS, {"id": "r", "name": "R", "elevation_mm": 6000, "height_mm": 3000}]


def test_walls_by_face_stand_on_a_masss_sides_facing_out_and_meet_at_its_corners():
    from tetragon.placing import walls_by_face

    data = {**project(BOX), "storeys": THREE}
    south, east, west = walls_by_face(data, "m", ["side:0", "side:1", "side:3"])
    # Exterior faces on the mass's faces: centre lines 150 in, run to where they meet.
    assert (south["start"], south["end"]) == ([150.0, 150.0], [5850.0, 150.0])
    assert (east["start"], east["end"]) == ([5850.0, 150.0], [5850.0, 4000.0])
    assert (west["start"], west["end"]) == ([150.0, 4000.0], [150.0, 150.0])
    assert {w["height_mm"] for w in (south, east, west)} == {7000}
    assert [w["id"] for w in (south, east, west)] == ["wall_1", "wall_2", "wall_3"]
    # A clockwise outline: the same walls, still facing out.
    turned = {**BOX, "outline": BOX["outline"][::-1]}
    (back,) = walls_by_face(project(turned), "m", ["side:2"])
    assert (back["start"], back["end"]) == ([0.0, 150.0], [6000.0, 150.0])
    centred = walls_by_face(project(BOX), "m", ["side:0"], location="centerline")[0]
    assert (centred["start"], centred["end"]) == ([0.0, 0.0], [6000.0, 0.0])
    like = {"kind": "wall", "thickness_mm": 450, "material": "Brick"}
    assert walls_by_face(project(BOX), "m", ["side:0"], like)[0]["thickness_mm"] == 450
    Project.model_validate({**data, "elements": [BOX, south, east, west]})
    hopper = {**BOX, "shape": "blend", "top_outline": [[1000, 1000], [5000, 1000], [5000, 3000],
                                                       [1000, 3000]]}  # fmt: skip
    for form, faces, message in ((hopper, ["side:0"], "leans"), (BOX, ["top"], "sides"),
                                 (BOX, [], "sides")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            walls_by_face(project(form), "m", faces)


def test_floors_by_face_go_in_at_each_level_a_mass_spans_short_of_its_top():
    from tetragon.placing import floors_by_face

    data = {**project({**BOX, "height_mm": 6000}), "storeys": THREE}
    ground, upper = floors_by_face(data, "m")
    assert (ground["storey"], upper["storey"]) == ("g", "u")  # not at 6000: its top
    assert ground["outline"] == BOX["outline"] and ground["base_mm"] == -200
    # A blend's section part way up: its corners a third of the way to its top outline.
    hopper = {**BOX, "height_mm": 9000, "shape": "blend",
              "top_outline": [[3000, 0], [6000, 0], [6000, 4000], [3000, 4000]]}  # fmt: skip
    _, middle, top = floors_by_face({**project(hopper), "storeys": THREE}, "m")
    assert middle["outline"][0] == [1000.0, 0.0] and top["outline"][0] == [2000.0, 0.0]
    with pytest.raises(ValueError, match="No level lies within"):
        floors_by_face({**project({**BOX, "base_mm": 100, "height_mm": 2000})}, "m")


def test_the_service_models_by_face_of_a_like_elements_type(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    brick = {"id": "b", "kind": "wall", "storey": "g", "start": [-5000, 0], "end": [-2000, 0],
             "height_mm": 3000, "thickness_mm": 450, "material": "Brick"}  # fmt: skip
    service.workspace.save(Project.model_validate({**project(BOX, brick), "storeys": THREE}))
    added = service.add_by_face("p", 0, "m", "wall", ["side:0"], like_id="b")["added"]
    walls = [e for e in service.workspace.load("p").elements if e.id in added]
    assert len(walls) == 1 and walls[0].thickness_mm == 450 and walls[0].material == "Brick"
    floors = service.add_by_face("p", 1, "m", "floor")["added"]
    assert len(floors) == 3  # 7000 high: levels 0, 3000 and 6000 lie within it
    for args, message in ((("m", "floor", ["top"]), "no faces"), (("m", "ceiling"), "walls, floors or roofs"),
                          (("m", "wall", ["side:1"], "m"), "no wall")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            service.add_by_face("p", 2, *args)
    # The mass moved 1000 north: Update to Face moves the wall with it.
    service.set_parameters("p", 2, ["m"], {"outline": [[x, y + 1000] for x, y in BOX["outline"]]})
    result = service.update_to_face("p", 3, added, dry_run=True)
    assert result["updated"] == added
    service.update_to_face("p", 3, added)
    (wall,) = [e for e in service.workspace.load("p").elements if e.id in added]
    assert list(wall.start) == [0.0, 1225.0]  # its exterior face on the moved face, 450 thick


def test_a_roof_by_face_lies_flat_on_a_masss_top():
    from tetragon.placing import roof_by_face

    turned = {**BOX, "outline": BOX["outline"][::-1], "base_mm": 500}
    roof = roof_by_face(project(turned), "m", {"kind": "roof", "thickness_mm": 300,
                                               "pitch_deg": 40, "material": "Zinc"})  # fmt: skip
    assert roof["outline"] == BOX["outline"]  # anticlockwise, as a roof's outline runs
    assert roof["pitch_deg"] == 0 and roof["overhang_mm"] == 0 and roof["material"] == "Zinc"
    assert roof["eaves_mm"] == 500 + 7000 + 300  # its top: its underside on the mass's top
    Project.model_validate(project(turned, roof))
    hopper = {**BOX, "shape": "blend", "top_outline": [[1000, 1000], [5000, 1000], [5000, 3000],
                                                       [1000, 3000]]}  # fmt: skip
    assert roof_by_face(project(hopper), "m")["outline"][0] == [1000, 1000]


def test_a_roof_by_face_on_a_revolutions_top_follows_its_curve():
    """Roof by Face on a revolution's curved top: facets round its axis, each side's middle on
    the foot's circle, its corners within 25 mm of it; one slope a cone, a dome's curve the
    profile's knees, its underside on the face; Update to Face follows the form."""
    import math

    from tetragon.placing import form_face_at, roof_by_face, updated_to_face

    cone = {**BOX, "shape": "revolution", "profile": [[0, 0], [3000, 0], [0, 3000]],
            "axis": [3000, 2000], "base_mm": 500}  # fmt: skip
    # Roof by Face picks a revolution's curved top within its widest circle; other tools don't.
    assert form_face_at([cone], (5500, 2500), 100, curved=True) == (cone, "top")
    assert form_face_at([cone], (5500, 2500), 100) is None
    assert form_face_at([cone], (5900, 3900), 100, curved=True) is None  # past its circle
    roof = roof_by_face(project(cone), "m", {"kind": "roof", "thickness_mm": 200})
    outline = roof["outline"]
    sides = len(outline)
    assert sides % 4 == 0 and 3000 * (1 / math.cos(math.pi / sides) - 1) <= 25
    for a, b in zip(outline, outline[1:] + outline[:1], strict=True):
        middle = ((a[0] + b[0]) / 2 - 3000, (a[1] + b[1]) / 2 - 2000)
        assert math.hypot(*middle) == pytest.approx(3000, abs=0.01)
    # One slope, 45°: no knees; its top a thickness square to the face over the foot.
    assert roof["profile"] == [] and roof["pitch_deg"] == pytest.approx(45)
    assert roof["eaves_mm"] == pytest.approx(500 + 200 * math.sqrt(2), abs=0.01)
    Project.model_validate(project(cone, roof))
    # A dome on a 4000 drum: the knees follow its curve, each slope flatter than the last.
    arc = [[round(6000 * math.cos(math.radians(a))), round(4000 + 5000 * math.sin(math.radians(a)))]
           for a in (20, 40, 60, 75)]  # fmt: skip
    dome = {**cone, "profile": [[0, 0], [6000, 0], [6000, 4000], *arc, [0, 9000]], "base_mm": 0}
    roof = roof_by_face(project(dome), "m")
    knees = [[0, 0], *roof["profile"]]
    slopes = [(z1 - z0) / (t1 - t0)
              for (t0, z0), (t1, z1) in zip(knees, knees[1:], strict=False)]  # fmt: skip
    slopes.append(math.tan(math.radians(roof["pitch_deg"])))
    assert len(roof["profile"]) == 4 and slopes == sorted(slopes, reverse=True)
    # Its underside over the foot, square to the first slope, at the drum's top.
    first = slopes[0]
    assert roof["eaves_mm"] == pytest.approx(4000 + 200 * math.hypot(1, first), abs=0.01)
    data = project(dome, roof)
    Project.model_validate(data)
    # Update to Face: the dome raised 1000 (its drum 5000), the roof follows.
    raised = {**dome, "profile": [[r, h + 1000 if h else 0] for r, h in dome["profile"]]}
    (moved,) = updated_to_face({**data, "elements": [raised, roof]}, [roof["id"]])
    assert moved["eaves_mm"] == pytest.approx(roof["eaves_mm"] + 1000, abs=0.01)
    assert moved["profile"] == roof["profile"] and moved["pitch_deg"] == roof["pitch_deg"]
    # A foot rising at 80° or more takes no roof: the roof starts above it, its outline round
    # the steep stretch's top (2900 out, 800 up).
    steep = roof_by_face(project({**cone, "profile": [[0, 0], [3000, 0], [2900, 800],
                                                      [0, 1500]]}), "m")  # fmt: skip
    a, b = steep["outline"][:2]
    assert math.hypot((a[0] + b[0]) / 2 - 3000, (a[1] + b[1]) / 2 - 2000) == pytest.approx(2900)
    assert steep["eaves_mm"] == pytest.approx(500 + 800 + 200 * math.hypot(1, 700 / 2900),
                                              abs=0.01)  # fmt: skip
    refused = {
        "dip": [[0, 0], [3000, 0], [3000, 2000], [1500, 1500], [0, 3000]],
        "all the way": [[0, 0], [3000, 0], [2500, 4000], [0, 20000]],
        "11 at most": [[0, 0], [3000, 0],
                       *[[3000 - 230 * k, 100 * k + 8 * k * k] for k in range(1, 13)], [0, 3000]],
    }  # fmt: skip
    for message, profile in refused.items():
        with pytest.raises(ValueError, match=message):
            roof_by_face(project({**cone, "profile": profile}), "m")


def test_a_roof_by_face_on_a_lantern_dome_is_a_roof_per_tier():
    """A revolution's top that steps straight up (a lantern's drum on a dome) takes a roof per
    tier: the dome's with an opening the drum stands through, round its circle, and the
    lantern's on top. Update to Face remakes each, keeping the roof's own openings, and refuses
    a tier the form no longer has."""
    import math

    from tetragon.placing import roof_by_face, roofs_by_face, updated_to_face

    # A 45° cone roof stepped up at 1500 out: its drum 1000 tall, a 45° cap on it.
    lantern = {**BOX, "shape": "revolution", "axis": [3000, 2000], "base_mm": 0,
               "profile": [[0, 0], [3000, 0], [3000, 1000], [1500, 2500], [1500, 3500],
                           [0, 5000]]}  # fmt: skip
    template = {"kind": "roof", "thickness_mm": 200}
    low, top = roofs_by_face(project(lantern), "m", template)
    assert (low["id"], top["id"]) == ("roof_1", "roof_2")
    assert low["by_face"] == {"form": "m", "face": "top", "step": True}
    assert top["by_face"] == {"form": "m", "face": "top", "tier": 1}
    # The dome's: on the cone from 3000 out, its opening a polygon whose sides touch the
    # drum's 1500 circle.
    assert low["eaves_mm"] == pytest.approx(1000 + 200 * math.sqrt(2), abs=0.01)
    (hole,) = low["openings"]
    assert hole["cut"] == "vertical" and len(hole["outline"]) == len(low["outline"])
    ring = hole["outline"]
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        middle = ((a[0] + b[0]) / 2 - 3000, (a[1] + b[1]) / 2 - 2000)
        assert math.hypot(*middle) == pytest.approx(1500, abs=0.01)
    # The lantern's: over the drum's circle, from its top.
    assert top["eaves_mm"] == pytest.approx(3500 + 200 * math.sqrt(2), abs=0.01)
    assert "openings" not in top and top["pitch_deg"] == pytest.approx(45)
    sides = len(top["outline"])
    assert sides % 4 == 0 and 1500 * (1 / math.cos(math.pi / sides) - 1) <= 25
    data = project(lantern, low, top)
    Project.model_validate(data)
    assert roof_by_face(project(lantern), "m", template, tier=1)["eaves_mm"] == top["eaves_mm"]
    # Update to Face: the drum narrower (1400) and so 100 higher; the dome's skylight (its own
    # opening) stays, after the drum's new hole.
    skylight = {"outline": [[4000, 1800], [4400, 1800], [4400, 2200], [4000, 2200]], "cut": "face"}
    low = {**low, "openings": [*low["openings"], skylight]}
    narrower = {**lantern, "profile": [[0, 0], [3000, 0], [3000, 1000], [1400, 2600],
                                       [1400, 3600], [0, 5000]]}  # fmt: skip
    new_low, new_top = updated_to_face({**data, "elements": [narrower, low, top]},
                                       [low["id"], top["id"]])  # fmt: skip
    new_hole, kept = new_low["openings"]
    assert kept == skylight and new_low["eaves_mm"] == low["eaves_mm"]
    a, b = new_hole["outline"][:2]
    assert math.hypot((a[0] + b[0]) / 2 - 3000, (a[1] + b[1]) / 2 - 2000) == pytest.approx(1400)
    assert new_top["eaves_mm"] == pytest.approx(top["eaves_mm"] + 100, abs=0.01)
    Project.model_validate({**data, "elements": [narrower, new_low, new_top]})
    # The lantern gone (a plain cone): the dome's roof loses its hole, keeps the skylight; the
    # lantern's roof has no tier left.
    plain = {**lantern, "profile": [[0, 0], [3000, 0], [3000, 1000], [0, 4000]]}
    (whole,) = updated_to_face({**data, "elements": [plain, low, top]}, [low["id"]])
    assert whole["openings"] == [skylight] and whole["by_face"] == {"form": "m", "face": "top"}
    with pytest.raises(ValueError, match="roof_2: m's top has 1 tier"):
        updated_to_face({**data, "elements": [plain, low, top]}, [top["id"]])
    # A spire rising steeply to the apex from the lantern's cap: the cap's roof has a hole it
    # stands through, and no roof of its own.
    spired = {**lantern, "profile": [[0, 0], [3000, 0], [3000, 1000], [1500, 2500], [1500, 3500],
                                     [300, 4700], [0, 8000]]}  # fmt: skip
    low, cap = roofs_by_face(project(spired), "m", template)
    (hole,) = cap["openings"]
    a, b = hole["outline"][:2]
    assert math.hypot((a[0] + b[0]) / 2 - 3000, (a[1] + b[1]) / 2 - 2000) == pytest.approx(300)
    assert cap["by_face"] == {"form": "m", "face": "top", "tier": 1, "step": True}
    # An overhang or a step down is still refused.
    for profile in ([[0, 0], [3000, 0], [3000, 1000], [1500, 2500], [2000, 3000], [0, 4000]],
                    [[0, 0], [3000, 0], [3000, 1000], [1500, 2500], [1500, 2000], [0, 4000]]):  # fmt: skip
        with pytest.raises(ValueError, match="no overhang or dip"):
            roofs_by_face(project({**lantern, "profile": profile}), "m")


def test_a_systems_whole_cells_take_solid_and_empty_panels():
    from tetragon.placing import system_cell_at, system_panel_set
    from tetragon.render_mesh import material_role

    system = {**SYSTEM, "grid": grid(), "depth_mm": 150.0}
    system = system_panel_set(system, BOX, "side:0", 0, "solid")  # bay 0, every row
    system = system_panel_set(system, BOX, "side:0", 2, "empty", row=1)
    system = system_panel_set(system, BOX, "top", 3, "solid", row=2)
    assert system["panels"] == [
        {"face": "side:0", "bay": 0, "panel": "solid"},
        {"face": "side:0", "bay": 2, "row": 1, "panel": "empty"},
        {"face": "top", "bay": 3, "row": 2, "panel": "solid"},
    ]
    Project.model_validate(project(BOX, system))
    side, top = layout(system, BOX, 0)
    assert (len(side["cells"]), len(side["solid"]), len(top["cells"]), len(top["solid"])) == (
        14, 5, 11, 1)  # fmt: skip
    # Glass first, then the 6 Solid panels and 20 mullions, rendered metal.
    count = 25 + 6 + 20
    roles = [material_role(system, i, count, BOX) for i in range(count)]
    assert roles == ["glass"] * 25 + ["metal"] * 26
    # Glass again: the cell's own type goes, then the bay's.
    back = system_panel_set(system, BOX, "side:0", 2, "glass", row=1)
    assert len(back["panels"]) == 2
    bare = system_panel_set(system_panel_set(back, BOX, "side:0", 0, "glass"), BOX, "top", 3,
                            "glass", row=2)  # fmt: skip
    assert "panels" not in bare
    for args, message in ((("side:1", 0, "solid"), "not side:1"),
                          (("top", 9, "solid"), "bays 0 to 3"),
                          (("side:0", 1, "solid", 9), "rows 0 to 4"),
                          (("side:0", 0, "tinted"), "solid, empty or glass")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            system_panel_set(system, BOX, *args)
    # Cells an L's notch trims stay glass.
    l_shape = {**BOX, "outline": [[0, 0], [6000, 0], [6000, 2000], [3000, 2000], [3000, 4000],
                                  [0, 4000]]}  # fmt: skip
    on_l = {**SYSTEM, "faces": ["top"], "grid": grid(u_spacing_mm=2000, v_spacing_mm=1600)}
    with pytest.raises(ValueError, match="trimmed by the face's edge"):
        system_panel_set(on_l, l_shape, "top", 1, "solid", row=1)
    with pytest.raises(ValidationError, match="its own faces"):
        Project.model_validate(project(BOX, {**system, "faces": ["top"]}))
    # Picked in plan: near the south side, its bay there; inside, the top's cell.
    elements = [BOX, system]
    assert system_cell_at(elements, (2000, 60), 100)[2:] == ("side:0", 1, None)
    assert system_cell_at(elements, (5000, 3500), 100)[2:] == ("top", 3, 2)
    assert system_cell_at(elements, (6050, 2000), 100) is None  # side:1 holds no system


def test_update_to_face_remakes_by_face_elements_from_their_changed_mass():
    from tetragon.placing import (
        floors_by_face,
        roof_by_face,
        updated_to_face,
        walls_by_face,
    )

    data = {**project(BOX), "storeys": THREE}
    walls = walls_by_face(data, "m", ["side:0", "side:1"])
    walls[1] = {**walls[1], "thickness_mm": 450, "material": "Brick"}  # its own type, edited
    floors = floors_by_face(data, "m")
    roof = roof_by_face(data, "m")
    window = {"id": "win", "kind": "window", "storey": "g", "host": walls[0]["id"],
              "offset_mm": 1000, "width_mm": 1200, "height_mm": 1300, "sill_mm": 900}  # fmt: skip
    assert walls[0]["by_face"] == {"form": "m", "face": "side:0", "location": "finish-exterior"}
    assert floors[0]["by_face"] == {"form": "m"} and roof["by_face"] == {"form": "m",
                                                                         "face": "top"}  # fmt: skip
    # The mass grows 2000 east and drops to 5000 high: level 6000 is no longer in it.
    grown = {**BOX, "outline": [[0, 0], [8000, 0], [8000, 4000], [0, 4000]], "height_mm": 5000}
    elements = [grown, *walls, *floors[:2], roof, window]
    data = Project.model_validate({**data, "elements": elements}).model_dump(mode="json")
    changed = {r["id"]: r for r in updated_to_face(data, [w["id"] for w in walls]
                                                    + [floors[0]["id"], roof["id"]])}  # fmt: skip
    south, east = changed[walls[0]["id"]], changed[walls[1]["id"]]
    # They meet at the new corner, each by its own thickness: 225 in for the east wall.
    assert south["end"] == [7775.0, 150.0] and east["start"] == [7775.0, 150.0]
    assert east["end"] == [7775.0, 4000.0] and east["thickness_mm"] == 450
    assert east["material"] == "Brick" and {south["height_mm"], east["height_mm"]} == {5000}
    assert changed[floors[0]["id"]]["outline"] == grown["outline"]
    assert changed[roof["id"]]["outline"] == grown["outline"]
    assert changed[roof["id"]]["eaves_mm"] == 5200
    assert "win" not in changed  # its offset along its wall stays
    Project.model_validate({**data, "elements": [*(changed.get(e["id"], e) for e in elements)]})
    # Up to date: nothing changes.
    again = {**data, "elements": [changed.get(e["id"], e) for e in data["elements"]]}
    assert updated_to_face(again, [w["id"] for w in walls]) == []
    floor_six = {**floors[2], "outline": BOX["outline"]}
    for elements, ids, message in (
        ([grown, floor_six], [floor_six["id"]], "no longer spans its level"),
        ([{**BOX, "id": "x"}, *walls], [walls[0]["id"]], "its form m is gone"),
        ([BOX, window], ["win"], "not made by face"),
        ([BOX], ["nope"], "No elements"),
    ):
        with pytest.raises(ValueError, match=message):
            updated_to_face({**data, "elements": elements}, ids)
    with pytest.raises(ValidationError, match="only walls, floors and roofs"):
        Project.model_validate(project(BOX, {**SYSTEM, "by_face": {"form": "m"}}))


def test_a_systems_side_bay_opens_as_a_door_to_its_first_grid_line_at_door_height():
    from tetragon.placing import system_door_set, system_panel_set
    from tetragon.render_mesh import material_role

    system = {**SYSTEM, "grid": grid(), "depth_mm": 150.0}
    system = system_panel_set(system, BOX, "side:0", 1, "solid")  # then the door replaces it
    system = system_door_set(system, BOX, "side:0", 1, leaves=2)
    assert system["doors"] == [{"face": "side:0", "bay": 1, "leaves": 2, "hinge": "left",
                                "swing": "out"}] and "panels" not in system  # fmt: skip
    Project.model_validate(project(BOX, system))
    side, top = layout(system, BOX, 0)
    # 7000 high in rows of 1400: the head is the line at 2800, the first at 2000 or more.
    # Bay 1's two cells below it give way to two leaves' glass; its three above stay glass.
    assert len(side["cells"]) == 20 - 2 + 2 and len(side["frames"]) == 2 * 4
    leaf = sorted(c for c, _ in side["cells"] if 1500 < c[0] < 3000 and c[3] <= 2800)
    assert leaf[0] == pytest.approx((1600, 2180, 180, 2700))  # stiles 70, bottom rail 180
    # Its threshold and the grid line at 1400 open across the door: 2 + 2 mullion pieces
    # either side, instead of 1 + 1 whole lines.
    level = [m for m in side["mullions"] if m[0][1] == m[1][1] and m[0][1] < 2800]
    assert sorted(round(min(a[0], b[0])) for a, b in level) == [0, 0, 2970, 2970]
    # Glass first (its door's too), then the mullions (11 + 2 split pieces on the side, 9 on
    # the top) and the door's frames, rendered metal.
    count = 20 + 12 + 22 + 8
    roles = [material_role(system, i, count, BOX) for i in range(count)]
    assert roles == ["glass"] * 32 + ["metal"] * 30
    # Again: glass again. The top takes no door; a leaning side, a missing bay neither.
    assert "doors" not in system_door_set(system, BOX, "side:0", 1, None)
    for args, message in ((("top", 0), "side face"), (("side:0", 9), "bays 0 to 3")):
        with pytest.raises(ValueError, match=message):
            system_door_set(system, BOX, *args)
    hopper = {**BOX, "shape": "blend", "top_outline": [[1000, 1000], [5000, 1000],
                                                       [5000, 3000], [1000, 3000]]}  # fmt: skip
    with pytest.raises(ValueError, match="leans"):
        system_door_set({**SYSTEM, "grid": grid()}, hopper, "side:0", 1)


async def test_set_curtain_panel_makes_door_panels_on_systems_and_walls(tmp_path):
    """MCP set_curtain_panel panel "door": a curtain system's side bay (with its face), or a
    curtain wall's bay, made a door panel of the leaves given; "glass" makes it glass again."""
    import json
    import os
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    def payload(result):
        assert not result.isError, result.content
        return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

    def element(result, id):
        return next(e for e in result["project"]["elements"] if e["id"] == id)

    curtain = {"id": "cw", "kind": "wall", "storey": "g", "start": [10000, 0], "end": [14000, 0],
               "height_mm": 3000, "thickness_mm": 150, "curtain": grid()}  # fmt: skip
    params = StdioServerParameters(command=sys.executable, args=["-m", "tetragon.server"],
                                   env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)})  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        payload(await mcp.call_tool("create_project", {"project_id": "p", "name": "Doors"}))
        payload(await mcp.call_tool("apply_building_changes", {
            "project_id": "p", "expected_revision": 0, "storeys": STOREYS,
            "elements": [BOX, {**SYSTEM, "grid": grid()}, curtain]}))  # fmt: skip
        on = payload(await mcp.call_tool("set_curtain_panel", {
            "project_id": "p", "expected_revision": 1, "wall_id": "cs", "face": "side:0",
            "bay": 1, "panel": "door", "leaves": 2}))  # fmt: skip
        system = element(on, "cs")
        assert system["doors"] == [{"face": "side:0", "bay": 1, "leaves": 2, "hinge": "left",
                                    "swing": "out"}]  # fmt: skip
        off = payload(await mcp.call_tool("set_curtain_panel", {
            "project_id": "p", "expected_revision": 2, "wall_id": "cs", "face": "side:0",
            "bay": 1, "panel": "glass"}))  # fmt: skip
        assert "doors" not in element(off, "cs")
        wall = payload(await mcp.call_tool("set_curtain_panel", {
            "project_id": "p", "expected_revision": 3, "wall_id": "cw", "bay": 0,
            "panel": "door", "leaves": 2}))  # fmt: skip
        doors = element(wall, "cw")["curtain"]["doors"]
        assert [(d["bay"], d["leaves"]) for d in doors] == [(0, 2)]
        single = payload(await mcp.call_tool("set_curtain_panel", {
            "project_id": "p", "expected_revision": 4, "wall_id": "cw", "bay": 0,
            "panel": "door", "leaves": 1}))  # fmt: skip
        doors = element(single, "cw")["curtain"]["doors"]
        assert [(d["bay"], d["leaves"]) for d in doors] == [(0, 1)]


def test_a_systems_doors_swing_out_of_its_faces_in_plan():
    """A curtain system's door panels as doors a plan swings (curtain_system.door_specs): a
    two-leaf door in the south side's bay 1 and a one-leaf door in the north side's bay 0, each
    hinged at its jambs on its face's foot, swinging out (to -y and to +y)."""
    from tetragon.curtain_system import door_specs
    from tetragon.opening_layout import door_swings
    from tetragon.placing import system_door_set

    system = {**SYSTEM, "faces": ["side:0", "side:2"], "grid": grid(), "depth_mm": 150.0}
    system = system_door_set(system, BOX, "side:0", 1, leaves=2)
    system = system_door_set(system, BOX, "side:2", 0, leaves=1)
    (south, south_host), (north, north_host) = door_specs(system, BOX)
    assert (south["offset_mm"], south["width_mm"], south["leaves"]) == (1530.0, 1440.0, 2)
    assert south_host["start"] == [0, 0] and south_host["end"] == [6000, 0]
    assert north_host["start"] == [6000, 4000] and north_host["end"] == [0, 4000]
    leaves = [(tuple(round(v) for v in hinge), tuple(round(v) for v in arc[-1]))
              for arc, hinge in door_swings(south, south_host)]  # fmt: skip
    assert leaves == [((1530, 0), (1530, -720)), ((2970, 0), (2970, -720))]
    ((arc, hinge),) = door_swings(north, north_host)
    assert [round(v) for v in hinge] == [5970, 4000] and round(arc[-1][1]) == 5440


def test_a_roof_by_face_on_sides_sloping_differently_gives_each_edge_its_pitch():
    """The 6000 x 4000 blend narrowing to a 5000 x 2000 top 2000 up: its long sides set in 1000
    (2 in 1), its short sides 500 (4 in 1). A 200 roof takes each edge's pitch; a 200 slab on
    the steep sides lifts 825 at the eaves, on the gentle ones 447, so the gentle sides step in
    (825 - 447) / 2 = 189 and every underside lies on its face; flat on top 2200 up."""
    from tetragon.placing import roof_by_face

    hopper = {**BOX, "height_mm": 2000, "shape": "blend",
              "top_outline": [[500, 1000], [5500, 1000], [5500, 3000], [500, 3000]]}  # fmt: skip
    roof = roof_by_face(project(hopper), "m", None, ["side:0", "side:1", "side:2", "side:3"])
    steep, gentle = math.degrees(math.atan(4)), math.degrees(math.atan(2))
    assert roof["edge_pitches_deg"] == pytest.approx([gentle, steep, gentle, steep], abs=1e-3)
    lift = 200 * math.hypot(1, 4)
    step = (lift - 200 * math.hypot(1, 2)) / 2
    expected = [[0, step], [6000, step], [6000, 4000 - step], [0, 4000 - step]]
    assert [p == pytest.approx(q, abs=1e-3) for p, q in zip(roof["outline"], expected,
                                                            strict=True)] == [True] * 4  # fmt: skip
    assert roof["eaves_mm"] == pytest.approx(lift, abs=1e-3)
    rise = 2200 - lift
    assert roof["profile"][0] == pytest.approx([rise / 4, rise], abs=1e-3)
    Project.model_validate(project(hopper, roof))


def test_a_roof_by_face_on_a_blends_sloped_sides_rises_along_them_and_follows():
    """A 6000 x 4000 blend narrowing to a 4000 x 2000 top 2000 up (every side set in 1000, a
    slope of 2 in 1): a 200 roof on its sides is an outline roof over its base, its top at the
    eaves 200 square to the slope above the faces' foot (447), rising 1753 over 876 to where
    the top face plus 200 is, then flat. Update to Face keeps it on the sides."""
    from tetragon.placing import roof_by_face, updated_to_face

    hopper = {**BOX, "height_mm": 2000, "shape": "blend",
              "top_outline": [[1000, 1000], [5000, 1000], [5000, 3000], [1000, 3000]]}  # fmt: skip
    sides = ["side:0", "side:1", "side:2", "side:3"]
    roof = roof_by_face(project(hopper), "m", None, sides)
    assert roof["outline"] == BOX["outline"] and roof["pitch_deg"] == 0
    assert roof["profile"] == [[876.393, 1752.786]] and roof["eaves_mm"] == 447.214
    assert roof["by_face"] == {"form": "m", "sloped": True}
    Project.model_validate(project(hopper, roof))
    # The blend 1000 taller: the knee rises with it, still on the sides.
    taller = {**hopper, "height_mm": 3000}
    (remade,) = updated_to_face(project(taller, roof), [roof["id"]])
    assert remade["profile"][0][1] > 2500 and remade["by_face"] == {"form": "m", "sloped": True}
    for form, faces, message in (
        ({**hopper, "top_outline": [[1000, 1000], [5000, 1500], [5000, 3000], [1000, 3000]]},
         sides, "twists"),
        ({**hopper, "top_outline": [[50, 1000], [5950, 1000], [5950, 3000], [50, 3000]]},
         sides, "rise too steeply"),
        (BOX, sides, "stand upright"),
        (hopper, ["side:0"], "or on all its sides together"),
    ):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            roof_by_face(project(form), "m", None, faces)


# A drum: a 4 m radius mass standing straight up 6 m about (10000, 10000), domed above.
DRUM = {"id": "d", "kind": "form", "storey": "g", "shape": "revolution", "mass": True,
        "outline": [[6000, 6000], [14000, 6000], [14000, 14000], [6000, 14000]],
        "axis": [10000, 10000], "profile": [[0, 0], [4000, 0], [4000, 6000], [0, 8000]],
        "height_mm": 8000}  # fmt: skip


def test_walls_by_face_on_a_drums_curved_side_are_two_half_circles_facing_out():
    """Revit's Wall by Face on a cylinder: the drum's upright side takes two curved walls, each
    a half circle, their exteriors on the face (centre line 4000 - 150 from the axis), 6 m high
    from its base, meeting at their ends; Update to Face remakes them from a wider drum."""
    from tetragon.models import Project
    from tetragon.placing import updated_to_face, walls_by_face
    from tetragon.wall_arcs import circle

    data = project(DRUM)
    north, south = walls_by_face(data, "d", ["round"])
    assert north["start"] == [13850, 10000] and north["end"] == [6150, 10000]
    assert south["start"] == north["end"] and south["end"] == north["start"]
    for w, key in ((north, "round:0"), (south, "round:1")):
        (cx, cy), radius, _, sweep = circle(w)
        assert (round(cx), round(cy), round(radius)) == (10000, 10000, 3850)
        assert sweep == pytest.approx(math.pi)  # anticlockwise: the exterior faces out
        assert w["height_mm"] == 6000 and w["base_mm"] == 0 and w["by_face"]["face"] == key
    Project.model_validate({**data, "elements": [DRUM, north, south]})
    centred = walls_by_face(data, "d", ["round:1"], location="centerline")[0]
    assert centred["start"] == [6000, 10000]
    wider = {**DRUM, "profile": [[0, 0], [5000, 0], [5000, 6000], [0, 8000]]}
    remade = updated_to_face(
        {**data, "elements": [wider, {**north, "id": "n"}, {**south, "id": "s"}]}, ["n", "s"]
    )
    assert {r["id"]: r["start"][0] for r in remade} == {"n": 14850, "s": 5150}
    for faces, form, message in ((["side:0"], DRUM, "curved side"),
                                 (["round"], {**DRUM, "profile": [[0, 0], [4000, 0], [0, 8000]]},
                                  "doesn't stand straight up")):  # fmt: skip
        with pytest.raises(ValueError, match=message):
            walls_by_face(project(form), "d", faces)


def test_floors_by_face_in_a_drum_are_its_circles_at_each_level():
    """Mass Floors in a revolution: at levels 0 and 3000 the drum's 4 m circle, at 7000 (up its
    dome) the 2 m one, each faceted with its corners on the circle and its edges within 25 mm
    of it; Update to Face remakes them from a wider drum."""
    from tetragon.models import Project
    from tetragon.placing import floors_by_face, updated_to_face

    levels = [*STOREYS, {"id": "r", "name": "R", "elevation_mm": 7000, "height_mm": 1000}]
    data = {**project(DRUM), "storeys": levels}
    floors = floors_by_face(data, "d")
    assert [f["storey"] for f in floors] == ["g", "u", "r"]
    for f, radius in zip(floors, (4000, 4000, 2000), strict=True):
        assert all(math.dist(p, (10000, 10000)) == pytest.approx(radius, abs=0.2)
                   for p in f["outline"])  # fmt: skip
        n = len(f["outline"])
        assert radius * (1 - math.cos(math.pi / n)) <= 25.0  # each edge within 25 mm
        assert f["by_face"] == {"form": "d"}
    Project.model_validate({**data, "elements": [DRUM, *floors]})
    wider = {**DRUM, "profile": [[0, 0], [5000, 0], [5000, 6000], [0, 8000]]}
    named = [{**f, "id": f"fl{k}"} for k, f in enumerate(floors)]
    remade = {r["id"]: r for r in updated_to_face({**data, "elements": [wider, *named]},
                                                   ["fl0", "fl2"])}  # fmt: skip
    assert math.dist(remade["fl0"]["outline"][0], (10000, 10000)) == pytest.approx(5000, abs=0.2)
    assert math.dist(remade["fl2"]["outline"][0], (10000, 10000)) == pytest.approx(2500, abs=0.2)


def test_a_curtain_system_lies_on_a_drums_curved_side_in_flat_facets():
    """Revit's Curtain System by Face on a cylinder: the 4 m drum's upright side as flat
    facets, each within 25 mm of the curve (29 of them), facing out, from its foot to 6 m; the
    grid gives each facet one bay (narrower than 1500) and four rows; a facet's bay takes a
    door. "round" asks for every facet."""
    from tetragon import curtain_system
    from tetragon.models import Project
    from tetragon.placing import curtain_system_by_face

    keys = curtain_system.face_keys(DRUM)
    assert len(keys) == 29 and keys[0] == "round:0"
    f = curtain_system.face(DRUM, "round:0", 0.0)
    mid = [sum(p[i] for p in f["points"]) / 4 for i in range(3)]
    out = (mid[0] - 10000, mid[1] - 10000)
    assert f["normal"][0] * out[0] + f["normal"][1] * out[1] > 0  # it faces out
    assert all(math.dist(p[:2], (10000, 10000)) == pytest.approx(4000) for p in f["points"])
    assert 4000 * (1 - math.cos(math.pi / 29)) <= 25.0
    assert sorted({p[2] for p in f["points"]}) == [0, 6000]
    system = curtain_system_by_face(project(DRUM), "d", ["round"])
    assert system["faces"] == keys
    system["doors"] = [{"face": "round:3", "bay": 0}]
    Project.model_validate({**project(DRUM, system)})
    parts = curtain_system.layout(system, DRUM, 0.0)
    assert len(parts) == 29 and all(len(p["grid"]) == 4 for p in parts if p["key"] != "round:3")
    with pytest.raises(ValueError, match="round:0 to round:28"):
        curtain_system_by_face(project(DRUM), "d", ["side:0"])


def test_a_plan_click_by_a_drums_side_picks_its_facet_there():
    """Curtain System, Curtain Panel and Door Panel pick a drum's facet by a click near its
    curved side: just east of the axis is round:0, due north (a quarter of 29) round:7; inside
    the drum, away from its side, nothing; the drum's square outline is no face."""
    from tetragon.placing import form_face_at, system_cell_at

    east = form_face_at([DRUM], (14030, 10010), 100)
    assert east[0]["id"] == "d" and east[1] == "round:0"
    assert form_face_at([DRUM], (10000, 13980), 100)[1] == "round:7"
    assert form_face_at([DRUM], (10000, 10000), 100) is None
    assert form_face_at([DRUM], (14000, 14000), 100) is None  # the outline's corner
    from tetragon.placing import curtain_system_by_face

    system = curtain_system_by_face(project(DRUM), "d", ["round"])
    found = system_cell_at([DRUM, system], (10000, 13980), 100)
    assert found is not None and found[2] == "round:7" and found[3] == 0
