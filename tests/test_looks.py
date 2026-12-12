"""Named looks: versioned render settings shipped with the package, resolved into plain
options with a solved sun (photoreal render packs, step 4)."""

import json
import subprocess
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image
from pydantic import ValidationError

from tetragon.geodesy import to_utm32
from tetragon.looks import (
    LOOKS,
    Look,
    camera_facade_bearing,
    list_looks,
    load_look,
    resolve,
    solve_sun,
)
from tetragon.rendering import RenderOptions, find_blender, solar_position
from tetragon.storage import Workspace, atomic_json

WORKER = str(Path("src/tetragon/blender_worker.py").resolve())
COPENHAGEN = (55.6759, 12.5698)
EASTING, NORTHING = to_utm32(*COPENHAGEN)
SITE = dict(origin_easting_m=EASTING, origin_northing_m=NORTHING, north_angle_deg=0.0)


def test_shipped_looks_load_and_validate():
    shipped = {(row["id"], row["version"]) for row in list_looks()}
    assert shipped == {
        ("summer-golden", 1),
        ("summer-golden", 2),
        ("summer-day", 1),
        ("summer-day", 2),
        ("summer-morning", 1),
        ("nordic-overcast", 1),
        ("blue-hour", 1),
        ("blue-hour", 2),
        ("aerial-oblique", 1),
        ("aerial-oblique", 2),
    }
    for path in LOOKS.glob("*.json"):
        look = Look.model_validate(json.loads(path.read_text()))
        assert path.name == f"{look.id}@{look.version}.json"
        RenderOptions.model_validate(look.options)
        # Every look is photoreal with real glass, metered exposure and AgX.
        assert look.options["photoreal"] and look.options["glass_preset"] == "double_low_e"
        assert look.options["exposure"] == "auto" and look.options["tone_mapping"] == "agx"
    # summer-golden@2 and summer-day@2 choose their contrast per scene; each @1, released,
    # keeps its own.
    assert load_look("summer-golden").version == 2
    assert load_look("summer-golden").options["agx_look"] == "auto"
    assert load_look("summer-golden@1").options["agx_look"] == "medium_high_contrast"
    assert load_look("summer-day").version == 2
    assert load_look("summer-day").options["agx_look"] == "auto"
    assert load_look("summer-day@1").options["agx_look"] == "medium_high_contrast"
    assert load_look("summer-golden@1").title == "Summer golden hour"
    # blue-hour@2 meters to 0.30 so its horizon's blue keeps its headroom; @1 keeps 0.38.
    assert load_look("blue-hour").version == 2
    assert load_look("blue-hour").options["exposure_target"] == 0.30
    assert "exposure_target" not in load_look("blue-hour@1").options
    # aerial-oblique@2 de-lights its orthophoto ground; @1, released, keeps the photo as it is.
    assert load_look("aerial-oblique").version == 2
    assert load_look("aerial-oblique").options["ortho_ground_delight"] == 0.6
    assert "ortho_ground_delight" not in load_look("aerial-oblique@1").options
    assert load_look("nordic-overcast").sun is None
    assert load_look("blue-hour").sun.elevation_deg == (-8, -4)
    for bad, message in (
        ("sunset", "Unknown look"),
        ("summer-golden@7", "no version 7"),
        ("Summer Golden", "not id or id@version"),
        ("summer-golden@0", "not id or id@version"),
    ):
        with pytest.raises(ValueError, match=message):
            load_look(bad)


def test_a_look_sets_only_plain_render_options():
    look = dict(id="x", version=1, title="X", intent="x", profile="daylight_street")
    assert Look.model_validate({**look, "options": {"photoreal": True}}).options
    for options in (
        {"width": 3200},  # sizes belong to the shot or the caller
        {"camera_location_m": [0, 0, 2]},
        {"look": "summer-day"},
        {"glass_preset": "double_low_e"},  # needs photoreal: options are validated
        {"tint": 1},
    ):
        with pytest.raises(ValidationError):
            Look.model_validate({**look, "options": options})
    with pytest.raises(ValidationError):
        Look.model_validate({**look, "sun": {"elevation_deg": [9, 4], "months": [6]}})


