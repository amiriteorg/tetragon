"""Every command shows what it does with its own icon: no two ribbon commands share one, no two
icon files are the same drawing, and every command with a keyboard shortcut or menu entry
(view_tools.SHORTCUTS) has one drawn."""

import collections
from pathlib import Path

from tetragon import ribbon, view_tools

ICONS = Path(__file__).resolve().parents[1] / "freecad" / "Tetragon" / "icons"


def drawn(name):
    return (ICONS / f"{name}.svg").exists() or (ICONS / f"{name}.png").exists()


def test_no_two_ribbon_commands_share_an_icon():
    uses = collections.defaultdict(list)
    for command in ribbon.commands():
        uses[ribbon.icon(command)].append(command)
    assert {icon: commands for icon, commands in uses.items() if len(commands) > 1} == {}


def test_no_two_icon_files_are_the_same_drawing():
    drawings = collections.defaultdict(list)
    for path in ICONS.glob("ribbon-*.svg"):
        drawings[" ".join(path.read_text().split())].append(path.stem)
    assert [names for names in drawings.values() if len(names) > 1] == []


def test_every_shortcut_command_has_a_drawn_icon():
    missing = [command for command, *_ in view_tools.SHORTCUTS
               if not drawn(ribbon.icon(command))]  # fmt: skip
    assert missing == []
