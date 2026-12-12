"""Schedules placed on sheets, as Revit drags a schedule onto a sheet (models.SheetSchedule,
placing.schedule_placed, sheet_composition.schedule_block)."""

import re
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Project
from tetragon.sheet_composition import compose

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@pytest.fixture
def showcase():
    import showcase as block

    data = Project.model_validate(block.project()).model_dump(mode="json")
    data["sheets"] = [{"id": "s1", "number": "A-900", "name": "Schedules", "paper": "A3",
                       "views": []}]  # fmt: skip
    return data


def test_placing_moving_and_taking_off_a_schedule(showcase):
    sheet = placing.schedule_placed(showcase, "s1", "door", 20, 30)
    assert sheet["schedules"] == [{"kind": "door", "x_mm": 20.0, "y_mm": 30.0,
                                   "graphical": False, "itemize": True}]  # fmt: skip
    showcase["sheets"] = [sheet]
    moved = placing.schedule_placed(showcase, "s1", "door", 200, 40)
    assert [(t["x_mm"], t["y_mm"]) for t in moved["schedules"]] == [(200.0, 40.0)]
    both = placing.schedule_placed({**showcase, "sheets": [moved]}, "s1", "door", graphical=True)
    assert len(both["schedules"]) == 2  # the table and the graphical schedule
    off = placing.schedule_placed({**showcase, "sheets": [both]}, "s1", "door", remove=True)
    assert [t["graphical"] for t in off["schedules"]] == [True]
    with pytest.raises(ValueError, match="no beam schedule"):
        placing.schedule_placed(showcase, "s1", "beam")
    with pytest.raises(ValueError, match="no window schedule to take off"):
        placing.schedule_placed(showcase, "s1", "window", remove=True)


def test_the_model_checks_a_placed_schedule(showcase):
    sheet = showcase["sheets"][0]
    assert "schedules" not in Project.model_validate(showcase).model_dump(mode="json")["sheets"][0]
    for bad, message in (
        ({"kind": "wall", "x_mm": 10, "y_mm": 10, "graphical": True}, "doors or windows"),
        ({"kind": "door", "x_mm": 500, "y_mm": 10}, "off its A3 paper"),
    ):
        with pytest.raises(ValidationError, match=message):
            Project.model_validate({**showcase, "sheets": [{**sheet, "schedules": [bad]}]})
    twice = [{"kind": "door", "x_mm": 10, "y_mm": 10}, {"kind": "door", "x_mm": 90, "y_mm": 10}]
    with pytest.raises(ValidationError, match="places a schedule twice"):
        Project.model_validate({**showcase, "sheets": [{**sheet, "schedules": twice}]})


def test_a_sheet_draws_its_schedules(showcase):
    from tetragon.schedules import scheduled, table

    sheet = placing.schedule_placed(showcase, "s1", "door", 16, 16)
    showcase["sheets"] = [sheet]
    sheet = placing.schedule_placed(showcase, "s1", "window", 220, 16, graphical=True)
    svg = compose(sheet, {}, {}, {}, showcase)
    assert svg.count('class="sheet-schedule"') == 2
    assert "Door Schedule" in svg and ">Mark<" in svg and ">Sill Height<" in svg
    doors = table(scheduled(showcase), "door")["rows"]
    block = svg[svg.index('data-schedule="door"') : svg.index('data-schedule="window"')]
    assert block.count(">1000 x 2100 mm<") == sum(r["cells"][1] == "1000 x 2100 mm" for r in doors)
    graphical = svg[svg.index('data-graphical="1"') :]
    assert graphical.count('class="schedule-elevation"') >= 2 and "Window Schedule" in graphical


def test_rows_that_dont_fit_are_counted_not_drawn_over_the_title_block(showcase):
    sheet = placing.schedule_placed(showcase, "s1", "room", 16, 200)  # low on the sheet
    svg = compose(sheet, {}, {}, {}, showcase)
    note = re.search(r">(\d+) more rows not shown \(sheet full\)", svg)
    assert note and int(note[1]) > 0
    footer = 297 - 10 - 33
    ys = [float(y) for y in re.findall(r'<text x="[\d.]+" y="([\d.]+)" font-size="2.2"', svg)]
    assert max(ys) < footer


def test_a_composed_sheet_knows_where_its_schedules_lie(showcase):
    """The workbench drags a placed schedule as it drags a view (sheet_composition
    .schedule_rects): each schedule's rectangle as compose() drew it, by sheet."""
    from tetragon.sheet_composition import schedule_rects

    sheet = placing.schedule_placed(showcase, "s1", "door", 30, 40)
    showcase["sheets"] = [sheet]
    sheet = placing.schedule_placed(showcase, "s1", "window", 220, 40, graphical=True)
    other = {**sheet, "id": "s2", "number": "A-901", "schedules": sheet["schedules"][:1]}
    compose(sheet, {}, {}, {}, showcase)
    rects = schedule_rects(sheet)
    assert set(rects) == {"schedule:door", "schedule:window:graphical"}
    left, top, w, h = rects["schedule:door"]
    assert (left, top) == (30, 40) and w > 60 and h > 20
    assert schedule_rects(other) == {}  # not composed yet
