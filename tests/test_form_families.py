"""Revit's loadable Generic Model families, from in-place forms (tetragon.library): a form saved
as a family keeps its shape about its insertion point, and an instance is placed at a point,
turned, or given its own outline as before."""

import pytest

from tetragon.library import FamilyLibrary, form_about, placed_form
from tetragon.models import Project
from tetragon.storage import Workspace

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
# A blend: a 4000 x 2000 base at (10000, 20000)-(14000, 22000) to a 2000 x 1000 top.
BLEND = {"kind": "form", "id": "plinth", "storey": "g", "material": "Granite", "height_mm": 900,
         "shape": "blend",
         "outline": [[10000, 20000], [14000, 20000], [14000, 22000], [10000, 22000]],
         "top_outline": [[11000, 20500], [13000, 20500], [13000, 21500], [11000, 21500]]}  # fmt: skip
DOME = {"kind": "form", "id": "dome", "storey": "g", "shape": "revolution",
        "outline": [[-1000, 4000], [1000, 4000], [1000, 6000], [-1000, 6000]],
        "axis": [0, 5000], "profile": [[0, 0], [1000, 0], [0, 800]], "height_mm": 800}  # fmt: skip


def project(*elements):
    return Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                   "elements": list(elements)}).model_dump(mode="json")  # fmt: skip


def test_a_form_family_keeps_its_shape_about_its_insertion_point(tmp_path):
    library = FamilyLibrary(Workspace(tmp_path))
    family = library.capture(BLEND, "plinth", "Plinth")
    stored = family.parameters
    # About the middle of its outline's extent (12000, 21000).
    assert stored["outline"] == [[-2000, -1000], [2000, -1000], [2000, 1000], [-2000, 1000]]
    assert stored["top_outline"] == [[-1000, -500], [1000, -500], [1000, 500], [-1000, 500]]
    assert stored["shape"] == "blend" and stored["material"] == "Granite"
    assert stored["height_mm"] == 900
    # Placed at a point, turned a quarter: the base and the top alike.
    (placed,) = library.place(project(), "plinth", [
        {"id": "p1", "storey": "g", "at": [500, 300], "rotation_deg": 90}])  # fmt: skip
    assert placed["outline"] == [[1500, -1700], [1500, 2300], [-500, 2300], [-500, -1700]]
    assert placed["top_outline"][0] == [1000, -700]
    assert "rotation_deg" not in placed and placed["family"] == "plinth"
    Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS, "elements": [placed]})
    # An instance given its own outline is placed as before (the top kept as the family's).
    (own,) = library.place(project(), "plinth", [
        {"id": "p2", "storey": "g", "outline": [[0, 0], [4000, 0], [4000, 2000], [0, 2000]]}])  # fmt: skip
    assert own["outline"][1] == [4000, 0]
    with pytest.raises(ValueError, match="not both"):
        library.place(project(), "plinth", [{"id": "p3", "storey": "g", "at": [0, 0],
                                             "outline": [[0, 0], [1, 0], [1, 1]]}])  # fmt: skip
    with pytest.raises(ValueError, match="at a point"):
        library.place(project(), "plinth", [{"id": "p4", "storey": "g"}])


def test_a_revolutions_axis_moves_with_it():
    about = form_about(DOME)
    assert about["axis"] == [0, 0] and about["outline"][0] == [-1000, -1000]
    placed = placed_form(about, (3000, -2000), 45)
    assert placed["axis"] == [3000, -2000]
    assert placed["outline"][0] == pytest.approx([3000, -2000 - 1414.2], abs=0.1)
    assert placed["profile"] == DOME["profile"]  # radius and height: no plan position


PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "scale": 50, "detail": "architectural"}  # fmt: skip
# A kiosk's 3000 x 2000 outline in two detail lines, one drawn backwards, at (5000, 5000).
KIOSK = [
    {"id": "a", "kind": "detail_line", "points": [[5000, 5000, 0], [8000, 5000, 0],
                                                  [8000, 7000, 0]]},
    {"id": "b", "kind": "detail_line", "points": [[5000, 5000, 0], [5000, 7000, 0],
                                                  [8000, 7000, 0]]},
]  # fmt: skip


