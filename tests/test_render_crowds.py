"""Passers-by (RenderOptions.crowds): the option's limits, and in Blender, figures in
proportion on open, level ground only, apart from each other, the same for the same seed."""

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.rendering import Crowd, RenderOptions, find_blender

SQUARE = [(0, 0), (20, 0), (20, 20), (0, 20)]


def test_a_crowd_needs_a_polygon_and_a_sane_density():
    crowd = Crowd(points_m=SQUARE)
    assert crowd.per_100_m2 == 1.0 and crowd.standing_share == 0.25 and crowd.heading_deg is None
    options = RenderOptions(crowds=[crowd])
    assert options.model_dump(mode="json")["crowds"][0]["points_m"] == [list(p) for p in SQUARE]
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE[:2])
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE, per_100_m2=0)
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE, per_100_m2=20)
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE, standing_share=1.5)


def test_passers_by_stand_on_open_level_ground_in_blender(tmp_path):
    """A 20 x 20 m square at street level holds a 10 x 10 m building, 3 m tall, and a bench,
    a 3 x 0.5 m slab 0.45 m high. A crowd over the whole square at 5 per 100 m2: each figure
    stands on the street (z 0), none on the building or the bench, none within 0.55 m of
    another (companions walk 0.68 m apart), each 1.5 to 2 m tall. The same seed places the
    same figures, and none stands within 20 m of the camera."""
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
    return obj

out = []
for run, camera in ((0, None), (1, None), (2, (2.0, 18.0, 1.6))):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    scene = bpy.context.scene
    cad = bpy.data.collections.new("cad")
    context = bpy.data.collections.new("context")
    scene.collection.children.link(cad)
    scene.collection.children.link(context)
    box("street", -5, -5, -0.2, 25, 25, 0, context)
    building = box("building", 5, 5, 0, 15, 15, 3, cad)
    box("bench", 16, 2, 0, 19, 2.5, 0.45, context)
    layout = [dict(points_m=[[0, 0], [20, 0], [20, 20], [0, 20]], per_100_m2=5.0, seed=3)]
    placed = w.build_crowds(layout, 0.0, context, 7, {{building.name}}, camera=camera)
    crowd = next(o for o in context.objects if o.name.startswith("Illustrative passers-by"))
    mesh = crowd.data
    figures = list(crowd["TetragonFigures"])
    out.append(dict(placed=placed, people=crowd["TetragonPeople"], materials=len(mesh.materials),
                    figures=[figures[i : i + 4] for i in range(0, len(figures), 4)],
                    verts=[tuple(v.co) for v in mesh.vertices], lowest=min(v.co.z for v in mesh.vertices)))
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
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    first, second, framed = json.loads(line[6:])
    # 5 per 100 m2 over 400 m2: 20, all of them placed on the open three quarters.
    assert first["placed"] == first["people"] == 20, first["placed"]
    assert first["materials"] == 24
    # The same seed, the same figures.
    assert first["verts"] == second["verts"]
    figures = first["figures"]
    assert len(figures) == first["placed"] and abs(first["lowest"]) < 0.002
    for x, y, z, height in figures:
        # On the street, in proportion; not on the building (5..15) nor on the bench (16..19,
        # 2..2.5), with the 0.45 m round the feet that must be level too.
        assert abs(z) < 0.002 and 1.5 <= height <= 2.0, (x, y, z, height)
        assert not (4.55 < x < 15.45 and 4.55 < y < 15.45), (x, y)
        assert not (15.55 < x < 19.45 and 1.55 < y < 2.95), (x, y)
    assert all(
        (ax - bx) ** 2 + (ay - by) ** 2 >= 0.55**2
        for i, (ax, ay, _, _) in enumerate(figures)
        for bx, by, _, _ in figures[i + 1 :]
    )
    # Nobody within 20 m of a camera standing at (2, 18).
    assert framed["figures"] and all(
        (x - 2) ** 2 + (y - 18) ** 2 >= 20**2 for x, y, _, _ in framed["figures"]
    )
