"""The saved family library: versioned, reusable type parameters. Family files are data, never code.

A custom family is a named set of type parameters for one element kind, saved under the
workspace's `_families/` and shared by every project in that workspace. It may extend a built-in
preset or another custom family and store only what it changes. Every revision is kept, and a
family revision always names one set of parameters: saving a family re-pins the families built
on it as new revisions of their own.

An instance records the revision it follows (`family_revision`). Its type parameters are that
revision's; a value that differs is the instance's own override. `update_instances` moves
instances to the family's current revision and keeps their overrides. Placement (host, offset,
sill, origin, path...) and relationships (trims, caps, outlets) always stay the instance's.
"""

import json
import math
from copy import deepcopy
from datetime import UTC, datetime
from typing import Annotated

from pydantic import Field, TypeAdapter, model_validator
from pydantic_core import to_jsonable_python

from tetragon.element_fields import IDENTITY, INSTANCE_FIELDS
from tetragon.element_fields import norm as _norm
from tetragon.families import DEPRECATED, DEPRECATED_ALIASES, PRESETS, builtin, catalog, instantiate
from tetragon.models import (
    ID,
    Balcony,
    Ceiling,
    Column,
    CurtainSystem,
    Door,
    Dormer,
    Fixture,
    Form,
    Model,
    ModelText,
    Paint,
    Railing,
    Roof,
    Slab,
    Sweep,
    Toposurface,
    Wall,
    Window,
)
from tetragon.storage import ConflictError, Workspace, atomic_json, contained, safe_id

KINDS = {
    "balcony": Balcony,
    "wall": Wall,
    "window": Window,
    "door": Door,
    "roof": Roof,
    "slab": Slab,
    "sweep": Sweep,
    "cornice": Sweep,
    "gutter": Sweep,
    "dormer": Dormer,
    "column": Column,
    "railing": Railing,
    "ceiling": Ceiling,
    "fixture": Fixture,
    "model_text": ModelText,
    "form": Form,
    "curtain_system": CurtainSystem,
    "toposurface": Toposurface,
    "paint": Paint,
}
Tag = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
MAX_LINEAGE = 8
# Instance identity and provenance: never a family parameter.
NOT_FAMILY = {"id", "kind", "storey", "family", "family_revision", "evidence", "host"}


def _unset(value):
    return value is None or value == "" or value == []


class Family(Model):
    schema_version: int = Field(default=1, ge=1, le=1)
    id: ID
    name: str = Field(min_length=1, max_length=200)
    kind: str
    revision: int = Field(default=0, ge=0)
    # Library metadata; left out of the record when unset, so older files read and write as before.
    description: str = Field(default="", max_length=2000, exclude_if=_unset)
    tags: list[Tag] = Field(default_factory=list, max_length=20, exclude_if=_unset)
    # A built-in preset or custom family this one builds on; `parameters` then holds only what it
    # changes. The library pins the parent's revision on every save (None for a preset, which
    # changes only with Tetragon itself).
    extends: ID | None = Field(default=None, exclude_if=_unset)
    extends_revision: Annotated[int, Field(ge=0)] | None = Field(default=None, exclude_if=_unset)
    saved_at: str | None = Field(default=None, max_length=40, exclude_if=_unset)
    parameters: dict

    @model_validator(mode="after")
    def defaults(self):
        if self.kind not in KINDS:
            raise ValueError("Unknown family kind")
        fields = KINDS[self.kind].model_fields
        for name, value in self.parameters.items():
            if name in NOT_FAMILY or name not in fields:
                raise ValueError(f"Invalid family parameter: {name}")
            TypeAdapter(fields[name].rebuild_annotation()).validate_python(value)
        if self.extends == self.id:
            raise ValueError("A family cannot extend itself")
        if self.extends_revision is not None and self.extends is None:
            raise ValueError("A parent revision needs its parent")
        return self


# ---------------------------------------------------------------- type and instance

# INSTANCE_FIELDS, IDENTITY and _norm live in tetragon.element_fields, which FreeCAD imports.


def type_keys(kind) -> list[str]:
    """A kind's type parameters: every field but identity, provenance, placement and joins."""
    if kind not in KINDS:
        raise ValueError(f"Unknown element kind: {kind}")
    skip = IDENTITY | INSTANCE_FIELDS[kind]
    return [name for name in KINDS[kind].model_fields if name not in skip]


def type_defaults(kind) -> dict:
    """Schema defaults of a kind's type parameters, as JSON; required fields have none."""
    fields = KINDS[kind].model_fields
    return {
        name: to_jsonable_python(fields[name].get_default(call_default_factory=True))
        for name in type_keys(kind)
        if not fields[name].is_required()
    }


def _same(a, b):
    return _norm(a) == _norm(b)


def element_type(element: dict, ignore=()) -> dict:
    """An element's type parameter values (defaults filled in), minus `ignore`."""
    kind = element["kind"]
    values = type_defaults(kind)
    values.update({k: element[k] for k in type_keys(kind) if k in element})
    return {k: v for k, v in values.items() if k not in ignore}


def type_differences(element: dict, expected: dict) -> list[str]:
    """Type keys where an element's value differs from `expected` (a family's parameters over
    the schema defaults). Keys the family leaves to each instance (required, unset) are skipped."""
    kind = element["kind"]
    reference = {**type_defaults(kind), **expected}
    values = element_type(element)
    return [k for k in type_keys(kind) if k in reference and not _same(values.get(k), reference[k])]


