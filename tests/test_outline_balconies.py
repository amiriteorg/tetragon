"""Outline balconies: a balcony of any shape, its frame round the outline, the railing along every
edge clear of walls, and the deck split where the walls turn round a corner of the building."""

import json
import math

import pytest
from pydantic import ValidationError

from tetragon.balcony_documentation import dimension_annotations
from tetragon.models import Balcony
from tetragon.placing import balcony_on_path
from tetragon.render_mesh import (
    balcony_outline,
    board_zones,
    deck_boards,
    deck_extents,
    material_role,
    railing_segments,
    wall_runs,
)
from tetragon.studio import balcony_front, balcony_plan

C45 = math.cos(math.radians(45))
# Bent round a bay's convex corner (0, 0): 1200 along the bay's 45° side, 2000 along its front,
# 1500 deep throughout (placing.balcony_on_path draws exactly this).
BAY = [(-C45 * 1200, -C45 * 1200), (0, 0), (2000, 0)]


def bent(**extra):
    return Balcony(id="b", storey="g", **balcony_on_path(BAY, 1500, clearance_mm=0), **extra)


def test_balcony_on_path_bends_the_deck_round_the_corner_at_a_constant_depth():
    placed = balcony_on_path(BAY, 1500, clearance_mm=0)
    assert placed["origin"] == [0, 0] and placed["rotation_deg"] == 0
    assert placed["wall_edges"] == [0, 1]
    outline = placed["outline"]
    assert outline[:3] == [[-848.5281, -848.5281], [0, 0], [2000, 0]]
    # Square ends 1500 out from each wall, the front mitred on the corner's bisector.
    assert outline[3] == [2000, 1500]
    mitre = outline[4]
    assert mitre[1] == 1500 and math.isclose(
        mitre[0], -1500 * math.tan(math.radians(22.5)), abs_tol=1e-3
    )
    end = outline[5]
    assert math.isclose(math.dist(end, outline[0]), 1500, abs_tol=1e-3)
    # The same walls turned and moved anywhere give the same balcony in its own coordinates.
    turn = math.radians(-117)

    def moved(p):
        return (
            4000 + p[0] * math.cos(turn) - p[1] * math.sin(turn),
            -900 + p[0] * math.sin(turn) + p[1] * math.cos(turn),
        )

    again = balcony_on_path([moved(p) for p in BAY], 1500, clearance_mm=0)
    assert again["outline"] == outline
    assert math.isclose(again["rotation_deg"], 243, abs_tol=1e-6)
    assert again["origin"] == [round(c, 3) for c in moved((0, 0))]
    # One depth per wall; the local x runs along the chosen wall.
    deeper = balcony_on_path(BAY, [1200, 1500], axis_edge=0, clearance_mm=0)
    assert deeper["rotation_deg"] == 45 and deeper["origin"] == [-848.5281, -848.5281]
    # By default it stands a hair (0.01 mm) off the walls, all along them.
    off = balcony_on_path(BAY, 1500)["outline"]
    assert off[1:3] == [[0, 0], [2000.0041, 0]] and off[3] == [2000.0041, 1500]
    assert math.isclose((off[0][1] - off[0][0]) * C45, 0, abs_tol=1e-4)
    with pytest.raises(ValueError, match="two points"):
        balcony_on_path([BAY[0]], 1500)
    with pytest.raises(ValueError, match="in line"):
        balcony_on_path([(0, 0), (1000, 0), (2000, 0)], 1500)
    with pytest.raises(ValueError, match="depth"):
        balcony_on_path(BAY, [1500])


def test_an_outline_balcony_sets_its_extents_and_older_files_are_unchanged():
    balcony = bent()
    assert (balcony.width_mm, balcony.projection_mm) == (3909.188, 2348.528)
    x0, x1, y0, y1 = deck_extents(balcony.model_dump())
    assert (balcony.width_mm, balcony.projection_mm) == (round(x1 - x0, 3), round(y1 - y0, 3))
    # Without an outline, nothing new is written, and a rectangle reads back as before.
    plain = Balcony(id="r", storey="g")
    data = json.loads(plain.model_dump_json())
    assert "outline" not in data and "wall_edges" not in data
    assert Balcony.model_validate(data) == plain
    assert Balcony.model_validate_json(balcony.model_dump_json()) == balcony


