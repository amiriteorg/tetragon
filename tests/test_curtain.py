"""Revit's curtain walls (tetragon.curtain): glass panels between mullions."""

import pytest
from pydantic import ValidationError

from tetragon import curtain, placing
from tetragon.models import Project
from tetragon.render_mesh import material_role

GRID = {"u_spacing_mm": 1500, "v_spacing_mm": 1500, "mullion_width_mm": 60, "panel_mm": 24}
WALL = {"kind": "wall", "id": "cw", "storey": "g", "start": [0, 0], "end": [4000, 0],
        "height_mm": 3000, "thickness_mm": 150, "curtain": GRID}  # fmt: skip


def test_equal_bays_no_wider_than_the_spacing_with_mullions_round_and_between():
    assert curtain.divisions(4000, 1500) == pytest.approx([0, 4000 / 3, 8000 / 3, 4000])
    parts = curtain.layout(WALL)
    assert len(parts["panels"]) == 3 * 2  # 3 bays, 2 rows
    # 4 full-height verticals, and 3 horizontals in each of the 3 bays.
    assert len(parts["mullions"]) == 4 + 3 * 3
    first = parts["panels"][0]
    assert first == pytest.approx((60, 4000 / 3 - 30, 60, 1500 - 30))
    assert parts["mullions"][0] == pytest.approx((0, 60, 0, 3000))  # the edge held inside
    roles = [material_role(WALL, i, 6 + 13) for i in range(19)]
    assert roles == ["glass"] * 6 + ["metal"] * 13


def test_a_curtain_wall_is_straight_without_layers_or_openings(project_data):
    wall = {**project_data["elements"][0], "thickness_mm": 150, "curtain": GRID}
    Project.model_validate({**project_data, "elements": [wall]})
    with pytest.raises(ValidationError, match="runs straight"):
        Project.model_validate({**project_data, "elements": [{**wall, "arc_mm": 500}]})
    with pytest.raises(ValidationError, match="takes no doors or windows"):
        Project.model_validate({**project_data, "elements": [wall, project_data["elements"][1]]})
    with pytest.raises(ValidationError, match="thinner"):
        Project.model_validate({**project_data, "elements": [{**wall, "thickness_mm": 20}]})


def test_the_wall_tool_offers_curtain_wall_types():
    names = [name for name, _, _ in placing.built_in_types("wall")]
    assert "Curtain Wall - Storefront 1500 mm" in names
    template = placing.built_in_record("wall", "builtin:Curtain Wall - Storefront 1500 mm")
    record = placing.wall([], (0, 0), (4500, 0), "g", template, 3000)
    assert record["curtain"]["u_spacing_mm"] == 1500 and record["thickness_mm"] == 150


def test_a_door_panel_opens_its_bay_from_the_floor_to_the_head_mullion():
    """Revit's curtain wall door panel: bay 1's glass and horizontal mullions give way, below
    the head (the first grid line at 2000 or above, here the top), to a two-leaf glazed door
    whose glass counts with the panels (glass) and frames with the mullions (metal)."""
    wall = {**WALL, "curtain": {**GRID, "doors": [{"bay": 1, "leaves": 2}]}}
    parts = curtain.layout(wall)
    (door,) = parts["doors"]
    assert door["bay"] == 1 and door["z1"] == pytest.approx(3000 - 60)  # under the top mullion
    assert (door["x0"], door["x1"]) == pytest.approx((4000 / 3 + 30, 8000 / 3 - 30))
    assert len(parts["panels"]) == 2 * 2 + 2  # two bays' panels, then the two leaves' glass
    assert len(parts["mullions"]) == 4 + 3 * 2 + 1 + 8  # bay 1 keeps its head; 2 leaf frames
    assert parts["frames"] == 8
    count = len(parts["panels"]) + len(parts["mullions"])
    roles = [material_role(wall, i, count) for i in range(count)]
    assert roles == ["glass"] * 6 + ["metal"] * 19
    (spec,) = curtain.door_specs(wall)
    assert spec["width_mm"] == pytest.approx(door["x1"] - door["x0"]) and spec["leaves"] == 2


