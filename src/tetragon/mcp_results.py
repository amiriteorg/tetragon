"""Typed results for the MCP server's core tools (the MCP audit's C1). A tool annotated with
one of these advertises an outputSchema and returns its result as structuredContent too; the
text content is unchanged. Each names only the fields its tool always returns, and allows the
rest, so the structured content is the whole result. The SDK validates every result against
the schema: a field named here that a tool stops returning becomes an error, which the tests
catch."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class Result(BaseModel):
    model_config = ConfigDict(extra="allow")


class StatusResult(Result):
    """tetragon_status: freecad_python and blender are null where they aren't found."""

    workspace: str
    freecad_python: str | None
    blender: str | None
    providers: dict[str, Any]
    warnings: list[Any]


class InspectResult(Result):
    """inspect_project: detail "full" adds the project, "summary" its counts and ids."""

    warnings: list[Any]
    layout: dict[str, Any]
    build: dict[str, Any] | None


class ElementsPage(Result):
    """get_elements."""

    project_id: str
    revision: int
    total: int
    elements: list[dict[str, Any]]
    next_cursor: str | None
    missing: list[str]


class SchedulesResult(Result):
    """list_schedules."""

    project_id: str
    revision: int
    phase: str
    schedules: list[dict[str, Any]]


class SchedulePage(Result):
    """get_schedule: columns and rows, or csv with format "csv"."""

    project_id: str
    revision: int
    phase: str
    kind: str
    title: str
    itemize: bool
    row_count: int
    next_cursor: str | None


class RevisionsPage(Result):
    """list_revisions."""

    project_id: str
    revision: int
    total: int
    revisions: list[dict[str, Any]]
    next_cursor: str | None


class BuildResult(Result):
    """build_project: the build's report. FreeCAD's worker adds valid, element_count,
    invalid_elements, elements, sheets, wall_joins and room_audit beside these."""

    build_id: str
    project_revision: int
    exports: list[str]
    warnings: list[Any]
    directory: str
    is_current_revision: bool


class AuditResult(Result):
    """audit_build_geometry: the first 50 findings; get_audit_findings pages the rest."""

    project_id: str
    build_id: str
    status: str
    pairs_checked: int
    clash_count: int
    findings: list[dict[str, Any]]
    truncated: bool


class AuditFindingsPage(Result):
    """get_audit_findings."""

    project_id: str
    build_id: str
    total: int
    count: int
    findings: list[dict[str, Any]]
    next_cursor: str | None


class RenderResult(Result):
    """render_project: the render's report."""

    directory: str
    image: str
    scene: str | None


class PackageResult(Result):
    """create_proposal_package."""

    project_id: str
    revision: int
    build_id: str
    directory: str
    zip: str
    files: list[str]
    clash_count: int
    warnings: list[Any]
