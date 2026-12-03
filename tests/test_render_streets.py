"""Opt-in street fronts for street renders: pavement, kerb, cycle track, parking and carriageway
along named facades, joined at corners (a corner study, 2026-11-24)."""

import json
import math
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from tetragon.rendering import RenderOptions, StreetFront, find_blender, render, street_layout
from tetragon.storage import Workspace, atomic_json

# A street corner: the Hovedgade front along x at y = 0, facing -y,
# meets Tværgade (91.6 deg to it, facing +x) at x = 41.66; the corner itself is chamfered.
PD = dict(line_m=[(0, 0), (41.66, 0)], side="right", pavement_m=4, parking_m=2, carriageway_m=7)
JV = dict(
    line_m=[(41.66, 0), (41.19, 16.52)],
    side="right",
    pavement_m=4,
    cycle_track_m=2.2,
    parking_m=2,
    carriageway_m=9,
)
CORNER = (41.66, 0.0)


def _inside(point, polygon):
    """Strictly inside a convex counter-clockwise polygon."""
    x, y = point
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        length = math.hypot(bx - ax, by - ay)
        if ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / length <= 1e-6:
            return False
    return True


def _area(polygon):
    return (
        sum(
            ax * by - bx * ay
            for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1], strict=True)
        )
        / 2
    )


def _surfaces(pieces, point):
    """The surfaces (not markings) over a plan point."""
    return [p for p in pieces if p["role"] != "marking" and _inside(point, p["polygon"])]


def _across(front, s, d):
    """The point s along a front's line and d out from it towards its street."""
    (ax, ay), (bx, by) = front["line_m"]
    length = math.hypot(bx - ax, by - ay)
    tx, ty = (bx - ax) / length, (by - ay) / length
    nx, ny = (ty, -tx) if front["side"] == "right" else (-ty, tx)
    return (ax + s * tx + d * nx, ay + s * ty + d * ny)


def test_street_fronts_are_validated():
    defaults = StreetFront(line_m=[(0, 0), (10, 0)], side="right")
    assert defaults.pavement_m == 3.5 and defaults.setts_m == 0.3 and defaults.carriageway_m == 7
    assert defaults.cycle_track_m is None and defaults.parking_m is None
    assert defaults.symmetric is True and defaults.extend_m == 50
    assert StreetFront.model_validate_json(StreetFront(**JV).model_dump_json()) == StreetFront(**JV)
    for invalid in (
        {"line_m": [(0, 0), (0.5, 0)]},
        {"side": "north"},
        {"setts_m": 3.6},  # no slab left on a 4 m pavement
        {"cycle_track_m": 0.5},
        {"parking_m": 1},
        {"carriageway_m": 2},
        {"extend_m": -1},
        {"trees": True},  # no street furniture
    ):
        with pytest.raises(ValidationError):
            StreetFront.model_validate({**PD, **invalid})
    # One street drawn twice (the same line, or both its sides facing across it), and fronts
    # that do not meet, cannot be joined.
    facing = {**PD, "line_m": [(0, -19.6), (41.66, -19.6)], "side": "left"}
    past = {**JV, "line_m": [(41.66, -40), (41.19, 16.52)]}  # mostly across Hovedgade
    for fronts in ([PD, PD], [PD, facing], [PD, past]):
        with pytest.raises(ValueError):
            street_layout(fronts)