class FamilyLibrary:
    def __init__(self, workspace: Workspace):
        self.workspace = workspace

    # ------------------------------------------------------------ records

    def root(self):
        return contained(self.workspace.root, self.workspace.root / "_families")

    def path(self, family_id):
        return contained(self.workspace.root, self.root() / (safe_id(family_id) + ".json"))

    def history_path(self, family_id, revision):
        return contained(
            self.workspace.root,
            self.root() / "history" / safe_id(family_id) / f"{int(revision)}.json",
        )

    def load(self, family_id, revision=None) -> Family:
        """A custom family at its current revision, or at an earlier one."""
        path = self.path(family_id)
        if not path.is_file():
            raise ValueError(f"Unknown family: {family_id}")
        current = Family.model_validate_json(path.read_text())
        if revision is None or revision == current.revision:
            return current
        old = self.history_path(family_id, revision)
        if not old.is_file():
            raise ValueError(f"{family_id} has no revision {revision}")
        return Family.model_validate_json(old.read_text())

    def customs(self) -> dict[str, Family]:
        root = self.root()
        items = (
            Family.model_validate_json(contained(root, p).read_text())
            for p in sorted(root.glob("*.json"))
        )
        return {item.id: item for item in items}

    def resolve(self, family_id, revision=None) -> dict:
        """A family's full type parameters and its lineage, nearest first:
        {kind, parameters, lineage: [{id, revision, source}]}. Parents are read at the revision
        each child pinned, so a revision always resolves to the same parameters."""
        layers, lineage, kinds = [], [], []
        fid, rev = family_id, revision
        while True:
            if len(lineage) == MAX_LINEAGE:
                raise ValueError(f"{family_id}: a lineage deeper than {MAX_LINEAGE} families")
            if fid in PRESETS or fid in DEPRECATED:
                if fid in DEPRECATED and lineage:
                    raise ValueError(f"{fid} is deprecated; extend {DEPRECATED_ALIASES[fid]}")
                preset = deepcopy(PRESETS.get(fid) or DEPRECATED[fid])
                kinds.append(preset.pop("kind"))
                layers.append(preset)
                source = "builtin" if fid in PRESETS else "deprecated"
                lineage.append({"id": fid, "revision": None, "source": source})
                break
            record = self.load(fid, rev)
            if any(x["id"] == fid for x in lineage):
                raise ValueError(f"{family_id}: its lineage returns to {fid}")
            kinds.append(record.kind)
            layers.append(record.parameters)
            lineage.append({"id": fid, "revision": record.revision, "source": "custom"})
            if record.extends is None:
                break
            fid, rev = record.extends, record.extends_revision
        if len(set(kinds)) != 1:
            raise ValueError(f"{family_id}: its lineage mixes {', '.join(sorted(set(kinds)))}")
        parameters = {}
        for layer in reversed(layers):
            parameters.update(deepcopy(layer))
        return {"kind": kinds[0], "parameters": parameters, "lineage": lineage}

    # ------------------------------------------------------------ catalogue

    def list(self):
        custom = {}
        for item in self.customs().values():
            record = item.model_dump(mode="json")
            if item.extends:
                # Clients read `parameters` as the family's values: give them the resolved set.
                record["own_parameters"] = record["parameters"]
                try:
                    resolved = self.resolve(item.id)["parameters"]
                    record["parameters"] = {
                        k: v for k, v in resolved.items() if k not in NOT_FAMILY
                    }
                except ValueError as exc:
                    record["lineage_error"] = str(exc)
            custom[item.id] = record
        return {"builtins": catalog(), "custom": custom}

    def children(self, family_id):
        return sorted(f.id for f in self.customs().values() if f.extends == family_id)

    def get(self, family_id) -> dict:
        """One family: its resolved parameters, lineage, own record, children and usage."""
        resolved = self.resolve(family_id)
        source = resolved["lineage"][0]["source"]
        result = {
            "id": family_id,
            "kind": resolved["kind"],
            "source": source,
            "parameters": resolved["parameters"],
            "lineage": resolved["lineage"],
            "children": self.children(family_id),
            "usage": self.usage(family_id)["families"].get(family_id, _empty_usage()),
        }
        if source == "custom":
            result["family"] = self.load(family_id).model_dump(mode="json")
        elif source == "deprecated":
            result["replacement"] = DEPRECATED_ALIASES[family_id]
        return result

    def history(self, family_id):
        """Every revision of a custom family, newest first."""
        current = self.load(family_id)
        folder = contained(self.workspace.root, self.root() / "history" / safe_id(family_id))
        older = [Family.model_validate_json(p.read_text()) for p in folder.glob("*.json")]
        records = [current] + sorted(older, key=lambda f: f.revision, reverse=True)
        return [
            {
                "revision": f.revision,
                "current": f.revision == current.revision,
                "name": f.name,
                "saved_at": f.saved_at,
                "extends": f.extends,
                "extends_revision": f.extends_revision,
                "parameters": f.parameters,
            }
            for f in records
        ]

    # ------------------------------------------------------------ saving

    def _lock(self):
        import fcntl
        from contextlib import contextmanager

        @contextmanager
        def _acquire():
            root = self.root()
            root.mkdir(parents=True, exist_ok=True)
            lockfile = contained(self.workspace.root, root / ".lock")
            with lockfile.open("a") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(stream, fcntl.LOCK_UN)

        return _acquire()

    def save(self, family: Family, expected_revision=None, dry_run=False):
        """Save a family as its next revision and pin the families built on it to that revision.
        With `dry_run`, the same checks and nothing written: {"dry_run", "valid", "family" (the
        record as it would be saved), "revision", "creates", "rebased" (the families that would
        be pinned to it)}."""
        if builtin(family.id):
            raise ValueError("Use a new ID for a variant of a built-in family")
        if dry_run:
            return self._preview(family.model_copy(deep=True), expected_revision)
        with self._lock():
            self._pin_parent(family)
            self._write(family, expected_revision)
            self._rebase_children(family.id)
        return family

    def _preview(self, family, expected_revision):
        """save()'s checks without its writes (see save)."""
        self._pin_parent(family)
        path = self.path(family.id)
        creates = not path.exists()
        if not creates:
            current = Family.model_validate_json(path.read_text())
            if expected_revision != current.revision:
                raise ConflictError("Family revision conflict; reload the catalog")
            family.revision = current.revision + 1
        elif expected_revision is not None:
            raise ConflictError("Cannot update a missing family")
        else:
            family.revision = 0
        customs = list(self.customs().values())
        rebased, queue = [], [family.id]
        while queue:
            parent = queue.pop(0)
            for child in customs:
                if child.extends == parent and child.id not in rebased:
                    rebased.append(child.id)
                    queue.append(child.id)
        return {"dry_run": True, "valid": True, "family": family.model_dump(mode="json"),
                "revision": family.revision, "creates": creates, "rebased": rebased}  # fmt: skip

    def restore(self, family_id, revision, expected_revision, dry_run=False):
        """Save an earlier revision's record as the newest revision; history stays whole. With
        `dry_run`, save()'s preview of it."""
        old = self.load(family_id, revision)
        return self.save(
            old.model_copy(update={"revision": 0, "saved_at": None}), expected_revision, dry_run
        )

    def _pin_parent(self, family):
        family.extends_revision = None
        if family.extends is None:
            return
        if family.extends in DEPRECATED:
            raise ValueError(
                f"{family.extends} is deprecated; extend {DEPRECATED_ALIASES[family.extends]}"
            )
        parent = self.resolve(family.extends)
        if parent["kind"] != family.kind:
            raise ValueError(
                f"{family.id} is a {family.kind}; {family.extends} is a {parent['kind']}"
            )
        if any(x["id"] == family.id for x in parent["lineage"]):
            raise ValueError(f"{family.id} would extend itself through {family.extends}")
        if len(parent["lineage"]) >= MAX_LINEAGE:
            raise ValueError(f"{family.id}: a lineage deeper than {MAX_LINEAGE} families")
        family.extends_revision = parent["lineage"][0]["revision"]

    def _write(self, family, expected_revision):
        path = self.path(family.id)
        if path.exists():
            current = Family.model_validate_json(path.read_text())
            if expected_revision != current.revision:
                raise ConflictError("Family revision conflict; reload the catalog")
            atomic_json(
                self.history_path(family.id, current.revision), current.model_dump(mode="json")
            )
            family.revision = current.revision + 1
        elif expected_revision is not None:
            raise ConflictError("Cannot update a missing family")
        else:
            family.revision = 0
        family.saved_at = datetime.now(UTC).isoformat(timespec="seconds")
        atomic_json(path, family.model_dump(mode="json"))

    def _rebase_children(self, family_id):
        """Pin the families built on `family_id` to its new revision, each as a new revision."""
        customs = self.customs()
        queue = [family_id]
        while queue:
            parent = queue.pop(0)
            revision = self.load(parent).revision
            for child in list(customs.values()):
                if child.extends == parent and child.extends_revision != revision:
                    rebased = child.model_copy(update={"extends_revision": revision})
                    self._write(rebased, child.revision)
                    customs[child.id] = rebased
                    queue.append(child.id)

    def capture(
        self,
        element: dict,
        family_id,
        name,
        extends=None,
        description="",
        tags=(),
        expected_revision=None,
        dry_run=False,
    ):
        """Save an element's type as a family: placement, joins and identity stay behind. With
        `extends`, only the values that differ from the parent are stored. With `dry_run`,
        save()'s preview."""  # fmt: skip
        kind = element.get("kind")
        if kind not in KINDS:
            raise ValueError(f"Unknown element kind: {kind}")
        values = element_type(element)
        if kind == "form":
            # Revit's loadable Generic Model: its geometry is the family's, about its insertion
            # point (in the project, an in-place form's geometry is its own: INSTANCE_FIELDS).
            values = form_about({**values, **{k: element[k] for k in FORM_SHAPE if k in element}})
        if extends:
            parent = self.resolve(extends)
            if parent["kind"] != kind:
                raise ValueError(
                    f"{element.get('id')} is a {kind}; {extends} is a {parent['kind']}"
                )
            reference = {**type_defaults(kind), **parent["parameters"]}
        else:
            reference = type_defaults(kind)
        parameters = {
            k: v for k, v in values.items() if k not in reference or not _same(v, reference[k])
        }
        family = Family(
            id=family_id, name=name, kind=kind, description=description, tags=list(tags),
            extends=extends, parameters=parameters,
        )  # fmt: skip
        return self.save(family, expected_revision, dry_run)

    # ------------------------------------------------------------ instances

    def instantiate(self, family_id, **parameters):
        if builtin(family_id):
            return instantiate(family_id, **parameters)
        resolved = self.resolve(family_id)
        if "kind" in parameters and parameters["kind"] != resolved["kind"]:
            raise ValueError("An instance cannot change its family kind")
        return {
            **resolved["parameters"],
            **parameters,
            "kind": resolved["kind"],
            "family": family_id,
            "family_revision": resolved["lineage"][0]["revision"],
        }

    def place(self, project: dict, family_id, instances, replace=False):
        """Instances of a family for a project (JSON). An opening is placed along its host by
        exactly one of `offset_mm` (left edge from the wall start), `centre_mm` (its centre from
        the wall start) or `at` ([x, y] on the wall, projected onto its centre line)."""
        elements = {e["id"]: e for e in project["elements"]}
        seen, out = set(), []
        for spec in instances:
            spec = dict(spec)
            centre, at = spec.pop("centre_mm", None), spec.pop("at", None)
            turn = spec.pop("rotation_deg", None) if self._kind(family_id) == "form" else None
            own_outline = "outline" in spec
            element = self.instantiate(family_id, **spec)
            if element["kind"] == "form" and "dimensions" in spec and not builtin(family_id):
                # An instance's dimensions override its type's, one by one.
                own = self.resolve(family_id)["parameters"].get("dimensions") or {}
                element["dimensions"] = {**own, **spec["dimensions"]}
            eid = element.get("id")
            if not eid:
                raise ValueError("Every instance needs an id")
            if eid in seen:
                raise ValueError(f"{eid}: placed twice")
            seen.add(eid)
            if eid in elements and not replace:
                raise ValueError(f"{eid} already exists; pass replace to overwrite it")
            if element["kind"] in ("window", "door"):
                given = [x for x in (element.get("offset_mm"), centre, at) if x is not None]
                if len(given) != 1:
                    raise ValueError(f"{eid}: give exactly one of offset_mm, centre_mm or at")
                if centre is not None or at is not None:
                    element["offset_mm"] = self._offset(elements, element, centre, at)
            elif element["kind"] == "form":
                if centre is not None or (at is not None) == own_outline:
                    raise ValueError(f"{eid}: place a form at a point ([x, y], rotation_deg) or "
                                     "give its own outline, not both")  # fmt: skip
                if element.get("sketch"):
                    if own_outline:
                        raise ValueError(f"{eid}: a parametric form's outline follows its sketch; "
                                         "place it at a point")  # fmt: skip
                    # Its outline is its sketch there (models.Form.parametric).
                    element["placement"] = {"at": [float(at[0]), float(at[1])],
                                            "rotation_deg": float(turn or 0.0)}  # fmt: skip
                elif at is not None:
                    element = placed_form(element, at, turn or 0.0)
            elif centre is not None or at is not None:
                raise ValueError(
                    f"{eid}: centre_mm places windows and doors only; at places them and forms"
                )
            out.append(element)
        return out

    def _kind(self, family_id):
        return instantiate(family_id)["kind"] if builtin(family_id) else self.resolve(
            family_id)["kind"]  # fmt: skip

    @staticmethod
    def _offset(elements, element, centre, at):
        host = elements.get(element.get("host"))
        if not host or host["kind"] != "wall":
            raise ValueError(f"{element['id']}: host {element.get('host')} is not a wall")
        if "width_mm" not in element:
            raise ValueError(f"{element['id']}: needs width_mm to be centred")
        (ax, ay), (bx, by) = host["start"], host["end"]
        length = math.dist((ax, ay), (bx, by))
        if at is not None:
            ux, uy = (bx - ax) / length, (by - ay) / length
            dx, dy = at[0] - ax, at[1] - ay
            off = abs(dx * uy - dy * ux)
            if off > host["thickness_mm"] / 2 + 1e-6:
                raise ValueError(
                    f"{element['id']}: {list(at)} is {off:.0f} mm off {host['id']}'s centre line"
                )
            centre = dx * ux + dy * uy
        return round(centre - element["width_mm"] / 2, 1)

    def link_instances(self, project: dict, family_id, element_ids):
        """Make elements instances of a family's current revision. What differs from the
        family is kept and reported as each instance's overrides."""
        resolved = self.resolve(family_id)
        revision = resolved["lineage"][0]["revision"]
        elements = {e["id"]: e for e in project["elements"]}
        changed, report = [], []
        for eid in dict.fromkeys(element_ids):
            if eid not in elements:
                raise ValueError(f"Unknown element: {eid}")
            element = deepcopy(elements[eid])
            if element["kind"] != resolved["kind"]:
                raise ValueError(
                    f"{eid} is a {element['kind']}; {family_id} is a {resolved['kind']}"
                )
            element["family"] = family_id
            element.pop("family_revision", None)
            if revision is not None:
                element["family_revision"] = revision
            overrides = type_differences(element, resolved["parameters"])
            changed.append(element)
            report.append({"id": eid, "overrides": overrides})
        return changed, report

    def update_instances(self, project: dict, family_id, element_ids=None):
        """Move a custom family's instances to its current revision. A type value still equal
        to the instance's old revision follows the family; one that differs is an override and
        stays. Returns (changed elements, report)."""
        if builtin(family_id):
            raise ValueError("Built-in presets change only with Tetragon; nothing to update")
        current = self.resolve(family_id)
        revision = current["lineage"][0]["revision"]
        wanted = None if element_ids is None else set(element_ids)
        instances = [e for e in project["elements"] if e.get("family") == family_id]
        if wanted is not None:
            unknown = wanted - {e["id"] for e in instances}
            if unknown:
                raise ValueError(f"Not instances of {family_id}: {', '.join(sorted(unknown))}")
            instances = [e for e in instances if e["id"] in wanted]
        changed, report = [], []
        for element in instances:
            old_revision = element.get("family_revision")
            entry = {"id": element["id"], "from_revision": old_revision}
            if old_revision is None:
                report.append({**entry, "status": "unlinked"})
                continue
            if old_revision == revision:
                report.append({**entry, "status": "current"})
                continue
            try:
                previous = self.resolve(family_id, old_revision)["parameters"]
            except ValueError as exc:
                # Without the old revision an override cannot be told from a stale value.
                report.append({**entry, "status": "unknown_revision", "error": str(exc)})
                continue
            old = {**type_defaults(element["kind"]), **previous}
            new = {**type_defaults(element["kind"]), **current["parameters"]}
            element = deepcopy(element)
            updated, kept = [], []
            for key in type_keys(element["kind"]):
                if key not in new:
                    continue  # the family leaves it to each instance: the value stays
                if key in old and _same(old[key], new[key]):
                    continue
                if key in old and _same(element.get(key), old[key]):
                    element[key] = deepcopy(new[key])
                    updated.append(key)
                elif not _same(element.get(key), new[key]):
                    kept.append(key)
            element["family_revision"] = revision
            changed.append(element)
            report.append(
                {**entry, "status": "updated", "updated": updated, "kept_overrides": kept}
            )
        return changed, report

    # ------------------------------------------------------------ the workspace's use of families

    def _projects(self, project_ids=None):
        """(id, elements) of workspace projects, read as JSON: a scan must not stop at one
        project that no longer validates."""
        for entry in self.workspace.list():
            if project_ids is not None and entry["id"] not in project_ids:
                continue
            try:
                path = contained(
                    self.workspace.root, self.workspace.project_dir(entry["id"]) / "project.json"
                )
                elements = json.loads(path.read_text()).get("elements") or []
            except (OSError, ValueError, AttributeError):
                continue
            yield (
                entry["id"],
                [e for e in elements if isinstance(e, dict) and e.get("kind") in KINDS],
            )

    def usage(self, family_id=None, project_ids=None) -> dict:
        """Instances per family across the workspace: by project, how many follow the current
        revision, how many lag behind it and how many carry no revision (unlinked)."""
        customs = self.customs()
        families = {}
        for pid, elements in self._projects(project_ids):
            for element in elements:
                fid = element.get("family")
                if not fid or (family_id and fid != family_id):
                    continue
                entry = families.setdefault(fid, _empty_usage())
                entry["instances"] += 1
                entry["projects"][pid] = entry["projects"].get(pid, 0) + 1
                revision = element.get("family_revision")
                if fid not in customs:
                    # A preset has no revisions: its instances follow Tetragon's own version.
                    known = fid in PRESETS or fid in DEPRECATED
                    entry["current" if known else "unlinked"] += 1
                elif revision is None:
                    entry["unlinked"] += 1
                elif revision == customs[fid].revision:
                    entry["current"] += 1
                else:
                    entry["behind"] += 1
        for fid, entry in families.items():
            entry["source"] = (
                "custom" if fid in customs else "builtin" if fid in PRESETS
                else "deprecated" if fid in DEPRECATED else "missing"
            )  # fmt: skip
        return {"families": dict(sorted(families.items(), key=lambda kv: -kv[1]["instances"]))}

    def repeated(self, project_ids=None, kinds=None, min_count=2, ignore=(), limit=20) -> dict:
        """Groups of elements that share one type: candidates for a saved family. `ignore`
        leaves parameters (a window's width, say) to each instance, so one family can cover
        several sizes. Each group names the saved families it already matches."""
        if kinds:
            unknown = set(kinds) - KINDS.keys()
            if unknown:
                raise ValueError(f"Unknown element kinds: {', '.join(sorted(unknown))}")
        ignore = set(ignore)
        groups = {}
        for pid, elements in self._projects(project_ids):
            for element in elements:
                kind = element["kind"]
                if kinds and kind not in kinds:
                    continue
                values = element_type(element, ignore)
                key = json.dumps([kind, _norm(values)], sort_keys=True)
                group = groups.setdefault(key, {"kind": kind, "values": values, "members": []})
                group["members"].append((pid, element))
        candidates = self._family_types()
        out = []
        for group in groups.values():
            members = group["members"]
            if len(members) < min_count:
                continue
            kind, values = group["kind"], group["values"]
            projects = {}
            for pid, element in members:
                projects.setdefault(pid, []).append(element["id"])
            linked = {e.get("family") for _, e in members}
            defaults = type_defaults(kind)
            out.append({
                "kind": kind,
                "count": len(members),
                "projects": {pid: ids[:50] for pid, ids in projects.items()},
                "project_counts": {pid: len(ids) for pid, ids in projects.items()},
                "families_in_use": sorted(f for f in linked if f),
                "matching_families": [
                    fid for fid, (fkind, expected) in candidates.items()
                    if fkind == kind and all(
                        _same(values[k], v) for k, v in expected.items() if k in values
                    )
                ],
                "suggested_parameters": {
                    k: v for k, v in values.items() if k not in defaults or not _same(v, defaults[k])
                },
            })  # fmt: skip
        out.sort(key=lambda g: (-g["count"], g["kind"]))
        return {"groups": out[:limit], "group_count": len(out), "ignored": sorted(ignore)}

    def _family_types(self) -> dict:
        """{family id: (kind, type values over defaults)} for current presets and saved families."""
        out = {}
        for fid in list(PRESETS) + list(self.customs()):
            try:
                resolved = self.resolve(fid)
            except ValueError:
                continue
            kind = resolved["kind"]
            keys = set(type_keys(kind))
            out[fid] = (
                kind,
                {
                    **type_defaults(kind),
                    **{k: v for k, v in resolved["parameters"].items() if k in keys},
                },
            )
        return out


