import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tetragon import view_tools, workbench
from tetragon.element_fields import same_type
from tetragon.models import Project


def elements(project_data):
    project_data["elements"] += [
        dict(project_data["elements"][1], id="window2", offset_mm=3000),
        dict(project_data["elements"][1], id="wide", offset_mm=4300, width_mm=1400),
        dict(project_data["elements"][1], id="brand", offset_mm=200, width_mm=600,
             family="danish-casement"),
        dict(project_data["elements"][1], id="brand2", offset_mm=2400, width_mm=500,
             family="danish-casement"),
    ]  # fmt: skip
    return Project.model_validate(project_data).model_dump(mode="json")["elements"]


def test_module_imports_without_pydantic(tmp_path):
    code = (
        "import sys; import tetragon.view_tools, tetragon.schedules; "
        "bad = {'pydantic', 'httpx', 'PySide', 'PySide6', 'mcp'} & set(sys.modules); "
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True, cwd=tmp_path)


def test_shortcuts_are_revits_two_letter_keys_each_once():
    keys = [keys for _, _, keys, _ in view_tools.SHORTCUTS if keys]
    assert len(keys) == len(set(keys))
    # Two letters in sequence, except Revit's own modifier keys for editing.
    editing = {"Ctrl+O", "Ctrl+Z", "Ctrl+Y", "Ctrl+C", "Ctrl+V", "Del"}
    assert all(
        k in editing or (len(k.split(", ")) == 2 and k.replace(", ", "").isalpha()) for k in keys
    )
    assert editing <= set(keys)
    assert view_tools.keys_text("Z, F") == "ZF" and view_tools.keys_text("Ctrl+Z") == "Ctrl+Z"
    named = {name: keys for _, name, keys, _ in view_tools.SHORTCUTS}
    assert named["Zoom to Fit"] == "Z, F" and named["Visibility/Graphics"] == "V, V"
    assert named["Temporary Hide Element"] == "H, H"
    assert named["Reset Temporary Hide/Isolate"] == "H, R"
    assert named["Select All Instances"] == "S, A"
    assert named["Copy to Clipboard"] == "Ctrl+C" and named["Paste from Clipboard"] == "Ctrl+V"
    rows = view_tools.shortcut_rows()
    assert ("ZF", "Zoom to Fit", "Fit the model in the view") in rows
    assert set(view_tools.VISUAL_STYLES) <= {c for c, *_ in view_tools.SHORTCUTS}


def test_same_type_ignores_placement_identity_and_joins(project_data):
    wall, window, window2, wide, *_ = elements(project_data)
    assert same_type(window, window2)
    assert not same_type(window, wide)
    assert not same_type(window, wall)


def test_select_all_instances_follows_families_or_types(project_data):
    records = elements(project_data)
    assert view_tools.all_instances(records, ["window"]) == ["window", "window2"]
    # A family's instances differ in their own values, and still share its type.
    assert view_tools.all_instances(records, ["brand"]) == ["brand", "brand2"]
    assert view_tools.all_instances(records, ["wall", "wide"]) == ["wall", "wide"]


def test_temporary_hide_and_isolate_add_up_and_reset_shows_only_what_they_hid(project_data):
    records = elements(project_data)
    ids = [e["id"] for e in records]
    state = view_tools.TemporaryVisibility()
    assert not state.active and state.summary() == ""
    assert state.hide(ids, ["window"]) == ["window"]
    visible = [i for i in ids if i != "window"]
    assert state.isolate(visible, ["wall", "wide"]) == ["window2", "brand", "brand2"]
    assert state.summary() == "Temporary Hide/Isolate: 4 elements hidden. HR resets."
    state.forget(["brand2"])
    assert state.reset() == ["window", "window2", "brand"] and not state.active
    assert state.hide_categories(records, ids, view_tools.categories(records, ["wide"])) == [
        "window",
        "window2",
        "wide",
        "brand",
        "brand2",
    ]
    state.reset()
    assert state.isolate_categories(records, ids, ["window"]) == ["wall"]


