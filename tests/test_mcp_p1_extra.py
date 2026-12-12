"""End-to-end tests for P1 MCP tooling: lint_project (+ CLI lint), geometric queries and
coordinate conversion (find_elements_at, get_element_relations, convert_coordinates),
paginated audit findings (get_audit_findings), view-space annotation helper (add_annotation),
and visual seeing/comparison (preview_image, compare_render_to_photo)."""

import json
import math
import os
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from tetragon.cli import main as cli_main
from tetragon.coordinates import model_to_map
from tetragon.lint import check_openings
from tetragon.models import Site
from tetragon.render_compare import METRIC_KEYS

STOREYS = [
    {"id": "f0", "name": "Stue", "elevation_mm": 0, "height_mm": 3000},
    {"id": "f1", "name": "1. sal", "elevation_mm": 3000, "height_mm": 3000},
]


def wall(id, storey, start, end, *, role="exterior", thickness_mm=360, height_mm=3000, **extra):
    return {
        "id": id,
        "kind": "wall",
        "storey": storey,
        "start": start,
        "end": end,
        "role": role,
        "thickness_mm": thickness_mm,
        "height_mm": height_mm,
        **extra,
    }


@asynccontextmanager
async def mcp_client(tmp_path, **env):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path), **env},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


def payload(result):
    assert not result.isError, result.content
    return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))


