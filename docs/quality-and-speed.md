# Quality and speed: what we measured, and the plan

Tetragon has to give the same result whichever agent drives it, so the quality
lives in the tool, not in one long session. This plan comes from rebuilding
Københavns Rådhus as a showcase (December 2026). Each item names what we measured
and how we'll know it worked.

## What we measured

**Render speed.** A 960 × 540 preview of the Rådhus took 375 s, of which the
path tracing was 36 s. The scene build took the rest:

- glTF street props imported into a scene that already held the model took about
  19 s each. Importing them into an empty scene took that from 173 s to 28 s.
- UVs were set loop by loop in Python. Vectorising them gave identical results.
- Material indices were assigned polygon by polygon; they now go in one call.

The preview is now 81 s. Every render report gives `timings_s` (scene, save and
render) so a slow stage shows up straight away.

**Disk.** Each render keeps a scene of about 1 GB, and previews filled the disk
(99 % full). Saved compressed, a scene halves in size for about 5 s more.

**Look.** These made renders look computer-made:

- Extreme settings: sun 2.7× and sky 1.35×, f/1.6, weathering 0.9 (it paints
  lichen camouflage over slate).
- Sun at the wrong time: a north-west facade lit from the front looks flat.
- One South African cumulus sky in every render.
- A yellow-grey clinker texture tinted red.
- Invented props, where the brief says "only add what is actually there".

**Accuracy.** The address pipeline gave an approximate roof (3.95 m median
error). The laser scan held what was needed:

- the tower: its plan size per height band, and its top within 0.1 m;
- the courtyard, as the scan's low cells;
- each wing's eave and ridge.

All of this was read by hand. The orthophoto had every neighbour's roof colour.

**QA.** A GUI QA run takes about 20 minutes per branch. One run failed only because
a screenshot macro left FreeCAD's saved window size behind, which changes the
click tolerance (18.4 mm instead of 16.4 mm). Nothing in the QA guards against
that drift.

## Plan

### Speed

1. **A warm Blender.** A render server that keeps Blender, the asset packs and
   the model's meshes loaded between renders, so a camera or sun change
   re-renders without rebuilding the scene.
   *Target:* under 15 s for a preview after the first.
2. **An asset cache.** Each glTF asset is converted to a `.blend` once per pack
   and appended from there.
   *Target:* props cost nothing after the first render.
3. **Hedges, lawns and leaves in numpy.** These are the last Python loops in the
   scene build (35 s of 77 s).
4. **Compressed scenes, and no scene for previews.** A `keep_scene` option, and
   zstd for finals. The validator accepts both headers.
5. **Incremental builds.** FreeCAD rebuilds only the elements a revision
   changed. A full build of the 1,010-element Rådhus is 2 minutes.

### Accuracy (evidence in, guesses out)

1. **Measured parts from the laser scan.** Towers, courtyards, wing eaves and
   ridges become tools rather than hand analysis: `tower_from_dhm`,
   `courtyard_from_dhm`, `wing_roofs_from_dhm`. Each reports its residual
   against the scan.
2. **Photo-matched renders.** A Skråfoto item carries its full camera
   (perspective centre, rotation, focal length, pixel pitch). A render from that
   camera, under the sun at the photo's own date and time, sits beside the
   photo and gives a pixel difference: a measure of how real the model looks,
   not an opinion.
3. **Colours from imagery.** Roofs from the orthophoto are done. Facades come
   next, sampled from the Skråfoto image that faces each wall, with lit and
   shaded walls told apart.
4. **Fenestration from photos.** Windows counted wall by wall from Skråfoto, as
   the case pipeline already requires, but proposed by a tool for an agent to
   confirm.

### QA speed

1. **QA that sets its own window.** The GUI QA sets FreeCAD's geometry and docks
   at start instead of trusting saved preferences, and checks its click
   tolerance before it runs.
2. **Look gates that run in seconds**, checked on every preview:
   - spire and roof clipping, by the frame's NDC test;
   - no white room-box blocks outside their walls;
   - facade light contrast above a floor, which catches flat frontal sun;
   - no texture with a periodic or camouflage spectrum on roofs or walls;
   - settings inside sane ranges.
3. **Parallel QA.** The QA of independent branches runs side by side in
   separate FreeCAD profiles, not one after another.

### Any agent gets the same quality

1. **Presets in the tool, not in a session.**
   - A look preset per region and season (`copenhagen-summer`): pack, sun and
     sky at 1.0, sane weathering and lens.
   - Camera presets for the architectural shots (3/4 at eye level with straight
     verticals, straight-on elevation, courtyard, elevated).
   - A sun chooser that picks a time giving raking or warm front light on a
     facade, from its orientation.
2. **Guardrails.** Render options outside photographic ranges are refused unless
   an override is given with a reason, for example a sun above 1.5×, f/2.8 or
   wider on architecture, or weathering above 0.5.
3. **Declarative buildings.** A facade described as bays, storeys, window types,
   cornices and parapets is compiled into elements. That replaces
   1,500-line hand-written build scripts, and a reviewer can check it against
   the photos.
