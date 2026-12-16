"""Revit's design options: alternative designs for parts of one building in one project.

An option set (Project.option_sets) holds the alternatives for one part of the design, such as
the street balconies full width or in pairs, and one of them is primary. Every element is in
the main model or in one option (ElementBase.design_option). A design is the main model and
one option of each set: by default each set's primary option, as Revit's views show it. A
build makes one design (`state`), so everything it makes (the model, IFC, schedules, sheets,
the clash audit) is that design's, and phasing then applies within it (tetragon.phasing).

The options of a set are alternatives: they may stand where each other stand, and an element
in one never hosts or joins an element in another. A door or window in an option may stand in
a wall of the main model; one of the main model may not stand in an option's wall.
"""

LINKS = ("cap_by", "base_by", "trim_by")


def option_sets(project):
    """{option id: its set's id}."""
    return {o["id"]: s["id"] for s in project.get("option_sets", []) for o in s["options"]}


def chosen(project, choice=None):
    """The design: {set id: option id}, each set's primary option unless `choice` ({set id:
    option id}) names another."""
    sets = {s["id"]: s for s in project.get("option_sets", [])}
    design = {set_id: s["primary"] for set_id, s in sets.items()}
    for set_id, option_id in (choice or {}).items():
        if set_id not in sets:
            raise ValueError(f"No option set {set_id}")
        if option_id not in {o["id"] for o in sets[set_id]["options"]}:
            raise ValueError(f"Option set {set_id} has no option {option_id}")
        design[set_id] = option_id
    return design


def state(project, choice=None):
    """The project (a dict) as one design: the main model and the chosen option of each set
    (`chosen`). Links to elements left out (a wall trimmed by another option's wall) are
    dropped, as are views of only those elements and their places on sheets. A project
    without option sets is returned as it is."""
    if not project.get("option_sets"):
        return project
    picked = set(chosen(project, choice).values())
    return only(
        project,
        {e["id"] for e in project.get("elements", []) if e.get("design_option") in (None, *picked)},
    )


def only(project, ids):
    """The project (a dict) with only the elements `ids`: links to the others dropped, views
    of only those left out, and their places on sheets."""
    elements = []
    for element in project.get("elements", []):
        if element["id"] not in ids:
            continue
        links = {
            key: [i for i in element[key] if i in ids]
            for key in LINKS
            if element.get(key) and set(element[key]) - ids
        }
        elements.append(dict(element, **links) if links else element)
    drawings, gone = [], set()
    for drawing in project.get("drawings", []):
        selected = drawing.get("element_ids")
        if selected and set(selected) - ids:
            left = [i for i in selected if i in ids]
            if not left:  # a view of the elements left out only
                gone.add(drawing["id"])
                continue
            drawing = dict(drawing, element_ids=left)
        drawings.append(drawing)
    out = dict(project, elements=elements, drawings=drawings)
    if gone and project.get("sheets"):
        out["sheets"] = [
            dict(sheet, views=[v for v in sheet["views"] if v["drawing"] not in gone])
            for sheet in project["sheets"]
        ]
    return out


def with_set(project, set_id, name, options, primary=None):
    """The project with an option set added or changed (Revit's New Option Set, New Option and
    Rename): `options` [{id, name}], `primary` one of them, the first by default. An option
    left out of a set that holds elements is refused: delete it (`deleted`)."""
    sets = list(project.get("option_sets", []))
    old = next((s for s in sets if s["id"] == set_id), None)
    ids = [o["id"] for o in options]
    used = {e.get("design_option") for e in project.get("elements", [])}
    dropped = sorted(o["id"] for o in (old or {}).get("options", []) if o["id"] not in ids)
    if set(dropped) & used:
        raise ValueError(f"Options {dropped} hold elements: delete them, or move the elements")
    if primary is None:  # the set's primary as it was, while it stays one of its options
        kept = (old or {}).get("primary")
        primary = kept if kept in ids else (ids[0] if ids else None)
    record = {"id": set_id, "name": name, "options": [dict(o) for o in options], "primary": primary}
    sets = [record if s["id"] == set_id else s for s in sets] if old else [*sets, record]
    return dict(project, option_sets=sets)


def assigned(project, element_ids, option_id):
    """The records of `element_ids` and what they host moved into `option_id`, or into the
    main model for None: Revit's Add to Set (and back)."""
    if option_id is not None and option_id not in option_sets(project):
        raise ValueError(f"No design option {option_id}")
    by_id = {e["id"]: e for e in project.get("elements", [])}
    unknown = sorted(set(element_ids) - by_id.keys())
    if unknown or not element_ids:
        raise ValueError(f"Unknown elements: {unknown}" if unknown else "Name the elements")
    chosen_ids = set(element_ids)
    chosen_ids |= {e["id"] for e in by_id.values() if e.get("host") in chosen_ids}
    records = []
    for element in project["elements"]:
        if element["id"] in chosen_ids:
            record = {k: v for k, v in element.items() if k != "design_option"}
            if option_id is not None:
                record["design_option"] = option_id
            records.append(record)
    return records


def made_primary(project, option_id):
    """The project with `option_id` its set's primary option: Revit's Make Primary."""
    sets = option_sets(project)
    if option_id not in sets:
        raise ValueError(f"No design option {option_id}")
    return dict(
        project,
        option_sets=[
            dict(s, primary=option_id) if s["id"] == sets[option_id] else s
            for s in project["option_sets"]
        ],
    )


