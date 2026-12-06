# Modelling details

Openings, stairs, dormers, roof edges, rainwater, junctions, and reviewing a model against its
sources.

## Opening heads and balcony dimensions

`set_opening_head_heights(project_id, expected_revision, opening_ids, head_above_floor_mm, evidence)`
preserves each selected sill and adjusts opening height relative to its finished floor, accounting
for the host wall base. Selection is explicit: it does not infer alignment from an address or
photograph. The whole update validates frame/glazing clearance and wall fit before saving.
Glazed doors accept `transom_height_mm` (default 0) for modeled upper frames and glass; the
native `TransomHeight` property remains editable. The study uses 2300 mm heads and 300 mm
transoms as **design** values. Outward swing remains explicit with `swing: "out"`.

`create_balcony_detail_sheets(project_id, expected_revision, balcony_id, scale=20)` adds uniquely
numbered A3 plan/front/side sheets. `show_balcony_dimensions: true` also enables dimensions in
ordinary architectural plans and façades. In plans the width is dimensioned on the balcony's
front frame edge and the depth on a side edge, each 5 mm (paper) outside the balcony for any
cardinal rotation; earlier builds drew the width on the paper-bottom edge 10 mm away, which
landed against the wall for balconies projecting up the sheet. Width, projection, guard/frame height and front-rail
clear access dimensions regenerate from current native geometry; they are not frozen labels.
`show_rooms: false` suppresses room labels/washes on isolated details. Cardinal balcony rotations
are supported; oblique balconies require a separately designed true-length view. These sheets
do not resolve anchors, welds, loading or structural approval.

Floor slabs accept optional `openings` (closed polygon point lists, without repeating the first
point). Voids must lie strictly inside the slab and must not touch/overlap. They cut every layer
and survive native recomputation, mesh and IFC export. The example includes return stairs,
landings, guards, voids, fitted fixtures and loose furniture as ordinary editable native solids;
it is a design study, not a structural or accessibility certification.

An architectural floor plan can set `source_overlay` with `reference_id`, `pixel_origin`,
`model_origin_mm`, `crop_px: [left, top, right, bottom]` and `model_opacity` (0 for the scan alone).
The referenced PNG must be imported and calibrated in pixels using a known dimension. The build
checks its hash and workspace containment, then embeds it in the native sheet so reopening does
not depend on the source file's location. Source pixels retain their measured mapping to model
millimetres. Scanned ink remains raster; overlaid model geometry and annotations remain vector.

The optional review-booklet script combines matching render reports and native sheets without
rescaling technical pages or relabelling their scale:

```sh
uv run --with pymupdf python scripts/make_review_booklet.py BUILD_REPORT RENDER_REPORT [RENDER_REPORT ...] --output review.pdf
```

## Detailed study stairs

The presentation study's exterior stairs have six equal 150 mm rises, 280 mm goings and
900 mm clear tread width. Each step has two 30 mm timber boards with 2 mm eased edges,
a 4 mm drainage joint and a 25 mm nosing. Separate steel risers, tread bearings, 8 mm
stringers, foot plates, end plates and illustrative bolt heads are editable native solids.
The top nosing is flush with the 900 mm balcony deck and the 1100 mm stair guard connects
to the balcony guard. Internal timber stairs retain their 18 equal rises and gain nosings
and risers that finish at the tread underside. Balcony deck joists are modeled separately.

`tetragon.stair_details.balcony_stair_parts` generates ordinary sweep records for a straight
flight along local +Y, with configurable width, rise count, going and rotation. Its origin
is the first riser at the supplied terrain height in storey coordinates. Persist the returned
records through the existing building-change tools; it introduces no new project element kind.
Regenerate the assembly when its geometry changes. The study includes 1:20 stair-section and
1:2 tread-detail views. These are illustrative construction details, not engineered connections,
load calculations, fixing specifications or a regulatory compliance assessment.

## Roof by Footprint: Pick Walls

An outline roof's `eaves_mm` is its top at the outline, and `overhang_mm` runs every edge out
past it with mitred corners, the slopes going on down. Gable edges overhang as verges.

The workbench's Roof tool starts as Revit's Roof by Footprint does, with **Pick Walls** ticked:
1. Click the walls around the roof in order, then press Enter.
2. The roof's footprint lies on the walls' outer faces, every edge defining slope. It runs the
   Options Bar's **Overhang** past them.