def test_visibility_graphics_rows_show_each_category_state(project_data):
    records = elements(project_data)
    rows = view_tools.category_rows(records, {"wall", "window"})
    assert rows == [("wall", "Walls", 1, True), ("window", "Windows", 5, None)]
    assert view_tools.category_rows(records, set())[0] == ("wall", "Walls", 1, False)


def test_view_commands_register_with_revit_names_and_keys(monkeypatch):
    added = {}
    monkeypatch.setitem(
        sys.modules,
        "FreeCADGui",
        SimpleNamespace(addCommand=lambda name, command: added.__setitem__(name, command)),
    )
    names = workbench.register_view()
    assert names[-1] == "Tetragon_RevitNavigation"
    assert names[:-1] == [c for c, *_ in view_tools.SHORTCUTS]
    zoom = added["Tetragon_ZoomToFit"].GetResources()
    assert zoom["MenuText"] == "Zoom to Fit" and zoom["Accel"] == "Z, F"
    assert "Accel" not in added["Tetragon_Default3DView"].GetResources()
    assert added["Tetragon_RevitNavigation"].GetResources()["Checkable"] is True


def test_view_command_runs_through_the_view_panel(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "tetragon_studio", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "tetragon_view", SimpleNamespace(run=calls.append))
    workbench.ViewCommand("Tetragon_HideElement", "Temporary Hide Element", "H, H", "").Activated()
    assert calls == ["Tetragon_HideElement"]


def test_views_look_as_their_sheets_and_cut_as_revit(project_data):
    project_data["storeys"].append(
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}
    )
    project = Project.model_validate(project_data).model_dump(mode="json")
    plan = {"id": "p", "title": "First plan", "kind": "plan", "axis": "z", "position_mm": 4200}
    spec = view_tools.view_spec(plan, project)
    assert spec["title"] == "Floor Plan: First plan" and spec["level"] == "first"
    assert spec["direction"] == (0, 0, -1) and spec["style"] == "Shaded"
    assert spec["clips"] == [((0, 0, -1), -4200), ((0, 0, 1), 2999)]
    assert spec["cut"] == ((0, 0, -1), -4200)
    south = {"id": "s", "title": "South", "kind": "elevation", "axis": "y", "direction": -1}
    spec = view_tools.view_spec(south, project)
    assert spec["title"] == "Elevation: South" and spec["direction"] == (0, 1, 0)
    assert spec["clips"] == [] and spec["cut"] is None
    section = {"id": "a", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 2500}
    spec = view_tools.view_spec(section, project)
    # Looking toward -x, it keeps what lies beyond the cut: x <= 2500.
    assert spec["direction"] == (-1, 0, 0) and spec["clips"] == [((-1, 0, 0), -2500)]
    model = {"id": "m", "title": "Building model", "kind": "axonometric", "axis": "z"}
    assert view_tools.view_spec(model, project)["style"] == "Shaded"
    assert view_tools.default_3d_spec()["title"] == "{3D}"


def test_ribbon_buttons_are_registered_commands_with_icons(monkeypatch):
    from tetragon.ribbon import MENUS, RIBBON, commands

    added = {}
    monkeypatch.setitem(
        sys.modules,
        "FreeCADGui",
        SimpleNamespace(addCommand=lambda name, command: added.__setitem__(name, command)),
    )
    workbench.register()
    workbench.register_view()
    assert set(commands()) <= set(added), set(commands()) - set(added)
    # Revit's Paste is a split button: Paste from Clipboard, then the Aligned options.
    assert MENUS["Tetragon_Paste"][0] == "Tetragon_Paste"
    assert {"Tetragon_PasteAlignedLevels", "Tetragon_PasteAlignedCurrentView"} <= set(commands())
    icons = {button[2] for _, panels in RIBBON for _, buttons in panels for button in buttons}
    assert all((workbench.ICONS / f"{icon}.svg").is_file() for icon in icons)
    assert [tab for tab, _ in RIBBON] == ["Architecture", "Annotate", "View", "Modify", "Manage"]