def test_a_form_family_is_sketched_in_a_plan(tmp_path):
    from tetragon.studio import form_family_payload

    drawing = {**PLAN, "annotations": KIOSK}
    payload = form_family_payload("kiosk", "Kiosk", drawing, ["a", "b"], (6500, 6000), 2600,
                                  "Timber")  # fmt: skip
    assert payload["kind"] == "form"
    assert sorted(map(tuple, payload["parameters"]["outline"])) == [
        (-1500, -1000), (-1500, 1000), (1500, -1000), (1500, 1000)]  # fmt: skip
    assert payload["parameters"]["height_mm"] == 2600
    library = FamilyLibrary(Workspace(tmp_path))
    from tetragon.library import Family

    library.save(Family.model_validate(payload))
    (placed,) = library.place(project(), "kiosk", [{"id": "k", "storey": "g", "at": [0, 0]}])
    Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS, "elements": [placed]})
    assert placed["height_mm"] == 2600 and placed["material"] == "Timber"
    section = {**drawing, "axis": "y", "direction": -1}
    with pytest.raises(ValueError, match="sketched in a plan"):
        form_family_payload("k", "K", section, ["a", "b"], (0, 0), 2600)
    hole = {"id": "h", "kind": "filled_region",
            "points": [[6000, 5500, 0], [6500, 5500, 0], [6500, 6000, 0]]}  # fmt: skip
    with pytest.raises(ValueError, match="no voids"):
        form_family_payload("k", "K", {**PLAN, "annotations": [*KIOSK, hole]},
                            ["a", "b", "h"], (0, 0), 2600)  # fmt: skip
    with pytest.raises(ValueError, match="height"):
        form_family_payload("k", "K", drawing, ["a", "b"], (0, 0), 0)


async def test_the_mcp_tool_saves_a_form_family(tmp_path):
    import json

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.config import Settings
    from tetragon.server import create_server
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(
        {"id": "p", "name": "P", "storeys": STOREYS, "drawings": [{**PLAN, "annotations": KIOSK}]}))  # fmt: skip
    server = create_server(service)
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        saved = await client.call_tool("form_family_from_view", {
            "project_id": "p", "view_id": "plan", "line_ids": ["a", "b"],
            "insertion_point": [6500, 6000], "family_id": "kiosk", "name": "Kiosk",
            "height_mm": 2600})  # fmt: skip
    assert not saved.isError, saved.content
    family = json.loads(saved.content[0].text)
    assert family["kind"] == "form" and family["parameters"]["height_mm"] == 2600
    assert service.workspace.load("p").revision == 0


def test_a_revolution_family_is_sketched_in_a_section(tmp_path):
    from tetragon.studio import form_family_payload

    # A section looking north: its frame is the model's x across and z up.
    section = {"id": "aa", "title": "A-A", "kind": "section", "axis": "y", "position_mm": 2000,
               "direction": -1, "scale": 20, "detail": "architectural"}  # fmt: skip
    corners = [(3000, 0), (4000, 0), (4000, 500), (3000, 900)]
    lines = [{"id": f"l{i}", "kind": "detail_line",
              "points": [[*corners[i][:1], 2000, corners[i][1]],
                         [corners[(i + 1) % 4][0], 2000, corners[(i + 1) % 4][1]]]}
             for i in range(4)]  # fmt: skip
    drawing = {**section, "annotations": lines}
    ids = [line["id"] for line in lines]
    payload = form_family_payload("finial", "Finial", drawing, ids, (3000, 0), shape="revolution")
    stored = payload["parameters"]
    assert stored["shape"] == "revolution" and stored["axis"] == [0.0, 0.0]
    assert sorted(map(tuple, stored["profile"])) == [(0, 0), (0, 900), (1000, 0), (1000, 500)]
    assert stored["height_mm"] == 900 and stored["outline"][2] == [1000, 1000]
    library = FamilyLibrary(Workspace(tmp_path))
    from tetragon.library import Family

    library.save(Family.model_validate(payload))
    (placed,) = library.place(project(), "finial", [{"id": "f", "storey": "g", "at": [500, 700]}])
    assert placed["axis"] == [500, 700]
    Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS, "elements": [placed]})
    with pytest.raises(ValueError, match="one side of its axis"):
        form_family_payload("f", "F", drawing, ids, (3500, 0), shape="revolution")
    with pytest.raises(ValueError, match="section or elevation"):
        form_family_payload("f", "F", {**PLAN, "annotations": KIOSK}, ["a", "b"], (0, 0),
                            shape="revolution")  # fmt: skip


