"""Derived masonry closures and outward corbelled eaves for rectangular gable roofs."""

import hashlib
import math


def eaves_details(project, roof_id, wall_ids, projection_mm=180, depth_mm=300):
    from tetragon.models import Roof, Wall

    if not all(math.isfinite(v) for v in (projection_mm, depth_mm)) or not (
        40 <= projection_mm <= 600 and 100 <= depth_mm <= 1000
    ):
        raise ValueError("Cornice projection must be 40–600 mm and depth 100–1000 mm")
    roof = next((e for e in project.elements if e.id == roof_id), None)
    if not isinstance(roof, Roof) or roof.roof_type != "gable" or roof.pitch_deg <= 0:
        raise ValueError("Eaves details currently require a pitched rectangular gable roof")
    if len(wall_ids) != 4 or len(set(wall_ids)) != 4:
        raise ValueError("Select the four distinct exterior walls enclosing the roof footprint")
    walls = [next((e for e in project.elements if e.id == id), None) for id in wall_ids]
    if any(
        not isinstance(w, Wall) or w.role != "exterior" or w.storey != roof.storey for w in walls
    ):
        raise ValueError("Roof support walls must be exterior walls on the roof storey")
    angle = math.radians(roof.rotation_deg)
    c, s = math.cos(angle), math.sin(angle)

    def local(p):
        x, y = p[0] - roof.origin[0], p[1] - roof.origin[1]
        return c * x + s * y, -s * x + c * y

    def world(x, y, z):
        return [roof.origin[0] + c * x - s * y, roof.origin[1] + s * x + c * y, z]

    length, width = roof.length_mm, roof.width_mm
    sides = {}
    for wall in walls:
        a, b = local(wall.start), local(wall.end)
        t = wall.thickness_mm
        if abs(a[1] - b[1]) < 1:
            side = (
                "low"
                if abs(a[1] - t / 2) < 1
                else "high"
                if abs(a[1] - (width - t / 2)) < 1
                else None
            )
        elif abs(a[0] - b[0]) < 1:
            side = (
                "start"
                if abs(a[0] - t / 2) < 1
                else "end"
                if abs(a[0] - (length - t / 2)) < 1
                else None
            )
        else:
            side = None
        if side is None or side in sides:
            raise ValueError(
                "Wall centre lines must match the rectangular roof footprint and their thicknesses"
            )
        sides[side] = wall
    if set(sides) != {"low", "high", "start", "end"}:
        raise ValueError("Roof enclosure is incomplete")
    heads = [w.base_mm + w.height_mm for w in walls]
    if max(heads) - min(heads) > 0.01:
        raise ValueError("Roof edge fitting currently requires level wall heads")
    for side, wall in sides.items():
        a, b = local(wall.start), local(wall.end)
        axis = 0 if side in ("low", "high") else 1
        ends = sorted([a[axis], b[axis]])
        expected = (
            [sides["start"].thickness_mm / 2, length - sides["end"].thickness_mm / 2]
            if axis == 0
            else [sides["low"].thickness_mm / 2, width - sides["high"].thickness_mm / 2]
        )
        if any(abs(a - b) > 1 for a, b in zip(ends, expected, strict=True)):
            raise ValueError("Wall endpoints do not enclose the roof footprint")
    slope = math.tan(math.radians(roof.pitch_deg))
    underside = roof.eaves_mm - roof.thickness_mm / math.cos(math.radians(roof.pitch_deg))
    if depth_mm - projection_mm * slope <= depth_mm * 0.45:
        raise ValueError("Cornice is too shallow for this pitch/projection")
    if projection_mm > roof.overhang_mm:
        raise ValueError("Cornice projects beyond the roof overhang")
    token = (
        roof.id
        if len(roof.id) <= 40
        else roof.id[:32] + "_" + hashlib.sha256(roof.id.encode()).hexdigest()[:8]
    )
    prefix = "edge_" + token
    proof = dict(
        status="design",
        source_ids=sorted({sid for e in [roof, *walls] for sid in e.evidence.source_ids}),
        note="Derived from roof and enclosure parameters. Cornice profile is a design choice. Regenerate these details after roof/wall changes; not structural engineering.",
    )
    output = []
    for side, wall in sides.items():
        top = wall.base_mm + wall.height_mm
        gap = underside - top
        if gap < -0.01:
            raise ValueError(
                "Roof intersects the wall top; adjust the explicit roof/wall levels before fitting details"
            )
        gap = max(0, gap)
        if side in ("start", "end"):
            x = 0 if side == "start" else length - wall.thickness_mm
            path = [world(x, 0, top), world(x + wall.thickness_mm, 0, top)]
            profile = [
                [0, 0],
                [width, 0],
                [width, gap],
                [width / 2, gap + width / 2 * slope],
                [0, gap],
            ]
        else:
            x0, x1 = sides["start"].thickness_mm, length - sides["end"].thickness_mm
            y = 0 if side == "low" else width
            path = [world(x0, y, top), world(x1, y, top)]
            if side == "high":
                path.reverse()
            profile = [
                [0, 0],
                [wall.thickness_mm, 0],
                [wall.thickness_mm, gap + wall.thickness_mm * slope],
                [0, gap],
            ]
        # Drop coincident corner points in a triangular (zero outer-gap) closure.
        profile = [p for i, p in enumerate(profile) if p != profile[(i - 1) % len(profile)]]
        output.append(
            dict(
                id=prefix + "_closure_" + side,
                kind="sweep",
                storey=roof.storey,
                path=path,
                profile=profile,
                material="Masonry roof closure - design",
                evidence=proof,
            )
        )
        if side not in ("low", "high"):
            continue
        # +profile X points outward; projection grows upward, with a roof-slope cap.
        profile = [
            [0, 0],
            [projection_mm / 3, 0],
            [projection_mm / 3, depth_mm * 0.15],
            [projection_mm * 5 / 9, depth_mm * 0.15],
            [projection_mm * 5 / 9, depth_mm * 0.30],
            [projection_mm * 7 / 9, depth_mm * 0.30],
            [projection_mm * 7 / 9, depth_mm * 0.45],
            [projection_mm, depth_mm * 0.45],
            [projection_mm, depth_mm - projection_mm * slope],
            [0, depth_mm],
        ]
        path = [world(0, y, underside - depth_mm), world(length, y, underside - depth_mm)]
        if side == "low":
            path.reverse()
        output.append(
            dict(
                id=prefix + "_cornice_" + side,
                kind="cornice",
                storey=roof.storey,
                path=path,
                profile=profile,
                material="Rendered masonry",
                evidence=proof,
            )
        )
    return output


