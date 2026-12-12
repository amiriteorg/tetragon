"""Revit's grips (tetragon.grips): what a selected element's handles are, and what dragging or
clicking one changes."""

import pytest

from tetragon import grips


def wall(id, start, end, **more):
    return {"kind": "wall", "id": id, "storey": "g", "start": list(start), "end": list(end),
            "thickness_mm": 200, **more}  # fmt: skip


A = wall("a", (0, 0), (6000, 0))
B = wall("b", (6000, 0), (6000, 4000))  # an L corner at a's end
C = wall("c", (3000, 0), (3000, 3000))  # T-joined into a's length
WINDOW = {"kind": "window", "id": "win", "host": "a", "offset_mm": 1000, "width_mm": 1000}
DOOR = {"kind": "door", "id": "door", "host": "a", "offset_mm": 4000, "width_mm": 900,
        "hinge": "left", "swing": "in"}  # fmt: skip
ELEMENTS = [A, B, C, WINDOW, DOOR]


def by_id(records):
    return {r["id"]: r for r in records}


def test_a_wall_end_drags_its_corner_along():
    """Dragging a's end out moves the L corner: b's start goes with it; the T wall c and the
    openings stay."""
    out = by_id(grips.dragged(ELEMENTS, A, "end", (7000, 0)))
    assert out["a"]["end"] == [7000, 0]
    assert out["b"]["start"] == [7000, 0] and out["b"]["end"] == [6000, 4000]
    assert set(out) == {"a", "b"}  # c meets a where it did; the openings didn't move


def test_a_t_joined_wall_runs_to_the_dragged_walls_new_line():
    """a turned about its start (its end up 1000): c's foot runs up its own line to a's new
    centre line, x 3000 at y 500."""
    out = by_id(grips.dragged(ELEMENTS, A, "end", (6000, 1000)))
    assert out["c"]["start"] == [3000, 500]
    assert out["b"]["start"] == [6000, 1000]


def test_a_wall_end_drag_refuses_what_would_break():
    with pytest.raises(ValueError, match="shorter"):
        grips.dragged(ELEMENTS, A, "end", (50, 0))
    with pytest.raises(ValueError, match="no longer fit"):  # the door at 4000..4900 falls off
        grips.dragged(ELEMENTS, A, "end", (4500, 0))
    assert grips.dragged(ELEMENTS, A, "start", (0, 0)) == []


def test_an_opening_slides_along_its_wall_and_stays_on_it():
    (moved,) = grips.dragged(ELEMENTS, WINDOW, "slide", (2600, 400))  # off the line: projected
    assert moved["offset_mm"] == 2100
    (end,) = grips.dragged(ELEMENTS, WINDOW, "slide", (9000, 0))  # past the end: kept on
    assert end["offset_mm"] == 5000


def test_a_door_has_flip_controls_that_flip_it():
    names = {g["grip"]: g for g in grips.grips(ELEMENTS, DOOR)}
    assert set(names) == {"slide", "flip_facing", "flip_hand"}
    assert names["slide"]["point"] == (4450, 0) and names["slide"]["drag"]
    # It opens to a's interior (+y), so its facing control stands beyond that face.
    assert names["flip_facing"]["point"] == (4450, 400) and not names["flip_facing"]["drag"]
    assert names["flip_hand"]["point"][0] < 4000  # past its left (hinge) jamb
    (flipped,) = grips.dragged(ELEMENTS, DOOR, names["flip_facing"], (0, 0))
    assert flipped["swing"] == "out"
    (handed,) = grips.dragged(ELEMENTS, DOOR, "flip_hand", (0, 0))
    assert handed["hinge"] == "right"
    assert {g["grip"] for g in grips.grips(ELEMENTS, WINDOW)} == {"slide"}


def test_an_outline_corner_drags():
    slab = {"kind": "slab", "id": "s", "outline": [[0, 0], [4000, 0], [4000, 3000], [0, 3000]]}
    assert [g["grip"] for g in grips.grips([slab], slab)] == [f"corner:{i}" for i in range(4)]
    (moved,) = grips.dragged([slab], slab, "corner:2", (5000, 3500))
    assert moved["outline"][2] == [5000, 3500] and moved["outline"][1] == [4000, 0]
    with pytest.raises(ValueError, match="meet"):
        grips.dragged([slab], slab, "corner:2", (4000, 0.5))


def test_grip_at_takes_the_nearest_within_reach_and_preview_draws_the_drop():
    assert grips.grip_at(ELEMENTS, A, (5990, 20), 50)["grip"] == "end"
    assert grips.grip_at(ELEMENTS, A, (3000, 0), 50) is None
    records = grips.dragged(ELEMENTS, A, "end", (7000, 0))
    lines = grips.preview(ELEMENTS, records)
    assert [(0, 0), (7000, 0)] in lines and [(7000, 0), (6000, 4000)] in lines
    (window,) = grips.dragged(ELEMENTS, WINDOW, "slide", (2600, 0))
    (box,) = grips.preview(ELEMENTS, [window])
    assert box[0] == (2100, -100) and box[2] == (3100, 100)
