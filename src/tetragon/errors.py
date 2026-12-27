"""Errors an agent can act on: a code, a message with no input echoed back and no workspace
paths, a hint and machine-readable details.

`describe(exc, root)` turns any exception a tool raises into that form; the MCP server returns
it as the structured content of an error result, beside the familiar text.
"""

from __future__ import annotations

import subprocess

from tetragon.storage import ConflictError, UnknownProject

HINTS = {
    "revision_conflict": 'Read the current revision (inspect_project with detail="summary") '
    "and send the change again against it.",
    "validation_error": "Fix the field at each loc. apply_building_changes with dry_run=true "
    "and check_family_instance validate without saving.",
    "unknown_project": "list_projects lists the workspace's projects.",
    "unknown_id": "get_elements lists a project's elements; inspect_project with "
    'detail="summary" lists its storeys, drawings and sheets.',
    "host_in_use": "Remove the hosted openings and dormers in the same batch, or give them "
    "another host.",
    "freecad_missing": "Set TETRAGON_FREECAD_PYTHON to FreeCAD's Python; tetragon_status "
    "shows what was found.",
    "freecad_error": "The FreeCAD build failed; read the message, fix the model and build again.",
    "blender_missing": "Set TETRAGON_BLENDER to Blender's executable; tetragon_status shows "
    "what was found.",
    "provider_error": "A public data provider failed or refused the request; retry later, "
    "and check the keys with tetragon_status.",
    "timeout": "The job ran out of time and published nothing; simplify it (fewer formats, a "
    "smaller render) or raise the limit.",
    "unknown_tool": "list_tools lists the server's tools.",
    "invalid_request": "",
    "error": "",
}


class UnknownIds(ValueError):
    """Ids that name no record of their kind."""

    def __init__(self, kind: str, ids, message: str | None = None):
        self.kind, self.ids = kind, sorted(ids)
        super().__init__(message or f"Unknown {kind} ids: {', '.join(self.ids)}")


class HostInUse(ValueError):
    """Elements removed while openings or dormers they host stay."""

    def __init__(self, hosts: dict[str, list[str]]):
        self.hosts = hosts
        listed = "; ".join(f"{host} hosts {', '.join(ids)}" for host, ids in hosts.items())
        super().__init__(f"Cannot remove a host while what it hosts stays: {listed}")


def _scrub(text: str, roots) -> str:
    for root in roots:
        if root:
            text = text.replace(str(root), "<workspace>")
    return text


def validation_errors(error) -> list[dict]:
    """A pydantic error as [{loc, msg}]: no input echoed back, no documentation links."""
    return [
        {"loc": list(e["loc"]), "msg": e["msg"]}
        for e in error.errors(include_url=False, include_input=False, include_context=False)
    ]


def _validation_message(errors: list[dict]) -> str:
    shown = "; ".join(
        f"{'.'.join(str(part) for part in e['loc']) or 'project'}: {e['msg']}" for e in errors[:5]
    )
    more = f" (and {len(errors) - 5} more)" if len(errors) > 5 else ""
    noun = "error" if len(errors) == 1 else "errors"
    return f"{len(errors)} validation {noun}: {shown}{more}"


def describe(exc: BaseException, roots=()) -> dict:
    """{code, message, hint, details} for an exception a tool raised."""
    from pydantic import ValidationError

    from tetragon.engine import FreeCADError
    from tetragon.providers import ProviderError

    text = str(exc)
    details: dict = {}
    if isinstance(exc, ValidationError):
        code = "validation_error"
        details["errors"] = validation_errors(exc)
        text = _validation_message(details["errors"])
    elif isinstance(exc, ConflictError):
        code = "revision_conflict"
    elif isinstance(exc, UnknownProject):
        code = "unknown_project"
        details["project_id"] = exc.project_id
    elif isinstance(exc, UnknownIds):
        code = "unknown_id"
        details.update(kind=exc.kind, ids=exc.ids)
    elif isinstance(exc, HostInUse):
        code = "host_in_use"
        details["hosts"] = exc.hosts
    elif isinstance(exc, subprocess.TimeoutExpired) or (
        isinstance(exc, RuntimeError) and " exceeded " in text
    ):
        code = "timeout"
    elif isinstance(exc, FreeCADError) or text.startswith("No FreeCAD Python runtime"):
        missing = text.startswith(
            ("No FreeCAD", "FreeCAD runtime missing", "Cannot launch configured FreeCAD")
        )
        code = "freecad_missing" if missing else "freecad_error"
    elif isinstance(exc, RuntimeError) and text.startswith("Blender missing"):
        code = "blender_missing"
    elif isinstance(exc, ProviderError):
        code = "provider_error"
    elif isinstance(exc, ValueError):
        intake_code = getattr(exc, "code", None)
        if isinstance(intake_code, str) and intake_code:
            details["intake_code"] = intake_code
        code = "invalid_request"
    else:
        code = "error"
    return {
        "code": code,
        "message": _scrub(text, roots),
        "hint": HINTS[code],
        "details": details,
    }
