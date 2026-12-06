import math

import pytest

from tetragon.facade_details import fit_band
from tetragon.models import Project


@pytest.mark.parametrize("thickness", [360, 480, 600, 700])
@pytest.mark.parametrize("angle", [0, 45, 90, 180])
@pytest.mark.parametrize("side", ["left", "right"])
def test_band_fits_actual_host_face(project_data, thickness, angle, side):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    wall = project_data["elements"][0]
    wall.update(start=[0, 0], end=[6000 * c, 6000 * s], thickness_mm=thickness)
    project_data["elements"].append(
        dict(
            kind="cornice",
            id="band",
            storey="ground",
            path=[[0, 0, 2200], [6000 * c, 6000 * s, 2200]],
            profile=[[0, 0], [60, 0], [60, 65], [0, 65]],
        )
    )
    p = Project.model_validate(project_data)
    before = p.model_dump()
    fitted = fit_band(p, "band", "wall", side)
    assert p.model_dump() == before
    sign = 1 if side == "left" else -1
    for x, y, z in fitted.path:
        assert -s * x + c * y == pytest.approx(sign * thickness / 2)
        assert z == 2200
    dx, dy = fitted.path[1][0] - fitted.path[0][0], fitted.path[1][1] - fitted.path[0][1]
    assert (-dy * (-s * sign) + dx * c * sign) > 0, "Profile must project outwards"


def test_band_rejects_ambiguous_face_and_nonparallel_path(project_data):
    project_data["elements"].append(
        dict(
            kind="cornice",
            id="band",
            storey="ground",
            path=[[0, 0, 2200], [6000, 0, 2200]],
            profile=[[0, 0], [60, 0], [60, 65], [0, 65]],
        )
    )
    p = Project.model_validate(project_data)
    with pytest.raises(ValueError, match="Side"):
        fit_band(p, "band", "wall", "exterior")
    project_data["elements"][-1]["path"][1][1] = 20
    with pytest.raises(ValueError, match="parallel"):
        fit_band(Project.model_validate(project_data), "band", "wall", "right")


def test_facade_moulding_runs_breaks_and_mitered_perimeter(project_data):
    from tetragon.facade_details import entrance_portals, facade_moulding_runs, window_hoods

    wall = project_data["elements"][0]
    wall.update(start=[0, 0], end=[10000, 0], thickness_mm=400, height_mm=3200)
    project_data["elements"].extend(
        [
            dict(
                id="w1",
                kind="window",
                storey="ground",
                host="wall",
                offset_mm=3200,
                width_mm=1100,
                sill_mm=900,
                height_mm=1500,
            ),
            dict(
                id="d1",
                kind="door",
                storey="ground",
                host="wall",
                offset_mm=5000,
                width_mm=1200,
                sill_mm=220,
                height_mm=2200,
            ),
        ]
    )
    p = Project.model_validate(project_data)
    # Wall-based stringcourse split cleanly around a downpipe at offset 3000 mm
    runs = facade_moulding_runs(
        p,
        "sc",
        "ground",
        2800,
        profile_name="stringcourse",
        host_wall_id="wall",
        side="right",
        breaks_mm=[(2920, 3080)],
    )
    assert len(runs) == 2
    assert all(r["kind"] == "cornice" and r["path"][0][1] == -200.0 for r in runs)
    # Continuous multi-segment perimeter sweep for sharp mitered corners
    perim = facade_moulding_runs(
        p,
        "corn_u",
        "ground",
        3000,
        profile_name="classical-cornice",
        perimeter_xy=[[0, 5000], [0, 0], [10000, 0], [10000, 5000]],
    )
    assert len(perim) == 1 and len(perim[0]["path"]) == 4
    # Window hood + entrance portal with automatic clear zones
    hoods = window_hoods(p, ["w1"], "right")
    assert len(hoods) == 1 and hoods[0]["path"][0][2] == pytest.approx(2420.0)
    portal_els, clear_zones = entrance_portals(p, ["d1"], "right")
    assert len(portal_els) == 4  # step + 2 pilasters + hood
    assert "wall" in clear_zones and len(clear_zones["wall"]) == 1
    Project.model_validate(
        {
            **p.model_dump(mode="json"),
            "elements": [
                *p.model_dump(mode="json")["elements"],
                *runs,
                *perim,
                *hoods,
                *portal_els,
            ],
        }
    )
