"""Revit's railings: a top rail on balusters along a sketched path, which may rise (a stair's),
scheduled by length and moved, turned and mirrored as Revit does."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing, properties, railings, ribbon, schedules, view_tools
from tetragon.element_fields import INSTANCE_FIELDS
from tetragon.library import KINDS
from tetragon.live import CATEGORIES, SINGULAR
from tetragon.models import Project


def project(*elements):
    return Project.model_validate(
        {"id": "r", "name": "Railings",
         "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
                     {"id": "f", "name": "1st floor", "elevation_mm": 3000, "height_mm": 2800}],
         "elements": list(elements)}
    ).model_dump(mode="json")  # fmt: skip


def railing(**values):
    return {"kind": "railing", "id": "r1", "storey": "g",
            "path": [[0, 0, 0], [1000, 0, 0], [1000, 500, 0]], **values}  # fmt: skip


def test_a_railing_is_a_top_rail_on_balusters_along_its_path():
    (spec,) = project(railing())["elements"]
    assert (spec["height_mm"], spec["top_rail"], spec["top_rail_mm"]) == (1000, "round", 40)
    assert (spec["baluster_mm"], spec["baluster_spacing_mm"]) == (20, 100)
    assert spec["material"] == "Steel railing"
    # The top rail's centre line: the path raised to the rail's middle, its top at 1000.
    assert railings.top_rail(spec) == [(0, 0, 980), (1000, 0, 980), (1000, 500, 980)]
    posts = railings.balusters(spec)
    # Ten spaces along the 1000 mm run and five along the 500 mm one, the corner's shared.
    assert len(posts) == 11 + 5
    xs = [round(p[0]) for p in posts[:11]]
    assert xs == list(range(0, 1001, 100))
    assert all(p[3] == 980 and p[2] == 0 for p in posts)
    assert {round(p[4]) for p in posts[:11]} == {0} and {round(p[4]) for p in posts[11:]} == {90}
    # No two further apart than the spacing.
    gaps = [math.dist(a[:2], b[:2]) for a, b in zip(posts, posts[1:], strict=False)]
    assert max(gaps) <= 100 + 1e-9
    assert railings.length(spec) == 1500
    # A baluster's square turns with its run.
    square = railings.baluster_outline(spec, posts[-1])
    assert math.dist(square[0], square[1]) == pytest.approx(20)
    assert CATEGORIES["railing"] == "Railings" and SINGULAR["railing"] == "Railing"
    assert INSTANCE_FIELDS["railing"] >= {"path"} and KINDS["railing"].__name__ == "Railing"
    assert not INSTANCE_FIELDS["railing"] & {"height_mm", "top_rail", "baluster_spacing_mm"}


def test_a_railing_up_a_stair_rises_with_its_path_and_its_balusters_stand_plumb():
    spec = project(railing(path=[[0, 0, 0], [2800, 0, 1750]]))["elements"][0]
    posts = railings.balusters(spec)
    assert len(posts) == 29
    middle = posts[14]
    assert middle[:3] == pytest.approx((1400, 0, 875)) and middle[3] == 980
    assert railings.length(spec) == pytest.approx(math.hypot(2800, 1750))
    assert railings.top_rail(spec)[-1] == (2800, 0, 1750 + 980)


def test_a_closed_railing_has_no_baluster_twice_and_rails_come_round_or_square():
    loop = [[0, 0, 0], [1000, 0, 0], [1000, 1000, 0], [0, 1000, 0], [0, 0, 0]]
    spec = project(railing(path=loop, top_rail="rectangular", top_rail_mm=50))["elements"][0]
    posts = railings.balusters(spec)
    assert len(posts) == 40 and len({(round(p[0]), round(p[1])) for p in posts}) == 40
    assert railings.rail_profile(spec) == [(-25, -25), (25, -25), (25, 25), (-25, 25)]
    round_ = railings.rail_profile(dict(spec, top_rail="round"))
    assert len(round_) == 24 and all(math.hypot(*p) == pytest.approx(25) for p in round_)


def test_a_railing_refuses_a_path_that_doubles_back_on_itself_and_crowded_balusters():
    with pytest.raises(ValidationError, match="at least 10 mm in plan"):
        project(railing(path=[[0, 0, 0], [0, 5, 500]]))
    with pytest.raises(ValidationError, match="balusters stand at least 10 mm apart"):
        project(railing(baluster_mm=60, baluster_spacing_mm=65))
    with pytest.raises(ValidationError, match="less than half its height"):
        project(railing(height_mm=300, top_rail_mm=150))


def test_the_railing_tool_sketches_a_path_of_a_type():
    names = [name for name, _, _ in placing.built_in_types("railing")]
    assert names == ["Railing - 1000 mm", "Railing - 1100 mm", "Railing - 900 mm"]
    template = placing.built_in_record("railing", "builtin:Railing - 1100 mm")
    record = placing.railing([], "g", [(0, 0), (2000.0004, 0)], template)
    assert record == {
        "kind": "railing", "id": "railing_1", "storey": "g", "height_mm": 1100.0,
        "top_rail": "rectangular", "top_rail_mm": 50.0, "baluster_mm": 20.0,
        "baluster_spacing_mm": 100.0, "material": "Steel railing",
        "path": [[0.0, 0.0, 0.0], [2000.0, 0.0, 0.0]],
    }  # fmt: skip
    project(record)  # a valid record
    assert placing.railing([record], "g", [(0, 0), (0, 900)])["height_mm"] == 1000
    with pytest.raises(ValueError, match="two points"):
        placing.railing([], "g", [(0, 0)])
    assert placing.plan_outlines([record], ["railing_1"]) == [[(0, 0), (2000, 0)]]


def test_railings_move_turn_mirror_copy_and_paste_as_revit_does():
    record = placing.railing([], "g", [(1000, 0), (2000, 0)])
    record["path"][1][2] = 500.0  # rising: its heights go with it
    assert placing.moved(record, 500, 200)["path"] == [[1500, 200, 0], [2500, 200, 500]]
    (turned,) = placing.rotated_all([record], ["railing_1"], (0, 0), 90)
    assert [[round(v, 6) for v in p] for p in turned["path"]] == [[0, 1000, 0], [0, 2000, 500]]
    (mirrored,) = placing.mirrored_all([record], ["railing_1"], (0, 0), (0, 1), copy=False)
    assert mirrored["path"] == [[-2000, 0, 500], [-1000, 0, 0]]
    data = project(record)
    (copy,) = placing.copied(data["elements"], ["railing_1"], 0, 500)
    assert copy["id"] == "railing_2" and copy["path"][0] == [1000, 500, 0]
    pasted, _ = placing.pasted_to_levels(data, ["railing_1"], ["f"])
    assert [r["storey"] for r in pasted] == ["f"]


def test_railings_are_scheduled_by_length_and_named_as_revit_names_them():
    data = project(
        railing(name="R1"),
        {"kind": "railing", "id": "r2", "storey": "f", "name": "R2", "height_mm": 1100,
         "path": [[0, 0, 0], [3000, 0, 0]]},
    )  # fmt: skip
    assert ("railing", "Railing Schedule") in schedules.available(data)
    table = schedules.table(data, "railing")
    assert [c["label"] for c in table["columns"]] == [
        "Mark", "Type", "Level", "Length", "Railing Height"
    ]  # fmt: skip
    assert [r["cells"] for r in table["rows"]] == [
        ["R1", "Railing - 1000 mm", "Ground", "1500", "1000"],
        ["R2", "Railing - 1100 mm", "1st floor", "3000", "1100"],
    ]
    # Its height is its type's: typed into the schedule, every railing of the type takes it.
    saved = schedules.edited(data, "railing", ["r1"], "height_mm", "1050")
    assert saved["elements"][0]["height_mm"] == 1050
    from tetragon.library import family_schema

    groups = properties.palette(
        data["elements"][:1], {"railing": family_schema("railing")}, data["storeys"]
    )
    assert "Path" in {r["label"] for _, group in groups for r in group}
    # Edit Type: its height, top rail and balusters, as Revit's railing type has them.
    rows = properties.type_rows(data["elements"][0], family_schema("railing"))
    labels = {r["label"]: r for group, found in rows for r in found if group == "Construction"}
    assert {"Railing Height", "Top Rail Type", "Top Rail Size", "Baluster Size",
            "Baluster Spacing"} <= set(labels)  # fmt: skip
    circulation = dict(dict(ribbon.RIBBON)["Architecture"])["Circulation"]
    assert ("Tetragon_Railing", "Railing", "ribbon-railing") in circulation
    assert "Tetragon_Railing" in {command for command, *_ in view_tools.SHORTCUTS}


STAIR = {
    "kind": "stair", "id": "st", "storey": "g", "width_mm": 1000, "going_mm": 280,
    "riser_mm": 175, "runs": [
        {"origin": [0, 0], "risers": 8},
        {"origin": [2000, 2240], "rotation_deg": 180, "risers": 8, "base_mm": 1400},
    ],
    "landings": [{"outline": [[0, 2240], [2000, 2240], [2000, 3240], [0, 3240]],
                  "top_mm": 1400}],
}  # fmt: skip


def test_place_on_stair_runs_a_railing_up_each_side_on_its_stringers_and_round_landings():
    """Revit's Railing › Place on Stair: each side gets a railing along the runs' stringer
    centre lines and tops (40 mm over the nosings), up each run's slope from the first riser
    to the last and level to its end; across a landing it goes on round it, so each side is
    one railing. Their balusters clear the stringer's slope."""
    from tetragon.stair_details import stair_parts

    data = project(STAIR)
    stair = data["elements"][0]
    left, back_right = railings.stair_paths(stair)
    assert left[:3] == [(-20, 0, 215), (-20, 1960, 1440), (-20, 2240, 1440)]
    # Round the U's half landing on its outside, 20 mm out from its edge (the stringers'
    # line), its balusters on the landing's top; up onto the second run over the going
    # before its first riser, then up that run's outer side.
    assert left[3:7] == [(-20, 3260, 1401), (2020, 3260, 1401), (2020, 2520, 1401),
                         (2020, 2240, 1615)]  # fmt: skip
    assert left[-1] == (2020, 0, 2840)
    # The first run's inner side, under the second, gets none: the second's guards the well.
    assert back_right[0] == (980, 2240, 1615) and len(back_right) == 3
    # A straight stair gets both sides.
    straight = dict(stair, runs=stair["runs"][:1], landings=[])
    assert [p[0][0] for p in railings.stair_paths(straight)] == [-20, 1020]
    # On the stringer's top: its profile's sloped edge, 40 mm over the nosings.
    stringer = next(p for p in stair_parts(stair) if p["id"] == "st_run_1_stringer_left")
    assert [175 + 40, 8 * 175 + 40] == [stringer["profile"][6][1], stringer["profile"][5][1]]
    records = placing.stair_railings(data["elements"], stair)
    assert [r["id"] for r in records] == ["railing_1", "railing_2"]
    clear = 20 / 2 * 175 / 280 + 1
    assert records[0]["path"][0] == [-20, 0, pytest.approx(215 + clear)]
    project(STAIR, *records)  # valid
    tall = placing.built_in_record("railing", "builtin:Railing - 1100 mm")
    assert {r["height_mm"] for r in placing.stair_railings([], stair, tall)} == {1100}
    with pytest.raises(ValueError, match="takes a stair"):
        placing.stair_railings([], {"kind": "wall"})
    assert ribbon.MENUS["Tetragon_Railing"] == ("Tetragon_Railing", "Tetragon_RailingOnStair")


