"""What the cloud remotes do when a token has expired, the network is down, a folder is large or
a build is under way: a push must send the right file, and a listing must not look complete when
it isn't. Every server here is a fake transport."""

import json
import socket
import zipfile
from pathlib import Path

import httpx
import pytest

from tetragon import studio as studio_logic
from tetragon.cloud import CloudError, CloudRemote, CloudSecurityError, CloudStore, client_for
from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon

DROPBOX = CloudRemote("d", "dropbox")
DROPBOX_KEYS = {
    "access_token": "expired",
    "refresh_token": "refresh-me",
    "app_key": "app-key",
    "app_secret": "app-secret",
}
GDRIVE = CloudRemote("g", "gdrive", {"root_folder_id": "root"})
GDRIVE_KEYS = {
    "refresh_token": "refresh-me",
    "client_id": "client-id",
    "client_secret": "client-secret",
}
NEXTCLOUD = CloudRemote("n", "nextcloud", {"url": "https://nc.example.invalid"})
NEXTCLOUD_KEYS = {"username": "u", "password": "app-password"}
S3_KEYS = {"access_key_id": "K1", "secret_access_key": "example-s3-secret"}
BIG = b"x" * 9_000_000


def client(remote, keys, handler):
    return client_for(remote, keys, transport=httpx.MockTransport(handler))


# ------------------------------------------------------------------ tokens and the network


def test_a_large_dropbox_upload_renews_an_expired_token():
    sent = []

    def server(request):
        if request.url.path == "/oauth2/token":
            return httpx.Response(200, json={"access_token": "fresh"})
        if request.headers["authorization"] != "Bearer fresh":
            return httpx.Response(401)
        call = request.url.path.rsplit("/", 1)[-1]
        sent.append((call, len(request.content)))
        if call == "start":
            return httpx.Response(200, json={"session_id": "s1"})
        # Dropbox answers an append with a bare null.
        return httpx.Response(200, json={"id": "id:1"} if call == "finish" else None)

    receipt = client(DROPBOX, DROPBOX_KEYS, server).upload("package.zip", BIG)
    assert receipt.entry_id == "id:1"
    assert [call for call, _ in sent] == ["start", "append_v2", "finish"]
    assert sum(size for _, size in sent) == len(BIG)


@pytest.mark.parametrize(
    ("remote", "keys", "act"),
    [
        (DROPBOX, {k: v for k, v in DROPBOX_KEYS.items() if k != "access_token"}, "list"),
        (DROPBOX, DROPBOX_KEYS, "upload"),
        (GDRIVE, GDRIVE_KEYS, "list"),
        (NEXTCLOUD, NEXTCLOUD_KEYS, "upload"),
    ],
)
def test_a_network_failure_is_a_cloud_error_wherever_it_happens(remote, keys, act):
    def down(request):
        raise httpx.ConnectError("no route", request=request)

    c = client(remote, keys, down)
    with pytest.raises(CloudError, match="ConnectError"):
        c.list("") if act == "list" else c.upload("case/package.zip", BIG)


# ------------------------------------------------------------------ Google Drive


def drive(session="https://www.googleapis.com/upload/drive/v3/files?upload_id=1", token_ok=True):
    """A Drive with an empty root that notes each upload request."""
    calls = []

    def server(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "fresh"})
        if request.method == "GET":
            return httpx.Response(200, json={"files": []})
        calls.append(request)
        if request.url.params.get("uploadType") == "resumable":
            return httpx.Response(200, headers={"location": session})
        return httpx.Response(200, json={"id": "f1", "md5Checksum": "m"})

    return calls, server


def test_a_file_over_five_megabytes_goes_to_google_drive_in_an_upload_session():
    # https://developers.google.com/workspace/drive/api/guides/manage-uploads: multipart is for
    # files of 5 MB or less.
    calls, server = drive()
    receipt = client(GDRIVE, GDRIVE_KEYS, server).upload(
        "Tegning æøå.pdf", BIG, content_type="application/pdf"
    )
    start, put = calls
    assert start.url.params["uploadType"] == "resumable"
    assert start.headers["x-upload-content-length"] == str(len(BIG))
    assert start.headers["x-upload-content-type"] == "application/pdf"
    assert json.loads(start.content) == {"name": "Tegning æøå.pdf", "parents": ["root"]}
    assert (put.method, put.url.params["upload_id"], put.content) == ("PUT", "1", BIG)
    assert receipt.entry_id == "f1"

    calls, server = drive()
    client(GDRIVE, GDRIVE_KEYS, server).upload("small.pdf", b"x")
    assert [c.url.params["uploadType"] for c in calls] == ["multipart"]


