import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

from tetragon.config import Settings
from tetragon.service import Tetragon
from tetragon.storage import ConflictError, Workspace


def test_save_history_conflict_restore(tmp_path, project):
    service = Tetragon(Settings(workspace=tmp_path))
    ws = service.workspace
    ws.save(project)
    project.name = "Changed"
    assert ws.save(project, 0).revision == 1
    with pytest.raises(ConflictError):
        ws.save(project, 0)
    restored = service.restore(project.id, 0, 1)
    assert restored.name == "Test building"
    assert restored.revision == 2
    assert ws.load(project.id).name == "Test building"


def test_concurrent_writers_only_one_wins(tmp_path, project):
    ws = Workspace(tmp_path)
    ws.save(project)

    def save(i):
        copy = project.model_copy(deep=True)
        copy.name = f"Revision {i}"
        try:
            ws.save(copy, 0)
            return True
        except ConflictError:
            return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(save, range(4)))
    assert sum(results) == 1
    assert ws.load(project.id).revision == 1


@pytest.mark.parametrize("id", ["../escape", "/tmp/escape", "a/b", "a\\b", ".", "a;touch bad"])
def test_path_escape(tmp_path, id):
    with pytest.raises(ValueError):
        Workspace(tmp_path).project_dir(id)


def test_symlink_escape(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "escape").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        Workspace(root).project_dir("escape")


def test_source_import_and_dedup(tmp_path, project):
    source_root = tmp_path / "sources"
    source_root.mkdir()
    source = source_root / "plan.pdf"
    source.write_bytes(b"%PDF fixture")
    ws = Workspace(tmp_path / "work", (source_root,))
    ws.save(project)
    updated = ws.import_reference(project.id, source, "plan", expected_revision=0)
    assert updated.references[0].sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert ws.import_reference(project.id, source, "plan", expected_revision=1).revision == 1
    outside = tmp_path / "private.pdf"
    outside.write_bytes(b"private")
    with pytest.raises(ValueError, match="source roots"):
        ws.import_reference(project.id, outside, "plan", expected_revision=1)


def test_invalid_batch_is_atomic(tmp_path, project):
    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project)
    with pytest.raises(ValueError):
        service.apply(project.id, 0, remove_elements=["wall"])
    assert service.workspace.load(project.id) == project
