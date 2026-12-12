"""Vectorworks' plant schedule (schedules.plant_table): the site's trees, hedges and lawns."""

import pytest

from tetragon.schedules import available, listed, page, table

TREES = [
    {"id": "t1", "position": [0, 0], "crown_radius_mm": 2500, "height_mm": 7000, "species": "linden"},
    {"id": "t2", "position": [9000, 0], "crown_radius_mm": 2500, "height_mm": 7000, "species": "linden"},
    {"id": "t3", "position": [0, 9000], "crown_radius_mm": 1500, "height_mm": 5000, "species": "birch"},
]  # fmt: skip
PLANTINGS = [
    {"id": "h1", "kind": "hedge", "points": [[0, 0], [3000, 0], [3000, 4000]], "width_mm": 700,
     "height_mm": 1400},
    {"id": "l1", "kind": "lawn", "points": [[0, 0], [5000, 0], [5000, 4000], [0, 4000]],
     "width_mm": 700, "height_mm": 1400},
]  # fmt: skip


@pytest.fixture
def site(project_data):
    return {**project_data, "trees": TREES, "plantings": PLANTINGS}


def test_a_row_per_species_and_size_then_hedges_and_lawns(site):
    t = table(site, "plant", itemize=False)
    assert t["title"] == "Plant Schedule" and t["total"] == "Trees: 3"
    cells = [r["cells"] for r in t["rows"]]
    assert cells[0] == ["Betula (birch)", "Tree", "5.0 m", "3.0 m", "1"]
    assert cells[1] == ["Tilia (linden)", "Tree", "7.0 m", "5.0 m", "2"]
    assert cells[2] == ["Hedge", "Hedge", "1.4 m", "0.7 m", "7.0 m"]  # 3 m + 4 m of hedge
    assert cells[3] == ["Lawn", "Lawn", "", "", "20.00 m²"]
    assert [len(r["ids"]) for r in table(site, "plant", itemize=True)["rows"]] == [1] * 5


def test_it_is_listed_only_where_the_site_is_planted(site, project_data):
    assert "plant" in [k for k, _ in available(site)]
    assert "plant" not in [k for k, _ in available(project_data)]
    assert any(s["kind"] == "plant" and s["rows"] == 5 for s in listed(site))  # itemized
    assert page(site, "plant", itemize=False)["rows"]


def test_it_goes_on_a_sheet(site):
    from tetragon import placing
    from tetragon.models import Project
    from tetragon.sheet_composition import compose

    site["sheets"] = [{"id": "s1", "number": "L-100", "name": "Planting", "paper": "A3",
                       "views": []}]  # fmt: skip
    sheet = placing.schedule_placed(site, "s1", "plant", itemize=False)
    Project.model_validate({**site, "sheets": [sheet]})
    svg = compose(sheet, {}, {}, {}, site)
    assert "Plant Schedule" in svg and ">Tilia (linden)<" in svg and ">20.00 m²<" in svg
