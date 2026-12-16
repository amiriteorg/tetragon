"""Regression tests for reliability, concurrency, atomicity, and subprocess safety."""

import json
from unittest.mock import patch

import pytest

from tetragon.config import Settings
from tetragon.engine import FreeCADError
from tetragon.errors import describe
from tetragon.jobs import Jobs
from tetragon.library import Family, FamilyLibrary
from tetragon.service import Tetragon
from tetragon.storage import ConflictError, Workspace, atomic_json


def test_describe_classifies_freecad_runtime_missing():
    info = describe(
        FreeCADError(
            "FreeCAD runtime missing. Set TETRAGON_FREECAD_PYTHON to FreeCAD's bundled Python."
        )
    )
    assert info["code"] == "freecad_missing"


def test_jobs_list_ignores_stray_json_files(tmp_path, project):
    settings = Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")
    service = Tetragon(settings)
    service.workspace.save(project)
    jobs = Jobs(service)
    jobs.root.mkdir(parents=True, exist_ok=True)
    (jobs.root / "stray-notes.json").write_text('{"note": "not a job"}')
    listed = jobs.list()
    assert listed == {"total": 0, "jobs": []}


def test_package_preserves_prior_package_on_render_failure(tmp_path, project):
    settings = Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")
    service = Tetragon(settings)
    service.workspace.save(project)
    build_id = "b1"
    build_dir = service.workspace.project_dir(project.id) / "builds" / build_id
    build_dir.mkdir(parents=True)
    atomic_json(
        build_dir / "report.json",
        {
            "project_revision": 0,
            "build_id": build_id,
            "exports": ["building.FCStd", "building.ifc", "render-mesh.json"],
        },
    )
    (build_dir / "building.FCStd").write_bytes(b"PK\x03\x04fcstd")
    (build_dir / "building.ifc").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
    atomic_json(
        build_dir / "render-mesh.json",
        {"project_id": project.id, "project_revision": 0, "meshes": []},
    )
    existing_pkg = service.workspace.project_dir(project.id) / "packages" / build_id
    existing_pkg.mkdir(parents=True)
    sentinel = existing_pkg / "README.txt"
    sentinel.write_text("previous valid package")
    existing_zip = existing_pkg.with_suffix(".zip")
    existing_zip.write_bytes(b"previous-zip")

    service.audit_build = lambda *a, **kw: {
        "status": "clear",
        "pairs_checked": 0,
        "clash_count": 0,
    }
    service.render = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Blender failed"))

    with pytest.raises(RuntimeError, match="Blender failed"):
        service.package(project.id, build_id=build_id, render=True)

    assert sentinel.is_file() and sentinel.read_text() == "previous valid package"
    assert existing_zip.is_file() and existing_zip.read_bytes() == b"previous-zip"


def test_bind_address_does_not_overwrite_address_json_on_save_conflict(tmp_path, project):
    settings = Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")
    service = Tetragon(settings)
    service.workspace.save(project)
    addr_path = service.workspace.project_dir(project.id) / "site-data" / "address.json"
    atomic_json(addr_path, {"site": {"address": "Original Street 1"}})

    service.data.address_detail = lambda dar_id: {
        "site": {
            "address": "Conflicting Street 2",
            "dar_id": dar_id,
            "origin_easting_m": 725000.0,
            "origin_northing_m": 6175000.0,
        }
    }
    with patch.object(service.workspace, "save", side_effect=ConflictError("race")):
        with pytest.raises(ConflictError):
            service.bind_address(project.id, "0a3f50a0-0000-0000-0000-000000000001", 0)

    assert json.loads(addr_path.read_text())["site"]["address"] == "Original Street 1"


def test_family_library_lock_does_not_collide_with_project_namespace(tmp_path):
    ws = Workspace(tmp_path / "ws")
    lib = FamilyLibrary(ws)
    fam = Family(
        id="custom_wall_test",
        name="Custom Wall",
        kind="wall",
        parameters={"thickness_mm": 240, "material": "brick"},
    )
    lib.save(fam, expected_revision=None)
    assert not (ws.root / "family_catalog").exists()