def test_a_door_panel_sits_in_a_bay_the_wall_has_and_fits_it(project_data):
    wall = {**project_data["elements"][0], "thickness_mm": 150,
            "curtain": {**GRID, "doors": [{"bay": 0}]}}  # fmt: skip
    Project.model_validate({**project_data, "elements": [wall]})
    bays = curtain.bays(wall)
    with pytest.raises(ValidationError, match="one of its"):
        Project.model_validate({**project_data, "elements": [
            {**wall, "curtain": {**GRID, "doors": [{"bay": bays}]}}]})  # fmt: skip
    with pytest.raises(ValidationError, match="one door panel"):
        Project.model_validate({**project_data, "elements": [
            {**wall, "curtain": {**GRID, "doors": [{"bay": 0}, {"bay": 0}]}}]})  # fmt: skip
    narrow = {**wall, "curtain": {**GRID, "u_spacing_mm": 600, "mullion_width_mm": 60,
                                  "doors": [{"bay": 0, "leaves": 2}]}}  # fmt: skip
    with pytest.raises(ValidationError, match="too narrow"):
        Project.model_validate({**project_data, "elements": [narrow]})
    plain = Project.model_validate({**project_data, "elements": [{**wall, "curtain": GRID}]})
    assert "doors" not in plain.model_dump(mode="json")["elements"][0]["curtain"]


def test_solid_and_empty_panels_take_their_cells_and_glass_the_rest():
    """Revit's System Panel Solid and Empty System Panel (models.CurtainPanel): a whole bay made
    solid, one cell of another emptied; the rest stay glass and the mullions stay."""
    from tetragon import placing

    plain = curtain.layout(WALL)
    bays, rows = curtain.bays(WALL), len(plain["panels"]) // curtain.bays(WALL)
    record = placing.curtain_panel_set(WALL, 0, "solid")
    record = placing.curtain_panel_set(record, 1, "empty", row=0)
    assert record["curtain"]["panels"] == [{"bay": 0, "panel": "solid"},
                                           {"bay": 1, "row": 0, "panel": "empty"}]  # fmt: skip
    parts = curtain.layout(record)
    assert len(parts["solid"]) == rows  # bay 0, every row
    assert len(parts["panels"]) == bays * rows - rows - 1  # less bay 0 and the emptied cell
    assert parts["mullions"] == plain["mullions"]
    # A cell's own type beside its bay's; Glass takes the bay's back.
    mixed = placing.curtain_panel_set(record, 0, "empty", row=1)
    assert len(curtain.layout(mixed)["solid"]) == rows - 1
    glass = placing.curtain_panel_set(mixed, 0, "glass")
    assert glass["curtain"]["panels"] == [{"bay": 1, "row": 0, "panel": "empty"}]


def test_curtain_panels_are_refused_where_they_cant_be():
    from tetragon import placing

    with pytest.raises(ValueError, match="bays 0 to"):
        placing.curtain_panel_set(WALL, 9, "solid")
    door = {**WALL, "curtain": {**GRID, "doors": [{"bay": 1}]}}
    with pytest.raises(ValueError, match="door's"):
        placing.curtain_panel_set(door, 1, "solid")
    with pytest.raises(ValueError, match="no curtain wall"):
        placing.curtain_panel_set({**WALL, "curtain": None}, 0, "solid")


def test_grid_lines_placed_by_hand_set_its_bays_and_rows(project_data):
    """Revit's Curtain Grid on a type whose Layout is None: lines at 1000 and 3200 along the
    4000 wall and at 900 up it give bays 1000, 2200 and 800 and rows 900 and 2100; a door
    panel takes its own bay's width. Lines out of order, past the wall's end or closer than
    three mullions are refused, and a curtain system's grid takes none."""
    lines = {**GRID, "u_lines_mm": [1000, 3200], "v_lines_mm": [900]}
    wall = {**WALL, "curtain": lines}
    assert curtain.u_lines(wall) == [0, 1000, 3200, 4000] and curtain.v_lines(wall) == [
        0,
        900,
        3000,
    ]
    assert curtain.bays(wall) == 3
    parts = curtain.layout(wall)
    assert len(parts["panels"]) == 3 * 2
    assert parts["panels"][0] == pytest.approx((60, 970, 60, 870))
    assert parts["panels"][3] == pytest.approx((1030, 3170, 930, 2940))
    storey = project_data["storeys"][0]["id"]
    door = {**wall, "storey": storey, "curtain": {**lines, "v_lines_mm": [2100],
                                                  "doors": [{"bay": 1, "leaves": 2}]}}  # fmt: skip
    Project.model_validate({**project_data, "elements": [door]})
    assert curtain.door_head(door) == 2100
    narrow = {**door, "curtain": {**door["curtain"], "doors": [{"bay": 2, "leaves": 2}]}}
    for broken, message in (
        ({"u_lines_mm": [3200, 1000]}, "in order"),
        ({"u_lines_mm": [1000, 4000]}, "past the wall's length"),
        ({"v_lines_mm": [100]}, "a third of a bay"),
    ):
        with pytest.raises(ValidationError, match=message):
            Project.model_validate({**project_data, "elements": [
                {**wall, "storey": storey, "curtain": {**lines, **broken}}]})  # fmt: skip
    with pytest.raises(ValidationError, match="too narrow"):
        Project.model_validate({**project_data, "elements": [narrow]})
    from tetragon.models import CurtainSystem

    with pytest.raises(ValidationError, match="curtain wall's"):
        CurtainSystem.model_validate({"id": "cs", "storey": storey, "host": "f",
                                      "faces": ["top"], "grid": lines})  # fmt: skip


