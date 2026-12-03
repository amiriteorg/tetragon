from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.layout import check_layout
from tetragon.models import Project, Slab
from tetragon.rendering import RenderOptions, render
from tetragon.storage import Workspace


def test_stair_study_has_no_opening_conflicts():
    project = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    assert check_layout(project)["valid"], check_layout(project)["issues"]
    slab = next(e for e in project.elements if e.id == "first_floor")
    assert len(slab.openings) == 2


def test_study_exterior_stairs_have_equal_risers_and_timber_nosings():
    project = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    elements = {e.id: e for e in project.elements}
    for bay in (0, 3):
        prefix = f"ground_stair_{bay}"
        risers = [e for e in project.elements if e.id.startswith(prefix + "_riser_")]
        assert len(risers) == 6, "Six equal rises must connect terrain 0 to balcony 900"
        for i in range(5):
            tread = elements[f"{prefix}_tread_{i}"]
            assert "Timber" in tread.material
            assert tread.kind == "sweep", "Tread nosings need a real shaped profile"
            assert max(p[1] for p in tread.profile) == pytest.approx(30)
        assert elements[prefix + "_top_nosing"].path[0][2] == pytest.approx(-6)


def test_slab_void_compatibility_and_invalid_polygons():
    data = dict(id="floor", storey="ground", outline=[(0, 0), (6000, 0), (6000, 4000), (0, 4000)])
    assert Slab(**data).openings == []
    valid = [(1000, 1000), (2000, 1000), (2000, 3000), (1000, 3000)]
    assert Slab(**data, openings=[valid]).openings == [valid]
    for holes in [
        [valid, valid],
        [[(0, 0), (1000, 0), (1000, 1000), (0, 1000)]],
        [[(5000, 1000), (7000, 1000), (7000, 2000), (5000, 2000)]],
    ]:
        with pytest.raises(ValidationError):
            Slab(**data, openings=holes)
    concave = [
        (0, 0),
        (6000, 0),
        (6000, 4000),
        (4000, 4000),
        (4000, 2000),
        (2000, 2000),
        (2000, 4000),
        (0, 4000),
    ]
    with pytest.raises(ValidationError):
        Slab(
            id="floor",
            storey="ground",
            outline=concave,
            openings=[[(1000, 1000), (5000, 1000), (5000, 3000), (1000, 3000)]],
        )


def test_render_rejects_scripts_and_unbounded_work(tmp_path):
    for value in [
        {"script": "evil.py"},
        {"width": 20000},
        {"samples": 100000},
        {"view": "../../bad"},
    ]:
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(value)
    from unittest.mock import patch

    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with pytest.raises(ValueError):
            render(Workspace(tmp_path), "project", "../../escape")


def test_source_overlay_requires_calibration(project_data):
    project_data["drawings"] = [
        dict(
            id="source",
            title="Source",
            kind="plan",
            axis="z",
            detail="architectural",
            source_overlay=dict(
                reference_id="missing", pixel_origin=[0, 0], crop_px=[0, 0, 100, 100]
            ),
        )
    ]
    with pytest.raises(ValidationError, match="calibrated"):
        Project.model_validate(project_data)


def test_render_subprocess_has_no_credentials_and_does_not_publish_failures(
    tmp_path, project, monkeypatch
):
    import subprocess
    from unittest.mock import patch

    from tetragon.storage import atomic_json

    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", dict(project_id=project.id, project_revision=0, meshes=[])
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "test-sentinel-never-forward")
    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with patch(
            "tetragon.rendering.subprocess.run", return_value=subprocess.CompletedProcess([], 1)
        ) as run:
            with pytest.raises(RuntimeError, match="no render published"):
                render(ws, project.id, source.name)
        call = run.call_args
        assert "TETRAGON_DATAFORDELER_API_KEY" not in call.kwargs["env"]
        assert "--factory-startup" in call.args[0] and "--disable-autoexec" in call.args[0]
        assert not call.kwargs.get("shell")
        assert not list((ws.project_dir(project.id) / "renders").iterdir())


def test_source_image_digest_and_containment(tmp_path, project_data):
    import hashlib

    from tetragon.source_overlays import stage_sources

    data = b"not a png"
    project_data["references"] = [
        dict(
            id="scan",
            name="Scan",
            kind="plan",
            relative_path="reference.png",
            sha256=hashlib.sha256(data).hexdigest(),
            captured_at="2026-11-16",
            calibration=dict(start=[0, 0], end=[10, 0], distance_mm=1000),
        )
    ]
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            detail="architectural",
            source_overlay=dict(reference_id="scan", pixel_origin=[0, 0], crop_px=[0, 0, 10, 10]),
        )
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(tmp_path)
    ws.save(project)
    path = ws.project_dir(project.id) / "reference.png"
    path.write_bytes(data)
    with pytest.raises(ValueError, match="PNG"):
        stage_sources(ws, project)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        stage_sources(ws, project)
    project.references[0].relative_path = "../../escape"
    with pytest.raises(ValueError, match="escapes"):
        stage_sources(ws, project)


def test_build_timeout_defaults_to_300_s_and_is_bounded(tmp_path, project, monkeypatch):
    import subprocess
    from unittest.mock import patch

    from tetragon.config import Settings
    from tetragon.engine import FreeCADError, build

    ws = Workspace(tmp_path)
    ws.save(project)
    fake = tmp_path / "freecad-python"
    fake.write_text("")
    monkeypatch.delenv("TETRAGON_BUILD_TIMEOUT_S", raising=False)
    assert Settings().build_timeout_s == 300
    monkeypatch.setenv("TETRAGON_BUILD_TIMEOUT_S", "900")
    assert Settings().build_timeout_s == 900
    for timeout, expected in [(300, 300), (900, 900)]:
        settings = Settings(workspace=tmp_path, freecad_python=fake, build_timeout_s=timeout)
        expired = subprocess.TimeoutExpired("worker", timeout)
        with patch("tetragon.engine.subprocess.run", side_effect=expired) as run:
            with pytest.raises(FreeCADError, match=f"exceeded {expected} seconds"):
                build(settings, ws, project, ["fcstd"])
        assert run.call_args.kwargs["timeout"] == expected
    for invalid in (59, 3601, True, 300.5):
        settings = Settings(workspace=tmp_path, freecad_python=fake, build_timeout_s=invalid)
        with patch("tetragon.engine.subprocess.run") as run:
            with pytest.raises(ValueError, match="Build timeout"):
                build(settings, ws, project, ["fcstd"])
        run.assert_not_called()
    assert not [p for p in (ws.project_dir(project.id) / "builds").iterdir()]