3. Its underside meets the highest wall top at those faces.
4. As Revit offers on finishing, the picked walls are attached to the roof: each is capped by
   it (`cap_by`) and raised to reach it. Making an edge a gable afterwards (Defines Slope)
   turns its wall into a gable.

`placing.roof_by_walls` does the same for agents. Untick Pick Walls to draw a rectangle by two
corners and a width, with its eaves at the Options Bar's height.

## Rafter cut: Two Cut - Plumb eaves

A sloped roof's `rafter_cut` is Revit's Rafter Cut at its eaves:

- `plumb` (the default, left out of the file) cuts the slab plumb through its whole depth;
- `two_cut_plumb` cuts it plumb for `fascia_depth_mm` (20 by default) and then level back to
  the underside.

The level seat sits flat on a cornice or the wall head, and the fascia carries the gutter. The
cut applies to every eave of gable, hip, mono and outline roofs, profile roofs included. A
mono roof's high end and the gable verges keep their plumb cut. A flat roof has no rafter
cut. The workbench's Roof tool offers Rafter Cut in its Options Bar, Two Cut - Plumb first,
and Properties shows Rafter Cut and Fascia Depth under Construction.

A gutter hung on a roof's eave (the Gutter tool, or `placing.eave_gutter`) follows the cut:
- on a fascia, its back is against the fascia and its rim at the fascia's foot;
- under a plumb cut through the slab, a quarter of its width is tucked under the roof's edge.

Gutters hung on a roof follow it when its rafter cut, pitch or overhang changes.

## Dormers

A dormer (kvist) is an element of its own, `kind: "dormer"`, hosted on a roof. It builds its
front wall standing on the slope, two cheeks whose feet follow the slope and whose tops follow
its roof, its own roof running back into the slope and cut off where it meets it (the valleys),
an optional window centred in its front, and the opening it needs in the host roof. The roof
links to its dormers as a wall links to its windows, so moving, resizing or deleting a dormer
opens or closes the roof again, and changing the roof moves its dormers with it.

```json
{"kind": "dormer", "id": "k1", "storey": "loft", "host": "roof", "edge": 0,
 "offset_mm": 4200, "setback_mm": 600, "width_mm": 2000, "front_height_mm": 1500,
 "roof_type": "gable", "window": {"width_mm": 1200, "height_mm": 1100, "sill_mm": 250}}
```

- **Where:** `host` is a roof on the dormer's storey. `edge` is the eave it stands over: the
  roof's footprint edges are numbered anticlockwise, edge i from point i to point i + 1. A
  rectangular roof's footprint is (0, 0), (length, 0), (length, width), (0, width) in its own
  frame, before the overhang: edge 0 is the eave on the origin's side, 2 the one opposite, 1
  and 3 the ends. A gable roof's eaves are 0 and 2, a mono roof's 0, a hip roof's all four and
  an outline roof's every edge but its `gable_edges`. `offset_mm` runs along the edge from its
  start to the dormer's centre; `setback_mm` from the edge's line, in plan, to the front's outer
  face (negative stands it on the overhang).
- **Size:** `width_mm` over the cheeks' outer faces; `front_height_mm` from the front's foot,
  where its outer face meets the roof, to its eave (the underside of its roof at the front's
  corners); `wall_thickness_mm` for the front and cheeks.
- **Roof:** `roof_type` `gable` (ridge running back into the slope), `hip` (hipped at the
  front), `shed` (one slope falling to the front; it must be flatter than the host) or `flat`;
  `pitch_deg` (left out: 35, 15 for a shed, 0 for flat), `overhang_mm` at the front and sides,
  `roof_thickness_mm` normal to its slopes.
- **Window:** `window` takes a window's joinery (width, height, columns, rows, frame, sash,
  glazing bars...), centred in the front, its `sill_mm` above the front's foot. It is part of
  the dormer because a dormer's window is always centred in its front and moves with it; its
  checks are a Window's. Leave it out (`null`) for a closed front.
- **Finish:** `material` is the cladding of the front and cheeks (default zinc), `roof_material`
  the roof's; `display_color`, `roof_display_color` and the window's `display_color` are
  illustrative swatches for each part.