def test_fixed_distance_and_fixed_number_layouts(project_data):
    """Revit's curtain type Layout: Fixed Distance lays bays of the spacing from the start,
    the remainder last (4000 at 1500: 1500, 1500, 1000); Fixed Number divides into that many
    equal bays (v_number 3: rows of 1000). A remainder too narrow for its mullions, a Fixed
    Number without its number, lines with a layout, or a layout on a curtain system are
    refused."""
    storey = project_data["storeys"][0]["id"]
    grid = {**GRID, "u_layout": "fixed_distance", "v_layout": "fixed_number", "v_number": 3}
    wall = {**WALL, "storey": storey, "curtain": grid}
    assert curtain.u_lines(wall) == [0, 1500, 3000, 4000]
    assert curtain.v_lines(wall) == [0, 1000, 2000, 3000]
    assert len(curtain.layout(wall)["panels"]) == 3 * 3
    Project.model_validate({**project_data, "elements": [wall]})
    assert curtain.grid_lines(4500, 1500, "fixed_distance") == [0, 1500, 3000, 4500]
    for broken, message in (
        ({"u_spacing_mm": 1990}, "a third of a bay"),  # 4000 = 1990 + 1990 + 20
        ({"v_number": None}, "Fixed Number layout gives v_number"),
        ({"u_lines_mm": [1000]}, "without a layout"),
    ):
        with pytest.raises(ValidationError, match=message):
            Project.model_validate({**project_data, "elements": [
                {**wall, "curtain": {**grid, **broken}}]})  # fmt: skip
    from tetragon.models import CurtainSystem

    with pytest.raises(ValidationError, match="other layouts"):
        CurtainSystem.model_validate({"id": "cs", "storey": storey, "host": "f",
                                      "faces": ["top"], "grid": {**GRID, "v_layout": "fixed_number",
                                                                 "v_number": 2}})  # fmt: skip


def test_a_click_picks_the_bay_the_grid_lines_bound():
    """Curtain Panel and Door Panel pick a bay by the wall's own grid lines: lines at 1000 and
    3200 put x = 3000 in bay 1 and x = 3500 in bay 2, not equal thirds of the wall."""
    wall = {**WALL, "curtain": {**GRID, "u_lines_mm": [1000, 3200]}}
    picked = [placing.curtain_bay_at([wall], (x, 0), 50)[1] for x in (500, 3000, 3500)]
    assert picked == [0, 1, 2]
    assert placing.curtain_bay_span(wall, 1) == (1000, 3200)


def test_curtain_grid_places_and_removes_grid_lines(project_data):
    """Revit's Curtain Grid (placing.curtain_grid_line): a line at 2000 on the spaced 4000 wall
    (equal thirds) keeps its layout's lines and adds it; removing the one nearest 1300 takes
    the line at 1333.3 away; a line on another, outside the wall, or too close to its
    neighbours is refused, as is one on a plain wall."""
    storey = project_data["storeys"][0]["id"]
    wall = {**WALL, "storey": storey}
    added = placing.curtain_grid_line(wall, 2000)
    assert added["curtain"]["u_lines_mm"] == [1333.3, 2000, 2666.7]
    removed = placing.curtain_grid_line(added, 1300, remove=True)
    assert removed["curtain"]["u_lines_mm"] == [2000, 2666.7]
    Project.model_validate({**project_data, "elements": [removed]})
    fixed = {**wall, "curtain": {**GRID, "v_layout": "fixed_number", "v_number": 3}}
    up = placing.curtain_grid_line(fixed, 2500, "v")
    assert up["curtain"]["v_lines_mm"] == [1000, 2000, 2500] and "v_layout" not in up["curtain"]
    for args, kwargs, message in (
        ((added, 2000), {}, "already"),
        ((added, 4500), {}, "inside the wall"),
        ((added, 2100), {}, "a third of a bay"),
        ((added, 3500), {"remove": True}, "No grid line within"),
        (({**wall, "curtain": None}, 2000), {}, "not a curtain wall"),
    ):
        with pytest.raises(ValueError, match=message):
            placing.curtain_grid_line(*args, **kwargs)


