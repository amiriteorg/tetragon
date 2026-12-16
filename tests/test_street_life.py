"""Street life (RenderOptions.street_life, tetragon.street_life): on by default for photoreal
street and courtyard renders; parked cars along the parking lanes, moving traffic keeping right,
passers-by, trees, furniture; none in a sight line to a balcony or framed element, in the
camera's near field, in a junction or against the facade; seeded. In Blender, the balconies'
visibility is the same with and without it, and what would hide one is left out."""

import json
import math
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from tetragon import street_life
from tetragon.rendering import (
    CourtyardProp,
    Crowd,
    RenderOptions,
    StreetFront,
    TrafficLane,
    Tree,
    find_blender,
    render,
    street_layout,
    street_section,
    street_separators,
)
from tetragon.storage import Workspace, atomic_json

# A synthetic corner block, 18 x 34 m: a narrower street with parking both sides along x = 0
# (the street to -x) and a wider one with cycle tracks along y = 0 (the street to -y).
WEST = dict(line_m=[(0, 34), (0, 0)], side="right", pavement_m=3.2, setts_m=0.4, parking_m=2,
            carriageway_m=6, extend_m=80)  # fmt: skip
SOUTH = dict(line_m=[(0, 0), (18, 0)], side="right", pavement_m=3.6, setts_m=0.4,
             cycle_track_m=2.2, parking_m=2, carriageway_m=7, extend_m=80)  # fmt: skip
CAMERA = dict(camera_location_m=(-20.0, 14.0, 1.65), camera_target_m=(-10.0, 14.5, 5.4))


def cuboid(eid, x0, y0, z0, x1, y1, z1, role="metal"):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    f = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    f += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    return dict(element_id=eid, role=role, vertices=v, triangles=f)


def block():
    """The block and its balconies: three stacks of four on the west street, two on the
    south, each 2.4 m wide and 1.2 m deep from 3 m up."""
    meshes = [cuboid("block", 0, 0, 0, 18, 34, 15, role="brick")]
    balconies = []
    stacks = [("w", (0, y), 90.0) for y in (8, 16, 26)] + [("s", (x, 0), 180.0) for x in (6, 13)]
    for k, (side, (x, y), rotation) in enumerate(stacks):
        for level, z in enumerate((3, 6, 9, 12)):
            bid = f"{side}{k}{level}"
            balconies.append(dict(id=bid, origin_m=[x, y, z], rotation_deg=rotation,
                                  width_m=2.4, projection_m=1.2, deck_elevation_m=z,
                                  railing_height_m=1.1))  # fmt: skip
            box = (-1.2, y - 1.2, z, 0, y + 1.2, z + 1.1) if side == "w" else (
                x - 1.2, -1.2, z, x + 1.2, 0, z + 1.1)  # fmt: skip
            meshes.append(cuboid(bid, *box))
    return dict(project_id="probe", project_revision=1, balconies=balconies, meshes=meshes)


def options(**extra):
    base = dict(
        view="street", context="street", photoreal=True, street_fronts=[WEST, SOUTH],
        street_life="auto",
    )  # fmt: skip
    return RenderOptions(**{**base, **extra})


def frame(front):
    (ax, ay), (bx, by) = front["line_m"]
    length = math.hypot(bx - ax, by - ay)
    t = ((bx - ax) / length, (by - ay) / length)
    n = (t[1], -t[0]) if front["side"] == "right" else (-t[1], t[0])
    return (ax, ay), t, n


def coords(front, p):
    o, t, n = frame(front)
    return (p[0] - o[0]) * t[0] + (p[1] - o[1]) * t[1], (p[0] - o[0]) * n[0] + (p[1] - o[1]) * n[1]


def owner(p):
    """The front a point's street life belongs to: the side of the corner's mitre it lies on."""
    keep = street_separators([StreetFront(**WEST), StreetFront(**SOUTH)])
    inside = [all(a * p[0] + b * p[1] + c >= -1e-6 for a, b, c in k) for k in keep]
    assert inside.count(True) == 1, p
    return WEST if inside[0] else SOUTH


def section(front):
    return street_section(StreetFront(**front))[1]


