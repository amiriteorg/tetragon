"""Gutter runs: one gutter along a roof's connected eaves, as Revit's Roof: Gutter runs one
along edges that meet (placing.eave_runs, Sweep.gutter_eaves, tetragon.gutter_runs)."""

import json
import math

import pytest
from pydantic import ValidationError

from tetragon import gutter_runs, placing
from tetragon.families import PRESETS
from tetragon.models import Project, Sweep
from tetragon.properties import deletion

HALF_ROUND = PRESETS["half-round-gutter"]["profile"]  # 150 wide, rims at y 0, centred on x 0
ROOF = {"kind": "roof", "id": "r", "storey": "g", "origin": [0, 0], "length_mm": 6000,
        "width_mm": 4000, "eaves_mm": 3000, "pitch_deg": 45, "thickness_mm": 200,
        "overhang_mm": 400}  # fmt: skip
L_OUTLINE = [[0, 0], [8000, 0], [8000, 3000], [4000, 3000], [4000, 6000], [0, 6000]]
T_OUTLINE = [[0, 0], [9000, 0], [9000, 3000], [6000, 3000], [6000, 7000], [3000, 7000],
             [3000, 3000], [0, 3000]]  # fmt: skip


def names(roof, eaves=None):
    return [([e["edge"] for e in run], c) for run, c in placing.eave_runs(roof, eaves)]


def run_record(roof, run, **extra):
    return {"kind": "gutter", "id": "g", "storey": roof["storey"], "profile": HALF_ROUND,
            **run, **extra}  # fmt: skip


