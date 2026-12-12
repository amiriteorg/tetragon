"""Declarative facades (tetragon.facade_spec): bays and, storey by storey, the openings in them,
compiled into hosted windows and doors aligned from storey to storey; what doesn't fit is
refused; the MCP tool."""

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.facade_spec import compiled
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
           {"id": "f1", "name": "First", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip
WALLS = [
    {"id": "w0", "kind": "wall", "storey": "g", "start": [0, 0], "end": [12000, 0],
     "height_mm": 3000, "thickness_mm": 400},
    # The first floor's wall runs the other way: its bays must still stand over the ground's.
    {"id": "w1", "kind": "wall", "storey": "f1", "start": [12000, 0], "end": [0, 0],
     "height_mm": 3000, "thickness_mm": 400},
]  # fmt: skip
SPEC = {
    "walls": ["w0", "w1"], "bays": 4, "margin_mm": 600,
    "storeys": {
        "g": [{"kind": "door", "width_mm": 1000, "height_mm": 2200, "bays": [1]},
              {"kind": "window", "width_mm": 1200, "height_mm": 1500}],
        "f1": [{"kind": "window", "width_mm": 1200, "height_mm": 1600, "sill_mm": 800,
                "fields": {"columns": 3}}],
    },
}  # fmt: skip


def project(extra=()):
    return Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                   "elements": [*WALLS, *extra]}).model_dump(mode="json")  # fmt: skip


def test_bays_are_laid_along_the_first_wall_and_carried_onto_each_storey():
    made = compiled(project(), SPEC)
    # 12000 less 600 at each end, in 4 bays of 2700: middles at 1950, 4650, 7350, 10050.
    assert [b["width_mm"] for b in made["bays"]] == [2700] * 4
    assert [b["middle"][0] for b in made["bays"]] == [1950, 4650, 7350, 10050]
    ground = sorted((e for e in made["elements"] if e["host"] == "w0"),
                    key=lambda e: e["offset_mm"])  # fmt: skip
    assert [(e["kind"], e["offset_mm"]) for e in ground] == [
        ("window", 1350),
        ("door", 4150),
        ("window", 6750),
        ("window", 9450),
    ]
    assert ground[1]["sill_mm"] == 0 and ground[0]["sill_mm"] == 900
    upper = sorted((e for e in made["elements"] if e["host"] == "w1"),
                   key=lambda e: e["offset_mm"])  # fmt: skip
    # Along the reversed wall, bay 0's middle (x 1950) is 10050 from its start.
    assert [e["offset_mm"] for e in upper] == [1350, 4050, 6750, 9450]
    assert all(e["columns"] == 3 and e["sill_mm"] == 800 and e["storey"] == "f1" for e in upper)

    # In plan, every upper window's middle stands over a ground opening's.
    def middle(e, wall):
        t = e["offset_mm"] + e["width_mm"] / 2
        return wall["start"][0] + t * (1 if wall["end"][0] > wall["start"][0] else -1)

    assert sorted(middle(e, WALLS[1]) for e in upper) == sorted(middle(e, WALLS[0]) for e in ground)
    Project.model_validate({**project(), "elements": [*WALLS, *made["elements"]]})


def test_bays_given_by_width_are_centred_and_a_type_is_copied():
    like = {"id": "win_like", "kind": "window", "storey": "g", "host": "w0", "offset_mm": 100,
            "width_mm": 600, "height_mm": 600, "sill_mm": 1800, "columns": 4, "rows": 3}  # fmt: skip
    spec = {"walls": ["w0"], "bays": [3000, 3000], "replace": True,
            "storeys": {"g": [{"width_mm": 1400, "height_mm": 1800, "like": "win_like"}]}}  # fmt: skip
    made = compiled(project([like]), spec)
    assert [b["middle"][0] for b in made["bays"]] == [4500, 7500]  # 6000 of bays, centred
    assert made["remove"] == ["win_like"]  # replaced
    assert all(e["columns"] == 4 and e["rows"] == 3 and e["width_mm"] == 1400
               for e in made["elements"])  # fmt: skip


@pytest.mark.parametrize(
    "change, message",
    [
        ({"storeys": {"g": [{"width_mm": 2600}]}}, "doesn't fit bay 0"),
        ({"bays": [7000, 7000]}, "longer than w0"),
        ({"storeys": {"x": [{}]}}, "No wall of the facade stands on x"),
        ({"storeys": {"g": [{"bays": [7]}]}}, "There is no bay 7"),
        ({"walls": ["w0", "nope"]}, "nope is not a wall"),
        ({"storeys": {"g": [{"like": "w1"}]}}, "w1 is no window"),
        ({"margin_mm": 6000}, "margins leave no wall"),
    ],
)
def test_what_doesnt_fit_is_refused(change, message):
    with pytest.raises(ValueError, match=message):
        compiled(project(), {**SPEC, **change})


def test_an_opening_already_there_is_kept_unless_replaced_and_curves_are_refused():
    there = {"id": "old", "kind": "window", "storey": "g", "host": "w0", "offset_mm": 1500,
             "width_mm": 800, "height_mm": 1200, "sill_mm": 900}  # fmt: skip
    with pytest.raises(ValueError, match="Bay 0 on w0 meets old"):
        compiled(project([there]), SPEC)
    assert compiled(project([there]), {**SPEC, "replace": True})["remove"] == ["old"]
    curved = [{**WALLS[0], "arc_mm": 800}, WALLS[1]]
    data = Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS,
                                   "elements": curved}).model_dump(mode="json")  # fmt: skip
    with pytest.raises(ValueError, match="w0 is curved"):
        compiled(data, SPEC)


async def test_the_mcp_tool(tmp_path):
    from tetragon.config import Settings
    from tetragon.server import create_server
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project()))
    server = create_server(service)

    def payload(result):
        assert not result.isError, result.content
        return json.loads(result.content[0].text)

    async with create_connected_server_and_client_session(server._mcp_server) as client:
        dry = payload(await client.call_tool("apply_facade_spec", {
            "project_id": "p", "expected_revision": 0, "spec": SPEC, "dry_run": True}))  # fmt: skip
        saved = payload(await client.call_tool("apply_facade_spec", {
            "project_id": "p", "expected_revision": 0, "spec": SPEC, "response": "summary"}))  # fmt: skip
        typo = await client.call_tool("apply_facade_spec", {
            "project_id": "p", "expected_revision": 1,
            "spec": {**SPEC, "storeys": {"g": [{"widht_mm": 900}]}}})  # fmt: skip
    assert dry["dry_run"] and len(dry["elements"]) == 8
    assert saved["revision"] == 1 and len(saved["added"]) == 8
    assert sorted(saved["changes"]["elements"]["added"]) == sorted(saved["added"])
    assert typo.isError and "widht_mm" in typo.content[0].text