def test_street_life_is_on_by_default_without_people_or_cars():
    """The owner's review, 2026-12-11: the generated people and cars let a sales render down. The
    default lays the trees and furniture only; "auto" asks for the cars and people too."""
    assert RenderOptions().street_life == "fixtures"
    assert RenderOptions(street_life="off").street_life == "off"
    assert RenderOptions(street_life="auto").street_life == "auto"
    with pytest.raises(ValidationError):
        RenderOptions(street_life="always")


def test_fixtures_street_life_is_auto_without_vehicles_or_people():
    model = block()
    auto = street_life.plan(options(), model)
    fixtures = street_life.plan(options(street_life="fixtures"), model)
    assert fixtures["mode"] == "fixtures"
    assert fixtures["parked"] == fixtures["traffic"] == fixtures["crowds"] == []
    assert auto["parked"] and auto["traffic"] and auto["crowds"]
    for kind in ("trees", "props", "pieces"):
        assert fixtures[kind] and fixtures[kind] == auto[kind], kind
    court = RenderOptions(view="garden", context="courtyard", photoreal=True)
    assert street_life.plan(court, model)["props"]  # bikes in racks, bins, planters


def test_street_density_scales_the_moving_life_only_and_only_for_auto():
    """street_density: a quiet street (0.3) and a busy one (2) lay the same lanes and crowd
    areas with their moving cars, cyclists and passers-by at that many times the density;
    parked cars and fixtures stay; refused where street_life lays no moving life."""
    model = block()
    usual = street_life.plan(options(), model)
    for factor in (0.3, 2.0):
        scaled = street_life.plan(options(street_density=factor), model)
        assert [t["points_m"] for t in scaled["traffic"]] == [
            t["points_m"] for t in usual["traffic"]
        ]
        for a, b in zip(scaled["traffic"], usual["traffic"], strict=True):
            assert a["per_100_m"] == pytest.approx(b["per_100_m"] * factor)
        for a, b in zip(scaled["crowds"], usual["crowds"], strict=True):
            assert a["points_m"] == b["points_m"]
            assert a["per_100_m2"] == pytest.approx(b["per_100_m2"] * factor, abs=1e-3)
        for kind in ("parked", "trees", "props"):
            assert scaled[kind] == usual[kind], kind
    with pytest.raises(ValidationError, match="street_density sets how busy"):
        RenderOptions(street_density=2.0)  # "fixtures", the default
    with pytest.raises(ValidationError):
        options(street_density=5)


def test_only_photoreal_streets_and_courtyards_come_alive():
    model = block()
    assert street_life.plan(options(photoreal=False), model) == {}
    assert street_life.plan(options(street_life="off"), model) == {}
    assert street_life.plan(RenderOptions(context="street", photoreal=True), model) == {}
    assert street_life.plan(RenderOptions(context="garden", photoreal=True), model) == {}
    life = street_life.plan(options(), model)
    assert life["mode"] == "auto" and life["near_m"] == street_life.NEAR_M
    for kind in ("parked", "traffic", "crowds", "trees", "props", "pieces"):
        assert life[kind], kind
    for record, model_ in (
        ("parked", TrafficLane),
        ("traffic", TrafficLane),
        ("crowds", Crowd),
        ("trees", Tree),
        ("props", CourtyardProp),
    ):
        for item in life[record]:
            model_.model_validate(item)  # each a valid record of its kind


def test_parked_cars_line_both_parking_lanes_keep_right_and_stop_short_of_the_junction():
    life = street_life.plan(options(), block())
    for front in (WEST, SOUTH):
        inner, outer = section(front)
        lanes = [lane for lane in life["parked"] if owner(lane["points_m"][0]) is front]
        assert lanes
        sides = {}
        _, t, n = frame(front)
        for lane in lanes:
            assert lane["parked"] and lane["per_100_m"] == street_life.PARKED_PER_100_M
            (s0, d0), (s1, d1) = (coords(front, p) for p in lane["points_m"])
            assert abs(d0 - d1) < 1e-6
            near = abs(d0 - (inner + 1)) < 1e-6
            assert near or abs(d0 - (outer - 1)) < 1e-6, d0
            # Right-hand traffic: the near side's cars head with the near kerb on their right.
            ahead = s1 > s0
            right = (t[1], -t[0]) if ahead else (-t[1], t[0])
            kerb_on_right = (right[0] * n[0] + right[1] * n[1] < 0) == near
            assert kerb_on_right, lane
            sides.setdefault(near, 0.0)
            sides[near] += abs(s1 - s0)
        # Both sides parked along most of the street outside the junction.
        assert sides[True] > 60 and sides[False] > 60, sides
    # No parked car within 10 m of the crossing street's carriageway (its asphalt from inner to
    # outer, measured out from its facade line).
    for lane in life["parked"]:
        here = owner(lane["points_m"][0])
        other = SOUTH if here is WEST else WEST
        inner, outer = section(other)
        for p in lane["points_m"]:
            d = coords(other, p)[1]
            assert (
                d <= inner - street_life.PARKED_JUNCTION_M + 1e-6
                or d >= outer + street_life.PARKED_JUNCTION_M - 1e-6
            ), (lane, d)


