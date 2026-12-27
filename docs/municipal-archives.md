# Municipal drawings and regional building inventory

Tetragon links Danish building registers (BBR and DAR) to locally reviewed municipal drawing archives while keeping modelling offline with respect to portals unless an operator explicitly starts retrieval.

## What this does — and does not — promise

- **Original** means the exact file delivered to the user by the municipal archive (a portal may redact, merge or rasterise pages).
- Tetragon does **not** claim complete municipal coverage, unredacted originals, current as-built accuracy, CAD-grade dimensions from an uncalibrated scan, or automatic approval of a drawing.
- A blocked, locked or offline portal never prevents modelling from a locally downloaded PDF.
- No project file, package, prompt or MCP resource ever launches a browser or reaches an archive automatically.

## Regional inventory (`greater-copenhagen-1850-1970`)

Versioned preset `greater-copenhagen-1850-1970` (v1.0.0) covers 17 whole municipalities stored as four-character strings (Amager Øst and Vest lie inside `0101`):

| Code | Municipality | Code | Municipality |
| --- | --- | --- | --- |
| `0101` | København | `0147` | Frederiksberg |
| `0151` | Ballerup | `0153` | Brøndby |
| `0155` | Dragør | `0157` | Gentofte |
| `0159` | Gladsaxe | `0161` | Glostrup |
| `0163` | Herlev | `0165` | Albertslund |
| `0167` | Hvidovre | `0169` | Høje-Taastrup |
| `0173` | Lyngby-Taarbæk | `0175` | Rødovre |
| `0183` | Ishøj | `0185` | Tårnby |
| `0187` | Vallensbæk | | |

### Counting method and audit rules

1. **Pinned snapshot:** both `virkningstid` and `registreringstid` are pinned to one UTC instant across every paginated GraphQL v3 read (or bulk extract snapshot). Snapshot drift, GraphQL partial errors, missing pages, repeated cursors and conflicting current versions fail closed.
2. **Verified status allowlist:** default `["6"]` (*Opført*, physically existing permanent building). Temporary buildings (`"7"`), planned/under-construction (`"1"`–`"3"`), demolition (`"4"`–`"5"`) and historical/erroneous (`"8"`–`"9"`) records are excluded; unrecognised status codes fail the run until mapped.
3. **Raw-code filters before display translation:** `byg021BygningensAnvendelse == "140"` (includes two-family and multifamily residential buildings; disclosed in every export), `1850 <= byg026Opfoerelsesaar <= 1970` (never substituting renovation year), and `byg054AntalEtager >= 3` (never substituting inferred height or unit count).
4. **Distinct buildings before entrances:** distinct `BBR_Bygning.id_lokalId` rows are counted before joining `BBR_Opgang` and `DAR_Husnummer`, cross-checking `building.husnummer` and `DAR.adgangTilBygning`, flagging disagreements, preserving unresolved buildings, leaving ambiguous multi-entrance primary addresses blank and never exploding apartment units (`BBR_Enhed`).
5. **Completeness indicator:** `complete = true` is published only when all expected municipal building partitions complete and the sum of municipal unique counts equals the regional unique count. Partial runs are marked visibly in `run.json`, CSVs and XLSX. Address completeness is reported separately so a DAR outage does not erase valid building counts.

### Inventory CLI

```sh
tetragon inventory sync --preset greater-copenhagen-1850-1970
tetragon inventory status RUN_ID
tetragon inventory export RUN_ID --format csv
tetragon inventory export RUN_ID --format xlsx
```

Exports write UTF-8 `buildings.csv`, `entrances.csv`, `municipalities.csv`, `exceptions.csv`, `run.json`, and an OOXML `inventory.xlsx` workbook with frozen headers, auto-filters, text-formatted IDs and spreadsheet formula escaping.

## Municipal archive permission matrix

Local policy lives outside project JSON (`<workspace>/.config/archive-policy.json`). Every municipality starts with **manual intake enabled** and **automated batch download disabled**. A MitID login establishes identity only and never grants blanket regional download permission.

| Code | Municipality | Provider | Official starting point | Default mode | Live pilot status |
| --- | --- | --- | --- | --- | --- |
| `0101` | København | FilArkiv | `https://public.filarkiv.dk/101` | Manual (assisted opt-in) | Pending live operator pilot |
| `0147` | Frederiksberg | FilArkiv | `https://www.frederiksberg.dk/by-bolig-og-miljoe/byggeri/byggesagsarkiv` | Manual (assisted opt-in) | Pending live operator pilot |
| `0185` | Tårnby | WebLager | `https://weblager.dk/municipality/185/45` | Manual (assisted opt-in) | Pending live operator pilot |
| `0155` | Dragør | WebLager | `https://www.dragoer.dk/by-og-bolig/byg/byggesagsarkiv` | Manual (assisted opt-in) | Pending live operator pilot |
| Remaining 13 | Greater Copenhagen | Manual | Confirm official municipal URL & date before enabling | Manual | Unverified route |

