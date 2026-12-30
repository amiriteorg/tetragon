import pytest

from tetragon.config import Settings
from tetragon.documentation import building_schedule
from tetragon.models import DrawingAnnotation, Project
from tetragon.service import Tetragon
from tetragon.sheet_annotations import hatch_segments


def test_approximate_dimensions_are_optional_and_round_trip():
    old = dict(id="width", kind="dimension", points=[[0, 0, 0], [2800, 0, 0]])
    assert DrawingAnnotation(**old).approximate is False
    current = DrawingAnnotation(**old, approximate=True)
    assert DrawingAnnotation.model_validate_json(current.model_dump_json()) == current
    with pytest.raises(ValueError, match="Approximate"):
        DrawingAnnotation(id="note", kind="note", text="Note", points=[[0, 0, 0]], approximate=True)


def test_roof_plan_is_optional_and_distinct_from_a_floor_cut():
    from tetragon.models import Drawing

    old = dict(id="plan", title="Plan", kind="plan", axis="z", detail="architectural")
    assert Drawing(**old).plan_mode == "cut"
    roof = Drawing(**old, plan_mode="roof")
    assert Drawing.model_validate_json(roof.model_dump_json()) == roof
    with pytest.raises(ValueError, match="Roof projection"):
        Drawing(**{**old, "kind": "site"}, plan_mode="roof")
    with pytest.raises(ValueError, match="Roof projection"):
        Drawing(**{**old, "detail": "outline"}, plan_mode="roof")


def test_sill_schedule_is_relative_to_finished_floor_and_host(project_data, tmp_path):
    project_data["storeys"][0].update(elevation_mm=3000, finished_floor_offset_mm=25)
    project_data["elements"][0]["base_mm"] = 100
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project_data))
    updated = service.set_sills(
        "test", 0, ["window"], 800, {"status": "estimated", "note": "Height to verify"}
    )
    assert updated.elements[1].sill_mm == 725
    row = building_schedule(updated)["openings"][0]
    assert row["sill_above_finished_floor_mm"] == 800
    assert row["sill_elevation_mm"] == 3825
    assert row["head_elevation_mm"] == 5325
    assert row["sill_evidence"]["status"] == "estimated"
    with pytest.raises(ValueError, match="above wall"):
        service.set_sills("test", 1, ["window"], 2400, {"status": "design"})
    assert service.workspace.load("test").revision == 1


def test_opening_schedules_list_the_stik_and_its_sill(project_data):
    import json

    from tetragon.documentation import opening_schedule

    plain = project_data["elements"][1]
    plain.update(offset_mm=200, width_mm=1000, external_sill=dict(material="Sandstone"))

    def rows(data):
        project = Project.model_validate(data)
        return [schedule(project)["openings"] for schedule in (building_schedule, opening_schedule)]

    before = rows(project_data)
    project_data["elements"] += [
        {
            **plain,
            "id": "segmental",
            "offset_mm": 2000,
            "width_mm": 1200,
            "head_arch": dict(rise_mm=120, extension_mm=110),
            "external_sill": dict(material="Brick on edge sill (rulleskifte)"),
        },
        {
            **plain,
            "id": "flat",
            "offset_mm": 4200,
            "width_mm": 1200,
            "head_arch": dict(extension_mm=60),
            "external_sill": None,
        },
    ]
    for (row, segmental, flat), (old,) in zip(rows(project_data), before, strict=True):
        # An opening without a stik keeps its row byte for byte, its sill's material too.
        assert json.dumps(row) == json.dumps(old) and "head_arch" not in row
        assert segmental["head_arch"]["rise_mm"] == 120 and flat["head_arch"]["rise_mm"] == 0
        assert segmental["head_arch_note"] == (
            "Stik: segmental, rise 120 mm; sill: Brick on edge sill (rulleskifte)"
        )
        assert flat["head_arch_note"] == "Stik: flat"


def test_annotations_and_views_save_atomically(project, tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project)
    result = service.create_sheets("test", 0, 50, "A3")
    assert len(result.drawings) == 8
    assert result.drawings[0].sheet_number == "A-001"
    annotation = {
        "id": "boundary",
        "kind": "party_line",
        "points": [[0, 0, 0], [1000, 0, 0]],
        "boundary_type": "parcel",
    }
    result = service.annotate("test", 1, "site_plan", [annotation])
    assert result.drawings[0].annotations[0].evidence.status == "design"
    with pytest.raises(ValueError, match="already exist"):
        service.create_sheets("test", 2)
    bad = {**annotation, "evidence": {"status": "documented", "source_ids": ["missing"]}}
    with pytest.raises(ValueError, match="evidence source"):
        service.annotate("test", 2, "site_plan", [bad])
    assert service.workspace.load("test").revision == 2
    result = service.annotate("test", 2, "site_plan", [], ["boundary"])
    assert not result.drawings[0].annotations


