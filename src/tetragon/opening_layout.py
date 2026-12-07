"""Opening-local layouts shared by validation, FreeCAD, drawings and schedules.

Plain Python: FreeCAD's bundled interpreter does not require Pydantic. Dimensions
are mm, x runs along the host wall and z runs up. Ratios divide CLEAR frame bays,
not the outer envelope. Applied bars sit on both glass faces, not inside glass.
"""

import math


def weighted_sizes(total, count, ratios, name):
    # Empty row_ratios historically meant equal bays; retain that v1 contract.
    ratios = ratios or [1] * count
    if len(ratios) != count or any(r <= 0 for r in ratios):
        raise ValueError(f"{name} must have one positive weight per division")
    return [total * r / sum(ratios) for r in ratios]


def window_panes(spec):
    f, m = spec["frame_mm"], spec["mullion_mm"]
    cols, rows = spec["columns"], spec["rows"]
    widths = weighted_sizes(
        spec["width_mm"] - 2 * f - (cols - 1) * m, cols, spec.get("column_ratios"), "column_ratios"
    )
    heights = weighted_sizes(
        spec["height_mm"] - 2 * f - (rows - 1) * m, rows, spec.get("row_ratios"), "row_ratios"
    )
    overrides = {}
    for override in spec.get("pane_overrides", []):
        key = (override["column"], override["row"])
        if key in overrides:
            raise ValueError("Duplicate pane override")
        if not (0 <= key[0] < cols and 0 <= key[1] < rows):
            raise ValueError("Pane override outside the window layout")
        overrides[key] = override.get("glazing_bars")
    return [
        dict(
            column=c,
            row=r,
            x_mm=f + sum(widths[:c]) + c * m,
            z_mm=f + sum(heights[:r]) + r * m,
            width_mm=width,
            height_mm=height,
            glazing_bars=overrides.get((c, r), spec.get("glazing_bars")),
        )
        for c, width in enumerate(widths)
        for r, height in enumerate(heights)
    ]


def door_columns(spec):
    f, leaves = spec["frame_mm"], spec.get("leaves", 1)
    sidelight = spec.get("sidelight_width_mm", 0)
    gap = spec.get("meeting_gap_mm", 0)
    if gap and leaves != 2:
        raise ValueError("A meeting gap requires two leaves")
    widths = weighted_sizes(
        spec["width_mm"] - 2 * f - sidelight - gap, leaves, spec.get("leaf_ratios"), "leaf_ratios"
    )
    left_light = sidelight and spec.get("sidelight_side") == "left"
    x = f + (sidelight if left_light else 0)
    columns = []
    if left_light:
        columns.append(dict(role="sidelight", x_mm=f, width_mm=sidelight))
    for i, width in enumerate(widths):
        right = (leaves == 2 and i == 1) or (leaves == 1 and spec.get("hinge") == "right")
        columns.append(
            dict(role="leaf", leaf=i, x_mm=x, width_mm=width, hinge="right" if right else "left")
        )
        x += width + (gap if i == 0 and leaves == 2 else 0)
    if sidelight and not left_light:
        columns.append(dict(role="sidelight", x_mm=x, width_mm=sidelight))
    return columns


def door_swings(spec, host, steps=18):
    """Each leaf's swing in plan, as sheets and live plan views draw it: (arc points from the
    closed leaf to 90° open, the hinge point), in model x and y. "in" swings to the left of
    the host's start→end (inside: the exterior is local -y)."""
    if spec.get("door_type") == "opening":
        return []  # a cased opening has no leaf to swing
    (x0, y0), (x1, y1) = host["start"], host["end"]
    length = math.dist((x0, y0), (x1, y1))
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    side = 1 if spec.get("swing", "in") == "in" else -1
    recess = spec.get("recess_mm")
    hinge_y = 0 if recess is None else -host["thickness_mm"] / 2 + recess + spec["depth_mm"] / 2

    def plan(along, outward):
        return (x0 + ux * along - uy * outward, y0 + uy * along + ux * outward)

    swings = []
    for column in door_columns(spec):
        if column["role"] != "leaf":
            continue
        width = column["width_mm"]
        right = column["hinge"] == "right"
        hinge = spec["offset_mm"] + column["x_mm"] + (width if right else 0)
        arc = []
        for step in range(steps + 1):
            angle = math.pi / 2 * step / steps
            along = hinge + (-1 if right else 1) * width * math.cos(angle)
            arc.append(plan(along, hinge_y + side * width * math.sin(angle)))
        swings.append((arc, plan(hinge, hinge_y)))
    return swings


