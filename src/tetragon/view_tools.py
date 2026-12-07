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
    ("Tetragon_Column", "Column", "C, L", "Place columns: click where each stands; Space turns it"),
    ("Tetragon_Railing", "Railing", "", "Sketch a railing's path; Enter finishes it"),
    ("Tetragon_Ceiling", "Ceiling", "", "Place a ceiling: click inside the walls of a room"),
    (
        "Tetragon_Callout",
        "Callout",
        "",
        "A closer view of a region of this view: click two corners of the region",
    ),
    (
        "Tetragon_RailingOnStair",
        "Railing on Stair",
        "",
        "Place on Stair: a railing along each side of a stair's runs, on its stringers",
    ),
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
    (
        "Tetragon_AngularDimension",
        "Angular Dimension",
        "",
        "Dimension the angle between two lines in this view: two lines, then the arc",
    ),
    ("Tetragon_Text", "Text", "T, X", "Place a text note in this view"),
    (
        "Tetragon_Tag",
        "Tag by Category",
        "T, G",
        "Tag an element in this view with its mark or type",
    ),
    (
        "Tetragon_SpotElevation",
        "Spot Elevation",
        "E, L",
        "Click a floor, roof or other element in a plan: its height there, in metres",
    ),
    (
        "Tetragon_DetailLine",
        "Detail Line",
        "D, L",
        "Draw detail lines in this view, in a line style: two clicks a line, or a rectangle",
    ),
    (
        "Tetragon_RevisionCloud",
        "Revision Cloud",
        "",
        "Sketch a cloud round what a revision changed in this view; Enter finishes it",
    ),
    (
        "Tetragon_FilledRegion",
        "Filled Region",
        "",
        "Sketch a boundary in this view and fill it with a pattern; Enter finishes it",
    ),
    (
        "Tetragon_MaskingRegion",
        "Masking Region",
        "",
        "Sketch a boundary in this view that hides what lies under it; Enter finishes it",
    ),
    ("Tetragon_Trim", "Trim/Extend to Corner", "T, R", "Run two walls to where they meet"),
    (
        "Tetragon_EditBoundary",
        "Edit Boundary",
        "",
        "Edit a floor's boundary or a roof's footprint: move, add or remove its corners",
    ),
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
        "Tetragon_Demolish",
        "Demolish",
        "",
        "Click elements to demolish them in the new phase, with the doors, windows and dormers "
        "they host: they leave the proposal and stay in the building as it stands",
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
        "Tetragon_CeilingPlan",
        "Reflected Ceiling Plan",
        "",
        "Make a reflected ceiling plan of a level: its ceilings above a cut 2300 up",
    ),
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
    ("Tetragon_FlipHand", "Flip Hand", "", "Swap the side the selected doors are hinged on"),
    ("Tetragon_FlipFacing", "Flip Facing", "", "Swap the side the selected doors open to"),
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
    (
        "Tetragon_DesignOptions",
        "Design Options",
        "",
        "The project's option sets and options: new sets and options, make primary, delete "
        "and accept primary",
    ),
    (
        "Tetragon_AddToSet",
        "Add to Set",
        "",
        "Put the selected elements, with what they host, in a design option or the main model",
    ),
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
    if kind != "axonometric" and drawing.get("crop_region_mm"):
        # Revit's crop region, what Crop View clips the view to (else None), and whether it
        # shows.
        spec["crop_axes"] = crop_axes(drawing)
        spec["crop_region"] = tuple(drawing["crop_region_mm"])
        spec["crop"] = crop_region(drawing)
        spec["crop_visible"] = bool(drawing.get("crop_region_visible"))
    if kind in ("plan", "site"):
        if kind == "plan":
            storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
            below = [s for s in storeys if s["elevation_mm"] <= position] or storeys[:1]
            level = below[-1] if below else None
            spec["level"] = level["id"] if level else None
            if drawing.get("plan_mode") == "ceiling" and level:
                # Revit's Reflected Ceiling Plan: what stands above its cut, up to the level
                # above, as a mirror on the floor shows it (where it lies in plan); its walls
                # cut where the level ends, and no floor symbols (door swings, stairs).
                top = level["elevation_mm"] + level["height_mm"] - 1
                spec["title"] = f"Ceiling Plan: {drawing['title']}"
                spec["ceiling"] = True
                spec["cut"] = ((0, 0, -1), -top)
                spec["clips"] = [((0, 0, -1), -top), ((0, 0, 1), position)]
                return spec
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