A dormer stands on one slope. The build works the slope out from the roof's own solid, so it
follows any roof Tetragon builds, and refuses a dormer that would cross a ridge or slope break,
a hip, valley or verge, or the eave, naming the dormer, its roof and what it crosses. Project
validation already refuses a dormer on a flat roof or a gable end, an offset past the edge, a
shed roof steeper than its host, and a window that does not fit or whose sill does not clear
the slope across the front. A wall that runs under a dormer can name it in `cap_by` with the
roof, and stops under the dormer's roof.

In the workbench, *Dormer* (Architecture › Build) places one with a click on a roof slope, its
front's middle at the click; the Options Bar takes its type, width, roof and window, and a
placement the build would refuse is refused at the click with the same reason.

In IFC a dormer is an `IfcElementAssembly` ("Dormer") of three `IfcWall`s (front and cheeks),
an `IfcRoof` and an `IfcWindow` filling an opening in the front; the assembly fills an
`IfcOpeningElement` in its host roof. Sections cut its walls and roof as they cut a roof, its
window as joinery; renders and presentation sheets colour each part by its own material.

## Fitted roof edges

`create_roof_edge_details(project_id, expected_revision, roof_id, wall_ids, projection_mm=180,
depth_mm=300, replace_existing=false)` fits four masonry closures and two outward stepped
cornices to the underside of a rectangular gable roof. The four exterior walls must enclose
its footprint, share a level head, and belong to its storey. Rotated footprints and reversed
wall paths are supported. Intersecting roof/wall levels, mismatched enclosures, and a cornice
beyond the roof overhang are rejected. Profiles rise outward and the top follows the roof slope. Both roof eaves edges are plumb (vertical in section); this is verified on native faces. Cornices and masonry closures receive solid section fill and hatching.

The `masonry-cornice` preset now also steps from 60 mm at its bottom to 180 mm at its top; previously serialized profiles remain unchanged.

These are explicit derived solids. **Regenerate after roof or wall changes**, using
`replace_existing=true` to replace their deterministic IDs. Other trims are not deleted;
remove any superseded independent cornices explicitly. This is geometry fitting, not a roof
bearing, weatherproofing or structural detail design. The presentation study includes a 1:5
section of the fitted gesims and masonry closure; the full assembly appears in section A-A.

## Source review and measured comparisons

- `inspect_source_evidence(project_id)` / `tetragon sources PROJECT` verifies reference hashes,
  lists calibration, separates retained BBR facts from modeled geometry, and reports which
  Skråfoto directions appear in the retained catalogue. Missing retained views do not prove
  that the provider lacks them.
- `measure_reference_distance(project_id, reference_id, measurement)` /
  `tetragon measure-reference PROJECT REFERENCE measurement.json` measures explicit points
  on a calibrated plan or an explicitly controlled planar photo. Page and coordinate units
  must match calibration. Optional `target: {kind: "element", id: "wall", parameter: "length_mm"}`
  compares with current model geometry; it never changes the model.
- `import_skraafoto_preview(project_id, expected_revision, catalogue_reference_id, item_id)`
  attaches a JPEG preview and hashed provenance through the documented Dataforsyningen
  thumbnail service. It accepts only official CDN image paths. **The live thumbnail endpoint
  returned HTTP 404 on 2026-11-16**; the adapter is fixture-tested, but live preview import is
  currently unavailable. Failed calls do not advance the project revision.

Example plan measurement:

```json
{"start":[453.25,817],"end":[606.5,817],"page":7,"unit":"pdf_point",
 "point_uncertainty":0.5,"scale_uncertainty_mm":50}
```

A photo requires `photo_plane` with four `corners` ordered top-left, top-right, bottom-right,
bottom-left, `width_mm`, `height_mm`, `coplanar: true`, and `evidence` explaining the controls.
This corrects perspective on that plane only. Point sensitivity is not a survey confidence
interval: lens distortion, control accuracy, relief and scale uncertainty remain separate.
Original image GSD cannot be applied to downsampled preview pixels. There is no automatic
image interpretation, OCR, camera calibration or photogrammetric reconstruction here.
Dataforsyningen map imagery supplies context; cadastral boundaries require separate evidence.

Summer renders can use `--tone-mapping neutral` (Khronos PBR Neutral, supported by the verified
Blender 5.2 runtime) to retain stronger sky and material colours. The default remains `agx`.
Use an appropriate HDRI, rotation and explicit exposure; this is illustrative lighting,
not a geolocated solar study. Rendering records the option in its immutable report.

## Wall sweeps and cornices along walls

