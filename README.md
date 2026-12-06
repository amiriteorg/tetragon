<img src="assets/icon.svg" width="64" height="64" alt="">

# Tetragon

FreeCAD BIM modeling with an MCP server, command line and native workbench. Explicit building parameters and source evidence become editable solids, quantities and scaled drawings. Danish address services provide site context; original plans and photographs provide architectural evidence.

**Version 0.3.0 is a working modeling toolkit.** An address alone does not supply reliable dimensions or produce a verified as-built model.

## Capabilities

- Site/building/storey hierarchy, layered straight walls, hosted windows and panelled/glazed doors with real cuts, layered polygonal slabs, sloped projecting sills, rectangular gable/hip/mono/flat roofs and roofs over any outline (with overhangs and Revit's Two Cut - Plumb eaves), dormers cutting their roof, wall joins (butt, mitre or none at each end), and profile sweeps for cornices, gutters and other details.
- **20 built-in families**, including 360/480/600/700 mm masonry, IdealCombi/UnikFunkis/Vrögum reference joinery and four Danish steel balconies. Separate sash/glazing, unequal window rows, recessed openings, single/double glazed doors, individual deck boards and railing members; versioned custom presets.
- Mitered two-wall corners and deterministic butt/T/cross joins, preserving each wall and its layers. Native thickness edits update neighbouring walls and hosted openings. Builds audit wall overlap volume and supported-end contact, plus interior alignment and opening conflicts.
- Editable FCStd, STEP and IFC4 exports. Linked native TechDraw pages, SVG and vector PDF sheets/booklets on A3/A2/A1: architectural plans/sections with joined wall poche, hatch, opening dimension chains, room labels/areas, door swings, storey levels and opening tags; façades use TechDraw hidden-line projection. Selected-element sheets support larger-scale details.
- Numbered sheets with revision/date/status, model-linked dimensions and level markers, street/address annotations and source-aware sill schedules. Cadastral boundaries are site-plan-only; red dash-dot party-wall lines require an explicitly identified separating wall or adjoining gable/brandmur.
- Optional presentation sheets: bold plan cuts and room washes, coloured masonry/tile façades, compact Tetragon framing and model-derived axonometric renderings. A4/A3/A2/A1 are available. Plans/façades remain vector; axonometric views embed a depth-buffered model image. Surface colours and courses are illustrative, not product specifications.
- IFC storeys, stable element IDs, opening/void/fill relationships, material labels, source-evidence properties and optional map conversion.
- Datafordeler DAR/BBR v3 queries, Skråfoto image catalogue and Dataforsyningen WMS maps.
- Hashed local references, two-point plan calibration, traced-point conversion, evidence status, atomic revisions and rollback.
- **63 MCP tools**, a project schema resource and two prompts (a fast massing from an address, a source-first reconstruction). No arbitrary Python execution tool or network control port.

The [drawing study](examples/drawing-study.json) demonstrates two storeys, layered floors, cornices, external sills, a separating wall, separate site/floor views and a nine-sheet set. All its addresses and boundaries are synthetic. The [family showcase](examples/family-showcase.json) demonstrates the requested wall thicknesses, three joinery references and four balcony styles, with a 1:20 detail sheet. The [public building example](examples/courtyard-house.json) is a synthetic 35-element building-envelope study with two storeys. It has no interiors or surveyed address.

The [presentation study](examples/presentation-study.json) demonstrates an 864-element apartment block with 50 interior walls, 44 room outlines, eight outward-door balconies, internal return stairs and slab openings, external stairs, fitted kitchens/WCs, furniture, closed gables, cornices, sills, gutters/downpipes and 11 sheets. Three A3 1:20 balcony details dimension width, projection, guard/frame height and clear stair access. Dimensions, layout and address are synthetic; structural connections are not engineered. Stair parts use the existing slab/sweep tools.

## Setup

Use Python 3.11–3.14 for Tetragon and a separate FreeCAD Python with FreeCAD, Part, BIM and TechDraw available. IFC also requires FreeCAD's IfcOpenShell. Verified here: macOS ARM64, FreeCAD 26.3 (OpenCASCADE 8.0.2, Python 3.13, IfcOpenShell 0.9); the suite also passes on FreeCAD 1.1.4 (OpenCASCADE 7.8.1). See [FreeCAD 26.3](#freecad-263) for what changed. Linux is supported by the process/file-lock implementation but untested. Windows is not supported in this version.

```sh
uv sync --python 3.11 --locked
export TETRAGON_FREECAD_PYTHON="/Applications/FreeCAD.app/Contents/Resources/bin/python"
uv run tetragon doctor
uv run tetragon --workspace .tetragon load examples/courtyard-house.json
uv run tetragon --workspace .tetragon build demo --formats fcstd step svg ifc
```

`load` creates a project once; updating requires its current `--revision`. Each successful build prints JSON with a new immutable output directory, exports, bounds and quantities. Failed builds leave the previous successful build intact.

The default workspace is `~/Documents/Tetragon`. Set `--workspace` or `TETRAGON_WORKSPACE` consistently. `--source-root` / `TETRAGON_SOURCE_ROOTS` allow reference imports from specified directories; the workspace is always allowed.

### New device

On a new Mac (Apple silicon), in this order:

1. **FreeCAD 26.3.** Install the official [release](https://github.com/FreeCAD/FreeCAD/releases/tag/26.3) (`FreeCAD_26.3-macOS15-arm64.dmg`) into `/Applications`; Tetragon finds its Python there.
2. **Blender 5.2.1 LTS.** Install it into `/Applications`, or set `TETRAGON_BLENDER` to its executable.
3. **uv**, from [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/) or `brew install uv`. Then, in the checkout:

```sh
uv sync --python 3.11 --locked
uv run tetragon configure-key datafordeler        # hidden prompts; see Secure API keys
uv run tetragon configure-key dataforsyningen
uv run python scripts/fetch_render_assets.py --workspace .tetragon
uv run tetragon --workspace .tetragon doctor
uv run python scripts/install_workbench.py --freecad-python /Applications/FreeCAD.app/Contents/Resources/bin/python
```

`doctor` prints JSON. Besides FreeCAD and the keys it reports Blender, the [client profile](docs/client-profiles.md)
sales material resolves to, every render pack (installed or specified in `render-packs/`, each file
checked against its SHA-256) and the free space on the workspace volume. `warnings` lists what is
missing; it is empty on a device ready for full-quality output. Without a client profile, sales
decks use the neutral profile.

`fetch_render_assets.py` rebuilds the render asset packs described in `render-packs/`: Poly Haven
and ambientCG CC0 sources, downloaded into a temporary folder and checked file by file against
SHA-256. The few maps that cannot be downloaded (seeded procedural slate, graded brick and grass)
are regenerated by `scripts/derive_render_maps.py` with pinned Pillow and NumPy. Each pack is then
imported with the regular importer, so its manifest is the one the spec records. Rerunning skips
packs that are present and intact. A pack that differs stops the run.

### This Mac

FreeCAD uses a retained official DMG because there was insufficient disk space for a second app copy:

```text
~/Library/Application Support/Tetragon/runtime/FreeCAD_26.3-macOS15-arm64.dmg
```

`scripts/freecad-macos` verifies the image checksum before mounting and remounts after reboot, each image at a mount point of its own (`runtime/mount-<image>`), so an earlier version's mount left over until reboot is never used. After a reboot the first attach takes about two minutes while macOS verifies the image, and the first launch of a new image a few more while macOS checks its code; later launches take seconds. The installed `runtime/freecad-python` symlink is detected automatically; no runtime environment variable is needed on this machine. Unset a stale `TETRAGON_FREECAD_PYTHON` override. Keep this repository in place because the launcher and addon link to it.

```sh
scripts/freecad-macos --launch
uv run tetragon --workspace .tetragon build demo --formats fcstd step svg ifc
```

The launcher does not download software. On another Mac, install FreeCAD normally or retain the matching official [FreeCAD release](https://github.com/FreeCAD/FreeCAD/releases/tag/26.3). Expected image SHA-256: `ae6e50eac61e826b7beb48502f612f7ab7b28c0306a79f4e6c9625f047dfbb42`.

### Native workbench

**From FreeCAD's Addon Manager** (FreeCAD 1.1 or newer):

1. Open **Edit › Preferences › Addon Manager**.
2. Under **Custom repositories**, add `https://github.com/amiriteorg/tetragon` with branch `main`.
3. Open **Tools › Addon manager**, install **Tetragon**, then restart FreeCAD.
4. Choose the **Tetragon** workbench, then **Tetragon › Set up Python environment…**. The builds, audits, live models and the Studio run in that environment.
   - The command uses **uv** if it's installed (`uv sync --frozen` against the add-on's `uv.lock`). Otherwise it uses the first **Python 3.11–3.14** it finds: a venv, then `pip install --editable`, so add-on updates reach the environment.
   - It needs internet access to PyPI, and it shows the commands before running them.
   - The environment is the add-on's own `.venv`.

How FreeCAD loads it:

- `package.xml` declares the workbench in `freecad/Tetragon`, so FreeCAD runs that folder's `InitGui.py`.
- FreeCAD runs only the add-on's top-level `Init.py` at start-up. That file starts the same bootstrap, which puts the add-on's `src` on `sys.path`.
- This was checked with FreeCAD 26.3 on an add-on folder laid out as the Addon Manager installs it.

**From a checkout**, for development:

```sh
uv run python scripts/install_workbench.py --freecad-python scripts/freecad-macos
```

For a regular installation, pass its bundled Python. The installer detects FreeCAD's versioned user data directory and adds one reversible symlink. FreeCAD 26.3 keeps its settings in `v26-3` folders; until its first start it reads 1.1's (`v1-1`), and that start offers to copy them, the Tetragon link included. If you start fresh instead, run the installer again. Restart FreeCAD and choose **Tetragon**. Its commands toggle **Tetragon Studio** and the **project browser**, open a model, build a workspace project, inspect selected element evidence and browse family parameters.

### FreeCAD 26.3

FreeCAD 26.3 (3 December 2026, the release after 1.1) builds on OpenCASCADE 8.0, Python 3.13, Qt 6.11 and IfcOpenShell 0.9. Measured on twelve case projects (17 063 elements) rebuilt under both versions:

- **IFC.** The faceted bodies FreeCAD writes are closed and consistently oriented. 1.1.4 wrote 1 592 element bodies with open or wrongly oriented faces, whose volume a reader gets wrong (one 30.8 m³ roof read as 1 649 m³); 26.3 writes none. Identities, types, containment, materials and Tetragon's property sets are unchanged, and both versions' files pass schema validation. 26.3 gives each storey a Height quantity of 0; Tetragon writes the storey's height there. IfcOpenShell 0.9 has no BREP serialiser, so `SERIALIZE` stays off.
- **Geometry.** Every element is valid, with the same volume (one of 17 063 differs, by 5 mm³). Bounding boxes of curved gutters, downpipes and handrails differ by up to 2.8 mm, so `read_build_shapes` refuses a build made by the other version and names both: after switching, build again before auditing or probing an earlier build.
- **Booleans.** OpenCASCADE 8 waits for its thread pool in a loop, so `serial_booleans()` leaves its parallel booleans on in the GUI. Where a trim's faces nearly touch, it can leave a sliver face whose wire crosses itself (a dormer cheek under its roof); `trimmed()` then cuts again with a 1 µm fuzzy value and keeps the result only if it is valid.
- **Room audit.** A room's overlap with the walls is now measured in full; 1.1.4's boolean against the compound of walls missed most of it, so rooms that cross a wall are now flagged `crosses_wall`.
- **Workbench.** A 3D view's scene graph root is now a plain separator with FreeCAD's selection node as its child; `tetragon_views.selection_node()` finds it either way, so Tetragon's tools again select nothing they click. The draw styles keep their order; their labels changed case. A selection made before a tool now survives the tool's edit, so its temporary dimensions show again when the tool ends. The first start of 26.3 offers to copy 1.1's settings.
- **Start-up.** Importing FreeCAD now deletes every module bound in `__main__`, the caller's own included; `bootstrap()` puts back what the caller had.
- **Sheet text.** Qt 6.11's SVG renderer lays text out at its nominal size, where macOS's system font tracks a 7 mm title 26 % wider; `qt_text()` lays each run out at 100 units, as Qt 6.8 did. Qt 6.11 also warns about empty `<path d="">`, which draw nothing.

### Tetragon Studio

**Brand.** Tetragon's mark (`assets/icon.svg`) is three nested L shapes and a small square in white on blue `#0070FF`. Interfaces use white surfaces with that blue as the accent. Studio follows the same scheme in FreeCAD's dark theme, as do the workbench and command icons. Sheet frames carry the mark and a blue TETRAGON wordmark, and the default sheet `accent_color` is now `#0070ff`. Projects that set their own accent keep it on the frame's bars. The sales booklet's default wordmark, used when no client logo is supplied, is the mark plus TETRAGON; its colours and wording come from a [client profile](docs/client-profiles.md).

The first toolbar button opens a dockable Studio panel. It follows FreeCAD's light or dark theme and has seven tabs:

- **Project:** workspace projects with revision and latest build; build, open the model as built or *Live* (see the project browser below), drawings or folder. Status chips show the FreeCAD runtime, the keys and Blender.
- **Site:** address search (DAR prefix; note DAR writes for example `H.C.Andersens Boulevard` without a space), the base map or orthophoto with GeoDanmark building outlines, and BBR facts.
  - *Create project from outline* starts an estimated project: storeys from BBR, exterior walls along the roof outline.
  - *Bind to project* records the address and IDs. An existing georeference is kept, so modelled geometry does not move.
  - *Draw in FreeCAD* adds the outline as a polyline.
- **Skråfoto:** the newest oblique photo per direction, cropped around the building with the published camera model (approximate, not rectified). Add any view as a source.
- **Sources:** the project's references. Drag in PDFs or images, or use *Add files…*; files are copied and hashed. PDFs show an icon because FreeCAD's PySide has no QtPdf.
- **Families:** a *Families | Profiles* switch at the top.
  - *Families* lists built-in presets and the workspace's custom families, searchable and grouped by kind, with *Built-in*/*Custom* and *Reference*/*Concept* chips from each preset's `product` metadata.
  - Selecting one opens a form generated from `family-schema`, in sections per kind (for a balcony: Size, Railing, Handrail and deck, Underside, then collapsed Shape, Fixing and privacy screen, Frame and Appearance). A section opens itself when it holds a changed value, or one the family sets (a door's transom), and shows how many changed. Fields: bounded spin boxes with units, combos, checkboxes, comma lists for ratios, a layer editor for walls, JSON for structured parameters. A dot marks each value changed from the family, with a per-field reset.
  - A live preview draws the window or door elevation (bays, sashes, sprosser, leaves, sidelight, transom, swing marks: dashed for inward), the balcony plan and front elevation, a wall's layer section or a sweep profile. Openings and balconies use the build's own layout code (`opening_layout`, `render_mesh`). Click it, then scroll to zoom; drag to pan; double-click or *Fit* to refit; the expand button makes it taller.
  - About 0.4 s after an edit, `instantiate-family --validate` checks the values; errors appear under their field, cross-field rules above the form, and Insert/Save stay disabled until it passes.
  - *Save as custom…* stores a variant in `<workspace>/_families/`; saving an existing ID updates it at its expected revision, and a conflict says so with a *Reload* action. The supplier reference is kept by default, unless a changed value is one of the preset's published dimensions; the dialog then says so and leaves it unticked.
  - *Insert…* reads the current project, then asks for the element ID, storey and placement: host wall, offset and sill for openings; origin and rotation for balconies and roofs; start, end, role (exterior or interior) and the roofs or sweeps that cap it (`cap_by`) for walls; a path table (z above the storey) for sweeps. It shows the batch and applies it with `tetragon apply` at the project's current revision. If the batch fails, the dialog stays open with the error under the input it names (host, offset, sill, wall ends, path); on success the banner offers *Build*.
  - *Edit selection* opens the Tetragon element selected in the FreeCAD model in the same form, with Identity and Placement sections and, for walls, check lists for `cap_by` and `trim_by`. *Apply changes* saves it as a revision-checked batch; it is checked with `validate-element` as you type.
  - The copy button puts the element JSON on the clipboard.
- **Profiles** (inside Families) edits sweep profiles: x left of the path direction, y up, with the path at the origin crosshair.
  - Drag a vertex (snap off, 1, 5 or 10 mm); click an edge to add one; *Delete* removes the selected one; arrow keys nudge it. Voids are edited the same way: choose the ring, *Add void*, *Remove*. The mm grid adapts to the zoom.
  - Self-intersections, short edges, coinciding vertices and voids outside the outline are drawn red as you edit, with a sentence naming the edges and the build's own verdict. Width, height and area are shown. The vertex table and the canvas follow each other; undo and redo (⌘Z, ⇧⌘Z) cover every edit.
  - Generators (rectangle, half-round and box gutters, stepped and ogee cornices, L-angle/flashing, handrail, eave kick) and transforms (mirror, rotate 90°, origin to a corner, move by).
  - *Save as family…* stores a sweep, cornice or gutter family with material and display colour; coordinates are rounded to 0.1 mm. *Create in project…* sweeps the profile along a typed path, or the wire or edges selected in FreeCAD (converted to storey-relative z), and applies it like *Insert*. Opened from a sweep family's form, *Use in family* returns the edited profile to that form.
- **Assistant:**
  - *Claude Code* runs `claude -p` in the panel with only Tetragon's MCP tools allowed: no shell, file edits or web access. Follow-ups resume the same session.
  - *T3 Code* starts or continues a T3 Code thread (`t3 thread start/send --wait`) or opens the project in the T3 Code app (`t3 app`).
- **Settings:** masked Datafordeler/Dataforsyningen key fields. *Save* passes the key to `configure-key --from-file` through a private 0600 file that is deleted immediately. *Test* runs a small live call. Workspace and runtime paths are shown here too.

All Studio work runs asynchronously through `python -m tetragon.cli` in the project environment; FreeCAD's own Python needs no extra packages. The family commands Studio uses mirror the MCP tools and print JSON:

```sh
tetragon families --all                      # built-ins and custom families; plain `families` is unchanged
tetragon family-schema window                # form field specs: type, min/max, default, enum, unit, help
tetragon save-family family.json [--revision N]
tetragon instantiate-family danish-casement --parameters p.json --validate
tetragon apply PROJECT batch.json --revision N   # elements, remove_elements, notes; atomic
tetragon validate-element element.json       # {valid, errors}; used when editing a placed element
```

The saved family library has its own commands, for scripts and a family browser:

```sh
tetragon family ID                           # resolved parameters, lineage, children, usage
tetragon family-history ID                   # every revision, newest first
tetragon restore-family ID FROM_REV --revision N
tetragon family-from-element PROJECT ELEMENT NEW_ID --name NAME [--extends PARENT] [--tag T]
tetragon place-family PROJECT ID instances.json --revision N [--replace]
tetragon link-family PROJECT ID ELEMENT... --revision N
tetragon update-family-instances PROJECT ID --revision N [--element E] [--dry-run]
tetragon family-usage [--family ID] [--project P]
tetragon repeated-elements [--project P] [--kind K] [--ignore width_mm] [--min-count 2]
```

`--validate` and `validate-element` return `{valid, errors: [{loc, msg}]}` (with the `element` for the former) and exit code 0; missing placement (host, path, wall ends) gets neutral stand-ins, and host fit is checked by `apply`. `tetragon.profiles` (standard library only) has CCW sweep-profile generators (rectangle, half-round and box gutters, stepped and ogee cornices, L-angle/flashing, handrail, eave kick), transforms, metrics and checks that use the build's own polygon rules in `tetragon.geometry2d`. GUI QA: `scripts/freecad-macos --launch scripts/verify_studio.FCMacro` (see that file for its environment variables).

### Project browser and live models

The **project browser** (its toolbar button, or Studio's *Live*) is a dock beside the model tree, laid out like Revit's Project Browser. It shows the active model's project, else the one chosen at its top:

- **Views (all):** the project's drawings by view type (Floor Plans, with site plans; Elevations; Sections; 3D Views) and scale. Double-click opens the sheet from the latest build.
- **Sheets (all):** as *number - name*. Double-click opens the sheet.
- **Families:** the families in use, by category (Walls, Windows, Doors, Floors, Roofs, Balconies, Wall Sweeps, Sweeps, Gutters), with their instance counts. Selecting one selects its instances.
- **Levels:** each level with its elevation, its elements by category, and each element. Selecting rows selects their elements in the model, and selecting in the model selects their rows. (Revit's browser has no element list; this is Tetragon's.)
- **Builds:** the newest 20 with their revisions; double-click opens one as it was built.
- A filter matches names, ids and details.

**Go live** keeps a model in step with its project:

- It opens a private copy of the latest build in the temporary folder, so builds stay immutable. The copy drops the build's sheets, which draw every element and would redraw on every change.
- It brings the copy to the current revision, then follows every revision the CLI, MCP or Studio saves. Each one reaches the model only after `tetragon project` has validated it.
- A change is rebuilt element by element (`freecad_native.sync_document`): the elements added, removed and changed, the walls whose corners and junctions may follow a changed wall, and whatever FreeCAD finds depending on those. The result matches a fresh build of that revision; the native tests compare them element by element. An element deleted from the model by hand comes back with the next revision.
- When levels are added, removed or reordered, or the latest build came from an older Tetragon, the browser offers *Build* and then reopens live from the new build.
- If a saved revision doesn't validate, the model keeps the last good one and the browser says why. Elements whose rebuilt geometry is invalid are counted in the status line; the build stays the gate (validity, wall joins, roof caps, head-arch clashes).
- Closing the model ends the session and deletes the copy.

`project.json` stays the source of truth, and the live model writes nothing back yet: edit through Studio, the CLI or MCP. The session reads the project with:

```sh
tetragon project PROJECT     # the validated project, exactly as the FreeCAD worker receives it
```

### Working as in Revit

The Tetragon workbench lays FreeCAD out as Revit: a ribbon with Revit's tabs (Architecture, View, Modify, Manage), large buttons and Revit's small stacked ones, every command with its own icon (in FreeCAD's menus, Customize and command search too), the **Properties** palette above the **project browser** on the left (FreeCAD's Model panel is a tab behind the browser), and an **Options Bar** under the ribbon while a tool runs. Tetragon models navigate as Revit: the wheel zooms, a middle drag pans, Shift and a middle drag orbit (FreeCAD's own Revit navigation style; *Tetragon › View › Revit navigation* turns it off). Other documents keep FreeCAD's settings. **Manage › Project › Package** is Revit's File › Export for a proposal: it builds a project into its package (model, IFC, drawing set, schedules, manifest, zipped; see `tetragon package`) and opens the folder.

**Open and edit.** *Open* (Ctrl+O) lists the workspace's projects, MCP-made ones included, and opens one live; a project without a build is built first. Every edit is saved to the project through `tetragon apply` at the model's revision, validated, and the model follows:

- **Properties** (PP): the selection's instance values under Revit's groups and names (Constraints: Base Constraint, Base Offset, Unconnected Height, Sill Height, Head Height…; Identity Data: Mark, Element ID), with the **Type Selector** above them. A value takes effect on Enter. Several elements show their shared values; mixed kinds show what they share.
- **Edit Type** opens **Type Properties**: the type's values apply to every instance of the type, those of its family or, without one, those with the same type values. *Duplicate…* gives the selection a type of its own.
- **Undo** (Ctrl+Z) and **Redo** (Ctrl+Y) restore project revisions (`tetragon restore`); **Delete** (Del) deletes elements with the openings they host and their names in other elements' trims and caps. Outside a live model these keys are FreeCAD's own.

**Views.** Floor plans draw their level's door swings, from the code the sheets use, and tag their rooms with name and area; sections and elevations draw the levels as dashed datum lines with their names and heights. *Section*: draw its line in a plan; the view looks to the left of the line as drawn and opens once saved. *Level* (LL): click its height in a section or elevation (snapped to 50 mm); the model is rebuilt for it, and *Make Plan View* (on, as in Revit) adds its floor plan. *Grid* (GR): click each grid line's start, then its end, in a plan; it is named on from the last (1, 2, 3; A, B, C; Z then AA), and the tool stays on for the next, as Revit's does. Plans draw grids at their cut, sections and elevations where they cross them, each with its bubble beyond its end. Click a grid's bubble, in any of them, to rename it: type the name and press Enter (Esc leaves it); a name another grid has is refused. Revit edits a selected grid's name there; Tetragon's grids aren't FreeCAD objects to select, so the click on the bubble opens the box. *Floor Plan* (View › Create) asks which levels, as Revit's New Floor Plan does, and makes a plan of each, named after its level and cut 1200 above it. Double-click a view in the project browser to open it in a window of its own, with Revit's tab title (*Floor Plan: Ground plan*, *Section: A-A*, *Elevation: South*, *{3D}*), a white background, an orthographic camera, the plan's view range (cut height down to its level), a cut fill where it cuts walls, floors and roofs, and a **View Control Bar** (scale, visual style, temporary hide/isolate). Open views are cut again after every revision.

**Sheets.** In a live model, a sheet under *Sheets (all)* opens as Revit's *Sheet: A-101 - Ground plan*, in a window of its own, drawn from the live model as it is now: by the build's own sheet job (`tetragon.subtasks`) in a FreeCAD process of its own, from a snapshot of the model's shapes, so it is what the next build's sheet will be and FreeCAD stays responsive. After each revision the sheet in front is drawn again (the others when brought forward); *Refresh* draws it on demand, *Export PDF…* saves its page; the wheel zooms, a drag pans, a double-click fits. *Sheet* (View › Sheet Composition) makes a sheet of several views, as Revit's Sheet and Place View do: its number (the next one, as Revit numbers sheets), name and title block size, and the views ticked, placed side by side; drag a view on the sheet to move it (the views already drawn are composed again, not drawn again). Each view keeps its own sheet. An outline sheet's title block now shows its sheet number in the corner that read "TETRAGON" (still there without a number). Without a live model, sheets open the last build's PDF.

**Schedules.** *Schedules/Quantities (all)* in the project browser lists Revit's starting schedules for what the project has: doors, windows, walls, floors, stairs and rooms (`tetragon.schedules`); *Schedules* (View › Create) opens one by category. A schedule opens as *Schedule: Window Schedule* in a window of its own, a row per element by level, type and mark, with its lengths, areas (wall areas less their openings, floors less their holes) and grand totals, and is filled again after every revision. As in Revit, typing into a cell of the row's own value (Mark, Sill Height, Head Height, a wall's height, a room's Name) edits that element, and a cell of its type's value (a door's or window's Width or Height) edits every element of the type; the edit is saved like any other, so Undo takes it back. Selecting rows selects their elements; *Highlight in Model* shows them in the view used last; *Itemize every instance* off lists each type once with its count; *Export…* saves CSV. Schedules aren't saved in the project: Tetragon's format has none. `tetragon apply` now takes `rooms` too.

**Placing (Architecture).** *Wall* (WA): click the start and each end; walls chain until Esc and show their length as a temporary dimension, and the wall's faces as it will stand. The Type Selector lists the project's wall types and Revit's basic ones it hasn't got yet (Interior - 100 mm Partition, Interior - 120 mm Brick, Exterior - 360 mm Masonry, Exterior - 408 mm Brick Cavity). The Options Bar's *Location Line* is the line the clicks draw, as in Revit: *Wall Centerline*, *Finish Face: Exterior* or *Finish Face: Interior* (the centre line then stands half the wall's thickness in from the face drawn; Tetragon's exterior face is to the right, from start to end). Along a face, each wall of a chain runs to where its centre line meets the last one's, and the last to the first's where the chain closes, so the walls join at their corners. It stays as chosen for the next wall tool. Tetragon's walls have no core layer, so Revit's core options aren't offered. Every tool that takes points snaps as Revit does, nearest first, and marks the snap with Revit's glyph: wall and grid ends (a square), where wall centre lines and grid lines cross (a cross), a wall's midpoint (a triangle), onto a wall or grid line (an hourglass, Revit's Nearest; where a 15° direction meets it, if there is one), along a 15° direction, else to the 10 mm increment. So *Aligned Dimension* measures grid to grid: click by one grid, then by the next square across. *Door* (DR) and *Window* (WN): point at a wall, see the opening and its distances from the walls beside it to its centre, click to place it. A door opens to the side of the wall the cursor is on, as Revit's faces it, and its swing shows before the click. *Floor*: sketch the boundary; click the first point again or press Enter (its top is at the level); or tick *Pick Walls* and click the walls around it in order. A click picks what the view cuts, as in Revit: in a plan, a wall before the floor below it; Pick Walls and doors and windows take the wall even through an opening. *Roof* (by footprint) starts with *Pick Walls* ticked, as Revit's: click the walls around it in order and press Enter. The roof lies on their outer faces, every edge sloping, and runs the Options Bar's *Overhang* past them; its underside meets the walls' top, and the walls are attached to it (capped by it and raised to reach it), so an edge made a gable with *Defines Slope* turns its wall into a gable. Untick Pick Walls to draw a rectangle by two corners along one edge and its width, at the Options Bar's eaves height. *Rafter Cut* is Revit's: *Two Cut - Plumb* (first) ends every eave in a 20 mm plumb fascia and a level seat for a cornice; *Plumb Cut* cuts through the slab. *Dormer* (Architecture › Build, beside Roof): point at a roof slope and click where the dormer's front goes; it stands over the eave whose slope that is, its offset along the eave and its setback read off the click, and opens the roof itself. The Options Bar takes its type, *Width*, *Roof* (gable, hip, shed, flat) and *Window* (one centred in its front); in a plan, where the roof lies above the cut, the click picks the level's roof under it. One that would cross a ridge, hip, valley or the eave is refused with the build's reason. *Component* (CM): a door, window or balcony family from the library (built-in and saved), placed on the wall clicked: openings centred there, balconies against its outside face. *Sweep* (Revit's Wall Sweep) starts with *Pick Walls*: click the walls along the run and press Enter, and the cornice or sweep runs on their exterior faces at the Options Bar's height, mitred where they meet and closed round a building. *Gutter*, and Sweep with Pick Walls unticked: a gutter, cornice or sweep family along picked points at that height; Enter finishes. A gutter also hangs on a roof's eave, as Revit's Roof: Gutter: point at an eave (a gable's long sides, a mono-pitch roof's low side, every side of a hip or flat roof) and click; it runs the eave's length. On a Two Cut - Plumb eave its back is against the fascia and its rim at the fascia's foot; under a plumb cut through the slab its rim is at the roof's underside and its inner edge a quarter of its width in under the roof's edge. It follows the roof, as Revit's does: an edit to the roof (moved, turned, a new pitch or overhang) moves the gutters on its eaves in the same save, and deleting the roof deletes them. Tetragon records no host for a sweep, so a gutter is the roof's while it lies where that roof's eave puts it. *Stair* (Architecture › Circulation), sketched run by run as in Revit: click the middle of its first riser, then where the run ends; whole risers fill it, no taller than 180 with goings of 280 (Revit's defaults), and the Options Bar says "N risers created, M remaining". A run short of the top ends at a landing as deep as the stair is wide; the next click turns the next run off it, straight on, left or right. The run that reaches the level above finishes the stair; Enter gives the current run what remains. *Actual Run Width* sets its width. It is saved as one stair element (`kind: "stair"`, below), listed under *Stairs* in the project browser; Properties shows Revit's stair values (base and top level, risers, riser height, tread depth, run width, runs, landings), and Move, Copy, Rotate and Mirror take it whole (mirrored, it is drawn the other hand). An older stair saved as separate parts (`stair_<n>_…`) still selects, lists and copies as one, and becomes a stair element when its values are edited. *Desired Number of Risers*, *Actual Tread Depth* and *Actual Run Width* are editable there: the stair is drawn again from its own parts, keeping its runs' risers, its turns and its name (the last run takes what a new riser count leaves). The opening in the floor above is yours to cut. *Room* (RM, Architecture › Room & Area): point inside walls and the room a click would place shows, its outline at the walls' faces and its area; a click places it, named on (Room 1, Room 2, …; rename it in a room schedule) and tagged where clicked, and the tool stays on. Its outline is the space the room audit finds there (`room_audit.RoomRegions`: walls cut 1 m above the floor, openings closed), so it passes the audit. One room per space, as in Revit: a space whose room tag stands in it already is refused, as are a click in a wall, a space the walls leave open, and one around a wall standing free (a room has no holes). *Room Separator* (Room & Area): click each line's start, then its end, in a plan; the lines chain until Esc. Each bounds rooms where no wall does, as between an open kitchen and its living room: Room, the room audit and its proposed outlines take it as a boundary, and the rooms either side meet on its line. A line that ends free or stands free inside a space changes nothing. It is saved as a room separation line (`room_separators`, below) and builds nothing; live plans and the build's working plans draw it as a thin line, sales plans don't. A click on a grid line, a room separation line or a room's tag, in a live floor plan with no tool running, selects it as Revit does, highlighted in blue (FreeCAD has no objects for them); *Delete* (the Delete key) then removes it from the project in one edit, and Esc or a click elsewhere lets it go. A click on a grid's bubble still renames the grid. `apply` takes `remove_rooms` too. The Options Bar sets level and type for each, and height and chain for walls; Esc twice or *Modify* (MD) ends the tool.

**Modify.** *Move* (MV) and *Copy* (CO) the selection: click the start point, then the end. Doors and windows slide along their wall unless the wall moves with them; copies get new ids and keep their openings with them. A moved wall keeps its joins, as in Revit: the walls with an end on it (at a corner or a T-junction) stretch along their own line to it, their doors and windows staying put, unless *Disjoin* is ticked. *Align* (AL): click the reference line, then the line to bring onto it: a wall's face (or its centre line, with *Prefer: Wall centerlines*) moves square to itself onto a parallel reference, its joined walls following; a door's or window's jamb slides along its wall; a grid line is picked in any level's plan, as the reference (a wall's face onto a grid) or as the line to move (a grid onto a wall's face, moving square to itself); *Multiple Alignment* keeps the reference. *Rotate* (RO): the centre, then a start and an end ray (15° snaps), or type the angle. *Mirror - Draw Axis* (DM): two points; *Copy* is on by default, as in Revit. *Trim/Extend to Corner* (TR): click the part of each wall to keep; both run to where they meet, their openings staying put. *Wall Joins* (Modify › Geometry): click a corner where two walls meet to set its join to the Options Bar's *Butt*, *Miter*, *Disallow Join* or *Auto*; Butt again swaps the wall that runs through, as Revit's Next. *Attach Top/Base* and *Detach Top/Base* (Modify › Modify Wall): select or click walls, then the roof, floor or sweep over them; attached walls are capped by it and raised to reach it, so loft partitions and knee walls follow the slope, and detached ones go back to their level's height. *Offset* (OF): set the distance in the Options Bar, then click a wall's face: it is copied that far that way (*Copy*, on as in Revit, copies the wall alone) or moved, its joined walls following; the tool stays on. *Split Element* (SL): click a wall, sweep or gutter where to cut it; the part past the cut is an element of its own, with the doors, windows and gutter outlets standing in it, and elements cut or capped by it are cut or capped by both parts; a door standing across the cut is refused. *Delete Inner Segment* takes two clicks and removes the part between them with what stands in it. *Array* (AR): Number counts the members, the selection the first; click the start and end point, the end being the second member (*Move To: 2nd*) or the last (*Last*). Each member is a plain copy: Tetragon has no groups, so Revit's *Group and Associate* isn't offered. *Selection Box* (BX, Modify › View): crop the 3D view in front to a box 300 mm clear of the selected elements, as Revit does; from a plan, section or elevation it crops the model's {3D}. The box's edges show in grey; it stays through every edit, and *Section Box Off* (beside it) takes it off. Revit's grips to resize the box aren't there yet. *Match Type Properties* (MA, Modify › Clipboard): click the element whose type to match, then each element to give it that type, as the Type Selector does (its type values and family; each keeps its own placement and joins); Esc to pick another, Esc again to finish. Elements of another category, and stairs, are refused. *Defines Slope* (Architecture › Build, beside Roof), as Revit's Edit Footprint: click an edge of a roof by footprint (an outline roof) to make it stand as a gable, again to make it slope; a roof whose slopes would no longer meet, or with no edge left sloping, is refused. *Repeat Last Command* (RC). *Copy to Clipboard* (Ctrl+C) and *Paste ▸ Aligned to Selected Levels* (Modify tab, Clipboard panel), as in Revit: pick levels in *Select Levels* and the clipboard's elements (all of one level) stand in the same place on each, in one edit that one Undo takes back. A door or window copied without its wall goes into the wall standing in its wall's place there, the same way round; a join to a wall left behind goes to the wall in its place; what already stands there is not pasted twice, and what can't be placed is listed (`placing.pasted_to_levels`). *Paste* (Ctrl+V, Paste from Clipboard, the split button's click) shows the clipboard's elements as outlines under the cursor, the middle of their extent at it, and a click places copies there on the view's level (the Options Bar's), in one edit; on another level a door or window copied without its wall goes into the wall standing where its wall would go (`placing.pasted_at`). *Paste ▸ Aligned to Current View* puts them in the same place on the level of the floor plan in front, and *Aligned to Picked Level* on the level whose line you click in a section or elevation (the Options Bar names it under the cursor). Revit's Aligned to Same Place and to Selected Views aren't there yet. Mirrored walls are reversed so their outside stays out, their doors and windows re-measured and doors changing hand.

**Families.** *Edit Family* (Modify › Mode) opens Revit's **Family Editor** on the selected instance's family: its type parameters beside a live preview (Studio's). *Load into Project* saves the family as a new revision in the saved library (`save-family`, revision-checked) and moves its instances in this project to it, keeping what each instance overrides (`update-family-instances`, whose `--dry-run` now also returns the records it would save). A built-in family changes only with Tetragon: *Save As New Family* saves one built on it, and the selected instance takes it. Walls, floors and roofs are system families: their types change in Type Properties.

**Temporary dimensions.** Select one wall, door or window and Revit's temporary dimensions show: a wall's from its centre line to the nearest parallel walls on each side, a door's or window's from the centre lines of the walls beside it to its own. Click a number, type a new one and press Enter: the element moves there (a wall's joined walls follow), saved like any edit; Esc leaves it.

**Annotate.** *Aligned Dimension* (DI): two points. *Text* (TX): a point and the note. *Tag by Category* (TG): click an element for its mark, or its type's name. Both are saved with the view's drawing (`tetragon apply` now takes `drawings` and `storeys`), shown in the view and drawn on its sheet by the next build; an outline sheet refuses them until its Detail is architectural.

While the Tetragon workbench is active, Revit's default keyboard shortcuts work: type the two letters one after the other. *KS* lists them as FreeCAD has them bound, with *Customize…* to change them.

| Keys | Command | Keys | Command |
|---|---|---|---|
| WA | Wall | EH / EU | Hide / Unhide in View: Elements |
| DR | Door | VV | Visibility/Graphics (model categories) |
| WN | Window | PP | Properties |
| MV / CO | Move / Copy | DI / TX | Aligned Dimension / Text |
| RO / DM | Rotate / Mirror - Draw Axis | TG | Tag by Category |
| CM | Component | TR / RC | Trim/Extend to Corner / Repeat Last Command |
| LL / GR | Level / Grid | AL | Align |
| OF / SL | Offset / Split Element | AR | Array |
| MD | Modify (end the tool) | SA | Select All Instances (same family, or same type) |
| ZF / ZA | Zoom to Fit / All to Fit | WF / HL / SD | Wireframe / Hidden Line / Shaded |
| ZR / ZO | Zoom in Region / Out (2x) | KS | Keyboard Shortcuts |
| HH / HI | Temporary Hide / Isolate Element | Ctrl+O | Open |
| HC / IC | Temporary Hide / Isolate Category | Ctrl+Z / Ctrl+Y | Undo / Redo |
| HR | Reset Temporary Hide/Isolate | Del | Delete |
| RM | Room | Ctrl+C | Copy to Clipboard |
|  |  | Ctrl+V | Paste from Clipboard |

*Shaded* is FreeCAD's "as is" for Tetragon's elements (their edges over their colours); FreeCAD's hidden-line style draws every surface's mesh, so views open shaded. In the Tetragon workbench these keys win over FreeCAD's commands that share them (among them BIM's Wall, Window, Component and Space, Draft's Move, Rotate and Dimension, and FreeCAD's Undo, Copy, Paste, Open and tree selection): the workbench gives its commands a priority of 100 in *Shortcut/Priorities*, the list FreeCAD's Customize dialog edits, unless you have set one there.

GUI QA: `scripts/freecad-macos --launch scripts/verify_live.FCMacro` drives a real FreeCAD window through all of this (see that file for its environment variables; it needs a scratch workspace). Its building is one section of a Copenhagen-style apartment block (`scripts/qa_block.py`): four storeys and a roof storey with dormers, a stairwell between two flats a floor, courtyard balconies and a bike shed. The QA's tools finish its ground floor as a user would: the kitchen and bath walls, a window and doors, both flats' floors, the stair, a pantry, the kitchen opened to the living room, the shed's roof, gutter and windows, and a first-floor balcony. The run takes about 15 minutes and needs FreeCAD in front: typed shortcuts reach only the active window.

### Site data, outlines and Skråfoto views

| CLI | MCP | Output |
|---|---|---|
| `tetragon site <dar_id> [--radius 60]` | `site_overview` | Address, BBR summary, maps, outlines (address building flagged), Skråfoto list |
| `tetragon skraafoto-view <collection> <item_id> --easting E --northing N [--height H] [--size-m 60]` | `view_skraafoto` | Building-centred JPEG |
| `tetragon heights <dar_id>` or `--easting E --northing N` | `building_heights` | Ground, eave, ridge and roof-top heights, roof form and pitch, party-wall edges, a profile across the building, both DHM grids as GeoTIFFs |
| `tetragon parcels [<dar_id>] [--project ID] [--radius 60]` | `site_parcels` | Cadastral parcels (matrikelnummer, ejerlav, boundaries) with the address's parcel first; with a project, also in its local mm for site-plan parcel lines |
| `tetragon outline-project <dar_id> <project_id> --name NAME [--heights]` | `create_project_from_outline` | New estimated project; `--heights` measures it in the DHM first |
| `tetragon street-view --easting E --northing N [--height 6] [--from-easting E --from-northing N]` | `view_street_view` | Optional Google key: the nearest outdoor panorama turned toward the point, as a JPEG |
| `tetragon geocode "<address>" [--region dk]` | `geocode_address` | Optional Google key: free-text geocoding, with EPSG:25832 coordinates inside Denmark |

Images are written to `<workspace>/.cache/studio/`.

- **Outlines** come from GeoDanmark (`geodkv_v001:bygning_current`) through the Datafordeler WFS. They are measured on the roof, not the wall faces.
  - `outline-project` collapses edges shorter than three wall thicknesses (and a metre) into corners. FreeCAD mitres two walls only where the mitre runs no further along either than four half-thicknesses or half its length: a turn sharper than about 150°. Where an outline turns back that sharply (a spike along a gutter, a slit between wings, a wedge's tip; 19 of 566 outlines around the benchmark's six squares), the sharpest corner first is cut square to its bisector, if that leaves every wall its minimum length, or else its two edges become one, cutting off the spike or filling in the slit. A warning and a note give the area cut off and filled in. An outline whose corners all mitre keeps every corner.
- **North:** plans of a project with a map origin (EPSG:25832) carry an arrow to grid north, labelled "N (grid)", turned by the site's north angle; grid north lies within about 3° of true north in Denmark. Without an origin, plans keep a mark along local Y, which claims no north.
- **Plans** come from Plandata.dk's open WFS (no key): the adopted local plans (`lokalplaner`) and municipal plan framework areas (`kommuneplanrammer`) containing the address, with number, name, use, adoption date, the plan's PDF and the limits its register gives (plot ratio, max storeys, max height). `outline-project` keeps them (`plandata.json`), warns where the building's ridge stands above a local plan's maximum height, and the proposal package names them. The plan's own text governs (`tetragon planning`, MCP `site_planning`).
- **Parcels** come from Matriklen (`mat:Jordstykke_Gaeldende`) through the Datafordeler WFS, as GML in EPSG:25832. They give the registered boundary; only a surveyor (landinspektør) fixes the legal one on site.
  - `outline-project` keeps the address's parcel (`matrikel-parcel.json`), and the standard site plan draws its boundary, labelled with the matrikelnummer, at the given scale or a coarser one the plot fits; a plot that fits no standard scale is left off. Where Matriklen gives no parcel, the project is made without it, with a warning.
- **Heights** come from Danmarks Højdemodel (`dhm_overflade` and `dhm_terraen`, 0.4 m laser-scanned grids in DVR90) through the Datafordeler WCS, with the same Datafordeler key. GeoDanmark's one roof height per corner is often a chimney or a ridge seen side-on; the surface model measures the whole roof.
  - **Ground** is the median terrain inside the outline and 3 m around it.
  - **Roof cells** are 2 m or more above the terrain and 0.6 m or more in from the outline.
  - **Ridge** is their 95th percentile, so chimneys don't count.
  - **Eave and pitch** come from a line fitted to the lowest fifth of roof heights at each distance from the free edges. Edges shared with a neighbouring outline are party walls (brandmure), not eaves, so they are left out. The eave is that line at the outline.
  - **Warnings** flag mansard and mixed roofs, which don't rise evenly, and chimneys or trees above the ridge. Read the profile in those cases.
  - **Validation:** pitched Copenhagen blocks fit within 0.01–0.1 m RMS at 40–44°.
- **Google Maps Platform (optional)** works with your own key. Run `tetragon configure-key google_maps` (or set `TETRAGON_GOOGLE_MAPS_API_KEY`); `doctor` lists it under `optional_providers`.
  - **Street View** finds the panorama nearest the target point, or nearest a viewpoint you give. The metadata lookup is free. The image is turned toward the target, using the true bearing, not grid north, which is about 3° off in Copenhagen.
  - **Reference only:** use the images to read windows, colours and plinths. Never put them in renders or deliverables, and never trace them as geometry. They stay in `.cache/studio`, and the Google Maps Platform Terms apply.
  - **Panorama positions** can be a metre or more off, so calibrate distances on a known storey height.
  - **Not offered:** satellite and 3D tiles, which Google refuses for EEA accounts.
  - **Coordinates:** Tetragon converts between ETRS89 and EPSG:25832 itself (`tetragon.geodesy`, Krüger series), within 2 mm of Dataforsyningen's transformation service.
- **`outline-project --heights`** uses those figures:
  - The model's zero becomes the DVR90 ground (`vertical_datum: DVR90`), so context buildings stand at their true heights.
  - The storey height becomes the eave height over the BBR storey count, unless you pass one.
  - Where BBR has no storey count, the eave counts them, at about 3 m a storey, with a warning (`--storeys` overrides). Without `--heights`, such a building needs `--storeys`.
  - Walls on shared edges are marked `party_wall`.
  - The heights are attached as `dhm-heights.json` and cited as evidence.
  - **Roof:** one `roof` element covers the whole outline (`roof_type: outline`). Its facets come from the outline's weighted straight skeleton (`tetragon.roof_skeleton`): eaves rise at the DHM pitch, while party walls and free ends where the DHM surface stands high stay put as gables. The roofs meet in hips, valleys and ridges over any plan: L, T, U, stepped or angled.
    - **Geometry:** the roof solid is the columns under its facets, less the same mass lowered by thickness / cos(pitch). Every slope keeps its normal thickness, and a gable keeps that strip standing on its wall.
    - **Edge:** the roof follows the outline 30 mm out, so no wall corner lies on its edge. The top storey's walls stand to the ridge and are capped by it.
    - **Self-check:** the skeleton checks itself (the facets tile the outline and each is planar) and declines rather than make a wrong roof. It is then tried again with neighbouring edges almost in line given one weight, and then with only the party walls as gables (measured gable ends become hips). Only then do rectangular wings (`tetragon.roof_wings`) roof near-orthogonal outlines instead.
    - **Slopes that change (`profile`):** where one pitch fits the DHM loosely, a profile of up to three straight slopes, each under 75°, is fitted instead: a mansard, or a roof cut flat near the top. Its knees (`[run_mm, rise_mm]`, measured in from every eave) cut each facet into planar bands, and `pitch_deg` is the slope above the last knee. The underside keeps every slope's normal thickness. A roof that would rise more than 1 m past the measured ridge is cut flat at the ridge. By hand, a mansard is `"profile": [[2500, 6900]], "pitch_deg": 20`.
  - **Roof coverage:** around six Copenhagen sites, the skeleton roofs 492 of 494 GeoDanmark outlines. The two it declined have 113 and 185 corners.
    - **A storey in the roof:** when the eave stands under 2.4 m per BBR storey, BBR is taken to count a storey in the roof (a 1½-storey house, a mansard's top floor). The storeys below share the height up to the roof's underside at the eave, and the roof encloses the top storey: only its gable and party walls stand, capped by the roof.
    - **Buildings that step down (`tetragon.building_parts`):** one outline often holds a lower rear wing, an annex or a lower corner section. Where the DHM roof steps by 2 m or more between two regions of at least 25 m², the outline is cut along the step: lowest part first, along a line through the step that is simplified, squared to the outline and run out to it. Each part is measured on its own (its edges against taller parts are its party walls) and gets as many storeys as stand 1.2 m under its eave. Each storey's slab and walls follow the parts that reach it. A part's walls on its top storey are capped by its own roof, and a lower roof is trimmed by the taller parts' walls and slabs it runs into. A part the rest surrounds (a covered courtyard) stays with the part around it. Parts are also tried where the fitted profile starts nearly level and its eave can't hold BBR's storeys (a lower part read as the eave), and they replace one roof over the outline only where they lie at least 5 cm closer to the scan. Where a lower part's wall runs under a taller part's floor, that floor's slab caps it too. The result's `roof` is then `{"roof_type": "parts", "parts": [{"storeys", "area_m2", "roof"}]}`, lowest part first.
    - **An approximate roof** where neither one roof form nor parts fit (mixed roofs, churches): of a flat roof, a hip run up to the measured ridge and cut flat there, and the hip whose pitch (10–70°) and flat top (at the ridge or the 60th–90th percentile of the scanned heights) lie closest to the scan, each at either eave (the scan's edge band, or the median of GeoDanmark's own roof-edge heights), the one that lies closest to the scanned surface stands in. It is marked `approximate` in the result and its evidence, with a warning: model the real roof from the profile and the photos.
    - **A low band round a taller core** (the eave fitted to the band, too low for BBR's storeys, and none of the stand-ins above holds them): a flat roof at the scan's upper level (its 60th to 90th percentile) stands in, marked approximate, BBR's storey count kept.
    - No roof, with a warning, only where even that would leave a top storey above the roof's underside at the eave.
    - On random addresses, see [docs/benchmark.md](docs/benchmark.md).
- **Skråfoto images:** Dataforsyningen's thumbnail service no longer responds (HTTP 404, 2026-11-18). Tetragon reads only the required JPEG tiles of the official cloud-optimised GeoTIFFs by HTTP range requests. Header, tile and byte limits apply. Previews (`import_skraafoto_preview`) use the same reader.
- **Pillow** is a runtime dependency for that decoding.
- **Request logging:** `httpx` request logging is kept at WARNING in every process that imports the providers, because Datafordeler keys travel in the query string.

Native dimension properties recompute the model; changing window width updates its wall cut. For validated project changes and exports, edit through MCP or project JSON and rebuild. Manual FreeCAD edits do **not** write back to `project.json`; the embedded project snapshot is not a live round-trip contract. Keep the addon installed for parametric restoration.

## Secure API keys

Use hidden terminal prompts:

```sh
uv run tetragon configure-key datafordeler
uv run tetragon configure-key dataforsyningen
```

They store owner-readable files (`0600`) under `~/.config/tetragon/`, outside the repository. Input is refused if a terminal cannot hide it. A trusted application's secure secret prompt can deliver a private file for `configure-key <provider> --from-file <private-file>`; delete that temporary file afterwards. Keys are never MCP arguments or command-line values. Do not paste them into chat, project JSON, URLs or client configurations.

**Both keys are already configured privately on this machine and were used successfully.** `doctor` checks presence and permissions only; “not yet tested” is not a live connectivity result. Datafordeler needs DAR/BBR access; Dataforsyningen needs the requested map and Skråfoto services.

For managed environments, inject `TETRAGON_DATAFORDELER_API_KEY` / `TETRAGON_DATAFORSYNINGEN_TOKEN` through a host secret store. These override key files. `TETRAGON_CREDENTIALS_DIR` changes the private directory. Keys are excluded from the FreeCAD worker environment. Local files are plaintext protected by filesystem permissions, not OS Keychain encryption.

Requests use fixed HTTPS endpoints, bounded responses and disabled redirects/proxy inheritance. Errors omit credential-bearing URLs; payloads redact secrets and token query parameters.

## Connect MCP

The ready-to-add local **`.tetragon/mcp.json`** contains absolute executable/workspace paths and the permitted source directories, with no keys. Add its `tetragon` entry to your MCP client and start/reload the client. Existing client settings have not been changed.

Generate another configuration:

```sh
uv run tetragon --workspace /absolute/workspace --source-root /absolute/plans mcp-config
```

Transport: stdio, using the project environment's Python and `tetragon.server`. [docs/agents.md](docs/agents.md) is the route from an address to a proposal package. Tools:

- **Projects:** `tetragon_status`, `list_projects`, `create_project`, `inspect_project`, `apply_building_changes`, `restore_revision`
- **From an address:** `search_addresses`, `bind_site_address`, `fetch_building_record`, `collect_site_context`, `site_overview`, `site_parcels`, `site_planning`, `building_heights`, `create_project_from_outline`
- **Photos and imagery:** `search_skraafoto`, `view_skraafoto`, `import_skraafoto_preview`, `view_street_view`, `geocode_address` (both Google, optional)
- **Sources:** `import_reference`, `inspect_source_evidence`, `calibrate_reference`, `measure_reference_distance`, `trace_plan_points`
- **Checks and schedules:** `check_building_layout`, `get_building_schedule`, `get_opening_schedule`, `set_opening_sill_heights`, `set_opening_head_heights`, `inspect_room_boundaries`, `audit_build_geometry`
- **Families:** `list_families`, `get_family`, `get_family_schema`, `instantiate_family`, `save_family`, `save_family_from_element`, `check_family_instance`, `family_history`, `restore_family_revision`, `place_family_instances`, `link_family_instances`, `update_family_instances`, `get_family_usage`, `find_repeated_elements`
- **Details:** `propose_closed_stair_flight`, `create_balcony_detail_sheets`, `create_roof_edge_details`, `fit_facade_band`, `connect_gutter_downpipes`, `list_profile_generators`, `generate_sweep_profile`, `add_facade_mouldings`, `add_window_hoods`, `add_entrance_portals`, `add_roof_furniture`
- **Output:** `build_project`, `create_view_sheets`, `apply_drawing_annotations`, `prepare_site_reference`, `render_project`, `import_render_assets`, `create_proposal_package`

Prompts: `massing_from_address(address)` (the fast route from open data) and `reconstruct_building(address)` (source-first, from original plans).

Read `tetragon://schema/project-v1` before editing. Existing project/family writes require the current `expected_revision`. Batches are atomic; removing a wall requires removing its hosted openings too. `instantiate_family` returns parameters; `apply_building_changes` validates and persists them.

## Family and drawing parameters

Use `list_families` / `instantiate_family`, then persist the returned parameters with `apply_building_changes`, or place and save in one step with `place_family_instances`. The masonry presets are monolithic: thickness does not imply an invented cavity/layer buildup.

### The saved family library

Custom families live in `<workspace>/_families/` and serve every project in the workspace. They are data, never code, and every revision is kept (`family_history`, `restore_family_revision`).

- **Type and instance.** A family holds type parameters; placement (host, offset, sill, origin, path, wall ends), joins (trims, caps, gutter outlets, railing openings) and identity stay with each instance. An instance of a custom family records the `family_revision` it follows. A value that differs from that revision is the instance's override.
- **Variants.** `extends` builds on a preset or another custom family of the same kind, so a variant stores only what it changes. Saving pins the parent's current revision. Saving a family re-pins the families built on it as new revisions of their own, so a revision always resolves to one set of parameters.
- **Reuse loop.** `find_repeated_elements` groups elements that share a type, in one project or across the workspace, and names the families each group already matches. `ignore_parameters` (such as `width_mm`) leaves sizes to the instances. Save a group once with `save_family_from_element` (or `save_family` with its `suggested_parameters`), then `link_family_instances`; geometry does not change, and differences are reported as overrides.
- **Placing.** `place_family_instances` places several instances in one revision-checked batch. An opening takes exactly one of `offset_mm`, `centre_mm` (its centre from the wall start) or `at` ([x, y] on the wall, projected onto the centre line).
- **Editing.** After saving a new revision, `update_family_instances` (try `dry_run` first) moves instances to it: a value still equal to the old revision follows the family, and an override stays. Presets change only with Tetragon and have no revisions. `get_family_usage` counts instances per project that are current, behind or unlinked.
- Records without these links serialise exactly as before: `family_revision`, `extends`, `extends_revision`, `description`, `tags` and `saved_at` are written only when set.

- Walls: `role: "exterior" | "interior"`, `grid_angle_deg` for each wing. Interior baselines must be parallel/perpendicular to that grid; builds reject walls intersecting another host’s opening.
- Roof-following walls: `cap_by: [roof IDs]` (roof, sweep or slab elements) removes everything above each listed roof's underside, so a loft partition or knee wall meets the slope with neither gap nor overlap. Give the wall a height that reaches the roof; the cap does the rest, and a cap that removes the whole wall is an error. The roofs' solids and their swept faces are cut one at a time; a wall left standing above its roofs (a fin where two facets' tools only touch, or a gap between facets) fails the build, naming the wall. Use it in place of roof-following partition sweeps, so the loft walls stay walls in plans, the room audit and IFC. Empty (the default) keeps the flat top.
- Windows: `columns`, `rows`, left-to-right `column_ratios`, bottom-to-top `row_ratios`, `sash_mm`, and `recess_mm` measured inward from the wall-local exterior face (−Y). Ratios divide clear frame bays after the main posts/transoms; absent or empty ratios retain equal divisions.
- Doors: `door_type: "glazed"`, `leaves: 1 | 2`, `hinge: "left" | "right"`, `swing: "out" | "in"`. **The three new balcony-door presets default outward**; the existing generic door keeps its original inward default. Both directions remain available. Drawings place the hinge at the modeled recess and show the swing; 3D leaves are modeled closed.
- Fag and glazing divisions are explicit: windows use `columns`, `rows`, `row_ratios`, `mullion_mm` and `sash_mm`. Glazed doors can add one fixed panel with `sidelight_width_mm` and `sidelight_side: "left" | "right"`; two opening leaves plus one fixed panel form a three-fag unit. Sidelight width includes its frame inside the outer door frame. It defaults to `0`, preserving existing geometry. Native `SidelightWidth` is editable; plan swings cover only opening leaves. A `transom_height_mm` can align the upper lights across the unit. Main posts/transoms remain distinct from optional applied `glazing_bars`; neither is a certified supplier profile.
- Balconies: `width_mm`, `projection_mm`, `railing_height_mm`, `railing_style`, `deck_material`, `board_mm`, `board_gap_mm` and `max_clear_gap_mm`. Styles are `frederiksberg`, `norrebro`, `vesterbro`, `osterbro`.
- Concrete balconies: `construction: "concrete"` (default `"steel"`) builds one solid slab `frame_height_mm` thick over the whole outline, splayed or square, its top the deck. `deck_material` names its concrete and `material` the railing, which stands on the slab; there is no frame, board or soffit, and a hardwood handrail or UPE frame is rejected. Renders and drawings colour the slab as concrete and the railing in the element's `display_color`; IFC associates a constituent set (slab, railing). The `danish-concrete-balcony-norrebro` preset is a 160 mm slab with the Nørrebro railing (30 × 6 balusters under one 60 × 15 flat, no posts) in black powder-coated steel, cantilevered; its `product.note` lists what is assumed.
- Balcony undersides: `soffit_mm` (default `0`, open underside) and `soffit_fall_percent` (default `0`) add a white panel inside the frame. Thickness is measured normal to the panel; its front lower face is flush with the frame bottom and its rear rises by the clear panel depth times the gradient. Invalid frame/deck clearances are rejected. These are editable native `SoffitThickness` and `SoffitFallPercent` properties. `continuous_railing: true` gives Nørrebro a continuous top rail with flat balusters and no square posts; the legacy railing remains the default.
- Handrail (håndliste): `handrail_width_mm` (default `0`, none) and `handrail_height_mm` (default `45`) put a hardwood handrail, e.g. cumaru 70 × 45, on top of the railing. It runs along each railing segment, mitred at the deck corners and square at railing openings. Its top is at `railing_height_mm`, and the steel rail, balusters and posts stop under it. It renders with the deck timber material. Widths under 30 mm are rejected.
- Splayed sides: `left_splay_mm` / `right_splay_mm` (default `0`) move a side out along the facade, and `left_splay_depth_mm` / `right_splay_depth_mm` set how far from the facade the splay runs (default `0` = the whole projection). From there the side runs straight to the front. A positive splay lets a balcony follow an angled wall, e.g. 965/965 beside a 45° stair-tower wall on a 1300 mm projection. A negative splay cuts it back towards the front along a straight line, e.g. a neighbouring wall's face extended; the front edge must stay at least 600 mm. `left_splay_start_mm` / `right_splay_start_mm` (default `0`) keep the side square up to that depth before the splay begins, so a cut can follow a line that crosses the side partway out. `left_railing` / `right_railing` (default `true`) can be set false where a wall closes that side: the side gets no railing and the front run ends free at the corner. On such a side, `left_railing_reach_mm` / `right_railing_reach_mm` (0–300) carry the front run on past the deck edge, so its end post and handrail meet a wall that stands further out than the deck. The frame becomes a channel ring mitred at every corner, deck boards and soffit are clipped to the opening, the railing follows the outline 20 mm inside it, and the plan width dimension measures the longer front edge. Railing openings on a splayed side are rejected. Without splays a balcony is built exactly as before.
- Frederiksberg detail: `baluster_profile: "square"` (16 mm bars instead of 12 mm round), `post_mm` (default `40`) and `handrail_gap_mm` (default `0`). With a gap, the steel top rail and balusters stop that far below the handrail and only the posts reach up to carry it, as on a client's Frederiksberg courtyard railing.
- Balcony product detail (all opt-in; the defaults build exactly as before):
  - `frame_profile: "upe160"` builds the frame as a true UPE 160 (160 × 70, web 5.5, parallel flanges 9.5, root radius 12), mitred at every corner, splayed outlines included. The deck stays recessed inside it, flush with its top. The rear member is cut down by the deck's thickness, so the innermost board, fitted to the masonry, runs over it to the facade with no steel edge along the wall. Only a 160 × 70 frame can be a UPE 160. With it, the steel flats are mitred where railing runs meet, and on an oblique run they start past the square post's corner.
  - `bottom_rail_mm` (default `80`) sets the lower flat's underside above the deck (Frederiksberg and Vesterbro), or the baluster foot on other styles with posts. `handrail_radius_mm` (default `0`) rounds the håndliste's top edges (`profiles.handrail`). `continuous_railing` now also allows Østerbro: balusters on the frame, tied by a 40 × 10 flat under the håndliste.
  - `mounting`: `"none"` (default, no fixings modelled), `"long_tension_rod"`, `"short_tension_rod"`, `"cantilever"` or `"bracket"`. A tension rod (trækstang) is a Ø20 bar 40 mm outside each end of the frame. It runs from a lug at the frame's front corner to a 60 × 200 × 15 mm wall plate whose pin is 2400 mm above the deck (long) or railing height − 150 (short); `tension_rod_rise_mm` overrides that. `"cantilever"` (indspænding i murværk) is concealed in the masonry and adds no geometry. `"bracket"` (hyldeknægt) puts a wall plate, leg and 40 mm strut under each end; an "omvendt hyldeknægt indmuret" is built into the wall, so model it as `"cantilever"`. A splayed or walled end gets no rod or bracket, and a splayed one is reported.
  - The build's warnings (`Project.quality_notes`, via `balcony_documentation.fixing_conflicts`) report a rod or bracket wall plate that lands within 100 mm of a window, door or head arch, on any storey, or that no wall face backs completely.
  - Privacy screen (indbliksværn): `screen_side` (`"none"`, `"left"`, `"right"`, `"both"`), `screen_height_mm` (default `1800`, the top above the deck) and `screen_material` (frosted laminated glass by default; it renders and draws with the `frosted` role). Each side gets a 10 mm panel 10 mm clear of everything on that side (frame, flats, posts, håndliste, rod), from 10 mm off the facade to the front edge, and from the frame's underside to the screen height, with two clamps to the frame's end and two to the facade. A screen needs a railed, square side, and a rod's wall plate on the same side must clear its top by 10 mm (so short rods and screens do not mix). This replaces case screens modelled as separate sweeps.
  - Render roles: steel fixings and clamps are `metal`, the fitted board `deck`, the screens `frosted` (`glass` if the material is not frosted). They are the last solids before the soffit.
  - Balcony detail sheets list the railing members, the fixing and the screen. The soffit section uses 1:20 when rods, brackets or a screen make the balcony taller than about 1.7 m, and the side sheet looks at the end without a screen.
- Stair access: optional `railing_openings` entries have `edge: "left" | "front" | "right"`, `offset_mm` and `width_mm`. Offsets follow the railing perimeter from its first post centre: left rear-to-front, front left-to-right, right front-to-rear. The post centres are 20 mm inward from deck corners. An opening of 940 mm between 40 mm post centres leaves 900 mm clear. Overlapping/out-of-range openings and retained segments shorter than 80 mm are rejected. The default remains a closed railing.
- Floors: `layers` are ordered bottom to top and must sum to slab thickness. Storeys distinguish `elevation_mm`, `finished_floor_offset_mm` and `clear_height_mm`; `parameter_evidence` records the source of each critical value. `get_building_schedule` reports absolute and relative opening/floor levels and unresolved values.
- Roofs: `roof_type: "gable" | "hip" | "mono" | "flat"` on a rotated rectangular footprint. Hip roofs have four slopes, plumb eave edges and constant thickness measured normal to each slope; they require a positive pitch. Automatic eaves details remain limited to gable roofs. Roof dimensions and bearing levels need source evidence.
- External sills: optional `external_sill` defines projection, thickness, slope, side overhang and bearing depth; the host receives a matching pocket. Existing simple sill defaults are preserved. A brick-on-edge sill (rulleskifte) is an `external_sill` with a brick `material`, e.g. `{"projection_mm": 50, "thickness_mm": 108, "slope_deg": 15, "side_overhang_mm": 0, "material": "Brick on edge sill (rulleskifte)", "display_color": "#8f3f2a"}`: it takes the brick role in renders and brick courses in elevations, in its own `display_color` or else the facade's brick. Without a material the sill stays stone grey.
- Brick heads (stik): optional `head_arch` on windows and doors, default none (geometry unchanged). `rise_mm` is the intrados rise at mid-span (0 is a flat arch, cut square); `height_mm` the band depth (228 is one brick on end); `extension_mm` how far it runs past each jamb, where a segmental arch is cut radially; `proud_mm` its projection from the exterior face (0 is flush); `depth_mm` (default 108) how far it is set into the wall, which gives up a matching pocket; `material` and `display_color`. Elevations draw it in its own colour (or the facade's brick), and renders give it the brick role and colour; plans omit it, as it sits above the cut. Its bricks stand on end, so its joints are radial, not courses: an odd number of equal bricks about 66 mm apart at mid-radius (54 mm brick, 12 mm joint), with a key brick at the crown, on its front face only (`opening_layout.head_arch_bricks`). A flat arch is a soldier course (standerskifte) with upright joints at the same pitch and a brick on the centre line. Renders map the arch's own UVs (u along the arch, v across it) onto the brick texture turned on end; a scanned brick pack keeps its horizontal courses on the arch. A rendered stik has no joints. It must stay within its wall and clear other openings (checked on load). It may run past its wall's end only where another wall joins that end at its height. At a corner, where the band runs into a wall joined at its host's end, the build trims it to that wall, as a stik dies into the corner; the opening's arch and the host's pocket are trimmed alike. The build refuses a corner that would cut the arch over the opening, between its jambs, and an arch left standing past the corner. It also refuses any clash with a balcony, band, pipe or a wall not joined at that end. Each refusal names both elements. FCStd files saved before corner trimming have no `HostNeighbours` and keep their whole arches. `get_building_schedule` and `get_opening_schedule` list an opening's stik as `head_arch`, with `head_arch_note` such as "Stik: segmental, rise 120 mm; sill: Brick on edge sill (rulleskifte)"; rows of openings without one are unchanged. The `dk-two-fag-stik` family is a Copenhagen two-fag window with top lights, a segmental stik and a rulleskifte sill.
- Plinth cornice (sokkelgesims): a straight `cornice` band with the plinth profile, fitted to the wall's exterior face with `fit_band` (MCP `fit_facade_band`), with a brick `material` and a `display_color`. A brick cornice takes the brick role in renders. End it short of doors: a band is not trimmed around openings.
- Stairs: `kind: "stair"`, straight closed timber runs joined by landings, as Revit's Stair is drawn run by run. `runs` (each `origin`, the left corner of its first riser, `rotation_deg`, `risers` 2–30 and `base_mm`), `landings` (one between each two runs: `outline`, `top_mm` at the top of its run), `width_mm` 600–1800, `going_mm` 220–360, `riser_mm` 100–220 and `landing_thickness_mm`. It builds as one IfcStair whose treads, risers, side stringers and landings are its solids (`tetragon.stair_details.stair_parts`, the same flights as MCP's `propose_closed_stair_flight`); architectural plans draw it as Revit does (treads below the cut, one break line where the cut crosses it, dashes above, the walk line with its arrow and UP), and so do the plans of the level it climbs to (its part above the lower cut, seen from above, the break and the walk line down with DN; `stair_arrival`, `stairs_arriving`), in the build's drawings and the workbench's live views alike; sections cut it, renders give it timber. Design geometry, not a structural or regulatory stair design; the opening in the floor above is modelled separately.
- Sheets of several views: `sheets` (left out of a project when empty, so other projects' files are unchanged), each with `number` (unique among sheets and the views' own `sheet_number`s), `name`, `paper` and `views` (`drawing`, and `x_mm`/`y_mm`, where the view's centre stands on the paper from its top left). A build writes each as `sheet-<id>.svg` and `.pdf` (`tetragon.sheet_composition`): every view is its own sheet's content, without that sheet's border and title block, cropped to the area it inks and moved into place, its styles scoped to it, with Revit's view title (number, name, scale) under it and the sheet's own title block. The views' own sheets and `drawing-set.pdf` are byte for byte as before. `tetragon apply` takes `sheets` and `remove_sheets`.
- Grid lines (Revit's Grid): `grids` (left out of a project when empty), each with `id`, `name` (unique, up to 10 characters), `start` and `end` (plan points at least 100 mm apart). Architectural plans (not site plans) draw every grid from start to end, dash-dotted, with its bubble and name beyond the end; sections and elevations draw the grids within 15° of square to them where they cross them, from a metre below the model to a metre above it; presentation and axonometric drawings draw none (`tetragon.grids`). Their ends widen a drawing's extents. `tetragon apply` takes `grids` and `remove_grids`.
- Room separation lines (Revit's Room Separator): `room_separators` (left out of a project when empty), each with `id`, `storey` and `start` and `end` (plan points at least 10 mm apart). They build nothing. The room audit (`tetragon.room_audit`) cuts each from its level's plan as a 0.2 mm strip, 0.2 mm past each end so a line drawn to a wall's face still closes, and puts the regions' corners back onto its line, so the rooms either side meet there; a strip standing free inside a region leaves no hole, one ending free leaves no slot. Architectural plans of their level draw them as thin solid lines, styled on the line so sheets without them are unchanged; presentation plans, site and roof plans draw none. `tetragon apply` takes `room_separators` and `remove_room_separators`.
- Rooms: name/storey/outline polygons, optional `label_position` and opt-in `stair_well` in `rooms`. Sheets: `detail: "architectural"`, `paper: "A4" | "A3" | "A2" | "A1"`, `scale`, and optional `element_ids` for a detail selection.

Every branded preset carries `product` metadata separating published dimensions from assumptions. IdealCombi Futura+ uses the published 53 mm sightline/38 mm fixed frame; UnikFunkis TAP48 uses a published 128 mm depth. Vrögum’s source was inaccessible and its families are explicitly concepts. The four Danish steel balcony presets (`danish-steel-balcony-frederiksberg`, `-norrebro`, `-vesterbro` and `-osterbro`) build a Danish steel balcony maker's published construction: a UPE 160 frame with the deck recessed in it and the innermost board fitted to the masonry; Frederiksberg's Ø12 balusters between two 50 × 10 flats; Nørrebro's 30 × 6 balusters under one 60 × 15 flat; Vesterbro's 30 × 6 balusters between two 50 × 10 flats; Østerbro's 30 × 6 balusters; a cumaru håndliste; and a 3 mm iBOND underside. No fixing is modelled by default: `mounting` adds tension rods, a concealed cantilever or brackets, and `screen_side` a frosted screen. Each preset's `product.note` lists what is assumed: 25 mm posts, the lower flat 25 mm above the deck and an 80 mm gap under the håndliste (Frederiksberg and Vesterbro, from the maker's renders and photos), Østerbro's 40 × 10 tie flat, a 89 mm maximum gap, the håndliste's 70 × 45 section and 8 mm radius, and every rod, lug, plate and clamp size. Anchorage, rod sizes, loads and fabrication connections are not designed. These are not certified supplier models. Balconies export as an IFC building-element proxy assembly, not separately scheduled railing/deck members. The preset ids these replace remain as deprecated aliases (`tetragon.families.DEPRECATED_ALIASES`): they warn, are not listed, and build exactly the element they built before, product record included, so existing projects and scripts are unchanged.

The maker publishes a 3 mm light-coloured iBOND underside falling toward the front, without a gradient. The inspired presets use white and a **provisional 1:100 fall**, not a manufacturer-specified gradient. Over a nominal 1300 mm projection this is 13 mm; a panel between 70 mm frame flanges spans 1160 mm and therefore rises 11.6 mm. Enabling the panel adds a separate 1:10 section to generated balcony detail sheets (1:20 when rods, brackets or a screen make the balcony too tall for A3 at 1:10). No fire classification or fixing design is inferred from the product page.

Sources: [IdealCombi Futura+](https://idealcombi.dk/vinduer-erhverv/produkter/futura-plus/), [Frame IC](https://idealcombi.dk/vinduer-erhverv/produkter/frame-ic/), [UnikFunkis TAP48](https://unikfunkis.dk/materialer-til-vinduer/tap-48-model/), [Vrögum](https://www.vrogum.dk/). The steel balcony presets name no maker and carry no product links.

## Native sheets, PDFs and annotation rules

`create_view_sheets` creates a site view, one plan per storey, four local-axis facades and two sections. `apply_building_changes` edits those definitions; `apply_drawing_annotations` upserts/removes individual annotations with revision checks. `build_project` accepts `pdf`, or use:

```sh
uv run tetragon --workspace .tetragon build drawing-study --formats fcstd step svg pdf ifc
```

**Opening chains** on technical plans sit 10 mm outside each wall's own face and what stands against it within its length: its openings, any balcony or stair part starting within 1 m of the face, and the stair parts and screens hanging off those, up to 6 m out. Collinear segments of one facade share the furthest reach, so their chains stay aligned. Measured to the plan's far edge, as before, an inner court wall's or an oblique wall's extension lines crossed the court or the sheet. The overall dimensions keep their own outer chain.

**Plan wall cuts** follow the convention of a client's reference plans. Exterior walls (and walls with an unspecified role) form one hatched cut, as before. Interior walls form a second, solid grey cut without hatch, fused so partitions meet each other without seams, and cut back by the envelope so they butt against its inner face, as the model's junction ownership does. The sales views' `--light-plans` style turns the envelope white with its hatch and keeps partitions light grey. **Room names** keep their centre and 3 mm size where they fit. In a narrow room they move to the nearest row where they fit whole, or shrink (to 1.6 mm at least), so their white backing stays off the walls; an explicit `label_position` is kept.

**Presentation plans** draw a window as a light symbol, as V1 does: a 0.13 mm frame and a 0.09 mm glass line in the reveal, with the sill and window-board lines across it (`class="cut"` with `data-role="window-frame"`/`"window-glass"`, and `window-sill`). `--light-plans` keeps those weights; technical plans keep the plain window cut. **Stair wells** are opt-in, never guessed from a room's name: set `"stair_well": true` on the room. Where no stair flight (a sweep on that storey) lies inside it, the plan fills it with a light dotted hatch (`class="stair-hatch"`); modelled flights are drawn instead.

**Material façades and roof plans.** Each storey and wall segment is its own solid, so faces of one fill meet in one plane all over a facade. An edge, or the part of one, shared with a coplanar face of the same fill is not stroked (`seam_free_edges`); silhouettes, creases, colour and material changes (a plinth) and opening reveals keep their line. Such a face draws its fill with a same-coloured stroke and its remaining edges as a `surface-edge` path. Gutters and downpipes default to light galvanised zinc (#a8aeb1, as does any zinc material) with a thin, lighter outline; an explicit `display_color` still wins. A roof plan (`plan_mode: "roof"`) shades each facet by its normal against a fixed light from the south-west, so slopes read apart; flat roofs, decks and balconies keep their colour, and ridges, hips and valleys are 0.18 mm lines, lighter than a dark fill. Faces are painted in depth order (`depth_order`): each face is rasterised at 4 px per paper mm with its depth along the view, and a face hidden somewhere by another paints before it; the nearest-point key only orders faces that never hide each other, so a slope's proud eave can no longer paint it over a gable in front of the rest of the slope. Two planar faces that cross, each hiding at least 1 mm² of paper of the other (a gable through a slope, a dormer roof through the main roof), are cut along the line where their planes meet, and the pieces are ordered on their own. The cut is not stroked, and brick and tile courses run on across it. Curved faces, glass, head-arch (stik) faces and faces large enough to have their courses coarsened are never cut. Smaller overlaps, pairs where neither face may be cut, and longer cycles keep the larger visible overlap. Two plane depths count as equal within 1.5 mm (above the millimetre trims models carry, below 2 mm relief), tessellated ones within 2 mm. A face thinner than a pixel (a 2 mm rustication joint at 1:150) is sampled along its outline at its own depth. It paints after each face it stands in front of at more of its samples than it lies behind it, counting behind only well inside that face; one that is mostly behind a face sorts just under it instead. It is never made a face's predecessor, so no other face waits on it.

**Reissuing technical sheets without a rebuild.** A build's sheets are drawn when it is built, so a later drawing fix (or a new issue) used to need a full rebuild. `scripts/export_technical_sheets.py BUILD_REPORT OUTPUT [--revision-label P06] [--issue-date 2026-11-18]`, run with FreeCAD's Python, checks the build's persisted shapes and project snapshot against its report and draws every sheet again outside the build, exactly as the worker draws it: one SVG and PDF per sheet plus `drawing-set.pdf`. The two options change only the title-block issue; the printed model revision stays the build's. `manifest.json` records the build ID, the project and FCStd hashes, a hash of the drawing code, and per sheet the new SVG hash beside the build's own (equal when the code and issue are unchanged). Sheets with a registered source overlay are refused, because their source plan is staged from the workspace only at build time.

The FCStd contains real `TechDraw::DrawPage` objects and linked `DrawViewSymbolPython` views. Editing source dimensions regenerates the view geometry; `ViewScale` and `CutPosition` are editable native properties. The template is embedded as FreeCAD's `PageResult`, so the model is portable even though its informational `Template` field retains the original build path. The addon must remain available for Python view recomputation. Plan/façade/section PDFs are vector output, including hatches and text outlines, with one file per sheet plus `drawing-set.pdf`; outlined text is not searchable text. Axonometric sheets embed a model rendering; their frames/text remain vector.

Pass `presentation: {}` to `create_view_sheets` for a separate set of presentation IDs plus an axonometric model view. Existing technical sheets are retained. Custom options are `wall_color`, `roof_color`, `joinery_color`, `glass_color`, `accent_color` (six-digit hex colours), `surface_patterns`, `show_dimensions`, `show_opening_tags` and `show_levels`. On individual drawing definitions, `presentation: null` preserves the existing technical style. Presentation defaults omit automatic dimension chains/tags/levels; explicit annotations remain available. Axonometric drawings require `kind: "axonometric"`, `axis: "z"`, architectural detail and a presentation style. Their image is a model view, not a measured drawing scale.

Material façades clip vector surface patterns around real model openings. Axonometric views tessellate native solids and use a depth buffer so internal walls cannot paint over a roof; this uses NumPy already bundled with the verified FreeCAD runtime. These are illustrated CAD views. Cycles rendering and registered original-plan underlays are described below. Multi-view sheet composition and automatic furniture/sanitary symbols are not implemented.

Annotation points use local model millimetres or paper millimetres as specified by `space`. `offset_mm` is always paper-space label/dimension spacing. Paper annotations cannot be passed off as measured model distances. Sheet metadata includes `sheet_number`, `revision_label`, `issue_date`, `drawn_by` and `status`.

- `boundary_type: "parcel"` is accepted only on `kind: "site"` drawings. Cadastral geometry is never automatically copied onto floor-level views.
- `boundary_type: "party_wall"` requires `host_wall_id` pointing to a wall explicitly marked `party_wall: true`; its points must lie on that wall. This denotes a dwelling separation, the interior enclosure between a stairwell and dwellings, or a gable adjoining another property/brandmur. Ordinary internal room partitions are not marked. `adjacent_property` can identify the adjoining property. A marker is not a fire-resistance certification.
- Both boundary types use pale-red dash-dot hairlines (0.13 mm), separate labels and independent evidence. In an elevation a party line stops at the viewer-facing windows and doors of its facade and of anything standing in front of it, such as a stair tower; openings in a facade further back do not break it. Undocumented positions are marked provisional.
- `show_sill_heights` adds BK values above finished floor; an asterisk means the sill parameter lacks documented/measured evidence. Street/address text on the historical sheets identifies the project, not an inferred entrance position.

Unequal fag widths, independent sprosser patterns, double panel doors and the read-only opening schedule are documented in [Danish joinery layouts](docs/danish-joinery.md), with seven generic presets and a reproducible native/PDF showcase.

## From address to building

1. Search the **case-sensitive prefix** and select an exact DAR entrance ID. Binding records the entrance point, BBR and parcel IDs. The entrance is not a surveyed building corner.
2. Collect registry, map and Skråfoto catalogue snapshots. Registry area definitions remain separate facts, not inferred wall lengths.
3. Import original plans and current images. Files are copied and hashed; originals remain untouched.
4. Calibrate a specific plan page using two points and a known distance. Specify pixels or PDF points. Tracing flips page-down Y to model-up Y. Perspective photographs require rectification before a single scale is meaningful.
5. Establish local axes, orientation, levels, wall centre lines/layers and openings. Retain `documented`, `measured`, `estimated` or `design` evidence and uncertainty. Documented/measured geometry requires references.
6. Build and inspect bounds, quantities and discrepancies before issuing drawings. Establish the vertical datum and orientation before treating map conversion as surveyed.

How far `outline-project --heights` gets on its own is measured on random addresses in [docs/benchmark.md](docs/benchmark.md). On 2026-12-06, all 60 addresses became projects, and all 60 built in FreeCAD with IFC and no clashes. Their top surface lies a median 0.44 m from the laser scan, with 68% of it within 1 m. All 60 have a roof, 24 of them approximate stand-ins.

## Modeling contract and limits

`schema_version: 1`, `units: "mm"`, right-handed local coordinates, Z up. Wall baselines are centre lines. Opening offset runs from host start; sill is relative to wall base. Element elevations are storey-relative; drawing planes are absolute local millimetres. GIS origin remains metres. `north_angle_deg` is clockwise from local +Y to grid north; local +X maps to `(cos(angle), sin(angle))` in easting/northing.

Unknown fields, nonfinite project values, invalid polygons/hosts, overlapping openings and inconsistent layers are rejected. OCC checks each element for valid positive-volume solids. Wall-join audits reject material overlap above 1 mm³ and disconnected nominally supported ends above 0.00001 mm; these are numerical geometry tolerances, not survey accuracy. Free partition ends produce layout warnings. General clashes, structural design and regulatory compliance are not checked.

- No automatic photogrammetry, OCR-to-BIM or full-resolution Skråfoto download. Catalogue asset links are returned; local images can be imported.
- Roofs use rectangular footprints. Families are parameter templates, not RFA files or manufacturer-certified assemblies. Hardware, operable sash mechanics, curved walls, roof junctions, stairs and MEP are not dedicated generators.
- Architectural annotation is opt-in (`detail: "architectural"`); the existing outline sheets retain their defaults. Room areas come from supplied polygons, not automated room detection. Stairs, reinforcement, assemblies/connection details and complete construction schedules are not generated. SVG/PDF exports and native TechDraw pages use the same view renderer. The native page contains a model-linked custom SVG view, not individual draggable TechDraw dimension objects. Rebuild external exports after changing the native model. DXF export is not implemented.
- Wall joins use centre-line endpoints and geometric intersection, not proximity snapping. Exterior walls take priority at T/crossings; equal roles use baseline length then ID. Extremely acute/short miters are rejected for explicit detailing. Multiway junctions use deterministic butt ownership. Layer thickness edits require a consistent project definition. The build's join audit runs exact distance queries only for walls whose bounding boxes lie within 1 mm of each other; results are unchanged.
- IFC uses faceted BREP because the bundled advanced BREP serializer crashes on a minimal box. Layered material sets and receiving-application round trips are not certified. STEP carries geometry, not complete BIM metadata.
- Build timeout: 300 seconds by default; set `TETRAGON_BUILD_TIMEOUT_S` (or `Settings.build_timeout_s`) to 60–3600 for a larger building. Large-building performance has not been benchmarked. FreeCAD exposes more capabilities than this first interface.

## Development

How to contribute is in [CONTRIBUTING.md](CONTRIBUTING.md), what changed in [CHANGELOG.md](CHANGELOG.md), and how to report a vulnerability in [SECURITY.md](SECURITY.md).

```sh
uv run ruff check src tests scripts freecad scripts/freecad-macos scripts/verify_gui.FCMacro
uv run ruff format --check src tests scripts freecad scripts/freecad-macos scripts/verify_gui.FCMacro
TETRAGON_FREECAD_PYTHON="$PWD/scripts/freecad-macos" uv run pytest -q
uv build
uv run pip-audit
git diff --check
```

Without `TETRAGON_FREECAD_PYTHON`, native tests are **skipped**, not verified. Tests include a real MCP stdio client, FreeCAD solids, placement/volume regressions, FCStd reopening/parameter changes, and independent IFC parsing/schema/mesh checks.

GUI QA: set `TETRAGON_QA_BUILD_REPORT` to saved build-output JSON and `TETRAGON_QA_OUTPUT` to an output directory, then run `scripts/freecad-macos --launch scripts/verify_gui.FCMacro` in a separate process. It writes `result.json` and `model.png` and closes its process.

See [verification evidence](docs/verification.md). Rollback: remove only the installed Tetragon workbench symlink and MCP entry; restore project revisions through `restore_revision`. Sources/exports remain in the workspace. Plane tracking was explicitly deferred. The absent engineering kit was not installed or represented as a passing gate.

References: [FreeCAD BIM](https://wiki.freecad.org/BIM_Workbench), [Datafordeler](https://datafordeler.dk/), [Dataforsyningen](https://dataforsyningen.dk/).

### More documentation

- [Agents](docs/agents.md): from a Danish address to a proposal package, and the rules that keep it honest.
- [Address benchmark](docs/benchmark.md): how often an address becomes a sound model, and how close it comes to the laser scan.
- [Modelling details](docs/modelling.md): opening heads, stairs, roof edges, gutters and downpipes, explicit junctions, and source review.
- [Rendering](docs/rendering.md): Cycles renders, registered original plans, HDRI lighting and scanned materials.
- [A4 sales presentations](docs/presentations.md) and [client profiles](docs/client-profiles.md).
- [Danish joinery](docs/danish-joinery.md) and [verification evidence](docs/verification.md).
