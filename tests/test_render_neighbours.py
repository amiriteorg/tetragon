"""Real neighbours (RenderOptions.context_style "real"): the seeded layout of a neighbour's
facades and roofs in plain Python (blender_worker.neighbour_style, facade_plan, roof_plan,
wall_pieces, bay_parts, street_faces), the options and hints, and in Blender the dressed
buildings themselves. Synthetic buildings only."""

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from tetragon.blender_worker import (
    bay_parts,
    facade_kind,
    facade_plan,
    facade_rgb,
    neighbour_style,
    open_behind_bays,
    roof_plan,
    storey_levels,
    street_faces,
    wall_pieces,
)
from tetragon.context_massing import facade_from_bbr
from tetragon.rendering import ContextBuilding, ContextHints, RenderOptions, find_blender


def block(identifier, x0, y0, x1, y1, eave=16.0, ridge=None, party=(False,) * 4, **extra):
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    ridge = eave if ridge is None else ridge
    inset = min(3.0, (y1 - y0) / 2 - 0.5, (x1 - x0) / 2 - 0.5) if ridge > eave else 0.0
    cap = [(x0 + inset, y0 + inset), (x1 - inset, y0 + inset), (x1 - inset, y1 - inset)]
    cap.append((x0 + inset, y1 - inset))
    return dict(id=identifier, ring=ring, party=list(party), eave_m=eave, roof=ring, cap=cap,
                ridge_m=ridge, **extra)  # fmt: skip


def overlaps(a, b):
    return a[0] < b[1] - 1e-9 and b[0] < a[1] - 1e-9


# ---- Options and hints ------------------------------------------------------------------------


def test_real_neighbours_are_the_default_and_hints_are_validated():
    options = RenderOptions()
    assert options.context_style == "real" and options.context_detail_m == 90
    assert RenderOptions(context_style="plain").context_style == "plain"
    hints = ContextHints(material="yellow_brick", color="#B2966A", storeys=5,
                         shop_ground_floor=False, bays=True, roof="slate")  # fmt: skip
    building = ContextBuilding(**block("a", 0, 0, 20, 12), hints=hints)
    dumped = building.model_dump(mode="json")
    assert dumped["hints"]["material"] == "yellow_brick" and dumped["hints"]["storeys"] == 5
    assert ContextBuilding(**block("b", 0, 0, 20, 12)).hints is None  # the old form still loads
    for invalid in (
        {"material": "marble"},
        {"color": "red"},
        {"storeys": 0},
        {"roof": "thatch"},
        {"colour": "#ffffff"},
    ):
        with pytest.raises(ValidationError):
            ContextHints(**invalid)
    for invalid in ({"context_style": "fancy"}, {"context_detail_m": -1}):
        with pytest.raises(ValidationError):
            RenderOptions(**invalid)


def test_bbr_wall_codes_map_onto_facade_kinds():
    assert facade_from_bbr("1") == facade_from_bbr(1) == "red_brick"
    assert facade_from_bbr("6") == facade_from_bbr("10") == "light_render"
    assert facade_from_bbr("5") is None and facade_from_bbr(None) is None


# ---- Style -------------------------------------------------------------------------------------


def test_a_colour_reads_as_brick_or_render():
    assert facade_kind("#7b6a62") == "red_brick"  # red-brown brick, shade and haze in it
    assert facade_kind("#8c4f3a") == "red_brick"
    assert facade_kind("#b2966a") == "yellow_brick"
    assert facade_kind("#c8c2b4") == "light_render"
    assert facade_kind("#5a5856") == "dark_render"


