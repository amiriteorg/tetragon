"""Sales composition from saved native SVGs, with retained-geometry invariants."""

import re
from xml.etree import ElementTree as ET

from tetragon.balcony_documentation import dimension_annotations

STREET_MM, ADDRESS_MM = 8.0, 6.0  # sales plan label sizes on the sheet: the street name the larger
LABEL_GAP_MM = 4.0  # clear space between a street name and the numbers it stands beside


def cut_extent(root, parents, classes=("cut",)):
    """Extent (x0, x1, y0, y1) of a drawing's geometry in sheet coordinates: the paths of the given
    classes (a plan's cut walls, an elevation's surfaces) that carry no transform."""
    xs, ys = [], []
    for node in root.iter():
        if node.get("class") not in classes or not node.tag.endswith("}path"):
            continue
        parent = parents.get(node)
        while parent is not None and not parent.get("transform"):
            parent = parents.get(parent)
        if parent is None:
            for x, y in re.findall(r"(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", node.get("d", "")):
                xs.append(float(x))
                ys.append(float(y))
    return (min(xs), max(xs), min(ys), max(ys)) if xs else None


def model_origin(svg):
    """Where the model's origin lies on the sheet, as fractions of its width and height, from
    the drawing's projection transform (translate(l,t) scale(s) translate(-x0,-y0)); None if the
    sheet has none. Pages of one scale align on it however each sheet centred its drawing."""
    root = ET.fromstring(svg)
    box = [float(v) for v in (root.get("viewBox") or "").split()]
    number = r"(-?\d+(?:\.\d+)?(?:e-?\d+)?)"
    pattern = rf"translate\({number},\s*{number}\)\s*scale\({number}\)\s*translate\({number},\s*{number}\)"
    for node in root.iter():
        match = node.get("class") == "projection" and re.fullmatch(
            pattern, (node.get("transform") or "").strip()
        )
        if match and len(box) == 4 and box[2] > 0 and box[3] > 0:
            left, top, scale, dx, dy = map(float, match.groups())
            return ((left + dx * scale - box[0]) / box[2], (top + dy * scale - box[1]) / box[3])
    return None


def level_name(drawing, project):
    """The storey a floor plan cuts (stue, 1. sal, ...), or None for other drawings. The sales
    booklet titles the plan's page with it."""
    if not drawing.get("id", "").startswith("plan_") or drawing.get("plan_mode", "cut") != "cut":
        return None
    below = [
        s
        for s in project.get("storeys", [])
        if s.get("elevation_mm", 0) <= drawing.get("position_mm", 0)
    ]
    return max(below, key=lambda s: s.get("elevation_mm", 0)).get("name") if below else None


def mark_room_labels(svg, drawing, project):
    """Sales plans and elevations (user, 2026-11-19): plans lose room names and areas; the street
    name larger, darker and centred over the building when it is the drawing's only one; the
    street numbers bigger and centred on their point, which the case puts over the opgang. A
    street name that would crowd the numbers on its side moves out until it clears them by
    LABEL_GAP_MM. A plan's level (stue, 1. sal, ...) is not drawn here: the sales booklet titles
    the page with it, top left (user, 2026-11-23: on the plan its place varied)."""
    if drawing["kind"] not in ("plan", "elevation"):
        return svg
    plan = drawing["kind"] == "plan"
    root = ET.fromstring(svg)
    parents = {child: parent for parent in root.iter() for child in parent}
    names = {room["name"] for room in project.get("rooms", [])}
    streets, numbers = [], []
    for node in list(root.iter()):
        if not node.tag.endswith("}text"):
            continue
        text, cls = node.text or "", node.get("class") or ""
        if (
            plan
            and not cls.startswith("annotation-")
            and (
                cls == "room-tag" or text in names or re.fullmatch(r"≈?\s*\d+(?:\.\d+)?\s*m²", text)
            )
        ):
            parents[node].remove(node)
        elif cls in ("annotation-street", "annotation-address"):
            street = cls == "annotation-street"
            node.set("font-size", f"{STREET_MM if street else ADDRESS_MM:g}")
            node.set("font-weight", "600")
            node.set("text-anchor", "middle")
            # No white halo: these stand on blank paper outside the building, and the PDF draws
            # the halo over the glyphs (paint-order is lost), leaving white seams in the letters.
            node.set("stroke", "none")
            node.attrib.pop("paint-order", None)
            if street:
                node.set("fill", "#2b2f33")
                streets.append(node)
            else:
                numbers.append(node)
    for node in streets:
        y = float(node.get("y"))
        near = [float(n.get("y")) for n in numbers if abs(float(n.get("y")) - y) < 3 * ADDRESS_MM]
        above = [v for v in near if v > y]  # numbers below the name (the building beyond them)
        below = [v for v in near if v <= y]
        if above and y > min(above) - ADDRESS_MM - LABEL_GAP_MM:
            y = min(above) - ADDRESS_MM - LABEL_GAP_MM
        elif below and not above and y < max(below) + STREET_MM + LABEL_GAP_MM:
            y = max(below) + STREET_MM + LABEL_GAP_MM
        if y != float(node.get("y")):
            node.set("y", f"{y:g}")
            node.set("transform", re.sub(r"[-\d.]+\)$", f"{y:g})", node.get("transform", "")))
    extent = cut_extent(root, parents, ("cut",) if plan else ("surface",))
    if len(streets) == 1 and extent:
        node = streets[0]
        match = re.fullmatch(r"rotate\(([-\d.]+) [-\d.]+ ([-\d.]+)\)", node.get("transform", ""))
        if match and float(match.group(1)) == 0:
            x = (extent[0] + extent[1]) / 2
            node.set("x", f"{x:g}")
            node.set("transform", f"rotate({match.group(1)} {x:g} {match.group(2)})")
    return ET.tostring(root, encoding="unicode")


