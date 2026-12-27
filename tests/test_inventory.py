"""Tests for TG-01 and TG-02: BBR/DAR regional inventory contracts, resumable sync and exports."""

from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import httpx
import pytest

from tetragon.config import Settings
from tetragon.inventory import (
    CODE_140_DEFINITION,
    GREATER_COPENHAGEN_1850_1970,
    GREATER_COPENHAGEN_MUNICIPALITIES,
    ConflictingVersionError,
    CursorExpiredError,
    InventoryError,
    InventoryStore,
    PaginationIntegrityError,
    SnapshotDriftError,
    UnrecognisedStatusCodeError,
    export_inventory_csv,
    export_inventory_xlsx,
    get_preset,
    normalize_building_row,
    recount_partition,
    smoke_query_schema,
    sync_from_extracts,
    sync_inventory,
)
from tetragon.providers import DanishData, ProviderError

SNAP = "2026-12-27T12:00:00+00:00"
KEY = "fixture-key-not-real"

BLDG_A = "11111111-1111-4111-8111-111111111111"
BLDG_B = "22222222-2222-4222-8222-222222222222"
HN_A1 = "aaaa1111-1111-4111-8111-111111111111"
HN_A2 = "aaaa2222-2222-4222-8222-222222222222"


def _building(
    bid: str,
    *,
    muni: str = "0101",
    status: str = "6",
    use: str | None = "140",
    year: int | None = 1850,
    renovation: int | None = None,
    storeys: int | None = 3,
    husnummer: str | None = None,
    wkt: str | None = "POINT(725000 6175000)",
) -> dict:
    row = {
        "id_lokalId": bid,
        "kommunekode": muni,
        "status": status,
        "byg021BygningensAnvendelse": use,
        "byg026Opfoerelsesaar": year,
        "byg054AntalEtager": storeys,
    }
    if renovation is not None:
        row["byg027OmTilbygningsaar"] = renovation
    if husnummer is not None:
        row["husnummer"] = husnummer
    if wkt is not None:
        row["byg404Koordinat"] = {"crs": 25832, "wkt": wkt}
    return row