def test_the_cli_annotates_a_view_as_mcp_does(project, tmp_path):
    import json
    import subprocess
    import sys

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project)
    service.create_sheets("test", 0, 50, "A3")
    plan = next(d for d in service.workspace.load("test").drawings if d.kind == "plan")

    def run(*args, check=True):
        return subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), *args],
            capture_output=True, text=True, check=check,
        )  # fmt: skip

    batch = tmp_path / "annotations.json"
    note = {"id": "note_1", "kind": "note", "text": "Bath", "points": [[1000, 1000, 0]]}
    dimension = {"id": "dim_1", "kind": "dimension", "points": [[0, 0, 0], [3000, 0, 0]]}
    batch.write_text(json.dumps([note, dimension]))
    project = json.loads(run("annotate", "test", plan.id, str(batch), "--revision", "1").stdout)
    drawing = next(d for d in project["drawings"] if d["id"] == plan.id)
    assert project["revision"] == 2
    assert [a["id"] for a in drawing["annotations"]] == ["note_1", "dim_1"]
    # Removing only, without a file; the revision is checked as MCP checks it.
    stale = run("annotate", "test", plan.id, "--remove", "note_1", "--revision", "1", check=False)
    assert stale.returncode != 0 and "revision" in stale.stderr.lower()
    project = json.loads(
        run("annotate", "test", plan.id, "--remove", "note_1", "--revision", "2").stdout
    )
    drawing = next(d for d in project["drawings"] if d["id"] == plan.id)
    assert [a["id"] for a in drawing["annotations"]] == ["dim_1"]
    batch.write_text(json.dumps({"id": "x"}))
    wrong = run("annotate", "test", plan.id, str(batch), "--revision", "3", check=False)
    assert wrong.returncode != 0 and "JSON list" in wrong.stderr


def test_dimensions_cannot_claim_paper_distance_as_model_distance():
    with pytest.raises(ValueError, match="model points"):
        DrawingAnnotation(
            id="dim", kind="dimension", space="paper", points=[(10, 10, 0), (20, 10, 0)]
        )
    with pytest.raises(ValueError, match="distinct"):
        DrawingAnnotation(id="line", kind="party_line", points=[(0, 0, 0), (0, 0, 0)])


def test_parameter_evidence_does_not_inherit_blanket_verified_status(project_data):
    project = Project.model_validate(project_data)
    result = building_schedule(project)
    assert result["openings"][0]["sill_evidence"]["status"] == "unverified"
    project_data["elements"][1]["parameter_evidence"] = {"typo_mm": {"status": "design"}}
    with pytest.raises(ValueError, match="evidence parameter"):
        Project.model_validate(project_data)


def test_slab_layers_and_old_contract(project_data):
    old = Project.model_validate(project_data)
    assert old.elements[1].external_sill is None
    slab = {
        "id": "floor",
        "storey": "ground",
        "kind": "slab",
        "outline": [[0, 0], [1000, 0], [1000, 1000], [0, 1000]],
        "thickness_mm": 200,
        "layers": [
            {"material": "Structure", "thickness_mm": 170},
            {"material": "Finish", "thickness_mm": 30},
        ],
    }
    project_data["elements"].append(slab)
    current = Project.model_validate(project_data)
    assert Project.model_validate_json(current.model_dump_json()) == current
    slab["thickness_mm"] = 250
    with pytest.raises(ValueError, match="Slab layers"):
        Project.model_validate(project_data)


def test_hatching_respects_inner_void():
    outer = [(0, 0), (10, 0), (10, 10), (0, 10)]
    inner = [(3, 3), (7, 3), (7, 7), (3, 7)]
    segments = hatch_segments([outer, inner], 1)
    assert segments
    for a, b in segments:
        for t in (0.1, 0.5, 0.9):
            x, y = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
            assert not (3 + 1e-6 < x < 7 - 1e-6 and 3 + 1e-6 < y < 7 - 1e-6)


def test_parcels_only_on_site_and_party_lines_require_identified_walls(project_data):
    annotation = {
        "id": "line",
        "kind": "party_line",
        "boundary_type": "parcel",
        "points": [[0, 0, 0], [6000, 0, 0]],
    }
    drawing = {
        "id": "sheet",
        "title": "Plan",
        "kind": "plan",
        "axis": "z",
        "detail": "architectural",
        "annotations": [annotation],
    }
    project_data["drawings"] = [drawing]
    with pytest.raises(ValueError, match="only on site"):
        Project.model_validate(project_data)
    drawing["kind"] = "site"
    assert Project.model_validate(project_data)
    drawing["kind"] = "plan"
    annotation.update(boundary_type="party_wall", host_wall_id="wall")
    with pytest.raises(ValueError, match="explicitly identified"):
        Project.model_validate(project_data)
    project_data["elements"][0]["party_wall"] = True
    assert Project.model_validate(project_data)
    annotation["points"] = [[3000, -1000, 0], [3000, 4000, 0]]
    with pytest.raises(ValueError, match="off its host"):
        Project.model_validate(project_data)


