import math

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Project


@pytest.fixture
def project(project_data):
    return Project.model_validate(project_data).model_dump(mode="json")


def test_ids_count_up_and_skip_taken_ones(project):
    elements = project["elements"] + [dict(project["elements"][0], id="wall_2")]
    assert placing.new_id(elements, "wall") == "wall_3"
    assert placing.new_id(project["elements"], "door") == "door_1"


def test_snapping_prefers_ends_then_midpoints_then_walls_then_angles_then_increments(project):
    walls = [e for e in project["elements"] if e["kind"] == "wall"]
    assert placing.snap((6010, 40), walls, 100) == ((6000.0, 0.0), "endpoint")
    # The wall's middle is its midpoint, as Revit snaps; elsewhere on it, the increment.
    assert placing.snap((3000, 60), walls, 100) == ((3000.0, 0.0), "midpoint")
    assert placing.snap((2000, 60), walls, 100) == ((2000.0, 0.0), "on wall")
    point, what = placing.snap((2000, 4012), [], 100, start=(2000, 0))
    assert point == (2000.0, 4010.0) and what == "90°"
    # Near a wall and near vertical: where the vertical meets the wall, as Revit snaps.
    across = {"start": [0, 4000], "end": [8000, 4000]}  # its midpoint is elsewhere
    point, what = placing.snap((3016, 3990), [across], 100, start=(3000, 0))
    assert point == (3000.0, 4000.0) and what == "intersection"
    point, what = placing.snap((2999.99975, 30), walls, 100)
    assert point == (3000.0, 0.0) and what == "midpoint"
    point, what = placing.snap((1999.99975, 30), walls, 100)
    assert point == (2000.0, 0.0) and what == "on wall"
    # Float noise from a pick, on the far side of an increment, still lands on it.
    assert placing.snap((2999.9994, 30), walls, 100) == ((3000.0, 0.0), "midpoint")
    assert placing.snap((3004.0, 30), walls, 100) == ((3000.0, 0.0), "midpoint")
    assert placing.snap((1999.9994, 30), walls, 100) == ((2000.0, 0.0), "on wall")
    assert placing.snap((2004.0, 30), walls, 100) == ((2000.0, 0.0), "on wall")
    assert placing.snap((1234.4, 5.6), [], 100) == ((1230.0, 10.0), "increment")


def test_snapping_takes_grid_lines_and_where_lines_cross():
    wall = {"start": [0, 0], "end": [6000, 0]}
    spine = {"start": [2000, -3000], "end": [2000, 3000]}  # crosses the wall, ends free
    grid_a = {"id": "grid_1", "name": "A", "start": [-1500, 1000], "end": [7500, 1000]}
    grid_1 = {"id": "grid_2", "name": "1", "start": [5000, -2000], "end": [5000, 9000]}
    grids = [grid_a, grid_1]
    # Where two grids cross, where a grid crosses a wall, where two walls cross.
    assert placing.snap((5040, 960), [wall], 100, grids=grids) == ((5000.0, 1000.0), "intersection")
    assert placing.snap((4960, 30), [wall], 100, grids=grids) == ((5000.0, 0.0), "intersection")
    assert placing.snap((2030, -40), [wall, spine], 100) == ((2000.0, 0.0), "intersection")
    # A grid's end is an end; a corner where two walls end is an end, not an intersection.
    assert placing.snap((7480, 1030), [], 100, grids=grids) == ((7500.0, 1000.0), "endpoint")
    corner = {"start": [6000, 0], "end": [6000, 4000]}
    assert placing.snap((5990, 20), [wall, corner], 100) == ((6000.0, 0.0), "endpoint")
    # Onto a grid line, at the increment from its start; a wall nearby comes first.
    assert placing.snap((3004, 1060), [wall], 100, grids=grids) == ((3000.0, 1000.0), "on grid")
    assert placing.snap((5060, 6004), [], 100, grids=grids) == ((5000.0, 6000.0), "on grid")
    near_both = {"start": [0, 1080], "end": [4000, 1080]}
    point = placing.snap((1000, 1050), [near_both], 100, grids=grids)
    assert point == ((1000.0, 1080.0), "on wall")
    # Square across from a grid, the second click lands where the ray meets the next grid:
    # how Aligned Dimension measures grid to grid.
    grid_b = {"id": "grid_3", "name": "B", "start": [0, -2000], "end": [0, 9000]}
    point, what = placing.snap((4930, 6040), [], 100, start=(0, 6000), grids=[*grids, grid_b])
    assert point == (5000.0, 6000.0) and what == "intersection"
    # A wall's midpoint beats the line it lies on, but not an end or a crossing nearer.
    assert placing.snap((3050, 50), [wall], 100) == ((3000.0, 0.0), "midpoint")
    assert placing.snap((2040, 10), [wall, spine], 100, grids=[]) == ((2000.0, 0.0), "intersection")


def test_segments_cross_only_where_both_reach():
    assert placing.segment_crossing(((0, 0), (10, 0)), ((5, -5), (5, 5))) == (5.0, 0.0)
    assert placing.segment_crossing(((0, 0), (10, 0)), ((5, 1), (5, 5))) is None
    assert placing.segment_crossing(((0, 0), (10, 0)), ((0, 1), (10, 1))) is None
    assert placing.segment_crossing(((0, 0), (10, 0)), ((10, 0), (10, 5))) == (10.0, 0.0)


def test_new_walls_take_their_types_values_and_validate(project):
    template = project["elements"][0]
    record = placing.wall(project["elements"], (6000, 0), (6000, 4000), "ground", template)
    assert record["id"] == "wall_1" and record["thickness_mm"] == template["thickness_mm"]
    assert record["start"] == [6000.0, 0.0] and record["height_mm"] == template["height_mm"]
    data = dict(project, elements=project["elements"] + [record])
    Project.model_validate(data)  # what `tetragon apply` checks
    default = placing.wall(project["elements"], (0, 0), (0, 4000), "ground", height_mm=2700)
    assert default["thickness_mm"] == 300 and default["height_mm"] == 2700
    with pytest.raises(ValueError, match="two different points"):
        placing.wall(project["elements"], (0, 0), (0, 0.5), "ground")


def test_doors_and_windows_centre_on_the_pick_and_stay_inside_their_wall(project):
    host = project["elements"][0]
    window = placing.opening(
        project["elements"], "window", host, (3000, 80), project["elements"][1]
    )
    assert window["host"] == "wall" and window["offset_mm"] == 2400 and window["sill_mm"] == 900
    assert window["width_mm"] == 1200 and window["id"] == "window_1"
    door = placing.opening(project["elements"], "door", host, (100, 0))
    assert door["offset_mm"] == 0 and door["sill_mm"] == 0 and door["width_mm"] == 1000
    data = dict(project, elements=project["elements"] + [window, door])
    Project.model_validate(data)


def test_floors_sit_on_their_level_and_roofs_take_a_footprint_from_three_clicks(project):
    floor = placing.floor(project["elements"], [(0, 0), (6000, 0), (6000, 4000)], "ground")
    assert floor["base_mm"] == -floor["thickness_mm"] == -200 and floor["id"] == "slab_1"
    roof = placing.roof(project["elements"], (0, 0), (6000, 0), (3000, 4000), "ground")
    assert (roof["origin"], roof["length_mm"], roof["width_mm"]) == ([0, 0], 6000, 4000)
    flipped = placing.roof(project["elements"], (0, 0), (6000, 0), (3000, -4000), "ground")
    assert flipped["origin"] == [0, -4000] and flipped["rotation_deg"] == 0
    turned = placing.roof(project["elements"], (0, 0), (0, 6000), (-4000, 0), "ground")
    assert turned["rotation_deg"] == 90 and turned["width_mm"] == 4000
    Project.model_validate(dict(project, elements=project["elements"] + [floor, roof]))
    with pytest.raises(ValueError, match="width"):
        placing.roof(project["elements"], (0, 0), (6000, 0), (3000, 0), "ground")


def test_move_slides_openings_along_their_wall_unless_the_wall_moves_too(project):
    elements = project["elements"]
    (window,) = placing.moved_all(elements, ["window"], 500, 900)
    assert window["offset_mm"] == 1500  # along the wall only
    wall, window = placing.moved_all(elements, ["wall", "window"], 500, 900)
    assert wall["start"] == [500, 900] and window["offset_mm"] == 1000
    (far,) = placing.moved_all(elements, ["window"], 99999, 0)
    assert far["offset_mm"] == 6000 - 1200


def test_copies_get_new_ids_and_keep_their_openings_with_them(project):
    elements = project["elements"]
    wall, window = placing.copied(elements, ["wall", "window"], 0, 5000)
    assert wall["id"] == "wall_1" and wall["start"] == [0, 5000]
    assert window["id"] == "window_1" and window["host"] == "wall_1" and window["offset_mm"] == 1000
    (alone,) = placing.copied(elements + [wall, window], ["window"], 2000, 0)
    assert alone["id"] == "window_2"
    assert alone["host"] == "wall" and alone["offset_mm"] == 3000
    Project.model_validate(dict(project, elements=elements + [wall, window, alone]))


def test_dimensions_and_notes_are_saved_with_their_drawing(tmp_path, project_data):
    import json
    import subprocess
    import sys

    from tetragon.storage import Workspace

    project_data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural"},
        {"id": "outline", "title": "Outline", "kind": "plan", "axis": "z", "position_mm": 1200},
    ]  # fmt: skip
    saved = Workspace(tmp_path).save(Project.model_validate(project_data))
    plan, outline = saved.model_dump(mode="json")["drawings"]
    assert placing.annotatable(plan) is None and "outline sheet" in placing.annotatable(outline)
    plan = placing.dimension(plan, (0, -600), (6000, -600))
    plan = placing.note(plan, (3000, 2000), "  Living room ")
    assert [a["id"] for a in plan["annotations"]] == ["dimension_1", "note_1"]
    assert plan["annotations"][1]["text"] == "Living room"
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps({"drawings": [plan]}))
    done = subprocess.run(
        [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), "apply", "test",
         str(batch), "--revision", str(saved.revision)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    result = json.loads(done.stdout)
    assert result["revision"] == saved.revision + 1
    assert [a["kind"] for a in result["drawings"][0]["annotations"]] == ["dimension", "note"]
    with pytest.raises(ValueError, match="text"):
        placing.note(plan, (0, 0), "  ")


def test_a_dimension_takes_reference_after_reference_as_a_string():
    """Revit's Aligned Dimension: click after click adds a reference to the string, squared
    onto its line, in order along it, before, between or past its ends."""
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200}
    plan = placing.dimension(plan, (0, -600), (6000, -600))
    plan = placing.dimension_added(plan, "dimension_1", (2100, -580))
    plan = placing.dimension_added(plan, "dimension_1", (1200, -650))
    plan = placing.dimension_added(plan, "dimension_1", (8400, -600))
    plan = placing.dimension_added(plan, "dimension_1", (-900, -600, 0))
    (string,) = plan["annotations"]
    assert [p[0] for p in string["points"]] == [-900, 0, 1200, 2100, 6000, 8400]
    assert {(p[1], p[2]) for p in string["points"]} == {(-600, 0)}
    with pytest.raises(ValueError, match="dimensioned already"):
        placing.dimension_added(plan, "dimension_1", (1200.4, -900))
    with pytest.raises(ValueError, match="No dimension"):
        placing.dimension_added(plan, "note_1", (0, 0))
    # In a section, a storey height: the string runs up its line.
    height = {"id": "dimension_1", "kind": "dimension", "space": "model",
              "points": [[0, 0, 0], [0, 0, 3000]]}  # fmt: skip
    upright = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 0,
               "annotations": [height]}  # fmt: skip
    upright = placing.dimension_added(upright, "dimension_1", (40, 0, 2700))
    assert upright["annotations"][0]["points"][1] == [0, 0, 2700]


def test_door_swings_open_inside_from_their_hinge_as_the_sheets_draw_them(project_data):
    from tetragon.opening_layout import door_swings

    project_data["elements"].append(
        {"kind": "door", "id": "d", "storey": "ground", "host": "wall", "offset_mm": 3000,
         "width_mm": 1000, "height_mm": 2100, "swing": "in", "hinge": "left"}
    )  # fmt: skip
    project = Project.model_validate(project_data).model_dump(mode="json")
    wall, door = project["elements"][0], project["elements"][-1]
    ((arc, hinge),) = door_swings(door, wall)
    frame = door["frame_mm"]
    assert hinge == (3000 + frame, 0.0)
    leaf = 1000 - 2 * frame  # the door is 1000 wide, at offset 3000
    assert arc[0] == pytest.approx((3000 + frame + leaf, 0.0))
    assert arc[-1] == pytest.approx((3000 + frame, leaf))  # inside: left of start→end, +y
    ((out_arc, _),) = door_swings(dict(door, swing="out", hinge="right"), wall)
    assert out_arc[-1] == pytest.approx((3000 + frame + leaf, -leaf))
    assert len(door_swings(dict(door, leaves=2), wall)) == 2


def corners(roof):
    import math

    a = math.radians(roof["rotation_deg"])
    ux, uy = math.cos(a), math.sin(a)
    (x, y), length, width = roof["origin"], roof["length_mm"], roof["width_mm"]
    return {
        (round(px), round(py))
        for px, py in (
            (x, y),
            (x + ux * length, y + uy * length),
            (x + ux * length - uy * width, y + uy * length + ux * width),
            (x - uy * width, y + ux * width),
        )
    }


def test_rotate_turns_plan_points_and_rotations_about_the_centre(project):
    wall = project["elements"][0]
    roof = placing.roof(project["elements"], (0, 0), (6000, 0), (0, 4000), "ground")
    turned_wall, turned_roof = placing.rotated_all([wall, roof], ["wall", roof["id"]], (0, 0), 90)
    assert turned_wall["start"] == [0, 0] and turned_wall["end"] == [0, 6000]
    assert turned_roof["rotation_deg"] == 90
    assert corners(turned_roof) == {(0, 0), (0, 6000), (-4000, 6000), (-4000, 0)}