class FakeRegistry:
    """In-memory deterministic GraphQL v3 fixture supporting pagination, faults and expiry."""

    def __init__(
        self,
        *,
        buildings_by_muni: dict[str, list[list[dict]]],
        opgange: list[dict] | None = None,
        husnumre: list[dict] | None = None,
        fail_on: dict[tuple[str, str | None], Exception] | None = None,
        fail_dar_munis: set[str] | None = None,
        drift_valid_at: str | None = None,
        repeat_cursor: bool = False,
        missing_cursor: bool = False,
        partial_error: bool = False,
    ):
        self.buildings_by_muni = buildings_by_muni
        self.opgange = list(opgange or [])
        self.husnumre = list(husnumre or [])
        self.fail_on = dict(fail_on or {})
        self.fail_dar_munis = set(fail_dar_munis or set())
        self.drift_valid_at = drift_valid_at
        self.repeat_cursor = repeat_cursor
        self.missing_cursor = missing_cursor
        self.partial_error = partial_error
        self.calls: list[dict] = []

    def _graphql(
        self,
        registry,
        entity,
        fields,
        where,
        first=20,
        after=None,
        *,
        virkningstid=None,
        registreringstid=None,
    ):
        self.calls.append(
            {
                "registry": registry,
                "entity": entity,
                "where": where,
                "after": after,
                "virkningstid": virkningstid,
                "registreringstid": registreringstid,
            }
        )
        valid_at = self.drift_valid_at or virkningstid
        prov = {
            "provider": "Datafordeler",
            "registry": registry,
            "endpoint": f"https://graphql.datafordeler.dk/{registry}/v3",
            "retrieved_at": SNAP,
            "valid_at": valid_at,
            "registered_at": registreringstid,
        }
        if entity == "BBR_Bygning":
            muni = where.split('"')[1]
            key = (muni, after)
            if key in self.fail_on:
                exc = self.fail_on.pop(key)
                raise exc
            pages = self.buildings_by_muni.get(muni, [[]])
            idx = 0 if after is None else int(after.split(":")[1])
            nodes = pages[idx] if idx < len(pages) else []
            has_more = idx + 1 < len(pages)
            if self.partial_error:
                return {
                    "results": nodes,
                    "has_more": False,
                    "next_cursor": None,
                    "errors": [{"message": "partial timeout"}],
                    "provenance": prov,
                }
            if has_more and self.missing_cursor:
                next_cursor = None
            elif has_more and self.repeat_cursor:
                next_cursor = after or f"{muni}:0"
            elif has_more:
                next_cursor = f"{muni}:{idx + 1}"
            else:
                next_cursor = None
            return {
                "results": nodes,
                "has_more": has_more,
                "next_cursor": next_cursor,
                "provenance": prov,
            }

        if entity == "BBR_Opgang":
            # Parse bygning:{in:[...]}
            ids = set(json.loads(where.split("in:")[1].rstrip("}")))
            nodes = [o for o in self.opgange if o.get("bygning") in ids]
            return {"results": nodes, "has_more": False, "next_cursor": None, "provenance": prov}

        if entity == "DAR_Husnummer":
            ids = set(json.loads(where.split("in:")[1].rstrip("}")))
            if "id_lokalId:" in where:
                nodes = [h for h in self.husnumre if h.get("id_lokalId") in ids]
            else:
                nodes = [h for h in self.husnumre if h.get("adgangTilBygning") in ids]
            for h in nodes:
                if h.get("kommunekode") in self.fail_dar_munis:
                    raise ProviderError("Datafordeler DAR: HTTP 503 (simulated DAR outage)")
            if self.fail_dar_munis and not nodes:
                # Fail DAR for targeted municipalities even when building has no matching DAR rows
                for bid in ids:
                    for muni_pages in self.buildings_by_muni.items():
                        muni_code, pages = muni_pages
                        if muni_code in self.fail_dar_munis and any(
                            b["id_lokalId"] == bid for p in pages for b in p
                        ):
                            raise ProviderError("Datafordeler DAR: HTTP 503 (simulated DAR outage)")
            return {"results": nodes, "has_more": False, "next_cursor": None, "provenance": prov}

        raise AssertionError(f"Unexpected entity {entity}")


def _deterministic_fixture():
    """The exact TG-10 deterministic fixture: A (2 entrances, dup on page 2), B (no DAR),
    all boundary disqualifiers, and a missing-year building."""
    a = _building(BLDG_A, muni="0101", status="6", use="140", year=1850, storeys=3)
    b = _building(BLDG_B, muni="0101", status="6", use="140", year=1970, storeys=4)
    page1 = [
        a,
        _building("disq-1849", year=1849, storeys=4),
        _building("disq-1971", year=1971, storeys=4),
        _building("disq-renov", year=1840, renovation=1920, storeys=4),
        _building("disq-2storeys", year=1900, storeys=2),
        _building("disq-null-storeys", year=1900, storeys=None),
    ]
    page2 = [
        dict(a),  # Exact duplicate of A on next page -> must deduplicate cleanly
        b,
        _building("disq-code150", year=1900, storeys=3, use="150"),
        _building("disq-wrong-muni", muni="0147", year=1900, storeys=3),
        _building("disq-inactive", status="5", year=1900, storeys=3),
        _building("disq-temporary", status="7", year=1900, storeys=3),
        _building("disq-missing-year", year=None, storeys=4),
    ]
    opgange = [
        {"id_lokalId": "op-1", "bygning": BLDG_A, "adgangFraHusnummer": HN_A1, "status": "6"},
        {"id_lokalId": "op-2", "bygning": BLDG_A, "adgangFraHusnummer": HN_A2, "status": "6"},
        # Apartment unit record must be ignored (never explode units)
        {
            "id_lokalId": "enh-1",
            "entity": "BBR_Enhed",
            "bygning": BLDG_A,
            "adgangFraHusnummer": HN_A1,
            "enh020EnhedensAnvendelse": "140",
        },
    ]
    husnumre = [
        {
            "id_lokalId": HN_A1,
            "kommunekode": "0101",
            "adgangsadressebetegnelse": "Testgade 10, 2200 København N",
            "husnummertekst": "10",
            "adgangTilBygning": BLDG_A,
            "jordstykke": "1001",
            "geoDanmarkBygning": "gd-1",
            "status": "3",
        },
        {
            "id_lokalId": HN_A2,
            "kommunekode": "0101",
            "adgangsadressebetegnelse": "Testgade 2A, 2200 København N",
            "husnummertekst": "2A",
            "adgangTilBygning": BLDG_A,
            "jordstykke": "1001",
            "geoDanmarkBygning": "gd-1",
            "status": "3",
        },
    ]
    return {"0101": [page1, page2]}, opgange, husnumre


