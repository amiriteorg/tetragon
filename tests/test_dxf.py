"""Views as DXF, as Revit's Export › CAD Formats › DXF writes them (tetragon.dxf)."""

import math

import pytest

from tetragon.dxf import drawing_dxf, subpaths, write

W, H = 420, 297
# The view's place on the paper: left 100, top 50, at 1:50, its own minimum x -500 and y -4000
# there (a plan's y is the model's -y), so paper (110, 80) is the model's (0, 2500).
FRAME = 'data-view-frame="100 50 50 -500 -4000"'
STYLE = (
    "<style>text{font-family:sans-serif}.dimension{stroke:#718086;stroke-width:.15;fill:none}"
    ".level{stroke:#8f999e;stroke-width:.13;stroke-dasharray:3 2;fill:none}</style>"
)
PLAN = {"title": "Plan", "paper": "A3", "detail": "architectural", "kind": "plan"}
PROJECT = {"elements": [{"id": "w", "kind": "wall"}, {"id": "d", "kind": "door"}]}


def sheet(body, frame=FRAME):
    """An architectural sheet, as architectural_drawings draws one, around `body`."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}mm" height="{H}mm" '
        f'viewBox="0 0 {W} {H}" {frame}>{STYLE}<rect width="{W}" height="{H}" fill="white"/>'
        f'<rect x="10" y="10" width="{W - 20}" height="{H - 20}" fill="none" stroke="#24343b" '
        f'stroke-width=".25"/>{body}<path d="M10 {H - 43}H{W - 10} M{W - 125} {H - 43}V{H - 10}" '
        'stroke="#24343b" stroke-width=".25"/><text x="16" y="270">Title block</text></svg>'
    )


def entities(dxf):
    """The ENTITIES section's entities: [(type, {code: [values]})], vertices in their
    polyline's "vertices"."""
    lines = dxf.splitlines()
    pairs = [(int(c), v) for c, v in zip(lines[0::2], lines[1::2], strict=True)]
    start = pairs.index((2, "ENTITIES"))
    out = []
    for code, value in pairs[start + 1 :]:
        if code == 0:
            if value in ("ENDSEC", "EOF"):
                break
            if value == "VERTEX":
                out[-1][1].setdefault("vertices", []).append({})
                continue
            if value == "SEQEND":
                continue
            out.append((value, {}))
        elif out[-1][1].get("vertices") and code != 8:
            out[-1][1]["vertices"][-1].setdefault(code, []).append(value)
        else:
            out[-1][1].setdefault(code, []).append(value)
    return out


def points(entity):
    kind, data = entity
    if kind == "LINE":
        return [(float(data[10][0]), float(data[20][0])), (float(data[11][0]), float(data[21][0]))]
    return [(float(v[10][0]), float(v[20][0])) for v in data["vertices"]]


def layer(entity):
    return entity[1][8][0]


def test_a_plan_is_written_at_full_size_in_model_coordinates_on_aia_layers():
    """A wall's cut outline lands at its model x and y, in mm, on A-WALL; the door's swing is
    an arc (a bulge) on A-DOOR; dimensions on A-ANNO-DIMS, their label with them; the sheet's
    border and title block stay out."""
    dxf = drawing_dxf(
        sheet(
            '<path class="cut" data-element="w" d="M 110,80 L 230,80 L 230,86 L 110,86 Z" '
            'fill="#ffffff" stroke="#202b30" stroke-width=".45"/>'
            '<path class="door-swing" d="M 130,80 A 18,18 0 0 1 112,98" stroke="#000" '
            'fill="none"/><path class="dimension" d="M110,70 L230,70"/>'
            '<text x="170" y="69" text-anchor="middle" font-size="2.3" class="dimension-label" '
            'transform="rotate(-90 170 69)">6000</text>'
        ),
        PLAN,
        PROJECT,
    )
    found = entities(dxf)
    assert [(kind, layer((kind, data))) for kind, data in found] == [
        ("POLYLINE", "A-WALL"), ("POLYLINE", "A-DOOR"), ("LINE", "A-ANNO-DIMS"),
        ("TEXT", "A-ANNO-DIMS"),
    ]  # fmt: skip
    wall, swing, dimension, label = found
    assert points(wall) == [(0, 2500), (6000, 2500), (6000, 2200), (0, 2200)]
    assert wall[1][70] == ["1"]  # closed
    # The swing: 900 mm round its hinge (100, 2500), from the leaf's end clockwise to the jamb.
    assert points(swing) == [(1000, 2500), (100, 1600)]
    assert float(swing[1]["vertices"][0][42][0]) == pytest.approx(-math.tan(math.pi / 8), abs=1e-4)
    assert points(dimension) == [(0, 3000), (6000, 3000)]
    # Text: its cap height at full size (0.7 of 2.3 mm at 1:50), turned and centred as drawn.
    data = label[1]
    assert data[1] == ["6000"] and float(data[40][0]) == pytest.approx(0.7 * 2.3 * 50)
    assert float(data[50][0]) == 90 and data[72] == ["1"]
    assert (float(data[11][0]), float(data[21][0])) == (3000, 3050)
    assert "Title block" not in dxf
    # The header says millimetres; the file is R12.
    assert "$ACADVER\n  1\nAC1009" in dxf and "$INSUNITS\n 70\n4" in dxf
    assert dxf.endswith("  0\nEOF\n")


