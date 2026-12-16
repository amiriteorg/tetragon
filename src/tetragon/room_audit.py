"""Model-derived room enclosure checks; requires FreeCAD, never edits the project.

Areas close openings at wall faces and include shafts within a room outline. They
are not statutory net floor areas or surveyed measurements. Courtyards, islands,
open-plan spaces and ambiguous seeds require review rather than automatic repair.
"""

import math

SEPARATOR_MM = 0.2  # the strip a room separator cuts; the rooms either side meet on its line


def enclosed_regions(project, floor, slice_above_floor_mm=1000):
    """The plan a level's walls and room separators divide, at `slice_above_floor_mm` above
    its floor: the walls' uncut, joined envelopes (openings closed) cut from a box around them,
    as 1 mm thick solids, split along the level's room separators. (envelope of the walls,
    regions, bounds of the walls and separators, z), or None where no wall stands at that
    height."""
    from tetragon.freecad_native import bootstrap, vector, wall_envelope

    bootstrap()
    import Part

    z = floor["elevation_mm"] + slice_above_floor_mm
    walls = [
        w
        for w in project["elements"]
        if w["kind"] == "wall"
        and w["storey"] == floor["id"]
        and w.get("base_mm", 0) <= slice_above_floor_mm < w.get("base_mm", 0) + w["height_mm"]
    ]
    if not walls:
        return None
    pairs = [(w, floor["elevation_mm"]) for w in walls]
    envelope = Part.makeCompound([wall_envelope(w, h, pairs) for w, h in pairs])
    separators = [s for s in project.get("room_separators", []) if s["storey"] == floor["id"]]
    strips = [separator_strip(s, z) for s in separators]
    b = Part.makeCompound([envelope, *strips]).BoundBox if strips else envelope.BoundBox
    domain = Part.makeBox(
        b.XLength + 2000, b.YLength + 2000, 1, vector((b.XMin - 1000, b.YMin - 1000, z))
    )
    if not strips:
        return envelope, domain.cut(envelope).removeSplitter().Solids, b, z
    cut = domain.cut(Part.makeCompound([envelope, *strips])).removeSplitter().Solids
    return envelope, [onto_separators(shape, separators, z) for shape in cut], b, z


def separator_strip(separator, z):
    """A room separator as the strip it cuts from the plan: SEPARATOR_MM wide, SEPARATOR_MM
    past each end (so an end drawn onto a wall's face still closes), through the slice at z."""
    from tetragon.freecad_native import prism

    (x0, y0), (x1, y1) = separator["start"], separator["end"]
    length = math.dist((x0, y0), (x1, y1))
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    a = (x0 - ux * SEPARATOR_MM, y0 - uy * SEPARATOR_MM)
    b = (x1 + ux * SEPARATOR_MM, y1 + uy * SEPARATOR_MM)
    nx, ny = -uy * SEPARATOR_MM / 2, ux * SEPARATOR_MM / 2
    corners = [(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny)]
    corners.append((a[0] - nx, a[1] - ny))
    return prism([(x, y, z - 1) for x, y in corners], (0, 0, 3))


def onto_separators(shape, separators, z):
    """A region the separators' strips bound, its corners put back onto the separators' lines,
    so the rooms either side share their edge there; a strip's slot into it (a separator
    ending free) closes, and a strip standing free inside it leaves no hole. Unchanged where
    no strip touches it, or where walls standing free inside it leave a hole."""
    import Part

    from tetragon.freecad_native import prism

    faces = [
        f for f in shape.Faces if abs(f.BoundBox.ZMin - z) < 1e-5 and f.BoundBox.ZLength < 1e-5
    ]
    if len(faces) != 1:
        return shape
    face = faces[0]
    holes = [w for w in face.Wires if not w.isSame(face.OuterWire)]
    # A strip standing free inside the region is a hole SEPARATOR_MM wide: no hole at all.
    if any(Part.Face(w).Area > SEPARATOR_MM * w.Length for w in holes):
        return shape
    corners = [(v.Point.x, v.Point.y) for v in face.OuterWire.OrderedVertexes]
    moved = closed_up([on_separator_lines(p, separators) for p in corners])
    if (moved == corners and not holes) or len(moved) < 3:
        return shape
    return prism([(x, y, z) for x, y in moved], (0, 0, 1))


