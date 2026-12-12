"""Revit's sloped floors (tetragon.floor_slope): Defines Slope on a boundary edge."""

import pytest
from pydantic import ValidationError

from tetragon.floor_slope import arrow, rise
from tetragon.models import Project

SQUARE = [[0, 0], [4000, 0], [4000, 2000], [0, 2000]]  # anticlockwise
FLOOR = {"kind": "slab", "id": "f", "storey": "g", "outline": SQUARE, "thickness_mm": 200,
         "slope": {"edge": 0, "slope_pct": 1.5}}  # fmt: skip


def test_the_top_rises_across_the_floor_from_its_edge():
    assert rise(FLOOR, (1000, 0)) == pytest.approx(0)
    assert rise(FLOOR, (1000, 2000)) == pytest.approx(30)  # 1.5 % over 2000
    clockwise = {**FLOOR, "outline": SQUARE[::-1], "slope": {"edge": 2, "slope_pct": 1.5}}
    # Edge 2 of the reversed ring is the same y = 0 edge: the same plane.
    assert rise(clockwise, (1000, 2000)) == pytest.approx(30)
    falls = {**FLOOR, "slope": {"edge": 0, "slope_pct": -2}}
    assert rise(falls, (0, 2000)) == pytest.approx(-40)
    assert rise({**FLOOR, "slope": None}, (0, 2000)) == 0


def test_its_arrow_points_up_the_slope_or_down_the_fall():
    (tail, head), label, _ = arrow(FLOOR)
    assert head[1] > tail[1] and label == "1.5 %"
    (tail, head), label, _ = arrow({**FLOOR, "slope": {"edge": 0, "slope_pct": -2}})
    assert head[1] < tail[1] and label == "2 %"
    assert arrow({**FLOOR, "slope": None}) is None


def test_the_model_checks_the_slope(project_data):
    storey = project_data["storeys"][0]["id"]
    Project.model_validate({**project_data, "elements": [{**FLOOR, "storey": storey}]})
    with pytest.raises(ValidationError, match="no edge 4"):
        Project.model_validate({**project_data, "elements": [
            {**FLOOR, "storey": storey, "slope": {"edge": 4, "slope_pct": 1}}]})  # fmt: skip
    with pytest.raises(ValidationError, match="not 0"):
        Project.model_validate({**project_data, "elements": [
            {**FLOOR, "storey": storey, "slope": {"edge": 0, "slope_pct": 0}}]})  # fmt: skip


def test_defines_slope_on_a_floor_edge_and_again_to_flatten():
    from tetragon import placing

    flat = {**FLOOR, "slope": None}
    floor, index = placing.floor_edge([flat], (2000, 30), 100)
    assert index == 0
    sloped = placing.floor_sloped(flat, 0, 1.5)
    assert sloped["slope"] == {"edge": 0, "slope_pct": 1.5}
    assert "slope" not in placing.floor_sloped(sloped, 0, 1.5)  # the same edge again: flat
    assert placing.floor_sloped(sloped, 2, -2)["slope"] == {"edge": 2, "slope_pct": -2.0}
    assert placing.floor_edge([flat], (2000, 500), 100) is None