def test_mirror_keeps_walls_outside_out_and_doors_change_hand(project_data):
    project_data["elements"].append(
        {"kind": "door", "id": "d", "storey": "ground", "host": "wall", "offset_mm": 3000,
         "width_mm": 1000, "height_mm": 2100, "hinge": "left"}
    )  # fmt: skip
    project = Project.model_validate(project_data).model_dump(mode="json")
    elements = project["elements"]
    # About x = 3000, in place: the wall maps onto itself, reversed back to its direction.
    wall, window, door = placing.mirrored_all(elements, ["wall"], (3000, 0), (3000, 1), copy=False)
    assert wall["start"] == [0, 0] and wall["end"] == [6000, 0]
    assert window["offset_mm"] == 6000 - 1000 - 1200 and door["hinge"] == "right"
    roof = placing.roof(elements, (0, 0), (6000, 0), (0, 4000), "ground")
    (mirror,) = placing.mirrored_all([roof], [roof["id"]], (0, 5000), (1, 5000), copy=False)
    assert corners(mirror) == {(0, 10000), (6000, 10000), (6000, 6000), (0, 6000)}
    copies = placing.mirrored_all(elements, ["wall", "window"], (0, 5000), (1, 5000))
    assert [c["id"] for c in copies] == ["wall_1", "window_1"]
    assert copies[0]["start"] == [6000, 10000] and copies[1]["host"] == "wall_1"
    Project.model_validate(dict(project, elements=elements + copies))
    with pytest.raises(ValueError, match="axis"):
        placing.mirrored_all(elements, ["wall"], (0, 0), (0, 0.5))


def test_a_balcony_stands_outside_its_wall_centred_on_the_click(project):
    import math

    wall = project["elements"][0]  # (0, 0) → (6000, 0), 300 thick: outside is -y
    placed = placing.balcony_placement(wall, (3000, 50), 2000)
    assert placed == {"origin": [4000.0, -150.0], "rotation_deg": 180}
    # Its local +y (outward) points to -y; its local x runs from 4000 back to 2000.
    a = math.radians(placed["rotation_deg"])
    assert round(-math.sin(a), 9) == 0 and round(math.cos(a)) == -1
    edge = placing.balcony_placement(wall, (100, 0), 2000)
    assert edge["origin"] == [2000.0, -150.0]  # kept on the wall
    window = placing.component_instance("window", wall, (3000, 0), 1200)
    assert window == {"host": "wall", "offset_mm": 2400}
    with pytest.raises(ValueError, match="not placed on a wall"):
        placing.component_instance("roof", wall, (0, 0), 100)


def test_trim_extend_to_corner_keeps_the_clicked_parts_and_their_openings(project):
    elements = project["elements"]
    wall = elements[0]  # (0, 0) → (6000, 0), its window at offset 1000
    side = {"kind": "wall", "id": "side", "storey": "ground", "start": [-500, -2000],
            "end": [-500, 3000], "height_mm": 3000, "thickness_mm": 300}  # fmt: skip
    first, window, second = placing.corner(elements + [side], wall, (3000, 0), side, (-500, 2000))
    # The wall is extended back to x = -500 and keeps its far end; its window doesn't move.
    assert first["start"] == [-500, 0] and first["end"] == [6000, 0]
    assert window["id"] == "window" and window["offset_mm"] == 1500
    assert second["start"] == [-500, 0] and second["end"] == [-500, 3000]
    with pytest.raises(ValueError, match="Parallel"):
        placing.corner(elements, wall, (0, 0), dict(wall, id="other"), (0, 0))


def test_a_floor_follows_the_walls_picked_around_it():
    def wall(id, start, end):
        return {"id": id, "start": start, "end": end}

    loop = [
        wall("s", [0, 0], [6000, 0]),
        wall("e", [6000, 100], [6000, 3900]),
        wall("n", [5900, 4000], [100, 4000]),
        wall("w", [0, 3900], [0, 100]),
    ]
    assert placing.outline_from_walls(loop) == [[6000, 0], [6000, 4000], [0, 4000], [0, 0]]
    with pytest.raises(ValueError, match="parallel"):
        placing.outline_from_walls([loop[0], loop[2], loop[1]])


def test_sections_drawn_in_plan_look_left_of_the_line_and_cut_square(project):
    north = placing.section(project, (0, 2000), (6000, 2100))
    assert (north["axis"], north["position_mm"], north["direction"]) == ("y", 2050, -1)
    assert north["title"] == "Section 1" and north["detail"] == "architectural"
    from tetragon.view_tools import view_spec

    assert view_spec(north, project)["direction"] == (0, 1, 0)  # it looks north
    west = placing.section(project, (3000, 0), (3000, 4000))
    assert (west["axis"], west["direction"]) == ("x", 1)
    assert view_spec(west, project)["direction"] == (-1, 0, 0)  # up the page: it looks west
    Project.model_validate(dict(project, drawings=[north]))


def test_levels_take_their_height_from_the_level_above_or_below(project):
    upper = placing.level(project, 3000)
    assert upper == {"id": "level_2", "name": "Level 2", "elevation_mm": 3000, "height_mm": 3000}
    data = dict(project, storeys=project["storeys"] + [upper])
    middle = placing.level(Project.model_validate(data).model_dump(mode="json"), 1500, "Mezzanine")
    assert middle["height_mm"] == 1500 and middle["name"] == "Mezzanine"
    with pytest.raises(ValueError, match="already"):
        placing.level(project, 0.4)


def three_levels():
    """box() with a first floor between its ground floor and loft, each with its floor plan,
    and a first-floor wall up to the loft."""
    project = box()
    project["storeys"] = [
        {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000},
        {"id": "loft", "name": "Loft", "elevation_mm": 6000, "height_mm": 4000},
    ]
    upper = dict(project["elements"][0], id="s1", storey="first", height_mm=2800, base_mm=200)
    project["elements"].append(upper)
    layout = placing.stair_layout(project, "ground", (1000, 500), [(1000, 2180), (5000, 2770)])
    project["elements"].append(placing.stair_record(layout))  # 6 then 11 risers to the first
    project["drawings"] += [
        dict(project["drawings"][0], id="plan_1", title="First", position_mm=4200),
        dict(project["drawings"][0], id="plan_2", title="Loft", position_mm=7200),
    ]
    return Project.model_validate(project).model_dump(mode="json")


def test_a_level_renamed_in_its_head_renames_the_plans_named_after_it():
    project = three_levels()
    edit = placing.level_edited(project, "first", name=" 1st floor ")
    assert [s["name"] for s in edit["storeys"]] == ["1st floor"]
    assert [(d["id"], d["title"]) for d in edit["drawings"]] == [("plan_1", "1st floor")]
    assert edit["elements"] == []
    # A plan named otherwise keeps its name.
    assert placing.level_edited(project, "ground", name="Stueetage")["drawings"] == []
    with pytest.raises(ValueError, match="named Loft already"):
        placing.level_edited(project, "first", name="Loft")
    with pytest.raises(ValueError, match="needs a name"):
        placing.level_edited(project, "first", name="  ")
    assert placing.level_edited(project, "first", name="First", head_mm=3000) == {
        "storeys": [], "drawings": [], "elements": []
    }  # fmt: skip


def test_a_level_moved_in_its_head_takes_its_plans_and_the_walls_up_to_it():
    project = three_levels()
    edit = placing.level_edited(project, "first", head_mm=3200)
    storeys = {s["id"]: s for s in edit["storeys"]}
    # The level below runs up to it; it still runs to the loft, which stays.
    assert storeys["first"]["elevation_mm"] == 3200 and storeys["first"]["height_mm"] == 2800
    assert storeys["ground"]["height_mm"] == 3200 and "loft" not in storeys
    # Its plan keeps its cut 1200 above it; the others stay.
    assert [(d["id"], d["position_mm"]) for d in edit["drawings"]] == [("plan_1", 4400)]
    # The ground floor's walls up to it grow; its own up to the loft shrink; the interior
    # wall, as tall, grows too.
    heights = {e["id"]: e.get("height_mm") for e in edit["elements"] if e["kind"] == "wall"}
    assert heights == {"s": 3200, "e": 3200, "n": 3200, "w": 3200, "i": 3200, "s1": 2600}
    # The stair up to it keeps its runs; its risers climb the 3200.
    (stair,) = [e for e in edit["elements"] if e["kind"] == "stair"]
    assert [r["risers"] for r in stair["runs"]] == [6, 11]
    assert stair["riser_mm"] == pytest.approx(3200 / 17, abs=0.1)
    saved = with_records(project, edit["elements"])
    rows = {s["id"]: s for s in saved["storeys"]}
    rows.update(storeys)
    plans = {d["id"]: d for d in saved["drawings"]}
    plans.update({d["id"]: d for d in edit["drawings"]})
    Project.model_validate(dict(saved, storeys=list(rows.values()), drawings=list(plans.values())))


def test_a_level_moved_keeps_between_its_neighbours_and_the_plans_on_their_levels():
    project = three_levels()
    with pytest.raises(ValueError, match="past Loft"):
        placing.level_edited(project, "first", head_mm=6000)
    with pytest.raises(ValueError, match="past Ground"):
        placing.level_edited(project, "first", head_mm=-10)
    # Down to 1000 (without the stair, whose risers would be too low): the ground plan's cut
    # at 1200 would show the first floor; it drops halfway.
    flat = dict(project, elements=[e for e in project["elements"] if e["kind"] != "stair"])
    edit = placing.level_edited(flat, "first", head_mm=1000)
    plans = {d["id"]: d["position_mm"] for d in edit["drawings"]}
    assert plans == {"plan": 500, "plan_1": 2200}
    # Up to 5700 mm, its plan's cut would reach the loft; it goes halfway up what is left.
    edit = placing.level_edited(flat, "first", head_mm=5700)
    assert {d["id"]: d["position_mm"] for d in edit["drawings"]} == {"plan_1": 5850}
    # Its own wall up to the loft would have nothing left; the stair, risers too tall.
    with pytest.raises(ValueError, match="no height"):
        placing.level_edited(project, "first", head_mm=5999.5)
    with pytest.raises(ValueError, match="Stair 1: 17 risers make each 235"):
        placing.level_edited(project, "first", head_mm=4000)
    # The head shows the finished floor: its offset is not the level's own.
    project["storeys"][1]["finished_floor_offset_mm"] = 50
    edit = placing.level_edited(project, "first", head_mm=3250)
    assert edit["storeys"][-1]["elevation_mm"] == 3200


def test_room_tags_and_level_marks(project_data):
    from tetragon import view_tools

    project_data["rooms"] = [
        {"id": "r", "name": "Living", "storey": "ground",
         "outline": [[0, 0], [4000, 0], [4000, 3000], [0, 3000]]},
    ]  # fmt: skip
    project = Project.model_validate(project_data).model_dump(mode="json")
    assert view_tools.room_tags(project, "ground") == [((2000, 1500), "Living", 12.0)]
    assert view_tools.room_tags(project, "first") == []
    # A numbered room's tag has its number under its name, as Revit's room tag.
    project["rooms"][0]["number"] = "1.01"
    assert view_tools.room_tags(project, "ground")[0][1] == "Living\n1.01"
    assert view_tools.level_marks(project) == [(0, "Ground  +0.00")]
    assert view_tools.level_heads(project) == [("ground", 0, "Ground  +0.00")]


def test_a_level_heads_elevation_is_typed_in_metres_as_it_shows_or_in_mm_with_its_unit():
    from tetragon.view_tools import head_elevation

    assert head_elevation("+3.20") == 3200 and head_elevation(" 3,2 m") == 3200
    assert head_elevation("-0.150") == -150 and head_elevation("3200 mm") == 3200
    for text in ("", "three", "nan", "+3.2 ft"):
        with pytest.raises(ValueError, match="metres"):
            head_elevation(text)