def test_the_sun_is_solved_in_its_band():
    golden = load_look("summer-golden").sun
    plain = solve_sun(golden, *COPENHAGEN, 2026)
    when = datetime.fromisoformat(plain["time"])
    azimuth, elevation = solar_position(when, *COPENHAGEN)
    assert 2 <= elevation <= 6 and plain["month"] == 6 and when.hour >= 18  # an evening
    assert plain["fallback_month"] is False and plain["given_up"] == []
    assert elevation == pytest.approx(plain["elevation_deg"], abs=0.01)
    # A south-west facade never sees June's evening sun at 2-6 degrees from 35-70 degrees off
    # its normal: September does (the research report's fallback).
    south = solve_sun(golden, *COPENHAGEN, 2026, facade_bearing_deg=200)
    when = datetime.fromisoformat(south["time"])
    azimuth, elevation = solar_position(when, *COPENHAGEN)
    assert south["month"] == 9 and south["fallback_month"] is True
    assert 35 <= abs((azimuth - 200 + 180) % 360 - 180) <= 70 and 2 <= elevation <= 6
    # Due south, no month's 2-6 degree evening sun stands 35-70 off the normal (it sets in
    # the west): the facade rule is given up, and said so.
    due_south = solve_sun(golden, *COPENHAGEN, 2026, facade_bearing_deg=180)
    assert due_south["given_up"] == ["facade_incidence"]
    # Morning, and blue hour below the horizon.
    morning = solve_sun(golden.model_copy(update={"prefer": "morning"}), *COPENHAGEN, 2026)
    assert datetime.fromisoformat(morning["time"]).hour < 6
    dusk = solve_sun(load_look("blue-hour").sun, *COPENHAGEN, 2026)
    assert -8 <= dusk["elevation_deg"] <= -4 and dusk["month"] == 9
    # A facade the band cannot rake gives up the facade rule (front light), and says so.
    day = solve_sun(load_look("summer-day").sun, *COPENHAGEN, 2026, facade_bearing_deg=20)
    assert day["given_up"] == ["facade_incidence"] and 28 <= day["elevation_deg"] <= 45
    with pytest.raises(ValueError, match="never stands"):
        solve_sun(golden.model_copy(update={"elevation_deg": (70, 80)}), *COPENHAGEN, 2026)


def test_the_facade_faces_the_camera():
    camera = {"camera_location_m": [0, -30, 1.6], "camera_target_m": [0, 0, 10]}
    assert camera_facade_bearing(camera, 0) == 180  # model -y is south
    assert camera_facade_bearing(camera, 90) == 90  # north lies along model +x: -y is east
    assert camera_facade_bearing({}, 0) is None


def test_a_look_resolves_under_the_callers_options():
    options = RenderOptions(look="summer-golden", width=960, height=540, weathering=0.6)
    resolved, record = resolve(options, SITE, year=2026)
    # The latest version: summer-golden@2, its contrast chosen per scene.
    assert resolved.look == "summer-golden@2" and resolved.gate_profile == "daylight_street"
    assert resolved.agx_look == "auto"
    assert resolved.width == 960 and resolved.weathering == 0.6  # the caller's
    assert resolved.glass_preset == "double_low_e" and resolved.exposure == "auto"
    assert resolved.sky == "physical" and resolved.sky_dust == 2.5
    assert resolved.sun.latitude_deg == pytest.approx(COPENHAGEN[0], abs=1e-4)
    assert record["resolved_from"]["weathering"] == "user"
    assert record["resolved_from"]["glass_preset"] == "look:summer-golden@2"
    assert record["resolved_from"]["sun"] == "look:summer-golden@2 (solved)"
    assert record["sun"]["month"] == 6 and record["warnings"] == [
        "weathering 0.6 is past the look's guardrail (max 0.5)"
    ]
    # The caller's own sun, profile and glazing win; glazing drops the look's glass.
    mine = RenderOptions(
        look="summer-golden@1",
        sun=dict(time="2026-09-15T18:30:00+02:00", latitude_deg=55.68, longitude_deg=12.57),
        gate_profile="aerial_oblique",
        glazing="reflective",
    )
    resolved, record = resolve(mine, SITE, year=2026)
    assert resolved.sun.time.hour == 18 and record["sun"] is None
    assert resolved.gate_profile == "aerial_oblique" and resolved.glass_preset is None
    assert resolved.glazing == "reflective"
    # An overcast look has no sun to solve, and needs no site origin.
    overcast, record = resolve(RenderOptions(look="nordic-overcast"), {}, year=2026)
    assert overcast.sky == "overcast" and overcast.sun is None and record["sun"] is None
    assert overcast.gate_profile == "overcast"
    with pytest.raises(ValueError, match="site origin"):
        resolve(RenderOptions(look="blue-hour"), {}, year=2026)
    # An explicit camera's facade steers the sun: a south-west facade takes September.
    camera = dict(camera_location_m=[-30, -60, 1.6], camera_target_m=[0, 0, 12])
    resolved, record = resolve(RenderOptions(look="summer-golden", **camera), SITE, 2026)
    assert record["sun"]["facade_bearing_deg"] == pytest.approx(206.57, abs=0.01)
    assert record["sun"]["month"] == 9