4. **One command from address to package.** Address, then massing measured from
   the scan, then evidence (photos and colours), then the look preset, cameras
   and renders with their look gates, then drawings and the clash audit, then
   the package. Every stage is checkpointed and comes with its evidence. An
   agent's work is choosing and confirming, not hand-placing.
5. **Agent checklists in the tool's own docs.** These record what an agent must
   not do: invent context, turn settings to extremes, leave work uncommitted in
   a shared checkout, or skip the photo comparison.

## Order

1. QA window guard and look gates. They are small and stop regressions now.
2. Warm Blender and the asset cache, for the speed every iteration feels.
3. Measured parts from the scan, and photo-matched renders.
4. Presets, guardrails and the declarative facade.
5. One command from address to package.

## Build speed audit (2026-12-10)

Every build's report now says where its time went (`timings_s`). Each stage is timed: the model, the room audit, the save, the existing phase, the mesh, the STEP and IFC exports, the views (drawn in parallel processes, until the last one is drawn), the pages and the composed sheets. The total is timed too, and `views_each` gives each view's own time.

The showcase block has 4 storeys, 263 elements and 7 views. Its first build on this Mac took more than the 300 s build limit, and was refused. It sits near that limit: three builds took 236 to 276 s. The machine was shared with other work, and one quieter build took 118 s:

| Stage | Seconds (the 276 s build) |
|---|---|
| model | 24 |
| room audit | 36 |
| save | 7 |
| views (parallel) | 207 |

In the quieter build the views were section `aa` 75 s, the elevations 22 s each and the plans 12 to 13 s. The section bounds the views' time.

Profiled alone, the section's drawing spent 4.7 of its 11.8 s in 247 `Part.Shape.slice` calls. It sliced every element at the cut plane, including those the plane misses, and a slice that misses returns nothing. The drawing now slices an element only where its box along the view axis reaches the cut plane (`cut_by_plane`).

| View | CPU before (s) | CPU after (s) |
|---|---|---|
| section `aa` | 14.8 | 9.3 |
| reflected ceiling plan | 1.7 | 0.8 |
| stair callout | 1.0 | 0.8 |
| plans | 1.7 / 2.5 | 1.3 / 1.6 |
| elevations | 6.7 / 7.5 | 6.4 / 6.5 (no slicing: noise) |

All seven views drew byte-identical SVGs before and after. CPU time (`process_time`) is used because wall time on a shared machine varied up to threefold between runs.

The audit also tried a second change: cutting only the elements a view's clip box crosses, and keeping the rest whole without the boolean. It took 2 s more off the section, but it dropped a door and wall lines seen beyond the cut, so it was not kept.

Profiled alone, an elevation's line work (`elevation_ink`) spent its time in three places: meshing its elements for the depth buffer (3.1 s of CPU), fusing each pen class's walls (1.3 s) and the hidden-line projection (0.7 s). The meshing took 3.6 s of CPU for 1.1 s of wall time: OCC meshes on a pool of threads, and a build's sheets already run in parallel processes, a process per core, so each process's pool only oversubscribes the cores. A build's parts now switch OCC to their own thread (`serial_parts`). The meshes are the same: the triangles match, and every view's SVG is byte-identical.

Five alternating builds of the showcase on the build host (with another session's steady 2.8 cores of load):

| | Views (s) | Build total (s) |
|---|---|---|
| before | 4.05, 3.94, 3.83, 3.94, 3.92 | 12.60, 12.54, 12.41, 12.66, 12.62 |
| one thread per part | 3.31, 3.29, 3.25, 3.77, 3.32 | 11.82, 11.92, 11.84, 12.38, 11.94 |

Medians: views 3.94 s to 3.31 s (16 % less), total 12.6 s to 11.9 s. The section `aa` drew in about 3.8 s instead of 4.4. The gain should be larger on a busier machine, where the pools fight other work for the cores; that wasn't measured.

What is left:

- the elevations' meshing for the depth buffer and the walls' fuse, about 2 s of CPU each on one thread;
- ~~the section's two clip booleans, 4 s~~: done (2026-12-11). Only the elements the cut plane crosses are clipped; those wholly beyond it are drawn whole. The audit's earlier try of this was dropped because it "dropped a door and wall lines seen beyond the cut"; a ray cast along the view from each line that differs shows those lines were hidden (a door behind the showcase's corridor wall on one floor of four), so the one boolean over everything was drawing them wrongly. Median CPU over three alternating runs: showcase section 7.87 → 6.47 s; presentation study section 7.02 → 3.95 s, stair section 8.39 → 4.58 s. Of the presentation study's differing lines, sampled 25 at a time, 39 of 50 main-only lines were hidden; the other 11 were visible or undecided, balusters and stringers by their edges (inferred: the same lines, split at other points). Of 45 branch-only lines, 39 were visible, 6 undecided and none hidden;
- the room audit, 9 to 36 s. Since then its slowest part is fixed: each room was intersected with its level's whole wall envelope, a compound of every wall, and now only with the walls whose boxes meet the room's. Its CPU time on the showcase went from 8.8 s to 4.3 s, and the audit of its 46 rooms is exactly the same.