def test_dashes_phases_and_projected_lines_get_their_own_line_types_and_layers():
    """A level line dashed by its class's style gets a line type of its dashes at full size;
    the building as it stood draws on -E layers, demolished on -D; projected lines on one
    layer, the view's (a plan's outlines beyond its cut)."""
    dxf = drawing_dxf(
        sheet(
            '<path class="level" d="M100,120 H200"/>'
            '<g class="phase-existing"><path class="cut" data-element="w" d="M110,90 L120,90" '
            'stroke="#000"/></g><g class="phase-demolished"><path class="door-swing" '
            'd="M110,95 L120,95" stroke="#000" stroke-dasharray="1.5 1"/></g>'
            '<g class="projection" transform="translate(100,50) scale(0.02) translate(500,4000)">'
            '<g fill="none" stroke="rgb(0, 0, 0)" transform="scale(1, -1)">'
            '<path d="M 0 0 L 1000 0 C 1000 500 1500 1000 2000 1000"/></g></g>'
        ),
        PLAN,
        PROJECT,
    )
    level, existing, demolished, beyond = entities(dxf)
    assert layer(level) == "A-ANNO-LEVL" and level[1][6] == ["DASH_150_100"]
    assert (
        "  2\nDASH_150_100\n 70\n0\n  3\n150 100\n 72\n65\n 73\n2\n 40\n250\n 49\n150\n 49\n-100"
        in dxf
    )
    assert layer(existing) == "A-WALL-E" and layer(demolished) == "A-DOOR-D"
    assert demolished[1][6] == ["DASH_75_50"]
    # Projected: in the view's own mm (this group's transform is the view's frame), y up.
    assert layer(beyond) == "A-FLOR-OTLN"
    drawn = points(beyond)
    assert drawn[:2] == [(0, 0), (1000, 0)] and drawn[-1] == (2000, 1000) and len(drawn) == 18


def test_a_section_is_written_across_it_and_up_in_z():
    """A section's view: x across it as it looks, y up the model's z; projected lines on the
    section's layer."""
    section = dict(PLAN, kind="section")
    # The view's own y is the model's -z: paper (110, 80) is (0, 2500) across and up.
    dxf = drawing_dxf(
        sheet(
            '<path class="cut" data-element="w" d="M110,80 V140" stroke="#000"/>'
            '<g class="projection" transform="translate(100,50) scale(0.02) translate(500,4000)">'
            '<path d="M0,0 L0,-3000" stroke="#000" fill="none"/></g>'
        ),
        section,
        PROJECT,
    )
    cut, beyond = entities(dxf)
    assert points(cut) == [(0, 2500), (0, -500)] and layer(cut) == "A-WALL"
    assert points(beyond) == [(0, 0), (0, 3000)] and layer(beyond) == "A-SECT-OTLN"


def test_circles_rects_fills_and_white_masks():
    """A grid's bubble is a CIRCLE on S-GRID; a coloured fill is written as its outline; a
    white mask behind text is left out."""
    dxf = drawing_dxf(
        sheet(
            '<circle class="grid-head" cx="110" cy="80" r="4" stroke="#000" fill="white"/>'
            '<path class="room-wash" d="M110,80 H130 V90 H110 Z" fill="#cde"/>'
            '<rect class="text-background" x="110" y="80" width="5" height="2" fill="#ffffff"/>'
        ),
        PLAN,
        PROJECT,
    )
    bubble, wash = entities(dxf)
    assert bubble[0] == "CIRCLE" and layer(bubble) == "S-GRID"
    assert (float(bubble[1][10][0]), float(bubble[1][20][0]), float(bubble[1][40][0])) == (
        0, 2500, 200,
    )  # fmt: skip
    assert layer(wash) == "A-AREA-PATT" and wash[1][70] == ["1"]
    assert points(wash) == [(0, 2500), (1000, 2500), (1000, 2000), (0, 2000)]


