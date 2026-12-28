# Rendering

Photoreal Cycles renders of a build, and the lighting and materials they use.

## Cycles rendering and registered original plans

Build `mesh` to export the actual FreeCAD tessellation (metres, 0.5 mm deflection) with
per-element IDs and separate glazing, joinery, masonry, roof, deck and steel roles. Then render
that immutable build with Blender (tested with Blender 5.2.1 LTS on Apple Metal):

```sh
tetragon build my-building --formats fcstd svg pdf ifc mesh
tetragon render my-building BUILD_ID --view garden --context garden --width 1920 --height 1200 --samples 96
```

The equivalent MCP tool is `render_project(project_id, build_id, options)`. Views are `garden`,
`street`, `detail` and `axonometric`; context defaults to `studio`. The `street` context adds illustrative paving, kerbs and asphalt. `garden` adds explicitly
illustrative vegetation and ground, kept in a separate Blender collection. These are not site
surveys or solar studies. Configure `TETRAGON_BLENDER` if Blender is not at the standard macOS
location or on PATH. Renders publish atomically as PNG, editable `.blend`, and a revision-bound
report with source/output hashes. No project code or credentials are passed to Blender; attribution URLs remain inert metadata.
The existing SVG axonometric renderer remains available without Blender.

With garden or street context, `--balcony-staging` distributes empty, lightly furnished, bistro,
bench, herb and planter arrangements across balconies at least 2.8 × 1.4 m. Balconies
between 1.2 and 1.4 m deep use a smaller set of plants, herbs, minimal dressing and empty layouts. The eight-balcony
study has two completely empty balconies. Per-balcony seeds keep the same arrangement across
camera views; planter finishes, foliage proportions and furniture counts vary. Scene objects
carry balcony IDs and staging styles, and the render report records object counts (zero for
empty balconies). Furniture stays in the context collection; it does not enter CAD, IFC,
schedules or dimensioned drawings. Check access
against the particular balcony design; this is presentation dressing, not a furnishing plan.
`--white-balance-kelvin 5200` adjusts the scene's colour balance (2000–10000 K, verified in
Blender 5.2). Both options are off/unset by default and are available through `render_project`.

Through the Python/MCP render options, `frame_building: true` fits the complete building
while preserving vertical camera lines. `frame_element_ids: [...]` frames the listed elements
instead (for example a balcony pair in a detail view), from the same side and azimuth; unknown
IDs are rejected. Every render report now includes `framing`: for the building, the targets and
each balcony, whether its bounding box lies fully in frame, its margin, the visible fraction and
its normalised frame box. Boxes are conservative and occlusion is not evaluated. Optional `material_colors` maps the `joinery`,
`metal`, `zinc`, `stone`, `concrete` and `plaster` roles to `#RRGGBB` swatches; `paving` tints the courtyard or street ground.
Individual elements can supply `display_color`; glazing keeps its transparent material.
These swatches are illustrative finishes, not certified product colours. Defaults remain unchanged.

Three opt-in options add realism; all are off by default, so earlier renders reproduce unchanged:

- `metal_finish: "galvanised"` renders the `metal` role (balcony frames, railings, steel parts) as
  hot-dip galvanised steel: fully metallic, with spangle cells varying the roughness and dull and
  bright patches. A `metal` swatch still sets its colour. The default is `"powder_coat"`.
- `surface_detail: true` adds low-frequency mottling and a fine sand bump to rendered plaster,
  concrete, stone sills and zinc, gives the street context 600 × 400 concrete paving with joints
  and grained asphalt, and lets swatches keep a texture's detail. A swatch or `display_color` on
  a textured role, for example a slate roof, scales the texture so its mean matches the swatch
  instead of replacing it with a flat colour.
- `zinc_finish: "patinated"` renders the `zinc` role (dormer cheeks and fronts, flashings,
  gutters) as old zinc under its matte grey carbonate patina: rough (0.7) and mostly diffuse
  (metallic 0.2), so faces in shade read grey instead of mirroring the sky. Weathering's patina
  varies the roughness about it. A swatch or `display_color` still sets its colour. The default
  is `"weathered"`, the earlier glossier metallic zinc (roughness 0.4, metallic 0.8).

All three are illustrative appearance only; they change no geometry, drawing or schedule.

A photoreal summer look adds four more opt-in options, all off by default:

- `sun: {"time": "2026-06-24T15:00:00+02:00", "latitude_deg": 55.69, "longitude_deg": 12.55}`
  places the sun for that local time (with its UTC offset) and place (NOAA solar position), turned
  into the model by the build's `site.north_angle_deg`; the report records `sun_position`. With an
  HDRI, its own sun is clamped out of the sky, the sky turns so its glow lies the same way
  (`environment_rotation_deg` is then ignored), and a sun lamp of the measured energy casts crisp
  shadows (`sun_lamp_irradiance`). Without one, the sky texture's sun moves there.
- `agx_look` (`punchy`, `very_high_contrast` … `very_low_contrast`) applies an AgX look; it needs
  `tone_mapping: "agx"`.
- `weathering` (0–1; 0.5 is subtle) ages the existing fabric with shader nodes: grime in crevices,
  rain streaks under sills, cornices and slabs, a splash zone at the foot of walls, tone variation
  keyed to each brick's, slate's or paver's own tone and broad patches (a swatch stays the mean
  colour and keeps that share of a texture's hue), lichen on north-facing slates, zinc patina,
  dirt in paving joints and along walls, and varied rooms behind the glass (lighter or darker,
  warmer or cooler; no curtains or blinds). Balcony steel, decks, screens and joinery stay clean.
  A photoreal render that sets neither `weathering` nor a `look` weathers at 0.3, as the looks
  do (`PHOTOREAL_WEATHERING`); a render that gives its own value keeps it.
- `site_reference: true` reads the project's site reference bundle
  (`site-reference/site_reference.json`, which `prepare_site_reference` writes): its orthophoto
  ground fills `ortho_ground_image` and `ortho_ground_extent_m`, and its GeoDanmark neighbours
  fill `context_buildings`, wherever the options don't give them. A project without a bundle is
  refused before Blender starts. CLI: `tetragon render ... --site-reference`.
- `context_buildings` takes neighbouring buildings as massing in model metres;
  `tetragon.context_massing.massing(site, outlines, bounds_m, exclude_ids, walls=…)` makes them
  from GeoDanmark outlines (`building_outlines`): walls to the median roof edge, a simple roof,
  flush on the case's party walls, the case's own buildings and parts and low sheds left out.
  `context_windows: true` gives each neighbour a muted facade colour, windows in light frames
  and a darker plinth. In a photoreal render (`context_style: "real"`, the default) the
  neighbours within `context_detail_m` (default 90 m) of the subject are built as real
  buildings: brick or render per building, weathered; shopfronts or entrance doors on street
  walls, a plinth, holed windows with sills and lintels, belt courses and an eave cornice,
  seeded karnapper and balconies (never on party walls), zinc gutters and downpipes, and tile
  or slate roofs with ridge tiles, dormers, skylights and chimneys. The rest stay massing with
  painted windows. A case steers a building with `hints` (`material`: `red_brick`,
  `yellow_brick`, `light_render` or `dark_render`; `color`; `storeys`; `shop_ground_floor`;
  `bays`; `roof`: `tile` or `slate`); `tetragon.context_massing.facade_from_bbr` maps a BBR
  ydervæg code onto `material`. `context_style: "plain"` keeps every neighbour massing.
  Massing that holds the camera or hides more than half of a framed balcony
  or framed element (sight lines in 3D, so a camera above the roofs keeps what it looks over) is
  cut away, shadow included, and listed in the report's `context_cut_away`; the report's
  `balcony_visibility` gives each framed balcony's share of clear sight lines.