def test_traffic_keeps_right_and_cyclists_ride_the_cycle_tracks():
    life = street_life.plan(options(), block())
    cars = [lane for lane in life["traffic"] if lane["kind"] == "car"]
    bikes = [lane for lane in life["traffic"] if lane["kind"] == "bike"]
    assert cars and bikes and all(not lane.get("parked") for lane in life["traffic"])
    assert all(lane["per_100_m"] <= 3 for lane in life["traffic"])  # sparse
    inner, outer = section(SOUTH)
    track = 3.6 + 0.15 + 2.2 / 2
    south_bikes = {
        round(coords(SOUTH, lane["points_m"][0])[1], 3)
        for lane in bikes
        if owner(lane["points_m"][0]) is SOUTH
    }
    assert south_bikes == {round(track, 3), round(outer + 0.3 + 1.1, 3)}
    for lane in cars:
        front = owner(lane["points_m"][0])
        _, t, n = frame(front)
        inner, outer = section(front)
        (s0, d), (s1, _) = (coords(front, p) for p in lane["points_m"])
        middle = (inner + outer) / 2
        # The half nearer the facade carries the traffic keeping that kerb on its right.
        right = (t[1], -t[0]) if s1 > s0 else (-t[1], t[0])
        assert (right[0] * n[0] + right[1] * n[1] < 0) == (d < middle), lane


def _items(life):
    """Every placed thing as (x, y, radius, bottom, top) cylinders over the ground (0 here)."""
    out = []
    for tree in life["trees"]:
        x, y = tree["position_m"]
        h, c = tree["height_m"], tree["crown_radius_m"]
        out += [("tree", x, y, 0.35, 0, h), ("tree", x, y, c, 0.35 * h, h)]
    for lane in life["parked"] + life["traffic"]:
        (ax, ay), (bx, by) = lane["points_m"]
        steps = max(1, int(math.hypot(bx - ax, by - ay) / 0.5))
        top = 2.6 if lane["kind"] == "mixed" else 2.0 if lane["kind"] == "bike" else 1.6
        for k in range(steps + 1):
            out.append(
                ("vehicle", ax + (bx - ax) * k / steps, ay + (by - ay) * k / steps, 0.6, -0.12, top)
            )
    for crowd in life["crowds"]:
        (ax, ay), (bx, by), (cx, cy), _ = crowd["points_m"]
        for i in range(11):
            for j in range(4):
                u, v = i / 10, j / 3
                x = ax + (bx - ax) * u + (cx - bx) * v
                y = ay + (by - ay) * u + (cy - by) * v
                out.append(("person", x, y, 0.3, 0, 1.9))
    for prop in life["props"]:
        out.append(("prop", *prop["position_m"], 0.15, 0, 1.0))
    return out


