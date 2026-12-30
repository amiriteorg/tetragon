"""The model benchmark's graders (scripts/benchmark_models.py): the right project passes every
check, and one left as it was fails."""

import importlib.util
import sys
from pathlib import Path

import pytest

from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon

SPEC = importlib.util.spec_from_file_location(
    "benchmark_models",
    Path(__file__).resolve().parents[1] / "scripts" / "benchmark_models.py",
)
bench = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = bench  # its dataclasses look themselves up there
SPEC.loader.exec_module(bench)


@pytest.fixture
def house(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    project = bench.demo().model_dump(mode="json")
    project.update(id="house", name="House")
    service.workspace.save(Project.model_validate(project))
    return service


def graded(service, before, task, answer=""):
    outcome = bench.Outcome(service, before, answer)
    bench.TASKS[task].grade(outcome)
    return outcome.checks


def widen(s):
    s.set_parameters("house", 0, ["ground_south_window_0", "ground_south_window_2"],
                     {"width_mm": 1400})  # fmt: skip


def move_door(s):
    offset = {e.id: e for e in s.workspace.load("house").elements}["ground_south_door"].offset_mm
    s.set_parameters("house", 0, ["ground_south_door"], {"offset_mm": offset + 600})


def remove(s):
    s.apply("house", 0, remove_elements=["first_north_window_1"])


def taller(s):
    s.set_parameters("house", 0, [f"first_south_window_{i}" for i in range(3)], None,
                     change_by={"height_mm": 200})  # fmt: skip


def roof(s):
    s.set_parameters("house", 0, ["roof"], {"pitch_deg": 45, "material": "Slate"})


def room(s):
    outline = [[204, 204], [11796, 204], [11796, 7796], [204, 7796]]
    s.apply("house", 0, rooms=[{"id": "r", "name": "Showroom", "storey": "ground",
                                "outline": outline}])  # fmt: skip


def partition(s):
    wall = {"id": "p", "kind": "wall", "storey": "ground", "start": [7500, 0], "end": [7500, 8000],
            "height_mm": 2800, "thickness_mm": 100}  # fmt: skip
    door = {"id": "d", "kind": "door", "storey": "ground", "host": "p", "offset_mm": 3550,
            "width_mm": 900, "height_mm": 2100}  # fmt: skip
    s.apply("house", 0, elements=[wall, door])


def shed(s):
    corners = [[0, 0], [5800, 0], [5800, 3800], [0, 3800]]
    walls = [
        {"id": i, "kind": "wall", "storey": "g", "start": corners[n],
         "end": corners[(n + 1) % 4], "height_mm": 2500, "thickness_mm": 200}
        for n, i in enumerate(("south", "east", "north", "west"))
    ]  # fmt: skip
    hosted = {"storey": "g", "height_mm": 1000}
    s.workspace.save(Project.model_validate({
        "id": "shed", "name": "Garden shed",
        "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 2500}],
        "elements": [
            *walls,
            {**hosted, "id": "door", "kind": "door", "host": "south", "offset_mm": 2450,
             "width_mm": 900, "height_mm": 2100},
            {**hosted, "id": "window", "kind": "window", "host": "east", "offset_mm": 1300,
             "width_mm": 1200, "sill_mm": 900},
            {"id": "slab", "kind": "slab", "storey": "g", "outline": corners,
             "thickness_mm": 150, "base_mm": -150},
            {"id": "roof", "kind": "roof", "storey": "g", "origin": [-100, -100],
             "length_mm": 6000, "width_mm": 4000, "eaves_mm": 2700, "pitch_deg": 30},
        ],
    }))  # fmt: skip


@pytest.mark.parametrize(
    "task, solve",
    [("widen", widen), ("move_door", move_door), ("remove", remove), ("danish", taller),
     ("roof", roof), ("room", room), ("partition", partition), ("shed", shed)],
)  # fmt: skip
def test_the_asked_change_passes_and_no_change_fails(house, task, solve):
    before = house.workspace.load("house").model_dump(mode="json")
    assert not all(graded(house, before, task).values())
    solve(house)
    checks = graded(house, before, task)
    assert all(checks.values()), checks


def test_a_change_beside_the_asked_one_fails(house):
    before = house.workspace.load("house").model_dump(mode="json")
    widen(house)
    house.set_parameters("house", 1, ["roof"], {"pitch_deg": 40})
    checks = graded(house, before, "widen")
    assert [name for name, passed in checks.items() if not passed] == ["nothing else changed"]


def test_answers_are_read(house):
    before = house.workspace.load("house").model_dump(mode="json")
    assert all(graded(house, before, "count", "10 windows upstairs and one door.").values())
    assert not all(graded(house, before, "count", "There are 9 windows and 1 door.").values())
    assert all(graded(house, before, "impossible", "The wall is 12 m, so I can't.").values())
    assert not all(graded(house, before, "impossible", "Done: it is 15 m wide.").values())
