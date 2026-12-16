"""Regression tests for Batch 5 audit fixes: Blender render pipeline, looks, shots, booklet, and HTTP."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image
from pydantic import ValidationError

from tetragon import rendering, shots
from tetragon.config import Settings
from tetragon.look_gates import infer_profile
from tetragon.models import Project
from tetragon.rendering import RenderOptions, _checked_png, _resolve, find_blender
from tetragon.service import Tetragon
from tetragon.storage import Workspace, atomic_json


def _simple_room_project():
    return Project.model_validate(
        {
            "id": "room-test",
            "name": "Room Test",
            "site": {"origin_easting_m": 725000.0, "origin_northing_m": 6175000.0},
            "storeys": [{"id": "s0", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            "trees": [
                {
                    "id": "t1",
                    "position": [8000, -4000],
                    "height_mm": 6000,
                    "crown_radius_mm": 2200,
                    "species": "birch",
                }
            ],
            "plantings": [
                {
                    "id": "h1",
                    "kind": "hedge",
                    "points": [[0, -2500], [6000, -2500]],
                    "height_mm": 1200,
                    "width_mm": 600,
                }
            ],
            "elements": [
                {
                    "id": "w_south",
                    "kind": "wall",
                    "storey": "s0",
                    "start": [0, 0],
                    "end": [6000, 0],
                    "height_mm": 3000,
                    "thickness_mm": 300,
                    "role": "exterior",
                },
                {
                    "id": "w_east",
                    "kind": "wall",
                    "storey": "s0",
                    "start": [6000, 0],
                    "end": [6000, 5000],
                    "height_mm": 3000,
                    "thickness_mm": 300,
                    "role": "exterior",
                },
                {
                    "id": "w_north",
                    "kind": "wall",
                    "storey": "s0",
                    "start": [6000, 5000],
                    "end": [0, 5000],
                    "height_mm": 3000,
                    "thickness_mm": 300,
                    "role": "exterior",
                },
                {
                    "id": "w_west",
                    "kind": "wall",
                    "storey": "s0",
                    "start": [0, 5000],
                    "end": [0, 0],
                    "height_mm": 3000,
                    "thickness_mm": 300,
                    "role": "exterior",
                },
                {
                    "id": "win1",
                    "kind": "window",
                    "storey": "s0",
                    "host": "w_south",
                    "offset_mm": 2000,
                    "width_mm": 1600,
                    "height_mm": 1600,
                    "sill_mm": 900,
                },
            ],
            "rooms": [
                {
                    "id": "r1",
                    "name": "Living",
                    "storey": "s0",
                    "outline": [[150, 150], [5850, 150], [5850, 4850], [150, 4850]],
                }
            ],
        }
    )


def _setup_build(ws, project, build_id="20260101-b1"):
    ws.save(project)
    bdir = ws.project_dir(project.id) / "builds" / build_id
    bdir.mkdir(parents=True)
    atomic_json(
        bdir / "render-mesh.json",
        {
            "project_id": project.id,
            "project_revision": 0,
            "meshes": [
                {
                    "element_id": "w_south",
                    "role": "brick",
                    "vertices": [[0, 0, 0], [6, 0, 0], [6, 0, 3], [0, 0, 3]],
                    "triangles": [[0, 1, 2], [0, 2, 3]],
                }
            ],
        },
    )
    atomic_json(bdir / "report.json", {"project_revision": 0})
    return build_id


def test_interior_view_with_look_preserves_look_settings(tmp_path):
    ws = Workspace(tmp_path)
    proj = _simple_room_project()
    build_id = _setup_build(ws, proj)
    build = rendering._load_build(ws, proj.id, build_id)
    opts = RenderOptions(view="interior", room="r1", look="summer-golden")
    resolved, look, shot, sun = _resolve(ws, proj.id, opts, build)
    assert look is not None and look["id"] == "summer-golden"
    assert shot is not None and shot["interior"] == "r1"
    # summer-golden enables photoreal, auto exposure, glass_preset, and sun solving
    assert resolved.photoreal is True
    assert resolved.exposure == "auto"
    assert resolved.glass_preset is not None
    assert sun is not None


def test_infer_profile_handles_interior_and_overcast():
    assert infer_profile({"view": "interior", "room": "r1"}) == "interior"
    assert (
        infer_profile({"view": "interior", "sky": "overcast"}, {"elevation_deg": -5}) == "interior"
    )
    assert infer_profile({"sky": "overcast"}) == "overcast"
    assert infer_profile({"sky": "overcast"}, {"elevation_deg": 20}) == "overcast"
    # High downward aerial still classifies as aerial_oblique even under overcast sky
    aerial = {
        "camera_location_m": [0, -40, 50],
        "camera_target_m": [0, 0, 5],
        "sky": "overcast",
    }
    assert infer_profile(aerial) == "aerial_oblique"


def test_nadir_camera_with_parallel_verticals_rejected():
    with pytest.raises(ValidationError, match="parallel"):
        RenderOptions(
            camera_location_m=(5.0, 5.0, 25.0),
            camera_target_m=(5.0, 5.0, 0.0),
            vertical_lines="parallel",
        )
    ok = RenderOptions(
        camera_location_m=(5.0, 5.0, 25.0),
        camera_target_m=(5.0, 5.0, 0.0),
        vertical_lines="converging",
    )
    assert ok.vertical_lines == "converging"


def test_render_series_applies_site_planting_and_timelapse_locks_camera(tmp_path):
    ws = Workspace(tmp_path)
    proj = _simple_room_project()
    build_id = _setup_build(ws, proj)
    captured = []

    def fake_blender(args, **kwargs):
        stage = Path(kwargs["cwd"])
        req = json.loads((stage / "request.json").read_text())
        captured.append(req)
        Image.new("RGB", (req["width"], req["height"]), (100, 110, 120)).save(stage / "render.png")
        series_recs = []
        for idx, _shot in enumerate(req.get("series") or [], start=1):
            sdir = stage / "series" / f"{idx:03d}"
            sdir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (req["width"], req["height"]), (100, 110, 120)).save(
                sdir / "render.png"
            )
            series_recs.append(
                {"index": idx, "image": f"series/{idx:03d}/render.png", "timings_s": {}}
            )
        result = {"timings_s": {}, "series": series_recs}
        if req.get("video"):
            (stage / "timelapse.mp4").write_bytes(b"ftypmp42")
            result["video"] = {"file": "timelapse.mp4", "frames": 1 + len(series_recs), "fps": 12}
        (stage / "result.json").write_text(json.dumps(result))
        return subprocess.CompletedProcess(args, 0)

    with (
        patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")),
        patch("tetragon.rendering.subprocess.run", side_effect=fake_blender),
    ):
        rendering.render_series(
            ws,
            proj.id,
            build_id,
            options={
                "width": 320,
                "height": 240,
                "samples": 8,
                "context": "street",
                "keep_scene": False,
            },
            shots=[
                {"camera_location_m": [3, -10, 1.6], "camera_target_m": [3, 0, 1.6]},
                {"camera_location_m": [4, -10, 1.6], "camera_target_m": [3, 0, 1.6]},
            ],
        )
        assert len(captured[-1]["tree_layout"]) == 1
        assert len(captured[-1]["planting_layout"]) == 1

        # Timelapse spanning morning -> afternoon across due south must keep one fixed camera
        rendering.render_timelapse(
            ws,
            proj.id,
            build_id,
            options={
                "width": 320,
                "height": 240,
                "samples": 8,
                "shot": "street_eye",
                "keep_scene": False,
            },
            start="2026-06-21T08:00:00+02:00",
            end="2026-06-21T18:00:00+02:00",
            step_minutes=120,
        )
        tl_req = captured[-1]
        cam0 = (tl_req["camera_location_m"], tl_req["camera_target_m"])
        for frame_req in tl_req["series"]:
            assert (frame_req["camera_location_m"], frame_req["camera_target_m"]) == cam0


def test_checked_png_accepts_compressed_blend_headers(tmp_path):
    opts = RenderOptions(width=320, height=240)
    png_path = tmp_path / "render.png"
    Image.new("RGB", (320, 240), (10, 20, 30)).save(png_path)
    for name, magic in (
        ("plain.blend", b"BLENDER-v502" + b"\x00" * 32),
        ("zstd.blend", b"\x28\xb5\x2f\xfd" + b"\x00" * 32),
        ("gzip.blend", b"\x1f\x8b\x08\x00" + b"\x00" * 32),
    ):
        scene = tmp_path / name
        scene.write_bytes(magic)
        assert _checked_png(png_path, opts, scene).startswith(b"\x89PNG")
    bad = tmp_path / "bad.blend"
    bad.write_bytes(b"NOTBLEND" + b"\x00" * 32)
    with pytest.raises(RuntimeError, match="invalid image or scene"):
        _checked_png(png_path, opts, bad)


def test_shots_facades_merges_west_facing_walls_across_pi_boundary():
    # Two collinear west-facing walls (outward normal approx (-1, +eps) and (-1, -eps))
    project = {
        "storeys": [{"id": "s0", "elevation_mm": 0}],
        "elements": [
            {
                "id": "west_a",
                "kind": "wall",
                "role": "exterior",
                "storey": "s0",
                "start": [0, 10000],
                "end": [0.5, 5000],  # outward normal (-1, -0.0001) -> -179.99 deg
                "height_mm": 3000,
            },
            {
                "id": "west_b",
                "kind": "wall",
                "role": "exterior",
                "storey": "s0",
                "start": [0.5, 5000],
                "end": [0, 0],  # outward normal (-1, +0.0001) -> +179.99 deg
                "height_mm": 3000,
            },
        ],
    }
    runs = shots.facades(project)
    assert len(runs) == 1
    assert runs[0]["walls"] == ["west_a", "west_b"]


def test_render_from_photo_fetches_skraafoto_item_once(tmp_path):
    ws = Workspace(tmp_path)
    proj = _simple_room_project()
    build_id = _setup_build(ws, proj)
    svc = Tetragon(Settings(workspace=tmp_path))
    item = {
        "id": "2025_1_1_1_1_1",
        "properties": {
            "direction": "south",
            "datetime": "2025-06-21T10:00:00Z",
            "pers:interior_orientation": {
                "focal_length": 100.0,
                "pixel_spacing": [0.004, 0.004],
                "sensor_array_dimensions": [10000, 8000],
                "principal_point_offset": [0.0, 0.0],
            },
            "pers:perspective_center": [725003.0, 6174800.0, 200.0],
            "pers:rotation_matrix": [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, -1.0, 0.0],
        },
        "assets": {"data": {"href": "https://skraafoto-cdn.dataforsyningen.dk/x.tif"}},
    }
    photo_img = tmp_path / "photo.jpg"
    render_img = tmp_path / "render.png"
    Image.new("RGB", (64, 64), (100, 100, 100)).save(photo_img)
    Image.new("RGB", (64, 64), (100, 100, 100)).save(render_img)
    svc.data.skraafoto_item = MagicMock(return_value=item)
    svc.data.skraafoto_view = MagicMock(
        return_value={
            "jpeg": photo_img.read_bytes(),
            "direction": "south",
            "datetime": "2025-06-21T10:00:00Z",
            "window_px": [0, 0, 1000, 800],
            "overview": False,
            "note": "test",
        }
    )
    with (
        patch(
            "tetragon.rendering.render",
            return_value={"image": str(render_img), "render_id": "r1"},
        ),
        patch("tetragon.photo_match.overlay", return_value=str(tmp_path / "overlay.jpg")),
        patch("tetragon.render_compare.compare_render_to_photo", return_value={"mae": 0.0}),
    ):
        svc.render_from_photo(proj.id, build_id, "skraafotos2025", "2025_1_1_1_1_1")
    assert svc.data.skraafoto_item.call_count == 1


def test_booklet_profiles_include_interior_caption():
    neutral = json.loads(Path("src/tetragon/data/neutral-profile.json").read_text())
    danish = json.loads(Path("examples/profiles/danish.json").read_text())
    assert "interior" in neutral["booklet"]["text"]["render_captions"]
    assert "interior" in danish["booklet"]["text"]["render_captions"]
    script = Path("scripts/make_sales_booklet.py").read_text()
    assert 'labels[render["options"]["view"]]' not in script


def test_blender_worker_edge_cases(tmp_path):
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import json, math, random, sys
from pathlib import Path
sys.path.insert(0, {str(Path("src/tetragon").resolve())!r})
import bpy, numpy
import blender_worker as bw

# 1. flatten_banding on narrow image (8x8) with window=21
img = bpy.data.images.new("Tiny", 8, 8, float_buffer=True)
arr = numpy.ones((8, 8, 4), dtype=numpy.float32) * 0.5
arr[..., 3] = 1.0
img.pixels.foreach_set(arr.ravel())
flat = bw.flatten_banding(img, 21)
assert flat.size[0] == 8 and flat.size[1] == 8

# 2. hdri_sun on very low-res 16x8 image (3..6 deg ring has 0 pixels)
hdri = bpy.data.images.new("TinyHDRI", 16, 8, float_buffer=True)
h_arr = numpy.ones((8, 16, 4), dtype=numpy.float32) * 0.2
h_arr[6, 4, :3] = 50.0
hdri.pixels.foreach_set(h_arr.ravel())
sun_info = bw.hdri_sun(hdri)
assert sun_info["threshold"] >= 0

# 3. tag_panes on glass mesh with a loose vertex
mesh = bpy.data.meshes.new("LooseGlass")
mesh.from_pydata([(0,0,0),(1,0,0),(1,0,1),(0,0,1),(5,5,5)], [], [(0,1,2,3)])
obj = bpy.data.objects.new("LooseGlass", mesh)
bpy.context.scene.collection.objects.link(obj)
panes = bw.tag_panes(obj, 1)
assert panes >= 1

# 4. hedge with minimum width_m=0.2 and short segment length_m=0.15
coll = bpy.data.collections.new("TinyHedge")
bpy.context.scene.collection.children.link(coll)
core = bw.material("TinyCore", (0.01, 0.03, 0.01), 1.0)
bw.hedge({{
    "kind": "hedge", "width_m": 0.2, "height_m": 0.5, "billow_m": 0.02,
    "segments": [{{"length_m": 0.15, "angle_deg": 0.0, "centre_m": (0.0, 0.0)}}],
}}, 0, 0.0, coll, random.Random(1), core)

# 5. aim_camera preserves custom sensor_mm with aperture_fstop and handles nadir camera
cam_data = bpy.data.cameras.new("C")
cam = bpy.data.objects.new("C", cam_data)
bpy.context.scene.collection.objects.link(cam)
cam_data.sensor_width = 24.0
bw.aim_camera(cam, (0, -10, 2), (0, 0, 2), 50, False, aperture=4.0, sensor_mm=24.0)
assert abs(cam_data.sensor_width - 24.0) < 1e-4, cam_data.sensor_width
bw.aim_camera(cam, (0, 0, 20), (0, 0, 0), 50, False)

# 6. quaternions handles 180-degree rotations accurately
def quat_to_mat(q):
    w, x, y, z = q
    return numpy.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ])

cases = [
    ([-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]),
    ([1.0, 0.0, 0.0], [0.0, 0.0, -1.0]),
    ([-1.0, 0.0, 0.0], [0.0, 0.0, -1.0]),
    ([0.0, 1.0, 0.0], [0.0, 0.0, -1.0]),
    ([0.0, -1.0, 0.0], [1.0, 0.0, 0.0]),
]
qs = bw.quaternions([c[0] for c in cases], [c[1] for c in cases])
for (x_exp, z_exp), q in zip(cases, qs, strict=True):
    assert abs(numpy.linalg.norm(q) - 1.0) < 1e-6
    rot = quat_to_mat(q)
    assert numpy.allclose(rot @ numpy.array([1.0, 0.0, 0.0]), x_exp, atol=1e-6), (x_exp, z_exp, q)
    assert numpy.allclose(rot @ numpy.array([0.0, 0.0, 1.0]), z_exp, atol=1e-6), (x_exp, z_exp, q)

print("EDGE_OK")
"""
    )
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
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    assert "EDGE_OK" in run.stdout
