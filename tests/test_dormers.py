"""Dormers: the element, its checks, and how the rest of Tetragon takes the new kind. The
solids are built and checked against FreeCAD in test_freecad.py."""

import copy
import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon import dormers, placing, properties, schedules
from tetragon.library import family_schema, validate_element
from tetragon.models import Dormer, Project
from tetragon.presentation import solid_material
from tetragon.render_mesh import material_role


def house(roof=None, *dormer_records):
    roof = roof or {}
    return {
        "id": "house",
        "name": "House",
        "storeys": [{"id": "loft", "name": "Loft", "elevation_mm": 6000, "height_mm": 3000}],
        "elements": [
            {
                "kind": "roof",
                "id": "r",
                "storey": "loft",
                "length_mm": 12000,
                "width_mm": 8000,
                "eaves_mm": 0,
                "pitch_deg": 40,
                **roof,
            },
            *dormer_records,
        ],
    }


def dormer(**fields):
    return {"kind": "dormer", "id": "d", "storey": "loft", "host": "r", "offset_mm": 6000, **fields}


def test_a_dormer_takes_generic_defaults_and_its_roofs_pitch():
    project = Project.model_validate(house(None, dormer(window={})))
    (made,) = [e for e in project.elements if e.kind == "dormer"]
    assert (made.edge, made.setback_mm, made.width_mm, made.front_height_mm) == (0, 500, 1800, 1500)
    assert (made.roof_type, made.pitch_deg, made.overhang_mm) == ("gable", 35, 150)
    assert made.material == "Zinc cladding" and made.roof_material == "Zinc roofing"
    assert made.display_color is None and made.roof_display_color is None
    assert made.window.width_mm == 1000 and made.window.sill_mm == 300
    # Left out, the pitch follows the roof type; given, it is checked.
    assert Dormer.model_validate(dormer(roof_type="flat")).pitch_deg == 0
    assert Dormer.model_validate(dormer(roof_type="shed")).pitch_deg == 15
    assert Dormer.model_validate(dormer(roof_type="hip")).pitch_deg == 35


def test_a_dormer_round_trips_and_older_projects_read_and_write_as_before(project_data):
    project = Project.model_validate(house(None, dormer(roof_type="hip", window={"columns": 3})))
    assert Project.model_validate_json(project.model_dump_json()) == project
    # A project without dormers: the same record in and out, nothing new added.
    old = Project.model_validate(copy.deepcopy(project_data)).model_dump(mode="json")
    assert "dormer" not in json.dumps(old)
    assert Project.model_validate(old).model_dump(mode="json") == old
    for example in sorted((Path(__file__).parents[1] / "examples").glob("*.json")):
        data = json.loads(example.read_text())
        if not isinstance(data, dict) or "elements" not in data or "storeys" not in data:
            continue
        loaded = Project.model_validate(data).model_dump(mode="json")
        assert Project.model_validate(loaded).model_dump(mode="json") == loaded, example.name


@pytest.mark.parametrize(
    "fields,message",
    [
        (dict(roof_type="flat", pitch_deg=10), "A flat dormer roof requires pitch_deg=0"),
        (dict(roof_type="gable", pitch_deg=0), "A gable dormer roof requires a positive pitch"),
        (dict(width_mm=350, wall_thickness_mm=150), "at least 100 mm between them"),
        (dict(width_mm=0), "greater than or equal to 300"),
        (dict(front_height_mm=-1), "greater than or equal to 300"),
        (dict(pitch_deg=80), "less than or equal to 75"),
        (dict(window={"width_mm": 1600}), "fit between its cheeks"),
        (dict(window={"sill_mm": 600, "height_mm": 1000}), "under its eave"),
        (dict(window={"depth_mm": 200}), "deeper than its front"),
        (dict(window={"frame_mm": 600}), "Frame must leave a positive opening"),
        (dict(window={"columns": 30}), "less than or equal to 12"),
        (dict(colour="#000000"), "Extra inputs are not permitted"),
    ],
)
def test_a_dormer_checks_its_own_sizes(fields, message):
    with pytest.raises(ValidationError, match=message):
        Dormer.model_validate(dormer(**fields))


