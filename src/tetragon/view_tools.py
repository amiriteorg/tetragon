"""Working in a Tetragon model the way Revit works: its keyboard shortcuts, visual styles,
temporary hide/isolate, visibility by category and Select All Instances.

Standard library only: the FreeCAD workbench imports this module. Elements here are complete
records (validated dumps), as each model object's Specification holds them.
"""

from __future__ import annotations

import math

from tetragon.element_fields import same_type
from tetragon.live import CATEGORIES

# The Tetragon workbench's view commands: (command, Revit's name for it, Revit's default
# keys as a FreeCAD key sequence, what it does). Revit types two letters in sequence, as here.
SHORTCUTS = (
    ("Tetragon_Wall", "Wall", "W, A", "Place walls: click the start, then each end"),
    ("Tetragon_Door", "Door", "D, R", "Place doors: click on a wall"),
    ("Tetragon_Window", "Window", "W, N", "Place windows: click on a wall"),
    ("Tetragon_Floor", "Floor", "", "Sketch a floor's boundary; Enter finishes it"),
    ("Tetragon_Component", "Component", "C, M", "Place a door, window or balcony family on a wall"),
    ("Tetragon_Gutter", "Gutter", "", "A gutter along picked points; Enter finishes it"),
    (
        "Tetragon_Sweep",
        "Sweep",
        "",
        "A cornice or sweep along picked walls, or points; Enter finishes it",
    ),
    ("Tetragon_Roof", "Roof", "", "Roof by Footprint: two corners along an edge, then its width"),
    (
        "Tetragon_Dormer",
        "Dormer",
        "",
        "Place a dormer: click on a roof slope where its front goes; it opens the roof",
    ),
    (
        "Tetragon_Stair",
        "Stair",
        "",
        "A straight flight to the level above: the middle of its first riser, then its run",
    ),
    (
        "Tetragon_Align",
        "Align",
        "A, L",
        "Click a reference line, then the face or edge to align with it",
    ),
    ("Tetragon_Move", "Move", "M, V", "Move the selection: click the start point, then the end"),
    ("Tetragon_Copy", "Copy", "C, O", "Copy the selection: click the start point, then the end"),
    ("Tetragon_Rotate", "Rotate", "R, O", "Rotate the selection: the centre, then two rays"),
    ("Tetragon_Mirror", "Mirror - Draw Axis", "D, M", "Mirror the selection about a drawn axis"),
    ("Tetragon_Dimension", "Aligned Dimension", "D, I", "Dimension two points in this view"),
    ("Tetragon_Text", "Text", "T, X", "Place a text note in this view"),
    (
        "Tetragon_Tag",
        "Tag by Category",
        "T, G",
        "Tag an element in this view with its mark or type",
    ),
    ("Tetragon_Trim", "Trim/Extend to Corner", "T, R", "Run two walls to where they meet"),
    (
        "Tetragon_AttachTopBase",
        "Attach Top/Base",
        "",
        "Attach the walls' tops to the roof, floor or sweep over them: select or click the "
        "walls, then click it",
    ),
    (
        "Tetragon_DetachTopBase",
        "Detach Top/Base",
        "",
        "Detach the walls' tops from a roof, floor or sweep: the walls, then it",
    ),
    (
        "Tetragon_WallJoins",
        "Wall Joins",
        "",
        "Click a corner of two walls to butt, mitre or disallow their join; Butt again swaps "
        "the wall that runs through",
    ),
    (
        "Tetragon_DefinesSlope",
        "Defines Slope",
        "",
        "Click an edge of a roof by footprint to make it slope, or stand as a gable",
    ),
    (
        "Tetragon_Offset",
        "Offset",
        "O, F",
        "Copy or move a wall square to itself, by the distance in the Options Bar",
    ),
    (
        "Tetragon_Split",
        "Split Element",
        "S, L",
        "Cut a wall, sweep or gutter in two where you click",
    ),
    (
        "Tetragon_Array",
        "Array",
        "A, R",
        "Copies of the selection in a row: the start point, then the end",
    ),
    ("Tetragon_Section", "Section", "", "Draw a section line in a plan; its view opens"),
    (
        "Tetragon_Elevation",
        "Elevation",
        "",
        "Click in a plan where to look at the building from; its view opens",
    ),
    ("Tetragon_FloorPlan", "Floor Plan", "", "Make a floor plan view of a level"),
    (
        "Tetragon_DuplicateView",
        "Duplicate",
        "",
        "Duplicate the view in front, without its dimensions, notes and tags; the copy opens",
    ),
    (
        "Tetragon_DuplicateViewDetailing",
        "Duplicate with Detailing",
        "",
        "Duplicate the view in front with its dimensions, notes and tags; the copy opens",
    ),
    (
        "Tetragon_Schedule",
        "Schedule/Quantities",
        "",
        "A table of the project's doors, windows, walls, floors, stairs or rooms",
    ),
    (
        "Tetragon_Sheet",
        "Sheet",
        "",
        "Put a view on a numbered sheet; it opens drawn from the live model",
    ),
    (
        "Tetragon_PlaceView",
        "Place View",
        "",
        "Add a view that is on no sheet to the sheet in front; or drag one from the browser",
    ),
    (
        "Tetragon_Level",
        "Level",
        "L, L",
        "Add a level at a height clicked in a section or elevation",
    ),
    ("Tetragon_Grid", "Grid", "G, R", "Draw grid lines in a plan: each one's start, then its end"),
    (
        "Tetragon_Room",
        "Room",
        "R, M",
        "Click inside walls to place a room: its outline follows their faces",
    ),
    (
        "Tetragon_RoomSeparator",
        "Room Separator",
        "",
        "Draw lines that bound rooms where no wall does: each one's start, then its end",
    ),
    (
        "Tetragon_MatchType",
        "Match Type Properties",
        "M, A",
        "Click an element, then each element to give it the first one's type",
    ),
    ("Tetragon_Repeat", "Repeat Last Command", "R, C", "Start the last tool again"),
    ("Tetragon_Modify", "Modify", "M, D", "End the tool that is running"),
    ("Tetragon_OpenProject", "Open", "Ctrl+O", "Open a project live from the workspace"),
    ("Tetragon_Undo", "Undo", "Ctrl+Z", "Undo the last edit to the project"),
    ("Tetragon_Redo", "Redo", "Ctrl+Y", "Redo the edit undone"),
    ("Tetragon_Delete", "Delete", "Del", "Delete the selected elements from the project"),
    (
        "Tetragon_CopyToClipboard",
        "Copy to Clipboard",
        "Ctrl+C",
        "Copy the selected elements to the clipboard, to paste them on other levels",
    ),
    (
        "Tetragon_Paste",
        "Paste from Clipboard",
        "Ctrl+V",
        "Paste the clipboard's elements where you click, on the view's level",
    ),
    (
        "Tetragon_PasteAlignedLevels",
        "Aligned to Selected Levels",
        "",
        "Paste the clipboard in the same place on the levels you choose",
    ),
    (
        "Tetragon_PasteAlignedCurrentView",
        "Aligned to Current View",
        "",
        "Paste the clipboard in the same place on the level of the floor plan in front",
    ),
    (
        "Tetragon_PasteAlignedPickedLevel",
        "Aligned to Picked Level",
        "",
        "Paste the clipboard in the same place on the level you click in a section or elevation",
    ),
    (
        "Tetragon_EditFamily",
        "Edit Family",
        "",
        "Open the selected instance's family in the Family Editor",
    ),
    (
        "Tetragon_TypeProperties",
        "Type Properties",
        "",
        "Edit the selected element's type: every instance of it",
    ),
    ("Tetragon_ZoomToFit", "Zoom to Fit", "Z, F", "Fit the model in the view"),
    ("Tetragon_ZoomAllToFit", "Zoom All to Fit", "Z, A", "Fit the model in every open 3D view"),
    ("Tetragon_ZoomRegion", "Zoom in Region", "Z, R", "Drag a box to zoom into"),
    ("Tetragon_ZoomOut", "Zoom Out (2x)", "Z, O", "Zoom out"),
    ("Tetragon_HideElement", "Temporary Hide Element", "H, H", "Hide the selected elements"),
    (
        "Tetragon_IsolateElement",
        "Temporary Isolate Element",
        "H, I",
        "Show only the selected elements",
    ),
    (
        "Tetragon_HideCategory",
        "Temporary Hide Category",
        "H, C",
        "Hide every element of the selected elements' categories",
    ),
    (
        "Tetragon_IsolateCategory",
        "Temporary Isolate Category",
        "I, C",
        "Show only the selected elements' categories",
    ),
    (
        "Tetragon_ResetTemporary",
        "Reset Temporary Hide/Isolate",
        "H, R",
        "Show what temporary hide and isolate hid",
    ),
    ("Tetragon_HideInView", "Hide in View: Elements", "E, H", "Hide the selected elements"),
    ("Tetragon_UnhideInView", "Unhide in View: Elements", "E, U", "Show the selected elements"),
    (
        "Tetragon_VisibilityGraphics",
        "Visibility/Graphics",
        "V, V",
        "Show or hide model categories",
    ),
    ("Tetragon_Properties", "Properties", "P, P", "Show or hide the Properties palette"),
    (
        "Tetragon_SelectAllInstances",
        "Select All Instances",
        "S, A",
        "Select every element of the selected elements' types",
    ),
    ("Tetragon_Wireframe", "Wireframe", "W, F", "Visual style: wireframe"),
    ("Tetragon_HiddenLine", "Hidden Line", "H, L", "Visual style: hidden line"),
    ("Tetragon_Shaded", "Shaded", "S, D", "Visual style: shaded"),
    ("Tetragon_ConsistentColors", "Consistent Colors", "", "Visual style: unlit colours"),
    ("Tetragon_Default3DView", "Default 3D View", "", "Axonometric view of the whole model"),
    (
        "Tetragon_SelectionBox",
        "Selection Box",
        "B, X",
        "Crop the 3D view to a box around the selection",
    ),
    ("Tetragon_SectionBox", "Section Box", "", "Turn the 3D view's section box off"),
    ("Tetragon_KeyboardShortcuts", "Keyboard Shortcuts", "K, S", "List these shortcuts"),
)