def test_nothing_stands_in_a_sight_line_to_a_balcony_or_in_the_near_field():
    """A brute-force check, independent of the planner's: 400 points along each sight line from
    the camera to a 3 x 3 x 3 grid in each balcony facing it; none falls inside anything."""
    model = block()
    life = street_life.plan(options(**CAMERA), model)
    camera = CAMERA["camera_location_m"]
    boxes = street_life.element_boxes(model, [b["id"] for b in model["balconies"]])
    lines = []
    for b in model["balconies"]:
        r = math.radians(b["rotation_deg"])
        x0, y0, z0, x1, y1, z1 = boxes[b["id"]]
        if (camera[0] - (x0 + x1) / 2) * -math.sin(r) + (camera[1] - (y0 + y1) / 2) * math.cos(
            r
        ) <= 0:
            continue  # facing away
        for fx in (0.05, 0.5, 0.95):
            for fy in (0.05, 0.5, 0.95):
                for fz in (0.05, 0.5, 0.95):
                    lines.append((x0 + fx * (x1 - x0), y0 + fy * (y1 - y0), z0 + fz * (z1 - z0)))
    assert len(lines) == 12 * 27  # the west stacks face the camera, the south ones do not
    items = _items(life)
    assert len(items) > 200
    for kind, x, y, radius, bottom, top in items:
        assert math.dist((x, y), camera[:2]) >= street_life.NEAR_M[kind] - 1e-6, (kind, x, y)
        for p in lines:
            if not (
                min(camera[0], p[0]) - radius < x < max(camera[0], p[0]) + radius
                and min(camera[1], p[1]) - radius < y < max(camera[1], p[1]) + radius
            ):
                continue  # nowhere near this line
            for k in range(1, 400):
                s = k / 400
                px, py, pz = (camera[i] + (p[i] - camera[i]) * s for i in range(3))
                if (px - x) ** 2 + (py - y) ** 2 < radius**2 and bottom < pz < top:
                    raise AssertionError(f"{kind} at {x:.2f}, {y:.2f} hides a balcony from {p}")


def test_trees_stand_in_bulb_outs_clear_of_facades_and_balconies():
    model = block()
    life = street_life.plan(options(), model)
    boxes = street_life.element_boxes(model, [b["id"] for b in model["balconies"]])
    pieces = life["pieces"]
    assert pieces and all(p["role"] == "setts" and p["top_m"] == 0 for p in pieces)
    for tree in life["trees"]:
        x, y = tree["position_m"]
        front = owner((x, y))
        s, d = coords(front, (x, y))
        crown = tree["crown_radius_m"]
        assert 1.8 <= crown and 6.5 <= tree["height_m"] <= 13
        near_facade = d if d < 10 else None
        if near_facade is not None:
            assert d - crown >= street_life.FACADE_CLEAR_M - 1e-6
        for x0, y0, _, x1, y1, _ in boxes.values():
            gap = math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1))
            assert gap - crown >= street_life.BALCONY_CLEAR_M - 1e-6, (tree, gap)
        # Its bulb-out under it: a piece whose polygon holds it.
        assert any(
            min(p[0] for p in q["polygon"]) <= x <= max(p[0] for p in q["polygon"])
            and min(p[1] for p in q["polygon"]) <= y <= max(p[1] for p in q["polygon"])
            for q in pieces
        ), tree
    # No parked lane runs through a bulb-out.
    for q in pieces:
        xs, ys = [p[0] for p in q["polygon"]], [p[1] for p in q["polygon"]]
        for lane in life["parked"]:
            (ax, ay), (bx, by) = lane["points_m"]
            for k in range(101):
                px, py = ax + (bx - ax) * k / 100, ay + (by - ay) * k / 100
                assert not (min(xs) < px < max(xs) and min(ys) < py < max(ys)), (q, lane)


def test_the_same_seed_lays_the_same_street_another_seed_another():
    model = block()
    first = street_life.plan(options(seed=5, **CAMERA), model)
    assert first == street_life.plan(options(seed=5, **CAMERA), model)
    other = street_life.plan(options(seed=6, **CAMERA), model)
    assert other != first
    assert json.loads(json.dumps(first)) == first  # plain JSON for the worker


def test_courtyard_life_keeps_off_the_balconies_footprints():
    model = block()
    life = street_life.plan(RenderOptions(context="courtyard", photoreal=True), model)
    assert life["context"] == "courtyard"
    kinds = {p["kind"] for p in life["props"]}
    assert {"bike_rack", "trash_can", "planter"} <= kinds
    boxes = street_life.element_boxes(model, [b["id"] for b in model["balconies"]])
    for prop in life["props"] + life["trees"]:
        x, y = prop["position_m"]
        for x0, y0, _, x1, y1, _ in boxes.values():
            assert not (x0 - 0.5 < x < x1 + 0.5 and y0 - 0.5 < y < y1 + 0.5), prop
    assert not life["parked"] and not life["traffic"] and not life["pieces"]