def test_a_curtain_wall_takes_round_mullions(project_data):
    """Revit's Circular Mullion: mullion_profile "circular" is left out when rectangular, and
    needs panels thinner than its bars."""
    storey = project_data["storeys"][0]["id"]
    wall = {**WALL, "storey": storey, "curtain": {**GRID, "mullion_profile": "circular"}}
    saved = Project.model_validate({**project_data, "elements": [wall]}).model_dump(mode="json")
    assert saved["elements"][0]["curtain"]["mullion_profile"] == "circular"
    plain = Project.model_validate({**project_data, "elements": [{**WALL, "storey": storey}]})
    assert "mullion_profile" not in plain.model_dump(mode="json")["elements"][0]["curtain"]
    thick = {**wall, "curtain": {**GRID, "mullion_profile": "circular", "panel_mm": 60}}
    with pytest.raises(ValidationError, match="thinner than its round mullions"):
        Project.model_validate({**project_data, "elements": [thick]})


def test_quad_corner_mullions_stand_where_two_quad_curtain_walls_meet():
    """Revit's Quad Corner Mullion: walls a and b meet at (4000, 0); with corner_mullion "quad"
    on both, each loses its edge mullion there, its panels stopping 75 short of the corner,
    and a (sorting first) builds the 150 square post; b builds none; straight on, or with a
    wall without the setting, there is no corner."""
    quad = {**GRID, "corner_mullion": "quad"}
    a = {**WALL, "id": "a", "curtain": quad}
    b = {**WALL, "id": "b", "start": [4000, 0], "end": [4000, 3000], "curtain": quad}
    corners = curtain.curtain_corners(a, [a, b])
    assert (corners["start"], corners["end"]) == (0.0, 75)
    square = [(3925, -75), (4075, -75), (4075, 75), (3925, 75)]
    assert [end for end, _ in corners["build"]] == ["end"]
    assert sorted(corners["build"][0][1]) == [pytest.approx(p) for p in sorted(square)]
    assert curtain.curtain_corners(b, [a, b]) == {"start": 75, "end": 0.0, "build": []}
    parts = curtain.layout(a, curtain.curtain_corners(a, [a, b]))
    assert max(p[1] for p in parts["panels"]) == pytest.approx(4000 - 75)
    assert all(m[1] < 4000 - 1 for m in parts["mullions"])  # no edge mullion at the corner
    assert parts["posts"] == [corners["build"][0][1]]
    assert len(parts["panels"]) == len(curtain.layout(a)["panels"])  # the render roles hold
    on = {**WALL, "id": "c", "start": [4000, 0], "end": [8000, 0], "curtain": quad}
    plain = {**b, "curtain": GRID}
    for others in ([a, on], [a, plain]):
        assert curtain.curtain_corners(a, others)["end"] == 0.0
    # Without quad on both: an L, a keeping its edge mullion and b stopping at a's face.
    assert curtain.curtain_corners(plain, [a, plain]) == {"start": 75, "end": 0.0, "build": []}
    assert curtain.curtain_corners({**a, "curtain": GRID}, [plain])["end"] == 0.0


def _area(outline):
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1)
                   in zip(outline, outline[1:] + outline[:1], strict=True))) / 2  # fmt: skip


