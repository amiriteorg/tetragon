import csv
import io
import math

import pytest

from tetragon import live, schedules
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
        ("material", "Material Takeoff"),
        ("area", "Area Schedule (Gross Building)"),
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
    # A named wall is named in the Host column, as Revit names a host; an unnamed one by id.
    project = house()
    next(e for e in project["elements"] if e["id"] == "s")["name"] = "Street facade"
    named = schedules.table(project, "window")["rows"][0]["cells"]
    assert named[column(schedule, "Host")] == "Street facade"
    assert schedule["total"] == "Grand total: 3"


def test_an_unnamed_window_takes_the_mark_the_sheets_tag_it_with_in_natural_order():
    """Revit numbers windows as they're placed; Tetragon's sheets tag them W01, W02 ... in the
    project's order. A window with no name of its own shows that mark in the schedule, and
    marks run in natural order: W100 after W99."""
    project = house()
    first = next(e for e in project["elements"] if e["id"] == "w1")
    for element in project["elements"]:
        if element["kind"] == "window":
            element.pop("name", None)
    project["elements"] += [
        {**first, "id": f"extra_{i}"} for i in range(98)
    ]  # 101 windows, same level and type as w1
    schedule = schedules.table(project, "window")
    marks = [row["cells"][column(schedule, "Mark")] for row in schedule["rows"]]
    by_id = {row["ids"][0]: row["cells"][column(schedule, "Mark")] for row in schedule["rows"]}
    # Windows and doors share one numbering, as on the sheets: the house's door comes first.
    expected = live.opening_marks(project)
    assert all(by_id[id] == expected[id] for id in by_id)
    assert by_id["w1"] == "W02" and by_id["extra_97"] == "W102"
    same_type = [m for m, row in zip(marks, schedule["rows"], strict=True)
                 if row["ids"][0] == "w1" or row["ids"][0].startswith("extra_")]  # fmt: skip
    numbers = [int(m[1:]) for m in same_type]
    assert numbers == sorted(numbers) and numbers[-1] == 102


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
    assert [r["cells"][column(rooms, "Name")] for r in rooms["rows"]] == ["Hall", "Living"]
    assert rooms["rows"][1]["cells"][column(rooms, "Area")] == "16.00 m²"
    assert rooms["total"].endswith("Area: 24.00 m²")


def test_a_material_takeoff_sums_each_materials_area_and_volume_in_walls_and_floors():
    """Revit's Material Takeoff: a cavity wall's two brick leaves count its area once and
    their volume together; a wall without layers is its own material; floors apart."""
    project = house()
    south = next(e for e in project["elements"] if e["id"] == "s")
    south["layers"] = [{"material": "Brick", "thickness_mm": 108},
                       {"material": "Insulation", "thickness_mm": 125},
                       {"material": "Brick", "thickness_mm": 67}]  # fmt: skip
    next(e for e in project["elements"] if e["id"] == "n")["material"] = "Brick"
    takeoff = schedules.table(project, "material", itemize=False)
    assert [r["cells"] for r in takeoff["rows"]] == [
        ["Brick", "Walls", "", "31.50 m²", "7.50 m³"],  # 15.60 × 0.175 + 15.90 × 0.3
        ["Insulation", "Walls", "", "15.60 m²", "1.95 m³"],
        ["Unspecified", "Floors", "", "22.00 m²", "4.40 m³"],
        ["Unspecified", "Walls", "", "16.20 m²", "4.86 m³"],
    ]
    assert takeoff["rows"][0]["ids"] == ["n", "s"] and takeoff["rows"][0]["count"] == 2
    assert takeoff["total"] == "Grand total: 5   Volume: 18.71 m³"
    itemized = schedules.table(project, "material")
    assert [(r["cells"][0], r["cells"][2]) for r in itemized["rows"]][:2] == [
        ("Brick", "n"), ("Brick", "s"),
    ]  # fmt: skip
    csv_text = schedules.delimited(takeoff)
    assert csv_text.splitlines()[1] == "Material,Category,Mark,Area (m²),Volume (m³),Count"
    assert "Brick,Walls,,31.5,7.5,2" in csv_text
    with pytest.raises(ValueError, match="can't be edited"):
        schedules.edited(project, "material", ["s"], "volume", "3")