@pytest.mark.parametrize(
    "roof,fields,message",
    [
        ({}, dict(host="nowhere"), "must stand on a roof on its own storey"),
        ({}, dict(storey="other"), "unknown storey|must stand on a roof"),
        (dict(roof_type="flat", pitch_deg=0), {}, "roof r is flat"),
        ({}, dict(edge=1), "edge 1 of roof r is not an eave; its eaves are edges 0, 2"),
        (dict(roof_type="mono"), dict(edge=2), "its eaves are edges 0 "),
        ({}, dict(offset_mm=12001), "offset_mm runs past the end of edge 0"),
        (dict(overhang_mm=400), dict(setback_mm=-401), "its front stands past the eave"),
        (
            dict(
                roof_type="outline",
                outline=[[0, 0], [12000, 0], [12000, 8000], [0, 8000]],
                overhang_mm=300,
            ),
            dict(setback_mm=-301),
            "its front stands past the eave",
        ),
        ({}, dict(roof_type="shed", pitch_deg=40), "flatter than its host's 40°"),
        ({}, dict(window={"sill_mm": 120}), "sill must clear the slope across the front"),
    ],
)
def test_a_dormers_place_is_checked_against_its_roof(roof, fields, message):
    data = house(roof, dormer(**fields))
    if fields.get("storey") == "other":
        data["storeys"].append({"id": "other", "name": "O", "elevation_mm": 0, "height_mm": 3000})
    with pytest.raises(ValidationError, match=message):
        Project.model_validate(data)


def test_a_dormer_stands_on_any_eave_of_a_hip_or_outline_roof_but_not_a_gable_end():
    assert dormers.eave_edges({"roof_type": "gable"}) == [0, 2]
    assert dormers.eave_edges({"roof_type": "mono"}) == [0]
    assert dormers.eave_edges({"roof_type": "hip"}) == [0, 1, 2, 3]
    assert dormers.eave_edges({"roof_type": "flat"}) == []
    outline = {
        "roof_type": "outline",
        "pitch_deg": 40,
        "outline": [[0, 0], [8000, 0], [8000, 6000], [0, 6000]],
        "gable_edges": [1],
    }
    assert dormers.eave_edges(outline) == [0, 2, 3]
    assert dormers.eave_edges({**outline, "pitch_deg": 0}) == []
    assert dormers.eave_edges({**outline, "pitch_deg": 0, "profile": [[2000, 2000]]}) == [0, 2, 3]
    roof = house({"roof_type": "hip", "overhang_mm": 0})["elements"][0]
    for edge in range(4):
        Project.model_validate(house(roof, dormer(edge=edge, offset_mm=3000)))
    with pytest.raises(ValidationError, match="edge 1 of roof r is not an eave"):
        Project.model_validate(
            house({**outline, "length_mm": 1, "width_mm": 1, "overhang_mm": 0}, dormer(edge=1))
        )


def test_edges_run_anticlockwise_round_a_turned_footprint_and_the_frame_faces_up_the_slope():
    roof = {
        "roof_type": "gable",
        "origin": [1000, 2000],
        "rotation_deg": 90,
        "length_mm": 10000,
        "width_mm": 6000,
    }
    edges = dormers.roof_edges(roof)
    expected = [((1000, 2000), (1000, 12000)), ((1000, 12000), (-5000, 12000))]
    for (a, b), (c, d) in zip(edges[:2], expected, strict=True):
        assert a == pytest.approx(c) and b == pytest.approx(d)
    origin, u, v = dormers.dormer_frame({"edge": 0, "offset_mm": 4000, "setback_mm": 500}, roof)
    # Edge 0 runs up +y; the roof lies to its left, -x: in from the eave and up the slope.
    assert origin == pytest.approx((500, 6000)) and u == pytest.approx((0, 1))
    assert v == pytest.approx((-1, 0))
    origin, u, v = dormers.dormer_frame({"edge": 2, "offset_mm": 0, "setback_mm": 0}, roof)
    assert origin == pytest.approx((-5000, 12000)) and v == pytest.approx((1, 0))


def test_the_window_is_centred_in_the_front_and_its_parts_keep_their_own_materials():
    spec = Dormer.model_validate(
        dormer(
            width_mm=2000,
            roof_material="Slate roofing",
            roof_display_color="#112233",
            display_color="#445566",
            window={"width_mm": 1200, "display_color": "#ffffff", "sash_mm": 40},
        )
    ).model_dump(mode="json")
    window = dormers.window_record(spec)
    assert window["kind"] == "window" and window["offset_mm"] == 400
    assert window["head_arch"] is None and window["external_sill"] is None
    assert dormers.window_record({**spec, "window": None}) is None
    # Front, cheeks, roof, then the window's frame, sashes and panes (2 columns with sashes).
    count = dormers.PARTS + 5
    roles = [material_role(spec, i, count) for i in range(count)]
    assert roles == ["zinc"] * 3 + ["tile"] + ["joinery", "joinery", "glass", "joinery", "glass"]
    assert [dormers.dormer_part(spec, i) for i in range(5)] == [
        "front",
        "cheek",
        "cheek",
        "roof",
        "window",
    ]
    style = {"wall_color": "#d9c89e", "roof_color": "#ba704d", "joinery_color": "#51473b"}
    style["glass_color"] = "#c6d3d1"
    colours = [solid_material(spec, i, count, style)[0] for i in range(count)]
    assert colours[:4] == ["#445566", "#445566", "#445566", "#112233"]
    assert colours[4] == "#ffffff" and colours[6] == "#c6d3d1"
    brick = {**spec, "material": "Brick cladding"}
    assert material_role(brick, 0, count) == "brick"