def test_path_data_relative_commands_and_arcs():
    """SVG path data as written: relative moves and lines, H and V, closing, a circular arc
    as one segment with its centre, an elliptical one too."""
    ((pts, closed),) = subpaths("m10,10 l5,0 h5 v5 z")
    assert closed and [p[:2] for p in pts] == [[10, 10], [15, 10], [20, 10], [20, 15]]
    ((pts, _), (more, _)) = subpaths("M0,0 L1,1 M5,5 l1-1.5e0")
    assert [p[:2] for p in more] == [[5, 5], [6, 3.5]]
    ((pts, _),) = subpaths("M10,0 A10,10 0 0 1 0,10")
    tag, centre, rx, ry, _, theta, delta = pts[0][2]
    assert tag == "arc" and centre == pytest.approx((0, 0), abs=1e-9) and rx == ry == 10
    assert theta == pytest.approx(0) and delta == pytest.approx(math.pi / 2)


def test_text_outside_the_code_page_and_files_in_it(tmp_path):
    """The DXF is in ANSI_1252: what that lacks is written as AutoCAD's \\U+XXXX."""
    dxf = drawing_dxf(
        sheet('<text class="room-tag" x="110" y="80" font-size="2.5">≈ 15.4 m² · Stue</text>'),
        PLAN,
        PROJECT,
    )
    ((kind, data),) = entities(dxf)
    assert kind == "TEXT" and data[8] == ["A-AREA-IDEN"]
    assert data[1] == ["\\U+2248 15.4 m² · Stue"]
    path = tmp_path / "plan.dxf"
    write(path, dxf)
    assert path.read_bytes().decode("cp1252").replace("\r\n", "\n") == dxf


def test_a_sheet_that_does_not_say_where_its_view_lies_is_refused():
    with pytest.raises(ValueError, match="doesn't say where its view lies"):
        drawing_dxf(sheet("", frame=""), PLAN, PROJECT)


def test_railings_ceilings_and_callouts_go_on_their_layers():
    """A railing cut in a plan on A-FLOR-HRAL; a ceiling plan's ceilings on A-CLNG, their
    grid and height tags on A-CLNG-GRID and A-CLNG-IDEN; a callout's mark on A-ANNO-SYMB."""
    project = {"elements": [{"id": "r", "kind": "railing"}, {"id": "c", "kind": "ceiling"}]}
    dxf = drawing_dxf(
        sheet(
            '<path class="cut" data-element="r" d="M110,80 L120,80" stroke="#000"/>'
            '<path class="ceiling" data-element="c" d="M110,80 H130 V90 Z" stroke="#000" '
            'fill="none"/><path class="ceiling-grid" data-element="c" d="M112,80 V90" '
            'stroke="#000"/><text class="ceiling-tag" x="120" y="85" font-size="2.5">2400</text>'
            '<g class="callout"><rect class="callout-region" x="110" y="80" width="5" '
            'height="5" rx="1.5" fill="none" stroke="#000"/></g>'
        ),
        PLAN,
        project,
    )
    assert [layer(e) for e in entities(dxf)] == [
        "A-FLOR-HRAL", "A-CLNG", "A-CLNG-GRID", "A-CLNG-IDEN", "A-ANNO-SYMB"
    ]  # fmt: skip


def test_an_elevations_pens_and_ground_line_go_on_its_outline_layer():
    """A technical elevation's projected lines, whatever their pen, and its ground line on
    A-ELEV-OTLN; its roof courses on the pattern layer."""
    elevation = dict(PLAN, kind="elevation")
    dxf = drawing_dxf(
        sheet(
            '<g class="projection" transform="translate(100,50) scale(0.02) translate(500,4000)">'
            '<g class="surface-pattern" fill="none" stroke="#7d868a" stroke-width="9">'
            '<path d="M0 0L1000 0"/></g><g class="silhouette" fill="none" stroke="rgb(0, 0, 0)" '
            'stroke-width="50"><path d="M0 0L0 -3000"/></g></g>'
            '<path class="ground-line" d="M100,130 H160" stroke="#000" stroke-width="0.7" '
            'fill="none"/>'
        ),
        elevation,
        PROJECT,
    )
    assert [layer(e) for e in entities(dxf)] == ["A-FLOR-PATT", "A-ELEV-OTLN", "A-ELEV-OTLN"]


def layer_table(dxf):
    """The LAYER table's entries: {name: {code: value}}."""
    lines = dxf.splitlines()
    pairs = [(int(c), v) for c, v in zip(lines[0::2], lines[1::2], strict=True)]
    out, in_layers, current = {}, False, None
    for code, value in pairs:
        if (code, value) == (2, "LAYER"):
            in_layers = True
            continue
        if not in_layers:
            continue
        if (code, value) == (0, "ENDTAB"):
            break
        if (code, value) == (0, "LAYER"):
            current = {}
            continue
        if current is not None:
            current[code] = value
            if code == 2:
                out[value] = current
    return out