def test_a_material_takeoff_counts_a_stacked_walls_parts_each_over_its_own_area():
    """A stacked wall (tetragon.stacked_walls): its brick plinth's area is the plinth's height
    along the wall less the door below 1000, the rendered part's its height less the door's
    rest and the window; each part's layers take their own thickness over it."""
    wall = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0],
            "height_mm": 3000, "thickness_mm": 360, "base_mm": 0,
            "stack": [{"height_mm": 1000, "thickness_mm": 480, "offset_mm": -60,
                       "material": "Red brick"},
                      {"thickness_mm": 360, "layers": [{"material": "Render", "thickness_mm": 20},
                                                       {"material": "Brick", "thickness_mm": 340}]}]}  # fmt: skip
    door = {"kind": "door", "id": "d", "storey": "g", "host": "w", "offset_mm": 3500,
            "width_mm": 900, "height_mm": 2100, "sill_mm": 0}  # fmt: skip
    window = {"kind": "window", "id": "win", "storey": "g", "host": "w", "offset_mm": 1500,
              "width_mm": 1000, "height_mm": 1200, "sill_mm": 1500}  # fmt: skip
    project = Project.model_validate({"id": "p", "name": "P", "elements": [wall, door, window],
        "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]}
    ).model_dump(mode="json")  # fmt: skip
    takeoff = schedules.table(project, "material", itemize=False)
    assert [r["cells"] for r in takeoff["rows"]] == [
        ["Brick", "Walls", "", "9.81 m²", "3.34 m³"],  # 12 - 0.99 (door) - 1.2 (window)
        ["Red brick", "Walls", "", "5.10 m²", "2.45 m³"],  # 6 - 0.9 (door)
        ["Render", "Walls", "", "9.81 m²", "0.20 m³"],
    ]


def test_a_material_takeoff_counts_roofs_by_their_sloped_area():
    """Roofs in the takeoff, as Revit's: a gable's slopes out to its overhang over the cosine
    of their pitch; a flat roof its plan; a mansard (an outline roof's profile) each band of
    its slopes at its own pitch."""
    from tetragon.models import Roof

    def roof(id, **fields):
        spec = {"kind": "roof", "id": id, "storey": "first", "length_mm": 10000,
                "width_mm": 6000, "eaves_mm": 3000, "pitch_deg": 45, "thickness_mm": 200,
                "overhang_mm": 500, **fields}  # fmt: skip
        return Roof.model_validate(spec).model_dump(mode="json")

    project = house()
    project["elements"] += [
        roof("gable", material="Tiles"),
        roof("flat", roof_type="flat", pitch_deg=0, overhang_mm=0, material="Bitumen"),
        # 10 m square, hipped: 1 m out from the eaves at 3:1, then 20° to the top.
        roof(
            "mansard",
            roof_type="outline",
            pitch_deg=20,
            overhang_mm=0,
            material="Zinc",
            outline=[[0, 0], [10000, 0], [10000, 10000], [0, 10000]],
            profile=[[1000, 3000]],
        ),
    ]
    assert ("material", "Material Takeoff") in schedules.available(project)
    rows = {r["cells"][0]: r for r in schedules.table(project, "material", itemize=False)["rows"]}
    assert rows["Tiles"]["cells"][1:] == ["Roofs", "", "108.89 m²", "21.78 m³"]  # 11 x 7 x √2
    assert rows["Bitumen"]["cells"][1:] == ["Roofs", "", "60.00 m²", "12.00 m³"]
    # The band under the knee is the 10 m square less the 8 m one, the rest is above it.
    mansard = 36 * math.hypot(1, 3) + 64 / math.cos(math.radians(20))
    assert rows["Zinc"]["values"][3] == pytest.approx(mansard, abs=1e-6)
    assert schedules.roof_area(project["elements"][-1]) == pytest.approx(mansard, abs=1e-6)
    walls_only = house()
    walls_only["elements"] = [e for e in walls_only["elements"] if e["kind"] == "wall"]
    walls_only["elements"].append(roof("only", material="Tiles"))
    assert ["Roofs", "Walls"] == sorted(
        {r["cells"][1] for r in schedules.table(walls_only, "material")["rows"]}
    )


def test_an_area_schedule_lists_each_levels_gross_area():
    """Revit's Area Schedule (Gross Building), from tetragon.areas: the house's levels have
    two walls each, which close no loop, so neither is measured; a closed room is."""
    project = house()
    schedule = schedules.table(project, "area")
    assert [r["cells"][:2] for r in schedule["rows"]] == [["Ground", ""], ["First", ""]]
    assert schedule["rows"][0]["cells"][2].startswith("Exterior walls don't close: n, s")
    room = [((0, 0), (6000, 0)), ((6000, 0), (6000, 4000)), ((6000, 4000), (0, 4000)),
            ((0, 4000), (0, 0))]  # fmt: skip
    project["elements"] = [
        {"kind": "wall", "id": f"w{i}", "storey": "ground", "start": list(a), "end": list(b),
         "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}
        for i, (a, b) in enumerate(room)
    ]  # fmt: skip
    schedule = schedules.table(project, "area")
    assert [r["cells"] for r in schedule["rows"]] == [["Ground", "27.09 m²", ""]]
    assert schedule["total"] == "Grand total: 1   Area: 27.09 m²"


def test_a_sheet_list_lists_every_sheet_with_its_current_revision():
    """Revit's Sheet List: the views printed alone and the sheets of several, in number order,
    each with its current revision (the latest clouded or named on it, or its own label)."""
    project = house()
    plan = {"id": "plan", "title": "Ground floor plan", "kind": "plan", "axis": "z",
            "position_mm": 1200, "detail": "architectural", "sheet_number": "A-101",
            "revisions": ["p01"]}  # fmt: skip
    section = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 2000,
               "sheet_number": "A-301", "revision_label": "B"}  # fmt: skip
    project["drawings"] = [section, plan, {**plan, "id": "loose", "sheet_number": ""}]
    project["sheets"] = [{"id": "s1", "number": "A-201", "name": "Plan and section",
                          "views": [{"drawing": "plan", "x_mm": 120, "y_mm": 120}],
                          "revisions": ["p02"]}]  # fmt: skip
    project["revisions"] = [
        {"id": "p01", "number": "P01", "date": "2026-11-20", "description": "First proposal"},
        {"id": "p02", "number": "P02", "date": "2026-12-07", "description": "Window moved"},
    ]
    assert ("sheet", "Sheet List") in schedules.available(project)
    listed = schedules.table(project, "sheet")
    assert [r["cells"] for r in listed["rows"]] == [
        ["A-101", "Ground floor plan", "P01", "2026-11-20", "First proposal"],
        ["A-201", "Plan and section", "P02", "2026-12-07", "Window moved"],
        ["A-301", "A-A", "B", "", ""],
    ]
    assert listed["total"] == "Grand total: 3"
    assert schedules.delimited(listed).splitlines()[1] == (
        "Sheet Number,Sheet Name,Current Revision,Current Revision Date,"
        "Current Revision Description"
    )
    assert ("sheet", "Sheet List") not in schedules.available(house())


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
