"""Balcony decks against the thresholds of the doors that open onto them (plain Python, mm).

A deck above its door's threshold lets rain run in and catches an outward-opening leaf; one far
below it leaves a step out higher than a stair's riser. Both slipped into cases when a balcony's
`base_mm` or a door's sill was edited on its own.
"""

import math

from tetragon.geometry2d import inside
from tetragon.render_mesh import balcony_outline

# A deck within this height of a door's threshold, in front of the door, is that door's balcony;
# further off it belongs to another storey's door.
SERVES_MM = 1000.0
# The highest step down from a threshold to its deck that still reads as a balcony door's.
MAX_STEP_MM = 200.0
# The step from a threshold down to its deck a fix sets: the one every balcony door on the saved
# cases has.
FIX_STEP_MM = 25.0


def deck_outline(balcony):
    """The balcony's deck outline in plan: origin, turned rotation_deg anticlockwise."""
    points, _ = balcony_outline(balcony)
    angle = math.radians(balcony.get("rotation_deg", 0))
    c, s = math.cos(angle), math.sin(angle)
    ox, oy = balcony.get("origin", (0, 0))
    return [(ox + c * x - s * y, oy + s * x + c * y) for x, y in points]


def door_decks(data):
    """Each door on a straight exterior wall with a balcony deck in front of it: (door id,
    balcony id, threshold mm, deck top mm), heights absolute. In front means the point 100 mm
    out from the wall's exterior face, at the door's middle, lies on the deck; of the decks
    there, the one nearest the threshold within SERVES_MM is the door's."""
    elements = [e for e in data.get("elements") or [] if isinstance(e, dict)]
    storeys = {s["id"]: s.get("elevation_mm", 0) for s in data.get("storeys") or []}
    walls = {e["id"]: e for e in elements if e.get("kind") == "wall"}
    decks = []
    for balcony in elements:
        if balcony.get("kind") != "balcony" or balcony.get("storey") not in storeys:
            continue
        try:
            outline = deck_outline(balcony)
        except (KeyError, ValueError, ZeroDivisionError):
            continue  # an invalid balcony is validation's to report
        decks.append(
            (balcony["id"], outline, storeys[balcony["storey"]] + balcony.get("base_mm", 0))
        )
    pairs = []
    for door in elements:
        host = walls.get(door.get("host"))
        if (
            door.get("kind") != "door"
            or host is None
            or host.get("role") == "interior"
            or host.get("arc_mm")
            or door.get("storey") not in storeys
        ):
            continue
        (x0, y0), (x1, y1) = host["start"], host["end"]
        length = math.dist((x0, y0), (x1, y1))
        if length < 1e-6:
            continue
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        along = door.get("offset_mm", 0) + door.get("width_mm", 0) / 2
        out = host.get("thickness_mm", 300) / 2 + 100  # the exterior is the wall's local -y
        front = (x0 + ux * along + uy * out, y0 + uy * along - ux * out)
        threshold = storeys[door["storey"]] + host.get("base_mm", 0) + door.get("sill_mm", 0)
        served = [
            (abs(threshold - top), balcony, top)
            for balcony, outline, top in decks
            if abs(threshold - top) <= SERVES_MM and inside(front, outline)
        ]
        if served:
            _, balcony, top = min(served)
            pairs.append((door["id"], balcony, threshold, top))
    return pairs


def deck_level_misses(data, tolerance_mm=5.0, max_step_mm=MAX_STEP_MM):
    """Each door whose balcony deck stands above its threshold (by more than tolerance_mm) or
    more than max_step_mm below it: {door, balcony, threshold_mm, deck_mm, step_mm} (the
    threshold above the deck; negative where the deck is higher), and `fix`: the balcony's
    base_mm that sets its deck FIX_STEP_MM under the threshold, for set_element_parameters."""
    bases = {
        e["id"]: e.get("base_mm", 0) for e in data.get("elements") or [] if isinstance(e, dict)
    }
    misses = []
    for door, balcony, threshold, top in door_decks(data):
        step = threshold - top
        if step < -tolerance_mm or step > max_step_mm:
            misses.append(
                {
                    "door": door,
                    "balcony": balcony,
                    "threshold_mm": round(threshold, 1),
                    "deck_mm": round(top, 1),
                    "step_mm": round(step, 1),
                    "fix": {"base_mm": round(bases[balcony] + step - FIX_STEP_MM, 1)},
                }
            )
    return misses
