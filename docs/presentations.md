# A4 sales presentations

Use the separate sales workflow for a booklet: coloured cover and render frames, accent labels,
white drawing pages and compact footer captions. Its colours, wording, typeface, logos and
default company come from a **client profile** ([client-profiles.md](client-profiles.md)):
`--profile PATH`, else `$TETRAGON_PROFILE`, else `~/.config/tetragon/profile.json`, else
Tetragon's neutral profile (the Tetragon wordmark, slate and blue, English wording, Helvetica).
Flags override the profile. Supply authorized local PNG/JPEG logos with `--logo-light` (dark
pages) and `--logo-dark` (white drawing pages), or in the profile.
`--company`, `--address` and `--revision` add case details to the cover and page footers;
logo hashes and issue metadata are recorded in the PDF sidecar. The technical sheet export
above retains its existing layout.

Use `--minimal` for a visual sales deck: it omits drawing-page explanations, repeated status
text and redundant cover metadata. Titles, dimensions, drawing scales, logo and case details
remain. Supply a short `--note` for the cover's provisional-status line; keep detailed source
and QA explanations in the separate technical material. Existing callers retain the fuller layout.

First derive unframed views from an immutable native build with architectural drawings:

```sh
PYTHONPATH=src QT_QPA_PLATFORM=offscreen scripts/freecad-macos \
  scripts/export_sales_views.py BUILD_REPORT .tetragon/sales-views
```

Then compose matching renders and views:

```sh
uv run --with reportlab --with pymupdf python scripts/make_sales_booklet.py \
  BUILD_REPORT .tetragon/sales-views GARDEN_RENDER_REPORT DETAIL_RENDER_REPORT \
  --output .tetragon/sales-presentation.pdf \
  --title 'Boligblok med altaner' --subtitle 'Altaner, trapper og nye uderum' \
  --case-number 'TETRAGON / STUDIE' --date '16. november 2026' \
  --font-dir /absolute/path/to/fonts
```

The font directory holds one family's `<Family>-Regular.ttf`, `-Bold.ttf` and `-Light.ttf`
(or name the family with `font.family` in the profile); retain the fonts' license. Without a
font directory (flag or profile), the exporter uses Helvetica and records that choice in the
sidecar. ReportLab and PyMuPDF are
optional authoring dependencies, not additions to the MCP runtime.

Overview plans/facades default to 1:100, sections to 1:75; `--overview-scale` and
`--section-scale` set explicit alternatives on the view exporter. Selected-element details
retain their source scale. `--keep-scales` preserves all source drawing scales, and
`--use-project-style` preserves the project palette. Drawings are cropped and placed at **1:1 physical paper size**;
oversized views fail instead of silently shrinking. Print the finished A4 PDF at actual size.
Balcony dimensions, model room/street labels, and red dwelling/stairwell separation paths
remain. Generated balcony specifications move to the page notes. Site/cadastral and axonometric
sheets are omitted from this sales pack. Scan underlays stay raster at their calibrated scale.
Dimension labels keep a white backing in plans and sections. In elevations they have none, as in
V1, because a box there hid the window and door heads under the balconies. An elevation's `Ca.`
label hangs below its line, moved along it on the facade to the nearest place clear of the
facing openings. Where there is none (at 1:150 an opening head is often about 2 mm below the
balcony), it keeps its place just above the line, nearest the balcony.

The exporter checks snapshot revision, native element count, build identity, image hashes,
and view-pack hashes/containment. It writes new outputs and refuses existing destination names;
the saved native model and technical sheets are not modified. The PDF sidecar records the
source build, render IDs, scales, crop/placement coordinates and final hash. This establishes
export provenance, not survey accuracy. The default status is the profile's (**Illustrative
study** in the neutral profile); the
synthetic study must not be presented as a surveyed reconstruction of a real building.

Authoring checks: `uv run --with reportlab --with pymupdf pytest -q scripts/tests`.

Interior-door swing symbols are hidden in the sales plans. Exterior-door swing symbols remain;
door openings, frames and model geometry are retained. Technical plans keep their swing symbols.

### Plan clearance at print scale

Add `--strict-plan-labels` to the booklet command to stop before saving a plan
with a clearance finding. By default each plan in the JSON sidecar records a
`label_clearance` count and the first 20 findings. Allow 0.6 mm between selectable
text lines and 0.3 mm between text and a dimension tick. White text backgrounds
can hide nearby ticks even when the words look legible.

Review the final PDF at print size. The check estimates text extents from PDF
font metrics and identifies isolated diagonal strokes around 2 × 2 mm. Similar
linework can trigger a warning. Outlined and rasterised text needs visual review.
Move the note or adjust dimension placement in the drawing source and regenerate.
