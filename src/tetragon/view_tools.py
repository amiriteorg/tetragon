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
    ("Tetragon_Floor", "Floor", "F, L", "Sketch a floor's boundary; Enter finishes it"),
    ("Tetragon_Component", "Component", "C, M", "Place a door, window or balcony family on a wall"),
    ("Tetragon_Column", "Column", "C, L", "Place columns: click where each stands; Space turns it"),
    (
        "Tetragon_Fixture",
        "Fixture",
        "",
        "Place kitchen and bathroom fixtures: near a wall, its back to the wall and its side to "
        "a corner or the unit beside it; Space turns it",
    ),
    ("Tetragon_Railing", "Railing", "", "Sketch a railing's path; Enter finishes it"),
    (
        "Tetragon_Ceiling",
        "Ceiling",
        "C, E",
        "Place a ceiling: click inside the walls of a room, or tick Sketch and draw its boundary",
    ),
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
    (
        "Tetragon_Roof",
        "Roof",
        "R, F",
        "Roof by Footprint: two corners along an edge, then its width",
    ),
    (
        "Tetragon_ExtrudedRoof",
        "Roof by Extrusion",
        "",
        "A roof drawn in section and run along a line: click its start and end, then its side "
        "for the span; Shape and Rise in the Options Bar",
    ),
    (
        "Tetragon_Dormer",
        "Dormer",
        "",
        "Place a dormer: click on a roof slope where its front goes; it opens the roof",
    ),
    (
        "Tetragon_Ramp",
        "Ramp",
        "",
        "A ramp by its run: click the middle of its foot, then its head; Width and Rise in the "
        "Options Bar",
    ),
    (
        "Tetragon_WallOpening",
        "Wall Opening",
        "",
        "A rectangular hole through a wall: click its two sides on the wall; Height and Sill in "
        "the Options Bar",
    ),
    (
        "Tetragon_OpeningByFace",
        "Opening by Face",
        "",
        "Sketch an opening over a roof, cut square to its slope: a skylight's well",
    ),
    (
        "Tetragon_VerticalOpening",
        "Vertical Opening",
        "",
        "Sketch an opening over a roof, cut straight down through it: a chimney's or shaft's hole",
    ),
    (
        "Tetragon_Shaft",
        "Shaft",
        "",
        "Cut a shaft through the floors and ceilings up to a level: sketch its outline",
    ),
    (
        "Tetragon_Toposurface",
        "Toposurface",
        "",
        "Model the site's ground from points: click each at the Elevation typed, Enter to finish",
    ),
    (
        "Tetragon_Tree",
        "Tree",
        "",
        "Plant a tree on the site: its species and crown in the Options Bar, then click",
    ),
    (
        "Tetragon_Hedge",
        "Hedge",
        "",
        "A hedge on the site: click along its line, Enter finishes it",
    ),
    (
        "Tetragon_Lawn",
        "Lawn",
        "",
        "A lawn on the site: sketch its outline, the first point again closes it",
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
    (
        "Tetragon_MirrorPickAxis",
        "Mirror - Pick Axis",
        "M, M",
        "Mirror the selection about a line you click: a wall's face, a jamb or a grid",
    ),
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
        "Tetragon_TagAll",
        "Tag All Not Tagged",
        "",
        "Tag every door, window or other element of the categories chosen on this plan that "
        "has no tag yet; the tags follow their elements",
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
        "Tetragon_DetailComponent",
        "Detail Component",
        "",
        "Place a detail component in this view: a timber or steel section, a brick, a block, "
        "insulation or a gutter, from the Type Selector",
    ),
    (
        "Tetragon_RepeatingDetail",
        "Repeating Detail",
        "",
        "Lay a detail component along a line in this view, as brick or block coursing: two "
        "clicks",
    ),
    (
        "Tetragon_CreateDetailFamily",
        "Create Detail Family",
        "",
        "Save this view's detail lines and filled regions as a detail family: click two "
        "corners of a window round them, then name it; place it with Component",
    ),
    (
        "Tetragon_CreateProfileFamily",
        "Create Profile Family",
        "",
        "Save a profile sketched in this view's detail lines as a sweep, cornice or gutter "
        "family, or an outline sketched in a plan as a form family: click two corners of a "
        "window round its closed lines, then its insertion point, then name it; place it with "
        "Sweep, or a form with Component",
    ),
    (
        "Tetragon_DetailGroup",
        "Place Detail Group",
        "",
        "Place another instance of a detail group in this view, or any seen the same way: "
        "choose the group and its rotation, then click where its origin goes",
    ),
    (
        "Tetragon_CreateDetailGroup",
        "Create Detail Group",
        "",
        "Group this view's detailing: click two corners of a window round the detail lines, "
        "regions, components and text to group, then name it",
    ),
    (
        "Tetragon_Legend",
        "Legend",
        "",
        "Place a legend keying this view's fill patterns, line styles and detail components; "
        "it keeps its size on paper",
    ),
    (
        "Tetragon_ElementKeynote",
        "Element Keynote",
        "",
        "Keynote an element in this plan: its Keynote type parameter, boxed, with a leader; it "
        "follows the element",
    ),
    (
        "Tetragon_UserKeynote",
        "User Keynote",
        "",
        "Keynote what you click with a key from the keynote table, boxed, with a leader",
    ),
    (
        "Tetragon_KeynoteLegend",
        "Keynote Legend",
        "",
        "Place a legend of this view's keynotes: each key beside its text, kept up to date",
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
        "Tetragon_TrimSingle",
        "Trim/Extend Single Element",
        "",
        "Click a boundary, then a wall's part to keep: it runs to the boundary",
    ),
    (
        "Tetragon_TrimMultiple",
        "Trim/Extend Multiple Elements",
        "",
        "Click a boundary, then the part to keep of each wall to run to it",
    ),
    (
        "Tetragon_EditBoundary",
        "Edit Boundary",
        "",
        "Edit a floor's or ceiling's boundary or a roof's footprint: move, add or remove its "
        "corners",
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
        "Tetragon_Paint",
        "Paint",
        "",
        "Paint a wall's face with a material from the Options Bar: click the wall on the side "
        "to paint",
    ),
    (
        "Tetragon_SplitFace",
        "Split Face",
        "",
        "Paint part of a wall's face: click where the part starts and ends along the wall, on "
        "the side to paint, up to the Options Bar's Height",
    ),
    (
        "Tetragon_JoinGeometry",
        "Join Geometry",
        "J, G",
        "Join two elements where they meet: click the one that cuts, then the one it cuts (a "
        "column then a floor, a roof then a wall)",
    ),
    (
        "Tetragon_UnjoinGeometry",
        "Unjoin Geometry",
        "",
        "Unjoin two elements: click one, then the other; neither cuts the other",
    ),
    (
        "Tetragon_SwitchJoinOrder",
        "Switch Join Order",
        "",
        "Make the other of two joined elements cut: click one, then the other",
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
        "Click an edge of a roof by footprint to make it slope, or stand as a gable; or a "
        "floor's edge to slope it by the Options Bar's Slope %",
    ),
    (
        "Tetragon_ModelInPlace",
        "Model In-Place",
        "",
        "Model a one-off element in the project, an extrusion: sketch its outline, its height "
        "the Options Bar's",
    ),
    (
        "Tetragon_InPlaceBlend",
        "Blend",
        "",
        "Model in place a blend: sketch its base boundary, then its top with as many corners; "
        "it lofts between them up the Options Bar's Height",
    ),
    (
        "Tetragon_InPlaceRevolve",
        "Revolve",
        "",
        "Model in place a revolve: click its axis, then its radius; the Options Bar's Profile "
        "(dome, cone, cylinder) turns about it up to its Height",
    ),
    (
        "Tetragon_InPlaceMass",
        "In-Place Mass",
        "",
        "Model a massing shape in the project: sketch its outline, its height the Options Bar's; "
        "seen through, it holds curtain systems on its faces and stays out of drawings and renders",
    ),
    (
        "Tetragon_CurtainSystem",
        "Curtain System",
        "",
        "Click faces of an in-place form or mass (near an edge: its side; inside: its top), then "
        "Enter: a curtain grid on them, bays no larger than the Options Bar's Spacing",
    ),
    (
        "Tetragon_WallByFace",
        "Wall by Face",
        "",
        "Click the sides of an in-place form or mass (near an edge), then Enter: a wall of the "
        "Type Selector's type on each, its Location Line on the face",
    ),
    (
        "Tetragon_FloorByFace",
        "Floor by Face",
        "",
        "Click inside an in-place form or mass: a floor of the Type Selector's type at each "
        "level it spans, its boundary the form's section there",
    ),
    (
        "Tetragon_UpdateToFace",
        "Update to Face",
        "",
        "Make the selected walls, floors and roofs made by face again from their form or mass as "
        "it is now",
    ),
    (
        "Tetragon_RoofByFace",
        "Roof by Face",
        "",
        "Click inside an in-place form or mass: a flat roof of the Type Selector's type on its "
        "top, its underside on it",
    ),
    (
        "Tetragon_ModifySubElements",
        "Modify Sub Elements",
        "",
        "Click near a floor's corner to stand it at the Options Bar's Elevation above the "
        "floor: the floor warps through its corners (0 puts it back)",
    ),
    (
        "Tetragon_Drain",
        "Drain",
        "",
        "Click on a floor where its drain goes: its top layer falls to it by the Options Bar's "
        "Depth (on a drain: take it away)",
    ),
    (
        "Tetragon_CurtainPanel",
        "Curtain Panel",
        "",
        "Click a curtain wall's bay to make its panels the Options Bar's Panel: Solid (an opaque "
        "spandrel), Empty or Glass",
    ),
    (
        "Tetragon_CurtainGrid",
        "Curtain Grid",
        "",
        "Click along a curtain wall to place a vertical grid line there, its mullion and panels "
        "following; with Remove, take away the grid line nearest the click",
    ),
    (
        "Tetragon_DoorPanel",
        "Door Panel",
        "",
        "Click a curtain wall's bay to make it a glazed door (single or double), or glass again",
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
    (
        "Tetragon_ArrayRadial",
        "Radial Array",
        "",
        "Copies of the selection round a centre: the centre, then the start and end rays",
    ),
    ("Tetragon_Section", "Section", "S, C", "Draw a section line in a plan; its view opens"),
    (
        "Tetragon_Elevation",
        "Elevation",
        "E, V",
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
        "Tetragon_DuplicateDependent",
        "Duplicate as Dependent",
        "",
        "Duplicate this view as a dependent: it shows this view, with its own crop and sheet, "
        "and follows its changes",
    ),
    (
        "Tetragon_Matchline",
        "Matchline",
        "",
        "Place matchlines on this view (or its parent) where its dependent views meet, each "
        "side labelled with the sheet the other part is on",
    ),
    (
        "Tetragon_ScopeBox",
        "Scope Box",
        "",
        "Draw a scope box in a plan, two corners: views put on it in Properties crop to it",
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
        "Tetragon_FlipHand",
        "Flip Hand",
        "",
        "Swap the side the selected doors are hinged on, and mirror the selected windows' panes",
    ),
    (
        "Tetragon_MultistoryStairs",
        "Multistory Stairs",
        "",
        "Repeat the selected stair on each level up to a top level you choose, with its railings",
    ),
    (
        "Tetragon_WallReveal",
        "Wall Reveal",
        "",
        "Cut a horizontal groove along the selected walls' face: its height above the base, size "
        "and face in the dialog",
    ),
    ("Tetragon_FlipFacing", "Flip Facing", "",
     "Swap the side the selected doors open to; turn selected walls round, exterior to interior"),
    (
        "Tetragon_Pin",
        "Pin",
        "P, N",
        "Pin the selected elements where they are: Move, Rotate, Align, Trim and Delete leave "
        "them until they are unpinned",
    ),
    ("Tetragon_Unpin", "Unpin", "U, P", "Unpin the selected elements, so they can move again"),
    (
        "Tetragon_CreateGroup",
        "Create Group",
        "G, P",
        "Make the selected elements one model group, with the doors and windows their walls "
        "host; Place Model Group places it again",
    ),
    (
        "Tetragon_Ungroup",
        "Ungroup",
        "",
        "Free the selected elements' group instances: their members become plain elements",
    ),
    (
        "Tetragon_EditGroup",
        "Edit Group",
        "",
        "Edit the selected model group instance: a click selects one of its members to change; "
        "Update Group finishes, updating the group's other instances",
    ),
    (
        "Tetragon_UpdateGroup",
        "Update Group",
        "",
        "After editing one instance of a model group, rebuild its other instances from it, "
        "each where it stands (Revit's Finish Edit Group); it ends Edit Group too",
    ),
    (
        "Tetragon_ModelLine",
        "Model Line",
        "L, I",
        "Draw model lines on this level, point after point (Enter to finish), in a line style: "
        "every view of the level and its sections and elevations show them",
    ),
    (
        "Tetragon_ModelText",
        "Model Text",
        "",
        "Place letters built in 3D: a house number or sign on a facade, or text lying in plan",
    ),
    (
        "Tetragon_PlaceGroup",
        "Place Model Group",
        "",
        "Place another instance of a model group: choose the group and its rotation, then click "
        "where its origin goes",
    ),
    (
        "Tetragon_CreateSimilar",
        "Create Similar",
        "C, S",
        "Place another element of the selected one's type: its tool starts with that type",
    ),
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
        "Tetragon_RevealHidden",
        "Reveal Hidden Elements",
        "R, H",
        "Show the hidden elements in magenta, to select and unhide them (EU); again to hide them",
    ),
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
    (
        "Tetragon_SelectAllVisible",
        "Select All Instances: Visible in View",
        "",
        "Select every element of the selected elements' types that the view in front shows",
    ),
    (
        "Tetragon_Filter",
        "Filter",
        "",
        "Narrow the selection to the categories ticked, as Revit's Filter",
    ),
    (
        "Tetragon_SelectPrevious",
        "Select Previous",
        "Ctrl+Left",
        "Select again what was selected before",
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
    # The contextual tab's Draw panel and Mode (tetragon.ribbon.tool_context).
    ("Tetragon_DrawLine", "Line", "", "Draw by lines: click each point"),
    ("Tetragon_DrawArc", "Start-End-Radius Arc", "",
     "Draw a curved wall: click its start, its end, then how far its middle bulges"),
    ("Tetragon_DrawCenterArc", "Center-ends Arc", "",
     "Draw a curved run: click its centre, then the middle of its foot, then of its head"),
    ("Tetragon_DrawSpiral", "Spiral Full-Step", "",
     "Draw a spiral stair: click its centre, then its first riser's outer end"),
    ("Tetragon_DrawRisers", "Riser Lines", "",
     "Sketch a stair by its riser lines: click each from its left end to its right, in "
     "climbing order; Enter or Finish places it"),
    ("Tetragon_DrawRectangle", "Rectangle", "", "Draw a rectangle: click two opposite corners"),
    ("Tetragon_DrawPickLines", "Pick Lines", "",
     "Draw along lines you click: walls' faces or centre lines, jambs, grids"),
    ("Tetragon_DrawPickWalls", "Pick Walls", "", "Draw round walls you click, in order"),
    ("Tetragon_FinishEditMode", "Finish Edit Mode", "", "Finish the sketch and save it"),
    ("Tetragon_CancelEditMode", "Cancel Edit Mode", "", "Leave the sketch without saving it"),
    # Revit's snap overrides, for the running tool's next click.
    ("Tetragon_SnapEndpoints", "Snap to Endpoints", "S, E",
     "The next click snaps only to ends, in three times the reach"),
    ("Tetragon_SnapMidpoints", "Snap to Midpoints", "S, M",
     "The next click snaps only to midpoints, in three times the reach"),
    ("Tetragon_SnapIntersections", "Snap to Intersections", "S, I",
     "The next click snaps only to where lines cross, in three times the reach"),
    ("Tetragon_SnapNearest", "Snap to Nearest", "S, N",
     "The next click snaps onto the nearest line: a wall's, an element's edge or a grid"),
    ("Tetragon_SnapPerpendicular", "Snap to Perpendicular", "S, P",
     "The next click snaps to the foot of the perpendicular from the last point"),
    ("Tetragon_SnapsOff", "Snaps Off", "S, O", "The next click takes the point as picked"),
    ("Tetragon_SnapOverrideOff", "Turn Override Off", "S, S", "Snap as usual again"),
)  # fmt: skip

