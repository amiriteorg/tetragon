"""The proposal package (Tetragon.package), with FreeCAD's build and audit stood in for."""

import hashlib
import json
import zipfile
from pathlib import Path

from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import ATTRIBUTION, Tetragon


def stand_in(service, tmp_path, calls):
    """Builds that write the files a FreeCAD build exports, and an audit without clashes."""

    def build(project_id, formats, design=None):
        calls.append(formats)
        directory = tmp_path / "builds" / f"b{len(calls)}"
        directory.mkdir(parents=True)
        names = ["building.FCStd", "building.ifc"]
        if "pdf" in formats:
            project = service.workspace.load(project_id)
            names += [d.id + ".pdf" for d in project.drawings] + ["drawing-set.pdf"]
        for name in names:
            (directory / name).write_bytes(name.encode())
        return {
            "build_id": f"b{len(calls)}",
            "exports": [str(directory / n) for n in names],
            "warnings": ["1 elements use estimated geometry; not survey verified"],
        }

    def audit(project_id, build_id=None, **_):
        return {"status": "ok", "pairs_checked": 3, "clash_count": 0, "build_id": build_id}

    service.build = build
    service.audit_build = audit


def test_a_package_holds_the_model_sheets_schedules_and_a_manifest(tmp_path, project_data):
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    project = Project.model_validate(project_data)
    service.workspace.save(project)
    loaded = service.workspace.load(project.id)
    reference = service.workspace.attach_bytes(
        loaded, b'{"a": 1}', "bbr.json", "api", "Registry snapshot"
    )
    service.workspace.save(loaded, expected_revision=loaded.revision)
    calls = []
    stand_in(service, tmp_path, calls)
    result = service.package(project.id)
    # The standard views were added first, so the build made the drawing set.
    assert "pdf" in calls[0] and service.workspace.load(project.id).drawings
    folder = Path(result["directory"])
    names = set(result["files"])
    assert {"building.ifc", "building.FCStd", "drawing-set.pdf"} <= names
    assert any(n.startswith("sheets/") and n.endswith(".pdf") for n in names)
    assert {"schedules/wall.csv", "schedules/window.csv", "building-schedule.json"} <= names
    assert (folder / "schedules" / "window.csv").read_text().startswith("Window Schedule")
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["audit"]["clash_count"] == 0
    assert manifest["project"]["revision"] == service.workspace.load(project.id).revision
    assert manifest["sources"] == [
        {"name": "bbr.json", "kind": "api", "sha256": reference.sha256, "note": "Registry snapshot"}
    ]
    assert manifest["attribution"] == [ATTRIBUTION]
    assert sum(manifest["evidence"].values()) == len(project.elements)
    for name, entry in manifest["files"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == entry["sha256"]
    readme = (folder / "README.txt").read_text()
    assert "Clash audit: 0 clashes in 3 pairs." in readme and "survey" in readme
    with zipfile.ZipFile(result["zip"]) as bundle:
        inside = {Path(n).relative_to(result["build_id"]).as_posix() for n in bundle.namelist()}
    assert inside == names | {"manifest.json", "README.txt"}


def test_a_phased_package_holds_each_phases_sheets_and_schedules(tmp_path, project_data):
    """Revit's phasing in the package: the window demolished, a new door put in. The sheets
    are the proposal's (A-), the building as it stands (E-) and the demolition plans and
    facades (D-: New Construction, Show Previous + Demo); the schedules are the proposal's,
    and the building as it stood has its own; the manifest names each phase's elements."""
    project_data["elements"][1]["phase_demolished"] = "new"
    project_data["elements"].append(
        {"kind": "door", "id": "door", "storey": "ground", "host": "wall", "offset_mm": 3500,
         "width_mm": 900, "height_mm": 2100, "phase_created": "new"}
    )  # fmt: skip
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    project = Project.model_validate(project_data)
    service.workspace.save(project)
    stand_in(service, tmp_path, [])
    result = service.package(project.id)
    drawings = {d.id: d for d in service.workspace.load(project.id).drawings}
    assert drawings["existing_plan_ground"].phase == "existing"
    assert drawings["existing_plan_ground"].sheet_number == "E-101"
    assert drawings["existing_facade_y_minus"].sheet_number == "E-203"
    demolition = drawings["demolition_plan_ground"]
    assert (demolition.phase, demolition.phase_filter) == ("new", "show_previous_demo")
    assert demolition.sheet_number == "D-101" and demolition.title == "Ground - plan - demolition"
    assert not any(id.startswith(("existing_section", "demolition_site")) for id in drawings)
    names = set(result["files"])
    assert {"schedules/wall.csv", "schedules/door.csv"} <= names
    assert "schedules/window.csv" not in names  # demolished: not in the proposal
    assert {"schedules/existing/wall.csv", "schedules/existing/window.csv"} <= names
    assert "schedules/existing/door.csv" not in names
    folder = Path(result["directory"])
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["project"]["phases"] == {
        "existing": ["wall"], "demolished": ["window"], "new": ["door"]
    }  # fmt: skip
    schedule = json.loads((folder / "building-schedule.json").read_text())
    assert schedule["element_counts"] == {"wall": 1, "door": 1}


def test_a_package_without_sheets_has_no_drawing_set(tmp_path, project_data):
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    service.workspace.save(Project.model_validate(project_data))
    calls = []
    stand_in(service, tmp_path, calls)
    result = service.package(project_data["id"], sheets=False)
    assert calls == [["fcstd", "ifc"]]
    assert "drawing-set.pdf" not in result["files"]
    assert (
        json.loads((Path(result["directory"]) / "manifest.json").read_text())["attribution"] == []
    )


def test_the_package_scale_fits_every_view_on_the_paper(project_data):
    """A 6 x 4 m house fits A3 at 1:50; a 16 x 21 m block four storeys up needs 1:200 there
    (1:100 leaves 29 x 15 m of an A3 sheet) and fits A1 at 1:50."""
    from tetragon.service import _fitting_scale

    small = Project.model_validate(project_data)
    assert _fitting_scale(small, "A3") == 50
    block = dict(
        project_data,
        storeys=[
            {"id": f"l{k}", "name": f"L{k}", "elevation_mm": 3000 * k, "height_mm": 3000}
            for k in range(4)
        ],
        elements=[
            {
                "kind": "slab",
                "id": "s",
                "storey": "l0",
                "thickness_mm": 200,
                "base_mm": -200,
                "outline": [[0, 0], [16000, 0], [16000, 21000], [0, 21000]],
            },
        ],  # fmt: skip
    )
    block = Project.model_validate(block)
    assert _fitting_scale(block, "A3") == 200
    assert _fitting_scale(block, "A1") == 50  # A1 holds 33 x 21 m at 1:50


def test_a_package_carries_the_laser_scans_warnings(tmp_path, project_data):
    """The measurement's warnings (here an approximate roof) reach the manifest and the
    package's README, not only the result of outline-project."""
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    project = Project.model_validate(project_data)
    service.workspace.save(project)
    loaded = service.workspace.load(project.id)
    stand_in_roof = "No roof form fits the scan evenly: an approximate hipped roof stands in"
    service.workspace.attach_bytes(
        loaded, json.dumps({"warnings": [stand_in_roof]}).encode(), "dhm-heights.json", "api",
        "Heights from Danmarks Højdemodel",
    )  # fmt: skip
    service.workspace.save(loaded, expected_revision=loaded.revision)
    stand_in(service, tmp_path, [])
    result = service.package(project.id, sheets=False)
    assert f"Laser scan: {stand_in_roof}" in result["warnings"]
    folder = Path(result["directory"])
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["warnings"][0].startswith("1 elements use estimated geometry")
    assert f"Laser scan: {stand_in_roof}" in manifest["warnings"]
    assert f"Note: Laser scan: {stand_in_roof}" in (folder / "README.txt").read_text()


def test_plans_and_elevations_each_get_the_largest_scale_that_fits(project_data):
    """The 16 x 21 m block four storeys up: its plan needs 1:200 on A3 (21 m up the sheet),
    but its elevations and sections, 21 m across and 12 m up, fit at 1:100. The package's view
    set draws each at its own scale rather than every view at the plans'."""
    from tetragon.documentation import standard_views
    from tetragon.service import _fitting_scales

    block = dict(
        project_data,
        storeys=[
            {"id": f"l{k}", "name": f"L{k}", "elevation_mm": 3000 * k, "height_mm": 3000}
            for k in range(4)
        ],
        elements=[
            {"kind": "slab", "id": "s", "storey": "l0", "thickness_mm": 200, "base_mm": -200,
             "outline": [[0, 0], [16000, 0], [16000, 21000], [0, 21000]]},
            {"kind": "wall", "id": "w", "storey": "l0", "start": [0, 0], "end": [16000, 0],
             "height_mm": 3000, "thickness_mm": 360},
        ],
    )  # fmt: skip
    block = Project.model_validate(block)
    scales = _fitting_scales(block, "A3")
    assert scales == {"plan": 200, "elevation": 100}
    views = {v["kind"]: v["scale"] for v in standard_views(block, scales, "A3")}
    assert views == {"site": 200, "plan": 200, "elevation": 100, "section": 100}
    assert {v["scale"] for v in standard_views(block, 100, "A3")} == {100}


def test_a_package_names_the_plans_governing_the_site(tmp_path, project_data):
    """plandata.json's plans reach the manifest (planning) and the README, with their
    limits and documents; the plans' own text governs."""
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    project = Project.model_validate(project_data)
    service.workspace.save(project)
    loaded = service.workspace.load(project.id)
    plans = {
        "local_plans": [{"number": "123", "name": "Testkvarteret", "max_height_m": 12,
                         "max_storeys": 3, "plot_ratio_pct": None,
                         "document": "https://dokument.plandata.dk/20_1_test.pdf"}],
        "municipal_frameworks": [{"number": "1.B.2", "name": "Kommuneplan 2025",
                                  "plot_ratio_pct": 110, "max_storeys": 4,
                                  "max_height_m": None, "document": None}],
        "provenance": {"note": "the plan's own text governs"},
    }  # fmt: skip
    service.workspace.attach_bytes(
        loaded, json.dumps(plans).encode(), "plandata.json", "api", "Plandata.dk"
    )
    service.workspace.save(loaded, expected_revision=loaded.revision)
    stand_in(service, tmp_path, [])
    result = service.package(project.id, sheets=False)
    folder = Path(result["directory"])
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["planning"]["local_plans"][0]["number"] == "123"
    assert manifest["planning"]["municipal_frameworks"][0]["plot_ratio_pct"] == 110
    readme = (folder / "README.txt").read_text()
    assert (
        "Local plan 123 Testkvarteret (max 12 m, max 3 storeys): "
        "https://dokument.plandata.dk/20_1_test.pdf" in readme
    )
    assert "Municipal plan area 1.B.2 Kommuneplan 2025 (max 4 storeys, plot ratio 110%)" in readme
    assert "The plans' own text governs." in readme


def made_build(service, project_id, build_id, exports, revision=None, design=None):
    """A build on disk, as the engine leaves one: its files and its report."""
    directory = service.workspace.project_dir(project_id) / "builds" / build_id
    directory.mkdir(parents=True)
    for name in exports:
        (directory / name).write_bytes(name.encode())
    report = {"exports": exports, "warnings": [],
              "project_revision": service.workspace.load(project_id).revision if revision is None
              else revision}  # fmt: skip
    if design:
        report["design"] = design
    (directory / "report.json").write_text(json.dumps(report))


def test_a_package_of_an_existing_build_does_not_build_again(tmp_path, project_data):
    """address_to_package builds once, for its renders and its package both: the package is
    made of that build, its sheets already in it."""
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    project = Project.model_validate(project_data)
    service.workspace.save(project)
    assert service.standard_views(project.id) is True
    assert service.standard_views(project.id) is False  # it has them now
    drawings = [d.id for d in service.workspace.load(project.id).drawings]
    exports = ["building.FCStd", "building.ifc", "render-mesh.json", "drawing-set.pdf",
               *(d + ".pdf" for d in drawings)]  # fmt: skip
    made_build(service, project.id, "b1", exports)

    def build(*args, **kwargs):
        raise AssertionError("built again")

    service.build = build
    service.audit_build = lambda project_id, build_id=None, **_: {
        "status": "ok", "pairs_checked": 3, "clash_count": 0, "build_id": build_id}  # fmt: skip
    result = service.package(project.id, build_id="b1")
    assert result["build_id"] == "b1"
    assert {"building.ifc", "building.FCStd", "drawing-set.pdf"} <= set(result["files"])
    assert any(n.startswith("sheets/") for n in result["files"])


def test_an_existing_build_must_be_current_and_have_what_a_package_needs(tmp_path, project_data):
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    project = Project.model_validate(project_data)
    service.workspace.save(project)
    revision = service.workspace.load(project.id).revision
    made_build(service, project.id, "old", ["building.FCStd", "building.ifc"], revision - 1)
    made_build(service, project.id, "bare", ["building.FCStd", "render-mesh.json"])
    made_build(service, project.id, "other", ["building.FCStd", "building.ifc"],
               design={"s": "b"})  # fmt: skip
    for build_id, message in (("old", "not the current"), ("bare", "has no ifc"),
                              ("other", "another design"), ("none", "not found")):  # fmt: skip
        try:
            service.existing_build(project.id, build_id, ["fcstd", "ifc"])
        except ValueError as error:
            assert message in str(error), (build_id, error)
        else:
            raise AssertionError(build_id)


async def test_the_mcp_tool_packages_an_existing_build(tmp_path, project_data):
    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.server import create_server

    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    project = Project.model_validate(project_data)
    service.workspace.save(project)
    seen = {}

    def package(project_id, **kwargs):
        seen.update(kwargs)
        return {"project_id": project_id, "revision": 1, "zip": "p.zip", "directory": "p",
                "build_id": kwargs.get("build_id"), "clash_count": 0, "warnings": [],
                "files": []}  # fmt: skip

    service.package = package
    mcp = create_server(service)
    async with create_connected_server_and_client_session(mcp._mcp_server) as client:
        result = await client.call_tool("create_proposal_package",
                                        {"project_id": project.id, "build_id": "b7"})  # fmt: skip
    assert not result.isError, result.content
    assert seen["build_id"] == "b7"
