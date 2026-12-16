"""What a write's summary says changed (tetragon.changes): every collection of the project,
the site's trees and plantings, view templates and filters, model lines, scope boxes, keynotes
(by key) and detail families among them."""

from tetragon.changes import COLLECTIONS, project_diff
from tetragon.models import Project


def test_every_list_of_the_project_is_a_collection_the_summary_tracks():
    lists = {name for name, field in Project.model_fields.items()
             if str(field.annotation).startswith("list[")}  # fmt: skip
    assert lists == set(COLLECTIONS)


def test_scope_boxes_model_lines_and_keynotes_show_in_the_changes():
    old = {"scope_boxes": [], "model_lines": [{"id": "l1", "points": [[0, 0], [1, 0]]}],
           "keynotes": [{"key": "1A", "text": "Brick"}]}  # fmt: skip
    new = {"scope_boxes": [{"id": "b1", "name": "Block"}], "model_lines": [],
           "keynotes": [{"key": "1A", "text": "Brick, red"}, {"key": "1B", "text": "Zinc"}]}  # fmt: skip
    changes = project_diff(old, new)["changes"]
    assert changes["scope_boxes"] == {"added": ["b1"], "changed": [], "removed": []}
    assert changes["model_lines"] == {"added": [], "changed": [], "removed": ["l1"]}
    assert changes["keynotes"] == {"added": ["1B"], "changed": ["1A"], "removed": []}
