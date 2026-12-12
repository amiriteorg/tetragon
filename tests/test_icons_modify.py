"""The Modify tab's icons follow the ribbon's icon system (tests/icon_system.py). Properties,
on the View tab too, is checked with the View tab's icons."""

from icon_system import broken, panel_icons

PANELS = (
    "Select",
    "View",
    "Properties",
    "Clipboard",
    "Geometry",
    "Modify Wall",
    "Modify Door",
    "Mode",
    "Modify",
)


def test_modify_icons_follow_the_icon_system():
    icons = [icon for icon in panel_icons("Modify", PANELS) if icon != "ribbon-properties"]
    assert "ribbon-move" in icons and "ribbon-paste-levels" in icons
    assert broken(icons) == {}
