"""Revit's Model Lines (models.ModelLine, tetragon.model_lines)."""

from xml.etree import ElementTree

import pytest
from pydantic import ValidationError

from tetragon import model_lines
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000},
           {"id": "u", "name": "U", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip
PROJECT = {"id": "p", "name": "Lines", "storeys": STOREYS, "elements": []}
PLAN_G = {"id": "pg", "title": "G", "kind": "plan", "axis": "z", "position_mm": 1200}
PLAN_U = {"id": "pu", "title": "U", "kind": "plan", "axis": "z", "position_mm": 4200}
SOUTH = {"id": "s", "title": "South", "kind": "elevation", "axis": "y", "direction": -1,
         "position_mm": -5000}  # fmt: skip
SECTION = {"id": "x", "title": "A", "kind": "section", "axis": "y", "direction": 1,
           "position_mm": 2000}  # fmt: skip


def test_a_model_line_is_placed_on_its_level():
    line = model_lines.placed(PROJECT, "u", [(0, 0), (4000, 0, 500)], "dashed")
    assert line == {"id": "model_line_1", "storey": "u", "line_style": "dashed",
                    "points": [[0.0, 0.0, 0.0], [4000.0, 0.0, 500.0]]}  # fmt: skip
    project = Project.model_validate({**PROJECT, "model_lines": [line]})
    assert model_lines.absolute(project.model_dump(mode="json"), line)[1] == (4000, 0, 3500)
    plain = Project.model_validate(PROJECT).model_dump(mode="json")
    assert "model_lines" not in plain  # older projects read and write unchanged


@pytest.mark.parametrize(
    "points, style, message",
    [
        ([(0, 0)], "thin", "at least 2"),
        ([(0, 0), (0, 0)], "thin", "apart"),
        ([(0, 0), (100, 0)], "invisible", "visible line style"),
    ],
)
def test_a_model_line_is_refused_with_the_reason(points, style, message):
    with pytest.raises(ValueError, match=message):
        model_lines.placed(PROJECT, "g", points, style)


def test_views_show_their_levels_lines_and_what_lies_beyond_their_cut():
    near = model_lines.placed(PROJECT, "g", [(0, 0), (4000, 0)])
    data = {**PROJECT, "model_lines": [near]}
    upper = {**model_lines.placed(data, "u", [(0, 3000), (4000, 3000)]), "id": "model_line_2"}
    data = {**data, "model_lines": [near, upper]}
    ids = lambda drawing: [line["id"] for line, _ in model_lines.shown(data, drawing)]  # noqa: E731
    assert ids(PLAN_G) == ["model_line_1"] and ids(PLAN_U) == ["model_line_2"]
    assert ids(SOUTH) == ["model_line_1", "model_line_2"]
    # A 3D view shows every one, as Revit's.
    assert ids({"id": "a", "title": "3D", "kind": "axonometric"}) == ids(SOUTH)
    # A section looking +y from y 2000 sees the line at y 3000 and not the one at y 0.
    assert ids(SECTION) == ["model_line_2"]
    with pytest.raises(ValidationError, match="unknown level"):
        Project.model_validate({**PROJECT, "model_lines": [{**near, "storey": "nope"}]})


def test_a_sheet_draws_them_in_their_line_style():
    line = model_lines.placed(PROJECT, "g", [(0, 0), (4000, 0)], "dashed")
    data = {**PROJECT, "model_lines": [line]}
    (svg,) = model_lines.svg(data, PLAN_G, lambda p: (p[0] / 100, -p[1] / 100))
    path = ElementTree.fromstring(svg)
    assert path.get("data-line") == "model_line_1" and path.get("stroke-dasharray") == "2 1"
    assert path.get("d") == "M0.000,-0.000 L40.000,-0.000"
    # Seen end on, in an elevation looking along it, it draws nothing.
    along = {**SOUTH, "axis": "x", "direction": 1, "position_mm": -5000}
    assert model_lines.svg(data, along, lambda p: (p[1] / 100, -p[2] / 100)) == []


def test_the_service_adds_and_removes_them(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(PROJECT))
    saved, line_id = service.add_model_line("p", 0, "g", [[0, 0], [1000, 1000]])
    assert line_id == "model_line_1" and len(saved.model_lines) == 1
    saved = service.remove_model_lines("p", 1, [line_id])
    assert saved.model_lines == []
