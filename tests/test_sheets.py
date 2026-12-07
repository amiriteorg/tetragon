import json
import subprocess
import sys

import pytest

from tetragon.models import Project
from tetragon.storage import Workspace


@pytest.fixture
def data(project_data):
    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural", "sheet_number": "A-101"},
        {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1},
    ]  # fmt: skip
    return project_data


def sheet(**extra):
    return {"id": "s1", "number": "A-201", "name": "Plan and elevation",
            "views": [{"drawing": "plan", "x_mm": 110, "y_mm": 120},
                      {"drawing": "south", "x_mm": 310, "y_mm": 120}], **extra}  # fmt: skip


def test_projects_without_sheets_read_and_write_as_before(data):
    dumped = Project.model_validate(data).model_dump(mode="json")
    assert "sheets" not in dumped  # unchanged files for every project without them
    with_sheet = Project.model_validate(dict(data, sheets=[sheet()])).model_dump(mode="json")
    assert with_sheet["sheets"][0]["views"][1] == {"drawing": "south", "x_mm": 310, "y_mm": 120}
    assert with_sheet["sheets"][0]["paper"] == "A3"


def test_a_sheet_places_known_views_once_on_its_paper_under_its_own_number(data):
    def refused(match, **changes):
        with pytest.raises(ValueError, match=match):
            Project.model_validate(dict(data, sheets=[sheet(**changes)]))

    refused("unknown views", views=[{"drawing": "roof", "x_mm": 100, "y_mm": 100}])
    refused("places a view twice", views=[{"drawing": "plan", "x_mm": 100, "y_mm": 100}] * 2)
    refused("off its A3", views=[{"drawing": "plan", "x_mm": 500, "y_mm": 100}])
    refused("unique", number="A-101")  # the plan's own sheet has it
    Project.model_validate(dict(data, sheets=[sheet(paper="A2", views=[
        {"drawing": "plan", "x_mm": 500, "y_mm": 300}])]))  # fmt: skip


def test_apply_takes_sheets_and_removes_them(tmp_path, data):
    saved = Workspace(tmp_path).save(Project.model_validate(data))
    batch = tmp_path / "batch.json"

    def apply(content, revision):
        batch.write_text(json.dumps(content))
        done = subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), "apply", "test",
             str(batch), "--revision", str(revision)], capture_output=True, text=True,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    placed = apply({"sheets": [sheet()]}, saved.revision)
    assert [s["number"] for s in placed["sheets"]] == ["A-201"]
    moved = apply({"sheets": [sheet(views=[{"drawing": "plan", "x_mm": 200, "y_mm": 140}])]},
                  placed["revision"])  # fmt: skip
    assert moved["sheets"][0]["views"] == [{"drawing": "plan", "x_mm": 200, "y_mm": 140}]
    gone = apply({"remove_sheets": ["s1"]}, moved["revision"])
    assert "sheets" not in gone
    placed = apply({"sheets": [sheet()]}, gone["revision"])
    deleted = apply({"remove_drawings": ["south"]}, placed["revision"])
    assert [d["id"] for d in deleted["drawings"]] == ["plan"]
    assert [v["drawing"] for v in deleted["sheets"][0]["views"]] == ["plan"]


def test_a_deleted_view_leaves_its_sheet_and_a_sheet_left_empty_stays(tmp_path, data):
    """Revit's Delete on a view (remove_drawings): the view goes, and it leaves the sheets it
    sat on; a sheet left without views stays, empty, and still composes."""
    from tetragon.config import Settings
    from tetragon.service import Tetragon
    from tetragon.sheet_composition import compose

    service = Tetragon(Settings(workspace=tmp_path))
    saved = service.workspace.save(Project.model_validate(dict(data, sheets=[sheet()])))
    with pytest.raises(ValueError, match="unknown drawing"):
        service.apply("test", saved.revision, remove_drawings=["roof"])
    one = service.apply("test", saved.revision, remove_drawings=["south"])
    assert [d.id for d in one.drawings] == ["plan"]
    assert [v.drawing for v in one.sheets[0].views] == ["plan"]
    empty = service.apply("test", one.revision, remove_drawings=["plan"]).model_dump(mode="json")
    assert empty["drawings"] == [] and empty["sheets"][0]["views"] == []
    svg = compose(empty["sheets"][0], {}, {}, {}, empty)
    assert "SHEET · 0 views" in svg and ">A-201</text>" in svg
    with pytest.raises(ValueError, match="unknown sheet"):
        service.apply("test", empty["revision"], remove_sheets=["s2"])


