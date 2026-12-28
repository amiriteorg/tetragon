"""The harness that holds a Revit reader to Revit's own export (docs/revit-support.md), on
invented elements: it must notice what a reader gets wrong or leaves out."""

import importlib.util
import math
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "revit_compare", Path(__file__).parents[1] / "scripts" / "revit_compare.py"
)
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)

FT = 304.8
EPISODE = "febca921-4af3-4f30-b2b5-c677d9ce17cd"


def test_a_global_id_comes_from_the_unique_id():
    # Both as Revit 2024 wrote them, for a window and its wall in a public sample.
    assert rc.global_id(f"{EPISODE}-0000e818") == "3_lAaXIlDFCBArndVPpl$L"
    assert rc.global_id(f"{EPISODE}-0000e817") == "3_lAaXIlDFCBArndVPpl$Q"


def test_jambs_stay_put_when_the_wall_is_reversed():
    a, b, jambs = (0, 0), (6000, 0), [(1900, 0), (3100, 0)]
    assert [rc.along(p, a, b)[0] for p in jambs] == [1900, 3100]
    assert sorted(rc.along(p, b, a)[0] for p in jambs) == [2900, 4100]
    assert rc.along((0, 150), a, b)[1] == 150  # to the left
    assert rc.along((0, 150), b, a)[1] == -150


def solid(x, y, height=10.0, points=None):
    profile = {"ArbitraryClosed": {"points": points}} if points else None
    return {
        "width_feet": x,
        "depth_feet": y,
        "height_feet": height,
        "profile_override": profile,
    }


def layers(normal, width=1.0, stacked=False):
    return {"exterior_normal": normal, "layers": [{"width_feet": width}], "stacked": stacked}


@pytest.mark.parametrize(
    ("box", "angle", "normal", "direction", "length", "width"),
    [
        ((20.0, 1.0), None, (0, 1), (1, 0), 20, 1),  # along X
        ((1.0, 20.0), None, (1, 0), (0, 1), 20, 1),  # along Y without a turn: thickness first
        ((20.0, 1.0), math.pi / 2, (-1, 0), (0, 1), 20, 1),  # along Y by a turn
        ((0.5, 0.4), None, (1, 0), (0, 1), 0.4, 0.5),  # shorter than it is thick
    ],
)
def test_a_walls_direction_comes_from_its_layers_not_its_longer_side(
    box, angle, normal, direction, length, width
):
    (ux, uy), (first, last), across = rc.wall_sides(solid(*box), angle, layers(normal))
    assert abs(ux * direction[0] + uy * direction[1]) == pytest.approx(1)
    assert (last - first, across) == pytest.approx((length, width))


def test_a_wall_whose_sides_nothing_tells_apart_has_no_line():
    assert rc.wall_sides(solid(20, 1), None, None) is None
    assert rc.wall_sides(solid(20, 1), None, layers((0, 1), stacked=True)) is None
    assert rc.wall_sides(solid(20, 1), None, layers((0.6, 0.8))) is None


def test_a_walls_ends_are_its_outlines_not_half_its_length_each_way():
    lopsided = solid(20, 1, points=[[-9, -0.5], [11, -0.5], [11, 0.5], [-9, 0.5]])
    assert rc.wall_sides(lopsided, None, layers((0, 1)))[1] == (-9, 11)


def element(tag, kind, z=0.0, **given):
    return {
        "tag": tag,
        "ifc_type": kind,
        "global_id": rc.global_id(f"{EPISODE}-{int(tag):08x}"),
        "storey": {"elevation_ft": 0.0},
        "host_tag": None,
        "location_ft": [10.0, 0.0, z],
        "rotation_rad": None,
        "extrusion": None,
        "solid": None,
        "opening_cut": None,
        "size": None,
        "layers": None,
    } | given


def probe():
    """A 20 x 10 x 1 ft wall along X with a 4 x 5 ft window, 3 ft up and 8 ft along."""
    return {
        "saved": [
            {"id": 7, "unique_id": f"{EPISODE}-00000007", "class_name": "SWall"},
            {"id": 8, "unique_id": f"{EPISODE}-00000008", "class_name": "FamilyInstance"},
        ],
        "elements": [
            element("7", "IFCWALL", extrusion=solid(20.0, 1.0), layers=layers((0, 1))),
            element(
                "8",
                "IFCWINDOW",
                3.0,
                host_tag="7",
                size={"width_feet": 4.0, "height_feet": 5.0},
                opening_cut={
                    "centre_feet": [0, 0],
                    "x_dim_feet": 4.0,
                    "y_dim_feet": 1.0,
                    "z_range_feet": [0, 5],
                },
            ),
        ],
        "voids": [],
    }