def test_apply_takes_new_levels(tmp_path, project):
    import json
    import subprocess
    import sys

    from tetragon.storage import Workspace

    saved = Workspace(tmp_path).save(Project.model_validate(project))
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps({"storeys": [placing.level(project, 3000, "First")]}))
    done = subprocess.run(
        [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), "apply", "test",
         str(batch), "--revision", str(saved.revision)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert [s["name"] for s in json.loads(done.stdout)["storeys"]] == ["Ground", "First"]


def box():
    """A 6000 by 4000 room of four exterior walls joined at their centre lines, an interior
    wall in T-junctions at x = 3000, two windows in the south wall and a door in the north."""

    def wall(id, start, end, **extra):
        return {"kind": "wall", "id": id, "storey": "ground", "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 300, "role": "exterior", **extra}  # fmt: skip

    def opening(kind, id, host, offset):
        return {"kind": kind, "id": id, "storey": "ground", "host": host, "offset_mm": offset,
                "width_mm": 1000, "height_mm": 2100 if kind == "door" else 1200,
                "sill_mm": 0 if kind == "door" else 900}  # fmt: skip

    return {
        "id": "box",
        "name": "Box",
        "storeys": [
            {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
            {"id": "loft", "name": "Loft", "elevation_mm": 3000, "height_mm": 4000},
        ],
        "elements": [
            wall("s", [0, 0], [6000, 0]),
            wall("e", [6000, 0], [6000, 4000]),
            wall("n", [6000, 4000], [0, 4000]),
            wall("w", [0, 4000], [0, 0]),
            wall("i", [3000, 0], [3000, 4000], role="interior", thickness_mm=100),
            opening("window", "ws1", "s", 800),
            opening("window", "ws2", "s", 4000),
            opening("window", "we", "e", 1500),
            opening("door", "d1", "n", 4000),
        ],
        "drawings": [
            {
                "id": "plan",
                "title": "Ground plan",
                "kind": "plan",
                "axis": "z",
                "position_mm": 1200,
                "detail": "architectural",
            },
        ],  # fmt: skip
    }


def with_records(project, records):
    """The project with changed records in place of the old, as `tetragon apply` keeps them."""
    changed = {r["id"]: r for r in records}
    elements = [changed.pop(e["id"], e) for e in project["elements"]] + list(changed.values())
    return Project.model_validate(dict(project, elements=elements)).model_dump(mode="json")


def by_id(records):
    return {r["id"]: r for r in records}


def test_moving_a_wall_stretches_the_walls_joined_to_it_and_keeps_their_openings():
    project = box()
    elements = project["elements"]
    (east,) = placing.moved_all(elements, ["e"], 500, 0)
    out = by_id(placing.with_joins(elements, [east]))
    # Its corners follow: the south wall runs on to it, the north wall starts at it.
    assert out["s"]["end"] == [6500, 0] and out["n"]["start"] == [6500, 4000]
    # The door, measured from the north wall's start, stays where it was.
    assert out["d1"]["offset_mm"] == 4500
    assert set(out) == {"e", "s", "n", "d1"}  # the interior wall isn't joined to it
    # Its own window moves with it: measured from its start, its offset holds.
    assert out["e"]["start"] == [6500, 0] and "we" not in out
    with_records(project, list(out.values()))  # what `tetragon apply` checks
    # Its T-junctions follow too: moving the south wall drags the interior wall's end.
    (south,) = placing.moved_all(elements, ["s"], 0, -500)
    out = by_id(placing.with_joins(elements, [south]))
    assert out["i"]["start"] == [3000, -500] and out["w"]["end"] == [0, -500]
    assert out["we"]["offset_mm"] == 2000  # the east wall now starts 500 further south
    # Walls moved together don't stretch each other.
    both = placing.moved_all(elements, ["s", "n"], 100, 0)
    assert set(by_id(placing.with_joins(elements, both))) == {"s", "n", "e", "w", "i"}


def test_align_moves_a_wall_onto_a_parallel_reference_and_slides_openings_along_their_wall():
    project = box()
    elements = project["elements"]
    walls = by_id(elements)
    reference = ((2000, -1000), (2000, 5000))
    # The interior wall's left face (x = 2950), picked near it, goes onto the reference.
    line = placing.nearest_line(walls["i"], (2960, 2000))
    assert line == ((2950, 0), (2950, 4000))
    (inner,) = placing.aligned(elements, reference, walls["i"], line)
    assert inner["start"] == [2050, 0] and inner["end"] == [2050, 4000]
    centre = placing.nearest_line(walls["i"], (2960, 2000), prefer="centerlines")
    assert placing.aligned(elements, reference, walls["i"], centre)[0]["start"] == [2000, 0]
    # The east wall's inside face onto x = 5000: the walls at its corners follow.
    face = placing.nearest_line(walls["e"], (5860, 2000))
    out = by_id(placing.aligned(elements, ((5000, 0), (5000, 1)), walls["e"], face))
    assert out["e"]["start"] == [5150, 0] and out["s"]["end"] == [5150, 0]
    with_records(project, list(out.values()))
    # A window's right jamb (x = 5000) onto x = 4500: it slides 500 along its wall.
    jamb = placing.nearest_line(walls["ws2"], (4990, 50), host=walls["s"])
    (window,) = placing.aligned(elements, ((4500, 0), (4500, 10)), walls["ws2"], jamb)
    assert window["offset_mm"] == 3500
    assert placing.aligned(elements, ((5000, 0), (5000, 10)), walls["ws2"], jamb) == []
    # Under the cursor, the nearest face or jamb of the level, as Revit highlights it.
    element, near = placing.line_near(elements, (4995, -20), 100, "ground")
    assert element["id"] == "ws2" and near == jamb
    element, near = placing.line_near(elements, (3500, 130), 100, "ground")
    assert element["id"] == "s" and near == ((0, 150), (6000, 150))
    assert placing.line_near(elements, (1500, 2000), 100, "ground") == (None, None)
    assert placing.line_near(elements, (3500, 130), 100, "loft") == (None, None)
    with pytest.raises(ValueError, match="parallel"):
        placing.aligned(elements, ((0, 2000), (10, 2000)), walls["i"], line)
    with pytest.raises(ValueError, match="leave its wall"):
        placing.aligned(elements, ((9000, 0), (9000, 10)), walls["ws2"], jamb)


def test_align_takes_a_grid_for_its_reference_and_moves_a_grid_onto_a_wall():
    """Revit's Align with grids: a wall's face onto a grid line, and a grid onto a wall's
    face. Grids cross every level, so Align picks them in any level's plan."""
    project = box()
    elements = project["elements"]
    walls = by_id(elements)
    grid = {"id": "grid_1", "name": "1", "start": [2000, -1500], "end": [2000, 5500]}
    for storey in ("ground", "loft"):
        picked, line = placing.line_near(elements, (2010, -1000), 100, storey, grids=[grid])
        assert picked == {"kind": "grid", **grid} and line == ((2000, -1500), (2000, 5500))
    # Where a wall's face is nearer, the face is picked, as before.
    picked, _ = placing.line_near(elements, (2960, 2000), 100, "ground", grids=[grid])
    assert picked["id"] == "i"
    # The interior wall's left face (x = 2950) onto the grid.
    face = placing.nearest_line(walls["i"], (2960, 2000))
    (inner,) = placing.aligned(elements, line, walls["i"], face)
    assert inner["start"] == [2050, 0] and inner["end"] == [2050, 4000]
    # The grid onto the east wall's inside face (x = 5850): it moves square to itself.
    inside = placing.nearest_line(walls["e"], (5860, 2000))
    (moved,) = placing.aligned(elements, inside, picked_grid := {"kind": "grid", **grid}, line)
    assert moved == {"id": "grid_1", "name": "1", "start": [5850, -1500], "end": [5850, 5500]}
    Project.model_validate(dict(project, grids=[moved]))  # what `tetragon apply` checks
    assert placing.aligned(elements, line, picked_grid, line) == []
    with pytest.raises(ValueError, match="parallel"):
        placing.aligned(elements, ((0, 2000), (10, 2000)), picked_grid, line)


def test_temporary_dimensions_measure_a_wall_to_its_neighbours_and_typing_moves_it():
    project = box()
    elements = project["elements"]
    walls = by_id(elements)
    dims = placing.selection_dimensions(elements, walls["i"])
    assert [(d["to"], d["value"]) for d in dims] == [("w", 3000), ("e", 3000)]
    to_west = dims[0]
    assert to_west["start"] == (3000, 2000) and to_west["end"] == (0, 2000)
    (inner,) = placing.dimension_edit(elements, to_west, 2000)
    assert inner["start"] == [2000, 0] and inner["end"] == [2000, 4000]
    # The south wall has a neighbour on one side only; moving it drags its joined walls.
    (to_north,) = placing.selection_dimensions(elements, walls["s"])
    assert to_north["to"] == "n" and to_north["value"] == 4000
    out = by_id(placing.dimension_edit(elements, to_north, 4500))
    assert out["s"]["start"] == [0, -500] and out["i"]["start"] == [3000, -500]
    assert out["we"]["offset_mm"] == 2000
    with_records(project, list(out.values()))
    assert placing.dimension_edit(elements, to_north, 4000) == []
    with pytest.raises(ValueError, match="positive"):
        placing.dimension_edit(elements, to_north, 0)


def test_temporary_dimensions_of_an_opening_run_from_the_walls_beside_it_outside_its_wall():
    project = box()
    elements = project["elements"]
    walls = by_id(elements)
    assert placing.opening_stops(elements, walls["s"]) == [0, 3000, 6000]
    before, after = placing.selection_dimensions(elements, walls["ws1"])
    assert (before["value"], after["value"]) == (1300, 1700)  # to its centre, 1300 along
    # Drawn 600 outside the wall's exterior face: the right of start→end, -y here.
    assert before["start"] == (0, -750) and before["end"] == (1300, -750)
    (moved,) = placing.dimension_edit(elements, before, 1000)
    assert moved["offset_mm"] == 500
    (moved,) = placing.dimension_edit(elements, after, 500)
    assert moved["offset_mm"] == 2000
    with pytest.raises(ValueError, match="leave its wall"):
        placing.dimension_edit(elements, before, 100)
    assert [d["value"] for d in placing.selection_dimensions(elements, walls["ws2"])] == [
        1500,
        1500,
    ]
    assert placing.selection_dimensions(elements, {"kind": "roof", "id": "r"}) == []


def test_floor_plans_are_named_after_their_level_and_cut_above_it():
    project = box()
    assert placing.planned_levels(project) == {"ground"}
    loft = placing.floor_plan(project, "loft")
    assert loft["title"] == "Loft" and loft["position_mm"] == 4200 and loft["id"] == "plan_1"
    again = placing.floor_plan(project, "ground")
    assert again["title"] == "Ground" and again["position_mm"] == 1200
    data = dict(project, drawings=project["drawings"] + [loft, dict(again, id="plan_2")])
    assert placing.floor_plan(data, "ground")["title"] == "Ground(1)"
    low = dict(project, storeys=[dict(project["storeys"][0], height_mm=2000)])
    assert placing.floor_plan(low, "ground")["position_mm"] == 1000  # halfway up a low level
    from tetragon.view_tools import view_spec

    saved = Project.model_validate(data).model_dump(mode="json")
    assert view_spec(saved["drawings"][1], saved)["level"] == "loft"


def test_gutters_hang_under_the_eaves_a_roof_type_has():
    roof = {"kind": "roof", "id": "r", "storey": "ground", "origin": [0, 0], "length_mm": 6000,
            "width_mm": 4000, "eaves_mm": 3000, "pitch_deg": 45, "thickness_mm": 200,
            "overhang_mm": 400, "roof_type": "gable"}  # fmt: skip
    low, high = placing.roof_eaves(roof)
    # A gable drains to its long sides, which run out over the overhang and drop with it.
    assert low["line"] == ((-400, -400), (6400, -400)) and low["inward"] == (0, 1)
    assert high["line"] == ((6400, 4400), (-400, 4400)) and high["inward"] == (0, -1)
    assert low["z"] == 2600 and low["bottom"] == round(2600 - 200 * 2**0.5, 1)
    assert [e["edge"] for e in placing.roof_eaves(dict(roof, roof_type="mono"))] == ["low"]
    flat = placing.roof_eaves(dict(roof, roof_type="flat", pitch_deg=0))
    assert len(flat) == 4 and flat[0]["z"] == 3000 and flat[0]["bottom"] == 2800
    # Turned 90°: the low side runs up the page, the roof to its left (-x).
    turned = placing.roof_eaves(dict(roof, rotation_deg=90))[0]
    assert turned["line"] == ((400, -400), (400, 6400)) and turned["inward"] == (-1, 0)
    from tetragon.families import PRESETS

    path = placing.eave_gutter(low, PRESETS["half-round-gutter"]["profile"])
    # A 150 wide half-round: its centre 37.5 outside the edge, its rim under the roof.
    assert path == [[-400, -437.5, low["bottom"]], [6400, -437.5, low["bottom"]]]
    record = {"kind": "gutter", "id": "g", "storey": "ground", "path": path,
              "profile": PRESETS["half-round-gutter"]["profile"]}  # fmt: skip
    project = box()
    Project.model_validate(dict(project, elements=project["elements"] + [roof, record]))


def test_a_two_cut_plumb_eave_hangs_its_gutter_on_the_fascia():
    roof = {"kind": "roof", "id": "r", "storey": "ground", "origin": [0, 0], "length_mm": 6000,
            "width_mm": 4000, "eaves_mm": 3000, "pitch_deg": 45, "thickness_mm": 200,
            "overhang_mm": 400, "roof_type": "gable", "rafter_cut": "two_cut_plumb"}  # fmt: skip
    low, _ = placing.roof_eaves(roof)
    # Revit's Two Cut - Plumb: a 20 mm plumb fascia at the drip, then level to the underside.
    assert low["z"] == 2600 and low["bottom"] == 2580 and low["fascia"]
    deep = placing.roof_eaves(dict(roof, fascia_depth_mm=500))[0]
    assert deep["bottom"] == round(2600 - 200 * 2**0.5, 1)  # no deeper than the slab
    from tetragon.families import PRESETS

    profile = PRESETS["half-round-gutter"]["profile"]
    path = placing.eave_gutter(low, profile)
    # Its back against the fascia (half of 150 outside the edge), its rim at the fascia's foot.
    assert path == [[-400, -475, 2580], [6400, -475, 2580]]
    record = {"kind": "gutter", "id": "g", "storey": "ground", "path": path, "profile": profile}
    project = box()
    Project.model_validate(dict(project, elements=project["elements"] + [roof, record]))
    assert placing.gutter_eave(roof, record) == "low"
    # Back to a plumb cut through the slab: the gutter follows, tucked under the edge again.
    (moved,) = placing.gutters_following([roof, record], [dict(roof, rafter_cut="plumb")])
    under = round(2600 - 200 * 2**0.5, 1)
    assert moved["path"] == [[-400, -437.5, under], [6400, -437.5, under]]
    # The Roof tool's Rafter Cut; a flat roof has none.
    made = placing.roof([], (0, 0), (6000, 0), (0, 4000), "ground", None, 3000, "two_cut_plumb")
    assert made["rafter_cut"] == "two_cut_plumb"
    flat = {"kind": "roof", "id": "f", "storey": "ground", "roof_type": "flat", "pitch_deg": 0}
    assert "rafter_cut" not in placing.roof([], (0, 0), (6000, 0), (0, 4000), "ground", flat,
                                            3000, "two_cut_plumb")  # fmt: skip
    with pytest.raises(ValidationError, match="A flat roof has no rafter cut"):
        Project.model_validate(dict(project, elements=[dict(roof, roof_type="flat", pitch_deg=0)]))
    # Left out at its defaults, so older files read and write as before.
    saved = Project.model_validate(dict(project, elements=[dict(roof, rafter_cut="plumb")]))
    assert "rafter_cut" not in saved.model_dump(mode="json")["elements"][0]
    assert "fascia_depth_mm" not in saved.model_dump(mode="json")["elements"][0]


def test_a_wall_sweep_runs_on_the_picked_walls_exterior_faces():
    def wall(id, start, end):
        return {"kind": "wall", "id": id, "storey": "ground", "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 300}  # fmt: skip

    house = [wall("s", [0, 0], [6000, 0]), wall("e", [6000, 0], [6000, 4000]),
             wall("n", [6000, 4000], [0, 4000]), wall("w", [0, 4000], [0, 0])]  # fmt: skip
    ring = [[-150, -150, 2850], [-150, 4150, 2850], [6150, 4150, 2850], [6150, -150, 2850],
            [-150, -150, 2850]]  # fmt: skip
    # Round a house, closed, the walls on its right (a profile's +x projects out), picked
    # either way round.
    assert placing.sweep_along_walls(house, 2850) == ring
    assert placing.sweep_along_walls(house[::-1], 2850) == ring
    # Open runs end at the end walls' ends; one wall runs its face, end to start.
    assert placing.sweep_along_walls(house[:2], 2850) == [
        [6150, 4000, 2850], [6150, -150, 2850], [0, -150, 2850]]  # fmt: skip
    assert placing.sweep_along_walls(house[1:2], 2850) == [[6150, 4000, 2850], [6150, 0, 2850]]
    with pytest.raises(ValueError, match="don't meet: pick them in order"):
        placing.sweep_along_walls([house[0], house[2]], 2850)
    from tetragon.families import PRESETS

    cornice = {"kind": "cornice", "id": "c", "storey": "ground", "path": ring,
               "profile": PRESETS["masonry-cornice"]["profile"]}  # fmt: skip
    Project.model_validate(dict(box(), elements=[*house, cornice]))


def l_house():
    corners = [(0, 0), (8000, 0), (8000, 3000), (4000, 3000), (4000, 6000), (0, 6000)]
    return [{"kind": "wall", "id": f"w{i}", "storey": "ground", "start": list(a),
             "end": list(corners[(i + 1) % 6]), "height_mm": 2800, "thickness_mm": 300,
             "role": "exterior"} for i, a in enumerate(corners)]  # fmt: skip


def test_roof_by_footprint_picks_walls_and_attaches_them():
    walls = l_house()
    roof, attached = placing.roof_by_walls(walls, walls, "ground", None, 500, "two_cut_plumb")
    # On the walls' outer faces, anticlockwise, every edge sloping, 500 out past them.
    assert roof["outline"] == [[-150, -150], [8150, -150], [8150, 3150], [4150, 3150],
                               [4150, 6150], [-150, 6150]]  # fmt: skip
    assert roof["roof_type"] == "outline" and roof["overhang_mm"] == 500
    assert "gable_edges" not in roof and roof["rafter_cut"] == "two_cut_plumb"
    # Its underside meets the walls' top at their outer faces: 35° and 200 thick by default.
    assert roof["eaves_mm"] == round(2800 + 200 / math.cos(math.radians(35)), 3)
    # The walls attached: capped by it, raised past its ridge (the wing is 3300 wide).
    ridge = roof["eaves_mm"] + 1650 * math.tan(math.radians(35))
    assert all(w["cap_by"] == [roof["id"]] and w["height_mm"] >= ridge for w in attached)
    # Picked clockwise, the footprint comes out the same.
    again, _ = placing.roof_by_walls(walls, walls[::-1], "ground", None, 500)
    assert sorted(map(tuple, again["outline"])) == sorted(map(tuple, roof["outline"]))
    project = box()
    data = dict(project, elements=attached + [roof])
    saved = Project.model_validate(data).model_dump(mode="json")
    assert saved["elements"][-1]["overhang_mm"] == 500
    # Its edges at the faces make eaves that run out to the overhang's corners.
    first = placing.roof_eaves(roof)[0]
    assert first["line"] == ((-650, -650), (8650, -650)) and first["fascia"]
    with pytest.raises(ValueError, match="parallel: pick the walls in order"):
        placing.roof_by_walls(walls, [walls[0], walls[0], walls[2]], "ground")


def test_the_type_selector_offers_revits_basic_wall_types():
    names = [name for name, _, _ in placing.built_in_types("wall")]
    assert "Interior - 100 mm Partition" in names and "Exterior - 360 mm Masonry" in names
    assert placing.built_in_types("wall", ["Interior - 100 mm Partition"])[-1][0] != (
        "Interior - 100 mm Partition"
    )
    assert placing.built_in_types("window") == []
    # The Door tool offers Revit's cased opening, a type's values like any other's.
    assert placing.built_in_types("door") == [
        ("Opening 900 x 2100 mm", "builtin:Opening 900 x 2100 mm", 0)
    ]
    assert placing.built_in_types("door", ["Opening 900 x 2100 mm"]) == []
    opening = placing.built_in_record("door", "builtin:Opening 900 x 2100 mm")
    assert placing.type_values(opening, "door")["door_type"] == "opening"
    template = placing.built_in_record("wall", "builtin:Interior - 100 mm Partition")
    record = placing.wall([], (0, 0), (3000, 0), "ground", template, 2400)
    assert (record["role"], record["thickness_mm"], record["height_mm"]) == ("interior", 100, 2400)
    assert placing.built_in_record("wall", "wall_1") is None
    project = box()
    Project.model_validate(dict(project, elements=project["elements"] + [record]))


def test_attach_top_caps_walls_by_the_roof_or_floor_over_them_and_detach_lets_go():
    project = box()
    roof = {"kind": "roof", "id": "r", "storey": "loft", "origin": [-150, -150],
            "length_mm": 6300, "width_mm": 4300, "eaves_mm": 300, "pitch_deg": 45,
            "thickness_mm": 200, "overhang_mm": 300, "roof_type": "gable"}  # fmt: skip
    knee = {"kind": "wall", "id": "k", "storey": "loft", "start": [0, 1000], "end": [6000, 1000],
            "height_mm": 1000, "thickness_mm": 100, "role": "interior"}  # fmt: skip
    storeys = project["storeys"]
    # The ridge: 3000 (loft) + 300 + 2150 (half the width at 45°).
    assert placing.element_top(roof, storeys) == 3000 + 300 + 2150
    (attached,) = placing.attached_tops([knee], roof, storeys)
    assert attached["cap_by"] == ["r"] and attached["height_mm"] == 300 + 2150 + 1
    assert placing.attached_tops([attached], roof, storeys)[0]["cap_by"] == ["r"]  # once
    Project.model_validate(dict(project, elements=[*project["elements"], roof, attached]))
    (free,) = placing.detached_tops([attached], roof, storeys)
    assert free["cap_by"] == [] and free["height_mm"] == 4000  # the loft's height
    assert placing.detached_tops([knee], roof, storeys) == []  # not attached to it
    floor = {"kind": "slab", "id": "f", "storey": "loft", "outline": [[0, 0], [6000, 0],
             [6000, 4000], [0, 4000]], "thickness_mm": 250, "base_mm": -250}  # fmt: skip
    partition = dict(project["elements"][4])  # the ground floor's interior wall
    (under,) = placing.attached_tops([partition], floor, storeys)
    assert under["cap_by"] == ["f"] and under["height_mm"] == 3001
    with pytest.raises(ValueError, match="roof, floor or sweep"):
        placing.attached_tops([knee], project["elements"][0], storeys)


def test_attach_base_stands_walls_on_the_roof_or_floor_under_them_and_detach_lets_go():
    """Revit's Attach Top/Base with Base: the wall stands on the element (Wall.base_by), its
    base lowered to reach the element's lowest point with its top kept; detached from all it
    goes back onto its level."""
    project = box()
    storeys = project["storeys"]
    annex = {"kind": "roof", "id": "r", "storey": "ground", "origin": [-150, -150],
             "length_mm": 6300, "width_mm": 4300, "eaves_mm": 2700, "pitch_deg": 30,
             "thickness_mm": 200, "overhang_mm": 300, "roof_type": "gable"}  # fmt: skip
    wall = {"kind": "wall", "id": "lw", "storey": "loft", "start": [3000, 500],
            "end": [3000, 3500], "height_mm": 1500, "thickness_mm": 100}  # fmt: skip
    assert placing.element_bottom(annex, storeys) == 2700
    (stood,) = placing.attached_bases([wall], annex, storeys)
    # The loft at 3000: the base drops to just under the eaves, the top stays at 4500.
    assert stood["base_by"] == ["r"] and stood["base_mm"] == -301
    assert stood["base_mm"] + stood["height_mm"] == 1500
    assert placing.attached_bases([stood], annex, storeys)[0]["base_by"] == ["r"]  # once
    Project.model_validate(dict(project, elements=[*project["elements"], annex, stood]))
    (free,) = placing.detached_bases([stood], annex, storeys)
    assert (free["base_by"], free["base_mm"], free["height_mm"]) == ([], 0, 1500)
    assert placing.detached_bases([wall], annex, storeys) == []  # not attached to it
    # A floor whose underside lies above the wall's base: the base stays, the cut does the rest.
    floor = {"kind": "slab", "id": "f", "storey": "loft", "outline": [[0, 0], [6000, 0],
             [6000, 4000], [0, 4000]], "thickness_mm": 150, "base_mm": 100}  # fmt: skip
    (on,) = placing.attached_bases([wall], floor, storeys)
    assert (on["base_by"], on["base_mm"], on["height_mm"]) == (["f"], 0, 1500)
    with pytest.raises(ValueError, match="roof, floor or sweep"):
        placing.attached_bases([wall], project["elements"][0], storeys)
    capped = {**wall, "cap_by": ["r"]}
    with pytest.raises(ValueError, match="top is attached to r already"):
        placing.attached_bases([capped], annex, storeys)


def test_a_door_opens_to_the_side_of_the_wall_the_cursor_is_on():
    wall = {"kind": "wall", "id": "w", "storey": "ground", "start": [0, 0], "end": [4000, 0],
            "height_mm": 3000, "thickness_mm": 300}  # fmt: skip
    inside = placing.opening([wall], "door", wall, (2000, 100))
    outside = placing.opening([wall], "door", wall, (2000, -100))
    # Left of the wall's start to end is inside ("in"), right of it its exterior ("out").
    assert inside["swing"] == "in" and outside["swing"] == "out"
    assert "swing" not in placing.opening([wall], "door", wall, (2000, 0.5))  # its type's
    assert "swing" not in placing.opening([wall], "window", wall, (2000, 100))
    # The preview: the leaf open at 90° from its hinge, to that side, and the arc back.
    ((hinge, open_edge, *arc),) = placing.swing_preview(inside, wall)
    assert hinge == (1500, 0) and [round(v) for v in open_edge] == [1500, 1000]
    assert arc[0] == open_edge and [round(v) for v in arc[-1]] == [2500, 0]  # back to closed
    ((_, edge, *_),) = placing.swing_preview(dict(outside, hinge="right"), wall)
    assert [round(v) for v in edge] == [2500, -1000]
    pair = placing.swing_preview(dict(inside, leaves=2), wall)
    assert [p[0] for p in pair] == [(1500, 0), (2500, 0)]


def test_flip_hand_and_facing_swap_the_selected_doors_hinge_and_swing():
    project = box()
    doors = [e for e in project["elements"] if e["kind"] == "door"]
    (hand,) = placing.flipped(project["elements"], [doors[0]["id"], "s"], "hand")
    assert hand["hinge"] == ("right" if doors[0].get("hinge", "left") == "left" else "left")
    (facing,) = placing.flipped([hand], [hand["id"]], "facing")
    assert facing["swing"] == ("out" if hand.get("swing", "in") == "in" else "in")
    assert placing.flipped([facing], [facing["id"]], "facing")[0]["swing"] == hand.get(
        "swing", "in"
    )
    with pytest.raises(ValueError, match="Select doors"):
        placing.flipped(project["elements"], ["s"], "hand")  # a wall


def test_flip_hand_mirrors_a_windows_panes_and_flip_facing_leaves_windows():
    """Revit's Flip Hand on a window mirrors it: a narrow casement left of a wide one moves to
    the right, with its bars; twice is as it was. A window faces its wall's exterior, so Flip
    Facing takes only the doors of a selection."""
    window = Project.model_validate(
        {"id": "p", "name": "P",
         "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
         "elements": [
             {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0],
              "height_mm": 3000},
             {"kind": "window", "id": "n", "storey": "g", "host": "w", "offset_mm": 1000,
              "width_mm": 1500, "height_mm": 1500, "columns": 2, "column_ratios": [1, 2],
              "glazing_bars": {"vertical": [0.25, 0.5]},
              "pane_overrides": [{"column": 0, "row": 1, "glazing_bars": None}]},
             {"kind": "window", "id": "even", "storey": "g", "host": "w", "offset_mm": 3000,
              "width_mm": 1200, "height_mm": 1500},
             {"kind": "door", "id": "d", "storey": "g", "host": "w", "offset_mm": 4500,
              "width_mm": 900, "height_mm": 2100},
         ]}
    ).model_dump(mode="json")  # fmt: skip
    elements = window["elements"]
    (hand,) = placing.flipped(elements, ["n"], "hand")
    assert hand["column_ratios"] == [2, 1]
    assert hand["glazing_bars"]["vertical"] == [0.5, 0.75]
    assert hand["pane_overrides"] == [{"column": 1, "row": 1, "glazing_bars": None}]
    assert placing.flipped([hand], ["n"], "hand") == [elements[1]]
    Project.model_validate({**window, "elements": [elements[0], hand]})
    # A window the same either way flips to itself: nothing to save.
    with pytest.raises(ValueError, match="same either way"):
        placing.flipped(elements, ["even"], "hand")
    (door,) = placing.flipped(elements, ["even", "d"], "hand")
    assert door["id"] == "d"  # with a door, the symmetric window is left out
    with pytest.raises(ValueError, match="faces its wall's exterior"):
        placing.flipped(elements, ["n"], "facing")
    assert [r["id"] for r in placing.flipped(elements, ["n", "d"], "facing")] == ["d"]


def test_edit_boundary_moves_adds_and_removes_corners_keeping_a_roofs_gables():
    floor = {"kind": "slab", "id": "f", "storey": "ground", "thickness_mm": 200,
             "outline": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}  # fmt: skip
    points, edges = placing.boundary(floor)
    points[2] = (6500, 4500)  # a corner moved
    points, edges = placing.vertex_inserted(points, edges, 0, (3000, -500))
    assert edges == [0, 0, 1, 2, 3]
    edited = placing.boundary_edited(floor, points, edges)
    assert edited["outline"] == [[0, 0], [3000, -500], [6000, 0], [6500, 4500], [0, 4000]]
    points, edges = placing.vertex_removed(points, edges, 1)
    assert edges == [0, 1, 2, 3]
    with pytest.raises(ValueError, match="three corners"):
        placing.vertex_removed(points[:3], edges[:3], 0)
    # A roof by footprint, turned and moved: the sketch is in plan, the outline stays local,
    # and the gable on edge 1 stays on the edge it came from.
    roof = {"kind": "roof", "id": "r", "storey": "ground", "roof_type": "outline",
            "origin": [1000, 500], "rotation_deg": 90, "outline": [[0, 0], [8000, 0],
            [8000, 5000], [0, 5000]], "gable_edges": [1], "pitch_deg": 40, "eaves_mm": 3000,
            "overhang_mm": 0, "length_mm": 8000, "width_mm": 5000}  # fmt: skip
    points, edges = placing.boundary(roof)
    assert [tuple(round(v) for v in p) for p in points] == [(1000, 500), (1000, 8500),
                                                             (-4000, 8500), (-4000, 500)]  # fmt: skip
    points, edges = placing.vertex_inserted(points, edges, 0, (2000, 4500))  # a bay
    edited = placing.boundary_edited(roof, points, edges)
    assert edited["outline"][1] == [4000, -1000] and edited["gable_edges"] == [2]
    assert edited["origin"] == [1000, 500] and edited["rotation_deg"] == 90
    project = box()
    Project.model_validate(dict(project, elements=project["elements"] + [edited]))
    flipped = [points[0], points[3], points[2], points[1]]
    with pytest.raises(ValueError, match="inside out"):
        placing.boundary_edited(roof, flipped, [0, 1, 2, 3])
    with pytest.raises(ValueError, match="a floor, a ceiling or a roof by footprint"):
        placing.boundary(project["elements"][0])


def test_a_stair_climbs_to_the_level_above_from_the_middle_of_its_first_riser():
    import math

    project = box()
    layout = placing.stair_layout(project, "ground", (3000, 500), [(3000, 2000)])
    # 3000 to the loft: 17 risers of 176.5, each going 280, in one run up the page.
    assert (layout["risers"], layout["placed"], layout["riser_mm"]) == (17, 17, 176.471)
    (run,) = layout["runs"]
    assert layout["prefix"] == "stair_1" and run["prefix"] == "stair_1_run_1"
    assert run["origin_mm"] == [2510, 500, 0] and run["rotation_deg"] == 0  # its left side
    assert run["risers"] == 17 and run["rise_mm"] == 3000 and layout["landings"] == []
    # Drawn east, it turns: its local +y (the climb) runs along +x.
    east = placing.stair_layout(project, "ground", (1000, 2000), [(3000, 2000)], width_mm=1000)
    (run,) = east["runs"]
    assert run["rotation_deg"] == 270 and run["origin_mm"] == [1000, 2500, 0]
    a = math.radians(run["rotation_deg"])
    assert (round(-math.sin(a)), round(math.cos(a))) == (1, 0)
    outline, *risers = placing.stair_outline(east)
    assert [tuple(round(v) for v in p) for p in outline[:3]] == [(1000, 2500), (1000, 1500),
                                                                (5760, 1500)]  # fmt: skip
    assert len(risers) == 16
    # The top level climbs its own height; the next free name skips taken ones.
    taken = dict(project, elements=project["elements"] + [{"id": "stair_1_run_1_tread_0"}])
    top = placing.stair_layout(taken, "loft", (0, 0), [(0, 1)])
    assert top["risers"] == 23 and top["prefix"] == "stair_2"
    with pytest.raises(ValueError, match="direction"):
        placing.stair_layout(project, "ground", (0, 0), [(0, 0.5)])


def test_a_stair_turns_off_a_landing_toward_the_next_pick_as_revit_sketches_runs():
    project = box()
    riser = 3000 / 17
    # A first run of eight risers (2240 up the page), then a landing 980 deep.
    up = [(1000, 500 + 8 * 280)]
    partial = placing.stair_layout(project, "ground", (1000, 500), up, complete=False)
    assert partial["placed"] == 8 and len(partial["runs"]) == 1
    (landing,) = partial["landings"]
    assert landing["outline"] == [[510, 2740], [1490, 2740], [1490, 3720], [510, 3720]]
    assert landing["base_mm"] == round(8 * riser, 1) - 150 and landing["id"] == "stair_1_landing_1"
    # Left of the landing: the second run climbs west from its left side with what remains.
    left = placing.stair_layout(project, "ground", (1000, 500), up + [(-2000, 3230)])
    first, second = left["runs"]
    assert (first["risers"], second["risers"], left["placed"]) == (8, 9, 17)
    assert second["origin_mm"] == [510, 2740, round(8 * riser, 1)]
    assert second["rotation_deg"] == 90 and second["prefix"] == "stair_1_run_2"
    # Right: it climbs east from the landing's far right corner; ahead: straight on.
    right = placing.stair_layout(project, "ground", (1000, 500), up + [(4000, 3230)])
    assert right["runs"][1]["origin_mm"][:2] == [1490, 3720]
    assert right["runs"][1]["rotation_deg"] == 270
    ahead = placing.stair_layout(project, "ground", (1000, 500), up + [(1000, 9000)])
    assert ahead["runs"][1]["origin_mm"][:2] == [510, 3720]
    assert ahead["runs"][1]["rotation_deg"] == 0
    # A run that would leave a single riser takes it too.
    near = placing.stair_layout(project, "ground", (1000, 500), [(1000, 500 + 16 * 280)],
                                complete=False)  # fmt: skip
    assert near["placed"] == 17 and near["landings"] == []
    assert len(placing.stair_outline(left)) == 2 + 7 + 8 + 1  # outlines, risers, landing


def test_a_stairs_parts_are_one_stair():
    elements = [{"id": "stair_1_run_1_tread_0"}, {"id": "wall"}, {"id": "stair_1_landing_1"},
                {"id": "stair_12_run_1_riser_0"}, {"id": "stairwell"}]  # fmt: skip
    assert placing.stairs(elements) == {
        "stair_1": ["stair_1_run_1_tread_0", "stair_1_landing_1"],
        "stair_12": ["stair_12_run_1_riser_0"],
    }
    assert placing.stair_of("stairwell") is None and placing.stair_of("wall") is None


def test_apply_takes_a_stair_element_drawn_run_by_run(tmp_path):
    import json
    import subprocess
    import sys

    from tetragon.storage import Workspace

    project = box()
    saved = Workspace(tmp_path).save(Project.model_validate(project))
    layout = placing.stair_layout(project, "ground", (1000, 500), [(1000, 2740), (-2000, 3230)])
    stair = placing.stair_record(layout)
    batch = tmp_path / "batch.json"

    def apply(record, revision):
        batch.write_text(json.dumps({"elements": [record]}))
        return subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), "apply", "box",
             str(batch), "--revision", str(revision)], capture_output=True, text=True,
        )  # fmt: skip

    done = apply(stair, saved.revision)
    assert done.returncode == 0, done.stderr
    (kept,) = [e for e in json.loads(done.stdout)["elements"] if e["kind"] == "stair"]
    assert [r["risers"] for r in kept["runs"]] == [8, 9] and len(kept["landings"]) == 1
    # A landing out of step with its run is refused.
    broken = dict(stair, landings=[dict(stair["landings"][0], top_mm=900)])
    done = apply(broken, saved.revision + 1)
    assert done.returncode != 0 and "landing 1 must be at the top" in done.stderr + done.stdout


