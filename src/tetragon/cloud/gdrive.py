"""Google Drive API v3 provider (OAuth2 access/refresh tokens + Service Account JWT, Shared Drives)."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets as pysecrets
import time
from typing import Any
from urllib.parse import urlsplit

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
from tetragon.cloud.security import normalize_remote_path, redact_secrets

GDRIVE_API = "https://www.googleapis.com/drive/v3"
GDRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
GDRIVE_TOKEN = "https://oauth2.googleapis.com/token"
# Google's limit for sending a file and its name in one request; more goes in an upload session.
MULTIPART_MAX_BYTES = 5_000_000
FOLDER_MIME = "application/vnd.google-apps.folder"
GDRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
UPLOAD_PARAMS = {"supportsAllDrives": "true", "fields": "id,name,md5Checksum"}


def _escape_q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_service_account_jwt(sa_json: str) -> str:
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError:
        raise CloudAuthError(
            "Google Drive service_account_json requires the 'cryptography' package; "
            "use OAuth2 access_token or refresh_token instead"
        ) from None
    try:
        info = json.loads(sa_json)
        email = info["client_email"]
        key_pem = info["private_key"].encode("utf-8")
    except (ValueError, KeyError, AttributeError):
        raise CloudAuthError("Invalid Google Drive service_account_json") from None
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
    claims = _b64url(
        json.dumps(
            {
                "iss": email,
                "scope": GDRIVE_SCOPE,
                "aud": GDRIVE_TOKEN,
                "iat": now,
                "exp": now + 3600,
            }
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    private_key = serialization.load_pem_private_key(key_pem, password=None)
    signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_b64url(signature)}"


class GoogleDriveProvider:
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
        self._root_folder_id = str(remote.config.get("root_folder_id") or "root")
        self._drive_id = str(remote.config.get("drive_id") or "")
        self._client = httpx.Client(
            timeout=timeout_s,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _can_refresh(self) -> bool:
        return bool(
            (
                self._secrets.get("refresh_token")
                and self._secrets.get("client_id")
                and self._secrets.get("client_secret")
            )
            or self._secrets.get("service_account_json")
        )

    def _ensure_token(self, *, force_refresh: bool = False) -> str:
        if self._access_token and not force_refresh:
            return self._access_token
        if self._secrets.get("service_account_json"):
            assertion = _sign_service_account_jwt(self._secrets["service_account_json"])
            payload = {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        elif (
            self._secrets.get("refresh_token")
            and self._secrets.get("client_id")
            and self._secrets.get("client_secret")
        ):
            payload = {
                "grant_type": "refresh_token",
                "refresh_token": self._secrets["refresh_token"],
                "client_id": self._secrets["client_id"],
                "client_secret": self._secrets["client_secret"],
            }
        else:
            raise CloudAuthError(
                "Google Drive access token expired and no refresh/service-account credentials provided"
            )
        try:
            resp = self._client.post(GDRIVE_TOKEN, data=payload)
        except httpx.HTTPError as exc:
            raise CloudError(f"Google Drive token exchange failed: {type(exc).__name__}") from None
        if resp.status_code != 200:
            raise CloudAuthError(f"Google Drive token exchange failed (HTTP {resp.status_code})")
        token = (resp.json() or {}).get("access_token")
        if not isinstance(token, str) or not token:
            raise CloudAuthError("Google Drive token exchange returned no access token")
        self._access_token = token
        return token

    def _request_json(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        resp = self._request(method, url, **kwargs)
        return resp.json() if resp.content else {}

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        content: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        for attempt in range(2):
            token = self._ensure_token(force_refresh=attempt == 1)
            headers = {"Authorization": f"Bearer {token}", **(extra_headers or {})}
            try:
                resp = self._client.request(
                    method, url, params=params, json=json_body, content=content, headers=headers
                )
            except httpx.HTTPError as exc:
                raise CloudError(
                    redact_secrets(
                        f"Google Drive request failed: {type(exc).__name__}", self._secrets
                    )
                ) from None
            if resp.status_code == 401 and attempt == 0 and self._can_refresh():
                continue
            if resp.status_code in (401, 403):
                raise CloudAuthError(
                    f"Google Drive authentication rejected (HTTP {resp.status_code})"
                )
            if resp.status_code == 404:
                raise CloudNotFoundError("Google Drive file or folder not found")
            if resp.status_code not in (200, 201):
                raise CloudError(f"Google Drive API error (HTTP {resp.status_code})")
            return resp
        raise CloudAuthError("Google Drive authentication failed")

    def _list_params(
        self, q: str, *, page_size: int = 100, page_token: str | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "q": q,
            "pageSize": max(1, min(int(page_size), 200)),
            "fields": "nextPageToken,files(id,name,mimeType,size,modifiedTime,md5Checksum)",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if self._drive_id:
            params["corpora"] = "drive"
            params["driveId"] = self._drive_id
        if page_token:
            params["pageToken"] = page_token
        return params

    def _find_child(
        self, parent_id: str, name: str, *, folder_only: bool = False
    ) -> dict[str, Any] | None:
        q = f"'{_escape_q(parent_id)}' in parents and name = '{_escape_q(name)}' and trashed = false"
        if folder_only:
            q += f" and mimeType = '{FOLDER_MIME}'"
        data = self._request_json(
            "GET", f"{GDRIVE_API}/files", params=self._list_params(q, page_size=5)
        )
        files = data.get("files") or []
        return files[0] if files else None

    def _resolve_folder(self, rel_path: str, *, create: bool = False) -> str:
        folder_id = self._root_folder_id
        if not rel_path:
            return folder_id
        for segment in rel_path.split("/"):
            child = self._find_child(folder_id, segment, folder_only=True)
            if child:
                folder_id = child["id"]
                continue
            if not create:
                raise CloudNotFoundError(f"Google Drive folder not found: {rel_path}")
            created = self._request_json(
                "POST",
                f"{GDRIVE_API}/files",
                params={"supportsAllDrives": "true", "fields": "id,name"},
                json_body={"name": segment, "mimeType": FOLDER_MIME, "parents": [folder_id]},
            )
            folder_id = created["id"]
        return folder_id

    def test(self) -> dict[str, Any]:
        about = self._request_json(
            "GET",
            f"{GDRIVE_API}/about",
            params={"fields": "user(displayName,emailAddress)"},
        )
        if self._root_folder_id != "root":
            self._request_json(
                "GET",
                f"{GDRIVE_API}/files/{self._root_folder_id}",
                params={"fields": "id,name", "supportsAllDrives": "true"},
            )
        user = about.get("user") or {}
        return {
            "ok": True,
            "remote": self.remote.name,
            "provider": "gdrive",
            "account": user.get("displayName") or user.get("emailAddress") or "Google Drive",
            "root_folder_id": self._root_folder_id,
        }

    def list(self, path: str = "", *, limit: int = 100, cursor: str | None = None) -> CloudListPage:
        rel = normalize_remote_path(path, allow_empty=True)
        folder_id = self._resolve_folder(rel, create=False)
        q = f"'{_escape_q(folder_id)}' in parents and trashed = false"
        data = self._request_json(
            "GET",
            f"{GDRIVE_API}/files",
            params=self._list_params(q, page_size=limit, page_token=cursor),
        )
        entries: list[CloudEntry] = []
        for item in data.get("files") or []:
            mime = str(item.get("mimeType") or "")
            is_dir = mime == FOLDER_MIME
            name = str(item.get("name") or "")
            entry_path = f"{rel}/{name}" if rel else name
            raw_size = item.get("size")
            size = int(raw_size) if raw_size is not None and str(raw_size).isdigit() else None
            entries.append(
                CloudEntry(
                    name=name,
                    path=entry_path,
                    is_dir=is_dir,
                    size=size if not is_dir else None,
                    modified=item.get("modifiedTime"),
                    entry_id=item.get("id"),
                    content_type=mime or None,
                    etag=item.get("md5Checksum"),
                )
            )
        entries.sort(key=lambda e: (not e.is_dir, e.name.casefold()))
        return CloudListPage(
            remote=self.remote.name,
            provider="gdrive",
            path=rel,
            entries=entries,
            next_cursor=data.get("nextPageToken"),
        )

    def download(self, path: str, *, max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES) -> CloudDownload:
        rel = normalize_remote_path(path, allow_empty=False)
        parent_rel, _, filename = rel.rpartition("/")
        parent_id = self._resolve_folder(parent_rel, create=False)
        item = self._find_child(parent_id, filename, folder_only=False)
        if not item or item.get("mimeType") == FOLDER_MIME:
            raise CloudNotFoundError(f"Google Drive file not found: {rel}")
        file_id = item["id"]
        for attempt in range(2):
            token = self._ensure_token(force_refresh=attempt == 1)
            try:
                with self._client.stream(
                    "GET",
                    f"{GDRIVE_API}/files/{file_id}",
                    params={"alt": "media", "supportsAllDrives": "true"},
                    headers={"Authorization": f"Bearer {token}"},
                ) as resp:
                    if resp.status_code == 401 and attempt == 0 and self._can_refresh():
                        continue
                    if resp.status_code in (401, 403):
                        raise CloudAuthError(
                            f"Google Drive download rejected (HTTP {resp.status_code})"
                        )
                    if resp.status_code == 404:
                        raise CloudNotFoundError(f"Google Drive file not found: {rel}")
                    if resp.status_code != 200:
                        raise CloudError(f"Google Drive download failed (HTTP {resp.status_code})")
                    data, sha = read_bounded_bytes(resp, max_bytes)
                    return CloudDownload(
                        remote=self.remote.name,
                        provider="gdrive",
                        path=rel,
                        name=filename,
                        data=data,
                        sha256=sha,
                        content_type=resp.headers.get("content-type") or item.get("mimeType"),
                    )
            except httpx.HTTPError as exc:
                raise CloudError(
                    redact_secrets(
                        f"Google Drive download failed: {type(exc).__name__}", self._secrets
                    )
                ) from None
        raise CloudAuthError("Google Drive authentication failed")

    def upload(
        self, path: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> CloudUploadReceipt:
        rel = normalize_remote_path(path, allow_empty=False)
        parent_rel, _, filename = rel.rpartition("/")
        parent_id = self._resolve_folder(parent_rel, create=True)
        existing = self._find_child(parent_id, filename, folder_only=False)
        meta: dict[str, Any] = {"name": filename}
        if existing and existing.get("mimeType") != FOLDER_MIME:
            method = "PATCH"
            url = f"{GDRIVE_UPLOAD}/files/{existing['id']}"
        else:
            method = "POST"
            url = f"{GDRIVE_UPLOAD}/files"
            meta["parents"] = [parent_id]
        send = self._send_in_session if len(data) > MULTIPART_MAX_BYTES else self._send_multipart
        result = send(method, url, meta, data, content_type)
        return CloudUploadReceipt(
            remote=self.remote.name,
            provider="gdrive",
            path=rel,
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            entry_id=result.get("id"),
            etag=result.get("md5Checksum"),
        )

    def _send_multipart(
        self, method: str, url: str, meta: dict[str, Any], data: bytes, content_type: str
    ) -> dict[str, Any]:
        boundary = "tetragon-" + pysecrets.token_hex(12)
        body = (
            (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(meta, ensure_ascii=False)}\r\n"
                f"--{boundary}\r\n"
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode()
            + data
            + f"\r\n--{boundary}--\r\n".encode()
        )
        return self._request_json(
            method,
            url,
            params={"uploadType": "multipart", **UPLOAD_PARAMS},
            content=body,
            extra_headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        )

    def _send_in_session(
        self, method: str, url: str, meta: dict[str, Any], data: bytes, content_type: str
    ) -> dict[str, Any]:
        """Google answers the file's name with an address of its own to send the bytes to."""
        started = self._request(
            method,
            url,
            params={"uploadType": "resumable", **UPLOAD_PARAMS},
            json_body=meta,
            extra_headers={
                "X-Upload-Content-Type": content_type,
                "X-Upload-Content-Length": str(len(data)),
            },
        )
        session = urlsplit(started.headers.get("location") or "")
        if session.scheme != "https" or session.hostname != "www.googleapis.com":
            raise CloudError("Google Drive gave no usable upload address")
        return self._request_json(
            "PUT", session.geturl(), content=data, extra_headers={"Content-Type": content_type}
        )
