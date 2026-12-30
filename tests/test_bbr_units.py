"""BBR's registered units: joining, what to check against older drawings, and party lines."""

import json
import math
import re

import httpx
import pytest

from tetragon.bbr_units import (
    _area,
    _floor_names,
    _left_of,
    compact_floor_lines,
    normal_floor,
    plan_party_lines,
    reconcile_project_units,
    summarize_building_units,
)
from tetragon.config import Settings
from tetragon.documentation import standard_views
from tetragon.layout import check_layout
from tetragon.models import Project, Storey, Wall
from tetragon.providers import DanishData, ProviderError
from tetragon.service import Tetragon


def _sample_bbr_records():
    """Realistic Copenhagen tenement: ground shop+flat, 1-4 two flats (th 108/tv 86), 5 merged."""
    sw_id = "11111111-1111-1111-1111-111111111111"
    hus_id = "22222222-2222-2222-2222-222222222222"
    floors = [
        {
            "id_lokalId": "f-kl",
            "eta006BygningensEtagebetegnelse": "kl",
            "eta020SamletArealAfEtage": 120,
            "eta025Etagetype": "2",
        },
        {"id_lokalId": "f-st", "eta006BygningensEtagebetegnelse": "st", "eta025Etagetype": "0"},
        {"id_lokalId": "f-1", "eta006BygningensEtagebetegnelse": "1", "eta025Etagetype": "0"},
        {"id_lokalId": "f-2", "eta006BygningensEtagebetegnelse": "2", "eta025Etagetype": "0"},
        {"id_lokalId": "f-5", "eta006BygningensEtagebetegnelse": "5", "eta025Etagetype": "1"},
    ]
    stairwells = [{"id_lokalId": sw_id, "opg020Elevator": "0", "adgangFraHusnummer": hus_id}]
    addresses = [
        {
            "id_lokalId": "a-st-tv",
            "adressebetegnelse": "Testgade 23, st. tv",
            "etagebetegnelse": "st",
            "doerbetegnelse": "tv",
            "husnummer": hus_id,
        },
        {
            "id_lokalId": "a-st-th",
            "adressebetegnelse": "Testgade 23, st. th",
            "etagebetegnelse": "st",
            "doerbetegnelse": "th",
            "husnummer": hus_id,
        },
        {
            "id_lokalId": "a-1-tv",
            "adressebetegnelse": "Testgade 23, 1. tv",
            "etagebetegnelse": "1",
            "doerbetegnelse": "tv",
            "husnummer": hus_id,
        },
        {
            "id_lokalId": "a-1-th",
            "adressebetegnelse": "Testgade 23, 1. th",
            "etagebetegnelse": "1",
            "doerbetegnelse": "th",
            "husnummer": hus_id,
        },
        {
            "id_lokalId": "a-2-tv",
            "adressebetegnelse": "Testgade 23, 2. tv",
            "etagebetegnelse": "2",
            "doerbetegnelse": "tv",
            "husnummer": hus_id,
        },
        {
            "id_lokalId": "a-2-th",
            "adressebetegnelse": "Testgade 23, 2. th",
            "etagebetegnelse": "2",
            "doerbetegnelse": "th",
            "husnummer": hus_id,
        },
        {
            "id_lokalId": "a-5",
            "adressebetegnelse": "Testgade 23, 5.",
            "etagebetegnelse": "5",
            "doerbetegnelse": "",
            "husnummer": hus_id,
        },
    ]
    units = [
        {
            "id_lokalId": "u1",
            "enh020EnhedensAnvendelse": "322",
            "enh026EnhedensSamledeAreal": 172,
            "enh028ArealTilErhverv": 172,
            "enh031AntalVaerelser": 2,
            "adresseIdentificerer": "a-st-tv",
            "etage": "f-st",
            "opgang": sw_id,
        },
        {
            "id_lokalId": "u2",
            "enh020EnhedensAnvendelse": "140",
            "enh026EnhedensSamledeAreal": 108,
            "enh027ArealTilBeboelse": 108,
            "enh031AntalVaerelser": 2,
            "adresseIdentificerer": "a-st-th",
            "etage": "f-st",
            "opgang": sw_id,
        },
        {
            "id_lokalId": "u3",
            "enh020EnhedensAnvendelse": "140",
            "enh026EnhedensSamledeAreal": 86,
            "enh027ArealTilBeboelse": 86,
            "enh031AntalVaerelser": 3,
            "adresseIdentificerer": "a-1-tv",
            "etage": "f-1",
            "opgang": sw_id,
        },
        {
            "id_lokalId": "u4",
            "enh020EnhedensAnvendelse": "140",
            "enh026EnhedensSamledeAreal": 108,
            "enh027ArealTilBeboelse": 108,
            "enh031AntalVaerelser": 4,
            "adresseIdentificerer": "a-1-th",
            "etage": "f-1",
            "opgang": sw_id,
        },
        {
            "id_lokalId": "u5",
            "enh020EnhedensAnvendelse": "140",
            "enh026EnhedensSamledeAreal": 86,
            "enh027ArealTilBeboelse": 86,
            "enh031AntalVaerelser": 3,
            "adresseIdentificerer": "a-2-tv",
            "etage": "f-2",
            "opgang": sw_id,
        },
        {
            "id_lokalId": "u6",
            "enh020EnhedensAnvendelse": "140",
            "enh026EnhedensSamledeAreal": 108,
            "enh027ArealTilBeboelse": 108,
            "enh031AntalVaerelser": 4,
            "adresseIdentificerer": "a-2-th",
            "etage": "f-2",
            "opgang": sw_id,
        },
        {
            "id_lokalId": "u7",
            "enh020EnhedensAnvendelse": "140",
            "enh026EnhedensSamledeAreal": 134,
            "enh027ArealTilBeboelse": 134,
            "enh031AntalVaerelser": 3,
            "adresseIdentificerer": "a-5",
            "etage": "f-5",
            "opgang": sw_id,
        },
    ]
    entrances = {
        hus_id: {
            "address": "Testgade 23, 2100 København Ø",
            "easting_m": 725009.0,
            "northing_m": 6178001.0,
        }
    }
    return units, floors, stairwells, addresses, entrances


