"""Revit's spiral stairs: one spiral run winding round its centre (tetragon.stair_details)."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing, railings
from tetragon.models import Project
from tetragon.stair_details import spiral_geometry, stair_footprints, stair_parts, stair_plan


def project():
    return {"storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 2800},
                        {"id": "f", "name": "F", "elevation_mm": 2880, "height_mm": 2800}],
            "elements": []}  # fmt: skip


def stair(**overrides):
    record = placing.spiral_stair(project(), "g", (0, 0), (1000, 0))
    record.update(overrides)
    return record


def test_two_clicks_make_a_spiral_to_the_level_above():
    s = stair()
    assert s["riser_mm"] == 180 and s["runs"][0]["risers"] == 16  # 2880 in risers of 180
    assert s["width_mm"] == 900 and s["runs"][0]["spiral"] == {"radius_mm": 1000,
                                                               "clockwise": False}  # fmt: skip
    g = spiral_geometry(s, s["runs"][0])
    assert g["post"] == 100 and g["walk"] == 550
    assert math.degrees(g["step"]) == pytest.approx(230 / 550 * 180 / math.pi)
    with pytest.raises(ValueError, match="600"):
        placing.spiral_stair(project(), "g", (0, 0), (300, 0))


def test_its_treads_wind_up_round_a_post():
    s = stair()
    parts = stair_parts(s)
    treads = [p for p in parts if "_tread_" in p["id"]]
    (post,) = [p for p in parts if p["id"].endswith("_post")]
    assert len(treads) == 16 and post["thickness_mm"] == pytest.approx(2880)
    assert [t["base_mm"] for t in treads[:2]] == pytest.approx([140, 320])
    # Every tread point lies between the post and the outer circle.
    for t in treads:
        for x, y in t["outline"]:
            assert 100 - 1e-6 <= math.hypot(x, y) <= 1000 + 1e-6

    # Anticlockwise outlines, as a slab's run; clockwise ones too once reversed.
    def area(ring):
        return sum(
            p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:] + ring[:1], strict=True)
        )

    assert all(area(t["outline"]) > 0 for t in treads)
    turned = stair(runs=[{**s["runs"][0], "spiral": {"radius_mm": 1000, "clockwise": True}}])
    assert all(area(t["outline"]) > 0 for t in stair_parts(turned) if "_tread_" in t["id"])


def test_its_plan_breaks_at_the_cut_and_walks_round_to_it():
    s = stair()
    plan = stair_plan(s, 1200)  # the cut over the 6th tread (1260 > 1200)
    assert len(plan["breaks"]) == 1
    assert len(plan["below"]) == 7 + 2 and len(plan["above"]) == 10 + 2  # risers, then arcs
    walk = plan["walk"]
    assert all(abs(math.hypot(x, y) - 550) < 1e-6 for x, y in walk)
    assert plan["up"] == pytest.approx((550, 0))
    (footprint,) = stair_footprints(s, 1200)
    assert len(footprint) > 10
    assert all(math.hypot(x, y) <= 1000 + 1e-6 for x, y in footprint)


def test_a_railing_winds_up_its_outer_edge():
    (path,) = railings.stair_paths(stair())
    assert len(path) == 33
    assert all(abs(math.hypot(x, y) - 980) < 0.01 for x, y, _ in path)
    zs = [z for _, _, z in path]
    assert zs == sorted(zs) and zs[-1] - zs[0] == pytest.approx(2880 - 90)


def test_a_mirrored_spiral_winds_the_other_way():
    s = stair(runs=[{**stair()["runs"][0], "origin": [500, 0]}])
    (mirrored,) = placing.mirrored_all([s], [s["id"]], (0, 0), (0, 1000), copy=False)
    run = mirrored["runs"][0]
    assert run["origin"] == pytest.approx([-500, 0]) and run["spiral"]["clockwise"] is True
    assert run["rotation_deg"] == pytest.approx(180)


def test_the_model_checks_a_spiral(project_data):
    s = {**stair(), "storey": "ground"}
    Project.model_validate({**project_data, "elements": [*project_data["elements"], s]})
    with pytest.raises(ValidationError, match="centre post"):
        Project.model_validate({**project_data, "elements": [{**s, "width_mm": 980}]})
    two = {**s, "runs": [s["runs"][0], {**s["runs"][0], "base_mm": 2880}],
           "landings": [{"outline": [[0, 0], [1, 0], [1, 1]], "top_mm": 2880}]}  # fmt: skip
    with pytest.raises(ValidationError, match="one spiral run"):
        Project.model_validate({**project_data, "elements": [two]})
