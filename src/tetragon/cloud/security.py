"""SSRF guards, remote path containment, and private 0600 credential storage."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import stat
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tetragon.cloud.base import (
    PROVIDER_META,
    PROVIDERS,
    CloudAuthError,
    CloudRemote,
    CloudSecurityError,
)

REMOTE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
S3_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
S3_REGION_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")
GDRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

# Non-secret config keys allowed per provider; everything else is rejected so secrets
# can never be persisted accidentally inside remotes.json.
ALLOWED_CONFIG_KEYS: dict[str, frozenset[str]] = {
    provider: frozenset(meta["config_fields"]) for provider, meta in PROVIDER_META.items()
}
ALLOWED_SECRET_KEYS: dict[str, frozenset[str]] = {
    provider: frozenset(meta["auth_fields"]) for provider, meta in PROVIDER_META.items()
}


def validate_remote_name(name: str) -> str:
    cleaned = str(name or "").strip()
    if not REMOTE_NAME_RE.fullmatch(cleaned):
        raise CloudSecurityError(
            "Remote name must be 1–32 lowercase letters, digits, underscores or hyphens"
        )
    return cleaned


def validate_provider(provider: str) -> str:
    cleaned = str(provider or "").strip().lower()
    if cleaned not in PROVIDERS:
        raise CloudSecurityError(
            f"Unsupported cloud provider '{provider}'. Choose one of: {', '.join(PROVIDERS)}"
        )
    return cleaned


def normalize_remote_path(path: str, *, allow_empty: bool = True) -> str:
    """Normalize a cloud path to clean slash-separated segments; reject traversal and control chars."""
    raw = str(path or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise CloudSecurityError("Remote path is required")
    if len(raw) > 512:
        raise CloudSecurityError("Remote path exceeds 512 characters")
    if "\\" in raw or "\x00" in raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise CloudSecurityError("Remote path contains disallowed characters")
    parts = [seg for seg in raw.split("/") if seg]
    for seg in parts:
        if seg in (".", ".."):
            raise CloudSecurityError("Remote path must not contain '.' or '..' segments")
    if not parts and not allow_empty:
        raise CloudSecurityError("Remote path is required")
    return "/".join(parts)


def join_remote_path(prefix: str, path: str, *, allow_empty: bool = True) -> str:
    base = normalize_remote_path(prefix, allow_empty=True)
    sub = normalize_remote_path(path, allow_empty=allow_empty)
    if base and sub:
        return f"{base}/{sub}"
    return base or sub


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_endpoint_url(url: str, *, allow_private: bool = False, resolve: bool = True) -> str:
    """Validate an HTTPS base URL for S3 custom endpoints or Nextcloud, blocking SSRF targets.

    `resolve=False` leaves out where the host's name leads, for showing a remote without using it."""
    text = str(url or "").strip().rstrip("/")
    if not text or len(text) > 512:
        raise CloudSecurityError("Endpoint URL must be a non-empty HTTPS URL")
    parts = urlsplit(text)
    if parts.scheme != "https":
        raise CloudSecurityError("Endpoint URL must use https://")
    if not parts.hostname or parts.username or parts.password or "@" in parts.netloc:
        raise CloudSecurityError("Endpoint URL must not embed credentials")
    if parts.query or parts.fragment:
        raise CloudSecurityError("Endpoint URL must not include query strings or fragments")
    host = parts.hostname.lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        if not allow_private:
            raise CloudSecurityError("Endpoint host must not target local or link-local addresses")
    # Check IP literal directly first
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not allow_private and _is_forbidden_ip(literal):
            raise CloudSecurityError("Endpoint IP targets a private, loopback, or metadata range")
    elif resolve and not allow_private:
        try:
            infos = socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror:
            # Allow unresolved hostnames to fail cleanly on connect in offline/mock environments,
            # while still checking obvious metadata/internal suffixes above.
            infos = []
        for info in infos:
            addr = info[4][0]
            try:
                resolved = ipaddress.ip_address(addr.split("%")[0])
            except ValueError:
                continue
            if _is_forbidden_ip(resolved):
                raise CloudSecurityError(
                    "Endpoint hostname resolves to a private, loopback, or metadata address"
                )
    if parts.path and ".." in parts.path.split("/"):
        raise CloudSecurityError("Endpoint URL path must not contain '..'")
    # HTTP clients leave the default port out of the Host header, which S3 signs.
    return parts._replace(netloc=parts.netloc.removesuffix(":443")).geturl()


