"""Background jobs (the MCP audit's C4): a long build, audit, render, package or site reference
started now and read later, so an agent keeps working, or starts several, while FreeCAD and
Blender run. The synchronous tools stay as they are.

Each job is a JSON record under <workspace>/.jobs/, written atomically at every change: its
kind, project and arguments, its status (queued, running, done, failed, cancelled, or
interrupted when the server stopped while it ran), the stages it has named, its times, and its
result or its error ({code, message, hint, details}, as a failed tool call carries). Jobs run
in the server process, MAX_RUNNING at a time; the rest wait their turn.

Cancelling is cooperative: a queued job never starts, and a running one stops when it names
its next stage. A FreeCAD or Blender run already under way finishes first."""

import functools
import inspect
import json
import re
import threading
import time
import uuid
from datetime import UTC, datetime

from tetragon.storage import atomic_json, contained

KINDS = (
    "build",
    "audit",
    "render",
    "render_preset",
    "package",
    "site_reference",
    "address_to_package",
)
# Kinds that make their project: it needn't exist when they start (a valid id is enough).
MAKES_PROJECT = ("address_to_package",)
PROJECT_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
MAX_RUNNING = 2
FINISHED = ("done", "failed", "cancelled", "interrupted")
JOB_ID = re.compile(r"^\d{8}T\d{6}-[0-9a-f]{8}$")