# ---------------------------------------------------------------- crop region

CROP_MARGIN_MM = 1000.0  # Revit's first crop region stands clear of the model
CROP_LEAST_MM = 300.0  # how close a dragged edge comes to the one opposite


def crop_axes(drawing):
    """The model axes (0 x, 1 y, 2 z) a view's crop region spans: x and y in a plan; across
    and z in a section or elevation (x for one along y, y for one along x)."""
    if drawing["kind"] in ("plan", "site"):
        return (0, 1)
    return (0, 2) if drawing["axis"] == "y" else (1, 2)


def crop_region(drawing):
    """The region a view is cropped to: its crop region while Crop View is on, else None."""
    region = drawing.get("crop_region_mm")
    return tuple(region) if drawing.get("crop_view") and region else None


def crop_default(drawing, extent, margin=CROP_MARGIN_MM):
    """Revit's crop region when a view is first cropped: the model's extent (xmin, ymin, zmin,
    xmax, ymax, zmax) along the view's axes, `margin` clear of it."""
    a, b = crop_axes(drawing)
    return [
        round(extent[a] - margin, 1),
        round(extent[b] - margin, 1),
        round(extent[a + 3] + margin, 1),
        round(extent[b + 3] + margin, 1),
    ]


def crop_dragged(region, edge, value, least=CROP_LEAST_MM):
    """The crop region with one edge dragged to `value`: `edge` is its index in the region (0
    and 1 the lows, 2 and 3 the highs), and it stays `least` from the edge opposite."""
    region = [float(v) for v in region]
    if edge < 2:
        region[edge] = min(float(value), region[edge + 2] - least)
    else:
        region[edge] = max(float(value), region[edge - 2] + least)
    return [round(v, 1) for v in region]


def crop_planes(axes, region):
    """A crop region's four clip planes as (normal, distance), each keeping its inside."""
    planes = []
    for axis, low, high in ((axes[0], region[0], region[2]), (axes[1], region[1], region[3])):
        for sign, distance in ((1.0, low), (-1.0, -high)):
            normal = [0.0, 0.0, 0.0]
            normal[axis] = sign
            planes.append((tuple(normal), distance))
    return planes


def crop_outline(axes, region, depth):
    """A crop region's boundary as a closed 3D polyline, at `depth` along the axis it leaves
    out (a plan's height, a section's place toward the camera)."""
    a, b = axes
    low_a, low_b, high_a, high_b = region
    points = []
    for u, v in ((low_a, low_b), (high_a, low_b), (high_a, high_b), (low_a, high_b)):
        point = [depth, depth, depth]
        point[a], point[b] = u, v
        points.append(tuple(point))
    return [*points, points[0]]


def clip_segment(start, end, rect):
    """The part of a 2D segment inside a rectangle (low x, low y, high x, high y), or None
    (Liang and Barsky's clip)."""
    (x0, y0), (x1, y1) = start, end
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - rect[0]), (dx, rect[2] - x0), (-dy, y0 - rect[1]), (dy, rect[3] - y0)):
        if abs(p) < 1e-12:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return None
    return ((x0 + dx * t0, y0 + dy * t0), (x0 + dx * t1, y0 + dy * t1))


def clip_polyline(points, rect):
    """The runs of a 2D polyline inside a rectangle: [[(x, y), ...], ...]."""
    runs = []
    for start, end in zip(points, points[1:], strict=False):
        part = clip_segment(start, end, rect)
        if part is None:
            continue
        if runs and math.dist(runs[-1][-1], part[0]) < 1e-6:
            runs[-1].append(part[1])
        else:
            runs.append([part[0], part[1]])
    return runs


def clip_polygon(points, rect):
    """A 2D polygon cut to a rectangle (low x, low y, high x, high y), by Sutherland and
    Hodgman: its points, or [] where none of it is in the rectangle."""
    points = [tuple(p) for p in points]
    for axis, bound, keep in ((0, rect[0], 1), (0, rect[2], -1), (1, rect[1], 1), (1, rect[3], -1)):
        out = []
        for index, point in enumerate(points):
            before = points[index - 1]
            ins, was = (point[axis] - bound) * keep >= 0, (before[axis] - bound) * keep >= 0
            if ins != was:
                t = (bound - before[axis]) / (point[axis] - before[axis])
                out.append(tuple(a + (b - a) * t for a, b in zip(before, point, strict=True)))
            if ins:
                out.append(point)
        points = out
        if not points:
            break
    return points


