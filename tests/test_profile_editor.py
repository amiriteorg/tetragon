"""Pure logic behind the Profiles mode, form sections, element editing and canvas views."""

import inspect
import json

import pytest

from tetragon import profiles, studio
from tetragon.families import PRESETS, instantiate
from tetragon.library import family_schema


def test_tidy_rounds_to_a_tenth_and_drops_negative_zero():
    assert profiles.tidy([[74.638854, -0.0], [-0.04, 1.25]]) == [[74.6, 0.0], [0.0, 1.2]]
    tidied = profiles.tidy(PRESETS["half-round-gutter"]["profile"])
    assert "-0.0" not in json.dumps(tidied) and profiles.validate(tidied) is None


@pytest.mark.parametrize("name", sorted(profiles.GENERATORS))
def test_generator_params_match_the_generators(name):
    signature = inspect.signature(profiles.GENERATORS[name]).parameters
    params = profiles.GENERATOR_PARAMS[name]
    assert [p[0] for p in params] == list(signature)
    for key, _, default, low, high, kind in params:
        expected = signature[key].default
        assert default == (
            [list(s) for s in expected] if isinstance(expected, tuple) else expected
        ), key
        if isinstance(kind, tuple):
            assert default in kind
        elif kind != "steps":
            assert low <= default <= high
    assert profiles.validate(profiles.generate(name, **{p[0]: p[2] for p in params})) is None
    assert name in profiles.GENERATOR_TITLES


def test_vertex_picking_insertion_and_removal():
    square = profiles.rectangle(100, 100)
    assert profiles.nearest_vertex(square, [98, 3], 5) == 1
    assert profiles.nearest_vertex(square, [50, 50], 5) is None
    edge, foot = profiles.nearest_edge(square, [40, 3], 5)
    assert edge == 0 and foot == [40, 0]
    assert profiles.nearest_edge(square, [50, 50], 5) is None
    inserted = profiles.insert_vertex(square, edge, [40, 0])
    assert inserted[:3] == [[0, 0], [40, 0], [100, 0]] and len(inserted) == 5
    assert profiles.validate(inserted) is None
    assert profiles.remove_vertex(inserted, 1) == square
    with pytest.raises(ValueError):
        profiles.remove_vertex(profiles.eave_kick(), 0)


def test_history_undo_redo_and_branching():
    history = profiles.History("a", limit=3)
    assert not history.push("a") and not history.can_undo()
    for state in "bcd":
        history.push(state)
    assert history.states == ["b", "c", "d"]  # the limit drops the oldest
    assert history.undo() == "c" and history.undo() == "b" and history.undo() == "b"
    assert history.redo() == "c" and history.can_redo()
    history.push("x")
    assert not history.can_redo() and history.states == ["b", "c", "x"]


def test_form_sections_cover_every_field_of_the_mapped_kinds():
    for kind in studio.FORM_SECTIONS:
        fields = family_schema(kind)["fields"]
        sections = studio.form_sections(kind, fields)
        names = [f["name"] for s in sections for f in s["fields"]]
        assert len(names) == len(set(names))
        assert "Other" not in [s["title"] for s in sections], (kind, sections[-1])
        editable = {f["name"] for f in fields if not f["placement"]} - studio.FAMILY_HIDDEN
        assert set(names) == editable, kind
        edit = studio.form_sections(kind, fields, editing=True)
        edit_names = {f["name"] for s in edit for f in s["fields"]}
        assert edit_names == {f["name"] for f in fields} - studio.EDIT_HIDDEN, kind
        assert edit[0]["title"] == "Identity" and edit[1]["title"] == "Placement"


