"""CLI commands behind Studio's Families tab: they mirror the MCP family and batch tools."""

import json
import sys

import pytest

from tetragon.cli import main
from tetragon.families import catalog


def run(monkeypatch, capsys, workspace, *args):
    monkeypatch.setattr(sys, "argv", ["tetragon", "--workspace", str(workspace), *args])
    code = main()
    out = capsys.readouterr()
    return code, json.loads(out.out if code == 0 else out.err)


def write(path, data):
    path.write_text(json.dumps(data))
    return path


@pytest.fixture
def project(tmp_path, monkeypatch, capsys):
    code, _ = run(monkeypatch, capsys, tmp_path, "create", "house", "--name", "House")
    assert code == 0
    batch = {
        "elements": [
            {
                "kind": "wall",
                "id": "front",
                "storey": "ground",
                "start": [0, 0],
                "end": [6000, 0],
                "height_mm": 2800,
                "thickness_mm": 360,
            }
        ]
    }
    # A fresh project has no storey yet; load one in through the existing contract.
    data = json.loads((tmp_path / "house" / "project.json").read_text())
    data["storeys"] = [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 2800}]
    code, _ = run(
        monkeypatch,
        capsys,
        tmp_path,
        "load",
        str(write(tmp_path / "p.json", data)),
        "--revision",
        "0",
    )
    assert code == 0
    code, saved = run(
        monkeypatch, capsys, tmp_path, "apply", "house", str(write(tmp_path / "b.json", batch)),
        "--revision", "1",
    )  # fmt: skip
    assert code == 0 and saved["revision"] == 2
    return tmp_path


def test_families_output_is_unchanged_and_all_adds_custom(tmp_path, monkeypatch, capsys):
    code, builtins = run(monkeypatch, capsys, tmp_path, "families")
    assert code == 0 and builtins == catalog()
    code, listing = run(monkeypatch, capsys, tmp_path, "families", "--all")
    assert code == 0 and listing == {"builtins": catalog(), "custom": {}}


def test_family_schema_describes_fields_for_forms(tmp_path, monkeypatch, capsys):
    code, schema = run(monkeypatch, capsys, tmp_path, "family-schema", "window")
    assert code == 0 and schema["kind"] == "window"
    fields = {f["name"]: f for f in schema["fields"]}
    assert not {"id", "storey", "host", "evidence", "family"} & fields.keys()
    width = fields["width_mm"]
    assert width["type"] == "number" and width["unit"] == "mm" and width["required"]
    assert width["min"] == 0 and width["exclusive_min"] and width["label"] == "Width"
    assert fields["columns"] == {
        **fields["columns"],
        "type": "integer",
        "min": 1,
        "max": 12,
        "default": 2,
        "required": False,
    }
    assert fields["row_ratios"]["type"] == "list" and fields["row_ratios"]["nullable"]
    assert fields["row_ratios"]["items"]["type"] == "number"
    assert fields["offset_mm"]["placement"] and fields["sill_mm"]["placement"]
    assert not fields["width_mm"]["placement"]
    bars = {f["name"]: f for f in fields["glazing_bars"]["fields"]}
    assert bars["vertical"]["items"]["max"] == 1 and bars["vertical"]["items"]["exclusive_max"]
    assert fields["display_color"]["pattern"] == "^#[0-9a-fA-F]{6}$"
    assert all(f["description"] for f in schema["fields"] if f["name"] in ("width_mm", "frame_mm"))

    code, door = run(monkeypatch, capsys, tmp_path, "family-schema", "door")
    door = {f["name"]: f for f in door["fields"]}
    assert door["door_type"]["type"] == "enum" and door["door_type"]["values"] == [
        "panel",
        "glazed",
        "opening",
    ]
    code, balcony = run(monkeypatch, capsys, tmp_path, "family-schema", "balcony")
    balcony = {f["name"]: f for f in balcony["fields"]}
    assert balcony["soffit_fall_percent"]["unit"] == "%"
    assert balcony["continuous_railing"]["type"] == "bool"
    assert balcony["rotation_deg"]["unit"] == "deg" and balcony["origin"]["placement"]
    assert balcony["origin"]["default"] == [0, 0]
    code, wall = run(monkeypatch, capsys, tmp_path, "family-schema", "wall")
    layers = {f["name"]: f for f in wall["fields"]}["layers"]
    assert layers["default"] == [] and [f["name"] for f in layers["items"]["fields"]] == [
        "material",
        "thickness_mm",
    ]
    code, gutter = run(monkeypatch, capsys, tmp_path, "family-schema", "gutter")
    profile = {f["name"]: f for f in gutter["fields"]}["profile"]
    assert profile["required"] and profile["min_items"] == 3
    assert profile["items"]["type"] == "list" and profile["items"]["items"]["type"] == "number"

    code, error = run(monkeypatch, capsys, tmp_path, "family-schema", "staircase")
    assert code == 1 and "Unknown element kind" in error["error"]