def test_a_views_content_leaves_its_own_border_and_title_block_behind():
    from tetragon.sheet_composition import content

    architectural = (
        '<svg><defs><pattern id="masonry"/></defs><style>text{fill:#23333b}</style>'
        '<rect width="420" height="297" fill="white"/><rect x="10" y="10" width="400" '
        'height="277" fill="none" stroke="#24343b" stroke-width=".25"/>'
        '<path class="cut" d="M1 1"/>\n<path d="M10 254H410 M295 254V287"/><text>Title</text></svg>'
    )
    head, body = content(architectural, {"title": "Plan", "detail": "architectural"})
    assert body == '<path class="cut" d="M1 1"/>\n' and "masonry" in head and "<style>" in head
    presentation = ('<svg><rect width="420" height="297" fill="white"/><g class="room"/>'
                    '<g class="presentation-frame"><text>Title</text></g></svg>')  # fmt: skip
    _, body = content(
        presentation,
        {"title": "P", "detail": "architectural", "presentation": {"accent_color": "#0070ff"}},
    )
    assert body == '<g class="room"/>'
    outline = ('<svg><g fill="none" stroke="#24343b" stroke-width="0.25"><rect x="10" y="10"/>'
               '<path d="M10 252H410 M300 252V287"/></g><g transform="t">x</g>'
               '<g font-family="sans-serif" fill="#24343b"><text x="210">6810 mm overall</text>'
               '<text>TETRAGON</text></g></svg>')  # fmt: skip
    _, body = content(outline, {"title": "South"})
    assert body == '<g transform="t">x</g><text x="210">6810 mm overall</text>'
    with pytest.raises(ValueError, match="can't be placed"):
        content("<svg/>", {"title": "Odd", "detail": "architectural"})


def test_views_of_different_styles_keep_their_own_styles_and_ids_on_one_sheet():
    from tetragon.sheet_composition import scoped

    head, body = scoped(
        '<defs><pattern id="masonry"/></defs><style>text{fill:red}.dimension,.level{x:1}</style>',
        '<rect fill="url(#masonry)"/><use href="#masonry"/>',
        "v2",
    )
    assert '<pattern id="v2-masonry"/>' in head
    assert "<style>.v2 text{fill:red}.v2 .dimension,.v2 .level{x:1}</style>" in head
    assert body == '<rect fill="url(#v2-masonry)"/><use href="#v2-masonry"/>'


def test_a_sheet_places_its_views_ink_centred_with_titles_and_a_title_block():
    from tetragon.sheet_composition import compose, default_places, placed

    assert default_places("A3", 2) == [(110, 127.5), (310, 127.5)]  # above the title block
    drawings = {
        "plan": {"id": "plan", "title": "Ground plan", "detail": "architectural", "scale": 100},
        "south": {"id": "south", "title": "South", "scale": 50},
    }
    svgs = {
        "plan": ('<svg><rect x="10" y="10" width="400" height="277" fill="none" '
                 'stroke="#24343b" stroke-width=".25"/><path class="cut"/>'
                 '<path d="M10 254H410 M295 254V287"/></svg>'),
        "south": ('<svg><path d="M10 252H410 M300 252V287"/></g><g class="facade"/>'
                  '<g font-family="sans-serif" fill="#24343b"></g></svg>'),
    }  # fmt: skip
    boxes = {"plan": (100, 50, 120, 80), "south": (150, 100, 60, 40)}
    sheet = {"id": "s1", "number": "A-201", "name": "Plans", "paper": "A3",
             "views": [{"drawing": "plan", "x_mm": 110, "y_mm": 120},
                       {"drawing": "south", "x_mm": 310, "y_mm": 120}]}  # fmt: skip
    assert placed(sheet, boxes) == {"plan": (50, 80, 120, 80), "south": (280, 100, 60, 40)}
    svg = compose(sheet, drawings, svgs, boxes, {"name": "House", "revision": 7})
    # Each view moves so its ink box's corner lands on its rectangle's.
    assert '<g class="v1" data-drawing="plan" transform="translate(-50.000,30.000)">' in svg
    assert '<g class="v2" data-drawing="south" transform="translate(130.000,0.000)">' in svg
    assert ">1  Ground plan</text>" in svg and ">1 : 50</text>" in svg
    assert ">A-201</text>" in svg and "model rev. 7" in svg and "SHEET · 2 views" in svg
    from xml.etree import ElementTree

    ElementTree.fromstring(svg)  # well formed


