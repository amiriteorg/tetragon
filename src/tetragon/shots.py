"""Shots: cameras solved from the model's facades instead of placed by hand (photoreal render
packs, step 5).

A facade is a run of exterior walls that are not party walls, collinear neighbours (also on
other storeys) merged, facing out to the right of their start->end (Tetragon's exterior side,
local -y). The hero facade is the run with the highest score (length x height x a glazing
weight) unless the caller names one of its walls. A shot places a camera on it:

- "street_eye": a pedestrian's view, 1.6 m up, 32 degrees off the facade's normal on the
  sun's side, level with parallel verticals (the frame shifted, not the camera tilted), the
  longest of 35, 28 and 24 mm that frames the facade within 60 m.
- "elevation": straight on along the normal, level and centred, a 100 mm lens far enough out
  to frame the whole facade.
- "aerial_oblique": from above at a 35 degree pitch, 35 degrees round from the normal on the
  side that keeps the sun 90-150 degrees from the camera's bearing (side light, never into the
  light), 50 mm, the building filling about half the frame. The horizon is kept out of the
  frame: the pitch is steeper than half the vertical field of view plus 3 degrees.

Visibility is not ray-tested here: the hero facade's walls become the render's framed
elements, so context massing between the camera and them is cut away (see RenderOptions
context_buildings), and the report's framing gives the result.
"""

from __future__ import annotations

import math

SENSOR_MM = 36.0  # Blender's sensor width, fitted horizontally
EYE_M = 1.6


def _bearing(nx, ny, north_angle_deg):
    """The map bearing of a model direction (the inverse of rendering.sun_direction)."""
    a = math.radians(north_angle_deg)
    east = math.cos(a) * nx - math.sin(a) * ny
    north = math.sin(a) * nx + math.cos(a) * ny
    return math.degrees(math.atan2(east, north)) % 360


def facades(project, north_angle_deg=0.0):
    """The model's facades, best first: each a run of collinear exterior walls (not party
    walls) with its wall ids, its line in model metres (start, end), outward unit normal
    (model x, y), map bearing, length, bottom and top (z, metres), glazed share (windows and
    doors over the run's area) and score."""
    storeys = {s["id"]: s["elevation_mm"] for s in project.get("storeys", [])}
    openings = {}
    for element in project.get("elements", []):
        if element.get("kind") in ("window", "door") and element.get("host"):
            area = element.get("width_mm", 0) * element.get("height_mm", 0) / 1e6
            openings[element["host"]] = openings.get(element["host"], 0) + area
    lines = {}
    for wall in project.get("elements", []):
        if wall.get("kind") != "wall" or wall.get("role") != "exterior" or wall.get("party_wall"):
            continue
        x0, y0 = wall["start"][0] / 1000, wall["start"][1] / 1000
        x1, y1 = wall["end"][0] / 1000, wall["end"][1] / 1000
        length = math.hypot(x1 - x0, y1 - y0)
        if length < 1.0:
            continue
        tx, ty = (x1 - x0) / length, (y1 - y0) / length
        nx, ny = ty, -tx  # outward: right of start->end
        offset = nx * x0 + ny * y0
        angle_bin = round((math.degrees(math.atan2(ny, nx)) % 360) / 2) % 180
        key = (angle_bin, round(offset / 0.15))
        z0 = (storeys.get(wall.get("storey"), 0) + wall.get("base_mm", 0)) / 1000
        lines.setdefault(key, []).append(
            dict(
                id=wall["id"],
                along=(tx * x0 + ty * y0, tx * x1 + ty * y1),
                t=(tx, ty),
                n=(nx, ny),
                offset=offset,
                z=(z0, z0 + wall["height_mm"] / 1000),
                glazed=openings.get(wall["id"], 0),
            )
        )
    runs = []
    for walls in lines.values():
        tx, ty = walls[0]["t"]
        nx, ny = walls[0]["n"]
        offset = sum(w["offset"] for w in walls) / len(walls)
        spans = sorted(walls, key=lambda w: min(w["along"]))
        group = []
        for wall in spans + [None]:
            if wall is not None and (
                not group or min(wall["along"]) <= max(max(g["along"]) for g in group) + 0.3
            ):
                group.append(wall)
                continue
            if group:
                a = min(min(g["along"]) for g in group)
                b = max(max(g["along"]) for g in group)
                z0, z1 = min(g["z"][0] for g in group), max(g["z"][1] for g in group)
                length, height = b - a, z1 - z0
                glazed = min(1.0, sum(g["glazed"] for g in group) / max(length * height, 1e-6))
                runs.append(
                    dict(
                        id=group[0]["id"],
                        walls=sorted(g["id"] for g in group),
                        start=[tx * a + nx * offset, ty * a + ny * offset],
                        end=[tx * b + nx * offset, ty * b + ny * offset],
                        normal=[nx, ny],
                        bearing_deg=round(_bearing(nx, ny, north_angle_deg), 2),
                        length_m=round(length, 3),
                        z=[round(z0, 3), round(z1, 3)],
                        glazed_share=round(glazed, 3),
                        score=round(length * height * (0.25 + glazed), 2),
                    )
                )
            group = [wall] if wall is not None else []
    return sorted(runs, key=lambda r: (-r["score"], r["id"]))


