import copy
import json
import subprocess
import sys

import pytest

from tetragon import live
from tetragon.models import Project
from tetragon.storage import Workspace


@pytest.fixture
def payload(project_data):
    project_data["storeys"].append(
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}
    )
    project_data["elements"].append(
        {
            "kind": "wall",
            "id": "upper",
            "storey": "first",
            "start": [0, 0],
            "end": [6000, 0],
            "height_mm": 3000,
            "thickness_mm": 300,
        }
    )
    project_data["drawings"] = [
        {
            "id": "plan",
            "title": "Ground plan",
            "kind": "plan",
            "axis": "z",
            "sheet_number": "A-101",
        },
        {"id": "south", "title": "South", "kind": "elevation", "axis": "y"},
    ]
    return Project.model_validate(project_data).model_dump(mode="json")


def revised(project, change):
    new = copy.deepcopy(project)
    new["revision"] += 1
    change(new)
    return new


def element(project, id):
    return next(e for e in project["elements"] if e["id"] == id)


def test_module_imports_without_pydantic(tmp_path):
    # FreeCAD's Python has no Pydantic, and the browser and sync import this module there.
    code = (
        "import sys; import tetragon.live; "
        "bad = {'pydantic', 'httpx', 'PySide', 'PySide6', 'mcp'} & set(sys.modules); "
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True, cwd=tmp_path)


def test_changes_name_added_removed_and_changed_elements(payload):
    assert live.project_changes(payload, payload) == {
        "rebuild": None,
        "added": [],
        "removed": [],
        "changed": [],
        "storeys": [],
    }

    def edit(p):
        element(p, "window")["width_mm"] = 1400
        p["elements"].remove(element(p, "upper"))
        p["elements"].append(dict(element(p, "window"), id="window2", offset_mm=3000))

    changes = live.project_changes(payload, revised(payload, edit))
    assert changes["changed"] == ["window"]
    assert changes["removed"] == ["upper"]
    assert changes["added"] == ["window2"]
    assert changes["rebuild"] is None


def test_a_new_kind_is_removed_and_added_again(payload):
    def edit(p):
        old = element(p, "window")
        p["elements"][p["elements"].index(old)] = {
            "kind": "door",
            "id": "window",
            "storey": "ground",
            "host": "wall",
            "offset_mm": 1000,
            "width_mm": 1000,
            "height_mm": 2100,
        }

    new = Project.model_validate(revised(payload, edit)).model_dump(mode="json")
    changes = live.project_changes(payload, new)
    assert changes["removed"] == ["window"] and changes["added"] == ["window"]
    assert changes["changed"] == []


def test_a_storey_moved_changes_its_elements_and_a_renamed_one_none(payload):
    moved = revised(payload, lambda p: p["storeys"][1].update(elevation_mm=3200))
    changes = live.project_changes(payload, moved)
    assert changes["changed"] == ["upper"] and changes["storeys"] == ["first"]
    renamed = revised(payload, lambda p: p["storeys"][1].update(name="Upper"))
    changes = live.project_changes(payload, renamed)
    assert changes["changed"] == [] and changes["storeys"] == ["first"]


@pytest.mark.parametrize(
    "edit",
    [
        lambda p: p["storeys"].append(dict(p["storeys"][-1], id="attic", elevation_mm=6000)),
        lambda p: p["storeys"].pop(),
        lambda p: p["storeys"].reverse(),
    ],
)
def test_storeys_added_removed_or_reordered_need_a_rebuild(payload, edit):
    changes = live.project_changes(payload, revised(payload, edit))
    assert changes["rebuild"] == "storeys were added, removed or reordered"
    assert changes["changed"] == changes["added"] == changes["removed"] == []


def test_sync_summary_reads_as_one_line():
    report = {
        "revision": 7,
        "rebuild": None,
        "added": ["a"],
        "removed": [],
        "changed": ["b", "c"],
        "recomputed": ["a", "b", "c", "wall"],
        "issues": [{"id": "b", "problem": "invalid geometry"}],
        "seconds": 1.234,
    }
    assert live.sync_summary(report) == (
        "Revision 7: 2 changed, 1 added; 4 recomputed in 1.2 s; 1 need attention"
    )
    quiet = dict(report, added=[], changed=[], recomputed=[], issues=[])
    assert live.sync_summary(quiet) == "Revision 7: no model changes"


