"""The regional inventory when a source has gaps, a cursor runs out, a run is repeated or a newer
run failed: a count is only called complete when it is."""

import json
import multiprocessing
import re
import xml.etree.ElementTree as ET
import zipfile

import httpx
import pytest
from test_inventory import (
    BLDG_A,
    BLDG_B,
    HN_A1,
    HN_A2,
    SNAP,
    FakeRegistry,
    _building,
    _deterministic_fixture,
)

from tetragon.config import Settings
from tetragon.inventory import (
    BBR_STATUS_CODES,
    GREATER_COPENHAGEN_1850_1970,
    InventoryStore,
    export_inventory_xlsx,
    smoke_query_schema,
    sync_from_extracts,
    sync_inventory,
)
from tetragon.providers import DanishData, ProviderError, QueryRejected
from tetragon.service import Tetragon

COPENHAGEN = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101"])


def husnummer(hid, number, building, status="3", street="Østerbrogade"):
    return {
        "id_lokalId": hid,
        "kommunekode": "0101",
        "adgangsadressebetegnelse": f"{street} {number}, 2100 København Ø",
        "husnummertekst": number,
        "adgangTilBygning": building,
        "status": status,
    }


def opgang(oid, building, hid, status="6"):
    return {"id_lokalId": oid, "bygning": building, "adgangFraHusnummer": hid, "status": status}


def sync(store, registry, run_id="r", preset=COPENHAGEN, **kwargs):
    return sync_inventory(store=store, data=registry, preset=preset, run_id=run_id, **kwargs)


def extract(folder, preset=COPENHAGEN, run_id="r", store=None, **rows):
    """An import of {bygning: [...], opgang: [...], husnummer: [...]}, each file made from it."""
    files = {}
    for name, records in rows.items():
        files[name] = folder / f"{name}.json"
        files[name].write_text(json.dumps({"effective_utc": SNAP, "records": records}))
    return sync_from_extracts(
        store=store or InventoryStore(folder / "ws"),
        preset=preset,
        run_id=run_id,
        buildings_path=files["bygning"],
        opgang_path=files.get("opgang"),
        husnummer_path=files.get("husnummer"),
    )


# ------------------------------------------------------------------ the real registers' rules


@pytest.fixture
def datafordeler(tmp_path, monkeypatch):
    """The register client against a service that refuses what Datafordeler's v3 refuses, as seen
    on 2026-12-28: a point without its subfields, and a house number's kommunekode."""
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "fixture-key-not-real")
    rows = {
        "BBR_Bygning": [_building(BLDG_A, husnummer=HN_A1), _building(BLDG_B, status="11")],
        "BBR_Opgang": [opgang("o", BLDG_A, HN_A1)],
        "DAR_Husnummer": [husnummer(HN_A1, "10", BLDG_A)],
    }

    def answer(request):
        query = json.loads(request.content)["query"]
        entity = re.match(r"{ (\w+)\(", query)[1]
        wrong = {
            "BBR_Bygning": "{ wkt crs }" not in query,
            "BBR_Opgang": False,
            "DAR_Husnummer": "kommunekode" in query,
        }
        if wrong[entity]:
            return httpx.Response(200, json={"errors": [{"message": "no such field"}]})
        page = {"nodes": rows[entity], "pageInfo": {"hasNextPage": False, "endCursor": None}}
        return httpx.Response(200, json={"data": {entity: page}})

    return DanishData(Settings(workspace=tmp_path), transport=httpx.MockTransport(answer))


def test_the_registers_accept_what_the_inventory_asks_for(tmp_path, datafordeler):
    assert smoke_query_schema(datafordeler, SNAP)["ok"]
    status = sync(InventoryStore(tmp_path), datafordeler)
    assert status["complete"] and status["address_complete_buildings"] == 1
    assert status["municipalities"][0]["excluded_status"] == 1  # 11, registered in error.


def test_every_code_on_bbrs_status_list_is_known():
    assert list(BBR_STATUS_CODES) == [str(n) for n in range(1, 24)]
    assert BBR_STATUS_CODES["6"].startswith("Opført")


# ------------------------------------------------------------------ gaps in the source


def test_a_municipality_without_a_single_building_is_a_gap_not_a_count(tmp_path):
    two = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101", "0147"])
    imported = extract(tmp_path, two, bygning=[_building(BLDG_A)])
    asked = sync(
        InventoryStore(tmp_path / "online"),
        FakeRegistry(buildings_by_muni={"0101": [[_building(BLDG_A)]]}),
        preset=two,
    )
    for status in (imported, asked):
        assert not status["complete"]
        assert "0147" in status["partial_reason"] and "0101" not in status["partial_reason"]
        assert status["total_unique_buildings"] == 1


