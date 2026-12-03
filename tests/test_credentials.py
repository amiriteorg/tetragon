import json
import sys

import pytest

from tetragon.cli import main
from tetragon.config import Settings


def test_secure_key_import_does_not_return_value(tmp_path, monkeypatch, capsys):
    source = tmp_path / "prompt-result"
    source.write_text("test-token-only")
    source.chmod(0o600)
    directory = tmp_path / "private"
    monkeypatch.setenv("TETRAGON_CREDENTIALS_DIR", str(directory))
    monkeypatch.setattr(
        sys, "argv", ["tetragon", "configure-key", "datafordeler", "--from-file", str(source)]
    )
    assert main() == 0
    output = capsys.readouterr()
    assert "test-token-only" not in output.out + output.err
    assert json.loads(output.out)["configured"]
    assert (directory / "datafordeler.key").stat().st_mode & 0o777 == 0o600
    monkeypatch.delenv("TETRAGON_DATAFORDELER_API_KEY", raising=False)
    assert Settings().credential("datafordeler") == "test-token-only"


@pytest.mark.parametrize("mode", [0o644, 0o666])
def test_key_import_rejects_readable_source(tmp_path, monkeypatch, capsys, mode):
    source = tmp_path / "prompt-result"
    source.write_text("test-token-only")
    source.chmod(mode)
    monkeypatch.setattr(
        sys, "argv", ["tetragon", "configure-key", "datafordeler", "--from-file", str(source)]
    )
    assert main() == 1
    output = capsys.readouterr()
    assert "test-token-only" not in output.out + output.err
    assert "private regular file" in output.err


def test_key_prompt_never_falls_back_to_echoed_stdin(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["tetragon", "configure-key", "datafordeler"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert main() == 1
    assert "terminal is required" in capsys.readouterr().err
