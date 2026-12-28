"""Tetragon Studio logic shared by the FreeCAD panel and its tests.

Standard library only: FreeCAD's own Python imports this module, and it has no Qt-free
Pydantic, httpx or MCP. Everything here is pure: command builders, JSON and stream parsing,
map geometry, reference-kind detection and the private key-file lifecycle.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
import weakref
from datetime import UTC, datetime
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
PROVIDERS = ("datafordeler", "dataforsyningen")
PROVIDER_LABELS = {
    "datafordeler": "Datafordeler",
    "dataforsyningen": "Dataforsyningen",
}
ATTRIBUTION = "Indeholder data fra Styrelsen for Dataforsyning og Infrastruktur / Datafordeler"
SKRAAFOTO_NOTE = "Approximate projection, not rectified"
DIRECTIONS = ("north", "east", "south", "west", "nadir")
TOOL_TEXT_LIMIT = 4000
KEY_LIMIT = 16384

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PROJECT_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
COLLECTION = re.compile(r"skraafotos\d{4}")
ITEM_ID = re.compile(r"[A-Za-z0-9_]{1,80}")
BUILD_ID = re.compile(r"\d{8}T\d{6}-[0-9a-f]{8}")
REFERENCE_KINDS = ("plan", "image", "regulation", "survey")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".heic", ".tif", ".tiff"}
SOURCE_SUFFIXES = IMAGE_SUFFIXES | {".pdf"}


# ---------------------------------------------------------------- executables and paths


def client_python(env=None) -> Path:
    """The Tetragon project environment that runs `python -m tetragon.cli`."""
    env = os.environ if env is None else env
    return Path(env.get("TETRAGON_CLIENT_PYTHON") or REPOSITORY / ".venv/bin/python")


ENVIRONMENT_HINT = (
    "Tetragon's Python environment is missing: choose Tetragon › Set up Python environment."
)


# Tetragon's requires-python (pyproject.toml), checked before a venv is made from a system Python.
SUPPORTED_PYTHON = ((3, 11), (3, 15))


def environment_setup(repository=REPOSITORY, env=None, extra=None) -> list[list[str]] | None:
    """The commands that create the environment client_python() expects, <repository>/.venv.

    uv when it is installed (it fetches a suitable Python itself and follows uv.lock); else the
    first Python found makes a venv, once it has passed a version check, and pip installs
    Tetragon into it, editable, so an add-on update reaches it. None when neither exists.
    """
    repository = Path(repository)
    uv = find_executable("uv", env, extra)
    if uv:
        return [[uv, "sync", "--frozen", "--no-dev", "--project", str(repository)]]
    (low, high) = SUPPORTED_PYTHON
    names = [f"python3.{minor}" for minor in range(high[1] - 1, low[1] - 1, -1)] + ["python3"]
    for name in names:
        python = find_executable(name, env, extra)
        if python:
            venv = repository / ".venv"
            check = (
                f"import sys; v = sys.version_info[:2]; ok = {low} <= v < {high}; "
                "ok or print(f'Tetragon needs Python "
                f"{low[0]}.{low[1]} to {high[0]}.{high[1] - 1}, not {{v[0]}}.{{v[1]}}: "
                "install uv (docs.astral.sh/uv) or a supported Python', file=sys.stderr); "
                "sys.exit(not ok)"
            )
            return [
                [python, "-c", check],
                [python, "-m", "venv", "--clear", str(venv)],
                [str(venv / "bin/python"), "-m", "pip", "install", "--editable", str(repository)],
            ]
    return None


def gui_search_path() -> list[Path]:
    # GUI apps on macOS start with a minimal PATH; CLIs live in these directories.
    home = Path.home()
    return [
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        home / ".local/bin",
        home / ".claude/local",
        home / ".npm-global/bin",
        Path("/usr/bin"),
    ]


def find_executable(name: str, env=None, extra=None) -> str | None:
    """Find `claude`/`t3`; TETRAGON_CLAUDE / TETRAGON_T3 override the search."""
    env = os.environ if env is None else env
    configured = env.get("TETRAGON_" + re.sub(r"\W", "_", name).upper())
    if configured:
        return configured if Path(configured).is_file() else None
    directories = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    directories += [str(p) for p in (gui_search_path() if extra is None else extra)]
    return shutil.which(name, path=os.pathsep.join(directories))


def find_blender(env=None) -> str | None:
    """Mirror tetragon.rendering.find_blender without importing the rendering stack."""
    env = os.environ if env is None else env
    configured = env.get("TETRAGON_BLENDER")
    if configured:
        return configured if Path(configured).is_file() else None
    for value in (
        shutil.which("blender", path=env.get("PATH")),
        "/Applications/Blender.app/Contents/MacOS/Blender",
    ):
        if value and Path(value).is_file():
            return value
    return None


def studio_cache(workspace) -> Path:
    return Path(workspace).expanduser().resolve() / ".cache" / "studio"


# ---------------------------------------------------------------- command builders


def cli_command(python, workspace, *args, source_roots=()) -> list[str]:
    command = [str(python), "-m", "tetragon.cli", "--workspace", str(workspace)]
    for root in source_roots:
        command += ["--source-root", str(root)]
    return command + [str(a) for a in args]


def _uuid(value, what="ID"):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise ValueError(f"Invalid {what}")
    return value


def _project_id(value):
    if not isinstance(value, str) or not PROJECT_ID.fullmatch(value):
        raise ValueError("Project ID must start with a letter: letters, digits, _ or -")
    return value


def _revision(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Revision must be a nonnegative integer")
    return str(value)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Expected a finite number")
    return f"{value:g}" if isinstance(value, float) else str(value)


def site_args(dar_id, radius=60) -> list[str]:
    return ["site", _uuid(dar_id, "DAR address ID"), "--radius", _number(radius)]


def skraafoto_view_args(
    collection, item_id, easting, northing, height=None, size_m=60, max_px=1280
) -> list[str]:
    if not isinstance(collection, str) or not COLLECTION.fullmatch(collection):
        raise ValueError("Invalid Skråfoto collection")
    if not isinstance(item_id, str) or not ITEM_ID.fullmatch(item_id):
        raise ValueError("Invalid Skråfoto item ID")
    args = [
        "skraafoto-view",
        collection,
        item_id,
        "--easting",
        _number(easting),
        "--northing",
        _number(northing),
        "--size-m",
        _number(size_m),
        "--max-px",
        _number(max_px),
    ]
    if height is not None:
        args += ["--height", _number(height)]
    return args


def outline_project_args(
    dar_id, project_id, name, storeys=None, storey_height_mm=2800, wall_mm=360, party_lines=False
) -> list[str]:
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise ValueError("Project name must be 1–200 characters")
    args = ["outline-project", _uuid(dar_id, "DAR address ID"), _project_id(project_id)]
    args += ["--name", name.strip()]
    if storeys is not None:
        if isinstance(storeys, bool) or not isinstance(storeys, int) or not 1 <= storeys <= 60:
            raise ValueError("Storeys must be 1–60")
        args += ["--storeys", str(storeys)]
    return args + [
        "--storey-height-mm",
        _number(storey_height_mm),
        "--wall-mm",
        _number(wall_mm),
        *(["--party-lines"] if party_lines else []),
    ]


def bind_address_args(project_id, dar_id, revision) -> list[str]:
    return [
        "bind-address",
        _project_id(project_id),
        _uuid(dar_id, "DAR address ID"),
        "--revision",
        _revision(revision),
    ]


def reference_args(project_id, path, kind, revision) -> list[str]:
    if kind not in REFERENCE_KINDS:
        raise ValueError("Unsupported reference kind")
    return [
        "reference",
        _project_id(project_id),
        str(path),
        "--kind",
        kind,
        "--revision",
        _revision(revision),
    ]


def create_args(project_id, name, address="") -> list[str]:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Project name is required")
    args = ["create", _project_id(project_id), "--name", name.strip()]
    return args + (["--address", address] if address else [])


def audit_args(project_id, build_id=None, storey="all", jobs=4, rooms=False) -> list[str]:
    if isinstance(jobs, bool) or not isinstance(jobs, int) or not 1 <= jobs <= 16:
        raise ValueError("Audit jobs must be an integer 1–16")
    args = ["audit", _project_id(project_id), "--storey", str(storey), "--jobs", str(jobs)]
    if build_id:
        if not isinstance(build_id, str) or not BUILD_ID.fullmatch(build_id):
            raise ValueError("Invalid build ID")
        args += ["--build-id", build_id]
    if rooms:
        args.append("--rooms")
    return args


def site_reference_args(project_id, fetch_live=False) -> list[str]:
    args = ["site-reference", _project_id(project_id)]
    if fetch_live:
        args.append("--fetch-live")
    return args


def configure_key_args(provider, path) -> list[str]:
    if provider not in PROVIDERS:
        raise ValueError("Unknown credential provider")
    return ["configure-key", provider, "--from-file", str(path)]


def key_test_args(provider) -> list[str]:
    """A tiny live call that needs only this provider's key."""
    if provider == "datafordeler":
        return ["address", "Rådhuspladsen 1", "--limit", "1"]
    if provider == "dataforsyningen":
        # 100 m around Copenhagen City Hall, one catalogue item.
        return ["skraafoto", "723950", "6175850", "724050", "6175950", "--limit", "1"]
    raise ValueError("Unknown credential provider")


def claude_command(claude, mcp_config, context, session_id=None) -> list[str]:
    """`claude -p` restricted to Tetragon's MCP tools. The message is written to stdin."""
    command = [
        str(claude),
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--mcp-config",
        str(mcp_config),
        "--strict-mcp-config",
        "--allowedTools",
        "mcp__tetragon",
        # No built-in tools (shell, file edits, web) and no prompts for anything else.
        "--tools",
        "",
        "--permission-mode",
        "dontAsk",
        "--disable-slash-commands",
        "--append-system-prompt",
        context,
    ]
    if session_id is not None:
        command += ["--resume", _uuid(session_id, "Claude session ID")]
    return command


def claude_context(workspace, project=None, address=None) -> str:
    lines = [
        "You are the Tetragon assistant in the Tetragon Studio panel inside FreeCAD.",
        "Use only the Tetragon MCP tools. You have no shell, file or web access.",
        f"Workspace: {workspace}.",
    ]
    if project:
        lines.append(
            f"Current project: {project['id']} ({project.get('name') or 'unnamed'}), "
            f"revision {project.get('revision')}. Pass that expected_revision for writes "
            "and re-read the project after each change."
        )
    else:
        lines.append("There is no project open in the Studio.")
    if address:
        lines.append(
            f"Selected address: {address.get('text')} (DAR {address.get('dar_id')}, "
            f"EPSG:25832 E {address.get('easting')}, N {address.get('northing')})."
        )
    lines.append(
        "Workflow: iterate quickly with build_project(formats=['fcstd','mesh']) and "
        "audit_build_geometry (uses incremental reuse for fast zero-clash QA), use "
        "list_profile_generators / generate_sweep_profile / add_sweep_along_walls / "
        "add_window_hoods / add_entrance_portals / add_roof_furniture / add_roof_rainwater "
        "for classical architectural detail, and prepare_site_reference before photoreal=True "
        "Cycles renders. Export full svg/pdf/ifc sheets only after geometry is clash-free."
    )
    lines.append(
        "Keep answers short. Never ask for, repeat or store API keys; the user sets them "
        "in Studio Settings."
    )
    return "\n".join(lines)


