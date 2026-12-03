"""Argument and provenance checks of the sheet export that run before FreeCAD is loaded."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sheets = load_script("export_technical_sheets")


@pytest.fixture
def report(tmp_path):
    source = tmp_path / "build"
    source.mkdir()
    project = dict(id="study", revision=3, drawings=[dict(id="plan")])
    (source / "project.json").write_text(json.dumps(project))
    report = tmp_path / "build.json"
    report.write_text(json.dumps(dict(directory=str(source), project_revision=3)))
    return report


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["export_technical_sheets", *map(str, args)])
    sheets.main()


def test_sheet_export_refuses_output_inside_the_build(report, monkeypatch):
    with pytest.raises(ValueError, match="outside the immutable build"):
        run(monkeypatch, report, report.parent / "build" / "sheets")
    assert not (report.parent / "build" / "sheets").exists()


def test_sheet_export_refuses_an_existing_output(report, monkeypatch):
    (report.parent / "sheets").mkdir()
    with pytest.raises(ValueError, match="already exists"):
        run(monkeypatch, report, report.parent / "sheets")


@pytest.mark.parametrize(
    "option",
    [("--revision-label", "P" * 21), ("--issue-date", "x" * 31), ("--revision-label", "P\n6")],
)
def test_sheet_export_keeps_the_schema_limits_of_the_title_block_issue(report, monkeypatch, option):
    with pytest.raises(ValueError, match="printable and at most"):
        run(monkeypatch, report, report.parent / "sheets", *option)


def test_sheet_export_refuses_a_source_overlay_it_cannot_restage(report, monkeypatch):
    project = json.loads((report.parent / "build/project.json").read_text())
    project["drawings"][0]["source_overlay"] = dict(reference_id="survey")
    (report.parent / "build/project.json").write_text(json.dumps(project))
    with pytest.raises(ValueError, match="rebuilt from the workspace"):
        run(monkeypatch, report, report.parent / "sheets")
    assert not (report.parent / "sheets").exists()


def test_sheet_export_refuses_a_report_that_differs_from_its_snapshot(report, monkeypatch):
    report.write_text(json.dumps({**json.loads(report.read_text()), "project_revision": 4}))
    with pytest.raises(ValueError, match="revision differs"):
        run(monkeypatch, report, report.parent / "sheets")
