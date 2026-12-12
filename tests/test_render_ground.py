"""The orthophoto ground (blender_worker.build_ortho_ground): round a street scene's own 3D
ground, or one plane under a studio scene, which has none."""

import json
import subprocess
from pathlib import Path

import pytest

from tetragon.rendering import find_blender


def test_an_orthophoto_ground_rings_a_street_and_covers_a_studio_in_blender(tmp_path):
    """Over a 100 x 80 m photo with a 10 x 10 m building in its middle: round a street scene
    the photo leaves a 14 m collar about the building (the scene's own asphalt and kerbs), in
    four strips; under a studio scene, which has no ground of its own, it is one plane over
    its whole extent, 25 mm under the ground, above the studio's own (lowered 0.1 m under
    it, so the photo shows)."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    image = tmp_path / "ortho.png"
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
img = bpy.data.images.new("ortho", 8, 8)
img.filepath_raw = {str(image)!r}
img.file_format = "PNG"
img.save()
out = {{}}
for name, collar in (("street", 14.0), ("studio", None)):
    collection = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(collection)
    w.build_ortho_ground({str(image)!r}, (-50, -40, 50, 40), (-5, -5, 0, 5, 5, 3), 0.0,
                         collection, street_collar_m=collar)
    (plane,) = [o for o in collection.objects if o.name.startswith("Illustrative orthophoto")]
    xs = [v.co.x for v in plane.data.vertices]
    ys = [v.co.y for v in plane.data.vertices]
    out[name] = dict(faces=len(plane.data.polygons), box=[min(xs), min(ys), max(xs), max(ys)],
                     z=sorted({{round(v.co.z, 4) for v in plane.data.vertices}}),
                     area=sum(p.area for p in plane.data.polygons))
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    result = json.loads(line[6:])
    street, studio = result["street"], result["studio"]
    # The street's: four strips round a 38 x 38 m hole (the building and 14 m about it).
    assert street["faces"] == 4 and street["area"] == pytest.approx(100 * 80 - 38 * 38)
    # The studio's: the whole photo, one face, under the building.
    assert studio["faces"] == 1 and studio["area"] == pytest.approx(100 * 80)
    assert studio["box"] == [-50, -40, 50, 40] and studio["z"] == [-0.025]


def test_a_delit_orthophoto_ground_flattens_its_baked_light_in_blender(tmp_path):
    """ortho_ground_delight s: the photo's colour through photo^(1 - s/2), scaled by 0.4^s and
    made 0.3 s more saturated before it is the ground's albedo; 0 leaves the photo as it is."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    image = tmp_path / "ortho.png"
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
img = bpy.data.images.new("ortho", 8, 8)
img.filepath_raw = {str(image)!r}
img.file_format = "PNG"
img.save()
out = {{}}
for name, delight in (("photo", 0.0), ("delit", 0.6)):
    collection = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(collection)
    w.build_ortho_ground({str(image)!r}, (-50, -40, 50, 40), (-5, -5, 0, 5, 5, 3), 0.0,
                         collection, street_collar_m=None, delight=delight)
    (plane,) = [o for o in collection.objects if o.name.startswith("Illustrative orthophoto")]
    nodes = plane.active_material.node_tree.nodes
    base = nodes["Principled BSDF"].inputs["Base Color"].links[0].from_node
    found = {{n.type: n for n in nodes}}
    out[name] = dict(feeds=base.type,
                     gamma=found["GAMMA"].inputs["Gamma"].default_value if "GAMMA" in found else None,
                     scale=found["VECT_MATH"].inputs["Scale"].default_value if "VECT_MATH" in found else None,
                     saturation=found["HUE_SAT"].inputs["Saturation"].default_value if "HUE_SAT" in found else None)
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    result = json.loads(line[6:])
    assert result["photo"] == {"feeds": "TEX_IMAGE", "gamma": None, "scale": None,
                               "saturation": None}  # fmt: skip
    delit = result["delit"]
    assert delit["feeds"] == "HUE_SAT"
    assert delit["gamma"] == pytest.approx(0.7) and delit["scale"] == pytest.approx(0.4**0.6)
    assert delit["saturation"] == pytest.approx(1.18)
