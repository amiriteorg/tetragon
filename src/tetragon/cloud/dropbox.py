"""Dropbox API v2 provider (OAuth2 access/refresh tokens, chunked uploads, zero extra deps)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx

from tetragon.cloud.base import (
    DEFAULT_MAX_DOWNLOAD_BYTES,
    DEFAULT_TIMEOUT_S,
    CloudAuthError,
    CloudDownload,
    CloudEntry,
    CloudError,
    CloudListPage,
    CloudNotFoundError,
    CloudRemote,
    CloudUploadReceipt,
    read_bounded_bytes,
)
from tetragon.cloud.security import join_remote_path, normalize_remote_path, redact_secrets

DROPBOX_API = "https://api.dropboxapi.com"
DROPBOX_CONTENT = "https://content.dropboxapi.com"
CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB chunked upload session threshold


def _dropbox_path(root: str, sub: str, *, allow_empty: bool = True) -> str:
    joined = join_remote_path(root, sub, allow_empty=allow_empty)
    return "/" + joined if joined else ""


def _strip_root(root: str, full_path: str) -> str:
    clean_full = normalize_remote_path(full_path, allow_empty=True)
    clean_root = normalize_remote_path(root, allow_empty=True)
    if clean_root and clean_full.lower().startswith(clean_root.lower() + "/"):
        return clean_full[len(clean_root) + 1 :]
    if clean_root and clean_full.lower() == clean_root.lower():
        return ""
    return clean_full


def _commit(dbx_path: str) -> dict[str, Any]:
    return {"path": dbx_path, "mode": "overwrite", "autorename": False, "mute": False}


class DropboxProvider:
    def __init__(
        self,
        remote: CloudRemote,
        secrets: dict[str, str],
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ):
        self.remote = remote
        self._secrets = dict(secrets)
        self._access_token = secrets.get("access_token", "")
        self._root = normalize_remote_path(remote.config.get("root_path", ""), allow_empty=True)
        self._client = httpx.Client(
            timeout=timeout_s,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _ensure_token(self, *, force_refresh: bool = False) -> str:
        if self._access_token and not force_refresh:
            return self._access_token
        refresh = self._secrets.get("refresh_token")
        app_key = self._secrets.get("app_key")
        app_secret = self._secrets.get("app_secret")
        if not (refresh and app_key and app_secret):
            if self._access_token and not force_refresh:
                return self._access_token
            raise CloudAuthError("Dropbox access token expired and no refresh credentials provided")
        try:
            resp = self._client.post(
                f"{DROPBOX_API}/oauth2/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh,
                    "client_id": app_key,
                    "client_secret": app_secret,
                },
            )
        except httpx.HTTPError as exc:
            raise CloudError(f"Dropbox token refresh failed: {type(exc).__name__}") from None
        if resp.status_code != 200:
            raise CloudAuthError(f"Dropbox token refresh failed (HTTP {resp.status_code})")
        token = (resp.json() or {}).get("access_token")
        if not isinstance(token, str) or not token:
            raise CloudAuthError("Dropbox token refresh returned no access token")
        self._access_token = token
        return token

    def _rpc(self, endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(2):
            token = self._ensure_token(force_refresh=attempt == 1)
            headers = {"Authorization": f"Bearer {token}"}
            kwargs: dict[str, Any] = {"headers": headers}
            if payload is not None:
                kwargs["json"] = payload
            try:
                resp = self._client.post(f"{DROPBOX_API}{endpoint}", **kwargs)
            except httpx.HTTPError as exc:
                raise CloudError(
                    redact_secrets(f"Dropbox request failed: {type(exc).__name__}", self._secrets)
                ) from None
            if resp.status_code == 401 and attempt == 0 and self._secrets.get("refresh_token"):
                continue
            if resp.status_code == 401:
                raise CloudAuthError("Dropbox authentication rejected (HTTP 401)")
            if resp.status_code == 409:
                text = resp.text
                if "not_found" in text:
                    raise CloudNotFoundError("Dropbox path not found")
                raise CloudError("Dropbox rejected request (HTTP 409 conflict)")
            if resp.status_code != 200:
                raise CloudError(f"Dropbox API error (HTTP {resp.status_code})")
            return resp.json() if resp.content else {}
        raise CloudAuthError("Dropbox authentication failed")

    def test(self) -> dict[str, Any]:
        info = self._rpc("/2/users/get_current_account", None)
        if self._root:
            # Verify the configured root folder is accessible.
            self.list("", limit=1)
        name = (info.get("name") or {}).get("display_name") or ""
        email = info.get("email") or ""
        return {
            "ok": True,
            "remote": self.remote.name,
            "provider": "dropbox",
            "account": name or email or "Dropbox account",
            "root_path": self._root,
        }

    def list(self, path: str = "", *, limit: int = 100, cursor: str | None = None) -> CloudListPage:
        rel = normalize_remote_path(path, allow_empty=True)
        bounded = max(1, min(int(limit), 200))
        if cursor:
            data = self._rpc("/2/files/list_folder/continue", {"cursor": cursor})
        else:
            dbx_path = _dropbox_path(self._root, rel, allow_empty=True)
            data = self._rpc(
                "/2/files/list_folder",
                {
                    "path": dbx_path,
                    "recursive": False,
                    "include_deleted": False,
                    "limit": bounded,
                },
            )
        entries: list[CloudEntry] = []
        for item in data.get("entries") or []:
            tag = item.get(".tag")
            if tag not in ("file", "folder"):
                continue
            item_path = _strip_root(
                self._root, item.get("path_display") or item.get("path_lower") or item["name"]
            )
            entries.append(
                CloudEntry(
                    name=str(item.get("name") or ""),
                    path=item_path,
                    is_dir=tag == "folder",
                    size=item.get("size") if tag == "file" else None,
                    modified=item.get("server_modified") or item.get("client_modified"),
                    entry_id=item.get("id"),
                    etag=item.get("content_hash"),
                )
            )
        entries.sort(key=lambda e: (not e.is_dir, e.name.casefold()))
        next_cursor = data.get("cursor") if data.get("has_more") else None
        return CloudListPage(
            remote=self.remote.name,
            provider="dropbox",
            path=rel,
            entries=entries,
            next_cursor=next_cursor,
        )

    def download(self, path: str, *, max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES) -> CloudDownload:
        rel = normalize_remote_path(path, allow_empty=False)
        dbx_path = _dropbox_path(self._root, rel, allow_empty=False)
        api_arg = json.dumps({"path": dbx_path}, ensure_ascii=True)
        for attempt in range(2):
            token = self._ensure_token(force_refresh=attempt == 1)
            headers = {
                "Authorization": f"Bearer {token}",
                "Dropbox-API-Arg": api_arg,
            }
            try:
                with self._client.stream(
                    "POST", f"{DROPBOX_CONTENT}/2/files/download", headers=headers
                ) as resp:
                    if (
                        resp.status_code == 401
                        and attempt == 0
                        and self._secrets.get("refresh_token")
                    ):
                        continue
                    if resp.status_code == 401:
                        raise CloudAuthError("Dropbox authentication rejected (HTTP 401)")
                    if resp.status_code == 409:
                        raise CloudNotFoundError(f"Dropbox file not found: {rel}")
                    if resp.status_code != 200:
                        raise CloudError(f"Dropbox download failed (HTTP {resp.status_code})")
                    data, sha = read_bounded_bytes(resp, max_bytes)
                    return CloudDownload(
                        remote=self.remote.name,
                        provider="dropbox",
                        path=rel,
                        name=rel.rsplit("/", 1)[-1],
                        data=data,
                        sha256=sha,
                        content_type=resp.headers.get("content-type"),
                    )
            except httpx.HTTPError as exc:
                raise CloudError(
                    redact_secrets(f"Dropbox download failed: {type(exc).__name__}", self._secrets)
                ) from None
        raise CloudAuthError("Dropbox authentication failed")

    def upload(
        self, path: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> CloudUploadReceipt:
        rel = normalize_remote_path(path, allow_empty=False)
        dbx_path = _dropbox_path(self._root, rel, allow_empty=False)
        sha = hashlib.sha256(data).hexdigest()
        if len(data) <= CHUNK_SIZE:
            meta = self._upload_simple(dbx_path, data)
        else:
            meta = self._upload_session(dbx_path, data)
        return CloudUploadReceipt(
            remote=self.remote.name,
            provider="dropbox",
            path=rel,
            size=len(data),
            sha256=sha,
            entry_id=meta.get("id"),
            etag=meta.get("content_hash"),
        )

    def _send(self, call: str, arg: dict[str, Any], data: bytes) -> dict[str, Any]:
        """One upload call, sent again with a new token if the saved one has expired."""
        for attempt in range(2):
            token = self._ensure_token(force_refresh=attempt == 1)
            try:
                resp = self._client.post(
                    f"{DROPBOX_CONTENT}/2/files/{call}",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/octet-stream",
                        "Dropbox-API-Arg": json.dumps(arg, ensure_ascii=True),
                    },
                    content=data,
                )
            except httpx.HTTPError as exc:
                raise CloudError(
                    redact_secrets(f"Dropbox upload failed: {type(exc).__name__}", self._secrets)
                ) from None
            if resp.status_code == 401 and attempt == 0 and self._secrets.get("refresh_token"):
                continue
            if resp.status_code == 401:
                raise CloudAuthError("Dropbox authentication rejected (HTTP 401)")
            if resp.status_code != 200:
                raise CloudError(f"Dropbox {call} failed (HTTP {resp.status_code})")
            return (resp.json() if resp.content else None) or {}
        raise CloudAuthError("Dropbox authentication failed")

    def _upload_simple(self, dbx_path: str, data: bytes) -> dict[str, Any]:
        return self._send("upload", _commit(dbx_path), data)

    def _upload_session(self, dbx_path: str, data: bytes) -> dict[str, Any]:
        """A file of more than one chunk: start, append, and finish with the last chunk."""
        started = self._send("upload_session/start", {"close": False}, data[:CHUNK_SIZE])
        session_id = started.get("session_id")
        if not session_id:
            raise CloudError("Dropbox upload session returned no session_id")
        offset = CHUNK_SIZE
        while len(data) - offset > CHUNK_SIZE:
            cursor = {"session_id": session_id, "offset": offset}
            chunk = data[offset : offset + CHUNK_SIZE]
            self._send("upload_session/append_v2", {"cursor": cursor, "close": False}, chunk)
            offset += CHUNK_SIZE
        cursor = {"session_id": session_id, "offset": offset}
        return self._send(
            "upload_session/finish", {"cursor": cursor, "commit": _commit(dbx_path)}, data[offset:]
        )
