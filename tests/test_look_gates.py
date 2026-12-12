"""Look gates in report mode: the final image measured, checked against its profile's bands
(calibrated on photographs where measured, else drafts) and recorded in the render's report,
never blocking it (photoreal render packs, step 2)."""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image
from pydantic import ValidationError

from tetragon.look_gates import PROFILES, evaluate, infer_profile, recheck
from tetragon.rendering import RenderOptions, find_blender, render
from tetragon.storage import Workspace, atomic_json

WORKER = str(Path("src/tetragon/blender_worker.py").resolve())
SITE = Path("site/images").resolve()

# The research report's section 1 table, measured with Pillow and numpy on the site's JPEGs:
# mean, p5, p50, p95 luma, clipped highlights and crushed shadows (fractions), mean
# saturation, colourfulness M and the pale share.
REPORTED = {
    "raadhus-aerial.jpg": (0.711, 0.440, 0.762, 0.873, 0.0002, 0.0, 0.094, 22.3, 0.581),
    "raadhus-boulevard.jpg": (0.588, 0.175, 0.706, 0.827, 0.0001, 0.0018, 0.260, 40.8, 0.101),
    "raadhus-blue-hour.jpg": (0.378, 0.045, 0.485, 0.627, 0.0019, 0.0139, 0.416, 52.5, 0.006),
}
KEYS = ("mean_luma", "p5", "p50", "p95", "clip_high", "clip_low", "mean_saturation")


def frame(values):
    mean, p5, p50, p95, high, low, saturation, m, pale = values
    return {
        "frame": dict(
            mean_luma=mean,
            p5=p5,
            p50=p50,
            p95=p95,
            range=round(p95 - p5, 4),
            clip_high=high,
            clip_low=low,
            mean_saturation=saturation,
            colourfulness=m,
            pale=pale,
        )
    }


def _blender_probe(blender, probe, timeout=600):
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


def test_gate_options_default_to_report_and_validate():
    defaults = RenderOptions()
    assert defaults.gates == "report" and defaults.gate_profile is None
    options = RenderOptions(gates="off", gate_profile="aerial_oblique")
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    old = json.loads(RenderOptions().model_dump_json())
    for key in ("gates", "gate_profile"):
        old.pop(key)
    assert RenderOptions.model_validate(old).gates == "report"
    for invalid in ({"gates": "enforce"}, {"gates": "on"}, {"gate_profile": "sunset"}):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_calibrated_bands_score_the_site_renders_as_the_review_did():
    """The research review's verdicts, under the bands calibrated on photographs: the
    washed-out aerial fails on its mean, dark anchor, range and pale share; the boulevard and
    the blue hour pass their whole-frame bands. Its colourfulness (22.3) no longer fails: real
    Skråfoto obliques measure 12.7 to 22.6 (look_gates.CALIBRATION), so the aerial's fault is
    its brightness and haze, not its colour."""
    aerial = evaluate(frame(REPORTED["raadhus-aerial.jpg"]), "aerial_oblique")
    assert set(aerial["failed"]) == {"mean_luma", "p5", "range", "pale"}
    assert not aerial["passed"] and aerial["fixes"]["pale"].startswith("pale")
    boulevard = evaluate(frame(REPORTED["raadhus-boulevard.jpg"]), "daylight_street")
    assert boulevard["passed"] and boulevard["calibrated"] is True
    calibrated = {g["gate"] for g in boulevard["gates"] if g["calibrated"]}
    assert calibrated == {"mean_luma", "p5", "range", "colourfulness", "pale"}
    # No mask: the model and glass gates are not measured, not passed.
    assert set(boulevard["not_measured"]) == {
        "subject_clip_high",
        "glass_spread",
        "glass_ratio",
        "glass_structure",
    }
    assert evaluate(frame(REPORTED["raadhus-blue-hour.jpg"]), "blue_hour")["passed"]
    # The review's flat glass on the boulevard: brighter than the brick, no spread.
    glassy = {
        **frame(REPORTED["raadhus-boulevard.jpg"]),
        "glass": {"ratio": 1.8, "spread": 0.0, "structure": 0.0},
    }
    assert set(evaluate(glassy, "daylight_street")["failed"]) == {
        "glass_ratio",
        "glass_spread",
        "glass_structure",
    }
    with pytest.raises(ValueError, match="Unknown gate profile"):
        evaluate(glassy, "noon")
    assert set(PROFILES) == {
        "daylight_street",
        "aerial_oblique",
        "overcast",
        "blue_hour",
        "interior",
    }


