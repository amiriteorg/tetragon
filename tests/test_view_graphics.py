"""Revit's Visibility/Graphics saved with each view, and view templates
(tetragon.view_graphics)."""

import pytest
from pydantic import ValidationError

from tetragon import view_graphics as vg
from tetragon.edits import deleted
from tetragon.models import Project

ELEMENTS = [
    {"id": "w", "kind": "wall"}, {"id": "d", "kind": "door"},
    {"id": "win", "kind": "window"}, {"id": "s", "kind": "slab"},
]  # fmt: skip
SELECTED = {e["id"]: object() for e in ELEMENTS}


def project(**drawing):
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", **drawing}
    return {"elements": ELEMENTS, "drawings": [plan], "view_templates": [
        {"id": "vt", "name": "Furnishing", "hidden_categories": ["slab"],
         "halftone_categories": ["wall"]}]}  # fmt: skip


def test_a_view_hides_and_halftones_its_categories_and_elements():
    p = project(hidden_categories=["door"], halftone_categories=["wall"], hidden_elements=["win"])
    kept, styles = vg.filtered(SELECTED, None, p["drawings"][0], p)
    assert set(kept) == {"w", "s"}
    assert styles == {"w": "halftone"}
    # A phase's own style stays; what a view hides takes its style with it.
    kept, styles = vg.filtered(SELECTED, {"w": "demolished", "d": "halftone"}, p["drawings"][0], p)
    assert styles == {"w": "demolished"}
    plain = project()
    assert vg.filtered(SELECTED, None, plain["drawings"][0], plain) == (SELECTED, None)


def test_a_template_replaces_the_views_categories_but_not_its_hidden_elements():
    p = project(hidden_categories=["door"], hidden_elements=["win"], view_template="vt")
    graphics = vg.effective(p["drawings"][0], p)
    assert graphics == {"hidden_categories": ["slab"], "halftone_categories": ["wall"],
                        "hidden_elements": ["win"], "template": "vt"}  # fmt: skip
    kept, _ = vg.filtered(SELECTED, None, p["drawings"][0], p)
    assert set(kept) == {"w", "d"}
    with pytest.raises(ValueError, match="view template vt"):
        vg.graphics_set(p, "plan", hide=["door"])
    assert vg.graphics_set(p, "plan", unhide_elements=["win"])["hidden_elements"] == []


def test_graphics_set_changes_lists_and_refuses_nonsense():
    p = project(hidden_categories=["door"])
    record = vg.graphics_set(p, "plan", hide=["slab"], show=["door"], halftone=["wall"],
                             hide_elements=["win"])  # fmt: skip
    assert record["hidden_categories"] == ["slab"]
    assert record["halftone_categories"] == ["wall"] and record["hidden_elements"] == ["win"]
    with pytest.raises(ValueError, match="Unknown categories"):
        vg.graphics_set(p, "plan", hide=["room"])
    with pytest.raises(ValueError, match="both"):
        vg.graphics_set(p, "plan", hide=["door"], show=["door"])
    with pytest.raises(ValueError, match="No elements"):
        vg.graphics_set(p, "plan", hide_elements=["nope"])


def test_templates_from_a_view_and_assigned():
    p = project(hidden_categories=["door"], halftone_categories=["slab"])
    template = vg.template_from(p, "plan", "Presentation")
    assert template == {"id": "vt_presentation", "name": "Presentation",
                        "hidden_categories": ["door"], "halftone_categories": ["slab"]}  # fmt: skip
    (assigned,) = vg.template_assigned(p, "vt", ["plan"])
    assert assigned["view_template"] == "vt"
    (removed,) = vg.template_assigned({**p, "drawings": [assigned]}, None, ["plan"])
    assert "view_template" not in removed
    with pytest.raises(ValueError, match="No view template"):
        vg.template_assigned(p, "nope", ["plan"])


def test_the_model_checks_categories_and_templates(project_data):
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z"}
    with pytest.raises(ValidationError, match="Unknown categories"):
        Project.model_validate({**project_data, "drawings": [{**plan, "hidden_categories": ["x"]}]})
    with pytest.raises(ValidationError, match="Unknown view templates"):
        Project.model_validate({**project_data, "drawings": [{**plan, "view_template": "vt"}]})
    saved = Project.model_validate({**project_data, "drawings": [plan]}).model_dump(mode="json")
    assert "hidden_categories" not in saved["drawings"][0]  # unused: left out of files
    assert "view_templates" not in saved


def test_deleting_an_element_takes_it_out_of_hide_in_view(project_data):
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z",
            "hidden_elements": ["window"]}  # fmt: skip
    data = Project.model_validate({**project_data, "drawings": [plan]}).model_dump(mode="json")
    (changed,) = deleted(data, ["window"])["drawings"]
    assert changed["hidden_elements"] == []


def test_a_live_view_hides_what_its_drawing_hides_and_gives_back_the_last_views():
    p = project(hidden_categories=["door"], halftone_categories=["wall"], hidden_elements=["s"])
    hidden, halftone = vg.live_ids(p["drawings"][0], p)
    assert hidden == {"d", "s"} and halftone == {"w"}
    assert vg.live_ids(None, p) == (set(), set())  # the {3D} view: nothing of a drawing's
    # Switching from a view that hid the door and the window to this one: the window shows
    # again, the door stays hidden, the slab hides (the wall, not visible, isn't touched).
    applied = {"hidden": {"d", "win"}, "halftone": set()}
    change = vg.live_changes(applied, {"hidden": hidden, "halftone": halftone},
                             visible={"w", "s"})  # fmt: skip
    assert change["show"] == {"win"} and change["hide"] == {"s"}
    assert change["halftone"] == {"w"} and change["unhalftone"] == set()
    assert change["applied"] == {"hidden": {"d", "s"}, "halftone": {"w"}}
    back = vg.live_changes(change["applied"], {"hidden": set(), "halftone": set()}, {"w"})
    assert back["show"] == {"d", "s"} and back["unhalftone"] == {"w"}


def test_a_plans_underlay_level_is_halftone_live():
    p = project()
    p["elements"] = [{**e, "storey": "g"} for e in ELEMENTS] + [
        {"id": "up", "kind": "wall", "storey": "f"}]  # fmt: skip
    hidden, halftone = vg.live_ids({**p["drawings"][0], "underlay": "g"}, p)
    assert halftone == {"w", "d", "win", "s"} and not hidden
