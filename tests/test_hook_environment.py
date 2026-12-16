"""Tests run under the pre-push gate, where git exports the repository it is pushing from
(GIT_DIR, GIT_INDEX_FILE). Left set, a test's `git init` and `git add` on a repository
of their own reached the real one: it was re-initialised as bare (core.bare true) and its
index took the test's files. Tests now start without git's hook variables (conftest.py)."""

import os
import subprocess
import sys
from pathlib import Path


def test_git_stages_only_the_fixture_file(tmp_path):
    # This runs both directly and under the simulated pre-push hook below.
    # Keep the probe in the public suite so it needs no build-host tooling.
    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout

    git("init", "-q")
    (tmp_path / "fixture.txt").write_text("fixture\n")
    git("add", "fixture.txt")
    assert git("diff", "--cached", "--name-only").splitlines() == ["fixture.txt"]


def test_a_test_that_runs_git_leaves_the_repository_it_is_run_from_alone(tmp_path):
    victim = tmp_path / "victim"
    subprocess.run(["git", "init", "-q", str(victim)], check=True)
    (victim / "kept.txt").write_text("kept\n")
    subprocess.run(["git", "-C", str(victim), "add", "kept.txt"], check=True)
    env = {**os.environ, "GIT_DIR": str(victim / ".git"),
           "GIT_INDEX_FILE": str(victim / ".git" / "index")}  # fmt: skip
    root = Path(__file__).resolve().parents[1]
    test = "tests/test_hook_environment.py::test_git_stages_only_the_fixture_file"
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test],
                         cwd=root, env=env, capture_output=True, text=True, timeout=300)  # fmt: skip
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    bare = subprocess.run(["git", "-C", str(victim), "config", "core.bare"], env=clean,
                          capture_output=True, text=True).stdout.strip()  # fmt: skip
    staged = subprocess.run(["git", "-C", str(victim), "diff", "--cached", "--name-only"],
                            env=clean, capture_output=True, text=True).stdout.split()  # fmt: skip
    assert bare == "false"
    assert staged == ["kept.txt"]
