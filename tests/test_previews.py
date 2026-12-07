"""Families-tab previews: pure 2D drawings that follow the build's own layout rules."""

import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tetragon import studio
from tetragon.families import PRESETS, instantiate
from tetragon.library import family_schema
from tetragon.models import Balcony
from tetragon.render_mesh import balcony_outline, railing_segments


def spec(family_id, **overrides):
    kind = PRESETS[family_id]["kind"]
    return studio.with_defaults(family_schema(kind)["fields"], instantiate(family_id, **overrides))


def by_role(shapes, role):
    return [s for s in shapes if s["role"] == role]


def test_previews_import_without_pydantic():
    code = (
        "import sys; from tetragon import studio; "
        "studio.family_preview('window', dict(kind='window', width_mm=1200, height_mm=1500, "
        "frame_mm=60, mullion_mm=40, columns=2, rows=2, glass_mm=24, depth_mm=100)); "
        "print(sorted({'pydantic', 'httpx'} & set(sys.modules)))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(Path(studio.__file__).parents[1])},
    )
    assert result.stdout.strip() == "[]"


@pytest.mark.parametrize("family_id", sorted(PRESETS))
def test_every_preset_previews(family_id):
    kind = PRESETS[family_id]["kind"]
    views = studio.family_preview(kind, spec(family_id))
    assert views and all(v["shapes"] for v in views)
    for view in views:
        x0, y0, x1, y1 = view["bounds"]
        assert x1 > x0 and y1 > y0


def test_window_elevation_follows_the_pane_layout():
    window = spec("dk-dannebrog-lower-sprosser")
    shapes = studio.window_elevation(window)
    assert by_role(shapes, "frame")[0]["rect"] == [0, 0, 1188, 1688]
    glass = by_role(shapes, "glass")
    assert len(glass) == 4 and len(by_role(shapes, "sash")) == 4
    # Bars on the two lower panes only, from pane_overrides.
    bars = by_role(shapes, "bar")
    assert len(bars) == 2 and all(b["rect"][1] < 1688 / 2 for b in bars)
    sash = window["sash_mm"]
    lower = sorted(g["rect"] for g in glass)[0]
    assert lower[:2] == [55 + sash, 55 + sash]
    asymmetric = by_role(studio.window_elevation(spec("dk-three-fag-asymmetric")), "glass")
    widths = sorted({round(g["rect"][2], 6) for g in asymmetric})
    assert widths[1] == pytest.approx(2 * (widths[0] + 50) - 50)  # ratios on clear bays

    with pytest.raises(ValueError, match="row_ratios"):
        studio.family_preview("window", {**window, "row_ratios": [1, 2, 3]})
    sill = studio.window_elevation({**window, "external_sill": {"thickness_mm": 35}})
    assert by_role(sill, "sill")[0]["rect"] == [-25, -35, 1238, 35]


def test_door_elevation_leaves_swing_marks_and_transom():
    door = spec("dk-unequal-glazed-door")
    shapes = studio.door_elevation(door)
    leaves = by_role(shapes, "leaf")
    swings = by_role(shapes, "swing")
    assert len(swings) == 2 and not any(s["dash"] for s in swings)  # swing "out"
    # Hinges at the outer edges: the left leaf's apex on its left, the right leaf's on its right.
    left, right = sorted(swings, key=lambda s: s["points"][1][0])
    assert left["points"][1][0] == pytest.approx(55)
    assert right["points"][1][0] == pytest.approx(1600 - 55)
    transom = [s for s in leaves if s["rect"][1] > 0]
    assert len(transom) == 2 and transom[0]["rect"][3] == 380
    assert len(by_role(shapes, "glass")) == 4
    panel = studio.door_elevation(spec("panel-door", swing="in"))
    assert len(by_role(panel, "panel")) == 3 and by_role(panel, "swing")[0]["dash"]
    sidelight = studio.door_elevation(
        spec(
            "idealcombi-frame-ic-balcony-door",
            leaves=1,
            width_mm=1600,
            sidelight_width_mm=400,
            sidelight_side="left",
        )
    )
    assert by_role(sidelight, "sidelight")[0]["rect"][:3] == [55, 0, 400]
    arched = studio.door_elevation(
        spec(
            "idealcombi-frame-ic-balcony-door",
            leaves=1,
            width_mm=1000,
            transom_height_mm=500,
            arch_rise_mm=300,
        )
    )
    frame = by_role(arched, "frame")[0]
    assert frame["type"] == "poly"
    assert max(p[1] for p in frame["points"]) == pytest.approx(2190)
    # A round-headed window: the frame follows the arch; the top lights' glass is cut to it,
    # the panes below it stay rectangles.
    window = studio.window_elevation(
        {"kind": "window", "width_mm": 1300, "height_mm": 2200, "frame_mm": 60,
         "mullion_mm": 40, "columns": 3, "rows": 2, "row_ratios": [3, 1], "sash_mm": 0,
         "glass_mm": 24, "depth_mm": 70, "arch_rise_mm": 500}
    )  # fmt: skip
    assert by_role(window, "frame")[0]["type"] == "poly"
    glass = by_role(window, "glass")
    assert [g["type"] for g in glass] == ["rect", "poly"] * 3
    for g in glass[1::2]:
        assert max(p[1] for p in g["points"]) <= 2200 - 60 + 1e-6


