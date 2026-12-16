import math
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
    editing = {"Ctrl+O", "Ctrl+Z", "Ctrl+Y", "Ctrl+C", "Ctrl+V", "Del", "Ctrl+Left"}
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
    # Revit's Pin, Unpin, Create Similar and Reveal Hidden Elements keys; and Tetragon's for
    # the tools Revit leaves without (Floor, Roof, Ceiling, Section, Elevation).
    assert (named["Pin"], named["Unpin"], named["Create Similar"]) == ("P, N", "U, P", "C, S")
    assert named["Reveal Hidden Elements"] == "R, H"
    assert [named[n] for n in ("Floor", "Roof", "Ceiling", "Section", "Elevation")] == [
        "F, L", "R, F", "C, E", "S, C", "E, V"
    ]  # fmt: skip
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


def test_reveal_hidden_shows_whats_hidden_until_off_and_unhide_keeps_it_shown():
    """Revit's Reveal Hidden Elements (RH): on, the hidden elements show in magenta; hiding
    more while on keeps them shown, tinted; Unhide in View shows one for good; off, the rest
    hide again."""
    state = view_tools.RevealHidden()
    assert not state.active and state.summary() == "" and state.hidden(["a"]) == []
    assert state.reveal(["a", "b", "c", "d"], visible=["a", "d"]) == ["b", "c"]
    assert state.active and state.summary().startswith("Reveal Hidden Elements: 2 hidden")
    assert state.hidden(["a", "b"]) == ["a"]  # b is shown tinted already
    assert state.unhidden(["c", "d"]) == ["c"]  # d was never hidden
    assert state.conceal() == ["b", "a"] and not state.active
    assert state.unhidden(["b"]) == []
    assert view_tools.REVEAL_COLOR == (0.75, 0.0, 0.6)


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
    assert [tab for tab, _ in RIBBON] == ["Architecture", "Annotate", "Massing & Site", "View", "Modify",
                                         "Manage"]  # fmt: skip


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

    # Revit's crowded panels: Modify's fourteen tools in columns of three, Pin and Unpin
    # with Delete; Temporary Hide/Isolate's five and Hide in View's three; Paste large beside
    # Copy to Clipboard and Match Type.
    modify = shape("Modify", "Modify")
    assert [kind for kind, _ in modify] == [ribbon.SMALL] * 5
    assert [len(stack) for _, stack in modify] == [3, 3, 3, 3, 2]
    assert modify[3][1] == ["Tetragon_Pin", "Tetragon_Unpin", "Tetragon_Delete"]
    assert shape("View", "Temporary Hide/Isolate") == [
        (
            ribbon.SMALL,
            ["Tetragon_HideElement", "Tetragon_IsolateElement", "Tetragon_HideCategory"],
        ),
        (ribbon.SMALL, ["Tetragon_IsolateCategory", "Tetragon_ResetTemporary"]),
    ]
    assert shape("View", "Hide in View") == [
        (
            ribbon.SMALL,
            ["Tetragon_HideInView", "Tetragon_UnhideInView", "Tetragon_RevealHidden"],
        )
    ]
    # Revit's Create panel: Create Group (with Ungroup and Update Group), then Create Similar.
    assert shape("Modify", "Create") == [
        (ribbon.SMALL, ["Tetragon_CreateGroup", "Tetragon_EditGroup", "Tetragon_UpdateGroup"]),
        (ribbon.SMALL, ["Tetragon_Ungroup", "Tetragon_CreateSimilar"]),
    ]
    assert shape("Modify", "Doors & Windows") == [
        (ribbon.SMALL, ["Tetragon_FlipHand", "Tetragon_FlipFacing"])
    ]
    assert shape("Modify", "Clipboard") == [
        ("large", ["Tetragon_Paste"]),
        (ribbon.SMALL, ["Tetragon_CopyToClipboard", "Tetragon_MatchType"]),
    ]
    assert shape("Architecture", "Build")[-3:] == [
        (ribbon.SMALL, ["Tetragon_DefinesSlope", "Tetragon_Gutter", "Tetragon_Sweep"]),
        (ribbon.SMALL, ["Tetragon_Drain", "Tetragon_DoorPanel", "Tetragon_CurtainPanel"]),
        (ribbon.SMALL, ["Tetragon_CurtainGrid"]),
    ]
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


