"""Opt-in photoreal summer look: a geolocated sun, AgX looks, node weathering and the
plaster/paving asset roles (a render study, 2026-11-21)."""

import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.coordinates import model_to_map
from tetragon.models import Site
from tetragon.render_assets import AssetPack, import_pack, manifest_spec, stage_pack
from tetragon.rendering import RenderOptions, find_blender, solar_position, sun_direction
from tetragon.storage import Workspace

FIXTURES = Path(__file__).parent / "fixtures"
COPENHAGEN = dict(latitude_deg=55.69, longitude_deg=12.55)


def _blender_probe(blender, probe, timeout=600):
    """Run a probe script in Blender; it prints its findings as one RESULT{json} line."""
    import subprocess

    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    return json.loads(line[6:])


def test_summer_options_are_opt_in_and_validated():
    defaults = RenderOptions()
    assert defaults.sun is None and defaults.agx_look is None and defaults.weathering == 0
    options = RenderOptions(
        sun=dict(time="2026-06-24T15:00:00+02:00", **COPENHAGEN),
        agx_look="medium_high_contrast",
        weathering=0.5,
        material_colors={"paving": "#8a8a85"},
    )
    assert options.sun.time.utcoffset().total_seconds() == 7200
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    # The request and report are JSON: the sun's time dumps as ISO 8601 text.
    assert json.loads(json.dumps(options.model_dump(mode="json")))["sun"]["time"].startswith(
        "2026-06-24T15:00:00"
    )
    for invalid in (
        {"sun": dict(time="2026-06-24T15:00:00", **COPENHAGEN)},  # no UTC offset
        {"sun": dict(time="2026-06-24T15:00:00+02:00", latitude_deg=91, longitude_deg=0)},
        {"sun": dict(time="2026-06-24T15:00:00+02:00", latitude_deg=0, longitude_deg=181)},
        {"agx_look": "punchy", "tone_mapping": "neutral"},  # a look needs AgX
        {"agx_look": "sepia"},
        {"weathering": 1.5},
        {"weathering": -0.1},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


@pytest.mark.parametrize(
    "when, latitude, longitude, elevation, azimuth",
    [
        # Wolfram|Alpha horizon coordinates of the Sun (2026-11-21).
        ("2026-06-24T15:00:00+02:00", 55.69, 12.55, 52.118, 222.601),
        ("2026-06-24T17:00:00+02:00", 55.69, 12.55, 37.616, 256.132),
        ("2025-12-01T07:30:00+00:00", -33.92, 18.42, 47.683, 85.851),
    ],
)
def test_solar_position_matches_reference(when, latitude, longitude, elevation, azimuth):
    got_azimuth, got_elevation = solar_position(datetime.fromisoformat(when), latitude, longitude)
    assert got_elevation == pytest.approx(elevation, abs=0.1)
    assert got_azimuth == pytest.approx(azimuth, abs=0.1)


def test_sun_direction_turns_map_bearings_into_the_model():
    # North-up model: the noon sun due south lies along -Y.
    x, y, z = sun_direction(180, 30, 0)
    assert (x, y, z) == pytest.approx((0, -math.cos(math.radians(30)), 0.5), abs=1e-9)
    # Any north angle: the model direction maps back to the same bearing on the map.
    site = Site(origin_easting_m=0, origin_northing_m=0, north_angle_deg=148.635)
    for azimuth in (0, 95, 222.6, 300):
        x, y, z = sun_direction(azimuth, 40, site.north_angle_deg)
        east, north, _ = model_to_map(site, (x * 1000, y * 1000, 0))
        bearing = math.degrees(math.atan2(east, north))
        assert (bearing - azimuth + 180) % 360 - 180 == pytest.approx(0, abs=1e-9)
        assert math.hypot(x, y) == pytest.approx(math.cos(math.radians(40)))
    # A courtyard at 15:00 CEST in late June: the +Y courtyard face takes the sun nearly square on,
    # the +X face only grazing light.
    azimuth, elevation = solar_position(
        datetime(2026, 6, 24, 13, tzinfo=UTC), COPENHAGEN["latitude_deg"], 12.55
    )
    x, y, _ = sun_direction(azimuth, elevation, 148.635)
    assert y > 0.55 and 0 < x < 0.2


def test_asset_pack_accepts_old_and_new_manifest_forms():
    old = json.loads((FIXTURES / "render-pack-v1.json").read_text())
    new = json.loads((FIXTURES / "render-pack-summer.json").read_text())
    for manifest in (old, new):
        assert manifest["schema_version"] == 1
        manifest_spec(manifest)
    assert set(old["materials"]) == {"brick", "tile", "deck"}
    assert {"plaster", "paving"} <= set(new["materials"])
    with pytest.raises(ValidationError):
        AssetPack.model_validate(
            {
                **{k: new[k] for k in AssetPack.model_fields if k in new},
                "materials": {"stucco": {"albedo": "a"}},
            }
        )


def test_plaster_and_paving_roles_import_and_stage(tmp_path):
    ws = Workspace(tmp_path)
    png = b"\x89PNG\r\n\x1a\n" + bytes(32)
    for name in ("plaster.png", "paving.png", "joints.png"):
        (tmp_path / name).write_bytes(png + name.encode())
    spec = dict(
        id="summer",
        materials=dict(
            plaster=dict(albedo=str(tmp_path / "plaster.png"), repeat_m=[1.5, 1.5]),
            paving=dict(
                albedo=str(tmp_path / "paving.png"),
                displacement=str(tmp_path / "joints.png"),
                repeat_m=[1.68, 1.12],
            ),
        ),
        attribution="Test fixture",
        license="CC0",
    )
    assert import_pack(ws, spec)["files"] == 3
    stage = tmp_path / "stage"
    stage.mkdir()
    manifest = stage_pack(ws, "summer", stage)
    assert set(manifest["materials"]) == {"plaster", "paving"}
    assert len(list((stage / "assets").iterdir())) == 3


def test_summer_look_is_wired_only_when_asked_in_blender(tmp_path):
    """Runs the worker's main() on a tiny courtyard scene, plain and in the summer look, and
    checks the sun on its own: skipped without Blender. The defaults must build the earlier
    scene: no sun lamp, no look and no weathering nodes."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[
            dict(
                element_id="wall",
                role="brick",
                display_color="#8c8270",
                **boxed(0, 0, 0, 4, 0.3, 3),
            ),
            dict(element_id="pane", role="glass", **boxed(1, -0.02, 1, 2, -0.01, 2)),
            dict(element_id="pane2", role="glass", **boxed(2.5, -0.02, 1, 3.5, -0.01, 2)),
            dict(element_id="rail", role="metal", **boxed(0.5, -1, 1, 3.5, -0.95, 1.05)),
            dict(element_id="gutter", role="zinc", **boxed(0, -0.2, 3, 4, 0, 3.1)),
            dict(element_id="roof", role="tile", **boxed(0, 0, 3.1, 4, 0.3, 3.2)),
        ],
    )
    sun = dict(azimuth_deg=222.6, elevation_deg=52.1, direction=list(sun_direction(222.6, 52.1, 0)))
    common = dict(
        width=320, height=240, samples=8, device="cpu", context="courtyard", surface_detail=True
    )
    summer = RenderOptions(
        **common,
        tone_mapping="agx",
        agx_look="medium_high_contrast",
        weathering=0.5,
        sun=dict(time="2026-06-24T15:00:00+02:00", **COPENHAGEN),
    )
    extra = dict(sun_position=sun, north_angle_deg=0.0)
    hdri = dict(environment="sky.hdr", materials={}, attribution="Test sky", license="CC0")
    cases = {
        "plain": (RenderOptions(**common), {}, None),
        "summer": (summer, extra, hdri),  # an HDRI: its sun clamped out, a lamp instead
        "sky": (summer, extra, None),  # the sky texture's own sun moves
    }
    for name, (options, more, assets) in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": assets, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps({**request, **more}))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, math
from pathlib import Path
import bpy
from mathutils import Vector
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})

# An equirectangular sky of radiance 1 with a 1-degree sun disc of radiance 20000 at azimuth
# 30 deg (anticlockwise from +X), elevation 40: the clamp keeps the sky and takes out the disc.
width, height = 720, 360
image = bpy.data.images.new("sky", width, height, float_buffer=True)
pixels, disc = [], 0.0
for row in range(height):
    lat = (row + 0.5) / height * math.pi - math.pi / 2
    for col in range(width):
        lon = (0.5 - (col + 0.5) / width) * 2 * math.pi
        c = math.sin(lat) * math.sin(math.radians(40)) + math.cos(lat) * math.cos(
            math.radians(40)) * math.cos(lon - math.radians(30))
        inside = c > math.cos(math.radians(0.5))
        disc += inside * (20000.0 - 1.0) * (2 * math.pi / width) * (math.pi / height) * math.cos(lat)
        v = 20000.0 if inside else 1.0
        pixels += [v, v, v, 1.0]
image.pixels.foreach_set(pixels)
found = w.hdri_sun(image)
out = dict(disc=disc, hdri=dict(direction=list(found["direction"]), threshold=found["threshold"],
                                irradiance=list(found["irradiance"])))
# image.save() does not keep float values in a .hdr (Blender 5.2); save_render does.
bpy.context.scene.render.image_settings.file_format = "HDR"
image.save_render(str(root / "summer" / "assets" / "sky.hdr"), scene=bpy.context.scene)
bpy.data.images.remove(image)

def names(name):
    mat = bpy.data.objects[name].active_material
    return sorted(n.name for n in mat.node_tree.nodes)

for case in ("plain", "summer", "sky"):
    w.main(root / case)
    suns = [o for o in bpy.data.objects if o.type == "LIGHT" and o.data.type == "SUN"]
    scene = bpy.context.scene
    world = scene.world.node_tree.nodes
    mapping = next((n for n in world if n.type == "MAPPING"), None)
    sky = next((n for n in world if n.type == "TEX_SKY"), None)
    out[case] = dict(
        suns=[dict(toward=list(o.matrix_world.to_3x3() @ Vector((0, 0, 1))),
                   irradiance=[o.data.energy * c for c in o.data.color]) for o in suns],
        sky_turn=mapping.inputs["Rotation"].default_value[2] if mapping else None,
        sky_sun=[sky.sun_elevation, sky.sun_rotation] if sky else None,
        look=scene.view_settings.look,
        transform=scene.view_settings.view_transform,
        wall=names("wall / brick"),
        pane=names("pane / glass"),
        rail=names("rail / metal"),
        gutter=names("gutter / zinc"),
        roof=names("roof / tile"),
        ground=names("Illustrative urban ground"),
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    plain, summer, sky = out["plain"], out["summer"], out["sky"]
    # Defaults: the earlier scene.
    assert plain["suns"] == [] and plain["look"] == "None"
    assert plain["sky_sun"] == pytest.approx([math.radians(32), math.radians(225)])
    for part in ("wall", "pane", "rail", "gutter", "roof", "ground"):
        assert not any(n.startswith("Tetragon weathering") for n in plain[part]), part
    # The HDRI sun: found where it is, clamped above the sky and its energy kept.
    a, e = math.radians(30), math.radians(40)
    toward = [math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)]
    assert out["hdri"]["direction"] == pytest.approx(toward, abs=0.01)
    assert 1.0 <= out["hdri"]["threshold"] < 20000
    assert out["hdri"]["irradiance"] == pytest.approx([out["disc"]] * 3, rel=0.01)
    # With the HDRI: one sun lamp from the asked direction carrying the disc's energy, and the
    # sky turned so its own (clamped) sun lies the same way.
    assert len(summer["suns"]) == 1
    assert summer["suns"][0]["toward"] == pytest.approx(sun["direction"], abs=1e-4)
    assert summer["suns"][0]["irradiance"] == pytest.approx([out["disc"]] * 3, rel=0.02)
    turned = a - summer["sky_turn"]
    asked = math.atan2(sun["direction"][1], sun["direction"][0])
    assert math.cos(turned - asked) == pytest.approx(1, abs=1e-4)
    # Without one: no lamp; the sky texture's sun (a bearing clockwise from +Y) moves there.
    assert sky["suns"] == []
    bearing = math.atan2(sun["direction"][0], sun["direction"][1])
    assert sky["sky_sun"] == pytest.approx([math.radians(52.1), bearing], abs=1e-4)
    # An AgX look; weathering on the old fabric and the paving, varied rooms behind the glass;
    # the new galvanised balcony steel stays clean.
    for case in (summer, sky):
        assert case["transform"] == "AgX" and "medium high contrast" in case["look"].lower()
        for part in ("wall", "gutter", "roof", "ground", "pane"):
            assert any(n.startswith("Tetragon weathering") for n in case[part]), part
        assert not any(n.startswith("Tetragon weathering") for n in case["rail"])


def test_an_hdri_with_its_sun_hidden_gets_a_clear_sky_sun_in_blender(tmp_path):
    """An HDRI whose sun is hidden (low in haze or behind cloud) has no disc for hdri_sun to
    move into a lamp. The lamp then carries a clear sky's sun at the asked elevation, scaled to
    the HDRI's own sky light and warmer the lower it stands; it used to carry almost nothing,
    leaving the model in shade under a sunny sky. Skipped without Blender."""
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
    sun = dict(azimuth_deg=222.6, elevation_deg=52.1, direction=list(sun_direction(222.6, 52.1, 0)))
    options = RenderOptions(
        width=320,
        height=240,
        samples=8,
        device="cpu",
        context="courtyard",
        tone_mapping="agx",
        sun=dict(time="2026-06-24T15:00:00+02:00", **COPENHAGEN),
    )
    hdri = dict(environment="sky.hdr", materials={}, attribution="Test sky", license="CC0")
    directory = tmp_path / "hidden"
    (directory / "assets").mkdir(parents=True)
    (directory / "mesh.json").write_text(json.dumps(mesh))
    request = {**options.model_dump(mode="json"), "assets": hdri, "balcony_layout": []}
    request.update(sun_position=sun, north_angle_deg=0.0)
    (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
# A sky of radiance 1 everywhere and no sun in it: nothing for the clamp to take out.
image = bpy.data.images.new("sky", 360, 180, float_buffer=True)
image.pixels.foreach_set([1.0] * (360 * 180 * 4))
found = w.hdri_sun(image)
bpy.context.scene.render.image_settings.file_format = "HDR"
image.save_render(str(root / "hidden" / "assets" / "sky.hdr"), scene=bpy.context.scene)
bpy.data.images.remove(image)
w.main(root / "hidden")
suns = [o for o in bpy.data.objects if o.type == "LIGHT" and o.data.type == "SUN"]
print("RESULT" + json.dumps(dict(
    found=found["irradiance"], sky=found["sky_horizontal"],
    lamp=[[o.data.energy * c for c in o.data.color] for o in suns],
    model=w.clear_sky_sun(52.1, found["sky_horizontal"]),
    low=w.clear_sky_sun(8.0, found["sky_horizontal"]),
    source=json.loads((root / "hidden" / "result.json").read_text()).get("sun_source"),
)))
"""
    )
    out = _blender_probe(blender, probe)
    # Nothing to clamp: hdri_sun finds no sun, and the uniform sky lights level ground with pi.
    assert max(out["found"]) < 1e-3
    assert out["sky"] == pytest.approx([math.pi] * 3, rel=0.01)
    # The lamp carries the clear sky's sun instead, several times the sky's own light.
    assert out["source"] == "clear-sky model"
    assert out["lamp"] == [pytest.approx(out["model"], rel=1e-3)]
    assert 3 * math.pi < out["model"][1] < 12 * math.pi
    # Low in the sky it reddens: less blue against red than at 52 degrees.
    assert out["low"][2] / out["low"][0] < out["model"][2] / out["model"][0] < 1


