"""Revit's floor laid to falls toward a drain (tetragon.floor_falls, models.SlabDrain)."""

import pytest
from pydantic import ValidationError

from tetragon import floor_falls
from tetragon.models import Project

ROOM = [[0, 0], [3000, 0], [3000, 2000], [0, 2000]]


def test_the_top_falls_from_every_edge_to_the_drain():
    triangles = floor_falls.top(ROOM, (2000, 1000), 50, 20)
    assert len(triangles) == 4
    assert all(t[0][2] == 50 and t[1][2] == 50 and t[2] == (2000, 1000, 30) for t in triangles)
    assert floor_falls.top(ROOM[::-1], (2000, 1000), 50, 20)[0][:2] == triangles[0][:2]
    assert floor_falls.fall_pct(ROOM, (2000, 1000), 20) == pytest.approx(2.0)  # 20 over 1000
    assert len(floor_falls.split_lines(ROOM, (2000, 1000))) == 4
    circle, *cross = floor_falls.symbol((2000, 1000), 60)
    assert len(cross) == 2 and circle[0] == pytest.approx(circle[-1])


def test_a_drain_must_see_every_edge():
    floor_falls.check(ROOM, (1500, 1000))
    with pytest.raises(ValueError, match="doesn't face"):
        floor_falls.check(ROOM, (3500, 1000))  # outside
    ell = [[0, 0], [4000, 0], [4000, 1000], [1000, 1000], [1000, 3000], [0, 3000]]
    floor_falls.check(ell, (500, 500))  # in the corner, it sees both legs
    with pytest.raises(ValueError, match="doesn't face"):
        floor_falls.check(ell, (3500, 500))  # down one leg, the other is behind an edge


def test_the_floor_checks_its_drain(project_data):
    slab = {"id": "bath", "kind": "slab", "storey": project_data["storeys"][0]["id"],
            "outline": ROOM, "thickness_mm": 200,
            "layers": [{"material": "Concrete", "thickness_mm": 150},
                       {"material": "Screed", "thickness_mm": 50}],
            "drain": {"point": [2000, 1000], "depth_mm": 20}}  # fmt: skip
    saved = Project.model_validate({**project_data, "elements": [slab]}).model_dump(mode="json")
    assert saved["elements"][0]["drain"] == {"point": [2000.0, 1000.0], "depth_mm": 20.0}
    deep = {**slab, "drain": {"point": [2000, 1000], "depth_mm": 60}}
    with pytest.raises(ValidationError, match="top layer"):
        Project.model_validate({**project_data, "elements": [deep]})
    both = {**slab, "slope": {"edge": 0, "slope_pct": 2}}
    with pytest.raises(ValidationError, match="not both"):
        Project.model_validate({**project_data, "elements": [both]})
    flat = {k: v for k, v in slab.items() if k != "drain"}
    assert "drain" not in Project.model_validate(
        {**project_data, "elements": [flat]}).model_dump(mode="json")["elements"][0]  # fmt: skip


def test_several_drains_triangulate_the_floor_between_them():
    two = [((1500, 1000), 20), ((4500, 1000), 30)]
    wide = [[0, 0], [6000, 0], [6000, 2000], [0, 2000]]
    planes = floor_falls.surface(wide, two, 50)
    corners = {(x, y) for x, y in wide}
    heights = {(p[0], p[1]): p[2] for t in planes for p in t}
    assert heights[(1500, 1000)] == 30 and heights[(4500, 1000)] == 20
    assert all(heights[c] == 50 for c in corners)
    assert all(any(p[2] < 50 for p in t) for t in planes)  # every plane falls to a drain
    area = sum(abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2
               for a, b, c in planes)  # fmt: skip
    assert area == pytest.approx(6000 * 2000)
    # Anticlockwise from above, as the builder's faces need.
    assert all((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0
               for a, b, c in planes)  # fmt: skip
    lines = floor_falls.fall_lines(wide, two)
    assert [(1500, 1000), (4500, 1000)] in lines  # the drains joined: water parts between them
    # One drain that sees every edge keeps its fan, as before.
    one = [((2000, 1000), 20)]
    assert floor_falls.surface(ROOM, one, 50) == floor_falls.top(ROOM, (2000, 1000), 50, 20)
    assert floor_falls.fall_lines(ROOM, one) == floor_falls.split_lines(ROOM, (2000, 1000))


def test_a_drain_an_edge_hides_is_triangulated_not_refused(project_data):
    ell = [[0, 0], [4000, 0], [4000, 1000], [1000, 1000], [1000, 3000], [0, 3000]]
    planes = floor_falls.surface(ell, [((3500, 500), 20)], 50)
    area = sum(abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2
               for a, b, c in planes)  # fmt: skip
    assert area == pytest.approx(4000 * 1000 + 1000 * 2000)
    slab = {"id": "ell", "kind": "slab", "storey": project_data["storeys"][0]["id"],
            "outline": ell, "thickness_mm": 200, "drain": {"point": [3500, 500]}}  # fmt: skip
    Project.model_validate({**project_data, "elements": [slab]})


@pytest.mark.parametrize(
    "drains, message",
    [
        ([[1000, 1000], [3500, 1000]], "outside its floor"),
        ([[1000, 1000], [2700, 1700]], "in an opening"),
        ([[1000, 1000], [1200, 1000]], "300 mm apart"),
        ([[1000, 1000], [2980, 1000]], "inside its floor's edge"),
        ([[1000, 1000]], "drains are two or more"),
    ],
)
def test_drains_stand_apart_inside_the_floor(project_data, drains, message):
    slab = {"id": "bath", "kind": "slab", "storey": project_data["storeys"][0]["id"],
            "outline": ROOM, "thickness_mm": 200,
            "openings": [[[2500, 1500], [2900, 1500], [2900, 1900], [2500, 1900]]],
            "drains": [{"point": p} for p in drains]}  # fmt: skip
    with pytest.raises(ValidationError, match=message):
        Project.model_validate({**project_data, "elements": [slab]})
    both = {**slab, "drains": [{"point": [500, 500]}, {"point": [1500, 500]}],
            "drain": {"point": [1000, 1500]}}  # fmt: skip
    with pytest.raises(ValidationError, match="not both"):
        Project.model_validate({**project_data, "elements": [both]})
