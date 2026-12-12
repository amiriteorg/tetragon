"""Revit's Model Text (models.ModelText, placing.model_text)."""

import pytest

from tetragon import placing
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
PROJECT = {"id": "p", "name": "Text", "storeys": STOREYS, "elements": []}


def test_model_text_is_a_record_of_its_letters_and_how_they_stand():
    record = placing.model_text(PROJECT, "g", (1000, 0), " 12A ", 400, base_mm=2200)
    assert record == {"kind": "model_text", "id": "model_text_1", "storey": "g",
                      "text": "12A", "position": [1000.0, 0.0], "base_mm": 2200.0,
                      "height_mm": 400.0, "depth_mm": 20.0, "rotation_deg": 0.0,
                      "orientation": "vertical", "align": "left"}  # fmt: skip
    project = Project.model_validate({**PROJECT, "elements": [record]})
    assert project.elements[0].kind == "model_text"


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"text": "  "}, "letters"),
        ({"text": "x" * 61}, "60"),
        ({"text": "two\nlines"}, "one line"),
        ({"text": "A", "height_mm": 5}, "20"),
        ({"text": "A", "orientation": "slanted"}, "vertical"),
    ],
)
def test_model_text_is_refused_with_the_reason(kwargs, message):
    text = kwargs.pop("text")
    with pytest.raises(ValueError, match=message):
        placing.model_text(PROJECT, "g", (0, 0), text, **kwargs)


def test_the_service_and_its_category(tmp_path):
    from tetragon.config import Settings
    from tetragon.live import CATEGORIES, SINGULAR
    from tetragon.service import Tetragon

    assert CATEGORIES["model_text"] == "Generic Models" and SINGULAR["model_text"] == "Model Text"
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    result = service.add_model_text("p", 0, "g", (0, 0), "Nr. 7", orientation="horizontal",
                                    align="center")  # fmt: skip
    assert result["added"] == ["model_text_1"]
    with pytest.raises(ValueError, match="no level"):
        service.add_model_text("p", 1, "x", (0, 0), "A")
