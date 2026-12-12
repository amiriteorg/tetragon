"""The live link between a project and an open FreeCAD model, and the project browser's tree.

Standard library only: FreeCAD's own Python imports this module, and it has no Pydantic. The
projects compared here are the validated records `tetragon project` prints, which are exactly
what the FreeCAD worker receives, so a model kept in step with them matches a fresh build.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from tetragon.studio import project_header

# Element kinds as model categories, in the order and with the names Revit's users know.
CATEGORIES = {
    "wall": "Walls",
    "window": "Windows",
    "door": "Doors",
    "slab": "Floors",
    "roof": "Roofs",
    "dormer": "Dormers",
    "balcony": "Balconies",
    "cornice": "Wall Sweeps",
    "sweep": "Sweeps",
    "gutter": "Gutters",
    "stair": "Stairs",
    "column": "Columns",
    "railing": "Railings",
    "ceiling": "Ceilings",
    # Casework and plumbing fixtures are one kind, so one category (Revit has the two).
    "fixture": "Fixtures",
    "model_text": "Generic Models",
    "form": "Generic Models",
    "curtain_system": "Curtain Systems",
    "toposurface": "Topography",
    "paint": "Paint",
}
# One element of each category, as Revit names it.
SINGULAR = {
    "wall": "Wall",
    "window": "Window",
    "door": "Door",
    "slab": "Floor",
    "roof": "Roof",
    "dormer": "Dormer",
    "balcony": "Balcony",
    "cornice": "Wall Sweep",
    "sweep": "Sweep",
    "gutter": "Gutter",
    "stair": "Stair",
    "column": "Column",
    "railing": "Railing",
    "ceiling": "Ceiling",
    "fixture": "Fixture",
    "model_text": "Model Text",
    "form": "Model In-Place",
    "curtain_system": "Curtain System",
    "toposurface": "Toposurface",
    "paint": "Paint",
}
# Drawing kinds as view types, as in Revit's project browser: site plans are floor plans.
VIEW_TYPES = {
    "Floor Plans": ("site", "plan"),
    "Ceiling Plans": ("ceiling",),
    "Elevations": ("elevation",),
    "Sections": ("section",),
    "3D Views": ("axonometric",),
}
BUILD_ID = re.compile(r"\d{8}T\d{6}-[0-9a-f]{8}")
BUILD_LIMIT = 20


def project_changes(old: dict, new: dict) -> dict:
    """What an open model built from `old` needs to match `new`.

    `added`, `removed` and `changed` are element ids, in project order. An element whose kind
    changes is removed and added again, and an element on a storey whose elevation changes is
    changed. `rebuild` names the reason the model must instead be built again from scratch
    (storeys added, removed or reordered), or is None. `storeys` are the storeys whose name or
    levels changed.
    """
    result = {"rebuild": None, "added": [], "removed": [], "changed": [], "storeys": []}
    if [s["id"] for s in old["storeys"]] != [s["id"] for s in new["storeys"]]:
        result["rebuild"] = "storeys were added, removed or reordered"
        return result
    before = {s["id"]: s for s in old["storeys"]}
    result["storeys"] = [s["id"] for s in new["storeys"] if s != before[s["id"]]]
    moved = {
        s["id"] for s in new["storeys"] if s["elevation_mm"] != before[s["id"]]["elevation_mm"]
    }
    old_elements = {e["id"]: e for e in old["elements"]}
    new_elements = {e["id"]: e for e in new["elements"]}

    def same_kind(id):
        return (
            id in old_elements
            and id in new_elements
            and (old_elements[id]["kind"] == new_elements[id]["kind"])
        )

    result["removed"] = [id for id in old_elements if not same_kind(id)]
    result["added"] = [id for id in new_elements if not same_kind(id)]
    result["changed"] = [
        id
        for id, element in new_elements.items()
        if same_kind(id) and (element != old_elements[id] or element["storey"] in moved)
    ]
    return result


def change_count(changes: dict) -> int:
    return sum(len(changes[key]) for key in ("added", "removed", "changed"))


def sync_summary(report: dict) -> str:
    """One line for the status bar after the model has followed a project change."""
    if report.get("rebuilt"):
        return (
            f"Revision {report['revision']}: rebuilt {report.get('element_count', 0)} elements "
            f"({report['rebuilt']}) in {report['seconds']:.1f} s"
        )
    parts = [f"{len(report[key])} {key}" for key in ("changed", "added", "removed") if report[key]]
    if not parts:
        return f"Revision {report['revision']}: no model changes"
    text = f"Revision {report['revision']}: {', '.join(parts)}"
    text += f"; {len(report['recomputed'])} recomputed in {report['seconds']:.1f} s"
    if report.get("issues"):
        text += f"; {len(report['issues'])} need attention"
    return text


def live_copy(build, root=None):
    """A private copy of a build's model for one session, in a folder of its own: builds stay
    immutable. The session removes the folder when its model closes."""
    project = Path(build["directory"]).parent.parent.name
    folder = Path(tempfile.mkdtemp(prefix=f"tetragon-live-{project}-", dir=root))
    target = folder / "building.FCStd"
    shutil.copy2(build["model"], target)
    return target


# ---------------------------------------------------------------- project browser


def view_type(drawing):
    """A drawing's kind as the project browser groups views: a reflected ceiling plan is a
    ceiling plan, not a floor plan."""
    if drawing["kind"] == "plan" and drawing.get("plan_mode") == "ceiling":
        return "ceiling"
    return drawing["kind"]


def opening_marks(project: dict) -> dict[str, str]:
    """Each window's and door's mark as the sheets tag it: W or D and its number among the
    project's windows and doors, in the order the project lists its elements (W01, D02, ...)."""
    marks: dict[str, str] = {}
    for element in project["elements"]:
        if element["kind"] in ("window", "door"):
            prefix = "D" if element["kind"] == "door" else "W"
            marks[element["id"]] = f"{prefix}{len(marks) + 1:02d}"
    return marks


