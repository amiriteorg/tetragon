"""Massing & Site's icons follow the ribbon's icon system (tests/icon_system.py)."""

from icon_system import broken, panel_icons


def test_site_icons_follow_the_icon_system():
    icons = panel_icons("Massing & Site", ("Model Site",))
    assert set(icons) == {"ribbon-toposurface", "ribbon-tree", "ribbon-hedge", "ribbon-lawn"}
    assert broken(icons) == {}