def _empty_usage():
    return {"instances": 0, "current": 0, "behind": 0, "unlinked": 0, "projects": {}}


# ---------------------------------------------------------------- form schema

# Identity and provenance belong to an element, not to a family's parameters.
NOT_PARAMETERS = {
    "id",
    "kind",
    "storey",
    "host",
    "evidence",
    "family",
    "family_revision",
    "parameter_evidence",
    "pinned",  # Revit's Pin, set by the workbench's Pin and Unpin, not a family's parameter
    "group",  # Revit's Model Group membership (tetragon.model_groups), never a family's
    "by_face",  # its link to the mass it was made from (Model by Face), never a family's
}
# Where an instance goes: chosen when inserting it, not stored with the family.
PLACEMENT = {
    "wall": ("start", "end", "arc_mm", "base_mm", "top_storey", "top_offset_mm", "cuts", "reveals"),
    "window": ("offset_mm", "sill_mm"),
    "door": ("offset_mm", "sill_mm"),
    "balcony": ("origin", "rotation_deg", "base_mm"),
    "roof": ("origin", "rotation_deg", "eaves_mm", "openings"),
    "slab": ("base_mm",),
    "sweep": ("path",),
    "cornice": ("path",),
    "gutter": ("path",),
    "dormer": ("edge", "offset_mm", "setback_mm"),
    "column": ("position", "rotation_deg", "base_mm"),
    "railing": ("path",),
    "ceiling": ("outline", "openings", "height_mm"),
    "fixture": ("position", "rotation_deg", "base_mm"),
    "model_text": ("position", "rotation_deg", "base_mm", "text"),
    # A form family carries its shape about its insertion point (form_about); an instance is
    # placed `at` a point, turned by rotation_deg (placed_form), or given its own outline.
    "form": ("outline", "base_mm", "placement"),
    "curtain_system": ("host", "faces"),
    "toposurface": ("points",),
    "paint": ("host", "face", "region_mm", "outline_mm"),
}