# The snap override each of those commands sets (tetragon.placing.SNAP_OVERRIDES; None: off).
SNAP_COMMANDS = {
    "Tetragon_SnapEndpoints": "endpoint",
    "Tetragon_SnapMidpoints": "midpoint",
    "Tetragon_SnapIntersections": "intersection",
    "Tetragon_SnapNearest": "nearest",
    "Tetragon_SnapPerpendicular": "perpendicular",
    "Tetragon_SnapsOff": "off",
    "Tetragon_SnapOverrideOff": None,
}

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


# Revit's Reveal Hidden Elements draws what is hidden in this colour, and frames the view in it.
REVEAL_COLOR = (0.75, 0.0, 0.6)


class RevealHidden:
    """Revit's Reveal Hidden Elements (RH) for one model: while it is on, the hidden elements
    show, in REVEAL_COLOR, to be selected and unhidden; off, those still hidden hide again.

    `revealed` is the ids shown because they were hidden. Each call returns the ids whose look
    changes: to show tinted, to show as they are, or to hide.
    """

    def __init__(self):
        self.revealed = None  # off; a list while on

    @property
    def active(self):
        return self.revealed is not None

    def reveal(self, ids, visible):
        """Turn it on: the ids of these elements not visible, to show tinted."""
        visible = set(visible)
        self.revealed = [id for id in ids if id not in visible]
        return list(self.revealed)

    def hidden(self, ids):
        """These were hidden while it is on: they stay shown, tinted (Revit's EH in this mode).
        The ids to tint."""
        if not self.active:
            return []
        ids = [id for id in ids if id not in self.revealed]
        self.revealed.extend(ids)
        return ids

    def unhidden(self, ids):
        """These were shown for good (Unhide in View, a category shown in Visibility/Graphics,
        Reset): they keep showing, as they are. The ids to restyle."""
        if not self.active:
            return []
        ids = set(ids)
        back = [id for id in self.revealed if id in ids]
        self.revealed = [id for id in self.revealed if id not in ids]
        return back

    def conceal(self):
        """Turn it off: the ids to hide again."""
        hide, self.revealed = self.revealed or [], None
        return hide

    def summary(self):
        if not self.active:
            return ""
        count = len(self.revealed)
        return (
            f"Reveal Hidden Elements: {count} hidden element{'s' if count != 1 else ''} in "
            "magenta. Unhide in View (EU) shows one for good; RH again hides the rest."
        )


