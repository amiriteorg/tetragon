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
                    ("Tetragon_Floor", "Floor", "ribbon-floor"),
                    ("Tetragon_Ceiling", "Ceiling", "ribbon-ceiling"),
                    ("Tetragon_DefinesSlope", "Defines\nSlope", "ribbon-defines-slope", SMALL),
                    ("Tetragon_Gutter", "Gutter", "ribbon-gutter", SMALL),
                    ("Tetragon_Sweep", "Sweep", "ribbon-sweep", SMALL),
                ),
            ),
            (
                "Circulation",
                (
                    ("Tetragon_Stair", "Stair", "ribbon-stair"),
                    ("Tetragon_Railing", "Railing", "ribbon-railing"),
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
                    ("Tetragon_RevisionCloud", "Revision\nCloud", "ribbon-revision-cloud"),
                ),
            ),
            ("Tag", (("Tetragon_Tag", "Tag by\nCategory", "ribbon-tag"),)),
            ("Text", (("Tetragon_Text", "Text", "ribbon-text"),)),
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
                    ("Tetragon_Schedule", "Schedules", "ribbon-schedule"),
                ),
            ),
            (
                "Sheet Composition",
                (
                    ("Tetragon_Sheet", "Sheet", "ribbon-sheet"),
                    ("Tetragon_PlaceView", "Place\nView", "ribbon-place-view"),
                ),
            ),
            (
                "Temporary Hide/Isolate",
                (
                    ("Tetragon_HideElement", "Hide\nElement", "ribbon-hide", SMALL),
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
                "Modify Door",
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
                    ("Tetragon_Delete", "Delete", "ribbon-delete", SMALL),
                    ("Tetragon_Undo", "Undo", "ribbon-undo", SMALL),
                    ("Tetragon_Redo", "Redo", "ribbon-redo", SMALL),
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
    "Tetragon_DuplicateView": ("Tetragon_DuplicateView", "Tetragon_DuplicateViewDetailing"),
    # Revit's Railing: Sketch Path, Place on Stair.
    "Tetragon_Railing": ("Tetragon_Railing", "Tetragon_RailingOnStair"),
    # Revit's Region: Filled Region, Masking Region.
    "Tetragon_FilledRegion": ("Tetragon_FilledRegion", "Tetragon_MaskingRegion"),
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
    "Tetragon_IsolateElement": "ribbon-isolate-element",
    "Tetragon_HideCategory": "ribbon-hide-category",
    "Tetragon_HideInView": "ribbon-hide-in-view",
    "Tetragon_UnhideInView": "ribbon-unhide-in-view",
    "Tetragon_HiddenLine": "ribbon-hidden-line",
    "Tetragon_ConsistentColors": "ribbon-consistent-colors",
    "Tetragon_DuplicateViewDetailing": "ribbon-duplicate-detailing",
    "Tetragon_MaskingRegion": "ribbon-masking-region",
    "Tetragon_RailingOnStair": "ribbon-railing-stair",
}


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