def test_browser_tree_lists_views_levels_families_and_builds(payload, tmp_path):
    element(payload, "window")["family"] = "danish-window"
    build = tmp_path / "builds" / "20261128T101500-0123abcd"
    build.mkdir(parents=True)
    (build / "plan.pdf").write_text("%PDF")
    (build / "building.FCStd").write_text("PK")
    (build / "project.json").write_text(json.dumps({**payload, "revision": 3}, indent=2))
    (tmp_path / "builds" / "not-a-build").mkdir()
    builds = live.project_builds(tmp_path)
    assert [b["build_id"] for b in builds] == [build.name]
    assert builds[0]["revision"] == 3 and builds[0]["model"] == str(build / "building.FCStd")

    tree = live.browser_tree(payload, builds, sheets_from=build, built_at=lambda b: "28 Nov")
    views, schedules, sheets, families, levels, built = tree
    assert [row["label"] for row in tree] == [
        "Views (all)",
        "Schedules/Quantities (all)",
        "Sheets (all)",
        "Families",
        "Levels",
        "Builds",
    ]
    plans, elevations = views["children"]
    assert plans["label"] == "Floor Plans" and elevations["label"] == "Elevations"
    plan = plans["children"][0]
    assert plan["label"] == "Ground plan" and plan["detail"] == "1 : 100"
    assert plan["open"] == str(build / "plan.pdf")
    assert elevations["children"][0]["open"] is None  # not built
    # Numbered sheets first, as "number - name".
    assert [row["label"] for row in sheets["children"]] == ["A-101 - Ground plan", "South"]
    ground, first = levels["children"]
    assert (ground["label"], ground["detail"]) == ("Ground", "+0.00 m")
    assert first["detail"] == "+3.00 m" and first["ids"] == ["upper"]
    assert [k["label"] for k in ground["children"]] == ["Walls", "Windows"]
    walls = ground["children"][0]
    assert walls["ids"] == ["wall"] and walls["children"][0]["key"] == "element/wall"
    assert levels["ids"] == ["wall", "window", "upper"]
    (windows,) = families["children"]
    assert (windows["label"], windows["ids"]) == ("Windows", ["window"])
    assert windows["children"] == [
        live.node("family/danish-window", "danish-window", "1 instance", ["window"])
    ]
    # Revit's schedules of what the project has: its walls and windows here, and the
    # material takeoff of its walls, and its sheet list.
    assert [(row["key"], row["label"]) for row in schedules["children"]] == [
        ("schedule/window", "Window Schedule"),
        ("schedule/wall", "Wall Schedule"),
        ("schedule/material", "Material Takeoff"),
        ("schedule/area", "Area Schedule (Gross Building)"),
        ("schedule/sheet", "Sheet List"),
    ]
    assert built["children"][0]["label"] == "28 Nov"
    assert built["children"][0]["detail"] == "revision 3"
    assert built["children"][0]["open"] == str(build / "building.FCStd")


def test_categories_use_revit_names_for_every_kind():
    from typing import get_args

    from tetragon.library import KINDS
    from tetragon.models import Element

    # Every element kind the schema has, a family kind or not (a stair is a system family).
    kinds = set()
    for model in get_args(get_args(Element)[0]):
        kinds |= set(get_args(model.model_fields["kind"].annotation))
    assert set(live.CATEGORIES) == kinds and set(KINDS) <= kinds
    assert set(live.SINGULAR) == kinds
    assert live.CATEGORIES["slab"] == "Floors" and live.CATEGORIES["cornice"] == "Wall Sweeps"


def test_filter_keeps_matches_with_their_rows_and_the_way_to_them(payload):
    tree = live.browser_tree(payload)
    kept = live.filter_tree(tree, "UPPER")
    assert [row["label"] for row in kept] == ["Levels"]
    (first,) = kept[0]["children"]
    assert first["label"] == "First"
    assert first["children"][0]["children"][0]["ids"] == ["upper"]
    windows = live.filter_tree(tree, "windows")[0]["children"][0]["children"][0]
    assert windows["label"] == "Windows" and len(windows["children"]) == 1
    assert live.filter_tree(tree, "  ") is tree


