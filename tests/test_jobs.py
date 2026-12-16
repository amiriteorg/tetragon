"""Background jobs (the MCP audit's C4): a long call started now and read later, its stages,
result or error kept under the workspace's .jobs; cancelled cooperatively; at most a few at a
time. Stand-ins replace FreeCAD and Blender."""

import asyncio
import json
import os
import stat
import sys
import threading
import time

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tetragon.jobs import Jobs
from tetragon.models import Project


@pytest.fixture
def service(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(Project.model_validate({"id": "p", "name": "P"}))
    return service


def waited(jobs, job_id, *statuses, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        record = jobs.get(job_id)
        if record["status"] in statuses:
            return record
        time.sleep(0.02)
    raise AssertionError(f"{job_id} still {jobs.get(job_id)['status']}")


def test_a_job_runs_in_the_background_and_keeps_its_stages_and_result(service, monkeypatch):
    go = threading.Event()

    def build(project_id, formats=None, design=None, progress=None):
        progress("Checking the model")
        go.wait(5)
        progress("Building in FreeCAD")
        return {"build_id": "b1", "formats": formats, "project_id": project_id}

    monkeypatch.setattr(service, "build", build)
    jobs = Jobs(service)
    record = jobs.start("build", "p", {"formats": ["fcstd"]})
    assert record["status"] == "queued" and record["result"] is None
    running = waited(jobs, record["job_id"], "running")
    assert running["started_at"] and running["finished_at"] is None
    go.set()
    done = waited(jobs, record["job_id"], "done")
    assert done["result"] == {"build_id": "b1", "formats": ["fcstd"], "project_id": "p"}
    assert done["stages"] == ["Checking the model", "Building in FreeCAD"]
    assert done["stage"] == "Building in FreeCAD" and done["elapsed_s"] >= 0
    # Kept on disk: a later server reads it.
    saved = json.loads((service.workspace.root / ".jobs" / f"{record['job_id']}.json").read_text())
    assert saved == done and Jobs(service).get(record["job_id"]) == done


def test_a_failed_job_keeps_its_error_as_a_tool_would_give_it(service, monkeypatch):
    def build(project_id, formats=None, design=None, progress=None):
        raise ValueError(f"Wall w has no storey (in {service.workspace.root})")

    monkeypatch.setattr(service, "build", build)
    jobs = Jobs(service)
    failed = waited(jobs, jobs.start("build", "p")["job_id"], "failed")
    assert failed["error"]["code"] and "Wall w has no storey" in failed["error"]["message"]
    assert str(service.workspace.root) not in json.dumps(failed["error"])  # no workspace paths
    assert failed["result"] is None


def test_bad_jobs_are_refused_before_they_start(service):
    jobs = Jobs(service)
    with pytest.raises(ValueError, match="Unknown job kind 'bake'"):
        jobs.start("bake", "p")
    with pytest.raises(Exception, match="nope"):
        jobs.start("build", "nope")
    with pytest.raises(ValueError, match="Arguments for a build job: .*formatz"):
        jobs.start("build", "p", {"formatz": ["fcstd"]})
    with pytest.raises(ValueError, match="Arguments for a render job"):
        jobs.start("render", "p")  # no build_id
    with pytest.raises(ValueError, match="can't set progress"):
        jobs.start("build", "p", {"progress": 1})
    for job_id in ("../../p/project", "20261211T000000-zzzzzzzz", "x"):
        with pytest.raises(ValueError, match="Unknown job"):
            jobs.get(job_id)
    assert jobs.list() == {"total": 0, "jobs": []}


def test_cancelling_stops_a_queued_job_at_once_and_a_running_one_at_its_next_stage(
    service, monkeypatch
):
    go, stages = threading.Event(), []

    def build(project_id, formats=None, design=None, progress=None):
        progress("Checking the model")
        go.wait(5)
        progress("Building in FreeCAD")  # cancelled here
        stages.append("built")
        return {"build_id": "never"}

    monkeypatch.setattr(service, "build", build)
    jobs = Jobs(service, max_running=1)
    first = jobs.start("build", "p")["job_id"]
    waited(jobs, first, "running")
    second = jobs.start("build", "p")["job_id"]  # waits for the one slot
    assert jobs.cancel(second)["cancel_requested"]
    assert waited(jobs, second, "cancelled")["started_at"] is None
    assert jobs.get(first)["status"] == "running"
    asked = jobs.cancel(first)
    assert asked["status"] == "running" and asked["cancel_requested"]
    go.set()
    cancelled = waited(jobs, first, "cancelled")
    assert cancelled["stages"] == ["Checking the model"] and stages == []
    assert jobs.cancel(first) == cancelled  # finished: unchanged


def test_jobs_run_a_few_at_a_time_and_list_newest_first(service, monkeypatch):
    running, most, lock, go = [0], [0], threading.Lock(), threading.Event()

    def build(project_id, formats=None, design=None, progress=None):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        go.wait(5)
        with lock:
            running[0] -= 1
        return {}

    monkeypatch.setattr(service, "build", build)
    service.workspace.save(Project.model_validate({"id": "q", "name": "Q"}))
    jobs = Jobs(service, max_running=2)
    started = [jobs.start("build", "p" if i % 2 else "q")["job_id"] for i in range(5)]
    time.sleep(0.3)
    assert most[0] == 2
    go.set()
    for job_id in started:
        waited(jobs, job_id, "done")
    listed = jobs.list()
    assert listed["total"] == 5 and "result" not in listed["jobs"][0]
    assert [j["job_id"] for j in listed["jobs"]] == sorted(started, reverse=True)
    assert jobs.list("p")["total"] == 2 and jobs.list(limit=1)["total"] == 5
    assert len(jobs.list(limit=1)["jobs"]) == 1


def test_a_job_left_running_by_a_stopped_server_reads_as_interrupted(service, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(service, "build", lambda project_id, **k: go.wait(5) and {})
    first = Jobs(service)
    job_id = first.start("build", "p")["job_id"]
    waited(first, job_id, "running")
    assert Jobs(service).get(job_id)["status"] == "interrupted"  # another server's view
    go.set()
    assert waited(first, job_id, "done")["status"] == "done"


# A stand-in FreeCAD worker (as tests/test_mcp_progress.py).
FAKE_FREECAD = """#!/bin/sh
/bin/sleep 1
printf 'x' > building.FCStd
printf '{"ok": true, "report": {"exports": ["building.FCStd"], "project_revision": 1}}' > "$4"
"""


async def test_a_build_job_over_mcp(tmp_path):
    freecad = tmp_path / "fake-freecad"
    freecad.write_text(FAKE_FREECAD)
    freecad.chmod(freecad.stat().st_mode | stat.S_IXUSR)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "tetragon.server"],
        env={**os.environ, "TETRAGON_WORKSPACE": str(tmp_path / "ws"),
             "TETRAGON_FREECAD_PYTHON": str(freecad)},
    )  # fmt: skip

    def payload(result):
        assert not result.isError, result.content
        return json.loads(result.content[0].text)

    async with stdio_client(params) as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        await mcp.call_tool("create_project", {"project_id": "p", "name": "P"})
        await mcp.call_tool("apply_building_changes", {
            "project_id": "p", "expected_revision": 0,
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [{"id": "w", "kind": "wall", "storey": "g", "start": [0, 0],
                          "end": [5000, 0], "height_mm": 3000, "thickness_mm": 300}],
            "response": "summary"})  # fmt: skip
        started = time.monotonic()
        job = payload(await mcp.call_tool("start_job", {
            "kind": "build", "project_id": "p", "arguments": {"formats": ["fcstd"]}}))  # fmt: skip
        assert time.monotonic() - started < 1  # back before FreeCAD is
        while (record := payload(await mcp.call_tool("get_job", {"job_id": job["job_id"]})))[
            "status"
        ] in ("queued", "running"):
            await asyncio.sleep(0.1)
        listed = payload(await mcp.call_tool("list_jobs", {"project_id": "p"}))
        refused = await mcp.call_tool("start_job", {"kind": "render", "project_id": "p"})
    assert record["status"] == "done", record
    assert record["result"]["exports"][0].endswith("building.FCStd")
    assert record["stages"][0] == "Checking the model"
    assert listed["total"] == 1 and listed["jobs"][0]["status"] == "done"
    assert refused.isError and "build_id" in refused.content[0].text


def test_a_job_finishing_as_it_is_read_reads_done_not_interrupted(service, monkeypatch):
    """get() read a running record, then found the job gone from `live`: it had finished in
    between, and the poll said "interrupted". About one run in ten of
    test_pipeline's job test failed so. Now the record is read again before a job is called
    interrupted; a job left running by a server that stopped still is."""
    jobs = Jobs(service)
    running = {"job_id": "j1", "kind": "build", "status": "running", "stages": []}
    done = {**running, "status": "done"}
    reads = iter([running, done])  # the first read races the job's last write
    monkeypatch.setattr(jobs, "read", lambda job_id: dict(next(reads)))
    assert jobs.get("j1")["status"] == "done"
    monkeypatch.setattr(jobs, "read", lambda job_id: dict(running))  # nobody will finish it
    assert jobs.get("j1")["status"] == "interrupted"
