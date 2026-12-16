import os

import pytest

from tetragon.models import Project

# Git exports its repository to hooks (GIT_DIR, GIT_INDEX_FILE, ...). Under a pre-push gate, a
# test that runs git on a repository of its own would reach this one instead: one test
# re-initialised it as bare and filled its index. Tests start without them.
for _name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
              "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_PREFIX"):  # fmt: skip
    os.environ.pop(_name, None)


@pytest.fixture
def project_data():
    return {
        "id": "test",
        "name": "Test building",
        "storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [
            {
                "kind": "wall",
                "id": "wall",
                "storey": "ground",
                "start": [0, 0],
                "end": [6000, 0],
                "height_mm": 3000,
                "thickness_mm": 300,
            },
            {
                "kind": "window",
                "id": "window",
                "storey": "ground",
                "host": "wall",
                "offset_mm": 1000,
                "width_mm": 1200,
                "height_mm": 1500,
                "sill_mm": 900,
            },
        ],
    }


@pytest.fixture
def project(project_data):
    return Project.model_validate(project_data)
