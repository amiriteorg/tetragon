"""Balcony dimensions derived from current parametric geometry, including rail access gaps."""

import hashlib
import math


def attachment_checks(project, hosts):
    """Explicit rear-frame contact checks; point contact alone is insufficient.

    Hosts map balcony IDs to the supporting wall IDs. The caller identifies the
    real facade, including a lower-storey wall at a thickness transition. Contact
    does not establish adequate fixings, load capacity or waterproofing.
    """
    specs = {e["id"]: e for e in project["elements"]}
    checks = {"coverage": [], "pairs": []}
    for id, walls in hosts.items():
        balcony = specs.get(id)
        if not balcony or balcony["kind"] != "balcony" or not walls:
            raise ValueError("Attachment checks require a balcony and explicit wall hosts")
        if any(w not in specs or specs[w]["kind"] != "wall" for w in walls):
            raise ValueError("Attachment hosts must be existing walls")
        front, _ = axes(balcony)
        axis = front[0]
        checks["coverage"].append(
            dict(
                id=id + "-rear-contact",
                source=id,
                targets=list(walls),
                axis=axis,
                position_mm=balcony["origin"][0 if axis == "x" else 1],
                max_uncovered_mm2=1,
            )
        )
        checks["pairs"].extend(dict(a=id, b=w, max_gap_mm=0.01, max_overlap_mm3=1) for w in walls)
    return checks


def fixing_conflicts(project, margin_mm=100):
    """Notes on rod and bracket wall plates (render_mesh.balcony_fixings) that land on or within
    margin_mm of a window, door or its head arch, or that no wall face backs completely; and on
    ends left without a rod or bracket because they are splayed. Empty when all is clear.

    Plates are matched to any wall, on any storey, whose face they lie on. Only the plates are
    checked: a rod passing in front of an opening is not a clash.
    """
    from tetragon.opening_layout import head_arch_geometry
    from tetragon.render_mesh import balcony_fixings

    levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
    walls = [e for e in project["elements"] if e["kind"] == "wall"]
    openings = {}
    for e in project["elements"]:
        if e["kind"] in ("window", "door"):
            openings.setdefault(e["host"], []).append(e)
    notes = []
    for b in project["elements"]:
        if b["kind"] != "balcony" or b.get("mounting", "none") in ("none", "cantilever"):
            continue
        method = "tension-rod" if b["mounting"].endswith("tension_rod") else "bracket"
        for side in ("left", "right"):
            if b.get(side + "_railing", True) and b.get(side + "_splay_mm", 0):
                notes.append(f"{b['id']}: no {method} at the splayed {side} end")
        angle = math.radians(b["rotation_deg"])
        c, s = math.cos(angle), math.sin(angle)
        base = levels[b["storey"]] + b["base_mm"]
        for fixing in balcony_fixings(b):
            x0, x1, _, _, z0, z1 = fixing["wall_plate"]
            ends = [(b["origin"][0] + c * x, b["origin"][1] + s * x) for x in (x0, x1)]
            z0, z1 = base + z0, base + z1
            label = f"{b['id']}: {fixing['side']} {method} wall plate"
            backed, near = 0.0, []
            for wall in walls:
                (sx, sy), (ex, ey) = wall["start"], wall["end"]
                length = math.dist(wall["start"], wall["end"])
                ux, uy = (ex - sx) / length, (ey - sy) / length
                offsets = [(px - sx) * -uy + (py - sy) * ux for px, py in ends]
                if any(abs(abs(d) - wall["thickness_mm"] / 2) > 1 for d in offsets):
                    continue  # not on this wall's face
                along = sorted((px - sx) * ux + (py - sy) * uy for px, py in ends)
                bottom = levels[wall["storey"]] + wall["base_mm"]
                a0, a1 = max(along[0], 0), min(along[1], length)
                h0, h1 = max(z0, bottom), min(z1, bottom + wall["height_mm"])
                if a1 <= a0 or h1 <= h0:
                    continue
                backed += (a1 - a0) * (h1 - h0)
                for opening in openings.get(wall["id"], []):
                    boxes = [
                        (
                            opening["offset_mm"],
                            opening["offset_mm"] + opening["width_mm"],
                            opening["sill_mm"],
                            opening["sill_mm"] + opening["height_mm"],
                        )
                    ]
                    if opening.get("head_arch"):
                        boxes.append(head_arch_geometry(opening)["bounds"])
                    if any(
                        along[0] - margin_mm < o1
                        and o0 < along[1] + margin_mm
                        and z0 - margin_mm < bottom + q1
                        and bottom + q0 < z1 + margin_mm
                        for o0, o1, q0, q1 in boxes
                    ):
                        near.append(opening["id"])
            notes += [f"{label} lies within {margin_mm:g} mm of {id}" for id in near]
            if backed < (x1 - x0) * (z1 - z0) - 1:
                notes.append(f"{label} is not fully backed by a wall face")
    return notes


