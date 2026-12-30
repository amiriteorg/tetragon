"""What a small, cheap language model needs from the server: errors that say how to do it right in
the text it reads, and a tool list and results without padding, since it reads them on every
request (scripts/benchmark_models.py measures the difference)."""

import json

import jsonschema
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.config import Settings
from tetragon.models import ElementBase, Project
from tetragon.placing import walls_in_order
from tetragon.server import create_server
from tetragon.service import Tetragon
from tetragon.shapes import COMMON, KINDS, compact_schema, shape

WALL = {"id": "south", "kind": "wall", "storey": "ground", "start": [0, 0], "end": [6000, 0],
        "height_mm": 2500, "thickness_mm": 200}  # fmt: skip
DOOR = {"id": "front_door", "kind": "door", "storey": "ground", "host": "south",
        "offset_mm": 2550, "width_mm": 900, "height_mm": 2100}  # fmt: skip


@pytest.fixture
def server(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    storeys = [
        {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 2800},
        {"id": "first", "name": "First", "elevation_mm": 2800, "height_mm": 2800},
    ]
    service.workspace.save(
        Project.model_validate(
            {"id": "shed", "name": "Shed", "storeys": storeys, "elements": [WALL, DOOR]}
        )
    )
    return create_server(service)


async def ask(server, tool, **arguments):
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        return await client.call_tool(tool, arguments)


async def refused(server, tool, **arguments):
    result = await ask(server, tool, **arguments)
    assert result.isError
    text = result.content[0].text
    first, *advice = text.split("\n")
    assert first == f"Error executing tool {tool}: {result.structuredContent['message']}"
    return advice


async def test_a_wrong_record_is_told_all_its_kind_takes(server):
    roof = {"id": "r", "kind": "roof", "storey": "ground", "host": "south", "slope_deg": 30}
    slab = {"id": "s", "kind": "slab", "storey": "ground", "start": [0, 0]}
    advice = await refused(server, "apply_building_changes", project_id="shed",
                           expected_revision=0, elements=[roof, slab, {**roof, "id": "r2"}])  # fmt: skip
    assert advice[:2] == [shape("roof"), shape("slab")] and len(advice) == 3
    assert "eaves_mm" in advice[0] and "takes no host" in advice[0]


async def test_an_unknown_name_is_told_the_ones_that_exist(server):
    assert "Projects: shed." in await refused(server, "inspect_project", project_id="my_project")
    advice = await refused(server, "get_elements", project_id="shed", storey="first_floor")
    assert advice[0] == "Nearest storeys: first."
    advice = await refused(server, "get_elements", project_id="shed", storey="kaelder")
    assert advice[0] == "Storeys: ground, first."
    advice = await refused(server, "delete_elements", project_id="shed", expected_revision=0,
                           ids=["frontdoor"], dry_run=False)  # fmt: skip
    assert advice[0] == "Nearest elements: front_door."


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"offset_mm": 5500}, "offset_mm 5500 + width_mm 900 is more than south's length, 6000"),
        ({"height_mm": 2600}, "sill_mm 0 + height_mm 2600 is more than south's height_mm, 2500"),
    ],
)
async def test_an_opening_outside_its_wall_is_told_by_how_much(server, change, said):
    result = await ask(server, "set_element_parameters", project_id="shed", expected_revision=0,
                       ids=["front_door"], values=change)  # fmt: skip
    assert result.isError and said in result.content[0].text


async def test_results_come_without_indents_and_say_the_same(server):
    result = await ask(server, "inspect_project", project_id="shed", detail="full")
    (block,) = result.content
    assert "\n" not in block.text and '": ' not in block.text
    inspected = json.loads(block.text)
    assert {e["id"] for e in inspected["project"]["elements"]} == {"south", "front_door"}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_line_names_every_field_of_its_kind(kind):
    line = shape(kind)
    fields = KINDS[kind].model_fields
    for name in fields:
        if name not in ElementBase.model_fields:
            assert name in line, name
    needs, _, may = line.partition("; may have ")
    for name, field in fields.items():
        if field.is_required():
            assert name in needs, name
    assert set(COMMON.get(kind, ())) <= fields.keys()


