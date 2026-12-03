import math

import pytest

from tetragon.models import Project, Window

STYLE = dict(
    wall_color="#d9c89e",
    roof_color="#ba704d",
    joinery_color="#51473b",
    glass_color="#c6d3d1",
    surface_patterns=True,
)


def window(**changes):
    return Window.model_validate(
        dict(
            id="w",
            storey="ground",
            host="wall",
            offset_mm=1000,
            width_mm=1200,
            height_mm=1500,
            sill_mm=900,
            **changes,
        )
    )


def test_head_arch_is_off_by_default_and_sills_keep_their_stone_role():
    from tetragon.presentation import solid_material
    from tetragon.render_mesh import material_role

    spec = window(external_sill={}).model_dump()
    assert spec["head_arch"] is None
    assert (
        spec["external_sill"]["material"] == "" and spec["external_sill"]["display_color"] is None
    )
    assert material_role(spec, 6, 7) == "stone"
    assert solid_material(spec, 6, 7, STYLE) == ("#8d8c80", None)


def test_head_arch_geometry_flat_and_segmental():
    from tetragon.opening_layout import head_arch_geometry

    flat = head_arch_geometry(window(head_arch=dict(extension_mm=60)).model_dump())
    # Head at 900 + 1500; one brick on end (228 mm) by default; square ends past each jamb.
    assert flat["centre"] is None
    assert flat["bounds"] == pytest.approx((940, 2260, 2400, 2628))
    arch = head_arch_geometry(
        window(head_arch=dict(rise_mm=150, height_mm=228, extension_mm=60)).model_dump()
    )
    radius = 1200**2 / (8 * 150) + 75
    assert arch["radii"] == pytest.approx((radius, radius + 228))
    assert arch["centre"] == pytest.approx((1600, 2400 + 150 - radius))
    cx, cz = arch["centre"]
    left, right = arch["angles"]
    # The intrados passes through both jamb heads, and its ends lie 60 mm past each jamb.
    for x in (1000, 2200):
        assert math.hypot(x - cx, 2400 - cz) == pytest.approx(radius)
    assert cx + radius * math.cos(left) == pytest.approx(940)
    assert cx + radius * math.cos(right) == pytest.approx(2260)
    x0, x1, z0, z1 = arch["bounds"]
    assert z1 == pytest.approx(2400 + 150 + 228)
    assert z0 < 2400 and x0 < 940 and x1 > 2260  # radial skewbacks
    with pytest.raises(ValueError, match="segmental"):
        window(head_arch=dict(rise_mm=601))
    with pytest.raises(ValueError, match="segmental"):
        window(head_arch=dict(rise_mm=600, extension_mm=60))


@pytest.mark.parametrize(
    "arch, message",
    [
        (dict(height_mm=500, rise_mm=400), "head arch extends above wall"),
        (dict(depth_mm=400), "head arch is deeper than its host"),
        (dict(extension_mm=900), "head arch extends past wall end"),
    ],
)
def test_head_arch_must_stay_within_its_wall(project_data, arch, message):
    project_data["elements"][1].update(offset_mm=800, head_arch=arch)
    with pytest.raises(ValueError, match=message):
        Project.model_validate(project_data)


def test_head_arch_must_clear_other_openings(project_data):
    wall, opening = project_data["elements"]
    opening.update(sill_mm=600, height_mm=1500, head_arch=dict(height_mm=228))
    above = {**opening, "id": "vent", "sill_mm": 2200, "height_mm": 500, "head_arch": None}
    project_data["elements"].append(above)
    with pytest.raises(ValueError, match="head arch of window overlaps vent"):
        Project.model_validate(project_data)
    above["sill_mm"] = 2400
    Project.model_validate(project_data)


