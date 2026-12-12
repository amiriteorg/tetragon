"""Several shots of one scene in one Blender run, and a timelapse built on it (photoreal render
packs, step 6)."""

import json
from pathlib import Path

import pytest
from PIL import Image

from tetragon.geodesy import to_utm32
from tetragon.models import Project
from tetragon.rendering import (
    SERIES_FIELDS,
    RenderOptions,
    find_blender,
    render_series,
    render_timelapse,
)
from tetragon.storage import Workspace, atomic_json


def boxed(x0, y0, z0, x1, y1, z1):
    vertices = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    return dict(vertices=vertices, triangles=faces)


def workspace_with_build(tmp_path, project_data):
    easting, northing = to_utm32(55.6759, 12.5698)
    project_data["site"] = dict(origin_easting_m=easting, origin_northing_m=northing)
    project_data["elements"][0]["role"] = "exterior"
    project = Project.model_validate(project_data)
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    meshes = [
        dict(element_id="wall", role="brick", **boxed(0, 0, 0, 6, 0.3, 3)),
        dict(element_id="window", role="glass", **boxed(1, -0.02, 1, 2.2, -0.01, 2.5)),
    ]
    atomic_json(
        source / "render-mesh.json",
        dict(project_id=project.id, project_revision=0, meshes=meshes, balconies=[]),
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    atomic_json(source / "project.json", project.model_dump(mode="json"))
    return ws, project.id, source.name


SMALL = dict(width=320, height=240, samples=8, device="cpu", keep_scene=False)
JUNE = dict(latitude_deg=55.6759, longitude_deg=12.5698)


def test_a_series_changes_only_the_camera_light_and_tone(tmp_path, project_data):
    ws, project_id, build_id = workspace_with_build(tmp_path, project_data)
    assert {"sun", "camera_location_m", "exposure", "look"} <= SERIES_FIELDS
    assert "weathering" not in SERIES_FIELDS and "context_buildings" not in SERIES_FIELDS
    for shots, message in (
        ([], "1 to 120 shots"),
        ([{}] * 121, "1 to 120 shots"),
        ([{}, {"weathering": 0.5}], "changes only the camera"),
        ([{"look": "summer-day"}, {"look": "nordic-overcast"}], "changes the scene"),
    ):
        with pytest.raises(ValueError, match=message):
            render_series(ws, project_id, build_id, SMALL, shots)
    with pytest.raises(ValueError, match="exposure_lock"):
        render_series(ws, project_id, build_id, SMALL, [{}], exposure_lock="ease")
    with pytest.raises(ValueError, match="at most 120"):
        render_timelapse(
            ws, project_id, build_id, SMALL, "2026-06-21T04:00:00+02:00",
            "2026-06-21T23:00:00+02:00", step_minutes=5,
        )  # fmt: skip
    with pytest.raises(ValueError, match="UTC offsets"):
        render_timelapse(
            ws, project_id, build_id, SMALL, "2026-06-21T18:00:00", "2026-06-21T19:00:00"
        )


def test_a_series_renders_its_shots_from_one_scene_in_blender(tmp_path, project_data):
    """Three shots of one scene in one Blender run: two cameras at one sun, then the first
    camera at a later sun. Each is published as its own render, the second and third differ
    from the first as their camera and sun do, the scene is built once (shots 1-2 take no
    scene time), and the series' record lists them. Then a three-frame timelapse with its
    H.264 video. Skipped without Blender."""
    if not find_blender():
        pytest.skip("Blender not installed")
    ws, project_id, build_id = workspace_with_build(tmp_path, project_data)
    base = dict(SMALL, context="courtyard", sun=dict(time="2026-06-21T15:00:00+02:00", **JUNE))
    front = dict(camera_location_m=[3, -12, 1.6], camera_target_m=[3, 0, 1.5])
    corner = dict(camera_location_m=[-6, -9, 1.6], camera_target_m=[3, 0, 1.5], camera_lens_mm=35)
    later = dict(sun=dict(time="2026-06-21T20:30:00+02:00", **JUNE))
    series = render_series(
        ws, project_id, build_id, base, [front, corner, later], exposure_lock="series"
    )
    assert len(series["renders"]) == 3 and series["video"] is None
    record = json.loads((Path(series["directory"]) / "series.json").read_text())
    assert record["renders"] == [r["render_id"] for r in series["renders"]]
    first, second, third = series["renders"]
    for i, r in enumerate(series["renders"]):
        assert r["series"] == {"id": series["series_id"], "index": i, "count": 3}
        assert Image.open(r["image"]).size == (320, 240)
        assert r["look_gates"]["mode"] == "report" and "metrics" in r["look_gates"]
        stored = json.loads((Path(r["directory"]) / "report.json").read_text())
        assert stored["render_id"] == r["render_id"] and stored["image_sha256"] == r["image_sha256"]
    assert second["options"]["camera_lens_mm"] == 35
    # The third shot keeps the camera of the shot before it.
    assert third["options"]["camera_location_m"] == [-6, -9, 1.6]
    assert third["options"]["camera_lens_mm"] == 35
    assert third["sun_position"]["elevation_deg"] < first["sun_position"]["elevation_deg"]
    assert len({r["image_sha256"] for r in series["renders"]}) == 3
    # The series lock: every shot takes the first shot's exposure.
    assert first["timings_s"]["series_s"] > 0
    assert second["exposure_ev"] == third["exposure_ev"]
    assert second["camera_location_m"] == pytest.approx([-6, -9, 1.6], abs=1e-3)
    assert set(second["timings_s"]) == {"setup_s", "render_s"}

    # Each shot is the image a render of its own options makes, pixel for pixel: the shared
    # scene changes nothing (CPU, one seed). The files differ: Blender stamps its render time.
    from tetragon.rendering import render

    for shot, options in zip(series["renders"], (front, corner, {**corner, **later}), strict=True):
        alone = render(ws, project_id, build_id, dict(base, **options))
        a, b = Image.open(alone["image"]), Image.open(shot["image"])
        diff = max(abs(x - y) for x, y in zip(a.tobytes(), b.tobytes(), strict=True))
        assert diff == 0, (options, diff)

    timelapse = render_timelapse(
        ws, project_id, build_id, dict(base, **front), "2026-06-21T20:00:00+02:00",
        "2026-06-21T21:00:00+02:00", step_minutes=30, fps=6,
    )  # fmt: skip
    assert len(timelapse["renders"]) == 3
    video = Path(timelapse["video"])
    assert video.name == "timelapse.mp4" and video.read_bytes()[4:8] == b"ftyp"
    elevations = [r["sun_position"]["elevation_deg"] for r in timelapse["renders"]]
    assert elevations == sorted(elevations, reverse=True)  # the sun setting
    assert RenderOptions.model_validate(timelapse["renders"][1]["options"]).sun is not None


def test_the_cli_runs_a_series_and_a_timelapse(tmp_path, project_data, capsys):
    from unittest.mock import patch

    from tetragon import cli

    ws, project_id, build_id = workspace_with_build(tmp_path, project_data)
    (tmp_path / "options.json").write_text(json.dumps(SMALL))
    (tmp_path / "shots.json").write_text(json.dumps([{}, {"exposure": 1}]))
    calls = []

    def fake(*args, **kwargs):
        calls.append((args[1:], kwargs))
        return {"series_id": "s"}

    with patch("tetragon.rendering.render_series", side_effect=fake):
        with patch("sys.argv", ["tetragon", "--workspace", str(tmp_path), "render-series",
                                project_id, build_id, "--options", str(tmp_path / "options.json"),
                                "--shots", str(tmp_path / "shots.json"), "--exposure-lock",
                                "series", "--video-fps", "8"]):  # fmt: skip
            cli.main()
    assert calls[0] == (
        (project_id, build_id, SMALL, [{}, {"exposure": 1}]),
        {"exposure_lock": "series", "video_fps": 8},
    )
    with patch("tetragon.rendering.render_timelapse", side_effect=fake):
        with patch("sys.argv", ["tetragon", "--workspace", str(tmp_path), "render-timelapse",
                                project_id, build_id, "--from", "2026-09-21T18:00:00+02:00",
                                "--to", "2026-09-21T19:00:00+02:00", "--step", "20"]):  # fmt: skip
            cli.main()
    assert calls[1] == (
        (project_id, build_id, {}, "2026-09-21T18:00:00+02:00", "2026-09-21T19:00:00+02:00"),
        {"step_minutes": 20, "fps": 12},
    )
    assert json.loads(capsys.readouterr().out.split("\n}\n")[0] + "\n}")["series_id"] == "s"
