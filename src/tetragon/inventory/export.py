"""CSV, JSON manifest and stdlib OOXML XLSX exports for regional building inventories."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from tetragon.inventory.preset import GREATER_COPENHAGEN_MUNICIPALITIES
from tetragon.inventory.store import InventoryStore, safe_run_id
from tetragon.storage import atomic_json, contained

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
# One of these in an address makes the whole workbook unreadable: XML has no way to write them.
NOT_IN_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def escape_spreadsheet_cell(value: Any) -> str:
    """Prevent spreadsheet formula injection in CSV and XLSX string cells, and drop the
    characters a workbook can't hold."""
    if value is None:
        return ""
    text = NOT_IN_XML.sub("", str(value))
    if not text:
        return ""
    stripped = text.lstrip(" ")
    if text[0] in FORMULA_PREFIXES or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return "'" + text
    return text


def _col_letters(index_1based: int) -> str:
    letters = []
    n = index_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(ord("A") + rem))
    return "".join(reversed(letters))


def _prepare_tables(
    store: InventoryStore, run_id: str
) -> tuple[dict[str, Any], dict[str, tuple[list[str], list[list[Any]], set[int]]]]:
    data = store.fetch_export_tables(run_id)
    run = data["run"]
    complete_flag = "complete" if run["complete"] else "PARTIAL"
    muni_names = dict(GREATER_COPENHAGEN_MUNICIPALITIES)

    buildings_headers = [
        "run_status",
        "building_id",
        "municipality",
        "municipality_name",
        "construction_year",
        "storeys",
        "use_code",
        "use_definition",
        "primary_address",
        "entrance_count",
        "address_resolution_state",
        "relationship_source",
        "geometry_wkt",
        "geometry_crs",
        "snapshot_utc",
    ]
    buildings_rows = [
        [
            complete_flag,
            b["building_id"],
            b["municipality"],
            muni_names.get(b["municipality"], ""),
            b["construction_year"],
            b["storeys"],
            b["use_code"],
            run["use_code_note"],
            b["primary_address"] or "",
            b["entrance_count"],
            b["address_resolution_state"],
            b["relationship_source"] or "",
            b["geometry_wkt"] or "",
            b["geometry_crs"] or "",
            b["snapshot_utc"],
        ]
        for b in data["buildings"]
    ]
    # 0-based indices formatted explicitly as text in XLSX (IDs, municipality codes, use codes)
    buildings_text_cols = {0, 1, 2, 3, 6, 7, 8, 10, 11, 12, 13, 14}

    entrances_headers = [
        "run_status",
        "building_id",
        "husnummer_id",
        "municipality",
        "municipality_name",
        "street_name",
        "house_number",
        "address_text",
        "parcel_id",
        "geodanmark_id",
        "relationship_source",
        "relationship_conflict",
        "is_primary",
    ]
    entrances_rows = [
        [
            complete_flag,
            e["building_id"],
            e["husnummer_id"],
            e["municipality"],
            muni_names.get(e["municipality"], ""),
            e["street_name"] or "",
            e["house_number"] or "",
            e["address_text"] or "",
            e["parcel_id"] or "",
            e["geodanmark_id"] or "",
            e["relationship_source"] or "",
            "yes" if e["relationship_conflict"] else "no",
            "yes" if e["is_primary"] else "no",
        ]
        for e in data["entrances"]
    ]
    entrances_text_cols = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}

    part_by_muni = {}
    for p in run["partitions"]:
        part_by_muni.setdefault(p["municipality"], {})[p["entity"]] = p["status"]

    municipalities_headers = [
        "run_status",
        "municipality",
        "municipality_name",
        "building_partition_status",
        "dar_partition_status",
        "total_scanned",
        "active_scanned",
        "qualified_buildings",
        "unknown_year",
        "unknown_storeys",
        "unknown_use",
        "unresolved_entrances",
        "relationship_disagreements",
        "excluded_status",
        "excluded_use",
        "excluded_year",
        "excluded_storeys",
        "duplicate_rows_skipped",
    ]
    municipalities_rows = [
        [
            complete_flag,
            m["municipality"],
            muni_names.get(m["municipality"], ""),
            part_by_muni.get(m["municipality"], {}).get("BBR_Bygning", "unknown"),
            part_by_muni.get(m["municipality"], {}).get("DAR_Husnummer", "unknown"),
            m["total_scanned"],
            m["active_scanned"],
            m["qualified_buildings"],
            m["unknown_year"],
            m["unknown_storeys"],
            m["unknown_use"],
            m["unresolved_entrances"],
            m["relationship_disagreements"],
            m["excluded_status"],
            m["excluded_use"],
            m["excluded_year"],
            m["excluded_storeys"],
            m["duplicate_rows_skipped"],
        ]
        for m in data["municipalities"]
    ]
    municipalities_text_cols = {0, 1, 2, 3, 4}

    exceptions_headers = [
        "run_status",
        "municipality",
        "building_id",
        "husnummer_id",
        "code",
        "severity",
        "detail",
        "created_at",
    ]
    exceptions_rows = [
        [
            complete_flag,
            ex["municipality"],
            ex["building_id"],
            ex["husnummer_id"],
            ex["code"],
            ex["severity"],
            ex["detail"],
            ex["created_at"],
        ]
        for ex in data["exceptions"]
    ]
    if not run["complete"]:
        exceptions_rows.insert(
            0,
            [
                complete_flag,
                "ALL",
                "",
                "",
                "partial_run",
                "error",
                run["status_banner"],
                run["updated_at"],
            ],
        )
    exceptions_text_cols = {0, 1, 2, 3, 4, 5, 6, 7}

    tables = {
        "buildings": (buildings_headers, buildings_rows, buildings_text_cols),
        "entrances": (entrances_headers, entrances_rows, entrances_text_cols),
        "municipalities": (municipalities_headers, municipalities_rows, municipalities_text_cols),
        "exceptions": (exceptions_headers, exceptions_rows, exceptions_text_cols),
    }
    return run, tables