def summary_of(floors, stairs=("s1",), etage=None):
    """A summary from {floor: [(stairwell, door, area[, use])]}; `etage` adds BBR_Etage rows."""
    units, addresses = [], []
    for floor, rows in floors.items():
        for stair, door, area, *use in rows:
            key = f"{floor}-{stair}-{door}"
            addresses.append({"id_lokalId": key, "etagebetegnelse": floor, "doerbetegnelse": door})
            units.append(
                {
                    "id_lokalId": "u" + key,
                    "enh020EnhedensAnvendelse": use[0] if use else "140",
                    "enh026EnhedensSamledeAreal": area,
                    "adresseIdentificerer": key,
                    "opgang": stair,
                }
            )
    return summarize_building_units(
        units,
        [
            {"id_lokalId": f"e{i}", "eta006BygningensEtagebetegnelse": n, "eta025Etagetype": t}
            for i, (n, t) in enumerate(etage or ())
        ],
        [{"id_lokalId": s, "adgangFraHusnummer": "h" + s} for s in stairs],
        addresses,
        {"h" + s: {"address": f"Testgade {s}, 2100 København Ø"} for s in stairs},
    )


BAR = [(0, 0), (20000, 0), (20000, 10000), (0, 10000)]  # 200 m²
PAIR = {"1": [("s1", "tv", 80), ("s1", "th", 120)]}


def test_summary_counts_the_shop_the_attic_and_the_basement():
    summary = summarize_building_units(*_sample_bbr_records())
    assert (summary["total_units"], summary["residential_units"]) == (7, 6)
    assert (summary["commercial_units"], summary["stairwell_count"]) == (1, 1)
    floors = {f["floor"]: f for f in summary["floors"]}
    assert list(floors) == ["kl", "st", "1", "2", "5"]
    assert floors["kl"]["is_basement"] and floors["5"]["is_attic"]
    assert [u["door"] for u in floors["1"]["units"]] == ["tv", "th"]
    assert compact_floor_lines(summary) == [
        "kl (basement, 120 m²)",
        "st: 2 units (tv 172 m² commercial, th 108 m²)",
        "1: 2 units (tv 86 m², th 108 m²)",
        "2: 2 units (tv 86 m², th 108 m²)",
        "5 (attic): 1 unit (134 m²)",
    ]


