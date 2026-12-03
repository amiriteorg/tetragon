"""Sweep-profile generators, transforms and checks: the editor must agree with the build."""

import os
import random
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon import profiles
from tetragon.families import PRESETS
from tetragon.models import Sweep


def build_error(profile, voids=()):
    """What the build says: the Sweep model's validation of this profile, or None."""
    try:
        Sweep(
            id="s",
            storey="g",
            path=[(0, 0, 0), (1000, 0, 0)],
            profile=profile,
            profile_voids=list(voids),
        )
    except ValidationError as exc:
        return exc.errors()[0]["msg"]
    return None


def test_module_imports_without_pydantic():
    code = "import sys, tetragon.profiles; print(sorted({'pydantic', 'httpx'} & set(sys.modules)))"
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(Path(profiles.__file__).parents[1])},
    )
    assert result.stdout.strip() == "[]"


@pytest.mark.parametrize("name", sorted(profiles.GENERATORS))
def test_generators_make_valid_counter_clockwise_profiles(name):
    points = profiles.generate(name)
    assert profiles.validate(points) is None and build_error(points) is None
    assert profiles.signed_area(points) > 0
    assert points[0] != points[-1] and all(len(p) == 2 for p in points)
    assert profiles.errors(points) == []


def test_stepped_cornice_reproduces_the_masonry_cornice_preset():
    assert profiles.stepped_cornice() == PRESETS["masonry-cornice"]["profile"]
    assert profiles.stepped_cornice([[40, 30]]) == [[0, 0], [40, 0], [40, 30], [0, 30]]


def test_half_round_gutter_size_and_bead():
    points = profiles.half_round_gutter(150, 2, 32)
    (x0, y0), (x1, y1) = profiles.bbox(points)
    assert (x0, y0, x1, y1) == pytest.approx((-75, -75, 75, 0))
    beaded = profiles.half_round_gutter(150, 2, 32, bead_mm=12)
    (_, _), (bx1, by1) = profiles.bbox(beaded)
    assert by1 > 5 and bx1 > 75 and profiles.validate(beaded) is None
    with pytest.raises(ValueError):
        profiles.half_round_gutter(150, 80)
    with pytest.raises(ValueError):
        profiles.half_round_gutter(150, 2, bead_mm=1)


def test_handrail_cumaru_70_by_45_with_rounded_top_edges():
    rect = profiles.handrail(70, 45)
    assert rect == [[35, 0], [35, 45], [-35, 45], [-35, 0]]
    rounded = profiles.handrail(70, 45, radius_mm=6, segments=6)
    m = profiles.metrics(rounded)
    assert (m["width_mm"], m["height_mm"]) == pytest.approx((70, 45))
    # Two corners lose r² (1 - π/4) each.
    assert m["area_mm2"] == pytest.approx(70 * 45 - 2 * 36 * (1 - 3.14159 / 4), rel=2e-3)
    chamfered = profiles.handrail(70, 45, chamfer_mm=5, edges="all")
    assert len(chamfered) == 8 and profiles.metrics(chamfered)["area_mm2"] == 70 * 45 - 4 * 12.5
    with pytest.raises(ValueError):
        profiles.handrail(70, 45, chamfer_mm=5, radius_mm=5)
    with pytest.raises(ValueError):
        profiles.handrail(70, 45, radius_mm=40)


def test_other_generators_dimensions():
    assert profiles.box_gutter(120, 90, 2, 30)[-1] == [0, 120]
    assert profiles.l_angle(50, 40, 5, drip_mm=15)[2:4] == [[45, -15], [50, -15]]
    assert profiles.eave_kick(600, 80) == [[0, 0], [600, 0], [0, 80]]
    assert profiles.eave_kick(600, 80, 10)[2] == [600, 10]
    for form in ("recta", "reversa"):
        ogee = profiles.ogee_cornice(150, 120, 16, form, 20)
        assert profiles.bbox(ogee) == ((0, 0), (120, 170))
    # The two forms bulge on opposite sides of the straight chamfer at mid-height.
    recta = dict((round(y), x) for x, y in profiles.ogee_cornice(form="recta", band_mm=0))
    reversa = dict((round(y), x) for x, y in profiles.ogee_cornice(form="reversa", band_mm=0))
    assert recta[38] > 120 * 38 / 150 > reversa[38]
    with pytest.raises(ValueError):
        profiles.generate("spiral")