def test_form_sections_collapse_advanced_ones_unless_changed():
    fields = family_schema("balcony")["fields"]
    sections = {s["title"]: s for s in studio.form_sections("balcony", fields)}
    assert list(sections)[:5] == ["Size", "Railing", "Handrail and deck", "Underside", "Shape"]
    assert sections["Size"]["open"] and not sections["Shape"]["open"]
    changed = {s["title"]: s for s in studio.form_sections("balcony", fields, {"left_splay_mm"})}
    assert changed["Shape"]["open"] and changed["Shape"]["changed"] == 1
    assert sections["Railing"]["changed"] == 0
    # A family that uses an advanced feature shows it: the DK door's transom.
    door = studio.form_values(
        family_schema("door")["fields"], instantiate("dk-unequal-glazed-door")
    )
    opened = {
        s["title"]: s["open"]
        for s in studio.form_sections("door", family_schema("door")["fields"], values=door)
    }
    assert opened["Sidelight and head"] and opened["Sprosser"] and not opened["Appearance"]
    # Unmapped kinds keep one plain section; unknown new fields fall into Other.
    gutter = studio.form_sections("gutter", family_schema("gutter")["fields"])
    assert [s["title"] for s in gutter] == ["Parameters"]
    extra = fields + [{"name": "new_mm", "placement": False}]
    assert studio.form_sections("balcony", extra)[-1]["title"] == "Other"


def test_product_dimensions_changed_decides_the_reference_default():
    futura = instantiate("idealcombi-futura-plus-window")
    assert studio.product_dimensions_changed(futura, {"frame_mm"}) == ["frame_mm"]
    assert studio.product_dimensions_changed(futura, {"rows", "material"}) == []
    tap = instantiate("unikfunkis-tap48-window")
    assert studio.product_dimensions_changed(tap, {"depth_mm", "rows"}) == ["depth_mm"]
    balcony = instantiate("danish-steel-balcony-norrebro")
    assert studio.product_dimensions_changed(balcony, {"frame_height_mm", "soffit_mm"}) == [
        "frame_height_mm",
        "soffit_mm",
    ]
    assert studio.product_dimensions_changed(instantiate("danish-casement"), {"frame_mm"}) == []


@pytest.mark.parametrize(
    "message, fields",
    [
        ("w1: opening extends past wall end", ["offset_mm"]),
        ("Overlapping openings: w1 and w2", ["offset_mm"]),
        ("w1: opening extends above wall", ["sill_mm"]),
        ("w1: opening must reference a wall on the same storey", ["host"]),
        ("w1: frame extends beyond host thickness", ["host"]),
        ("1 validation error\n0.wall\n  Value error, Wall baseline must be at least 1 mm", ["end"]),
        ("Value error, Sweep segments must be at least 1 mm", ["path"]),
        ("w: unknown capping element", ["cap_by"]),
        ("w: a wall is capped only by a roof or sweep", ["cap_by"]),
        ("1 validation error for list\n0.balcony.origin\n  Input should be", ["origin"]),
        ("Revision conflict; reload the project before changing it", []),
    ],
)
def test_insert_error_fields(message, fields):
    assert studio.insert_error_fields(message) == fields


def test_cap_choices_offer_roofs_and_plain_sweeps():
    project = {
        "elements": [
            {"id": "w", "kind": "wall"},
            {"id": "r", "kind": "roof"},
            {"id": "s", "kind": "sweep"},
            {"id": "c", "kind": "cornice"},
        ]
    }
    assert studio.cap_choices(project) == [("r", "r · roof"), ("s", "s · sweep")]


def test_grid_step_and_viewport():
    assert studio.grid_step(1) == 20  # 1 px/mm: 12 px needs 20 mm in the 1-2-5 series
    assert studio.grid_step(10) == 2 and studio.grid_step(100) == 0.2
    assert studio.grid_step(0.05) == 500
    view = studio.Viewport().fit([0, 0, 200, 100], 440, 240, margin=20)
    assert view.scale == 2 and view.to_screen((0, 0)) == (20, 220)
    assert view.to_world(*view.to_screen((37, -12))) == pytest.approx((37, -12))
    before = view.to_world(100, 60)
    view.zoom(3, 100, 60)
    assert view.scale == 6 and view.to_world(100, 60) == pytest.approx(before)
    view.pan(10, -5)
    assert view.to_screen(before) == pytest.approx((110, 55))
    view.zoom(1e9, 0, 0)
    assert view.scale == 1e3


