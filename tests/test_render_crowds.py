"""Passers-by (RenderOptions.crowds): the option's limits, and in Blender, figures in
proportion on open, level ground only, apart from each other, the same for the same seed."""

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.rendering import Crowd, RenderOptions, find_blender

SQUARE = [(0, 0), (20, 0), (20, 20), (0, 20)]


def test_a_crowd_needs_a_polygon_and_a_sane_density():
    crowd = Crowd(points_m=SQUARE)
    assert crowd.per_100_m2 == 1.0 and crowd.standing_share == 0.25 and crowd.heading_deg is None
    options = RenderOptions(crowds=[crowd])
    assert options.model_dump(mode="json")["crowds"][0]["points_m"] == [list(p) for p in SQUARE]
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE[:2])
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE, per_100_m2=0)
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE, per_100_m2=20)
    with pytest.raises(ValidationError):
        Crowd(points_m=SQUARE, standing_share=1.5)


def test_passers_by_stand_on_open_level_ground_in_blender(tmp_path):
    """A 20 x 20 m square at street level holds a 10 x 10 m building, 3 m tall, and a bench,
    a 3 x 0.5 m slab 0.45 m high. A crowd over the whole square at 5 per 100 m2: each figure
    stands on the street (z 0), none on the building or the bench, none within 0.55 m of
    another (companions walk 0.68 m apart), each adult 1.5 to 2 m tall and each child beside
    one. Smoothed by a Subdivision Surface (one level in the viewport, two at render), the
    soles still meet the street. The same seed places the same figures, and none stands
    within 20 m of the camera."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
import numpy as np
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

def box(name, x0, y0, z0, x1, y1, z1, collection):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    f = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(v, [], f)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj

out = []
for run, camera in ((0, None), (1, None), (2, (2.0, 18.0, 1.6)), (3, (2.0, 18.0, 1.6))):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    scene = bpy.context.scene
    cad = bpy.data.collections.new("cad")
    context = bpy.data.collections.new("context")
    scene.collection.children.link(cad)
    scene.collection.children.link(context)
    box("street", -5, -5, -0.2, 25, 25, 0, context)
    building = box("building", 5, 5, 0, 15, 15, 3, cad)
    box("bench", 16, 2, 0, 19, 2.5, 0.45, context)
    layout = [dict(points_m=[[0, 0], [20, 0], [20, 20], [0, 20]], per_100_m2=5.0, seed=3)]
    if run == 3:
        layout[0]["clear_of_camera_m"] = 9.0
    placed = w.build_crowds(layout, 0.0, context, 7, {{building.name}}, camera=camera)
    crowd = next(o for o in context.objects if o.name.startswith("Illustrative passers-by"))
    mesh = crowd.data
    figures = list(crowd["TetragonFigures"])
    smooth = [(m.type, m.levels, m.render_levels) for m in crowd.modifiers]
    # The mesh as it renders: subdivided to the render level.
    for m in crowd.modifiers:
        m.levels = m.render_levels
    smoothed = crowd.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    co = np.empty(len(smoothed.vertices) * 3)
    smoothed.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    soles = [float(co[(co[:, 0] - x) ** 2 + (co[:, 1] - y) ** 2 < 0.45**2, 2].min()) - z
             for x, y, z, _ in (figures[i : i + 4] for i in range(0, len(figures), 4))]
    out.append(dict(placed=placed, people=crowd["TetragonPeople"], materials=len(mesh.materials),
                    figures=[figures[i : i + 4] for i in range(0, len(figures), 4)],
                    verts=[tuple(v.co) for v in mesh.vertices], lowest=min(v.co.z for v in mesh.vertices),
                    smooth=smooth, smoothed_lowest=float(co[:, 2].min()), soles=soles,
                    smoothed_faces=len(smoothed.polygons), faces=len(mesh.polygons)))
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    first, second, framed, near = json.loads(line[6:])
    # 5 per 100 m2 over 400 m2: 20, all of them placed on the open three quarters.
    assert first["placed"] == first["people"] == 20, first["placed"]
    # The riders' 24 materials, then the figures' own eight: skin, hair, cloth, denim, shell,
    # leather, rubber and gloss.
    assert first["materials"] == 32
    # The same seed, the same figures.
    assert first["verts"] == second["verts"]
    figures = first["figures"]
    assert len(figures) == first["placed"] and abs(first["lowest"]) < 0.002
    # One Subdivision Surface: one level in the viewport, two at render, where each face
    # becomes 16; smoothed, every figure still stands on the street and none sinks into it.
    assert first["smooth"] == [["SUBSURF", 1, 2]]
    assert first["smoothed_faces"] > 10 * first["faces"]
    assert abs(first["smoothed_lowest"]) < 0.002
    assert all(abs(sole) < 0.002 for sole in first["soles"]), first["soles"]
    for x, y, z, height in figures:
        # On the street, in proportion; not on the building (5..15) nor on the bench (16..19,
        # 2..2.5), with the 0.45 m round the feet that must be level too. A child (under
        # 1.5 m) walks or stands beside an adult.
        assert abs(z) < 0.002 and 1.0 <= height <= 2.0, (x, y, z, height)
        if height < 1.5:
            assert any(
                h >= 1.5 and (x - ox) ** 2 + (y - oy) ** 2 < 1.5**2 for ox, oy, _, h in figures
            ), (x, y, height)
        assert not (4.55 < x < 15.45 and 4.55 < y < 15.45), (x, y)
        assert not (15.55 < x < 19.45 and 1.55 < y < 2.95), (x, y)
    assert sum(h >= 1.5 for *_, h in figures) >= 0.75 * len(figures)
    assert all(
        (ax - bx) ** 2 + (ay - by) ** 2 >= 0.55**2
        for i, (ax, ay, _, _) in enumerate(figures)
        for bx, by, _, _ in figures[i + 1 :]
    )
    # Nobody within 20 m of a camera standing at (2, 18).
    assert framed["figures"] and all(
        (x - 2) ** 2 + (y - 18) ** 2 >= 20**2 for x, y, _, _ in framed["figures"]
    )

    # A crowd can ask for less room: 9 m. Nobody stands nearer, but some stand between 9 and
    # 20 m, where the default leaves none.
    gaps = [((x - 2) ** 2 + (y - 18) ** 2) ** 0.5 for x, y, _, _ in near["figures"]]
    assert min(gaps) >= 9 and any(g < 20 for g in gaps), sorted(gaps)[:5]


def test_passers_by_differ_in_body_dress_and_pose_in_blender(tmp_path):
    """Eighty figures from one seed (one in eight a child), each built by human_figure: men
    and women, older people and children; adults 1.5 to 2 m tall and children 1 to 1.5 m;
    coats, jackets and neither; T-shirts, knitwear and shirts; trousers and skirts; several
    hair styles and bags. Walkers stride at different phases of the step, so their feet
    spread from together to a long step, wider than those standing. Every figure's soles
    meet the ground, and each is a cage of under 3000 vertices, smoothed at render. Seated,
    the thighs reach forward and the pelvis keeps its height. The same seed builds the same
    figures."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, random