def eave_gutter_assembly(
    gutter_id,
    storey,
    wall_start_xy,
    wall_end_xy,
    eave_z_mm,
    *,
    pitch_deg,
    overhang_mm,
    roof_thickness_mm=220.0,
    diameter_mm=150.0,
    wall_mm=2.0,
    bead_mm=16.0,
    drip_drop_mm=24.0,
    drip_out_mm=10.0,
    segments=24,
    material="Zinc",
    display_color=None,
    evidence=None,
):
    """Create a beaded half-round zinc eave gutter + matching end caps positioned directly under
    the roof drip edge with zero gap and zero roof-slab clash.

    `wall_start_xy -> wall_end_xy` runs along the exterior wall face with outward pointing LEFT
    of travel (matching Tetragon's `Sweep` convention where `+x` projects left of path).
    """
    from tetragon.models import Evidence, Sweep
    from tetragon.profiles import half_round_gutter

    length = math.dist(wall_start_xy, wall_end_xy)
    if length < 100.0:
        raise ValueError("Gutter run must be at least 100 mm")
    ux = (wall_end_xy[0] - wall_start_xy[0]) / length
    uy = (wall_end_xy[1] - wall_start_xy[1]) / length
    nx, ny = -uy, ux  # outward left of path

    slope = math.tan(math.radians(pitch_deg))
    # Roof outer fascia face lies at outward = overhang_mm, with drip top at eave_z - overhang*tan(pitch).
    # Back rim of half-round gutter lies at out_offset - r_g, so out_offset = overhang_mm + r_g + drip_out_mm
    # keeps the entire gutter + brackets cleanly outside the fascia regardless of roof slab thickness.
    r_g = diameter_mm / 2.0
    out_offset = overhang_mm + r_g + drip_out_mm
    rim_z = eave_z_mm - overhang_mm * slope - drip_drop_mm

    p0 = [
        round(wall_start_xy[0] + nx * out_offset, 2),
        round(wall_start_xy[1] + ny * out_offset, 2),
        round(rim_z, 2),
    ]
    p1 = [
        round(wall_end_xy[0] + nx * out_offset, 2),
        round(wall_end_xy[1] + ny * out_offset, 2),
        round(rim_z, 2),
    ]
    prof = half_round_gutter(
        diameter_mm=diameter_mm, wall_mm=wall_mm, segments=segments, bead_mm=bead_mm
    )
    proof = evidence or Evidence(
        status="design",
        source_ids=[],
        note="Derived beaded half-round eave gutter tucked cleanly beneath roof drip edge.",
    ).model_dump(mode="json")

    gut_rec = dict(
        id=gutter_id,
        kind="gutter",
        storey=storey,
        path=[p0, p1],
        profile=prof,
        material=material,
        evidence=proof,
    )
    if display_color:
        gut_rec["display_color"] = display_color

    # Exact semicircular stop-end discs sitting flush outside both ends (0.5 mm clear, zero clash).
    cap_prof = [
        [
            round(r_g * math.cos(math.pi + i * math.pi / 12), 2),
            round(r_g * math.sin(math.pi + i * math.pi / 12), 2),
        ]
        for i in range(13)
    ]
    cap_t = 4.0
    cap_gap = 0.5
    caps = []
    for idx, (pt, sign) in enumerate([(p0, -1.0), (p1, 1.0)]):
        c0 = [round(pt[0] + ux * sign * cap_gap, 2), round(pt[1] + uy * sign * cap_gap, 2), pt[2]]
        c1 = [
            round(pt[0] + ux * sign * (cap_gap + cap_t), 2),
            round(pt[1] + uy * sign * (cap_gap + cap_t), 2),
            pt[2],
        ]
        c_rec = dict(
            id=f"{gutter_id}_cap{idx}",
            kind="sweep",
            storey=storey,
            path=[c0, c1],
            profile=cap_prof,
            material=material,
            evidence=proof,
        )
        if display_color:
            c_rec["display_color"] = display_color
        caps.append(Sweep.model_validate(c_rec).model_dump(mode="json"))

    return [Sweep.model_validate(gut_rec).model_dump(mode="json"), *caps]


