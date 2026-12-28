"""Common data models, errors, and provider metadata for Tetragon cloud storage."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol

PROVIDERS = ("dropbox", "gdrive", "s3", "nextcloud")

PROVIDER_META: dict[str, dict[str, Any]] = {
    "dropbox": {
        "id": "dropbox",
        "label": "Dropbox",
        "auth_fields": ("access_token", "refresh_token", "app_key", "app_secret"),
        "config_fields": ("root_path",),
        "portal_url": "https://www.dropbox.com/home",
        "summary": "Dropbox folders and shared case deliveries (API v2)",
    },
    "gdrive": {
        "id": "gdrive",
        "label": "Google Drive",
        "auth_fields": (
            "access_token",
            "refresh_token",
            "client_id",
            "client_secret",
            "service_account_json",
        ),
        "config_fields": ("root_folder_id", "drive_id"),
        "portal_url": "https://drive.google.com/drive/my-drive",
        "summary": "Google Drive and Shared Drives (Drive API v3)",
    },
    "s3": {
        "id": "s3",
        "label": "S3 / Object Storage",
        "auth_fields": ("access_key_id", "secret_access_key", "session_token"),
        "config_fields": ("bucket", "region", "endpoint", "prefix", "path_style"),
        "portal_url": "https://s3.console.aws.amazon.com/s3/home",
        "summary": "AWS S3, Cloudflare R2, MinIO, Backblaze B2, Wasabi and Hetzner S3 (SigV4)",
    },
    "nextcloud": {
        "id": "nextcloud",
        "label": "Nextcloud",
        "auth_fields": ("username", "password"),
        "config_fields": ("url", "root_path"),
        "portal_url": "",
        "summary": "Self-hosted Nextcloud folders via HTTPS WebDAV and App Passwords",
    },
}

DEFAULT_TIMEOUT_S = 20.0
DEFAULT_MAX_DOWNLOAD_BYTES = 250 * 1024 * 1024


class CloudError(RuntimeError):
    """Base error for cloud storage operations (never contains raw credentials)."""


class CloudAuthError(CloudError):
    """Missing, invalid, or expired cloud storage credentials."""


class CloudNotFoundError(CloudError):
    """Remote file or folder does not exist."""


class CloudSecurityError(ValueError):
    """Rejected endpoint, path traversal, symlink, or insecure credential file."""


@dataclass(frozen=True)
class CloudRemote:
    """Non-secret configuration for one named cloud remote."""

    name: str
    provider: str
    config: dict[str, Any] = field(default_factory=dict)

    def public_dict(self, *, configured: bool = False) -> dict[str, Any]:
        meta = PROVIDER_META.get(self.provider, {})
        return {
            "name": self.name,
            "provider": self.provider,
            "provider_label": meta.get("label", self.provider),
            "configured": configured,
            "config": dict(self.config),
        }


@dataclass(frozen=True)
class CloudEntry:
    """One file or folder returned by a cloud provider listing."""

    name: str
    path: str
    is_dir: bool
    size: int | None = None
    modified: str | None = None
    entry_id: str | None = None
    content_type: str | None = None
    etag: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "path": self.path,
            "is_dir": self.is_dir,
        }
        if self.size is not None:
            out["size"] = self.size
        if self.modified:
            out["modified"] = self.modified
        if self.entry_id:
            out["id"] = self.entry_id
        if self.content_type:
            out["content_type"] = self.content_type
        if self.etag:
            out["etag"] = self.etag
        return out


@dataclass(frozen=True)
class CloudListPage:
    """One bounded page of entries from a remote folder."""

    remote: str
    provider: str
    path: str
    entries: list[CloudEntry]
    next_cursor: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "remote": self.remote,
            "provider": self.provider,
            "path": self.path,
            "entries": [e.to_dict() for e in self.entries],
            "next_cursor": self.next_cursor,
        }


@dataclass(frozen=True)
class CloudDownload:
    """Downloaded payload with exact SHA-256 verification."""

    remote: str
    provider: str
    path: str
    name: str
    data: bytes
    sha256: str
    content_type: str | None = None


@dataclass(frozen=True)
class CloudUploadReceipt:
    """Receipt returned after uploading bytes to a cloud remote."""

    remote: str
    provider: str
    path: str
    size: int
    sha256: str
    entry_id: str | None = None
    etag: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "remote": self.remote,
            "provider": self.provider,
            "path": self.path,
            "size": self.size,
            "sha256": self.sha256,
        }
        if self.entry_id:
            out["id"] = self.entry_id
        if self.etag:
            out["etag"] = self.etag
        return out


class CloudProvider(Protocol):
    remote: CloudRemote

    def test(self) -> dict[str, Any]: ...

    def list(
        self, path: str = "", *, limit: int = 100, cursor: str | None = None
    ) -> CloudListPage: ...

    def download(
        self, path: str, *, max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES
    ) -> CloudDownload: ...

    def upload(
        self, path: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> CloudUploadReceipt: ...

    def close(self) -> None: ...


def read_bounded_bytes(response: Any, max_bytes: int) -> tuple[bytes, str]:
    """Read an httpx streaming response up to max_bytes while computing SHA-256."""
    length_hdr = response.headers.get("content-length")
    if length_hdr and length_hdr.isdigit() and int(length_hdr) > max_bytes:
        raise CloudError(f"Remote file exceeds the {max_bytes // (1024 * 1024)} MB transfer limit")
    buf = bytearray()
    digest = hashlib.sha256()
    for chunk in response.iter_bytes(65536):
        if len(buf) + len(chunk) > max_bytes:
            raise CloudError(
                f"Remote file exceeds the {max_bytes // (1024 * 1024)} MB transfer limit"
            )
        buf.extend(chunk)
        digest.update(chunk)
    return bytes(buf), digest.hexdigest()
