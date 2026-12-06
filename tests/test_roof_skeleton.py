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