def export_inventory_csv(
    store: InventoryStore, run_id: str, output_dir: Path | None = None
) -> dict[str, Any]:
    """Export UTF-8 buildings.csv, entrances.csv, municipalities.csv, exceptions.csv and run.json."""
    safe_run_id(run_id)
    run, tables = _prepare_tables(store, run_id)
    if output_dir is None:
        target = contained(
            store.workspace_root, store.workspace_root / "inventory" / "exports" / run_id
        )
    else:
        target = contained(store.workspace_root, output_dir.expanduser().resolve())
    target.mkdir(parents=True, exist_ok=True)

    written: dict[str, str] = {}
    for name, (headers, rows, _) in tables.items():
        path = contained(target, target / f"{name}.csv")
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(headers)
        for row in rows:
            writer.writerow(
                [
                    escape_spreadsheet_cell(val)
                    if not isinstance(val, (int, float)) or isinstance(val, bool)
                    else val
                    for val in row
                ]
            )
        path.write_text(buf.getvalue(), encoding="utf-8")
        written[f"{name}.csv"] = str(path)

    manifest_path = contained(target, target / "run.json")
    manifest = {
        **run,
        "export_format": "csv",
        "files": sorted(written.keys()),
    }
    atomic_json(manifest_path, manifest)
    written["run.json"] = str(manifest_path)

    return {
        "run_id": run_id,
        "format": "csv",
        "complete": run["complete"],
        "status_banner": run["status_banner"],
        "directory": str(target),
        "files": written,
    }


