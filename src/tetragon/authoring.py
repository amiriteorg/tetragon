"""Helpers for scripts that author a project (a case's build script): its evidence records and
its hashed references. Every case carried its own copy of these (the roadmap's modelling kit,
item 1); they give the records models.Evidence and models.Reference accept.

Polygon offsets are geometry2d.offset_ring (one distance per edge, negative inward)."""

import hashlib
import shutil
from pathlib import Path


def evidence(status, source_ids=(), note="", uncertainty_mm=None):
    """An evidence record (models.Evidence): `status` measured, documented, estimated or
    design; the references it rests on; `uncertainty_mm` left out where unknown."""
    record = {"status": status, "source_ids": list(source_ids), "note": note}
    if uncertainty_mm is not None:
        record["uncertainty_mm"] = uncertainty_mm
    return record


def file_sha256(path):
    """A file's SHA-256, as references record it."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def reference_records(sources, project_dir, captured_at):
    """The project's references (models.Reference) from its source files, each copied into
    `project_dir`/references (only where missing or changed) and hashed there. `sources`:
    (id, path, kind, note) tuples, or (id, path, kind, note, name) to store the file under
    another name. Refused: an id or a stored name given twice, a missing file."""
    folder = Path(project_dir) / "references"
    folder.mkdir(parents=True, exist_ok=True)
    records, ids, names = [], set(), set()
    for source in sources:
        rid, path, kind, note = source[:4]
        path = Path(path)
        name = source[4] if len(source) > 4 else path.name
        if rid in ids or name in names:
            raise ValueError(f"Reference {rid} ({name}) is given twice")
        if not path.is_file():
            raise ValueError(f"Reference {rid}: no file {path}")
        ids.add(rid)
        names.add(name)
        target = folder / name
        if path.resolve() != target.resolve() and (
            not target.exists() or file_sha256(target) != file_sha256(path)
        ):
            shutil.copyfile(path, target)
        records.append({"id": rid, "name": name, "kind": kind,
                        "relative_path": f"references/{name}", "sha256": file_sha256(target),
                        "captured_at": captured_at, "note": note})  # fmt: skip
    return records