def registered(monkeypatch):
    added = {}
    monkeypatch.setitem(
        sys.modules,
        "FreeCADGui",
        SimpleNamespace(addCommand=lambda name, command: added.__setitem__(name, command)),
    )
    workbench.register()
    workbench.register_view()
    return added


def test_ribbon_stacks_small_buttons_three_to_a_column_as_revit():
    from tetragon import ribbon

    large, small = ("A", "A", "a"), ("B", "B", "b", ribbon.SMALL)
    assert ribbon.size(large) == "large" and ribbon.size(small) == ribbon.SMALL
    laid = ribbon.columns([large, small, small, small, small, large, small])
    assert [(kind, len(stack)) for kind, stack in laid] == [
        ("large", 1),
        (ribbon.SMALL, 3),
        (ribbon.SMALL, 1),
        ("large", 1),
        (ribbon.SMALL, 1),
    ]
    panels = {(tab, panel): buttons for tab, panels in ribbon.RIBBON for panel, buttons in panels}
    for buttons in panels.values():
        assert all(len(b) == 3 or (len(b) == 4 and b[3] == ribbon.SMALL) for b in buttons)

    def shape(tab, panel):
        return [(kind, [b[0] for b in stack]) for kind, stack in ribbon.columns(panels[tab, panel])]

    # Revit's crowded panels: Modify's twelve tools in four columns of three, Temporary
    # Hide/Isolate in one, Paste large beside Copy to Clipboard and Match Type.
    modify = shape("Modify", "Modify")
    assert [kind for kind, _ in modify] == [ribbon.SMALL] * 4
    assert [len(stack) for _, stack in modify] == [3, 3, 3, 3]
    assert shape("View", "Temporary Hide/Isolate") == [
        (
            ribbon.SMALL,
            ["Tetragon_HideElement", "Tetragon_IsolateCategory", "Tetragon_ResetTemporary"],
        )
    ]
    assert shape("Modify", "Clipboard") == [
        ("large", ["Tetragon_Paste"]),
        (ribbon.SMALL, ["Tetragon_CopyToClipboard", "Tetragon_MatchType"]),
    ]
    assert shape("Architecture", "Build")[-1] == (
        ribbon.SMALL,
        ["Tetragon_DefinesSlope", "Tetragon_Gutter", "Tetragon_Sweep"],
    )
    # The primary tools stay large.
    for command in ("Tetragon_Wall", "Tetragon_Door", "Tetragon_Modify", "Tetragon_Properties"):
        assert all(
            ribbon.size(b) == "large" for bs in panels.values() for b in bs if b[0] == command
        )


# Drawn ahead for commands other changes add: none now.
ICONS_AHEAD = set()


def test_every_command_has_its_own_icon_in_freecads_menus(monkeypatch):
    from tetragon import ribbon

    added = registered(monkeypatch)
    pixmaps = {name: command.GetResources().get("Pixmap") for name, command in added.items()}
    assert all(pixmaps.values()), [name for name, path in pixmaps.items() if not path]
    assert all(Path(path).is_file() for path in pixmaps.values())
    # One icon per operation: no two commands share one, and a button shows its command's.
    names = {command: ribbon.icon(command) for command in added}
    assert len(set(names.values())) == len(names), sorted(names.values())
    for _, panels in ribbon.RIBBON:
        for _, buttons in panels:
            for command, _, icon, *_ in buttons:
                assert names[command] == icon
    assert pixmaps["Tetragon_ZoomToFit"].endswith("ribbon-zoom-fit.svg")
    assert pixmaps["Tetragon_Open"].endswith("Tetragon_Open.svg")
    # Every command icon in the folder is some command's, or drawn for one on its way.
    drawn = {
        path.stem
        for path in workbench.ICONS.glob("*.svg")
        if path.stem.startswith(("ribbon-", "Tetragon_"))
    }
    assert drawn - set(names.values()) == ICONS_AHEAD