def test_a_floor_spelt_two_ways_is_one_floor():
    """BBR_Etage writes 02 where DAR writes 2: one storey, not a second one with a lone unit."""
    assert [normal_floor(x) for x in ("02", "2.", "St", "0", "kl.", None)] == [
        "2", "2", "st", "st", "kl", "",
    ]  # fmt: skip
    pair = [("s1", "tv", 80), ("s1", "th", 120)]
    summary = summary_of(
        {"1": pair, "2": pair, "3": pair}, etage=[("01", "0"), ("02", "0"), ("2", "0"), ("03", "1")]
    )
    assert [(f["floor"], f["total_units"]) for f in summary["floors"]] == [
        ("1", 2), ("2", 2), ("3", 2),
    ]  # fmt: skip
    assert summary["floors"][2]["is_attic"]
    assert summary["anomalies"] == []


def test_a_merger_shows_in_its_own_stairwell():
    """Four and five units a floor hide that one stairwell's pair became one flat (seen in a
    real corner block); its stairwell compared floor by floor shows it."""
    pair = [("34", "tv", 74), ("34", "th", 69), ("34A", "tv", 77), ("34A", "th", 66)]
    summary = summary_of(
        {"1": [*pair[:2], ("34A", "", 139)], "2": pair, "3": pair}, stairs=("34", "34A")
    )
    (note,) = summary["anomalies"]
    assert note.startswith(
        "Testgade 34A, floor 1: flats may be merged. BBR has 1 unit (139 m²) there, but 2 each on floors 2, 3."
    )
    assert note.endswith("Check whether floor 1's dividing wall still stands")


def test_floors_in_a_row_are_named_as_a_range():
    assert _floor_names(["2"]) == "floor 2"
    assert _floor_names(["st", "1", "2"]) == "floors st, 1, 2"
    assert _floor_names(["st", "1", "2", "3", "5"]) == "floors st, 1–3, 5"


def test_a_house_is_neither_merged_nor_on_a_guessed_floor():
    summary = summarize_building_units(
        [{"id_lokalId": "u", "enh020EnhedensAnvendelse": "120", "enh026EnhedensSamledeAreal": 170}],
        [], [], [],
    )  # fmt: skip
    assert summary["anomalies"] == []
    assert compact_floor_lines(summary) == ["floor not registered: 1 unit (170 m²)"]


def test_every_unit_is_a_home_premises_or_named_as_other():
    codes = ["140", "322", "433", "590", "510", None]
    units = [
        {"id_lokalId": f"u{n}", "enh020EnhedensAnvendelse": code, "enh026EnhedensSamledeAreal": 50}
        for n, code in enumerate(codes)
    ]
    summary = summarize_building_units(units, [], [], [])
    assert (summary["total_units"], summary["residential_units"]) == (6, 1)
    # A clinic (433) and a club or studio (590) are premises; a summer house (510) is neither.
    assert summary["commercial_units"] == 3
    (line,) = compact_floor_lines(summary)
    assert "1 residential, 3 commercial, 2 other" in line
    uses = {u["use_code"]: u["use"] for u in summary["floors"][0]["units"]}
    assert (uses["322"], uses["590"], uses[None]) == ("Detailhandel", "Andet fritidsformål", None)


def test_a_shortened_floor_list_says_what_is_left_out():
    floor = {
        "total_units": 4,
        "floor_area_m2": 400,
        "basement_m2": None,
        "is_basement": False,
        "is_attic": False,
        "residential_units": 4,
        "commercial_units": 0,
        "units": [{"area_m2": 100}] * 4,
    }
    tower = {"floors": [{**floor, "floor": str(n)} for n in range(1, 21)]}
    assert len(compact_floor_lines(tower, max_lines=20)) == 20
    short = compact_floor_lines(tower, max_lines=12)
    assert len(short) == 12
    assert short[-2].startswith("11:") and short[-1] == "9 more floors"


def test_the_line_gives_each_unit_its_registered_share():
    (line,), skipped = plan_party_lines(BAR, summary_of(PAIR), {"s1": (10000, 1000)})
    assert skipped == []
    assert line["area_fraction"] == 0.4 and line["kind"] == "dwelling"
    assert _area(_left_of(BAR, line["start_mm"][0])) / _area(BAR) == pytest.approx(0.4, abs=1e-4)
    assert sorted(p[1] for p in (line["start_mm"], line["end_mm"])) == [0, 10000]