def test_study_stair_enclosures_have_hosted_party_lines_on_both_plans():
    from pathlib import Path

    p = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    for storey in p.storeys:
        walls = {
            e.id: e
            for e in p.elements
            if e.kind == "wall" and e.storey == storey.id and e.id.startswith(storey.id + "_stair_")
        }
        assert len(walls) == 6
        assert all(w.party_wall and w.role == "interior" for w in walls.values())
        plan = next(d for d in p.drawings if d.id == "plan_" + storey.id)
        lines = {a.host_wall_id: a for a in plan.annotations if a.kind == "party_line"}
        for id, wall in walls.items():
            assert lines[id].boundary_type == "party_wall"
            assert lines[id].points[0][:2] == wall.start
            assert lines[id].points[1][:2] == wall.end
        assert not any(a.boundary_type == "parcel" for a in plan.annotations)


def test_presentation_is_optional_and_validated(project_data):
    from tetragon.models import Drawing

    old = Drawing(id="old", title="Old sheet", kind="plan", axis="z")
    assert old.presentation is None
    new = Drawing(
        id="view",
        title="Model",
        kind="axonometric",
        axis="z",
        detail="architectural",
        paper="A4",
        presentation={"wall_color": "#d8c68e"},
    )
    assert Drawing.model_validate_json(new.model_dump_json()) == new
    with pytest.raises(ValueError):
        Drawing(**{**new.model_dump(), "presentation": {"wall_color": "url(https://example.com)"}})
    with pytest.raises(ValueError, match="architectural"):
        Drawing(**{**new.model_dump(), "detail": "outline"})


def test_surface_pattern_clipping_preserves_window_void():
    from tetragon.presentation import clip_segment

    rings = [[(0, 0), (10, 0), (10, 10), (0, 10)], [(3, 3), (7, 3), (7, 7), (3, 7)]]
    assert clip_segment(rings, (-2, 5), (12, 5)) == [((0, 5), (3, 5)), ((7, 5), (10, 5))]
    assert not clip_segment(rings, (4, 4), (6, 6))


def test_a_faces_drawn_width_is_its_strips_width():
    from tetragon.presentation import drawn_width

    # A 1 x 40 bar, leaning; a square frame 1 wide; a pipe 2 across in four facets.
    leaning = [(0, 0), (0.8, 0.6), (-23.2, 32.6), (-24, 32)]
    assert drawn_width(leaning, [(0, 1, 2), (0, 2, 3)]) == pytest.approx(1, rel=0.05)
    outer, inner = ([(a, a), (b, a), (b, b), (a, b)] for a, b in ((0, 20), (1, 19)))
    ring = [t for i in range(4) for j in [(i + 1) % 4] for t in ((i, j, 4 + j), (i, 4 + j, 4 + i))]
    assert drawn_width([*outer, *inner], ring) == pytest.approx(1)
    pipe = [(x, y) for x in (0, 0.5, 1, 1.5, 2) for y in (0, 60)]
    strips = [t for i in range(0, 8, 2) for t in ((i, i + 1, i + 3), (i, i + 3, i + 2))]
    assert drawn_width(pipe, strips) == pytest.approx(2, rel=0.05)


def test_timber_shows_boards_and_render_nothing():
    from tetragon.presentation import BOARD_MM, solid_material, surface_pattern

    # Upright joints a board apart, cut out round the window.
    wall = [(0, 0), (1000, 0), (1000, 2500), (0, 2500)]
    window = [(400, 900), (600, 900), (600, 2100), (400, 2100)]
    joints = surface_pattern([wall, window], "boards")
    assert {a[0] for a, _ in joints} == {k * BOARD_MM for k in range(7)}
    through = [(a[1], b[1]) for a, b in joints if a[0] == 3 * BOARD_MM]
    assert through == [(0, 900), (2100, 2500)]

    style = dict(wall_color="#b96a4b", roof_color="#7a3b2e", surface_patterns=True)
    style |= dict(joinery_color="#51473b", glass_color="#c6d3d1")
    for material, pattern in [
        ("Vertical timber cladding", "boards"),
        ("Træbeklædning", "boards"),
        ("Light render", None),
        ("Plastered brick", None),
        ("Yellow brick", "masonry"),
    ]:
        spec = {"kind": "wall", "material": material}
        assert solid_material(spec, 0, 1, style)[1] == pattern, material


@pytest.mark.parametrize("scale", [20, 50, 75, 100, 200, 500])
def test_scale_bar_matches_physical_sheet_scale(scale):
    from xml.etree import ElementTree

    from tetragon.models import Drawing
    from tetragon.presentation import presentation_frame

    drawing = Drawing(
        id="plan",
        title="Plan",
        kind="plan",
        axis="z",
        scale=scale,
        detail="architectural",
        presentation={"show_scale_bar": True},
    ).model_dump(mode="json")
    frame = presentation_frame(drawing, {"name": "Study"}, 420, 297, lambda *args: "")
    bar = ElementTree.fromstring(frame).find(".//g[@class='scale-bar']")
    length = float(bar.attrib["data-length-mm"])
    paper = float(bar.attrib["data-paper-mm"])
    assert paper * scale == pytest.approx(length)
    assert 0 < paper <= 45
    drawing["presentation"]["show_scale_bar"] = False
    assert "scale-bar" not in presentation_frame(
        drawing, {"name": "Study"}, 420, 297, lambda *args: ""
    )


