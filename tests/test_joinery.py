import pytest

from tetragon.models import Door, Project, Window


def window(**changes):
    return Window.model_validate(
        dict(
            id="w",
            storey="ground",
            host="wall",
            offset_mm=0,
            width_mm=1800,
            height_mm=1800,
            columns=3,
            rows=2,
            sash_mm=25,
            **changes,
        )
    )


def door(**changes):
    return Door.model_validate(
        dict(
            id="d",
            storey="ground",
            host="wall",
            offset_mm=0,
            width_mm=1600,
            height_mm=2400,
            **changes,
        )
    )


def test_unequal_fag_and_per_pane_sprosser():
    from tetragon.opening_layout import window_panes

    w = window(
        column_ratios=[1, 2, 1],
        row_ratios=[2, 1],
        glazing_bars={"vertical": [0.5]},
        pane_overrides=[{"column": 1, "row": 1, "glazing_bars": {}}],
    )
    panes = window_panes(w.model_dump())
    assert [p["width_mm"] for p in panes[::2]] == [400, 800, 400]
    assert [p["x_mm"] for p in panes[::2]] == [60, 500, 1340]
    assert panes[3]["glazing_bars"]["vertical"] == []
    assert panes[0]["glazing_bars"]["vertical"] == [0.5]
    assert Window.model_validate_json(w.model_dump_json()) == w


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"column_ratios": [1, 2]}, "column_ratios"),
        ({"column_ratios": [1, 0.001, 1]}, "Sashes"),
        ({"glazing_bars": {"vertical": [0.6, 0.4]}}, "increasing"),
        ({"glazing_bars": {"horizontal": [0.5, 0.5]}}, "increasing"),
        ({"glazing_bars": {"vertical": [0.001]}}, "clearance"),
        ({"glazing_bars": {"vertical": [0.49, 0.51], "width_mm": 30}}, "clearance"),
        ({"glazing_bars": {"vertical": [0.5], "depth_mm": 50}}, "depth"),
        ({"pane_overrides": [{"column": 3, "row": 0}]}, "outside"),
        ({"pane_overrides": [{"column": 0, "row": 0}, {"column": 0, "row": 0}]}, "Duplicate"),
    ],
)
def test_invalid_window_layout_rejected(changes, message):
    with pytest.raises(ValueError, match=message):
        window(**changes)


def test_complexity_and_nonfinite_inputs_rejected():
    with pytest.raises(ValueError, match="128"):
        Window(
            id="w",
            storey="ground",
            host="wall",
            offset_mm=0,
            width_mm=30000,
            height_mm=30000,
            columns=12,
            rows=12,
            glazing_bars={"vertical": [0.5]},
        )
    with pytest.raises(ValueError):
        window(column_ratios=[1, float("nan"), 1])
    with pytest.raises(ValueError):
        window(glazing_bars={"vertical": [float("inf")]})


def test_unequal_leaves_and_fixed_sidelight_are_distinct():
    from tetragon.opening_layout import door_columns

    d = door(
        door_type="glazed",
        leaves=2,
        leaf_ratios=[2, 1],
        meeting_gap_mm=3,
        sidelight_width_mm=400,
        sidelight_side="left",
    )
    cols = door_columns(d.model_dump())
    assert [(c["role"], c["x_mm"], c["width_mm"]) for c in cols] == [
        ("sidelight", 60, 400),
        ("leaf", 460, 718),
        ("leaf", 1181, 359),
    ]
    assert Door.model_validate_json(d.model_dump_json()) == d
    assert door(leaves=2, leaf_ratios=[2, 1], meeting_gap_mm=3).leaves == 2


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"leaves": 2, "leaf_ratios": [1]}, "leaf_ratios"),
        ({"meeting_gap_mm": 3}, "two leaves"),
        ({"leaves": 2, "leaf_ratios": [0.01, 1]}, "panels"),
        ({"glazing_bars": {"vertical": [0.5]}}, "glazed"),
        ({"door_type": "glazed", "transom_glazing_bars": {"vertical": [0.5]}}, "transom"),
        (
            {
                "door_type": "glazed",
                "arch_rise_mm": 200,
                "transom_height_mm": 500,
                "transom_glazing_bars": {"vertical": [0.5]},
            },
            "arched",
        ),
    ],
)
def test_invalid_door_layout_rejected(changes, message):
    with pytest.raises(ValueError, match=message):
        door(**changes)


def test_schedule_exposes_layout_without_upgrading_evidence(project_data):
    from tetragon.documentation import opening_schedule

    project_data["elements"][1] = window(column_ratios=[1, 2, 1]).model_dump()
    p = Project.model_validate(project_data)
    before = p.model_dump_json()
    schedule = opening_schedule(p)
    assert p.model_dump_json() == before
    item = schedule["openings"][0]
    assert item["fag_count"] == 3
    assert item["column_clear_widths_mm"] == [400, 800, 400]
    assert item["evidence"]["status"] == p.elements[1].evidence.status == "design"
    assert item["parameter_evidence"] == {}
    assert "column_ratios" in item["unverified_parameters"]
    assert item["sill_above_finished_floor_mm"] == 900
    assert item["head_elevation_mm"] == 2700
    assert item["product"] is None


def test_legacy_empty_row_ratios_and_generic_presets():
    from tetragon.families import catalog, instantiate

    assert window(row_ratios=[]).row_ratios == []
    for name, defaults in catalog().items():
        if not name.startswith("dk-"):
            continue
        spec = instantiate(name, id="o", storey="ground", host="wall", offset_mm=0)
        opening = (Window if defaults["kind"] == "window" else Door).model_validate(spec)
        assert opening.evidence.status == "design"
        assert opening.product is None