def test_profile_family_payload_tidies_and_checks():
    payload = studio.profile_family_payload(
        "rail-70",
        " Cumaru rail ",
        "sweep",
        profiles.handrail(70, 45, radius_mm=6),
        [[[-10, 10], [10, 10], [0, 20.04]]],
        "Cumaru",
        "#8a5a3c",
    )
    assert payload["name"] == "Cumaru rail" and payload["kind"] == "sweep"
    assert payload["parameters"]["profile_voids"] == [[[-10, 10], [10, 10], [0, 20.0]]]
    assert all(v == round(v, 1) for p in payload["parameters"]["profile"] for v in p)
    assert payload["parameters"]["material"] == "Cumaru"
    bare = studio.profile_family_payload("g", "G", "gutter", profiles.box_gutter(), [])
    assert set(bare["parameters"]) == {"profile", "profile_voids"}
    with pytest.raises(ValueError):
        studio.profile_family_payload("g", "G", "roof", profiles.box_gutter(), [])
    with pytest.raises(ValueError):
        studio.profile_family_payload("g", "G", "gutter", profiles.box_gutter(), [], color="red")


def test_path_from_points_is_storey_relative_and_deduplicated():
    points = [(0, 0, 5800), (0.04, 0, 5800), (6000, 0, 5800.04), (6000, 3000.06, 6800)]
    assert studio.path_from_points(points, 3000) == [
        [0, 0, 2800],
        [6000, 0, 2800],
        [6000, 3000.1, 3800],
    ]
    with pytest.raises(ValueError):
        studio.path_from_points([(0, 0, 0), (0.5, 0, 0)])


def test_selection_target_reads_the_model_record():
    record = json.dumps({"id": "house", "revision": 4, "elements": [{"id": "w1"}]})
    assert studio.selection_target(record, "w1") == ("house", 4)
    with pytest.raises(ValueError, match="not in the model"):
        studio.selection_target(record, "w9")
    with pytest.raises(ValueError, match="readable"):
        studio.selection_target("{", "w1")
    assert studio.validate_element_args("/c/e.json") == ["validate-element", "/c/e.json"]


def test_edit_values_and_edited_element_keep_identity():
    fields = family_schema("window")["fields"]
    element = {
        **instantiate("danish-casement"),
        "id": "w1",
        "storey": "ground",
        "host": "front",
        "offset_mm": 500,
        "evidence": {"status": "estimated"},
    }
    values = studio.edit_values(fields, element)
    assert values["offset_mm"] == 500 and values["sill_mm"] == 900 and "product" not in values
    edited = studio.edited_element(element, {**values, "width_mm": 1300, "id": "x", "host": "y"})
    assert edited["width_mm"] == 1300 and edited["id"] == "w1" and edited["host"] == "front"
    assert edited["evidence"] == {"status": "estimated"} and edited["family"] == "danish-casement"


def test_describe_names_rings_and_one_based_positions():
    outline = profiles.rectangle(100, 50)
    bowtie = [[0, 0], [10, 10], [0, 10], [10, 0]]
    assert profiles.describe(profiles.diagnose(bowtie)) == [
        "Outline encloses no area",
        "Outline: edges 1 and 3 cross",
    ]
    outside = profiles.diagnose(outline, [[[90, 10], [120, 10], [120, 20]]])
    assert profiles.describe(outside) == ["Void 1 must lie strictly inside the outline"]
    overlap = profiles.diagnose(
        outline, [[[10, 10], [40, 10], [40, 40]], [[20, 12], [45, 12], [45, 45]]]
    )
    assert "Void 2 overlaps or touches void 1" in profiles.describe(overlap)
    short = profiles.diagnose([[0, 0], [100, 0], [100, 0.5], [0, 50]])
    assert profiles.describe(short) == ["Outline: edge 2 is shorter than 1 mm"]
    assert profiles.describe(profiles.diagnose(outline[::-1])) == [
        "Outline runs clockwise (allowed)"
    ]


def test_wall_insert_summary_reads_points_role_and_caps():
    project = {"revision": 4, "storeys": [{"id": "g", "name": "Ground"}], "elements": []}
    wall = {
        "kind": "wall",
        "id": "wall-1",
        "storey": "g",
        "start": [3000.0, 200.0],
        "end": [3000.0, 3800.0],
        "role": "interior",
        "cap_by": ["roof-1"],
    }
    text = studio.insert_summary(wall, project, "Brick cavity wall")
    assert "from (3 000, 200) to (3 000, 3 800) mm, 3 600 mm long" in text
    assert "interior, capped by roof-1" in text
    plain = studio.insert_summary({**wall, "role": "exterior", "cap_by": []}, project)
    assert "exterior" in plain and "capped" not in plain