def test_each_command_icon_is_a_drawing_of_its_own():
    """No icon stands in for another as a copy of its file (Duplicate View, Elevation and Place
    View were copies of Copy, Section and Sheet until they were drawn)."""
    drawings = {}
    for path in sorted(workbench.ICONS.glob("ribbon-*.svg")):
        drawings.setdefault(path.read_text().strip(), []).append(path.stem)
    assert [names for names in drawings.values() if len(names) > 1] == []


def test_menu_icons_take_the_themes_ink(monkeypatch, tmp_path):
    """FreeCAD draws a command's Pixmap as it is: Tetragon's go to FreeCAD's cache in the
    theme's text colour and accent, as the ribbon's."""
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
    # The accent takes the theme's glacier where the studio gives one (icon_accent).
    monkeypatch.setitem(sys.modules, "tetragon_studio",
                        SimpleNamespace(icon_ink=lambda: "#202020", icon_accent=lambda: "#3d7f96"))  # fmt: skip
    tinted = Path(workbench.pixmap("Tetragon_Wall")).read_text()
    assert "#0070FF" not in tinted and "#3d7f96" in tinted and "#202020" in tinted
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


def test_plans_mark_sections_and_elevations_as_revit_does():
    """A section's line across the model with a head at each end, and an elevation's marker
    outside the side it looks at, each named by its view; a presentation copy shares its
    view's marker, and a detail of chosen elements has none."""
    box, size = (0, 0, 16000, 10000), 400
    drawings = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200},
        {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 7230},
        {"id": "bb", "title": "B-B", "kind": "section", "axis": "y", "position_mm": 5000,
         "direction": -1},
        {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1},
        {"id": "p_south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1,
         "presentation": {}, "detail": "architectural"},
        {"id": "east", "title": "Elevation 1 - a", "kind": "elevation", "axis": "x",
         "position_mm": 25000, "direction": 1},
        {"id": "detail", "title": "Balcony", "kind": "elevation", "axis": "y",
         "element_ids": ["b"], "direction": 1},
    ]  # fmt: skip
    markers = {m["label"]: m for m in view_tools.view_markers({"drawings": drawings}, box, size)}
    assert sorted(markers) == ["A-A", "B-B", "Elevation 1 - a", "South"]
    aa = markers["A-A"]  # along y at x = 7230, looking -x (direction 1), named east of both heads
    assert aa["line"] == ((7230, -800), (7230, 10800)) and aa["heads"] == list(aa["line"])
    assert aa["look"] == (-1, 0) and aa["justify"] == "LEFT" and aa["label_at"] == (7790, -800)
    assert aa["labels_at"] == [(7790, -800), (7790, 10800)]
    bb = markers["B-B"]  # along x, looking +y, named under both heads
    assert bb["line"] == ((-800, 5000), (16800, 5000)) and bb["look"] == (0, 1)
    assert bb["justify"] == "CENTER" and bb["label_at"] == (-800, 4040)
    assert bb["labels_at"] == [(-800, 4040), (16800, 4040)]
    # 5 sizes south, past the section heads, its arrow north, 4 sizes east of A-A's line (it
    # was 770 off it); named to the east
    south = markers["South"]
    assert south["drawings"] == ["south", "p_south"] and south["heads"] == [(8830, -2000)]
    assert south["look"] == (0, 1) and south["line"] is None  # to its east, one marker for two
    assert (south["label_at"], south["justify"]) == ((9390, -2000), "LEFT")
    assert south["labels_at"] == [(9390, -2000)]
    east = markers["Elevation 1 - a"]  # where it was placed, east of the model, looking west
    assert east["heads"] == [(25000, 6600)] and east["look"] == (-1, 0)  # north of B-B's
    assert (east["label_at"], east["justify"]) == ((25000, 7560), "CENTER")  # over it
    near = view_tools.view_markers({"drawings": drawings}, box, size, reach=3000)
    assert next(m for m in near if m["drawings"] == ["east"])["heads"] == [(19000, 6600)]
    lines, fills = view_tools.marker_shapes(aa, size)
    assert len(lines) == 3 and lines[0] == list(aa["line"]) and len(fills) == 2
    assert fills[0][1] == (7230 - 1.8 * size, -800)  # the start head's arrow tip, to the west