def hero_facade(runs, facade=None):
    """The facade a shot is of: the run holding wall `facade`, else the best."""
    if not runs:
        raise ValueError("The model has no exterior walls (role 'exterior', not party walls)")
    if facade is None:
        return runs[0]
    for run in runs:
        if facade in run["walls"]:
            return run
    raise ValueError(f"No exterior facade holds wall {facade!r}")


def facade_top(meshes, run, depth_m=25.0):
    """The highest point of the model's render meshes over a facade: within its run along
    its line and up to `depth_m` behind it (roofs, gables, a tower behind the front), so a
    shot frames what rises over the wall, not the wall alone. None without such points."""
    (x0, y0), (x1, y1) = run["start"], run["end"]
    nx, ny = run["normal"]
    length = run["length_m"]
    tx, ty = (x1 - x0) / length, (y1 - y0) / length
    top = None
    for mesh in meshes:
        for x, y, z in mesh.get("vertices", ()):
            along = (x - x0) * tx + (y - y0) * ty
            behind = -((x - x0) * nx + (y - y0) * ny)
            if -0.5 <= along <= length + 0.5 and -2.0 <= behind <= depth_m:
                top = z if top is None else max(top, z)
    return top


def _fov(lens_mm, aspect):
    """Half the horizontal and vertical fields of view (radians) for a horizontal fit."""
    half = math.atan(SENSOR_MM / 2 / lens_mm)
    return half, math.atan(math.tan(half) / aspect)


