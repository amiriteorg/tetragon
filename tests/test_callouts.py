"""Revit's callouts: a closer view of a region of a plan, section or elevation, which marks it."""

import pytest
from pydantic import ValidationError

from tetragon import placing, ribbon, view_tools
from tetragon.models import Project

PLAN = {"id": "plan", "title": "Ground floor", "kind": "plan", "axis": "z",
        "position_mm": 1200, "scale": 100, "detail": "architectural"}  # fmt: skip
SECTION = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 3000,
           "direction": -1, "scale": 100, "detail": "architectural"}  # fmt: skip


def project(*drawings):
    return Project.model_validate(
        {"id": "c", "name": "Callouts",
         "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
         "drawings": list(drawings)}
    ).model_dump(mode="json")  # fmt: skip


def test_a_callout_of_a_plan_is_the_plan_cropped_to_its_region_closer():
    data = project(dict(PLAN, phase="existing", phase_filter="show_all"))
    callout = placing.callout(data, "plan", (2500, 3000), (1000, 1000))
    assert callout == {
        "kind": "plan", "axis": "z", "position_mm": 1200, "direction": 1,
        "detail": "architectural", "plan_mode": "cut", "phase": "existing",
        "phase_filter": "show_all",
        "id": "callout_1", "title": "Callout of Ground floor", "scale": 20, "paper": "A3",
        "crop_view": True, "crop_region_visible": True,
        "crop_region_mm": [1000, 1000, 2500, 3000], "callout_of": "plan",
    }  # fmt: skip
    data = project(*data["drawings"], callout)
    # A second is named on; a region too big for 1:20 on its paper gets the next scale.
    big = placing.callout(data, "plan", (0, 0), (12000, 3000))
    assert big["title"] == "Callout of Ground floor (1)" and big["scale"] == 50
    with pytest.raises(ValueError, match="at least 100 mm"):
        placing.callout(data, "plan", (0, 0), (50, 3000))
    with pytest.raises(ValueError, match="floor plan, section or elevation"):
        placing.callout(data, "nowhere", (0, 0), (500, 500))


def test_a_callout_of_a_section_is_cropped_across_it_and_up():
    """In a section the corners are in its own frame (across, as it looks, and up): along x
    looking toward +x (direction -1), across is the model's -y."""
    data = project(SECTION)
    callout = placing.callout(data, "aa", (-2000, 500), (-500, 2500))
    assert view_tools.crop_axes(callout) == (1, 2)
    assert callout["crop_region_mm"] == [500, 500, 2000, 2500]
    assert (callout["kind"], callout["axis"], callout["direction"]) == ("section", "x", -1)


def test_a_callout_is_cropped_of_a_view_of_its_own_kind():
    callout = placing.callout(project(PLAN), "plan", (0, 0), (1000, 1000))
    with pytest.raises(ValidationError, match="unknown view"):
        project(PLAN, dict(callout, callout_of="nowhere"))
    with pytest.raises(ValidationError, match="same kind of view"):
        project(PLAN, SECTION, dict(callout, callout_of="aa"))
    with pytest.raises(ValidationError, match="Crop View and a crop region"):
        project(PLAN, dict(callout, crop_view=False))
    create = dict(dict(ribbon.RIBBON)["View"])["Create"]
    assert ("Tetragon_Callout", "Callout", "ribbon-callout") in create


def test_deleting_a_view_deletes_its_callouts(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    data = project(PLAN)
    first = placing.callout(data, "plan", (0, 0), (1000, 1000))
    data = project(PLAN, first)
    second = placing.callout(data, "callout_1", (0, 0), (500, 500))
    service.workspace.save(Project.model_validate(project(PLAN, first, second)))
    saved = service.apply("c", 0, remove_drawings=["plan"])
    assert saved.drawings == []
