"""Client profiles: the identity a client's sales material carries (colours, wording, type, logos).

A profile is a JSON file described by data/client-profile.schema.json (see docs/client-profiles.md).
The sales scripts resolve it in this order: an explicit path (their --profile), else the path in
$TETRAGON_PROFILE, else the device default ~/.config/tetragon/profile.json, else Tetragon's neutral
profile (data/neutral-profile.json). A profile names only what it changes; the rest comes from the
neutral profile. Relative paths in a profile are relative to the profile file's folder.

Standard library only: the sales view exporter imports this under FreeCAD's Python.
"""

import json
import math
import os
import re
import string
from pathlib import Path

DATA = Path(__file__).with_name("data")
NEUTRAL = DATA / "neutral-profile.json"
SCHEMA = DATA / "client-profile.schema.json"
ENV = "TETRAGON_PROFILE"
# Values that name files; a relative one is taken from the folder of the profile that sets it.
PATHS = (
    ("booklet", "font", "directory"),
    ("booklet", "logos", "light"),
    ("booklet", "logos", "dark"),
)
# Each wording template and the fields it is formatted with.
TEMPLATES = {"scope_value": ("count",), "storeys_value": ("count",), "document_title": ("title",)}


def device_default() -> Path:
    return Path.home() / ".config/tetragon/profile.json"


def resolve(path=None) -> Path:
    """The profile file to use: `path`, else $TETRAGON_PROFILE, else the device default if one is
    installed (a broken link there fails rather than falling back), else the neutral profile."""
    if path:
        return Path(path).expanduser()
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser()
    device = device_default()
    return device if device.is_symlink() or device.exists() else NEUTRAL


def load(path=None) -> dict:
    """The resolved profile over the neutral one, with its file paths absolute, checked against
    the schema. A missing or invalid profile fails; it never falls back to the neutral look."""
    source = resolve(path)
    profile = _read(NEUTRAL)
    if source.resolve() != NEUTRAL.resolve():
        profile = _merge(profile, _read(source))
    _check(profile, json.loads(SCHEMA.read_text()), source)
    for key, fields in TEMPLATES.items():
        template = profile["booklet"]["text"][key]
        allowed = set(fields)
        try:
            for _lit, field_name, format_spec, conversion in string.Formatter().parse(template):
                if field_name is not None:
                    if (
                        field_name not in allowed
                        or conversion is not None
                        or "{" in (format_spec or "")
                    ):
                        raise ValueError("disallowed format field")
            template.format(**dict.fromkeys(fields, ""))
        except (KeyError, IndexError, ValueError, AttributeError) as error:
            raise ValueError(
                f"{source}: booklet.text.{key} may use only {{{'}, {'.join(fields)}}}"
            ) from error
    return profile


def describe() -> dict:
    """Which profile sales material resolves to without --profile, and whether it loads."""
    path = resolve()
    if os.environ.get(ENV):
        source = ENV
    elif path == NEUTRAL:
        source = "neutral (no device profile installed)"
    else:
        source = "device default"
    result = {"path": str(path), "source": source}
    try:
        load()
    except (OSError, ValueError) as error:
        result["error"] = str(error)
    return result


def _read(path):
    try:
        data = json.loads(Path(path).read_text())
    except FileNotFoundError:
        raise ValueError(f"Client profile not found: {path}") from None
    except OSError as error:
        raise ValueError(f"Client profile cannot be read: {path}: {error.strerror}") from None
    except json.JSONDecodeError as error:
        raise ValueError(f"Client profile is not valid JSON: {path}: {error}") from None
    if not isinstance(data, dict):
        raise ValueError(f"Client profile must be a JSON object: {path}")
    for keys in PATHS:
        node = data
        for key in keys[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict) and isinstance(node.get(keys[-1]), str):
            node[keys[-1]] = str((Path(path).parent / Path(node[keys[-1]]).expanduser()).resolve())
    return data


def _merge(base, override):
    merged = dict(base)
    for key, value in override.items():
        if isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _check(value, schema, source, where="profile"):
    """A JSON Schema subset: type, const, properties, required, additionalProperties, pattern,
    minLength, minimum and maximum."""
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    checks = {
        "object": lambda v: isinstance(v, dict),
        "string": lambda v: isinstance(v, str),
        "number": lambda v: (
            isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
        ),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "null": lambda v: v is None,
    }
    if kinds and not any(checks[k](value) for k in kinds):
        raise ValueError(f"{source}: {where} must be {' or '.join(kinds)}")
    if "const" in schema and value != schema["const"]:
        raise ValueError(f"{source}: {where} must be {schema['const']!r}")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                raise ValueError(f"{source}: {where}.{key} is missing")
        for key, item in value.items():
            if key not in properties:
                if schema.get("additionalProperties", True) is False:
                    raise ValueError(f"{source}: {where}.{key} is not a profile setting")
                continue
            _check(item, properties[key], source, f"{where}.{key}")
    elif isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            raise ValueError(f"{source}: {where} must not be empty")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise ValueError(f"{source}: {where} must match {schema['pattern']}")
    elif checks["number"](value):
        if value < schema.get("minimum", value):
            raise ValueError(f"{source}: {where} must be at least {schema['minimum']}")
        if value > schema.get("maximum", value):
            raise ValueError(f"{source}: {where} must be at most {schema['maximum']}")
