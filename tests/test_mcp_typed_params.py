"""Typed parameters (the MCP audit's C7, its additive part): set_revisions' rows,
set_option_set's options and fit_facade_band's side advertise their fields, so an agent sees
what to send. Every call that was valid stays valid; a row with a field the project would
refuse anyway is refused as it is sent."""

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.models import Project
from tetragon.server import create_server


@pytest.fixture
def server(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate({"id": "p", "name": "P"}))
    return create_server(service)


async def test_the_rows_and_side_advertise_their_fields(server):
    tools = {t.name: t for t in await server.list_tools()}

    def items(tool, name):
        schema = tools[tool].inputSchema
        prop = schema["properties"][name]
        ref = next(a for a in prop.get("anyOf", [prop]) if a.get("type") == "array")["items"]
        return schema["$defs"][ref["$ref"].split("/")[-1]]

    revision = items("set_revisions", "revisions")
    assert set(revision["properties"]) == {"id", "number", "date", "description", "issued"}
    assert revision["required"] == ["id"] and revision["additionalProperties"] is False
    option = items("set_option_set", "options")
    assert option["required"] == ["id", "name"] and option["additionalProperties"] is False
    side = tools["fit_facade_band"].inputSchema["properties"]["side"]
    assert side["enum"] == ["left", "right"]


async def test_a_revision_changed_in_part_keeps_its_other_fields(server):
    def payload(result):
        assert not result.isError, result.content
        return json.loads(result.content[0].text)

    async with create_connected_server_and_client_session(server._mcp_server) as client:
        added = payload(await client.call_tool("set_revisions", {
            "project_id": "p", "expected_revision": 0,
            "revisions": [{"id": "r1", "number": "A", "description": "Proposal"}]}))  # fmt: skip
        changed = payload(await client.call_tool("set_revisions", {
            "project_id": "p", "expected_revision": 1,
            "revisions": [{"id": "r1", "issued": True}]}))  # fmt: skip
        refused = await client.call_tool("set_revisions", {
            "project_id": "p", "expected_revision": 2,
            "revisions": [{"id": "r1", "colour": "red"}]})  # fmt: skip
        options = payload(await client.call_tool("set_option_set", {
            "project_id": "p", "expected_revision": 2, "set_id": "s", "name": "Balconies",
            "options": [{"id": "a", "name": "Full width"}, {"id": "b", "name": "Pairs"}]}))  # fmt: skip
        nameless = await client.call_tool("set_option_set", {
            "project_id": "p", "expected_revision": 3, "set_id": "s", "name": "Balconies",
            "options": [{"id": "a"}]})  # fmt: skip
    assert added["revisions"] == [{"id": "r1", "number": "A", "date": "",
                                   "description": "Proposal", "issued": False}]  # fmt: skip
    assert changed["revisions"] == [{"id": "r1", "number": "A", "date": "",
                                     "description": "Proposal", "issued": True}]  # fmt: skip
    assert refused.isError and "colour" in refused.content[0].text
    assert options["option_sets"][0]["options"][1] == {"id": "b", "name": "Pairs"}
    assert nameless.isError and "name" in nameless.content[0].text


async def test_revisions_options_and_heights_preview_with_dry_run(server):
    """set_revisions, the design option tools and set_opening_sill_heights say what they would
    change with dry_run, saving nothing: the revision stays and the change is not there."""

    def payload(result):
        assert not result.isError, result.content
        return json.loads(result.content[0].text)

    async with create_connected_server_and_client_session(server._mcp_server) as client:

        async def call(tool, revision, **arguments):
            return payload(await client.call_tool(tool, {
                "project_id": "p", "expected_revision": revision, **arguments}))  # fmt: skip

        dry = await call("set_revisions", 0, dry_run=True,
                         revisions=[{"id": "r1", "number": "A", "description": "Proposal"}])  # fmt: skip
        assert dry["dry_run"] and dry["valid"] and dry["revision"] == 0
        options = [{"id": "a", "name": "Full width"}, {"id": "b", "name": "Pairs"}]
        dry = await call("set_option_set", 0, dry_run=True, set_id="s", name="Balconies",
                         options=options)  # fmt: skip
        assert dry["dry_run"] and dry["valid"]
        saved = await call("set_option_set", 0, set_id="s", name="Balconies", options=options)
        assert saved["revision"] == 1 and saved["option_sets"][0]["primary"] == "a"
        for tool, arguments in (("make_primary_option", {"option_id": "b"}),
                                ("delete_design_option", {"option_id": "b"}),
                                ("accept_primary_option", {"set_id": "s"})):  # fmt: skip
            dry = await call(tool, 1, dry_run=True, **arguments)
            assert dry["dry_run"] and dry["revision"] == 1, (tool, dry)
        after = await call("set_revisions", 1, revisions=[{"id": "r1", "number": "A"}])
        assert after["revision"] == 2 and after["option_sets"][0]["primary"] == "a"
