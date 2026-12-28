import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.balcony_documentation import detail_views, dimension_annotations
from tetragon.config import Settings
from tetragon.models import Door, Project
from tetragon.render_assets import import_pack, stage_pack
from tetragon.rendering import RenderOptions
from tetragon.service import Tetragon
from tetragon.storage import Workspace


def test_heads_preserve_sills_and_use_finished_floor_and_host_base(tmp_path, project_data):
    project_data["storeys"][0]["finished_floor_offset_mm"] = 50
    project_data["elements"][0]["base_mm"] = 100
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate(project_data))
    p = service.set_heads(
        "test", 0, ["window"], 2400, {"status": "design", "note": "Explicit target"}
    )
    opening = p.elements[1]
    assert opening.sill_mm == 900 and opening.height_mm == 1450
    assert opening.parameter_evidence["height_mm"].status == "design"
    with pytest.raises(ValidationError):
        service.set_heads("test", 1, ["window"], 4000, {"status": "design"})
    assert service.workspace.load("test").revision == 1


def test_transom_compatibility_and_clearance():
    old = dict(
        id="door",
        storey="first",
        host="wall",
        offset_mm=0,
        width_mm=1400,
        height_mm=2300,
        door_type="glazed",
        leaves=2,
    )
    assert Door(**old).transom_height_mm == 0
    assert Door(**old, transom_height_mm=300).transom_height_mm == 300
    with pytest.raises(ValidationError, match="transom"):
        Door(**old, transom_height_mm=100)
    with pytest.raises(ValidationError):
        Door(**{**old, "height_mm": 500}, transom_height_mm=400)


def test_three_fag_door_keeps_two_leaves_and_fixed_sidelight():
    old = dict(
        id="door",
        storey="ground",
        host="wall",
        offset_mm=0,
        width_mm=1800,
        height_mm=2450,
        door_type="glazed",
        leaves=2,
    )
    assert Door(**old).sidelight_width_mm == 0
    door = Door(**old, sidelight_width_mm=560, sidelight_side="left", transom_height_mm=420)
    assert Door.model_validate_json(door.model_dump_json()).sidelight_width_mm == 560
    assert door.leaves == 2
    for width in [100, 1690]:
        with pytest.raises(ValidationError, match="sidelight|framing"):
            Door(**old, sidelight_width_mm=width)
    with pytest.raises(ValidationError, match="sidelight"):
        Door(**{**old, "door_type": "panel", "leaves": 1}, sidelight_width_mm=560)


def test_balcony_dimensions_are_model_lengths_and_dynamic():
    p = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    b = next(e for e in p.elements if e.kind == "balcony" and e.railing_openings)
    views = detail_views(p, b.id)
    p = Project.model_validate({**p.model_dump(), "drawings": views})
    dimensions = dimension_annotations(b.model_dump(), 900, views[1], True)
    from math import dist

    assert all(a["approximate"] for a in dimensions if a["kind"] == "dimension")
    values = {
        a["id"].split(b.id + "_")[1]: dist(*a["points"])
        for a in dimensions
        if a["kind"] == "dimension"
    }
    assert values["width"] == 3600 and values["guard"] == 1100 and values["frame"] == 160
    assert values["access_0"] == 900
    notes = [a["text"] for a in dimensions if a["kind"] == "note"]
    assert not any("Håndliste" in n for n in notes)
    b.handrail_width_mm = 70
    notes = [a["text"] for a in dimension_annotations(b.model_dump(), 900, views[1], True)]
    assert any(n.endswith("Håndliste: 70 × 45 mm Cumaru hardwood") for n in notes)
    # A splayed side lengthens the front edge that the width dimension measures.
    plan = next(v for v in views if v["kind"] == "plan")
    splayed = {**b.model_dump(), "right_splay_mm": 400, "right_splay_depth_mm": 400}
    width = next(
        a for a in dimension_annotations(splayed, 900, plan, True) if a["id"].endswith("_width")
    )
    assert dist(*width["points"]) == pytest.approx(b.width_mm + 400)
    b.width_mm = 3800
    dimensions = dimension_annotations(b.model_dump(), 900, views[1], True)
    assert dist(*next(a for a in dimensions if a["id"].endswith("_width"))["points"]) == 3800
    b.rotation_deg = 45
    with pytest.raises(ValueError, match="cardinal"):
        detail_views(p.model_copy(update={"elements": [b]}), b.id)


def test_balcony_sheet_ids_and_numbers_allow_multiple_details():
    p = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    b = next(e for e in p.elements if e.kind == "balcony")
    b.id = "b" * 64
    views = detail_views(p, b.id)
    validated = Project.model_validate({**p.model_dump(), "drawings": views})
    assert len({v.sheet_number for v in validated.drawings}) == 3
    assert all(len(v.id) <= 64 for v in validated.drawings)
    other = next(e for e in p.elements if e.kind == "balcony" and e.id != b.id)
    more = detail_views(validated, other.id)
    assert not {v["sheet_number"] for v in more} & {v.sheet_number for v in validated.drawings}


def test_balcony_dimensions_do_not_show_through_opposite_facade():
    p = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    b = next(e for e in p.elements if e.kind == "balcony")
    front = detail_views(p, b.id)[1]
    assert dimension_annotations(b.model_dump(), 900, front)
    back = {**front, "direction": -front["direction"]}
    assert dimension_annotations(b.model_dump(), 900, back) == []


def test_balcony_staging_includes_empty_and_distinct_stable_arrangements():
    from tetragon.rendering import balcony_staging_plan

    balconies = [dict(id=f"balcony_{i}", width_m=3.6, projection_m=1.5) for i in range(8)]
    plan = balcony_staging_plan(balconies, 79)
    assert plan == balcony_staging_plan(list(reversed(balconies)), 79)
    assert sum(row["style"] == "empty" for row in plan) == 2
    assert len({row["style"] for row in plan}) == 6
    assert len({row["seed"] for row in plan}) == 8
    assert plan != balcony_staging_plan(balconies, 80)
    assert balcony_staging_plan([dict(id="small", width_m=1, projection_m=1)], 79) == []