def has_bars(pattern):
    return bool(pattern and (pattern.get("vertical") or pattern.get("horizontal")))


def door_transoms(spec):
    """Fixed transom frames meet over the operating leaves' clearance gap."""
    columns = door_columns(spec)
    half_gap = spec.get("meeting_gap_mm", 0) / 2
    for column in columns:
        if column["role"] == "leaf":
            if column["leaf"] == 1:
                column["x_mm"] -= half_gap
            column["width_mm"] += half_gap
        column.pop("hinge", None)
    return columns


def validate_bars(pattern, width, height, glass_depth, frame_depth):
    if not has_bars(pattern):
        return 0
    bar_width, depth = pattern.get("width_mm", 24), pattern.get("depth_mm", 8)
    if glass_depth + 2 * depth > frame_depth:
        raise ValueError("Applied glazing bar depth exceeds its sash/leaf/frame depth")
    count = 0
    for key, length in (("vertical", width), ("horizontal", height)):
        positions = [v * length for v in pattern.get(key, [])]
        if any(b <= a for a, b in zip(positions, positions[1:], strict=False)):
            raise ValueError("Glazing bar positions must be strictly increasing")
        if positions and (
            positions[0] - bar_width / 2 < 1
            or length - positions[-1] - bar_width / 2 < 1
            or any(b - a - bar_width < 1 for a, b in zip(positions, positions[1:], strict=False))
        ):
            raise ValueError("Glazing bars require at least 1 mm edge and spacing clearance")
        count += len(positions)
    return count


def validate_opening_layout(spec):
    """Validate cross-field geometry, including edits made in the native document."""
    count = 0
    if spec["kind"] == "window":
        sash = spec.get("sash_mm", 0)
        for pane in window_panes(spec):
            w, h = pane["width_mm"] - 2 * sash, pane["height_mm"] - 2 * sash
            if min(w, h) <= 0:
                raise ValueError("Sashes leave no glazing")
            count += validate_bars(
                pane["glazing_bars"], w, h, spec["glass_mm"], spec["depth_mm"] - (4 if sash else 0)
            )
    elif spec.get("door_type") == "opening":
        pass  # its frame alone: no leaves to fit (tetragon.models.Door)
    else:
        columns = door_columns(spec)
        main, transom = spec.get("glazing_bars"), spec.get("transom_glazing_bars")
        if spec.get("door_type", "panel") == "panel":
            if has_bars(main) or has_bars(transom):
                raise ValueError("Glazing bars require a glazed door")
            f, n = spec["frame_mm"], spec["panels"]
            if min(c["width_mm"] for c in columns) <= 2 * f or spec["height_mm"] <= (n + 2) * f:
                raise ValueError("Door panels do not fit inside each leaf")
            return
        t, lf = spec.get("transom_height_mm", 0), spec["leaf_frame_mm"]
        if has_bars(transom) and (not t or spec.get("arch_rise_mm")):
            raise ValueError(
                "Transom glazing bars require a rectangular transom, not an arched head"
            )
        for column in columns:
            w = column["width_mm"] - 2 * lf
            h = spec["height_mm"] - spec["frame_mm"] - t - 2 * lf - spec.get("bottom_panel_mm", 0)
            if min(w, h) <= 0:
                raise ValueError("Glazed door leaf framing leaves no glass")
            count += validate_bars(main, w, h, spec["glass_mm"], spec["leaf_mm"])
        if t:
            if t <= 2 * lf:
                raise ValueError("Door transom framing leaves no glass")
            for column in door_transoms(spec):
                count += validate_bars(
                    transom,
                    column["width_mm"] - 2 * lf,
                    t - 2 * lf,
                    spec["glass_mm"],
                    spec["leaf_mm"],
                )
    if count > 128:
        raise ValueError("An opening supports at most 128 applied bar lines (256 face bars)")


