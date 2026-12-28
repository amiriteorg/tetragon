"""Unified cloud storage connectors for Dropbox, Google Drive, S3, and Nextcloud."""

from __future__ import annotations

import httpx

from tetragon.cloud.base import (
    DEFAULT_MAX_DOWNLOAD_BYTES,
    DEFAULT_TIMEOUT_S,
    PROVIDER_META,
    PROVIDERS,
    CloudAuthError,
    CloudDownload,
    CloudEntry,
    CloudError,
    CloudListPage,
    CloudNotFoundError,
    CloudProvider,
    CloudRemote,
    CloudSecurityError,
    CloudUploadReceipt,
)
from tetragon.cloud.dropbox import DropboxProvider
from tetragon.cloud.gdrive import GoogleDriveProvider
from tetragon.cloud.nextcloud import NextcloudProvider
from tetragon.cloud.s3 import S3Provider
from tetragon.cloud.security import (
    CloudStore,
    join_remote_path,
    normalize_remote_path,
    redact_secrets,
    sanitize_remote_config,
    sanitize_secrets,
    validate_endpoint_url,
    validate_provider,
    validate_remote_name,
)


def client_for(
    remote: CloudRemote,
    secrets: dict[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    allow_private: bool = False,
) -> CloudProvider:
    """Instantiate the verified provider client for a configured remote."""
    provider = validate_provider(remote.provider)
    clean_secrets = sanitize_secrets(provider, secrets)
    if provider == "dropbox":
        return DropboxProvider(remote, clean_secrets, transport=transport, timeout_s=timeout_s)
    if provider == "gdrive":
        return GoogleDriveProvider(remote, clean_secrets, transport=transport, timeout_s=timeout_s)
    if provider == "s3":
        return S3Provider(
            remote,
            clean_secrets,
            transport=transport,
            timeout_s=timeout_s,
            allow_private=allow_private,
        )
    if provider == "nextcloud":
        return NextcloudProvider(
            remote,
            clean_secrets,
            transport=transport,
            timeout_s=timeout_s,
            allow_private=allow_private,
        )
    raise CloudSecurityError(f"Unsupported cloud provider: {provider}")


def provenance_note(remote: CloudRemote, remote_path: str) -> str:
    """Short bounded provenance note compatible with both desktop references and web attachments."""
    label = PROVIDER_META.get(remote.provider, {}).get("label", remote.provider)
    clean = normalize_remote_path(remote_path, allow_empty=False)
    text = f"{label} · {remote.name} · {clean}"
    return text[:120]


__all__ = [
    "CloudAuthError",
    "CloudDownload",
    "CloudEntry",
    "CloudError",
    "CloudListPage",
    "CloudNotFoundError",
    "CloudProvider",
    "CloudRemote",
    "CloudSecurityError",
    "CloudStore",
    "CloudUploadReceipt",
    "DEFAULT_MAX_DOWNLOAD_BYTES",
    "DEFAULT_TIMEOUT_S",
    "DropboxProvider",
    "GoogleDriveProvider",
    "NextcloudProvider",
    "PROVIDER_META",
    "PROVIDERS",
    "S3Provider",
    "client_for",
    "join_remote_path",
    "normalize_remote_path",
    "provenance_note",
    "redact_secrets",
    "sanitize_remote_config",
    "sanitize_secrets",
    "validate_endpoint_url",
    "validate_provider",
    "validate_remote_name",
]