def test_a_blend_family_is_sketched_in_a_plan_as_two_loops(tmp_path):
    from tetragon.studio import form_family_payload

    base = [(0, 0), (4000, 0), (4000, 2000), (0, 2000)]
    # The top drawn from another corner and the other way round: paired with the base's
    # corners all the same.
    top = [(3000, 1500), (1000, 1500), (1000, 500), (3000, 500)]

    def ring(name, corners):
        return [{"id": f"{name}{i}", "kind": "detail_line",
                 "points": [[*corners[i], 0], [*corners[(i + 1) % len(corners)], 0]]}
                for i in range(len(corners))]  # fmt: skip

    lines = ring("b", base) + ring("t", top)
    drawing = {**PLAN, "annotations": lines}
    ids = [line["id"] for line in lines]
    payload = form_family_payload("obelisk", "Obelisk", drawing, ids, (2000, 1000), 3000,
                                  shape="blend")  # fmt: skip
    stored = payload["parameters"]
    assert stored["shape"] == "blend" and stored["height_mm"] == 3000
    pairs = list(zip(stored["outline"], stored["top_outline"], strict=True))
    for (bx, by), (tx, ty) in pairs:  # each top corner on the base corner's side
        assert (bx > 0) == (tx > 0) and (by > 0) == (ty > 0)
    library = FamilyLibrary(Workspace(tmp_path))
    from tetragon.library import Family

    library.save(Family.model_validate(payload))
    (placed,) = library.place(project(), "obelisk", [{"id": "o", "storey": "g", "at": [0, 0]}])
    Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS, "elements": [placed]})
    triangle = ring("x", [(1000, 500), (3000, 500), (2000, 1500)])
    with pytest.raises(ValueError, match="as many corners"):
        form_family_payload("o", "O", {**PLAN, "annotations": ring("b", base) + triangle},
                            [f"b{i}" for i in range(4)] + [f"x{i}" for i in range(3)],
                            (0, 0), 3000, shape="blend")  # fmt: skip


# A 1200 x 600 kiosk counter with a 200 mm notch at its back-left corner, about its insertion
# point; width and depth as Revit's Family Editor labels them on reference planes.
COUNTER = {"kind": "form", "id": "counter", "storey": "g", "material": "Oak", "height_mm": 1100,
           "outline": [[-600, -300], [600, -300], [600, 300], [-400, 300], [-400, 100],
                       [-600, 100]]}  # fmt: skip
SIZES = {"width_mm": 1200, "depth_mm": 600}
PLANES = {
    "left": {"axis": "x", "of": "width_mm", "factor": -0.5},
    "right": {"axis": "x", "of": "width_mm", "factor": 0.5},
    "front": {"axis": "y", "of": "depth_mm", "factor": -0.5},
    "back": {"axis": "y", "of": "depth_mm", "factor": 0.5},
}


def counter_family(tmp_path):
    from tetragon.library import Family, parametrized_form

    library = FamilyLibrary(Workspace(tmp_path))
    family = library.capture(COUNTER, "counter", "Counter")
    parameters, locks = parametrized_form(family.parameters, SIZES, PLANES)
    library.save(Family.model_validate({**family.model_dump(mode="json"), "parameters": parameters}),
                 family.revision)  # fmt: skip
    return library, parameters, locks


def test_a_parametric_form_familys_corners_lock_to_its_reference_planes(tmp_path):
    """Corners lying on a plane are locked to it; the notch's inner corners, on none, keep their
    mm. At its own dimensions the outline is unchanged."""
    library, parameters, locks = counter_family(tmp_path)
    assert parameters["sketch"] == [["left", "front"], ["right", "front"], ["right", "back"],
                                    [-400, "back"], [-400, 100], ["left", 100]]  # fmt: skip
    assert locks == {"left": 2, "right": 2, "front": 2, "back": 2}
    (placed,) = library.place(project(), "counter", [{"id": "c1", "storey": "g", "at": [0, 0]}])
    built = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [placed]}).elements[0]  # fmt: skip
    assert [list(p) for p in built.outline] == COUNTER["outline"]