import numpy as np
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

def build(seed):
    rng = random.Random(seed)
    out = []
    for i in range(80):
        child, walking = i % 8 == 7, i % 4 != 3
        look = w.figure_look(rng, child)
        verts, cage = w.human_figure(rng, walking, child, look=look)
        soles = np.concatenate([verts[loop] for loop in cage.soles])
        out.append(dict(
            fem=look["fem"], age=look["age"], style=look["style"], walking=walking,
            outer=(look.get("outer") or {{}}).get("kind", "none"), top=look["top"]["kind"],
            legs="trousers" if "trousers" in look else "skirt", bag=look["bag"] or "none",
            height=float(verts[:, 2].max()), lowest=float(verts[:, 2].min()), verts=len(verts),
            stride=float(np.ptp(soles[:, 1])), touch=float(soles[:, 2].min()),
            colours=len(np.unique(np.concatenate(cage.rgba).round(4), axis=0)),
        ))
    return out

first, again = build(11), build(11)
seated, _ = w.human_figure(random.Random(1), pose=w.seated_pose(), look=w.figure_look(random.Random(1)))
print("RESULT" + json.dumps(dict(
    first=first, same=first == again,
    seated=dict(reach=float(seated[:, 1].max()), lowest=float(seated[:, 2].min())),
)))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    out = json.loads(line[6:])
    figures = out["first"]
    assert out["same"]
    adults = [f for f in figures if f["age"] != "child"]
    children = [f for f in figures if f["age"] == "child"]
    # Men and women, older people and children, of different heights.
    assert 0.3 <= sum(f["fem"] for f in figures) / len(figures) <= 0.7
    assert any(f["age"] == "older" for f in figures) and len(children) == 10
    assert all(1.5 <= f["height"] <= 2.0 for f in adults)
    assert all(1.0 <= f["height"] < 1.5 for f in children)
    heights = [f["height"] for f in adults]
    assert max(heights) - min(heights) > 0.2
    # Dressed differently: outer layers, tops, trousers and skirts, hair and bags.
    assert {f["outer"] for f in figures} == {"none", "coat", "jacket"}
    assert {"tee", "knit", "shirt"} <= {f["top"] for f in figures}
    assert {f["legs"] for f in figures} == {"trousers", "skirt"}
    assert len({f["style"] for f in figures}) >= 5 and len({f["bag"] for f in figures}) >= 3
    assert len({f["verts"] for f in figures}) >= 20
    assert all(f["colours"] >= 4 for f in figures)
    # Walkers at different phases of the step, their feet from together to a long stride;
    # those standing keep theirs closer.
    strides = [f["stride"] for f in figures if f["walking"]]
    standing = [f["stride"] for f in figures if not f["walking"]]
    assert max(strides) - min(strides) > 0.2
    assert sum(standing) / len(standing) < sum(strides) / len(strides)
    # On the ground: the soles' creased outlines touch it, nothing goes below it.
    assert all(abs(f["touch"]) < 0.004 and f["lowest"] > -0.002 for f in figures)
    # A cage for subdivision at render, not a dense mesh.
    assert all(f["verts"] < 3000 for f in figures)
    # Seated: the knees well forward, the feet off the ground (the pelvis keeps its height
    # for a saddle or a bench).
    assert out["seated"]["reach"] > 0.35 and out["seated"]["lowest"] > 0.1


