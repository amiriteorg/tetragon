"""The Annotate tab's icons follow the ribbon's icon system (tests/icon_system.py)."""

from icon_system import broken, panel_icons


def test_annotate_icons_follow_the_icon_system():
    icons = panel_icons("Annotate", ("Dimension", "Detail", "Tag", "Text"))
    assert "ribbon-dimension" in icons and "ribbon-masking-region" in icons
    assert broken(icons) == {}