def test_photoreal_trees_have_real_leaves_in_real_numbers_in_blender(tmp_path):
    """A photoreal tree's leaves are a linden's size (about 6-12 cm across, not the 20 cm cards
    they were), in their tens of thousands, so its crown reads as foliage; and the trees that
    share a prototype (all but the first eight) come out the same from run to run, where the
    prototype's seed took Python's hash() of the species, which changes with each process.
    The leaves sit on sprays instanced over the foliage object's points (its modifier is off in
    the viewport, as renders do not need it on): the probe turns it on and counts the leaves
    (the `leaf` attribute's distinct values) on every instanced spray, and measures the first
    leaf. Runs build_trees twice, in two Blender processes: skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    layout = [
        dict(position_m=[i * 9.0, 0.0], height_m=11.0, crown_radius_m=4.0, species="linden", seed=i)
        for i in range(10)
    ]
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import hashlib, importlib.util, json
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
collection = bpy.data.collections.new("trees")
bpy.context.scene.collection.children.link(collection)
w.build_trees({json.dumps(layout)}, 0.0, collection, 7, photoreal=True)
foliage = {{o.name: o for o in collection.objects if "foliage" in o.name}}
hero, shared = foliage["Illustrative tree foliage 0"], foliage["Illustrative tree foliage 9"]
hero.modifiers[0].show_viewport = True
depsgraph = bpy.context.evaluated_depsgraph_get()
leaves, size, known = 0, None, {{}}
for instance in depsgraph.object_instances:
    if not instance.is_instance or getattr(instance.parent, "name", None) != hero.name:
        continue
    spray = instance.object.data
    if spray.name not in known:
        ids = [0] * len(spray.polygons)
        spray.attributes["leaf"].data.foreach_get("value", ids)
        known[spray.name] = ids
    ids = known[spray.name]
    leaves += len({{i for i in ids if i >= 0}})
    if size is None:  # One leaf: its card's extent, as the spray is placed.
        first = {{v for p, i in zip(spray.polygons, ids) if i == 0 for v in p.vertices}}
        points = [instance.matrix_world @ spray.vertices[v].co for v in first]
        size = max((a - b).length for a in points for b in points)
digest = hashlib.sha256(b"".join(v.co.to_tuple(4).__repr__().encode() for v in shared.data.vertices)).hexdigest()
print("RESULT" + json.dumps(dict(leaves=leaves, size=size, digest=digest)))
"""
    )
    first, second = _blender_probe(blender, probe), _blender_probe(blender, probe)
    assert 20_000 <= first["leaves"] <= 200_000, first["leaves"]
    assert 0.04 <= first["size"] <= 0.13, first["size"]
    assert first["digest"] == second["digest"]