def export():
    """The same wall and window as Revit would export them."""
    identity = {"storey_mm": 0.0}
    wall = identity | {
        "global_id": rc.global_id(f"{EPISODE}-00000007"),
        "straight": True,
        "line": [(0.0, 0.0), (20 * FT, 0.0)],
        "body": (0.0, 20 * FT),
        "width_mm": FT,
        "centre_mm": 0.0,
        "bottom_mm": 0.0,
        "top_mm": 10 * FT,
        "net_mm3": (20 * 10 - 4 * 5) * FT**3,
    }
    window = identity | {
        "class": "IfcWindow",
        "global_id": rc.global_id(f"{EPISODE}-00000008"),
        "host": "7",
        "corners": [(x * FT, y * FT, z * FT) for x in (8, 12) for y in (-0.5, 0.5) for z in (3, 8)],
        "width_mm": 4 * FT,
        "height_mm": 5 * FT,
    }
    return {"walls": {"7": wall}, "fills": {"8": [window]}, "slabs": {}, "voids": rc.Counter()}


def wrong(want, read):
    result = rc.compare(want, rc.rvt_rs(read))
    return {r["field"] for r in result["fields"] if r["match"] < r["compared"]}


def test_a_faithful_reading_matches_everywhere():
    result = rc.compare(export(), rc.rvt_rs(probe()))
    assert all(r["match"] == r["compared"] == 1 for r in result["fields"])
    assert result["unjoined"] == 0
    assert {r["field"] for r in result["fields"]} >= {
        "wall: GlobalId made from the saved UniqueId",
        "wall: net volume, 0.5 %",
        "window: host wall",
        "window: opening's first jamb along Revit's line",
    }


def test_an_opening_ten_millimetres_low_is_seen():
    read = probe()
    read["elements"][1]["opening_cut"]["z_range_feet"] = [0, 5 - 10 / FT]
    assert wrong(export(), read) == {"window: opening's top"}


def test_an_opening_the_reader_drops_without_a_word_is_seen():
    want = export()
    want["voids"]["7"] = 1
    want["walls"]["7"]["net_mm3"] *= 0.8
    read = probe()
    read["saved"].append({"id": 9, "class_name": "VarSketch", "owner_id": 7})
    # The wall that owns a sketch is named as such: that is how an importer can tell.
    assert wrong(want, read) == {
        "wall with an edited profile: net volume, 0.5 %",
        "wall: number of unfilled openings",
    }


def test_the_wrong_host_and_storey_are_seen():
    read = probe()
    read["elements"][1] |= {"host_tag": "70", "storey": None}
    assert wrong(export(), read) >= {"window: host wall", "window: storey"}


def test_missing_extra_and_unjoined_elements_are_counted():
    read = probe()
    read["elements"] += [
        element("9", "IFCSLAB"),  # no saved record: never paired by position or name
        element("7", "IFCROOF"),
    ]
    del read["elements"][0]
    read["saved"].append({"id": 6, "unique_id": f"{EPISODE}-00000006", "class_name": "SWall"})
    read["elements"].append(element("6", "IFCWALL"))
    result = rc.compare(export(), rc.rvt_rs(read))
    assert result["coverage"]["walls"] == {
        "revit": 1,
        "reader": 1,
        "missing": ["7"],
        "extra": ["6"],
    }
    assert result["unjoined"] == 1


def dll_wall(**given):
    return {
        "id": 7,
        "type": 1,
        "p0": [0, 0, 0],
        "p1": [20, 0, 0],
        "base_level": 1,
        "base_offset": 0.0,
        "top_level": -1,
        "top_offset": 0.0,
        "height": 10.0,
    } | given


def dll(*chains):
    types = {"wall_types": [{"id": 1, "width": 1.0}]}
    levels = {"chains": [{"levels": [{"id": 1, "elevation": 0.0}, {"id": 2, "elevation": 12.0}]}]}
    return rc.revit_dll({"chains": [{"walls": c} for c in chains]}, types, levels)


def test_the_comparators_heights_and_repeated_walls():
    assert dll([dll_wall()])["7"]["top_mm"] == pytest.approx(10 * FT)
    assert dll([dll_wall(top_level=2, top_offset=-1.0)])["7"]["top_mm"] == pytest.approx(11 * FT)
    assert set(dll([dll_wall()], [dll_wall()])) == {"7"}
    assert dll([dll_wall()], [dll_wall(height=11.0)]) == {}  # two copies that disagree


def test_a_height_the_comparator_did_not_read_is_a_miss_not_a_zero():
    result = rc.compare(export(), rc.rvt_rs(probe()), dll([dll_wall(height=None)]))
    top = next(r for r in result["fields"] if r["field"] == "revit-dll wall: top")
    assert (top["match"], top["largest_miss"], top["misses"]) == (0, None, ["7"])


class NumpyLike(float):
    """IfcOpenShell's placements are numpy numbers, whose comparisons aren't the bool True."""

    def __sub__(self, other):
        return NumpyLike(float(self) - float(other))

    def __abs__(self):
        return NumpyLike(abs(float(self)))

    def __le__(self, other):
        return int(float(self) <= other)


def test_a_difference_in_numpys_numbers_is_reported_too():
    table = rc.Table()
    table.number("top", "7", NumpyLike(10), 10.5)
    table.number("top", "8", NumpyLike(10), 20)
    (row,) = table.report()
    assert (row["match"], row["largest_match"], row["largest_miss"]) == (1, 0.5, 10)