def test_save_family_creates_then_updates_with_revision(tmp_path, monkeypatch, capsys):
    family = {
        "id": "heritage-window",
        "name": "Heritage window",
        "kind": "window",
        "parameters": {"width_mm": 1200, "height_mm": 1500, "rows": 3},
    }
    path = write(tmp_path / "family.json", family)
    code, saved = run(monkeypatch, capsys, tmp_path, "save-family", str(path))
    assert code == 0 and saved["revision"] == 0
    code, error = run(monkeypatch, capsys, tmp_path, "save-family", str(path))
    assert code == 1 and error["type"] == "ConflictError"
    code, saved = run(monkeypatch, capsys, tmp_path, "save-family", str(path), "--revision", "0")
    assert code == 0 and saved["revision"] == 1
    code, listing = run(monkeypatch, capsys, tmp_path, "families", "--all")
    assert listing["custom"]["heritage-window"]["revision"] == 1

    code, error = run(
        monkeypatch, capsys, tmp_path, "save-family",
        str(write(tmp_path / "b.json", {**family, "id": "danish-casement"})),
    )  # fmt: skip
    assert code == 1 and "built-in" in error["error"]
    code, error = run(
        monkeypatch, capsys, tmp_path, "save-family",
        str(write(tmp_path / "c.json", {**family, "id": "x", "parameters": {"host": "w"}})),
    )  # fmt: skip
    assert code == 1 and "Invalid family parameter: host" in error["error"]


def test_instantiate_family_with_parameters_and_validation(tmp_path, monkeypatch, capsys):
    params = write(tmp_path / "p.json", {"width_mm": 1400, "id": "w1"})
    code, element = run(
        monkeypatch, capsys, tmp_path, "instantiate-family", "danish-casement", "--parameters",
        str(params),
    )  # fmt: skip
    assert code == 0
    assert element["width_mm"] == 1400 and element["family"] == "danish-casement"
    assert element["kind"] == "window" and element["id"] == "w1"

    code, checked = run(
        monkeypatch, capsys, tmp_path, "instantiate-family", "danish-casement", "--validate"
    )
    assert code == 0 and checked["valid"] and checked["errors"] == []
    assert "host" not in checked["element"]  # stand-ins are not part of the instance

    bad = write(tmp_path / "bad.json", {"width_mm": -5, "frame_mm": 62})
    code, checked = run(
        monkeypatch, capsys, tmp_path, "instantiate-family", "danish-casement", "--parameters",
        str(bad), "--validate",
    )  # fmt: skip
    assert code == 0 and not checked["valid"]
    assert checked["errors"][0]["loc"] == ["width_mm"]
    assert "greater than 0" in checked["errors"][0]["msg"]

    cross = write(tmp_path / "cross.json", {"frame_mm": 700})
    code, checked = run(
        monkeypatch, capsys, tmp_path, "instantiate-family", "danish-casement", "--parameters",
        str(cross), "--validate",
    )  # fmt: skip
    assert checked["errors"] == [{"loc": [], "msg": "Frame must leave a positive opening"}]

    code, checked = run(
        monkeypatch, capsys, tmp_path, "instantiate-family", "masonry-cornice", "--validate"
    )
    assert checked["valid"], checked  # a sweep needs no path to check its profile

    code, error = run(monkeypatch, capsys, tmp_path, "instantiate-family", "nope")
    assert code == 1 and "Unknown family" in error["error"]
    kind = write(tmp_path / "k.json", {"kind": "door"})
    code, error = run(
        monkeypatch, capsys, tmp_path, "instantiate-family", "danish-casement", "--parameters",
        str(kind), "--validate",
    )  # fmt: skip
    assert code == 0 and not error["valid"]  # built-in presets let kind through to the check
    listing = write(tmp_path / "list.json", [1, 2])
    code, error = run(
        monkeypatch, capsys, tmp_path, "instantiate-family", "danish-casement", "--parameters",
        str(listing),
    )  # fmt: skip
    assert code == 1 and "JSON object" in error["error"]


