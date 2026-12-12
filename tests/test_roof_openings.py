"""Revit's roof openings, vertical and by face (models.RoofOpening, placing.roof_opened)."""

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Project

ROOF = {"kind": "roof", "id": "r", "storey": "g", "origin": [0, 0], "length_mm": 8000,
        "width_mm": 6000, "eaves_mm": 3000, "pitch_deg": 35}  # fmt: skip
SQUARE = [(3000, 1000), (3800, 1000), (3800, 1800), (3000, 1800)]


def project(*elements):
    return Project.model_validate({
        "id": "p", "name": "Roof", "elements": list(elements),
        "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
    })  # fmt: skip


def test_an_opening_is_cut_vertical_or_by_face_inside_the_roof():
    record = placing.roof_opened(ROOF, SQUARE)
    assert record["openings"] == [{"outline": [[3000.0, 1000.0], [3800.0, 1000.0],
                                               [3800.0, 1800.0], [3000.0, 1800.0]],
                                   "cut": "vertical"}]  # fmt: skip
    record = placing.roof_opened(record, [*SQUARE, SQUARE[0]], "face")  # a closed ring too
    assert [o["cut"] for o in record["openings"]] == ["vertical", "face"]
    project(record)
    with pytest.raises(ValueError, match="runs off roof r"):
        placing.roof_opened(ROOF, [(7500, 100), (8500, 100), (8500, 900)])
    with pytest.raises(ValueError, match="vertical or by face"):
        placing.roof_opened(ROOF, SQUARE, "slanted")
    with pytest.raises(ValueError, match="not a roof"):
        placing.roof_opened({**ROOF, "kind": "slab"}, SQUARE)


def test_older_roofs_read_unchanged_and_openings_are_simple_polygons():
    plain = project(ROOF).model_dump(mode="json")["elements"][0]
    assert "openings" not in plain
    bow = [(3000, 1000), (3800, 1800), (3800, 1000), (3000, 1800)]
    with pytest.raises(ValidationError):
        project({**ROOF, "openings": [{"outline": bow}]})


def test_the_service_cuts_and_takes_away_openings(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project(ROOF))
    assert service.cut_roof_opening("p", 0, "r", SQUARE, "face")["openings"] == 1
    assert service.cut_roof_opening("p", 1, "r", remove=1)["openings"] == 0
    saved = service.workspace.load("p").model_dump(mode="json")["elements"][0]
    assert "openings" not in saved
    with pytest.raises(ValueError, match="no opening 1"):
        service.cut_roof_opening("p", 2, "r", remove=1)
    with pytest.raises(ValueError, match="no roof"):
        service.cut_roof_opening("p", 2, "nope", SQUARE)
