"""The Tetragon workbench's ribbon, laid out as Revit's: tabs, their panels and buttons.

Standard library only. Each button is (FreeCAD command, Revit's label, icon name), large: its
icon over its label. A fourth item SMALL makes it one of Revit's small buttons, icon and label
in a row, stacked three to a column (see columns). The icons are in freecad/Tetragon/icons and
recoloured for FreeCAD's theme. A button in MENUS is a split button, as Revit's Paste: a click
runs it, its arrow opens a menu of more. Tabs hold only what works.
"""

SMALL = "small"

RIBBON = (
    (
        "Architecture",
        (
            (
                "Build",
                (
                    ("Tetragon_Wall", "Wall", "ribbon-wall"),
                    ("Tetragon_Door", "Door", "ribbon-door"),
                    ("Tetragon_Window", "Window", "ribbon-window"),
                    ("Tetragon_Component", "Component", "ribbon-component"),
                    ("Tetragon_Column", "Column", "ribbon-column"),
                    ("Tetragon_Roof", "Roof", "ribbon-roof"),
                    ("Tetragon_Dormer", "Dormer", "ribbon-dormer"),
                    ("Tetragon_ExtrudedRoof", "Roof by\nExtrusion", "ribbon-extruded-roof"),
                    ("Tetragon_Floor", "Floor", "ribbon-floor"),
                    ("Tetragon_Ceiling", "Ceiling", "ribbon-ceiling"),
                    ("Tetragon_DefinesSlope", "Defines\nSlope", "ribbon-defines-slope", SMALL),
                    ("Tetragon_Gutter", "Gutter", "ribbon-gutter", SMALL),
                    ("Tetragon_Sweep", "Sweep", "ribbon-sweep", SMALL),
                    ("Tetragon_Drain", "Drain", "ribbon-drain", SMALL),
                    ("Tetragon_DoorPanel", "Door\nPanel", "ribbon-door-panel", SMALL),
                    ("Tetragon_CurtainPanel", "Curtain\nPanel", "ribbon-curtain-panel", SMALL),
                    ("Tetragon_CurtainGrid", "Curtain\nGrid", "ribbon-curtain-grid", SMALL),
                ),
            ),
            (
                "Circulation",
                (
                    ("Tetragon_Stair", "Stair", "ribbon-stair"),
                    ("Tetragon_Railing", "Railing", "ribbon-railing"),
                    ("Tetragon_Ramp", "Ramp", "ribbon-ramp"),
                ),
            ),
            (
                "Opening",
                (
                    ("Tetragon_OpeningByFace", "By\nFace", "ribbon-opening-by-face"),
                    ("Tetragon_Shaft", "Shaft", "ribbon-shaft"),
                    ("Tetragon_WallOpening", "Wall", "ribbon-wall-opening"),
                    ("Tetragon_VerticalOpening", "Vertical", "ribbon-vertical-opening"),
                ),
            ),
            (
                "Model",
                (
                    ("Tetragon_ModelLine", "Model\nLine", "ribbon-model-line"),
                    ("Tetragon_ModelText", "Model\nText", "ribbon-model-text"),
                    ("Tetragon_PlaceGroup", "Model\nGroup", "ribbon-model-group"),
                ),
            ),
            (
                "Room & Area",
                (
                    ("Tetragon_Room", "Room", "ribbon-room"),
                    ("Tetragon_RoomSeparator", "Room Separator", "ribbon-room-separator", SMALL),
                ),
            ),
            (
                "Datum",
                (
                    ("Tetragon_Level", "Level", "ribbon-level", SMALL),
                    ("Tetragon_Grid", "Grid", "ribbon-grid", SMALL),
                ),
            ),
        ),
    ),
    (
        "Annotate",
        (
            (
                "Dimension",
                (
                    ("Tetragon_Dimension", "Aligned", "ribbon-dimension"),
                    ("Tetragon_AngularDimension", "Angular", "ribbon-angular-dimension"),
                    ("Tetragon_SpotElevation", "Spot\nElevation", "ribbon-spot-elevation"),
                ),
            ),
            (
                "Detail",
                (
                    ("Tetragon_DetailLine", "Detail\nLine", "ribbon-detail-line"),
                    ("Tetragon_FilledRegion", "Region", "ribbon-filled-region"),
                    ("Tetragon_DetailComponent", "Component", "ribbon-detail-component"),
                    ("Tetragon_RepeatingDetail", "Repeating\nDetail", "ribbon-repeating-detail"),
                    ("Tetragon_Legend", "Legend", "ribbon-legend"),
                    ("Tetragon_RevisionCloud", "Revision\nCloud", "ribbon-revision-cloud"),
                    ("Tetragon_DetailGroup", "Detail\nGroup", "ribbon-detail-group"),
                ),
            ),
            (
                "Tag",
                (
                    ("Tetragon_Tag", "Tag by\nCategory", "ribbon-tag"),
                    ("Tetragon_TagAll", "Tag\nAll", "ribbon-tag-all"),
                    ("Tetragon_ElementKeynote", "Element\nKeynote", "ribbon-element-keynote"),
                    ("Tetragon_UserKeynote", "User\nKeynote", "ribbon-user-keynote"),
                    ("Tetragon_KeynoteLegend", "Keynote\nLegend", "ribbon-keynote-legend"),
                ),
            ),
            ("Text", (("Tetragon_Text", "Text", "ribbon-text"),)),
        ),
    ),
    (
        "Massing & Site",
        (
            (
                "Conceptual Mass",
                (("Tetragon_InPlaceMass", "In-Place\nMass", "ribbon-in-place-mass"),),
            ),
            (
                "Model by Face",
                (
                    ("Tetragon_CurtainSystem", "Curtain\nSystem", "ribbon-curtain-system"),
                    ("Tetragon_WallByFace", "Wall", "ribbon-wall-by-face"),
                    ("Tetragon_FloorByFace", "Floor", "ribbon-floor-by-face"),
                    ("Tetragon_RoofByFace", "Roof", "ribbon-roof-by-face"),
                    ("Tetragon_UpdateToFace", "Update\nto Face", "ribbon-update-to-face"),
                ),
            ),
            (
                "Model Site",
                (
                    ("Tetragon_Toposurface", "Toposurface", "ribbon-toposurface"),
                    ("Tetragon_Tree", "Tree", "ribbon-tree"),
                    ("Tetragon_Hedge", "Hedge", "ribbon-hedge"),
                    ("Tetragon_Lawn", "Lawn", "ribbon-lawn"),
                ),
            ),
        ),
    ),
    (
        "View",
        (
            (
                "Graphics",
                (
                    ("Tetragon_VisibilityGraphics", "Visibility/\nGraphics", "ribbon-visibility"),
                    ("Tetragon_Shaded", "Shaded", "ribbon-shaded", SMALL),
                    ("Tetragon_Wireframe", "Wireframe", "ribbon-wireframe", SMALL),
                ),
            ),
            (
                "Create",
                (
                    ("Tetragon_Default3DView", "Default\n3D View", "ribbon-3d"),
                    ("Tetragon_FloorPlan", "Floor\nPlan", "ribbon-plan"),
                    ("Tetragon_CeilingPlan", "Ceiling\nPlan", "ribbon-ceiling-plan"),
                    ("Tetragon_Elevation", "Elevation", "ribbon-elevation"),
                    ("Tetragon_Section", "Section", "ribbon-section"),
                    ("Tetragon_Callout", "Callout", "ribbon-callout"),
                    ("Tetragon_DuplicateView", "Duplicate\nView", "ribbon-duplicate-view"),
                    ("Tetragon_ScopeBox", "Scope\nBox", "ribbon-scope-box"),
                    ("Tetragon_Schedule", "Schedules", "ribbon-schedule"),
                ),
            ),
            (
                "Sheet Composition",
                (
                    ("Tetragon_Sheet", "Sheet", "ribbon-sheet"),
                    ("Tetragon_PlaceView", "Place\nView", "ribbon-place-view"),
                    ("Tetragon_Matchline", "Matchline", "ribbon-matchline"),
                ),
            ),
            (
                "Temporary Hide/Isolate",
                (
                    ("Tetragon_HideElement", "Hide\nElement", "ribbon-hide", SMALL),
                    (
                        "Tetragon_IsolateElement",
                        "Isolate\nElement",
                        "ribbon-isolate-element",
                        SMALL,
                    ),
                    ("Tetragon_HideCategory", "Hide\nCategory", "ribbon-hide-category", SMALL),
                    (
                        "Tetragon_IsolateCategory",
                        "Isolate\nCategory",
                        "ribbon-isolate-category",
                        SMALL,
                    ),
                    ("Tetragon_ResetTemporary", "Reset", "ribbon-reset-temporary", SMALL),
                ),
            ),
            (
                "Hide in View",
                (
                    ("Tetragon_HideInView", "Hide\nElements", "ribbon-hide-in-view", SMALL),
                    ("Tetragon_UnhideInView", "Unhide\nElements", "ribbon-unhide-in-view", SMALL),
                    (
                        "Tetragon_RevealHidden",
                        "Reveal Hidden\nElements",
                        "ribbon-reveal-hidden",
                        SMALL,
                    ),
                ),
            ),
            (
                "Windows",
                (
                    ("Tetragon_Browser", "Project\nBrowser", "Tetragon_Browser"),
                    ("Tetragon_Properties", "Properties", "ribbon-properties"),
                ),
            ),
        ),
    ),
    (
        "Modify",
        (
            (
                "Select",
                (
                    ("Tetragon_Modify", "Modify", "ribbon-modify"),
                    (
                        "Tetragon_SelectAllInstances",
                        "Select All\nInstances",
                        "ribbon-instances",
                        SMALL,
                    ),
                    ("Tetragon_Filter", "Filter", "ribbon-filter", SMALL),
                    (
                        "Tetragon_SelectPrevious",
                        "Select\nPrevious",
                        "ribbon-select-previous",
                        SMALL,
                    ),
                ),
            ),
            (
                "View",
                (
                    ("Tetragon_SelectionBox", "Selection\nBox", "ribbon-selection-box", SMALL),
                    ("Tetragon_SectionBox", "Section Box\nOff", "ribbon-section-box-off", SMALL),
                ),
            ),
            (
                "Properties",
                (
                    ("Tetragon_Properties", "Properties", "ribbon-properties"),
                    ("Tetragon_TypeProperties", "Type\nProperties", "ribbon-type"),
                ),
            ),
            (
                "Clipboard",
                (
                    ("Tetragon_Paste", "Paste", "ribbon-paste"),
                    ("Tetragon_CopyToClipboard", "Copy to\nClipboard", "ribbon-clipboard", SMALL),
                    ("Tetragon_MatchType", "Match Type", "ribbon-match-type", SMALL),
                ),
            ),
            (
                "Geometry",
                (
                    ("Tetragon_JoinGeometry", "Join", "ribbon-join-geometry"),
                    ("Tetragon_Paint", "Paint", "ribbon-paint"),
                    ("Tetragon_WallJoins", "Wall\nJoins", "ribbon-wall-joins"),
                    ("Tetragon_Demolish", "Demolish", "ribbon-demolish"),
                ),
            ),
            (
                "Modify Wall",
                (
                    ("Tetragon_AttachTopBase", "Attach Top/Base", "ribbon-attach-top-base", SMALL),
                    ("Tetragon_DetachTopBase", "Detach Top/Base", "ribbon-detach-top-base", SMALL),
                ),
            ),
            (
                "Doors & Windows",
                (
                    ("Tetragon_FlipHand", "Flip Hand", "ribbon-flip-hand", SMALL),
                    ("Tetragon_FlipFacing", "Flip Facing", "ribbon-flip-facing", SMALL),
                ),
            ),
            (
                "Mode",
                (
                    ("Tetragon_EditFamily", "Edit\nFamily", "ribbon-edit-family"),
                    ("Tetragon_EditBoundary", "Edit\nBoundary", "ribbon-edit-boundary"),
                ),
            ),
            (
                "Modify",
                (
                    ("Tetragon_Align", "Align", "ribbon-align", SMALL),
                    ("Tetragon_Offset", "Offset", "ribbon-offset", SMALL),
                    ("Tetragon_Move", "Move", "ribbon-move", SMALL),
                    ("Tetragon_Copy", "Copy", "ribbon-copy", SMALL),
                    ("Tetragon_Rotate", "Rotate", "ribbon-rotate", SMALL),
                    ("Tetragon_Mirror", "Mirror", "ribbon-mirror", SMALL),
                    ("Tetragon_Trim", "Trim/\nExtend", "ribbon-trim", SMALL),
                    ("Tetragon_Split", "Split\nElement", "ribbon-split", SMALL),
                    ("Tetragon_Array", "Array", "ribbon-array", SMALL),
                    ("Tetragon_Pin", "Pin", "ribbon-pin", SMALL),
                    ("Tetragon_Unpin", "Unpin", "ribbon-unpin", SMALL),
                    ("Tetragon_Delete", "Delete", "ribbon-delete", SMALL),
                    ("Tetragon_Undo", "Undo", "ribbon-undo", SMALL),
                    ("Tetragon_Redo", "Redo", "ribbon-redo", SMALL),
                ),
            ),
            (
                "Create",
                (
                    ("Tetragon_CreateGroup", "Create\nGroup", "ribbon-create-group", SMALL),
                    ("Tetragon_EditGroup", "Edit\nGroup", "ribbon-edit-group", SMALL),
                    ("Tetragon_UpdateGroup", "Update\nGroup", "ribbon-update-group", SMALL),
                    ("Tetragon_Ungroup", "Ungroup", "ribbon-ungroup", SMALL),
                    (
                        "Tetragon_CreateSimilar",
                        "Create\nSimilar",
                        "ribbon-create-similar",
                        SMALL,
                    ),
                ),
            ),
        ),
    ),
    (
        "Manage",
        (
            (
                "Project",
                (
                    ("Tetragon_OpenProject", "Open", "ribbon-open"),
                    ("Tetragon_Studio", "Studio", "Tetragon_Studio"),
                    ("Tetragon_Families", "Families", "Tetragon_Families"),
                    ("Tetragon_Package", "Package", "Tetragon_Package"),
                ),
            ),
            (
                "Design Options",
                (
                    ("Tetragon_DesignOptions", "Design\nOptions", "ribbon-design-options"),
                    ("Tetragon_AddToSet", "Add to\nSet", "ribbon-add-to-set"),
                ),
            ),
            (
                "Settings",
                (
                    ("Tetragon_KeyboardShortcuts", "Keyboard\nShortcuts", "ribbon-keys"),
                    ("Tetragon_RevitNavigation", "Revit\nNavigation", "ribbon-navigation"),
                ),
            ),
        ),
    ),
)