@pytest.mark.parametrize("quarter", range(4))
@pytest.mark.parametrize("clockwise", (False, True))
def test_tv_is_on_the_left_on_entering_whichever_way_the_facade_faces(quarter, clockwise):
    """The smaller tv flat is on the left of someone walking in, also with the street to the
    north, east or west, on a facade off the grid, and whichever way the outline runs."""
    turn = math.radians(90 * quarter + 7)
    cos, sin = math.cos(turn), math.sin(turn)

    def at(x, y):
        return x * cos - y * sin, x * sin + y * cos

    ring = [at(*p) for p in BAR]
    facades = [True, False, True, False]  # Neighbours at both gables.
    if clockwise:
        ring, facades = ring[::-1], [True, False, True, False]
        facades = [facades[(2 - i) % 4] for i in range(4)]
    (line,), _ = plan_party_lines(ring, summary_of(PAIR), {"s1": at(10000, 1500)}, facades)
    expected = at(8000, 0), at(8000, 10000)
    assert [tuple(line["start_mm"]), tuple(line["end_mm"])] == [
        pytest.approx(p, abs=1) for p in expected
    ]


@pytest.mark.parametrize(
    ("ring", "floors", "entrances", "why"),
    [
        ([(0, 0), (20000, 0), (20000, 20000), (12000, 20000), (12000, 8000), (0, 8000)],
         PAIR, {"s1": (6000, 1000)}, "not one plain wing"),
        (BAR, PAIR, {"s1": (900, 1000)}, "at a corner"),
        (BAR, PAIR, {}, "no entrance"),
        (BAR, {"1": [("s1", "tv", 172), ("s1", "th", 108)]}, {"s1": (10000, 1000)},
         "add up to 280 m² on an outline of 200 m²"),
        (BAR, {"1": [("s1", "tv", 80), ("s1", "th", None)]}, {"s1": (10000, 1000)}, "no area"),
        (BAR, {"1": [("s1", "", 80), ("s1", "th", 120)]}, {"s1": (10000, 1000)}, "no left-to-right"),
        (BAR, {"1": [("s1", str(i), 50) for i in range(1, 5)]}, {"s1": (10000, 1000)},
         "round one landing"),
        (BAR, {"1": [("s1", "", 100), ("s2", "", 100)]},
         {"s1": (6000, 1000), "s2": (18500, 5000)}, "different facades"),
    ],
)  # fmt: skip
def test_no_line_where_the_registers_do_not_settle_it(ring, floors, entrances, why):
    summary = summary_of(floors, stairs=("s1", "s2"))
    lines, (left_out,) = plan_party_lines(ring, summary, entrances)
    assert lines == [] and left_out["floors"] == ["1"]
    assert why in left_out["reason"]


def test_stairwells_stand_in_the_order_of_their_entrances():
    floors = {"1": [("s1", "tv", 40), ("s1", "th", 60), ("s2", "", 100)]}
    lines, _ = plan_party_lines(
        BAR, summary_of(floors, stairs=("s1", "s2")), {"s1": (15000, 1000), "s2": (5000, 1000)}
    )
    assert [(x["kind"], x["start_mm"][0]) for x in lines] == [
        ("stairwell", pytest.approx(10000, abs=1)), ("dwelling", pytest.approx(14000, abs=1)),
    ]  # fmt: skip


def test_no_line_between_stairwells_that_share_an_entrance():
    """A main and a back stair behind one door: nothing says which flats lie to the left."""
    floors = {"1": [("s1", "tv", 40), ("s1", "th", 60), ("s2", "", 100)]}
    lines, (left_out,) = plan_party_lines(
        BAR, summary_of(floors, stairs=("s1", "s2")), {"s1": (9000, 1000), "s2": (9200, 1000)}
    )
    assert lines == [] and "share an entrance" in left_out["reason"]