More opt-in finishing options, all off by default:

- `sun_strength` (default 1) scales the sun lamp (or the sky texture's sun) against the same sky.
- `saturation` (0.5–2, default 1) scales colour saturation in scene light before the view
  transform; greys and whites stay neutral.
- `display_color_map: {"#8c8270": "#9c8660"}` recolours element display colours in a render only;
  drawings keep the project's colours.
- `flatten_banding: true` evens out a scanned brick, slate or paving map's row-to-row and
  column-to-column tone, so its repeat does not stripe a tall wall; each unit keeps its own tone.
- `flatten_tone: true` evens out the patches of darker and lighter units in a scanned brick, slate
  or paving map, over a quarter of the map each way, so a cluster of darker bricks does not line
  up into diagonal bands as the map repeats; each unit keeps most of its own tone, and the joints
  stay. With `flatten_banding` too, it runs after it.
- `stik_on_end: true` draws head arches (stik) over a scanned brick as bricks on end with radial
  joints, in tones from the scan and the arch's own swatch.
- `camera_location_m` and `camera_target_m` (model metres, together) place a perspective camera
  exactly, e.g. in a corner of a closed courtyard that no framing distance reaches; converging
  verticals aim at the target, parallel ones keep the camera level and shift the frame.

`context: "street"` lays its road, kerb and pavement strip 6.4, 3.06 and 0.3–2.7 m in front of the foremost facade that the balconies face. The facing direction is their mean outward direction, snapped to the nearest axis; it is −Y when there are no balconies. `context: "courtyard"` paves the ground without road or kerb; use it for balconies on a courtyard facade. With `surface_detail` the paving is jointed concrete slabs.

`street_fronts` (opt-in, with `context: "street"`, up to 8) lays a street along each listed facade instead, so a corner building gets both its streets. Each front gives its facade line in model metres, `line_m: [[x, y], [x, y]]` (the pavement starts there), and `side`, `"left"` or `"right"` of the line walking from its first point to its second, where the street lies. Its cross-section runs outward from the facade: `pavement_m` (default 3.5) of 600 × 600 concrete slabs whose last `setts_m` (0.3) are granite setts by the kerb; an optional `cycle_track_m` of asphalt at kerb height behind a flush granite kerb; a 300 mm granite kerb 120 mm over the asphalt; then the asphalt: an optional `parking_m` lane each side, marked by a line, and `carriageway_m` (7) with a dashed centre line. `symmetric` (default true) repeats the near side beyond the carriageway; false ends it with a kerb. The street runs `extend_m` (50) past the line's ends. The pavement lies at `terrain_elevation_m`, the asphalt a kerb below it, the paving round the streets as before. Where two fronts meet they join at the mitre through the facade corner and the corner of their pavements: no overlapping surfaces or gaps, and the slab courses turn the corner. A cycle track and the kerbs before the asphalt end on the crossing street's kerb line, the asphalt running on into the junction, and markings stop 2 m short of the crossing street's asphalt (the junction is drawn as the two streets meeting, not as a through street). Fronts on one street line, for a cycle track that starts part way, join half way between their ends. The surfaces themselves are flat; what stands on them in a photoreal render comes from `street_life` (below). A scanned `paving` stays on the ground round the streets; the `paving` swatch tints it and the slabs. Illustrative, not surveyed.

`crowds` (opt-in, up to 20) puts passers-by on open ground. Each crowd gives a polygon in model metres, `points_m` (a plaza, a pavement), `per_100_m2` (default 1, at most 12; at most 400 figures a crowd), `standing_share` (0.25) and a `seed`. `heading_deg` sends the walkers both ways along one direction, as on a pavement; left out, they cross in any direction, as on a plaza. About half come alone, the rest in twos and threes: walking side by side, or standing facing each other.

The figures are modelled people, built by Tetragon itself:
- **Bodies**: men and women 1.56 to 1.93 m tall, some older, slight to heavy in build, in proportion for each. Now and then a companion is a child, 1.06 to 1.42 m tall.
- **Heads**: a skull and a jaw, a nose, a brow, eye sockets, ears and a chin. Hair comes in nine styles (short, cropped, curly, receding, long, shoulder-length, a bob, a bun, a ponytail), some with a beard, a beanie or a cap.
- **Clothes**, worn in layers: a coat or a jacket, open or closed, with a collar, over a T-shirt, knitwear or a shirt; jeans, pressed trousers, a skirt or a dress over bare legs or dark tights; trainers, shoes or boots. Some carry a backpack, a tote or a small bag across the body, or wear a scarf or sunglasses.
- **Poses**: walkers are caught at different phases of a step, from heel strike to push-off, their arms counter-swinging. Those standing rest their weight on one leg; in company they talk, alone they look at a phone, hold a coffee or keep their hands in their pockets.
- **Colours**: most wear black, charcoal, navy, denim or grey, some camel, sand or olive, a few a colour. Skin tones and hair vary.

Each figure is a low-poly cage that a Subdivision Surface smooths at render (one level in the viewport, two at render), about 28,000 faces a figure. Skin scatters light beneath its surface, and hair has a sheen along its strands. Cloth has a soft sheen, folds and, on knitwear, ribs; denim has a twill's slub, and leather a waxy gloss. A crowd of 150 builds in about a second.

Each figure stands only on open, level ground. Rays down at the figure and 0.45 m round it must land on level surfaces within 4 cm of each other and within 1.2 m of the street's level, so nobody stands on a bench, a table, a kerb's edge or a low roof. Nothing of the building may stand above a figure, so nobody stands inside the building, on its floors or under its eaves. Figures stand at least 0.8 m apart, companions 0.55 m.

The report gives `people`, the number placed. The figures are made to read as people from about 10 m; nearer, their faces and hands are simplified. With an explicit `camera_location_m`, none stands within the crowd's `clear_of_camera_m` of the camera: 20 m unless given, at least 8. Illustrative, not surveyed.


A `courtyard_props` entry of kind `statue` is a standing figure made the way passers-by are, a man in a long coat, `height_m` tall, facing `rotation_deg` (0 along +x), its feet on a base `elevation_m` over the ground, cast whole in `finish`: `gilt`, `bronze` (darkening to verdigris in its folds) or `stone`. Illustrative: a figure where a statue stands, not a likeness.

`traffic` (opt-in, up to 40 lanes) puts cars, vans, buses and cyclists on the streets. Each lane gives:
- `kind`: `"car"`, `"mixed"` (cars, vans and a bus) or `"bike"`;
- its centre line in model metres, `points_m`, which the vehicles drive along from the first point to the last. Lay one lane per direction, on the side your country drives on.
- `per_100_m` (default 2, at most 30; at most 200 vehicles a lane);
- a `seed`;
- `parked` (default false): a parking lane instead of traffic. Cars (and on a `"mixed"` lane about one van in six; never a bus) stand nose to tail along it, 0.6–1.4 m apart, in bays of about 5.8 m of which about `per_100_m` in every 100 m are taken, the empty ones seeded. Each heads along the lane (so lay it the way that side's traffic drives), within 0.06 m of its line, unlit at dusk, and none within 12 m of an explicit camera. A bike lane cannot be parked: bikes stand in `bike_rack`s.

The cars are modelled, not boxed: hatchbacks, saloons, estates and compact crossovers, 4 to 4.9 m long, each a smooth body with crisp panel lines. A body has a shoulder line, a bonnet sloping to the nose, a raked windscreen and a roof that tapers to the rear, with wheel arches cut round the tyres, bumpers, door shut lines and handles, and mirrors. The glass sits in black surrounds over a dim cabin: seats, dashboard and a steering wheel on the left. The head-lamps have projector lenses and running lights, lit by day as Danish law has it. The tail-lamps wrap round the corners, on some joined by a light bar. Front and back are blank Danish number plates, white in a thin red border. The rims are multi-spoke alloys over brake discs, in tyres with bulging sidewalls and tread grooves. Metallic paints sparkle under their clear coat, mostly black, white, silver, grey or dark blue.

A `"mixed"` lane adds panel vans (about one in six), low- or high-roofed, on steel or alloy wheels. A mixed lane of 80 m or more also has one 12 m city bus, in a yellow livery under a white roof, its windscreen wrapping round the corners and its double doors on the kerb side. At dusk (`lights_on`) the head-lights glow white, the tail-lights red and a bus's destination sign amber.

The cyclists ride Danish city bikes, step-through or diamond-framed. Each has mudguards, a chain guard, a rear carrier with its lamp, a front lamp, a kickstand and swept-back bars; some have a basket, and now and then one is a long-john cargo bike. The riders sit upright, legs and pedals in step, some in a helmet or with a backpack.

Cars and vans stand at least 8 m apart, a bus 11 m from the rest and bikes 3 m, each a little off the line, on open, level road (see `crowds`). None stands under the building, nor within 25 m of an explicit camera. Each car and van model is built once and shared, and each lane is one mesh, smoothed by subdivision at render, so 40 cars and 40 bikes build in about a second. The report gives `traffic`: the cars, bikes, vans and buses placed. Like the passers-by they are meant for the middle distance. Illustrative, not surveyed.

## Street life

`street_life` (`"fixtures"`, the default, `"auto"` or `"off"`) brings a photoreal street or courtyard to life without anyone asking for it. `"fixtures"` lays the street trees, furniture and courtyard props below and no parked or moving cars, cyclists or passers-by (2026-12-11: the generated people and cars let a sales render down); `"auto"` lays all of it. It is laid out in plain Python (`tetragon.street_life`, seeded by the render's `seed`) and built by Tetragon's own generators; nothing in it is a scanned or downloaded model. It comes on top of the render's own `trees`, `crowds`, `traffic` and `courtyard_props`, which stay as they were. `"off"`, a render that is not `photoreal`, and a street context without `street_fronts` get none, as before. `street_density` (0.1 to 3, default 1; only with `"auto"`) sets how busy the street is: its moving cars, cyclists and passers-by at that many times their usual density, the parked cars and fixtures unchanged (0.3 a quiet evening street, 2 a shopping street).

Along each of the `street_fronts`, on both sides of a `symmetric` street:

- **Parked cars and vans** in every parking lane, in `parked` lanes of at most 24 m (about 13 to 100 m: three bays in four), each heading the way that side's traffic drives. Parking stops 10 m short of a crossing street's carriageway, as Danish parking does, and leaves room for the trees' bulb-outs. Vans park only where a van would hide nothing (see below); elsewhere the lane is cars.
- **Moving traffic**, sparse: a lane of cars each way (1.4 to 100 m), keeping right, and cyclists on the cycle tracks (3 to 100 m), else at the carriageway's edge (1 to 100 m). None in a junction.
- **Passers-by** on the pavements, about 1.2 to 100 m², walking both ways along them, none within 14 m of the camera.
- **Street trees** about every 26 m, one species to a side of a street (linden, elm or plane; the two nearest an explicit camera grow their own skeletons, the rest share a few), in a kerbed bulb-out of granite setts in the parking lane (a street piece like the rest), or in the pavement where it is 4.5 m or wider. Each crown keeps 1.5 m off the facade and 0.8 m off every balcony, and the worker plants it only where its ground is open and level and nothing of the building or a neighbour stands over any of it.
- **Street furniture** on the pavements: a lamp post at the kerb about every 30 m (a tapered grey steel mast with its luminaire over the street, lit at dusk), a street bin by every other one, a bike rack with bikes about every 45 m, and three bollards on each corner.

In a courtyard (context `"courtyard"`, in front of the facade most balconies face): a row of refuse containers against the wall past the balcony stacks, bike racks with bikes out in the yard, planters in the gaps between the stacks, and a birch or a blossoming tree where its crown keeps clear of the balconies. None stands on a balcony's footprint, and the worker leaves out any that would stand inside the building, under it or on a neighbour.

**Sales visibility first.** With a camera (`camera_location_m`, or a shot's), nothing is laid where it would stand between the camera and a balcony or a framed element (every sight line to a 3 × 3 × 3 grid in each element's box, against each thing as vertical cylinders), nor nearer the camera than its near field: 12 m for vehicles, 14 m for people, 9 m for trees, 6 m for furniture. In Blender, once the camera is placed (and again for each shot of a series), `clear_street_life` leaves out of the view any group (a tree with its pit, a piece of furniture, a crowd, a lane) that stands in its near field or that would hide any of those points that are seen without the street life. So the balconies' visibility cannot drop because of it. The report's `street_life` gives what was built (`trees`, `props`, `people`, `cars`, `bikes`, `parked_cars`, `parked_vans`), how many sites the worker found closed (`left_out_on_site`) and how many the camera could not see (`culled_out_of_view`), the groups `left_out` of the view and why (`near` or `view`), and each balcony's visible share without the street life (`balcony_visibility_without`) and with it (`balcony_visibility`), which are the same. Where context massing is cut away, the report's own `balcony_visibility` counts the street life left out too.

The street surfaces of a photoreal render read as used, not new: the slabs mottled with dirt and damp, now and then a stain or a trodden-in gum spot (a paving swatch keeps that detail), and round cast-iron manhole lids in a patched ring in the traffic lane about every 35 m, between the gully grates.

**Cost.** Trees are most of it: on a synthetic corner block at 1280 × 720 the scene built in 1.8–3.5 s with the street life but no trees, and 9.5–13.5 s with them (on a shared, loaded development Mac, Blender 5.2). So with an explicit camera on a single render, the trees and furniture it cannot see are not built: farther than 80 m, more than 12 m behind it or more than 25° past the frame's sides (`culled_out_of_view` in the report). A series builds them all, since its other shots look elsewhere.

Framed views (`frame_building` or `frame_element_ids`) take three more opt-in camera options. All three are off by default, so earlier renders reproduce unchanged:

- `camera_lens_mm` (12–200) overrides the 48 mm lens (45 mm for details). The framing fits the building at any lens, so a wider lens stands closer and gives stronger perspective, not a bigger building.
- `vertical_lines: "converging"` tilts the camera at mid-height, as a close street photo does, instead of the default level camera with a shifted frame (`"parallel"`).
- `frame_margin` (1.0–2.0, default 1.18) is the fit factor; a lower value frames tighter. With converging verticals and an oblique `camera_azimuth_deg`, check the render's `framing` margins against your QA threshold.

Plan room fills are white. Optional floor-pattern lines use neutral grey.
Sheet presentation also accepts `floor_patterns`, `glazing_shading` and `show_scale_bar`,
all off by default. Floor lines are clipped to supplied room polygons (180 mm boards,
300 mm grid for rooms named “Bad”); finishes remain illustrative. Scale bars use model
millimetres divided by the declared sheet scale; they are omitted on axonometric views.
PDF sheets retain their declared paper size. Print at 100%, without fit-to-page scaling.

## Looks

`look` names a set of render settings shipped with Tetragon, so one option gives a good
photoreal image: `"summer-golden"` takes its latest version, `"summer-golden@1"` that one.
`tetragon looks` lists them.

| Look | Profile | Sun | Sky and light |
|---|---|---|---|
| `summer-golden` | daylight street | 2–6° up on a June evening (then July, May, August, April, September) | physical sky with a city's dust (2.5) |
| `summer-day` | daylight street | 28–45° up on a June afternoon (then July to September, May) | the pack's sky, else the physical sky |
| `summer-morning` | daylight street | 12–30° up on a June morning (then July, August, May, September) | physical sky with a light haze (1.5) |
| `nordic-overcast` | overcast | none | CIE overcast, rooms brighter (3×), 6800 K |
| `blue-hour` | blue hour | 4–8° below the horizon on a September evening | physical twilight sky, 60 % of rooms lit |
| `aerial-oblique` | aerial oblique | 25–45° up on a June afternoon | exposure metered on the ground, not the sky; `@2` de-lights the orthophoto ground (`ortho_ground_delight` 0.6) |

Every look is photoreal with `double_low_e` glass (rooms 2.2× brighter by day), metered
exposure (`exposure: "auto"`), AgX at medium high contrast, light weathering (0.3), contact
shading (0.4), 3 mm rounded edges, a fine grain, vignette and bloom, patinated zinc and
neighbours' roofs at 0.55 of their photographed colour.

A look resolves into plain options before Blender runs:

- **Options you give win.** Giving `glazing` drops the look's glass preset.
- **Its profile becomes `gate_profile`**, for the look gates and the exposure metering.
- **Its sun is solved** for the site, from the project's site origin: the time on the 21st of
  its months, nearest the middle of its elevation band, in the evening (or the morning). With
  an explicit camera, the sun must also stand 35–70° off the facade the camera looks at (to one
  side), so it rakes across it. A south-facing facade in Copenhagen never has June's evening
  sun so low from the side, so `summer-golden` falls back to September for it. A month the
  facade can't have gives up that rule and says so. When no month has it, the look's
  warnings say where its sun stands instead. If that is 90° or more off the facade, the sun
  is behind it: the facade stands in shade and the exposure lifts it, so the frame reads bright
  and pale. The warning also names the looks whose light does reach that facade: those of the
  same profile whose solved sun stands within 80° of it (`looks.lighting_looks`), and the
  overcast one. `plan_render_shots` gives the same warning before anything renders. In
  Copenhagen, the Rådhus's north-east rear front (39°) is one of these under `summer-golden`.
  Its warning names `nordic-overcast` and `summer-morning`, whose morning sun rakes it.
- `sun` given by you replaces the solved one. A look that solves its sun needs the site's origin.

The report's `options` are the resolved ones, so they reproduce the render without the look.
Its `look` gives the look's id, version, where each value came from (`resolved_from`), the
solved sun and warnings for values you set past a look's guardrails (`sun_strength` over 1.5,
`weathering` over 0.5, an f-number under 4 outside detail views). With `guardrails: "refuse"`
the render is refused before Blender runs, with or without a look, unless `override_reason`
says why (the report's options keep it); the default, `"warn"`, renders and warns, as before.
The `photoreal_render` prompt asks for `"refuse"`. Looks are versioned: a
released version never changes, a new one gets a new number. They hold no files; asset packs
stay as they are.

`sky` picks the sky: `"auto"` (the pack's HDRI by day, the physical sky without one or at
twilight, as before), `"physical"` (the physical sky even with a pack, its materials kept) or
`"overcast"` (the CIE standard overcast sky: its zenith three times as bright as its horizon,
no sun). `sky_air`, `sky_dust` and `sky_ozone` set the physical sky's densities (dust about 1
clear, 2–3 a city's haze, 5 a city).

## Shots

`shot` solves the camera from the model's facades instead of a hand-placed one. A facade is a
run of exterior walls (role `exterior`, not party walls), collinear neighbours on every storey
merged, facing out to the right of their start→end. Its score is length × height × (0.25 +
glazed share). The hero facade has the best score, unless `facade` names one of its walls.

- `"street_eye"`: a pedestrian's view, 1.6 m over the facade's foot (or
  `terrain_elevation_m`), 32° off the facade's normal on the sun's side. The camera is level
  with parallel verticals (the frame shifted, at most 0.35 of its width). It takes the longest
  of 35, 28 and 24 mm that frames the facade within 70 % of the width and 60 m; a facade too
  big for that is framed from 60 m at 24 mm, with a note.
- `"elevation"`: straight on along the normal, level and centred, 100 mm, far enough out to
  frame the whole facade.
- `"aerial_oblique"`: from above at a 35° pitch (steeper than half the vertical field plus 3°,
  so the horizon stays out of the frame), 50 mm, 20–50° round from the normal. It takes the
  side and angle that keep the sun 90–150° from the camera's bearing (side light, never into
  the light), the building filling about half the frame, with converging verticals.

The hero facade's walls become the framed elements, so context massing between the camera
and them is cut away, and the report's `framing` shows how they sit in the frame. With a look,
the sun is solved to rake the hero facade. The report's `options` hold the placed camera (and
no `shot`), so they reproduce the render; its `shot` gives the facade, the next three, the lens,
distance, angle, side and notes. A shot is not given with an explicit camera, lens, camera
azimuth or height, or `frame_element_ids`. Visibility is not ray-tested before the render.

## Presets, shot planning and MCP/CLI tools

High-level render pack helpers (`tetragon.render_tools`) expose looks, shot planning and quality
presets over MCP and the CLI without pasting camera coordinates or `RenderOptions` boilerplate:

- **Quality presets:** `preview` (`1280 × 720`, 32 samples), `final` (`1920 × 1080`, 96 samples)
  and `hero` (`2560 × 1440`, 160 samples).
- **Planning without Blender:** MCP `plan_render_shots` / CLI
  `tetragon shots ID [--build BUILD_ID] [--look LOOK] [--facade WALL_ID]` ranks the project's
  facades, solves camera placements and the look's sun, inspects `site-reference/site_reference.json`
  context buildings for neighbour walls within 12 m directly in front of each facade and checks
  glazing share, returning a cover recommendation and composition warnings.
- **One-call preset renders:** MCP `render_preset` / CLI
  `tetragon render-look ID BUILD_ID --look LOOK [--shot SHOT] [--facade WALL_ID] [--quality preview|final|hero] [--site-reference]`
  builds options from the quality preset, look, shot and optional overrides, and runs Cycles.
- **Discovery, gates and sequences over MCP:** `list_render_looks`, `check_render_look`,
  `render_series` and `render_timelapse` expose the look catalogue, look-gate re-evaluation and
  single-build multi-shot/timelapse rendering directly to MCP clients.

## Atmospheric haze (`visibility_km`) and twilight interiors

- **Koschmieder aerial haze:** `visibility_km` (0.5–80 km, also supported per shot in
  `render_series`) applies physically based exponential transmittance
  `T = exp(-3.912 * Z / (visibility_km * 1000))` in the compositor using the Cycles Depth pass
  (geometry only; sky rays stay untouched) blended toward sky-matched linear horizon airlight
  (`haze_airlight_rgb`): warm amber-gold during golden hour (`0 <= sun_el < 10°`), clean cool
  sky blue by day, neutral cool grey for overcast skies, and deep twilight blue below the
  horizon instead of disabling haze at dusk. Leaving `visibility_km` unset keeps legacy
  `aerial_haze` (Mist pass, off at twilight) backward-compatible.
- **Twilight interior calibration:** lit room walls, ceiling lamps and opal lamps behind windows
  scale smoothly with `twilight_interior_scale(sun_elevation_deg)` below `+2°` sun elevation
  (updated per shot in `render_series` / `render_timelapse` as well), so blue-hour auto-exposure
  (`+4..+8 EV`) keeps lit rooms warm amber without clipping to pure white while leaving daylight
  emission unchanged.

## Series and timelapses

Building the scene takes most of a render's time (34–51 s on the Rådhus against 12–19 s of
path tracing at preview size). `tetragon.rendering.render_series(workspace, project_id,
build_id, options, shots)` builds it once and renders several shots of it in one Blender run.
Cycles keeps its synced scene between them (`use_persistent_data`).

