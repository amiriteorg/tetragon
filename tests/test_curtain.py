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