def test_a_parametric_form_follows_its_dimensions_placed_and_turned(tmp_path):
    """A wider, deeper counter, placed at (5000, 2000) and turned a quarter: its locked corners
    move with the planes, the notch's fixed ones stay; the instance keeps its placement, so
    a later change of a dimension reshapes it where it stands."""
    library, _, _ = counter_family(tmp_path)
    (placed,) = library.place(project(), "counter", [
        {"id": "c1", "storey": "g", "at": [5000, 2000], "rotation_deg": 90,
         "dimensions": {"width_mm": 2000}}])  # fmt: skip
    assert placed["dimensions"] == {"width_mm": 2000, "depth_mm": 600}  # the type's depth kept
    assert placed["placement"] == {"at": [5000, 2000], "rotation_deg": 90}
    model = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [placed]})  # fmt: skip
    outline = [list(p) for p in model.elements[0].outline]
    # Local (-1000, -300) turned a quarter: (300, -1000), then moved to (5000, 2000).
    assert outline[0] == [5300, 1000] and outline[1] == [5300, 3000]
    assert outline[4] == [4900, 1600]  # the notch's fixed corner (-400, 100), turned and moved
    data = model.model_dump(mode="json")
    data["elements"][0]["dimensions"]["depth_mm"] = 1000
    deeper = Project.model_validate(data).elements[0]
    assert list(deeper.outline[0]) == [5500, 1000]  # the front plane moved 200 mm out


def test_a_parametric_form_refuses_what_its_planes_cannot_hold(tmp_path):
    from tetragon.library import parametrized_form

    library = FamilyLibrary(Workspace(tmp_path))
    stored = library.capture(COUNTER, "counter", "Counter").parameters
    with pytest.raises(ValueError, match="lies on no corner"):
        parametrized_form(stored, SIZES, {**PLANES, "middle": {"axis": "x", "offset_mm": 50}})
    with pytest.raises(ValueError, match="isn't given"):
        parametrized_form(stored, {"width_mm": 1200}, PLANES)
    with pytest.raises(ValueError, match="isn't parametric yet"):
        parametrized_form(parametrized_form(stored, SIZES, PLANES)[0], SIZES, PLANES)
    _, parameters, _ = counter_family(tmp_path / "x")
    form = {**parameters, "id": "f", "storey": "g", "kind": "form"}
    for broken, message in (
        ({"sketch": [["left", "front"], ["front", "left"], ["right", "back"]]}, "runs across"),
        ({"sketch": [["left", "front"], ["nowhere", "front"], ["right", "back"]]}, "has not got"),
        ({"dimensions": {"width_mm": 1200}}, "which the form has not got"),
        ({"dimensions": {"width_mm": 1200, "depth_mm": 0}}, "greater than 0"),
    ):
        with pytest.raises(ValueError, match=message):
            Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [{**form, **broken}]})  # fmt: skip
    # A parametric family's outline follows its sketch: an instance can't give its own.
    with pytest.raises(ValueError, match="follows its sketch"):
        counter_family(tmp_path / "y")[0].place(project(), "counter", [
            {"id": "c", "storey": "g", "outline": [[0, 0], [1, 0], [1, 1]]}])  # fmt: skip


async def test_the_mcp_tool_makes_a_form_family_parametric(tmp_path):
    import json

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.config import Settings
    from tetragon.server import create_server
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    family = service.families.capture(COUNTER, "counter", "Counter")
    server = create_server(service)
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        made = await client.call_tool("parametrize_form_family", {
            "family_id": "counter", "dimensions": SIZES, "planes": PLANES,
            "expected_revision": family.revision})  # fmt: skip
        bad = await client.call_tool("parametrize_form_family", {
            "family_id": "counter", "dimensions": SIZES, "planes": PLANES,
            "expected_revision": family.revision})  # fmt: skip
    assert not made.isError, made.content
    result = json.loads(made.content[0].text)
    assert result["locks"]["left"] == 2 and result["family"]["parameters"]["sketch"][0] == [
        "left", "front"]  # fmt: skip
    assert bad.isError  # a stale revision, and already parametric


