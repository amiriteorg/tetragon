"""Revit's Paint and Split Face (models.Paint, placing.painted)."""

import pytest
from pydantic import ValidationError

from tetragon import placing
from tetragon.models import Project

STOREYS = [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]
WALL = {"id": "w", "kind": "wall", "storey": "g", "start": [0, 0], "end": [6000, 0],
        "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}  # fmt: skip
PROJECT = {"id": "p", "name": "Paint", "storeys": STOREYS, "elements": [WALL]}


def test_paint_covers_a_face_or_a_split_region_of_it():
    whole = placing.painted(PROJECT, "w", material="White render", display_color="#f2efe8")
    assert whole == {"kind": "paint", "id": "paint_1", "storey": "g", "host": "w",
                     "face": "exterior", "material": "White render",
                     "display_color": "#f2efe8"}  # fmt: skip
    plinth = placing.painted(PROJECT, "w", "exterior", "Dark grey paint",
                             region_mm=(0, 0, 6000, 600))  # fmt: skip
    assert plinth["region_mm"] == [0, 0, 6000, 600]
    assert plinth["display_color"] == placing.PAINT_COLOURS["Dark grey paint"]  # its own colour
    assert "display_color" not in placing.painted(PROJECT, "w", material="Lime wash")
    Project.model_validate({**PROJECT, "elements": [WALL, whole, {**plinth, "id": "paint_2"}]})


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"wall_id": "nope"}, "no wall"),
        ({"region_mm": (0, 0, 7000, 600)}, "runs off wall"),
        ({"region_mm": (0, 0, 5, 600)}, "10 mm"),
    ],
)
def test_paint_is_refused_where_it_does_not_fit(kwargs, message):
    wall_id = kwargs.pop("wall_id", "w")
    with pytest.raises(ValueError, match=message):
        placing.painted(PROJECT, wall_id, **kwargs)


def test_paint_stays_on_straight_basic_walls_and_goes_with_its_wall():
    from tetragon.edits import deleted

    paint = placing.painted(PROJECT, "w")
    curved = {**WALL, "arc_mm": 1000}
    with pytest.raises(ValidationError, match="straight basic wall"):
        Project.model_validate({**PROJECT, "elements": [curved, paint]})
    data = Project.model_validate({**PROJECT, "elements": [WALL, paint]}).model_dump(mode="json")
    assert deleted(data, ["w"])["remove"] == ["w", "paint_1"]


def test_paint_renders_by_its_material():
    from tetragon.render_mesh import material_role

    for material, role in (("Red brick slips", "brick"), ("Timber cladding", "deck"),
                           ("Zinc cladding", "zinc"), ("Painted render", "plaster")):  # fmt: skip
        assert material_role({"kind": "paint", "material": material}, 0, 1) == role


def test_the_service_paints_several_walls(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    other = {**WALL, "id": "v", "start": [6000, 0], "end": [6000, 4000]}
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate({**PROJECT, "elements": [WALL, other]}))
    result = service.add_paint("p", 0, ["w", "v"], material="Red brick slips",
                               region_mm=[0, 0, 4000, 900])  # fmt: skip
    assert result["added"] == ["paint_1", "paint_2"]


def test_floors_and_roofs_take_paint_on_top_or_bottom_and_ceilings_on_their_soffit():
    slab = {"id": "f", "kind": "slab", "storey": "g", "thickness_mm": 200,
            "outline": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}  # fmt: skip
    roof = {"kind": "roof", "id": "r", "storey": "g", "origin": [0, 0], "length_mm": 6000,
            "width_mm": 4000, "eaves_mm": 3000}  # fmt: skip
    ceiling = {"id": "c", "kind": "ceiling", "storey": "g", "height_mm": 2600,
               "outline": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}  # fmt: skip
    data = {**PROJECT, "elements": [WALL, slab, roof, ceiling]}
    assert placing.painted(data, "f", "top", "Timber cladding")["face"] == "top"
    assert placing.painted(data, "r", "bottom", "Timber cladding")["host"] == "r"
    assert placing.painted(data, "c", "bottom")["face"] == "bottom"
    with pytest.raises(ValueError, match="ceiling's paint is on its bottom"):
        placing.painted(data, "c", "top")
    with pytest.raises(ValueError, match="wall's paint is on its exterior or interior"):
        placing.painted(data, "w", "top")
    with pytest.raises(ValueError, match="Split Face is on walls"):
        placing.painted(data, "f", "top", region_mm=(0, 0, 1000, 1000))


SLAB = {"id": "f", "kind": "slab", "storey": "g", "thickness_mm": 200,
        "outline": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}  # fmt: skip
RUG = [(1000, 1000), (3000, 1000), (3000, 2500), (1000, 2500)]


def test_a_floors_split_face_is_a_plan_outline_and_a_walls_a_region():
    data = {**PROJECT, "elements": [WALL, SLAB]}
    rug = placing.painted(data, "f", "top", "Timber cladding", outline_mm=RUG)
    assert rug["outline_mm"] == [[1000, 1000], [3000, 1000], [3000, 2500], [1000, 2500]]
    Project.model_validate({**data, "elements": [WALL, SLAB, rug]})
    with pytest.raises(ValueError, match="wall's Split Face is a region_mm"):
        placing.painted(data, "w", outline_mm=RUG)
    with pytest.raises(ValueError, match="region .* or an outline, not both"):
        placing.painted(data, "f", "top", region_mm=(0, 0, 100, 100), outline_mm=RUG)
    with pytest.raises(ValueError, match="10 mm each way, not a line"):
        placing.painted(data, "f", "top", outline_mm=[(0, 0), (2000, 0), (4000, 5)])


def test_a_split_face_moves_turns_and_mirrors_with_its_floor_and_stays_on_copying():
    rug = placing.painted({**PROJECT, "elements": [SLAB]}, "f", "top", outline_mm=RUG)
    elements = [SLAB, rug]
    moved = {r["id"]: r for r in placing.moved_all(elements, ["f"], 500, 0)}
    assert moved["paint_1"]["outline_mm"][0] == [1500, 1000]
    turned = {r["id"]: r for r in placing.rotated_all(elements, ["f"], (0, 0), 90)}
    assert turned["paint_1"]["outline_mm"][0] == [-1000, 1000]
    mirrored = {r["id"]: r for r in placing.mirrored_all(elements, ["f"], (0, 0), (0, 1), False)}
    assert mirrored["paint_1"]["outline_mm"][-1] == [-1000, 1000]  # reversed, still a ring
    copies = placing.copied(elements, ["f"], 10000, 0)
    assert [c["kind"] for c in copies] == ["slab"]  # the copy is the floor's alone
    # Selected with its floor, it moves once.
    both = placing.moved_all(elements, ["f", "paint_1"], 500, 0)
    assert [r["id"] for r in both] == ["f", "paint_1"]


def test_the_service_splits_a_floors_face(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate({**PROJECT, "elements": [WALL, SLAB]}))
    result = service.add_paint("p", 0, ["f"], face="top", material="Timber cladding",
                               outline_mm=[list(p) for p in RUG])  # fmt: skip
    assert result["added"] == ["paint_1"]