def test_a_new_sheet_takes_the_next_number_and_places_its_views_side_by_side(data):
    from tetragon import placing

    project = Project.model_validate(dict(data, sheets=[sheet()])).model_dump(mode="json")
    assert placing.next_sheet_number(project) == "A-202"  # after A-101 and A-201
    # A view sits on one sheet, as in Revit: A-201's can't go on another.
    with pytest.raises(ValueError, match="Ground plan is on sheet A-201 already"):
        placing.new_sheet(project, ["plan", "south"], "A-202", "Again")
    made = placing.new_sheet(dict(project, sheets=[]), ["plan", "south"], "A-202", " Elevations ")
    assert made["id"] == "sheet_1" and made["name"] == "Elevations"
    assert [(v["x_mm"], v["y_mm"]) for v in made["views"]] == [(110, 127.5), (310, 127.5)]
    # A file that has a view on two sheets (made before) still loads.
    Project.model_validate(dict(project, sheets=[*project["sheets"], made]))
    with pytest.raises(ValueError, match="Choose the views"):
        placing.new_sheet(project, [], "A-203", "Empty")


def test_a_plans_orientation_mark_is_the_sheets_not_each_views():
    from tetragon.sheet_composition import compose, content

    plan = {"id": "plan", "title": "Ground plan", "detail": "architectural", "kind": "plan"}
    svg = ('<svg><rect x="10" y="10" width="400" height="277" fill="none" stroke="#24343b" '
           'stroke-width=".25"/><path class="cut"/><path d="M393,38 v-17 l-2,4 m2,-4 l2,4" '
           'stroke="#26343b" fill="none"/><text x="393.000" y="42.000">local Y</text>'
           '<path d="M10 254H410 M295 254V287"/></svg>')  # fmt: skip
    _, body = content(svg, plan)
    assert body == '<path class="cut"/>'
    sheet = {"id": "s", "number": "A-301", "name": "Plans", "paper": "A2",
             "views": [{"drawing": "plan", "x_mm": 200, "y_mm": 150}]}  # fmt: skip
    composed = compose(sheet, {"plan": plan}, {"plan": svg}, {"plan": (10, 10, 50, 50)},
                       {"name": "House"})  # fmt: skip
    assert composed.count("local Y") == 1 and 'd="M567,38 v-17' in composed  # A2's corner


