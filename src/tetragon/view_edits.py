"""Views, sheets and levels as Revit's View tab makes them, without the workbench: a floor or
ceiling plan of a level, a section from a line, an elevation from a point, a callout of a
view's region, a view renamed, duplicated or with its properties changed, a sheet of views, a
view placed on a sheet, a level.

Pure functions over the JSON form of a project (`Project.model_dump(mode="json")`); the
placing and properties functions the workbench's tools call do the work. Each returns the
records an edit saves, for `Tetragon.apply`, which validates them.
"""

from __future__ import annotations

import math

from tetragon.errors import UnknownIds

VIEW_KINDS = ("floor_plan", "ceiling_plan", "section", "elevation", "callout")


def model_extent(project) -> tuple[float, ...]:
    """The model's extent (xmin, ymin, zmin, xmax, ymax, zmax) in local mm, as the workbench
    reads it off the built model, worked out from the records: the plan extents of the
    elements (tetragon.query.plan_extent), from the lowest level to the top of the highest,
    and a pitched roof's rise over its narrower side. ValueError for an empty model."""
    from tetragon.query import plan_extent

    by_id = {e["id"]: e for e in project["elements"]}
    levels = {s["id"]: s for s in project["storeys"]}
    boxes, top = [], []
    for element in project["elements"]:
        box = plan_extent(element, by_id)
        if box is None:
            continue
        boxes.append(box)
        level = levels.get(element.get("storey"), {})
        base = level.get("elevation_mm", 0) + level.get("height_mm", 0)
        if element["kind"] == "roof" and element.get("pitch_deg"):
            span = min(box[2] - box[0], box[3] - box[1])
            base += span / 2 * math.tan(math.radians(min(element["pitch_deg"], 80)))
        top.append(base)
    if not boxes:
        raise ValueError("The model has nothing to look at yet")
    bottom = min((s["elevation_mm"] for s in project["storeys"]), default=0)
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        bottom,
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
        max(top),
    )


def _view(project, view_id):
    view = next((d for d in project.get("drawings", []) if d["id"] == view_id), None)
    if view is None:
        raise UnknownIds("view", [view_id], f"Unknown view {view_id}")
    return view


def created_view(project, kind, *, level_id=None, line=None, at=None, parent_id=None,
                 corners=None, scale=None, name=None, paper=None) -> dict:  # fmt: skip
    """A new view's drawing, as Revit's View tab makes one: a floor_plan or ceiling_plan of
    `level_id` (placing.floor_plan: cut 1200 above it, or 2300 for a reflected ceiling plan),
    a section from a plan `line` (placing.section: along the line at its angle, square to
    the axes within 1°, looking left of the line as drawn), an elevation from a plan point
    `at` (placing.elevation: looking at the side of the model facing it) or along a plan
    `line` (placing.elevation_along: at its angle, looking left of it) or a callout of `parent_id`'s region between two `corners`
    in the parent's own frame (placing.callout). `name` names it (unique among views of its
    type); `scale` sets it (a callout's default is the largest its region fits its paper at)."""
    from tetragon import placing

    if kind not in VIEW_KINDS:
        raise ValueError(f"Unknown view kind {kind}; use {', '.join(VIEW_KINDS)}")
    given = {"level_id": level_id, "line": line, "at": at, "parent_id": parent_id,
             "corners": corners}  # fmt: skip
    needs = {"floor_plan": {"level_id"}, "ceiling_plan": {"level_id"}, "section": {"line"},
             "elevation": {"line"} if line is not None and at is None else {"at"},
             "callout": {"parent_id", "corners"}}[kind]  # fmt: skip
    if missing := sorted(k for k in needs if given[k] is None):
        raise ValueError(f"A {kind.replace('_', ' ')} needs {' and '.join(missing)}")
    if extra := sorted(k for k, v in given.items() if v is not None and k not in needs):
        raise ValueError(f"A {kind.replace('_', ' ')} takes no {' or '.join(extra)}")
    if kind in ("floor_plan", "ceiling_plan"):
        if level_id not in {s["id"] for s in project["storeys"]}:
            raise UnknownIds("storey", [level_id], f"Unknown level {level_id}")
        mode = "ceiling" if kind == "ceiling_plan" else "cut"
        drawing = placing.floor_plan(project, level_id, scale or 100, mode)
    elif kind == "section":
        drawing = placing.section(project, line[0], line[1], scale or 100)
    elif kind == "elevation" and line is not None:
        drawing = placing.elevation_along(project, line[0], line[1], scale or 100)
    elif kind == "elevation":
        x0, y0, _, x1, y1, _ = model_extent(project)
        drawing = placing.elevation(project, at, (x0, y0, x1, y1), scale or 100)
    else:
        _view(project, parent_id)
        drawing = placing.callout(project, parent_id, corners[0], corners[1], paper)
        if scale is not None:
            drawing["scale"] = scale
    if paper is not None and kind != "callout":
        drawing = {**drawing, "paper": paper}
    if name is not None:
        with_view = {**project, "drawings": [*project.get("drawings", []), drawing]}
        drawing = placing.view_renamed(with_view, drawing["id"], name)
    return drawing