def test_asset_pack_hashes_containment_and_old_options(tmp_path):
    assert RenderOptions().tone_mapping == "agx"
    assert RenderOptions().balcony_staging is False
    assert RenderOptions().white_balance_kelvin is None
    assert RenderOptions(white_balance_kelvin=5200, balcony_staging=True).balcony_staging
    assert RenderOptions(tone_mapping="neutral").tone_mapping == "neutral"
    with pytest.raises(ValidationError):
        RenderOptions(tone_mapping="unrecognized")
    ws = Workspace(tmp_path)
    hdr = tmp_path / "sky.hdr"
    hdr.write_bytes(
        b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 1 +X 1\n" + bytes([100, 100, 100, 128])
    )
    spec = dict(id="sky", environment=str(hdr), attribution="Test fixture", license="CC0")
    result = import_pack(ws, spec)
    assert result["files"] == 1
    stage = tmp_path / "stage"
    stage.mkdir()
    manifest = stage_pack(ws, "sky", stage)
    asset = Path(result["directory"]) / manifest["environment"]
    asset.write_bytes(b"changed")
    (tmp_path / "another-stage").mkdir()
    with pytest.raises(ValueError, match="hash"):
        stage_pack(ws, "sky", tmp_path / "another-stage")
    with pytest.raises(ValueError, match="already exists"):
        import_pack(ws, spec)
    assert RenderOptions().asset_pack is None
    for options in [
        {"asset_pack": "../../secret"},
        {"environment_strength": float("nan")},
        {"camera_height_m": -1},
        {"white_balance_kelvin": 1000},
        {"white_balance_kelvin": float("nan")},
    ]:
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(options)
    with pytest.raises(ValueError, match="outside"):
        import_pack(
            ws, {**spec, "id": "escape", "environment": str(tmp_path.parent / "outside.hdr")}
        )


def test_facade_head_alignment_in_study():
    p = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    walls = {e.id: e for e in p.elements if e.kind == "wall"}
    for e in p.elements:
        if (
            e.kind in ("window", "door")
            and walls[e.host].role == "exterior"
            and walls[e.host].height_mm >= 2300
        ):
            assert e.sill_mm + e.height_mm == 2300, e.id


def test_render_material_colours_are_optional_validated_and_round_trip():
    from tetragon.render_mesh import material_role

    assert RenderOptions().material_colors == {}
    options = RenderOptions(material_colors={"metal": "#263e30", "plaster": "#eee9d9"})
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    for invalid in ({"metal": "red"}, {"unknown": "#112233"}, {"metal": "#11223344"}):
        with pytest.raises(ValidationError):
            RenderOptions(material_colors=invalid)
    assert material_role({"kind": "wall", "role": "exterior"}, 0, 1) == "brick"
    assert (
        material_role({"kind": "wall", "role": "exterior", "material": "Rendered masonry"}, 0, 1)
        == "plaster"
    )
    assert material_role({"kind": "sweep", "material": "Slate mansard roof"}, 0, 1) == "tile"
    # A tile roof modelled as sweeps gets the tile texture too; a tiled floor does not.
    assert material_role({"kind": "sweep", "material": "Black glazed tile"}, 0, 1) == "tile"
    assert material_role({"kind": "roof", "material": "Red clay tiles"}, 0, 1) == "tile"
    assert material_role({"kind": "slab", "material": "Tiled bathroom floor"}, 0, 1) != "tile"
    from tetragon.models import SheetPresentation
    from tetragon.presentation import solid_material

    style = SheetPresentation().model_dump()
    tiled = solid_material({"kind": "sweep", "material": "Black glazed tile"}, 0, 1, style)
    assert tiled[1] == "tile"


