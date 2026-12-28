"""Revit's slope arrows on roof plans (tetragon.roof_slope)."""

import math

import pytest

from tetragon.roof_slope import label, marks


def plane(pitch_deg, facing_deg, centre, area=20e6):
    """A roof plane's face: its normal tilted `pitch_deg` from up, toward `facing_deg` in plan."""
    p, f = math.radians(pitch_deg), math.radians(facing_deg)
    return ((math.sin(p) * math.cos(f), math.sin(p) * math.sin(f), math.cos(p)), centre, area)


def test_each_sloped_plane_points_down_its_slope_with_its_pitch():
    gable = [plane(45, 90, (5000, 2500, 9000)), plane(45, -90, (5000, -2500, 9000))]
    (south, north) = marks(gable)
    assert south[1] == pytest.approx((0, -1), abs=1e-9) and south[2] == 45.0
    assert north[1] == pytest.approx((0, 1), abs=1e-9)
    assert north[0] == (5000, 2500)


def test_flat_upright_small_and_downward_faces_get_none():
    faces = [((0, 0, 1), (0, 0, 9000), 50e6),  # a flat roof
             ((1, 0, 0), (0, 0, 8000), 10e6),  # a gable end
             ((0, 0, -1), (0, 0, 8700), 50e6),  # the underside
             plane(30, 0, (0, 0, 9000), area=0.2e6)]  # a sliver  # fmt: skip
    assert marks(faces) == []


def test_a_plane_split_by_a_dormer_gets_one_mark_on_its_largest_piece():
    big, small = plane(40, 0, (4000, 0, 9000), 30e6), plane(40, 0, (4000, 3000, 9000), 4e6)
    (mark,) = marks([small, big])
    assert mark[0] == (4000, 0)
    assert label(39.8) == "40°" and label(22.5) == "22.5°"


def test_neighbouring_pitches_clear_each_other_and_their_arrows():
    from tetragon.architectural_drawings import roof_pitch_boxes

    arrows = [((10, 4), (10, 16), "54.5°"), ((15, 4), (15, 16), "54.5°")]
    a, b = roof_pitch_boxes(arrows)
    assert a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]
    for left, top, right, bottom in (a, b):
        assert right - left >= 7 and bottom - top >= 3
        assert all(x < left or x > right for x in (10, 15))