def test_a_photoreal_street_render_hands_blender_its_street_life(tmp_path, project):
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", {**block(), "project_id": project.id, "project_revision": 0}
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    requests = []

    def blender(args, **kwargs):
        requests.append(json.loads((Path(kwargs["cwd"]) / "request.json").read_text()))
        return subprocess.CompletedProcess(args, 1)

    for opts in (
        dict(context="street", street_fronts=[WEST, SOUTH], photoreal=True),
        dict(context="street", street_fronts=[WEST, SOUTH], photoreal=True, street_life="off"),
        dict(context="street", street_fronts=[WEST, SOUTH]),
    ):
        with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
            with patch("tetragon.rendering.subprocess.run", side_effect=blender):
                with pytest.raises(RuntimeError, match="no render published"):
                    render(ws, project.id, source.name, opts)
    default, off, plain = requests
    streets = json.loads(json.dumps(street_layout([WEST, SOUTH])))
    life = default["street_life_layout"]
    assert life["mode"] == "fixtures" and "pieces" not in life
    assert life["trees"] and not life["parked"] and not life["crowds"]
    bulb_outs = default["street_layout"][len(streets) :]
    assert default["street_layout"][: len(streets)] == streets and bulb_outs
    assert off["street_life_layout"] == {} and off["street_layout"] == streets
    assert plain["street_life_layout"] == {}


def _worker_case(directory, life_extra=None, camera=CAMERA, **extra):
    model = block()
    opts = options(width=320, height=240, samples=8, device="cpu", keep_scene=False,
                   gates="off", frame_element_ids=[b["id"] for b in model["balconies"]],
                   camera_lens_mm=20.0, **camera, **extra)  # fmt: skip
    life = street_life.plan(opts, model)
    for key, items in (life_extra or {}).items():
        life[key] = life[key] + items
    directory.mkdir()
    (directory / "mesh.json").write_text(json.dumps(model))
    request = {
        **opts.model_dump(mode="json"),
        "north_angle_deg": 0,
        "sun_position": None,
        "exposure_meter": None,
        "assets": None,
        "photoreal_lib": None,
        "balcony_layout": [],
        "street_layout": street_layout([WEST, SOUTH]) + life.pop("pieces"),
        "street_life_layout": life,
    }
    (directory / "request.json").write_text(json.dumps(request))
    return life