def test_blue_hour_lights_the_rooms_and_floodlights_the_facade_in_blender(tmp_path):
    """At dusk (a sun below the horizon) the sky is the physical twilight sky, not the pack's
    daylight HDRI, with no sun lamp and no daylight haze; lights_on lights rooms behind the
    windows and floodlights stand on the ground in front of the facade, aimed up it, with a
    washer across the street lighting the wall above them, unless something stands within
    5 m of the wall. By day and with lights_on 0 nothing changes. Runs the worker on a small
    closed house with one window: skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    # A 6 x 6 m house: the south wall (y 0..0.3) holed for a 1 x 1 m window at x 2.5..3.5,
    # z 1..2, its pane in the hole; a floor and a ceiling for the room behind it.
    meshes = [
        dict(element_id="s1", role="brick", **boxed(0, 0, 0, 2.5, 0.3, 3)),
        dict(element_id="s2", role="brick", **boxed(3.5, 0, 0, 6, 0.3, 3)),
        dict(element_id="s3", role="brick", **boxed(2.5, 0, 0, 3.5, 0.3, 1)),
        dict(element_id="s4", role="brick", **boxed(2.5, 0, 2, 3.5, 0.3, 3)),
        dict(element_id="n", role="brick", **boxed(0, 5.7, 0, 6, 6, 3)),
        dict(element_id="w", role="brick", **boxed(0, 0.3, 0, 0.3, 5.7, 3)),
        dict(element_id="e", role="brick", **boxed(5.7, 0.3, 0, 6, 5.7, 3)),
        dict(element_id="floor", role="concrete", **boxed(0.3, 0.3, 0, 5.7, 5.7, 0.2)),
        dict(element_id="ceiling", role="concrete", **boxed(0.3, 0.3, 2.8, 5.7, 5.7, 3.0)),
        dict(element_id="pane", role="glass", **boxed(2.5, 0.14, 1, 3.5, 0.16, 2)),
    ]
    # A wall 4 m across a narrow court from the house's south wall, 10 m tall.
    opposite = dict(element_id="opposite", role="brick", **boxed(0, -4.3, 0, 6, -4.0, 10))
    hdri = dict(environment="sky.hdr", materials={}, attribution="Test sky", license="CC0")
    common = dict(width=320, height=240, samples=8, device="cpu", context="courtyard",
                  photoreal=True, aerial_haze=0.05, terrain_elevation_m=0.0)  # fmt: skip
    cases = {
        "dusk": (-4.0, dict(lights_on=1.0, floodlights=True), meshes),
        "day": (40.0, dict(lights_on=0.0), meshes),
        "court": (-4.0, dict(lights_on=1.0, floodlights=True), [*meshes, opposite]),
    }
    for name, (elevation, more, parts) in cases.items():
        mesh = dict(project_id="probe", project_revision=1, balconies=[], meshes=parts)
        options = RenderOptions(
            **common, sun=dict(time="2026-06-24T15:00:00+02:00", **COPENHAGEN), **more
        )
        sun = dict(azimuth_deg=180.0, elevation_deg=elevation,
                   direction=list(sun_direction(180.0, elevation, 0)))  # fmt: skip
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": hdri, "balcony_layout": []}
        request.update(sun_position=sun, north_angle_deg=0.0)
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
image = bpy.data.images.new("sky", 360, 180, float_buffer=True)
image.pixels.foreach_set([1.0] * (360 * 180 * 4))
bpy.context.scene.render.image_settings.file_format = "HDR"
for case in ("dusk", "day", "court"):
    image.save_render(str(root / case / "assets" / "sky.hdr"), scene=bpy.context.scene)
bpy.data.images.remove(image)
out = {{}}
for case in ("dusk", "day", "court"):
    w.main(root / case)
    scene = bpy.context.scene
    world = [n.type for n in scene.world.node_tree.nodes]
    lights = [o for o in bpy.data.objects if o.type == "LIGHT"]
    spots = [o for o in lights if o.data.type == "SPOT"]
    out[case] = dict(
        sky="TEX_SKY" in world, hdri="TEX_ENVIRONMENT" in world,
        suns=sum(o.data.type == "SUN" for o in lights),
        mist=scene.view_layers[0].use_pass_mist,
        night=json.loads((root / case / "result.json").read_text())["night"],
        spots=[dict(name=o.name, at=list(o.location), camera=o.visible_camera,
                    aim=list(o.matrix_world.to_3x3() @ w.Vector((0, 0, -1))),
                    unlit=sorted(m.name for m, c in zip(o.light_linking.receiver_collection.objects,
                                 o.light_linking.receiver_collection.collection_objects)
                                 if c.light_linking.link_state == "EXCLUDE")
                    if o.light_linking.receiver_collection else []) for o in spots],
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    dusk, day, court = out["dusk"], out["day"], out["court"]
    # Dusk: the physical twilight sky, no sun lamp, no daylight haze.
    assert dusk["sky"] and not dusk["hdri"] and dusk["suns"] == 0 and not dusk["mist"]
    # The room behind the window lit, and a floodlight on the ground in front of the south
    # wall (outside it: y < 0), just above the street, aimed up.
    assert dusk["night"]["windows_found"] == 1 and dusk["night"]["lit_rooms"] == 1
    uplights = [s for s in dusk["spots"] if "floodlight" in s["name"]]
    washers = [s for s in dusk["spots"] if "washer" in s["name"]]
    assert len(dusk["spots"]) == 2 and dusk["night"]["floodlights"] == len(uplights) == 1
    (x, y, z), up = uplights[0]["at"], uplights[0]["aim"][2]
    assert 2.5 < x < 3.5 and -2.0 < y < 0 and 0.15 <= z <= 0.3 and up > 0.9
    # The washer across the street: 14 m out, 8 m up, aimed back at the wall and a little up,
    # unseen by the camera.
    assert dusk["night"]["washers"] == len(washers) == 1
    # The floodlights light the wall, not the glass or the room behind it.
    for spot in dusk["spots"]:
        assert "pane / glass" in spot["unlit"], spot
        assert "Illustrative 3D window interiors" in spot["unlit"], spot
    (x, y, z), aim = washers[0]["at"], washers[0]["aim"]
    assert 2.5 < x < 3.5 and -15.0 < y < -12.0 and 7.5 < z < 8.5
    assert aim[1] > 0.9 and 0.1 < aim[2] < 0.4 and not washers[0]["camera"]
    # Across a 4 m court there is no room for a washer: the floodlight stays, no washer.
    assert court["night"]["floodlights"] == 1 and court["night"]["washers"] == 0
    assert [s["name"] for s in court["spots"]] == [uplights[0]["name"]]
    # Day: the HDRI and its sun lamp, haze, nothing lit.
    assert day["hdri"] and not day["sky"] and day["suns"] == 1 and day["mist"]
    assert dusk["night"]["tower_lights"] == court["night"]["tower_lights"] == 0  # no tower
    assert day["night"] == dict(
        lit_rooms=0, floodlights=0, washers=0, tower_lights=0, windows_found=1
    )
    assert day["spots"] == []


def test_a_tower_is_floodlit_from_the_roof_at_blue_hour_in_blender(tmp_path):
    """A 30 x 30 m block of 12 m brick walls under a roof slab, a 6 x 6 m brick tower rising to
    50 m from its middle: two floodlights 5 m out from each face, on the roof, one aimed up the
    shaft and a narrower one at the spire 16 m above it. The same block without its tower
    gets none, and so does a block with a row of merlons 0.6 m thick rising as high as a
    tower. Skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