# Revit's visual styles as FreeCAD's draw styles: Std_DrawStyle's items, by index (as is,
# points, wireframe, hidden line, no shading, shaded, flat lines). Revit's Shaded shows edges
# over coloured surfaces: that is FreeCAD's "as is" for Tetragon's elements (their own flat
# lines); FreeCAD's "shaded" drops the edges, and its hidden line draws every surface's mesh.
VISUAL_STYLES = {
    "Tetragon_Wireframe": 2,
    "Tetragon_HiddenLine": 3,
    "Tetragon_ConsistentColors": 4,
    "Tetragon_Shaded": 0,
}

# Revit's navigation, which FreeCAD ships: wheel zooms, middle drag pans, Shift+middle orbits.
NAVIGATION = "Gui::RevitNavigationStyle"

# FreeCAD's standard views (Gui::Camera) as camera rotations, quaternions (x, y, z, w), by the
# direction the camera looks. Each keeps +z up, as Revit's views do; a bare direction leaves
# the camera's roll to chance (a section came out on its side).
STANDARD_VIEWS = {
    (0, 0, -1): (0.0, 0.0, 0.0, 1.0),  # Top
    (0, 1, 0): (math.sqrt(0.5), 0.0, 0.0, math.sqrt(0.5)),  # Front
    (0, -1, 0): (0.0, math.sqrt(0.5), math.sqrt(0.5), 0.0),  # Rear
    (1, 0, 0): (-0.5, 0.5, 0.5, -0.5),  # Left
    (-1, 0, 0): (0.5, 0.5, 0.5, 0.5),  # Right
    (-1, 1, -1): (0.424708, 0.17592, 0.339851, 0.820473),  # Isometric
}


