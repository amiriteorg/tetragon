"""Publishing a render (tetragon.rendering.render) with and without its Blender scene file."""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from tetragon.rendering import RenderOptions, render
from tetragon.storage import Workspace, atomic_json


def published(tmp_path, project, options, write_scene):
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", dict(project_id=project.id, project_revision=0, meshes=[])
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    size = RenderOptions.model_validate(options)

    def blender(args, **kwargs):
        stage = Path(kwargs["cwd"])
        Image.new("RGB", (size.width, size.height), (120, 130, 140)).save(stage / "render.png")
        if write_scene:
            (stage / "scene.blend").write_bytes(b"BLENDER-v404" + bytes(64))
        (stage / "result.json").write_text(json.dumps({"timings_s": {}}))
        return subprocess.CompletedProcess(args, 0)

    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with patch("tetragon.rendering.subprocess.run", side_effect=blender):
            return render(ws, project.id, source.name, options)


def test_a_render_without_its_scene_is_published_when_asked(tmp_path, project):
    """keep_scene=False: Blender saves no scene.blend, and the render is published with its
    image and report, no scene file or hash; by default a render without one is incomplete."""
    small = {"width": 320, "height": 240, "samples": 8}
    result = published(tmp_path / "a", project, {**small, "keep_scene": False}, False)
    assert result["scene"] is None and result["scene_sha256"] is None
    assert Path(result["image"]).is_file()
    assert not (Path(result["directory"]) / "scene.blend").exists()
    report = json.loads((Path(result["directory"]) / "report.json").read_text())
    assert report["options"]["keep_scene"] is False and report["scene_sha256"] is None

    kept = published(tmp_path / "b", project, small, True)
    assert Path(kept["scene"]).is_file() and len(kept["scene_sha256"]) == 64
    with pytest.raises(RuntimeError, match="incomplete render"):
        published(tmp_path / "c", project, small, False)


def test_keep_scene_is_on_by_default():
    assert RenderOptions().keep_scene is True


def test_blender_saves_no_scene_when_not_kept(tmp_path):
    """In Blender, the worker renders the image and skips saving scene.blend when keep_scene is
    False; by default it saves it."""
    import subprocess as sp

    from tetragon.rendering import find_blender

    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    vertices = [(x, y, z) for z in (0, 3) for y in (0, 0.3) for x in (-3, 3)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    mesh = dict(project_id="probe", project_revision=1,
                meshes=[dict(element_id="wall", role="brick", vertices=vertices, triangles=faces)])  # fmt: skip
    for case, keep in (("plain", True), ("dropped", False)):
        directory = tmp_path / case
        directory.mkdir()
        options = RenderOptions(width=320, height=240, samples=8, device="cpu", keep_scene=keep)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
        worker = Path("src/tetragon/blender_worker.py").resolve()
        run = sp.run(
            [str(blender), "--background", "--factory-startup", "--python-exit-code", "1",
             "--python", str(worker), "--", str(directory)],
            cwd=directory, capture_output=True, text=True, timeout=600, check=False,
        )  # fmt: skip
        assert run.returncode == 0, run.stderr[-2000:]
        assert (directory / "render.png").is_file()
        assert (directory / "scene.blend").is_file() is keep
