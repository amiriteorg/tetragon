"""Revit's profile family sketched in a view (tetragon.profiles.profile_from_detailing): a
view's detail lines joined into a closed profile and its voids about an insertion point, saved
to the library as a sweep, cornice or gutter family (MCP profile_family_from_view)."""

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.models import Project
from tetragon.profiles import profile_from_detailing
from tetragon.server import create_server

# A section looking north (axis y, direction -1): its frame is the model's x across, z up.
SECTION = {"id": "aa", "title": "A-A", "kind": "section", "axis": "y", "position_mm": 2000,
           "direction": -1, "scale": 5, "detail": "architectural"}  # fmt: skip


def line(id, *points):
    return {"id": id, "kind": "detail_line", "points": [[x, 2000, z] for x, z in points]}


# A stepped cornice about (1000, 3000): its outline in three lines drawn every which way
# (one backwards), a drip groove's void as a filled region inside it.
SKETCH = [
    line("base", (1000, 3000), (1180, 3000), (1180, 3040)),
    line("steps", (1000, 3150), (1180, 3150), (1180, 3110), (1120, 3110), (1120, 3040.3)),
    line("back", (1180.2, 3040), (1120, 3040), (1120.1, 3040.2)),
    line("wall", (1000, 3150), (1000, 3000)),
    {"id": "groove", "kind": "filled_region", "fill_pattern": "solid",
     "points": [[1040, 2000, 3010], [1060, 2000, 3010], [1060, 2000, 3020], [1040, 2000, 3020]]},
]  # fmt: skip


def drawing(*annotations):
    return {**SECTION, "annotations": list(annotations)}


def area(ring):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True))


def test_a_views_detail_lines_join_into_a_profile_and_its_voids():
    profile, voids = profile_from_detailing(
        drawing(*SKETCH), ["base", "steps", "back", "wall", "groove"], (1000, 3000)
    )
    # About the insertion point, x right and y up; ends within half a millimetre meet.
    want = [(0, 0), (180, 0), (180, 40), (120, 40), (120, 110), (180, 110), (180, 150), (0, 150)]
    got = sorted(map(tuple, profile))
    assert len(got) == len(want)
    for p, q in zip(got, sorted(want), strict=True):
        assert p == pytest.approx(q, abs=0.5)
    assert area(profile) > 0  # anticlockwise
    (void,) = voids
    assert sorted(map(tuple, void)) == [(40, 10), (40, 20), (60, 10), (60, 20)]
    assert area(void) < 0
    # It is a sweep family's section as the library takes it.
    from tetragon.studio import profile_family_payload

    payload = profile_family_payload("drip_cornice", "Drip cornice", "cornice", profile, voids)
    from tetragon.library import Family

    Family.model_validate(payload)


def test_a_sketch_that_does_not_close_is_refused_where():
    ids = ["base", "steps", "back", "wall"]
    with pytest.raises(ValueError, match=r"an open end at \(1000, 3000\)"):
        profile_from_detailing(drawing(*SKETCH), ids[:3], (0, 0))
    spur = line("spur", (1180, 3000), (1250, 2950))
    with pytest.raises(ValueError, match=r"3 lines meeting at \(1180, 3000\)"):
        profile_from_detailing(drawing(*SKETCH, spur), [*ids, "spur"], (0, 0))
    away = {"id": "away", "kind": "filled_region",
            "points": [[2000, 2000, 3000], [2010, 2000, 3000], [2010, 2000, 3010]]}  # fmt: skip
    with pytest.raises(ValueError, match="lies outside the profile"):
        profile_from_detailing(drawing(*SKETCH, away), [*ids, "away"], (0, 0))
    note = {"id": "n", "kind": "text", "text": "x", "points": [[0, 2000, 0]]}
    with pytest.raises(ValueError, match="is a text"):
        profile_from_detailing(drawing(note), ["n"], (0, 0))
    with pytest.raises(ValueError, match="no detail lines missing"):
        profile_from_detailing(drawing(*SKETCH), ["missing"], (0, 0))


async def test_the_mcp_tool_saves_a_library_family(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    data = {"id": "p", "name": "P", "drawings": [drawing(*SKETCH)]}
    service.workspace.save(Project.model_validate(data))
    server = create_server(service)
    args = {"project_id": "p", "view_id": "aa", "insertion_point": [1000, 3000],
            "line_ids": ["base", "steps", "back", "wall", "groove"],
            "family_id": "drip_cornice", "name": "Drip cornice", "kind": "cornice",
            "material": "Sandstone"}  # fmt: skip
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        saved = await client.call_tool("profile_family_from_view", args)
        again = await client.call_tool("profile_family_from_view", args)
        updated = await client.call_tool("profile_family_from_view",
                                         {**args, "expected_revision": 0})  # fmt: skip
    assert not saved.isError, saved.content
    family = json.loads(saved.content[0].text)
    assert family["kind"] == "cornice" and family["revision"] == 0
    assert family["parameters"]["material"] == "Sandstone"
    assert len(family["parameters"]["profile"]) == 8
    assert len(family["parameters"]["profile_voids"]) == 1
    assert again.isError  # an update needs its expected_revision
    assert json.loads(updated.content[0].text)["revision"] == 1
    # The project is not changed.
    assert service.workspace.load("p").revision == 0
