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


def test_a_roof_by_extrusion_takes_a_vertical_opening_as_a_void_it_is_cut_by(tmp_path):
    """Revit's Vertical Opening in a Roof by Extrusion: a void over the outline, through the
    roof's whole height, that the roof names in trim_by; removed again by number. Off the roof
    or by face is refused."""
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    service.add_extruded_roof("p", 0, "g", (0, 0), (8000, 0), 3000, "gable", 6000, 1500)
    roof = service.workspace.load("p").model_dump(mode="json")["elements"][0]
    assert placing.extruded_roof_footprint(roof) == [(0, -3000), (8000, -3000), (8000, 3000),
                                                     (0, 3000)]  # fmt: skip
    hole = [(3000, 500), (4000, 500), (4000, 1500), (3000, 1500)]
    result = service.cut_roof_opening("p", 1, roof["id"], hole)
    assert result["openings"] == 1
    elements = {e["id"]: e for e in service.workspace.load("p").model_dump(mode="json")["elements"]}
    (void_id,) = elements[roof["id"]]["trim_by"]
    void = elements[void_id]
    assert void["void"] and void["name"] == "Roof opening"
    assert void["base_mm"] == 3000 - 200 - 10 and void["height_mm"] == 1500 + 200 + 20
    with pytest.raises(ValueError, match="runs off roof"):
        service.cut_roof_opening("p", 2, roof["id"], [(7000, 0), (9000, 0), (9000, 500)])
    with pytest.raises(ValueError, match="vertical or by face"):
        placing.extruded_roof_opened(PROJECT, roof, hole, cut="slanted")
    result = service.cut_roof_opening("p", 2, roof["id"], remove=1)
    assert result["openings"] == 0
    after = {e["id"]: e for e in service.workspace.load("p").model_dump(mode="json")["elements"]}
    assert void_id not in after and after[roof["id"]]["trim_by"] == []


def test_a_by_face_opening_is_cut_square_to_the_slope_under_it():
    """Revit's Opening by Face in a Roof by Extrusion: on the gable's south slope (rising 1 in 2
    northward), the void is a prism along the slope's normal (south by half of each mm up),
    each corner's edge meeting the roof's top over that plan corner."""
    line = placing.roof_line("gable", 6000, 1500)
    roof = placing.extruded_roof(PROJECT, "g", (0, 0), (8000, 0), line, 3000, 200)
    # Across is to the left of start -> end (+y); the south slope runs y -3000..0, rising 0.5.
    hole = [(3000, -2000), (4000, -2000), (4000, -1000), (3000, -1000)]
    void, cut = placing.extruded_roof_opened(PROJECT, roof, hole, cut="face")
    assert void["shape"] == "blend" and void["void"] and cut["trim_by"] == [void["id"]]
    height = void["height_mm"]
    for (x, y), a, b in zip(hole, void["outline"], void["top_outline"], strict=True):
        assert b[1] - a[1] == pytest.approx(-0.5 * height, abs=0.2) and b[0] == a[0] == x
        # Along its edge, at the roof's top over the corner (3000 + (y + 3000) / 2) it is there.
        on_top = 3000 + (y + 3000) / 2
        t = (on_top - void["base_mm"]) / height
        assert a[1] + (b[1] - a[1]) * t == pytest.approx(y, abs=0.2)
    Project.model_validate({**PROJECT, "elements": [cut, void]})
