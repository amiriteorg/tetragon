"""Revit's design options (tetragon.design_options, the option fields in tetragon.models)."""

import pytest
from pydantic import ValidationError

from tetragon import design_options
from tetragon.models import Project

BALCONIES = {
    "id": "balconies",
    "name": "Street balconies",
    "options": [{"id": "wide", "name": "One wide"}, {"id": "pair", "name": "A pair"}],
    "primary": "wide",
}


def house():
    """A 6 × 4 m room whose south wall takes one wide window (option "wide", primary) or a
    pair (option "pair") in the same place; a partition in "pair" is trimmed by the main
    model's east wall and trims nothing."""
    walls = [
        ("south", (0, 0), (6000, 0)), ("east", (6000, 0), (6000, 4000)),
        ("north", (6000, 4000), (0, 4000)), ("west", (0, 4000), (0, 0)),
    ]  # fmt: skip
    elements = [
        {"kind": "wall", "id": id, "storey": "g", "start": a, "end": b, "height_mm": 2800,
         "thickness_mm": 300}
        for id, a, b in walls
    ]  # fmt: skip
    window = {"kind": "window", "storey": "g", "host": "south", "height_mm": 1200,
              "sill_mm": 900}  # fmt: skip
    elements += [
        dict(window, id="wide", offset_mm=1000, width_mm=3000, design_option="wide"),
        dict(window, id="left", offset_mm=1000, width_mm=1200, design_option="pair"),
        dict(window, id="right", offset_mm=2800, width_mm=1200, design_option="pair"),
        {"kind": "wall", "id": "partition", "storey": "g", "start": [2500, 150],
         "end": [2500, 3850], "height_mm": 2800, "thickness_mm": 100, "role": "interior",
         "design_option": "pair"},
    ]  # fmt: skip
    elements[1]["trim_by"] = ["partition"]  # the east wall names an option's wall
    return {
        "id": "options",
        "name": "Options",
        "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 2800}],
        "elements": elements,
        "option_sets": [BALCONIES],
        "drawings": [
            {
                "id": "pair_detail",
                "title": "Pair",
                "kind": "plan",
                "axis": "z",
                "position_mm": 1200,
                "element_ids": ["left", "right"],
            },
        ],  # fmt: skip
    }


def ids(project):
    return sorted(e["id"] for e in project["elements"])


def test_alternative_windows_in_two_options_may_stand_in_one_place():
    """The options of a set are alternatives: their windows don't overlap each other, but a
    window of the main model in the same place overlaps both."""
    project = Project.model_validate(house()).model_dump(mode="json")
    assert "design_option" not in project["elements"][0]  # the main model's, left out
    clash = house()
    clash["elements"][5].pop("design_option")  # "left" in the main model
    with pytest.raises(ValidationError, match="Overlapping openings"):
        Project.model_validate(clash)


def test_a_design_is_the_main_model_and_one_option_of_each_set():
    project = house()
    primary = design_options.state(project)
    assert ids(primary) == ["east", "north", "south", "west", "wide"]
    east = next(e for e in primary["elements"] if e["id"] == "east")
    assert east["trim_by"] == []  # the other option's partition isn't there to trim it
    assert primary["drawings"] == []  # the pair's detail shows only the other option
    pair = design_options.state(project, {"balconies": "pair"})
    assert ids(pair) == ["east", "left", "north", "partition", "right", "south", "west"]
    assert pair["drawings"][0]["element_ids"] == ["left", "right"]
    Project.model_validate(primary), Project.model_validate(pair)
    with pytest.raises(ValueError, match="has no option"):
        design_options.state(project, {"balconies": "three"})
    with pytest.raises(ValueError, match="No option set"):
        design_options.state(project, {"dormers": "pair"})
    plain = {k: v for k, v in project.items() if k != "option_sets"}
    assert design_options.state(plain) is plain


