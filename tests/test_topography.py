"""Revit's Toposurface (models.Toposurface, tetragon.topography)."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing, topography
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
PROJECT = {"id": "p", "name": "Site", "storeys": STOREYS, "elements": []}
HILL = [(0, 0, 0), (10000, 0, 500), (10000, 8000, 1500), (0, 8000, 1000), (5000, 4000, 2000)]


def test_points_triangulate_into_a_surface_with_its_outline():
    tris = topography.triangles(HILL)
    assert len(tris) == 4
    assert sorted(topography.outline(tris)) == [(0, 1), (1, 2), (2, 3), (3, 0)]
    # Each triangle anticlockwise in plan.
    for a, b, c in tris:
        (ax, ay, _), (bx, by, _), (cx, cy, _) = HILL[a], HILL[b], HILL[c]
        assert (bx - ax) * (cy - ay) - (by - ay) * (cx - ax) > 0
    assert topography.height_at(HILL, tris, 5000, 4000) == pytest.approx(2000)
    assert topography.height_at(HILL, tris, 20000, 0) is None


def test_a_grid_of_points_is_delaunay():
    grid = [(x * 1000, y * 1000, (x + y) * 100) for x in range(6) for y in range(5)]
    tris = topography.triangles(grid)
    assert len(tris) == 2 * 5 * 4  # two per cell
    area = sum(abs((grid[b][0] - grid[a][0]) * (grid[c][1] - grid[a][1])
                   - (grid[b][1] - grid[a][1]) * (grid[c][0] - grid[a][0])) / 2
               for a, b, c in tris)  # fmt: skip
    assert area == pytest.approx(5000 * 4000)
    # A plane's surface is the plane everywhere.
    assert topography.height_at(grid, tris, 2500, 1500) == pytest.approx(400)


def test_contours_cross_the_surface_at_each_interval():
    tris = topography.triangles(HILL)
    lines = topography.contours(HILL, tris, 500)
    heights = sorted({h for h, _, _ in lines})
    # Through the surveyed points at 500, 1000 and 1500; 2000 only touches the summit.
    assert heights == [500, 1000, 1500]
    for height, a, b in lines:
        for x, y in (a, b):
            assert topography.height_at(HILL, tris, x, y) == pytest.approx(height, abs=1e-6)
    with pytest.raises(ValueError, match="above 0"):
        topography.contours(HILL, tris, 0)


@pytest.mark.parametrize(
    "points, message",
    [
        ([(0, 0, 0), (1000, 0, 0)], "three points"),
        ([(0, 0, 0), (1000, 0, 0), (2000, 0, 0)], "in a line"),
        ([(0, 0, 0), (0, 0, 100), (1000, 1000, 0)], "share a place"),
    ],
)
def test_a_toposurface_is_refused_where_its_points_make_no_surface(points, message):
    with pytest.raises(ValueError, match=message):
        placing.toposurface(PROJECT, "g", points)


def test_placing_saving_and_the_site_plans_contours(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    record = placing.toposurface(PROJECT, "g", HILL, depth_mm=800)
    assert record["id"] == "toposurface_1" and record["depth_mm"] == 800
    Project.model_validate({**PROJECT, "elements": [record]})
    with pytest.raises(ValidationError):
        Project.model_validate({**PROJECT, "elements": [{**record, "points": HILL[:2]}]})
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    assert service.add_toposurface("p", 0, "g", HILL)["added"] == ["toposurface_1"]
    project = service.workspace.load("p").model_dump(mode="json")
    svg = topography.contours_svg(project, lambda p: (p[0] / 100, -p[1] / 100))
    assert svg.count('<path class="contour') == len(
        topography.contours(HILL, topography.triangles(HILL), 500)
    )
    assert 'class="contour index"' not in svg  # 500-1500: no fifth contour (0, 2500, ...)
    assert math.isclose(len(topography.triangles(HILL)), 4)


def test_a_toposurface_renders_as_ground():
    from tetragon.render_mesh import material_role

    record = placing.toposurface(PROJECT, "g", HILL)
    assert material_role(record, 0, 1) == "lawn"


def plane_grid(west, north, size_m, resolution_m, height):
    """A HeightGrid over a square whose height is height(easting, northing), DVR90 m."""
    from tetragon.heights import HeightGrid

    cells = round(size_m / resolution_m)
    values = []
    for row in range(cells):
        for column in range(cells):
            e = west + (column + 0.5) * resolution_m
            n = north - (row + 0.5) * resolution_m
            values.append(height(e, n))
    return HeightGrid(west, north, resolution_m, cells, cells, tuple(values))


def test_terrain_samples_land_in_the_model_by_its_site():
    from tetragon.models import Site

    site = Site(origin_easting_m=700000, origin_northing_m=6200000, origin_elevation_m=10,
                north_angle_deg=0)  # fmt: skip
    # Ground rising 1 m in 10 m eastward from 10 m at the origin; no data east of 700020.
    grid = plane_grid(699950, 6200050, 100, 0.4,
                      lambda e, n: None if e > 700020 else 10 + (e - 700000) * 0.1)  # fmt: skip
    points = topography.sampled_points(site, grid.at, (-10000, -10000, 30000, 10000), 5000,
                                       base_mm=500)  # fmt: skip
    by_place = {(x, y): z for x, y, z in points}
    # 10 m DVR90 is the origin's height; the level is 500 above it.
    assert by_place[(0, 0)] == pytest.approx(-500, abs=50)
    assert by_place[(15000, 0)] == pytest.approx(1000, abs=50)  # 11.5 m, 1.5 m up the slope
    assert (25000, 0) not in by_place  # no data there
    with pytest.raises(ValueError, match="at most 2000"):
        topography.sampled_points(site, grid.at, (0, 0, 100000, 100000), 1000)


def test_the_survey_box_surrounds_the_project_and_the_service_imports_the_dhm(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    walls = [{"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [8000, 0],
              "height_mm": 3000}]  # fmt: skip
    assert topography.survey_box(walls, 20000) == (-20000, -20000, 28000, 20000)
    data = {**PROJECT, "elements": walls,
            "site": {"origin_easting_m": 700000, "origin_northing_m": 6200000,
                     "origin_elevation_m": 10}}  # fmt: skip
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(data))
    asked = {}

    def elevation_grid(bbox, model="surface", resolution_m=0.4):
        asked.update(bbox=bbox, model=model, resolution_m=resolution_m)
        grid = plane_grid(699970, 6200030, 60, 1.0, lambda e, n: 10 + (n - 6200000) * 0.05)
        return {"grid": grid, "provenance": {
            "provider": "Datafordeler Danmarks Højdemodel", "dataset": "dhm_terraen",
            "height_datum": "DVR90", "retrieved_at": "2026-12-10T10:00:00+00:00"}}  # fmt: skip

    service.data.elevation_grid = elevation_grid
    result = service.toposurface_from_dhm("p", 0, "g", margin_m=10, spacing_m=4)
    assert asked["model"] == "terrain" and asked["resolution_m"] == 2.0
    assert asked["bbox"][0] < 699990 and asked["bbox"][2] > 700018
    saved = service.workspace.load("p").model_dump(mode="json")
    topo = next(e for e in saved["elements"] if e["kind"] == "toposurface")
    assert result["points"] == len(topo["points"]) > 20
    # 5 cm a metre up the northing: 10 m north of the origin, half a metre up.
    by_place = {(x, y): z for x, y, z in topo["points"]}
    assert by_place[(-10000, 10000)] == pytest.approx(500, abs=60)
    assert topo["evidence"]["status"] == "estimated"
    assert "dhm_terraen" in topo["evidence"]["note"]
    with pytest.raises(ValueError, match="0.4 to 10 m"):
        service.toposurface_from_dhm("p", 1, "g", spacing_m=20)
