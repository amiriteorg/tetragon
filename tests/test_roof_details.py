import math
from pathlib import Path

import pytest

from tetragon.config import Settings
from tetragon.models import Project
from tetragon.roof_details import eaves_details
from tetragon.service import Tetragon
from tetragon.storage import ConflictError


def enclosure():
    project = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    project.elements = [
        e
        for e in project.elements
        if e.id
        in {
            "first_roof",
            "first_south",
            "first_north",
            "first_east",
            "first_west",
        }
    ]
    project.drawings = []
    project.rooms = []
    return project


WALLS = ["first_south", "first_north", "first_east", "first_west"]


def test_rotation_and_reversed_wall_paths_preserve_fitted_details():
    project = enclosure()
    expected = eaves_details(project, "first_roof", WALLS)
    angle = math.radians(37)
    c, s = math.cos(angle), math.sin(angle)

    def rotate(p):
        return [1200 + c * p[0] - s * p[1], -2200 + s * p[0] + c * p[1]]

    for e in project.elements:
        if e.kind == "roof":
            e.origin = tuple(rotate(e.origin))
            e.rotation_deg = 37
        else:
            e.start, e.end = tuple(rotate(e.end)), tuple(rotate(e.start))
    actual = eaves_details(project, "first_roof", list(reversed(WALLS)))
    by_id = {e["id"]: e for e in actual}
    for e in expected:
        transformed = by_id[e["id"]]
        assert transformed["profile"] == e["profile"]
        for a, b in zip(e["path"], transformed["path"], strict=True):
            assert b == pytest.approx([*rotate(a), a[2]])
    Project.model_validate(
        {**project.model_dump(), "elements": [*project.model_dump()["elements"], *actual]}
    )


def test_fitting_rejects_bad_support_geometry_and_conflicts(tmp_path):
    project = enclosure()
    with pytest.raises(ValueError, match="four distinct"):
        eaves_details(project, "first_roof", WALLS[:3])
    with pytest.raises(ValueError, match="overhang"):
        eaves_details(project, "first_roof", WALLS, projection_mm=400, depth_mm=600)
    roof = next(e for e in project.elements if e.kind == "roof")
    roof.eaves_mm -= 10
    with pytest.raises(ValueError, match="intersects"):
        eaves_details(project, "first_roof", WALLS)
    project = enclosure()
    project.elements[0].height_mm += 100
    with pytest.raises(ValueError, match="level wall heads"):
        eaves_details(project, "first_roof", WALLS)
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(enclosure())
    result = service.roof_edge_details("presentation-study", 0, "first_roof", WALLS)
    assert len(result.elements) == 11
    with pytest.raises(ConflictError):
        service.roof_edge_details("presentation-study", 0, "first_roof", WALLS)
    with pytest.raises(ValueError, match="explicitly request"):
        service.roof_edge_details("presentation-study", 1, "first_roof", WALLS)
    updated = service.roof_edge_details(
        "presentation-study", 1, "first_roof", WALLS, replace_existing=True
    )
    assert len(updated.elements) == 11 and updated.revision == 2


def test_eave_gutter_skylight_and_firewall_parapet_builders():
    from tetragon.roof_details import eave_gutter_assembly, firewall_parapet, roof_skylight

    guts = eave_gutter_assembly(
        "g_s", "upper", (10000, 0), (0, 0), 3600, pitch_deg=40, overhang_mm=300
    )
    assert len(guts) == 3 and guts[0]["kind"] == "gutter"
    # Gutter centre clears fascia overhang (300) + radius (75) + drip_out (10) = 385 mm in -Y
    assert guts[0]["path"][0][1] == pytest.approx(-385.0)

    sky = roof_skylight(
        "sky_1", "upper", (2500, 2000), (2500, 0), 3600, slope_dir_xy=(0, 1), pitch_deg=40
    )
    assert len(sky) == 5
    assert any(e["id"].endswith("_gl") for e in sky)

    fw = firewall_parapet(
        "fw_1",
        "upper",
        (5000, 0),
        (5000, 8000),
        eave_z_mm=3600,
        ridge_z_mm=6956.0,
        base_mm=3600,
        protrusion_above_roof_mm=250.0,
    )
    assert len(fw) == 2 and fw[1]["id"] == "fw_1_cap"
    with pytest.raises(ValueError, match="80–290"):
        firewall_parapet(
            "fw_bad",
            "upper",
            (0, 0),
            (0, 4000),
            eave_z_mm=3600,
            ridge_z_mm=5000,
            protrusion_above_roof_mm=340,
        )
