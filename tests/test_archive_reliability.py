"""Municipal archive regressions: modern PDFs, slow pages, withdrawn documents and the queue."""

from __future__ import annotations

import base64
import os
import shutil
import sqlite3
import time
import zlib
from datetime import UTC, datetime, timedelta

import pytest
from test_archive_adapters import FakePortalBackend, _policy_with_batch
from test_archive_intake import make_synthetic_pdf

import tetragon.archives.pages as pages_module
from tetragon.archives import ArchiveBatchQueue, ArchiveCatalogue, IntakeError, _pdf_worker
from tetragon.archives.adapters import PortalSelection
from tetragon.archives.filarkiv import FilArkivAdapter
from tetragon.archives.intake import run_pdf_worker
from tetragon.archives.pages import (
    classify_page_text,
    create_page_derivative,
    derivative_to_parent_page_point,
)
from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon
from tetragon.storage import ConflictError

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
needs_poppler = pytest.mark.skipif(not shutil.which("pdftoppm"), reason="poppler isn't installed")


def stream(data: bytes, extra: bytes = b"", *, end: bytes = b"\nendstream") -> bytes:
    return b"<< /Length %d %s >>\nstream\n" % (len(data), extra) + data + end


def classic_pdf(objects: list[bytes]) -> bytes:
    """Objects 1, 2, … as a PDF 1.4 with a plain cross-reference table."""
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return out + (
        b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\n"
        b"startxref\n%d\n%%%%EOF\n" % (len(offsets) + 1, table, len(offsets) + 1, len(out))
    )


FONT = b"/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >>"


def one_page(content: bytes, page: bytes = b"/MediaBox [0 0 842 595]", tree: bytes = b"") -> bytes:
    return classic_pdf(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 %s >>" % tree,
            b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R %s %s >>" % (FONT, page),
            content,
        ]
    )


def modern_pdf(text: bytes) -> bytes:
    """The same page as PDF 1.5 writes it: every object but the text packed in an object stream."""
    packed = [
        b"<< /Type /Catalog /Pages 2 0 R /OpenAction << /S /JavaScript /JS (app.alert\\(1\\)) >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Contents 4 0 R %s >>" % FONT,
    ]
    offsets = [sum(len(p) + 1 for p in packed[:i]) for i in range(len(packed))]
    head = b" ".join(b"%d %d" % (n, o) for n, o in enumerate(offsets, 1)) + b" "
    body = zlib.compress(head + b" ".join(packed))
    flate = b"/Filter /FlateDecode "
    out = b"%PDF-1.5\n"
    at4 = len(out)
    out += b"4 0 obj\n%s\nendobj\n" % stream(b"BT /F1 12 Tf 50 500 Td (%s) Tj ET" % text)
    at5 = len(out)
    out += b"5 0 obj\n%s\nendobj\n" % stream(
        body, flate + b"/Type /ObjStm /N 3 /First %d" % len(head)
    )
    at6 = len(out)
    rows = [(0, 0, 255), (2, 5, 0), (2, 5, 1), (2, 5, 2), (1, at4, 0), (1, at5, 0), (1, at6, 0)]
    xref = b"".join(bytes([kind]) + at.to_bytes(2, "big") + bytes([i]) for kind, at, i in rows)
    out += b"6 0 obj\n%s\nendobj\n" % stream(
        zlib.compress(xref), flate + b"/Type /XRef /W [1 2 1] /Size 7 /Root 1 0 R"
    )
    return out + b"startxref\n%d\n%%%%EOF\n" % at6


@pytest.fixture
def archive(tmp_path):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    service = Tetragon(Settings(workspace=tmp_path / "ws", source_roots=(downloads,)))
    service.workspace.save(Project(id="demo", name="Demo"))

    def take_in(data: bytes, municipality: str = "0101") -> str:
        source = downloads / f"{len(list(downloads.iterdir()))}.pdf"
        source.write_bytes(data)
        return service.archive_intake_manual(source, "b1", municipality)["acquisition"][
            "acquisition_id"
        ]

    service.take_in = take_in
    return service


