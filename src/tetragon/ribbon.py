"""The Tetragon workbench's ribbon, laid out as Revit's: tabs, their panels and buttons.

Standard library only. Each button is (FreeCAD command, Revit's label, icon name); the icons
are in freecad/Tetragon/icons and recoloured for FreeCAD's theme. A button in MENUS is a split
button, as Revit's Paste: a click runs it, its arrow opens a menu of more. Tabs hold only what
works.
"""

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
                    ("Tetragon_Floor", "Floor", "ribbon-floor"),
                    ("Tetragon_Roof", "Roof", "ribbon-roof"),
                    ("Tetragon_DefinesSlope", "Defines\nSlope", "ribbon-defines-slope"),
                    ("Tetragon_Component", "Component", "ribbon-component"),
                    ("Tetragon_Gutter", "Gutter", "ribbon-gutter"),
                    ("Tetragon_Sweep", "Sweep", "ribbon-sweep"),
                ),
            ),
            ("Circulation", (("Tetragon_Stair", "Stair", "ribbon-stair"),)),
            (
                "Room & Area",
                (
                    ("Tetragon_Room", "Room", "ribbon-room"),
                    ("Tetragon_RoomSeparator", "Room Separator", "ribbon-room-separator"),
                ),
            ),
            (
                "Datum",
                (
                    ("Tetragon_Level", "Level", "ribbon-elevation"),
                    ("Tetragon_Grid", "Grid", "ribbon-grid"),
                ),
            ),
        ),
    ),
    (
        "Annotate",
        (
            ("Dimension", (("Tetragon_Dimension", "Aligned", "ribbon-dimension"),)),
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
                    ("Tetragon_Shaded", "Shaded", "ribbon-shaded"),
                    ("Tetragon_Wireframe", "Wireframe", "ribbon-wireframe"),
                ),
            ),
            (
                "Create",
                (
                    ("Tetragon_Default3DView", "Default\n3D View", "ribbon-3d"),
                    ("Tetragon_FloorPlan", "Floor\nPlan", "ribbon-plan"),
                    ("Tetragon_Section", "Section", "ribbon-section"),
                    ("Tetragon_Schedule", "Schedules", "ribbon-schedule"),
                ),
            ),
            ("Sheet Composition", (("Tetragon_Sheet", "Sheet", "ribbon-sheet"),)),
            (
                "Temporary Hide/Isolate",
                (
                    ("Tetragon_HideElement", "Hide\nElement", "ribbon-hide"),
                    ("Tetragon_IsolateCategory", "Isolate\nCategory", "ribbon-visibility"),
                    ("Tetragon_ResetTemporary", "Reset", "ribbon-undo"),
                ),
            ),
            (
                "Windows",
                (
                    ("Tetragon_Browser", "Project\nBrowser", "ribbon-browser"),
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
                    ("Tetragon_Modify", "Modify", "ribbon-navigate"),
                    ("Tetragon_SelectAllInstances", "Select All\nInstances", "ribbon-instances"),
                ),
            ),
            (
                "View",
                (
                    ("Tetragon_SelectionBox", "Selection\nBox", "ribbon-selection-box"),
                    ("Tetragon_SectionBox", "Section Box\nOff", "ribbon-section-box-off"),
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
                    ("Tetragon_CopyToClipboard", "Copy to\nClipboard", "ribbon-clipboard"),
                    ("Tetragon_MatchType", "Match Type", "ribbon-match-type"),
                ),
            ),
            ("Mode", (("Tetragon_EditFamily", "Edit\nFamily", "ribbon-family"),)),
            (
                "Modify",
                (
                    ("Tetragon_Align", "Align", "ribbon-align"),
                    ("Tetragon_Offset", "Offset", "ribbon-offset"),
                    ("Tetragon_Move", "Move", "ribbon-move"),
                    ("Tetragon_Copy", "Copy", "ribbon-copy"),
                    ("Tetragon_Rotate", "Rotate", "ribbon-rotate"),
                    ("Tetragon_Mirror", "Mirror", "ribbon-mirror"),
                    ("Tetragon_Trim", "Trim/\nExtend", "ribbon-trim"),
                    ("Tetragon_Split", "Split\nElement", "ribbon-split"),
                    ("Tetragon_Array", "Array", "ribbon-array"),
                    ("Tetragon_Delete", "Delete", "ribbon-delete"),
                    ("Tetragon_Undo", "Undo", "ribbon-undo"),
                    ("Tetragon_Redo", "Redo", "ribbon-redo"),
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
                    ("Tetragon_Studio", "Studio", "ribbon-studio"),
                    ("Tetragon_Families", "Families", "ribbon-family"),
                    ("Tetragon_Package", "Package", "ribbon-package"),
                ),
            ),
            (
                "Settings",
                (
                    ("Tetragon_KeyboardShortcuts", "Keyboard\nShortcuts", "ribbon-keys"),
                    ("Tetragon_RevitNavigation", "Revit\nNavigation", "ribbon-navigate"),
                ),
            ),
        ),
    ),
)


# Split buttons' menus, as Revit's Paste drop-down (named as view_tools.SHORTCUTS names them).
MENUS = {
    "Tetragon_Paste": (
        "Tetragon_Paste",
        "Tetragon_PasteAlignedLevels",
        "Tetragon_PasteAlignedCurrentView",
        "Tetragon_PasteAlignedPickedLevel",
    ),
}


def commands():
    """Every command the ribbon runs, once each: its buttons' and their menus'."""
    buttons = [
        command for _, panels in RIBBON for _, buttons in panels for command, _, _ in buttons
    ]
    return list(dict.fromkeys(buttons + [c for b in buttons for c in MENUS.get(b, ())]))