def test_render_realism_options_are_opt_in_and_validated():
    assert RenderOptions().metal_finish == "powder_coat"
    assert RenderOptions().surface_detail is False
    assert RenderOptions().zinc_finish == "weathered"
    options = RenderOptions(metal_finish="galvanised", surface_detail=True, zinc_finish="patinated")
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    for invalid in (
        {"metal_finish": "chrome"},
        {"surface_detail": "yes please"},
        {"zinc_finish": "polished"},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_surface_detail_textures_the_street_paving(monkeypatch):
    import importlib.util
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "paving_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker.material = lambda name, *args: "flat " + name
    worker.textured = lambda name, *args: "textured " + name
    worker.grain = lambda mat, *args, **kw: None
    for detail in (False, True):
        used = {}
        worker.box = lambda name, centre, size, mat, *args, used=used: used.setdefault(name, mat)
        worker.street_context((0, 0, 0, 12, 10, 20), [], None, {}, detail=detail)
        paving = used["Illustrative urban ground"], used["Illustrative pavement slab"]
        assert all(m.startswith("textured" if detail else "flat") for m in paving)


def test_window_interiors_face_the_room_past_a_balcony_railing(monkeypatch):
    """The photoreal room box behind a pane goes on the side whose farthest ray reach is shorter.

    At a balcony door's mid-height the handrail, 1.5 m out, stands nearer than the room's back
    wall, which built the boxes on the balconies; above the railing it is open air."""
    import importlib.util
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "interiors_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    # Reaches (m) at mid-height, then above the railing; 99 is a miss within 12 m.
    room, balcony_side = [4.0, 4.0], [1.5, 99.0]
    assert worker.inward_positive(room, balcony_side) is True
    assert worker.inward_positive(balcony_side, room) is False
    # A plain window over the courtyard: open air outside, the room inside.
    assert worker.inward_positive([99.0, 99.0], [4.2, 4.2]) is False
    # A close neighbour across a narrow yard still lies beyond the room's back wall.
    assert worker.inward_positive([3.6, 3.6], [6.5, 6.5]) is True


def test_galvanised_finish_and_detail_tints_in_blender(tmp_path):
    """Runs the worker's material functions in real Blender; skipped without it."""
    import json
    import subprocess

    from tetragon.rendering import find_blender

    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

def base(mat):
    socket = mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"]
    return dict(linked=bool(socket.links), value=list(socket.default_value)[:3])

out = {{}}
g = w.galvanised("galvanised")
bsdf = g.node_tree.nodes["Principled BSDF"]
w.tint(g, (0.4, 0.42, 0.41))
out["galvanised"] = dict(
    metallic=bsdf.inputs["Metallic"].default_value,
    roughness_linked=bool(bsdf.inputs["Roughness"].links),
    base=base(g),
    tint=list(g.node_tree.nodes["Tetragon tint"].outputs[0].default_value)[:3],
)
p = w.material("plaster", (0.5, 0.5, 0.5))
w.grain(p)
copy = p.copy()
w.tint(copy, (0.7, 0.6, 0.3))
out["plaster"] = dict(
    base=base(copy),
    normal=bool(copy.node_tree.nodes["Principled BSDF"].inputs["Normal"].links),
    tint=list(copy.node_tree.nodes["Tetragon tint"].outputs[0].default_value)[:3],
)
t = w.textured("tile", [(0.2, 0.2, 0.2), (0.4, 0.4, 0.4), (0.1, 0.1, 0.1)], 0.2, 0.3, 0.002, 0.004)
kept = t.copy()
w.tint(kept, (0.06, 0.06, 0.06), keep_texture=True)
w.tint(kept, (0.03, 0.03, 0.03), keep_texture=True)
def texture_tint(mat):
    nodes = mat.node_tree.nodes
    tints = [n for n in nodes if n.name.startswith("Tetragon texture tint")]
    return dict(
        base=base(mat),
        tints=len(tints),
        swatch=list(tints[0].inputs[0].default_value),
        level=nodes["Tetragon texture level"].inputs[1].default_value,
    )

out["kept"] = texture_tint(kept)
# A dark slate texture tinted to a light terracotta, as in one case (it rendered olive when each
# channel's scale was capped on its own).
slate = w.textured("slate", [(0.02, 0.025, 0.03), (0.03, 0.035, 0.04), (0.01, 0.01, 0.01)], 0.2, 0.3, 0.002, 0.004)
w.tint(slate, (0.4, 0.12, 0.06), keep_texture=True)
out["terracotta"] = texture_tint(slate)
flat = t.copy()
w.tint(flat, (0.06, 0.06, 0.06))
out["flat"] = base(flat)
image = bpy.data.images.new("albedo", 4, 4)
image.pixels = [0.5, 0.5, 0.5, 1] * 16
m = w.material("scanned", (0.5, 0.5, 0.5))
node = m.node_tree.nodes.new("ShaderNodeTexImage")
node.name = "Tetragon albedo"
node.image = image
m.node_tree.links.new(node.outputs["Color"], m.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
w.tint(m, (0.1, 0.1, 0.1), keep_texture=True)
out["scanned"] = texture_tint(m)
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [
            str(blender),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(probe),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(
        next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:]
    )
    galvanised = out["galvanised"]
    assert galvanised["metallic"] >= 0.9 and galvanised["roughness_linked"]
    # The swatch feeds the grain chain; it is not flattened onto the BSDF.
    assert galvanised["base"]["linked"] and galvanised["tint"] == pytest.approx([0.4, 0.42, 0.41])
    assert out["plaster"]["base"]["linked"] and out["plaster"]["normal"]
    assert out["plaster"]["tint"] == pytest.approx([0.7, 0.6, 0.3])
    # A texture keeps its light and dark detail: the latest swatch times the texture's
    # luminance over its mean luminance (0.3), with one tint chain however often it is tinted.
    assert out["kept"]["base"]["linked"] and out["kept"]["tints"] == 1
    assert out["kept"]["swatch"] == pytest.approx([0.03, 0.03, 0.03])
    assert out["kept"]["level"] == pytest.approx(0.3, rel=1e-3)
    # The hue comes from the swatch, so a dark slate texture tints to a true terracotta.
    terracotta = out["terracotta"]
    assert terracotta["swatch"] == pytest.approx([0.4, 0.12, 0.06])
    assert terracotta["level"] == pytest.approx(
        0.2126 * 0.025 + 0.7152 * 0.03 + 0.0722 * 0.035, rel=1e-3
    )
    # Without surface detail the earlier flat override stays.
    assert not out["flat"]["linked"] and out["flat"]["value"] == pytest.approx([0.06] * 3)
    # A scanned albedo's mean is measured in scene-linear RGB: sRGB 0.5 is linear 0.214.
    assert out["scanned"]["swatch"] == pytest.approx([0.1] * 3)
    assert out["scanned"]["level"] == pytest.approx(0.214, rel=0.01)


@pytest.mark.parametrize("photoreal", [False, True])
def test_painted_steel_stays_painted_under_a_galvanised_finish_in_blender(tmp_path, photoreal):
    """Runs the worker's main() on four steel bars with metal_finish galvanised: bare steel,
    with and without a colour, goes galvanised; steel the mesh marks coated (render_mesh
    .coated_metal) keeps the powder coat, with and without a colour, and never shares a
    material with the galvanised bars. Skipped without Blender."""
    import json
    import subprocess

    from tetragon.rendering import find_blender

    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")

    def bar(x):
        vertices = [(vx, y, z) for z in (0, 1) for y in (0, 0.05) for vx in (x, x + 0.05)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
        faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        return dict(vertices=vertices, triangles=faces)

    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[
            dict(
                element_id="alloy",
                role="metal",
                finish="aluminium",
                display_color="#9ea3a6",
                **bar(0.8),
            ),
            dict(
                element_id="stainless",
                role="metal",
                finish="stainless",
                display_color="#9ea3a6",
                **bar(1.0),
            ),
            dict(
                element_id="painted_ochre",
                role="metal",
                finish="coated",
                display_color="#b45a30",
                **bar(1.2),
            ),
            dict(element_id="bare", role="metal", **bar(0)),
            dict(element_id="bare_grey", role="metal", display_color="#9ea3a6", **bar(0.2)),
            dict(element_id="painted", role="metal", finish="coated", **bar(0.4)),
            dict(
                element_id="painted_black",
                role="metal",
                finish="coated",
                display_color="#1d1f21",
                **bar(0.6),
            ),
        ],
    )
    options = RenderOptions(
        width=320, height=240, samples=8, device="cpu", keep_scene=False, gates="off",
        metal_finish="galvanised", photoreal=photoreal,
    )  # fmt: skip
    case = tmp_path / "case"
    (case / "assets").mkdir(parents=True)
    (case / "mesh.json").write_text(json.dumps(mesh))
    request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
    (case / "request.json").write_text(json.dumps(request))
    worker = Path("src/tetragon/blender_worker.py").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
w.main(Path({str(case)!r}))
out = {{}}
for obj in bpy.data.objects:
    element = obj.get("TetragonElementId")
    if element:
        mat = obj.active_material
        metallic = mat.node_tree.nodes.get("Principled BSDF").inputs["Metallic"].default_value
        out[element] = dict(name=mat.name, role=mat.get("TetragonRole"), metallic=metallic)
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1",
         "--python", str(probe)],
        capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(
        next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:]
    )
    assert out["painted_ochre"]["metallic"] == pytest.approx(out["painted_black"]["metallic"])
    assert "galvanised" in out["bare"]["name"].lower()
    assert out["alloy"]["name"].endswith("aluminium")
    assert out["stainless"]["name"].endswith("stainless")
    assert out["painted"]["name"] == "Powder coated balcony steel"
    # Coloured: each a copy of its own base, so the two never share a material.
    assert out["bare_grey"]["name"] != out["painted_black"]["name"]
    assert out["painted_black"]["name"].endswith("coated")
    assert {o["role"] for o in out.values()} == {"metal"}


def test_stik_texture_runs_its_joints_across_the_arch_in_blender(tmp_path):
    """Bakes the worker's head arch (stik) texture in real Blender; skipped without it."""
    import json
    import subprocess

    from tetragon.rendering import find_blender

    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
import numpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

def bricks(mat):
    node = next(n for n in mat.node_tree.nodes if n.type == "TEX_BRICK")
    source = node.inputs["Vector"].links[0].from_node
    return dict(
        offset=node.offset,
        width=node.inputs["Brick Width"].default_value,
        source=source.type,
        held=source.inputs["Y"].default_value if source.type == "COMBXYZ" else None,
    )

