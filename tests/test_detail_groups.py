"""Revit's Detail Groups (tetragon.detail_groups): a view's detailing grouped, placed again in
views seen the same way (moving and turning in the view's own frame), synced from any instance
and ungrouped; the project contract and the MCP tools."""

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import ValidationError

from tetragon import detail_groups as dg
from tetragon.models import Project
from tetragon.server import create_server


def plan(drawing_id, position=1200):
    return {"id": drawing_id, "title": drawing_id, "kind": "plan", "axis": "z",
            "position_mm": position, "scale": 20, "detail": "architectural", "annotations": []}  # fmt: skip


def section(drawing_id, position=500):
    return {"id": drawing_id, "title": drawing_id, "kind": "section", "axis": "y",
            "position_mm": position, "direction": 1, "scale": 20, "detail": "architectural",
            "annotations": []}  # fmt: skip


LINE = {"id": "line", "kind": "detail_line", "points": [[0, 0, 0], [1000, 0, 0]]}
REGION = {"id": "fill", "kind": "filled_region",
          "points": [[0, 0, 0], [1000, 0, 0], [1000, 500, 0], [0, 500, 0]]}  # fmt: skip
NOTE = {"id": "note", "kind": "note", "text": "Flashing", "points": [[1200, 600, 0]],
        "leader": [[1000, 500, 0]]}  # fmt: skip
TAG = {"id": "tag", "kind": "tag", "points": [[0, 0, 0]], "element_id": "w"}


def project():
    first, second, sec, sec2 = plan("p1"), plan("p2", 4200), section("s1"), section("s2", 900)
    first["annotations"] = [LINE, REGION, NOTE, TAG]
    sec["annotations"] = [{"id": "sl", "kind": "detail_line",
                           "points": [[0, 500, 0], [1000, 500, 0], [1000, 500, 2000]]}]  # fmt: skip
    wall = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [5000, 0],
            "height_mm": 3000, "thickness_mm": 300}  # fmt: skip
    data = {"id": "p", "name": "P", "elements": [wall], "drawings": [first, second, sec, sec2],
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]}  # fmt: skip
    return Project.model_validate(data).model_dump(mode="json")


def notes(data, drawing_id):
    return {a["id"]: a for d in data["drawings"] if d["id"] == drawing_id for a in d["annotations"]}


def test_a_views_detailing_is_grouped_round_its_middle():
    data, membership = dg.grouped(project(), "p1", ["line", "fill", "note"], "Eaves detail")
    assert membership == {"id": "detail_group_1", "name": "Eaves detail",
                          "instance": "detail_group_1_1", "origin": [600.0, 300.0],
                          "rotation_deg": 0.0}  # fmt: skip
    found = notes(Project.model_validate(data).model_dump(mode="json"), "p1")
    assert all(found[i]["group"] == membership for i in ("line", "fill", "note"))
    assert "group" not in found["tag"]
    assert dg.summary(data) == [{"id": "detail_group_1", "name": "Eaves detail", "instances": [
        {"id": "detail_group_1_1", "drawing": "p1", "origin": [600.0, 300.0],
         "rotation_deg": 0.0, "members": 3}]}]  # fmt: skip


@pytest.mark.parametrize(
    "ids, name, message",
    [
        (["tag"], "G", "is a tag"),
        (["nope"], "G", "no annotations nope"),
        ([], "G", "Select the detailing"),
        (["line"], "", "needs a name"),
    ],
)
def test_what_cant_be_grouped_is_refused(ids, name, message):
    with pytest.raises(ValueError, match=message):
        dg.grouped(project(), "p1", ids, name)


def test_placing_moves_and_turns_a_copy_into_another_plan():
    data, _ = dg.grouped(project(), "p1", ["line", "fill", "note"], "Eaves", origin=[0, 0])
    data, instance = dg.placed(data, "detail_group_1", "p2", [5000, 2000], 90)
    assert instance == "detail_group_1_2"
    copies = {a["group"]["instance"]: a for a in notes(data, "p2").values()}
    found = notes(data, "p2")
    assert set(found) == {"line_2", "fill_2", "note_2"} and len(copies) == 1
    # Turned 90° about the origin, then moved to (5000, 2000).
    assert found["line_2"]["points"] == [[5000, 2000, 0], [5000, 3000, 0]]
    assert found["note_2"]["leader"] == [[4500, 3000, 0]]
    assert found["note_2"]["rotation_deg"] == 90
    assert found["line_2"]["group"]["origin"] == [5000.0, 2000.0]
    Project.model_validate(data)  # a valid project
    # Again in the same view: the ids stay unique.
    data, _ = dg.placed(data, "detail_group_1", "p2", [0, 0])
    assert {"line_2", "line_3"} <= set(notes(data, "p2"))
    with pytest.raises(ValueError, match="isn't seen as p1 is"):
        dg.placed(data, "detail_group_1", "s1", [0, 0])


