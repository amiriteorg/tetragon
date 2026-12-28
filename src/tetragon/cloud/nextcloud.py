"""Nextcloud WebDAV provider (HTTPS App Passwords, PROPFIND/MKCOL/GET/PUT, zero extra deps)."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote, unquote, urlsplit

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
from tetragon.cloud.security import (
    join_remote_path,
    normalize_remote_path,
    redact_secrets,
    validate_endpoint_url,
)

PROPFIND_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<d:propfind xmlns:d="DAV:">'
    b"<d:prop>"
    b"<d:resourcetype/>"
    b"<d:getcontentlength/>"
    b"<d:getlastmodified/>"
    b"<d:getcontenttype/>"
    b"<d:getetag/>"
    b"</d:prop>"
    b"</d:propfind>"
)


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class NextcloudProvider:
    def __init__(
        self,
        remote: CloudRemote,
        secrets: dict[str, str],
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        allow_private: bool = False,
    ):
        self.remote = remote
        self._secrets = dict(secrets)
        self._base_url = validate_endpoint_url(
            str(remote.config["url"]), allow_private=allow_private
        )
        self._username = str(secrets["username"])
        self._password = str(secrets["password"])
        self._root = normalize_remote_path(remote.config.get("root_path", ""), allow_empty=True)
        self._dav_prefix = f"/remote.php/dav/files/{quote(self._username, safe='')}"
        self._client = httpx.Client(
            timeout=timeout_s,
            follow_redirects=False,
            auth=(self._username, self._password),
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _dav_url(self, rel_path: str = "", *, trailing_slash: bool = False) -> str:
        full = join_remote_path(self._root, rel_path, allow_empty=True)
        encoded = quote(full, safe="/")
        url = f"{self._base_url}{self._dav_prefix}"
        if encoded:
            url = f"{url}/{encoded}"
        if trailing_slash and not url.endswith("/"):
            url += "/"
        return url

    def _href_to_rel(self, href: str) -> str:
        path = unquote(urlsplit(href).path).rstrip("/")
        dav_root = unquote(self._dav_prefix).rstrip("/")
        idx = path.find(dav_root)
        sub = path[idx + len(dav_root) :].strip("/") if idx >= 0 else path.strip("/")
        if self._root and sub.startswith(self._root + "/"):
            return sub[len(self._root) + 1 :]
        if self._root and sub == self._root:
            return ""
        return sub

    def test(self) -> dict[str, Any]:
        url = self._dav_url("", trailing_slash=True)
        try:
            resp = self._client.request(
                "PROPFIND",
                url,
                headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
                content=PROPFIND_BODY,
            )
        except httpx.HTTPError as exc:
            raise CloudError(
                redact_secrets(f"Nextcloud connection failed: {type(exc).__name__}", self._secrets)
            ) from None
        if resp.status_code in (401, 403):
            raise CloudAuthError(f"Nextcloud authentication rejected (HTTP {resp.status_code})")
        if resp.status_code == 404:
            raise CloudNotFoundError("Nextcloud WebDAV root folder not found")
        if resp.status_code not in (200, 207):
            raise CloudError(f"Nextcloud check failed (HTTP {resp.status_code})")
        return {
            "ok": True,
            "remote": self.remote.name,
            "provider": "nextcloud",
            "account": self._username,
            "url": self._base_url,
            "root_path": self._root,
        }

    def list(self, path: str = "", *, limit: int = 100, cursor: str | None = None) -> CloudListPage:
        """WebDAV has no pages: each call reads the whole folder and returns the part asked for,
        and the cursor is where the next part starts."""
        if cursor and not (cursor.isascii() and cursor.isdecimal()):
            raise CloudError("Unknown Nextcloud listing cursor")
        start = int(cursor or 0)
        rel = normalize_remote_path(path, allow_empty=True)
        url = self._dav_url(rel, trailing_slash=True)
        try:
            resp = self._client.request(
                "PROPFIND",
                url,
                headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
                content=PROPFIND_BODY,
            )
        except httpx.HTTPError as exc:
            raise CloudError(
                redact_secrets(f"Nextcloud listing failed: {type(exc).__name__}", self._secrets)
            ) from None
        if resp.status_code in (401, 403):
            raise CloudAuthError(f"Nextcloud authentication rejected (HTTP {resp.status_code})")
        if resp.status_code == 404:
            raise CloudNotFoundError(f"Nextcloud folder not found: {rel}")
        if resp.status_code != 207:
            raise CloudError(f"Nextcloud listing failed (HTTP {resp.status_code})")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError:
            raise CloudError("Nextcloud returned unreadable WebDAV XML") from None

        entries: list[CloudEntry] = []
        for node in root:
            if _strip_ns(node.tag) != "response":
                continue
            href = ""
            is_dir = False
            size: int | None = None
            modified: str | None = None
            ctype: str | None = None
            etag: str | None = None
            for child in node:
                tag = _strip_ns(child.tag)
                if tag == "href" and child.text:
                    href = child.text.strip()
                elif tag == "propstat":
                    for sub in child:
                        if _strip_ns(sub.tag) != "prop":
                            continue
                        for prop in sub:
                            ptag = _strip_ns(prop.tag)
                            if ptag == "resourcetype":
                                if any(_strip_ns(x.tag) == "collection" for x in prop):
                                    is_dir = True
                            elif ptag == "getcontentlength" and prop.text and prop.text.isdigit():
                                size = int(prop.text)
                            elif ptag == "getlastmodified" and prop.text:
                                modified = prop.text.strip()
                            elif ptag == "getcontenttype" and prop.text:
                                ctype = prop.text.strip()
                            elif ptag == "getetag" and prop.text:
                                etag = prop.text.strip().strip('"')
            if not href:
                continue
            item_rel = self._href_to_rel(href)
            if item_rel == rel:
                continue
            name = item_rel.rsplit("/", 1)[-1]
            if not name:
                continue
            entries.append(
                CloudEntry(
                    name=name,
                    path=item_rel,
                    is_dir=is_dir,
                    size=size if not is_dir else None,
                    modified=modified,
                    content_type=ctype,
                    etag=etag,
                )
            )
        entries.sort(key=lambda e: (not e.is_dir, e.name.casefold()))
        bounded = max(1, min(int(limit), 200))
        return CloudListPage(
            remote=self.remote.name,
            provider="nextcloud",
            path=rel,
            entries=entries[start : start + bounded],
            next_cursor=str(start + bounded) if len(entries) > start + bounded else None,
        )

    def _ensure_dirs(self, parent_rel: str) -> None:
        if not parent_rel:
            return
        acc: list[str] = []
        for seg in parent_rel.split("/"):
            acc.append(seg)
            url = self._dav_url("/".join(acc), trailing_slash=True)
            try:
                resp = self._client.request("MKCOL", url)
            except httpx.HTTPError as exc:
                raise CloudError(
                    redact_secrets(f"Nextcloud upload failed: {type(exc).__name__}", self._secrets)
                ) from None
            if resp.status_code in (401, 403):
                raise CloudAuthError(f"Nextcloud folder create rejected (HTTP {resp.status_code})")
            if resp.status_code not in (200, 201, 204, 405):
                raise CloudError(f"Nextcloud MKCOL failed (HTTP {resp.status_code})")

    def download(self, path: str, *, max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES) -> CloudDownload:
        rel = normalize_remote_path(path, allow_empty=False)
        url = self._dav_url(rel, trailing_slash=False)
        try:
            with self._client.stream("GET", url) as resp:
                if resp.status_code in (401, 403):
                    raise CloudAuthError(f"Nextcloud download rejected (HTTP {resp.status_code})")
                if resp.status_code == 404:
                    raise CloudNotFoundError(f"Nextcloud file not found: {rel}")
                if resp.status_code != 200:
                    raise CloudError(f"Nextcloud download failed (HTTP {resp.status_code})")
                data, sha = read_bounded_bytes(resp, max_bytes)
                return CloudDownload(
                    remote=self.remote.name,
                    provider="nextcloud",
                    path=rel,
                    name=rel.rsplit("/", 1)[-1],
                    data=data,
                    sha256=sha,
                    content_type=resp.headers.get("content-type"),
                )
        except httpx.HTTPError as exc:
            raise CloudError(
                redact_secrets(f"Nextcloud download failed: {type(exc).__name__}", self._secrets)
            ) from None

    def upload(
        self, path: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> CloudUploadReceipt:
        rel = normalize_remote_path(path, allow_empty=False)
        parent_rel, _, _ = rel.rpartition("/")
        if parent_rel:
            self._ensure_dirs(parent_rel)
        url = self._dav_url(rel, trailing_slash=False)
        try:
            resp = self._client.put(url, headers={"Content-Type": content_type}, content=data)
        except httpx.HTTPError as exc:
            raise CloudError(
                redact_secrets(f"Nextcloud upload failed: {type(exc).__name__}", self._secrets)
            ) from None
        if resp.status_code in (401, 403):
            raise CloudAuthError(f"Nextcloud upload rejected (HTTP {resp.status_code})")
        if resp.status_code not in (200, 201, 204):
            raise CloudError(f"Nextcloud upload failed (HTTP {resp.status_code})")
        return CloudUploadReceipt(
            remote=self.remote.name,
            provider="nextcloud",
            path=rel,
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            etag=(resp.headers.get("etag") or "").strip('"') or None,
        )
