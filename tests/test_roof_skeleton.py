import math
import random

import pytest

from tetragon.roof_skeleton import _area, skeleton

RECT = [(0, 0), (20, 0), (20, 10), (0, 10)]
L = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
T = [(0, 0), (30, 0), (30, 10), (20, 10), (20, 22), (10, 22), (10, 10), (0, 10)]
U = [(0, 0), (30, 0), (30, 20), (20, 20), (20, 10), (10, 10), (10, 20), (0, 20)]
PARALLELOGRAM = [(0, 0), (30, 0), (34, 10), (4, 10)]


def check(points, weights, facets):
    """The facets tile the outline and each point's time is its distance from its eave."""
    assert facets is not None
    total = sum(abs(_area([(x, y) for x, y, _ in f])) for f in facets.values())
    assert total == pytest.approx(_area(points), rel=1e-6)
    for i, facet in facets.items():
        assert weights[i] > 0
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % len(points)]
        length = math.hypot(x2 - x1, y2 - y1)
        for x, y, t in facet:
            assert t >= -1e-9
            assert (-(y2 - y1) * (x - x1) + (x2 - x1) * (y - y1)) / length == pytest.approx(t)


def ridge(facets):
    return max(t for f in facets.values() for _, _, t in f)


def test_a_rectangle_is_hipped_or_gabled_by_its_ends():
    hip = skeleton(RECT, [1, 1, 1, 1])
    check(RECT, [1, 1, 1, 1], hip)
    assert ridge(hip) == pytest.approx(5)
    # The long slopes are trapezoids from x 5 to 15 at the ridge; the ends are triangles.
    assert sorted(len(f) for f in hip.values()) == [3, 3, 4, 4]
    assert {(x, y) for x, y, t in hip[0] if t > 0} == {(15, 5), (5, 5)}
    gable = skeleton(RECT, [1, 0, 1, 0])
    check(RECT, [1, 0, 1, 0], gable)
    assert set(gable) == {0, 2}  # the gable ends stand still: no facet of their own
    assert {(x, y) for x, y, t in gable[0] if t > 0} == {(20, 5), (0, 5)}
    lean_to = skeleton(RECT, [1, 0, 0, 0])
    check(RECT, [1, 0, 0, 0], lean_to)
    assert ridge(lean_to) == pytest.approx(10)  # one slope up to the party wall


@pytest.mark.parametrize("points", [L, T, U, PARALLELOGRAM])
def test_l_t_u_and_angled_plans_get_hips_valleys_and_ridges(points):
    weights = [1] * len(points)
    facets = skeleton(points, weights)
    check(points, weights, facets)
    assert len(facets) == len(points)
    assert ridge(facets) == pytest.approx(5)  # every wing is 10 deep


def test_an_l_with_gabled_wing_ends():
    weights = [1, 0, 1, 1, 0, 1]
    facets = skeleton(L, weights)
    check(L, weights, facets)
    # The valley runs from the inner corner to the middle where the two ridges meet.
    assert any((x, y) == (10, 10) for x, y, _ in facets[2])
    assert any((x, y, t) == pytest.approx((5, 5, 5)) for x, y, t in facets[2])


def staircase(rng):
    """An anticlockwise staircase: along the bottom, then up and left in random steps."""
    points, x, y = [(0, 0), (30, 0)], 30, 0
    for step_x in sorted(rng.sample(range(1, 30), 4), reverse=True):
        y += rng.randint(3, 9)
        points += [(x, y), (step_x, y)]
        x = step_x
    y += rng.randint(3, 9)
    return points + [(x, y), (0, y)]


def test_random_staircase_outlines_tile():
    """Every result tiles its outline exactly; none is silently wrong."""
    rng = random.Random(7)
    for _ in range(40):
        points = staircase(rng)
        weights = [1] * len(points)
        check(points, weights, skeleton(points, weights))


def test_bad_outlines_decline():
    assert skeleton(RECT[::-1], [1, 1, 1, 1]) is None  # clockwise
    assert skeleton(RECT[:2], [1, 1]) is None
    assert skeleton(RECT, [1, 1, 1]) is None
    assert skeleton([(0, 0), (10, 0), (10, 0), (0, 10)], [1, 1, 1, 1]) is None  # a null edge


def test_a_profile_runs_through_its_knees_then_at_the_top_pitch():
    from tetragon.roof_skeleton import height

    mansard = [(0, 0), (2, 5.5)]
    assert height(1, mansard, 0.4) == pytest.approx(2.75)
    assert height(2, mansard, 0.4) == pytest.approx(5.5)
    assert height(4, mansard, 0.4) == pytest.approx(6.3)
    assert height(3, [(0, 0)], 1.0) == pytest.approx(3)  # no knees: one pitch


def test_the_underside_keeps_each_slope_its_normal_thickness():
    from tetragon.roof_skeleton import height, underside

    # One slope: the underside is the top lowered by thickness / cos(pitch).
    points, tan_top = underside([(0, 0)], 1.0, 0.2)
    assert tan_top == 1.0 and points == [(0, pytest.approx(-0.2 * math.sqrt(2)))]
    # A mansard: 70° to a knee 2 m in, then 20°. Away from the knee, each slope's underside
    # lies 0.2 m from its top, measured square to the slope.
    steep, shallow = math.tan(math.radians(70)), math.tan(math.radians(20))
    top = [(0, 0), (2, 2 * steep)]
    under = underside(top, shallow, 0.2)
    for t, slope in ((0.5, steep), (4.0, shallow)):
        gap = height(t, top, shallow) - height(t, *under)
        assert gap * math.cos(math.atan(slope)) == pytest.approx(0.2)
    # The underside's knee lies further in than the top's (the steep slope is the thicker).
    assert 2 < under[0][1][0] < 2.2
    # A roof cut flat at the top: 45° to 3 m, then flat.
    flat = underside([(0, 0), (3, 3)], 0.0, 0.2)
    assert height(5, *flat) == pytest.approx(2.8)
    # A knee too close for the thickness has no underside of its own.
    assert underside([(0, 0), (0.01, 0.05), (0.02, 0.05)], 0.0, 0.5) is None


def test_bands_cut_a_facet_where_its_slope_changes():
    from tetragon.roof_skeleton import bands

    hip = skeleton(RECT, [1, 1, 1, 1])
    long_side = hip[0]  # a trapezoid from the eave (t 0) to the ridge (t 5)
    parts = bands(long_side, [2.0, 4.0])
    assert len(parts) == 3
    areas = [abs(_area([(x, y) for x, y, _ in part])) for part in parts]
    assert sum(areas) == pytest.approx(abs(_area([(x, y) for x, y, _ in long_side])))
    for part, (low, high) in zip(parts, ((0, 2), (2, 4), (4, 5)), strict=True):
        assert min(t for _, _, t in part) == pytest.approx(low)
        assert max(t for _, _, t in part) == pytest.approx(high)
    assert bands(long_side, []) == [long_side]
    assert len(bands(long_side, [6.0])) == 1  # a knee above the ridge cuts nothing