def test_the_railing_runs_along_every_edge_clear_of_walls_and_ends_20_mm_off_them():
    spec = bent().model_dump()
    points, labels = balcony_outline(spec)
    assert labels == [5, 4, 3, 2, "wall"]  # clockwise from the end on the 45° wall
    runs = railing_segments(spec)
    assert len(runs) == 4
    # The first run starts 20 mm in front of the 45° wall (the line y = x) and 20 mm inside the
    # deck's end; the last ends 20 mm in front of the bay front (y = 0).
    (x, y), _ = runs[0]
    assert math.isclose((y - x) * C45, 20, abs_tol=1e-6)
    assert math.isclose(runs[-1][1][1], 20, abs_tol=1e-6) and runs[-1][1][0] == pytest.approx(1980)
    for (_, b), (a, _) in zip(runs, runs[1:], strict=False):
        assert a == pytest.approx(b)  # one continuous run round the outer corners
    # A rectangle drawn as an outline has the rectangle's railing.
    square = Balcony(
        id="o", storey="g", outline=[(0, 0), (3000, 0), (3000, 1500), (0, 1500)], wall_edges=[0]
    )
    assert railing_segments(square.model_dump()) == railing_segments(
        Balcony(id="r", storey="g").model_dump()
    )


@pytest.mark.parametrize("backwards", [False, True])
def test_a_railing_opening_names_its_edge_by_index_from_its_first_point(backwards):
    placed = balcony_on_path(BAY, 1500, clearance_mm=0)
    outline, edge = placed["outline"], 3  # the front, drawn from (2000, 1500) toward the mitre
    walls = placed["wall_edges"]
    if backwards:  # drawn the other way round: edge i becomes n - 2 - i
        count = len(outline)
        outline = outline[::-1]
        walls = sorted((count - 2 - i) % count for i in walls)
        edge = (count - 2 - edge) % count
    balcony = Balcony(
        id="b",
        storey="g",
        outline=outline,
        wall_edges=walls,
        railing_openings=[dict(edge=edge, offset_mm=200, width_mm=900)],
    )
    front = [s for s in railing_segments(balcony.model_dump()) if s[0][1] == s[1][1] == 1480]
    xs = sorted(x for s in front for x, _ in s)
    # The front's railing runs from x = -613 (inside the mitre) to 1980; drawn from (2000, 1500)
    # the opening starts 200 along from 1980; drawn backwards, 200 along from the mitre end.
    gap = (1780 - 900, 1780) if not backwards else (xs[0] + 200, xs[0] + 1100)
    assert any(x == pytest.approx(gap[0]) for x in xs) and any(
        x == pytest.approx(gap[1]) for x in xs
    )


@pytest.mark.parametrize(
    "change, message",
    [
        (dict(wall_edges=[]), "wall_edges"),
        (dict(wall_edges=[0, 1, 2, 3, 4, 5]), "clear of walls"),
        (dict(wall_edges=[0, 0]), "wall_edges"),
        (dict(wall_edges=[0, 9]), "wall_edges"),
        (dict(left_splay_mm=200), "splays"),
        (dict(right_railing=False), "splays"),
        (dict(mounting="long_tension_rod"), "rectangular"),
        (dict(screen_side="left"), "rectangular"),
        (dict(railing_openings=[dict(edge="front", offset_mm=0, width_mm=900)]), "by index"),
        (dict(railing_openings=[dict(edge=0, offset_mm=0, width_mm=900)]), "by index"),
        (dict(railing_openings=[dict(edge=3, offset_mm=2400, width_mm=900)]), "fit"),
        (dict(railing_openings=[dict(edge=3, offset_mm=40, width_mm=900)]), "80 mm"),
    ],
)
def test_outline_balconies_refuse_what_they_cannot_build(change, message):
    with pytest.raises(ValidationError, match=message):
        Balcony(id="b", storey="g", **{**balcony_on_path(BAY, 1500, clearance_mm=0), **change})


def test_outline_shapes_the_frame_and_boards_cannot_follow_are_refused():
    with pytest.raises(ValidationError, match="three points"):
        Balcony(id="b", storey="g", outline=[(0, 0), (3000, 0)], wall_edges=[0])
    # A U round a pier: a board along the wall would cross the deck twice.
    u = [(0, 0), (3000, 0), (3000, 1500), (2000, 1500), (2000, 500), (1000, 500), (1000, 1500),
         (0, 1500)]  # fmt: skip
    with pytest.raises(ValidationError, match="cross"):
        Balcony(id="b", storey="g", outline=u, wall_edges=[0])
    # A 100 mm finger: the 70 mm frame on both its sides leaves nothing between them.
    finger = [(0, 0), (3000, 0), (3000, 400), (1600, 400), (1600, 1500), (1500, 1500),
              (1500, 400), (0, 400)]  # fmt: skip
    with pytest.raises(ValidationError, match="no deck"):
        Balcony(id="b", storey="g", outline=finger, wall_edges=[0])
    with pytest.raises(ValidationError, match="index"):
        Balcony(id="b", storey="g", railing_openings=[dict(edge=1, offset_mm=0, width_mm=900)])


