from pathlib import Path

import pytest

from tetragon.families import catalog, instantiate
from tetragon.layout import check_layout
from tetragon.models import Project


@pytest.mark.parametrize("thickness", [360, 480, 600, 700])
def test_requested_wall_thicknesses(thickness, project_data):
    project_data["elements"][0] = instantiate(
        f"masonry-{thickness}",
        id="wall",
        storey="ground",
        start=[0, 0],
        end=[6000, 0],
        height_mm=3000,
    )
    result = Project.model_validate(project_data)
    assert result.elements[0].thickness_mm == thickness
    assert not result.elements[0].layers


@pytest.mark.parametrize(
    "family",
    [name for name in catalog() if name.startswith(("idealcombi", "unikfunkis", "vrogum"))],
)
def test_manufacturer_reference_round_trip(family, project_data):
    project_data["elements"][1] = instantiate(
        family, id="window", storey="ground", host="wall", offset_mm=1000
    )
    result = Project.model_validate(project_data)
    assert result.elements[1].product.urls
    assert result.elements[1].product.note
    assert Project.model_validate_json(result.model_dump_json()) == result
    if result.elements[1].kind == "door":
        assert result.elements[1].swing == "out"
        inward = instantiate(
            family, id="door", storey="ground", host="wall", offset_mm=1000, swing="in"
        )
        assert inward["swing"] == "in"
    if family.startswith("vrogum"):
        assert result.elements[1].product.status == "concept"
        assert not result.elements[1].product.published_dimensions


def test_old_example_remains_valid():
    example = Path(__file__).resolve().parents[1] / "examples/courtyard-house.json"
    assert len(Project.model_validate_json(example.read_text()).elements) == 35


def test_interior_must_not_run_into_window(project_data):
    project_data["elements"].append(
        {
            "kind": "wall",
            "id": "partition",
            "storey": "ground",
            "start": [1600, 0],
            "end": [1600, 4000],
            "thickness_mm": 120,
            "height_mm": 2800,
            "role": "interior",
        }
    )
    report = check_layout(Project.model_validate(project_data))
    assert not report["valid"]
    assert any(
        i["code"] == "opening_conflict" and i["opening"] == "window" for i in report["issues"]
    )
    project_data["elements"][-1]["start"] = [3000, 0]
    project_data["elements"][-1]["end"] = [3000, 4000]
    report = check_layout(Project.model_validate(project_data))
    assert report["valid"]
    assert [i["code"] for i in report["issues"]] == ["free_end"]


def test_skew_partition_and_independent_wing_grid(project_data):
    project_data["elements"].append(
        {
            "kind": "wall",
            "id": "partition",
            "storey": "ground",
            "start": [3500, 500],
            "end": [4500, 1500],
            "thickness_mm": 120,
            "height_mm": 2800,
            "role": "interior",
        }
    )
    assert any(
        i["code"] == "off_grid"
        for i in check_layout(Project.model_validate(project_data))["issues"]
    )
    project_data["elements"][-1]["grid_angle_deg"] = 45
    assert check_layout(Project.model_validate(project_data))["valid"]


@pytest.mark.parametrize("change", [{"row_ratios": [1]}, {"sash_mm": 190}, {"recess_mm": 250}])
def test_impossible_opening_details_rejected(change, project_data):
    project_data["elements"][1].update(change)
    if "sash_mm" in change:
        project_data["elements"][1]["width_mm"] = 400
    with pytest.raises(ValueError):
        Project.model_validate(project_data)


def test_balcony_invalid_frame_rejected(project_data):
    project_data["elements"].append(
        instantiate(
            "danish-steel-balcony-frederiksberg",
            id="balcony",
            storey="ground",
            deck_mm=100,
            frame_height_mm=80,
        )
    )
    with pytest.raises(ValueError, match="deck"):
        Project.model_validate(project_data)