def box(name, x0, y0, z0, x1, y1, z1, collection):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    f = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(v, [], f)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)

out = {{}}
for case in ("tower", "plain", "merlons"):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    scene = bpy.context.scene
    cad = bpy.data.collections.new("cad " + case)
    context = bpy.data.collections.new("context " + case)
    scene.collection.children.link(cad)
    scene.collection.children.link(context)
    box("wall_s / brick", 0, 0, 0, 30, 0.5, 12, cad)
    box("wall_n / brick", 0, 29.5, 0, 30, 30, 12, cad)
    box("wall_w / brick", 0, 0, 0, 0.5, 30, 12, cad)
    box("wall_e / brick", 29.5, 0, 0, 30, 30, 12, cad)
    for i in range(12):  # partitions, so the eaves are the block's 12 m
        box(f"partition_{{i}} / plaster", 2 + i * 2.2, 2, 0, 2.2 + i * 2.2, 10, 12, cad)
    box("roof / slate", 0, 0, 12, 30, 30, 12.3, cad)
    if case == "tower":
        box("tower_s / brick", 12, 12, 0, 18, 12.5, 50, cad)
        box("tower_n / brick", 12, 17.5, 0, 18, 18, 50, cad)
        box("tower_w / brick", 12, 12, 0, 12.5, 18, 50, cad)
        box("tower_e / brick", 17.5, 12, 0, 18, 18, 50, cad)
    if case == "merlons":
        for i in range(3):  # few enough to leave the eaves at 12 m
            box(f"merlon_{{i}} / brick", 3 + i * 4, 0, 12, 4 + i * 4, 0.6, 30, cad)
    lights = w.tower_floodlights(cad, context, 0.0, seed=4)
    bpy.context.view_layer.update()
    out[case] = [dict(at=list(o.location), aim=list(o.matrix_world.to_3x3() @ w.Vector((0, 0, -1))),
                      camera=o.visible_camera, energy=o.data.energy, name=o.name) for o in lights]
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    assert out["plain"] == [] and out["merlons"] == []
    lights = out["tower"]
    shaft = [light for light in lights if "tower floodlight" in light["name"]]
    spire = [light for light in lights if "spire floodlight" in light["name"]]
    assert len(shaft) == len(spire) == 4 and len(lights) == 8
    for light in spire:
        (x, y, z), (ax, ay, az) = light["at"], light["aim"]
        # Aimed at the tower's axis 16 m over its 50 m top: steeper than the shaft's lights.
        reach = (66 - z) / az
        assert abs(x + ax * reach - 15) < 0.5 and abs(y + ay * reach - 15) < 0.5, light
        assert not light["camera"]
    sides = set()
    for light in shaft:
        (x, y, z), (ax, ay, az) = light["at"], light["aim"]
        # 5 m out from a face of the 12..18 tower: on one axis 7 or 23, on the other 15.
        off = (round(x), round(y))
        assert off in {(23, 15), (7, 15), (15, 23), (15, 7)}, off
        sides.add(off)
        # On the roof (its top at 12.3), aimed back at the tower and up it, unseen by the camera.
        assert 12.6 < z < 13.0, z
        assert (15 - x) * ax + (15 - y) * ay > 0 and az > 0.9 and not light["camera"]
        assert light["energy"] > 14000
    assert len(sides) == 4


