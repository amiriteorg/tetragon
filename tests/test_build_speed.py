"""The build does each piece of work once, and its shortcuts give the answers of the long way."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from tetragon.models import Project

pytestmark = pytest.mark.freecad
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def freecad(tmp_path):
    executable = os.environ.get("TETRAGON_FREECAD_PYTHON")
    if not executable:
        pytest.skip("Real FreeCAD runtime not configured")
    return Path(executable)


def run(freecad, code, *args, timeout=300):
    env = {
        key: value for key, value in os.environ.items() if key in {"HOME", "PATH", "TMPDIR", "LANG"}
    }
    env.update(PYTHONPATH=str(ROOT / "src"), QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [str(freecad), "-c", code, *map(str, args)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def request(tmp_path, name, formats):
    """A worker request for the drawing study, as engine.build writes it."""
    project = Project.model_validate_json((ROOT / "examples/drawing-study.json").read_text())
    payload = project.model_dump(mode="json")
    payload["_source_images"] = {}
    folder = tmp_path / name
    folder.mkdir()
    (folder / "request.json").write_text(json.dumps({"project": payload, "formats": formats}))
    return folder


WORKER = """
import json, sys
from pathlib import Path
from tetragon.freecad_native import bootstrap
bootstrap()
import tetragon.drawings as drawings
import tetragon.freecad_native as native
calls = {"execute": 0, "drawn here": 0}
execute, drawing_svg = native.ElementProxy.execute, drawings.drawing_svg

def counted_execute(self, obj):
    calls["execute"] += 1
    return execute(self, obj)

def counted_drawing(*args, **kwargs):
    calls["drawn here"] += 1
    return drawing_svg(*args, **kwargs)

native.ElementProxy.execute, drawings.drawing_svg = counted_execute, counted_drawing
if sys.argv[2] == "no-parts":
    import tetragon.subtasks as subtasks
    subtasks.Parts.run = lambda self, part, job, result: None  # every part fails to start
folder = Path(sys.argv[1])
sys.argv = ["worker", str(folder / "request.json"), str(folder / "result.json")]
from tetragon import worker
code = worker.main()
print(json.dumps(dict(calls, code=code)))
"""


def worker(freecad, folder, mode="parts"):
    return json.loads(run(freecad, WORKER, folder, mode).strip().splitlines()[-1])


def test_a_build_executes_each_element_once_and_draws_its_sheets_elsewhere(freecad, tmp_path):
    """Writing the IFC identities used to touch every element, so the sheets' recompute built
    the whole model a second time before drawing; the sheets are now drawn in parts."""
    folder = request(tmp_path, "build", ["fcstd", "ifc", "svg"])
    calls = worker(freecad, folder)
    project = json.loads((folder / "request.json").read_text())["project"]
    assert calls["code"] == 0, (folder / "result.json").read_text()
    assert calls["execute"] == len(project["elements"]), calls
    assert calls["drawn here"] == 0, calls
    report = json.loads((folder / "result.json").read_text())["report"]
    assert [s["drawing_id"] for s in report["sheets"]] == [d["id"] for d in project["drawings"]]
    assert not [p.name for p in folder.iterdir() if p.name.startswith(".parts-")]


def test_failed_parts_are_done_again_by_the_worker_with_the_same_outputs(freecad, tmp_path):
    formats = ["fcstd", "ifc", "svg", "pdf"]
    with_parts, without = request(tmp_path, "parts", formats), request(tmp_path, "alone", formats)
    assert worker(freecad, with_parts)["code"] == 0
    calls = worker(freecad, without, "no-parts")
    assert calls["code"] == 0 and calls["drawn here"] > 0, calls
    a, b = (json.loads((f / "result.json").read_text())["report"] for f in (with_parts, without))
    # Each report says where its build's time went: measurements, not outputs, so they differ.
    assert a.pop("timings_s")["total"] > 0 and b.pop("timings_s")["total"] > 0
    assert a == b
    project = json.loads((with_parts / "request.json").read_text())["project"]
    for drawing in project["drawings"]:
        name = drawing["id"]
        assert (with_parts / f"{name}.svg").read_text() == (without / f"{name}.svg").read_text()
        assert (with_parts / f"{name}.pdf").read_bytes().startswith(b"%PDF")
    assert (with_parts / "drawing-set.pdf").read_bytes().startswith(b"%PDF")
    assert not [p.name for p in with_parts.iterdir() if p.name.startswith(".parts-")]


def test_wall_grids_find_exactly_the_walls_the_pairwise_tests_find(freecad):
    run(
        freecad,
        """
import math, random
import tetragon.freecad_native as native
native.bootstrap()
random.seed(5739)
walls = []

def wall(start, end, thickness=300, base=0, height=3000, role="exterior"):
    walls.append((dict(id=f"w{len(walls)}", kind="wall", start=start, end=end, base_mm=base,
                       height_mm=height, thickness_mm=thickness, role=role, layers=[]), 0.0))