def t3_start_command(t3, project_path, title) -> list[str]:
    title = " ".join(str(title).split())[:80] or "Tetragon Studio"
    return [
        str(t3),
        "thread",
        "start",
        "--wait",
        "--json",
        "--title",
        title,
        str(project_path),
        "-",
    ]


def t3_send_command(t3, thread_id) -> list[str]:
    return [str(t3), "thread", "send", "--wait", "--json", _uuid(thread_id, "thread ID"), "-"]


def t3_app_command(t3, path) -> list[str]:
    return [str(t3), "app", str(path)]


# ---------------------------------------------------------------- JSON results


VALIDATION_HEADER = re.compile(r"^\d+ validation errors? for ")


def readable_error(text):
    """Pydantic's multi-line report as "loc: message; …", without input dumps or links."""
    lines = text.splitlines()
    if not lines or not VALIDATION_HEADER.match(lines[0]):
        return text
    parts, loc = [], None
    for line in lines[1:]:
        if line.strip().startswith("For further information"):
            continue
        if line.startswith("  "):
            message = line.strip().split(" [type=")[0].removeprefix("Value error, ")
            parts.append(f"{loc}: {message}" if loc else message)
            loc = None
        else:
            loc = line.strip()
    return "; ".join(parts) or text


def parse_cli_result(code, stdout, stderr):
    """Return (True, data) or (False, readable message) for a finished CLI process."""
    if code == 0:
        try:
            return True, json.loads(stdout)
        except ValueError:
            return False, "Tetragon returned unreadable output. Run tetragon doctor and retry."
    for line in reversed((stderr or "").strip().splitlines()):
        try:
            error = json.loads(line)
        except ValueError:
            continue
        if isinstance(error, dict) and isinstance(error.get("error"), str):
            return False, readable_error(error["error"])
    match = re.search(r"invalid choice: '([\w-]+)'", stderr or "")
    if match:
        return False, (
            f"This Tetragon version has no '{match.group(1)}' command yet. "
            "Update the Tetragon repository, then reopen Studio."
        )
    if code is None or code < 0:
        return False, "Could not start Tetragon. Check the Python path in Settings."
    return False, "Tetragon failed. Run tetragon doctor in the project environment and retry."


def parse_t3_output(stdout):
    """`t3 --json` may print log lines first; the reply is the last JSON line."""
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if line.startswith(("{", "[")):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def t3_reply(data):
    data = data if isinstance(data, dict) else {}
    return {
        "thread_id": data.get("threadId"),
        "status": data.get("status"),
        "reply": data.get("reply"),
        "error": data.get("error"),
    }


def doctor_summary(doctor, blender=None):
    providers = doctor.get("providers") or {}
    return {
        "freecad": doctor.get("freecad_python"),
        "keys": {p: str(providers.get(p, "")).startswith("configured") for p in PROVIDERS},
        # `doctor` may report Blender itself; otherwise use the GUI's own search.
        "blender": doctor["blender"] if "blender" in doctor else blender,
    }


# ---------------------------------------------------------------- Claude stream-json


class StreamJsonParser:
    """Split stdout chunks into lines and lines into chat events."""

    def __init__(self):
        self.buffer = b""

    def feed(self, chunk) -> list[dict]:
        if isinstance(chunk, str):
            chunk = chunk.encode()
        self.buffer += bytes(chunk)
        *lines, self.buffer = self.buffer.split(b"\n")
        return [event for line in lines for event in self._line(line)]

    def flush(self) -> list[dict]:
        line, self.buffer = self.buffer, b""
        return self._line(line)

    @staticmethod
    def _line(line) -> list[dict]:
        line = line.strip()
        if not line:
            return []
        try:
            data = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            return []
        return chat_events(data) if isinstance(data, dict) else []


def tool_title(name, meta=None):
    if meta and meta.get("display_name"):
        return str(meta["display_name"])
    name = re.sub(r"^mcp__[A-Za-z0-9_-]+?__", "", str(name or "tool"))
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def _text(content):
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(
            str(block.get("text", "")) if isinstance(block, dict) else str(block)
            for block in content
            if not isinstance(block, dict) or block.get("type") in ("text", None)
        )
    else:
        text = "" if content is None else json.dumps(content, ensure_ascii=False)
    if len(text) > TOOL_TEXT_LIMIT:
        text = text[:TOOL_TEXT_LIMIT] + "…"
    return text


def chat_events(data) -> list[dict]:
    kind = data.get("type")
    if kind == "system" and data.get("subtype") == "init":
        servers = {
            s.get("name"): s.get("status")
            for s in data.get("mcp_servers") or []
            if isinstance(s, dict)
        }
        return [
            {
                "type": "session",
                "session_id": data.get("session_id"),
                "mcp": servers,
                "tools": len(data.get("tools") or []),
            }
        ]
    if kind == "stream_event":
        event = data.get("event") or {}
        delta = event.get("delta") or {}
        if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            return [{"type": "text_delta", "text": str(delta.get("text", ""))}]
        return []
    if kind == "assistant":
        meta = {m.get("id"): m for m in data.get("tool_use_meta") or [] if isinstance(m, dict)}
        events = []
        for block in (data.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and block.get("text"):
                events.append({"type": "text", "text": block["text"]})
            elif block.get("type") == "tool_use":
                events.append(
                    {
                        "type": "tool_use",
                        "id": block.get("id"),
                        "name": block.get("name"),
                        "title": tool_title(block.get("name"), meta.get(block.get("id"))),
                        "input": block.get("input") or {},
                    }
                )
        return events
    if kind == "user":
        return [
            {
                "type": "tool_result",
                "id": block.get("tool_use_id"),
                "text": _text(block.get("content")),
                "is_error": bool(block.get("is_error")),
            }
            for block in (data.get("message") or {}).get("content") or []
            if isinstance(block, dict) and block.get("type") == "tool_result"
        ]
    if kind == "result":
        failed = bool(data.get("is_error")) or data.get("subtype") not in ("success", None)
        text = data.get("result")
        if not isinstance(text, str):
            text = "; ".join(map(str, data.get("errors") or [])) or ""
        return [
            {
                "type": "result",
                "ok": not failed,
                "text": text,
                "session_id": data.get("session_id"),
                "duration_ms": data.get("duration_ms"),
                "error": claude_failure_message(classify_claude_failure(text)) if failed else None,
            }
        ]
    return []


def classify_claude_failure(text="", stderr=""):
    combined = f"{text}\n{stderr}".lower()
    if "command not found" in combined or "no such file" in combined:
        return "missing"
    if "/login" in combined or "not logged in" in combined or "invalid api key" in combined:
        return "login"
    if "credit balance" in combined or "usage limit" in combined or "rate limit" in combined:
        return "limit"
    return "failed"


def claude_failure_message(kind, detail=""):
    return {
        "missing": "Claude Code is not installed. Install it, run `claude` once in a terminal "
        "to sign in, then send your message again.",
        "login": "Claude Code is not signed in. Run `claude` in a terminal, sign in with "
        "/login, then send your message again.",
        "limit": "Claude Code reached a usage or rate limit. Wait a moment and try again.",
    }.get(kind, "Claude Code stopped with an error. " + (detail or "Try again."))


class Transcript:
    """Chat items built from chat events; the Qt view renders `items` and `apply` changes."""

    def __init__(self):
        self.items: list[dict] = []
        self.session_id: str | None = None
        self.running = False
        self._live: int | None = None
        self._tools: dict[str, int] = {}

    def _add(self, item):
        self.items.append(item)
        return [("add", len(self.items) - 1)]

    def add_user(self, text):
        self.running = True
        self._live = None
        return self._add({"kind": "user", "text": text})

    def add_error(self, text):
        self.running = False
        self._live = None
        return self._add({"kind": "error", "text": text})

    def add_assistant(self, text, source="assistant"):
        self._live = None
        return self._add({"kind": "assistant", "text": text, "streaming": False, "source": source})

    def stop(self):
        changes = []
        if self._live is not None:
            self.items[self._live]["streaming"] = False
            changes.append(("update", self._live))
            self._live = None
        for index in self._tools.values():
            if self.items[index]["status"] == "running":
                self.items[index]["status"] = "stopped"
                changes.append(("update", index))
        self.running = False
        return changes

    def apply(self, event) -> list[tuple[str, int]]:
        kind = event.get("type")
        if kind == "session":
            if event.get("session_id"):
                self.session_id = event["session_id"]
            status = (event.get("mcp") or {}).get("tetragon")
            if status != "connected":
                return self._add(
                    {
                        "kind": "error",
                        "text": f"The Tetragon tools did not start (status: {status or 'missing'}). "
                        "Check the Tetragon Python path in Settings.",
                    }
                )
            return []
        if kind == "text_delta":
            if self._live is None:
                changes = self._add(
                    {"kind": "assistant", "text": "", "streaming": True, "source": "claude"}
                )
                self._live = len(self.items) - 1
            else:
                changes = [("update", self._live)]
            self.items[self._live]["text"] += event["text"]
            return changes
        if kind == "text":
            if self._live is not None:
                index, self._live = self._live, None
                self.items[index].update(text=event["text"], streaming=False)
                return [("update", index)]
            return self.add_assistant(event["text"], "claude")
        if kind == "tool_use":
            self._live = None
            changes = self._add(
                {
                    "kind": "tool",
                    "id": event.get("id"),
                    "title": event.get("title") or tool_title(event.get("name")),
                    "input": event.get("input") or {},
                    "result": "",
                    "status": "running",
                }
            )
            self._tools[event.get("id")] = len(self.items) - 1
            return changes
        if kind == "tool_result":
            index = self._tools.get(event.get("id"))
            if index is None:
                return []
            self.items[index].update(
                result=event.get("text", ""), status="error" if event.get("is_error") else "done"
            )
            return [("update", index)]
        if kind == "result":
            if event.get("session_id"):
                self.session_id = event["session_id"]
            changes = self.stop()
            if not event.get("ok"):
                changes += self.add_error(event.get("error") or claude_failure_message("failed"))
            return changes
        return []


# ---------------------------------------------------------------- map geometry


def _bbox(bbox):
    x1, y1, x2, y2 = (float(v) for v in bbox)
    if not (x2 > x1 and y2 > y1):
        raise ValueError("Invalid bounding box")
    return x1, y1, x2, y2


def world_to_pixel(bbox, size, point):
    """EPSG:25832 metres to image pixels; WMS images put the bbox's max northing on top."""
    x1, y1, x2, y2 = _bbox(bbox)
    width, height = size
    e, n = point
    return ((e - x1) / (x2 - x1) * width, (y2 - n) / (y2 - y1) * height)


def pixel_to_world(bbox, size, pixel):
    x1, y1, x2, y2 = _bbox(bbox)
    width, height = size
    x, y = pixel
    return (x1 + x / width * (x2 - x1), y2 - y / height * (y2 - y1))


def ring_to_pixels(bbox, size, ring):
    return [world_to_pixel(bbox, size, (p[0], p[1])) for p in ring]


def _open_ring(ring):
    points = [(float(p[0]), float(p[1])) for p in ring or []]
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return points


def ring_area(ring):
    points = _open_ring(ring)
    return (
        abs(
            sum(
                x0 * y1 - x1 * y0
                for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1], strict=True)
            )
        )
        / 2
    )


