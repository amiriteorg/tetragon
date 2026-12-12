"""Revit's Model Groups (tetragon.model_groups): create, place, sync from an edited instance and
ungroup, the project contract and the service."""

import math

import pytest
from pydantic import ValidationError

from tetragon import model_groups, placing
from tetragon.models import Project

STOREY = {"id": "l0", "name": "Level 0", "elevation_mm": 0, "height_mm": 3000}
WALLS = [
    {"id": "w1", "kind": "wall", "storey": "l0", "start": [0, 0], "end": [2000, 0],
     "height_mm": 2400, "thickness_mm": 100},
    {"id": "w2", "kind": "wall", "storey": "l0", "start": [2000, 0], "end": [2000, 1500],
     "height_mm": 2400, "thickness_mm": 100},
]  # fmt: skip
DOOR = {"id": "d1", "kind": "door", "storey": "l0", "host": "w1", "offset_mm": 1000,
        "width_mm": 800, "height_mm": 2100, "sill_mm": 0}  # fmt: skip
ELEMENTS = [*WALLS, DOOR]


def project(elements):
    return Project.model_validate(
        {"id": "p", "name": "Groups", "storeys": [STOREY], "elements": elements}
    )


def merged(elements, records, remove=()):
    by_id = {e["id"]: e for e in elements if e["id"] not in set(remove)}
    by_id.update({r["id"]: r for r in records})
    return list(by_id.values())


def test_a_group_takes_its_walls_doors_and_names_its_first_instance():
    records = model_groups.grouped(ELEMENTS, ["w1", "w2"], "Bath pod")
    assert sorted(r["id"] for r in records) == ["d1", "w1", "w2"]  # the door with its wall
    membership = records[0]["group"]
    assert membership == {"id": "group_1", "name": "Bath pod", "instance": "group_1_1",
                          "origin": [1000.0, 750.0], "rotation_deg": 0.0}  # fmt: skip
    project(merged(ELEMENTS, records))  # valid
    with pytest.raises(ValueError, match="already belong"):
        model_groups.grouped(merged(ELEMENTS, records), ["w1"], "Again")
    with pytest.raises(ValueError, match="needs a name"):
        model_groups.grouped(ELEMENTS, ["w1"], " ")


def test_a_placed_instance_is_a_turned_copy_at_its_origin():
    elements = merged(ELEMENTS, model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod"))
    copies = model_groups.placed(elements, "group_1", (10000, 0), 90)
    assert len(copies) == 3 and {c["group"]["instance"] for c in copies} == {"group_1_2"}
    wall = next(c for c in copies if c["kind"] == "wall" and c["end"][1] - c["start"][1] > 1000)
    # w1 ran (0,0)->(2000,0): from the origin (1000, 750) it is (-1000,-750)->(1000,-750);
    # turned a quarter about (10000, 0): (10750,-1000)->(10750,1000).
    assert wall["start"] == pytest.approx([10750, -1000]) and wall["end"] == pytest.approx(
        [10750, 1000]
    )
    door = next(c for c in copies if c["kind"] == "door")
    assert door["host"] == wall["id"] and "name" not in door
    project(merged(elements, copies))


def test_sync_rebuilds_the_other_instances_from_the_edited_one():
    elements = merged(ELEMENTS, model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod"))
    elements = merged(elements, model_groups.placed(elements, "group_1", (10000, 0), 90))
    elements = merged(elements, model_groups.placed(elements, "group_1", (0, 10000)))
    # Edit the first instance: its door 200 wider.
    elements = [{**e, "width_mm": 1000} if e["id"] == "d1" else e for e in elements]
    made, remove = model_groups.synced(elements, "group_1_1")
    assert len(remove) == 6 and len(made) == 6
    elements = merged(elements, made, remove)
    doors = [e for e in elements if e["kind"] == "door"]
    assert [d["width_mm"] for d in doors] == [1000, 1000, 1000]
    instances = model_groups.groups(elements)["group_1"]["instances"]
    assert list(instances) == ["group_1_1", "group_1_2", "group_1_3"]
    assert instances["group_1_2"]["rotation_deg"] == 90
    assert all(len(i["ids"]) == 3 for i in instances.values())
    project(elements)


def test_ungroup_frees_one_instance_and_copies_leave_the_group():
    elements = merged(ELEMENTS, model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod"))
    elements = merged(elements, model_groups.placed(elements, "group_1", (10000, 0)))
    freed = model_groups.ungrouped(elements, "group_1_2")
    assert len(freed) == 3 and not any("group" in r for r in freed)
    copies = placing.copied(elements, ["w1"], 0, 5000)
    assert "group" not in copies[0]
    with pytest.raises(ValueError, match="no group instance"):
        model_groups.ungrouped(elements, "group_9_1")


def test_an_instance_agrees_on_its_placement_and_a_group_on_its_name():
    records = model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod")
    bad = [{**r, "group": {**r["group"], "origin": [0, 0]}} if r["id"] == "w2" else r
           for r in records]  # fmt: skip
    with pytest.raises(ValidationError, match="placed differently"):
        project(merged(ELEMENTS, bad))
    bad = [{**r, "group": {**r["group"], "name": "Other"}} if r["id"] == "w2" else r
           for r in records]  # fmt: skip
    with pytest.raises(ValidationError, match="is named"):
        project(merged(ELEMENTS, bad))
    plain = project(ELEMENTS).model_dump(mode="json")
    assert not any("group" in e for e in plain["elements"])


def test_the_service_creates_places_syncs_and_ungroups(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project(ELEMENTS))
    made = service.create_model_group("p", 0, ["w1", "w2"], "Pod")
    assert made["group_id"] == "group_1" and len(made["members"]) == 3
    placed = service.place_model_group("p", 1, "group_1", [8000, 0], 180)
    assert placed["instance_id"] == "group_1_2"
    listed = service.list_model_groups("p")["groups"]
    assert [i["members"] for i in listed[0]["instances"]] == [3, 3]
    service.set_parameters("p", 2, ["w2"], {"height_mm": 2700})
    dry = service.sync_model_group("p", 3, "group_1_1", dry_run=True)
    assert dry["dry_run"] and len(dry["removed"]) == 3
    service.sync_model_group("p", 3, "group_1_1")
    saved = service.workspace.load("p").model_dump(mode="json")["elements"]
    heights = sorted(e["height_mm"] for e in saved if e["kind"] == "wall")
    assert heights == [2400, 2400, 2700, 2700]
    service.ungroup_model_group("p", 4, "group_1_2")
    listed = service.list_model_groups("p")["groups"]
    assert [i["id"] for i in listed[0]["instances"]] == ["group_1_1"]
    assert math.isclose(sum(1 for e in saved if e["kind"] == "door"), 2)


def test_properties_show_a_members_group_and_instance():
    from tetragon.library import family_schema
    from tetragon.properties import palette

    elements = merged(ELEMENTS, model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod"))
    data = project(elements).model_dump(mode="json")
    wall = next(e for e in data["elements"] if e["id"] == "w1")
    rows = {
        r["key"]: r
        for _, group in palette([wall], {"wall": family_schema("wall")}, data["storeys"])
        for r in group
    }
    assert rows["group"]["value"] == "Pod (group_1_1)" and not rows["group"]["editable"]