async def test_lint_project_mcp_and_cli(tmp_path, monkeypatch, capsys):
    async with mcp_client(tmp_path) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        for name in (
            "lint_project",
            "find_elements_at",
            "get_element_relations",
            "convert_coordinates",
            "get_audit_findings",
            "preview_image",
            "compare_render_to_photo",
        ):
            assert tools[name].annotations.readOnlyHint is True, name
            assert tools[name].annotations.openWorldHint is False, name
        assert tools["add_annotation"].annotations.readOnlyHint is False
        assert tools["add_annotation"].annotations.destructiveHint is False

        payload(await mcp.call_tool("create_project", {"project_id": "hlth", "name": "Health"}))
        # Save a custom window family, place an instance, then bump the family to trigger drift.
        family = {
            "id": "custom_win",
            "name": "Custom casement",
            "kind": "window",
            "extends": "danish-casement",
            "parameters": {"display_color": "#ffffff"},
        }
        payload(await mcp.call_tool("save_family", {"family": family}))

        payload(
            await mcp.call_tool(
                "apply_building_changes",
                {
                    "project_id": "hlth",
                    "expected_revision": 0,
                    "storeys": [STOREYS[0]],
                    "elements": [
                        wall("w_s", "f0", [0, 0], [10000, 0]),
                        wall("w_e", "f0", [10000, 0], [10000, 8000]),
                        # Off-grid & free-end interior partition -> layout error + warning.
                        wall(
                            "w_bad",
                            "f0",
                            [2000, 2000],
                            [5000, 3500],
                            role="interior",
                            thickness_mm=120,
                            evidence={"status": "estimated"},
                        ),
                    ],
                    "drawings": [
                        {
                            "id": "plan0",
                            "title": "Plan 0",
                            "kind": "plan",
                            "axis": "z",
                            "position_mm": 1200,
                        }
                    ],
                    "sheets": [{"id": "empty_s", "number": "A-901", "name": "Empty", "views": []}],
                },
            )
        )
        payload(
            await mcp.call_tool(
                "place_family_instances",
                {
                    "project_id": "hlth",
                    "expected_revision": 1,
                    "family_id": "custom_win",
                    "instances": [
                        {
                            "id": "win_fam",
                            "storey": "f0",
                            "host": "w_s",
                            "centre_mm": 4000,
                            "sill_mm": 900,
                        }
                    ],
                },
            )
        )
        # Update custom family so win_fam lags behind revision 1.
        family["parameters"]["frame_mm"] = 72
        payload(await mcp.call_tool("save_family", {"family": family, "expected_revision": 0}))

        # No build yet -> info "no_build".
        first_lint = payload(await mcp.call_tool("lint_project", {"project_id": "hlth"}))
        assert first_lint["project_id"] == "hlth"
        assert first_lint["revision"] == 2
        assert first_lint["ok"] is False
        assert first_lint["counts"] == {
            "errors": len(first_lint["errors"]),
            "warnings": len(first_lint["warnings"]),
            "info": len(first_lint["info"]),
        }
        error_codes = {f["code"] for f in first_lint["errors"]}
        warn_codes = {f["code"] for f in first_lint["warnings"]}
        info_codes = {f["code"] for f in first_lint["info"]}
        assert "layout_off_grid" in error_codes
        assert {"layout_free_end", "family_drift", "empty_sheet"} <= warn_codes
        assert {"unannotated_view", "no_build", "estimated_geometry"} <= info_codes

        # Write a stale build pointer and a geometry audit JSON with clashes -> stale_build + geometry_clashes.
        proj_dir = tmp_path / "hlth"
        build_id = "20261209T101010-deadbeef"
        (proj_dir / "latest-build.json").write_text(
            json.dumps({"build_id": build_id, "revision": 1})
        )
        (proj_dir / "audits").mkdir(parents=True, exist_ok=True)
        (proj_dir / "audits" / f"{build_id}-1700000000000.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "build_id": build_id,
                    "project_id": "hlth",
                    "intersection_scan": {
                        "storey": "all",
                        "status": "requires_review",
                        "findings": [
                            {"a": "w_s", "b": "w_bad", "intersection_mm3": 4200.0},
                            {"a": "w_e", "b": "w_bad", "intersection_mm3": 1200.0},
                        ],
                    },
                }
            )
        )

        subset = payload(
            await mcp.call_tool(
                "lint_project", {"project_id": "hlth", "checks": ["build", "audit"]}
            )
        )
        assert subset["ok"] is False
        assert [f["code"] for f in subset["warnings"]] == ["stale_build"]
        assert [f["code"] for f in subset["errors"]] == ["geometry_clashes"]
        assert subset["errors"][0]["details"]["clash_count"] == 2
        assert set(subset["errors"][0]["element_ids"]) == {"w_s", "w_e", "w_bad"}

        # Unknown check name is refused; unknown project returns unknown_project.
        bad_check = await mcp.call_tool("lint_project", {"project_id": "hlth", "checks": ["bogus"]})
        assert bad_check.isError
        missing = await mcp.call_tool("lint_project", {"project_id": "nope"})
        assert missing.isError and missing.structuredContent["code"] == "unknown_project"

        # Raw hand-edited project.json with unhosted/overlapping openings is still linted cleanly.
        bad_proj_dir = tmp_path / "broken_openings"
        bad_proj_dir.mkdir()
        (bad_proj_dir / "project.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": "broken_openings",
                    "name": "Broken",
                    "revision": 0,
                    "storeys": [STOREYS[0]],
                    "elements": [
                        wall("w1", "f0", [0, 0], [4000, 0], height_mm=2800, thickness_mm=300),
                        {
                            "id": "o_unhosted",
                            "kind": "window",
                            "storey": "f0",
                            "host": "missing_wall",
                            "offset_mm": 500,
                            "width_mm": 1000,
                            "sill_mm": 900,
                            "height_mm": 1200,
                        },
                        {
                            "id": "o_a",
                            "kind": "window",
                            "storey": "f0",
                            "host": "w1",
                            "offset_mm": 500,
                            "width_mm": 1200,
                            "sill_mm": 900,
                            "height_mm": 1200,
                        },
                        {
                            "id": "o_b",
                            "kind": "door",
                            "storey": "f0",
                            "host": "w1",
                            "offset_mm": 1000,
                            "width_mm": 1000,
                            "sill_mm": 0,
                            "height_mm": 2100,
                        },
                    ],
                }
            )
        )
        broken_lint = payload(
            await mcp.call_tool(
                "lint_project", {"project_id": "broken_openings", "checks": ["openings"]}
            )
        )
        assert broken_lint["ok"] is False
        assert {"unhosted_opening", "overlapping_openings"} <= {
            f["code"] for f in broken_lint["errors"]
        }

    # Pure-Python check_openings reports every unhosted, out-of-bounds and overlapping opening.
    broken = {
        "elements": [
            wall("w1", "f0", [0, 0], [4000, 0], height_mm=2800, thickness_mm=300),
            {
                "id": "o_unhosted",
                "kind": "window",
                "storey": "f0",
                "host": "missing_wall",
                "offset_mm": 500,
                "width_mm": 1000,
                "sill_mm": 900,
                "height_mm": 1200,
            },
            {
                "id": "o_oob",
                "kind": "window",
                "storey": "f0",
                "host": "w1",
                "offset_mm": 3500,
                "width_mm": 1000,
                "sill_mm": 2000,
                "height_mm": 1200,
            },
            {
                "id": "o_a",
                "kind": "window",
                "storey": "f0",
                "host": "w1",
                "offset_mm": 500,
                "width_mm": 1200,
                "sill_mm": 900,
                "height_mm": 1200,
            },
            {
                "id": "o_b",
                "kind": "door",
                "storey": "f0",
                "host": "w1",
                "offset_mm": 1000,
                "width_mm": 1000,
                "sill_mm": 0,
                "height_mm": 2100,
            },
        ]
    }
    opening_findings = check_openings(broken)
    codes = {f["code"] for f in opening_findings}
    assert {"unhosted_opening", "opening_out_of_bounds", "overlapping_openings"} <= codes

    # CLI twin: tetragon lint hlth --check build
    monkeypatch.setattr(
        sys, "argv", ["tetragon", "--workspace", str(tmp_path), "lint", "hlth", "--check", "build"]
    )
    rc = cli_main()
    captured = capsys.readouterr()
    assert rc == 0
    cli_data = json.loads(captured.out)
    assert cli_data["project_id"] == "hlth"
    assert cli_data["warnings"][0]["code"] == "stale_build"


