"""Revit's phasing over two phases (tetragon.phasing, the phase fields in tetragon.models)."""

import pytest
from pydantic import ValidationError

from tetragon import phasing
from tetragon.architectural_drawings import dashed, halftone, phase_layers
from tetragon.models import Project


def house(**changes):
    """A 6 × 4 m room: four existing walls, a window in the south wall, a partition and a
    roof capping the north wall; `changes` {id: {field: value}} phase them."""
    walls = [
        ("south", (0, 0), (6000, 0)), ("east", (6000, 0), (6000, 4000)),
        ("north", (6000, 4000), (0, 4000)), ("west", (0, 4000), (0, 0)),
    ]  # fmt: skip
    elements = [
        {"kind": "wall", "id": id, "storey": "g", "start": a, "end": b, "height_mm": 2800,
         "thickness_mm": 300}
        for id, a, b in walls
    ]  # fmt: skip
    elements += [
        {"kind": "window", "id": "window", "storey": "g", "host": "south", "offset_mm": 1000,
         "width_mm": 1200, "height_mm": 1200, "sill_mm": 900},
        {"kind": "wall", "id": "partition", "storey": "g", "start": [3000, 150],
         "end": [3000, 3850], "height_mm": 2800, "thickness_mm": 100, "role": "interior"},
        {"kind": "roof", "id": "roof", "storey": "g", "origin": [-300, -300],
         "length_mm": 6600, "width_mm": 4600, "eaves_mm": 2800, "roof_type": "flat", "pitch_deg": 0,
         "overhang_mm": 0},
    ]  # fmt: skip
    for element in elements:
        element.update(changes.get(element["id"], {}))
    return {
        "id": "phased",
        "name": "Phased",
        "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 2800}],
        "elements": elements,
    }


DEMOLISHED = {"phase_demolished": "new"}
NEW = {"phase_created": "new"}


def test_phase_fields_are_left_out_at_their_defaults_and_kept_otherwise():
    """An unphased model writes as before; phases round-trip; a view's phase and filter too."""
    plain = Project.model_validate(house()).model_dump(mode="json")
    assert not any("phase_created" in e or "phase_demolished" in e for e in plain["elements"])
    data = house(window=DEMOLISHED)
    data["elements"].append(
        {"kind": "door", "id": "door", "storey": "g", "host": "south", "offset_mm": 1000,
         "width_mm": 900, "height_mm": 2100, **NEW}
    )  # fmt: skip
    data["drawings"] = [
        {"id": "demo", "title": "Demolition", "kind": "plan", "axis": "z", "position_mm": 1200,
         "phase_filter": "show_previous_demo"},
        {"id": "plain", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200},
    ]  # fmt: skip
    dumped = Project.model_validate(data).model_dump(mode="json")
    elements = {e["id"]: e for e in dumped["elements"]}
    assert elements["window"]["phase_demolished"] == "new"
    assert "phase_created" not in elements["window"]
    assert elements["door"]["phase_created"] == "new" and "phase_demolished" not in elements["door"]
    drawings = {d["id"]: d for d in dumped["drawings"]}
    assert drawings["demo"]["phase_filter"] == "show_previous_demo"
    assert "phase" not in drawings["demo"] and "phase_filter" not in drawings["plain"]


def test_hosted_elements_follow_their_hosts_phases():
    """A new door may go in an existing wall, where a demolished window was (the two never
    stand together); not where the window stays. Only an existing element is demolished; an
    existing window can't stand in a new wall; a demolished wall's window goes with it."""
    door = {"kind": "door", "id": "door", "storey": "g", "host": "south", "offset_mm": 1000,
            "width_mm": 900, "height_mm": 2100, **NEW}  # fmt: skip
    data = house(window=DEMOLISHED)
    data["elements"].append(door)
    Project.model_validate(data)
    data = house()
    data["elements"].append(door)
    with pytest.raises(ValidationError, match="Overlapping openings"):
        Project.model_validate(data)
    with pytest.raises(ValidationError, match="only an existing element is demolished"):
        Project.model_validate(house(partition={**NEW, **DEMOLISHED}))
    with pytest.raises(ValidationError, match="can't stand in new south"):
        Project.model_validate(house(south=NEW))
    with pytest.raises(ValidationError, match="its host south is demolished"):
        Project.model_validate(house(south=DEMOLISHED))
    Project.model_validate(house(south=DEMOLISHED, window=DEMOLISHED))


