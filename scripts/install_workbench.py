"""Install only the Tetragon add-on via a reversible symlink; never replace an existing add-on."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--mod-dir", type=Path)
p.add_argument("--freecad-python", type=Path)
args = p.parse_args()
runtime = args.freecad_python or os.environ.get("TETRAGON_FREECAD_PYTHON")
if args.mod_dir:
    mod = args.mod_dir.expanduser()
elif runtime:
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    result = subprocess.run(
        [
            str(runtime),
            "-c",
            "from tetragon.freecad_native import bootstrap; print(bootstrap().getUserAppDataDir())",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    mod = Path(result.stdout.strip().splitlines()[-1]) / "Mod"
elif sys.platform == "darwin":
    raise SystemExit(
        "FreeCAD uses versioned data folders. Supply --freecad-python or --mod-dir (App.getUserAppDataDir() + 'Mod' in FreeCAD)."
    )
else:
    mod = Path.home() / ".local/share/FreeCAD/Mod"
mod.mkdir(parents=True, exist_ok=True)
target = mod / "Tetragon"
source = Path(__file__).resolve().parents[1] / "freecad/Tetragon"
if target.is_symlink() and target.resolve() == source:
    print("Tetragon workbench already installed:", target)
elif target.exists() or target.is_symlink():
    raise SystemExit("Refusing to replace an existing Tetragon add-on: " + str(target))
else:
    target.symlink_to(source, target_is_directory=True)
    print("Installed Tetragon workbench:", target)
print("Restart FreeCAD. To undo, remove only this Tetragon symlink.")