def test_copied_and_mirrored_stairs_stay_one_stair_under_a_new_name():
    project = box()
    layout = placing.stair_layout(project, "ground", (1000, 500), [(1000, 2000)])
    run = layout["runs"][0]
    parts = [
        {"kind": "slab", "id": f"{run['prefix']}_tread_0", "storey": "ground",
         "outline": [[0, 0], [10, 0], [10, 10]], "base_mm": 0, "thickness_mm": 30},
        {"kind": "slab", "id": "stair_1_landing_1", "storey": "ground",
         "outline": [[0, 0], [10, 0], [10, 10]], "base_mm": 0, "thickness_mm": 30},
    ]  # fmt: skip
    elements = project["elements"] + parts
    ids = [p["id"] for p in parts]
    copies = placing.copied(elements, ids + ["s"], 0, 5000)
    assert sorted(c["id"] for c in copies) == ["stair_2_landing_1", "stair_2_run_1_tread_0",
                                               "wall_1"]  # fmt: skip
    mirrored = placing.mirrored_all(elements, ids, (5000, 0), (5000, 1))
    assert {m["id"] for m in mirrored} == {"stair_2_landing_1", "stair_2_run_1_tread_0"}


def test_sheets_number_on_from_the_commonest_prefix():
    project = box()
    assert placing.next_sheet_number(project) == "A-101"  # its plan has no number yet
    drawings = [{"id": i, "sheet_number": n} for i, n in
                (("a", "A-101"), ("b", "A-102"), ("c", "S-001"), ("d", ""), ("e", "A-104"))]  # fmt: skip
    assert placing.next_sheet_number({"drawings": drawings}) == "A-105"
    assert placing.next_sheet_number({"drawings": drawings[2:4]}) == "S-002"
    sheet = placing.on_sheet(project["drawings"][0], " A-101 ", "A2")
    assert (sheet["sheet_number"], sheet["paper"], sheet["detail"]) == (
        "A-101",
        "A2",
        "architectural",
    )
    Project.model_validate(dict(project, drawings=[sheet]))


