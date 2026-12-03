"""Opt-in photographic finish of Blender renders (render-look study, 2026-11-19)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.rendering import RenderOptions


def test_photographic_finish_options_are_opt_in_and_validated():
    defaults = RenderOptions()
    assert defaults.edge_bevel_mm is None and defaults.occlusion == 0
    assert defaults.glazing == "clear" and defaults.supersample == 1
    assert defaults.vignette == 0 and defaults.bloom == 0
    options = RenderOptions(
        edge_bevel_mm=6,
        occlusion=0.35,
        glazing="reflective",
        vignette=0.2,
        bloom=0.1,
        supersample=2,
    )
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    for invalid in (
        {"edge_bevel_mm": 0},
        {"edge_bevel_mm": 25},
        {"occlusion": 0.9},
        {"glazing": "mirror"},
        {"vignette": 0.6},
        {"bloom": 2},
        {"supersample": 3},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def _run_blender_probe(blender, probe, timeout=300):
    import json
    import subprocess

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
        timeout=timeout,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    return json.loads(
        next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:]
    )


def test_photographic_finish_is_wired_only_when_asked_in_blender(tmp_path):
    """Runs the worker's main() on a tiny scene with and without the finish; skipped without
    Blender. The defaults must build the earlier scene: no extra nodes, no compositor."""
    import json

    from tetragon.rendering import find_blender

    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def boxed(x0, y0, z0, x1, y1, z1):
        vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        faces = [
            (0, 2, 3),
            (0, 3, 1),
            (4, 5, 7),
            (4, 7, 6),
            (0, 1, 5),
            (0, 5, 4),
            (2, 6, 7),
            (2, 7, 3),
            (0, 4, 6),
            (0, 6, 2),
            (1, 3, 7),
            (1, 7, 5),
        ]
        return dict(vertices=vertices, triangles=faces)

    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[
            dict(element_id="wall", role="plaster", **boxed(0, 0, 0, 4, 0.3, 3)),
            dict(element_id="pane", role="glass", **boxed(1, -0.02, 1, 2, -0.01, 2)),
            dict(element_id="frame", role="joinery", **boxed(0.95, -0.05, 0.95, 2.05, 0, 1)),
        ],
    )
    cases = {
        "plain": RenderOptions(width=320, height=240, samples=8, device="cpu", context="courtyard"),
        "finish": RenderOptions(
            width=320,
            height=240,
            samples=8,
            device="cpu",
            context="courtyard",
            edge_bevel_mm=6,
            occlusion=0.35,
            glazing="reflective",
            vignette=0.2,
            bloom=0.1,
            supersample=2,
        ),
    }
    for name, options in cases.items():
        directory = tmp_path / name
        directory.mkdir()
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(), "assets": None, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, struct
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

def nodes_of(name):
    mat = bpy.data.objects[name].active_material
    return [n.type for n in mat.node_tree.nodes]

def bevel_radius(name):
    mat = bpy.data.objects[name].active_material
    link = mat.node_tree.nodes["Principled BSDF"].inputs["Normal"].links
    node = link[0].from_node if link else None
    return node.inputs["Radius"].default_value if node is not None and node.type == "BEVEL" else None

out = {{}}
for case in ("plain", "finish"):
    directory = Path({str(tmp_path)!r}) / case
    w.main(directory)
    png = (directory / "render.png").read_bytes()
    glass = bpy.data.objects["pane / glass"].active_material.node_tree.nodes["Principled BSDF"]
    group = bpy.context.scene.compositing_node_group
    out[case] = dict(
        size=list(struct.unpack(">II", png[16:24])),
        files=sorted(p.name for p in directory.iterdir()),
        percentage=bpy.context.scene.render.resolution_percentage,
        wall=nodes_of("wall / plaster"),
        ground=nodes_of("Illustrative urban ground"),
        pane=nodes_of("pane / glass"),
        wall_bevel=bevel_radius("wall / plaster"),
        frame_bevel=bevel_radius("frame / joinery"),
        glass_specular=glass.inputs["Specular IOR Level"].default_value,
        glass_base=list(glass.inputs["Base Color"].default_value)[:3],
        compositor=sorted(n.type for n in group.nodes) if group else None,
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.node_groups, bpy.data.images):
        for item in list(collection):
            collection.remove(item)
# A rounded edge widens an existing bevel instead of chaining a second one.
m = w.material("twice", (0.5, 0.5, 0.5))
w.round_edges(m, 0.001)
w.round_edges(m, 0.004)
w.round_edges(m, 0.002)
bevels = [n for n in m.node_tree.nodes if n.type == "BEVEL"]
out["twice"] = dict(count=len(bevels), radius=bevels[0].inputs["Radius"].default_value)
print("RESULT" + json.dumps(out))
"""
    )
    out = _run_blender_probe(blender, probe)
    plain, finish = out["plain"], out["finish"]
    # Defaults: the earlier scene, untouched.
    assert plain["size"] == [320, 240] and plain["percentage"] == 100
    assert plain["compositor"] is None
    assert "AMBIENT_OCCLUSION" not in plain["wall"] + plain["ground"]
    assert plain["wall_bevel"] is None and plain["frame_bevel"] is None
    assert plain["glass_specular"] == pytest.approx(0.5)
    assert plain["glass_base"] == pytest.approx([0.96, 0.985, 1.0])
    # The finish: the PNG keeps the asked size, rendered at twice it and averaged down.
    assert finish["size"] == [320, 240] and finish["percentage"] == 200
    assert "render-full.png" not in finish["files"] and "render.png" in finish["files"]
    assert "AMBIENT_OCCLUSION" in finish["wall"] and "AMBIENT_OCCLUSION" in finish["ground"]
    assert "AMBIENT_OCCLUSION" not in finish["pane"]  # glass stays clear of contact shading
    assert finish["wall_bevel"] == pytest.approx(0.006)
    assert finish["frame_bevel"] == pytest.approx(0.002)  # thin parts keep their section
    assert finish["glass_specular"] > plain["glass_specular"]
    assert max(finish["glass_base"]) < 0.7  # a darker interior through the panes
    assert {"R_LAYERS", "GLARE", "GROUP_OUTPUT"} <= set(finish["compositor"])
    assert out["twice"] == dict(count=1, radius=pytest.approx(0.004))


