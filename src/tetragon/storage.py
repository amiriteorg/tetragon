"""Workspace containment, atomic revisions, and content-addressed source intake."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from tetragon.models import Project, Reference


class ConflictError(ValueError):
    pass


class UnknownProject(FileNotFoundError):
    """No project of this id in the workspace. A FileNotFoundError, as a missing project
    file was before, without the workspace path in its message."""

    def __init__(self, project_id: str):
        self.project_id = project_id
        super().__init__(f"Unknown project: {project_id}")


def safe_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", value):
        raise ValueError("ID must start with a letter and contain only letters, digits, _ or -")
    return value


def safe_build_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise ValueError("Invalid build ID")
    return value


def contained(root: Path, path: Path) -> Path:
    root, path = root.resolve(), path.resolve()
    if not path.is_relative_to(root):
        raise ValueError("Path escapes the configured workspace")
    return path


def atomic_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".tetragon-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class Workspace:
    def __init__(self, root: Path, source_roots: tuple[Path, ...] = ()):
        self.root = root.expanduser().resolve()
        self.source_roots = tuple(p.expanduser().resolve() for p in source_roots) + (self.root,)

    def project_dir(self, project_id: str) -> Path:
        return contained(self.root, self.root / safe_id(project_id))

    def load(self, project_id: str) -> Project:
        path = contained(self.root, self.project_dir(project_id) / "project.json")
        if not path.is_file():
            raise UnknownProject(project_id)
        return Project.model_validate_json(path.read_text())

    def load_revision(self, project_id: str, revision: int) -> Project:
        """The project as it was saved at `revision`: from history, or the current file."""
        directory = self.project_dir(project_id)
        path = contained(self.root, directory / "history" / f"{int(revision)}.json")
        if revision >= 0 and path.is_file():
            return Project.model_validate_json(path.read_text())
        current = self.load(project_id)
        if current.revision != revision:
            from tetragon.errors import UnknownIds

            raise UnknownIds(
                "revision", [str(revision)], f"Project {project_id} has no revision {revision}"
            )
        return current

    def list(self) -> list[dict]:
        if not self.root.exists():
            return []
        return [
            {"id": p.parent.name, "path": str(p)}
            for p in sorted(self.root.glob("*/project.json"))
            if p.resolve().is_relative_to(self.root)
        ]

    @contextmanager
    def lock(self, project_id: str):
        # OS lock survives crashes without stale lockfiles. macOS/Linux are supported in v0.1.
        import fcntl

        directory = self.project_dir(project_id)
        directory.mkdir(parents=True, exist_ok=True)
        lockfile = contained(self.root, directory / ".lock")
        with lockfile.open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def save(self, project: Project, expected_revision: int | None = None) -> Project:
        project = Project.model_validate(project.model_dump())
        with self.lock(project.id):
            path = contained(self.root, self.project_dir(project.id) / "project.json")
            if path.exists():
                current = self.load(project.id)
                if expected_revision is None or current.revision != expected_revision:
                    raise ConflictError("Revision conflict; reload the project before changing it")
                history = contained(self.root, path.parent / "history" / f"{current.revision}.json")
                atomic_json(history, current.model_dump(mode="json"))
                project.revision = current.revision + 1
            else:
                if expected_revision is not None:
                    raise ConflictError("Cannot update a project that does not exist")
                project.revision = 0
            atomic_json(path, project.model_dump(mode="json"))
        return project

    def import_reference(
        self,
        project_id: str,
        source: Path,
        kind: str,
        note: str = "",
        expected_revision: int | None = None,
        dry_run: bool = False,
    ):
        """A source file copied into the project (content-addressed) and recorded as one of its
        references, as a new revision; a file already there changes nothing. With `dry_run`,
        the same checks and its hash, copying and saving nothing: {"dry_run", "valid",
        "project_id", "revision", "duplicate", "reference" (the record it would add, or the
        one already there)}."""
        source = source.expanduser().resolve()
        if not any(source.is_relative_to(root) for root in self.source_roots):
            raise ValueError(
                "Source is outside configured source roots; add a trusted --source-root"
            )
        if source.suffix.lower() not in {
            ".pdf",
            ".png",
            ".jpg",
            ".jpeg",
            ".heic",
            ".tif",
            ".tiff",
            ".json",
            ".geojson",
        }:
            raise ValueError("Unsupported reference format")
        if not source.is_file() or source.stat().st_size > 250_000_000:
            raise ValueError("Reference must be a regular file smaller than 250 MB")
        project = self.load(project_id)
        if expected_revision is None or project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before importing a source")
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        checksum = digest.hexdigest()
        existing = next((r for r in project.references if r.sha256 == checksum), None)
        relative = f"references/{checksum}{source.suffix.lower()}"
        if dry_run:
            would = existing or Reference(
                id="src_" + checksum[:16], name=source.name, kind=kind, relative_path=relative,
                sha256=checksum, captured_at=datetime.now(UTC).isoformat(), note=note,
            )  # fmt: skip
            return {"dry_run": True, "valid": True, "project_id": project_id,
                    "revision": project.revision, "duplicate": existing is not None,
                    "reference": would.model_dump(mode="json")}  # fmt: skip
        if existing is not None:
            return project
        dest = contained(self.root, self.project_dir(project_id) / relative)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Copy and hash again to detect source changes while Google Drive hydrates the file.
        digest = hashlib.sha256()
        fd, temp = tempfile.mkstemp(dir=dest.parent)
        try:
            with os.fdopen(fd, "wb") as out, source.open("rb") as inp:
                for block in iter(lambda: inp.read(1024 * 1024), b""):
                    digest.update(block)
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
            if digest.hexdigest() != checksum:
                raise ValueError("Source changed during import; retry")
            os.replace(temp, dest)
        finally:
            Path(temp).unlink(missing_ok=True)
        project.references.append(
            Reference(
                id="src_" + checksum[:16],
                name=source.name,
                kind=kind,
                relative_path=relative,
                sha256=checksum,
                captured_at=datetime.now(UTC).isoformat(),
                note=note,
            )
        )
        return self.save(project, expected_revision=expected_revision)

    def would_attach(self, project: Project, data: bytes, name: str, kind: str) -> dict:
        """What attach_bytes would record, with its checks and nothing written: {name, kind,
        bytes, sha256, id, duplicate (already one of the project's references)}."""
        suffix = Path(name).suffix.lower()
        if suffix not in {".json", ".png", ".jpg"} or len(data) > 20_000_000:
            raise ValueError("Unsupported provider asset")
        checksum = hashlib.sha256(data).hexdigest()
        existing = next((r for r in project.references if r.sha256 == checksum), None)
        return {"name": name, "kind": kind, "bytes": len(data), "sha256": checksum,
                "id": existing.id if existing else "src_" + checksum[:16],
                "duplicate": existing is not None}  # fmt: skip

    def attach_bytes(
        self, project: Project, data: bytes, name: str, kind: str, note: str = ""
    ) -> Reference:
        """Attach provider-generated content to an in-memory project; caller commits the revision."""
        suffix = Path(name).suffix.lower()
        if suffix not in {".json", ".png", ".jpg"} or len(data) > 20_000_000:
            raise ValueError("Unsupported provider asset")
        checksum = hashlib.sha256(data).hexdigest()
        existing = next((r for r in project.references if r.sha256 == checksum), None)
        if existing:
            return existing
        relative = f"references/{checksum}{suffix}"
        path = contained(self.root, self.project_dir(project.id) / relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            fd, temp = tempfile.mkstemp(dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                Path(temp).unlink(missing_ok=True)
        source = Reference(
            id="src_" + checksum[:16],
            name=name,
            kind=kind,
            relative_path=relative,
            sha256=checksum,
            captured_at=datetime.now(UTC).isoformat(),
            note=note,
        )
        project.references.append(source)
        return source