def test_a_neighbours_style_is_seeded_varied_and_steered_by_hints():
    styles = [neighbour_style(block(f"n{k}", 0, 0, 20, 12)) for k in range(200)]
    assert neighbour_style(block("n7", 0, 0, 20, 12)) == styles[7]  # the same every render
    kinds = {s["kind"] for s in styles}
    assert kinds == {"red_brick", "yellow_brick", "light_render", "dark_render"}
    shops = sum(s["shop"] for s in styles) / len(styles)
    assert 0.4 < shops < 0.7
    assert 0.25 < sum(s["bays"] for s in styles) / len(styles) < 0.55
    assert {s["roof"] for s in styles} == {"tile", "slate"}
    hinted = neighbour_style(
        block("n7", 0, 0, 20, 12, wall_color="#c8c2b4",
              hints=dict(material="yellow_brick", color="#b2966a", storeys=6,
                         shop_ground_floor=True, bays=False, roof="slate"))
    )  # fmt: skip
    assert hinted["kind"] == "yellow_brick" and hinted["colour"] == "#b2966a"
    assert hinted["shop"] is True and hinted["bays"] is False and hinted["roof"] == "slate"
    assert hinted["storeys"] == 6
    # An orthophoto's red roof is tile, a grey one slate; a wall colour picks the kind.
    assert neighbour_style(block("r", 0, 0, 9, 9, roof_color="#9a4a35"))["roof"] == "tile"
    assert neighbour_style(block("s", 0, 0, 9, 9, roof_color="#55595c"))["roof"] == "slate"
    assert neighbour_style(block("w", 0, 0, 9, 9, wall_color="#7b6a62"))["kind"] == "red_brick"


def test_a_photo_wall_colour_tints_the_kind_and_a_hint_colour_is_exact():
    tinted = facade_rgb(neighbour_style(block("w", 0, 0, 9, 9, wall_color="#7b6a62")))
    exact = facade_rgb(neighbour_style(block("w", 0, 0, 9, 9, hints=dict(color="#7b6a62"))))
    assert tinted[0] > 2 * tinted[1]  # still red brick, not the photo's grey-pink
    assert exact == pytest.approx((0.198, 0.144, 0.122), abs=0.002)


def test_storeys_follow_the_height_or_the_hint():
    style = dict(neighbour_style(block("a", 0, 0, 9, 9)), ground_floor=3.5, storey=3.0)
    levels = storey_levels(style, 0.0, 16.0)
    assert levels[0] == 0 and levels[1] == pytest.approx(3.5) and levels[-1] == pytest.approx(15.3)
    assert len(levels) - 2 == 4  # four upper storeys of 2.95 m
    assert storey_levels({**style, "storeys": 4}, 0.0, 16.0)[1:-1] == pytest.approx(
        [3.5, 7.433, 11.367], abs=0.01
    )
    # A hint that would squeeze storeys under 2.4 m gives way to the height.
    squeezed = storey_levels({**style, "storeys": 9}, 0.0, 16.0)
    assert all(b - a >= 2.4 for a, b in zip(squeezed[1:-1], squeezed[2:-1], strict=False))


# ---- Walls -------------------------------------------------------------------------------------


def test_a_holed_wall_keeps_its_area_less_the_openings():
    openings = [
        (1.0, 2.2, 0.9, 2.5),
        (3.0, 4.2, 0.9, 2.5),
        (5.0, 6.0, 0.0, 2.2),
        (1.0, 2.2, 3.5, 5.0),
    ]
    pieces = wall_pieces(8.0, -0.3, 6.0, openings)
    area = sum((u1 - u0) * (zb - za) for u0, u1, za, zb in pieces)
    holes = sum((u1 - u0) * (zb - za) for u0, u1, za, zb in openings)
    assert area == pytest.approx(8.0 * 6.3 - holes)
    for u0, u1, za, zb in pieces:
        assert 0 <= u0 < u1 <= 8.0 and -0.3 <= za < zb <= 6.0
        assert not any(overlaps((u0, u1), o[:2]) and overlaps((za, zb), o[2:]) for o in openings)


def plan_of(identifier, street, length=24.0, **style):
    look = {**neighbour_style(block(identifier, 0, 0, 9, 9)), **style}
    return look, facade_plan(look, length, 0.0, 16.0, street, f"{identifier}:0", (True, True))


