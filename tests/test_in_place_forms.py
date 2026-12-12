"""Revit's Model In-Place, an Extrusion (models.Form, placing.in_place_form)."""

import pytest

from tetragon import model_joins, placing
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
WALL = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "height_mm": 3000, "thickness_mm": 300}  # fmt: skip
PROJECT = {"id": "p", "name": "P", "storeys": STOREYS, "elements": [WALL]}
PLINTH = [(0, -500), (6000, -500), (6000, -150), (0, -150), (0, -500)]


def test_an_in_place_form_extrudes_its_outline():
    form = placing.in_place_form(PROJECT, "g", PLINTH, 450, material="Granite plinth")
    assert form == {"kind": "form", "id": "form_1", "storey": "g", "name": "Model In-Place",
                    "material": "Granite plinth",
                    "outline": [[0, -500], [6000, -500], [6000, -150], [0, -150]],
                    "base_mm": 0.0, "height_mm": 450.0}  # fmt: skip
    Project.model_validate({**PROJECT, "elements": [WALL, form]})


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"outline": [(0, 0), (1000, 0)]}, "at least 3"),
        ({"outline": [(0, 0), (1000, 1000), (1000, 0), (0, 1000)]}, "positive area"),
        ({"height_mm": 0}, "greater than 0"),
        ({"storey_id": "nope"}, "no level nope"),
    ],
)
def test_a_form_is_refused_where_it_cant_be(kwargs, message):
    args = {"storey_id": "g", "outline": PLINTH, "height_mm": 450, **kwargs}
    with pytest.raises(ValueError, match=message):
        placing.in_place_form(PROJECT, **args)


def test_a_form_joins_and_moves_as_other_elements():
    form = placing.in_place_form(PROJECT, "g", PLINTH, 450)
    elements = [WALL, form]
    joined = model_joins.joined(elements, "w", form["id"])
    assert next(r for r in joined if r["id"] == form["id"])["trim_by"] == ["w"]
    # Move, Rotate and Mirror take its outline with them, as a floor's.
    assert placing.moved(form, 100, 200)["outline"][0] == [100, -300]
    turned = placing.rotated_all([form], [form["id"]], (0, 0), 90)[0]
    assert turned["outline"][0] == pytest.approx([500, 0])
    mirrored = placing.mirrored_all([form], [form["id"]], (0, 0), (0, 1), copy=False)[0]
    assert sorted(map(tuple, mirrored["outline"])) == sorted((-x, y) for x, y in form["outline"])
    assert "openings" not in mirrored


def test_a_void_form_cuts_what_it_meets_on_its_level():
    """An in-place void (models.Form.void): placing.void_cuts adds it to the trim_by of the
    joinable elements of its level whose plan extent and height it meets, not others."""
    floor = {"id": "f", "kind": "slab", "storey": "g", "thickness_mm": 200,
             "outline": [[0, -3000], [6000, -3000], [6000, 3000], [0, 3000]]}  # fmt: skip
    far = {**WALL, "id": "far", "start": [0, 9000], "end": [6000, 9000]}
    data = {**PROJECT, "elements": [WALL, floor, far]}
    # A niche 1000 wide in the wall's exterior face, 1200 up from 600.
    niche = [(2500, -200), (3500, -200), (3500, 0), (2500, 0)]
    void = placing.in_place_form(data, "g", niche, 1200, base_mm=600, void=True)
    assert void["void"] and void["name"] == "Model In-Place void"
    cut = placing.void_cuts(data, void)
    assert [r["id"] for r in cut] == ["w"] and cut[0]["trim_by"] == [void["id"]]
    Project.model_validate({**data, "elements": [*cut, far, void]})
    # Into the floor (0 to 200 above its level) a void from -100 up 300 cuts it.
    sump = placing.in_place_form(data, "g", [(1000, 1000), (1600, 1000), (1600, 1600),
                                             (1000, 1600)], 300, base_mm=-100, void=True)  # fmt: skip
    assert [r["id"] for r in placing.void_cuts(data, sump)] == ["f"]
    # Above the wall's top it meets nothing.
    high = placing.in_place_form(data, "g", niche, 500, base_mm=3500, void=True)
    assert placing.void_cuts(data, high) == []