The workbench's Sweep tool works as Revit's Wall Sweep does. Pick Walls is ticked at the start:
click the walls along the run in order and press Enter. The cornice or sweep runs on their
exterior faces at the Options Bar's height. That face is the right of each wall's start to
end, Tetragon's exterior side. The run turns where one face meets the next, mitred, and closes
where the last wall meets the first. The profile projects out from the faces: a profile's +x
lies left of its path, and the path keeps the walls on its right. Agents get the same path from
`placing.sweep_along_walls(walls, height_mm)`. Untick Pick Walls to click a path's points
instead.

## Gutter runs

A gutter run is Revit's Roof: Gutter along edges that meet: one gutter along a roof's
connected eaves. It runs round a hip or flat roof, along each of a gable's two eaves, and along
an outline roof's eave edges between its gables. Gables and verges break a run.

```json
{"kind": "gutter", "id": "gutter_1", "storey": "loft", "profile": [...],
 "path": [[-437.5, -437.5, 2317.2], [6437.5, -437.5, 2317.2], [6437.5, 4437.5, 2317.2],
          [-437.5, 4437.5, 2317.2], [-437.5, -437.5, 2317.2]],
 "gutter_eaves": ["low", "end", "high", "start"]}
```

- **Eaves.** `gutter_eaves` names the roof's eaves the run hangs along, one per path segment,
  in order. The names are `placing.roof_eaves`': `low`, `high`, `start` and `end` on a
  rectangular roof, and `edge<i>` on an outline roof. `placing.eave_runs(roof)` gives a roof's
  runs, and `placing.eave_run_gutters(roof, profile)` gives each one's `path` and
  `gutter_eaves`. Pass `names` to hang runs along some eaves only.
- **Hanging.** Each segment hangs where `eave_gutter` hangs a gutter on that eave. On a Two
  Cut - Plumb fascia its back is against the fascia. Under a plumb cut through the slab it is
  tucked a quarter of its width under the edge, with its rim at the cut's foot. There the
  drip falls into the trough and the rim stays clear of the slope (23 mm below it at 40°).
- **Corners.** A corner lies where the two eaves' gutter lines cross, and the profile is
  mitred there, at outer and inner corners alike. A run round the roof is closed: its last
  point is its first. FreeCAD builds it as one solid: each segment is cut by its corners' mitre
  planes and the segments are fused face to face. A segment too short for its profile to turn
  both corners is refused.
- **Stop-ends.** A plate 2 mm thick closes each free end of an open run. It spans the
  profile's convex hull (a half-round gutter's half disc) and lies inside the run's length.
- **Outlets.** `gutter_outlets` takes `{offset_mm, diameter_mm}` anywhere along a run. The
  offset is measured along the whole path from its start, and the outlet is centred across
  the profile's width. Each bore must lie along one segment, clear of the corners' mitres and
  the stop-ends (`tetragon.gutter_runs.outlet_places`).
- **Following the roof.** A run follows its roof, as Revit's gutters do, while its eaves still
  run on one from the next (and round, if it went round). Its outlets keep their distance from
  the nearer end of their segment. A run whose chain the roof breaks (a hip made a gable, an
  edge made a gable) stays where it was. Deleting the roof deletes its runs.
- **Hosting.** As with single gutters, nothing records the host: a run is the roof's while its
  path is where `eave_run_gutters` puts a run along those eaves.
- **Split Element.** Each part of a split run keeps the eaves of its segments and gets a
  stop-end at the cut. A closed run has no ends, so a split opens it into one run from the
  cut round to the cut.

A gutter without `gutter_eaves` reads, writes and builds as before: swept with rounded
transitions, open ends, and outlets only on a straight horizontal gutter.

The workbench's Gutter tool hangs a run with one click on any eave of it, previewing the run
under the cursor. With *Downpipes* (ticked as it starts) the click hangs it with its outlets
and downpipes, as `add_roof_rainwater` does for those eaves; clicking a run that has a gutter
hangs it again. After a roof edit moves a run, its downpipes stay where they were, and the
edit's message says so: click the eave again.

## A roof's rainwater

`add_roof_rainwater(project_id, expected_revision, roof_id, eaves=None, outlets=None,
family=None, downpipes=true, diameter_mm=90, wall_mm=2, terrain_mm=None, drain_mm=12000,
replace_existing=false)` (CLI `tetragon rainwater ID ROOF --revision N`;
`rainwater.roof_rainwater` in Python) hangs a roof's rainwater in one revision, so that it
connects. It hangs a gutter run along each run of the roof's eaves, or of `eaves` only, with
outlets and a hollow downpipe from each down the facade. `family` is the runs' gutter family
(the half-round 150 by default), and `downpipes=false` hangs the runs alone.