def test_presentation_views_coexist_with_technical_sheets(project, tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project)
    technical = service.create_sheets("test", 0, 100, "A3")
    combined = service.create_sheets("test", 1, 100, "A4", "P", {})
    assert len(combined.drawings) == len(technical.drawings) * 2 + 1
    assert combined.drawings[: len(technical.drawings)] == technical.drawings
    assert any(d.kind == "axonometric" for d in combined.drawings)
    with pytest.raises(ValueError, match="already exist"):
        service.create_sheets("test", 2, 100, "A4", "P", {})
    assert service.workspace.load("test").revision == 2


def test_balcony_access_openings_preserve_closed_default():
    from tetragon.models import Balcony

    old = Balcony(id="b", storey="ground")
    assert not old.railing_openings
    opened = Balcony(
        id="b",
        storey="ground",
        railing_openings=[{"edge": "front", "offset_mm": 300, "width_mm": 900}],
    )
    assert Balcony.model_validate_json(opened.model_dump_json()) == opened
    for offset, width in ((2900, 900), (10, 900)):
        with pytest.raises(ValueError, match="railing|Railing"):
            Balcony(
                id="b",
                storey="ground",
                railing_openings=[{"edge": "front", "offset_mm": offset, "width_mm": width}],
            )


def test_balcony_handrail_is_opt_in_and_takes_the_deck_role_per_railing_run():
    from tetragon.models import Balcony
    from tetragon.render_mesh import material_role

    assert Balcony(id="b", storey="ground").handrail_width_mm == 0
    with pytest.raises(ValueError, match="handrail"):
        Balcony(id="b", storey="ground", handrail_width_mm=20)
    plain = Balcony(id="b", storey="ground", projection_mm=1300).model_dump()
    rail = Balcony(
        id="b",
        storey="ground",
        projection_mm=1300,
        handrail_width_mm=70,
        railing_openings=[{"edge": "front", "offset_mm": 300, "width_mm": 900}],
    ).model_dump()
    boards = sum(material_role(plain, i, 99) == "deck" for i in range(99))
    # Four runs: left, the front split by the opening, and right.
    assert [material_role(rail, i, 99) for i in range(boards + 6)] == (
        ["metal"] + ["deck"] * (boards + 4) + ["metal"]
    )


def test_splayed_balcony_and_railing_detail_fields_are_opt_in_and_checked():
    import math

    from tetragon.models import Balcony
    from tetragon.render_mesh import railing_segments

    plain = Balcony(id="b", storey="ground")
    assert (plain.left_splay_mm, plain.right_splay_mm, plain.handrail_gap_mm) == (0, 0, 0)
    assert (plain.baluster_profile, plain.post_mm) == ("round", 40)
    for bad, match in (
        (dict(right_splay_mm=500, right_splay_depth_mm=2000), "deeper"),
        (
            dict(
                right_splay_mm=500,
                railing_openings=[{"edge": "right", "offset_mm": 200, "width_mm": 600}],
            ),
            "splayed",
        ),
        (dict(railing_style="norrebro", baluster_profile="square"), "Square"),
        (dict(handrail_gap_mm=100), "handrail gap"),
    ):
        with pytest.raises(ValueError, match=match):
            Balcony(id="b", storey="ground", **bad)
    # Tower-like: the inner side follows a 45° tower wall for 965 mm, then runs straight.
    spec = Balcony(
        id="b",
        storey="ground",
        width_mm=2800,
        projection_mm=1300,
        right_splay_mm=965,
        right_splay_depth_mm=965,
    ).model_dump()
    segments = railing_segments(spec)
    assert len(segments) == 4 and segments[0][0] == (20, 20)
    (a, b) = segments[-1]
    assert b[1] == pytest.approx(20)
    # The diagonal run is parallel to the wall and 20 mm inside it.
    assert (a[0] - b[0]) == pytest.approx(a[1] - b[1])
    assert (2800 - (b[0] - b[1])) / math.sqrt(2) == pytest.approx(20)
    assert segments[1][1] == pytest.approx((2800 + 965 - 20, 1280))
    # Cut back: a negative splay narrows the balcony towards the front along a straight line.
    cut = Balcony(
        id="b", storey="ground", width_mm=1750, projection_mm=1200, right_splay_mm=-700
    ).model_dump()
    (a, b) = railing_segments(cut)[-1]
    assert len(railing_segments(cut)) == 3 and b[1] == pytest.approx(20)
    assert (a[0] - b[0]) / (a[1] - b[1]) == pytest.approx(-700 / 1200)
    with pytest.raises(ValueError, match="600 mm"):
        Balcony(id="b", storey="ground", width_mm=1750, right_splay_mm=-1200)
    # A cut that starts 450 mm out keeps the side square up to it, then follows the line.
    late = Balcony(
        id="b",
        storey="ground",
        width_mm=1750,
        projection_mm=1300,
        left_splay_mm=-1043,
        left_splay_start_mm=450,
    ).model_dump()
    first, second = railing_segments(late)[:2]
    assert first[0][0] == first[1][0] == pytest.approx(20) and first[1][1] < 450
    # 20 mm inside the cut line, measured perpendicular to it, where it meets the front run.
    along = 830 * 1043 / 850 + 20 * math.hypot(1043, 850) / 850
    assert second[1] == pytest.approx((along, 1280))
    with pytest.raises(ValueError, match="start before"):
        Balcony(id="b", storey="ground", left_splay_mm=-500, left_splay_start_mm=1500)
    # A side a wall closes gets no railing: the front run then ends free at that corner.
    open_side = {**spec, "right_railing": False}
    assert railing_segments(open_side) == segments[:2]
    with pytest.raises(ValueError, match="without railing"):
        Balcony(
            id="b",
            storey="ground",
            right_railing=False,
            railing_openings=[{"edge": "right", "offset_mm": 200, "width_mm": 600}],
        )
    # Reach carries the front run past the deck edge to a wall standing further out.
    reached = railing_segments({**open_side, "right_railing_reach_mm": 80})
    assert reached[:-1] == segments[:1] and reached[-1][0] == segments[1][0]
    assert reached[-1][1] == pytest.approx((segments[1][1][0] + 80, segments[1][1][1]))
    with pytest.raises(ValueError, match="Railing reach"):
        Balcony(id="b", storey="ground", right_railing_reach_mm=80)