colors = [(0.47, 0.37, 0.20), (0.66, 0.55, 0.34), (0.34, 0.32, 0.26)]
brick = w.textured("Danish yellow masonry - illustrative", colors, 0.228, 0.066, 0.0045, 0.004)
stik = w.stik(brick, 0.066)
out = dict(original=bricks(brick), stik=bricks(stik), name=stik.name)
scanned = w.material("scanned", (0.5, 0.5, 0.5))
scanned.node_tree.nodes.new("ShaderNodeTexImage").image = bpy.data.images.new("albedo", 4, 4)
out["scanned"] = w.stik(scanned, 0.066) is None
# Bake the stik's mortar over five bricks along u and one brick across v, at 1 mm a pixel.
nodes, links = stik.node_tree.nodes, stik.node_tree.links
emit = nodes.new("ShaderNodeEmission")
links.new(next(n for n in nodes if n.type == "TEX_BRICK").outputs["Fac"], emit.inputs["Color"])
links.new(emit.outputs[0], nodes["Material Output"].inputs["Surface"])
target = bpy.data.images.new("bake", 330, 228, float_buffer=True)
node = nodes.new("ShaderNodeTexImage")
node.image = target
nodes.active = node
corners = [(0, 0), (0.33, 0), (0.33, 0.228), (0, 0.228)]
obj = w.mesh_object(
    "probe", [(u, 0, v) for u, v in corners], [(0, 1, 2), (0, 2, 3)], stik,
    bpy.context.scene.collection, corners,
)
mesh = obj.data
metres = mesh.uv_layers["Metre coordinates"]
out["uv"] = [[*metres.data[loop.index].uv, *corners[loop.vertex_index]] for loop in mesh.loops]
# The bake writes through a unit layer; the texture keeps reading the metre layer.
unit = mesh.uv_layers.new(name="Bake")
for loop in mesh.loops:
    unit.data[loop.index].uv = [c / s for c, s in zip(corners[loop.vertex_index], (0.33, 0.228))]
mesh.uv_layers.active = unit
metres.active_render = True
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 1
bpy.ops.object.bake(type="EMIT")
mortar = numpy.array(target.pixels[:]).reshape(228, 330, 4)[..., 0] > 0.5
out["columns"] = mortar.mean(axis=0).tolist()
out["rows"] = mortar.mean(axis=1).tolist()
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [
            str(blender),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(probe),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(
        next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:]
    )
    # The wall's brick is untouched: staggered 228 mm bricks in 66 mm courses, read off its UV.
    assert out["original"] == dict(
        offset=0.5, width=pytest.approx(0.228), source="TEX_COORD", held=None
    )
    # The stik copy: unstaggered 66 mm bricks along u, v held at mid-row (half the course).
    assert out["name"].endswith(" / stik")
    assert out["stik"] == dict(
        offset=0, width=pytest.approx(0.066), source="COMBXYZ", held=pytest.approx(0.033)
    )
    assert out["scanned"]
    # mesh_object takes per-vertex UVs as given (float32 in Blender).
    assert len(out["uv"]) == 6
    assert all([u, v] == pytest.approx([gu, gv], abs=1e-7) for u, v, gu, gv in out["uv"])
    # Baked: each column across v is all joint or all brick, so joints run along v; they lie
    # at whole multiples of 66 mm in u, 9 mm wide; no joint runs along u.
    for column, share in enumerate(out["columns"]):
        offset = (column + 0.5) % 66
        if min(abs(offset - 4.5), abs(offset - 61.5)) < 1:
            continue  # a pixel on a joint's edge
        assert share == (1 if offset < 4.5 or offset > 61.5 else 0), (column, share)
    assert max(out["rows"]) < 0.25 and min(out["rows"]) > 0.05


def test_narrow_balconies_use_light_staging_and_empty_variants():
    from tetragon.rendering import balcony_staging_plan

    balconies = [dict(id=f"n{i}", width_m=2.8, projection_m=1.3) for i in range(10)]
    plan = balcony_staging_plan(balconies, 79)
    assert len(plan) == 10
    assert {r["style"] for r in plan} == {"empty", "plants", "herbs", "minimal"}
    assert sum(r["style"] == "empty" for r in plan) == 4
    assert RenderOptions(context="street").context == "street"
    assert RenderOptions().frame_building is False
    assert RenderOptions(frame_building=True).frame_building


def test_element_display_swatch_keeps_glazing_and_legacy_appearance():
    from tetragon.models import SheetPresentation, Wall
    from tetragon.presentation import solid_material

    old = dict(id="wall", storey="ground", start=[0, 0], end=[1000, 0], height_mm=3000)
    assert Wall(**old).display_color is None
    wall = Wall(**old, display_color="#aaa999", material="Rendered masonry")
    assert Wall.model_validate_json(wall.model_dump_json()) == wall
    assert solid_material(wall.model_dump(), 0, 1, SheetPresentation().model_dump()) == (
        "#aaa999",
        None,
    )
    with pytest.raises(ValidationError):
        Wall(**old, display_color="not-a-colour")
    window = dict(kind="window", display_color="#123456", material="Timber", sash_mm=25)
    assert solid_material(window, 2, 3, SheetPresentation().model_dump())[1] == "glass"


def test_vector_materials_keep_deck_and_rooflight_glass_separate_from_frame_paint():
    from tetragon.models import Balcony, SheetPresentation
    from tetragon.presentation import solid_material

    style = SheetPresentation().model_dump()
    balcony = Balcony(id="bal", storey="f", soffit_mm=3, display_color="#263e30").model_dump()
    frame = solid_material(balcony, 0, 100, style)
    deck = solid_material(balcony, 1, 100, style)
    assert frame == ("#263e30", None)
    assert deck[0] != frame[0]
    assert solid_material({**balcony, "display_color": "#bc572f"}, 1, 100, style) == deck
    assert solid_material(balcony, 99, 100, style) == ("#ffffff", None)
    rooflight = dict(kind="sweep", material="Rooflight glass", display_color="#bc572f")
    assert solid_material(rooflight, 0, 1, style) == (style["glass_color"], "glass")


def test_street_foreground_is_visible_above_context_ground(monkeypatch):
    import importlib.util
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "street_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    boxes = {}
    worker.material = lambda name, *args: name
    worker.box = lambda name, centre, size, *args: boxes.setdefault(name, (centre, size))
    worker.street_context((0, 0, 0, 12, 10, 20), [], None, {}, terrain_elevation=1.25)

    def surface(name):
        centre, size = boxes[name]
        return centre[2] + size[2] / 2

    ground = surface("Illustrative urban ground")
    road = surface("Illustrative street")
    paving = surface("Illustrative pavement slab")
    kerb = surface("Illustrative kerb")
    assert ground < road < paving <= kerb