- **Outlets.** By default there is one per `drain_mm` of run (12 m), and at least one. An
  open run's first outlet goes at its start, the second at its end, and more at the corners
  between. A closed run's outlets go at corners spread evenly round it. Each bore is the
  pipe's diameter plus 1 mm, so the pipe passes through it 0.5 mm clear and rises to the
  gutter's floor. `outlets` gives a run's outlets instead: `{eave name: [offset_mm, ...]}`,
  where the offsets are measured along the run of that eave from its start.
- **Downpipes.** A pipe drops 100 mm under the gutter, then a 45° swan neck takes it to
  30 mm off the facade under its eave, and it runs down to `terrain_mm` (absolute local
  height) or to the foot of the walls. The facade is the walls facing out under the eave, in
  the plane of the highest of them. A pipe keeps its centre 150 mm in from the facade's ends
  (its corners), and runs along walls all the way down.
- **Clearance.** A pipe stays clear of every other element. It keeps 100 mm beyond its radius
  from doors and windows: from sill to head, across the wall and 300 mm in front of it, for
  frames, sills and hoods. It keeps 100 mm from balconies, including their railings, rods,
  brackets and screens. Walls, slabs, other roofs, sweeps and the pipes already placed are
  taken at their extents.
- **Moving or refusing.** A default outlet moves along its run in 50 mm steps to the first
  clear line near its place: in from an end, or along the segment after a corner and then
  back along the one before it, each to its middle. The result reports each outlet's offset,
  its pipe and how far an obstacle moved it. An outlet you give is never moved. Where no
  pipe can drop from it, it is refused with a message that names the run, what is in the
  way, and the nearest clear places on either side.
- **Ids and replacing.** The run ids are `<roof>_gutter_<first eave>` and the pipe ids
  `<run>_pipe_<n>`, both deterministic. The roof's gutters along those eaves (single or
  runs) and the pipes standing in their outlets are replaced only with `replace_existing`;
  the result lists what it removed. Gutters along the roof's other eaves stay. Fittings added by `connect_gutter_downpipes(add_fittings=true)` are not
  removed.

The pipes are not bound to the run: when the roof changes, its runs follow it, but the
pipes don't. Regenerate after changing the roof, the facades or the terrain. The routing
reads elements' extents, not their solids. It knows nothing of stairs, dormers or furniture
in front of a facade, and a band or cornice across the facade blocks a pipe rather than being
notched for it. Hydraulic sizing, falls and brackets are not designed.

## Gutters and downpipes

`connect_gutter_downpipes(project_id, expected_revision, gutter_id, offsets_mm, terrain_mm,
setback_mm=0, bend_drop_mm=300, diameter_mm=90, wall_mm=2, replace_existing=false)` cuts
outlets through a straight horizontal gutter and creates hollow pipes down to the supplied
**absolute local terrain elevation in mm**. Positive setback is left of the gutter path;
the offset uses two 45-degree bends after the initial vertical drop. Gutter/pipes use the
same storey, with absolute terrain converted to that storey's coordinates. Check clearances
against walls, roof and gesims for each route. The study has four 90 mm pipes with 2 mm walls,
255 mm offsets and local terrain 0.000; these are design values.

`profile_voids` adds enclosed voids to ordinary sweep profiles. `gutter_outlets` contains
`{offset_mm, diameter_mm}` clear bore definitions and is restricted to straight horizontal
gutters. Old files without these fields still load. Files using them require this version
of Tetragon. Existing outlet holes are retained during fitting; explicitly edit the gutter
record to remove superseded outlets. Replacing generated pipes is opt-in. No automatic
binding is created: regenerate after gutter or terrain changes.

This models connected geometry, not hydraulic sizing, gutter fall, brackets, sealant,
underground drainage or surveyed terrain. `--terrain-elevation-m 0` sets the illustrative
render ground to the same local level (CLI render units are metres). Without this option,
the prior automatic ground-level selection is retained; the ground mesh's top now reaches
that level instead of ending 20 mm below it.

## Wall joins

Each end of a wall says how it joins the walls it meets, as Revit's Wall Joins does:
`start_join` and `end_join` take `auto` (the default, left out of the file), `miter`,
`butt` or `none`.

