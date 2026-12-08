"""Procedural vegetation in the Blender worker: trees grown by space colonisation with tapering,
branching skeletons; leaf silhouettes drawn in numpy and packed into the .blend; grass tufts
instanced over lawns, densest near the camera; hedges of leafy sprays and flower clusters. All
of it Tetragon's own code: no bought or downloaded models or textures. Every test runs probes
in a background Blender and is skipped without one."""

import json
import subprocess
from pathlib import Path

import pytest

from tetragon.rendering import find_blender, planting_layout

WORKER = str(Path("src/tetragon/blender_worker.py").resolve())
SPECIES = ("linden", "elm", "plane", "birch", "blossom")


def _probe(tmp_path, body, name="probe.py"):
    """Run `body` in a background Blender with the worker imported as `w`; it prints one
    RESULT{json} line, returned parsed."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / name
    probe.write_text(
        "import hashlib, importlib.util, json, math\n"
        "import bpy, numpy\n"
        f"spec = importlib.util.spec_from_file_location('w', {WORKER!r})\n"
        "w = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(w)\n" + body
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
    return json.loads(line[6:])


def test_trees_grow_branching_tapering_skeletons_in_blender(tmp_path):
    """Each species grows its own skeleton by space colonisation: hundreds of branches, the
    trunk at the habit's girth (flared at its foot), every branch no thicker than its parent
    (the pipe model) down to twigs of about a centimetre, as tall as asked and about as wide; a
    tree leans and spreads its own way, the same from the same seed in any process; only a
    birch weeps."""
    out = _probe(
        tmp_path,
        f"SPECIES = {SPECIES!r}\n"
        + """
out = {}
for species in SPECIES:
    habit = w.TREE_HABITS[species]
    tree = w.grow_tree(habit, 12.0, 4.5, 99)
    again = w.grow_tree(habit, 12.0, 4.5, 99)
    other = w.grow_tree(habit, 12.0, 4.5, 100)
    pos, parent, radius = tree["positions"], tree["parent"], tree["radius"]
    mesh = w.bark_mesh("probe " + species, tree, numpy.random.default_rng(1))
    children = parent[1:]
    crown = pos[pos[:, 2] > tree["z0"]]
    out[species] = dict(
        branches=mesh["TetragonBranches"],
        tips=int(len(pos) - len(set(children.tolist()))),
        taper=bool(numpy.all(radius[1:] <= radius[children] + 1e-9)),
        foot=float(radius[0]),
        twig=float(radius.min()),
        top=float(pos[:, 2].max()),
        width=float(numpy.ptp(crown[:, 0]) / 2),
        lean=[float(v) for v in crown[:, :2].mean(axis=0)],
        other_lean=[float(v) for v in other["positions"][other["positions"][:, 2] > other["z0"], :2].mean(axis=0)],
        same=bool(numpy.array_equal(pos, again["positions"])),
        weeps=int(tree["pendulous"].sum()),
        bark_r=len(mesh.attributes["bark_r"].data) == len(mesh.vertices),
        digest=hashlib.sha256(pos.round(5).tobytes()).hexdigest(),
    )
print("RESULT" + json.dumps(out))
""",
    )
    again = _probe(
        tmp_path,
        "tree = w.grow_tree(w.TREE_HABITS['elm'], 12.0, 4.5, 99)\n"
        "digest = hashlib.sha256(tree['positions'].round(5).tobytes()).hexdigest()\n"
        "print('RESULT' + json.dumps(digest))\n",
        "again.py",
    )
    for species, tree in out.items():
        habit_girth = dict(linden=0.019, elm=0.020, plane=0.022, birch=0.014, blossom=0.021)
        assert tree["branches"] >= 300, (species, tree["branches"])
        assert tree["tips"] >= 300, (species, tree["tips"])
        assert tree["taper"], species
        assert habit_girth[species] * 12 <= tree["foot"] <= habit_girth[species] * 12 * 1.3
        assert tree["twig"] <= 0.006, (species, tree["twig"])
        assert 10.5 <= tree["top"] <= 13.0, (species, tree["top"])
        assert 3.0 <= tree["width"] <= 6.5, (species, tree["width"])
        assert tree["same"], species
        assert tree["lean"] != tree["other_lean"], species
        assert tree["bark_r"], species
        assert (tree["weeps"] > 0) == (species == "birch"), species
    assert again == out["elm"]["digest"]


def test_leaf_masks_are_species_silhouettes_packed_into_the_blend_in_blender(tmp_path):
    """Each species' leaves are drawn in numpy, four to an image packed into the .blend: a
    silhouette in alpha (a narrow elm, a broad linden, a plane wider than long), veins in red
    with the midrib up the middle; the species' leaf material cuts its cards with that alpha,
    puts the veins in relief, and lets light through (a back-lit leaf glows). The masks come
    out the same in any process."""
    body = """