# Split buttons' menus, as Revit's Paste drop-down (named as view_tools.SHORTCUTS names them).
MENUS = {
    "Tetragon_DuplicateView": (
        "Tetragon_DuplicateView",
        "Tetragon_DuplicateViewDetailing",
        "Tetragon_DuplicateDependent",
    ),
    # Revit's Mirror - Draw Axis and - Pick Axis; Array, linear and radial; and the trims.
    "Tetragon_Mirror": ("Tetragon_Mirror", "Tetragon_MirrorPickAxis"),
    # Revit's Paint and Split Face.
    "Tetragon_Paint": ("Tetragon_Paint", "Tetragon_SplitFace"),
    # Revit's Join: Join Geometry, Unjoin Geometry, Switch Join Order.
    "Tetragon_JoinGeometry": (
        "Tetragon_JoinGeometry",
        "Tetragon_UnjoinGeometry",
        "Tetragon_SwitchJoinOrder",
    ),
    "Tetragon_Array": ("Tetragon_Array", "Tetragon_ArrayRadial"),
    "Tetragon_Trim": ("Tetragon_Trim", "Tetragon_TrimSingle", "Tetragon_TrimMultiple"),
    # Revit's Component: a library family on a wall, or a kitchen's or bathroom's fixture.
    "Tetragon_Component": (
        "Tetragon_Component",
        "Tetragon_Fixture",
        "Tetragon_ModelInPlace",
        "Tetragon_InPlaceBlend",
        "Tetragon_InPlaceRevolve",
    ),
    # Revit's Select All Instances: In Entire Project, Visible in View.
    "Tetragon_SelectAllInstances": ("Tetragon_SelectAllInstances", "Tetragon_SelectAllVisible"),
    # Revit's Railing: Sketch Path, Place on Stair.
    "Tetragon_Railing": ("Tetragon_Railing", "Tetragon_RailingOnStair"),
    # Revit's Region: Filled Region, Masking Region.
    "Tetragon_FilledRegion": ("Tetragon_FilledRegion", "Tetragon_MaskingRegion"),
    # Revit's Component: a library symbol, or a Detail Item family drawn from the view.
    # and a profile family (sweep, cornice, gutter) sketched in it, as the Family Editor does.
    "Tetragon_DetailComponent": (
        "Tetragon_DetailComponent",
        "Tetragon_CreateDetailFamily",
        "Tetragon_CreateProfileFamily",
    ),
    # Revit's Detail Group: Place Detail Group, Create Group.
    "Tetragon_DetailGroup": ("Tetragon_DetailGroup", "Tetragon_CreateDetailGroup"),
    "Tetragon_Paste": (
        "Tetragon_Paste",
        "Tetragon_PasteAlignedLevels",
        "Tetragon_PasteAlignedCurrentView",
        "Tetragon_PasteAlignedPickedLevel",
    ),
}