def test_an_upload_session_elsewhere_than_google_gets_nothing():
    calls, server = drive(session="https://files.example.com/?upload_id=1")
    with pytest.raises(CloudError):
        client(GDRIVE, GDRIVE_KEYS, server).upload("package.zip", BIG)
    assert len(calls) == 1


# ------------------------------------------------------------------ listings


def test_a_large_nextcloud_folder_is_listed_page_by_page():
    names = [f"f{i:03}.pdf" for i in range(150)]
    body = "".join(
        f"<d:response><d:href>/remote.php/dav/files/u/{n}</d:href><d:propstat><d:prop>"
        "<d:resourcetype/></d:prop></d:propstat></d:response>"
        for n in names
    )

    def server(request):
        return httpx.Response(207, content=f'<d:multistatus xmlns:d="DAV:">{body}</d:multistatus>')

    c = client(NEXTCLOUD, NEXTCLOUD_KEYS, server)
    first = c.list("", limit=100)
    assert first.next_cursor
    second = c.list("", limit=100, cursor=first.next_cursor)
    assert [e.name for e in first.entries + second.entries] == names
    assert second.next_cursor is None
    with pytest.raises(CloudError):
        c.list("", cursor="not one of ours")


def test_listing_the_remotes_asks_no_name_server_and_hides_none(tmp_path, monkeypatch):
    store = CloudStore(tmp_path / "keys")
    store.save_remote("office", "nextcloud", dict(NEXTCLOUD.config), NEXTCLOUD_KEYS)

    def office_dns(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", office_dns)
    assert [r["name"] for r in store.list_remotes()] == ["office"]
    # Using it is still refused.
    with pytest.raises(CloudSecurityError):
        store.get_remote("office")


def test_a_saved_remote_that_no_longer_passes_says_why(tmp_path):
    store = CloudStore(tmp_path / "keys")
    store.save_remote("office", "nextcloud", dict(NEXTCLOUD.config), NEXTCLOUD_KEYS)
    raw = json.loads(store.remotes_file.read_text())
    raw["remotes"]["office"]["config"] = {"url": "http://nc.example.invalid"}
    store.remotes_file.write_text(json.dumps(raw))
    (entry,) = store.list_remotes()
    assert (entry["name"], entry["configured"]) == ("office", False)
    assert "https" in entry["problem"]


# ------------------------------------------------------------------ S3


def test_aws_needs_the_buckets_region(tmp_path):
    store = CloudStore(tmp_path / "keys")
    # Without one the requests went to s3.auto.amazonaws.com, which doesn't exist.
    with pytest.raises(CloudSecurityError, match="region"):
        store.save_remote("a", "s3", {"bucket": "case-files"}, S3_KEYS)
    store.save_remote("a", "s3", {"bucket": "case-files", "region": "eu-north-1"}, S3_KEYS)
    r2 = {"bucket": "case-files", "endpoint": "https://r2.example.invalid"}
    assert store.save_remote("b", "s3", r2, S3_KEYS)["config"]["region"] == "auto"


def test_an_endpoint_written_with_its_default_port_is_signed_as_it_is_sent():
    signed, sent = [], []

    def server(request):
        signed.append(request.headers["authorization"].rsplit("=", 1)[-1])
        sent.append(request.headers["host"])
        return httpx.Response(200, content=b"x")

    import tetragon.cloud.s3 as s3

    class Now(s3.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 28, tzinfo=tz)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(s3, "datetime", Now)
        for port in ("", ":443"):
            config = {
                "bucket": "b-1",
                "region": "r-1",
                "endpoint": f"https://s.example.invalid{port}",
            }
            client(CloudRemote("a", "s3", config), S3_KEYS, server).download("a.pdf")
    # The Host header leaves the default port out, so the signature has to as well.
    assert sent == ["s.example.invalid"] * 2
    assert signed[0] == signed[1]


# ------------------------------------------------------------------ what a push sends


@pytest.fixture
def studio(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "keys"))
    service.workspace.save(Project(id="demo", name="Demo"))
    return service, service.workspace.project_dir("demo")


