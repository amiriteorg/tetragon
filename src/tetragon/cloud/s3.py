"""S3 and S3-compatible provider (AWS S3, Cloudflare R2, MinIO, B2, Wasabi, Hetzner) using stdlib SigV4."""

from __future__ import annotations

import hashlib
import hmac
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit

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


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sigv4_headers(
    *,
    method: str,
    url: str,
    region: str,
    access_key_id: str,
    secret_access_key: str,
    session_token: str | None = None,
    payload_sha256: str,
    content_type: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    parsed = urlsplit(url)
    dt = (now or datetime.now(UTC)).astimezone(UTC)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")

    # Canonical query string sorted by encoded key then value
    query_pairs: list[tuple[str, str]] = []
    if parsed.query:
        for item in parsed.query.split("&"):
            k, _, v = item.partition("=")
            query_pairs.append((k, v))
    query_pairs.sort()
    canonical_query = "&".join(f"{k}={v}" for k, v in query_pairs)

    canonical_uri = parsed.path or "/"
    sign_headers: dict[str, str] = {
        "host": parsed.netloc,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    if content_type:
        sign_headers["content-type"] = content_type
    if session_token:
        sign_headers["x-amz-security-token"] = session_token

    sorted_keys = sorted(sign_headers)
    canonical_headers = "".join(f"{k}:{sign_headers[k]}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)

    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            payload_sha256,
        ]
    )
    scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    k_date = _hmac_sha256(("AWS4" + secret_access_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, "s3")
    k_signing = _hmac_sha256(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    headers = {
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
    }
    if content_type:
        headers["Content-Type"] = content_type
    if session_token:
        headers["x-amz-security-token"] = session_token
    return headers


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class S3Provider:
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
        self._bucket = str(remote.config["bucket"])
        self._region = str(remote.config["region"])
        endpoint = remote.config.get("endpoint")
        if endpoint:
            self._endpoint = validate_endpoint_url(str(endpoint), allow_private=allow_private)
            self._path_style = bool(remote.config.get("path_style", True))
        else:
            self._endpoint = f"https://s3.{self._region}.amazonaws.com"
            self._path_style = bool(remote.config.get("path_style", False))
        self._prefix = normalize_remote_path(remote.config.get("prefix", ""), allow_empty=True)
        self._client = httpx.Client(
            timeout=timeout_s,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _object_url(self, key: str = "", query: dict[str, str] | None = None) -> str:
        encoded_key = quote(key, safe="/-_.~")
        if self._path_style:
            base = f"{self._endpoint}/{quote(self._bucket, safe='')}"
            url = f"{base}/{encoded_key}" if encoded_key else f"{base}/"
        else:
            parsed = urlsplit(self._endpoint)
            host = f"{self._bucket}.{parsed.netloc}"
            url = f"{parsed.scheme}://{host}/{encoded_key}"
        if query:
            qs = "&".join(
                f"{quote(str(k), safe='-_.~')}={quote(str(v), safe='-_.~')}"
                for k, v in sorted(query.items())
            )
            url = f"{url}?{qs}"
        return url

    def _sign(
        self, method: str, url: str, *, payload: bytes = b"", content_type: str | None = None
    ) -> dict[str, str]:
        return _sigv4_headers(
            method=method,
            url=url,
            region=self._region,
            access_key_id=self._secrets["access_key_id"],
            secret_access_key=self._secrets["secret_access_key"],
            session_token=self._secrets.get("session_token"),
            payload_sha256=hashlib.sha256(payload).hexdigest(),
            content_type=content_type,
        )

    def _full_key(self, path: str, *, allow_empty: bool = False) -> str:
        return join_remote_path(self._prefix, path, allow_empty=allow_empty)

    def _rel_key(self, key: str) -> str:
        clean = key.strip("/")
        if self._prefix and clean.startswith(self._prefix + "/"):
            return clean[len(self._prefix) + 1 :]
        if self._prefix and clean == self._prefix:
            return ""
        return clean

    def test(self) -> dict[str, Any]:
        self.list("", limit=1)
        return {
            "ok": True,
            "remote": self.remote.name,
            "provider": "s3",
            "bucket": self._bucket,
            "region": self._region,
            "prefix": self._prefix,
        }

    def list(self, path: str = "", *, limit: int = 100, cursor: str | None = None) -> CloudListPage:
        rel = normalize_remote_path(path, allow_empty=True)
        full = self._full_key(rel, allow_empty=True)
        prefix = f"{full}/" if full else ""
        query: dict[str, str] = {
            "delimiter": "/",
            "list-type": "2",
            "max-keys": str(max(1, min(int(limit), 200))),
        }
        if prefix:
            query["prefix"] = prefix
        if cursor:
            query["continuation-token"] = cursor
        url = self._object_url("", query)
        headers = self._sign("GET", url)
        try:
            resp = self._client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise CloudError(
                redact_secrets(f"S3 list failed: {type(exc).__name__}", self._secrets)
            ) from None
        if resp.status_code in (401, 403):
            raise CloudAuthError(f"S3 authentication rejected (HTTP {resp.status_code})")
        if resp.status_code == 404:
            raise CloudNotFoundError(f"S3 bucket not found: {self._bucket}")
        if resp.status_code != 200:
            raise CloudError(f"S3 list failed (HTTP {resp.status_code})")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError:
            raise CloudError("S3 returned unreadable XML listing") from None

        entries: list[CloudEntry] = []
        next_token: str | None = None
        for child in root:
            tag = _strip_ns(child.tag)
            if tag == "NextContinuationToken" and child.text:
                next_token = child.text.strip()
            elif tag == "CommonPrefixes":
                sub = next((c.text for c in child if _strip_ns(c.tag) == "Prefix" and c.text), "")
                if sub:
                    dir_rel = self._rel_key(sub)
                    name = dir_rel.rsplit("/", 1)[-1]
                    if name:
                        entries.append(CloudEntry(name=name, path=dir_rel, is_dir=True))
            elif tag == "Contents":
                fields = {_strip_ns(c.tag): (c.text or "") for c in child}
                key = fields.get("Key", "")
                if not key or key == prefix or key.endswith("/"):
                    continue
                obj_rel = self._rel_key(key)
                name = obj_rel.rsplit("/", 1)[-1]
                size_str = fields.get("Size", "")
                entries.append(
                    CloudEntry(
                        name=name,
                        path=obj_rel,
                        is_dir=False,
                        size=int(size_str) if size_str.isdigit() else None,
                        modified=fields.get("LastModified") or None,
                        etag=fields.get("ETag", "").strip('"') or None,
                    )
                )
        entries.sort(key=lambda e: (not e.is_dir, e.name.casefold()))
        return CloudListPage(
            remote=self.remote.name,
            provider="s3",
            path=rel,
            entries=entries,
            next_cursor=next_token,
        )

    def download(self, path: str, *, max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES) -> CloudDownload:
        rel = normalize_remote_path(path, allow_empty=False)
        key = self._full_key(rel, allow_empty=False)
        url = self._object_url(key)
        headers = self._sign("GET", url)
        try:
            with self._client.stream("GET", url, headers=headers) as resp:
                if resp.status_code in (401, 403):
                    raise CloudAuthError(f"S3 download rejected (HTTP {resp.status_code})")
                if resp.status_code == 404:
                    raise CloudNotFoundError(f"S3 object not found: {rel}")
                if resp.status_code != 200:
                    raise CloudError(f"S3 download failed (HTTP {resp.status_code})")
                data, sha = read_bounded_bytes(resp, max_bytes)
                return CloudDownload(
                    remote=self.remote.name,
                    provider="s3",
                    path=rel,
                    name=rel.rsplit("/", 1)[-1],
                    data=data,
                    sha256=sha,
                    content_type=resp.headers.get("content-type"),
                )
        except httpx.HTTPError as exc:
            raise CloudError(
                redact_secrets(f"S3 download failed: {type(exc).__name__}", self._secrets)
            ) from None

    def upload(
        self, path: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> CloudUploadReceipt:
        rel = normalize_remote_path(path, allow_empty=False)
        key = self._full_key(rel, allow_empty=False)
        url = self._object_url(key)
        headers = self._sign("PUT", url, payload=data, content_type=content_type)
        try:
            resp = self._client.put(url, headers=headers, content=data)
        except httpx.HTTPError as exc:
            raise CloudError(
                redact_secrets(f"S3 upload failed: {type(exc).__name__}", self._secrets)
            ) from None
        if resp.status_code in (401, 403):
            raise CloudAuthError(f"S3 upload rejected (HTTP {resp.status_code})")
        if resp.status_code not in (200, 201, 204):
            raise CloudError(f"S3 upload failed (HTTP {resp.status_code})")
        return CloudUploadReceipt(
            remote=self.remote.name,
            provider="s3",
            path=rel,
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            etag=(resp.headers.get("etag") or "").strip('"') or None,
        )
