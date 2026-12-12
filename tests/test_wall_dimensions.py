"""Revit's Aligned Dimension picking Entire Walls (placing.wall_dimension_string): associative
strings along a plan's walls, through their ends' faces, the walls meeting them and their
openings."""

import pytest

from tetragon import placing
from tetragon.dimension_refs import resolve
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000},
           {"id": "u", "name": "U", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip
PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "detail": "architectural"}  # fmt: skip


def wall(id, a, b, **more):
    return {"id": id, "kind": "wall", "storey": "g", "start": a, "end": b, "height_mm": 3000,
            "thickness_mm": 300, **more}  # fmt: skip


# A 8000 x 5000 box of exterior walls drawn anticlockwise (exteriors out), a 100 partition
# across it at x 4000 and a window 1000 to 2200 along the south wall.
ELEMENTS = [
    wall("s", [0, 0], [8000, 0]), wall("e", [8000, 0], [8000, 5000]),
    wall("n", [8000, 5000], [0, 5000]), wall("w", [0, 5000], [0, 0]),
    wall("p", [4000, 0], [4000, 5000], thickness_mm=100, role="interior"),
    {"id": "win", "kind": "window", "storey": "g", "host": "s", "offset_mm": 1000,
     "width_mm": 1200, "height_mm": 1300, "sill_mm": 900},
]  # fmt: skip
PROJECT = Project.model_validate({"id": "p", "name": "Dims", "storeys": STOREYS,
                                  "elements": ELEMENTS, "drawings": [PLAN]}).model_dump(mode="json")  # fmt: skip
ELEMENTS = PROJECT["elements"]
PLAN = PROJECT["drawings"][0]


def by(id):
    return next(e for e in ELEMENTS if e["id"] == id)


def refs(annotation):
    return [f"{r['element_id']}:{r['anchor']}" for r in annotation["references"]]


def test_a_facade_wall_runs_corner_face_to_corner_face_through_its_openings_and_walls():
    south = placing.wall_dimension_string(ELEMENTS, PLAN, by("s"))
    assert refs(south) == ["w:exterior_face", "win:left", "win:right", "p:centre",
                           "e:exterior_face"]  # fmt: skip
    assert south["element_id"] == "s"  # its wall, whose plan chain it replaces
    # 1000 out past its exterior face (Tetragon's exterior: right of start to end, here -y).
    assert [p[:2] for p in south["points"]] == [[-150, -1150], [1000, -1150], [2200, -1150],
                                                [4000, -1150], [8150, -1150]]  # fmt: skip
    # Centres only, no walls between; inside, 600 past its interior face.
    inside = placing.wall_dimension_string(ELEMENTS, PLAN, by("s"), "centers", False, -600)
    assert refs(inside) == ["w:exterior_face", "win:centre", "e:exterior_face"]
    assert {p[1] for p in inside["points"]} == {750}
    bare = placing.wall_dimension_string(ELEMENTS, PLAN, by("s"), None, False)
    assert refs(bare) == ["w:exterior_face", "e:exterior_face"]


def test_a_wall_stopping_against_others_runs_between_their_near_faces():
    partition = placing.wall_dimension_string(ELEMENTS, PLAN, by("p"))
    assert refs(partition) == ["s:interior_face", "n:interior_face"]
    assert [p[1] for p in partition["points"]] == [150, 4850]
    # A free-standing wall: its own ends.
    lone = wall("x", [20000, 0], [23000, 0])
    assert refs(placing.wall_dimension_string([*ELEMENTS, lone], PLAN, lone)) == [
        "x:start", "x:end"]  # fmt: skip


def test_the_strings_follow_their_walls_and_openings():
    south = placing.wall_dimension_string(ELEMENTS, PLAN, by("s"))
    moved = {e["id"]: e for e in ELEMENTS}
    moved["e"] = {**moved["e"], "start": [9000, 0], "end": [9000, 5000]}
    moved["s"] = {**moved["s"], "end": [9000, 0]}
    moved["win"] = {**moved["win"], "offset_mm": 1500}
    followed, missing = resolve(south, moved)
    assert not missing
    assert [p[0] for p in followed["points"]] == [-150, 1500, 2700, 4000, 9150]


def test_a_plans_exterior_walls_are_dimensioned_and_the_rest_refused():
    drawing, added = placing.walls_dimensioned(PROJECT, PLAN)
    assert added == ["dimension_1", "dimension_2", "dimension_3", "dimension_4"]  # not "p"
    Project.model_validate({**PROJECT, "drawings": [drawing]})
    _, chosen = placing.walls_dimensioned(PROJECT, PLAN, ["p"])
    assert chosen == ["dimension_1"]
    for drawing, ids, message in (
        ({**PLAN, "detail": "outline"}, None, "outline sheet"),
        ({**PLAN, "kind": "section", "axis": "y"}, None, "isn't a floor plan"),
        ({**PLAN, "position_mm": -500}, None, "below every level"),
        (PLAN, ["win"], "No walls"),
    ):
        with pytest.raises(ValueError, match=message):
            placing.walls_dimensioned(PROJECT, drawing, ids)
    arc = wall("c", [0, 0], [4000, 0], arc_mm=800)
    with pytest.raises(ValueError, match="straight wall"):
        placing.wall_dimension_string([arc], PLAN, arc)
    with pytest.raises(ValueError, match="widths, their centers"):
        placing.wall_dimension_string(ELEMENTS, PLAN, by("s"), "edges")


def test_the_service_dimensions_a_plans_exterior_walls(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    result = service.add_wall_dimensions("p", 0, "plan", offset_mm=1500)
    assert result["annotation_ids"] == ["dimension_1", "dimension_2", "dimension_3",
                                        "dimension_4"]  # fmt: skip
    plan = service.workspace.load("p").drawings[0]
    assert [a.kind for a in plan.annotations] == ["dimension"] * 4
    assert plan.annotations[0].points[0][1] == -1650
    with pytest.raises(ValueError, match="no view"):
        service.add_wall_dimensions("p", 1, "nope")
