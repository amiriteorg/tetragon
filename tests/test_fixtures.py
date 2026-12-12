"""Kitchen and bathroom fixtures, as Revit's Casework and Plumbing Fixtures: standard Danish
sizes by type, moved, turned and mirrored with their backs to their walls, scheduled and named
as Revit does."""

import pytest
from pydantic import ValidationError

from tetragon import dxf, placing, properties, schedules
from tetragon.element_fields import INSTANCE_FIELDS
from tetragon.library import family_schema
from tetragon.live import CATEGORIES, SINGULAR
from tetragon.models import FIXTURE_SIZES, Project


def project(*elements):
    return Project.model_validate(
        {"id": "f", "name": "Fixtures",
         "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
                     {"id": "f", "name": "1st floor", "elevation_mm": 3000, "height_mm": 2800}],
         "elements": list(elements)}
    ).model_dump(mode="json")  # fmt: skip


def fixture(id, kind, x=0.0, y=0.0, **values):
    return {"kind": "fixture", "id": id, "storey": "g", "fixture_type": kind,
            "position": [x, y], **values}  # fmt: skip


def test_a_fixture_takes_its_types_danish_sizes_and_material():
    data = project(*(fixture(kind, kind) for kind in FIXTURE_SIZES))
    sizes = {e["fixture_type"]: e for e in data["elements"]}
    assert set(sizes) == {
        "counter", "tall_unit", "sink", "hob", "wc", "basin", "bath", "shower"
    }  # fmt: skip
    as_sized = {k: (e["width_mm"], e["depth_mm"], e["height_mm"], e["base_mm"])
                for k, e in sizes.items()}  # fmt: skip
    assert as_sized["counter"] == (600, 600, 900, 0)
    assert as_sized["tall_unit"] == (600, 600, 2100, 0)
    assert as_sized["hob"] == (590, 520, 6, 900)  # on a counter's worktop
    assert as_sized["wc"] == (360, 540, 1000, 0)
    assert as_sized["basin"] == (500, 400, 150, 700)  # its rim at 850
    assert as_sized["bath"] == (1700, 700, 560, 0)
    assert as_sized["shower"] == (900, 900, 2000, 0)
    assert sizes["wc"]["material"] == "Vitreous china"
    assert sizes["counter"]["material"] == "Kitchen units"
    # What is given is kept: a counter runs any length, a basin of another material.
    (counter, basin) = project(
        fixture("c", "counter", width_mm=2400), fixture("b", "basin", material="Fireclay")
    )["elements"]
    assert (counter["width_mm"], counter["depth_mm"]) == (2400, 600)
    assert basin["material"] == "Fireclay"
    with pytest.raises(ValidationError, match="wc's width_mm is at least 300"):
        project(fixture("w", "wc", width_mm=200))
    with pytest.raises(ValidationError):
        project(fixture("x", "fridge"))
    assert CATEGORIES["fixture"] == "Fixtures" and SINGULAR["fixture"] == "Fixture"
    # Its type is what it is, its size and material; its place and mounting height its own.
    assert INSTANCE_FIELDS["fixture"] >= {"position", "rotation_deg", "base_mm"}
    assert "width_mm" not in INSTANCE_FIELDS["fixture"]


def test_fixtures_move_turn_and_mirror_with_their_backs_to_their_walls():
    # A WC against a wall to its west, facing east: turned 90°.
    wc = project(fixture("fixture_1", "wc", 1270, 2000, rotation_deg=90))["elements"][0]
    assert placing.moved(wc, 500, -200)["position"] == [1770, 1800]
    (turned,) = placing.rotated_all([wc], ["fixture_1"], (0, 0), 90)
    assert turned["position"] == [-2000, 1270] and turned["rotation_deg"] == 180
    # Mirrored about x = 3000: against a wall to its east, facing west, not back to front.
    (mirrored,) = placing.mirrored_all([wc], ["fixture_1"], (3000, 0), (3000, 1), copy=False)
    assert mirrored["position"] == [4730, 2000] and mirrored["rotation_deg"] == 270
    (back,) = placing.mirrored_all([mirrored], ["fixture_1"], (3000, 0), (3000, 1), copy=False)
    assert back["position"] == wc["position"] and back["rotation_deg"] == 90
    # Its outline in plan, as Paste shows it: 540 deep from the wall, 360 along it.
    (outline,) = placing.plan_outlines([wc], ["fixture_1"])
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    assert (min(xs), max(xs)) == pytest.approx((1000, 1540))
    assert (min(ys), max(ys)) == pytest.approx((1820, 2180))
    (copy,) = placing.copied([wc], ["fixture_1"], 0, 1000)
    assert copy["id"] == "fixture_2" and copy["position"] == [1270, 3000]
    pasted, _ = placing.pasted_to_levels(project(wc), ["fixture_1"], ["f"])
    assert [(f["storey"], f["position"]) for f in pasted] == [("f", [1270, 2000])]


