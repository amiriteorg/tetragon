"""What BBR and DAR register about a building's units, and provisional party lines from it.

BBR_Enhed gives each dwelling's or shop's use, area and rooms, BBR_Etage the floors, BBR_Opgang
the stairwells, and DAR_Adresse the door (tv, mf, th or a number). None of them holds a wall, so:

- a floor with fewer units than the others in its stairwell is something to check, not proof that
  a dividing wall (lejlighedsskel) is gone;
- party lines are placed by area only where the registers and the outline agree on a simple case
  (plan_party_lines), and every floor left out says why.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

# enh020EnhedensAnvendelse, shortened from BBR's code list (teknik.bbr.dk/kodelister,
# EnhAnvendelse), with the codes being phased out that older records still carry.
BBR_UNIT_USE: dict[str, str] = {
    "110": "Stuehus til landbrug",
    "120": "Fritliggende enfamiliehus",
    "121": "Sammenbygget enfamiliehus",
    "122": "Fritliggende enfamiliehus i tæt-lav",
    "130": "Række-, kæde- eller dobbelthus",
    "131": "Række-, kæde- og klyngehus",
    "132": "Dobbelthus",
    "140": "Etagebolig",
    "150": "Kollegiebolig",
    "160": "Bolig i døgninstitution",
    "185": "Anneks til helårsbolig",
    "190": "Anden helårsbeboelse",
    "210": "Landbrug, skovbrug og gartneri",
    "220": "Industri og håndværk",
    "223": "Værksted",
    "229": "Anden produktion",
    "230": "Forsyning",
    "290": "Anden produktion og lager",
    "310": "Transport og garage",
    "313": "Parkering og transport",
    "314": "Parkering til boliger",
    "319": "Andet transportanlæg",
    "320": "Engroshandel og lager",
    "321": "Kontor",
    "322": "Detailhandel",
    "323": "Lager",
    "324": "Butikscenter",
    "325": "Tankstation",
    "329": "Andet kontor, handel og lager",
    "330": "Detailhandel",
    "331": "Hotel, kro eller konferencecenter",
    "332": "Bed & breakfast",
    "333": "Restaurant eller café",
    "334": "Privat servicevirksomhed",
    "339": "Andet serviceerhverv",
    "340": "Pengeinstitut og forsikring",
    "350": "Kontor og liberale erhverv",
    "360": "Offentlig administration",
    "370": "Hotel, restauration og service",
    "390": "Anden handel og transport",
    "410": "Biograf, teater og udstilling",
    "411": "Biograf, teater eller koncertsted",
    "412": "Museum",
    "413": "Bibliotek",
    "414": "Kirke eller trossamfund",
    "415": "Forsamlingshus",
    "419": "Andet kulturelt formål",
    "420": "Bibliotek, museum og kirke",
    "421": "Grundskole",
    "422": "Universitet",
    "429": "Anden undervisning og forskning",
    "430": "Undervisning og forskning",
    "431": "Hospital",
    "432": "Hospice eller behandlingshjem",
    "433": "Sundhedscenter eller lægehus",
    "439": "Andet sundhedsformål",
    "440": "Hospital og fødeklinik",
    "441": "Daginstitution",
    "449": "Anden institution",
    "450": "Daginstitution",
    "451": "Beskyttelsesrum",
    "490": "Anden institution",
    "510": "Sommerhus",
    "521": "Feriecenter",
    "522": "Ferielejlighed til udlejning",
    "523": "Ferielejlighed til eget brug",
    "529": "Andet ferieformål",
    "531": "Klubhus",
    "533": "Idrætshal",
    "539": "Andet idrætsformål",
    "540": "Kolonihavehus",
    "585": "Anneks til fritidshus",
    "590": "Andet fritidsformål",
}
_HOLIDAY_HOMES = {"510", "523", "540", "585"}  # neither a dwelling all year nor premises

BBR_FLOOR_TYPE: dict[str, str] = {
    "0": "main",
    "1": "attic",
    "2": "basement",
}

_DOOR_SIDE_ORDER = {"tv": 0, "mf": 1, "th": 2}

# A floor's registered unit areas over the outline's area: outside this, BBR counts rooms on
# another floor (a shop's cellar, a maisonette) or only part of the floor, and the shares say
# nothing about where a wall stands.
AREA_AGREES = (0.6, 1.15)
BAR_FILL = 0.8  # The outline's share of its bounding box along the facade, for one wing.
SAME_FACADE_DEG = 20.0
CORNER_MM = 1500.0
FACADE_MM = 2000.0  # A shorter edge is a chamfer or a jog, not the facade of an entrance.
MAX_UNITS_PER_LANDING = 3  # From four, the door numbers run round the landing.
SAME_ENTRANCE_MM = 1000.0  # Two stairwells' entrances nearer than this along the facade are one.
# A floor where a stairwell has no unit still fills the building if it registers this share of
# the fullest floor's area; under it, that stairwell's unit is missing.
FULL_FLOOR = 0.9


def is_residential_use(use_code: str | None) -> bool:
    return str(use_code or "").strip().startswith("1")


def is_commercial_use(use_code: str | None) -> bool:
    """Every other use than living: shops and offices, but also clinics, schools and clubs."""
    code = str(use_code or "").strip()
    return code.startswith(("2", "3", "4", "5")) and code not in _HOLIDAY_HOMES


def normal_floor(label: str | None) -> str:
    """One spelling for a floor: BBR writes 01 where DAR writes 1, and both 1. and St."""
    raw = str(label or "").strip().lower().rstrip(".")
    if raw.isdigit():
        raw = str(int(raw))
    return "st" if raw in ("0", "stuen") else raw


def _is_basement(floor: str) -> bool:
    return re.fullmatch(r"kl|k\d+", floor) is not None


def floor_storey_index(label: str | None) -> int | None:
    """Storeys above the ground floor (st 0, 1. sal 1, ...), -1 for a basement, else None."""
    floor = normal_floor(label)
    if _is_basement(floor):
        return -1
    if floor == "st":
        return 0
    return int(floor) if floor.isdigit() else None


def floor_sort_key(label: str) -> tuple[int, int, str]:
    """Basements, deepest first, then st, 1, 2, ..., then floors with another name."""
    floor = normal_floor(label)
    if _is_basement(floor):
        return (0, -int(re.sub(r"\D", "", floor) or 1), floor)
    index = floor_storey_index(floor)
    return (2, 0, floor) if index is None else (1, index, floor)


def door_sort_key(door: str | None) -> tuple[int, int, str]:
    """Doors from the left as one arrives on the landing: tv, mf, th, or 1, 2, 3."""
    raw = str(door or "").strip().lower().rstrip(".")
    if raw in _DOOR_SIDE_ORDER:
        return (1, _DOOR_SIDE_ORDER[raw], raw)
    number = re.fullmatch(r"(\d+)(.*)", raw)
    if number:
        return (2, int(number[1]), number[2])
    return (3, 0, raw) if raw else (0, 0, "")


def fetch_building_units(data: Any, bbr_id: str) -> dict[str, Any] | None:
    """Read and join a building's registered units: {"summary", "provenance"}, or None where BBR
    has neither units nor floors for it. Raises ProviderError when a register can't be read."""
    units = data.building_units(bbr_id)
    floors = data.building_floors(bbr_id)
    if not units["results"] and not floors["results"]:
        return None
    stairwells = data.building_stairwells(bbr_id)
    addresses = data.unit_addresses(
        [u["adresseIdentificerer"] for u in units["results"] if u.get("adresseIdentificerer")]
    )
    entrances = data.access_points(
        [o["adgangFraHusnummer"] for o in stairwells["results"] if o.get("adgangFraHusnummer")]
    )
    return {
        "summary": summarize_building_units(
            units["results"],
            floors["results"],
            stairwells["results"],
            addresses["results"],
            entrances,
        ),
        "provenance": units.get("provenance"),
    }


