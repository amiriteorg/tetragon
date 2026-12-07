"""Revit's revisions (tetragon.revisions, the revision fields in tetragon.models)."""

import re

import pytest
from pydantic import ValidationError

from tetragon import revisions
from tetragon.models import Project
from tetragon.sheet_annotations import render_annotations

REVISIONS = [
    {"id": "p01", "number": "P01", "date": "2026-11-20", "description": "First proposal"},
    {"id": "p02", "number": "P02", "date": "2026-12-07", "description": "Balconies in pairs"},
]
SQUARE = [[1000, 1000, 0], [3000, 1000, 0], [3000, 2000, 0], [1000, 2000, 0]]


def project(project_data, *annotations, **plan):
    data = dict(project_data, revisions=REVISIONS)
    data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural", "annotations": list(annotations), **plan},
        {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 2000,
         "detail": "architectural"},
    ]  # fmt: skip
    return data


def cloud(revision_id="p02", points=SQUARE):
    return {"id": "cloud", "kind": "revision_cloud", "points": points, "revision_id": revision_id}


def test_a_revision_cloud_names_a_revision_of_the_project(project_data):
    kept = Project.model_validate(project(project_data, cloud())).model_dump(mode="json")
    assert [r["number"] for r in kept["revisions"]] == ["P01", "P02"]
    assert kept["drawings"][0]["annotations"][0]["revision_id"] == "p02"
    assert "revision_id" not in kept["drawings"][1] and "revisions" not in kept["drawings"][1]
    for bad, error in (
        (cloud("p09"), "Unknown revisions"),
        (dict(cloud(), revision_id=None), "names its revision"),
        ({"id": "n", "kind": "note", "text": "x", "points": [[0, 0, 0]], "revision_id": "p01"},
         "names its revision"),
        (cloud(points=SQUARE[:2]), "at least three model points"),
    ):  # fmt: skip
        with pytest.raises(ValidationError, match=error):
            Project.model_validate(project(project_data, bad))
    twice = project(project_data)
    twice["revisions"] = [REVISIONS[0], dict(REVISIONS[1], number="P01")]
    with pytest.raises(ValidationError, match="ids and numbers must be unique"):
        Project.model_validate(twice)


def test_a_sheet_lists_its_own_revisions_and_those_clouded_on_its_views(project_data):
    data = project(project_data, cloud(), revisions=["p01"])
    plan, section = data["drawings"]
    assert [r["number"] for r in revisions.on_sheet(data, drawing=plan)] == ["P01", "P02"]
    assert revisions.on_sheet(data, drawing=section) == []
    sheet = {"id": "s", "number": "A-101", "name": "Plans", "views": [
        {"drawing": "aa", "x_mm": 100, "y_mm": 100}]}  # fmt: skip
    assert revisions.on_sheet(data, sheet=sheet) == []
    # On a sheet of several views, the plan's clouds count; its own sheet's list doesn't:
    # Revisions on Sheet are the sheet's.
    sheet["views"].append({"drawing": "plan", "x_mm": 250, "y_mm": 100})
    assert [r["id"] for r in revisions.on_sheet(data, sheet=sheet)] == ["p02"]
    sheet["revisions"] = ["p01"]
    assert [r["id"] for r in revisions.on_sheet(data, sheet=sheet)] == ["p01", "p02"]
    listed = revisions.on_sheet(data, drawing=plan)
    assert revisions.current(listed) == "P02" and revisions.current(listed, "B") == "B"
    assert revisions.current([]) == ""