# The icons of the commands without a ribbon button, for the Tetragon menus, the split
# buttons' menus and FreeCAD's Customize dialog. Each command has its own icon; a command in
# neither the ribbon nor here is one of the workbench's own, drawn as icons/<command>.svg.
ICONS = {
    "Tetragon_Repeat": "ribbon-repeat",
    "Tetragon_PasteAlignedLevels": "ribbon-paste-levels",
    "Tetragon_PasteAlignedCurrentView": "ribbon-paste-view",
    "Tetragon_PasteAlignedPickedLevel": "ribbon-paste-picked",
    "Tetragon_ZoomToFit": "ribbon-zoom-fit",
    "Tetragon_ZoomAllToFit": "ribbon-zoom-all",
    "Tetragon_ZoomRegion": "ribbon-zoom-region",
    "Tetragon_ZoomOut": "ribbon-zoom-out",
    "Tetragon_HiddenLine": "ribbon-hidden-line",
    "Tetragon_ConsistentColors": "ribbon-consistent-colors",
    "Tetragon_DuplicateViewDetailing": "ribbon-duplicate-detailing",
    "Tetragon_DuplicateDependent": "ribbon-duplicate-dependent",
    "Tetragon_MaskingRegion": "ribbon-masking-region",
    "Tetragon_CreateDetailGroup": "ribbon-create-detail-group",
    "Tetragon_CreateDetailFamily": "ribbon-create-detail-family",
    "Tetragon_CreateProfileFamily": "ribbon-create-profile-family",
    "Tetragon_RailingOnStair": "ribbon-railing-stair",
    "Tetragon_WallReveal": "ribbon-wall-reveal",
    "Tetragon_MultistoryStairs": "ribbon-multistory-stairs",
    "Tetragon_MirrorPickAxis": "ribbon-mirror-pick",
    "Tetragon_UnjoinGeometry": "ribbon-unjoin-geometry",
    "Tetragon_SplitFace": "ribbon-split-face",
    "Tetragon_SwitchJoinOrder": "ribbon-switch-join-order",
    "Tetragon_ArrayRadial": "ribbon-array-radial",
    "Tetragon_TrimSingle": "ribbon-trim-single",
    "Tetragon_TrimMultiple": "ribbon-trim-multiple",
    "Tetragon_Fixture": "ribbon-fixture",
    "Tetragon_ModelInPlace": "ribbon-model-in-place",
    "Tetragon_InPlaceBlend": "ribbon-in-place-blend",
    "Tetragon_InPlaceRevolve": "ribbon-in-place-revolve",
    "Tetragon_SelectAllVisible": "ribbon-instances-visible",
    "Tetragon_SnapEndpoints": "ribbon-snap-endpoints",
    "Tetragon_SnapMidpoints": "ribbon-snap-midpoints",
    "Tetragon_SnapIntersections": "ribbon-snap-intersections",
    "Tetragon_SnapNearest": "ribbon-snap-nearest",
    "Tetragon_ModifySubElements": "ribbon-modify-sub-elements",
    "Tetragon_SnapPerpendicular": "ribbon-snap-perpendicular",
    "Tetragon_SnapsOff": "ribbon-snaps-off",
    "Tetragon_SnapOverrideOff": "ribbon-snap-override-off",
}