def test_preset_defines_exact_17_greater_copenhagen_municipalities():
    preset = get_preset("greater-copenhagen-1850-1970")
    assert preset == GREATER_COPENHAGEN_1850_1970
    assert len(preset.municipalities) == 17
    assert set(preset.municipalities) == set(GREATER_COPENHAGEN_MUNICIPALITIES)
    assert all(len(c) == 4 and c.isdigit() for c in preset.municipalities)
    assert "0101" in preset.municipalities and "0185" in preset.municipalities
    assert preset.use_codes == ("140",)
    assert preset.year_min == 1850 and preset.year_max == 1970 and preset.min_storeys == 3
    assert preset.status_allowlist == ("6",)
    assert "two-family" in preset.use_code_note


def test_deterministic_fixture_counts_and_audit(tmp_path):
    store = InventoryStore(tmp_path)
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101"])
    b_map, opgange, husnumre = _deterministic_fixture()
    reg = FakeRegistry(buildings_by_muni=b_map, opgange=opgange, husnumre=husnumre)

    status = sync_inventory(
        store=store, data=reg, preset=preset, run_id="run-det", snapshot_utc=SNAP
    )
    assert status["complete"] is True
    assert status["total_unique_buildings"] == 2
    assert status["municipal_sum_buildings"] == 2
    assert status["address_complete_buildings"] == 1
    assert status["unresolved_buildings"] == 1
    assert status["address_join_status"] == "complete"
    assert status["exception_counts"]["unknown_year"] == 1
    assert status["exception_counts"]["unknown_storeys"] == 1
    assert status["exception_counts"]["wrong_municipality"] == 1
    assert status["exception_counts"]["unresolved_entrance"] == 1

    tables = store.fetch_export_tables("run-det")
    assert len(tables["buildings"]) == 2
    assert len(tables["entrances"]) == 2
    b_by_id = {b["building_id"]: b for b in tables["buildings"]}
    # Building A has two entrances without a single building.husnummer primary -> primary left blank
    assert b_by_id[BLDG_A]["entrance_count"] == 2
    assert b_by_id[BLDG_A]["primary_address"] == ""
    assert b_by_id[BLDG_A]["address_resolution_state"] == "multi_entrance_no_primary"
    # Building B preserved with 0 entrances
    assert b_by_id[BLDG_B]["entrance_count"] == 0
    assert b_by_id[BLDG_B]["primary_address"] == ""
    assert b_by_id[BLDG_B]["address_resolution_state"] == "unresolved"
    # Natural house number ordering: 2A sorts before 10
    assert [e["house_number"] for e in tables["entrances"]] == ["2A", "10"]

    muni_audit = status["municipalities"][0]
    assert muni_audit["unknown_year"] == 1
    assert muni_audit["unknown_storeys"] == 1
    assert muni_audit["excluded_status"] == 2  # demolished + temporary
    assert muni_audit["excluded_use"] == 1  # code 150
    assert muni_audit["excluded_year"] == 3  # 1849, 1971, 1840 (renovation 1920 ignored)
    assert muni_audit["excluded_storeys"] == 1  # 2 storeys
    assert muni_audit["duplicate_rows_skipped"] == 1

    # Every GraphQL call pinned both virkningstid and registreringstid to SNAP
    assert all(c["virkningstid"] == SNAP and c["registreringstid"] == SNAP for c in reg.calls)


