"""Revit's winder turns: a quarter-turn landing as tapered treads (tetragon.stair_details)."""

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Stair
from tetragon.stair_details import stair_parts, stair_plan, winder_treads

PROJECT = {"storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 2800},
                       {"id": "f", "name": "F", "elevation_mm": 2880, "height_mm": 2800}],
           "elements": []}  # fmt: skip


def l_stair():
    """Up +y from (1000, 0), then right (+x) off a landing: 7 + 9 risers of 180."""
    layout = placing.stair_layout(PROJECT, "g", (1000, 0), [(1000, 2000), (3000, 2000)])
    return placing.stair_record(layout)


def area(ring):
    return (
        sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1], strict=True)) / 2
    )


def test_a_quarter_turn_winds_and_the_stair_still_arrives():
    stair = l_stair()
    wound = placing.with_winders(stair)
    landing = wound["landings"][0]
    assert landing["winders"] == 3 and landing["top_mm"] == 1260
    assert [r["risers"] for r in wound["runs"]] == [7, 6]
    assert wound["runs"][1]["base_mm"] == 1260 + 3 * 180
    top = wound["runs"][1]["base_mm"] + 6 * 180
    assert top == 2880  # where the landing stair arrived
    Stair.model_validate({**wound, "storey": "g"})


def test_the_winders_fan_from_the_inner_corner_and_fill_the_turn():
    wound = placing.with_winders(l_stair())
    treads = winder_treads(wound, 0)
    landing = [tuple(p) for p in wound["landings"][0]["outline"]]
    # Each fans from the inner corner of a right turn up +y.
    assert all([1490, 1960] in t["outline"] for t in treads)
    assert all(area(t["outline"]) > 0 for t in treads)
    assert sum(area(t["outline"]) for t in treads) == pytest.approx(abs(area(landing)))
    assert [t["top_mm"] for t in treads] == [1440, 1620, 1800]
    winders = [p for p in stair_parts(wound) if "_winder_" in p["id"]]
    assert len(winders) == 3 and not any("_landing_" in p["id"] for p in stair_parts(wound))
    # In plan, its riser lines: those whose tread is under a 1500 cut solid, the rest dashed.
    plan = stair_plan(wound, 1500)
    risers = [t["riser"] for t in treads]
    solid = [line for line in plan["below"] if [tuple(p) for p in line] in
             [[tuple(p) for p in r] for r in risers]]  # fmt: skip
    assert len(solid) == 1


def test_only_quarter_turns_wind():
    straight = placing.stair_record(
        placing.stair_layout(PROJECT, "g", (0, 0), [(0, 1500), (0, 3000)])
    )
    with pytest.raises(ValueError, match="no quarter"):
        placing.with_winders(straight)
    wound = placing.with_winders(l_stair())
    one = {**wound, "storey": "g", "landings": [{**wound["landings"][0], "winders": 1}]}
    with pytest.raises(ValidationError, match="2 winders"):
        Stair.model_validate(one)


def u_stair():
    """Up +y from (0, 0), a half landing across both flights and a 100 well, then back down
    -y: 8 + 8 risers of 180 (the second run's origin its left corner, climbing -y)."""
    return {"id": "u", "kind": "stair", "storey": "g", "width_mm": 980, "going_mm": 280,
            "riser_mm": 180,
            "runs": [{"origin": [0, 0], "rotation_deg": 0, "risers": 8},
                     {"origin": [2060, 2240], "rotation_deg": 180, "risers": 8,
                      "base_mm": 1440}],
            "landings": [{"outline": [[0, 2240], [2060, 2240], [2060, 3220], [0, 3220]],
                          "top_mm": 1440}]}  # fmt: skip


def test_a_u_stairs_half_landing_winds_from_both_inner_corners():
    """Revit's U stair with winders: the half landing's six winders fan from each run's inner
    corner (980 and 1080 along the runs' edge), the two over the well spanning it, their
    riser there square across; the treads fill the landing and the stair arrives as before."""
    stair = u_stair()
    top = stair["runs"][1]["base_mm"] + 8 * 180
    wound = placing.with_winders(stair)
    landing = wound["landings"][0]
    assert landing["winders"] == 6 and [r["risers"] for r in wound["runs"]] == [8, 2]
    assert wound["runs"][1]["base_mm"] + 2 * 180 == top
    Stair.model_validate(wound)
    treads = winder_treads(wound, 0)
    outline = [tuple(p) for p in landing["outline"]]
    assert len(treads) == 6 and all(area(t["outline"]) > 0 for t in treads)
    assert sum(area(t["outline"]) for t in treads) == pytest.approx(area(outline))
    feet = [tuple(t["riser"][0]) for t in treads]
    assert feet[:3] == [(980, 2240)] * 3 and feet[4:] == [(1080, 2240)] * 2
    assert feet[3] == pytest.approx((1030, 2240))  # the middle riser, square across the well
    assert treads[3]["riser"][1] == pytest.approx([1030, 3220])
    assert [t["top_mm"] for t in treads] == [1440 + 180 * k for k in range(1, 7)]
    assert len([p for p in stair_parts(wound) if "_winder_" in p["id"]]) == 6
    plan = stair_plan(wound, 1500)
    assert plan["below"] and plan["above"]
