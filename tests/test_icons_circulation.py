"""Architecture › Circulation, Room & Area and Datum's icons follow the ribbon's icon system
(tests/icon_system.py)."""

from icon_system import broken, panel_icons


def test_circulation_room_and_datum_icons_follow_the_icon_system():
    icons = panel_icons("Architecture", ("Circulation", "Room & Area", "Datum"))
    assert "ribbon-stair" in icons and "ribbon-railing-stair" in icons  # a split button's entry
    assert broken(icons) == {}
