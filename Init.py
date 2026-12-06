"""FreeCAD runs an add-on's top-level Init.py at start-up, with or without the GUI.

The workbench lives in freecad/Tetragon (package.xml). FreeCAD runs that folder's InitGui.py
itself but not its Init.py, and puts the folder on sys.path only after this file has run, so
find it from the add-on's own sys.path entry. Its bootstrap puts this add-on's src on sys.path
and loads the geometry proxies. Top-level statements only: FreeCAD execs this file inside a
method, where a function defined here could not see the imports above it.
"""

import sys
from pathlib import Path

for _entry in list(sys.path):
    _folder = Path(_entry) / "freecad" / "Tetragon"
    if (_folder / "tetragon_bootstrap.py").is_file():
        if str(_folder) not in sys.path:
            sys.path.insert(0, str(_folder))
        break

import tetragon_bootstrap  # noqa: E402

tetragon_bootstrap.activate()
