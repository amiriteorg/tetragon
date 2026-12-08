"""The website's showcase block (scripts/showcase.py): a valid project whose flats' front doors
open off the stair's floor landing at the north end of the well, not beside a flight."""

import importlib.util
import sys
from pathlib import Path

from tetragon.models import Project

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def showcase():
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location("showcase", SCRIPTS / "showcase.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(SCRIPTS))


def test_the_flat_doors_open_off_the_stair_landing():
    module = showcase()
    data = module.project()
    Project.model_validate(data)
    walls = {e["id"]: e for e in data["elements"] if e["kind"] == "wall"}
    well = module.qa_block.WELL
    well_y = (min(y for _, y in well), max(y for _, y in well))
    doors = [
        e
        for e in data["elements"]
        if e["kind"] == "door" and (e["id"] in ("dl", "dr") or e["id"].endswith(("_dl", "_dr")))
    ]
    assert len(doors) == 10  # two a floor, ground to roof storey
    for door in doors:
        host = walls[door["host"]]
        (_, y0), (_, y1) = host["start"], host["end"]
        step = 1 if y1 > y0 else -1
        ys = sorted(
            (y0 + step * door["offset_mm"], y0 + step * (door["offset_mm"] + door["width_mm"]))
        )
        # North of the well (the landing), clear of the flights.
        assert ys[0] >= well_y[1], (door["id"], ys, well_y)
    stairs = [e for e in data["elements"] if e["kind"] == "stair"]
    assert {s["storey"] for s in stairs} == {"ground", "first", "second", "third"}
    for stair in stairs:
        # Each storey's stair leaves from that landing: its first run starts at the north end
        # of the well and climbs south.
        first = stair["runs"][0]
        assert first["origin"][1] > (well_y[0] + well_y[1]) / 2, (stair["id"], first)
        assert first["rotation_deg"] % 360 == 180, (stair["id"], first)
    # Its walls are named, so its schedules' Host column reads as a project's would.
    names = {e["id"]: e.get("name") for e in data["elements"] if e["kind"] == "wall"}
    assert names["s"] == names["first_s"] == "Street facade"
    assert names["second_n"] == "Courtyard facade"
    # Section A-A looks toward the return flight, so it is drawn beyond the cut.
    section = next(d for d in data["drawings"] if d["id"] == "aa")
    assert section["direction"] == -1
