import json
import sys
from pathlib import Path

import pytest

from tetragon import cli, studio
from tetragon.models import Project
from tetragon.storage import ConflictError, Workspace


def test_case_routes_and_labels():
    assert studio.FILARKIV_PORTALS == {
        "København": "https://public.filarkiv.dk/101",
        "Frederiksberg": "https://public.filarkiv.dk/147",
    }
    assert studio.filarkiv_note("København", " 24/007 ") == "FilArkiv · København · 24/007"
    for case in ("", "https://example.invalid", "a\nb", "x" * 81):
        with pytest.raises(ValueError):
            studio.filarkiv_note("København", case)
    with pytest.raises(ValueError):
        studio.filarkiv_note("Unknown", "123")


def test_file_screen(tmp_path):
    plan = tmp_path / "plan.pdf"
    plan.write_bytes(b"%PDF-1.6")
    assert studio.case_files([plan, plan]) == [(str(plan), "plan")]
    link = tmp_path / "link.pdf"
    link.symlink_to(plan)
    with pytest.raises(ValueError):
        studio.case_files([link])
    plan.write_text("<html>login</html>")
    with pytest.raises(ValueError):
        studio.case_files([plan])


def test_case_intake(tmp_path):
    ws = Workspace(tmp_path)
    ws.save(Project(id="demo", name="Pilot"))
    pdf = tmp_path / "local.pdf"
    pdf.write_bytes(b"%PDF-1.6\n%%EOF")
    note = studio.filarkiv_note("Frederiksberg", "2026-001")
    path, kind = studio.case_files([pdf])[0]
    project = ws.import_reference("demo", Path(path), kind, note, 0)
    assert project.revision == 1
    assert ws.load("demo").references[0].note == note
    with pytest.raises(ConflictError):
        ws.import_reference("demo", pdf, kind, note, 0)
    again = ws.import_reference("demo", pdf, kind, note, 1)
    assert len(again.references) == 1 and again.revision == 1


def test_cli_reference_note(tmp_path, monkeypatch, capsys):
    ws = Workspace(tmp_path)
    ws.save(Project(id="demo", name="Pilot"))
    pdf = tmp_path / "case.pdf"
    pdf.write_bytes(b"%PDF-1.6\n%%EOF")
    note = studio.filarkiv_note("København", "24/007")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "tetragon",
            "--workspace",
            str(tmp_path),
            "--source-root",
            str(tmp_path),
            *studio.reference_args("demo", str(pdf), "plan", 0),
            "--note",
            note,
        ],
    )
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["revision"] == 1
    assert result["references"][0]["note"] == note
