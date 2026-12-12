"""The workbench's Drain and Door Panel tools' placing (placing.floor_under, floor_drained,
curtain_bay_at, door_panel_toggled)."""

import pytest

from tetragon import placing

ROOM = {"id": "bath", "kind": "slab", "storey": "g", "thickness_mm": 200,
        "outline": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]],
        "openings": [[[2500, 1500], [2900, 1500], [2900, 1900], [2500, 1900]]]}  # fmt: skip
HALL = {**ROOM, "id": "hall", "outline": [[-5000, -5000], [9000, -5000], [9000, 9000], [-5000, 9000]],
        "openings": []}  # fmt: skip
GRID = {"u_spacing_mm": 1500, "v_spacing_mm": 1500, "mullion_width_mm": 60, "panel_mm": 24}
CW = {"id": "cw", "kind": "wall", "storey": "g", "start": [0, 0], "end": [6000, 0],
      "height_mm": 3000, "thickness_mm": 150, "curtain": GRID}  # fmt: skip


def test_the_floor_under_a_click_is_the_smallest_not_through_its_openings():
    assert placing.floor_under([HALL, ROOM], (1000, 1000), "g")["id"] == "bath"
    assert placing.floor_under([HALL, ROOM], (2700, 1700), "g")["id"] == "hall"  # in its hole
    assert placing.floor_under([ROOM], (5000, 5000), "g") is None
    assert placing.floor_under([ROOM], (1000, 1000), "first") is None


def test_a_click_sets_the_drain_and_a_click_on_it_takes_it_away():
    drained = placing.floor_drained(ROOM, (2000.04, 1000), 25)
    assert drained["drain"] == {"point": [2000.0, 1000.0], "depth_mm": 25.0}
    assert "drain" not in placing.floor_drained(drained, (2100, 1000))
    # A click elsewhere on it adds another; a click on one takes that one away.
    two = placing.floor_drained(drained, (700, 1000), 15)
    assert "drain" not in two and [d["point"] for d in two["drains"]] == [[2000.0, 1000.0],
                                                                          [700.0, 1000.0]]  # fmt: skip
    back = placing.floor_drained(two, (2050, 1000))
    assert "drains" not in back and back["drain"] == {"point": [700.0, 1000.0], "depth_mm": 15.0}
    layered = {**ROOM, "layers": [{"material": "Concrete", "thickness_mm": 150},
                                  {"material": "Screed", "thickness_mm": 50}]}  # fmt: skip
    with pytest.raises(ValueError, match="^A drain's fall .* top layer"):
        placing.floor_drained(layered, (1000, 1000), 60)
    with pytest.raises(ValueError, match="^drain.depth_mm: Input should be less than"):
        placing.floor_drained(ROOM, (1000, 1000), 200)


def test_a_click_on_a_curtain_wall_finds_its_bay_and_toggles_its_door():
    assert placing.curtain_bay_at([CW], (2000, 40), 50, "g") == (CW, 1)
    assert placing.curtain_bay_at([CW], (5999, -60), 50, "g") == (CW, 3)
    assert placing.curtain_bay_at([CW], (2000, 900), 50, "g") is None
    door = placing.door_panel_toggled(CW, 1, leaves=2)
    assert door["curtain"]["doors"] == [{"bay": 1, "leaves": 2, "hinge": "left", "swing": "out"}]
    assert "doors" not in placing.door_panel_toggled(door, 1)["curtain"]
    narrow = {**CW, "curtain": {**GRID, "u_spacing_mm": 600}}
    with pytest.raises(ValueError, match="too narrow"):
        placing.door_panel_toggled(narrow, 0, leaves=2)


def test_modify_sub_elements_stands_a_corner_at_its_elevation_and_back():
    """Revit's Modify Sub Elements (placing.floor_corner_at, floor_corner_raised): a click near
    a floor's corner finds it; its elevation warps the floor; 0 makes it flat again."""
    assert placing.floor_corner_at([HALL, ROOM], (2990, 2010), "g", 50) == (ROOM, 2)
    assert placing.floor_corner_at([ROOM], (1500, 1000), "g", 50) is None
    assert placing.floor_corner_at([ROOM], (2990, 2010), "first", 50) is None
    raised = placing.floor_corner_raised(ROOM, 2, 150)
    assert raised["vertex_offsets_mm"] == [0.0, 0.0, 150.0, 0.0]
    assert "vertex_offsets_mm" not in placing.floor_corner_raised(raised, 2, 0)
    with pytest.raises(ValueError, match="Defines Slope"):
        placing.floor_corner_raised({**ROOM, "slope": {"edge": 0, "slope_pct": 2}}, 2, 150)
    with pytest.raises(ValueError, match="drains"):
        placing.floor_corner_raised({**ROOM, "drain": {"point": [1000, 1000]}}, 2, 150)
    with pytest.raises(ValueError, match="no corner 9"):
        placing.floor_corner_raised(ROOM, 9, 150)
