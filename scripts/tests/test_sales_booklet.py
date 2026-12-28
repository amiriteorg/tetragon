"""Optional authoring checks: uv run --with reportlab --with pymupdf pytest scripts/tests."""

import copy
import importlib.util
import io
import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf
import pytest
from PIL import Image
from reportlab.lib.colors import HexColor


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sales = load_script("make_sales_booklet")
views = load_script("export_sales_views")
ROOT = Path(__file__).resolve().parents[2]
# Danish wording in Tetragon's neutral colours: the pages these checks read are Danish.
DANISH = ROOT / "examples/profiles/danish.json"


@pytest.fixture(autouse=True)
def danish_profile(tmp_path, monkeypatch):
    """Every check runs on the Danish example profile, never a profile installed on the device."""
    from tetragon import client_profile

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv(client_profile.ENV, str(DANISH))
    sales.apply_profile(client_profile.load(DANISH))
    yield
    sales.apply_profile(client_profile.load(DANISH))


@pytest.fixture
def inputs(tmp_path):
    source = tmp_path / "build"
    source.mkdir()
    project = dict(id="study", revision=3, elements=[dict(kind="balcony")], storeys=[dict(id="g")])
    (source / "project.json").write_text(json.dumps(project))
    (source / "building.FCStd").write_bytes(b"immutable native asset for provenance check")
    report = dict(directory=str(source), project_id="study", project_revision=3, build_id="build-1")
    pack_dir = tmp_path / "views"
    pack_dir.mkdir()
    pdf = pymupdf.open()
    page = pdf.new_page(width=420 * sales.MM, height=297 * sales.MM)
    # A 3600 mm balcony spans exactly 36 mm on a 1:100 sheet.
    page.draw_rect(pymupdf.Rect(100, 100, 100 + 36 * sales.MM, 140), color=(0.1, 0.2, 0.3))
    pdf.save(pack_dir / "plan.pdf")
    pack = dict(
        schema_version=1,
        project_id="study",
        project_revision=3,
        build_id="build-1",
        source_project_sha256=sales.digest(source / "project.json"),
        source_fcstd_sha256=sales.digest(source / "building.FCStd"),
        views=[
            dict(
                id="plan",
                file="plan.pdf",
                sha256=sales.digest(pack_dir / "plan.pdf"),
                kind="plan",
                title="Stuen - altaner",
                detail=False,
                scale=100,
                notes=[],
                party_lines=0,
            )
        ],
    )
    image = tmp_path / "render.png"
    Image.new("RGB", (100, 60), "#91b4c9").save(image)
    renders = [
        dict(
            build_id="build-1",
            project_id="study",
            project_revision=3,
            image=str(image),
            image_sha256=sales.digest(image),
            render_id="render-1",
            options=dict(view="garden"),
        )
    ]
    return report, project, pack, renders, pack_dir


def test_matching_inputs_validate(inputs):
    sales.validate_inputs(*inputs)
    # Native build reports identify the snapshot by directory and revision;
    # project_id is present on render reports but optional on build reports.
    inputs[0].pop("project_id")
    sales.validate_inputs(*inputs)


@pytest.mark.parametrize(
    "target,field,value",
    [
        (0, "project_id", "wrong-project"),
        (0, "project_revision", 2),
        (2, "build_id", "old-build"),
        (2, "source_project_sha256", "altered"),
        (2, "source_fcstd_sha256", "altered"),
        (3, "project_revision", 2),
        (3, "build_id", "old-build"),
        (3, "image_sha256", "altered"),
    ],
)
def test_mismatched_inputs_rejected(inputs, target, field, value):
    changed = copy.deepcopy(inputs)
    obj = changed[3][0] if target == 3 else changed[target]
    obj[field] = value
    with pytest.raises(ValueError):
        sales.validate_inputs(*changed)


@pytest.mark.parametrize("escape", [False, True])
def test_view_tampering_or_path_escape_rejected(inputs, escape):
    report, project, pack, renders, directory = inputs
    if escape:
        outside = directory.parent / "outside.pdf"
        outside.write_bytes((directory / "plan.pdf").read_bytes())
        pack["views"][0]["file"] = "../outside.pdf"
    else:
        (directory / "plan.pdf").write_bytes(b"changed")
    with pytest.raises(ValueError, match="containment or hash"):
        sales.validate_inputs(report, project, pack, renders, directory)


def test_oversized_views_fail_instead_of_rescaling():
    with pytest.raises(ValueError, match="exceeds A4"):
        sales.placement(pymupdf.Rect(0, 0, 300, 100), pymupdf.Rect(0, 0, 299, 200))
    with pytest.raises(ValueError, match="exceeds A4"):
        sales.placement(pymupdf.Rect(0, 0, 100, 201), pymupdf.Rect(0, 0, 299, 200))
    with pymupdf.open() as doc:
        with pytest.raises(ValueError, match="blank"):
            sales.ink_rect(doc.new_page())


def test_visual_only_views_fit_an_oversized_drawing_by_at_most_15_percent():
    # Visual-only pages print no scale, so a slightly oversized drawing (a level tag or a
    # bigger street name past the sales area) shrinks to fit; the factor is recorded.
    area = pymupdf.Rect(0, 0, 299, 200)
    dest, factor = sales.fitted_placement(pymupdf.Rect(0, 0, 300, 100), area, fit=True)
    assert factor == pytest.approx(299 / 300) and dest.width <= area.width + 1e-9
    assert dest.height == pytest.approx(100 * factor) and area.contains(dest)
    assert sales.fitted_placement(pymupdf.Rect(0, 0, 100, 50), area, fit=True)[1] == 1
    with pytest.raises(ValueError, match="exceeds A4"):  # more than 15 %: export it smaller
        sales.fitted_placement(pymupdf.Rect(0, 0, 400, 100), area, fit=True)
    with pytest.raises(ValueError, match="exceeds A4"):  # measured booklets never shrink
        sales.fitted_placement(pymupdf.Rect(0, 0, 300, 100), area, fit=False)


def test_floor_plans_share_one_crop_so_the_building_stays_put_from_page_to_page():
    # A dimension on one floor widened its crop and shifted the building and its
    # street name sideways against the other floors. Floor plans share the union of their crops.
    views = [
        dict(id="plan_f1", kind="plan", detail=False),
        dict(id="plan_f2", kind="plan", detail=False),
        dict(id="bal_plan", kind="plan", detail=True),
        dict(id="elevation", kind="elevation", detail=False),
    ]
    page = pymupdf.Rect(0, 0, 420, 297)
    clips = {
        "plan_f1": pymupdf.Rect(70, 100, 350, 190),
        "plan_f2": pymupdf.Rect(70, 100, 362, 192),
        "bal_plan": pymupdf.Rect(10, 10, 50, 50),
        "elevation": pymupdf.Rect(60, 40, 360, 250),
    }
    shared = sales.shared_plan_clips(views, clips, {v["id"]: page for v in views})
    assert shared["plan_f1"] == shared["plan_f2"] == pymupdf.Rect(70, 100, 362, 192)
    assert shared["bal_plan"] == clips["bal_plan"] and shared["elevation"] == clips["elevation"]
    # Sheets of different sizes are not in one frame, so they keep their own crops.
    mixed = sales.shared_plan_clips(
        views, clips, {**{v["id"]: page for v in views}, "plan_f2": pymupdf.Rect(0, 0, 594, 420)}
    )
    assert mixed["plan_f1"] == clips["plan_f1"] and mixed["plan_f2"] == clips["plan_f2"]