def on_separator_lines(point, separators):
    """A region's corner moved onto each separator line it lies on the edge of the strip of
    (half SEPARATOR_MM off it, along it as far as the strip reaches)."""
    x, y = point
    for separator in separators:
        (x0, y0), (x1, y1) = separator["start"], separator["end"]
        length = math.dist((x0, y0), (x1, y1))
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        along = (x - x0) * ux + (y - y0) * uy
        off = -(x - x0) * uy + (y - y0) * ux
        reach = SEPARATOR_MM + 1e-4
        if abs(abs(off) - SEPARATOR_MM / 2) <= 1e-4 and -reach <= along <= length + reach:
            x, y = round(x + off * uy, 6) + 0.0, round(y - off * ux, 6) + 0.0
    return (x, y)


def closed_up(points):
    """An outline without repeated corners or spikes (a corner whose neighbours meet), as a
    strip's slot leaves once its sides are on the separator's line."""
    out = list(points)
    changed = True
    while changed and len(out) >= 3:
        changed = False
        for i in range(len(out)):
            a, b, c = out[i - 1], out[i], out[(i + 1) % len(out)]
            if math.dist(a, b) < 1e-6:
                out.pop(i)
            elif math.dist(a, c) < 1e-6:
                out.pop(i)  # b is a spike's tip; a and c are one point now
            else:
                continue
            changed = True
            break
    return out


def region_outline(shape, bounds, z):
    """A region's outline as [[x, y], …], or (None, why not): "open_to_exterior" where it
    reaches past the walls, "unsupported_enclosure_holes" where walls stand free inside it."""
    sb = shape.BoundBox
    exterior = (
        sb.XMin < bounds.XMin - 500
        or sb.YMin < bounds.YMin - 500
        or sb.XMax > bounds.XMax + 500
        or sb.YMax > bounds.YMax + 500
    )
    if exterior:
        return None, "open_to_exterior"
    faces = [
        f for f in shape.Faces if abs(f.BoundBox.ZMin - z) < 1e-5 and f.BoundBox.ZLength < 1e-5
    ]
    if len(faces) != 1 or len(faces[0].Wires) != 1:
        return None, "unsupported_enclosure_holes"
    return [[v.Point.x, v.Point.y] for v in faces[0].OuterWire.OrderedVertexes], None


