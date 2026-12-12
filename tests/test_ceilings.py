"""Revit's ceilings: a board over a room's outline at a height above its level, placed in a
room, taken off and moved, turned and mirrored as Revit does."""

import pytest
from pydantic import ValidationError

from tetragon import placing, properties, ribbon, schedules, view_tools
from tetragon.element_fields import INSTANCE_FIELDS
from tetragon.library import KINDS
from tetragon.live import CATEGORIES, SINGULAR
from tetragon.models import Project

ROOM = [[0, 0], [4000, 0], [4000, 3000], [0, 3000]]


def project(*elements):
    return Project.model_validate(
        {"id": "c", "name": "Ceilings",
         "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
                     {"id": "f", "name": "1st floor", "elevation_mm": 3000, "height_mm": 2800}],
         "elements": list(elements)}
    ).model_dump(mode="json")  # fmt: skip


def test_a_ceiling_is_a_board_over_its_outline_at_its_height():
    (spec,) = project({"kind": "ceiling", "id": "c1", "storey": "g", "outline": ROOM})["elements"]
    assert (spec["height_mm"], spec["thickness_mm"]) == (2600, 25)
    assert spec["material"] == "Plasterboard ceiling" and spec["openings"] == []
    with pytest.raises(ValidationError):
        project({"kind": "ceiling", "id": "c1", "storey": "g", "outline": [[0, 0], [1, 0]]})
    assert CATEGORIES["ceiling"] == "Ceilings" and SINGULAR["ceiling"] == "Ceiling"
    # Its boundary and height its own; its thickness and material its type's.
    assert INSTANCE_FIELDS["ceiling"] >= {"outline", "openings", "height_mm"}
    assert not INSTANCE_FIELDS["ceiling"] & {"thickness_mm", "material"}
    assert KINDS["ceiling"].__name__ == "Ceiling"
    assert properties.type_name(spec) == "Plasterboard ceiling - 25 mm"


def test_the_ceiling_tool_places_a_type_over_a_room_at_the_options_bar_height():
    names = [name for name, _, _ in placing.built_in_types("ceiling")]
    assert names == ["Plasterboard ceiling - 25 mm", "Acoustic tile ceiling - 20 mm"]
    tiles = placing.built_in_record("ceiling", "builtin:Acoustic tile ceiling - 20 mm")
    record = placing.ceiling([], "g", ROOM, tiles, 2400)
    assert record == {
        "kind": "ceiling", "id": "ceiling_1", "storey": "g", "height_mm": 2400.0,
        "thickness_mm": 20.0, "material": "Acoustic tile ceiling",
        "outline": [[0.0, 0.0], [4000.0, 0.0], [4000.0, 3000.0], [0.0, 3000.0]],
    }  # fmt: skip
    project(record)
    assert placing.ceiling([record], "g", ROOM)["height_mm"] == 2600
    with pytest.raises(ValueError, match="three boundary points"):
        placing.ceiling([], "g", ROOM[:2])
    # A room with a ceiling: found by its outline, as the tool refuses a second.
    assert placing.room_in([record], "g", ROOM) == record
    assert placing.room_in([record], "f", ROOM) is None
    build = dict(dict(ribbon.RIBBON)["Architecture"])["Build"]
    assert ("Tetragon_Ceiling", "Ceiling", "ribbon-ceiling") in build
    assert "Tetragon_Ceiling" in {command for command, *_ in view_tools.SHORTCUTS}


def test_ceilings_move_turn_mirror_and_paste_as_revit_does():
    record = placing.ceiling([], "g", ROOM)
    assert placing.moved(record, 500, 200)["outline"][0] == [500, 200]
    (turned,) = placing.rotated_all([record], ["ceiling_1"], (0, 0), 90)
    assert [round(v, 6) for v in turned["outline"][1]] == [0, 4000]
    (mirrored,) = placing.mirrored_all([record], ["ceiling_1"], (0, 0), (0, 1), copy=False)
    assert sorted(x for x, _ in mirrored["outline"]) == [-4000, -4000, 0, 0]
    data = project(record)
    project(*placing.mirrored_all(data["elements"], ["ceiling_1"], (0, 0), (0, 1), copy=False))
    pasted, _ = placing.pasted_to_levels(data, ["ceiling_1"], ["f"])
    assert [(c["storey"], c["height_mm"]) for c in pasted] == [("f", 2600)]


