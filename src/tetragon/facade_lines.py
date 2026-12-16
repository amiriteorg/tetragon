"""Horizontal lines a facade's doors and windows share (plain Python, project JSON in mm).

A glazed door's transom and its horizontal glazing bars read as lines across the facade; where
one falls just off the transoms of the windows beside it, the facade looks careless. These
helpers find those lines and the near misses, for lint and the case QA.
"""

import math

from tetragon.opening_layout import window_panes

# A door line this close to a window transom was meant to meet it; further off it is a line
# of its own.
NEAR_MM = 150.0


def _facing(wall):
    """The wall's exterior side (local -y), in whole degrees."""
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    return round(math.degrees(math.atan2(-(x1 - x0), y1 - y0))) % 360


def window_transoms(window):
    """Heights of a window's transoms (their centre lines) above its sill, mm."""
    m = window.get("mullion_mm", 40)
    return [
        pane["z_mm"] - m / 2 for pane in window_panes(window) if pane["row"] and not pane["column"]
    ]


def door_lines(door):
    """Heights of a glazed door's horizontal lines above its threshold, mm: each horizontal
    glazing bar in its leaves and the meeting of its leaves with its transom."""
    if door.get("door_type") != "glazed":
        return []
    f, lf = door.get("frame_mm", 60), door.get("leaf_frame_mm", 60)
    bottom, transom = door.get("bottom_panel_mm", 0), door.get("transom_height_mm", 0)
    leaf_h = door["height_mm"] - f - transom
    glass = leaf_h - 2 * lf - bottom
    bars = (door.get("glazing_bars") or {}).get("horizontal", [])
    lines = [(f"glazing_bar_{i}", lf + bottom + v * glass) for i, v in enumerate(bars)]
    if transom:
        lines.append(("transom", leaf_h))
    return lines


def _fix(door, line, off):
    """The door parameters that move the line onto the transom, as set_element_parameters takes
    them: a new transom height, or its glazing bars with that bar moved."""
    if line == "transom":
        return {"transom_height_mm": round(door["transom_height_mm"] + off, 1)}
    f, lf = door.get("frame_mm", 60), door.get("leaf_frame_mm", 60)
    bottom = door.get("bottom_panel_mm", 0)
    glass = door["height_mm"] - f - door.get("transom_height_mm", 0) - 2 * lf - bottom
    i = int(line.rsplit("_", 1)[1])
    horizontal = list(door["glazing_bars"]["horizontal"])
    horizontal[i] = round(horizontal[i] - off / glass, 4)
    return {"glazing_bars": {**door["glazing_bars"], "horizontal": horizontal}}


def door_lines_off_transoms(data, tolerance_mm=10.0, near_mm=NEAR_MM):
    """Each glazed door line that misses the nearest window transom on its facade (the same
    storey, its wall facing the same way) by more than tolerance_mm but less than near_mm:
    {door, line ("transom" or "glazing_bar_<i>"), z_mm, window, transom_z_mm, off_mm (above +,
    below -), fix}, heights above the storey's walls' base; `fix` is the door value that puts
    the line on the transom."""
    elements = [e for e in data.get("elements") or [] if isinstance(e, dict)]
    walls = {e["id"]: e for e in elements if e.get("kind") == "wall"}
    transoms: dict[tuple, list] = {}
    for window in elements:
        host = walls.get(window.get("host"))
        if window.get("kind") != "window" or host is None or host.get("role") == "interior":
            continue
        z0 = host.get("base_mm", 0) + window.get("sill_mm", 900)
        facade = (window.get("storey"), _facing(host))
        try:
            heights = window_transoms(window)
        except (KeyError, ValueError):
            continue  # an invalid window is the opening checks' to report
        transoms.setdefault(facade, []).extend((z0 + z, window["id"]) for z in heights)
    misses = []
    for door in elements:
        host = walls.get(door.get("host"))
        if door.get("kind") != "door" or host is None or host.get("role") == "interior":
            continue
        lines = transoms.get((door.get("storey"), _facing(host)))
        if not lines:
            continue
        z0 = host.get("base_mm", 0) + door.get("sill_mm", 0)
        for name, z in door_lines(door):
            at = z0 + z
            nearest, window = min((abs(t - at), t, w) for t, w in lines)[1:]
            off = at - nearest
            if tolerance_mm < abs(off) < near_mm:
                misses.append(
                    {
                        "door": door["id"],
                        "line": name,
                        "z_mm": round(at, 1),
                        "window": window,
                        "transom_z_mm": round(nearest, 1),
                        "off_mm": round(off, 1),
                        "fix": _fix(door, name, off),
                    }
                )
    return misses