# ---------------------------------------------------------------- selection


def drag_mode(start, end):
    """Revit's selection box: dragged left to right it is a window, taking what lies wholly
    inside it; right to left a crossing, taking what it touches."""
    return "window" if end[0] >= start[0] else "crossing"


def boxed(outlines, corner, other, crossing=False):
    """The ids a selection box between two screen corners takes, in `outlines`' order: each
    id's outline is a list of screen polylines ([(x, y), …]; a closed one ends where it
    starts). A window takes an outline wholly inside the box; a crossing one the box touches:
    a point inside it, an edge across it, or the box inside a closed outline."""
    from tetragon.placing import inside, segment_crossing

    x0, x1 = sorted((corner[0], other[0]))
    y0, y1 = sorted((corner[1], other[1]))
    box = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    edges = list(zip(box, box[1:] + box[:1], strict=True))

    def within(p):
        return x0 <= p[0] <= x1 and y0 <= p[1] <= y1

    out = []
    for id, lines in outlines.items():
        points = [p for line in lines for p in line]
        if not points:
            continue
        if not crossing:
            if all(within(p) for p in points):
                out.append(id)
            continue
        touched = any(within(p) for p in points)
        touched = touched or any(
            segment_crossing((a, b), edge) is not None
            for line in lines
            for a, b in zip(line, line[1:], strict=False)
            for edge in edges
        )
        touched = touched or any(
            len(line) > 3 and tuple(line[0]) == tuple(line[-1]) and inside(line[:-1], box[0])
            for line in lines
        )
        if touched:
            out.append(id)
    return out


