"""Revit's selection: a box dragged left to right takes what lies wholly inside it, right to
left what it touches; Ctrl adds, Shift takes out; Tab steps through what lies under the cursor
and a wall's chain; Filter narrows a selection by category; Properties narrows a mixed one."""

from tetragon import placing, properties, ribbon, view_tools

# Screen outlines: a wall's rectangle, a window's two jambs, a floor's outline.
OUTLINES = {
    "wall": [[(100, 100), (500, 100), (500, 130), (100, 130), (100, 100)]],
    "window": [[(200, 100), (200, 130)], [(300, 100), (300, 130)]],
    "floor": [[(0, 0), (1000, 0), (1000, 800), (0, 800), (0, 0)]],
}


def test_a_box_left_to_right_is_a_window_right_to_left_a_crossing():
    assert view_tools.drag_mode((10, 50), (400, 0)) == "window"
    assert view_tools.drag_mode((400, 50), (10, 90)) == "crossing"
    # A window takes what lies wholly inside it: the window's jambs, not the wall past it.
    assert view_tools.boxed(OUTLINES, (150, 90), (350, 140)) == ["window"]
    assert view_tools.boxed(OUTLINES, (90, 90), (510, 140)) == ["wall", "window"]
    # A crossing takes what it touches: the wall it cuts across, the window, and the floor
    # the box lies inside.
    assert view_tools.boxed(OUTLINES, (350, 140), (150, 90), crossing=True) == [
        "wall", "window", "floor"
    ]  # fmt: skip
    # Corners given either way round make the same box.
    assert view_tools.boxed(OUTLINES, (510, 140), (90, 90)) == ["wall", "window"]
    # A box crossing only the wall's long edges, no corner inside: crossing still takes it.
    assert "wall" in view_tools.boxed(OUTLINES, (250, 80), (260, 150), crossing=True)
    assert view_tools.boxed(OUTLINES, (2000, 2000), (2100, 2100), crossing=True) == []


def test_ctrl_adds_shift_takes_out_else_the_box_is_the_selection():
    assert view_tools.combined(["a", "b"], ["b", "c"]) == ["b", "c"]
    assert view_tools.combined(["a", "b"], ["b", "c"], "add") == ["a", "b", "c"]
    assert view_tools.combined(["a", "b"], ["b", "c"], "remove") == ["a"]


def test_tab_steps_through_the_nearest_then_its_wall_chain_then_whats_behind():
    walls = [
        {"kind": "wall", "id": "a", "storey": "g", "start": [0, 0], "end": [6000, 0]},
        {"kind": "wall", "id": "b", "storey": "g", "start": [6000, 0], "end": [6000, 4000]},
        {"kind": "wall", "id": "c", "storey": "g", "start": [6000, 4000], "end": [0, 4000]},
        {"kind": "wall", "id": "free", "storey": "g", "start": [9000, 0], "end": [9000, 900]},
        {"kind": "wall", "id": "up", "storey": "f", "start": [0, 0], "end": [6000, 0]},
    ]  # fmt: skip
    assert placing.wall_chain(walls, walls[1]) == ["b", "a", "c"]
    assert placing.wall_chain(walls, walls[3]) == ["free"]
    chains = {"a": placing.wall_chain(walls, walls[0])}
    assert view_tools.tab_groups(["a", "slab"], chains) == [["a"], ["a", "b", "c"], ["slab"]]
    # A wall with no other wall joined: its chain is itself, not a second step.
    assert view_tools.tab_groups(["free", "slab"], {"free": ["free"]}) == [["free"], ["slab"]]


def test_filter_lists_the_selections_categories_and_keeps_those_ticked():
    elements = [
        {"kind": "window", "id": "w1"}, {"kind": "wall", "id": "a"},
        {"kind": "window", "id": "w2"}, {"kind": "door", "id": "d"},
    ]  # fmt: skip
    rows = view_tools.filter_rows(elements, ["w1", "a", "w2", "d"])
    assert rows == [("wall", "Walls", 1), ("window", "Windows", 2), ("door", "Doors", 1)]
    assert view_tools.filtered(elements, ["w1", "a", "w2"], ["window"]) == ["w1", "w2"]
    # Properties' drop-down for the same selection: Common, then each category.
    assert properties.category_choices(elements) == [
        ("Common (4)", None), ("Walls (1)", "wall"), ("Windows (2)", "window"),
        ("Doors (1)", "door"),
    ]  # fmt: skip


def test_the_select_panel_offers_filter_select_previous_and_visible_in_view():
    panels = {(t, p): b for t, ps in ribbon.RIBBON for p, b in ps}
    commands = [b[0] for b in panels["Modify", "Select"]]
    assert commands == ["Tetragon_Modify", "Tetragon_SelectAllInstances", "Tetragon_Filter",
                        "Tetragon_SelectPrevious"]  # fmt: skip
    assert ribbon.MENUS["Tetragon_SelectAllInstances"] == (
        "Tetragon_SelectAllInstances", "Tetragon_SelectAllVisible"
    )  # fmt: skip
    keys = {name: keys for _, name, keys, _ in view_tools.SHORTCUTS}
    assert keys["Select Previous"] == "Ctrl+Left"