# Revit's contextual tab, after Modify while a tool runs or elements are selected: "Modify |
# Place Wall" with the Draw panel's ways to draw that the tool takes, and Finish and Cancel Edit
# Mode for a sketch; "Modify | Walls" with what the selection's categories take.
DRAW_BUTTONS = {
    "line": ("Tetragon_DrawLine", "Line", "ribbon-draw-line", SMALL),
    "arc": ("Tetragon_DrawArc", "Start-End-Radius Arc", "ribbon-draw-arc", SMALL),
    "center_arc": ("Tetragon_DrawCenterArc", "Center-ends Arc", "ribbon-draw-center-arc", SMALL),
    "spiral": ("Tetragon_DrawSpiral", "Spiral Full-Step", "ribbon-draw-spiral", SMALL),
    "risers": ("Tetragon_DrawRisers", "Riser Lines", "ribbon-draw-risers", SMALL),
    "rectangle": ("Tetragon_DrawRectangle", "Rectangle", "ribbon-draw-rectangle", SMALL),
    "pick_lines": ("Tetragon_DrawPickLines", "Pick Lines", "ribbon-pick-lines", SMALL),
    "pick_walls": ("Tetragon_DrawPickWalls", "Pick Walls", "ribbon-pick-walls", SMALL),
}
DRAW_COMMANDS = {button[0]: mode for mode, button in DRAW_BUTTONS.items()}
MODE_BUTTONS = (
    ("Tetragon_FinishEditMode", "Finish\nEdit Mode", "ribbon-finish-edit"),
    ("Tetragon_CancelEditMode", "Cancel\nEdit Mode", "ribbon-cancel-edit"),
)
SELECTION_PANELS = {
    "wall": (
        ("Modify Wall", (("Tetragon_AttachTopBase", "Attach Top/Base", "ribbon-attach-top-base",
                          SMALL),
                         ("Tetragon_DetachTopBase", "Detach Top/Base", "ribbon-detach-top-base",
                          SMALL),
                         ("Tetragon_WallJoins", "Wall Joins", "ribbon-wall-joins", SMALL),
                         ("Tetragon_FlipFacing", "Flip", "ribbon-flip-facing", SMALL),
                         ("Tetragon_WallReveal", "Reveal", "ribbon-wall-reveal", SMALL))),
    ),
    "door": (
        ("Modify Door", (("Tetragon_FlipHand", "Flip Hand", "ribbon-flip-hand", SMALL),
                         ("Tetragon_FlipFacing", "Flip Facing", "ribbon-flip-facing", SMALL))),
    ),
    "stair": (("Multistory Stairs", (("Tetragon_MultistoryStairs", "Select\nLevels",
                                       "ribbon-multistory-stairs"),)),),
    "slab": (("Mode", (("Tetragon_EditBoundary", "Edit\nBoundary", "ribbon-edit-boundary"),)),
             ("Shape Editing", (("Tetragon_ModifySubElements", "Modify\nSub Elements",
                                  "ribbon-modify-sub-elements"),
                                 ("Tetragon_Drain", "Add\nDrain", "ribbon-drain")))),
    "ceiling": (("Mode", (("Tetragon_EditBoundary", "Edit\nBoundary", "ribbon-edit-boundary"),)),),
    "roof": (
        ("Mode", (("Tetragon_EditBoundary", "Edit\nFootprint", "ribbon-edit-boundary"),
                  ("Tetragon_DefinesSlope", "Defines\nSlope", "ribbon-defines-slope"))),
    ),
}  # fmt: skip
SELECTION_PANELS["window"] = (
    ("Doors & Windows", (("Tetragon_FlipHand", "Flip Hand", "ribbon-flip-hand", SMALL),)),
    ("Mode", (("Tetragon_EditFamily", "Edit\nFamily", "ribbon-edit-family"),)),
)
# The contextual buttons' icons, for FreeCAD's menus (the static ribbon's are its buttons').
ICONS.update({button[0]: button[2] for button in (*DRAW_BUTTONS.values(), *MODE_BUTTONS)})


