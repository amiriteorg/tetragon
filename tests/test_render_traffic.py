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
    traffic; at dusk the head-lights glow; none comes within 25 m of the camera."""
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
    # A camera standing in the car lane at x 20: no car or bike within 25 m of it.
    near = [
        (x, y)
        for lane in framed["lanes"].values()
        for x, y, _, _ in lane["spots"]
        if (x - 20) ** 2 + (y - 2) ** 2 < 25**2
    ]
    assert framed["lanes"] and near == []


def test_a_mixed_lane_brings_vans_and_a_bus():
    lane = TrafficLane(kind="mixed", points_m=[(0, 0), (120, 0)], per_100_m=6)
    options = RenderOptions(traffic=[lane])
    assert options.model_dump(mode="json")["traffic"][0]["kind"] == "mixed"


PROBE = """
import importlib.util, json, re, time
import bpy
import numpy as np
spec = importlib.util.spec_from_file_location("w", {worker!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

def reset():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for mat in list(bpy.data.materials):
        bpy.data.materials.remove(mat)
    for col in list(bpy.data.collections):
        bpy.data.collections.remove(col)
    context = bpy.data.collections.new("context")
    bpy.context.scene.collection.children.link(context)
    return context

def road(context, x0, x1, y0, y1):
    v = [(x, y, z) for z in (-0.2, 0) for y in (y0, y1) for x in (x0, x1)]
    f = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    mesh = bpy.data.meshes.new("road")
    mesh.from_pydata(v, [], f)
    context.objects.link(bpy.data.objects.new("road", mesh))

def vertices(obj):
    co = np.empty(len(obj.data.vertices) * 3)
    obj.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)

def lane(obj):
    # Each vehicle's lowest and highest point over its spot (the lanes run along x), the
    # faces of each material, the modifier and the creases.
    co = vertices(obj)
    spots = np.array(obj["TetragonVehicleSpots"]).reshape(-1, 4)
    bodies = obj["TetragonVehicleBodies"].split()
    reach = {{"bus": 6.3, "bike": 0.9, "cargo": 0.9}}
    vehicles = []
    for (x, y, z, h), body in zip(spots, bodies):
        near = co[np.abs(co[:, 0] - x) < reach.get(body, 2.9)]
        vehicles.append(dict(body=body, x=x, y=y, heading=h, lowest=near[:, 2].min() - z,
                             highest=near[:, 2].max() - z))
    index = np.empty(len(obj.data.polygons), dtype=np.int32)
    obj.data.polygons.foreach_get("material_index", index)
    names = [re.sub(r"\\.\\d+$", "", m.name) for m in obj.data.materials]
    faces = {{}}
    for i, n in zip(*np.unique(index, return_counts=True)):
        faces[names[i]] = faces.get(names[i], 0) + int(n)
    crease = np.zeros(len(obj.data.edges), dtype=np.float32)
    if "crease_edge" in obj.data.attributes:
        obj.data.attributes["crease_edge"].data.foreach_get("value", crease)
    smooth = [m for m in obj.modifiers if m.type == "SUBSURF"]
    return dict(
        vehicles=vehicles,
        faces=faces,
        creased=int((crease > 0).sum()),
        crease_max=float(crease.max()),
        subsurf=[dict(render=m.render_levels, viewport=m.levels, creases=m.use_creases)
                 for m in smooth],
        checksum=float(np.round(co, 4).sum()),
    )

out = {{}}
{body}
print("RESULT" + json.dumps(out))
"""


def _probe(tmp_path, body):
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(PROBE.format(worker=str(worker), body=body))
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
    return json.loads(line[6:])


def test_cars_and_bikes_are_modelled_in_detail_in_blender(tmp_path):
    """40 cars and 40 bikes on 400 m lanes build in a few seconds. Each car is a subdivision
    surface whose panel and trim lines are creased: hatchbacks, saloons, estates and
    crossovers, each 1.3 to 1.65 m tall with its tyres on the road, two number plates (white
    in a red border), alloy rims, brake discs, glass over a cabin, and running lights. Each
    bike and rider is 1.5 to 2 m tall, on the road."""
    out = _probe(
        tmp_path,
        """
context = reset()
road(context, -10, 410, -10, 20)
layout = [
    dict(kind="car", points_m=[[0, 2], [400, 2]], per_100_m=10.0, seed=1),
    dict(kind="bike", points_m=[[400, 8], [0, 8]], per_100_m=10.0, seed=2),
]
start = time.perf_counter()
out["counts"] = w.build_traffic(layout, 0.0, context, 3)
out["seconds"] = time.perf_counter() - start
for obj in context.objects:
    if obj.name.startswith("Illustrative cars"):
        out["cars"] = lane(obj)
    elif obj.name.startswith("Illustrative cyclists"):
        out["bikes"] = lane(obj)
""",
    )
    assert out["seconds"] < 10, out["seconds"]
    cars, bikes = out["cars"], out["bikes"]
    assert out["counts"]["car"] == len(cars["vehicles"]) >= 30
    assert out["counts"]["bike"] == len(bikes["vehicles"]) == 40
    for lane in (cars, bikes):
        assert lane["subsurf"] == [dict(render=1, viewport=0, creases=True)]
        assert lane["creased"] > 1000 and lane["crease_max"] <= 1.0
    assert {v["body"] for v in cars["vehicles"]} == {"hatch", "saloon", "estate", "crossover"}
    for car in cars["vehicles"]:
        assert abs(car["lowest"]) < 0.01 and 1.3 <= car["highest"] <= 1.65, car
    n = len(cars["vehicles"])
    faces = cars["faces"]
    # Two plates a car, each a white face in a red border: six faces apiece.
    assert faces["Illustrative number plate"] == faces["Illustrative number plate border"] == 12 * n
    for part in ("car glass", "car tyre", "brake disc", "car cabin", "car running light"):
        assert faces[f"Illustrative {part}"] >= n, part
    assert faces.get("Illustrative car rim", 0) + faces.get("Illustrative dark rim", 0) >= 40 * n
    for bike in bikes["vehicles"]:
        assert bike["body"] in ("bike", "cargo")
        assert abs(bike["lowest"]) < 0.01 and 1.5 <= bike["highest"] <= 2.0, bike
    assert bikes["faces"]["Illustrative car tyre"] > 0 and bikes["faces"]["Illustrative car rim"]


def test_a_mixed_lane_has_vans_and_one_bus_in_blender(tmp_path):
    """A mixed lane of 200 m has one city bus, 11 m clear of the rest, and vans among its
    cars, all at least 8 m apart; a mixed lane of 60 m has no bus. Cars are 1.3 to 1.65 m
    tall, vans 1.9 to 2.6 m and the bus 2.9 to 3.4 m, each on its wheels and heading along its
    lane. The same seed gives the same traffic, and the counts include vans and buses."""
    out = _probe(
        tmp_path,
        """
for run in (0, 1):
    context = reset()
    road(context, -10, 210, -10, 10)
    layout = [
        dict(kind="mixed", points_m=[[0, 2], [200, 2]], per_100_m=10.0, seed=4),
        dict(kind="mixed", points_m=[[60, -3], [0, -3]], per_100_m=10.0, seed=5),
    ]
    out[f"counts{run}"] = w.build_traffic(layout, 0.0, context, 3)
    for obj in context.objects:
        if obj.name.startswith("Illustrative traffic"):
            out[f"{run}-{obj.name[-1]}"] = lane(obj)
""",
    )
    long, short = out["0-1"], out["0-2"]
    assert long["checksum"] == out["1-1"]["checksum"]
    assert short["checksum"] == out["1-2"]["checksum"]
    bodies = [v["body"] for v in long["vehicles"]]
    assert bodies.count("bus") == 1 and "van" in bodies
    assert "bus" not in [v["body"] for v in short["vehicles"]]
    tall = {"van": (1.9, 2.6), "bus": (2.9, 3.4)}
    for lane, heading in ((long, 0.0), (short, 3.14159)):
        assert lane["subsurf"] == [dict(render=1, viewport=0, creases=True)]
        for v in lane["vehicles"]:
            low, high = tall.get(v["body"], (1.3, 1.65))
            assert abs(v["lowest"]) < 0.01 and low <= v["highest"] <= high, v
            assert abs((v["heading"] - heading + 3.14159) % 6.28318 - 3.14159) < 0.05, v
        ordered = sorted(lane["vehicles"], key=lambda v: v["x"])
        for a, b in zip(ordered, ordered[1:], strict=False):
            gap = 11.0 if "bus" in (a["body"], b["body"]) else 8.0
            assert b["x"] - a["x"] >= gap - 1e-6, (a, b)
    every = [v["body"] for lane in (long, short) for v in lane["vehicles"]]
    assert out["counts0"] == {
        "car": len(every) - every.count("van") - every.count("bus"),
        "bike": 0,
        "van": every.count("van"),
        "bus": 1,
    }


def test_a_parked_lane_parks_cars_and_vans_not_bikes():
    lane = TrafficLane(kind="mixed", points_m=[(0, 0), (30, 0)], parked=True, per_100_m=13)
    assert lane.parked and not TrafficLane(kind="car", points_m=[(0, 0), (9, 0)]).parked
    with pytest.raises(ValidationError, match="bike racks"):
        TrafficLane(kind="bike", points_m=[(0, 0), (30, 0)], parked=True)


def test_parked_cars_stand_nose_to_tail_along_their_lane_in_blender(tmp_path):
    """A parked mixed lane of 100 m at y 2 heading -x, under a building from x 40 to 52, at
    dusk: cars and vans nose to tail (each at least its own length from the next, about 13 in
    100 m less the gaps and those under the building), within 0.06 m of the line, heading along
    it, on the road; no bus; unlit while a moving lane beside it is lit. The same seed parks
    them the same way."""
    out = _probe(
        tmp_path,
        """
for run in (0, 1):
    context = reset()
    road(context, -10, 110, -10, 10)
    v = [(x, y, z) for z in (5, 20) for y in (-10, 10) for x in (40, 52)]
    f = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    mesh = bpy.data.meshes.new("building")
    mesh.from_pydata(v, [], f)
    building = bpy.data.objects.new("building", mesh)
    context.objects.link(building)
    layout = [
        dict(kind="mixed", points_m=[[100, 2], [0, 2]], per_100_m=13.0, seed=7, parked=True),
        dict(kind="car", points_m=[[0, -2], [100, -2]], per_100_m=4.0, seed=8),
    ]
    out[f"counts{run}"] = w.build_traffic(
        layout, 0.0, context, 3, lights_on=0.8, blockers={"building"}
    )
    for obj in context.objects:
        if obj.name.startswith(("Illustrative parked cars", "Illustrative cars")):
            key = "parked" if "parked" in obj.name else "moving"
            out[f"{run}-{key}"] = lane(obj)
            heads = [m for m in obj.data.materials if m.name.startswith("Illustrative car head-light")]
            glow = heads[0].node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
            out[f"{run}-{key}-glow"] = glow.default_value
""",
    )
    parked = out["0-parked"]
    assert parked["checksum"] == out["1-parked"]["checksum"]
    assert out["0-parked-glow"] == 0 and out["0-moving-glow"] > 0
    cars = sorted(parked["vehicles"], key=lambda v: v["x"])
    assert 6 <= len(cars) <= 15 and "bus" not in [v["body"] for v in cars]
    for v in cars:
        assert abs(v["y"] - 2) <= 0.06 and not 39.5 < v["x"] < 52.5, v
        assert abs((v["heading"] - 3.14159 + 3.14159) % 6.28318 - 3.14159) < 0.05, v
        low, high = (1.9, 2.6) if v["body"] == "van" else (1.3, 1.65)
        assert abs(v["lowest"]) < 0.01 and low <= v["highest"] <= high, v
    for a, b in zip(cars, cars[1:], strict=False):
        assert b["x"] - a["x"] >= 3.9, (a, b)  # no two cars overlap
