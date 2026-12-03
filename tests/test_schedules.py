import csv
import io

import pytest

from tetragon import schedules
from tetragon.models import Project


def house():
    """Two levels: four walls, two windows of one type and a wider one, a door, a floor with a
    stair hole, and two rooms."""

    def wall(id, start, end, storey="ground"):
        return {"kind": "wall", "id": id, "storey": storey, "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}  # fmt: skip

    def window(id, host, offset, width=1000, storey="ground", name=""):
        return {"kind": "window", "id": id, "storey": storey, "host": host, "offset_mm": offset,
                "width_mm": width, "height_mm": 1200, "sill_mm": 900, "name": name}  # fmt: skip

    return Project.model_validate(
        {
            "id": "house",
            "name": "House",
            "storeys": [
                {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000},
                {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
            ],
            "elements": [
                wall("s", [0, 0], [6000, 0]),
                wall("n", [6000, 4000], [0, 4000]),
                wall("s1", [0, 0], [6000, 0], "first"),
                window("w2", "s", 4000, name="W2"),
                window("w1", "s", 800, name="W1"),
                window("w3", "s1", 800, width=1500, storey="first"),
                {
                    "kind": "door",
                    "id": "d1",
                    "storey": "ground",
                    "host": "n",
                    "offset_mm": 2000,
                    "width_mm": 1000,
                    "height_mm": 2100,
                    "name": "D1",
                },
                {
                    "kind": "slab",
                    "id": "floor",
                    "storey": "first",
                    "thickness_mm": 200,
                    "base_mm": -200,
                    "outline": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]],
                    "openings": [[[1000, 1000], [2000, 1000], [2000, 3000], [1000, 3000]]],
                },
            ],
            "rooms": [
                {
                    "id": "hall",
                    "name": "Hall",
                    "storey": "ground",
                    "outline": [[0, 0], [2000, 0], [2000, 4000], [0, 4000]],
                },
                {
                    "id": "living",
                    "name": "Living",
                    "storey": "ground",
                    "outline": [[2000, 0], [6000, 0], [6000, 4000], [2000, 4000]],
                },
            ],
        }
    ).model_dump(mode="json")


def column(schedule, label):
    return [c["label"] for c in schedule["columns"]].index(label)


def test_a_project_offers_the_schedules_it_has_elements_for():
    assert schedules.available(house()) == [
        ("door", "Door Schedule"),
        ("window", "Window Schedule"),
        ("wall", "Wall Schedule"),
        ("slab", "Floor Schedule"),
        ("room", "Room Schedule"),
    ]


def test_a_window_schedule_lists_each_window_by_level_then_mark_as_revit_itemizes():
    schedule = schedules.table(house(), "window")
    assert schedule["title"] == "Window Schedule" and schedule["itemize"]
    assert [row["ids"] for row in schedule["rows"]] == [["w1"], ["w2"], ["w3"]]
    first = schedule["rows"][0]["cells"]
    assert first[column(schedule, "Mark")] == "W1"
    assert first[column(schedule, "Level")] == "Ground"
    assert first[column(schedule, "Type")] == "1000 x 1200 mm"
    assert first[column(schedule, "Head Height")] == "2100"
    assert first[column(schedule, "Host")] == "s"
    assert schedule["total"] == "Grand total: 3"


def test_without_itemize_a_row_is_a_type_with_its_count_and_blank_where_they_differ():
    schedule = schedules.table(house(), "window", itemize=False)
    assert not schedule["itemize"]
    rows = schedule["rows"]
    assert [(row["ids"], row["count"]) for row in rows] == [(["w1", "w2"], 2), (["w3"], 1)]
    assert rows[0]["cells"][column(schedule, "Mark")] == ""  # W1 and W2
    assert rows[0]["cells"][column(schedule, "Width")] == "1000"
    text = schedules.delimited(schedule)
    header = next(r for r in csv.reader(io.StringIO(text)) if r and r[0] == "Mark")
    assert header[-1] == "Count" and "Width (mm)" in header
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[2][header.index("Width (mm)")] == "1000"  # whole mm, as the schedule shows


def test_walls_floors_and_rooms_measure_their_length_and_area_and_total_them():
    project = house()
    walls = schedules.table(project, "wall")
    south = next(r for r in walls["rows"] if r["ids"] == ["s"])
    assert south["cells"][column(walls, "Length")] == "6000"
    # 6 × 3 m less two 1 × 1.2 m windows.
    assert south["cells"][column(walls, "Area")] == "15.60 m²"
    # 15.60, 15.90 (a 1 × 2.1 m door) and 16.20 (a 1.5 × 1.2 m window) m².
    assert walls["total"] == "Grand total: 3   Length: 18000   Area: 47.70 m²"
    floors = schedules.table(project, "slab")
    assert floors["rows"][0]["cells"][column(floors, "Area")] == "22.00 m²"  # 24 less the hole
    rooms = schedules.table(project, "room")
    assert [r["cells"][0] for r in rooms["rows"]] == ["Hall", "Living"]
    assert rooms["rows"][1]["cells"][column(rooms, "Area")] == "16.00 m²"
    assert rooms["total"].endswith("Area: 24.00 m²")


def test_editing_a_mark_changes_that_window_and_a_width_every_window_of_its_type():
    project = house()
    (record,) = schedules.edited(project, "window", ["w1"], "name", " W-01 ")["elements"]
    assert record["id"] == "w1" and record["name"] == "W-01"
    widths = schedules.edited(project, "window", ["w1"], "width_mm", "1 100")["elements"]
    assert [(r["id"], r["width_mm"]) for r in widths] == [("w2", 1100), ("w1", 1100)]
    (head,) = schedules.edited(project, "window", ["w3"], "head", "2200,5")["elements"]
    assert head["sill_mm"] == 1000.5
    rooms = schedules.edited(project, "room", ["hall"], "name", "Entrance")
    assert rooms == {"elements": [], "rooms": [dict(project["rooms"][0], name="Entrance")]}
    with pytest.raises(ValueError, match="Width: enter a number"):
        schedules.edited(project, "window", ["w1"], "width_mm", "wide")
    with pytest.raises(ValueError, match="can't be edited"):
        schedules.edited(project, "wall", ["s"], "length", "5000")
    with pytest.raises(ValueError, match="needs a name"):
        schedules.edited(project, "room", ["hall"], "name", " ")
    with pytest.raises(ValueError, match="above 0"):
        schedules.edited(project, "window", ["w1"], "width_mm", "0")
    # What `tetragon apply` checks.
    changed = {r["id"]: r for r in widths}
    elements = [changed.get(e["id"], e) for e in project["elements"]]
    Project.model_validate(dict(project, elements=elements))
