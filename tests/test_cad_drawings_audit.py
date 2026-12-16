"""Regression tests for CAD, drawings, IFC/DXF, sheet composition, and label collision audits."""

from types import SimpleNamespace

from tetragon import (
    dxf,
    ifc_export,
    label_collisions,
    presentation,
    sheet_annotations,
    sheet_composition,
    view_tools,
)


def test_ifc_arched_outline_semicircular_widths_no_domain_error():
    for width_mm in (420, 430, 840, 860, 1680, 1720):
        pts = ifc_export.arched_outline(width_mm / 1000.0, 2.1, (width_mm / 2.0) / 1000.0)
        assert len(pts) > 6
        assert pts[0] == (0.0, 0.0) and pts[-1] == (0.0, 0.0)


def test_dxf_encoded_strips_newlines_and_control_chars():
    clean = dxf.encoded("Line 1\nLine 2\rLine 3\x00")
    assert "\n" not in clean and "\r" not in clean and "\x00" not in clean


def test_clip_segment_discards_zero_length_corner_tangent():
    # Segment y = 10 - x touches rect (0, 0, 5, 5) only at corner (5, 5)
    assert view_tools.clip_segment((0.0, 10.0), (10.0, 0.0), (0.0, 0.0, 5.0, 5.0)) is None


def test_sheet_composition_graphical_block_no_negative_slice_and_rotated_orientation():
    proj = {
        "id": "p1",
        "name": "Test",
        "storeys": [{"id": "s1", "name": "L0", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [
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
                "id": "d2",
                "kind": "door",
                "storey": "s1",
                "host": "w1",
                "offset_mm": 2500,
                "width_mm": 1000,
                "height_mm": 2100,
                "sill_mm": 0,
            },
        ],
    }
    placement = {"kind": "door", "x_mm": 20.0, "y_mm": 250.0, "graphical": True}
    svg = sheet_composition._graphical_block(proj, proj, placement, bottom=255.0)
    # With negative room, rows[:-1] previously emitted door elevation rows overflowing the sheet
    assert "900 × 2100" not in svg and "1000 × 2100" not in svg

    # Rotated plan project-north arrow must be stripped by ORIENTATION
    rotated_plan_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 420 297">'
        '<rect x="10" y="10" width="400" height="277" fill="none" stroke="#24343b" stroke-width=".25"/>'
        '<g class="sheet-body">'
        '<path d="M393,38 v-17 l-2,4 m2,-4 l2,4" stroke="#26343b" fill="none" '
        'transform="rotate(-30 393 29.5)"/>'
        '<text x="393" y="42" text-anchor="middle" font-size="2.4">Project north</text>'
        "</g>"
        '<path d="M10 254H410"/></svg>'
    )
    _head, body = sheet_composition.content(
        rotated_plan_svg, {"paper": "A3", "title": "Plan", "detail": "architectural"}
    )
    assert "M393,38" not in body

    # Grid north mark incorporates view_turn_deg
    mark_unturned = sheet_annotations.grid_north_mark(
        {"origin_easting_m": 725000, "origin_northing_m": 6175000, "north_angle_deg": 15.0}, 420
    )
    mark_turned = sheet_annotations.grid_north_mark(
        {"origin_easting_m": 725000, "origin_northing_m": 6175000, "north_angle_deg": 15.0},
        420,
        view_turn_deg=30.0,
    )
    assert mark_unturned != mark_turned and "rotate(-15 " in mark_turned


def test_label_collisions_respects_ancestor_group_translate():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">'
        '<g transform="translate(20, 20)"><text x="10" y="10" font-size="4">Room A</text></g>'
        '<g transform="translate(200, 200)"><text x="10" y="10" font-size="4">Room B</text></g>'
        "</svg>"
    )
    found = label_collisions.labels(svg)
    assert len(found) == 2
    # Translated 180 mm apart -> MUST NOT report a collision!
    assert label_collisions.collisions(svg) == []


def test_presentation_part_spec_uses_storey_elevation_fallback_without_freecad_property():
    spec = {
        "id": "w1",
        "kind": "wall",
        "storey": "upper",
        "base_mm": 0,
        "height_mm": 3000,
        "stack": [
            {
                "name": "Plinth",
                "height_mm": 800,
                "thickness_mm": 340,
                "material": "Brick",
                "display_color": "#aa4433",
            },
            {
                "name": "Upper",
                "thickness_mm": 300,
                "material": "Plaster",
                "display_color": "#eeeeee",
            },
        ],
    }
    # Solid at z=3400 mm on upper storey (elevation 3000 mm -> local z=400 mm -> Plinth!)
    # Subtask / cropped objects are SimpleNamespace(Shape=...) without StoreyElevation!
    fake_obj = SimpleNamespace(Shape=None)
    fake_solid = SimpleNamespace(BoundBox=SimpleNamespace(Center=SimpleNamespace(z=3400.0)))
    levels = {"ground": 0.0, "upper": 3000.0}
    resolved = presentation.part_spec(fake_obj, spec, fake_solid, levels=levels)
    assert resolved["material"] == "Brick"
    assert resolved["display_color"] == "#aa4433"