def _sheet_xml(headers: list[str], rows: list[list[Any]], text_cols: set[int]) -> bytes:
    """Build a valid OOXML worksheet with frozen header row, autoFilter and text-formatted IDs."""
    ncols = len(headers)
    nrows = len(rows) + 1
    last_col = _col_letters(ncols)
    ref = f"A1:{last_col}{nrows}"
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        f'<dimension ref="{ref}"/>',
        '<sheetViews><sheetView workbookViewId="0">',
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>',
        "</sheetView></sheetViews>",
        "<sheetData>",
    ]

    # Header row (style 1 = bold text header)
    parts.append('<row r="1">')
    for ci, heading in enumerate(headers, start=1):
        cell_ref = f"{_col_letters(ci)}1"
        safe = xml_escape(escape_spreadsheet_cell(heading))
        parts.append(f'<c r="{cell_ref}" t="inlineStr" s="1"><is><t>{safe}</t></is></c>')
    parts.append("</row>")

    for ri, row in enumerate(rows, start=2):
        parts.append(f'<row r="{ri}">')
        for ci, value in enumerate(row):
            cell_ref = f"{_col_letters(ci + 1)}{ri}"
            if ci in text_cols or not isinstance(value, (int, float)) or isinstance(value, bool):
                safe = xml_escape(escape_spreadsheet_cell(value))
                # style 2 = explicit '@' text format
                parts.append(
                    f'<c r="{cell_ref}" t="inlineStr" s="2">'
                    f'<is><t xml:space="preserve">{safe}</t></is></c>'
                )
            else:
                parts.append(f'<c r="{cell_ref}" s="0"><v>{value}</v></c>')
        parts.append("</row>")

    parts.append("</sheetData>")
    parts.append(f'<autoFilter ref="{ref}"/>')
    parts.append("</worksheet>")
    return "".join(parts).encode("utf-8")


def export_inventory_xlsx(
    store: InventoryStore, run_id: str, output_path: Path | None = None
) -> dict[str, Any]:
    """Export a standards-compliant XLSX workbook (stdlib OOXML) with all four inventory tables."""
    safe_run_id(run_id)
    run, tables = _prepare_tables(store, run_id)
    if output_path is None:
        target = contained(
            store.workspace_root,
            store.workspace_root / "inventory" / "exports" / run_id / "inventory.xlsx",
        )
    else:
        target = contained(store.workspace_root, output_path.expanduser().resolve())
        if target.suffix.lower() != ".xlsx":
            raise ValueError("XLSX export path must end with .xlsx")
    target.parent.mkdir(parents=True, exist_ok=True)

    sheet_order = ["buildings", "entrances", "municipalities", "exceptions"]
    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
    ]
    for idx in range(1, len(sheet_order) + 1):
        content_types.append(
            f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    content_types.append("</Types>")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        "</Relationships>"
    )

    wb_sheets = []
    wb_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for idx, name in enumerate(sheet_order, start=1):
        wb_sheets.append(f'<sheet name="{name}" sheetId="{idx}" r:id="rId{idx}"/>')
        wb_rels.append(
            f'<Relationship Id="rId{idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{idx}.xml"/>'
        )
    wb_rels.append(
        f'<Relationship Id="rId{len(sheet_order) + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
    )
    wb_rels.append("</Relationships>")

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>" + "".join(wb_sheets) + "</sheets></workbook>"
    )

    # Style 0: default numeric; Style 1: bold header text (@); Style 2: explicit text (@, numFmtId=49)
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="2">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="49" fontId="1" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1"/>'
        '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    title = xml_escape(f"Tetragon Inventory {run_id} ({run['status_banner']})")
    subject = xml_escape(run["use_code_note"])
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:subject>{subject}</dc:subject>"
        "<dc:creator>Tetragon</dc:creator>"
        "</cp:coreProperties>"
    )

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "".join(content_types).encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels.encode("utf-8"))
        zf.writestr("docProps/core.xml", core_xml.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", "".join(wb_rels).encode("utf-8"))
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))
        for idx, name in enumerate(sheet_order, start=1):
            headers, rows, text_cols = tables[name]
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", _sheet_xml(headers, rows, text_cols))

    manifest_path = contained(target.parent, target.parent / "run.json")
    atomic_json(
        manifest_path,
        {
            **run,
            "export_format": "xlsx",
            "workbook": target.name,
            "sheets": sheet_order,
        },
    )

    return {
        "run_id": run_id,
        "format": "xlsx",
        "complete": run["complete"],
        "status_banner": run["status_banner"],
        "path": str(target),
        "manifest": str(manifest_path),
        "sheets": sheet_order,
    }


def export_run_summary_json(store: InventoryStore, run_id: str) -> str:
    return json.dumps(store.run_status(run_id), ensure_ascii=False, indent=2)
