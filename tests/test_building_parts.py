import math

import pytest

from tetragon.building_parts import _split, parts
from tetragon.heights import HeightGrid

GROUND = 5.0
X0, Y0 = 700000.0, 6170000.0


def grid(f, bbox, res=0.4):
    west, south, east, north = bbox
    width, height = round((east - west) / res), round((north - south) / res)
    values = []
    for row in range(height):
        for col in range(width):
            values.append(f(west + (col + 0.5) * res, north - (row + 0.5) * res))
    return HeightGrid(west, north, res, width, height, tuple(values))


def area(ring):
    return (
        abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True)))
        / 2
    )


def xs(ring):
    return sorted({round(x - X0, 1) for x, _ in ring})


BOX = (X0 - 4, Y0 - 4, X0 + 34, Y0 + 24)
RECT = [(X0, Y0), (X0 + 20, Y0), (X0 + 20, Y0 + 10), (X0, Y0 + 10)]


def test_a_block_with_a_lower_annex_is_cut_where_the_roof_steps_down():
    """A 20 x 10 m building: 12 m of it a 40° gable 9 m up, the east 8 m a flat annex 4 m up."""

    def surface(x, y):
        if not (X0 < x < X0 + 20 and Y0 < y < Y0 + 10):
            return GROUND
        if x > X0 + 12:
            return GROUND + 4
        return GROUND + 9 + math.tan(math.radians(40)) * min(y - Y0, Y0 + 10 - y)

    found = parts(RECT, grid(surface, BOX), ground=GROUND)
    assert found is not None and len(found) == 2
    annex, main = found
    assert annex["low_z"] == pytest.approx(GROUND + 4, abs=0.1)
    assert main["low_z"] > GROUND + 8.5
    assert area(annex["ring"]) == pytest.approx(80, abs=4)
    assert area(main["ring"]) == pytest.approx(120, abs=4)
    # The cut runs straight across at x = 12 m, square to the long sides.
    assert xs(annex["ring"]) == [pytest.approx(12, abs=0.3), 20]
    assert xs(main["ring"]) == [0, pytest.approx(12, abs=0.3)]
    assert len(annex["ring"]) == len(main["ring"]) == 4


def test_a_lower_rear_wing_of_an_l_is_cut_along_the_junction():
    """An L: a 20 x 10 m main block 12 m up and a 8 x 10 m rear wing 6 m up behind its west end."""
    ell = [
        (X0, Y0), (X0 + 20, Y0), (X0 + 20, Y0 + 10), (X0 + 8, Y0 + 10),
        (X0 + 8, Y0 + 20), (X0, Y0 + 20),
    ]  # fmt: skip

    def surface(x, y):
        if X0 < x < X0 + 20 and Y0 < y < Y0 + 10:
            return GROUND + 12
        if X0 < x < X0 + 8 and Y0 + 10 <= y < Y0 + 20:
            return GROUND + 6
        return GROUND

    wing, main = parts(ell, grid(surface, BOX), ground=GROUND)
    assert area(wing["ring"]) == pytest.approx(80, abs=4)
    assert area(main["ring"]) == pytest.approx(200, abs=4)
    assert sorted({round(y - Y0, 1) for _, y in wing["ring"]}) == [
        pytest.approx(10, abs=0.3),
        20,
    ]


def test_one_roof_with_a_chimney_is_one_part():
    def surface(x, y):
        if not (X0 < x < X0 + 20 and Y0 < y < Y0 + 10):
            return GROUND
        if X0 + 5 < x < X0 + 6 and Y0 + 4 < y < Y0 + 5:
            return GROUND + 16  # a chimney
        return GROUND + 9 + math.tan(math.radians(40)) * min(y - Y0, Y0 + 10 - y)

    assert parts(RECT, grid(surface, BOX), ground=GROUND) is None


def test_a_covered_courtyard_stays_with_the_block_round_it():
    """A 20 x 20 m perimeter block 12 m up round a 10 x 10 m courtyard roofed 4 m up: the
    courtyard's boundary is a loop, not a cut across, so there is no part to cut off."""
    square = [(X0, Y0), (X0 + 20, Y0), (X0 + 20, Y0 + 20), (X0, Y0 + 20)]

    def surface(x, y):
        if not (X0 < x < X0 + 20 and Y0 < y < Y0 + 20):
            return GROUND
        if X0 + 5 < x < X0 + 15 and Y0 + 5 < y < Y0 + 15:
            return GROUND + 4
        return GROUND + 12

    assert parts(square, grid(surface, BOX), ground=GROUND) is None


