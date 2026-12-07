import math

import pytest
from pydantic import ValidationError

from tetragon.models import Calibration, Project, Site, validate_polygon


def test_round_trip(project):
    assert Project.model_validate_json(project.model_dump_json()) == project
    assert project.units == "mm"


@pytest.mark.parametrize(
    "field,value",
    [
        ("height_mm", 0),
        ("height_mm", -2),
        ("thickness_mm", math.nan),
        ("thickness_mm", math.inf),
        ("thickness_mm", 1000001),
    ],
)
def test_invalid_dimensions(project_data, field, value):
    project_data["elements"][0][field] = value
    with pytest.raises(ValidationError):
        Project.model_validate(project_data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("host", "missing"),
        ("offset_mm", 5500),
        ("height_mm", 2500),
        ("storey", "missing"),
        ("frame_mm", 700),
        ("columns", 50),
        ("columns", 12),
    ],
)
def test_invalid_openings(project_data, field, value):
    project_data["elements"][1][field] = value
    if field == "columns" and value == 12:
        project_data["elements"][1]["mullion_mm"] = 100
    with pytest.raises(ValidationError):
        Project.model_validate(project_data)


def annotated(project_data, *annotations):
    project_data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural", "annotations": list(annotations)},
    ]  # fmt: skip
    return Project.model_validate(project_data)


def test_a_dimension_is_a_string_of_points_on_one_line_in_order(project_data):
    """Revit's continuous dimension: one string, a segment between each pair of its
    references, all along one line, in order along it."""
    string = {"id": "d", "kind": "dimension", "points": [[0, -600, 0], [1200, -600, 0],
              [2100, -600, 0], [6000, -600, 0]]}  # fmt: skip
    (kept,) = annotated(project_data, string).drawings[0].annotations
    assert len(kept.points) == 4
    for points, error in (
        ([[0, -600, 0], [1200, -500, 0], [6000, -600, 0]], "on one line"),
        ([[0, -600, 0], [2100, -600, 0], [1200, -600, 0], [6000, -600, 0]], "in order"),
        ([[0, -600, 0]], "distinct consecutive points"),
    ):
        with pytest.raises(ValidationError, match=error):
            annotated(project_data, dict(string, points=points))


def test_overlapping_openings(project_data):
    project_data["elements"].append(
        {**project_data["elements"][1], "id": "window2", "offset_mm": 1500}
    )
    with pytest.raises(ValidationError, match="Overlapping"):
        Project.model_validate(project_data)


def test_evidence_requires_known_source(project_data):
    project_data["elements"][0]["evidence"] = {"status": "measured"}
    with pytest.raises(ValidationError, match="requires"):
        Project.model_validate(project_data)
    project_data["elements"][0]["evidence"]["source_ids"] = ["missing"]
    with pytest.raises(ValidationError, match="unknown evidence"):
        Project.model_validate(project_data)


def test_layers_sum(project_data):
    project_data["elements"][0]["layers"] = [{"material": "Brick", "thickness_mm": 110}]
    with pytest.raises(ValidationError, match="sum"):
        Project.model_validate(project_data)


def test_unknown_version_and_fields_rejected(project_data):
    with pytest.raises(ValidationError):
        Project.model_validate({**project_data, "schema_version": 2})
    with pytest.raises(ValidationError):
        Project.model_validate({**project_data, "unit": "metres"})


@pytest.mark.parametrize(
    "points",
    [
        [(0, 0), (10, 10), (0, 10), (10, 0)],
        [(0, 0), (10, 0), (5, 0)],
        [(0, 0), (10, 0), (10, 10), (0, 0)],
        [(0, 0), (10, 0), (5, 0), (5, 10), (0, 10)],
    ],
)
def test_invalid_polygon(points):
    with pytest.raises(ValueError):
        validate_polygon(points)


def test_calibration():
    c = Calibration(start=(0, 0), end=(300, 400), distance_mm=5000)
    assert c.mm_per_unit == 10
    with pytest.raises(ValidationError):
        Calibration(start=(0, 0), end=(0, 0), distance_mm=1000)


def test_georeference_requires_pair():
    with pytest.raises(ValidationError):
        Site(origin_easting_m=724000)


def test_explicit_trimming_is_optional_and_rejects_unknown_or_cyclic_links(project_data):
    from tetragon.models import Project

    old = Project.model_validate(project_data)
    assert old.elements[0].trim_by == []
    project_data["elements"][0]["trim_by"] = ["missing"]
    with pytest.raises(ValueError, match="unknown trimming"):
        Project.model_validate(project_data)
    project_data["elements"][0]["trim_by"] = ["wall"]
    with pytest.raises(ValueError, match="cycle"):
        Project.model_validate(project_data)
    project_data["elements"].append(
        dict(
            kind="slab",
            id="cap",
            storey="ground",
            outline=[[0, 0], [6000, 0], [6000, 500], [0, 500]],
            base_mm=2500,
            thickness_mm=500,
        )
    )
    project_data["elements"][0]["trim_by"] = ["cap"]
    model = Project.model_validate(project_data)
    assert Project.model_validate_json(model.model_dump_json()) == model
