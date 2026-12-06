"""Immutable, hashed render assets. Import local data only; Blender never downloads assets."""

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from tetragon.models import ID, Model
from tetragon.storage import atomic_json, contained, safe_id

# A checkout's pack specs (scripts/fetch_render_assets.py); absent in an installed wheel.
SPECS = Path(__file__).resolve().parents[2] / "render-packs"


class MaterialMaps(Model):
    albedo: str
    normal: str | None = None
    roughness: str | None = None
    displacement: str | None = None
    repeat_m: tuple[
        Annotated[float, Field(gt=0, le=100)], Annotated[float, Field(gt=0, le=100)]
    ] = (2, 2)
    bump_m: Annotated[float, Field(ge=0, le=0.05)] = 0.003


class AssetPack(Model):
    id: ID
    environment: str | None = None
    # A second HDRI that only reflections see (RenderOptions.street_reflections), e.g. a street.
    reflection_environment: str | None = None
    # "plaster" maps rendered facades and partitions; "paving" the courtyard and street ground.
    materials: dict[
        Literal["brick", "tile", "deck", "concrete", "grass", "gravel", "plaster", "paving"],
        MaterialMaps,
    ] = Field(default_factory=dict, max_length=8)
    attribution: str = Field(min_length=1, max_length=4000)
    license: str = Field(min_length=1, max_length=200)


def manifest_spec(manifest):
    """The AssetPack a stored manifest describes. Optional fields added later (such as
    reflection_environment) are absent from older manifests, which stay valid."""
    return AssetPack.model_validate(
        {k: manifest[k] for k in AssetPack.model_fields if k in manifest}
    )


def asset_root(workspace):
    root = contained(workspace.root, workspace.root / "render-assets")
    root.mkdir(exist_ok=True)
    return root


def import_pack(workspace, spec):
    spec = AssetPack.model_validate(spec)
    root = asset_root(workspace)
    final = contained(root, root / spec.id)
    if final.exists():
        raise ValueError("Render asset pack already exists; use a new ID")
    total = 0
    with tempfile.TemporaryDirectory(prefix=".importing-", dir=root) as stage_name:
        stage = Path(stage_name)
        manifest = spec.model_dump()
        files = {}

        def copy(source, environment=False):
            nonlocal total
            path = Path(source).expanduser().resolve()
            if not any(path.is_relative_to(r) for r in workspace.source_roots):
                raise ValueError("Render asset is outside allowed source roots")
            if not path.is_file():
                raise ValueError("Render asset must be a regular file")
            extension = path.suffix.lower()
            allowed = {".hdr", ".exr"} if environment else {".png", ".jpg", ".jpeg"}
            if extension not in allowed or path.stat().st_size > 64 * 1024 * 1024:
                raise ValueError("Unsupported render asset format or file exceeds 64 MiB")
            data = path.read_bytes()
            valid = (
                data.startswith((b"#?RADIANCE", b"#?RGBE"))
                if extension == ".hdr"
                else data.startswith(b"\x76\x2f\x31\x01")
                if extension == ".exr"
                else data.startswith(b"\x89PNG\r\n\x1a\n")
                if extension == ".png"
                else data.startswith(b"\xff\xd8\xff")
            )
            if not valid:
                raise ValueError("Render asset signature does not match its format")
            total += len(data)
            if total > 256 * 1024 * 1024:
                raise ValueError("Render asset pack exceeds 256 MiB")
            digest = hashlib.sha256(data).hexdigest()
            name = digest + extension
            (stage / name).write_bytes(data)
            files[name] = {"sha256": digest, "bytes": len(data)}
            return name

        if spec.environment:
            manifest["environment"] = copy(spec.environment, True)
        if spec.reflection_environment:
            manifest["reflection_environment"] = copy(spec.reflection_environment, True)
        for maps in manifest["materials"].values():
            for channel in ("albedo", "normal", "roughness", "displacement"):
                if maps[channel]:
                    maps[channel] = copy(maps[channel])
        if not files:
            raise ValueError("Render asset pack is empty")
        manifest["files"] = files
        manifest["schema_version"] = 1
        atomic_json(stage / "manifest.json", manifest)
        stage.rename(final)
    return {
        "id": spec.id,
        "files": len(files),
        "bytes": sum(f["bytes"] for f in files.values()),
        "directory": str(final),
        "license": spec.license,
    }


def pack_status(root, specs=None):
    """Each pack installed in `root` (a workspace's render-assets) or specified in `specs` (default
    the checkout's): "ok" when every file it lists matches its SHA-256, else what is wrong. Read-only."""
    specs = SPECS if specs is None else specs
    ids = {p.stem for p in specs.glob("*.json")} if specs.is_dir() else set()
    if root.is_dir():
        ids |= {p.name for p in root.iterdir() if not p.name.startswith(".") and p.is_dir()}
    status = {}
    for pack_id in sorted(ids):
        folder = root / pack_id
        if not folder.is_dir():
            status[pack_id] = "missing"
            continue
        try:
            files = json.loads((folder / "manifest.json").read_text())["files"]
            damaged = [
                name
                for name, record in files.items()
                if Path(name).name != name
                or not (folder / name).is_file()
                or (folder / name).stat().st_size != record["bytes"]
                or hashlib.sha256((folder / name).read_bytes()).hexdigest() != record["sha256"]
            ]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            status[pack_id] = "unreadable manifest"
            continue
        status[pack_id] = (
            f"{len(damaged)} of {len(files)} files missing or changed" if damaged else "ok"
        )
    return status


def stage_pack(workspace, pack_id, stage):
    safe_id(pack_id)
    source = contained(asset_root(workspace), asset_root(workspace) / pack_id)
    path = contained(source, source / "manifest.json")
    if path.stat().st_size > 64 * 1024:
        raise ValueError("Render manifest exceeds limit")
    manifest = json.loads(path.read_text())
    # Validate editable metadata before using any paths or passing it to Blender.
    spec = manifest_spec(manifest)
    if spec.id != pack_id or manifest.get("schema_version") != 1:
        raise ValueError("Render asset pack identity/version mismatch")
    files = manifest["files"]
    # At most both environments and four maps for each of the eight material roles.
    if not isinstance(files, dict) or len(files) > 2 + 8 * 4:
        raise ValueError("Invalid render asset manifest")
    target = stage / "assets"
    target.mkdir()
    expected = [e for e in (spec.environment, spec.reflection_environment) if e]
    expected += [
        getattr(m, k)
        for m in spec.materials.values()
        for k in ("albedo", "normal", "roughness", "displacement")
        if getattr(m, k)
    ]
    total = 0
    for name in set(expected):
        file = contained(source, source / name)
        record = files[name]
        size = file.stat().st_size
        total += size
        if size > 64 * 1024 * 1024 or total > 256 * 1024 * 1024:
            raise ValueError("Render asset exceeds size limit")
        if Path(name).name != name:
            raise ValueError("Invalid render asset filename")
        data = file.read_bytes()
        if hashlib.sha256(data).hexdigest() != record["sha256"] or len(data) != record["bytes"]:
            raise ValueError("Render asset hash mismatch")
        (target / name).write_bytes(data)
    return manifest