def combined(current, picked, how=None):
    """A selection after picking `picked`, as Revit's keys have it: Ctrl ("add") adds them,
    Shift ("remove") takes them out, else they are the selection. Ids in order, once each."""
    if how == "add":
        return list(dict.fromkeys([*current, *picked]))
    if how == "remove":
        gone = set(picked)
        return [id for id in current if id not in gone]
    return list(dict.fromkeys(picked))


def tab_groups(hit_ids, chains=None, instances=None):
    """What Revit's Tab selects in turn under the cursor: the nearest element, then, for a
    wall, the chain of walls joined to it (`chains`: a wall's id to its chain's ids), then
    each element behind it. A model group's member comes after its whole instance
    (`instances`: a member's id to its instance's ids), as a click selects the group and Tab
    a member of it. Each a list of ids, once each."""
    groups = []
    for id in hit_ids:
        for group in ((instances or {}).get(id) or [], [id], (chains or {}).get(id) or []):
            if group and group not in groups:
                groups.append(list(group))
    return groups


def filter_rows(elements, ids):
    """Revit's Filter for a selection: (kind, category name, count) of each kind in it, in
    category order."""
    ids = set(ids)
    counts = {}
    for element in elements:
        if element["id"] in ids:
            counts[element["kind"]] = counts.get(element["kind"], 0) + 1
    return [(kind, name, counts[kind]) for kind, name in CATEGORIES.items() if kind in counts]


