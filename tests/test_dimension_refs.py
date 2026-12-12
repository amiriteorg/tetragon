"""Associative dimensions (tetragon.dimension_refs): a dimension's referenced points follow the
elements they measure, along the dimension's own line."""

import pytest
from pydantic import ValidationError

from tetragon.dimension_refs import resolve, resolve_drawing
from tetragon.models import DrawingAnnotation, Project

WALL = {"kind": "wall", "id": "w", "start": [0, 0], "end": [6000, 0], "thickness_mm": 300}
WINDOW = {"kind": "window", "id": "win", "host": "w", "offset_mm": 1000, "width_mm": 1200}


def chain(**overrides):
    return {
        "id": "d", "kind": "dimension", "space": "model",
        "points": [[0, -1500, 0], [1000, -1500, 0], [2200, -1500, 0]],
        "references": [{"element_id": "w", "anchor": "start"},
                       {"element_id": "win", "anchor": "left"},
                       {"element_id": "win", "anchor": "right"}],
        **overrides,
    }  # fmt: skip


def elements(**window):
    return {"w": WALL, "win": {**WINDOW, **window}}


def test_a_dimension_follows_the_window_it_measures():
    moved, missing = resolve(chain(), elements(offset_mm=1500, width_mm=1400))
    assert missing == []
    assert [p[0] for p in moved["points"]] == pytest.approx([0, 1500, 2900])
    assert all(p[1] == pytest.approx(-1500) for p in moved["points"])  # its line stays


def test_a_dimension_across_a_wall_follows_its_faces():
    across = {
        "id": "t", "kind": "dimension", "space": "model",
        "points": [[3000, -150, 0], [3000, 150, 0]],
        "references": [{"element_id": "w", "anchor": "exterior_face"},
                       {"element_id": "w", "anchor": "interior_face"}],
    }  # fmt: skip
    thicker = {"w": {**WALL, "thickness_mm": 480}}
    moved, _ = resolve(across, thicker)
    assert [p[1] for p in moved["points"]] == pytest.approx([-240, 240])


def test_a_removed_element_keeps_its_point_and_is_reported():
    moved, missing = resolve(chain(), {"w": WALL})
    assert missing == ["win", "win"]
    assert moved["points"][1] == [1000, -1500, 0]


def test_free_points_and_plain_dimensions_are_unchanged():
    free = chain(references=[{"element_id": "w", "anchor": "start"}, None, None])
    moved, _ = resolve(free, elements(offset_mm=1500))
    assert moved["points"][1:] == [[1000, -1500, 0], [2200, -1500, 0]]
    plain = {k: v for k, v in chain().items() if k != "references"}
    assert resolve(plain, elements(offset_mm=1500))[0] is plain
    drawing = {"annotations": [plain]}
    assert resolve_drawing(drawing, {"elements": []}) is drawing


def test_a_reference_that_would_reverse_the_string_keeps_the_stored_points():
    moved, _ = resolve(chain(), elements(offset_mm=-500))  # left would pass the wall's start
    assert moved["points"][1] == [1000, -1500, 0]


def test_references_are_one_per_point_and_only_on_dimensions():
    assert DrawingAnnotation.model_validate(chain()).references[1].anchor == "left"
    with pytest.raises(ValidationError, match="one per point"):
        DrawingAnnotation.model_validate(chain(references=chain()["references"][:2]))
    with pytest.raises(ValidationError):
        DrawingAnnotation.model_validate({**chain(), "references": [
            {"element_id": "w", "anchor": "top"}, None, None]})  # fmt: skip
    note = {"id": "n", "kind": "note", "text": "x", "points": [[0, 0, 0]],
            "references": [{"element_id": "w", "anchor": "start"}]}  # fmt: skip
    with pytest.raises(ValidationError, match="one per point"):
        DrawingAnnotation.model_validate(note)


def test_a_dimension_without_references_saves_as_before(project_data):
    project_data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural",
         "annotations": [{k: v for k, v in chain().items() if k != "references"}]}
    ]  # fmt: skip
    dumped = Project.model_validate(project_data).model_dump(mode="json")
    assert "references" not in dumped["drawings"][0]["annotations"][0]