def test_interrupted_and_resumed_run_agrees_with_clean_run(tmp_path):
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101"])
    b_map, opgange, husnumre = _deterministic_fixture()

    clean_store = InventoryStore(tmp_path / "clean")
    clean_reg = FakeRegistry(buildings_by_muni=b_map, opgange=opgange, husnumre=husnumre)
    clean = sync_inventory(
        store=clean_store, data=clean_reg, preset=preset, run_id="run-1", snapshot_utc=SNAP
    )

    resume_store = InventoryStore(tmp_path / "resume")
    interrupted_reg = FakeRegistry(
        buildings_by_muni=b_map,
        opgange=opgange,
        husnumre=husnumre,
        fail_on={("0101", "0101:1"): ProviderError("simulated network drop on page 2")},
    )
    partial = sync_inventory(
        store=resume_store,
        data=interrupted_reg,
        preset=preset,
        run_id="run-1",
        snapshot_utc=SNAP,
        continue_on_municipality_error=True,
    )
    assert partial["complete"] is False
    assert "PARTIAL RUN" in partial["status_banner"]
    # Page 1 already persisted building A atomically with cursor 0101:1
    part = resume_store.get_partition("run-1", "0101", "BBR_Bygning")
    assert part["last_cursor"] == "0101:1"

    resumed = sync_inventory(
        store=resume_store,
        data=interrupted_reg,
        preset=preset,
        run_id="run-1",
        snapshot_utc=SNAP,
    )
    assert resumed["complete"] is True
    assert resumed["total_unique_buildings"] == clean["total_unique_buildings"] == 2
    assert resumed["address_complete_buildings"] == clean["address_complete_buildings"] == 1
    assert [b["building_id"] for b in resume_store.fetch_export_tables("run-1")["buildings"]] == [
        b["building_id"] for b in clean_store.fetch_export_tables("run-1")["buildings"]
    ]
    assert [e["husnummer_id"] for e in resume_store.fetch_export_tables("run-1")["entrances"]] == [
        e["husnummer_id"] for e in clean_store.fetch_export_tables("run-1")["entrances"]
    ]


def test_expired_cursor_restarts_at_same_instant_and_deduplicates(tmp_path):
    store = InventoryStore(tmp_path)
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101"])
    b_map, opgange, husnumre = _deterministic_fixture()
    reg = FakeRegistry(
        buildings_by_muni=b_map,
        opgange=opgange,
        husnumre=husnumre,
        fail_on={("0101", "0101:1"): CursorExpiredError("Cursor expired")},
    )
    status = sync_inventory(
        store=store, data=reg, preset=preset, run_id="run-exp", snapshot_utc=SNAP
    )
    assert status["complete"] is True
    assert status["total_unique_buildings"] == 2
    part = store.get_partition("run-exp", "0101", "BBR_Bygning")
    assert part["restarts"] == 1
    assert status["exception_counts"]["cursor_restarted"] == 1