# What the editing commands do outside a live Tetragon model: FreeCAD's own.
FALLBACKS = {
    "Tetragon_Undo": "Std_Undo",
    "Tetragon_Redo": "Std_Redo",
    "Tetragon_Delete": "Std_Delete",
    "Tetragon_CopyToClipboard": "Std_Copy",
    "Tetragon_Paste": "Std_Paste",
}


def keys_text(keys):
    """Keys as Revit writes them: "ZF" for a two-letter sequence, else as they are."""
    return keys.replace(", ", "") if ", " in keys else keys


def shortcut_rows():
    """The shortcuts as rows for the Keyboard Shortcuts list: keys, name, what it does."""
    return [(keys_text(keys), name, help) for _command, name, keys, help in SHORTCUTS if keys]


def categories(elements, ids):
    """The kinds of the elements with these ids, in category order."""
    ids = set(ids)
    kinds = {e["kind"] for e in elements if e["id"] in ids}
    return [kind for kind in CATEGORIES if kind in kinds]


def all_instances(elements, ids):
    """Every element of the same type as one of these, in project order (Select All
    Instances). Elements of a family share its type; others share theirs by their values."""
    ids = set(ids)
    chosen = [e for e in elements if e["id"] in ids]
    families = {(e["kind"], e["family"]) for e in chosen if e.get("family")}
    loose = [e for e in chosen if not e.get("family")]
    return [
        e["id"]
        for e in elements
        if (e["kind"], e.get("family")) in families
        or (not e.get("family") and any(same_type(e, other) for other in loose))
    ]