@pytest.fixture(params=["own parser", "poppler"])
def reader(request, monkeypatch):
    """`inspect_pdf_file` without and with poppler's tools."""
    if request.param == "own parser":
        monkeypatch.setattr(_pdf_worker.shutil, "which", lambda name: None)
    elif not shutil.which("pdfinfo"):
        pytest.skip("poppler isn't installed")
    return _pdf_worker.inspect_pdf_file


# ------------------------------------------------------------------ reading PDFs


def test_a_pdf_with_object_streams_is_read(tmp_path, reader):
    path = tmp_path / "modern.pdf"
    path.write_bytes(modern_pdf(b"Etageplan 1:100"))
    result = reader(path)
    assert result["valid"], result
    [page] = result["pages"]
    assert (page["width_pt"], page["height_pt"], page["text"]) == (842, 595, "Etageplan 1:100")
    # Scripts packed with the other objects are still noticed.
    assert {"embedded_javascript_ignored", "open_action_ignored"} <= set(
        result["security_warnings"]
    )


SHOW = b"BT /F1 12 Tf 50 500 Td (Etageplan 1:100) Tj ET"


@pytest.mark.parametrize(
    "content",
    [
        stream(b"BT /F1 12 Tf 50 500 Td [(E) 4 (ta) -8 (geplan) -278 (1:100)] TJ ET"),
        stream(b"BT /F1 12 Tf 50 500 Td <4574616765706C616E20313A313030> Tj ET"),
        stream(zlib.compress(SHOW), b"/Filter /FlateDecode", end=b"endstream"),
        stream(
            base64.a85encode(zlib.compress(SHOW)) + b"~>",
            b"/Filter [ /ASCII85Decode /FlateDecode ]",
        ),
    ],
    ids=["kerned", "hex", "no newline before endstream", "ascii85"],
)
def test_text_is_read_as_it_shows(tmp_path, reader, content):
    path = tmp_path / "page.pdf"
    path.write_bytes(one_page(content))
    assert reader(path)["pages"][0]["text"] == "Etageplan 1:100"


def test_glyph_codes_are_not_taken_for_text(tmp_path, monkeypatch):
    monkeypatch.setattr(_pdf_worker.shutil, "which", lambda name: None)
    path = tmp_path / "chrome.pdf"
    path.write_bytes(one_page(stream(b"BT /F1 12 Tf <00280057004400> Tj (Snit) Tj ET")))
    assert _pdf_worker.inspect_pdf_file(path)["pages"][0]["text"] == "Snit"


def test_page_size_and_rotation_come_down_the_page_tree(tmp_path, reader):
    path = tmp_path / "inherited.pdf"
    path.write_bytes(
        one_page(stream(SHOW), page=b"", tree=b"/MediaBox [0 0 1684 1191] /Rotate 270")
    )
    [page] = reader(path)["pages"]
    assert (page["width_pt"], page["height_pt"], page["rotation_deg"]) == (1684, 1191, 270)


def test_a_page_too_large_to_read_is_still_a_page(tmp_path, monkeypatch):
    monkeypatch.setattr(_pdf_worker.shutil, "which", lambda name: None)
    monkeypatch.setattr(_pdf_worker, "MAX_STREAM_DECOMPRESSED_BYTES", 1000)
    path = tmp_path / "vectors.pdf"
    lines = zlib.compress(b"0 0 m 10 10 l S\n" * 1000)
    path.write_bytes(one_page(stream(lines, b"/Filter /FlateDecode")))
    result = _pdf_worker.inspect_pdf_file(path)
    assert result["valid"] and result["pages"][0]["text"] == ""