def saved_sales_svg(svg, drawing, project, unframe):
    ns = "{http://www.w3.org/2000/svg}"
    ET.register_namespace("", ns[1:-1])
    tree = ET.fromstring(svg)
    classes = {"cut", "projection", "surface", "material-hatch", "room-wash", "party-line"}

    def geometry(root):
        return [ET.tostring(e) for e in root.iter() if e.get("class") in classes]

    before = geometry(tree)
    detail = bool(drawing.get("element_ids"))
    pending = []
    past_chains = False
    for child in list(tree):
        if child.get("class") == "dimension":
            pending.append(child)
            continue
        if child.tag == ns + "text" and pending:
            if len(pending) != 3:
                raise ValueError("Unrecognized saved dimension structure")
            if (child.text or "").endswith(" overall") or (
                drawing["kind"] == "plan"
                and drawing.get("plan_mode", "cut") == "cut"
                and not detail
                and not past_chains
            ):
                for item in pending + [child]:
                    tree.remove(item)
            pending = []
            continue
        # Opening graphics follow the facade chains and precede the balcony
        # dimensions. Attic plans may have door swings but no room/tag text.
        if child.tag == ns + "text" or child.get("class") in ("door-swing", "door-leaf"):
            past_chains = True
    if pending:
        raise ValueError("Saved dimension has no label")
    notes = []
    for parent in tree.iter():
        for child in list(parent):
            cls = child.get("class")
            value = child.text or ""
            if cls == "annotation-note":
                notes.append(value)
                parent.remove(child)
            elif cls == "floor-surface" or (
                child.tag == ns + "text"
                and (re.fullmatch(r"[WD]\d{2,}", value) or value.startswith("BK "))
            ):
                parent.remove(child)
            elif cls == "annotation-street" and drawing["kind"] not in ("plan", "elevation"):
                child.set("font-size", "2.5")  # plans, elevations: mark_room_labels styles it
    output = unframe(mark_room_labels(ET.tostring(tree, encoding="unicode"), drawing, project))
    after = ET.fromstring(output)
    if before != geometry(after):
        raise ValueError("Sales composition changed retained native geometry")
    if drawing["kind"] == "plan" and not detail:
        # Three paths (its line and two ticks) per segment of each dimension string.
        # A record without its points (the booklet's own checks) counts as one segment.
        expected = 3 * sum(
            max(1, len(a.get("points", ())) - 1)
            for a in drawing.get("annotations", [])
            if a["kind"] == "dimension"
        )
        if drawing.get("plan_mode", "cut") == "cut" and drawing.get("show_balcony_dimensions"):
            active = max(
                (s for s in project["storeys"] if s["elevation_mm"] <= drawing["position_mm"]),
                key=lambda s: s["elevation_mm"],
            )
            for e in project["elements"]:
                if e["kind"] == "balcony" and e["storey"] == active["id"]:
                    expected += 3 * sum(
                        a["kind"] == "dimension"
                        for a in dimension_annotations(e, active["elevation_mm"], drawing, False)
                    )
        if sum(e.get("class") == "dimension" for e in after.iter()) != expected:
            raise ValueError("Saved sales view lost or retained unexpected dimensions")
    return output, notes