def test_in_a_section_a_group_moves_across_the_view_as_it_is_seen():
    """A section looking along +y sees -x to the right and z up: moving the group 300 right and
    100 up in the view moves its points 300 along -x and 100 up, at their own depth."""
    data, _ = dg.grouped(project(), "s1", ["sl"], "Sill", origin=[0, 0])
    data, _ = dg.placed(data, "detail_group_1", "s2", [300, 100])
    assert notes(data, "s2")["sl_2"]["points"] == [[-300, 500, 100], [700, 500, 100],
                                                   [700, 500, 2100]]  # fmt: skip


def test_sync_rebuilds_the_other_instances_and_ungroup_frees_one():
    data, _ = dg.grouped(project(), "p1", ["line", "note"], "Eaves", origin=[0, 0])
    data, _ = dg.placed(data, "detail_group_1", "p2", [5000, 0])
    # Edit the first instance: its line grows to 2000.
    for d in data["drawings"]:
        if d["id"] == "p1":
            d["annotations"] = [{**a, "points": [[0, 0, 0], [2000, 0, 0]]} if a["id"] == "line"
                                else a for a in d["annotations"]]  # fmt: skip
    data, rebuilt = dg.synced(data, "detail_group_1_1")
    assert rebuilt == ["detail_group_1_2"]
    lines = [a for a in notes(data, "p2").values() if a["kind"] == "detail_line"]
    assert [a["points"] for a in lines] == [[[5000, 0, 0], [7000, 0, 0]]]
    Project.model_validate(data)
    data, freed = dg.ungrouped(data, "detail_group_1_2")
    assert all("group" not in notes(data, "p2")[i] for i in freed)
    assert [g["instances"][0]["id"] for g in dg.summary(data)] == ["detail_group_1_1"]


def test_the_contract_keeps_groups_consistent():
    data, membership = dg.grouped(project(), "p1", ["line", "fill"], "Eaves")
    first = notes(data, "p1")
    first["fill"]["group"] = {**membership, "name": "Other"}
    with pytest.raises(ValidationError, match="is named Eaves"):
        Project.model_validate(data)
    first["fill"]["group"] = {**membership, "origin": [1, 1]}
    with pytest.raises(ValidationError, match="placed differently"):
        Project.model_validate(data)
    first["fill"]["group"] = membership
    first["tag"]["group"] = membership
    with pytest.raises(ValidationError, match="can't be in a detail group"):
        Project.model_validate(data)
    # Older annotations write no group.
    assert "group" not in notes(project(), "p1")["line"]


async def test_the_mcp_tools(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project()))
    server = create_server(service)

    def payload(result):
        assert not result.isError, result.content
        return json.loads(result.content[0].text)

    async with create_connected_server_and_client_session(server._mcp_server) as client:
        call = client.call_tool
        made = payload(await call("detail_group", {
            "project_id": "p", "expected_revision": 0, "action": "create", "drawing_id": "p1",
            "annotation_ids": ["line", "fill"], "name": "Eaves", "response": "summary"}))  # fmt: skip
        dry = payload(await call("detail_group", {
            "project_id": "p", "expected_revision": 1, "action": "place",
            "group_id": "detail_group_1", "drawing_id": "p2", "at": [100, 100],
            "dry_run": True}))  # fmt: skip
        placed = payload(await call("detail_group", {
            "project_id": "p", "expected_revision": 1, "action": "place",
            "group_id": "detail_group_1", "drawing_id": "p2", "at": [100, 100],
            "response": "summary"}))  # fmt: skip
        listed = payload(await call("list_detail_groups", {"project_id": "p"}))
        missing = await call("detail_group", {"project_id": "p", "expected_revision": 2,
                                              "action": "sync"})  # fmt: skip
    assert made["group_id"] == "detail_group_1" and made["members"] == ["line", "fill"]
    assert made["revision"] == 1 and dry["instance_id"] == "detail_group_1_2"
    assert placed["instance_id"] == "detail_group_1_2" and placed["revision"] == 2
    assert [i["drawing"] for i in listed["groups"][0]["instances"]] == ["p1", "p2"]
    assert missing.isError and "needs instance_id" in missing.content[0].text


def test_grouped_detailing_draws_as_it_did_ungrouped():
    from tetragon.sheet_annotations import render_regions

    before = notes(project(), "p1")
    data, _ = dg.grouped(project(), "p1", ["line", "fill"], "Eaves")
    after = notes(Project.model_validate(data).model_dump(mode="json"), "p1")
    paper = lambda p: (p[0] / 20, -p[1] / 20)  # noqa: E731
    drawn = [render_regions([found[i] for i in ("line", "fill")], paper, 20)
             for found in (before, after)]  # fmt: skip
    assert drawn[0] == drawn[1] and drawn[0]