def filtered(elements, ids, kinds):
    """The ids of the selection whose kinds are ticked in the Filter."""
    kinds, ids = set(kinds), set(ids)
    return [e["id"] for e in elements if e["id"] in ids and e["kind"] in kinds]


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
        if drawing.get("rotation_deg"):
            # Revit's rotated view: its camera turned about z as its sheet turns the model
            # (by -rotation_deg), so it reads as the sheet does. Its crop region is measured in
            # the turned frame: the live view shows it uncropped.
            spec["rotation_deg"] = drawing["rotation_deg"]
            for key in ("crop_axes", "crop_region", "crop", "crop_visible"):
                spec.pop(key, None)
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
                # View depth to the level, as Revit's default view range (a slab's top shows),
                # or its View Depth below it; down to its Underlay level, drawn halftone
                # (tetragon.view_graphics.live_ids).
                bottom = level["elevation_mm"] + (drawing.get("view_depth_mm") or 0)
                underlay = next((s for s in storeys if s["id"] == drawing.get("underlay")), None)
                if underlay is not None:
                    bottom = min(bottom, underlay["elevation_mm"])
                spec["clips"].append(((0, 0, 1), bottom - 1))
        return spec
    if kind == "axonometric":
        spec.update(direction=(-1, 1, -1), style="Shaded")
        return spec
    axis = drawing["axis"]
    direction = (-sign, 0, 0) if axis == "x" else (0, -sign, 0) if axis == "y" else (0, 0, -sign)
    angle = drawing.get("angle_deg") or 0.0
    if angle:
        # An oblique view (tetragon.oblique) looks along its axis turned by its angle; its
        # cut's distance is the same, measured along the turned direction.
        from tetragon.oblique import turn_point

        spec["axis_direction"] = direction  # its camera: the axis view's, turned
        direction = (*turn_point(direction[:2], angle, 9), 0)
        spec["angle_deg"] = angle
        # Its crop region is measured in its turned frame: the live view shows it uncropped.
        for key in ("crop_axes", "crop_region", "crop", "crop_visible"):
            spec.pop(key, None)
    spec["direction"] = direction
    if kind == "section":
        point = {"x": (position, 0, 0), "y": (0, position, 0), "z": (0, 0, position)}[axis]
        if angle:
            point = (*turn_point(point[:2], angle), point[2])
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
    if math.hypot(dx * (t1 - t0), dy * (t1 - t0)) < 1e-6:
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
    polylines: a square at an end, a triangle at a midpoint, a cross where lines cross, an
    hourglass on a line, a grid, a level or another element's edge (Revit's Nearest), a right
    angle at a perpendicular's foot and a plus on a line's extension; nothing for an angle,
    the orthogonal or the increment."""
    x, y = point
    low, high, left, right = y - size, y + size, x - size, x + size
    if what == "endpoint":
        return [[(left, low), (right, low), (right, high), (left, high), (left, low)]]
    if what == "midpoint":
        return [[(left, low), (right, low), (x, high), (left, low)]]
    if what == "intersection":
        return [[(left, low), (right, high)], [(left, high), (right, low)]]
    if what in ("on wall", "on grid", "on level", "nearest"):
        return [[(left, high), (right, high), (left, low), (right, low), (left, high)]]
    if what == "perpendicular":
        return [[(left, high), (left, low), (right, low)], [(left, y), (x, y), (x, low)]]
    if what == "extension":
        return [[(left, y), (right, y)], [(x, low), (x, high)]]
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
    (start, end) or None, "label_at", "labels_at": [points], "justify": "LEFT", "RIGHT" or
    "CENTER"}]"""
    xmin, ymin, xmax, ymax = box
    clear, out_of_heads = 2 * size, 5 * size
    oblique = [d for d in project.get("drawings", []) if d.get("angle_deg")]
    if oblique:
        # An oblique view's marker is its axis view's in its turned frame (tetragon.oblique),
        # turned back: each on its own, the others as before.
        from tetragon.oblique import turn_point

        square = {**project, "drawings": [d for d in project["drawings"]
                                          if not d.get("angle_deg")]}  # fmt: skip
        out = view_markers(square, box, size, reach, cut_mm, plan)
        corners = [(x, y) for x in (xmin, xmax) for y in (ymin, ymax)]
        for drawing in oblique:
            angle = drawing["angle_deg"]
            turned = [turn_point(c, -angle) for c in corners]
            frame_box = (min(p[0] for p in turned), min(p[1] for p in turned),
                         max(p[0] for p in turned), max(p[1] for p in turned))  # fmt: skip
            axis_view = {k: v for k, v in drawing.items() if k != "angle_deg"}
            for marker in view_markers({**project, "drawings": [axis_view]}, frame_box, size,
                                       reach, cut_mm, plan):  # fmt: skip
                back = dict(marker)
                back["heads"] = [tuple(turn_point(h, angle)) for h in marker["heads"]]
                back["labels_at"] = [tuple(turn_point(h, angle)) for h in marker["labels_at"]]
                back["label_at"] = tuple(turn_point(marker["label_at"], angle))
                back["look"] = tuple(turn_point(marker["look"], angle, 9))
                if marker["line"]:
                    back["line"] = tuple(tuple(turn_point(h, angle)) for h in marker["line"])
                out.append(back)
        return out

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
            # Its name beside both heads, on the side away from where it looks.
            side = (-look[0], -look[1])
            label_at, justify = marker_label(start, side, size)
            end_label_at, _ = marker_label(end, side, size)
            labels_at = [label_at, end_label_at]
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
            labels_at = [label_at]
        if key in markers:
            known = markers[key]
            known["drawings"].append(drawing["id"])
            if drawing["title"] not in known["titles"]:
                known["titles"].append(drawing["title"])
            continue
        markers[key] = dict(marker, drawings=[drawing["id"]], titles=[drawing["title"]],
                            look=look, label_at=label_at, labels_at=labels_at,
                            justify=justify)  # fmt: skip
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
    """Revit's room tags for a floor plan's level: (point, name, area in m²); a numbered
    room's name has its number on the line under it, as Revit's room tag shows both."""
    tags = []
    for room in project.get("rooms", []):
        if room["storey"] != level:
            continue
        outline = room["outline"]
        point = room.get("label_position") or (
            sum(x for x, _ in outline) / len(outline),
            sum(y for _, y in outline) / len(outline),
        )
        name = f"{room['name']}\n{room['number']}" if room.get("number") else room["name"]
        tags.append((tuple(point), name, round(polygon_area(outline) / 1e6, 1)))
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

    if drawing.get("angle_deg"):  # an oblique view: its axis view's, in its turned frame
        from tetragon.oblique import turn_point

        angle = drawing["angle_deg"]
        axis_view = {k: v for k, v in drawing.items() if k != "angle_deg"}
        return view_point(axis_view, turn_point(list(point), -angle, 9),
                          turn_point(list(direction), -angle, 9))  # fmt: skip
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

    if drawing.get("angle_deg"):  # an oblique view: its axis view's, its grids turned
        from tetragon.oblique import turn_point

        angle = drawing["angle_deg"]
        grids = [dict(g, start=turn_point(g["start"], -angle), end=turn_point(g["end"], -angle))
                 for g in project.get("grids", [])]  # fmt: skip
        axis_view = {k: v for k, v in drawing.items() if k != "angle_deg"}
        return section_snap(point, axis_view, {**project, "grids": grids}, tolerance, start)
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
    "tag": "Tag",
    "street": "Text",
    "address": "Text",
    "level": "Spot Elevation",
    "party_line": "Line",
    "section_marker": "Section",
    "filled_region": "Filled Region",
    "masking_region": "Masking Region",
    "detail_line": "Detail Lines",
    "revision_cloud": "Revision Cloud",
    "detail_component": "Detail Component",
    "repeating_detail": "Repeating Detail",
    "legend": "Legend",
    "keynote": "Keynote",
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