class TemporaryVisibility:
    """Revit's temporary hide/isolate for one model: what it hid, so Reset shows exactly that.

    `visible` is the ids of the elements shown now. Each call returns the ids to hide; they
    add to what earlier calls hid, as Revit's do.
    """

    def __init__(self):
        self.hidden = []

    def forget(self, ids):
        """These were shown another way (Visibility/Graphics, Unhide): Reset leaves them."""
        ids = set(ids)
        self.hidden = [id for id in self.hidden if id not in ids]

    @property
    def active(self):
        return bool(self.hidden)

    def _hide(self, ids):
        ids = [id for id in ids if id not in self.hidden]
        self.hidden.extend(ids)
        return ids

    def hide(self, visible, ids):
        ids = set(ids)
        return self._hide([id for id in visible if id in ids])

    def isolate(self, visible, ids):
        ids = set(ids)
        return self._hide([id for id in visible if id not in ids])

    def hide_categories(self, elements, visible, kinds):
        kinds = set(kinds)
        return self._hide([e["id"] for e in elements if e["kind"] in kinds and e["id"] in visible])

    def isolate_categories(self, elements, visible, kinds):
        kinds = set(kinds)
        return self._hide(
            [e["id"] for e in elements if e["kind"] not in kinds and e["id"] in visible]
        )

    def reset(self):
        """The ids to show again."""
        shown, self.hidden = self.hidden, []
        return shown

    def summary(self):
        count = len(self.hidden)
        if not count:
            return ""
        return (
            f"Temporary Hide/Isolate: {count} element{'s' if count != 1 else ''} hidden. HR resets."
        )


def category_rows(elements, visible):
    """Visibility/Graphics' model categories: (kind, name, count, shown) for each kind present,
    shown being True, False or None for some of them."""
    rows = []
    for kind, name in CATEGORIES.items():
        ids = [e["id"] for e in elements if e["kind"] == kind]
        if ids:
            seen = sum(1 for id in ids if id in visible)
            shown = True if seen == len(ids) else (None if seen else False)
            rows.append((kind, name, len(ids), shown))
    return rows