def test_an_elevation_marker_stands_aside_from_a_section_on_its_line():
    """The standard views: a section through the middle each way and an elevation of each
    side, its marker also in the middle of the side. Each marker sat on its section's line just
    past the head, the two drawn into each other with their names; now it stands 4 sizes
    aside of the line, clear of the head and its name."""
    box, size = (0, 0, 10000, 8000), 400
    drawings = [
        {"id": "sx", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 5000},
        {"id": "sy", "title": "B-B", "kind": "section", "axis": "y", "position_mm": 4000},
        {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1},
        {"id": "west", "title": "West", "kind": "elevation", "axis": "x", "direction": -1},
    ]  # fmt: skip
    markers = {m["label"]: m for m in view_tools.view_markers({"drawings": drawings}, box, size)}
    assert markers["South"]["heads"] == [(5000 + 4 * size, -2000)]  # aside of A-A's line x 5000
    assert markers["West"]["heads"] == [(-2000, 4000 - 4 * size)]  # south of B-B's y 4000,
    assert markers["West"]["label_at"][1] < 4000 - 4 * size  # its name further south
    for name, line in (("South", markers["A-A"]["line"]), ("West", markers["B-B"]["line"])):
        (x, y), ends = markers[name]["heads"][0], line
        nearest = min(math.dist((x, y), e) for e in ends)
        assert nearest >= 4 * size  # clear of the section's heads


def test_markers_stand_round_the_plans_own_annotations():
    """A filled region drawn for a terrace south of the house, its note's leader and a detail
    line west of it: the markers stand round them too, as the sheet's extent takes them in;
    a sheet-space note (the title block's) and a plan without annotations change nothing."""
    box = (0, 0, 8000, 8000)
    drawing = {"annotations": [
        {"kind": "filled_region", "space": "model",
         "points": [[1500, -2600, 0], [6500, -3300, 0], [6700, -1600, 0]]},
        {"kind": "note", "space": "model", "points": [[7600, -2800, 0]],
         "leader": [[9000, -2400, 0]]},
        {"kind": "detail_line", "space": "model", "points": [[-1500, 2000, 0], [-1500, 6000, 0]]},
        {"kind": "note", "space": "sheet", "points": [[-90000, 90000, 0]]},
    ]}  # fmt: skip
    assert view_tools.marker_box(box, drawing) == (-1500, -3300, 9000, 8000)
    assert view_tools.marker_box(box, {"annotations": []}) == box
    assert view_tools.marker_box(box, None) == box
    drawings = [{"id": "s", "title": "South", "kind": "elevation", "axis": "y", "direction": -1}]
    (south,) = view_tools.view_markers(
        {"drawings": drawings}, view_tools.marker_box(box, drawing), 400
    )
    assert south["heads"][0][1] == -3300 - 5 * 400  # 5 sizes south of the terrace


def test_a_crop_region_is_left_out_of_files_until_it_is_set():
    """Revit's Crop View, Crop Region Visible and crop region on a drawing: absent from a
    drawing's record until set, so older files read and write as before; a region is a
    rectangle of at least 100 mm each way, and a view cropped or showing one needs one."""
    from tetragon.models import Drawing

    old = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 3000}
    dumped = Drawing.model_validate(old).model_dump(mode="json")
    assert not {"crop_view", "crop_region_visible", "crop_region_mm"} & set(dumped)
    cropped = dict(old, crop_view=True, crop_region_mm=[-500, 0, 10500, 9000])
    assert Drawing.model_validate(cropped).model_dump(mode="json")["crop_region_mm"] == [
        -500, 0, 10500, 9000
    ]  # fmt: skip
    for bad, why in (
        (dict(old, crop_view=True), "need a crop region"),
        (dict(old, crop_region_visible=True), "need a crop region"),
        (dict(old, crop_region_mm=[0, 0, 50, 3000]), "at least 100 mm"),
        (dict(old, crop_region_mm=[500, 0, 0, 3000]), "at least 100 mm"),
        ({"id": "m", "title": "M", "kind": "axonometric", "axis": "z", "detail": "architectural",
          "presentation": {}, "crop_view": True, "crop_region_mm": [0, 0, 1000, 1000]},
         "section box"),
    ):  # fmt: skip
        with pytest.raises(ValueError, match=why):
            Drawing.model_validate(bad)


