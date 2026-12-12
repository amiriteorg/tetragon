"""Revit's Wall Reveal, horizontal and vertical (models.WallReveal, placing.wall_revealed)."""

import math

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Project

WALL = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "height_mm": 3000, "thickness_mm": 300}  # fmt: skip


def test_a_reveal_grooves_a_face_at_its_height():
    record = placing.wall_revealed(WALL, 1000, 25, 15)
    assert record["reveals"] == [{"z_mm": 1000.0, "height_mm": 25.0, "depth_mm": 15.0,
                                  "side": "exterior"}]  # fmt: skip
    two = placing.wall_revealed(record, 2000, side="interior")
    assert [r["side"] for r in two["reveals"]] == ["exterior", "interior"]


def test_a_reveal_fits_its_wall():
    with pytest.raises(ValueError, match="above the wall"):
        placing.wall_revealed(WALL, 2990, 20)
    with pytest.raises(ValueError, match="half the wall"):
        placing.wall_revealed(WALL, 1000, 20, 150)
    with pytest.raises(ValueError, match="straight basic walls"):
        placing.wall_revealed({**WALL, "arc_mm": 1000}, 1000)
    with pytest.raises(ValueError, match="w: "):
        placing.wall_revealed(WALL, 1000, 0)


def test_the_service_cuts_several_and_takes_them_away(tmp_path, project_data):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project_data))
    walls = [e["id"] for e in project_data["elements"] if e["kind"] == "wall"]
    result = service.add_wall_reveal(project_data["id"], 0, walls, 900, 20, 15)
    assert result["walls"] == walls
    result = service.add_wall_reveal(project_data["id"], 1, walls, 0, remove=True)
    saved = service.workspace.load(project_data["id"]).model_dump(mode="json")
    assert not any(e.get("reveals") for e in saved["elements"])
    with pytest.raises(ValueError, match="No walls"):
        service.add_wall_reveal(project_data["id"], 2, ["nope"], 900)
    with pytest.raises(ValidationError):
        Project.model_validate({**project_data, "elements": [
            {**project_data["elements"][0], "reveals": [{"z_mm": 0, "height_mm": 0}]}]})  # fmt: skip


def test_a_vertical_reveal_stands_at_its_offset_and_fits_its_wall():
    record = placing.wall_revealed(WALL, 0, 30, 15, direction="vertical", offset_mm=2000,
                                   profile="v")  # fmt: skip
    assert record["reveals"] == [{"z_mm": 0.0, "height_mm": 30.0, "depth_mm": 15.0,
                                  "side": "exterior", "direction": "vertical",
                                  "offset_mm": 2000.0, "profile": "v"}]  # fmt: skip
    with pytest.raises(ValueError, match="past the wall's end"):
        placing.wall_revealed(WALL, 0, 30, direction="vertical", offset_mm=5990)
    with pytest.raises(ValueError, match="starts above the wall"):
        placing.wall_revealed(WALL, 3000, 30, direction="vertical", offset_mm=100)
    with pytest.raises(ValueError, match="stands at its offset"):
        placing.wall_revealed(WALL, 0, 30, direction="vertical")
    with pytest.raises(ValueError, match="stands at its offset"):
        placing.wall_revealed(WALL, 900, 30, offset_mm=100)


def test_older_reveals_read_and_write_unchanged():
    old = {**WALL, "reveals": [{"z_mm": 900, "height_mm": 20, "depth_mm": 15,
                                "side": "exterior"}]}  # fmt: skip
    data = Project.model_validate({
        "id": "p", "name": "P", "elements": [old],
        "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
    }).model_dump(mode="json")  # fmt: skip
    assert data["elements"][0]["reveals"] == [{"z_mm": 900.0, "height_mm": 20.0,
                                               "depth_mm": 15.0, "side": "exterior"}]  # fmt: skip


def test_a_reveals_profile_across_is_rectangular_a_v_or_round():
    from tetragon.placing import reveal_profile

    def area(ring):
        return (
            abs(
                sum(
                    a[0] * b[1] - b[0] * a[1]
                    for a, b in zip(ring, ring[1:] + ring[:1], strict=True)
                )
            )
            / 2
        )

    reveal = {"height_mm": 30, "depth_mm": 15}
    # Each profile a millimetre out past the face, so its cut is clean.
    assert area(reveal_profile(reveal)) == pytest.approx(30 * 16)
    assert area(reveal_profile({**reveal, "profile": "v"})) == pytest.approx(30 * 15 / 2 + 30)
    rounded = area(reveal_profile({**reveal, "profile": "round"}))
    assert rounded == pytest.approx(math.pi * 15 * 15 / 2 + 30, rel=0.01)
