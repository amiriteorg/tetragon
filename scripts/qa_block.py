"""The GUI QA's building (scripts/verify_live.FCMacro): one section of a Copenhagen-style
apartment block, as the QA's tools find it before they edit it.

Four storeys and a roof storey, 16 m along the street and 10 m deep, between two party walls.
A stairwell in the middle (a three-run stair to each floor, the street door and the courtyard
door on the ground floor) serves two flats a floor, each with a living room and bedroom to the
street and a kitchen, bath and hall to the courtyard; windows stand over each other floor to
floor. The roof storey sits under a 45° gable roof with two dormers each side and gutters on
both eaves; kitchens upstairs open onto courtyard balconies; a bike shed stands in the
courtyard, before a garden wall.

The ground floor is left for the QA to finish as a user would: the left flat's kitchen and
bath walls, kitchen window and bath door, both flats' floors, the stair to the first floor,
the right flat's bath walls (mirrored from the left), the first-floor left balcony, the shed's
roof and gutter, the garden wall's coping and a row of shed windows.

x runs along the street (west to east), y from the street (y = 0, the facade's centre line) to
the courtyard (y = 10000). Exterior walls run so that their outside is on their right (local
-y), as Tetragon's are. Standard library and tetragon.placing only: FreeCAD's Python runs it.
"""

from __future__ import annotations

from tetragon import placing

LENGTH, DEPTH = 16000.0, 10000.0
FACADE, PARTY, CORE, SPINE, PARTITION = 360.0, 360.0, 240.0, 180.0, 100.0
STOREY = 3000.0
LEVELS = (  # id, name, elevation, height
    ("ground", "Ground floor", 0.0, STOREY),
    ("first", "1st floor", 3000.0, STOREY),
    ("second", "2nd floor", 6000.0, STOREY),
    ("third", "3rd floor", 9000.0, STOREY),
    ("roof", "Roof storey", 12000.0, 4500.0),
)
CORE_X = (6620.0, 9380.0)  # the stairwell's walls: 2520 clear inside, for a three-run stair
SPINE_Y = 5000.0
FRONT = (4200.0, 11800.0)  # living room | bedroom, to the street
KITCHEN = (3000.0, 13000.0)  # kitchen | bath, to the courtyard
STREET_WINDOWS = (1400.0, 3400.0, 5400.0, 10600.0, 12600.0, 14600.0)  # centres
STAIR_START = (7230.0, 5000.0)  # the middle of the first riser, against the west core wall
# The stair's runs: north 8 risers, east 2 across the well's end, south the 7 that remain.
STAIR_PICKS = ((7230.0, 7240.0), (8000.0, 7730.0), (8770.0, 5280.0))
WELL = [[6740.0, 4900.0], [9260.0, 4900.0], [9260.0, 8320.0], [6740.0, 8320.0]]
DORMERS = (3400.0, 12600.0)  # centres, both slopes
DORMER_WIDTH = 2200.0
ROOF = {"eaves_mm": 1300.0, "pitch_deg": 45.0, "thickness_mm": 250.0, "overhang_mm": 300.0}
GUTTER = [[-60, 0], [-60, -90], [60, -90], [60, 0], [48, 0], [48, -78], [-48, -78], [-48, 0]]
SHED = (1000.0, 11500.0, 5000.0, 14000.0)  # the bike shed's corners (centre lines)


def wall(id, storey, start, end, thickness, height=STOREY, role="interior", **extra):
    return {"kind": "wall", "id": id, "storey": storey, "start": list(start), "end": list(end),
            "thickness_mm": thickness, "height_mm": height, "role": role, **extra}  # fmt: skip


def opening(kind, id, storey, host, offset, width, height, sill=0.0, **extra):
    return {"kind": kind, "id": id, "storey": storey, "host": host, "offset_mm": offset,
            "width_mm": width, "height_mm": height, "sill_mm": sill, **extra}  # fmt: skip


def window(id, storey, host, offset, width=1200.0, height=1800.0, sill=800.0):
    return opening("window", id, storey, host, offset, width, height, sill)