@pytest.mark.parametrize(
    "text, revision, status",
    [
        ("Etageplan Rev. B Godkendt 1908", "B", "approved"),
        ("Etageplan IKKE GODKENDT", None, "unverified"),
        ("Etageplan ikke endeligt godkendt, forslag", None, "proposed"),
        ("Etageplan Revideret 12.03.1998", None, "unverified"),
        ("Etageplan Rev. dato 12.03.1998 Rev. C", "C", "unverified"),
        ("Etageplan Rev.nr. P01", "P01", "unverified"),
        ("Etageplan Revision: 2", "2", "unverified"),
        ("Etageplan Rev. 12.03.1998", None, "unverified"),
    ],
)
def test_status_and_revision_from_the_words(text, revision, status):
    found = classify_page_text(text)
    assert (found["revision"], found["status_value"]) == (revision, status)


# ------------------------------------------------------------------ reviewing and drawing pages


def drawing_worker(monkeypatch, draw):
    """Let the real worker read the file, and `draw(page numbers)` answer for the drawing."""
    calls = []

    def worker(path, **kwargs):
        wanted = kwargs.pop("render_pages", None)
        if not wanted:
            return {**run_pdf_worker(path, **kwargs), "renderer_available": True}
        calls.append(wanted)
        found = {**run_pdf_worker(path), "renderer_available": True}
        for page in found["pages"]:
            if page["page_number"] in wanted:
                page["preview"] = draw(page["page_number"], kwargs)
        return found

    monkeypatch.setattr(pages_module, "run_pdf_worker", worker)
    return calls


def drawn(number, kwargs):
    path = kwargs["preview_dir"] / f"page-{number:04d}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"png")
    return {"rendered": True, "path": str(path), "width_px": 1, "height_px": 1}


def test_a_page_that_cannot_be_drawn_costs_only_its_preview(archive, monkeypatch):
    def draw(number, kwargs):
        if number == 9:
            raise IntakeError("parser_timeout", "too slow")
        if number == 2:
            return {"rendered": False, "reason": "render_timeout"}
        return drawn(number, kwargs)

    calls = drawing_worker(monkeypatch, draw)
    acq = archive.take_in(make_synthetic_pdf([{"text": "Etageplan 1:100"}] * 10))
    review = archive.archive_review(acq)
    assert [p["primary_label"] for p in review["pages"]] == ["etageplan"] * 10
    assert [p["page_number"] for p in review["pages"] if not p["preview_relpath"]] == [2, 9, 10]
    assert "page 2 (render_timeout)" in " ".join(review["warnings"])
    assert "page 9, 10 (parser_timeout)" in " ".join(review["warnings"])
    assert archive.archive_pages(acq)["total"] == 10
    assert archive._archive_catalogue().get_acquisition(acq)["review_status"] == "reviewed"

    # Another review draws the missing ones only.
    calls.clear()
    monkeypatch.undo()
    calls = drawing_worker(monkeypatch, drawn)
    again = archive.archive_review(acq)
    assert calls == [[2, 9, 10]]
    assert again["warnings"] == [] and all(p["preview_relpath"] for p in again["pages"])
    assert [p["review_id"] for p in again["pages"]] == [p["review_id"] for p in review["pages"]]


@needs_poppler
def test_a_large_sheet_is_drawn_within_the_pixel_limit(archive):
    acq = archive.take_in(
        make_synthetic_pdf(
            [{"text": "Snit"}, {"text": "Facade", "width_pt": 9000, "height_pt": 7000}]
        )
    )
    review = archive.archive_review(acq)
    assert review["warnings"] == []
    small, large = review["pages"]
    assert (small["width_px"], small["height_px"]) == (794, 1123)
    assert 10_000_000 < large["width_px"] * large["height_px"] <= 12_100_000


def test_a_page_that_cannot_be_drawn_is_not_attached_as_the_whole_pdf(archive, monkeypatch):
    acq = archive.take_in(make_synthetic_pdf([{"text": "Brev"}, {"text": "Etageplan"}]))
    drawing_worker(monkeypatch, lambda n, k: {"rendered": False, "reason": "render_timeout"})
    with pytest.raises(IntakeError) as error:
        archive.archive_attach(acq, "demo", 0, page_index=2)
    assert error.value.code == "render_failed"
    assert archive.workspace.load("demo").references == []