def product_notes(spec):
    """Detail-sheet lines for the balcony product detail; none for a balcony without it."""
    from tetragon.render_mesh import balcony_fixings, railing_members, screen_sides

    lines = []
    concrete = spec.get("construction", "steel") == "concrete"
    if spec.get("frame_profile") == "upe160" or concrete:
        m = railing_members(spec)
        shape, width, depth = m["baluster"]
        balusters = {"round": f"Ø{width:g}", "square": f"{width:g} × {depth:g}"}.get(
            shape, f"{width:g} × {depth:g}"
        )
        flats = f"{m['top'][0]:g} × {m['top'][1]:g} fladjern"
        flats = f"to {flats}" if m["bottom"] else f"ét {flats}"
        posts = f"stolper {m['post']:g} × {m['post']:g}" if m["post"] else "ingen stolper"
        lines.append(f"Værnopbygning: {balusters} balustre, {flats}, {posts}")
        if concrete:
            lines.append(f"Værn: {spec['material']}, stående på pladen")
    method = spec.get("mounting", "none")
    if method == "cantilever":
        lines.append("Ophæng: indspænding i murværk (skjult)")
    elif method != "none":
        ends = " og ".join(
            {"left": "venstre", "right": "højre"}[f["side"]] for f in balcony_fixings(spec)
        )
        if method.endswith("tension_rod"):
            rise = balcony_fixings(spec)[0]["rod"][1][2] if ends else 0
            kind = "lang" if method.startswith("long") else "kort"
            lines.append(
                f"Ophæng: {kind} trækstang Ø20, {ends} ende, vægplade ved {rise:g} mm over dæk (forudsat)"
            )
        else:
            lines.append(f"Ophæng: hyldeknægt under {ends} ende (forudsat)")
    sides = screen_sides(spec)
    if sides:
        named = " og ".join({"left": "venstre", "right": "højre"}[s] for s in sides)
        lines.append(
            f"Indbliksværn: 10 mm glas uden for værnet, {named} side, fuld dybde, top {spec['screen_height_mm']:g} mm over dæk"
        )
    return lines


def axes(spec):
    angle = math.radians(spec["rotation_deg"])
    c, s = math.cos(angle), math.sin(angle)
    if min(abs(c), abs(s)) > 1e-6:
        raise ValueError("Balcony orthographic details currently require a cardinal rotation")
    front = ("x", round(-s)) if abs(s) > 0.5 else ("y", round(c))
    side = ("x", round(c)) if abs(c) > 0.5 else ("y", round(s))
    from tetragon.render_mesh import screen_sides

    if screen_sides(spec) == ["right"]:
        # The side view looks at the right end; a privacy screen there would hide the railing.
        side = (side[0], -side[1])
    return front, side


