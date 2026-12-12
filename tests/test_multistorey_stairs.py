"""Revit's Multistory Stairs (placing.stacked_stairs): a stair repeated level by level."""

import pytest

from tetragon import placing
from tetragon.models import Project
from tetragon.stair_details import stairs_arriving

LEVELS = [{"id": f"l{i}", "name": f"Level {i}", "elevation_mm": 2880 * i, "height_mm": 2880}
          for i in range(5)]  # fmt: skip


def project():
    layout = placing.stair_layout({"storeys": LEVELS, "elements": []}, "l0", (0, 0),
                                  [(0, 2500), (2000, 2500)])  # fmt: skip
    stair = placing.stair_record(layout)
    rails = placing.stair_railings([stair], stair)
    far = {**rails[0], "id": "far_rail", "path": [[9000, 9000, 0], [9500, 9000, 0]]}
    return {"id": "p", "name": "P", "storeys": LEVELS, "elements": [stair, *rails, far]}, stair


def test_a_stair_repeats_level_by_level_with_its_railings():
    data, stair = project()
    made = placing.stacked_stairs(data, stair["id"], "l4")
    stairs = [r for r in made if r["kind"] == "stair"]
    assert [s["storey"] for s in stairs] == ["l1", "l2", "l3"]
    assert all(s["runs"] == stair["runs"] for s in stairs)
    rails = [r for r in made if r["kind"] == "railing"]
    own = [e for e in data["elements"] if e["kind"] == "railing" and e["id"] != "far_rail"]
    assert len(own) >= 2 and len(rails) == 3 * len(own)  # its railings, each level
    assert not any(r["id"].startswith("far_rail") for r in rails)  # not one away from it
    merged = Project.model_validate({**data, "elements": [*data["elements"], *made]})
    merged = merged.model_dump(mode="json")
    # Every level from 1 to 4 has a stair arriving from the one below: it climbs to the top.
    for level in ("l1", "l2", "l3", "l4"):
        assert len(stairs_arriving(merged, level)) == 1, level


def test_it_repeats_only_over_levels_of_its_rise():
    data, stair = project()
    with pytest.raises(ValueError, match="two levels above"):
        placing.stacked_stairs(data, stair["id"], "l1")
    data["storeys"] = [*LEVELS[:3], {**LEVELS[3], "elevation_mm": 2880 * 3 + 300},
                       {**LEVELS[4], "elevation_mm": 2880 * 4 + 300}]  # fmt: skip
    with pytest.raises(ValueError, match="Level 2 is 3180 floor to floor"):
        placing.stacked_stairs(data, stair["id"], "l4")
    rails = sum(e["kind"] == "railing" and e["id"] != "far_rail" for e in data["elements"])
    assert len(placing.stacked_stairs(data, stair["id"], "l2")) == 1 + rails  # up to Level 2
    with pytest.raises(ValueError, match="no stair"):
        placing.stacked_stairs(data, "nope", "l4")


def test_the_service_saves_them(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    data, stair = project()
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(data))
    result = service.stack_stair("p", 0, stair["id"], "l3", railings=False)
    assert result["added"] == [f"{stair['id']}_l1", f"{stair['id']}_l2"]


def stacked():
    data, stair = project()
    made = placing.stacked_stairs(data, stair["id"], "l4")
    data = Project.model_validate({**data, "elements": [*data["elements"], *made]})
    return data.model_dump(mode="json"), stair, made


def test_copies_name_their_base_and_follow_its_edits():
    data, stair, made = stacked()
    assert {r["stacked_from"] for r in made if r["kind"] == "stair"} == {stair["id"]}
    wider = {**stair, "material": "Oak stair"}
    followed = placing.stacks_following(data["elements"], [wider])
    assert sorted(r["storey"] for r in followed) == ["l1", "l2", "l3"]
    assert all(r["material"] == "Oak stair" and r["stacked_from"] == stair["id"]
               for r in followed)  # fmt: skip
    assert {r["id"] for r in followed} == {r["id"] for r in made if r["kind"] == "stair"}
    # A copy changed in the same edit is left as the edit has it; an edit to a copy alone
    # carries over to nothing.
    copy = followed[0]
    assert copy["id"] not in {r["id"] for r in
                              placing.stacks_following(data["elements"], [wider, copy])}  # fmt: skip
    assert placing.stacks_following(data["elements"], [copy]) == []


def test_the_base_removed_frees_its_copies_and_selecting_levels_again_refreshes_them():
    data, stair, made = stacked()
    freed = placing.stacks_following(data["elements"], [], [stair["id"]])
    assert len(freed) == 3 and not any("stacked_from" in r for r in freed)
    again = placing.stacked_stairs(data, stair["id"], "l4")
    assert sorted(r["id"] for r in again) == sorted(r["id"] for r in made)  # no duplicates


def test_a_copy_repeats_a_stair_of_its_own():
    data, stair, made = stacked()
    copy = next(r for r in made if r["kind"] == "stair")
    rail = next(r for r in made if r["kind"] == "railing")
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="no stair of its own"):
        Project.model_validate({**data, "elements": [
            {**e, "stacked_from": rail["id"]} if e["id"] == copy["id"] else e
            for e in data["elements"]]})  # fmt: skip
    with pytest.raises(ValidationError, match="no stair of its own"):
        Project.model_validate({**data, "elements": [
            {**e, "stacked_from": copy["id"]} if e["id"] == stair["id"] else e
            for e in data["elements"]]})  # fmt: skip


def test_an_edit_saved_to_the_base_carries_to_its_copies(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    data, stair = project()
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(data))
    service.stack_stair("p", 0, stair["id"], "l3", railings=False)
    result = service.set_parameters("p", 1, [stair["id"]], {"material": "Oak stair"})
    assert sorted(result["stairs_followed"]) == [f"{stair['id']}_l1", f"{stair['id']}_l2"]
    saved = service.workspace.load("p").model_dump(mode="json")["elements"]
    assert [e["material"] for e in saved if e["kind"] == "stair"] == ["Oak stair"] * 3