def test_profile_is_inferred_from_the_sun_and_camera():
    assert infer_profile({}) == "daylight_street"
    assert infer_profile({}, {"elevation_deg": -5}) == "blue_hour"
    assert infer_profile({}, {"elevation_deg": -1}) == "daylight_street"
    aerial = {"camera_location_m": [-120, 52, 85], "camera_target_m": [-4, 102, 20]}
    assert infer_profile(aerial) == "aerial_oblique"
    street = {"camera_location_m": [-106, 76, 1.65], "camera_target_m": [-14, 100, 42]}
    assert infer_profile(street) == "daylight_street"
    # Height counts from the terrain.
    assert infer_profile({**aerial, "terrain_elevation_m": 70}) == "daylight_street"


def _publish(tmp_path, project, options, metrics):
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
        result = {"timings_s": {}, **({"look_metrics": metrics} if metrics else {})}
        (stage / "result.json").write_text(json.dumps(result))
        return subprocess.CompletedProcess(args, 0)

    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with patch("tetragon.rendering.subprocess.run", side_effect=blender):
            return ws, render(ws, project.id, source.name, options)


def test_a_render_reports_its_look_gates_and_rechecks(tmp_path, project, capsys):
    """The worker's metrics go into the report's look_gates with the inferred (or given)
    profile, never blocking; gates "off" records none; a render rechecks against another
    profile from its stored metrics, also from the CLI."""
    small = {"width": 320, "height": 240, "samples": 8, "keep_scene": False}
    metrics = frame(REPORTED["raadhus-aerial.jpg"])
    ws, result = _publish(tmp_path / "a", project, small, metrics)
    gates = result["look_gates"]
    assert "look_metrics" not in result
    assert gates["mode"] == "report" and gates["profile"] == "daylight_street"
    assert gates["profile_source"] == "inferred" and gates["metrics"] == metrics
    assert not gates["passed"] and "pale" in gates["failed"]  # published all the same
    assert Path(result["image"]).is_file()
    stored = json.loads((Path(result["directory"]) / "report.json").read_text())
    assert stored["look_gates"] == gates
    again = recheck(ws, project.id, result["render_id"], "aerial_oblique")
    assert again["profile"] == "aerial_oblique" and again["profile_source"] == "user"
    assert set(again["failed"]) == {"mean_luma", "p5", "range", "pale"}
    assert recheck(ws, project.id, result["render_id"])["profile"] == "daylight_street"
    with pytest.raises(ValueError, match="No render"):
        recheck(ws, project.id, "20260101T000000-00000000")
    with pytest.raises(ValueError):
        recheck(ws, project.id, "../x")

    from tetragon import cli

    with patch("sys.argv", ["tetragon", "--workspace", str(ws.root), "render-gates",
                            project.id, result["render_id"], "--profile", "blue_hour"]):  # fmt: skip
        cli.main()
    printed = json.loads(capsys.readouterr().out)
    assert printed["profile"] == "blue_hour" and printed["render_id"] == result["render_id"]

    _, given = _publish(tmp_path / "b", project, {**small, "gate_profile": "overcast"}, metrics)
    assert given["look_gates"]["profile"] == "overcast"
    assert given["look_gates"]["profile_source"] == "user"
    _, off = _publish(tmp_path / "c", project, {**small, "gates": "off"}, None)
    assert "look_gates" not in off
    with pytest.raises(ValueError, match="no look metrics"):
        recheck(ws.__class__(tmp_path / "c"), project.id, off["render_id"])
    _, failed = _publish(tmp_path / "d", project, small, {"error": "OSError: disk"})
    assert failed["look_gates"] == {"mode": "report", "error": "OSError: disk"}


