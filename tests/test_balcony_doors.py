"""Balcony decks against the thresholds of the doors that open onto them."""

import pytest

from tetragon.balcony_doors import deck_level_misses, door_decks
from tetragon.models import Project


def _project(balcony=None, door=None, storeys=2):
    # The street wall runs east along y = 0; its exterior (local -y) is south, so a balcony
    # turned 180° stands out from it there.
    elements = [
        {"kind": "wall", "id": f"street_{n}", "storey": f"s{n}", "start": [0, 0],
         "end": [8000, 0], "height_mm": 3000, "role": "exterior"}
        for n in range(storeys)
    ]  # fmt: skip
    elements.append(
        {
            "kind": "door",
            "id": "door",
            "storey": "s1",
            "host": "street_1",
            "offset_mm": 3500,
            "width_mm": 900,
            "height_mm": 2200,
            **(door or {}),
        }  # fmt: skip
    )
    for n in range(storeys):
        elements.append(
            {
                "kind": "balcony",
                "id": f"balcony_{n}",
                "storey": f"s{n}",
                "origin": [5500, -150],
                "rotation_deg": 180,
                "width_mm": 3000,
                "projection_mm": 1300,
                "base_mm": -25,
                **((balcony or {}) if n == 1 else {}),
            }  # fmt: skip
        )
    data = {"id": "t", "name": "T", "elements": elements, "storeys": [
        {"id": f"s{n}", "name": f"{n}", "elevation_mm": 3000 * n, "height_mm": 3000}
        for n in range(storeys)]}  # fmt: skip
    return Project.model_validate(data).model_dump(mode="json")


def test_a_door_pairs_with_the_deck_in_front_of_it_on_its_own_storey():
    # The storey below's balcony lies under the same door in plan, 3 m lower.
    assert door_decks(_project()) == [("door", "balcony_1", 3000.0, 2975.0)]
    assert deck_level_misses(_project()) == []


@pytest.mark.parametrize(
    ("change", "step"),
    [
        ({"balcony": {"base_mm": 40}}, -40.0),  # the deck above the threshold
        ({"balcony": {"base_mm": -350}}, 350.0),  # a step out higher than a riser
        ({"door": {"sill_mm": 300}}, 325.0),  # the door's sill raised on its own
    ],
)
def test_a_deck_above_the_threshold_or_a_step_below_is_named(change, step):
    misses = deck_level_misses(_project(**change))
    assert [(m["door"], m["balcony"], m["step_mm"]) for m in misses] == [
        ("door", "balcony_1", step)
    ]


def test_within_the_tolerance_or_a_step_passes():
    assert deck_level_misses(_project(balcony={"base_mm": 4})) == []
    assert deck_level_misses(_project(balcony={"base_mm": -200})) == []


def test_doors_beside_or_far_above_a_deck_have_none():
    # Moved along the wall past the deck, the door opens onto nothing.
    assert door_decks(_project(door={"offset_mm": 6500})) == []
    # Alone on its storey, a door has no deck within a metre of its threshold.
    assert door_decks(_project(storeys=2, balcony={"base_mm": -1500})) == []


def test_lint_warns_where_the_deck_stands_above_the_threshold():
    from tetragon.lint import check_openings

    findings = [
        f for f in check_openings(_project(balcony={"base_mm": 40}))
        if f["code"] == "balcony_deck_level"
    ]  # fmt: skip
    assert findings == [
        {
            "code": "balcony_deck_level",
            "severity": "warning",
            "message": "Balcony 'balcony_1''s deck is 40 mm above door 'door''s threshold",
            "element_ids": ["door", "balcony_1"],
            "details": {
                "threshold_mm": 3000.0,
                "deck_mm": 3040.0,
                "step_mm": -40.0,
                "fix": {"base_mm": -25.0},
            },
        }
    ]


@pytest.mark.parametrize("change", [{"balcony": {"base_mm": 40}}, {"balcony": {"base_mm": -350}},
                                    {"door": {"sill_mm": 300}}])  # fmt: skip
def test_a_deck_levels_fix_sets_it_a_step_under_the_threshold(change):
    """The fix: the balcony's base_mm that sets its deck 25 mm under the threshold, as every
    balcony door on the saved cases has it. Applied, the miss goes."""
    data = _project(**change)
    [miss] = deck_level_misses(data)
    for element in data["elements"]:
        if element["id"] == miss["balcony"]:
            element.update(miss["fix"])
    fixed = Project.model_validate(data).model_dump(mode="json")
    assert deck_level_misses(fixed) == []
    [(_, _, threshold, top)] = [p for p in door_decks(fixed) if p[0] == "door"]
    assert threshold - top == 25.0
