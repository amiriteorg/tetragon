"""Helpers for scripts that author a project (tetragon.authoring), and per-edge offsets
(geometry2d.offset_ring): what every case's build script carried a copy of."""

import os

import pytest

from tetragon.authoring import evidence, file_sha256, reference_records
from tetragon.geometry2d import offset_ring
from tetragon.models import Evidence, Reference


def test_a_ring_moves_in_by_each_edges_own_distance():
    """An outline brought in to its walls' centre lines, each wall its own thickness: the
    street wall 360 (180 in), the gable 480, the courtyard 360, the party wall 600."""
    ring = [(0, 0), (6000, 0), (6000, 4000), (0, 4000)]
    assert offset_ring(ring, [-180, -240, -180, -300]) == [
        (300, 180), (5760, 180), (5760, 3820), (300, 3820),
    ]  # fmt: skip
    # One distance for all, as before; a list of zeros gives the ring back.
    assert offset_ring(ring, -100) == offset_ring(ring, [-100] * 4)
    assert offset_ring(ring, [0, 0, 0, 0]) == ring
    # Two edges running straight on: their shared point moves square by the second's offset.
    split = [(0, 0), (3000, 0), (6000, 0), (6000, 4000), (0, 4000)]
    assert offset_ring(split, [-100, -200, -100, -100, -100])[1] == (3000, 200)
    with pytest.raises(ValueError, match="one offset per edge"):
        offset_ring(ring, [-100, -100])


def test_evidence_records_are_the_models():
    record = evidence("documented", ["plan"], "Traced from the 1911 plan", 150)
    assert record == {"status": "documented", "source_ids": ["plan"],
                      "note": "Traced from the 1911 plan", "uncertainty_mm": 150}  # fmt: skip
    assert Evidence.model_validate(record).uncertainty_mm == 150
    assert "uncertainty_mm" not in evidence("design", note="Offer")
    with pytest.raises(ValueError):
        Evidence.model_validate(evidence("measured"))  # measured needs a source


def test_references_are_copied_in_once_and_hashed(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "plan.png").write_bytes(b"plan")
    (sources / "IMG_1.jpg").write_bytes(b"photo")
    project = tmp_path / "project"
    given = [("plan", sources / "plan.png", "plan", "1911 plan"),
             ("photo", sources / "IMG_1.jpg", "image", "Courtyard", "court-1.jpg")]  # fmt: skip
    records = reference_records(given, project, "2026-12-14")
    assert [r["relative_path"] for r in records] == ["references/plan.png",
                                                     "references/court-1.jpg"]  # fmt: skip
    assert records[0]["sha256"] == file_sha256(sources / "plan.png")
    assert [Reference.model_validate(r).id for r in records] == ["plan", "photo"]
    # Unchanged: not copied again. Changed at its source: copied and hashed anew.
    stored = project / "references" / "plan.png"
    os.utime(stored, (1, 1))
    reference_records(given, project, "2026-12-14")
    assert stored.stat().st_mtime == 1
    (sources / "plan.png").write_bytes(b"plan, revised")
    again = reference_records(given, project, "2026-12-14")
    assert stored.read_bytes() == b"plan, revised"
    assert again[0]["sha256"] == file_sha256(sources / "plan.png") != records[0]["sha256"]
    with pytest.raises(ValueError, match="given twice"):
        reference_records([given[0], given[0]], project, "2026-12-14")
    with pytest.raises(ValueError, match="no file"):
        reference_records([("gone", sources / "gone.pdf", "plan", "")], project, "2026-12-14")