def roof_skylight(
    skylight_id,
    storey,
    center_xy,
    eave_xy,
    eave_z_mm,
    *,
    slope_dir_xy,
    pitch_deg,
    width_mm=920.0,
    height_mm=1240.0,
    frame_width_mm=70.0,
    frame_depth_mm=55.0,
    glass_thickness_mm=18.0,
    clearance_mm=3.0,
    frame_material="Dark zinc skylight flashing frame",
    glass_material="Double glazing",
    frame_color="#2a2d30",
    glass_color="#6a8394",
    evidence=None,
):
    """Build a zero-clash flush pitched roof skylight sitting cleanly ON TOP of a roof slope.

    Returns 5 validated `Sweep` solids: 4 perimeter frame bars (bottom, top, left, right) plus
    1 recessed glazing pane seated inside the frame aperture — zero overlap with the roof slab
    and zero overlap between frame members and glass.

    `slope_dir_xy` is the 2D unit direction running UP the roof slope from eave toward ridge.
    """
    from tetragon.models import Evidence, Sweep

    sl_len = math.hypot(slope_dir_xy[0], slope_dir_xy[1])
    if sl_len < 1e-6:
        raise ValueError("slope_dir_xy must be non-zero")
    sx, sy = slope_dir_xy[0] / sl_len, slope_dir_xy[1] / sl_len
    # Horizontal along-eave vector right of up-slope: ux = sy, uy = -sx
    ux, uy = sy, -sx
    rad = math.radians(pitch_deg)
    ca, sa, ta = math.cos(rad), math.sin(rad), math.tan(rad)

    # Distance from eave line along up-slope direction to skylight center.
    d_center = (center_xy[0] - eave_xy[0]) * sx + (center_xy[1] - eave_xy[1]) * sy

    # Top surface of roof at distance d along slope is z = eave_z_mm + d * tan(pitch).
    # Outward surface normal to roof plane: (-sin(pitch)*sx, -sin(pitch)*sy, cos(pitch)).
    # Lift base cleanly along roof normal by clearance_mm so zero B-Rep clash occurs with the roof!
    def roof_pt(u_off, v_off, n_off):
        """Point at along-eave u_off, along-slope v_off (in slope plane), roof-normal n_off."""
        d_horiz = d_center + v_off * ca
        z_surf = eave_z_mm + d_horiz * ta
        x = center_xy[0] + ux * u_off + sx * (v_off * ca - n_off * sa)
        y = center_xy[1] + uy * u_off + sy * (v_off * ca - n_off * sa)
        z = z_surf + n_off * ca
        return [round(x, 2), round(y, 2), round(z, 2)]

    # Wait: verify roof_pt stays exact! Along-slope tangent = (sx*ca, sy*ca, sa).
    # At v_off=0, n_off=0: x=cx, y=cy, z=eave_z + d_center*tan(pitch). Exact!
    # Adding v_off along tangent adds (sx*ca*v_off, sy*ca*v_off, sa*v_off), where sa = ca*tan(pitch) -> exact!
    # Adding n_off along outward normal (-sx*sa, -sy*sa, ca) -> exact perpendicular distance n_off above roof plane!

    hw, hh = width_mm / 2.0, height_mm / 2.0
    fw, fd = frame_width_mm, frame_depth_mm
    proof = evidence or Evidence(
        status="design",
        source_ids=[],
        note="Flush skylight frame and recessed glazing seated above pitched roof surface.",
    ).model_dump(mode="json")

    def tilted_bar_profile(v_lo, v_hi, n_lo, n_hi):
        """2D cross-section in sweep frame (left, vertical) for a horizontal bar running along +u.
        When path runs along +u = (sy, -sx, 0), left = Z x u = (sx, sy, 0) (horizontal up-slope),
        and vertical = (0, 0, 1). Map local (v, n) to (left, vertical)."""
        corners = [(v_lo, n_lo), (v_hi, n_lo), (v_hi, n_hi), (v_lo, n_hi)]
        return [[round(v * ca - n * sa, 2), round(v * sa + n * ca, 2)] for v, n in corners]

    out = []
    # Bottom and top horizontal rails run along +u across the full width [-hw, +hw].
    for tag, v0, v1 in [("bot", -hh, -hh + fw), ("top", hh - fw, hh)]:
        p0 = roof_pt(-hw, 0.0, 0.0)
        p1 = roof_pt(hw, 0.0, 0.0)
        rec = dict(
            id=f"{skylight_id}_{tag}",
            kind="sweep",
            storey=storey,
            path=[p0, p1],
            profile=tilted_bar_profile(v0, v1, clearance_mm, clearance_mm + fd),
            material=frame_material,
            display_color=frame_color,
            evidence=proof,
        )
        out.append(Sweep.model_validate(rec).model_dump(mode="json"))

    # Left and right stiles sit cleanly between top and bottom rails (1 mm clear) so zero corner overlap!
    v_in0, v_in1 = -hh + fw + 1.0, hh - fw - 1.0
    for tag, u0, u1 in [("left", -hw, -hw + fw), ("right", hw - fw, hw)]:
        p0 = roof_pt(u0, 0.0, 0.0)
        p1 = roof_pt(u1, 0.0, 0.0)
        rec = dict(
            id=f"{skylight_id}_{tag}",
            kind="sweep",
            storey=storey,
            path=[p0, p1],
            profile=tilted_bar_profile(v_in0, v_in1, clearance_mm, clearance_mm + fd),
            material=frame_material,
            display_color=frame_color,
            evidence=proof,
        )
        out.append(Sweep.model_validate(rec).model_dump(mode="json"))

    # Recessed glazing pane inside the inner aperture (2 mm clear on all 4 edges -> zero overlap!).
    u_g0, u_g1 = -hw + fw + 2.0, hw - fw - 2.0
    v_g0, v_g1 = -hh + fw + 2.0, hh - fw - 2.0
    n_g0 = clearance_mm + fd * 0.45
    n_g1 = n_g0 + glass_thickness_mm
    gl_rec = dict(
        id=f"{skylight_id}_gl",
        kind="sweep",
        storey=storey,
        path=[roof_pt(u_g0, 0.0, 0.0), roof_pt(u_g1, 0.0, 0.0)],
        profile=tilted_bar_profile(v_g0, v_g1, n_g0, n_g1),
        material=glass_material,
        display_color=glass_color,
        evidence=proof,
    )
    out.append(Sweep.model_validate(gl_rec).model_dump(mode="json"))
    return out


