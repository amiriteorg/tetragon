"""Revit's Wall Opening (models.WallCut, placing.wall_cut): a hole through a wall."""

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Project

WALL = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "height_mm": 3000, "thickness_mm": 300}  # fmt: skip


def test_two_points_on_the_wall_cut_the_hole_between_them():
    record = placing.wall_cut(WALL, (4200, 80), (1800, -40), sill_mm=600, height_mm=1500)
    assert record["cuts"] == [{"offset_mm": 1800.0, "width_mm": 2400.0, "sill_mm": 600.0,
                               "height_mm": 1500.0}]  # fmt: skip
    again = placing.wall_cut(record, offset_mm=300, width_mm=900, height_mm=2100)
    assert len(again["cuts"]) == 2
    curved = placing.wall_cut({**WALL, "arc_mm": 1500}, offset_mm=1000, width_mm=1200)
    assert curved["cuts"][0]["offset_mm"] == 1000


def test_a_hole_fits_its_wall():
    with pytest.raises(ValueError, match="past the wall's end"):
        placing.wall_cut(WALL, offset_mm=5500, width_mm=900)
    with pytest.raises(ValueError, match="above the wall"):
        placing.wall_cut(WALL, offset_mm=0, width_mm=900, sill_mm=1500, height_mm=2000)
    with pytest.raises(ValueError, match="100 mm wide"):
        placing.wall_cut(WALL, offset_mm=0, width_mm=50)
    curtain = {**WALL, "thickness_mm": 150, "curtain": {}}
    with pytest.raises(ValueError, match="door panel"):
        placing.wall_cut(curtain, offset_mm=0, width_mm=900)


def test_the_service_cuts_and_takes_away(tmp_path, project_data):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project_data))
    wall = next(e for e in project_data["elements"] if e["kind"] == "wall")
    result = service.cut_wall_opening(project_data["id"], 0, wall["id"], offset_mm=100,
                                      width_mm=600, sill_mm=1500, height_mm=600)  # fmt: skip
    assert result["cuts"] == 1
    result = service.cut_wall_opening(project_data["id"], 1, wall["id"], remove=1)
    assert result["cuts"] == 0
    with pytest.raises(ValueError, match="no opening 1"):
        service.cut_wall_opening(project_data["id"], 2, wall["id"], remove=1)
    with pytest.raises(ValidationError):
        Project.model_validate({**project_data, "elements": [
            {**wall, "cuts": [{"offset_mm": 0, "width_mm": 0, "height_mm": 100}]}]})  # fmt: skip