async def test_a_line_makes_a_record_the_server_takes(server):
    """The advice followed to the letter: a gable roof on four walls of 2.5 m."""
    roof = {"id": "r", "kind": "roof", "storey": "ground", "origin": [-100, -100],
            "length_mm": 6200, "width_mm": 4200, "pitch_deg": 30,
            "eaves_mm": 2500 + 200 / 0.8660254}  # fmt: skip
    result = await ask(server, "apply_building_changes", project_id="shed", expected_revision=0,
                       elements=[roof], response="summary")  # fmt: skip
    assert not result.isError, result.content[0].text


async def test_the_short_schemas_accept_what_the_long_ones_did(server):
    long = {t.name: t.parameters for t in server._tool_manager.list_tools()}
    short = {t.name: t.inputSchema for t in await server.list_tools()}
    assert short.keys() == long.keys()
    assert len(json.dumps(short)) < 0.9 * len(json.dumps(long))

    def required(schema):
        return schema.get("required"), sorted(schema.get("properties", {}))

    for name in long:
        assert required(short[name]) == required(long[name]), name
        jsonschema.Draft202012Validator.check_schema(short[name])
    move = {"op": "move", "ids": ["south"], "dx_mm": 10, "dy_mm": 0}
    align = {"op": "align", "target_id": "south", "target_near": [0, 0],
             "reference_line": [[0, 0], [1, 1]]}  # fmt: skip
    for operation, fine in (
        (move, True),
        (align, True),
        ({**align, "target_near": [0]}, False),
        ({**align, "target_near": [0, 2e6]}, False),
        ({**move, "op": "shove"}, False),
    ):
        call = {"project_id": "shed", "expected_revision": 0, "operation": operation}
        for schema in (short, long):
            valid = jsonschema.Draft202012Validator(schema["modify_elements"]).is_valid(call)
            assert valid is fine, (operation, schema is short)


def test_only_generated_titles_go():
    schema = {
        "title": "Args",
        "type": "object",
        "properties": {
            "title": {"title": "Title", "type": "string", "default": "x"},
            "style": {"type": "object", "default": {"title": "kept"}},
        },
        "required": ["title"],
    }
    assert compact_schema(schema) == {
        "type": "object",
        "properties": {
            "title": {"type": "string", "default": "x"},
            "style": {"type": "object", "default": {"title": "kept"}},
        },
        "required": ["title"],
    }


async def saved(server, tool, **arguments):
    result = await ask(server, tool, project_id="shed", expected_revision=0, **arguments)
    assert not result.isError, result.content[0].text
    project = server.tetragon.workspace.load("shed").model_dump(mode="json")
    return {e["id"]: e for e in project["elements"]}, json.loads(result.content[0].text)


async def test_a_change_by_an_amount_starts_from_each_elements_own_value(server):
    elements, _ = await saved(server, "set_element_parameters", ids=["front_door"],
                              change_by={"height_mm": 200, "width_mm": -100})  # fmt: skip
    assert (elements["front_door"]["height_mm"], elements["front_door"]["width_mm"]) == (2300, 800)


async def test_a_change_by_an_amount_needs_a_number_and_one_meaning(server):
    for wrong in (
        {"change_by": {"hinge": 5}},
        {"change_by": {"height_mm": 5}, "values": {"height_mm": 2000}},
        {},
    ):
        result = await ask(server, "set_element_parameters", project_id="shed",
                           expected_revision=0, ids=["front_door"], **wrong)  # fmt: skip
        assert result.isError and result.structuredContent["code"] == "invalid_request"


async def test_center_puts_an_opening_in_the_middle_of_its_wall(server):
    window = {"id": "w", "kind": "window", "storey": "ground", "host": "east",
              "offset_mm": "center", "width_mm": 1200, "height_mm": 1000}  # fmt: skip
    east = {**WALL, "id": "east", "start": [6000, 0], "end": [6000, 4000]}
    elements, _ = await saved(server, "apply_building_changes", elements=[window, east])
    assert elements["w"]["offset_mm"] == 1400  # its wall comes in the same batch, after it
    result = await ask(server, "set_element_parameters", project_id="shed", expected_revision=1,
                       ids=["front_door"], values={"offset_mm": "center", "width_mm": 1000})  # fmt: skip
    assert not result.isError
    door = server.tetragon.workspace.load("shed").model_dump(mode="json")["elements"][1]
    assert (door["id"], door["offset_mm"], door["width_mm"]) == ("front_door", 2500, 1000)
    lost = {**window, "id": "lost", "host": "nowhere"}
    result = await ask(server, "apply_building_changes", project_id="shed", expected_revision=2,
                       elements=[lost])  # fmt: skip
    assert result.isError and "needs a host wall" in result.content[0].text