def point_in_ring(point, ring):
    x, y = point
    points = _open_ring(ring)
    inside = False
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def pick_outline(outlines, point):
    """Index of the smallest outline containing the point, or None."""
    hits = [
        (ring_area(o.get("ring")), i)
        for i, o in enumerate(outlines)
        if len(_open_ring(o.get("ring"))) >= 3 and point_in_ring(point, o["ring"])
    ]
    return min(hits)[1] if hits else None


def address_outline(outlines):
    return next(
        (
            i
            for i, o in enumerate(outlines)
            if o.get("is_address_building") and len(_open_ring(o.get("ring"))) >= 3
        ),
        None,
    )


def scale_bar(bbox, width_px, target_px=90):
    x1, _, x2, _ = _bbox(bbox)
    per_px = (x2 - x1) / width_px
    lengths = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]
    fitting = [m for m in lengths if m / per_px <= target_px] or lengths[:1]
    metres = fitting[-1]
    return metres, metres / per_px


def map_to_model(site, easting, northing):
    """Inverse of tetragon.coordinates.model_to_map in millimetres (x, y)."""
    a = math.radians(float(site.get("north_angle_deg") or 0))
    dx = (easting - float(site["origin_easting_m"])) * 1000
    dy = (northing - float(site["origin_northing_m"])) * 1000
    return (math.cos(a) * dx + math.sin(a) * dy, -math.sin(a) * dx + math.cos(a) * dy)


def outline_local_mm(ring, site=None):
    """A closed polyline in mm: project-local if the site is georeferenced, else SW-corner."""
    points = _open_ring(ring)
    if len(points) < 3:
        raise ValueError("An outline needs at least three points")
    if (
        site
        and site.get("origin_easting_m") is not None
        and site.get("origin_northing_m") is not None
    ):
        local = [map_to_model(site, e, n) for e, n in points]
        origin = {
            "kind": "project",
            "easting": float(site["origin_easting_m"]),
            "northing": float(site["origin_northing_m"]),
            "north_angle_deg": float(site.get("north_angle_deg") or 0),
        }
    else:
        e0, n0 = min(p[0] for p in points), min(p[1] for p in points)
        local = [(round((e - e0) * 1000, 3), round((n - n0) * 1000, 3)) for e, n in points]
        origin = {"kind": "outline", "easting": e0, "northing": n0, "north_angle_deg": 0.0}
    return local + local[:1], origin


# ---------------------------------------------------------------- sources

PLAN_TOKENS = {
    "snit",
    "section",
    "sections",
    "tegning",
    "tegninger",
    "drawing",
    "drawings",
    "opstalt",
    "elevation",
    "facadetegning",
    "blueprint",
    "matrikel",
    "skitse",
}
PHOTO_TOKENS = {"img", "photo", "foto", "dsc", "pxl", "iphone", "skraafoto", "picture"}


def reference_kind(path):
    """`plan` for PDFs, scans and drawings; `image` for photos; None if unsupported."""
    path = Path(str(path))
    suffix = path.suffix.lower()
    if suffix not in SOURCE_SUFFIXES:
        return None
    if suffix == ".pdf":
        return "plan"
    tokens = [t for t in re.split(r"[^a-z0-9æøå]+", path.stem.lower()) if t]
    if any(t in PHOTO_TOKENS or t.startswith(("img", "dsc", "pxl")) for t in tokens):
        return "image"
    if any(t.endswith("plan") or t in PLAN_TOKENS or t.startswith("tegning") for t in tokens):
        return "plan"
    return "plan" if suffix in (".tif", ".tiff") else "image"


def reference_file(project_dir, reference):
    directory = Path(project_dir).resolve()
    path = (directory / str(reference.get("relative_path", ""))).resolve()
    if not path.is_relative_to(directory) or not path.is_file():
        return None
    return path


def short_hash(value, length=12):
    return str(value or "")[:length]


# ---------------------------------------------------------------- private key files


def validate_key(value) -> str:
    value = str(value or "").strip()
    if not value or "\n" in value or "\r" in value:
        raise ValueError("Paste the key as a single line")
    if len(value.encode()) > KEY_LIMIT:
        raise ValueError("A key must be at most 16 KiB")
    return value


def _remove_key_file(path, directory):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    try:
        os.rmdir(directory)
    except (FileNotFoundError, OSError):
        pass


class PrivateKeyFile:
    """A 0600 file in a fresh 0700 directory for `configure-key --from-file`.

    The key exists on disk only until `cleanup()`, which runs at the latest when this object
    is garbage collected or the interpreter exits. Use it as a context manager for synchronous
    callers; asynchronous callers call `cleanup()` from their process-finished handler.
    """

    def __init__(self, value, parent=None):
        value = validate_key(value)
        directory = Path(tempfile.mkdtemp(prefix="tetragon-key-", dir=parent))
        self.path = directory / "key"
        self._finalizer = weakref.finalize(self, _remove_key_file, str(self.path), str(directory))
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self.path, flags, 0o600)
            try:
                os.fchmod(fd, 0o600)
                data = value.encode()
                while data:
                    data = data[os.write(fd, data) :]
            finally:
                os.close(fd)
        except BaseException:
            self.cleanup()
            raise

    def cleanup(self):
        self._finalizer()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.cleanup()
        return False


# ---------------------------------------------------------------- projects


def project_header(path, limit=65536):
    """id, name, revision and site from the start of a project.json, without parsing it all."""
    path = Path(path)
    with path.open("rb") as stream:
        head = stream.read(limit + 1)
    text = head.decode("utf-8", "ignore")
    if len(head) <= limit:
        try:
            data = json.loads(text)
            return {k: data.get(k) for k in ("id", "name", "revision", "site")}
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    header = {"id": None, "name": None, "revision": None, "site": None}
    # atomic_json writes indent=2, so top-level keys start lines with exactly two spaces.
    for key in header:
        match = re.search(rf'^  "{key}": ', text, re.M)
        if match:
            try:
                header[key] = decoder.raw_decode(text, match.end())[0]
            except ValueError:
                pass
    return header


