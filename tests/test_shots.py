"""Shots: cameras solved from the model's facades (photoreal render packs, step 5)."""

import math

import pytest

from tetragon.shots import SENSOR_MM, facades, hero_facade, place, solve


def wall(id, start, end, storey="ground", height=3000, **more):
    return dict(kind="wall", id=id, storey=storey, start=start, end=end, height_mm=height,
                role="exterior", **more)  # fmt: skip


def window(id, host, width=1200, height=1500):
    return dict(kind="window", id=id, host=host, width_mm=width, height_mm=height)


# A 20 x 10 m block, walls running anticlockwise, so their right (exterior) side is outside:
# the south front (y = 0) carries the windows; the west wall is a party wall; an upper storey
# repeats the south front, and a courtyard-side interior wall is not a facade.
PROJECT = dict(
    storeys=[dict(id="ground", elevation_mm=0), dict(id="first", elevation_mm=3000)],
    elements=[
        wall("south", [0, 0], [20000, 0]),
        wall("south-up", [0, 0], [20000, 0], storey="first"),
        wall("east", [20000, 0], [20000, 10000]),
        wall("north", [20000, 10000], [0, 10000]),
        wall("west", [0, 10000], [0, 0], party_wall=True),
        dict(
            kind="wall",
            id="inner",
            storey="ground",
            start=[5000, 5000],
            end=[15000, 5000],
            height_mm=3000,
            role="interior",
        ),  # fmt: skip
        *[window(f"w{i}", "south") for i in range(6)],
        *[window(f"u{i}", "south-up") for i in range(6)],
    ],
)


def test_facades_are_runs_of_exterior_walls_facing_out():
    runs = facades(PROJECT)
    assert [r["id"] for r in runs][0] == "south"  # the glazed, two-storey front
    south = runs[0]
    assert south["walls"] == ["south", "south-up"] and south["z"] == [0, 6]
    assert south["normal"] == pytest.approx([0, -1]) and south["bearing_deg"] == 180
    assert south["length_m"] == 20 and south["glazed_share"] == pytest.approx(21.6 / 120)
    by_id = {r["id"]: r for r in runs}
    assert set(by_id) == {"south", "east", "north"}  # no party wall, no interior wall
    assert by_id["east"]["normal"] == pytest.approx([1, 0]) and by_id["east"]["bearing_deg"] == 90
    assert by_id["north"]["normal"] == pytest.approx([0, 1])
    # The site's north angle turns bearings: at 90, north lies along model +x, so the
    # south front's -y faces east (as rendering.sun_direction has it).
    assert facades(PROJECT, 90)[0]["bearing_deg"] == 90
    assert hero_facade(runs, "east")["id"] == "east"
    assert hero_facade(runs, "south-up")["id"] == "south"
    with pytest.raises(ValueError, match="No exterior facade"):
        hero_facade(runs, "west")
    with pytest.raises(ValueError, match="no exterior walls"):
        hero_facade([], None)


def _half_fovs(lens, aspect):
    half = math.atan(SENSOR_MM / 2 / lens)
    return half, math.atan(math.tan(half) / aspect)


def test_an_elevation_is_straight_on_and_frames_the_facade():
    south = facades(PROJECT)[0]
    options, record = place("elevation", south, 1600, 1000)
    x, y, z = options["camera_location_m"]
    assert (x, z) == pytest.approx((10, 3)) and y < -20
    assert options["camera_target_m"] == pytest.approx([10, 0, 3])
    half_h, half_v = _half_fovs(100, 1.6)
    assert 2 * -y * math.tan(half_h) >= 20 * 1.1 and 2 * -y * math.tan(half_v) >= 6 * 1.1
    assert options["vertical_lines"] == "parallel" and record["lens_mm"] == 100


def test_a_street_eye_view_stands_on_the_suns_side():
    south = facades(PROJECT)[0]
    for sun_x, expected in ((1.0, 1), (-1.0, -1)):
        # A low sun from the south-east (or south-west), raking the south front.
        options, record = place("street_eye", south, 1600, 1000, (sun_x, -0.6, 0.2))
        x, y, z = options["camera_location_m"]
        assert z == pytest.approx(1.6) and y < 0
        # The front runs along +x: the camera stands to the sun's side of its normal.
        assert record["side"] == expected and (x - 10) * sun_x > 0
        bearing = math.degrees(math.atan2(abs(x - 10), -y))
        assert bearing == pytest.approx(32, abs=0.5)
        assert record["distance_m"] <= 60 and abs(record["shift"]) <= 0.35
        assert options["vertical_lines"] == "parallel" and record["lens_mm"] == 35
    # A long, tall facade needs a wider lens or a note.
    long = {**south, "start": [0, 0], "end": [200, 0], "length_m": 200, "z": [0, 40]}
    _, record = place("street_eye", long, 1600, 1000)
    assert record["lens_mm"] == 24 and record["notes"]


def test_an_aerial_oblique_keeps_the_horizon_out_and_the_sun_to_the_side():
    south = facades(PROJECT)[0]
    sun = (0.0, -0.8, 0.6)  # high in the south, over the front
    options, record = place("aerial_oblique", south, 1600, 900, sun)
    x, y, z = options["camera_location_m"]
    tx, ty, tz = options["camera_target_m"]
    pitch = math.degrees(math.atan2(z - tz, math.hypot(x - tx, y - ty)))
    half_v = math.degrees(_half_fovs(50, 1600 / 900)[1])
    assert pitch == pytest.approx(record["pitch_deg"], abs=0.01) and pitch > half_v + 3
    assert record["horizon"] == "out" and options["vertical_lines"] == "converging"
    assert 90 <= record["sun_off_camera_deg"] <= 150 and not record["notes"]
    assert z > 25  # the look gates read it as an aerial