def test_supersampled_render_averages_down_in_linear_light_in_blender(tmp_path):
    """A black and white checker averages to linear mid grey (sRGB 188), not sRGB 128."""
    from tetragon.rendering import find_blender

    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
full = Path({str(tmp_path)!r}) / "full.png"
small = Path({str(tmp_path)!r}) / "small.png"
image = bpy.data.images.new("checker", 4, 2)
pixels = []
for y in range(2):
    for x in range(4):
        v = float((x + y) % 2) if x < 2 else 0.6
        pixels += [v, v, v, 1]
image.pixels = pixels
image.filepath_raw = str(full)
image.file_format = "PNG"
image.save()
w.downsample(full, small, 2)
result = bpy.data.images.load(str(small))
print("RESULT" + json.dumps(dict(size=list(result.size), exists=full.exists(),
                                  pixels=[round(v * 255) for v in result.pixels[:]])))
"""
    )
    out = _run_blender_probe(blender, probe)
    assert out["size"] == [2, 1] and not out["exists"]
    left, right = out["pixels"][:4], out["pixels"][4:]
    assert left[:3] == [188] * 3 and left[3] == 255
    assert right[:3] == [153] * 3  # a flat area keeps its value


def test_frame_lift_raises_the_framed_building_and_keeps_it_in_frame_in_blender(tmp_path):
    """A cover page fades its bottom into text, so it wants ground under the building:
    frame_lift raises the framed building by that share of the frame height and refits it so
    its top stays in. Lift 0 is the earlier, centred framing."""
    from tetragon.rendering import find_blender

    assert RenderOptions().frame_lift == 0
    for invalid in ({"frame_lift": -0.1}, {"frame_lift": 0.4}):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
scene = bpy.context.scene
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
data = bpy.data.cameras.new("camera")
camera = bpy.data.objects.new("camera", data)
scene.collection.objects.link(camera)
scene.camera = camera
data.lens = 28
out = {{}}
for name, bounds in {{"wide": (0, 0, 0, 40, 10, 20), "tall": (0, 0, 0, 10, 8, 26)}}.items():
    for converging in (False, True):
        for lift in (0.0, 0.15):
            loc, aim, shift = w.frame_camera(
                bounds, 0, -20, -1, 28, data.sensor_width, 9 / 16, 1.6, converging, 1.06, lift
            )
            camera.location, data.shift_y = loc, shift
            camera.rotation_euler = (aim - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
            bpy.context.view_layer.update()
            x0, y0, z0, x1, y1, z1 = bounds
            vs = [
                world_to_camera_view(scene, camera, Vector((x, y, z))).y
                for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)
            ]
            out[f"{{name}}-{{converging}}-{{lift}}"] = dict(low=min(vs), high=max(vs))
    plain = w.frame_camera(bounds, 0, -20, -1, 28, 36, 9 / 16, 1.6, False, 1.06)
    zero = w.frame_camera(bounds, 0, -20, -1, 28, 36, 9 / 16, 1.6, False, 1.06, 0.0)
    out[name + "-same"] = [list(plain[0]), list(plain[1]), plain[2]] == [
        list(zero[0]), list(zero[1]), zero[2]
    ]
print("RESULT" + json.dumps(out))
"""
    )
    out = _run_blender_probe(blender, probe)
    assert out["wide-same"] and out["tall-same"]
    for name in ("wide", "tall"):
        for converging in (False, True):
            level = out[f"{name}-{converging}-0.0"]
            lifted = out[f"{name}-{converging}-0.15"]
            # Raised, with more ground below it, and still wholly in frame (the box's
            # corners are conservative: its near top edge is the highest point).
            assert lifted["low"] >= 0.3 and lifted["low"] - level["low"] >= 0.1, (name, converging)
            assert (lifted["low"] + lifted["high"]) / 2 - 0.5 >= 0.1, (name, converging)
            assert 0 <= lifted["low"] and lifted["high"] <= 1, (name, converging)
