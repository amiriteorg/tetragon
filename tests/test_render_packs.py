"""render-packs/ and scripts/fetch_render_assets.py: every pack file has a source, hash, license and
attribution; a fetch verifies each file, imports the pack as specified and then only re-verifies it."""

import ast
import hashlib
import importlib.util
import io
import json
import re
import zipfile
from pathlib import Path

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "fetch_render_assets", REPO / "scripts/fetch_render_assets.py"
)
fetch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch)
LIVE_PACKS = {
    "summer-pbr-v1",
    "summer-weathered-v1",
}


def recipes():
    # derive_render_maps.py needs NumPy, which the project does not; read its recipe names instead.
    tree = ast.parse((REPO / "scripts/derive_render_maps.py").read_text())
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "RECIPES")
    return {k.value for k in node.value.keys}


def test_specs_give_every_file_a_source_hash_license_and_attribution():
    paths = sorted((REPO / "render-packs").glob("*.json"))
    assert LIVE_PACKS <= {p.stem for p in paths}
    for path in paths:
        spec = fetch.load_spec(path)
        manifest = fetch.expected_manifest(spec)  # validates as the importer's AssetPack
        entries = [entry for _, _, entry in fetch.spec_files(spec)]
        assert set(manifest["files"]) == {fetch.file_name(e) for e in entries}
        stack = list(entries)
        while stack:
            entry = stack.pop()
            assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) and entry["bytes"] > 0
            assert entry["license"].strip() and entry["attribution"].strip()
            source = entry["source"]
            if source["type"] == "polyhaven":
                assert source["url"].startswith("https://dl.polyhaven.org/file/ph-assets/")
                assert source["url"].endswith(f"_{source['resolution']}.{source['format']}")
                assert source["asset"] in source["url"] and re.fullmatch(
                    r"[0-9a-f]{32}", source["md5"]
                )
            elif source["type"] == "ambientcg":
                assert source["url"] == f"https://ambientcg.com/get?file={source['archive']}"
                assert source["member"].startswith(source["asset"] + "_")
                assert re.fullmatch(r"[0-9a-f]{64}", source["archive_sha256"])
            else:
                assert source["type"] == "derived" and source["recipe"] in recipes()
                stack += source["inputs"]


def image(fmt, colour):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), colour).save(buffer, fmt)
    return buffer.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def entry(data, source):
    return dict(
        sha256=sha(data), bytes=len(data), source=source, license="CC0-1.0", attribution="test"
    )


def polyhaven(name, data):
    fmt = name.rsplit(".", 1)[1]
    return dict(
        type="polyhaven",
        asset="test",
        map="Diffuse",
        resolution="2k",
        format=fmt,
        url=f"https://dl.polyhaven.org/file/ph-assets/{name}",
        md5=hashlib.md5(data).hexdigest(),
    )