def build(folder: Path, build_id: str, revision: int, *, current=True):
    (folder / "builds" / build_id).mkdir(parents=True)
    (folder / "builds" / build_id / "building.ifc").write_text(f"revision {revision}")
    if current:
        (folder / "latest-build.json").write_text(
            json.dumps({"build_id": build_id, "revision": revision})
        )


def package(folder: Path, build_id: str, revision: int):
    (folder / "packages").mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / "packages" / f"{build_id}.zip", "w") as bundle:
        bundle.writestr(
            f"{build_id}/manifest.json", json.dumps({"project": {"revision": revision}})
        )


def pushed(service, include):
    return service.cloud_push_project("demo", "any", include=include, dry_run=True)


FIRST, SECOND = "20261228T100000-aaaaaaaa", "20261228T100500-bbbbbbbb"


def test_an_unfinished_build_is_never_sent(studio):
    service, folder = studio
    (folder / "builds" / ".building-x").mkdir(parents=True)
    (folder / "builds" / ".building-x" / "drawing-set.pdf").write_bytes(b"%PDF half")
    with pytest.raises(ValueError, match="no completed build"):
        pushed(service, "latest-build")
    sent = pushed(service, "package")["uploads"]
    assert [u["path"] for u in sent] == ["demo/demo-r0.zip"]


def test_the_latest_build_is_the_one_the_project_points_to(studio):
    service, folder = studio
    build(folder, FIRST, 0)
    # Started from an older model and finished later: the engine leaves the pointer alone.
    build(folder, SECOND, 0, current=False)
    assert [u["path"] for u in pushed(service, "latest-build")["uploads"]] == [
        f"demo/builds/{FIRST}/building.ifc"
    ]


def test_a_package_still_being_written_is_not_sent(studio):
    service, folder = studio
    package(folder, FIRST, 0)
    half = folder / "packages" / ".packaging-x"
    half.mkdir()
    (half / "package.zip").write_bytes(b"PK half")
    assert [u["path"] for u in pushed(service, "package")["uploads"]] == [f"demo/{FIRST}.zip"]


@pytest.mark.parametrize("include", ["latest-build", "package"])
def test_sending_something_older_than_the_model_says_so(studio, include):
    service, folder = studio
    build(folder, FIRST, 0)
    package(folder, FIRST, 0)
    assert pushed(service, include)["warnings"] == []
    service.workspace.save(service.workspace.load("demo"), 0)
    result = pushed(service, include)
    assert result["revision"] == 0
    assert "revision 0" in result["warnings"][0] and "revision 1" in result["warnings"][0]


# ------------------------------------------------------------------ pulls


def test_two_pulls_of_the_same_file_name_keep_their_own_files(studio, monkeypatch):
    service, _ = studio
    config = {"bucket": "b-1", "region": "r-1"}
    service.cloud_configure_remote("s", "s3", config=config, secrets=S3_KEYS)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"%PDF " + request.url.path.encode())
    )
    attach, nested = service.workspace.import_reference, []

    def pull(path):
        return service.cloud_pull_reference(
            "demo", "s", path, expected_revision=0, dry_run=True, transport=transport
        )

    def meanwhile(*args, **kwargs):
        if not nested:
            nested.append(None)
            nested[0] = pull("second/plan.pdf")
        return attach(*args, **kwargs)

    monkeypatch.setattr(service.workspace, "import_reference", meanwhile)
    first = pull("first/plan.pdf")
    for result in (first, nested[0]):
        assert result["reference_id"] == "src_" + result["sha256"][:16]
    assert first["sha256"] != nested[0]["sha256"]


def test_studio_asks_for_the_next_files_of_a_long_folder():
    assert studio_logic.cloud_ls_args("nc", "Plans", cursor="100")[-2:] == ["--cursor", "100"]
