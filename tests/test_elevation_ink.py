"""A technical elevation's line hierarchy (tetragon.elevation_ink): its pure parts. The drawn
sheet is tested natively in test_freecad.py."""

from tetragon.elevation_ink import (
    DEEP,
    DETAIL,
    MASS,
    SILHOUETTE,
    STEP,
    coursing,
    facade_plane,
    pen,
    thinned,
)


def test_the_facade_plane_is_where_most_wall_faces_the_viewer():
    # A 16 x 15 m facade 180 mm toward the viewer; a 16 x 1.8 m garden wall 5 m in front of it.
    assert facade_plane([(180, 240e6), (5180, 28.8e6), (170, 1e6)]) == 200
    assert facade_plane([]) is None


def test_pens_follow_the_depth_step_across_an_edge_heaviest_on_the_silhouette():
    """ISO 128 widths: the silhouette 0.5, a deep step 0.35, a reveal 0.25, a slight set-back
    or a crease 0.18 for a mass and 0.13 for joinery; beyond the facade at most 0.18."""
    assert pen("wall", None, False) == SILHOUETTE == 0.5
    assert pen("window", 5000, False) == DEEP == 0.35
    assert pen("wall", 250, False) == STEP == 0.25
    assert pen("wall", 80, False) == MASS == 0.18  # a dormer front 80 mm behind a knee wall
    assert pen("window", 40, False) == DETAIL == 0.13  # a glazing bar
    assert pen("wall", None, True) == pen("wall", 5000, True) == MASS
    assert len({pen("wall", None, False), pen("wall", 1000, False), pen("wall", 200, False),
                pen("wall", 0, False), pen("door", 0, False)}) == 5  # fmt: skip


def test_a_cornices_profile_edges_reduce_to_its_outline_at_a_coarse_scale():
    # Seven level edges 20 mm apart (0.2 mm at 1:100), over one run; a second run beside it,
    # a gap along the facade apart; and a lone edge 100 mm under the first.
    profile = [((0, y), (4000, y)) for y in range(1000, 1140, 20)]
    beside = [((5000, y), (9000, y)) for y in (1000, 1020, 1040)]
    lone = [((0, 900), (4000, 900))]
    kept = thinned(profile + beside + lone, 35)
    assert sorted(kept) == sorted([profile[0], profile[-1], beside[0], beside[-1], lone[0]])
    assert thinned([], 35) == []


def test_coursing_follows_the_material_and_invents_none():
    assert coursing("roof", "slate") == coursing("roof", "red tile") == "tile"
    assert coursing("roof", "zinc") == coursing("wall", "zinc") == "seam"
    assert coursing("wall", "yellow brick") == coursing("wall", "mursten") == "masonry"
    # An unspecified or rendered wall shows no brick it may not have.
    assert coursing("wall", "unspecified") is None and coursing("wall", "rendered") is None
    assert coursing("window", "slate") is None
    assert coursing("wall", "vertical timber cladding") == "boards"
    assert coursing("wall", "træbeklædning") == "boards"
    assert coursing("wall", "timber frame") is None  # the structure, not what it wears