def test_a_type_of_a_parametric_family_and_an_instance_edit_reshape_the_form(tmp_path):
    """Revit's family types: a type that extends the counter with its own dimensions places a
    bigger one; set_element_parameters on an instance's dimensions reshapes it in the project."""
    from tetragon.config import Settings
    from tetragon.library import Family
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    library = service.families
    family = library.capture(COUNTER, "counter", "Counter")
    service.parametrize_form_family("counter", SIZES, PLANES, family.revision)
    library.save(Family.model_validate({"id": "counter-long", "name": "Counter, long",
                                        "kind": "form", "extends": "counter",
                                        "parameters": {"dimensions": {"width_mm": 2400,
                                                                      "depth_mm": 600}}}))  # fmt: skip
    service.workspace.save(Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS}))
    service.place_family("p", 0, "counter-long", [{"id": "c1", "storey": "g", "at": [0, 0]}])
    placed = service.workspace.load("p").elements[0]
    assert [list(p) for p in placed.outline][:2] == [[-1200, -300], [1200, -300]]
    service.set_parameters("p", 1, ["c1"], {"dimensions": {"width_mm": 3000, "depth_mm": 600}})
    edited = service.workspace.load("p").elements[0]
    assert [list(p) for p in edited.outline][:2] == [[-1500, -300], [1500, -300]]


def test_a_parametric_blend_reshapes_its_base_and_its_top(tmp_path):
    """The plinth (a 4000 x 2000 base lofted to a 2000 x 1000 top): its base on width and depth
    planes, its top on planes of its own. A longer plinth with a narrower top places as such,
    base and top alike."""
    from tetragon.library import parametrized_form

    library = FamilyLibrary(Workspace(tmp_path))
    stored = library.capture(BLEND, "plinth", "Plinth").parameters
    sizes = {"width_mm": 4000, "depth_mm": 2000, "top_width_mm": 2000, "top_depth_mm": 1000}
    planes = {
        "left": {"axis": "x", "of": "width_mm", "factor": -0.5},
        "right": {"axis": "x", "of": "width_mm", "factor": 0.5},
        "front": {"axis": "y", "of": "depth_mm", "factor": -0.5},
        "back": {"axis": "y", "of": "depth_mm", "factor": 0.5},
        "top_left": {"axis": "x", "of": "top_width_mm", "factor": -0.5},
        "top_right": {"axis": "x", "of": "top_width_mm", "factor": 0.5},
        "top_front": {"axis": "y", "of": "top_depth_mm", "factor": -0.5},
        "top_back": {"axis": "y", "of": "top_depth_mm", "factor": 0.5},
    }
    parameters, locks = parametrized_form(stored, sizes, planes)
    assert parameters["sketch_top"] == [["top_left", "top_front"], ["top_right", "top_front"],
                                        ["top_right", "top_back"], ["top_left", "top_back"]]  # fmt: skip
    assert all(held == 2 for held in locks.values())
    form = {**parameters, "id": "p1", "storey": "g", "kind": "form",
            "dimensions": {**sizes, "width_mm": 6000, "top_width_mm": 1500}}  # fmt: skip
    built = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [form]}).elements[0]  # fmt: skip
    assert [list(p) for p in built.outline][:2] == [[-3000, -1000], [3000, -1000]]
    assert [list(p) for p in built.top_outline][:2] == [[-750, -500], [750, -500]]
    with pytest.raises(ValueError, match="sketches its top too"):
        Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                "elements": [{**form, "sketch_top": None}]})  # fmt: skip


def test_a_parametric_forms_height_is_one_of_its_dimensions(tmp_path):
    """Revit's Height parameter: the counter's height as a dimension, so a type, a placement or
    an edit of it changes the height as width and depth change the outline."""
    from tetragon.library import Family, parametrized_form

    library = FamilyLibrary(Workspace(tmp_path))
    family = library.capture(COUNTER, "counter", "Counter")
    sizes = {**SIZES, "height_mm": 1100}
    parameters, _ = parametrized_form(family.parameters, sizes, PLANES, height_from="height_mm")
    assert parameters["height_from"] == "height_mm" and parameters["height_mm"] == 1100
    library.save(Family.model_validate({**family.model_dump(mode="json"), "parameters": parameters}),
                 family.revision)  # fmt: skip
    (placed,) = library.place(project(), "counter", [
        {"id": "c1", "storey": "g", "at": [0, 0], "dimensions": {"height_mm": 900}}])  # fmt: skip
    model = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [placed]})  # fmt: skip
    assert model.elements[0].height_mm == 900
    data = model.model_dump(mode="json")
    assert data["elements"][0]["height_from"] == "height_mm"
    data["elements"][0]["dimensions"]["height_mm"] = 1250
    assert Project.model_validate(data).elements[0].height_mm == 1250
    # Width still drives the outline beside it.
    assert [list(p) for p in model.elements[0].outline][0] == [-600, -300]
    with pytest.raises(ValueError, match="isn't given"):
        parametrized_form(family.parameters, SIZES, PLANES, height_from="height_mm")
    data["elements"][0]["height_from"] = "tall_mm"
    with pytest.raises(ValueError, match="Its height is dimension tall_mm"):
        Project.model_validate(data)
    # A form without a sketch can't take its height from a dimension.
    with pytest.raises(ValueError):
        Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                "elements": [{**COUNTER, "height_from": "height_mm"}]})  # fmt: skip


