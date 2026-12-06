# Address benchmark

How well does Tetragon turn a Danish address into a building model, without a person in the
loop? `scripts/benchmark_addresses.py` measures it on buildings nobody picked.

## What it does

1. Around six public squares (Copenhagen, Aarhus, Odense, Aalborg, Roskilde and Esbjerg) it
   draws addressed GeoDanmark buildings of at least 60 m² at random, with a fixed seed.
2. For each it runs `outline-project --heights`, as an agent would: GeoDanmark outline, BBR
   storey count (or the eave's, where BBR has none), DHM ground, eave, pitch and party walls,
   roof over the outline.
3. It compares the model's top surface with the DHM surface model (0.4 m laser-scanned grid,
   DVR90) cell by cell inside the outline, 1 m in from it. It runs the same comparison for two
   simpler models of the same footprint: a box of BBR storeys at 2.8 m, which is what
   `outline-project` gives without `--heights`, and a flat roof at the measured eave.
4. With `--osm`, it scores the same building as OpenStreetMap-based tools model it (OSM
   Buildings, blender-osm and the like): the OSM footprint over the outline's middle extruded
   to its `height` tag, or to `building:levels` × 3 m plus `roof:height`, on the DHM ground,
   over the same cells.
5. With `--build`, or `--build-from` on another machine, it builds each project in FreeCAD,
   exports IFC and runs the B-Rep clash audit.

```sh
# Datafordeler credentials (tetragon configure-key datafordeler); FreeCAD for --build.
uv run python scripts/benchmark_addresses.py --per-site 10 --seed 1 --out bench.jsonl \
  --workspace bench-ws
# Build elsewhere: copy bench-ws and bench.jsonl to a machine with FreeCAD.
TETRAGON_FREECAD_PYTHON=... uv run python scripts/benchmark_addresses.py \
  --build-from bench.jsonl --workspace bench-ws --out bench-built.jsonl
```

The registers are live, so a later run with the same seed can draw other buildings. The
results file holds no addresses (the workspace does); only aggregates are reported here.

## Results, 2026-12-06 (main at 8536d8b)

60 buildings, 10 per site. Projects were made on one machine and built on another with FreeCAD
26.3.

- **Projects:** 57 of 60 (95%). Two buildings have no storey count in BBR, and one outline is
  narrower than two walls.
- **Roofs:** 25 over the outline (straight skeleton), 1 as rectangular wings, 31 none.
- **Native builds:** 56 of 57 built, all 56 with IFC, all clash-free (147,638 element pairs
  checked). Median build 0.8 s, longest 4.3 s; models have 36 elements at the median and 408 at
  most.
- **Time from address to project:** median 1.2 s, longest 4.0 s, network included.

Top surface against the DHM, 56 buildings, 158,799 cells (each figure is the median over
buildings):

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | 1.18 m | 3.56 m | 23% | 46% |
| Flat roof at the measured eave | 2.96 m | 4.75 m | 1% | 6% |
| BBR storeys × 2.8 m (no `--heights`) | 3.54 m | 4.95 m | 1% | 3% |

Split by the roof Tetragon chose:

| Roof | Buildings | Median abs. error |
|---|---|---|
| Over the outline | 25 | 0.44 m |
| None | 31 | 3.35 m |

### What it found

- **Fixed: no roof in IFC.** Before #28, every building with a roof failed its IFC build: the
  roof caps the top walls, and FreeCAD's exporter dropped it as a shape dependency. 26 of 57
  builds failed on it.
- **Open: roofs that don't rise at one pitch.** 31 buildings get no roof:
  - 22 rise unevenly: mansards, roofs cut flat at the top, and stepped buildings;
  - 5 show no even rise from their edges at all;
  - 4 have their top storey within 1.5 m of the eave, where BBR may count an attic storey.

  Their model stops at the eave, which is most of its error.
- **Open: storey heights.** 21 of 57 storey heights are assumed (2.8 m), not measured: the
  eave over the storey count falls outside 2–6 m, or no eave was found.
- **Open: one roof as wings.** The skeleton declined one outline. Its near-collinear edges got
  different gable weights, and the resulting wings left a gap over a wall, so it did not build.

