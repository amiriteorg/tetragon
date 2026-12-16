import math

import pytest

from tetragon.config import Settings
from tetragon.families import instantiate
from tetragon.models import Project, Sweep
from tetragon.rainwater import downpipe_details
from tetragon.service import Tetragon
from tetragon.storage import ConflictError


def project():
    return Project.model_validate(
        dict(
            id="rain",
            name="Rainwater fixture",
            storeys=[dict(id="upper", name="Upper", elevation_mm=3000, height_mm=3000)],
            elements=[
                instantiate(
                    "half-round-gutter",
                    id="gutter",
                    storey="upper",
                    path=[[100, 200, 3000], [100, 6200, 3000]],
                )
            ],
        )
    )


def test_old_sweeps_load_and_new_voids_and_outlets_validate():
    old = project().elements[0].model_dump()
    old.pop("profile_voids")
    old.pop("gutter_outlets")
    assert Sweep.model_validate(old).profile_voids == []
    bad = {**old, "gutter_outlets": [dict(offset_mm=1000, diameter_mm=200)]}
    with pytest.raises(ValueError, match="fit within"):
        Sweep.model_validate(bad)
    with pytest.raises(ValueError, match="horizontal"):
        Sweep.model_validate({**bad, "kind": "sweep"})
    with pytest.raises(ValueError, match="overlap"):
        Sweep.model_validate({**old, "gutter_outlets": [dict(offset_mm=1000, diameter_mm=80)] * 2})
    with pytest.raises(ValueError, match="inside"):
        Sweep.model_validate(
            {**old, "profile_voids": [[[300, 300], [350, 300], [350, 350], [300, 350]]]}
        )


def test_rotated_route_uses_local_left_and_absolute_terrain():
    records = downpipe_details(project(), "gutter", [1000, 5000], terrain_mm=100, setback_mm=200)
    gutter, pipe, other = records
    assert [x["diameter_mm"] for x in gutter["gutter_outlets"]] == [86, 86]
    assert pipe["path"][0][:2] == [100, 1200]
    assert pipe["path"][-1] == [-100, 1200, -2900]
    assert other["path"][-1] == [-100, 5200, -2900]
    assert len(pipe["profile_voids"]) == 1
    assert pipe["evidence"]["status"] == "design"
    with pytest.raises(ValueError, match="Terrain"):
        downpipe_details(project(), "gutter", [1000], terrain_mm=5900, setback_mm=200)
    with pytest.raises(ValueError, match="ends"):
        downpipe_details(project(), "gutter", [20], terrain_mm=0)


def test_downpipe_mutation_is_atomic_and_requires_explicit_replacement(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project())
    p = service.gutter_downpipes("rain", 0, "gutter", [1000], 0)
    assert len(p.elements) == 2 and len(p.elements[0].gutter_outlets) == 1
    with pytest.raises(ConflictError):
        service.gutter_downpipes("rain", 0, "gutter", [1000], 0)
    with pytest.raises(ValueError, match="explicitly request"):
        service.gutter_downpipes("rain", 1, "gutter", [1000], 0)
    p = service.gutter_downpipes("rain", 1, "gutter", [1000], 100, replace_existing=True)
    assert len(p.elements) == 2 and p.elements[1].path[-1][2] == -2900


