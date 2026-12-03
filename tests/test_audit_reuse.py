"""scripts/audit_build.py --reuse: which pairs of a new build take an earlier audit's result."""

import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "audit_build", Path(__file__).resolve().parents[1] / "scripts/audit_build.py"
)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def previous(order, digests, findings=()):
    return dict(
        build_id="B1",
        order=order,
        digests=digests,
        volumes={(digests[a], digests[b]): v for a, b, v in findings},
    )


def test_unchanged_pairs_in_the_same_order_take_the_previous_result():
    prev = previous(["a", "b", "c"], dict(a="ha", b="hb", c="hc"), [("a", "b", 12.5)])
    position = audit.reuse_index(prev)
    # Element IDs may change; the BReps decide.
    digests = dict(x="ha", y="hb", z="hc", n="new")
    assert audit.known_volume("x", "y", digests, position, prev) == (True, 12.5)
    # Below the threshold before: no finding, and nothing to recompute.
    assert audit.known_volume("x", "z", digests, position, prev) == (True, None)
    # A changed element, or a pair now in the other order, is recomputed.
    assert audit.known_volume("x", "n", digests, position, prev) == (False, None)
    assert audit.known_volume("z", "x", digests, position, prev) == (False, None)


def test_a_brep_that_occurs_twice_in_the_previous_build_is_never_reused():
    prev = previous(["a", "b", "c"], dict(a="same", b="same", c="hc"))
    position = audit.reuse_index(prev)
    assert "same" not in position and position == {"hc": 2}
    assert audit.known_volume("a", "c", dict(a="same", c="hc"), position, prev) == (False, None)


def test_element_digests_hash_each_persisted_brep_and_check_the_archive(tmp_path):
    xml = (
        "<Document><ObjectData>"
        '<Object name="A"><Properties><Property name="TetragonId"><String value="a"/></Property>'
        '<Property name="Shape"><Part file="PartShape.brp"/></Property></Properties></Object>'
        '<Object name="Other"><Properties/></Object>'
        "</ObjectData></Document>"
    )
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("Document.xml", xml)
        archive.writestr("PartShape.brp", "brep text")
    (tmp_path / "building.FCStd").write_bytes(data.getvalue())
    import hashlib

    fcstd = hashlib.sha256(data.getvalue()).hexdigest()
    assert audit.element_digests(tmp_path, fcstd) == {"a": hashlib.sha256(b"brep text").hexdigest()}
    with pytest.raises(ValueError, match="differs from its recorded digest"):
        audit.element_digests(tmp_path, "0" * 64)


def test_reuse_refuses_an_audit_of_another_project_or_a_partial_scan(tmp_path):
    path = tmp_path / "previous.json"
    provenance = dict(project_id="p", build_id="B2")
    base = dict(
        schema_version=1,
        project_id="p",
        build_id="B1",
        intersection_scan=dict(storey="all", threshold_mm3=1, findings=[]),
    )
    for change, message in [
        (dict(project_id="other"), "same project"),
        (dict(intersection_scan=dict(storey="f1", threshold_mm3=1, findings=[])), "all-storey"),
        (dict(build_id="B2"), "earlier build"),
    ]:
        path.write_text(json.dumps({**base, **change}))
        with pytest.raises(ValueError, match=message):
            audit.previous_results(path, tmp_path / "builds/B2", provenance, "1.1.4")