def test_patinated_zinc_is_matte_and_opt_in_in_blender(tmp_path):
    """Old zinc under its carbonate patina is rough and mostly diffuse, so dormer cheeks in shade
    read grey instead of mirroring the sky, and it has standing seams every 0.5 m. The default keeps the earlier weathered zinc. Runs the
    worker's main() on two zinc boxes, one in a display colour, weathered: skipped without
    Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[
            dict(element_id="cheek", role="zinc", **boxed(0, 0, 0, 1, 0.05, 1)),
            dict(
                element_id="front",
                role="zinc",
                display_color="#868e93",
                **boxed(2, 0, 0, 3, 0.05, 1),
            ),
        ],
    )
    common = dict(
        width=320, height=240, samples=8, device="cpu", context="courtyard", weathering=0.5
    )
    cases = {
        "default": RenderOptions(**common),
        "patinated": RenderOptions(**common, zinc_finish="patinated"),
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
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
out = {{}}
for case in ("default", "patinated"):
    w.main(root / case)
    out[case] = {{}}
    for part in ("cheek", "front"):
        bsdf = bpy.data.objects[part + " / zinc"].active_material.node_tree.nodes["Principled BSDF"]
        rough = bsdf.inputs["Roughness"]
        feed = rough.links[0].from_node if rough.links else None
        mat = bpy.data.objects[part + " / zinc"].active_material
        waves = [n.inputs["Scale"].default_value for n in mat.node_tree.nodes if n.type == "TEX_WAVE"]
        out[case][part] = dict(
            metallic=bsdf.inputs["Metallic"].default_value,
            roughness=[feed.inputs["To Min"].default_value, feed.inputs["To Max"].default_value]
            if feed is not None and feed.type == "MAP_RANGE" else [rough.default_value] * 2,
            seams=mat.get("TetragonStandingSeams"), waves=waves,
        )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    for part in ("cheek", "front"):
        # The default: the earlier metallic zinc, its patina's roughness 0.3 .. 0.3 + 0.3 * 0.5.
        default = out["default"][part]
        assert default["metallic"] == pytest.approx(0.8)
        assert sorted(default["roughness"]) == pytest.approx([0.3, 0.45])
        # Patinated: mostly diffuse and rough, also where the patina is brightest.
        patinated = out["patinated"][part]
        assert patinated["metallic"] <= 0.3, part
        assert min(patinated["roughness"]) >= 0.6, (part, patinated)
        # Standing seams every 0.5 m: Blender's banded wave repeats every 2 pi / (20 x scale).
        assert patinated["seams"] == pytest.approx(0.5), (part, patinated)
        assert any(2 * math.pi / (20 * w) == pytest.approx(0.5) for w in patinated["waves"])


# ---- Context massing (GeoDanmark neighbours) --------------------------------------------------


def _outline(identifier, ring, roof):
    return dict(id=identifier, status=None, ring=ring, roof_z=[roof] * len(ring))


def test_context_massing_maps_outlines_into_the_model():
    from tetragon.context_massing import map_to_local, massing

    # North 90 deg (north lies along model +X): 10 m east of the origin is 10 m along model -Y.
    site = Site(origin_easting_m=723000, origin_northing_m=6178000, north_angle_deg=90)
    assert map_to_local(site, 723010, 6178000) == pytest.approx((0, -10))
    # Every ring corner maps back through coordinates.model_to_map to its map point.
    site = Site(
        origin_easting_m=723200.163,
        origin_northing_m=6178100.348,
        origin_elevation_m=14.75,
        north_angle_deg=148.635,
    )
    ring = [
        [723190.0, 6178060.0],
        [723200.0, 6178060.0],
        [723200.0, 6178050.0],
        [723190.0, 6178050.0],
    ]
    (building,) = massing(site, [_outline("100", ring, 30.75)], (0, 0, 40, 30), exclude_ids=())
    # (Rings are rounded to 0.1 mm.)
    mapped = sorted(
        tuple(round(v, 2) for v in model_to_map(site, (x * 1000, y * 1000, 0))[:2])
        for x, y in building["ring"]
    )
    assert mapped == sorted(tuple(p) for p in ring)
    assert building["eave_m"] == pytest.approx(16.0)  # roof edge 30.75 DVR90, origin at 14.75
    assert building["ridge_m"] > building["eave_m"]
    RenderOptions(context_buildings=[building])  # a valid render option as it stands


def test_context_massing_excludes_the_case_and_far_buildings_and_meets_party_walls():
    from tetragon.context_massing import massing

    site = Site(origin_easting_m=0 + 700000, origin_northing_m=6100000, north_angle_deg=0)

    def square(x0, y0, x1, y1):
        return [[700000 + x, 6100000 + y] for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]

    outlines = [
        _outline("own", square(0, 0, 20, 12), 30),  # the case's own building
        _outline("next", square(20.15, 0, 32, 12), 33),  # a neighbour, 15 cm off the party wall
        _outline("far", square(300, 0, 310, 10), 30),  # beyond the radius
        _outline("bay", square(5, -1, 8, 0.2), 29),  # a bay on the case's own front: its part
        _outline("shed", square(5, 20, 9, 23), 2),  # a 2 m courtyard shed
    ]
    # The case's party wall: centre line x = 19.8 m, 400 mm thick: outer face at x = 20.0.
    walls = [((19.8, 0.0), (19.8, 12.0), 0.4)]
    result = massing(site, outlines, (0, 0, 20, 12), exclude_ids=("own",), walls=walls)
    assert [b["id"] for b in result] == ["next"]
    (building,) = result
    xs = sorted({round(x, 6) for x, _ in building["ring"]})
    assert xs == [20.0, 32.0]  # snapped flush onto the party wall's outer face, no gap
    # The edge on the party wall is a vertical gable (not inset); the others carry the roof.
    on_wall = [
        i
        for i in range(4)
        if building["ring"][i][0] == building["ring"][(i + 1) % 4][0] == pytest.approx(20.0)
    ]
    assert len(on_wall) == 1 and building["party"][on_wall[0]] is True
    i = on_wall[0]
    assert building["roof"] == building["ring"]  # a plain box: the roof stands on its outline
    assert building["cap"][i][0] == pytest.approx(20.0)
    assert building["cap"][(i + 1) % 4][0] == pytest.approx(20.0)
    assert sum(building["party"]) == 1
    assert all(20.0 <= x <= 32.0 and 0.0 <= y <= 12.0 for x, y in building["cap"])
    with pytest.raises(ValidationError):
        RenderOptions(context_buildings=[{**building, "cap": building["cap"][:2]}])
    assert RenderOptions().context_buildings is None and RenderOptions().context_windows is False


def test_context_massing_is_built_and_keeps_the_balconies_in_view_in_blender(tmp_path):
    """The worker builds each neighbour's walls and roof, and cuts away the massing that holds
    the camera or stands in front of a balcony; none without the option."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    def building(identifier, x0, y0, x1, y1, eave, ridge, party=(False,) * 4):
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        inset = 0.4 if ridge > eave else 0
        cap = [(x0 + inset, y0 + inset), (x1 - inset, y0 + inset), (x1 - inset, y1 - inset)]
        cap.append((x0 + inset, y1 - inset))
        return dict(
            id=identifier,
            ring=ring,
            party=list(party),
            eave_m=eave,
            roof=ring,
            cap=cap,
            ridge_m=ridge,
        )

    balcony = dict(id="bal", rotation_deg=180, origin_m=[2, 0], width_m=2, projection_m=1)
    balcony.update(deck_elevation_m=1, railing_height_m=1)
    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[balcony],
        meshes=[
            dict(element_id="wall", role="brick", **boxed(0, 0, 0, 4, 0.3, 3)),
            dict(element_id="bal", role="metal", **boxed(1.5, -1, 1, 2.5, 0, 1.1)),
        ],
    )
    neighbours = [
        building("holder", -40, -80, 44, -2, 6, 8),  # the camera (y -2.6) stands in it
        building("screen", 1, -1.8, 3, -1.4, 3, 3),  # between the camera and the balcony
        building("low", 1, -2.3, 3, -2.1, 0.5, 0.5),  # in between, but the camera sees over it
        building("post", 2.38, -1.3, 2.45, -1.2, 3, 3),  # hides only a corner of the balcony
        building("side", 10, -3, 14, 0, 5, 6),  # off to the side
        building("joined", 4, 0, 8, 0.3, 4, 4, (False, False, False, True)),  # on the gable
    ]
    common = dict(
        width=320,
        height=240,
        samples=8,
        device="cpu",
        context="courtyard",
        view="garden",
        frame_element_ids=["bal"],
        camera_azimuth_deg=0,
        camera_height_m=1.6,
    )
    cases = {
        "plain": RenderOptions(**common),
        "context": RenderOptions(**common, context_buildings=neighbours, context_windows=True),
    }
    for name, options in cases.items():
        directory = tmp_path / name
        directory.mkdir()
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
out = {{}}
for case in ("plain", "context"):
    directory = Path({str(tmp_path)!r}) / case
    w.main(directory)
    massing = {{o["GeoDanmarkId"]: o for o in bpy.data.objects if o.name.startswith("Context massing")}}
    out[case] = dict(
        result=json.loads((directory / "result.json").read_text()),
        massing={{k: dict(rendered=not o.hide_render,
                          materials=[s.material.name for s in o.material_slots],
                          top=max(v.co.z for v in o.data.vertices),
                          faces=len(o.data.polygons)) for k, o in massing.items()}},
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    plain, context = out["plain"], out["context"]
    assert plain["massing"] == {} and "context_buildings" not in plain["result"]
    assert set(context["massing"]) == {"holder", "screen", "low", "post", "side", "joined"}
    assert context["result"]["context_buildings"] == 6
    assert context["result"]["context_cut_away"] == ["holder", "screen"]
    assert context["massing"]["low"]["rendered"] and context["massing"]["post"]["rendered"]
    # Each framed balcony's share of sight lines from the camera that reach it: the post, kept,
    # hides two of its nine sample points.
    assert context["result"]["balcony_visibility"] == {"bal": pytest.approx(7 / 9, abs=0.002)}
    assert not context["massing"]["holder"]["rendered"]
    assert not context["massing"]["screen"]["rendered"]
    assert context["massing"]["side"]["rendered"] and context["massing"]["joined"]["rendered"]
    assert context["massing"]["side"]["top"] == pytest.approx(6)  # roof up to the ridge
    assert context["massing"]["joined"]["top"] == pytest.approx(4)  # a flat roof at the eave
    # Four walls, the eave and, with a roof, four slopes and its top; three finishes (windows).
    assert context["massing"]["side"]["faces"] == 4 + 1 + 4 + 1
    assert context["massing"]["joined"]["faces"] == 4 + 1
    assert any("windows" in name for name in context["massing"]["side"]["materials"])


def test_roof_albedo_is_opt_in_and_validated():
    assert RenderOptions().context_roof_albedo == 1
    assert RenderOptions(context_roof_albedo=0.55).context_roof_albedo == 0.55
    for invalid in (0.1, 0, 1.2):
        with pytest.raises(ValidationError):
            RenderOptions(context_roof_albedo=invalid)


def test_a_neighbours_orthophoto_roof_takes_the_albedo_share_in_blender(tmp_path):
    """A roof coloured from the orthophoto (photographed in sun) reflects context_roof_albedo
    of that colour in linear light; by default it takes the colour as it is."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    ring = [(-20.0, 30.0), (-8.0, 30.0), (-8.0, 40.0), (-20.0, 40.0)]
    roofed = dict(id="tile", ring=ring, party=[False] * 4, eave_m=10.0, roof=ring,
                  cap=[(-16.0, 34.0), (-12.0, 34.0), (-12.0, 36.0), (-16.0, 36.0)], ridge_m=14.0,
                  roof_color="#b24a34")  # fmt: skip
    vertices = [(x, y, z) for z in (0, 3) for y in (0, 0.3) for x in (-3, 3)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    mesh = dict(project_id="probe", project_revision=1,
                meshes=[dict(element_id="wall", role="brick", vertices=vertices, triangles=faces)])  # fmt: skip
    for case, albedo in (("plain", 1.0), ("half", 0.5)):
        directory = tmp_path / case
        directory.mkdir()
        options = RenderOptions(
            width=320, height=240, samples=8, device="cpu", context="street", view="street",
            camera_location_m=[0, -30, 1.5], camera_target_m=[0, 0, 1.5],
            context_buildings=[roofed], context_roof_albedo=albedo,
        )  # fmt: skip
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
out = {{}}
for case in ("plain", "half"):
    w.main(Path({str(tmp_path)!r}) / case)
    obj = next(o for o in bpy.data.objects if o.name.startswith("Context massing"))
    roof = obj.material_slots[2].material
    tints = [list(n.inputs[0].default_value) for n in roof.node_tree.nodes
             if n.type == "VECT_MATH" and n.operation == "SCALE" and not n.inputs[0].is_linked]
    out[case] = dict(name=roof.name, tint=tints[0], linear=list(w.hex_linear("#b24a34")))
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    linear = out["plain"]["linear"]
    assert out["plain"]["tint"] == pytest.approx(linear, abs=1e-5)
    assert out["half"]["tint"] == pytest.approx([v * 0.5 for v in linear], abs=1e-5)
    assert out["half"]["name"].endswith("#b24a34 x0.5")


# ---- Round 2 (a later study): brighter sun, warmer brick, even textures, stik, sightlines ----


def test_massing_in_front_of_what_the_building_hides_stays_in_blender(tmp_path):
    """A neighbour between the camera and a balcony the building itself hides (one on the
    courtyard, seen from the street) hides nothing, so it stays: before, it was cut away and
    left the party wall it stood against bare."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    def block(identifier, x0, y0, x1, y1, height):
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return dict(id=identifier, ring=ring, party=[False] * 4, eave_m=height, roof=ring,
                    cap=ring, ridge_m=height)  # fmt: skip

    # Behind the wall from the camera (on the street side, y < 0): the courtyard balcony.
    rear = dict(id="rear", rotation_deg=0, origin_m=[-0.5, 0.3], width_m=1, projection_m=1)
    rear.update(deck_elevation_m=1, railing_height_m=1)
    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[rear],
        meshes=[
            dict(element_id="wall", role="brick", **boxed(-3, 0, 0, 3, 0.3, 3)),
            dict(element_id="rear", role="metal", **boxed(-0.5, 0.3, 1, 0.5, 1.3, 1.1)),
        ],
    )
    options = RenderOptions(
        width=320, height=240, samples=8, device="cpu", context="street", view="street",
        camera_location_m=[0, -6, 1.5], camera_target_m=[0, 0, 1.5],
        context_buildings=[block("before", -1, -2.2, 1, -2.0, 3)],
    )  # fmt: skip
    (tmp_path / "mesh.json").write_text(json.dumps(mesh))
    request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
    (tmp_path / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
w.main(Path({str(tmp_path)!r}))
massing = {{o["GeoDanmarkId"]: not o.hide_render for o in bpy.data.objects
           if o.name.startswith("Context massing")}}
result = json.loads((Path({str(tmp_path)!r}) / "result.json").read_text())
print("RESULT" + json.dumps(dict(massing=massing, cut=result.get("context_cut_away"),
                                 framing=result.get("framing", {{}}).get("rear"))))
"""
    )
    out = _blender_probe(blender, probe)
    assert out["framing"]["visible_fraction"] == 1.0  # the balcony is in frame
    assert out["cut"] == [] and out["massing"] == {"before": True}


def test_round_two_options_are_opt_in_and_validated():
    defaults = RenderOptions()
    assert defaults.sun_strength == 1 and defaults.display_color_map == {}
    assert defaults.flatten_banding is False and defaults.stik_on_end is False
    assert defaults.saturation == 1
    options = RenderOptions(
        saturation=1.15,
        sun_strength=1.3,
        display_color_map={"#8C8270": "#a58a55"},
        flatten_banding=True,
        stik_on_end=True,
    )
    assert options.display_color_map == {"#8c8270": "#a58a55"}  # keys match any case
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    for invalid in (
        {"sun_strength": 0},
        {"sun_strength": 6},
        {"saturation": 0.4},
        {"saturation": 2.5},
        {"display_color_map": {"8c8270": "#a58a55"}},
        {"display_color_map": {"#8c8270": "brown"}},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_round_two_render_features_in_blender(tmp_path):
    """Windows keep reflections and varied rooms but no curtains or blinds; flatten_banding
    evens a scan's row tone and keeps its detail; stik_on_end turns a scanned brick's head
    arch into bricks on end with radial joints (the default keeps its courses); a display
    colour map recolours an element; sun_strength scales the sun lamp only."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[
            dict(
                element_id="wall",
                role="brick",
                display_color="#8c8270",
                **boxed(0, 0, 0, 4, 0.3, 3),
            ),
            dict(element_id="pane", role="glass", **boxed(1, -0.02, 1, 2, -0.01, 2)),
        ],
    )
    common = dict(width=320, height=240, samples=8, device="cpu", context="courtyard")
    sun = dict(azimuth_deg=222.6, elevation_deg=52.1, direction=list(sun_direction(222.6, 52.1, 0)))
    look = dict(
        **common,
        weathering=0.5,
        sun=dict(time="2026-06-24T15:00:00+02:00", **COPENHAGEN),
        display_color_map={"#8c8270": "#a58a55"},
        sun_strength=1.5,
        saturation=1.2,
    )
    hdri = dict(environment="sky.hdr", materials={}, attribution="Test sky", license="CC0")
    cases = {"plain": (RenderOptions(**common), None), "look": (RenderOptions(**look), hdri)}
    for name, (options, assets) in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": assets, "balcony_layout": []}
        request.update(sun_position=sun, north_angle_deg=0.0)
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, math
from pathlib import Path
import bpy, numpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
out = {{}}