def test_a_cut_splits_a_polygon_into_two_anticlockwise_pieces():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    # From the bottom edge (edge 0, halfway) up to the top edge (edge 2, halfway), with a jog.
    one, two = _split(square, [(5, 0, 0, 0.5), (5, 4), (6, 4), (6, 10, 2, 0.4)])
    assert area(one) + area(two) == pytest.approx(100)
    assert {round(area(one)), round(area(two))} == {44, 56}  # 5 x 4 + 6 x 6 on the left
    for piece in (one, two):
        signed = sum(
            a[0] * b[1] - b[0] * a[1] for a, b in zip(piece, piece[1:] + piece[:1], strict=True)
        )
        assert signed > 0
    # Both ends on one edge: a notch off the bottom.
    notch, rest = _split(square, [(2, 0, 0, 0.2), (2, 3), (4, 3), (4, 0, 0, 0.4)])
    assert {round(area(notch)), round(area(rest))} == {6, 94}


def test_edges_offset_each_by_its_own_distance_and_the_step_is_masked():
    from tetragon.service import _masked, _offset_edges, _offset_inward

    rect = [(0, 0), (20000, 0), (20000, 10000), (0, 10000)]
    assert _offset_edges(rect, [-30] * 4) == _offset_inward(rect, -30)
    # Out 30 mm on three sides; past the east side, a cut, 210 mm.
    out = _offset_edges(rect, [-30, -210, -30, -30])
    assert out == [(-30, -30), (20210, -30), (20210, 10030), (-30, 10030)]
    flat = grid(lambda x, y: GROUND + 4, (X0, Y0, X0 + 4, Y0 + 4))
    cut = [((X0 + 2, Y0), (X0 + 2, Y0 + 4))]
    masked = _masked(flat, cut, 1.2)
    empty = {flat.centre(c, r)[0] - X0 for r in range(flat.height) for c in range(flat.width)
             if masked.values[r * flat.width + c] is None}  # fmt: skip
    assert min(empty) == pytest.approx(0.8 + 0.2) and max(empty) == pytest.approx(3.2 - 0.2)


def test_parts_storeys_leave_the_measurements_warnings_alone():
    """The parts' notes come back to the caller, which adds them only once the parts are
    accepted: a plan the dry run declines leaves no "tallest part" or "Part 2" warnings."""
    from tetragon.service import _part_storeys

    measured = {"ground_z": 5.0, "warnings": ["Measured"]}

    def part(eave_m, roof=None, warnings=()):
        return {"measured": {"eave_height_m": eave_m, "warnings": list(warnings)}, "roof": roof}

    plan = [part(4.0, warnings=["low"]), part(9.0, roof={"eave_z": 5.0 + 9.0})]
    plan, notes = _part_storeys(plan, 3, 4000, measured)
    assert [p["storeys"] for p in plan] == [1, 3]
    assert measured["warnings"] == ["Measured"]
    assert any("steps down" in n for n in notes) and "Part 1: low" in notes
    # 4 m storeys put the top floor 8 m up, 1 m under the tallest part's eave: no roof.
    assert plan[-1]["roof"] is None and any("tallest part gets no roof" in n for n in notes)
    assert _part_storeys([part(9.0), part(9.0)], 3, 3000, measured) == (None, [])


def test_a_cut_passing_close_by_a_corner_ends_in_it():
    """An L-shaped outline. The cut runs up 0.3 m inside the inner edge of its upright, past
    that inner corner: run on to the top edge, it would leave a strip 0.3 m wide between it and
    the edge, which no wall fits. It ends in the corner it passes within 1 m of instead."""
    from tetragon.building_parts import _run_out

    ell = [(0, 0), (20, 0), (20, 10), (12, 10), (12, 30), (0, 30)]
    x, y, edge, along = _run_out((11.7, 5), (11.7, 6), ell)
    assert (x, y) == (12, 10) and ell[edge] == (12, 10) and along == 0.0
    # Further than a metre from it, the cut runs on to the boundary as before.
    x, y, edge, along = _run_out((10.5, 5), (10.5, 6), ell)
    assert (x, y) == pytest.approx((10.5, 30)) and ell[edge] == (12, 30)
