# Revit parity

Where Tetragon stands against Revit's main functions, as of 13.12.2026 (main after #413). Each row
names the workbench command (ribbon tab › panel) and the MCP tool or record field that covers it.

- **Yes:** Revit's behaviour, built and tested.
- **Partial:** the core is there; the notes say what is missing.
- **No:** not built.

Tetragon models what proposal packages need. Rows Revit needs for other trades are marked *n/a*.
Update this page with each parity change.

## Modelling

| Revit | Tetragon | MCP / record | Status | Notes |
|---|---|---|---|---|
| Wall (Location Line, Chain, Draw: Line / Arc / Rectangle / Pick Lines) | Architecture › Build › Wall | `Wall`, `apply_building_changes` | Yes | Curved walls (`arc_mm`), layers, top constraint |
| Stacked Wall | Wall type (Edit Type › Structure) | `Wall.stack` (`StackedPart`), `apply_building_changes`, `set_element_parameters` | Yes | Parts one above another, each its own height (the top one Variable), thickness, offset, material, colour and layers; mitred corners, openings, holes and reveals through each part; plans, elevations and renders by part (#490); the material takeoff by part, each over its own net area (#491); edited in Studio's Build-up section as rows, top part first, with Material, Height (Variable), Thickness and Offset (#492). doors and windows (frames, head arches, sills, holes) set in the part at their middle height, on its own faces (#493); Type Properties' Edit… opens the same editor (#494) |
| Wall Joins (Butt / Miter / Disallow) | Modify › Geometry › Wall Joins | `set_wall_join` | Yes | Curved walls mitre on their true faces to straight and curved walls (#259, #262). Curved butt joins use the tangent line |
| Attach / Detach Top/Base | Modify › Modify Wall (Options Bar: Base) | `attach_walls` (`end`), `Wall.cap_by`, `Wall.base_by` | Yes | Top: capped by a roof, floor or sweep and raised to it. Base (since #489): standing on one, lowered to it, following its top surface |
| Flip (wall facing) | Modify | `flip_elements` | Yes | |
| Curtain Wall | Wall type; Door Panel, Curtain Panel | `Wall.curtain`, `set_curtain_panel` | Yes | Grid, mullions, door panels (#254, #256), and Revit's System Panel Solid and Empty System Panel by bay or by cell (Curtain Panel). The grid follows the type's Layout along and up the wall (`curtain.u_layout`, `v_layout`): Maximum Spacing, Fixed Distance (the remainder last) or Fixed Number (`u_number`, `v_number`), or lines placed by hand at given distances (`curtain.u_lines_mm`, `v_lines_mm`: Revit's Curtain Grid on a type whose Layout is None). The workbench's Curtain Grid (Build panel) clicks grid lines in, or takes the nearest away (Remove): vertical ones along a wall in plan; in a section, elevation or 3D view, vertical or horizontal (the Options Bar's Line) where the click meets the wall. Mullions rectangular or circular (`curtain.mullion_profile`). A curtain wall drawn along a straight basic wall cuts its own opening through it (Revit's Automatically Embed). Where curtain walls meet at a corner they join as an L on one edge mullion, or on one of Revit's corner mullions (`curtain.corner_mullion` the same on both, sized by `corner_mullion_mm`): Quad, a square post; L, legs along both walls, the panels meeting their ends; Trapezoid, a side square to each wall, the panels meeting them; V, a leg square to each wall across its end, the two meeting in a V on the inside, the panels meeting the legs' sides |
| Curtain System by Face; In-Place Mass | Massing & Site › Model by Face › Curtain System; Conceptual Mass › In-Place Mass | `add_curtain_system`, element kind `curtain_system`; `add_in_place_form` `mass` | Yes | A curtain grid on flat faces of an in-place form or mass (its sides and top; a blend's flat sides): equal bays and rows no larger than the spacings, mullions on every line and round each face, glass between, trimmed to non-rectangular faces; it follows its form and goes with it. A mass is seen through in the workbench and stays out of drawings, renders and exports. Solid and Empty panels on whole cells (Curtain Panel, `set_curtain_panel` with `face`); door panels of one or two leaves in an upright side's bay, up to its first grid line at 2000 or more (Door Panel, `set_curtain_panel` `door`), swinging in plans as a curtain wall's do. On a revolution's upright curved side (a drum), flat facets each within 25 mm of the curve (`round:K`, or `round` for all), a bay or more each. In the workbench a click by a drum's side picks its facet there, for Curtain System, Curtain Panel and Door Panel |
| Wall, Floor and Roof by Face (Mass Floors) | Massing & Site › Model by Face › Wall, Floor, Roof | `add_by_face` (element `wall`, `floor` or `roof`) | Yes | Walls of a type on a form's or mass's upright sides, their Location Line on the face, exterior out, neighbours meeting at its corners; a floor at each level the form spans (below its top), its boundary the form's section there (a blend's interpolated). A flat roof on the form's top, its underside on it, no overhang; or on a blend's sloped sides, each at its own pitch (`edge_pitches_deg`, a weighted skeleton), rising along them over its base, flat over the top, its underside on every face (Roof by Face's Faces: Sloped Sides); or on a revolution's curved top (a dome or a cone), faceted round its axis, each facet's middle on the face and its corners within 25 mm of it, the profile's knees following the curve; where it steps straight or steeply up (a lantern on a dome; any stretch at 80° or more, a dome's steep foot or a spire), a roof per tier, the lower with an opening the step stands through, the steep stretch the form's own face. Each records its form and face (`by_face`); Update to Face (Model by Face › Update to Face, `update_to_face`) remakes the selected ones from the form as it is now, keeping their ids, types and openings (a stepped revolution's hole for the step remade with it). On a revolution's upright curved side (a drum), two curved walls, each a half circle (faces `round`, or `round:0` and `round:1`), their Location Line on it, joining at their ends. In a revolution, a floor at each level it spans, its boundary the circle of its profile's widest radius there, faceted within 25 mm |
| Wall Sweep | Architecture › Build › Sweep | `add_sweep_along_walls`, `generate_sweep_profile` | Yes | |
| Wall Reveal | Modify \| Walls › Modify Wall › Reveal | `add_wall_reveal`, `Wall.reveals` | Yes | Horizontal and vertical, rectangular, V or round, on straight basic walls |
| Floor (sketch, Pick Walls, Edit Boundary) | Architecture › Build › Floor | `Slab` | Yes | |
| Floor: Defines Slope / slope arrow | Defines Slope | `Slab.slope` | Yes | |
| Floor: Shape Editing (Modify Sub Elements: corner heights) | Modify \| Floors › Shape Editing › Modify Sub Elements | `Slab.vertex_offsets_mm` (`set_element_parameters`) | Yes | A click near a floor's corner stands it at the Options Bar's Elevation, the whole floor warped through its corners at its thickness (triangulated, or one ruled surface for a ramp's two rails); 0 puts it back. Not on a sloped or drained floor. No edges or added points |
| Floor: Shape Editing (Add Point, falls to a drain) | Shape Editing › Add Drain, Build › Drain | `Slab.drain`, `Slab.drains` | Yes | One drain or up to 20, each at its own depth. One drain that sees every edge makes the fan of falls; otherwise the outline is triangulated with the drains as its points, as Revit's shape editing points join them. A click adds a drain and a click on one takes it away. Where no drain reaches, a plane stays flat, as in Revit |
| Ceiling | Architecture › Build › Ceiling | `Ceiling` | Yes | |
| Roof by Footprint (slopes, gables, Edit Footprint) | Architecture › Build › Roof, Defines Slope | `Roof`, `add_roof_over_walls` | Yes | Hip, gable, shed, mansard, and straight-skeleton outline roofs |
| Roof by Extrusion | Architecture › Build › Roof by Extrusion | `add_extruded_roof` | Yes | Barrel, gable, shed or any eave-to-eave line, run straight; built as a sweep, its planar slopes marked on roof plans with arrows and pitches as a roof's (a barrel's curve has none, as in Revit); openings (Opening › Vertical and By Face, `cut_roof_opening`) cut it as voids it is cut by: straight down, or square to the slope under the opening |
| Dormer and dormer opening | Architecture › Build › Dormer | `add_dormers` | Yes | |
| Gutter / Fascia (roof edge) | Architecture › Build › Gutter | `add_roof_rainwater` | Yes | |
| Column (architectural) | Architecture › Build › Column | `Column` | Yes | |
| Component (families) | Architecture › Build › Component | `place_family_instances`, `instantiate_family` | Yes | Family library, Edit Family |
| Door / Window (types, Flip Hand / Facing) | Architecture › Build › Door, Window | `Door`, `Window`, `change_element_type` | Yes | Arched heads, sidelights, tags |
| Shaft Opening | Architecture › Opening › Shaft | `cut_shaft` | Yes | |
| Wall Opening | Architecture › Opening › Wall | `cut_wall_opening`, `Wall.cuts` | Yes | Rectangular, at a sill; straight and curved walls |
| Vertical / By Face opening | Architecture › Opening › By Face, Vertical, Shaft | `cut_roof_opening`, `cut_shaft` | Yes | Roof openings cut straight down or square to the slope (skylights); shafts cut floors and ceilings |
| Join / Cut Geometry | Modify › Geometry › Join (Join Geometry, Unjoin Geometry, Switch Join Order) | `join_geometry`, `trim_by` | Yes | Walls, floors, roofs, sweeps, ceilings, columns, balconies and stairs: the first cuts the second where they meet; no merged faces (a line stays between them) |
| Model In-Place | Architecture › Component › Model In-Place (Draw: Line, Rectangle) | `add_in_place_form`, element kind `form` | Yes | A one-off element as an Extrusion: a sketched outline extruded from its level up a height, in a material; it joins with what it meets (Join Geometry), moves, rotates and mirrors as a floor, prints and renders. A void form (Form: Void) cuts the walls, floors and other joinable elements of its level it meets and stays out of drawings, renders and exports. Blend (a base outline lofted to a top outline) and Revolve (a profile turned about a vertical axis) over MCP and in the workbench (Component › Blend: base, then top; Component › Revolve: axis and radius in plan, the Options Bar's Profile a dome, cone or cylinder; or, in a section or elevation, its axis and its own profile's corners, as Revit sketches one on a work plane); a Sweep is the Sweep element, and a Swept Blend a sweep with an end profile (`Sweep.profile_end`: as many corners as its profile, along one straight segment) |
| Model Group | Architecture › Model › Model Group; Modify › Create › Create Group, Ungroup, Update Group | `create_model_group`, `place_model_group`, `sync_model_group`, `ungroup_model_group`, `list_model_groups`; `group` on each member | Yes | Edit any instance, then Update Group rebuilds the others in place, their members keeping their ids (so tags and dimensions on them stay); a member added gets a new id, one removed goes. A click on a member selects its whole instance, as Revit selects the group; Tab over it offers the instance, then the member on its own, which then stays alone to edit. Edit Group (Modify › Create) takes a selected instance into edit mode, where a click picks one of its members; Update Group finishes it, updating the other instances. Detail groups: below |
| Detail Group | Annotate › Detail › Detail Group; Modify › Create Group, Place Detail Group, Ungroup, Finish Edit Group | `detail_group` (create, place, sync, ungroup), `list_detail_groups`; `group` on each annotation | Yes | A view's detailing (detail lines, filled and masking regions, detail components, repeating details, text) made one group, placed in any view seen the same way (plans; sections and elevations looking alike), moving and turning in that view's frame; edit one instance, sync rebuilds the others in their own views. Tags, keynotes and dimensions on elements can't join. Workbench: Annotate › Detail › Detail Group places one (Options Bar Group and Rotation, the copies previewed); its menu's Create Detail Group groups the detailing wholly inside a window and asks its name; Update Group and Ungroup act on a selected grouped annotation |
| Model Text | Architecture › Model › Model Text | `add_model_text`, element kind `model_text` | Yes | One line of 3D letters, standing on a facade or lying in plan, in DejaVu Sans; renders, prints and exports to IFC as a proxy |
| Model Line | Architecture › Model › Model Line | `add_model_line`, `remove_model_lines`, `Project.model_lines` | Yes | 3D lines on a level, drawn in its plans, the sections they lie beyond, every elevation and 3D views (live, clipped by the section box), in a line style; never built, rendered or exported |

## Circulation

| Revit | Tetragon | MCP / record | Status | Notes |
|---|---|---|---|---|
| Stair by component (runs, landings) | Architecture › Circulation › Stair | `Stair` | Yes | Straight runs, L and U landings |
| Winders | Stair › Winders | `placing.with_winders` | Yes | Quarter turns, and U half landings (#258) |
| Spiral stair | Stair › Draw › Spiral Full-Step | `StairRun.spiral` | Yes | |
| Stair by sketch | Stair › Draw › Riser Lines | `StairRun.sketch`, `placing.sketched_stair` (`runs`, `landings`) | Yes | Runs of riser lines, their boundaries joining the lines' ends (#261), with flat landings between them: a gap much deeper than the going, or a turn, starts the next run, as Revit reads a sketch's landings; a landing defaults to the rectangle from one run's last line to the next run's first (a turn's square, a U's half landing), or takes its own outline. No winders in a sketched stair: sketch them as riser lines |
| Multistory Stairs | Modify \| Stairs › Select Levels | `stack_stair` | Yes | Copies on each level name their base (`stacked_from`) and follow every edit saved to it and its railings; Select Levels again refreshes them; deleting the base frees them (#260) |
| Railing (sketch path, Place on Stair) | Architecture › Circulation › Railing | `Railing` | Yes | |
| Ramp | Architecture › Circulation › Ramp (Draw: Line, Center-ends Arc) | `add_ramp` (`via`, `max_flight_mm`, `arc_centre`) | Yes | Runs with flat landings at each turn and, past a Maximum Incline Length, between flights; railings round them. A Center-ends Arc run curves round its centre, its floor warped to one smooth surface rising evenly along the arc and its railings following it |

## Rooms, areas and datums

| Revit | Tetragon | MCP / record | Status | Notes |
|---|---|---|---|---|
| Room, Room Separator, room tags | Architecture › Room & Area | `Room`, `RoomSeparator`, `inspect_room_boundaries` | Yes | |
| Area Plan, Color Fill Legend | View properties (Area Scheme, Color Scheme) | `areas`, `color_fill` | Yes | |
| Level, Grid | Architecture › Datum | `add_level`, `Grid` | Yes | |
| Scope Box | View › Create › Scope Box; view Properties › Scope Box | `set_scope_box`, `assign_scope_box`, `Project.scope_boxes` | Yes | Axis-aligned boxes; views on one crop to it and follow it; plans show them dashed and named; not for turned views |
| Rotated plan views | View › Crop Region rotate; Manage › Rotate Project North (for a view) | `edit_view` property `rotation`; `rotation_deg` on plans | Yes | A plan drawn turned on its sheet (90° puts a street along the model's y axis at the sheet's bottom), its tags, dimensions and north mark turned with it; its crop region turns into the new frame. The workbench's view of it turns the same way, so it reads as its sheet does (shown uncropped live, as its crop region is measured in the turned frame) |

## Annotation

| Revit | Tetragon | MCP / record | Status | Notes |
|---|---|---|---|---|
| Aligned / Angular dimension, Spot Elevation | Annotate › Dimension | `add_annotation` | Yes | |
| Aligned dimension, Pick: Entire Walls | Annotate › Dimension, Options Bar Pick | `add_wall_dimensions` | Yes | One associative string per straight wall, replacing the plan's automatic chain on it: the faces it meets at its ends (outer at a corner, near against a wall's side), the walls meeting it between (centre lines) and its openings' jambs or centres; it follows them. MCP dimensions a plan's exterior walls by default |
| Detail Line, Filled Region, Masking Region, Revision Cloud | Annotate › Detail | `add_annotation` | Yes | |
| Tag by Category, Tag All | Annotate › Tag | `tag_all_in_view` | Yes | |
| Text | Annotate › Text | `add_annotation` | Yes | |
| Slope arrows (floors and roof plans) | drawn | `floor_slope`, `roof_slope` | Yes | Roof plans since #253 |
| Detail Component, Repeating Detail | Annotate › Detail › Component, Repeating Detail | `add_detail_component`, annotation kinds `detail_component`/`repeating_detail`; `detail_family`, `list_detail_families` | Yes | A built-in library (timber, steel I, angle and hollow sections, brick, block, batt insulation, half-round gutter), and the project's own Detail Item families (`detail_families`): drawn from a view's detail lines and filled regions about an insertion point, or given as lines, solid fills and hatches; each instance stretches it to its size. They draw on sheets, in legends and live, and the Detail Component tool's Type Selector and Properties list them. Made over MCP, `tetragon call`, or the workbench's Create Detail Family (Component's menu: a window round a view's detail lines and filled regions, named in a dialog, its insertion point the window's middle). A profile family (sweep, cornice, gutter) is sketched the same way, as Revit's Family Editor sketches one: Create Profile Family (Component's menu: a window round a view's closed detail lines, then the insertion point, snapping to their ends) or `profile_family_from_view` joins the lines end to end into the profile and its voids and saves it to the library |
| Legend | Annotate › Detail › Legend | `add_legend`, annotation kind `legend`; `place_legend_on_sheet`, `Sheet.legends` | Yes | A legend placed in a view at its size on paper, keying its fill patterns, line styles and detail components (or given rows). A view's legend goes on any number of sheets, drawn from its view as it is; a Keynote Legend by sheet keys the keynotes of that sheet's views. The Project Browser's Legends drag onto an open sheet, and a placed legend drags on its sheet to move, as views and schedules do |
| Keynote | Annotate › Tag › Element Keynote, User Keynote, Keynote Legend | `set_keynote_table`, `get_keynote_table`, `add_keynote`, `add_keynote_legend`; `Project.keynotes`, the `keynote` type parameter | Yes | A keynote table read and written as Revit's tab-delimited keynote file. Element keynotes show their element's Keynote as it is now and follow it; user keynotes name a key. Either is boxed, or shows its text, with a leader. The Keynote Legend keys the view's keynotes as they are. No Material keynotes (Tetragon's materials are names) |
| Matchline | View › Sheet Composition › Matchline | `place_matchlines`, annotation kind `matchline` | Yes | Placed where a parent's cropped dependents meet or overlap along a side; dependents show it; each side says SEE the other part's sheet, resolved when drawn |

## Views and sheets

| Revit | Tetragon | MCP / record | Status | Notes |
|---|---|---|---|---|
| Floor Plan, Ceiling Plan, Elevation, Section, Callout, 3D | View › Create | `create_view`, `edit_view` | Yes | Oblique sections and elevations |
| View Range, Underlay, crop region | View properties | `edit_view` | Yes | |
| Visibility/Graphics, View Templates | View › Graphics | `set_view_graphics`, `set_view_template`, `apply_view_template` | Yes | |
| View Filters (rule-based) | View › Graphics › Visibility/Graphics › Filters, New Filter | `set_view_filter`, `set_view_graphics(filters=)` | Yes | Rules AND-ed on fields, type and level |
| Temporary Hide/Isolate, Hide in View | View | — | Yes | |
| Dependent Views | View › Duplicate View › Duplicate as Dependent | `duplicate_dependent_view`, `Drawing.dependent_of` | Yes | A dependent shows its parent (scale, graphics, annotations) with its own name, sheet and crop, follows every save to it and goes with it; no matchlines yet |
| Sheets, Place View (drag from the browser) | View › Sheet Composition | `create_sheet`, `place_view_on_sheet` | Yes | |
| Schedules (all categories, itemize, CSV) | View › Create › Schedules | `get_schedule`, `list_schedules` | Yes | Plant schedule since #252 |
| Graphical door / window schedule | — | `graphical_schedule` | Yes | #246 |
| Schedule on sheet (drag from the browser) | Project Browser drag | `place_schedule_on_sheet` | Yes | #251, #257 |
| Revisions on sheets | — | `set_revisions` | Yes | |

## Modify

| Revit | Tetragon | MCP / record | Status | Notes |
|---|---|---|---|---|
| Align, Offset, Move, Copy, Rotate, Mirror, Trim/Extend, Split, Array, Pin | Modify › Modify | `modify_elements` | Yes | |
| Paste Aligned, Match Type, Create Similar, Select All Instances | Modify | — | Yes | |
| Paint / Split Face | Modify › Geometry › Paint, Split Face | `add_paint`, element kind `paint` | Yes | Walls' exterior or interior faces (whole or a split region), floors' and roofs' tops and undersides, ceilings' soffits, as a 2 mm layer on the faces as built and open to the air, rendered and drawn by its material and colour; Split Face as a region along a wall, or an outline sketched in plan over a floor, roof (up its slopes) or ceiling, following its host when moved, rotated or mirrored |

## Manage and project

| Revit | Tetragon | MCP / record | Status | Notes |
|---|---|---|---|---|
| Phases (created / demolished, phase filters) | Modify › Geometry › Demolish | `set_phase`, `demolish` | Yes | |
| Design Options | Manage › Design Options | `set_option_set`, `set_design_option` | Yes | |
| Project North / True North | — | `bind_site_address`, `convert_coordinates` | Yes | |
| Site: toposurface | Massing & Site › Model Site › Toposurface | `add_toposurface`, element kind `toposurface` | Yes | From surveyed points (Delaunay), a solid down to a depth; site and ground plans draw contours; renders shade it smooth as grass, their flat ground under it; `toposurface_from_dhm` samples Danmarks Højdemodel's terrain round the project |
| Site: planting (trees, hedges, lawns) | Massing & Site › Model Site | `set_site_landscape` | Yes | #245, #247; Vectorworks-style symbols |
| Worksharing, Copy/Monitor, MEP, structure | — | — | *n/a* | |

## Next gaps

Ranked by what proposal packages need most:

1. Parametric family sketches, beyond extrusions: Revit's Family Editor constrains a family's
   sketches to reference planes driven by its parameters. Tetragon's extrusion and blend
   families now are (`parametrize_form_family`): their sketch corners, a blend's top too, lock
   to reference planes set by dimensions, and a type, an instance or an edit with other
   dimensions reshapes them, and a dimension can set the height (`height_from`). Revolves'
   profiles lock to radius and height planes in their section. In the workbench, the planes come
   from labelled dimensions in the sketch (Create Profile Family): a dimension labelled in
   Properties (Label), either EQ about the insertion point or from a fixed end, drawn as
   "width_mm = 3000". Free reference planes
   without a dimension can't be drawn yet.