def test_head_arch_runs_past_a_wall_end_only_where_another_wall_joins_it(project_data):
    # A flat stik 100 mm past the start of its wall: past a free end it stands in the air.
    project_data["elements"][1].update(offset_mm=100, head_arch=dict(extension_mm=200))
    with pytest.raises(ValueError, match="head arch extends past wall end"):
        Project.model_validate(project_data)
    # A wall whose centre line passes through that end, at the stik's height, takes it: the
    # build trims it there (freecad_native.head_arch_shape), refusing what it cannot carry.
    corner = {**project_data["elements"][0], "id": "corner", "start": [0, -2000], "end": [0, 0]}
    project_data["elements"].append(corner)
    Project.model_validate(project_data)
    corner["end"] = [0, 2000]  # through the end, as a T
    Project.model_validate(project_data)
    # Not a wall 10 mm off the end, nor one a storey up.
    corner.update(start=[-10, -2000], end=[-10, 2000])
    with pytest.raises(ValueError, match="head arch extends past wall end"):
        Project.model_validate(project_data)
    project_data["storeys"].append(
        dict(id="first", name="First", elevation_mm=3000, height_mm=3000)
    )
    corner.update(start=[0, -2000], end=[0, 0], storey="first")
    with pytest.raises(ValueError, match="head arch extends past wall end"):
        Project.model_validate(project_data)


@pytest.mark.parametrize("sill", [False, True])
def test_head_arch_and_sill_roles_follow_the_trailing_solids(sill):
    from tetragon.presentation import solid_material
    from tetragon.render_mesh import material_role

    spec = window(
        display_color="#f3f1ea",
        head_arch=dict(display_color="#8a3b2a"),
        **({"external_sill": {}} if sill else {}),
    ).model_dump()
    count = 7
    arch = count - 2 if sill else count - 1
    assert material_role(spec, arch, count) == "brick"
    # Its bricks stand on end: radial joints (a "stik" pattern), not the wall's courses.
    assert solid_material(spec, arch, count, STYLE) == ("#8a3b2a", "stik")
    if sill:
        assert material_role(spec, count - 1, count) == "stone"
    # Frame and glazing keep their roles, and only they take the window's own colour.
    assert material_role(spec, 0, count) == "joinery"
    assert material_role(spec, 1, count) == "glass"
    assert solid_material(spec, 0, count, STYLE) == ("#f3f1ea", None)
    # Without its own colour the arch takes the facade's brick; a rendered stik has no courses.
    spec["head_arch"].update(display_color=None, material="Rendered stik")
    assert solid_material(spec, arch, count, STYLE) == (STYLE["wall_color"], None)


def test_brick_on_edge_sill_takes_brick_role_colour_and_courses():
    from tetragon.presentation import solid_material
    from tetragon.render_mesh import material_role

    spec = window(
        external_sill=dict(material="Brick on edge (rulleskifte)", display_color="#7d3526")
    ).model_dump()
    assert material_role(spec, 6, 7) == "brick"
    assert solid_material(spec, 6, 7, STYLE) == ("#7d3526", "masonry")
    # Without its own colour a brick sill takes the facade's brick, not the stone grey.
    spec["external_sill"]["display_color"] = None
    assert solid_material(spec, 6, 7, STYLE) == (STYLE["wall_color"], "masonry")


def test_drawings_may_keep_their_own_brick_over_a_render_tint():
    """A lighter house style for drawings: the renders tint the brick to the
    weathered photos, while the elevations stay in the light house brick. With
    element_wall_colors off a drawing's brick walls and arches take its wall_color; joinery,
    plinth and other colours are unchanged. The default keeps the elements' colours."""
    from tetragon.presentation import solid_material

    wall = dict(kind="wall", material="Yellow brick masonry facade", display_color="#8c8270")
    arched = window(display_color="#f3f1ea", head_arch=dict(display_color="#6f604e")).model_dump()
    assert solid_material(wall, 0, 1, STYLE) == ("#8c8270", "masonry")
    assert solid_material(arched, 6, 7, STYLE) == ("#6f604e", "stik")
    house = {**STYLE, "element_wall_colors": False}
    assert solid_material(wall, 0, 1, house) == (STYLE["wall_color"], "masonry")
    assert solid_material(arched, 6, 7, house) == (STYLE["wall_color"], "stik")
    assert solid_material(arched, 0, 7, house) == ("#f3f1ea", None)
    plinth = dict(kind="wall", material="Rendered plinth (sokkel)", display_color="#9a9a94")
    assert solid_material(plinth, 0, 1, house) == ("#9a9a94", None)