def inside(rect, point, margin=0.0):
    """Whether a 2D point lies in a rectangle (low x, low y, high x, high y), or `margin` out."""
    return (
        rect[0] - margin <= point[0] <= rect[2] + margin
        and rect[1] - margin <= point[1] <= rect[3] + margin
    )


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
    hourglass on a line, a grid or a level (Revit's Nearest); nothing for an angle or the
    increment."""
    x, y = point
    low, high, left, right = y - size, y + size, x - size, x + size
    if what == "endpoint":
        return [[(left, low), (right, low), (right, high), (left, high), (left, low)]]
    if what == "midpoint":
        return [[(left, low), (right, low), (x, high), (left, low)]]
    if what == "intersection":
        return [[(left, low), (right, high)], [(left, high), (right, low)]]
    if what in ("on wall", "on grid", "on level"):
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


MARKER_MM = 4.0  # a section head's and an elevation marker's radius on paper, as a grid bubble's


def marker_look(drawing):
    """The plan direction a section or elevation looks in, as view_spec turns its camera."""
    sign = drawing.get("direction", 1)
    return (-sign, 0) if drawing["axis"] == "x" else (0, -sign)


def view_markers(project, box, size, reach=None, cut_mm=None, plan=None):
    """Revit's section and elevation markers in a floor plan: a section's line
    across the model with a head at each end, an elevation's marker outside the side it looks
    at, each named by its view. `box` is the model's plan extent (xmin, ymin, xmax, ymax),
    `size` a head's radius in model mm. Tetragon's sections and elevations see the whole
    model, so they cross every level; a view of chosen elements (a balcony detail) has none.
    A cropped view (Crop View) marks the plans whose cut, `cut_mm`, lies within its crop
    region's height, its section line spanning the region's width.

    A section's heads stand 2 sizes clear of the model. An elevation's marker stands where it
    was placed (its position_mm) if that is further out, at most `reach` from the model; else
    5 sizes out, past the section heads; in the middle of the side, or 4 sizes aside of a
    section's line there. A name stands beside its head, away from the arrow.
    Views at one place (a presentation copy of a view) share a marker. A plan of a phase set
    (`plan`, its drawing: tetragon.phasing) marks the views of its own phase and filter only:
    the existing plan its existing facades, the demolition plan its demolition facades.

    [{"kind", "drawings": [ids], "label", "look", "heads": [centres], "line": a section's
    (start, end) or None, "label_at", "justify": "LEFT", "RIGHT" or "CENTER"}]"""
    xmin, ymin, xmax, ymax = box
    clear, out_of_heads = 2 * size, 5 * size

    def phase_set(drawing):
        return drawing.get("phase", "new"), drawing.get("phase_filter", "show_complete")

    def marked(drawing):
        if drawing["kind"] not in ("section", "elevation") or drawing.get("element_ids"):
            return False
        if plan is not None and phase_set(drawing) != phase_set(plan):
            return False
        if drawing["axis"] not in ("x", "y"):
            return False
        region = crop_region(drawing)  # cropped above or below this plan's cut: unmarked
        return not (region and cut_mm is not None and not region[1] <= cut_mm <= region[3])

    drawings = [drawing for drawing in project.get("drawings", []) if marked(drawing)]
    # Where sections run, by axis: an elevation marker on a section's line, past its head (the
    # standard views: each through the middle), stands aside, clear of the head and its name.
    sections = {"x": [], "y": []}
    for drawing in drawings:
        if drawing["kind"] == "section":
            sections[drawing["axis"]].append(drawing.get("position_mm", 0))
    markers = {}
    for drawing in drawings:
        look = marker_look(drawing)
        along = 0 if drawing["axis"] == "x" else 1  # the plan coordinate the view's place sets
        position = drawing.get("position_mm", 0)
        region = crop_region(drawing)
        if drawing["kind"] == "section":
            # Its line runs across the model, square to the axis, its heads clear of it; a
            # cropped section's, across its crop region.
            low, high = (ymin, ymax) if along == 0 else (xmin, xmax)
            ends = (region[0], region[2]) if region else (low - clear, high + clear)
            start, end = [(position, v) if along == 0 else (v, position) for v in ends]
            key = ("section", drawing["axis"], round(position, 1), look)
            marker = {"kind": "section", "line": (start, end), "heads": [start, end]}
            # Its name beside its first head, on the side away from where it looks.
            side = (-look[0], -look[1])
            label_at, justify = marker_label(start, side, size)
        else:
            out = -look[along]  # the side the marker stands on, away from where it looks
            face = (xmin, xmax)[out > 0] if along == 0 else (ymin, ymax)[out > 0]
            beyond = (position - face) * out
            distance = max(out_of_heads, min(beyond, reach) if reach is not None else beyond)
            across = (ymin + ymax) / 2 if along == 0 else (xmin + xmax) / 2
            if region:  # in the middle of its crop region's width
                across = (region[0] + region[2]) / 2
            # Off a section's line (its head 2 sizes out, this marker 5), 4 sizes aside to the
            # side its name stands on, so the name runs away from the line.
            named = -look[0] if along == 0 else look[1]
            for line in sections["y" if along == 0 else "x"]:
                if abs(line - across) < 3.5 * size:
                    across = line + 4 * size * (1 if named >= 0 else -1)
            at = face + out * distance
            point = (at, across) if along == 0 else (across, at)
            key = ("elevation", drawing["axis"], round(at, 1), look)
            marker = {"kind": "elevation", "line": None, "heads": [point]}
            # Its name beside it, to the right of where it looks.
            label_at, justify = marker_label(point, (look[1], -look[0]), size)
        if key in markers:
            known = markers[key]
            known["drawings"].append(drawing["id"])
            if drawing["title"] not in known["titles"]:
                known["titles"].append(drawing["title"])
            continue
        markers[key] = dict(marker, drawings=[drawing["id"]], titles=[drawing["title"]],
                            look=look, label_at=label_at, justify=justify)  # fmt: skip
    out = []
    for marker in markers.values():
        titles = marker.pop("titles")
        out.append(dict(marker, label=" / ".join(titles)))
    return out


def marker_box(box, drawing):
    """The plan extent markers stand round: the model's (xmin, ymin, xmax, ymax) and the
    view's own model-space annotations (a filled region for a terrace, a note, a detail
    line), as the drawing's extent takes them in, so no marker lands on them."""
    points = [
        point
        for annotation in (drawing or {}).get("annotations", [])
        if annotation.get("space") == "model"
        for point in [*annotation["points"], *annotation.get("leader", [])]
    ]
    if not points:
        return box
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(box[0], *xs), min(box[1], *ys), max(box[2], *xs), max(box[3], *ys))


