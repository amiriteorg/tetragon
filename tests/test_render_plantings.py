"""Opt-in front gardens for street and courtyard renders: clipped hedges along polylines and
lawns inside polygons."""

import json
import math
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from tetragon.rendering import RenderOptions, find_blender, planting_layout, render
from tetragon.storage import Workspace, atomic_json

# A front garden in front of a facade along y = 0: a hedge 3 m out, returning to the wall at
# both ends round a 1.2 m gate, and the lawn behind it (an L, so the polygon is concave).
HEDGE = dict(kind="hedge", points_m=[(0, 0), (0, -3), (5, -3)], height_m=1.3, width_m=0.6)
# A forsythia in bloom (a front-garden hedge in spring): most of its foliage yellow flowers.
FORSYTHIA = {**HEDGE, "billow_m": 0.08, "flower_color": "#e8b90f", "flower_share": 0.8}
LAWN = dict(
    kind="lawn", points_m=[(0.3, -0.2), (0.3, -2.7), (8, -2.7), (8, -1.5), (4, -1.5), (4, -0.2)]
)


def _area(triangle):
    (ax, ay), (bx, by), (cx, cy) = triangle
    return ((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) / 2


def test_plantings_are_validated_opt_in_render_options():
    assert RenderOptions().plantings is None
    options = RenderOptions(context="courtyard", plantings=[HEDGE, LAWN])
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    assert RenderOptions(context="street", plantings=[HEDGE]).plantings[0].height_m == 1.3
    forsythia = RenderOptions(context="courtyard", plantings=[FORSYTHIA]).plantings[0]
    assert (forsythia.flower_color, forsythia.flower_share, forsythia.billow_m) == (
        "#e8b90f",
        0.8,
        0.08,
    )
    for invalid in (
        {"plantings": [HEDGE]},  # the studio context
        {"context": "garden", "plantings": [HEDGE]},  # the garden context has its own landscape
        {"context": "courtyard", "plantings": []},
        {"context": "courtyard", "plantings": [{**HEDGE, "kind": "tree"}]},
        {"context": "courtyard", "plantings": [{**HEDGE, "points_m": [(0, 0)]}]},
        {"context": "courtyard", "plantings": [{**HEDGE, "points_m": [(0, 0), (0, 0.05)]}]},
        {"context": "courtyard", "plantings": [{**HEDGE, "height_m": 0.1}]},
        {"context": "courtyard", "plantings": [{**HEDGE, "width_m": 5}]},
        {"context": "courtyard", "plantings": [{**LAWN, "points_m": [(0, 0), (4, 0)]}]},
        {"context": "courtyard", "plantings": [{**LAWN, "points_m": [(0, 0), (4, 0), (8, 0.01)]}]},
        {"context": "courtyard", "plantings": [{**HEDGE, "flowers": True}]},
        {"context": "courtyard", "plantings": [{**FORSYTHIA, "flower_color": None}]},
        {"context": "courtyard", "plantings": [{**FORSYTHIA, "flower_share": 0}]},
        {"context": "courtyard", "plantings": [{**FORSYTHIA, "flower_color": "yellow"}]},
        {"context": "courtyard", "plantings": [{**FORSYTHIA, "flower_share": 1.5}]},
        {"context": "courtyard", "plantings": [{**HEDGE, "billow_m": 0.5}]},
        {
            "context": "courtyard",
            "plantings": [{**LAWN, "flower_color": "#e8b90f", "flower_share": 1}],
        },
        {"context": "courtyard", "plantings": [{**LAWN, "billow_m": 0.1}]},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_a_hedge_is_one_leg_per_segment_closed_at_its_inner_corners():
    (hedge,) = planting_layout([HEDGE])
    assert (hedge["kind"], hedge["width_m"], hedge["height_m"]) == ("hedge", 0.6, 1.3)
    assert (hedge["billow_m"], hedge["flower_color"], hedge["flower_share"]) == (0.05, None, 0)
    (bloom,) = planting_layout([FORSYTHIA])
    assert (bloom["flower_color"], bloom["flower_share"]) == ("#e8b90f", 0.8)
    first, second = hedge["segments"]
    # The first leg runs from its free end at the wall on past the corner by half the width ...
    assert first["angle_deg"] == pytest.approx(-90)
    assert first["length_m"] == pytest.approx(3.3)
    assert first["centre_m"] == pytest.approx([0, -1.65])
    # ... and the second starts half the width back of it, ending free at its last point.
    assert second["angle_deg"] == pytest.approx(0)
    assert second["length_m"] == pytest.approx(5.3)
    assert second["centre_m"] == pytest.approx([2.35, -3])
    straight = planting_layout([{**HEDGE, "points_m": [(0, 0), (6, 8)]}])[0]["segments"]
    assert [s["length_m"] for s in straight] == pytest.approx([10])


def test_a_lawn_is_tiled_by_counter_clockwise_triangles_either_winding():
    expected = 7.7 * 1.2 + 3.7 * 1.3
    for points in (LAWN["points_m"], LAWN["points_m"][::-1]):
        (lawn,) = planting_layout([{**LAWN, "points_m": points}])
        assert lawn["kind"] == "lawn"
        assert lawn["area_m2"] == pytest.approx(expected)
        assert len(lawn["triangles"]) == len(points) - 2
        assert all(_area(t) > 0 for t in lawn["triangles"])
        assert sum(_area(t) for t in lawn["triangles"]) == pytest.approx(expected)
    # No triangle reaches into the L's notch (4..8 x -1.5..-0.2).
    (lawn,) = planting_layout([LAWN])
    for triangle in lawn["triangles"]:
        cx = sum(p[0] for p in triangle) / 3
        cy = sum(p[1] for p in triangle) / 3
        assert not (4 < cx < 8 and -1.5 < cy < -0.2)


def test_render_hands_blender_the_planting_layout_only_when_asked(tmp_path, project):
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", dict(project_id=project.id, project_revision=0, meshes=[])
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    requests = []

    def blender(args, **kwargs):
        requests.append(json.loads((Path(kwargs["cwd"]) / "request.json").read_text()))
        return subprocess.CompletedProcess(args, 1)

    for options in (
        {"context": "courtyard"},
        {"context": "courtyard", "plantings": [HEDGE, LAWN]},
    ):
        with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
            with patch("tetragon.rendering.subprocess.run", side_effect=blender):
                with pytest.raises(RuntimeError, match="no render published"):
                    render(ws, project.id, source.name, options)
    assert requests[0]["planting_layout"] == []
    assert requests[1]["planting_layout"] == json.loads(json.dumps(planting_layout([HEDGE, LAWN])))


def test_plantings_are_built_on_the_ground_in_blender(tmp_path):
    """The worker builds each lawn just over the courtyard ground and each hedge leg as leaves
    and, in bloom, flowers of its colour round a dark core of its rounded profile, billowing a
    little over its height; the camera sees the hedge in front of the facade and the lawn behind
    it. Without plantings the courtyard is paving only, as before."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    ground = -0.95
    vertices = [(x, y, z) for z in (ground, 6) for y in (0, 8) for x in (0, 12)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[dict(element_id="wall", role="brick", vertices=vertices, triangles=faces)],
    )
    common = dict(
        width=320,
        height=240,
        samples=8,
        device="cpu",
        view="street",
        context="courtyard",
        terrain_elevation_m=ground,
        camera_location_m=[2.5, -12, 2.5],
        camera_target_m=[2.5, 0, 0],
    )
    garden = [FORSYTHIA, LAWN]
    for name, extra in {"plain": {}, "garden": dict(plantings=garden)}.items():
        directory = tmp_path / name
        directory.mkdir()
        (directory / "mesh.json").write_text(json.dumps(mesh))
        options = RenderOptions(**common, **extra)
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        request["street_layout"] = []
        request["planting_layout"] = planting_layout(garden) if extra else []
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
for case in ("plain", "garden"):
    w.main(Path({str(tmp_path)!r}) / case)
    scene = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()
    garden = [o for o in bpy.data.objects if o.name.startswith(("Illustrative hedge", "Illustrative lawn"))]
    boxes = {{}}
    for o in garden:
        zs = [(o.matrix_world @ v.co).z for v in o.data.vertices]
        key = o.name.split(".")[0].rsplit(" ", 1)[0]
        lo, hi = boxes.get(key, (9, -9))
        boxes[key] = (min(lo, min(zs)), max(hi, max(zs)))
    seen = [getattr(w.first_hit(scene, depsgraph, scene.camera.location, target), "name", None)
            for target in ((2.5, -3, {ground} + 0.65), (6, -2.1, {ground} - 0.05))]
    flowers = [o for o in garden if o.name.startswith("Illustrative hedge flowers")]
    rgb = list(flowers[0].active_material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value)[:3] if flowers else None
    out[case] = dict(boxes=boxes, seen=seen, flower_rgb=rgb)
print("RESULT" + json.dumps(out))
"""
    )
    result = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=600,
    )
    line = next((x for x in result.stdout.splitlines() if x.startswith("RESULT")), None)
    assert line, result.stdout[-2000:] + result.stderr[-2000:]
    out = json.loads(line[6:])
    assert out["plain"]["boxes"] == {}
    boxes = out["garden"]["boxes"]
    assert set(boxes) == {
        "Illustrative hedge core",
        "Illustrative hedge leaves",
        "Illustrative hedge flowers",
        "Illustrative lawn",
        "Illustrative lawn blades",
    }
    # The core is the profile inset 0.1 m at the top; the foliage billows at most 1.6 x 0.08 out.
    assert boxes["Illustrative hedge core"] == pytest.approx((ground, ground + 1.2), abs=1e-4)
    for name in ("Illustrative hedge leaves", "Illustrative hedge flowers"):
        low, high = boxes[name]
        assert ground - 0.25 < low < ground + 0.05 and ground + 1.2 < high < ground + 1.6
    red, green, blue = out["garden"]["flower_rgb"]  # #e8b90f in scene-linear light: yellow
    assert red > green > 5 * blue
    assert boxes["Illustrative lawn"] == pytest.approx((ground + 0.012, ground + 0.012), abs=1e-4)
    hedge, lawn = out["garden"]["seen"]
    assert hedge.startswith("Illustrative hedge")
    assert lawn.startswith("Illustrative lawn")
    assert not any(math.isnan(v) for b in boxes.values() for v in b)
