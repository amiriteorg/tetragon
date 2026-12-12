"""Tetragon's showcase building: the GUI QA's Copenhagen-style block (scripts/qa_block.py)
finished, as the website and README show it. Fictional: no site, no survey.

The QA leaves the ground floor for its tools to finish; here it is finished as they finish it:
the left flat's kitchen and bath walls and windows, the right flat's bath, both flats' floors,
the stair to the first floor and the first floor's left balcony. The bike shed gets its roof.
Every flat below the roof storey gets its kitchen and bathroom fitted (fixtures).

    python scripts/showcase.py WORKSPACE [--id showcase]

writes the project into WORKSPACE (a Tetragon workspace), replacing one of that id. Standard
library and tetragon only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import qa_block  # noqa: E402
from qa_block import (  # noqa: E402
    CORE_X,
    DEPTH,
    FACADE,
    KITCHEN,
    LENGTH,
    PARTITION,
    PARTY,
    SHED,
    SPINE,
    SPINE_Y,
    balcony,
    flats,
    rectangle,
)

from tetragon import placing  # noqa: E402

TITLE = "Tetragon showcase block"


# The showcase's stair turned end for end: it leaves and arrives at the north end of the
# well, where the flats' halls meet the stairwell, so the flat doors open off its floor
# landing, not beside a flight. (The GUI QA keeps qa_block's stair: its clicks follow it.)
STOREYS = ("first_", "second_", "third_", "roof_")
STAIR_START_N = (7230.0, 8220.0)
STAIR_PICKS_N = ((7230.0, 5980.0), (8000.0, 5490.0), (8770.0, 7940.0))


def north_stair(project, storey):
    """A storey's stair to the one above, from the north end of the well."""
    layout = placing.stair_layout(project, storey, STAIR_START_N, list(STAIR_PICKS_N),
                                  prefix=f"stair_{storey}")  # fmt: skip
    return placing.stair_record(layout)


GAP = 10.0  # fixtures stand this clear of the walls' faces


def fixtures(storey):
    """A storey's two flats' kitchens and bathrooms, the right flat's the left's mirror image.
    The kitchen's run along its party wall: a tall unit by the spine wall, a counter with the
    hob on it, the sink unit and a counter, all clear of the kitchen's door and the balcony
    door's swing. Along the bathroom's inner wall, past its door's swing: the basin and a
    wall-hung WC; at the courtyard end a shower across the room (left) or a bath (right)."""

    def fixture(id, kind, x, y, rotation, side, **size):
        x, rotation = (x, rotation) if side == "l" else (LENGTH - x, -rotation % 360)
        return {"kind": "fixture", "id": f"{storey}_{id}_{side}", "storey": storey,
                "fixture_type": kind, "position": [x, y], "rotation_deg": rotation, **size}  # fmt: skip

    wall = PARTY / 2 + GAP  # the run's back, against the party wall
    run = SPINE_Y + SPINE / 2 + GAP  # where it starts, at the spine wall
    bath = KITCHEN[0] + PARTITION / 2 + GAP  # the bathroom's inner wall
    end = DEPTH - FACADE / 2 - GAP  # the bathroom's courtyard end
    out = []
    for side in ("l", "r"):
        out += [
            fixture("tall_unit", "tall_unit", wall + 300, run + 300, 90, side),
            fixture("counter_hob", "counter", wall + 300, run + 1200, 90, side, width_mm=1200.0),
            fixture("hob", "hob", wall + 290, run + 1200, 90, side),  # 50 in from the front
            fixture("sink", "sink", wall + 300, run + 2100, 90, side),
            fixture("counter", "counter", wall + 300, run + 3000, 90, side, width_mm=1200.0),
            fixture("basin", "basin", bath + 200, 6500.0, 90, side),
            fixture("wc", "wc", bath + 270, 7200.0, 90, side),
        ]
    room = KITCHEN[0] + PARTITION / 2, qa_block.FRONT[0] - PARTITION / 2  # the bathroom's width
    out.append(fixture("shower", "shower", sum(room) / 2, end - 450, 0, "l",
                       width_mm=room[1] - room[0] - 2 * GAP))  # fmt: skip
    out.append(fixture("bath", "bath", bath + 350, end - 850, 90, "r"))
    return out


