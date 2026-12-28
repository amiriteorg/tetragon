"""Local configuration. Credentials never belong in project JSON or MCP arguments."""

import os
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    workspace: Path = field(
        default_factory=lambda: Path(
            os.environ.get("TETRAGON_WORKSPACE", str(Path.home() / "Documents/Tetragon"))
        )
    )
    source_roots: tuple[Path, ...] = field(
        default_factory=lambda: tuple(
            Path(p) for p in os.environ.get("TETRAGON_SOURCE_ROOTS", "").split(os.pathsep) if p
        )
    )
    freecad_python: Path | None = field(
        default_factory=lambda: (
            Path(os.environ["TETRAGON_FREECAD_PYTHON"])
            if os.environ.get("TETRAGON_FREECAD_PYTHON")
            else None
        )
    )
    # FreeCAD worker limit; engine.build accepts 60-3600 s. Large buildings may need more.
    build_timeout_s: int = field(
        default_factory=lambda: int(os.environ.get("TETRAGON_BUILD_TIMEOUT_S") or "300")
    )
    credentials_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get("TETRAGON_CREDENTIALS_DIR", str(Path.home() / ".config/tetragon"))
        )
    )

    def credential(self, provider: str) -> str:
        if provider not in ("datafordeler", "dataforsyningen", "google_maps"):
            raise ValueError("Unknown credential provider")
        env = (
            "TETRAGON_"
            + provider.upper()
            + ("_TOKEN" if provider == "dataforsyningen" else "_API_KEY")
        )
        value = os.environ.get(env, "")
        if not value:
            if self.credentials_dir.is_symlink():
                raise ValueError("Credentials directory must not be a symlink")
            if self.credentials_dir.exists() and (
                stat.S_IMODE(self.credentials_dir.stat().st_mode) & 0o022
            ):
                raise ValueError("Credentials directory must not be group- or world-writable")
            path = self.credentials_dir / (provider + ".key")
            if not path.exists():
                raise ValueError(
                    f"Missing {provider} credential. Run tetragon configure-key {provider}"
                )
            if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
                raise ValueError(
                    f"{provider} key file must be a private regular file (mode 0600), not a symlink"
                )
            value = path.read_text().strip()
        if not value or "\n" in value or "\r" in value:
            raise ValueError(f"Invalid {provider} key format")
        return value

    def find_freecad(self) -> Path | None:
        if self.freecad_python:
            return self.freecad_python if self.freecad_python.is_file() else None
        for path in [
            Path("/Applications/FreeCAD.app/Contents/Resources/bin/python"),
            Path.home() / "Applications/FreeCAD.app/Contents/Resources/bin/python",
            Path.home() / "Library/Application Support/Tetragon/runtime/freecad-python",
        ]:
            if path.is_file():
                return path
        return None

    def status(self) -> dict:
        providers = {}
        for name in ("datafordeler", "dataforsyningen"):
            try:
                self.credential(name)
                providers[name] = "configured (not yet tested)"
            except ValueError:
                providers[name] = "missing or insecure key file"
        executable = self.find_freecad()
        # What decides output quality on a new device beyond FreeCAD and the keys.
        from tetragon import client_profile
        from tetragon.cloud import CloudStore
        from tetragon.render_assets import pack_status
        from tetragon.rendering import find_blender

        blender = find_blender()
        profile = client_profile.describe()
        packs = pack_status(self.workspace / "render-assets")
        try:
            cloud_remotes = CloudStore(self.credentials_dir).list_remotes()
        except Exception:
            cloud_remotes = []
        volume = self.workspace
        while not volume.exists() and volume != volume.parent:
            volume = volume.parent
        free_gb = round(shutil.disk_usage(volume).free / 1e9, 1)
        # Optional keys: their absence only disables a feature, so it is not a warning.
        optional = {}
        for name in ("google_maps",):
            try:
                self.credential(name)
                optional[name] = "configured (not yet tested)"
            except ValueError:
                optional[name] = "not configured"
        warnings = [
            f"{name} key: {state}" for name, state in providers.items() if "missing" in state
        ]
        if not executable:
            warnings.append("FreeCAD Python not found: builds are unavailable")
        if not blender:
            warnings.append("Blender not found: renders are unavailable (set TETRAGON_BLENDER)")
        if "error" in profile:
            warnings.append(f"client profile does not load: {profile['error']}")
        elif profile["source"].startswith("neutral"):
            warnings.append("no client profile installed: sales decks use the neutral profile")
        warnings += [
            f"render pack {pack_id}: {state} (scripts/fetch_render_assets.py rebuilds it)"
            for pack_id, state in packs.items()
            if state != "ok"
        ]
        # One build-and-render revision of a large building takes a few GB.
        if free_gb < 10:
            warnings.append(f"{free_gb} GB free on the workspace volume")
        return {
            "workspace": str(self.workspace),
            "freecad_python": str(executable) if executable else None,
            "providers": providers,
            "optional_providers": optional,
            "cloud_remotes": cloud_remotes,
            "platforms": "macOS/Linux",
            "transport": "MCP stdio",
            "blender": str(blender) if blender else None,
            "client_profile": profile,
            "render_packs": packs,
            "disk_free_gb": free_gb,
            "warnings": warnings,
        }
