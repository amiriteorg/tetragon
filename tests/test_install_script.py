"""site/install.sh, the one-line installer tetragon.sh serves: it parses, installs only from the
public repository into the user's folders, never asks for sudo, and passes shellcheck where it is
installed."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "site/install.sh"


def test_the_installer_parses_and_stays_in_the_users_folders():
    subprocess.run(["sh", "-n", str(SCRIPT)], check=True)
    text = SCRIPT.read_text()
    assert text.startswith("#!/bin/sh\n") and "set -eu" in text
    assert 'REPO="https://github.com/amiriteorg/tetragon"' in text
    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert not any(re.search(r"(^|[;&|]\s*)sudo\b", line.strip()) for line in code)
    assert "${TETRAGON_HOME:-$HOME/.tetragon/app}" in text
    assert "${TETRAGON_BIN:-$HOME/.local/bin}" in text
    # It checks out a release tag, never whatever main holds.
    assert "tag --list 'v*' --sort=-v:refname" in text and "uv sync --locked" in text


def test_the_installer_passes_shellcheck():
    if not shutil.which("shellcheck"):
        pytest.skip("shellcheck not installed")
    subprocess.run(["shellcheck", "--shell=sh", str(SCRIPT)], check=True)
