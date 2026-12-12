"""A sloped or drained floor moved, rotated or mirrored keeps its slope and drains with it
(placing.moved_all, rotated_all, mirrored_all)."""

import pytest

from tetragon import placing
from tetragon.floor_falls import drains_of
from tetragon.floor_slope import rise
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
SLOPED = {"id": "f", "kind": "slab", "storey": "g", "thickness_mm": 200,
          "outline": [[0, 0], [4000, 0], [4000, 2000], [0, 2000]],
          "slope": {"edge": 0, "slope_pct": 5}}  # fmt: skip
DRAINED = {**{k: v for k, v in SLOPED.items() if k != "slope"}, "id": "d",
           "drains": [{"point": [1000, 1000], "depth_mm": 20},
                      {"point": [3000, 1000], "depth_mm": 30}]}  # fmt: skip


def _low_side(slab):
    """The outline corners at the floor's own height (its slope's foot)."""
    return sorted(tuple(p) for p in slab["outline"] if abs(rise(slab, p)) < 0.01)


def test_a_mirrored_sloped_floor_keeps_its_foot_on_the_mirrored_side():
    mirrored = placing.mirrored_all([SLOPED], ["f"], (5000, 0), (5000, 1), copy=False)[0]
    # The foot was along y 0; mirrored about x 5000 it is still along y 0.
    assert _low_side(mirrored) == [(6000.0, 0.0), (10000.0, 0.0)]
    across = placing.mirrored_all([SLOPED], ["f"], (0, 3000), (1, 3000), copy=False)[0]
    assert _low_side(across) == [(0.0, 6000.0), (4000.0, 6000.0)]


@pytest.mark.parametrize(
    "transform",
    [
        lambda els: placing.moved_all(els, ["d"], 500, 700),
        lambda els: placing.rotated_all(els, ["d"], (0, 0), 90),
        lambda els: placing.mirrored_all(els, ["d"], (5000, 0), (5000, 1), copy=False),
    ],
)
def test_a_drained_floors_drains_go_with_it(transform):
    record = next(r for r in transform([DRAINED]) if r["id"] == "d")
    Project.model_validate({"id": "p", "name": "P", "storeys": STOREYS, "elements": [record]})
    # Each drain stays where it was in its floor: as far from each of its corners.
    for (point, depth), (old, old_depth) in zip(drains_of(record), drains_of(DRAINED),
                                                strict=True):  # fmt: skip
        assert depth == old_depth
        before = sorted(round(((p[0] - old[0]) ** 2 + (p[1] - old[1]) ** 2) ** 0.5)
                        for p in DRAINED["outline"])  # fmt: skip
        after = sorted(round(((p[0] - point[0]) ** 2 + (p[1] - point[1]) ** 2) ** 0.5)
                       for p in record["outline"])  # fmt: skip
        assert before == after