# A sky with a sun disc, as in the summer test.
sky = bpy.data.images.new("sky", 360, 180, float_buffer=True)
pixels = []
for row in range(180):
    lat = (row + 0.5) / 180 * math.pi - math.pi / 2
    for col in range(360):
        lon = (0.5 - (col + 0.5) / 360) * 2 * math.pi
        c = math.sin(lat) * math.sin(0.7) + math.cos(lat) * math.cos(0.7) * math.cos(lon - 0.5)
        v = 20000.0 if c > math.cos(math.radians(1)) else 1.0
        pixels += [v, v, v, 1.0]
sky.pixels.foreach_set(pixels)
found = w.hdri_sun(sky)
bpy.context.scene.render.image_settings.file_format = "HDR"
sky.save_render(str(root / "look" / "assets" / "sky.hdr"), scene=bpy.context.scene)
bpy.data.images.remove(sky)
out["measured"] = max(found["irradiance"])

for case in ("plain", "look"):
    w.main(root / case)
    glass = bpy.data.objects["pane / glass"].active_material.node_tree.nodes
    suns = [o for o in bpy.data.objects if o.type == "LIGHT"]
    out[case] = dict(
        glass=sorted(n.type for n in glass),
        brick=bpy.data.objects["wall / brick"].active_material.name,
        sun=max(o.data.energy * c for o in suns for c in o.data.color) if suns else None,
        saturation=[n.inputs["Saturation"].default_value
                    for n in (bpy.context.scene.compositing_node_group.nodes
                              if bpy.context.scene.compositing_node_group else [])
                    if n.type == "HUE_SAT"],
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images):
        for item in list(collection):
            collection.remove(item)

