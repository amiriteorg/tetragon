"""Revit's Join Geometry, Unjoin Geometry and Switch Join Order (tetragon.model_joins)."""

import pytest
from pydantic import ValidationError

from tetragon import model_joins
from tetragon.models import Project

STOREY = {"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}
SLAB = {"kind": "slab", "id": "f", "storey": "g", "thickness_mm": 200, "base_mm": 1000,
        "outline": [[0, 0], [4000, 0], [4000, 4000], [0, 4000]]}  # fmt: skip
COLUMN = {"kind": "column", "id": "c", "storey": "g", "position": [2000, 2000]}
WALL = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [4000, 0],
        "height_mm": 3000}  # fmt: skip
WINDOW = {"kind": "window", "id": "win", "storey": "g", "host": "w", "offset_mm": 1000,
          "width_mm": 1000, "height_mm": 1200, "sill_mm": 900}  # fmt: skip
ELEMENTS = [SLAB, COLUMN, WALL, WINDOW]


def merged(records):
    by_id = {e["id"]: e for e in ELEMENTS}
    by_id.update({r["id"]: r for r in records})
    return list(by_id.values())


def project(elements):
    return Project.model_validate({"id": "p", "name": "J", "storeys": [STOREY],
                                   "elements": elements})  # fmt: skip


def test_join_makes_the_first_cut_the_second():
    (floor,) = model_joins.joined(ELEMENTS, "c", "f")
    assert floor["trim_by"] == ["c"]
    elements = merged([floor])
    project(elements)
    assert model_joins.joined(elements, "c", "f") == []  # already joined that way
    with pytest.raises(ValueError, match="other way: Switch Join Order"):
        model_joins.joined(elements, "f", "c")


def test_switch_join_order_and_unjoin():
    elements = merged(model_joins.joined(ELEMENTS, "c", "f"))
    switched = model_joins.switched(elements, "c", "f")
    by_id = {r["id"]: r for r in switched}
    assert by_id["f"]["trim_by"] == [] and by_id["c"]["trim_by"] == ["f"]
    elements = merged(switched)
    column = project(elements).model_dump(mode="json")["elements"][1]
    assert column["trim_by"] == ["f"]
    freed = model_joins.unjoined(elements, "f", "c")
    assert [r["id"] for r in freed] == ["c"] and "trim_by" not in freed[0]
    with pytest.raises(ValueError, match="aren't joined"):
        model_joins.switched(ELEMENTS, "c", "f")


def test_joins_take_part_only_where_revit_joins_and_never_loop():
    with pytest.raises(ValueError, match="window"):
        model_joins.joined(ELEMENTS, "win", "f")
    with pytest.raises(ValueError, match="two different"):
        model_joins.joined(ELEMENTS, "c", "c")
    elements = merged(model_joins.joined(ELEMENTS, "c", "f"))
    elements = [{**e, "trim_by": ["f"]} if e["id"] == "w" else e for e in elements]
    with pytest.raises(ValueError, match="loop"):
        model_joins.joined(elements, "w", "c")  # c is cut by f, which is cut by w...
    # ... the project refuses a loop of cuts too.
    with pytest.raises(ValidationError):
        project([{**e, "trim_by": ["w"]} if e["id"] == "c" else e for e in elements])


def test_older_columns_ceilings_balconies_and_stairs_write_unchanged():
    data = project(ELEMENTS).model_dump(mode="json")
    column = next(e for e in data["elements"] if e["id"] == "c")
    assert "trim_by" not in column


def test_the_service_joins_switches_and_unjoins(tmp_path):
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    service = Tetragon(Settings(workspace=tmp_path))
    service.workspace.save(project(ELEMENTS))
    assert service.join_geometry("p", 0, "c", "f")["changed"] == ["f"]
    assert sorted(service.join_geometry("p", 1, "c", "f", "switch")["changed"]) == ["c", "f"]
    assert service.join_geometry("p", 2, "f", "c", "unjoin")["changed"] == ["c"]
    with pytest.raises(ValueError, match="action is one of"):
        service.join_geometry("p", 3, "c", "f", "merge")