def test_balcony_soffit_contract_clearance_and_white_finish():
    from tetragon.models import Balcony, SheetPresentation
    from tetragon.presentation import solid_material
    from tetragon.render_mesh import material_role

    old = Balcony(id="balcony", storey="ground")
    assert old.soffit_mm == 0 and not old.continuous_railing
    spec = Balcony(
        id="balcony",
        storey="ground",
        projection_mm=1300,
        railing_style="norrebro",
        continuous_railing=True,
        soffit_mm=3,
        soffit_fall_percent=1,
    ).model_dump()
    assert Balcony.model_validate_json(Balcony(**spec).model_dump_json()).soffit_mm == 3
    with pytest.raises(ValidationError, match="Soffit.*deck"):
        Balcony(
            id="clash",
            storey="ground",
            frame_height_mm=80,
            deck_mm=50,
            projection_mm=4000,
            soffit_mm=3,
            soffit_fall_percent=5,
        )
    with pytest.raises(ValidationError):
        Balcony(id="negative", storey="ground", soffit_mm=3, soffit_fall_percent=-1)
    assert material_role(spec, 99, 100) == "soffit"
    assert material_role(old.model_dump(), 99, 100) == "metal"
    spec["display_color"] = "#263e30"
    assert solid_material(spec, 99, 100, SheetPresentation().model_dump()) == ("#ffffff", None)


def test_soffit_section_uses_actual_frame_height():
    p = Project.model_validate_json(Path("examples/presentation-study.json").read_text())
    b = next(e for e in p.elements if e.kind == "balcony")
    b.soffit_mm, b.soffit_fall_percent, b.frame_height_mm = 3, 1, 180
    section = detail_views(p, b.id)[-1]
    assert section["kind"] == "section" and section["scale"] == 10
    notes = " ".join(a["text"] for a in section["annotations"])
    assert "180 mm" in notes and "160 mm" not in notes


@pytest.mark.parametrize("depth", [1.2, 1.3, 1.4, 1.5])
def test_balcony_furniture_and_pots_clear_railing(monkeypatch, depth):
    import importlib.util
    import sys
    from types import SimpleNamespace

    class Object(dict):
        __hash__ = object.__hash__

        def __init__(self, name, location, size):
            self.name, self.location, self.size = name, location, size
            self.rotation_euler = SimpleNamespace(z=0)
            self.modifiers = SimpleNamespace(new=lambda *args: SimpleNamespace())
            self.users_collection = []
            self.data = SimpleNamespace(materials=[])

    class Objects(list):
        def link(self, obj):
            self.append(obj)

    collection = SimpleNamespace(objects=Objects())
    bpy = SimpleNamespace(context=SimpleNamespace())

    def cone(**kw):
        radius = max(kw["radius1"], kw["radius2"])
        bpy.context.object = Object("cone", kw["location"], (2 * radius, 2 * radius, kw["depth"]))

    bpy.ops = SimpleNamespace(mesh=SimpleNamespace(primitive_cone_add=cone))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "balcony_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker.material = lambda name, *args: name
    worker.branch = worker.foliage = lambda *args: None

    def box(name, centre, size, *args):
        obj = Object(name, centre, size)
        collection.objects.link(obj)
        return obj

    worker.box = box
    from tetragon.rendering import balcony_staging_plan

    balconies = [
        dict(
            id=f"b{i}",
            width_m=3.0,
            projection_m=depth,
            rotation_deg=0,
            origin_m=[0, 0],
            deck_elevation_m=0,
            railing_height_m=1.1,
        )
        for i in range(16)
    ]
    worker.balcony_context(
        balconies, collection, balcony_staging_plan(balconies, 79), {"metal": "steel"}
    )
    for obj in collection.objects:
        x, y, _ = obj.location
        sx, sy, _ = obj.size
        assert x - sx / 2 >= 0.06 and x + sx / 2 <= 2.94, obj.name
        assert y - sy / 2 >= 0.06 and y + sy / 2 <= depth - 0.06, obj.name


@pytest.mark.parametrize("rotation", [0, 180])
def test_balcony_depth_dimension_can_clear_central_stair_projection(rotation):
    from tetragon.models import Balcony

    b = Balcony(id="balcony", storey="ground", rotation_deg=rotation)
    drawing = dict(kind="plan", axis="z", direction=1)
    for side in ["left", "right"]:
        dimensions = dimension_annotations(b.model_dump(), 0, drawing, depth_side=side)
        depth = next(d for d in dimensions if d["id"].endswith("_depth"))
        a, c = depth["points"]
        assert math.dist(a, c) == pytest.approx(b.projection_mm)
        # Offset is a paper-space signed normal, independent of the measured length.
        dy = -(c[1] - a[1])
        label_x = a[0] + (-dy / abs(dy)) * depth["offset_mm"][1] * 100
        xs = [0, b.width_mm] if rotation == 0 else [-b.width_mm, 0]
        assert label_x < min(xs) if side == "left" else label_x > max(xs)


@pytest.mark.parametrize("rotation", [90, 270])
def test_north_south_balcony_depth_dimension_takes_the_side_asked(rotation):
    """On a facade running up and down the plan the depth went to the lower end
    whatever side was asked. "right" keeps that default; "left" puts it at the upper end."""
    from tetragon.models import Balcony

    b = Balcony(id="balcony", storey="ground", rotation_deg=rotation)
    drawing = dict(kind="plan", axis="z", direction=1)
    ends = {}
    for side in ("left", "right"):
        dims = dimension_annotations(b.model_dump(), 0, drawing, depth_side=side)
        (depth,) = [d for d in dims if d["id"].endswith("_depth")]
        assert math.dist(*depth["points"]) == pytest.approx(b.projection_mm)
        ends[side] = depth["points"][0][1]
    assert ends["left"] > ends["right"]  # model y up is up the plan


def test_a_plan_depth_label_that_would_stand_on_a_bay_is_seen_to():
    """The owner's review (the bays "arent really connected"): a street front's depth label
    stood on the bay beside its balcony, its white backing over the bay's walls. How much of
    a label would stand on a wall is measured: most of it on a bay's front, a little of it on
    a shallow risalit's front, none of it in the open street."""
    from tetragon.architectural_drawings import depth_label_on_walls
    from tetragon.models import Balcony

    b = Balcony(id="balcony", storey="ground", width_mm=2600, projection_mm=900).model_dump()
    plan = dict(kind="plan", axis="z", direction=1)
    centre = (1300, 450)
    for side, x in (("left", -2000), ("right", 2600 + 2000)):
        dims = dimension_annotations(b, 0, plan, depth_side=side)
        # a bay: its front 725 out along the facade and its side wall from the facade out to
        # it; a risalit: its shallow front 150 out
        near = x + (500 if side == "left" else -500)
        bay = [dict(start=[x - 1500, 725], end=[x + 1500, 725], thickness_mm=300),
               dict(start=[near, 0], end=[near, 725], thickness_mm=300)]  # fmt: skip
        risalit = dict(start=[x - 1500, 150], end=[x + 1500, 150], thickness_mm=300)
        far = dict(start=[x - 600, 5000], end=[x + 600, 5000], thickness_mm=300)
        on_bay = depth_label_on_walls(dims, centre, bay, 250)
        on_risalit = depth_label_on_walls(dims, centre, [risalit], 250)
        assert on_bay > on_risalit > 0, (side, on_bay, on_risalit)
        assert depth_label_on_walls(dims, centre, [far], 250) == 0, side