def test_status_follows_revits_rules_relative_to_the_views_phase():
    existing, gone, new = {}, DEMOLISHED, NEW
    assert [phasing.status(e, "new") for e in (existing, gone, new)] == [
        "existing", "demolished", "new"
    ]  # fmt: skip
    # In a view of the existing phase, what stood then was built in it: New; later work isn't.
    assert [phasing.status(e, "existing") for e in (existing, gone, new)] == ["new", "new", None]
    assert phasing.FILTERS["show_previous_demo"] == {
        "existing": "halftone", "demolished": "demolished"
    }  # fmt: skip


def test_each_phase_has_its_own_building_and_drops_links_to_what_isnt_there():
    """The proposal leaves out what is demolished; the building as it stood, what is new.
    A wall capped by a roof that is replaced loses the cap in the phase without it."""
    data = house(window=DEMOLISHED, roof=DEMOLISHED, partition=NEW)
    data["elements"][2]["cap_by"] = ["roof"]
    assert phasing.phased(data) and not phasing.phased(house())
    assert phasing.proposal(house()) is not None
    proposal = phasing.state(data, "new")
    assert {e["id"] for e in proposal["elements"]} == {
        "south", "east", "north", "west", "partition"
    }  # fmt: skip
    assert next(e for e in proposal["elements"] if e["id"] == "north")["cap_by"] == []
    stood = phasing.state(data, "existing")
    assert {e["id"] for e in stood["elements"]} == {
        "south", "east", "north", "west", "window", "roof"
    }  # fmt: skip
    assert next(e for e in stood["elements"] if e["id"] == "north")["cap_by"] == ["roof"]
    plain = house()
    assert phasing.proposal(plain) is plain
    Project.model_validate(dict(proposal))
    Project.model_validate(dict(stood))


def test_views_draw_each_element_from_its_phases_building_with_its_filters_style():
    data = house(window=DEMOLISHED, partition=NEW)
    view = phasing.view_elements
    # The proposal, complete: every standing element by category, from the proposal.
    plan = view(data, {"phase": "new"})
    assert "window" not in plan and plan["partition"] == ("new", "by_category")
    assert plan["south"] == ("new", "by_category")
    # The demolition plan (Revit: New Construction, Show Previous + Demo): what stays
    # halftone, from the proposal; what goes dashed, from the building as it stood; no new.
    demo = view(data, {"phase": "new", "phase_filter": "show_previous_demo"})
    assert demo == {
        "south": ("new", "halftone"), "east": ("new", "halftone"),
        "north": ("new", "halftone"), "west": ("new", "halftone"),
        "roof": ("new", "halftone"), "window": ("existing", "demolished"),
    }  # fmt: skip
    assert phasing.styles(data, {"phase_filter": "show_previous_demo"})["window"] == "demolished"
    assert phasing.needs_existing(data, {"phase_filter": "show_previous_demo"})
    assert not phasing.needs_existing(data, {"phase": "new"})
    # The building as it stood: all of it, as it was, from its own building.
    existing = view(data, {"phase": "existing"})
    assert set(existing) == {"south", "east", "north", "west", "window", "roof"}
    assert {source for source, _ in existing.values()} == {"existing"}
    assert phasing.needs_existing(data, {"phase": "existing"})
    # An unphased model never needs a second building, whatever the view.
    assert not phasing.needs_existing(house(), {"phase": "existing"})
    assert phasing.styles(house(), {"phase_filter": "show_all"}) == {
        id: "halftone" for id in ("south", "east", "north", "west", "window", "partition", "roof")
    }