def test_integrity_failures_rejected(tmp_path):
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101"])

    # Unrecognised status code fails closed
    s1 = InventoryStore(tmp_path / "u")
    r1 = FakeRegistry(buildings_by_muni={"0101": [[_building("u1", status="99")]]})
    with pytest.raises(UnrecognisedStatusCodeError):
        sync_inventory(store=s1, data=r1, preset=preset, run_id="r1", snapshot_utc=SNAP)

    # Conflicting current versions for same ID rejected
    s2 = InventoryStore(tmp_path / "c")
    r2 = FakeRegistry(
        buildings_by_muni={
            "0101": [
                [_building(BLDG_A, storeys=3)],
                [_building(BLDG_A, storeys=5)],
            ]
        }
    )
    with pytest.raises(ConflictingVersionError):
        sync_inventory(store=s2, data=r2, preset=preset, run_id="r2", snapshot_utc=SNAP)

    # Repeated cursor rejected
    s3 = InventoryStore(tmp_path / "rep")
    r3 = FakeRegistry(
        buildings_by_muni={"0101": [[_building(BLDG_A)], [_building(BLDG_B)]]},
        repeat_cursor=True,
    )
    with pytest.raises(PaginationIntegrityError, match="Repeated"):
        sync_inventory(store=s3, data=r3, preset=preset, run_id="r3", snapshot_utc=SNAP)

    # Missing cursor with has_more=True rejected
    s4 = InventoryStore(tmp_path / "miss")
    r4 = FakeRegistry(
        buildings_by_muni={"0101": [[_building(BLDG_A)], [_building(BLDG_B)]]},
        missing_cursor=True,
    )
    with pytest.raises(PaginationIntegrityError, match="next_cursor"):
        sync_inventory(store=s4, data=r4, preset=preset, run_id="r4", snapshot_utc=SNAP)

    # GraphQL partial errors rejected
    s5 = InventoryStore(tmp_path / "err")
    r5 = FakeRegistry(buildings_by_muni={"0101": [[_building(BLDG_A)]]}, partial_error=True)
    with pytest.raises(PaginationIntegrityError, match="partial errors"):
        sync_inventory(store=s5, data=r5, preset=preset, run_id="r5", snapshot_utc=SNAP)

    # Snapshot time drift rejected
    s6 = InventoryStore(tmp_path / "drift")
    r6 = FakeRegistry(
        buildings_by_muni={"0101": [[_building(BLDG_A)]]},
        drift_valid_at="2026-12-27T13:00:00+00:00",
    )
    with pytest.raises(SnapshotDriftError):
        sync_inventory(store=s6, data=r6, preset=preset, run_id="r6", snapshot_utc=SNAP)


def test_relationship_disagreement_and_failed_dar_preserve_buildings(tmp_path):
    store = InventoryStore(tmp_path)
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101", "0147"])
    b_map = {
        "0101": [[_building(BLDG_A, muni="0101", husnummer="hn-other")]],
        "0147": [[_building(BLDG_B, muni="0147")]],
    }
    opgange = [
        {"id_lokalId": "op-1", "bygning": BLDG_A, "adgangFraHusnummer": HN_A1, "status": "6"}
    ]
    husnumre = [
        {
            "id_lokalId": HN_A1,
            "kommunekode": "0101",
            "adgangsadressebetegnelse": "Testgade 4, 2200 København N",
            "husnummertekst": "4",
            # Disagrees with Opgang!
            "adgangTilBygning": "99999999-9999-4999-8999-999999999999",
            "status": "3",
        },
        {
            "id_lokalId": "hn-other",
            "kommunekode": "0101",
            "adgangsadressebetegnelse": "Testgade 6, 2200 København N",
            "husnummertekst": "6",
            "adgangTilBygning": BLDG_A,
            "status": "3",
        },
    ]
    reg = FakeRegistry(
        buildings_by_muni=b_map,
        opgange=opgange,
        husnumre=husnumre,
        fail_dar_munis={"0147"},
    )
    status = sync_inventory(
        store=store, data=reg, preset=preset, run_id="run-rel", snapshot_utc=SNAP
    )
    # Building count stays complete even though DAR failed in 0147; address status reported separately
    assert status["complete"] is True
    assert status["total_unique_buildings"] == 2
    assert status["address_join_status"] == "failed"
    assert status["exception_counts"]["relationship_disagreement"] >= 1

    b_a = store.get_building(BLDG_A, "run-rel")
    assert b_a["address_resolution_state"] == "conflict"
    assert any(e["relationship_conflict"] for e in b_a["entrances"])
    assert any("opgang" in e["relationship_source"] for e in b_a["entrances"])