def tool_context(title, modes=(), sketch=False):
    """A running tool's contextual tab: (its title, its panels): the Draw panel with the ways
    to draw it takes, and for a sketch, Finish and Cancel Edit Mode."""
    panels = []
    if modes:
        panels.append(("Draw", tuple(DRAW_BUTTONS[mode] for mode in modes)))
    if sketch:
        panels.append(("Mode", MODE_BUTTONS))
    return title, tuple(panels)


def selection_context(kinds):
    """The selection's contextual tab, or None when its categories take nothing of their own:
    "Modify | Walls" for one category, "Modify | Multi-Select" for several, with the panels
    of each category (once each)."""
    from tetragon.live import CATEGORIES

    kinds = [k for k in CATEGORIES if k in set(kinds)]
    panels, seen = [], set()
    for kind in kinds:
        for name, buttons in SELECTION_PANELS.get(kind, ()):
            key = (name, tuple(b[0] for b in buttons))
            if key not in seen:
                seen.add(key)
                panels.append((name, buttons))
    if not panels:
        return None
    title = f"Modify | {CATEGORIES[kinds[0]]}" if len(kinds) == 1 else "Modify | Multi-Select"
    return title, tuple(panels)


def size(button):
    """A button's size: "large" (icon over label) or SMALL."""
    return button[3] if len(button) > 3 else "large"


def columns(buttons):
    """A panel's buttons as Revit lays them out, left to right: each large button its own
    column, small ones stacked in columns of up to three. Each column is (size, buttons)."""
    laid = []
    for button in buttons:
        if size(button) == SMALL and laid and laid[-1][0] == SMALL and len(laid[-1][1]) < 3:
            laid[-1][1].append(button)
        else:
            laid.append((size(button), [button]))
    return [(kind, tuple(stack)) for kind, stack in laid]


def icon(command):
    """The icon a command shows wherever FreeCAD lists it: its ribbon button's, so the menus
    agree with the ribbon, else its own."""
    for _, panels in RIBBON:
        for _, buttons in panels:
            for button in buttons:
                if button[0] == command:
                    return button[2]
    return ICONS.get(command, command)


def commands():
    """Every command the ribbon runs, once each: its buttons' and their menus'."""
    buttons = [button[0] for _, panels in RIBBON for _, buttons in panels for button in buttons]
    return list(dict.fromkeys(buttons + [c for b in buttons for c in MENUS.get(b, ())]))