# Corners, T-junctions and crossings on the grid's cell lines (every 2000 mm), ends a hair
# from a wall, oblique and long walls, and random ones.
for x in range(0, 12001, 2000):
    wall([x, 0], [x, 8000])
    wall([x, 4000], [x + 1000, 4000], 120, role="interior")
for y in range(0, 8001, 4000):
    wall([0, y], [12000, y], 480)
wall([1999.9999995, 100], [1999.9999995, 900])
wall([2000.000002, 1000], [2500, 1500])
wall([4000, 8000], [9000, 13000], 360)
wall([9000, 13000], [9000, 13000.5], 200)
wall([-50000, 3000], [50000, 3000], 500)
for _ in range(300):
    x, y = random.uniform(-3000, 15000), random.uniform(-3000, 11000)
    a, n = random.uniform(0, 2 * math.pi), random.uniform(100, 9000)
    wall([x, y], [x + n * math.cos(a), y + n * math.sin(a)], random.choice([120, 300, 480]),
         random.choice([0, 1500]), random.choice([1500, 3000]),
         random.choice(["exterior", "interior"]))
# Ends exactly on other walls' centre lines.
for i in range(0, 300, 7):
    o, _ = walls[i]
    t = random.random()
    p = [o["start"][k] + t * (o["end"][k] - o["start"][k]) for k in range(2)]
    wall(p, [p[0] + 700, p[1] - 300])
fixed = native.FixedParameters("grid", walls)
pad = 2.5 * max(o["thickness_mm"] for o, _ in walls)
touch_pairs = 0
for spec, z in walls:
    brute = [(o, oz) for o, oz in walls if o["id"] != spec["id"] and native.touches(spec, o)]
    assert fixed.touching(spec) == brute, spec["id"]
    touch_pairs += len(brute)
    own = native.envelope_reach(spec, z, pad)
    def meets(other, oz):
        reach = native.envelope_reach(other, oz, pad)
        return not any(reach[i] > own[i + 3] or own[i] > reach[i + 3] for i in range(3))
    expected = [o["id"] for o, oz in walls if meets(o, oz)]
    assert [o["id"] for o, oz in fixed.reaching(own) if meets(o, oz)] == expected, spec["id"]
assert touch_pairs > 50, touch_pairs
grid = native.BoxGrid([(0, 0, 1e9, 1), (5, 5, 6, 6), (1999, 0, 2000, 1)])
assert grid.near((2000, 0, 2000, 0)) == [0, 2] and grid.near((-1e9, -1e9, 1e9, 1e9)) == [0, 1, 2]
""",
    )


def test_wall_join_audit_reports_what_the_pairwise_audit_reports(freecad):
    run(
        freecad,
        """
import json, math
from tetragon.freecad_native import bootstrap
App = bootstrap()
import tetragon.freecad_native as native

def wall(id, start, end, thickness=300, storey="g", role="exterior", height=3000):
    return dict(id=id, kind="wall", storey=storey, start=start, end=end, height_mm=height,
                thickness_mm=thickness, role=role, name="", material="Brick", base_mm=0,
                layers=[], evidence=dict(status="assumed", source_ids=[], note=""))

c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
elements = [
    wall("south", [0, 0], [6000, 0], 480), wall("east", [6000, 0], [6000, 4000], 360),
    wall("north", [6000, 4000], [0, 4000], 480), wall("west", [0, 4000], [0, 0], 360),
    wall("part", [2000, 0], [2000, 4000], 120, role="interior"),
    wall("stub", [4000, 4000], [4000, 2500], 120, role="interior"),
    wall("gap", [3000, 1000], [3000, 2200], 120, role="interior"),
    wall("oblique", [6000, 4000], [6000 + 3000 * c, 4000 + 3000 * s], 300),
    wall("upper", [0, 0], [6000, 0], 480, storey="u"), wall("far", [40000, 0], [44000, 0]),
]
project = dict(id="joins", name="Joins", storeys=[
    dict(id="g", name="G", elevation_mm=0, height_mm=3000),
    dict(id="u", name="U", elevation_mm=3000, height_mm=3000)], elements=elements)
# Built by hand: build_document would refuse the free-standing partition's open ends.
doc = App.newDocument("joins")
objects = {}
levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
for spec in elements:
    obj = doc.addObject("PartDesign::FeaturePython", "Tg_" + spec["id"])
    native.ElementProxy(obj, spec, levels[spec["storey"]])
    objects[spec["id"]] = obj
doc.recompute()
new = native.inspect_wall_joins(objects)