def test_the_plumbing_fixture_schedule_lists_plumbing_not_casework():
    data = project(
        fixture("c", "counter", width_mm=1800), fixture("h", "hob", 300, 0),
        fixture("s", "sink", 1200, 0), fixture("w1", "wc", 0, 2000, name="WC1"),
        fixture("w2", "wc", 1000, 2000, name="WC2"), fixture("b", "basin", 0, 3000),
        {**fixture("t", "bath", 0, 4000), "storey": "f"},
    )  # fmt: skip
    assert ("fixture", "Plumbing Fixture Schedule") in schedules.available(data)
    table = schedules.table(data, "fixture")
    assert [c["label"] for c in table["columns"]] == [
        "Mark", "Type", "Level", "Width", "Depth", "Elevation from Level"
    ]  # fmt: skip
    assert [r["cells"] for r in table["rows"]] == [
        ["", "Basin Wall-Hung - 500 x 400 mm", "Ground", "500", "400", "700"],
        ["", "Sink Unit - 600 x 600 mm", "Ground", "600", "600", "0"],
        ["WC1", "WC Wall-Hung - 360 x 540 mm", "Ground", "360", "540", "0"],
        ["WC2", "WC Wall-Hung - 360 x 540 mm", "Ground", "360", "540", "0"],
        ["", "Bath - 1700 x 700 mm", "1st floor", "1700", "700", "0"],
    ]
    # A WC's width is its type's: typed in, both WCs take it. A basin's height is its own.
    saved = schedules.edited(data, "fixture", ["w1"], "width_mm", "400")
    assert sorted(e["id"] for e in saved["elements"]) == ["w1", "w2"]
    assert {e["width_mm"] for e in saved["elements"]} == {400}
    (lowered,) = schedules.edited(data, "fixture", ["b"], "base_mm", "650")["elements"]
    assert lowered["base_mm"] == 650
    # A kitchen of casework alone has no plumbing to schedule.
    casework = project(fixture("c", "counter"), fixture("t", "tall_unit", 600, 0))
    assert "fixture" not in dict(schedules.available(casework))


def test_properties_name_fixtures_as_revit_does():
    data = project(fixture("w", "wc", rotation_deg=90), fixture("c", "counter", width_mm=2400))
    wc, counter = data["elements"]
    assert properties.type_name(wc) == "WC Wall-Hung - 360 x 540 mm"
    assert properties.type_name(counter) == "Counter - 2400 x 600 mm"
    schema = family_schema("fixture")
    groups = properties.palette([wc], {"fixture": schema}, data["storeys"])
    rows = {r["label"]: r for _, group in groups for r in group}
    assert {"Location", "Rotation", "Elevation from Level"} <= set(rows)
    typed = {r["label"]: r["value"] for _, group in properties.type_rows(wc, schema) for r in group}
    assert typed["Fixture Type"] == "wc" and typed["Width"] == 360 and "Location" not in typed
    kinds = next(f for f in schema["fields"] if f["name"] == "fixture_type")
    assert kinds["labels"][:4] == ["Counter", "Tall Unit", "Sink Unit", "Hob"]
    # What a plan cuts of fixtures (casework) goes on the casework layer in a DXF.
    assert dxf.CATEGORY_LAYERS["fixture"] == "A-FLOR-CASE"