def project(id="showcase", name=TITLE):
    data = qa_block.project(id, name)
    elements = data["elements"]
    # The stairs from the north end, and the flats' front doors on the landing there.
    elements[:] = [e for e in elements if e["kind"] != "stair"]
    for storey in ("first", "second", "third"):
        elements.append(north_stair(data, storey))
    known = {e["id"] for e in elements}

    def ground(part):
        return part

    # The ground floor's flats, as the QA's tools finish them.
    elements += [e for e in flats("ground", ground) if e["id"] not in known]
    elements += [
        {"kind": "slab", "id": f"floor_{side}", "storey": "ground", "outline": outline,
         "base_mm": -200.0, "thickness_mm": 200.0}
        for side, outline in (("l", rectangle(0, 0, CORE_X[0], DEPTH)),
                              ("r", rectangle(CORE_X[1], 0, LENGTH, DEPTH)))
    ]  # fmt: skip
    elements.append(north_stair(data, "ground"))
    for e in elements:
        flat_door = e["id"] in ("dl", "dr") or e["id"].endswith(("_dl", "_dr"))
        if e["kind"] == "door" and flat_door and e["host"].endswith(("cl", "cr")):
            e["offset_mm"] = 8400.0 if e["host"].endswith("cl") else DEPTH - 9400.0
    host = next(e for e in elements if e["id"] == "first_n")
    elements.append(balcony("first_balcony_l", "first", host, 2000.0))
    for storey in ("ground", "first", "second", "third"):  # the roof storey's lofts are open
        elements += fixtures(storey)
    # The bike shed's roof: a mono-pitch roof over its walls, falling to the courtyard.
    x0, y0, x1, y1 = SHED
    elements.append({
        "kind": "roof", "id": "shed_roof", "storey": "ground", "roof_type": "mono",
        "origin": [x0 - 200, y0 - 200], "length_mm": x1 - x0 + 400, "width_mm": y1 - y0 + 400,
        "eaves_mm": 2200.0, "pitch_deg": 8.0, "overhang_mm": 0.0, "thickness_mm": 120.0,
        "material": "Zinc",
    })  # fmt: skip
    # Walls named as an architect names them, so schedules and the browser read "Street
    # facade", not "s".
    wall_names = {"s": "Street facade", "n": "Courtyard facade", "e": "Party wall, east",
                  "w": "Party wall, west", "cl": "Stairwell wall, west", "cr": "Stairwell wall, east",
                  "spl": "Spine wall, left flat", "spr": "Spine wall, right flat"}  # fmt: skip
    for e in elements:
        if e["kind"] == "wall":
            part = e["id"].split("_", 1)[1] if e["id"].startswith(STOREYS) else e["id"]
            if part in wall_names:
                e["name"] = wall_names[part]
    # Section A-A cuts the stair's first flight looking west (-x), so the return flight beyond
    # the cut is drawn in projection and each storey's stair reads whole.
    for drawing in data["drawings"]:
        if drawing["id"] == "aa":
            drawing["direction"] = -1
    # Sheet numbers in the series a practice files them in: elevations A-2xx, sections A-3xx.
    numbers = {"south": "A-201", "aa": "A-301"}
    for drawing in data["drawings"]:
        drawing["sheet_number"] = drawing.get("sheet_number") or numbers.get(drawing["id"], "")
    # The stairwell's name on its floor south of the stair, clear of the flights' treads.
    for room in data["rooms"]:
        if room["name"] == "Stairwell":
            room["label_position"] = [(CORE_X[0] + CORE_X[1]) / 2, 2400.0]
    # A bathroom's name on its clear floor past the WC, before the shower (left) or the bath.
    for room in data["rooms"]:
        if room["name"] == "Bath":
            x = sum(p[0] for p in room["outline"]) / len(room["outline"])
            room["label_position"] = [x, 8230.0 if x < CORE_X[0] else 7830.0]
    # The first floor's ceilings: plasterboard in the living rooms and bedrooms, acoustic tiles
    # in the kitchens, baths and halls; and its reflected ceiling plan.
    tiles = ("Kitchen", "Bath", "Hall")
    for room in data["rooms"]:
        if room["storey"] == "first" and room["name"] != "Stairwell":
            tiled = room["name"] in tiles
            elements.append({
                "kind": "ceiling", "id": f"ceiling_{room['id']}", "storey": "first",
                "outline": room["outline"], "height_mm": 2600.0 if not tiled else 2400.0,
                "thickness_mm": 20.0 if tiled else 25.0,
                "material": "Acoustic tile ceiling" if tiled else "Plasterboard ceiling",
            })  # fmt: skip
    data["drawings"] += [
        {"id": "first", "title": "1st floor plan", "kind": "plan", "axis": "z",
         "position_mm": 4200, "sheet_number": "A-102", "detail": "architectural",
         "color_scheme": "name"},
        {"id": "north", "title": "Courtyard elevation", "kind": "elevation", "axis": "y",
         "sheet_number": "A-202",
         "direction": 1, "paper": "A2", "detail": "architectural"},
        {"id": "first_rcp", "title": "1st floor", "kind": "plan", "axis": "z",
         "position_mm": 5300, "sheet_number": "A-121", "detail": "architectural",
         "plan_mode": "ceiling"},
    ]  # fmt: skip
    # A callout of the stair, as the Callout tool makes one from two corners; drawn at 1:20
    # without the plan's room fill and its legend.
    callout = placing.callout(data, "first", (6400.0, 4800.0), (9600.0, 10200.0))
    callout.pop("color_scheme", None)
    data["drawings"].append(
        {**callout, "id": "stair_callout", "sheet_number": "A-501", "title": "Stair"}
    )
    return data


