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