FORM_SHAPE = ("outline", "top_outline", "axis", "profile", "height_mm")


def form_about(values):
    """A form's shape about its insertion point, the middle of its outline's extent: its
    outline, a blend's top_outline and a revolution's axis moved by the same, to 0.1 mm."""
    if not values.get("outline"):
        return values
    xs, ys = [p[0] for p in values["outline"]], [p[1] for p in values["outline"]]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    out = dict(values)
    for key in ("outline", "top_outline"):
        if out.get(key):
            out[key] = [[round(x - cx, 1) + 0.0, round(y - cy, 1) + 0.0] for x, y in out[key]]
    if out.get("axis"):
        out["axis"] = [round(out["axis"][0] - cx, 1) + 0.0, round(out["axis"][1] - cy, 1) + 0.0]
    return out


def parametrized_form(parameters, dimensions, planes, tolerance_mm=0.5, height_from=None):
    """A form family's parameters made parametric, as Revit's Family Editor locks sketch lines
    to labelled reference planes: `dimensions` ({name: mm}) and `planes` ({name: {axis, of,
    factor, offset_mm}}, see models.FormPlane), each sketch corner's x and y locked to the
    plane across that axis it lies on (within tolerance_mm, at the given dimensions) or kept
    in mm. Every plane must hold a corner; the outline is unchanged at these dimensions.
    `height_from` names the dimension that sets its height (Revit's Height parameter). A
    revolution's sketch is its profile, each point's radius and height locked to "r" and "z"
    planes; its height is its profile's top. Returns (parameters, locks: {plane: corners it holds})."""
    from tetragon.models import FormPlane

    shape = parameters.get("shape", "extrusion")
    if parameters.get("sketch"):
        raise ValueError("Only a form family that isn't parametric yet can be made so")
    revolution = shape == "revolution"
    if revolution and height_from is not None:
        raise ValueError("A revolution's height is its profile's top: lock that to a z plane "
                         "instead of height_from")  # fmt: skip
    outline = parameters.get("profile") if revolution else parameters.get("outline")
    if not outline:
        raise ValueError("The family has no outline to sketch")
    for name, size in dimensions.items():
        if not 0 < float(size) <= 100000:
            raise ValueError(f"Dimension {name} is over 0 and at most 100000 mm")
    checked = {name: FormPlane.model_validate(plane) for name, plane in planes.items()}
    across = ("r", "z") if revolution else ("x", "y")
    for name, plane in checked.items():
        if plane.axis not in across:
            raise ValueError(f"Plane {name} runs across {plane.axis}: a "
                             f"{'revolution' if revolution else shape}'s planes run across "
                             f"{' or '.join(across)}")  # fmt: skip
    values = {}
    for name, plane in checked.items():
        if plane.of is not None and plane.of not in dimensions:
            raise ValueError(f"Plane {name} is set by dimension {plane.of}, which isn't given")
        size = float(dimensions[plane.of]) if plane.of is not None else 0.0
        values[name] = (plane.axis, plane.factor * size + plane.offset_mm)
    locks = {name: 0 for name in checked}

    def lock(value, axis):
        near = [(abs(value - v), name) for name, (a, v) in values.items()
                if a == axis and abs(value - v) <= tolerance_mm]  # fmt: skip
        if not near:
            return round(float(value), 1) + 0.0
        name = min(near)[1]
        locks[name] += 1
        return name

    sketch = [[lock(x, across[0]), lock(y, across[1])] for x, y in outline]
    top = [[lock(x, "x"), lock(y, "y")] for x, y in parameters.get("top_outline") or ()]
    idle = [name for name, held in locks.items() if not held]
    if idle:
        raise ValueError(f"Plane {', '.join(idle)} lies on no corner of the sketch (within "
                         f"{tolerance_mm} mm at the given dimensions): move it or the sketch")  # fmt: skip
    out = dict(parameters)
    out.update(dimensions={k: float(v) for k, v in dimensions.items()},
               planes={k: p.model_dump(mode="json") for k, p in checked.items()}, sketch=sketch)  # fmt: skip
    if shape == "blend":
        out["sketch_top"] = top
    if height_from is not None:
        if height_from not in dimensions:
            raise ValueError(f"Its height is dimension {height_from}, which isn't given")
        out["height_from"] = height_from
        out["height_mm"] = float(dimensions[height_from])
    return out, locks