def test_a_form_without_height_from_serialises_as_before(tmp_path):
    _, parameters, _ = counter_family(tmp_path)
    assert "height_from" not in parameters
    form = {**parameters, "id": "f", "storey": "g", "kind": "form"}
    dumped = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                     "elements": [form]}).model_dump(mode="json")  # fmt: skip
    assert "height_from" not in dumped["elements"][0]


# A finial: a 400 mm radius drum 600 tall, stepping in to a 150 mm radius cap at 900, about its
# axis at the insertion point.
FINIAL = {"kind": "form", "id": "finial", "storey": "g", "material": "Zinc", "shape": "revolution",
          "outline": [[-400, -400], [400, -400], [400, 400], [-400, 400]], "axis": [0, 0],
          "profile": [[0, 0], [400, 0], [400, 600], [150, 600], [150, 900], [0, 900]],
          "height_mm": 900}  # fmt: skip
FINIAL_SIZES = {"radius_mm": 400, "drum_mm": 600, "height_mm": 900}
FINIAL_PLANES = {
    "axis": {"axis": "r"},
    "rim": {"axis": "r", "of": "radius_mm", "factor": 1},
    "base": {"axis": "z"},
    "drum": {"axis": "z", "of": "drum_mm", "factor": 1},
    "top": {"axis": "z", "of": "height_mm", "factor": 1},
}


def test_a_parametric_revolution_follows_its_radius_and_heights(tmp_path):
    """Revit's Revolve in a family, its profile locked to planes in its section: a wider,
    taller finial placed at (2000, 3000) widens its drum, raises its cap and keeps the cap's
    fixed 150 mm radius; its outline is the square round its new radius, its height its top."""
    from tetragon.library import Family, parametrized_form

    library = FamilyLibrary(Workspace(tmp_path))
    family = library.capture(FINIAL, "finial", "Finial")
    parameters, locks = parametrized_form(family.parameters, FINIAL_SIZES, FINIAL_PLANES)
    assert parameters["sketch"] == [["axis", "base"], ["rim", "base"], ["rim", "drum"],
                                    [150, "drum"], [150, "top"], ["axis", "top"]]  # fmt: skip
    assert locks == {"axis": 2, "rim": 2, "base": 2, "drum": 2, "top": 2}
    library.save(Family.model_validate({**family.model_dump(mode="json"), "parameters": parameters}),
                 family.revision)  # fmt: skip
    (same,) = library.place(project(), "finial", [{"id": "f0", "storey": "g", "at": [0, 0]}])
    (placed,) = library.place(project(), "finial", [
        {"id": "f1", "storey": "g", "at": [2000, 3000],
         "dimensions": {"radius_mm": 500, "height_mm": 1200}}])  # fmt: skip
    model = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [same, placed]})  # fmt: skip
    unchanged, finial = model.elements
    assert [list(p) for p in unchanged.profile] == FINIAL["profile"]
    assert [list(p) for p in finial.profile] == [[0, 0], [500, 0], [500, 600], [150, 600],
                                                 [150, 1200], [0, 1200]]  # fmt: skip
    assert list(finial.axis) == [2000, 3000] and finial.height_mm == 1200
    assert [list(p) for p in finial.outline] == [[1500, 2500], [2500, 2500], [2500, 3500],
                                                 [1500, 3500]]  # fmt: skip