BALCONIES = [
    {},
    {"left_splay_mm": 400, "right_splay_mm": -300, "right_splay_depth_mm": 900},
    {"left_splay_mm": -500, "left_splay_start_mm": 400, "left_splay_depth_mm": 1100},
    {"right_railing": False, "right_railing_reach_mm": 120, "right_splay_mm": 300},
    {"left_railing": False, "left_railing_reach_mm": 80},
    {
        "railing_openings": [
            {"edge": "front", "offset_mm": 900, "width_mm": 800},
            {"edge": "left", "offset_mm": 300, "width_mm": 600},
        ]
    },
    {"handrail_width_mm": 70, "handrail_gap_mm": 100, "baluster_profile": "square"},
]


@pytest.mark.parametrize("overrides", BALCONIES)
def test_balcony_plan_matches_the_render_and_build_outline(overrides):
    balcony = spec("danish-steel-balcony-frederiksberg", **overrides)
    Balcony.model_validate({**balcony, "id": "b", "storey": "g"})  # a real, buildable balcony
    shapes = studio.balcony_plan(balcony)
    points, labels = balcony_outline(balcony)
    assert by_role(shapes, "deck")[0]["points"] == [list(p) for p in points]
    rails = [s["points"] for s in by_role(shapes, "railing")]
    assert rails == [[list(a), list(b)] for a, b in railing_segments(balcony)]
    walls = by_role(shapes, "wall")
    closed = [e for e in ("left", "right") if not balcony.get(e + "_railing", True)]
    assert len(walls) == sum(labels.count(e) for e in closed)
    front = studio.balcony_front(balcony)
    assert by_role(front, "frame")[0]["rect"][3] == 160


def test_balcony_front_spacing_follows_the_build():
    balcony = spec("danish-steel-balcony-frederiksberg")
    posts, balusters, width = studio.railing_bays(balcony, (20, 0), (2980, 0))
    # 2960 mm in three bays: four posts, nine 12 mm balusters per bay, gaps under 89 mm.
    assert len(posts) == 4 and len(balusters) == 27 and width == 12
    bay = balusters[:9]
    gaps = [b - a - width for a, b in zip(bay, bay[1:], strict=False)]
    assert max(gaps) <= 89 and gaps == pytest.approx([gaps[0]] * 8)
    post_face = balcony["post_mm"] / 2
    assert bay[0] - width / 2 - post_face == pytest.approx(gaps[0])  # post face to 1st baluster
    front = studio.balcony_front(balcony)
    assert len(by_role(front, "baluster")) == 27
    opened = studio.balcony_front(
        {**balcony, "railing_openings": [{"edge": "front", "offset_mm": 900, "width_mm": 800}]}
    )
    rails = sorted(r["rect"] for r in by_role(opened, "railing") if r["rect"][3] == 10)
    assert {round(r[2]) for r in rails} == {900, 1260}
    continuous = studio.balcony_front(spec("danish-steel-balcony-norrebro"))
    assert not [r for r in by_role(continuous, "railing") if r["rect"][2] == 40]  # no posts
    handrail = studio.balcony_front({**balcony, "handrail_width_mm": 70, "handrail_gap_mm": 100})
    top = by_role(handrail, "handrail")[0]["rect"]
    assert top[1] == 1100 - 45 and top[3] == 45


def test_wall_section_layers_sum_to_the_thickness():
    shapes = studio.wall_section(spec("brick-cavity-wall"))
    layers = by_role(shapes, "layer")
    assert [s["rect"][3] for s in layers] == [108, 200, 100]
    assert sum(s["rect"][3] for s in layers) == 408
    assert by_role(shapes, "dim")[0]["text"] == "Facing brick 108"
    unknown = by_role(studio.wall_section(spec("masonry-480")), "layer")
    assert len(unknown) == 1 and unknown[0]["rect"][3] == 480


def test_sweep_roof_and_slab_previews():
    cornice = spec("masonry-cornice")
    shapes = studio.sweep_section(cornice)
    assert by_role(shapes, "profile")[0]["points"] == cornice["profile"]
    crosshair = by_role(shapes, "path")
    assert len(crosshair) == 2 and all(0 in (p[0], p[1]) for s in crosshair for p in s["points"])
    roof = {"width_mm": 8000, "length_mm": 10000, "pitch_deg": 45, "overhang_mm": 400}
    ridge = max(p[1] for p in studio.roof_section(roof)[0]["points"])
    assert ridge == pytest.approx(4400 + 200 * math.sqrt(2))
    flat = studio.roof_section({**roof, "roof_type": "flat", "pitch_deg": 0})
    assert flat[0]["rect"] == [-400, 0, 8800, 200]
    slab = studio.slab_plan({"outline": [[0, 0], [10, 0], [10, 10]], "openings": []})
    assert slab[0]["points"] == [[0, 0], [10, 0], [10, 10]]
    with pytest.raises(ValueError, match="No preview"):
        studio.family_preview("stair", {})
    with pytest.raises(ValueError, match="valid parameters"):
        studio.family_preview("roof", {})