def test_the_fixture_tool_lists_each_type_at_its_standard_size_and_places_one():
    """The Type Selector's built-in fixtures, named as the project's are (properties), and a
    click's record: of the chosen type, turned as Space turned it, at its type's height above
    the level or its template's."""
    names = [name for name, _, _ in placing.built_in_types("fixture")]
    assert names[:3] == ["Counter - 600 x 600 mm", "Tall Unit - 600 x 600 mm",
                         "Sink Unit - 600 x 600 mm"]  # fmt: skip
    assert "Bath - 1700 x 700 mm" in names and len(names) == len(FIXTURE_SIZES)
    bath = placing.built_in_record("fixture", "builtin:Bath - 1700 x 700 mm")
    record = placing.fixture([], "g", (1000.0004, 2000), bath, 270)
    assert record == {
        "kind": "fixture", "id": "fixture_1", "storey": "g", "fixture_type": "bath",
        "width_mm": 1700.0, "depth_mm": 700.0, "height_mm": 560.0, "material": "Acrylic",
        "position": [1000.0, 2000.0], "rotation_deg": 270.0,
    }  # fmt: skip
    assert properties.type_name(record) == "Bath - 1700 x 700 mm"
    counter = placing.fixture([record], "g", (0, 0))  # no template: a counter
    assert (counter["id"], counter["fixture_type"], counter["height_mm"]) == (
        "fixture_2",
        "counter",
        900.0,
    )
    hob = placing.built_in_record("fixture", "builtin:Hob - 590 x 520 mm")
    assert placing.fixture([], "g", (0, 0), hob)["base_mm"] == 900.0  # on its counter's top
    lower = dict(placing.fixture([], "g", (0, 0), hob), base_mm=850.0)
    assert placing.fixture([], "g", (0, 0), lower)["base_mm"] == 850.0  # as the one it's like
    data = project(record, counter)
    assert [e["fixture_type"] for e in data["elements"]] == ["bath", "counter"]
    # Create Similar (CS) on a fixture starts this tool with its type.
    assert placing.similar_tool(data["elements"], ["fixture_1"]) == ("fixture", "fixture_1")
    # A project's own type comes first and hides the built-in of the same name.
    own = properties.project_types(data["elements"], "fixture")
    assert "Bath - 1700 x 700 mm" not in [
        n for n, _, _ in placing.built_in_types("fixture", [n for n, _, _ in own])
    ]


def room():
    """A kitchen 4000 wide (x) by 3000 deep inside 300 mm walls, its back wall along y = 0."""
    walls = [
        {"kind": "wall", "id": "back", "storey": "g", "start": [0, 0], "end": [4000, 0],
         "height_mm": 2800, "thickness_mm": 300},
        {"kind": "wall", "id": "side", "storey": "g", "start": [4000, 0], "end": [4000, 3000],
         "height_mm": 2800, "thickness_mm": 300},
        {"kind": "wall", "id": "front", "storey": "g", "start": [4000, 3000], "end": [0, 3000],
         "height_mm": 2800, "thickness_mm": 300},
    ]  # fmt: skip
    return project(*walls)["elements"]


def test_near_a_wall_a_fixtures_back_goes_to_its_face_square_to_it():
    walls = room()
    counter = placing.fixture([], "g", (0, 0))
    # The cursor 250 in from the back wall's inner face (y = 150): the counter's back on it.
    placed = placing.fixture_on_wall(counter, walls, (2000, 400), 20)
    assert placed["position"] == [2000.0, 450.0] and placed["rotation_deg"] == 180.0
    back, front = sorted(placing.column_outline(placed), key=lambda p: p[1])[::3]
    assert back[1] == pytest.approx(150) and front[1] == pytest.approx(750)
    # Against the side wall (its inner face x = 3850), turned to face -x, back to +x.
    side = placing.fixture_on_wall(counter, walls, (3700, 1500), 20)
    assert side["position"] == [3550.0, 1500.0] and side["rotation_deg"] == 270.0
    # Against the front wall (inner face y = 2850): back to +y, unturned.
    front = placing.fixture_on_wall(counter, walls, (1500, 2600), 20)
    assert front["position"] == [1500.0, 2550.0] and "rotation_deg" not in front
    # Further from every face than its depth: not on a wall.
    assert placing.fixture_on_wall(counter, walls, (1500, 1500), 20) is None
    # Outside the room, the walls' outer faces take it too, facing out.
    outside = placing.fixture_on_wall(counter, walls, (2000, -400), 20)
    assert outside["position"] == [2000.0, -450.0] and "rotation_deg" not in outside


def test_a_fixtures_side_goes_to_a_corner_or_the_unit_beside_it_within_the_tolerance():
    walls = room()
    counter = placing.fixture([], "g", (0, 0))
    # 50 short of the inner corner (the side wall's face at x = 3850): it runs into it.
    corner = placing.fixture_on_wall(counter, walls, (3500, 400), 80)
    assert corner["position"] == [3550.0, 450.0]
    # Further off than the tolerance: where the cursor is.
    assert placing.fixture_on_wall(counter, walls, (3400, 400), 80)["position"] == [3400.0, 450.0]
    # Beside a sink already on the back wall: the counter's side to the sink's.
    sink = dict(placing.fixture_on_wall(dict(counter, fixture_type="sink"), walls, (2000, 400), 20),
                id="sink")  # fmt: skip
    beside = placing.fixture_on_wall(counter, walls, (2640, 400), 80, [sink])
    assert beside["position"] == [2600.0, 450.0]
    # A fixture on another face isn't a stop on this one.
    turned = dict(sink, position=[3550.0, 1500.0], rotation_deg=270.0)
    assert placing.fixture_on_wall(counter, walls, (2640, 400), 80, [turned])["position"] == [
        2640.0, 450.0
    ]  # fmt: skip
