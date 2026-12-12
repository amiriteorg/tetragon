"""Revit's Ramp by its run (placing.ramp): a sloped floor and its railings."""

import math

import pytest

from tetragon import placing
from tetragon.floor_slope import arrow, rise
from tetragon.models import Project

LEVELS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000},
          {"id": "f", "name": "F", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip
PROJECT = {"id": "p", "name": "P", "storeys": LEVELS, "elements": []}


@pytest.mark.parametrize("end", [(6000, 0), (0, -6000), (-4243, 4243)])
def test_a_ramp_rises_from_the_floor_at_its_foot_whichever_way_it_runs(end):
    records, notes = placing.ramp(PROJECT, "g", (0, 0), end, rise_mm=450)
    slab, left, right = records
    Project.model_validate({**PROJECT, "elements": records})
    foot = [p for p in slab["outline"] if abs(rise(slab, p)) < 0.01]
    head = [p for p in slab["outline"] if abs(rise(slab, p) - 450) < 0.01]
    assert len(foot) == 2 and len(head) == 2
    assert all(abs(p[0] ** 2 + p[1] ** 2 - 600**2) < 1 for p in foot)  # either side of (0, 0)
    assert slab["base_mm"] == -slab["thickness_mm"]  # its top at the floor at its foot
    assert [p[2] for p in left["path"]] == [0, 450] and [p[2] for p in right["path"]] == [0, 450]
    assert notes == [] and arrow(slab) is not None


def test_steep_ramps_are_noted_or_refused():
    _, notes = placing.ramp(PROJECT, "g", (0, 0), (4000, 0), rise_mm=600)
    assert notes and "15.0 %" in notes[0]
    with pytest.raises(ValueError, match="is a stair"):
        placing.ramp(PROJECT, "g", (0, 0), (2000, 0), rise_mm=600)
    records, _ = placing.ramp(PROJECT, "g", (0, 0), (40000, 0))  # to the level above
    assert records[0]["slope"]["slope_pct"] == pytest.approx(7.5)
    assert len(placing.ramp(PROJECT, "g", (0, 0), (6000, 0), rise_mm=300, railings=False)[0]) == 1
    with pytest.raises(ValueError, match="600 mm or more"):
        placing.ramp(PROJECT, "g", (0, 0), (300, 0), rise_mm=20)


def test_the_service_adds_it(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    result = service.add_ramp("p", 0, "g", (0, 0), (6000, 0), rise_mm=450)
    assert result["added"] == ["ramp_1", "railing_1", "railing_2"] and result["ramp_notes"] == []


def test_a_curved_ramp_runs_on_its_arc_rising_evenly():
    """Revit's Center-ends Arc ramp (placing.curved_ramp): a quarter turn about the origin
    from (5000, 0) to (0, 5000), rising 600 over its centre line's 7854: its floor warped
    through corners on both arcs, each its share of the rise, and a railing along each side
    following the arc up."""
    from tetragon.floor_falls import warped_height
    from tetragon.floor_slope import arrow

    project = {"id": "p", "name": "P", "elements": [],
               "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000},
                           {"id": "u", "name": "U", "elevation_mm": 600, "height_mm": 3000}]}  # fmt: skip
    records, notes = placing.curved_ramp(project, "g", (5000, 0), (0, 5000), (0, 0))
    slab, *rails = records
    assert notes == [] and len(rails) == 2
    outline, offsets = slab["outline"], slab["vertex_offsets_mm"]
    assert len(outline) == len(offsets) == 2 * (90 / placing.RAMP_ARC_STEP_DEG + 1)
    assert outline[0] == [5600.0, 0.0] and offsets[0] == 0 and max(offsets) == 600
    assert all(abs(math.dist(p, (0, 0)) - r) < 0.01 for p, r in zip(
        outline, [5600] * 13 + [4400] * 13, strict=True))  # fmt: skip
    # Half way round, on its centre line, it stands half way up.
    middle = (5000 * math.cos(math.pi / 4), 5000 * math.sin(math.pi / 4))
    assert warped_height(outline, offsets, middle) == pytest.approx(300, abs=1)
    assert rails[0]["path"][0][2] == 0 and rails[0]["path"][-1][2] == 600
    Project.model_validate({**project, "elements": records})
    (tail, head), label, _ = arrow(slab)
    assert tail[1] > 0 and head[1] > tail[1]  # up the ramp from its foot
    # The steepest of its planes: about the inside arc's slope (its corners on chords).
    inside = 100 * 600 / (math.pi / 2 * 4400)
    assert float(label.rstrip(" %")) == pytest.approx(inside, abs=0.1)
    # Clockwise from the same foot it turns the other way.
    other, _ = placing.curved_ramp(project, "g", (5000, 0), (0, -5000), (0, 0), clockwise=True)
    assert other[0]["outline"][6][1] < 0


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"end": (0, 4000)}, "as far from its centre"),
        ({"end": (5000, 200)}, "between 5 and 355"),
        ({"width_mm": 9800}, "radius of"),
        ({"rise_mm": 3000}, "steeper than 25 %"),
    ],
)
def test_a_curved_ramp_is_refused_where_it_cant_run(kwargs, message):
    project = {"id": "p", "name": "P", "elements": [],
               "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]}  # fmt: skip
    args = {"start": (5000, 0), "end": (0, 5000), "centre": (0, 0), "rise_mm": 600, **kwargs}
    with pytest.raises(ValueError, match=message):
        placing.curved_ramp(project, "g", **args)


def test_a_warped_floor_gives_each_corner_its_height():
    from pydantic import ValidationError

    square = [[0, 0], [1000, 0], [1000, 1000], [0, 1000]]
    base = {"id": "f", "kind": "slab", "storey": "g", "outline": square}
    project = {"id": "p", "name": "P", "elements": [],
               "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]}  # fmt: skip
    for bad, message in (
        ({"vertex_offsets_mm": [0, 100]}, "as many vertex offsets"),
        ({"vertex_offsets_mm": [0, 0, 0, 0]}, "leave the offsets out"),
        ({"vertex_offsets_mm": [0, 0, 100, 100], "slope": {"edge": 0, "slope_pct": 2}},
         "one of them"),
    ):  # fmt: skip
        with pytest.raises(ValidationError, match=message):
            Project.model_validate({**project, "elements": [{**base, **bad}]})
    warped = {**base, "vertex_offsets_mm": [0, 0, 100, 100]}
    mirrored = placing.mirrored_all([warped], ["f"], (2000, 0), (2000, 1), copy=False)[0]
    heights = {tuple(p): z for p, z in zip(mirrored["outline"], mirrored["vertex_offsets_mm"],
                                           strict=True)}  # fmt: skip
    assert heights[(4000.0, 1000.0)] == 100 and heights[(4000.0, 0.0)] == 0