def test_an_l_stairs_railings_turn_round_its_landing_and_a_straight_one_runs_on():
    """An L-stair turning right: the outer (left) railing goes round the landing's outer
    corner; on the inner side each run keeps its own railing, the two meeting at the inner
    corner as at a newel (the first run's isn't under the second, only meets it there). A
    straight stair with a landing gets each side straight on along the landing's edge. A
    winder turn keeps a railing per run's side."""
    landing = {"outline": [[0, 2240], [1000, 2240], [1000, 3240], [0, 3240]], "top_mm": 1400}
    stair = {"kind": "stair", "id": "s", "storey": "g", "width_mm": 1000, "going_mm": 280,
             "riser_mm": 175, "landings": [landing],
             "runs": [{"origin": [0, 0], "risers": 8},
                      {"origin": [1000, 3240], "rotation_deg": -90, "risers": 8,
                       "base_mm": 1400}]}  # fmt: skip
    outer, inner_low, inner_high = railings.stair_paths(stair)
    assert outer[3:6] == [(-20, 3260, 1401), (720, 3260, 1401), (1000, 3260, 1615)]
    # The first run's inner railing ends at its last riser, short of the second run's
    # stringer, which starts there.
    assert inner_low[-1] == (1020, 1960, 1440) and inner_high[0] == (1000, 2220, 1615)
    assert outer[-1] == (3240, 3260, 2840) and inner_high[-1] == (3240, 2220, 2840)
    straight = dict(stair, runs=[{"origin": [0, 0], "risers": 8},
                                 {"origin": [0, 3240], "risers": 8, "base_mm": 1400}])  # fmt: skip
    left, right = railings.stair_paths(straight)
    assert [p[0] for p in left] == [-20] * 7 and [p[0] for p in right] == [1020] * 7
    assert left[3:5] == [(-20, 2960, 1401), (-20, 3240, 1615)]
    for path in (outer, inner_low, inner_high, left, right):  # 10 mm apart in plan
        assert all(math.dist(a[:2], b[:2]) >= 10 for a, b in zip(path, path[1:], strict=False))
    project(dict(stair), *placing.stair_railings([], stair))  # valid
    winders = dict(stair, landings=[dict(landing, winders=3)])
    assert len(railings.stair_paths(winders)) >= 3