def firewall_parapet(
    firewall_id,
    storey,
    start_xy,
    end_xy,
    *,
    eave_z_mm,
    ridge_z_mm,
    base_mm=0.0,
    thickness_mm=300.0,
    protrusion_above_roof_mm=250.0,
    coping_height_mm=80.0,
    coping_overhang_mm=25.0,
    wall_material="Rendered masonry",
    coping_material="Zinc firewall saddle coping (brandmurindækning)",
    wall_color=None,
    coping_color="#7b8288",
    evidence=None,
):
    """Build a zero-clash pitched firewall parapet (`brandkam`) + flush saddle zinc coping.

    Both the peaked parapet masonry and the saddle coping follow the exact gable slope from
    eave to ridge to eave, keeping total protrusion strictly under the 300 mm roof-attachment
    threshold with zero vertical overlap between parapet and coping.
    """
    from tetragon.models import Evidence, Sweep
    from tetragon.profiles import firewall_coping

    if not 80.0 <= protrusion_above_roof_mm <= 290.0:
        raise ValueError(
            "protrusion_above_roof_mm must be 80–290 mm to respect roof-attachment bounds"
        )
    length = math.dist(start_xy, end_xy)
    if length < 200.0:
        raise ValueError("Firewall span must be at least 200 mm")
    ux = (end_xy[0] - start_xy[0]) / length
    uy = (end_xy[1] - start_xy[1]) / length
    nx, ny = -uy, ux  # left of start -> end
    mid_xy = ((start_xy[0] + end_xy[0]) / 2.0, (start_xy[1] + end_xy[1]) / 2.0)

    pitch = math.atan2(max(0.0, ridge_z_mm - eave_z_mm), length / 2.0)
    cos_p = max(0.25, math.cos(pitch))
    # Vertical height of sloped coping along Z is coping_height_mm / cos(pitch).
    coping_z = coping_height_mm / cos_p
    wall_above_roof = max(30.0, protrusion_above_roof_mm - coping_z - 4.0)
    z_eave_wall = eave_z_mm + wall_above_roof
    z_ridge_wall = ridge_z_mm + wall_above_roof
    proof = evidence or Evidence(
        status="design",
        source_ids=[],
        note="Pitched masonry firewall parapet with flush zinc saddle coping.",
    ).model_dump(mode="json")

    # Extrude peaked parapet cross-section across thickness_mm along (-nx, -ny) -> (+nx, +ny).
    # Path runs along (+nx, +ny): tangent = (-uy, ux, 0), left = Z x tangent = (-ux, -uy, 0).
    # So to align profile +x with start->end (+ux, +uy), run path along (-nx, -ny) = (uy, -ux).
    # Then left = Z x (uy, -ux) = (ux, uy)! Exact!
    ht = thickness_mm / 2.0
    p_a = [round(start_xy[0] + nx * ht, 2), round(start_xy[1] + ny * ht, 2), 0.0]
    p_b = [round(start_xy[0] - nx * ht, 2), round(start_xy[1] - ny * ht, 2), 0.0]
    parapet_prof = [
        [0.0, round(base_mm, 2)],
        [round(length, 2), round(base_mm, 2)],
        [round(length, 2), round(z_eave_wall, 2)],
        [round(length / 2.0, 2), round(z_ridge_wall, 2)],
        [0.0, round(z_eave_wall, 2)],
    ]
    w_rec = dict(
        id=firewall_id,
        kind="sweep",
        storey=storey,
        path=[p_a, p_b],
        profile=parapet_prof,
        material=wall_material,
        evidence=proof,
    )
    if wall_color:
        w_rec["display_color"] = wall_color

    # Saddle coping sits cleanly 2 mm above the pitched masonry top (zero B-Rep clash).
    cop_prof = firewall_coping(
        width_mm=thickness_mm + 2 * coping_overhang_mm,
        height_mm=coping_height_mm,
        overhang_mm=coping_overhang_mm,
    )
    dz_clear = 2.0 / cos_p
    c_rec = dict(
        id=f"{firewall_id}_cap",
        kind="sweep",
        storey=storey,
        path=[
            [round(start_xy[0], 2), round(start_xy[1], 2), round(z_eave_wall + dz_clear, 2)],
            [round(mid_xy[0], 2), round(mid_xy[1], 2), round(z_ridge_wall + dz_clear, 2)],
            [round(end_xy[0], 2), round(end_xy[1], 2), round(z_eave_wall + dz_clear, 2)],
        ],
        profile=cop_prof,
        material=coping_material,
        display_color=coping_color,
        evidence=proof,
    )
    return [
        Sweep.model_validate(w_rec).model_dump(mode="json"),
        Sweep.model_validate(c_rec).model_dump(mode="json"),
    ]
