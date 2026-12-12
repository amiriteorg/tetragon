"""Each wing's roof read from the laser scan (Tetragon.wing_roofs_from_dhm): a gabled wing and a
flat one sharing an edge, measured on a synthetic scan; their heights in the project's model
millimetres. The height model and the outlines are stood in."""

import pytest

from tetragon.heights import HeightGrid
from tetragon.models import Project

RES = 0.4
WEST, NORTH = 700000.0, 6200040.0


def grid(height_at, width_m=60.0, height_m=40.0):
    cols, rows = round(width_m / RES), round(height_m / RES)
    values = [height_at(WEST + (c + 0.5) * RES, NORTH - (r + 0.5) * RES)
              for r in range(rows) for c in range(cols)]  # fmt: skip
    return HeightGrid(WEST, NORTH, RES, cols, rows, tuple(values))


def scan(x, y):
    """Ground at 2 m. Wing A (x 10-30, y 10-20 from the west/south edges): a gable, eaves at
    10 m on its long sides, ridge 14 m along y 15. Wing B (x 30-45, y 10-30): flat at 8 m."""
    lx, ly = x - WEST, y - (NORTH - 40)
    if 10 <= lx < 30 and 10 <= ly < 20:
        return 10.0 + 4.0 * (1 - abs(ly - 15) / 5)
    if 30 <= lx < 45 and 10 <= ly < 30:
        return 8.0
    return 2.0


def ring(x0, y0, x1, y1):
    s = NORTH - 40
    return [[WEST + x0, s + y0], [WEST + x1, s + y0], [WEST + x1, s + y1], [WEST + x0, s + y1]]


@pytest.fixture
def service(tmp_path, monkeypatch):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    surface, terrain = grid(scan), grid(lambda x, y: 2.0)
    monkeypatch.setattr(service.data, "elevation_grid", lambda bbox, model: {
        "grid": surface if model == "surface" else terrain, "provenance": {"model": model}})  # fmt: skip
    monkeypatch.setattr(service.data, "building_outlines", lambda bbox, limit=500: {
        "features": [{"id": "a", "ring": ring(10, 10, 45, 30)}]})  # fmt: skip
    return service


def test_each_wing_is_measured_on_its_own_with_the_other_as_its_neighbour(service):
    found = service.wing_roofs_from_dhm([{"name": "A", "ring": ring(10, 10, 30, 20)},
                                         {"name": "B", "ring": ring(30, 10, 45, 30)}])  # fmt: skip
    a, b = found["wings"]
    assert a["name"] == "A" and a["ground_z"] == 2.0
    # Cells 0.4 m wide on a slope falling 0.8 m a metre: the ridge reads within a cell's fall.
    assert a["ridge_z"] == pytest.approx(14, abs=0.4)
    assert a["eave_z"] == pytest.approx(10, abs=0.6)
    assert a["pitch_deg"] == pytest.approx(38.7, abs=4)  # rising 4 m over 5 m
    assert b["roof_form"] == "flat" and b["roof_top_z"] == pytest.approx(8, abs=0.05)
    assert found["provenance"] == {"surface": {"model": "surface"}, "terrain": {"model": "terrain"}}


def test_in_a_project_the_rings_and_heights_are_its_millimetres(service):
    site = {"origin_easting_m": WEST, "origin_northing_m": NORTH - 40, "origin_elevation_m": 2.0,
            "north_angle_deg": 0.0}  # fmt: skip
    service.workspace.save(Project.model_validate({"id": "p", "name": "P", "site": site}))
    found = service.wing_roofs_from_dhm(
        [{"name": "A", "ring": [[10000, 10000], [30000, 10000], [30000, 20000], [10000, 20000]]}],
        project_id="p",
    )
    (a,) = found["wings"]
    assert a["model"]["ground_mm"] == 0
    assert a["model"]["ridge_mm"] == pytest.approx(12000, abs=400)  # as the ridge above
    with pytest.raises(ValueError, match="at least 3 points"):
        service.wing_roofs_from_dhm([{"name": "x", "ring": [[0, 0], [1, 1]]}])
