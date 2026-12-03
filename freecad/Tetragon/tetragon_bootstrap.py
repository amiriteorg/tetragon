"""A real imported module has __file__; FreeCAD's exec'd Init.py does not."""

import sys
from pathlib import Path


def activate():
    source = Path(__file__).resolve().parents[2] / "src"
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
