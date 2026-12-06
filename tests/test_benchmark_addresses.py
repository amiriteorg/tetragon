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


def test_osm_heights_follow_the_extruders_rules():
    assert benchmark.osm_height({"height": "12.5 m"}) == (12.5, "height")
    assert benchmark.osm_height({"building:levels": "4", "roof:height": "2"}) == (14.0, "levels")
    assert benchmark.osm_height({"height": "tall", "building:levels": "2"}) == (6.0, "levels")
    assert benchmark.osm_height({"building": "yes"}) is None


def test_an_outline_matches_the_osm_building_over_its_middle():
    # An L whose vertex centroid is its inner corner: the point deepest inside among the
    # halfway points to its corners lies in the corner square, under the first OSM building.
    ell = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
    osm = [
        ([(-1, -1), (21, -1), (21, 11), (-1, 11)], {"height": "9"}),
        ([(30, 30), (40, 30), (40, 40)], {"height": "30"}),
    ]
    assert benchmark.osm_match(ell, osm) == (9.0, "height")
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    unknown = [([(-1, -1), (11, -1), (11, 11), (-1, 11)], {})]
    assert benchmark.osm_match(square, unknown) == (None, "none")
    assert benchmark.osm_match(square, osm[1:]) is None


def test_a_multipolygons_outer_ways_join_into_rings():
    def way(*points):
        return [{"lat": lat, "lon": lon} for lat, lon in points]

    # A block's outline in three ways, one of them drawn backwards, and a stray open way.
    rings = benchmark._joined(
        [way((0, 0), (0, 1)), way((1, 1), (0, 1)), way((1, 1), (1, 0), (0, 0)), way((5, 5), (6, 6))]
    )
    assert len(rings) == 1
    assert [(p["lat"], p["lon"]) for p in rings[0]] == [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]


def test_a_stepped_project_reads_its_roofs_and_its_roofless_parts_tops():
    """Two storeys over a 20 x 10 m ground floor whose eastern half stops at the first: the
    tall half has a flat roof 0.5 m over its top storey, the low half none."""
    whole = [[0, 0], [20000, 0], [20000, 10000], [0, 10000]]
    half = [[0, 0], [10000, 0], [10000, 10000], [0, 10000]]

    def slab(storey, outline):
        return {"kind": "slab", "id": f"{storey}_slab", "storey": storey, "outline": outline,
                "thickness_mm": 200, "base_mm": -200}  # fmt: skip

    roof = {
        "kind": "roof", "id": "roof", "storey": "floor_1", "roof_type": "outline",
        "outline": half, "eaves_mm": 3500, "pitch_deg": 0, "overhang_mm": 0,
        "length_mm": 1, "width_mm": 1,
    }  # fmt: skip
    kind, surface = benchmark.roof_surface(
        project([slab("ground", whole), slab("floor_1", half), roof])
    )
    assert kind == "parts"
    assert surface(700005, 6100005) == pytest.approx(10 + 6.5)  # on the roof
    assert surface(700015, 6100005) == pytest.approx(10 + 3)  # the low half's top
    assert surface(700030, 6100005) is None