def element_label(element: dict, marks: dict[str, str]) -> str:
    """An element's row in the browser: its own name; else, for a window or a door, its mark
    and size as the sheets give them ("W53 · 1200 × 1800"); else its id."""
    if element.get("name"):
        return element["name"]
    if element["id"] in marks and element.get("width_mm") and element.get("height_mm"):
        return f"{marks[element['id']]} · {element['width_mm']:.0f} × {element['height_mm']:.0f}"
    return element["id"]


def element_detail(element: dict, marks: dict[str, str], names: dict[str, str]) -> str:
    """What stands beside an element's row: for a window or a door listed by its mark, the
    name of its host wall when the wall has one ("Street facade"), else its id; for an element
    listed by its name, its id; else nothing. The filter still finds every row by its id."""
    label = element_label(element, marks)
    if label == element["id"]:
        return ""
    if element["id"] in marks and not element.get("name") and names.get(element.get("host")):
        return names[element["host"]]
    return element["id"]


def node(key, label, detail="", ids=(), open=None, children=()):
    """A browser row. `ids` are the element ids it selects; `open` is a file it opens."""
    return {
        "key": key,
        "label": label,
        "detail": detail,
        "ids": list(ids),
        "open": open,
        "children": list(children),
    }


def level_text(mm):
    return f"{mm / 1000:+.2f} m"


def project_builds(project_dir, limit=BUILD_LIMIT) -> list[dict]:
    """The project's builds, newest first: id, revision, directory and model, if any."""
    root = Path(project_dir) / "builds"
    try:
        names = sorted((p.name for p in root.iterdir() if BUILD_ID.fullmatch(p.name)), reverse=True)
    except OSError:
        return []
    builds = []
    for name in names[:limit]:
        directory = root / name
        try:
            revision = project_header(directory / "project.json").get("revision")
        except OSError:
            revision = None
        model = directory / "building.FCStd"
        builds.append(
            {
                "build_id": name,
                "revision": revision,
                "directory": str(directory),
                "model": str(model) if model.is_file() else None,
            }
        )
    return builds


def sheet_file(build_dir, drawing_id):
    """A built drawing's sheet: its PDF, else its SVG, else None."""
    if not build_dir:
        return None
    for suffix in (".pdf", ".svg"):
        path = Path(build_dir) / f"{drawing_id}{suffix}"
        if path.is_file():
            return str(path)
    return None