async def test_geometric_queries_relations_and_coordinates(tmp_path):
    async with mcp_client(tmp_path) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "geo", "name": "Geo"}))
        payload(
            await mcp.call_tool(
                "apply_building_changes",
                {
                    "project_id": "geo",
                    "expected_revision": 0,
                    "storeys": STOREYS,
                    "elements": [
                        wall("w_s", "f0", [0, 0], [10000, 0], thickness_mm=400, name="South"),
                        wall("w_e", "f0", [10000, 0], [10000, 8000], thickness_mm=400, name="East"),
                        wall("w_n", "f0", [10000, 8000], [0, 8000], thickness_mm=400, name="North"),
                        wall("w_w", "f0", [0, 8000], [0, 0], thickness_mm=400, name="West"),
                        wall(
                            "w_int",
                            "f0",
                            [5000, 0],
                            [5000, 8000],
                            role="interior",
                            thickness_mm=150,
                            name="Partition",
                            trim_by=["w_s"],
                        ),
                        {
                            "id": "win_s",
                            "kind": "window",
                            "storey": "f0",
                            "host": "w_s",
                            "offset_mm": 2000,
                            "width_mm": 1200,
                            "sill_mm": 900,
                            "height_mm": 1400,
                            "name": "South win",
                        },
                        {
                            "id": "slab0",
                            "kind": "slab",
                            "storey": "f0",
                            "thickness_mm": 200,
                            "outline": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]],
                            "openings": [[[7000, 5000], [8500, 5000], [8500, 6500], [7000, 6500]]],
                        },
                        {
                            "id": "col1",
                            "kind": "column",
                            "storey": "f0",
                            "profile": "round",
                            "position": [3000, 4000],
                            "width_mm": 400,
                            "depth_mm": 400,
                            "height_mm": 3000,
                        },
                        {
                            "id": "fix1",
                            "kind": "fixture",
                            "storey": "f0",
                            "fixture_type": "counter",
                            "position": [1500, 6000],
                            "width_mm": 1200,
                            "depth_mm": 600,
                            "height_mm": 900,
                        },
                        {
                            "id": "rail1",
                            "kind": "railing",
                            "storey": "f1",
                            "path": [[0, 0, 0], [3000, 0, 0]],
                        },
                        {
                            "id": "stair1",
                            "kind": "stair",
                            "storey": "f0",
                            "riser_mm": 180,
                            "runs": [{"origin": [7000, 2000], "risers": 8}],
                        },
                        {
                            "id": "roof1",
                            "kind": "roof",
                            "storey": "f1",
                            "origin": [0, 0],
                            "length_mm": 10000,
                            "width_mm": 8000,
                            "eaves_mm": 3000,
                            "pitch_deg": 30,
                        },
                        {
                            "id": "ceil1",
                            "kind": "ceiling",
                            "storey": "f0",
                            "height_mm": 2600,
                            "outline": [[200, 200], [4900, 200], [4900, 7800], [200, 7800]],
                        },
                        {
                            "id": "balc1",
                            "kind": "balcony",
                            "storey": "f1",
                            "origin": [2000, -1500],
                            "width_mm": 3000,
                            "projection_mm": 1500,
                        },
                        wall(
                            "w_top",
                            "f1",
                            [0, 0],
                            [10000, 0],
                            cap_by=["roof1"],
                            phase_created="new",
                            family="masonry-360",
                            name="Top South",
                        ),
                    ],
                    "rooms": [
                        {
                            "id": "rm_west",
                            "name": "Living",
                            "storey": "f0",
                            "outline": [[200, 200], [4900, 200], [4900, 7800], [200, 7800]],
                        }
                    ],
                },
            )
        )

        # Hit test on south wall & window (wall thickness 400 -> y in [-200, 200]).
        at_win = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [2600, -230], "storey": "f0", "radius_mm": 50},
            )
        )
        assert at_win["count"] == 2
        assert {e["id"] for e in at_win["elements"]} == {"w_s", "win_s"}
        assert all(
            e["inside"] is False and abs(e["distance_mm"] - 30.0) < 1e-3 for e in at_win["elements"]
        )

        # Hit test inside round column + room + slab.
        at_col = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [3100, 4000], "storey": "f0", "radius_mm": 10},
            )
        )
        ids_col = [e["id"] for e in at_col["elements"]]
        assert {"col1", "slab0", "rm_west"} <= set(ids_col)
        assert all(e["inside"] is True and e["distance_mm"] == 0.0 for e in at_col["elements"])

        # Point inside slab opening hole should NOT be inside slab0!
        in_hole = payload(
            await mcp.call_tool(
                "find_elements_at",
                {
                    "project_id": "geo",
                    "point_mm": [7750, 5750],
                    "storey": "f0",
                    "radius_mm": 10,
                    "kinds": ["slab"],
                },
            )
        )
        assert in_hole["count"] == 0

        # Fixture, stair, railing on f1.
        at_fix = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [1500, 6000], "kinds": ["fixture"]},
            )
        )
        assert [e["id"] for e in at_fix["elements"]] == ["fix1"]
        at_stair = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [7500, 3000], "kinds": ["stair"]},
            )
        )
        assert [e["id"] for e in at_stair["elements"]] == ["stair1"]
        at_rail = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [1500, 20], "storey": "f1", "kinds": ["railing"]},
            )
        )
        assert [e["id"] for e in at_rail["elements"]] == ["rail1"]
        assert abs(at_rail["elements"][0]["distance_mm"] - 20.0) < 1e-3

        at_balc = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [3000, -1000], "kinds": ["balcony"]},
            )
        )
        assert [e["id"] for e in at_balc["elements"]] == ["balc1"]
        at_ceil = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [1000, 1000], "kinds": ["ceiling"]},
            )
        )
        assert [e["id"] for e in at_ceil["elements"]] == ["ceil1"]
        at_roof = payload(
            await mcp.call_tool(
                "find_elements_at",
                {"project_id": "geo", "point_mm": [5000, 4000], "kinds": ["roof"]},
            )
        )
        assert [e["id"] for e in at_roof["elements"]] == ["roof1"]

        # Element relations: host, hosted, wall_joins (corners + T-junction), trim_by/trimmed, cap_by/capped.
        rel_ws = payload(
            await mcp.call_tool("get_element_relations", {"project_id": "geo", "element_id": "w_s"})
        )
        assert rel_ws["element_id"] == "w_s"
        assert rel_ws["hosted"] == ["win_s"]
        assert rel_ws["trimmed_elements"] == ["w_int"]
        joined_ids = {j["other_wall_id"] for j in rel_ws["wall_joins"]}
        assert {"w_e", "w_w", "w_int"} <= joined_ids
        assert any(
            j["other_wall_id"] == "w_int" and j["endpoint"] == "middle"
            for j in rel_ws["wall_joins"]
        )

        rel_roof = payload(
            await mcp.call_tool(
                "get_element_relations", {"project_id": "geo", "element_id": "roof1"}
            )
        )
        assert rel_roof["capped_elements"] == ["w_top"]

        rel_top = payload(
            await mcp.call_tool(
                "get_element_relations", {"project_id": "geo", "element_id": "w_top"}
            )
        )
        assert rel_top["cap_by"] == ["roof1"]
        assert rel_top["phase_created"] == "new"
        assert rel_top["phase_demolished"] == "none"
        assert rel_top["family"] == "masonry-360"

        # Unknown element raises structured unknown_id error.
        missing_el = await mcp.call_tool(
            "get_element_relations", {"project_id": "geo", "element_id": "no_such_el"}
        )
        assert missing_el.isError
        assert missing_el.structuredContent["code"] == "unknown_id"
        assert missing_el.structuredContent["details"] == {"kind": "element", "ids": ["no_such_el"]}

        # convert_coordinates fails cleanly before site georeferencing.
        ungeo = await mcp.call_tool(
            "convert_coordinates",
            {
                "project_id": "geo",
                "points": [[0, 0]],
                "from_frame": "local",
                "to_frame": "map",
            },
        )
        assert ungeo.isError and "georeferenced" in ungeo.content[0].text.lower()

        # Georeference project.json directly (with non-zero north_angle_deg and elevation).
        proj_path = tmp_path / "geo" / "project.json"
        raw = json.loads(proj_path.read_text())
        raw["site"].update(
            origin_easting_m=725000.0,
            origin_northing_m=6175000.0,
            origin_elevation_m=12.5,
            north_angle_deg=30.0,
            vertical_datum="DVR90",
        )
        proj_path.write_text(json.dumps(raw))

        local_pts = [[0.0, 0.0], [10000.0, 5000.0, 3200.0], [-2500.0, 4000.0, -500.0]]
        to_map = payload(
            await mcp.call_tool(
                "convert_coordinates",
                {
                    "project_id": "geo",
                    "points": local_pts,
                    "from_frame": "local",
                    "to_frame": "map",
                },
            )
        )
        assert to_map["crs"] == "EPSG:25832" and to_map["vertical_datum"] == "DVR90"
        assert len(to_map["points"][0]) == 2 and len(to_map["points"][1]) == 3

        # Verify against tetragon.coordinates.model_to_map directly.
        site_obj = Site.model_validate(raw["site"])
        expected_1 = model_to_map(site_obj, (10000.0, 5000.0, 3200.0))
        assert all(
            math.isclose(a, b, abs_tol=1e-9)
            for a, b in zip(to_map["points"][1], expected_1, strict=True)
        )

        # Round-trip map -> local recovers original coordinates to sub-micrometre accuracy.
        back = payload(
            await mcp.call_tool(
                "convert_coordinates",
                {
                    "project_id": "geo",
                    "points": to_map["points"],
                    "from_frame": "map",
                    "to_frame": "local",
                },
            )
        )
        for orig, rt in zip(local_pts, back["points"], strict=True):
            assert len(orig) == len(rt)
            assert all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(orig, rt, strict=True))