def test_the_deck_splits_on_the_mitre_and_each_zone_s_boards_run_along_its_wall():
    spec = bent().model_dump()
    zones, mitres = board_zones(spec)
    assert len(zones) == 2 and len(mitres) == 1
    (corner, (dx, dy)) = mitres[0]
    assert corner == (0, 0)
    assert math.isclose(math.atan2(dy, dx), math.radians(112.5), abs_tol=1e-9)  # the bisector
    # The boards of the zone on the 45° wall run along it, those on the front along the front.
    for polygon, u, _ in zones:
        wall = (C45, C45) if abs(u[0]) < 0.99 else (1, 0)
        assert abs(u[0] * wall[1] - u[1] * wall[0]) < 1e-9
        # Every zone lies on its own side of the mitre.
        sides = {
            round(math.copysign(1, (x * dy - y * dx)), 0)
            for x, y in polygon
            if abs(x * dy - y * dx) > 1e-6
        }
        assert len(sides) == 1
    rows = deck_boards(spec)
    assert len(rows) == sum(
        math.ceil((max(a) - min(a) + 6) / 126)
        for a in ([x * n[0] + y * n[1] for x, y in z] for z, _, n in zones)
    )
    # One fitted board along the wall run, handrails after it: material roles count them all.
    product = bent(frame_profile="upe160", handrail_width_mm=70).model_dump()
    assert len(wall_runs(product)) == 1
    count = 1 + len(rows) + 1 + 4 + 20
    roles = [material_role(product, i, count) for i in range(count)]
    assert roles[0] == "metal" and roles[1 : len(rows) + 6] == ["deck"] * (len(rows) + 5)
    assert set(roles[len(rows) + 6 :]) == {"metal"}


def test_one_wall_edge_keeps_one_zone_whatever_the_other_walls():
    # A niche: walls on three sides meet in inside corners, so the deck is not split.
    niche = Balcony(
        id="n",
        storey="g",
        outline=[(0, 0), (3000, 0), (3000, 1500), (0, 1500)],
        wall_edges=[0, 1, 3],
    ).model_dump()
    zones, mitres = board_zones(niche)
    assert len(zones) == 1 and not mitres and abs(zones[0][1][0]) == 1
    assert railing_segments(niche) == [((20, 1480), (2980, 1480))]


def test_plan_dimensions_give_the_width_along_the_facade_and_the_depth_at_the_chosen_end():
    spec = bent().model_dump(mode="json")
    plan = dict(kind="plan", axis="z")
    dims = {a["id"].split("_")[-1]: a for a in dimension_annotations(spec, 0, plan)}
    assert set(dims) == {"width", "depth"}
    (a, b) = dims["width"]["points"]
    x0, x1, _, y1 = deck_extents(spec)
    assert (a[0], b[0], a[1], b[1]) == pytest.approx((x0, x1, y1, y1))
    (a, b) = dims["depth"]["points"]
    assert math.dist(a[:2], b[:2]) == pytest.approx(1500)
    assert a[:2] == pytest.approx([2000, 0])  # the right-hand end, from its wall
    left = {
        a["id"].split("_")[-1]: a for a in dimension_annotations(spec, 0, plan, depth_side="left")
    }["depth"]
    (a, b) = left["points"]
    assert a[:2] == pytest.approx(list(BAY[0])) and math.dist(a[:2], b[:2]) == pytest.approx(1500)
    # On the facade elevation, the width alone, at the frame's underside.
    front = dimension_annotations(spec, 0, dict(kind="elevation", axis="y", direction=1))
    assert [d["id"] for d in front] == ["b_width"]


def test_the_family_editor_sketches_an_outline_balcony():
    spec = bent().model_dump(mode="json")
    plan = balcony_plan(spec)
    walls = [s for s in plan if s.get("role") == "wall"]
    assert len(walls) == 2
    assert balcony_front(spec)