def test_rainwater_fittings_circumscribed_voids_and_outlet_bracket_clearance():
    import math

    from tetragon.architectural_drawings import approximate_mm
    from tetragon.rainwater import rainwater_fittings

    records = downpipe_details(project(), "gutter", [1000, 5000], terrain_mm=0, setback_mm=200)
    gutter, pipes = records[0], records[1:]
    fittings = rainwater_fittings(gutter, pipes)
    funnels = [f for f in fittings if f["id"].startswith("dfun_")]
    boots = [f for f in fittings if f["id"].startswith("dboot_")]
    clips = [f for f in fittings if f["id"].startswith("dclp_")]
    brackets = [f for f in fittings if f["id"].startswith("gbr_")]
    assert len(funnels) == 2 and len(boots) == 2 and len(clips) >= 4 and len(brackets) >= 3
    # Every 32-gon inner void apothem strictly clears the 45 mm pipe outer radius (zero clash).
    for item in [*funnels, *boots, *clips]:
        void = item["profile_voids"][0]
        assert len(void) == 32
        r_min = min(math.hypot(x, y) for x, y in void)
        assert r_min * math.cos(math.pi / 32) > 45.5
    # No gutter bracket lands inside an outlet funnel zone.
    for br in brackets:
        y_mid = (br["path"][0][1] + br["path"][1][1]) / 2
        assert abs((y_mid - 200) - 1000) > 100 and abs((y_mid - 200) - 5000) > 100
    # Regression test: trig-rotated half-hundred balcony width stays consistent.
    assert approximate_mm(3950.0) == 4000
    assert approximate_mm(3949.9999999999995) == 4000
    assert approximate_mm(3949.0) == 3900


# ---------------------------------------------------------------- a roof's rainwater


def house(roof_type="hip", windows=(), balconies=(), walls=True, **roof):
    """A synthetic two-storey house, 10 by 8 m on wall centre lines, 300 thick, with a roof on
    its first floor overhanging the walls' faces by 400, its underside on their tops."""
    storeys = [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 2800},
               {"id": "f", "name": "First", "elevation_mm": 2800, "height_mm": 2800}]  # fmt: skip
    corners = [(0, 0), (10000, 0), (10000, 8000), (0, 8000)]  # anticlockwise: faces out
    elements = []
    for storey in ("g", "f") if walls else ():
        for i, a in enumerate(corners):
            elements.append({"kind": "wall", "id": f"{storey}w{i}", "storey": storey,
                             "start": list(a), "end": list(corners[(i + 1) % 4]),
                             "height_mm": 2800, "thickness_mm": 300, "role": "exterior"})  # fmt: skip
    for i, (host, offset) in enumerate(windows):
        elements.append({"kind": "window", "id": f"win{i}", "storey": host[0], "host": host,
                         "offset_mm": offset, "width_mm": 1200, "height_mm": 1400,
                         "sill_mm": 900})  # fmt: skip
    for i, balcony in enumerate(balconies):
        elements.append({"kind": "balcony", "id": f"bal{i}", "storey": "f", **balcony})
    elements.append({"kind": "roof", "id": "roof", "storey": "f", "origin": [-150, -150],
                     "length_mm": 10300, "width_mm": 8300, "eaves_mm": 3093, "pitch_deg": 35,
                     "thickness_mm": 240, "overhang_mm": 400, "roof_type": roof_type, **roof})  # fmt: skip
    return Project.model_validate(
        {"id": "house", "name": "House", "storeys": storeys, "elements": elements}
    ).model_dump(mode="json")


def pipes_of(result):
    return {e["id"]: e for e in result["elements"] if e["name"] == "Downpipe"}