def latest_build(project_dir, revision=None):
    directory = Path(project_dir)
    pointer = directory / "latest-build.json"
    try:
        latest = json.loads(pointer.read_text())
        build_id = latest["build_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(build_id, str) or not BUILD_ID.fullmatch(build_id):
        return None
    build = directory / "builds" / build_id
    if not build.is_dir():
        return None
    model, drawings = build / "building.FCStd", build / "drawing-set.pdf"
    return {
        "build_id": build_id,
        "revision": latest.get("revision"),
        "directory": str(build),
        "model": str(model) if model.is_file() else None,
        "drawings": str(drawings) if drawings.is_file() else None,
        "built_at": format_build_time(build_id),
        "is_current": revision is not None and latest.get("revision") == revision,
    }


def project_rows(workspace, listing):
    """Join `tetragon list` with each project's header and latest build pointer."""
    root = Path(workspace).expanduser().resolve()
    rows = []
    for entry in listing:
        path = Path(entry.get("path", "")).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        try:
            header = project_header(path)
        except OSError:
            continue
        revision = header.get("revision")
        rows.append(
            {
                "id": entry.get("id"),
                "name": header.get("name") or entry.get("id"),
                "revision": revision,
                "site": header.get("site") or {},
                "directory": str(path.parent),
                "build": latest_build(path.parent, revision),
            }
        )
    return rows


def format_build_time(build_id, tz=None):
    try:
        moment = datetime.strptime(str(build_id)[:15], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return str(build_id)
    local = moment.astimezone(tz)
    return f"{local.day} {local:%b %Y, %H:%M}"


def slugify(text, limit=64):
    text = str(text).split(",")[0].lower().replace(".", "")
    for a, b in (("æ", "ae"), ("ø", "oe"), ("å", "aa"), ("ä", "ae"), ("ö", "oe"), ("ü", "ue")):
        text = text.replace(a, b)
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if not slug:
        return "project"
    if not slug[0].isalpha():
        slug = "p-" + slug
    return slug[:limit].rstrip("-")


def valid_project_id(value):
    return isinstance(value, str) and bool(PROJECT_ID.fullmatch(value))


# ---------------------------------------------------------------- site facts and photos


def photo_year(photo):
    match = re.search(r"(\d{4})", str(photo.get("collection") or photo.get("datetime") or ""))
    return match.group(1) if match else "—"


def photo_years(photos):
    return len({photo_year(p) for p in photos})


def photo_labels(photos):
    """Year labels for a direction's photos; a repeated year gets a running number."""
    seen, labels = {}, []
    for photo in photos:
        year = photo_year(photo)
        seen[year] = seen.get(year, 0) + 1
        labels.append(year if seen[year] == 1 else f"{year} · {seen[year]}")
    return labels


def format_date(value):
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    return f"{moment.day} {moment:%b %Y}"


def photo_directions(photos):
    """Photos grouped per direction in compass order, newest first in each group."""
    groups = {}
    for photo in photos or []:
        if isinstance(photo, dict) and photo.get("direction") in DIRECTIONS:
            groups.setdefault(photo["direction"], []).append(photo)
    return [
        {
            "direction": d,
            "photos": sorted(groups[d], key=lambda p: str(p.get("datetime") or ""), reverse=True),
        }
        for d in DIRECTIONS
        if d in groups
    ]


BBR_USE = {
    "110": "Farmhouse",
    "120": "Detached house",
    "121": "Attached single-family house",
    "122": "Detached house, low-rise estate",
    "130": "Terraced, linked or semi-detached house",
    "131": "Terraced, linked or cluster house",
    "132": "Semi-detached house",
    "140": "Apartment building",
    "150": "Student residence",
    "160": "Residential institution",
    "185": "Annex to a dwelling",
    "190": "Other residential building",
    "321": "Office building",
    "322": "Retail building",
    "510": "Summer house",
    "910": "Garage",
    "920": "Carport",
    "930": "Outbuilding",
}
BBR_WALLS = {
    "1": "Brick",
    "2": "Lightweight concrete",
    "3": "Fibre cement, may contain asbestos",
    "4": "Timber frame",
    "5": "Wood",
    "6": "Concrete elements",
    "8": "Metal",
    "10": "Fibre cement, asbestos-free",
    "11": "Plastics",
    "12": "Glass",
    "80": "None",
    "90": "Other",
}
BBR_ROOF = {
    "1": "Flat roof",
    "2": "Roofing felt",
    "3": "Fibre cement, may contain asbestos",
    "4": "Concrete tiles",
    "5": "Tile",
    "6": "Metal",
    "7": "Thatch",
    "10": "Fibre cement, asbestos-free",
    "11": "Plastics",
    "12": "Glass",
    "20": "Green roof",
    "80": "None",
    "90": "Other",
}


def _grouped(value):
    return f"{value:,.0f}".replace(",", " ")


def _coded(value, table):
    text = str(value)
    return f"{table[text]} (BBR {text})" if text in table else text


def unit_facts(units):
    """The Site page's rows for the building's registered units (tetragon.bbr_units)."""
    if not units or not units.get("total_units"):
        return []
    from tetragon.bbr_units import compact_floor_lines

    n, shops, stairs = units["total_units"], units["commercial_units"], units["stairwell_count"]
    counts = f"{n} unit{'s' if n > 1 else ''}"
    if shops:
        counts += f", {shops} commercial"
    if stairs:
        counts += f", {stairs} stairwell{'s' if stairs > 1 else ''}"
    facts = [("Units", counts), ("By floor", "\n".join(compact_floor_lines(units, max_lines=20)))]
    if units["anomalies"]:
        facts.append(("To check", "\n".join(units["anomalies"])))
    return facts


def bbr_facts(bbr):
    if not bbr:
        return []
    rows = [
        ("Built", bbr.get("year_built"), str),
        ("Storeys", bbr.get("storeys"), str),
        ("Use", bbr.get("use"), lambda v: _coded(v, BBR_USE)),
        ("Built area", bbr.get("built_area_m2"), lambda v: _grouped(v) + " m²"),
        ("Floor area", bbr.get("total_area_m2"), lambda v: _grouped(v) + " m²"),
        ("Walls", bbr.get("wall_material"), lambda v: _coded(v, BBR_WALLS)),
        ("Roof", bbr.get("roof_material"), lambda v: _coded(v, BBR_ROOF)),
    ]
    facts = []
    for label, value, render in rows:
        if value is None or value == "":
            continue
        try:
            facts.append((label, render(value)))
        except (TypeError, ValueError):
            facts.append((label, str(value)))
    return facts


def roof_range(outline):
    values = [v for v in outline.get("roof_z") or [] if isinstance(v, (int, float))]
    return (min(values), max(values)) if values else None


# ---------------------------------------------------------------- family previews
#
# Plain 2D drawings in millimetres, y up, for the Families tab's canvas. Openings and
# balconies reuse the build's own layout rules (opening_layout, render_mesh), so a preview
# shows what FreeCAD will make. Shapes: {"type": "rect", "rect": [x, y, w, h]},
# {"type": "poly", "points": [...], "closed": bool} or {"type": "label", "at", "text"}, each
# with a "role" the canvas colours (frame, glass, sash, bar, leaf, panel, swing, deck,
# railing, fixing, wall, facade, layer, profile, void, path, dim) and an optional "dash".


def with_defaults(fields, values):
    """A family's values over its schema defaults: what an instance would carry."""
    merged = {f["name"]: f["default"] for f in fields if "default" in f}
    merged.update(values)
    return merged


def _rect(x, y, w, h, role, **extra):
    return {"type": "rect", "rect": [x, y, w, h], "role": role, **extra}


def _poly(points, role, closed=True, **extra):
    return {
        "type": "poly",
        "points": [list(p) for p in points],
        "closed": closed,
        "role": role,
        **extra,
    }


def _bars(pattern, x, z, width, height):
    if not pattern:
        return []
    bw = pattern.get("width_mm", 24)
    return [
        _rect(x + p * width - bw / 2, z, bw, height, "bar") for p in pattern.get("vertical", [])
    ] + [_rect(x, z + p * height - bw / 2, width, bw, "bar") for p in pattern.get("horizontal", [])]


def window_elevation(spec):
    """Outside view: frame, bays from window_panes, sashes, glass and applied bars."""
    from tetragon.opening_layout import validate_opening_layout, window_panes

    validate_opening_layout(spec)
    w, h = spec["width_mm"], spec["height_mm"]
    rise = spec.get("arch_rise_mm", 0)
    shapes = [_poly(_arch(w, h, rise, 0, 0), "frame") if rise else _rect(0, 0, w, h, "frame")]
    sash = spec.get("sash_mm", 0)
    inner = _arch(w, h, rise, spec["frame_mm"], 0) if rise else None

    def pane_shape(x, z, pw, ph, role):
        # Under an arched head a pane is cut to the frame's inner arch, as the solid is.
        if inner is None or z + ph <= h - rise:
            return _rect(x, z, pw, ph, role)
        from tetragon.view_tools import clip_polygon

        return _poly(clip_polygon(inner, (x, z, x + pw, z + ph)), role)

    for pane in window_panes(spec):
        x, z, pw, ph = pane["x_mm"], pane["z_mm"], pane["width_mm"], pane["height_mm"]
        if sash:
            shapes.append(pane_shape(x, z, pw, ph, "sash"))
        shapes.append(pane_shape(x + sash, z + sash, pw - 2 * sash, ph - 2 * sash, "glass"))
        shapes += _bars(pane["glazing_bars"], x + sash, z + sash, pw - 2 * sash, ph - 2 * sash)
    sill = spec.get("external_sill")
    if sill:
        overhang, thickness = sill.get("side_overhang_mm", 25), sill.get("thickness_mm", 35)
        shapes.append(_rect(-overhang, -thickness, w + 2 * overhang, thickness, "sill"))
    return shapes


def _swing(x, z, width, height, hinge, inward):
    """Elevation swing mark: lines from the handle side's corners meet at the hinge side."""
    hinge_x, handle_x = (x, x + width) if hinge == "left" else (x + width, x)
    apex = [hinge_x, z + height / 2]
    return _poly([[handle_x, z], apex, [handle_x, z + height]], "swing", False, dash=inward)


def _arch(w, h, rise, inset, bottom):
    """Polyline of an arched head ring at `inset`, matching freecad_native's concentric arcs."""
    radius = w * w / (8 * rise) + rise / 2
    centre, r, half = h - radius, radius - inset, w / 2 - inset
    spring = centre + math.sqrt(r * r - half * half)
    start = math.atan2(spring - centre, half)
    arc = [
        [w / 2 + r * math.cos(a), centre + r * math.sin(a)]
        for a in (start + (math.pi - 2 * start) * i / 24 for i in range(25))
    ]
    return [[inset, bottom], [w - inset, bottom]] + arc


def door_elevation(spec):
    """Outside view: frame, leaves from door_columns, panels or glass, transom, swing marks."""
    from tetragon.opening_layout import door_columns, door_transoms, validate_opening_layout

    validate_opening_layout(spec)
    w, h, f = spec["width_mm"], spec["height_mm"], spec["frame_mm"]
    glazed = spec.get("door_type", "panel") == "glazed"
    transom = spec.get("transom_height_mm", 0) if glazed else 0
    rise = spec.get("arch_rise_mm", 0)
    leaf_h = h - f - transom
    shapes = [_poly(_arch(w, h, rise, 0, 0), "frame") if rise else _rect(0, 0, w, h, "frame")]
    lf = spec.get("leaf_frame_mm", 60)
    inward = spec.get("swing", "in") == "in"
    for column in [] if spec.get("door_type") == "opening" else door_columns(spec):
        x, cw = column["x_mm"], column["width_mm"]
        role = "sidelight" if column["role"] == "sidelight" else "leaf"
        shapes.append(_rect(x, 0, cw, leaf_h, role))
        if glazed:
            bottom = spec.get("bottom_panel_mm", 0)
            gw, gh = cw - 2 * lf, leaf_h - 2 * lf - bottom
            shapes.append(_rect(x + lf, lf + bottom, gw, gh, "glass"))
            shapes += _bars(spec.get("glazing_bars"), x + lf, lf + bottom, gw, gh)
        else:
            n = spec.get("panels", 3)
            ph = (h - f - (n + 1) * f) / n
            shapes += [_rect(x + f, f + i * (ph + f), cw - 2 * f, ph, "panel") for i in range(n)]
        if column["role"] == "leaf":
            shapes.append(_swing(x, 0, cw, leaf_h, column["hinge"], inward))
    if transom and rise:
        shapes.append(_poly(_arch(w, h, rise, f, leaf_h), "leaf"))
        shapes.append(_poly(_arch(w, h, rise, f + lf, leaf_h + lf), "glass"))
    elif transom:
        for column in door_transoms(spec):
            x, cw = column["x_mm"], column["width_mm"]
            shapes.append(_rect(x, leaf_h, cw, transom, "leaf"))
            gw, gh = cw - 2 * lf, transom - 2 * lf
            shapes.append(_rect(x + lf, leaf_h + lf, gw, gh, "glass"))
            shapes += _bars(spec.get("transom_glazing_bars"), x + lf, leaf_h + lf, gw, gh)
    return shapes


def balcony_plan(spec):
    """Deck outline and railing runs exactly as render_mesh builds them; facade along y=0."""
    from tetragon.render_mesh import balcony_outline, railing_segments

    points, labels = balcony_outline(spec)
    shapes = [_poly(points, "deck")]
    xs = [x for x, _ in points]
    shapes.append(_poly([[min(xs) - 300, 0], [max(xs) + 300, 0]], "facade", False, dash=True))
    for edge, a, b in zip(labels + ["wall"], points, points[1:] + points[:1], strict=True):
        if edge == "wall" and spec.get("outline"):
            shapes.append(_poly([a, b], "wall", False))
        elif isinstance(edge, str) and edge != "wall" and not spec.get(edge + "_railing", True):
            shapes.append(_poly([a, b], "wall", False))
    shapes += [_poly(segment, "railing", False) for segment in railing_segments(spec)]
    shapes += _fixings_and_screens(spec, plan=True)
    return shapes


def _fixings_and_screens(spec, plan):
    """Rods, brackets and screens (render_mesh), in plan (x, y) or front view (x, z)."""
    from tetragon.render_mesh import balcony_fixings, screen_panels

    shapes = []

    def rect(box, role):
        x0, x1, y0, y1, z0, z1 = box
        return (
            _rect(x0, y0, x1 - x0, y1 - y0, role) if plan else _rect(x0, z0, x1 - x0, z1 - z0, role)
        )

    for fixing in balcony_fixings(spec):
        if "rod" in fixing:
            a, b, _ = fixing["rod"]
            pick = (lambda p: [p[0], p[1]]) if plan else (lambda p: [p[0], p[2]])
            shapes += [
                rect(fixing["wall_plate"], "fixing"),
                _poly([pick(a), pick(b)], "fixing", False),
            ]
        else:
            shapes += [rect(fixing["wall_plate"], "fixing"), rect(fixing["leg"], "fixing")]
    shapes += [rect(panel["glass"], "glass") for panel in screen_panels(spec)]
    return shapes


def railing_bays(spec, a, b):
    """Posts and baluster centres along one railing run, as freecad_native.balcony_shape."""
    from tetragon.render_mesh import railing_members

    length = math.dist(a, b)
    continuous = spec.get("continuous_railing", False)
    post = railing_members(spec)["post"]
    width = railing_members(spec)["baluster"][1]
    gap = spec.get("max_clear_gap_mm", 90)
    bays = 1 if continuous else math.ceil(length / 1200)
    posts, balusters = set(), []
    for bay in range(bays):
        start, end = length * bay / bays, length * (bay + 1) / bays
        posts.update((start, end))
        clear = end - start - post
        n = max(1, math.ceil((clear - gap) / (width + gap)))
        spacing = (clear - n * width) / (n + 1)
        balusters += [
            start + post / 2 + spacing + width / 2 + i * (width + spacing) for i in range(n)
        ]
    return sorted(posts) if post else [], balusters, width


def balcony_front(spec):
    """Front elevation, deck top at 0: channel, railing runs on the front edge, posts, rails,
    rods and screens."""
    from tetragon.render_mesh import balcony_outline, railing_members, railing_segments

    points, labels = balcony_outline(spec)
    if spec.get("outline"):  # its extent along local x, and the runs at its front
        xs = [x for x, _ in points]
        x0, x1 = min(xs), max(xs)
    else:
        front = labels.index("front")
        x0, x1 = points[front][0], points[front + 1][0]
    fh, height = spec.get("frame_height_mm", 160), spec.get("railing_height_mm", 1100)
    shapes = [_rect(x0, -fh, x1 - x0, fh, "frame")]
    hw, hh = spec.get("handrail_width_mm", 0), spec.get("handrail_height_mm", 45)
    top = height - (hh if hw else 0)
    rail_top = top - spec.get("handrail_gap_mm", 0)
    members = railing_members(spec)
    top_h = members["top"][1]
    y = max(y for _, y in points) - 20
    for a, b in railing_segments(spec):
        if abs(a[1] - y) > 1e-6 or abs(b[1] - y) > 1e-6:
            continue  # side runs are seen end-on
        left = min(a[0], b[0])
        posts, balusters, width = railing_bays(spec, (min(a[0], b[0]), 0), (max(a[0], b[0]), 0))
        length = abs(b[0] - a[0])
        if hw:
            shapes.append(_rect(left, height - hh, length, hh, "handrail"))
        shapes.append(_rect(left, rail_top - top_h, length, top_h, "railing"))
        bottom = members["bottom_z"]
        if members["bottom"]:
            shapes.append(_rect(left, bottom, length, members["bottom"][1], "railing"))
            bottom += members["bottom"][1]
        post = spec.get("post_mm", 40)
        shapes += [_rect(left + p - post / 2, 0, post, top, "railing") for p in posts]
        shapes += [
            _rect(left + c - width / 2, bottom, width, rail_top - top_h - bottom, "baluster")
            for c in balusters
        ]
    return shapes + _fixings_and_screens(spec, plan=False)


def wall_section(spec):
    """Plan section through a 1 m length: layers from the outside (bottom) in, labelled."""
    t = spec["thickness_mm"]
    layers = spec.get("layers") or [{"material": spec.get("material", ""), "thickness_mm": t}]
    shapes, y = [], 0
    for index, layer in enumerate(layers):
        shapes.append(_rect(0, y, 1000, layer["thickness_mm"], "layer", index=index))
        shapes.append(
            {
                "type": "label",
                "at": [1020, y + layer["thickness_mm"] / 2],
                "text": f"{layer['material']} {layer['thickness_mm']:g}",
                "role": "dim",
            }
        )
        y += layer["thickness_mm"]
    shapes.append(_poly([[-60, 0], [1060, 0]], "facade", False, dash=True))
    return shapes


def sweep_section(spec):
    """Profile and voids around the path crosshair at the origin."""
    profile = spec.get("profile") or []
    shapes = [_poly(profile, "profile")] if len(profile) >= 3 else []
    shapes += [_poly(v, "void") for v in spec.get("profile_voids") or []]
    xs = [p[0] for p in profile] or [0]
    ys = [p[1] for p in profile] or [0]
    r = max(10, 0.12 * max(max(xs) - min(xs), max(ys) - min(ys)))
    shapes.append(_poly([[-r, 0], [r, 0]], "path", False))
    shapes.append(_poly([[0, -r], [0, r]], "path", False))
    return shapes


def roof_section(spec):
    """Cross-section over the width with overhangs; a hip shows the same section."""
    w, o, t = spec["width_mm"], spec.get("overhang_mm", 400), spec.get("thickness_mm", 200)
    pitch = math.radians(spec.get("pitch_deg", 35))
    kind = spec.get("roof_type", "gable")
    run = w + 2 * o if kind == "mono" else w / 2 + o
    rise = math.tan(pitch) * run
    if kind in ("flat",) or rise == 0:
        return [_rect(-o, 0, w + 2 * o, t, "roof"), _poly([[0, 0], [w, 0]], "wall", False)]
    if kind == "mono":
        top = [[-o, 0], [w + o, rise]]
    else:
        top = [[-o, 0], [w / 2, rise], [w + o, 0]]
    lift = t / math.cos(pitch)
    upper = [[x, y + lift] for x, y in reversed(top)]
    return [_poly(top + upper, "roof"), _poly([[0, 0], [w, 0]], "wall", False)]


def slab_plan(spec):
    return [_poly(spec["outline"], "deck")] + [_poly(o, "void") for o in spec.get("openings", [])]


PREVIEWS = {
    "window": [("Elevation from outside", window_elevation)],
    "door": [("Elevation from outside", door_elevation)],
    "balcony": [("Plan", balcony_plan), ("Front elevation", balcony_front)],
    "wall": [("Layer section", wall_section)],
    "sweep": [("Profile", sweep_section)],
    "cornice": [("Profile", sweep_section)],
    "gutter": [("Profile", sweep_section)],
    "roof": [("Section", roof_section)],
    "slab": [("Plan", slab_plan)],
}


def shape_bounds(shapes):
    xs, ys = [], []
    for shape in shapes:
        if shape["type"] == "rect":
            x, y, w, h = shape["rect"]
            xs += [x, x + w]
            ys += [y, y + h]
        elif shape["type"] == "poly":
            xs += [p[0] for p in shape["points"]]
            ys += [p[1] for p in shape["points"]]
        else:
            xs.append(shape["at"][0])
            ys.append(shape["at"][1])
    return [min(xs), min(ys), max(xs), max(ys)] if xs else [0, 0, 1, 1]


def family_preview(kind, spec):
    """[{title, shapes, bounds}] for one element spec, or ValueError with the reason."""
    if kind not in PREVIEWS:
        raise ValueError(f"No preview for {kind}")
    views = []
    for title, draw in PREVIEWS[kind]:
        try:
            shapes = draw(spec)
        except (KeyError, TypeError, ZeroDivisionError) as exc:
            raise ValueError(f"Preview needs valid parameters ({exc})") from None
        views.append({"title": title, "shapes": shapes, "bounds": shape_bounds(shapes)})
    return views


# ---------------------------------------------------------------- families tab

FAMILY_KINDS = ("window", "door", "balcony", "wall", "sweep", "cornice", "gutter", "roof", "slab")
KIND_TITLES = {
    "window": "Windows",
    "door": "Doors",
    "balcony": "Balconies",
    "wall": "Walls",
    "sweep": "Sweeps",
    "cornice": "Cornices",
    "gutter": "Gutters",
    "roof": "Roofs",
    "slab": "Slabs",
}
# Instance identity and provenance; a family stores none of them.
INSTANCE_KEYS = {
    "id", "kind", "storey", "host", "family", "family_revision", "evidence", "parameter_evidence"
}  # fmt: skip


def family_args(show_all=True) -> list[str]:
    return ["families", "--all"] if show_all else ["families"]


def family_schema_args(kind) -> list[str]:
    if kind not in FAMILY_KINDS:
        raise ValueError("Unknown element kind")
    return ["family-schema", kind]


def validate_family_args(family_id, parameters_path) -> list[str]:
    return [
        "instantiate-family",
        _project_id(family_id),
        "--parameters",
        str(parameters_path),
        "--validate",
    ]


def save_family_args(path, revision=None) -> list[str]:
    return ["save-family", str(path)] + (
        [] if revision is None else ["--revision", _revision(revision)]
    )


def apply_args(project_id, path, revision) -> list[str]:
    return ["apply", _project_id(project_id), str(path), "--revision", _revision(revision)]


def family_title(family_id, family):
    product = family.get("product") or {}
    if product.get("series"):
        return f"{product.get('manufacturer', '')} {product['series']}".strip()
    title = family.get("name") or family_id.replace("-", " ").capitalize()
    return "DK " + title[3:] if title.startswith("Dk ") else title


def family_rows(listing, query=""):
    """`families --all` as [(kind, title, rows)], filtered by every word of `query`."""
    entries = [
        (fid, f, "builtin", {k: v for k, v in f.items() if k != "kind"})
        for fid, f in (listing.get("builtins") or {}).items()
    ] + [
        (fid, f, "custom", dict(f.get("parameters") or {}))
        for fid, f in (listing.get("custom") or {}).items()
    ]
    words = query.lower().split()
    groups = {}
    for fid, family, source, parameters in entries:
        kind = family.get("kind")
        if kind not in FAMILY_KINDS:
            continue
        product = parameters.get("product") or {}
        row = {
            "id": fid,
            "kind": kind,
            "title": family_title(fid, {**parameters, "name": family.get("name")}),
            "source": source,
            "status": product.get("status"),
            "revision": family.get("revision") if source == "custom" else None,
            "parameters": parameters,
        }
        haystack = " ".join(
            str(v)
            for v in (fid, row["title"], kind, KIND_TITLES[kind], source, row["status"])
            + (parameters.get("material"), product.get("manufacturer"), product.get("series"))
            if v
        ).lower()
        if all(word in haystack for word in words):
            groups.setdefault(kind, []).append(row)
    return [
        (
            kind,
            KIND_TITLES[kind],
            sorted(groups[kind], key=lambda r: (r["source"], r["title"].lower())),
        )
        for kind in FAMILY_KINDS
        if kind in groups
    ]


def form_values(fields, parameters):
    """Initial form values: the family's parameters over schema defaults, editable fields only."""
    merged = with_defaults(fields, parameters)
    return {f["name"]: merged.get(f["name"]) for f in fields if not f["placement"]}


def changed_fields(values, base):
    return {name for name, value in values.items() if value != base.get(name)}


def parse_number_list(text, integer=False):
    """ "2, 1" → [2.0, 1.0]; empty → []. ValueError names the bad entry."""
    out = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part) if integer else float(part)
        except ValueError:
            raise ValueError(f"Not a number: {part}") from None
        if not math.isfinite(value):
            raise ValueError(f"Not a finite number: {part}")
        out.append(value)
    return out


def format_number_list(values):
    return ", ".join(f"{v:g}" for v in values or [])


def save_family_payload(family_id, name, kind, parameters, values, fields, keep_product=True):
    """Family JSON for save-family: what the source family set, plus every field changed from
    the schema default. Placement and instance keys stay out; the product reference is kept
    only on request, since edited dimensions may no longer match the supplier's."""
    defaults = {f["name"]: f.get("default") for f in fields}
    kept = {}
    for name_, value in values.items():
        if name_ in INSTANCE_KEYS or name_ not in defaults:
            continue
        if name_ in parameters or value != defaults[name_]:
            kept[name_] = value
    if keep_product and parameters.get("product"):
        kept["product"] = parameters["product"]
    else:
        kept.pop("product", None)
    return {"id": _project_id(family_id), "name": name.strip(), "kind": kind, "parameters": kept}


def instance_element(kind, family_id, parameters, values, placement, element_id, storey, name=""):
    """One element for `apply`: family parameters, the edited values, then its placement."""
    element = {k: v for k, v in parameters.items() if k not in INSTANCE_KEYS - {"evidence"}}
    element.update(values)
    element.update(placement)
    element.update(id=_project_id(element_id), storey=storey, kind=kind, family=family_id)
    if name:
        element["name"] = name
    return element


def unique_element_id(existing, stem):
    stem = slugify(stem, 56)
    taken = set(existing)
    for n in range(1, 10000):
        candidate = f"{stem}-{n}"
        if candidate not in taken:
            return candidate
    raise ValueError("No free element ID")


def field_errors(errors):
    """Validation errors keyed by top-level field; the rest (cross-field rules) are general."""
    by_field, general = {}, []
    for error in errors or []:
        loc = error.get("loc") or []
        if loc and isinstance(loc[0], str):
            path = ".".join(str(p) for p in loc[1:])
            by_field.setdefault(loc[0], []).append(
                f"{path}: {error.get('msg')}" if path else error.get("msg", "")
            )
        else:
            general.append(error.get("msg", ""))
    return by_field, general


def walls_on(project, storey):
    return [
        e
        for e in project.get("elements") or []
        if e.get("kind") == "wall" and e.get("storey") == storey
    ]


def wall_length(wall):
    return math.dist(wall["start"][:2], wall["end"][:2])


def _mm(value):
    return f"{value:,.0f}".replace(",", " ") + " mm"


def insert_summary(element, project, title=""):
    """One plain sentence describing the batch before it is applied."""
    kind = element["kind"]
    storeys = {s["id"]: s.get("name") or s["id"] for s in project.get("storeys") or []}
    where = storeys.get(element["storey"], element["storey"])
    what = f"{kind} {element['id']}" + (f" ({title})" if title else "")
    if kind in ("window", "door"):
        place = f"in wall {element['host']} at {_mm(element['offset_mm'])}, sill {_mm(element['sill_mm'])}"
    elif kind in ("balcony", "roof"):
        x, y = element.get("origin", (0, 0))
        place = f"at ({_mm(x)}, {_mm(y)}), rotated {element.get('rotation_deg', 0):g}°"
    elif kind == "wall":

        def point(p):
            return "(" + ", ".join(f"{v:,.0f}".replace(",", " ") for v in p[:2]) + ")"

        place = (
            f"from {point(element['start'])} to {point(element['end'])} mm, "
            f"{_mm(wall_length(element))} long"
        )
        if element.get("role"):
            place += f", {element['role']}"
        if element.get("cap_by"):
            place += f", capped by {', '.join(element['cap_by'])}"
        if element.get("base_by"):
            place += f", standing on {', '.join(element['base_by'])}"
    elif kind in ("sweep", "cornice", "gutter"):
        path = element["path"]
        length = sum(math.dist(a, b) for a, b in zip(path, path[1:], strict=False))
        place = f"along {len(path)} points, {_mm(length)}"
    else:
        place = ""
    revision = project.get("revision", 0)
    return (
        f"Add {what} on {where} {place}. "
        f"Revision {revision} → {revision + 1}; the batch fails as a whole if anything is invalid."
    ).replace("  ", " ")


# ---------------------------------------------------------------- form sections
#
# A kind's form in titled sections; advanced ones start collapsed unless they hold a change.
# Fields a map does not name land in "Other" (advanced), so new model fields still show.

FORM_SECTIONS = {
    "window": [
        ("Size", False, ("width_mm", "height_mm", "arch_rise_mm", "depth_mm", "material")),
        ("Bays", False, ("columns", "rows", "column_ratios", "row_ratios", "mullion_mm")),
        ("Frame and sash", False, ("frame_mm", "sash_mm", "glass_mm", "recess_mm")),
        ("Sprosser", True, ("glazing_bars", "pane_overrides")),
        ("Sill", True, ("sill_projection_mm", "external_sill")),
        ("Head arch (stik)", True, ("head_arch",)),
        ("Wall closure", True, ("wall_closure", "closure_mm")),
        ("Appearance", True, ("display_color",)),
        ("Phasing", True, ("phase_created", "phase_demolished")),
        ("Keynote", True, ("keynote",)),
        ("Design option", True, ("design_option",)),
    ],
    "door": [
        ("Size", False, ("width_mm", "height_mm", "depth_mm", "door_type", "material")),
        ("Leaves", False, ("leaves", "leaf_ratios", "hinge", "swing", "leaf_mm", "meeting_gap_mm")),
        (
            "Panels and glass",
            False,
            ("panels", "panel_recess_mm", "leaf_frame_mm", "glass_mm", "bottom_panel_mm"),
        ),
        ("Frame", False, ("frame_mm", "recess_mm")),
        (
            "Sidelight and head",
            True,
            (
                "sidelight_width_mm",
                "sidelight_side",
                "transom_height_mm",
                "arch_rise_mm",
                "head_arch",
            ),
        ),
        ("Sprosser", True, ("glazing_bars", "transom_glazing_bars")),
        ("Wall closure", True, ("wall_closure", "closure_mm")),
        ("Appearance", True, ("display_color",)),
        ("Phasing", True, ("phase_created", "phase_demolished")),
        ("Keynote", True, ("keynote",)),
        ("Design option", True, ("design_option",)),
    ],
    "balcony": [
        (
            "Size",
            False,
            (
                "width_mm",
                "projection_mm",
                "construction",
                "material",
                "deck_material",
                "slab_color",
            ),
        ),
        (
            "Railing",
            False,
            (
                "railing_style",
                "railing_height_mm",
                "max_clear_gap_mm",
                "baluster_profile",
                "post_mm",
                "bottom_rail_mm",
                "upper_flat_mm",
                "corner_posts_only",
                "continuous_railing",
                "railing_openings",
            ),
        ),
        (
            "Handrail and deck",
            False,
            (
                "handrail_width_mm",
                "handrail_height_mm",
                "handrail_radius_mm",
                "handrail_gap_mm",
                "board_mm",
                "board_gap_mm",
                "deck_mm",
            ),
        ),
        ("Underside", False, ("soffit_mm", "soffit_fall_percent")),
        (
            "Shape",
            True,
            (
                "left_splay_mm",
                "left_splay_depth_mm",
                "left_splay_start_mm",
                "right_splay_mm",
                "right_splay_depth_mm",
                "right_splay_start_mm",
                "left_railing",
                "right_railing",
                "left_railing_reach_mm",
                "right_railing_reach_mm",
                "outline",
                "wall_edges",
            ),
        ),
        (
            "Fixing and privacy screen",
            True,
            (
                "mounting",
                "tension_rod_rise_mm",
                "screen_side",
                "screen_height_mm",
                "screen_material",
            ),
        ),
        ("Frame", True, ("frame_profile", "frame_height_mm", "frame_width_mm", "steel_mm")),
        ("Appearance", True, ("display_color",)),
        ("Phasing", True, ("phase_created", "phase_demolished")),
        ("Keynote", True, ("keynote",)),
        ("Design option", True, ("design_option",)),
    ],
    "wall": [
        ("Size", False, ("thickness_mm", "height_mm", "material")),
        ("Build-up", False, ("layers", "stack")),
        ("Role", False, ("role", "party_wall", "adjacent_property")),
        ("Curtain wall", True, ("curtain",)),
        ("Junctions", True, ("start_join", "end_join", "cap_by", "base_by", "trim_by")),
        ("Advanced", True, ("grid_angle_deg", "display_color")),
        ("Phasing", True, ("phase_created", "phase_demolished")),
        ("Keynote", True, ("keynote",)),
        ("Design option", True, ("design_option",)),
    ],
}
# Shown above the form (product) or only when editing one placed element.
FAMILY_HIDDEN = {"product", "name", "trim_by", "cap_by", "base_by", "start_join", "end_join"}
EDIT_HIDDEN = {"product"}


def form_sections(kind, fields, changed=(), editing=False, values=None):
    """[{title, advanced, open, changed, fields}] for a kind's form.

    Placement fields form a leading "Placement" section when editing a placed element and
    are left out otherwise. An advanced section opens when it holds a changed value, or a
    value in `values` that differs from the schema default (a family's transom, say).
    """
    hidden = EDIT_HIDDEN if editing else FAMILY_HIDDEN
    specs = {f["name"]: f for f in fields if f["name"] not in hidden}
    placement = [n for n, f in specs.items() if f["placement"]]
    layout = list(FORM_SECTIONS.get(kind, [("Parameters", False, tuple(specs))]))
    if editing:
        layout = [("Identity", False, ("name",)), ("Placement", False, tuple(placement))] + layout
    else:
        specs = {n: f for n, f in specs.items() if not f["placement"]}
    used, sections = set(), []
    for title, advanced, names in layout + [("Other", True, tuple(specs))]:
        names = [n for n in names if n in specs and n not in used]
        if not names:
            continue
        used.update(names)
        count = len(set(names) & set(changed))
        used_here = values is not None and any(
            values.get(n) != specs[n].get("default") for n in names if n in values
        )
        sections.append(
            {
                "title": title,
                "advanced": advanced,
                "open": not advanced or bool(count) or used_here,
                "changed": count,
                "fields": [specs[n] for n in names],
            }
        )
    return sections


# Published product dimensions that a form field stands for, beyond an equal name.
PRODUCT_FIELDS = {
    "combined_sightline_mm": ("frame_mm", "sash_mm"),
    "available_frame_depth_1_mm": ("depth_mm",),
    "available_frame_depth_2_mm": ("depth_mm",),
    "available_frame_depth_3_mm": ("depth_mm",),
    "top_rail_width_mm": ("railing_style", "continuous_railing"),
    "top_rail_height_mm": ("railing_style", "continuous_railing"),
    "baluster_diameter_mm": ("baluster_profile", "railing_style"),
    "baluster_width_mm": ("baluster_profile", "railing_style"),
    "baluster_thickness_mm": ("baluster_profile", "railing_style"),
}


def product_dimensions_changed(parameters, changed):
    """Changed fields that a preset's published product dimensions cover, sorted."""
    published = (parameters.get("product") or {}).get("published_dimensions") or {}
    covered = set()
    for name in published:
        covered.add(name)
        covered.update(PRODUCT_FIELDS.get(name, ()))
    return sorted(covered & set(changed))


# Batch errors from `apply` that belong to one placement input in the Insert dialog.
ERROR_FIELDS = (
    ("extends past wall end", "offset_mm"),
    ("Overlapping openings", "offset_mm"),
    ("extends above wall", "sill_mm"),
    ("must reference a wall on the same storey", "host"),
    ("frame extends beyond host thickness", "host"),
    ("Wall baseline", "end"),
    ("Sweep segments", "path"),
    ("unknown storey", "storey"),
    ("Duplicate", "element_id"),
    ("capping element", "cap_by"),
    ("capped only by", "cap_by"),
    ("base element", "base_by"),
    ("base attaches only", "base_by"),
    ("both its top and its base", "base_by"),
)
PLACEMENT_INPUTS = (
    "offset_mm",
    "sill_mm",
    "host",
    "start",
    "end",
    "path",
    "origin",
    "rotation_deg",
)


def insert_error_fields(message):
    """Which Insert-dialog inputs an `apply` error names; empty when it is a general one."""
    found = []
    for needle, name in ERROR_FIELDS:
        if needle.lower() in message.lower() and name not in found:
            found.append(name)
    if not found:
        found = [n for n in PLACEMENT_INPUTS if re.search(rf"\b{n}\b", message)]
    return found


def cap_choices(project):
    """Elements a wall can be capped by, as the model allows: roofs and plain sweeps."""
    return [
        (e["id"], f"{e['id']} · {e['kind']}")
        for e in project.get("elements") or []
        if e.get("kind") in ("roof", "sweep")
    ]


# ---------------------------------------------------------------- canvases


def grid_step(px_per_mm, minimum_px=12):
    """The smallest 1-2-5 step in mm drawn at least `minimum_px` apart."""
    step = 0.1
    while step * px_per_mm < minimum_px:
        for factor in (2, 2.5, 2):
            step *= factor
            if step * px_per_mm >= minimum_px:
                break
    return round(step, 6)


class Viewport:
    """World millimetres (y up) to widget pixels (y down): fit, zoom about a point and pan."""

    def __init__(self, scale=1.0, ox=0.0, oy=0.0):
        self.scale, self.ox, self.oy = scale, ox, oy

    def fit(self, bounds, width, height, margin=24):
        x0, y0, x1, y1 = bounds
        w, h = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
        self.scale = max(1e-6, min((width - 2 * margin) / w, (height - 2 * margin) / h))
        self.ox = width / 2 - self.scale * (x0 + x1) / 2
        self.oy = height / 2 + self.scale * (y0 + y1) / 2
        return self

    def to_screen(self, p):
        return self.ox + p[0] * self.scale, self.oy - p[1] * self.scale

    def to_world(self, px, py):
        return (px - self.ox) / self.scale, (self.oy - py) / self.scale

    def zoom(self, factor, px, py, low=1e-3, high=1e3):
        """Scale by `factor`, keeping the world point under (px, py) fixed."""
        wx, wy = self.to_world(px, py)
        self.scale = min(high, max(low, self.scale * factor))
        self.ox, self.oy = px - wx * self.scale, py + wy * self.scale

    def pan(self, dx, dy):
        self.ox += dx
        self.oy += dy


# ---------------------------------------------------------------- profiles mode


def profile_family_payload(family_id, name, kind, profile, voids, material="", color=None):
    """A custom sweep, cornice or gutter family from the profile editor, tidied to 0.1 mm."""
    from tetragon.profiles import tidy

    if kind not in ("sweep", "cornice", "gutter"):
        raise ValueError("A profile family is a sweep, cornice or gutter")
    if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("Display colour must be #RRGGBB")
    parameters = {"profile": tidy(profile), "profile_voids": [tidy(v) for v in voids]}
    if material.strip():
        parameters["material"] = material.strip()
    if color:
        parameters["display_color"] = color
    return {
        "id": _project_id(family_id),
        "name": name.strip(),
        "kind": kind,
        "parameters": parameters,
    }


PARAMETER_LABEL = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
# A labelled dimension's reference planes, named for the side each lies on: (low, high).
PLANE_SIDES = {"x": ("left", "right"), "y": ("front", "back"), "r": ("inner", "outer"),
               "z": ("bottom", "top")}  # fmt: skip


def labelled_planes(drawing, ids, insertion_point, shape="extrusion", tolerance_mm=0.5):
    """Revit's labelled dimensions in a family's sketch: the view's dimensions `ids`, each one's
    text a parameter's name (Revit's Label), as that parameter and the reference planes at its
    ends, about `insertion_point` in the view's frame. A dimension across x (a revolution's
    section: r) or up y (z) whose ends lie either side of the insertion point at the same
    distance is an EQ pair: planes at -1/2 and +1/2 of it. Any other moves its far end: a plane
    at +-1 times it from its near end, which stays. Returns (dimensions {name: mm}, planes
    {name: models.FormPlane fields})."""
    from tetragon.detailing import view_frame

    by_id = {a["id"]: a for a in drawing.get("annotations", [])}
    to2d = view_frame(drawing)[0]
    px, py = float(insertion_point[0]), float(insertion_point[1])
    across = ("r", "z") if shape == "revolution" else ("x", "y")
    dimensions, planes = {}, {}
    for i in ids:
        a = by_id.get(i)
        if a is None or a["kind"] != "dimension":
            raise ValueError(f"{i} is no dimension of {drawing['id']}")
        label = a.get("text", "").strip()
        if not PARAMETER_LABEL.match(label):
            raise ValueError(f"Dimension {i} is labelled {label!r}: label it with a parameter's "
                             "name, such as width_mm")  # fmt: skip
        if len(a["points"]) != 2:
            raise ValueError(f"Dimension {i} has {len(a['points'])} references: a labelled "
                             "dimension has two")  # fmt: skip
        (x0, y0), (x1, y1) = [(to2d(p)[0] - px, to2d(p)[1] - py) for p in a["points"]]
        if abs(y1 - y0) <= tolerance_mm:
            axis, ends = across[0], sorted((x0, x1))
        elif abs(x1 - x0) <= tolerance_mm:
            axis, ends = across[1], sorted((y0, y1))
        else:
            raise ValueError(f"Dimension {i} runs neither across nor up the view: a labelled "
                             "dimension measures one of them")  # fmt: skip
        low, high = ends
        size = round(high - low, 1) + 0.0
        if size <= 0:
            raise ValueError(f"Dimension {i} measures nothing")
        if label in dimensions and abs(dimensions[label] - size) > tolerance_mm:
            raise ValueError(f"{label} is {dimensions[label]:g} mm by one dimension and "
                             f"{size:g} mm by another")  # fmt: skip
        dimensions[label] = size
        sides = PLANE_SIDES[axis]
        if abs(low + high) <= tolerance_mm and low < 0 < high:  # EQ about the insertion point
            made = {f"{label}_{sides[0]}": {"axis": axis, "of": label, "factor": -0.5},
                    f"{label}_{sides[1]}": {"axis": axis, "of": label, "factor": 0.5}}  # fmt: skip
        elif abs(low) <= abs(high):  # the near end stays, the high end moves
            made = {f"{label}_{sides[1]}": {"axis": axis, "of": label, "factor": 1.0,
                                            "offset_mm": round(low, 1) + 0.0}}  # fmt: skip
        else:
            made = {f"{label}_{sides[0]}": {"axis": axis, "of": label, "factor": -1.0,
                                            "offset_mm": round(high, 1) + 0.0}}  # fmt: skip
        for plane, fields in made.items():
            if plane in planes and planes[plane] != fields:
                raise ValueError(f"{label} is dimensioned twice on its {plane.rsplit('_')[-1]} "
                                 "side from different places")  # fmt: skip
            planes[plane] = fields
    return dimensions, planes


def form_family_payload(family_id, name, drawing, ids, insertion_point, height_mm=None,
                        material="", shape="extrusion", dimension_ids=(), height_from=None):  # fmt: skip
    """Revit's Generic Model family sketched in a view as Revit's Family Editor sketches one:
    the view's closed detail lines `ids` (tetragon.profiles.profile_from_detailing) about
    `insertion_point`, as a form family (tetragon.library's form families: placed at a point,
    turned). An extrusion is sketched in a plan, its outline extruded `height_mm`; a blend in
    a plan too, as two loops, its base and, inside it, its top with as many corners (each
    paired with the base corner nearest it), lofted `height_mm`; a revolution in a section or
    elevation, its profile (x out from the axis through the insertion point, y up) turned
    about it, as tall as the profile. Revit's labelled dimensions `dimension_ids` among the
    view's annotations make it parametric (labelled_planes, library.parametrized_form): each
    sketch corner on one of their planes locks to it; `height_from` names a parameter that is
    its height (an extrusion's or a blend's, `height_mm`)."""
    from pydantic import ValidationError

    from tetragon.models import Form
    from tetragon.profiles import profile_from_detailing

    plan = drawing.get("axis", "z") == "z" and not drawing.get("angle_deg")
    if shape in ("extrusion", "blend") and not plan:
        raise ValueError(f"An {shape} family is sketched in a plan: its outline is a plan's"
                         if shape == "extrusion" else
                         "A blend family is sketched in a plan: its base and top are a plan's")  # fmt: skip
    if shape == "revolution" and drawing.get("axis", "z") == "z":
        raise ValueError("A revolution family is sketched in a section or elevation: its "
                         "profile is a height across its axis")  # fmt: skip
    if shape not in ("extrusion", "blend", "revolution"):
        raise ValueError("A form family is an extrusion, a blend or a revolution")
    outline, voids = profile_from_detailing(drawing, ids, insertion_point)
    if shape == "blend":
        if len(voids) != 1 or len(voids[0]) != len(outline):
            raise ValueError("A blend is sketched as two loops, its base and inside it its top, "
                             f"with as many corners ({len(outline)})")  # fmt: skip
        top = voids[0][::-1]  # anticlockwise, as the base
        n = len(top)
        turn = min(range(n), key=lambda k: sum(
            (top[(i + k) % n][0] - x) ** 2 + (top[(i + k) % n][1] - y) ** 2
            for i, (x, y) in enumerate(outline)))  # fmt: skip
        voids, top = [], [top[(i + turn) % n] for i in range(n)]
    elif voids:
        raise ValueError("A form has no voids: sketch one closed outline")
    if shape == "revolution":
        if min(x for x, _ in outline) < -0.5:
            raise ValueError("A revolution's profile lies on one side of its axis: pick the "
                             "insertion point on the axis, left of the profile")  # fmt: skip
        profile = [[max(0.0, x), y] for x, y in outline]
        reach = max(r for r, _ in profile)
        height_mm = max(h for _, h in profile)
        if min(h for _, h in profile) < -0.5 or height_mm <= 0 or reach <= 0:
            raise ValueError("A revolution's profile rises from its base: pick the insertion "
                             "point at the profile's foot")  # fmt: skip
        parameters = {"shape": "revolution", "profile": profile, "axis": [0.0, 0.0],
                      "outline": [[-reach, -reach], [reach, -reach], [reach, reach],
                                  [-reach, reach]]}  # fmt: skip
    elif shape == "blend":
        parameters = {"shape": "blend", "outline": outline, "top_outline": top}
    else:
        parameters = {"outline": outline}
    if height_mm is None or not 0 < float(height_mm) <= 100000:
        raise ValueError("A form's height is over 0 and at most 100000 mm")
    parameters["height_mm"] = round(float(height_mm), 1)
    if material.strip():
        parameters["material"] = material.strip()
    if dimension_ids or height_from:
        from tetragon.library import parametrized_form

        dimensions, planes = labelled_planes(drawing, dimension_ids, insertion_point, shape)
        if height_from:
            if not PARAMETER_LABEL.match(height_from) or height_from in dimensions:
                raise ValueError(f"The height's parameter {height_from!r} is a new name, such "
                                 "as height_mm")  # fmt: skip
            dimensions[height_from] = parameters["height_mm"]
        parameters, _ = parametrized_form(parameters, dimensions, planes,
                                          height_from=height_from or None)  # fmt: skip
    try:
        Form.model_validate({"id": "f", "storey": "s", **parameters})
    except ValidationError as exc:
        raise ValueError(str(exc.errors()[0]["msg"])) from None
    return {"id": _project_id(family_id), "name": name.strip(), "kind": "form",
            "parameters": parameters}  # fmt: skip


def path_from_points(points, storey_elevation=0):
    """Model points (FreeCAD mm) as a sweep path: storey-relative z, 0.1 mm, no repeats."""
    path = []
    for x, y, z in points:
        p = [round(x, 1) + 0.0, round(y, 1) + 0.0, round(z - storey_elevation, 1) + 0.0]
        if not path or math.dist(p, path[-1]) >= 1:
            path.append(p)
    if len(path) < 2:
        raise ValueError("Select a wire or edges at least 1 mm long")
    return path


def selection_target(project_json, element_id):
    """(project ID, built revision) from a model's TetragonProject property."""
    try:
        project = json.loads(project_json)
    except (TypeError, ValueError):
        raise ValueError("This model has no readable Tetragon project record") from None
    if not any(e.get("id") == element_id for e in project.get("elements") or []):
        raise ValueError(f"{element_id} is not in the model's project record")
    return project["id"], project.get("revision")


def validate_element_args(path) -> list[str]:
    return ["validate-element", str(path)]


def edit_values(fields, element):
    """Form values for editing a placed element: placement included, product left out."""
    merged = with_defaults(fields, element)
    return {f["name"]: merged.get(f["name"]) for f in fields if f["name"] not in EDIT_HIDDEN}


def edited_element(element, values):
    """The element with edited values; identity, host, family and evidence are kept."""
    return {**element, **{k: v for k, v in values.items() if k not in INSTANCE_KEYS}}


# ------------------------------------------------- regional inventory & municipal archive UI logic

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def _safe_token(value, label="ID") -> str:
    text = str(value or "").strip()
    if not _SAFE_TOKEN_RE.fullmatch(text):
        raise ValueError(f"Invalid {label}")
    return text


def inventory_sync_args(preset="greater-copenhagen-1850-1970", run_id=None) -> list[str]:
    args = ["inventory", "sync", "--preset", _safe_token(preset, "inventory preset")]
    if run_id is not None:
        args += ["--run-id", _safe_token(run_id, "inventory run ID")]
    return args


def inventory_status_args(run_id=None) -> list[str]:
    args = ["inventory", "status"]
    if run_id is not None:
        args.append(_safe_token(run_id, "inventory run ID"))
    return args


def inventory_export_args(run_id, fmt="csv") -> list[str]:
    if fmt not in ("csv", "xlsx"):
        raise ValueError("Export format must be 'csv' or 'xlsx'")
    return ["inventory", "export", _safe_token(run_id, "inventory run ID"), "--format", fmt]


def archive_plan_args(building_id, municipality=None, address=None) -> list[str]:
    args = ["archive", "plan", "--building-id", _safe_token(building_id, "BBR building ID")]
    if municipality:
        args += ["--municipality", _safe_token(municipality, "municipality code")]
    if address:
        args += ["--address", str(address).strip()]
    return args


def archive_open_args(building_id, municipality=None, address=None, no_browser=False) -> list[str]:
    args = ["archive", "open", "--building-id", _safe_token(building_id, "BBR building ID")]
    if municipality:
        args += ["--municipality", _safe_token(municipality, "municipality code")]
    if address:
        args += ["--address", str(address).strip()]
    if no_browser:
        args.append("--no-browser")
    return args


def archive_review_args(job_id) -> list[str]:
    return ["archive", "review", _safe_token(job_id, "archive job ID")]


def archive_pages_args(acquisition_id, category=None, include_correspondence=False) -> list[str]:
    args = ["archive", "pages", _safe_token(acquisition_id, "acquisition ID")]
    if category and category != "all":
        args += ["--category", _safe_token(category, "page category")]
    if include_correspondence:
        args.append("--include-correspondence")
    return args


def archive_attach_args(job_id, project_id, revision, page=None, dry_run=False) -> list[str]:
    args = [
        "archive",
        "attach",
        _safe_token(job_id, "archive job ID"),
        "--project",
        _project_id(project_id),
        "--expected-revision",
        _revision(revision),
    ]
    if page is not None:
        page_i = int(page)
        if page_i < 1:
            raise ValueError("Page number must be >= 1")
        args += ["--page", str(page_i)]
    if dry_run:
        args.append("--dry-run")
    return args


ARCHIVE_PAGE_FILTERS = (
    ("all", "All drawings"),
    ("plans", "Plans"),
    ("courtyard_elevations", "Courtyard"),
    ("street_elevations", "Street"),
    ("sections", "Sections"),
    ("structural", "Structural"),
    ("review_tray", "Review tray"),
)


def site_archive_summary(plan: dict | None) -> dict:
    """Summarize a building's inventory & municipal archive state for Studio's Site tab."""
    if not plan:
        return {
            "scope": "greater-copenhagen-1850-1970",
            "snapshot": "Not synced",
            "count": 0,
            "unmatched_entrances": 0,
            "portal": "Manual import",
            "access_mode": "manual",
            "primary_action": "Add downloaded PDF",
            "entrances": [],
            "state": "empty",
        }
    inv = plan.get("inventory") or {}
    provider = plan.get("provider") or "manual"
    portal = (
        f"{provider.title()} ({plan.get('municipality_name') or plan.get('municipality')})"
        if provider != "manual"
        else f"Manual import ({plan.get('municipality_name') or plan.get('municipality')})"
    )
    jobs = plan.get("jobs") or []
    if any(j.get("state") == "login_required" for j in jobs):
        action = "Resume after login"
        state = "login_required"
    elif int(plan.get("candidates_total") or 0) > 0:
        action = "Review matches"
        state = "ready"
    elif plan.get("landing_url") and not plan.get("provider_disabled"):
        action = "Open archive"
        state = "ready"
    else:
        action = "Add downloaded PDF"
        state = "manual_only"

    if inv.get("run_id") and not inv.get("complete"):
        state = "incomplete"

    entrances = [
        {
            "address": e.get("address_text") or "",
            "husnummer_id": e.get("husnummer_id") or "",
            "is_primary": bool(e.get("is_primary")),
            "conflict": bool(e.get("relationship_conflict")),
        }
        for e in (plan.get("entrances") or [])
    ]
    return {
        "scope": inv.get("scope") or "greater-copenhagen-1850-1970",
        "snapshot": inv.get("snapshot_utc") or "Not synced",
        "count": int(inv.get("total_unique_buildings") or 0),
        "unmatched_entrances": int(inv.get("unmatched_entrances") or 0),
        "portal": portal,
        "access_mode": plan.get("access_mode") or "manual",
        "primary_action": action,
        "entrances": entrances,
        "state": state,
        "complete": bool(inv.get("complete")),
    }


def filter_archive_pages(
    pages: list[dict], category: str = "all", *, include_correspondence: bool = False
) -> list[dict]:
    """Filter classified archive pages for Studio's Sources tab (correspondence hidden by default)."""
    out = []
    for page in pages or []:
        if not include_correspondence and page.get("is_correspondence"):
            continue
        if category == "all":
            out.append(page)
        elif category == "review_tray":
            if page.get("review_tray"):
                out.append(page)
        elif category in (page.get("categories") or []):
            out.append(page)
    return out


def sources_archive_banner(state: str, detail: str = "") -> tuple[str, str]:
    """Map archive/page states to explicit (banner_level, user_message) for Studio's Sources tab."""
    messages = {
        "no_results": ("info", "No matching archive drawings found for this building."),
        "locked": (
            "warn",
            "Archive document is locked by the municipality and remains unavailable; do not retry.",
        ),
        "offline": (
            "warn",
            "Portal unreachable offline. Select a locally downloaded PDF to continue modelling.",
        ),
        "cancelled": (
            "info",
            "Archive retrieval was cancelled; local project sources are unchanged.",
        ),
        "stale": (
            "warn",
            "Project revision changed while reviewing sources. Refresh before attaching.",
        ),
        "incomplete": (
            "warn",
            "Inventory or page review is incomplete; inspect missing items before relying on totals.",
        ),
        "login_required": (
            "warn",
            "Portal session expired. Sign in locally and revalidate before resuming.",
        ),
    }
    level, base = messages.get(state, ("info", "Archive state updated."))
    return (level, f"{base} {detail}".strip() if detail else base)


# Operator-selected public landing pages only. Never accept a URL from a project.
FILARKIV_PORTALS = {
    "København": "https://public.filarkiv.dk/101",
    "Frederiksberg": "https://public.filarkiv.dk/147",
}


def filarkiv_note(municipality: str, case: str) -> str:
    case = case.strip()
    if municipality not in FILARKIV_PORTALS or not re.fullmatch(
        r"[A-Za-z0-9ÆØÅæøå][A-Za-z0-9ÆØÅæøå ./_-]{0,79}", case
    ):
        raise ValueError("Choose a municipality and enter a case number, not a URL.")
    return f"FilArkiv · {municipality} · {case}"


def case_files(paths):
    selected = []
    for path in dict.fromkeys(map(Path, paths)):
        if path.suffix.lower() != ".pdf" or path.is_symlink() or not path.is_file():
            raise ValueError("Select local PDF files from one case.")
        if path.stat().st_size > 250_000_000:
            raise ValueError("PDF exceeds Tetragon's 250 MB limit.")
        with path.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise ValueError("A selected file has no PDF header. Check for a login page.")
        selected.append((str(path), "plan"))
    if not selected:
        raise ValueError("Choose at least one PDF.")
    return selected


# ---------------------------------------------------------------- cloud storage (stdlib only)

CLOUD_PROVIDERS = ("dropbox", "gdrive", "s3", "nextcloud")
CLOUD_PROVIDER_LABELS = {
    "dropbox": "Dropbox",
    "gdrive": "Google Drive",
    "s3": "S3 / Object Storage",
    "nextcloud": "Nextcloud",
}
CLOUD_PORTAL_URLS = {
    "dropbox": "https://www.dropbox.com/home",
    "gdrive": "https://drive.google.com/drive/my-drive",
    "s3": "https://s3.console.aws.amazon.com/s3/home",
    "nextcloud": "",
}


def cloud_list_args() -> list[str]:
    return ["cloud", "list"]


def cloud_test_args(remote: str) -> list[str]:
    return ["cloud", "test", remote]


def cloud_remove_args(remote: str) -> list[str]:
    return ["cloud", "remove", remote]


def cloud_ls_args(
    remote: str, path: str = "", limit: int = 100, cursor: str | None = None
) -> list[str]:
    args = ["cloud", "ls", remote]
    if path:
        args.append(path)
    args += ["--limit", str(limit)]
    return args + (["--cursor", cursor] if cursor else [])


def cloud_pull_reference_args(
    remote: str,
    remote_path: str,
    project_id: str,
    expected_revision: int,
    *,
    kind: str = "auto",
    note: str = "",
) -> list[str]:
    args = [
        "cloud",
        "pull",
        remote,
        remote_path,
        "--project",
        project_id,
        "--expected-revision",
        str(expected_revision),
        "--kind",
        kind,
    ]
    if note:
        args += ["--note", note]
    return args


def cloud_push_args(
    project_id: str,
    remote: str,
    *,
    prefix: str = "",
    include: str = "package",
) -> list[str]:
    args = ["cloud", "push", project_id, remote, "--include", include]
    if prefix:
        args += ["--prefix", prefix]
    return args


def cloud_add_args(
    name: str,
    provider: str,
    *,
    config: dict | None = None,
    secret_file: str | Path,
) -> list[str]:
    cfg = config or {}
    args = ["cloud", "add", name, "--provider", provider, "--secret-file", str(secret_file)]
    if cfg.get("root_path"):
        args += ["--root-path", str(cfg["root_path"])]
    if cfg.get("root_folder_id"):
        args += ["--folder-id", str(cfg["root_folder_id"])]
    if cfg.get("drive_id"):
        args += ["--drive-id", str(cfg["drive_id"])]
    if cfg.get("bucket"):
        args += ["--bucket", str(cfg["bucket"])]
    if cfg.get("region"):
        args += ["--region", str(cfg["region"])]
    if cfg.get("endpoint"):
        args += ["--endpoint", str(cfg["endpoint"])]
    if cfg.get("prefix"):
        args += ["--prefix", str(cfg["prefix"])]
    if cfg.get("path_style"):
        args.append("--path-style")
    if cfg.get("url"):
        args += ["--url", str(cfg["url"])]
    return args


def write_cloud_secret_temp(secrets: dict) -> tuple[Path, Path]:
    """Write a private 0600 temp JSON file for `tetragon cloud add --secret-file`."""
    directory = Path(tempfile.mkdtemp(prefix="tetragon-cloud-key-"))
    os.chmod(directory, 0o700)
    path = directory / "secret.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(secrets, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return path, directory