def test_a_dormer_is_a_family_kind_placed_by_its_edge_offset_and_setback():
    schema = family_schema("dormer")
    fields = {f["name"]: f for f in schema["fields"]}
    assert "host" not in fields
    assert [n for n, f in fields.items() if f["placement"]] == ["edge", "offset_mm", "setback_mm"]
    assert fields["offset_mm"]["description"].endswith("to the dormer's centre")
    assert fields["roof_type"]["values"] == ["gable", "hip", "shed", "flat"]
    assert fields["window"]["type"] == "object"
    assert validate_element({"kind": "dormer", "width_mm": 2000}) == []
    (error,) = validate_element({"kind": "dormer", "roof_type": "flat", "pitch_deg": 20})
    assert "pitch_deg=0" in error["msg"]


def records():
    data = house(
        {"roof_type": "hip"},
        dormer(name="K1", window={}),
        dormer(id="d2", offset_mm=9000, name="K2"),
        dormer(id="d3", edge=2, roof_type="flat", width_mm=2400),
    )
    return Project.model_validate(data).model_dump(mode="json")


def test_properties_and_schedules_show_a_dormer_on_its_roof():
    project = records()
    elements = project["elements"]
    d1 = next(e for e in elements if e["id"] == "d")
    found = {
        row["key"]: (group, row)
        for group, rows in properties.palette(
            [d1], {"dormer": family_schema("dormer")}, project["storeys"]
        )
        for row in rows
    }
    assert found["storey"][1]["label"] == "Level" and not found["storey"][1]["editable"]
    assert found["host"][1]["value"] == "r" and not found["host"][1]["editable"]
    assert found["offset_mm"] == ("Constraints", found["offset_mm"][1])
    assert found["offset_mm"][1]["label"] == "Offset along Eave"
    assert found["edge"][1]["label"] == "Eave Edge" and "head_height" not in found
    assert properties.type_name(d1) == "Gable - 1800 mm"
    assert properties.category([d1]) == "Dormers (1)"
    types = dict((n, c) for n, _, c in properties.project_types(elements, "dormer"))
    assert types == {"Gable - 1800 mm": 1, "Flat - 2400 mm": 1}  # d and d2 differ by a window
    # Deleting the roof deletes its dormers, as Revit deletes what a host holds.
    removed, changed = properties.deletion(elements, ["r"])
    assert removed == ["r", "d", "d2", "d3"] and changed == []

    assert ("dormer", "Dormer Schedule") in schedules.available(project)
    table = schedules.table(project, "dormer")
    labels = [c["label"] for c in table["columns"]]
    assert labels == [
        "Mark",
        "Type",
        "Level",
        "Host",
        "Roof Type",
        "Width",
        "Front Height",
        "Window",
    ]
    cells = {tuple(r["ids"]): r["cells"] for r in table["rows"]}
    assert cells[("d",)][4:] == ["gable", "1800", "1500", "1000 x 1100"]
    assert cells[("d2",)][-1] == "None" and table["total"] == "Grand total: 3"
    edit = schedules.edited(project, "dormer", ["d3"], "width_mm", "2600")
    assert [e["width_mm"] for e in edit["elements"]] == [2600]
    Project.model_validate({**project, "elements": [*elements[:3], *edit["elements"]]})


