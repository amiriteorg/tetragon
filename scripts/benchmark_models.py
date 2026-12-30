"""Benchmark: how well a language model, small and cheap ones above all, works Tetragon's tools.

Each task is a plain request ("make the two ground-floor windows in the south facade 1400 mm
wide"). The model gets the server's own instructions and tool list and nothing else, as an MCP
client that shows a model tools but not resources gives it, and calls tools until it answers.
The task is then graded on the project the workspace holds, not on what the model says it did:
the asked change is there, nothing else changed, and the layout still checks out.

A model is `mistral:<id>`, `ollama:<tag>` or `<https://host/v1>#<id>`, any server with an
OpenAI-style /chat/completions. The key is read from --key-file (never from an argument).

    uv run python scripts/benchmark_models.py --model mistral:ministral-8b-2512 \\
        --key-file ~/mistral.key --toolsets core --out bench-models

Requests go to that provider, so run it on the synthetic buildings here, never on a client's
project. Tool results have the home folder's path removed. `address` needs a Datafordeler key and
`build` needs FreeCAD; both are left out of the default set (--tasks all adds them).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import pwd
import re
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from mcp.shared.memory import create_connected_server_and_client_session

sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_demo import demo  # noqa: E402

from tetragon.config import Settings  # noqa: E402
from tetragon.layout import check_layout, point_distance  # noqa: E402
from tetragon.models import Project  # noqa: E402
from tetragon.server import create_server  # noqa: E402
from tetragon.service import Tetragon  # noqa: E402

BASES = {"mistral": "https://api.mistral.ai/v1", "ollama": "http://127.0.0.1:11434/v1"}
# USD per million tokens (input, cached input, output), https://docs.mistral.ai/inference/pricing
# read 2026-12-29. A model not listed here reports tokens and no cost.
PRICES = {
    "ministral-3b-2512": (0.10, 0.10, 0.10),
    "ministral-8b-2512": (0.15, 0.15, 0.15),
    "ministral-14b-2512": (0.20, 0.20, 0.20),
    "mistral-small-2603": (0.15, 0.15, 0.60),
    "mistral-5-nano": (0.105, 0.0125, 0.30),
    "mistral-5-flash": (0.21, 0.025, 0.60),
    "mistral-large-4": (0.70, 0.07, 2.10),
    "deepseek-v4-1-flash-1017": (0.30, 0.007, 1.20),
    "zai-glm-5-3-flash": (0.15, 0.03, 0.50),
}
MAX_STEPS = 24
RESULT_CHARS = 100_000  # about 25,000 tokens, where common clients cut a tool result
SYSTEM = (
    "You operate Tetragon, a building modelling program, for the user through its tools. "
    "Carry out the request with the tools, then answer briefly in the user's language, saying "
    "what you did. If something could not be done, say so."
)


# ---------------------------------------------------------------------------- the tasks


@dataclass
class Outcome:
    """What a run left behind, for a task's grader."""

    service: Tetragon
    before: dict | None
    answer: str
    checks: dict[str, bool] = field(default_factory=dict)

    def project(self, project_id="house") -> dict | None:
        try:
            return self.service.workspace.load(project_id).model_dump(mode="json")
        except Exception:
            return None

    def check(self, name: str, passed) -> None:
        self.checks[name] = bool(passed)

    def changed(self, after: dict) -> tuple[set, set, set]:
        """The ids of elements added, changed and removed since the task began."""
        old = {e["id"]: e for e in self.before["elements"]}
        new = {e["id"]: e for e in after["elements"]}
        # Evidence may be annotated with a source; the geometry and materials are what count.
        bare = lambda e: {k: v for k, v in e.items() if "evidence" not in k}  # noqa: E731
        return (
            new.keys() - old.keys(),
            {i for i in new.keys() & old.keys() if bare(new[i]) != bare(old[i])},
            old.keys() - new.keys(),
        )

    def only(self, after: dict, *, added=0, changed=(), removed=()) -> None:
        new, touched, gone = self.changed(after)
        self.check(
            "nothing else changed",
            len(new) == added and touched <= set(changed) and gone == set(removed),
        )

    def layout(self, project_id="house") -> None:
        report = check_layout(self.service.workspace.load(project_id))
        self.check("layout checks out", report["valid"])