def test_an_option_is_named_and_must_exist_and_hold_what_it_hosts():
    bad = house()
    bad["elements"][4]["design_option"] = "three"
    with pytest.raises(ValidationError, match="unknown design option three"):
        Project.model_validate(bad)
    hosted = house()
    hosted["elements"].append(
        {"kind": "door", "id": "door", "storey": "g", "host": "partition", "offset_mm": 500,
         "width_mm": 900, "height_mm": 2100}
    )  # fmt: skip
    with pytest.raises(ValidationError, match="its host partition is in option pair"):
        Project.model_validate(hosted)
    twice = house()
    twice["option_sets"] = [BALCONIES, dict(BALCONIES, id="again")]
    with pytest.raises(ValidationError, match="must be unique"):
        Project.model_validate(twice)
    with pytest.raises(ValidationError, match="isn't one of its options"):
        Project.model_validate(dict(house(), option_sets=[dict(BALCONIES, primary="three")]))
    assert design_options.label(house(), "wide") == "Street balconies : One wide (primary)"
    assert design_options.label(house(), "pair") == "Street balconies : A pair"
    assert design_options.label(house(), None) == "Main Model"


def test_revits_option_commands():
    project = house()
    # New Option Set, then a third option: the primary stays as it was.
    roof = design_options.with_set(project, "roof", "Roof", [{"id": "flat", "name": "Flat"}])
    assert roof["option_sets"][-1]["primary"] == "flat"
    three = design_options.with_set(
        project, "balconies", "Street balconies",
        [*BALCONIES["options"], {"id": "none", "name": "None"}],
    )  # fmt: skip
    assert three["option_sets"][0]["primary"] == "wide"
    Project.model_validate(three)
    with pytest.raises(ValueError, match="hold elements"):
        design_options.with_set(project, "balconies", "B", [{"id": "wide", "name": "W"}])
    # Add to Set takes what the element hosts with it; back to the main model too.
    records = design_options.assigned(three, ["north"], "none")
    assert [r["id"] for r in records] == ["north"] and records[0]["design_option"] == "none"
    (back,) = design_options.assigned(project, ["wide"], None)
    assert "design_option" not in back
    # Make Primary, Accept Primary, Delete.
    paired = design_options.made_primary(project, "pair")
    assert ids(design_options.state(paired)) == ids(
        design_options.state(project, {"balconies": "pair"})
    )
    accepted = Project.model_validate(design_options.accepted(paired, "balconies"))
    data = accepted.model_dump(mode="json")
    assert "option_sets" not in data and "wide" not in ids(data)
    assert all("design_option" not in e for e in data["elements"])
    assert next(e for e in data["elements"] if e["id"] == "east")["trim_by"] == ["partition"]
    with pytest.raises(ValueError, match="primary option of balconies"):
        design_options.deleted(project, "wide")
    gone = Project.model_validate(design_options.deleted(project, "pair")).model_dump(mode="json")
    assert ids(gone) == ["east", "north", "south", "west", "wide"]
    assert [o["id"] for o in gone["option_sets"][0]["options"]] == ["wide"]


def test_a_build_refuses_a_design_of_sets_the_project_hasnt_got(tmp_path, project_data):
    from tetragon.config import Settings
    from tetragon.engine import build
    from tetragon.storage import Workspace

    project = Project.model_validate(project_data)
    with pytest.raises(ValueError, match="No option set balconies"):
        build(Settings(workspace=tmp_path), Workspace(tmp_path), project, ["fcstd"],
              {"balconies": "pair"})  # fmt: skip


def test_the_cli_reads_a_design_from_its_option_arguments():
    from tetragon.cli import design_choice

    assert design_choice([]) is None
    assert design_choice(["balconies=pair", "roof=flat"]) == {"balconies": "pair", "roof": "flat"}
    with pytest.raises(ValueError, match="SET=OPTION"):
        design_choice(["balconies"])


def test_agents_set_options_from_the_cli(tmp_path):
    """The CLI's option-set, design-option, make-primary, delete-option and accept-primary,
    each at the project's revision."""
    import json
    import subprocess
    import sys

    from tetragon.storage import Workspace

    plain = house()
    plain.pop("option_sets"), plain.pop("drawings")
    plain["elements"] = [
        {k: v for k, v in e.items() if k not in ("design_option", "trim_by")}
        for e in plain["elements"]
        if e["id"] in ("south", "east", "north", "west", "left")
    ]  # fmt: skip
    revision = Workspace(tmp_path).save(Project.model_validate(plain)).revision

    def cli(*args):
        nonlocal revision
        done = subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), *args,
             "--revision", str(revision)],
            capture_output=True, text=True,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
        result = json.loads(done.stdout)
        revision = result["revision"]
        return result

    cli("option-set", "options", "balconies", "Street balconies", "wide:One wide", "pair:A pair")
    project = cli("design-option", "options", "left", "--option", "pair")
    assert next(e for e in project["elements"] if e["id"] == "left")["design_option"] == "pair"
    assert project["option_sets"][0]["primary"] == "wide"
    project = cli("make-primary", "options", "pair")
    assert project["option_sets"][0]["primary"] == "pair"
    project = cli("delete-option", "options", "wide")
    assert [o["id"] for o in project["option_sets"][0]["options"]] == ["pair"]
    project = cli("accept-primary", "options", "balconies")
    assert "option_sets" not in project and "left" in ids(project)
    assert all("design_option" not in e for e in project["elements"])