def test_l_and_trapezoid_corner_mullions_where_two_curtain_walls_meet():
    """Revit's L and Trapezoid Corner Mullions on the square corner of walls a (along x) and b
    (along y) at (4000, 0), both 150 thick. The L's legs run 300 along each wall, the panels
    meeting their ends; the trapezoid's sides stand square to each wall 150 from the corner
    (the thickness, its Center Width left out), its outer and inner faces parallel. A leg too
    short to clear the joint grows to 1 mm past it; different corner types meet as an L."""

    def pair(kind, size=None):
        grid = {**GRID, "corner_mullion": kind, "corner_mullion_mm": size}
        a = {**WALL, "id": "a", "curtain": grid}
        b = {**WALL, "id": "b", "start": [4000, 0], "end": [4000, 3000], "curtain": grid}
        return a, b, curtain.curtain_corners(a, [a, b]), curtain.curtain_corners(b, [a, b])

    a, b, ca, cb = pair("l", 300)
    assert ca["end"] == 300 and cb["start"] == 300 and cb["build"] == []
    leg = ca["build"][0][1]
    # The L in a's frame: outer corner, a's leg end (outer, inner), the inner joint, b's leg.
    assert leg == [pytest.approx(p) for p in [(4075, -75), (3700, -75), (3700, 75), (3925, 75),
                                               (3925, 300), (4075, 300)]]  # fmt: skip
    assert _area(leg) == pytest.approx(150 * 375 + 150 * 225)
    parts = curtain.layout(a, ca)
    assert max(p[1] for p in parts["panels"]) == pytest.approx(3700)
    *_, short, _ = pair("l", 20)
    assert short["end"] == pytest.approx(76)  # 1 mm past the inner face at 75

    _, _, ta, tb = pair("trapezoid")
    assert ta["end"] == pytest.approx(150) and tb["start"] == pytest.approx(150)
    trap = ta["build"][0][1]
    assert trap == [pytest.approx(p) for p in [(3850, -75), (3850, 75), (3925, 150),
                                               (4075, 150)]]  # fmt: skip
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = trap
    assert (x1 - x2) * (y0 - y3) - (y1 - y2) * (x0 - x3) == pytest.approx(0)  # parallel faces
    *_, wide, _ = pair("trapezoid", 300)
    assert wide["end"] == pytest.approx(300 / 2**0.5)  # the Center Width across the middle

    mixed_b = {**b, "curtain": {**GRID, "corner_mullion": "quad"}}
    a = {**a, "curtain": {**GRID, "corner_mullion": "l"}}
    assert curtain.curtain_corners(a, [a, mixed_b]) == {"start": 0.0, "end": 0.0, "build": []}


def test_corner_mullion_size_is_left_out_unless_set(project_data):
    storey = project_data["storeys"][0]["id"]
    grid = {**GRID, "corner_mullion": "trapezoid"}
    wall = {**WALL, "storey": storey, "curtain": grid}
    saved = Project.model_validate({**project_data, "elements": [wall]}).model_dump(mode="json")
    assert "corner_mullion_mm" not in saved["elements"][0]["curtain"]
    wall["curtain"] = {**grid, "corner_mullion_mm": 250}
    saved = Project.model_validate({**project_data, "elements": [wall]}).model_dump(mode="json")
    assert saved["elements"][0]["curtain"]["corner_mullion_mm"] == 250
    wall["curtain"] = {**grid, "corner_mullion": "x"}
    with pytest.raises(ValidationError):
        Project.model_validate({**project_data, "elements": [wall]})


def test_v_corner_mullion_legs_square_to_each_wall_meet_on_the_inside():
    """Revit's V Corner Mullion on the square corner of a and b at (4000, 0), both 150 thick
    with 60 mullions: a leg 60 thick square to each wall across its end, centred on the inner
    joint's line (75 in from the corner), the two meeting in a V pointing inside; each wall's
    panels meet its leg's far side, 105 from the corner; the legs reach the outside faces."""
    grid = {**GRID, "corner_mullion": "v"}
    a = {**WALL, "id": "a", "curtain": grid}
    b = {**WALL, "id": "b", "start": [4000, 0], "end": [4000, 3000], "curtain": grid}
    ca, cb = curtain.curtain_corners(a, [a, b]), curtain.curtain_corners(b, [a, b])
    assert ca["end"] == pytest.approx(105) and cb["start"] == pytest.approx(105)
    v = ca["build"][0][1]
    # In a's frame (a ends at x 4000, b runs to +y): the V's point, a's leg out to y -75, the
    # notch towards the corner, b's leg out to x 4075.
    expected = [(3895, 105), (3895, -75), (3955, -75), (3955, 45), (4075, 45), (4075, 105)]
    assert v == [pytest.approx(p) for p in expected]
    assert _area(v) == pytest.approx(60 * 180 + 60 * 120)
    parts = curtain.layout(a, ca)
    assert max(p[1] for p in parts["panels"]) == pytest.approx(4000 - 105)
    long = curtain.curtain_corners({**a, "curtain": {**grid, "corner_mullion_mm": 250}}, [b])
    assert min(y for _, y in long["build"][0][1]) == pytest.approx(75 - 250)