def test_a_street_wall_gets_a_shop_ground_floor_and_a_yard_wall_does_not():
    look, street = plan_of("a", True, shop=True, bays=False)
    kinds = [o[0] for o in street["openings"]]
    gf = street["levels"][1]
    ground = [o for o in street["openings"] if o[4] <= gf]
    assert {"shop", "shop_door", "entrance"} <= set(kinds)
    assert street["fascias"] and all(f[3] <= gf for f in street["fascias"])
    assert all(o[3] >= 0 for o in ground) and len(ground) == len(street["centres"])
    _, yard = plan_of("a", False, shop=True, bays=True)
    assert not {"shop", "shop_door", "entrance"} & {o[0] for o in yard["openings"]}
    assert "back_door" in {o[0] for o in yard["openings"]}
    assert not yard["bays"] and not yard["fascias"]
    _, house = plan_of("a", True, shop=False, bays=False)
    assert "entrance" in {o[0] for o in house["openings"]} and not house["fascias"]


def test_a_walls_openings_are_inside_it_and_apart_and_seeded():
    for identifier in ("a", "b", "c", "d", "e", "f"):
        for street in (True, False):
            look, plan = plan_of(identifier, street, length=31.0)
            assert plan == plan_of(identifier, street, length=31.0)[1]  # seeded: the same
            openings = plan["openings"]
            for k, (_, u0, u1, z0, z1) in enumerate(openings):
                assert 0.3 <= u0 < u1 <= 31.0 - 0.3 and 0.0 <= z0 < z1 <= 16.0 - 0.7
                for _, v0, v1, y0, y1 in openings[k + 1 :]:
                    assert not (overlaps((u0, u1), (v0, v1)) and overlaps((z0, z1), (y0, y1)))
            # Karnapper only on streets, clear of the ends (the party walls), off the axes
            # their windows would be on; balconies clear of them.
            for u0, u1, depth, z0, z1 in plan["bays"]:
                assert street and u0 >= 0.85 and u1 <= 31.0 - 0.85 and 0.5 <= depth <= 0.9
                # From a corbel just under the first floor to the eave; no window behind it,
                # and the ground floor's openings under it stop below its corbel.
                assert plan["levels"][1] - 0.4 < z0 < plan["levels"][1] and z1 == 16.0
                assert not any(overlaps((u0, u1), o[1:3]) for o in openings if o[3] > z0)
                assert not any(overlaps((u0, u1), o[1:3]) and o[4] > z0 for o in openings)
                assert not any(overlaps((u0, u1), b[:2]) for b in plan["balconies"])
            for u0, u1, _z, _depth in plan["balconies"]:
                assert any(o[0] == "balcony_door" and u0 < o[1] < o[2] < u1 for o in openings)
            assert plan["pipes"] and all(0 < u < 31.0 for u in plan["pipes"])


def test_some_street_walls_have_karnapper_and_balconies():
    plans = [plan_of(f"s{k}", True, length=30.0)[1] for k in range(60)]
    with_bays = sum(bool(p["bays"]) for p in plans)
    with_balconies = sum(bool(p["balconies"]) for p in plans)
    assert 10 <= with_bays <= 40 and 5 <= with_balconies <= 35


def test_a_bay_registered_apart_keeps_only_its_upper_windows():
    look = neighbour_style(block("p", 0, 0, 9, 9))
    plan = facade_plan(look, 4.0, 0.0, 16.0, True, "bay:0", upper_only=True, levels_top=16.0)
    assert plan["openings"] and all(o[3] > plan["levels"][1] for o in plan["openings"])
    assert plan["pipes"] == [] and plan["plinth"] is None and not plan["bands"]


def test_small_or_low_walls_are_not_dressed():
    look = neighbour_style(block("a", 0, 0, 9, 9))
    assert facade_plan(look, 2.0, 0.0, 16.0, True, "x") is None
    assert facade_plan(look, 12.0, 0.0, 3.0, True, "x") is None


# ---- Roofs -------------------------------------------------------------------------------------