def test_command_icons_keep_one_grid_ink_and_accent():
    """The set's rules: a 32 px grid, ink #000000 (the theme's text colour replaces it) and
    one accent, flat fills, nothing Qt's SVG Tiny renderer drops (gradients, filters, CSS)."""
    import xml.etree.ElementTree as ET

    allowed = {"svg", "g", "path", "circle", "rect"}
    for path in sorted(workbench.ICONS.glob("*.svg")):
        if not path.stem.startswith(("ribbon-", "Tetragon_")):
            continue
        text = path.read_text()
        root = ET.fromstring(text)
        assert root.get("viewBox") == "0 0 32 32", path.name
        tags = {element.tag.rpartition("}")[2] for element in root.iter()}
        assert tags <= allowed, (path.name, tags - allowed)
        colours = set(re.findall(r"#[0-9A-Fa-f]{3,6}\b", text))
        assert colours <= {"#000000", "#0070FF"}, (path.name, colours)
        assert "style" not in text and "url(" not in text, path.name


def test_menu_icons_take_the_themes_ink(monkeypatch, tmp_path):
    """FreeCAD draws a command's Pixmap as it is: Tetragon's go to FreeCAD's cache in the
    theme's text colour, as the ribbon's."""
    monkeypatch.setitem(
        sys.modules, "FreeCAD", SimpleNamespace(getUserCachePath=lambda: str(tmp_path))
    )
    monkeypatch.setitem(sys.modules, "tetragon_studio", SimpleNamespace(icon_ink=lambda: "#e8e8e8"))
    dark = Path(workbench.pixmap("Tetragon_Wall"))
    assert dark == tmp_path / "Tetragon" / "icons" / "e8e8e8" / "ribbon-wall.svg"
    text = dark.read_text()
    assert "#000000" not in text and "#e8e8e8" in text and "#0070FF" in text
    monkeypatch.setitem(sys.modules, "tetragon_studio", SimpleNamespace(icon_ink=lambda: "#202020"))
    light = Path(workbench.pixmap("Tetragon_Wall"))
    assert light.parent.name == "202020" and "#202020" in light.read_text()
    # A cache it can't write, or no theme to ask: the icon as drawn.
    monkeypatch.setitem(sys.modules, "tetragon_studio", SimpleNamespace())
    assert workbench.pixmap("Tetragon_Wall") == workbench.icon("ribbon-wall")


def test_revit_keys_get_priority_over_freecads_unless_the_user_chose(monkeypatch):
    stored = {"Tetragon_Tag": -5}

    class Group:
        def GetInts(self):
            return list(stored)

        def SetInt(self, name, value):
            stored[name] = value

    monkeypatch.setitem(sys.modules, "FreeCAD", SimpleNamespace(ParamGet=lambda path: Group()))
    workbench.prefer(["Tetragon_Tag", "Tetragon_Undo"])
    assert stored == {"Tetragon_Tag": -5, "Tetragon_Undo": workbench.SHORTCUT_PRIORITY}


def test_snap_marks_are_revits_square_triangle_cross_and_hourglass():
    square = view_tools.snap_glyph((100, 200), "endpoint", 10)
    assert square == [[(90, 190), (110, 190), (110, 210), (90, 210), (90, 190)]]
    assert view_tools.snap_glyph((0, 0), "midpoint", 5) == [[(-5, -5), (5, -5), (0, 5), (-5, -5)]]
    assert view_tools.snap_glyph((0, 0), "intersection", 5) == [
        [(-5, -5), (5, 5)],
        [(-5, 5), (5, -5)],
    ]
    hourglass = [[(-5, 5), (5, 5), (-5, -5), (5, -5), (-5, 5)]]
    for on in ("on wall", "on grid"):
        assert view_tools.snap_glyph((0, 0), on, 5) == hourglass
    assert view_tools.snap_glyph((0, 0), "90°", 5) == []
    assert view_tools.snap_glyph((0, 0), "increment", 5) == []