def test_the_browser_names_windows_and_doors_by_mark_and_size(project_data):
    """Revit's browser shows types and marks, not ids: an unnamed window or door is its mark,
    as the sheets tag it, and its size, with its id beside it; a named one keeps its name;
    other elements keep their ids. A mark or an id finds its row."""
    project_data["elements"] += [
        {"kind": "door", "id": "front_door", "storey": "ground", "host": "wall",
         "offset_mm": 3000, "width_mm": 900, "height_mm": 2100},
        {"kind": "window", "id": "w_named", "name": "Kitchen window", "storey": "ground",
         "host": "wall", "offset_mm": 4500, "width_mm": 600, "height_mm": 900, "sill_mm": 1200},
    ]  # fmt: skip
    data = Project.model_validate(project_data).model_dump(mode="json")
    assert live.opening_marks(data) == {"window": "W01", "front_door": "D02", "w_named": "W03"}
    tree = live.browser_tree(data)
    rows = {
        row["key"]: (row["label"], row["detail"])
        for level in next(r for r in tree if r["label"] == "Levels")["children"]
        for kind in level["children"]
        for row in kind["children"]
    }
    window = next(e for e in data["elements"] if e["id"] == "window")
    size = f"{window['width_mm']:.0f} × {window['height_mm']:.0f}"
    assert rows["element/window"] == (f"W01 · {size}", "window")
    assert rows["element/front_door"] == ("D02 · 900 × 2100", "front_door")
    assert rows["element/w_named"] == ("Kitchen window", "w_named")
    assert rows["element/wall"] == ("wall", "")
    found = live.filter_tree(tree, "d02")
    assert found and "front_door" in json.dumps(found)
    assert "front_door" in json.dumps(live.filter_tree(tree, "front_door"))
    # Once its wall has a name, a window's row names the wall beside it; ids still find it.
    wall = next(e for e in data["elements"] if e["id"] == "wall")
    wall["name"] = "Street facade"
    tree = live.browser_tree(data)
    rows = {
        row["key"]: (row["label"], row["detail"])
        for level in next(r for r in tree if r["label"] == "Levels")["children"]
        for kind in level["children"]
        for row in kind["children"]
    }
    assert rows["element/window"] == (f"W01 · {size}", "Street facade")
    assert rows["element/w_named"] == ("Kitchen window", "w_named")
    assert "front_door" in json.dumps(live.filter_tree(tree, "front_door"))


def test_project_command_prints_what_the_worker_receives(tmp_path, project):
    Workspace(tmp_path).save(project)
    result = subprocess.run(
        [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), "project", "test"],
        capture_output=True,
        text=True,
        check=True,
    )
    saved = Workspace(tmp_path).load("test")
    assert json.loads(result.stdout) == Project.model_validate(saved.model_dump()).model_dump(
        mode="json"
    )


def test_live_copy_is_private_and_leaves_the_build_alone(tmp_path):
    build = tmp_path / "work" / "case" / "builds" / "20261128T101500-0123abcd"
    build.mkdir(parents=True)
    (build / "building.FCStd").write_bytes(b"PK model")
    record = {
        "build_id": build.name,
        "directory": str(build),
        "model": str(build / "building.FCStd"),
    }
    first = live.live_copy(record, tmp_path)
    second = live.live_copy(record, tmp_path)
    assert first != second and first.read_bytes() == b"PK model"
    assert first.parent.name.startswith("tetragon-live-case-")
    assert (build / "building.FCStd").read_bytes() == b"PK model"


def test_every_category_has_revits_singular_name():
    assert set(live.SINGULAR) == set(live.CATEGORIES)
    assert live.SINGULAR["balcony"] == "Balcony" and live.SINGULAR["slab"] == "Floor"


def test_a_stairs_parts_are_one_row_under_stairs(payload):
    tread = {"kind": "slab", "storey": "ground", "outline": [[0, 0], [900, 0], [900, 300]],
             "base_mm": 0, "thickness_mm": 32}  # fmt: skip
    payload["elements"] += [
        dict(tread, id="stair_1_run_1_tread_0"),
        dict(tread, id="stair_1_landing_1"),
    ]
    tree = live.browser_tree(payload)
    ground = next(row for row in tree if row["key"] == "levels")["children"][0]
    by_label = {row["label"]: row for row in ground["children"]}
    assert "stair_1_landing_1" not in by_label.get("Floors", {"ids": []})["ids"]
    stairs = by_label["Stairs"]
    assert stairs["detail"] == "1" and [row["label"] for row in stairs["children"]] == ["Stair 1"]
    (stair,) = stairs["children"]
    assert stair["key"] == "stair/stair_1"
    assert stair["ids"] == ["stair_1_run_1_tread_0", "stair_1_landing_1"]


def test_stair_elements_and_older_stairs_share_one_stairs_category(payload):
    tread = {"kind": "slab", "storey": "ground", "outline": [[0, 0], [900, 0], [900, 300]],
             "base_mm": 0, "thickness_mm": 32}  # fmt: skip
    payload["elements"] += [
        dict(tread, id="stair_1_run_1_tread_0"),
        {"kind": "stair", "id": "stair_2", "storey": "ground", "riser_mm": 175,
         "runs": [{"origin": [0, 0], "risers": 2}]},
    ]  # fmt: skip
    project = Project.model_validate(payload).model_dump(mode="json")
    tree = live.browser_tree(project)
    ground = next(row for row in tree if row["key"] == "levels")["children"][0]
    (stairs,) = [row for row in ground["children"] if row["label"] == "Stairs"]
    assert [row["label"] for row in stairs["children"]] == ["stair_2", "Stair 1"]
    assert stairs["detail"] == "2" and set(stairs["ids"]) == {"stair_2", "stair_1_run_1_tread_0"}
    assert stairs["children"][1]["open"] is None
