"""Revit's Visibility/Graphics saved with each view, and view templates.

A view (models.Drawing) keeps its own visibility:
- `hidden_categories`: categories it doesn't draw (tetragon.live.CATEGORIES: wall, door…);
- `halftone_categories`: categories it draws halftone, as the phase filters draw the
  existing building;
- `hidden_elements`: single elements hidden in it (Revit's Hide in View, EH).

View filters (models.ViewFilter, Project.view_filters) pick elements by category and rules on
their parameters, as Revit's do; a view's `filters` hides or halftones what each matches
(filter_ids).

A view template (models.ViewTemplate, Project.view_templates) holds categories the same way.
While a view is assigned one (Drawing.view_template), the template's categories replace the
view's own, as Revit's template-controlled parameters do. Hidden elements stay the view's.

Sheets apply this where a view's elements are chosen (native_sheets.phase_selection), so a
build's drawings, the live model's sheets and every export follow it.
"""

from __future__ import annotations

import re


def categories():
    from tetragon.live import CATEGORIES

    return CATEGORIES


def check_categories(*lists):
    """A ValueError naming categories that aren't Tetragon's, or that a list names twice."""
    known = categories()
    for names in lists:
        unknown = sorted(set(names) - known.keys())
        if unknown:
            raise ValueError(f"Unknown categories {unknown}; categories: {list(known)}")
        if len(set(names)) != len(names):
            raise ValueError("A category is listed twice")


def template_of(project, drawing):
    id = drawing.get("view_template")
    return next((t for t in project.get("view_templates", []) if t["id"] == id), None)


def effective(drawing, project):
    """What a view hides and draws halftone now: {"hidden_categories", "halftone_categories",
    "hidden_elements", "template"}; its template's categories where it has one."""
    template = template_of(project, drawing)
    source = template or drawing
    return {
        "hidden_categories": list(source.get("hidden_categories", [])),
        "halftone_categories": list(source.get("halftone_categories", [])),
        "hidden_elements": list(drawing.get("hidden_elements", [])),
        "template": template["id"] if template else None,
    }


def parameter(element, name, project):
    """An element's value of a filter rule's parameter: its own field, "type" (its type's
    name) or "level" (its level's name); None where it has none."""
    if name == "type":
        from tetragon.properties import type_name

        return type_name(element)
    if name == "level":
        levels = {s["id"]: s["name"] for s in project.get("storeys", [])}
        return levels.get(element.get("storey"))
    return element.get(name)


def rule_holds(rule, value):
    """Whether a value meets a filter rule: numbers compared as numbers, text without case."""
    if value is None or isinstance(value, (dict, list)):
        return rule["operator"] in ("not_equals", "not_contains")
    wanted, op = rule["value"], rule["operator"]
    try:
        a, b = float(value), float(wanted)
        numeric = not isinstance(value, bool)
    except (TypeError, ValueError):
        numeric = False
    if op in ("greater", "less"):
        return numeric and (a > b if op == "greater" else a < b)
    if numeric and op in ("equals", "not_equals"):
        same = abs(a - b) < 1e-9
    else:
        same = str(value).casefold() == str(wanted).casefold()
    text = str(wanted).casefold() in str(value).casefold()
    return {"equals": same, "not_equals": not same, "contains": text,
            "not_contains": not text}[op]  # fmt: skip


def matches(view_filter, element, project):
    """Whether an element passes a view filter: of its categories (any, where empty) and
    meeting every rule."""
    if view_filter.get("categories") and element["kind"] not in view_filter["categories"]:
        return False
    return all(rule_holds(r, parameter(element, r["parameter"], project))
               for r in view_filter["rules"])  # fmt: skip


def filter_ids(drawing, project):
    """The element ids a view's filters hide and draw halftone: (hidden, halftone) sets."""
    uses = drawing.get("filters") or []
    if not uses:
        return set(), set()
    filters = {f["id"]: f for f in project.get("view_filters", [])}
    hidden, halftone = set(), set()
    for use in uses:
        view_filter = filters.get(use["filter"])
        if view_filter is None:
            continue
        for element in project.get("elements", []):
            if matches(view_filter, element, project):
                if not use.get("visible", True):
                    hidden.add(element["id"])
                elif use.get("halftone"):
                    halftone.add(element["id"])
    return hidden, halftone - hidden


