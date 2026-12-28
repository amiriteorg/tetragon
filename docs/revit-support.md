# Revit files: what can be read, and how far to trust it

**Tetragon does not open Revit files yet.** This page records the first two steps towards it: what
was tested, on what, and what came out (28 December 2026). Nothing here ships. The aim is a
one-way, read-only import on macOS without Autodesk software: open a local `.rvt`, see what is in
it, and bring one storey into a Tetragon project as editable walls, windows, doors and slabs.

The question to answer first was whether a wall that Revit saved can be traced to its axis, width,
storey and openings by its identity alone, never by name or position. **On one public Revit 2024
model it can,** with two errors in the reader that an importer has to catch. One model is not
enough to turn anything on.

## What is on

A cell is turned on when two models from different authors, one of them awkward, pass every check
within 1 mm (volumes 0.5 %) with every omission accounted for, and the import is proved in FreeCAD.

| Release | Level | Straight wall | Door | Window | Flat floor | Everything else |
|---|---|---|---|---|---|---|
| **2024**, inspect | measured on 1 model | measured on 1 model | measured on 1 model | measured on 1 model | measured on 1 model | not tried |
| **2024**, import as editable | off | off | off | off | off | off |
| 2023, 2025, inspect and import | not tried, off | not tried, off | not tried, off | not tried, off | not tried, off | off |
| 2026, 2027, inspect and import | not tried, off | not tried, off | not tried, off | not tried, off | not tried, off | off |
| Earlier releases | off | off | off | off | off | off |

"Measured" means the comparison below was run. No release can be inspected from Tetragon itself.

## What was compared