- **Auto** mitres a corner of two walls of one role. At a corner of an exterior and an
  interior wall, the interior wall butts and the exterior runs through to the outside.
- **Miter** shares one plane through the corner, at any angle.
- **Butt** stops this wall at the other wall's face; the other runs through to the outside
  of the corner.
- **None** is Revit's Disallow Join: both walls end square at their end points.

A corner is two walls meeting end to end, out of line. Where an end meets the middle of
another wall (a T) or several walls, it ends square at its end point and the wall of higher
priority keeps the overlap: exterior over unspecified over interior, then the longer wall.
`butt` there makes this wall give way whatever the priorities. The project refuses ends that
contradict each other at a corner (both `butt`, or `miter` against `butt`) and `miter` where
no corner is. In the workbench, Modify › Geometry › Wall Joins sets a corner's join with a
click; Butt again swaps the wall that runs through, as Revit's Next does.

## Explicit junctions and repeatable QA

Walls, slabs, roofs and sweeps accept optional `trim_by: [element_id, ...]`.
The named solids own the shared volume; the receiving element is cut back to their
actual surfaces. FreeCAD stores live `TrimBy` links, so cutter edits recompute the
junction. Missing IDs, duplicate cutters and dependency cycles are rejected.
An empty list preserves previous geometry. Use this deliberately: a collision-free
model does not establish a sound bearing, waterproofing detail or fire separation.
Files using these new fields require this version of Tetragon.

A single glazed entrance door can use `arch_rise_mm` with a sufficiently tall
transom. Its outer frame, transom frame and glass have concentric circular heads.
Zero retains the rectangular family. Supplier identity and measured dimensions
still require evidence.

Read-only native audits do not restore Python proxies or regenerate drawings:

```sh
PYTHONPATH=src scripts/freecad-macos scripts/audit_build.py \
  /absolute/build-directory /new/path/audit.json \
  --scan-storey all --rooms --require-clear --checks /absolute/connection-checks.json
```

`--scan-storey all` tests every element pair, including adjacent storeys. Findings
above 1 mm³ remain visible for review. Explicit checks contain `pairs` with `a`,
`b`, `max_overlap_mm3` and optional `max_gap_mm`; `probes` with `id`, `targets`,
`points_mm` and `tolerance_mm`; or `coverage` with `id`, `source`, `targets`,
`axis`, `position_mm` and `max_uncovered_mm2`. Coverage compares the whole selected
planar face area against the target solids. It prevents a corner contact from
being mistaken for complete roof support. Select adjoining taller walls as targets
where they legitimately cover a lower wall's top. Never include the source itself.
Unlisted surfaces, unsampled gaps and construction adequacy remain unverified.

The audit checks persisted shape validity, positive volume, element inventory,
bounds and volumes against the immutable build report, and records source hashes.
A failed explicit connection check returns a nonzero exit code. A scan's
`requires_review` status is not a pass, even when the scan completed successfully.

For sales composition without repeating native hidden-line projection:

```sh
PYTHONPATH=src scripts/freecad-macos scripts/export_sales_views.py \
  /absolute/build-report.json /new/path/sales-views --saved-vectors --keep-scales
```

This retains the saved sheets' geometry and scales, checks retained SVG subtrees
and balcony dimensions, hides interior door swings and records each source SVG
hash. Reopening native files and visually reviewing the final PDFs are separate
checks. Saved vectors do not prove that a previously failed projection now works.


Façade and room QA: `fit_facade_band` fits an existing straight horizontal cornice
to the explicit left/right face of a host wall using its actual thickness. It
preserves the profile, span and elevation and records the derivation. Refit after
host edits; verify actual contacts and intersections separately. It does not infer
exterior orientation or attachment design.

Build reports now include `room_audit`; `inspect_room_boundaries` returns it with
the build revision and current/stale status. `scripts/audit_build.py --rooms`
independently recomputes it. Room proposals use uncut joined wall envelopes at
floor +1,000 mm, closing openings and including shafts. They are model enclosure
areas, not surveyed or statutory net areas. Crossed walls, missing boundary area,
shared enclosures and open boundaries require review. Ambiguous regions and holes
receive no automatic replacement. Apply reviewed proposals through the existing
revision-controlled room batch, then rebuild.

