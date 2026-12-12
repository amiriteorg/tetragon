"""Revit's Modify tools beyond Move: Rotate with Copy, the radial Array, Mirror - Pick Axis and
Trim/Extend Single and Multiple Element."""

import math

import pytest

from tetragon import placing, ribbon, view_tools
from tetragon.models import Project


def house():
    return Project.model_validate(
        {"id": "p", "name": "P",
         "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
         "elements": [
             {"kind": "wall", "id": "a", "storey": "g", "start": [0, 0], "end": [6000, 0],
              "height_mm": 3000, "thickness_mm": 300},
             {"kind": "window", "id": "n", "storey": "g", "host": "a", "offset_mm": 1000,
              "width_mm": 1200, "height_mm": 1500},
             {"kind": "column", "id": "k", "storey": "g", "position": [3000, 3000]},
             {"kind": "wall", "id": "stub", "storey": "g", "start": [1000, 2000],
              "end": [2500, 2000], "height_mm": 3000, "thickness_mm": 100},
         ]}
    ).model_dump(mode="json")["elements"]  # fmt: skip


def test_rotate_with_copy_leaves_the_original_and_turns_a_copy_with_its_openings():
    elements = house()
    out = placing.rotated_copies(elements, ["a", "n"], (0, 0), 90)
    wall, window = out
    assert wall["id"] == "wall_1" and window["host"] == "wall_1" and window["id"] == "window_1"
    assert wall["start"] == [0.0, 0.0] and wall["end"] == [0.0, 6000.0]
    assert window["offset_mm"] == 1000  # it rides its wall
    assert {r["id"] for r in out}.isdisjoint({"a", "n"})


def test_a_radial_array_spaces_its_members_round_the_centre():
    elements = house()
    # Move To: Last, 180°: four members, 60° apart; the selection the first.
    out = placing.arrayed_radial(elements, ["k"], (0, 0), 180, 4)
    angles = [round(math.degrees(math.atan2(r["position"][1], r["position"][0])), 3) for r in out]
    assert angles == [105.0, 165.0, -135.0]
    assert [r["rotation_deg"] for r in out] == [60.0, 120.0, 180.0]
    # A full turn with Last spaces them round it: four at 90°, none on the first.
    full = placing.arrayed_radial(elements, ["k"], (3000, 0), 360, 4)
    assert [tuple(round(v) for v in r["position"]) for r in full] == [
        (0, 0), (3000, -3000), (6000, 0)
    ]  # fmt: skip
    # Move To: 2nd: the angle is to the second member.
    second = placing.arrayed_radial(elements, ["k"], (3000, 0), 90, 3, last=False)
    assert [tuple(round(v) for v in r["position"]) for r in second] == [(0, 0), (3000, -3000)]
    with pytest.raises(ValueError, match="2 to"):
        placing.arrayed_radial(elements, ["k"], (0, 0), 90, 1)
    with pytest.raises(ValueError, match="needs an angle"):
        placing.arrayed_radial(elements, ["k"], (0, 0), 0, 3)


def test_trim_extend_runs_a_wall_to_a_boundary_keeping_the_part_clicked():
    elements = house()
    stub = elements[-1]
    # The west boundary at x = 150 (a wall's face): the stub's start runs out to it.
    out = placing.extended_to(elements, stub, ((150, -500), (150, 5000)), (2000, 2000))
    assert out == [dict(stub, start=[150.0, 2000.0])]
    # Across it at x = 1800, keeping the east part: trimmed back to 1800.
    (trimmed,) = placing.extended_to(elements, stub, ((1800, 0), (1800, 1)), (2300, 2000))
    assert trimmed["start"] == [1800.0, 2000.0] and trimmed["end"] == [2500, 2000]
    # Keeping the west part: the end comes back to 1800.
    (west,) = placing.extended_to(elements, stub, ((1800, 0), (1800, 1)), (1200, 2000))
    assert west["start"] == [1000, 2000] and west["end"] == [1800.0, 2000.0]
    # A wall with a window keeps the window where it was.
    wall = elements[0]
    records = placing.extended_to(elements, wall, ((-1000, -500), (-1000, 500)), (3000, 0))
    assert records[0]["start"] == [-1000.0, 0.0] and records[1]["offset_mm"] == 2000.0
    with pytest.raises(ValueError, match="parallel"):
        placing.extended_to(elements, stub, ((0, 3000), (5000, 3000)), (2000, 2000))
    with pytest.raises(ValueError, match="no longer fit"):
        placing.extended_to(elements, wall, ((1500, -500), (1500, 500)), (3000, 0))


def test_the_modify_tools_are_split_buttons_with_revits_names_and_keys():
    assert ribbon.MENUS["Tetragon_Mirror"] == ("Tetragon_Mirror", "Tetragon_MirrorPickAxis")
    assert ribbon.MENUS["Tetragon_Array"] == ("Tetragon_Array", "Tetragon_ArrayRadial")
    assert ribbon.MENUS["Tetragon_Trim"][1:] == ("Tetragon_TrimSingle", "Tetragon_TrimMultiple")
    keys = {name: keys for _, name, keys, _ in view_tools.SHORTCUTS}
    assert keys["Mirror - Pick Axis"] == "M, M"