- **What a shot may change**: its camera (an explicit camera, a `shot`, its lens, verticals,
  aperture and focus, framed elements), its light (`sun`, `sky` and its densities, the
  environment's strength and turn, `sun_strength`) and its tone (`exposure`,
  `exposure_target`, `white_balance_kelvin`, `agx_look`, `gate_profile`).
- **Looks**: a shot's `look` resolves on its own, but may differ from the first only in those
  fields. `summer-golden`, `summer-day` and `aerial-oblique` can share a scene;
  `nordic-overcast` can't (its occlusion and rooms differ).
- **Everything else** (the model's materials, context, people, traffic) is the first shot's,
  and a shot that would change it is refused, naming the fields.
- **Cameras**: a shot without a camera of its own keeps the one before. Context massing is
  cut away again for each camera.
- **Exposure**: `exposure_lock: "series"` gives every shot the first shot's exposure (metered
  or given), as a deck's views should; `"none"` lets each meter its own.
- **Publishing**: each shot is published as its own render, its report saying its place in
  the series (`series`). The series' record is `renders/<series_id>/series.json`.

`render_timelapse(workspace, project_id, build_id, options, start, end, step_minutes=10,
fps=12)` is a series of the sun from `start` to `end` (times with their UTC offsets, at most
120 frames) from one camera. Each frame meters its own exposure when it is `"auto"`. The
frames are encoded into `renders/<series_id>/timelapse.mp4` (H.264) by Blender's own video
sequencer, so no ffmpeg is needed. Its place is the options' sun's, else the site's origin.
People and traffic stand still between frames, and lit rooms (`lights_on`) are lit
throughout.

