"""Revit's contextual tab and Draw panel: "Modify | Place Wall" with Line, Rectangle and Pick
Lines; "Modify | Create Floor Boundary"'s Pick Walls and Finish and Cancel Edit Mode; and the
selection's "Modify | Walls"."""

import pytest

from tetragon import placing, ribbon, view_tools
from tetragon.models import Project


def validated(elements):
    return Project.model_validate(
        {"id": "p", "name": "P",
         "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
         "elements": elements}
    )  # fmt: skip


def test_a_rectangle_of_walls_runs_anticlockwise_with_its_exteriors_out():
    walls = placing.rectangle_walls([], (6000, 4000), (0, 0), "g", height_mm=2800)
    assert [w["id"] for w in walls] == ["wall_1", "wall_2", "wall_3", "wall_4"]
    # From the first corner clicked, round anticlockwise.
    assert [w["start"] for w in walls] == [[6000, 4000], [0, 4000], [0, 0], [6000, 0]]
    assert all(w["end"] == n["start"] for w, n in zip(walls, walls[1:] + walls[:1], strict=True))
    assert all(w["height_mm"] == 2800 and w["thickness_mm"] == 300 for w in walls)
    validated(walls)
    # Drawn on their exterior faces: the faces lie on the rectangle, the walls inside it, each
    # run to the next's centre line.
    faced = placing.rectangle_walls([], (0, 0), (6000, 4000), "g", location="finish-exterior")
    assert faced[0]["start"] == [150.0, 150.0] and faced[0]["end"] == [5850.0, 150.0]
    assert faced[1]["start"] == [5850.0, 150.0] and faced[3]["end"] == [150.0, 150.0]
    with pytest.raises(ValueError, match="two corners apart"):
        placing.rectangle_walls([], (0, 0), (6000, 0), "g")


def test_pick_lines_puts_a_wall_on_a_line_and_a_boundary_round_lines():
    line = ((0, 150), (6000, 150))  # another wall's inner face
    on = placing.wall_on_line([], line, "g")
    assert (on["start"], on["end"]) == ([0, 150], [6000, 150])
    inside = placing.wall_on_line([], line, "g", location="finish-interior")
    # Its interior face (left of start to end) on the line: its centre toward its exterior.
    assert inside["start"] == [0.0, 0.0]
    # A floor round four picked faces, taken as long as they need: its corners where they meet.
    faces = [((0, 150), (6000, 150)), ((5850, 0), (5850, 4000)),
             ((6000, 3850), (0, 3850)), ((150, 4000), (150, 0))]  # fmt: skip
    # Corner i where line i meets the next.
    assert placing.outline_from_lines(faces) == [
        [5850.0, 150.0], [5850.0, 3850.0], [150.0, 3850.0], [150.0, 150.0]
    ]  # fmt: skip
    with pytest.raises(ValueError, match="three lines"):
        placing.outline_from_lines(faces[:2])
    with pytest.raises(ValueError, match="parallel"):
        placing.outline_from_lines([faces[0], faces[2], faces[1]])


def test_a_tools_contextual_tab_holds_its_ways_to_draw_and_a_sketchs_mode():
    title, panels = ribbon.tool_context("Modify | Place Wall", ("line", "rectangle", "pick_lines"))
    assert title == "Modify | Place Wall"
    assert [name for name, _ in panels] == ["Draw"]
    assert [b[0] for b in panels[0][1]] == [
        "Tetragon_DrawLine", "Tetragon_DrawRectangle", "Tetragon_DrawPickLines"
    ]  # fmt: skip
    _, panels = ribbon.tool_context("Modify | Floor", ("line", "pick_walls"), sketch=True)
    assert [name for name, _ in panels] == ["Draw", "Mode"]
    assert [b[0] for b in panels[1][1]] == ["Tetragon_FinishEditMode", "Tetragon_CancelEditMode"]
    assert ribbon.tool_context("Modify | Move") == ("Modify | Move", ())
    assert ribbon.DRAW_COMMANDS["Tetragon_DrawPickWalls"] == "pick_walls"


def test_the_selections_contextual_tab_has_what_its_categories_take():
    title, panels = ribbon.selection_context({"wall"})
    assert title == "Modify | Walls" and panels[0][0] == "Modify Wall"
    title, panels = ribbon.selection_context({"door", "wall"})
    assert title == "Modify | Multi-Select"
    assert [name for name, _ in panels] == ["Modify Wall", "Modify Door"]
    # Floors, ceilings and roofs get Edit Boundary; windows get Flip Hand and Edit Family.
    _, panels = ribbon.selection_context({"slab"})
    assert panels[0][1][0][0] == "Tetragon_EditBoundary"
    title, panels = ribbon.selection_context({"ceiling"})
    assert title == "Modify | Ceilings" and panels[0][1][0][0] == "Tetragon_EditBoundary"
    title, panels = ribbon.selection_context({"window"})
    assert title == "Modify | Windows"
    assert [b[0] for _, bs in panels for b in bs] == ["Tetragon_FlipHand", "Tetragon_EditFamily"]
    assert ribbon.selection_context({"railing"}) is None
    assert ribbon.selection_context(set()) is None


def test_the_draw_commands_are_registered_with_their_own_icons():
    commands = {c for c, *_ in view_tools.SHORTCUTS}
    contextual = [*ribbon.DRAW_COMMANDS, "Tetragon_FinishEditMode", "Tetragon_CancelEditMode"]
    assert set(contextual) <= commands
    icons = [ribbon.icon(c) for c in contextual]
    assert len(set(icons)) == len(icons) and all(i.startswith("ribbon-") for i in icons)