def test_views_are_renamed_uniquely_within_their_view_type():
    project = three_levels()
    project["drawings"].append({"id": "south", "title": "South", "kind": "elevation", "axis": "y",
                                "direction": -1})  # fmt: skip
    assert placing.view_renamed(project, "plan", "  Stueplan ")["title"] == "Stueplan"
    with pytest.raises(ValueError, match="First is in use already"):
        placing.view_renamed(project, "plan", "First")
    # An elevation may share a plan's name, as in Revit; an empty name is refused.
    assert placing.view_renamed(project, "south", "First")["title"] == "First"
    with pytest.raises(ValueError, match="needs a name"):
        placing.view_renamed(project, "south", " ")
    with pytest.raises(ValueError, match="no view"):
        placing.view_renamed(project, "gone", "Gone")


def test_duplicate_view_copies_a_view_with_or_without_its_detailing():
    project = three_levels()
    note = {"id": "note_1", "kind": "note", "text": "Bath", "points": [[1000, 1000, 0]]}
    project["drawings"][0].update(sheet_number="A-101", annotations=[note])
    copy = placing.view_duplicated(project, "plan")
    assert (copy["id"], copy["title"], copy["sheet_number"]) == ("plan_3", "Ground plan Copy 1", "")
    assert copy["annotations"] == [] and copy["position_mm"] == 1200 and copy["kind"] == "plan"
    detailed = placing.view_duplicated(dict(project, drawings=[*project["drawings"], copy]), "plan",
                                       detailing=True)  # fmt: skip
    assert detailed["title"] == "Ground plan Copy 2" and detailed["annotations"] == [note]
    assert detailed["id"] == "plan_4"
    Project.model_validate(dict(project, drawings=[*project["drawings"], copy, detailed]))
    with pytest.raises(ValueError, match="no view"):
        placing.view_duplicated(project, "gone")


def test_sheets_are_renamed_with_a_number_of_their_own():
    project = three_levels()
    project["drawings"][0]["sheet_number"] = "A-101"
    project["sheets"] = [placing.new_sheet(project, ["plan_1", "plan_2"], "A-102", "Upper")]
    sheet = placing.sheet_renamed(project, "sheet_1", " A-201 ", " Upper floors ")
    assert (sheet["number"], sheet["name"], sheet["views"]) == (
        "A-201", "Upper floors", project["sheets"][0]["views"]
    )  # fmt: skip
    assert placing.sheet_renamed(project, "sheet_1", "A-102", "Same")["number"] == "A-102"
    with pytest.raises(ValueError, match="A-101 is in use"):
        placing.sheet_renamed(project, "sheet_1", "A-101", "Upper")
    with pytest.raises(ValueError, match="1 to 30"):
        placing.sheet_renamed(project, "sheet_1", "", "Upper")
    # A view's own sheet: its name is the view's, its number may go.
    plan = placing.sheet_renamed(project, "plan", "A-100", "Stueplan", view=True)
    assert (plan["sheet_number"], plan["title"]) == ("A-100", "Stueplan")
    assert (
        placing.sheet_renamed(project, "plan", "", "Ground plan", view=True)["sheet_number"] == ""
    )
    with pytest.raises(ValueError, match="A-102 is in use"):
        placing.sheet_renamed(project, "plan", "A-102", "Ground plan", view=True)
    with pytest.raises(ValueError, match="First is in use"):
        placing.sheet_renamed(project, "plan", "A-101", "First", view=True)
    saved = dict(project, sheets=[sheet], drawings=[plan, *project["drawings"][1:]])
    Project.model_validate(saved)


def test_views_and_sheets_deleted_from_the_browser():
    project = three_levels()
    project["sheets"] = [placing.new_sheet(project, ["plan_1", "plan_2"], "A-102", "Upper")]
    batch, label = placing.views_deleted(project, ["plan_1"])
    assert (batch, label) == ({"remove_drawings": ["plan_1"], "remove_sheets": []},
                              "Delete View: First")  # fmt: skip
    assert placing.views_deleted(project, (), ["sheet_1"])[1] == "Delete Sheet: A-102 - Upper"
    batch, label = placing.views_deleted(project, ["plan_1", "plan_2", "plan_1"], ["sheet_1"])
    assert (
        batch["remove_drawings"] == ["plan_1", "plan_2"] and label == "Delete 2 views and 1 sheet"
    )
    assert placing.views_deleted(project, ["plan_1", "plan_2"])[1] == "Delete 2 views"
    with pytest.raises(ValueError, match="no view or sheet gone"):
        placing.views_deleted(project, ["gone"])
    with pytest.raises(ValueError, match="Select the views"):
        placing.views_deleted(project)


def test_freecad_processes_get_no_keys_or_unrelated_environment():
    from tetragon.subtasks import freecad_environment

    env = freecad_environment({"PATH": "/bin", "HOME": "/h", "TETRAGON_DATAFORDELER_API_KEY": "k",
                               "AWS_SECRET_ACCESS_KEY": "s", "PYTHONPATH": "/elsewhere"})  # fmt: skip
    assert env["PATH"] == "/bin" and env["HOME"] == "/h" and env["QT_QPA_PLATFORM"] == "offscreen"
    assert "TETRAGON_DATAFORDELER_API_KEY" not in env and "AWS_SECRET_ACCESS_KEY" not in env
    assert env["PYTHONPATH"].endswith("src")