```sh
tetragon render-series my-building BUILD_ID --options scene.json --shots shots.json --exposure-lock series
tetragon render-timelapse my-building BUILD_ID --options scene.json --from 2026-09-21T18:20:00+02:00 --to 2026-09-21T20:20:00+02:00 --step 8 --fps 8
```

On the Rådhus at preview size, three shots with their own looks and shots (`street_eye` +
`summer-golden`, `elevation` + `summer-day`, `aerial_oblique` + `aerial-oblique`) took 151 s
as a series against 251 s as three renders. Each shot after the first cost its probe and
path tracing (25–29 s), not a scene build. Each shot's image is the one a render of its own
options makes, pixel for pixel (tested on CPU).

## Photoreal glass

`glass_preset` (opt-in, with `photoreal`) gives the windows real glazing, whatever the
`weathering`: before, the photoreal glass came only with weathering and kept a diffuse share
that read as paint under the sun. Each face of a pane is a fully transmissive thin wall of the
preset's tint, so the rooms show through and the reflection is the glass's own:

| Preset | Pane transmittance | Coat (a unit's inner reflections) | Tilt | Bow | For |
|---|---|---|---|---|---|
| `clear_single` | 0.88, light green | none, wavy drawn glass | 0.6° | 0 | historic single glazing |
| `double_low_e` | 0.76, neutral | 0.6 | 0.35° | 1.5 mm | modern double glazing |
| `reflective` | 0.50, grey-blue | 1.0 | 0.25° | 2 mm | solar-control office glazing |

Each pane, a connected piece of a window's glass, is tilted at random up to `pane_tilt_deg`
(0–3°) and bowed `pillow_mm` (0–6) at its centre, as real panes sit out of plane and insulated
units pillow; left out, the preset's. Neighbouring panes then mirror different slices of the
street and sky, and each pane's reflection bends across it. The rooms behind vary per window,
lighter or darker, warmer or cooler, and the sun reaches them through the glass. The report
gives `glass`: the preset and the panes tagged. It replaces `glazing: "reflective"` (give one).

`room_brightness` (0–4, default 1) scales the daylight in the photoreal rooms behind the
windows; about 2–3 lets them read through the glass by day. Rooms with their lights on keep
theirs. No curtains or blinds.

## Look gates

Every render measures its final image and records it in the report's `look_gates`, against
numeric bands for its kind of view, so a washed-out aerial, crushed shadows or glass brighter
than its walls shows without an expert looking. The image is unchanged (`gates: "off"` skips
it). Measured on the published 8-bit image:

- **The frame**: mean, 5th, 50th and 95th percentile Rec. 709 luma (Y′) and the range between
  the 5th and 95th; clipped highlights (any channel ≥ 0.995) and crushed shadows (Y′ ≤ 0.02);
  mean saturation; Hasler and Süsstrunk's colourfulness M; and the pale share (brightest
  channel over 0.75 at saturation under 0.12).
