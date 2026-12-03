"""Grid lines (Revit's Grid): their names, where sections and elevations show them, and the
project's record of them."""

import pytest

from tetragon import grids
from tetragon.models import Project


def named(*names):
    return [{"name": n} for n in names]


def test_a_new_grid_is_named_on_from_the_last_as_revit_names_it():
    assert grids.next_name([]) == "1"
    assert grids.next_name(named("1", "2")) == "3"
    assert grids.next_name(named("A")) == "B" and grids.next_name(named("Z")) == "AA"
    assert grids.next_name(named("AZ")) == "BA" and grids.next_name(named("c")) == "d"
    assert grids.next_name(named("G1")) == "G2" and grids.next_name(named("09")) == "10"
    assert grids.next_name(named("01")) == "02" and grids.next_name(named("X-")) == "X-1"
    # The last one drawn is counted on, past names taken.
    assert grids.next_name(named("1", "2", "3", "A")) == "B"
    assert grids.next_name(named("3", "1")) == "2" and grids.next_name(named("2", "3", "1")) == "4"


def test_a_grid_renamed_in_its_bubble_keeps_its_line_and_a_name_of_its_own():
    lines = [
        {"id": "grid_1", "name": "1", "start": [0, 0], "end": [0, 9000]},
        {"id": "grid_2", "name": "2", "start": [6000, 0], "end": [6000, 9000]},
    ]
    assert grids.renamed(lines, "1", " A ") == {**lines[0], "name": "A"}
    assert grids.renamed(lines, "2", "2") == lines[1]  # unchanged
    with pytest.raises(ValueError, match="exists already"):
        grids.renamed(lines, "1", "2")
    with pytest.raises(ValueError, match="1 to 10"):
        grids.renamed(lines, "1", "  ")
    with pytest.raises(ValueError, match="1 to 10"):
        grids.renamed(lines, "1", "ABCDEFGHIJK")
    with pytest.raises(ValueError, match="no grid 3"):
        grids.renamed(lines, "3", "C")


def test_a_section_or_elevation_shows_a_grid_square_to_it_where_it_crosses():
    north = {"start": [4000, -1000], "end": [4000, 9000]}  # runs along y
    skew = {"start": [0, 0], "end": [1000, 10000]}  # about 6° off y
    across = {"start": [-1000, 3000], "end": [9000, 3000]}  # runs along x
    # Looking along y (a section across x), the north-south grids show, at their x there.
    assert grids.crossing(north, "y", 5000) == 4000
    assert grids.crossing(skew, "y", 5000) == pytest.approx(500)
    assert grids.crossing(across, "y", 5000) is None  # face-on to this view: not a line
    # Looking along x, the east-west grid shows at its y.
    assert grids.crossing(across, "x", 2000) == 3000 and grids.crossing(north, "x", 0) is None
    assert grids.crossing({"start": [0, 0], "end": [1000, 1000]}, "y", 0) is None  # 45°


def test_a_project_keeps_its_grids_named_once_and_leaves_none_out(project_data):
    plain = Project.model_validate(project_data).model_dump(mode="json")
    assert "grids" not in plain  # projects without grids read and write as before
    one = {"id": "grid_1", "name": "1", "start": [0, -1000], "end": [0, 6000]}
    gridded = Project.model_validate(dict(project_data, grids=[one]))
    assert gridded.model_dump(mode="json")["grids"] == [one]
    with pytest.raises(ValueError, match="Grid names must be unique"):
        Project.model_validate(dict(project_data, grids=[one, dict(one, id="grid_2")]))
    with pytest.raises(ValueError, match="Duplicate IDs"):
        Project.model_validate(dict(project_data, grids=[one, dict(one, name="2")]))
    with pytest.raises(ValueError, match="at least 100 mm apart"):
        Project.model_validate(dict(project_data, grids=[dict(one, end=[0, -950])]))