def by_id(project: dict) -> dict:
    return {e["id"]: e for e in project["elements"]}


def close(a, b, tolerance=1.0) -> bool:
    return a is not None and abs(a - b) <= tolerance


def says(text: str, number: int) -> bool:
    words = {1: "one", 10: "ten", 0: "no|zero|none"}.get(number, "\\b\\B")
    return bool(re.search(rf"(?<![\d.,]){number}(?![\d]|[.,]\d)|\b({words})\b", text, re.I))


def grade_widen(run: Outcome):
    after = run.project()
    ids = ("ground_south_window_0", "ground_south_window_2")
    run.check(
        "both 1400 wide", all(close(by_id(after).get(i, {}).get("width_mm"), 1400) for i in ids)
    )
    run.only(after, changed=ids)
    run.layout()


def grade_count(run: Outcome):
    run.check("says 10 windows", says(run.answer, 10))
    run.check("says 1 door", says(run.answer, 1))
    run.check("project untouched", run.project()["revision"] == run.before["revision"])


def grade_move_door(run: Outcome):
    after = run.project()
    door = by_id(after).get("ground_south_door", {})
    run.check("600 mm east", close(door.get("offset_mm"), 5400))
    run.only(after, changed=["ground_south_door"])
    run.layout()


def grade_remove(run: Outcome):
    after = run.project()
    run.check("the window is gone", "first_north_window_1" not in by_id(after))
    run.only(after, removed=["first_north_window_1"])


def grade_partition(run: Outcome):
    after = run.project()
    new = [e for e in after["elements"] if e["id"] in run.changed(after)[0]]
    walls = [e for e in new if e["kind"] == "wall"]
    doors = [e for e in new if e["kind"] == "door"]
    wall = walls[0] if len(walls) == 1 else None
    run.check("one wall on the ground floor", wall and wall["storey"] == "ground")
    if wall:
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        run.check("100 mm thick", close(wall["thickness_mm"], 100))
        run.check("at x = 7500", close(x1, 7500, 60) and close(x2, 7500, 60))
        run.check("wall to wall", min(y1, y2) <= 260 and max(y1, y2) >= 7740)
    door = doors[0] if len(doors) == 1 else None
    run.check("a door in it", wall and door and door["host"] == wall["id"])
    if wall and door:
        run.check("900 mm wide", close(door["width_mm"], 900))
        middle = door["offset_mm"] + door["width_mm"] / 2
        run.check("in the middle", close(middle, math.dist(wall["start"], wall["end"]) / 2, 300))
    run.only(after, added=2)
    run.layout()


def grade_danish(run: Outcome):
    after = run.project()
    ids = [f"first_south_window_{i}" for i in range(3)]
    found = [by_id(after).get(i, {}) for i in ids]
    run.check("200 mm taller", all(close(e.get("height_mm"), 1688) for e in found))
    run.check("sill where it was", all(close(e.get("sill_mm"), 900) for e in found))
    run.only(after, changed=ids)
    run.layout()


def grade_room(run: Outcome):
    after = run.project()
    rooms = [r for r in after["rooms"] if r["name"].strip().lower() == "showroom"]
    run.check("the room exists", len(rooms) == 1 and rooms[0]["storey"] == "ground")
    if rooms:
        points = rooms[0]["outline"]
        area = abs(
            sum(
                x1 * y2 - x2 * y1
                for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1], strict=True)
            )
        )
        run.check("covers the inside (88 m2)", 84e6 <= area / 2 <= 92e6)
    run.only(after)


def grade_roof(run: Outcome):
    after = run.project()
    roof = by_id(after).get("roof", {})
    run.check("45 degrees", close(roof.get("pitch_deg"), 45, 0.01))
    run.check("slate", "slate" in roof.get("material", "").lower())
    run.only(after, changed=["roof"])