def test_a_hip_roofs_rainwater_drains_at_its_corners_down_the_walls_to_the_ground():
    from tetragon import gutter_runs
    from tetragon.families import PRESETS
    from tetragon.rainwater import roof_rainwater

    result = roof_rainwater(house(), "roof")
    (run,) = result["runs"]
    gutter = result["elements"][0]
    assert run["id"] == gutter["id"] == "roof_gutter_low" and run["closed"]
    assert gutter["gutter_eaves"] == ["low", "end", "high", "start"] and result["existing"] == []
    # 40.7 m of run: one outlet per 12 m, at its four corners, 600 along from each: the pipe
    # 150 in from the facade's end (the walls' outer corner, 150 out from the centre lines).
    starts = [0, 11175, 20350, 31525]
    assert [o["offset_mm"] for o in run["outlets"]] == [s + 600 for s in starts]
    assert all(o["moved_mm"] == 0 for o in run["outlets"])
    assert [o["diameter_mm"] for o in gutter["gutter_outlets"]] == [91] * 4  # 0.5 mm clear
    outside, inside = gutter_runs.floor(PRESETS["half-round-gutter"]["profile"])
    z = gutter["path"][0][2]
    for outlet, pipe in zip(run["outlets"], pipes_of(result).values(), strict=True):
        assert pipe["id"] == outlet["pipe"] and pipe["storey"] == "f"
        i, d, (ux, uy) = gutter_runs.along(gutter["path"], outlet["offset_mm"])
        a = gutter["path"][i]
        top, bend, landing, foot = pipe["path"]
        # Up through the outlet to the gutter's floor, centred in it.
        assert top[:2] == [round(a[0] + ux * d, 1), round(a[1] + uy * d, 1)]
        assert top[2] == round(z + inside, 1) and bend[2] == round(z + outside - 100, 1)
        # A swan neck at 45° in to 30 mm off the facade, then down it to the walls' foot.
        drop, run_in = bend[2] - landing[2], math.dist(bend[:2], landing[:2])
        assert abs(drop - run_in) < 0.2 and run_in == pytest.approx(587.5 - 150 - 75, abs=0.1)
        assert foot[:2] == landing[:2] and foot[2] == -2800  # absolute 0, the walls' foot
    first = pipes_of(result)["roof_gutter_low_pipe_1"]["path"][-1]
    assert first[:2] == [12.5, -225]  # 162.5 in from the corner, 75 off the face
    Sweep.model_validate(gutter)


def test_downpipes_move_past_windows_and_balconies_along_the_run():
    from tetragon.rainwater import roof_rainwater

    # Windows on both floors 100 in from the south-west corner; a balcony on the east
    # facade's first floor from its south end, 1.5 m along it.
    windows = [("gw0", 100), ("fw0", 100)]
    balcony = {"origin": [10150, 1500], "rotation_deg": -90, "width_mm": 1500,
               "projection_mm": 1200, "base_mm": 0}  # fmt: skip
    result = roof_rainwater(house(windows=windows, balconies=[balcony]), "roof")
    outlets = result["runs"][0]["outlets"]
    pipes = pipes_of(result)
    # Past the windows' 1300 by its radius and 100: x 1445 and up, on the 50 mm steps.
    x = pipes["roof_gutter_low_pipe_1"]["path"][-1][0]
    assert x == 1462.5 and outlets[0]["moved_mm"] == 1450
    # Past the balcony (y 0 to 1500 on the east facade) the same way.
    east = pipes["roof_gutter_low_pipe_2"]["path"][-1]
    assert east[:2] == [10225, 1662.5] and outlets[1]["moved_mm"] == 1650
    # The others stay at their corners.
    assert [o["moved_mm"] for o in outlets[2:]] == [0, 0]


def test_an_outlet_given_where_no_pipe_can_drop_is_refused_naming_the_run():
    from tetragon.rainwater import roof_rainwater

    windows = [("gw0", 100), ("fw0", 100)]
    with pytest.raises(ValueError) as caught:
        roof_rainwater(house(windows=windows), "roof", outlets={"low": [1000]})
    text = str(caught.value)
    assert text.startswith("Gutter run roof_gutter_low (eaves low, end, high, start): a downpipe")
    assert "across win0, win1" in text and "nearest clear places along it are 2050" in text
    # Given where it is clear, it goes there, and only there.
    result = roof_rainwater(house(windows=windows), "roof", outlets={"high": [5000, 15000]})
    assert [o["offset_mm"] for o in result["runs"][0]["outlets"]] == [5000, 15000]
    # Over a corner the gutter can't take an outlet.
    with pytest.raises(ValueError, match="through a corner or a stop-end of the gutter"):
        roof_rainwater(house(), "roof", outlets={"low": [11175]})
    with pytest.raises(ValueError, match="has no gutter run along an eave edge2"):
        roof_rainwater(house(), "roof", outlets={"edge2": [1000]})
    with pytest.raises(ValueError, match="Give each run's outlets once"):
        roof_rainwater(house(), "roof", outlets={"low": [1000], "end": [12000]})