def filtered(selected, styles, drawing, project):
    """A view's chosen elements ({id: object}) and styles ({id: "halftone" | "demolished"},
    or None) with its Visibility/Graphics applied: hidden ones dropped, halftone categories
    halftone (a phase's own style stays)."""
    graphics = effective(drawing, project)
    hidden_kinds = set(graphics["hidden_categories"])
    halftone_kinds = set(graphics["halftone_categories"])
    filter_hidden, filter_halftone = filter_ids(drawing, project)
    hidden_ids = set(graphics["hidden_elements"]) | filter_hidden
    if not (hidden_kinds or halftone_kinds or hidden_ids or filter_halftone):
        return selected, styles
    kinds = {e["id"]: e["kind"] for e in project.get("elements", [])}
    kept = {
        id: obj
        for id, obj in selected.items()
        if id not in hidden_ids and kinds.get(id) not in hidden_kinds
    }
    out = dict(styles or {})
    for id in kept:
        if kinds.get(id) in halftone_kinds or id in filter_halftone:
            out.setdefault(id, "halftone")
    out = {id: style for id, style in out.items() if id in kept}
    return kept, out or None


def _drawing(project, drawing_id):
    found = next((d for d in project.get("drawings", []) if d["id"] == drawing_id), None)
    if found is None:
        raise ValueError(f"No view {drawing_id}")
    return found


def graphics_set(project, drawing_id, *, hide=(), show=(), halftone=(), full=(),
                 hide_elements=(), unhide_elements=(), filters=None):  # fmt: skip
    """The view with its Visibility/Graphics changed: categories hidden or shown, drawn
    halftone or full, elements hidden or unhidden. A view with a template takes element
    changes only: its categories are the template's (edit the template, or remove it)."""
    check_categories(hide, show, halftone, full)
    drawing = _drawing(project, drawing_id)
    if drawing.get("view_template") and (hide or show or halftone or full):
        raise ValueError(
            f"{drawing['title']} has view template {drawing['view_template']}: its categories "
            "are the template's. Edit the template or remove it from the view"
        )
    if set(hide) & set(show) or set(halftone) & set(full):
        raise ValueError("A category can't be both hidden and shown, or halftone and full")
    known = {e["id"] for e in project.get("elements", [])}
    unknown = sorted(set(hide_elements) - known)
    if unknown:
        raise ValueError(f"No elements {unknown}")

    def changed(now, add, remove):
        out = [x for x in now if x not in remove]
        return out + [x for x in add if x not in out]

    record = dict(drawing)
    record["hidden_categories"] = changed(drawing.get("hidden_categories", []), hide, show)
    record["halftone_categories"] = changed(drawing.get("halftone_categories", []), halftone,
                                            full)  # fmt: skip
    record["hidden_elements"] = changed(drawing.get("hidden_elements", []), hide_elements,
                                        unhide_elements)  # fmt: skip
    if filters is not None:  # the view's filter overrides, replaced as given
        known_filters = {f["id"] for f in project.get("view_filters", [])}
        missing = sorted({f["filter"] for f in filters} - known_filters)
        if missing:
            raise ValueError(f"No view filters {missing}; add them with set_view_filter")
        record["filters"] = [{"filter": f["filter"], "visible": bool(f.get("visible", True)),
                              "halftone": bool(f.get("halftone", False))} for f in filters]  # fmt: skip
    return record


