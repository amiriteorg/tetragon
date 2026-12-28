import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def test_opening_schedule_and_additive_schema_over_stdio(tmp_path, project_data):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        assert "get_opening_schedule" in {t.name for t in (await client.list_tools()).tools}
        schema = await client.read_resource("tetragon://schema/project-v1")
        definitions = json.loads(schema.contents[0].text)["$defs"]
        assert "column_ratios" in definitions["Window"]["properties"]
        assert "leaf_ratios" not in definitions["Door"]["required"]
        assert definitions["Door"]["properties"]["meeting_gap_mm"]["default"] == 0
        assert definitions["GlazingBars"]["properties"]["vertical"]["maxItems"] == 16
        await client.call_tool("create_project", {"project_id": "joinery", "name": "Joinery"})
        project_data["elements"][1].update(
            columns=2,
            rows=1,
            column_ratios=[1, 2],
            sash_mm=20,
            glazing_bars={"horizontal": [0.5]},
        )
        applied = await client.call_tool(
            "apply_building_changes",
            {
                "project_id": "joinery",
                "expected_revision": 0,
                "storeys": project_data["storeys"],
                "elements": project_data["elements"],
            },
        )
        assert not applied.isError
        result = await client.call_tool("get_opening_schedule", {"project_id": "joinery"})
        assert not result.isError
        schedule = json.loads("".join(c.text for c in result.content if hasattr(c, "text")))
        assert schedule["revision"] == 1
        item = schedule["openings"][0]
        assert item["column_clear_widths_mm"] == [1040 / 3, 2080 / 3]
        assert item["panes"][1]["glazing_bars"]["horizontal"] == [0.5]
        # Invalid bar clearance is atomic: the project and schedule stay at r1.
        project_data["elements"][1]["glazing_bars"] = {"vertical": [0.001]}
        bad = await client.call_tool(
            "apply_building_changes",
            {
                "project_id": "joinery",
                "expected_revision": 1,
                "elements": project_data["elements"],
            },
        )
        assert bad.isError
        unchanged = await client.call_tool("get_opening_schedule", {"project_id": "joinery"})
        assert unchanged.content == result.content


