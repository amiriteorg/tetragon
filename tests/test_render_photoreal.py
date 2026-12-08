"""Universal Option C photoreal rendering options and site-reference extraction tests."""

import math

import pytest
from PIL import Image
from pydantic import ValidationError

from tetragon import profiles
from tetragon.models import Evidence, Project, Site, Storey, Sweep
from tetragon.rainwater import downpipe_details, rainwater_fittings
from tetragon.rendering import CourtyardProp, RenderOptions, Tree
from tetragon.site_reference import (
    extract_context_buildings,
    roof_colors,
    warp_ortho_to_model,
)


def test_photoreal_render_options_are_opt_in_and_validated():
    defaults = RenderOptions()
    assert defaults.photoreal is False
    assert defaults.trees is None and defaults.courtyard_props is None
    assert defaults.film_grain == 0 and defaults.aerial_haze == 0 and defaults.aperture_blades == 0
    assert defaults.ortho_ground_image is None and defaults.ortho_ground_extent_m is None

    opts = RenderOptions(
        context="courtyard",
        photoreal=True,
        trees=[
            Tree(position_m=(12.0, 18.0), height_m=5.2, crown_radius_m=2.0, species="birch"),
            Tree(position_m=(16.0, 22.0), height_m=11.0, crown_radius_m=3.8, species="linden"),
            Tree(position_m=(24.0, 26.0), height_m=13.5, crown_radius_m=4.2, species="elm"),
        ],
        courtyard_props=[
            CourtyardProp(kind="picnic_table", position_m=(20.0, 14.0), rotation_deg=90),
            CourtyardProp(kind="cargo_bike", position_m=(15.0, 16.0), rotation_deg=35),
            CourtyardProp(kind="bollard", position_m=(14.0, 12.0), width_m=2.4, count=6),
            CourtyardProp(kind="traffic_light", position_m=(8.0, 10.0), rotation_deg=180),
            CourtyardProp(kind="cafe_set", position_m=(18.0, 20.0), rotation_deg=15),
            CourtyardProp(kind="flagpole", position_m=(10.0, 18.0), height_m=9.5),
            CourtyardProp(kind="kiosk", position_m=(6.0, 22.0)),
            CourtyardProp(kind="zebra_crossing", position_m=(4.0, 10.0), width_m=3.4, count=10),
            CourtyardProp(kind="street_lamp", position_m=(22.0, 15.0)),
            CourtyardProp(kind="trash_can", position_m=(23.0, 15.0)),
            CourtyardProp(kind="drain", position_m=(18.0, 15.0)),
            CourtyardProp(kind="curb", points_m=[(10, 10), (20, 10), (20, 18), (10, 18)]),
        ],
        film_grain=0.01,
        aerial_haze=0.03,
        aperture_blades=9,
        ortho_ground_image="/tmp/ortho.jpg",
        ortho_ground_extent_m=(-50.0, -50.0, 100.0, 100.0),
    )
    assert RenderOptions.model_validate_json(opts.model_dump_json()) == opts

    for invalid in (
        {"trees": [{"position_m": (0, 0)}]},  # studio context rejects trees
        {"courtyard_props": [{"kind": "bench", "position_m": (0, 0)}]},  # studio rejects props
        {"context": "courtyard", "courtyard_props": [{"kind": "curb", "position_m": (0, 0)}]},
        {
            "context": "courtyard",
            "courtyard_props": [{"kind": "bench", "points_m": [(0, 0), (1, 0)]}],
        },
        {"ortho_ground_image": "/tmp/ortho.jpg"},  # missing extent
        {"ortho_ground_extent_m": (0, 0, 10, 10)},  # missing image
        {"film_grain": 0.5},
        {"aerial_haze": 0.5},
        {"aperture_blades": 24},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_site_reference_warps_ortho_and_auto_excludes_concave_subject_wings(tmp_path):
    # Create a tiny synthetic orthophoto with a bright red marker at the site origin.
    ortho = tmp_path / "ortho.jpg"
    im = Image.new("RGB", (200, 200), (60, 80, 60))
    for y in range(95, 106):
        for x in range(95, 106):
            im.putpixel((x, y), (240, 20, 20))
    im.save(ortho)
    site = Site(
        origin_easting_m=724200.0,
        origin_northing_m=6180000.0,
        origin_elevation_m=10.0,
        north_angle_deg=90.0,
    )
    bbox = [724100.0, 6179900.0, 724300.0, 6180100.0]
    out = tmp_path / "warped.jpg"
    info = warp_ortho_to_model(ortho, bbox, site, (-20.0, -20.0, 20.0, 20.0), out, px_per_m=4.0)
    assert out.is_file() and info["width_px"] == 160 and info["height_px"] == 160
    warped = Image.open(out)
    r, g, b = warped.getpixel((80, 80))  # model (0, 0) maps to centre of warped image
    assert r > 180 and r > g * 2 and r > b * 2

    # Concave L-shaped wing whose geometric centroid lies in the open courtyard must still be excluded.
    a = math.radians(site.north_angle_deg)
    ca, sa = math.cos(a), math.sin(a)

    def to_map(mx, my):
        return [
            site.origin_easting_m + ca * mx - sa * my,
            site.origin_northing_m + sa * mx + ca * my,
        ]

    l_wing_local = [(0, 0), (30, 0), (30, 8), (8, 8), (8, 30), (0, 30)]
    neighbour_local = [(-25, 0), (-12, 0), (-12, 20), (-25, 20)]
    outlines = [
        {"id": "subject_L", "ring": [to_map(*p) for p in l_wing_local], "roof_z": [25.0] * 6},
        {"id": "neighbour_1", "ring": [to_map(*p) for p in neighbour_local], "roof_z": [24.0] * 4},
    ]
    kept = extract_context_buildings(site, outlines, (0, 0, 30, 30), [l_wing_local])
    assert [b["id"] for b in kept] == ["neighbour_1"]


def test_neighbours_take_their_roof_colour_from_the_orthophoto(tmp_path):
    """A neighbour's roof colour is read from the north-up orthophoto inside its roof outline:
    the median of its brighter half, so the half of a roof in shadow doesn't darken it. One the
    photo doesn't cover keeps the seeded palette (no roof_color)."""
    site = Site(
        origin_easting_m=724200.0,
        origin_northing_m=6180000.0,
        origin_elevation_m=10.0,
        north_angle_deg=30.0,
    )
    bbox = [724100.0, 6179900.0, 724300.0, 6180100.0]  # 1 px per metre
    a = math.radians(site.north_angle_deg)

    def pixel(mx, my):
        east = site.origin_easting_m + math.cos(a) * mx - math.sin(a) * my
        north = site.origin_northing_m + math.sin(a) * mx + math.cos(a) * my
        return int(east - bbox[0]), int(bbox[3] - north)

    # Grey street, and a 20 x 12 m roof whose north half (local y > 6) is red tile in sun and
    # whose south half is the same tile in shadow.
    im = Image.new("RGB", (200, 200), (90, 90, 90))
    for my10 in range(0, 120):
        for mx10 in range(0, 200):
            mx, my = mx10 / 10, my10 / 10
            im.putpixel(pixel(mx, my), (178, 74, 52) if my > 6 else (60, 25, 18))
    ortho = tmp_path / "ortho.png"
    im.save(ortho)
    roof = [(0.5, 0.5), (19.5, 0.5), (19.5, 11.5), (0.5, 11.5)]
    far = [(500.0, 500.0), (510.0, 500.0), (510.0, 510.0)]
    neighbours = [
        {"id": "near", "roof": roof, "ring": roof},
        {"id": "far", "roof": far, "ring": far},
    ]
    coloured = roof_colors(neighbours, site, ortho, bbox)
    assert coloured[0]["roof_color"] == "#b24a34"  # the sunlit tile, not the shadowed half
    assert "roof_color" not in coloured[1]


def test_classical_architectural_profiles_and_rainwater_fittings():
    for name in (
        "classical-cornice",
        "stringcourse",
        "water-table",
        "window-hood",
        "firewall-coping",
    ):
        pts = profiles.generate(name)
        assert profiles.validate(pts) is None and profiles.signed_area(pts) > 0

    gutter = Sweep(
        id="gut_test",
        kind="gutter",
        storey="f1",
        path=[[0, 0, 3000], [5000, 0, 3000]],
        profile=profiles.half_round_gutter(150, 2, 24, bead_mm=16),
        material="Half-round beaded zinc gutter",
        evidence=Evidence(status="design", source_ids=[], note="test"),
    )
    project = Project(
        id="rain-test",
        name="Rainwater test",
        storeys=[Storey(id="f1", name="1. sal", elevation_mm=3000, height_mm=3000)],
        elements=[gutter],
    )
    recs = downpipe_details(project, "gut_test", [2500], terrain_mm=-500, setback_mm=-220)
    fittings = rainwater_fittings(recs[0], recs[1:], bracket_spacing_mm=1000, clip_spacing_mm=1800)
    ids = [f["id"] for f in fittings]
    assert any(i.startswith("gbr_") for i in ids)
    assert any(i.startswith("dfun_") for i in ids)
    assert any(i.startswith("dclp_") for i in ids)
    assert any(i.startswith("dboot_") for i in ids)
    # Every sleeve fitting keeps a clean hollow bore so it never clashes with the downpipe.
    for fit in fittings:
        if fit["id"].startswith(("dfun_", "dclp_", "dboot_")):
            assert len(fit["profile_voids"]) == 1