def test_a_tag_shows_its_element_as_it_is_now_where_it_is_now():
    project = {"elements": [WALL, {**WINDOW, "offset_mm": 2000, "height_mm": 1500}]}
    tag = {"id": "t", "kind": "tag", "space": "model", "element_id": "win",
           "tag_label": "width_height", "offset_mm": [0, 400], "points": [[1600, 400, 0]]}  # fmt: skip
    drawing = resolve_drawing({"annotations": [tag]}, project)
    (note,) = drawing["annotations"]
    assert note["kind"] == "note" and note["text"] == "1200 × 1500"
    assert note["points"][0][:2] == pytest.approx([2600, 400])  # the window's middle, now
    mark = resolve_drawing({"annotations": [{**tag, "tag_label": "mark"}]}, project)
    assert mark["annotations"][0]["text"] == "W01"
    gone = resolve_drawing({"annotations": [tag]}, {"elements": [WALL]})
    assert gone["annotations"] == []  # a tag goes with its host


def test_tag_all_tags_the_plans_storey_once():
    from tetragon.dimension_refs import tag_all

    project = {
        "storeys": [{"id": "g", "elevation_mm": 0}, {"id": "f", "elevation_mm": 3000}],
        "elements": [{**WALL, "storey": "g"}, {**WINDOW, "storey": "g"},
                     {**WINDOW, "id": "up", "storey": "f"}],
    }  # fmt: skip
    plan = {"id": "p", "kind": "plan", "position_mm": 1200, "annotations": []}
    tags = tag_all(project, plan, ["window"])
    assert [t["element_id"] for t in tags] == ["win"]
    assert tags[0]["offset_mm"] == [0, -550]  # clear of its wall, outside it
    again = tag_all(project, {**plan, "annotations": tags}, ["window"])
    assert again == []  # Tag All Not Tagged
    for tag in tags:
        DrawingAnnotation.model_validate(tag)
    with pytest.raises(ValueError, match="taggable"):
        tag_all(project, plan, ["room"])
    with pytest.raises(ValueError, match="plans"):  # tags stand at plan points
        tag_all(project, {**plan, "kind": "section"}, ["window"])


def test_tags_name_their_element_and_only_tags_do():
    with pytest.raises(ValidationError, match="names its element"):
        DrawingAnnotation.model_validate({"id": "t", "kind": "tag", "points": [[0, 0, 0]]})
    with pytest.raises(ValidationError, match="names its element"):
        DrawingAnnotation.model_validate({"id": "n", "kind": "note", "text": "x",
                                          "points": [[0, 0, 0]], "element_id": "w"})  # fmt: skip


def test_a_placed_tag_stands_outside_its_window_and_follows_it():
    """The workbench's Tag (placing.tag): Tag on Placement stands a window's tag 400 outside
    its host's exterior face (the wall's local -y); a clicked tag keeps its offset from the
    window's middle, so it moves with the window."""
    from tetragon.placing import tag

    plan = {"id": "p", "kind": "plan", "axis": "z", "position_mm": 1200,
            "detail": "architectural", "annotations": []}  # fmt: skip
    placed = tag(plan, [WALL, WINDOW], "win")["annotations"][-1]
    assert placed["offset_mm"] == [0, -550]  # 150 to the face, 400 past it
    clicked = tag(plan, [WALL, WINDOW], "win", (1900, 700))["annotations"][-1]
    assert clicked["offset_mm"] == [300, 700]
    for annotation in (placed, clicked):
        DrawingAnnotation.model_validate(annotation)
    project = {"elements": [WALL, {**WINDOW, "offset_mm": 3000}]}
    drawn = resolve_drawing({**plan, "annotations": [placed, clicked]}, project)["annotations"]
    assert [a["points"][0][:2] for a in drawn] == [[3600, -550], [3900, 700]]
    assert [a["text"] for a in drawn] == ["W01", "W01"]
    assert {a["align"] for a in drawn} == {"center"}  # a tag's text centred on its point
    with pytest.raises(ValueError, match="plans"):
        tag({**plan, "kind": "section"}, [WALL, WINDOW], "win")
    with pytest.raises(ValueError, match="No element"):
        tag(plan, [WALL], "win")


def test_a_tag_of_an_element_the_view_hides_is_left_out():
    """Revit hides a tag with its host: a plan hiding Windows (Visibility/Graphics) or this
    window (Hide in View) draws no tag of it."""
    tag = {"id": "t", "kind": "tag", "space": "model", "element_id": "win",
           "tag_label": "mark", "offset_mm": [0, 0], "points": [[1600, 0, 0]]}  # fmt: skip
    project = {"elements": [WALL, WINDOW]}
    for graphics in ({"hidden_categories": ["window"]}, {"hidden_elements": ["win"]}):
        drawn = resolve_drawing({"annotations": [tag], **graphics}, project)
        assert drawn["annotations"] == []
    assert len(resolve_drawing({"annotations": [tag]}, project)["annotations"]) == 1