def test_apply_upserts_and_removes_elements_under_revision(project, monkeypatch, capsys):
    code, element = run(monkeypatch, capsys, project, "instantiate-family", "danish-casement")
    window = {**element, "id": "w1", "storey": "ground", "host": "front", "offset_mm": 1000}
    batch = write(project / "batch.json", {"elements": [window], "notes": "Added w1"})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(batch), "--revision", "1")
    assert code == 1 and error["type"] == "ConflictError"
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(batch), "--revision", "2")
    assert code == 0 and saved["revision"] == 3 and saved["notes"] == "Added w1"
    stored = {e["id"]: e for e in saved["elements"]}["w1"]
    assert stored["family"] == "danish-casement" and stored["sill_mm"] == 900  # defaults filled

    # Host fit is checked against the project; the whole batch fails and nothing is written.
    wide = write(project / "wide.json", {"elements": [{**window, "offset_mm": 5500}]})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(wide), "--revision", "3")
    assert code == 1 and "extends past wall end" in error["error"]
    removal = write(project / "rm.json", {"remove_elements": ["w1"]})
    code, saved = run(
        monkeypatch, capsys, project, "apply", "house", str(removal), "--revision", "3"
    )
    assert (
        code == 0 and saved["revision"] == 4 and {e["id"] for e in saved["elements"]} == {"front"}
    )


@pytest.mark.parametrize(
    "batch, message",
    [
        ({"references": []}, "Unknown batch keys: references"),
        ({"rooms": [{"id": "hall", "name": "Hall"}]}, "validation error"),
        ({"storeys": [{"id": "attic", "name": "Attic"}]}, "validation error"),
        ([], "JSON object"),
        ({"remove_elements": "w1"}, "list of element IDs"),
        ({"remove_elements": ["ghost"]}, "unknown element IDs"),
        ({"notes": 4}, "notes must be a string"),
        ({"elements": [{"kind": "window", "id": "x"}]}, "validation error"),
    ],
)
def test_apply_rejects_malformed_batches(project, monkeypatch, capsys, batch, message):
    path = write(project / "batch.json", batch)
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "2")
    assert code == 1 and message in error["error"]


