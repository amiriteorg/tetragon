"""Interior renders (tetragon.interiors): where the camera stands in a room and which windows
light it."""

import pytest

from tetragon import interiors

LEVELS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000},
          {"id": "f", "name": "F", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip


def wall(id, start, end, storey="g"):
    return {"id": id, "kind": "wall", "storey": storey, "start": start, "end": end,
            "height_mm": 3000, "thickness_mm": 300}  # fmt: skip


def window(id, host, offset, width=1200):
    return {"id": id, "kind": "window", "storey": "g", "host": host, "offset_mm": offset,
            "width_mm": width, "height_mm": 1400, "sill_mm": 800}  # fmt: skip


# A 6 x 4 m living room: two windows on its south wall, one on its east wall.
WALLS = [wall("s", [0, 0], [6000, 0]), wall("e", [6000, 0], [6000, 4000]),
         wall("n", [6000, 4000], [0, 4000]), wall("w", [0, 4000], [0, 0])]  # fmt: skip
PROJECT = {
    "storeys": LEVELS,
    "elements": [*WALLS, window("w1", "s", 800), window("w2", "s", 3800),
                 window("w3", "e", 1400, 900)],
    "rooms": [{"id": "living", "name": "Living", "storey": "g",
               "outline": [[150, 150], [5850, 150], [5850, 3850], [150, 3850]]}],
}  # fmt: skip


def test_the_camera_stands_at_the_back_and_looks_at_the_widest_windows():
    """The south wall holds 2400 mm of window, the east 900: the camera stands 500 mm in from
    the north side at eye height, a quarter of the south edge (1425 mm) west of its middle,
    looking level an eighth east of it, so the east window is in frame; all three windows
    light the room."""
    shot = interiors.interior_shot(PROJECT, "living")
    assert shot["window_ids"] == ["w1", "w2", "w3"] and shot["edge"] == 0
    assert shot["camera_location_m"] == pytest.approx((1.575, 3.35, 1.6))
    assert shot["camera_target_m"] == pytest.approx((3.7125, 0.15, 1.6))
    assert shot["lens_mm"] == 20


def test_an_upper_room_and_a_room_without_windows():
    upstairs = {**PROJECT, "rooms": [{**PROJECT["rooms"][0], "id": "up", "storey": "f"}],
                "elements": [*(wall(w["id"] + "f", w["start"], w["end"], "f") for w in WALLS),
                             {**window("u1", "nf", 2000), "storey": "f"}]}  # fmt: skip
    shot = interiors.interior_shot(upstairs, "up")
    assert shot["window_ids"] == ["u1"] and shot["camera_location_m"][2] == pytest.approx(4.6)
    assert shot["camera_location_m"][1] == pytest.approx(0.65)  # its back is the south side
    blind = {**PROJECT, "elements": WALLS}
    with pytest.raises(ValueError, match="no windows"):
        interiors.interior_shot(blind, "living")
    with pytest.raises(ValueError, match="no room"):
        interiors.interior_shot(PROJECT, "kitchen")


def test_render_options_take_an_interior_view_of_a_room():
    """RenderOptions: view "interior" names its room, takes no shot, and may sample up to 1024;
    other views stay at 256."""
    from pydantic import ValidationError

    from tetragon.rendering import RenderOptions

    options = RenderOptions(view="interior", room="living", samples=512)
    assert options.room == "living" and "open_window_ids" not in options.model_dump(mode="json")
    assert "room" not in RenderOptions().model_dump(mode="json")
    for bad, message in (
        ({"view": "interior"}, "is of a room"),
        ({"room": "living"}, "is of a room"),
        ({"view": "interior", "room": "living", "shot": "street_eye"}, "leave shot out"),
        ({"samples": 512}, "up to 256"),
    ):
        with pytest.raises(ValidationError, match=message):
            RenderOptions(**bad)
