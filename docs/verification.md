# Verification

How Tetragon is verified, and what a passing run does and does not establish. Records of
individual client cases (their builds, decks and QA) are kept with those cases, outside this
repository.

## Rules

- A check that was skipped, blocked or not run is **unverified**, never passed. Without
  `TETRAGON_FREECAD_PYTHON` the native tests skip; without ReportLab and PyMuPDF the sales-script
  checks do not run.
- A bug fix carries a test that failed before the fix and passes after it. Assertions are not
  loosened to make a change pass.
- Output that a change must not alter is compared with the output of the code before it, on the
  same inputs: byte for byte where the format is deterministic, otherwise with only the named
  volatile fields (time stamps, random document IDs and GUIDs) set aside.

## Checks

| Layer | Command | Covers |
|---|---|---|
| Unit and service | `uv run pytest -q` | Schema validation, families, client profiles, layout conflicts, calibration, revisions and rollback, path containment, provider error redaction, hidden key prompts, a real MCP stdio client. |
| Native CAD | `TETRAGON_FREECAD_PYTHON=/path/to/freecad/python uv run pytest -q` | Valid solids, hosted cuts, joins, quantities, IFC semantics, reopened FCStd files, parametric edits, drawings, renders (with `TETRAGON_BLENDER`). |
| Sales scripts | `uv run --with reportlab --with pymupdf pytest -q scripts/tests` | Sales view packs and booklets: provenance checks, physical scale, page composition, hero covers, client-profile resolution. |
| Lint | `uv run ruff check src tests scripts freecad` | Style and common defects. |
| Dependencies | `uv run pip-audit` | Known vulnerabilities in the audited dependencies; the local package itself is not on PyPI and is skipped. |
| GUI | `TETRAGON_QA_BUILD_REPORT=build.json TETRAGON_QA_OUTPUT=out scripts/freecad-macos --launch scripts/verify_gui.FCMacro` | Workbench commands, restored view providers, native sheets and a nonblank viewport; `result.json`, not the exit code, decides. |

Independent export checks parse IFC files with FreeCAD's IfcOpenShell, validate their schema and
compare every element's reconstructed bounds with the native geometry; PDFs are reopened with
PyMuPDF and checked for page size and vector content.

## Limitations

Tests and exports establish agreement between Tetragon's model, its native geometry and its
exports, not survey accuracy of a real building. Manufacturer certification, structural design,
anchorage, fire and accessibility compliance, round trips through other BIM applications, full
layer material semantics, large-building performance and operating systems other than macOS ARM64
remain unverified. Linux is supported by the process and file-lock code but untested; Windows is
not supported.

## Packaging and rollback

Local wheel and source builds are unsigned development artifacts; no release provenance or
reproducible-build claim is made. Project rollback uses `restore_revision`; immutable earlier
builds remain in the workspace. To undo an installation, remove the Tetragon workbench symlink and
the MCP client entry; key files and the FreeCAD runtime image live separately.
