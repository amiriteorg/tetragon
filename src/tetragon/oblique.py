"""Revit's sections and elevations at any angle in plan.

A section or elevation looks along the x or y axis (Drawing.axis). An oblique one also has
`angle_deg`, in (-45, 45]. It is that axis view of the model turned by -angle_deg about the
origin, so in plan it looks along the axis turned by +angle_deg. Its `position_mm` and crop
region are measured in the turned frame.

Sheets draw an oblique view by turning the model's shapes and records into that frame and
drawing an ordinary axis view of them (straightened). So every part of a sheet (cuts,
projections, tags, grids, levels and dimensions) works unchanged.
"""

from __future__ import annotations

import math

MAX_DEG = 45.0


def angle_of(drawing):
    """The turn a view is drawn at: an oblique section's or elevation's angle, or a plan's
    rotation on its sheet (Drawing.rotation_deg), both drawn as the axis view of the model
    turned by minus it."""
    return float(drawing.get("angle_deg") or drawing.get("rotation_deg") or 0.0)


def turn_point(point, degrees, digits=3):
    """A plan point (or 3D point, its height kept) turned `degrees` anticlockwise about the
    origin, to `digits` decimals (mm to 0.001; a direction wants more)."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    x, y = point[0], point[1]
    turned = [round(x * c - y * s, digits) + 0.0, round(x * s + y * c, digits) + 0.0]
    return [*turned, *point[2:]]


def turned_project(project, degrees):
    """The project's model, rooms, grids and separators turned `degrees` anticlockwise about
    the origin (tetragon.project_north.squared's turn, its views and references set aside)."""
    from tetragon.project_north import squared

    bare = {k: v for k, v in project.items() if k not in ("drawings", "sheets", "references")}
    turned = squared(bare, -degrees)
    return {**project, **{k: turned[k] for k in ("elements", "rooms", "grids", "room_separators")
                          if k in turned}}  # fmt: skip


def turned_drawing(drawing, degrees):
    """The drawing as the axis view of the turned frame: its angle dropped, its annotations'
    model points turned with the model."""
    out = {k: v for k, v in drawing.items() if k not in ("angle_deg", "rotation_deg")}
    if degrees:  # the turn applied, for what the sheet draws itself (its project-north mark)
        out["view_turn_deg"] = degrees
    annotations = []
    for annotation in drawing.get("annotations", []):
        if annotation.get("space", "model") == "model":
            annotation = dict(annotation)
            for key in ("points", "leader"):
                if annotation.get(key):
                    annotation[key] = [turn_point(p, degrees) for p in annotation[key]]
        annotations.append(annotation)
    if "annotations" in drawing:
        out["annotations"] = annotations
    return out


def straightened(objects, drawing, project, occluders=None):
    """(objects, drawing, project, occluders) of an oblique view as the axis view of its
    turned frame: shapes and records turned by -angle_deg. An axis view comes back as it
    is."""
    degrees = angle_of(drawing)
    if not degrees:
        return objects, drawing, project, occluders
    from tetragon.drawings import CroppedObject, solid_parts

    def turned(obj):
        parts, count = solid_parts(obj)
        if not parts and getattr(obj, "Shape", None) is not None:  # faces or a shell
            return CroppedObject([], 0, rotate_shape(obj.Shape, -degrees))
        return CroppedObject([(i, rotate_shape(s, -degrees)) for i, s in parts], count)

    objects = {id: turned(obj) for id, obj in objects.items()}
    if occluders:
        occluders = [rotate_shape(s, -degrees) for s in occluders]
    return objects, turned_drawing(drawing, -degrees), turned_project(project, -degrees), occluders


def rotate_shape(shape, degrees):
    import FreeCAD as App

    out = shape.copy()
    out.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), degrees)
    return out


def view_line(start, end):
    """For a section drawn along a plan line: (axis, angle_deg, position_mm, direction), the
    line's frame. The axis is the one nearest the line's direction, the angle what the line
    turns from it, the position where the line lies in the turned frame, and the direction
    looks to the left of the line as drawn (tetragon.placing.section)."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    if math.hypot(dx, dy) < 1:
        raise ValueError("A section needs a line, not a point")
    heading = math.degrees(math.atan2(dy, dx))
    base = round(heading / 90) * 90  # the nearest axis direction
    angle = heading - base
    if angle <= -MAX_DEG:
        angle += 90
        base -= 90
    angle = round(angle, 4)
    a, b = turn_point(start, -angle), turn_point(end, -angle)
    tx, ty = b[0] - a[0], b[1] - a[1]
    if abs(tx) >= abs(ty):
        axis, position = "y", (a[1] + b[1]) / 2
        sign = -1 if tx > 0 else 1
    else:
        axis, position = "x", (a[0] + b[0]) / 2
        sign = 1 if ty > 0 else -1
    return axis, (0.0 if abs(angle) < 1e-6 else angle), round(position, 1), sign
