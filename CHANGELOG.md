# Changelog

Notable changes, newest first. Tetragon follows semantic versioning while it is below 1.0:
a minor version may change behaviour, and the project file format stays readable by later
versions.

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