def summarize_building_units(
    units: list[dict[str, Any]],
    floors: list[dict[str, Any]],
    stairwells: list[dict[str, Any]],
    addresses: list[dict[str, Any]],
    entrance_points: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Join BBR_Enhed, BBR_Etage, BBR_Opgang and DAR_Adresse into floors with their units."""
    address_by_id = {a["id_lokalId"]: a for a in addresses}
    entrances = entrance_points or {}
    stairs = {}
    for row in stairwells:
        point = entrances.get(row.get("adgangFraHusnummer") or "", {})
        stairs[row["id_lokalId"]] = {
            "id": row["id_lokalId"],
            "husnummer_id": row.get("adgangFraHusnummer"),
            "address": point.get("address"),
            "elevator": str(row.get("opg020Elevator") or "") == "1",
            "easting_m": point.get("easting_m"),
            "northing_m": point.get("northing_m"),
            "unit_count": 0,
        }

    buckets: dict[str, dict[str, Any]] = {}
    floor_of: dict[str, str] = {}  # BBR_Etage id: floor

    def bucket(label: str) -> dict[str, Any]:
        return buckets.setdefault(
            label,
            {
                "floor": label,
                "floor_index": floor_storey_index(label),
                "floor_type": "basement" if _is_basement(label) else "main",
                "floor_area_m2": None,
                "utilized_attic_m2": None,
                "basement_m2": None,
                "units": [],
            },
        )

    for row in floors:
        label = normal_floor(row.get("eta006BygningensEtagebetegnelse"))
        if not label:
            continue
        floor_of[row["id_lokalId"]] = label
        b = bucket(label)
        kind = BBR_FLOOR_TYPE.get(str(row.get("eta025Etagetype") or ""), "main")
        if kind != "main":
            b["floor_type"] = kind
        # One floor can stand in BBR twice, spelt 5 and 05, with its area on either.
        for key, field in (
            ("floor_area_m2", "eta020SamletArealAfEtage"),
            ("utilized_attic_m2", "eta021ArealAfUdnyttetDelAfTagetage"),
            ("basement_m2", "eta022Kaelderareal"),
        ):
            if b[key] is None:
                b[key] = row.get(field)

    for row in units:
        address = address_by_id.get(row.get("adresseIdentificerer") or "", {})
        # A house's address names no floor: its BBR_Etage does, or none is claimed ("").
        label = normal_floor(address.get("etagebetegnelse")) or floor_of.get(
            row.get("etage") or "", ""
        )
        use = str(row.get("enh020EnhedensAnvendelse") or "").strip() or None
        stair = row.get("opgang")
        if stair in stairs:
            stairs[stair]["unit_count"] += 1
        area = row.get("enh026EnhedensSamledeAreal")
        bucket(label)["units"].append(
            {
                "id": row.get("id_lokalId"),
                "address": address.get("adressebetegnelse"),
                "floor": label,
                "door": str(address.get("doerbetegnelse") or "").strip().lower().rstrip("."),
                "use_code": use,
                "use": BBR_UNIT_USE.get(use, f"BBR code {use}") if use else None,
                "is_residential": is_residential_use(use),
                "is_commercial": is_commercial_use(use),
                "area_m2": area
                or row.get("enh027ArealTilBeboelse")
                or row.get("enh028ArealTilErhverv")
                or None,
                "residential_m2": row.get("enh027ArealTilBeboelse"),
                "commercial_m2": row.get("enh028ArealTilErhverv"),
                "rooms": row.get("enh031AntalVaerelser"),
                "stairwell_id": stair,
            }
        )

    ordered = []
    for label in sorted(buckets, key=floor_sort_key):
        b = buckets[label]
        b["units"].sort(
            key=lambda u: (
                str((stairs.get(u["stairwell_id"]) or {}).get("address") or ""),
                str(u["stairwell_id"] or ""),
                door_sort_key(u["door"]),
            )
        )
        b["is_basement"] = b["floor_type"] == "basement"
        b["is_attic"] = b["floor_type"] == "attic"
        b["total_units"] = len(b["units"])
        b["residential_units"] = sum(u["is_residential"] for u in b["units"])
        b["commercial_units"] = sum(u["is_commercial"] for u in b["units"])
        b["units_area_m2"] = sum(u["area_m2"] or 0 for u in b["units"]) or None
        ordered.append(b)

    stair_list = sorted(stairs.values(), key=lambda s: str(s["address"] or s["id"]))
    return {
        "total_units": len(units),
        "residential_units": sum(f["residential_units"] for f in ordered),
        "commercial_units": sum(f["commercial_units"] for f in ordered),
        "stairwell_count": len(stair_list),
        "stairwells": stair_list,
        "floors": ordered,
        "anomalies": _anomalies(ordered, stair_list),
        "note": (
            "Active BBR_Enhed, BBR_Etage, BBR_Opgang and DAR_Adresse records. They count and "
            "size the units; they hold no walls, so where one stands needs a current floor plan "
            "or a survey."
        ),
    }


def _floor_names(labels: list[str]) -> str:
    """ "floor 2", "floors 1–4" or "floors st, 2–4", for labels in floor order."""
    runs: list[list[str]] = []
    for label in labels:
        if runs and label.isdigit() and runs[-1][-1] == str(int(label) - 1):
            runs[-1].append(label)
        else:
            runs.append([label])
    names = [f"{r[0]}–{r[-1]}" if len(r) > 2 else ", ".join(r) for r in runs]
    return ("floor " if len(labels) == 1 else "floors ") + ", ".join(names)


def _anomalies(floors: list[dict[str, Any]], stairs: list[dict[str, Any]]) -> list[str]:
    """What to check against older drawings, the likely mergers and subdivisions first."""
    out = []
    upper = [f for f in floors if (f["floor_index"] or 0) >= 1]
    for stair in stairs:
        name = str(stair["address"] or "").split(",")[0] or f"stairwell {stair['id'][:8]}"
        here = {
            f["floor"]: [u for u in f["units"] if u["stairwell_id"] == stair["id"]] for f in upper
        }
        counts = Counter(len(us) for us in here.values() if us)
        if not counts:
            continue
        # The count most floors share; a stairwell where every floor differs has none.
        typical, times = counts.most_common(1)[0]
        if times < 2 or times * 2 <= sum(counts.values()):
            continue
        same = _floor_names([label for label, us in here.items() if len(us) == typical])
        for label, us in here.items():
            n = len(us)
            if n == typical or not n:
                continue
            area = sum(u["area_m2"] or 0 for u in us)
            size = f" ({area} m²)" if area else ""
            # The floor in question is named in both sentences: with the others named last, small
            # models told the reader to check those instead.
            where = f"{name}, floor {label}" if len(stairs) > 1 else f"Floor {label}"
            merged = n < typical
            out.append(
                f"{where}: {'flats may be merged' if merged else 'it may be subdivided'}. BBR has "
                f"{n} unit{'s' if n > 1 else ''}{size} there, but {typical} each on {same}. "
                + (
                    f"Check whether floor {label}'s dividing wall still stands"
                    if merged
                    else f"Check floor {label} for dividing walls older drawings lack"
                )
            )
    for f in floors:
        shops = [u for u in f["units"] if u["is_commercial"]]
        if shops:
            uses = Counter(u["use"] for u in shops)
            area = sum(u["area_m2"] or 0 for u in shops)
            out.append(
                f"Floor {f['floor'] or 'not registered'}: {len(shops)} commercial "
                f"unit{'s' if len(shops) > 1 else ''}{f', {area} m²' if area else ''} ("
                + ", ".join(f"{n} × {use}" if n > 1 else str(use) for use, n in uses.items())
                + ")"
            )
        if f["is_basement"]:
            area = f["floor_area_m2"] or f["basement_m2"]
            out.append(f"Basement ({f['floor']}){f', {area} m²' if area else ''}")
    return out


def _area(poly: list[tuple[float, float]]) -> float:
    """Signed: positive for a counter-clockwise ring."""
    return 0.5 * sum(
        x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1], strict=True)
    )


def _left_of(poly: list[tuple[float, float]], cut: float) -> list[tuple[float, float]]:
    """The part of a polygon with x <= cut (Sutherland-Hodgman)."""
    out = []
    for a, b in zip(poly, poly[1:] + poly[:1], strict=True):
        if a[0] <= cut:
            out.append(a)
        if (a[0] <= cut) != (b[0] <= cut):
            out.append((cut, a[1] + (cut - a[0]) / (b[0] - a[0]) * (b[1] - a[1])))
    return out


def _cut_at(poly: list[tuple[float, float]], share: float) -> float:
    """The x with `share` of the polygon's area to its left."""
    low, high = min(p[0] for p in poly), max(p[0] for p in poly)
    target = abs(_area(poly)) * share
    for _ in range(40):
        middle = (low + high) / 2
        if abs(_area(_left_of(poly, middle))) < target:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _chord(poly: list[tuple[float, float]], x: float) -> tuple[float, float] | None:
    """The longest stretch of the line at x inside the polygon, as (y0, y1)."""
    ys = sorted(
        a[1] + (x - a[0]) / (b[0] - a[0]) * (b[1] - a[1])
        for a, b in zip(poly, poly[1:] + poly[:1], strict=True)
        if (a[0] <= x) != (b[0] <= x)
    )
    pairs = list(zip(ys[::2], ys[1::2], strict=False))
    return max(pairs, key=lambda p: p[1] - p[0]) if pairs else None


def _entrance_facade(ring, facades, point) -> float | str:
    """The direction (radians) of the facade an entrance is in, the inside on its left, or why
    it can't be told. `ring` runs counter-clockwise."""
    near = []
    for a, b, outside in zip(ring, ring[1:] + ring[:1], facades, strict=True):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length2 = dx * dx + dy * dy
        if not outside or length2 < FACADE_MM**2:
            continue
        t = min(1.0, max(0.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2))
        gap = math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)
        near.append((gap, math.atan2(dy, dx)))
    if not near:
        return "the outline has no free facade"
    near.sort()
    gap, angle = near[0]
    if any(g - gap < CORNER_MM and _turn(a, angle) > SAME_FACADE_DEG for g, a in near[1:]):
        return "an entrance stands at a corner, so its facade can't be told"
    return angle


