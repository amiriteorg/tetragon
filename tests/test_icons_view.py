"""The View tab's icons follow the ribbon's icon system (tests/icon_system.py), with the
visual styles and temporary hide/isolate commands that only the menus show."""

from icon_system import broken, panel_icons

PANELS = ("Graphics", "Create", "Sheet Composition", "Temporary Hide/Isolate", "Windows")
MENU_ONLY = (
    "ribbon-hidden-line",
    "ribbon-consistent-colors",
    "ribbon-isolate-element",
    "ribbon-hide-category",
    "ribbon-hide-in-view",
    "ribbon-unhide-in-view",
)


def test_view_icons_follow_the_icon_system():
    icons = panel_icons("View", PANELS) + list(MENU_ONLY)
    assert "ribbon-section" in icons and "ribbon-duplicate-detailing" in icons
    assert broken(icons) == {}