def place(shot, run, width, height, sun_direction=None, ground_m=None, top_m=None):
    """A camera for `shot` on facade `run` in a frame of width x height pixels: the options
    camera_location_m, camera_target_m, camera_lens_mm and vertical_lines, and the report's
    record of the choice. `sun_direction` (model, towards the sun) picks the side; `top_m`
    (facade_top) raises the framed height over the walls' own."""
    aspect = width / height
    (x0, y0), (x1, y1) = run["start"], run["end"]
    nx, ny = run["normal"]
    length = run["length_m"]
    tx, ty = (x1 - x0) / length, (y1 - y0) / length
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    z0, z1 = run["z"]
    if top_m is not None:
        z1 = max(z1, top_m)
    ground = z0 if ground_m is None else ground_m
    middle = (z0 + z1) / 2
    sun = None
    if sun_direction is not None and math.hypot(sun_direction[0], sun_direction[1]) > 1e-6:
        norm = math.hypot(sun_direction[0], sun_direction[1])
        sun = (sun_direction[0] / norm, sun_direction[1] / norm)
    notes = []

    def side_towards_sun():
        if sun is None:
            return 1
        return 1 if tx * sun[0] + ty * sun[1] >= 0 else -1

    if shot == "elevation":
        lens = 100.0
        half_h, half_v = _fov(lens, aspect)
        distance = max(
            1.12 * length / 2 / math.tan(half_h), 1.12 * (z1 - z0) / 2 / math.tan(half_v)
        )
        location = (cx + nx * distance, cy + ny * distance, middle)
        target = (cx, cy, middle)
        record = dict(lens_mm=lens, distance_m=round(distance, 2), angle_deg=0.0, side=0)
        verticals = "parallel"
    elif shot == "street_eye":
        side = side_towards_sun()
        angle = math.radians(32)
        eye = ground + EYE_M
        chosen = None
        for lens in (35.0, 28.0, 24.0):
            half_h, half_v = _fov(lens, aspect)
            # The facade's width seen at the angle, within 70 % of the frame; its height within
            # the frame shifted by at most 0.35 of the frame's width.
            fit_width = length * math.cos(angle) / 0.7 / (2 * math.tan(half_h))
            fit_height = 1.1 * (z1 - z0) / (2 * math.tan(half_v))
            distance = max(fit_width, fit_height, 8.0)
            shift = (middle - eye) / (2 * distance * math.tan(half_h))
            while abs(shift) > 0.35 and distance < 60:
                distance += 1.0
                shift = (middle - eye) / (2 * distance * math.tan(half_h))
            chosen = (lens, distance, shift)
            if distance <= 60 and abs(shift) <= 0.35:
                break
        lens, distance, shift = chosen
        if distance > 60:
            notes.append(f"the facade needs {distance:.0f} m at {lens:.0f} mm: framed from 60 m")
            distance = 60.0
        dx = nx * math.cos(angle) + side * tx * math.sin(angle)
        dy = ny * math.cos(angle) + side * ty * math.sin(angle)
        location = (cx + dx * distance, cy + dy * distance, eye)
        target = (cx, cy, middle)
        record = dict(
            lens_mm=lens,
            distance_m=round(distance, 2),
            angle_deg=32.0,
            side=side,
            shift=round((middle - eye) / (2 * distance * math.tan(_fov(lens, aspect)[0])), 3),
        )
        verticals = "parallel"
    elif shot == "aerial_oblique":
        lens = 50.0
        half_h, half_v = _fov(lens, aspect)
        pitch = math.radians(35)
        if pitch <= half_v + math.radians(3):
            pitch = half_v + math.radians(3)
        candidates = []
        for side in (1, -1):
            for degrees in (35, 50, 20):
                angle = math.radians(degrees)
                dx = nx * math.cos(angle) + side * tx * math.sin(angle)
                dy = ny * math.cos(angle) + side * ty * math.sin(angle)
                # The camera looks along -d; the sun's bearing from that direction.
                if sun is None:
                    off = 120.0
                else:
                    off = math.degrees(math.acos(max(-1, min(1, -dx * sun[0] - dy * sun[1]))))
                penalty = 0 if 90 <= off <= 150 else min(abs(off - 90), abs(off - 150))
                candidates.append((penalty, abs(degrees - 35), side, degrees, dx, dy, off))
        penalty, _, side, degrees, dx, dy, off = min(candidates)
        if penalty:
            notes.append(f"no side keeps the sun 90-150 degrees from the camera ({off:.0f})")
        span = math.hypot(length, z1 - z0) + 0.5 * length
        distance = span / 0.5 / (2 * math.tan(half_h))
        location = (
            cx + dx * distance * math.cos(pitch),
            cy + dy * distance * math.cos(pitch),
            middle + distance * math.sin(pitch),
        )
        target = (cx, cy, middle)
        record = dict(
            lens_mm=lens,
            distance_m=round(distance, 2),
            angle_deg=float(degrees),
            side=side,
            pitch_deg=round(math.degrees(pitch), 2),
            sun_off_camera_deg=round(off, 1) if sun else None,
            horizon="out",
        )
        verticals = "converging"
    else:
        raise ValueError(f"Unknown shot {shot!r}")
    options = dict(
        camera_location_m=[round(v, 3) for v in location],
        camera_target_m=[round(v, 3) for v in target],
        camera_lens_mm=record["lens_mm"],
        vertical_lines=verticals,
    )
    return options, {**record, "notes": notes}


def solve(project, shot, width, height, facade=None, north_angle_deg=0.0, sun_direction=None,
          ground_m=None, meshes=()):  # fmt: skip
    """The options and report record for a shot of the project's hero facade (or the facade
    holding wall `facade`): the camera, and the hero's walls as the framed elements."""
    runs = facades(project, north_angle_deg)
    hero = hero_facade(runs, facade)
    options, record = place(
        shot, hero, width, height, sun_direction, ground_m, facade_top(meshes, hero)
    )
    options["frame_element_ids"] = hero["walls"]
    return (
        options,
        {
            "shot": shot,
            "facade": {
                k: hero[k]
                for k in ("id", "walls", "bearing_deg", "length_m", "z", "glazed_share", "score")
            },  # fmt: skip
            "alternatives": [
                {k: run[k] for k in ("id", "bearing_deg", "length_m", "score")} for run in runs[1:4]
            ],
            **record,
        },
    )