def door(id, storey, host, offset, width=900.0, height=2100.0):
    return opening("door", id, storey, host, offset, width, height)


def from_east(centre, width):
    """An opening's offset on a courtyard wall, which runs east to west, from its centre x."""
    return LENGTH - centre - width / 2


def rectangle(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def shell(storey, name, height=STOREY, **extra):
    """A storey's facades, party walls and stairwell walls; ids name(...) per storey."""
    party = {"party_wall": True, "adjacent_property": "Neighbouring block"}
    return [
        wall(name("s"), storey, (0, 0), (LENGTH, 0), FACADE, height, "exterior", **extra),
        wall(
            name("e"),
            storey,
            (LENGTH, 0),
            (LENGTH, DEPTH),
            PARTY,
            height,
            "exterior",
            **party,
            **extra,
        ),  # fmt: skip
        wall(name("n"), storey, (LENGTH, DEPTH), (0, DEPTH), FACADE, height, "exterior", **extra),
        wall(name("w"), storey, (0, DEPTH), (0, 0), PARTY, height, "exterior", **party, **extra),
        wall(name("cl"), storey, (CORE_X[0], 0), (CORE_X[0], DEPTH), CORE, height, **extra),
        wall(name("cr"), storey, (CORE_X[1], DEPTH), (CORE_X[1], 0), CORE, height, **extra),
    ]


def flats(storey, name, complete=True):
    """The walls, doors and windows of a storey's two flats; on the ground floor (`complete`
    False) without the left kitchen wall and window, and the right flat's back wall, which the
    QA draws."""
    left, right = CORE_X
    out = [
        wall(name("spl"), storey, (0, SPINE_Y), (left, SPINE_Y), SPINE),
        wall(name("spr"), storey, (right, SPINE_Y), (LENGTH, SPINE_Y), SPINE),
        wall(name("pl"), storey, (FRONT[0], 0), (FRONT[0], SPINE_Y), PARTITION),
        wall(name("pr"), storey, (FRONT[1], 0), (FRONT[1], SPINE_Y), PARTITION),
        # Apartment doors off the stair landing, doors from the halls to the bedrooms and from
        # the kitchens to the living rooms.
        door(name("dl"), storey, name("cl"), 5600.0, 1000.0),
        door(name("dr"), storey, name("cr"), DEPTH - 6600.0, 1000.0),
        door(name("dsl"), storey, name("spl"), 5000.0),
        door(name("dsr"), storey, name("spr"), 720.0),
        door(name("dkl"), storey, name("spl"), 1000.0),
        door(name("dkr"), storey, name("spr"), LENGTH - right - 1900.0),
        window(name("wn_hall_l"), storey, name("n"), from_east(5600, 1200), 1200.0),
        window(name("wn_hall_r"), storey, name("n"), from_east(10400, 1200), 1200.0),
    ]
    if complete:
        out += [
            wall(name("bl"), storey, (KITCHEN[0], SPINE_Y), (KITCHEN[0], DEPTH), PARTITION),
            wall(name("br"), storey, (KITCHEN[1], DEPTH), (KITCHEN[1], SPINE_Y), PARTITION),
            wall(name("bbl"), storey, (FRONT[0], SPINE_Y), (FRONT[0], DEPTH), PARTITION),
            wall(name("bbr"), storey, (FRONT[1], DEPTH), (FRONT[1], SPINE_Y), PARTITION),
            door(name("dbl"), storey, name("bbl"), 400.0, 800.0),
            door(name("dbr"), storey, name("bbr"), DEPTH - SPINE_Y - 1200.0, 800.0),
            window(
                name("wn_bath_l"), storey, name("n"), from_east(3600, 600), 600.0, 900.0, 1300.0
            ),  # fmt: skip
            window(
                name("wn_bath_r"), storey, name("n"), from_east(12400, 600), 600.0, 900.0, 1300.0
            ),  # fmt: skip
        ]
    return out


def rooms(storey, name):
    """A storey's rooms, inside their walls' centre lines by 100."""
    left, right = CORE_X

    def room(id, label, x0, y0, x1, y1):
        return {"id": name(id), "name": label, "storey": storey,
                "outline": rectangle(x0 + 100, y0 + 100, x1 - 100, y1 - 100)}  # fmt: skip

    return [
        room("living_l", "Living room", 0, 0, FRONT[0], SPINE_Y),
        room("bed_l", "Bedroom", FRONT[0], 0, left, SPINE_Y),
        room("kitchen_l", "Kitchen", 0, SPINE_Y, KITCHEN[0], DEPTH),
        room("bath_l", "Bath", KITCHEN[0], SPINE_Y, FRONT[0], DEPTH),
        room("hall_l", "Hall", FRONT[0], SPINE_Y, left, DEPTH),
        {**room("stair", "Stairwell", left, 0, right, DEPTH), "stair_well": True},
        room("hall_r", "Hall", right, SPINE_Y, FRONT[1], DEPTH),
        room("bath_r", "Bath", FRONT[1], SPINE_Y, KITCHEN[1], DEPTH),
        room("kitchen_r", "Kitchen", KITCHEN[1], SPINE_Y, LENGTH, DEPTH),
        room("bed_r", "Bedroom", right, 0, FRONT[1], SPINE_Y),
        room("living_r", "Living room", FRONT[1], 0, LENGTH, SPINE_Y),
    ]


def stair(project, storey):
    """A storey's stair to the one above, as the Stair tool draws it from STAIR_PICKS."""
    layout = placing.stair_layout(project, storey, STAIR_START, list(STAIR_PICKS),
                                  prefix=f"stair_{storey}")  # fmt: skip
    return placing.stair_record(layout)


def balcony(id, storey, host, centre):
    """A courtyard balcony, 2400 wide and 1300 deep, over a kitchen's balcony door."""
    placed = placing.balcony_placement(host, (centre, DEPTH), 2400.0)
    return {"kind": "balcony", "id": id, "storey": storey, "width_mm": 2400.0,
            "projection_mm": 1300.0, "railing_style": "norrebro", **placed}  # fmt: skip


def main_roof():
    """The 45° gable roof over the roof storey: its eaves on the facades' outer faces."""
    return {"kind": "roof", "id": "roof_main", "storey": "roof", "roof_type": "gable",
            "origin": [0.0, -FACADE / 2], "length_mm": LENGTH, "width_mm": DEPTH + FACADE,
            "material": "Slate", **ROOF}  # fmt: skip


def dormers():
    """Two flat-roofed dormers on each slope, their fronts on the facade line, over the street
    windows' axes: a front wall with a window over the roof's edge, two cheeks running back
    into the roof and a zinc roof."""
    out = []
    top = 2700.0
    # Where the main roof's top reaches the dormer's top, from the eave line, plus a margin.
    back = (top - ROOF["eaves_mm"]) / 1.0 + 400.0
    half = DORMER_WIDTH / 2
    for side, y, inward in (("s", 0.0, 1.0), ("n", DEPTH, -1.0)):
        for i, x in enumerate(DORMERS, 1):
            id = f"dormer_{side}{i}"
            a, b = (x - half, x + half) if side == "s" else (x + half, x - half)
            y1 = y + inward * (back - FACADE / 2)
            out += [
                wall(
                    f"{id}_front", "roof", (a, y), (b, y), 200.0, top, "exterior", material="Zinc"
                ),  # fmt: skip
                wall(
                    f"{id}_cheek_a",
                    "roof",
                    (a, y1),
                    (a, y),
                    100.0,
                    top,
                    "exterior",
                    material="Zinc",
                ),  # fmt: skip
                wall(
                    f"{id}_cheek_b",
                    "roof",
                    (b, y),
                    (b, y1),
                    100.0,
                    top,
                    "exterior",
                    material="Zinc",
                ),  # fmt: skip
                window(f"{id}_window", "roof", f"{id}_front", 500.0, 1200.0, 1100.0, 1450.0),
                {
                    "kind": "roof",
                    "id": f"{id}_roof",
                    "storey": "roof",
                    "roof_type": "flat",
                    "pitch_deg": 0.0,
                    "origin": [min(a, b) - 100, min(y, y1) - 150],
                    "length_mm": DORMER_WIDTH + 200,
                    "width_mm": abs(y1 - y) + 150,
                    "eaves_mm": top + 150,
                    "thickness_mm": 150.0,
                    "overhang_mm": 0.0,
                    "material": "Zinc",
                },  # fmt: skip
            ]
    return out


def roof_storey():
    """The roof storey: its knee walls and party gables capped by the roof, the stairwell, two
    flats either side of a spine wall, the dormers and the roof with its gutters."""
    caps = {"cap_by": ["roof_main"]}

    def name(part):
        return f"roof_{part}"

    knee = []
    for side, y in (("s", 0.0), ("n", DEPTH)):
        # The facade runs up to the roof between the dormers.
        edges = [0.0]
        for x in DORMERS:
            edges += [x - DORMER_WIDTH / 2, x + DORMER_WIDTH / 2]
        edges.append(LENGTH)
        for i in range(0, len(edges), 2):
            a, b = edges[i], edges[i + 1]
            start, end = ((a, y), (b, y)) if side == "s" else ((b, y), (a, y))
            knee.append(wall(name(f"{side}{i // 2 + 1}"), "roof", start, end, FACADE, 1400.0,
                             "exterior", **caps))  # fmt: skip
    party = {"party_wall": True, "adjacent_property": "Neighbouring block", **caps}
    left, right = CORE_X
    elements = knee + [
        wall(name("e"), "roof", (LENGTH, 0), (LENGTH, DEPTH), PARTY, 7000.0, "exterior", **party),
        wall(name("w"), "roof", (0, DEPTH), (0, 0), PARTY, 7000.0, "exterior", **party),
        wall(name("cl"), "roof", (left, 0), (left, DEPTH), CORE, 4500.0, **caps),
        wall(name("cr"), "roof", (right, DEPTH), (right, 0), CORE, 4500.0, **caps),
        wall(name("spl"), "roof", (0, SPINE_Y), (left, SPINE_Y), SPINE, 4500.0, **caps),
        wall(name("spr"), "roof", (right, SPINE_Y), (LENGTH, SPINE_Y), SPINE, 4500.0, **caps),
        door(name("dl"), "roof", name("cl"), 5600.0, 1000.0),
        door(name("dr"), "roof", name("cr"), DEPTH - 6600.0, 1000.0),
        door(name("dsl"), "roof", name("spl"), 5000.0),
        door(name("dsr"), "roof", name("spr"), 720.0),
        {
            "kind": "slab",
            "id": "roof_floor",
            "storey": "roof",
            "outline": rectangle(0, 0, LENGTH, DEPTH),
            "openings": [WELL],
            "base_mm": -200.0,
            "thickness_mm": 200.0,
        },  # fmt: skip
        main_roof(),
        *dormers(),
    ]
    roof = main_roof()
    for eave in placing.roof_eaves(roof):
        elements.append(
            {
                "kind": "gutter",
                "id": f"gutter_main_{eave['edge']}",
                "storey": "roof",
                "path": placing.eave_gutter(eave, GUTTER),
                "profile": GUTTER,
                "material": "Zinc",
            }  # fmt: skip
        )
    return elements


def project(id="qa-live", name="QA live link"):
    """The block, as the QA loads it."""
    data = {
        "id": id,
        "name": name,
        "storeys": [
            {"id": i, "name": n, "elevation_mm": e, "height_mm": h} for i, n, e, h in LEVELS
        ],  # fmt: skip
        "elements": [],
        "rooms": [],
        "drawings": [
            {
                "id": "plan",
                "title": "Ground floor plan",
                "kind": "plan",
                "axis": "z",
                "position_mm": 1200,
                "sheet_number": "A-101",
                "detail": "architectural",
            },
            {
                "id": "south",
                "title": "Street elevation",
                "kind": "elevation",
                "axis": "y",
                "direction": -1,
                "paper": "A2",
                "detail": "architectural",
            },
            {
                "id": "aa",
                "title": "A-A",
                "kind": "section",
                "axis": "x",
                "position_mm": 7230,
                "paper": "A2",
                "detail": "architectural",
            },
        ],  # fmt: skip
    }
    elements = data["elements"]

    # The ground floor, as the QA finds it. Its walls keep the short ids the QA names them by.
    def ground(part):
        return part

    elements += shell("ground", ground) + flats("ground", ground, complete=False)
    elements += [
        window(f"ws{i}", "ground", "s", centre - 600) for i, centre in
        enumerate(STREET_WINDOWS, 1)
    ]  # fmt: skip
    elements += [
        door("d_street", "ground", "s", 8000.0 - 700, 1400.0, 2600.0),
        door("d_yard", "ground", "n", from_east(8000, 1000), 1000.0),
        window("wn_kitchen_r", "ground", "n", from_east(14500, 1000), 1000.0, 1500.0, 1100.0),
        {
            "kind": "slab",
            "id": "floor_stair",
            "storey": "ground",
            "outline": rectangle(CORE_X[0], 0, CORE_X[1], DEPTH),
            "base_mm": -200.0,
            "thickness_mm": 200.0,
        },  # fmt: skip
    ]
    data["rooms"] += rooms("ground", lambda part: f"ground_{part}")

    # The three floors above, complete.
    for storey in ("first", "second", "third"):

        def name(part, storey=storey):
            return f"{storey}_{part}"

        elements += shell(storey, name) + flats(storey, name)
        elements += [window(name(f"ws{i}"), storey, name("s"), centre - 600)
                     for i, centre in enumerate((*STREET_WINDOWS, 8000.0), 1)]  # fmt: skip
        elements += [
            window(name("wn_stair"), storey, name("n"), from_east(8000, 1200), 1200.0),
            door(name("d_balcony_r"), storey, name("n"), from_east(14700, 900), 900.0, 2200.0),
            {
                "kind": "slab",
                "id": name("floor"),
                "storey": storey,
                "outline": rectangle(0, 0, LENGTH, DEPTH),
                "openings": [WELL],
                "base_mm": -200.0,
                "thickness_mm": 200.0,
            },  # fmt: skip
        ]
        # The left kitchen's balcony door; the QA puts the first floor's balcony on it.
        elements.append(
            door(name("d_balcony_l"), storey, name("n"), from_east(1300, 900), 900.0, 2200.0)
        )
        host = next(e for e in elements if e["id"] == name("n"))
        elements.append(balcony(name("balcony_r"), storey, host, 14000.0))
        if storey != "first":
            elements.append(balcony(name("balcony_l"), storey, host, 2000.0))
        data["rooms"] += rooms(storey, name)
    for storey in ("first", "second", "third"):
        elements.append(stair(data, storey))
    elements += roof_storey()
    data["rooms"] += [
        {"id": "roof_flat_l", "name": "Loft flat", "storey": "roof",
         "outline": rectangle(400, 400, CORE_X[0] - 100, DEPTH - 400)},
        {"id": "roof_flat_r", "name": "Loft flat", "storey": "roof",
         "outline": rectangle(CORE_X[1] + 100, 400, LENGTH - 400, DEPTH - 400)},
    ]  # fmt: skip

    # The courtyard's back wall, a garden wall the QA puts a coping on.
    elements.append(wall("garden_wall", "ground", (0, 15000), (LENGTH, 15000), 240.0, 1800.0,
                         "exterior"))  # fmt: skip
    # The bike shed in the courtyard: four timber walls, its door to the east; the QA roofs it.
    x0, y0, x1, y1 = SHED
    shed = {"material": "Timber cladding"}
    elements += [
        wall("shed_s", "ground", (x0, y0), (x1, y0), 150.0, 2200.0, "exterior", **shed),
        wall("shed_e", "ground", (x1, y0), (x1, y1), 150.0, 2200.0, "exterior", **shed),
        wall("shed_n", "ground", (x1, y1), (x0, y1), 150.0, 2200.0, "exterior", **shed),
        wall("shed_w", "ground", (x0, y1), (x0, y0), 150.0, 2200.0, "exterior", **shed),
        door("shed_door", "ground", "shed_e", 650.0, 1200.0, 2000.0),
        window("shed_win", "ground", "shed_s", 300.0, 600.0, 600.0, 1200.0),
    ]
    return data