def sanitize_remote_config(
    provider: str,
    config: dict[str, Any] | None,
    *,
    allow_private: bool = False,
    resolve: bool = True,
) -> dict[str, Any]:
    """Validate and strip non-secret remote configuration for one provider."""
    provider = validate_provider(provider)
    raw = dict(config or {})
    allowed = ALLOWED_CONFIG_KEYS[provider]
    unknown = set(raw) - allowed
    if unknown:
        raise CloudSecurityError(
            f"Unsupported config fields for {provider}: {', '.join(sorted(unknown))}"
        )
    clean: dict[str, Any] = {}
    if provider == "dropbox":
        if raw.get("root_path"):
            clean["root_path"] = normalize_remote_path(str(raw["root_path"]))
    elif provider == "gdrive":
        folder_id = str(raw.get("root_folder_id") or "root").strip()
        if not GDRIVE_ID_RE.fullmatch(folder_id):
            raise CloudSecurityError("Google Drive root_folder_id contains invalid characters")
        clean["root_folder_id"] = folder_id
        if raw.get("drive_id"):
            drive_id = str(raw["drive_id"]).strip()
            if not GDRIVE_ID_RE.fullmatch(drive_id):
                raise CloudSecurityError("Google Drive drive_id contains invalid characters")
            clean["drive_id"] = drive_id
    elif provider == "s3":
        bucket = str(raw.get("bucket") or "").strip().lower()
        if not S3_BUCKET_RE.fullmatch(bucket):
            raise CloudSecurityError("S3 bucket name is invalid")
        region = str(raw.get("region") or "auto").strip().lower()
        if not S3_REGION_RE.fullmatch(region):
            raise CloudSecurityError("S3 region is invalid")
        clean["bucket"] = bucket
        clean["region"] = region
        if raw.get("endpoint"):
            clean["endpoint"] = validate_endpoint_url(
                str(raw["endpoint"]), allow_private=allow_private, resolve=resolve
            )
        elif region == "auto":
            raise CloudSecurityError(
                "AWS S3 needs the bucket's region, e.g. eu-north-1 "
                "('auto' is for an endpoint such as Cloudflare R2)"
            )
        if raw.get("prefix"):
            clean["prefix"] = normalize_remote_path(str(raw["prefix"]))
        if "path_style" in raw and raw["path_style"] is not None:
            clean["path_style"] = bool(raw["path_style"])
    elif provider == "nextcloud":
        if not raw.get("url"):
            raise CloudSecurityError("Nextcloud requires an HTTPS server url")
        clean["url"] = validate_endpoint_url(
            str(raw["url"]), allow_private=allow_private, resolve=resolve
        )
        if raw.get("root_path"):
            clean["root_path"] = normalize_remote_path(str(raw["root_path"]))
    return clean


def sanitize_secrets(provider: str, secrets: dict[str, Any] | None) -> dict[str, str]:
    provider = validate_provider(provider)
    raw = dict(secrets or {})
    allowed = ALLOWED_SECRET_KEYS[provider]
    unknown = set(raw) - allowed
    if unknown:
        raise CloudSecurityError(
            f"Unsupported secret fields for {provider}: {', '.join(sorted(unknown))}"
        )
    clean: dict[str, str] = {}
    for key, val in raw.items():
        if val is None:
            continue
        text = str(val).strip()
        if not text:
            continue
        if key != "service_account_json" and ("\n" in text or "\r" in text):
            raise CloudSecurityError(f"Secret field '{key}' must be a single line")
        clean[key] = text
    # Check minimum required auth fields per provider
    if provider == "dropbox":
        has_token = bool(clean.get("access_token"))
        has_refresh = bool(
            clean.get("refresh_token") and clean.get("app_key") and clean.get("app_secret")
        )
        if not (has_token or has_refresh):
            raise CloudAuthError(
                "Dropbox requires access_token, or refresh_token + app_key + app_secret"
            )
    elif provider == "gdrive":
        has_token = bool(clean.get("access_token"))
        has_refresh = bool(
            clean.get("refresh_token") and clean.get("client_id") and clean.get("client_secret")
        )
        has_sa = bool(clean.get("service_account_json"))
        if not (has_token or has_refresh or has_sa):
            raise CloudAuthError(
                "Google Drive requires access_token, refresh_token + client_id + client_secret, "
                "or service_account_json"
            )
    elif provider == "s3":
        if not (clean.get("access_key_id") and clean.get("secret_access_key")):
            raise CloudAuthError("S3 requires access_key_id and secret_access_key")
    elif provider == "nextcloud":
        if not (clean.get("username") and clean.get("password")):
            raise CloudAuthError("Nextcloud requires username and password (App Password)")
    return clean


