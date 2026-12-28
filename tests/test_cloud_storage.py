"""Comprehensive tests and architecture fitness checks for Dropbox, Google Drive, S3, and Nextcloud."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from tetragon.cloud import (
    PROVIDERS,
    CloudAuthError,
    CloudNotFoundError,
    CloudSecurityError,
    CloudStore,
    client_for,
    normalize_remote_path,
    validate_endpoint_url,
    validate_remote_name,
)
from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon

# ------------------------------------------------------------------ architecture fitness checks


def test_architecture_fitness_cloud_module_boundaries():
    """ADR-001 fitness check: tetragon.cloud stays independent of FreeCAD/Blender workers and GUI."""
    cloud_dir = Path(__file__).resolve().parents[1] / "src" / "tetragon" / "cloud"
    forbidden = {
        "FreeCAD",
        "FreeCADGui",
        "PySide",
        "PySide2",
        "PySide6",
        "tetragon.worker",
        "tetragon.blender_worker",
    }
    for py_file in sorted(cloud_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, (
                        f"{py_file.name} imports {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module not in forbidden
                assert node.module.split(".")[0] not in forbidden


def test_security_ssrf_paths_and_private_store(tmp_path):
    # Path traversal and control characters rejected
    for bad_path in ("../secret", "a/../b", "a\\b", "bad\x00name", "x" * 513):
        with pytest.raises(CloudSecurityError):
            normalize_remote_path(bad_path)
    assert normalize_remote_path("/cases//1234/plan.pdf/") == "cases/1234/plan.pdf"

    # Remote name validation
    for bad_name in ("", "../x", "Upper", "has space", "-dash"):
        with pytest.raises(CloudSecurityError):
            validate_remote_name(bad_name)
    assert validate_remote_name("studio-r2_01") == "studio-r2_01"

    # SSRF guards: reject HTTP, metadata IP, RFC1918, loopback, embedded credentials, query strings
    for bad_url in (
        "http://cloud.example.dk",
        "https://169.254.169.254",
        "https://127.0.0.1",
        "https://10.0.0.5",
        "https://192.168.1.10",
        "https://localhost/dav",
        "https://user:pass@cloud.example.dk",
        "https://cloud.example.dk?token=abc",
        "https://cloud.example.dk/../etc",
    ):
        with pytest.raises(CloudSecurityError):
            validate_endpoint_url(bad_url)
    assert (
        validate_endpoint_url("https://cloud.example.invalid/") == "https://cloud.example.invalid"
    )

    # Secret store isolation: secrets never enter remotes.json or list_remotes()
    store = CloudStore(tmp_path / "creds")
    secret_tok = "example-dropbox-token"
    saved = store.save_remote(
        "studio-dbx",
        "dropbox",
        config={"root_path": "/Cases"},
        secrets={"access_token": secret_tok},
    )
    assert saved["configured"] is True
    assert secret_tok not in json.dumps(saved)
    assert secret_tok not in (tmp_path / "creds" / "remotes.json").read_text(encoding="utf-8")
    assert secret_tok not in json.dumps(store.list_remotes())

    # Reject insecure permissions and symlinks on secret file
    sec_path = tmp_path / "creds" / "cloud" / "studio-dbx.json"
    assert (sec_path.stat().st_mode & 0o777) == 0o600
    sec_path.chmod(0o644)
    assert store.has_valid_credentials("studio-dbx", "dropbox") is False
    with pytest.raises(CloudSecurityError):
        store.load_secrets("studio-dbx", "dropbox")
    sec_path.chmod(0o600)

    # Reject symlink secret
    real_file = tmp_path / "real.json"
    real_file.write_text(json.dumps({"access_token": secret_tok}), encoding="utf-8")
    real_file.chmod(0o600)
    sec_path.unlink()
    sec_path.symlink_to(real_file)
    with pytest.raises(CloudSecurityError):
        store.load_secrets("studio-dbx", "dropbox")


# ------------------------------------------------------------------ Dropbox provider


def test_dropbox_provider_refresh_list_download_and_chunked_upload(tmp_path, monkeypatch):
    import tetragon.cloud.dropbox as dbx_mod

    monkeypatch.setattr(
        dbx_mod, "CHUNK_SIZE", 10
    )  # exercise chunked upload session with tiny payload
    stored: dict[str, bytes] = {"/Cases/1234/plan.pdf": b"%PDF-1.6\n%dropbox-plan\n%%EOF"}
    sessions: dict[str, bytearray] = {}
    refreshed = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth2/token":
            refreshed.append(True)
            return httpx.Response(200, json={"access_token": "example-fresh-token"})
        auth = request.headers.get("Authorization")
        if auth != "Bearer example-fresh-token":
            return httpx.Response(401, json={"error_summary": "expired_access_token"})
        if request.url.path == "/2/users/get_current_account":
            return httpx.Response(
                200,
                json={
                    "name": {"display_name": "Studio Architect"},
                    "email": "arch@example.invalid",
                },
            )
        if request.url.path == "/2/files/list_folder":
            body = json.loads(request.content)
            assert body["path"] == "/Cases"
            return httpx.Response(
                200,
                json={
                    "entries": [
                        {
                            ".tag": "folder",
                            "name": "1234",
                            "path_display": "/Cases/1234",
                            "id": "id:f1",
                        },
                        {
                            ".tag": "file",
                            "name": "brief.pdf",
                            "path_display": "/Cases/brief.pdf",
                            "size": 1200,
                            "server_modified": "2026-12-27T10:00:00Z",
                            "id": "id:a1",
                            "content_hash": "h1",
                        },
                    ],
                    "has_more": False,
                },
            )
        if request.url.path == "/2/files/download":
            arg = json.loads(request.headers["Dropbox-API-Arg"])
            data = stored.get(arg["path"])
            if data is None:
                return httpx.Response(409, json={"error_summary": "path/not_found"})
            return httpx.Response(200, content=data, headers={"content-type": "application/pdf"})
        if request.url.path == "/2/files/upload":
            arg = json.loads(request.headers["Dropbox-API-Arg"])
            stored[arg["path"]] = bytes(request.content)
            return httpx.Response(200, json={"id": "id:up1", "content_hash": "ch1"})
        if request.url.path == "/2/files/upload_session/start":
            sessions["s1"] = bytearray(request.content)
            return httpx.Response(200, json={"session_id": "s1"})
        if request.url.path == "/2/files/upload_session/append_v2":
            sessions["s1"].extend(request.content)
            return httpx.Response(200, content=b"")
        if request.url.path == "/2/files/upload_session/finish":
            arg = json.loads(request.headers["Dropbox-API-Arg"])
            sessions["s1"].extend(request.content)
            stored[arg["commit"]["path"]] = bytes(sessions["s1"])
            return httpx.Response(200, json={"id": "id:big1", "content_hash": "chbig"})
        return httpx.Response(404)

    store = CloudStore(tmp_path / "creds")
    store.save_remote(
        "dbx",
        "dropbox",
        config={"root_path": "Cases"},
        secrets={
            "access_token": "expired_tok",
            "refresh_token": "ref_1",
            "app_key": "k1",
            "app_secret": "s1",
        },
    )
    remote = store.get_remote("dbx")
    client = client_for(
        remote, store.load_secrets("dbx", "dropbox"), transport=httpx.MockTransport(handler)
    )
    try:
        t = client.test()
        assert t["ok"] is True and t["account"] == "Studio Architect"
        assert len(refreshed) == 1

        page = client.list("")
        assert [e.name for e in page.entries] == ["1234", "brief.pdf"]
        assert page.entries[0].is_dir is True and page.entries[0].path == "1234"

        dl = client.download("1234/plan.pdf")
        assert dl.data == b"%PDF-1.6\n%dropbox-plan\n%%EOF"
        assert dl.sha256 == hashlib.sha256(dl.data).hexdigest()

        with pytest.raises(CloudNotFoundError):
            client.download("missing.pdf")

        # Small upload
        small = client.upload("out/small.txt", b"hello")
        assert stored["/Cases/out/small.txt"] == b"hello"
        assert small.size == 5

        # Chunked upload (> CHUNK_SIZE=10)
        big_payload = b"0123456789abcdefghijklmno"
        big = client.upload("out/delivery.zip", big_payload, content_type="application/zip")
        assert stored["/Cases/out/delivery.zip"] == big_payload
        assert big.sha256 == hashlib.sha256(big_payload).hexdigest()
    finally:
        client.close()


# ------------------------------------------------------------------ Google Drive provider


def test_gdrive_provider_list_download_and_multipart_upload(tmp_path):
    folders = {"root": [], "fld_1234": []}
    files_db: dict[str, dict] = {
        "file_plan": {
            "id": "file_plan",
            "name": "facade.pdf",
            "mimeType": "application/pdf",
            "size": "24",
            "parents": ["fld_1234"],
            "bytes": b"%PDF-1.7\n%gdrive\n%%EOF",
        }
    }
    folders["root"].append(
        {"id": "fld_1234", "name": "1234", "mimeType": "application/vnd.google-apps.folder"}
    )
    folders["fld_1234"].append(files_db["file_plan"])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/drive/v3/about":
            return httpx.Response(
                200,
                json={"user": {"displayName": "Case Team", "emailAddress": "team@example.invalid"}},
            )
        if request.url.path == "/drive/v3/files" and request.method == "GET":
            qs = parse_qs(urlsplit(str(request.url)).query)
            q = qs.get("q", [""])[0]
            parent = q.split("'")[1]
            items = list(folders.get(parent, []))
            if "name = '" in q:
                wanted = q.split("name = '", 1)[1].split("'", 1)[0]
                items = [it for it in items if it["name"] == wanted]
            if "application/vnd.google-apps.folder" in q:
                items = [
                    it for it in items if it["mimeType"] == "application/vnd.google-apps.folder"
                ]
            return httpx.Response(
                200,
                json={"files": [{k: v for k, v in it.items() if k != "bytes"} for it in items]},
            )
        if request.url.path == "/drive/v3/files" and request.method == "POST":
            meta = json.loads(request.content)
            new_id = "fld_" + meta["name"]
            entry = {"id": new_id, "name": meta["name"], "mimeType": meta["mimeType"]}
            folders.setdefault(meta["parents"][0], []).append(entry)
            folders.setdefault(new_id, [])
            return httpx.Response(200, json=entry)
        if request.url.path.startswith("/drive/v3/files/") and request.method == "GET":
            fid = request.url.path.rsplit("/", 1)[-1]
            item = files_db.get(fid)
            if not item:
                return httpx.Response(404)
            return httpx.Response(
                200, content=item["bytes"], headers={"content-type": item["mimeType"]}
            )
        if request.url.path.startswith("/upload/drive/v3/files"):
            raw = request.content
            # Extract multipart JSON metadata & binary payload
            ct = request.headers["Content-Type"]
            boundary = ct.split("boundary=", 1)[1].encode()
            parts = raw.split(b"--" + boundary)
            meta = json.loads(parts[1].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n"))
            payload = parts[2].split(b"\r\n\r\n", 1)[1].rstrip(b"\r\n")
            fid = "file_up_" + meta["name"]
            entry = {
                "id": fid,
                "name": meta["name"],
                "mimeType": "application/zip",
                "size": str(len(payload)),
                "md5Checksum": hashlib.md5(payload).hexdigest(),
                "bytes": payload,
            }
            files_db[fid] = entry
            if "parents" in meta:
                folders.setdefault(meta["parents"][0], []).append(entry)
            return httpx.Response(
                200, json={"id": fid, "name": meta["name"], "md5Checksum": entry["md5Checksum"]}
            )
        return httpx.Response(404)

    store = CloudStore(tmp_path / "creds")
    store.save_remote(
        "gdrive",
        "gdrive",
        config={"root_folder_id": "root"},
        secrets={"access_token": "gd_tok_1"},
    )
    client = client_for(
        store.get_remote("gdrive"),
        store.load_secrets("gdrive", "gdrive"),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.test()["account"] == "Case Team"
        root_page = client.list("")
        assert [e.name for e in root_page.entries] == ["1234"]
        sub_page = client.list("1234")
        assert [e.path for e in sub_page.entries] == ["1234/facade.pdf"]

        dl = client.download("1234/facade.pdf")
        assert dl.data == b"%PDF-1.7\n%gdrive\n%%EOF"

        up = client.upload(
            "Deliveries/pack.zip", b"PK\x03\x04zipdata", content_type="application/zip"
        )
        assert up.entry_id == "file_up_pack.zip"
        assert files_db["file_up_pack.zip"]["bytes"] == b"PK\x03\x04zipdata"
    finally:
        client.close()


# ------------------------------------------------------------------ S3 / S3-compatible provider


def test_s3_provider_sigv4_list_download_and_upload(tmp_path):
    objects: dict[str, bytes] = {"cases/1234/plan.pdf": b"%PDF-1.5\n%s3-plan\n%%EOF"}
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKIA_TEST/")
        assert "SignedHeaders=" in auth and "Signature=" in auth
        assert request.headers.get("x-amz-content-sha256")
        seen_auth.append(auth)

        qs = parse_qs(urlsplit(str(request.url)).query)
        if request.method == "GET" and qs.get("list-type") == ["2"]:
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                "<CommonPrefixes><Prefix>cases/1234/</Prefix></CommonPrefixes>"
                "<Contents><Key>cases/readme.txt</Key><Size>12</Size>"
                '<LastModified>2026-12-27T12:00:00Z</LastModified><ETag>"e1"</ETag></Contents>'
                "</ListBucketResult>"
            )
            return httpx.Response(
                200, content=xml.encode(), headers={"content-type": "application/xml"}
            )
        # Path-style custom endpoint: /my-bucket/<key>
        key = request.url.path.lstrip("/").split("/", 1)[1]
        if request.method == "GET":
            data = objects.get(key)
            if data is None:
                return httpx.Response(404)
            return httpx.Response(200, content=data, headers={"content-type": "application/pdf"})
        if request.method == "PUT":
            objects[key] = bytes(request.content)
            return httpx.Response(200, headers={"etag": '"put-etag-1"'})
        return httpx.Response(405)

    store = CloudStore(tmp_path / "creds")
    store.save_remote(
        "r2",
        "s3",
        config={
            "bucket": "my-bucket",
            "region": "auto",
            "endpoint": "https://r2.example.invalid",
            "prefix": "cases",
        },
        secrets={"access_key_id": "AKIA_TEST", "secret_access_key": "example-s3-secret"},
    )
    client = client_for(
        store.get_remote("r2"),
        store.load_secrets("r2", "s3"),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.test()["bucket"] == "my-bucket"
        page = client.list("")
        assert [(e.name, e.is_dir, e.path) for e in page.entries] == [
            ("1234", True, "1234"),
            ("readme.txt", False, "readme.txt"),
        ]
        dl = client.download("1234/plan.pdf")
        assert dl.data == b"%PDF-1.5\n%s3-plan\n%%EOF"

        up = client.upload("1234/delivery.zip", b"PK\x03\x04s3zip", content_type="application/zip")
        assert objects["cases/1234/delivery.zip"] == b"PK\x03\x04s3zip"
        assert up.etag == "put-etag-1"
        assert len(seen_auth) >= 4
    finally:
        client.close()


# ------------------------------------------------------------------ Nextcloud WebDAV provider


def test_nextcloud_webdav_propfind_mkcol_get_put(tmp_path):
    files: dict[str, bytes] = {
        "/remote.php/dav/files/alice/Tetragon/1234/plan.pdf": b"%PDF-1.6\n%nc\n%%EOF"
    }
    created_dirs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if not request.headers.get("Authorization", "").startswith("Basic "):
            return httpx.Response(401)
        if request.method == "PROPFIND":
            xml = (
                '<?xml version="1.0"?>'
                '<d:multistatus xmlns:d="DAV:">'
                "<d:response><d:href>/remote.php/dav/files/alice/Tetragon/</d:href>"
                "<d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>"
                "<d:response><d:href>/remote.php/dav/files/alice/Tetragon/1234/</d:href>"
                "<d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>"
                "<d:response><d:href>/remote.php/dav/files/alice/Tetragon/notes.pdf</d:href>"
                "<d:propstat><d:prop><d:resourcetype/><d:getcontentlength>4096</d:getcontentlength>"
                "<d:getcontenttype>application/pdf</d:getcontenttype></d:prop></d:propstat></d:response>"
                "</d:multistatus>"
            )
            return httpx.Response(
                207, content=xml.encode(), headers={"content-type": "application/xml"}
            )
        if request.method == "MKCOL":
            created_dirs.append(request.url.path)
            return httpx.Response(201)
        if request.method == "GET":
            data = files.get(request.url.path)
            return httpx.Response(200, content=data) if data is not None else httpx.Response(404)
        if request.method == "PUT":
            files[request.url.path] = bytes(request.content)
            return httpx.Response(201, headers={"etag": '"nc-1"'})
        return httpx.Response(405)

    store = CloudStore(tmp_path / "creds")
    store.save_remote(
        "nc",
        "nextcloud",
        config={"url": "https://cloud.example.invalid", "root_path": "Tetragon"},
        secrets={"username": "alice", "password": "app-password-secret"},
    )
    client = client_for(
        store.get_remote("nc"),
        store.load_secrets("nc", "nextcloud"),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.test()["account"] == "alice"
        page = client.list("")
        assert [(e.name, e.is_dir, e.path) for e in page.entries] == [
            ("1234", True, "1234"),
            ("notes.pdf", False, "notes.pdf"),
        ]
        dl = client.download("1234/plan.pdf")
        assert dl.data == b"%PDF-1.6\n%nc\n%%EOF"
        up = client.upload(
            "out/sub/package.zip", b"PK\x03\x04nczip", content_type="application/zip"
        )
        assert "/remote.php/dav/files/alice/Tetragon/out/" in created_dirs
        assert "/remote.php/dav/files/alice/Tetragon/out/sub/" in created_dirs
        assert (
            files["/remote.php/dav/files/alice/Tetragon/out/sub/package.zip"] == b"PK\x03\x04nczip"
        )
        assert up.etag == "nc-1"
    finally:
        client.close()


# ------------------------------------------------------------------ Service, MCP, CLI & Studio integration


def test_service_pull_reference_and_push_project_end_to_end(tmp_path):
    settings = Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")
    service = Tetragon(settings)
    proj = service.workspace.save(Project(id="case1234", name="Case 1234"))

    bucket_data: dict[str, bytes] = {"plans/stueplan.pdf": b"%PDF-1.6\n%floorplan\n%%EOF"}

    def s3_handler(request: httpx.Request) -> httpx.Response:
        key = request.url.path.lstrip("/").split("/", 1)[1]
        if request.method == "GET":
            data = bucket_data.get(key)
            return httpx.Response(200, content=data) if data else httpx.Response(404)
        if request.method == "PUT":
            bucket_data[key] = bytes(request.content)
            return httpx.Response(200, headers={"etag": '"e-up"'})
        return httpx.Response(405)

    transport = httpx.MockTransport(s3_handler)
    service.cloud_configure_remote(
        "archive",
        "s3",
        config={
            "bucket": "studio-cases",
            "region": "eu-north-1",
            "endpoint": "https://s3.example.invalid",
        },
        secrets={"access_key_id": "K1", "secret_access_key": "example-s3-secret"},
    )
    listing = service.cloud_list_remotes()
    assert [p["id"] for p in listing["providers"]] == list(PROVIDERS)
    assert listing["remotes"][0]["name"] == "archive"
    assert "example-s3-secret" not in json.dumps(listing)

    # Pull cloud PDF directly into project as a content-addressed reference
    dry = service.cloud_pull_reference(
        proj.id,
        "archive",
        "plans/stueplan.pdf",
        expected_revision=0,
        dry_run=True,
        transport=transport,
    )
    assert dry["dry_run"] is True and dry["duplicate"] is False

    pulled = service.cloud_pull_reference(
        proj.id, "archive", "plans/stueplan.pdf", expected_revision=0, transport=transport
    )
    assert pulled["revision"] == 1
    assert pulled["note"] == "S3 / Object Storage · archive · plans/stueplan.pdf"
    reloaded = service.workspace.load(proj.id)
    assert len(reloaded.references) == 1
    assert "example-s3-secret" not in json.dumps(reloaded.model_dump(mode="json"))

    # Push project package ZIP back to S3
    pushed = service.cloud_push_project(
        proj.id, "archive", remote_prefix="deliveries/1234", include="package", transport=transport
    )
    assert len(pushed["uploads"]) == 1
    uploaded_key = pushed["uploads"][0]["path"]
    assert uploaded_key == "deliveries/1234/case1234-r1.zip"
    assert uploaded_key in bucket_data
    assert hashlib.sha256(bucket_data[uploaded_key]).hexdigest() == pushed["uploads"][0]["sha256"]

    # Check Settings.status() reports cloud_remotes without leaking secrets
    status = settings.status()
    assert status["cloud_remotes"][0]["name"] == "archive"
    assert "example-s3-secret" not in json.dumps(status)


def test_mcp_and_studio_cloud_tools_registered(tmp_path):
    from tetragon import studio
    from tetragon.server import TOOLS, TOOLSETS, create_server

    for name in (
        "cloud_list_remotes",
        "cloud_browse",
        "cloud_pull_reference",
        "cloud_push_project",
    ):
        assert name in TOOLS
        assert name in TOOLSETS["sources"]
    settings = Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")
    mcp = create_server(Tetragon(settings), toolsets="all")
    assert mcp is not None

    # Studio stdlib helpers stay pure and produce valid CLI arg lists
    assert studio.cloud_list_args() == ["cloud", "list"]
    assert studio.cloud_ls_args("dbx", "Cases") == ["cloud", "ls", "dbx", "Cases", "--limit", "100"]
    sec_file, sec_dir = studio.write_cloud_secret_temp({"access_token": "tok"})
    try:
        assert (sec_file.stat().st_mode & 0o777) == 0o600
        args = studio.cloud_add_args(
            "dbx", "dropbox", config={"root_path": "Cases"}, secret_file=sec_file
        )
        assert "--secret-file" in args and "tok" not in " ".join(args)
    finally:
        studio._remove_key_file(sec_file, sec_dir)


def test_auth_error_on_missing_secrets(tmp_path):
    store = CloudStore(tmp_path / "creds")
    with pytest.raises(CloudAuthError):
        store.save_remote(
            "bad", "s3", config={"bucket": "valid-bucket"}, secrets={"access_key_id": "only-id"}
        )