def test_addresses_are_not_complete_without_the_address_files(tmp_path):
    buildings = [_building(BLDG_A, husnummer=HN_A1)]
    numbers = [husnummer(HN_A1, "10", BLDG_A)]
    stairs = [opgang("o", BLDG_A, HN_A1)]
    for i, (rows, joined) in enumerate(
        [
            ({}, "partial"),
            ({"opgang": stairs}, "partial"),
            ({"husnummer": numbers}, "partial"),
            ({"opgang": stairs, "husnummer": []}, "partial"),
            ({"opgang": stairs, "husnummer": numbers}, "complete"),
        ]
    ):
        folder = tmp_path / str(i)
        folder.mkdir()
        status = extract(folder, bygning=buildings, **rows)
        assert status["address_join_status"] == joined, rows
        assert status["complete"]  # The building count does not need the addresses.


def test_closed_stairwells_and_retired_house_numbers_are_no_entrances(tmp_path):
    registry = FakeRegistry(
        buildings_by_muni={"0101": [[_building(BLDG_A), _building(BLDG_B)]]},
        opgange=[
            opgang("o1", BLDG_A, HN_A1),
            opgang("o2", BLDG_A, HN_A2, status="8"),
            opgang("o3", BLDG_B, "retired"),
        ],
        husnumre=[
            husnummer(HN_A1, "10", BLDG_A),
            husnummer(HN_A2, "8", None),
            husnummer("retired", "20", BLDG_B, status="5"),
        ],
    )
    store = InventoryStore(tmp_path)
    status = sync(store, registry)
    a, b = store.get_building(BLDG_A), store.get_building(BLDG_B)
    assert [e["house_number"] for e in a["entrances"]] == ["10"]
    assert a["primary_address"].startswith("Østerbrogade 10,")
    assert b["entrances"] == [] and b["address_resolution_state"] == "unresolved"
    assert status["unresolved_buildings"] == 1


# ------------------------------------------------------------------ resuming


def interrupted(tmp_path, error, **kwargs):
    """A run that failed on its second page, and the registry that now answers."""
    buildings, stairs, numbers = _deterministic_fixture()
    registry = FakeRegistry(
        buildings_by_muni=buildings,
        opgange=stairs,
        husnumre=numbers,
        fail_on={("0101", "0101:1"): error},
    )
    store = InventoryStore(tmp_path)
    return store, registry, sync(store, registry, **kwargs)


def test_a_run_is_resumed_by_its_name_alone(tmp_path):
    store, registry, partial = interrupted(tmp_path, ProviderError("connection lost"))
    assert not partial["complete"]
    resumed = sync(store, registry)
    assert resumed["complete"] and resumed["effective_utc"] == partial["effective_utc"]


def test_a_refused_cursor_starts_the_municipality_over_with_the_same_counts(tmp_path):
    store, registry, partial = interrupted(tmp_path / "a", ProviderError("connection lost"))
    registry.fail_on[("0101", "0101:1")] = QueryRejected("GraphQL query rejected")
    resumed = sync(store, registry)
    clean_registry = FakeRegistry(buildings_by_muni=_deterministic_fixture()[0])
    clean = sync(InventoryStore(tmp_path / "b"), clean_registry)
    assert resumed["complete"]
    assert resumed["exception_counts"].pop("cursor_restarted") == 1
    counted = ("total_scanned", "active_scanned", "unknown_year", "duplicate_rows_skipped")
    for name in counted:
        assert resumed["municipalities"][0][name] == clean["municipalities"][0][name], name
    assert resumed["exception_counts"]["unknown_year"] == clean["exception_counts"]["unknown_year"]


def test_what_was_fetched_stays_when_starting_over_fails_too(tmp_path):
    store, registry, _ = interrupted(tmp_path, ProviderError("connection lost"))
    registry.fail_on[("0101", "0101:1")] = QueryRejected("GraphQL query rejected")
    registry.fail_on[("0101", None)] = QueryRejected("GraphQL query rejected")
    assert sync(store, registry)["total_unique_buildings"] == 1
    assert store.get_partition("r", "0101", "BBR_Bygning")["last_cursor"] == "0101:1"


def test_the_register_client_says_when_a_query_was_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "fixture-key-not-real")
    refused = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"errors": [{"message": "cursor has expired"}]})
    )
    client = DanishData(Settings(workspace=tmp_path), transport=refused)
    with pytest.raises(QueryRejected, match="query rejected"):
        client._graphql("BBR", "BBR_Bygning", "id_lokalId", "", after="100")


def _hold(root, held, release):
    with InventoryStore(root).syncing("r"):
        held.set()
        release.wait(30)


