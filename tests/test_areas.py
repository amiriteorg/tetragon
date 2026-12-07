"""Gross areas: Revit's Area Plan (Gross Building), BR18's measuring rule (tetragon.areas)."""

import pytest

from tetragon import areas


def ring(points, thickness=300, storey="g", prefix="w", reverse=False, changes=None):
    """Walls round `points`, end to end."""
    points = points[::-1] if reverse else points
    walls = []
    for i, (a, b) in enumerate(zip(points, [*points[1:], points[0]], strict=True)):
        wall = {"kind": "wall", "id": f"{prefix}{i}", "storey": storey, "start": list(a),
                "end": list(b), "thickness_mm": thickness, "height_mm": 2800,
                "role": "exterior"}  # fmt: skip
        wall.update((changes or {}).get(i, {}))
        walls.append(wall)
    return walls


ROOM = [(0, 0), (6000, 0), (6000, 4000), (0, 4000)]


@pytest.mark.parametrize("reverse", [False, True])
def test_a_room_measures_to_its_walls_outer_faces_whichever_way_they_run(reverse):
    measured = areas.level_area(ring(ROOM, reverse=reverse))
    assert measured["area_m2"] == pytest.approx(6.3 * 4.3) and measured["loose"] == []
    assert len(measured["outlines"]) == 1 and measured["courtyards"] == []


def test_a_party_wall_is_measured_to_its_middle():
    west = {3: {"party_wall": True}}  # the wall from (0, 4000) to (0, 0)
    measured = areas.level_area(ring(ROOM, changes=west))
    assert measured["area_m2"] == pytest.approx(6.15 * 4.3, abs=0.006)  # to 0.01 m²


def test_a_courtyard_is_taken_off_measured_to_its_own_faces():
    block = ring([(0, 0), (20000, 0), (20000, 20000), (0, 20000)], prefix="o")
    yard = ring([(5000, 5000), (15000, 5000), (15000, 15000), (5000, 15000)], prefix="y",
                reverse=True)  # fmt: skip
    measured = areas.level_area(block + yard)
    assert measured["area_m2"] == pytest.approx(20.3**2 - 9.7**2)
    assert len(measured["courtyards"]) == 1


def test_interior_walls_and_open_chains_dont_count_and_loose_walls_are_named():
    walls = ring(ROOM)
    walls.append({"kind": "wall", "id": "partition", "storey": "g", "start": [3000, 150],
                  "end": [3000, 3850], "thickness_mm": 100, "height_mm": 2800,
                  "role": "interior"})  # fmt: skip
    walls.append({"kind": "wall", "id": "garden", "storey": "g", "start": [0, 8000],
                  "end": [6000, 8000], "thickness_mm": 240, "height_mm": 1800,
                  "role": "exterior"})  # fmt: skip
    measured = areas.level_area(walls)
    assert measured["area_m2"] == pytest.approx(6.3 * 4.3)
    assert measured["loose"] == ["garden"]


def test_each_level_with_walls_has_its_gross_area():
    project = {
        "storeys": [
            {"id": "first", "name": "1st floor", "elevation_mm": 2800},
            {"id": "g", "name": "Ground", "elevation_mm": 0},
            {"id": "roof", "name": "Roof", "elevation_mm": 5600},
        ],  # fmt: skip
        "elements": ring(ROOM)
        + ring(ROOM, storey="first", prefix="f", changes={1: {"party_wall": True}}),
    }
    levels = areas.gross_areas(project)
    assert [(r["storey"], r["name"], r["loose"]) for r in levels] == [
        ("g", "Ground", []), ("first", "1st floor", [])
    ]  # fmt: skip
    assert [r["area_m2"] for r in levels] == pytest.approx([27.09, 26.445], abs=0.006)