def marker_label(head, side, size):
    """Where a marker's name stands beside a head, toward `side` (a unit plan direction), and
    how it is set: beginning just past the circle to the east, ending there to the west, or
    centred a line clear above or below it."""
    if side[0] > 0.5:
        return (head[0] + size * 1.4, head[1]), "LEFT"
    if side[0] < -0.5:
        return (head[0] - size * 1.4, head[1]), "RIGHT"
    return (head[0], head[1] + side[1] * size * 2.4), "CENTER"


def marker_shapes(marker, size):
    """A marker's drawing as (polylines, filled triangles): a section's line and, at each
    head, the circle and the solid arrow pointing the way the view looks (as elevation_marker
    draws it)."""
    lines, fills = ([list(marker["line"])] if marker["line"] else []), []
    for head in marker["heads"]:
        circle, arrow = elevation_marker(head, marker["look"], size)
        lines.append(circle)
        fills.append(arrow[:3])
    return lines, fills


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


# ---------------------------------------------------------------- annotating sections


def in_section(drawing):
    """Whether a view is annotated in its own vertical plane: a section or an elevation."""
    return drawing.get("kind") in ("section", "elevation")


def view_point(drawing, point, direction):
    """Where a pick ray (a model point and the direction it runs) meets a section's or
    elevation's plane, at its position along its axis: the point in the view's frame
    (tetragon.detailing.view_frame), or None for a ray along the plane."""
    from tetragon.detailing import view_frame

    axis = {"x": 0, "y": 1}[drawing["axis"]]
    if abs(direction[axis]) < 1e-9:
        return None
    t = (drawing.get("position_mm", 0) - point[axis]) / direction[axis]
    model = [p + t * d for p, d in zip(point, direction, strict=True)]
    return view_frame(drawing)[0](model)


