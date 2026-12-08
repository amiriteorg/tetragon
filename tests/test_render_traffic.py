"""Traffic (RenderOptions.traffic): the option's limits, and in Blender, cars and cyclists in
their lanes, spaced, on the road, heading along the lane, none under a building, the same for
the same seed, and car lights that glow at dusk."""

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.rendering import RenderOptions, TrafficLane, find_blender


def test_a_lane_needs_a_kind_a_line_and_a_sane_density():
    lane = TrafficLane(kind="car", points_m=[(0, 0), (100, 0)])
    assert lane.per_100_m == 2.0
    options = RenderOptions(traffic=[lane, TrafficLane(kind="bike", points_m=[(0, 5), (50, 5)])])
    assert [t["kind"] for t in options.model_dump(mode="json")["traffic"]] == ["car", "bike"]
    with pytest.raises(ValidationError):
        TrafficLane(kind="bus", points_m=[(0, 0), (100, 0)])
    with pytest.raises(ValidationError):
        TrafficLane(kind="car", points_m=[(0, 0)])
    with pytest.raises(ValidationError):
        TrafficLane(kind="car", points_m=[(0, 0), (100, 0)], per_100_m=0)


def test_cars_and_cyclists_keep_their_lanes_in_blender(tmp_path):
    """A road 120 x 20 m at street level, a building over it from x 50 to 70. A car lane at
    y 2 heading +x and a bike lane at y 8 heading -x, each 100 m: 5 cars at least 8 m apart
    and 12 cyclists at least 3 m apart, less any that would stand under the building; each
    within 0.3 m of its lane, on the road, heading along the lane. Cars are 1.3 to 1.65 m tall
    and bikes and riders 1.5 to 2 m, their wheels on the road. The same seed gives the same
    traffic; at dusk the head-lights glow; none comes within 18 m of the camera."""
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
for run, lights, camera in ((0, 0.0, None), (1, 0.0, None), (2, 0.8, None), (3, 0.0, (20.0, 2.0, 1.6))):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for mat in list(bpy.data.materials):
        bpy.data.materials.remove(mat)
    scene = bpy.context.scene
    cad = bpy.data.collections.new("cad")
    context = bpy.data.collections.new("context")
    scene.collection.children.link(cad)
    scene.collection.children.link(context)
    box("road", -10, -5, -0.2, 110, 15, 0, context)
    building = box("building", 50, -5, 5, 70, 15, 20, cad)
    layout = [
        dict(kind="car", points_m=[[0, 2], [100, 2]], per_100_m=5.0, seed=1),
        dict(kind="bike", points_m=[[100, 8], [0, 8]], per_100_m=12.0, seed=2),
    ]
    counts = w.build_traffic(
        layout, 0.0, context, 3, lights_on=lights, blockers={{building.name}}, camera=camera
    )
    lanes = {{}}
    for obj in context.objects:
        if obj.name.startswith(("Illustrative cars", "Illustrative cyclists")):
            spots = list(obj["TetragonVehicleSpots"])
            zs = [v.co.z for v in obj.data.vertices]
            lanes["car" if "cars" in obj.name else "bike"] = dict(
                spots=[spots[i : i + 4] for i in range(0, len(spots), 4)],
                lowest=min(zs), highest=max(zs), verts=[tuple(v.co) for v in obj.data.vertices],
            )
    head = bpy.data.materials["Illustrative car head-light"].node_tree.nodes["Principled BSDF"]
    out.append(dict(counts=counts, lanes=lanes, glow=head.inputs["Emission Strength"].default_value))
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
    first, second, dusk, framed = json.loads(line[6:])
    assert first["lanes"]["car"]["verts"] == second["lanes"]["car"]["verts"]
    assert first["lanes"]["bike"]["verts"] == second["lanes"]["bike"]["verts"]
    cars, bikes = first["lanes"]["car"]["spots"], first["lanes"]["bike"]["spots"]
    # Those that fell under the building were left out; the rest are there.
    assert 2 <= len(cars) == first["counts"]["car"] <= 5
    assert 6 <= len(bikes) == first["counts"]["bike"] <= 12
    for spots, lane_y, heading, gap in ((cars, 2.0, 0.0, 8.0), (bikes, 8.0, 3.14159, 3.0)):
        xs = sorted(x for x, *_ in spots)
        assert all(b - a >= gap - 1e-6 for a, b in zip(xs, xs[1:], strict=False)), xs
        for x, y, z, h in spots:
            assert abs(y - lane_y) <= 0.3 and abs(z) < 1e-3, (x, y, z)
            assert not 49.55 < x < 70.45, x  # not under the building
            assert abs((h - heading + 3.14159) % 6.28318 - 3.14159) < 0.05, h
    car, bike = first["lanes"]["car"], first["lanes"]["bike"]
    assert abs(car["lowest"]) < 0.01 and 1.3 <= car["highest"] <= 1.65
    assert abs(bike["lowest"]) < 0.01 and 1.5 <= bike["highest"] <= 2.0
    assert first["glow"] == 0 and dusk["glow"] > 0
    # A camera standing in the car lane at x 20: no car or bike within 18 m of it.
    near = [
        (x, y)
        for lane in framed["lanes"].values()
        for x, y, _, _ in lane["spots"]
        if (x - 20) ** 2 + (y - 2) ** 2 < 18**2
    ]
    assert framed["lanes"] and near == []