async def test_get_audit_findings_pagination_and_filters(tmp_path):
    async with mcp_client(tmp_path) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "aud", "name": "Audit"}))
        proj_dir = tmp_path / "aud"
        build_id = "20261209T120000-abcdef12"
        (proj_dir / "latest-build.json").write_text(
            json.dumps({"build_id": build_id, "revision": 0})
        )
        (proj_dir / "audits").mkdir(parents=True)
        clashes = [
            {"a": f"w_{i}", "b": f"s_{i}", "intersection_mm3": float(100 + i)} for i in range(115)
        ]
        audit_payload = {
            "schema_version": 1,
            "build_id": build_id,
            "project_id": "aud",
            "intersection_scan": {
                "storey": "all",
                "status": "requires_review",
                "findings": clashes,
            },
            "room_audit": {
                "passed": False,
                "rooms": [
                    {"id": "rm1", "issues": ["crosses_wall"], "area_m2": 18.0},
                    {"id": "rm2", "issues": [], "area_m2": 12.0},
                ],
            },
            "connections": {
                "passed": False,
                "checks": [
                    {"id": "c1", "passed": True},
                    {"id": "c2", "passed": False, "gap_mm": 5.2},
                ],
            },
        }
        (proj_dir / "audits" / f"{build_id}-1700000000001.json").write_text(
            json.dumps(audit_payload)
        )

        # Page through all 117 findings (115 intersections + 1 room warning + 1 connection error).
        p1 = payload(await mcp.call_tool("get_audit_findings", {"project_id": "aud"}))
        assert p1["build_id"] == build_id
        assert p1["total"] == 117 and p1["count"] == 50 and p1["next_cursor"] is not None
        p2 = payload(
            await mcp.call_tool(
                "get_audit_findings", {"project_id": "aud", "cursor": p1["next_cursor"]}
            )
        )
        assert p2["count"] == 50 and p2["next_cursor"] is not None
        p3 = payload(
            await mcp.call_tool(
                "get_audit_findings", {"project_id": "aud", "cursor": p2["next_cursor"]}
            )
        )
        assert p3["count"] == 17 and p3["next_cursor"] is None
        assert len(p1["findings"] + p2["findings"] + p3["findings"]) == 117

        # Filter by severity and category.
        rooms = payload(
            await mcp.call_tool(
                "get_audit_findings",
                {"project_id": "aud", "severity": "warning", "category": "room"},
            )
        )
        assert rooms["total"] == 1 and rooms["findings"][0]["room_id"] == "rm1"

        conns = payload(
            await mcp.call_tool(
                "get_audit_findings",
                {"project_id": "aud", "build_id": build_id, "category": "connection"},
            )
        )
        assert conns["total"] == 1 and conns["findings"][0]["id"] == "c2"

        # Invalid cursor and missing build_id fail cleanly.
        bad_cursor = await mcp.call_tool(
            "get_audit_findings", {"project_id": "aud", "cursor": "bad"}
        )
        assert bad_cursor.isError
        no_build = await mcp.call_tool(
            "get_audit_findings", {"project_id": "aud", "build_id": "nonexistent"}
        )
        assert no_build.isError


