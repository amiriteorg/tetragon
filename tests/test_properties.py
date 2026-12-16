import json
import subprocess
import sys

import pytest

from tetragon import properties
from tetragon.library import family_schema
from tetragon.models import Project
from tetragon.storage import Workspace


@pytest.fixture
def records(project_data):
    window = project_data["elements"][1]
    project_data["elements"] += [
        dict(window, id="window2", offset_mm=3000, name="W2"),
        dict(window, id="wide", offset_mm=4300, width_mm=1400),
        {
            "kind": "wall",
            "id": "cross",
            "storey": "ground",
            "start": [3000, -2000],
            "end": [3000, 0],
            "height_mm": 3000,
            "thickness_mm": 200,
            "trim_by": ["wall"],
        },
    ]
    return Project.model_validate(project_data).model_dump(mode="json")


def schemas():
    return {kind: family_schema(kind) for kind in ("wall", "window", "door")}


def rows(groups):
    return {row["key"]: (group, row) for group, members in groups for row in members}


def test_palette_shows_instance_values_in_revits_groups(records):
    elements = records["elements"]
    window = next(e for e in elements if e["id"] == "window")
    groups = properties.palette(
        [window], schemas(), records["storeys"], {"window": {"volume_m3": 0.2}}
    )
    assert [g for g, _ in groups] == ["Constraints", "Dimensions", "Identity Data", "Phasing"]
    found = rows(groups)
    assert found["sill_mm"][1]["label"] == "Sill Height" and found["sill_mm"][1]["value"] == 900
    assert found["head_height"][1]["value"] == 2400 and found["head_height"][1]["editable"]
    assert found["storey"][1]["label"] == "Level" and not found["storey"][1]["editable"]
    assert found["host"][1]["value"] == "wall" and not found["host"][1]["editable"]
    assert found["name"][0] == "Identity Data" and found["name"][1]["label"] == "Mark"
    assert found["id"][1]["value"] == "window" and found["volume"][1]["value"] == 0.2
    # Width and height are the type's, as in Revit: they are in Type Properties.
    assert "width_mm" not in found
    wall = next(e for e in elements if e["id"] == "wall")
    found = rows(properties.palette([wall], schemas(), records["storeys"]))
    assert found["storey"][1]["label"] == "Base Constraint" and found["storey"][1]["editable"]
    assert found["height_mm"][1]["label"] == "Unconnected Height"
    assert found["start"][1]["editable"] and found["base_mm"][1]["label"] == "Base Offset"


def test_palette_marks_mixed_values_and_shows_only_shared_rows_for_mixed_kinds(records):
    elements = records["elements"]
    windows = [e for e in elements if e["kind"] == "window"]
    found = rows(properties.palette(windows, schemas(), records["storeys"]))
    assert found["sill_mm"][1]["value"] == 900 and not found["sill_mm"][1]["mixed"]
    assert found["offset_mm"][1]["mixed"] and found["offset_mm"][1]["value"] is None
    assert found["name"][1]["mixed"]
    assert "id" not in found
    assert properties.category(windows) == "Windows (3)"
    mixed = properties.palette(elements, schemas(), records["storeys"])
    assert set(rows(mixed)) == {"storey", "name"}
    assert properties.category(elements) == "Common (5)"


def test_edits_set_values_and_head_height_moves_the_sill(records):
    window = next(e for e in records["elements"] if e["id"] == "window")
    (moved,) = properties.edited([window], properties.HEAD_HEIGHT, 2200)
    assert moved["sill_mm"] == 700 and moved["height_mm"] == window["height_mm"]
    (named,) = properties.edited([window], "name", "W1")
    assert named["name"] == "W1" and window["name"] != "W1"


def test_a_phase_set_in_properties_is_set_on_what_the_element_hosts(records):
    """Phase Demolished set on a wall in Properties demolishes its windows with it, as Revit's
    Demolish does: a window doesn't stand in a wall that is gone."""
    elements = records["elements"]
    wall = next(e for e in elements if e["id"] == "wall")
    hosted = {e["id"] for e in elements if e.get("host") == "wall"}
    out = properties.edited([wall], "phase_demolished", "new", elements)
    assert hosted and {e["id"] for e in out} == {"wall"} | hosted
    assert all(e["phase_demolished"] == "new" for e in out)
    (created,) = properties.edited([wall], "phase_created", "existing", elements)
    assert created["id"] == "wall" and created["phase_created"] == "existing"
    with pytest.raises(ValueError, match="Phase demolished is none or new"):
        properties.edited([wall], "phase_demolished", "existing", elements)
    # A type switch keeps each instance's phase: the Type Selector doesn't demolish.
    gone = [dict(e, phase_demolished="new") if e["id"] == "wide" else e for e in elements]
    (switched,) = properties.switched(gone, ["window"], "wide")
    assert switched["width_mm"] == 1400 and "phase_demolished" not in switched


