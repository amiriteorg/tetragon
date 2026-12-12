"""Revit's Keynotes (Annotate › Tag › Keynote, Manage › Settings › Keynoting Settings).

A project's keynote table (models.Keynote: key, text, parent heading) is what its keynotes
name. An element's Keynote type parameter (ElementBase.keynote) is one of its keys. A keynote
in a view (DrawingAnnotation kind "keynote") is an Element keynote, naming its element and
showing the element's keynote as it is now, or a User keynote, naming its own key. Either
prints its key, boxed, or its text, at its point with a leader to what it notes: an Element
keynote's leader ends at its element's anchor (dimension_refs.anchor), a User keynote's at its
second point. A Keynote Legend (a legend with keynote_legend) keys the keynotes its view shows,
in key order, as they are when the sheet is drawn.

Revit reads its table from a tab-delimited text file, a row a line: key, text and the parent's
key (none for a heading). parsed() reads that; table_text() writes it.

Standard library only; records are plain dicts, as tetragon.placing's.
"""

from __future__ import annotations

import math
import re

KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-_/]{0,23}$")
MISSING = "?"  # what a keynote shows whose element has no keynote, as Revit's empty tag


def parsed(text):
    """Keynote rows from Revit's keynote file: a line each of key, text and (optionally) the
    parent's key, tab-separated; blank lines and lines starting # are skipped. Refused, with
    the line, where a line isn't a row."""
    rows = []
    for number, line in enumerate(str(text).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) < 2 or len(cells) > 3 or not cells[0] or not cells[1]:
            raise ValueError(f"Line {number} isn't a keynote row (key, text, parent; tabs apart)")
        if not KEY.match(cells[0]):
            raise ValueError(f"Line {number}: {cells[0]!r} isn't a keynote key")
        row = {"key": cells[0], "text": cells[1][:80]}
        if len(cells) == 3 and cells[2]:
            row["parent"] = cells[2]
        rows.append(row)
    return rows


def table_text(rows):
    """Revit's keynote file for these rows: key, text and parent, tab-separated, a row a
    line."""
    return "".join(f"{r['key']}\t{r['text']}\t{r.get('parent') or ''}\n" for r in rows)


def key_of(annotation, elements):
    """The key a keynote shows: a User keynote's own, an Element keynote's element's keynote
    now (None if the element has none or is gone)."""
    if annotation.get("keynote_key"):
        return annotation["keynote_key"]
    element = elements.get(annotation.get("element_id"))
    return (element or {}).get("keynote")


def texts(project):
    """{key: text} of the project's keynote table."""
    return {k["key"]: k["text"] for k in project.get("keynotes", [])}


def resolve(annotation, elements, table):
    """A keynote as the note it draws as: its key (or its text, as it displays) on a boxed,
    opaque note at its point, with a leader to its element's anchor or its second point; None
    for an Element keynote whose element is gone (Revit deletes the keynote with it)."""
    from tetragon.dimension_refs import anchor

    point = list(annotation["points"][0])
    z = point[2] if len(point) > 2 else 0.0
    target = None
    if annotation.get("element_id"):
        element = elements.get(annotation["element_id"])
        if element is None:
            return None
        at = anchor(elements, element)
        if at is None:
            return None
        ox, oy = annotation.get("offset_mm") or (0, 0)
        point = [at[0] + ox, at[1] + oy, z]
        target = [at[0], at[1], z]
    elif len(annotation["points"]) > 1:
        target = list(annotation["points"][1])
    key = key_of(annotation, elements)
    if annotation.get("keynote_display") == "text":
        text = table.get(key) or MISSING
    else:
        text = key or MISSING
    note = {k: v for k, v in annotation.items()
            if k not in ("element_id", "keynote_key", "keynote_display")}  # fmt: skip
    note.update(kind="note", points=[point], offset_mm=(0, 0), text=text, align="center",
                background="opaque", boxed=True, arrowhead="arrow")  # fmt: skip
    note["leader"] = [target] if target and math.dist(target[:2], point[:2]) > 1 else []
    return note


def shown(drawing, elements):
    """The keys a view's keynotes show, in key order, once each."""
    keys = {key_of(a, elements) for a in drawing.get("annotations", []) if a["kind"] == "keynote"}
    return sorted(k for k in keys if k)


def entries_for(drawing, elements, table):
    """A Keynote Legend's rows for a view: each key its keynotes show, boxed, beside its text,
    in key order."""
    return [{"symbol": "keynote", "key": key, "label": table.get(key, MISSING)[:80]}
            for key in shown(drawing, elements)]  # fmt: skip


def placed(drawing, elements, point, *, element_id=None, key=None, leader_end=None,
           display="key", z=0.0):  # fmt: skip
    """The drawing with Revit's Keynote: an Element keynote of `element_id` (its offset from the
    element's anchor to `point`, a plan point, so it follows the element) or a User keynote of
    `key` at `point` with its leader to `leader_end` (plan points). `elements` are the
    project's."""
    from tetragon.dimension_refs import TAGGABLE, anchor
    from tetragon.placing import annotatable, annotation_id, in_view

    if (element_id is None) == (key is None):
        raise ValueError("Keynote an element (element_id) or give a key, one of them")
    why = annotatable(drawing)
    if why:
        raise ValueError(why)
    if display not in ("key", "text"):
        raise ValueError("A keynote shows its key or its text")
    annotation = {"id": annotation_id(drawing, "keynote"), "kind": "keynote", "space": "model",
                  "points": [in_view(drawing, point, z)]}  # fmt: skip
    if element_id is not None:
        if drawing.get("kind") != "plan":
            raise ValueError("Element keynotes go on plans, as tags do")
        by_id = {e["id"]: e for e in elements}
        element = by_id.get(element_id)
        if element is None:
            raise ValueError(f"No element {element_id}")
        if element["kind"] not in TAGGABLE:
            raise ValueError(f"A {element['kind']} can't be keynoted")
        at = anchor(by_id, element)
        if at is None:
            raise ValueError(f"{element_id} has no place to keynote")
        annotation["element_id"] = element_id
        annotation["offset_mm"] = [round(point[0] - at[0], 1), round(point[1] - at[1], 1)]
    else:
        annotation["keynote_key"] = str(key).strip()
        if leader_end is not None:
            annotation["points"].append(in_view(drawing, leader_end, z))
    if display == "text":
        annotation["keynote_display"] = "text"
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}


def legend_placed(drawing, point, title="Keynote Legend", z=0.0):
    """The drawing with Revit's Keynote Legend: a legend at `point` (its top left corner)
    keying the keynotes the view shows, its rows drawn from them as they are."""
    from tetragon.placing import annotatable, annotation_id, in_view

    why = annotatable(drawing)
    if why:
        raise ValueError(why)
    if not any(a["kind"] == "keynote" for a in drawing.get("annotations", [])):
        raise ValueError(f"{drawing['title']} has no keynotes to key")
    annotation = {"id": annotation_id(drawing, "legend"), "kind": "legend", "space": "model",
                  "points": [in_view(drawing, point, z)], "text": str(title or "").strip()[:160],
                  "keynote_legend": True}  # fmt: skip
    return {**drawing, "annotations": [*drawing.get("annotations", []), annotation]}
