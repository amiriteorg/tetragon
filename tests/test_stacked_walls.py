"""Revit's Stacked Wall (models.StackedPart, tetragon.stacked_walls): its record's rules and
its parts' heights and bands. The built wall is tested natively in test_freecad.py."""

import pytest
from pydantic import ValidationError

from tetragon.models import Wall
from tetragon.stacked_walls import band, part_areas, part_at, part_host, part_record, parts, shifted

PLINTH = {"height_mm": 1000, "thickness_mm": 480, "offset_mm": -60,
          "material": "Brick plinth", "display_color": "#6b3a2a"}  # fmt: skip
RENDERED = {"thickness_mm": 360, "material": "Rendered masonry"}


def wall(**extra):
    return {"id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0], "height_mm": 3000,
            "thickness_mm": 360, **extra}  # fmt: skip


def test_a_stacked_wall_is_left_out_when_basic_and_its_parts_checked():
    assert "stack" not in Wall.model_validate(wall()).model_dump(mode="json")
    stacked = Wall.model_validate(wall(stack=[PLINTH, RENDERED]))
    assert stacked.model_dump(mode="json")["stack"] == [PLINTH, RENDERED]
    for stack, extra, message in [
        ([PLINTH], {}, "at least two parts"),
        ([RENDERED, PLINTH], {}, "Only a stacked wall's top part"),
        ([{**PLINTH, "height_mm": 3000}, RENDERED], {}, "fill the whole wall"),
        ([PLINTH, {**RENDERED, "height_mm": 1500}], {}, "add up to its height"),
        ([PLINTH, RENDERED], {"arc_mm": 500}, "straight basic wall"),
        ([PLINTH, RENDERED], {"layers": [{"material": "x", "thickness_mm": 360}]}, "not the wall"),
        ([{**PLINTH, "layers": [{"material": "Brick", "thickness_mm": 400}]}, RENDERED], {},
         "add up to its thickness"),
    ]:  # fmt: skip
        with pytest.raises(ValidationError, match=message):
            Wall.model_validate(wall(stack=stack, **extra))
    # All heights given: they make up the wall.
    exact = [PLINTH, {**RENDERED, "height_mm": 2000}]
    assert len(Wall.model_validate(wall(stack=exact)).stack) == 2


def test_parts_stand_one_on_another_and_the_top_takes_the_rest():
    record = wall(stack=[PLINTH, {**RENDERED, "thickness_mm": 300}, RENDERED])
    record["stack"][1]["height_mm"] = 1500
    assert [(b, h) for b, h, _ in parts(record)] == [(0, 1000), (1000, 1500), (2500, 500)]
    assert parts(wall()) == [] and part_at(wall(), 10) is None
    assert part_at(record, 999)["material"] == "Brick plinth"
    assert part_at(record, 1000)["thickness_mm"] == 300
    assert part_at(record, 5000) is record["stack"][-1] and part_at(record, -5)["offset_mm"] == -60
    # The plinth stands 120 proud outside (-y), flush 60 short of the inside face.
    assert band(PLINTH) == (-300, 180) and band(RENDERED) == (-180, 180)
    rendered = part_record(record, PLINTH)
    assert (rendered["material"], rendered["display_color"], rendered["thickness_mm"]) == (
        "Brick plinth", "#6b3a2a", 480)  # fmt: skip
    assert part_record(record, RENDERED)["display_color"] is None


def test_each_parts_area_loses_the_openings_over_its_height():
    record = wall(stack=[PLINTH, RENDERED])
    door = {"width_mm": 900, "height_mm": 2100, "sill_mm": 0}
    high = {"width_mm": 1000, "height_mm": 1200, "sill_mm": 1500}
    assert part_areas(record, [door, high]) == [
        (PLINTH, 6000 * 1000 - 900 * 1000),
        (RENDERED, 6000 * 2000 - 900 * 1100 - 1000 * 1200),
    ]
    assert part_areas(wall(), [door]) == []


def test_an_opening_is_set_in_the_part_at_its_middle_height():
    """part_host: the part an opening stands in, as a basic wall moved across onto its band,
    its base and height the wall's so the opening's sill means the same; shifted moves a wall
    to its left (+) by the band's centre."""
    from tetragon.wall_arcs import host_for, local_host

    upper = {
        "thickness_mm": 240,
        "offset_mm": 60,
        "layers": [{"material": "Brick", "thickness_mm": 240}],
    }
    record = wall(stack=[PLINTH, upper], base_mm=0)
    window = {"kind": "window", "host": "w", "offset_mm": 2000, "width_mm": 1000,
              "height_mm": 1200, "sill_mm": 1500}  # fmt: skip
    host = part_host(record, window)
    assert (host["start"], host["end"], host["thickness_mm"]) == ([0, 60.0], [6000, 60.0], 240)
    assert host["stack"] == [] and host["layers"] == upper["layers"]
    assert host["base_mm"] == 0 and host["height_mm"] == 3000
    # A door from the floor to 2100 stands, at its middle (1050), in the upper part too.
    door = {**window, "kind": "door", "sill_mm": 0, "height_mm": 2100}
    assert part_host(record, door)["thickness_mm"] == 240
    low = {**window, "sill_mm": 200, "height_mm": 600}
    assert part_host(record, low)["start"] == [0, -60.0]  # the plinth, 60 out
    assert local_host(record, window) == host and host_for({"w": record}, window) == host
    # Running north, a wall's left is west (-x).
    north = shifted({"start": [0, 0], "end": [0, 4000], "thickness_mm": 360}, 0, 100)
    assert (north["start"], north["end"], north["thickness_mm"]) == (
        [-50.0, 0.0],
        [-50.0, 4000.0],
        100,
    )
