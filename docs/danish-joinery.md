# Danish joinery layouts

Tetragon supports unequal window fag widths, independent applied sprosser,
unequal operating door leaves, fixed sidelights, rectangular overlights and
single/double panel doors. These options extend project schema v1. Omitting
them preserves the existing preset geometry and inward default on a raw Door;
the balcony-door presets and new generic door presets open outward.

## Match the reference before selecting a family

1. Establish the host facade direction, opening envelope, sill and head levels.
2. Count the main fag and horizontal sash rows. A thin applied sprosse is not
   another main post or transom: it must not increase `columns` or `rows`.
3. Set `column_ratios` left-to-right and `row_ratios` bottom-to-top. Weights
   divide the clear bays after deducting the outer frame and main divisions.
   They are not proportions of the overall outside dimensions. Missing/empty
   ratios mean equal divisions. Every nonempty list needs one weight per division.
4. Record sash width and applied bar patterns separately. Verify whether the
   source actually shows applied bars, true divided lights or another system.
5. Distinguish fixed sidelights from moving door leaves; verify swing direction.
   Use `leaf_ratios` for unequal moving leaves, not for sidelights.
6. Read `get_opening_schedule(project_id)`, build, then inspect facades, plan
   swings and native solids. Preserve source IDs, uncertainty and evidence status
   for dimensions and layout choices. A preset is not evidence of an existing
   building or supplier specification.

## Applied sprosser

`glazing_bars` accepts `vertical` and `horizontal` lists, `width_mm` (default 24)
and `depth_mm` (default 8). Positions are fractions strictly between 0 and 1
within each **clear glazing area**, ordered left-to-right or bottom-to-top.
For example, `{"vertical": [0.5], "horizontal": [0.333333, 0.666667]}` creates
six visible lights per pane. The glass remains a single sheet behind the bars.

Windows can override individual panes with `pane_overrides`, for example:

```json
{
  "columns": 2,
  "rows": 2,
  "row_ratios": [2, 1],
  "sash_mm": 25,
  "pane_overrides": [
    {"column": 0, "row": 0, "glazing_bars": {"horizontal": [0.5]}},
    {"column": 1, "row": 0, "glazing_bars": {"horizontal": [0.5]}}
  ]
}
```

Indices start at zero; rows start at the bottom. This puts a horizontal sprosse
in each lower Dannebrog pane. An override with null or empty `glazing_bars`
clears the global pattern for that pane. Duplicate or out-of-range overrides fail.

Door `glazing_bars` applies to the lower glass in every moving leaf and fixed
sidelight. `transom_glazing_bars` independently controls the rectangular upper
lights. Leaf bars remain supported under an arched head, but bars in curved
transom glass are explicitly rejected until curved clipping is implemented.

Bars sit on both faces of the glass, fused into their associated sash/leaf
frame (or main window frame without a sash). Glass and timber therefore keep
separate solids and rendering materials. Positions must leave at least 1 mm
between adjacent bars and from the clear glass edges. Glass plus both bar depths
must fit the supporting frame depth. Patterns accept up to 16 positions per
axis, with a total limit of 128 bar lines / 256 face bars per opening.

## Doors and overlights

`leaf_ratios: [2, 1]` creates a left leaf twice as wide as the right. `leaves: 2`
works for both `door_type: "glazed"` and `"panel"`. Panel recesses and rails fit
each individual leaf. Two leaves hinge at opposite outer edges; `hinge` selects
the hinge only on a single-leaf door.

`meeting_gap_mm` defaults to zero for compatibility. The generic double-door
presets use a provisional 3 mm gap, deducted before dividing moving leaf widths.
Fixed transom frames meet above that gap. The same layout drives CAD, plan swing
radii/hinges and schedules, including rotated hosts and fixed sidelights.
These modeled leaf widths are not certified clear passage widths.

## Generic presets and reproducible showcase

- `dk-one-fag-small-pane`, `dk-two-fag-small-pane`
- `dk-three-fag-asymmetric`
- `dk-dannebrog-lower-sprosser`
- `dk-unequal-glazed-door`
- `dk-double-panel-door`, `dk-unequal-panel-door`

These are editable concepts with design evidence and no claimed manufacturer.
Existing IdealCombi, UnikFunkis and Vrögum reference presets keep their defaults.

```sh
uv run python scripts/make_joinery_showcase.py
uv run tetragon --workspace .tetragon load examples/danish-joinery-showcase.json
TETRAGON_FREECAD_PYTHON="$PWD/scripts/freecad-macos" \
  uv run tetragon --workspace .tetragon build danish-joinery-showcase \
  --formats fcstd svg pdf mesh ifc
```

Use `load --revision <current>` if updating an existing showcase project.
The synthetic fixture creates two display walls and seven opening families,
with two facade sheets and an outward-door plan. It is not a real building.

`get_opening_schedule` is read-only. It returns modeled envelope and clear-bay
sizes, per-pane bar patterns, door leaf/sidelight arrangements, sill/head levels,
source evidence and separate product metadata. Unverified parameter names remain
explicit. The existing `get_building_schedule` result is unchanged.

Ratios and bar patterns are edited through project JSON/MCP. Native Width/Height
edits recompute those proportions and linked sheets; native edits do not write
back to project JSON. Rebuild exports after changing project parameters.

## Limits

This does not establish support for every Danish building or joinery type.
Window operation hardware, sliding/folding doors, arbitrary arched windows,
curved-glass sprosser, true divided lights, per-leaf door bar overrides, exact
supplier sections, thermal/fire ratings and fabrication/installation details
remain outside this implementation. Trace unusual geometry only when supported
by adequate reference data; do not substitute a generic family silently.
