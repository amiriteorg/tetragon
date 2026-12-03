"""Synthetic building with floor build-ups, external sills and a reusable annotated sheet set."""

from pathlib import Path

from tetragon.documentation import standard_views
from tetragon.models import Project


def study():
    root = Path(__file__).resolve().parents[1]
    data = Project.model_validate_json(
        (root / "examples/courtyard-house.json").read_text()
    ).model_dump(mode="json")
    data.update(
        id="drawing-study",
        name="Tetragon - drawing and detail study",
        notes="Synthetic design fixture. All levels, profiles, street numbers and boundary locations are examples, not survey data.",
    )
    design = {
        "status": "design",
        "note": "Explicit synthetic demonstration parameter, not measured.",
    }
    for s in data["storeys"]:
        s["clear_height_mm"] = 2800
        s["parameter_evidence"] = {
            key: design
            for key in ("elevation_mm", "height_mm", "clear_height_mm", "finished_floor_offset_mm")
        }
    for e in data["elements"]:
        if e["kind"] == "slab":
            e["layers"] = [
                {"material": "Structural deck - example", "thickness_mm": 170},
                {"material": "Finish - example", "thickness_mm": 30},
            ]
            e["parameter_evidence"]["thickness_mm"] = design
        elif e["kind"] == "window":
            e["external_sill"] = {
                "projection_mm": 80,
                "thickness_mm": 40,
                "slope_deg": 8,
                "side_overhang_mm": 25,
                "embed_mm": 30,
            }
            e["parameter_evidence"].update(sill_mm=design, external_sill=design)
        elif e["kind"] == "wall":
            e["role"] = "exterior"
        elif e["kind"] == "cornice":
            # Reverse the path to project the profile outward from the south wall.
            e["path"] = list(reversed(e["path"]))
    for storey in data["storeys"]:
        data["elements"].append(
            {
                "id": storey["id"] + "_party",
                "kind": "wall",
                "storey": storey["id"],
                "start": [8000, 0],
                "end": [8000, 8000],
                "height_mm": 2800,
                "thickness_mm": 240,
                "role": "interior",
                "party_wall": True,
                "adjacent_property": "Synthetic dwelling B",
                "evidence": design,
            }
        )
    data["rooms"] = [
        {
            "id": s["id"] + "_" + label,
            "name": "Bolig " + label + " - example",
            "storey": s["id"],
            "outline": [[lo, 204], [hi, 204], [hi, 7796], [lo, 7796]],
            "label_position": [(lo + hi) / 2, 4800],
        }
        for s in data["storeys"]
        for label, lo, hi in [("A", 204, 7880), ("B", 8120, 11796)]
    ]
    project = Project.model_validate(data)
    data["drawings"] = standard_views(project, 50, "A2")
    for d in data["drawings"]:
        d.update(
            revision_label="P01",
            issue_date="2026-11-16",
            drawn_by="Tetragon",
            status="Synthetic study - no cadastral or as-built claim",
        )
        d["annotations"] = [
            {
                "id": "project_address",
                "kind": "address",
                "space": "paper",
                "points": [[18, 22, 0]],
                "text": "Eksempelvej 12A-12B - synthetic example",
                "evidence": design,
            }
        ]
        if d["kind"] in ("plan", "site"):
            d.setdefault("position_mm", 0)
            z = d["position_mm"]
            d["annotations"] += [
                {
                    "id": "street",
                    "kind": "street",
                    "points": [[3500, -2200, z]],
                    "text": "EKSEMPELVEJ",
                    "font_mm": 4,
                    "evidence": design,
                },
                {
                    "id": "number_a",
                    "kind": "address",
                    "points": [[2000, -800, z]],
                    "text": "12A",
                    "evidence": design,
                },
                {
                    "id": "number_b",
                    "kind": "address",
                    "points": [[10000, -800, z]],
                    "text": "12B",
                    "evidence": design,
                },
                {
                    "id": "party",
                    "kind": "party_line",
                    "boundary_type": "party_wall",
                    "points": [[8000, 8000, z], [8000, 0, z]],
                    "host_wall_id": ("first" if z > 3000 else "ground") + "_party",
                    "text": "Party-wall reference",
                    "offset_mm": [4, 18],
                    "evidence": design,
                },
                {
                    "id": "parcel",
                    "kind": "party_line",
                    "boundary_type": "parcel",
                    "points": [[-1500, -1500, z], [-1500, 9500, z], [13500, 9500, z]],
                    "text": "Parcel boundary reference",
                    "offset_mm": [3, 5],
                    "evidence": design,
                },
                {
                    "id": "section",
                    "kind": "section_marker",
                    "points": [[-500, 4000, z], [12500, 4000, z]],
                    "text": "B",
                    "evidence": design,
                },
                {
                    "id": "internal_dimension",
                    "kind": "dimension",
                    "points": [[204, 1500, z], [11796, 1500, z]],
                    "offset_mm": [0, 7],
                    "evidence": design,
                },
            ]
        else:
            if d["axis"] == "y":
                d["annotations"] += [
                    {
                        "id": "party",
                        "kind": "party_line",
                        "boundary_type": "party_wall",
                        "points": [[8000, 0, 0], [8000, 0, 5800]],
                        "host_wall_id": "ground_party",
                        "text": "Party-wall reference",
                        "offset_mm": [3, 0],
                        "evidence": design,
                    },
                    {
                        "id": "parcel",
                        "kind": "party_line",
                        "boundary_type": "parcel",
                        "points": [[-1500, 0, -500], [-1500, 0, 8500]],
                        "text": "Parcel boundary reference",
                        "offset_mm": [3, 0],
                        "evidence": design,
                    },
                    {
                        "id": "number_a",
                        "kind": "address",
                        "points": [[2000, 0, -800]],
                        "text": "12A",
                        "evidence": design,
                    },
                    {
                        "id": "number_b",
                        "kind": "address",
                        "points": [[10000, 0, -800]],
                        "text": "12B",
                        "evidence": design,
                    },
                ]
    for d in data["drawings"]:
        if d["kind"] != "site":
            d["annotations"] = [a for a in d["annotations"] if a.get("boundary_type") != "parcel"]
        else:
            d["annotations"] = [
                a
                for a in d["annotations"]
                if a["kind"] in ("street", "address") or a.get("boundary_type") == "parcel"
            ]
    return Project.model_validate(data)


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "examples/drawing-study.json"
    path.write_text(study().model_dump_json(indent=2) + "\n")
    print(path)