def test_a_crop_region_clips_a_view_along_its_own_axes():
    plan = {"id": "p", "title": "P", "kind": "plan", "axis": "z", "position_mm": 1200,
            "crop_view": True, "crop_region_mm": [0, -1000, 8000, 6000]}  # fmt: skip
    section = {"id": "s", "title": "S", "kind": "section", "axis": "x", "position_mm": 3000,
               "crop_region_visible": True, "crop_region_mm": [-500, -200, 10500, 9000]}  # fmt: skip
    assert view_tools.crop_axes(plan) == (0, 1) and view_tools.crop_axes(section) == (1, 2)
    assert view_tools.crop_axes(dict(section, axis="y")) == (0, 2)
    project = {"storeys": [{"id": "g", "elevation_mm": 0}]}
    spec = view_tools.view_spec(plan, project)
    assert spec["crop"] == (0, -1000, 8000, 6000) and spec["crop_axes"] == (0, 1)
    assert not spec["crop_visible"]
    shown = view_tools.view_spec(section, project)  # its region shows, but crops nothing
    assert shown["crop"] is None and shown["crop_visible"]
    assert shown["crop_region"] == (-500, -200, 10500, 9000)
    assert "crop" not in view_tools.view_spec(dict(plan, crop_region_mm=None, crop_view=False),
                                              project)  # fmt: skip
    planes = view_tools.crop_planes((0, 1), (0, -1000, 8000, 6000))
    assert planes == [((1.0, 0.0, 0.0), 0), ((-1.0, 0.0, 0.0), -8000),
                      ((0.0, 1.0, 0.0), -1000), ((0.0, -1.0, 0.0), -6000)]  # fmt: skip
    outline = view_tools.crop_outline((1, 2), (-500, -200, 10500, 9000), -400)
    assert outline[0] == (-400, -500, -200) and outline[2] == (-400, 10500, 9000)
    assert outline[-1] == outline[0] and len(outline) == 5
    # A dragged edge stays 300 from the one opposite.
    region = (0, -1000, 8000, 6000)
    assert view_tools.crop_dragged(region, 2, 10000) == [0, -1000, 10000, 6000]
    assert view_tools.crop_dragged(region, 0, 7900) == [7700, -1000, 8000, 6000]
    assert view_tools.crop_dragged(region, 3, -5000) == [0, -1000, 8000, -700]
    assert view_tools.crop_default(plan, (0, -150, 0, 6000, 150, 3000), 500) == [
        -500, -650, 6500, 650
    ]  # fmt: skip
    rect = (0, 0, 100, 50)
    assert view_tools.clip_segment((-50, 25), (150, 25), rect) == ((0, 25), (100, 25))
    assert view_tools.clip_segment((-50, 60), (150, 60), rect) is None
    assert view_tools.clip_segment((10, 10), (20, 20), rect) == ((10, 10), (20, 20))
    runs = view_tools.clip_polyline([(-10, 10), (50, 10), (50, 80), (80, 80), (80, 20)], rect)
    assert runs == [[(0, 10), (50, 10), (50, 50)], [(80, 50), (80, 20)]]
    assert view_tools.inside(rect, (100, 50)) and not view_tools.inside(rect, (101, 50))
    assert view_tools.inside(rect, (101, 50), margin=1)


def test_a_cropped_section_marks_the_plans_its_region_crosses_and_spans_its_width():
    box, size = (0, 0, 16000, 10000), 400
    section = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 7230,
               "crop_view": True, "crop_region_mm": [2000, -300, 8000, 4500]}  # fmt: skip
    east = {"id": "e", "title": "East", "kind": "elevation", "axis": "x", "direction": -1,
            "crop_view": True, "crop_region_mm": [1000, 2500, 5000, 9000]}  # fmt: skip
    project = {"drawings": [section, east]}
    ground = view_tools.view_markers(project, box, size, cut_mm=1200)
    assert [m["label"] for m in ground] == ["A-A"]  # the elevation's region starts at 2500
    assert ground[0]["line"] == ((7230, 2000), (7230, 8000))
    loft = view_tools.view_markers(project, box, size, cut_mm=7200)
    assert [m["label"] for m in loft] == ["East"] and loft[0]["heads"][0][1] == 3000
    assert len(view_tools.view_markers(project, box, size)) == 2  # no cut given: every one
