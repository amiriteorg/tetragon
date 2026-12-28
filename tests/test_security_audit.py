"""Regression tests for security and trust-boundary audit findings."""

import json
import os
import subprocess
import tomllib
from datetime import date
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from PIL import Image

from tetragon.client_profile import load as load_profile
from tetragon.config import Settings
from tetragon.google_maps import GoogleMaps
from tetragon.models import Project
from tetragon.providers import DanishData, ProviderError, _outline, redact_payload
from tetragon.rendering import render, render_series
from tetragon.service import Tetragon
from tetragon.storage import Workspace, atomic_json


def _make_mesh_build(ws: Workspace, project: Project, build_id: str = "20260101T000000-deadbeef"):
    ws.save(project)
    source = ws.project_dir(project.id) / "builds" / build_id
    source.mkdir(parents=True, exist_ok=True)
    atomic_json(
        source / "render-mesh.json",
        {"project_id": project.id, "project_revision": 0, "meshes": []},
    )
    atomic_json(
        source / "report.json",
        {
            "project_revision": 0,
            "build_id": build_id,
            "exports": ["building.FCStd", "building.ifc"],
        },
    )
    (source / "building.FCStd").write_bytes(b"PK\x03\x04stub")
    (source / "building.ifc").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
    return source


def test_ortho_ground_image_outside_workspace_is_rejected(tmp_path, project):
    outside = tmp_path / "secret.png"
    Image.new("RGB", (32, 32), (255, 0, 0)).save(outside)
    ws = Workspace(tmp_path / "ws")
    build_dir = _make_mesh_build(ws, project)
    opts = {
        "width": 320,
        "height": 240,
        "samples": 8,
        "keep_scene": False,
        "ortho_ground_image": str(outside),
        "ortho_ground_extent_m": [-20, -20, 20, 20],
    }
    with patch("tetragon.rendering.find_blender", return_value=Path("/fake/blender")):
        with pytest.raises(ValueError, match="workspace"):
            render(ws, project.id, build_dir.name, opts)
        with pytest.raises(ValueError, match="workspace"):
            render_series(ws, project.id, build_dir.name, opts, shots=[{}])


def test_build_id_path_traversal_and_glob_rejected(tmp_path, project):
    ws = Workspace(tmp_path / "ws")
    build_dir = _make_mesh_build(ws, project, "b1")
    settings = Settings(workspace=ws.root, credentials_dir=tmp_path / "creds")
    service = Tetragon(settings)

    with pytest.raises(ValueError):
        service.existing_build(project.id, "../builds/b1", ["fcstd", "ifc"])
    with pytest.raises(ValueError):
        service.package(project.id, build_id="../builds/b1")
    assert build_dir.is_dir(), "traversal build_id must never delete an immutable build"

    with pytest.raises(ValueError):
        service.audit_build(project.id, build_id="../builds/b1")
    with pytest.raises(ValueError):
        service.get_audit_findings(project.id, build_id="b1*")


def test_audit_build_does_not_leak_api_keys_to_freecad(tmp_path, project, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    build_dir = _make_mesh_build(ws, project, "20260101T000000-deadbeef")
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "SECRET_DF_KEY")
    monkeypatch.setenv("TETRAGON_DATAFORSYNINGEN_TOKEN", "SECRET_DS_TOKEN")
    monkeypatch.setenv("TETRAGON_GOOGLE_MAPS_API_KEY", "SECRET_GMAPS_KEY")
    monkeypatch.setenv("UNRELATED_HOST_SECRET", "SECRET_HOST_VAL")
    fake_fc = tmp_path / "freecad-python"
    fake_fc.write_text("#!/bin/sh\n")
    settings = Settings(
        workspace=ws.root, freecad_python=fake_fc, credentials_dir=tmp_path / "creds"
    )
    service = Tetragon(settings)

    seen_env = {}

    def fake_run(cmd, *, env=None, **kwargs):
        seen_env.update(env or {})
        out_path = Path(cmd[3])
        out_path.write_text(
            json.dumps(
                {
                    "geometry_validated": 1,
                    "intersection_scan": {"status": "clear", "pairs": 0, "findings": []},
                }
            )
        )
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with patch("subprocess.run", side_effect=fake_run):
        service.audit_build(project.id, build_id=build_dir.name)

    for leaked in (
        "TETRAGON_DATAFORDELER_API_KEY",
        "TETRAGON_DATAFORSYNINGEN_TOKEN",
        "TETRAGON_GOOGLE_MAPS_API_KEY",
        "UNRELATED_HOST_SECRET",
    ):
        assert leaked not in seen_env, f"{leaked} leaked into FreeCAD audit subprocess"


