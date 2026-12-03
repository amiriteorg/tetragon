"""Reproducible generic Danish joinery fixture. No site/supplier measurements claimed."""

from pathlib import Path

from tetragon.families import instantiate
from tetragon.models import Project


def showcase():
    banks = [
        (
            "windows",
            0,
            [
                ("dk-one-fag-small-pane", "1 fag · småsprosset"),
                ("dk-two-fag-small-pane", "2 fag · småsprosset"),
                ("dk-three-fag-asymmetric", "3 fag · 1:2:1"),
                ("dk-dannebrog-lower-sprosser", "Dannebrog · nedre sprosser"),
            ],
        ),
        (
            "doors",
            5000,
            [
                ("dk-unequal-glazed-door", "Glasdør · 2:1 + overlys"),
                ("dk-double-panel-door", "Fyldningsdør · 1:1"),
                ("dk-unequal-panel-door", "Fyldningsdør · 2:1"),
            ],
        ),
    ]
    elements, drawings = [], []
    for bank, y, families in banks:
        host = "wall_" + bank
        ids, labels, x = [host], [], 600
        for i, (family, label) in enumerate(families):
            id = f"{bank}_{i + 1}"
            spec = instantiate(
                family,
                id=id,
                name=label,
                storey="display",
                host=host,
                offset_mm=x,
                recess_mm=80,
                display_color="#e8e9e5",
            )
            if bank == "windows":
                spec["sill_mm"] = 800
            elements.append(spec)
            ids.append(id)
            labels.append(
                dict(
                    id="label_" + id,
                    kind="note",
                    text=label,
                    font_mm=3,
                    points=[[x + spec["width_mm"] / 2, y, -220]],
                )
            )
            x += spec["width_mm"] + 600
        elements.append(
            dict(
                id=host,
                kind="wall",
                storey="display",
                start=[0, y],
                end=[x, y],
                height_mm=3000,
                thickness_mm=480,
                role="exterior",
                material="Rendered masonry",
                display_color="#e8e6e1",
            )
        )
        common = dict(
            detail="architectural",
            paper="A3",
            scale=25,
            element_ids=ids,
            status="Generiske koncepter · ikke opmålt",
            drawn_by="Tetragon",
            presentation=dict(
                wall_color="#efefec",
                joinery_color="#ededeb",
                glass_color="#d4e0e2",
                surface_patterns=False,
                glazing_shading=False,
                show_scale_bar=True,
            ),
        )
        drawings.append(
            dict(
                **common,
                id=bank + "_facade",
                kind="elevation",
                axis="y",
                direction=-1,
                title="Vinduer" if bank == "windows" else "Døre",
                sheet_number="J-01" if bank == "windows" else "J-02",
                annotations=labels,
            )
        )
        if bank == "doors":
            drawings.append(
                dict(
                    **common,
                    id="doors_plan",
                    kind="plan",
                    axis="z",
                    position_mm=1100,
                    title="Døre · udadgående",
                    sheet_number="J-03",
                )
            )
    return Project.model_validate(
        dict(
            id="danish-joinery-showcase",
            name="Tetragon · danske vinduer og døre",
            storeys=[dict(id="display", name="Eksempelniveau", elevation_mm=0, height_mm=3000)],
            elements=elements,
            drawings=drawings,
            notes="Synthetic generic joinery study. Applied bars are not true divided lights. No supplier performance, hardware, survey or regulatory compliance is established.",
        )
    )


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "examples/danish-joinery-showcase.json"
    path.write_text(showcase().model_dump_json(indent=2) + "\n")
    print(path)