def test_brick_plinth_cornice_renders_as_brick():
    from tetragon.render_mesh import material_role

    band = dict(kind="cornice", material="Brick plinth cornice (sokkelgesims)")
    assert material_role(band, 0, 1) == "brick"
    # Other cornices keep their roles.
    assert material_role(dict(kind="cornice", material="Pale rendered cornice"), 0, 1) == "plaster"
    assert material_role(dict(kind="cornice", material="Sandstone"), 0, 1) == "stone"


@pytest.mark.parametrize(
    "arch",
    [
        dict(rise_mm=150, extension_mm=60),
        dict(rise_mm=120, extension_mm=110),  # dk-two-fag-stik's proportions
        dict(rise_mm=400, height_mm=348),
    ],
)
def test_stik_joints_are_radial_odd_and_leave_a_key_brick_at_the_crown(arch):
    from tetragon.opening_layout import head_arch_bricks, head_arch_geometry

    spec = window(head_arch=arch).model_dump()
    shape, bricks = head_arch_geometry(spec), head_arch_bricks(spec)
    (cx, cz), (inner, outer), (start, end) = shape["centre"], shape["radii"], shape["angles"]
    count, joints = bricks["count"], bricks["joints"]
    assert count % 2 == 1 and len(joints) == count - 1
    # Each joint runs along a radius, from the intrados to the extrados.
    angles = []
    for a, b in joints:
        assert math.dist(a, (cx, cz)) == pytest.approx(inner)
        assert math.dist(b, (cx, cz)) == pytest.approx(outer)
        angle = math.atan2(a[1] - cz, a[0] - cx)
        assert math.atan2(b[1] - cz, b[0] - cx) == pytest.approx(angle)
        angles.append(angle)
    # Equal bricks between the end cuts, one brick on end and a joint apart at mid-radius.
    steps = [p - q for p, q in zip([start, *angles], [*angles, end], strict=True)]
    assert steps == pytest.approx([(start - end) / count] * count)
    assert 60 < (inner + outer) / 2 * steps[0] < 72
    # No joint at the crown: the middle (key) brick straddles it, centred.
    left, right = angles[count // 2 - 1], angles[count // 2]
    assert left > math.pi / 2 > right
    assert left - math.pi / 2 == pytest.approx(math.pi / 2 - right)
    # Positions along the arch count bricks from its left end cut; joints are whole numbers.
    along = bricks["along"]
    assert along(cx + inner * math.cos(start), cz + inner * math.sin(start)) == pytest.approx(0)
    assert along(cx, cz + outer) == pytest.approx(count / 2)
    assert [along(*b) for _, b in joints] == pytest.approx(range(1, count))


def test_flat_stik_is_a_soldier_course_with_a_brick_on_the_centre_line():
    from tetragon.opening_layout import head_arch_bricks, head_arch_geometry

    spec = window(head_arch=dict(extension_mm=110)).model_dump()
    x0, x1, z0, z1 = head_arch_geometry(spec)["bounds"]
    bricks = head_arch_bricks(spec)
    count, joints = bricks["count"], bricks["joints"]
    assert count % 2 == 1 and len(joints) == count - 1
    # Upright joints over the band's full height.
    assert all(a[0] == b[0] and (a[1], b[1]) == (z0, z1) for a, b in joints)
    xs = [x0, *(a[0] for a, _ in joints), x1]
    steps = [q - p for p, q in zip(xs, xs[1:], strict=False)]
    assert steps == pytest.approx([(x1 - x0) / count] * count) and 60 < steps[0] < 72
    # The opening's centre line (1000 + 1200 / 2) runs through the middle brick.
    assert xs[count // 2] < 1600 < xs[count // 2 + 1]
    assert 1600 - xs[count // 2] == pytest.approx(xs[count // 2 + 1] - 1600)
    assert bricks["along"](1600, z0) == pytest.approx(count / 2)