def stair_parts(layout):
    """The parts `tetragon stair` makes of a layout."""
    from tetragon.stair_details import closed_stair_flight_parts

    parts = []
    for run in layout["runs"]:
        run = dict(run)
        parts += closed_stair_flight_parts(
            run.pop("prefix"), run.pop("storey"), run.pop("origin_mm"), {}, **run
        )
    from tetragon.models import Slab

    return parts + [Slab.model_validate(s).model_dump(mode="json") for s in layout["landings"]]


def test_a_stair_reads_back_from_its_parts_and_redraws_with_new_values():
    project = box()
    picks = [(1000, 500 + 6 * 280), (5000, 2770)]
    layout = placing.stair_layout(project, "ground", (1000, 500), picks)
    parts = stair_parts(layout)
    definition = placing.stair_definition(parts)
    assert definition["start"] == (1000, 500) and definition["counts"] == [6, 11]
    assert (definition["width_mm"], definition["going_mm"], definition["risers"]) == (980, 280, 17)
    with_stair = dict(project, elements=project["elements"] + parts)
    again = placing.stair_redrawn(with_stair, parts)
    assert again["runs"] == layout["runs"] and again["landings"] == layout["landings"]
    # Wider: its landing deepens and its second run turns off it further on; it keeps its name.
    wide = placing.stair_redrawn(with_stair, parts, width_mm=1200)
    assert wide["prefix"] == "stair_1" and [r["risers"] for r in wide["runs"]] == [6, 11]
    (landing,) = wide["landings"]
    ys = sorted({p[1] for p in landing["outline"]})
    assert ys[1] - ys[0] == 1200 and wide["runs"][1]["rotation_deg"] == 270
    # One more riser: the last run takes it; a deeper tread lengthens each run.
    more = placing.stair_redrawn(with_stair, parts, risers=18)
    assert [r["risers"] for r in more["runs"]] == [6, 12] and more["riser_mm"] == round(
        3000 / 18, 3
    )
    deep = placing.stair_redrawn(with_stair, parts, going_mm=300)
    assert deep["landings"][0]["outline"][0][1] == 500 + 6 * 300
    with pytest.raises(ValueError, match="100 to 220"):
        placing.stair_redrawn(with_stair, parts, risers=10)


def test_a_stair_is_one_element_that_moves_turns_and_mirrors_whole():
    from tetragon.models import Stair
    from tetragon.stair_details import stair_parts

    project = box()
    layout = placing.stair_layout(project, "ground", (1000, 500), [(1000, 2180), (5000, 2770)])
    stair = placing.stair_record(layout)
    assert stair["id"] == "stair_1" and [r["risers"] for r in stair["runs"]] == [6, 11]
    stair = Stair.model_validate(stair).model_dump(mode="json")
    elements = project["elements"] + [stair]
    Project.model_validate(dict(project, elements=elements))
    # The next stair takes the next name, as an older stair's parts do.
    assert placing.stair_layout(dict(project, elements=elements), "ground", (0, 0),
                                [(0, 1)])["prefix"] == "stair_2"  # fmt: skip
    assert placing.copied(elements, ["stair_1"], 0, 5000)[0]["id"] == "stair_2"

    def corners(record):
        return sorted(
            (round(x), round(y)) for part in stair_parts(record)
            for x, y in (part.get("outline") or [p[:2] for p in part["path"]])
        )  # fmt: skip

    (moved,) = placing.moved_all(elements, ["stair_1"], 100, -50)
    assert corners(moved) == sorted((x + 100, y - 50) for x, y in corners(stair))
    (turned,) = placing.rotated_all(elements, ["stair_1"], (0, 0), 90)
    assert corners(turned) == sorted((-y, x) for x, y in corners(stair))
    (mirrored,) = placing.mirrored_all(elements, ["stair_1"], (5000, 0), (5000, 1), copy=False)
    # Its treads and landing land where a mirror puts them: the stair is drawn the other hand.
    assert corners(mirrored) == sorted((10000 - x, y) for x, y in corners(stair))
    Stair.model_validate(mirrored)
    # Drawn again with new values, it keeps its name and runs.
    wider = placing.stair_record(placing.stair_redrawn(dict(project, elements=elements), stair,
                                                       width_mm=1200))  # fmt: skip
    assert wider["id"] == "stair_1" and wider["width_mm"] == 1200
    assert [r["risers"] for r in wider["runs"]] == [6, 11]
    same = placing.stair_redrawn(dict(project, elements=elements), stair)
    assert placing.stair_record(same)["runs"] == stair["runs"]


def test_a_stair_in_plan_draws_below_the_cut_breaks_and_walks_up_as_in_revit():
    from tetragon.stair_details import stair_plan

    project = box()
    layout = placing.stair_layout(project, "ground", (1000, 500), [(1000, 2180), (5000, 2770)])
    stair = placing.stair_record(layout)  # 6 then 11 risers of 176.5, 980 wide, up the page
    symbol = stair_plan(stair, 1200)
    # Below 1200: all six treads of the first run (their tops reach 1059) and its landing.
    first = [line for line in symbol["below"] if len(line) == 2 and line[0][0] == 510]
    assert len(symbol["breaks"]) == 1  # the second run is cut at its first tread above 1200
    landing = [line for line in symbol["below"] if len(line) == 5]
    assert len(landing) == 1 and landing[0][0] == (510, 2180)
    # The walk line goes up the first run, through the landing, onto the second run to the cut.
    walk = symbol["walk"]
    assert walk[0] == symbol["up"] == (1000, 500) and walk[1] == (1000, 2180)
    # Its second run's first tread already tops 1235: the walk line stops at that riser.
    assert walk[2] == (1000, 2670) and walk[3:] == [(1490, 2670)]
    assert first  # the first run's left side
    whole = stair_plan(stair, 5000)  # a cut above the stair: nothing above it, no break
    assert whole["above"] == [] and whole["breaks"] == []


def u_stair():
    """Eight risers up the page, two across a half landing, seven back down the page."""
    layout = placing.stair_layout(box(), "ground", (1000, 500),
                                  [(1000, 2740), (1770, 3230), (2540, 780)])  # fmt: skip
    return placing.stair_record(layout)


def test_a_u_stairs_plan_breaks_once_where_the_cut_crosses_it_as_revit_does():
    from tetragon.stair_details import stair_plan

    stair = u_stair()
    assert [r["risers"] for r in stair["runs"]] == [8, 2, 7]
    symbol = stair_plan(stair, 1200)
    # The cut crosses the first run at its seventh riser (6 x 176.5 = 1059 below, 1235 above):
    # one break there. The runs above the cut are dashed, without breaks of their own.
    assert symbol["breaks"] == [[(510 - 70, 2180 - 140), (1490 + 70, 2180 + 140)]]
    assert symbol["walk"] == [(1000, 500), (1000, 2180)]


def test_the_level_above_draws_the_stair_below_from_its_break_up_with_dn_as_revit_does():
    from tetragon.stair_details import stair_arrival, stair_plan, stairs_arriving

    project = box()
    stair = u_stair()
    project["elements"].append(stair)
    # The stair climbs 3000 from the ground floor: the loft's plan draws it, the ground's not.
    assert stairs_arriving(project, "loft") == [stair]
    assert stairs_arriving(project, "ground") == [] and stairs_arriving(project, "attic") == []
    lower = stair_plan(stair, 1200)
    symbol = stair_arrival(stair, 1200)
    # From above, what the ground floor's plan dashes above its cut is seen, drawn solid,
    # with the same break.
    assert symbol["lines"] == lower["above"] and symbol["breaks"] == lower["breaks"]
    # The walk line comes down from the top riser, round both landings, to the break: DN at
    # its start, the arrow at the break, where the ground floor's walk line up stops.
    walk = [(round(x), round(y)) for x, y in symbol["walk"]]
    assert walk == [(2540, 780), (2540, 2740), (2540, 3230), (2050, 3230), (1490, 3230),
                    (1000, 3230), (1000, 2740), (1000, 2180)]  # fmt: skip
    assert symbol["down"] == symbol["walk"][0] and walk[-1] == lower["walk"][-1]
    # A cut just over the half landing (1412) breaks the short run at its first riser: the
    # walk line comes down to that riser, at the landing's edge.
    on_riser = stair_arrival(stair, 1500)
    assert [(round(x), round(y)) for x, y in on_riser["walk"]] == [
        (2540, 780), (2540, 2740), (2540, 3230), (2050, 3230), (1490, 3230)
    ]  # fmt: skip
    assert on_riser["walk"][-1] == stair_plan(stair, 1500)["walk"][-1]
    # A cut above the stair leaves nothing of it to see from above.
    assert stair_arrival(stair, 5000) == {"lines": [], "breaks": [], "walk": [], "down": None}


def test_the_stair_below_is_not_drawn_under_the_flight_going_up_and_its_dn_stops_at_the_landing():
    """On a level a stacked U stair climbs to and goes on up from, the stair below shows only
    where the stair going up leaves it to be seen: nothing of it inside the flight going up
    (past its break as well), and its walk line ends on the half landing, well clear of the
    UP arrow at the break, not on that break as well (two arrowheads meeting there)."""
    from tetragon.stair_details import stair_arrival, stair_footprints, stair_plan

    stair = u_stair()
    above = stair_plan(stair, 1200)  # the same stair, one level up, going up
    hidden = stair_footprints(stair, 1200)
    # The plan going up draws its first run (cut at its break) as its own; the runs and the
    # landings above the cut it only dashes, and the stair below shows there.
    assert hidden == [[(510, 500), (1490, 500), (1490, 2740), (510, 2740)]]
    symbol = stair_arrival(stair, 1200, hidden)

    def inside(point):
        return 510 + 1 < point[0] < 1490 - 1 and 500 + 1 < point[1] < 2740 - 1

    segments = [(a, b) for line in symbol["lines"] for a, b in zip(line, line[1:], strict=False)]
    assert segments and not [
        (a, b) for a, b in segments if inside(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    ]
    # Not the first run's sides under it either; the half landing's edge beside it stays.
    rounded = {tuple(sorted((round(a[0]), round(a[1])) for a in s)) for s in segments}
    assert ((510, 2180), (510, 2740)) not in rounded and ((1490, 2180), (1490, 2740)) not in rounded
    assert ((510, 2740), (1490, 2740)) in rounded
    assert symbol["breaks"] == []  # its break lies on the flight going up, which has its own
    walk = [(round(x), round(y)) for x, y in symbol["walk"]]
    assert walk == [(2540, 780), (2540, 2740), (2540, 3230), (2050, 3230), (1490, 3230),
                    (1000, 3230)]  # fmt: skip
    assert symbol["down"] == symbol["walk"][0]
    # 1050 mm from the UP arrow: 10.5 mm on paper at 1:100, at least 3 mm at 1:200.
    assert math.dist(symbol["walk"][-1], above["walk"][-1]) == pytest.approx(1050)
    # Without a stair going up from that level, it still comes down to its break.
    assert stair_arrival(stair, 1200, ())["walk"][-1] == above["walk"][-1]


def test_a_stairs_shared_edges_are_drawn_once_the_solid_line_keeping_them():
    """A landing's edge and the run leaving it, or the dashed stair going up over the solid
    stair seen below it, share lines: each stretch is drawn once, solid where either is, so
    the plan shows no lines on top of each other. What stays dashed is the flight going up,
    past its break."""
    from tetragon.stair_details import drawn_once, stair_arrival, stair_footprints, stair_plan

    stair = u_stair()
    up = stair_plan(stair, 1200)
    down = stair_arrival(stair, 1200, stair_footprints(stair, 1200))
    upper, lower = drawn_once([
        {"below": up["below"], "above": up["above"], "break": up["breaks"]},
        {"below": down["lines"], "break": down["breaks"]},
    ])  # fmt: skip
    segments = [s for role in ("below", "above") for s in upper[role]] + lower["below"]

    def overlap(s, t):
        (a, b), (c, d) = s, t
        ux, uy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(ux, uy)
        ux, uy = ux / length, uy / length
        if any(abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux) > 0.5 for p in (c, d)):
            return 0
        t0, t1 = sorted(((p[0] - a[0]) * ux + (p[1] - a[1]) * uy) for p in (c, d))
        return min(t1, length) - max(t0, 0)

    doubled = [(s, t) for i, s in enumerate(segments) for t in segments[i + 1 :]
               if overlap(s, t) > 0.5]  # fmt: skip
    assert not doubled, doubled[:3]
    # Each solid stretch the stairs had is still drawn.
    assert len(lower["below"]) >= 10 and len(upper["below"]) == len(
        [s for line in up["below"] for s in zip(line, line[1:], strict=False)]
    )
    # Dashed: only the flight going up past its break (treads 7 and 8 and its sides).
    assert upper["above"] and all(
        510 - 1 <= x <= 1490 + 1 and 2180 - 1 <= y <= 2740 + 1
        for line in upper["above"]
        for x, y in line
    )
    assert upper["break"] == up["breaks"]


def test_split_element_cuts_a_wall_in_two_and_its_doors_and_joins_follow_their_part():
    project = box()
    project["elements"][4]["trim_by"] = ["s"]  # the interior wall is cut by the south wall
    elements = project["elements"]
    records, removed, drawings = placing.split(elements, "s", (2500, 30))
    out = by_id(records)
    # The part from its start keeps its id; the rest is a new wall of the same type.
    assert out["s"]["start"] == [0, 0] and out["s"]["end"] == [2500, 0]
    second = out["wall_1"]
    assert second["start"] == [2500, 0] and second["end"] == [6000, 0]
    assert second["thickness_mm"] == 300 and second["role"] == "exterior"
    # A window past the cut goes with the second part, where it stood.
    assert out["ws2"]["host"] == "wall_1" and out["ws2"]["offset_mm"] == 1500
    assert "ws1" not in out and removed == [] and drawings == []
    assert out["i"]["trim_by"] == ["s", "wall_1"]
    with_records(project, records)  # what `tetragon apply` checks
    with pytest.raises(ValueError, match="ws1 stands across the split"):
        placing.split(elements, "s", (1000, 0))
    with pytest.raises(ValueError, match="between its ends"):
        placing.split(elements, "s", (6000.4, 0))
    with pytest.raises(ValueError, match="walls, sweeps and gutters"):
        placing.split(elements, "ws1", (1000, 0))


