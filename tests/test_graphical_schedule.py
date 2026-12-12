"""Graphical door and window schedules (tetragon.graphical_schedule)."""

import re
import sys
from pathlib import Path

import pytest

from tetragon.graphical_schedule import common_scale, sheets, types
from tetragon.models import Project

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@pytest.fixture
def showcase():
    import showcase as block

    return Project.model_validate(block.project()).model_dump(mode="json")


def test_a_row_per_type_with_its_marks_and_levels(showcase):
    rows = types(showcase, "window")
    windows = [e for e in showcase["elements"] if e["kind"] == "window"]
    assert sum(len(r["ids"]) for r in rows) == len(windows)  # every window, once
    assert all(r["marks"] and r["levels"] for r in rows)
    assert len({r["name"] for r in rows}) == len(rows)


def test_its_sheets_draw_every_types_elevation_at_one_scale(showcase):
    (sheet,) = sheets(showcase, "door")
    assert sheet.startswith("<svg") and 'data-schedule="door"' in sheet
    assert sheet.count('class="schedule-elevation"') == len(types(showcase, "door"))
    # One scale: the largest door fills the picture box, the others are drawn smaller.
    scale = common_scale("door", types(showcase, "door"), 30)
    largest = max(max(r["spec"]["width_mm"], r["spec"]["height_mm"])
                  for r in types(showcase, "door"))  # fmt: skip
    assert scale == pytest.approx(30 / largest, rel=0.1)
    assert "Door Schedule" in sheet and re.search(r">\d+ × \d+<", sheet)


def test_a_schedule_is_of_doors_or_windows_that_exist(showcase):
    with pytest.raises(ValueError, match="doors or windows"):
        sheets(showcase, "wall")
    with pytest.raises(ValueError, match="no windows"):
        sheets({**showcase, "elements": []}, "window")


def test_many_types_run_onto_more_sheets(showcase):
    base = next(e for e in showcase["elements"] if e["kind"] == "window")
    extra = [{**base, "id": f"w{n}", "width_mm": 400 + 10 * n} for n in range(12)]
    project = {**showcase, "elements": [*showcase["elements"], *extra]}
    pages = sheets(project, "window")
    assert len(pages) > 1 and "(1/" in pages[0]


def test_the_service_writes_its_sheets(tmp_path, showcase):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(showcase))
    result = service.graphical_schedule(showcase["id"], "window")
    assert result["types"] == len(types(showcase, "window"))
    (path,) = result["sheets"]
    assert Path(path).read_text().startswith("<svg") and Path(path).parent.name == "schedules"


def test_every_mark_is_listed_runs_as_ranges(showcase):
    """Capy #246: a type's marks were cut at 40 characters, losing the last ones. They are
    listed whole, consecutive ones as a range, wrapped onto more lines (the row grows)."""
    from tetragon.graphical_schedule import mark_lines

    assert mark_lines(["W01", "W02", "W03", "W05", "D07", "W06"]) == ["D07, W01–W03, W05–W06"]
    marks = [f"W{n:02d}" for n in range(1, 40, 2)]  # none consecutive: 20 marks
    lines = mark_lines(marks)
    assert len(lines) > 1 and all(len(line) <= 41 for line in lines)
    assert all(line.endswith(",") for line in lines[:-1])
    assert " ".join(lines).split(", ") == marks
    assert mark_lines(["W99", "W100", "W101"]) == ["W99–W101"]
    base = next(e for e in showcase["elements"] if e["kind"] == "window")
    extra = [{**base, "id": f"w{n}"} for n in range(30)]
    project = {**showcase, "elements": [*showcase["elements"], *extra]}
    sheet = "".join(sheets(project, "window"))
    for line in mark_lines(types(project, "window")[0]["marks"]):
        assert f">{line}<" in sheet


def test_an_inward_swing_is_dashed_as_the_preview_draws_it(showcase):
    """Capy #246: studio.door_elevation dashes an inward door's swing; the schedule drew it
    solid, so in and out looked the same."""
    from tetragon.graphical_schedule import elevation

    door = next(e for e in showcase["elements"] if e["kind"] == "door")
    inward = elevation("door", {**door, "swing": "in"}, 0, 0, 30)
    outward = elevation("door", {**door, "swing": "out"}, 0, 0, 30)
    assert "stroke-dasharray" in inward and "stroke-dasharray" not in outward


def test_the_service_schedules_the_proposal(tmp_path, showcase):
    """Capy #246: the service scheduled every stored door, demolished ones and other options'
    too; it schedules what schedules.scheduled selects, as the other schedules do."""
    from tetragon.config import Settings
    from tetragon.schedules import scheduled
    from tetragon.service import Tetragon

    door = next(e for e in showcase["elements"] if e["kind"] == "door")
    gone = {**door, "id": "gone", "width_mm": 1234, "phase_created": "existing",
            "phase_demolished": "new"}  # fmt: skip
    # The old door, demolished, where its replacement (new construction) stands.
    kept = [{**e, "phase_created": "new"} if e["id"] == door["id"] else e
            for e in showcase["elements"]]  # fmt: skip
    project = {**showcase, "elements": [*kept, gone]}
    project = Project.model_validate(project).model_dump(mode="json")
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project))
    result = service.graphical_schedule(project["id"], "door")
    assert result["types"] == len(types(scheduled(project), "door"))
    assert "1234 ×" not in "".join(Path(p).read_text() for p in result["sheets"])