- **The model and its glass**, through an object index pass: the shares of sky, model and
  glass in the frame, the model's luma and clipped share, and for the windows (each one's
  pixels clear of its frame): the median window over the median of the model's other surfaces
  (`ratio`), the spread of window means left over a plane across the frame (`spread`), and the
  share of windows whose pixels vary by a standard deviation of 0.04 or more (`structure`).

`gate_profile` picks the bands: `daylight_street`, `aerial_oblique`, `overcast`, `blue_hour`
or `interior`. Left out, it is `blue_hour` with the sun 2° or more below the horizon,
`aerial_oblique` for an explicit camera 25 m or more over the terrain looking down, and
`daylight_street` otherwise. The report gives each gate's value, band and result, the failing
gates with a suggested fix, and the gates it could not measure.

Gates only report: a failing gate never blocks a render. `tetragon render-gates ID RENDER_ID
[--profile P]` checks a published render's stored metrics again, against its own profile or
another (MCP `check_render_look`).

### Calibration on photographs

The realism gates of `daylight_street`, `aerial_oblique`, `overcast` and `blue_hour` (mean luma,
the dark anchor p5, the tonal range, colourfulness and the pale share) are calibrated on
reference photographs (`look_gates.CALIBRATION`, bands `photo-2026-12-11`; the overcast and
blue-hour sets were added that day). The photographs are measured with the
render's own metric code, `blender_worker.image_metrics` run in Blender on each image read as
the worker reads `render.png`. Each band spans what nineteen photographs in twenty of the kind
show: a two-sided gate runs from the 5th to the 95th percentile, a floor sits at the 5th and a
ceiling at the 95th. A render that fails one measures unlike almost every photograph of its
kind. `scripts/calibrate_look_gates.py` fetches the sets, measures them and proposes the bands.
The photographs themselves are not kept in the repository.