def test_one_run_is_synced_by_one_process_at_a_time(tmp_path):
    context = multiprocessing.get_context("spawn")
    held, release = context.Event(), context.Event()
    other = context.Process(target=_hold, args=(tmp_path, held, release))
    other.start()
    try:
        assert held.wait(30)
        registry = FakeRegistry(buildings_by_muni=_deterministic_fixture()[0])
        with pytest.raises(ValueError, match="already being synced"):
            sync(InventoryStore(tmp_path), registry)
        assert sync(InventoryStore(tmp_path), registry, run_id="other")["complete"]
    finally:
        release.set()
        other.join(30)
    assert sync(InventoryStore(tmp_path), registry)["complete"]


def test_importing_an_extract_again_counts_it_once(tmp_path):
    store = InventoryStore(tmp_path / "ws")
    rows = [_building(BLDG_A), _building(BLDG_B, storeys=None)]
    first = extract(tmp_path, store=store, bygning=rows)
    again = extract(tmp_path, store=store, bygning=rows)
    assert again["municipalities"] == first["municipalities"]
    assert again["exception_counts"] == first["exception_counts"]
    with pytest.raises(ValueError, match="other source files"):
        extract(tmp_path, store=store, bygning=rows[:1])


# ------------------------------------------------------------------ reading what is stored


def test_a_failed_or_smaller_run_does_not_hide_the_whole_one(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path))
    store = InventoryStore(tmp_path)
    two = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101", "0147"])
    pages = {"0101": [[_building(BLDG_A)]], "0147": [[_building(BLDG_B, muni="0147")]]}
    sync(store, FakeRegistry(buildings_by_muni=pages), "whole", two)
    sync(store, FakeRegistry(buildings_by_muni=pages), "pilot")
    down = {("0101", None): ProviderError("down"), ("0147", None): ProviderError("down")}
    sync(store, FakeRegistry(buildings_by_muni=pages, fail_on=down), "outage", two)
    assert store.search_buildings()["run_id"] == "whole"
    status = service.inventory_status()
    assert status["run_id"] == "whole" and status["runs"][0]["run_id"] == "outage"
    sync(store, FakeRegistry(buildings_by_muni=pages), "next", two)
    assert store.search_buildings()["run_id"] == "next"


def test_no_run_is_started_without_the_key(tmp_path, monkeypatch):
    monkeypatch.delenv("TETRAGON_DATAFORDELER_API_KEY", raising=False)
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "keys"))
    with pytest.raises(ValueError, match="configure-key datafordeler"):
        service.inventory_sync(municipalities=["0101"])
    assert service.inventory_status()["state"] == "empty"


@pytest.fixture
def searched(tmp_path):
    store = InventoryStore(tmp_path)
    registry = FakeRegistry(
        buildings_by_muni={"0101": [[_building(BLDG_A), _building(BLDG_B)]]},
        opgange=[opgang("o1", BLDG_A, HN_A1), opgang("o2", BLDG_B, HN_A2)],
        husnumre=[
            husnummer(HN_A1, "10", BLDG_A),
            husnummer(HN_A2, "2", BLDG_B, street="Åboulevard"),
        ],
    )
    sync(store, registry)
    return store


@pytest.mark.parametrize(
    ("asked", "total"),
    [
        ({"query": "østerbrogade"}, 1),
        ({"query": "ÅBOULEVARD 2"}, 1),
        ({"query": BLDG_A.upper()}, 1),
        ({"query": "%"}, 0),
        ({"municipality": "101"}, 2),
        ({"municipality": "0147"}, 0),
    ],
)
def test_search_reads_danish_letters_and_short_codes(searched, asked, total):
    assert searched.search_buildings(**asked)["total"] == total


def test_a_control_character_does_not_break_the_workbook(tmp_path):
    store = InventoryStore(tmp_path)
    registry = FakeRegistry(
        buildings_by_muni={"0101": [[_building(BLDG_A, husnummer=HN_A1)]]},
        husnumre=[husnummer(HN_A1, "10\x0b", BLDG_A)],
    )
    sync(store, registry)
    with zipfile.ZipFile(export_inventory_xlsx(store, "r")["path"]) as book:
        for name in book.namelist():
            if name.endswith(".xml"):
                ET.fromstring(book.read(name))


def test_only_an_inventory_is_restored_over_an_inventory(searched, tmp_path):
    import sqlite3

    empty = tmp_path / "empty.sqlite3"
    empty.touch()
    other = tmp_path / "other.sqlite3"
    with sqlite3.connect(other) as conn:
        conn.execute("CREATE TABLE notes (text TEXT)")
    for wrong in (empty, other):
        with pytest.raises(ValueError, match="not an inventory"):
            searched.restore(wrong)
    assert searched.search_buildings()["total"] == 2