def detail_views(project, balcony_id, scale=20):
    from tetragon.models import Balcony

    if isinstance(scale, bool) or not isinstance(scale, int) or not 10 <= scale <= 100:
        raise ValueError("Balcony detail scale must be an integer from 10 to 100")
    balcony = next((e for e in project.elements if e.id == balcony_id), None)
    if not isinstance(balcony, Balcony):
        raise ValueError("Unknown balcony ID")
    front, side = axes(balcony.model_dump())
    storey = next(s for s in project.storeys if s.id == balcony.storey)
    # Preserve short IDs; disambiguate long names without exceeding the public ID limit.
    token = (
        balcony_id
        if len(balcony_id) <= 54
        else balcony_id[:43] + "_" + hashlib.sha256(balcony_id.encode()).hexdigest()[:10]
    )
    prefix = "bal_" + token
    used_numbers = {d.sheet_number for d in project.drawings}
    index = 1
    while any(f"B-{base + index:03}" in used_numbers for base in (100, 200, 300)):
        index += 1
    common = dict(
        detail="architectural",
        paper="A3",
        scale=scale,
        presentation={},
        element_ids=[balcony_id],
        show_rooms=False,
        show_balcony_dimensions=True,
        status="Projekteret detalje - mål i mm / samlinger og statik skal projekteres",
    )
    views = [
        {
            **common,
            "id": prefix + "_plan",
            "title": "Altan - plan og adgang",
            "sheet_number": f"B-{100 + index:03}",
            "kind": "plan",
            "axis": "z",
            "position_mm": storey.elevation_mm + balcony.base_mm + balcony.railing_height_mm / 2,
        },
        {
            **common,
            "id": prefix + "_front",
            "title": "Altan - front og værn",
            "sheet_number": f"B-{200 + index:03}",
            "kind": "elevation",
            "axis": front[0],
            "direction": front[1],
        },
        {
            **common,
            "id": prefix + "_side",
            "title": "Altan - side og opbygning",
            "sheet_number": f"B-{300 + index:03}",
            "kind": "elevation",
            "axis": side[0],
            "direction": side[1],
        },
    ]
    if balcony.soffit_mm:
        from tetragon.render_mesh import balcony_fixings, deck_extents, screen_panels

        # 1:10 shows the plate best, but sections are not cropped: rods, brackets and screens
        # taller than about 1.7 m (an A3 sheet's drawing height) need 1:20.
        dump = balcony.model_dump()
        boxes = [f["wall_plate"] for f in balcony_fixings(dump)]
        boxes += [p["glass"] for p in screen_panels(dump)]
        top = max([balcony.railing_height_mm] + [b[5] for b in boxes])
        bottom = min([-balcony.frame_height_mm] + [b[4] for b in boxes])
        angle = math.radians(balcony.rotation_deg)
        centre = [
            balcony.origin[0]
            + math.cos(angle) * balcony.width_mm / 2
            - math.sin(angle) * balcony.projection_mm / 2,
            balcony.origin[1]
            + math.sin(angle) * balcony.width_mm / 2
            + math.cos(angle) * balcony.projection_mm / 2,
        ]
        if balcony.outline:  # its deck need not start at its origin
            x0, x1, y0, y1 = deck_extents(dump)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            centre = [
                balcony.origin[0] + math.cos(angle) * cx - math.sin(angle) * cy,
                balcony.origin[1] + math.sin(angle) * cx + math.cos(angle) * cy,
            ]
        views.append(
            {
                **common,
                "id": prefix + "_soffit",
                "title": "Altan - snit og iBOND-underbeklædning",
                "sheet_number": f"B-{400 + index:03}",
                "kind": "section",
                "axis": side[0],
                "direction": side[1],
                "position_mm": centre[0 if side[0] == "x" else 1],
                "scale": 10 if top - bottom <= 1700 else 20,
                "show_balcony_dimensions": False,
                "annotations": [
                    {
                        "id": prefix + "_soffit_note" + str(i),
                        "kind": "note",
                        "space": "paper",
                        "points": [[18, 43 + i * 6, 0]],
                        "text": text,
                        "evidence": balcony.evidence.model_dump(mode="json"),
                    }
                    for i, text in enumerate(
                        [
                            f"Underbeklædning: {balcony.soffit_mm:g} mm hvid iBOND. Forkantens underside flugter rammebund.",
                            f"Fald mod front: {balcony.soffit_fall_percent:g}% (foreløbigt projektvalg). Mål er ikke forstørret.",
                            f"Rammehøjde: {balcony.frame_height_mm:g} mm. Profil, bæringer, fastgørelser og afvanding skal detailprojekteres.",
                        ]
                    )
                ],
            }
        )
    return views


