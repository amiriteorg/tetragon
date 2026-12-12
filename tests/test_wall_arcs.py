"""Revit's curved walls (tetragon.wall_arcs): an arc from start to end, arc_mm off the chord."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing, wall_arcs
from tetragon.models import Project

# A half circle of radius 3000 about (3000, 0), bulging to its right (-y: arc_mm < 0).
HALF = {"kind": "wall", "id": "c", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "arc_mm": -3000, "thickness_mm": 300, "height_mm": 3000}  # fmt: skip


def close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def test_the_arc_through_start_end_and_its_bulge():
    # arc_mm -3000: to the wall's right (-y), a half circle under the chord.
    (cx, cy), radius, _, sweep = wall_arcs.circle(HALF)
    assert close((cx, cy), (3000, 0)) and radius == pytest.approx(3000)
    assert abs(sweep) == pytest.approx(math.pi)
    assert wall_arcs.length(HALF) == pytest.approx(3000 * math.pi)
    (x, y), (tx, ty) = wall_arcs.at(HALF, wall_arcs.length(HALF) / 2)
    assert close((x, y), (3000, -3000), 1e-6) and close((tx, ty), (1, 0), 1e-9)
    # Left of travel (+y here, toward the centre): across 150 is 150 nearer it.
    (x, y), _ = wall_arcs.at(HALF, wall_arcs.length(HALF) / 2, 150)
    assert close((x, y), (3000, -2850), 1e-6)
    left = {**HALF, "arc_mm": 1000}
    (mx, my), _ = wall_arcs.at(left, wall_arcs.length(left) / 2)
    assert close((mx, my), (3000, 1000), 1e-6)


def test_along_finds_the_distance_and_holds_to_the_ends():
    quarter = wall_arcs.length(HALF) / 4
    (px, py), _ = wall_arcs.at(HALF, quarter)
    assert wall_arcs.along(HALF, (px * 1.1 - 300, py * 1.1)) == pytest.approx(quarter, rel=0.05)
    assert wall_arcs.along(HALF, (-500, 100)) == pytest.approx(0, abs=1)
    assert wall_arcs.along(HALF, (6500, 100)) == pytest.approx(wall_arcs.length(HALF), abs=1)
    line = wall_arcs.polyline(HALF)
    assert close(line[0], (0, 0), 1e-6) and close(line[-1], (6000, 0), 1e-6)
    assert all(abs(math.dist(p, (3000, 0)) - 3000) < 1e-6 for p in line)


def test_an_opening_stands_on_the_tangent_at_its_middle():
    window = {"kind": "window", "id": "w", "host": "c", "offset_mm": 4000, "width_mm": 1200}
    host = wall_arcs.local_host(HALF, window, extra_mm=20)
    middle = 4600
    (px, py), (tx, ty) = wall_arcs.at(HALF, middle)
    # Its offset means the same along the stand-in: the middle lands on the arc.
    sx, sy = host["start"]
    assert close((sx + tx * middle, sy + ty * middle), (px, py), 1e-6)
    assert host["thickness_mm"] == 320 and "arc_mm" not in host
    assert wall_arcs.bulge(HALF, 1200) == pytest.approx(3000 - math.sqrt(3000**2 - 600**2))
    assert wall_arcs.local_host({**HALF, "arc_mm": 0}, window)["start"] == [0, 0]


def test_placing_a_window_on_a_curved_wall_measures_along_the_arc():
    (px, py), _ = wall_arcs.at(HALF, 2000)
    window = placing.opening([HALF], "window", HALF, (px, py), None)
    assert window["offset_mm"] == pytest.approx(2000 - window["width_mm"] / 2, abs=0.1)
    dims = placing.opening_dimensions([HALF], window, HALF)
    assert [d["value"] for d in dims] == pytest.approx(
        [2000, wall_arcs.length(HALF) - 2000], abs=0.2
    )


def test_the_model_holds_an_arc_to_a_half_circle(project_data):
    wall = project_data["elements"][0]
    project = Project.model_validate({**project_data, "elements": [
        {**wall, "arc_mm": 1500}, *project_data["elements"][1:]]})  # fmt: skip
    assert project.model_dump(mode="json")["elements"][0]["arc_mm"] == 1500
    with pytest.raises(ValidationError, match="half circle"):
        Project.model_validate({**project_data, "elements": [{**wall, "arc_mm": 3500}]})
    straight = Project.model_validate(project_data).model_dump(mode="json")
    assert "arc_mm" not in straight["elements"][0]


def test_an_opening_may_run_past_the_chord_but_not_the_arc(project_data):
    """A curved wall is longer than its chord: an opening measured along the arc may end
    past the chord's length, though not past the arc's end."""
    wall = {**project_data["elements"][0], "arc_mm": -3000}  # a half circle: 9425 along
    window = {**project_data["elements"][1], "offset_mm": 7000, "width_mm": 1200}
    Project.model_validate({**project_data, "elements": [wall, window]})
    with pytest.raises(ValidationError, match="past wall end"):
        Project.model_validate({**project_data, "elements": [wall, {**window, "offset_mm": 8500}]})


def test_a_curved_walls_joined_end_is_seen_as_its_tangent():
    """At an end it shares, a curved wall stands in for itself as the straight wall along its
    tangent there (tangent_proxy), its own end name kept at the joint, so the straight wall's
    mitre and butt joins work unchanged (the native build test checks the joins)."""
    from tetragon.wall_arcs import PROXY_MM, at, length, tangent_proxy

    arc = {"id": "arc", "kind": "wall", "start": [0, 0], "end": [4000, 0], "arc_mm": 800,
           "thickness_mm": 300, "height_mm": 3000, "base_mm": 0}  # fmt: skip
    end = tangent_proxy(arc, "end")
    assert "arc_mm" not in end and close(end["end"], [4000, 0])
    _, (tx, ty) = at(arc, length(arc))
    dx, dy = end["end"][0] - end["start"][0], end["end"][1] - end["start"][1]
    assert dx * ty - dy * tx == pytest.approx(0, abs=1e-6) and dx * tx + dy * ty > 0
    assert math.hypot(dx, dy) == pytest.approx(min(length(arc), PROXY_MM))
    start = tangent_proxy(arc, "start")
    assert close(start["start"], [0, 0]) and start["thickness_mm"] == 300
    straight = {"id": "s", "start": [0, 0], "end": [1000, 0]}
    assert tangent_proxy(straight, "end") is straight
