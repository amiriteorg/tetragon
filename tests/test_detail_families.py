"""Revit's Detail Item families made by the user (Project.detail_families,
tetragon.detail_components): drawn from a view's detailing or given, stretched to each
instance's size, placed like the library's components, drawn on sheets, in legends and live,
and kept by the project's contract; the MCP tools."""

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import ValidationError

from tetragon import detail_components, placing
from tetragon.models import Project
from tetragon.server import create_server

PLAN = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
        "scale": 20, "detail": "architectural"}  # fmt: skip
# A drip: a flashing line over a solid nosing, and an insulated cavity, about (1000, 1000).
DETAILING = [
    {"id": "flashing", "kind": "detail_line",
     "points": [[900, 1100, 0], [1100, 1100, 0], [1100, 1050, 0]]},
    {"id": "nosing", "kind": "filled_region", "fill_pattern": "solid",
     "points": [[900, 1000, 0], [1000, 1000, 0], [1000, 1050, 0], [900, 1050, 0]]},
    {"id": "cavity", "kind": "filled_region", "fill_pattern": "insulation",
     "points": [[1000, 950, 0], [1100, 950, 0], [1100, 1000, 0], [1000, 1000, 0]]},
]  # fmt: skip
FAMILY = {"id": "drip", "name": "Drip", "size_mm": [200, 100], "insertion": "centre",
          "lines": [[[-100, 50], [100, 50]]], "solids": [[[-100, -50], [0, -50], [0, 0]]],
          "hatches": [{"points": [[0, -50], [100, -50], [100, 0]], "pattern": "insulation"}]}  # fmt: skip


def project(families=(FAMILY,), annotations=()):
    drawing = {**PLAN, "annotations": list(annotations)}
    data = {"id": "p", "name": "P", "drawings": [drawing], "detail_families": list(families)}
    return Project.model_validate(data).model_dump(mode="json")


def test_a_family_is_drawn_from_a_views_detailing_about_its_insertion_point():
    drawing = {**PLAN, "annotations": DETAILING}
    family = detail_components.family_from_detailing(
        drawing, ["flashing", "nosing", "cavity"], "drip", "Drip", (1000, 1000)
    )
    assert family["lines"][0] == [(-100, 100), (100, 100), (100, 50)]
    assert family["solids"] == [[(-100, 0), (0, 0), (0, 50), (-100, 50)]]
    assert family["hatches"][0]["pattern"] == "insulation"
    # The regions keep their outlines as lines (two closed rings beside the flashing).
    assert len(family["lines"]) == 3 and family["lines"][1][0] == family["lines"][1][-1]
    assert family["size_mm"] == [200, 200]  # twice its reach each way: a centred box
    Project.model_validate({"id": "p", "name": "P", "detail_families": [family]})
    with pytest.raises(ValueError, match="is a note"):
        detail_components.family_from_detailing(
            {**PLAN, "annotations": [{"id": "n", "kind": "note", "text": "x",
                                      "points": [[0, 0, 0]]}]}, ["n"], "f", "F", (0, 0))  # fmt: skip


def test_an_instance_stretches_its_family_to_its_own_size():
    families = {"drip": FAMILY}
    same = detail_components.symbol("drip", 200, 100, families)
    assert same["lines"] == [[(-100, 50), (100, 50)]]
    wide = detail_components.symbol("drip", 400, 50, families)
    assert wide["lines"] == [[(-200, 25), (200, 25)]]
    assert wide["hatches"][0][1] == "insulation"
    instance = {"id": "a", "kind": "detail_component", "component": "drip",
                "points": [[0, 0, 0]], "rotation_deg": 90}  # fmt: skip
    assert detail_components.size_of(instance, families) == (200, 100)
    drawn = detail_components.drawn(instance, [(0, 0)], families=families)
    ((a, b),) = drawn["lines"]  # noqa: E231 - turned 90°: the line stands upright at x = -50
    assert a == pytest.approx((-50, -100)) and b == pytest.approx((-50, 100))
    with pytest.raises(ValueError, match="No detail component drip"):
        detail_components.symbol("drip", 200, 100)  # without the project's families


def test_the_contract_knows_every_component_a_view_names():
    instance = {"id": "a", "kind": "detail_component", "component": "drip",
                "points": [[0, 0, 0]]}  # fmt: skip
    assert project(annotations=[instance])["drawings"][0]["annotations"][0]["component"] == "drip"
    with pytest.raises(ValidationError, match=r"Unknown detail components: \['drip'\]"):
        project(families=(), annotations=[instance])
    with pytest.raises(ValidationError, match="none is a library component's"):
        project(families=[{**FAMILY, "id": "brick"}])
    with pytest.raises(ValidationError, match="draws nothing"):
        project(families=[{**FAMILY, "lines": [], "solids": [], "hatches": []}])
    # A project without families writes none.
    assert "detail_families" not in project(families=())


