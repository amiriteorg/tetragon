"""Revit's Area Plan drawn: a floor plan in the Gross Building scheme shows its level's areas,
their boundaries and a tag in each, on its sheet and live (tetragon.areas)."""

import re

import pytest

from tetragon import areas, properties
from tetragon.models import Project


def ring(points, storey="g", prefix="w", reverse=False):
    """300 mm exterior walls round `points`, end to end."""
    points = points[::-1] if reverse else points
    return [
        {"kind": "wall", "id": f"{prefix}{i}", "storey": storey, "start": list(a), "end": list(b),
         "thickness_mm": 300, "height_mm": 2800, "role": "exterior"}
        for i, (a, b) in enumerate(zip(points, [*points[1:], points[0]], strict=True))
    ]  # fmt: skip


BLOCK = [(0, 0), (20000, 0), (20000, 20000), (0, 20000)]
YARD = [(5000, 5000), (15000, 5000), (15000, 15000), (5000, 15000)]
PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "detail": "architectural", "area_scheme": "gross"}  # fmt: skip


def project(walls, storeys=None):
    return {
        "storeys": storeys or [{"id": "g", "name": "Ground", "elevation_mm": 0}],
        "elements": walls,
    }


def test_an_area_plan_draws_its_levels_boundaries_and_tags_each_area_less_its_courtyards():
    walls = ring(BLOCK, prefix="o") + ring(YARD, prefix="y", reverse=True)
    shown = areas.area_plan(project(walls), PLAN)
    assert shown["scheme"] == "gross" and shown["type"] == "Gross Building Area"
    assert len(shown["boundaries"]) == 2  # the outline, then the courtyard
    (tag,) = shown["tags"]
    assert tag["area_m2"] == pytest.approx(20.3**2 - 9.7**2)
    assert tag["lines"] == ["Gross Building Area", f"{20.3**2 - 9.7**2:.2f} m²"]
    # The centroid lies in the courtyard: the tag stands in the ring of floor round it.
    x, y = tag["point"]
    assert not (4850 <= x <= 15150 and 4850 <= y <= 15150)
    assert -150 <= x <= 20150 and -150 <= y <= 20150
    # The same area the Area Schedule lists.
    assert tag["area_m2"] == areas.gross_areas(project(walls))[0]["area_m2"]


def test_a_tag_stands_inside_its_area_clear_of_its_edges():
    u_shape = [(0, 0), (9000, 0), (9000, 9000), (6000, 9000), (6000, 3000), (3000, 3000),
               (3000, 9000), (0, 9000)]  # fmt: skip
    x, y = areas.tag_point(u_shape)
    assert areas.inside((x, y), u_shape)  # the centroid (4500, 3600) lies in the U's gap
    square = [(0, 0), (4000, 0), (4000, 4000), (0, 4000)]
    assert areas.tag_point(square) == pytest.approx((2000, 2000))


def test_each_plan_shows_the_level_it_cuts_and_none_without_a_scheme():
    storeys = [{"id": "g", "name": "Ground", "elevation_mm": 0},
               {"id": "first", "name": "1st floor", "elevation_mm": 3000}]  # fmt: skip
    walls = ring(BLOCK, prefix="g") + ring(BLOCK[:3], storey="first", prefix="f")
    data = project(walls, storeys)
    assert areas.area_plan(data, dict(PLAN, area_scheme=None)) is None
    assert areas.area_plan(data, PLAN)["tags"][0]["area_m2"] == pytest.approx(20.3**2)
    upstairs = areas.area_plan(data, dict(PLAN, position_mm=4200))  # a triangle there
    assert upstairs["tags"][0]["area_m2"] == pytest.approx(areas.gross_areas(data)[1]["area_m2"])
    # A level whose walls close no loop: no area, and its sheet says so.
    garden = [{"kind": "wall", "id": "garden", "storey": "g", "start": [0, 0], "end": [9000, 0],
               "thickness_mm": 240, "height_mm": 1800, "role": "exterior"}]  # fmt: skip
    shown = areas.area_plan(project(garden), PLAN)
    assert shown["tags"] == [] and shown["boundaries"] == [] and shown["loose"] == ["garden"]
    svg = areas.plan_svg(shown, lambda x, y: (x, y), (100, 100))
    assert "not measured: no exterior walls close a loop" in svg and "<path" not in svg


def test_a_sheet_prints_the_boundaries_violet_and_the_tags_on_their_areas():
    shown = areas.area_plan(project(ring(BLOCK)), PLAN)

    def paper(x, y):  # 1:100, y down the sheet
        return (50 + x / 100, 250 - y / 100)

    svg = areas.plan_svg(shown, paper)
    assert svg.startswith('<g class="area-plan" data-scheme="gross">')
    (d,) = re.findall(r'class="area-boundary" d="([^"]*)"', svg)
    assert d.startswith("M 48.500,251.500 L") and d.endswith(" Z")  # the outer faces
    assert f'stroke="{areas.BOUNDARY_COLOR}"' in svg
    texts = re.findall(r'<text class="area-tag" x="([^"]*)" y="([^"]*)"[^>]*>([^<]*)</text>', svg)
    assert [t[2] for t in texts] == ["Gross Building Area", f"{20.3**2:.2f} m²"]
    assert {t[0] for t in texts} == {"150.000"}  # centred on the area's middle
    # Cut by a crop region, the boundaries are open runs.
    assert " Z" not in areas.plan_svg(dict(shown, boundaries=[[(0, 0), (1, 0)]]), paper,
                                      closed=False)  # fmt: skip


def test_a_floor_plans_area_scheme_is_set_in_its_properties(project_data):
    section = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 0,
               "detail": "architectural"}  # fmt: skip
    project_data["drawings"] = [PLAN, section]
    data = Project.model_validate(project_data).model_dump(mode="json")
    assert data["drawings"][0]["area_scheme"] == "gross" and "area_scheme" not in data[
        "drawings"][1]  # fmt: skip
    for bad in (dict(section, area_scheme="gross"), dict(PLAN, detail="outline"),
                dict(PLAN, plan_mode="roof")):  # fmt: skip
        with pytest.raises(ValueError, match="area scheme"):
            Project.model_validate(dict(project_data, drawings=[bad]))
    rows = {r["key"]: r for _, group in properties.view_palette(data["drawings"][0], data)
            for r in group}  # fmt: skip
    assert rows["area_scheme"]["value"] == "gross" and rows["area_scheme"]["editable"]
    assert rows["area_scheme"]["spec"]["labels"] == ["<none>", "Gross Building"]
    cleared = properties.view_edited(data, "plan", "area_scheme", "none")
    assert "area_scheme" not in cleared
    again = properties.view_edited(dict(data, drawings=[cleared, data["drawings"][1]]), "plan",
                                   "area_scheme", "gross")  # fmt: skip
    assert again["area_scheme"] == "gross"
    with pytest.raises(ValueError, match="area scheme"):
        properties.view_edited(data, "aa", "area_scheme", "gross")
    coarse = dict(cleared, detail="outline")
    with pytest.raises(ValueError, match="architectural"):
        properties.view_edited(dict(data, drawings=[coarse]), "plan", "area_scheme", "gross")
