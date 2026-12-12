"""Revit's room Color Fill and its legend: a plan's rooms filled by a color scheme.

A view's `color_scheme` ("name" or "department") fills each room on its level with its value's
colour, under the walls, and a Color Fill Legend lists each value the view shows with its
colour and area. A value takes one colour across the project, the values in name order, so a
kitchen is the same colour on every plan. Standard library only.
"""

import html

# Light tints, so walls and text stay legible over them; repeated past twelve values.
PALETTE = (
    "#cfe3d4", "#f3dcc3", "#d6dcef", "#efd3dc", "#e5e8c6", "#cfe8ea",
    "#e9d9f0", "#f1e6c2", "#d9e6cf", "#ecd0c8", "#d0d8e0", "#e6dccc",
)  # fmt: skip
SCHEMES = {"name": "Name", "department": "Department"}
TITLES = {"name": "Room use", "department": "Department"}
NONE = "(none)"  # a room without a department, as Revit's "(none)"


def value(room, scheme):
    """The value a room is coloured by."""
    if scheme == "name":
        return room["name"]
    return room.get("department") or NONE


def colors(project, scheme):
    """{value: colour} over all of the project's rooms, in value order."""
    values = sorted({value(r, scheme) for r in project.get("rooms", [])}, key=str.casefold)
    return {v: PALETTE[i % len(PALETTE)] for i, v in enumerate(values)}


def area_m2(outline):
    return (
        abs(
            sum(
                a[0] * b[1] - b[0] * a[1]
                for a, b in zip(outline, [*outline[1:], outline[0]], strict=True)
            )
        )
        / 2e6
    )


def legend(rooms, scheme, palette):
    """The legend's rows for the rooms a view shows: [(value, colour, area m²)] in value
    order, each value's rooms summed."""
    areas = {}
    for room in rooms:
        key = value(room, scheme)
        areas[key] = areas.get(key, 0.0) + area_m2(room["outline"])
    return [(v, palette[v], areas[v]) for v in sorted(areas, key=str.casefold)]


def legend_svg(rows, scheme, x, y):
    """Revit's Color Fill Legend at (x, y) on paper: its title, then a swatch, value and area
    per row. Empty without rows."""
    if not rows:
        return ""
    out = [
        f'<g class="color-fill-legend"><text x="{x:.3f}" y="{y:.3f}" font-size="2.8" '
        f'font-weight="700">{TITLES[scheme]}</text>'
    ]
    for i, (text, color, area) in enumerate(rows):
        top = y + 2 + 4.5 * i
        out.append(
            f'<rect x="{x:.3f}" y="{top:.3f}" width="6" height="3.5" fill="{color}" '
            f'stroke="#24343b" stroke-width=".13"/>'
            f'<text x="{x + 8:.3f}" y="{top + 2.8:.3f}" font-size="2.5">'
            f"{html.escape(text)}  {area:.1f} m²</text>"
        )
    return "".join(out) + "</g>"