async def test_add_annotation_view_and_model_space(tmp_path):
    async with mcp_client(tmp_path) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "ann", "name": "Ann"}))
        payload(
            await mcp.call_tool(
                "apply_building_changes",
                {
                    "project_id": "ann",
                    "expected_revision": 0,
                    "storeys": [STOREYS[0]],
                    "elements": [
                        wall("w_s", "f0", [0, 0], [10000, 0]),
                        wall("w_e", "f0", [10000, 0], [10000, 8000]),
                    ],
                },
            )
        )
        # Register a project revision for revision_cloud.
        payload(
            await mcp.call_tool(
                "set_revisions",
                {
                    "project_id": "ann",
                    "expected_revision": 1,
                    "revisions": [{"id": "rev1", "number": "P01", "description": "Initial"}],
                    "response": "summary",
                },
            )
        )
        plan_id = payload(
            await mcp.call_tool(
                "create_view",
                {
                    "project_id": "ann",
                    "expected_revision": 2,
                    "kind": "floor_plan",
                    "level_id": "f0",
                    "response": "summary",
                },
            )
        )["view_id"]
        elev_id = payload(
            await mcp.call_tool(
                "create_view",
                {
                    "project_id": "ann",
                    "expected_revision": 3,
                    "kind": "elevation",
                    "at": [5000, -5000],
                    "response": "summary",
                },
            )
        )["view_id"]

        rev = 4
        # 1. Dry-run note on plan in view space (saves nothing).
        dry = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "note",
                    "points": [[2000, 1500]],
                    "text": "Check lintel",
                    "dry_run": True,
                },
            )
        )
        assert dry["dry_run"] is True and dry["valid"] is True and dry["revision"] == rev
        assert dry["annotation"]["points"] == [[2000.0, 1500.0, 1200.0]]

        # 2. Save note in view space with summary response.
        note_res = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "note",
                    "points": [[2000, 1500]],
                    "text": "Check lintel",
                    "response": "summary",
                },
            )
        )
        rev = note_res["revision"]
        assert rev == 5 and note_res["annotation_id"].startswith("note_")
        assert "project" not in note_res

        # 3. Aligned dimension string (3 points) with offset_mm on plan.
        dim_res = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "dimension",
                    "points": [[0, 0], [5000, 0], [10000, 0]],
                    "offset_mm": 12.0,
                    "response": "summary",
                },
            )
        )
        rev = dim_res["revision"]
        assert dim_res["annotation"]["kind"] == "dimension"
        assert len(dim_res["annotation"]["points"]) == 3
        assert dim_res["annotation"]["offset_mm"] == [0.0, 12.0]

        # 4. Spot elevation in elevation view-space [across, up] -> converts v to Z!
        spot_res = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": elev_id,
                    "kind": "spot_elevation",
                    "points": [[3000, 2400]],
                    "text": "Head",
                    "points_in": "view",
                    "response": "summary",
                },
            )
        )
        rev = spot_res["revision"]
        assert spot_res["annotation"]["kind"] == "level"
        assert spot_res["annotation"]["points"][0][2] == 2400.0
        assert spot_res["annotation"]["text"] == "Head"

        # 5. Detail line in model space.
        line_res = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "detail_line",
                    "points": [[1000, 1000, 1200], [4000, 1000, 1200]],
                    "points_in": "model",
                    "line_style": "dashed",
                    "response": "summary",
                },
            )
        )
        rev = line_res["revision"]
        assert line_res["annotation"]["line_style"] == "dashed"

        # 6. Filled region & masking region & revision cloud.
        fill_res = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "filled_region",
                    "points": [[500, 500], [1500, 500], [1500, 1500], [500, 1500]],
                    "fill_pattern": "brick",
                    "line_style": "medium",
                    "response": "summary",
                },
            )
        )
        rev = fill_res["revision"]
        assert fill_res["annotation"]["fill_pattern"] == "brick"

        mask_res = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "masking_region",
                    "points": [[2500, 500], [3500, 500], [3500, 1500]],
                    "response": "summary",
                },
            )
        )
        rev = mask_res["revision"]
        assert mask_res["annotation"]["kind"] == "masking_region"

        cloud_res = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "revision_cloud",
                    "points": [[4000, 500], [6000, 500], [6000, 2000], [4000, 2000]],
                    "revision_id": "rev1",
                },
            )
        )
        assert "project" in cloud_res  # default response="full"
        assert cloud_res["annotation"]["revision_id"] == "rev1"
        rev = cloud_res["project"]["revision"]

        # Error cases: stale revision, unknown drawing, dry_run unknown revision_id.
        stale = await mcp.call_tool(
            "add_annotation",
            {
                "project_id": "ann",
                "expected_revision": 0,
                "drawing_id": plan_id,
                "kind": "note",
                "points": [[0, 0]],
                "text": "Late",
            },
        )
        assert stale.isError and stale.structuredContent["code"] == "revision_conflict"
        assert stale.structuredContent["details"]["current_revision"] == rev

        unknown_view = await mcp.call_tool(
            "add_annotation",
            {
                "project_id": "ann",
                "expected_revision": rev,
                "drawing_id": "no_view",
                "kind": "note",
                "points": [[0, 0]],
                "text": "Missing view",
            },
        )
        assert unknown_view.isError and unknown_view.structuredContent["code"] == "unknown_id"

        bad_cloud = payload(
            await mcp.call_tool(
                "add_annotation",
                {
                    "project_id": "ann",
                    "expected_revision": rev,
                    "drawing_id": plan_id,
                    "kind": "revision_cloud",
                    "points": [[4000, 500], [6000, 500], [6000, 2000]],
                    "revision_id": "rev_nope",
                    "dry_run": True,
                },
            )
        )
        assert bad_cloud["dry_run"] is True and bad_cloud["valid"] is False


