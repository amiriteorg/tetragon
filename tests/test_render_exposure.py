"""Exposure "auto": metered on a probe render in the same Blender run (photoreal render packs,
step 3)."""

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.look_gates import METERING, PROFILES
from tetragon.rendering import RenderOptions, exposure_meter, find_blender, sun_direction

WORKER = str(Path("src/tetragon/blender_worker.py").resolve())


def _blender_probe(blender, probe, timeout=900):
    """Run a probe script in Blender; it prints its findings as one RESULT{json} line."""
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    return json.loads(line[6:])


def test_exposure_takes_numbers_none_and_auto():
    """The widened exposure field: the old forms (a number, None) validate as before, and
    "auto" is new; exposure_target goes with "auto" only."""
    assert RenderOptions().exposure is None and RenderOptions().exposure_target is None
    assert RenderOptions(exposure=0.35).exposure == 0.35  # the old form
    assert RenderOptions.model_validate({"exposure": -2}).exposure == -2
    auto = RenderOptions(exposure="auto", exposure_target=0.42)
    assert RenderOptions.model_validate_json(auto.model_dump_json()) == auto
    assert json.loads(auto.model_dump_json())["exposure"] == "auto"
    for invalid in (
        {"exposure": "Auto"},
        {"exposure": 9},
        {"exposure": "bright"},
        {"exposure_target": 0.4},  # needs "auto"
        {"exposure": 0.3, "exposure_target": 0.4},
        {"exposure": "auto", "exposure_target": 0.9},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_metering_follows_the_gate_profile():
    assert set(METERING) == set(PROFILES)
    for target, weights in METERING.values():
        assert 0.3 <= target <= 0.5 and sum(weights.values()) == pytest.approx(1)
    assert exposure_meter(RenderOptions()) is None
    assert exposure_meter(RenderOptions(exposure=0.4)) is None
    street = exposure_meter(RenderOptions(exposure="auto"))
    assert street == {
        "profile": "daylight_street",
        "target": 0.46,
        **{"weights": street["weights"]},
    }
    assert street["weights"]["subject"] > street["weights"]["sky"]
    dusk = exposure_meter(RenderOptions(exposure="auto"), {"elevation_deg": -6})
    assert dusk["profile"] == "blue_hour" and dusk["target"] == 0.38
    aerial = exposure_meter(
        RenderOptions(exposure="auto", gate_profile="aerial_oblique", exposure_target=0.5)
    )
    assert aerial["target"] == 0.5 and aerial["weights"]["sky"] == 0


def test_auto_exposure_meters_a_probe_in_blender(tmp_path):
    """Runs the worker's main() on a sunlit wall with two windows, exposure "auto" at two
    targets and once by hand. The probe's bisection lands each target (within 0.01), a
    lower target takes a lower EV, the final render metered with its own mask reads the
    target too (within 0.04: more samples, four times the pixels), and the probe leaves
    nothing behind. A fixed exposure meters nothing. Skipped without Blender."""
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
            dict(element_id="wall", role="brick", **boxed(0, 0, 0, 4, 0.3, 3)),
            dict(element_id="pane", role="glass", **boxed(1, -0.02, 1, 2, -0.01, 2)),
            dict(element_id="pane2", role="glass", **boxed(2.5, -0.02, 1, 3.5, -0.01, 2)),
        ],
    )
    sun = dict(azimuth_deg=200, elevation_deg=35, direction=list(sun_direction(200, 35, 0)))
    common = dict(
        width=640,
        height=400,
        samples=16,
        device="cpu",
        context="courtyard",
        keep_scene=False,
        sun=dict(time="2026-06-24T13:00:00+02:00", latitude_deg=55.69, longitude_deg=12.55),
    )
    cases = {
        "mid": RenderOptions(**common, exposure="auto"),
        "low": RenderOptions(**common, exposure="auto", exposure_target=0.3),
        "fixed": RenderOptions(**common, exposure=-1.0),
    }
    for name, options in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {
            **options.model_dump(mode="json"),
            "assets": None,
            "balcony_layout": [],
            "sun_position": sun,
            "north_angle_deg": 0.0,
            "exposure_meter": exposure_meter(options),
        }
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
import OpenImageIO as oiio
spec = importlib.util.spec_from_file_location("w", {WORKER!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
out = {{}}
measure = w.measure_render
def metering_final(directory, supersample):
    request = json.loads((Path(directory) / "request.json").read_text())
    meter = request.get("exposure_meter")
    if meter:
        rgb = oiio.ImageBuf(str(Path(directory) / "render.png")).get_pixels(oiio.FLOAT)
        mask = oiio.ImageBuf(str(sorted(Path(directory).glob("mask*.exr"))[0])).get_pixels(oiio.FLOAT)
        out[Path(directory).name + "_final"] = w.metered_luma(rgb, mask[..., 0], meter["weights"])
    return measure(directory, supersample)
w.measure_render = metering_final
for case in ("mid", "low", "fixed"):
    w.main(root / case)
    out[case] = dict(
        result=json.loads((root / case / "result.json").read_text()),
        files=sorted(p.name for p in (root / case).iterdir()),
        exposure=bpy.context.scene.view_settings.exposure,
        resolution=[bpy.context.scene.render.resolution_x, bpy.context.scene.render.resolution_y,
                    bpy.context.scene.cycles.samples],
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images, bpy.data.meshes, bpy.data.node_groups):
        for item in list(collection):
            collection.remove(item)
    bpy.context.scene.compositing_node_group = None
# Weighted median: the sky weighs its share whatever its size.
import numpy
rgb = numpy.zeros((10, 10, 3)); rgb[:, :2] = 0.9; rgb[:, 2:] = 0.2
index = numpy.full((10, 10), 1.0); index[:, :2] = 0
out["weighted"] = [w.metered_luma(rgb, index, {{"sky": 0.6, "subject": 0.4}}),
                   w.metered_luma(rgb, index, {{"sky": 0.4, "subject": 0.6}}),
                   w.metered_luma(rgb, None, {{}})]
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    mid, low = out["mid"]["result"]["exposure"], out["low"]["result"]["exposure"]
    for record, target in ((mid, 0.46), (low, 0.3)):
        assert "error" not in record, record
        assert record["mode"] == "auto" and record["target"] == target
        assert record["clamped"] is None and record["mask"] is True
        assert record["metered"] == pytest.approx(target, abs=0.01)
        assert record["probe"]["width"] == 480 and record["probe"]["height"] == 300
        assert record["profile"] == "daylight_street"
    assert low["ev"] < mid["ev"] - 0.3
    assert out["mid"]["exposure"] == pytest.approx(mid["ev"], abs=0.001)
    assert out["mid_final"] == pytest.approx(0.46, abs=0.04)
    assert out["low_final"] == pytest.approx(0.3, abs=0.04)
    for case in ("mid", "low"):
        assert out[case]["resolution"] == [640, 400, 16]  # the final render's own settings
        assert "probe" not in out[case]["files"] and not any(
            f.startswith("mask") for f in out[case]["files"]
        )
        assert out[case]["result"]["timings_s"]["probe_s"] > 0
    fixed = out["fixed"]
    assert "exposure" not in fixed["result"] and "probe_s" not in fixed["result"]["timings_s"]
    assert fixed["exposure"] == pytest.approx(-1.0)
    assert out["weighted"][0] == pytest.approx(0.9) and out["weighted"][1] == pytest.approx(0.2)
    assert out["weighted"][2] == pytest.approx(0.2)


def test_auto_contrast_aims_at_the_photographs_tonal_range():
    """agx_look "auto" is chosen on exposure "auto"'s probe: the meter carries the looks to try
    and the range to reach, the profile's calibrated range floor plus the margin, and its
    highlight ceiling."""
    from tetragon.rendering import (
        AUTO_CONTRAST_LOOKS,
        AUTO_CONTRAST_MARGIN,
        AUTO_CONTRAST_PROBE_BIAS,
    )

    aim = AUTO_CONTRAST_MARGIN - AUTO_CONTRAST_PROBE_BIAS

    with pytest.raises(ValidationError, match="exposure 'auto'"):
        RenderOptions(agx_look="auto")
    options = RenderOptions(exposure="auto", agx_look="auto")
    contrast = exposure_meter(options)["contrast"]
    floor = PROFILES["daylight_street"]["range"][0]
    assert contrast == {"looks": list(AUTO_CONTRAST_LOOKS),
                        "range": round(floor + aim, 3),
                        "clip_high": PROFILES["daylight_street"]["clip_high"][1]}  # fmt: skip
    assert "contrast" not in exposure_meter(RenderOptions(exposure="auto"))
    aerial = exposure_meter(RenderOptions(exposure="auto", agx_look="auto",
                                          gate_profile="aerial_oblique"))  # fmt: skip
    assert aerial["contrast"]["range"] == round(PROFILES["aerial_oblique"]["range"][0] + aim, 3)


def test_auto_contrast_takes_the_least_that_reaches_the_range_without_clipping():
    import importlib.util

    spec = importlib.util.spec_from_file_location("worker", WORKER)
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    flat = {"look": "medium_high_contrast", "range": 0.53, "clip_high": 0.0, "ev": 1}
    deeper = {"look": "high_contrast", "range": 0.61, "clip_high": 0.001, "ev": 2}
    deepest = {"look": "very_high_contrast", "range": 0.66, "clip_high": 0.002, "ev": 3}
    assert worker.chosen_contrast([flat, deeper, deepest], 0.625, 0.005) is deepest
    assert worker.chosen_contrast([flat, deeper, deepest], 0.60, 0.005) is deeper
    # A scene with range to spare keeps the least contrast.
    wide = [{**t, "range": t["range"] + 0.3} for t in (flat, deeper, deepest)]
    assert worker.chosen_contrast(wide, 0.625, 0.005)["look"] == "medium_high_contrast"
    # More contrast that clips is not taken; none reaching, the widest that doesn't clip.
    clipping = {**deepest, "clip_high": 0.02}
    assert worker.chosen_contrast([flat, deeper, clipping], 0.625, 0.005) is deeper
    assert worker.chosen_contrast([{**flat, "clip_high": 0.1}], 0.625, 0.005)["look"] == (
        "medium_high_contrast"
    )
    assert worker.agx_look_name("auto") == "AgX - Medium High Contrast"
    assert worker.agx_look_name("very_high_contrast") == "AgX - Very High Contrast"
