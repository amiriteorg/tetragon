# Changelog

Notable changes, newest first. Tetragon follows semantic versioning while it is below 1.0:
a minor version may change behaviour, and the project file format stays readable by later
versions.

## 0.10.0 (2026-12-30)

### Drawings

- **3D views have a sun.** Sunlit and shaded faces, cast shadows, and lines where surfaces fold or
  end, so white railings and joinery show on white paper. Thin parts keep their own colour. The
  view of the example apartment block takes 16 s instead of 38. A balcony drawn by itself has no
  shadow on the ground, as it doesn't stand on it.
- **`direction: -1` turns a 3D view round** to the building's other side. It was accepted and
  ignored before, so a stored 3D view that has it is drawn from the other side now.
- **A plan keeps every wall under a hipped or canted roof.** FreeCAD could drop walls from the cut
  without an error, and the plan was drawn without them.
- **Timber cladding is drawn as upright boards and render as a plain face.** Both used to be drawn
  as brick unless the material said exactly "rendered".
- **A section's overall dimensions measure what it shows.** They took in a wing or a ridge behind
  the viewer and ended in the air.
- **A section of a detail with no exterior wall shows no earth**, as it can't know where the ground
  is. The band of earth stops above the title block.
- The footer of a sheet without a date or a revision has no lone dot.

### Small and cheap language models over MCP

`scripts/benchmark_models.py` measures how well a model works the tools
([docs/model-benchmark.md](docs/model-benchmark.md)); these came from reading its failed runs.

- **Errors say how to do it right.** Below its message, a refused call's text lists what the
  record's kind takes, the ids that do exist (the nearest first), the current revision, or how far
  apart two walls' ends are. The structured `code`, `message`, `hint` and `details` are as before.
- **`apply_building_changes` describes the common kinds in its own description**: what a wall,
  window, door, slab and roof need, which way they are measured, and their defaults. Clients that
  show their model tools but not resources never saw the schemas.
- **"200 mm taller" and "in the middle".** `set_element_parameters` takes `change_by`, an amount
  added to each element's own value. A window's or door's `offset_mm` may be `"center"`, there and
  in `apply_building_changes`; the project stores the number.
- **`add_room` without walls or an outline** takes the inside of the whole storey, where its walls
  make one ring. `wall_ids` may be in any order. An outline that runs through walls comes back
  with a `warning`.
- **`add_room` and `add_roof_over_walls` are in the `core` toolset.** They work the corners out
  from the walls, which small models got wrong by hand. Both are still in the full set.
- **Counts in words.** `get_elements` ends with `found` ("10 windows, 1 door"), a storey in
  `inspect_project`'s summary lists its elements by kind, and an edit's summary has `by_kind`.
- **A dry run says it saved nothing**, in a `note` before the preview.
- **Shorter tool list and results.** Schemas leave out the titles generated from names and define
  the plan point once, and results are JSON on one line. Both mean the same as before.
- **`bbr_units.to_check` names the floor to check twice**: "Floor 1: flats may be merged. BBR has 1
  unit there, but 2 each on floors 2, 3. Check whether floor 1's dividing wall still stands". With
  the other floors named last, most small models told the reader to check those.
- **Two more quality notes:** walls drawn twice in the same place, and rooms whose outline runs
  through walls.

## 0.9.0 (2026-12-28)

### Cloud storage

- **Dropbox, Google Drive, S3 and Nextcloud** as places to fetch references from and send work to
  (`tetragon cloud add|test|ls|pull|push`, the MCP tools `cloud_list_remotes`, `cloud_browse`,
  `cloud_pull_reference` and `cloud_push_project`, and Studio's *Cloud storage…*).
- **A push sends finished work only:** the build the project points to, or its newest finished
  package. `revision` in the result is the revision of what was sent, and `warnings` says when the
  model has moved on since.
- **Large files and long folders.** Google Drive files over 5 MB and Dropbox files over 4 MB go in
  an upload session, with an expired token renewed on the way. Listings give a cursor for the files
  past the limit, and Studio has *Show more*.
- **AWS S3 needs its region** (`--region eu-north-1`); it can be left out with `--endpoint`, as for
  Cloudflare R2.
- **Clear failures.** A dropped connection is reported as a cloud error, and a saved remote that
  can't be used is listed with its `problem`.

### Municipal drawings and regional building inventory

- **Regional BBR/DAR building inventory (`tetragon.inventory`).** Added the versioned
  `greater-copenhagen-1850-1970` preset (17 whole Greater Copenhagen municipalities), pinned
  UTC snapshot reads on `DanishData._graphql`, raw-code filtering before display translation
  (`byg021BygningensAnvendelse = 140`, `1850 <= byg026Opfoerelsesaar <= 1970`,
  `byg054AntalEtager >= 3`, verified status allowlist failing closed on unrecognised codes),
  distinct building counting before entrance joins with disagreement flags, workspace-local
  resumable SQLite storage, and UTF-8 CSV + stdlib OOXML XLSX exports with frozen headers,
  auto-filters, text-formatted identifiers and formula escaping (`tetragon inventory sync|status|export`).
  An interrupted run is resumed with `--run-id` alone. A run is only complete when every
  municipality had buildings, and search and status read the newest complete run of the largest
  area.
- **Local municipal archive catalogue, intake, page review and calibration (`tetragon.archives`).**
  Added trusted local municipal access policy (`0101` København, `0147` Frederiksberg,
  `0185` Tårnby, `0155` Dragør and manual fallback for all other municipalities), SQLite
  property/case/document/acquisition/building-link provenance preserving multiple case links
  for identical hashes, constrained secret-free network-disabled PDF validation and Danish
  drawing page classification, traceable page derivatives with parent-hash invalidation and
  two-span scale residual checks, synthetic-tested FilArkiv and WebLager adapters, and an
  authorised durable batch queue (`tetragon archive plan|open|intake|review|pages|attach|coverage`).
- **Archive PDFs as they really come.** PDF 1.5 files with compressed objects are accepted, text
  and page sizes come from poppler when it is installed, and "ikke godkendt" no longer counts as
  approved or "Revideret" as a revision.
- **A review that finishes.** Page classes are saved before any preview is drawn, large sheets are
  drawn at a resolution that fits, and one page that can't be drawn costs only its own preview.
  24 scanned A1 sheets take about 10 seconds.
- **Withdrawn means withdrawn.** A withdrawn or expired document can't be attached by page or
  calibrated either, and the local policy's `retention` and `derivative_processing` are followed.
  A crop of a rotated page maps back to the right place on the sheet.
- **A download queue that keeps going.** A dropped connection or a stopped process no longer
  blocks a portal, resumed jobs get new attempts, `min_delay_s` is kept, and two documents that
  share a version number are both downloaded.
- **MCP and Studio integration.** Added bounded local read/write MCP tools (`inventory_status`,
  `inventory_search`, `archive_candidates`, `archive_pages`, `archive_attach`) with output
  schemas and no browser launch or arbitrary URL/path inputs, plus Site and Sources Studio panels
  backed by background CLI jobs (`docs/municipal-archives.md`).

### Registered units and party lines from BBR

- **The units BBR has now (`tetragon.bbr_units`).** `site` and `outline-project` read the
  building's dwellings and shops, floors, stairwells and doors, and keep them with the project
  (`bbr-units.json`). `to_check` compares each stairwell floor by floor and names likely
  mergers, subdivisions and shops, to hold against older drawings; Studio's Site page lists
  them. `inspect` warns where the model's interior party walls and BBR's units disagree.
- **Provisional party lines.** `outline-project --party-lines` (`party_lines` over MCP) walls in
  party lines by the units' registered areas, square to the entrance facade, for a building
  with one plain wing. Corner blocks, floors whose areas don't add up or that miss a
  stairwell's flat, stairwells behind one door and doors without a side get none, and
  `party_lines_left_out` says why. Off by default.
- **Party walls on the standard plans.** Interior party walls get their red dash-dot line on
  `standard-views` plans, labelled along the wall, only while the wall stands in that phase.

### Reliability with real addresses

- A rejected Dataforsyningen key no longer stops `site` or `outline-project`: the map and
  aerial photos are left out with a warning. Studio's Site page shows it above the map, and
  shows the orthophoto when only that arrives.
- Street View accepts businesses' panorama IDs, which hold a full stop.
- "Generated layout failed its check" now names the elements and what is wrong with them.

### Security, reliability and speed

- **Files and keys stay where they belong.** Builds, renders and videos are only read and written
  inside the workspace, the helper processes never see the API keys, and errors don't repeat a key
  that was part of an address.
- **A failed package keeps the last good one.** Proposal packages are put together beside the old
  one and swapped in when they are complete.
- **Faster Blender scenes.** Hedges, grass and leaves are laid 6-12 times faster, and the
  automatic exposure needs a quarter fewer test renders.
- **Drawing and model fixes.** Floors falling to several drains keep every drain, attached walls
  get their height before they are checked, schedules measure curved walls along the curve, and IFC
  files leave out voids and masses.

### Architectural presentation

- Keep glass guards and canopies clear of simulated rooms. Preserve satin aluminium,
  stainless steel and plaster finishes on architectural details.
- Respect grouped and rotated notes during label checks. Sales booklets report plan
  text and dimension tick conflicts at print scale. Use `--strict-plan-labels` to stop export.

### Modelling

- **The Frederiksberg railing's street detail.** `upper_flat_mm` puts a second flat, of the
  top rail's size, that far under it, and `corner_posts_only` keeps the posts to each run's
  ends and corners, the round balusters running between, as the railings on Copenhagen's
  streets are built. Both are left out at their defaults, so
  other railings build as before.

- **Stacked walls, as Revit's.** `Wall.stack` lists the wall's parts one above another
  (`StackedPart`): each its own height (the top one takes the rest), thickness, `offset_mm` of
  its centre line (+ inward), material, colour and layers, e.g. a brick plinth standing proud
  under a rendered wall. Each part is built as its band of the wall (tetragon.stacked_walls,
  freecad_native.stacked_shape): corners mitre as the wall's do, carried out to the part's
  faces; doors, windows, wall openings and reveals cut each part they reach. Plans cut the
  part at their height, and the render and coloured elevations take each part's material and
  colour. The material takeoff lists each part's materials over the part's own area, less
  the doors and windows over its height. A door or window stands in the part at its middle
  height (stacked_walls.part_host): its frame, head arch and sill on that part's own faces,
  and each part's holes cut through its own band.

- **Attach Base, as Revit's Attach Top/Base.** A wall stands on a floor, roof or sweep
  (`Wall.base_by`): everything below its top surface is cut away, so a wall on a sloped floor
  or across a lower roof follows it, and attaching lowers its base to reach it, its top kept.
  `attach_walls` takes `end` "top" (as before) or "base", the CLI `attach-walls --base`, and
  the workbench's Attach Top/Base a Base box on the Options Bar. Before, only tops attached,
  though the parity table said both.

- **A concrete balcony's slab colour.** `slab_color` (a hex colour, concrete balconies only)
  colours the slab in renders, e.g. a thin precast slab a darker grey than the render's concrete;
  the railing keeps `display_color`. Left out, nothing changes.
- **Balcony deck warnings come with their fix.** Each `balcony_deck_level` warning gives
  `fix`: the balcony's `base_mm` that sets its deck 25 mm under the door's threshold, the step
  every balcony door on the saved cases has, ready for `set_element_parameters`.
- **Short wall ends come with their fix.** Each `short_end` warning gives `fix`: the
  `modify_elements` Trim/Extend that extends the wall onto the face it stops short of, keeping
  its far end. On a multi-wing block the 25 fixes, applied one at a time, each validated and
  left no short ends.
- **Rainwater that doesn't connect.** `lint_project` has a `rainwater` check, warning where a
  roof with gutters has an eave without one (`eave_without_gutter`), a gutter run has no outlet
  (`gutter_without_outlet`; a hand-drawn run's pieces and stop-ends, meeting end to end,
  count as one run), an outlet has no downpipe (`outlet_without_downpipe`), or a downpipe
  crosses a door's or window's opening or a balcony (`downpipe_in_the_way`, the pipe against
  the element, not roof_rainwater's routing margin). Rainwater hung by `add_roof_rainwater`
  passes. On the saved projects it finds three dormer gutters with no outlet and pipes
  running down window columns.
- **Balcony decks at their doors' thresholds.** `lint_project`'s openings check warns
  (`balcony_deck_level`) where a balcony's deck stands above the threshold of the door that
  opens onto it (rain runs in, an outward leaf catches) or more than 200 mm below it (a step
  higher than a riser). A door's deck is the one in front of it, on the wall's exterior side,
  nearest its threshold within a metre, so the balconies stacked below in plan don't count.
  Every door and balcony on the saved cases passes (25 mm steps).
- **Door lines on the window transoms.** `lint_project`'s openings check warns
  (`door_line_off_transom`) where a glazed door's transom or a horizontal glazing bar misses
  the nearest window transom on its facade (same storey, wall facing the same way) by more than
  10 mm but less than 150 mm. Each warning gives the fix ready for `set_element_parameters`: the
  door's `transom_height_mm`, or its `glazing_bars` with that bar moved. On the saved cases it
  finds 11–27 mm misses from rounded row ratios, and every fix clears them.
- **Wall ends that stop short.** The layout check (`check_building_layout`, `lint_project`'s
  `layout_short_end`) now warns where any wall's end stops within 500 mm of another wall it
  points at, naming that wall and the gap to its face, as when a partition stops 130 mm short of
  a party wall or a run of wall leaves a gap. An end inside another wall's footprint meets it,
  and so does one at a corner's face where two walls join; walls at other heights (a gable on a
  wall, a rail above it) and curved walls are left out. An interior partition's end that stops
  short is reported as short instead of free. Warnings only: nothing that built is refused.
- **Railings turn at landings.** Place on Stair gave each run its own railing per side, stopping
  at every landing. Now each side runs on round a flat landing: down onto the landing's top,
  along its edge on the stringers' line, the way round that keeps off the runs (round an L's
  or U's outside, straight on past a straight landing), and up onto the next run over the
  going before its first riser, so a side is one railing from bottom to top. At an L-stair's
  inner corner each run keeps its own railing, meeting as at a newel; the first run's inner
  side, which used to be left out there, now ends at its last riser. Winder turns, sketched
  stairs and spirals are unchanged. Railings already placed stay as they were.
- **V Corner Mullions.** `corner_mullion: "v"` on both grids puts a leg square to each wall
  across its end, the mullion width thick, the two meeting in a V on the inside; each wall's
  panels meet its leg's side. `corner_mullion_mm` sets the legs' length from the inner joint.
- **L and Trapezoid Corner Mullions.** Curtain walls meeting at an angle with
  `corner_mullion: "l"` on both grids share an L, its legs running along each wall and the
  panels meeting their ends; with `"trapezoid"`, a mullion whose sides stand square to each
  wall, the panels meeting them. `corner_mullion_mm` sets an L's leg, a trapezoid's centre
  width or a quad post's side; left out, the larger wall thickness sets it.
- **Curtain walls meet at corners.** Two curtain walls meeting at an angle made the build refuse
  them, their edge mullions crossing; they now meet as an L, one keeping its edge mullion and
  the other stopping at its face. With Revit's Quad Corner Mullion (`corner_mullion: "quad"` on
  both grids) a square post the walls' thickness across stands on the corner instead.
- **A drum's facets are picked by a click by its side.** Curtain System, Curtain Panel and Door
  Panel take the facet of a revolution's upright curved side nearest the click, at its angle
  round the axis; a selected facet draws as its own edge.