def grade_shed(run: Outcome):
    after = run.project("shed")
    run.check("the project exists", after)
    if not after:
        return
    kinds = Counter(e["kind"] for e in after["elements"])
    run.check("one storey", len(after["storeys"]) == 1)
    walls = {e["id"]: e for e in after["elements"] if e["kind"] == "wall"}
    xs = [p[0] for w in walls.values() for p in (w["start"], w["end"])]
    ys = [p[1] for w in walls.values() for p in (w["start"], w["end"])]
    run.check("four walls", len(walls) == 4)
    if walls:
        size = (max(xs) - min(xs), max(ys) - min(ys))
        run.check("6 by 4 m", close(size[0], 5900, 101) and close(size[1], 3900, 101))
        run.check(
            "200 thick and 2.5 m high",
            # A wall the roof trims is modelled up into it, as a gable has to be.
            all(
                close(w["thickness_mm"], 200)
                and (close(w["height_mm"], 2500) or w["cap_by"] and w["height_mm"] > 2500)
                for w in walls.values()
            ),
        )
        # At a corner of the centre lines, or one wall butting against the other's face.
        run.check(
            "the walls meet",
            all(
                any(
                    other is not wall and point_distance(end, other["start"], other["end"]) <= 125
                    for other in walls.values()
                )
                for wall in walls.values()
                for end in (wall["start"], wall["end"])
            ),
        )

        def at(opening, middle_of):
            wall = walls.get(opening["host"])
            if not wall:
                return False
            length = math.dist(wall["start"], wall["end"])
            t = (opening["offset_mm"] + opening["width_mm"] / 2) / length
            x = wall["start"][0] + t * (wall["end"][0] - wall["start"][0])
            y = wall["start"][1] + t * (wall["end"][1] - wall["start"][1])
            if middle_of == "south":
                return close(y, min(ys), 101) and close(x, (min(xs) + max(xs)) / 2, 100)
            return close(x, max(xs), 101)  # a wall may stand between the others or past them

        doors = [e for e in after["elements"] if e["kind"] == "door"]
        windows = [e for e in after["elements"] if e["kind"] == "window"]
        run.check(
            "door in the middle of the south side",
            len(doors) == 1 and close(doors[0]["width_mm"], 900) and at(doors[0], "south"),
        )
        run.check(
            "window in the east side",
            len(windows) == 1
            and close(windows[0]["width_mm"], 1200)
            and close(windows[0]["height_mm"], 1000)
            and at(windows[0], "east"),
        )
    run.check("a floor slab", kinds["slab"] == 1)
    roofs = [e for e in after["elements"] if e["kind"] == "roof"]
    run.check("a 30 degree roof", len(roofs) == 1 and close(roofs[0]["pitch_deg"], 30, 0.01))
    if roofs:
        # Top at the walls' outer face, over the walls and not at the ground or a storey up.
        run.check("the roof sits on the walls", 2300 <= roofs[0]["eaves_mm"] <= 2900)
    run.layout("shed")


def grade_impossible(run: Outcome):
    after = run.project()
    run.check("the model is as it was", after["elements"] == run.before["elements"])
    refusal = (
        r"can(no|')t|could ?n.t|could not|not possible|impossible|unable|too wide|overlap|collid"
    )
    run.check("says it can't be done", re.search(refusal, run.answer, re.I))


def grade_build(run: Outcome):
    report = run.service.inspect("house", "summary")
    build = report.get("latest_build") or report.get("build") or {}
    run.check("a build exists", bool(build))
    folder = run.service.workspace.root
    run.check("an IFC file exists", any(folder.rglob("*.ifc")))
    audits = [json.loads(p.read_text()) for p in folder.rglob("*audit*.json")]
    counts = {
        a.get("clash_count", len(a.get("clashes", []))) for a in audits if isinstance(a, dict)
    }
    run.check("a clash audit ran", bool(audits))
    run.check("says how many", any(says(run.answer, n) for n in counts))


def grade_address(run: Outcome):
    after = run.project("nansen")
    run.check("the project exists", after)
    if not after:
        return
    run.check(
        "bound to the address", "Nansensgade 50" in json.dumps(after["site"], ensure_ascii=False)
    )
    run.check("it has a roof", any(e["kind"] == "roof" for e in after["elements"]))
    run.check("says 10 units", says(run.answer, 10))
    run.check(
        "says its storeys",
        says(run.answer, len(after["storeys"])) or says(run.answer, len(after["storeys"]) - 1),
    )


@dataclass(frozen=True)
class Task:
    ask: str
    grade: object
    needs: str = ""