def accepted(project, set_id):
    """The project with a set's primary option accepted, Revit's Accept Primary: its elements
    join the main model, the other options' elements are deleted, and the set is gone."""
    option_set = next((s for s in project.get("option_sets", []) if s["id"] == set_id), None)
    if option_set is None:
        raise ValueError(f"No option set {set_id}")
    others = {o["id"] for o in option_set["options"]} - {option_set["primary"]}
    kept = {e["id"] for e in project["elements"] if e.get("design_option") not in others}
    out = only(project, kept)
    out["elements"] = [
        {k: v for k, v in e.items() if k != "design_option"}
        if e.get("design_option") == option_set["primary"]
        else e
        for e in out["elements"]
    ]
    out["option_sets"] = [s for s in project["option_sets"] if s["id"] != set_id]
    return out


def deleted(project, option_id):
    """The project without `option_id` and its elements: Revit's Delete option. The primary
    option is refused: make another primary first, or accept it."""
    sets = option_sets(project)
    if option_id not in sets:
        raise ValueError(f"No design option {option_id}")
    option_set = next(s for s in project["option_sets"] if s["id"] == sets[option_id])
    if option_set["primary"] == option_id:
        raise ValueError(
            f"{option_id} is the primary option of {option_set['id']}: make another primary "
            "first, or accept it"
        )
    kept = {e["id"] for e in project["elements"] if e.get("design_option") != option_id}
    out = only(project, kept)
    out["option_sets"] = [
        dict(s, options=[o for o in s["options"] if o["id"] != option_id])
        if s["id"] == option_set["id"]
        else s
        for s in project["option_sets"]
    ]
    return out


def editing(project, option_id):
    """Revit's active design option: the design a live model shows while `option_id` is being
    edited ({its set: it}; each other set's primary), or the main model's (None: each set's
    primary). ValueError for an option the project hasn't got."""
    if option_id is None:
        return {}
    owner = option_sets(project).get(option_id)
    if owner is None:
        raise ValueError(f"There is no design option {option_id}")
    return {owner: option_id}


def placed(project, elements, option_id):
    """Element records saved while `option_id` is the active design option: the new ones (ids
    the project hasn't got), unless they name their own, go into it, as Revit places what is
    drawn while an option is edited; the others keep theirs. With no active option (the main
    model), the records as they are."""
    if option_id is None:
        return list(elements)
    known = {e["id"] for e in project.get("elements", [])}
    return [
        dict(e, design_option=option_id)
        if e["id"] not in known and not e.get("design_option")
        else e
        for e in elements
    ]


def label(project, option_id):
    """Revit's name for an option: "Set : Option", with "(primary)" after the primary one;
    "Main Model" for none."""
    for option_set in project.get("option_sets", []):
        for option in option_set["options"]:
            if option["id"] == option_id:
                primary = " (primary)" if option_set["primary"] == option_id else ""
                return f"{option_set['name']} : {option['name']}{primary}"
    return "Main Model"


def _free_id(project, base):
    """An id free among the project's option sets and options, from `base` (a name)."""
    import re

    stem = re.sub(r"[^A-Za-z0-9]+", "_", base).strip("_").lower()[:50] or "option"
    stem = stem if stem[0].isalpha() else f"o_{stem}"
    taken = {s["id"] for s in project.get("option_sets", [])} | set(option_sets(project))
    if stem not in taken:
        return stem
    n = 2
    while f"{stem}_{n}" in taken:
        n += 1
    return f"{stem}_{n}"


def new_set(project, name):
    """Revit's New Option Set: (set id, name, options) for `set_option_set`, with its first
    option, Option 1, primary."""
    name = name.strip()
    if not name:
        raise ValueError("Name the option set")
    set_id = _free_id(project, name)
    # Its id differs from the set's by its suffix, and _free_id keeps it off the others'.
    first = {"id": _free_id(project, f"{set_id}_1"), "name": "Option 1"}
    return set_id, name, [first]


def new_option(project, set_id):
    """Revit's New Option: the set's options with one more, "Option N", its id free."""
    option_set = next((s for s in project.get("option_sets", []) if s["id"] == set_id), None)
    if option_set is None:
        raise ValueError(f"No option set {set_id}")
    n = len(option_set["options"]) + 1
    names = {o["name"] for o in option_set["options"]}
    while f"Option {n}" in names:
        n += 1
    option = {"id": _free_id(project, f"{set_id}_{n}"), "name": f"Option {n}"}
    return [*option_set["options"], option]


def option_set_args(project_id, set_id, name, options, primary=None):
    """The CLI's `option-set` arguments for a set (the workbench runs them as an edit)."""
    args = ["option-set", project_id, set_id, name, *(f"{o['id']}:{o['name']}" for o in options)]
    return args + (["--primary", primary] if primary else [])


def choices(project):
    """Where Add to Set can put elements: [(label, option id)], the main model (None) first,
    then each set's options as Revit names them."""
    out = [("Main Model", None)]
    for option_set in project.get("option_sets", []):
        out += [(label(project, o["id"]), o["id"]) for o in option_set["options"]]
    return out