# ---------------------------------------------------------------- views

VIEW_TITLES = {
    "plan": "Floor Plan",
    "site": "Floor Plan",
    "elevation": "Elevation",
    "section": "Section",
    "axonometric": "3D View",
}
# The parts a cut fills (Revit's poché); others are cut in outline.
CUT_FILLS = {"wall", "slab", "roof"}


def view_spec(drawing, project):
    """How a project drawing shows as a working view, as Revit shows it.

    {"title", "direction": where the camera looks, "clips": [(normal, distance)] keeping points
    with normal·p >= distance, "cut": (normal, distance) or None, "level": storey id or None,
    "style": Revit's visual style (Shaded: FreeCAD's hidden line draws Tetragon's surface
    meshes), "scale"}. The directions follow Tetragon's sheets
    (tetragon.drawings): an elevation or section along axis x with direction s looks from +s·x
    toward -s·x, and a section keeps what lies beyond its cut.
    """
    kind = drawing["kind"]
    title = f"{VIEW_TITLES[kind]}: {drawing['title']}"
    sign = drawing.get("direction", 1)
    position = drawing.get("position_mm", 0)
    spec = {
        "title": title,
        "drawing": drawing["id"],
        "direction": (0, 0, -1),
        "clips": [],
        "cut": None,
        "level": None,
        "style": "Shaded",
        "scale": drawing.get("scale", 100),
    }
    if kind in ("plan", "site"):
        if kind == "plan":
            storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
            below = [s for s in storeys if s["elevation_mm"] <= position] or storeys[:1]
            level = below[-1] if below else None
            spec["level"] = level["id"] if level else None
            spec["cut"] = ((0, 0, -1), -position)
            spec["clips"] = [((0, 0, -1), -position)]
            if level:
                # View depth to the level, as Revit's default view range: a slab's top shows.
                spec["clips"].append(((0, 0, 1), level["elevation_mm"] - 1))
        return spec
    if kind == "axonometric":
        spec.update(direction=(-1, 1, -1), style="Shaded")
        return spec
    axis = drawing["axis"]
    direction = (-sign, 0, 0) if axis == "x" else (0, -sign, 0) if axis == "y" else (0, 0, -sign)
    spec["direction"] = direction
    if kind == "section":
        point = {"x": (position, 0, 0), "y": (0, position, 0), "z": (0, 0, position)}[axis]
        distance = sum(d * p for d, p in zip(direction, point, strict=True))
        spec["cut"] = (direction, distance)
        spec["clips"] = [(direction, distance)]
    return spec


def default_3d_spec():
    """Revit's {3D}: the whole model from above and to the side, shaded."""
    return {
        "title": "{3D}",
        "direction": (-1, 1, -1),
        "clips": [],
        "cut": None,
        "level": None,
        "style": "Shaded",
        "scale": 100,
    }


# ---------------------------------------------------------------- section box

SECTION_BOX_MARGIN_MM = 300.0  # Revit's Selection Box stands a little clear of the selection


def section_box(boxes, margin=SECTION_BOX_MARGIN_MM):
    """Revit's Selection Box (BX) around bounding boxes [(xmin, ymin, zmin, xmax, ymax, zmax)]:
    their union, `margin` clear of it on every side; None for none."""
    if not boxes:
        return None
    low = [min(b[i] for b in boxes) - margin for i in range(3)]
    high = [max(b[i + 3] for b in boxes) + margin for i in range(3)]
    return [round(v, 3) + 0.0 for v in (*low, *high)]


def section_box_planes(box):
    """A section box's six clip planes as (normal, distance), each keeping its inside (a Coin
    clip plane keeps the side its normal points to); none without a box."""
    if not box:
        return []
    planes = []
    for axis in range(3):
        normal = [0.0, 0.0, 0.0]
        normal[axis] = 1.0
        planes.append((tuple(normal), box[axis]))
        normal[axis] = -1.0
        planes.append((tuple(normal), -box[axis + 3]))
    return planes


