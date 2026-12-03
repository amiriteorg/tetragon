"""Grid lines as Revit draws them: their names, and where they show in sections and
elevations. Standard library only; plan coordinates in millimetres."""

import math
import re

# How far off square to a section or elevation a grid may run and still show in it as a line.
SQUARE_DEG = 15


def next_name(grids):
    """The name Revit gives the next grid: the last grid's name counted on (1, 2, 3; A, B, C;
    Z then AA; a prefix kept: G1 then G2), skipping names taken, or 1 for the first."""
    if not grids:
        return "1"
    taken = {g["name"] for g in grids}
    name = grids[-1]["name"]
    for _ in range(1000):
        name = following(name)
        if name not in taken:
            return name
    raise ValueError("No free grid name after " + grids[-1]["name"])


def following(name):
    """The name after `name`: its trailing number plus one (zeros kept: 01 then 02), or its
    trailing letters counted on as a spreadsheet's columns (Z then AA); else `name` + 1."""
    match = re.fullmatch(r"(.*?)(\d+)", name)
    if match:
        prefix, digits = match.groups()
        return f"{prefix}{int(digits) + 1:0{len(digits)}d}"
    match = re.fullmatch(r"(.*?)([A-Z]+|[a-z]+)", name)
    if match:
        prefix, letters = match.groups()
        base = ord("A") if letters.isupper() else ord("a")
        number = 0
        for letter in letters:
            number = number * 26 + ord(letter) - base + 1
        number += 1
        counted = ""
        while number:
            number, rest = divmod(number - 1, 26)
            counted = chr(base + rest) + counted
        return prefix + counted
    return name + "1"


def crossing(grid, axis, at):
    """Where a grid shows in a section or elevation looking along `axis` ("x" or "y"): the plan
    coordinate across the view (x in a view along y, y in one along x) where the grid's line
    meets the plane `axis` = `at`. None for a grid more than SQUARE_DEG off square to the
    view: Revit shows a grid face-on there, not as a line."""
    (x0, y0), (x1, y1) = grid["start"], grid["end"]
    dx, dy = x1 - x0, y1 - y0
    along = abs(dy if axis == "y" else dx) / math.hypot(dx, dy)
    if along < math.cos(math.radians(SQUARE_DEG)):
        return None
    if axis == "y":
        return x0 + dx * (at - y0) / dy
    return y0 + dy * (at - x0) / dx


def renamed(grids, name, new):
    """Revit's grid renamed in its bubble: the record of the grid named `name`, named `new`
    (spaces trimmed). Raises ValueError for a name another grid has or one a bubble can't
    hold (1 to 10 characters, as the schema keeps them)."""
    grid = next((g for g in grids if g["name"] == name), None)
    if grid is None:
        raise ValueError(f"There is no grid {name}")
    new = new.strip()
    if not 1 <= len(new) <= 10:
        raise ValueError("A grid's name is 1 to 10 characters")
    if new != name and any(g["name"] == new for g in grids):
        raise ValueError(f"Grid {new} exists already: each grid has a name of its own")
    return {**grid, "name": new}