def test_overridden_ink_is_halftone_or_dashed_in_attributes_every_renderer_draws():
    assert halftone('<path stroke="#202b30" fill="#000000"/>') == (
        '<path stroke="#909598" fill="#808080"/>'
    )
    assert halftone('<g stroke="rgb(0, 0, 0)">') == '<g stroke="rgb(128, 128, 128)">'
    cut = '<path class="cut" data-element="w" d="M0,0" fill="#e6e8e8" stroke="#202b30"/>'
    hatch = '<path class="material-hatch" d="M0,0" fill="none" stroke="#acb3b5"/>'
    projection = '<g class="projection" transform="scale(0.01)"><path d="M0,0"/></g>'
    out = dashed(cut + hatch, 100)  # paper millimetres
    assert 'class="material-hatch"' not in out
    assert '<path class="cut" stroke-dasharray="1.5 1" data-element="w"' in out
    assert 'fill="none"' in out and 'fill="#e6e8e8"' not in out
    # A projection draws in model units, its dashes scaled to match.
    assert dashed(projection, 100).startswith('<g class="projection" stroke-dasharray="150 100" ')
    layers = phase_layers(
        {"a": 1, "b": 2, "c": 3}, {"a": "halftone", "b": "demolished"}, 100,
        lambda group: "".join(f'<path class="cut" data-element="{id}" fill="#000000"/>'
                              for id in group),
    )  # fmt: skip
    assert layers[0].startswith('<g class="phase-existing"><path class="cut" data-element="a"')
    assert layers[1].startswith('<g class="phase-demolished"><path class="cut" stroke-dasharray')
    assert layers[2] == '<path class="cut" data-element="c" fill="#000000"/>'


def test_a_phased_projects_standard_views_add_the_existing_and_demolition_sets():
    """From the proposal's plans and facades: the building as it stands (E-) and the
    demolition set (D-, Show Previous + Demo). No site plan or sections of them; another
    prefix leads them (BE-, BD-). An unphased project gets the views it always did."""
    from tetragon.documentation import standard_views

    plain = [v["id"] for v in standard_views(Project.model_validate(house()))]
    assert not any(v.startswith(("existing_", "demolition_")) for v in plain)
    views = {v["id"]: v for v in standard_views(Project.model_validate(house(window=DEMOLISHED)))}
    assert set(views) == set(plain) | {
        f"{phase}_{view}" for phase in ("existing", "demolition") for view in (
            "plan_g", "facade_x_minus", "facade_x_plus", "facade_y_minus", "facade_y_plus")
    }  # fmt: skip
    assert views["existing_plan_g"]["phase"] == "existing"
    assert views["existing_plan_g"]["sheet_number"] == "E-101"
    assert views["demolition_facade_x_plus"]["phase_filter"] == "show_previous_demo"
    assert views["demolition_facade_x_plus"]["sheet_number"] == "D-202"
    other = standard_views(Project.model_validate(house(window=DEMOLISHED)), prefix="B")
    assert {v["sheet_number"] for v in other} >= {"B-101", "BE-101", "BD-101"}


def test_agents_demolish_and_set_phases_with_hosted_elements_following(tmp_path):
    """demolish takes an existing wall's window with it, as Revit's Demolish does; set_phase
    marks a door put in its place as new, and undoes a demolition; a new element isn't
    demolished, and a hosted element can't stand once its host is gone. The CLI does the
    same."""
    import json
    import subprocess
    import sys

    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(house()))
    project = service.demolish("phased", 0, ["window"])
    assert {e.id: e.phase_demolished for e in project.elements}["window"] == "new"
    # Placed as existing, beside the window; set_phase marks it new work.
    door = {"kind": "door", "id": "door", "storey": "g", "host": "south", "offset_mm": 3500,
            "width_mm": 900, "height_mm": 2100}  # fmt: skip
    project = service.apply("phased", 1, elements=[door])
    project = service.set_phase("phased", 2, ["door"], created="new")
    phases = {e.id: (e.phase_created, e.phase_demolished) for e in project.elements}
    assert phases["door"] == ("new", "none") and phases["window"] == ("existing", "new")
    with pytest.raises(ValidationError, match="only an existing element is demolished"):
        service.demolish("phased", 3, ["door"])
    with pytest.raises(ValueError, match="Unknown elements"):
        service.demolish("phased", 3, ["nothing"])
    with pytest.raises(ValueError, match="Give the phase"):
        service.set_phase("phased", 3, ["door"])
    # Demolishing the north wall takes nothing else; the roof capping it stays.
    project = service.demolish("phased", 3, ["north", "partition"])
    gone = {e.id for e in project.elements if e.phase_demolished == "new"}
    assert gone == {"window", "north", "partition"}
    project = service.set_phase("phased", 4, ["partition"], demolished="none")
    assert {e.id for e in project.elements if e.phase_demolished == "new"} == {"window", "north"}

    def run(*args):
        result = subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), *args],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        return {e["id"]: e for e in json.loads(result.stdout)["elements"]}

    # The south wall hosts the new door: it can't go until the door is moved or deleted.
    with pytest.raises(ValueError, match="south hosts new door"):
        service.demolish("phased", 5, ["south"])
    assert run("demolish", "phased", "east", "--revision", "5")["east"]["phase_demolished"] == "new"
    elements = run("set-phase", "phased", "east", "--revision", "6", "--demolished", "none")
    assert "phase_demolished" not in elements["east"]