def test_delete_inner_segment_takes_out_the_wall_between_two_picks_and_what_stands_in_it():
    project = box()
    records, removed, _ = placing.split(project["elements"], "s", (5500, 0), until=(3500, 0))
    out = by_id(records)
    assert out["s"]["end"] == [3500, 0] and out["wall_1"]["start"] == [5500, 0]
    assert removed == ["ws2"]  # it stood between the picks
    kept = [e for e in project["elements"] if e["id"] not in removed]
    with_records(dict(project, elements=kept), records)
    with pytest.raises(ValueError, match="different points"):
        placing.split(project["elements"], "s", (3500, 0), until=(3500.5, 0))


def test_a_split_party_wall_keeps_its_party_line_on_the_part_it_lies_on():
    project = box()
    project["elements"][1]["party_wall"] = True  # the east wall, (6000, 0) to (6000, 4000)

    def party(points):
        return {"id": "p", "kind": "party_line", "space": "model", "host_wall_id": "e",
                "points": points}  # fmt: skip

    plan = dict(project["drawings"][0], annotations=[party([[6000, 3000, 0], [6000, 3800, 0]])])
    project["drawings"] = [plan]
    project["elements"] = [e for e in project["elements"] if e["id"] != "we"]
    records, _, drawings = placing.split(project["elements"], "e", (6000, 2000), drawings=[plan])
    (drawing,) = drawings
    assert drawing["annotations"][0]["host_wall_id"] == "wall_1"
    saved = with_records(dict(project, drawings=drawings), records)
    assert saved["drawings"][0]["annotations"][0]["host_wall_id"] == "wall_1"
    across = dict(plan, annotations=[party([[6000, 1000, 0], [6000, 3000, 0]])])
    with pytest.raises(ValueError, match="runs across the split"):
        placing.split(project["elements"], "e", (6000, 2000), drawings=[across])


def test_split_cuts_gutters_between_their_outlets_and_sweeps_at_a_corner_near_the_pick():
    profile = [[0, 0], [120, 0], [120, 80], [0, 80]]
    gutter = {"kind": "gutter", "id": "g", "storey": "ground", "profile": profile,
              "path": [[0, -200, 3000], [6000, -200, 3000]],
              "gutter_outlets": [{"offset_mm": 500, "diameter_mm": 80},
                                 {"offset_mm": 5500, "diameter_mm": 80}]}  # fmt: skip
    sweep = {"kind": "sweep", "id": "c", "storey": "ground", "profile": profile,
             "path": [[0, 0, 0], [3000, 0, 0], [3000, 3000, 0]]}  # fmt: skip
    project = box()
    project["elements"] += [gutter, sweep]
    records, _, _ = placing.split(project["elements"], "g", (3000, 0))
    out = by_id(records)
    assert out["g"]["path"] == [[0, -200, 3000], [3000, -200, 3000]]
    assert out["gutter_1"]["path"] == [[3000, -200, 3000], [6000, -200, 3000]]
    assert [o["offset_mm"] for o in out["g"]["gutter_outlets"]] == [500]
    assert [o["offset_mm"] for o in out["gutter_1"]["gutter_outlets"]] == [2500]
    with_records(project, records)
    with pytest.raises(ValueError, match="outlet of g is at the split"):
        placing.split(project["elements"], "g", (5520, 0))
    # Within a millimetre of a corner, the cut is at the corner.
    records, _, _ = placing.split(project["elements"], "c", (3000.6, 0))
    out = by_id(records)
    assert out["c"]["path"] == [[0, 0, 0], [3000, 0, 0]]
    assert out["sweep_1"]["path"] == [[3000, 0, 0], [3000, 3000, 0]]
    with_records(project, records)


def test_offset_copies_or_moves_a_wall_square_to_itself_toward_the_cursor():
    project = box()
    elements = project["elements"]
    (copy,) = placing.offset(elements, "i", (3500, 2000), 500)
    assert copy["id"] == "wall_1" and copy["start"] == [3500, 0] and copy["end"] == [3500, 4000]
    (west,) = placing.offset(elements, "i", (2900, 2000), 500)
    assert west["start"] == [2500, 0]
    with_records(project, [copy])
    # Without Copy the wall itself moves, its window with it, and its corners follow.
    out = by_id(placing.offset(elements, "e", (6600, 2000), 600, copy=False))
    assert out["e"]["start"] == [6600, 0] and out["s"]["end"] == [6600, 0]
    assert out["n"]["start"] == [6600, 4000] and "we" not in out
    with_records(project, list(out.values()))
    with pytest.raises(ValueError, match="above 0"):
        placing.offset(elements, "i", (3500, 2000), 0)
    with pytest.raises(ValueError, match="moves walls"):
        placing.offset(elements, "ws1", (3500, 2000), 100)


def test_array_copies_the_selection_to_the_second_member_or_spaces_it_to_the_last():
    project = box()
    elements = project["elements"]
    walls = placing.arrayed(elements, ["i"], 500, 0, 3)
    assert [(w["id"], w["start"]) for w in walls] == [("wall_1", [3500, 0]), ("wall_2", [4000, 0])]
    spaced = placing.arrayed(elements, ["i"], 1000, 0, 3, last=True)
    assert [w["start"] for w in spaced] == [[3500, 0], [4000, 0]]
    # A window arrays along its wall, as Copy slides it.
    (window,) = placing.arrayed(elements, ["ws1"], 1100, 0, 2)
    assert window["host"] == "s" and window["offset_mm"] == 1900
    with_records(project, walls + [window])
    with pytest.raises(ValueError, match="2 to 200 members"):
        placing.arrayed(elements, ["i"], 500, 0, 1)
    with pytest.raises(ValueError, match="two different points"):
        placing.arrayed(elements, ["i"], 0.2, 0, 3)


def test_paste_aligned_to_selected_levels_puts_copies_in_the_same_place_on_each_level():
    project = box()
    project["storeys"].append({"id": "attic", "name": "Attic", "elevation_mm": 7000,
                               "height_mm": 3000})  # fmt: skip
    records, skipped = placing.pasted_to_levels(project, ["s", "ws1", "ws2"], ["loft", "attic"])
    assert skipped == []
    walls = [r for r in records if r["kind"] == "wall"]
    assert [(w["storey"], w["start"], w["end"]) for w in walls] == [
        ("loft", [0, 0], [6000, 0]), ("attic", [0, 0], [6000, 0])
    ]  # fmt: skip
    # Each level's windows go into that level's copy of the wall, where they were.
    for wall in walls:
        windows = [r for r in records if r.get("host") == wall["id"]]
        assert sorted(w["offset_mm"] for w in windows) == [800, 4000]
        assert {w["storey"] for w in windows} == {wall["storey"]}
    ids = [r["id"] for r in records]
    assert len(set(ids)) == 6 and not set(ids) & {e["id"] for e in project["elements"]}
    # The level copied from is never pasted onto; a mixed selection is refused.
    assert placing.pasted_to_levels(project, ["s"], ["ground"]) == ([], [])
    with pytest.raises(ValueError, match="one level"):
        placing.pasted_to_levels(
            dict(project, elements=project["elements"] + walls), ["s", walls[0]["id"]], ["attic"]
        )


def test_paste_from_the_clipboard_places_copies_where_clicked_on_the_views_level():
    project = box()
    elements = project["elements"]
    # On their own level, as Copy (CO) copies: a wall with its windows, 500 north.
    records, skipped = placing.pasted_at(project, ["i"], "ground", 0, 500)
    assert skipped == [] and [(r["start"], r["end"]) for r in records] == [
        ([3000, 500], [3000, 4500])
    ]
    assert records[0]["id"] not in {e["id"] for e in elements}
    # On another level: the south wall and its windows 1000 east on the loft, the windows in
    # the wall's copy, where they were along it.
    records, skipped = placing.pasted_at(project, ["s", "ws1", "ws2"], "loft", 1000, 0)
    wall = next(r for r in records if r["kind"] == "wall")
    assert skipped == [] and (wall["storey"], wall["start"], wall["end"]) == (
        "loft",
        [1000, 0],
        [7000, 0],
    )
    assert sorted((r["host"], r["offset_mm"]) for r in records if r["kind"] == "window") == [
        (wall["id"], 800), (wall["id"], 4000)
    ]  # fmt: skip
    # A window without its wall goes into the loft's wall standing where its wall would go.
    (loft_s,), _ = placing.pasted_to_levels(project, ["s"], ["loft"])
    project["elements"].append(dict(loft_s, start=[-1000, 0]))  # 1000 longer at its start
    (window,), skipped = placing.pasted_at(project, ["ws1"], "loft", 300, 0)
    assert skipped == [] and (window["host"], window["offset_mm"]) == (loft_s["id"], 2100)
    # Moved off any wall there, or to a level with none: not pasted, and said why.
    assert placing.pasted_at(project, ["ws1"], "loft", 0, 900) == (
        [], [("ws1", "loft", "no wall where its wall would go")]
    )  # fmt: skip
    # Joins to walls left behind don't go to another level.
    project["elements"][4]["trim_by"] = ["s"]
    (inner,), _ = placing.pasted_at(project, ["i"], "loft", 0, 0)
    assert inner["trim_by"] == []
    with pytest.raises(ValueError, match="clipboard"):
        placing.pasted_at(project, [], "loft", 0, 0)
    with pytest.raises(ValueError, match="No level"):
        placing.pasted_at(project, ["i"], "attic", 0, 0)


def test_the_paste_preview_outlines_walls_jambs_and_outlines():
    project = box()
    floor = {
        "kind": "slab",
        "id": "f",
        "storey": "ground",
        "outline": [[0, 0], [6000, 0], [6000, 4000]],
    }
    lines = placing.plan_outlines(project["elements"] + [floor], ["i", "ws1", "f"])
    assert lines[0] == [(2950, 0), (2950, 4000), (3050, 4000), (3050, 0), (2950, 0)]
    assert lines[1:3] == [[(800, 150), (800, -150)], [(1800, 150), (1800, -150)]]
    assert lines[3] == [(0, 0), (6000, 0), (6000, 4000), (0, 0)]


def test_a_pasted_window_goes_into_the_wall_in_its_walls_place_the_same_way_round():
    project = box()
    (loft_s,), _ = placing.pasted_to_levels(project, ["s"], ["loft"])
    longer = dict(loft_s, id="long", storey="attic", start=[-1000, 0], end=[6000, 0])
    turned = dict(loft_s, id="turned", storey="cellar", start=[6000, 0], end=[0, 0])
    project["storeys"] += [
        {"id": "attic", "name": "Attic", "elevation_mm": 7000, "height_mm": 3000},
        {"id": "cellar", "name": "Cellar", "elevation_mm": -3000, "height_mm": 3000},
        {"id": "roof", "name": "Roof", "elevation_mm": 10000, "height_mm": 3000},
    ]
    project["elements"] += [loft_s, longer, turned]
    records, skipped = placing.pasted_to_levels(
        project, ["ws1"], ["loft", "attic", "cellar", "roof"]
    )
    hosts = {r["storey"]: (r["host"], r["offset_mm"]) for r in records}
    # Same point along the line: 800 from the loft's wall's start, 1800 from the longer one's.
    assert hosts == {"loft": (loft_s["id"], 800), "attic": ("long", 1800)}
    # A wall running the other way (its outside is the other side) or none: not pasted.
    assert skipped == [("ws1", "cellar", "no wall in its wall's place"),
                       ("ws1", "roof", "no wall in its wall's place")]  # fmt: skip


def test_paste_does_not_double_what_stands_there_and_joins_follow_the_walls_there():
    project = box()
    project["elements"][4]["trim_by"] = ["s"]  # the interior wall is cut by the south wall
    (loft_s,), _ = placing.pasted_to_levels(project, ["s"], ["loft"])
    project["elements"].append(loft_s)
    # The south wall with its windows again: the wall stands there, so only the windows go,
    # into it; the interior wall's join goes to the loft's south wall.
    records, skipped = placing.pasted_to_levels(project, ["s", "ws1", "ws2", "i"], ["loft"])
    assert skipped == [("s", "loft", f"{loft_s['id']} stands there already")]
    by_kind = {r["kind"]: r for r in records}
    assert {r["host"] for r in records if r["kind"] == "window"} == {loft_s["id"]}
    assert by_kind["wall"]["trim_by"] == [loft_s["id"]]
    project["elements"] += records
    again, skipped = placing.pasted_to_levels(project, ["s", "ws1", "ws2", "i"], ["loft"])
    assert again == [] and [s[0] for s in skipped] == ["s", "i", "ws1", "ws2"]
    # Where the wall it joined is not there, the join goes.
    project["storeys"].append({"id": "attic", "name": "Attic", "elevation_mm": 7000,
                               "height_mm": 3000})  # fmt: skip
    (lone,), _ = placing.pasted_to_levels(project, ["i"], ["attic"])
    assert lone["trim_by"] == []


def test_a_pasted_stair_keeps_its_runs_on_the_level_above():
    project = box()
    layout = placing.stair_layout(project, "ground", (1000, 500), [(1000, 2180), (5000, 2770)])
    project["elements"].append(placing.stair_record(layout))
    (stair,), skipped = placing.pasted_to_levels(project, ["stair_1"], ["loft"])
    assert skipped == [] and stair["id"] == "stair_2" and stair["storey"] == "loft"
    assert stair["runs"] == project["elements"][-1]["runs"]


def test_rooms_are_numbered_on_from_the_last_one_as_revit_numbers_them(project_data):
    assert placing.next_room_number([]) == "1"
    assert placing.next_room_number([{"number": "101"}, {"number": ""}]) == "102"
    assert placing.next_room_number([{"number": "1.09"}]) == "1.10"
    assert placing.next_room_number([{"number": "A1"}, {"number": "A2"}, {"number": "B7"}]) == "B8"
    # From the last one placed, past the numbers taken.
    assert placing.next_room_number([{"number": "3"}, {"number": "1"}, {"number": "2"}]) == "4"
    assert placing.next_room_number([{"number": "Lobby"}]) == "Lobby-1"
    # Saved with the room, left out when blank; the Room Schedule lists and edits it.
    from tetragon import schedules

    project_data["rooms"] = [
        {"id": "r1", "name": "Living", "storey": "ground", "number": "1.01",
         "outline": [[0, 0], [4000, 0], [4000, 3000], [0, 3000]]},
        {"id": "r2", "name": "Hall", "storey": "ground",
         "outline": [[4000, 0], [6000, 0], [6000, 3000], [4000, 3000]]},
    ]  # fmt: skip
    project = Project.model_validate(project_data).model_dump(mode="json")
    assert project["rooms"][0]["number"] == "1.01" and "number" not in project["rooms"][1]
    table = schedules.table(project, "room")
    assert [c["label"] for c in table["columns"]][:2] == ["Number", "Name"]
    assert sorted(r["cells"][0] for r in table["rows"]) == ["", "1.01"]
    edit = schedules.edited(project, "room", ["r2"], "number", " 1.02 ")
    assert edit == {"elements": [], "rooms": [dict(project["rooms"][1], number="1.02")]}
    assert schedules.edited(project, "room", ["r1"], "number", "")["rooms"][0]["number"] == ""
    with pytest.raises(ValueError, match="needs a name"):
        schedules.edited(project, "room", ["r1"], "name", "")