def test_a_gables_eaves_each_drain_at_their_start_to_the_terrain():
    from tetragon.rainwater import roof_rainwater

    result = roof_rainwater(house("gable"), "roof", terrain_mm=-200)
    low, high = result["runs"]
    assert (low["id"], high["id"]) == ("roof_gutter_low", "roof_gutter_high")
    assert not low["closed"] and len(low["outlets"]) == len(high["outlets"]) == 1
    pipes = pipes_of(result)
    # At diagonally opposite corners, each run's start: down to the terrain, 3 m below the
    # first floor.
    assert pipes["roof_gutter_low_pipe_1"]["path"][-1] == [0, -225, -3000]
    assert pipes["roof_gutter_high_pipe_1"]["path"][-1] == [10000, 8225, -3000]
    # Some eaves only; a long run drains at both ends.
    (only,) = roof_rainwater(house("gable"), "roof", eaves=["high"])["runs"]
    assert only["eaves"] == ["high"]
    both = roof_rainwater(house("gable"), "roof", drain_mm=5000)["runs"][0]
    assert [o["offset_mm"] for o in both["outlets"]] == [550, 11100 - 550]


def test_runs_alone_and_of_another_family_and_replacing_only_their_eaves():
    from tetragon.families import instantiate
    from tetragon.rainwater import roof_rainwater

    bare = roof_rainwater(house("gable"), "roof", downpipes=False)
    assert [e["name"] for e in bare["elements"]] == ["Gutter", "Gutter"]
    assert all(e["gutter_outlets"] == [] for e in bare["elements"])
    with pytest.raises(ValueError, match="Outlets come with their downpipes"):
        roof_rainwater(house("gable"), "roof", downpipes=False, outlets={"low": [1000]})
    # A gutter family's profile and material; the half-round 150 by default.
    copper = instantiate("half-round-gutter", material="Copper")
    (run, *_) = roof_rainwater(house("gable"), "roof", gutter=copper)["elements"]
    assert run["material"] == "Copper" and run["family"] == "half-round-gutter"
    with pytest.raises(ValueError, match="must be a gutter family"):
        roof_rainwater(house("gable"), "roof", gutter=instantiate("masonry-cornice"))
    # Hanging one eave's run leaves the other eave's gutter alone.
    data = house("gable")
    data["elements"] += roof_rainwater(data, "roof", eaves=["low"])["elements"]
    assert roof_rainwater(data, "roof", eaves=["high"])["existing"] == []
    assert roof_rainwater(data, "roof")["existing"] == ["roof_gutter_low", "roof_gutter_low_pipe_1"]


def test_a_roof_without_walls_under_it_has_nowhere_to_drain():
    from tetragon.rainwater import roof_rainwater

    with pytest.raises(ValueError, match="no facade wall under its eave"):
        roof_rainwater(house(walls=False), "roof")
    with pytest.raises(ValueError, match="No roof gw0"):
        roof_rainwater(house(), "gw0")


def test_add_roof_rainwater_saves_one_revision_and_regenerates_on_request(tmp_path):
    from tetragon.rainwater import roof_rainwater

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(house("gable")))
    out = service.add_roof_rainwater("house", 0, "roof")
    saved = out["project"]
    assert saved["revision"] == 1 and out["removed"] == []
    ids = {e["id"] for e in saved["elements"]}
    assert {"roof_gutter_low", "roof_gutter_low_pipe_1", "roof_gutter_high_pipe_1"} <= ids
    with pytest.raises(ValueError, match="has gutters or downpipes already .*replace_existing"):
        service.add_roof_rainwater("house", 1, "roof")
    again = service.add_roof_rainwater("house", 1, "roof", replace_existing=True)
    assert again["project"]["elements"] == saved["elements"]  # the same, deterministically
    assert again["removed"] == []
    # A single gutter hung on an eave before, with a pipe in its outlet: replaced.
    from tetragon import placing
    from tetragon.families import PRESETS

    profile = PRESETS["half-round-gutter"]["profile"]
    data = house("gable")
    low = placing.roof_eaves(data["elements"][-1])[0]
    old = {"kind": "gutter", "id": "g1", "storey": "f", "profile": profile,
           "path": placing.eave_gutter(low, profile)}  # fmt: skip
    data["elements"].append(old)
    project = Project.model_validate(data)
    (old, pipe) = downpipe_details(project, "g1", [3000], terrain_mm=0, setback_mm=-300)[:2]
    data["elements"] = [*data["elements"][:-1], old, pipe]
    found = roof_rainwater(data, "roof")
    assert found["existing"] == ["g1", pipe["id"]]
    service.workspace.save(Project.model_validate({**data, "id": "older"}))
    out = service.add_roof_rainwater("older", 0, "roof", replace_existing=True)
    assert out["removed"] == sorted(["g1", pipe["id"]])
    assert not {"g1", pipe["id"]} & {e["id"] for e in out["project"]["elements"]}