def placed_form(element, at, rotation_deg=0.0):
    """A form instance whose shape is its family's about the insertion point: turned by
    `rotation_deg` (anticlockwise) and moved to `at` (plan mm), its outline, a blend's
    top_outline and a revolution's axis alike."""
    c, s = math.cos(math.radians(rotation_deg)), math.sin(math.radians(rotation_deg))
    ax, ay = float(at[0]), float(at[1])

    def moved(x, y):
        return [round(ax + x * c - y * s, 1) + 0.0, round(ay + x * s + y * c, 1) + 0.0]

    out = dict(element)
    for key in ("outline", "top_outline"):
        if out.get(key):
            out[key] = [moved(x, y) for x, y in out[key]]
    if out.get("axis"):
        out["axis"] = moved(*out["axis"])
    return out


# Stand-ins for required placement, so a family's own parameters validate in isolation.
PLACEHOLDERS = {
    "wall": {"start": [0, 0], "end": [5000, 0]},
    "window": {"host": "preview", "offset_mm": 0},
    "door": {"host": "preview", "offset_mm": 0},
    "roof": {"eaves_mm": 0},
    "sweep": {"path": [[0, 0, 0], [10000, 0, 0]]},
    "dormer": {"host": "preview", "offset_mm": 0},
    "column": {"position": [0, 0]},
    "railing": {"path": [[0, 0, 0], [1000, 0, 0]]},
    "ceiling": {"outline": [[0, 0], [1000, 0], [1000, 1000]]},
    "fixture": {"position": [0, 0]},
    "model_text": {"position": [0, 0], "text": "A"},
    "form": {"outline": [[0, 0], [1000, 0], [1000, 1000]]},
    "curtain_system": {"host": "preview", "faces": ["top"]},
    "toposurface": {"points": [[0, 0, 0], [1000, 0, 0], [0, 1000, 0]]},
    "paint": {"host": "preview"},
}
UNITS = {"_mm": "mm", "_percent": "%", "_deg": "deg"}
# Revit's names for some fields' values, as Properties and Studio show them.
ENUM_LABELS = {
    "rafter_cut": {"plumb": "Plumb Cut", "two_cut_plumb": "Two Cut - Plumb"},
    "start_join": {"auto": "Auto", "miter": "Miter", "butt": "Butt", "none": "Disallow Join"},
    "end_join": {"auto": "Auto", "miter": "Miter", "butt": "Butt", "none": "Disallow Join"},
    "profile": {"rectangular": "Rectangular", "round": "Round"},
    "top_rail": {"round": "Round", "rectangular": "Rectangular"},
    "fixture_type": {
        "counter": "Counter",
        "tall_unit": "Tall Unit",
        "sink": "Sink Unit",
        "hob": "Hob",
        "wc": "WC",
        "basin": "Basin",
        "bath": "Bath",
        "shower": "Shower",
    },
}
DESCRIPTIONS = {
    "material": "Material label carried into schedules and IFC",
    "rafter_cut": "How the eave is cut: plumb through the slab, or a plumb fascia and a level seat",
    "fascia_depth_mm": "Depth of the plumb fascia of a Two Cut - Plumb eave",
    "display_color": "Illustrative render swatch, #RRGGBB; not a material specification",
    "product": "Supplier reference; published facts stay separate from modelling assumptions",
    "width_mm": "Overall width",
    "height_mm": "Overall height",
    "depth_mm": "Frame depth through the wall",
    "frame_mm": "Outer frame face width",
    "recess_mm": "Set-back of the frame from the outer wall face",
    "offset_mm": "Distance from the host wall's start to the opening's left edge",
    "sill_mm": "Height of the opening's bottom above the host wall's base",
    "columns": "Fag (bays) across",
    "rows": "Bays from bottom to top",
    "mullion_mm": "Post and transom width between bays",
    "glass_mm": "Glazing unit thickness",
    "sash_mm": "Opening sash frame width inside each bay; 0 for fixed glazing",
    "row_ratios": "Relative bay heights, bottom to top; empty for equal",
    "column_ratios": "Relative bay widths, left to right; empty for equal",
    "glazing_bars": "Applied sprosser on both glass faces",
    "pane_overrides": "Per-pane glazing bars by column and row",
    "external_sill": "Projecting stone sill below the frame",
    "sill_projection_mm": "Timber sill projection",
    "leaf_mm": "Leaf thickness",
    "leaves": "One or two leaves",
    "leaf_frame_mm": "Glazed leaf frame width",
    "leaf_ratios": "Relative leaf widths; empty for equal",
    "door_type": "Panelled or glazed leaves",
    "panels": "Panels per leaf",
    "bottom_panel_mm": "Solid bottom panel height of a glazed leaf",
    "transom_height_mm": "Fixed glazed transom above the leaves; 0 for none",
    "sidelight_width_mm": "Fixed sidelight width, including its own frame",
    "hinge": "Hinge side of a single leaf, seen from outside",
    "swing": "Opens inwards or outwards",
    "arch_rise_mm": "Rise of an arched head over its spring line (half the width: round)",
    "meeting_gap_mm": "Clearance between two leaves",
    "thickness_mm": "Overall thickness",
    "layers": "Build-up from outside in; thicknesses must sum to the total",
    "role": "Exterior or interior wall",
    "start": "Centre-line start [x, y]",
    "end": "Centre-line end [x, y]",
    "base_mm": "Base height above the storey",
    "origin": "Placement origin [x, y]",
    "rotation_deg": "Rotation about the origin",
    "projection_mm": "Depth out from the facade",
    "railing_height_mm": "Railing height above the deck",
    "railing_style": "Railing pattern of the Danish steel balcony presets",
    "path": "Sweep path [x, y, z] points",
    "profile": "Closed section: x left of the path direction, y up",
    "profile_voids": "Holes in the section, strictly inside it",
    "outline": "Closed plan outline [x, y]",
    "pitch_deg": "Roof pitch",
    "eaves_mm": "Eaves height above the storey",
}
# A kind's own meaning of a field, where it differs from the one above.
KIND_DESCRIPTIONS = {
    "dormer": {
        "edge": "The host roof's eave edge it stands over: edge i runs from point i to i + 1",
        "offset_mm": "Distance along the edge from its start to the dormer's centre",
        "setback_mm": "Distance in plan from the edge's line to the front's outer face",
        "width_mm": "Width over the cheeks' outer faces",
        "front_height_mm": "From the front's foot on the slope to the underside of its roof",
        "roof_type": "Gable, hip (hipped at the front), shed (falling to the front) or flat",
        "pitch_deg": "Pitch of the dormer's roof; a shed's must be flatter than the host's",
        "overhang_mm": "Roof overhang at the front and sides",
        "roof_thickness_mm": "Roof thickness, normal to its slopes",
        "wall_thickness_mm": "Front and cheek thickness",
        "material": "Front and cheek cladding",
        "roof_material": "Roof covering",
        "roof_display_color": "Illustrative roof swatch, #RRGGBB; not a material specification",
        "window": "A window centred in the front, its sill above the front's foot",
    },
    "fixture": {
        "fixture_type": "Casework or plumbing fixture; its sizes and material start as the type's",
        "position": "Centre in plan [x, y]",
        "rotation_deg": "Turn about its centre; at 0 its front faces -y, its back +y",
        "width_mm": "Width along its front (a counter's length)",
        "depth_mm": "Depth from its front to its back",
        "height_mm": "Height from its base (a counter's to its worktop's top)",
        "base_mm": "Base height above the level (a basin's underside, a hob's on its counter)",
    },
}