def test_types_are_listed_and_switched_keeping_each_instances_own_values(records):
    elements = records["elements"]
    assert properties.project_types(elements, "window") == [
        ("1200 x 1500 mm", "window", 2),
        ("1400 x 1500 mm", "wide", 1),
    ]
    (switched,) = properties.switched(elements, ["wide"], "window")
    assert switched["width_mm"] == 1200 and switched["offset_mm"] == 4300
    rows_ = rows(properties.type_rows(switched, schemas()["window"]))
    assert rows_["width_mm"][1]["label"] == "Width" and "offset_mm" not in rows_
    assert properties.with_type(elements, ["window", "window2"], {"width_mm": 1000}) == [
        dict(e, width_mm=1000) for e in elements if e["id"] in ("window", "window2")
    ]


def test_a_walls_structure_is_edited_from_type_properties():
    """Revit's Structure › Edit…: a wall's layers and a stacked wall's parts are type
    parameters Type Properties opens an editor for; its other records stay read-only."""
    wall = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0],
            "height_mm": 3000, "thickness_mm": 360,
            "stack": [{"height_mm": 1000, "thickness_mm": 480}, {"thickness_mm": 360}]}  # fmt: skip
    found = rows(properties.type_rows(wall, schemas()["wall"]))
    assert found["layers"][1]["editable"] and found["stack"][1]["editable"]
    assert found["stack"][1]["value"] == wall["stack"]
    assert not found["curtain"][1]["editable"] and not found["product"][1]["editable"]


def test_deleting_a_wall_takes_its_openings_and_its_trims(records):
    remove, changed = properties.deletion(records["elements"], ["wall"])
    assert remove == ["wall", "window", "window2", "wide"]
    assert [(e["id"], e["trim_by"]) for e in changed] == [("cross", [])]