def test_transforms_keep_profiles_valid_and_counter_clockwise():
    base = profiles.l_angle(drip_mm=10)
    for points in (
        profiles.mirror_x(base),
        profiles.mirror_y(base),
        profiles.rotate90(base),
        profiles.rotate90(base, 3),
        profiles.translate(base, 15, -7),
    ):
        assert profiles.validate(points) is None and profiles.signed_area(points) > 0
    assert profiles.rotate90(base, 4) == base
    assert profiles.mirror_x(profiles.mirror_x(base)) == base
    moved, voids = profiles.origin_to(base, "top-right", [[[10, 10], [12, 10], [12, 12]]])
    assert profiles.bbox(moved)[1] == (0, 0)
    assert voids == [[[-40, -40], [-38, -40], [-38, -38]]]
    centred, _ = profiles.origin_to(profiles.rectangle(100, 50), "bottom-center")
    assert profiles.bbox(centred) == ((-50, 0), (50, 50))
    with pytest.raises(ValueError):
        profiles.corner_offset(base, "middle")


def test_snap_and_metrics():
    assert profiles.snap(12.4, 5) == 10 and profiles.snap(12.6, 5) == 15
    assert profiles.snap_point([3.2, -7.7], 1) == [3, -8]
    assert profiles.snap(3.3, 0) == 3.3
    outline = profiles.rectangle(100, 50)
    void = [[10, 10], [30, 10], [30, 20], [10, 20]]
    m = profiles.metrics(outline, [void])
    assert m["area_mm2"] == 5000 - 200 and m["orientation"] == "ccw"
    assert m["bbox"] == [[0, 0], [100, 50]] and m["edge_lengths_mm"] == [100, 50, 100, 50]
    assert profiles.metrics(outline[::-1])["orientation"] == "cw"


def test_diagnose_locates_each_problem():
    bowtie = [[0, 0], [10, 10], [0, 10], [10, 0]]
    codes = {p["code"]: p for p in profiles.diagnose(bowtie)}
    assert codes["crossing"]["edges"] == [0, 2]
    short = profiles.diagnose([[0, 0], [100, 0], [100, 0.5], [0, 50]])
    assert [p["code"] for p in short] == ["short"] and short[0]["edges"] == [1]
    duplicate = profiles.diagnose([[0, 0], [10, 0], [0, 0], [0, 10]])
    assert duplicate[0]["code"] == "duplicate" and duplicate[0]["vertices"] == [0, 2]
    clockwise = profiles.diagnose(profiles.rectangle()[::-1])
    assert [p["code"] for p in clockwise] == ["orientation"] and clockwise[0]["warning"]
    assert profiles.errors(profiles.rectangle()[::-1]) == []
    outline = profiles.rectangle(100, 50)
    outside = profiles.diagnose(outline, [[[90, 10], [120, 10], [120, 20]]])
    assert [(p["code"], p["ring"]) for p in outside] == [("void-outside", 0)]
    a, b = [[10, 10], [40, 10], [40, 40]], [[20, 12], [45, 12], [45, 45]]
    overlap = profiles.diagnose(outline, [a, b])
    assert ("void-overlap", 1) in [(p["code"], p["ring"]) for p in overlap]
    assert profiles.diagnose([[0, 0], [1e7, 0], [0, 5]])[0]["code"] == "range"
    assert profiles.diagnose([[0, 0], [1, 0]])[0]["code"] == "count"


def random_ring(rng, n, size, offset=(0, 0)):
    return [[rng.randint(0, size) + offset[0], rng.randint(0, size) + offset[1]] for _ in range(n)]


def test_validity_matches_the_build_on_random_and_generated_profiles():
    """The canvas must never call a profile valid that the build rejects, or the reverse."""
    rng = random.Random(20261118)
    cases = []
    for _ in range(3000):
        # A coarse grid makes repeats, collinear touches and crossings common.
        outline = random_ring(rng, rng.randint(3, 8), rng.choice([3, 6, 40, 400]))
        voids = [
            random_ring(
                rng, rng.randint(3, 5), rng.choice([2, 10, 100]), (rng.randint(0, 200),) * 2
            )
            for _ in range(rng.choice([0, 0, 1, 2]))
        ]
        cases.append((outline, voids))
    for name in profiles.GENERATORS:
        base = profiles.generate(name)
        (x0, y0), (x1, y1) = profiles.bbox(base)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        small = [[cx - 2, cy - 2], [cx + 2, cy - 2], [cx + 2, cy + 2], [cx - 2, cy + 2]]
        for points in (base, profiles.mirror_x(base), profiles.rotate90(base, 2)):
            cases += [(points, []), (points, [small]), (points[::-1], [])]
        cases.append((base, [profiles.translate(base, 0.5, 0.5)]))  # a void that is too big
        cases.append((base[:2] + base[1:], []))  # a repeated vertex
    valid = 0
    for outline, voids in cases:
        expected = build_error(outline, voids)
        verdict = profiles.validate(outline, voids)
        assert (verdict is None) == (expected is None), (outline, voids, verdict, expected)
        if expected is not None:
            assert verdict in expected, (verdict, expected)
        assert (not profiles.errors(outline, voids)) == (expected is None), (outline, voids)
        valid += expected is None
    # Both verdicts are well represented.
    assert 200 < valid < len(cases) - 200, valid