def head_arch_geometry(spec):
    """An opening's head arch (stik) in wall-local mm: x along the wall, z from its base.

    The intrados springs at the head at both jambs, rising `rise_mm` at mid-span, and runs on
    to `extension_mm` past each jamb; there the band is cut radially, as a stik's skewbacks are.
    A zero rise is a flat arch, cut square. Returns the circle's centre, radii and end angles
    (None for a flat arch) and the band's bounds (x0, x1, z0, z1).
    """
    arch = spec["head_arch"]
    w, e, h, rise = spec["width_mm"], arch["extension_mm"], arch["height_mm"], arch["rise_mm"]
    left, head = spec["offset_mm"], spec["sill_mm"] + spec["height_mm"]
    if not rise:
        return dict(
            centre=None, radii=None, angles=None, bounds=(left - e, left + w + e, head, head + h)
        )
    radius = w * w / (8 * rise) + rise / 2
    half = w / 2 + e
    if rise > w / 2 or half >= radius:
        raise ValueError("Head arch rise or extension leaves no segmental arch")
    cx, cz = left + w / 2, head + rise - radius
    start = math.atan2(math.sqrt(radius * radius - half * half), -half)
    outer = radius + h
    return dict(
        centre=(cx, cz),
        radii=(radius, outer),
        angles=(start, math.pi - start),
        bounds=(
            cx + outer * math.cos(start),
            cx - outer * math.cos(start),
            cz + radius * math.sin(start),
            cz + outer,
        ),
    )


# One brick on end, 54 mm thick, and its 12 mm joint along the arch.
STIK_PITCH_MM = 66


def head_arch_bricks(spec):
    """The bricks of an opening's head arch (stik), on `head_arch_geometry`'s band.

    A stik's bricks stand on end, their length radial, so its joints fan from the arch centre:
    an odd count of equal bricks, close to STIK_PITCH_MM apart at mid-radius, puts a key brick
    at the crown. A flat arch is a soldier course (standerskifte): upright joints at the same
    pitch, with a brick on the centre line. Returns the count, each joint as a wall-local
    segment from the intrados (or bottom) to the extrados (or top), the end cuts not included,
    and `along(x, z)`: where a point lies along the arch in bricks, 0 at its left end, so
    joints lie at whole numbers.
    """
    shape = head_arch_geometry(spec)
    x0, x1, z0, z1 = shape["bounds"]
    if shape["centre"] is None:
        length = x1 - x0

        def along(x, z):
            return (x - x0) / length * count

        def joint(k):
            x = x0 + length * k / count
            return (x, z0), (x, z1)
    else:
        (cx, cz), (inner, outer), (start, end) = shape["centre"], shape["radii"], shape["angles"]
        length = (inner + outer) / 2 * (start - end)

        def along(x, z):
            return (start - math.atan2(z - cz, x - cx)) / (start - end) * count

        def joint(k):
            angle = start - (start - end) * k / count
            return tuple(
                (cx + r * math.cos(angle), cz + r * math.sin(angle)) for r in (inner, outer)
            )

    count = max(1, 2 * round((length / STIK_PITCH_MM - 1) / 2) + 1)
    return dict(count=count, joints=[joint(k) for k in range(1, count)], along=along)
