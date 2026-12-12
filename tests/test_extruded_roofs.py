"""Revit's Roof by Extrusion (placing.roof_line, placing.extruded_roof): a section run along a
line, built as a sweep."""

import math

import pytest

from tetragon import placing
from tetragon.models import Project
from tetragon.render_mesh import material_role

PROJECT = {"id": "p", "name": "P",
           "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
           "elements": []}  # fmt: skip


@pytest.mark.parametrize("shape", placing.EXTRUDED_ROOF_SHAPES)
def test_each_shape_runs_from_eave_to_eave(shape):
    line = placing.roof_line(shape, 6000, 1500)
    assert line[0] == pytest.approx((-3000, 0), abs=1e-6)
    assert max(u for _, u in line) == pytest.approx(1500)
    assert all(b[0] > a[0] for a, b in zip(line, line[1:], strict=False))


def test_a_barrel_is_an_arc_through_both_eaves_and_its_crown():
    line = placing.roof_line("barrel", 6000, 1500)
    radius = (3000**2 + 1500**2) / 3000  # 3750
    centre = (0, 1500 - radius)
    assert all(math.dist(p, centre) == pytest.approx(radius) for p in line)


def test_the_roof_is_its_line_closed_down_by_its_thickness_run_at_the_eaves():
    line = placing.roof_line("gable", 6000, 1500)
    record = placing.extruded_roof(PROJECT, "g", (0, 0), (10000, 0), line, 3000, 250)
    assert record["kind"] == "sweep" and record["name"] == "Roof by Extrusion"
    assert record["path"] == [[0.0, 0.0, 3000.0], [10000.0, 0.0, 3000.0]]
    assert record["profile"][:3] == [[-3000, 0], [0, 1500], [3000, 0]]
    assert record["profile"][3:] == [[3000, -250], [0, 1250], [-3000, -250]]
    Project.model_validate({**PROJECT, "elements": [record]})
    assert material_role(record, 0, 1) == "zinc"
    with pytest.raises(ValueError, match="runs across"):
        placing.extruded_roof(PROJECT, "g", (0, 0), (10000, 0), [(0, 0), (-100, 50)], 3000)
    with pytest.raises(ValueError, match="300 mm or more"):
        placing.extruded_roof(PROJECT, "g", (0, 0), (100, 0), line, 3000)
    with pytest.raises(ValueError, match="one of barrel"):
        placing.roof_line("dome", 6000, 1500)


def test_the_service_adds_a_shape_or_a_line(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    result = service.add_extruded_roof("p", 0, "g", (0, 0), (8000, 0), 3000, "shed", 5000, 800)
    assert result["added"] == ["roof_extrusion_1"]
    result = service.add_extruded_roof("p", 1, "g", (0, 9000), (8000, 9000), 3000,
                                       line=[(-2000, 0), (0, 600), (2000, 200)])  # fmt: skip
    assert result["added"] == ["roof_extrusion_2"]
    with pytest.raises(ValueError, match="span_mm and rise_mm"):
        service.add_extruded_roof("p", 2, "g", (0, 0), (8000, 0), 3000, "barrel")
