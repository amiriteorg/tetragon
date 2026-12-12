"""apply_building_changes' slim schema (the owner's call, 2026-12-11): its elements, drawings
and sheets are advertised as plain objects, each kind's schema a resource, so the tool list
stays small; the tool validates them as the project's, a bad record refused with its location
under its parameter."""

import json

from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.models import Project
from tetragon.server import create_server


async def test_the_records_are_plain_objects_and_still_validated(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    storeys = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
    service.workspace.save(Project.model_validate({"id": "p", "name": "P", "storeys": storeys}))
    server = create_server(service)
    tools = {t.name: t for t in await server.list_tools()}
    schema = tools["apply_building_changes"].inputSchema
    assert len(json.dumps(schema)) < 20_000  # it was 123 KB
    for name in ("elements", "drawings", "sheets"):
        prop = schema["properties"][name]
        items = next(a for a in prop.get("anyOf", [prop]) if a.get("type") == "array")["items"]
        assert items == {"additionalProperties": True, "type": "object"}, (name, items)
    assert "tetragon://schema/element/{kind}" in schema["properties"]["elements"]["description"]
    wall = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [5000, 0],
            "height_mm": 3000, "thickness_mm": 300}  # fmt: skip
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        saved = await client.call_tool("apply_building_changes", {
            "project_id": "p", "expected_revision": 0, "elements": [wall],
            "response": "summary"})  # fmt: skip
        bad = await client.call_tool("apply_building_changes", {
            "project_id": "p", "expected_revision": 1,
            "elements": [{**wall, "height_mm": -5}]})  # fmt: skip
        unknown = await client.call_tool("apply_building_changes", {
            "project_id": "p", "expected_revision": 1,
            "elements": [{**wall, "colour": "red"}]})  # fmt: skip
    assert not saved.isError and json.loads(saved.content[0].text)["revision"] == 1
    assert bad.isError and bad.structuredContent["code"] == "validation_error"
    (error,) = [e for e in bad.structuredContent["details"]["errors"] if "height_mm" in e["loc"]]
    assert error["loc"][:2] == ["elements", 0]
    assert unknown.isError and "colour" in unknown.content[0].text