def test_partial_failure_in_one_municipality_suppresses_complete_indicator_in_all_exports(tmp_path):
    store = InventoryStore(tmp_path)
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101", "0185"])
    b_map = {
        "0101": [[_building(BLDG_A, muni="0101")]],
        "0185": [[_building(BLDG_B, muni="0185")]],
    }
    reg = FakeRegistry(
        buildings_by_muni=b_map,
        fail_on={("0185", None): ProviderError("0185 unavailable")},
    )
    status = sync_inventory(
        store=store, data=reg, preset=preset, run_id="run-part", snapshot_utc=SNAP
    )
    assert status["complete"] is False

    csv_out = export_inventory_csv(store, "run-part")
    assert csv_out["complete"] is False
    run_manifest = json.loads(Path(csv_out["files"]["run.json"]).read_text(encoding="utf-8"))
    assert run_manifest["complete"] is False
    assert "PARTIAL" in run_manifest["status_banner"]
    assert run_manifest["use_code_note"] == CODE_140_DEFINITION

    b_rows = list(csv.DictReader(Path(csv_out["files"]["buildings.csv"]).open(encoding="utf-8")))
    assert len(b_rows) == 1 and b_rows[0]["run_status"] == "PARTIAL"
    ex_rows = list(csv.DictReader(Path(csv_out["files"]["exceptions.csv"]).open(encoding="utf-8")))
    assert ex_rows[0]["code"] == "partial_run"

    xlsx_out = export_inventory_xlsx(store, "run-part")
    assert xlsx_out["complete"] is False
    with zipfile.ZipFile(xlsx_out["path"]) as zf:
        core = zf.read("docProps/core.xml").decode("utf-8")
        assert "PARTIAL RUN" in core


def test_csv_and_xlsx_exports_escape_formulas_preserve_text_ids_and_freeze_headers(tmp_path):
    store = InventoryStore(tmp_path)
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101"])
    b_map = {"0101": [[_building(BLDG_A, muni="0101", husnummer=HN_A1)]]}
    opgange = [
        {"id_lokalId": "op-1", "bygning": BLDG_A, "adgangFraHusnummer": HN_A1, "status": "6"}
    ]
    husnumre = [
        {
            "id_lokalId": HN_A1,
            "kommunekode": "0101",
            "adgangsadressebetegnelse": '=HYPERLINK("http://evil") 2, 2200 København N',
            "husnummertekst": "2",
            "adgangTilBygning": BLDG_A,
            "status": "3",
        }
    ]
    reg = FakeRegistry(buildings_by_muni=b_map, opgange=opgange, husnumre=husnumre)
    sync_inventory(store=store, data=reg, preset=preset, run_id="run-sec", snapshot_utc=SNAP)

    csv_out = export_inventory_csv(store, "run-sec")
    b_rows = list(csv.DictReader(Path(csv_out["files"]["buildings.csv"]).open(encoding="utf-8")))
    assert b_rows[0]["primary_address"].startswith("'=")
    assert b_rows[0]["municipality"] == "0101"

    xlsx_out = export_inventory_xlsx(store, "run-sec")
    with zipfile.ZipFile(xlsx_out["path"]) as zf:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        names = [el.attrib["name"] for el in wb.findall(".//s:sheet", ns)]
        assert names == ["buildings", "entrances", "municipalities", "exceptions"]

        sheet1_xml = zf.read("xl/worksheets/sheet1.xml")
        sheet1 = ET.fromstring(sheet1_xml)
        pane = sheet1.find(".//s:pane", ns)
        assert (
            pane is not None and pane.attrib["state"] == "frozen" and pane.attrib["ySplit"] == "1"
        )
        assert sheet1.find(".//s:autoFilter", ns) is not None
        # Formula escaped and municipality 0101 written as explicit text style s="2"
        text_xml = sheet1_xml.decode("utf-8")
        assert "'=HYPERLINK" in text_xml
        assert 't="inlineStr" s="2"><is><t xml:space="preserve">0101</t>' in text_xml