def annotation_at(drawing, point, tolerance_mm, families=None):
    """What a click at a point in the view selects among its annotations, as Revit selects
    them: a note whose text or leader it falls on, else the nearest dimension line, line or
    region edge within the tolerance. The annotation, or None; a region's inside is
    region_at's."""
    from tetragon.detailing import REGIONS, inside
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
        if a["kind"] == "legend":  # anywhere in its box
            ring = legend_frame(a, drawing)
            if inside(point, ring):
                return a
            continue
        if a["kind"] in ("detail_component", "repeating_detail"):
            # Its symbols: a click inside one's outline, or near one of its lines.
            lines = detail_lines(a, drawing, families)
            if any(inside(point, line) for line in lines if line[0] == line[-1]):
                return a
            distance = min(
                (segment_distance(segment, point)
                 for line in lines for segment in zip(line, line[1:], strict=False)),
                default=math.inf,
            )  # fmt: skip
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


def annotation_lines(annotation, drawing, families=None):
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
    if annotation["kind"] in ("detail_component", "repeating_detail"):
        return detail_lines(annotation, drawing, families)
    if annotation["kind"] == "legend":
        ring = legend_frame(annotation, drawing)
        return [[*ring, ring[0]]]
    return [points]


def legend_frame(annotation, drawing):
    """A legend's box in its view, as the live view draws it at its scale (tetragon.legends)."""
    from tetragon.legends import layout

    scale = drawing.get("scale", 100)
    x, y = seen(drawing)(annotation["points"][0])
    ox, oy = annotation.get("offset_mm", (0, 0))
    x, y = x + ox * scale, y - oy * scale
    return [(x + qx * scale, y + qy * scale) for qx, qy in layout(annotation)["frame"]]


def detail_lines(annotation, drawing, families=None):
    """A detail component's or repeating detail's polylines in its view (tetragon.
    detail_components): its lines, then its solids' and hatched shapes' outlines, closed.
    `families`: the project's detail families (detail_components.family_map)."""
    from tetragon.detail_components import drawn

    points = [seen(drawing)(p) for p in annotation["points"]]
    shapes = drawn(annotation, points, families=families)
    closed = [[*poly, poly[0]] for poly in shapes["solids"] + [p for p, _ in shapes["hatches"]]]
    return [*shapes["lines"], *closed]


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
