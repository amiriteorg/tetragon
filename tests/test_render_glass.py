"""Photoreal glass presets: glazing that reflects like glass whatever the weathering, each pane
tilted and bowed on its own (photoreal render packs, step 1)."""

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.rendering import RenderOptions, find_blender

WORKER = str(Path("src/tetragon/blender_worker.py").resolve())


def _blender_probe(blender, probe, timeout=600):
    """Run a probe script in Blender; it prints its findings as one RESULT{json} line."""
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


def test_glass_options_are_opt_in_and_validated():
    defaults = RenderOptions()
    assert defaults.glass_preset is None and defaults.pane_tilt_deg is None
    assert defaults.pillow_mm is None and defaults.room_brightness == 1
    options = RenderOptions(
        photoreal=True, glass_preset="double_low_e", pane_tilt_deg=0.5, pillow_mm=2
    )
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    # Old requests (no glass fields) still validate and keep the earlier glass.
    old = json.loads(RenderOptions(photoreal=True).model_dump_json())
    for key in ("glass_preset", "pane_tilt_deg", "pillow_mm", "room_brightness"):
        old.pop(key)
    assert RenderOptions.model_validate(old).glass_preset is None
    for invalid in (
        {"glass_preset": "double_low_e"},  # needs photoreal
        {"photoreal": True, "pane_tilt_deg": 0.3},  # needs a preset
        {"photoreal": True, "pillow_mm": 1},
        {"photoreal": True, "glass_preset": "double_low_e", "glazing": "reflective"},
        {"photoreal": True, "glass_preset": "tinted"},
        {"photoreal": True, "glass_preset": "clear_single", "pane_tilt_deg": 4},
        {"photoreal": True, "glass_preset": "clear_single", "pillow_mm": -1},
        {"room_brightness": 0},
        {"room_brightness": 5},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_glass_presets_tilt_and_bow_each_pane_in_blender(tmp_path):
    """Six panes in three window objects under an orthographic camera, so every view ray is
    parallel: flat panes all mirror one direction of a fine checker sky (no pane-to-pane
    variation), tilted panes mirror different cells, bowed panes a sweep of cells across each
    pane. Under a side sun against a black sky the preset glass shows no diffuse share (paint);
    the earlier photoreal glass (weathering's) does. Skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, math
from pathlib import Path
import bpy, numpy
spec = importlib.util.spec_from_file_location("w", {WORKER!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 16
scene.cycles.use_denoising = False
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x, scene.render.resolution_y = 280, 80
scene.render.image_settings.file_format = "PNG"
camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
scene.collection.objects.link(camera)
scene.camera = camera
camera.data.type = "ORTHO"
camera.data.ortho_scale = 7.0
camera.location = (3.15, -10, 1.6)
camera.rotation_euler = (math.pi / 2, 0, 0)
cad = bpy.data.collections.new("cad")
scene.collection.children.link(cad)

def box(x0, x1, shared):
    y0, y1, z0, z1 = -0.012, 0.0, 1.0, 2.2
    corners = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    if shared:
        return corners, [t for q in quads for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))]
    # A CAD tessellation's faces repeat their corners: no vertex is shared between faces.
    vertices, triangles = [], []
    for q in quads:
        k = len(vertices)
        vertices += [corners[i] for i in q]
        triangles += [(k, k + 1, k + 2), (k, k + 2, k + 3)]
    return vertices, triangles

glass = w.material("Glazing", (0.96, 0.985, 1.0), 0.025)
glass["TetragonRole"] = "glass"
panes, objects = [], []
for window in range(3):
    vertices, triangles = [], []
    for k in range(2):
        x0 = (2 * window + k) * 1.1
        v, t = box(x0, x0 + 0.8, shared=window != 1)
        triangles += [tuple(i + len(vertices) for i in tri) for tri in t]
        vertices += v
        panes.append((x0, x0 + 0.8))
    objects.append(w.mesh_object(f"window {{window}} / glass", vertices, triangles, glass, cad))
out = dict(panes=[w.tag_panes(obj, 79) for obj in objects])
# A matte black room behind the panes: what the camera sees in them is their reflection.
room = w.mesh_object("room", [(-1, 0.5, 0), (8, 0.5, 0), (8, 0.5, 4), (-1, 0.5, 4)], [(0, 1, 2), (0, 2, 3)],
              w.material("black", (0, 0, 0), 1.0), cad)
values = []
for obj in objects:
    attr = obj.data.attributes["tetragon_pane"].data
    across = obj.data.attributes["tetragon_pane_uv"].data
    values += sorted({{round(a.value, 6) for a in attr}})
    out.setdefault("across", []).append([min(a.vector[0] for a in across), max(a.vector[0] for a in across),
                                          min(a.vector[1] for a in across), max(a.vector[1] for a in across)])
out["values"] = values
out["again"] = [w.tag_panes(obj, 79) for obj in objects]
out["same"] = values == [v for obj in objects for v in sorted({{round(a.value, 6) for a in obj.data.attributes["tetragon_pane"].data}})]

def world(kind):
    scene.world = bpy.data.worlds.new(kind)
    scene.world.use_nodes = True
    nodes, links = scene.world.node_tree.nodes, scene.world.node_tree.links
    background = nodes["Background"]
    if kind == "checker":
        coordinates = nodes.new("ShaderNodeTexCoord")
        checker = nodes.new("ShaderNodeTexChecker")
        checker.inputs["Scale"].default_value = 400.0  # cells of about 0.3 degrees
        checker.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1)
        checker.inputs["Color2"].default_value = (0.05, 0.05, 0.05, 1)
        # Off the cells' corners: a flat pane mirrors straight back along -y, on a corner.
        shift = nodes.new("ShaderNodeVectorMath")
        shift.inputs[1].default_value = (0.0011, 0.0, 0.0009)
        links.new(coordinates.outputs["Generated"], shift.inputs[0])
        links.new(shift.outputs[0], checker.inputs["Vector"])
        links.new(checker.outputs["Color"], background.inputs["Color"])
    else:
        background.inputs["Color"].default_value = (0, 0, 0, 1)

def shoot(name):
    path = root / (name + ".png")
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(str(path))
    pixels = numpy.array(image.pixels[:]).reshape(image.size[1], image.size[0], 4)[::-1, :, :3]
    bpy.data.images.remove(image)
    luma = pixels @ numpy.array([0.2126, 0.7152, 0.0722])
    means, inner = [], []
    from bpy_extras.object_utils import world_to_camera_view
    for x0, x1 in panes:
        a = world_to_camera_view(scene, camera, w.Vector((x0 + 0.08, 0, 2.1)))
        b = world_to_camera_view(scene, camera, w.Vector((x1 - 0.08, 0, 1.1)))
        c0, c1 = sorted((int(a.x * 280), int(b.x * 280)))
        r0, r1 = sorted((int((1 - a.y) * 80), int((1 - b.y) * 80)))
        crop = luma[r0:r1, c0:c1]
        means.append(float(crop.mean()))
        inner.append(float(crop.std()))
    return dict(means=means, spread=float(numpy.std(means)), inner=float(numpy.mean(inner)))

def glazing(build):
    for obj in objects:
        old = obj.active_material
        mat = w.material("Glazing", (0.96, 0.985, 1.0), 0.025)
        mat["TetragonRole"] = "glass"
        node = mat.node_tree.nodes["Principled BSDF"]
        node.inputs["Transmission Weight"].default_value = 1
        node.inputs["IOR"].default_value = 1.52
        build(mat)
        obj.data.materials[0] = mat
    return mat

world("checker")
glazing(lambda mat: w.glass_shader(mat, "double_low_e", tilt_deg=0, pillow_mm=0))
out["flat"] = shoot("flat")
glazing(lambda mat: w.glass_shader(mat, "double_low_e", tilt_deg=0.8, pillow_mm=0))
out["tilted"] = shoot("tilted")
glazing(lambda mat: w.glass_shader(mat, "double_low_e", tilt_deg=0, pillow_mm=3))
out["bowed"] = shoot("bowed")
mat = glazing(lambda mat: w.glass_shader(mat, "double_low_e"))
nodes = mat.node_tree.nodes
bsdf = nodes["Principled BSDF"]
out["preset"] = dict(
    names=sorted(n.name for n in nodes if n.name.startswith("Tetragon glass")),
    thin=bsdf.inputs["Thin Wall"].default_value,
    transmission=bsdf.inputs["Transmission Weight"].default_value,
    tag=mat.get("TetragonGlassPreset"),
)
# Paint: a black sky and a sun from the side, which no pane mirrors into the camera.
world("black")
room.hide_render = True  # nothing behind the panes: only their own surface shows
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy = 5.0
sun.rotation_euler = (math.radians(50), 0, math.radians(-60))
scene.collection.objects.link(sun)
out["paint_preset"] = shoot("paint-preset")
glazing(lambda mat: w.interiors(mat, 0.5, photoreal=True))
out["paint_earlier"] = shoot("paint-earlier")
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    # Two panes in each window object, found whether or not the faces share their corners.
    assert out["panes"] == [2, 2, 2] and out["again"] == [2, 2, 2] and out["same"]
    assert len(set(out["values"])) == 6 and all(0 <= v < 1 for v in out["values"])
    for low_u, high_u, low_v, high_v in out["across"]:
        assert (low_u, high_u, low_v, high_v) == pytest.approx((-1, 1, -1, 1), abs=1e-4)
    # Flat panes mirror one direction: no variation between them or across one.
    assert out["flat"]["spread"] < 0.02 and out["flat"]["inner"] < 0.03
    # Tilted panes mirror different cells of the sky.
    assert out["tilted"]["spread"] > 0.05
    assert out["tilted"]["spread"] > 4 * out["flat"]["spread"]
    # Bowed panes sweep their reflection across the pane.
    assert out["bowed"]["inner"] > 0.05 and out["bowed"]["inner"] > 3 * out["flat"]["inner"]
    assert out["preset"]["thin"] is True and out["preset"]["transmission"] == 1
    assert out["preset"]["tag"] == "double_low_e"
    assert any("Bump" in n for n in out["preset"]["names"])
    assert any("VectorRotate" in n for n in out["preset"]["names"])
    # No diffuse share: the preset glass stays dark under a side sun; the earlier photoreal
    # glass (weathering's) reads as paint.
    assert max(out["paint_preset"]["means"]) < 0.02
    assert min(out["paint_earlier"]["means"]) > 2 * max(out["paint_preset"]["means"]) + 0.02


def test_glass_preset_is_wired_only_when_asked_in_blender(tmp_path):
    """Runs the worker's main() on a wall with two windows, photoreal without weathering:
    by default the earlier glass (no preset nodes, no pane tags); with a preset, the preset's
    shader on the glass, panes tagged and counted in the result, rooms brighter by
    room_brightness. Skipped without Blender."""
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
            dict(element_id="wall", role="brick", **boxed(0, 0, 0, 4, 0.3, 3)),
            dict(element_id="pane", role="glass", **boxed(1, -0.02, 1, 2, -0.01, 2)),
            dict(element_id="pane2", role="glass", **boxed(2.5, -0.02, 1, 3.5, -0.01, 2)),
        ],
    )
    common = dict(
        width=320, height=240, samples=8, device="cpu", context="courtyard", photoreal=True
    )
    cases = {
        "plain": RenderOptions(**common),
        "preset": RenderOptions(**common, glass_preset="clear_single", room_brightness=2.5),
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
for case in ("plain", "preset"):
    w.main(root / case)
    obj = bpy.data.objects["pane / glass"]
    nodes = obj.active_material.node_tree.nodes
    wall = bpy.data.materials.get("Illustrative interior wall 0")
    out[case] = dict(
        glass=sorted(n.name for n in nodes if n.name.startswith("Tetragon glass")),
        tag=obj.active_material.get("TetragonGlassPreset"),
        tagged="tetragon_pane" in obj.data.attributes,
        room=wall.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value
        if wall else None,
        result=json.loads((root / case / "result.json").read_text()),
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images, bpy.data.meshes):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    plain, preset = out["plain"], out["preset"]
    assert plain["glass"] == [] and plain["tag"] is None and not plain["tagged"]
    assert "glass" not in plain["result"]
    assert preset["tag"] == "clear_single" and preset["tagged"]
    assert any("Bump" in n for n in preset["glass"])
    assert preset["result"]["glass"] == {"preset": "clear_single", "panes": 2}
    assert plain["room"] == pytest.approx(0.028)
    assert preset["room"] == pytest.approx(2.5 * plain["room"])


def test_plain_interiors_are_unfurnished_in_blender(tmp_path):
    """A sales audit: a stair tower's landing windows showed furnished rooms with
    lamps. RenderOptions.plain_interior_ids draws those windows' rooms as plain boxes (their
    jambs and box, 9 quads each); by default rooms get art, sill plants or lamps and pendants.
    Skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    panes = [f"pane{i}" for i in range(8)]
    # A floor and a ceiling behind a row of panes: rooms to find, deep enough for a box.
    meshes = [dict(element_id="floor", role="concrete", **boxed(0, 0, -0.2, 20, 6, 0)),
              dict(element_id="ceiling", role="concrete", **boxed(0, 0, 3, 20, 6, 3.2))]  # fmt: skip
    meshes += [dict(element_id=p, role="glass", **boxed(0.5 + 2.4 * i, -0.02, 0.9,
                                                       1.9 + 2.4 * i, -0.01, 2.3))
               for i, p in enumerate(panes)]  # fmt: skip
    mesh = dict(project_id="probe", project_revision=1, balconies=[], meshes=meshes)
    common = dict(width=320, height=240, samples=8, device="cpu", context="courtyard",
                  photoreal=True)  # fmt: skip
    cases = {"furnished": RenderOptions(**common),
             "plain": RenderOptions(**common, plain_interior_ids=panes),
             "guard": RenderOptions(**common, plain_interior_ids=panes)}  # fmt: skip
    for name, options in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        if name == "guard":
            for entry in meshes:
                if entry["element_id"] in panes[:4]:
                    entry["room_backing"] = False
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
for case in ("furnished", "plain", "guard"):
    w.main(root / case)
    room = bpy.data.objects.get("Illustrative 3D window interiors")
    plants = [o.name for o in bpy.data.objects if o.name.startswith("Illustrative windowsill")]
    out[case] = dict(faces=len(room.data.polygons) if room else 0, plants=len(plants))
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images, bpy.data.meshes):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    assert out["plain"]["faces"] == 9 * len(panes) and out["plain"]["plants"] == 0, out
    assert out["furnished"]["faces"] > out["plain"]["faces"]
    assert out["guard"]["faces"] == 9 * (len(panes) - 4), out