def section_snap(point, drawing, project, tolerance, start=None):
    """Revit's snaps in a section or elevation, in its frame (x across, y up, model mm): onto a
    level's line ("on level"), a grid's ("on grid"), where they cross ("intersection"), and
    plumb above or level with the last point (`start`: "vertical", "horizontal"), each within
    `tolerance` along its own axis, so a point both on a level and plumb above the last is
    both. (point, what); the point as picked and "" with none in reach."""
    from tetragon.detailing import view_frame
    from tetragon.grids import crossing

    x, y = point
    to2d = view_frame(drawing)[0]
    position = drawing.get("position_mm", 0)
    across = []
    for grid in project.get("grids", []):
        at = crossing(grid, drawing["axis"], position)
        if at is not None:
            model = (position, at, 0) if drawing["axis"] == "x" else (at, position, 0)
            across.append((to2d(model)[0], "grid"))
    levels = [(height, "level") for height, _ in level_marks(project)]
    aligned = [(start[0], "align")] if start is not None else []
    level = [(start[1], "align")] if start is not None else []

    def nearest(candidates, value):
        best = min(candidates, key=lambda c: abs(c[0] - value), default=None)
        return best if best is not None and abs(best[0] - value) <= tolerance else None

    # A datum before the last point's alignment, where both are in reach.
    sx = nearest(across, x) or nearest(aligned, x)
    sy = nearest(levels, y) or nearest(level, y)
    snapped = (sx[0] if sx else x, sy[0] if sy else y)
    on = {sx and sx[1], sy and sy[1]}
    if {"grid", "level"} <= on:
        return snapped, "intersection"
    if "level" in on:
        return snapped, "on level"
    if "grid" in on:
        return snapped, "on grid"
    if sx and not sy:
        return snapped, "vertical"
    if sy and not sx:
        return snapped, "horizontal"
    return (x, y), ""


# ---------------------------------------------------------------- annotations in a view

# The kinds of annotation a click in a live view selects, and how the status bar and
# Properties name each (Revit's category names). A plan's are selected in plan; a section's
# or elevation's in its own frame (tetragon.detailing.view_frame: x across, y up), as are the
# points, lines and boxes below.
ANNOTATION_NAMES = {
    "dimension": "Dimension",
    "angular_dimension": "Angular Dimension",
    "note": "Text",
    "street": "Text",
    "address": "Text",
    "level": "Spot Elevation",
    "party_line": "Line",
    "section_marker": "Section",
    "filled_region": "Filled Region",
    "masking_region": "Masking Region",
    "detail_line": "Detail Lines",
    "revision_cloud": "Revision Cloud",
}
TEXT_KINDS = ("note", "street", "address")


def seen(drawing):
    """A model point as its view sees it: in plan, or in a section's or elevation's frame."""
    from tetragon.detailing import view_frame

    return view_frame(drawing)[0]


def note_origin(annotation, drawing):
    """Where a note's first line starts in its view: its point, moved by its offset on
    paper."""
    scale = drawing.get("scale", 100)
    (x, y), (ox, oy) = seen(drawing)(annotation["points"][0]), annotation.get("offset_mm", (0, 0))
    return (x + ox * scale, y - oy * scale)


def text_box(annotation, drawing):
    """A note's text box in its view, as the live view draws it and its sheet prints it: its
    size on paper times the view's scale (tetragon.detailing.text_box)."""
    from tetragon.detailing import text_box as box

    size = annotation.get("font_mm", 3) * drawing.get("scale", 100)
    return box(annotation, size, note_origin(annotation, drawing))