def test_look_and_sky_options_validate():
    assert RenderOptions().look is None and RenderOptions().sky == "auto"
    assert RenderOptions(look="summer-golden@12").look == "summer-golden@12"
    for invalid in (
        {"look": "Summer"},
        {"look": "golden@"},
        {"sky": "cloudy"},
        {
            "sky": "overcast",
            "sun": dict(time="2026-06-24T15:00:00+02:00", latitude_deg=55.7, longitude_deg=12.6),
        },
        {"sky": "overcast", "sky_dust": 2},
        {"sky_dust": 11},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_a_render_records_its_resolved_look(tmp_path, project):
    """Publishing (a stub Blender): the worker gets the resolved options, the report the look
    record and the resolved options, so a render without the look reproduces it."""
    project = project.model_copy(
        update={
            "site": project.site.model_copy(
                update={"origin_easting_m": EASTING, "origin_northing_m": NORTHING}
            )
        }
    )
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", dict(project_id=project.id, project_revision=0, meshes=[])
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    seen = {}

    def blender(args, **kwargs):
        stage = Path(kwargs["cwd"])
        seen.update(json.loads((stage / "request.json").read_text()))
        Image.new("RGB", (320, 240), (120, 130, 140)).save(stage / "render.png")
        (stage / "result.json").write_text(json.dumps({"timings_s": {}}))
        return subprocess.CompletedProcess(args, 0)

    options = {"look": "blue-hour", "width": 320, "height": 240, "keep_scene": False}
    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with patch("tetragon.rendering.subprocess.run", side_effect=blender):
            from tetragon.rendering import render

            result = render(ws, project.id, source.name, options)
    assert seen["look"] == "blue-hour@2" and seen["lights_on"] == 0.6
    assert seen["exposure_meter"]["target"] == 0.30  # @2 meters lower than the profile's 0.38
    assert seen["exposure"] == "auto" and seen["exposure_meter"]["profile"] == "blue_hour"
    assert seen["sun_position"]["elevation_deg"] == pytest.approx(-6, abs=2.1)
    assert result["look"]["id"] == "blue-hour" and result["look"]["sun"]["month"] == 9
    assert result["options"]["look"] == "blue-hour@2" and result["options"]["width"] == 320
    again = RenderOptions.model_validate(result["options"])
    assert again.sun is not None and again.glass_preset == "double_low_e"


def test_a_photoreal_render_without_a_look_weathers_as_the_looks_do(tmp_path, project):
    """A photoreal render that sets neither weathering nor a look weathers at the looks' 0.3,
    within the guardrail; one that sets its own keeps it, and a plain render stays at 0."""
    from tetragon.looks import GUARDRAILS
    from tetragon.rendering import PHOTOREAL_WEATHERING, render

    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", dict(project_id=project.id, project_revision=0, meshes=[])
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    seen = []

    def blender(args, **kwargs):
        seen.append(json.loads((Path(kwargs["cwd"]) / "request.json").read_text()))
        return subprocess.CompletedProcess(args, 1)

    for options in (
        {"photoreal": True},
        {"photoreal": True, "weathering": 0.1},
        {"photoreal": True, "weathering": 0},
        {},
        {"look": "nordic-overcast"},  # no sun to solve for the site
    ):
        with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
            with patch("tetragon.rendering.subprocess.run", side_effect=blender):
                with pytest.raises(RuntimeError, match="no render published"):
                    render(ws, project.id, source.name, options)
    assert PHOTOREAL_WEATHERING == 0.3 <= GUARDRAILS["weathering"][1]
    assert [request["weathering"] for request in seen] == [0.3, 0.1, 0, 0, 0.3]
    for look in ("summer-day", "summer-golden", "nordic-overcast", "aerial-oblique"):
        assert load_look(look).options["weathering"] == PHOTOREAL_WEATHERING


def test_overcast_and_physical_skies_in_blender(tmp_path):
    """Runs the worker's main() with the overcast sky (no sun lamp, the CIE gradient: brighter
    at the zenith than the horizon) and a physical sky with dust, air and ozone set; the
    default keeps Blender's. Skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    wall = dict(
        element_id="wall",
        role="brick",
        vertices=[(x, y, z) for z in (0, 3) for y in (0, 0.3) for x in (0, 4)],
        triangles=[(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)],
    )
    mesh = dict(project_id="probe", project_revision=1, balconies=[], meshes=[wall])
    common = dict(width=320, height=240, samples=8, device="cpu", keep_scene=False, gates="off")
    cases = {
        "overcast": RenderOptions(**common, sky="overcast"),
        "physical": RenderOptions(**common, sky="physical", sky_dust=3, sky_air=1.5, sky_ozone=2),
        "plain": RenderOptions(**common),
    }
    for name, options in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {WORKER!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
out = {{}}
for case in ("overcast", "physical", "plain"):
    w.main(root / case)
    world = bpy.context.scene.world
    sky = next((n for n in world.node_tree.nodes if n.type == "TEX_SKY"), None)
    out[case] = dict(
        kind=world.get("TetragonSky"),
        lamps=len([o for o in bpy.data.objects if o.type == "LIGHT"]),
        sky=[sky.aerosol_density, sky.air_density, sky.ozone_density] if sky else None,
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images, bpy.data.meshes, bpy.data.node_groups):
        for item in list(collection):
            collection.remove(item)
# The overcast world's radiance at the zenith, the horizon and below it, rendered.
scene = bpy.context.scene
scene.world = bpy.data.worlds.new("o")
scene.world.use_nodes = True
w.overcast_sky(scene.world.node_tree.nodes, scene.world.node_tree.links, 1.0)
camera = bpy.data.objects.new("c", bpy.data.cameras.new("c"))
scene.collection.objects.link(camera)
scene.camera = camera
camera.data.type = "PANO"
camera.data.panorama_type = "EQUIRECTANGULAR"
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 4
scene.render.resolution_x, scene.render.resolution_y = 64, 32
scene.render.image_settings.file_format = "OPEN_EXR"
scene.render.filepath = str(root / "sky.exr")
camera.rotation_euler = (1.5707963, 0, 0)
bpy.ops.render.render(write_still=True)
import OpenImageIO as oiio
px = oiio.ImageBuf(str(root / "sky.exr")).get_pixels(oiio.FLOAT)
out["rows"] = [float(px[r, :, 1].mean()) for r in (0, 15, 31)]
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(next(x for x in run.stdout.splitlines() if x.startswith("RESULT"))[6:])
    assert out["overcast"]["kind"] == "CIE standard overcast" and out["overcast"]["lamps"] == 0
    assert out["overcast"]["sky"] is None
    assert out["physical"]["sky"] == pytest.approx([3, 1.5, 2])
    assert out["plain"]["sky"] is not None and out["plain"]["sky"] != out["physical"]["sky"]
    zenith, horizon, ground = out["rows"]
    # Equirectangular rows: the top is the zenith. Lz (1 + 2 sin g) / 3: the zenith about three
    # times the horizon (the row nearest it), the ground a tenth of the zenith.
    assert zenith == pytest.approx(0.96, abs=0.06)
    assert horizon == pytest.approx(zenith / 3, rel=0.25)
    assert ground == pytest.approx(0.1 * 0.96, rel=0.25)


def test_site_reference_preserves_fields_set_for_look_resolution(tmp_path):
    """site_reference=True must not mark default fields as user-set, or look defaults vanish."""
    from tetragon.rendering import with_site_reference

    workspace = Workspace(tmp_path)
    site_dir = workspace.project_dir("look-site") / "site-reference"
    site_dir.mkdir(parents=True)
    ortho = site_dir / "ortho.png"
    ortho.write_bytes(b"png")
    (site_dir / "site_reference.json").write_text(
        json.dumps(
            {
                "ortho_ground": {"image": str(ortho), "extent_m": [-100.0, 100.0, -100.0, 100.0]},
            }
        )
    )
    options = RenderOptions(look="summer-golden", site_reference=True)
    enriched = with_site_reference(options, workspace, "look-site")
    assert enriched.ortho_ground_image == str(ortho)
    assert "photoreal" not in enriched.model_fields_set
    easting, northing = to_utm32(*COPENHAGEN)
    site = {"origin_easting_m": easting, "origin_northing_m": northing, "north_angle_deg": 0}
    resolved, record = resolve(enriched, site, year=2026)
    assert resolved.photoreal is True
    assert resolved.exposure == "auto"
    assert resolved.glass_preset == "double_low_e"
    assert record["resolved_from"]["photoreal"].startswith("look:summer-golden@")


def test_a_looks_override_may_ask_for_auto_contrast_on_the_looks_metering():
    """agx_look "auto" is chosen on exposure "auto"'s probe. A look that meters its exposure
    supplies that, so a caller overriding only the look's contrast isn't refused before the
    look is resolved; the resolved options are checked with the look's values."""
    options = RenderOptions(look="summer-golden@1", agx_look="auto")
    resolved, _ = resolve(options, SITE, year=2026)
    assert resolved.agx_look == "auto" and resolved.exposure == "auto"
    with pytest.raises(ValidationError, match="chosen on exposure 'auto'"):
        RenderOptions(look="summer-golden@1", agx_look="auto", exposure=0.0)
    with pytest.raises(ValidationError, match="chosen on exposure 'auto'"):
        RenderOptions(agx_look="auto")


def test_a_looks_override_may_set_its_meters_target():
    """exposure_target needs exposure "auto". A look that meters its exposure supplies that,
    so a caller setting only the target isn't refused before the look is resolved (blue
    hour's horizon clipped at the default target); the resolved options are checked with the
    look's values, and without a look the target still needs exposure "auto"."""
    resolved, _ = resolve(RenderOptions(look="blue-hour@1", exposure_target=0.25), SITE,
                          year=2026)  # fmt: skip
    assert resolved.exposure_target == 0.25 and resolved.exposure == "auto"
    with pytest.raises(ValidationError, match="exposure_target needs exposure 'auto'"):
        RenderOptions(look="blue-hour@1", exposure_target=0.25, exposure=0.0)
    with pytest.raises(ValidationError, match="exposure_target needs exposure 'auto'"):
        RenderOptions(exposure_target=0.25)


def test_a_facade_the_looks_sun_cant_reach_is_said_to_stand_in_shade():
    """A north-east facade (bearing 39°) at a Copenhagen golden hour: no evening sun 2–6° up
    rakes it, the solver gives the facade up and its sun stands behind it (91° off), so the
    frame meters a shaded facade up, bright and pale. The look says so, and names the looks
    whose light reaches it: the overcast one (no sun) and the morning one. A west facade
    is raked as the look asks and gets no warning."""
    from tetragon.looks import lighting_looks, load_look

    _, record = resolve(RenderOptions(look="summer-golden"), SITE, year=2026,
                        facade_bearing_deg=38.6)  # fmt: skip
    assert record["sun"]["given_up"] == ["facade_incidence"]
    (warning,) = record["warnings"]
    assert warning.startswith("No summer-golden sun rakes the facade facing 39°: its sun "
                              "stands 9")  # fmt: skip
    assert "behind it: the facade stands in shade" in warning
    assert warning.endswith("Looks whose light reaches it: nordic-overcast (no sun), "
                            "summer-morning.")  # fmt: skip
    _, lit = resolve(RenderOptions(look="summer-golden"), SITE, year=2026,
                     facade_bearing_deg=270.0)  # fmt: skip
    assert lit["sun"]["given_up"] == [] and lit["warnings"] == []
    # A south-west facade is lit by the afternoon look as well as the golden one.
    assert "summer-day" in lighting_looks(load_look("summer-golden"), 225.0, *COPENHAGEN, 2026)


def test_the_morning_look_lights_the_fronts_no_evening_sun_reaches():
    """summer-morning's sun, 12–30° up on a June morning, rakes a north-east front (39°) in
    Copenhagen 30–65° off it, as the afternoon and evening looks' suns can't."""
    _, record = resolve(RenderOptions(look="summer-morning"), SITE, year=2026,
                        facade_bearing_deg=38.6)  # fmt: skip
    sun = record["sun"]
    assert sun["given_up"] == [] and sun["month"] == 6 and sun["time"] < "2026-06-21T12"
    assert 12 <= sun["elevation_deg"] <= 30 and 30 <= abs(sun["azimuth_deg"] - 38.6) <= 65


def test_guardrails_refuse_a_render_past_them_unless_an_override_says_why(tmp_path, project):
    """guardrails "refuse": a render set past the photographic ranges is refused before
    Blender runs, with or without a look, unless override_reason says why (kept in the
    report). The default, "warn", renders and warns as before."""
    project = project.model_copy(
        update={
            "site": project.site.model_copy(
                update={"origin_easting_m": EASTING, "origin_northing_m": NORTHING}
            )
        }
    )
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", dict(project_id=project.id, project_revision=0, meshes=[])
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    runs = []

    def blender(args, **kwargs):
        stage = Path(kwargs["cwd"])
        runs.append(json.loads((stage / "request.json").read_text()))
        Image.new("RGB", (320, 240), (120, 130, 140)).save(stage / "render.png")
        (stage / "result.json").write_text(json.dumps({"timings_s": {}}))
        return subprocess.CompletedProcess(args, 0)

    base = {"width": 320, "height": 240, "keep_scene": False, "gates": "off"}
    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with patch("tetragon.rendering.subprocess.run", side_effect=blender):
            from tetragon.rendering import render

            def go(**options):
                return render(ws, project.id, source.name, {**base, **options})

            with pytest.raises(ValueError, match=r"sun_strength 2\.0 is past .*override_reason"):
                go(look="blue-hour", sun_strength=2.0, guardrails="refuse")
            with pytest.raises(ValueError, match=r"aperture_fstop 2\.8"):  # no look
                go(aperture_fstop=2.8, guardrails="refuse")
            assert runs == []  # refused before Blender
            within = go(look="blue-hour", sun_strength=1.2, guardrails="refuse")
            overridden = go(look="blue-hour", sun_strength=2.0, guardrails="refuse",
                            override_reason="Matching a hazy photo's blown sky")  # fmt: skip
            warned = go(look="blue-hour", sun_strength=2.0)
    assert len(runs) == 3 and runs[1]["sun_strength"] == 2.0
    assert not any("guardrail" in w for w in within["look"]["warnings"])
    assert overridden["options"]["override_reason"] == "Matching a hazy photo's blown sky"
    assert (
        "sun_strength 2.0 is past the look's guardrail (max 1.5)" in overridden["look"]["warnings"]
    )
    assert warned["options"]["guardrails"] == "warn"
    assert "sun_strength 2.0 is past the look's guardrail (max 1.5)" in warned["look"]["warnings"]
