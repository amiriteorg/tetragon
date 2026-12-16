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
    before = {
        i: inst["ids"] for i, inst in model_groups.groups(elements)["group_1"]["instances"].items()
    }
    made, remove = model_groups.synced(elements, "group_1_1")
    # The other instances' members are rebuilt in place: their ids kept, none removed.
    assert remove == [] and len(made) == 6
    assert sorted(r["id"] for r in made) == sorted(before["group_1_2"] + before["group_1_3"])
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
    # The other instance's 3 members rebuilt in place: none removed, their ids kept.
    assert dry["dry_run"] and dry["removed"] == [] and len(dry["members"]) == 3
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


def test_a_click_on_a_member_selects_its_instance_and_tab_a_member_of_it():
    """Revit: a click on a grouped wall selects its group instance (the other instance stays
    out); Tab over it offers the instance first, then the wall on its own; a member picked on
    its own stays alone."""
    from tetragon import view_tools

    elements = merged(ELEMENTS, model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod"))
    elements = merged(elements, model_groups.placed(elements, "group_1", (10000, 0), 90))
    loose = {"id": "w9", "kind": "wall", "storey": "l0", "start": [0, 5000],
             "end": [2000, 5000], "height_mm": 2400, "thickness_mm": 100}  # fmt: skip
    elements = [*elements, loose]
    first = model_groups.instance_ids(elements, "w2")
    assert first[0] == "w2" and sorted(first) == ["d1", "w1", "w2"]
    assert model_groups.instance_ids(elements, "w9") == []
    assert sorted(model_groups.with_groups(elements, ["w1"])) == ["d1", "w1", "w2"]
    assert model_groups.with_groups(elements, ["w9", "w1"])[:2] == ["w9", "w1"]
    assert model_groups.with_groups(elements, ["w1"], members=("w1",)) == ["w1"]
    assert model_groups.with_groups(elements, ["w9"]) == ["w9"]
    instances = {"w1": model_groups.instance_ids(elements, "w1")}
    assert view_tools.tab_groups(["w1", "w9"], {"w1": ["w1", "w2"]}, instances) == [
        instances["w1"], ["w1"], ["w1", "w2"], ["w9"]]  # fmt: skip


def test_sync_keeps_members_ids_and_gives_added_ones_new_ones():
    """Revit keeps a group's members through Finish Edit Group: a wall moved in the source
    keeps its counterpart's id in the other instance, the door hosted on it follows; a member
    taken out of the source goes from the others too."""
    elements = merged(ELEMENTS, model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod"))
    elements = merged(elements, model_groups.placed(elements, "group_1", (10000, 0)))
    other = model_groups.groups(elements)["group_1"]["instances"]["group_1_2"]["ids"]
    by_id = {e["id"]: e for e in elements}
    wall2 = next(i for i in other if by_id[i]["kind"] == "wall" and by_id[i]["start"][0] > 10000)
    door2 = next(i for i in other if by_id[i]["kind"] == "door")
    # Move the source's second wall 300 out, then sync.
    elements = [{**e, "start": [2300, 0], "end": [2300, 1500]} if e["id"] == "w2" else e
                for e in elements]  # fmt: skip
    made, remove = model_groups.synced(elements, "group_1_1")
    assert remove == [] and sorted(r["id"] for r in made) == sorted(other)
    moved = next(r for r in made if r["id"] == wall2)
    assert moved["start"][0] == pytest.approx(by_id[wall2]["start"][0] + 300)
    assert next(r for r in made if r["id"] == door2)["host"] in other
    elements = merged(elements, made, remove)
    project(elements)
    # The source's door taken away: the other instance's door goes too.
    elements = [e for e in elements if e["id"] != "d1"]
    made, remove = model_groups.synced(elements, "group_1_1")
    assert remove == [door2] and door2 not in {r["id"] for r in made}


def test_a_tag_on_another_instances_member_survives_update_group(tmp_path):
    """The point of keeping ids: a door tag in a plan on the second instance's door stays
    through Update Group, still on that door."""
    from tetragon import placing
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
            "scale": 50, "detail": "architectural"}  # fmt: skip
    service.workspace.save(Project.model_validate(
        {"id": "p", "name": "Groups", "storeys": [STOREY], "elements": ELEMENTS,
         "drawings": [plan]}))  # fmt: skip
    service.create_model_group("p", 0, ["w1", "w2"], "Pod")
    service.place_model_group("p", 1, "group_1", [8000, 0])
    data = service.workspace.load("p").model_dump(mode="json")
    other = model_groups.groups(data["elements"])["group_1"]["instances"]["group_1_2"]["ids"]
    door = next(i for i in other if i.startswith("door"))
    tagged = placing.tag(data["drawings"][0], data["elements"], door)
    service.workspace.save(Project.model_validate({**data, "drawings": [tagged]}),
                           expected_revision=data["revision"])  # fmt: skip
    revision = service.workspace.load("p").revision
    service.set_parameters("p", revision, ["d1"], {"width_mm": 1000})
    service.sync_model_group("p", revision + 1, "group_1_1")
    after = service.workspace.load("p").model_dump(mode="json")
    tags = [a for a in after["drawings"][0]["annotations"] if a["kind"] == "tag"]
    assert [t["element_id"] for t in tags] == [door]
    assert next(e for e in after["elements"] if e["id"] == door)["width_mm"] == 1000


def test_group_updated_is_one_edit_whether_or_not_members_go():
    """edits.group_updated, the edit both the workbench's Update Group and sync_model_group
    save: an edited instance rebuilds the other in place (nothing removed, 3 members, 1 other);
    a lone instance has no others; a member taken out of the source goes from the other."""
    from tetragon.edits import group_updated

    elements = merged(ELEMENTS, model_groups.grouped(ELEMENTS, ["w1", "w2"], "Pod"))
    lone = group_updated(project(elements).model_dump(mode="json"), "group_1_1")
    assert lone["others"] == 0 and lone["elements"] == [] and lone["remove"] == []
    elements = merged(elements, model_groups.placed(elements, "group_1", (10000, 0)))
    elements = [{**e, "height_mm": 2700} if e["id"] == "w1" else e for e in elements]
    update = group_updated(project(elements).model_dump(mode="json"), "group_1_1")
    assert update["others"] == 1 and update["remove"] == [] and len(update["members"]) == 3
    assert sorted(e["height_mm"] for e in update["elements"] if e["kind"] == "wall") == [2400, 2700]
    without = [e for e in elements if e["id"] != "d1"]
    gone = group_updated(project(without).model_dump(mode="json"), "group_1_1")
    assert len(gone["remove"]) == 1 and gone["remove"][0].startswith("door")
