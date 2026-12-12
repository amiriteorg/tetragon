"""Revit's stair by sketch (models.SketchRun, placing.sketched_stair): a run drawn as its
riser lines, the treads between them."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing, railings
from tetragon.models import Stair
from tetragon.stair_details import (
    stair_arrival,
    stair_footprints,
    stair_parts,
    stair_plan,
    stair_top_mm,
)  # fmt: skip

LEVELS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 2880},
          {"id": "f", "name": "F", "elevation_mm": 2880, "height_mm": 2880}]  # fmt: skip
PROJECT = {"storeys": LEVELS, "elements": []}


def fan(n=16, radius=2500, inner=1500, turn=math.pi / 2):
    """Riser lines fanned round (0, 0) through a quarter: a curved flight, each line from its
    inner (left, climbing anticlockwise) end to its outer."""
    lines = []
    for k in range(n):
        a = turn * k / (n - 1)
        c, s = math.cos(a), math.sin(a)
        lines.append([[inner * c, inner * s], [radius * c, radius * s]])
    return lines


def area(ring):
    return (
        sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1], strict=True)) / 2
    )


def test_a_sketched_stair_rises_once_at_each_riser_line():
    stair = placing.sketched_stair(PROJECT, "g", fan())
    Stair.model_validate(stair)
    assert stair["riser_mm"] == 180 and stair_top_mm(stair) == pytest.approx(2880)
    assert stair["width_mm"] == 1000  # the lines' mean length
    treads = [p for p in stair_parts(stair) if "_tread_" in p["id"]]
    assert len(treads) == 15 and all(area(t["outline"]) > 0 for t in treads)
    assert [t["base_mm"] + 40 for t in treads] == [180 * (k + 1) for k in range(15)]


def test_its_plan_breaks_at_the_cut_and_draws_from_above_on_the_next_level():
    stair = placing.sketched_stair(PROJECT, "g", fan())
    plan = stair_plan(stair, 1200)
    # Risers 0-6 lie below a 1200 cut (treads up to 1260): drawn solid, the rest dashed.
    assert len([line for line in plan["below"] if len(line) == 2]) == 7
    assert plan["breaks"] and plan["up"] == pytest.approx((2000, 0))  # its first line's middle
    (outline,) = stair_footprints(stair, 1200)
    assert area(outline) > 0
    arrival = stair_arrival(stair, 1200)
    assert arrival["lines"] and arrival["down"] is not None
    left, right = railings.stair_paths(stair)
    assert left[0][:2] == pytest.approx((1500, 0)) and right[-1][2] == pytest.approx(2880)


def test_crossed_or_short_lines_and_mirrors():
    with pytest.raises(ValueError, match="cross"):
        placing.sketched_stair(PROJECT, "g", [[[0, 0], [1000, 0]], [[1000, 300], [0, 300]],
                                              *[[[0, 300 * k], [1000, 300 * k]] for k in range(2, 16)]])  # fmt: skip
    with pytest.raises(ValueError, match="300 mm or longer"):
        placing.sketched_stair(PROJECT, "g", [[[0, 300 * k], [200, 300 * k]] for k in range(16)])
    with pytest.raises(ValueError, match="riser_mm"):
        placing.sketched_stair(PROJECT, "g", fan(n=6))  # 480 risers
    stair = placing.sketched_stair(PROJECT, "g", fan())
    with pytest.raises(ValueError, match="winds as it is sketched"):
        placing.with_winders(stair)
    with pytest.raises(ValidationError, match="rises once at each"):
        Stair.model_validate({**stair, "runs": [{**stair["runs"][0], "risers": 15}]})
