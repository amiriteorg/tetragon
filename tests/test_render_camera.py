"""Opt-in photographic camera: depth of field, lens character and street reflections in the
glass (the user, 2026-11-24: "more realism in the render/camera DoF")."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.render_assets import AssetPack, import_pack, stage_pack
from tetragon.rendering import RenderOptions, find_blender
from tetragon.storage import Workspace


def tiny_hdr(path):
    """A 4 x 2 Radiance HDR, flat mid grey (scanlines under 8 pixels are stored flat)."""
    path.write_bytes(
        b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 2 +X 4\n" + bytes([128, 128, 128, 129]) * 8
    )
    return path


def test_photographic_camera_options_are_opt_in_and_validated():
    defaults = RenderOptions()
    assert defaults.aperture_fstop is None and defaults.focus_distance_m is None
    assert defaults.lens_distortion == 0 and defaults.chromatic_aberration == 0
    assert defaults.street_reflections is False
    options = RenderOptions(
        aperture_fstop=5.6,
        focus_distance_m=18,
        lens_distortion=-0.01,
        chromatic_aberration=0.006,
        street_reflections=True,
        asset_pack="street",
    )
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    for invalid, match in (
        ({"focus_distance_m": 10}, "needs aperture_fstop"),
        ({"street_reflections": True}, "asset pack"),
        ({"aperture_fstop": 0.5}, None),
        ({"lens_distortion": 0.2}, None),
        ({"chromatic_aberration": -0.01}, None),
    ):
        with pytest.raises(ValidationError, match=match):
            RenderOptions.model_validate(invalid)


def test_a_reflection_environment_imports_and_stages_beside_the_sky(tmp_path):
    ws = Workspace(tmp_path)
    sky, street = tiny_hdr(tmp_path / "sky.hdr"), tiny_hdr(tmp_path / "street.hdr")
    street.write_bytes(street.read_bytes() + b"\x00")  # a different file
    spec = dict(
        id="street",
        environment=str(sky),
        reflection_environment=str(street),
        attribution="Test fixture",
        license="CC0",
    )
    assert import_pack(ws, spec)["files"] == 2
    stage = tmp_path / "stage"
    stage.mkdir()
    manifest = stage_pack(ws, "street", stage)
    assert manifest["reflection_environment"] != manifest["environment"]
    assert {p.name for p in (stage / "assets").iterdir()} == {
        manifest["environment"],
        manifest["reflection_environment"],
    }
    # Packs without one keep validating and staging as before (their manifests lack the key).
    assert AssetPack(id="p", attribution="a", license="l").reflection_environment is None
    assert import_pack(ws, {**spec, "id": "sky-only", "reflection_environment": None})["files"] == 1
    manifest_file = tmp_path / "render-assets" / "sky-only" / "manifest.json"
    stored = json.loads(manifest_file.read_text())
    stored.pop("reflection_environment")
    manifest_file.write_text(json.dumps(stored))
    old_stage = tmp_path / "old-stage"
    old_stage.mkdir()
    assert stage_pack(ws, "sky-only", old_stage).get("reflection_environment") is None
    png = tmp_path / "street.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(16))
    with pytest.raises(ValueError, match="format"):
        import_pack(ws, {**spec, "id": "bad", "reflection_environment": str(png)})


def test_a_full_pack_with_a_reflection_environment_stages(tmp_path):
    """Two environments and four maps for each of the eight roles: 34 files, all staged."""
    ws = Workspace(tmp_path)
    maps = {}
    for role in ("brick", "tile", "deck", "concrete", "grass", "gravel", "plaster", "paving"):
        maps[role] = {}
        for channel in ("albedo", "normal", "roughness", "displacement"):
            path = tmp_path / f"{role}-{channel}.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + f"{role}{channel}".encode())
            maps[role][channel] = str(path)
    sky, street = tiny_hdr(tmp_path / "sky.hdr"), tiny_hdr(tmp_path / "street.hdr")
    street.write_bytes(street.read_bytes() + b"\x00")
    spec = dict(
        id="full",
        environment=str(sky),
        reflection_environment=str(street),
        materials=maps,
        attribution="Test fixture",
        license="CC0",
    )
    assert import_pack(ws, spec)["files"] == 34
    stage = tmp_path / "stage"
    stage.mkdir()
    stage_pack(ws, "full", stage)
    assert len(list((stage / "assets").iterdir())) == 34


def test_photographic_camera_is_wired_only_when_asked_in_blender(tmp_path):
    """The worker's main() on a tiny scene: the defaults keep the camera sharp, the world as it
    was and no compositor; asked, the camera has depth of field focused as given, the
    compositor a fitted lens distortion, and the world shows glossy rays the street HDRI.
    A pack's sky HDRI stays the world's background with or without street reflections (P12 of
    a case rendered under the procedural sky instead, blown out)."""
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
            dict(element_id="wall", role="plaster", **boxed(0, 0, 0, 4, 0.3, 3)),
            dict(element_id="pane", role="glass", **boxed(1, -0.02, 1, 2, -0.01, 2)),
        ],
    )
    small = dict(width=320, height=240, samples=8, device="cpu", context="courtyard")
    cases = {
        "plain": (RenderOptions(**small), None),
        "photo": (
            RenderOptions(
                **small,
                aperture_fstop=5.6,
                focus_distance_m=12.5,
                lens_distortion=-0.01,
                chromatic_aberration=0.006,
                street_reflections=True,
                reflection_rotation_deg=45,
                asset_pack="street",
            ),
            "street.hdr",
        ),
        "auto": (RenderOptions(**small, aperture_fstop=8), None),
        "sky": (RenderOptions(**small, asset_pack="summer"), "sky.hdr"),
        "both": (
            RenderOptions(**small, street_reflections=True, asset_pack="summer"),
            "sky.hdr street.hdr",
        ),
    }
    for name, (options, hdr) in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        assets = None
        if hdr:
            for name in hdr.split():
                tiny_hdr(directory / "assets" / name)
            assets = dict(attribution="Test", license="CC0")
            assets.update(
                {
                    ("environment" if name == "sky.hdr" else "reflection_environment"): name
                    for name in hdr.split()
                }
            )
        request = {**options.model_dump(), "assets": assets, "balcony_layout": []}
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
for case in ("plain", "photo", "auto", "sky", "both"):
    w.main(Path({str(tmp_path)!r}) / case)
    scene = bpy.context.scene
    cam = scene.camera
    world = scene.world.node_tree
    surface = world.nodes["World Output"].inputs["Surface"].links[0].from_node.name
    group = scene.compositing_node_group
    lens = [n for n in group.nodes if n.type == "LENSDIST"] if group else []
    out[case] = dict(
        dof=cam.data.dof.use_dof,
        fstop=cam.data.dof.aperture_fstop,
        focus=cam.data.dof.focus_distance,
        reach=(cam.matrix_world.translation - bpy.data.objects["wall / plaster"].matrix_world.translation).length,
        surface=surface,
        hdri=scene.world.get("TetragonReflectionHDRI"),
        turn=[n.inputs["Rotation"].default_value[2] for n in world.nodes if n.type == "MAPPING" and any(
            l.to_node.type == "TEX_ENVIRONMENT" and l.to_node.image and l.to_node.image.name.startswith("street")
            for l in n.outputs["Vector"].links)],
        lens=[[n.inputs[k].default_value for k in ("Distortion", "Dispersion", "Fit")] for n in lens],
        compositor=bool(group),
        skies=sorted(n.type for n in world.nodes if n.type in ("TEX_SKY", "TEX_ENVIRONMENT")),
        background=[l.from_node.type for l in world.nodes["Background"].inputs["Color"].links],
        background_image=[l.from_node.image.name for l in world.nodes["Background"].inputs["Color"].links
                          if l.from_node.type == "TEX_ENVIRONMENT"],
        strength=world.nodes["Background"].inputs["Strength"].default_value,
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.node_groups, bpy.data.images, bpy.data.worlds):
        for item in list(collection):
            collection.remove(item)
print("RESULT" + json.dumps(out))
"""
    )
    import subprocess

    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(next(x for x in run.stdout.splitlines() if x.startswith("RESULT"))[6:])
    plain, photo, auto = out["plain"], out["photo"], out["auto"]
    # Defaults: sharp, the world's background straight to its output, no compositor.
    assert plain["dof"] is False and plain["surface"] == "Background"
    assert plain["hdri"] is None and plain["compositor"] is False
    # Without a sky HDRI the world is the procedural sky; with one it is that HDRI at the
    # environment's strength, with or without the street in the reflections.
    assert plain["skies"] == ["TEX_SKY"] and plain["background"] == ["TEX_SKY"]
    assert plain["strength"] == pytest.approx(0.35)
    for case in (out["sky"], out["both"]):
        assert "TEX_SKY" not in case["skies"], case
        assert case["background"] == ["TEX_ENVIRONMENT"], case
        assert case["background_image"][0].startswith("sky"), case
        assert case["strength"] == pytest.approx(1)
    assert out["sky"]["surface"] == "Background" and out["sky"]["hdri"] is None
    assert out["both"]["surface"] == "Street reflections" and out["both"]["hdri"] == "street.hdr"
    # Street reflections over the procedural sky keep that sky for camera and diffuse rays.
    assert photo["skies"] == ["TEX_ENVIRONMENT", "TEX_SKY"] and photo["background"] == ["TEX_SKY"]
    # Asked: depth of field as given, the street seen by reflections, a fitted lens.
    assert photo["dof"] is True and photo["fstop"] == pytest.approx(5.6)
    assert photo["focus"] == pytest.approx(12.5)
    assert photo["surface"] == "Street reflections" and photo["hdri"] == "street.hdr"
    assert photo["turn"] == [pytest.approx(0.785398, abs=1e-5)]  # 45 degrees, its own turn
    assert photo["lens"] == [[pytest.approx(-0.01), pytest.approx(0.006), True]]
    # Without a focus distance: on the camera's target, in front of the camera and within reach.
    assert auto["dof"] is True and auto["fstop"] == pytest.approx(8)
    assert 0 < auto["focus"] < auto["reach"] * 1.5
    assert auto["surface"] == "Background" and auto["lens"] == []