def test_presentation_frame_carries_the_tetragon_mark_in_graphite():
    """The mark is the stepped pyramid drawn flat on a rounded graphite square, the wordmark
    graphite (the owner, 2026-12-12: the brand went graphite and glass; it had been white L
    shapes on blue). The default sheet accent is unchanged."""
    from xml.etree import ElementTree

    from tetragon.models import Drawing, SheetPresentation
    from tetragon.presentation import presentation_frame

    assert SheetPresentation().accent_color.lower() == "#0070ff"
    drawing = Drawing(
        id="plan",
        title="Plan",
        kind="plan",
        axis="z",
        detail="architectural",
        presentation={"accent_color": "#183e34"},
    ).model_dump(mode="json")
    frame = ElementTree.fromstring(
        presentation_frame(drawing, {"name": "Study"}, 420, 297, lambda *args: "")
    )
    mark = frame.find(".//g[@class='tetragon-mark']")
    assert mark is not None
    assert mark.find("rect").attrib["fill"].lower() == "#23272c"
    assert mark.find("rect").attrib["rx"] == "230"
    fills = [p.attrib["fill"] for p in mark.findall("path")]
    assert len(fills) == 12 and set(fills) == {"#f1f5f7", "#b9c4cb", "#7f8c96"}  # 4 tiers x 3
    wordmark = next(t for t in frame.iter("text") if t.text == "TETRAGON")
    # Inline style: sheet stylesheets set a text fill that would override the attribute.
    assert wordmark.attrib["style"].lower() == "fill:#23272c"
    # The project's own accent still themes the sheet's bottom bar.
    assert any(r.attrib.get("fill") == "#183e34" for r in frame.iter("rect"))


def test_room_labels_fit_inside_narrow_and_l_shaped_rooms():
    from tetragon.architectural_drawings import fit_room_label, label_width

    def inside(poly, x, y):
        hits = 0
        for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1], strict=True):
            if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                hits += 1
        return hits % 2 == 1

    wide = [(0, 0), (60, 0), (60, 40), (0, 40)]
    assert fit_room_label(wide, "Værelse", 3, (30, 20)) == (30, 20, 3)
    # A 10 mm kitchen: "Køkken" at 3 mm needs 12.9 mm of white backing, so it shrinks to fit.
    narrow = [(0, 0), (10, 0), (10, 40), (0, 40)]
    x, y, size = fit_room_label(narrow, "Køkken", 3, (5, 20))
    assert size < 3 and x - label_width("Køkken", size) / 2 >= 0.4
    assert x + label_width("Køkken", size) / 2 <= 9.6 and y == 20
    # An L-shaped room: the centroid sits close to the inner corner; the label moves to a row
    # where it fits whole, inside the room.
    ell = [(0, 0), (40, 0), (40, 10), (10, 10), (10, 40), (0, 40)]
    x, y, size = fit_room_label(ell, "Stue", 3, (13, 13))
    w = label_width("Stue", size)
    assert size == 3 and inside(ell, x - w / 2, y) and inside(ell, x + w / 2, y)
    # An explicit label position is kept; only the size adapts.
    x, y, size = fit_room_label(narrow, "Køkken", 3, (5, 30), fixed=True)
    assert (x, y) == (5, 30) and size < 3