def test_floor_plans_align_on_the_model_origin_when_sheets_centre_them_differently():
    # The stuen sheet centres its plan 4.7 mm higher than 1.-4. sal (its landing and
    # stairs reach further), so a shared sheet crop still moved the building between pages.
    # With each sheet's model origin, the pages share one crop in model terms instead.
    views = [
        dict(id="plan_f0", kind="plan", detail=False, scale=100),
        dict(id="plan_f1", kind="plan", detail=False, scale=100),
    ]
    page = pymupdf.Rect(0, 0, 420, 297)
    clips = {"plan_f0": pymupdf.Rect(70, 95, 350, 185), "plan_f1": pymupdf.Rect(70, 100, 350, 190)}
    origins = {"plan_f0": (0.5, 0.48), "plan_f1": (0.5, 0.48 + 5 / 297)}  # f1's plan sits 5 lower
    shared = sales.shared_plan_clips(views, clips, {v["id"]: page for v in views}, origins)
    f0, f1 = shared["plan_f0"], shared["plan_f1"]
    assert (f1.x0 - f0.x0, f1.y0 - f0.y0) == pytest.approx((0, 5))
    assert (f0.width, f0.height) == pytest.approx((f1.width, f1.height))
    eps = (-1e-3, -1e-3, 1e-3, 1e-3)  # fractions of the sheet round to well under a micron
    assert (f0 + eps).contains(clips["plan_f0"]) and (f1 + eps).contains(clips["plan_f1"])
    # Without origins (older packs) or at different scales: the plain shared crop.
    assert sales.shared_plan_clips(views, clips, {v["id"]: page for v in views})["plan_f0"] == (
        pymupdf.Rect(70, 95, 350, 190)
    )
    # A roof plan without an origin keeps its own crop; the others still align.
    roof = dict(id="plan_roof", kind="plan", detail=False, scale=100)
    clips3 = {**clips, "plan_roof": pymupdf.Rect(60, 90, 360, 200)}
    pages3 = {i: page for i in clips3}
    three = sales.shared_plan_clips(views + [roof], clips3, pages3, {**origins, "plan_roof": None})
    assert three["plan_roof"] == clips3["plan_roof"] and three["plan_f0"] == shared["plan_f0"]
    mixed = [dict(views[0], scale=110), views[1]]
    assert sales.shared_plan_clips(mixed, clips, {v["id"]: page for v in views}, origins) == clips


def test_sales_view_records_where_the_model_origin_lies_on_its_sheet():
    from tetragon.sales_vectors import model_origin

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 297">'
        '<g class="projection" transform="translate(92.5,124.6) scale(0.01) '
        'translate(-1500,9353.7)"><path d="M0 0"/></g></svg>'
    )
    fx, fy = model_origin(svg)
    assert fx == pytest.approx((92.5 - 15) / 420) and fy == pytest.approx((124.6 + 93.537) / 297)
    assert model_origin('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 297"/>') is None


def test_unframing_preserves_red_separation_paths_and_model_labels():
    svg = """<svg xmlns="http://www.w3.org/2000/svg">
      <rect width="420" height="297" fill="white"/>
      <g class="presentation-frame"><text>Technical title</text></g>
      <path class="party-line" d="M 10 10 L 100 10" stroke="#c82937"/>
      <text class="annotation-party_line">Repeated separation label</text>
      <text class="annotation-room">Trapperum</text>
      <g><rect width="10" height="10" fill="white"/></g>
    </svg>"""
    root = ET.fromstring(views.unframe(svg))
    assert [e.get("class") for e in root if e.tag.endswith("path")] == ["party-line"]
    assert "Trapperum" in "".join(root.itertext())
    assert "Repeated" not in "".join(root.itertext())
    assert "Technical" not in "".join(root.itertext())
    assert len(list(root.iter("{http://www.w3.org/2000/svg}rect"))) == 1