class JobCancelled(Exception):
    """Raised at a stage of a job whose cancelling was asked for."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Jobs:
    def __init__(self, service, max_running: int = MAX_RUNNING):
        self.service = service
        self.root = service.workspace.root / ".jobs"
        self.slots = threading.BoundedSemaphore(max_running)
        self.lock = threading.Lock()
        self.live: dict[str, threading.Event] = {}  # this server's unfinished jobs: cancel flags

    def runner(self, kind):
        """The service call a kind runs, and whether it names its stages (takes progress=)."""
        from tetragon.render_tools import render_with_preset

        service = self.service

        def address_to_package(project_id, dar_id, name=None, storeys=None,
                               looks=("summer-day", "aerial-oblique"), context_radius_m=None,
                               continue_existing=False, progress=None):  # fmt: skip
            from tetragon.pipeline import address_to_package as run

            return run(service, dar_id, project_id, name=name, storeys=storeys, looks=looks,
                       context_radius_m=context_radius_m,
                       continue_existing=continue_existing, progress=progress)  # fmt: skip

        return {
            "address_to_package": (address_to_package, True),
            "build": (service.build, True),
            "audit": (service.audit_build, False),
            "render": (service.render, True),
            "render_preset": (functools.partial(render_with_preset, service.workspace), True),
            "package": (service.package, True),
            "site_reference": (service.prepare_site_reference, False),
        }[kind]

    def path(self, job_id: str):
        if not isinstance(job_id, str) or not JOB_ID.match(job_id):
            raise ValueError(f"Unknown job {job_id!r}")
        return contained(self.service.workspace.root, self.root / f"{job_id}.json")

    def read(self, job_id: str) -> dict:
        path = self.path(job_id)
        if not path.is_file():
            raise ValueError(f"Unknown job {job_id!r}")
        return json.loads(path.read_text())

    def update(self, job_id: str, **changes) -> dict:
        with self.lock:
            record = {**self.read(job_id), **changes}
            atomic_json(self.path(job_id), record)
            return record

    def start(self, kind: str, project_id: str, arguments: dict | None = None) -> dict:
        """Check the job (its kind, project and arguments, as the tool would take them) and
        queue it. Returns its record, without waiting for it."""
        if kind not in KINDS:
            raise ValueError(f"Unknown job kind {kind!r}; one of {', '.join(KINDS)}")
        if kind in MAKES_PROJECT:
            if not isinstance(project_id, str) or not PROJECT_ID.match(project_id):
                raise ValueError(f"{project_id!r} isn't a project id")
        else:
            self.service.workspace.load(project_id)  # an unknown project is refused now
        arguments = dict(arguments or {})
        call, staged = self.runner(kind)
        reserved = {"project_id", "progress"} & set(arguments)
        if reserved:
            raise ValueError(f"arguments can't set {', '.join(sorted(reserved))}")
        try:
            inspect.signature(call).bind(project_id, **arguments)
        except TypeError as error:
            raise ValueError(f"Arguments for a {kind} job: {error}") from None
        job_id = f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
        record = {
            "job_id": job_id,
            "kind": kind,
            "project_id": project_id,
            "arguments": arguments,
            "status": "queued",
            "stage": None,
            "stages": [],
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "elapsed_s": None,
            "cancel_requested": False,
            "result": None,
            "error": None,
        }
        cancel = threading.Event()
        with self.lock:
            self.live[job_id] = cancel  # before the record, so it never reads as interrupted
            self.root.mkdir(parents=True, exist_ok=True)
            atomic_json(self.path(job_id), record)
        threading.Thread(
            target=self._run,
            args=(job_id, call, staged, project_id, arguments, cancel),
            name=f"tetragon-job-{job_id}",
            daemon=True,
        ).start()
        return record

    def _run(self, job_id, call, staged, project_id, arguments, cancel):
        try:
            while not self.slots.acquire(timeout=0.1):  # wait for a turn, or a cancel
                if cancel.is_set():
                    self.update(job_id, status="cancelled", finished_at=_now())
                    return
            try:
                self._work(job_id, call, staged, project_id, arguments, cancel)
            finally:
                self.slots.release()
        finally:
            with self.lock:
                self.live.pop(job_id, None)

    def _work(self, job_id, call, staged, project_id, arguments, cancel):
        from tetragon.errors import describe

        if cancel.is_set():
            self.update(job_id, status="cancelled", finished_at=_now())
            return
        started = time.monotonic()
        self.update(job_id, status="running", started_at=_now())

        def progress(message):
            if cancel.is_set():
                raise JobCancelled
            with self.lock:
                record = self.read(job_id)
                record.update(stage=message, stages=[*record["stages"], message])
                atomic_json(self.path(job_id), record)

        def finish(**changes):
            elapsed = round(time.monotonic() - started, 1)
            self.update(job_id, finished_at=_now(), elapsed_s=elapsed, **changes)

        kwargs = dict(arguments)
        if staged:
            kwargs["progress"] = progress
        try:
            result = call(project_id, **kwargs)
        except JobCancelled:
            finish(status="cancelled")
        except Exception as error:  # the job's failure, kept for get_job
            roots = (self.service.workspace.root, self.service.settings.workspace)
            finish(status="failed", error=describe(error, roots))
        else:
            # Finished before a late cancel took effect: the result stands.
            finish(status="done", result=json.loads(json.dumps(result, default=str)))

    def get(self, job_id: str) -> dict:
        """A job's record. One left queued or running by a server that has since stopped reads
        as interrupted (its file is left as it was)."""
        record = self.read(job_id)
        with self.lock:
            is_live = job_id in self.live
        if record["status"] not in FINISHED and not is_live:
            # It may have finished between the read and the check: a job's final record is
            # written before it leaves `live`, so a second read has it.
            record = self.read(job_id)
            if record["status"] not in FINISHED:
                record["status"] = "interrupted"
        return record

    def cancel(self, job_id: str) -> dict:
        """Ask a job to stop: a queued one never starts, a running one stops at its next
        stage. A finished job is returned as it is."""
        with self.lock:
            record = self.read(job_id)
            if record["status"] not in FINISHED and job_id not in self.live:
                record["status"] = "interrupted"
            if record["status"] in FINISHED:
                return record
            flag = self.live.get(job_id)
            if flag is not None:
                flag.set()
            record = {**record, "cancel_requested": True}
            atomic_json(self.path(job_id), record)
            return record

    def list(self, project_id: str | None = None, limit: int = 20) -> dict:
        """Jobs newest first, without their results; project_id for one project's."""
        if not 1 <= limit <= 200:
            raise ValueError("limit must be 1-200")
        paths = (
            sorted(
                (p for p in self.root.glob("*.json") if JOB_ID.fullmatch(p.stem)),
                reverse=True,
            )
            if self.root.is_dir()
            else []
        )
        if project_id is None:
            shown = [
                {k: v for k, v in self.get(path.stem).items() if k not in ("result", "arguments")}
                for path in paths[:limit]
            ]
            return {"total": len(paths), "jobs": shown}
        jobs = []
        for path in paths:
            record = self.get(path.stem)
            if record["project_id"] == project_id:
                jobs.append({k: v for k, v in record.items() if k not in ("result", "arguments")})
        return {"total": len(jobs), "jobs": jobs[:limit]}