def test_wall_cap_by_is_opt_in_and_checked(project_data):
    from pydantic import ValidationError

    from tetragon.models import Wall

    assert Wall(id="w", storey="ground", start=[0, 0], end=[1000, 0], height_mm=2000).cap_by == []
    roof = dict(
        kind="roof", id="roof", storey="ground", length_mm=6000, width_mm=4000, eaves_mm=1000
    )
    wall = project_data["elements"][0]
    for cap, message in [
        (["nope"], "unknown capping"),
        (["window"], "roof, sweep or slab"),
        (["roof", "roof"], "duplicate capping"),
    ]:
        data = {
            **project_data,
            "elements": [{**wall, "cap_by": cap}, project_data["elements"][1], roof],
        }
        with pytest.raises(ValidationError, match=message):
            Project.model_validate(data)
    ok = {
        **project_data,
        "elements": [{**wall, "cap_by": ["roof"]}, project_data["elements"][1], roof],
    }
    assert Project.model_validate(ok).elements[0].cap_by == ["roof"]
    # A slab caps a wall too: a lower part's wall where it runs under a taller part's floor.
    slab = dict(kind="slab", id="slab", storey="ground", thickness_mm=200,
                outline=[[0, 0], [6000, 0], [6000, 4000], [0, 4000]])  # fmt: skip
    both = {
        **project_data,
        "elements": [{**wall, "cap_by": ["roof", "slab"]}, project_data["elements"][1], roof, slab],
    }
    assert Project.model_validate(both).elements[0].cap_by == ["roof", "slab"]


def test_wall_base_by_is_opt_in_checked_and_left_out_when_empty(project_data):
    from pydantic import ValidationError

    from tetragon.models import Wall

    plain = Wall(id="w", storey="ground", start=[0, 0], end=[1000, 0], height_mm=2000)
    assert plain.base_by == [] and "base_by" not in plain.model_dump(mode="json")
    roof = dict(
        kind="roof", id="roof", storey="ground", length_mm=6000, width_mm=4000, eaves_mm=1000
    )
    wall, window = project_data["elements"]
    for base, extra, message in [
        (["nope"], {}, "unknown base"),
        (["window"], {}, "roof, sweep or slab"),
        (["roof", "roof"], {}, "duplicate base"),
        (["roof"], {"cap_by": ["roof"]}, "both its top and its base"),
    ]:
        data = {**project_data, "elements": [{**wall, "base_by": base, **extra}, window, roof]}
        with pytest.raises(ValidationError, match=message):
            Project.model_validate(data)
    ok = {**project_data, "elements": [{**wall, "base_by": ["roof"]}, window, roof]}
    assert Project.model_validate(ok).elements[0].base_by == ["roof"]


def test_sales_plans_drop_room_labels_and_centre_bigger_street_and_number_labels():
    """User, 2026-11-19: no room names or areas on sales plans; the street name a bit larger, more
    visible and centred over the building; the street numbers bigger, centred on their point."""
    from xml.etree import ElementTree as ET

    from tetragon.sales_vectors import mark_room_labels

    ns = "http://www.w3.org/2000/svg"
    svg = f"""<svg xmlns="{ns}" viewBox="0 0 594 420">
<path class="cut" d="M 100.0,140.0 L 500.0,140.0 L 500.0,200.0 L 100.0,200.0 Z"/>
<text x="150" y="170" class="room-name">Stue</text><text x="150" y="174">≈ 15.4 m²</text>
<text x="250" y="170">Trappe</text><text x="300" y="300" class="annotation-note">Stue</text>
<text x="330" y="116" text-anchor="start" font-size="3.0" class="annotation-street"
 transform="rotate(0.0 330 116)">Testgade</text>
<text x="251" y="132" text-anchor="start" font-size="3.0" class="annotation-address"
 transform="rotate(0.0 251 132)">8</text></svg>"""
    project = {"rooms": [{"name": "Stue"}, {"name": "Trappe"}]}
    out = ET.fromstring(mark_room_labels(svg, {"kind": "plan"}, project))
    texts = {t.text: t for t in out.iter(f"{{{ns}}}text")}
    # Room names and areas are gone; an annotation that happens to share a room's name stays.
    assert "≈ 15.4 m²" not in texts and "Trappe" not in texts
    assert [t.get("class") for t in out.iter(f"{{{ns}}}text") if t.text == "Stue"] == [
        "annotation-note"
    ]
    street, number = texts["Testgade"], texts["8"]
    # Centred over the building's cut extent (100-500), larger and heavier than the 3.0 it came in at.
    assert street.get("text-anchor") == "middle" and float(street.get("x")) == pytest.approx(300)
    assert street.get("transform") == "rotate(0.0 300 116)"
    assert street.get("font-weight") == "600"
    # The number stays on its point (the case puts it over the opgang), centred and at least twice as large.
    assert number.get("text-anchor") == "middle" and float(number.get("x")) == pytest.approx(251)
    assert float(number.get("font-size")) >= 6 and number.get("font-weight") == "600"
    # No white halo, which the PDF paints over the glyphs as white seams.
    assert street.get("stroke") == number.get("stroke") == "none"
    # The street name is bigger than the numbers (user, 2026-11-19).
    assert float(street.get("font-size")) > float(number.get("font-size"))
    # Sections are left alone; elevations keep their texts (only plans drop room labels).
    assert mark_room_labels(svg, {"kind": "section"}, project) == svg
    elevation = ET.fromstring(mark_room_labels(svg, {"kind": "elevation"}, project))
    assert "≈ 15.4 m²" in {t.text for t in elevation.iter(f"{{{ns}}}text")}
    # The street name clears the numbers it stands over: 1 mm above them moves out
    # to the numbers' height plus a gap; one already clear stays where the case put it.
    for street_y, want in ((131, 132 - 6 - 4), (110, 110)):
        tight = svg.replace('y="116"', f'y="{street_y}"').replace("330 116", f"330 {street_y}")
        street = next(
            t
            for t in ET.fromstring(mark_room_labels(tight, {"kind": "plan"}, project)).iter()
            if t.get("class") == "annotation-street"
        )
        assert float(street.get("y")) == pytest.approx(want)
        assert street.get("transform") == f"rotate(0.0 300 {want:g})"