def test_a_dormer_moves_on_its_slope_and_follows_its_roof():
    project = records()
    elements = project["elements"]
    by_id = {e["id"]: e for e in elements}
    # Moved alone, along the eave and up the slope (edge 2 runs -x, up its slope is -y).
    (moved,) = placing.moved_all(elements, ["d3"], 500, -200)
    assert moved["offset_mm"] == 5500 and moved["setback_mm"] == 700
    (far,) = placing.moved_all(elements, ["d"], 50000, 0)
    assert far["offset_mm"] == 12000  # its centre stays on the edge
    # With its roof it keeps its place on it.
    together = placing.moved_all(elements, ["r", "d"], 1000, 1000)
    assert together[1] == by_id["d"]
    # Mirrored with its roof, it stays over the same eave, measured from the edge's new start.
    roof, *mirrored = placing.mirrored_all(elements, ["r"], (0, 5000), (1, 5000), copy=False)
    after = {e["id"]: e for e in mirrored}
    assert (after["d2"]["edge"], after["d2"]["offset_mm"]) == (0, 3000)
    assert (after["d3"]["edge"], after["d3"]["offset_mm"]) == (2, 6000)
    flipped = Project.model_validate({**project, "elements": [roof, *mirrored]})
    for record in flipped.model_dump(mode="json")["elements"][1:]:
        origin, _, _ = dormers.dormer_frame(record, roof)
        before, _, _ = dormers.dormer_frame(by_id[record["id"]], by_id["r"])
        assert origin == pytest.approx((before[0], 10000 - before[1]))
    # A hip roof's ends swap; an outline's edges renumber.
    end = dormer(id="e1", edge=1, offset_mm=3000)
    _, flip = placing.mirrored_all([by_id["r"], end], ["r"], (6000, 0), (6000, 1), copy=False)
    assert (flip["edge"], flip["offset_mm"]) == (3, 5000)
    outline = {
        "kind": "roof",
        "id": "o",
        "storey": "loft",
        "roof_type": "outline",
        "length_mm": 1,
        "width_mm": 1,
        "eaves_mm": 0,
        "overhang_mm": 0,
        "outline": [[0, 0], [8000, 0], [8000, 6000], [0, 6000]],
    }
    full = Project.model_validate(house(None, dormer(id="o1", host="o", offset_mm=2000), outline))
    outline, on = full.model_dump(mode="json")["elements"][1:]
    roof, flip = placing.mirrored_all([outline, on], ["o"], (0, 0), (0, 1), copy=False)
    origin, _, _ = dormers.dormer_frame(flip, roof)
    assert flip["edge"] == 2 and origin == pytest.approx((-2000, 500))
    assert math.isclose(flip["offset_mm"], 6000)


def test_a_click_on_a_slope_places_a_dormer_over_its_eave_with_the_options_bars_values():
    project = records()
    elements = project["elements"]
    roof = elements[0]  # hip, 12000 x 8000
    # A click on the back slope, in from edge 2: its front's middle there.
    record = placing.dormer(elements, roof, (5000, 7000), None)
    assert (record["edge"], record["offset_mm"], record["setback_mm"]) == (2, 7000, 1000)
    assert record["id"] == "dormer_1" and record["host"] == "r" and record["storey"] == "loft"
    assert (record["width_mm"], record["roof_type"], record["window"]) == (1800, "gable", {})
    # On the hipped end the nearest eave is the end's.
    assert placing.dormer(elements, roof, (11000, 4000))["edge"] == 1
    # A type's values, with the Options Bar's over them: another roof takes its own pitch.
    shed = dict(next(e for e in elements if e["id"] == "d2"), roof_type="shed", pitch_deg=12)
    made = placing.dormer([*elements, record], roof, (3000, 600), shed, 1400, "flat", False)
    assert made["id"] == "dormer_2"
    assert (made["width_mm"], made["roof_type"], made["window"]) == (1400, "flat", None)
    assert "pitch_deg" not in made and made["front_height_mm"] == shed["front_height_mm"]
    kept = placing.dormer(elements, roof, (3000, 600), shed, window=True)
    assert kept["roof_type"] == "shed" and kept["pitch_deg"] == 12 and kept["window"] == {}
    Project.model_validate({**project, "elements": [*elements, record, made]})
    with pytest.raises(ValueError, match="Click on a slope of the roof r"):
        placing.dormer(elements, roof, (20000, 4000))
    # An outline roof's overhang is on its slopes too.
    outline = {"kind": "roof", "id": "o", "storey": "loft", "roof_type": "outline",
               "outline": [[0, 0], [8000, 0], [8000, 6000], [0, 6000]], "overhang_mm": 300,
               "pitch_deg": 35}  # fmt: skip
    assert placing.dormer([], outline, (4000, -200))["setback_mm"] == -200
    with pytest.raises(ValueError, match="Click on a slope of the roof o"):
        placing.dormer([], outline, (4000, -400))
    # The preview: its front across its width at the click, its cheeks up the slope.
    back_left, front_left, front_right, back_right = placing.dormer_outline(record, roof)
    assert front_left == pytest.approx((5900, 7000)) and front_right == pytest.approx((4100, 7000))
    assert back_left[1] < 7000 and back_left[0] == pytest.approx(5900)