def test_a_parametric_revolution_refuses_plan_planes_and_height_from(tmp_path):
    from tetragon.library import parametrized_form

    library = FamilyLibrary(Workspace(tmp_path))
    stored = library.capture(FINIAL, "finial", "Finial").parameters
    with pytest.raises(ValueError, match="run across r or z"):
        parametrized_form(stored, FINIAL_SIZES, {**FINIAL_PLANES, "left": {"axis": "x"}})
    with pytest.raises(ValueError, match="profile's top"):
        parametrized_form(stored, FINIAL_SIZES, FINIAL_PLANES, height_from="height_mm")
    counter = library.capture(COUNTER, "counter", "Counter").parameters
    with pytest.raises(ValueError, match="run across x or y"):
        parametrized_form(counter, SIZES, {**PLANES, "top": {"axis": "z", "offset_mm": 1100}})
    parameters, _ = parametrized_form(stored, FINIAL_SIZES, FINIAL_PLANES)
    form = {**parameters, "id": "f", "storey": "g", "kind": "form"}
    for broken, message in (
        ({"height_from": "height_mm"}, "profile's top"),
        ({"planes": {**FINIAL_PLANES, "left": {"axis": "x"}}}, "run across r or z"),
        (
            {
                "dimensions": {**FINIAL_SIZES, "radius_mm": 0.1},
                "planes": {**FINIAL_PLANES, "rim": {"axis": "r", "of": "radius_mm", "factor": -1}},
            },
            "radius 0 or more",
        ),
    ):
        with pytest.raises(ValueError, match=message):
            Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [{**form, **broken}]})  # fmt: skip


def dimension(id, label, a, b):
    return {"id": id, "kind": "dimension", "text": label, "points": [a, b]}


def test_labelled_dimensions_in_a_sketch_make_its_family_parametric(tmp_path):
    """Revit's Family Editor: the kiosk sketched with a width dimension EQ about its insertion
    point and a depth dimension from it to the back, each labelled with a parameter. The family
    saved from them is parametric: a wider, deeper kiosk moves its sides and back, its front
    stays; its height is a parameter too."""
    from tetragon.library import Family
    from tetragon.studio import form_family_payload, labelled_planes

    dims = [dimension("w", "width_mm", [5000, 5000, 0], [8000, 5000, 0]),
            dimension("d", "depth_mm", [6500, 6000, 0], [6500, 7000, 0])]  # fmt: skip
    drawing = {**PLAN, "annotations": [*KIOSK, *dims]}
    assert labelled_planes(drawing, ["w", "d"], (6500, 6000)) == (
        {"width_mm": 3000, "depth_mm": 1000},
        {"width_mm_left": {"axis": "x", "of": "width_mm", "factor": -0.5},
         "width_mm_right": {"axis": "x", "of": "width_mm", "factor": 0.5},
         "depth_mm_back": {"axis": "y", "of": "depth_mm", "factor": 1.0, "offset_mm": 0.0}})  # fmt: skip
    payload = form_family_payload("kiosk", "Kiosk", drawing, ["a", "b"], (6500, 6000), 2600,
                                  dimension_ids=["w", "d"], height_from="height_mm")  # fmt: skip
    parameters = payload["parameters"]
    assert parameters["dimensions"] == {"width_mm": 3000, "depth_mm": 1000, "height_mm": 2600}
    assert sorted(map(str, parameters["sketch"])) == sorted(map(str, [
        ["width_mm_left", -1000.0], ["width_mm_right", -1000.0],
        ["width_mm_right", "depth_mm_back"], ["width_mm_left", "depth_mm_back"]]))  # fmt: skip
    library = FamilyLibrary(Workspace(tmp_path))
    library.save(Family.model_validate(payload))
    (placed,) = library.place(project(), "kiosk", [
        {"id": "k", "storey": "g", "at": [0, 0],
         "dimensions": {"width_mm": 4000, "depth_mm": 1500, "height_mm": 3000}}])  # fmt: skip
    kiosk = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                    "elements": [placed]}).elements[0]  # fmt: skip
    assert sorted(map(tuple, kiosk.outline)) == [(-2000, -1000), (-2000, 1500), (2000, -1000),
                                                 (2000, 1500)]  # fmt: skip
    assert kiosk.height_mm == 3000