| Profile | Photographs | p5 / p50 / p95: mean luma | p5 (dark anchor) | range | colourfulness | pale |
|---|---|---|---|---|---|---|
| `daylight_street` | 88 daylight facade photographs, Wikimedia Commons (Copenhagen and Denmark facade categories; 13 material close-ups left out) | 0.36 / 0.49 / 0.65 | 0.01 / 0.08 / 0.22 | 0.60 / 0.79 / 0.93 | 15.5 / 46.8 / 90.4 | 0.02 / 0.11 / 0.44 |
| `aerial_oblique` | 48 Skråfoto obliques, 8 buildings drawn at random round each of 6 Danish city centres, 120 m round each | 0.33 / 0.47 / 0.58 | 0.15 / 0.23 / 0.30 | 0.44 / 0.54 / 0.69 | 12.7 / 17.7 / 22.6 | 0.03 / 0.08 / 0.21 |

What it changed from the drafts:

- **Real obliques are low in colour and lifted in shadow.** Skråfoto measures colourfulness
  12.7 to 22.6, and the draft floor of 28 failed every one of them. Its dark anchor reaches
  0.30, where the draft ceiling was 0.20.
- **Daylight photographs have more tonal range than the drafts asked for.** The range runs from
  0.60, where the draft floor was 0.50. Six of the seven daylight evidence renders of the
  photoreal packs (2026-12-09) measure 0.52 to 0.59 and now fail it: Tetragon's daylight
  renders are flatter than nineteen photographs in twenty. That is the gap the looks have to
  close next.
- **Auto-exposed aerials are brighter than real obliques.** They measure a mean of 0.60 against
  the obliques' 0.58 at most.
- **The washed-out Rådhus aerial** the research reviewed still fails, on its mean, dark anchor,
  range and pale share. Its colour is in the obliques' range, so its fault is brightness and
  haze.

The aerial profile's realism gates read the frame less its sky (`look_gates.SOURCES`), because the obliques they were calibrated on look down with no sky in them. `image_metrics` measures the same tones over the pixels the render's mask doesn't call sky (`ground`). Each gate's report row says which it read (`from`), and without a mask a gate reads the frame. The Rådhus iconic aerial is 54 % sky. Its frame measures a mean of 0.60, brighter than any oblique, but its ground measures 0.45, and that passes every aerial gate.

The defect gates stay stricter than photography: photographs clip highlights (street median
1.6 %, 95th percentile 18 %) and crush shadows a render need not. The glass gates and the
`overcast`, `blue_hour` and `interior` profiles keep their draft bands until sets of their kind
are measured. Each report says which gates are calibrated (`calibrated` per gate and for the
profile).

### The other looks on the Rådhus (2026-12-11)

The other shipped looks were rendered once each on the Rådhus, through `render_preset` at
preview quality with the site reference, and read against their gates. When they were
rendered, the overcast and blue-hour bands were still drafts. Read again against the bands
calibrated since (`check_render_look`, the stored metrics):

| Look, shot | Failed under the drafts | Failed under the calibrated bands |
|---|---|---|
| `nordic-overcast`, front (west) | pale 0.42 (max 0.40), glass ratio 1.82 (max 1.5) | glass ratio only (a draft gate) |
| `blue-hour`, front (west) | mean luma 0.50 (0.25–0.45), p5 0.15 (max 0.10), clip high 0.07 (max 0.01) | clip high only (a draft defect gate) |
| `aerial-oblique`, aerial | pale 0.49 (max 0.21), read on the ground | the same (calibrated already) |

**The overcast and blue-hour sets.** These come from Wikimedia Commons, freely licensed, with
each file's licence and author in its `sources.json`.

| Set | Photographs | What they show |
|---|---|---|
| Overcast | 104, from Overcast in Denmark, Berlin and the Netherlands | mostly streets and buildings, about a quarter shore, park or snow |
| Blue hour | 193, from Blue hour in Copenhagen, Denmark, Stockholm, Amsterdam and Flensburg | city fronts and waterfronts at dusk |

Against the drafts, the photographs moved the bands both ways:

| Set | Allows more | Asks more |
|---|---|---|
| Overcast | brighter frames (mean to 0.667), less colour (from 11.3), paler (to 0.511) | more tonal range (from 0.583, not 0.42), a darker anchor (p5 to 0.212) |
| Blue hour | brighter and darker frames (mean 0.157–0.505), less range (from 0.346), less colour (from 21.3) | less pale (to 0.07) |

The defect gates (clipping) stay stricter than the photographs, as they do for the street
profile.

**The aerial's ground.** The frame's ground was a cream plane, and real obliques show asphalt,
trees and roofs. The site reference's orthophoto was laid 25 mm under the ground, and in the
studio context (no 3D street round the building) the studio's own ground box covered it.

Now the studio ground lies 0.1 m lower under an orthophoto, and the photo is one plane over
its whole extent, with no 14 m street collar. Paleness fell from 0.49 to 0.38, with no new
failures. It still fails, for two reasons:

- The Rådhus's orthophoto covers about 240 × 185 m, so the frame's edges are still studio
  ground.
- The photo, taken in sun, is lit again by the render's sun.

