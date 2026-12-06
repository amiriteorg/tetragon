import math

import pytest

from tetragon.coordinates import model_to_map
from tetragon.models import Project, Site
from tetragon.project_north import main_direction, squared


def turned(points, degrees, about=(0, 0)):
    a = math.radians(degrees)
    return [
        (
            about[0] + (x - about[0]) * math.cos(a) - (y - about[1]) * math.sin(a),
            about[1] + (x - about[0]) * math.sin(a) + (y - about[1]) * math.cos(a),
        )
        for x, y in points
    ]


RECTANGLE = [(0, 0), (10000, 0), (10000, 20000), (0, 20000)]


def test_main_direction_is_the_main_walls_square_to_the_axes():
    """A house's main walls, 8° off the grid, whichever way round its outline runs and wherever
    it starts; square walls count as one direction (at 50° they are 40° the other way); a
    shorter wing at 30° doesn't pull it, nor short kinks off square."""
    assert main_direction(RECTANGLE) == 0
    assert main_direction(turned(RECTANGLE, 8)) == pytest.approx(8, abs=1e-6)
    assert main_direction(turned(RECTANGLE, 8)[::-1]) == pytest.approx(8, abs=1e-6)
    closed = turned(RECTANGLE, -12)
    assert main_direction([*closed, closed[0]]) == pytest.approx(-12, abs=1e-6)
    assert main_direction(turned(RECTANGLE, 50)) == pytest.approx(-40, abs=1e-6)
    assert main_direction(turned(RECTANGLE, 45)) == pytest.approx(45, abs=1e-6)
    # An L: the main block at 8°, a 6 m wing off its end at 30°, a 400 mm kink at 20°.
    block = turned([(0, 0), (12000, 0), (12000, 9000), (0, 9000)], 8)
    wing = turned([(12000, 0), (18000, 0)], 30, about=(12000, 0))
    ell = [block[0], *turned([(12000, 0)], 8), wing[1], block[2], block[3]]
    assert main_direction(ell) == pytest.approx(8, abs=0.5)
    # A 300 mm jog in the long wall, there and back.
    kinked = turned([(0, 0), (6000, 0), (6200, 300), (6400, 0), (12000, 0), (12000, 9000),
                     (0, 9000)], 8)  # fmt: skip
    assert main_direction(kinked) == pytest.approx(8, abs=1e-6)
    assert main_direction([(0, 0)]) == 0


def world(element):
    """An element's plan points in the model, outline roofs' turned from their origin."""
    if element["kind"] == "wall":
        return [element["start"], element["end"]]
    if element["kind"] in ("slab",):
        return element["outline"]
    if element["kind"] == "roof" and element.get("roof_type") == "outline":
        return [
            (element["origin"][0] + x, element["origin"][1] + y)
            for x, y in turned(element["outline"], element.get("rotation_deg", 0))
        ]
    if element["kind"] in ("roof", "balcony"):
        # A rectangle's corner along its length: its origin and its rotation.
        a = math.radians(element.get("rotation_deg", 0))
        x, y = element["origin"]
        return [(x, y), (x + 1000 * math.cos(a), y + 1000 * math.sin(a))]
    if element["kind"] in ("sweep", "cornice", "gutter"):
        return [p[:2] for p in element["path"]]
    return []


def test_squared_turns_the_axes_and_keeps_the_model_on_the_map():
    """Revit's Rotate Project North on a model made from the map: its axes turn 8°; every
    wall, slab, roof (an outline roof's turn going into its outline), balcony, sweep, room
    and grid keeps its place on the map, and hosted doors ride their walls."""
    wall = turned([(0, 0), (10000, 0)], 8)
    project = Project.model_validate({
        "id": "p", "name": "P",
        "site": Site(origin_easting_m=700000, origin_northing_m=6170000).model_dump(mode="json"),
        "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 2800}],
        "elements": [
            {"id": "w", "kind": "wall", "storey": "g", "start": wall[0], "end": wall[1],
             "thickness_mm": 300, "height_mm": 2800},
            {"id": "d", "kind": "door", "storey": "g", "host": "w", "offset_mm": 2000,
             "width_mm": 900, "height_mm": 2100},
            {"id": "s", "kind": "slab", "storey": "g", "outline": turned(RECTANGLE, 8),
             "thickness_mm": 200},
            {"id": "r", "kind": "roof", "storey": "g", "roof_type": "outline",
             "origin": [500, 200], "rotation_deg": 3, "outline": RECTANGLE, "length_mm": 10000,
             "width_mm": 20000, "eaves_mm": 2800},
            {"id": "q", "kind": "roof", "storey": "g", "origin": [100, 100], "rotation_deg": 8,
             "length_mm": 4000, "width_mm": 3000, "eaves_mm": 2800},
            {"id": "b", "kind": "balcony", "storey": "g", "origin": [200, -1000],
             "rotation_deg": 8, "width_mm": 3000, "projection_mm": 1000},
            {"id": "c", "kind": "cornice", "storey": "g",
             "path": [[0, 0, 2600], [*turned([(10000, 0)], 8)[0], 2600]],
             "profile": [[0, 0], [200, 0], [0, 200]]},
        ],
        "rooms": [{"id": "rm", "name": "Stue", "storey": "g", "outline": turned(RECTANGLE, 8),
                   "label_position": [3000, 4000]}],
        "grids": [{"id": "g1", "name": "1", "start": [0, -1000], "end": [0, 21000]}],
    }).model_dump(mode="json")  # fmt: skip
    out = Project.model_validate(squared(project, 8)).model_dump(mode="json")
    assert out["site"]["north_angle_deg"] == 8
    before, after = Site.model_validate(project["site"]), Site.model_validate(out["site"])

    def on_map(site, points):
        return [model_to_map(site, (x, y, 0))[:2] for x, y in points]

    elements = {e["id"]: e for e in out["elements"]}
    for element in project["elements"]:
        old, new = world(element), world(elements[element["id"]])
        for p, q in zip(on_map(before, old), on_map(after, new), strict=True):
            assert math.dist(p, q) < 2e-6, (element["id"], p, q)
    start, end = elements["w"]["start"], elements["w"]["end"]
    assert abs(end[1] - start[1]) < 1e-3  # the wall now runs along x
    assert elements["r"]["rotation_deg"] == 0 and elements["q"]["rotation_deg"] == 0
    assert elements["d"] == next(e for e in project["elements"] if e["id"] == "d")
    for key, points in (
        ("rooms", lambda r: [*r["outline"], r["label_position"]]),
        ("grids", lambda g: [g["start"], g["end"]]),
    ):
        for old, new in zip(project[key], out[key], strict=True):
            for p, q in zip(on_map(before, points(old)), on_map(after, points(new)), strict=True):
                assert math.dist(p, q) < 2e-6, (key, p, q)


def test_squared_refuses_what_cannot_turn_with_the_model():
    """Sections and elevations look along the axes, so a model with views is refused; so is a
    reference calibrated to the model."""
    base = {"id": "p", "name": "P"}
    view = {"id": "v", "title": "A-A", "kind": "section", "axis": "x"}
    with pytest.raises(ValueError, match="views"):
        squared({**base, "drawings": [view]}, 8)
    reference = {"id": "ref", "name": "plan.png", "calibration": {"start": [0, 0]}}
    with pytest.raises(ValueError, match="calibrated"):
        squared({**base, "references": [reference]}, 8)