def test_a_stairwell_without_its_flat_on_a_floor_moves_no_line():
    """Of three equal stairwells the middle one's flat is missing on the second floor: the two
    others would be laid out over the whole building, with a line through that flat."""
    stairs = ("s1", "s2", "s3")
    floors = {
        "1": [(s, "", 66) for s in stairs],
        "2": [("s1", "", 66), ("s3", "", 66)],
        "3": [("s1", "", 100), ("s3", "", 100)],  # Two flats that fill the floor.
    }
    entrances = {"s1": (3300, 1000), "s2": (10000, 1000), "s3": (16700, 1000)}
    lines, (left_out,) = plan_party_lines(BAR, summary_of(floors, stairs=stairs), entrances)
    assert [x["floor"] for x in lines] == ["1", "1", "3"]
    assert left_out["floors"] == ["2"] and "a stairwell has no unit" in left_out["reason"]


def test_reconcile_counts_floors_from_the_ground_past_a_modelled_basement():
    storeys = [
        Storey(id=i, name=i, elevation_mm=z, height_mm=2800)
        for i, z in (("cellar", -2600), ("ground", 200), ("first", 3000), ("second", 5800))
    ]
    wall = {"end": (9000, 10000), "height_mm": 2600, "thickness_mm": 200, "role": "interior",
            "party_wall": True}  # fmt: skip
    project = Project(
        id="reconcile", name="Reconcile", storeys=storeys,
        elements=[Wall(id=f"party_{s}", storey=s, start=(9000, 0), **wall)
                  for s in ("ground", "second")],
    )  # fmt: skip
    pair = [("s1", "tv", 80), ("s1", "th", 120)]
    summary = summary_of({"st": pair, "1": pair, "2": [("s1", "", 200)]})
    assert reconcile_project_units(project, summary) == [
        "BBR has two or more units on floor 1, but the model has no interior party wall there",
        "BBR has one unit on floor 2, but the model has an interior party wall there: check "
        "whether it still stands",
    ]


def register(pages):
    """DanishData against {entity: [page, ...]}, each page a list of records."""

    def answer(request):
        query = json.loads(request.content)["query"]
        entity = re.match(r"{ (\w+)\(", query)[1]
        after = re.search(r'after:"(\d+)"', query)
        i = int(after[1]) if after else 0
        more = i + 1 < len(pages[entity])
        info = {"hasNextPage": more, "endCursor": str(i + 1) if more else None}
        return httpx.Response(
            200, json={"data": {entity: {"nodes": pages[entity][i], "pageInfo": info}}}
        )

    return answer


BUILDING = "33333333-3333-3333-3333-333333333333"


@pytest.fixture
def keyed(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "test-key")
    return Settings(workspace=tmp_path)


def test_units_are_read_to_the_last_page_and_never_cut_short(keyed):
    data = DanishData(keyed, httpx.MockTransport(register({"BBR_Enhed": [[{"a": 1}], [{"a": 2}]]})))
    assert data.building_units(BUILDING)["results"] == [{"a": 1}, {"a": 2}]
    data = DanishData(keyed, httpx.MockTransport(register({"BBR_Enhed": [[{}]] * 6})))
    with pytest.raises(ProviderError, match="over 500 BBR_Enhed records"):
        data.building_units(BUILDING)


