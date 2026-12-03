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