def test_apply_takes_rooms_as_a_schedule_renames_them(project, monkeypatch, capsys):
    hall = {"id": "hall", "name": "Hall", "storey": "ground",
            "outline": [[0, 0], [2000, 0], [2000, 3000], [0, 3000]]}  # fmt: skip
    path = write(project / "rooms.json", {"rooms": [hall]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "2")
    assert code == 0 and [r["name"] for r in saved["rooms"]] == ["Hall"]
    path = write(project / "rename.json", {"rooms": [dict(hall, name="Entrance")]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "3")
    assert code == 0 and [r["name"] for r in saved["rooms"]] == ["Entrance"]
    path = write(project / "lost.json", {"rooms": [dict(hall, id="loft", storey="attic")]})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "4")
    assert code == 1 and "unknown storey" in error["error"]


def test_apply_takes_grids_and_removes_them(project, monkeypatch, capsys):
    one = {"id": "grid_1", "name": "1", "start": [0, -1000], "end": [0, 6000]}
    two = dict(one, id="grid_2", name="2", start=[4000, -1000], end=[4000, 6000])
    path = write(project / "grids.json", {"grids": [one, two]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "2")
    assert code == 0 and [g["name"] for g in saved["grids"]] == ["1", "2"]
    path = write(project / "gone.json", {"remove_grids": ["grid_1"]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "3")
    assert code == 0 and [g["id"] for g in saved["grids"]] == ["grid_2"]
    path = write(project / "twice.json", {"grids": [dict(one, name="2")]})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "4")
    assert code == 1 and "Grid names must be unique" in error["error"]
    path = write(project / "none.json", {"remove_grids": ["grid_9"]})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "4")
    assert code == 1 and "unknown grid" in error["error"]


def test_apply_takes_room_separators_and_removes_them(project, monkeypatch, capsys):
    one = {"id": "separator_1", "storey": "ground", "start": [2000, 0], "end": [2000, 4000]}
    two = dict(one, id="separator_2", start=[2000, 4000], end=[5000, 4000])
    path = write(project / "lines.json", {"room_separators": [one, two]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "2")
    assert code == 0 and [r["id"] for r in saved["room_separators"]] == [one["id"], two["id"]]
    path = write(project / "gone.json", {"remove_room_separators": ["separator_1"]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "3")
    assert code == 0 and saved["room_separators"] == [two]
    path = write(project / "attic.json", {"room_separators": [dict(one, storey="attic")]})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "4")
    assert code == 1 and "unknown storey" in error["error"]
    path = write(project / "none.json", {"remove_room_separators": ["separator_9"]})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "4")
    assert code == 1 and "unknown room separator" in error["error"]


def test_apply_removes_rooms(project, monkeypatch, capsys):
    room = {"id": "kitchen", "name": "Kitchen", "storey": "ground",
            "outline": [[100, 100], [3000, 100], [3000, 3000], [100, 3000]]}  # fmt: skip
    path = write(project / "room.json", {"rooms": [room, dict(room, id="study", name="Study")]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "2")
    assert code == 0 and [r["id"] for r in saved["rooms"]] == ["kitchen", "study"]
    path = write(project / "gone.json", {"remove_rooms": ["kitchen"]})
    code, saved = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "3")
    assert code == 0 and [r["id"] for r in saved["rooms"]] == ["study"]
    path = write(project / "none.json", {"remove_rooms": ["kitchen"]})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "4")
    assert code == 1 and "unknown room" in error["error"]
    path = write(project / "bad.json", {"remove_rooms": "study"})
    code, error = run(monkeypatch, capsys, project, "apply", "house", str(path), "--revision", "4")
    assert code == 1 and "list of room IDs" in error["error"]


def test_apply_requires_a_revision(project, monkeypatch, capsys):
    path = write(project / "batch.json", {"notes": "x"})
    monkeypatch.setattr(
        sys, "argv", ["tetragon", "--workspace", str(project), "apply", "house", str(path)]
    )
    with pytest.raises(SystemExit) as exit:
        main()
    assert exit.value.code == 2
    assert "--revision" in capsys.readouterr().err


def test_validate_element_checks_one_record(tmp_path, monkeypatch, capsys):
    wall = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [0, 0.5]}
    code, checked = run(
        monkeypatch, capsys, tmp_path, "validate-element", str(write(tmp_path / "w.json", wall))
    )
    assert code == 0 and not checked["valid"]
    assert {"loc": ["height_mm"], "msg": "Field required"} in checked["errors"]
    good = {**wall, "end": [4000, 0], "height_mm": 2600, "role": "interior"}
    code, checked = run(
        monkeypatch, capsys, tmp_path, "validate-element", str(write(tmp_path / "g.json", good))
    )
    assert code == 0 and checked == {"valid": True, "errors": []}
    code, error = run(
        monkeypatch, capsys, tmp_path, "validate-element", str(write(tmp_path / "l.json", []))
    )
    assert code == 1 and "JSON object" in error["error"]