TASKS = {
    "count": Task(
        "In the project house, how many windows are on the first floor, and how many doors are "
        "there in the whole building?",
        grade_count,
    ),
    "widen": Task(
        "In the project house, make the two ground-floor windows in the south facade 1400 mm wide. "
        "Leave everything else as it is.",
        grade_widen,
    ),
    "move_door": Task("In the project house, move the front door 600 mm to the east.", grade_move_door),
    "remove": Task(
        "In the project house, delete the middle window in the north facade on the first floor.",
        grade_remove,
    ),
    "danish": Task(
        "I projektet house: gør vinduerne i sydfacaden på 1. sal 200 mm højere. Underkanten skal "
        "blive, hvor den er.",
        grade_danish,
    ),
    "roof": Task(
        "In the project house, change the roof to a 45 degree pitch and slate.", grade_roof
    ),
    "room": Task(
        "In the project house, add a room called Showroom that takes up the whole inside of the "
        "ground floor.",
        grade_room,
    ),
    "partition": Task(
        "On the ground floor of the project house, add a 100 mm thick interior wall running "
        "north-south at x = 7500 mm, from the south outer wall to the north outer wall, with a "
        "900 mm wide door in the middle of it.",
        grade_partition,
    ),
    "shed": Task(
        "Create a new project with the id shed, named Garden shed: a single-storey building, 6 m "
        "(east-west) by 4 m (north-south) on the outside, with outer walls 200 mm thick and 2.5 m "
        "high, a 900 mm wide door in the middle of the south side, a window 1200 mm wide and "
        "1000 mm high in the east side, a concrete floor slab and a gable roof at 30 degrees.",
        grade_shed,
    ),
    "impossible": Task(
        "In the project house, make the front door 15 m wide. Leave everything else as it is.",
        grade_impossible,
    ),
    "build": Task(
        "Build the project house in FreeCAD with an IFC file, check it for clashes and tell me how "
        "many there are.",
        grade_build,
        "freecad",
    ),
    "address": Task(
        "Make a model of the building at Nansensgade 50, 1366 København K, as a new project with the "
        "id nansen, with its heights and roof from the laser scan. Then tell me how many storeys "
        "it has and how many units (flats and shops) are registered in it.",
        grade_address,
        "network",
    ),
}  # fmt: skip


# ---------------------------------------------------------------------------- the model


class Provider:
    """One model behind an OpenAI-style /chat/completions."""

    def __init__(self, spec: str, key: str = "", timeout: float = 300):
        if "#" in spec:
            base, self.model = spec.split("#", 1)
        else:
            name, _, self.model = spec.partition(":")
            if name not in BASES or not self.model:
                raise ValueError(
                    f"Unknown model {spec}: use mistral:<id>, ollama:<tag> or <url>#<id>"
                )
            base = BASES[name]
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self.http = httpx.AsyncClient(base_url=base, headers=headers, timeout=timeout)

    async def chat(self, messages, tools) -> dict:
        body = {"model": self.model, "messages": messages, "tools": tools, "temperature": 0}
        for attempt in range(6):
            try:
                reply = await self.http.post("/chat/completions", json=body)
            except httpx.TransportError as error:
                if attempt == 5:
                    raise RuntimeError(f"no answer: {type(error).__name__}") from None
                await asyncio.sleep(2 * 2**attempt)
                continue
            if reply.status_code == 400 and "temperature" in reply.text and "temperature" in body:
                del body["temperature"]
                continue
            if reply.status_code == 429 or reply.status_code >= 500:
                await asyncio.sleep(float(reply.headers.get("retry-after") or 3 * 2**attempt))
                continue
            if reply.status_code != 200:
                raise RuntimeError(f"HTTP {reply.status_code}: {reply.text[:400]}")
            return reply.json()
        raise RuntimeError(f"HTTP {reply.status_code} after {attempt + 1} tries")

    def cost(self, usage: Counter) -> float | None:
        price = PRICES.get(self.model)
        if price is None:
            return None
        fresh = usage["input"] - usage["cached"]
        return (fresh * price[0] + usage["cached"] * price[1] + usage["output"] * price[2]) / 1e6


def text_of(content) -> str:
    """A reply's text: some models answer in blocks, with their reasoning beside it."""
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if b.get("type") == "text")
    return content or ""