def _schema_field(name, prop, defs, required=False):
    spec = {"name": name, "required": required, "nullable": False}
    options = prop.get("anyOf")
    if options:
        rest = [o for o in options if o.get("type") != "null"]
        spec["nullable"] = len(rest) < len(options)
        prop = {**prop, **rest[0]} if len(rest) == 1 else prop
    if "$ref" in prop:
        prop = {**prop, **defs[prop["$ref"].split("/")[-1]]}
    kind = prop.get("type")
    if "enum" in prop:
        spec.update(type="enum", values=list(prop["enum"]))
    elif kind == "number" or kind == "integer":
        spec["type"] = kind
    elif kind == "boolean":
        spec["type"] = "bool"
    elif kind == "string":
        spec["type"] = "string"
        if "pattern" in prop:
            spec["pattern"] = prop["pattern"]
    elif kind == "array":
        spec["type"] = "list"
        item = prop.get("items") or (prop.get("prefixItems") or [{}])[0]
        spec["items"] = _schema_field("item", item, defs, True)
        for key, out in (("minItems", "min_items"), ("maxItems", "max_items")):
            if key in prop:
                spec[out] = prop[key]
    else:
        spec["type"] = "object"
        properties = prop.get("properties", {})
        if properties:
            spec["fields"] = [
                _schema_field(key, value, defs, key in prop.get("required", []))
                for key, value in properties.items()
            ]
    for key, out in (("minimum", "min"), ("maximum", "max")):
        if key in prop:
            spec[out] = prop[key]
    for key, out in (("exclusiveMinimum", "min"), ("exclusiveMaximum", "max")):
        if key in prop:
            spec[out] = prop[key]
            spec[f"exclusive_{out}"] = True
    if "default" in prop:
        spec["default"] = prop["default"]
    return spec