def box_edges(box):
    """A box's twelve edges, as point pairs: how a view outlines its section box."""
    x0, y0, z0, x1, y1, z1 = box
    corners = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    pairs = [(a, b) for a in range(8) for b in range(a + 1, 8) if bin(a ^ b).count("1") == 1]
    return [(corners[a], corners[b]) for a, b in pairs]


# ---------------------------------------------------------------- datums and tags


def screen_scale(view) -> float:
    """The 3D view's pixels per screen pixel: 2 on a HiDPI display where FreeCAD renders the
    view at the display's resolution (26.3 does; 1.1 drew it at screen pixels), else 1.

    Click positions and getPoint() count the view's own pixels, so a tolerance meant on screen
    (a snap or pick radius) is multiplied by this; without it, those radii halved on Retina
    screens under 26.3 and snaps that worked in 1.1 stopped catching.
    """
    try:
        width = view.getSize()[0]
        screen = view.graphicsView().viewport().width()
        return max(1.0, float(width) / max(1, screen))
    except Exception:
        return 1.0


def snap_glyph(point, what, size):
    """Revit's snap mark at a snapped plan point, `size` from its middle to its edge, as
    polylines: a square at an end, a triangle at a midpoint, a cross where lines cross and an
    hourglass on a line (Revit's Nearest); nothing for an angle or the increment."""
    x, y = point
    low, high, left, right = y - size, y + size, x - size, x + size
    if what == "endpoint":
        return [[(left, low), (right, low), (right, high), (left, high), (left, low)]]
    if what == "midpoint":
        return [[(left, low), (right, low), (x, high), (left, low)]]
    if what == "intersection":
        return [[(left, low), (right, high)], [(left, high), (right, low)]]
    if what in ("on wall", "on grid"):
        return [[(left, high), (right, high), (left, low), (right, low), (left, high)]]
    return []


def elevation_marker(point, look, size):
    """Revit's elevation marker at a plan point, `size` its circle's radius, as polylines: the
    circle and the solid arrow it points with, toward `look` (a unit plan direction)."""
    x, y = point
    dx, dy = look
    circle = [
        (x + size * math.cos(t), y + size * math.sin(t))
        for t in (2 * math.pi * i / 24 for i in range(25))
    ]
    tip = (x + dx * size * 1.8, y + dy * size * 1.8)
    left, right = (x - dy * size, y + dx * size), (x + dy * size, y - dx * size)
    return [circle, [left, tip, right, left]]


def polygon_area(points):
    pairs = zip(points, [*points[1:], points[0]], strict=True)
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairs)) / 2


def room_tags(project, level):
    """Revit's room tags for a floor plan's level: (point, name, area in m²)."""
    tags = []
    for room in project.get("rooms", []):
        if room["storey"] != level:
            continue
        outline = room["outline"]
        point = room.get("label_position") or (
            sum(x for x, _ in outline) / len(outline),
            sum(y for _, y in outline) / len(outline),
        )
        tags.append((tuple(point), room["name"], round(polygon_area(outline) / 1e6, 1)))
    return tags


def tag_point(room):
    """Where a plan tags a room: its label point, or else its outline's middle."""
    outline = room["outline"]
    return tuple(
        room.get("label_position")
        or (sum(x for x, _ in outline) / len(outline), sum(y for _, y in outline) / len(outline))
    )