def test_no_tool_outlives_the_worker(tmp_path, monkeypatch):
    tools = tmp_path / "bin"
    tools.mkdir()
    pid_file = tmp_path / "pid"
    fake = tools / "pdftoppm"
    fake.write_text(f"#!/bin/sh\necho $$ > {pid_file}\nexec sleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    path = tmp_path / "page.pdf"
    path.write_bytes(one_page(stream(SHOW)))
    result = run_pdf_worker(path, timeout_s=8, preview_dir=tmp_path / "out", render_pages=[1])
    assert result["pages"][0]["preview"]["reason"] == "render_timeout"
    pid = int(pid_file.read_text())
    for _ in range(20):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("pdftoppm is still running")


@needs_poppler
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_a_crop_of_a_turned_page_maps_back_to_the_page(archive, turn):
    from PIL import Image

    # A black mark whose centre is 100 pt from the page's left and 100 pt from its top.
    page = b"/MediaBox [0 0 842 595] /Rotate %d" % turn
    acq = archive.take_in(one_page(stream(b"0 g 90 485 20 20 re f"), page=page))
    crop = {0: [0, 0, 0.5, 0.5], 90: [0.5, 0, 1, 0.5], 180: [0.5, 0.5, 1, 1], 270: [0, 0.5, 0.5, 1]}
    catalogue = archive._archive_catalogue()
    made = create_page_derivative(
        workspace=archive.workspace, catalogue=catalogue, acquisition_id=acq, page_index=1,
        crop_norm=crop[turn],
    )  # fmt: skip
    with Image.open(catalogue.directory / made["derivative_relpath"]) as image:
        left, top, right, bottom = image.convert("L").point(lambda v: 255 * (v < 128)).getbbox()
    centre = ((left + right) / 2, (top + bottom) / 2)
    assert derivative_to_parent_page_point(made["transform"], centre) == pytest.approx(
        [100, 100], abs=0.5
    )


# ------------------------------------------------------------------ what may be used


def attached_page(archive):
    acq = archive.take_in(make_synthetic_pdf([{"text": "Etageplan"}, {"text": "Snit"}]))
    page = archive.archive_attach(acq, "demo", 0, page_index=1, note="Målt af NN")
    return acq, page


def calibrate(archive, derivative_id):
    return archive.archive_calibrate_page(
        derivative_id, (0, 0), (100, 0), 1000, check_start=(0, 0), check_end=(0, 100),
        check_distance_mm=1000, expected_revision=archive.workspace.load("demo").revision,
    )  # fmt: skip


def test_a_withdrawn_document_cannot_be_used_in_any_way(archive):
    acq, page = attached_page(archive)
    assert archive.workspace.load("demo").references[-1].note == "Målt af NN"
    catalogue = archive._archive_catalogue()
    queue = ArchiveBatchQueue(catalogue, archive._archive_policy())
    job = queue.enqueue(
        provider="filarkiv", municipality="0101", building_id="b1", case_id="C", document_id="D"
    )
    queue._set_state(job["job_id"], "attached", acquisition_id=acq)
    archive.archive_review(job["job_id"], render_previews=False)
    assert queue.get_job(job["job_id"])["state"] == "attached"  # reviewing again undoes nothing

    queue.mark_withdrawn_or_expired(acq)
    archive.archive_review(job["job_id"], render_previews=False)
    assert queue.get_job(job["job_id"])["state"] == "withdrawn"
    for use in (
        lambda: archive.archive_attach(acq, "demo", 1),
        lambda: archive.archive_attach(acq, "demo", 1, page_index=2),
        lambda: archive.archive_attach(job["job_id"], "demo", 1, page_index=2, dry_run=True),
        lambda: calibrate(archive, page["derivative_id"]),
    ):
        with pytest.raises(IntakeError) as error:
            use()
        assert error.value.code == "withdrawn"
    assert archive.workspace.load("demo").revision == 1


@pytest.mark.parametrize("flag", ["allow_retention", "allow_derivative_processing"])
def test_the_local_policy_decides_what_may_be_done_with_a_document(archive, monkeypatch, flag):
    acq, page = attached_page(archive)
    policy = archive._archive_policy()
    monkeypatch.setattr(archive, "_archive_policy", lambda: policy)

    # Switching the portal off doesn't touch documents already here.
    policy.set_provider_disabled("filarkiv", True)
    assert calibrate(archive, page["derivative_id"])["auto_tracing_enabled"]

    object.__setattr__(policy.routes["0101"], flag, False)
    for use in (
        lambda: archive.archive_attach(acq, "demo", 2, page_index=2),
        lambda: calibrate(archive, page["derivative_id"]),
    ):
        with pytest.raises(IntakeError) as error:
            use()
        assert error.value.code == "policy_blocked"


def test_nothing_is_downloaded_that_may_not_be_kept():
    policy = _policy_with_batch("0101")
    assert policy.check_action("0101", "batch_download", now_utc=NOW)["allowed"]
    object.__setattr__(policy.routes["0101"], "allow_retention", False)
    for action in ("download", "batch_download"):
        check = policy.check_action("0101", action, now_utc=NOW)
        assert not check["allowed"] and check["code"] == "policy_blocked"


def test_an_outdated_revision_leaves_no_drawing_behind(archive):
    acq = archive.take_in(make_synthetic_pdf([{"text": "Etageplan"}]))
    with pytest.raises(ConflictError):
        archive.archive_attach(acq, "demo", 7, page_index=1)
    assert list(archive._archive_catalogue().derivatives_dir.iterdir()) == []


def test_municipality_codes_are_stored_with_four_digits(archive):
    acq = archive.take_in(make_synthetic_pdf([{"text": "Snit"}]), municipality="101")
    catalogue = archive._archive_catalogue()
    assert catalogue.get_acquisition(acq)["municipality"] == "0101"
    with catalogue.write_transaction() as conn:  # as an earlier version stored it
        conn.execute("UPDATE acquisitions SET municipality = '101'")
    assert archive.archive_candidates(municipality="0101")["total"] == 1
    assert archive.archive_candidates(municipality="0147")["total"] == 0


def test_restore_refuses_a_database_of_another_kind(archive, tmp_path):
    archive.take_in(make_synthetic_pdf([{"text": "Snit"}]))
    other = tmp_path / "other.sqlite3"
    with sqlite3.connect(other) as conn:
        conn.execute("CREATE TABLE inventory_runs (id)")
    with pytest.raises(ValueError, match="not an archive catalogue backup"):
        archive._archive_catalogue().restore(other)
    assert archive.archive_candidates()["total"] == 1


# ------------------------------------------------------------------ the download queue


class Queue:
    """A queue for one municipality, with a portal that answers as the test says."""

    def __init__(self, root, min_delay_s: float = 0.0):
        self.catalogue = ArchiveCatalogue(root)
        self.policy = _policy_with_batch("0101")
        object.__setattr__(self.policy.routes["0101"].authorisation, "min_delay_s", min_delay_s)
        self.queue = ArchiveBatchQueue(self.catalogue, self.policy)
        self.portal = FakePortalBackend(download_responses=[])

    def add(self, document: str, version: str = "1") -> str:
        return self.queue.enqueue(
            provider="filarkiv", municipality="0101", building_id="b1", case_id="C",
            document_id=document, provider_version=version, now_utc=NOW,
        )["job_id"]  # fmt: skip

    def run(self, job_id: str, answer=None, after_s: float = 0) -> dict:
        document = self.queue.get_job(job_id)["document_id"]
        if answer is None:
            answer = {
                "status": "ok",
                "filename": f"{document}.pdf",
                "bytes": make_synthetic_pdf([{"text": document}]),
            }
        if callable(answer):
            self.portal.download_document = answer
        else:
            self.portal = FakePortalBackend(download_responses=[answer])
        adapter = FilArkivAdapter(self.policy, self.catalogue, backend=self.portal)
        target = adapter.resolve_target(
            {"building_id": "b1", "municipality": "0101", "parcel_id": "p1"}, []
        )
        selection = PortalSelection(
            target=target, external_case_id="C", external_document_id=document,
            provider_version="1", property_cadastral_id="p1",
        )  # fmt: skip
        return self.queue.execute_job(
            job_id, adapter=adapter, target=target, selection=selection,
            now_utc=NOW + timedelta(seconds=after_s),
        )  # fmt: skip


def test_two_documents_with_the_same_version_number_are_both_downloaded(tmp_path):
    q = Queue(tmp_path)
    plan, facade = q.run(q.add("plan")), q.run(q.add("facade"), after_s=1)
    assert (plan["state"], facade["state"]) == ("verified", "verified")
    assert plan["sha256"] != facade["sha256"]


def raises(error):
    def download(selection):
        raise error

    return download


def test_a_dropped_connection_frees_the_portal(tmp_path):
    q = Queue(tmp_path)
    first, second = q.add("a"), q.add("b")
    failed = q.run(first, raises(TimeoutError("https://portal/file?sig=SECRET")))
    assert failed["state"] == "transient_error" and "TimeoutError" in failed["reason"]
    assert "SECRET" not in failed["reason"]
    assert q.run(second, after_s=1)["state"] == "verified"

    with pytest.raises(KeyboardInterrupt):
        q.run(first, raises(KeyboardInterrupt()), after_s=2)
    assert q.queue.get_job(first)["state"] == "transient_error"


def test_a_download_whose_process_died_does_not_hold_the_portal_for_ever(tmp_path):
    q = Queue(tmp_path)
    dead, waiting = q.add("a"), q.add("b")
    q.queue._set_state(dead, "fetching", now_utc=NOW)
    assert q.run(waiting, after_s=60)["state"] == "queued"
    assert q.run(dead, after_s=60)["state"] == "fetching"  # maybe another process has it
    assert q.run(waiting, after_s=3600)["state"] == "verified"
    assert q.queue.get_job(dead)["state"] == "transient_error"


def test_resuming_gives_a_job_new_attempts(tmp_path):
    q = Queue(tmp_path)
    job = q.add("a")
    for i in range(3):
        q.run(job, raises(TimeoutError()), after_s=i)
    assert "exhausted" in q.run(job, after_s=4)["reason"]
    q.queue.resume_job(job, now_utc=NOW)
    assert q.run(job, after_s=5)["state"] == "verified"


def test_a_truncated_download_is_an_invalid_pdf(tmp_path):
    q = Queue(tmp_path)
    half = make_synthetic_pdf([{"text": "Snit"}])[:200]
    result = q.run(q.add("a"), {"status": "ok", "filename": "a.pdf", "bytes": half})
    assert result["state"] == "invalid_pdf"


def test_the_authorised_delay_between_downloads_is_kept(tmp_path):
    q = Queue(tmp_path, min_delay_s=60)
    first, second = q.add("a"), q.add("b")
    assert q.run(first)["state"] == "verified"
    early = q.run(second, after_s=59)
    assert early["state"] == "queued" and early["attempts"] == 0
    assert q.run(second, after_s=61)["state"] == "verified"


def test_a_job_cancelled_while_it_downloads_stays_cancelled(tmp_path):
    q = Queue(tmp_path)
    job = q.add("a")

    def download(selection):
        q.queue.cancel_job(job)
        return {"status": "ok", "bytes": make_synthetic_pdf([{"text": "Snit"}])}

    result = q.run(job, download)
    assert result["state"] == "cancelled" and result["acquisition_id"]


def test_the_failure_report_counts_every_job(tmp_path):
    q = Queue(tmp_path)
    for i in range(205):
        q.queue.cancel_job(q.add(f"d{i}"))
    report = q.queue.sanitised_failure_report()
    assert report["counts_by_state"] == {"cancelled": 205}
    assert (report["failures_total"], len(report["failures"])) == (205, 200)