@pytest.mark.parametrize("value", ["3600", "Ca. 3600"])
def test_dimension_label_has_backing_without_changing_value_or_rotation(value):
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg">
      <text x="10" y="20" text-anchor="middle" font-size="2.3"
        transform="rotate(90 10 21)" paint-order="stroke" stroke="white"
        stroke-width="1">{value}</text></svg>"""
    root = ET.fromstring(views.unframe(svg))
    backing, label = list(root)
    assert label.text == value
    assert label.get("stroke") == "none"
    assert label.get("x") == "10" and label.get("y") == "20"
    assert backing.get("fill") == "white"
    assert backing.get("transform") == label.get("transform") == "rotate(90 10 21)"


def test_elevation_dimension_labels_drop_the_backing_that_hid_openings():
    svg = """<svg xmlns="http://www.w3.org/2000/svg">
      <text x="10" y="20" font-size="2.3" paint-order="stroke" stroke="white"
        stroke-width="1">Ca. 1900</text>
      <text class="room-label" x="40" y="20" font-size="3">Trappe</text></svg>"""
    root = ET.fromstring(views.unframe(svg, label_backing=False))
    classes = [e.get("class") for e in root]
    assert classes == ["dimension-label-veil", None, "room-label-backing", "room-label"]
    # Elevation labels get a translucent veil, not the opaque box: the window or door head
    # stays visible through it, and the text still reads on dark brick.
    veil, label = root[0], root[1]
    assert 0.5 <= float(veil.get("fill-opacity")) < 1 and veil.get("fill") == "white"
    assert label.text == "Ca. 1900" and label.get("stroke") == "none"
    assert label.get("font-size") == "2.5"
    assert root[2].get("fill-opacity") is None, "plan room labels keep the opaque box"


def test_sales_plans_hide_only_interior_door_swing_symbols():
    svg = """<svg xmlns="http://www.w3.org/2000/svg">
      <path class="door-swing" data-host-role="interior" data-element="room-door"/>
      <path class="door-swing" data-host-role="exterior" data-element="balcony-door"/>
      <path class="cut" data-element="room-door"/>
    </svg>"""
    root = ET.fromstring(views.unframe(svg))
    assert len(root) == 2
    assert root[0].get("data-element") == "balcony-door"
    assert root[1].get("class") == "cut"


@pytest.mark.parametrize("branded", [False, True])
@pytest.mark.parametrize("minimal", [False, True])
def test_full_booklet_preserves_measured_vector_scale_and_sources(
    inputs, tmp_path, monkeypatch, branded, minimal
):
    report, project, pack, renders, pack_dir = inputs
    pack["views"][0].update(notes=["Detailed source explanation."], party_lines=2)
    report_path = tmp_path / "build.json"
    render_path = tmp_path / "render.json"
    report_path.write_text(json.dumps(report))
    render_path.write_text(json.dumps(renders[0]))
    (pack_dir / "manifest.json").write_text(json.dumps(pack))
    originals = {p: sales.digest(p) for p in tmp_path.rglob("*") if p.is_file()}
    output = tmp_path / "sales.pdf"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sales",
            str(report_path),
            str(pack_dir),
            str(render_path),
            "--output",
            str(output),
            "--title",
            "Boligblok",
            "--subtitle",
            "Altaner og uderum",
            "--case-number",
            "STUDIE",
            "--date",
            "16. november 2026",
        ],
    )
    if minimal:
        sys.argv += ["--minimal"]
    if branded:
        logo = tmp_path / "logo.png"
        Image.new("RGBA", (200, 30), (30, 90, 40, 255)).save(logo)
        sys.argv += [
            "--logo-light",
            str(logo),
            "--logo-dark",
            str(logo),
            "--company",
            "Fixture company",
            "--address",
            "Example Street 10",
            "--revision",
            "P01",
        ]
    sales.main()
    with pymupdf.open(output) as doc:
        assert len(doc) == 3
        for page in doc:
            assert page.rect.width == pytest.approx(297 * sales.MM, abs=0.01)
            assert page.rect.height == pytest.approx(210 * sales.MM, abs=0.01)
        assert "Illustrativt studie" in doc[0].get_text()
        assert "1:100" in doc[2].get_text()
        assert bool(doc[2].get_images()) == branded
        assert "STUDIE" in doc[2].get_text()
        assert ("Detailed source explanation." in doc[2].get_text()) == (not minimal)
        assert ("Illustrativt studie" in doc[2].get_text()) == (not minimal)
        assert ("Røde streg-prik-linjer" in doc[2].get_text()) == (not minimal)
        assert "Stuen" in doc[2].get_text()
        assert "16. november 2026" in doc[2].get_text()
        assert ("GRUNDLAG" in doc[0].get_text()) == (not minimal)
        if branded:
            assert "P01" in doc[0].get_text()
            assert ("Fixture company" in doc[0].get_text()) == (not minimal)
            assert "Example Street 10" in doc[2].get_text()
        # Measure the actual composed vector, not only sidecar claims.
        measured = [
            d
            for d in doc[2].get_drawings()
            if d["color"] is not None and d["color"][0] == pytest.approx(0.1)
        ]
        assert len(measured) == 1
        assert measured[0]["rect"].width / sales.MM * 100 == pytest.approx(3600, abs=0.01)
    sidecar = json.loads(output.with_suffix(".json").read_text())
    assert sidecar["minimal"] == minimal
    assert sidecar["drawings"][0]["factor"] == 1
    if branded:
        assert sidecar["branding"]["logo_dark"]["sha256"] == sales.digest(logo)
        assert sidecar["revision_label"] == "P01"
    assert sidecar["sha256"] == sales.digest(output)
    assert all(sales.digest(p) == sha for p, sha in originals.items())
    with pytest.raises(ValueError, match="already exists"):
        sales.main()


def test_saved_vectors_retain_geometry_and_balcony_dimensions():
    from tetragon.sales_vectors import saved_sales_svg

    geometry = '<g class="projection" transform="scale(.01)"><path d="M0 0 L3600 0"/></g>'
    dim = '<path class="dimension" d="M0 0 L10 0"/>' * 3
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm">'
        + geometry
        + dim
        + '<text>10000 overall</text><text x="10" y="20">Living</text>'
        + dim
        + "<text>3600</text>"
        + '<path class="party-line" stroke="red" d="M1 1 L2 2"/>'
        + '<path class="door-swing" data-host-role="interior"/>'
        + '<path class="door-swing" data-host-role="exterior"/>'
        + '<g class="presentation-frame"/><text class="annotation-note">Provisional</text></svg>'
    )
    drawing = dict(kind="plan", position_mm=1000, annotations=[dict(kind="dimension")])
    project = dict(
        elements=[], storeys=[dict(id="ground", elevation_mm=0)], rooms=[dict(name="Living")]
    )
    output, notes = saved_sales_svg(svg, drawing, project, views.unframe)
    root = ET.fromstring(output)
    assert notes == ["Provisional"]
    # Sales plans carry no room names or areas (user, 2026-11-19), so no label and no backing.
    assert sum(e.get("class") == "room-label-backing" for e in root.iter()) == 0
    assert not any((e.text or "") == "Living" for e in root.iter())
    assert sum(e.get("class") == "dimension" for e in root.iter()) == 3
    assert sum(e.get("class") == "party-line" for e in root.iter()) == 1
    assert [e.get("data-host-role") for e in root.iter() if e.get("class") == "door-swing"] == [
        "exterior"
    ]
    assert (
        next(e for e in root.iter() if e.get("class") == "projection").get("transform")
        == "scale(.01)"
    )
    with pytest.raises(ValueError, match="changed retained native geometry"):
        saved_sales_svg(svg, drawing, project, lambda s: s.replace("scale(.01)", "scale(.02)"))
    with pytest.raises(ValueError, match="unexpected dimensions"):
        saved_sales_svg(svg, {**drawing, "annotations": []}, project, views.unframe)


def test_sales_export_rejects_output_inside_immutable_build(tmp_path, monkeypatch):
    source = tmp_path / "build"
    source.mkdir()
    report = tmp_path / "report.json"
    report.write_text(json.dumps(dict(directory=str(source))))
    monkeypatch.setattr(sys, "argv", ["export_sales_views", str(report), str(source / "sales")])
    with pytest.raises(ValueError, match="outside the immutable build"):
        views.main()
    assert not (source / "sales").exists()


def test_sales_export_stops_on_an_invalid_profile_before_writing(tmp_path, monkeypatch):
    report = tmp_path / "build.json"
    report.write_text(json.dumps(dict(directory=str(tmp_path / "build"))))
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps(dict(sales_views=dict(wall_color="beige"))))
    argv = ["export_sales_views", str(report), str(tmp_path / "sales"), "--profile", str(profile)]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="sales_views.wall_color"):
        views.main()
    assert not (tmp_path / "sales").exists()


def test_saved_attic_plan_without_room_labels_keeps_balcony_dimensions():
    from tetragon.sales_vectors import saved_sales_svg

    dim = '<path class="dimension" d="M0 0 L10 0"/>' * 3
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        + dim
        + "<text>10000 overall</text>"
        + dim
        + "<text>1735</text>"
        + '<path class="door-swing" data-host-role="exterior"/>'
        + dim
        + "<text>2800</text>"
        + dim
        + "<text>1300</text></svg>"
    )
    drawing = dict(kind="plan", position_mm=1000, annotations=[dict(kind="dimension")] * 2)
    project = dict(elements=[], storeys=[dict(id="attic", elevation_mm=0)], rooms=[])
    output, _ = saved_sales_svg(svg, drawing, project, views.unframe)
    root = ET.fromstring(output)
    assert sum(e.get("class") == "dimension" for e in root.iter()) == 6
    assert [e.text for e in root.iter() if e.tag.endswith("}text")] == ["2800", "1300"]


def test_saved_roof_plan_retains_surfaces_and_explicit_dimensions():
    from tetragon.sales_vectors import saved_sales_svg

    surface = '<g class="surface" data-element="roof"><path d="M0 0 L10 0 L5 5 Z"/></g>'
    dim = '<path class="dimension" d="M0 0 L10 0"/>' * 3
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        + surface
        + dim
        + "<text>6000 overall</text>"
        + dim
        + '<text>2400</text><text class="annotation-address">10</text></svg>'
    )
    drawing = dict(kind="plan", plan_mode="roof", annotations=[dict(kind="dimension")])
    output, _ = saved_sales_svg(svg, drawing, {}, views.unframe)
    root = ET.fromstring(output)
    assert sum(e.get("class") == "dimension" for e in root.iter()) == 3
    # Roof plans keep their street numbers (a deck audit asked for them).
    assert [e.text for e in root.iter() if e.tag.endswith("}text")] == ["2400", "10"]
    with pytest.raises(ValueError, match="changed retained native geometry"):
        saved_sales_svg(svg, drawing, {}, lambda s: s.replace("L5 5", "L5 7"))
    with pytest.raises(ValueError, match="unexpected dimensions"):
        saved_sales_svg(svg, {**drawing, "annotations": []}, {}, views.unframe)
    # A dimension string (Revit's continuous dimension) keeps a line and ticks per segment.
    string = dict(kind="dimension", points=[[0, 0, 0], [1200, 0, 0], [6000, 0, 0]])
    chained = svg.replace("<text>2400</text>", "<text>2400</text>" + dim + "<text>4800</text>")
    output, _ = saved_sales_svg(chained, {**drawing, "annotations": [string]}, {}, views.unframe)
    assert sum(e.get("class") == "dimension" for e in ET.fromstring(output).iter()) == 6


@pytest.mark.parametrize("tall", [False, True])
def test_simple_pack_has_only_renders_floorplans_and_facades(inputs, tmp_path, monkeypatch, tall):
    report, project, pack, renders, pack_dir = inputs
    if tall:
        with pymupdf.open() as source:
            page = source.new_page(width=420 * sales.MM, height=297 * sales.MM)
            page.draw_rect(
                pymupdf.Rect(100, 100, 100 + 36 * sales.MM, 100 + 154 * sales.MM),
                color=(0.1, 0.2, 0.3),
            )
            source.save(pack_dir / "tall.pdf")
        pack["views"][0].update(file="tall.pdf", sha256=sales.digest(pack_dir / "tall.pdf"))
    for id, kind, detail in [
        ("facade", "elevation", False),
        ("cut", "section", False),
        ("balcony", "plan", True),
    ]:
        pack["views"].append(
            {**pack["views"][0], "id": id, "kind": kind, "detail": detail, "title": id}
        )
    (pack_dir / "manifest.json").write_text(json.dumps(pack))
    rp, image = tmp_path / "report.json", tmp_path / "render.json"
    rp.write_text(json.dumps(report))
    image.write_text(json.dumps(renders[0]))
    output = tmp_path / "simple.pdf"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sales",
            str(rp),
            str(pack_dir),
            str(image),
            "--output",
            str(output),
            "--title",
            "Case",
            "--subtitle",
            "Address",
            "--case-number",
            "1234",
            "--date",
            "2026-11-17",
            "--simple",
        ],
    )
    sales.main()
    with pymupdf.open(output) as doc:
        assert len(doc) == 3  # one render, a floor plan and a facade; no cover
        assert all(tuple(p.rect)[2:] == (960, 540) for p in doc)
        assert "ALTANOPLÆG" not in "".join(p.get_text() for p in doc)
        assert "1:100" in doc[1].get_text() and "1234" in doc[2].get_text()
        assert "cut" not in doc[2].get_text()
        for page in [doc[1], doc[2]]:
            measured = [
                d
                for d in page.get_drawings()
                if d["color"] is not None and d["color"][0] == pytest.approx(0.1)
            ]
            assert len(measured) == 1
            assert measured[0]["rect"].width / sales.MM * 100 == pytest.approx(3600, abs=0.01)
            if tall:
                assert measured[0]["rect"].height / sales.MM == pytest.approx(154, abs=0.01)
                assert all(
                    not measured[0]["rect"].intersects(pymupdf.Rect(b[:4]))
                    for b in page.get_text("blocks")
                )
            assert not any(
                d["fill"] == pytest.approx(sales.PANEL.rgb())
                for d in page.get_drawings()
                if d["fill"]
            )
    sidecar = json.loads(output.with_suffix(".json").read_text())
    assert sidecar["simple"] is True
    assert [d["view_id"] for d in sidecar["drawings"]] == ["plan", "facade"]


def test_simple_floor_plans_name_their_level_once(inputs, tmp_path, monkeypatch):
    # A cut floor plan's page title is its storey, top left where every page title sits: "use
    # the top left of the deck always for floor level instead of including on the plan as it
    # becomes inconsistent" (user, 2026-11-23). The drawing carries no level tag (sales_vectors),
    # so the level is on the page once, whatever the view's own title says. The roof plan and the
    # facades keep their titles.
    report, project, pack, renders, pack_dir = inputs
    project.update(
        storeys=[
            dict(id="f0", name="Stuen", elevation_mm=0),
            dict(id="f1", name="1. sal", elevation_mm=3000),
        ],
        drawings=[
            dict(id="plan_f1", kind="plan", position_mm=4200),
            dict(id="plan_roof", kind="plan", position_mm=16000, plan_mode="roof"),
            dict(id="facade", kind="elevation", position_mm=0),
        ],
    )
    (Path(report["directory"]) / "project.json").write_text(json.dumps(project))
    pack["source_project_sha256"] = sales.digest(Path(report["directory"]) / "project.json")
    plan = pack["views"][0]
    pack["views"] = [
        {**plan, "id": "plan_f1", "title": "Plan over 1. sal - med nye altaner"},
        {**plan, "id": "plan_roof", "title": "Tagplan"},
        {**plan, "id": "facade", "kind": "elevation", "title": "Gårdfacade med nye altaner"},
    ]
    (pack_dir / "manifest.json").write_text(json.dumps(pack))
    rp, image = tmp_path / "report.json", tmp_path / "render.json"
    rp.write_text(json.dumps(report))
    image.write_text(json.dumps(renders[0]))
    output = tmp_path / "simple.pdf"
    argv = ["sales", str(rp), str(pack_dir), str(image), "--output", str(output), "--title", "Case"]
    argv += ["--subtitle", "Address", "--case-number", "1234", "--date", "2026-11-23", "--simple"]
    monkeypatch.setattr(sys, "argv", argv)
    sales.main()
    with pymupdf.open(output) as doc:
        assert len(doc) == 4
        (level,) = doc[1].search_for("1. sal")
        assert "Plan over" not in doc[1].get_text()
        (roof,) = doc[2].search_for("Tagplan")
        (facade,) = doc[3].search_for("Gårdfacade med nye altaner")
        # The same place and size on every page: the top left.
        assert level.x0 == pytest.approx(roof.x0, abs=0.1) == pytest.approx(facade.x0, abs=0.1)
        assert level.y1 == pytest.approx(roof.y1, abs=0.1) == pytest.approx(facade.y1, abs=0.1)
        assert level.height == pytest.approx(roof.height, abs=0.1)
        assert level.x0 < doc[1].rect.width * 0.1 and level.y1 < doc[1].rect.height * 0.15


def test_light_plan_changes_only_wall_graphics():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><path class="cut" data-element="wall" d="M0 0L10 0" fill="#45483f" stroke="#202b30"/><path class="material-hatch" d="M1 1L2 2"/><path class="party-line" d="M1 0L9 0" stroke="red" stroke-dasharray="3 1 .5 1"/><text>2800</text></svg>'
    before, after = ET.fromstring(svg), ET.fromstring(views.light_plan(svg))
    assert [e.get("d") for e in before] == [e.get("d") for e in after]
    assert [e.get("data-element") for e in before] == [e.get("data-element") for e in after]
    assert after[0].get("fill") == "#ffffff"
    assert ET.tostring(before[2]) == ET.tostring(after[2])
    assert before[-1].text == after[-1].text == "2800"


def test_light_plan_keeps_the_light_window_symbol_weights():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><path class="cut" data-element="w" data-role="window-frame" d="M0 0L1 0" fill="#ffffff" stroke-width=".13"/><path class="cut" data-element="w" data-role="window-glass" d="M0 1L1 1" fill="#ffffff" stroke-width=".09"/><path class="cut" data-element="wall" d="M0 0L10 0" stroke-width=".45"/></svg>'
    after = ET.fromstring(views.light_plan(svg))
    assert [e.get("stroke-width") for e in after] == [".13", ".09", ".25"]


def test_default_wordmark_draws_the_tetragon_mark_and_graphite_name():
    """The mark is the stepped pyramid drawn flat on a rounded graphite square, the name
    graphite (the owner, 2026-12-12); it had been white L shapes on blue, the name blue."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "sales_wordmark", Path(__file__).resolve().parents[1] / "make_sales_booklet.py"
    )
    sales = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sales)

    class Canvas:
        def __init__(self):
            self.fills, self.strings, self.rects, self.paths = [], [], [], 0

        def setFillColor(self, color):  # noqa: N802 - ReportLab API
            self.fills.append(color.hexval().lower())

        def setFont(self, *args):  # noqa: N802
            pass

        def drawString(self, x, y, value):  # noqa: N802
            self.strings.append((value, self.fills[-1]))

        drawRightString = drawCentredString = drawString  # noqa: N815

        def rect(self, *args, **kwargs):
            self.rects.append(self.fills[-1])

        def roundRect(self, *args, **kwargs):  # noqa: N802
            self.rects.append(self.fills[-1])

        def beginPath(self):  # noqa: N802
            canvas = self

            class Path:
                def moveTo(self, *a):  # noqa: N802
                    pass

                def lineTo(self, *a):  # noqa: N802
                    pass

                def close(self):
                    canvas.paths += 1

            return Path()

        def drawPath(self, *args, **kwargs):  # noqa: N802
            pass

    canvas = Canvas()
    sales.wordmark(canvas, ("Helvetica", "Helvetica-Bold", "Helvetica"))
    assert canvas.rects == ["0x23272c"]  # the mark's rounded graphite square
    assert canvas.paths == 12  # four tiers, each a top and two sides
    assert canvas.strings == [("TETRAGON", "0x23272c")]
    dark = Canvas()
    sales.wordmark(dark, ("Helvetica", "Helvetica-Bold", "Helvetica"), dark=True)
    assert dark.strings == [("TETRAGON", "0xffffff")]