async def test_preview_image_and_compare_render_to_photo(tmp_path):
    workspace = tmp_path / "ws"
    source_root = tmp_path / "photos"
    outside_dir = tmp_path / "outside"
    workspace.mkdir()
    source_root.mkdir()
    outside_dir.mkdir()

    # Synthetic images: bright washed-out render vs rich darker photo.
    bright_render = Image.new("RGB", (1600, 800), (230, 232, 235))
    rich_photo = Image.new("RGB", (640, 480), (140, 75, 45))
    # Give rich_photo tonal range by painting a dark shadow band and a bright sky band.
    for y in range(160):
        for x in range(640):
            rich_photo.putpixel((x, y), (90, 150, 220))
    for y in range(360, 480):
        for x in range(640):
            rich_photo.putpixel((x, y), (30, 35, 32))

    photo_in_source = source_root / "ref_facade.png"
    rich_photo.save(photo_in_source, format="PNG")
    photo_outside = outside_dir / "secret.png"
    rich_photo.save(photo_outside, format="PNG")

    async with mcp_client(workspace, TETRAGON_SOURCE_ROOTS=str(source_root)) as mcp:
        payload(await mcp.call_tool("create_project", {"project_id": "vis", "name": "Visual"}))
        proj_dir = workspace / "vis"
        render_id = "20261209T120000-r1"
        render_dir = proj_dir / "renders" / render_id
        render_dir.mkdir(parents=True)
        bright_render.save(render_dir / "render.png", format="PNG")

        # Also create a latest build with a PNG drawing and a PDF drawing.
        build_id = "20261209T120000-b1"
        build_dir = proj_dir / "builds" / build_id
        build_dir.mkdir(parents=True)
        (proj_dir / "latest-build.json").write_text(
            json.dumps({"build_id": build_id, "revision": 0})
        )
        Image.new("RGBA", (800, 600), (200, 220, 240, 180)).save(build_dir / "plan0.png")
        Image.new("RGB", (400, 300), (245, 245, 245)).save(build_dir / "elev0.pdf", format="PDF")
        refs_dir = proj_dir / "references"
        refs_dir.mkdir(parents=True)
        rich_photo.save(refs_dir / "site_photo.png")

        # 1. preview_image by render_id downscales 1600x800 -> 600x300 JPEG.
        prev_render = payload(
            await mcp.call_tool(
                "preview_image", {"project_id": "vis", "target": render_id, "max_px": 600}
            )
        )
        assert prev_render["project_id"] == "vis"
        assert prev_render["source"] == f"renders/{render_id}/render.png"
        assert prev_render["original_size"] == [1600, 800]
        assert prev_render["preview_size"] == [600, 300]
        assert prev_render["bytes"] > 0
        assert Path(prev_render["preview_path"]).is_file()
        assert ".cache/previews/" in Path(prev_render["preview_path"]).as_posix()

        # 2. preview_image by drawing_id (PNG) and project-relative path.
        prev_draw = payload(
            await mcp.call_tool(
                "preview_image", {"project_id": "vis", "target": "plan0", "max_px": 400}
            )
        )
        assert prev_draw["preview_size"] == [400, 300]

        prev_rel = payload(
            await mcp.call_tool(
                "preview_image",
                {"project_id": "vis", "target": "references/site_photo.png", "max_px": 320},
            )
        )
        assert prev_rel["preview_size"] == [320, 240]

        # 3. preview_image by drawing_id (PDF) when pdftoppm or sips is installed.
        if shutil.which("pdftoppm") or shutil.which("sips"):
            prev_pdf = payload(
                await mcp.call_tool(
                    "preview_image", {"project_id": "vis", "target": "elev0", "max_px": 500}
                )
            )
            assert prev_pdf["source"].endswith("elev0.pdf")
            assert Path(prev_pdf["preview_path"]).is_file()

        # 4. Path escape is strictly refused.
        escape = await mcp.call_tool(
            "preview_image", {"project_id": "vis", "target": "../outside/secret.png"}
        )
        assert escape.isError

        # 5. compare_render_to_photo against photo in configured source_roots.
        cmp = payload(
            await mcp.call_tool(
                "compare_render_to_photo",
                {
                    "project_id": "vis",
                    "render_id": render_id,
                    "photo_path": str(photo_in_source),
                    "save_contact": True,
                },
            )
        )
        assert cmp["render_id"] == render_id
        assert set(cmp["render_metrics"]) == set(METRIC_KEYS)
        assert set(cmp["photo_metrics"]) == set(METRIC_KEYS)
        assert set(cmp["deltas"]) == set(METRIC_KEYS)
        for key in METRIC_KEYS:
            expected_delta = round(cmp["render_metrics"][key] - cmp["photo_metrics"][key], 4)
            assert math.isclose(cmp["deltas"][key], expected_delta, abs_tol=1e-6)
        assert cmp["deltas"]["mean_luma"] > 0.3
        assert cmp["deltas"]["pale"] > 0.5
        joined_diag = " ".join(cmp["diagnostics"]).lower()
        assert "brighter" in joined_diag
        assert "washed out" in joined_diag or "pale" in joined_diag
        assert cmp["contact_image"] is not None
        contact_path = Path(cmp["contact_image"])
        assert contact_path.is_file() and ".cache/comparisons/" in contact_path.as_posix()
        with Image.open(contact_path) as contact_img:
            assert contact_img.format == "PNG"
            assert contact_img.width > contact_img.height

        # 6. save_contact=False omits contact image; matching images report aligned diagnostics.
        same_render_id = "20261209T120001-r2"
        same_dir = proj_dir / "renders" / same_render_id
        same_dir.mkdir(parents=True)
        rich_photo.save(same_dir / "render.png", format="PNG")
        matched = payload(
            await mcp.call_tool(
                "compare_render_to_photo",
                {
                    "project_id": "vis",
                    "render_id": same_render_id,
                    "photo_path": "references/site_photo.png",
                    "save_contact": False,
                },
            )
        )
        assert matched["contact_image"] is None
        assert all(v == 0.0 for v in matched["deltas"].values())
        assert any("closely match" in d.lower() for d in matched["diagnostics"])

        # 7. Photo outside workspace and source_roots is refused.
        refused_photo = await mcp.call_tool(
            "compare_render_to_photo",
            {
                "project_id": "vis",
                "render_id": render_id,
                "photo_path": str(photo_outside),
            },
        )
        assert refused_photo.isError