STREET_STOREYS = ("first", "second", "third")


def detail(service, id="showcase"):
    """The street facade's detail, by Tetragon's own tools, as an agent adds it: a water table
    over the plinth, a stringcourse at each floor, a classical cornice under the roof storey,
    moulded hoods over the windows and an entrance portal round the street door."""

    def revision():
        return service.workspace.load(id).revision

    around = []
    door = (8000.0 - 700 - 300, 8000.0 + 700 + 300)  # the street door and its portal
    service.add_facade_mouldings(
        id, revision(), "plinth", "ground", 650.0, profile_name="water-table",
        host_wall_id="s", side="right", breaks_mm=[door, *around],
        material="Granite plinth water table", display_color="#8f8a82")  # fmt: skip
    for storey in STREET_STOREYS:
        service.add_facade_mouldings(
            id, revision(), f"band_{storey}", storey, 0.0, profile_name="stringcourse",
            host_wall_id=f"{storey}_s", side="right", breaks_mm=around,
            material="Rendered stringcourse", display_color="#e9e4d8")  # fmt: skip
    service.add_facade_mouldings(
        id, revision(), "cornice", "third", 2850.0, profile_name="classical-cornice",
        host_wall_id="third_s", side="right", breaks_mm=around,
        material="Rendered classical cornice", display_color="#ece7dc")  # fmt: skip
    project = service.workspace.load(id)
    windows = [e.id for e in project.elements
               if e.kind == "window" and e.storey in STREET_STOREYS and e.host.endswith("_s")]  # fmt: skip
    service.add_window_hoods(id, revision(), windows, "right", display_color="#ece7dc")
    service.add_entrance_portals(id, revision(), ["d_street"], "right", portal_color="#ece7dc")


def block(id, x0, x1, y0, y1, eave, ridge, party=(False, False, False, False)):
    """A neighbouring block as massing (model metres): a gable roof along x, its ridge in the
    middle of its depth."""
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    middle = (y0 + y1) / 2
    cap = [(x0, middle - 0.1), (x1, middle - 0.1), (x1, middle + 0.1), (x0, middle + 0.1)]
    return {"id": id, "ring": ring, "party": list(party), "eave_m": eave, "roof": ring,
            "cap": cap, "ridge_m": ridge}  # fmt: skip


def neighbours():
    """The street round the block, as massing: neighbours against its party walls and on along
    the street, a storey taller or lower, and the row opposite, across the street."""
    end = LENGTH / 1000
    depth = DEPTH / 1000
    ours = [
        block("west", -15.0, 0.0, 0.0, depth, 14.6, 18.4, (False, True, False, False)),
        block("west-2", -29.0, -15.0, 0.0, depth + 1.0, 13.0, 17.0, (False, True, False, True)),
        block("east", end, end + 13.0, 0.0, depth, 11.8, 15.2, (False, True, False, True)),
        block("east-2", end + 13.0, end + 28.0, 0.0, depth - 1.0, 15.4, 19.0,
              (False, False, False, True)),
    ]  # fmt: skip
    # Across the street: its far pavement ends 21.7 m out from this facade.
    across = []
    x = -32.0
    for i, (width, eave, ridge) in enumerate(((16, 13.8, 17.6), (14, 15.2, 19.4), (18, 12.6, 16.4),
                                               (15, 14.4, 18.2), (16, 13.2, 17.0))):  # fmt: skip
        across.append(block(f"across-{i + 1}", x, x + width, -33.7, -21.9, eave, ridge,
                            (i > 0, False, i < 4, False)))  # fmt: skip
        x += width
    # Behind the shared courtyard: the next street's row, its courtyard facades towards ours.
    behind = []
    x = -30.0
    for i, (width, eave, ridge) in enumerate(((17, 14.2, 18.0), (15, 15.6, 19.6), (16, 13.0, 16.8),
                                               (14, 14.8, 18.6), (19, 13.6, 17.4))):  # fmt: skip
        behind.append(block(f"behind-{i + 1}", x, x + width, 34.0, 45.0, eave, ridge,
                            (False, i < 4, False, i > 0)))  # fmt: skip
        x += width
    return ours + across + behind