async def test_a_dry_run_says_first_that_nothing_was_saved(server):
    result = await ask(server, "delete_elements", project_id="shed", expected_revision=0,
                       ids=["front_door"])  # fmt: skip
    text = result.content[0].text
    assert text.startswith('{"note":"Dry run: nothing was saved. Call again with dry_run=false')
    assert len(server.tetragon.workspace.load("shed").elements) == 2
    _, done = await saved(server, "delete_elements", ids=["front_door"], dry_run=False)
    assert "note" not in done


async def test_the_summary_counts_each_storeys_elements(server):
    result = await ask(server, "inspect_project", project_id="shed", detail="summary")
    storeys = {s["id"]: s["elements"] for s in json.loads(result.content[0].text)["storeys"]}
    assert storeys == {"ground": {"wall": 1, "door": 1}, "first": {}}


async def test_a_listing_says_in_words_how_much_it_found(server):
    found = await ask(server, "get_elements", project_id="shed", limit=1)
    text = found.content[0].text
    # After the records, where a small model reads it last, and for every page.
    assert text.endswith('"found":"1 wall, 1 door"}')
    nothing = await ask(server, "get_elements", project_id="shed", kinds=["window"])
    assert nothing.structuredContent["found"] == "no elements"


async def test_a_write_counts_what_the_project_now_holds(server):
    result = await ask(server, "apply_building_changes", project_id="shed", expected_revision=0,
                       elements=[{**DOOR, "id": "back", "offset_mm": 200}], response="summary")  # fmt: skip
    assert json.loads(result.content[0].text)["by_kind"] == {"wall": 1, "door": 2}


async def test_an_id_used_twice_in_a_batch_is_named(server):
    door = {**DOOR, "id": "back"}
    result = await ask(server, "apply_building_changes", project_id="shed", expected_revision=0,
                       elements=[door, {**WALL, "id": "east"}, door])  # fmt: skip
    assert "Duplicate elements IDs in batch: back" in result.content[0].text


async def test_a_wall_drawn_twice_is_pointed_out(server):
    again = {**WALL, "id": "again", "start": [5000, 10], "end": [1000, 10]}
    crossing = {**WALL, "id": "crossing", "start": [3000, -2000], "end": [3000, 2000]}
    beside = {**WALL, "id": "beside", "start": [0, 200], "end": [6000, 200]}
    above = {**WALL, "id": "above", "base_mm": 2500}
    upstairs = {**WALL, "id": "upstairs", "storey": "first"}
    after = {**WALL, "id": "after", "phase_created": "new"}
    others = [crossing, beside, above, upstairs]
    result = await ask(server, "apply_building_changes", project_id="shed", expected_revision=0,
                       elements=[again, *others], response="summary")  # fmt: skip
    (warning,) = [w for w in json.loads(result.content[0].text)["warnings"] if "twice" in w]
    assert "again on south. Remove one of each" in warning
    # A wall that replaces a demolished one stands where it stood.
    result = await ask(server, "apply_building_changes", project_id="shed", expected_revision=1,
                       remove_elements=["again", "front_door"], response="summary",
                       elements=[{**WALL, "phase_demolished": "new"}, after])  # fmt: skip
    assert not [w for w in json.loads(result.content[0].text)["warnings"] if "twice" in w]


async def test_the_small_toolset_places_rooms_and_roofs_from_the_walls(server):
    small = create_server(server.tetragon, toolsets="core")
    box = [
        {**WALL, "id": "north", "start": [6000, 4000], "end": [0, 4000]},
        {**WALL, "id": "east", "start": [6000, 0], "end": [6000, 4000]},
        {**WALL, "id": "west", "start": [0, 4000], "end": [0, 0]},
    ]
    await saved(small, "apply_building_changes", elements=box)
    walls = ["south", "north", "east", "west"]  # not the order round the room
    room = await ask(small, "add_room", project_id="shed", expected_revision=1,
                     storey_id="ground", name="Store", wall_ids=walls)  # fmt: skip
    outline = json.loads(room.content[0].text)["room"]["outline"]
    assert sorted(map(tuple, outline)) == [(100, 100), (100, 3900), (5900, 100), (5900, 3900)]
    roof = await ask(small, "add_roof_over_walls", project_id="shed", expected_revision=2,
                     wall_ids=walls, pitch_deg=30, gable_wall_ids=["east", "west"])  # fmt: skip
    assert not roof.isError, roof.content[0].text


