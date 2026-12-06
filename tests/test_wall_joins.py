"""Wall joins as Revit's Wall Joins sets them: the project file, its checks and the edits."""

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Project
from tetragon.wall_joins import corner, yields


def wall(id, start, end, **extra):
    return {"id": id, "kind": "wall", "storey": "g", "start": start, "end": end,
            "height_mm": 3000, "thickness_mm": 300, **extra}  # fmt: skip


def project(*walls):
    return Project.model_validate(
        {
            "id": "joins",
            "name": "Joins",
            "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            "elements": list(walls),
        }
    )


def test_auto_joins_stay_out_of_the_file_and_explicit_ones_round_trip():
    saved = project(
        wall("a", [0, 0], [6000, 0], end_join="butt"), wall("b", [6000, 0], [6000, 4000])
    ).model_dump(mode="json")
    a, b = saved["elements"]
    assert a["end_join"] == "butt" and "start_join" not in a
    assert "start_join" not in b and "end_join" not in b
    assert project(*saved["elements"]).model_dump(mode="json") == saved


@pytest.mark.parametrize(
    ("a", "b", "message"),
    [
        ("butt", "butt", "both butt at their corner"),
        ("miter", "butt", "different joins: miter and butt"),
        ("none", "miter", "different joins: none and miter"),
    ],
)
def test_ends_that_disagree_at_a_corner_are_refused(a, b, message):
    with pytest.raises(ValidationError, match=message):
        project(wall("a", [0, 0], [6000, 0], end_join=a), wall("b", [6000, 0], [6000, 4000],
                start_join=b))  # fmt: skip


def test_only_a_corner_of_two_walls_end_to_end_is_mitred():
    tee = (wall("a", [0, 0], [6000, 0]), wall("b", [3000, 0], [3000, 4000], start_join="miter"))
    with pytest.raises(ValidationError, match="b: its start .* cannot be mitred"):
        project(*tee)
    straight = (wall("a", [0, 0], [3000, 0], end_join="miter"), wall("b", [3000, 0], [6000, 0]))
    with pytest.raises(ValidationError, match="cannot be mitred"):
        project(*straight)
    # Butt and Disallow Join make sense at a T; a join at a free end waits for a wall there.
    project(tee[0], {**tee[1], "start_join": "butt"})
    project(wall("a", [0, 0], [6000, 0], start_join="miter", end_join="none"))


def test_walls_that_do_not_share_a_height_do_not_meet():
    upper = wall("b", [6000, 0], [6000, 4000], start_join="butt", base_mm=3000)
    project(wall("a", [0, 0], [6000, 0], end_join="butt"), upper)


def test_a_corner_is_mitred_between_one_role_and_butted_between_two():
    assert corner("auto", "auto", same_role=True) == "miter"
    assert corner("auto", "auto", same_role=False) == "butt"
    assert corner("miter", "auto", same_role=False) == "miter"
    assert corner("butt", "auto", same_role=True) == "butt"
    assert corner("none", "auto", same_role=True) == "none"


def test_the_wall_that_butts_gives_way_whatever_its_priority():
    outside = wall("a", [0, 0], [6000, 0], role="exterior")
    inside = wall("b", [6000, 0], [6000, 4000], role="interior")
    assert yields(inside, outside) and not yields(outside, inside)
    outside["end_join"] = "butt"
    assert yields(outside, inside) and not yields(inside, outside)


def test_wall_joins_picks_a_corner_and_butt_again_swaps_the_wall_that_runs_through():
    walls = [wall("a", [0, 0], [6000, 0]), wall("b", [6000, 0], [6000, 4000]),
             wall("c", [3000, 0], [3000, 4000])]  # fmt: skip
    found = placing.join_corner(walls, (5900, 80), 300)
    assert found[0] == [6000, 0] and {found[1][0]["id"], found[2][0]["id"]} == {"a", "b"}
    assert placing.join_corner(walls, (3000, 100), 300) is None  # a T is no corner
    assert placing.join_of(found) == ("miter", None)

    def again(records, how):
        by_id = {r["id"]: r for r in records}
        walls[:2] = [by_id.get(w["id"], w) for w in walls[:2]]
        records = placing.joined_as(placing.join_corner(walls, (6000, 0), 1), how)
        by_id = {r["id"]: r for r in records}
        walls[:2] = [by_id[w["id"]] for w in walls[:2]]
        return placing.join_of(placing.join_corner(walls, (6000, 0), 1))

    # Equal roles: the shorter wall butts first (priority), then they swap.
    assert again([], "butt") == ("butt", "b")
    assert walls[1]["start_join"] == "butt" and "end_join" not in walls[0]
    assert again([], "butt") == ("butt", "a")
    assert walls[0]["end_join"] == "butt" and "start_join" not in walls[1]
    assert again([], "miter") == ("miter", None)
    assert walls[0]["end_join"] == walls[1]["start_join"] == "miter"
    assert again([], "none") == ("none", None)
    assert again([], "auto") == ("miter", None)
    assert "end_join" not in walls[0] and "start_join" not in walls[1]
    project(*walls)


def test_an_auto_butt_between_roles_swaps_to_the_other_wall_on_butt():
    walls = [wall("a", [0, 0], [6000, 0], role="exterior"),
             wall("b", [6000, 0], [6000, 4000], role="interior")]  # fmt: skip
    found = placing.join_corner(walls, (6000, 0), 1)
    assert placing.join_of(found) == ("butt", "b")
    a, b = placing.joined_as(found, "butt")
    assert a["end_join"] == "butt" and "start_join" not in b


def test_mirror_and_split_keep_each_join_at_its_end():
    a = wall("a", [0, 0], [6000, 0], start_join="none", end_join="butt")
    (mirrored,) = placing.mirrored_all([a], {"a"}, (0, -1000), (6000, -1000), copy=False)
    assert mirrored["start"] == [6000, -2000] and mirrored["end_join"] == "none"
    assert mirrored["start_join"] == "butt"
    records, _, _ = placing.split([a], "a", (3000, 0))
    first, second = records[:2]
    assert first["start_join"] == "none" and "end_join" not in first
    assert second["end_join"] == "butt" and "start_join" not in second