def test_exact_measure_flags_levels_and_dimensions_without_ca():
    assert views.exact_measure(dict(kind="level"))
    assert views.exact_measure(dict(kind="dimension"))
    assert not views.exact_measure(dict(kind="dimension", approximate=True))
    assert not views.exact_measure(dict(kind="party_line"))


def test_visual_only_pages_name_no_scale(inputs, tmp_path, monkeypatch):
    report, project, pack, renders, pack_dir = inputs
    rp, image = tmp_path / "report.json", tmp_path / "render.json"
    rp.write_text(json.dumps(report))
    image.write_text(json.dumps(renders[0]))
    argv = ["sales", str(rp), str(pack_dir), str(image), "--title", "Case", "--subtitle", "A"]
    argv += ["--case-number", "1234", "--date", "2026-11-18", "--simple", "--visual-only"]
    (pack_dir / "manifest.json").write_text(json.dumps(pack))
    monkeypatch.setattr(sys, "argv", argv + ["--output", str(tmp_path / "exact.pdf")])
    with pytest.raises(ValueError, match="--approximate-only"):
        sales.main()
    assert not (tmp_path / "exact.pdf").exists()
    (pack_dir / "manifest.json").write_text(json.dumps({**pack, "approximate_only": True}))
    output = tmp_path / "visual.pdf"
    monkeypatch.setattr(sys, "argv", argv + ["--output", str(output)])
    sales.main()
    with pymupdf.open(output) as doc:
        text = "".join(p.get_text() for p in doc)
        assert "1:100" not in text and sales.VISUAL_ONLY in doc[1].get_text()
    assert json.loads(output.with_suffix(".json").read_text())["visual_only"] is True