def test_an_option_is_an_instances_own_never_its_types():
    """Revit's Design Option is an instance property: no family type carries it, and the
    Type Selector doesn't move an element into another option."""
    from tetragon import properties
    from tetragon.library import type_keys

    for kind in ("wall", "window", "door", "slab", "roof", "balcony", "sweep", "dormer"):
        assert "design_option" not in type_keys(kind), kind
    elements = Project.model_validate(house()).model_dump(mode="json")["elements"]
    (switched,) = properties.switched(elements, ["wide"], "left")
    assert switched["width_mm"] == 1200 and switched["design_option"] == "wide"
    from tetragon.library import family_schema

    wide = next(e for e in elements if e["id"] == "wide")
    groups = properties.palette([wide], {"window": family_schema("window")}, house()["storeys"])
    rows = {r["key"]: (g, r) for g, members in groups for r in members}
    group, row = rows["design_option"]
    assert (group, row["label"], row["value"], row["editable"]) == (
        "Identity Data", "Design Option", "wide", False
    )  # fmt: skip


def test_the_workbench_names_new_sets_and_options_as_revit_does():
    project = house()
    set_id, name, options = design_options.new_set(project, " Roof terraces ")
    assert (set_id, name, options) == ("roof_terraces", "Roof terraces",
                                       [{"id": "roof_terraces_1", "name": "Option 1"}])  # fmt: skip
    clash = design_options.new_set(project, "Balconies")  # the set "balconies" is taken
    assert clash[0] == "balconies_2"
    with pytest.raises(ValueError, match="Name the option set"):
        design_options.new_set(project, "  ")
    grown = design_options.new_option(project, "balconies")
    assert [o["name"] for o in grown] == ["One wide", "A pair", "Option 3"]
    assert grown[-1]["id"] == "balconies_3"
    assert design_options.option_set_args("options", "balconies", "Street balconies", grown,
                                          "wide") == [
        "option-set", "options", "balconies", "Street balconies", "wide:One wide",
        "pair:A pair", "balconies_3:Option 3", "--primary", "wide",
    ]  # fmt: skip
    assert design_options.choices(project) == [
        ("Main Model", None),
        ("Street balconies : One wide (primary)", "wide"),
        ("Street balconies : A pair", "pair"),
    ]
    Project.model_validate(design_options.with_set(project, "balconies", "Street balconies",
                                                   grown))  # fmt: skip


def test_an_option_being_edited_shows_in_its_set_and_takes_what_is_placed():
    """Revit's Edit Selected: the live model shows the option being edited (the other sets
    their primary), and what is placed meanwhile goes into it; the main model's is as built."""
    project = house()
    assert design_options.editing(project, None) == {}
    assert design_options.editing(project, "pair") == {"balconies": "pair"}
    shown = design_options.state(project, design_options.editing(project, "pair"))
    assert {"left", "right", "partition"} <= {e["id"] for e in shown["elements"]}
    assert "wide" not in {e["id"] for e in shown["elements"]}
    with pytest.raises(ValueError, match="no design option"):
        design_options.editing(project, "narrow")
    sill = {"kind": "window", "id": "sill", "storey": "g", "host": "north", "offset_mm": 2000,
            "width_mm": 900, "height_mm": 1200, "sill_mm": 900}  # fmt: skip
    moved = dict(project["elements"][0], start=[0, -100])  # the main model's south wall
    own = dict(sill, id="own", design_option="wide")
    placed = design_options.placed(project, [sill, moved, own], "pair")
    assert placed[0]["design_option"] == "pair"  # new: into the option being edited
    assert "design_option" not in placed[1]  # the main model's wall stays in it
    assert placed[2]["design_option"] == "wide"  # a new one naming its own keeps it
    assert design_options.placed(project, [sill], None) == [sill]