- **Curtain systems round a drum.** Curtain System by Face on a revolution's upright curved side
  (`add_curtain_system` with faces `round`) lays it in flat facets, each within 25 mm of the
  curve (`round:0` onwards, anticlockwise from the axis's east), each a bay or more with its
  rows; their bays take Solid, Empty and door panels as flat faces' do.
- **Curtain walls embed in basic walls** (Revit's Automatically Embed). A curtain wall drawn
  along a straight basic wall, parallel and within their half thicknesses of its line, cuts its
  opening through it over its span and height. The build refused the pair before, as walls
  overlapping.
- **By Face openings in a Roof by Extrusion.** `cut_roof_opening` and Opening › By Face cut one
  square to the slope under the opening: a void prism along the slope's normal through the
  piece of the roof's top over the plan outline, as Revit's Opening by Face cuts.
- **Circular mullions** (Revit's mullion type). A curtain wall's grid takes
  `mullion_profile: "circular"`: each mullion a round bar `mullion_width_mm` across, up or
  along its grid line; a door panel's frame stays rectangular.
- **Floors by face in a revolution.** Mass Floors in a revolution (`add_by_face` element
  `floor`) put a floor at each level it spans, its boundary the circle of its profile's widest
  radius at that height, faceted with its corners on the circle and its edges within 25 mm of
  it; Update to Face remakes them.
- **Walls by face on a drum.** Wall by Face on a revolution's upright curved side (`add_by_face`
  with faces `round`) makes two curved walls, each a half circle, their exteriors facing out
  and their Location Line on the face; Update to Face remakes them when the drum changes.
- **Swept Blend** (Revit's). A sweep takes `profile_end`, its profile at the path's end with as
  many corners as its start profile, and blends from one to the other along a single straight
  segment: a tapering coping, a widening plinth, a hopper's run.
- **Edit Group** (Revit's, Modify › Create). It takes the selected model group instance into
  edit mode: a click picks one of its members instead of the whole instance, to change it;
  Update Group finishes, updating the other instances, and ends the mode.
- **The workbench's Update Group updates again.** After #413 kept members' ids, it read a sync
  that removed nothing as a group without other instances, and refused it. It now saves the
  same edit as `sync_model_group` (`edits.group_updated`).
- **Update Group keeps the members' ids.** Syncing a model group rebuilt every other
  instance's members as copies with new ids, which took their tags, dimensions and other
  annotations with them. Each member is now rebuilt in place under its own id, matched by kind
  and place (a door or window by its host and offset); only a member added to the source gets
  a new id, and only one taken out of it goes.
- **Curtain Grid in elevations.** In a section, elevation or 3D view, Curtain Grid places a
  vertical or horizontal grid line (the Options Bar's Line) where the click meets the curtain
  wall, or with Remove takes the nearest away.
- **Curtain Grid** (Revit's, Architecture › Build). A click along a curtain wall in plan places
  a vertical grid line there, its mullion and panels following; with the Options Bar's
  Remove, a click takes away the grid line nearest it (`placing.curtain_grid_line`, which
  places horizontal lines too). The wall's grid becomes one of lines placed by hand.
- **Curtain wall layouts** (Revit's curtain type Layout). A curtain wall's grid takes
  `u_layout` and `v_layout`: Maximum Spacing (as before), Fixed Distance (bays of the spacing
  from the start or base, the remainder last) or Fixed Number (`u_number`, `v_number` equal
  bays).
- **Curtain Panel and Door Panel pick the bay you click on any grid.** They took a wall's bays
  as equal parts of it, so on a grid of lines placed by hand a click could change the bay
  beside it; they now pick, and Door Panel highlights, the bay between the wall's own grid
  lines.
- **Curtain grid lines placed by hand** (Revit's Curtain Grid on a type whose Layout is
  None). A curtain wall's grid takes `u_lines_mm` and `v_lines_mm`, the distances of its grid
  lines from its start and base; its bays, rows, mullions, panels and door panels follow
  them instead of equal spacing. A curtain system's grid stays spaced.
- **Roof plans mark a Roof by Extrusion's slopes.** Its planar slopes get Revit's slope arrow
  and pitch, as other roofs' do.
- **Vertical openings in a Roof by Extrusion.** Opening › Vertical and `cut_roof_opening` cut
  one through it: a void over the outline, through its whole height, that it is cut by
  (`remove=n` takes it away again). By Face openings still take roofs only.
- **Sketched stairs with landings** (Revit's stair by sketch). Riser lines sketched with a
  gap much deeper than the going, or a turn, make several runs with a flat landing between
  each two. A landing is the rectangle from one run's last riser line to the next run's first
  (a turn's square, a U stair's half landing), or an outline given to `sketched_stair`. Plans,
  railings and builds follow each run.
- **A click on a model group selects the group** (Revit). A click on a grouped element
  selects its whole group instance, and Tab over it offers the instance, then the element on
  its own, which then stays alone so it can be edited before Update Group.
- **A dimension's Label** (Revit's Label, in Properties): a dimension of two references can be
  labelled with a parameter's name, and views and sheets then draw it as "width_mm = 3000". A
  label is a parameter's name, and a dimension string has none.
- **Labelled dimensions in a family's sketch** (Revit's Label). Create Profile Family's window
  takes dimensions labelled with a parameter's name along with the sketch's detail lines, as
  does `form_family_from_view` (`dimension_ids`). Each labelled dimension becomes that
  parameter and the reference planes at its ends: an EQ pair when it is symmetric about the
  insertion point, otherwise a plane at its far end. A form, blend or revolve family saved
  from the sketch is then parametric, and a dialog (or `height_from`) can make its height a
  parameter.
- **Parametric revolutions.** `parametrize_form_family` makes a revolution family parametric:
  its profile's points lock to planes across `r` (a radius from the axis) and `z` (a height
  above the base), so a finial or a dome can have its radius and heights as dimensions.
- **Parametric heights.** `parametrize_form_family` takes `height_from`, the dimension that sets
  a parametric form's height (Revit's Height parameter), so a type, a placement or an instance
  edit can change the height as other dimensions change the outline.
- **Parametric blends.** `parametrize_form_family` makes a blend family parametric too: its
  top's corners lock to reference planes as its base's do (`sketch_top`), so a plinth or a
  stepped base can have a top width and depth of its own.
- **Parametric form families** (Revit's Family Editor: sketch lines locked to labelled
  reference planes). `parametrize_form_family` gives an extrusion form family `dimensions`
  ({name: mm}, such as `width_mm` and `depth_mm`) and reference `planes` (each across x or y at
  a factor of one dimension plus an offset; no expression is evaluated). Each sketch corner
  lying on a plane locks to it, and the rest keep their millimetres. The outline is derived
  whenever the form is validated, so other dimensions reshape it: a type that extends the
  family, dimensions given at placement (merged with the type's), or an edit of an instance's
  `dimensions`. A placed instance keeps its `placement` (point and turn), so it is reshaped
  where it stands.

### Rendering

- **Painted steel stays painted under a galvanised finish.** `metal_finish: "galvanised"`
  made every piece of steel in the render galvanised, so a scheme with lacquered railings
  on one side and galvanised ones on the other (concrete street balconies beside steel
  courtyard ones) could not be shown. Steel whose element material names a paint coat
  (powder-coated, lacquered, painted, also *lakeret* and *malet*) now keeps the powder-coat
  material, tinted by its display colour; bare steel still goes galvanised. The render mesh
  marks such solids `"finish": "coated"` (an optional field). An element already described as
  powder-coated in a galvanised render now renders painted, as its material says.
- **Crowds add up to their density.** Each crowd's figures were rounded on their own, so
  `street_life: "auto"`'s pavement stretches (about 58 m² each, under one figure apiece) all
  took one: a street got about 1.7 passers-by per 100 m² for its 1.2, and `street_density` 2
  laid no more than 1. The fractions now carry from crowd to crowd (on the test block, 15 and
  15 people became 9 and 18 for the 8.8 and 17.7 asked).
- **How busy the street is.** `street_density` scales `street_life: "auto"`'s moving cars,
  cyclists and passers-by (0.1 to 3 times; parked cars and fixtures unchanged), for a quiet
  evening street or a busy shopping street. It is refused with the default `"fixtures"`,
  which lays none of them.
- **Interior views** (`view: "interior"` with `room`). The camera stands at eye height at the
  room's back, a quarter off to one side where two walls have windows, and looks level at its
  widest windows through a 20 mm lens (`tetragon.interiors`). Those windows open to the sky:
  no illustrative room box behind them, and a Cycles light portal over each. Interior views may
  sample up to 1024. Walls render by their own material on the room side; finish them with
  Paint for plaster inside.

### Views

- **Technical elevations draw only what faces the viewer.** Elements the elevation's depth
  buffer sees nowhere (its floors, partitions and the walls and windows behind the facade,
  with window glass taken as opaque, as Revit draws it) are left out of the hidden-line
  pass. On a perimeter block's courtyard elevation it had let 143 of the street side's
  windows and doors show through, over the facade's walls; a ray test from the courtyard finds
  each of them behind the building. The pass also runs on about half its elements there,
  faster.

- **Elevations' depth buffer, 4-5x faster.** The technical elevation's line hierarchy (and a
  coloured one's profile lines) rasterised each of a facade's 60 000 triangles in its own numpy
  pass; they now go through in batches by size, the same buffer cell for cell. On a
  five-storey block's four elevations it took 1.2-1.8 s each, now 0.3-0.4 s.

- **Profile lines on coloured elevations, when asked.** `presentation.profile_lines` (off by
  default) draws the building's outline at 0.35 mm and a ground line at 0.5 mm over a coloured
  elevation's faces, as Revit's and ISO 128's profile lines, from the technical elevation's
  silhouette (tetragon.elevation_ink). Off, an elevation keeps one weight for every edge.

- **Balcony widths in columns stack where their columns overlap.** With
  `balcony_dimension_layout: "column"`, every column's Ca. width stood in one row under the
  facade, so a balcony in front of another (their columns overlapping on paper) printed over
  it ("Ca. Ca. 2200" on a courtyard elevation). A column that overlaps another, its line or its
  label, takes the next row, 6 mm lower, as Revit stacks dimension strings.

- **Party-wall labels keep off dimension values too.** A party line listed before a
  dimension had its label placed before the value was drawn: on a plan with courtyard
  balconies, the label at the wall head printed over the balcony's upright "Ca. 1300" and its
  door. Party lines are now placed after the rest of a drawing, clear of the values drawn by
  then as of the room tags. On a five-storey block with courtyard balconies the label
  collisions went from 4 (one per upper floor) to 0.

- **Party-wall labels keep off room tags.** A party line's label stood at its first point
  whatever was there, often on a room's name or area. In a plan it now goes there if that's
  clear of the room tags, else to the middle of a segment or another corner of its line, and
  stays at its first point where nothing is clear. On a multi-wing block rebuilt from main it took these
  overlaps from 14 to 5.
- **A callout's head keeps off the marks.** A callout's head went off its region's top right
  corner whatever stood there, so its name could print over a door's mark. It now goes there
  if that's clear of the door and window marks and room tags already drawn, else off another
  corner (or further out from one), else where it covers least. The showcase's plans now have
  no labels printing over each other.
- **A stair's UP and DN keep off the room tag.** A stairwell's name and area stood where its
  stair's UP or DN went first, before the first riser, and printed over it. The label now keeps
  off room tags as it keeps off the stair's lines: tried before the start as before, else just
  past the tag, back along the walk line from its far edge. On the showcase plans it took the
  room-tag clashes from three to none.
- **Short chain segments' values clear their neighbours.** A segment of a plan's dimension
  chain too short for its value (a 300 mm pier between windows at 1:100) had the value pushed
  past its end, onto the next window's value. It is now centred on its segment and raised a row
  out of the chain, a second row where the segment before was raised too, so the values read
  staggered and none prints over another.
- **Party-wall labels print once where they crowd.** Party lines a metre or two apart (a stair
  hall's walls, each house's) each said "Party-wall line" at their first point, a label 14.6 mm
  long 10 mm from the next at 1:100, printing over each other. A party line's label that would
  overlap one already drawn with the same text is left out; every line is still drawn, and a
  label of its own text (a parcel's, "Brandmur 7") is kept.
- **Plan chains dimension what the plan cuts.** A window below a plan's cut (a cellar window
  under the ground floor's, in a wall starting below the floor) shows as wall there, but the
  wall's dimension chain still took its edges: the short segments it made pushed their values
  onto their neighbours', where a tight ground-floor plan printed a 400 under a 1000. Openings whose head
  is below the cut are left out of the chain; windows above it (drawn overhead) stay in.
- **Labels printing over each other.** `lint_project`'s build check reads the latest build's
  sheets and warns (`label_collisions`), one warning per sheet, where two labels overlap by more
  than 0.3 mm: each label's box estimated from its text, font size and anchor, turned with it.
  On the saved cases' builds it finds dimension values printed on one spot (a 400 hidden under
  a 1000's white halo) and party-wall labels stacked on each other.
- **A rotated plan's live view turns as its sheet does.** The workbench's camera turns about z
  by the plan's rotation, so a street along the model's y axis reads along the bottom live
  too. Its crop region, measured in the turned frame, isn't applied live.

### Workbench

- Studio's Project page fits a narrow dock again: its buttons stand in two rows, and the folder
  button has a name. At the usual 400 px width the Drawings button and the revision badges were
  cut off. The Profiles page no longer runs 12 px past its edge.
- **Structure › Edit… in Type Properties.** A wall's layers and a stacked wall's parts, read
  only there before, open Studio's editor in a dialog (Edit Assembly, Edit Stacked Wall) from
  an Edit… button that counts them; OK saves them on every wall of the type, as Revit does.

- **A stacked wall's parts in Studio's form.** The Build-up section edits `Wall.stack` in
  rows, the top part first as Revit lists them, under Material, Height (Variable for the part
  taking the rest), Thickness and Offset headings, with Add part (a Variable part on top) and
  remove; a part's layers and colour are kept. Before, the stack was raw JSON.

- **Icons in tetragon.sh's glacier.** What a command makes was drawn in the logo blue; the
  ribbon, its menus and FreeCAD's own menus and toolbars now draw it in the site's glacier:
  `#a9d6e5` on a dark ribbon, a deeper `#3d7f96` on a light one, so it keeps 3:1 against
  it (3.8:1; the pale glacier would be 1.3:1). The icons are unchanged: the workbench tints
  their accent as it draws them.
- **Keynote Legend no longer looks like Legend.** Both drew a framed list with blue squares.
  Keynote Legend now draws the keynote tags it lists, a box with a dash as on Element and User
  Keynote, each followed by its text.
- **Curtain System keeps its grid when greyed out.** Its icon drew black mullions over blue
  glass, and a disabled button draws both in one grey, leaving a plain box like Model
  In-Place's. The glass is now four panes with the mullions as gaps between them.
- **Spiral Full-Step looks like a spiral stair.** The stair Draw panel's Spiral Full-Step icon
  was a circle with four spokes in one quarter, read as a wheel or a clock. It now draws a
  spiral run in plan: treads in blue fanning round three quarters of a turn between the inner
  and outer edges.

### Brand

- **tetragon.sh's icons in ice and glacier.** The site showed copies of the ribbon icons from
  before the 09.12 redraw, black and blue on panes of frosted ice. They are today's icons
  now, drawn as the dark ribbon draws them, on panes of the site's glass. The roadmap's 0.9
  lists what has been merged for it since 0.8.0.
- **Sheets carry the new mark, drawn flat for print.** Presentation sheet frames and the sales
  booklet's default wordmark had the old white L shapes on blue and a blue TETRAGON. They now
  carry the stepped pyramid drawn flat: its tops and sides in pale greys on a rounded graphite
  square (`tetragon.brand`, shared by both), and a graphite TETRAGON. Sheets stay vector. The
  default sheet accent colour is unchanged.

### Development

- **Authoring helpers for case scripts.** `tetragon.authoring` gives a build script its
  evidence records (`evidence`) and its hashed references (`reference_records`: copied into the
  project once, again only when the source changes), as models.Evidence and models.Reference
  take them; `geometry2d.offset_ring` takes one distance per edge, e.g. an outline brought in
  to each wall's centre line. Every case script carried its own copy of these.


- **The pre-push gate leaves the repository alone.** Git exports the repository it pushes
  from to its hooks (`GIT_DIR`, `GIT_INDEX_FILE`). Under the new pre-push gate,
  `test_case_tools`' `git init` and `git add` on a repository of their own reached the real
  one instead. It re-initialised the shared repository as bare, which broke the main checkout,
  and put the test's files in the worktree's index. The hook now unsets git's hook variables
  before the gate, and the tests start without them (`tests/conftest.py`).

- **A trial reading of a Revit 2024 file** (`docs/revit-support.md`), held to Revit's own IFC export.
  Tetragon doesn't open Revit files yet.

### MCP

- **The height model's part reads return typed results, and are tested whole.**
  `tower_from_dhm` (top, seed, bands down to the roof, ground and height, the bands in
  millimetres with a project), `courtyard_from_dhm` (the courtyards open to the ground) and
  `wing_roofs_from_dhm` (each wing's heights and roof) advertise output schemas, each called
  over MCP against a tower-and-courtyard block in the test router: 56 of the 58 read-only tools.
  Left: the profile generator list (keyed by generator) and `instantiate_family` (a record of
  whichever kind).

- **The site reads return typed results.** `site_overview` (the address, BBR facts, maps,
  outlines and Skråfoto choices), `photos_of_element` (the face's bearing and map point and its
  photos), `site_planning` (local plans, framework areas and provenance) and
  `building_heights` (ground, eave, ridge, roof top, pitch, roof form and suggestion, party
  edges, profile and grids; the roof heights null where the scan finds no roof) advertise
  output schemas: 53 of the 58 read-only tools. Left: the three DHM part tools, the profile
  generator list (keyed by generator) and `instantiate_family` (a record of whichever kind).

- **The Google and Skråfoto view tools return typed results.** `geocode_address` (its
  matches, with EPSG:25832 coordinates inside Denmark, and provenance), `view_street_view`
  (the cached view, its panorama, camera, distance, heading and pitch, source and terms) and
  `view_skraafoto` (the cached crop, its direction, time and window) advertise output schemas:
  49 of the 58 read-only tools. The 9 left are the height model's and the site registries'
  answers, which vary with what they find, the profile generator list (keyed by generator) and
  `instantiate_family` (a record of whichever kind).
- **The image tools return typed results.** `preview_image` (the preview written, its size
  and the original's) and `compare_render_to_photo` (both images' metrics, their deltas and
  diagnostics, the contact image or null) advertise output schemas: 46 of the 58 read-only
  tools. The 12 left fetch from outside services (the height model, Skråfoto, Street View,
  geocoding, the planning registry) or return what varies with their input.
- **`align_door_lines`.** Moves each glazed door's transom and horizontal glazing bars that
  just miss the window transoms on its facade (lint's `door_line_off_transom`, 10-150 mm off)
  onto them, in one revision: the transom first, then the bars against the glass it leaves.
  `door_ids` limits it to some doors; `dry_run` says what it would move, saving nothing; it
  is refused where nothing is off. On a multi-storey block it moved 74 lines and left none.
- **The planning, reference and proposal tools return typed results.** `plan_render_shots`
  (its shots by name, facades, cover and warnings), `check_render_look`,
  `measure_reference_distance` (the distance, its comparison and evidence, geometry unchanged),
  `trace_plan_points` and `propose_closed_stair_flight` advertise output schemas: 44 of the
  58 read-only tools. The rest fetch from outside services or return what varies with their
  input.
- **The lookup tools return typed results.** `find_elements_at`, `convert_coordinates`,
  `get_family`, `get_job` and `graphical_schedule` advertise output schemas naming the
  fields they always return (the elements found with their count, the converted points and
  the origin used, the family's parameters, lineage, children and usage, the job's status,
  stages and result, the schedule's sheets): 39 of the 58 read-only tools. The rest fetch
  from outside services or return what varies with their input.
- **The site fetches preview with `dry_run` too.** `bind_site_address`,
  `collect_site_context` and `import_skraafoto_preview` still fetch from the registers and
  Skråfoto, then say what would change (the site) or be attached (each file's name, size,
  hash and whether the project has it already), writing nothing. Every one of the 100
  project- and library-writing tools now previews.
- **Family saves preview with `dry_run`.** `save_family`, `save_family_from_element`,
  `profile_family_from_view`, `form_family_from_view`, `parametrize_form_family` and
  `restore_family_revision` take `dry_run=true`: the library's checks (parent, lineage,
  revision) and what would be saved, its revision and the families that would be pinned
  to it, with nothing written. So do `import_reference` (the file checked and hashed, the
  reference it would add, nothing copied) and `calibrate_reference`. 97 of the 100 project- and
  library-writing tools now preview; the three left fetch from outside services.
- **The registry and Skråfoto searches return typed results.** `search_addresses`,
  `fetch_building_record` and `search_skraafoto` advertise output schemas: a page of
  records, `has_more`, the cursor where there is one, and provenance. So does `site_parcels`
  (its parcels, the address's own, provenance and attribution): 34 of the 58 read-only tools.
- **Eight more read tools return typed results.** `list_views`, `get_keynote_table`,
  `list_model_groups`, `list_detail_groups`, `list_detail_families`,
  `get_element_relations`, `diff_revisions` and `list_render_looks` advertise an output
  schema and return structured content beside their text, which is unchanged. So do
  `get_building_schedule`, `get_opening_schedule`, `lint_project`, `list_jobs`,
  `inspect_source_evidence`, `check_building_layout`, `list_families` and
  `get_family_schema`, and `check_family_instance`, `generate_sweep_profile`,
  `find_repeated_elements`, `get_family_usage` and `inspect_room_boundaries`: 30 of the 58
  read-only tools now do.
- **Every write says what it changed.** The changes a write or a dry run reports left out
  eight of the project's collections: trees, plantings, view templates, view filters,
  model lines, scope boxes, keynotes and detail families. A scope box added read as no
  change. They are reported now, keynotes by their key, and a test keeps every list of the
  project tracked.
- **Scope boxes, drawing annotations, family instances and facade bands preview with
  `dry_run`.** `set_scope_box`, `apply_drawing_annotations`, `place_family_instances` and
  `fit_facade_band` take `dry_run=true`, as do `link_family_instances`,
  `create_view_sheets`, `create_balcony_detail_sheets` and `create_roof_edge_details`. Of the
  server's 100 project-writing tools, 11 still take no preview: the family library tools and
  imports and site context. `detail_family` and `restore_revision` preview too.
- **Model lines, keynotes, view filters and templates preview with `dry_run`.**
  `add_model_line`, `remove_model_lines`, `set_keynote_table`, `set_view_filter` and
  `set_view_template` take `dry_run=true`, the new line's, filter's or template's id beside the
  preview.
- **Revisions, design options, the site and opening heights preview with `dry_run`.**
  `set_revisions`, `set_site_landscape`, `set_opening_sill_heights`,
  `set_opening_head_heights`, `set_option_set`, `set_design_option`, `make_primary_option`,
  `accept_primary_option` and `delete_design_option` take `dry_run=true`, through a service
  helper that validates the changed project and reports what would change without saving it.
- **Views, sheets and levels preview with `dry_run`.** `create_view`, `edit_view`,
  `apply_view_template`, `set_view_graphics`, `create_sheet`, `place_view_on_sheet`,
  `place_schedule_on_sheet`, `place_legend_on_sheet`, `add_level` and `tag_all_in_view` take
  `dry_run=true`: the batch's preview with the ids they would make, saving nothing.
- **Facade details preview with `dry_run`.** `add_window_hoods`, `add_entrance_portals`,
  `add_roof_furniture` and `add_roof_rainwater` take `dry_run=true` too; the portals' and
  rainwater's previews carry their clear zones, runs and removals.
- **Modelling tools preview with `dry_run`.** `add_roof_over_walls`, `add_dormers`,
  `add_sweep_along_walls`, `attach_walls`, `set_wall_join`, `set_phase` and `demolish` take
  `dry_run=true` and say what they would change, saving nothing, as the other edit tools
  do. 56 of the server's 100 project-writing tools had no preview; these are its modelling
  core.
- **`add_room`.** Revit's Room over MCP: its outline the inside faces of the walls around
  it, picked in order either way round (each centre line moved half the wall's thickness
  into the room), or a given outline, with its name and Number.
- **`add_ceiling`.** Revit's Ceiling over MCP: in a room (its outline at the walls' faces,
  as Automatic Ceiling finds it), by Pick Walls or a sketched outline, with another
  ceiling's type (`like_id`) and its height above the level.
- **`add_floor`.** Revit's Floor over MCP: by Pick Walls (the walls around it in order, its
  corners where their centre lines meet) or a sketched outline, its top at the level, another
  floor's type with `like_id` and its own thickness with `thickness_mm`. Before, an agent
  worked the corners out itself and sent the record through `apply_building_changes`.
- **`add_curtain_wall`.** Revit's Curtain Wall drawn as a chain over MCP: a curtain wall on
  each leg of a polyline (closed or open) on a level, the grid's spacing, mullions and corner
  mullion given, the legs sharing their ends so their corners meet on one edge mullion or the
  corner mullion named. Before, a curtain wall came only through `apply_building_changes` with
  the whole record.
- **One field of a curtain grid.** `set_element_parameters` takes dotted fields, setting one
  field of a nested record and keeping the rest: `{"curtain.corner_mullion": "quad"}` on
  curtain walls. An element without that record is refused, naming it.
- **`add_annotation` labels a dimension as Properties does.** Text on a dimension of two
  points is its Label, a parameter's name drawn "width_mm = 3000"; other text, or a label on
  a dimension string, is refused instead of drawn.
- **`add_stair`** (modelling toolset): Revit's Stair drawn as the workbench draws one, by its
  runs (start and picks, winders for quarter turns), by sketch (riser lines split into runs
  at their landings, or runs and landing outlines) or spiral, with railings on both sides of
  each run unless `railings=false`. Stairs no longer need a raw record through
  `apply_building_changes`.
- **A package of a build you already have.** `create_proposal_package` (and
  `Tetragon.package`) takes `build_id`. It packages that build instead of building the model
  again, when the build is of the current revision and design and has FreeCAD, IFC and, with
  drawings, PDF. A build that falls short is refused, with what to build. `standard_views`
  adds a project's standard views on their own, so the build can carry them.
- **A job finishing as it is polled reads done, not interrupted.** `get_job` read a running
  record and then found the job gone from the running set: it had finished in between, and
  the poll said "interrupted". About one run in ten of the pipeline's job test failed so. The
  record is now read again before a job is called interrupted. A job left running by a server
  that stopped still reads as interrupted.

## 0.8.0 (2026-12-12)

### Brand

- **Graphite and glass.** Tetragon's mark is now a stepped pyramid of clear glass. The app
  icon sets it on a rounded square of graphite, a little lighter at the top, and so do the
  favicon and the home-screen icon. The workbench's own icon in FreeCAD is the glass alone
  (`freecad/Tetragon/icons/Tetragon.svg`, a PNG inside the SVG, which Qt draws).
  tetragon.sh is restyled to match:
  - a graded graphite page;
  - liquid-glass surfaces for the floating bar, the render's caption, the tiles, the keys
    and the install line;
  - silver headings and ice-white type, with a pale glacier tint for links and focus.

  The mark appears once on the page, in the bar.

  Renders and drawings are shown as before. Sheet frames keep the earlier vector mark for
  now.

### Rendering

- **Photo-matched renders say where the model stands on the photo.** `render_from_photo`
  reported only a luma difference, which mixes light with geometry. Its result now has
  `edges`. These are the shift that lays the render's edges best on the Skråfoto oblique's,
  in pixels and in metres at the building (`shift_m`), and how far its edges then lie from
  the photo's (`median_m`, `p90_m`, `matched_share`). The render is turned by the photo's
  roll first, and so is `photo-overlay.jpg`, which had laid the level render over a rolled
  photo. On the Rådhus's east oblique the model stands 0.46 m off, its edges 0.9 m (median)
  from the photo's. The `audit_against_photos` prompt now reads them for each side.
- **Walking coats move with the legs.** A long coat followed the thighs only from the
  seat down, a third of the way 2 cm below it, and its middle went half with each thigh:
  in a stride the front of the leading thigh showed through it at the hip (up to 13 mm)
  and, down the middle, the leading thigh's inner side (up to 69 mm), as trouser-coloured
  ovals and slits. It now follows them from the iliac crest down. In front its middle
  drapes from the leading thigh, behind from the trailing one, and an untucked shirt
  under it goes with it. Rays through 64 walking coats, mid-thigh to waist, found a leg,
  shirt or trouser seat through 21 of them; they find none now. The crowd's people are the same as before for
  the same seed.
- **Noses shade.** A passer-by's nose was one vertex of the head's cage, which the render's
  smoothing took down to 26-32 mm in front of the cheeks: in side light the face read
  flat. The tip and the ring above it now stand further out (the bridge between the eyes
  as before, clear of sunglasses), 30-38 mm once smoothed, as an adult's does, and the nose
  casts its shadow. The crowd's people are the same as before for the same seed.
- **Hairlines rise at the temples.** A passer-by's hairline swept down from the middle of
  the forehead to the temples, 5-12 mm lower there on a short cut, and ended in a few
  millimetres of fade: up close it read as a helmet's rim. It now rises a little at the
  temples (1-7 mm above the middle) before the sideburns come down, and fades from skin to
  hair over three rings instead of two. The crowd's people are the same as before for the
  same seed.
- **Coats and skirts hang clear of the thighs.** A coat or skirt hanging past the crotch
  was drawn in to the body's section there (47 mm narrower each side on a man), so the
  thighs showed through it at the hips: trousers as dark ovals on a coat, bare legs through
  a skirt. A ray cast through 80 smoothed figures found it on 79 of them. Such a garment now
  keeps the seat's girth from the seat down, with 6 mm more room from the crotch to the
  seat. The same rays find a leg through 6 of 80, mostly a stride crossing near a hem. The
  crowd's people are the same as before for the same seed.
- **Passers-by have faces up close.** A face was its head's control cage, 18 columns
  round, smoothed at render: from 5 to 10 m the eyes were two dark beads 85 mm apart, the
  lips a red smudge, with no mouth and faint brows. The skin shader now draws each face from
  the head's own frame (a "Face" UV map on the crowd's mesh, `FACE_FEATURES`): eyes with a
  sclera, an iris and a pupil, glossy and without subsurface, under a lash line and a lid's
  crease; brows arched over them, darker over fair skin than in fair hair; lips and the
  line between them; nostrils. The eyes stand 63-72 mm apart, as an adult's do, the
  eyeballs behind the lids and the sunglasses with them. Render time on a street of nine
  passers-by at 8 m was within the shared machine's noise (84-136 s before, 113-128 s
  after). The crowd's people are the same as before for the same seed.
- **Sunglasses on both eyes.** A passer-by's sunglasses were two lenses about 37 x 25 mm,
  set outward of the eyes and shrunk further by the render's smoothing: from the street one
  read as a patch over an eye. They are now about 50 x 35 mm each, centred on the eyes,
  deep enough to keep their size smoothed, the bridge and arms at their edges.
- **Passers-by keep their hair on top.** A figure's hair cap stopped short of the crown and
  was closed by one face, which the render's smoothing sank into the head: every figure
  showed a bald spot on top (a ray down onto the crown met scalp on all 160 of a seeded
  crowd). The cap now runs up to the crown; the same rays meet hair, or a hat, on every
  one. The crowd's people are the same as before for the same seed.
- **Neighbours are real buildings in photoreal renders** (the default; `context_style`
  "plain" keeps the massing). Within `context_detail_m` (90 m) of the subject each neighbour
  gets, seeded by its id: red or yellow brick in a block bond or light or dark lime render,
  each building its own shade, weathered in the shader (soot, streaks, a splash zone);
  street walls told from yard walls (rays from each wall: a yard is walled in by its own
  block) with shopfronts, fascias and shop doors or a house's windows and a panelled door
  under a fanlight, over a dark plinth; holed windows with reveals, frames, stone sills and
  brick-on-end or moulded lintels; belt courses; a corbelled brick cornice with dentils or a
  moulded render one; karnapper and balconies on some walls, never on a party wall; zinc
  gutters and downpipes; clay tile or slate roofs in real courses with ridge and hip tiles,
  dormers and skylights clear of the hips, chimneys and a zinc flat top. A bay GeoDanmark
  registers as a building of its own (before, a strip standing proud of its parent)
  is built as its parent's karnap from the first floor, and the wall behind it is dressed.
  Neighbours further out stay massing with painted windows, under the real roofs.
  `ContextBuilding.hints` (`ContextHints`: material, colour, storeys, shop ground floor,
  bays, roof) steer a building; a `wall_color` without hints picks the kind and tints it a
  fifth of the way. `tetragon.context_massing.facade_from_bbr` maps BBR's ydervæg code onto
  a material. Renders of looks pinned before this change show the new neighbours unless
  they set `context_style: "plain"`. Illustrative, not surveyed.

### Removed

- **`connect_gutter_downpipes`, `add_roof_furniture`'s gutter and `add_facade_mouldings`**,
  deprecated in the previous release (the owner's call, 2026-12-11). The server no longer
  lists or accepts them. Use `add_roof_rainwater` for gutters and downpipes, and
  `generate_sweep_profile` with `add_sweep_along_walls` for mouldings.
  `add_roof_furniture` keeps its skylights and firewalls. Projects that used the removed
  tools keep what they made: their gutters, pipes and mouldings are ordinary elements in the
  file.

### MCP

- **Form families: Revit's loadable Generic Model.** `save_family_from_element` on an in-place
  form keeps its shape (outline, a blend's top, a revolution's axis and profile, height)
  about the middle of its outline, its insertion point; `place_family_instances` places an
  instance `at` a point, turned by `rotation_deg`, its shape moved there, or with its own
  outline as before. (Before, a form family kept none of its outline, and a blend's top or a
  revolution's axis stayed where the original stood.)
- **`tower_from_dhm` by address**: with `dar_id` it seeds from the highest cell inside that
  building's outline, where a large building's tower can stand far from its middle. Measured
  on Copenhagen towers against their published heights:

  | Tower | Measured | Published |
  |---|---|---|
  | Rådhus | 102.8 m | 105.6 m |
  | Christiansborg (Prins Jørgens Gård 11) | 97.4 m | 106 m |
  | Grundtvig's Church | 48.65 m (ground 31.3, its hill 31) | 49 m |
  | Vor Frue Kirke | 62.9 m | 58–60 m |

  The thin tips of spires and crowns fall under the scan's 0.4 m cells, so tall spired towers
  read a few metres short.
- **A slim `apply_building_changes` schema** (the owner's call, 2026-12-11): its
  `elements`, `drawings` and `sheets` are advertised as plain objects, so the tool takes 10 KB
  of the tool list where it took 123 KB. The core toolset went from 173 KB to 72 KB, and the
  whole list to 289 KB. Each element kind's schema is at `tetragon://schema/element/{kind}`,
  and views' and sheets' are in `tetragon://schema/project-v1`. The tool still validates every
  record as the project's: a bad one is refused with `validation_error`, its location under
  its parameter (`elements`, 0, ...). Valid calls are unchanged. Clients that generated calls
  from the full advertised schema read the resources instead.
- **Measured parts from the laser scan** (`docs/quality-and-speed.md` Accuracy 1, the MCP
  audit's P3): `tower_from_dhm` reads a tower from Danmarks Højdemodel. It starts at the
  highest cell near a point and gives the top, the height over the terrain, and the plan band
  by band (centre, length, width, angle, area) down to the roof round it. `courtyard_from_dhm`
  reads the open courtyards inside a building's outline. Both convert to the project's model
  millimetres when given its id. On the Rådhus the tower measured 102.8 m (published 105.6 m;
  the spire's tip is thinner than a cell), its shaft centred within 0.5 m of the model's, and
  the open courtyard 46 × 43 m. `wing_roofs_from_dhm` measures each wing's roof on its own
  footprint (model millimetres or map metres): ground, eave, ridge, pitch, roof form and fit,
  as `building_heights` measures a building. Edges a wing shares with another wing or a
  neighbour count as party walls, not eaves.
- **One command from an address to a package** (the MCP audit's P3): `run_address_to_package`
  (and the job kind `address_to_package`) runs the route in docs/agents.md as one background
  job. The stages are outline with heights, site reference, build (fcstd and mesh), clash
  audit, one preview render per look (gates read, guardrails refusing), and package. Each stage
  is timed, and the result lists what is estimated. A failed render is recorded and the run
  goes on; a failed stage ends it, and `continue_existing` runs the rest. `tetragon call` now
  waits for a job it starts: before, the command ended and its job with it.
  With an aerial look and no radius given, the site reference reaches 300 m: at the default
  55 m an aerial sees the pale studio ground past the photo. On Rådhuspladsen 1 it ran in
  279 s, with 0 clashes, and both renders passed every gate.
- **Every MCP tool from the command line** (the MCP audit's C8): `tetragon call TOOL
  '{json}'` (or `-` for stdin) runs any MCP tool through the server itself, with its validation
  and errors (exit 1, `{error, code, hint, details}` on stderr). `tetragon tools` lists the tools
  by toolset, with their titles and whether they read, write or can destroy. The CLI's own
  commands are unchanged.
- **Typed parameters** (the MCP audit's C7, its additive part): the rows of
  `set_revisions` (id, and the number, date, description and issued to set) and of
  `set_option_set` (id and name), and `fit_facade_band`'s side (`left` or `right`), now
  advertise their fields. A revision changed in part keeps its other fields, as before. A row
  with an unknown field is refused as the call arrives, where before the project refused it on
  saving.
- **Background jobs** (the MCP audit's C4): `start_job(kind, project_id, arguments)` runs a
  build, audit, render, render_preset, package or site reference in the background and returns
  at once. `get_job` reads its status, stages and times, then its result, or its error as a
  tool would give it. `list_jobs` lists jobs newest first, and `cancel_job` stops one (a
  queued job at once, a running one at its next stage). Arguments are checked when the job
  starts. Jobs are kept under `<workspace>/.jobs`, and two run at a time. A job left running
  by a stopped server reads `interrupted`. The synchronous tools are unchanged.
- **Structured results** for the core tools (the MCP audit's C1): `tetragon_status`,
  `inspect_project`, `get_elements`, `list_schedules`, `get_schedule`, `list_revisions`,
  `build_project`, `audit_build_geometry`, `get_audit_findings`, `render_project` and
  `create_proposal_package` advertise an output schema (`tetragon.mcp_results`) and return
  their result as structured content as well as text. The text is unchanged. Each schema
  requires only the fields its tool always returns and allows the rest.
- **Overlapping tools point to the newer one** (the MCP audit's C6, documentation only):
  `connect_gutter_downpipes` and `add_roof_furniture`'s gutter name `add_roof_rainwater`, and
  `add_facade_mouldings` names `generate_sweep_profile` with `add_sweep_along_walls`, in the
  first sentence of their descriptions. The older tools work as before; whether to deprecate
  them is the owner's call.
- **Toolsets**: `TETRAGON_MCP_TOOLSETS=site,render` (comma-separated) registers only those
  groups of tools and core, for clients that cap their tool count and agents doing narrow work
  (the MCP audit's C5). The groups are `core`, `site`, `sources`, `families`, `modelling`,
  `detail`, `drawings`, `render` and `options`. Every tool is in one; the README now lists the
  tools by them. Unset, or `all`, registers every tool, as before. An unknown name stops the
  server. A workflow prompt is offered only when every toolset it names tools from is loaded.
- **Workflow prompts**: six MCP prompts, each a checklist of the tools to call in order and
  what not to do (the MCP audit's C3): `refine_facade_from_photos`, `classical_detailing`,
  `drawing_set`, `photoreal_render`, `package_for_handover` and `audit_against_photos`. They
  carry the working rules (openings read wall by wall from photos of several years, no invented
  context, settings within a look's guardrails, the photo comparison before delivery).
- **Resources and completions**: read-only MCP resources for the workspace's projects, a
  project's summary, one element's record, one element kind's schema (a few KB, where the
  project's is about 80) and the render looks and presets; and argument completion of
  `project_id`, `element_id` (within the project given) and `kind` (the MCP audit's C2).
- **photos_of_element**: the Skråfoto obliques that see a straight wall's exterior face (or a
  door's or window's in it), most squarely first and the newest first among those looking the
  same way, each cropped on its middle; a photo's direction is where it looks, so a "north"
  photo sees south-facing walls. The MCP audit's last P1 item (B9).
- **modify_elements: radial Array and Trim/Extend Multiple**: two more of Revit's Modify
  operations over MCP, worked as the workbench's tools work them: `array_radial` (ids, degrees,
  number, centre, last: a full turn spaces the members round it) and `trim_extend` (walls, each
  with its keep point, trimmed or extended to a boundary given as a line or as an element's line
  near a point, as Align's reference). Every Modify tool on the ribbon now has its MCP
  operation.
- **Photoreal render packs over MCP & CLI**: six new MCP tools (`list_render_looks`,
  `plan_render_shots`, `render_preset`, `check_render_look`, `render_series`, `render_timelapse`)
  backed by `tetragon.render_tools` (`QUALITY_PRESETS`: `preview`, `final`, `hero`; `plan_shots`
  with 12 m neighbour-wall and low-glazing cover warnings without starting Blender;
  `render_with_preset`), plus CLI commands `tetragon shots` and `tetragon render-look`. Fixed
  `render_project`'s stale docstring so it documents only real `RenderOptions` fields.
- **Twilight interior calibration & Koschmieder aerial haze**: lit room interiors now smoothly
  attenuate emission below `+2°` sun elevation (`twilight_interior_scale`, also updated per shot
  in `render_series`), eliminating blue-hour highlight clipping under auto-exposure while keeping
  daylight unchanged. Added `RenderOptions.visibility_km` (0.5–80 km, also in `SERIES_FIELDS`)
  with physically based exponential transmittance `T = exp(-3.912 * Z / (visibility_km * 1000))`
  and sky-matched horizon airlight (`haze_airlight_rgb`) across daylight, golden hour, overcast
  and twilight, keeping legacy `aerial_haze` backward-compatible.
- **Pre-build linting, geometric queries, audit paging, view-space annotations, and visual
  comparison**: eight new P1 MCP tools and a CLI twin.
  - `lint_project` (CLI: `tetragon lint ID`): fast pure-Python pre-build health check combining
    layout issues, quality/evidence summaries, per-wall opening checks, custom family revision
    drift, empty composed sheets and unannotated views, latest build freshness, and clashes from
    the latest geometry audit on disk.
  - `find_elements_at`, `get_element_relations` and `convert_coordinates`: spatial hit-testing
    around a local plan point (all element kinds plus rooms), full host/hosted/wall-join/cap/trim
    relation inspection, and bidirectional local mm ↔ EPSG:25832 map metre (+ DVR90) conversion.
  - `get_audit_findings`: reads the latest (or named build's) geometry audit JSON on disk and
    paginates past the 50-finding cap with `severity`, `category`, `cursor` and `limit`.
  - `add_annotation`: view-space annotation helper wrapping `placing.note`, `dimension`,
    `spot_elevation`, `detail_line`, `region` (`filled_region`/`masking_region`) and
    `revision_cloud` with `points_in="view"|"model"`, `dry_run` and `response="summary"`.
  - `preview_image` and `compare_render_to_photo`: cached downscaled JPEG previews for renders,
    built drawings (including PDF rasterisation via `pdftoppm`/`sips`) or contained project
    images, plus Rec. 709 tonal/colourfulness render-vs-photo comparison, actionable lighting
    diagnostics, and side-by-side contact PNGs.
- **Views, sheets and levels over MCP**: six tools built on the workbench's own view and sheet
  code. `list_views` lists a project's views (with kind, scale, sheet and crop state), its
  composed sheets and unplaced views. `create_view` adds a floor plan, ceiling plan, section,
  elevation, callout or duplicate view; `edit_view` updates a view's title, scale, cut height,
  crop region, detail level, colour/area scheme or phase filter; `create_sheet` and
  `place_view_on_sheet` compose multi-view sheets; `add_level` adds a storey (with an optional
  plan view). Every write supports `dry_run` and `response="summary"`.
- **Editing by what changes**, as the workbench edits (and with its code): four tools that
  save one revision without resending whole records. `set_element_parameters` sets named
  fields on elements (Revit's Properties palette: `head_height` moves the sill, a wall's new
  `storey` takes its windows, phases follow to what an element hosts, `evidence` is recorded
  per field). `change_element_type` switches elements to another element's type or a family's
  (the Type Selector), keeping their instance values. `delete_elements` deletes with what
  elements host (doors, windows, dormers, a roof's gutters), clears trims and caps naming
  them, takes off party-wall lines drawn on them and views' selections of them, and by
  default only lists that cascade (`dry_run=true`). `modify_elements` runs one of Modify's
  operations, typed: move (joined walls follow unless `disjoin`), copy, copy_to_levels
  (Paste Aligned to Selected Levels), rotate, mirror, array, offset_wall, split (with Delete
  Inner Segment), align and trim_to_corner. Each refuses to move or delete a pinned element,
  makes new elements New Construction in a phased project, moves the gutters of a changed
  roof with it, takes `dry_run` and `response="summary"`, and saves nothing when nothing
  changes (`unchanged: true`).
- **Long calls report progress and leave the server free**: `build_project`,
  `audit_build_geometry`, `render_project`, `create_proposal_package`,
  `create_project_from_outline` and `prepare_site_reference` run in a worker thread, so the
  server answers pings and other calls while FreeCAD or Blender works. A client that asks for
  progress hears each stage as it starts (checking the model, building in FreeCAD, publishing
  the build; preparing the scene, rendering in Blender, saving the render; a package's views,
  build, audit, schedules, render and manifest), a heartbeat every 5 s with the time so far,
  and "Done". `engine.build`, `rendering.render` and the service's `package` take an optional
  `progress` callback. Results are unchanged.
- **`list_revisions` and `diff_revisions`**: a project's saved revisions, newest first and a
  page at a time (number, save time from its file, name, counts of elements, storeys,
  drawings and sheets, the start of its notes), and what changed between any two (default:
  to the current one): the ids added, changed and removed per collection and the project
  fields changed; `include_records` adds each changed field before and after and added
  records whole. CLI: `tetragon revisions` and `tetragon diff`.
- **Photoreal without the paste**: `render_project`'s options (and `tetragon render`) take
  `site_reference: true`, which reads the project's `prepare_site_reference` bundle itself:
  its orthophoto ground and GeoDanmark neighbours fill `ortho_ground_image`,
  `ortho_ground_extent_m` and `context_buildings` wherever the options don't give them. An
  agent no longer pastes up to 885 KB of neighbours from a file into the call. A project
  without a bundle is refused before Blender starts.
- **`list_schedules` and `get_schedule`**: Revit's schedules of a project (door, window,
  wall, floor, stair, column, railing, plumbing fixture, dormer, room, Material Takeoff, Gross
  Building area and Sheet List), the same tables a proposal package writes as CSV, readable
  before packaging: columns, rows by level, type and mark (or a row per type with
  `itemize=false`), the Grand total, a page at a time; `format="csv"` returns the page as CSV.
  `phase="existing"` schedules the building as it stood, and `design` picks design options as
  `build_project` does. CLI: `tetragon schedules`, and `tetragon schedule ID KIND --csv` prints
  the CSV itself.
- **Errors an agent can act on**: a failed call is still an error result whose text starts
  "Error executing tool <name>: ", and now carries `{code, message, hint, details}` as
  structured content. A stale revision is `revision_conflict` with the expected and current
  revisions (also in the text); a bad field, misspelt or out of range, is `validation_error`
  with each `{loc, msg}`, no input echoed back and no documentation links; removing a wall
  that still hosts windows is `host_in_use`, naming them; and `unknown_project`,
  `unknown_id`, `freecad_missing`, `blender_missing`, `provider_error`, `timeout` and
  `unknown_tool` name the rest. Messages no longer hold the workspace's absolute path: an
  unknown project is "Unknown project: <id>", here and in the CLI.
- **`get_elements`**: element records without the rest of the project, matching every filter
  given (ids, kinds, storey, host, family, phase, design option, `same_type_as` as Revit's
  Select All Instances, and `within_bbox_mm`, the elements whose plan extent meets a box),
  with only the `fields` asked for, up to 1,000 at a time. `next_cursor` continues a page; a
  cursor from another revision or another query is refused. Ids asked for that aren't in the
  project come back as `missing`. CLI: `tetragon elements`.
- **Writes that say what changed**: every tool that returns the whole project (33 of them)
  takes `response="summary"`, returning the project id, its revision and the one it was made
  from, the ids added, changed and removed in each collection that changed (elements,
  storeys, drawings, sheets, rooms, grids, room separators, option sets, revisions,
  references), the fields changed and the warnings, beside the tool's own results (a
  rainwater run's outlets, a portal's clear zones). One window on a 1,002-element project:
  359 B in place of 1.27 MB. The whole project stays the default.
- **`inspect_project(detail="summary")`**: name, site, element counts per kind and storey,
  storeys, drawings, sheets, option sets, revisions, phase and evidence counts, the layout
  check's verdict, the latest build (current or stale) with its newest clash audit, and the
  warnings: 3.9 KB in place of 1.37 MB on the same project.
- **`apply_building_changes` does what the CLI's `apply` does**: it writes sheets of views,
  grids and room separators, and removes grids, room separators and rooms. `dry_run=true`
  validates a batch and returns what it would change and every validation error as
  `{loc, msg}` (no input echoed back), saving nothing.
- **Every tool says what it does to the project**: each of the 78 tools has a title and MCP
  annotations. Reads are `readOnlyHint` (the site and photo tools still write cache files);
  writes are never idempotent, since a repeated `expected_revision` is a conflict; tools that
  remove or replace records or files (removals, `replace_existing`, accepting or deleting a
  design option, a package over one of the same build) are `destructiveHint`; the Danish data
  and Google tools are `openWorldHint`. A tool without them fails to register.
- **Honest guidance**: the server instructions point to `add_sweep_along_walls` and
  `add_roof_rainwater` as `docs/agents.md` does, no longer to the older moulding and downpipe
  tools, and are a third shorter. `get_family_schema` takes the column, railing, ceiling and
  fixture kinds the library already had, and `apply_building_changes` lists every element kind.

### Development

- **Build timings and faster sections**: a build's report gives where its time went
  (`timings_s`: the model, room audit, save, existing phase, mesh, STEP, IFC, views, pages and
  composed sheets, and each view's own `views_each`). Drawings slice only the elements their cut
  plane reaches: the showcase's section drew in 9.3 s of CPU instead of 14.8, its reflected
  ceiling plan in 0.8 instead of 1.7, every view byte-identical (docs/quality-and-speed.md,
  Build speed audit).
- **A faster room audit**: each room is intersected with the walls that reach it, not its level's
  whole wall envelope: the showcase's audit takes 4.3 s of CPU instead of 8.8, its findings
  unchanged.
- **Sheets drawn on one OCC thread each**: a build's parts (its sheets, the room audit) already
  run side by side, a process per core, so each now meshes and fuses on its own thread
  (`freecad_native.serial_parts`) instead of starting OCC's pool in every process. On the build
  host the showcase's views took 3.31 s instead of 3.94 (median of five builds each), the whole
  build 11.9 s instead of 12.6, every SVG byte-identical.
- **GUI QA of the workbench's Revit controls**: `scripts/verify_workbench_ui.FCMacro` drives a real
  FreeCAD window on the showcase block (toolbars, Properties' height, the ribbon's buttons and
  keys, Pin, Create Similar, window Flip Hand, Reveal Hidden Elements) and writes each check to
  result.json, with screenshots. It runs as `scripts/showcase_ui.FCMacro` does.
- **GUI QA of the contextual tab and Draw panel**: `scripts/verify_draw_ui.FCMacro` draws walls
  and floors by Rectangle and Pick Lines, uses Finish and Cancel Edit Mode, and selects a wall
  for its tab in the showcase block's first-floor plan. It writes each check to result.json,
  with screenshots, and runs as `scripts/showcase_ui.FCMacro` does.
- **GUI QA of the Modify tools**: `scripts/verify_modify_ui.FCMacro` clicks Copy ▸ Multiple,
  Rotate ▸ Copy, Mirror - Pick Axis, a radial Array and Trim/Extend Single and Multiple through
  the showcase block's first-floor plan and writes each check to result.json, with screenshots.
  It runs as `scripts/showcase_ui.FCMacro` does.
- **GUI QA of placing fixtures, sketched ceilings and numbered rooms**:
  `scripts/verify_placing_ui.FCMacro` clicks them into the showcase block's first-floor plan in
  a real FreeCAD window and writes each check to result.json, with screenshots. It runs as
  `scripts/showcase_ui.FCMacro` does.
- **GUI QA of selection**: `scripts/verify_selection_ui.FCMacro` drags window and crossing boxes,
  clicks, presses Tab and runs Select Previous, Filter, Properties' category drop-down and
  Visible in View in the showcase block's first-floor plan. It writes each check to result.json,
  with screenshots, and runs as `scripts/showcase_ui.FCMacro` does.
- **GUI QA of snapping**: `scripts/verify_snapping_ui.FCMacro` drives the Wall tool in the
  showcase block's first-floor plan by real mouse moves and keys (the inner corner, Tab, SN,
  Shift) and writes each check to result.json, with screenshots. It runs as
  `scripts/showcase_ui.FCMacro` does.


### Modelling

- **Form families sketched in a plan.** Create Profile Family's Family choice has Form: a
  plan's closed detail lines, windowed, about the insertion point picked, extruded to the
  height asked, saved as a Generic Model (form) family; MCP `form_family_from_view`. Place
  it with Component or `place_family_instances`. A section view, a second loop or a height
  out of range is refused.
- **Blend families sketched in a plan.** Create Profile Family at Blend (or
  `form_family_from_view` with shape "blend"): two loops in a plan, the base and inside it
  the top with as many corners, each top corner paired with the base corner nearest it,
  lofted to the height asked as a form family.
- **Revolve families sketched in a section.** Create Profile Family at Revolve (or
  `form_family_from_view` with shape "revolution"): a section's or elevation's closed detail
  lines are a profile, x out from the axis through the insertion point (picked at its foot)
  and y up, turned about it as a form family as tall as the profile. A profile across its
  axis or below its foot is refused.
- **Profile families sketched in a view.** As Revit's Family Editor sketches a profile: draw
  it in a view's detail lines (a section or drafting view, say), then Create Profile Family
  (Annotate › Component's menu: a window round the lines, then the insertion point, which
  snaps to their ends, a name and sweep, cornice or gutter) or MCP `profile_family_from_view`
  joins the lines end to end into closed loops (ends within 0.5 mm meet), the largest the
  profile and the loops inside it its voids, about the insertion point, and saves it to the
  library. An open end, three lines meeting or a loop outside the profile is refused,
  naming where. Place it with Sweep or `add_sweep_along_walls`.
- **Outline roofs with knees no longer carry fins along their hips.** The columns an outline
  roof is fused from, a rounding apart in a hip's plane, fused into faces folded flat along
  the hip: no area, but meshed, so shown and rendered, as fins under the hip (a dome's roof
  from Roof by Face had 36, some 16 m² of them; a lantern's hole put them in view). The
  columns now fuse within a micron: none are left, the roofs' volumes the same within
  22 mm³ in 3.9 m³.
- **Roof by Face over a revolution's steep stretches.** A stretch of a revolution's top at
  80° or more (a hemisphere's foot, a lantern's drum, a spire) was refused; it now takes no
  roof and parts the tiers as an upright step does: the roof below ends there with an
  opening it stands through, the next starts on top of it. A hemisphere's roof starts where
  its arc falls under 80°; a spire rising steeply to the apex stands through its cap's roof.
  Only a top steep all the way to its axis is refused.
- **Roof by Face on a lantern dome: a roof per tier.** A revolution's top that steps straight
  up (a lantern's drum on a dome) takes one roof per tier (`placing.roofs_by_face`; MCP
  `add_by_face` and the workbench's Roof by Face make them all). The lower roof has an
  opening, the same facets round the step's circle, so the drum stands through it; the
  lantern's roof starts at the drum's top. Each records its tier (`by_face.tier`, and
  `by_face.step` where its first opening is the step's); Update to Face remakes each, the
  step's hole with it, the roof's own openings kept, and refuses a tier the form no longer
  has. Overhangs and steps down are still refused.
- **Roof by Face on a curved face**: a revolution's top, a dome or a cone, takes a roof. It is
  faceted round the axis: as many sides (a multiple of 4, 16 to 64) as keep its corners within
  25 mm of the foot's circle, each facet's middle on the face. The profile's knees follow the
  curve, each slope raised by the thickness square to it, so the underside lies on the face.
  It must rise steadily in to the axis, under 80°, in 11 slopes at most; anything else is
  refused with the reason. Update to Face follows the form. In the workbench, Roof by Face
  picks a revolution within its widest circle.
- **A capped wall whose fused cap region fails is still capped.** Fusing a roof's cap tools
  into one region could raise "Null shape". Grundtvig's Church hit it: its 39.5 m tower front
  stands under the stand-in roof over its whole outline, at a hip whose facets meet a fraction
  of a millimetre apart. The exception left the wall uncapped, and the address model's build
  failed. Now the shifted cut, which removes such hip slivers, still runs. The church builds,
  and its photo-matched render lines up with the Skråfoto.
- **Roofs on sides sloping differently**: an outline roof takes each edge's own pitch
  (`edge_pitches_deg`), built from a weighted straight skeleton. Each edge's wavefront moves at
  its weight, so every slope reaches a height at the same sweep, and a profile's knees (a flat
  top) hold for all of them. Each facet's underside is lowered by its own normal thickness.
  Roof by Face on a blend whose sides are set in differently now builds: each side at its own
  pitch, the outline stepped in where a gentler side's thickness lifts less, so every
  underside lies on its face. Roofs without edge pitches build as before.
- **Declarative facades** (`apply_facade_spec`, `docs/quality-and-speed.md` "Any agent gets
  the same quality" 3): a facade given as its walls (one per storey), its bays (a count between
  margins, or widths, centred) and each storey's openings in them (kind, size, sill, which
  bays, a type to copy, other fields), compiled into hosted windows and doors in one batch.
  The bays run along the first wall and are carried square onto each storey's wall, so
  openings stand over one another even where walls run the other way. It refuses what doesn't
  fit: 100 mm of wall either side in a bay, bays longer than the wall, an opening already there
  unless `replace`. The `refine_facade_from_photos` prompt now writes what it reads as a facade
  spec. Built in FreeCAD with 0 clashes.
- **A Revolve's own profile, sketched in a section or elevation**: in a section or elevation,
  Component › Revolve takes the axis clicked across the view, then the profile's corners on
  one side of it, and Enter turns that profile about the axis, as Revit sketches a revolve on
  a work plane (`placing.section_revolve`). In plan it keeps its dome, cone and cylinder.
- **Blend and Revolve in the workbench**: Component › Blend sketches a base boundary, then a
  top with as many corners, and lofts between them up the Options Bar's Height (Form: Solid,
  Void or Mass). Component › Revolve takes an axis and a radius clicked in plan and turns the
  Options Bar's Profile, a dome, a cone or a cylinder, up to its Height
  (`placing.revolve_profile`). Both had been MCP-only.
- **Roof by Face on a blend's sloped sides**: a roof on every side of a blend whose sides slope
  alike (each top edge parallel to its base edge, set in by the same distance) rises along them
  over its base and runs flat over its top, its underside on the faces: an outline roof with
  one knee, its eaves a thickness square to the slope above the faces' foot. Update to Face
  keeps it on the sides (`ByFace.sloped`). MCP `add_by_face` element `roof` with every
  `side:N`; the workbench's Roof by Face with Faces at Sloped Sides.
- **Door panels in curtain systems**: a curtain system's bay on an upright side face opens as
  a glazed door of one or two leaves, as a curtain wall's does: from the face's foot to its
  first grid line at 2000 or more, its glass and horizontal mullions below giving way and its
  frame built 50 deep (`CurtainSystem.doors`, `placing.system_door_set`). The workbench's Door
  Panel toggles one near a system's side; MCP `set_curtain_panel` takes `panel: "door"` and
  `leaves`, on systems (with `face`) and curtain walls, and `"glass"` takes a door back.
  Plans swing them as a curtain wall's door panels (`curtain_system.door_specs`).
- **Update to Face**: walls, floors and roofs made by face record their form and face
  (`by_face`); Revit's Update to Face (Massing & Site › Model by Face, MCP `update_to_face`)
  makes the selected ones again from the form as it is now, keeping their ids, types and
  openings: walls on one form remade together so they meet at its corners, floors at their
  levels, a roof on its top.
- **Solid and Empty panels on curtain systems**: a curtain system's whole cells take Revit's
  System Panel Solid or Empty System Panel, by bay or by cell (`CurtainSystem.panels`,
  `placing.system_panel_set`); cells a face's edge trims stay glass. MCP `set_curtain_panel`
  takes the system's id and `face`; the workbench's Curtain Panel picks a system's bay near its
  form's side, or the top's cell inside it. Solid panels render as metal.
- **Roof by Face**: Revit's Model by Face › Roof puts a flat roof of a type (its thickness and
  material) on an in-place form's or mass's top, its underside on the face, no overhang; MCP
  `add_by_face` element `roof`, the workbench's Model by Face › Roof by a click inside a form.
- **Wall by Face and Floor by Face**: Revit's Model by Face › Wall puts walls of a type on the
  upright sides of an in-place form or mass, their Location Line on the face (Finish Face:
  Exterior by default) and their exteriors out, neighbours meeting at its corners; Floor by Face
  (Mass Floors) puts a floor at each level the form spans, short of its top, its boundary the
  form's section there. MCP `add_by_face` (element `wall` or `floor`, `like_id` for the type);
  the workbench's Massing & Site › Model by Face › Wall picks sides in plan, Floor clicks inside.
- **Curtain System by Face and In-Place Mass**: Revit's Massing & Site › Model by Face ›
  Curtain System lays a curtain grid on flat faces of an in-place form (`curtain_system`
  elements, `tetragon.curtain_system`): each face's sides or top divided into equal bays and
  rows no larger than the spacings, mullions on every grid line and round each face, glass
  between, trimmed where a face's edge crosses a cell (an L's top). It follows its form, goes
  when the form is deleted, renders as glass and metal and exports to IFC as a curtain wall.
  `In-Place Mass` (Conceptual Mass; Model In-Place's Form: Mass; `add_in_place_form`
  `mass=true`) is a massing form seen through in the workbench and kept out of drawings,
  renders and exports. MCP `add_curtain_system`; the workbench's Curtain System picks faces in
  plan (near an edge: its side; inside: its top) and Enter creates the system.

- **In-place Blends and Revolves**: Model In-Place's other forms over MCP (`add_in_place_form`):
  `top_outline` makes a Blend, the base outline lofted to a top outline of as many corners (a
  tapering chimney, a hopper); `profile` and `axis` make a Revolve, a profile of radius and
  height turned a full turn about a vertical axis (a finial, a dome, a turned base). Both build
  as single solids, join, move, rotate and mirror as extrusions do, and can be voids.
- **In-place voids**: Model In-Place's Form: Void (MCP `add_in_place_form` with `void=true`)
  makes a void form that cuts the walls, floors, roofs, sweeps, ceilings, columns, balconies,
  stairs and forms of its level it meets, in plan and in height (each gets it in its trim_by,
  Revit's Cut Geometry): a niche, a recess, a notch. The void itself is hidden and left out of
  the build's elements, so drawings, renders and exports never show it.
- **Solid and Empty curtain panels**: as Revit's System Panel Solid and Empty System Panel
  (Architecture › Build › Curtain Panel; MCP `set_curtain_panel`): a curtain wall's bay, or one
  cell of it, made a Solid panel (an opaque spandrel the glass's thickness, rendered metal) or
  Empty (no panel, its mullions kept), or Glass again (`CurtainGrid.panels`). A door's bay stays
  its door's.
- **Model In-Place**: as Revit's (Architecture › Component › Model In-Place; MCP
  `add_in_place_form`): a one-off element modelled in the project without a family, an Extrusion
  of an outline sketched by Line or Rectangle from its level up the Options Bar's Height, in a
  material that sets its render (brick, timber, zinc, glass, concrete, steel). A new element
  kind, `form`: it joins with walls, floors and the rest by Join Geometry, moves, rotates and
  mirrors as a floor, prints in plans and elevations and exports to IFC as a building element
  proxy.
- **Curved ramps and warped floors**: Ramp's Draw panel has Revit's Center-ends Arc: click the
  arc's centre, the middle of its foot and the middle of its head (MCP `add_ramp` with
  `arc_centre`, `arc_clockwise`), and the ramp curves round it, rising evenly along its centre
  line, with a railing along each arc. Its floor is warped through its corners' heights
  (`Slab.vertex_offsets_mm`, Revit's Modify Sub Elements), built as one smooth ruled surface
  between its two rails (any other warp triangulated), so plans and renders show no facets;
  plans give it a slope arrow at its steepest per cent. Mirroring a warped floor keeps each
  height at its corner.
- **Sloped and drained floors keep their falls when moved, rotated, mirrored or copied**: a
  mirrored sloped floor kept its slope's edge number while its outline was reversed, so its
  slope turned round; and a floor's drains stayed where they were when the floor moved, rotated
  or was mirrored or copied, leaving them off it. The slope's edge now follows the reversed
  outline and the drains go with their floor.
- **Floors laid to several drains**: Shape Editing › Add Drain now adds a drain at each click on
  a floor (up to 20, each at its own depth, `Slab.drains`; one alone stays `Slab.drain`), and a
  click on a drain takes that one away. One drain that sees every edge keeps the fan of falls as
  before; several drains, or one an L-shaped floor's leg hides an edge from (refused until now),
  triangulate the outline with the drains as its points, flipped towards Delaunay so the planes
  run from the edges to the nearest drains. Drains stand inside the floor, out of its openings,
  50 mm from its edges and 300 mm apart. Plans draw the split lines, each drain and a fall
  beside each.
- **Model Lines**: as Revit's (Architecture › Model › Model Line, LI: click points, Enter;
  MCP `add_model_line`, `remove_model_lines`), 3D lines on a level in a line style
  (`Project.model_lines`), drawn on sheets and live in the level's plans, in sections where
  they lie beyond the cut, in every elevation and in 3D views ({3D} live, clipped by its
  section box, and 3D drawings' sheets). With no thickness they are never built, rendered or
  exported.
- **Split Face on floors, roofs and ceilings**: as Revit's (Modify › Geometry › Split Face;
  MCP `add_paint` with `outline_mm`): click a floor, roof or ceiling, then sketch the part in
  plan (the first corner again, Enter or Finish closes it), and it is painted where it lies over
  the face, up a roof's slopes, a millimetre proud of whole-face paint. The part moves, rotates
  and mirrors with its host. Paint and Split Face now take a click on painted geometry as a
  click on its host. A build whose element fails to build now names it ("FreeCAD geometry
  validation failed: <id>") instead of crashing on its missing shape.
- **Paint on floors, roofs and ceilings**: Paint (MCP `add_paint`, Modify › Geometry ›
  Paint) now also takes a floor's or roof's top or underside and a ceiling's soffit: clicking
  a floor or roof paints its top, a ceiling its soffit. Paint finds the host's faces on the side
  open to the air (a layered floor's top layer only, every slope of a roof), each grown along its
  own normal.
- **Paint and Split Face**: as Revit's (Modify › Geometry › Paint, Split Face; MCP
  `add_paint`), a material and colour on a wall's exterior or interior face, the whole face or
  a split region of it, built as a 2 mm layer on the face as built, so it follows its openings
  and joins (a region a millimetre proud of whole-face paint). A new hosted element kind,
  `paint`, deleted with its wall; renders take it by its material (brick, timber, zinc, else
  render, tinted by its colour), elevations draw it, and the IFC holds it as an IfcCovering.
- **Toposurface from the DHM**: as Revit's toposurface from imported survey data, MCP
  `toposurface_from_dhm` samples Danmarks Højdemodel's bare-earth terrain (dhm_terraen, DVR90)
  round the project's elements, a margin clear of them, every 0.4 to 10 m, at the georeferenced
  site, and makes the toposurface on a level; its evidence notes the source and date
  (estimated: resampled).
- **Toposurface**: as Revit's (Massing & Site › Model Site › Toposurface: click points at the
  Elevation typed, Enter; MCP `add_toposurface`), the site's ground from surveyed points,
  triangulated (Delaunay, `tetragon.topography`) into a surface standing a depth below its
  lowest point: a new element kind, `toposurface` (Topography). It builds as one solid,
  renders, cuts in sections and elevations, exports to IFC and DXF (C-TOPO); site plans and
  the ground floor plan draw its contours, every fifth wider.
- **Model Text**: as Revit's (Architecture › Model › Model Text; MCP `add_model_text`), one line
  of letters built in 3D: standing on a facade (a house number, a shop's sign) with its back
  against what stands behind it, or lying in plan; its height, depth, alignment and rotation
  set. A new element kind, `model_text` (Generic Models), cut from DejaVu Sans as FreeCAD's own
  Python ships it, so it builds alike everywhere; it renders, prints in sections and
  elevations and exports to IFC as a building element proxy.
- **Multistory stairs follow their base**: as Revit's, a stair repeated over levels (Select
  Levels; MCP `stack_stair`) now names its base (`stacked_from`), and every edit saved to the
  base stair or its railings, from the workbench or MCP, carries over to the copies on the
  levels above (`stairs_followed` in the result). Selecting levels again refreshes the copies
  instead of adding more; deleting the base frees them as stairs of their own.
- **Join Geometry beyond walls**: as Revit's (Modify › Geometry › Join: Join Geometry, Unjoin
  Geometry, Switch Join Order; MCP `join_geometry`). Click the element that cuts, then the one
  it cuts: a column through a floor, a roof into a wall, a cornice into a balcony. Walls,
  floors, roofs, sweeps, ceilings, columns, balconies and stairs take part; a loop of cuts is
  refused. Columns, ceilings, balconies and stairs gain `trim_by`, left out when empty.
- **Vertical and profiled wall reveals**: Revit's Vertical Reveal and reveal profiles (Modify |
  Walls › Reveal; MCP `add_wall_reveal` with `direction`, `offset_mm` and `profile`). A vertical
  reveal stands at its offset along the wall and runs from its base offset to the wall's top;
  any reveal's profile across is rectangular, a V or round. The Reveal dialog chooses the
  direction and profile. Older reveals read and write unchanged.
- **Roof openings, vertical and by face**: as Revit's (Architecture › Opening › By Face and
  Vertical; MCP `cut_roof_opening`). Sketch an outline over a roof, point by point or as a
  rectangle, and it is cut through the roof straight down (a chimney's or shaft's hole) or
  square to the slope it lies on (a skylight's well); `remove=n` takes one away. The opening is
  a field of the roof (`openings`), so older roofs read unchanged.
- **Ramps with landings**: as Revit's ramp sketched run by run (Architecture › Circulation ›
  Ramp: click its foot, each turn and its head, then Enter or Finish; MCP `add_ramp` with
  `via` and `max_flight_mm`). Each turn is a flat landing the ramp's width past it, a long run
  splits into equal flights with flat landings between (Maximum Incline Length), the rise is
  shared evenly over the flights, and the railings follow the flights and round the landings.
  A single run still places as before.
- **Model groups**: as Revit's (Modify › Create › Create Group, Ungroup, Update Group;
  Architecture › Model › Model Group; MCP `create_model_group`, `place_model_group`,
  `sync_model_group`, `ungroup_model_group`, `list_model_groups`). Selected elements, with the
  doors and windows their walls host, become a named group; Place Model Group places it again
  at a point, turned; after editing any instance, Update Group rebuilds the others from it, each
  where it stands. Each member records its group and instance (`group`), so groups need no new
  project collection and older files read unchanged.
- **Roof by extrusion**: as Revit's (Architecture › Build › Roof by Extrusion; MCP
  `add_extruded_roof`), a roof whose section is drawn and run along a line: a barrel vault,
  gable or shed of a span and rise, or any line from eave to eave, built as a sweep in roofing
  material.
- **Wall reveals**: as Revit's horizontal Wall Reveal (a selected wall's Wall › Reveal; MCP
  `add_wall_reveal`), a groove of a height and depth cut along a wall's exterior or interior
  face at a height above its base (`Wall.reveals`), carried through mitred corners.
- **Wall openings**: as Revit's Wall Opening (Architecture › Opening › Wall; MCP
  `cut_wall_opening`), a rectangular hole with no frame cut through a wall at a sill and height
  (`Wall.cuts`): two clicks on the wall in the workbench, Sill and Height in the Options Bar.
  Straight and curved walls; plans, sections and elevations show it as the wall's own cut.
- **Ramps**: as Revit's Ramp by its run (Architecture › Circulation › Ramp; MCP `add_ramp`),
  two clicks place a sloped floor from the floor at its foot up its rise (to the level above,
  or a height in the Options Bar) with a railing each side following it. Steeper than 1:12 is
  noted; steeper than 25 % is refused as a stair.
- **Curved walls mitre to curved walls exactly**: two curved walls sharing an end now meet on
  the line through where their face arcs cross (`wall_arcs.circle_circle`), as a curved and a
  straight wall do. Before, they mitred on their tangents and the build refused the corner
  for a hairline join gap.
- **Stairs by sketch**: as Revit's Stair › Create Sketch, a run can be its riser lines
  (`SketchRun`): the Stair tool's Draw panel › Riser Lines clicks each from its left end to its
  right, climbing, and Finish places one stair rising equally at each line
  (`placing.sketched_stair`). Tapered, curved and irregular flights build as their treads, and
  plans, arrival symbols, railings and mirroring follow the sketch.
- **Multistory stairs**: as Revit's Multistory Stairs › Select Levels (on a selected stair's
  Modify | Stairs tab) and MCP `stack_stair`, a stair and the railings along it repeat on each
  level up to a chosen top level, each copy an ordinary stair of its level. Every
  floor-to-floor height it repeats over must be its rise; one that isn't is refused, naming it.
- **Curved walls join the walls they share ends with**: as Revit joins them, a curved wall no
  longer ends square at a corner. A mitre with a straight wall runs both walls to the line
  through their true face intersections (the arc's faces, not its tangent's), the arc running
  on round its circle to it; other joins see the curved wall as the straight wall along its
  tangent there (`wall_arcs.tangent_proxy`). A wall meeting an arc away from its ends doesn't
  join it.
- **Winding U stairs**: a U stair's half landing (both runs meeting one side of it) now winds
  too (`placing.with_winders`): twice a quarter turn's winders (4 to 6), fanned from each
  run's inner corner, the treads over the well spanning it with their riser square across;
  the last run shortens so the stair arrives where it did.
- **Floors laid to falls toward a drain**: as Revit's Add Point on a floor with a variable
  top layer, `Slab.drain` (point, depth) makes the top layer fall from every edge to the drain
  (`tetragon.floor_falls`), the layers below flat; plans (sheets and the live plan) draw the
  split lines to the drain, its symbol and the fall in per cent. A drain must see every edge
  of its floor; one that can't is refused with the reason.
- **Curtain wall door panels**: as Revit swaps a curtain panel for a door panel,
  `CurtainGrid.doors` lists bays that open as glazed doors (one or two leaves, hinge, swing):
  their glass and horizontal mullions below the head (the first grid line at 2 m or above)
  give way to a leaf frame and glass, and plans (sheets and the live plan) draw the swing.
- **Wall closures (Vectorworks')**: a door's or window's `wall_closure: "exterior"` returns
  its host wall's outer layer (facing brick) `closure_mm` (108 by default) round its jambs,
  over its head and under a window's sill, through the layers between it and the inner leaf,
  closing the cavity (`freecad_native.closure_returns`): the brick gains exactly what the
  insulation loses. Plans at Fine detail draw the returns in the brick's pattern. It needs a
  wall of three layers or more; the window and door forms have a Wall closure section.
- **Sloped floors (Revit's Defines Slope on a floor)**: `Slab.slope` (`SlabSlope`: a
  boundary edge and `slope_pct`, falling where negative) inclines a floor's top through that
  edge (`tetragon.floor_slope`): a balcony or terrace laid to falls, or a ramp. It builds with
  its layers on the inclined plane and its thickness vertical, its openings cut through it.
  Live plans and sheets draw Revit's slope arrow with its per cent. Defines Slope takes a
  floor's edge too, by the Options Bar's Slope % (1.5 by default); the same edge again makes
  the floor flat. GUI QA `scripts/verify_floor_slope_ui.FCMacro`.
- **Wall flip (Revit's)**: Flip Facing (and Modify Wall › Flip, and a selected wall's flip
  arrow beyond its exterior face) turns a wall round on its own line: its exterior face to
  the other side, its layers mirrored, its end joins swapped, a curved wall's arc kept
  (`placing.wall_flipped`). Its doors and windows turn with it, as Revit's inserts follow
  their wall, re-measured from the new start. MCP: `flip_elements` (hand or facing, doors,
  windows and walls; dry_run). GUI QA `scripts/verify_wall_flip_ui.FCMacro`.
- **Shafts (Revit's Shaft Opening)**: Architecture › Opening › **Shaft** sketches an outline
  (line or rectangle) and cuts it, in one edit, as an opening in the floors of the levels
  above the view's level up to the Options Bar's Top Constraint and in the ceilings from the
  view's level up to below it (`placing.shaft_cut`); the base level's floor stays. A floor or
  ceiling it lies only partly over is refused by name. Live plans draw each opening in their
  level's floor outlined and crossed, as Revit's shaft symbol (a stairwell's outlined only).
  MCP: `cut_shaft` (with dry_run). GUI QA `scripts/verify_shaft_ui.FCMacro`.
- **Wall Top Constraint (Revit's)**: `Wall.top_storey` and `top_offset_mm` tie a wall's top
  to a level: its `height_mm` is set to reach that level plus the offset whenever the project
  is validated, so it follows when a level, its own level or its base moves (a top not above
  the base is refused). The Properties palette's Top Constraint offers Unconnected or a level
  above; while a wall has one, Unconnected Height can't be typed. Paste Aligned and Paste
  move the top constraint by as many levels as the wall (Unconnected where there's none).
  The palette's wall Length is measured along a curved wall's arc. GUI QA
  `scripts/verify_top_constraint_ui.FCMacro`.
- **Winder turns (Revit's winders)**: a stair landing's `winders` makes its quarter turn
  climb as that many tapered treads fanned from the turn's inner corner (the corner the two
  runs' sides share), each a riser up, the next run starting that much higher
  (`stair_details.winder_treads`). Plans draw their riser lines, solid where the tread is
  under the cut. `placing.with_winders` winds every quarter-turn landing of a stair (2 to 4
  winders, as the walk line round the corner takes goings), the last run that many risers
  shorter so it arrives where it did. The Stair tool's Options Bar has **Winders** (kept
  between stairs). GUI QA `scripts/verify_winders_ui.FCMacro`.
- **Spiral stairs (Revit's Spiral Full-Step)**: a stair run may wind round its origin
  (`StairRun.spiral`: outer radius, clockwise or not; a spiral stair is one run). Its going is
  on the walk line halfway across; treads lap the next riser by their nosing round a centre
  post (`stair_details.spiral_parts`); its plan symbol draws radial risers, the outer circle
  and post, a radial break at the cut and the walk line round to it, dashed above
  (`spiral_plan`); footprints, the level above's DN, Place on Stair (a helix up its outer
  edge: `railings.spiral_path`), move, rotate and mirror (it winds the other way) follow. The
  Stair tool's Draw panel has **Spiral Full-Step**: click its centre, then its first riser's
  outer end; it climbs to the level above, the Options Bar's Clockwise turns it.
  `placing.spiral_stair` makes one from two points. GUI QA `scripts/verify_spiral_ui.FCMacro`.
- **Curtain walls**: `Wall.curtain` (a `CurtainGrid`: maximum spacings along and up, mullion
  width, panel thickness) makes a wall Revit's curtain wall (`tetragon.curtain`): equal bays
  and rows no larger than the spacings, mullions as deep as the wall on every grid line and
  whole inside its edges, glass panels between. It builds as its panels then mullions
  (`freecad_native.curtain_shape`), renders and shows as glass and metal, cuts in plan as
  glazing (frame and glass, not poché), exports as an IfcCurtainWall, and takes no doors or
  windows. The Wall tool's Type Selector offers Curtain Wall - Storefront 1500 mm and
  Glazed Balcony 900 mm. Curtain walls run straight and join no other wall yet. GUI QA
  `scripts/verify_curtain_ui.FCMacro`.
- **Curved walls (Revit's arc walls)**: `Wall.arc_mm` bends a wall's location line into an
  arc from start to end, its middle that far off the chord (+ left, - right; at most a half
  circle). It builds as the band between two arcs with square ends (`tetragon.wall_arcs`,
  `freecad_native.curved_envelope`); it isn't mitred into other walls yet. Doors and windows
  in it are flat, as Revit's, set on the tangent at their middle, their `offset_mm`
  measured along the arc; their cutters reach through the arc's bulge. Plans, tags,
  swings, temporary dimensions, grips and IFC voids use the tangent stand-in
  (`wall_arcs.host_for`). The Wall tool's Draw panel has **Start-End-Radius Arc**: click the
  start, the end, then how far the middle bulges, previewed with its radius. GUI QA
  `scripts/verify_arc_walls_ui.FCMacro`.
- **Kitchen and bathroom fixtures**, as Revit's Casework and Plumbing Fixtures: a `fixture`
  element is a `counter` (units on a recessed plinth under a worktop overhanging them by
  20 mm), a `tall_unit`, a `sink` (a sink unit: a counter with its bowl set in), a `hob` (lying
  on a counter), a wall-hung `wc` and `basin`, a `bath` or a `shower` (a tray with a 10 mm glass
  screen along its front), its centre at `position`, turned by `rotation_deg` (at 0 its back
  is to +y), `width_mm` along its front by `depth_mm`, `height_mm` tall from `base_mm`. Sizes
  and material left out are the type's standard Danish ones (a counter 600 deep and 900 high,
  a WC 360 × 540, a basin 500 × 400 with its rim at 850, a bath 1700 × 700, a shower
  900 × 900). It builds as one solid and exports as IfcFurniture (counters, tall units), an
  IfcElectricAppliance (ELECTRICCOOKER, the hob) or an IfcSanitaryTerminal of its type (SINK,
  TOILETPAN, WASHHANDBASIN, BATH, SHOWER), its curved faces finely faceted. Plans draw it
  below their cut in thin lines, the bath's rim, the bowls and the hob's rings among them, and
  cut only casework rising through the cut (a tall unit), as Revit does. Move, Copy, Rotate,
  Mirror and Paste take it, its back staying to its wall; the Plumbing Fixture Schedule lists
  the plumbing ones. The showcase block's flats have their kitchens and bathrooms fitted.
- **Balconies of any shape**: a balcony's `outline` and `wall_edges` replace its rectangle,
  so one balcony can bend round a bay's corner or run along several walls. The frame runs
  round the outline, the railing along every edge clear of walls (posts square to their run),
  and the deck splits where the walls turn round a corner: each zone's boards run along its
  own wall and meet on the mitre over a frame member. Railing openings name an outline edge by
  index. `placing.balcony_on_path` draws one along wall faces at a constant depth. Files
  without an outline build and save as before.

### Drawing

- **A top storey's roof-capped walls are cut in its plan.** A package of Rådhuspladsen 1
  failed at its last stage, after twelve minutes: "Cut plane does not intersect model
  geometry" on the top storey's plan. Its fifteen walls stand 15.2-19.3 m, capped by an
  approximate hipped roof, and the plan cuts at 16.44 m. A plan fuses a storey's walls
  before cutting them. OCC's fuzzy fuse of these came out invalid, and removeSplitter then
  made 4754 m³ of 542 m³ of walls, a shape the cut plane missed. An invalid fuzzy fuse now
  falls back to the exact fuse, and a fuse that is still invalid or bigger than its walls
  to the walls cut one by one. The package now builds, with 0 clashes and its 21 files.
- **A plan whose cut meets nothing is drawn, not a failed build.** A plan whose cut plane
  meets nothing at all, such as an attic's whose walls end below it, is drawn as Revit draws
  it: from above, nothing cut. Its SVG says so (`data-nothing-cut="1"`), and so do the
  build's warnings ("ID: its cut plane meets nothing ..."). A section that meets nothing
  still fails the build, as does an outline-detail plan, which draws only its cut.
- **Sections clip only what their cut plane crosses, and hide what stands behind.** What a
  section sees beyond its cut went through one boolean with the clip box, all of it at once:
  the slowest part of a section, and its result fooled the hidden-line pass in places. Now
  only the elements the cut plane crosses are clipped; those wholly beyond it are drawn
  whole. Median CPU time over three alternating runs: the showcase block's section 7.9 →
  6.5 s, the presentation study's section 7.0 → 4.0 s and its stair section 8.4 → 4.6 s.
  Main drew lines a ray along the view proves hidden: a door behind a corridor wall on one of
  the showcase's four floors, treads and risers behind closed stringers, doors and kitchen
  units behind a stair hall's wall; those are gone, and the balcony stair section gains
  eight lines main lost. Four of the examples' nine sections are byte-identical, two draw
  the same lines in another order.
- **Phase views clip the same way.** A section or elevation with a phase filter (Show All,
  Show Previous + Demo, …) clips each phase group only where the cut plane crosses it: the
  showcase block's section, its partitions, their doors and the fixtures new, drew in 4.45 s
  of CPU instead of 6.15 (medians of three alternating runs), its lines as before but for a
  1.8-pixel sliver.

- **Plans turned on their sheet** (`rotation_deg` on plans, `edit_view` property `rotation`):
  a plan is drawn turned, so a street along the model's y axis can run along the sheet's bottom
  instead of leaving the building a thin strip (a sales case's plans). It's drawn the way oblique
  sections are, as the axis view of the turned model. Tags, dimensions, rooms and the
  grid-north or project-north mark turn with it, and changing the rotation turns the crop
  region into the new frame. The live view stays unturned. A turned building in a plan turned
  with it prints the same sheet texts as the square one.
- **Detail families made in the project** (Revit's Detail Item families): `detail_family`
  saves one drawn from a view's detail lines and filled regions about an insertion point.
  Lines stay lines, solid regions fill solid and patterned ones hatch. It can also be given
  outright as lines, solid fills and hatches with a size and an insertion (centre or base).
  Detail components and repeating details name it as they name the library's symbols, each
  stretching it to its own size. It draws on sheets, in legends and live, and appears in the
  Detail Component tool's Type Selector and in Properties. `list_detail_families` lists the
  library and the project's own. Replacing one redraws its instances; deleting one is refused
  while a view uses it. The project now refuses a component that is neither the library's nor
  its own (`Unknown detail components`); before, the annotation refused any name outside the
  library. Checked in a real FreeCAD window by `scripts/verify_detail_families_ui.FCMacro`.
- **Detail groups** (Revit's Detail Group): a view's detailing (detail lines, filled and
  masking regions, detail components, repeating details and text) made one group with
  `detail_group` action create. Place it again in any view seen the same way (plans, or
  sections and elevations looking alike), moved and turned in that view's own frame. Edit one
  instance, then sync rebuilds the others in their own views; ungroup frees one. Each member
  carries its `group`, as model group members do, and the project checks that the groups are
  consistent. Annotations that name elements (tags, keynotes, associative dimensions) can't
  join. `list_detail_groups` lists the groups. The workbench command waits on selecting
  several annotations at once.
- **An Entire Walls string replaces its wall's automatic chain**: a plan drew its own dimension
  chain along each exterior wall beside any Entire Walls string on it, so a wall could be
  dimensioned twice. The string now records its wall (`element_id`), and the plan leaves that
  wall's chain out; the overall dimensions stay.
- **Aligned Dimension by Entire Walls**: Revit's Pick: Entire Walls on the Aligned Dimension's
  Options Bar: click a wall, then where its string goes, and one associative dimension string
  runs along it from the face it meets at each end (the outer face at a corner, so a facade gets
  its overall dimension; the near face against a wall's side) through the walls meeting it and
  its doors' and windows' jambs (`placing.wall_dimension_string`); its points follow them when
  they move. MCP `add_wall_dimensions` dimensions a plan's exterior walls, or the walls named,
  with openings by width, centre or not at all.

- **Legends on several sheets, and a Keynote Legend by sheet**: as Revit places a legend view on
  any number of sheets (MCP `place_legend_on_sheet`, `Sheet.legends`): a view's legend goes on
  composed sheets at a place on the paper, drawn from its view as it is whenever the sheet is
  drawn; `keynotes=true` places a Keynote Legend by sheet, keying only the keynotes of that
  sheet's own views. Legends' frames now fit their bold titles.
- **Keynotes**: as Revit's. A project's keynote table is set with MCP `set_keynote_table`, from
  Revit's tab-delimited keynote file or from rows, and read back with `get_keynote_table`, which
  also says what uses each key. Elements take a key as their Keynote type parameter
  (`set_element_parameters {"keynote": key}`, or Edit Type). Annotate › Tag › Element Keynote
  shows its element's Keynote as it is now and follows the element; User Keynote names a key
  chosen in the Options Bar; either prints its key boxed, or its text, with a leader (MCP
  `add_keynote`). Keynote Legend (MCP `add_keynote_legend`) keys a view's keynotes in key order,
  its rows drawn from them whenever the view is drawn. Keynotes print on sheets and draw live; a
  click selects one, and Properties shows its Key Value and Keynote Text and switches it between
  key and text. A project whose elements or keynotes name a key its table lacks is refused.
- **Matchlines**: as Revit's (View › Sheet Composition › Matchline; MCP `place_matchlines`),
  heavy dash-dot MATCH LINEs on a parent view wherever two of its cropped dependent views meet
  or overlap along a side, across the middle of their overlap; the dependents show them, and
  each side's sheet says SEE the other part's sheet number (else its name), as it is when the
  sheet is drawn.
- **Scope boxes and dependent views**: as Revit's. A scope box (View › Create › Scope Box,
  two corners and a name; MCP `set_scope_box`) is a named box views are put on (Properties ›
  Scope Box; MCP `assign_scope_box`): a plan crops to its plan extent, a section or elevation
  to its extent across and its height, and they crop again when the box changes. Plans show
  the boxes dashed with their names. Duplicate as Dependent (View › Duplicate View; MCP
  `duplicate_dependent_view`) makes a view showing its parent (scale, graphics, annotations)
  with its own name, sheet and crop: it follows every save to its parent, from the workbench,
  MCP or a raw batch, and goes with it when the parent is deleted.
- **Legends**: as Revit's (Annotate › Detail › Legend; MCP `add_legend`), a box of rows in a
  view, each a swatch as the view draws it (a fill pattern in a colour, a line style, a detail
  component) and what it means, under a title, keeping its size on paper at every scale. A
  click places one keying what the view draws; MCP takes its own rows. It prints over the rest
  of the sheet and draws the same live; its title is edited in Properties.
- **Detail components and repeating details**: as Revit's (Annotate › Detail › Component and
  Repeating Detail; MCP `add_detail_component`), 2D symbols drawn in a plan, section or
  elevation: a timber, steel I, angle or hollow section, a brick, a concrete block, batt
  insulation or a half-round gutter, at a point and turned, or laid along a line at their own
  length (with a joint for bricks and blocks) or a spacing. They print over the model with the
  view's regions and draw the same live; their component, size, rotation and spacing are in
  Properties.
- **View filters**: as Revit's, a named filter picks elements by category and rules on their
  parameters (fields, type, level; equals, contains, greater, less…), and each view hides it
  or draws it halftone (Visibility/Graphics › Filters, New Filter; MCP `set_view_filter` and
  `set_view_graphics(filters=…)`). Built sheets, exports and live views all follow it.
- **Slope arrows on roof plans**: as Revit marks a roof plan, each sloped plane of each roof
  gets an arrow pointing down its slope with its pitch in degrees beside it
  (`tetragon.roof_slope`). They are read from the built roof's faces, so gable, hip, shed and
  straight-skeleton outline roofs are marked alike, one arrow per plane where dormers split it.
- **Plant schedule**: as Vectorworks lists a planting plan, a `plant` schedule of the site's
  trees (a row per species and size with its count, or per tree itemized), hedges (their
  length) and lawns (their area). It is listed where the site is planted and can be placed on
  sheets (`place_schedule_on_sheet`).
- **Schedules on sheets**: as Revit drags a schedule onto a sheet, a composed sheet now
  draws its placed schedules (`Sheet.schedules`, MCP `place_schedule_on_sheet`): any schedule's
  table (itemized, or a row per type with its count), or a door or window graphical schedule
  with each type's elevation. They list the proposal, as the other schedules; rows that don't
  fit above the title block are counted in a note.
- **Graphical door and window schedules (Vectorworks' and Revit's)**:
  `tetragon.graphical_schedule` lays out a row per type (grouped as Select All Instances
  groups them) with its elevation from outside, all at one scale so sizes compare, beside its
  marks, type, width × height, count and levels, on A3 SVG sheets (more sheets as types run
  over). MCP: `graphical_schedule(kind)` writes them to the project's schedules folder.
- **Planting plans (Vectorworks' look)**: the project keeps the site's trees
  (`Project.trees`: position, crown radius, height, species) and hedges and lawns
  (`Project.plantings`). Site plans and the ground floor's plans draw them first, under the
  building, as a planting plan does (`tetragon.landscape`): each tree a lobed canopy in its
  species' green (a blossom tree pink) over a soft shadow cast south-east, an inner ring and
  its trunk; a hedge a rounded band; a lawn a pale field. The view is framed round them; the
  building's overall dimensions stay the building's. Renders in a street, courtyard (or, for
  trees, garden) context set them unless they name their own (`rendering.with_site_planting`).
  MCP: `set_site_landscape`.
- **Layered walls at Fine detail (Revit's and Vectorworks')**: an architectural plan draws
  each layer of a layered wall in its material's pattern (`sheet_annotations.layer_pattern`):
  facing brick in dense diagonals, insulation as a zigzag batt, block and concrete stippled,
  board plain, with thin lines between layers and the walls' heavy outer outline drawn
  again over them. A single wall's cut is now fused like several walls', so its layer
  boundaries no longer print as heavy as its outline.
- **View Range: View Depth and Underlay (Revit's)**: a plan's `view_depth_mm` (0 or less)
  makes it see below its level, the lower levels' elements rising above that plane drawn
  where this level's floors don't cover them; its `underlay` draws a level below halftone
  under it, whole. Live plans clip to the depth (or the underlay's level) and show the
  underlay halftone (`view_graphics.live_ids`). The plan's Properties offer View Depth and
  Underlay; MCP `edit_view` takes `view_depth` and `underlay`. GUI QA
  `scripts/verify_underlay_ui.FCMacro`.
- **Sections and elevations at an angle (Revit's oblique views)**: `Drawing.angle_deg` in
  (-45, 45] turns a section or elevation off its axis (`tetragon.oblique`). The Section tool
  and `create_view` cut along the line as drawn (a line within 1° of an axis stays square), and
  `create_view` makes an elevation along a plan `line` too. Sheets draw an oblique view as the
  axis view of the model turned into its frame (`oblique.straightened`), so cuts,
  projections, tags, levels, grids and dimensions all work unchanged. The live view looks
  along the turned axis with the model upright and cuts where drawn; plan markers run along
  the line; picks, snaps and annotations use the turned frame (`detailing.view_frame`). Not
  yet in an oblique live view: its crop region, level lines and grid marks (its sheet has
  them). GUI QA `scripts/verify_oblique_ui.FCMacro`.
- **Visibility/Graphics saved per view, and view templates**: a view keeps the categories
  it hides (`hidden_categories`) or draws halftone (`halftone_categories`) and the elements
  hidden in it (`hidden_elements`, Revit's Hide in View). A view template
  (`Project.view_templates`, assigned by `Drawing.view_template`) replaces the view's
  categories while assigned. Sheets, builds and exports follow it
  (`native_sheets.phase_selection` through `tetragon.view_graphics.filtered`): hidden
  elements draw no geometry, tags or swings. Deleting an element takes it out of every
  view's hidden list. MCP: `set_view_graphics`, `set_view_template` (Create Template from
  Current View, edit, remove, which hands the template's categories back to its views) and
  `apply_view_template`.
- **Live tags and Tag All**: a `tag` annotation names its element and shows its mark, name or
  width × height as the element is now, at its anchor (an opening's or wall's middle, a column's
  or fixture's centre) plus an offset; a tag goes with its element. MCP `tag_all_in_view` tags
  every untagged element of the chosen kinds on a plan's storey (Revit's Tag All Not Tagged).
- **Associative dimensions**: a dimension point may name what it measures to (`references`, one
  per point: a wall's start, end, centre or a face; a window's or door's left, right or centre;
  a column's or fixture's centre), and sheets and live views draw it where that element is now,
  each point sliding along the dimension's own line. Move a window or thicken a wall and its
  dimensions follow. Points without references, and files without them, are unchanged.
- **Plan symbols, RCP polish, level heads, dual section labels and DXF lineweights**:
  reflected ceiling plans skip automatic opening dimension chains, centre their 600 mm acoustic
  tile grid symmetrically in each ceiling without border slivers, tag ceiling heights as
  `CH 2400`, and shrink narrow-room area labels inside partition walls. Floor plans draw
  interior partitions lighter (`#e2e5e5`, 0.35 mm) than the bearing exterior envelope (0.45 mm
  hatched), separate door leaves (0.25 mm) from swing arcs (0.13 mm), draw window frame, glass
  and wall-face sill lines in technical plans, display room numbers without an `≈` area prefix,
  title color-fill legends `Room use` / `Department`, and thin callout boundaries to 0.18 mm
  dash-dot. Elevation and section level datums stop outside the building extent with circular
  target heads on both sides where room permits, and section markers label both heads. DXF
  exports emit ISO 128-20 lineweights (group code `370`) on every `LAYER` table entry.

- **A title block as ISO 7200 lays one out**: a sheet's title block has a grid of labelled
  fields on its right (the drawing number largest, revision, scale, paper, date, drawn,
  checked, client) and a segmented scale bar of alternately filled 1/2/5 steps with marks under
  it; an empty field is left blank to fill in. On the left, the project's name (and number),
  the view's title, and what it shows with only the filled parts joined: no more "· ·", and an
  elevation no longer reads "Y = 0 mm". A drawing without a sheet number takes the next free
  one of its kind's series (plans A-1xx, elevations A-2xx, sections A-3xx, callouts A-5xx)
  instead of "TETRAGON". A plan's orientation mark, where the site has no map origin, reads
  "Project north" instead of "local Y". New optional fields, left out of files when empty:
  a project's `client` and `number`, a drawing's `checked_by`. The showcase numbers its
  elevations A-201 and A-202 and its section A-301.


- **Dimension chains add up to the overall**: a plan's facade chain runs from outer face to
  outer face, on round an L corner to the corner wall's outer face (or stopping at its inner
  one round a corner turning out), so it adds up to the overall dimension; before, it ran
  from centre line to centre line (16 000 under a "16 360 overall"). Its extension lines start
  on the wall's face, 1.5 mm off it, no longer from the centre line across the wall. Ticks are
  0.35. A vertical dimension's text reads from the right (turned -90°) whichever way its line
  runs; one running down the sheet read from top to bottom. The overall dimensions measure the
  building, the largest group of exterior walls that join one another (with its roofs and
  floors in a section or an elevation), not a garden wall or a shed beside it.

- **Technical elevations with a line hierarchy, a ground line and roof courses**: each visible
  edge takes its pen from how far apart in depth the surfaces on its two sides lie, so the
  building's silhouette is heaviest (0.5), a deep step such as a balcony or a garden wall
  before the facade 0.35, a reveal or a cornice's underside 0.25, and creases, slight set-backs
  and glazing bars 0.18 (masses) or 0.13 (joinery); elements more than 2 m behind the facade
  draw 0.18 at most. Before, every line was 0.13. A storey's walls are fused with the others',
  so no line runs across the facade where one storey's wall stands on the next. Mouldings at
  1:100 and coarser draw their outline rather than every profile edge (no more black bars). A
  0.7 ground line runs 3 m past the building at the foot of its exterior walls (of the storeys
  at and above ±0), and nothing below it is drawn: a ground slab's edge under the walls lies in
  the ground. Roofs
  of slate or tile show their courses, zinc its standing seams and brick walls their coursing,
  thin and grey, only where nothing stands in front of them; unspecified and rendered walls
  show none. Presentation elevations are unchanged.
- **Elevation tags keep off mouldings, eaves and railings**: a window's or door's mark and
  size stand where nothing of the facade does, the same way along a row of openings (the same
  sill and head): under the sill (a door's on its leaf, inside its frame) as before when that
  is clear, else over the head; failing those, mark and size on one line there, then the mark
  alone, beside the opening if need be. String courses, water tables, window hoods, gutters,
  eaves, balconies and railings, other openings, a wall standing before the facade and other
  tags count, as their projected boxes. Tags stand on a white ground instead of a halo, which
  left specks of what ran under them between the glyphs. An opening a third or more hidden by
  a wall before its facade (a garden wall) is not tagged. Plans are unchanged.
- **Sections stand on the ground and poché their cut by material**: a section has a 0.7 ground
  line at the foot of the exterior walls (of the storeys at and above ±0), stopping at the
  cut's faces, over a band of earth 1 m deep hatched under it, which leaves room for what the
  cut takes below grade (a basement, a sunk slab); the building and a cut garden wall stand on
  it. A cut stair is pochéd grey like a material, not white. Cuts are hatched by material:
  walls as brick (as before), floor slabs and concrete stippled, stairs, roofs and timber with
  a grain along their long sides (each leg of a roof's ridge its own way). Each cut's own outline is thin (0.18) and one outer outline
  (0.45) runs round walls, floors, roof and stairs where they meet, so their junctions are no
  longer doubled. What lies within 1.5 m beyond the cut draws 0.25, further back 0.13. Plans and
  phased sections are unchanged.
- **A stacked stair is drawn once**: on a level a stair climbs to, the stair from below is
  drawn by its symbol only, not also as its real treads seen through the floor's opening
  (which drew every line twice, 0.35 mm apart at 1:50). Nothing of it is drawn inside the
  flight going up from that level, its DN walk line ends on the landing instead of at the UP
  arrow's break, and lines that landings, runs and the stair below share are drawn once, solid
  over dashed. Every walk line starts at a dot, the break line has a zigzag and is heavier
  (0.3), and UP and DN stand clear of section lines, the floor opening's edge and the stair's
  lines. `stair_arrival` takes the flights it lies under (`stair_footprints`); without them it
  draws as before.
- **High windows show in plan**: a window whose sill is above the plan's cut (a bathroom's
  high window) is drawn where the cut wall has it, its jambs and glass line dashed as overhead
  (DXF layer A-GLAZ); before, the wall showed solid under its tag.
- **Window tags clear of fixtures**: a window's mark in plan stands inside its wall unless that
  spot lies on a fixture (a bath or a shower under the window, a worktop): then it stands
  outside, off the fixture's lines.
- **Labels mask what runs under them**: room names carry a white halo on every sheet, not only
  on presentation sheets, so ceiling grids, hatches and stair arrows don't run through them.
  Window and door tags' halos are wider (1.2 mm), clearing string courses and frame lines.
- **Door marks keep off their swings**: in plan a door's mark stands beside its wall on the side
  its leaf doesn't swing into, clear of the arc; a window's stays on the inside.

### Workbench

- **Component places form families.** Revit's Place a Component (CM) lists the library's
  form families (Revit's loadable Generic Model) beside doors, windows and balconies: the
  family's outline follows the cursor, Space turns it 90° and a click places it there.
- **Create Detail Family in the workbench** (Annotate › Detail › Component's menu, its own
  icon): two corners of a window round a view's detail lines and filled regions save them as
  one of the project's detail families, named in a dialog, its insertion point the window's
  middle. Component's Type Selector then lists it. Live edits (`tetragon apply`) now carry
  `detail_families`. Checked in a real FreeCAD window by
  `scripts/verify_detail_families_ui.FCMacro` (11 checks, twice).
- **Detail Group in the workbench** (Annotate › Detail › Detail Group, a split button as
  Revit's). A click starts Place Detail Group: the Options Bar's Group and Rotation, the
  copies previewed at the cursor, and a click places one in this view or any seen the same
  way. Its menu's Create Detail Group takes two corners of a window: the detailing wholly
  inside it (not tags or keynotes) becomes a group, named in a dialog, its origin the window's
  middle. With a grouped annotation selected, Modify's Update Group rebuilds the group's other
  instances from it and Ungroup frees it. Each command has its own icon. Checked in a real
  FreeCAD window by `scripts/verify_detail_groups_ui.FCMacro` (18 checks).
- **Legends in the Project Browser**: as Revit's, a Legends group after Views lists each view's
  legends and, with a keynote table, the Keynote Legend by sheet; each drags onto an open sheet,
  placed with its top left where it is dropped, and a placed legend drags on its sheet to move,
  as views and schedules do.
- **Modify Sub Elements**: as Revit's (a selected floor's Modify | Floors › Shape Editing):
  click near a floor's corner on this level and it stands at the Options Bar's Elevation above
  the floor, which warps through its corners (`Slab.vertex_offsets_mm`); Elevation 0 puts it
  back. Refused, with the reason, on a floor sloped by Defines Slope or laid to drains.
- **Schedules dragged onto sheets**: as in Revit, a schedule's row in the project browser
  drags onto an open sheet of views and is placed with its top left where it is dropped; a
  placed schedule drags on the sheet to move it, as a view does
  (`sheet_composition.schedule_rects`).
- **Drain and Door Panel tools**: Architecture › Build › Drain (also Shape Editing › Add Drain
  on a selected floor) sets a floor's drain where it is clicked, the Options Bar's Depth its
  fall, and a click on it takes it away; Door Panel turns the clicked bay of a curtain wall into
  a glazed door (Single or Double in the Options Bar), or glass again. Refusals say why.
- **Trees, hedges and lawns placed in the workbench**: a Massing & Site tab (Revit's) with
  Model Site › Tree, Hedge and Lawn, as Vectorworks' Plant tool and Landscape Area. Tree takes
  its species and crown radius in the Options Bar and plants one per click; Hedge is sketched
  along its line (Enter or Finish), its width in the Options Bar; Lawn closes its outline on
  its first point. The Options Bar's Remove makes a click take one away. The live ground-floor
  plan draws them (canopies, hedge bands, lawn outlines), and each is one undoable edit.
  `tetragon apply` and MCP `apply_building_changes` take `trees`, `plantings`,
  `remove_trees` and `remove_plantings`.
- **Visibility/Graphics per view in the workbench**: in a project view opened live,
  Visibility/Graphics (VV) shows Visible and Halftone per category and saves them with the
  view's drawing (a view with a template shows the template's, with Remove Template), and Hide
  in View / Unhide in View (EH, EU) save to the view's hidden elements. Each view applies its
  own when it comes in front (`tetragon_graphics`): what it hides is hidden, its halftone
  categories are see-through, and the plan's cut fill, door swings and stairs follow (hidden
  left out, halftone cut halfway to white); what the last view hid shows again, while what
  the user hid otherwise stays hidden. Live tags of hidden elements are left out on views
  and sheets. GUI QA `scripts/verify_view_graphics_ui.FCMacro`.
- **Grips (Revit's direct manipulation)**: select one element and blue grips show beside its
  temporary dimensions. Drag a wall's end (a corner's other wall comes with it; walls
  T-joined into it run to its new line; its openings stay put), a door's or window's middle
  along its wall, or a floor's, ceiling's or footprint roof's corner; click a door's flip
  arrows to Flip Facing or Flip Hand. Wall ends and corners snap; a pinned element refuses;
  each drop is one edit (one undo). Logic in `tetragon.grips`; GUI QA
  `scripts/verify_grips_ui.FCMacro`.
- **Live tags in the workbench: Tag by Category, Tag All and Tag on Placement**: Tag by Category
  now places a live tag (`placing.tag`) that shows the element's mark as it is now and follows
  it. Annotate › Tag › **Tag All** asks for the categories (Revit's Tag All Not Tagged; doors and
  windows ticked) and what the tags show, then tags everything untagged on the plan in one edit.
  The Door and Window tools have **Tag on Placement** in the Options Bar (on, kept between
  uses): the plan in front tags the new opening in the same edit. An opening's tag stands
  clear of its wall by default (`dimension_refs.default_offset`: a window 400 outside its
  exterior face, a door 400 past the other face), also for `tag_all_in_view`, and tag text
  is centred on its point. GUI QA: `scripts/verify_tags_ui.FCMacro`.
- **100 % icon-system coverage and contextual tab polish**: aligned the remaining
  `ribbon-reveal-hidden` and `ribbon-create-similar` icons to the odd pixel grid and enforced
  `icon_system.broken(referenced()) == {}` across every referenced icon in the test suite.
  Added contextual selection tabs for ceilings (`Modify | Ceilings` with Edit Boundary) and
  windows (`Flip Hand` beside `Edit Family`), and wired `CeilingTool`'s Sketch mode into the
  contextual Draw panel (Line and Rectangle, with Finish/Cancel Edit Mode).
- **Only the ribbon on top**: FreeCAD's standard toolbars (File, Edit with the FreeCAD
  document's Undo and Redo, Workbench, View, Structure, Macro, Help) are left out of the Tetragon
  workbench, as Revit has only its ribbon; FreeCAD shows them again in any other workbench.
  When FreeCAD's workbench switcher was one of them, the ribbon has one in its corner.
- **Properties gets half the column** over the project browser, as in Revit; it had two or three
  rows' height.
- **Pin and Unpin** (PN, UP; Modify › Modify): a pinned element isn't moved, rotated, mirrored,
  aligned, offset, trimmed, split, reshaped by Edit Boundary or a temporary dimension, or
  deleted, until it is unpinned; nor is one a move would drag along (a wall joined to a moved
  one). Its name, type and other properties still change, as in Revit. Copies aren't pinned.
  Properties shows *Pinned* for a pinned element, and unticking it unpins. Saved as the
  element's `pinned: true`, left out when unpinned, so older files read and write as before.
- **Create Similar** (CS; Modify › Create): the selected wall's, door's, window's, floor's,
  roof's, dormer's, column's, railing's or ceiling's tool starts with its type in the Type
  Selector.
- **Reveal Hidden Elements** (RH; View › Hide in View, and the View Control Bar): the model's
  hidden elements show in magenta, to be selected and unhidden (EU); RH again hides those
  still hidden. Hiding while it is on keeps an element shown in magenta.
- **Window flip**: Flip Hand mirrors the selected windows' panes (bay widths, glazing bars and
  each pane's own bars swap sides), as Revit mirrors a window family; Flip Facing still takes
  doors only, for a window faces its wall's exterior. The panel is *Doors & Windows*.
- **On the ribbon**: Isolate Element (HI) and Hide Category (HC) join Temporary Hide/Isolate;
  Hide in View (EH), Unhide in View (EU) and Reveal Hidden Elements have a panel of their own.
- **Keys for Floor (FL), Roof (RF), Ceiling (CE), Section (SC) and Elevation (EV)**, which
  Revit leaves without; Customize changes them.
- **Revit's contextual tab and Draw panel**:
  - While a tool runs, a tab after Modify, marked in green, comes to the front: "Modify |
    Place Wall", "Modify | Place Floor"…
  - Its **Draw** panel holds the ways that tool draws, the current one pressed:
    - Wall: Line, Rectangle (four walls round two corners, anticlockwise so their exteriors
      face out, along the Location Line) and Pick Lines (a wall on a clicked face, centre line,
      jamb or grid);
    - Floor: Line, Rectangle, Pick Lines (lines clicked round it, Enter or Finish) and Pick
      Walls;
    - Roof: Rectangle and Pick Walls;
    - Detail Line and Filled and Masking Region: Line and Rectangle.
  - Sketches get **Finish Edit Mode** and **Cancel Edit Mode**.
  - With no tool running, a selection's tab follows it: "Modify | Walls" (Attach and Detach
    Top/Base, Wall Joins), Doors (Flip), Floors and Roofs (Edit Boundary, Defines Slope),
    "Modify | Multi-Select" for several categories. It goes when the selection does.
  - The Options Bar's Pick Walls and Draw follow the panel, and the panel follows them.
- **More of Revit's Modify tools**:
  - **Copy ▸ Multiple** (Options Bar) keeps the start point: each click places another copy,
    until Esc.
  - **Rotate ▸ Copy** turns a copy and leaves the selection where it was.
  - **Mirror - Pick Axis** (MM; Mirror ▾): click a wall's face or centre line, a jamb or a grid
    to mirror about; Copy is on by default.
  - **Radial Array** (Array ▾): click the centre and two rays. Number counts the members; Move
    To: Last spaces them to the end ray, a full turn round it; 2nd sets the second.
  - **Trim/Extend Single Element** and **Multiple Elements** (Trim/Extend ▾): click a boundary,
    then the part to keep of a wall (each wall, with Multiple). It runs to where its centre line
    meets the boundary, its doors and windows staying put. A pinned wall is refused.
- **Ribbon icons drawn to one system**: every command's icon in the ribbon, its menus and
  FreeCAD's Customize dialog is redrawn so it shows what the command does. Blue (#0070FF,
  always solid) is what the command makes or changes: a wall's top face, a door's swing, a
  dimension, the element after a move. The ink is the theme's text colour at 100 %, 45 % or
  20 %. Solids are 2:1 isometric, plan and elevation signs stay flat, and every orthogonal edge
  lands on the pixel grid at 32 and 16 px. App commands (Modify, Undo, Redo, the zooms) draw no
  blue. Component, Dormer, Ceiling, Gutter, Sweep, Room, Ceiling Plan, Callout, the
  hide/isolate family, Rotate, Trim/Extend and Audit have new drawings. File names and
  commands are unchanged; `tests/icon_system.py` states the rules and the `test_icons_*`
  tests apply them.
- **Fixture tool** (Architecture › Build › Component ▾ Fixture), as Revit's casework and
  plumbing fixtures: the Type Selector lists the project's fixture types, then a counter, tall
  unit, sink unit, hob, WC, basin, bath and shower at their standard sizes. Near a wall the
  fixture's back goes to the wall's face, square to it, and within a snap its side goes to a
  corner or to the unit beside it on that face, so a kitchen's units run on. Elsewhere it
  stands where clicked and Space turns it 90°. A tick marks its front. Create Similar (CS)
  takes fixtures too.
- **Sketch Ceiling**: the Ceiling tool's *Sketch* check box draws a ceiling's boundary point by
  point (the first point again or Enter finishes it), beside Automatic Ceiling's click in a
  room. **Edit Boundary** takes ceilings as it takes floors.
- **Room numbers**: a room has a `number` (Revit's Number), left out when blank so older files
  read as before. The Room tool numbers each room it places on from the last one's ("1", "2";
  "101", "102"; "1.09", "1.10"), the plan's room tag shows it under the name, and the Room
  Schedule lists and edits it. Sheets' room labels are unchanged.
- **Selection as Revit selects**, while no tool runs:
  - **Selection box**: dragged left to right, a window takes what lies wholly inside it (drawn
    solid); right to left, a crossing takes what it touches (dashed). Ctrl adds to the
    selection and Shift takes out. A plan tests its level's elements by their plan outlines,
    leaving out what lies over its cut (ceilings); other views use the elements' boxes. A
    plain click still goes to FreeCAD as before.
  - **Tab** steps through what lies under the cursor: the nearest element, a wall's chain of
    joined walls, then what lies behind. In a plan it keeps to the plan's level.
  - **Filter** (Modify › Select): keep the ticked categories of a selection, with counts.
  - **Select Previous** (Ctrl+Left) selects again what was selected before.
  - **Select All Instances ▾ Visible in View**: the type's instances the view in front shows (in
    a plan, on its level).
  - **Properties for a mixed selection**: a drop-down of Common and each category with its count
    narrows what the palette shows and edits, as Revit's does.
- **Snapping as Revit snaps**:
  - Wall faces snap as well as centre lines: a face's ends (the wall's corners) and where faces
    meet (a room's inner corner). A point on a wall goes to the nearer of its face and its
    centre line.
  - The edges of floors, columns, fixtures, railings and outline balconies on the level snap
    at their corners and midpoints and along them ("nearest").
  - From the last point: the foot of a perpendicular to a line, and a line's extension up to
    6 m past its end, with where a 15° direction meets that extension.
  - Revit's snap overrides set what the next click takes: SE endpoints, SM midpoints, SI
    intersections, SN nearest, SP perpendicular, SO the point as picked, SS back to normal.
    An override reaches three times as far.
  - Shift keeps a point square to the last one (orthogonal). Tab steps through the snaps in
    reach, best first.
  - New snap marks for perpendicular and extension.
- **Hosts by name**: a window's or door's Host in a schedule, and the detail beside its mark
  in the project browser, give its wall's name when the wall has one ("Street facade"), else
  its id as before.
- **Ribbon buttons grey out**: a ribbon button, or an entry in a split button's menu, follows
  its command's enabled state as FreeCAD's own toolbars do (Package while a package runs). A
  greyed-out icon is one grey: its ink and its blue both take the theme's ink, faded as one to
  35 %.

### Rendering

- **`blue-hour@2`**, metered to a luma of 0.30: at the profile's 0.38 the Rådhus's front
  clipped 11.9 % of its frame, nearly all of it the horizon's blue; at 0.30, 0.7 %, passing
  every gate. `@1` is unchanged. A look override may now set `exposure_target` alone: it was
  refused before the look was resolved (`docs/rendering.md`, Blue hour's horizon).
- **Photo-matched renders**: `render_from_photo(project_id, build_id, collection, item_id)`
  renders the build from a Skråfoto oblique's own camera, under the sun at the photo's date
  and time. The camera stands at the photo's perspective centre, aimed through the building's
  walls, with a lens matched to the angle the photo window spans. The result is the photo
  window, the render, a 50/50 overlay, the mean luma difference and the photo comparison
  (`docs/rendering.md`, Photo-matched renders). `camera_sensor_mm` narrows the sensor (a
  200 mm lens on it sees what a longer one would on 36 mm), and a far camera's clip runs past
  its target. On the Rådhus's 2025 obliques, from about 2950–2980 m with
  a 490 mm lens, the overlays fall on the photos.
- **A de-lit orthophoto ground, and `aerial-oblique@2`**: `ortho_ground_delight` (0–1)
  flattens the light baked into the site reference's orthophoto. It was taken in sun and the
  render lit it again, so its paving read near white and its shadows near black. Its albedo
  becomes 0.4^s · photo^(1 − s/2), 0.3 s more saturated. `aerial-oblique@2` sets 0.6; `@1` is
  unchanged. On the Rådhus aerial at a 300 m site reference, the pale share went from 0.238 to
  0.034 (the ceiling is 0.21), and the frame passes every calibrated aerial gate
  (`docs/rendering.md`, A de-lit ground).
- **Guardrails that refuse**: `guardrails: "refuse"` refuses a render set past the
  photographic ranges before Blender runs: a sun over 1.5x, weathering over 0.5, or wider than
  f/4 on architecture. It applies with or without a look. `override_reason` says why and lets
  it through, and the report keeps the reason. The default, `"warn"`, renders and warns as
  before. The `photoreal_render` prompt asks for `"refuse"` (`docs/quality-and-speed.md`, Any
  agent gets the same quality 2).
- **Overcast and blue-hour gates calibrated on photographs**: their realism bands (mean luma,
  dark anchor, tonal range, colourfulness, pale share) now span what 104 overcast and 193
  blue-hour Wikimedia Commons photographs of north European cities measure, by the same rules
  as the street and aerial bands (`look_gates.CALIBRATION`, bands `photo-2026-12-11`). They
  moved both ways: overcast asks more tonal range and allows paler, greyer frames; blue hour
  allows a wider brightness and less colour but asks less pale. The Rådhus's overcast and
  blue-hour frames now fail only a draft gate each. `scripts/calibrate_look_gates.py` gains
  `overcast` and `blue-hour` sets; it backs off when Commons rate-limits, resumes a fetch cut
  short, measures greyscale photographs and fails when Blender does.
- **The ground photo reaches as far as the neighbours**: with `context_radius_m`,
  `prepare_site_reference` cuts the orthophoto ground from the same wide photo as the
  neighbours' roofs, as far out (at most 2048 px a side), not 55 m about the building. On the
  Rådhus at 300 m, the aerial's paleness fell from 0.38 to 0.236 (ceiling 0.21), and the frame
  runs out to the plaza, the boulevard and Tivoli. The default ground is unchanged.
- **The orthophoto ground shows in studio renders**: in the studio context the site
  reference's orthophoto lay 25 mm under the studio's own ground box, which hid it, so aerials
  stood on a cream plane. The studio ground now lies under the photo, and the photo covers its
  whole extent (the 14 m street collar only rings the street, courtyard and garden contexts'
  own ground). The Rådhus aerial's paleness fell from 0.49 to 0.38. It still fails the
  calibrated ceiling of 0.21: the photo's extent is smaller than the frame (`docs/rendering.md`).
- **summer-morning: a morning look**: the sun 12–30° up on a June morning (then July, August,
  May, September), raking the facade 30–65° off it, with auto contrast and a light haze. It
  lights the fronts facing north-east to south-east, which no afternoon or evening look
  reaches. On the Rådhus's north-east rear front, it failed one calibrated gate, the tonal
  range (0.53, a frame half clear sky), against six under `summer-golden@2`.
- **Looks say when their sun can't reach the facade**: when no time of a look's lights the
  facade as it asks (a north-east front at a Copenhagen golden hour), the look's warnings, in
  the render report and in `plan_render_shots`, say where its sun stands. If that is behind the
  facade, they say it stands in shade and the metering lifts it, bright and pale. They also
  name the looks whose light reaches it (`looks.lighting_looks`). This is the case behind the
  Rådhus's rear north shot that failed its gates under `summer-golden`.
- **summer-golden@2: auto contrast**: the golden-hour look chooses its AgX contrast per scene
  (`agx_look: "auto"`), as `summer-day@2` does. On the Rådhus's front, through `render_preset`,
  the tonal range went from 0.58 (failing the photographs' floor) to 0.65, and the frame passes
  every calibrated gate. The two rear facades, already past the floor, are unchanged.
  `summer-golden` now resolves to `@2`; `@1` keeps its own contrast. A call may also set a
  look's `agx_look` to `auto` in its own options: it was refused before the look's metered
  exposure was merged in.
- **Aerial gates judge the ground, not the sky**: the aerial profile's realism gates, calibrated
  on Skråfoto obliques that look down with no sky, read the frame less its sky (`image_metrics`'
  new `ground`, measured over the pixels the mask doesn't call sky) when the render has its
  mask; each gate row says which it read (`from`). The Rådhus iconic aerial (54 % sky) failed on
  a frame mean of 0.60; its ground reads 0.45 and passes every aerial gate. Other profiles read
  the whole frame as before.
- **Auto contrast and summer-day@2**: `agx_look: "auto"` (with `exposure: "auto"`) chooses the
  AgX look on the exposure probe: the least of Medium High, High and Very High Contrast whose
  probe reaches the profile's calibrated tonal-range floor without clipping its highlights (the
  report's `exposure.contrast` records the trials). `summer-day@2` uses it; `summer-day@1` is
  unchanged. On the Rådhus test shots the flat boulevard and plaza went from range 0.53 and 0.52
  (failing the photo-calibrated floor of 0.595) to 0.64 and 0.63, passing every calibrated gate,
  and the high-contrast courtyard kept Medium High.
- **Look gates calibrated on photographs**: the realism gates of `daylight_street` and
  `aerial_oblique` (mean luma, dark anchor, tonal range, colourfulness, pale share) now span
  what nineteen in twenty reference photographs show, measured with the render's own metric
  code: 88 freely licensed daylight facade photographs from Wikimedia Commons and 48 Skråfoto
  obliques of buildings drawn at random round six Danish city centres (`look_gates.CALIBRATION`,
  bands `photo-2026-12-10`; `scripts/calibrate_look_gates.py` fetches, measures and proposes).
  Real obliques measure colourfulness 12.7 to 22.6 (the draft floor of 28 failed them all);
  daylight photographs have a tonal range from 0.60, which most current daylight renders fall
  short of. The defect gates stay stricter than photography; the glass gates and the other
  profiles stay drafts. Reports say which gates are calibrated. Gates still only report.
- **Toposurfaces render as ground**: a toposurface's render mesh is the site's lawn (the
  look's grass), its top shaded smooth (its tessellated triangles joined at their shared
  corners, its plumb sides and bottom kept flat) so it reads as turf, not as its survey's
  triangles, and the render's flat context ground goes under it at its lowest surveyed point
  unless a terrain height is given.
- **Plain interiors for stairs and halls**: `RenderOptions.plain_interior_ids` names windows
  whose room behind is a stair or a hall; their room boxes are drawn plain, with no art, lamps
  or plants. Every other room stays as it was (its random furnishing draws are unchanged).
- **Sill lamps off by day**: the opal table lamps on some windowsills glowed in daylight
  renders; they now light only when rooms have their lights on (`lights_on`), as at dusk.
- **Series and timelapses from one scene build**: `render_series` renders several shots of
  one scene in one Blender run: views, sun times, or looks that share a scene. Each shot
  changes only the camera, the light and the tone, and Cycles keeps its synced scene between
  them. Each shot is published as its own render, and `exposure_lock: "series"` holds one
  exposure. `render_timelapse` runs the sun from one time to another and encodes an H.264
  `timelapse.mp4` with Blender's own sequencer. CLI: `render-series`, `render-timelapse`. On
  the Rådhus, three shots took 151 s as a series against 251 s apart.
- **Shots from the facades**: `shot: "street_eye"`, `"elevation"` or `"aerial_oblique"`
  places the camera from the model's facades instead of by hand: the hero facade (or the one
  holding wall `facade`), a pedestrian's corner view on the sun's side with parallel
  verticals, a straight-on elevation, or an aerial view side-lit with the horizon out of
  frame. With a look, the sun is solved to rake that facade. The report's `shot` gives the
  choice, and its options hold the placed camera.
- **Named looks**: `look: "summer-golden"` (or `summer-day`, `nordic-overcast`, `blue-hour`,
  `aerial-oblique`; `id@version` pins one) sets a photoreal render's light, glass, exposure,
  tone and finish in one option. Its sun is solved for the site: an elevation band on a month's
  evening, raking across the facade the camera looks at. The options you give win, and the
  report's `look` gives where each value came from. `tetragon looks` lists them. Looks are
  versioned JSON shipped with the package. A new `sky` option gives the physical sky even with
  a pack (`"physical"`, with `sky_air`, `sky_dust` and `sky_ozone`) or a CIE overcast sky
  (`"overcast"`). Defaults unchanged.
- **Metered exposure**: `exposure: "auto"` meters each render on a small probe render in the
  same Blender run. It bisects to the EV whose weighted median luma of sky, model and context
  reads `exposure_target` or its profile's (0.46 for a daylight street, 0.45 for an aerial, the
  ground weighed and not the sky). The report gives `exposure`. The final render reuses the
  probe's scene data. A number or None means what it did.
- **Glass that reads as glass**: `glass_preset` (`clear_single`, `double_low_e`,
  `reflective`; opt-in, with `photoreal`) gives the windows photoreal glazing whatever the
  weathering. Before, it came only with weathering, and its diffuse share read as paint in sun.
  Each pane is tilted at random (`pane_tilt_deg`) and bowed at its centre (`pillow_mm`), so
  neighbouring panes mirror different slices of the sky and street. `room_brightness` (default
  1) lights the rooms behind the glass. The report gives `glass`. Defaults unchanged.
- **Look gates, in report mode**: every render measures its final image (luma and its
  percentiles, clipping, range, colourfulness, the pale share and, through an object index
  pass, the model and its glass) and records it in the report's `look_gates`, against draft
  bands for its `gate_profile` (inferred from the sun and camera when not given). Nothing
  blocks, and the image is unchanged; `gates: "off"` skips it. `tetragon render-gates`
  checks a published render again against any profile. The bands are drafts until
  calibrated on photographs.
- **Renders without their scene file**: `keep_scene=False` skips saving the render's Blender
  scene (about 1 GB for a city scene), for frames, previews and pipelines that need only the
  picture; the report then has no scene file or hash. The image is written beside the request,
  not relative to the scene file. Default unchanged.
- **A city round the building**: `prepare_site_reference` takes `context_radius_m` (30–600 m;
  `tetragon site-reference --context-radius`), so aerials and long views don't run out of
  city at the frame's edge. The GeoDanmark outlines come in tiles, a capped tile split in four,
  and the roofs are coloured from an orthophoto just as wide. Renders take up to 2000
  neighbours (was 300); those past 125 m stay plain volumes. Without it nothing changes.
  `context_roof_albedo` (0.2–1, default 1) sets how much of that photographed colour a roof
  reflects: the photo already holds the sun, so about 0.55 keeps a city's roofs from going white.

- **Floodlit facades keep dark windows**: floodlights light the walls, not the glass or the
  rooms behind it (Blender light linking), so at blue hour the panes reflect the twilight sky
  instead of glowing white. Lit rooms are dimmer and warmer (2700 K), so blue hour's raised
  exposure no longer clips them to white.
- **A crowd's room round the lens**: `clear_of_camera_m` (default 20, at least 8) sets how
  near an explicit camera a crowd's figures may stand. The modelled people hold up from about
  10 m, so a wide shot can have people in its foreground.
- **Blue hour, evened out**:
  - Facade washers stand every 8 m with 95° beams, so the wash runs over the corners and the
    gaps instead of leaving black wedges between scallops. The uplights are softer.
  - Lit rooms glow amber (2700 K), not white.
  - A tower gets a second, narrower light at each face for its spire.
- **Neighbours read in storeys**: a stone string course under each storey and a deeper one
  over the ground floor.
- **Statues**: a `statue` courtyard prop is a standing figure, a man in a long coat, scaled
  to `height_m`, facing `rotation_deg`, on a base `elevation_m` over the ground (a niche's or a
  pedestal's top), cast whole in `finish`: gilt, bronze (verdigris in the folds) or stone.
- **Passers-by are people, not mannequins**: each is modelled by Tetragon: a body in
  proportion for its sex, age and build, from 1.56 to 1.93 m tall, with now and then a child
  beside an adult. The head has a jaw, a nose, a brow, eye sockets and ears, under hair in nine
  styles, some with a beard, a beanie or a cap. Clothes are worn in layers: a coat or a jacket,
  open or closed, over a T-shirt, knitwear or a shirt; jeans, pressed trousers, a skirt or a
  dress; trainers, shoes or boots. Some carry a backpack, a tote, a bag across the body, a
  phone or a coffee. Walkers are caught at real phases of a step, arms counter-swinging, and
  those standing rest on one leg, talk in pairs or look at their phones. Each is a low-poly
  cage smoothed by a Subdivision Surface at render. Skin scatters light, hair shines along its
  strands, cloth has sheen and folds, and denim and leather have their own finish. Where they
  stand is unchanged. A crowd of 150 builds in about a second.
- **Trees grow like trees**: each species grows by space colonisation to its own habit (a
  linden's ovoid round a leader, an elm's vase, a plane's dome, a birch's weeping twigs, a
  cherry in full bloom), branches tapering by the pipe model from a buttressed foot to
  centimetre twigs, the crown lumpy with sky between its masses. Leaves sit on sprays, cut to
  species silhouettes drawn in numpy and packed into the `.blend`, with veins in relief, a
  paler underside and light through them against the sun. Bark follows the species, moss on
  the north side. All procedural: no downloaded models or textures.
- **Lawns of grass blades, hedges of leaves**: lawns carry instanced tufts of real blades,
  densest near an explicit camera, with clover, daisies, mown tips and mowing stripes; hedges
  are sprays of small leaves and, in bloom, clusters of four-petalled flowers.
- **Lighter scenes**: leaves, flowers and grass are shared meshes instanced with Geometry
  Nodes. In our 54-tree benchmark with hedges and lawns, the scene takes 15 s of CPU to build
  instead of 81 s, and its render peaks at 3.8 GB instead of 12.9 GB. The instancing is off in
  Blender's viewport, so foliage and grass no longer block the report's `visibility` rays;
  trunks, limbs and hedge cores still do.
- **Traffic you could photograph**: cars are modelled, not boxed. Hatchbacks, saloons,
  estates and compact crossovers each have a smooth body with crisp panel lines: shoulder,
  sloped bonnet, raked windscreen, arches cut round the tyres, shut lines, handles and
  mirrors. Their glass sits in black surrounds over a dim cabin. Head-lamps have projector
  lenses and running lights, lit by day; tail-lamps wrap the corners. Blank Danish plates are
  white in a red border. Multi-spoke alloys sit over brake discs, and metallic paints sparkle
  under a clear coat. A new lane kind, `"mixed"`, adds panel vans and, on a lane of 80 m or
  more, one city bus; the report counts `vans` and `buses`. Cyclists ride Danish city bikes:
  step-through or diamond frames, mudguards, chain guard, carrier, lamps, kickstand, some
  with a basket, now and then a cargo bike, the riders upright. Each model is built once and
  shared and each lane is subdivided at render, so 40 cars and 40 bikes build in about a
  second.
- **Copper and zinc roofs show their standing seams**: a seam every 0.5 m, 30 mm in bump with
  a dark line beside it, on the patinated finish too, which had none. The weathered finish's
  seams were every 18 cm and 8 mm, too fine for the denoiser to keep.
- **More room round the lens**: with an explicit camera, no passer-by stands within 20 m of it
  (was 12 m) and no vehicle within 25 m (was 18 m). Nearer, procedural figures and cars read
  as models.
- **Neighbours are houses, not barracks**: with `context_windows`, each neighbour takes its
  own rhythm, bays 2.7 to 3.5 m and storeys 2.85 to 3.25 m, with windows of its own width and
  height on stone sills. Two in three have a shopfront ground floor, dark glass under a fascia;
  the rest a house's windows. A bump round each pane reads as its reveal.

## 0.7.0 (2026-12-08)

### Install

- **One line installs Tetragon**: `curl -fsSL https://tetragon.sh/install.sh | sh` puts the
  latest release in `~/.tetragon/app`, a `tetragon` command in `~/.local/bin` and the workbench
  in FreeCAD, installing uv first if it is missing, then says what is still missing (FreeCAD,
  Blender, the render packs). Rerun it to update; it needs no sudo. `site/install.sh` is the
  script.

### Workbench

- **Schedules fill in the Mark**: a window or door with no name of its own shows the mark the
  sheets tag it with, as Revit numbers them when they're placed. Marks run in natural order,
  W100 after W99.
- **The browser names windows and doors as the sheets do**: an unnamed window or door is
  listed by its mark and size (*W53 · 1200 × 1800*), not its id, which stands beside it. The
  sheets and the browser take their marks from one place (`live.opening_marks`), so W53 in
  the browser is W53 on every sheet.

### Drawing

- **Tags keep clear of what they tag**: on a ceiling plan the height tag stands under a
  room's name and area, not on them. On elevations a window's mark and size stand in the wall
  under its sill, and a door's on its leaf, with a white halo, clear of frames and bars.

### Rendering

- **Blue hour**: a sun below the horizon (an evening `sun.time` after sunset) gives the
  physical twilight sky in place of the pack's daylight HDRI, with no sun lamp and no daylight
  haze. `lights_on` (0-1) lights that share of the rooms behind the windows with a warm ceiling
  light and lights the street lamps; `floodlights` stands warm uplights on the ground (or a
  raised terrace) in front of the ground-floor windows, aimed up the facade. The report's
  `night` gives the rooms lit, the floodlights placed and the windows found.
- **Traffic**: `traffic` lays cars and cyclists along lanes at a density per 100 m:
  hatchbacks, saloons and estates in Copenhagen colours, and riders on city bikes. They keep
  their lanes and spacing on open, level road, and at dusk the cars' lights glow. The report
  gives `traffic`.
- **Nobody walks into the lens**: with an explicit camera, no passer-by stands within 12 m of
  it and no vehicle within 18 m. Up close they read as dummies and block the view.
- **Blue hour, quieter**: the uplights are softer and wider, so with the washers the base
  reads as a wash. The street lamps are brighter with a visible bulb. The asphalt's tar seams
  are thinner and matte, so they no longer mirror the floodlights as glowing lines.
- **Towers are floodlit at blue hour**: with `floodlights`, a tower is any part of the
  walls rising 15 m and more above the eaves and 3 to 25 m across. Each gets a narrow warm
  spot at each face, on the roof 5 m out and aimed up the shaft. Merlons, chimneys and
  finials are too narrow to count. `night` reports `tower_lights`.
- **Passers-by**: `crowds` scatters walking and standing figures over a plaza or a pavement
  at a density per 100 m2: alone or in twos and threes, in mostly dark Copenhagen clothes,
  1.56 to 1.92 m tall. They stand only on open, level ground, never on a bench, a kerb's edge
  or a roof, nor inside or under the building. The report gives `people`. They are meant for
  the middle distance.
- **Floodlit facades read as a wash, not a row of cones**: the uplights' beams are wide and
  fully blended, and each varies a little in power, spread, tilt and colour, as real fittings
  do. Washers across the street, 8 m up and up to 14 m out, light the wall above the ground
  floor. None stands within 5 m of the wall, so a narrow courtyard gets none. `night`
  reports them as `washers`.
- **Photoreal trees have real leaves in real numbers**: a linden's leaves are 6 to 12 cm
  across, where they were 20 cm cards, and a tree carries tens of thousands of them, round its
  twigs and over a lumpy outer shell of its crown, so crowns read as foliage, darker inside,
  instead of tufts on a visible skeleton. The leaves are made with numpy, so a denser tree
  still builds in a fraction of a second. Distant trees that share a prototype now come out the
  same from run to run (its seed took Python's per-process `hash()` of the species).

## 0.6.0 (2026-12-08)

### Modelling

- **Ceilings**, as Revit's ceiling: a `ceiling` element is a board `thickness_mm` thick over
  its `outline`, less its `openings`, its underside `height_mm` above its level (Revit's
  Height Offset From Level). It builds as an IfcCovering; sections cut it, and floor plans,
  cut below it, don't draw it; Move, Copy, Rotate, Mirror and Paste take it; the Material
  Takeoff counts its area and volume. In the workbench, *Ceiling* (Architecture › Build) is
  Revit's Automatic Ceiling: point inside walls and the ceiling a click would place shows,
  over the room they bound (the room audit's space, at the walls' faces, as Room finds it);
  its type in the Type Selector (the project's, then Revit's plasterboard and acoustic tile
  ceilings), its height in the Options Bar (2600 to start with); a room that has a ceiling
  gets no second.
- **Railings**, as Revit's railing by its sketched path: a `railing` element is a top rail
  `height_mm` above its `path` (plan points with their height above the level, so a railing
  up a stair rises with it), round or rectangular, on square balusters standing plumb on the
  path, no further apart than `baluster_spacing_mm`, one at each end and corner
  (`tetragon.railings`). It builds as an IfcRailing; plans draw it below their cut and cut it
  where it rises through; Move, Copy, Rotate, Mirror and Paste take it; the Railing Schedule
  lists its type, level, length along its path and height. In the workbench, *Railing*
  (Architecture › Circulation) sketches its path, point by point, snapped as walls are, of the
  type chosen in the Type Selector (the project's, then Revit's 1000, 1100 and 900 mm steel
  railings), and Enter finishes it. *Railing › Railing on Stair* is Revit's Place on Stair: a
  click on a stair puts a railing along each side of each run, on its side stringer (up its
  slope from the first riser, then level to the run's end), its balusters clear of the
  stringer's slope; a side a higher run stands over (the lower flight's inner side of a
  U-stair whose flights touch) gets none, as that run's own side guards it
  (`placing.stair_railings`). They are placed in one edit, so one Undo takes them back.
- **Columns**, as Revit's architectural columns: a `column` element stands on its level at
  `position`, rectangular (`width_mm` × `depth_mm`, turned by `rotation_deg`) or round
  (`width_mm` across), `height_mm` tall from `base_mm`. It builds as an IfcColumn, plans cut it
  and hatch it as walls, and Move, Copy, Rotate, Mirror and Paste take it. The Column Schedule
  lists each one's type, base level, base offset, height and volume, and the Material Takeoff
  counts its sides and volume. In the workbench, *Column* (CL, Architecture › Build) places
  the type chosen in the Type Selector (the project's, then Revit's rectangular and round
  concrete columns) by a click, at the Options Bar's height, snapped to grid crossings and
  wall ends; Space turns the next one 90°, as in Revit, rather than toggling visibility.

### Workbench

- **Live models open in Tetragon's colours.** A build has no GUI, so its file holds no view
  providers; the workbench's document observer gave them from a callback that, in FreeCAD
  26.3, runs before the file has loaded, so live models opened in FreeCAD's plain grey and only
  the elements edited since took Tetragon's colours. The live session now gives them itself
  once its model has opened (`workbench.restore_providers`).
- Live views label in a **sans-serif**: dimension values, room names and areas, markers and
  temporary dimensions were in Coin's default monospace face.
- **Properties names a window's or door's level** ("2nd floor"), as Revit does, where it showed
  the level's id.
- **The design option being edited**, as Revit's active design option: in Design Options,
  *Edit Selected* makes the option chosen the one the live model shows in its set (each other
  set its primary) and puts what is placed from then on into it; *Finish Editing* returns to
  the main model and the primaries. The model follows element by element, without a rebuild
  (`freecad_native.sync_document`'s `design`), and its tab names the option being edited.

### Drawing

- **Callouts and cropped views tag rooms as Revit does**: a room whose tag point is in the
  region is tagged there with its whole area, and a room the region only grazes is filled as
  far as it shows but not tagged. Before, a room cut by the crop was tagged with the area of
  the part left (a stair callout read "Bedroom ≈ 0.0 m²" at its edge).
- Elevations **tag only the openings they show**: the doors and windows of the envelope
  facing the viewer, not a door in an interior wall behind the facade, nor the window of a
  shed behind the building that the facade hides (its line of sight crosses a nearer wall of
  the envelope as tall as the opening). Before, every opening facing the viewer was tagged,
  so interior doors and hidden windows put labels on the facade.
- Renders **keep a neighbour in front of what the building hides**: one standing between the
  camera and a balcony the building itself hides (a courtyard balcony, seen from the street)
  hides nothing, so it stays. Before, it was cut away, and left the party wall it stood against
  bare.
- **DXF export**, as Revit's Export › CAD Formats › DXF: a build's `dxf` format (`tetragon
  build --formats dxf`, `build_project`) writes each view as `<view>.dxf` at full size in model
  millimetres: a plan in the project's x and y, so every level's plan lies over the others; a
  section or elevation across it and up in z. Lines go on AIA layers as Revit's export puts
  them: cut elements by category (A-WALL, A-DOOR, A-GLAZ, A-COLS, A-FLOR-STRS, ...),
  annotations by kind (A-ANNO-DIMS, A-ANNO-TEXT, S-GRID, A-AREA-IDEN, ...), the building as it
  stood on -E layers and what is demolished on -D, projected lines on the view's outline
  layer. Door swings and other arcs stay arcs; dashed lines get a line type at their printed
  dashes times the scale; text is TEXT at its printed height times the scale, turned and
  aligned as on the sheet. Fills are written as outlines, and raster images are left out. The
  file is DXF R12 (ASCII, ANSI_1252), which every CAD program reads. In the workbench, a
  sheet's *Export DXF…* saves its view as drawn (`tetragon.dxf`). A view's sheet SVG now says
  where its view lies on the paper (`data-view-frame`), and its dimension, room, opening and
  level labels carry classes of their own; it prints as before.
- **Callouts**, as Revit's: a view's `callout_of` makes it a closer look at a region of that
  view, the same kind of view at the same place, cropped to the region. The view it is of
  marks it on its sheet: a rounded rectangle round the region and a numbered head (its sheet
  number, or its place among the callouts) with its name. *Callout* (View › Create) takes two
  corners in a floor plan, section or elevation and saves the callout at the closest of 1:20,
  1:25, 1:50, 1:100 and 1:200 its region fits its paper at, named "Callout of <view>"
  (`placing.callout`). Deleting a view deletes its callouts, as Revit does.
- **Reflected ceiling plans**, as Revit's: a plan's `plan_mode` `ceiling` draws its level's
  ceilings above its cut (where they lie in plan, as a mirror on the floor shows them), their
  edges and openings, an acoustic tile ceiling's 600 mm grid, and each one's height tagged in
  it, with the walls it cuts; no door swings, opening tags, stairs or anything under the cut.
  *Ceiling Plan* (View › Create) is Revit's New RCP: the levels without one, each made cut
  2300 above its level (or 300 under the level above), named after it. The project browser
  lists them under *Ceiling Plans*; a live one keeps what stands above its cut up to the
  level above, its walls cut there, with no floor symbols.
- **Angular dimensions**, as Revit's Angular Dimension: an `angular_dimension` annotation is
  four model points: the vertex where two lines meet, a point on each line and a point the
  arc passes through. The arc's side of the vertex picks which of the four angles the lines
  make it dimensions, and its distance from the vertex is the arc's radius. Sheets and live
  views draw its arc with a tick across each end, witness lines from the lines out past the
  arc where it misses them, and its angle (to a hundredth of a degree) upright along the arc's
  middle. Sections and elevations measure it in their own plane. In the workbench,
  *Annotate › Dimension › Angular* takes a wall's face, a door's or window's jamb or a grid,
  then a second line, then where the arc goes, as Revit's does (`placing.angular_dimension`).
  A click on its arc selects it, Properties shows its angle, and Move, Copy and Delete take
  it.
- **Area plans**, as Revit's Area Plan: a floor plan's `area_scheme` (`gross`, Gross
  Building) draws its level's gross areas, measured as the Area Schedule measures them: each
  area's boundary violet, as Revit's area boundary lines, and a tag in it with its type and
  area. A courtyard's area is taken off the area round it, and its tag stands clear of it. A
  level whose exterior walls close no loop says so on the sheet. Live floor plans draw the
  same; Properties sets a floor plan's Area Scheme. Left out of the file when none.
- **Annotating sections and elevations**, as Revit annotates them: in a section or elevation
  view, Aligned Dimension, Text, Detail Line, Filled and Masking Region and Revision Cloud pick
  their points in the view's own plane, at its position, and save them as the model points the
  sheet projects (`placing.in_view`; the placing helpers take points in the view's frame).
  Points snap onto the view's level lines and grid lines, where they cross, and plumb above or
  level with the last point (`view_tools.section_snap`). A click selects a section's
  annotations as a plan's, and Move, Copy, Delete and Properties take them; live sections draw
  revision clouds too. Spot Elevation, Angular Dimension and Tag by Category say they work in
  floor plans. Plans place their annotations as before.

### Rendering

- Renders **build their scene several times faster**. A 960 x 540 preview of a 1,010-element
  building with 81 neighbours and a furnished courtyard went from 375 s to 81 s: glTF street
  props import into an empty scene of their own (the importer walked every object of the render
  scene per asset), metre UVs are computed with numpy (identical to the old per-loop basis), and
  hedges, lawns and foliage set their materials in one call. Each render's report gives
  `timings_s` (scene, save, render).
- **An HDRI whose sun is hidden** (low in haze, behind cloud) gets a clear sky's sun at the
  asked elevation, scaled to the HDRI's own sky light and reddened by the air mass; it used to
  get almost none, and the model stood in shade under a sunny sky. The report's `sun_source`
  says which.
- Render pack **copenhagen-summer-v1**: a central European summer sky, hand-made red brick,
  natural slate and large concrete slabs, all CC0 from Poly Haven with sources and hashes.
- **Neighbours take their roof colour from the orthophoto**: `site_reference` reads each
  context building's `roof_color` from the brighter half of the photo inside its roof, and
  `ContextBuilding` takes a `roof_color` and `wall_color` that replace the seeded palette.
- Photoreal renders gain botanical street trees (`linden`, `elm`, `plane`, with branching,
  bark and translucent leaves), more street furniture (`cargo_bike`, `bollard`,
  `traffic_light`, `cafe_set`, `flagpole`, `kiosk`, `zebra_crossing`), procedural paving,
  asphalt, brick and slate with per-unit variation, dormers, awnings and varied windows on near
  neighbours, and room boxes clamped inside narrow turrets.
- Weathered slate keeps a sparse, muted lichen; it painted khaki camouflage over whole roofs.

### Schedules

- The **Material Takeoff counts roofs**, as Revit's: a roof's area is its sloped top, each
  slope's plan area out to the eaves' overhang over the cosine of its pitch (a flat roof its
  plan), and a mansard's or cut-off roof's slopes each at their own, cut where the slope
  changes as the builder cuts them (`schedules.roof_area`). Its volume is that area times its
  thickness. Dormer and skylight openings aren't taken off yet.

## 0.5.0 (2026-12-07)

### Modelling

- **Round-headed windows**, as Revit's arched window families: `Window.arch_rise_mm` gives a
  window a circular head rising that much over its spring line (half the width: a
  semicircle). The frame follows the head; the top row's sashes, glass and bars are cut to
  the frame's inner arch, each sash keeping its band along it; the wall stays whole in the
  spandrels and the IFC void follows the arch, as an arched door's do. The head stays in the
  top row of panes. Left out of the file when 0, so older windows are unchanged.
- **Cased openings**, as Revit's Door - Opening: a door of `door_type: "opening"` is the hole
  through its wall in its frame, without a leaf. Plans and live views draw no swing for it,
  the opening schedule lists it with no leaves, and the Type Selector names it "Opening 900 x
  2100 mm"; the Door tool offers that type built in. With phasing, a new opening knocked
  through an existing wall is one of these, new.
- **Design options**, as Revit's: alternative designs for parts of a building in one
  project. `Project.option_sets` holds each set's options and its primary one, and
  `design_option` puts an element in one (left out for the main model, so older files are
  unchanged). A set's options may stand in each other's place; a door or window is in its
  host's design. A build, its schedules and checks and the live model make the main model and
  each set's primary option (`tetragon.design_options.state`), with phasing applied within
  it; `build_project` and `create_proposal_package` take `design` ({set: option}) to make
  another (CLI `--option SET=OPTION`), and the report and manifest name the design.
  Agents: `set_option_set`, `set_design_option` (Add to Set), `make_primary_option`,
  `accept_primary_option` and `delete_design_option`, on MCP and the CLI (`option-set`,
  `design-option`, `make-primary`, `accept-primary`, `delete-option`). An element's option
  is its own, never its type's; Properties shows it, read-only, under Identity Data.

### Drawing

- **Room Color Fill**, as Revit's color schemes: a floor plan's `color_scheme` ("name" or
  "department") fills each room on its level in its value's colour, under the walls, with a
  Color Fill Legend of the values it shows and their areas. A value takes one colour across
  the project. Rooms take Revit's `department`. Presentation plans tint their room washes
  instead of white. Properties sets a floor plan's Color Scheme. Plans without one draw as
  before.
- **Revisions**, as Revit's Sheet Issues/Revisions: `Project.revisions` lists them in
  sequence (number, date, description, issued); a `revision_cloud` annotation rings what one
  changed, scalloped outward and tagged with its number, on sheets and in live plans; each
  sheet's title block carries a revision schedule of the revisions clouded on its views and
  those it names (`revisions` on a drawing or sheet, Revit's Revisions on Sheet), and shows
  the latest as its revision unless `revision_label` is set. Agents: `set_revisions` (CLI
  `tetragon revision`). Projects without revisions draw as before.
- **Dimension strings**, as Revit's continuous Aligned Dimension: a dimension annotation
  takes any number of references along one line, in order, and draws a segment, with its
  witness lines and label, between each pair on sheets and in live views. In the workbench,
  Aligned Dimension (DI) saves the dimension at the second click as before, then each
  further click adds a reference to the string, squared onto its line (Esc ends the string).
  Agents add one with `placing.dimension_added`, or pass the points to `annotate`. Properties
  shows a string's overall value and each segment's. Two-point dimensions are unchanged.
- Live views of sections and elevations measure and draw a dimension in the view's plane;
  they measured only its plan length before.

### Schedules

- **Gross areas**, as Revit's Area Plan (Gross Building): each level's area to its exterior
  walls' outer faces and its party walls' middles, BR18's measuring rule for a building's
  areas (`tetragon.areas`). A level's exterior walls are chained end to end into loops; a
  loop inside another is a courtyard, taken off. A level whose walls don't close is not
  measured, and the schedule names the walls. It is the Area Schedule (Gross Building) in the
  browser and packages (`schedules/area.csv`), and `gross_area_m2` per level in the building
  schedule. Not BR18's full etageareal: attics and basements follow their own rules.
- **Sheet List**, as Revit's: every sheet in number order, a sheet of several views and each
  view numbered to print alone, with its current revision (the latest clouded on it or named
  by it, or its own label) and that revision's date and description. It lists in the project
  browser's Schedules and goes into packages as `schedules/sheet.csv`.
- **Material Takeoff**, as Revit's: the walls' and floors' materials, a row per material and
  category with its area (net of openings and holes) and volume, totalled by volume;
  itemized, a row per element. A wall's layers count per material, a cavity wall's two brick
  leaves together; an element without layers is its own material. It opens from the project
  browser's Schedules and goes into every package as `schedules/material.csv`. Roofs aren't
  counted yet.

### Fixes

- Labels print crisp in PDFs and live sheets: a label's white halo is drawn under its
  glyphs at its width on paper. Qt's SVG renderer ignores `paint-order`, so the halo, scaled
  down to a hairline with its text run, was drawn over the letters, and PDF viewers draw a
  hairline a pixel wide, eating small text (dimension labels, opening tags) at any zoom.
  SVG outputs are unchanged.
- Phase Created and Phase Demolished are each instance's own: Edit Type no longer offers
  them as type parameters, and switching an element's type no longer copies its phase.

### Workbench

- **Design Options** (Manage › Design Options), as Revit's: a dialog of the project's option
  sets and options (the primary marked, with how many elements each holds) with New Set, New
  Option, Make Primary, Delete and Accept Primary; and **Add to Set** for the selection, its
  hosted doors and windows with it, into an option or back to the main model. Each runs the
  agents' command as one edit that Undo takes back. The live model is the main model and
  each set's primary option, so an element put in another option leaves it.
- **Revision Cloud** (Annotate › Detail), as Revit's: sketch the boundary round what a
  revision changed, point by point, closed on its first point or by Enter; the Options Bar
  picks the revision, the latest by default. It won't start in a project without revisions.
  Clouds select, move and delete in plans as other annotations do.
- **Phasing in the workbench**, as Revit's: Modify › Geometry › **Demolish** demolishes the
  element clicked in the new phase, with the doors, windows and dormers it hosts, and it
  leaves the live model (the proposal). New work isn't demolished: the tool says to delete
  it. Properties lists an element's **Phase Created** and **Phase Demolished** under
  Phasing, labelled as Revit's (Existing, New Construction, None), and setting them there
  carries a wall's phase to what it hosts. With nothing selected, it shows the view's
  **Phase** and **Phase Filter**, editable. Once a project has phases, what the workbench
  places, copies or pastes is New Construction; a project without phases places as before.

## 0.4.0 (2026-12-06)

### Modelling

- **Gutter runs**, as Revit's Roof: Gutter along connected edges. One gutter runs along a
  roof's eaves that meet: round a hip or flat roof, along each of a gable's eaves, and along
  an outline roof's eave edges between its gables. It is mitred where the eaves' gutter lines
  cross, at outer and inner corners, and FreeCAD builds it as one solid. Stop-ends close its
  free ends, and outlets go anywhere along it clear of the corners. The new field is
  `Sweep.gutter_eaves`, from `placing.eave_runs` and `placing.eave_run_gutters`. A run
  follows its roof and is deleted with it, and Split Element keeps each part on its eaves.
  Gutters without the field build as before.

### Workbench

- **The Gutter tool hangs a run**, as Revit's Roof: Gutter: point at any eave and the run of
  eaves connected to it shows; a click hangs one gutter along all of them, mitred, with
  stop-ends, and with *Downpipes* (ticked as it starts) its outlets and downpipes down the
  facade (`tetragon rainwater`). Clicking a run with a gutter hangs it again. A roof edit
  that moves a run's gutter says its downpipes stayed behind.
- **Flip Hand and Flip Facing**, as Revit's, in Modify › Modify Door: the selected doors swap
  the side they are hinged on, or the side they open to, in one edit.
- **Edit Boundary and Edit Footprint**, as Revit's (Modify › Mode): the selected floor or roof
  by footprint, or the one clicked, shows its boundary with a square at each corner and a plus
  at each edge's middle. Click a corner and where it goes, or a plus to add a corner; with
  Remove Vertex ticked a click removes one; Enter saves, Esc cancels. A roof keeps its gables
  on the edges they were on, and one whose slopes would no longer meet is refused.
- **Filled Region and Masking Region** (Annotate › Detail › Region, Revit's split button):
  sketch a boundary in a view, point by point, and fill it with a fill pattern (Solid fill,
  Diagonal up/down, Crosshatch, Diagonal crosshatch, Horizontal, Vertical, Brick, Concrete,
  Insulation) in a colour, its boundary in a line style (Thin, Medium or Wide Lines, Dash,
  Hidden Lines, <Invisible lines>); a masking region is opaque white and hides the model
  under it. Annotations of kind `filled_region` and `masking_region`, with `fill_pattern`,
  `fill_color` and `line_style` (new fields, defaulted: older projects load and build as
  before), placed by the tool, `apply_drawing_annotations` or `apply`. The live view and the
  sheet draw the same pattern lines (`tetragon.detailing`), over the model and under the
  other annotations; in a live plan, dimensions and text now draw over the cut fill.
- **Spot Elevation** (EL, Annotate › Dimension): a click on a floor, roof or other element in
  a plan marks its height there in metres, as a `level` annotation at the picked point, which
  the sheet already printed; the plan now draws it too, and a click selects it.
- **Detail Line** (DL, Annotate › Detail): lines in a view in a line style (Thin, Medium or
  Wide Lines, Dash, Hidden Lines) from the Type Selector; two clicks a line, chained on until
  Esc, or a rectangle by two corners. Annotations of kind `detail_line` (a polyline of model
  points), drawn alike live and on the sheet; Properties sets its Line Style and shows its
  Length.
- **Annotations select in a live plan** as Revit's do: a click on a note's text, a dimension,
  a line or a region's edge, or inside a region where nothing else is, selects it in blue.
  Properties shows what it has (a region's Fill Pattern, Color, Line Style and Area; a
  dimension's Value; a note's Text and Text Size) and saves an edit with the view; Move (MV)
  and Copy (CO) take it, Delete removes it, Esc lets it go.
- **Text as Revit's:** Text (TX) takes a text type from the Type Selector (2.5, 3, 3.5 or
  5 mm, 3 mm Bold, 3 mm Opaque) and a Leader from the Options Bar (No Leader, One Segment, Two
  Segments): the leader's end and elbow are clicked before the text, which may run to several
  lines. A note gains `leader`, `arrowhead` (arrow or dot), `bold`, `background` (transparent
  or opaque) and `align` (left, center, right), all defaulted: a plain note prints exactly as
  before. Live, a note is drawn at its size on paper times the view's scale, where its sheet
  prints it (it had been screen-sized and centred on its point, while the sheet set it left
  of it); a double-click edits its lines in place, and Properties sets its alignment, bold,
  background and arrowhead.
- **Icons for Duplicate View, Elevation and Place View:** Duplicate shows a view and its copy
  in front, Duplicate with Detailing the copy with a dimension in it, Elevation Revit's
  elevation marker turned to a building, and Place View a view going onto a sheet. They had
  been copies of Copy, Section and Sheet.
- **Properties rows fit their boxes:** every row of the Properties palette and Type
  Properties is as tall as its tallest editor, so View Scale's and Detail Level's boxes no
  longer overlap the row below.
- **Delete views and sheets from the Project Browser**, as Revit's: Delete in a view's or
  sheet's right-click menu, or the Delete key with views or sheets selected. A deleted view
  leaves the sheets it sat on, a sheet left without views stays, empty, and a deleted sheet of
  views leaves its views; a view's own sheet is the view. Their open windows close, and
  Ctrl+Z puts them back. `apply` takes `remove_drawings`, in the CLI and over MCP, where
  `apply_building_changes` also takes `remove_sheets`.
- **Section and elevation markers in floor plans**, as Revit draws them: each section's line
  across the model with a head at each end, its arrow the way the view looks, and each
  elevation's marker outside the side it looks at, named by their views. Live floor plans and
  the build's working plans draw them; presentation plans only with
  `presentation.show_view_markers`. They stand in a plan's margin and change none of its
  extents. In a live plan, double-click a head to open its view.
- **Crop Region**, as Revit's: a view's Properties have Crop View and Crop Region Visible.
  Turned on, a view takes a crop region 1000 mm round the model; while it shows, drag its
  edges to move them. A cropped view is clipped to it, live and in the build's drawings and
  sheets: elements are cut at its edge, and grids, swings, stairs, tags, room names and
  dimension chains follow it. Section and elevation markers follow a cropped view's region.
  The new drawing fields (`crop_view`, `crop_region_visible`, `crop_region_mm`) stay out of
  files until set, so older projects load and build unchanged.

### Phasing

- **Existing, demolished and new work, as Revit phases it.** Elements have
  `phase_created` and `phase_demolished`, views a `phase` and a `phase_filter` with Revit's
  defaults, so one model draws the building as it stands, the demolition plan (New
  Construction, Show Previous + Demo) and the proposal. A build's model, IFC and audits are
  the proposal; the building as it stood is built on its own where a view draws from it.
  Existing elements draw halftone and demolished ones dashed, hidden where the building as
  it stood hides them. Projects without phases read, build and draw as before.
  (`tetragon.phasing`; the workbench comes next.)
- **A phased package holds each phase.** The standard views add the building as it stands
  (sheets E-) and the demolition plans and facades (D-: New Construction, Show Previous +
  Demo) to the proposal's (A-). Schedules are the proposal's, with the building as it stood
  under `schedules/existing`; the manifest lists each phase's elements. The IFC carries
  IFC4's renovation status (`Pset_<Class>Common.Status`: EXISTING or NEW), as Revit and
  ArchiCAD exchange it.
- **`set_phase` and `demolish`** for agents (CLI `tetragon set-phase`, `tetragon demolish`),
  as Revit's Phase properties and Demolish: hosted doors, windows and dormers follow their
  host, and a wall hosting new work isn't demolished until that is moved or deleted.
- **Each phase set's plans mark their own views.** The existing plan marks the existing
  facades, the demolition plan the demolition facades; the three sets' markers at one place
  were drawn as one, under all three names, and the longest ran off the sheet. The clash
  audit of a phased build, and its reuse of an earlier one, now read the model as the
  proposal: they refused a build with a demolished element ("inventory mismatch"). Both
  found by packaging a phased model made from an address.

### From an address to a model

- **Project North:** a model made from an address stands square to its main walls, as Revit
  draws on Project North. Its axes used to lie on the map grid, so almost every building's
  plans stood askew on the sheet, and its elevations and sections, which look along the axes,
  saw the facades at a slant. `outline-project` now turns the axes to the main walls' direction:
  the outline's edge direction with the most wall length near it, with square edges counting
  together. The site's `north_angle_deg` records the turn, so the model keeps its place on the
  map, and the result gives it as `north_angle_deg`. `--grid-axes` (MCP `grid_axes`) keeps the
  old axes. Projects already made are unchanged. The benchmark reads models through the site's
  north angle.

### For agents

- **A roof's rainwater in one call:** `add_roof_rainwater` (MCP, CLI `tetragon rainwater`,
  `rainwater.roof_rainwater`) hangs the gutter runs along a roof's eaves, with outlets at
  their ends and corners (one per 12 m by default, or given) and a hollow downpipe from each.
  A pipe goes down the facade under its eave to the terrain or the walls' foot, with a 45°
  swan neck to 30 mm off the wall. Pipes keep clear of windows, doors, balconies and other
  elements: a default outlet moves along its run to the first clear line, and one that can't
  drain is refused with a message naming the run, what is in the way and the nearest clear
  places. Ids are deterministic, and `replace_existing` regenerates.
- **Revit's modelling operations as MCP tools and CLI commands:** `add_roof_over_walls`
  (`roof-over-walls`), a roof by footprint on walls' outer faces with gables, overhang and Two
  Cut - Plumb eaves, the walls attached; `add_sweep_along_walls` (`sweep-along-walls`), a
  cornice or sweep along walls, its top at a roof's eave foot with `under_roof_id`;
  `attach_walls` (`attach-walls`), Attach/Detach Top/Base; and `set_wall_join` (`wall-join`),
  a corner's join. Walls may be given in any order (`placing.walls_in_order`).
- **`add_dormers`** (`add-dormers`): dormers on a roof from plan points, each its front's
  middle, as the Dormer tool reads a click, with width, front height, roof and window.
- **`tetragon annotate`:** the CLI upserts a view's annotations from a JSON list and removes
  others by `--remove`, as MCP's `apply_drawing_annotations` does, checked against
  `--revision`.

### Fixes

- **Rainwater on a model made from an address:** `add_roof_rainwater` refused every
  multi-storey one ("the facade's walls leave a gap"): its storeys' walls stop under the floor
  between them. Downpipes now run past such floor bands. Its gutters, tucked a quarter under a
  roof edge with no overhang, stood 37.5 mm in the walls (the clash audit flagged every eave):
  a gutter now tucks under no further than the roof overhangs. A swan neck shorter than the pipe
  is wide folded into an invalid solid; the pipe now drops straight there.
- **Dormers lower or narrower than their window:** `add_dormers` with a low front had its
  batch refused ("must fit under its eave"); the window's default sizes now fit its front.
  `tetragon add-dormers` takes `--window-width` and `--window-height`.
- **Section and elevation markers drawn over each other:** in a plan with the standard views
  (a section through the middle each way, an elevation of each side), each elevation marker
  stood on a section's line just past its head, and their names ran into each other. An
  elevation marker now stands 4 heads' radii aside of a section's line, toward the side its
  name is on. Markers also stand round the plan's own annotations (a filled region drawn for
  a terrace, a note, a detail line) and, on sheets, outside the dimension strings, as far as
  the frame leaves room.

## 0.3.0 (2026-12-06)

### Modelling

- **Wall joins** as Revit's: each wall end joins `auto`, `miter`, `butt` or `none`
  (Disallow Join), and Modify › Geometry › Wall Joins sets a corner with a click, Butt again
  swapping the wall that runs through. An exterior and an interior wall meeting at a corner
  now butt, the exterior running through; the corner's outside quadrant had been left empty.
- **Two Cut - Plumb eaves**, as Revit's Rafter Cut: `Roof.rafter_cut` and `fascia_depth_mm`
  end every eave in a plumb fascia (20 mm by default) and a level seat back to the underside.
  The Roof tool's Options Bar offers it first, and a gutter hung on the eave sits with its back
  against the fascia.
- **Wall Sweep along picked walls**, as Revit's: the Sweep tool starts with Pick Walls. Click
  the walls along the run and Enter, and a cornice or sweep runs on their exterior faces at the
  Options Bar's height, mitred where they meet and closed round a building
  (`placing.sweep_along_walls`). Untick it to click points as before.
- **Roof by Footprint with Pick Walls**, as Revit starts it: click the walls around it and
  Enter. The roof lies on their outer faces with the Options Bar's overhang, and the walls are
  attached to it, capped and raised, so a gable edge's wall becomes a gable. Outline roofs
  take an overhang (`overhang_mm`), mitred at the corners.
- **Dormers:** a `dormer` element on a roof slope: over one of its roof's eave edges, at an
  offset along it and set back from it, with its width, front height, roof (gable, hip, shed or
  flat, with pitch, overhang and thickness), wall thickness, cladding and roof materials, and
  an optional window centred in its front. It builds its front, cheeks, roof and window, and
  cuts its opening in the roof, kept live: editing, moving or deleting the dormer, or changing
  the roof, recomputes both. On gable, hip, mono and outline roofs; a dormer that would cross a
  ridge, hip, valley or the eave fails the build with a message naming it and its roof. In IFC
  it is an assembly of walls, a roof and a window filling an opening in its roof. It has a
  category, Properties, a schedule, families, and moves and mirrors with its roof. A wall may
  be capped by a dormer.

### Workbench

- **A new icon set:** every command has its own icon, drawn on one 32 px grid as Revit's
  ribbon pictograms: a wall with its layers, a door swing in a wall, a window in a wall, a roof
  over its footprint, a room with its tag, level heads, grid bubbles. Lines take FreeCAD's text
  colour, with one blue accent for what the command makes or acts on.
- **Icons in FreeCAD's menus:** the view and editing commands (Wall, Move, Zoom to Fit, Hide
  in View…) show their icons in the Tetragon menus, the Customize dialog and FreeCAD's
  toolbars, in the theme's colour.
- **Revit's small buttons on the ribbon:** secondary commands are small buttons, icon and name
  in a row, three to a column, beside the large ones: the Modify panel's twelve tools in four
  columns, Temporary Hide/Isolate, Level and Grid, Copy to Clipboard and Match Type. Large
  buttons have 32 px icons.
- **Attach Top/Base and Detach Top/Base**, as Revit's, in Modify › Modify Wall: select or click
  walls, then the roof, floor or sweep over them. Attached walls are capped by it and raised to
  reach it, so loft partitions and knee walls follow the slopes; detached, they go back to
  their level's height (`placing.attached_tops`, `placing.detached_tops`).
- **Revit's basic wall types** in the Wall tool's Type Selector, beside the project's own:
  interior partitions (100 mm stud, 120 mm brick) and exterior masonry and brick cavity walls.
- **Doors open to the cursor's side**, as Revit's face it: the Door tool sets a door's swing
  from the side of the wall the cursor is on, and draws the swing while placing.
- **Dormer** (Architecture › Build): click on a roof slope where a dormer's front goes. The
  Options Bar takes its type, width, roof and window; a placement the build would refuse is
  refused at the click with its reason.
- **Level heads you can edit:** in a section or elevation, click a level's head to rename it or
  type its new elevation, as in Revit. Its floor plans named after it are renamed; moved, its
  floor plans keep their cut above it, the level below runs up to it, walls up to it keep
  meeting it and stairs up to it climb the new height. Open views follow at once.
- **Rename from the Project Browser:** right-click a view, sheet or level for Revit's menu (Open,
  Rename…), or press F2. Rename View keeps names unique within a view type; Sheet Title edits a
  sheet's number and name, the number unique; a renamed level's floor plans named after it
  follow. Open views take the new name on their tab.
- **Duplicate View:** View › Create › Duplicate View (a split button: Duplicate, Duplicate with
  Detailing) copies the view in front, and the Project Browser's right-click menu copies any
  view. Duplicate leaves the view's dimensions, notes and tags behind; with Detailing copies
  them. The copy is named "<view> Copy 1" and opens; a view whose drawing is undone closes.
- **View properties:** with nothing selected, Properties shows the view in front, as Revit's:
  View Scale, Detail Level (Coarse draws outlines, Fine the rest), a floor plan's Associated
  Level and Cut Plane Offset (its view range), View Name and Sheet Number. The View Control
  Bar's scale is Revit's View Scale pop-up. Each change saves to the view's drawing.
- **Elevation:** View › Create › Elevation, as Revit's: in a floor plan the elevation marker
  follows the cursor, its arrow turned to the side of the building it would look at; a click
  places "Elevation 1 - a" and its view opens.
- **Place View:** View › Sheet Composition › Place View adds a view to the sheet in front, and
  a view dragged from the Project Browser onto an open sheet lands where it is dropped. A view
  sits on one sheet, as in Revit: Place View and New Sheet offer only the views on no sheet.

## 0.2.0 (2026-12-06)

### From an address to a model

- **Heights from Danmarks Højdemodel:** `tetragon heights` / `building_heights` gives ground,
  eave, ridge, pitch, party walls and a height profile across the building.
  `outline-project --heights` uses them for the model's datum, storey height and party walls.
- **Roofs over any outline:** one roof from the outline's weighted straight skeleton, with
  hips, valleys and ridges over L, T, U, stepped and angled plans. Party walls and measured
  high ends become gables.
- **Profile roofs:** `Roof.profile` holds slope breaks. Mansards and roofs cut flat at the top
  are fitted from the laser scan.
- **A storey in the roof:** where BBR counts a storey that sits in the roof, the roof encloses
  it.
- **Buildings that step down:** a lower rear wing, an annex or a lower corner section under one
  outline gets its own part, storeys and roof (`tetragon.building_parts`). The result's `roof`
  lists the parts (`roof_type: "parts"`). Parts replace one roof over the outline only where
  they lie closer to the scan, and a step read as one level-starting profile is tried in parts.
  A wall may be capped by a slab (`Wall.cap_by`), as a lower part's wall under a taller floor.
- **Storeys without BBR's count:** with `--heights`, the eave counts the storeys of a
  building BBR gives no storey count, at about 3 m a storey, with a warning.
- **Capped walls on a roof hip:** where a wall's mitred end lies on a line where two roof faces
  meet, the sliver of wall the cut left above the roof is removed, so the model builds.
- **Corners too sharp for mitred walls:** where an outline turns back on itself (a spike
  along a gutter, a slit between wings, a wedge's tip), the corner is cut square or the spike
  or slit is cut off or filled in, so the walls build. A warning gives the area. About 3% of
  outlines had such a corner, and their models failed to build.
- **Approximate roofs:** where no roof form fits the scan, the simple roof closest to it
  stands in. It is marked approximate in the result, its evidence and a warning. The hip among
  them has its pitch and flat top fitted to the scan. Where the eave was fitted to a low band
  round a taller core, too low for BBR's storeys, a flat roof at the scan's upper level stands
  in rather than none.
- **Plans** from Plandata.dk's open register (`tetragon planning` / `site_planning`): the
  adopted local plans and municipal plan framework areas at an address, with their limits
  (plot ratio, storeys, height) and documents. A project made from an address keeps them,
  warns where the building stands above a local plan's height, and its package names them.
- **Parcels** from Matriklen, in a project's own millimetres (`tetragon parcels`). A project made
  from an address keeps its parcel, and the standard site plan draws the registered plot
  boundary at a scale the plot fits.
- **Google Maps Platform, optional:** Street View toward a point (reference only) and
  geocoding, with the user's own key. The result says whether a panorama is Google's own
  imagery or a visitor's photo sphere.

### Packages and evidence

- **Grid north on plans:** a project with a map origin (one made from an address) draws an
  arrow to grid north, labelled "N (grid)", instead of the local Y mark.
- **The laser scan's warnings in the package:** the manifest and README of a proposal
  package carry the measurement's warnings (an approximate roof, an estimated storey count),
  and the project notes describe a stepped building's parts and a roof's slopes as built.
- **Proposal package:** `tetragon package` / `create_proposal_package`, and Manage › Project ›
  Package in the workbench. It builds a project into one zip:
  - the IFC and FreeCAD model;
  - the drawing set and each sheet as PDF, plans at the largest scale that fits the paper and
    elevations and sections at theirs;
  - the schedules;
  - a manifest of sources, evidence, warnings, the clash audit, the attribution and file
    hashes.
- **Address benchmark** (`scripts/benchmark_addresses.py`, `docs/benchmark.md`): random
  public addresses in six Danish cities, built in FreeCAD with IFC and scored against the laser
  scan. It compares a BBR box, a flat roof at the eave, and OpenStreetMap extrusions on the
  same buildings.
- **For agents:** `docs/agents.md` gives the route from an address to a package. A
  `massing_from_address` prompt walks it, and the README lists every MCP tool.

### Workbench

- Installs from FreeCAD's Addon Manager (`package.xml`, a top-level `Init.py`), with a setup
  command for Tetragon's Python environment.
- Move (MV) and Copy (CO) for grids and room separators, and typed lengths while drawing, as
  Revit's listening dimension.
- An outline roof shows as Revit's roof by footprint in Properties: Footprint, Edges Not
  Defining Slope, and Slope Breaks.
- Snap and pick radii in screen pixels on HiDPI displays.

### Fixes

- IFC export keeps a roof that caps walls. FreeCAD's exporter had dropped it.
- Outline roofs take each facet's heights from its eave line, so steep facets over ragged
  outlines stay planar and build.
- A sheet that fails says why, for example a view that does not fit its paper.
- Outline edges shorter than three wall thicknesses are collapsed before walls are made.
- Empty outline-roof fields stay out of saved projects.

### Platform

- FreeCAD 26.3 (OpenCASCADE 8), with FreeCAD 1.1.4 still passing.
- `filelock` 4.3.0, clearing the advisories `pip-audit` reported.
- MIT licence.

## 0.1.0

The first public version: FreeCAD BIM modelling through an MCP server, a command line and a
native workbench, with Danish address services, hashed source evidence, atomic revisions,
FCStd, STEP and IFC4 exports, and native drawing sheets.