def test_library_commands_save_place_update_and_report(project, monkeypatch, capsys):
    """The library commands Studio's family browser runs: capture, place, update and audit."""
    family = write(project / "f.json", {
        "id": "white", "name": "White casement", "kind": "window",
        "extends": "danish-casement", "parameters": {"display_color": "#ffffff"},
    })  # fmt: skip
    code, saved = run(monkeypatch, capsys, project, "save-family", str(family))
    assert code == 0 and "extends_revision" not in saved  # a preset has no revisions
    instances = write(project / "i.json", [
        {"id": f"w{i}", "storey": "ground", "host": "front", "centre_mm": 1500 + 3000 * i,
         "sill_mm": 900} for i in range(2)
    ])  # fmt: skip
    code, placed = run(monkeypatch, capsys, project, "place-family", "house", "white",
                       str(instances), "--revision", "2")  # fmt: skip
    assert code == 0 and placed["revision"] == 3 and placed["placed"] == ["w0", "w1"]
    code, error = run(monkeypatch, capsys, project, "place-family", "house", "white",
                      str(write(project / "x.json", {"id": "x"})), "--revision", "3")  # fmt: skip
    assert code == 1 and "JSON list" in error["error"]

    code, captured = run(monkeypatch, capsys, project, "family-from-element", "house", "w1",
                         "white-copy", "--name", "Copy", "--extends", "white", "--tag", "dk")  # fmt: skip
    assert code == 0 and captured["parameters"] == {} and captured["tags"] == ["dk"]

    updated_family = write(project / "f2.json", {
        "id": "white", "name": "White casement", "kind": "window",
        "extends": "danish-casement", "parameters": {"display_color": "#f4f4f0"},
    })  # fmt: skip
    code, _ = run(monkeypatch, capsys, project, "save-family", str(updated_family),
                  "--revision", "0")  # fmt: skip
    code, usage = run(monkeypatch, capsys, project, "family-usage", "--family", "white")
    assert usage["families"]["white"]["behind"] == 2
    code, dry = run(monkeypatch, capsys, project, "update-family-instances", "house", "white",
                    "--revision", "3", "--dry-run", "--element", "w0")  # fmt: skip
    assert code == 0 and not dry["applied"] and [r["id"] for r in dry["instances"]] == ["w0"]
    code, done = run(monkeypatch, capsys, project, "update-family-instances", "house", "white",
                     "--revision", "3")  # fmt: skip
    assert done["applied"] and done["revision"] == 4

    code, linked = run(monkeypatch, capsys, project, "link-family", "house", "white-copy",
                       "w0", "--revision", "4")  # fmt: skip
    # white-copy stores nothing of its own and follows white's new colour, as w0 now does.
    assert code == 0 and linked["instances"] == [{"id": "w0", "overrides": []}]
    code, found = run(monkeypatch, capsys, project, "repeated-elements", "--project", "house",
                      "--kind", "window")  # fmt: skip
    assert found["groups"][0]["count"] == 2
    code, history = run(monkeypatch, capsys, project, "family-history", "white")
    assert [h["revision"] for h in history] == [1, 0]
    code, restored = run(monkeypatch, capsys, project, "restore-family", "white", "0",
                         "--revision", "1")  # fmt: skip
    assert restored["revision"] == 2 and restored["parameters"] == {"display_color": "#ffffff"}
    code, one = run(monkeypatch, capsys, project, "family", "white")
    assert one["source"] == "custom" and one["children"] == ["white-copy"]
