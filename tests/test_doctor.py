"""`tetragon doctor`: what a new device still lacks for full-quality output."""

import json

import pytest

from tetragon import client_profile
from tetragon.config import Settings
from tetragon.render_assets import import_pack, pack_status
from tetragon.storage import Workspace


@pytest.fixture(autouse=True)
def bare_device(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv(client_profile.ENV, raising=False)
    monkeypatch.setenv("TETRAGON_BLENDER", str(tmp_path / "no-blender"))


def pack(tmp_path, pack_id="summer"):
    (tmp_path / "ws").mkdir()
    ws = Workspace(tmp_path / "ws")
    for name in ("brick.png", "paving.png"):
        (tmp_path / "ws" / name).write_bytes(b"\x89PNG\r\n\x1a\n" + name.encode())
    import_pack(
        ws,
        dict(
            id=pack_id,
            materials=dict(
                brick=dict(albedo=str(tmp_path / "ws" / "brick.png")),
                paving=dict(albedo=str(tmp_path / "ws" / "paving.png")),
            ),
            attribution="Test fixture",
            license="CC0",
        ),
    )
    return tmp_path / "ws" / "render-assets"


def test_render_packs_are_checked_file_by_file(tmp_path):
    root = pack(tmp_path)
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "summer.json").write_text("{}")
    (specs / "street.json").write_text("{}")
    assert pack_status(root, specs) == {"street": "missing", "summer": "ok"}

    manifest = json.loads((root / "summer" / "manifest.json").read_text())
    first = sorted(manifest["files"])[0]
    data = (root / "summer" / first).read_bytes()
    (root / "summer" / first).write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    assert pack_status(root, specs)["summer"] == "1 of 2 files missing or changed"
    (root / "summer" / first).unlink()
    assert pack_status(root, specs)["summer"] == "1 of 2 files missing or changed"

    manifest["files"]["../outside.png"] = manifest["files"].pop(sorted(manifest["files"])[1])
    (root / "summer" / "manifest.json").write_text(json.dumps(manifest))
    assert pack_status(root, specs)["summer"] == "2 of 2 files missing or changed"
    (root / "summer" / "manifest.json").write_text("not json")
    assert pack_status(root, specs)["summer"] == "unreadable manifest"


def test_no_workspace_and_no_specs_is_no_packs(tmp_path):
    assert pack_status(tmp_path / "none", tmp_path / "none") == {}


def test_the_client_profile_in_effect_is_reported(tmp_path, monkeypatch):
    assert client_profile.describe() == {
        "path": str(client_profile.NEUTRAL),
        "source": "neutral (no device profile installed)",
    }
    device = client_profile.device_default()
    device.parent.mkdir(parents=True)
    device.write_text("{}")
    assert client_profile.describe() == {"path": str(device), "source": "device default"}
    broken = tmp_path / "broken.json"
    broken.write_text("{")
    monkeypatch.setenv(client_profile.ENV, str(broken))
    described = client_profile.describe()
    assert (described["path"], described["source"]) == (str(broken), client_profile.ENV)
    assert described["error"]


def test_doctor_names_what_a_bare_device_lacks(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_CREDENTIALS_DIR", str(tmp_path / "keys"))
    settings = Settings(workspace=tmp_path / "missing" / "ws")
    report = settings.status()
    # The original keys keep their meaning.
    assert report["providers"] == {
        "datafordeler": "missing or insecure key file",
        "dataforsyningen": "missing or insecure key file",
    }
    assert {"workspace", "freecad_python", "platforms", "transport"} <= set(report)
    assert report["blender"] is None
    assert report["client_profile"]["source"].startswith("neutral")
    assert report["disk_free_gb"] >= 0
    warnings = "\n".join(report["warnings"])
    for expected in (
        "datafordeler key",
        "dataforsyningen key",
        "Blender not found",
        "no client profile installed",
    ):
        assert expected in warnings
    # Every pack the checkout specifies is reported, and missing here.
    assert report["render_packs"] and set(report["render_packs"].values()) == {"missing"}


def test_doctor_is_quiet_about_what_is_in_place(tmp_path, monkeypatch):
    root = pack(tmp_path)
    blender = tmp_path / "blender"
    blender.write_text("")
    monkeypatch.setenv("TETRAGON_BLENDER", str(blender))
    device = client_profile.device_default()
    device.parent.mkdir(parents=True)
    device.write_text("{}")
    monkeypatch.setattr("tetragon.render_assets.SPECS", tmp_path / "no-specs")
    report = Settings(workspace=root.parent).status()
    assert report["blender"] == str(blender)
    assert report["render_packs"] == {"summer": "ok"}
    assert not [w for w in report["warnings"] if "Blender" in w or "profile" in w or "pack" in w]