def test_ink_extent_includes_drawings_made_only_of_straight_lines():
    with pymupdf.open() as doc:
        page = doc.new_page(width=420 * sales.MM, height=297 * sales.MM)
        page.draw_rect(pymupdf.Rect(100, 100, 300, 200), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
        # A balcony drawn only as horizontal and vertical lines, below the filled shapes.
        page.draw_line((120, 260), (180, 260), color=(0, 0, 0), width=0.5)
        page.draw_line((120, 240), (120, 260), color=(0, 0, 0), width=0.5)
        clip = sales.ink_rect(page)
    assert clip.y1 >= 260 + 1.5 * sales.MM
    assert clip.x0 <= 100 - 1.5 * sales.MM + 1e-6


def test_light_plans_keep_partitions_grey_and_whiten_the_envelope():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<path class="cut" data-element="joined-walls" d="M0 0L10 0" fill="#45483f"/>'
        '<path class="cut" data-element="interior-walls" data-wall-class="interior" d="M0 5L10 5" fill="#a3a69e"/>'
        "</svg>"
    )
    root = ET.fromstring(views.light_plan(svg))
    envelope, partitions = [e for e in root if e.get("class") == "cut"]
    assert envelope.get("fill") == "#ffffff"
    assert partitions.get("fill") not in ("#ffffff", "white", "#a3a69e")


CONTACT = ["--sales-person", "Sælger Navn", "--sales-email", "salg@example.dk"]


def hero_argv(inputs, tmp_path, *extra, simple=True, name="hero.pdf"):
    report, project, pack, renders, pack_dir = inputs
    rp, rr = tmp_path / "report.json", tmp_path / "render.json"
    rp.write_text(json.dumps(report))
    rr.write_text(json.dumps(renders[0]))
    (pack_dir / "manifest.json").write_text(json.dumps(pack))
    argv = ["sales", str(rp), str(pack_dir), str(rr), "--output", str(tmp_path / name)]
    argv += ["--title", "AB Boligblok", "--subtitle", "Altaner mod gården"]
    argv += ["--case-number", "5799", "--date", "19.11.2026", "--revision", "P04"]
    argv += ["--address", "Eksempelvej 10-12"]
    return argv + (["--simple"] if simple else []) + list(extra)


