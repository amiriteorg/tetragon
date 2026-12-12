"""Photoreal render packs step 10 (MCP/CLI presets & shot planning), step 7 (Koschmieder
visibility_km haze with sky-matched airlight), and twilight interior emission calibration."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image
from pydantic import ValidationError

from tetragon import cli
from tetragon.blender_worker import haze_airlight_rgb, twilight_interior_scale
from tetragon.geodesy import to_utm32
from tetragon.models import Project
from tetragon.render_tools import QUALITY_PRESETS, plan_shots, render_with_preset
from tetragon.rendering import SERIES_FIELDS, RenderOptions, find_blender, render
from tetragon.storage import Workspace, atomic_json

COPENHAGEN = (55.6759, 12.5698)
EASTING, NORTHING = to_utm32(*COPENHAGEN)


def boxed(x0, y0, z0, x1, y1, z1):
    vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    return dict(vertices=vertices, triangles=faces)


def _block_project(project_id="block", with_origin=True, south_windows=4, north_windows=0):
    """A 16 x 10 m, 2-storey block: south wall runs left-to-right (exterior normal -y)."""
    elements = [
        dict(
            id="south",
            kind="wall",
            storey="g",
            start=[0, 0],
            end=[16000, 0],
            height_mm=3000,
            thickness_mm=360,
            role="exterior",
        ),
        dict(
            id="south_1",
            kind="wall",
            storey="f1",
            start=[0, 0],
            end=[16000, 0],
            height_mm=3000,
            thickness_mm=360,
            role="exterior",
        ),
        dict(
            id="east",
            kind="wall",
            storey="g",
            start=[16000, 0],
            end=[16000, 10000],
            height_mm=3000,
            thickness_mm=360,
            role="exterior",
        ),
        dict(
            id="north",
            kind="wall",
            storey="g",
            start=[16000, 10000],
            end=[0, 10000],
            height_mm=3000,
            thickness_mm=360,
            role="exterior",
        ),
        dict(
            id="west",
            kind="wall",
            storey="g",
            start=[0, 10000],
            end=[0, 0],
            height_mm=3000,
            thickness_mm=360,
            role="exterior",
            party_wall=True,
        ),
    ]
    for i in range(south_windows):
        elements.append(
            dict(
                id=f"ws{i}",
                kind="window",
                storey="g",
                host="south",
                offset_mm=1500 + i * 3200,
                width_mm=1500,
                sill_mm=900,
                height_mm=1600,
            )
        )
        elements.append(
            dict(
                id=f"wsu{i}",
                kind="window",
                storey="f1",
                host="south_1",
                offset_mm=1500 + i * 3200,
                width_mm=1500,
                sill_mm=900,
                height_mm=1600,
            )
        )
    for i in range(north_windows):
        elements.append(
            dict(
                id=f"wn{i}",
                kind="window",
                storey="g",
                host="north",
                offset_mm=1500 + i * 3200,
                width_mm=1500,
                sill_mm=900,
                height_mm=1600,
            )
        )
    site = dict(origin_easting_m=EASTING, origin_northing_m=NORTHING) if with_origin else {}
    return Project.model_validate(
        dict(
            id=project_id,
            name="Block",
            site=site,
            storeys=[
                dict(id="g", name="Ground", elevation_mm=0, height_mm=3000),
                dict(id="f1", name="First", elevation_mm=3000, height_mm=3000),
            ],
            elements=elements,
        )
    )


def _write_site_ref(ws, project_id, buildings):
    site_dir = ws.project_dir(project_id) / "site-reference"
    site_dir.mkdir(parents=True, exist_ok=True)
    atomic_json(
        site_dir / "site_reference.json",
        dict(project_id=project_id, context_buildings=buildings),
    )


def _neighbour(bid, y_near, y_far, x0=0.0, x1=16.0, eave_m=12.0, party=None):
    ring = [[x0, y_far], [x1, y_far], [x1, y_near], [x0, y_near]]
    return dict(
        id=bid,
        ring=ring,
        party=party if party is not None else [False, False, True, False],
        eave_m=eave_m,
        roof=ring,
        cap=ring,
        ridge_m=eave_m + 2.0,
    )


def test_quality_presets_and_render_with_preset_options(tmp_path):
    assert QUALITY_PRESETS == {
        "preview": (1280, 720, 32),
        "final": (1920, 1080, 96),
        "hero": (2560, 1440, 160),
    }
    ws = Workspace(tmp_path)
    seen = []

    def fake_render(workspace, project_id, build_id, options, progress=None):
        seen.append((project_id, build_id, options, progress))
        return {"render_id": "r1", "options": options}

    cb = lambda msg: None  # noqa: E731
    with patch("tetragon.rendering.render", side_effect=fake_render):
        out = render_with_preset(
            ws,
            "proj",
            "b1",
            look="blue-hour",
            shot="elevation",
            facade="south",
            quality="final",
            site_reference=True,
            overrides={"visibility_km": 12.0, "keep_scene": False},
            gates="off",
            progress=cb,
        )
    assert out["render_id"] == "r1"
    pid, bid, opts, progress = seen[0]
    assert (pid, bid, progress) == ("proj", "b1", cb)
    assert opts == {
        "width": 1920,
        "height": 1080,
        "samples": 96,
        "gates": "off",
        "look": "blue-hour",
        "shot": "elevation",
        "facade": "south",
        "site_reference": True,
        "visibility_km": 12.0,
        "keep_scene": False,
    }
    # Overrides can override preset dimensions or drop shot for manual camera.
    with patch("tetragon.rendering.render", side_effect=fake_render):
        render_with_preset(
            ws,
            "proj",
            "b1",
            quality="hero",
            overrides={"width": 640, "shot": None, "camera_location_m": [0, -10, 2]},
        )
    assert seen[1][2]["width"] == 640 and seen[1][2]["samples"] == 160
    assert "shot" not in seen[1][2]
    with pytest.raises(ValueError, match="Unknown quality preset"):
        render_with_preset(ws, "proj", "b1", quality="ultra")


def test_plan_shots_ranks_facades_solves_sun_and_checks_cover_warnings(tmp_path):
    ws = Workspace(tmp_path)
    proj = _block_project("clean", with_origin=True, south_windows=4, north_windows=0)
    ws.save(proj)

    # Without close neighbours: hero facade street_eye recommended with no composition warnings.
    plan = plan_shots(ws, "clean", look="summer-golden")
    assert plan["hero_facade"]["id"] == "south"
    assert set(plan["shots"]) == {"street_eye", "elevation", "aerial_oblique"}
    assert plan["sun_position"] is not None
    assert 2 <= plan["sun_position"]["elevation_deg"] <= 6
    assert plan["cover"]["shot"] == "street_eye"
    assert plan["cover"]["facade"] == "south"
    assert plan["cover"]["warnings"] == []
    assert plan["site_reference_checked"] is False

    # Distant neighbour across a 16 m street does NOT trigger the 12 m warning.
    _write_site_ref(ws, "clean", [_neighbour("far-nb", y_near=-16.0, y_far=-26.0)])
    far_plan = plan_shots(ws, "clean", look="summer-golden", shots=["street_eye"])
    assert far_plan["site_reference_checked"] is True
    assert set(far_plan["shots"]) == {"street_eye"}
    assert far_plan["hero_facade"]["obstruction"] is None
    assert far_plan["cover"]["shot"] == "street_eye"
    assert far_plan["cover"]["warnings"] == []

    # Blank neighbour wall standing 7 m directly in front of the hero facade: warning + fallback.
    _write_site_ref(ws, "clean", [_neighbour("close-gable", y_near=-7.0, y_far=-15.0)])
    blocked = plan_shots(ws, "clean", look="summer-golden")
    assert blocked["hero_facade"]["obstruction"]["building_id"] == "close-gable"
    assert blocked["hero_facade"]["obstruction"]["distance_m"] == 7.0
    assert blocked["hero_facade"]["obstruction"]["blank_wall"] is True
    assert blocked["cover"]["shot"] == "aerial_oblique"
    assert any("close-gable" in w and "7.0 m" in w for w in blocked["warnings"])

    # When an unobstructed well-glazed alternative facade exists, cover recommends street_eye on it.
    proj_two = _block_project("two-front", with_origin=True, south_windows=4, north_windows=4)
    ws.save(proj_two)
    _write_site_ref(ws, "two-front", [_neighbour("alley-wall", y_near=-5.5, y_far=-12.0)])
    alt_plan = plan_shots(ws, "two-front", look="summer-golden")
    assert alt_plan["hero_facade"]["id"] == "south"
    assert alt_plan["cover"]["shot"] == "street_eye"
    assert alt_plan["cover"]["facade"] == "north"
    assert any("alley-wall" in w for w in alt_plan["warnings"])

    # Pinning the obstructed facade forces aerial_oblique instead of switching facades.
    pinned = plan_shots(ws, "two-front", look="summer-golden", facade="south")
    assert pinned["cover"]["shot"] == "aerial_oblique" and pinned["cover"]["facade"] == "south"

    # Low-glazing hero facade triggers a clear warning and moves cover off street_eye.
    blank = _block_project("blank", with_origin=True, south_windows=0, north_windows=0)
    ws.save(blank)
    blank_plan = plan_shots(ws, "blank", look="nordic-overcast")
    assert blank_plan["hero_facade"]["glazed_share"] == 0.0
    assert blank_plan["cover"]["shot"] == "aerial_oblique"
    assert any("low glazing" in w for w in blank_plan["warnings"])

    # Project without site origin still plans cameras with a clear sun warning.
    no_origin = _block_project("no-origin", with_origin=False, south_windows=4)
    ws.save(no_origin)
    no_sun_plan = plan_shots(ws, "no-origin", look="summer-golden")
    assert no_sun_plan["sun_position"] is None
    assert any("no site origin" in w for w in no_sun_plan["warnings"])
    assert "street_eye" in no_sun_plan["shots"]

    # Validation errors on bad look or shot.
    with pytest.raises(ValueError, match="Unknown look"):
        plan_shots(ws, "clean", look="not-a-look")
    with pytest.raises(ValueError, match="Unknown shot"):
        plan_shots(ws, "clean", shots=["worms_eye"])


def test_visibility_km_validation_and_helpers():
    assert RenderOptions().visibility_km is None
    assert "visibility_km" in SERIES_FIELDS
    assert RenderOptions(visibility_km=0.5).visibility_km == 0.5
    assert RenderOptions(visibility_km=18.0).visibility_km == 18.0
    assert RenderOptions(visibility_km=80.0).visibility_km == 80.0
    for bad in ({"visibility_km": 0.4}, {"visibility_km": 80.1}, {"visibility_km": -5}):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(bad)

    # Sky-matched Koschmieder airlight across regimes.
    golden = haze_airlight_rgb(4.0, "physical")
    assert golden[0] > golden[1] > golden[2] > 0  # warm amber-gold
    horizon = haze_airlight_rgb(0.0, "auto")
    assert horizon[0] > horizon[1] > horizon[2] > 0
    day = haze_airlight_rgb(35.0, "auto")
    assert day[2] > day[1] > day[0] > 0  # clean cool sky blue
    assert haze_airlight_rgb(None, "auto") == day
    overcast = haze_airlight_rgb(20.0, "overcast")
    assert overcast[2] >= overcast[1] >= overcast[0] > 0
    assert max(overcast) - min(overcast) < 0.06  # neutral cool grey
    dusk_4 = haze_airlight_rgb(-4.0, "physical")
    dusk_6 = haze_airlight_rgb(-6.0, "physical")
    dusk_8 = haze_airlight_rgb(-8.0, "physical")
    for dusk in (dusk_4, dusk_6, dusk_8):
        assert dusk[2] > dusk[1] > dusk[0] > 0  # deep twilight blue, not switched off
    assert dusk_4[2] > dusk_6[2] > dusk_8[2]

    # Twilight interior emission calibration: daylight unchanged, smooth decay below +2 deg.
    assert twilight_interior_scale(None) == 1.0
    assert twilight_interior_scale(25.0) == 1.0
    assert twilight_interior_scale(2.0) == 1.0
    s0 = twilight_interior_scale(0.0)
    sm2 = twilight_interior_scale(-2.0)
    sm4 = twilight_interior_scale(-4.0)
    sm6 = twilight_interior_scale(-6.0)
    sm8 = twilight_interior_scale(-8.0)
    assert 1.0 > s0 > sm2 > sm4 > sm6 > sm8 >= 0.001
    assert sm6 < 0.01  # blue-hour auto-exposure (+6 EV) won't clip lit rooms


async def test_mcp_render_pack_tools_and_render_project_docstring(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path)},
    )

    def payload(result):
        assert not result.isError, result.content
        return json.loads("".join(c.text for c in result.content if hasattr(c, "text")))

    ws = Workspace(tmp_path)
    proj = _block_project("mcp-render", with_origin=True, south_windows=4)
    ws.save(proj)
    _write_site_ref(ws, "mcp-render", [_neighbour("near-nb", y_near=-8.0, y_far=-16.0)])
    # Publish a synthetic render report with look metrics for check_render_look.
    rdir = ws.project_dir("mcp-render") / "renders" / "20261209T120000-abcd1234"
    rdir.mkdir(parents=True)
    atomic_json(
        rdir / "report.json",
        {
            "render_id": "20261209T120000-abcd1234",
            "options": {},
            "look_gates": {
                "profile": "daylight_street",
                "profile_source": "inferred",
                "metrics": {
                    "frame": {
                        "mean_luma": 0.50,
                        "p5": 0.14,
                        "p50": 0.52,
                        "p95": 0.80,
                        "range": 0.66,
                        "clip_high": 0.001,
                        "clip_low": 0.002,
                        "mean_saturation": 0.28,
                        "colourfulness": 40.0,
                        "pale": 0.10,
                    }
                },
            },
        },
    )

    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}

        new_tools = {
            "list_render_looks": True,
            "plan_render_shots": True,
            "render_preset": False,
            "check_render_look": True,
            "render_series": False,
            "render_timelapse": False,
        }
        for name, expected_ro in new_tools.items():
            assert name in tools
            hints = tools[name].annotations
            assert hints is not None and hints.readOnlyHint is expected_ro
            assert hints.openWorldHint is False
            if not expected_ro:
                assert hints.destructiveHint is False and hints.idempotentHint is False

        # Verify render_project docstring names ONLY real RenderOptions fields.
        desc = tools["render_project"].description
        for fake in ("sun_elevation_deg", "sun_azimuth_deg", "lens_mm", "shift_y"):
            assert not re.search(rf"\b{fake}\b", desc), f"Stale option {fake} in docstring"
        for required in (
            "look",
            "shot",
            "exposure",
            "glass_preset",
            "keep_scene",
            "visibility_km",
            "site_reference",
        ):
            assert re.search(rf"\b{required}\b", desc), f"Missing {required} in docstring"
        # Every snake_case option token in render_project's docstring is real.
        real_fields = set(RenderOptions.model_fields)
        allowed_extra = {
            "street_eye",
            "aerial_oblique",
            "clear_single",
            "double_low_e",
            "latitude_deg",
            "longitude_deg",
            "prepare_site_reference",
        }
        snake_tokens = set(re.findall(r"\b[a-z]+_[a-z0-9_]+\b", desc))
        assert snake_tokens <= real_fields | allowed_extra

        # 1. list_render_looks
        looks_res = payload(await client.call_tool("list_render_looks", {}))
        assert {item["id"] for item in looks_res["looks"]} == {
            "summer-golden",
            "summer-day",
            "summer-morning",
            "nordic-overcast",
            "blue-hour",
            "aerial-oblique",
        }
        assert set(looks_res["quality_presets"]) == {"preview", "final", "hero"}

        # 2. plan_render_shots
        plan = payload(
            await client.call_tool(
                "plan_render_shots", {"project_id": "mcp-render", "look": "summer-golden"}
            )
        )
        assert plan["hero_facade"]["id"] == "south"
        assert plan["cover"]["shot"] == "aerial_oblique"
        assert any("near-nb" in w for w in plan["warnings"])

        # 3. check_render_look
        checked = payload(
            await client.call_tool(
                "check_render_look",
                {"project_id": "mcp-render", "render_id": "20261209T120000-abcd1234"},
            )
        )
        assert checked["profile"] == "daylight_street" and checked["passed"] is True
        re_aerial = payload(
            await client.call_tool(
                "check_render_look",
                {
                    "project_id": "mcp-render",
                    "render_id": "20261209T120000-abcd1234",
                    "profile": "aerial_oblique",
                },
            )
        )
        assert re_aerial["profile"] == "aerial_oblique" and re_aerial["profile_source"] == "user"

        # 4-6. render_preset, render_series, render_timelapse validate & error cleanly over MCP.
        bad_preset = await client.call_tool(
            "render_preset",
            {
                "project_id": "mcp-render",
                "build_id": "20261209T120000-0123abcd",
                "look": "summer-golden",
                "quality": "preview",
                "site_reference": False,
            },
        )
        assert bad_preset.isError and "no render mesh" in bad_preset.content[0].text.lower()

        bad_series = await client.call_tool(
            "render_series",
            {"project_id": "mcp-render", "build_id": "20261209T120000-0123abcd", "shots": []},
        )
        assert bad_series.isError and "1 to 120 shots" in bad_series.content[0].text

        bad_tl = await client.call_tool(
            "render_timelapse",
            {
                "project_id": "mcp-render",
                "build_id": "20261209T120000-0123abcd",
                "start": "2026-06-21T18:00:00",
                "end": "2026-06-21T19:00:00",
            },
        )
        assert bad_tl.isError and "UTC offsets" in bad_tl.content[0].text


def test_cli_shots_and_render_look(tmp_path, capsys):
    ws = Workspace(tmp_path)
    proj = _block_project("cli-demo", with_origin=True, south_windows=4)
    ws.save(proj)

    with patch(
        "sys.argv",
        ["tetragon", "--workspace", str(tmp_path), "shots", "cli-demo", "--look", "summer-golden"],
    ):
        assert cli.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hero_facade"]["id"] == "south"
    assert out["cover"]["shot"] == "street_eye"
    assert set(out["shots"]) == {"street_eye", "elevation", "aerial_oblique"}

    calls = []

    def fake_preset(*args, **kwargs):
        calls.append((args[1:], kwargs))
        return {"render_id": "r-preset", "image": "/tmp/render.png"}

    with patch("tetragon.render_tools.render_with_preset", side_effect=fake_preset):
        with patch(
            "sys.argv",
            [
                "tetragon",
                "--workspace",
                str(tmp_path),
                "render-look",
                "cli-demo",
                "20260101-build",
                "--look",
                "blue-hour",
                "--shot",
                "elevation",
                "--facade",
                "south",
                "--quality",
                "final",
                "--site-reference",
            ],
        ):
            assert cli.main() == 0
    rendered = json.loads(capsys.readouterr().out)
    assert rendered["render_id"] == "r-preset"
    assert calls[0] == (
        ("cli-demo", "20260101-build"),
        dict(
            look="blue-hour",
            shot="elevation",
            facade="south",
            quality="final",
            site_reference=True,
            overrides=None,
            gates="report",
        ),
    )


def _house_build(tmp_path, extra_meshes=()):
    ws = Workspace(tmp_path)
    proj = Project.model_validate(
        dict(
            id="house",
            name="House",
            site=dict(origin_easting_m=EASTING, origin_northing_m=NORTHING),
            storeys=[
                dict(id="g", name="Ground", elevation_mm=0, height_mm=3000),
                dict(id="f1", name="First", elevation_mm=3000, height_mm=3000),
            ],
            elements=[
                dict(
                    id="s1",
                    kind="wall",
                    storey="g",
                    start=[0, 0],
                    end=[6000, 0],
                    height_mm=6000,
                    thickness_mm=300,
                    role="exterior",
                ),
            ],
        )
    )
    ws.save(proj)
    bdir = ws.project_dir("house") / "builds" / "20260101-house"
    bdir.mkdir(parents=True)
    meshes = [
        dict(element_id="s1", role="brick", **boxed(0, 0, 0, 1.0, 0.3, 6)),
        dict(element_id="s2", role="brick", **boxed(2.2, 0, 0, 3.8, 0.3, 6)),
        dict(element_id="s3", role="brick", **boxed(5.0, 0, 0, 6.0, 0.3, 6)),
        dict(element_id="s4", role="brick", **boxed(1.0, 0, 0, 2.2, 0.3, 1)),
        dict(element_id="s5", role="brick", **boxed(1.0, 0, 2.2, 2.2, 0.3, 4)),
        dict(element_id="s6", role="brick", **boxed(1.0, 0, 5.2, 2.2, 0.3, 6)),
        dict(element_id="s7", role="brick", **boxed(3.8, 0, 0, 5.0, 0.3, 1)),
        dict(element_id="s8", role="brick", **boxed(3.8, 0, 2.2, 5.0, 0.3, 4)),
        dict(element_id="s9", role="brick", **boxed(3.8, 0, 5.2, 5.0, 0.3, 6)),
        dict(element_id="n", role="brick", **boxed(0, 5.7, 0, 6, 6, 6)),
        dict(element_id="w", role="brick", **boxed(0, 0.3, 0, 0.3, 5.7, 6)),
        dict(element_id="e", role="brick", **boxed(5.7, 0.3, 0, 6, 5.7, 6)),
        dict(element_id="f0", role="concrete", **boxed(0.3, 0.3, 0, 5.7, 5.7, 0.2)),
        dict(element_id="f1", role="concrete", **boxed(0.3, 0.3, 2.8, 5.7, 5.7, 3.2)),
        dict(element_id="f2", role="concrete", **boxed(0.3, 0.3, 5.8, 5.7, 5.7, 6.0)),
        dict(element_id="win1", role="glass", **boxed(1.0, 0.14, 1.0, 2.2, 0.16, 2.2)),
        dict(element_id="win2", role="glass", **boxed(3.8, 0.14, 1.0, 5.0, 0.16, 2.2)),
        dict(element_id="win3", role="glass", **boxed(1.0, 0.14, 4.0, 2.2, 0.16, 5.2)),
        dict(element_id="win4", role="glass", **boxed(3.8, 0.14, 4.0, 5.0, 0.16, 5.2)),
        *extra_meshes,
    ]
    atomic_json(
        bdir / "render-mesh.json",
        dict(project_id="house", project_revision=0, meshes=meshes, balconies=[]),
    )
    atomic_json(bdir / "report.json", dict(project_revision=0))
    atomic_json(bdir / "project.json", proj.model_dump(mode="json"))
    return ws, "house", bdir.name


def test_blue_hour_lit_windows_stay_warm_and_unclipped_in_blender(tmp_path):
    """Real Blender blue-hour render (`look='blue-hour'`, `lights_on=0.6`, `exposure='auto'`):
    twilight interior attenuation keeps `subject_clip_high < 0.05` and lit rooms warm amber
    instead of blowing out to pure clipped white under +6 EV auto-exposure."""
    if not find_blender():
        pytest.skip("Blender not installed")
    ws, pid, bid = _house_build(tmp_path)
    result = render_with_preset(
        ws,
        pid,
        bid,
        look="blue-hour",
        shot=None,
        quality="preview",
        overrides={
            "lights_on": 0.6,
            "exposure": "auto",
            "context": "courtyard",
            "width": 480,
            "height": 300,
            "samples": 16,
            "device": "cpu",
            "keep_scene": False,
            "camera_location_m": [3.0, -11.0, 1.6],
            "camera_target_m": [3.0, 0.0, 3.0],
            "camera_lens_mm": 35.0,
        },
    )
    assert result["sun_position"]["elevation_deg"] < -4.0
    assert result["exposure"]["ev"] > 3.0
    assert result["night"]["lit_rooms"] >= 1
    metrics = result["look_gates"]["metrics"]
    assert metrics["subject"]["clip_high"] < 0.05
    assert metrics["frame"]["clip_high"] < 0.05
    assert metrics["glass"]["mean_luma"] < 0.92
    # Lit room pixels read warm amber (R > G > B), not pure clipped white (255, 255, 255).
    pixels = list(Image.open(result["image"]).get_flattened_data())
    warm = [p for p in pixels if p[0] > 120 and p[0] > p[1] > p[2]]
    assert len(warm) >= 200
    mean_r = sum(p[0] for p in warm) / len(warm)
    mean_b = sum(p[2] for p in warm) / len(warm)
    assert mean_r - mean_b > 15


def test_koschmieder_visibility_km_haze_in_blender(tmp_path):
    """Real Blender verification of sky-matched Koschmieder haze (`visibility_km`):
    a distant wall 250 m away shifts strongly toward sky-matched airlight at visibility_km=0.5
    compared to visibility_km=80.0, while sky pixels remain untouched; also works at twilight."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    # Dark distant slab at y = 250 m directly behind the camera's sightline.
    distant = dict(element_id="far_block", role="brick", **boxed(-80, 250, 0, 80, 260, 40))
    ws, pid, bid = _house_build(tmp_path, extra_meshes=[distant])

    common = dict(
        context="courtyard",
        width=320,
        height=240,
        samples=8,
        device="cpu",
        keep_scene=False,
        exposure=-1.5,
        sky="physical",
        sun=dict(time="2026-06-21T16:00:00+02:00", latitude_deg=55.6759, longitude_deg=12.5698),
        camera_location_m=[30.0, -20.0, 12.0],
        camera_target_m=[30.0, 250.0, 18.0],
        camera_lens_mm=35.0,
    )
    clear = render(ws, pid, bid, {**common, "visibility_km": 80.0})
    hazy = render(ws, pid, bid, {**common, "visibility_km": 0.5})

    im_clear = Image.open(clear["image"])
    im_hazy = Image.open(hazy["image"])
    # Sky pixel near the top of the frame must stay identical (Depth >= 1e8 gated out).
    sky_clear = im_clear.getpixel((160, 5))
    sky_hazy = im_hazy.getpixel((160, 5))
    assert max(abs(a - b) for a, b in zip(sky_clear, sky_hazy, strict=True)) <= 2
    # Distant block near frame centre (~270 m away) shifts markedly toward cool sky airlight.
    far_clear = im_clear.getpixel((160, 120))
    far_hazy = im_hazy.getpixel((160, 120))
    assert far_hazy[2] > far_clear[2] + 15  # visibly veils toward cool blue airlight

    # At twilight, visibility_km still enables Depth pass and applies twilight airlight
    # (unlike legacy aerial_haze which turns off at twilight).
    probe = tmp_path / "probe_vis.py"
    worker = str(Path("src/tetragon/blender_worker.py").resolve())
    stage = tmp_path / "stage_twilight"
    stage.mkdir()
    (stage / "mesh.json").write_text(
        (ws.project_dir(pid) / "builds" / bid / "render-mesh.json").read_text()
    )
    twilight_opts = RenderOptions(
        width=320,
        height=240,
        samples=8,
        device="cpu",
        keep_scene=False,
        gates="off",
        visibility_km=1.0,
        sun=dict(time="2026-09-21T20:00:00+02:00", latitude_deg=55.6759, longitude_deg=12.5698),
    )
    (stage / "request.json").write_text(
        json.dumps(
            {
                **twilight_opts.model_dump(mode="json"),
                "assets": None,
                "balcony_layout": [],
                "sun_position": dict(
                    azimuth_deg=290.0, elevation_deg=-6.0, direction=[-0.93, 0.34, -0.10]
                ),
            }
        )
    )
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {worker!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
w.main(Path({str(stage)!r}))
scene = bpy.context.scene
tree = scene.compositing_node_group
ops = [n.operation for n in tree.nodes if n.type == "MATH"] if tree else []
print("RESULT" + json.dumps({{
    "use_pass_z": scene.view_layers[0].use_pass_z,
    "use_pass_mist": scene.view_layers[0].use_pass_mist,
    "has_exponent": "EXPONENT" in ops,
}}))
"""
    )
    run = subprocess.run(
        [
            str(blender),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(probe),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(next(x for x in run.stdout.splitlines() if x.startswith("RESULT"))[6:])
    assert out == {"use_pass_z": True, "use_pass_mist": False, "has_exponent": True}


def test_sill_lamps_are_off_by_day():
    """A sales audit: daylight renders showed the windowsills' opal table lamps lit.
    They glow only when rooms have their lights on (RenderOptions.lights_on), as at dusk."""
    from tetragon.blender_worker import sill_lamp_emission

    assert sill_lamp_emission(0.0) == 0.0
    assert sill_lamp_emission(0.5) > 0