def test_a_georeferenced_plan_points_to_grid_north():
    """A site with a map origin (EPSG:25832) gets an arrow to grid north, turned clockwise by
    the site's north angle; without an origin the sheet keeps its local Y mark."""
    from tetragon.sheet_annotations import grid_north_mark
    from tetragon.sheet_composition import compose, content

    assert grid_north_mark({"origin_easting_m": None}, 420) is None
    assert grid_north_mark(None, 420) is None
    site = {"origin_easting_m": 700015, "origin_northing_m": 6170000, "north_angle_deg": 0}
    mark = grid_north_mark(site, 420)
    assert 'transform="rotate(0 393 29.5)"' in mark and ">N (grid)</text>" in mark
    turned = grid_north_mark(dict(site, north_angle_deg=30), 420)
    assert 'transform="rotate(30 393 29.5)"' in turned
    # A composed sheet strips each view's mark and draws one of its own, grid north here.
    plan = {"id": "plan", "title": "Ground plan", "detail": "architectural", "kind": "plan"}
    svg = ('<svg><rect x="10" y="10" width="400" height="277" fill="none" stroke="#24343b" '
           f'stroke-width=".25"/><path class="cut"/>{turned}'
           '<path d="M10 254H410 M295 254V287"/></svg>')  # fmt: skip
    _, body = content(svg, plan)
    assert body == '<path class="cut"/>'
    sheet = {"id": "s", "number": "A-301", "name": "Plans", "paper": "A2",
             "views": [{"drawing": "plan", "x_mm": 200, "y_mm": 150}]}  # fmt: skip
    composed = compose(sheet, {"plan": plan}, {"plan": svg}, {"plan": (10, 10, 50, 50)},
                       {"name": "House", "site": dict(site, north_angle_deg=30)})  # fmt: skip
    assert composed.count("N (grid)") == 1 and "local Y" not in composed
    assert 'transform="rotate(30 567 29.5)"' in composed  # A2's corner


def test_qt_text_lays_each_run_out_at_100_units_where_it_stood():
    from tetragon.sheet_composition import qt_text

    svg = (
        '<svg><text x="16" y="22" font-size="7" font-weight="700">Title</text>'
        '<text transform="rotate(-90 40 50)" x="40" y="50" font-size="2.5" text-anchor="middle">'
        "12.4 m</text>"
        '<text x="1 2,3" dx="0.5" font-size="4" stroke="white" stroke-width="1"/>'
        '<text x="5" y="6">no size</text><text x="5" font-size="3mm">unit</text>'
        "<text x='5' font-size=\"3\">quoted</text></svg>"
    )
    out = qt_text(svg)
    assert '<text x="228.571428571" y="314.285714286" font-size="100" font-weight="700" ' in out
    assert 'transform="scale(0.07)">Title</text>' in out
    # An existing transform applies first; the scale is appended after it.
    assert ('<text transform="rotate(-90 40 50) scale(0.025)" x="1600" y="2000" font-size="100" '
            'text-anchor="middle">12.4 m</text>') in out  # fmt: skip
    # A stroke keeps its width on paper: 1 mm, 25 units in a run scaled by 0.04.
    assert ('<text x="25 50 75" dx="12.5" font-size="100" stroke="white" stroke-width="25" '
            'transform="scale(0.04)"/>') in out  # fmt: skip
    # Text without a numeric size of its own is left as it is.
    assert '<text x="5" y="6">no size</text><text x="5" font-size="3mm">unit</text>' in out
    assert "<text x='5' font-size=\"3\">quoted</text>" in out  # attributes it can't rewrite
    assert qt_text(out) == out  # 100-unit runs are already laid out so


def test_a_labels_halo_is_drawn_under_its_glyphs_in_a_pdf():
    """Qt's SVG renderer ignores paint-order: a haloed label becomes the halo alone, then its
    glyphs without a stroke, so the white never covers the letters."""
    from tetragon.sheet_composition import halos_under, qt_text

    label = ('<text x="10" y="20" font-size="2.5" fill="#24343b" paint-order="stroke" '
             'stroke="white" stroke-width=".6" stroke-linejoin="round">5000 overall</text>')  # fmt: skip
    plain = '<text x="1" y="2" font-size="3">A-A</text>'
    split = halos_under(label + plain)
    assert split == (
        '<text x="10" y="20" font-size="2.5" stroke="white" stroke-width=".6" '
        'stroke-linejoin="round" fill="none">5000 overall</text>'
        '<text x="10" y="20" font-size="2.5" fill="#24343b">5000 overall</text>' + plain
    )  # fmt: skip
    out = qt_text(label)
    halo, glyphs = out.split("</text>")[:2]
    assert 'fill="none"' in halo and 'stroke-width="24"' in halo  # 0.6 mm at 100 units / 2.5
    assert "stroke" not in glyphs and 'fill="#24343b"' in glyphs
    assert qt_text(out) == out