@pytest.mark.parametrize("quality", [None, 0])
def test_renders_are_embedded_as_high_quality_jpeg(inputs, tmp_path, monkeypatch, quality):
    # Lossless renders made each deck 35-38 MB: nine 1920 x 1080 images, ASCII85 on top. A
    # 4:4:4 JPEG at quality 92 is about a seventh of that and visually the same; drawings stay
    # vectors. --jpeg-quality 0 keeps the lossless images.
    report, project, pack, renders, pack_dir = inputs
    photo = tmp_path / "photo.png"
    Image.effect_noise((960, 540), 40).convert("RGB").resize((1920, 1080)).save(photo)
    renders[0].update(image=str(photo), image_sha256=sales.digest(photo))
    extra = [] if quality is None else ["--jpeg-quality", str(quality)]
    argv = hero_argv(inputs, tmp_path, "--hero-cover", *CONTACT, *extra)
    monkeypatch.setattr(sys, "argv", argv)
    sales.main()
    with pymupdf.open(tmp_path / "hero.pdf") as doc:
        images = [
            x for x in range(1, doc.xref_length()) if doc.xref_get_key(x, "Subtype")[1] == "/Image"
        ]
        filters = {doc.xref_get_key(x, "Filter")[1] for x in images}
        assert all("ASCII85" not in f for f in filters)
        big = [x for x in images if int(doc.xref_get_key(x, "Width")[1]) >= 960]
        assert big
        if quality is None:
            assert all(doc.xref_get_key(x, "Filter")[1] == "/DCTDecode" for x in big)
            with Image.open(io.BytesIO(doc.xref_stream_raw(big[0]))) as jpeg:
                assert jpeg.format == "JPEG"
                assert jpeg.info.get("progressive", 0) == 0
                # 4:4:4: no chroma subsampling, so coloured edges stay sharp.
                assert {s[1:3] for s in jpeg.layer} == {(1, 1)}  # (id, h, v, table)
        else:
            assert all("DCT" not in doc.xref_get_key(x, "Filter")[1] for x in big)


@pytest.mark.parametrize("variant", sales.HERO_VARIANTS)
def test_hero_cover_carries_every_field_as_text(inputs, tmp_path, monkeypatch, variant):
    monkeypatch.setattr(sys, "argv", hero_argv(inputs, tmp_path, "--hero-cover", variant, *CONTACT))
    sales.main()
    with pymupdf.open(tmp_path / "hero.pdf") as doc:
        assert len(doc) == 3  # the cover, then the render and the floor plan as before
        cover = doc[0].get_text()
        assert "Stuen" in doc[2].get_text() and "Stuen" not in cover
    for value in ["AB Boligblok", "Eksempelvej 10-12", "5799", "19.11.2026"]:
        assert value in cover
    # Letter-spaced labels still extract as words.
    for label in ["SAGSNR.", "DATO", "SÆLGER", "KONTAKT"]:
        assert label in cover
    # The client asked for no revision on the front page (2026-11-20); the drawing pages keep it.
    assert "REVISION" not in cover and "P04" not in cover
    assert ("OPLÆG TIL NYE ALTANER" in cover) == (variant == "left")
    assert "Sælger Navn" in cover and "salg@example.dk" in cover
    sidecar = json.loads((tmp_path / "hero.json").read_text())
    assert sidecar["pages"] == 3
    assert sidecar["hero_cover"] == dict(
        variant=variant,
        render_id="render-1",
        sales_person="Sælger Navn",
        sales_email="salg@example.dk",
        sales_phone="",
        cover_only=False,
    )


def test_hero_cover_defaults_to_one_variant_and_prints_an_optional_phone(
    inputs, tmp_path, monkeypatch
):
    argv = hero_argv(inputs, tmp_path, *CONTACT, "--sales-phone", "+45 12 34 56 78")
    monkeypatch.setattr(sys, "argv", argv + ["--hero-cover"])
    sales.main()
    with pymupdf.open(tmp_path / "hero.pdf") as doc:
        assert "+45 12 34 56 78" in doc[0].get_text()
    sidecar = json.loads((tmp_path / "hero.json").read_text())
    assert sidecar["hero_cover"]["variant"] == sales.HERO_DEFAULT


@pytest.mark.parametrize("simple", [True, False])
@pytest.mark.parametrize("variant", sales.HERO_VARIANTS)
def test_hero_image_covers_the_full_page_without_distortion(
    inputs, tmp_path, monkeypatch, simple, variant
):
    argv = hero_argv(inputs, tmp_path, "--hero-cover", variant, *CONTACT, simple=simple)
    monkeypatch.setattr(sys, "argv", argv)
    sales.main()
    with pymupdf.open(tmp_path / "hero.pdf") as doc:
        page = doc[0]
        images = page.get_image_info()
        assert len(images) == 1  # the one hero raster; the fixture has no logo
        hero = images[0]
        bbox = pymupdf.Rect(hero["bbox"])
        assert bbox.x0 == pytest.approx(0, abs=0.01) and bbox.y0 == pytest.approx(0, abs=0.01)
        assert bbox.x1 == pytest.approx(page.rect.width, abs=0.01)
        assert bbox.y1 == pytest.approx(page.rect.height, abs=0.01)
        # Cropped, not stretched: the raster has the page's proportions.
        assert hero["width"] / hero["height"] == pytest.approx(
            page.rect.width / page.rect.height, rel=0.03
        )


def test_hero_reads_the_render_frame_up_from_the_bottom_as_blender_reports_it():
    # The render report's frame is Blender's camera view: u from the left, v up from the bottom.
    # A building lifted on the render (frame_lift) has its roof near the top while its base is
    # far from the bottom; reading v as from the top cut the roof off (render study, 2026-11-20).
    assert sales.building_box((0.1, 0.35, 0.9, 0.95)) == pytest.approx((0.1, 0.05, 0.9, 0.65))
    assert sales.building_box(None) == (0.0, 0.0, 1.0, 1.0)
    # A tall render cut to a wide page keeps the roof, with a little sky over it.
    box = sales.hero_crop((1000, 1000), (0.1, 0.35, 0.9, 0.95), 2.0)
    assert box[1] == pytest.approx(50 - 0.06 * 500) and box[3] - box[1] == pytest.approx(500)


def test_hero_crop_keeps_the_building_and_never_stretches():
    # A 16:9 render on an A4 page loses only sky or street beside the building.
    box = sales.hero_crop((1920, 1080), (0.05, 0.2, 0.40, 0.9), 297 / 210, focus=0.5)
    assert (box[2] - box[0]) / (box[3] - box[1]) == pytest.approx(297 / 210, rel=0.002)
    assert box[0] <= 0.05 * 1920 and box[2] >= 0.40 * 1920
    assert box[0] >= 0 and box[2] <= 1920 and box[1] == 0 and box[3] == 1080
    # Without framing, the crop is centred.
    centred = sales.hero_crop((1920, 1080), None, 297 / 210, focus=0.5)
    assert centred[0] == pytest.approx(1920 - centred[2], abs=1)


@pytest.fixture
def type_height_boxes():
    """Span boxes as tall as the type, not the font's line gap, so only real overlaps count."""
    pymupdf.TOOLS.set_small_glyph_heights(True)
    yield
    pymupdf.TOOLS.set_small_glyph_heights(False)


