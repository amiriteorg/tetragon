"""The GUI QA's building (scripts/qa_block.py) stays a valid project, so a schema change shows
here rather than as a failed first build in a real FreeCAD window."""

import importlib.util
from pathlib import Path

from tetragon.models import Project


def block():
    path = Path(__file__).resolve().parents[1] / "scripts/qa_block.py"
    spec = importlib.util.spec_from_file_location("qa_block", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_qa_block_is_a_valid_project_of_four_storeys_and_a_roof_storey():
    data = block().project()
    project = Project.model_validate(data)
    assert [s.name for s in project.storeys] == [
        "Ground floor", "1st floor", "2nd floor", "3rd floor", "Roof storey"
    ]  # fmt: skip
    kinds = {e.kind for e in project.elements}
    assert {"wall", "window", "door", "slab", "stair", "balcony", "roof", "gutter"} <= kinds
    # The stair to each floor above the ground floor's is there, as the QA's Stair tool draws it.
    stairs = {e.storey: [r.risers for r in e.runs] for e in project.elements if e.kind == "stair"}
    assert stairs == {"first": [8, 2, 7], "second": [8, 2, 7], "third": [8, 2, 7]}
    # The ground floor leaves the QA its work: no kitchen wall, no left kitchen window.
    ids = {e.id for e in project.elements}
    assert not {"wall_1", "window_1", "door_1", "bl", "bbl"} & ids
    assert {"spl", "pl", "s", "n", "shed_win", "garden_wall"} <= ids