| | |
|---|---|
| Reader | [rvt-rs](https://github.com/DrunkOnJava/rvt-rs) 0.31.0 at `f913c2e30f57a0272e9f9cf53b5e350f51f12d1a`, Apache-2.0 with a `NOTICE` file to pass on. Its main branch had moved to `23ff35e348728e96d39f19aa044a51f5fb6f4c8c` on the day; those commits weren't tested. |
| Second reader, for comparison only | [revit-dll](https://github.com/OpenAEC-Foundation/revit-dll) 0.1.0 at `d055526424d6c1d8fcff9c3a72613879eaa5df1f` (still its latest), LGPL-3.0-or-later. Never shipped or linked. Only its printed output is used, and no code moves between the two projects. |
| Truth | The IFC4 file Revit 2024 itself exported from the same save (exporter 24.0.20.20). |
| Model | `2024_Core_Interior.rvt` from [magnetar-io/revit-test-datasets](https://github.com/magnetar-io/revit-test-datasets) at `fd755e18cec40ed016d06b082f420d796571fef1`, MIT. 33,718,272 bytes, SHA-256 `c805df445d613b408e37337765572021265e3f5dfdc7d1fa53b22ba1600b8014`. |
| Revit's export of it | `2024_Core_Interior_slim.ifc`, SHA-256 `bfdf36ffb0bb768f3409d818403990e64d4c262c6780603be87f8077387ad86d`. Both files carry the same document GUID. |
| Machines | macOS on Apple silicon. An Intel build ran under Rosetta and printed the same bytes. Not run on an Intel Mac, Linux or Windows. |
| The probe's dependencies | 74 packages with itself, all under MIT, Apache-2.0, BSD, Zlib, Unlicense or Unicode terms. |

Neither file is in this repository, and no client's file has been opened. Both readers ran with the
network blocked. The probe took 2.5 s and 532 MB of memory at its peak.

To repeat it, with the two files downloaded and Rust installed (1.99.1 was used here):

```bash
cargo build --release --locked --manifest-path native/revit-probe/Cargo.toml
native/revit-probe/target/release/revit-probe 2024_Core_Interior.rvt > probe.json
uv run --with ifcopenshell==0.9.0.post1 python scripts/revit_compare.py \
    2024_Core_Interior_slim.ifc --probe probe.json
```

`--dll` adds revit-dll's `rvt walls`, `wall_types` and `levels` output. The harness's own tests
(`tests/test_revit_compare.py`) need neither Rust nor a Revit file.

## The result

Revit exported 360 walls, 132 doors, 6 windows and 80 slabs. The reader found all of them and no
others. Elements were paired by ElementId.

| Field | Unit | Walls | Doors | Windows | Slabs |
|---|---|---:|---:|---:|---:|
| GlobalId worked out from the saved UniqueId | | 360 of 360 | 132 of 132 | 6 of 6 | 80 of 80 |
| Storey, by its elevation | mm | 360 of 360 | 132 of 132 | 6 of 6 | 80 of 80 |
| Host wall | | | 132 of 132 | 6 of 6 | |
| Both ends or both jambs, along the wall | mm | 360 of 360 | 132 of 132 | 6 of 6 | |
| Position across the wall's line | mm | 360 of 360 | | | |
| Width (slabs: thickness) | mm | 360 of 360 | 132 of 132 | 6 of 6 | 80 of 80 |
| Layers add up to the width, within 0.01 mm | mm | 360 of 360 | | | |
| Bottom (doors and windows: of the opening) | mm | 360 of 360 | 132 of 132 | 6 of 6 | |
| **Top** (doors and windows: of the opening) | mm | 360 of 360 | 132 of 132 | **0 of 6** | 80 of 80 |
| Height | mm | | 132 of 132 | 6 of 6 | |
| Outline less its holes, within 0.1 % | m² | | | | 80 of 80 |
| Openings with nothing in them | | **0 of 1** | | | 42 of 42 |
| **Net volume,** within 0.5 % | m³ | **359 of 360** | | | |

Every length that matches does so within 0.001 mm.

### One wall, its window and a slab

| | Saved record | Typed fields | Export model | Revit |
|---|---|---|---|---|
| **Wall 59415** | `SWall`, UniqueId, level 20307 | base level, type. Base offset, top level, height and location line are empty. | 2590.8 long, 152.4 wide, from 27736.8 to 32105.6 mm | the same; net volume 1.108 m³ against the reader's 1.110 |
| **Window 59416** | `FamilyInstance`, UniqueId, level 20307 | host 59415, symbol, location. Sill height is empty. | 1500 × 2700, opening from 29188.5 to **31878.5** mm | opening from 29188.5 to **31888.5** mm |
| **Slab 20311** | `Floor`, UniqueId, level 20308 | level, type. Height offset is empty. | 50.8 thick, top at 23164.8 mm, 307.045 m², one hole | the same |

## What the reader gets wrong

1. **It loses an opening without saying so.** Wall 55840 has a hole drawn into its edited profile.
   The reader draws the wall whole, with 8.30 m³ against Revit's 4.02, and mentions it nowhere: not
   in its warnings, its list of left-out openings or its decision log. The saved records do give
   it away. A `VarSketch` belongs to the wall, and no other exported wall has one.
2. **Window openings end 10 mm too low,** all six of them. Bottom and height are right, so the
   bottom plus the window's height gives Revit's top. Doors don't have the error.

## What an importer has to do about it

- **Refuse a wall that owns a sketch, together with its doors and windows,** until its profile can
  be read. Also hold the volumes to Revit's in every new test model. That check is what caught this
  one; counts and dimensions all agreed.
- **Take an opening's top from its bottom and height,** and flag it when the reader's own top differs.
- **Never count saved records as building elements.** 1,209 walls are saved and 360 are in the
  building. The other 849 are inside group definitions (`ElementGroup`, `ElementGroupType`), as are
  59 of the 74 levels, 25 of the 124 floors and every one of the 704 curtain walls. Those are
  definitions, a bucket of their own.
- **Read a wall's direction from its layers' `exterior_normal`,** never from its longer side or from
  `width_feet`: a wall along Y has its thickness there. A wall without that normal has no known
  axis and goes to review.
- **Take a wall's ends from its outline where it has one.** The box's centre isn't always its middle.
- **Treat a height as a snapshot.** The typed fields don't say which level a wall reaches up to, or
  its offsets, so a wall can't follow a storey that is later changed. They hold no levels at all for
  this file; those come from the export model.
- **Strip the reader's error text.** It names the file by its full path.
- **Don't use revit-dll's wall ends as the wall's.** Its lines run to where a wall was drawn, not to
  where its joins trim it, up to 228.6 mm apart. Of the 180 walls it gives one answer for, widths
  all agree with Revit, bottoms for 179 and tops for 175.

## What this doesn't show

- **The reader was developed against this very model.** rvt-rs keeps a recorded check of it, against
  the same export. The match is real, but it says little about a file its authors have never seen.
- **The model is simple.** Every wall is straight and runs along X or Y. There is one phase, and no
  design option, linked model, placed curtain wall, curved or stacked wall, sloped floor or project
  rotation in what Revit exported.
- **Not checked at all:** door swings, window subdivisions, materials and their order through the
  wall, which side faces out, rooms (the reader finds 116, Revit's export has none), columns, and the
  2 `Topography` elements the reader says it can't read.
- The probe caps the file at 250 MB and each stream in it at 128 MiB, but not its time or memory. A
  missing file and one cut off after 200 kB were refused; no other damage was tried.

## Before anything is turned on

Two more models with a known truth, from different authors, that rvt-rs has not been tuned on. The
first should be a small house drawn for the purpose: two storeys, inner and outer walls, one wall
drawn in reverse and one at an angle, a raised window, a door, a layered floor with a shaft, and a wall
with an edited profile. Revit has to export or measure the truth itself, because a file made by the
same reader proves nothing. Client files stay outside git under opaque case names, and only those the
owner has approved are opened.