`--require-clear` makes requested scan/room findings fail the audit process. Without
it, scan findings remain advisory for compatibility; failed explicit connection
checks still always fail. A green gate only covers the requested checks.

Render UVs preserve metres on diagonal walls and pitched surfaces. Render reports
hash the exact copied Blender worker used for the image; that worker is retained
beside the render. Material appearance and context remain illustrative.

`propose_closed_stair_flight` returns editable closed timber stair components
without changing the project. It preserves full tread bearing under the next
18 mm riser and provides side stringers. Supply the lower support beneath the
first riser, an upper landing, and explicit `trim_by` links to adjoining slabs;
review headroom, then apply the proposal through `apply_building_changes`.
Dimensions and connections remain design assumptions, not structural approval.

Native connection checks also accept `components`, for example
`{"id":"floor-continuity","elements":["floor"],"max_components":1,"tolerance_mm":0.01}`.
This detects disconnected floor islands while allowing touching material layers.
It reports every component with its element/solid index and volume. It does not
remove small solids automatically: legitimate separate parts need explicit review.
Connectivity is not bearing; use planar `coverage` checks for full riser support.

Native CAD styling and presentation sheets use the render mesh's solid material
roles. Zinc and slate keep their material appearance across roof, wall and sweep
primitives. Frame swatches do not recolour glass, external sills, timber decking
or white iBOND. Unspecified native materials retain their existing kind defaults.
These are illustrative material swatches, not calibrated surface colours.
A glass material that also says `frosted` (matteret glas, e.g. a privacy screen:
"Frosted laminated safety glass privacy screen (indbliksskærm)") is its own role:
renders show rough, light, translucent glass, and drawings an opaque light panel
(#e4e9e8) that hides what stands behind it. Clear glass screens stay see-through.

For a simple sales pack, use `scripts/make_sales_booklet.py --simple` with the
usual build, view and render inputs. It creates 16:9 pages containing only renders,
floorplans and facades, with small case details and no cover or construction
sections. Drawing vectors retain their declared physical scale. Export the view
pack with `scripts/export_sales_views.py --light-plans` for white wall cuts and
fine grey hatching. Red separation lines and balcony dimensions are retained.
Existing booklet and export defaults remain available.

Sales material that must not read as measured drawings uses two flags. Export the views with
`scripts/export_sales_views.py --approximate-only`: it drops levels and every dimension
annotation that is not `approximate` ("Ca."), keeps room names but omits their "≈ m²" areas
(the drawing field `show_room_areas`, default `true`), and records `approximate_only` in the
pack manifest. Then build the booklet with `scripts/make_sales_booklet.py --visual-only`: it refuses
a pack exported without that flag, prints "Visualisering · ikke opmålt" in place of the
"1:NNN" scale in the page footers, and records `visual_only` in the sidecar. The drawing
vectors keep their physical scale; only the printed scale and the exact values are withheld.

`stair_details.closed_winder_parts` accepts ordered inner/outer riser lines and
returns editable tread and riser slabs. It retains the full bearing strip beneath
each following riser. Supply real landing geometry and check the resulting model
with the native connection audit. A traced outline alone does not establish a
usable walking line, adequate headroom or a compliant escape stair.

For an actual roof plan, set an architectural plan drawing's `plan_mode` to
`"roof"`. It projects the model from above, including lower roof extensions,
instead of cutting through attic walls. Existing drawings default to `"cut"`.
Roof plans omit floor interiors and door swings; cadastral lines remain limited
to site drawings. Balconies from other storeys are omitted; roof-level balconies
remain visible. Lower roof extensions still appear. The same saved vectors feed
the simple sales PDF.

Generated balcony dimensions use the `Ca.` prefix while their values remain
derived from live geometry. Manual dimension annotations can opt in with
`approximate: true`; old annotations default to `false`. Regenerate native sheets
or export views without `--saved-vectors` to apply current drawing rules to an
older build. Saved-vector export deliberately preserves the issued drawing.
Floorplans also project exposed supporting-wall ledges behind balconies where
the wall below is wider. These are clipped from existing masonry faces; empty
space and unsupported balcony edges are never filled to imply contact.

`balcony_documentation.attachment_checks(project, hosts)` generates native
rear-face coverage and zero-overlap checks from explicit balcony-to-wall IDs.
Use the supporting facade at frame height, which may be the wall below at a
storey thickness transition. Checking only the nearest distance can miss a
largely unsupported frame. Passing geometry checks does not design anchorage.