def test_a_shot_frames_its_hero_facades_walls():
    options, record = solve(PROJECT, "street_eye", 1600, 1000)
    assert options["frame_element_ids"] == ["south", "south-up"]
    assert record["shot"] == "street_eye" and record["facade"]["id"] == "south"
    assert [a["id"] for a in record["alternatives"]] == ["north", "east"]
    with pytest.raises(ValueError, match="Unknown shot"):
        place("worms_eye", facades(PROJECT)[0], 100, 100)


def test_shot_options_validate():
    from pydantic import ValidationError

    from tetragon.rendering import RenderOptions

    assert RenderOptions().shot is None and RenderOptions().facade is None
    assert RenderOptions(shot="elevation", facade="south").facade == "south"
    for invalid in (
        {"facade": "south"},  # needs a shot
        {"shot": "drone"},
        {"shot": "street_eye", "camera_location_m": [0, 0, 2], "camera_target_m": [0, 9, 2]},
        {"shot": "street_eye", "camera_lens_mm": 35},
        {"shot": "aerial_oblique", "frame_element_ids": ["south"]},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_a_render_places_its_shot(tmp_path, project_data):
    """Publishing (a stub Blender): the shot's camera and framed walls reach the worker, the
    report keeps the placed camera in its options (without the shot) and the choice in
    `shot`; with a look, the sun is solved for the hero facade."""
    import json
    import subprocess
    from pathlib import Path
    from unittest.mock import patch

    from PIL import Image

    from tetragon.geodesy import to_utm32
    from tetragon.models import Project
    from tetragon.rendering import RenderOptions, render
    from tetragon.storage import Workspace, atomic_json

    project_data["elements"][0]["role"] = "exterior"  # a 6 m front facing -y (south)
    easting, northing = to_utm32(55.6759, 12.5698)
    # North turned 20 degrees: the front faces 200 (south-south-west).
    project_data["site"] = dict(
        origin_easting_m=easting, origin_northing_m=northing, north_angle_deg=-20
    )
    project = Project.model_validate(project_data)
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    mesh = dict(element_id="wall", role="brick", vertices=[], triangles=[])
    atomic_json(
        source / "render-mesh.json",
        dict(project_id=project.id, project_revision=0, meshes=[mesh]),
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    seen = []

    def blender(args, **kwargs):
        stage = Path(kwargs["cwd"])
        seen.append(json.loads((stage / "request.json").read_text()))
        Image.new("RGB", (320, 240), (120, 130, 140)).save(stage / "render.png")
        (stage / "result.json").write_text(json.dumps({"timings_s": {}}))
        return subprocess.CompletedProcess(args, 0)

    small = {"width": 320, "height": 240, "keep_scene": False}
    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with patch("tetragon.rendering.subprocess.run", side_effect=blender):
            plain = render(ws, project.id, source.name, {**small, "shot": "elevation"})
            golden = render(
                ws,
                project.id,
                source.name,
                {**small, "shot": "street_eye", "look": "summer-golden"},
            )
    request = seen[0]
    assert request["shot"] is None and request["frame_element_ids"] == ["wall"]
    x, y, z = request["camera_location_m"]
    assert x == pytest.approx(3) and y < -5 and request["camera_lens_mm"] == 100
    assert plain["shot"]["shot"] == "elevation" and plain["shot"]["facade"]["id"] == "wall"
    assert plain["shot"]["facade"]["bearing_deg"] == pytest.approx(200)
    assert plain["options"]["camera_target_m"] == request["camera_target_m"]
    assert RenderOptions.model_validate(plain["options"]).shot is None
    # With the golden look the sun rakes the front from the side: September (it never has
    # June's evening sun at 2-6 degrees, 35-70 off its normal).
    assert golden["look"]["sun"]["facade_bearing_deg"] == pytest.approx(200)
    assert golden["look"]["sun"]["month"] == 9 and golden["look"]["sun"]["given_up"] == []
    assert golden["shot"]["side"] in (1, -1) and golden["shot"]["lens_mm"] in (35, 28, 24)
    sun_x = seen[1]["sun_position"]["direction"][0]
    camera_x = seen[1]["camera_location_m"][0]
    assert (camera_x - 3) * sun_x > 0  # the camera stands on the sun's side


def test_a_shot_frames_what_rises_over_its_facade():
    from tetragon.shots import facade_top

    south = facades(PROJECT)[0]
    meshes = [
        # A ridge 9 m up, 5 m behind the front; a tower 30 m up but 40 m behind it; a mast in
        # front of the next block along.
        dict(vertices=[(4, 5, 9.0), (16, 5, 9.0)]),
        dict(vertices=[(10, 40, 30.0)]),
        dict(vertices=[(25, -1, 50.0)]),
    ]
    assert facade_top(meshes, south) == 9.0
    assert facade_top([], south) is None
    low, _ = place("elevation", south, 1600, 1000)
    high, record = place("elevation", south, 1600, 1000, top_m=30.0)
    assert high["camera_target_m"][2] == pytest.approx(15)  # the middle of 0..30
    assert high["camera_location_m"][1] < low["camera_location_m"][1]  # farther out to fit