def _turn(a: float, b: float) -> float:
    return abs(math.degrees(math.remainder(a - b, math.tau)))


def plan_party_lines(
    outline_mm: list[tuple[float, float]],
    summary: dict[str, Any],
    entrances_mm: dict[str, tuple[float, float]],
    facades: list[bool] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Provisional party lines across a one-wing building, and the floors left out with why.

    The outline is cut square to the entrance facade so that each unit gets its registered share
    of the area, units in door order (tv, mf, th) from the left. `facades` says which outline
    edges are free: a gable shared with a neighbour is no entrance facade. Doors are named from
    the landing, seen from the top step, which no register relates to the street: left is taken
    as seen on entering, and each line says so.
    """
    floors = [
        f
        for f in summary["floors"]
        if (f["floor_index"] if f["floor_index"] is not None else -1) >= 0 and f["total_units"] > 1
    ]
    if not floors:
        return [], []

    def none(why):
        return [], [{"floors": [f["floor"] for f in floors], "reason": why}]

    ring = [(float(x), float(y)) for x, y in outline_mm]
    free = list(facades) if facades is not None else [True] * len(ring)
    if len(ring) < 3 or abs(_area(ring)) < 1e6:
        return none("the outline is too small")
    if _area(ring) < 0:
        ring = ring[::-1]
        free = free[-2::-1] + free[-1:]  # Edge i runs from corner i to the next.
    stairs = {u["stairwell_id"] for f in floors for u in f["units"]}
    if not stairs or None in stairs or stairs - entrances_mm.keys():
        return none("BBR gives no entrance for a unit's stairwell")
    angles = []
    for stair in sorted(stairs):
        angle = _entrance_facade(ring, free, entrances_mm[stair])
        if isinstance(angle, str):
            return none(angle)
        angles.append(angle)
    along = angles[0]
    if any(_turn(a, along) > SAME_FACADE_DEG for a in angles):
        return none("its entrances are in different facades: the wings need a floor plan")

    cos, sin = math.cos(along), math.sin(along)

    def turned(p):  # x along the facade, left to right on entering; y into the building
        return p[0] * cos + p[1] * sin, -p[0] * sin + p[1] * cos

    def back(x, y):
        return [round(x * cos - y * sin, 1), round(x * sin + y * cos, 1)]

    # Seen from the street with the inside ahead, a counter-clockwise ring's edge runs left to
    # right, as x does.
    work = [turned(p) for p in ring]
    xs, ys = [p[0] for p in work], [p[1] for p in work]
    total = _area(work)
    fill = total / ((max(xs) - min(xs)) * (max(ys) - min(ys)))
    if fill < BAR_FILL:
        return none(
            f"the outline is not one plain wing (it fills {fill:.0%} of its box): it needs a "
            "floor plan"
        )
    order = {stair: turned(entrances_mm[stair])[0] for stair in stairs}

    def tag(u):
        return " ".join(
            x
            for x in (u["door"], f"{u['area_m2']:g} m²", "shop" if u["is_commercial"] else "")
            if x
        )

    lines, skipped = [], []
    fullest = max(sum(u["area_m2"] or 0 for u in f["units"]) for f in floors)
    for floor in floors:
        units = sorted(
            floor["units"], key=lambda u: (order[u["stairwell_id"]], door_sort_key(u["door"]))
        )
        here = {u["stairwell_id"] for u in units}
        why = _unsplittable(units, total / 1e6)
        if not why and _nearest(order[s] for s in here) < SAME_ENTRANCE_MM:
            why = "two stairwells share an entrance, so neither is known to be the left one"
        if not why and here < stairs and sum(u["area_m2"] for u in units) < FULL_FLOOR * fullest:
            why = "a stairwell has no unit here in BBR, and the floor's area falls short by it"
        if why:
            skipped.append({"floors": [floor["floor"]], "reason": why})
            continue
        areas = [float(u["area_m2"]) for u in units]
        for i, (left, right) in enumerate(zip(units, units[1:], strict=False)):
            share = sum(areas[: i + 1]) / sum(areas)
            x = _cut_at(work, share)
            chord = _chord(work, x)
            if chord is None:
                continue
            kind = "dwelling" if left["stairwell_id"] == right["stairwell_id"] else "stairwell"
            lines.append(
                {
                    "floor": floor["floor"],
                    "floor_index": floor["floor_index"],
                    "kind": kind,
                    "start_mm": back(x, chord[0]),
                    "end_mm": back(x, chord[1]),
                    "left_unit": tag(left),
                    "right_unit": tag(right),
                    "area_fraction": round(share, 3),
                    "label": f"BBR: {tag(left)} | {tag(right)}",
                    "source": f"{'lejlighedsskel' if kind == 'dwelling' else 'opgangsskel'} "
                    "placed by BBR_Enhed areas, left as seen on entering from the street; not a "
                    "measured wall",
                }
            )
    return lines, skipped


def _nearest(places: Iterable[float]) -> float:
    ordered = sorted(places)
    return min((b - a for a, b in zip(ordered, ordered[1:], strict=False)), default=math.inf)


def _unsplittable(units: list[dict[str, Any]], outline_m2: float) -> str | None:
    """Why a floor's units can't be laid side by side by area, or None."""
    if any(not u["area_m2"] for u in units):
        return "BBR has no area for a unit"
    by_stair = defaultdict(list)
    for u in units:
        by_stair[u["stairwell_id"]].append(u["door"])
    for doors in by_stair.values():
        if len(doors) > MAX_UNITS_PER_LANDING:
            return "four or more doors run round one landing"
        keys = [door_sort_key(d) for d in doors]
        if len(doors) > 1 and (
            len(set(keys)) < len(keys) or {k[0] for k in keys} not in ({1}, {2})
        ):
            return "the doors have no left-to-right order in DAR"
    registered = sum(u["area_m2"] for u in units)
    if not AREA_AGREES[0] <= registered / outline_m2 <= AREA_AGREES[1]:
        return (
            f"BBR's units add up to {registered:g} m² on an outline of {outline_m2:.0f} m²: "
            "some of it lies on another floor, or part of this one is not registered"
        )
    return None


def compact_floor_lines(unit_summary: dict[str, Any], *, max_lines: int = 10) -> list[str]:
    """One line per floor with units or a basement, lowest first. Past `max_lines`, the last
    line says how many floors are left out."""
    out: list[str] = []
    for f in unit_summary["floors"]:
        n = f["total_units"]
        area = f["floor_area_m2"] or f["basement_m2"]
        if not n and not (f["is_basement"] and area):
            continue
        name = f["floor"] or "floor not registered"
        if f["is_basement"]:
            name += " (basement" + (f", {area} m²)" if area else ")")
        elif f["is_attic"]:
            name += " (attic)"
        if not n:
            out.append(name)
            continue
        count = f"{n} unit{'s' if n > 1 else ''}"
        if n <= 3:
            detail = ", ".join(
                " ".join(
                    part
                    for part in (
                        u["door"],
                        f"{u['area_m2']:g} m²" if u["area_m2"] else "",
                        "commercial" if u["is_commercial"] else "",
                    )
                    if part
                )
                or "no area"
                for u in f["units"]
            )
        else:
            areas = [u["area_m2"] for u in f["units"] if u["area_m2"]]
            homes, premises = f["residential_units"], f["commercial_units"]
            kinds = (
                (homes, "residential"),
                (premises, "commercial"),
                (n - homes - premises, "other"),
            )
            detail = ", ".join(f"{count} {kind}" for count, kind in kinds if count)
            if areas:
                detail += f", {min(areas):g}–{max(areas):g} m²"
        out.append(f"{name}: {count} ({detail})")
    if len(out) > max_lines:
        out[max_lines - 1 :] = [f"{len(out) - max_lines + 1} more floors"]
    return out


def storeys_above_ground(project: Any) -> list[Any]:
    """The project's storeys from the ground floor up, so index 0 is BBR's st. A storey whose
    floor lies more than half a metre under the model's zero is a basement."""
    return [
        s for s in sorted(project.storeys, key=lambda s: s.elevation_mm) if s.elevation_mm > -500
    ]


def reconcile_project_units(project: Any, unit_summary: dict[str, Any]) -> list[str]:
    """Where the model's party walls and BBR's units per floor disagree, as warnings."""
    walls = Counter(
        e.storey
        for e in project.elements
        if e.kind == "wall"
        and e.role == "interior"
        and e.party_wall
        and e.phase_demolished == "none"
    )
    storeys = storeys_above_ground(project)
    missing, extra = [], []
    for f in unit_summary["floors"]:
        index = f["floor_index"]
        if index is None or not 0 <= index < len(storeys):
            continue
        has_wall = walls[storeys[index].id] > 0
        if f["total_units"] > 1 and not has_wall:
            missing.append(f["floor"])
        elif f["total_units"] == 1 and has_wall:
            extra.append(f["floor"])
    out = []
    if missing:
        out.append(
            f"BBR has two or more units on {_floor_names(missing)}, but the model has no "
            "interior party wall there"
        )
    if extra:
        out.append(
            f"BBR has one unit on {_floor_names(extra)}, but the model has an interior party "
            "wall there: check whether it still stands"
        )
    return out