async def test_a_wrong_revision_is_told_the_right_one(server):
    change = dict(project_id="shed", elements=[{**DOOR, "width_mm": 1000}])
    advice = await refused(server, "apply_building_changes", expected_revision=4, **change)
    assert advice[0] == "Send this again with expected_revision=0."
    assert not (await ask(server, "apply_building_changes", expected_revision=0, **change)).isError
    # Someone else may have changed it since: that has to be read first.
    advice = await refused(server, "apply_building_changes", expected_revision=0, **change)
    assert advice[0] == ("If you made the changes since, send this again with expected_revision=1.")
    assert "inspect_project" in advice[1]


def test_walls_that_leave_a_gap_are_named():
    wall = dict(thickness_mm=200)
    a = dict(wall, id="a", start=[0, 0], end=[6000, 0])
    b = dict(wall, id="b", start=[6000, 0], end=[6000, 4000])
    c = dict(wall, id="c", start=[5000, 4000], end=[0, 4000])
    with pytest.raises(ValueError, match="the ends of b and c are 1000 mm apart"):
        walls_in_order([a, c, b])
    c["start"] = [6000, 4000]
    assert [w["id"] for w in walls_in_order([a, c, b])] in (list("abc"), list("cba"))


def ring(*ids, storey="ground"):
    """A 6 x 4 m ring of 200 mm walls."""
    corners = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]
    return [
        {**WALL, "id": i, "storey": storey, "start": corners[n], "end": corners[(n + 1) % 4]}
        for n, i in enumerate(ids)
    ]


async def test_a_room_without_an_outline_takes_the_whole_storey(server):
    change = dict(project_id="shed", expected_revision=0)
    await ask(server, "apply_building_changes", elements=ring("south", "e", "n", "w"), **change)
    room = dict(project_id="shed", storey_id="ground", name="Shop", expected_revision=1)
    # Empty lists are how small models leave an argument out.
    made = json.loads(
        (await ask(server, "add_room", **room, wall_ids=[], outline=[])).content[0].text
    )
    assert "warning" not in made
    outline = made["room"]["outline"]
    assert sorted(map(tuple, outline)) == [(100, 100), (100, 3900), (5900, 100), (5900, 3900)]
    # A partition makes two rooms of it, so the walls have to be named.
    partition = {**WALL, "id": "mid", "start": [3000, 0], "end": [3000, 4000]}
    room["expected_revision"] = 2
    await ask(server, "apply_building_changes", project_id="shed", expected_revision=2,
              elements=[partition])  # fmt: skip
    room["expected_revision"] = 3
    refusal = await ask(server, "add_room", **room)
    assert refusal.isError and "ground's walls don't make one ring" in refusal.content[0].text
    assert "Its walls: south, e, n, w, mid" in refusal.content[0].text


async def test_a_made_up_room_outline_is_noticed(server):
    await ask(server, "apply_building_changes", project_id="shed", expected_revision=0,
              elements=ring("south", "e", "n", "w"))  # fmt: skip
    made_up = [[-1000, -1000], [1000, -1000], [1000, 1000], [-1000, 1000]]
    result = await ask(server, "add_room", project_id="shed", expected_revision=1,
                       storey_id="ground", name="Shop", outline=made_up)  # fmt: skip
    said = json.loads(result.content[0].text)
    assert said["warning"].startswith("The outline runs through walls: south, w. Without wall_ids")
    note = "Room outlines that run through walls: room_1 through south, w"
    assert any(note in w for w in Project.model_validate(said["project"]).quality_notes())


def test_a_room_up_to_its_walls_runs_through_none():
    storey = [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 2800}]
    nib = {**WALL, "id": "nib", "start": [3000, 0], "end": [3000, 1500]}

    def notes(outline):
        rooms = [{"id": "shop", "name": "Shop", "storey": "ground", "outline": outline}]
        walls = [*ring("s", "e", "n", "w"), nib]
        return Project.model_validate(
            {"id": "p", "name": "P", "storeys": storey, "elements": walls, "rooms": rooms}
        ).quality_notes()

    for inset in (100, 0, -100):  # to the walls' inner faces, centre lines or outer faces
        a, b, c = inset, 6000 - inset, 4000 - inset
        assert not any("through walls" in n for n in notes([[a, a], [b, a], [b, c], [a, c]]))
    assert any(
        "shop through e" in n for n in notes([[100, 100], [8000, 100], [8000, 2000], [100, 2000]])
    )