def test_legs_stay_inside_skirts_in_blender(tmp_path):
    """Sixty women in skirts or dresses, half walking and half standing with their weight on
    one leg: no leg comes through the skirt between its hem and the hips. At each height of
    a leg's vertex the skirt's section is found along its columns; the vertex may stand at
    most 5 mm beyond it (the cage, before smoothing)."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, random
import numpy as np
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
rng = random.Random(5)
pokes = []
while len(pokes) < 60:
    look = w.figure_look(rng)
    if "skirt" not in look:
        continue
    verts, cage = w.human_figure(rng, len(pokes) % 2 == 0, look=look)
    skirt = np.concatenate([verts[a:b] for a, b in cage.parts["skirt"]])
    legs = np.concatenate([verts[a:b] for a, b in cage.parts["legs"]])
    rings = skirt.reshape(-1, 16, 3)[1:-1]  # without the turned-in hems
    low, high = skirt[:, 2].min() + 0.03, skirt[:, 2].max() - 0.08
    worst = 0.0
    for p in legs[(legs[:, 2] > low) & (legs[:, 2] < high)]:
        section = np.array(
            [[np.interp(p[2], rings[:, j, 2], rings[:, j, k]) for k in (0, 1)] for j in range(16)]
        )
        centre = section.mean(0)
        d = p[:2] - centre
        if np.linalg.norm(d) > 1e-6:
            d = d / np.linalg.norm(d)
            worst = max(worst, float((p[:2] - centre) @ d - ((section - centre) @ d).max()))
    pokes.append(worst)
print("RESULT" + json.dumps(pokes))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    pokes = json.loads(line[6:])
    assert len(pokes) == 60 and max(pokes) < 0.005, sorted(pokes)[-5:]


def test_a_statue_is_a_cast_figure_on_its_base_in_blender(tmp_path):
    """A statue prop: a standing figure scaled to height_m, its feet on a base elevation_m over
    the ground at position_m, cast whole in one material of its finish (gilt is metallic and
    gold), one object. A statue needs position_m like other props; its finish is one of three."""
    from tetragon.rendering import CourtyardProp

    gilt = CourtyardProp(kind="statue", position_m=(3.0, 4.0), height_m=3.2, elevation_m=11.5,
                         rotation_deg=180, finish="gilt")  # fmt: skip
    assert (
        gilt.finish == "gilt" and CourtyardProp(kind="statue", position_m=(0, 0)).finish == "bronze"
    )
    with pytest.raises(ValidationError):
        CourtyardProp(kind="statue", position_m=(0, 0), finish="chrome")
    with pytest.raises(ValidationError):
        CourtyardProp(kind="statue")
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o)
context = bpy.data.collections.new("context")
bpy.context.scene.collection.children.link(context)
prop = {gilt.model_dump(mode="json")!r}
obj = w.statue_figure(prop, 0.0, context, 7)
zs = [v.co.z for v in obj.data.vertices]
xs = [v.co.x for v in obj.data.vertices]
ys = [v.co.y for v in obj.data.vertices]
mat = obj.data.materials
bsdf = mat[0].node_tree.nodes["Principled BSDF"]
print("RESULT" + json.dumps(dict(
    low=min(zs), high=max(zs), cx=(min(xs) + max(xs)) / 2, cy=(min(ys) + max(ys)) / 2,
    mats=len(mat), indices=sorted({{p.material_index for p in obj.data.polygons}}),
    metallic=bsdf.inputs["Metallic"].default_value, finish=obj["TetragonStatue"],
    objects=sum(1 for o in context.objects if o.name.startswith("Illustrative statue")))))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(
        next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:]
    )
    assert out["low"] == pytest.approx(11.5, abs=0.003)  # its feet on the base
    assert out["high"] == pytest.approx(11.5 + 3.2, abs=0.003)  # as tall as asked
    assert abs(out["cx"] - 3.0) < 0.8 and abs(out["cy"] - 4.0) < 0.8, out
    assert out["mats"] == 1 and out["indices"] == [0] and out["objects"] == 1
    assert out["metallic"] == 1.0 and out["finish"] == "gilt"