def test_sales_floor_plans_carry_no_level_tag_and_elevations_the_plan_label_style():
    """User, 2026-11-23: "use the top left of the deck always for floor level instead of
    including on the plan as it becomes inconsistent": the sales booklet titles a floor plan's
    page with its level, so the drawing carries none. The court elevation's street name and
    numbers in the plans' style."""
    from xml.etree import ElementTree as ET

    from tetragon.sales_vectors import ADDRESS_MM, STREET_MM, level_name, mark_room_labels

    ns = "http://www.w3.org/2000/svg"
    project = {
        "rooms": [],
        "storeys": [
            {"id": "f0", "name": "Stuen", "elevation_mm": 0},
            {"id": "f1", "name": "1. sal", "elevation_mm": 2841},
        ],
    }
    plan = f"""<svg xmlns="{ns}" viewBox="0 0 594 420">
<path class="cut" d="M 100.0,140.0 L 500.0,140.0 L 500.0,200.0 L 100.0,200.0 Z"/>
<text x="300" y="116" class="annotation-street" transform="rotate(0.0 300 116)">Prøvevej</text>
<text x="370" y="132" class="annotation-address" transform="rotate(0.0 370 132)">4</text></svg>"""

    def texts(svg, drawing):
        root = ET.fromstring(mark_room_labels(svg, drawing, project))
        assert [g for g in root.iter() if g.get("class") == "level-tag"] == []
        return [t.text for t in root.iter(f"{{{ns}}}text")]

    floor = dict(kind="plan", id="plan_f1", position_mm=4041)
    bare = plan.replace("Prøvevej", "").replace('class="annotation-street"', 'class="x"')
    below = plan.replace('y="116"', 'y="230"').replace("300 116", "300 230")
    # No level on the drawing, whatever the storey or where the street name runs.
    for svg in (plan, below, bare):
        for drawing in (floor, dict(floor, position_mm=1200)):
            assert not {"1. sal", "Stuen"} & set(texts(svg, drawing))
    assert texts(plan, floor) == ["Prøvevej", "4"]
    # The booklet's page title: the storey a cut floor plan shows; none for roof plans or
    # balcony detail plans.
    assert level_name(floor, project) == "1. sal"
    assert level_name(dict(floor, position_mm=1200), project) == "Stuen"
    assert level_name(dict(floor, plan_mode="roof"), project) is None
    assert level_name(dict(floor, id="bal_f2_balcony_plan"), project) is None

    elevation = f"""<svg xmlns="{ns}" viewBox="0 0 594 420">
<path class="surface" d="M 120.0,90.0 L 320.0,90.0 L 320.0,300.0 L 120.0,300.0 Z"/>
<text x="210" y="72" font-size="2.5" class="annotation-street" paint-order="stroke" stroke="white"
 transform="rotate(0.0 210 72)">Prøvevej</text>
<text x="127" y="81" font-size="3.0" class="annotation-address" paint-order="stroke" stroke="white"
 transform="rotate(0.0 127 81)">4</text></svg>"""
    out = ET.fromstring(mark_room_labels(elevation, dict(kind="elevation"), project))
    street = next(t for t in out.iter() if t.get("class") == "annotation-street")
    number = next(t for t in out.iter() if t.get("class") == "annotation-address")
    assert (
        float(street.get("font-size")) == STREET_MM and float(number.get("font-size")) == ADDRESS_MM
    )
    assert street.get("stroke") == number.get("stroke") == "none"
    assert float(street.get("x")) == pytest.approx(220)  # centred over the facade (120-320)
    assert [g for g in out.iter() if g.get("class") == "level-tag"] == []