def test_a_click_in_a_plan_selects_the_nearest_line_then_a_rooms_tag():
    project = {
        "grids": [{"id": "grid_1", "name": "A", "start": [0, -2000], "end": [0, 8000]}],
        "room_separators": [
            {"id": "separator_1", "storey": "ground", "start": [0, 3500], "end": [4200, 3500]},
            {"id": "separator_2", "storey": "first", "start": [0, 3000], "end": [4200, 3000]},
        ],
        "rooms": [
            {"id": "room_1", "name": "Living room", "storey": "ground",
             "outline": [[100, 100], [4100, 100], [4100, 3400], [100, 3400]]},
            {"id": "room_2", "name": "Study", "storey": "ground", "label_position": [2100, 4200],
             "outline": [[100, 3600], [4100, 3600], [4100, 4900], [100, 4900]]},
        ],
    }  # fmt: skip
    at = lambda point, level="ground": view_tools.datum_at(project, level, point, 50)  # noqa: E731
    assert at((2100, 3530)) == ("room_separator", project["room_separators"][0])
    assert at((30, 1000)) == ("grid", project["grids"][0])
    assert at((20, 3510))[0] == "room_separator"  # nearer the line than the grid
    # A room by its tag: its label point, or else its outline's middle; within twice as far.
    assert at((2150, 4260)) == ("room", project["rooms"][1])
    assert at((2100, 1750)) == ("room", project["rooms"][0])
    assert at((2100, 1900)) is None
    # Another level's separators aren't in this plan; grids are in every plan.
    assert at((2100, 3020)) is None
    assert at((2100, 3020), "first")[0] == "room_separator"
    assert at((30, 1000), "first")[0] == "grid"
    assert view_tools.datum_name("grid", project["grids"][0]) == "Grid A"
    assert view_tools.datum_name("room", project["rooms"][1]) == "Study"
    assert (
        view_tools.datum_name("room_separator", project["room_separators"][0]) == "Room separator"
    )
    assert view_tools.datum_lines("grid", project["grids"][0]) == [[(0, -2000), (0, 8000)]]
    square = [(100, 3600), (4100, 3600), (4100, 4900), (100, 4900), (100, 3600)]
    assert view_tools.datum_lines("room", project["rooms"][1]) == [square]


def test_a_selection_box_stands_clear_of_the_selection_and_clips_to_its_inside():
    boxes = [(0, 0, 0, 1000, 200, 3000), (900, -500, 0, 1200, 100, 2500)]
    box = view_tools.section_box(boxes)
    assert box == [-300.0, -800.0, -300.0, 1500.0, 500.0, 3300.0]
    assert view_tools.section_box([]) is None
    planes = view_tools.section_box_planes(box)
    assert len(planes) == 6
    # Each plane keeps what its normal points to: a point inside is on the kept side of all.
    inside, outside = (600, 0, 1500), (1600, 0, 1500)

    def keeps(point):
        return all(
            sum(n * v for n, v in zip(normal, point, strict=True)) >= d for normal, d in planes
        )

    assert keeps(inside) and not keeps(outside)
    assert view_tools.section_box_planes(None) == []
    edges = view_tools.box_edges([0, 0, 0, 1, 2, 3])
    assert len(edges) == 12
    assert all(sum(a != b for a, b in zip(*edge, strict=True)) == 1 for edge in edges)


def rotated(rotation, vector):
    """A vector turned by a quaternion (x, y, z, w), as Coin's SbRotation turns it."""
    x, y, z, w = rotation
    vx, vy, vz = vector
    # v + 2w(u × v) + 2u × (u × v), u = (x, y, z)
    cx, cy, cz = y * vz - z * vy, z * vx - x * vz, x * vy - y * vx
    ux, uy, uz = y * cz - z * cy, z * cx - x * cz, x * cy - y * cx
    return (vx + 2 * (w * cx + ux), vy + 2 * (w * cy + uy), vz + 2 * (w * cz + uz))


