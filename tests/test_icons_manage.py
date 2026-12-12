"""The Manage tab's icons, the app commands only the menus show and the workbench's own
commands follow the ribbon's icon system (tests/icon_system.py)."""

from icon_system import broken, panel_icons

APP = (
    "ribbon-repeat",
    "ribbon-zoom-fit",
    "ribbon-zoom-all",
    "ribbon-zoom-region",
    "ribbon-zoom-out",
)
WORKBENCH = (
    "Tetragon_Open",
    "Tetragon_Build",
    "Tetragon_Inspect",
    "Tetragon_Audit",
    "Tetragon_SetupEnvironment",
)


def test_manage_app_and_workbench_icons_follow_the_icon_system():
    icons = panel_icons("Manage", ("Project", "Design Options", "Settings"))
    icons += list(APP + WORKBENCH)
    assert "ribbon-open" in icons and "Tetragon_Studio" in icons
    assert broken(icons) == {}