Check current local permissions at any time with `tetragon archive coverage`.

### Separate coverage denominators

When reporting rollout progress, report each denominator separately:

1. **Building coverage** (distinct qualifying BBR buildings in the inventory snapshot)
2. **Address coverage** (buildings with at least one resolved DAR entrance)
3. **Archive search coverage** (buildings checked against a verified municipal archive)
4. **Reviewed plan coverage** (buildings with at least one reviewed drawing page)
5. **Calibrated plan coverage** (buildings with a two-span verified calibration residual)

## Operator workflow and traceability

```sh
tetragon archive plan --building-id BBR_ID
tetragon archive open --building-id BBR_ID
tetragon archive intake /path/to/downloaded.pdf --building-id BBR_ID --municipality 0101 --case-id CASE_ID
tetragon archive review ACQ_OR_JOB_ID
tetragon archive pages ACQ_ID --category plans
tetragon archive attach ACQ_OR_JOB_ID --project PROJECT_ID --expected-revision REV --page 2 --dry-run
tetragon archive attach ACQ_OR_JOB_ID --project PROJECT_ID --expected-revision REV --page 2
```

1. **Constrained intake:** PDFs are streamed under configured `--source-root` directories with byte caps, path/symlink escape checks, HTML login page rejection, encryption routing (`encrypted_review`) and a secret-free, network-disabled parser subprocess (`tetragon.archives._pdf_worker`) that ignores `/JavaScript`, `/OpenAction`, `/AA`, `/Launch`, `/URI`, `/EmbeddedFiles` and `/RichMedia`.
2. **Page review:** embedded PDF text is read first; bounded previews render locally when `pdftoppm` is installed (optional local Danish OCR via `tesseract -l dan` only when explicitly enabled; never external OCR). Correspondence is hidden from the default drawing view; uncertain pages go to the review tray. Extracted text is tagged `untrusted_evidence: true` and cannot execute actions or instruct agents.
3. **Derivatives and two-span calibration:** selecting a page stores a derivative linking `parent_sha256`, 1-based `page_index`, crop, rotation, renderer version, pixel size, invertible transform and `derivative_sha256` without overwriting or rasterising the parent PDF. Calibrating a primary known dimension plus an independent second check span reports residuals and disables automatic tracing if scale is inconsistent; printed `1:100` labels are never treated as verified measurements, and mutating the parent hash invalidates derivatives.
4. **Delivery hygiene:** `tetragon package` preserves source SHA-256 hashes in `manifest.json` while omitting private original archive PDFs from the delivery ZIP.

## Live pilot checklist (operator-run)

Because CI runs exclusively against synthetic fixtures, each live portal pilot requires an operator session and a permitted property:

- **FilArkiv (`0101` København, then `0147` Frederiksberg):** open the verified link in a visible local browser, sign in locally if required, match all entrances, inspect at least one original case plus alteration cases, stage a permitted PDF, record a sanitised `provider_test_records` entry (never storing cookies, tokens, HAR traces or MitID screens).
- **WebLager (`0185` Tårnby, then `0155` Dragør):** verify the municipal entry page and login path, test previous and current street names on an authorised property, confirm locked documents remain unavailable without retrying, confirm viewer thumbnails are rejected, and record a sanitised pilot entry.

## Backup, migration and rollback drill

Inventory (`<workspace>/inventory/inventory.sqlite3`) and archive catalogue (`<workspace>/archives/catalogue.sqlite3`) use transactional `schema_migrations` outside `project.json` so existing projects never downgrade.

Before any catalogue upgrade or batch rollout:

1. **Back up databases:** call `InventoryStore.backup(dest)` and `ArchiveCatalogue.backup(dest)` (SQLite online backup API).
2. **Disable affected adapter & pause jobs:** `policy.set_provider_disabled(provider, True)`, `policy.save(workspace)`, and `queue.pause_all(provider=provider)`.
3. **Export sanitised failure report:** `queue.sanitised_failure_report()` (contains states, counts and reasons with zero secrets or PDF bytes).
4. **Restore on rollback:** call `ArchiveCatalogue.restore(backup)` / `InventoryStore.restore(backup)`. Reviewed project references (`project.json` + `references/`) and staged original PDFs are preserved and never silently deleted.