def annotation_at(drawing, point, tolerance_mm):
    """What a click at a point in the view selects among its annotations, as Revit selects
    them: a note whose text or leader it falls on, else the nearest dimension line, line or
    region edge within the tolerance. The annotation, or None; a region's inside is
    region_at's."""
    from tetragon.detailing import REGIONS
    from tetragon.placing import segment_distance

    to2d = seen(drawing)
    best = None
    for a in drawing.get("annotations", []):
        if a.get("space", "model") != "model" or a["kind"] not in ANNOTATION_NAMES:
            continue
        points = [to2d(p) for p in a["points"]]
        if a["kind"] in TEXT_KINDS:
            x0, y0, x1, y1 = text_box(a, drawing)
            if x0 <= point[0] <= x1 and y0 <= point[1] <= y1:
                return a
            if not a.get("leader"):
                continue
            points = [note_origin(a, drawing)] + [to2d(p) for p in a["leader"]]
        if a["kind"] in REGIONS:
            points = points + points[:1]
        if a["kind"] == "angular_dimension":  # its arc or a witness line
            lines = angular_lines(a, drawing)[:-2]  # not its ticks
            distance = min(
                segment_distance(segment, point)
                for line in lines
                for segment in zip(line, line[1:], strict=False)
            )
            if distance <= tolerance_mm and (best is None or distance < best[0]):
                best = (distance, a)
            continue
        if a["kind"] == "level":  # a spot elevation: its marker and label
            scale = drawing.get("scale", 100)
            x, y = points[0]
            if x - 2 * scale <= point[0] <= x + 12 * scale and y <= point[1] <= y + 6 * scale:
                return a
            continue
        if len(points) < 2:
            continue
        distance = min(
            segment_distance(line, point) for line in zip(points, points[1:], strict=False)
        )
        if distance <= tolerance_mm and (best is None or distance < best[0]):
            best = (distance, a)
    return best[1] if best else None


def region_at(drawing, point):
    """The filled or masking region a click inside selects: the one drawn last, on top."""
    from tetragon.detailing import REGIONS, inside

    to2d = seen(drawing)
    for a in reversed(drawing.get("annotations", [])):
        if a["kind"] in REGIONS and inside(point, [to2d(p) for p in a["points"]]):
            return a
    return None


def annotation_lines(annotation, drawing):
    """The polylines a selected annotation is highlighted by, in its view: a note's box and
    leader."""
    from tetragon.detailing import REGIONS

    to2d = seen(drawing)
    points = [to2d(p) for p in annotation["points"]]
    if annotation["kind"] in TEXT_KINDS:
        x0, y0, x1, y1 = text_box(annotation, drawing)
        lines = [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]]
        if annotation.get("leader"):
            lines.append(
                [note_origin(annotation, drawing)] + [to2d(p) for p in annotation["leader"]]
            )
        return lines
    if annotation["kind"] in REGIONS:
        return [points + points[:1]]
    if annotation["kind"] == "level":
        from tetragon.detailing import spot_marker

        return spot_marker(*points[0], drawing.get("scale", 100))[0]
    if annotation["kind"] == "angular_dimension":
        return angular_lines(annotation, drawing)
    return [points]


def angular_lines(annotation, drawing):
    """An angular dimension's polylines in its view, as the live view draws it at its scale:
    its arc, its witness lines, then its two ticks (tetragon.detailing.angular)."""
    from tetragon.detailing import angular

    to2d = seen(drawing)
    drawn = angular([to2d(p) for p in annotation["points"]], drawing.get("scale", 100))
    return [drawn["arc"], *drawn["witnesses"], *drawn["ticks"]]


def annotation_moved(annotation, dx, dy, drawing=None):
    """An annotation moved by Revit's Move (MV): all its points, a note's leader with it, by
    (dx, dy) in its view (`drawing`'s: in plan without one)."""
    from tetragon.detailing import depth_of, view_frame

    to2d, to3d = view_frame(drawing or {})

    def shifted(points):
        moved = []
        for p in points:
            x, y = to2d(p)
            q = to3d((x + dx, y + dy), depth_of(drawing or {}, p))
            moved.append([round(v, 3) for v in q] if len(p) > 2 else [round(v, 3) for v in q[:2]])
        return moved

    moved = dict(annotation, points=shifted(annotation["points"]))
    if annotation.get("leader"):
        moved["leader"] = shifted(annotation["leader"])
    return moved


def annotation_copied(drawing, annotation, dx, dy):
    """Revit's Copy (CO) of an annotation: moved in its view, as a new one of it."""
    from tetragon.placing import annotation_id

    return dict(
        annotation_moved(annotation, dx, dy, drawing), id=annotation_id(drawing, annotation["kind"])
    )


def with_annotation(drawing, annotation, remove=False):
    """The drawing with an annotation put in place of the one of its id (or added), or
    removed."""
    rows = [a for a in drawing.get("annotations", []) if a["id"] != annotation["id"]]
    if not remove:
        index = next(
            (
                i
                for i, a in enumerate(drawing.get("annotations", []))
                if a["id"] == annotation["id"]
            ),
            len(rows),
        )
        rows.insert(index, annotation)
    return {**drawing, "annotations": rows}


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