def test_dormers_and_skylights_stay_on_the_slope_clear_of_the_hips():
    look = neighbour_style(block("a", 0, 0, 9, 9))
    centres = [1.5 + 3.0 * k for k in range(10)]
    seen = 0
    for k in range(40):
        roof = roof_plan(look, 30.0, 16.0, 20.0, 4.0, True, f"r{k}", centres, (True, False))
        assert roof == roof_plan(look, 30.0, 16.0, 20.0, 4.0, True, f"r{k}", centres, (True, False))
        seen += len(roof["dormers"])
        for u0, u1, inset, height in roof["dormers"]:
            back = (inset * 1.0 + height) / 1.0 + 0.25
            assert u0 >= back + 0.3 and u1 <= 30.0 - 0.5  # the hipped end, the gable end
            assert inset * 1.0 + height < 4.0  # under the ridge
        for u0, u1, s0, s1 in roof["skylights"]:
            assert 0.9 <= s0 < s1 < 4.0 and u0 >= s1 + 0.3
            assert not any(overlaps((u0, u1), (d[0], d[1])) for d in roof["dormers"])
    assert seen > 0
    assert roof_plan(look, 30.0, 16.0, 17.0, 4.0, True, "flat", centres) == dict(
        dormers=[], skylights=[]
    )


# ---- Bays and streets --------------------------------------------------------------------------


def test_a_bay_registered_apart_belongs_to_its_parent():
    parent = block("parent", 0, 0, 20, 12, party=(False, True, False, True))
    bay = dict(block("bay", 6, -0.8, 10, 0, party=(False, False, True, False)))
    shed = block("shed", 40, 40, 44, 41)
    big = block("big", 20, 0, 40, 12, party=(False, False, False, True))
    assert bay_parts([parent, bay, shed, big]) == {"bay": "parent"}
    opened = {b["id"]: b for b in open_behind_bays([parent, bay, shed, big], {"bay": "parent"})}
    assert opened["parent"]["party"] == [False, True, False, True]  # nothing behind the bay
    parent = block("parent", 0, 0, 20, 12, party=(True, True, False, True))  # flagged by it
    opened = {b["id"]: b for b in open_behind_bays([parent, bay], {"bay": "parent"})}
    assert opened["parent"]["party"] == [False, True, False, True]
    assert opened["bay"]["party"] == bay["party"]


def test_streets_and_yards_are_told_apart():
    """A perimeter block of four buildings round a 20 x 20 m yard, a street 15 m wide to its
    south and a block across it: the block's outer walls face streets, its yard walls the
    yard; the block across faces the street on its north wall."""
    b = [
        block("s", 0, 0, 40, 10, party=(False, True, False, True)),
        block("e", 30, 10, 40, 30, party=(True, False, True, True)),
        block("n", 0, 30, 40, 40, party=(True, True, False, True)),
        block("w", 0, 10, 10, 30, party=(True, True, True, False)),
        block("across", -10, -45, 50, -15),
    ]
    faces = street_faces(b)
    assert faces["s"] == [True, False, False, False]  # south wall on the street; north on the yard
    assert faces["e"] == [False, True, False, False]
    assert faces["n"] == [False, False, True, False]
    assert faces["w"] == [False, False, False, True]
    assert faces["across"][2] is True  # its north wall, on the street
    assert street_faces(b, only={"s"}) == {"s": faces["s"]}


# ---- Blender -----------------------------------------------------------------------------------


def _blender_probe(blender, probe, timeout=600):
    run = subprocess.run(
        [str(blender), "--background", "--factory-startup", "--python-exit-code", "1"]
        + ["--python", str(probe)],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-3000:]
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))
    return json.loads(line[6:])


