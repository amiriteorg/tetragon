"""The saved family library: lineage, revisions, type/instance links and reuse across projects."""

import pytest

from tetragon.config import Settings
from tetragon.library import Family, FamilyLibrary, element_type, type_keys
from tetragon.models import Project
from tetragon.service import Tetragon
from tetragon.storage import ConflictError

WINDOW = {"width_mm": 1200, "height_mm": 1500, "frame_mm": 55, "columns": 2, "rows": 2}


@pytest.fixture
def service(tmp_path):
    return Tetragon(Settings(workspace=tmp_path, source_roots=()))


def house(service, pid="house", length=9000):
    service.create(pid, pid.capitalize())
    return service.apply(
        pid, 0,
        storeys=[{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        elements=[{
            "kind": "wall", "id": "front", "storey": "ground", "start": [0, 0],
            "end": [length, 0], "height_mm": 3000, "thickness_mm": 360,
        }],
    ).revision  # fmt: skip


def save(library, fid, parameters, kind="window", **extra):
    return library.save(Family(id=fid, name=fid.title(), kind=kind, parameters=parameters, **extra))


def elements(service, pid="house"):
    return {e.id: e.model_dump(mode="json") for e in service.workspace.load(pid).elements}


def test_records_without_the_new_fields_serialise_as_before(project_data, tmp_path):
    family = Family(id="plain", name="Plain", kind="window", parameters=WINDOW)
    assert set(family.model_dump(mode="json")) == {
        "schema_version", "id", "name", "kind", "revision", "parameters",
    }  # fmt: skip
    element = Project.model_validate(project_data).elements[1].model_dump(mode="json")
    assert "family_revision" not in element
    project_data["elements"][1]["family_revision"] = 0
    with pytest.raises(ValueError, match="needs its family"):
        Project.model_validate(project_data)
    project_data["elements"][1]["family"] = "plain"
    assert Project.model_validate(project_data).elements[1].family_revision == 0
    with pytest.raises(ValueError, match="family_revision"):
        Family(id="x", name="X", kind="window", parameters={"family_revision": 1})


def test_extends_stores_changes_and_pins_the_parent(service):
    library = service.families
    save(library, "base-window", WINDOW)
    child = save(library, "white-window", {"display_color": "#ffffff"}, extends="base-window")
    assert child.extends_revision == 0 and child.parameters == {"display_color": "#ffffff"}
    resolved = library.resolve("white-window")
    assert resolved["parameters"] == {**WINDOW, "display_color": "#ffffff"}
    assert [x["id"] for x in resolved["lineage"]] == ["white-window", "base-window"]
    listed = library.list()["custom"]["white-window"]
    assert listed["parameters"]["width_mm"] == 1200
    assert listed["own_parameters"] == {"display_color": "#ffffff"}

    # Saving the parent re-pins the child as a revision of its own, so an old child revision
    # still resolves to the parameters it had.
    save_update = Family(id="base-window", name="Base", kind="window",
                         parameters={**WINDOW, "frame_mm": 62})  # fmt: skip
    library.save(save_update, 0)
    assert library.load("white-window").revision == 1
    assert library.load("white-window").extends_revision == 1
    assert library.resolve("white-window")["parameters"]["frame_mm"] == 62
    assert library.resolve("white-window", 0)["parameters"]["frame_mm"] == 55
    assert [h["revision"] for h in library.history("white-window")] == [1, 0]

    preset = save(library, "casement-variant", {"columns": 3}, extends="danish-casement")
    assert preset.extends_revision is None
    assert library.resolve("casement-variant")["parameters"]["width_mm"] == 1188
    # A listed record saves back as it is, even over a preset that sets instance evidence.
    save(library, "stik-variant", {"columns": 3}, extends="dk-two-fag-stik")
    assert "evidence" in library.resolve("stik-variant")["parameters"]
    listed = library.list()["custom"]["stik-variant"]
    library.save(Family(**{k: v for k, v in listed.items() if k != "own_parameters"}), 0)


@pytest.mark.parametrize(
    "extends, message",
    [
        ("panel-door", "is a door"),
        ("nope", "Unknown family"),
    ],
)
def test_bad_parents_are_refused(service, extends, message):
    with pytest.raises(ValueError, match=message):
        save(service.families, "variant", {"columns": 1}, extends=extends)


def test_a_lineage_cannot_loop(service):
    library = service.families
    save(library, "a", WINDOW)
    save(library, "b", {"columns": 3}, extends="a")
    with pytest.raises(ValueError, match="extend itself"):
        library.save(Family(id="a", name="A", kind="window", parameters={}, extends="b"), 0)
    with pytest.raises(ValueError, match="cannot extend itself"):
        Family(id="a", name="A", kind="window", parameters={}, extends="a")


def test_restore_keeps_history(service):
    library = service.families
    save(library, "w", WINDOW)
    library.save(Family(id="w", name="W", kind="window", parameters={**WINDOW, "rows": 3}), 0)
    restored = library.restore("w", 0, 1)
    assert restored.revision == 2 and restored.parameters["rows"] == 2
    assert [h["revision"] for h in library.history("w")] == [2, 1, 0]
    with pytest.raises(ConflictError):
        library.restore("w", 1, 1)
    with pytest.raises(ValueError, match="no revision 9"):
        library.restore("w", 9, 2)


def test_a_dry_run_checks_a_save_and_writes_nothing(service):
    """save(dry_run=True): the record as it would be saved, its revision, whether it is new and
    the families that would be pinned to it, through the same checks; nothing on disk changes.
    restore and capture preview the same way."""
    library = service.families
    root = library.path("x").parent

    def files():
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    new = library.save(Family(id="base", name="Base", kind="window", parameters=WINDOW),
                       dry_run=True)  # fmt: skip
    assert new["dry_run"] and new["valid"] and new["creates"] and new["revision"] == 0
    assert new["family"]["parameters"] == WINDOW and new["rebased"] == []
    assert not library.path("base").exists()
    save(library, "base", WINDOW)
    save(library, "white", {"display_color": "#ffffff"}, extends="base")
    save(library, "whiter", {"frame_mm": 40}, extends="white")
    before = files()
    update = Family(id="base", name="Base", kind="window", parameters={**WINDOW, "frame_mm": 62})
    preview = library.save(update, 0, dry_run=True)
    assert (preview["creates"], preview["revision"]) == (False, 1)
    assert preview["rebased"] == ["white", "whiter"]  # the whole lineage below it
    assert update.revision == 0  # the record given is left as it was
    assert files() == before and library.load("base").revision == 0
    assert library.load("white").extends_revision == 0
    with pytest.raises(ConflictError):
        library.save(update, 5, dry_run=True)
    with pytest.raises(ConflictError, match="missing family"):
        library.save(Family(id="nope", name="N", kind="window", parameters=WINDOW), 0,
                     dry_run=True)  # fmt: skip
    with pytest.raises(ValueError, match="would extend itself"):
        library.save(Family(id="base", name="B", kind="window", parameters={},
                            extends="whiter"), 0, dry_run=True)  # fmt: skip
    library.save(update, 0)
    back = library.restore("base", 0, 1, dry_run=True)
    assert back["revision"] == 2 and back["family"]["parameters"]["frame_mm"] == 55
    assert library.load("base").revision == 1


def test_place_centres_openings_and_records_the_revision(service):
    revision = house(service)
    save(service.families, "w", WINDOW)
    placed = service.place_family("house", revision, "w", [
        {"id": "w1", "storey": "ground", "host": "front", "centre_mm": 1500, "sill_mm": 900},
        {"id": "w2", "storey": "ground", "host": "front", "at": [4500, 40], "sill_mm": 900},
        {"id": "w3", "storey": "ground", "host": "front", "offset_mm": 6600, "sill_mm": 900,
         "width_mm": 1000},
    ])  # fmt: skip
    assert placed["revision"] == revision + 1 and placed["placed"] == ["w1", "w2", "w3"]
    stored = elements(service)
    assert [stored[i]["offset_mm"] for i in ("w1", "w2", "w3")] == [900, 3900, 6600]
    assert stored["w1"]["family"] == "w" and stored["w1"]["family_revision"] == 0
    assert stored["w3"]["width_mm"] == 1000

    def refused(instances, message, **kwargs):
        with pytest.raises(ValueError, match=message):
            service.place_family("house", placed["revision"], "w", instances, **kwargs)

    base = {"storey": "ground", "host": "front", "sill_mm": 900}
    refused([{**base, "id": "x", "at": [4500, 400]}], "off front's centre line")
    refused([{**base, "id": "x", "centre_mm": 1, "offset_mm": 1}], "exactly one")
    refused([{**base, "id": "x"}], "exactly one")
    refused([{**base, "id": "w1", "centre_mm": 8000}], "already exists")
    # Validation is atomic: one overlapping window and nothing is saved.
    refused([{**base, "id": "ok", "centre_mm": 8200}, {**base, "id": "bad", "centre_mm": 1600}],
            "Overlapping")  # fmt: skip
    assert service.workspace.load("house").revision == placed["revision"]
    moved = service.place_family(
        "house", placed["revision"], "w", [{**base, "id": "w1", "centre_mm": 8300}], replace=True
    )
    assert elements(service)["w1"]["offset_mm"] == 7700 and moved["revision"] == revision + 2
    with pytest.raises(ConflictError):
        service.place_family("house", revision, "w", [{**base, "id": "y", "centre_mm": 8000}])


def test_preset_instances_keep_the_old_record_shape(service):
    revision = house(service)
    service.place_family("house", revision, "danish-casement", [
        {"id": "c1", "storey": "ground", "host": "front", "centre_mm": 2000, "sill_mm": 900},
    ])  # fmt: skip
    stored = elements(service)["c1"]
    assert stored["family"] == "danish-casement" and "family_revision" not in stored
    with pytest.raises(ValueError, match="windows and doors only"):
        service.place_family("house", revision + 1, "half-round-gutter", [
            {"id": "g", "storey": "ground", "path": [[0, 0, 2900], [9000, 0, 2900]], "at": [0, 0]},
        ])  # fmt: skip


def test_update_follows_the_family_and_keeps_overrides(service):
    revision = house(service)
    library = service.families
    save(library, "w", {**WINDOW, "display_color": "#ffffff"})
    base = {"storey": "ground", "host": "front", "sill_mm": 900}
    revision = service.place_family("house", revision, "w", [
        {**base, "id": "plain", "centre_mm": 1500},
        {**base, "id": "dark", "centre_mm": 4500, "display_color": "#222222"},
        {**base, "id": "narrow", "centre_mm": 7500, "width_mm": 900},
    ])["revision"]  # fmt: skip
    library.save(Family(id="w", name="W", kind="window",
                        parameters={**WINDOW, "display_color": "#f4f4f0", "frame_mm": 62}), 0)  # fmt: skip

    preview = service.update_family_instances("house", revision, "w", dry_run=True)
    assert not preview["applied"] and preview["revision"] == revision
    assert service.workspace.load("house").revision == revision
    report = {r["id"]: r for r in preview["instances"]}
    assert report["plain"]["updated"] == ["display_color", "frame_mm"]
    assert report["dark"]["updated"] == ["frame_mm"]
    assert report["dark"]["kept_overrides"] == ["display_color"]
    # The records it would save, for a client that saves them itself.
    records = {e["id"]: e for e in preview["elements"]}
    assert records["plain"]["frame_mm"] == 62 and records["dark"]["display_color"] == "#222222"
    assert {e["family_revision"] for e in records.values()} == {1}

    done = service.update_family_instances("house", revision, "w")
    assert done["applied"] and done["revision"] == revision + 1
    stored = elements(service)
    assert stored["plain"]["display_color"] == "#f4f4f0" and stored["plain"]["frame_mm"] == 62
    assert stored["dark"]["display_color"] == "#222222" and stored["dark"]["frame_mm"] == 62
    assert stored["narrow"]["width_mm"] == 900 and stored["narrow"]["offset_mm"] == 7050
    assert {stored[i]["family_revision"] for i in ("plain", "dark", "narrow")} == {1}
    again = service.update_family_instances("house", done["revision"], "w")
    assert not again["applied"] and {r["status"] for r in again["instances"]} == {"current"}
    with pytest.raises(ValueError, match="Built-in presets"):
        service.update_family_instances("house", done["revision"], "danish-casement")
    # A lost history file leaves its instances as they are, and says why.
    library.save(Family(id="w", name="W", kind="window", parameters=WINDOW), 1)
    library.history_path("w", 1).unlink()
    lost = service.update_family_instances("house", done["revision"], "w", dry_run=True)
    assert {r["status"] for r in lost["instances"]} == {"unknown_revision"}


def test_capture_and_link_existing_elements(service, project_data):
    revision = house(service)
    window = {"kind": "window", "storey": "ground", "host": "front", "sill_mm": 900,
              "width_mm": 1188, "height_mm": 1488, "depth_mm": 115, "frame_mm": 62,
              "mullion_mm": 45, "columns": 2, "rows": 3, "glass_mm": 24,
              "sill_projection_mm": 50, "material": "Painted timber / insulated glass",
              "name": "Kitchen window", "evidence": {"status": "estimated"}}  # fmt: skip
    revision = service.apply("house", revision, elements=[
        {**window, "id": "a", "offset_mm": 500},
        {**window, "id": "b", "offset_mm": 3000, "display_color": "#ffffff"},
    ]).revision  # fmt: skip

    captured = service.family_from_element("house", "a", "three-row", "Three rows",
                                           extends="danish-casement", tags=["heritage"])  # fmt: skip
    assert captured["parameters"] == {"rows": 3} and captured["extends"] == "danish-casement"
    assert service.workspace.load("house").revision == revision  # the project is untouched
    standalone = service.family_from_element("house", "a", "three-row-full", "Three rows full")
    assert {"host", "offset_mm", "sill_mm", "name", "evidence", "id"}.isdisjoint(
        standalone["parameters"]
    )
    assert standalone["parameters"]["rows"] == 3 and "glazing_bars" not in standalone["parameters"]

    linked = service.link_family("house", revision, "three-row", ["a", "b"])
    overrides = {r["id"]: r["overrides"] for r in linked["instances"]}
    assert overrides == {"a": [], "b": ["display_color"]}
    stored = elements(service)
    assert stored["b"]["family"] == "three-row" and stored["b"]["family_revision"] == 0
    assert stored["b"]["offset_mm"] == 3000 and stored["b"]["display_color"] == "#ffffff"
    with pytest.raises(ValueError, match="is a wall"):
        service.link_family("house", linked["revision"], "three-row", ["front"])


def test_usage_and_repeated_elements_span_the_workspace(service):
    library = service.families
    save(library, "w", WINDOW)
    for pid in ("one", "two"):
        revision = house(service, pid)
        service.place_family(pid, revision, "w", [
            {"id": f"{pid}-{i}", "storey": "ground", "host": "front", "centre_mm": 1000 + 2500 * i,
             "sill_mm": 600 + 100 * i, **({"width_mm": 900} if i == 2 else {})}
            for i in range(3)
        ])  # fmt: skip
    library.save(Family(id="w", name="W", kind="window", parameters={**WINDOW, "rows": 3}), 0)
    usage = library.usage()["families"]["w"]
    assert usage["instances"] == 6 and usage["behind"] == 6
    assert usage["projects"] == {"one": 3, "two": 3} and usage["source"] == "custom"
    assert library.usage("w", ["one"])["families"]["w"]["instances"] == 3
    assert library.get("w")["usage"]["instances"] == 6

    found = library.repeated(kinds=["window"])
    top = found["groups"][0]
    assert top["count"] == 4 and top["project_counts"] == {"one": 2, "two": 2}
    assert top["families_in_use"] == ["w"]
    assert top["matching_families"] == []  # the family has moved on to three rows
    assert found["group_count"] == 2  # sills and offsets never split a type; width does
    merged = library.repeated(kinds=["window"], ignore=["width_mm"])
    assert (
        merged["groups"][0]["count"] == 6
        and "width_mm" not in merged["groups"][0]["suggested_parameters"]
    )
    # A suggestion saves as a family that the group then matches.
    save(library, "suggested", top["suggested_parameters"])
    assert "suggested" in library.repeated(kinds=["window"])["groups"][0]["matching_families"]
    assert library.repeated(min_count=7)["groups"] == []
    with pytest.raises(ValueError, match="Unknown element kinds"):
        library.repeated(kinds=["staircase"])


def test_scans_skip_unreadable_projects(service, tmp_path):
    house(service, "one")
    house(service, "two")
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "project.json").write_text("{not json")
    walls = service.families.repeated(kinds=["wall"])["groups"]
    assert [(g["count"], g["projects"]) for g in walls] == [
        (2, {"one": ["front"], "two": ["front"]})
    ]
    assert service.families.usage() == {"families": {}}


def test_broken_lineage_is_reported_not_fatal(service, tmp_path):
    library = service.families
    save(library, "base", WINDOW)
    save(library, "child", {"rows": 3}, extends="base")
    library.path("base").unlink()
    listed = library.list()["custom"]
    assert "Unknown family: base" in listed["child"]["lineage_error"]


def test_type_keys_leave_placement_and_joins_to_the_instance():
    assert {"offset_mm", "sill_mm", "host", "family_revision"}.isdisjoint(type_keys("window"))
    assert {"start", "end", "trim_by", "cap_by", "party_wall"}.isdisjoint(type_keys("wall"))
    assert {"path", "gutter_outlets"}.isdisjoint(type_keys("gutter"))
    assert "profile" in type_keys("cornice") and "thickness_mm" in type_keys("wall")
    assert element_type({"kind": "window", "width_mm": 900})["columns"] == 2


def test_opening_schedule_parameters_leave_out_the_revision_link(service):
    from tetragon.documentation import opening_schedule

    revision = house(service)
    save(service.families, "w", WINDOW)
    service.place_family("house", revision, "w", [
        {"id": "w1", "storey": "ground", "host": "front", "centre_mm": 1500, "sill_mm": 900},
    ])  # fmt: skip
    item = opening_schedule(service.workspace.load("house"))["openings"][0]
    assert item["family"] == "w" and "family_revision" not in item["parameters"]


def test_library_lives_in_the_workspace(service, tmp_path):
    save(service.families, "w", WINDOW)
    assert (tmp_path / "_families" / "w.json").is_file()
    assert FamilyLibrary(service.workspace).load("w").saved_at