def pairwise(objects):  # the audit as it was: every pair, every end against every wall
    walls = [(id, o, o.Proxy.current_spec(o)) for id, o in objects.items()]
    issues, contacts, distances, overlap, ends = [], [], {}, 0.0, 0
    def separated(a, b, pad=1.0):
        a, b = a.BoundBox, b.BoundBox
        return (a.XMin - pad > b.XMax or b.XMin - pad > a.XMax or a.YMin - pad > b.YMax
                or b.YMin - pad > a.YMax or a.ZMin - pad > b.ZMax or b.ZMin - pad > a.ZMax)
    def distance(a, b):
        key = frozenset((a, b))
        if key not in distances:
            distances[key] = objects[a].Shape.distToShape(objects[b].Shape)[0]
        return distances[key]
    for i, (id, obj, _) in enumerate(walls):
        for other_id, other, _ in walls[i + 1:]:
            if separated(obj.Shape, other.Shape):
                continue
            if distance(id, other_id) <= 1e-5:
                contacts.append([id, other_id])
            if obj.Shape.BoundBox.intersect(other.Shape.BoundBox):
                volume = max(0.0, obj.Shape.common(other.Shape).Volume)
                overlap = max(overlap, volume)
                if volume > 1.0:
                    issues.append({"code": "wall_overlap", "elements": [id, other_id], "volume_mm3": volume})
    for id, obj, spec in walls:
        bottom = obj.StoreyElevation.Value + spec["base_mm"]
        for endpoint in ("start", "end"):
            p, candidates = spec[endpoint], []
            for other_id, other, o in walls:
                lo = other.StoreyElevation.Value + o["base_mm"]
                if id == other_id or min(bottom + spec["height_mm"], lo + o["height_mm"]) - max(bottom, lo) <= 1e-6:
                    continue
                dx, dy = (o["end"][k] - o["start"][k] for k in range(2))
                ox, oy = o["start"]
                length = math.hypot(dx, dy)
                along = ((p[0] - ox) * dx + (p[1] - oy) * dy) / length
                normal = abs((p[0] - ox) * dy - (p[1] - oy) * dx) / length
                if -1e-6 <= along <= length + 1e-6 and normal <= o["thickness_mm"] / 2 + 1e-6:
                    candidates.append(other_id)
            if candidates:
                ends += 1
                gap = min(distance(id, other) for other in candidates)
                if gap > 1e-5:
                    issues.append({"code": "join_gap", "element": id, "endpoint": endpoint, "gap_mm": gap})
    return {"valid": not issues, "walls": len(walls), "contacts": contacts,
            "supported_endpoints": ends, "max_overlap_mm3": overlap, "issues": issues}

old = pairwise(objects)
assert new == old, (new, old)
assert len(old["contacts"]) > 8 and old["supported_endpoints"] > 8, old
""",
    )


def test_ifc_drops_freecads_faceted_bodies_exactly_as_one_by_one(freecad, tmp_path):
    """The faceted bodies of re-tessellated rainwater are now deleted before the properties are
    added, not one by one among them: the same entities go, and every other keeps its number."""
    run(
        freecad,
        """
import json, shutil, sys, uuid
from pathlib import Path
from tetragon.freecad_native import bootstrap, build_document
bootstrap()
import ifcopenshell
from ifcopenshell import guid
from ifcopenshell.util.element import remove_deep2
from tetragon.ifc_export import export_ifc
p = json.loads(Path(sys.argv[1]).read_text())
retessellated = [e["id"] for e in p["elements"] if e.get("profile_voids") or e.get("gutter_outlets")]
p["elements"] = [e for e in p["elements"] if e["id"] in retessellated[:4]]
p["drawings"], p["rooms"] = [], []
out = Path(sys.argv[2])
raw, opened = out / "raw.ifc", ifcopenshell.open
def keep_raw(path):
    if Path(path) == out / "building.ifc" and not raw.exists():
        shutil.copy(path, raw)
    return opened(path)
ifcopenshell.open = keep_raw
doc, objects, report = build_document(p)
export_ifc(doc, objects, p, out / "building.ifc")
before, reference = opened(str(raw)), opened(str(raw))
context = next(c for c in reference.by_type("IfcGeometricRepresentationContext")
               if c.ContextType == "Model" and not c.is_a("IfcGeometricRepresentationSubContext"))
def identity(name):
    return guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, f"tetragon:{p['id']}:{name}").hex)
for e in p["elements"]:  # as before: each new body first, then the old one deleted
    product = reference.by_guid(identity(e["id"]))
    old = product.Representation
    body = reference.createIfcShapeRepresentation(context, "Body", "Tessellation", [])
    product.Representation = reference.createIfcProductDefinitionShape(None, None, [body])
    remove_deep2(reference, old)
top = max(e.id() for e in before)
kept = {e.id() for e in reference if e.id() <= top}
after = {e.id() for e in opened(str(out / "building.ifc"))}
assert len(p["elements"]) == 4 and len(kept) < len(list(before))
assert {i for i in after if i <= top} == kept
""",
        ROOT / "examples/presentation-study.json",
        tmp_path,
    )