out = {}
for kind in w.LEAF_SHAPES:
    image, outlines = w.leaf_atlas(kind)
    size = image.size[0]
    pixels = numpy.empty(size * size * 4, dtype=numpy.float32)
    image.pixels.foreach_get(pixels)
    tile = pixels.reshape(size, size, 4)[: size // 2, : size // 2]
    solid = tile[..., 3] > 0.5
    rows, cols = numpy.flatnonzero(solid.any(axis=1)), numpy.flatnonzero(solid.any(axis=0))
    mid = size // 4
    mat = w.leaf_card_material(kind)
    kinds = {n.bl_idname for n in mat.node_tree.nodes}
    images = {n.image.name for n in mat.node_tree.nodes if getattr(n, "image", None)}
    out[kind] = dict(
        packed=image.packed_file is not None and image.packed_file.size > 0,
        size=list(image.size),
        cover=float(solid.mean()),
        aspect=float((cols[-1] - cols[0]) / (rows[-1] - rows[0])),
        edges=bool((tile[..., 3] == 0).any() and (tile[..., 3] == 1).any()),
        midrib=float(tile[size // 8 : 3 * size // 8, mid - 1 : mid + 1, 0].mean()),
        blade=float(tile[size // 8 : 3 * size // 8, mid + 12 : mid + 14, 0].mean()),
        nodes=sorted(kinds & {"ShaderNodeBsdfTransparent", "ShaderNodeBsdfTranslucent", "ShaderNodeBump"}),
        uses=image.name in images,
        digest=hashlib.sha256(pixels.tobytes()).hexdigest(),
    )
print("RESULT" + json.dumps(out))
"""
    first, second = _probe(tmp_path, body), _probe(tmp_path, body, "second.py")
    assert set(first) >= {"linden", "elm", "plane", "birch", "cherry", "hedge"}
    for kind, leaf in first.items():
        assert leaf["packed"] and leaf["size"] == [512, 512], kind
        assert 0.1 <= leaf["cover"] <= 0.6, (kind, leaf["cover"])
        assert leaf["edges"], kind
        assert leaf["midrib"] > 0.5 > leaf["blade"], (kind, leaf["midrib"], leaf["blade"])
        assert leaf["nodes"] == [
            "ShaderNodeBsdfTranslucent",
            "ShaderNodeBsdfTransparent",
            "ShaderNodeBump",
        ], kind
        assert leaf["uses"], kind
        assert leaf["digest"] == second[kind]["digest"], kind
    assert first["elm"]["aspect"] < 0.75 < first["linden"]["aspect"] < first["plane"]["aspect"]
    assert first["plane"]["aspect"] > 1.0


LAWN = dict(kind="lawn", points_m=[(-20, 0), (20, 0), (20, 40), (-20, 40)])


def test_lawns_carry_instanced_grass_densest_near_the_camera_in_blender(tmp_path):
    """A lawn's grass is tufts of real blades (some twenty each, `tip` from foot to tip),
    instanced over it with a few clover patches and daisies: some 900 tufts a square metre
    within 8 m of the camera, thinning with distance; without a camera, evenly and at most
    LAWN_TUFTS_MAX. The same in any process."""
    layout = planting_layout([LAWN])
    body = f"""
import random
out = {{}}
for name, camera in (("camera", (0.0, -2.0, 1.6)), ("none", None)):
    collection = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(collection)
    w.plantings({json.dumps(layout)}, 0.0, collection, random.Random(3), {{}}, photoreal=True, camera=camera)
    blades = next(o for o in collection.objects if o.name.startswith("Illustrative lawn blades"))
    points = numpy.array([v.co[:] for v in blades.data.vertices])
    variants = numpy.zeros(len(points), dtype=numpy.int32)
    blades.data.attributes["tg_variant"].data.foreach_get("value", variants)
    across, along = numpy.abs(points[:, 0]), points[:, 1]
    out[name] = dict(
        count=len(points),
        # Tufts a square metre 2.5-6.5 m from the camera, and 30-34 m from it.
        near=float(((across < 2) & (along > 0.5) & (along < 4.5)).sum() / 16),
        far=float(((across < 4) & (along > 28) & (along < 32)).sum() / 32),
        clover=int(((variants == 8) | (variants == 9)).sum()),
        grass=int((variants < 8).sum()),
        modifier=blades.modifiers[0].node_group.name,
        viewport=blades.modifiers[0].show_viewport,
        render=blades.modifiers[0].show_render,
        digest=hashlib.sha256(points.round(4).tobytes()).hexdigest(),
    )
tuft = bpy.data.objects["Tetragon lawn tuft 0"].data
tips = numpy.zeros(len(tuft.vertices), dtype=numpy.float32)
tuft.attributes["tip"].data.foreach_get("value", tips)
out["tuft"] = dict(triangles=len(tuft.polygons), tip=[float(tips.min()), float(tips.max())])
print("RESULT" + json.dumps(out))
"""
    first, second = _probe(tmp_path, body), _probe(tmp_path, body, "second.py")
    near, plain = first["camera"], first["none"]
    assert 450 <= near["near"] <= 950, near["near"]
    assert near["far"] < near["near"] / 5, (near["far"], near["near"])
    assert near["grass"] > 4 * near["clover"] > 0  # clover in patches, a minority
    assert near["modifier"] == plain["modifier"] == "Tetragon lawn"
    assert not near["viewport"] and near["render"]
    assert 0 < plain["count"] <= 400_000
    assert first["tuft"]["triangles"] >= 18 * 8
    assert first["tuft"]["tip"] == [0.0, 1.0]
    assert first["camera"]["digest"] == second["camera"]["digest"]


HEDGE = dict(
    kind="hedge",
    points_m=[(0, 0), (6, 0)],
    height_m=1.3,
    width_m=0.6,
    flower_color="#e8b90f",
    flower_share=0.5,
)


def test_hedges_are_sprays_of_real_leaves_and_flower_clusters_in_blender(tmp_path):
    """A hedge's foliage is sprays, each a twig carrying some ten small leaves cut from the
    hedge's leaf mask, rooted just inside its clipped surface, hundreds a square metre; in
    bloom, a share of the sprays are twigs of flowers in its colour, six or more to a twig, each
    of four petals (a forsythia's), not single specks."""
    layout = planting_layout([HEDGE])
    body = f"""
import random
collection = bpy.data.collections.new("garden")
bpy.context.scene.collection.children.link(collection)
w.plantings({json.dumps(layout)}, 0.0, collection, random.Random(5), {{}}, photoreal=True)
objects = {{o.name.split(" 0.")[0]: o for o in collection.objects}}
leaves, flowers = objects["Illustrative hedge leaves"], objects["Illustrative hedge flowers"]
for o in (leaves, flowers):
    o.modifiers[0].show_viewport = True
depsgraph = bpy.context.evaluated_depsgraph_get()
out = dict(leaves=0, flowers=0, sprays=0, flower_sprays=0, leafy=[], petals=[])
for inst in depsgraph.object_instances:
    if not inst.is_instance or inst.parent is None:
        continue
    mesh = inst.object.data
    slots = [mesh.materials[p.material_index].name for p in mesh.polygons]
    ids = [0] * len(mesh.polygons)
    mesh.attributes["leaf"].data.foreach_get("value", ids)
    if inst.parent.name == leaves.name:
        out["sprays"] += 1
        out["leafy"].append(len({{i for i in ids if i >= 0}}))
    elif inst.parent.name == flowers.name:
        out["flower_sprays"] += 1
        out["petals"].append(sum(s.startswith("Tetragon flowers") for s in slots))
out["leafy"] = sorted(set(out["leafy"]))
out["petals"] = sorted(set(out["petals"]))
out["mask"] = "Tetragon leaf mask hedge" in bpy.data.images
print("RESULT" + json.dumps(out))
"""
    out = _probe(tmp_path, body)
    area = 6 * (2 * 1.3 + 0.6)  # roughly its mantle
    assert out["sprays"] + out["flower_sprays"] > 300 * area
    assert 0.35 < out["flower_sprays"] / (out["sprays"] + out["flower_sprays"]) < 0.65
    assert min(out["leafy"]) >= 7
    # Petal triangles per flowering spray: 6-10 flowers x 4 petals x 8 triangles.
    assert min(out["petals"]) >= 6 * 4 * 8
    assert out["mask"]