def test_placing_drawing_and_legends_use_the_projects_families():
    families = {"drip": FAMILY}
    with pytest.raises(ValueError, match="No detail component drip; one of timber_section"):
        placing.detail_component(PLAN, (0, 0), "drip")
    placed = placing.detail_component(PLAN, (500, 500), "drip", families=families)
    placed = placing.repeating_detail(placed, (0, 0), (1000, 0), "drip", families=families)
    data = project(annotations=placed["annotations"])
    from tetragon.sheet_annotations import render_regions

    paper = lambda p: (p[0] / 20, -p[1] / 20)  # noqa: E731
    svg = "".join(render_regions(data["drawings"][0]["annotations"], paper, 20, families))
    assert svg.count('class="detail-component"') == 1 and 'class="repeating-detail"' in svg
    assert 'fill="#000000"' in svg and "fill-pattern" in svg  # its solid and its hatch
    with_legend = placing.legend(data["drawings"][0], (0, -1000), families=families)
    rows = with_legend["annotations"][-1]["entries"]
    assert rows == [{"symbol": "component", "label": "Drip", "component": "drip"}]
    from tetragon import legends

    assert "<path" in legends.svg(with_legend["annotations"][-1], 0, 0, 20, families)
    from tetragon.view_tools import detail_lines

    assert detail_lines(placed["annotations"][0], PLAN, families)


def test_properties_offer_the_projects_families():
    from tetragon import properties

    instance = {"id": "a", "kind": "detail_component", "component": "brick",
                "points": [[0, 0, 0]]}  # fmt: skip
    data = project(annotations=[instance])
    drawing = data["drawings"][0]
    groups = dict(properties.annotation_palette(instance, drawing, data))
    component = next(r for r in groups["Graphics"] if r["key"] == "component")
    assert "drip" in str(component)
    changed = properties.annotation_edited(drawing, "a", "component", "drip", {"drip": FAMILY})
    assert changed["annotations"][0]["component"] == "drip"
    with pytest.raises(ValueError, match="No detail component drip"):
        properties.annotation_edited(drawing, "a", "component", "drip")


async def test_the_mcp_tools(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project(families=(), annotations=DETAILING)))
    server = create_server(service)

    def payload(result):
        assert not result.isError, result.content
        return json.loads(result.content[0].text)

    async with create_connected_server_and_client_session(server._mcp_server) as client:
        call = client.call_tool
        saved = payload(await call("detail_family", {
            "project_id": "p", "expected_revision": 0, "action": "save", "family_id": "drip",
            "name": "Drip", "drawing_id": "plan", "annotation_ids": ["flashing", "nosing"],
            "insertion_point": [1000, 1000], "response": "summary"}))  # fmt: skip
        listed = payload(await call("list_detail_families", {"project_id": "p"}))
        placed = payload(await call("add_detail_component", {
            "project_id": "p", "expected_revision": 1, "drawing_id": "plan",
            "component": "drip", "points": [[0, 0]], "response": "summary"}))  # fmt: skip
        used = await call("detail_family", {"project_id": "p", "expected_revision": 2,
                                            "action": "delete", "family_id": "drip"})  # fmt: skip
        again = await call("detail_family", {
            "project_id": "p", "expected_revision": 2, "action": "save", "family_id": "drip",
            "name": "Drip", "size_mm": [100, 100], "lines": [[[0, 0], [10, 10]]]})  # fmt: skip
        redrawn = payload(await call("detail_family", {
            "project_id": "p", "expected_revision": 2, "action": "save", "family_id": "drip",
            "name": "Drip", "size_mm": [100, 100], "lines": [[[0, 0], [10, 10]]],
            "replace": True, "response": "summary"}))  # fmt: skip
        unknown = await call("add_detail_component", {
            "project_id": "p", "expected_revision": 3, "drawing_id": "plan",
            "component": "lintel", "points": [[0, 0]]})  # fmt: skip
    assert saved["revision"] == 1
    assert [f["id"] for f in listed["families"]] == ["drip"] and listed["families"][0][
        "solids"
    ] == 1
    assert {"id": "brick", "name": "Brick"} in listed["library"]
    assert placed["revision"] == 2
    assert used.isError and "is used by plan:" in used.content[0].text
    assert again.isError and "replace=true" in again.content[0].text
    assert redrawn["revision"] == 3
    assert unknown.isError and "No detail component lintel" in unknown.content[0].text


def test_the_cli_apply_saves_a_detail_family_as_the_workbench_does(tmp_path, monkeypatch, capsys):
    """The workbench's Create Detail Family saves through `tetragon apply`
    (tetragon_live.Session.edit): a batch's detail_families are validated and upserted."""
    import sys

    from tetragon.cli import main

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(tmp_path), *args])
        code = main()
        out = capsys.readouterr()
        return code, json.loads(out.out if code == 0 else out.err)

    assert run("create", "p", "--name", "P")[0] == 0
    batch = tmp_path / "b.json"
    batch.write_text(json.dumps({"detail_families": [FAMILY]}))
    code, saved = run("apply", "p", str(batch), "--revision", "0")
    assert code == 0 and saved["detail_families"][0]["id"] == "drip"
    batch.write_text(json.dumps({"detail_families": [{**FAMILY, "lines": [], "solids": [],
                                                      "hatches": []}]}))  # fmt: skip
    code, error = run("apply", "p", str(batch), "--revision", "1")
    assert code == 1 and "draws nothing" in error["error"]
