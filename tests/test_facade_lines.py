"""Glazed doors' transoms and glazing bars against the window transoms on their facade."""

import pytest

from tetragon.facade_lines import door_lines_off_transoms
from tetragon.lint import check_openings
from tetragon.models import Project


def _project(*elements):
    walls = [
        {"kind": "wall", "id": "street", "storey": "ground", "start": [0, 0], "end": [9000, 0],
         "height_mm": 3000, "role": "exterior"},
        {"kind": "wall", "id": "gable", "storey": "ground", "start": [9000, 0],
         "end": [9000, 6000], "height_mm": 3000, "role": "exterior"},
        {"kind": "wall", "id": "inner", "storey": "ground", "start": [0, 3000],
         "end": [9000, 3000], "height_mm": 3000, "thickness_mm": 120, "role": "interior"},
    ]  # fmt: skip
    window = {"kind": "window", "id": "window", "storey": "ground", "host": "street",
              "offset_mm": 500, "width_mm": 1200, "height_mm": 1500, "rows": 2}  # fmt: skip
    data = {"id": "t", "name": "T", "storeys": [{"id": "ground", "name": "Ground",
            "elevation_mm": 0, "height_mm": 3000}], "elements": [*walls, window, *elements]}  # fmt: skip
    # The window's transom: 900 sill + 60 frame + its lower pane + half the 40 mm mullion.
    return Project.model_validate(data).model_dump(mode="json")


def _door(host="street", offset=3000, **extra):
    return {"kind": "door", "id": "door", "storey": "ground", "host": host, "offset_mm": offset,
            "width_mm": 1000, "height_mm": 2400, "door_type": "glazed", **extra}  # fmt: skip


def _apply(data, fix):
    door = next(e for e in data["elements"] if e["id"] == "door")
    door.update(fix)
    return Project.model_validate(data).model_dump(mode="json")


def test_a_door_transom_just_off_the_window_transom_is_named_with_its_fix():
    # Leaf top at 2400 - 60 frame - 660 transom = 1680: 30 mm above the window's 1650.
    data = _project(_door(transom_height_mm=660))
    assert door_lines_off_transoms(data) == [
        {
            "door": "door",
            "line": "transom",
            "z_mm": 1680.0,
            "window": "window",
            "transom_z_mm": 1650.0,
            "off_mm": 30.0,
            "fix": {"transom_height_mm": 690.0},
        }
    ]
    assert door_lines_off_transoms(_apply(data, {"transom_height_mm": 690.0})) == []


def test_a_door_glazing_bar_just_off_is_moved_by_its_fix():
    bars = {"horizontal": [0.7], "width_mm": 24, "depth_mm": 8}
    data = _project(_door(glazing_bars=bars))
    [miss] = door_lines_off_transoms(data)
    # The bar: 60 leaf frame + 0.7 of the 2220 mm glass = 1614, 36 mm below.
    assert (miss["line"], miss["z_mm"], miss["off_mm"]) == ("glazing_bar_0", 1614.0, -36.0)
    fixed = _apply(data, miss["fix"])
    assert fixed["elements"][-1]["glazing_bars"]["horizontal"] == [pytest.approx(0.7162)]
    assert door_lines_off_transoms(fixed) == []


@pytest.mark.parametrize(
    "door",
    [
        _door(transom_height_mm=690),  # on the transom
        _door(transom_height_mm=695),  # 5 mm under: within the tolerance
        _door(transom_height_mm=500),  # 1840: a line of its own, 190 mm above
        _door(host="gable", offset=2000, transom_height_mm=660),  # another facade
        _door(host="inner", offset=2000, transom_height_mm=660),  # inside
        _door(door_type="panel"),  # no glazing lines
    ],
)
def test_lines_on_the_transom_far_off_or_elsewhere_pass(door):
    assert door_lines_off_transoms(_project(door)) == []


def test_a_line_up_to_the_near_distance_off_is_still_a_miss():
    # 1705: 55 mm above, well inside the 150 mm within which a line was meant to meet.
    misses = door_lines_off_transoms(_project(_door(transom_height_mm=635)))
    assert [m["off_mm"] for m in misses] == [55.0]


def test_lint_warns_with_the_fix():
    findings = [
        f for f in check_openings(_project(_door(transom_height_mm=660)))
        if f["code"] == "door_line_off_transom"
    ]  # fmt: skip
    assert findings == [
        {
            "code": "door_line_off_transom",
            "severity": "warning",
            "message": "Door 'door''s transom is 30 mm above window 'window''s transom on the "
            "same facade",
            "element_ids": ["door", "window"],
            "details": {
                "line": "transom",
                "z_mm": 1680.0,
                "transom_z_mm": 1650.0,
                "off_mm": 30.0,
                "fix": {"transom_height_mm": 690.0},
            },
        }
    ]


def test_align_door_lines_moves_transoms_and_bars_onto_the_window_transom(tmp_path):
    """align_door_lines (service and MCP): a dry run says what it would move, saving nothing;
    then the door's transom and another door's glazing bar land on the window's transom."""
    import asyncio

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.config import Settings
    from tetragon.server import create_server
    from tetragon.service import Tetragon

    bars = {"horizontal": [0.7], "width_mm": 24, "depth_mm": 8}
    data = _project(_door(transom_height_mm=660),
                    dict(_door(offset=5000, glazing_bars=bars), id="bar_door"))  # fmt: skip
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(data))
    preview = service.align_door_lines("t", 0, dry_run=True)
    assert preview["dry_run"] and preview["valid"] and service.workspace.load("t").revision == 0
    assert [(a["door"], a["line"], a["off_mm"]) for a in preview["aligned"]] == [
        ("door", "transom", 30.0), ("bar_door", "glazing_bar_0", -36.0)
    ]  # fmt: skip
    with pytest.raises(ValueError, match="not doors"):
        service.align_door_lines("t", 0, ["window"])

    async def call():
        server = create_server(service)
        async with create_connected_server_and_client_session(server._mcp_server) as client:
            return await client.call_tool(
                "align_door_lines",
                {"project_id": "t", "expected_revision": 0, "door_ids": ["door"],
                 "response": "summary"},
            )  # fmt: skip

    result = asyncio.run(call())
    assert not result.isError, result.content
    saved = service.workspace.load("t").model_dump(mode="json")
    assert saved["revision"] == 1
    # Only the door asked for: its transom on the window's; the bar door still off.
    assert [m["door"] for m in door_lines_off_transoms(saved)] == ["bar_door"]
    service.align_door_lines("t", 1)
    assert door_lines_off_transoms(service.workspace.load("t").model_dump(mode="json")) == []
    with pytest.raises(ValueError, match="No glazed door line"):
        service.align_door_lines("t", 2)
