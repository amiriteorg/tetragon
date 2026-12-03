"""Room separation lines (Revit's Room Separator): the project's record of them, and how the
room audit puts the rooms either side back onto their line. The regions themselves need
FreeCAD (tests/test_freecad.py)."""

import pytest

from tetragon import room_audit
from tetragon.models import Project

ONE = {"id": "separator_1", "storey": "ground", "start": [1000, -500], "end": [1000, 500]}


def test_a_project_keeps_its_room_separators_on_their_levels_and_leaves_none_out(project_data):
    plain = Project.model_validate(project_data).model_dump(mode="json")
    assert "room_separators" not in plain  # projects without them read and write as before
    lined = Project.model_validate(dict(project_data, room_separators=[ONE]))
    assert lined.model_dump(mode="json")["room_separators"] == [ONE]
    with pytest.raises(ValueError, match="Duplicate IDs"):
        Project.model_validate(dict(project_data, room_separators=[ONE, dict(ONE, end=[0, 0])]))
    with pytest.raises(ValueError, match="unknown storey attic"):
        Project.model_validate(dict(project_data, room_separators=[dict(ONE, storey="attic")]))
    with pytest.raises(ValueError, match="at least 10 mm apart"):
        Project.model_validate(dict(project_data, room_separators=[dict(ONE, end=[1000, -495])]))


def test_corners_on_a_separators_strip_go_back_onto_its_line():
    half = room_audit.SEPARATOR_MM / 2
    line = [{"start": [4000, 0], "end": [4000, 5000]}]
    # Either side of the strip, anywhere along it, past its ends by as much as it reaches.
    assert room_audit.on_separator_lines((4000 - half, 100), line) == (4000.0, 100.0)
    assert room_audit.on_separator_lines((4000 + half, 4900), line) == (4000.0, 4900.0)
    assert room_audit.on_separator_lines((4000 + half, 5000.2), line) == (4000.0, 5000.2)
    # Not a corner of the strip: off its edge, or past where it reaches.
    assert room_audit.on_separator_lines((4000.3, 100), line) == (4000.3, 100)
    assert room_audit.on_separator_lines((4000 - half, 5001), line) == (4000 - half, 5001)
    # Where two separators cross, a corner of both strips goes onto both lines.
    cross = [*line, {"start": [0, 2000], "end": [8000, 2000]}]
    assert room_audit.on_separator_lines((4000 + half, 2000 - half), cross) == (4000.0, 2000.0)


def test_a_strips_slot_closes_up_once_its_sides_are_on_the_line():
    # A separator ending free cuts a slot into the region; on its line, the slot is a spike.
    slot = [(100, 100), (4000, 100), (4000, 3000.2), (4000, 3000.2), (4000, 100), (7900, 100),
            (7900, 4900), (100, 4900)]  # fmt: skip
    assert room_audit.closed_up(slot) == [(100, 100), (4000, 100), (7900, 100), (7900, 4900),
                                          (100, 4900)]  # fmt: skip
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert room_audit.closed_up(square) == square