def family_schema(kind):
    """Field specs for a family form: type, bounds, default, enum values, unit and help."""
    from pydantic_core import to_jsonable_python

    if kind not in KINDS:
        raise ValueError(f"Unknown element kind: {kind}. Use one of {', '.join(KINDS)}")
    model = KINDS[kind]
    schema = model.model_json_schema()
    fields = []
    for name, prop in schema["properties"].items():
        if name in NOT_PARAMETERS:
            continue
        spec = _schema_field(name, prop, schema.get("$defs", {}), name in schema["required"])
        field = model.model_fields[name]
        if not field.is_required():
            spec["default"] = to_jsonable_python(field.get_default(call_default_factory=True))
        spec["unit"] = next((u for s, u in UNITS.items() if name.endswith(s)), None)
        label = name
        for suffix in UNITS:
            label = label.removesuffix(suffix)
        spec["label"] = label.replace("_", " ").capitalize()
        spec["description"] = KIND_DESCRIPTIONS.get(kind, {}).get(name) or DESCRIPTIONS.get(
            name, field.description or ""
        )
        spec["placement"] = name in PLACEMENT.get(kind, ())
        if name in ENUM_LABELS and spec.get("type") == "enum":
            spec["labels"] = [ENUM_LABELS[name].get(v, v) for v in spec["values"]]
        fields.append(spec)
    return {"kind": kind, "model": model.__name__, "fields": fields}


def validate_element(element):
    """Validate one instance without a project: structured errors for inline form messages.

    Required placement missing from the instance is filled with neutral stand-ins, so the
    verdict covers the family's own parameters; host fit is checked when applying a batch.
    """
    from pydantic import ValidationError

    kind = element.get("kind")
    if kind not in KINDS:
        return [{"loc": ["kind"], "msg": f"Unknown element kind: {kind}"}]
    stand_ins = {
        "id": "preview",
        "storey": "preview",
        **PLACEHOLDERS.get("sweep" if KINDS[kind] is Sweep else kind, {}),
    }
    try:
        KINDS[kind].model_validate({**stand_ins, **element})
    except ValidationError as exc:
        return [
            {
                "loc": [str(part) if not isinstance(part, int) else part for part in e["loc"]],
                "msg": e["msg"].removeprefix("Value error, "),
            }
            for e in exc.errors(include_url=False)
        ]
    return []