def redact_secrets(text: str, secrets: dict[str, str] | None) -> str:
    """Strip any secret values before returning an error string."""
    out = str(text)
    for val in (secrets or {}).values():
        if val and len(val) >= 4:
            out = out.replace(val, "[REDACTED]")
    return out


def _atomic_write_private(path: Path, data: dict[str, Any], *, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise CloudSecurityError("Credentials directory must not be a symlink")
    if mode == 0o600:
        os.chmod(path.parent, 0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".tetragon-cloud-", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, allow_nan=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


class CloudStore:
    """Host-local storage for non-secret cloud remote metadata and private 0600 credentials.

    In desktop mode (`service_mode=False`), credentials live under `<credentials_dir>/cloud/<name>.json`
    with strict mode `0600`. In systemd service mode (`service_mode=True`, e.g. a web server's
    `tetragon-cloud@.service`), systemd mounts `LoadCredential` files read-only as `0440` directly
    under `CREDENTIALS_DIRECTORY` (named `remotes.json` and `cloud-<name>.json`).
    """

    def __init__(self, credentials_dir: Path, *, service_mode: bool = False):
        self.credentials_dir = credentials_dir.expanduser()
        self.service_mode = service_mode

    @property
    def remotes_file(self) -> Path:
        return self.credentials_dir / "remotes.json"

    def _secret_path(self, name: str) -> Path:
        safe = validate_remote_name(name)
        if self.service_mode:
            direct = self.credentials_dir / f"cloud-{safe}.json"
            if direct.exists():
                return direct
        return self.credentials_dir / "cloud" / f"{safe}.json"

    def _check_dir(self, directory: Path) -> None:
        if directory.is_symlink():
            raise CloudSecurityError("Credentials directory must not be a symlink")
        if directory.exists():
            bad_bits = 0o027 if self.service_mode else 0o022
            if stat.S_IMODE(directory.stat().st_mode) & bad_bits:
                raise CloudSecurityError("Credentials directory has insecure permissions")

    def _check_secret_file(self, path: Path) -> None:
        if path.is_symlink() or not path.is_file():
            raise CloudSecurityError("Cloud credential file must be a regular file, not a symlink")
        bad_bits = 0o027 if self.service_mode else 0o077
        if stat.S_IMODE(path.stat().st_mode) & bad_bits:
            expected = "0440 or 0600" if self.service_mode else "0600"
            raise CloudSecurityError(
                f"Cloud credential file must be private (mode {expected}), not group/world-accessible"
            )

    def _load_raw_remotes(self) -> dict[str, dict[str, Any]]:
        self._check_dir(self.credentials_dir)
        path = self.remotes_file
        if not path.exists():
            return {}
        if path.is_symlink() or not path.is_file():
            raise CloudSecurityError("remotes.json must be a regular file, not a symlink")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CloudSecurityError(f"Unreadable remotes.json: {type(exc).__name__}") from None
        if not isinstance(raw, dict):
            raise CloudSecurityError("remotes.json must be a JSON object")
        remotes = raw.get("remotes", raw)
        if not isinstance(remotes, dict):
            raise CloudSecurityError("remotes.json 'remotes' field must be an object")
        return remotes

    def list_remotes(self, *, allow_private: bool = False) -> list[dict[str, Any]]:
        """Every saved remote, without a network call. One that can't be used is listed with its
        `problem`."""
        raw = self._load_raw_remotes()
        items: list[dict[str, Any]] = []
        for name in sorted(raw):
            entry = raw[name]
            if not isinstance(entry, dict):
                continue
            provider = str(entry.get("provider", ""))
            try:
                remote = CloudRemote(
                    name=validate_remote_name(name),
                    provider=validate_provider(provider),
                    config=sanitize_remote_config(
                        provider, entry.get("config"), allow_private=allow_private, resolve=False
                    ),
                )
            except ValueError as exc:
                broken = CloudRemote(name=name, provider=provider)
                items.append(broken.public_dict() | {"problem": str(exc)})
                continue
            configured = self.has_valid_credentials(remote.name, remote.provider)
            items.append(remote.public_dict(configured=configured))
        return items

    def get_remote(self, name: str, *, allow_private: bool = False) -> CloudRemote:
        safe = validate_remote_name(name)
        raw = self._load_raw_remotes()
        entry = raw.get(safe)
        if not isinstance(entry, dict):
            raise CloudAuthError(f"Unknown cloud remote '{safe}'")
        provider = validate_provider(entry.get("provider", ""))
        config = sanitize_remote_config(provider, entry.get("config"), allow_private=allow_private)
        return CloudRemote(name=safe, provider=provider, config=config)

    def has_valid_credentials(self, name: str, provider: str) -> bool:
        try:
            self.load_secrets(name, provider)
            return True
        except (CloudAuthError, CloudSecurityError):
            return False

    def load_secrets(self, name: str, provider: str) -> dict[str, str]:
        self._check_dir(self.credentials_dir)
        path = self._secret_path(name)
        if not path.exists():
            raise CloudAuthError(f"Missing credentials for cloud remote '{name}'")
        if path.parent != self.credentials_dir:
            self._check_dir(path.parent)
        self._check_secret_file(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise CloudAuthError(f"Unreadable credential file for cloud remote '{name}'") from None
        if not isinstance(raw, dict):
            raise CloudAuthError(f"Invalid credential format for cloud remote '{name}'")
        return sanitize_secrets(provider, raw)

    def save_remote(
        self,
        name: str,
        provider: str,
        config: dict[str, Any] | None = None,
        secrets: dict[str, Any] | None = None,
        *,
        allow_private: bool = False,
    ) -> dict[str, Any]:
        if self.service_mode:
            raise CloudSecurityError("Service mode credentials are read-only")
        safe = validate_remote_name(name)
        clean_provider = validate_provider(provider)
        clean_secrets = sanitize_secrets(clean_provider, secrets) if secrets is not None else None
        clean_config = sanitize_remote_config(clean_provider, config, allow_private=allow_private)
        raw = self._load_raw_remotes()
        raw[safe] = {"provider": clean_provider, "config": clean_config}
        self.credentials_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.credentials_dir, 0o700)
        _atomic_write_private(self.remotes_file, {"schema_version": 1, "remotes": raw}, mode=0o600)
        if clean_secrets is not None:
            secret_path = self._secret_path(safe)
            _atomic_write_private(secret_path, clean_secrets, mode=0o600)
        remote = CloudRemote(name=safe, provider=clean_provider, config=clean_config)
        return remote.public_dict(configured=self.has_valid_credentials(safe, clean_provider))

    def remove_remote(self, name: str) -> dict[str, Any]:
        if self.service_mode:
            raise CloudSecurityError("Service mode credentials are read-only")
        safe = validate_remote_name(name)
        raw = self._load_raw_remotes()
        existed = safe in raw
        raw.pop(safe, None)
        if existed:
            _atomic_write_private(
                self.remotes_file, {"schema_version": 1, "remotes": raw}, mode=0o600
            )
        secret_path = self._secret_path(safe)
        secret_removed = False
        if secret_path.exists() and not secret_path.is_symlink():
            secret_path.unlink()
            secret_removed = True
        return {"name": safe, "removed": existed or secret_removed}