def test_image_metrics_measure_synthetic_and_site_images_in_blender(tmp_path):
    """The worker's image_metrics on synthetic images with known answers, on glass windows in
    an index mask, and on the site's renders, against the research report's own measurements
    of them (Pillow's JPEG decoding, Blender's here). Skipped without Blender."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    for name in REPORTED:
        assert (SITE / name).is_file(), name
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import numpy
import OpenImageIO as oiio
spec = importlib.util.spec_from_file_location("w", {WORKER!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
out = {{}}
grey = numpy.full((40, 60, 3), 0.5)
out["grey"] = w.image_metrics(grey)
split = numpy.zeros((40, 60, 3)); split[:20] = 1.0
out["split"] = w.image_metrics(split)
out["red"] = w.image_metrics(numpy.tile([1.0, 0.0, 0.0], (40, 60, 1)))
# Glass: eight windows in a wall of luma 0.4. Their means rise along the frame (a trend the
# spread ignores) or alternate (a spread); one window is too small to count.
index = numpy.zeros((60, 200)); index[10:50] = w.GATE_SUBJECT
rgb = numpy.zeros((60, 200, 3)); rgb[10:50] = 0.4
def windows(level):
    image, mask = rgb.copy(), index.copy()
    for k in range(8):
        x = 10 + 22 * k
        mask[20:36, x:x + 10] = w.GATE_GLASS + k
        image[20:36, x:x + 10] = level(k)
        if k % 2:  # structure in odd windows, their means kept
            image[20:36, x:x + 5] *= 0.6
            image[20:36, x + 5:x + 10] *= 1.4
    mask[45:47, 190:192] = w.GATE_GLASS + 9
    return w.image_metrics(image, mask)
out["trend"] = windows(lambda k: 0.3 + 0.02 * k)
out["alternate"] = windows(lambda k: 0.3 + 0.2 * (k % 2))
site = {{}}
for name in {list(REPORTED)!r}:
    pixels = oiio.ImageBuf({str(SITE)!r} + "/" + name).get_pixels(oiio.FLOAT)
    site[name] = w.image_metrics(pixels)["frame"]
out["site"] = site
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    grey = out["grey"]["frame"]
    assert grey["mean_luma"] == pytest.approx(0.5) and grey["range"] == 0
    assert grey["clip_high"] == 0 and grey["clip_low"] == 0 and grey["colourfulness"] == 0
    assert grey["mean_saturation"] == 0 and grey["pale"] == 0
    assert "shares" not in out["grey"]
    split = out["split"]["frame"]
    assert split["clip_high"] == 0.5 and split["clip_low"] == 0.5 and split["pale"] == 0.5
    # A flat red: no spread, all mean (rg 255, yb 127.5).
    assert out["red"]["frame"]["colourfulness"] == pytest.approx(
        0.3 * (255**2 + 127.5**2) ** 0.5, abs=0.01
    )
    # The frame less its sky: the wall and its windows, rows 10 to 50 of 60.
    ground = out["trend"]["ground"]
    # The sky rows are black here: left out, the ground reads brighter than the frame.
    assert ground["mean_luma"] > out["trend"]["frame"]["mean_luma"]
    assert ground["p50"] == pytest.approx(0.4, abs=0.01) and "ground" not in out["grey"]
    for case in ("trend", "alternate"):
        assert out[case]["glass"]["windows"] == 8
        assert out[case]["shares"]["sky"] == pytest.approx(1 / 3, abs=0.01)
        assert out[case]["glass"]["structure"] == pytest.approx(0.5)
    assert out["trend"]["glass"]["spread"] < 0.01
    assert out["alternate"]["glass"]["spread"] > 0.08
    assert out["trend"]["glass"]["ratio"] == pytest.approx(0.4 / 0.4, abs=0.1)
    for name, values in REPORTED.items():
        got = out["site"][name]
        for key, value in zip(KEYS, values, strict=False):
            tolerance = 0.002 if key.startswith("clip") else 0.006
            assert got[key] == pytest.approx(value, abs=tolerance), (name, key)
        assert got["colourfulness"] == pytest.approx(values[7], abs=0.6), name
        assert got["pale"] == pytest.approx(values[8], abs=0.006), name


def test_gates_measure_the_render_and_leave_it_unchanged_in_blender(tmp_path):
    """Runs the worker's main() on a wall with two windows: with gates off and in report mode
    (also supersampled, also with a finish) the PNG is the same, pixel for pixel; report mode
    measures it, the mask finding sky, model and both windows, and leaves no mask behind.
    Skipped without Blender."""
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
    common = dict(
        width=320, height=240, samples=8, device="cpu", context="courtyard", keep_scene=False
    )
    cases = {
        "off": RenderOptions(**common, gates="off"),
        "report": RenderOptions(**common),
        "off2": RenderOptions(**common, gates="off", supersample=2, vignette=0.1),
        "report2": RenderOptions(**common, supersample=2, vignette=0.1),
        "off3": RenderOptions(**common, gates="off", lens_distortion=0.03),
        "report3": RenderOptions(**common, lens_distortion=0.03),
    }
    for name, options in cases.items():
        directory = tmp_path / name
        (directory / "assets").mkdir(parents=True)
        (directory / "mesh.json").write_text(json.dumps(mesh))
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {WORKER!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root = Path({str(tmp_path)!r})
out = {{}}
for case in {list(cases)!r}:
    w.main(root / case)
    scene = bpy.context.scene
    group = scene.compositing_node_group
    out[case] = dict(
        compositor=sorted(n.type for n in group.nodes) if group else None,
        index_pass=scene.view_layers[0].use_pass_object_index,
        indices=sorted({{o.pass_index for o in bpy.data.objects}}),
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.lights, bpy.data.worlds,
                       bpy.data.images, bpy.data.meshes, bpy.data.node_groups):
        for item in list(collection):
            collection.remove(item)
    bpy.context.scene.compositing_node_group = None
print("RESULT" + json.dumps(out))
"""
    )
    scenes = _blender_probe(blender, probe)
    # The gates leave no trace in the scene (nor in its .blend, saved before them).
    assert scenes["report"] == scenes["off"] == dict(compositor=None, index_pass=False, indices=[0])
    assert (
        scenes["report2"] == scenes["off2"] and "OUTPUT_FILE" not in scenes["report2"]["compositor"]
    )
    assert scenes["report3"] == scenes["off3"]
    for plain, gated in (("off", "report"), ("off2", "report2"), ("off3", "report3")):
        a = Image.open(tmp_path / plain / "render.png")
        b = Image.open(tmp_path / gated / "render.png")
        assert a.size == b.size == (320, 240)
        assert a.tobytes() == b.tobytes(), (plain, gated)
        assert not list((tmp_path / gated).glob("mask*"))
        off = json.loads((tmp_path / plain / "result.json").read_text())
        assert "look_metrics" not in off and "metrics_s" not in off["timings_s"]
        metrics = json.loads((tmp_path / gated / "result.json").read_text())["look_metrics"]
        assert set(metrics) == {"frame", "ground", "shares", "subject", "glass"}, metrics
        # The frame less its sky measures the model and context alone.
        assert metrics["ground"]["mean_luma"] != metrics["frame"]["mean_luma"]
        assert metrics["shares"]["sky"] > 0.05 and metrics["shares"]["subject"] > 0.1
        assert metrics["shares"]["glass"] > 0.01 and metrics["glass"]["windows"] == 2
        assert 0 < metrics["frame"]["mean_luma"] < 1