def test_the_rainwater_command(tmp_path, monkeypatch, capsys):
    import json
    import sys

    from tetragon.cli import main

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(house("gable")))
    argv = ["tetragon", "--workspace", str(tmp_path), "rainwater", "house", "roof",
            "--revision", "0", "--outlet", "low=1000,9000", "--terrain-mm", "0"]  # fmt: skip
    monkeypatch.setattr(sys, "argv", argv)
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert [o["offset_mm"] for o in result["runs"][0]["outlets"]] == [1000, 9000]
    assert result["project"]["revision"] == 1


def test_rainwater_on_a_model_made_from_an_address_drains_past_its_floors():
    """A model made from an address: each storey's walls stop 200 under the next (the floor's
    edge is the facade there) and the roof has no overhang, its edge on the walls' faces.
    Rainwater was refused there ("where the facade's walls leave a gap"); its gutters, tucked
    a quarter under an edge with nothing under it, stood 37.5 mm in the walls; and a swan neck
    a few millimetres long folded into itself. Now the pipes run down past the floor bands,
    straight from gutters hung clear of the facade."""
    from tetragon.families import PRESETS
    from tetragon.rainwater import roof_rainwater

    data = house(roof_type="gable", overhang_mm=0, eaves_mm=2600 + round(240 / math.cos(math.radians(35)), 1))  # fmt: skip
    for element in data["elements"]:
        if element["kind"] == "wall":
            element["height_mm"] = 2600  # under a 200 mm floor edge
    result = roof_rainwater(data, "roof")
    low = next(e for e in result["elements"] if e["id"] == "roof_gutter_low")
    # Its back at the roof's edge, the walls' face (y = -150): the path 75 out, not 37.5.
    assert {round(p[1], 1) for p in low["path"]} == {-225.0}
    profile = PRESETS["half-round-gutter"]["profile"]
    back = low["path"][0][1] + max(x for x, _ in profile)
    assert back <= -150 + 1e-6
    for pipe in pipes_of(result).values():
        top, foot = pipe["path"]  # straight down: too close to the facade for a swan neck
        assert top[:2] == foot[:2] and foot[2] == -2800


def _drained(**house_kw):
    from tetragon.rainwater import roof_rainwater

    data = house(**house_kw)
    return dict(data, elements=data["elements"] + roof_rainwater(data, "roof")["elements"])


def test_rainwater_hung_by_roof_rainwater_connects():
    from tetragon.rainwater_checks import rainwater_issues

    assert rainwater_issues(_drained()) == []
    assert rainwater_issues(_drained(roof_type="gable")) == []
    assert rainwater_issues(_drained(windows=[("gw0", 100), ("fw0", 100)])) == []