# The street: trees between the parking bays, bikes racked by the door, lamps on the kerb; the
# courtyard: a lawn, a birch, a picnic table and bikes. Illustrative, as Tetragon's renders say.
TREES = [
    {"position_m": [-9.0, -4.9], "height_m": 10.5, "crown_radius_m": 3.4, "seed": 3},
    {"position_m": [31.0, -4.9], "height_m": 9.5, "crown_radius_m": 3.2, "seed": 7},
    {"position_m": [-3.0, -19.8], "height_m": 10.0, "crown_radius_m": 3.3, "seed": 11},
    {"position_m": [11.0, -19.8], "height_m": 11.0, "crown_radius_m": 3.6, "seed": 5},
    {"position_m": [25.0, -19.8], "height_m": 9.8, "crown_radius_m": 3.2, "seed": 9},
    {"position_m": [11.2, 13.2], "height_m": 8.5, "crown_radius_m": 2.4, "species": "birch",
     "seed": 2},
    # The shared courtyard beyond the garden wall: blossom, a birch, a tall lime.
    {"position_m": [2.0, 21.5], "height_m": 7.5, "crown_radius_m": 3.0, "species": "blossom",
     "seed": 4},
    {"position_m": [25.5, 19.5], "height_m": 9.0, "crown_radius_m": 3.4, "seed": 13},
    {"position_m": [-8.0, 25.0], "height_m": 10.0, "crown_radius_m": 3.2, "species": "birch",
     "seed": 6},
    {"position_m": [12.0, 30.0], "height_m": 8.0, "crown_radius_m": 3.0, "species": "blossom",
     "seed": 8},
]  # fmt: skip
PROPS = [
    {"kind": "bike_rack", "position_m": [11.6, -2.7], "count": 5},
    {"kind": "bike_rack", "position_m": [3.6, -2.7], "count": 4},
    {"kind": "street_lamp", "position_m": [0.6, -3.4]},
    {"kind": "street_lamp", "position_m": [23.0, -3.4]},
    {"kind": "picnic_table", "position_m": [8.2, 12.9], "rotation_deg": 90},
    {"kind": "bike_rack", "position_m": [13.6, 14.4], "count": 4},
    {"kind": "picnic_table", "position_m": [6.0, 19.5], "rotation_deg": 15},
    {"kind": "bench", "position_m": [10.5, 16.6], "rotation_deg": 180},
    {"kind": "planter", "position_m": [14.2, 17.0]},
]  # fmt: skip
PLANTINGS = [
    {"kind": "lawn", "points_m": [[6.2, 10.7], [15.6, 10.7], [15.6, 14.7], [6.2, 14.7]]},
    # The shared courtyard: a lawn from the garden wall to the next row, roses along the wall
    # and forsythia along the neighbour's side.
    {"kind": "lawn", "points_m": [[-13.5, 15.4], [29.5, 15.4], [29.5, 33.0], [-13.5, 33.0]]},
    {"kind": "hedge", "points_m": [[0.6, 15.8], [15.4, 15.8]], "height_m": 1.1, "width_m": 0.8,
     "flower_color": "#d6336c", "flower_share": 0.5},
    {"kind": "hedge", "points_m": [[16.6, 15.9], [16.6, 25.5]], "height_m": 1.3, "width_m": 0.8,
     "flower_color": "#f4c430", "flower_share": 0.6},
]  # fmt: skip