def test_ceilings_are_taken_off_by_area_and_named_in_properties():
    data = project(
        {"kind": "ceiling", "id": "c1", "storey": "g", "name": "C1", "outline": ROOM,
         "openings": [[[1000, 1000], [1500, 1000], [1500, 1500], [1000, 1500]]]},
    )  # fmt: skip
    takeoff = schedules.material_table(data, itemize=True)
    rows = {r["values"][0]: r["values"] for r in takeoff["rows"]}
    area = 12 - 0.25
    row = rows["Plasterboard ceiling"]
    assert row[1:] == ["Ceilings", "C1", pytest.approx(area), pytest.approx(area * 0.025)]
    from tetragon.library import family_schema

    groups = properties.palette(
        data["elements"], {"ceiling": family_schema("ceiling")}, data["storeys"]
    )
    labels = {r["label"] for _, group in groups for r in group}
    assert {"Boundary", "Height Offset From Level"} <= labels


def test_a_reflected_ceiling_plan_is_its_levels_plan_cut_2300_up_listed_apart():
    """Revit's View › Reflected Ceiling Plan: a plan of the level in the ceiling mode, cut
    2300 above it, named after the level among the ceiling plans; the project browser lists it
    under Ceiling Plans, not Floor Plans; its working view keeps what stands above its cut up
    to the level above and draws no floor symbols."""
    from tetragon.live import browser_tree
    from tetragon.view_tools import view_spec

    data = project({"kind": "ceiling", "id": "c1", "storey": "g", "outline": ROOM})
    floor = placing.floor_plan(data, "g")
    data["drawings"] = [floor]
    rcp = placing.floor_plan(data, "g", mode="ceiling")
    assert rcp == {
        "id": "ceiling_plan_1", "title": "Ground", "kind": "plan", "axis": "z",
        "position_mm": 2300.0, "scale": 100, "detail": "architectural", "plan_mode": "ceiling",
    }  # fmt: skip
    assert placing.floor_plan(data, "f", mode="ceiling")["position_mm"] == 3000 + 2300
    assert placing.planned_levels(data) == {"g"}
    assert placing.planned_levels(data, "ceiling") == set()
    data = Project.model_validate({**data, "drawings": [floor, rcp]}).model_dump(mode="json")
    assert placing.planned_levels(data, "ceiling") == {"g"}
    assert placing.floor_plan(data, "g", mode="ceiling")["title"] == "Ground(1)"
    with pytest.raises(ValidationError, match="reflected ceiling plan requires"):
        Project.model_validate({**data, "drawings": [dict(rcp, kind="section", axis="x")]})
    spec = view_spec(rcp, data)
    assert spec["title"] == "Ceiling Plan: Ground" and spec["ceiling"] and spec["level"] == "g"
    assert spec["clips"] == [((0, 0, -1), -2999), ((0, 0, 1), 2300)]
    tree = browser_tree(data)
    views = next(n for n in tree if n["key"] == "views")["children"]
    groups = {g["label"]: [c["label"] for c in g["children"]] for g in views}
    assert groups["Floor Plans"] == ["Ground"] and groups["Ceiling Plans"] == ["Ground"]
    create = dict(dict(ribbon.RIBBON)["View"])["Create"]
    assert ("Tetragon_CeilingPlan", "Ceiling\nPlan", "ribbon-ceiling-plan") in create


def test_edit_boundary_takes_a_ceilings_outline_as_a_floors():
    ceiling = placing.ceiling([], "g", [(0, 0), (4000, 0), (4000, 3000), (0, 3000)])
    points, edges = placing.boundary(ceiling)
    assert points == [(0.0, 0.0), (4000.0, 0.0), (4000.0, 3000.0), (0.0, 3000.0)]
    points, edges = placing.vertex_inserted(points, edges, 1, (4000, 1500))
    points[2] = (3500.0, 1500.0)
    edited = placing.boundary_edited(ceiling, points, edges)
    assert edited["outline"][2] == [3500.0, 1500.0] and edited["kind"] == "ceiling"
    with pytest.raises(ValueError, match="a floor, a ceiling or a roof"):
        placing.boundary({"kind": "wall"})