@pytest.fixture
def world(tmp_path):
    hdr = b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 1 +X 1\n\x00\x00\x00\x00"
    albedo, normal = image("JPEG", (200, 10, 10)), image("PNG", (128, 128, 255))
    member, derived = image("JPEG", (10, 200, 10)), image("PNG", (1, 2, 3))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("Paving_2K-JPG_Color.jpg", member)
        z.writestr("Paving_2K-JPG.usdc", b"unused")
    archive = buffer.getvalue()
    urls = {
        "https://dl.polyhaven.org/file/ph-assets/sky_4k.hdr": hdr,
        "https://dl.polyhaven.org/file/ph-assets/brick_diff_2k.jpg": albedo,
        "https://dl.polyhaven.org/file/ph-assets/brick_nor_gl_2k.png": normal,
        "https://ambientcg.com/get?file=Paving_2K-JPG.zip": archive,
    }
    albedo_entry = entry(albedo, polyhaven("brick_diff_2k.jpg", albedo))
    spec = dict(
        schema_version=1,
        id="test-pack",
        license="CC0-1.0",
        attribution="Test sources",
        environment=entry(hdr, polyhaven("sky_4k.hdr", hdr)),
        materials=dict(
            brick=dict(
                albedo=albedo_entry,
                normal=entry(normal, polyhaven("brick_nor_gl_2k.png", normal)),
                roughness=None,
                displacement=None,
                repeat_m=[1.2, 1.133],
                bump_m=0.003,
            ),
            paving=dict(
                albedo=entry(
                    member,
                    dict(
                        type="ambientcg",
                        asset="Paving",
                        archive="Paving_2K-JPG.zip",
                        url="https://ambientcg.com/get?file=Paving_2K-JPG.zip",
                        archive_sha256=sha(archive),
                        archive_bytes=len(archive),
                        member="Paving_2K-JPG_Color.jpg",
                    ),
                ),
                normal=None,
                roughness=entry(
                    derived,
                    dict(
                        type="derived", recipe="brick-p04", output="out.png", inputs=[albedo_entry]
                    ),
                ),
                displacement=None,
                repeat_m=[1.68, 1.12],
                bump_m=0.003,
            ),
        ),
    )
    calls = []

    def fetch_url(url, target, max_bytes):
        calls.append(url)
        assert len(urls[url]) <= max_bytes
        target.write_bytes(urls[url])

    def generate(recipe, out, inputs):
        calls.append(recipe)
        assert [p.read_bytes() for p in inputs] == [albedo]
        (out / "out.png").write_bytes(derived)

    workspace, downloads = tmp_path / "ws", tmp_path / "downloads"
    workspace.mkdir()
    downloads.mkdir()

    def run():
        fetcher = fetch.Fetcher(downloads, fetch_url, generate, log=lambda *_: None)
        return fetch.fetch([spec], workspace, downloads, fetcher=fetcher, log=lambda *_: None)

    return dict(spec=spec, urls=urls, calls=calls, workspace=workspace, run=run)


def test_fetch_imports_the_specified_pack_then_only_verifies_it(world):
    assert world["run"]() == {"test-pack": "imported"}
    pack = world["workspace"] / "render-assets/test-pack"
    expected = fetch.expected_manifest(world["spec"])
    assert (pack / "manifest.json").read_text() == fetch.manifest_text(expected)
    assert sorted(p.name for p in pack.iterdir()) == sorted([*expected["files"], "manifest.json"])
    # Each source once: the derived map's input is the brick albedo already downloaded.
    assert sorted(world["calls"]) == sorted([*world["urls"], "brick-p04"])
    world["calls"].clear()
    assert world["run"]() == {"test-pack": "present"}
    assert world["calls"] == []


def test_a_file_with_another_hash_fails_loudly_and_imports_nothing(world):
    bad = image("JPEG", (0, 0, 0))
    world["urls"]["https://dl.polyhaven.org/file/ph-assets/brick_diff_2k.jpg"] = bad
    albedo = world["spec"]["materials"]["brick"]["albedo"]
    albedo["source"]["md5"] = hashlib.md5(bad).hexdigest()  # served consistently, but not our file
    with pytest.raises(fetch.FetchError, match="SHA-256"):
        world["run"]()
    assert not (world["workspace"] / "render-assets/test-pack").exists()


def test_an_md5_that_disagrees_with_poly_haven_fails(world):
    world["spec"]["environment"]["source"]["md5"] = "0" * 32
    with pytest.raises(fetch.FetchError, match="MD5"):
        world["run"]()


def test_a_derived_map_that_does_not_reproduce_fails(world):
    world["spec"]["materials"]["paving"]["roughness"]["sha256"] = "0" * 64
    with pytest.raises(fetch.FetchError, match="SHA-256"):
        world["run"]()
    assert not (world["workspace"] / "render-assets/test-pack").exists()


def test_an_installed_pack_that_differs_stops_the_run_before_downloading(world):
    world["run"]()
    world["calls"].clear()
    pack = world["workspace"] / "render-assets/test-pack"
    name = fetch.file_name(world["spec"]["materials"]["brick"]["normal"])
    (pack / name).write_bytes((pack / name).read_bytes() + b"x")
    with pytest.raises(fetch.FetchError, match="SHA-256 mismatch"):
        world["run"]()
    manifest = json.loads((pack / "manifest.json").read_text())
    (pack / name).write_bytes((pack / name).read_bytes()[:-1])
    (pack / "manifest.json").write_text(
        json.dumps(dict(manifest, attribution="edited"), indent=2) + "\n"
    )
    with pytest.raises(fetch.FetchError, match="manifest differs"):
        world["run"]()
    assert world["calls"] == []