def test_plan_dimension_labels_centre_widths_and_stand_depths_beside():
    """User, 2026-11-24 ("placering af dimension tags, ligner et rod"): a Ca. width stays
    centred on its line even when its text is longer, and a depth too short for its text
    stands beside its line rather than past the edge it measures to."""
    from tetragon.models import Balcony

    b = Balcony(id="balcony", storey="ground", width_mm=1950, projection_mm=800)
    plan = dict(kind="plan", axis="z", direction=1)
    dims = {d["id"].split("_")[-1]: d for d in dimension_annotations(b.model_dump(), 0, plan)}
    assert dims["width"]["label_position"] == "centre"
    assert dims["depth"]["label_position"] == "beside"
    elevation = dict(kind="elevation", axis="y", direction=1)
    assert all(
        d.get("label_position", "auto") == "auto"
        for d in dimension_annotations(b.model_dump(), 0, elevation)
    )


@pytest.mark.parametrize("rotation", [1.6, 91.6, -88.4, 178.4])
def test_balcony_a_little_off_square_gets_true_plan_dimensions(rotation):
    """A facade ran 1.6 deg off square and Tetragon left a balcony there unlabelled.
    A plan shows horizontal edges in true length at any angle: its width measures the front
    edge and its depth a side edge, both on the rotated balcony. An elevation still does not."""
    from tetragon.models import Balcony

    b = Balcony(id="b", storey="ground", origin=[5000, 2000], rotation_deg=rotation)
    spec = b.model_dump()
    angle = math.radians(rotation)
    c, s = math.cos(angle), math.sin(angle)

    def local(p):
        x, y = p[0] - 5000, p[1] - 2000
        return (c * x + s * y, -s * x + c * y)

    plan = dict(kind="plan", axis="z", direction=1)
    dims = {d["id"].split("_")[-1]: d for d in dimension_annotations(spec, 0, plan)}
    width = [local(p) for p in dims["width"]["points"]]
    assert sorted(round(x) for x, _ in width) == [0, b.width_mm]
    assert [round(y) for _, y in width] == [b.projection_mm] * 2
    depth = [local(p) for p in dims["depth"]["points"]]
    assert sorted(round(y) for _, y in depth) == [0, b.projection_mm]
    assert round(depth[0][0]) == round(depth[1][0]) in (0, b.width_mm)
    for axis, direction in (("x", 1), ("y", -1)):
        elevation = dict(kind="elevation", axis=axis, direction=direction)
        assert dimension_annotations(spec, 0, elevation) == []


def test_arched_door_contract_preserves_rectangular_default_and_validates_transom():
    base = dict(
        id="entry",
        storey="ground",
        host="wall",
        offset_mm=0,
        width_mm=1200,
        height_mm=2800,
        door_type="glazed",
        leaves=1,
        frame_mm=55,
        leaf_frame_mm=85,
        transom_height_mm=750,
    )
    assert Door(**base).arch_rise_mm == 0
    door = Door(**base, arch_rise_mm=600)
    assert Door.model_validate_json(door.model_dump_json()) == door
    for update in [
        dict(arch_rise_mm=601),
        dict(arch_rise_mm=600, leaves=2),
        dict(arch_rise_mm=600, transom_height_mm=650),
        dict(arch_rise_mm=600, door_type="panel"),
    ]:
        with pytest.raises(ValidationError, match="Arched heads"):
            Door(**{**base, **update})


def test_an_arched_window_rises_within_its_top_row_and_stays_out_of_older_files():
    """A round-headed window (an old street front's ground floor): rectangular by default and
    left out of the file then; its head rises at most half its width (a semicircle), and only
    within its top row of panes, where its top lights are."""
    from tetragon.models import Window

    base = dict(id="w", storey="ground", host="wall", offset_mm=0, width_mm=1300,
                height_mm=2200, columns=3, rows=2, row_ratios=[3, 1])  # fmt: skip
    assert "arch_rise_mm" not in Window(**base).model_dump(mode="json")
    arched = Window(**base, arch_rise_mm=500)
    assert arched.model_dump(mode="json")["arch_rise_mm"] == 500
    assert Window.model_validate_json(arched.model_dump_json()) == arched
    # The top row starts at 60 + 1530 + 40 = 1630: a 650 rise springs at 1550, below it.
    with pytest.raises(ValidationError, match="top row"):
        Window(**base, arch_rise_mm=650)
    with pytest.raises(ValidationError, match="half the window's width"):
        Window(**{**base, "rows": 1, "row_ratios": None}, arch_rise_mm=651)
    Window(**{**base, "rows": 1, "row_ratios": None}, arch_rise_mm=650)  # a semicircle


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_balcony_plan_dimensions_sit_just_outside_front_and_side_edges(rotation):
    from tetragon.models import Balcony

    b = Balcony(
        id="balcony", storey="ground", rotation_deg=rotation, width_mm=3800, projection_mm=1300
    )
    spec = b.model_dump()
    angle = math.radians(rotation)
    c, s = math.cos(angle), math.sin(angle)

    def local(p):
        return (c * p[0] + s * p[1], -s * p[0] + c * p[1])

    drawing = dict(kind="plan", axis="z", direction=1)
    dims = {d["id"].split("_")[-1]: d for d in dimension_annotations(spec, 0, drawing)}

    def paper_offset(d):
        (ax, ay), (bx, by) = [(p[0], -p[1]) for p in d["points"]]
        length = math.hypot(bx - ax, by - ay)
        return (-(by - ay) / length * d["offset_mm"][1], (bx - ax) / length * d["offset_mm"][1])

    # Width measures the front frame edge and is offset outward, a short distance from it.
    width = dims["width"]
    assert [round(local(p)[1]) for p in width["points"]] == [1300, 1300]
    ox, oy = paper_offset(width)
    assert ox * -s + oy * -c > 0 and 3 <= math.hypot(ox, oy) <= 6
    # Depth measures a side edge and is offset away from the balcony, not over the deck.
    depth = dims["depth"]
    edge = round(local(depth["points"][0])[0])
    assert edge in (0, 3800) and round(local(depth["points"][1])[0]) == edge
    outward = (c, -s) if edge == 3800 else (-c, s)
    ox, oy = paper_offset(depth)
    assert ox * outward[0] + oy * outward[1] > 0 and 3 <= math.hypot(ox, oy) <= 6


