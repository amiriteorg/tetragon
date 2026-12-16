"""photos_of_element: the Skråfoto obliques that see a wall's exterior, most squarely first."""

import pytest

from tetragon.models import Project
from tetragon.service import facing_photos


def photo(direction, collection="skraafotos2025", item="2025_00_00_2_0000_00000001_100mm"):
    return {"collection": collection, "item_id": item, "direction": direction,
            "datetime": collection[-4:], "gsd": 0.1}  # fmt: skip


CHOICES = [photo("north"), photo("east"), photo("south"), photo("west"), photo("nadir"),
           photo("north", "skraafotos2023"), photo("east", "skraafotos2023")]  # fmt: skip


def test_a_south_facing_facade_is_seen_from_the_north_photos_newest_first():
    found = facing_photos(CHOICES, 180.0, limit=5)
    assert [(p["direction"], p["collection"]) for p in found] == [
        ("north", "skraafotos2025"), ("north", "skraafotos2023")]  # fmt: skip
    assert found[0]["facing"] == 1.0
    # Facing south-east: the north photos and the west ones see it, at 45°; nadir never.
    found = facing_photos(CHOICES, 135.0, limit=5)
    assert {p["direction"] for p in found} == {"north", "west"}
    assert {p["facing"] for p in found} == {0.707}
    assert facing_photos(CHOICES, 180.0, limit=1) == [{**photo("north"), "facing": 1.0}]
    assert facing_photos([photo("nadir")], 0.0) == []


@pytest.fixture
def service(tmp_path, monkeypatch):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    # Local x runs east, y north, rotated 90° anticlockwise on the map (north_angle_deg 90):
    # local +x is map north.
    site = {"origin_easting_m": 720000.0, "origin_northing_m": 6170000.0,
            "origin_elevation_m": 10.0, "north_angle_deg": 90.0}  # fmt: skip
    storeys = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
    wall = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [10000, 0],
            "height_mm": 6000, "thickness_mm": 400}  # fmt: skip
    window = {"id": "win", "kind": "window", "storey": "g", "host": "w", "offset_mm": 2000,
              "width_mm": 1000, "height_mm": 1400, "sill_mm": 900}  # fmt: skip
    service.workspace.save(Project.model_validate({"id": "p", "name": "Photos", "site": site,
                                                   "storeys": storeys,
                                                   "elements": [wall, window]}))  # fmt: skip
    asked = []
    monkeypatch.setattr(service, "_skraafoto_choices",
                        lambda e, n, h: asked.append((e, n, h)) or list(CHOICES))  # fmt: skip
    monkeypatch.setattr(service, "skraafoto_view",
                        lambda c, i, e, n, h, size, px: {"image": f"{c}/{i}.jpg", "size": size})  # fmt: skip
    service.asked = asked
    return service


def test_a_walls_photos_look_at_its_exterior_on_the_map(service):
    result = service.photos_of_element("p", "w")
    # The wall runs local +x (map north); its exterior, to its right, faces local -y: map east.
    assert result["facing_deg"] == 90.0
    # Seen by the photos looking west: the one west photo among the choices.
    assert [p["direction"] for p in result["photos"]] == ["west"]
    ((easting, northing, elevation),) = service.asked
    assert (easting, northing) == pytest.approx((720000.2, 6170005.0))  # its face's middle
    assert elevation == pytest.approx(13.0)
    assert result["photos"][0]["image"].endswith(".jpg") and result["photos"][0]["size"] == 20.0
    # A window: its own middle on the face.
    found = service.photos_of_element("p", "win", size_m=8)
    assert service.asked[-1] == pytest.approx((720000.2, 6170002.5, 11.6))
    assert found["wall_id"] == "w" and found["photos"][0]["size"] == 8
    with pytest.raises(ValueError, match="no element"):
        service.photos_of_element("p", "nope")


def test_photos_of_element_passes_its_schema(service):
    """Over MCP, through the SDK's own output validation."""
    import asyncio
    import json

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.server import create_server

    async def call():
        async with create_connected_server_and_client_session(
            create_server(service)._mcp_server
        ) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            args = {"project_id": "p", "element_id": "win"}
            return tools, await client.call_tool("photos_of_element", args)

    tools, found = asyncio.run(call())
    assert not found.isError, found.content
    assert tools["photos_of_element"].outputSchema["type"] == "object"
    assert found.structuredContent == json.loads(found.content[0].text)
    assert found.structuredContent["wall_id"] == "w" and found.structuredContent["photos"]