def test_calibrated_bands_span_what_the_photographs_measured():
    """Each calibrated gate's band is its photographs' span as CALIBRATION records it: a
    two-sided gate their 5th to 95th percentile, a floor the 5th, a ceiling the 95th; the
    defect gates stay stricter than the photographs, which clip and crush more."""
    from tetragon.look_gates import CALIBRATION

    rules = {"mean_luma": "both", "p5": "ceiling", "range": "floor", "colourfulness": "floor",
             "pale": "ceiling"}  # fmt: skip
    for profile, record in CALIBRATION.items():
        for gate, (p5, _, p95) in record["gates"].items():
            low, high = PROFILES[profile][gate]
            if rules[gate] in ("both", "floor"):
                assert low == pytest.approx(p5, abs=0.006), (profile, gate)
            if rules[gate] in ("both", "ceiling"):
                assert high == pytest.approx(p95, abs=0.006), (profile, gate)
            assert (low is None) == (rules[gate] == "ceiling"), (profile, gate)
        for gate, (_, _, p95) in record["defects"].items():
            assert PROFILES[profile][gate][1] <= max(p95, 0.02), (profile, gate)


def test_the_calibration_script_proposes_bands_by_the_same_rules():
    import sys

    sys.path.insert(0, "scripts")
    from calibrate_look_gates import bands, percentile

    assert percentile([1, 2, 3, 4], 50) == 2.5
    photos = {f"p{i}": {"frame": {"mean_luma": i / 100, "range": i / 100, "pale": i / 100}}
              for i in range(1, 101)}  # fmt: skip
    proposed = bands({"daylight_street": photos})["daylight_street"]
    # numpy's linear percentiles: the 5th of 0.01..1.00 is 0.0595, the 95th 0.9505.
    assert proposed["mean_luma"]["p5"] == 0.0595 and proposed["mean_luma"]["p95"] == 0.9505
    assert proposed["mean_luma"]["band"] == pytest.approx((0.0595, 0.9505), abs=0.001)
    assert proposed["range"]["band"][0] == pytest.approx(0.0595, abs=0.001)
    assert proposed["range"]["band"][1] is None
    assert proposed["pale"]["band"] == (None, 0.9505)
    assert "colourfulness" not in proposed  # unmeasured: no band proposed


