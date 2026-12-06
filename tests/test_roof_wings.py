import math

import pytest

from tetragon.roof_wings import MARGIN_M, wings

L = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
T = [(0, 0), (30, 0), (30, 10), (20, 10), (20, 22), (10, 22), (10, 10), (0, 10)]
U = [(0, 0), (30, 0), (30, 20), (20, 20), (20, 10), (10, 10), (10, 20), (0, 20)]
STEPPED = [(0, 0), (20, 0), (20, -2), (35, -2), (35, 12), (20, 12), (20, 10), (0, 10)]


def frame(wing):
    """The wing's rectangle as (point -> inside) in map coordinates."""
    (cx, cy), (ux, uy) = wing["corner"], wing["axis"]

    def contains(x, y, slack=1e-6):
        along = (x - cx) * ux + (y - cy) * uy
        across = -(x - cx) * uy + (y - cy) * ux
        return (
            -slack <= along <= wing["length_m"] + slack
            and -slack <= across <= wing["width_m"] + slack
        )

    return contains


def covered(outline, parts):
    """Every point of the outline (sampled on its edges and inside) lies under some wing."""
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    for p, q in zip(outline, outline[1:] + outline[:1], strict=True):
        for t in (0, 0.25, 0.5, 0.75):
            x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
            assert any(frame(w)(x, y) for w in parts), (x, y)
    step = 0.5
    y = min(ys) + step / 2
    while y < max(ys):
        x = min(xs) + step / 2
        while x < max(xs):
            inside = False
            for (x1, y1), (x2, y2) in zip(outline, outline[1:] + outline[:1], strict=True):
                if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                    inside = not inside
            if inside:
                assert any(frame(w)(x, y) for w in parts), (x, y)
            x += step
        y += step


@pytest.mark.parametrize("outline", [L, T, U, STEPPED, L[::-1]])
def test_wings_cover_the_outline_and_run_into_their_parents(outline):
    parts, reason = wings(outline, axis=(1, 0))
    assert reason is None
    covered(outline, parts)
    assert parts[0]["parent"] is None
    for wing in parts[1:]:
        parent = parts[wing["parent"]]
        # The wing runs into its parent up to the parent's middle: its far end lies inside it.
        (cx, cy), (ux, uy) = wing["corner"], wing["axis"]
        ends = [(cx, cy), (cx + ux * wing["length_m"], cy + uy * wing["length_m"])]
        assert any(frame(parent)(x, y) for x, y in ends)


def test_wing_shapes_for_l_t_u_and_a_stepped_plan():
    def summary(outline):
        parts, _ = wings(outline, axis=(1, 0))
        # Sizes without the margin each wing reaches past the outline on both sides.
        return [
            (
                round(w["length_m"] - 2 * MARGIN_M, 2),
                round(w["width_m"] - 2 * MARGIN_M, 2),
                w["parent"],
            )
            for w in parts
        ]

    assert summary(L) == [(20, 10, None), (15, 10, 0)]
    assert summary(T) == [(30, 10, None), (17, 10, 0)]
    assert summary(U) == [(30, 10, None), (15, 10, 0), (15, 10, 0)]
    # The deep end carries the higher ridge; the narrow part runs 7.5 m into it.
    assert summary(STEPPED) == [(15, 14, None), (27.5, 10, 0)]


def test_ends_are_hipped_unless_gables_and_small_steps_merge():
    rect = [(0, 0), (20, 0), (20, 10), (0, 10)]
    (hipped,), _ = wings(rect, axis=(1, 0))
    assert hipped["roof_type"] == "hip"
    (gabled,), _ = wings(rect, axis=(1, 0), gable_end=lambda p, q: abs(p[0] - q[0]) < 1e-6)
    assert gabled["roof_type"] == "gable"
    # A 0.5 m step in a facade is not a wing: the roof covers it.
    (one,), _ = wings([(0, 0), (20, 0), (20, 10), (12, 10), (12, 10.5), (0, 10.5)], axis=(1, 0))
    assert (one["length_m"], one["width_m"]) == pytest.approx((20.06, 10.56))
    # Edges 2° off still count as along the axes; the roof covers them.
    skew = [(0, 0), (20, 0.7), (19.7, 10.7), (-0.3, 10)]
    parts, _ = wings(skew, axis=(1, 0))
    covered(skew, parts)


def test_wings_turn_with_the_outline_and_refuse_angled_plans():
    angle = math.radians(30)
    u = (math.cos(angle), math.sin(angle))
    turned = [(x * u[0] - y * u[1], x * u[1] + y * u[0]) for x, y in L]
    parts, reason = wings(turned, axis=u)
    assert reason is None and len(parts) == 2
    covered(turned, parts)
    bevel = [(0, 0), (20, 0), (20, 6), (16, 10), (0, 10)]
    parts, reason = wings(bevel, axis=(1, 0))
    assert parts is None and "at an angle" in reason


def test_a_narrow_side_wing_means_no_wings():
    # A stair tower, 3 m wide and 4 m deep, on a 20 x 10 house.
    tower = [(0, 0), (20, 0), (20, 10), (11.5, 10), (11.5, 14), (8.5, 14), (8.5, 10), (0, 10)]
    parts, reason = wings(tower, axis=(1, 0))
    assert parts is None and "stair tower" in reason


def test_small_steps_merge_locally_without_pushing_a_roof_over_the_courtyard():
    # A U whose arms' inner faces each have a 0.6 m step near the courtyard's back wall at b = 10.
    u = [
        (0, 0), (30, 0), (30, 22), (20, 22), (20, 12), (20.6, 11.4), (20.6, 10),
        (9.4, 10), (9.4, 11.4), (10, 12), (10, 22), (0, 22),
    ]  # fmt: skip
    parts, reason = wings(u, axis=(1, 0))
    assert reason is None
    covered(u, parts)
    # Half a metre into the courtyard, in front of its back wall, no roof hangs over it.
    assert not any(frame(w)(15, 10.5) for w in parts)