def project(*elements):
    return {"id": "p", "name": "P",
            "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            "elements": list(elements)}  # fmt: skip


def test_runs_join_the_eaves_that_meet_and_gables_break_them():
    # A gable drains to its two long sides, apart; a hip and a flat roof all round.
    assert names(dict(ROOF, roof_type="gable")) == [(["low"], False), (["high"], False)]
    assert names(dict(ROOF, roof_type="mono")) == [(["low"], False)]
    loop = [(["low", "end", "high", "start"], True)]
    assert names(dict(ROOF, roof_type="hip")) == loop
    assert names(dict(ROOF, roof_type="flat", pitch_deg=0)) == loop
    # An L outline slopes all round, a run round all six edges; gables break it in two.
    outline = dict(ROOF, roof_type="outline", outline=L_OUTLINE)
    assert names(outline) == [([f"edge{i}" for i in range(6)], True)]
    gabled = dict(outline, gable_edges=[1, 4])
    assert names(gabled) == [(["edge5", "edge0"], False), (["edge2", "edge3"], False)]
    # A T's stem ends in a gable: one run from it round the head back to it.
    tee = dict(ROOF, roof_type="outline", outline=T_OUTLINE, gable_edges=[4])
    assert names(tee) == [(["edge5", "edge6", "edge7", "edge0", "edge1", "edge2", "edge3"], False)]
    # Some eaves only: the others break the run.
    assert names(dict(ROOF, roof_type="hip"), ["low", "end", "start"]) == [
        (["start", "low", "end"], False)
    ]
    with pytest.raises(ValueError, match="Roof r has no eave edge9"):
        placing.eave_runs(dict(ROOF, roof_type="hip"), ["edge9"])


def test_a_run_turns_its_corners_where_its_eaves_gutters_cross():
    hip = dict(ROOF, roof_type="hip")
    (run,) = placing.eave_run_gutters(hip, HALF_ROUND)
    # Each eave's gutter as eave_gutter hangs it (centre 37.5 outside the overhang's edge, rim
    # at the plumb cut's foot), meeting the next at the corners: closed round the roof.
    z = round(2600 - 200 * 2**0.5, 1)
    assert run == {
        "path": [[-437.5, -437.5, z], [6437.5, -437.5, z], [6437.5, 4437.5, z],
                 [-437.5, 4437.5, z], [-437.5, -437.5, z]],
        "gutter_eaves": ["low", "end", "high", "start"],
    }  # fmt: skip
    # Every segment lies on its eave's own gutter line, at its height.
    eaves = {e["edge"]: e for e in placing.roof_eaves(hip)}
    for name, a, b in zip(run["gutter_eaves"], run["path"], run["path"][1:], strict=False):
        (x0, y0, z0), (x1, y1, _) = placing.eave_gutter(eaves[name], HALF_ROUND)
        for x, y, z in (a, b):
            assert abs((x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)) < 1e-6 and z == z0
    # No overhang: nothing to tuck the gutter under, so its back is at the roof's edge, clear of
    # the walls under it (tucked a quarter in, it stood 37.5 mm inside them).
    (bare,) = placing.eave_run_gutters(dict(hip, overhang_mm=0), HALF_ROUND)
    assert bare["path"][0][:2] == [-75, -75] and bare["path"][2][:2] == [6075, 4075]
    (short,) = placing.eave_run_gutters(dict(hip, overhang_mm=20), HALF_ROUND)
    assert short["path"][0][:2] == [-20 - 55, -20 - 55]  # tucked as far as it overhangs
    # Two Cut - Plumb: on the fascia, its back against it (75 out), its rim at the fascia's foot.
    (fascia,) = placing.eave_run_gutters(dict(hip, rafter_cut="two_cut_plumb"), HALF_ROUND)
    assert fascia["path"][0] == [-475, -475, 2580] and fascia["path"][1] == [6475, -475, 2580]
    # A gable's runs end square at the verges' overhang.
    low, high = placing.eave_run_gutters(dict(ROOF, roof_type="gable"), HALF_ROUND)
    assert low["path"] == [[-400, -437.5, z], [6400, -437.5, z]] and low["gutter_eaves"] == ["low"]
    assert high["path"] == [[6400, 4437.5, z], [-400, 4437.5, z]]
    # Turned with its roof.
    (turned,) = placing.eave_run_gutters(dict(hip, rotation_deg=90), HALF_ROUND)
    assert turned["path"][0][:2] == [437.5, -437.5] and turned["path"][1][:2] == [437.5, 6437.5]


def test_an_outline_run_mitres_its_inner_corners_too():
    outline = dict(ROOF, roof_type="outline", outline=L_OUTLINE, overhang_mm=500)
    (run,) = placing.eave_run_gutters(outline, HALF_ROUND)
    z = run["path"][0][2]
    # The L's inner corner (4000, 3000): the overhang's mitred corner 500 out from both edges,
    # the gutter 37.5 further.
    assert [p[:2] for p in run["path"]] == [
        [-537.5, -537.5], [8537.5, -537.5], [8537.5, 3537.5], [4537.5, 3537.5],
        [4537.5, 6537.5], [-537.5, 6537.5], [-537.5, -537.5],
    ]  # fmt: skip
    assert all(p[2] == z for p in run["path"])
    # Gables at the wing's end and the long side: two runs, each from verge to verge.
    first, second = placing.eave_run_gutters(dict(outline, gable_edges=[1, 4]), HALF_ROUND)
    assert first["gutter_eaves"] == ["edge5", "edge0"]
    assert [p[:2] for p in first["path"]] == [[-537.5, 6500], [-537.5, -537.5], [8500, -537.5]]
    assert [p[:2] for p in second["path"]] == [[8500, 3537.5], [4537.5, 3537.5], [4537.5, 6500]]
    # A T with no overhang: four inner and outer corners, each where the lines cross.
    tee = dict(
        ROOF, roof_type="outline", outline=T_OUTLINE, overhang_mm=0, rafter_cut="two_cut_plumb"
    )
    (run,) = placing.eave_run_gutters(tee, HALF_ROUND)
    assert [p[:2] for p in run["path"]][:5] == [
        [-75, -75], [9075, -75], [9075, 3075], [6075, 3075], [6075, 7075]
    ]  # fmt: skip
    for record in (run, first, second):
        Sweep.model_validate(run_record(outline, record))


def test_a_run_record_validates_its_eaves_corners_and_outlets():
    hip = dict(ROOF, roof_type="hip")
    (run,) = placing.eave_run_gutters(hip, HALF_ROUND)
    Project.model_validate(project(hip, run_record(hip, run)))
    with pytest.raises(ValidationError, match="Only a gutter runs along eaves"):
        Sweep.model_validate(run_record(hip, run, kind="cornice"))
    with pytest.raises(ValidationError, match="one path segment per eave"):
        Sweep.model_validate(run_record(hip, run, gutter_eaves=["low", "end"]))
    sloped = [list(p) for p in run["path"]]
    sloped[1][2] += 20
    with pytest.raises(ValidationError, match="A gutter run is horizontal"):
        Sweep.model_validate(run_record(hip, dict(run, path=sloped)))
    # A U's bottom shorter than the profile can turn both its corners in.
    step = [[0, 0, 0], [3000, 0, 0], [3000, 100, 0], [0, 100, 0]]
    with pytest.raises(ValidationError, match="Segment 2 of the gutter run is too short"):
        Sweep.model_validate(run_record(hip, {"path": step, "gutter_eaves": ["a", "b", "c"]}))

    # Outlets anywhere along it, clear of its corners' mitres: 75 + 45.5 from a square corner.
    def with_outlets(*offsets, record=run):
        outlets = [{"offset_mm": o, "diameter_mm": 91} for o in offsets]
        return Sweep.model_validate(run_record(hip, record, gutter_outlets=outlets))

    with_outlets(91, 6875 - 91, 6875 + 91, 6875 + 4875 - 91, 3000, 9000)
    for offset in (90, 6875 - 90, 6875, 6875 + 90):
        with pytest.raises(ValidationError, match="clear of its corners and ends"):
            with_outlets(offset)
    with pytest.raises(ValidationError, match="must not overlap"):
        with_outlets(3000, 3080)
    # An open run's ends are stop-ends: 2 mm inside them and the bore's radius.
    (low, _) = placing.eave_run_gutters(dict(ROOF, roof_type="gable"), HALF_ROUND)
    with_outlets(47.5, 6800 - 47.5, record=low)
    with pytest.raises(ValidationError, match="clear of its corners and ends"):
        with_outlets(47, record=low)
    # A gutter without eaves keeps its old rule: straight, horizontal, outlets inside its ends.
    straight = {"kind": "gutter", "id": "s", "storey": "g", "profile": HALF_ROUND,
                "path": [[0, 0, 0], [3000, 0, 0]],
                "gutter_outlets": [{"offset_mm": 46, "diameter_mm": 90}]}  # fmt: skip
    Sweep.model_validate(straight)
    with pytest.raises(ValidationError, match="Outlets require a straight, horizontal gutter"):
        Sweep.model_validate(dict(straight, path=[[0, 0, 0], [3000, 0, 0], [3000, 3000, 0]]))


def test_older_gutters_read_write_and_build_as_before():
    """A gutter without `gutter_eaves` writes no such field, keeps the old outlet rule and is
    swept as before (round transitions, open ends): freecad_native.sweep_shape takes the run's
    path only for a gutter with eaves."""
    old = {"kind": "gutter", "id": "g", "storey": "g", "profile": HALF_ROUND,
           "path": [[0, 0, 2500], [4000, 0, 2500], [4000, 3000, 2500]]}  # fmt: skip
    saved = Project.model_validate(project(old)).model_dump(mode="json")
    assert "gutter_eaves" not in saved["elements"][0]
    assert saved == json.loads(json.dumps(saved))  # a plain JSON round trip
    assert Project.model_validate(saved).model_dump(mode="json") == saved
    from pathlib import Path

    import tetragon

    source = (Path(tetragon.__file__).parent / "freecad_native.py").read_text()
    body = source[source.index("def sweep_shape(") :]
    body = body[: body.index("\ndef ")]
    assert 'if spec.get("kind") == "gutter" and spec.get("gutter_eaves"):' in body


def test_a_run_is_its_roofs_and_follows_it():
    hip = dict(ROOF, roof_type="hip")
    (run,) = placing.eave_run_gutters(hip, HALF_ROUND)
    outlets = [
        {"offset_mm": 300, "diameter_mm": 91},
        {"offset_mm": 6875 + 4875 + 500, "diameter_mm": 91},
    ]
    record = Sweep.model_validate(run_record(hip, run, gutter_outlets=outlets)).model_dump(
        mode="json"
    )
    elements = [hip, record]
    assert placing.hosted_gutters(elements, hip) == [(record, ("low", "end", "high", "start"))]
    assert placing.gutter_eave(hip, record) is None  # a single eave's gutter only
    # Deleting the roof deletes its gutters, as Revit does.
    assert set(deletion(elements, ["r"])[0]) == {"r", "g"}
    # A shallower pitch and a longer overhang: the run follows, round the new eaves.
    after = dict(hip, pitch_deg=30, overhang_mm=600)
    (moved,) = placing.gutters_following(elements, [after])
    (expected,) = placing.eave_run_gutters(after, HALF_ROUND)
    assert moved["path"] == expected["path"] and moved["gutter_eaves"] == run["gutter_eaves"]
    # Its outlets keep their distance from the nearer corner: 300 from the start, 500 past the
    # third corner.
    third = gutter_runs.length(expected["path"][:3])
    assert [o["offset_mm"] for o in moved["gutter_outlets"]] == [300, round(third + 500, 1)]
    Sweep.model_validate(moved)
    assert placing.hosted_gutters([after, moved], after)[0][0] is moved
    # Two Cut - Plumb: onto the fascia.
    (fascia,) = placing.gutters_following(elements, [dict(hip, rafter_cut="two_cut_plumb")])
    assert fascia["path"][0][:2] == [-475, -475]
    # A hip made a gable no longer runs round: the run stays where it was.
    assert placing.gutters_following(elements, [dict(hip, roof_type="gable")]) == []
    # A run moved off its eaves is no longer the roof's.
    off = dict(record, path=[[x + 10, y, z] for x, y, z in record["path"]])
    assert placing.hosted_gutters([hip, off], hip) == []
    # Part of a run, along some of the eaves, is the roof's too.
    (part,) = placing.eave_run_gutters(hip, HALF_ROUND, ["low", "end"])
    assert placing.hosted_gutters([hip, run_record(hip, part)], hip)[0][1] == ("low", "end")


def test_split_element_keeps_each_part_of_a_run_on_its_eaves():
    hip = dict(ROOF, roof_type="hip")
    (run,) = placing.eave_run_gutters(hip, HALF_ROUND)
    record = run_record(hip, run, id="gutter_1",
                        gutter_outlets=[{"offset_mm": 300, "diameter_mm": 91}])  # fmt: skip
    elements = [hip, record]
    # Round the roof it has no ends: one cut opens it, one run from the cut round to it.
    (opened,), removed, _ = placing.split(elements, "gutter_1", (3000, -437.5))
    assert removed == [] and opened["id"] == "gutter_1"
    assert opened["gutter_eaves"] == ["low", "end", "high", "start", "low"]
    assert opened["path"][0][:2] == [3000, -437.5] and opened["path"][-1][:2] == [3000, -437.5]
    assert opened["gutter_outlets"] == [{"offset_mm": 23500 - 3437.5 + 300, "diameter_mm": 91}]
    Sweep.model_validate(opened)
    # Open, it splits in two, each with stop-ends at the cut.
    (low, high) = placing.eave_run_gutters(dict(hip, roof_type="gable"), HALF_ROUND)
    gutter = run_record(hip, low, id="gutter_1")
    (a, b), _, _ = placing.split([gutter], "gutter_1", (2000, -437.5))
    assert a["gutter_eaves"] == ["low"] and b["gutter_eaves"] == ["low"]
    assert a["path"][-1][:2] == [2000, -437.5] == b["path"][0][:2]
    # Along an L: the second part keeps the eaves past the cut.
    (part,) = placing.eave_run_gutters(hip, HALF_ROUND, ["low", "end"])
    corner = run_record(hip, part, id="gutter_1")
    (a, b), _, _ = placing.split([corner], "gutter_1", (6437.5, 2000))
    assert a["gutter_eaves"] == ["low", "end"] and b["gutter_eaves"] == ["end"]
    for record in (a, b):
        Sweep.model_validate(record)
    # Mirrored, a run keeps one eave per segment in order along its reversed path.
    (mirrored,) = placing.mirrored_all([corner], ["gutter_1"], (0, 10000), (1, 10000), copy=False)
    assert mirrored["gutter_eaves"] == ["end", "low"]
    Sweep.model_validate(mirrored)


def test_stop_ends_and_outlets_sit_on_the_profile():
    # A stop-end closes the profile's convex hull: the half-round's half disc.
    hull = gutter_runs.hull(HALF_ROUND)
    assert min(y for _, y in hull) == pytest.approx(-75) and max(y for _, y in hull) == 0
    assert {-75, 75} <= {round(x) for x, y in hull if abs(y) < 1e-9}
    # A pipe rises through the floor to its inside, in the middle of the gutter's width.
    outside, inside = gutter_runs.floor(HALF_ROUND)
    assert (round(outside, 3), round(inside, 3)) == (-75, -73)
    box = [[0, 0], [120, 0], [120, 90], [118, 90], [118, 2], [2, 2], [2, 90], [0, 90]]
    assert gutter_runs.centre(box) == 60 and gutter_runs.floor(box) == pytest.approx((0, 2))
    # An outlet's place along a closed square run, clear of the mitres.
    square = [[0, 0, 0], [1000, 0, 0], [1000, 1000, 0], [0, 1000, 0], [0, 0, 0]]
    places = gutter_runs.outlet_places(square, HALF_ROUND, 45.5)
    assert places[0] == (91, 909) and places[3] == (3091, 3909)
    assert gutter_runs.along(square, 1500)[:2] == (1, 500)
    assert math.isclose(gutter_runs.length(square), 4000)


def test_the_workbench_reaches_runs_without_pydantic(tmp_path):
    """FreeCAD's Python has no Pydantic: the Gutter tool's preview and a roof edit's following
    gutters and stranded downpipes run there (placing, gutter_runs)."""
    import subprocess
    import sys

    code = (
        "import sys, json; from tetragon import placing, gutter_runs; "
        f"roof = json.loads({json.dumps(json.dumps(dict(ROOF, roof_type='hip')))}); "
        "(run, closed), = placing.eave_runs(roof); "
        "path = placing.run_gutter(run, closed, [[-75, -75], [75, -75], [75, 0], [-75, 0]]); "
        "gutter = {'id': 'g', 'kind': 'gutter', 'storey': 'g', 'path': path, "
        "'profile': [[-75, -75], [75, -75], [75, 0], [-75, 0]], "
        "'gutter_eaves': [e['edge'] for e in run], "
        "'gutter_outlets': [{'offset_mm': 600, 'diameter_mm': 91}]}; "
        "assert placing.gutters_following([roof, gutter], [dict(roof, pitch_deg=30)]); "
        "assert gutter_runs.connected_downpipes([gutter], gutter) == []; "
        "bad = {'pydantic', 'httpx', 'PySide', 'PySide6', 'mcp'} & set(sys.modules); "
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True, cwd=tmp_path)