def dimension_annotations(spec, elevation, drawing, detailed=False, *, depth_side="right"):
    if depth_side not in ("left", "right"):
        raise ValueError("Depth dimension side must be left or right")
    try:
        front, side = axes(spec)
    except ValueError:
        if drawing["kind"] != "plan":
            return []  # Oblique projections must not be labelled as true orthographic lengths.
        # A plan shows horizontal edges in true length at any angle (e.g. a street running 1.6 deg
        # off square): the nearest cardinal balcony's dimensions, turned back about its origin.
        square = round(spec["rotation_deg"] / 90) * 90
        turn = math.radians(spec["rotation_deg"] - square)
        c, s = math.cos(turn), math.sin(turn)
        ox, oy = spec["origin"][0], spec["origin"][1]
        output = dimension_annotations(
            {**spec, "rotation_deg": square}, elevation, drawing, detailed, depth_side=depth_side
        )
        for a in output:
            a["points"] = [
                [ox + c * (x - ox) - s * (y - oy), oy + s * (x - ox) + c * (y - oy), *rest]
                for x, y, *rest in a["points"]
            ]
        return output
    angle = math.radians(spec["rotation_deg"])
    c, s = math.cos(angle), math.sin(angle)
    w, p, h = spec["width_mm"], spec["projection_mm"], spec["railing_height_mm"]
    # A splayed side widens the front edge beyond the rear edge (0..w).
    x0, x1 = -spec.get("left_splay_mm", 0), w + spec.get("right_splay_mm", 0)
    side_x, y0, ends = 0, 0, None
    if spec.get("outline"):
        from tetragon.render_mesh import balcony_outline, deck_extents

        # An outline balcony: its width is its extent along local x, on its front line (its
        # furthest y), and its depth the edge that ends its railing at a wall on the chosen side.
        x0, x1, y0, p = deck_extents(spec)
        side_x = x0
        points, labels = balcony_outline(spec)
        labels = labels + ["wall"]
        count = len(points)
        ends = []  # (wall end, free end, outward unit normal), the outline being clockwise
        for j in range(count):
            a, b = points[j], points[(j + 1) % count]
            if labels[j] == "wall" or "wall" not in (labels[j - 1], labels[(j + 1) % count]):
                continue
            length = math.dist(a, b)
            out = (-(b[1] - a[1]) / length, (b[0] - a[0]) / length)
            ends.append((a, b, out) if labels[j - 1] == "wall" else (b, a, out))
    z = elevation + spec["base_mm"]
    proof = spec["evidence"]
    prefix = spec["id"]
    output = []

    def point(x, y, dz=0):
        return [spec["origin"][0] + c * x - s * y, spec["origin"][1] + s * x + c * y, z + dz]

    def projected(pt):
        if drawing["axis"] == "z":
            return pt[0], -pt[1]
        return (
            (drawing["direction"] * pt[1], -pt[2])
            if drawing["axis"] == "x"
            else (-drawing["direction"] * pt[0], -pt[2])
        )

    def dim(name, a, b, distance=10, outward="below", label="auto"):
        aa, bb = projected(a), projected(b)
        dx, dy = bb[0] - aa[0], bb[1] - aa[1]
        if outward in ("below", "above"):
            offset = distance * (1 if dx > 0 else -1) * (1 if outward == "below" else -1)
        else:
            offset = distance * (1 if dy < 0 else -1) * (1 if outward == "right" else -1)
        output.append(
            dict(
                id=prefix + "_" + name,
                kind="dimension",
                approximate=True,
                text="",
                space="model",
                points=[a, b],
                offset_mm=[0, offset],
                rotation_deg=0,
                font_mm=2.5,
                evidence=proof,
                label_position=label,
            )
        )

    plan = drawing["kind"] == "plan"
    is_front = drawing["kind"] == "elevation" and (drawing["axis"], drawing["direction"]) == front
    is_side = drawing["kind"] == "elevation" and (drawing["axis"], drawing["direction"]) == side
    if plan:
        # Width measures the front frame edge and depth a side edge; both sit a short
        # paper distance outside the balcony, whichever way a cardinal rotation faces it.
        def away(vector):
            x, y = vector
            if abs(y) > abs(x):
                return "below" if y > 0 else "above"
            return "right" if x > 0 else "left"

        # On a facade up and down the plan, "right" is the lower end, "left" the upper.
        if abs(c) > 0.5:
            x = x1 if (c > 0) == (depth_side == "right") else x0
        else:
            x = x1 if (-s > 0) == (depth_side == "right") else x0
        side = (c, -s) if x == x1 else (-c, s)
        # A width's label stays centred on it; a depth too short for its label stands beside
        # it (user, 2026-11-24: the labels "ligner et rod").
        dim("width", point(x0, p), point(x1, p), 16 if detailed else 5, away((-s, -c)), "centre")
        if ends:
            # The end on the chosen side, measured along its edge from the wall, outside it.
            (wx, wy), (fx, fy), (nx, ny) = (max if x == x1 else min)(
                ends, key=lambda e: e[0][0] + e[1][0]
            )
            out = (c * nx - s * ny, -(s * nx + c * ny))  # on paper, y down
            dim("depth", point(wx, wy), point(fx, fy), 16 if detailed else 5, away(out), "beside")
        else:
            dim("depth", point(x, 0), point(x, p), 16 if detailed else 5, away(side), "beside")
    elif is_front:
        # Whole-facade chains stay immediately below the balcony, clear of the
        # next storey's opening heads. Projection is dimensioned in plan/side.
        dim(
            "width",
            point(x0, p, -spec["frame_height_mm"]),
            point(x1, p, -spec["frame_height_mm"]),
            10 if detailed else 4,
        )
    elif not (is_side and detailed):
        return []
    if detailed and not plan:
        if is_side:
            dim(
                "projection",
                point(side_x, y0, -spec["frame_height_mm"]),
                point(side_x, p, -spec["frame_height_mm"]),
            )
            corners = [point(side_x, y0), point(side_x, p)]
        else:
            corners = [point(x0, p), point(x1, p)]
        endpoint = max(corners, key=lambda pt: projected(pt)[0])
        dim("guard", endpoint, [endpoint[0], endpoint[1], z + h], 12, "right")
        dim("frame", [endpoint[0], endpoint[1], z - spec["frame_height_mm"]], endpoint, 24, "right")
    if detailed:
        for i, gap in enumerate(spec.get("railing_openings", [])):
            if gap["edge"] == "front" and (plan or is_front):
                half_post = 0 if spec.get("continuous_railing") else 20
                a = 20 + gap["offset_mm"] + half_post
                b = 20 + gap["offset_mm"] + gap["width_mm"] - half_post
                # Keep plan dimensions outside the decking. The front can lie on any
                # paper edge after a cardinal rotation.
                outward = "above"
                if plan:
                    outward = (
                        ("below" if c < 0 else "above")
                        if abs(c) > 0.5
                        else ("right" if s < 0 else "left")
                    )
                dim("access_" + str(i), point(a, p, h), point(b, p, h), 7, outward)
        # Paper callouts are separated from the dimension chains.
        for i, text in enumerate(
            (
                [
                    f"Plade: {spec['frame_height_mm']:.0f} mm {spec['deck_material']} (ingen ramme eller brædder)"
                ]
                if spec.get("construction", "steel") == "concrete"
                else [
                    f"Dæk: {spec['deck_mm']:.0f} mm {spec['deck_material']}"
                    + (
                        f" / Underbeklædning: {spec['soffit_mm']:g} mm hvid iBOND, fald {spec['soffit_fall_percent']:g}% mod front (foreløbigt), forkant flugt rammebund"
                        if spec.get("soffit_mm")
                        else ""
                    ),
                    (
                        "Ramme: UPE 160 (160 × 70, krop 5,5 / flanger 9,5 / r 12 mm), geringet; dæk nedsænket, inderste bræt tilpasset murværket"
                        if spec.get("frame_profile") == "upe160"
                        else f"Ramme: {spec['frame_height_mm']:.0f} × {spec['frame_width_mm']:.0f} / stål {spec['steel_mm']:.0f} mm"
                    ),
                ]
            )
            + [
                f"Værn: {h:.0f} mm / maksimal fri balusterafstand {spec['max_clear_gap_mm']:.0f} mm"
                + (
                    f" / Håndliste: {spec['handrail_width_mm']:g} × {spec['handrail_height_mm']:g} mm {spec['deck_material']}"
                    if spec.get("handrail_width_mm")
                    else ""
                ),
                *product_notes(spec),
            ]
        ):
            output.append(
                dict(
                    id=prefix + "_spec_" + str(i),
                    kind="note",
                    text=text,
                    space="paper",
                    points=[[18, 43 + i * 6, 0]],
                    offset_mm=[0, 0],
                    rotation_deg=0,
                    font_mm=2.5,
                    evidence=proof,
                )
            )
    return output
