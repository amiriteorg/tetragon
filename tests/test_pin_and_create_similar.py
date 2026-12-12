"""Revit's Pin and Unpin (PN, UP) and Create Similar (CS): a pinned element stays where it is
until it is unpinned, its copies aren't pinned, and Create Similar starts the selected
element's tool with its type."""

import pytest

from tetragon import placing, properties
from tetragon.element_fields import same_type
from tetragon.library import family_schema
from tetragon.models import Project


def house(*extra):
    return Project.model_validate(
        {"id": "p", "name": "P",
         "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
         "elements": [
             {"kind": "wall", "id": "a", "storey": "g", "start": [0, 0], "end": [6000, 0],
              "height_mm": 3000, "thickness_mm": 300},
             {"kind": "wall", "id": "b", "storey": "g", "start": [6000, 0], "end": [6000, 4000],
              "height_mm": 3000, "thickness_mm": 300},
             {"kind": "wall", "id": "c", "storey": "g", "start": [0, 4000], "end": [6000, 4000],
              "height_mm": 3000, "thickness_mm": 120, "role": "interior"},
             {"kind": "window", "id": "n", "storey": "g", "host": "a", "offset_mm": 1000,
              "width_mm": 1200, "height_mm": 1500},
             *extra,
         ]}
    ).model_dump(mode="json")  # fmt: skip


def test_a_pinned_element_is_saved_pinned_and_older_files_read_as_before():
    data = house()
    assert all("pinned" not in e for e in data["elements"])  # left out when unpinned
    (wall,) = placing.pinned(data["elements"], ["a"])
    assert wall["pinned"] is True
    saved = Project.model_validate({**data, "elements": [wall, *data["elements"][1:]]})
    assert saved.model_dump(mode="json")["elements"][0]["pinned"] is True
    # Pinned isn't part of its type, nor one of its family's parameters.
    assert same_type(wall, data["elements"][0])
    assert "pinned" not in {f["name"] for f in family_schema("wall")["fields"]}
    (back,) = placing.pinned([wall], ["a"], on=False)
    assert "pinned" not in back
    with pytest.raises(ValueError, match="Pinned already"):
        placing.pinned([wall], ["a"])
    with pytest.raises(ValueError, match="Not pinned"):
        placing.pinned(data["elements"], ["a"], on=False)
    with pytest.raises(ValueError, match="Select elements to pin"):
        placing.pinned(data["elements"], [])


def test_a_pinned_element_refuses_moves_reshapes_and_deletes_but_not_other_edits():
    data = house()
    (pinned,) = placing.pinned(data["elements"], ["a"])
    elements = [pinned, *data["elements"][1:]]
    # Moving its window slides it along the wall: the window isn't pinned, so it may.
    window_moved = placing.moved_all(elements, ["n"], 500, 0)
    assert placing.pin_refusal(elements, window_moved) is None
    moved = placing.moved_all(elements, ["a"], 0, 500)
    assert placing.pin_refusal(elements, moved) == "a is pinned: Unpin (UP) first"
    # Moving a wall joined to it would drag it along: refused too.
    dragged = placing.with_joins(elements, placing.moved_all(elements, ["b"], 500, 0))
    assert "a" in {r["id"] for r in dragged}
    assert placing.pin_refusal(elements, dragged) == "a is pinned: Unpin (UP) first"
    rotated = placing.rotated_all(elements, ["a", "c"], (0, 0), 90)
    assert placing.pin_refusal(elements, rotated) is not None
    assert placing.pin_refusal(elements, (), ["a"]) is not None  # delete
    assert placing.pin_refusal(elements, (), ["c"]) is None
    # Its name, type or phase may change, as Revit lets Properties edit a pinned element.
    renamed = properties.edited([pinned], "name", "Street facade")
    assert placing.pin_refusal(elements, renamed) is None
    named = [dict(pinned, name="Street facade"), *elements[1:]]
    assert placing.pin_refusal(named, placing.moved_all(named, ["a"], 0, 1)).startswith(
        "Street facade is pinned"
    )


def test_copies_of_a_pinned_element_arent_pinned():
    data = house()
    (pinned,) = placing.pinned(data["elements"], ["a"])
    elements = [pinned, *data["elements"][1:]]
    (copy,) = placing.copied(elements, ["a"], 0, 1000)
    assert copy["id"] != "a" and "pinned" not in copy
    mirrored = placing.mirrored_all(elements, ["a"], (0, 2000), (6000, 2000), copy=True)
    assert all("pinned" not in r for r in mirrored)
    arrayed = placing.arrayed(elements, ["a"], 0, 1000, 3)
    assert all("pinned" not in r for r in arrayed)


def test_the_palette_shows_pinned_only_for_pinned_elements_and_unticking_unpins():
    data = house()
    schemas = {"wall": family_schema("wall")}

    def rows(elements):
        groups = properties.palette(elements, schemas, data["storeys"])
        return {row["key"]: row for _, group in groups for row in group}

    assert "pinned" not in rows(data["elements"][:1])
    (pinned,) = placing.pinned(data["elements"], ["a"])
    row = rows([pinned])["pinned"]
    assert (row["label"], row["value"], row["mixed"], row["editable"]) == (
        "Pinned", True, False, True
    )  # fmt: skip
    assert rows([pinned, data["elements"][1]])["pinned"]["mixed"]
    (unticked,) = properties.edited([pinned], "pinned", False)
    saved = Project.model_validate({**data, "elements": [unticked, *data["elements"][1:]]})
    assert "pinned" not in saved.model_dump(mode="json")["elements"][0]


def test_create_similar_starts_the_tool_with_the_selected_elements_type():
    data = house({"kind": "column", "id": "k", "storey": "g", "position": [3000, 2000]})
    elements = data["elements"]
    # The Type Selector lists a type by one of its elements: Create Similar picks that entry.
    sources = {source for _, source, _ in properties.project_types(elements, "wall")}
    assert placing.similar_tool(elements, ["b"]) == ("wall", "a")
    assert "a" in sources and placing.similar_tool(elements, ["c"]) == ("wall", "c")
    assert placing.similar_tool(elements, ["n"]) == ("window", "n")
    assert placing.similar_tool(elements, ["k"]) == ("column", "k")
    with pytest.raises(ValueError, match="Select one element"):
        placing.similar_tool(elements, ["a", "b"])
    with pytest.raises(ValueError, match="Select an element"):
        placing.similar_tool(elements, [])
    stair = {"kind": "balcony", "id": "bal", "storey": "g"}
    with pytest.raises(ValueError, match="doesn't take balconies"):
        placing.similar_tool([*elements, stair], ["bal"])