def inside(point, ring):
    x, y = point
    hit = False
    for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def test_a_cloud_bulges_outward_whichever_way_its_boundary_runs():
    square = [p[:2] for p in SQUARE]
    for ring in (square, square[::-1]):
        line = revisions.cloud_polyline(ring, 500)
        assert len(line) == 1 + 6 * len(revisions.scallops(ring, 500))
        assert len(revisions.scallops(ring, 500)) == 12  # 4 + 2 + 4 + 2 arcs of 500
        # Every arc's middle stands outside the square, by its rise.
        middles = line[3::6]
        assert all(not inside(p, square) for p in middles), middles
    # On paper (y down) the SVG arcs sweep to the outside: 1 clockwise, 0 anticlockwise.
    paper = [(x / 50, -y / 50) for x, y in square]
    assert revisions.signed_area(paper) < 0 and " 0 0 0 " in revisions.cloud_path(paper)
    assert " 0 0 1 " in revisions.cloud_path(paper[::-1])
    assert revisions.cloud_path(paper).count("A") == len(revisions.scallops(paper, 6.0))


def test_the_revision_schedule_lists_the_sheets_revisions_latest_last():
    svg = revisions.schedule_svg(REVISIONS, 410, 254)
    texts = re.findall(r">([^<]*)</text>", svg)
    assert texts == ["Rev", "Date", "Description", "P01", "2026-11-20", "First proposal",
                     "P02", "2026-12-07", "Balconies in pairs"]  # fmt: skip
    assert 'y="240.500"' in svg  # three rows of 4.5 standing on the title block at 254
    long = [dict(REVISIONS[0], description="x" * 200)]
    assert "…" in revisions.schedule_svg(long, 410, 254)
    assert revisions.schedule_svg([], 410, 254) == ""


def test_other_annotations_leave_clouds_to_tetragon_revisions(project_data):
    data = Project.model_validate(project(project_data, cloud())).model_dump(mode="json")
    texts = []
    output = render_annotations(
        data["drawings"][0]["annotations"], lambda p: (p[0] / 50, -p[1] / 50),
        lambda x, y, value, *_, **__: texts.append(value) or "", None, None, 420, 297,
    )  # fmt: skip
    assert output == [] and texts == []
    svg = revisions.cloud_svg(data["drawings"][0]["annotations"][0], [(20, -20), (60, -20),
                              (60, -40), (20, -40)], "P02")  # fmt: skip
    assert 'class="revision-cloud"' in svg and ">P02</text>" in svg


def test_agents_set_revisions_from_the_cli(tmp_path, project_data):
    import json
    import subprocess
    import sys

    from tetragon.storage import Workspace

    revision = Workspace(tmp_path).save(Project.model_validate(project_data)).revision

    def cli(*args):
        done = subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), *args],
            capture_output=True, text=True,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    saved = cli("revision", project_data["id"], "p01", "P01", "--date", "2026-11-20",
                "--description", "First proposal", "--revision", str(revision))  # fmt: skip
    saved = cli("revision", project_data["id"], "p02", "P02", "--issued",
                "--revision", str(saved["revision"]))  # fmt: skip
    assert [(r["number"], r["issued"]) for r in saved["revisions"]] == [
        ("P01", False), ("P02", True)
    ]  # fmt: skip


def test_the_workbench_sketches_a_cloud_for_a_revision(project_data):
    """placing.revision_cloud, as the Revision Cloud tool saves one: the boundary closed back
    to its first point, tagged with its revision, valid in the project."""
    from tetragon import placing

    data = project(project_data)
    plan = data["drawings"][0]
    ring = [(1000, 1000), (3000, 1000), (3000, 2000), (1000, 2000), (1000.4, 1000)]
    plan = placing.revision_cloud(plan, ring, "p02")
    (cloud,) = plan["annotations"]
    assert cloud["id"] == "revision_cloud_1" and cloud["revision_id"] == "p02"
    assert len(cloud["points"]) == 4  # the last point, on the first, dropped
    Project.model_validate(dict(data, drawings=[plan, data["drawings"][1]]))
    with pytest.raises(ValueError, match="at least three points"):
        placing.revision_cloud(plan, ring[:2], "p02")
    with pytest.raises(ValueError, match="needs its revision"):
        placing.revision_cloud(plan, ring, None)