Dimming the photo to 0.55 (as the neighbours' roofs are) brought paleness to 0.28, but it
crushed the shadows (`clip_low` failed), so it was not kept.

**A wider ground.** `prepare_site_reference(context_radius_m=…)` widened only the neighbours;
the ground photo stayed 55 m about the building. Now it is cut from the same wide photo, as
far out as the neighbours, at most 2048 px a side (`site_reference.GROUND_MAX_PX`).

The Rådhus, on a copy of the project at a 300 m radius:

- the ground ran 733 × 675 m at 2.8 px/m, with 629 neighbours;
- the aerial's paleness fell from 0.38 to 0.236, against the ceiling of 0.21;
- colourfulness rose from 18.6 to 20.2.

The frame now runs out to the plaza, the boulevard and Tivoli's lake. A wide ground is coarser
near the building (36 cm a pixel against 12.5 cm), so it is used only where a radius is given;
the default ground is unchanged.

**A de-lit ground.** What was still pale was the photo's own light. The orthophoto was taken in
sun, and the render lights it again: its sunlit paving decodes to an albedo near 0.5 (real
asphalt and stone are 0.1–0.35) and renders near white, and its baked shadows render near
black. `ortho_ground_delight` s flattens that baked light: the ground's albedo is
0.4^s · photo^(1 − s/2) (linear), its saturation raised by 0.3 s. At s = 1 sunlit paving (0.5)
becomes 0.28 and shade (0.04) 0.08. `aerial-oblique@2` sets 0.6; `@1`, released, keeps the
photo as it is.

The Rådhus aerial (`render_preset`, preview, the 300 m site reference), every gate read on its
ground:

| Ground | pale (max 0.21) | mean luma | range | colourfulness | gates failed |
|---|---|---|---|---|---|
| the photo (s 0) | 0.238 | | | 20.5 | pale |
| s 0.6 (`aerial-oblique@2`) | 0.034 | 0.485 | 0.68 | 20.0 | none |
| s 1 | 0.005 | 0.464 | 0.63 | 19.3 | none |

0.6 keeps the pale share inside the obliques' own spread (p5 0.025, p50 0.078), and the mean
by their median (0.47); at 1 it is less pale than any of them. The plaza reads as stone where it
was white.

### Overcast glass (2026-12-11)

Under `nordic-overcast` the Rådhus's front reads its glass 1.78 times brighter than its walls,
against the draft gate's 1.5. The rooms behind the glass barely matter: at `room_brightness` 3.0
(the look's), 1.5 and 1.0 the ratio is 1.78, 1.70 and 1.70. What the glass shows is the bright
overcast sky it reflects, set against dark red brick. On a dark facade under a bright overcast
sky, glass brighter than the wall is what a camera records too, so it is not a render fault.
The gate's 1.5 is a draft: photographs carry no glass and wall masks to calibrate it on, so its
ceiling stays as it is until there are glass masks for real photos, and the frame reports it.

### Blue hour's horizon (2026-12-11)

The Rådhus's blue-hour front clipped 11.9 % of its frame (the defect gate's ceiling is 1 %).
Nearly every clipped pixel (99.7 %) clipped in blue, in the band of sky above the roofs. The
meter lifted the dark facade towards the profile's target luma of 0.38, and the horizon's blue
ran out of headroom. Auto contrast couldn't help: even its least contrast clipped 11.8 %. A
lower target could:

| Target | clip high (max 0.01) | mean luma | gates failed |
|---|---|---|---|
| 0.38 (the profile's) | 0.119 | 0.486 | clip high |
| 0.30 (`blue-hour@2`) | 0.007 | 0.437 | none |
| 0.25 | 0.0001 | 0.393 | none |

`blue-hour@2` meters to 0.30, which keeps the most light without clipping; the sky deepens
and keeps its gradient. `@1` keeps 0.38. A look's override may now set `exposure_target`
alone: it was refused before the look was resolved, as `agx_look` once was.

## Photo-matched renders

`render_from_photo(project_id, build_id, collection, item_id)` renders the build from a Skråfoto
oblique's own camera (tetragon.photo_match):

- **Camera:** the photo's perspective centre, aimed through the middle of the building's walls,
  with the lens matched to the angle the photo window spans there. A window round a building
  from 2–3 km away asks for a 450–500 mm lens on the 36 mm sensor: it renders as a 200 mm lens
  on a narrower sensor (`camera_sensor_mm`, the same angle), and a far camera's clip runs past
  its target.
- **Sun:** at the photo's own date and time, on the site's latitude and longitude.
- **Result:** the photo window, the render, a 50/50 overlay (`photo-overlay.jpg` beside the
  render), the mean absolute luma difference, `edges` (below), and `compare_render_to_photo`'s
  deltas and diagnostics.

The render stands level. The photo's roll about its axis is reported (`camera.roll_deg`), not
rendered; the overlay and `edges` turn the render by it. On the Rådhus obliques it was 1.01°,
0.05° and, on a north-looking one, 7.3°.

**Edges: is the model where the photo shows it?** The luma difference mixes light with
geometry. `edges` (`tetragon.photo_match.edge_alignment`) compares shapes only. Both pictures
are taken to 480 px wide and the strongest 4 % of each one's gradient kept as its edges. The
render is turned by the photo's roll, then shifted up to 24 px each way to find where its
edges lie closest to the photo's. It reports, at the photo's size and in metres at the
building (`metres_per_px` from the matched lens and distance):

- `shift_m` (and `shift_px`): how far the model stands from where the photo shows it, right
  and down in the photo;
- `median_m` and `p90_m`: how far the render's edges then lie from the nearest photo edge;
- `matched_share`: the share of the render's edges within 2 px (at 480 wide) of one;
- `at_limit`: the best shift is the furthest tried.

Only the render's edges are measured against the photo's: the photo's edges include what the
model lacks (neighbours, trees, cars). Pillow only, about 0.1 s.

| Photo | Roll | `shift_m` | `median_m` | `p90_m` | `matched_share` (level) |
|---|---|---|---|---|---|
| looking east, 27 Apr 2025, 10:42 UTC | −1.01° | 0, 0.46 | 0.90 | 3.63 | 0.501 (0.464) |
| looking north, 27 Apr 2025, 10:16 UTC | 7.3° | 0, −1.48 | 1.48 | 4.95 | 0.373 (0.340) |

On the north photo, a sweep of the turn found the edges closest at 6–7.3°, the roll the
camera model gives. Turned by 0° the best shift was 24 px down; by 7.3°, 8 px up.

**The Rådhus, from the 2025 obliques** (the detailed model, preview, the 300 m site reference):

| Photo | Distance | Lens | Roll | Luma difference |
|---|---|---|---|---|
| looking east, 27 Apr 2025, 10:42 UTC | 2980 m | 492 mm | −1.01° | 0.165 |
| looking west, 27 Apr 2025, 08:56 UTC | 2947 m | 489 mm | 0.05° | 0.169 |

In both overlays the tower, roofs, courtyard and streets fall on the photo's. The building's
wall corners, projected through the photo's camera and through the render's, agree to within
1 % of the window. Both diagnostics say the render has more contrast than the photo (range
+0.14 and +0.16): the photos' haze is lighter than the render's shade.

## Metered exposure

`exposure: "auto"` meters the exposure instead of taking a number. In the same Blender run,
after the scene is built, a probe renders it small (at most 480 pixels wide, 16 samples)
through its own compositor finish. The probe's image is then saved again and again with the
scene's view transform, look and white balance at trial exposures, bisecting to the EV whose
weighted median luma reads the target: `exposure_target` (0.15–0.75), or the metering
profile's. The profile is the look gates' (`gate_profile`, else inferred):

| Profile | Target | Sky | Model | Context |
|---|---|---|---|---|
| `daylight_street` | 0.46 | 0.1 | 0.6 | 0.3 |
| `aerial_oblique` | 0.45 | 0 | 0.45 | 0.55 |
| `overcast` | 0.44 | 0.1 | 0.6 | 0.3 |
| `blue_hour` | 0.38 | 0.4 | 0.6 | 0 |
| `interior` | 0.42 | 0 | 1 | 0 |

Each part weighs its share however much of the frame it fills. The search runs over the
whole −8..+8 EV (a twilight sky 6° below the horizon needs about +6), to about 0.02 EV. The
scene is saved with the metered EV,
and the report's `exposure` gives the EV, the target, the metered luma, the weights, whether
the search hit an end (`clamped`) and the probe's size and time. Cycles keeps the probe's
scene data for the final render (`use_persistent_data`, saved on in the `.blend`), so the
probe costs little more than its own sampling. A number or None keeps its earlier meaning.

### Auto contrast

`agx_look: "auto"` (with `exposure: "auto"`) chooses the AgX look on the same probe. Daylight
photographs have a tonal range (the 95th less the 5th percentile luma) of 0.60 or more nineteen
times in twenty (look gates, calibrated). A flat street scene under AgX's medium high contrast
falls short, and a courtyard with a bright sky over its shade has range to spare.

The probe is metered again in turn under Medium High, High and Very High Contrast. The first
look whose probe reaches the profile's range floor plus 0.02 is kept, provided it clips no more
highlights than the profile's `clip_high` gate allows. The probe reads about 0.02 to 0.04
narrower than the final render, so it aims 0.035 lower (`AUTO_CONTRAST_*` in
`tetragon.rendering`). If no look reaches the floor, the widest that doesn't clip is kept. The
report's `exposure.contrast` gives the look chosen and each trial's EV, range and clipping.

`summer-day@2` uses it. On the Rådhus test shots (quick quality, 2026-12-10) it chose Very High
Contrast for the boulevard (range 0.53 to 0.64) and the plaza (0.52 to 0.63), which now pass
every calibrated gate. For the courtyard it kept Medium High (0.84), where more contrast would
clip the sky. The trials cost about a second each on top of the probe's render.

`summer-morning@1` is the light for fronts facing north-east to south-east, which no afternoon
or evening sun reaches (a look whose sun can't reach a facade says so; see how a look
resolves, above). On the
Rådhus's north-east rear front (39°), through `render_preset` (street-eye shot, preview
quality, with the site reference; 2026-12-11), its sun stands at 78.7°, 21° up, 40° off the
facade. It raked the brick as the look asks. The frame failed one calibrated gate, the tonal
range (0.53, at Very High Contrast), against six under `summer-golden@2` (bright, pale, the
glass). That shot looks up at the tower, so half the frame is clear sky with no ground. Its
range is short of the photographs' because of the framing, not the light.

`summer-golden@2` uses it too. On the Rådhus's three ranked facades, through `render_preset`
(street-eye shot, preview quality, with the site reference; 2026-12-11), it went against `@1`
like this:

| Facade | `@1`: range, failed gates | `@2`: range, failed gates |
|---|---|---|
| front (west) | 0.58: range | 0.65: none |
| rear (north) | 0.66: mean luma, p5, clip high, pale, glass | 0.66: the same |
| rear (south) | 0.70: glass spread and ratio | 0.70: the same |

It widened the one frame short of the photographs' range and left the two already past it
alone. The rear north shot fails on its exposure and haze, not its contrast: it is bright and
pale (mean luma 0.77), with or without auto contrast. That is still open.

A look's `agx_look` may also be set to `auto` in a call's own options (`render_preset`'s
`overrides`). The look's metered exposure supplies the probe, and the options are checked once
the look is resolved.

## Trees, hedges and lawns

`trees` (opt-in, up to 60; street, courtyard or garden context) plants illustrative trees, each
at `position_m` with `height_m`, `crown_radius_m`, `species` and `seed`. `plantings` (opt-in;
street or courtyard) lays clipped hedges along polylines and lawns inside polygons. All of it is
Tetragon's own procedural geometry and textures: no bought or downloaded models or textures,
and no render pack is needed (a pack's scanned grass, if staged, still lies under the lawns).

- **Trees** grow by space colonisation to their species' habit: `linden` an ovoid crown round a
  leader, limbs leaving it at every height; `elm` a vase of ascending scaffold limbs; `plane` a
  broad dome on spreading limbs; `birch` narrow, its twigs weeping; `blossom` a spreading cherry
  in full flower; `deciduous` grows as a linden. Branches taper by the pipe model from a flared,
  buttressed foot over surface roots to twigs about a centimetre thick, and sag with their
  reach; each tree leans and spreads its own way. The crown is lumpy, masses of foliage with sky
  between them, leafy outside and showing its limbs within.
- **Leaves** are cards on sprays (a twig and its leaves, clustered at the twig tips), cut to
  silhouettes drawn per species in numpy into an image packed into the `.blend`: a linden's heart
  shape, an elm's lopsided, doubly toothed leaf, a plane's lobes, a birch's diamond. Veins are in
  relief; a mottle, young leaves lighter at the tips, the oldest browning at the margin, a paler
  underside, and light through them against the sun. Each tree takes its own tints. A 12 m
  linden carries about 96,000 leaves, a 14 m elm about 200,000.
- **Bark** follows the species: a linden's or an elm's long plates between fissures, a plane's
  camouflage patches over a darker, ridged foot, a birch's white with dark lenticels over a
  black, fissured foot, a cherry's banded mahogany. Moss grows low on the north side (see
  `north_angle_deg`) and on the tops of big limbs.
- **Hedges** are sprays of small leaves, some 650 a square metre, rooted inside the clipped,
  billowing profile over a dark core and sparser at its foot. In bloom (`flower_color`,
  `flower_share`) that share of the sprays are twigs of four-petalled flowers in its colour.
- **Lawns** carry tufts of real grass blades, clumped, with clover patches, the odd daisy and
  dandelion, mown tips and mowing stripes (1.15 m bands the blades lean along). With an
  explicit `camera_location_m` there are about 900 tufts a square metre within 8 m of the camera,
  thinning with distance, none past 60 m where the lawn's texture carries it; without one, they
  are spread evenly, at most 400,000 a lawn.

Leaves, flowers and grass are small shared meshes that Geometry Nodes instances by the
thousand. The eight trees nearest an explicit camera (the first eight without one) grow their
own skeletons; the others share five per species, scaled and turned, each with its own tints.
On the development Mac, 54 trees with hedges and lawns take about 15 s of CPU to build, and
their render peaks at about 3.8 GB. The instancing modifiers are off in Blender's viewport: renders always show the foliage,
but the worker's ray casts do not see it, so foliage and grass never block the report's
`visibility` (trunks, limbs and hedge cores do). To see the foliage in an opened `scene.blend`,
turn on the "Tetragon instances" modifier's viewport toggle.

## HDRI lighting and scanned materials

Import local HDR/EXR lighting and JPG/PNG texture maps through `tetragon import-render-assets pack.json`
or MCP `import_render_assets(spec)`. Example manifest (paths must be inside allowed source roots):

```json
{
  "id": "daylight-v1",
  "environment": "/allowed/path/daylight.hdr",
  "materials": {
    "brick": {
      "albedo": "/allowed/path/brick-color.jpg",
      "normal": "/allowed/path/brick-normal.png",
      "roughness": "/allowed/path/brick-roughness.jpg",
      "displacement": "/allowed/path/brick-height.jpg",
      "repeat_m": [2, 2],
      "bump_m": 0.003
    }
  },
  "attribution": "Asset creator and source URL",
  "license": "CC0-1.0"
}
```

Only `albedo` is required for each material. Supported roles are `brick`, `tile`, `deck`,
`concrete`, `grass`, `gravel`, `plaster` (rendered facades and partitions) and `paving` (the
courtyard and street ground). Normal maps use OpenGL tangent-space orientation; normal,
roughness and height maps are linear data. Height maps drive shading bump, not CAD geometry.
Repeat dimensions are metres. Assets are copied, hashed and bounded to 64 MiB per file and
256 MiB per pack. Pack IDs are immutable; use a new ID to update assets. Rendering verifies
hashes and packs images into the `.blend`, preserving attribution in its world and report.
The importer validates file signatures but is not a general-purpose image malware scanner.

```sh
tetragon render my-building BUILD_ID --asset-pack daylight-v1 --view garden --context garden \
  --environment-rotation-deg 120 --environment-strength 1 --exposure 0.35 \
  --camera-azimuth-deg 24 --camera-height-m 3.2 --width 1920 --height 1200 --samples 96
```

Camera azimuth/height override perspective presets; axonometric framing stays orthographic.
Explicit height keeps perspective verticals parallel using lens shift. Without an asset pack,
the procedural sky/material workflow remains available. HDRI sunlight is illustrative, not
geolocated to the project. The local review uses CC0 Poly Haven lighting and scanned materials;
downloaded assets are private workspace data, not distributed with the Python package.
`render-packs/` records each pack's sources and hashes, and `scripts/fetch_render_assets.py`
rebuilds the packs (see New device).

### Architectural details

Re-export the render mesh after upgrading. Glass assigned to a balcony, railing,
sweep or freeform solid skips simulated room interiors. Window glass keeps its
interior treatment. This distinction leaves the selected glass shader intact.
Previously exported meshes retain the old default.

Use explicit material descriptions such as `stainless steel`, `aluminium` or
`powder-coated aluminium`. Bare alloys have satin finishes even when the steel
finish is galvanised. Use `stucco`, `render` or `kalkpuds` for plaster details.
Check colours and reflectance against an approved sample under matching light.
