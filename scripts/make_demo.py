"""Regenerate the public example. This is a designed test building, not a surveyed building."""

import json
from pathlib import Path

from tetragon.families import instantiate
from tetragon.models import Project


def demo():
    storeys = [
        {"id": "ground", "name": "Ground floor", "elevation_mm": 0, "height_mm": 3000},
        {"id": "first", "name": "First floor", "elevation_mm": 3000, "height_mm": 3000},
    ]
    elements = []
    for floor in storeys:
        s = floor["id"]
        elements.append(
            {
                "kind": "slab",
                "id": s + "_slab",
                "storey": s,
                "outline": [[-204, -204], [12204, -204], [12204, 8204], [-204, 8204]],
                "thickness_mm": 200,
                "base_mm": -200,
                "material": "Concrete",
            }
        )
        for name, start, end in [
            ("south", [0, 0], [12000, 0]),
            ("east", [12000, 204], [12000, 7796]),
            ("north", [12000, 8000], [0, 8000]),
            ("west", [0, 7796], [0, 204]),
        ]:
            wall = s + "_" + name
            elements.append(
                instantiate(
                    "brick-cavity-wall", id=wall, storey=s, start=start, end=end, height_mm=2800
                )
            )
            for i, offset in enumerate(
                [800, 4800, 9200] if name in ("south", "north") else [1500, 4700]
            ):
                if s == "ground" and name == "south" and i == 1:
                    elements.append(
                        instantiate(
                            "panel-door", id=wall + "_door", storey=s, host=wall, offset_mm=offset
                        )
                    )
                else:
                    elements.append(
                        instantiate(
                            "danish-casement",
                            id=wall + f"_window_{i}",
                            storey=s,
                            host=wall,
                            offset_mm=offset,
                            sill_mm=900,
                        )
                    )
        elements.append(
            instantiate(
                "masonry-cornice",
                id=s + "_cornice",
                storey=s,
                path=[[0, -204, 2700], [12000, -204, 2700]],
            )
        )
    elements.append(
        {
            "kind": "roof",
            "id": "roof",
            "storey": "first",
            "origin": [0, 0],
            "length_mm": 12000,
            "width_mm": 8000,
            "eaves_mm": 3000,
            "pitch_deg": 35,
            "material": "Terracotta tiles",
        }
    )
    for side, y in [("south", -450), ("north", 8450)]:
        elements.append(
            instantiate(
                "half-round-gutter",
                id=side + "_gutter",
                storey="first",
                path=[[-400, y, 2650], [12400, y, 2650]],
            )
        )
    drawings = [
        {
            "id": "ground_plan",
            "title": "Ground floor · cut +1.20 m",
            "kind": "plan",
            "axis": "z",
            "position_mm": 1200,
            "scale": 100,
        },
        {
            "id": "section_a",
            "title": "Section A–A",
            "kind": "section",
            "axis": "x",
            "position_mm": 6000,
            "scale": 100,
        },
        {
            "id": "south_elevation",
            "title": "South elevation",
            "kind": "elevation",
            "axis": "y",
            "direction": -1,
            "scale": 100,
        },
    ]
    return Project.model_validate(
        {
            "id": "demo",
            "name": "Tetragon · courtyard house study",
            "storeys": storeys,
            "elements": elements,
            "drawings": drawings,
            "notes": "Synthetic designed geometry for tests and onboarding. Not an as-built model or construction documentation.",
        }
    )


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "examples" / "courtyard-house.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(demo().model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n")
    print(path)