## With profile roofs (#30)

The same 57 buildings (seed 1, the same addresses drawn), with roofs whose slopes change: a
profile of up to three slopes where one pitch fits the DHM loosely, and a roof cut flat at the
measured ridge where one pitch would rise past it.

- **Roofs:** 13 at one pitch, 14 with a profile, 1 as wings, 29 none (was 25 / – / 1 / 31).
- **Native builds:** 56 of 57 built, all with IFC, all clash-free (148,066 pairs). Median build
  0.8 s, longest 8.2 s.
- **Time from address to project:** median 1.8 s, longest 6.0 s.

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | **1.01 m** (was 1.18) | **2.58 m** (was 3.56) | 27% (was 23%) | 48% (was 46%) |
| Flat roof at the measured eave | 3.21 m | 5.21 m | 1% | 4% |
| BBR storeys × 2.8 m (no `--heights`) | 3.54 m | 4.95 m | 1% | 3% |

| Roof | Buildings | Median abs. error |
|---|---|---|
| One pitch | 13 | 0.22 m |
| Profile | 14 | 0.61 m |
| All 27 with a roof | 27 | 0.43 m |
| None | 29 | 3.35 m |

The flat-at-eave row moved because the profile fits measure some eaves lower. Of the 12 roofs
that changed from one pitch to a profile, 11 came closer to the scan: one went from 2.64 m to
0.18 m, and one went from 0.79 m to 1.10 m.

Still open:

- 20 buildings are stepped or mixed: no profile fits them;
- 7 have their top storey within 1.5 m of the eave. Mansards measure a low eave, so this went
  up from 4; their top storey sits inside the steep slope;
- 2 outlines, and the one roofed as wings, have near-collinear edges with different gable
  weights, which the skeleton declines.

## With storeys in the roof (#31)

The same 57 buildings. BBR often counts a storey that sits in the roof: a 1½-storey house, or
a mansard's top floor. The eave then stands under 2.4 m per storey, so the storey height was
left at an assumed 2.8 m, the top floor came out above the eave, and the roof was dropped.

Now the storeys below share the height up to the roof's underside at the eave, and the roof
encloses the top storey. Only its gable and party walls stand, and the roof caps them.

- **Roofs:** 14 at one pitch, 16 with a profile, 1 as wings, 26 none (was 13 / 14 / 1 / 29).
- **Native builds:** 56 of 57 built, all with IFC, all clash-free (146,126 pairs).

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | **0.99 m** (was 1.01) | **2.51 m** (was 2.58) | **33%** (was 27%) | **51%** (was 48%) |

The three buildings that gained a roof moved from 1.52, 0.89 and 2.08 m to 0.44, 0.67 and
1.65 m. All 30 roofed buildings have a median error of 0.44 m.

Still open: 20 stepped or mixed buildings; 4 whose top storey is still above the eave (the
eave over the other storeys falls outside 2.4–4.5 m too); 2 outlines and one wings roof with
near-collinear edges of different gable weight.

## Gables the skeleton declines (#32)

The same 57 buildings. Three outlines got no roof over them from the skeleton with the gables
chosen for them. In one, a measured gable end ran almost in line with an eave. Now the
suggestion retries in two steps: first with such neighbours given one weight (both gables
where one is a party wall, else both eaves), then with only the party walls as gables.

- **Roofs:** 14 at one pitch, 19 with a profile, none as wings, 24 none (was 14 / 16 / 1 / 26).
- **Native builds:** **57 of 57** built, all with IFC, all clash-free (145,642 pairs). Median
  build 0.8 s, longest 8.2 s. The wings roof that left a gap over a wall is gone.

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | **0.84 m** (was 0.99) | 2.52 m (was 2.51) | **39%** (was 33%) | **56%** (was 51%) |
| Flat roof at the measured eave | 3.25 m | 5.25 m | 1% | 4% |
| BBR storeys × 2.8 m (no `--heights`) | 3.56 m | 4.95 m | 0% | 2% |

The three buildings moved from 2.63 m to 0.15 m, from 3.04 m to 2.85 m, and from no measure
(wings) to 0.76 m. All 33 roofed buildings have a median error of 0.45 m. All 57 buildings are
now measured, the former wings one included.