def test_a_front_lays_its_cross_section_outward_from_the_facade():
    pieces = street_layout([JV])
    s = 8.0  # half way along the Tværgade front
    expected = [
        (-50, "ground", -0.01),  # paving behind the facade line, under and round the building
        (-1, "slabs", 0),  # slabs run 3 m behind the line: chamfers and recesses are paved
        (2, "slabs", 0),
        (3.85, "setts", 0),  # the last 300 mm of the 4 m pavement
        (4.07, "kerb", 0),  # a flush granite kerb between pavement and cycle track
        (5.2, "cycle_track", 0),  # at kerb height
        (6.5, "kerb", 0),  # the 300 mm granite kerb, 120 mm over the asphalt
        (7.6, "asphalt", -0.12),  # parking
        (13.15, "asphalt", -0.12),  # the carriageway's centre
        (19.8, "kerb", 0),  # the far side repeats the near side
        (21.0, "cycle_track", 0),
        (22.2, "kerb", 0),
        (22.45, "setts", 0),
        (24, "slabs", 0),
        (40, "ground", -0.01),
    ]
    for d, role, top in expected:
        (surface,) = _surfaces(pieces, _across(JV, s, d))
        assert (surface["role"], surface["top_m"]) == (role, pytest.approx(top)), d
    # Nothing stands up: no surface rises above the pavement, so none comes between a camera
    # and the facade. Raised surfaces have granite sides; every surface reaches below the urban
    # ground (20 mm under the asphalt), and markings sit in the asphalt.
    assert max(p["top_m"] for p in pieces) == 0
    assert all(p["bottom_m"] < -0.14 for p in pieces if p["role"] != "marking")
    assert all(-0.14 < p["bottom_m"] < -0.12 for p in pieces if p["role"] == "marking")
    assert {p["role"]: p["sides"] for p in pieces if p["top_m"] >= -0.01} == {
        "ground": "kerb",
        "slabs": "kerb",
        "setts": "kerb",
        "kerb": "kerb",
        "cycle_track": "kerb",
    }
    # The street runs 50 m past both ends of the facade line.
    assert len(_surfaces(pieces, _across(JV, -49.5, 13))) == 1
    assert not _surfaces(pieces, _across(JV, -50.5, 13))
    assert len(_surfaces(pieces, _across(JV, 16.53 + 49.5, 13))) == 1
    assert not _surfaces(pieces, _across(JV, 16.53 + 50.5, 13))
    # A dashed centre line (3 m dashes, 6 m gaps) and a line along each parking lane, 3 mm proud
    # of the asphalt.
    markings = [p for p in pieces if p["role"] == "marking"]
    assert [p["top_m"] for p in markings] == pytest.approx([-0.117] * len(markings))
    centre = [p for p in markings if _inside(_across(JV, 1.5, 13.15), p["polygon"])]
    assert len(centre) == 1 and _area(centre[0]["polygon"]) == pytest.approx(0.3)
    assert not [p for p in markings if _inside(_across(JV, 4.5, 13.15), p["polygon"])]
    for d in (8.65, 17.65):
        assert [p for p in markings if _inside(_across(JV, 4.5, d), p["polygon"])], d
    # Pieces are convex and counter-clockwise; their UVs are metres along the street from the
    # line's start and across from the layer's own edge, so courses follow the street.
    for piece in pieces:
        assert _area(piece["polygon"]) > 0
        assert len(piece["uv"]) == len(piece["polygon"])
    (kerb,) = _surfaces(pieces, _across(JV, s, 6.5))
    for (x, y), (u, v) in zip(kerb["polygon"], kerb["uv"], strict=True):
        (ax, ay), (bx, by) = JV["line_m"]
        length = math.hypot(bx - ax, by - ay)
        assert u == pytest.approx(((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / length)
        assert -1e-9 <= v <= 0.3 + 1e-9


def test_a_street_without_options_keeps_to_its_carriageway():
    front = dict(line_m=[(0, 0), (20, 0)], side="left", symmetric=False)
    pieces = street_layout([front])
    # Left of (0, 0) -> (20, 0) is +y. No parking lines; the far kerb ends the asphalt.
    roles = [_surfaces(pieces, (10, d))[0]["role"] for d in (1, 3.35, 3.65, 7, 11.0, 11.5)]
    assert roles == ["slabs", "setts", "kerb", "asphalt", "kerb", "ground"]
    markings = [p for p in pieces if p["role"] == "marking"]
    assert sum(_inside((1.5, 7.3), m["polygon"]) for m in markings) == 1
    assert {round(sum(y for _, y in m["polygon"]) / len(m["polygon"]), 3) for m in markings} == {
        7.3
    }


def test_corner_fronts_join_without_overlap_or_gap():
    pieces = street_layout([PD, JV])
    # Every point within 25 m of the corner lies on exactly one surface: no z-fighting, no
    # gaps. (A grid off the round numbers, so no point falls on a boundary.)
    for i in range(101):
        for j in range(101):
            point = (CORNER[0] - 25 + i * 0.4987, CORNER[1] - 25 + j * 0.4991)
            assert len(_surfaces(pieces, point)) == 1, point
    # The pavement turns the corner: slabs and the kerb run round it on both sides of the
    # mitre, which runs through the facade corner and the corner of the pavements (4 m out
    # from both facade lines).
    (ax, ay), (bx, by) = JV["line_m"]
    length = math.hypot(bx - ax, by - ay)
    nx, ny = (by - ay) / length, -(bx - ax) / length  # Tværgade's normal, towards its street
    kerb = (CORNER[0] + (4 + 4 * ny) / nx, -4.0)
    along = math.hypot(kerb[0] - CORNER[0], kerb[1] - CORNER[1])
    ux, uy = (kerb[0] - CORNER[0]) / along, (kerb[1] - CORNER[1]) / along
    for k in (0.2, 0.5, 0.8):
        for side in (-0.3, 0.3):
            near = (CORNER[0] + k * along * ux - side * uy, k * along * uy + side * ux)
            assert _surfaces(pieces, near)[0]["role"] == "slabs", near
    for side, front in ((-0.05, 0), (0.05, 1)):  # Hovedgade's kerb, Tværgade's flush kerb
        near = (kerb[0] + 0.07 * ux - side * uy, kerb[1] + 0.07 * uy + side * ux)
        (surface,) = _surfaces(pieces, near)
        assert (surface["role"], surface["front"]) == ("kerb", front), near
    # The pavement's slabs are each front's own: the Hovedgade side up to the mitre, the
    # Tværgade side beyond it.
    assert _surfaces(pieces, (CORNER[0] + 1, -3))[0]["front"] == 0
    assert _surfaces(pieces, (CORNER[0] + 3, -1))[0]["front"] == 1
    # Markings stay on the asphalt and stop 2 m short of the other street's asphalt.
    asphalt = [p for p in pieces if p["role"] == "asphalt"]
    markings = [p for p in pieces if p["role"] == "marking"]
    assert {m["front"] for m in markings} == {0, 1}
    for marking in markings:
        cx = sum(x for x, _ in marking["polygon"]) / len(marking["polygon"])
        cy = sum(y for _, y in marking["polygon"]) / len(marking["polygon"])
        assert any(_inside((cx, cy), a["polygon"]) for a in asphalt)
        for x, y in marking["polygon"]:
            if marking["front"] == 0:  # Hovedgade's: clear of Tværgade's asphalt
                (ax, ay), (bx, by) = JV["line_m"]
                length = math.hypot(bx - ax, by - ay)
                d = ((x - ax) * (by - ay) - (y - ay) * (bx - ax)) / length
                assert d <= 6.65 - 2 + 1e-6
            else:  # Tværgade's: clear of Hovedgade's (asphalt from 4.3 m)
                assert -y <= 4.3 - 2 + 1e-6
    # The order the fronts are given in does not change the street.
    swapped = street_layout([JV, PD])
    for point in [(CORNER[0] + 1, -3), (CORNER[0] + 3, -1), (55, -10), (30, -9.3)]:
        assert _surfaces(swapped, point)[0]["role"] == _surfaces(pieces, point)[0]["role"]


def test_a_cycle_track_ends_on_the_crossing_streets_kerb_line():
    pieces = street_layout([PD, JV])
    (ax, ay), (bx, by) = JV["line_m"]
    length = math.hypot(bx - ax, by - ay)
    nx, ny = (by - ay) / length, -(bx - ax) / length  # Tværgade's normal, towards its street

    def on_tvaergade(d, y):
        return (CORNER[0] + (d - y * ny) / nx, y)

    # Tværgade's cycle track and street kerb stop on Hovedgade's kerb line, 4.3 m out from
    # its facade, as a raised track ends at a junction; from there to the mitre Tværgade's asphalt
    # runs on into the junction.
    for d, role in ((5.2, "cycle_track"), (6.5, "kerb")):
        (inside,) = _surfaces(pieces, on_tvaergade(d, -4.25))
        (beyond,) = _surfaces(pieces, on_tvaergade(d, -4.35))
        assert (inside["role"], inside["top_m"], inside["front"]) == (role, 0, 1)
        assert (beyond["role"], beyond["top_m"], beyond["front"]) == ("asphalt", -0.12, 1)
    # Asphalt, cycle tracks, markings and the paving round the streets take model x and y as
    # UVs, so their grain runs on across the mitre; slab, sett and kerb courses follow their
    # street.
    for piece in pieces:
        if piece["role"] in ("asphalt", "cycle_track", "ground", "marking"):
            assert piece["uv"] == piece["polygon"]


def test_fronts_on_one_street_line_meet_at_the_gap_between_them():
    # The cycle track starts at x = 20: two fronts on one line, cut half way between them.
    a = dict(line_m=[(0, 0), (19, 0)], side="right")
    b = dict(line_m=[(21, 0), (40, 0)], side="right", cycle_track_m=2)
    pieces = street_layout([a, b])
    assert _surfaces(pieces, (19.9, -4.5))[0]["role"] == "asphalt"
    assert _surfaces(pieces, (20.1, -4.5))[0]["role"] == "cycle_track"
    for x in (5, 19.95, 20.05, 35):
        for y in (-2, -9, 2):
            assert len(_surfaces(pieces, (x, y))) == 1, (x, y)
    # Each keeps its own centre line: markings stop short only of a street that crosses.
    markings = [p for p in pieces if p["role"] == "marking"]
    assert any(_inside((10, -7.3), m["polygon"]) for m in markings if m["front"] == 0)
    assert any(_inside((22.5, -9.45), m["polygon"]) for m in markings if m["front"] == 1)


def test_street_fronts_are_opt_in_render_options():
    assert RenderOptions().street_fronts is None
    options = RenderOptions(context="street", street_fronts=[PD, JV])
    assert RenderOptions.model_validate_json(options.model_dump_json()) == options
    for invalid in (
        {"context": "courtyard", "street_fronts": [PD]},  # streets need the street context
        {"street_fronts": [PD]},  # the studio context
        {"context": "street", "street_fronts": []},
        {"context": "street", "street_fronts": [PD] * 9},
        {"context": "street", "street_fronts": [PD, PD]},  # one street drawn twice
        {"context": "street", "street_fronts": [{**PD, "trees": True}]},
    ):
        with pytest.raises(ValidationError):
            RenderOptions.model_validate(invalid)


def test_render_hands_blender_the_street_layout_only_when_asked(tmp_path, project):
    ws = Workspace(tmp_path)
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / "20260101-example"
    source.mkdir(parents=True)
    atomic_json(
        source / "render-mesh.json", dict(project_id=project.id, project_revision=0, meshes=[])
    )
    atomic_json(source / "report.json", dict(project_revision=0))
    requests = []

    def blender(args, **kwargs):
        requests.append(json.loads((Path(kwargs["cwd"]) / "request.json").read_text()))
        return subprocess.CompletedProcess(args, 1)

    for options in ({"context": "street"}, {"context": "street", "street_fronts": [PD, JV]}):
        with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
            with patch("tetragon.rendering.subprocess.run", side_effect=blender):
                with pytest.raises(RuntimeError, match="no render published"):
                    render(ws, project.id, source.name, options)
    assert requests[0]["street_layout"] == []
    assert requests[1]["street_layout"] == json.loads(json.dumps(street_layout([PD, JV])))


def test_street_fronts_are_built_below_the_facade_in_blender(tmp_path):
    """The worker turns the layout into one object per surface, each at its height over the
    terrain, with granite sides under the pavement and a slab grid that a paving swatch tints;
    the camera sees both facades over the street. Without street fronts the street is the one
    road, kerb and slab strip as before."""
    blender = find_blender()
    if not blender:
        pytest.skip("Blender not installed")
    vertices = [(x, y, z) for z in (-0.95, 6) for y in (0, 8) for x in (0, 12)]
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4)]
    faces += [(2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    mesh = dict(
        project_id="probe",
        project_revision=1,
        balconies=[],
        meshes=[dict(element_id="wall", role="brick", vertices=vertices, triangles=faces)],
    )
    fronts = [
        dict(line_m=[(0, 0), (12, 0)], side="right", pavement_m=3, parking_m=2, carriageway_m=6),
        dict(line_m=[(12, 0), (12, 8)], side="right", pavement_m=3, cycle_track_m=2),
    ]
    common = dict(
        width=320,
        height=240,
        samples=8,
        device="cpu",
        view="street",
        context="street",
        terrain_elevation_m=-0.95,
        material_colors={"paving": "#8a8a85"},
        camera_location_m=[22, -14, 1.0],
        camera_target_m=[10, 3, 2],
    )
    for name, extra in {"plain": {}, "fronts": dict(street_fronts=fronts)}.items():
        directory = tmp_path / name
        directory.mkdir()
        (directory / "mesh.json").write_text(json.dumps(mesh))
        options = RenderOptions(**common, **extra)
        request = {**options.model_dump(mode="json"), "assets": None, "balcony_layout": []}
        request["street_layout"] = street_layout(fronts) if extra else []
        (directory / "request.json").write_text(json.dumps(request))
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"""
import importlib.util, json
from pathlib import Path
import bpy
spec = importlib.util.spec_from_file_location("w", {str(Path("src/tetragon/blender_worker.py").resolve())!r})
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
out = {{}}
for case in ("plain", "fronts"):
    w.main(Path({str(tmp_path)!r}) / case)
    scene = bpy.context.scene
    street = [o for o in bpy.data.objects if o.name.startswith("Illustrative")]
    slabs = bpy.data.objects.get("Illustrative pavement slabs")
    bsdf = slabs.active_material.node_tree.nodes["Principled BSDF"] if slabs else None
    depsgraph = bpy.context.evaluated_depsgraph_get()
    seen = [getattr(w.first_hit(scene, depsgraph, scene.camera.location, target), "name", None)
            for target in ((6, 0.05, -0.85), (11.95, 4, -0.85), (3, 0.05, 2), (11.95, 7, 1))]
    out[case] = dict(
        names=sorted({{o.name.split(".")[0] for o in street}}),
        top={{o.name: round(max(v.co.z for v in o.data.vertices), 4) for o in street}},
        slots={{o.name: [m.name for m in o.data.materials] for o in street}},
        roles={{o.name: o.active_material.get("TetragonRole") for o in street}},
        slab=(list(bsdf.inputs["Base Color"].default_value)[:3], bool(bsdf.inputs["Base Color"].links))
             if bsdf else None,
        uvs=bool(slabs and slabs.data.uv_layers),
        seen=seen,
    )
    for collection in (bpy.data.objects, bpy.data.materials, bpy.data.cameras, bpy.data.worlds):
        for item in list(collection):
            collection.remove(item)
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
    out = json.loads(next(x for x in run.stdout.splitlines() if x.startswith("RESULT"))[6:])
    plain, built = out["plain"], out["fronts"]
    # The default street is unchanged: the road, kerb and slab strip in front of -Y.
    assert plain["names"] == [
        "Illustrative kerb",
        "Illustrative pavement slab",
        "Illustrative street",
        "Illustrative urban ground",
    ]
    assert built["names"] == [
        "Illustrative asphalt carriageway",
        "Illustrative cycle track",
        "Illustrative granite kerb",
        "Illustrative granite setts",
        "Illustrative pavement slabs",
        "Illustrative road markings",
        "Illustrative urban ground",
        "Illustrative urban ground paving",
    ]
    # Heights over the terrain: the pavement, kerbs and cycle track at it, the asphalt a kerb
    # below, the markings 3 mm proud of it, the paving round the street 10 mm below the
    # pavement, the urban ground 20 mm under the asphalt. Nothing stands up.
    assert built["top"] == {
        "Illustrative pavement slabs": -0.95,
        "Illustrative granite setts": -0.95,
        "Illustrative granite kerb": -0.95,
        "Illustrative cycle track": -0.95,
        "Illustrative asphalt carriageway": -1.07,
        "Illustrative road markings": -1.067,
        "Illustrative urban ground paving": -0.96,
        "Illustrative urban ground": -1.09,
    }
    slots = built["slots"]
    assert slots["Illustrative pavement slabs"] == [
        "Illustrative concrete pavement slabs",
        "Illustrative granite kerb",
    ]
    assert slots["Illustrative asphalt carriageway"] == ["Illustrative asphalt"]
    assert slots["Illustrative cycle track"][1] == "Illustrative granite kerb"
    assert {
        built["roles"][n]
        for n in (
            "Illustrative pavement slabs",
            "Illustrative granite setts",
            "Illustrative granite kerb",
            "Illustrative urban ground",
            "Illustrative urban ground paving",
        )
    } == {"paving"}
    # The paving swatch tints the slabs (flat, without surface detail or weathering), as it
    # tints the urban ground. Metre UVs come with the layout.
    swatch = [((v / 255 + 0.055) / 1.055) ** 2.4 for v in (0x8A, 0x8A, 0x85)]
    assert built["slab"][0] == pytest.approx(swatch, abs=1e-3) and not built["slab"][1]
    assert built["uvs"]
    # The camera, on the junction, sees both facades at their foot and higher up.
    assert built["seen"] == ["wall / brick"] * 4