def browser_tree(project: dict, builds=(), sheets_from=None, built_at=None) -> list[dict]:
    """The project browser, laid out as Revit's: Views (all) by view type, Schedules/Quantities
    (all), Sheets (all), Families by category, then Tetragon's own Levels (each level's elements
    by category) and Builds.

    `sheets_from` is the build directory whose sheets views and sheets open; `built_at` formats
    a build id for display.
    """
    drawings = project.get("drawings", [])
    views = []
    for label, kinds in VIEW_TYPES.items():
        members = [d for d in drawings if view_type(d) in kinds]
        if members:
            views.append(
                node(
                    f"views/{kinds[-1]}",
                    label,
                    str(len(members)),
                    children=[
                        node(
                            f"view/{d['id']}",
                            d["title"],
                            f"1 : {d['scale']}",
                            open=sheet_file(sheets_from, d["id"]),
                        )
                        for d in members
                    ],
                )
            )
    sheets = [
        node(
            f"sheet/{d['id']}",
            f"{d['sheet_number']} - {d['title']}" if d.get("sheet_number") else d["title"],
            d.get("paper", ""),
            open=sheet_file(sheets_from, d["id"]),
        )
        for d in sorted(drawings, key=lambda d: (not d.get("sheet_number"), d.get("sheet_number")))
    ]
    # Sheets of several views, by number, before the views' own sheets.
    sheets = [
        node(
            f"composed/{s['id']}",
            f"{s['number']} - {s['name']}",
            s.get("paper", "A3"),
            open=sheet_file(sheets_from, f"sheet-{s['id']}"),
        )
        for s in sorted(project.get("sheets", []), key=lambda s: s["number"])
    ] + sheets
    from tetragon.placing import stair_of, stairs
    from tetragon.schedules import available

    schedules = [node(f"schedule/{kind}", title) for kind, title in available(project)]
    # Revit's Legends: each view's legends, and with a keynote table the Keynote Legend by
    # sheet, to drag onto sheets (placing.legend_on_sheet).
    legend_rows = [
        node(f"legend/{d['id']}/{a['id']}", a.get("text") or "Legend", d["title"])
        for d in drawings
        for a in d.get("annotations", [])
        if a["kind"] == "legend"
    ]
    if project.get("keynotes"):
        legend_rows.append(node("legend/keynotes", "Keynote Legend", "by sheet"))

    marks = opening_marks(project)
    names = {e["id"]: e["name"] for e in project["elements"] if e.get("name")}
    by_storey = {s["id"]: [] for s in project["storeys"]}
    for element in project["elements"]:
        by_storey.setdefault(element["storey"], []).append(element)
    levels = []
    for storey in project["storeys"]:
        elements = by_storey[storey["id"]]
        categories = []
        for kind, label in CATEGORIES.items():
            # A stair's treads, risers, stringers and landings are one stair, under Stairs.
            members = [e for e in elements if e["kind"] == kind and stair_of(e["id"]) is None]
            if members:
                categories.append(
                    node(
                        f"level/{storey['id']}/{kind}",
                        label,
                        str(len(members)),
                        [e["id"] for e in members],
                        children=[
                            node(
                                f"element/{e['id']}",
                                element_label(e, marks),
                                element_detail(e, marks, names),
                                [e["id"]],
                            )
                            for e in members
                        ],
                    )
                )
        flights = stairs(elements)
        if flights:
            # An older stair is its parts, one row under Stairs beside the stair elements.
            rows = [
                node(f"stair/{stair}", stair.replace("_", " ").capitalize(), "", ids)
                for stair, ids in flights.items()
            ]
            ids = [id for ids in flights.values() for id in ids]
            existing = next((c for c in categories if c["label"] == "Stairs"), None)
            if existing is None:
                categories.append(
                    node(
                        f"level/{storey['id']}/stairs", "Stairs", str(len(rows)), ids, children=rows
                    )
                )
            else:
                existing["children"] += rows
                existing["ids"] += ids
                existing["detail"] = str(len(existing["children"]))
        levels.append(
            node(
                f"level/{storey['id']}",
                storey["name"],
                level_text(storey["elevation_mm"]),
                [e["id"] for e in elements],
                children=categories,
            )
        )
    families = []
    for kind, label in CATEGORIES.items():
        used = {}
        for element in project["elements"]:
            if element["kind"] == kind and element.get("family"):
                used.setdefault(element["family"], []).append(element["id"])
        if used:
            families.append(
                node(
                    f"families/{kind}",
                    label,
                    str(len(used)),
                    [id for ids in used.values() for id in ids],
                    children=[
                        node(
                            f"family/{family}",
                            family,
                            f"{len(ids)} instance{'s' if len(ids) != 1 else ''}",
                            ids,
                        )
                        for family, ids in sorted(used.items())
                    ],
                )
            )
    build_rows = [
        node(
            f"build/{b['build_id']}",
            built_at(b["build_id"]) if built_at else b["build_id"],
            f"revision {b['revision']}" if b.get("revision") is not None else "",
            open=b.get("model"),
        )
        for b in builds
    ]
    return [
        node("views", "Views (all)", str(sum(len(v["children"]) for v in views)), children=views),
        *(
            [node("legends", "Legends", str(len(legend_rows)), children=legend_rows)]
            if legend_rows
            else []
        ),  # fmt: skip
        node(
            "schedules",
            "Schedules/Quantities (all)",
            str(len(schedules)),
            children=schedules,
        ),
        node("sheets", "Sheets (all)", str(len(sheets)), children=sheets),
        node(
            "families",
            "Families",
            str(sum(len(f["children"]) for f in families)),
            children=families,
        ),
        node(
            "levels",
            "Levels",
            str(len(project["storeys"])),
            [e["id"] for e in project["elements"]],
            children=levels,
        ),
        node("builds", "Builds", str(len(build_rows)), children=build_rows),
    ]


def filter_tree(tree, text):
    """The rows that contain `text` in their label, detail or key (ignoring case), with all
    their own rows, and the rows above them with only the rows that lead to a match."""
    text = text.strip().lower()
    if not text:
        return tree
    kept = []
    for row in tree:
        if any(text in row[k].lower() for k in ("label", "detail", "key")):
            kept.append(row)
            continue
        children = filter_tree(row["children"], text)
        if children:
            kept.append({**row, "children": children})
    return kept