def edited_view(project, view_id, *, title=None, properties=None, duplicate=None) -> dict:
    """A view changed as Revit's Properties palette and Project Browser change one:
    `duplicate` ("duplicate", or "with_detailing" to copy its annotations too) makes a copy
    (placing.view_duplicated) and the rest applies to the copy; `title` renames it
    (placing.view_renamed); `properties` {key: value} sets each in order
    (properties.view_edited: scale, detail, phase, phase_filter, crop_view,
    crop_region_visible, cut, view_depth, underlay, area_scheme, color_scheme); crop_region_mm
    sets the crop
    region itself ([min, min, max, max] along the view's axes: x and y in a plan, across and
    up in a section or elevation) and turns Crop View on; sheet_number numbers the view's own
    sheet (placing.sheet_renamed), unique among the sheets.

    {"drawing": the view's record, "created": the copy's id or None}."""
    from tetragon import placing
    from tetragon.properties import view_edited

    drawings = list(project.get("drawings", []))
    view = _view(project, view_id)
    created = None
    if duplicate is not None:
        if duplicate not in ("duplicate", "with_detailing"):
            raise ValueError("duplicate is duplicate or with_detailing")
        view = placing.view_duplicated(project, view_id, duplicate == "with_detailing")
        drawings.append(view)
        created = view["id"]
    if title is None and not properties and duplicate is None:
        raise ValueError("Give a title, properties or duplicate")

    def current():
        return {**project, "drawings": [view if d["id"] == view["id"] else d for d in drawings]}

    if title is not None:
        view = placing.view_renamed(current(), view["id"], title)
    extent = None
    for key, value in (properties or {}).items():
        if key == "crop_region_mm":
            if view["kind"] == "axonometric":
                raise ValueError("A 3D view takes a section box, not a crop region")
            if not (isinstance(value, list | tuple) and len(value) == 4):
                raise ValueError("crop_region_mm is [min, min, max, max] along the view's axes")
            view = {**view, "crop_view": True, "crop_region_mm": [float(v) for v in value]}
            continue
        if key == "sheet_number":  # the view's own sheet, as Tetragon draws every view
            view = placing.sheet_renamed(current(), view["id"], str(value), view["title"], True)
            continue
        if key in ("crop_view", "crop_region_visible") and value and extent is None:
            try:
                extent = model_extent(project)
            except ValueError:
                extent = None
        view = view_edited(current(), view["id"], key, value, extent)
    return {"drawing": view, "created": created}


def views_listed(project) -> dict:
    """The project's views and sheets, as Revit's Project Browser lists them: each view's id,
    title, type, scale, paper, detail, level (a plan's), the sheet it is on (a sheet of views'
    number, or its own sheet number), its annotations' count and the view it is a callout of;
    each sheet of views with its views; and the views on no sheet."""
    from tetragon.live import view_type
    from tetragon.placing import plan_level, sheet_of_view

    storeys = sorted(project["storeys"], key=lambda s: s["elevation_mm"])
    views = []
    for drawing in project.get("drawings", []):
        level = None
        if drawing["kind"] == "plan":
            found = plan_level(storeys, drawing.get("position_mm", 0))
            level = found["id"] if found else None
        sheet = sheet_of_view(project, drawing["id"])
        views.append(
            {
                "id": drawing["id"],
                "title": drawing["title"],
                "type": view_type(drawing),
                "scale": drawing.get("scale", 100),
                "paper": drawing.get("paper", "A3"),
                "detail": drawing.get("detail", "outline"),
                "level": level,
                "sheet": sheet["number"] if sheet else (drawing.get("sheet_number") or None),
                "annotations": len(drawing.get("annotations", [])),
                "callout_of": drawing.get("callout_of"),
                "crop_view": bool(drawing.get("crop_view")),
                "scope_box": drawing.get("scope_box"),
                "dependent_of": drawing.get("dependent_of"),
            }
        )
    sheets = [
        {"id": s["id"], "number": s["number"], "name": s["name"], "paper": s["paper"],
         "views": [v["drawing"] for v in s["views"]]}
        for s in project.get("sheets", [])
    ]  # fmt: skip
    return {
        "views": views,
        "sheets": sheets,
        "unplaced": [v["id"] for v in views if v["sheet"] is None],
    }


