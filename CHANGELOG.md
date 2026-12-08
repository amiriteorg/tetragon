# Changelog

Notable changes, newest first. Tetragon follows semantic versioning while it is below 1.0:
a minor version may change behaviour, and the project file format stays readable by later
versions.

## Unreleased

### Drawing

- **Labels mask what runs under them**: room names carry a white halo on every sheet, not only
  on presentation sheets, so ceiling grids, hatches and stair arrows don't run through them.
  Window and door tags' halos are wider (1.2 mm), clearing string courses and frame lines.
- **Door marks keep off their swings**: in plan a door's mark stands beside its wall on the side
  its leaf doesn't swing into, clear of the arc; a window's stays on the inside.

### Workbench

- **Hosts by name**: a window's or door's Host in a schedule, and the detail beside its mark
  in the project browser, give its wall's name when the wall has one ("Street facade"), else
  its id as before.

### Rendering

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