def test_rooms_are_named_on_and_one_goes_in_each_space():
    assert placing.next_room_name([]) == "Room 1"
    named = [{"name": "Kitchen"}, {"name": "Room 2"}, {"name": "Room 7"}, {"name": "Room x"}]
    assert placing.next_room_name(named) == "Room 8"
    # A region's outline tidied: rounded, the closing point and straight-run points dropped.
    raw = [[180.00000001, 8650.0], [600.0, 8650.0], [1150.0, 8650.0], [1150.0, 9820.0],
           [180.0, 9820.0], [180.0, 8650.0]]  # fmt: skip
    assert placing.clean_outline(raw) == [[180.0, 8650.0], [1150.0, 8650.0], [1150.0, 9820.0],
                                          [180.0, 9820.0]]  # fmt: skip
    square = [[0, 0], [4000, 0], [4000, 4000], [0, 4000]]
    assert placing.inside(square, (2000, 2000)) and not placing.inside(square, (5000, 2000))
    # A room whose tag stands in the space is there already; one tagged elsewhere is not.
    kitchen = {
        "name": "Kitchen",
        "storey": "ground",
        "outline": square,
        "label_position": [1000, 1000],
    }
    middle = {"name": "Bath", "storey": "ground", "outline": [[5000, 0], [6000, 0], [6000, 1000]]}
    assert placing.room_in([kitchen], "ground", square) is kitchen
    assert placing.room_in([kitchen], "loft", square) is None
    assert placing.room_in([kitchen], "ground", [[2000, 2000], [3000, 2000], [3000, 3000]]) is None
    assert placing.room_in([middle], "ground", [[4500, -500], [6500, -500], [6500, 1500]]) is middle


def test_walls_drawn_along_a_face_stand_half_their_thickness_in_and_chain_at_their_corners():
    wall = {"kind": "wall", "id": "w", "start": [0, 0], "end": [6000, 0], "thickness_mm": 300}
    assert placing.located(wall, "centerline") == wall
    # Drawn along its exterior face (the right, from start to end): the centre is to its left.
    assert placing.located(wall, "finish-exterior")["start"] == [0.0, 150.0]
    assert placing.located(wall, "finish-exterior")["end"] == [6000.0, 150.0]
    assert placing.located(wall, "finish-interior")["start"] == [0.0, -150.0]
    slanted = dict(wall, end=[3000, 4000])  # 5000 long; its left is (-0.8, 0.6)
    assert placing.located(slanted, "finish-exterior")["end"] == [2880.0, 4090.0]
    # A chain along the inside faces of a 6000 x 4000 room, counter-clockwise: the centre
    # lines run to where they meet, so the walls join at each corner.
    up = dict(wall, id="u", start=[6000, 0], end=[6000, 4000])
    first, second = placing.located(wall, "finish-interior"), placing.located(up, "finish-interior")
    assert second["start"] == [6150.0, 0.0]
    first, second = placing.chain_corner(first, second)
    assert first["end"] == second["start"] == [6150.0, -150.0]
    assert first["start"] == [0.0, -150.0] and second["end"] == [6150.0, 4000.0]
    # Straight on, nothing to meet.
    on = placing.located(dict(wall, id="o", start=[6000, 0], end=[9000, 0]), "finish-interior")
    assert placing.chain_corner(first, on) == (first, on)


def test_a_click_in_a_section_picks_the_nearest_level_line_within_reach():
    project = {"storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0},
                           {"id": "first", "name": "1st", "elevation_mm": 3000},
                           {"id": "second", "name": "2nd", "elevation_mm": 6000}]}  # fmt: skip
    assert placing.level_at(project, 3040, 100)["id"] == "first"
    assert placing.level_at(project, 5950, 100)["id"] == "second"
    assert placing.level_at(project, 4500, 100) is None
    assert placing.level_at(project, -80, 100)["id"] == "ground"


def test_a_typed_length_runs_from_the_start_toward_the_cursor():
    """Revit's listening dimension: a wall typed 3600 long runs that far where the cursor
    points."""
    assert placing.toward((1000, 2000), (1000, 2600), 3600) == (1000, 5600)
    assert placing.toward((0, 0), (300, 400), 1000) == (600, 800)
    with pytest.raises(ValueError, match="Point the way"):
        placing.toward((0, 0), (0, 0), 100)
    with pytest.raises(ValueError, match="above 0"):
        placing.toward((0, 0), (1, 0), 0)


L_OUTLINE = [[0, 0], [20000, 0], [20000, 10000], [10000, 10000], [10000, 20000], [0, 20000]]
OUTLINE_ROOF = dict(
    id="roof",
    storey="ground",
    roof_type="outline",
    outline=L_OUTLINE,
    gable_edges=[1, 4],
    eaves_mm=3000,
    pitch_deg=40,
    overhang_mm=0,
    length_mm=1,
    width_mm=1,
)


def outline_roof(**changes):
    from tetragon.models import Roof

    return Roof(**{**OUTLINE_ROOF, **changes}).model_dump(mode="json")


def test_an_outline_roof_validates_its_outline_and_gables():
    from pydantic import ValidationError

    from tetragon.models import Roof

    roof = outline_roof()
    assert (roof["length_mm"], roof["width_mm"]) == (20000, 20000)
    for bad, message in (
        ({"outline": L_OUTLINE[::-1]}, "anticlockwise"),
        ({"gable_edges": [6]}, "distinct edge indices"),
        ({"gable_edges": [1, 1]}, "distinct edge indices"),
        ({"outline": L_OUTLINE[:2]}, "at least three points"),
        ({"roof_type": "gable"}, "belong to roof_type outline"),
        ({"profile": [[50, 100]]}, "at least 100 mm"),
        ({"profile": [[2000, 5000], [3000, 4000]]}, "never come down"),
        ({"profile": [[1000, 6000]]}, "under 80°"),
    ):
        with pytest.raises(ValidationError, match=message):
            Roof(**{**OUTLINE_ROOF, **bad})
    with pytest.raises(ValidationError, match="belong to roof_type outline"):
        Roof(
            **{
                **OUTLINE_ROOF,
                "roof_type": "gable",
                "outline": [],
                "gable_edges": [],
                "profile": [[2000, 5000]],
            }
        )
    mansard = outline_roof(profile=[[2000, 5000]], pitch_deg=20)
    assert mansard["profile"] == [[2000, 5000]]


def test_empty_outline_roof_fields_stay_out_of_saved_projects():
    """Rectangular roofs saved before outline roofs existed keep their form, and files that
    carry the empty fields (saved between) still load."""
    from tetragon.models import Roof

    plain = dict(id="r", storey="ground", length_mm=6000, width_mm=4000, eaves_mm=1000)
    saved = Roof(**plain).model_dump(mode="json")
    assert not {"outline", "gable_edges", "profile"} & set(saved)
    assert Roof(**plain, outline=[], gable_edges=[]).model_dump(mode="json") == saved
    assert "profile" not in outline_roof()


def test_an_outline_roof_has_an_eave_on_every_edge_but_its_gables():
    roof = outline_roof()
    eaves = placing.roof_eaves(roof)
    assert [e["edge"] for e in eaves] == ["edge0", "edge2", "edge3", "edge5"]
    first = eaves[0]
    assert first["line"] == ((0.0, 0.0), (20000.0, 0.0)) and first["inward"] == (0.0, 1.0)
    assert first["z"] == 3000
    # Flat, every edge drains.
    assert len(placing.roof_eaves(dict(roof, pitch_deg=0))) == 6
    # A mansard meets its eaves at its lower slope, and a roof flat on top keeps its gables.
    mansard = outline_roof(profile=[[2000, 2000]], pitch_deg=0)
    (first, *rest) = placing.roof_eaves(mansard)
    assert len(rest) == 3
    assert first["z"] - first["bottom"] == pytest.approx(200 * 2**0.5, abs=0.1)


def test_mirroring_an_outline_roof_keeps_it_anticlockwise_with_its_gables():
    roof = outline_roof(origin=(1000, 0))
    (mirror,) = placing.mirrored_all([roof], ["roof"], (0, 0), (0, 1), copy=False)
    from tetragon.models import Roof

    checked = Roof.model_validate(mirror)  # still anticlockwise
    assert tuple(checked.origin) == (0, 0) and checked.rotation_deg == 0
    assert {tuple(p) for p in checked.outline} == {(-1000 - x, y) for x, y in L_OUTLINE}
    # The gables are the same two edges in their new numbering: the x = 21000 and y = 20000 ends.
    ends = []
    for i in checked.gable_edges:
        a, b = checked.outline[i], checked.outline[(i + 1) % 6]
        ends.append("x" if a[0] == b[0] else "y")
    assert sorted(ends) == ["x", "y"]
    xs = {checked.outline[i][0] for i in checked.gable_edges}
    assert -21000 in xs


def test_a_click_finds_the_nearest_edge_of_a_roof_by_footprint():
    roof = outline_roof(origin=(1000, 0))
    others = [dict(roof, id="other", roof_type="gable", outline=[], gable_edges=[])]
    # Edge 2 runs from (20000, 10000) to (10000, 10000), moved 1000 east: (21000 → 11000, 10000).
    assert placing.footprint_edge([*others, roof], (15000, 10050), 100) == (roof, 2)
    assert placing.footprint_edge([roof], (15000, 10500), 100) is None
    turned = outline_roof(rotation_deg=90)
    # Turned 90° about its origin, edge 0 (along +x) runs along +y.
    assert placing.footprint_edge([turned], (-20, 5000), 50) == (turned, 0)


def test_defines_slope_toggles_an_edge_and_refuses_roofs_that_cannot_take_it():
    roof = outline_roof()  # gables on edges 1 and 4
    sloping = placing.slope_toggled(roof, 1)
    assert sloping["gable_edges"] == [4]
    gabled = placing.slope_toggled(roof, 0)
    assert gabled["gable_edges"] == [0, 1, 4]
    with pytest.raises(ValueError, match="flat roof"):
        placing.slope_toggled(dict(roof, pitch_deg=0), 0)
    every = dict(roof, gable_edges=[0, 1, 2, 3, 4])
    with pytest.raises(ValueError, match="At least one edge"):
        placing.slope_toggled(every, 5)


def test_an_elevation_placed_in_plan_looks_at_the_side_of_the_building_facing_the_click():
    from tetragon.view_tools import elevation_marker, view_spec

    project = three_levels()
    box = (0, 0, 6000, 4000)
    south = placing.elevation(project, (3000, -5000), box)
    assert (south["axis"], south["direction"], south["title"]) == ("y", -1, "Elevation 1 - a")
    assert view_spec(south, project)["direction"] == (0, 1, 0)  # it looks north, at the south
    assert placing.elevation_facing(box, (9000, 2500)) == (-1, 0)  # east of it: looks west
    assert placing.elevation_facing(box, (-800, 5000)) == (0, -1)  # further north than west
    assert placing.elevation_facing(box, (5900, 2000)) == (-1, 0)  # inside: from the nearest side
    west = placing.elevation(
        dict(project, drawings=[*project["drawings"], south]), (-3000, 2000), box
    )
    assert (west["id"], west["title"], west["axis"], west["direction"]) == (
        "elevation_2", "Elevation 2 - a", "x", -1
    )  # fmt: skip
    assert view_spec(west, project)["direction"] == (1, 0, 0)  # it looks east
    Project.model_validate(dict(project, drawings=[*project["drawings"], south, west]))
    circle, arrow = elevation_marker((0, 0), (0, 1), 100)
    assert len(circle) == 25 and arrow[1] == (0, 180) and arrow[0] == arrow[-1] == (-100, 0)


def test_place_view_adds_a_view_to_a_sheet_once_as_revit_places_one_view_on_one_sheet():
    project = three_levels()
    project["sheets"] = [placing.new_sheet(project, ["plan"], "A-102", "Ground")]
    assert [d["id"] for d in placing.unplaced_views(project)] == ["plan_1", "plan_2"]
    assert placing.sheet_of_view(project, "plan")["number"] == "A-102"
    assert placing.sheet_of_view(project, "plan_1") is None
    # Dropped at a point; else beside the views there; kept on the paper.
    sheet = placing.view_placed(project, "sheet_1", "plan_1", 300, 120)
    assert sheet["views"][-1] == {"drawing": "plan_1", "x_mm": 300, "y_mm": 120}
    beside = placing.view_placed(project, "sheet_1", "plan_1")["views"]
    assert beside[-1]["x_mm"] > beside[0]["x_mm"]
    assert placing.view_placed(project, "sheet_1", "plan_1", 900, -5)["views"][-1] == {
        "drawing": "plan_1", "x_mm": 420, "y_mm": 0
    }  # fmt: skip
    Project.model_validate(dict(project, sheets=[sheet]))
    with pytest.raises(ValueError, match="Ground plan is on sheet A-102 already"):
        placing.view_placed(project, "sheet_1", "plan")
    with pytest.raises(ValueError, match="on sheet A-102 already"):
        placing.new_sheet(project, ["plan_1", "plan"], "A-103", "Again")
    with pytest.raises(ValueError, match="no view"):
        placing.view_placed(project, "sheet_1", "gone")
    full = dict(project["sheets"][0], views=[{"drawing": f"v{i}", "x_mm": 1, "y_mm": 1}
                                             for i in range(12)])  # fmt: skip
    with pytest.raises(ValueError, match="12 views at most"):
        placing.view_placed(dict(project, sheets=[full]), "sheet_1", "plan_1")
