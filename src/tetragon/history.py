"""A project's history of revisions: which there are, and what changed between two of them.

Every save keeps the revision it replaces as history/<n>.json (tetragon.storage.Workspace.save),
so history is the project's own record; nothing here writes to it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from tetragon.changes import project_diff
from tetragon.storage import contained

MAX_LIMIT = 200


def _saved_at(path):
    if not path.is_file():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds")


def revision_list(workspace, project_id, cursor=None, limit=20) -> dict:
    """The project's revisions, newest first, `limit` (1-200) at a time: each revision's
    number, when it was saved, its name, how many elements, storeys, drawings and sheets it
    held and the start of its notes. `cursor` (next_cursor of the page before) continues.

    A revision's save time is its file's: revision n was saved when revision n - 1 went into
    history (the save writes both), the current one when project.json was; revision 0's
    time is gone once it is superseded (null)."""
    directory = workspace.project_dir(project_id)
    current = workspace.load(project_id)
    limit = max(1, min(int(limit), MAX_LIMIT))
    start = current.revision
    if cursor:
        try:
            start = int(cursor)
        except ValueError:
            raise ValueError("Invalid cursor; pass next_cursor from the previous page") from None
        if not 0 <= start <= current.revision:
            raise ValueError(f"Invalid cursor; the project's revisions are 0 to {current.revision}")
    history = contained(workspace.root, directory / "history")
    rows = []
    revision = start
    while revision >= 0 and len(rows) < limit:
        if revision == current.revision:
            data = current.model_dump(mode="json")
            saved = _saved_at(directory / "project.json")
        else:
            path = history / f"{revision}.json"
            if not path.is_file():  # a history file removed by hand
                revision -= 1
                continue
            data = json.loads(path.read_text())
            saved = None if revision == 0 else _saved_at(history / f"{revision - 1}.json")
        notes = data.get("notes") or ""
        rows.append(
            {
                "revision": revision,
                "saved_at": saved,
                "name": data.get("name"),
                "elements": len(data.get("elements", [])),
                "storeys": len(data.get("storeys", [])),
                "drawings": len(data.get("drawings", [])),
                "sheets": len(data.get("sheets", [])),
                "notes_excerpt": notes[:120] + ("…" if len(notes) > 120 else ""),
            }
        )
        revision -= 1
    return {
        "project_id": project_id,
        "revision": current.revision,
        "total": current.revision + 1,
        "revisions": rows,
        "next_cursor": str(revision) if revision >= 0 else None,
    }


def _fields(before: dict, after: dict) -> dict:
    """{field: {before, after}} for the fields that differ between two records."""
    return {
        key: {"before": before.get(key), "after": after.get(key)}
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    }


def revision_diff(
    workspace, project_id, from_revision, to_revision=None, include_records=False
) -> dict:
    """What changed from one revision to another (default: to the current one): the ids
    added, changed and removed in each collection that changed (tetragon.changes), and the
    project fields changed. With `include_records`, each changed record's differing fields
    before and after, by collection and id; added records whole, removed ones by id."""
    old = workspace.load_revision(project_id, from_revision).model_dump(mode="json")
    if to_revision is None:
        new = workspace.load(project_id).model_dump(mode="json")
    else:
        new = workspace.load_revision(project_id, to_revision).model_dump(mode="json")
    diff = project_diff(old, new)
    result = {
        "project_id": project_id,
        "from_revision": old["revision"],
        "to_revision": new["revision"],
        **diff,
    }
    if include_records:
        records = {}
        for name, found in diff["changes"].items():
            before = {r["id"]: r for r in old.get(name, [])}
            after = {r["id"]: r for r in new.get(name, [])}
            records[name] = {
                "added": [after[i] for i in found["added"]],
                "changed": {i: _fields(before[i], after[i]) for i in found["changed"]},
            }
        result["records"] = records
        result["fields"] = {
            f: {"before": old.get(f), "after": new.get(f)} for f in diff["fields_changed"]
        }
    return result