def test_extract_streaming_alternate_field_spellings_recount_and_backup_restore(tmp_path):
    extract_dir = tmp_path / "extracts"
    extract_dir.mkdir()
    b_file = extract_dir / "bygning.json"
    op_file = extract_dir / "opgang.json"
    hn_file = extract_dir / "husnummer.json"

    b_file.write_text(
        json.dumps(
            {
                "effective_utc": SNAP,
                "records": [
                    {
                        "id.lokalId": BLDG_A,
                        "kommuneinddeling": "0185",
                        "status": "6",
                        "anvendelseskode": "140",
                        "byg026Opførelsesår": 1934,
                        "antalEtager": 3,
                        "wkt": "POINT(726000 6170000)",
                        "crs": "EPSG:25832",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    op_file.write_text(
        json.dumps(
            {
                "effective_utc": SNAP,
                "records": [{"id.lokalId": "o1", "bygning_id": BLDG_A, "husnummer": HN_A1}],
            }
        ),
        encoding="utf-8",
    )
    hn_file.write_text(
        json.dumps(
            {
                "effective_utc": SNAP,
                "records": [
                    {
                        "id.lokalId": HN_A1,
                        "kommunekode": "0185",
                        "adgangsadressebetegnelse": "Amager Landevej 12, 2770 Kastrup",
                        "adgangTilBygning": BLDG_A,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    store = InventoryStore(tmp_path / "ws")
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0185"])
    status = sync_from_extracts(
        store=store,
        preset=preset,
        run_id="run-ext",
        buildings_path=b_file,
        opgang_path=op_file,
        husnummer_path=hn_file,
    )
    assert status["complete"] is True
    assert status["total_unique_buildings"] == 1
    assert "buildings" in status["source_checksums"]

    recount = recount_partition(
        store=store, run_id="run-ext", municipality="0185", preset=preset, extract_path=b_file
    )
    assert recount["matched"] is True and recount["recounted_count"] == 1

    # Inconsistent extract snapshots rejected unless qualified
    hn_bad = extract_dir / "husnummer_other.json"
    hn_bad.write_text(
        json.dumps({"effective_utc": "2026-12-20T00:00:00+00:00", "records": []}),
        encoding="utf-8",
    )
    with pytest.raises(SnapshotDriftError):
        sync_from_extracts(
            store=store,
            preset=preset,
            run_id="run-bad-mix",
            buildings_path=b_file,
            husnummer_path=hn_bad,
        )

    # Backup and restore roundtrip
    bak = store.backup(tmp_path / "backups" / "inv.sqlite3")
    assert bak.is_file()
    store.restore(bak)
    assert store.run_status("run-ext")["total_unique_buildings"] == 1


def test_danish_data_graphql_pinned_snapshot_and_smoke_query(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", KEY)
    settings = Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")
    seen_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        q = json.loads(request.content)["query"]
        seen_queries.append(q)
        for entity in ("BBR_Bygning", "BBR_Opgang", "DAR_Husnummer"):
            if entity in q:
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            entity: {
                                "nodes": [],
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                            }
                        }
                    },
                )
        raise AssertionError(q)

    client = DanishData(settings, transport=httpx.MockTransport(handler))
    smoke = smoke_query_schema(client, snapshot_utc=SNAP)
    assert smoke["ok"] is True and smoke["snapshot_utc"] == SNAP
    assert len(seen_queries) == 3
    for q in seen_queries:
        assert f'virkningstid:"{SNAP}"' in q
        assert f'registreringstid:"{SNAP}"' in q

    # Normalization preserves raw field values cleanly
    norm = normalize_building_row(_building(BLDG_A, year=1910, storeys=4), SNAP)
    assert norm["construction_year"] == 1910 and norm["storeys"] == 4


def test_extract_parser_handles_pretty_json_ndjson_and_malformed_input(tmp_path):
    store = InventoryStore(tmp_path / "ws")
    preset = GREATER_COPENHAGEN_1850_1970.with_municipalities(["0101"])

    # Multi-line pretty-printed single JSON object (no "records" wrapper)
    pretty = tmp_path / "pretty.json"
    pretty.write_text(json.dumps(_building(BLDG_A, muni="0101"), indent=2), encoding="utf-8")
    status = sync_from_extracts(
        store=store,
        preset=preset,
        run_id="run-pretty",
        buildings_path=pretty,
        snapshot_utc=SNAP,
    )
    assert status["total_unique_buildings"] == 1

    # Malformed multi-line JSON/NDJSON raises InventoryError instead of failing silently
    broken = tmp_path / "broken.ndjson"
    broken.write_text('{"id_lokalId": "a"}\n{not valid json\n', encoding="utf-8")
    with pytest.raises(InventoryError, match="Malformed JSON/NDJSON extract"):
        sync_from_extracts(
            store=store,
            preset=preset,
            run_id="run-broken",
            buildings_path=broken,
            snapshot_utc=SNAP,
        )