ANNOTATION_KINDS = (
    "note",
    "dimension",
    "spot_elevation",
    "detail_line",
    "filled_region",
    "masking_region",
    "revision_cloud",
)


def added_annotation(
    project: dict,
    drawing_id: str,
    kind: str,
    points: list[list[float]],
    *,
    text: str | None = None,
    points_in: str = "view",
    offset_mm: float = 0.0,
    revision_id: str | None = None,
    line_style: str | None = None,
    fill_pattern: str | None = None,
) -> dict:
    """Build one annotation on `drawing_id` via `tetragon.placing` helpers.

    Accepts 2D view-space points (`points_in="view"`, converted via `placing.in_view`) or
    3D/2D model-space points (`points_in="model"`). Returns {"drawing": updated_drawing,
    "annotation": created_annotation} ready for `Tetragon.apply` or `Tetragon.preview_apply`.
    """
    from tetragon import placing
    from tetragon.detailing import view_frame

    if kind not in ANNOTATION_KINDS:
        raise ValueError(f"Unknown annotation kind {kind!r}; use {', '.join(ANNOTATION_KINDS)}")
    if points_in not in ("view", "model"):
        raise ValueError("points_in must be 'view' or 'model'")
    if not math.isfinite(float(offset_mm)):
        raise ValueError("offset_mm must be finite")
    if not points:
        raise ValueError("Supply at least one point for the annotation")
    for pt in points:
        if len(pt) not in (2, 3) or not all(math.isfinite(float(v)) for v in pt):
            raise ValueError("Each point must have 2 or 3 finite coordinates")

    drawing = _view(project, drawing_id)
    depth = float(drawing.get("position_mm", 0.0))
    to2d, _ = view_frame(drawing)

    if points_in == "view":
        view_pts = [(float(p[0]), float(p[1])) for p in points]
        model_pts = [
            placing.in_view(
                drawing,
                (float(p[0]), float(p[1])),
                float(p[2]) if len(p) == 3 else depth,
            )
            for p in points
        ]
    else:
        default_z = depth if drawing.get("axis", "z") == "z" else 0.0
        model_pts = [
            [float(p[0]), float(p[1]), float(p[2]) if len(p) == 3 else default_z] for p in points
        ]
        view_pts = [to2d(mp) for mp in model_pts]

    if kind == "note":
        if len(points) > 3:
            raise ValueError("A note takes one point, plus at most two leader points")
        if not text or not text.strip():
            raise ValueError("A note needs text")
        updated = placing.note(drawing, view_pts[0], text, z=depth, leader=view_pts[1:])
        ann = dict(updated["annotations"][-1])
        ann["points"] = [model_pts[0]]
        if len(model_pts) > 1:
            ann["leader"] = model_pts[1:]
    elif kind == "spot_elevation":
        if len(points) != 1:
            raise ValueError("A spot elevation takes exactly one point")
        updated = placing.spot_elevation(drawing, model_pts[0])
        ann = dict(updated["annotations"][-1])
        if text and text.strip():
            ann["text"] = text.strip()[:160]
    elif kind == "dimension":
        if len(points) < 2:
            raise ValueError("A dimension needs at least two points")
        updated = placing.dimension(drawing, view_pts[0], view_pts[1], z=depth)
        ann_id = updated["annotations"][-1]["id"]
        if points_in == "model" or any(len(p) == 3 for p in points[:2]):
            first_ann = {**updated["annotations"][-1], "points": [model_pts[0], model_pts[1]]}
            updated = {**updated, "annotations": [*updated["annotations"][:-1], first_ann]}
        for extra in model_pts[2:]:
            updated = placing.dimension_added(updated, ann_id, extra)
        ann = dict(updated["annotations"][-1])
        if text and text.strip():
            # Revit's Label: the parameter a dimension of two references sets, as Properties
            # takes it (properties.annotation_edited), drawn "width_mm = 3000".
            from tetragon.studio import PARAMETER_LABEL

            if len(points) != 2:
                raise ValueError("A dimension string has no label: label a dimension of two "
                                 "points")  # fmt: skip
            if not PARAMETER_LABEL.match(text.strip()):
                raise ValueError(f"{text.strip()!r} isn't a parameter's name: a letter, then "
                                 "letters, digits or _ (such as width_mm)")  # fmt: skip
            ann["text"] = text.strip()
    elif kind == "detail_line":
        updated = placing.detail_line(drawing, view_pts, line_style=line_style or "thin", z=depth)
        ann = dict(updated["annotations"][-1])
        ann["points"] = model_pts
    elif kind in ("filled_region", "masking_region"):
        updated = placing.region(
            drawing,
            view_pts,
            kind=kind,
            fill_pattern=fill_pattern,
            line_style=line_style or "thin",
            z=depth,
        )
        ann = dict(updated["annotations"][-1])
        kept = len(ann["points"])
        ann["points"] = model_pts[:kept]
    else:  # revision_cloud
        updated = placing.revision_cloud(drawing, view_pts, revision_id, z=depth)
        ann = dict(updated["annotations"][-1])
        kept = len(ann["points"])
        ann["points"] = model_pts[:kept]

    if float(offset_mm) != 0.0:
        ann["offset_mm"] = [0.0, float(offset_mm)]

    updated = {**updated, "annotations": [*updated["annotations"][:-1], ann]}
    return {"drawing": updated, "annotation": ann}