def test_the_aerial_gates_read_the_frame_less_its_sky():
    """look_gates.SOURCES: the aerial profile's realism gates, calibrated on obliques with no
    sky, read image_metrics' "ground" when a render has its mask, the frame otherwise; other
    profiles read the frame. The Rådhus iconic aerial, over half sky, measures as the obliques do
    once its sky is left out."""
    sky_heavy = {
        "frame": {"mean_luma": 0.595, "p5": 0.24, "range": 0.54, "clip_high": 0.0,
                  "clip_low": 0.0, "colourfulness": 36.7, "pale": 0.135},
        "ground": {"mean_luma": 0.45, "p5": 0.2, "range": 0.55, "clip_high": 0.0,
                   "clip_low": 0.0, "colourfulness": 20.0, "pale": 0.08},
    }  # fmt: skip
    aerial = evaluate(sky_heavy, "aerial_oblique")
    assert aerial["passed"], aerial["failed"]
    rows = {g["gate"]: g for g in aerial["gates"]}
    assert rows["mean_luma"]["from"] == "ground" and rows["mean_luma"]["value"] == 0.45
    assert rows["clip_high"]["from"] == "frame"  # defects judge the whole frame
    framed = evaluate({"frame": sky_heavy["frame"]}, "aerial_oblique")
    assert "mean_luma" in framed["failed"] and framed["gates"][0]["from"] == "frame"
    street = evaluate(sky_heavy, "daylight_street")
    assert all(g["from"] != "ground" for g in street["gates"])