def test_labelled_dimensions_in_a_section_drive_a_revolutions_radius_and_height():
    from tetragon.studio import form_family_payload

    section = {"id": "aa", "title": "A-A", "kind": "section", "axis": "y", "position_mm": 2000,
               "direction": -1, "scale": 20, "detail": "architectural"}  # fmt: skip
    corners = [(3000, 0), (4000, 0), (4000, 500), (3000, 900)]
    lines = [{"id": f"l{i}", "kind": "detail_line",
              "points": [[corners[i][0], 2000, corners[i][1]],
                         [corners[(i + 1) % 4][0], 2000, corners[(i + 1) % 4][1]]]}
             for i in range(4)]  # fmt: skip
    dims = [dimension("r", "radius_mm", [3000, 2000, 0], [4000, 2000, 0]),
            dimension("h", "height_mm", [3000, 2000, 0], [3000, 2000, 900])]  # fmt: skip
    drawing = {**section, "annotations": [*lines, *dims]}
    payload = form_family_payload("finial", "Finial", drawing, [f"l{i}" for i in range(4)],
                                  (3000, 0), shape="revolution", dimension_ids=["r", "h"])  # fmt: skip
    parameters = payload["parameters"]
    assert parameters["dimensions"] == {"radius_mm": 1000, "height_mm": 900}
    assert ["radius_mm_outer", 500] in parameters["sketch"]  # the shoulder: its height fixed
    taller = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS, "elements": [
        {**parameters, "id": "f", "storey": "g", "kind": "form",
         "dimensions": {"radius_mm": 600, "height_mm": 1500}}]}).elements[0]  # fmt: skip
    assert sorted(map(tuple, taller.profile)) == [(0, 0), (0, 1500), (600, 0), (600, 500)]
    assert taller.height_mm == 1500


def test_a_sketchs_labelled_dimensions_are_refused_with_their_reason():
    from tetragon.studio import form_family_payload, labelled_planes

    def planes(*dims):
        return labelled_planes({**PLAN, "annotations": [*KIOSK, *dims]},
                               [d["id"] for d in dims], (6500, 6000))  # fmt: skip

    with pytest.raises(ValueError, match="label it with a parameter"):
        planes(dimension("w", "3000", [5000, 5000, 0], [8000, 5000, 0]))
    with pytest.raises(ValueError, match="neither across nor up"):
        planes(dimension("w", "width_mm", [5000, 5000, 0], [8000, 7000, 0]))
    with pytest.raises(ValueError, match="by one dimension and"):
        planes(dimension("w", "width_mm", [5000, 5000, 0], [8000, 5000, 0]),
               dimension("v", "width_mm", [5000, 7000, 0], [7000, 7000, 0]))  # fmt: skip
    with pytest.raises(ValueError, match="no dimension"):
        labelled_planes({**PLAN, "annotations": KIOSK}, ["a"], (0, 0))
    # A dimension whose plane holds no corner of the sketch.
    with pytest.raises(ValueError, match="lies on no corner"):
        form_family_payload("k", "K", {**PLAN, "annotations": [
            *KIOSK, dimension("w", "width_mm", [6000, 5000, 0], [7000, 5000, 0])]},
            ["a", "b"], (6500, 6000), 2600, dimension_ids=["w"])  # fmt: skip
    with pytest.raises(ValueError, match="new name"):
        form_family_payload("k", "K", {**PLAN, "annotations": [
            *KIOSK, dimension("w", "width_mm", [5000, 5000, 0], [8000, 5000, 0])]},
            ["a", "b"], (6500, 6000), 2600, dimension_ids=["w"], height_from="width_mm")  # fmt: skip


async def test_the_mcp_tool_saves_a_parametric_family_from_labelled_dimensions(tmp_path):
    import json

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.config import Settings
    from tetragon.server import create_server
    from tetragon.service import Tetragon

    dims = [dimension("w", "width_mm", [5000, 5000, 0], [8000, 5000, 0])]
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(
        {"id": "p", "name": "P", "storeys": STOREYS,
         "drawings": [{**PLAN, "annotations": [*KIOSK, *dims]}]}))  # fmt: skip
    server = create_server(service)
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        saved = await client.call_tool("form_family_from_view", {
            "project_id": "p", "view_id": "plan", "line_ids": ["a", "b"],
            "insertion_point": [6500, 6000], "family_id": "kiosk", "name": "Kiosk",
            "height_mm": 2600, "dimension_ids": ["w"], "height_from": "height_mm"})  # fmt: skip
    assert not saved.isError, saved.content
    parameters = json.loads(saved.content[0].text)["parameters"]
    assert parameters["dimensions"] == {"width_mm": 3000, "height_mm": 2600}
    assert parameters["height_from"] == "height_mm"
    assert {x for x, _ in parameters["sketch"]} == {"width_mm_left", "width_mm_right"}
