"""Regression tests for geometry, data model, placement, lint, and schedule audit findings."""

import json
import math

import pytest
from pydantic import ValidationError

from tetragon import (
    changes,
    curtain_system,
    facade_spec,
    floor_falls,
    geodesy,
    interiors,
    lint,
    model_joins,
    placing,
    properties,
    rainwater,
    schedules,
    wall_arcs,
)
from tetragon.models import (
    CurtainGrid,
    CurtainSystem,
    DrawingAnnotation,
    Form,
    Paint,
    Project,
    SystemPanel,
    Wall,
    WallCut,
)
from tetragon.storage import Workspace


def _base_project(**extra):
    return {
        "id": "p1",
        "name": "Audit",
        "storeys": [{"id": "s1", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [],
        **extra,
    }


def test_floor_falls_edge_split_keeps_ccw_and_inserts_second_drain():
    outline = [(0.0, 0.0), (4000.0, 0.0), (4000.0, 4000.0), (0.0, 4000.0)]
    drains = [(2000.0, 2000.0), (3000.0, 3000.0)]
    pts, tris = floor_falls._triangulation(outline, drains)
    # Every triangle must be CCW (_area2 > 0)
    for a, b, c in tris:
        assert floor_falls._area2(pts[a], pts[b], pts[c]) > 0
    # Second drain (index 5) must be referenced by at least one triangle
    used = {i for t in tris for i in t}
    assert 4 in used and 5 in used


def test_dimension_annotation_closed_points_raises_validation_error_not_zerodiv():
    with pytest.raises(ValidationError):
        DrawingAnnotation(
            id="d1",
            kind="dimension",
            space="model",
            points=[(0, 0, 0), (1000, 0, 0), (0, 0, 0)],
        )


def test_curtain_system_twisted_blend_and_narrow_face_raise_value_error():
    twisted = Form(
        id="f1",
        storey="s1",
        shape="blend",
        outline=[(0, 0), (1000, 0), (1000, 1000), (0, 1000)],
        top_outline=[(1000, 1000), (0, 1000), (0, 0), (1000, 0)],
        height_mm=1000,
    ).model_dump(mode="json")
    with pytest.raises(ValueError):
        curtain_system.face(twisted, "side:0", 0.0)

    narrow_form = Form(
        id="f2",
        storey="s1",
        shape="extrusion",
        outline=[(0, 0), (50, 0), (50, 1000), (0, 1000)],
        height_mm=2000,
    ).model_dump(mode="json")
    cs = CurtainSystem(
        id="cs1",
        storey="s1",
        host="f2",
        faces=["side:0"],
        grid=CurtainGrid(mullion_width_mm=60),
        panels=[SystemPanel(face="side:0", bay=0, panel="solid")],
    ).model_dump(mode="json")
    with pytest.raises(ValueError):
        curtain_system.panel_cells(cs, narrow_form)


def test_openings_kept_handles_wall_with_paint_element():
    before = {
        "id": "w1",
        "kind": "wall",
        "storey": "s1",
        "start": [0.0, 0.0],
        "end": [4000.0, 0.0],
        "height_mm": 3000.0,
        "thickness_mm": 200.0,
    }
    after = {**before, "start": [500.0, 0.0], "end": [4000.0, 0.0]}
    paint = {
        "id": "pt1",
        "kind": "paint",
        "storey": "s1",
        "host": "w1",
        "face": "exterior",
        "material": "Plaster",
        "region_mm": [1000.0, 0.0, 2000.0, 2000.0],
    }
    changed = placing.openings_kept([before, paint], before, after)
    assert len(changed) == 1
    assert changed[0]["id"] == "pt1"
    assert changed[0]["region_mm"] == [500.0, 0.0, 1500.0, 2000.0]


def test_short_curtain_wall_maximum_spacing_rejected():
    with pytest.raises(ValidationError):
        Wall(
            id="w1",
            storey="s1",
            start=(0, 0),
            end=(100, 0),
            height_mm=100,
            thickness_mm=150,
            curtain=CurtainGrid(),
        )


def test_wall_top_storey_revalidates_wall_geometry_and_paint_against_derived_height():
    with pytest.raises(ValidationError):
        Project.model_validate(
            {
                "id": "p1",
                "name": "TopConstraint",
                "storeys": [
                    {"id": "s1", "name": "L0", "elevation_mm": 0, "height_mm": 2000},
                    {"id": "s2", "name": "L1", "elevation_mm": 2000, "height_mm": 3000},
                ],
                "elements": [
                    Wall(
                        id="w1",
                        storey="s1",
                        top_storey="s2",
                        height_mm=3000,
                        start=(0, 0),
                        end=(5000, 0),
                        cuts=[WallCut(offset_mm=1000, width_mm=1000, sill_mm=0, height_mm=2500)],
                    ).model_dump(mode="json"),
                    Paint(
                        id="pt1",
                        storey="s1",
                        host="w1",
                        face="exterior",
                        material="Plaster",
                        region_mm=(0, 0, 1000, 2500),
                    ).model_dump(mode="json"),
                ],
            }
        )


def test_wall_arcs_tiny_sagitta_no_cancellation():
    wall = {"start": [0.0, 0.0], "end": [100.0, 0.0], "arc_mm": 1e-15}
    arc_len = wall_arcs.length(wall)
    assert math.isclose(arc_len, 100.0, rel_tol=1e-6)


def test_barrel_roof_line_guards_zero_rise_and_high_rise():
    with pytest.raises(ValueError):
        placing.roof_line("barrel", 4000, 0)
    pts = placing.roof_line("barrel", 4000, 2000)
    assert math.isclose(pts[0][1], 0.0, abs_tol=1e-6)
    assert math.isclose(pts[-1][1], 0.0, abs_tol=1e-6)
    with pytest.raises(ValueError):
        placing.roof_line("barrel", 4000, 2500)


def test_geodesy_guards_domain_and_overflow():
    with pytest.raises(ValueError):
        geodesy.to_utm32(0.0, 99.0)
    with pytest.raises(ValueError):
        geodesy.from_utm32(1e9, 6e6)


def test_properties_switched_drops_stale_exclude_if_fields_and_deletion_clears_stacked_from():
    stacked = {
        "id": "w_stacked",
        "kind": "wall",
        "storey": "s1",
        "start": [0, 0],
        "end": [4000, 0],
        "height_mm": 3000,
        "thickness_mm": 300,
        "stack": [
            {"name": "Plinth", "height_mm": 800, "thickness_mm": 340, "material": "Brick"},
            {"name": "Upper", "thickness_mm": 300, "material": "Plaster"},
        ],
    }
    basic = {
        "id": "w_basic",
        "kind": "wall",
        "storey": "s1",
        "start": [0, 4000],
        "end": [4000, 4000],
        "height_mm": 3000,
        "thickness_mm": 300,
        "layers": [
            {"thickness_mm": 120, "material": "Brick"},
            {"thickness_mm": 180, "material": "Concrete"},
        ],
    }
    switched = properties.switched([stacked, basic], ["w_stacked"], "w_basic")
    assert "stack" not in switched[0]
    Wall.model_validate(switched[0])

    stair_base = {"id": "st1", "kind": "stair", "storey": "s1", "runs": [], "landings": []}
    stair_copy = {
        "id": "st2",
        "kind": "stair",
        "storey": "s2",
        "runs": [],
        "landings": [],
        "stacked_from": "st1",
    }
    removed, changed = properties.deletion([stair_base, stair_copy], ["st1"])
    assert removed == ["st1"]
    assert any(c["id"] == "st2" and "stacked_from" not in c for c in changed)


def test_model_joins_switched_prevents_cycles_and_tracks_cap_by():
    elems = [
        {"id": "a", "kind": "wall", "trim_by": ["b", "c"]},
        {"id": "c", "kind": "wall", "trim_by": ["b"]},
        {"id": "b", "kind": "wall", "trim_by": []},
    ]
    with pytest.raises(ValueError, match="loop"):
        model_joins.switched(elems, "a", "b")

    capped = [
        {"id": "w1", "kind": "wall", "cap_by": ["r1"], "trim_by": []},
        {"id": "r1", "kind": "roof", "trim_by": []},
    ]
    with pytest.raises(ValueError, match="loop"):
        model_joins.joined(capped, "w1", "r1")


def test_wall_joins_problems_ignores_non_coexisting_phased_walls():
    proj = Project.model_validate(
        _base_project(
            elements=[
                Wall(
                    id="w1",
                    storey="s1",
                    start=(0, 0),
                    end=(4000, 0),
                    height_mm=3000,
                    phase_created="existing",
                    phase_demolished="new",
                ).model_dump(mode="json"),
                Wall(
                    id="w2",
                    storey="s1",
                    start=(0, 0),
                    end=(0, 4000),
                    height_mm=3000,
                    phase_created="existing",
                ).model_dump(mode="json"),
                Wall(
                    id="w3",
                    storey="s1",
                    start=(0, 0),
                    end=(4000, 0),
                    height_mm=3000,
                    phase_created="new",
                    start_join="miter",
                ).model_dump(mode="json"),
            ]
        )
    )
    assert len(proj.elements) == 3


def test_lint_curved_wall_openings_and_does_not_suppress_model_errors(tmp_path):
    ws = Workspace(tmp_path)
    curved = Wall(
        id="w1", storey="s1", start=(0, 0), end=(2000, 0), height_mm=3000, arc_mm=800
    ).model_dump(mode="json")
    data = _base_project(
        elements=[
            curved,
            {
                "id": "win1",
                "kind": "window",
                "storey": "s1",
                "host": "w1",
                "offset_mm": 1500,
                "width_mm": 800,
                "height_mm": 1200,
                "sill_mm": 900,
            },
        ]
    )
    findings = lint.check_openings(data)
    assert not any(f["code"] == "opening_out_of_bounds" for f in findings)

    # Invalid project (bad storey ref) that also triggers an opening warning must STILL fail lint
    bad_dir = ws.root / "badproj"
    bad_dir.mkdir(parents=True)
    bad = _base_project(
        elements=[
            {
                "id": "w1",
                "kind": "wall",
                "storey": "s1",
                "start": [0, 0],
                "end": [5000, 0],
                "height_mm": 3000,
                "thickness_mm": 300,
            },
            {
                "id": "d1",
                "kind": "door",
                "storey": "s1",
                "host": "w1",
                "offset_mm": 1000,
                "width_mm": 900,
                "height_mm": 2100,
                "sill_mm": 0,
            },
            {
                "id": "b1",
                "kind": "balcony",
                "storey": "s1",
                "origin": [1450, 0],
                "rotation_deg": 0,
                "width_mm": 2000,
                "projection_mm": 1200,
                "base_mm": -300,
                "slab_thickness_mm": 150,
            },
            {
                "id": "broken_col",
                "kind": "column",
                "storey": "missing_storey",
                "position": [1000, 1000],
                "height_mm": 3000,
            },
        ]
    )
    (bad_dir / "project.json").write_text(json.dumps(bad))
    res = lint.lint_project(ws, "badproj")
    assert res["ok"] is False
    assert any(f["code"] == "validation_error" for f in res["errors"])


def test_schedules_curved_wall_cuts_winders_and_design_cursor():
    curved = Wall(
        id="w1",
        storey="s1",
        start=(0, 0),
        end=(2000, 0),
        height_mm=3000,
        arc_mm=1000,
        cuts=[WallCut(offset_mm=500, width_mm=1000, sill_mm=0, height_mm=2000)],
    ).model_dump(mode="json")
    proj = _base_project(
        elements=[
            curved,
            {
                "id": "st1",
                "kind": "stair",
                "storey": "s1",
                "runs": [{"start": [0, 0], "end": [1200, 0], "width_mm": 1000, "risers": 4}],
                "landings": [
                    {
                        "outline": [[1200, 0], [2200, 0], [2200, 1000], [1200, 1000]],
                        "winders": 3,
                    }
                ],
                "riser_mm": 180,
            },
        ],
        option_sets=[
            {
                "id": "optset",
                "name": "Options",
                "primary": "opt_a",
                "options": [
                    {"id": "opt_a", "name": "A"},
                    {"id": "opt_b", "name": "B"},
                ],
            }
        ],
    )
    levels = {"s1": {"id": "s1", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}}
    arc_len = wall_arcs.length(curved)
    assert math.isclose(schedules._value(proj, curved, "length", levels), arc_len, rel_tol=1e-6)
    expected_area = (arc_len * 3000 - 1000 * 2000) / 1e6
    assert math.isclose(schedules._value(proj, curved, "area", levels), expected_area, rel_tol=1e-6)
    assert schedules._value(proj, proj["elements"][1], "risers", levels) == 7

    # Build a 2-wall project to guarantee next_cursor
    proj["elements"].append(
        Wall(id="w2", storey="s1", start=(0, 3000), end=(2000, 3000), height_mm=3000).model_dump(
            mode="json"
        )
    )
    first = schedules.page(proj, "wall", design={"optset": "opt_a"}, limit=1)
    assert first["next_cursor"] is not None
    with pytest.raises(ValueError, match="cursor"):
        schedules.page(proj, "wall", design={"optset": "opt_b"}, cursor=first["next_cursor"])


def test_interiors_concave_l_shaped_room_inward_normal():
    proj = _base_project(
        elements=[
            {
                "id": "w1",
                "kind": "wall",
                "storey": "s1",
                "start": [6000, 1500],
                "end": [1500, 1500],
                "height_mm": 3000,
                "thickness_mm": 200,
            },
            {
                "id": "win1",
                "kind": "window",
                "storey": "s1",
                "host": "w1",
                "offset_mm": 1500,
                "width_mm": 1200,
                "height_mm": 1400,
                "sill_mm": 900,
            },
        ],
        rooms=[
            {
                "id": "r1",
                "name": "L-Room",
                "storey": "s1",
                "outline": [
                    [0, 0],
                    [6000, 0],
                    [6000, 1500],
                    [1500, 1500],
                    [1500, 6000],
                    [0, 6000],
                ],
            }
        ],
    )
    shot = interiors.interior_shot(proj, "r1")
    # Window is at y=1500 facing down into the room (0 <= y <= 1500); camera MUST have y < 1.5 m!
    assert shot["camera_location_m"][1] < 1.5


def test_facade_spec_rejects_nan_curtain_wall_and_empty_bays():
    with pytest.raises(ValidationError):
        facade_spec.FacadeSpec.model_validate(
            {
                "walls": ["w1"],
                "bays": [],
                "storeys": {"s1": [{"kind": "window"}]},
            }
        )
    with pytest.raises(ValidationError):
        facade_spec.FacadeSpec.model_validate(
            {
                "walls": ["w1"],
                "bays": 2,
                "margin_mm": float("nan"),
                "storeys": {"s1": [{"kind": "window"}]},
            }
        )


def test_placing_deepcopy_dimension_refs_and_changes():
    a = placing.built_in_record("wall", "builtin:Exterior - 408 mm Brick Cavity")
    b = placing.built_in_record("wall", "builtin:Exterior - 408 mm Brick Cavity")
    assert a is not None and b is not None
    assert a.get("layers")
    a["layers"][0]["thickness_mm"] = 999
    assert b["layers"][0]["thickness_mm"] != 999

    drawing = {
        "id": "d1",
        "title": "Plan",
        "annotations": [
            {
                "id": "dim1",
                "kind": "dimension",
                "space": "model",
                "points": [[0, 0, 0], [4000, 0, 0]],
                "references": [
                    {"element": "w1", "part": "start"},
                    {"element": "w1", "part": "end"},
                ],
            }
        ],
    }
    updated = placing.dimension_added(drawing, "dim1", [2000, 0, 0])
    ann = updated["annotations"][0]
    assert len(ann["references"]) == len(ann["points"]) == 3

    old = {**_base_project(), "client": "A", "number": "01"}
    new = {**_base_project(), "client": "B", "number": "02"}
    diff = changes.project_diff(old, new)
    assert "client" in diff["fields_changed"] and "number" in diff["fields_changed"]


def test_rainwater_fittings_no_duplicate_brackets_or_clips():
    gutter = {
        "id": "g1",
        "kind": "gutter",
        "storey": "s1",
        "path": [[0, 0, 3000], [350, 0, 3000]],
        "profile": [[-60, 0], [60, 0], [50, -80], [-50, -80]],
        "evidence": {"status": "estimated", "source_ids": [], "note": ""},
    }
    pipe = {
        "id": "p1",
        "kind": "sweep",
        "storey": "s1",
        "path": [[175, 0, 2900], [175, 0, 1900]],
        "profile": [
            [
                round(45 * math.cos(2 * math.pi * k / 16), 2),
                round(45 * math.sin(2 * math.pi * k / 16), 2),
            ]
            for k in range(16)
        ],
    }
    fittings = rainwater.rainwater_fittings(gutter, [pipe])
    brackets = [f for f in fittings if f["id"].startswith("gbr_")]
    clips = [f for f in fittings if f["id"].startswith("dclp_")]
    # Short gutter (350 mm) must have at most 1 bracket (not 2 identical overlapping ones)
    assert len(brackets) <= 1
    # Short vertical pipe (1000 mm) must not emit 2 identical overlapping clips
    assert len(clips) <= 1
