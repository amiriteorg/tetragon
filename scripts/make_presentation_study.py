"""Synthetic Danish apartment block demonstrating model-derived presentation output.

A synthetic composition. No as-built or supplier claim.
"""

import math
from pathlib import Path

from tetragon.families import instantiate
from tetragon.models import Project
from tetragon.stair_details import balcony_stair_parts


def study():
    proof = {
        "status": "design",
        "note": "Synthetic demonstration geometry; not a surveyed building.",
    }
    storeys = [
        {
            "id": "ground",
            "name": "Stuen",
            "elevation_mm": 900,
            "height_mm": 3000,
            "clear_height_mm": 2800,
        },
        {
            "id": "first",
            "name": "1. sal",
            "elevation_mm": 3900,
            "height_mm": 3000,
            "clear_height_mm": 2800,
        },
    ]
    for s in storeys:
        s["parameter_evidence"] = {
            k: proof
            for k in ("elevation_mm", "height_mm", "clear_height_mm", "finished_floor_offset_mm")
        }
    elements, rooms, drawings = [], [], []

    def add(kind, id, floor, **params):
        elements.append(
            {"kind": kind, "id": floor + "_" + id, "storey": floor, "evidence": proof, **params}
        )
        return floor + "_" + id

    def wall(id, floor, a, b, thickness=120, party=False, role="interior", **params):
        return add(
            "wall",
            id,
            floor,
            start=a,
            end=b,
            thickness_mm=thickness,
            height_mm=3000 if floor == "ground" and role == "exterior" else 2800,
            role=role,
            party_wall=party,
            material="Masonry - design",
            **params,
        )

    def door(id, floor, host, offset, width=850, **params):
        return add(
            "door",
            id,
            floor,
            host=host,
            offset_mm=offset,
            width_mm=width,
            height_mm=2100,
            depth_mm=100,
            frame_mm=50,
            material="Painted timber",
            **params,
        )

    def window(id, floor, host, offset, width=1200, height=1400, sill=900):
        return add(
            "window",
            id,
            floor,
            host=host,
            offset_mm=offset,
            width_mm=width,
            height_mm=height,
            sill_mm=sill,
            columns=2 if width > 1000 else 1,
            rows=1,
            frame_mm=55,
            sash_mm=35,
            depth_mm=128,
            recess_mm=110,
            external_sill={"projection_mm": 80, "thickness_mm": 40, "slope_deg": 8},
            parameter_evidence={"sill_mm": proof, "external_sill": proof},
            material="Timber / glazing",
        )

    def room(id, floor, name, x0, y0, x1, y1):
        rooms.append(
            {
                "id": floor + "_" + id,
                "storey": floor,
                "name": name,
                "outline": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
            }
        )

    for s in storeys:
        f = s["id"]
        add(
            "slab",
            "floor",
            f,
            outline=[[240, 240], [23760, 240], [23760, 9760], [240, 9760]],
            openings=(
                [
                    [[x + 4620, 5520], [x + 7380, 5520], [x + 7380, 8660], [x + 4620, 8660]]
                    for x in (0, 12000)
                ]
                if f == "first"
                else []
            ),
            thickness_mm=200,
            base_mm=-200,
            layers=[
                {"material": "Deck", "thickness_mm": 170},
                {"material": "Finish", "thickness_mm": 30},
            ],
            parameter_evidence={"thickness_mm": proof},
        )
        outer = {}
        for name, a, b in [
            ("south", [0, 0], [24000, 0]),
            ("east", [24000, 0], [24000, 10000]),
            ("north", [24000, 10000], [0, 10000]),
            ("west", [0, 10000], [0, 0]),
        ]:
            outer[name] = wall(name, f, a, b, 480, role="exterior")
        for bay in range(4):
            x = bay * 6000
            door(
                f"balcony_door_{bay}",
                f,
                outer["south"],
                x + 1500,
                1400,
                door_type="glazed",
                leaves=2,
                swing="out",
                recess_mm=110,
            )
            window(f"south_window_{bay}", f, outer["south"], x + 4500, 900, 1200, 1050)
            north_windows = (
                [(x + 650, 1200), (x + 2350, 900)]
                if bay % 2 == 0
                else [(x + 2750, 900), (x + 4200, 1200)]
            )
            for j, (wx, ww) in enumerate(north_windows):
                window(f"north_window_{bay}_{j}", f, outer["north"], 24000 - wx - ww, ww)
            balcony = instantiate(
                "danish-steel-balcony-vesterbro",
                id=f"{f}_balcony_{bay}",
                storey=f,
                origin=[x + 4300, -300],
                rotation_deg=180,
                width_mm=3600,
                projection_mm=1500,
                evidence=proof,
            )
            if f == "ground" and bay in (0, 3):
                # Front rail offsets follow the perimeter from the left post centre (x=20).
                balcony["railing_openings"] = [
                    {"edge": "front", "offset_mm": 2360, "width_mm": 940}
                ]
            elements.append(balcony)
            # Separate hollow joists support the individual deck boards at <= 600 mm.
            for j in range(1, 6):
                bx = x + 4300 - j * 600
                add(
                    "sweep",
                    f"balcony_{bay}_joist_{j}",
                    f,
                    path=[[bx, -306, -25], [bx, -1794, -25]],
                    profile=[[-25, -80], [25, -80], [25, 0], [-25, 0]],
                    profile_voids=[[[-21, -76], [21, -76], [21, -4], [-21, -4]]],
                    material="Steel balcony joist - design",
                )
        for side in ("east", "west"):
            window(side + "_window", f, outer[side], 2000 if side == "east" else 3600, 1300)
        wall("party_centre", f, [12000, 0], [12000, 10000], 240, party=True)
        for module in (0, 12000):
            tag = str(module)
            x = module
            wall("division_" + tag, f, [x + 6000, 0], [x + 6000, 5400], 240, party=True)
            wall("stair_front_" + tag, f, [x + 4500, 5400], [x + 7500, 5400], 240, party=True)
            for label, sx in [("left", 4500), ("right", 7500)]:
                host = wall(
                    "stair_" + label + tag, f, [x + sx, 5400], [x + sx, 10000], 240, party=True
                )
                door("entry_" + label + tag, f, host, 3500)
            if f == "ground":
                door(
                    "entrance_" + tag,
                    f,
                    outer["north"],
                    24000 - (x + 6550),
                    1100,
                    swing="out",
                    recess_mm=110,
                )
            else:
                window("landing_" + tag, f, outer["north"], 24000 - (x + 6550), 1100, 1800, 700)
            room("stair_room_" + tag, f, "Trapperum", x + 4620, 5520, x + 7380, 9760)
            for half in (0, 1):
                lo, hi = (0, 6000) if half == 0 else (6000, 12000)
                host = wall(f"living_{tag}_{half}", f, [x + lo, 4500], [x + hi, 4500])
                door(f"living_door_{tag}_{half}", f, host, 3400 if half == 0 else 1800)
                split = 2200 if half == 0 else 9800
                host = wall(f"bedroom_{tag}_{half}", f, [x + split, 4500], [x + split, 10000])
                door(f"bedroom_door_{tag}_{half}", f, host, 1000)
                b0, b1 = (2200, 4500) if half == 0 else (7500, 9800)
                bx0, bx1 = (2200, 3500) if half == 0 else (8500, 9800)
                wall(f"bath_front_{tag}_{half}", f, [x + bx0, 7800], [x + bx1, 7800])
                divider = 3500 if half == 0 else 8500
                host = wall(f"bath_side_{tag}_{half}", f, [x + divider, 7800], [x + divider, 10000])
                door(f"bath_door_{tag}_{half}", f, host, 500, 750)
                room(
                    f"living_{tag}_{half}",
                    f,
                    "Ophold / spisestue",
                    x + lo + 240,
                    240,
                    x + hi - 240,
                    4440,
                )
                r0, r1 = (240, 2140) if half == 0 else (9860, 11760)
                room(f"bed_{tag}_{half}", f, "Værelse", x + r0, 4560, x + r1, 9760)
                room(f"kitchen_{tag}_{half}", f, "Køkken", x + b0 + 60, 4560, x + b1 - 120, 7740)
                room(f"bath_{tag}_{half}", f, "Bad", x + bx0 + 60, 7860, x + bx1 - 60, 9760)
                h0, h1 = (3560, 4380) if half == 0 else (7620, 8440)
                room(f"hall_{tag}_{half}", f, "Entré", x + h0, 7860, x + h1, 9760)

    # Two return stairs, 18 equal risers, 250 mm goings and 1100 mm tread widths.
    # The floor opening includes the intermediate landing; top landings remain in the slab.
    for module in (0, 12000):
        tag = str(module)
        add(
            "slab",
            "stair_landing_" + tag,
            "ground",
            outline=[
                [module + 4620, 5520],
                [module + 7380, 5520],
                [module + 7380, 6660],
                [module + 4620, 6660],
            ],
            base_mm=1500 - 120,
            thickness_mm=120,
            material="Timber landing",
        )
        for flight in (0, 1):
            x = module + (4620 if flight == 0 else 6280)
            for i in range(8):
                y = 8660 - (i + 1) * 250 if flight == 0 else 6660 + i * 250
                z = flight * 1500 + (i + 1) * 3000 / 18
                a, b = (-25, 250) if flight else (0, 275)
                add(
                    "sweep",
                    f"stair_{tag}_{flight}_tread_{i}",
                    "ground",
                    path=[[x, y, z - 40], [x + 1100, y, z - 40]],
                    profile=[[a, 0], [b, 0], [b, 38], [b - 2, 40], [a + 2, 40], [a, 38]],
                    material="Timber stair tread",
                )
                add(
                    "slab",
                    f"stair_{tag}_{flight}_riser_{i}",
                    "ground",
                    outline=[
                        [x, y if flight else y + 230],
                        [x + 1100, y if flight else y + 230],
                        [x + 1100, y + 20 if flight else y + 250],
                        [x, y + 20 if flight else y + 250],
                    ],
                    base_mm=z - 3000 / 18,
                    thickness_mm=3000 / 18 - 40,
                    material="Timber stair riser",
                )
            ylast = 6660 if flight == 0 else 8640
            add(
                "slab",
                f"stair_{tag}_{flight}_last_riser",
                "ground",
                outline=[[x, ylast], [x + 1100, ylast], [x + 1100, ylast + 20], [x, ylast + 20]],
                base_mm=(flight + 1) * 1500 - 3000 / 18,
                thickness_mm=3000 / 18 - 40,
                material="Timber riser",
            )
            ycap = 6660 if flight == 0 else 8635
            add(
                "slab",
                f"stair_{tag}_{flight}_landing_nosing",
                "ground",
                outline=[[x, ycap], [x + 1100, ycap], [x + 1100, ycap + 25], [x, ycap + 25]],
                base_mm=(flight + 1) * 1500 - 40,
                thickness_mm=40,
                material="Timber landing nosing",
            )
            a, b = (
                ((8660, 3000 / 18), (6660, 1500))
                if flight == 0
                else ((6660, 1500 + 3000 / 18), (8660, 3000))
            )
            for side in (0, 1):
                sx = x + side * 1100
                add(
                    "sweep",
                    f"stair_stringer_{tag}_{flight}_{side}",
                    "ground",
                    path=[[sx, a[0], a[1]], [sx, b[0], b[1]]],
                    profile=[[-20, -210], [20, -210], [20, 0], [-20, 0]],
                    material="Timber stringer",
                )
                add(
                    "sweep",
                    f"stair_rail_{tag}_{flight}_{side}",
                    "ground",
                    path=[[sx, a[0], a[1] + 950], [sx, b[0], b[1] + 950]],
                    profile=[[-22, -22], [22, -22], [22, 22], [-22, 22]],
                    material="Timber handrail",
                )
                for i in range(19):
                    t = i / 18
                    y, z = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
                    add(
                        "sweep",
                        f"stair_baluster_{tag}_{flight}_{side}_{i}",
                        "ground",
                        path=[[sx, y, z], [sx, y, z + 950]],
                        profile=[[-6, -6], [6, -6], [6, 6], [-6, 6]],
                        material="Steel guard",
                    )
        # Guard along the upper landing above the lower flight and central stair well.
        for i in range(17):
            x = module + 4640 + i * 100
            add(
                "sweep",
                f"landing_guard_{tag}_{i}",
                "first",
                path=[[x, 8660, 0], [x, 8660, 1000]],
                profile=[[-6, -6], [6, -6], [6, 6], [-6, 6]],
                material="Steel guard",
            )
        add(
            "sweep",
            "landing_handrail_" + tag,
            "first",
            path=[[module + 4620, 8660, 1000], [module + 6260, 8660, 1000]],
            profile=[[-22, -22], [22, -22], [22, 22], [-22, 22]],
            material="Timber handrail",
        )

    # Loose furniture and fitted fixtures are explicit design objects in the example.
    # They use ordinary native solids, so plans/sections and mesh exports stay consistent.
    for s in storeys:
        f = s["id"]

        def block(id, x, y, w, d, z, h, material="Painted cabinet", floor=f):
            return add(
                "slab",
                "fixture_" + id,
                floor,
                outline=[[x, y], [x + w, y], [x + w, y + d], [x, y + d]],
                base_mm=z,
                thickness_mm=h,
                material=material,
            )

        for bay in range(4):
            x = bay * 6000
            left = bay % 2 == 0
            kx = x + (2320 if left else 3140)
            # Worktop and six visible cabinet divisions along the bedroom partition.
            for i in range(5):
                block(f"kitchen_{bay}_{i}", kx, 4660 + i * 600, 560, 590, 100, 740)
            block(f"worktop_{bay}", kx - 10, 4640, 600, 3020, 840, 35, "Stone worktop")
            # Compact basin, cistern and oval WC bowl; footprint kept clear of the door swing.
            bx = x + (2330 if left else 2630)
            block(f"cistern_{bay}", bx, 8000, 390, 180, 100, 700, "Ceramic")
            cx, cy = bx + 195, 8400
            outer = [
                [cx + 190 * math.cos(i * math.pi / 16), cy + 290 * math.sin(i * math.pi / 16)]
                for i in range(32)
            ]
            inner = [
                [cx + 120 * math.cos(i * math.pi / 16), cy + 200 * math.sin(i * math.pi / 16)]
                for i in range(32)
            ]
            add(
                "slab",
                f"fixture_wc_{bay}",
                f,
                outline=outer,
                openings=[inner],
                base_mm=310,
                thickness_mm=100,
                material="Ceramic",
            )
            block(f"basin_{bay}", bx + 500, 9200, 500, 420, 780, 100, "Ceramic")
            # Bed and pillows in the north-facing room, below the plan cut.
            bedx = x + (400 if left else 4000)
            block(f"bed_{bay}", bedx, 7100, 1600, 2100, 0, 370, "Timber bed")
            block(f"mattress_{bay}", bedx + 15, 7115, 1570, 2070, 370, 180, "Fabric")
            for i in range(2):
                block(f"pillow_{bay}_{i}", bedx + 80 + i * 780, 8650, 650, 420, 550, 90, "Fabric")
            block(f"table_{bay}", x + 3200, 1500, 1400, 850, 710, 40, "Timber dining table")
            for leg, (lx, ly) in enumerate(
                [(3250, 1550), (4500, 1550), (3250, 2250), (4500, 2250)]
            ):
                block(f"table_leg_{bay}_{leg}", x + lx, ly, 45, 45, 0, 710, "Timber table leg")
            for i in range(4):
                block(
                    f"chair_{bay}_{i}",
                    x + 3250 + (i % 2) * 800,
                    1080 + (i // 2) * 1350,
                    440,
                    430,
                    410,
                    40,
                    "Timber chair",
                )
            for chair in range(4):
                cx, cy = x + 3250 + (chair % 2) * 800, 1080 + (chair // 2) * 1350
                for leg, (lx, ly) in enumerate([(15, 15), (390, 15), (15, 380), (390, 380)]):
                    block(
                        f"chair_leg_{bay}_{chair}_{leg}",
                        cx + lx,
                        cy + ly,
                        35,
                        35,
                        0,
                        410,
                        "Timber chair leg",
                    )
                block(
                    f"chair_back_{bay}_{chair}",
                    cx,
                    cy + (0 if chair < 2 else 400),
                    440,
                    30,
                    450,
                    400,
                    "Timber chair back",
                )
            block(f"sofa_{bay}", x + 500, 3000, 2100, 850, 100, 350, "Fabric")
            block(f"sofa_back_{bay}", x + 500, 3700, 2100, 150, 450, 350, "Fabric")
        for bay in range(4):
            module = (bay // 2) * 12000
            half = bay % 2
            positions = {
                "living": [bay * 6000 + 1700, 1900],
                "bed": [module + (1190 if half == 0 else 10810), 6700],
                "kitchen": [module + (3650 if half == 0 else 8350), 7000],
                "bath": [module + (3000 if half == 0 else 9300), 9000],
                "hall": [module + (3970 if half == 0 else 8030), 8200],
            }
            for room_kind, point in positions.items():
                room_id = f"{f}_{room_kind}_{module}_{half}"
                next(r for r in rooms if r["id"] == room_id)["label_position"] = point
        for module in (0, 12000):
            room_item = next(r for r in rooms if r["id"] == f + "_stair_room_" + str(module))
            room_item["label_position"] = [module + 6000, 6100]
    add(
        "slab",
        "ceiling",
        "first",
        outline=[[240, 240], [23760, 240], [23760, 9760], [240, 9760]],
        base_mm=2800,
        thickness_mm=120,
        material="Plaster ceiling",
    )

    # Plinth walls and shallow basement openings are explicitly synthetic design choices.
    for name, a, b in [
        ("south", [0, 0], [24000, 0]),
        ("east", [24000, 0], [24000, 10000]),
        ("north", [24000, 10000], [0, 10000]),
        ("west", [0, 10000], [0, 0]),
    ]:
        id = add(
            "wall",
            "plinth_" + name,
            "ground",
            start=a,
            end=b,
            thickness_mm=480,
            height_mm=900,
            base_mm=-900,
            role="exterior",
            material="Concrete plinth",
        )
        if name == "north":
            for i, x in enumerate((1500, 9500, 13500, 21500)):
                window("basement_" + str(i), "ground", id, x, 1000, 400, 200)

    pitch = 30
    add(
        "roof",
        "roof",
        "first",
        origin=[-240, -240],
        length_mm=24480,
        width_mm=10480,
        eaves_mm=2800 + 150 / math.cos(math.radians(pitch)),
        pitch_deg=pitch,
        thickness_mm=150,
        overhang_mm=300,
        material="Terracotta - illustrative",
    )
    for side, y in [("south", -240), ("north", 10240)]:
        gy = y + (-330 if side == "south" else 330)
        gutter_rim = 2800 - 300 * math.tan(math.radians(pitch)) - 20
        elements.append(
            instantiate(
                "half-round-gutter",
                id="first_gutter_" + side,
                storey="first",
                path=[[-540, gy, gutter_rim], [24540, gy, gutter_rim]],
                evidence=proof,
            )
        )

    # Detailed timber treads and steelwork, with six equal rises to the balcony deck.
    stair_ids = {}
    for bay in (0, 3):
        x = bay * 6000 + 1000
        parts = balcony_stair_parts(f"ground_stair_{bay}", "ground", [x, -3200, -900], proof)
        elements.extend(parts)
        stair_ids[bay] = [e["id"] for e in parts]

    common = {
        "detail": "architectural",
        "show_balcony_dimensions": True,
        "paper": "A4",
        "scale": 100,
        "presentation": {"show_dimensions": True, "show_levels": True},
        "revision_label": "P02",
        "issue_date": "2026-11-16",
        "status": "Syntetisk eksempel - ikke opmålt / ikke til udførelse",
    }
    drawings.append(
        {
            **common,
            "id": "model",
            "title": "Boligblok med altaner",
            "kind": "axonometric",
            "axis": "z",
            "paper": "A3",
            "scale": 125,
            "sheet_number": "P-000",
        }
    )
    for i, s in enumerate(storeys):
        z = s["elevation_mm"] + 1200
        annotations = [
            {
                "id": "street",
                "kind": "street",
                "text": "EKSEMPELVEJ",
                "points": [[24000, 10500, z]],
                "font_mm": 4,
                "evidence": proof,
            }
        ]
        for n, x in enumerate((6000, 18000)):
            annotations.append(
                {
                    "id": "number_" + str(n),
                    "kind": "address",
                    "text": str(12 + n * 2),
                    "points": [[x, 10500, z]],
                    "font_mm": 3.5,
                    "evidence": proof,
                }
            )
        for j, (x, end, host) in enumerate(
            [
                (6000, 5400, "division_0"),
                (12000, 10000, "party_centre"),
                (18000, 5400, "division_12000"),
            ]
        ):
            annotations.append(
                {
                    "id": "party_" + str(j),
                    "kind": "party_line",
                    "boundary_type": "party_wall",
                    "host_wall_id": s["id"] + "_" + host,
                    "points": [[x, 0, z], [x, end, z]],
                    "text": "Boligadskillelse",
                    "font_mm": 2,
                    "offset_mm": [2, -4],
                    "evidence": proof,
                }
            )
        for enclosure in elements:
            if (
                enclosure["kind"] == "wall"
                and enclosure["storey"] == s["id"]
                and enclosure["id"].startswith(s["id"] + "_stair_")
            ):
                annotations.append(
                    {
                        "id": "party_" + enclosure["id"],
                        "kind": "party_line",
                        "boundary_type": "party_wall",
                        "host_wall_id": enclosure["id"],
                        "points": [[*enclosure["start"], z], [*enclosure["end"], z]],
                        "text": "Trapperumsadskillelse",
                        "font_mm": 1.7,
                        "rotation_deg": -90 if enclosure["start"][0] == enclosure["end"][0] else 0,
                        "offset_mm": [2, -3],
                        "evidence": proof,
                    }
                )
        annotations.append(
            {
                "id": "section_a",
                "kind": "section_marker",
                "text": "A",
                "points": [[10000, -2600, z], [10000, 10700, z]],
                "font_mm": 2.7,
                "evidence": proof,
            }
        )
        drawings.append(
            {
                **common,
                "id": "plan_" + s["id"],
                "title": s["name"] + " - plan med altaner",
                "kind": "plan",
                "axis": "z",
                "position_mm": z,
                "sheet_number": f"P-{101 + i}",
                "annotations": annotations,
                "paper": "A3",
                "scale": 75,
            }
        )
    for id, title, axis, direction in [
        ("balcony_facade", "Altanfacade", "y", -1),
        ("entrance_facade", "Indgangsfacade - Eksempelvej", "y", 1),
        ("gable", "Gavl", "x", 1),
    ]:
        drawings.append(
            {
                **common,
                "id": id,
                "title": title,
                "kind": "elevation",
                "axis": axis,
                "direction": direction,
                "sheet_number": "P-20" + str(len(drawings) - 2),
                "paper": "A3",
                "scale": 75,
            }
        )
    drawings.append(
        {
            **common,
            "id": "section",
            "title": "Snit A-A - gennem boliger",
            "kind": "section",
            "axis": "x",
            "position_mm": 10000,
            "scale": 75,
            "paper": "A3",
            "sheet_number": "P-301",
            "presentation": {"show_levels": True},
        }
    )
    drawings.append(
        {
            **common,
            "id": "stair_section",
            "title": "Snit B-B - trappe og dækgennembrud",
            "kind": "section",
            "axis": "x",
            "position_mm": 5200,
            "direction": -1,
            "scale": 50,
            "paper": "A3",
            "sheet_number": "P-302",
            "presentation": {"show_levels": True},
            "annotations": [
                {
                    "id": "stair_note",
                    "kind": "note",
                    "space": "paper",
                    "points": [[20, 42, 0]],
                    "text": "18 stigninger à 166,7 mm / grund 250 mm / trinbredde 1100 mm - projekteret eksempel",
                    "font_mm": 2.5,
                    "evidence": proof,
                }
            ],
        }
    )
    # Common facade heads follow the reference composition; 2300 mm is a design value.
    wall_specs = {e["id"]: e for e in elements if e["kind"] == "wall"}
    for opening in elements:
        if opening["kind"] not in ("window", "door"):
            continue
        host = wall_specs[opening["host"]]
        if host.get("role") == "exterior" and host["height_mm"] >= 2300:
            opening["height_mm"] = 2300 - opening.get("sill_mm", 0) - host.get("base_mm", 0)
            opening.setdefault("parameter_evidence", {})["height_mm"] = {
                "status": "design",
                "note": "Shared 2300 mm facade head, retaining each sill. Design choice inspired by the aligned heads in the reference booklet; not a measured height.",
            }
            if opening["kind"] == "door" and opening.get("door_type") == "glazed":
                opening["transom_height_mm"] = 300
                opening["parameter_evidence"]["transom_height_mm"] = proof
    project = Project.model_validate(
        {
            "id": "presentation-study",
            "name": "Tetragon - dansk boligblok / studie",
            "storeys": storeys,
            "elements": elements,
            "rooms": rooms,
            "drawings": drawings,
            "notes": "Synthetic geometry, not a reconstruction of any property. No cadastral claim. Internal return stairs and slab openings are modeled design assemblies; stair geometry is not a code or structural certification. Material coursing and colours are illustrative. Balcony/structural connections are not engineered.",
        }
    )
    from tetragon.balcony_documentation import detail_views
    from tetragon.models import Drawing
    from tetragon.rainwater import downpipe_details
    from tetragon.roof_details import eaves_details

    details = eaves_details(
        project, "first_roof", ["first_south", "first_north", "first_east", "first_west"]
    )
    project = Project.model_validate(
        {
            **project.model_dump(),
            "elements": [*project.model_dump()["elements"], *details],
        }
    )
    for side, setback in [("south", 255), ("north", -255)]:
        drain = downpipe_details(
            project, "first_gutter_" + side, [890, 24190], terrain_mm=0, setback_mm=setback
        )
        records = {e.id: e.model_dump(mode="json") for e in project.elements}
        records.update({e["id"]: e for e in drain})
        project = Project.model_validate(
            {**project.model_dump(), "elements": list(records.values())}
        )
    drawings = [
        {
            **common,
            "id": "eaves_detail",
            "title": "Gesims og muret taglukning - profil",
            "kind": "section",
            "axis": "x",
            "position_mm": 12000,
            "scale": 5,
            "paper": "A3",
            "sheet_number": "P-401",
            "presentation": {},
            "show_rooms": False,
            "element_ids": ["edge_first_roof_closure_low", "edge_first_roof_cornice_low"],
            "annotations": [
                {
                    "id": "roof_fit",
                    "kind": "note",
                    "space": "paper",
                    "points": [[20, 42, 0]],
                    "text": "Øvre skrå kant følger tagundersiden, 30°. Facade til venstre / inde til højre.",
                    "font_mm": 2.5,
                    "evidence": proof,
                },
                {
                    "id": "detail_scope",
                    "kind": "note",
                    "space": "paper",
                    "points": [[20, 49, 0]],
                    "text": "Kun gesims og muret lukning vist. Samlet tag og væg ses i snit A-A. Projekteret profil.",
                    "font_mm": 2.5,
                    "evidence": proof,
                },
                {
                    "id": "wall_width",
                    "kind": "dimension",
                    "points": [[12000, -240, 6700], [12000, 240, 6700]],
                    "offset_mm": [0, 12],
                    "font_mm": 2.5,
                    "evidence": proof,
                },
                {
                    "id": "projection",
                    "kind": "dimension",
                    "points": [[12000, -420, 6400], [12000, -240, 6400]],
                    "offset_mm": [0, 12],
                    "font_mm": 2.5,
                    "evidence": proof,
                },
                {
                    "id": "cornice_depth",
                    "kind": "dimension",
                    "points": [[12000, -240, 6400], [12000, -240, 6700]],
                    "offset_mm": [0, -45],
                    "font_mm": 2.5,
                    "evidence": proof,
                },
            ],
        }
    ]
    project.drawings.extend(Drawing.model_validate(d) for d in drawings)

    project.drawings.extend(
        Drawing.model_validate(d) for d in detail_views(project, "ground_balcony_0", 20)
    )
    for id, title, scale, selected, dimensions, note in [
        (
            "balcony_stair_section",
            "Altantrappe - snit og mål",
            20,
            [
                "ground_balcony_0",
                *stair_ids[0],
                *[e.id for e in project.elements if e.id.startswith("ground_balcony_0_joist_")],
            ],
            [
                ("total_rise", [1450, -3300, 0], [1450, -3300, 900], -10),
                ("going", [1450, -3200, 150], [1450, -2920, 150], 14),
            ],
            "6 stigninger à 150 mm / grund 280 mm / fri trinbredde 900 mm. Projekteret eksempel.",
        ),
        (
            "stair_tread_detail",
            "Trin, stødtrin og trinforkant",
            2,
            [
                "ground_stair_0_" + name
                for name in (
                    "tread_0",
                    "tread_0_rear",
                    "riser_0",
                    "left_tread_bearing_0",
                    "right_tread_bearing_0",
                )
            ],
            [
                ("nosing", [1450, -3225, 150], [1450, -3200, 150], -18),
                ("tread", [1450, -3275, 120], [1450, -3275, 150], -4),
            ],
            "30 mm trætrin / 25 mm trinforkant / 4 mm drænfuge. Bæringer ved trinsiderne.",
        ),
    ]:
        project.drawings.append(
            Drawing.model_validate(
                {
                    **common,
                    "id": id,
                    "title": title,
                    "kind": "section",
                    "axis": "x",
                    "position_mm": 1450,
                    "direction": 1,
                    "scale": scale,
                    "paper": "A3",
                    "sheet_number": "P-" + ("501" if scale == 20 else "502"),
                    "presentation": {},
                    "show_rooms": False,
                    "show_balcony_dimensions": False,
                    "element_ids": selected,
                    "annotations": [
                        {
                            "id": name,
                            "kind": "dimension",
                            "points": [a, b],
                            "offset_mm": [0, offset],
                            "evidence": proof,
                        }
                        for name, a, b, offset in dimensions
                    ]
                    + [
                        {
                            "id": "detail_note",
                            "kind": "note",
                            "space": "paper",
                            "points": [[20, 42, 0]],
                            "text": note,
                            "evidence": proof,
                        },
                        {
                            "id": "engineering_note",
                            "kind": "note",
                            "space": "paper",
                            "points": [[20, 49, 0]],
                            "text": "Samlinger og fastgørelser er illustrative og skal dimensioneres.",
                            "evidence": proof,
                        },
                    ],
                }
            )
        )
    # A restrained presentation palette; graphic floor finishes remain illustrative.
    for drawing in project.drawings:
        drawing.presentation = drawing.presentation.model_copy(
            update={
                "wall_color": "#ddd5c2",
                "roof_color": "#a56f58",
                "joinery_color": "#3d4843",
                "glass_color": "#c7d8d6",
                "accent_color": "#193d32",
                "show_scale_bar": True,
                "glazing_shading": True,
                "floor_patterns": drawing.kind == "plan" and drawing.element_ids is None,
            }
        )
    return project


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "examples/presentation-study.json"
    path.write_text(study().model_dump_json(indent=2) + "\n")
    print(path)
