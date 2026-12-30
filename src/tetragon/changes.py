"""What a write changed in a project, by record id, so an agent can follow an edit without
reading the whole project back.

Pure functions over the JSON form of projects (`Project.model_dump(mode="json")`), standard
library only.
"""

from __future__ import annotations

from collections import Counter

# The project's collections of records with ids, in the order a summary lists them.
COLLECTIONS = (
    "elements",
    "storeys",
    "drawings",
    "sheets",
    "rooms",
    "grids",
    "room_separators",
    "option_sets",
    "revisions",
    "references",
    "trees",
    "plantings",
    "view_templates",
    "view_filters",
    "model_lines",
    "scope_boxes",
    "keynotes",
    "detail_families",
)
# A collection's records keyed by another field than "id".
KEYS = {"keynotes": "key"}
# The project's own fields outside its collections.
FIELDS = ("name", "site", "notes", "client", "number")


def collection_changes(old: list[dict], new: list[dict], key: str = "id") -> dict:
    """Ids (or `key`s) added, changed and removed between two lists of records, each in its
    list's order. A record whose kind changes counts as changed."""
    before = {row[key]: row for row in old}
    after = {row[key]: row for row in new}
    return {
        "added": [i for i in after if i not in before],
        "changed": [i for i, row in after.items() if i in before and row != before[i]],
        "removed": [i for i in before if i not in after],
    }


def project_diff(old: dict | None, new: dict) -> dict:
    """{changes: {collection: {added, changed, removed}}, fields_changed: [field]}: only the
    collections that changed. With no `old` (a project just created), everything is added."""
    old = old or {}
    changes = {}
    for name in COLLECTIONS:
        found = collection_changes(old.get(name, []), new.get(name, []), KEYS.get(name, "id"))
        if any(found.values()):
            changes[name] = found
    return {
        "changes": changes,
        "fields_changed": [f for f in FIELDS if old and old.get(f) != new.get(f)],
    }


def summary(old: dict | None, new: dict, warnings: list[str]) -> dict:
    """A write's result without the project: its id and revision, the revision it was made
    from, what changed and the project's quality warnings."""
    return {
        "project_id": new["id"],
        "revision": new["revision"],
        "previous_revision": old["revision"] if old else None,
        **project_diff(old, new),
        "element_count": len(new.get("elements", [])),
        "by_kind": counts(new)["by_kind"],
        "warnings": warnings,
    }


def counts(project: dict) -> dict:
    """Elements per kind and per storey, and how many of each other collection."""
    elements = project.get("elements", [])
    return {
        "elements": len(elements),
        "by_kind": dict(Counter(e["kind"] for e in elements)),
        "by_storey": dict(Counter(e.get("storey") for e in elements)),
        **{name: len(project.get(name, [])) for name in COLLECTIONS if name != "elements"},
    }