@pytest.mark.parametrize("variant", sales.HERO_VARIANTS)
def test_long_title_and_address_shrink_to_fit_the_cover(
    inputs, tmp_path, monkeypatch, variant, type_height_boxes
):
    argv = hero_argv(inputs, tmp_path, "--hero-cover", variant, *CONTACT)
    long_title = "Andelsboligforeningen Testgade og Prøvevej 6-10"
    long_address = "Testgade 6, 8 og 10 samt Prøvevej 118-124, 1850 Frederiksberg C"
    argv[argv.index("AB Boligblok")] = long_title
    argv[argv.index("Eksempelvej 10-12")] = long_address
    monkeypatch.setattr(sys, "argv", argv)
    sales.main()
    with pymupdf.open(tmp_path / "hero.pdf") as doc:
        page = doc[0]
        spans = [
            s
            for b in page.get_text("dict")["blocks"]
            for line in b.get("lines", [])
            for s in line["spans"]
        ]
        text = " ".join(s["text"] for s in spans)
        for word in long_title.split() + long_address.split():
            assert word in text
        inner = page.rect + (20, 20, -20, -20)
        assert all(inner.contains(pymupdf.Rect(s["bbox"])) for s in spans)
        title = [s for s in spans if s["text"] and s["text"] in long_title]
        assert max(s["size"] for s in title) < sales.HERO_TITLE_SIZE
        boxes = [pymupdf.Rect(s["bbox"]) for s in spans if s["text"].strip()]
        overlaps = [
            (a, b)
            for i, a in enumerate(boxes)
            for b in boxes[i + 1 :]
            if (a & b).get_area() > 0.15 * min(a.get_area(), b.get_area())
        ]
        assert not overlaps


@pytest.mark.parametrize(
    "drop, add, message",
    [
        ("--sales-person", [], "--sales-person"),
        ("--sales-email", [], "--sales-email"),
        (None, ["--sales-email", "salg(at)example.dk"], "e-mail"),
        (None, ["--sales-person", "   "], "--sales-person"),
        (None, ["--sales-phone", "ring til os"], "phone"),
    ],
)
def test_hero_cover_fails_clearly_without_real_contact_details(
    inputs, tmp_path, monkeypatch, drop, add, message
):
    argv = hero_argv(inputs, tmp_path, "--hero-cover", *CONTACT)
    if drop:
        i = argv.index(drop)
        del argv[i : i + 2]
    monkeypatch.setattr(sys, "argv", argv + add)
    with pytest.raises(ValueError, match=message):
        sales.main()
    assert not (tmp_path / "hero.pdf").exists() and not (tmp_path / "hero.json").exists()


@pytest.mark.parametrize("extra", [CONTACT, ["--cover-only"]])
def test_cover_options_need_the_hero_cover_flag(inputs, tmp_path, monkeypatch, extra):
    monkeypatch.setattr(sys, "argv", hero_argv(inputs, tmp_path, *extra))
    with pytest.raises(ValueError, match="--hero-cover"):
        sales.main()
    assert not (tmp_path / "hero.pdf").exists()


@pytest.mark.parametrize("simple", [True, False])
def test_booklet_is_unchanged_without_the_hero_cover_flag(inputs, tmp_path, monkeypatch, simple):
    def forbidden(*args, **kwargs):
        raise AssertionError("hero cover drawn without --hero-cover")

    monkeypatch.setattr(sales, "hero_cover", forbidden)
    monkeypatch.setattr(sys, "argv", hero_argv(inputs, tmp_path, simple=simple))
    sales.main()
    with pymupdf.open(tmp_path / "hero.pdf") as doc:
        assert len(doc) == (2 if simple else 3)
        if not simple:
            assert "ALTANOPLÆG" not in doc[0].get_text() and "SAGSNR." in doc[0].get_text()
    assert "hero_cover" not in json.loads((tmp_path / "hero.json").read_text())


def test_cover_only_writes_the_hero_cover_alone_for_an_assembled_deck(
    inputs, tmp_path, monkeypatch
):
    argv = hero_argv(inputs, tmp_path, "--hero-cover", "--cover-only", *CONTACT)
    monkeypatch.setattr(sys, "argv", argv)
    sales.main()
    with pymupdf.open(tmp_path / "hero.pdf") as doc:
        assert len(doc) == 1 and "Sælger Navn" in doc[0].get_text()
    sidecar = json.loads((tmp_path / "hero.json").read_text())
    assert sidecar["pages"] == 1 and sidecar["drawings"] == []
    assert sidecar["hero_cover"]["cover_only"] is True