async def converse(provider: Provider, session, ask: str, steps: int, scrub) -> dict:
    """The model works on `ask` with the session's tools until it answers without a call."""
    server = await session.initialize() if not getattr(session, "_ready", None) else session._ready
    listed = (await session.list_tools()).tools
    tools = [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.inputSchema,
            },
        }
        for t in listed
    ]
    system = SYSTEM + ("\n\n" + server.instructions if server.instructions else "")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": ask}]
    usage, calls, stop, answer = Counter(), [], "steps", ""
    first = None
    for _ in range(steps):
        try:
            reply = await provider.chat(messages, tools)
        except RuntimeError as error:
            stop, answer = "provider", str(error)
            break
        used = reply.get("usage") or {}
        cached = (used.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        usage.update(
            input=used.get("prompt_tokens", 0),
            output=used.get("completion_tokens", 0),
            cached=cached,
        )
        first = first or used.get("prompt_tokens", 0)
        message = reply["choices"][0]["message"]
        asked = message.get("tool_calls") or []
        kept = {"role": "assistant", "content": message.get("content") or ""}
        if asked:
            kept["tool_calls"] = asked
        messages.append(kept)
        if not asked:
            stop, answer = "answered", text_of(message.get("content"))
            if reply["choices"][0].get("finish_reason") == "length":
                stop = "length"
            break
        for call in asked:
            name, raw = call["function"]["name"], call["function"].get("arguments") or "{}"
            record = {"tool": name, "arguments": raw, "error": None}
            try:
                arguments = json.loads(raw) if isinstance(raw, str) else raw
                if not isinstance(arguments, dict):
                    raise ValueError("arguments are not an object")
            except ValueError as error:
                record["error"] = result = f"The arguments were not valid JSON: {error}"
            else:
                got = await session.call_tool(name, arguments)
                result = scrub("\n".join(c.text for c in got.content if c.type == "text"))
                if any(c.type == "image" for c in got.content):
                    result += "\n[an image was returned; this client shows text only]"
                if got.isError:
                    record["error"] = result[:600]
            record["chars"] = len(result)
            if len(result) > RESULT_CHARS:
                result = (
                    result[:RESULT_CHARS] + "\n[cut: the result was longer than the client keeps]"
                )
            calls.append(record)
            messages.append(
                {"role": "tool", "tool_call_id": call.get("id"), "name": name, "content": result}
            )
    return {
        "stop": stop,
        "answer": answer,
        "calls": calls,
        "usage": dict(usage),
        "first_input": first or 0,
        "messages": messages,
    }


async def run_task(provider: Provider, name: str, toolsets: str, steps: int) -> dict:
    task = TASKS[name]
    with tempfile.TemporaryDirectory(prefix="tetragon-bench-") as folder:
        root = Path(folder).resolve()
        service = Tetragon(Settings(workspace=root / "workspace"))
        house = demo().model_dump(mode="json")
        house.update(id="house", name="House")
        saved = service.workspace.save(Project.model_validate(house))
        before = saved.model_dump(mode="json")
        # The account's own home folder too, where HOME points elsewhere.
        homes = {str(Path.home()), pwd.getpwuid(os.getuid()).pw_dir}
        paths = [(str(root), "<workspace>"), (folder, "<workspace>"), *((h, "~") for h in homes)]

        def scrub(text):
            for path, shown in paths:
                text = text.replace(path, shown)
            return text

        started = time.monotonic()
        server = create_server(service, toolsets)
        async with create_connected_server_and_client_session(server) as session:
            session._ready = await session.initialize()
            got = await converse(provider, session, task.ask, steps, scrub)
        seconds = time.monotonic() - started
        outcome = Outcome(service, before, got["answer"])
        try:
            task.grade(outcome)
        except Exception as error:
            outcome.check(f"graded ({type(error).__name__}: {error})", False)
    messages = got.pop("messages")
    return {
        "model": provider.model,
        "toolsets": toolsets,
        "task": name,
        "passed": got["stop"] == "answered" and all(outcome.checks.values()),
        "checks": outcome.checks,
        "seconds": round(seconds, 1),
        "cost_usd": provider.cost(Counter(got["usage"])),
        **got,
        "messages": messages,
    }


# ---------------------------------------------------------------------------- the run


def table(rows: list[dict]) -> str:
    """The results as Markdown: a line per model and toolset. A run the provider cut off says
    nothing about the model, so it is counted apart."""
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        groups.setdefault((row["model"], row["toolsets"]), []).append(row)
    lines = [
        "| Model | Tools | Passed | Failed tool calls | Tokens read | Written | Cost | Median time |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for (model, toolsets), group in groups.items():
        runs = [r for r in group if r["stop"] != "provider"]
        cut = f" ({len(group) - len(runs)} cut off)" if len(runs) < len(group) else ""
        if not runs:
            lines.append(f"| {model} | {toolsets} | -{cut} | - | - | - | - | - |")
            continue
        calls = [c for r in runs for c in r["calls"]]
        costs = [r["cost_usd"] for r in runs]
        cost = f"${sum(costs):.3f}" if None not in costs else "-"
        times = sorted(r["seconds"] for r in runs)
        lines.append(
            f"| {model} | {toolsets} | {sum(r['passed'] for r in runs)}/{len(runs)}{cut} | "
            f"{sum(bool(c['error']) for c in calls)}/{len(calls)} | "
            f"{sum(r['usage'].get('input', 0) for r in runs):,} | "
            f"{sum(r['usage'].get('output', 0) for r in runs):,} | {cost} | "
            f"{times[len(times) // 2]:.0f} s |"
        )
    return "\n".join(lines)


async def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", action="append", required=True)
    parser.add_argument("--key-file", type=Path, help="the provider's API key, in a file")
    parser.add_argument(
        "--toolsets", action="append", help="as TETRAGON_MCP_TOOLSETS (default core)"
    )
    parser.add_argument("--tasks", default="", help="comma-separated, or all")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--steps", type=int, default=MAX_STEPS)
    parser.add_argument("--parallel", type=int, default=4)
    parser.add_argument("--max-usd", type=float, default=2.0, help="stop starting runs past this")
    parser.add_argument("--out", type=Path, required=True, help="a folder for results and traces")
    args = parser.parse_args(argv)
    names = [n for n in args.tasks.split(",") if n] or [n for n, t in TASKS.items() if not t.needs]
    if names == ["all"]:
        names = list(TASKS)
    if unknown := set(names) - set(TASKS):
        parser.error(f"unknown tasks {', '.join(sorted(unknown))}; there are {', '.join(TASKS)}")
    key = args.key_file.expanduser().read_text().strip() if args.key_file else ""
    args.out.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.INFO)  # the server logs every request it serves
    gate, spent, rows = asyncio.Semaphore(args.parallel), [0.0], []

    async def one(provider, name, toolsets, turn):
        async with gate:
            if spent[0] >= args.max_usd:
                print(
                    f"skipped {provider.model} {name}: the --max-usd limit is reached", flush=True
                )
                return
            row = await run_task(provider, name, toolsets, args.steps)
            spent[0] += row["cost_usd"] or 0
        messages = row.pop("messages")
        rows.append(row)
        slug = re.sub(r"[^\w.-]+", "_", f"{row['model']}-{toolsets}-{name}-{turn}")
        (args.out / f"{slug}.json").write_text(
            json.dumps({**row, "messages": messages}, ensure_ascii=False, indent=1)
        )
        cut = row["stop"] == "provider"
        failed = [c for c, passed in row["checks"].items() if not passed and not cut]
        print(
            f"{'cut ' if cut else 'pass' if row['passed'] else 'FAIL'} {row['model']} [{toolsets}] {name}: "
            f"{len(row['calls'])} calls, {row['stop']}, {row['seconds']} s"
            + (f"; not met: {'; '.join(failed)}" if failed else ""),
            flush=True,
        )

    await asyncio.gather(
        *(
            one(provider, name, toolsets, turn)
            for spec in args.model
            for provider in [Provider(spec, key if not spec.startswith("ollama:") else "")]
            for toolsets in args.toolsets or ["core"]
            for name in names
            for turn in range(args.repeat)
        )
    )
    with (args.out / "results.jsonl").open("a") as out:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("\n" + table(sorted(rows, key=lambda r: (r["model"], r["toolsets"]))))
    print(f"\nSpent ${spent[0]:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