def test_layers_emit_iso_128_20_lineweights_as_group_370():
    """Every DXF LAYER table entry carries its ISO 128-20 lineweight in 1/100 mm (group 370),
    from 50 for cut walls down to 13 for hatches, dimensions and annotations, including phased
    -E/-D layers and the new door-leaf and level-head classes."""
    from tetragon.dxf import LAYER_COLORS, LAYER_LINEWEIGHTS

    assert set(LAYER_COLORS) <= set(LAYER_LINEWEIGHTS)
    assert set(LAYER_LINEWEIGHTS.values()) <= {13, 18, 25, 35, 50}
    project = {
        "elements": [
            {"id": "w", "kind": "wall"},
            {"id": "s", "kind": "slab"},
            {"id": "r", "kind": "roof"},
            {"id": "c", "kind": "column"},
            {"id": "d", "kind": "door"},
            {"id": "st", "kind": "stair"},
            {"id": "b", "kind": "balcony"},
            {"id": "f", "kind": "fixture"},
            {"id": "win", "kind": "window"},
            {"id": "hr", "kind": "railing"},
            {"id": "cl", "kind": "ceiling"},
        ]
    }
    dxf = drawing_dxf(
        sheet(
            '<path class="cut" data-element="w" d="M110,80 L120,80" stroke="#000"/>'
            '<g class="phase-existing"><path class="cut" data-element="w" d="M110,82 L120,82" '
            'stroke="#000"/></g>'
            '<path class="cut-outline" d="M110,83 L120,83" stroke="#000" fill="none"/>'
            '<path class="cut" data-element="s" d="M110,84 L120,84" stroke="#000"/>'
            '<path class="cut" data-element="r" d="M110,85 L120,85" stroke="#000"/>'
            '<path class="cut" data-element="c" d="M110,86 L120,86" stroke="#000"/>'
            '<path class="door-swing" d="M110,87 L120,87" stroke="#000" fill="none"/>'
            '<path class="door-leaf" d="M110,88 L120,88" stroke="#000" fill="none"/>'
            '<g class="phase-demolished"><path class="door-leaf" d="M110,89 L120,89" '
            'stroke="#000" fill="none"/></g>'
            '<path class="cut" data-element="st" d="M110,90 L120,90" stroke="#000"/>'
            '<path class="cut" data-element="b" d="M110,91 L120,91" stroke="#000"/>'
            '<path class="cut" data-element="f" d="M110,92 L120,92" stroke="#000"/>'
            '<path class="cut" data-element="win" d="M110,93 L120,93" stroke="#000"/>'
            '<path class="cut" data-element="hr" d="M110,94 L120,94" stroke="#000"/>'
            '<path class="ceiling" data-element="cl" d="M110,95 L120,95" stroke="#000"/>'
            '<path class="material-hatch" d="M110,96 L120,96" stroke="#000"/>'
            '<path class="earth-hatch" d="M110,97 L120,97" stroke="#000"/>'
            '<path class="dimension" d="M110,98 L120,98"/>'
            '<path class="grid" d="M110,99 L120,99" stroke="#000"/>'
            '<g class="level-head"><circle cx="115" cy="100" r="2" stroke="#000" fill="white"/>'
            "</g>"
            '<path class="ground-line" d="M110,101 L120,101" stroke="#000"/>'
            '<g class="callout"><rect class="callout-region" x="110" y="102" width="5" height="5" '
            'fill="none" stroke="#000"/></g>'
        ),
        PLAN,
        project,
    )
    table = layer_table(dxf)
    expected = {
        "0": "25",
        "A-WALL": "50",
        "A-WALL-E": "50",
        "A-FLOR": "35",
        "A-ROOF": "35",
        "A-COLS": "35",
        "A-ELEV-OTLN": "35",
        "A-DOOR": "25",
        "A-DOOR-D": "25",
        "A-FLOR-STRS": "25",
        "A-BALC": "25",
        "A-FLOR-CASE": "25",
        "A-GLAZ": "18",
        "A-FLOR-HRAL": "18",
        "A-CLNG": "18",
        "A-WALL-PATT": "13",
        "A-ANNO-DIMS": "13",
        "S-GRID": "13",
        "A-ANNO-LEVL": "13",
        "A-ANNO-SYMB": "13",
    }
    for name, weight in expected.items():
        assert table[name][370] == weight, (name, table.get(name))
    # Section projection layer gets 18.
    section = dict(PLAN, kind="section")
    sec_dxf = drawing_dxf(
        sheet(
            '<g class="projection" transform="translate(100,50) scale(0.02) translate(500,4000)">'
            '<path d="M0,0 L0,-3000" stroke="#000" fill="none"/></g>'
        ),
        section,
        project,
    )
    assert layer_table(sec_dxf)["A-SECT-OTLN"][370] == "18"
