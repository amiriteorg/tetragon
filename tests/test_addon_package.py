"""The FreeCAD add-on metadata and the workbench's Python-environment setup."""

import re
import stat
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from tetragon import studio

ROOT = Path(__file__).resolve().parents[1]
NS = {"p": "https://wiki.freecad.org/Package_Metadata"}


def text(node, path):
    found = node.find(path, NS)
    assert found is not None, path
    return found.text.strip()


def test_package_xml_describes_the_workbench_freecad_loads():
    package = ET.parse(ROOT / "package.xml").getroot()
    assert package.tag == f"{{{NS['p']}}}package" and package.get("format") == "1"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert text(package, "p:version") == project["version"]
    assert text(package, "p:name") == "Tetragon"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", text(package, "p:date"))
    license_node = package.find("p:license", NS)
    assert license_node.text == "MIT" and (ROOT / license_node.get("file")).is_file()
    # Public metadata: only GitHub's no-reply address.
    assert package.find("p:maintainer", NS).get("email").endswith("@users.noreply.github.com")
    assert all(u.text.startswith("https://") for u in package.findall("p:url", NS))
    assert (ROOT / text(package, "p:icon")).is_file()
    workbench = package.find("p:content/p:workbench", NS)
    folder = ROOT / text(workbench, "p:subdirectory")
    assert (folder / "Init.py").is_file() and (folder / "InitGui.py").is_file()
    classname = text(workbench, "p:classname")
    assert f"class {classname}(" in (folder / "InitGui.py").read_text()
    # tetragon_bootstrap puts <add-on>/src on sys.path from the workbench folder.
    bootstrap = (folder / "tetragon_bootstrap.py").read_text()
    assert "parents[2]" in bootstrap and (folder.parents[1] / "src/tetragon").is_dir()


def fake_programs(directory, *names):
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = directory / name
        path.write_text("#!/bin/sh\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return directory


def test_environment_setup_prefers_uv_then_a_python_venv(tmp_path):
    repo = tmp_path / "Mod/Tetragon"
    env = {"PATH": ""}
    both = fake_programs(tmp_path / "both", "uv", "python3.12")
    assert studio.environment_setup(repo, env, [both]) == [
        [str(both / "uv"), "sync", "--frozen", "--no-dev", "--project", str(repo)]
    ]
    python_only = fake_programs(tmp_path / "py", "python3", "python3.12", "python3.15")
    steps = studio.environment_setup(repo, env, [python_only])
    python = str(python_only / "python3.12")
    assert [step[:2] for step in steps] == [[python, "-c"], [python, "-m"]] + [
        [str(repo / ".venv/bin/python"), "-m"]
    ]
    assert steps[1][2:] == ["venv", "--clear", str(repo / ".venv")]
    assert steps[2][2:] == ["pip", "install", "--editable", str(repo)]
    # The version check accepts exactly requires-python and says what is wrong otherwise.
    spec = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    (low, high) = studio.SUPPORTED_PYTHON
    assert spec == f">={low[0]}.{low[1]},<{high[0]}.{high[1]}"
    for version, ok in (((3, 10), False), ((3, 11), True), ((3, 14), True), ((3, 15), False)):
        code = steps[0][2].replace("sys.version_info[:2]", repr(version))
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert (result.returncode == 0) == ok, version
        assert ("Tetragon needs Python 3.11 to 3.14" in result.stderr) != ok
    fallback = studio.environment_setup(repo, env, [fake_programs(tmp_path / "p3", "python3")])
    assert fallback[0][0] == str(tmp_path / "p3/python3")
    # Both routes make the environment client_python() looks for.
    assert studio.client_python({}) == studio.REPOSITORY / ".venv/bin/python"
    assert steps[1][-1] == str(repo / ".venv")
    assert studio.environment_setup(repo, env, [tmp_path / "empty"]) is None
    assert "Set up Python environment" in studio.ENVIRONMENT_HINT


def test_every_missing_environment_message_names_the_setup_command():
    for path in [*(ROOT / "freecad/Tetragon").glob("*.py"), ROOT / "src/tetragon/workbench.py"]:
        assert "Run uv sync" not in path.read_text(), path
    assert (
        '"Tetragon_SetupEnvironment": SetupEnvironment()'
        in (ROOT / "src/tetragon/workbench.py").read_text()
    )