def test_standard_views_look_along_their_direction_with_z_up():
    import math

    for direction, rotation in view_tools.STANDARD_VIEWS.items():
        assert math.isclose(math.hypot(*rotation), 1, abs_tol=1e-5), direction
        length = math.hypot(*direction)
        look = rotated(rotation, (0, 0, -1))  # a camera looks down its -z
        assert all(
            math.isclose(a, d / length, abs_tol=1e-5) for a, d in zip(look, direction, strict=True)
        ), (direction, look)
        up = rotated(rotation, (0, 1, 0))
        if direction == (0, 0, -1):
            assert math.isclose(up[1], 1, abs_tol=1e-6)  # a plan: north up
        else:
            assert up[2] > 0.5, (direction, up)  # +z up


def test_a_moved_grid_or_separator_moves_whole_and_a_room_by_its_tag():
    grid = {"id": "grid_1", "name": "A", "start": [0, -1500], "end": [0, 11500]}
    assert view_tools.datum_moved("grid", grid, 250, 0) == dict(
        grid, start=[250, -1500], end=[250, 11500]
    )
    separator = {"id": "s1", "storey": "ground", "start": [180, 3490], "end": [4150, 3490]}
    moved = view_tools.datum_moved("room_separator", separator, 0, -300.0004)
    assert moved["start"] == [180, 3190.0] and moved["end"] == [4150, 3190.0]
    assert separator["start"] == [180, 3490]  # the record itself is left as it was
    room = {
        "id": "r",
        "name": "Room 2",
        "storey": "ground",
        "outline": [[0, 0], [4000, 0], [4000, 2000], [0, 2000]],
    }
    # No tag position of its own: the tag moves from the outline's middle, the outline stays.
    tagged = view_tools.datum_moved("room", room, 600, 0)
    assert tagged["label_position"] == [2600, 1000] and tagged["outline"] == room["outline"]
    assert view_tools.datum_moved("room", tagged, 0, 100)["label_position"] == [2600, 1100]


def test_a_copied_grid_is_named_on_and_a_copied_separator_gets_an_id_of_its_own():
    grids = [
        {"id": "grid_1", "name": "A", "start": [0, -1500], "end": [0, 11500]},
        {"id": "grid_2", "name": "2", "start": [15820, -1500], "end": [15820, 11500]},
    ]
    separators = [{"id": "separator_1", "storey": "ground", "start": [0, 0], "end": [900, 0]}]
    project = {"grids": grids, "room_separators": separators}
    copy = view_tools.datum_copied(project, "grid", grids[1], -4000, 0)
    assert copy == {"id": "grid_3", "name": "3", "start": [11820, -1500], "end": [11820, 11500]}
    assert grids[1]["start"] == [15820, -1500]  # the original stays
    copy = view_tools.datum_copied(project, "room_separator", separators[0], 0, 500)
    assert copy == {"id": "separator_2", "storey": "ground", "start": [0, 500], "end": [900, 500]}
    room = {"id": "r", "name": "Hall", "storey": "ground", "outline": [[0, 0], [1, 0], [0, 1]]}
    with pytest.raises(ValueError, match=r"Room \(RM\)"):
        view_tools.datum_copied({"rooms": [room]}, "room", room, 0, 0)


def test_screen_scale_counts_view_pixels_per_screen_pixel():
    from types import SimpleNamespace

    from tetragon.view_tools import screen_scale

    def view(drawn, shown):
        viewport = SimpleNamespace(width=lambda: shown)
        return SimpleNamespace(
            getSize=lambda: (drawn, drawn // 2),
            graphicsView=lambda: SimpleNamespace(viewport=lambda: viewport),
        )

    assert screen_scale(view(2400, 1200)) == 2.0  # a Retina view drawn at device pixels
    assert screen_scale(view(1200, 1200)) == 1.0
    assert screen_scale(view(1000, 1200)) == 1.0  # never below one
    assert screen_scale(SimpleNamespace()) == 1.0  # no such API: as before
