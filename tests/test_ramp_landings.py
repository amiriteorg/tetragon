"""Revit's Ramp with landings (tetragon.placing.ramp_run): flights sharing the rise, flat
landings at turns and between long flights, railings round them, and add_ramp's via."""

import math

import pytest

from tetragon import placing
from tetragon.floor_slope import rise
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000},
           {"id": "u", "name": "U", "elevation_mm": 600, "height_mm": 3000}]  # fmt: skip
PROJECT = {"id": "p", "name": "Ramp", "storeys": STOREYS, "elements": []}


def top(slab, point):
    return slab["base_mm"] + slab["thickness_mm"] + (rise(slab, point) if slab.get("slope") else 0)


def test_an_l_ramp_turns_on_a_flat_landing_and_shares_its_rise():
    records, notes = placing.ramp_run(PROJECT, "g", [(0, 0), (6000, 0), (6000, 6000)])
    flights = [r for r in records if r["kind"] == "slab" and r.get("slope")]
    (landing,) = [r for r in records if r["kind"] == "slab" and not r.get("slope")]
    assert [f["outline"][1:3] for f in flights][0] == [[0.0, -600.0], [5400.0, -600.0]]
    # 5400 + 5400 of flights rise 600 to the level above: 5.6 %, the landing 300 up.
    assert all(f["slope"]["slope_pct"] == pytest.approx(100 * 600 / 10800, abs=1e-3)
               for f in flights)  # fmt: skip
    assert top(landing, (6000, 0)) == pytest.approx(300)
    assert sorted(map(tuple, landing["outline"])) == [(5400, -600), (5400, 600), (6600, -600),
                                                      (6600, 600)]  # fmt: skip
    assert top(flights[0], (0, 0)) == pytest.approx(0, abs=0.01)
    assert top(flights[1], (6000, 6000)) == pytest.approx(600, abs=0.01)
    assert not notes
    Project.model_validate({**PROJECT, "elements": records})  # valid


def test_railings_follow_the_flights_and_round_the_landing():
    records, _ = placing.ramp_run(PROJECT, "g", [(0, 0), (6000, 0), (6000, 6000)])
    rails = [r for r in records if r["kind"] == "railing"]
    assert len(rails) == 2
    outer = next(r for r in rails if any(p[0] > 6400 and p[1] < -400 for p in r["path"]))
    # The outside of a left turn: up the first flight, round the landing's far corner at its
    # height, up the second.
    assert [p[2] for p in outer["path"]] == pytest.approx([0, 300, 300, 300, 600], abs=0.01)
    assert outer["path"][2][:2] == pytest.approx([6550, -550])


def test_a_long_run_splits_into_equal_flights_with_landings_between():
    records, _ = placing.ramp_run(PROJECT, "g", [(0, 0), (20000, 0)], rise_mm=900,
                                  max_flight_mm=9000, railings=False)  # fmt: skip
    flights = [r for r in records if r.get("slope")]
    landings = [r for r in records if r["kind"] == "slab" and not r.get("slope")]
    # (20000 + 1500) / (9000 + 1500): three flights of (20000 - 3000) / 3, two landings.
    assert len(flights) == 3 and len(landings) == 2
    lengths = [math.dist(f["outline"][1], f["outline"][2]) for f in flights]
    assert lengths == pytest.approx([17000 / 3] * 3)
    assert [top(s, s["outline"][0]) for s in landings] == pytest.approx([300, 600])


def test_a_ramp_run_is_refused_where_it_cannot_be_built():
    with pytest.raises(ValueError, match="steeper than 25"):
        placing.ramp_run(PROJECT, "g", [(0, 0), (1200, 0), (1200, 1200)])
    with pytest.raises(ValueError, match="straight back"):
        placing.ramp_run(PROJECT, "g", [(0, 0), (6000, 0), (0, 0)])
    with pytest.raises(ValueError, match="two different points"):
        placing.ramp_run(PROJECT, "g", [(0, 0), (0, 0)])
    _, notes = placing.ramp_run(PROJECT, "g", [(0, 0), (3000, 0), (3000, 3000)])
    assert "steeper than 1:12" in notes[0]


def test_the_service_turns_at_via_and_keeps_a_single_run_as_it_was(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    result = service.add_ramp("p", 0, "g", (0, 0), (6000, 6000), via=[(6000, 0)])
    assert sum(1 for i in result["added"] if i.startswith("ramp_landing")) == 1
    single = service.add_ramp("p", 1, "g", (0, 10000), (8000, 10000), rise_mm=400)
    assert len(single["added"]) == 3  # one sloped floor and its two railings, as before


def test_a_flights_plan_label_rounds_its_slope_to_two_decimals():
    from tetragon.floor_slope import arrow

    records, _ = placing.ramp_run(PROJECT, "g", [(0, 0), (5000, 0), (5000, -6000)], rise_mm=450,
                                  railings=False)  # fmt: skip
    flight = next(r for r in records if r.get("slope"))
    assert flight["slope"]["slope_pct"] == pytest.approx(4.5918, abs=1e-4)
    assert arrow(flight, 1000)[1] == "4.59 %"