def filter_set(project, filter_id, name=None, categories=None, rules=None, remove=False):
    """Project.view_filters with one filter added, changed or removed (and taken out of the
    views that use it): (filters, views changed, its id)."""
    filters = [dict(f) for f in project.get("view_filters", [])]
    current = next((f for f in filters if f["id"] == filter_id), None) if filter_id else None
    if remove:
        if current is None:
            raise ValueError(f"No view filter {filter_id}")
        views = [{**d, "filters": [u for u in d["filters"] if u["filter"] != filter_id]}
                 for d in project.get("drawings", [])
                 if any(u["filter"] == filter_id for u in d.get("filters", []))]  # fmt: skip
        return [f for f in filters if f["id"] != filter_id], views, filter_id
    if current is None:
        if not name or not rules:
            raise ValueError("A new view filter needs a name and at least one rule")
        base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:50] or "filter"
        taken = {f["id"] for f in filters}
        filter_id, n = filter_id or f"vf_{base}", 2
        while filter_id in taken:
            filter_id, n = f"vf_{base}_{n}", n + 1
        current = {"id": filter_id, "name": name.strip(), "categories": [], "rules": []}
        filters.append(current)
    if name is not None:
        current["name"] = name.strip()
    if categories is not None:
        check_categories(categories)
        current["categories"] = list(categories)
    if rules is not None:
        current["rules"] = [dict(r) for r in rules]
    return filters, [], current["id"]


def template_id(project, name):
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:50] or "template"
    taken = {t["id"] for t in project.get("view_templates", [])}
    id, n = f"vt_{base}", 2
    while id in taken:
        id, n = f"vt_{base}_{n}", n + 1
    return id


def template_from(project, drawing_id, name):
    """Revit's Create Template from Current View: a template of the view's categories."""
    drawing = _drawing(project, drawing_id)
    graphics = effective(drawing, project)
    return {
        "id": template_id(project, name),
        "name": name.strip(),
        "hidden_categories": graphics["hidden_categories"],
        "halftone_categories": graphics["halftone_categories"],
    }


def template_assigned(project, template, drawing_ids):
    """The views with `template` (an id, or None to remove theirs) assigned."""
    if template is not None and not any(
        t["id"] == template for t in project.get("view_templates", [])
    ):
        raise ValueError(f"No view template {template}")
    out = []
    for drawing_id in drawing_ids:
        record = dict(_drawing(project, drawing_id))
        if template is None:
            record.pop("view_template", None)
        else:
            record["view_template"] = template
        out.append(record)
    return out


def live_ids(drawing, project):
    """The element ids a live view of `drawing` hides and draws halftone: (hidden, halftone)
    sets; both empty for no drawing (a model's {3D} view)."""
    if drawing is None:
        return set(), set()
    graphics = effective(drawing, project)
    hidden_kinds = set(graphics["hidden_categories"])
    halftone_kinds = set(graphics["halftone_categories"])
    hidden = set(graphics["hidden_elements"])
    halftone = set()
    underlay = drawing.get("underlay")
    for element in project.get("elements", []):
        if element["kind"] in hidden_kinds:
            hidden.add(element["id"])
        elif element["kind"] in halftone_kinds or (underlay and element.get("storey") == underlay):
            halftone.add(element["id"])  # an Underlay level is halftone too
    filter_hidden, filter_halftone = filter_ids(drawing, project)
    hidden |= filter_hidden
    halftone |= filter_halftone
    return hidden, halftone - hidden


def live_changes(applied, wanted, visible):
    """What a live model changes to show another view's Visibility/Graphics, given what the
    last view's hid and halftoned (`applied`: {"hidden": set, "halftone": set}), what this
    view wants (`wanted`: the same) and the ids visible now. Returns {"show", "hide",
    "unhalftone", "halftone", "applied"}: elements the last view hid are shown again unless
    this one hides them too; only elements visible now are hidden, so what the user hid
    otherwise (Hide in View in a {3D} view, Temporary Hide) stays as it is."""
    show = applied["hidden"] - wanted["hidden"]
    hide = {id for id in wanted["hidden"] - applied["hidden"] if id in visible}
    kept_hidden = (applied["hidden"] & wanted["hidden"]) | hide
    return {
        "show": show,
        "hide": hide,
        "unhalftone": applied["halftone"] - wanted["halftone"],
        "halftone": wanted["halftone"] - applied["halftone"],
        "applied": {"hidden": kept_hidden, "halftone": set(wanted["halftone"])},
    }