# flatten_banding: row tone swinging +/-33 % over 32 rows (courses darker and lighter than
# their neighbours), a fine checker inside each row; evened over a 4-row window.
size = 64
image = bpy.data.images.new("bands", size, size, float_buffer=True)
rgb = numpy.zeros((size, size, 4), numpy.float32)
for y in range(size):
    for x in range(size):
        band = 0.45 + 0.15 * math.sin(2 * math.pi * y / 32)
        rgb[y, x] = [band * (1.1 if (x + y) % 2 else 0.9)] * 3 + [1]
image.pixels.foreach_set(rgb.ravel())
even = w.flatten_banding(image, 4)
flat = numpy.empty(size * size * 4, numpy.float32)
even.pixels.foreach_get(flat)
flat = flat.reshape(size, size, 4)[..., 0]
rows = flat.mean(axis=1)
out["bands"] = dict(spread=float(rows.max() / rows.min()), detail=float(flat[20, 21] / flat[20, 20]),
                    mean=float(flat.mean()), before=float(rgb[..., 0].mean()))

# stik: a scanned brick keeps its courses by default; on end it becomes radial soldiers.
albedo = bpy.data.images.new("albedo", 8, 8)
scanned = w.material("Scanned brick", (0.5, 0.5, 0.5))
node = scanned.node_tree.nodes.new("ShaderNodeTexImage")
node.name = "Tetragon albedo"
node.image = albedo
scanned.node_tree.links.new(node.outputs["Color"], scanned.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
out["stik_default"] = w.stik(scanned, 0.066) is None
soldiers = w.stik(scanned, 0.066, on_end=True)
bricks = [n for n in soldiers.node_tree.nodes if n.type == "TEX_BRICK"]
out["stik_on_end"] = dict(count=len(bricks), width=bricks[0].inputs["Brick Width"].default_value if bricks else None,
                          offset=bricks[0].offset if bricks else None, mean="TetragonMeanColor" in soldiers)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    plain, look = out["plain"], out["look"]
    # Windows: reflective glass over varied rooms (Object Info), no curtain or blind backdrop.
    assert "OBJECT_INFO" in look["glass"]
    assert "MIX_SHADER" not in look["glass"] and look["glass"].count("BSDF_PRINCIPLED") == 1
    assert "OBJECT_INFO" not in plain["glass"]
    # The swatch map recolours the element; the plain render keeps its own swatch.
    assert plain["brick"].endswith("#8c8270") and look["brick"].endswith("#a58a55")
    assert plain["sun"] is None
    # Saturation: one compositor step in scene light; none by default.
    assert plain["saturation"] == [] and look["saturation"] == [pytest.approx(1.2)]
    assert look["sun"] == pytest.approx(1.5 * out["measured"], rel=0.02)
    # Banding: rows even (within 3 %), the checker and the mean kept.
    assert out["bands"]["spread"] < 1.03
    assert out["bands"]["detail"] == pytest.approx(1.1 / 0.9, rel=0.02)
    assert out["bands"]["mean"] == pytest.approx(out["bands"]["before"], rel=0.02)
    assert out["stik_default"] is True
    assert out["stik_on_end"] == dict(count=1, width=pytest.approx(0.066), offset=0, mean=True)


# ---- flatten_tone: patches of darker units that line up into diagonal bands as the map repeats ----


def test_flatten_tone_is_opt_in_and_round_trips():
    assert RenderOptions().flatten_tone is False
    options = RenderOptions(flatten_banding=True, flatten_tone=True)
    assert options.flatten_tone is True
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options


def test_flatten_tone_evens_patches_and_keeps_units_in_blender(tmp_path):
    """flatten_tone evens a diagonal streak of darker units, which flatten_banding cannot (every
    row and column holds the same share of it), and keeps each unit's tone, the joints and the
    mean; it wraps, so the map still tiles. In a render it runs after flatten_banding, and with
    neither the scanned albedo is left as it was."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    vertices = [(x, y, z) for z in (0, 3) for y in (0, 0.3) for x in (0, 4)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[dict(element_id="wall", role="brick", vertices=vertices, triangles=faces)],
    )
    brick = dict(albedo="brick.png", repeat_m=[1.2, 1.133])
    assets = dict(materials=dict(brick=brick), attribution="Test brick", license="CC0")
    common = dict(width=320, height=240, samples=8, device="cpu", context="courtyard")
    cases = {
        "plain": {},
        "tone": dict(flatten_tone=True),
        "both": dict(flatten_banding=True, flatten_tone=True),
    }
    for name, extra in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        options = RenderOptions(**common, **extra)
        request = {**options.model_dump(mode="json"), "assets": assets, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy, numpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
out = {{}}

def image(name, tone, float_buffer=True):
    made = bpy.data.images.new(name, tone.shape[1], tone.shape[0], float_buffer=float_buffer)
    rgba = numpy.ones(tone.shape + (4,), numpy.float32)
    rgba[..., :3] = tone[..., None]
    made.pixels.foreach_set(rgba.ravel())
    return made

def luminance(made):
    flat = numpy.empty(len(made.pixels), numpy.float32)
    made.pixels.foreach_get(flat)
    rgb = flat.reshape(made.size[1], made.size[0], 4)[..., :3].astype(numpy.float64)
    return rgb @ numpy.array([0.2126, 0.7152, 0.0722])

# A running bond 8 units wide and 32 courses tall (units 32 x 8 px, 2 px joints), the units
# alternately 0.5 and 0.6, and a diagonal streak of darker units (x 0.7) across half of them,
# wrapping over the map's edges: as the map repeats, the streaks line up into diagonal bands.
size, unit_w, unit_h, joint_w = 256, 32, 8, 2
y, x = numpy.mgrid[0:size, 0:size]
course = y // unit_h
shift = course % 2 * unit_w // 2
unit = (x + shift) % size // unit_w
across = (((unit + 0.5) * unit_w - shift) % size - (course + 0.5) * unit_h) / size % 1
streak, core, clear = across < 0.5, abs(across - 0.25) < 0.06, abs(across - 0.75) < 0.06
joint = (y % unit_h >= unit_h - joint_w) | ((x + shift) % unit_w >= unit_w - joint_w)
light = (unit + course) % 2 == 1
tone = numpy.where(joint, 0.15, numpy.where(light, 0.6, 0.5) * numpy.where(streak, 0.7, 1.0))

def measure(lum):
    def mean(mask):
        return float(lum[mask & ~joint].mean())
    return dict(streak=mean(streak) / mean(~streak), core=mean(core) / mean(clear),
                units=mean(light) / mean(~light), joints=float(lum[joint].mean()) / mean(~joint),
                mean=float(lum.mean()))

window = (size // 4, size // 4)  # a quarter of the map, as in a render
source = image("streak", tone)
even = w.flatten_tone(source, window)
out["streak"] = dict(before=measure(tone), banding=measure(luminance(w.flatten_banding(source, size // 16))),
                     tone=measure(luminance(even)), name=even.name)
# Flattening the map rolled over its edges gives the flattened map, rolled: it wraps.
rolled = w.flatten_tone(image("rolled", numpy.roll(tone, (37, 53), (0, 1))), window)
out["wrap"] = float(abs(numpy.roll(luminance(even), (37, 53), (0, 1)) - luminance(rolled)).max())

# In a render: a scanned brick, flattened only when asked.
for case in ("plain", "tone", "both"):
    scan = image("scan", tone[:64, :64], float_buffer=False)
    scan.filepath_raw = str(root / case / "assets" / "brick.png")
    scan.file_format = "PNG"
    scan.save()
    bpy.data.images.remove(scan)
    w.main(root / case)
    albedo = bpy.data.objects["wall / brick"].active_material.node_tree.nodes["Tetragon albedo"]
    out[case] = dict(albedo=albedo.image.name, images=sorted(i.name for i in bpy.data.images))
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    before, banding, tone = (out["streak"][key] for key in ("before", "banding", "tone"))
    assert before["streak"] == pytest.approx(0.7, abs=0.005)
    assert before["core"] == pytest.approx(0.7, abs=0.005)
    # flatten_banding leaves the streak: its rows and columns already have the same tone.
    assert banding["streak"] == pytest.approx(before["streak"], abs=0.01)
    assert banding["core"] == pytest.approx(before["core"], abs=0.01)
    # flatten_tone evens it: along its middle to within 8 % of the clear units (from 30 %);
    # over the whole streak, its edges included, to within 17 %.
    assert tone["core"] > 0.92 and tone["streak"] > 0.83
    # Each unit's own tone, the joints and the mean stay.
    assert tone["units"] == pytest.approx(before["units"], rel=0.02)
    assert tone["joints"] == pytest.approx(before["joints"], rel=0.03)
    assert tone["mean"] == pytest.approx(before["mean"], rel=0.01)
    # It wraps: no seam where the map repeats.
    assert out["wrap"] < 1e-5
    assert out["streak"]["name"] == "streak / even tone"
    # The default leaves the scan; flatten_tone runs after flatten_banding, and neither the
    # scan nor the banded copy stays behind once replaced.
    assert out["plain"]["albedo"] == "brick.png"
    assert out["tone"]["albedo"] == "brick.png / even tone"
    assert out["both"]["albedo"] == "brick.png / even / even tone"
    assert "brick.png" not in out["tone"]["images"]
    assert not {"brick.png", "brick.png / even"} & set(out["both"]["images"])


def test_explicit_camera_position_is_opt_in_and_aims_at_its_target_in_blender(tmp_path):
    """camera_location_m and camera_target_m place the camera exactly (a courtyard corner, say)
    instead of fitting a framing: converging verticals aim at the target; parallel ones keep a
    level camera and shift the frame onto it."""
    assert RenderOptions().camera_location_m is None and RenderOptions().camera_target_m is None
    for invalid in (
        {"camera_location_m": [1, 2, 3]},  # a target is needed too
        {"camera_target_m": [1, 2, 3]},
        {"camera_location_m": [1, 2, 3], "camera_target_m": [1, 2, 3]},  # the same point
        {"camera_location_m": [1, 2, 9000], "camera_target_m": [0, 0, 0]},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    vertices = [(x, y, z) for z in (0, 3) for y in (0, 0.3) for x in (0, 4)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[dict(element_id="wall", role="brick", vertices=vertices, triangles=faces)],
    )
    common = dict(width=320, height=240, samples=8, device="cpu", context="courtyard")
    place = dict(camera_location_m=[8, -9, 6], camera_target_m=[2, 0, 1.5], camera_lens_mm=20)
    for name, extra in {"converging": dict(vertical_lines="converging"), "parallel": {}}.items():
        directory = tmp_path / name
        directory.mkdir()
        (directory / "mesh.json").write_text(json.dumps(mesh))
        options = RenderOptions(**common, **place, **extra)
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, math
from pathlib import Path
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
out = {{}}
for case in ("converging", "parallel"):
    w.main(Path({str(tmp_path)!r}) / case)
    scene, camera = bpy.context.scene, bpy.context.scene.camera
    bpy.context.view_layer.update()
    out[case] = dict(location=list(camera.location), lens=camera.data.lens,
                     target=list(world_to_camera_view(scene, camera, Vector((2, 0, 1.5))))[:2],
                     pitch=camera.rotation_euler.x)
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.cameras, bpy.data.worlds):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    for case in ("converging", "parallel"):
        assert out[case]["location"] == pytest.approx([8, -9, 6])
        assert out[case]["lens"] == pytest.approx(20)
        assert out[case]["target"] == pytest.approx([0.5, 0.5], abs=1e-3)
    assert out["parallel"]["pitch"] == pytest.approx(math.pi / 2)  # level: verticals parallel
    assert out["converging"]["pitch"] < math.pi / 2  # tilted down at the target


def test_neighbours_differ_and_most_have_shopfronts_in_blender(tmp_path):
    """Context facades with windows (context_windows): each neighbour takes its own rhythm
    from its object's random number, and two in three have a shopfront, a ground floor of dark
    glass, the rest a house's windows. Six 20 x 18 m facades side by side, rendered straight
    on: their ground floors are not all alike, and their upper storeys differ in how much of
    the wall is window. Skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, math
import bpy
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o)
wall, gable, roof = w.massing_materials(0.0, True, photoreal=False)
for i in range(6):
    x0 = i * 22.0
    verts = [(x0, 0, 0), (x0 + 20, 0, 0), (x0 + 20, 0, 18), (x0, 0, 18)]
    mesh = bpy.data.meshes.new(f"n{{i}}")
    mesh.from_pydata(verts, [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name="UV")
    for loop in mesh.loops:
        v = mesh.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (v.x - x0, v.z)
    obj = bpy.data.objects.new(f"neighbour {{i}}", mesh)
    obj.data.materials.append(wall)
    bpy.context.scene.collection.objects.link(obj)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
bpy.context.scene.collection.objects.link(cam)
cam.data.type, cam.data.ortho_scale = "ORTHO", 132.0
cam.location, cam.rotation_euler = (65.0, -60.0, 9.0), (math.pi / 2, 0, 0)
scene = bpy.context.scene
scene.camera = cam
scene.render.engine, scene.cycles.samples, scene.cycles.device = "CYCLES", 4, "CPU"
scene.render.resolution_x, scene.render.resolution_y = 660, 90
scene.world = bpy.data.worlds.new("w")
scene.world.use_nodes = True
# A black sky, so glass reads dark, and a sun on the facade, so the wall reads light.
scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.0
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy, sun.rotation_euler = 4.0, (math.radians(60), 0, 0)
scene.collection.objects.link(sun)
scene.view_settings.view_transform = "Standard"
scene.render.filepath = {str(tmp_path / "f.png")!r}
bpy.ops.render.render(write_still=True)
image = bpy.data.images.load(scene.render.filepath)
px = list(image.pixels)
W, H = image.size
def lum(x, y):
    i = (y * W + x) * 4
    return 0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2]
out = []
for i in range(6):
    xs = range(int((i * 22 + 2) * 5), int((i * 22 + 18) * 5))  # 5 px a metre
    ground = sum(lum(x, int(1.8 * 5) + 0) for x in xs) / len(xs)  # 1.8 m up (y from the bottom)
    upper = [lum(x, y) for x in xs for y in range(int(6 * 5), int(15 * 5))]
    out.append(dict(ground=ground, upper_dark=sum(v < 0.5 * max(upper) for v in upper) / len(upper)))
print("RESULT" + json.dumps(out))
"""
    )
    facades = _blender_probe(blender, probe)
    grounds = sorted(f["ground"] for f in facades)
    # Shopfronts read as dark glass across the ground floor, a house's as wall between its
    # windows: the six split into a darker and a lighter group, both there.
    gaps = [(b - a, i) for i, (a, b) in enumerate(zip(grounds, grounds[1:], strict=False))]
    gap, split = max(gaps)
    assert gap > 0.25 * grounds[split], grounds
    # The upper storeys' share of window differs from house to house.
    shares = [f["upper_dark"] for f in facades]
    assert max(shares) - min(shares) > 0.04, shares