def test_render_can_frame_selected_elements_and_rejects_unknown_ids():
    from tetragon.rendering import frame_target_ids

    assert RenderOptions().frame_element_ids is None
    assert RenderOptions(frame_element_ids=["f2_balcony_a"]).frame_element_ids == ["f2_balcony_a"]
    with pytest.raises(ValidationError):
        RenderOptions(frame_element_ids=[])
    model = {"meshes": [{"element_id": "wall"}, {"element_id": "f2_balcony_a"}]}
    assert frame_target_ids(model, ["f2_balcony_a"]) == ["f2_balcony_a"]
    with pytest.raises(ValueError, match="unknown"):
        frame_target_ids(model, ["missing"])


def test_render_framing_summary_reports_clipped_and_contained_groups(monkeypatch):
    import importlib.util
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "framing_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)

    # Orthographic stand-in: x and z map linearly to the unit frame, in front of the camera.
    def view(p):
        return (p[0] / 20, p[2] / 10, 5.0)

    summary = worker.framing_summary(
        {
            "building": (1, 0, 1, 19, 9, 9),
            "balcony_a": (2, 0, 2, 5, 1, 3),
            "balcony_b": (18, 0, 2, 24, 1, 3),
        },
        view,
    )
    assert summary["building"]["inside"] and summary["building"]["margin"] == pytest.approx(0.05)
    assert summary["balcony_a"]["inside"]
    assert not summary["balcony_b"]["inside"]
    assert summary["balcony_b"]["visible_fraction"] == pytest.approx(1 / 3, abs=1e-3)