def test_a_phase_sets_plan_marks_only_its_own_sets_views():
    """The package's three sets share their facades' places: each plan marks its own set's
    facades, not all three under one long name; a plan without a phase set's drawing (the
    live view of a model) marks every view, as before."""
    from tetragon.view_tools import view_markers

    facade = {"kind": "elevation", "axis": "y", "direction": -1}
    drawings = [
        {"id": "south", "title": "South", **facade},
        {"id": "existing_south", "title": "South - existing", **facade, "phase": "existing"},
        {"id": "demolition_south", "title": "South - demolition", **facade,
         "phase_filter": "show_previous_demo"},
        {"id": "section", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 2000},
    ]  # fmt: skip
    box, project = (0, 0, 6000, 4000), {"drawings": drawings}

    def labels(plan):
        return sorted(m["label"] for m in view_markers(project, box, 400, plan=plan))

    assert labels({"kind": "plan"}) == ["A-A", "South"]
    assert labels({"kind": "plan", "phase": "existing"}) == ["South - existing"]
    demolition = {"kind": "plan", "phase_filter": "show_previous_demo"}
    assert labels(demolition) == ["South - demolition"]
    assert labels(None) == ["A-A", "South / South - existing / South - demolition"]


def test_phases_are_an_instances_own_never_its_types():
    """Revit's Phase Created and Phase Demolished are instance properties: a family type never
    carries them (Edit Type would rephase every instance of the type, and a saved family would
    hold a phase), and the Properties palette shows them under Phasing as Revit names them."""
    from tetragon.library import family_schema, type_keys
    from tetragon.properties import palette

    for kind in ("wall", "window", "door", "slab", "roof", "balcony", "sweep", "dormer"):
        assert not {"phase_created", "phase_demolished"} & set(type_keys(kind)), kind
    window = Project.model_validate(house(window=DEMOLISHED)).model_dump(mode="json")
    record = next(e for e in window["elements"] if e["id"] == "window")
    groups = dict(palette([record], {"window": family_schema("window")}, window["storeys"]))
    rows = {r["key"]: r for r in groups["Phasing"]}
    created, gone = rows["phase_created"], rows["phase_demolished"]
    assert (created["label"], created["value"], created["editable"]) == (
        "Phase Created", "existing", True
    )  # fmt: skip
    assert created["spec"]["labels"] == ["Existing", "New Construction"]
    assert (gone["label"], gone["value"]) == ("Phase Demolished", "new")
    assert gone["spec"]["labels"] == ["None", "New Construction"]


def test_what_the_workbench_places_in_a_phased_project_is_new_construction():
    """As Revit places in a New Construction view: once a project has phases, an element new
    to it is new work, a copy of an existing or demolished one too; an edit of an existing
    element keeps its phase. Without phases, nothing changes."""
    plain = house()
    door = {"kind": "door", "id": "door", "storey": "g", "host": "south", "offset_mm": 3500,
            "width_mm": 900, "height_mm": 2100}  # fmt: skip
    assert phasing.placed(plain, [door]) == [door]
    project = house(window=DEMOLISHED)
    moved = dict(project["elements"][0], end=[6100, 0])
    copy = dict(next(e for e in project["elements"] if e["id"] == "window"), id="window_2")
    marked = {"kind": "door", "id": "old_door", "storey": "g", "host": "west", "offset_mm": 500,
              "width_mm": 900, "height_mm": 2100, "phase_created": "existing"}  # fmt: skip
    out = {e["id"]: e for e in phasing.placed(project, [door, moved, copy, marked])}
    assert out["door"]["phase_created"] == "new"
    assert "phase_created" not in out["south"] and out["south"]["end"] == [6100, 0]
    assert out["window_2"]["phase_created"] == "new" and "phase_demolished" not in out["window_2"]
    assert out["old_door"]["phase_created"] == "new"
