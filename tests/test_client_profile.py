"""Client profiles: resolution, merging over the neutral profile, paths and validation."""

import json
from pathlib import Path

import pytest

from tetragon import client_profile

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def no_device_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv(client_profile.ENV, raising=False)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def test_without_any_profile_the_neutral_one_is_used():
    assert client_profile.resolve() == client_profile.NEUTRAL
    profile = client_profile.load()
    assert profile == json.loads(client_profile.NEUTRAL.read_text())
    assert profile["booklet"]["logos"] == {"light": None, "dark": None}


def test_the_flag_beats_the_environment_which_beats_the_device_default(tmp_path, monkeypatch):
    device = write(tmp_path / "home/.config/tetragon/profile.json", {"name": "Device"})
    assert client_profile.resolve() == device
    env = write(tmp_path / "env.json", {"name": "Env"})
    monkeypatch.setenv(client_profile.ENV, str(env))
    assert client_profile.load()["name"] == "Env"
    flag = write(tmp_path / "flag.json", {"name": "Flag"})
    assert client_profile.load(flag)["name"] == "Flag"


def test_a_broken_device_link_fails_instead_of_falling_back_to_the_neutral_look(tmp_path):
    link = tmp_path / "home/.config/tetragon/profile.json"
    link.parent.mkdir(parents=True)
    link.symlink_to("profiles/missing.json")
    with pytest.raises(ValueError, match="not found"):
        client_profile.load()


def test_a_profile_names_only_what_it_changes(tmp_path):
    path = write(
        tmp_path / "client.json",
        {"id": "client", "booklet": {"colors": {"panel": "#102030"}, "text": {"date": "DATO"}}},
    )
    profile, neutral = client_profile.load(path), client_profile.load()
    assert profile["booklet"]["colors"]["panel"] == "#102030"
    assert profile["booklet"]["text"]["date"] == "DATO"
    assert profile["booklet"]["colors"]["accent"] == neutral["booklet"]["colors"]["accent"]
    assert profile["sales_views"] == neutral["sales_views"]


def test_paths_are_relative_to_the_profile_that_names_them(tmp_path):
    path = write(
        tmp_path / "brand/client.json",
        {"booklet": {"font": {"directory": "fonts"}, "logos": {"light": "../logos/light.png"}}},
    )
    booklet = client_profile.load(path)["booklet"]
    assert booklet["font"]["directory"] == str((tmp_path / "brand/fonts").resolve())
    assert booklet["logos"]["light"] == str((tmp_path / "logos/light.png").resolve())
    assert booklet["logos"]["dark"] is None


@pytest.mark.parametrize(
    "data, message",
    [
        ({"booklet": {"colors": {"panel": "green"}}}, "booklet.colors.panel must match"),
        ({"booklet": {"colours": {}}}, "booklet.colours is not a profile setting"),
        ({"booklet": {"colors": {"hero_fade_max": 1.5}}}, "at most 1"),
        ({"booklet": {"text": {"kicker": ""}}}, "booklet.text.kicker must not be empty"),
        ({"booklet": {"text": {"scope_value": "{n} balconies"}}}, r"may use only \{count\}"),
        ({"booklet": {"font": {"family": 12}}}, "must be string or null"),
        ({"schema_version": 2}, "must be 1"),
        ([], "must be a JSON object"),
    ],
)
def test_invalid_profiles_fail_with_the_setting_named(tmp_path, data, message):
    with pytest.raises(ValueError, match=message):
        client_profile.load(write(tmp_path / "bad.json", data))


def test_a_missing_or_unreadable_profile_fails(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        client_profile.load(tmp_path / "missing.json")
    (tmp_path / "broken.json").write_text("{")
    with pytest.raises(ValueError, match="not valid JSON"):
        client_profile.load(tmp_path / "broken.json")
    with pytest.raises(ValueError, match="cannot be read"):
        client_profile.load(tmp_path)


def test_the_danish_example_changes_only_the_wording():
    path = ROOT / "examples/profiles/danish.json"
    profile, neutral = client_profile.load(path), client_profile.load()
    assert set(json.loads(path.read_text())["booklet"]) == {"text"}
    assert profile["booklet"]["text"]["case_number"] == "SAGSNR."
    assert profile["booklet"]["colors"] == neutral["booklet"]["colors"]


def test_the_schema_describes_every_setting_of_the_neutral_profile():
    schema = json.loads(client_profile.SCHEMA.read_text())

    def keys(node, prefix=""):
        for key, value in node.items():
            yield prefix + key
            if isinstance(value, dict) and "properties" in value:
                yield from keys(value["properties"], f"{prefix}{key}.")

    def settings(node, prefix=""):
        for key, value in node.items():
            yield prefix + key
            if isinstance(value, dict):
                yield from settings(value, f"{prefix}{key}.")

    neutral = json.loads(client_profile.NEUTRAL.read_text())
    assert set(keys(schema["properties"])) == set(settings(neutral))
