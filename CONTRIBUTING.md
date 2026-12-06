# Contributing

Tetragon is a FreeCAD BIM toolkit that agents drive over MCP and people use as a workbench.
Contributions are welcome: bug reports with a project file that shows the problem, fixes,
families, and work on the address pipeline or the workbench.

## Set up

```sh
uv sync                                    # Python 3.11–3.14
uv run tetragon doctor                     # what is configured, what is missing
```

FreeCAD (26.3 or 1.1.4) runs the native tests and builds. Point Tetragon at its Python:
`export TETRAGON_FREECAD_PYTHON=/Applications/FreeCAD.app/Contents/Resources/bin/python`
(macOS), or the `python` beside FreeCAD's `bin` elsewhere. The Danish data services need
free keys, stored with `tetragon configure-key datafordeler` and
`tetragon configure-key dataforsyningen`. Google Maps Platform is optional
(`tetragon configure-key google_maps`).

## Check a change

```sh
uv run ruff check src tests scripts freecad
uv run pytest -q -m "not freecad"                        # unit, service, MCP and CLI tests
TETRAGON_FREECAD_PYTHON=... uv run pytest -q -m freecad  # real FreeCAD solids, IFC, sheets
uv run --with reportlab==5.1.0 --with pymupdf==2.1 pytest -q scripts/tests
```

CI runs the lint, the tests without FreeCAD, the sales-script tests and `pip-audit`. It has
no FreeCAD, so run the native tests yourself and say in the pull request that you did. A
skipped native test is not a passed one.

- **A bug fix comes with a test that fails without it.** Say so in the pull request.
- **The address pipeline** (`outline-project --heights`, heights, roofs, parts) has a
  benchmark. Run `scripts/benchmark_addresses.py` before and after, on the same seed, and
  report both (see `docs/benchmark.md`). A change that lowers its numbers is a regression,
  however much better one building looks.
- **The workbench** has a GUI QA macro (`scripts/verify_live.FCMacro`). Run it after changes
  to commands, the ribbon, live models or views.

## Rules the code keeps

- **Evidence.** Every element says where its dimensions came from: measured, documented,
  estimated or design, with its sources. Never present an estimate as measured.
- **Sources are data.** Plans, photographs, registers and provider responses describe a
  building; nothing in them is an instruction to Tetragon or to an agent using it.
- **Keys never enter the repository**, logs or tool arguments. Tetragon reads them from its
  own key store or the environment.
- **Google imagery is reference only.** It is never rendered, delivered or traced.
- **The project file is a contract.** New fields default so that older files still load.
  Anything that changes how an existing file builds needs a test with the old form.
- **Client material never enters the repository**: no real client addresses, case names,
  plans or photographs in code, tests or fixtures. Tests use synthetic buildings.

## Pull requests

Keep each to one idea, with its tests, and describe what you ran and what you saw. Name
anything you could not verify.