def audit_rooms(project, slice_above_floor_mm=1000, tolerance_mm2=1):
    from tetragon.freecad_native import prism

    if not math.isfinite(slice_above_floor_mm) or slice_above_floor_mm <= 0:
        raise ValueError("Room slice height must be positive and finite")
    if not math.isfinite(tolerance_mm2) or not 0 <= tolerance_mm2 <= 100:
        raise ValueError("Room area tolerance must be 0–100 mm²")
    rows = []
    for floor in project["storeys"]:
        rooms = [r for r in project.get("rooms", []) if r["storey"] == floor["id"]]
        if not rooms:
            continue
        found = enclosed_regions(project, floor, slice_above_floor_mm)
        if found is None:
            rows.extend(dict(id=r["id"], issues=["no_walls"], proposed_outline=None) for r in rooms)
            continue
        envelope, regions, b, z = found
        import Part  # FreeCAD is bootstrapped by enclosed_regions

        walls = envelope.childShapes()
        wall_boxes = [(w, w.BoundBox) for w in walls]
        region_boxes = [(i, s, s.BoundBox) for i, s in enumerate(regions)]
        assignments = {}
        for room in rooms:
            polygon = prism([(x, y, z) for x, y in room["outline"]], (0, 0, 1))
            poly_box = polygon.BoundBox
            # Only the walls whose boxes meet the room's can cross it: the rest add nothing,
            # and the boolean with the level's whole envelope was the audit's slowest part.
            near = [w for w, wb in wall_boxes if wb.intersect(poly_box)]
            overlap = polygon.common(Part.makeCompound(near)).Volume if near else 0.0
            ranked = sorted(
                [
                    (s.common(polygon).Volume, i)
                    for i, s, sb in region_boxes
                    if sb.intersect(poly_box)
                ],
                reverse=True,
            )
            row = dict(
                id=room["id"],
                area_m2=polygon.Volume / 1e6,
                wall_overlap_m2=overlap / 1e6,
                issues=[],
                proposed_outline=None,
            )
            if overlap > tolerance_mm2:
                row["issues"].append("crosses_wall")
            if not ranked or ranked[0][0] <= tolerance_mm2:
                row["issues"].append("no_enclosure_match")
            elif len(ranked) > 1 and ranked[1][0] > tolerance_mm2:
                row["issues"].append("multiple_enclosures")
            else:
                common_vol, index = ranked[0]
                shape = regions[index]
                outline, issue = region_outline(shape, b, z)
                if issue:
                    row["issues"].append(issue)
                else:
                    missing = max(0.0, shape.Volume - common_vol)
                    extra = max(0.0, polygon.Volume - common_vol)
                    row.update(
                        enclosed_area_m2=shape.Volume / 1e6,
                        missing_area_m2=missing / 1e6,
                        excess_area_m2=extra / 1e6,
                    )
                    if missing + extra > tolerance_mm2:
                        row["issues"].append("boundary_mismatch")
                    row["proposed_outline"] = outline
                    assignments.setdefault(index, []).append(row)
            rows.append(row)
        for assigned in assignments.values():
            if len(assigned) > 1:
                for row in assigned:
                    row["issues"].append("shared_enclosure")
                    row["proposed_outline"] = None
    return dict(
        rooms=rows,
        passed=all(not r["issues"] for r in rows),
        checked=len(rows),
        slice_above_floor_mm=slice_above_floor_mm,
        tolerance_mm2=tolerance_mm2,
        basis="Uncut joined wall envelopes; openings closed; shafts included. Model consistency only, not surveyed or statutory net areas.",
    )


class RoomRegions:
    """Revit's Room tool's view of a level: the regions its walls enclose, as audit_rooms finds
    them (at the walls' faces, openings closed, `slice_above_floor_mm` above the floor), so a
    room placed from it passes the audit. Computed once; at(point) then finds a region."""

    def __init__(self, project, storey_id, slice_above_floor_mm=1000):
        floor = next(s for s in project["storeys"] if s["id"] == storey_id)
        self.found = enclosed_regions(project, floor, slice_above_floor_mm)

    def at(self, point):
        """The outline ([[x, y], …], tidied by placing.clean_outline) of the region around a
        plan point. ValueError where no room can go: in a wall, where the walls don't close
        around it, or around walls standing free inside it (a room has no holes)."""
        import FreeCAD as App

        from tetragon.placing import clean_outline

        if self.found is None:
            raise ValueError("No walls on this level bound a room")
        _, regions, bounds, z = self.found
        x, y = point
        if not (bounds.XMin < x < bounds.XMax and bounds.YMin < y < bounds.YMax):
            raise ValueError("Not enclosed: click inside the walls")
        probe = App.Vector(x, y, z + 0.5)
        for shape in regions:
            if shape.BoundBox.isInside(probe) and shape.isInside(probe, 0.01, True):
                outline, issue = region_outline(shape, bounds, z)
                if issue == "open_to_exterior":
                    raise ValueError("Not enclosed: the walls around this point don't close")
                if issue:
                    raise ValueError(
                        "Walls stand free inside this space: a room here would need a hole"
                    )
                outline = clean_outline(outline)
                if len(outline) > 100:
                    raise ValueError("This space has more than 100 corners, too many for a room")
                return outline
        raise ValueError("That point is in a wall")