def test_street_life_in_blender_never_costs_a_balcony_its_view(tmp_path):
    """The block's street life built by the worker: parked cars in their lanes, people, trees,
    furniture. Added on purpose, a tree straight between the camera and a balcony stack and a
    bin a metre from the camera: both left out of the view, and every balcony's visible share is
    the same with the street life as without. Built twice, the parked cars stand where they
    stood."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    blocker = dict(
        position_m=[-6.0, 16.0], height_m=10.0, crown_radius_m=3.0, species="linden", seed=1
    )
    near = dict(kind="trash_can", position_m=[-19.0, 13.5], rotation_deg=0)
    for name in ("a", "b"):
        life = _worker_case(tmp_path / name, dict(trees=[blocker], props=[near]))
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
for case in ("a", "b"):
    w.main(Path({str(tmp_path)!r}) / case)
    result = json.loads((Path({str(tmp_path)!r}) / case / "result.json").read_text())
    parked = {{}}
    for obj in bpy.data.objects:
        if obj.name.startswith("Illustrative parked cars"):
            spots = list(obj["TetragonVehicleSpots"])
            parked[obj.name] = [spots[i:i + 4] for i in range(0, len(spots), 4)]
    out[case] = dict(life=result["street_life"], parked=parked)
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.cameras, bpy.data.worlds,
                       bpy.data.lights):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-3000:]
    out = json.loads(next(x for x in run.stdout.splitlines() if x.startswith("RESULT"))[6:])
    first, second = out["a"], out["b"]
    record = first["life"]
    assert record["parked_cars"] + record["parked_vans"] >= 10
    assert record["people"] > 0 and record["trees"] >= 1 and record["props"] >= 1
    assert record["balcony_visibility"] == record["balcony_visibility_without"]
    west = {k: v for k, v in record["balcony_visibility"].items() if k.startswith("w")}
    assert len(west) == 12 and min(west.values()) > 0.5
    left_out = record["left_out"]
    assert "tree at -6.0, 16.0 (view)" in left_out, left_out
    assert "trash_can at -19.0, 13.5 (near)" in left_out, left_out
    # Parked cars stand on their lanes, heading along them, nose to tail, the same each time.
    lanes = list(life["parked"])
    assert first["parked"] == second["parked"] and first["parked"]
    for spots in first["parked"].values():
        lane = min(
            lanes,
            key=lambda lane: min(math.dist(lane["points_m"][0], s[:2]) for s in spots),
        )
        (ax, ay), (bx, by) = lane["points_m"]
        length = math.hypot(bx - ax, by - ay)
        heading = math.atan2(by - ay, bx - ax)
        along = []
        for x, y, _z, h in spots:
            off = abs((x - ax) * (by - ay) - (y - ay) * (bx - ax)) / length
            assert off <= 0.1, (x, y, lane)
            assert abs((h - heading + math.pi) % (2 * math.pi) - math.pi) < 0.05
            along.append(((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / length)
        along.sort()
        assert all(b - a >= 3.5 for a, b in zip(along, along[1:], strict=False)), along


def test_what_one_camera_cannot_see_is_not_built():
    """With an explicit camera, no tree or prop more than 12 m behind it, more than 80 m away
    or more than 25 degrees past its frame's sides; a series (cull off) gets them all."""
    model = block()
    opts = options(camera_lens_mm=20.0, **CAMERA)
    seen = street_life.plan(opts, model)
    every = street_life.plan(opts, model, cull=False)
    assert seen["culled"] > 0 and every["culled"] == 0
    assert len(seen["trees"]) + len(seen["props"]) + seen["culled"] == len(every["trees"]) + len(
        every["props"]
    )
    (cx, cy, _), (tx, ty, _) = CAMERA["camera_location_m"], CAMERA["camera_target_m"]
    norm = math.hypot(tx - cx, ty - cy)
    fx, fy = (tx - cx) / norm, (ty - cy) / norm
    half = math.degrees(math.atan(18 / 20.0))
    for item in seen["trees"] + seen["props"]:
        dx, dy = item["position_m"][0] - cx, item["position_m"][1] - cy
        ahead = dx * fx + dy * fy
        assert math.hypot(dx, dy) <= 80 and ahead >= -12, item
        if ahead > 0:
            assert math.degrees(math.atan2(abs(dx * fy - dy * fx), ahead)) <= half + 25, item
    # Vehicles, people and the bulb-outs are not culled.
    for kind in ("parked", "traffic", "crowds", "pieces"):
        assert seen[kind] == every[kind], kind


def test_each_side_of_a_street_is_planted_with_one_species():
    life = street_life.plan(options(), block())
    sides = {}
    for tree in life["trees"]:
        front = owner(tree["position_m"])
        near = coords(front, tree["position_m"])[1] < sum(section(front)) / 2
        sides.setdefault((id(front), near), set()).add(tree["species"])
    assert len(sides) >= 3 and all(len(kinds) == 1 for kinds in sides.values()), sides


def test_street_density_lays_as_many_passers_by_as_it_asks_for_in_blender(tmp_path):
    """The worker builds the passers-by street_density asks for: the pavements' 16 stretches
    (about 58 m2 each, under one figure apiece) add up to their area times the density, so 2
    lays about twice 1's. Rounded stretch by stretch, every one took a figure: 1 laid 15 of
    its 8.8 and 2 no more than 1."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    asked = {}
    for name, factor in (("one", 1.0), ("two", 2.0)):
        life = _worker_case(tmp_path / name, street_density=factor)
        area = 0.0
        for crowd in life["crowds"]:
            p = crowd["points_m"]
            area += abs(sum(ax * by - bx * ay for (ax, ay), (bx, by)
                            in zip(p, p[1:] + p[:1], strict=True))) / 2  # fmt: skip
        asked[name] = area * crowd["per_100_m2"] / 100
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
for case in ("one", "two"):
    w.main(Path({str(tmp_path)!r}) / case)
    out[case] = json.loads((Path({str(tmp_path)!r}) / case / "result.json").read_text())["street_life"]["people"]
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.cameras, bpy.data.worlds,
                       bpy.data.lights):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-3000:]
    people = json.loads(next(x for x in run.stdout.splitlines() if x.startswith("RESULT"))[6:])
    for name in ("one", "two"):
        assert abs(people[name] - asked[name]) <= 1, (people, asked)
    assert people["two"] >= 1.8 * people["one"], people