def test_camera_lens_and_converging_verticals_are_opt_in_and_fit_the_building(tmp_path):
    """A wide lens frames the building from closer; converging verticals tilt instead of shift."""
    import json
    import subprocess

    from tetragon.rendering import find_blender

    assert RenderOptions().camera_lens_mm is None
    assert RenderOptions().vertical_lines == "parallel"
    assert RenderOptions(camera_lens_mm=24, vertical_lines="converging").camera_lens_mm == 24
    assert RenderOptions().frame_margin == 1.18
    for invalid in (
        {"camera_lens_mm": 8},
        {"camera_lens_mm": 400},
        {"vertical_lines": "fish"},
        {"frame_margin": 0.9},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = str(Path("src/tetragon/blender_worker.py").resolve())
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
spec = importlib.util.spec_from_file_location("w", {worker!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
bounds = (0, 0, 0, 30, 10, 20)
out = {{}}
for lens in (48, 24):
    for converging in (False, True):
        loc, aim, shift = w.frame_camera(bounds, 0, 0, -1, lens, 36, 9 / 16, 1.7, converging)
        out[f"{{lens}}-{{converging}}"] = dict(loc=list(loc), aim=list(aim), shift=shift)
loc, aim, shift = w.frame_camera(bounds, 0, 0, -1, 48, 36, 9 / 16, 1.7, False, 1.0)
out["tight"] = dict(loc=list(loc), aim=list(aim), shift=shift)
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [
            str(blender),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(probe),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(
        next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:]
    )
    level, tilted = out["48-False"], out["48-True"]
    wide = out["24-False"]
    # Same aim and side; the 24 mm camera stands at half the fitted distance (plus half depth).
    assert level["loc"][1] < 0 and wide["loc"][1] < 0
    assert abs(wide["loc"][1] - 5) == pytest.approx((abs(level["loc"][1] - 5) - 5) / 2 + 5)
    # Parallel: a level aim at eye height with an upward shift.
    # Converging: no shift, aimed at mid-height.
    assert level["aim"][2] == pytest.approx(1.7) and level["shift"] > 0
    assert tilted["shift"] == 0 and tilted["aim"][2] == pytest.approx(10)
    assert tilted["loc"] == pytest.approx(level["loc"])
    # A tighter margin stands closer by the margin ratio (the half-depth term stays).
    tight = out["tight"]
    assert abs(tight["loc"][1] - 5) - 5 == pytest.approx((abs(level["loc"][1] - 5) - 5) / 1.18)


def test_courtyard_context_paves_the_ground_without_a_road(monkeypatch):
    """Courtyard balconies get paving only; the street's road and kerb assume a street front."""
    import importlib.util
    import sys
    from types import SimpleNamespace

    assert RenderOptions(context="courtyard").context == "courtyard"
    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "courtyard_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker.material = lambda name, *args: name
    worker.textured = lambda name, *args: name
    worker.grain = lambda mat, *args, **kw: None
    for road, expected in [
        (
            True,
            {
                "Illustrative urban ground",
                "Illustrative street",
                "Illustrative pavement slab",
                "Illustrative kerb",
            },
        ),
        (False, {"Illustrative urban ground"}),
    ]:
        boxes = set()
        worker.box = lambda name, *args, boxes=boxes: boxes.add(name)
        worker.street_context((0, 0, 0, 12, 10, 20), [], None, {}, road=road)
        assert boxes == expected


def test_an_asphalted_courtyard_lays_asphalt_not_paving(monkeypatch):
    """An asphalted yard: courtyard_ground "asphalt" swaps the ground's paving for the
    scanned asphalt when photoreal (grained flat asphalt otherwise); streets keep their paving."""
    import importlib.util
    import sys
    from types import SimpleNamespace

    import pytest
    from pydantic import ValidationError

    assert RenderOptions(context="courtyard").courtyard_ground == "paving"
    assert (
        RenderOptions(context="courtyard", courtyard_ground="asphalt").courtyard_ground == "asphalt"
    )
    with pytest.raises(ValidationError):
        RenderOptions(context="courtyard", courtyard_ground="gravel")
    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "courtyard_asphalt_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker.material = lambda name, *args: name
    worker.textured = lambda name, *args: name
    worker.grain = lambda mat, *args, **kw: None
    lib = SimpleNamespace(
        load_pbr_material=lambda name, key, **kw: f"{name}|{key}|{kw.get('role')}"
    )
    mats = {"paving": "Pack paving"}

    def ground(road, **kwargs):
        grounds = {}
        worker.box = lambda name, center, size, mat, coll: grounds.setdefault(name, mat)
        worker.street_context((0, 0, 0, 12, 10, 20), [], None, mats, road=road, **kwargs)
        return grounds["Illustrative urban ground"]

    assert ground(False) == "Pack paving"
    assert ground(False, courtyard_ground="asphalt") == "Illustrative asphalt"
    scanned = ground(False, courtyard_ground="asphalt", photoreal=True, lib=lib)
    assert scanned == "Scanned courtyard asphalt / illustrative|asphalt|asphalt"
    # A street front keeps its pavement: the option is the courtyard's.
    assert ground(True, courtyard_ground="asphalt") == "Pack paving"


def test_street_runs_in_front_of_the_balcony_facade_whichever_way_it_faces(monkeypatch):
    """The road, kerb and pavement strip lie in front of the facade the balconies face (a case's
    face -X); a -Y facade keeps its earlier layout."""
    import importlib.util
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace(Vector=object))
    spec = importlib.util.spec_from_file_location(
        "street_side_worker_test", "src/tetragon/blender_worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    worker.material = lambda name, *args: name

    def layout(rotation, *origins):
        boxes = {}
        worker.box = lambda name, centre, size, *args: boxes.setdefault(name, (centre, size))
        balconies = [dict(origin_m=origin, rotation_deg=rotation) for origin in origins]
        worker.street_context((0, 0, 0, 12, 10, 20), balconies, None, {})
        return boxes

    south = layout(180, [6, 0])  # projects towards -Y from the facade at y 0
    centre, size = south["Illustrative street"]
    assert centre[:2] == (6, -6.4) and size[:2] == (200, 7)
    west = layout(90, [0, 5])  # projects towards -X from the facade at x 0
    centre, size = west["Illustrative street"]
    assert centre[:2] == (-6.4, 5) and size[:2] == (7, 200)
    slab, _ = west["Illustrative pavement slab"]
    kerb, _ = west["Illustrative kerb"]
    assert -3.1 < kerb[0] < -3.0 and -0.4 < slab[0] < 0, (kerb, slab)
    # A stepped facade: the street stays in front of the foremost balconies (a case's wings).
    stepped = layout(180, [3, 0], [9, -2])
    assert stepped["Illustrative street"][0][1] == pytest.approx(-8.4)


def test_frosted_privacy_screen_is_its_own_light_opaque_material():
    from tetragon.models import SheetPresentation
    from tetragon.presentation import FROSTED, solid_material
    from tetragon.render_mesh import material_role

    style = SheetPresentation().model_dump()
    # The client's indbliksværn is matteret glas: it lets light through but is not seen through.
    screen = dict(kind="sweep", material="Frosted laminated glass privacy screen (indbliksskærm)")
    clear = dict(kind="sweep", material="Laminated safety glass privacy screen")
    assert material_role(screen, 0, 1) == "frosted"
    assert material_role(clear, 0, 1) == "glass"
    assert solid_material(screen, 0, 1, style) == (FROSTED, None)
    assert solid_material({**screen, "display_color": "#bc572f"}, 0, 1, style) == (FROSTED, None)
    assert solid_material(clear, 0, 1, style) == (style["glass_color"], "glass")
    assert min(int(FROSTED[i : i + 2], 16) for i in (1, 3, 5)) > 0xD0
    # Tinted white/light blue (user, 2026-11-19): blue clearly above red.
    assert int(FROSTED[5:7], 16) - int(FROSTED[1:3], 16) >= 0x18


def test_every_render_role_has_a_blender_material():
    import ast

    def strings(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.IfExp):
            return strings(node.body) | strings(node.orelse)
        return set()

    source = ast.parse(Path("src/tetragon/render_mesh.py").read_text())
    role = next(n for n in source.body if getattr(n, "name", None) == "material_role")
    roles = set().union(*(strings(n.value) for n in ast.walk(role) if isinstance(n, ast.Return)))
    worker = ast.parse(Path("src/tetragon/blender_worker.py").read_text())
    main = next(n for n in worker.body if getattr(n, "name", None) == "main")
    mats = next(
        n.value
        for n in ast.walk(main)
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "mats"
    )
    assert {"glass", "frosted", "soffit"} <= roles
    assert roles <= {k.value for k in mats.keys}


def test_frosted_glass_is_translucent_and_rough_in_blender(tmp_path):
    """Builds the worker's frosted glass in real Blender; skipped without it."""
    import json
    import subprocess

    from tetragon.rendering import find_blender

    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
bsdf = w.frosted("frosted").node_tree.nodes["Principled BSDF"]
out = dict(
    base=list(bsdf.inputs["Base Color"].default_value)[:3],
    roughness=bsdf.inputs["Roughness"].default_value,
    transmission=bsdf.inputs["Transmission Weight"].default_value,
    ior=bsdf.inputs["IOR"].default_value,
)
print("RESULT" + json.dumps(out))
"""
    )
    run = subprocess.run(
        [
            str(blender),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(probe),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(
        next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:]
    )
    # Light passes (transmission) but is scattered (rough), and the panel reads light, not clear.
    assert out["transmission"] >= 0.5 and out["roughness"] >= 0.3
    assert min(out["base"]) > 0.7 and out["ior"] == pytest.approx(1.52, rel=1e-3)
    assert out["base"][2] - out["base"][0] >= 0.1  # tinted white/light blue (user, 2026-11-19)


@pytest.mark.parametrize(
    ("name", "role"),
    [
        ("White aluminium folding door frame", "metal"),
        ("Brushed aluminum", "metal"),
        ("Pulverlakeret aluminium", "metal"),
        ("Existing courtyard render – joints", "plaster"),
        ("Smooth stucco window surround", "plaster"),
        ("Kalkpuds", "plaster"),
        ("Stainless steel glass clamp", "metal"),
        ("Frosted laminated glass", "frosted"),
        ("Natural sandstone", "stone"),
    ],
)
def test_architectural_detail_materials(name, role):
    from tetragon.render_mesh import material_role

    assert material_role(dict(kind="sweep", material=name), 0, 1) == role


def test_mesh_marks_freestanding_glass_and_distinct_metal_finishes(tmp_path):
    import json
    from types import SimpleNamespace

    from tetragon.render_mesh import export_mesh

    solid = SimpleNamespace(tessellate=lambda tolerance: ([], []))
    materials = ["Clear glass balustrade", "White aluminium", "Stainless steel", "Galvanised steel"]
    specs = [dict(kind="sweep", id=f"part{i}", material=m) for i, m in enumerate(materials)]
    specs.append(dict(kind="window", id="window", material="White timber"))
    objects = {
        e["id"]: SimpleNamespace(
            Shape=SimpleNamespace(Solids=[solid] * (2 if e["kind"] == "window" else 1))
        )
        for e in specs
    }
    path = tmp_path / "mesh.json"
    export_mesh(objects, dict(id="sample", revision=1, elements=specs, storeys=[]), path)
    entries = json.loads(path.read_text())["meshes"]
    assert {
        e["element_id"]: e.get("room_backing", True) for e in entries if e["role"] == "glass"
    } == {"part0": False, "window": True}
    assert [e.get("finish") for e in entries if e["role"] == "metal"] == [
        "aluminium",
        "stainless",
        None,
    ]