def test_cli_lists_every_schema_and_restores_a_revision(tmp_path, project):
    ws = Workspace(tmp_path)
    ws.save(project)
    saved = ws.save(project.model_copy(update={"name": "Renamed"}), 0)

    def cli(*args):
        done = subprocess.run(
            [sys.executable, "-m", "tetragon.cli", "--workspace", str(tmp_path), *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(done.stdout)

    every = cli("family-schema")
    assert set(every) >= {"wall", "window", "door", "slab", "roof"}
    assert every["window"] == cli("family-schema", "window")
    restored = cli("restore", "test", "0", "--revision", str(saved.revision))
    assert restored["name"] == "Test building" and restored["revision"] == saved.revision + 1


def test_a_whole_stair_shows_revits_stair_properties():
    from tetragon import placing
    from tetragon.models import Slab
    from tetragon.stair_details import closed_stair_flight_parts

    levels = [
        {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
        {"id": "loft", "name": "Loft", "elevation_mm": 3000, "height_mm": 3000},
    ]
    project = {"storeys": levels, "elements": []}
    layout = placing.stair_layout(project, "ground", (1000, 500), [(1000, 2740), (-2000, 3230)])
    parts = []
    for run in layout["runs"]:
        run = dict(run)
        parts += closed_stair_flight_parts(
            run.pop("prefix"), run.pop("storey"), run.pop("origin_mm"), {}, **run
        )
    parts += [Slab.model_validate(s).model_dump(mode="json") for s in layout["landings"]]
    other = {"kind": "wall", "id": "w", "storey": "ground"}
    everything = parts + [other]
    assert properties.whole_stair(parts, everything) == "stair_1"
    assert properties.whole_stair(parts[:3], everything) is None  # not all of it
    assert properties.whole_stair(parts + [other], everything) is None
    rows = {row["label"]: row["value"] for _, group in properties.stair_palette(parts, levels)
            for row in group}  # fmt: skip
    assert rows["Base Level"] == "Ground" and rows["Top Level"] == "Loft"
    assert rows["Actual Number of Risers"] == 17 and rows["Actual Riser Height"] == 176.5
    assert rows["Actual Tread Depth"] == 280 and rows["Actual Run Width"] == 980
    assert (rows["Runs"], rows["Landings"], rows["Desired Stair Height"]) == (2, 1, 3000)
    # A stair element shows the same.
    stair = placing.stair_record(layout)
    assert properties.is_stair([stair], [stair, other]) and not properties.is_stair([other], [])
    same = {row["label"]: row["value"] for _, group in properties.stair_palette([stair], levels)
            for row in group}  # fmt: skip
    assert same == rows


def test_a_roof_by_footprint_shows_its_footprint_gables_and_slope_breaks(project_data):
    """An outline roof is Revit's roof by footprint: its outline and gables are where it is
    (the instance's), its slopes and slope breaks are its type's."""
    from tetragon.element_fields import same_type

    roof = {
        "kind": "roof", "id": "roof", "storey": "ground", "roof_type": "outline",
        "outline": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "gable_edges": [1, 3],
        "profile": [[1000, 2500]], "eaves_mm": 3000, "pitch_deg": 20, "overhang_mm": 0,
        "length_mm": 1, "width_mm": 1,
    }  # fmt: skip
    project_data["elements"] = [roof]
    (record,) = Project.model_validate(project_data).model_dump(mode="json")["elements"]
    found = rows(properties.palette([record], {"roof": family_schema("roof")}, []))
    assert found["outline"][0] == "Constraints" and found["outline"][1]["label"] == "Footprint"
    assert found["gable_edges"][1]["label"] == "Edges Not Defining Slope"
    types = rows(properties.type_rows(record, family_schema("roof")))
    assert types["profile"][0] == "Construction" and types["profile"][1]["label"] == "Slope Breaks"
    assert "outline" not in types and "gable_edges" not in types
    moved = dict(record, outline=[[0, 0], [8000, 0], [8000, 4000], [0, 4000]], gable_edges=[])
    assert same_type(record, moved)
    assert not same_type(record, dict(record, profile=[[1200, 2500]]))


def test_a_views_properties_are_revits_view_scale_detail_level_view_range_and_name():
    plan = {"title": "Ground plan", "kind": "plan", "axis": "z", "detail": "architectural"}
    project = {
        "storeys": [
            {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
            {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000},
        ],
        "drawings": [
            dict(plan, id="plan", position_mm=1200),
            dict(plan, id="plan_1", title="First", position_mm=4200),
        ],
    }
    plan = project["drawings"][1]  # "First", cut at 4200, 1200 above its level
    groups = dict(properties.view_palette(plan, project))
    rows = {r["label"]: r for rows in groups.values() for r in rows}
    assert list(groups) == ["Graphics", "Extents", "Identity Data", "Phasing"]
    # Revit's Phase Filter and Phase, by their names
    assert rows["Phase"]["value"] == "new" and rows["Phase"]["editable"]
    assert rows["Phase"]["spec"]["labels"] == ["Existing", "New Construction"]
    assert rows["Phase Filter"]["value"] == "show_complete"
    assert "Show Previous + Demo" in rows["Phase Filter"]["spec"]["labels"]
    demolition = properties.view_edited(project, "plan_1", "phase_filter", "show_previous_demo")
    assert demolition["phase_filter"] == "show_previous_demo"
    assert properties.view_edited(project, "plan_1", "phase", "existing")["phase"] == "existing"
    with pytest.raises(ValueError, match="Existing or New Construction"):
        properties.view_edited(project, "plan_1", "phase", "later")
    with pytest.raises(ValueError, match="Show Previous"):
        properties.view_edited(project, "plan_1", "phase_filter", "show_some")
    assert rows["View Scale"]["value"] == 100 and "1 : 50" in rows["View Scale"]["spec"]["labels"]
    assert rows["Detail Level"]["value"] == "architectural"
    assert rows["Detail Level"]["spec"]["labels"] == ["Coarse", "Fine"]
    assert rows["Associated Level"]["value"] == "First" and not rows["Associated Level"]["editable"]
    assert rows["Cut Plane Offset"]["value"] == 1200 and rows["Cut Plane Offset"]["editable"]
    assert rows["View Name"]["value"] == "First" and not rows["Sheet Number"]["editable"]
    assert [r["label"] for r in groups["Extents"]] == [
        "Crop View", "Crop Region Visible", "Associated Level", "Cut Plane Offset", "View Depth",
        "Rotation on Sheet", "Scope Box",
    ]  # fmt: skip
    # A section has no view range to set, only its crop; an odd scale is offered as it is.
    section = {"id": "a", "title": "A", "kind": "section", "axis": "x", "scale": 75}
    groups = dict(properties.view_palette(section, project))
    assert [r["label"] for r in groups["Extents"]] == [
        "Crop View", "Crop Region Visible", "Scope Box",
    ]  # fmt: skip
    assert 75 in groups["Graphics"][0]["spec"]["values"]

    def edit(key, value, view="plan_1"):
        return properties.view_edited(project, view, key, value)

    assert edit("scale", 50)["scale"] == 50 and edit("detail", "outline")["detail"] == "outline"
    assert (
        edit("cut", "900")["position_mm"] == 3900 and edit("title", " Upper ")["title"] == "Upper"
    )
    for key, value, why in (
        ("cut", 3000, "stays within First: above 0, below 3000"),
        ("cut", 0, "stays within First"),
        ("scale", 0, "1 : 1 to 1 : 1000"),
        ("detail", "medium", "Coarse or Fine"),
        ("title", "Ground plan", "in use already"),
        ("crop", True, "no crop"),
    ):
        with pytest.raises(ValueError, match=why):
            edit(key, value)
    project["drawings"][1]["annotations"] = [
        {"id": "n", "kind": "note", "text": "Bath", "points": [[0, 0, 0]]}
    ]
    with pytest.raises(ValueError, match="annotations take Fine"):
        edit("detail", "outline")
    with pytest.raises(ValueError, match="Only a floor plan"):
        properties.view_edited(dict(project, drawings=[section]), "a", "cut", 100)


def test_crop_view_gives_a_view_revits_first_crop_region_round_the_model():
    from tetragon.models import Drawing

    plan = {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200}
    section = {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 3000}
    model = {"id": "m", "title": "Model", "kind": "axonometric", "axis": "z",
             "detail": "architectural", "presentation": {}}  # fmt: skip
    project = {"storeys": [], "drawings": [plan, section, model]}
    extent = (0, -150, 0, 6000, 150, 3000)  # xmin, ymin, zmin, xmax, ymax, zmax
    cropped = properties.view_edited(project, "plan", "crop_view", True, extent)
    assert cropped["crop_view"] and cropped["crop_region_mm"] == [-1000, -1150, 7000, 1150]
    Drawing.model_validate(cropped)
    shown = properties.view_edited(project, "aa", "crop_region_visible", True, extent)
    assert shown["crop_region_mm"] == [-1150, -1000, 1150, 4000]  # across (y) and z
    assert not shown.get("crop_view")
    kept = dict(cropped, crop_region_mm=[0, 0, 1000, 1000])
    again = properties.view_edited(dict(project, drawings=[kept]), "plan", "crop_view", False)
    assert again["crop_region_mm"] == [0, 0, 1000, 1000] and again["crop_view"] is False
    with pytest.raises(ValueError, match="no extent"):
        properties.view_edited(project, "plan", "crop_view", True)
    with pytest.raises(ValueError, match="section box"):
        properties.view_edited(project, "m", "crop_view", True, extent)
    assert "Extents" not in dict(properties.view_palette(model, project))


def test_a_plans_view_depth_and_underlay_are_its_view_range():
    """Revit's View Depth and Underlay for a plan: the palette offers them (the levels below
    as underlays), view_edited sets and clears them, and a section takes neither."""
    project = {
        "storeys": [
            {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
            {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000},
        ],
        "drawings": [{"id": "p", "title": "First", "kind": "plan", "axis": "z",
                      "position_mm": 4200},
                     {"id": "s", "title": "S", "kind": "section", "axis": "x"}],
    }  # fmt: skip
    plan = project["drawings"][0]
    rows = {r["key"]: r for _, group in properties.view_palette(plan, project) for r in group}
    assert rows["view_depth"]["value"] == 0 and rows["view_depth"]["editable"]
    assert rows["underlay"]["spec"]["labels"] == ["None", "Ground"]
    deep = properties.view_edited(project, "p", "view_depth", -1500)
    assert deep["view_depth_mm"] == -1500
    under = properties.view_edited(project, "p", "underlay", "ground")
    assert under["underlay"] == "ground"
    cleared = properties.view_edited({**project, "drawings": [under]}, "p", "underlay", "")
    assert "underlay" not in cleared
    with pytest.raises(ValueError, match="0 or less"):
        properties.view_edited(project, "p", "view_depth", 500)
    with pytest.raises(ValueError, match="a plan's"):
        properties.view_edited(project, "s", "underlay", "ground")
    from tetragon.view_tools import view_spec

    spec = view_spec({**plan, "view_depth_mm": -1500}, project)
    assert ((0, 0, 1), 3000 - 1500 - 1) in spec["clips"]
    spec = view_spec({**plan, "underlay": "ground"}, project)
    assert ((0, 0, 1), -1) in spec["clips"]  # down to the underlay's level
