"""The address benchmark's model-height reading (scripts/benchmark_addresses.py)."""

import importlib.util
import math
from pathlib import Path

import pytest

from tetragon.models import Project

spec = importlib.util.spec_from_file_location(
    "benchmark_addresses",
    Path(__file__).resolve().parents[1] / "scripts" / "benchmark_addresses.py",
)
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


def project(elements):
    return Project.model_validate(
        {
            "id": "bench",
            "name": "Bench",
            "site": {
                "origin_easting_m": 700000,
                "origin_northing_m": 6100000,
                "origin_elevation_m": 10,
            },
            "storeys": [
                {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
                {"id": "floor_1", "name": "Floor 1", "elevation_mm": 3000, "height_mm": 3000},
            ],
            "elements": elements,
        }
    )


def test_an_outline_roof_reads_as_its_facets():
    """A hipped 20 x 10 m outline roof at 45°: the ridge stands 5 m over the eave."""
    roof = {
        "kind": "roof",
        "id": "roof",
        "storey": "floor_1",
        "roof_type": "outline",
        "outline": [[0, 0], [20000, 0], [20000, 10000], [0, 10000]],
        "eaves_mm": 2500,
        "pitch_deg": 45,
        "overhang_mm": 0,
        "length_mm": 1,
        "width_mm": 1,
    }
    kind, surface = benchmark.roof_surface(project([roof]))
    assert kind == "outline"
    eave = 10 + (3000 + 2500) / 1000
    assert surface(700010, 6100005) == pytest.approx(eave + 5)  # on the ridge
    assert surface(700010, 6100001) == pytest.approx(eave + 1)  # 1 m in from the long side
    assert surface(700000.5, 6100005) == pytest.approx(eave + 0.5)  # 0.5 m in from an end
    assert surface(699999, 6100005) is None  # outside


def test_no_roof_reads_as_the_top_storey_and_wings_are_not_read():
    kind, surface = benchmark.roof_surface(project([]))
    assert kind == "none" and surface(0, 0) == pytest.approx(16)
    wing = {
        "kind": "roof",
        "id": "roof",
        "storey": "floor_1",
        "length_mm": 6000,
        "width_mm": 4000,
        "eaves_mm": 2500,
    }
    assert benchmark.roof_surface(project([wing])) == ("wings", None)


def test_edge_distance_and_area():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert benchmark._area(square) == 100
    assert benchmark._edge_distance(5, 2, square) == 2
    assert math.isclose(benchmark._edge_distance(-3, -4, square), 5)


def test_a_profile_roof_reads_through_its_knees():
    """A hip cut flat 3 m over the eave, 45° below the knee."""
    roof = {
        "kind": "roof",
        "id": "roof",
        "storey": "floor_1",
        "roof_type": "outline",
        "outline": [[0, 0], [20000, 0], [20000, 10000], [0, 10000]],
        "profile": [[3000, 3000]],
        "eaves_mm": 2500,
        "pitch_deg": 0,
        "overhang_mm": 0,
        "length_mm": 1,
        "width_mm": 1,
    }
    kind, surface = benchmark.roof_surface(project([roof]))
    eave = 10 + (3000 + 2500) / 1000
    assert kind == "profile"
    assert surface(700010, 6100001) == pytest.approx(eave + 1)
    assert surface(700010, 6100005) == pytest.approx(eave + 3)  # flat on top
