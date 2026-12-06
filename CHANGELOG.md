# Changelog

Notable changes, newest first. Tetragon follows semantic versioning while it is below 1.0:
a minor version may change behaviour, and the project file format stays readable by later
versions.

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
