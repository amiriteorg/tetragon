"""One command from a Danish address to a proposal package (the MCP audit's P3;
docs/quality-and-speed.md, "Any agent gets the same quality" 4). It runs the route
docs/agents.md describes, stage by stage, as a background job (tetragon.jobs, kind
"address_to_package"):

1. outline: the building from its GeoDanmark outline, BBR and the height model
   (create_project_from_outline with heights);
2. site_reference: the orthophoto ground and the neighbours (prepare_site_reference);
3. build: FreeCAD, with a mesh for rendering;
4. audit: the clash scan;
5. renders: one render per look at preview quality, each read against its look's gates,
   guardrails refusing settings past photographic ranges; a failed render is recorded and the
   run goes on;
6. package: the drawing set, IFC, schedules and manifest, zipped.

Every stage records its time and what it found, and the result says what is estimated (the
outline's and the heights' warnings): an agent's work is reading it, checking the model
against the photos (docs/agents.md) and refining, not re-running the route by hand. A stage
that fails ends the run; the project keeps what was done, and `continue_existing` runs the
rest on it.
"""

from __future__ import annotations

import time

STAGES = ("outline", "site_reference", "build", "audit", "renders", "package")
LOOK_SHOTS = {"aerial-oblique": "aerial_oblique"}  # every other look: a street-eye shot
# An aerial sees past the default ground (55 m round the building) to the pale studio ground:
# with an aerial look and no radius given, the site reference reaches this far (its ground
# coarser near the building: docs/rendering.md, A wider ground).
AERIAL_RADIUS_M = 300.0


def address_to_package(service, dar_id, project_id, *, name=None, storeys=None,
                       looks=("summer-day", "aerial-oblique"), context_radius_m=None,
                       continue_existing=False, progress=None):  # fmt: skip
    """Run the route from the address `dar_id` to a package of project `project_id`, naming
    each stage to `progress` as it starts. Returns {project_id, stages: [{stage, seconds}],
    estimated, build_id, clash_count, renders, package}."""
    from tetragon.render_tools import render_with_preset

    progress = progress or (lambda message: None)
    result = {"project_id": project_id, "dar_id": dar_id, "stages": [], "estimated": []}

    def stage(key, message, call):
        progress(message)
        started = time.monotonic()
        value = call()
        result["stages"].append({"stage": key, "seconds": round(time.monotonic() - started, 1)})
        return value

    exists = project_id in {p["id"] for p in service.workspace.list()}
    if exists and not continue_existing:
        raise ValueError(f"There is already a project {project_id}: choose another id, or pass "
                         "continue_existing=true to run the rest of the route on it")  # fmt: skip
    if not exists:
        outline = stage("outline", "Fetching the outline, registers and heights",
                        lambda: service.outline_project(dar_id, project_id, name or project_id,
                                                        storeys, heights=True))  # fmt: skip
        result["estimated"] = [*outline.get("warnings", []),
                               *(outline.get("heights") or {}).get("warnings", [])]  # fmt: skip
        result["roof"] = outline.get("roof")
    if context_radius_m is None and any(look in LOOK_SHOTS for look in looks):
        context_radius_m = AERIAL_RADIUS_M
    result["context_radius_m"] = context_radius_m
    stage("site_reference", "Preparing the site reference",
          lambda: service.prepare_site_reference(project_id, context_radius_m=context_radius_m))  # fmt: skip
    built = stage("build", "Building in FreeCAD",
                  lambda: service.build(project_id, ["fcstd", "mesh"]))  # fmt: skip
    result["build_id"] = built["build_id"]
    audit = stage("audit", "Auditing clashes",
                  lambda: service.audit_build(project_id, build_id=built["build_id"]))  # fmt: skip
    result["clash_count"] = audit.get("clash_count")

    def renders():
        done = []
        for look in looks:
            shot = LOOK_SHOTS.get(look, "street_eye")
            try:
                rendered = render_with_preset(
                    service.workspace, project_id, built["build_id"], look=look, shot=shot,
                    quality="preview", site_reference=True,
                    overrides={"guardrails": "refuse", "keep_scene": False}, gates="report",
                )  # fmt: skip
            except Exception as exc:  # recorded: the package goes on without it
                from tetragon.errors import describe

                roots = (service.workspace.root, service.settings.workspace)
                done.append(
                    {"look": look, "shot": shot, "error": describe(exc, roots)["message"][:300]}
                )
                continue
            gates = rendered.get("look_gates") or {}
            done.append({"look": look, "shot": shot, "image": rendered.get("image"),
                         "gates_passed": gates.get("passed"), "failed": gates.get("failed", []),
                         "warnings": (rendered.get("look") or {}).get("warnings", [])})  # fmt: skip
        return done

    result["renders"] = stage("renders", "Rendering", renders)
    package = stage("package", "Packaging", lambda: service.package(project_id, sheets=True))
    result["package"] = {k: package.get(k) for k in ("zip", "build_id", "clash_count", "warnings")}
    result["package"]["files"] = len(package.get("files", []))
    return result
