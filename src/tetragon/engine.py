"""Isolated FreeCAD builds. Publish a build directory only after all requested exports succeed."""

import json
import os
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from tetragon.config import Settings
from tetragon.models import Project
from tetragon.storage import Workspace, atomic_json, contained


class FreeCADError(RuntimeError):
    pass


def build(
    settings: Settings,
    workspace: Workspace,
    project: Project,
    formats: list[str] | None = None,
    design: dict | None = None,
    progress=None,
) -> dict:
    """Build the project in FreeCAD and publish it. `progress(message)`, if given, hears each
    stage as it starts."""
    from tetragon import design_options, phasing
    from tetragon.layout import check_layout

    progress = progress or (lambda message: None)
    progress("Checking the model")

    # A build makes one design: the main model and each option set's primary option, or the
    # options `design` ({set id: option id}) chooses.
    data = project.model_dump(mode="json")
    # A design naming sets the project hasn't got is refused (design_options.chosen).
    chosen = design_options.chosen(data, design) if data.get("option_sets") or design else None
    project = Project.model_validate(design_options.state(data, design))

    # Each phase's building is checked on its own (tetragon.phasing): a new wall may stand
    # where a demolished one stood.
    data = project.model_dump(mode="json")
    for phase in ("new", "existing") if phasing.phased(data) else (None,):
        checked = (
            project
            if phase is None
            else Project.model_validate(dict(phasing.state(data, phase), drawings=[], sheets=[]))
        )
        issues = check_layout(checked)
        if phase != "existing":
            layout = issues
        if not issues["valid"]:
            raise ValueError(
                ("The building as it stood: " if phase == "existing" else "")
                + "Interior layout errors: "
                + "; ".join(
                    f"{i['element']}: {i['code']}"
                    for i in issues["issues"]
                    if i["severity"] == "error"
                )
            )
    formats = formats if formats is not None else ["fcstd", "step", "svg"]
    if not set(formats) <= {"fcstd", "step", "ifc", "svg", "pdf", "dxf", "mesh"}:
        raise ValueError("Supported exports: fcstd, step, ifc, svg, pdf, dxf, mesh")
    if not project.elements:
        raise ValueError("Add building elements before building")
    timeout = settings.build_timeout_s
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 60 <= timeout <= 3600:
        raise ValueError("Build timeout must be a whole number of seconds from 60 to 3600")
    executable = settings.find_freecad()
    if not executable:
        raise FreeCADError(
            "FreeCAD runtime missing. Set TETRAGON_FREECAD_PYTHON to FreeCAD's bundled Python (see README)."
        )
    directory = workspace.project_dir(project.id)
    builds = contained(workspace.root, directory / "builds")
    builds.mkdir(parents=True, exist_ok=True)
    build_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]
    with tempfile.TemporaryDirectory(
        prefix=".building-", dir=builds, ignore_cleanup_errors=True
    ) as stage:
        stage = Path(stage)
        request, result = stage / "request.json", stage / "result.json"
        from tetragon.source_overlays import stage_sources

        payload = project.model_dump(mode="json")
        payload["_source_images"] = stage_sources(workspace, project)
        atomic_json(request, {"project": payload, "formats": formats})
        # Only an audited worker runs. No shell, expressions, URLs or user supplied Python.
        # Do not pass API keys or unrelated process environment to FreeCAD.
        from tetragon.subtasks import freecad_environment

        env = freecad_environment(os.environ)
        progress("Building in FreeCAD")
        try:
            process = subprocess.run(
                [str(executable), "-m", "tetragon.worker", str(request), str(result)],
                env=env,
                cwd=stage,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise FreeCADError(
                f"FreeCAD build exceeded {timeout} seconds; no build published"
            ) from None
        except OSError:
            raise FreeCADError(
                "Cannot launch configured FreeCAD Python; no build published"
            ) from None
        if not result.exists():
            raise FreeCADError(
                f"FreeCAD worker exited {process.returncode} without a result; verify the configured runtime"
            )
        outcome = json.loads(result.read_text())
        if process.returncode or not outcome["ok"]:
            raise FreeCADError(outcome.get("error", "FreeCAD worker failed"))
        progress("Publishing the build")
        report = outcome["report"]
        report["layout"] = layout
        for name in report["exports"]:
            path = contained(stage, stage / name)
            if not path.is_file() or path.stat().st_size == 0:
                raise FreeCADError(f"Missing or empty export: {name}")
        drawn = report.get("warnings", [])  # the drawings' own (an uncut plan's)
        report.update({"build_id": build_id, "warnings": [*project.quality_notes(), *drawn]})
        if chosen is not None:  # the design built: {set id: option id}
            report["design"] = chosen
        atomic_json(stage / "report.json", report)
        atomic_json(stage / "project.json", project.model_dump(mode="json"))
        request.unlink()
        result.unlink()
        final = contained(workspace.root, builds / build_id)
        stage.rename(final)
    # Last-successful pointer is protected from concurrent model edits. Build always records revision.
    with workspace.lock(project.id):
        current = workspace.load(project.id)
        report["is_current_revision"] = current.revision == project.revision
        if report["is_current_revision"]:
            atomic_json(
                contained(workspace.root, directory / "latest-build.json"),
                {"build_id": build_id, "revision": project.revision},
            )
    return {
        **report,
        "directory": str(final),
        "exports": [str(final / name) for name in report["exports"]],
    }