def test_real_neighbours_are_built_in_blender(tmp_path):
    """Round a 20 x 12 m subject: a 30 m neighbour on its east party wall (its street wall
    south, a karnap registered apart on it), a block across the street and a far one. Built
    "real": the near ones are holed and dressed (glass, frames, doors, zinc, rails, a
    plinth), nothing stands proud of a party wall, the registered bay starts at the first
    floor in its parent's finish, the roofs carry dormers or skylights and ridge tiles; the
    far one stays massing with painted windows; the same seed builds the same mesh. Built
    "plain", every neighbour is the old massing."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    worker = Path("src/tetragon/blender_worker.py").resolve()
    buildings = [
        block("east", 20, 0, 50, 12, 16.0, 20.0, (False, False, False, True)),
        block("eastbay", 30, -0.8, 34, 0, 16.0, None, (False, False, True, False)),
        block("across", -5, -30, 45, -18, 18.0, 22.0),
        block("far", 300, 300, 320, 312, 12.0, 15.0),
    ]
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json, time
import bpy
spec = importlib.util.spec_from_file_location("w", {str(worker)!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
buildings = json.loads({json.dumps(json.dumps(buildings))})
out = {{}}
for run, style in (("real", "real"), ("again", "real"), ("plain", "plain")):
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    for m in list(bpy.data.materials):
        bpy.data.materials.remove(m)
    collection = bpy.context.scene.collection
    start = time.perf_counter()
    made = w.context_massing(buildings, 0.0, collection, False, photoreal=True,
                             subject_bounds=(0, 0, 0, 20, 12, 16), style=style)
    seconds = time.perf_counter() - start
    record = {{}}
    for obj, building in made:
        mesh = obj.data
        slots = [s.material.name for s in obj.material_slots]
        used = sorted({{slots[p.material_index] for p in mesh.polygons}})
        co = [tuple(v.co) for v in mesh.vertices]
        record[building["id"]] = dict(
            faces=len(mesh.polygons), slots=len(slots), used=used,
            low=min(c[2] for c in co), high=max(c[2] for c in co),
            max_x=max(c[0] for c in co), min_x=min(c[0] for c in co),
            min_y=min(c[1] for c in co), checksum=round(sum(sum(c) for c in co), 3),
            bay_of=obj.get("ContextBayOf"), status=obj["ContextStatus"],
        )
    out[run] = dict(seconds=seconds, buildings=record)
print("RESULT" + json.dumps(out))
"""
    )
    out = _blender_probe(blender, probe)
    real, again, plain = (
        out["real"]["buildings"],
        out["again"]["buildings"],
        out["plain"]["buildings"],
    )
    assert real == again  # seeded
    east, bay, across, far = real["east"], real["eastbay"], real["across"], real["far"]
    for near in (east, across):
        assert near["faces"] > 600 and near["slots"] == 13
        for finish in ("glass", "window frame", "zinc", "plinth", "stone"):
            assert any(finish in name for name in near["used"]), (finish, near["used"])
        assert any("brick" in name or "render" in name for name in near["used"])
        assert any(
            name.startswith("Context neighbour door") or "dark frame" in name
            for name in near["used"]
        )
        assert near["status"].startswith("Illustrative real building")
    # Nothing of the east neighbour stands proud of its party wall on the subject (x = 20)
    # bar the cornice and gutter's free ends, which stop there: no strip in front of it.
    assert east["min_x"] >= 20.0 - 1e-4
    # Roofs: ridge tiles over the ridge, chimneys over that.
    assert east["high"] > 20.5 and across["high"] > 22.5
    # The karnap registered apart: from the first floor up, in its parent's finish.
    assert bay["bay_of"] == "east" and 2.6 < bay["low"] < 4.6
    facade = [n for n in east["used"] if "brick" in n or "render" in n]
    assert set(facade) & set(bay["used"])
    # The far neighbour: massing with painted windows and the real roof.
    assert far["faces"] == 4 + 1 + 4 + 1 and far["slots"] == 3
    assert any("windows" in n for n in far["used"]) and any("roof" in n for n in far["used"])
    # Plain: the old massing for all of them.
    assert all(b["slots"] == 3 for b in plain.values())
    assert plain["east"]["faces"] == 4 + 1 + 4 + 1
    assert out["real"]["seconds"] < 20, out["real"]["seconds"]
