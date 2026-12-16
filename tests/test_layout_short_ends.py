"""Wall ends that stop short of the wall they were meant to meet (layout check "short_end")."""

from tetragon.layout import SHORT_REACH_MM, check_layout
from tetragon.lint import _check_layout_findings
from tetragon.models import Project


def _wall(wid, start, end, **extra):
    return {"kind": "wall", "id": wid, "storey": "ground", "start": start, "end": end,
            "height_mm": 3000, "thickness_mm": 300, **extra}  # fmt: skip


def _issues(project_data, *walls):
    project_data["elements"] = [project_data["elements"][0], *walls]
    return check_layout(Project.model_validate(project_data))["issues"]


def test_a_closed_box_of_walls_has_no_short_ends(project_data):
    issues = _issues(
        project_data,
        _wall("east", [6000, 0], [6000, 4000]),
        _wall("north", [6000, 4000], [0, 4000]),
        _wall("west", [0, 4000], [0, 0]),
    )
    assert issues == []


def test_a_wall_that_stops_short_of_another_is_named_with_its_gap(project_data):
    # East starts 500 mm up from the street wall's centre line: 350 mm short of its face.
    issues = _issues(project_data, _wall("east", [6000, 500], [6000, 4000]))
    assert issues == [
        {
            "severity": "warning",
            "code": "short_end",
            "element": "east",
            "endpoint": "start",
            "short_of": "wall",
            "gap_mm": 350.0,
            "message": "Wall ends 350 mm short of wall 'wall'",
            "fix": {
                "op": "trim_extend",
                "walls": [{"id": "east", "keep": [6000.0, 4000.0]}],
                "boundary_id": "wall",
                "boundary_near": [6000.0, 150.0],
            },
        }
    ]


def test_a_gap_in_a_wall_run_is_short_from_both_sides(project_data):
    issues = _issues(project_data, _wall("on", [6120, 0], [9000, 0]))
    assert {(i["element"], i["endpoint"], i["short_of"], i["gap_mm"]) for i in issues} == {
        ("wall", "end", "on", 120.0),
        ("on", "start", "wall", 120.0),
    }


def test_parallel_walls_and_far_gaps_are_not_short(project_data):
    issues = _issues(
        project_data,
        # Beside the street wall, 400 mm off: its ends look along it, never at it.
        _wall("lining", [0, 400], [6000, 400], thickness_mm=100),
        # A garden wall further off than the reach.
        _wall("garden", [3000, -SHORT_REACH_MM - 200], [3000, -4000]),
    )
    assert issues == []


def test_an_interior_partition_short_of_a_wall_is_short_not_free(project_data):
    partition = _wall("partition", [3000, 4000], [3000, 230], thickness_mm=120, role="interior")
    issues = _issues(project_data, partition)
    # Its end stops 80 mm short of the street wall; its start stands free.
    assert [(i["code"], i["endpoint"]) for i in issues] == [
        ("short_end", "end"),
        ("free_end", "start"),
    ]
    assert issues[0]["gap_mm"] == 80.0
    assert check_layout(Project.model_validate(project_data))["valid"]


def test_an_end_within_the_tolerance_meets_its_wall(project_data):
    assert _issues(project_data, _wall("east", [6000, 153], [6000, 4000])) == []


def test_curved_walls_are_left_out(project_data):
    issues = _issues(project_data, _wall("bay", [6000, 500], [6000, 4000], arc_mm=600))
    assert issues == []


def test_lint_reports_a_short_end_with_its_gap(project_data):
    project_data["elements"].append(_wall("east", [6000, 500], [6000, 4000]))
    findings = _check_layout_findings(Project.model_validate(project_data))
    assert findings == [
        {
            "code": "layout_short_end",
            "severity": "warning",
            "message": "Wall ends 350 mm short of wall 'wall'",
            "element_ids": ["east"],
            "details": {
                "endpoint": "start",
                "short_of": "wall",
                "gap_mm": 350.0,
                "fix": {
                    "op": "trim_extend",
                    "walls": [{"id": "east", "keep": [6000.0, 4000.0]}],
                    "boundary_id": "wall",
                    "boundary_near": [6000.0, 150.0],
                },
            },
        }
    ]


def test_walls_at_other_heights_are_not_met(project_data):
    # A gable standing on the street wall's top, and a balcony rail passing above it.
    issues = _issues(
        project_data,
        _wall("gable", [6000, 160], [6000, 4000], base_mm=3000, height_mm=2000),
        _wall("rail", [3000, 400], [3000, 2000], base_mm=3500, height_mm=1000, thickness_mm=50),
    )
    assert issues == []


def test_an_end_at_a_joined_corner_meets_the_corner(project_data):
    # The street wall turns the corner into east; a partition beyond its end, along the
    # corner's inner face, meets the corner the join fills out.
    issues = _issues(
        project_data,
        _wall("east", [6000, 0], [6000, 4000]),
        _wall("partition", [6100, -150], [6100, -3000], thickness_mm=120, role="interior"),
    )
    assert [i for i in issues if i["code"] == "short_end"] == []


def test_a_short_ends_fix_closes_it_through_modify_elements(project_data, tmp_path):
    """The fix each short_end gives is modify_elements' Trim/Extend onto the face it points at:
    applied, the wall meets that face and the warning goes."""
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    project_data["elements"] = [
        project_data["elements"][0],
        _wall("east", [6000, 500], [6000, 4000]),
    ]
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project_data))
    [issue] = check_layout(service.workspace.load("test"))["issues"]
    service.modify_elements("test", 0, issue["fix"])
    fixed = service.workspace.load("test")
    east = next(e for e in fixed.elements if e.id == "east")
    assert list(east.start) == [6000, 150] and list(east.end) == [6000, 4000]
    assert check_layout(fixed)["issues"] == []