def test_render_compare_pdf_rasterise_sanitizes_env(tmp_path, monkeypatch):
    from tetragon import render_compare

    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "SECRET_DF_KEY")
    monkeypatch.setenv("TETRAGON_GOOGLE_MAPS_API_KEY", "SECRET_GMAPS_KEY")
    pdf = tmp_path / "sheet.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    seen_env = {}

    def fake_run(cmd, *, env=None, **kwargs):
        seen_env["passed"] = env
        # Write expected output png
        if "--out" in cmd:
            out_png = Path(cmd[cmd.index("--out") + 1])
        else:
            out_png = Path(cmd[-1] + ".png")
        Image.new("RGB", (8, 8), (10, 20, 30)).save(out_png)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with patch("tetragon.render_compare.shutil.which", side_effect=["/usr/bin/pdftoppm", None]):
        with patch("tetragon.render_compare.subprocess.run", side_effect=fake_run):
            img = render_compare._rasterise_pdf(pdf)
    assert img.size == (8, 8)
    assert seen_env["passed"] is not None
    assert "TETRAGON_DATAFORDELER_API_KEY" not in seen_env["passed"]
    assert "TETRAGON_GOOGLE_MAPS_API_KEY" not in seen_env["passed"]


def test_google_maps_streams_and_rejects_oversized_and_unicode_region(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_GOOGLE_MAPS_API_KEY", "test-key")
    settings = Settings(workspace=tmp_path, credentials_dir=tmp_path / "creds")
    chunks_yielded = 0

    class HugeStream(httpx.SyncByteStream):
        def __iter__(self):
            nonlocal chunks_yielded
            for _ in range(20):
                chunks_yielded += 1
                yield b"a" * (1024 * 1024)

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=HugeStream()))
    gmaps = GoogleMaps(settings, transport=transport)
    with pytest.raises(ProviderError, match="10 MB"):
        gmaps._get("https://maps.googleapis.com/maps/api/geocode/json", {"address": "x"})
    assert chunks_yielded < 20, "must stream and abort before reading entire oversized body"

    with pytest.raises(ValueError, match="two-letter"):
        gmaps.geocode("Rådhuspladsen 1", region="æø")


def test_providers_xml_redacts_encoded_key_and_empty_multipolygon(tmp_path, monkeypatch):
    secret = "abc+def/ghi=123"
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", secret)
    settings = Settings(workspace=tmp_path, credentials_dir=tmp_path / "creds")
    xml_body = (
        '<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0">'
        "<note>url=https://wfs.datafordeler.dk/?apiKey=abc%2Bdef%2Fghi%3D123&amp;raw=abc+def/ghi=123</note>"
        "</wfs:FeatureCollection>"
    )
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=xml_body))
    data = DanishData(settings, transport=transport)
    text = data._request("datafordeler", "https://wfs.datafordeler.dk/test", xml=True)
    assert "abc%2Bdef" not in text
    assert secret not in text

    cleaned = redact_payload(
        {"url": "https://maps.googleapis.com/maps/api/geocode/json?address=a&key=ANOTHER_SECRET"},
        secret,
    )
    assert "ANOTHER_SECRET" not in cleaned["url"]
    assert redact_payload("plain", "") == "plain"
    assert (
        _outline({"geometry": {"type": "MultiPolygon", "coordinates": []}, "properties": {}})
        is None
    )


def test_client_profile_blocks_format_attribute_traversal_and_nan(tmp_path):
    bad_fmt = tmp_path / "bad_fmt.json"
    bad_fmt.write_text(
        json.dumps(
            {
                "booklet": {
                    "text": {"document_title": "{title.__class__.__mro__}"},
                }
            }
        )
    )
    with pytest.raises(ValueError, match="document_title"):
        load_profile(bad_fmt)

    bad_nan = tmp_path / "bad_nan.json"
    bad_nan.write_text('{"drawings": {"accent_width_mm": NaN}}')
    with pytest.raises(ValueError):
        load_profile(bad_nan)


def test_config_handles_empty_timeout_and_bad_credential_dir_or_file(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_BUILD_TIMEOUT_S", "")
    s = Settings(workspace=tmp_path, credentials_dir=tmp_path / "creds")
    assert s.build_timeout_s == 300

    creds = tmp_path / "creds"
    creds.mkdir(mode=0o700)
    key_dir = creds / "datafordeler.key"
    key_dir.mkdir(mode=0o700)
    os.chmod(key_dir, 0o700)
    monkeypatch.delenv("TETRAGON_DATAFORDELER_API_KEY", raising=False)
    with pytest.raises(ValueError):
        s.credential("datafordeler")


def test_the_pillow_exception_still_holds():
    """pip-audit and osv-scanner ignore CVE-2026-137940: ImageMath in Pillow 13.0.0 and older can crash.

    No fixed version exists yet. The exception is safe while Tetragon doesn't use ImageMath, and has to go with the
    first newer Pillow.
    """
    root = Path(__file__).parents[1]
    used = [
        path.relative_to(root).as_posix()
        for folder in ("src", "freecad", "scripts")
        for path in (root / folder).rglob("*")
        if path.suffix in {".py", ".FCMacro"} and "ImageMath" in path.read_text(encoding="utf-8")
    ]
    assert used == []
    assert version("pillow") == "13.0.0", (
        "Remove the CVE-2026-137940 exception if this Pillow has the fix"
    )
    accepted = tomllib.loads((root / "osv-scanner.toml").read_text(encoding="utf-8"))
    assert list(accepted) == ["IgnoredVulns"]
    assert [v["id"] for v in accepted["IgnoredVulns"]] == ["GHSA-rr9w-vmjp-9cg9"]
    assert accepted["IgnoredVulns"][0]["ignoreUntil"] <= date(2027, 3, 31)
