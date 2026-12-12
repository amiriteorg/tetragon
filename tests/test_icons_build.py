"""Architecture › Build's icons follow the ribbon's icon system (tests/icon_system.py)."""

from icon_system import broken, missing, panel_icons, referenced


def test_every_icon_the_ribbon_and_menus_name_is_drawn():
    assert missing(referenced()) == []
    assert broken(referenced()) == {}


def test_build_icons_follow_the_icon_system():
    icons = panel_icons("Architecture", ("Build",))
    assert "ribbon-wall" in icons and "ribbon-sweep" in icons
    assert broken(icons) == {}