def added_detail(
    project: dict,
    drawing_id: str,
    component: str,
    points: list[list[float]],
    *,
    points_in: str = "view",
    rotation_deg: float = 0.0,
    size_mm: list[float] | None = None,
    spacing_mm: float | None = None,
) -> dict:
    """Revit's Detail Component (one point) or Repeating Detail (two: the line it runs along)
    on `drawing_id`, as add_annotation builds annotations: {"drawing", "annotation"}."""
    from tetragon import placing
    from tetragon.detailing import view_frame

    if points_in not in ("view", "model"):
        raise ValueError("points_in must be 'view' or 'model'")
    if len(points) not in (1, 2):
        raise ValueError(
            "A detail component takes one point; a repeating detail two (its line's ends)"
        )
    for pt in points:
        if len(pt) not in (2, 3) or not all(math.isfinite(float(v)) for v in pt):
            raise ValueError("Each point must have 2 or 3 finite coordinates")
    if size_mm is not None and (
        len(size_mm) != 2 or not all(math.isfinite(float(v)) and float(v) > 0 for v in size_mm)
    ):
        raise ValueError("size_mm is two positive lengths: along and across")
    if spacing_mm is not None and len(points) != 2:
        raise ValueError("Only a repeating detail (two points) has a spacing")
    drawing = _view(project, drawing_id)
    depth = float(drawing.get("position_mm", 0.0))
    if points_in == "view":
        model_pts = [
            placing.in_view(
                drawing, (float(p[0]), float(p[1])), float(p[2]) if len(p) == 3 else depth
            )
            for p in points
        ]
    else:
        default_z = depth if drawing.get("axis", "z") == "z" else 0.0
        model_pts = [
            [float(p[0]), float(p[1]), float(p[2]) if len(p) == 3 else default_z] for p in points
        ]
    from tetragon.detail_components import family_map

    families = family_map(project)
    to2d, _ = view_frame(drawing)
    view_pts = [to2d(p) for p in model_pts]
    if len(points) == 1:
        updated = placing.detail_component(
            drawing, view_pts[0], component, rotation_deg, size_mm, z=depth, families=families
        )
    else:
        updated = placing.repeating_detail(
            drawing, view_pts[0], view_pts[1], component, spacing_mm, size_mm, z=depth,
            families=families,
        )  # fmt: skip
    ann = {**updated["annotations"][-1], "points": model_pts}
    updated = {**updated, "annotations": [*updated["annotations"][:-1], ann]}
    return {"drawing": updated, "annotation": ann}


def added_legend(
    project: dict,
    drawing_id: str,
    point: list[float],
    *,
    entries: list[dict] | None = None,
    title: str = "Legend",
    points_in: str = "view",
) -> dict:
    """Revit's Legend on `drawing_id`, its top left corner at `point`, its rows `entries` or
    those keying what the view draws: {"drawing", "annotation"}, as add_annotation builds."""
    from tetragon import placing
    from tetragon.detail_components import family_map
    from tetragon.detailing import view_frame

    if points_in not in ("view", "model"):
        raise ValueError("points_in must be 'view' or 'model'")
    if len(point) not in (2, 3) or not all(math.isfinite(float(v)) for v in point):
        raise ValueError("The legend's point has 2 or 3 finite coordinates")
    drawing = _view(project, drawing_id)
    depth = float(drawing.get("position_mm", 0.0))
    if points_in == "view":
        model = placing.in_view(
            drawing,
            (float(point[0]), float(point[1])),
            float(point[2]) if len(point) == 3 else depth,
        )
    else:
        default_z = depth if drawing.get("axis", "z") == "z" else 0.0
        model = [
            float(point[0]),
            float(point[1]),
            float(point[2]) if len(point) == 3 else default_z,
        ]
    updated = placing.legend(drawing, view_frame(drawing)[0](model), entries, title, z=depth,
                             families=family_map(project))  # fmt: skip
    ann = {**updated["annotations"][-1], "points": [model]}
    updated = {**updated, "annotations": [*updated["annotations"][:-1], ann]}
    return {"drawing": updated, "annotation": ann}