def test_hero_bottom_fade_is_the_profiles_see_through_colour(tmp_path):
    # User, 2026-11-20: "make the color lighter and a little transparent still a gradient".
    from PIL import Image

    from tetragon import client_profile

    profile = tmp_path / "profile.json"
    profile.write_text(
        json.dumps(dict(booklet=dict(colors=dict(hero_fade="#2a4c6e", hero_fade_max=0.85))))
    )
    sales.apply_profile(client_profile.load(profile))
    assert (sales.HERO_FADE, sales.HERO_FADE_MAX) == ("#2a4c6e", 0.85)
    path = tmp_path / "render.png"
    Image.new("RGB", (1600, 900), (255, 255, 255)).save(path)
    out = sales.hero_raster(path, None, "bottom", 0.74)
    w, h = out.size
    top, bottom = out.getpixel((w // 2, 0)), out.getpixel((w // 2, h - 1))
    assert top == (255, 255, 255)  # still a gradient: the top is the plain render
    # At the bottom 85 % of the fade colour over the white render: the render still shows through.
    want = [round(0.85 * c + 0.15 * 255) for c in (0x2A, 0x4C, 0x6E)]
    assert all(abs(a - b) <= 2 for a, b in zip(bottom, want, strict=True))


def test_hero_lift_leaves_no_seam_where_the_render_ends(tmp_path):
    # Lifting the render into the sky left a strip at the bottom filled with the solid
    # fade colour; under the see-through fade it showed as a band. The strip continues the render.
    from PIL import Image

    path = tmp_path / "render.png"
    Image.new("RGB", (1600, 900), (255, 255, 255)).save(path)
    frame = (0.1, 0.0, 0.9, 0.7)  # roof 30 % from the top: the render is lifted 12 %
    out = sales.hero_raster(path, frame, "bottom", 0.74)
    w, h = out.size
    column = [out.getpixel((w // 2, y)) for y in range(h - round(0.2 * h), h)]
    steps = [
        max(abs(a - b) for a, b in zip(p, q, strict=True))
        for p, q in zip(column[:-1], column[1:], strict=True)
    ]
    assert max(steps) <= 3


def booklet_argv(inputs, tmp_path, *extra, name="deck.pdf"):
    report, project, pack, renders, pack_dir = inputs
    rp, rr = tmp_path / "report.json", tmp_path / "render.json"
    rp.write_text(json.dumps(report))
    rr.write_text(json.dumps(renders[0]))
    (pack_dir / "manifest.json").write_text(json.dumps(pack))
    argv = ["sales", str(rp), str(pack_dir), str(rr), "--output", str(tmp_path / name)]
    argv += ["--title", "Block", "--subtitle", "Courtyard", "--case-number", "42", "--date", "1.1"]
    return argv + list(extra)


def test_without_a_profile_the_deck_is_tetragons_neutral_one(inputs, tmp_path, monkeypatch):
    from tetragon import client_profile

    monkeypatch.delenv(client_profile.ENV)
    monkeypatch.setattr(sys, "argv", booklet_argv(inputs, tmp_path))
    sales.main()
    neutral = json.loads(client_profile.NEUTRAL.read_text())["booklet"]
    with pymupdf.open(tmp_path / "deck.pdf") as doc:
        cover = doc[0].get_text()
        for value in [
            "PROPOSAL FOR NEW BALCONIES",
            "CASE NO.",
            "PREPARED BY",
            "Illustrative study",
        ]:
            assert value in cover
        assert "SAGSNR." not in cover and "Illustrativt" not in cover
        assert "Balconies facing the garden" in doc[1].get_text()
        panel = HexColor(neutral["colors"]["panel"]).rgb()
        assert any(
            d["fill"] == pytest.approx(panel, abs=0.003) for d in doc[0].get_drawings() if d["fill"]
        )
        assert doc.metadata["title"] == "Block - sales proposal"
    assert json.loads((tmp_path / "deck.json").read_text())["status"] == "Illustrative study"


def kicker_profile(path, kicker, **booklet):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(booklet=dict(text=dict(kicker=kicker), **booklet))))
    return path


def cover_text(inputs, tmp_path, monkeypatch, *extra, name):
    monkeypatch.setattr(sys, "argv", booklet_argv(inputs, tmp_path, *extra, name=name))
    sales.main()
    with pymupdf.open(tmp_path / name) as doc:
        return doc[0].get_text()


def test_profile_comes_from_the_flag_then_the_environment_then_the_device(
    inputs, tmp_path, monkeypatch
):
    from tetragon import client_profile

    device = kicker_profile(tmp_path / "home/.config/tetragon/profiles/a.json", "DEVICE KICKER")
    (tmp_path / "home/.config/tetragon/profile.json").symlink_to("profiles/a.json")
    flag = kicker_profile(tmp_path / "flag-profile.json", "FLAG KICKER")
    monkeypatch.delenv(client_profile.ENV)
    assert "DEVICE KICKER" in cover_text(inputs, tmp_path, monkeypatch, name="device.pdf")
    monkeypatch.setenv(
        client_profile.ENV, str(kicker_profile(tmp_path / "env-profile.json", "ENV KICKER"))
    )
    assert "ENV KICKER" in cover_text(inputs, tmp_path, monkeypatch, name="env.pdf")
    text = cover_text(inputs, tmp_path, monkeypatch, "--profile", str(flag), name="flag.pdf")
    assert "FLAG KICKER" in text and device.exists()


def test_profile_supplies_fonts_logos_and_wording_that_flags_override(
    inputs, tmp_path, monkeypatch
):
    import reportlab
    from reportlab.pdfbase import pdfmetrics

    fonts = tmp_path / "profile/fonts"
    fonts.mkdir(parents=True)
    vera = Path(reportlab.__file__).parent / "fonts"
    for weight, file in (("Regular", "Vera.ttf"), ("Bold", "VeraBd.ttf"), ("Light", "Vera.ttf")):
        (fonts / f"Fixture-{weight}.ttf").write_bytes((vera / file).read_bytes())
    Image.new("RGBA", (200, 30), (30, 90, 40, 255)).save(tmp_path / "profile/logo.png")
    profile = tmp_path / "profile/client.json"
    profile.write_text(
        json.dumps(
            dict(
                booklet=dict(
                    company="Profile Company",
                    font=dict(directory="fonts"),
                    logos=dict(light="logo.png", dark="logo.png"),
                    text=dict(status="Profile status", note="Profile note."),
                )
            )
        )
    )
    monkeypatch.setattr(sys, "argv", booklet_argv(inputs, tmp_path, "--profile", str(profile)))
    sales.main()
    sidecar = json.loads((tmp_path / "deck.json").read_text())
    assert sidecar["font"] == "SalesFixtureRegular" and "SalesFixtureRegular" in (
        pdfmetrics.getRegisteredFontNames()
    )
    assert sidecar["branding"]["logo_dark"]["file"] == "logo.png"
    assert (sidecar["company"], sidecar["status"]) == ("Profile Company", "Profile status")
    with pymupdf.open(tmp_path / "deck.pdf") as doc:
        assert "Profile note." in doc[0].get_text() and doc[2].get_images()
    flags = ["--profile", str(profile), "--company", "", "--status", "Flag status"]
    monkeypatch.setattr(sys, "argv", booklet_argv(inputs, tmp_path, *flags, name="flags.pdf"))
    sales.main()
    sidecar = json.loads((tmp_path / "flags.json").read_text())
    assert (sidecar["company"], sidecar["status"]) == ("", "Flag status")


def test_a_font_directory_needs_one_family_or_the_profiles_name_for_it(tmp_path):
    import reportlab

    vera = (Path(reportlab.__file__).parent / "fonts/Vera.ttf").read_bytes()
    for family in ("One", "Two Words"):
        for weight in ("Regular", "Bold", "Light"):
            (tmp_path / f"{family.replace(' ', '')}-{weight}.ttf").write_bytes(vera)
    with pytest.raises(ValueError, match="2 families"):
        sales.register_fonts(tmp_path)
    assert sales.register_fonts(tmp_path, "Two Words")[1] == "SalesTwoWordsBold"


def test_plan_clearance_uses_printed_text_and_turns(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((100, 150), "Existing guard", fontsize=9)
    page.insert_text((150, 155), "1000", fontsize=9, rotate=90)
    page.insert_text((300, 155), "2000", fontsize=9, rotate=90)
    hits = sales.plan_label_clearance(page, page.rect)
    assert len(hits) == 1
    assert {hits[0]["a"], hits[0]["b"]} == {"Existing guard", "1000"}
    assert sales.plan_label_clearance(page, pymupdf.Rect(200, 0, 400, 200)) == []


def test_diagonal_tick_through_note_blocks_strict_publication(inputs, tmp_path, monkeypatch):
    _, _, pack, _, directory = inputs
    plan = directory / "plan.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((100, 150), "Existing guard", fontsize=9)
    page.draw_line((146, 148), (152, 142))
    doc.save(plan)
    pack["views"][0]["sha256"] = sales.digest(plan)
    monkeypatch.setattr(sys, "argv", booklet_argv(inputs, tmp_path, "--strict-plan-labels"))
    with pytest.raises(ValueError, match="plan label clearance"):
        sales.main()
    assert not (tmp_path / "deck.pdf").exists()


def test_adjacent_dimensions_on_one_baseline_remain_separate():
    source = pymupdf.open()
    sheet = source.new_page()
    sheet.insert_text((100, 100), "1000", fontsize=9)
    x = 101 + pymupdf.get_text_length("1000", fontsize=9)
    sheet.insert_text((x, 100), "2000", fontsize=9)
    booklet = pymupdf.open()
    page = booklet.new_page()
    page.show_pdf_page(page.rect, source, 0)
    assert sales.plan_label_clearance(page, page.rect) == [
        dict(a="1000", b="2000", clearance_mm=0.35)
    ]


def test_unframing_keeps_pitch_backing_on_dark_roofs():
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 297">
      <rect width="420" height="297" fill="white"/>
      <rect x="12" y="13" width="8" height="3.3" fill="white" stroke="none"/>
      <text class="slope-label" x="16" y="15">40°</text>
    </svg>"""
    root = ET.fromstring(views.unframe(svg))
    assert [e.get("width") for e in root if e.tag.endswith("rect")] == ["8"]