# The renders the website shows: Copenhagen in late June, the street to the south (local -y),
# the courtyard to the north; the summer-street-v2 pack's CC0 sky and materials.
LOOK = {
    "asset_pack": "summer-street-v2", "photoreal": True, "samples": 160, "width": 3200,
    "height": 1800, "supersample": 2, "tone_mapping": "agx", "agx_look": "medium_high_contrast",
    "exposure": 0.3, "saturation": 1.3, "sun_strength": 1.2, "white_balance_kelvin": 6800,
    "surface_detail": True, "zinc_finish": "patinated",
    "glazing": "reflective", "occlusion": 0.25, "edge_bevel_mm": 3.0, "weathering": 0.1,
    "context_windows": True, "flatten_banding": True, "flatten_tone": True, "film_grain": 0.014,
    "aerial_haze": 0.04, "vignette": 0.07, "bloom": 0.05, "terrain_elevation_m": 0.0,
    "lens_distortion": -0.004, "chromatic_aberration": 0.002,
    "material_colors": {"metal": "#1d2124", "plaster": "#e7e2d6", "stone": "#b5b2a8",
                        "concrete": "#b5b2a8", "paving": "#6f7170"},
}  # fmt: skip
COPENHAGEN = {"latitude_deg": 55.68, "longitude_deg": 12.56}


def sun(time, date="2026-06-24"):
    return {"sun": {"time": f"{date}T{time}:00+02:00", **COPENHAGEN}}


# The street runs along the street facade (y = 0, its outer face 180 mm out), to its south.
STREET = [{"line_m": [[-20.0, -0.18], [36.0, -0.18]], "side": "right", "pavement_m": 3.5,
           "parking_m": 2.2, "carriageway_m": 6.5}]  # fmt: skip
RENDERS = {
    # Mid-afternoon: the sun in the southwest falls full on the street facade and its mouldings.
    "street": {"view": "street", "context": "street", "street_fronts": STREET,
               "camera_location_m": [19.5, -13.5, 1.6], "camera_target_m": [5.5, 0.5, 8.5],
               "camera_lens_mm": 24.0, "aperture_fstop": 8.0, **sun("14:30")},
    # The courtyard in the evening sun, its balconies furnished, from the shared garden.
    "courtyard": {"view": "garden", "context": "courtyard", "balcony_staging": True,
                  "camera_location_m": [21.5, 26.0, 1.7], "camera_target_m": [7.0, 10.5, 7.5],
                  "camera_lens_mm": 24.0, **sun("20:15")},
    # From above the street on a September afternoon: the roof, its dormers, the block in its
    # street and the courtyard behind, long shadows.
    "aerial": {"view": "street", "context": "street", "street_fronts": STREET,
               "camera_location_m": [44.0, -34.0, 32.0], "camera_target_m": [8.0, 5.0, 7.0],
               "camera_lens_mm": 40.0, **sun("16:00", "2026-09-15")},
    # The entrance: its portal, the hoods over the windows, the plinth's water table.
    "entrance": {"view": "street", "context": "street", "street_fronts": STREET,
                 "camera_location_m": [12.2, -7.5, 1.55], "camera_target_m": [8.0, 0.0, 2.6],
                 "camera_lens_mm": 35.0, "aperture_fstop": 4.0, **sun("14:30")},
    # Straight on, far off with a long lens: the street facade as its elevation draws it.
    "elevation": {"view": "street", "context": "street", "street_fronts": STREET,
                  "camera_location_m": [8.0, -160.0, 9.3], "camera_target_m": [8.0, 0.0, 9.3],
                  "camera_lens_mm": 200.0, "width": 2160, "height": 2160, "lens_distortion": 0.0,
                  "chromatic_aberration": 0.0, "vignette": 0.0, **sun("16:00")},
}  # fmt: skip


def render_options(name, **overrides):
    """A showcase render's options: the shared look, the view's camera, the street round it.
    The straight-on elevation looks from far down the street, so the row across the street
    and its trees, which would stand in the way, are left out of it, and so are the row and
    the trees behind, which would show over the roof where the drawing shows none."""
    context, trees = neighbours(), TREES
    if name == "elevation":
        context = [b for b in context if not b["id"].startswith(("across", "behind"))]
        trees = [t for t in trees if -15 < t["position_m"][1] < 15]
    return {**LOOK, **RENDERS[name], "context_buildings": context, "trees": trees,
            "courtyard_props": PROPS, "plantings": PLANTINGS, **overrides}  # fmt: skip


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--id", default="showcase")
    args = parser.parse_args()
    from tetragon.models import Project
    from tetragon.storage import Workspace

    workspace = Workspace(args.workspace)
    project_ = Project.model_validate(project(args.id))
    expected = None
    if (workspace.project_dir(args.id) / "project.json").exists():
        # Saved over the existing project as its next revision.
        expected = workspace.load(args.id).revision
    workspace.save(project_, expected_revision=expected)
    from tetragon.config import Settings
    from tetragon.service import Tetragon

    detail(Tetragon(Settings(workspace=args.workspace)), args.id)
    print(workspace.project_dir(args.id))


if __name__ == "__main__":
    main()