def datum_at(project, level, point, tolerance_mm):
    """What a click at a plan point of a level's floor plan selects among what FreeCAD has no
    objects for, as Revit selects it: the nearest of the level's room separation lines and
    the grid lines within the tolerance, else the room of the level whose tag is nearest,
    within twice it. ("room_separator" | "grid" | "room", its record), or None."""
    from tetragon.placing import segment_distance

    best = None
    lines = [("room_separator", s) for s in project.get("room_separators", [])]
    lines = [(k, s) for k, s in lines if s["storey"] == level]
    lines += [("grid", g) for g in project.get("grids", [])]
    for kind, record in lines:
        distance = segment_distance((tuple(record["start"]), tuple(record["end"])), point)
        if distance <= tolerance_mm and (best is None or distance < best[0]):
            best = (distance, kind, record)
    if best is None:
        for room in project.get("rooms", []):
            if room["storey"] != level:
                continue
            distance = math.dist(tag_point(room), point)
            if distance <= 2 * tolerance_mm and (best is None or distance < best[0]):
                best = (distance, "room", room)
    return (best[1], best[2]) if best else None


DATUM_FIELDS = {"grid": "grids", "room_separator": "room_separators", "room": "rooms"}


def datum_name(kind, record):
    """How the status bar names a selected datum or room: "Grid A", "Room separator", "Kitchen"."""
    if kind == "grid":
        return f"Grid {record['name']}"
    if kind == "room":
        return record["name"]
    return "Room separator"


def datum_lines(kind, record):
    """The polylines a selected datum or room is highlighted by: its line, or its outline."""
    if kind == "room":
        outline = [tuple(p) for p in record["outline"]]
        return [outline + outline[:1]]
    return [[tuple(record["start"]), tuple(record["end"])]]


def datum_moved(kind, record, dx, dy):
    """A datum or room moved as Revit's Move (MV) moves it: a grid or a room separation line
    whole, a room by its tag (a room's outline is where its walls are)."""

    def shifted(point):
        return [round(point[0] + dx, 3), round(point[1] + dy, 3)]

    if kind == "room":
        return dict(record, label_position=shifted(tag_point(record)))
    return dict(record, start=shifted(record["start"]), end=shifted(record["end"]))


def datum_copied(project, kind, record, dx, dy):
    """Revit's Copy (CO) of a grid or a room separation line: the line moved, as a new one. A
    grid is named on from the last grid, as a new grid is (2 gives 3, A gives B)."""
    from tetragon.grids import next_name
    from tetragon.placing import new_id

    if kind == "room":
        raise ValueError("Place another room with Room (RM): a room is where its walls are")
    rows = project.get(DATUM_FIELDS[kind], [])
    prefix = "grid" if kind == "grid" else "separator"
    copy = dict(datum_moved(kind, record, dx, dy), id=new_id(rows, prefix))
    if kind == "grid":
        copy["name"] = next_name(rows)
    return copy


def level_marks(project):
    """Revit's level lines in sections and elevations: (elevation, "Name  +0.00")."""
    return [(level, label) for _, level, label in level_heads(project)]


def level_heads(project):
    """Revit's level heads in sections and elevations, lowest first: (storey id, the height
    its line is drawn at, "Name  +0.00")."""
    heads = []
    for storey in sorted(project["storeys"], key=lambda s: s["elevation_mm"]):
        level = storey["elevation_mm"] + storey.get("finished_floor_offset_mm", 0)
        heads.append((storey["id"], level, f"{storey['name']}  {level / 1000:+.2f}"))
    return heads


def head_elevation(text):
    """A level head's elevation as typed, in mm: metres as the head shows them ("+3.20",
    "3,2", "3.2 m"), or millimetres with their unit ("3200 mm"). ValueError otherwise."""
    value = text.strip().replace(" ", "").replace(",", ".").lower()
    scale = 1000.0
    if value.endswith("mm"):
        value, scale = value[:-2], 1.0
    elif value.endswith("m"):
        value = value[:-1]
    try:
        number = float(value)
    except ValueError:
        raise ValueError("an elevation in metres, as the head shows it (+3.00)") from None
    if not math.isfinite(number):
        raise ValueError("an elevation in metres, as the head shows it (+3.00)")
    return round(number * scale, 1)