async def test_stdio_client_handshake_and_mutation(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        result = await client.initialize()
        assert result.serverInfo.name == "Tetragon"
        tools = await client.list_tools()
        assert {"build_project", "fit_facade_band", "inspect_room_boundaries"} <= {
            t.name for t in tools.tools
        }
        created = await client.call_tool(
            "create_project", {"project_id": "mcp_test", "name": "MCP test"}
        )
        assert not created.isError
        inspected = await client.call_tool("inspect_project", {"project_id": "mcp_test"})
        text = "\n".join(c.text for c in inspected.content if hasattr(c, "text"))
        assert json.loads(text)["project"]["revision"] == 0
        bad = await client.call_tool("create_project", {"project_id": "../escape", "name": "No"})
        assert bad.isError
        applied = await client.call_tool(
            "apply_building_changes",
            {
                "project_id": "mcp_test",
                "expected_revision": 0,
                "storeys": [{"id": "f", "name": "Floor", "elevation_mm": 0, "height_mm": 3000}],
                "elements": [
                    {
                        "id": "wall",
                        "kind": "wall",
                        "storey": "f",
                        "start": [0, 0],
                        "end": [6000, 0],
                        "height_mm": 3000,
                        "thickness_mm": 480,
                    },
                    {
                        "id": "band",
                        "kind": "cornice",
                        "storey": "f",
                        "path": [[6000, -250, 0], [0, -250, 0]],
                        "profile": [[0, 0], [60, 0], [60, 65], [0, 65]],
                    },
                ],
            },
        )
        assert not applied.isError
        fitted = await client.call_tool(
            "fit_facade_band",
            {
                "project_id": "mcp_test",
                "expected_revision": 1,
                "band_id": "band",
                "host_wall_id": "wall",
                "side": "right",
            },
        )
        assert not fitted.isError
        payload = json.loads("".join(c.text for c in fitted.content if hasattr(c, "text")))
        assert payload["revision"] == 2
        assert payload["elements"][1]["path"] == [[6000, -240, 0], [0, -240, 0]]
        stale = await client.call_tool(
            "fit_facade_band",
            {
                "project_id": "mcp_test",
                "expected_revision": 1,
                "band_id": "band",
                "host_wall_id": "wall",
                "side": "right",
            },
        )
        assert stale.isError
        audit = await client.call_tool("inspect_room_boundaries", {"project_id": "mcp_test"})
        payload = json.loads("".join(c.text for c in audit.content if hasattr(c, "text")))
        assert payload["room_audit"] is None and not payload["is_current_revision"]
        proposed = await client.call_tool(
            "propose_closed_stair_flight",
            {
                "prefix": "main",
                "storey": "f",
                "origin_mm": [0, 0, 0],
                "evidence": {"status": "design"},
            },
        )
        assert not proposed.isError
        payload = json.loads("".join(c.text for c in proposed.content if hasattr(c, "text")))
        assert len(payload["elements"]) == 20
        assert payload["elements"][0]["outline"][2] == [980, 298]
        resources = await client.list_resources()
        assert any(str(r.uri) == "tetragon://schema/project-v1" for r in resources.resources)


async def test_apply_building_changes_deletes_views_and_sheets(tmp_path):
    """remove_drawings deletes views, as Revit's Delete, taking them off their sheets;
    remove_sheets deletes sheets of views."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}
        arguments = tools["apply_building_changes"].inputSchema["properties"]
        assert {"remove_drawings", "remove_sheets"} <= set(arguments)
        await client.call_tool("create_project", {"project_id": "views", "name": "Views"})
        from tetragon.config import Settings
        from tetragon.service import Tetragon

        service = Tetragon(Settings(workspace=tmp_path))
        service.apply("views", 0, drawings=[
            {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200},
            {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 3000},
        ], sheets=[{"id": "s1", "number": "A-201", "name": "Plan and section", "views": [
            {"drawing": "plan", "x_mm": 110, "y_mm": 120},
            {"drawing": "aa", "x_mm": 310, "y_mm": 120}]}])  # fmt: skip

        def payload(result):
            assert not result.isError, result.content
            return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

        views = payload(await client.call_tool("apply_building_changes", {
            "project_id": "views", "expected_revision": 1, "remove_drawings": ["aa"]}))  # fmt: skip
        assert [d["id"] for d in views["drawings"]] == ["plan"]
        assert [v["drawing"] for v in views["sheets"][0]["views"]] == ["plan"]
        sheets = payload(await client.call_tool("apply_building_changes", {
            "project_id": "views", "expected_revision": 2, "remove_sheets": ["s1"]}))  # fmt: skip
        assert "sheets" not in sheets and [d["id"] for d in sheets["drawings"]] == ["plan"]
        unknown = await client.call_tool("apply_building_changes", {
            "project_id": "views", "expected_revision": 3, "remove_drawings": ["bb"]})  # fmt: skip
        assert unknown.isError


async def test_studio_site_tools_mirror_the_cli_without_key_arguments(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}
        expected = {
            "site_overview": {"dar_id", "radius_m"},
            "view_skraafoto": {
                "collection", "item_id", "easting", "northing", "height_m", "size_m", "max_px",
            },
            "create_project_from_outline": {
                "dar_id", "project_id", "name", "storeys", "storey_height_mm", "wall_mm",
                "heights", "grid_axes", "party_lines",
            },
            "building_heights": {"dar_id", "easting", "northing"},
            "site_parcels": {"dar_id", "project_id", "radius_m"},
            "view_street_view": {
                "easting", "northing", "height_m", "from_easting", "from_northing", "radius_m",
                "fov_deg", "size_px",
            },
            "geocode_address": {"address", "region"},
        }  # fmt: skip
        for name, arguments in expected.items():
            schema = tools[name].inputSchema
            assert set(schema["properties"]) == arguments
            assert not any("key" in a or "token" in a for a in schema["properties"])
            assert tools[name].description
        assert set(tools["view_skraafoto"].inputSchema["required"]) == {
            "collection", "item_id", "easting", "northing",
        }  # fmt: skip
        bad = await client.call_tool(
            "view_skraafoto",
            {"collection": "skraafotos2025", "item_id": "../x", "easting": 1, "northing": 2},
        )
        assert bad.isError


async def test_family_library_tools_place_and_update_over_stdio(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )

    def payload(result):
        assert not result.isError, result.content
        return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        names = {t.name for t in (await client.list_tools()).tools}
        assert {
            "get_family", "get_family_schema", "check_family_instance", "family_history",
            "restore_family_revision", "save_family_from_element", "place_family_instances",
            "link_family_instances", "update_family_instances", "get_family_usage",
            "find_repeated_elements",
        } <= names  # fmt: skip
        await client.call_tool("create_project", {"project_id": "lib", "name": "Library"})
        payload(await client.call_tool("apply_building_changes", {
            "project_id": "lib", "expected_revision": 0,
            "storeys": [{"id": "f", "name": "Floor", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [{"id": "wall", "kind": "wall", "storey": "f", "start": [0, 0],
                          "end": [6000, 0], "height_mm": 3000, "thickness_mm": 360}],
        }))  # fmt: skip
        family = {"id": "white", "name": "White casement", "kind": "window",
                  "extends": "danish-casement", "parameters": {"display_color": "#ffffff"}}  # fmt: skip
        saved = payload(await client.call_tool("save_family", {"family": family}))
        assert saved["revision"] == 0 and saved["extends"] == "danish-casement"
        placed = payload(await client.call_tool("place_family_instances", {
            "project_id": "lib", "expected_revision": 1, "family_id": "white",
            "instances": [{"id": "w1", "storey": "f", "host": "wall", "centre_mm": 3000,
                           "sill_mm": 900}],
        }))  # fmt: skip
        assert placed["revision"] == 2 and placed["elements"][0]["offset_mm"] == 2406
        family["parameters"]["frame_mm"] = 70
        payload(await client.call_tool("save_family", {"family": family, "expected_revision": 0}))
        updated = payload(await client.call_tool("update_family_instances", {
            "project_id": "lib", "expected_revision": 2, "family_id": "white",
        }))  # fmt: skip
        assert updated["applied"] and updated["instances"][0]["updated"] == ["frame_mm"]
        got = payload(await client.call_tool("get_family", {"family_id": "white"}))
        assert got["usage"]["current"] == 1 and got["parameters"]["width_mm"] == 1188
        checked = payload(await client.call_tool("check_family_instance", {
            "element": {"kind": "window", "width_mm": 1000, "height_mm": 1200, "frame_mm": 600},
        }))  # fmt: skip
        assert not checked["valid"]
        bad = await client.call_tool("place_family_instances", {
            "project_id": "lib", "expected_revision": 2, "family_id": "white",
            "instances": [{"id": "w2", "storey": "f", "host": "wall", "centre_mm": 100}],
        })  # fmt: skip
        assert bad.isError  # a stale revision is refused


async def test_architectural_detail_and_qa_tools_over_stdio(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )

    def payload(result):
        assert not result.isError, result.content
        return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        names = {t.name for t in (await client.list_tools()).tools}
        assert {
            "list_profile_generators",
            "generate_sweep_profile",
            "add_sweep_along_walls",
            "add_window_hoods",
            "add_entrance_portals",
            "add_roof_furniture",
            "audit_build_geometry",
            "prepare_site_reference",
        } <= names

        gens = payload(await client.call_tool("list_profile_generators", {}))
        assert {
            "classical-cornice",
            "stringcourse",
            "water-table",
            "window-hood",
            "firewall-coping",
        } <= set(gens)
        prof = payload(
            await client.call_tool(
                "generate_sweep_profile",
                {
                    "name": "classical-cornice",
                    "parameters": {"height_mm": 220, "projection_mm": 180},
                },
            )
        )
        assert prof["metrics"]["height_mm"] == 220 and prof["metrics"]["width_mm"] == 180

        payload(await client.call_tool("create_project", {"project_id": "arch", "name": "Arch"}))
        payload(
            await client.call_tool(
                "apply_building_changes",
                {
                    "project_id": "arch",
                    "expected_revision": 0,
                    "storeys": [{"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3200}],
                    "elements": [
                        {
                            "id": "w_s",
                            "kind": "wall",
                            "storey": "f0",
                            "start": [0, 0],
                            "end": [10000, 0],
                            "height_mm": 3200,
                            "thickness_mm": 400,
                        },
                        {
                            "id": "win1",
                            "kind": "window",
                            "storey": "f0",
                            "host": "w_s",
                            "offset_mm": 1500,
                            "width_mm": 1100,
                            "sill_mm": 900,
                            "height_mm": 1500,
                        },
                        {
                            "id": "door1",
                            "kind": "door",
                            "storey": "f0",
                            "host": "w_s",
                            "offset_mm": 5000,
                            "width_mm": 1200,
                            "sill_mm": 220,
                            "height_mm": 2200,
                        },
                    ],
                },
            )
        )
        moulded = payload(
            await client.call_tool(
                "add_sweep_along_walls",
                {
                    "project_id": "arch",
                    "expected_revision": 1,
                    "wall_ids": ["w_s"],
                    "height_mm": 2950,
                    "profile": prof["profile"],
                    "sweep_id": "corn_u",
                },
            )
        )
        assert moulded["revision"] == 2
        # Each previews with dry_run first, saving nothing.
        hood_dry = payload(
            await client.call_tool(
                "add_window_hoods",
                {"project_id": "arch", "expected_revision": 2, "opening_ids": ["win1"],
                 "side": "right", "dry_run": True},
            )
        )  # fmt: skip
        assert hood_dry["dry_run"] and hood_dry["valid"] and hood_dry["revision"] == 2
        assert hood_dry["changes"]["elements"]["added"]
        hooded = payload(
            await client.call_tool(
                "add_window_hoods",
                {
                    "project_id": "arch",
                    "expected_revision": 2,
                    "opening_ids": ["win1"],
                    "side": "right",
                },
            )
        )
        assert hooded["revision"] == 3
        portal_dry = payload(
            await client.call_tool(
                "add_entrance_portals",
                {"project_id": "arch", "expected_revision": 3, "door_ids": ["door1"],
                 "side": "right", "dry_run": True},
            )
        )  # fmt: skip
        assert portal_dry["dry_run"] and portal_dry["revision"] == 3
        assert portal_dry["added"] and "w_s" in portal_dry["clear_zones"]
        portaled = payload(
            await client.call_tool(
                "add_entrance_portals",
                {
                    "project_id": "arch",
                    "expected_revision": 3,
                    "door_ids": ["door1"],
                    "side": "right",
                },
            )
        )
        assert portaled["project"]["revision"] == 4 and "w_s" in portaled["clear_zones"]
        # Gutters went from add_roof_furniture in 0.8.0: add_roof_rainwater makes them.
        gutter = await client.call_tool(
            "add_roof_furniture",
            {"project_id": "arch", "expected_revision": 4, "kind": "gutter", "params": {}},
        )
        assert gutter.isError


async def test_readme_and_agent_guide_name_every_tool_and_only_tools(tmp_path):
    """The README's tool list and docs/agents.md stay in step with the server."""
    import re
    from pathlib import Path

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = {t.name for t in (await client.list_tools()).tools}
        prompts = {p.name for p in (await client.list_prompts()).prompts}
        prompt = await client.get_prompt("massing_from_address", {"address": "Rådhuspladsen 1"})
    assert {"massing_from_address", "reconstruct_building"} <= prompts
    text = prompt.messages[0].content.text
    assert "create_project_from_outline" in text and "Rådhuspladsen 1" in text
    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text()
    section = readme[readme.index("## Connect MCP") : readme.index("## Family and drawing")]
    from tetragon.server import TOOLSETS

    listed = set(re.findall(r"`([a-z_]+)(?:\(|`)", section)) - {"expected_revision", "tetragon"}
    listed -= set(TOOLSETS)  # the toolsets' names, beside their tools
    assert listed == tools | prompts
    guide = (root / "docs" / "agents.md").read_text()
    named = {n for n in re.findall(r"`([a-z_]+)(?:\(|`)", guide) if "_" in n}
    arguments = {"expected_revision", "from_easting", "from_northing", "storey_height_mm",
                 "gable_wall_ids", "under_roof_id"}  # fmt: skip
    assert named - arguments <= tools | prompts


async def test_every_tool_has_a_title_and_annotations(tmp_path):
    """Clients read the hints to decide what needs confirmation: reads change nothing, writes
    are never idempotent (a repeated expected_revision is a conflict), removals are
    destructive, and the provider tools reach the open world."""
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )  # fmt: skip

    def payload(result):
        assert not result.isError, result.content
        return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        initialized = await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}
        kinds = tools["get_family_schema"].inputSchema["properties"]["kind"]["enum"]
        schemas = {k: payload(await client.call_tool("get_family_schema", {"kind": k}))
                   for k in ("column", "railing", "ceiling", "fixture")}  # fmt: skip
    for name, tool in tools.items():
        hints = tool.annotations
        assert tool.title and hints is not None and hints.title == tool.title, name
        assert hints.readOnlyHint is not None and hints.openWorldHint is not None, name
        if not hints.readOnlyHint:
            assert hints.idempotentHint is False and hints.destructiveHint is not None, name
    read_only = {n for n, t in tools.items() if t.annotations.readOnlyHint}
    assert {"inspect_project", "get_opening_schedule", "search_addresses"} <= read_only
    assert not {"apply_building_changes", "build_project", "create_project"} & read_only
    destructive = {n for n, t in tools.items() if t.annotations.destructiveHint}
    assert {"apply_building_changes", "accept_primary_option", "delete_design_option",
            "add_roof_rainwater", "create_proposal_package"} <= destructive  # fmt: skip
    assert not {"set_phase", "demolish", "restore_revision"} & destructive
    open_world = {n for n, t in tools.items() if t.annotations.openWorldHint}
    assert {"search_addresses", "building_heights", "create_project_from_outline"} <= open_world
    assert not {"inspect_project", "build_project", "render_project"} & open_world
    # The guidance names the current routes, not the superseded ones.
    instructions = initialized.instructions
    assert "add_roof_rainwater" in instructions and "add_sweep_along_walls" in instructions
    assert "connect_gutter_downpipes" not in instructions
    assert {"column", "railing", "ceiling", "fixture"} <= set(kinds)
    assert {k: s["model"] for k, s in schemas.items()} == {
        "column": "Column", "railing": "Railing", "ceiling": "Ceiling", "fixture": "Fixture",
    }  # fmt: skip