def test_a_blend_lofts_to_its_top_and_a_revolve_turns_its_profile():
    """Revit's Blend and Revolve (placing.in_place_blend, in_place_revolution)."""
    base = [(0, 0), (1000, 0), (1000, 1000), (0, 1000)]
    top = [(250, 250), (750, 250), (750, 750), (250, 750)]
    blend = placing.in_place_blend(PROJECT, "g", base, top, 2000)
    assert blend["shape"] == "blend" and blend["top_outline"][0] == [250, 250]
    Project.model_validate({**PROJECT, "elements": [WALL, blend]})
    with pytest.raises(ValueError, match="as many corners"):
        placing.in_place_blend(PROJECT, "g", base, top[:3], 2000)
    dome = placing.in_place_revolution(PROJECT, "g", (3000, 3000),
                                       [(0, 0), (500, 0), (400, 300), (0, 600)])  # fmt: skip
    assert dome["shape"] == "revolution" and dome["axis"] == [3000, 3000]
    assert dome["height_mm"] == 600 and dome["outline"][0] == [2500, 2500]
    Project.model_validate({**PROJECT, "elements": [WALL, dome]})
    with pytest.raises(ValueError, match="radius 0 or more"):
        placing.in_place_revolution(PROJECT, "g", (0, 0), [(-10, 0), (500, 0), (0, 600)])
    # Move, Rotate and Mirror carry a blend's top and a revolution's axis.
    assert placing.moved(blend, 100, 0)["top_outline"][0] == [350, 250]
    assert placing.moved(dome, 0, 100)["axis"] == [3000, 3100]
    turned = placing.rotated_all([dome], [dome["id"]], (0, 0), 90)[0]
    assert turned["axis"] == pytest.approx([-3000, 3000])
    mirrored = placing.mirrored_all([blend], [blend["id"]], (0, 0), (0, 1), copy=False)[0]
    Project.model_validate({**PROJECT, "elements": [WALL, mirrored]})
    assert len(mirrored["top_outline"]) == 4


def test_the_service_makes_a_revolve_without_an_outline(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    result = service.add_in_place_form("p", 0, "g", profile=[[0, 0], [300, 0], [0, 900]],
                                       axis=[1000, 1000])  # fmt: skip
    assert result["added"] == ["form_1"]
    with pytest.raises(ValueError, match="outline"):
        service.add_in_place_form("p", 1, "g")


def test_a_revolve_clicked_in_plan_takes_a_dome_cone_or_cylinder_profile():
    """The workbench's Revolve (axis, then radius, in plan) turns the Options Bar's Profile:
    a dome (a quarter ellipse as wide as the radius and as high as the height), a cone or a
    cylinder, each a valid in-place revolution."""
    from tetragon.models import Form
    from tetragon.placing import in_place_revolution, revolve_profile

    assert revolve_profile("cone", 1500, 2000) == [[0.0, 0.0], [1500.0, 0.0], [0.0, 2000.0]]
    assert revolve_profile("cylinder", 600, 900) == [[0.0, 0.0], [600.0, 0.0], [600.0, 900.0],
                                                     [0.0, 900.0]]  # fmt: skip
    dome = revolve_profile("dome", 3000, 2000)
    assert dome[0] == [0.0, 0.0] and dome[1] == [3000.0, 0.0] and dome[-1] == [0.0, 2000.0]
    assert len(dome) == 8 and all(
        abs((r / 3000) ** 2 + (h / 2000) ** 2 - 1) < 1e-3 for r, h in dome[1:-1]
    )
    data = {"id": "p", "name": "R", "elements": [],
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]}  # fmt: skip
    for kind in ("dome", "cone", "cylinder"):
        record = in_place_revolution(data, "g", (1000, 1000), revolve_profile(kind, 1200, 900))
        Form.model_validate(record)
    for args, message in ((("dome", 0, 900), "reaches out"), (("bowl", 900, 900), "one of")):
        with pytest.raises(ValueError, match=message):
            revolve_profile(*args)


def test_a_revolve_sketched_in_an_elevation_turns_its_profile_about_its_axis():
    """A Revolve sketched in a section or elevation (placing.section_revolve): its axis
    clicked across the view, its profile's corners on one side of it as (across, height); the
    axis stands on the view's plane at its position, the profile is [radius, height above
    the level]. Its corners on both sides of the axis are refused."""
    from tetragon.models import Form
    from tetragon.placing import in_place_revolution, section_revolve

    # An elevation looking north (along +y) at y 5000: across the view is model x.
    elevation = {"id": "e", "title": "South", "kind": "elevation", "axis": "y",
                 "position_mm": 5000, "direction": -1}  # fmt: skip
    points = [(2000, 3000), (3500, 3000), (3500, 4200), (2000, 6000)]
    axis, profile = section_revolve(elevation, 3000, 2000, points)
    assert axis == (2000.0, 5000.0)
    assert profile == [[0.0, 0.0], [1500.0, 0.0], [1500.0, 1200.0], [0.0, 3000.0]]
    data = {"id": "p", "name": "R", "elements": [],
            "storeys": [{"id": "u", "name": "U", "elevation_mm": 3000, "height_mm": 3000}]}  # fmt: skip
    Form.model_validate(in_place_revolution(data, "u", axis, profile))
    # Sketched left of its axis: the same profile, mirrored.
    _, left = section_revolve(elevation, 3000, 2000, [(2000, 3000), (500, 3000), (2000, 6000)])
    assert left == [[0.0, 0.0], [1500.0, 0.0], [0.0, 3000.0]]
    with pytest.raises(ValueError, match="one side of its axis"):
        section_revolve(elevation, 3000, 2000, [(1000, 3000), (3000, 3000), (2000, 6000)])
    with pytest.raises(ValueError, match="three points"):
        section_revolve(elevation, 3000, 2000, [(2000, 3000), (3000, 3000)])