Still open: 20 stepped or mixed buildings, whose roof needs the outline split into parts of
different heights; and 4 whose top storey still stands above the eave.

## Buildings that step down (#38)

The same 57 buildings. Where no roof fits the whole outline, Tetragon now looks for parts at
different heights under it: a lower rear wing, an annex, a lower corner section. It cuts the
outline along the step, measures each part on its own and gives each its storeys and its roof.
It declines, and models the whole outline as before, wherever the parts' model wouldn't be
sound.

- **Roofs:** 14 at one pitch, 18 with a profile, 3 stepped buildings in parts, 22 none.
- **Native builds:** 57 of 57 built, all with IFC, all clash-free.

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | **0.76 m** (was 0.84) | 2.51 m (was 2.52) | 39% | 56% |

The three stepped buildings went from 6.44 m to 0.42 m, from 4.89 m to 2.58 m, and from 5.19 m
to 3.93 m. One mixed roof that had been read as a level "profile" now gets no roof (2.85 m to
2.92 m). Most of the 22 roofless buildings are stepped or mixed: the parts declined (a covered
courtyard, a boundary that isn't one line across, a part under 25 m²), or no roof fits a part.

## An approximate roof where none fits (#41)

The same 57 buildings. Where no roof form fits the scan and no parts are found, a simple
stand-in is chosen, closest to the scanned surface: flat, or hipped up to the measured ridge
and cut flat there, at either the scan's edge-band eave or GeoDanmark's roof-edge eave. It is
marked approximate. Building it showed that the skeleton's millimetre noise could bend a
steep facet out of plane; #40 takes each facet's heights from its eave line.

- **Roofs:** 14 at one pitch, 18 with a profile, 3 in parts, 16 approximate, 6 none (5 of
  them attics whose top storey stands above the stand-in's eave).
- **Native builds:** 57 of 57 built, all with IFC, all clash-free.

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | **0.68 m** (was 0.76) | **2.09 m** (was 2.51) | 39% | **59%** (was 56%) |

15 buildings came closer to the scan and none moved away: a church from 16.97 m to 1.22 m, a
cathedral from 16.24 m to 4.21 m, city blocks from 8.60 m to 1.99 m and 7.67 m to 2.05 m. The
16 approximate roofs lie a median 1.60 m from the scan: closer than no roof, not a model of
the real one.

## Every address a model (#47–#50)

The same 60 buildings. Three never became projects before: two have no storey count in BBR,
and one outline was too narrow for its walls.

- **Storeys from the eave (#47):** where BBR has no storey count, `--heights` counts the
  storeys under the measured eave at about 3 m each, with a warning. Both buildings stand about
  20 m to the eave and get 6 and 7 storeys.
- **Corners too sharp for mitred walls (#48, #50):** the third outline runs a spike 210 mm wide
  out along one edge and has a 16° slit in another. FreeCAD mitres two walls only up to a turn
  of about 150°. 19 of the 566 outlines around the six squares (3%) turn back more sharply,
  and their models failed to build. Such a corner is now cut square, or the spike is cut off or
  the slit filled in, with a warning giving the area: here 1.2 m² cut off and 1.0 m² filled in.

Results:

- **Projects:** 60 of 60 (was 57).
- **Native builds:** 60 of 60 built, all with IFC, all clash-free (183,230 element pairs).
  Median build 1.0 s, longest 9.6 s. The median model has about 39 elements, the largest 409.
- **Time from address to project:** median 1.0 s, longest 4.6 s.
- **Roofs:** 14 at one pitch, 18 with a profile, 4 in parts, 21 approximate, 3 none.
- **Storey heights:** 53 of 60 from the DHM (6 of them with the top storey in the roof), 7
  assumed.

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | 0.73 m | 2.21 m | 38% | 60% |
| Flat roof at the measured eave | 2.89 m | 4.45 m | 1% | 8% |
| BBR storeys × 2.8 m (no `--heights`) | 3.72 m | 5.05 m | 0% | 2% |

The 57 buildings of the earlier runs score exactly as before: median 0.68 m, 65% of cells
within 1 m. The three new ones are Copenhagen blocks of six and seven storeys with mixed roofs,
two of them under approximate stand-ins and one in parts. At 1.13, 1.43 and 2.16 m, they raise
the medians over all 60.

## Stand-ins fitted to the scan (#52)

The same 60 buildings. Where no roof form fits, the stand-ins on offer were a flat roof and a
hip rising to the measured ridge. Now a third is the hip whose pitch (10–70° in 2.5° steps)
and flat top (at the ridge, or at the 60th to 90th percentile of the scanned heights) lie
closest to the scan, from the same measured eaves. The closest of all three still wins. The
eave isn't moved, so storey counts and heights stay as they were.

- **Native builds:** 60 of 60 built, all with IFC, all clash-free (181,871 element pairs).
- **Time from address to project:** median 0.9 s, longest 4.7 s (unchanged).

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | **0.44 m** (was 0.73) | **2.11 m** (was 2.21) | **52%** (was 38%) | **68%** (was 60%) |

| Roof | Buildings | Median abs. error |
|---|---|---|
| Approximate | 21 | **0.37 m** (was 1.22) |
| Parts | 4 | **0.50 m** (was 1.33) |
| One pitch | 14 | 0.26 m |
| Profile | 18 | 0.61 m |
| None | 3 | 4.02 m |

21 buildings came closer to the scan and none moved away. Two went from 2.04 m and 1.56 m to
under 0.1 m: blocks with a steep lower roof and a flat top. The search minimises the median
error, so the worst cells of some buildings lie further off. Their 90th percentile rose on 11
buildings, by 0.02 to 2.2 m, and by more than 0.5 m on five. Across all 60 it fell.

## A low band round a taller core (#56)

The same 60 buildings. Three still got no roof: BBR counts 4, 6 and 4 storeys, but the eave
was fitted to a low band round each building (6.8, 9.8 and 6.5 m up) while its core stands 13
to 18 m high. No stand-in from that eave held the storeys. Now, only when none does, flat
roofs at the scan's upper levels (its 60th to 90th percentile) are tried last, and the first
the storeys fit under stands in, marked approximate. BBR's storey count is kept.

- **Roofs:** all 60 roofed (was 57): 14 at one pitch, 18 with a profile, 4 in parts, 24
  approximate.
- **Native builds:** 60 of 60 built, all with IFC, all clash-free (182,025 element pairs).
- The three moved from 4.06, 3.20 and 4.02 m to 3.31, 1.98 and 2.15 m. On one, the 90th
  percentile rose from 7.4 to 11.5 m: its low band now lies under the core's flat roof. The
  other 57 are unchanged, and so are the medians over all 60 (0.44 m; 68% of cells within
  1 m).

## A second sample: 60 other buildings (seed 2, #57)

Every change above was measured on the same 60 buildings, so a second draw checks they hold
on buildings they weren't tuned on: seed 2, 10 per site again, main after #56, with `--osm`.

- **Projects:** 60 of 60.
- **Native builds:** 58 of 60 at first. In two, a capped wall's mitred end lay on a line where
  two roof faces meet: a stand-in roof's hip along the corner's bisector, and a lower part's
  roof trimmed by the corner wall. The faces met a fraction of a millimetre apart, and a sliver
  of wall that thin stood to its full height above the roof, so the build refused it. Now,
  where the usual cuts leave a wall above its roof, the roof's top faces are cut again shifted
  0.75 mm each way so neighbours overlap (#57). Then 60 of 60 built, all with IFC, all
  clash-free, and the first sample's 60 built as before.
- **Roofs:** 14 at one pitch, 15 with a profile, 1 in parts, 30 approximate.

| Model | Median abs. error | 90th percentile | Cells within 0.5 m | Within 1 m |
|---|---|---|---|---|
| Tetragon (`--heights`) | 0.46 m | 2.31 m | 52% | 70% |
| Flat roof at the measured eave | 2.79 m | 5.01 m | 2% | 8% |
| BBR storeys × 2.8 m (no `--heights`) | 4.60 m | 6.23 m | 1% | 2% |

| Roof | Buildings | Median abs. error |
|---|---|---|
| One pitch | 14 | 0.18 m |
| Profile | 15 | 0.42 m |
| Parts | 1 | 0.93 m |
| Approximate | 30 | 1.13 m |

The headline figures hold: 0.46 m against the first sample's 0.44 m, and 70% of cells within
1 m against 68%. The stand-ins do worse here: half the buildings get one (21 of 60 before),
and they lie a median 1.13 m from the scan (0.37 m before). Their fit was developed on the
first sample, and these mixed roofs are where a modeller is needed most.

Against OpenStreetMap on this sample, OSM gives a height for 18 buildings (5 a `height` tag,
13 levels). On those, Tetragon's median error is 0.35 m against OSM extrusion's 5.14 m, with
85% of cells within 1 m against 1%.

Still open on this sample:

- **A two-level building read as one roof** (9.2 m from the scan): now modelled in parts at
  0.34 m (#63, below).
- **The largest buildings:** a cathedral (3.5 m) and a block of 54,000 cells (3.9 m) keep
  approximate roofs far from the scan.

## Steps read as one roof (#63)

Both samples. Some stepped buildings got one roof over their whole outline, or a stand-in,
where their parts would have come much closer to the scan. Four changes:

- **When parts are tried:** also where the fitted profile starts nearly level and its eave
  can't hold BBR's storeys: a lower part's roof read as the eave, the rise to a taller part as
  the slope.
- **Closest to the scan wins:** parts replace one roof over the outline only where their
  surface lies at least 5 cm closer to the scan (`heights.roof_errors`), as for stand-ins.
- **Cuts end in corners:** a cut that passes within 1 m of an outline corner ends there,
  rather than running on beside an edge.
- **Walls under a taller floor:** where a lower part's wall runs under a taller part's floor,
  the taller part's walls trim the lower roof away above it. That floor's slab now caps the
  wall too (`Wall.cap_by` may name a slab). Without it the wall stood to its full height there,
  and two of these models failed to build.

| Sample | Median abs. error | 90th percentile | Within 0.5 m | Within 1 m | Built, clash-free |
|---|---|---|---|---|---|
| Seed 1 | 0.44 m (was 0.44) | 2.11 m (was 2.11) | 52% | 68% | 60 / 60 |
| Seed 2 | **0.40 m** (was 0.46) | **2.10 m** (was 2.31) | **57%** (was 52%) | **73%** (was 70%) | 60 / 60 |

Seven buildings came closer to the scan and none moved away. The two-level building went from
9.20 m to 0.34 m, others from 0.93 to 0.03 m, 1.81 to 0.15 m and 2.19 to 0.90 m.

By roof, after this change:

| Roof | Seed 1 | Seed 2 |
|---|---|---|
| One pitch | 14 buildings, 0.26 m | 14, 0.18 m |
| Profile | 18, 0.61 m | 15, 0.42 m |
| Parts | 3, 0.42 m | 5, 0.21 m |
| Approximate | 25, 0.72 m | 26, 0.96 m |

The stand-ins remain the largest error. On seed 1 their median rose (0.55 to 0.72 m) only
because a building whose parts lay further from the scan now gets a stand-in, from 1.92 m to
1.56 m.

## Summary of the runs

| Run | Built with IFC, clash-free | Roofed | Median abs. error | Within 0.5 m | Within 1 m |
|---|---|---|---|---|---|
| main at 8536d8b (#28) | 56 / 57 | 26 | 1.18 m | 23% | 46% |
| + profile roofs (#30) | 56 / 57 | 28 | 1.01 m | 27% | 48% |
| + storeys in the roof (#31) | 56 / 57 | 31 | 0.99 m | 33% | 51% |
| + declined gables (#32) | 57 / 57 | 33 | 0.84 m | 39% | 56% |
| + building parts (#38) | 57 / 57 | 35 | 0.76 m | 39% | 56% |
| + approximate roofs (#41) | 57 / 57 | 35 + 16 approximate | 0.68 m | 39% | 59% |
| + attic fallback (#42) | 57 / 57 | 35 + 19 approximate | 0.68 m | 39% | 65% |
| + storeys from the eave, sharp corners (#47–#50) | 60 / 60 | 36 + 21 approximate | 0.73 m (0.68 m on the 57) | 38% | 60% (65% on the 57) |
| + fitted stand-ins (#52) | 60 / 60 | 36 + 21 approximate | 0.44 m | 52% | 68% |
| + upper-level stand-ins (#56) | 60 / 60 | 36 + 24 approximate | 0.44 m | 52% | 68% |
| + steps read as one roof (#63) | **60 / 60** | 35 + 25 approximate | **0.44 m** (seed 2: 0.40 m) | **52%** (57%) | **68%** (73%) |

"Roofed" counts wings roofs too (one in the first three runs).

## Against OpenStreetMap

The usual open route to a 3D building is OpenStreetMap: tools such as OSM Buildings and
blender-osm extrude each footprint to its `height` tag, or to its levels × about 3 m. Run with
`--osm`, the same 60 buildings (main at 1dc78e7, after #52, seed 1) scored over the same laser
cells:

- **Coverage:** OSM maps 58 of the 60 buildings, but only 17 carry a height: 3 a `height` tag,
  14 `building:levels`. The other 41 can't be extruded from OSM at all. Tetragon models all 60.
- **On the 17 that OSM can model:**

  | Model | Median abs. error | 90th percentile | Within 0.5 m | Within 1 m |
  |---|---|---|---|---|
  | Tetragon (`--heights`) | **0.42 m** | **2.54 m** | **56%** | **68%** |
  | OSM extrusion | 5.16 m | 7.60 m | 1% | 2% |

The first run (main at cff3fd5, 57 buildings, before building parts and stand-in roofs) had
Tetragon at 1.90 m against OSM's 4.14 m on the 15 buildings with a height then. Most of those
were city blocks Tetragon didn't roof yet.

## Roofs the attic check dropped (#42)

The same 57 buildings. Where a fitted roof's eave stood too low for the storeys under it
(lean-tos, bays and trees along the edges pull the fit down), the roof was dropped. Now the
approximate stand-ins are tried first, closest to the scan first; the first whose eave the
storeys fit under (a storey height from it, the top floor 1.5 m below) stands in. A
GeoDanmark roof edge above the scanned ridge is taken for another building's record and
offers no eave.

- **Roofs:** 14 at one pitch, 18 with a profile, 3 in parts, 19 approximate, 3 none.
- **Native builds:** 57 of 57 built, all with IFC, all clash-free.
- **Within 1 m of the scan:** 65% of cells (was 59%); median 0.68 m and 90th percentile
  2.09 m unchanged. Three buildings came closer (3.79 m to 0.74 m, 1.26 m to 0.72 m, 0.51 m
  to 0.39 m), none moved away.

## Against the national digital twin

The Danish Agency for Climate Data (Klimadatastyrelsen, formerly SDFI) builds a national
digital twin whose LoD2 buildings come from the same sources by a similar method: GeoDanmark
footprints, with heights and roof shapes estimated from the elevation model. Its basic model
was planned for production in 2025. In October 2025 Dataforsyningen's page said a nationwide
launch awaits permanent operating funding, with a prototype area in its Labs. There is
nothing nationwide to score on the same buildings yet, and it makes city models, not BIM:
no storeys, walls or IFC.

Sources: [Denmark's National Digital Twin (EuroSDR, January 2025)](http://eurosdr.net/sites/default/files/images/inline/9-eurosdr_20250123_denmarksdigitaltwin.pdf),
[Dataforsyningen: Digital Tvilling](https://dataforsyningen.dk/labs/2265) (its October 2025 status, as search results quote it; the page answered 404 in December 2026).

## What "best" can and can't mean

This benchmark measures what share of real addresses become valid models, and how close their
massing is to the laser scan. Against the open route that exists for the same buildings
(OpenStreetMap extrusion), Tetragon models all 60 against OSM's 17, and where both can model
one, its median error is about a twelfth of OSM's (0.42 m against 5.16 m). It is not a comparison with commercial tools or with
hand modelling, which aren't run on the sample. Re-run it after changes to the address
pipeline; a change that lowers these numbers is a regression.