def test_approximate_dimensions_print_the_nearest_100_mm():
    """Client request, 2026-11-20 ("round dimensions to ca. nearest 100's"): a Ca. label on a sales
    page reads in whole hundreds (an issued deck printed "Ca. 3080" and "Ca. 4125"); halves go up."""
    from tetragon.architectural_drawings import approximate_mm

    cases = {3080: 3100, 4124.9: 4100, 3949.8: 3900, 3950: 4000, 4050: 4100, 1200: 1200, 950: 1000}
    # A detail under a metre keeps its tens: the balcony detail's 160 mm deck is not "Ca. 200".
    cases |= {160: 160, 944: 940, 45: 50}
    assert {v: approximate_mm(v) for v in cases} == cases


def test_dimension_label_beside_a_short_line_reads_across_it_at_its_middle():
    """A balcony depth of 800 mm is 4 mm at 1:200 and its "Ca. 800" about 12.6 mm: the label
    reads across the line, beside its middle, on the dimension's outward side, so it neither
    runs onto the edges the line measures between nor out in front where the width is."""
    from tetragon.architectural_drawings import dimension_label_beside, label_width

    half = label_width("Ca. 800", 2.5) / 2
    # A line down the paper, outward to the right; either direction of the line.
    for a, b in (((10, 50), (10, 54)), ((10, 54), (10, 50))):
        assert dimension_label_beside(a, b, "Ca. 800", (1, 0)) == pytest.approx(
            (10 + half + 1, 52, 0)
        )
    assert dimension_label_beside((10, 50), (10, 54), "Ca. 800", (-1, 0)) == pytest.approx(
        (10 - half - 1, 52, 0)
    )
    # A line across the paper (a balcony facing sideways): the label stands upright beside
    # it, reading up the page.
    assert dimension_label_beside((0, 0), (4, 0), "Ca. 800", (0, 1)) == pytest.approx(
        (2, half + 1, -90)
    )


def test_dimension_label_position_applies_to_dimensions_only():
    base = dict(id="d", kind="dimension", points=[[0, 0, 0], [1000, 0, 0]])
    assert DrawingAnnotation(**base).label_position == "auto"
    for position in ("auto", "centre", "beside"):
        label = DrawingAnnotation(**base, label_position=position)
        assert DrawingAnnotation.model_validate_json(label.model_dump_json()) == label
    with pytest.raises(ValueError, match="Label positions apply only to dimensions"):
        DrawingAnnotation(
            id="n", kind="note", text="x", points=[[0, 0, 0]], label_position="centre"
        )


def test_elevation_balcony_dimension_layout_defaults_to_each_balcony():
    base = dict(id="e", title="Facade", kind="elevation", axis="y", detail="architectural")
    storeys = [dict(id="g", name="G", elevation_mm=0, height_mm=3000)]
    project = Project.model_validate(dict(id="p", name="P", storeys=storeys, drawings=[base]))
    assert project.drawings[0].balcony_dimension_layout == "each"
    drawing = dict(base, show_balcony_dimensions=True, balcony_dimension_layout="column")
    project = Project.model_validate(dict(id="p", name="P", storeys=storeys, drawings=[drawing]))
    assert project.drawings[0].balcony_dimension_layout == "column"


def test_dimension_label_longer_than_its_line_goes_past_the_outer_end():
    """A Tagplan: a 1100 mm balcony depth is 7.3 mm at 1:150, its "Ca. 1100" about
    10 mm, so a centred label ran onto the roof edge it measures to. Such a label goes past the
    line's second point (a balcony depth runs from the facade to the front edge)."""
    from tetragon.architectural_drawings import dimension_label_point, label_width

    # Long enough: centred on the line.
    assert dimension_label_point((0, 0), (30, 0), "Ca. 3000") == pytest.approx((15, 0))
    # A little shorter than its label (a 1900 width at 1:150, 12.7 mm): still centred under
    # its balcony, not slid off to one side (as on issued floor plans).
    assert dimension_label_point((0, 0), (12.7, 0), "Ca. 1900") == pytest.approx((6.35, 0))
    # Too short: past the second point along the line, clear of it by a millimetre and a half.
    x, y = dimension_label_point((10, 50), (10, 42.7), "Ca. 1100")
    half = label_width("Ca. 1100", 2.5) / 2
    assert x == pytest.approx(10) and y == pytest.approx(42.7 - half - 1.5)
    # Either direction and any angle.
    x, y = dimension_label_point((0, 0), (3, 4), "Ca. 500")
    d = (half_500 := label_width("Ca. 500", 2.5) / 2) + 1.5
    assert (x, y) == pytest.approx((3 + 0.6 * d, 4 + 0.8 * d)) and half_500 > 2.5


@pytest.mark.parametrize("scale", [50, 100, 200])
def test_a_party_line_label_clears_the_wall_at_every_scale(scale):
    from tetragon.documentation import _party_line
    from tetragon.models import Wall

    wall = Wall(
        id="p", storey="s", start=(0, 0), end=(0, 9000), height_mm=2800, thickness_mm=200,
        role="interior", party_wall=True,
    )  # fmt: skip
    across, along = _party_line(wall, 1200, scale)["offset_mm"]
    assert abs(across) == pytest.approx(200 / 2 / scale + 1)
    assert abs(along) == 5
