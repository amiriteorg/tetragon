"""One command from an address to a package (tetragon.pipeline; the MCP audit's P3): the
route's stages in order, each timed; what is estimated; a failed render recorded while the run
goes on; a failed stage ending it; the job kind and the MCP tool. FreeCAD, Blender and the
Danish registers are stood in."""

import json
import time

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from tetragon.jobs import Jobs
from tetragon.models import Project
from tetragon.pipeline import address_to_package


@pytest.fixture
def service(tmp_path, monkeypatch):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    calls = []

    def outline(dar_id, project_id, name, storeys=None, heights=False):
        calls.append(("outline", dar_id, project_id, name, heights))
        service.workspace.save(Project.model_validate({"id": project_id, "name": name}))
        return {"warnings": ["corners cut"], "heights": {"warnings": ["eave estimated"]},
                "roof": {"roof_type": "hip"}}  # fmt: skip

    def site(project_id, context_radius_m=None):
        calls.append(("site_reference", project_id, context_radius_m))
        return {}

    def build(project_id, formats=None, design=None, progress=None):
        calls.append(("build", project_id, tuple(formats)))
        return {"build_id": "b1"}

    def audit(project_id, build_id=None, **kwargs):
        calls.append(("audit", build_id))
        return {"clash_count": 0}

    def package(project_id, sheets=True, **kwargs):
        calls.append(("package", sheets))
        return {"zip": "/ws/p/package.zip", "build_id": "b2", "clash_count": 0,
                "warnings": ["estimated"], "files": ["a", "b", "c"]}  # fmt: skip

    def render(workspace, project_id, build_id, look, shot, quality, site_reference,
               overrides, gates):  # fmt: skip
        calls.append(("render", look, shot, quality, overrides["guardrails"]))
        if look == "blue-hour":
            raise ValueError("Look blue-hour solves the sun for the site's place")
        return {"image": f"/ws/{look}.png", "look_gates": {"passed": look == "summer-day",
                "failed": [] if look == "summer-day" else ["pale"]}, "look": {"warnings": []}}  # fmt: skip

    for name, stub in (("outline_project", outline), ("prepare_site_reference", site),
                       ("build", build), ("audit_build", audit), ("package", package)):  # fmt: skip
        monkeypatch.setattr(service, name, stub)
    monkeypatch.setattr("tetragon.render_tools.render_with_preset", render)
    service.calls = calls
    return service


def test_the_route_runs_its_stages_in_order_and_says_what_is_estimated(service):
    heard = []
    result = address_to_package(service, "dar-1", "home", name="Home",
                                looks=("summer-day", "blue-hour", "aerial-oblique"),
                                context_radius_m=150, progress=heard.append)  # fmt: skip
    assert [s["stage"] for s in result["stages"]] == [
        "outline", "site_reference", "build", "audit", "renders", "package"]  # fmt: skip
    assert heard[0] == "Fetching the outline, registers and heights" and heard[-1] == "Packaging"
    assert service.calls[0] == ("outline", "dar-1", "home", "Home", True)
    assert ("site_reference", "home", 150) in service.calls  # as given
    assert ("build", "home", ("fcstd", "mesh")) in service.calls
    assert result["estimated"] == ["corners cut", "eave estimated"]
    assert result["build_id"] == "b1" and result["clash_count"] == 0
    # Each look rendered, aerial-oblique from above, guardrails refusing; blue hour's failure
    # recorded, and the package still made.
    renders = {r["look"]: r for r in result["renders"]}
    assert renders["summer-day"]["shot"] == "street_eye" and renders["summer-day"]["gates_passed"]
    assert renders["aerial-oblique"]["shot"] == "aerial_oblique"
    assert renders["aerial-oblique"]["failed"] == ["pale"]
    assert "solves the sun" in renders["blue-hour"]["error"]
    assert all(c[4] == "refuse" for c in service.calls if c[0] == "render")
    assert result["package"] == {"zip": "/ws/p/package.zip", "build_id": "b2",
                                 "clash_count": 0, "warnings": ["estimated"], "files": 3}  # fmt: skip


def test_an_existing_project_is_refused_unless_the_rest_of_the_route_is_asked_for(service):
    service.workspace.save(Project.model_validate({"id": "home", "name": "Home"}))
    with pytest.raises(ValueError, match="already a project home"):
        address_to_package(service, "dar-1", "home")
    result = address_to_package(service, "dar-1", "home", continue_existing=True, looks=())
    assert [s["stage"] for s in result["stages"]][0] == "site_reference"
    # No aerial: the default ground. With one and no radius: 300 m, past the frame's edges.
    assert ("site_reference", "home", None) in service.calls and result["context_radius_m"] is None
    aerial = address_to_package(service, "dar-1", "home", continue_existing=True,
                                looks=("aerial-oblique",))  # fmt: skip
    assert aerial["context_radius_m"] == 300 and ("site_reference", "home", 300) in service.calls
    assert not any(c[0] == "outline" for c in service.calls)


def test_a_failed_stage_ends_the_run(service, monkeypatch):
    def broken(project_id, formats=None, design=None, progress=None):
        raise RuntimeError("FreeCAD worker failed")

    monkeypatch.setattr(service, "build", broken)
    with pytest.raises(RuntimeError, match="FreeCAD worker failed"):
        address_to_package(service, "dar-1", "home")
    assert not any(c[0] in ("audit", "package") for c in service.calls)
    assert "home" in {p["id"] for p in service.workspace.list()}  # kept as far as it got


def waited(jobs, job_id, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        record = jobs.get(job_id)
        if record["status"] not in ("queued", "running"):
            return record
        time.sleep(0.02)
    raise AssertionError(jobs.get(job_id))


def test_the_job_makes_its_project_and_checks_its_arguments(service):
    jobs = Jobs(service)
    done = waited(jobs, jobs.start("address_to_package", "home", {"dar_id": "dar-1",
                                                                  "looks": []})["job_id"])  # fmt: skip
    assert done["status"] == "done", done
    assert done["stages"][0] == "Fetching the outline, registers and heights"
    assert done["result"]["package"]["files"] == 3
    with pytest.raises(ValueError, match="Arguments for a address_to_package job"):
        jobs.start("address_to_package", "other", {"dar": "x"})
    with pytest.raises(ValueError, match="isn't a project id"):
        jobs.start("address_to_package", "../x", {"dar_id": "dar-1"})


async def test_the_mcp_tool_starts_it(service):
    from tetragon.server import create_server

    server = create_server(service)
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        started = await client.call_tool("run_address_to_package",
                                         {"dar_id": "dar-1", "project_id": "home",
                                          "looks": ["summer-day"]})  # fmt: skip
        assert not started.isError, started.content
        job = json.loads(started.content[0].text)
        assert job["kind"] == "address_to_package" and job["arguments"]["looks"] == ["summer-day"]
        for _ in range(200):
            got = json.loads((await client.call_tool("get_job", {"job_id": job["job_id"]}))
                             .content[0].text)  # fmt: skip
            if got["status"] not in ("queued", "running"):
                break
            time.sleep(0.02)
    assert got["status"] == "done", got
    assert [r["look"] for r in got["result"]["renders"]] == ["summer-day"]
