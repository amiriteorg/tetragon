"""A public design fixture for the requested wall, joinery and balcony families."""

from pathlib import Path

from tetragon.families import instantiate
from tetragon.models import Project


def showcase():
    elements = []
    windows = [
        "idealcombi-futura-plus-window",
        "unikfunkis-tap48-window",
        "vrogum-timber-window-concept",
        "unikfunkis-tap48-window",
    ]
    doors = [
        "idealcombi-frame-ic-balcony-door",
        "unikfunkis-tap48-balcony-door",
        "vrogum-balcony-door-concept",
        "idealcombi-frame-ic-balcony-door",
    ]
    styles = ["frederiksberg", "norrebro", "vesterbro", "osterbro"]
    for i, thickness in enumerate((360, 480, 600, 700)):
        x = i * 6500
        host = f"wall_{thickness}"
        elements.extend(
            [
                instantiate(
                    f"masonry-{thickness}",
                    id=host,
                    name=f"{thickness} mm masonry",
                    storey="first",
                    start=[x, 0],
                    end=[x + 5500, 0],
                    height_mm=3000,
                    role="exterior",
                ),
                instantiate(windows[i], id=f"window_{i}", storey="first", host=host, offset_mm=500),
                instantiate(doors[i], id=f"door_{i}", storey="first", host=host, offset_mm=3200),
                instantiate(
                    f"danish-steel-balcony-{styles[i]}",
                    id=f"balcony_{i}",
                    name=styles[i].title() + " inspired balcony",
                    storey="first",
                    origin=[x + 5000, -thickness / 2],
                    rotation_deg=180,
                ),
            ]
        )
    return Project.model_validate(
        {
            "id": "family-showcase",
            "name": "Tetragon · walls, joinery and balconies",
            "storeys": [
                {"id": "first", "name": "Display level", "elevation_mm": 3000, "height_mm": 3000}
            ],
            "elements": elements,
            "drawings": [
                {
                    "id": "frederiksberg_detail",
                    "title": "Frederiksberg-inspired balcony / IdealCombi · detail",
                    "kind": "elevation",
                    "axis": "y",
                    "direction": -1,
                    "scale": 20,
                    "paper": "A3",
                    "detail": "architectural",
                    "element_ids": ["wall_360", "window_0", "door_0", "balcony_0"],
                },
                {
                    "id": "showcase_plan",
                    "title": "Family plan · 360 / 480 / 600 / 700 mm",
                    "kind": "plan",
                    "axis": "z",
                    "position_mm": 4200,
                    "scale": 50,
                    "paper": "A1",
                    "detail": "architectural",
                },
                {
                    "id": "showcase_facade",
                    "title": "Joinery and four inspired balcony styles",
                    "kind": "elevation",
                    "axis": "y",
                    "direction": -1,
                    "scale": 50,
                    "paper": "A1",
                    "detail": "architectural",
                },
                {
                    "id": "showcase_section",
                    "title": "Balcony / facade section",
                    "kind": "section",
                    "axis": "x",
                    "position_mm": 3500,
                    "scale": 50,
                    "paper": "A3",
                    "detail": "architectural",
                },
            ],
            "notes": "Synthetic family showcase. Manufacturer references identify published facts separately from assumed order/section dimensions. Balcony anchorage, loads and fabrication details are not engineered.",
        }
    )


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "examples/family-showcase.json"
    path.write_text(showcase().model_dump_json(indent=2) + "\n")
    print(path)