def test_outline_project_with_party_lines_and_auto_plan_annotations(tmp_path):
    units, floors, stairwells, addresses, entrances = _sample_bbr_records()
    dar_id = "22222222-2222-2222-2222-222222222222"
    bbr_id = "33333333-3333-3333-3333-333333333333"

    class FakeData:
        def address_detail(self, uid):
            return {
                "address": {"geoDanmarkBygning": "gd-1", "adgangsadressebetegnelse": "Testgade 23"},
                "site": {
                    "address": "Testgade 23, 2100 København Ø",
                    "origin_easting_m": 725009.0,
                    "origin_northing_m": 6178001.0,
                    "dar_id": dar_id,
                    "bbr_id": bbr_id,
                    "parcel_id": None,
                },
            }

        def building_outlines(self, bbox, limit=500):
            return {
                "features": [
                    {
                        "id": "gd-1",
                        "ring": [
                            [725000.0, 6178000.0],
                            [725018.0, 6178000.0],
                            [725018.0, 6178012.0],
                            [725000.0, 6178012.0],
                        ],
                        "roof_z": [16.0, 16.0, 16.0, 16.0],
                    }
                ],
                "provenance": {"provider": "Datafordeler"},
            }

        def building(self, uid):
            return {
                "results": [
                    {"id_lokalId": uid, "byg054AntalEtager": 3, "byg041BebyggetAreal": 216}
                ],
                "provenance": {"provider": "Datafordeler"},
            }

        def building_units(self, uid):
            return {"results": units, "provenance": {"provider": "Datafordeler"}}

        def building_floors(self, uid):
            return {"results": floors}

        def building_stairwells(self, uid):
            return {"results": stairwells}

        def unit_addresses(self, ids):
            return {"results": addresses}

        def access_points(self, ids):
            return entrances

        def map_image(self, bbox, layer="basis"):
            return b"\x89PNG\r\n\x1a\nfake"

        def planning(self, e, n):
            return {"local_plans": [], "municipal_frameworks": [], "provenance": {}}

        def skraafoto_collections(self):
            return []

    svc = Tetragon(Settings(workspace=tmp_path))
    svc.data = FakeData()

    site_res = svc.site(dar_id)
    assert site_res["units"]["total_units"] == 7
    assert site_res["units"]["commercial_units"] == 1

    created = svc.outline_project(dar_id, "bbr-party-demo", "BBR Party Demo", party_lines=True)
    units_result = created["bbr_units"]
    assert units_result["total_units"] == 7
    # Not the ground floor: 172 + 108 m² is more than the outline holds.
    assert units_result["party_walls_placed"] == 2
    assert [x["floors"] for x in units_result["party_lines_left_out"]] == [["st"]]

    proj = svc.workspace.load("bbr-party-demo")
    assert check_layout(proj)["valid"] is True
    party = [e for e in proj.elements if isinstance(e, Wall) and e.role == "interior"]
    assert len({w.storey for w in party}) == 2 and all(w.party_wall for w in party)
    assert {w.evidence.status for w in party} == {"estimated"}

    plans = [v for v in standard_views(proj) if v["kind"] == "plan"]
    lines = [v.get("annotations", []) for v in plans]
    assert [len(x) for x in lines] == [0, 1, 1]
    assert lines[1][0]["text"] == "BBR: tv 86 m² | th 108 m²"
    assert lines[1][0]["evidence"]["status"] == "estimated"

    warnings = svc.inspect("bbr-party-demo")["warnings"]
    assert any("two or more units on floor st," in w for w in warnings)
    (reference,) = [r for r in proj.references if r.name == "bbr-units.json"]
    path = tmp_path / "bbr-party-demo" / reference.relative_path
    assert json.loads(path.read_text())["summary"]["total_units"] == 7
    path.write_text("{")
    assert any("can't be read" in w for w in svc.inspect("bbr-party-demo")["warnings"])

    # Without party_lines the same facts are attached and no wall is made up.
    plain = svc.outline_project(dar_id, "bbr-plain", "BBR plain")
    assert plain["bbr_units"]["party_walls_placed"] == 0
    assert not any(e.role == "interior" for e in svc.workspace.load("bbr-plain").elements
                   if isinstance(e, Wall))  # fmt: skip

    def down(*_):
        raise ProviderError("Datafordeler: HTTP 503")

    svc.data.building_units = down
    failed = svc.outline_project(dar_id, "bbr-down", "BBR down", party_lines=True)
    assert "bbr_units" not in failed
    assert any("BBR's units could not be read" in w for w in failed["warnings"])


def test_plans_draw_party_lines_only_where_the_wall_stands_then():
    def wall(id, **more):
        x = {"new": 4000, "old": 6000, "gone": 8000}[id]
        return Wall(id=id, storey="s", start=(x, 0), end=(x, 5000), height_mm=2600,
                    thickness_mm=200, role="interior", party_wall=True, **more)  # fmt: skip

    project = Project(
        id="phases", name="Phases",
        storeys=[Storey(id="s", name="S", elevation_mm=0, height_mm=2800)],
        elements=[wall("new", phase_created="new"), wall("old"),
                  wall("gone", phase_demolished="new")],
    )  # fmt: skip
    hosts = {
        v["id"]: [a["host_wall_id"] for a in v["annotations"]]
        for v in standard_views(project)
        if v["kind"] == "plan"
    }
    assert hosts["plan_s"] == ["new", "old"] and hosts["existing_plan_s"] == ["old"]
