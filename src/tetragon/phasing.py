"""Revit's phasing over two phases: the building as it stands ("existing") and the work
proposed ("new").

Every element has a Phase Created and a Phase Demolished (tetragon.models.ElementBase); every
view a Phase and a Phase Filter (tetragon.models.Drawing). Relative to a view's phase, an
element's status is New (created in it), Existing (created before it and standing),
Demolished (demolished in it) or absent (created later, or demolished earlier). The filter
says how each status draws: by category, overridden (Existing halftone, Demolished dashed) or
not at all, as Revit's default filters do.

An element's solid depends on the phase: a new door cuts an existing wall only in the
proposal; a demolished window's hole is filled in it. So the model is built twice where it
has phases: the proposal (every element not demolished: the model, IFC, schedules and clash
audit, as before) and the building as it stands (every element created existing, demolished
or not), from which views of the existing phase and demolished elements draw.
"""

PHASES = ("existing", "new")

# Revit's default phase filters: how each status draws (absent: not displayed).
FILTERS = {
    "show_all": {"new": "by_category", "existing": "halftone", "demolished": "demolished"},
    "show_complete": {"new": "by_category", "existing": "by_category"},
    "show_demo_new": {"new": "by_category", "demolished": "demolished"},
    "show_new": {"new": "by_category"},
    "show_previous_demo": {"existing": "halftone", "demolished": "demolished"},
    "show_previous_new": {"new": "by_category", "existing": "halftone"},
    "show_previous_phase": {"existing": "halftone"},
    "none": {"new": "by_category", "existing": "by_category", "demolished": "by_category"},
}


def created(element):
    return element.get("phase_created", "existing")


def demolished(element):
    return element.get("phase_demolished", "none")


def phased(project):
    """Whether any element is new or demolished: else the model is one building, built and
    drawn as it always was."""
    return any(
        created(e) != "existing" or demolished(e) != "none" for e in project.get("elements", [])
    )


def standing(element, phase):
    """Whether the element stands at the end of `phase`."""
    if phase == "existing":
        return created(element) == "existing"
    return demolished(element) == "none"


def status(element, phase):
    """The element's status in a view of `phase`: "new", "existing", "demolished", or None
    where it doesn't stand there (created later)."""
    if phase == "existing":
        return "new" if created(element) == "existing" else None
    if created(element) == "new":
        return "new"
    return "demolished" if demolished(element) == "new" else "existing"


def state(project, phase):
    """The project (a dict) holding only the elements standing at the end of `phase`, their
    links to elements that don't (a wall capped by a roof demolished, trimmed by one made
    new) left out."""
    kept = [e for e in project.get("elements", []) if standing(e, phase)]
    ids = {e["id"] for e in kept}
    elements = []
    for element in kept:
        links = {
            key: [i for i in element[key] if i in ids]
            for key in ("cap_by", "trim_by")
            if element.get(key) and set(element[key]) - ids
        }
        elements.append(dict(element, **links) if links else element)
    return dict(project, elements=elements)


def proposal(project):
    """The model as proposed: the project itself where nothing is phased."""
    return state(project, "new") if phased(project) else project


def view_elements(project, drawing):
    """{id: (state, style)} for the elements a view draws: the state ("new" or "existing")
    whose solid it draws and its style ("by_category", "halftone" or "demolished"). A view of
    the new phase draws standing elements from the proposal and demolished ones from the
    building as it stood; a view of the existing phase draws that building."""
    phase = drawing.get("phase", "new")
    styles = FILTERS[drawing.get("phase_filter", "show_complete")]
    out = {}
    for element in project.get("elements", []):
        style = styles.get(status(element, phase))
        if style is None:
            continue
        source = "existing" if phase == "existing" or demolished(element) == "new" else "new"
        out[element["id"]] = (source, style)
    return out


def needs_existing(project, drawing):
    """Whether the view draws an element from the building as it stood."""
    return phased(project) and any(
        source == "existing" for source, _ in view_elements(project, drawing).values()
    )


def styles(project, drawing):
    """The view's overridden elements: {id: "halftone" or "demolished"}; empty where every
    element draws by category (an unphased model, or Show Complete)."""
    return {
        id: style
        for id, (_, style) in view_elements(project, drawing).items()
        if style != "by_category"
    }