def test_an_eave_left_dry_an_outlet_without_its_pipe_and_a_run_without_outlets_are_named():
    from tetragon.rainwater_checks import rainwater_issues

    data = _drained(roof_type="gable")
    # The high eave's run and its pipe gone: the gable's other eave still has its gutter.
    dry = dict(data, elements=[e for e in data["elements"] if "gutter_high" not in e["id"]])
    assert [(i["code"], i["details"]) for i in rainwater_issues(dry)] == [
        ("eave_without_gutter", {"eaves": ["high"]})
    ]
    no_pipe = dict(
        data, elements=[e for e in data["elements"] if e["id"] != "roof_gutter_low_pipe_1"]
    )
    [issue] = rainwater_issues(no_pipe)
    assert issue["code"] == "outlet_without_downpipe" and issue["element_ids"] == [
        "roof_gutter_low"
    ]
    blind = [
        dict(e, gutter_outlets=[]) if e["id"] == "roof_gutter_high" else e for e in data["elements"]
    ]
    codes = [i["code"] for i in rainwater_issues(dict(data, elements=blind))]
    assert codes == ["gutter_without_outlet"]


def test_a_hand_drawn_run_in_pieces_drains_through_any_of_them():
    from tetragon.rainwater_checks import rainwater_issues, runs

    # As the cases drew them: the run, its outlet piece and a stop-end, their paths 80 mm apart
    # across it (other profiles), meeting along it.
    piece = instantiate("half-round-gutter", id="run", storey="upper",
                        path=[[0, 80, 3000], [4000, 80, 3000]])  # fmt: skip
    outlet = instantiate("half-round-gutter", id="outlet", storey="upper",
                         path=[[4001, 0, 3000], [4300, 0, 3000]],
                         gutter_outlets=[{"offset_mm": 150, "diameter_mm": 91}])  # fmt: skip
    stop = instantiate("half-round-gutter", id="stop", storey="upper",
                       path=[[-2, 0, 3000], [0, 0, 3000]])  # fmt: skip
    far = instantiate("half-round-gutter", id="far", storey="upper",
                      path=[[9000, 0, 3000], [12000, 0, 3000]])  # fmt: skip
    assert [[g["id"] for g in run] for run in runs([piece, outlet, stop, far])] == [
        ["run", "outlet", "stop"], ["far"]
    ]  # fmt: skip
    data = {"storeys": [{"id": "upper", "elevation_mm": 3000}],
            "elements": [piece, outlet, stop, far]}  # fmt: skip
    issues = rainwater_issues(data)
    assert [(i["code"], i["element_ids"]) for i in issues] == [
        ("gutter_without_outlet", ["far"]),
        ("outlet_without_downpipe", ["outlet"]),
    ]


def test_a_downpipe_down_a_window_column_crosses_it_one_beside_it_does_not():
    from tetragon.rainwater_checks import rainwater_issues

    data = _drained(windows=[("gw0", 3000), ("fw0", 3000)])
    pipe = next(e for e in data["elements"] if e["id"] == "roof_gutter_low_pipe_1")

    def moved(x):
        # Its top stays in the outlet; its run down the facade moves along it.
        path = pipe["path"][:2] + [[x, p[1], p[2]] for p in pipe["path"][2:]]
        return dict(
            data, elements=[dict(e, path=path) if e is pipe else e for e in data["elements"]]
        )

    # The windows span x 3000 to 4200 on the south wall; the pipe runs 75 mm off its face.
    [issue] = rainwater_issues(moved(3600))
    assert issue["code"] == "downpipe_in_the_way"
    # In order down the pipe: the first floor's window, then the ground floor's.
    assert issue["element_ids"] == ["roof_gutter_low_pipe_1", "win1", "win0"]
    # 60 mm clear of the windows' edge: close, not across them.
    assert rainwater_issues(moved(3000 - 45 - 60)) == []


def test_lint_runs_the_rainwater_check(tmp_path):
    from tetragon.lint import lint_project
    from tetragon.storage import Workspace

    data = _drained(roof_type="gable")
    data["elements"] = [e for e in data["elements"] if "gutter_high" not in e["id"]]
    workspace = Workspace(tmp_path)
    workspace.save(Project.model_validate(data))
    report = lint_project(workspace, "house", ["rainwater"])
    assert [(w["code"], w["element_ids"]) for w in report["warnings"]] == [
        ("eave_without_gutter", ["roof"])
    ]
