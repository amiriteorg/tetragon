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
- `context_buildings` takes neighbouring buildings as massing in model metres;
  `tetragon.context_massing.massing(site, outlines, bounds_m, exclude_ids, walls=…)` makes them
  from GeoDanmark outlines (`building_outlines`): walls to the median roof edge, a simple roof,
  flush on the case's party walls, the case's own buildings and parts and low sheds left out.
  `context_windows: true` gives each neighbour a muted facade colour, windows in light frames
  and a darker plinth. Massing that holds the camera or hides more than half of a framed balcony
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

`street_fronts` (opt-in, with `context: "street"`, up to 8) lays a street along each listed facade instead, so a corner building gets both its streets. Each front gives its facade line in model metres, `line_m: [[x, y], [x, y]]` (the pavement starts there), and `side`, `"left"` or `"right"` of the line walking from its first point to its second, where the street lies. Its cross-section runs outward from the facade: `pavement_m` (default 3.5) of 600 × 600 concrete slabs whose last `setts_m` (0.3) are granite setts by the kerb; an optional `cycle_track_m` of asphalt at kerb height behind a flush granite kerb; a 300 mm granite kerb 120 mm over the asphalt; then the asphalt: an optional `parking_m` lane each side, marked by a line, and `carriageway_m` (7) with a dashed centre line. `symmetric` (default true) repeats the near side beyond the carriageway; false ends it with a kerb. The street runs `extend_m` (50) past the line's ends. The pavement lies at `terrain_elevation_m`, the asphalt a kerb below it, the paving round the streets as before. Where two fronts meet they join at the mitre through the facade corner and the corner of their pavements: no overlapping surfaces or gaps, and the slab courses turn the corner. A cycle track and the kerbs before the asphalt end on the crossing street's kerb line, the asphalt running on into the junction, and markings stop 2 m short of the crossing street's asphalt (the junction is drawn as the two streets meeting, not as a through street). Fronts on one street line, for a cycle track that starts part way, join half way between their ends. Nothing stands above the pavement: no trees, cars, people or street furniture. A scanned `paving` stays on the ground round the streets; the `paving` swatch tints it and the slabs. Illustrative, not surveyed.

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
- a `seed`.

The cars are modelled, not boxed: hatchbacks, saloons, estates and compact crossovers, 4 to 4.9 m long, each a smooth body with crisp panel lines. A body has a shoulder line, a bonnet sloping to the nose, a raked windscreen and a roof that tapers to the rear, with wheel arches cut round the tyres, bumpers, door shut lines and handles, and mirrors. The glass sits in black surrounds over a dim cabin: seats, dashboard and a steering wheel on the left. The head-lamps have projector lenses and running lights, lit by day as Danish law has it. The tail-lamps wrap round the corners, on some joined by a light bar. Front and back are blank Danish number plates, white in a thin red border. The rims are multi-spoke alloys over brake discs, in tyres with bulging sidewalls and tread grooves. Metallic paints sparkle under their clear coat, mostly black, white, silver, grey or dark blue.

A `"mixed"` lane adds panel vans (about one in six), low- or high-roofed, on steel or alloy wheels. A mixed lane of 80 m or more also has one 12 m city bus, in a yellow livery under a white roof, its windscreen wrapping round the corners and its double doors on the kerb side. At dusk (`lights_on`) the head-lights glow white, the tail-lights red and a bus's destination sign amber.

The cyclists ride Danish city bikes, step-through or diamond-framed. Each has mudguards, a chain guard, a rear carrier with its lamp, a front lamp, a kickstand and swept-back bars; some have a basket, and now and then one is a long-john cargo bike. The riders sit upright, legs and pedals in step, some in a helmet or with a backpack.

Cars and vans stand at least 8 m apart, a bus 11 m from the rest and bikes 3 m, each a little off the line, on open, level road (see `crowds`). None stands under the building, nor within 25 m of an explicit camera. Each car and van model is built once and shared, and each lane is one mesh, smoothed by subdivision at render, so 40 cars and 40 bikes build in about a second. The report gives `traffic`: the cars, bikes, vans and buses placed. Like the passers-by they are meant for the middle distance. Illustrative, not surveyed.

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
