"""Street life: the ambience a photoreal street or courtyard render gets unless it is turned off
(RenderOptions.street_life). Parked and moving cars, cyclists, passers-by, street trees in
kerbed bulb-outs, lamp posts, bike racks, bollards and bins along each street front, and bikes,
bins, planters and a tree in a courtyard, laid out here in plain Python so the layout is
deterministic and testable; the Blender worker builds them with its own generators
(build_traffic, build_crowds, build_trees, build_courtyard_props) and checks each against the
building and the camera again (build_street_life, clear_street_life). Illustrative, not
surveyed.

Sales visibility comes first. With a camera (camera_location_m, or a shot's), nothing is laid
where it would stand between the camera and a balcony or a framed element (the sight lines to a
grid of points in each element's box, as vertical cylinders round each item), nor nearer the
camera than NEAR_M. Nothing stands on the facade side of a front's line, a crown keeps
FACADE_CLEAR_M off the facade and BALCONY_CLEAR_M off every balcony, and nothing stands in a
junction (parking stops PARKED_JUNCTION_M short of a crossing street's carriageway, as Danish
parking does)."""

import math
import random

from tetragon.rendering import (
    DIVIDER_M,
    KERB_M,
    StreetFront,
    _affine,
    _distance_out,
    _frame,
    _one_street,
    street_section,
    street_separators,
)

STEP_M = 0.5  # how finely a track is sampled along its front
REACH_M = 60.0  # how far past a front's line its street life runs (at most its extend_m)
# Nearer the camera than this, nothing of the kind is laid (the near field).
NEAR_M = {"vehicle": 12.0, "person": 14.0, "tree": 9.0, "prop": 6.0}
# Densities, Copenhagen-plausible: about 13 parked cars to 100 m of parking lane (of some 17
# bays: three in four taken, the gaps seeded), sparse moving traffic, cyclists on the tracks and
# a passer-by or two every 100 m2 of pavement.
PARKED_PER_100_M = 13.0
MOVING_PER_100_M = 1.4
CYCLISTS_PER_100_M = 3.0
CARRIAGEWAY_BIKES_PER_100_M = 1.0
WALKERS_PER_100_M2 = 1.2
TREE_PITCH_M, LAMP_PITCH_M, RACK_PITCH_M = 26.0, 30.0, 45.0
PARKED_JUNCTION_M, MOVING_JUNCTION_M, TREE_JUNCTION_M = 10.0, 3.0, 3.0
FACADE_CLEAR_M, BALCONY_CLEAR_M = 1.5, 0.8
BULB_OUT_M = 2.4  # a tree's kerbed bulb-out in the parking lane, along the street
WIDE_PAVEMENT_M = 4.5  # from this, trees stand in the pavement instead
CHUNK_M = 24.0
# What an explicit camera cannot see is not built (plan's cull): farther than FAR_M, more than
# BEHIND_M behind it, or more than VIEW_MARGIN_DEG outside the frame's sides.
FAR_M, BEHIND_M, VIEW_MARGIN_DEG = (
    80.0,
    12.0,
    25.0,
)  # parked runs and pavement crowds come in pieces at most this long

# Envelopes: vertical cylinders (offset along the item's heading, radius, bottom, top) over the
# pavement's level, the asphalt being KERB_HEIGHT_M (0.12) under it.
CAR = ((-1.6, 1.0, -0.12, 1.6), (0.0, 1.0, -0.12, 1.6), (1.6, 1.0, -0.12, 1.6))
VAN = ((-1.8, 1.05, -0.12, 2.6), (0.0, 1.05, -0.12, 2.6), (1.8, 1.05, -0.12, 2.6))
BIKE = ((-0.6, 0.6, -0.12, 2.0), (0.6, 0.6, -0.12, 2.0))
PERSON = ((0.0, 1.0, 0.0, 1.95),)
LAMP = ((0.0, 0.35, 0.0, 6.6),)
RACK = ((-1.3, 1.1, 0.0, 1.2), (0.0, 1.1, 0.0, 1.2), (1.3, 1.1, 0.0, 1.2))
BOLLARDS = ((-1.3, 0.25, 0.0, 1.0), (0.0, 0.25, 0.0, 1.0), (1.3, 0.25, 0.0, 1.0))
BIN = ((0.0, 0.45, 0.0, 1.25),)
SPECIES = ("linden", "linden", "elm", "plane", "deciduous")


def _tree_envelope(height, crown):
    return ((0.0, 0.35, 0.0, height), (0.0, crown, 0.35 * height, height))


def element_boxes(model, ids):
    """The plan-and-height boxes (x0, y0, z0, x1, y1, z1) of the render mesh's elements `ids`."""
    wanted, boxes = set(ids), {}
    for entry in model.get("meshes", []):
        if entry["element_id"] not in wanted:
            continue
        box = boxes.setdefault(entry["element_id"], [math.inf] * 3 + [-math.inf] * 3)
        for v in entry["vertices"]:
            for i in range(3):
                box[i], box[i + 3] = min(box[i], v[i]), max(box[i + 3], v[i])
    return {k: tuple(v) for k, v in boxes.items()}


def ground_level(model, terrain_elevation_m):
    """The street's level, as the worker lays it: the terrain, else the model's foot or 0."""
    if terrain_elevation_m is not None:
        return terrain_elevation_m
    low = min((v[2] for e in model.get("meshes", []) for v in e["vertices"]), default=0.0)
    return min(0.0, low)


class Sight:
    """The sight lines that must stay clear: from `camera` (x, y, z) to a 3 x 3 x 3 grid in
    each box (`boxes`: name -> (box, outward normal or None)), drawn 10 % in towards its
    centre; a balcony facing away from the camera, or a point behind it, has none."""

    def __init__(self, camera, target, boxes):
        self.camera = camera
        cx, cy, cz = camera
        forward = None
        if target is not None:
            forward = (target[0] - cx, target[1] - cy, target[2] - cz)
        self.lines = []
        for (x0, y0, z0, x1, y1, z1), normal in boxes.values():
            centre = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
            if (
                normal is not None
                and (cx - centre[0]) * normal[0] + (cy - centre[1]) * normal[1] <= 0
            ):
                continue
            for fx in (0.05, 0.5, 0.95):
                for fy in (0.05, 0.5, 0.95):
                    for fz in (0.05, 0.5, 0.95):
                        p = (x0 + fx * (x1 - x0), y0 + fy * (y1 - y0), z0 + fz * (z1 - z0))
                        if (
                            forward is not None
                            and sum((p[i] - camera[i]) * forward[i] for i in range(3)) <= 0
                        ):
                            continue
                        self.lines.append(
                            (
                                p,
                                min(cx, p[0]),
                                max(cx, p[0]),
                                min(cy, p[1]),
                                max(cy, p[1]),
                            )
                        )

    def blocks(self, x, y, radius, bottom, top):
        """Whether a vertical cylinder at (x, y), `radius` wide, from `bottom` to `top` (model
        z), meets a sight line."""
        cx, cy, cz = self.camera
        for p, lx0, lx1, ly0, ly1 in self.lines:
            if x + radius < lx0 or x - radius > lx1 or y + radius < ly0 or y - radius > ly1:
                continue
            dx, dy, dz = p[0] - cx, p[1] - cy, p[2] - cz
            fx, fy = cx - x, cy - y
            a = dx * dx + dy * dy
            if a < 1e-12:
                continue
            b = 2 * (fx * dx + fy * dy)
            c = fx * fx + fy * fy - radius * radius
            disc = b * b - 4 * a * c
            if disc < 0:
                continue
            root = math.sqrt(disc)
            t0, t1 = max(0.0, (-b - root) / (2 * a)), min(1.0, (-b + root) / (2 * a))
            if t0 > t1:
                continue
            za, zb = cz + t0 * dz, cz + t1 * dz
            if min(za, zb) <= top and max(za, zb) >= bottom:
                return True
        return False


class Front:
    """A street front's frame and cross-section, in (s along its line, d out from its facade)."""

    def __init__(self, index, front, keep, fronts, sections):
        self.index, self.front, self.keep = index, front, keep
        self.origin, self.along, self.out, self.length = _frame(front)
        _, (self.inner, self.outer) = sections[index]
        self.reach = min(front.extend_m, REACH_M)
        pav, cycle = front.pavement_m, front.cycle_track_m or 0
        self.pavement = pav
        self.cycle = (pav + DIVIDER_M + cycle / 2) if cycle else None
        self.parking = front.parking_m or 0
        self.symmetric = front.symmetric
        self.carriageway = (
            self.inner + self.parking,
            self.inner + self.parking + front.carriageway_m,
        )
        far_kerb = self.outer + KERB_M
        self.far_cycle = (far_kerb + cycle / 2) if (cycle and front.symmetric) else None
        self.far_pavement = (
            (far_kerb + (cycle + DIVIDER_M if cycle else 0)) if front.symmetric else None
        )
        self.far_line = (self.far_pavement + pav) if front.symmetric else None
        # Right-hand traffic: the near side's traffic keeps the near kerb on its right.
        tx, ty = self.along
        right = (ty, -tx)
        self.near_heading = -1 if right[0] * self.out[0] + right[1] * self.out[1] > 0 else 1
        self.crossings = [
            (_distance_out(other), sections[j][1])
            for j, other in enumerate(fronts)
            if j != index and not _one_street(front, other)
        ]

    def point(self, s, d):
        return (
            self.origin[0] + s * self.along[0] + d * self.out[0],
            self.origin[1] + s * self.along[1] + d * self.out[1],
        )

    def stations(self):
        n = int(round((self.length + 2 * self.reach) / STEP_M))
        return [-self.reach + k * STEP_M for k in range(n + 1)]

    def heading_deg(self, sign):
        return math.degrees(math.atan2(self.along[1] * sign, self.along[0] * sign))

    def in_band(self, p, margin):
        return all(_affine(hp, p) >= margin for hp in self.keep)

    def clear_of_junctions(self, p, gap):
        """Whether p lies at least `gap` from every crossing street's carriageway, on the
        building side of it or beyond it."""
        for distance, (near, far) in self.crossings:
            d = _affine(distance, p)
            if near - gap < d < far + gap:
                return False
        return True


def _runs(stations, ok, min_length):
    """Intervals (s0, s1) of consecutive stations where ok(s), at least min_length long."""
    runs, start, last = [], None, None
    for s in stations:
        if ok(s):
            start = s if start is None else start
            last = s
        elif start is not None:
            runs.append((start, last))
            start = None
    if start is not None:
        runs.append((start, last))
    return [(a, b) for a, b in runs if b - a >= min_length]


def _minus(runs, holes, min_length):
    """Runs less the holes (s0, s1), keeping the pieces at least min_length long."""
    for h0, h1 in holes:
        cut = []
        for a, b in runs:
            if h1 <= a or h0 >= b:
                cut.append((a, b))
                continue
            if h0 > a:
                cut.append((a, h0))
            if h1 < b:
                cut.append((h1, b))
        runs = cut
    return [(a, b) for a, b in runs if b - a >= min_length]


def _chunks(runs, size):
    out = []
    for a, b in runs:
        n = max(1, math.ceil((b - a) / size))
        step = (b - a) / n
        out += [(a + k * step, a + (k + 1) * step) for k in range(n)]
    return out


class Planner:
    def __init__(self, seed, ground, sight, near, keep_out, density=1.0):
        self.seed, self.ground, self.sight, self.near = seed, ground, sight, near
        self.density = density  # RenderOptions.street_density: the moving life's multiplier
        self.keep_out = keep_out  # balcony boxes, for crowns
        self.camera = sight.camera if sight else None

    def rng(self, *key):
        return random.Random(":".join(str(k) for k in (self.seed, *key)))

    def clear(self, x, y, heading, envelope, kind):
        """Whether an item at (x, y) heading `heading` (radians) keeps out of the camera's near
        field and its sight lines."""
        c, s = math.cos(heading), math.sin(heading)
        for off, radius, bottom, top in envelope:
            px, py = x + off * c, y + off * s
            if self.camera is not None:
                reach = self.near[kind] + radius
                if (px - self.camera[0]) ** 2 + (py - self.camera[1]) ** 2 < reach * reach:
                    return False
            if self.sight is not None and self.sight.blocks(
                px, py, radius, self.ground + bottom, self.ground + top
            ):
                return False
        return True

    def fronting(self, f, s, crown):
        """Whether a crown `crown` wide at s along front f stands before one of its
        balconies: one whose box lies within 3 m of its facade line and overlaps the crown's
        span along it."""
        for x0, y0, _z0, x1, y1, _z1 in self.keep_out:
            corners = [(x, y) for x in (x0, x1) for y in (y0, y1)]
            along = [
                (x - f.origin[0]) * f.along[0] + (y - f.origin[1]) * f.along[1] for x, y in corners
            ]
            out = [(x - f.origin[0]) * f.out[0] + (y - f.origin[1]) * f.out[1] for x, y in corners]
            if max(out) > -0.5 and min(out) < 3.0 and min(along) - 1.0 < s + crown:
                if max(along) + 1.0 > s - crown:
                    return True
        return False

    def crown_room(self, x, y, height):
        """The widest crown at (x, y) that keeps BALCONY_CLEAR_M off every balcony box its
        height reaches."""
        room = math.inf
        for x0, y0, z0, x1, y1, z1 in self.keep_out:
            if z1 < self.ground + 0.3 * height or z0 > self.ground + height:
                continue
            dx = max(x0 - x, 0.0, x - x1)
            dy = max(y0 - y, 0.0, y - y1)
            room = min(room, math.hypot(dx, dy) - BALCONY_CLEAR_M)
        return room


def _front_life(f, plan, life):
    """One front's street life into `life`."""
    rng_key = ("front", f.index)
    stations = f.stations()
    along = math.atan2(f.along[1], f.along[0])

    def sides():
        yield "near", 1
        if f.symmetric:
            yield "far", -1

    def runs_for(d, envelope, kind, heading, margin, junction, min_length):
        def ok(s, d=d):
            p = f.point(s, d)
            return (
                f.in_band(p, margin)
                and f.clear_of_junctions(p, junction)
                and plan.clear(p[0], p[1], heading, envelope, kind)
            )

        return _runs(stations, ok, min_length)

    # Trees: in kerbed bulb-outs in the parking lane, or in a wide pavement, about every
    # TREE_PITCH_M, each crown kept off the facade and the balconies.
    trees, bulb_outs = {"near": [], "far": []}, []
    for side, _sign in sides():
        if f.parking:
            d = f.inner + f.parking / 2 if side == "near" else f.outer - f.parking / 2
            facade = d if side == "near" else f.far_line - d
            in_lane = True
        elif f.pavement >= WIDE_PAVEMENT_M:
            d = f.pavement - 1.0 if side == "near" else f.far_pavement + 1.0
            facade = d if side == "near" else f.far_line - d
            in_lane = False
        else:
            continue
        rng = plan.rng(*rng_key, "trees", side)
        # One species to a side of a street, as Copenhagen plants them (and as few skeletons
        # to grow: build_trees shares five per species).
        species = SPECIES[rng.randrange(len(SPECIES))]
        base = _runs(
            stations,
            lambda s, d=d: (
                f.in_band(f.point(s, d), 1.5)
                and f.clear_of_junctions(f.point(s, d), TREE_JUNCTION_M)
            ),
            4.0,
        )
        for a, b in base:
            s = a + 1.5
            while s <= b - 1.5:
                placed = False
                for shift in (0.0, 1.5, -1.5, 3.0, -3.0):
                    t = s + shift
                    if not a + 1.2 <= t <= b - 1.2:
                        continue
                    x, y = f.point(t, d)
                    crown = min(facade - FACADE_CLEAR_M, plan.crown_room(x, y, 13.0))
                    crown = min(crown, rng.uniform(2.6, 3.6))
                    if crown < 1.8:
                        continue
                    height = max(6.5, min(13.0, crown * 3.3 + rng.uniform(-0.5, 0.8)))
                    if not plan.clear(x, y, 0.0, _tree_envelope(height, crown), "tree"):
                        continue
                    if plan.camera is None and side == "near" and plan.fronting(f, t, crown):
                        continue  # no camera to check it against: none before a balcony
                    trees[side].append(t)
                    life["trees"].append(
                        dict(
                            position_m=[round(x, 3), round(y, 3)],
                            height_m=round(height, 2),
                            crown_radius_m=round(crown, 2),
                            species=species,
                            seed=rng.randrange(65536),
                        )
                    )
                    if in_lane:
                        bulb_outs.append((t, side))
                    placed = True
                    break
                s += TREE_PITCH_M + rng.uniform(-4.0, 4.0) if placed else 3.0
    for t, side in bulb_outs:
        d0, d1 = (
            (f.inner, f.inner + f.parking) if side == "near" else (f.outer - f.parking, f.outer)
        )
        life["pieces"].append(_bulb_out(f, t - BULB_OUT_M / 2, t + BULB_OUT_M / 2, d0, d1))

    # Parked cars and vans along each parking lane, heading the way that side's traffic does,
    # with gaps where the trees' bulb-outs stand; vans only where a van would hide nothing.
    if f.parking:
        for side, sign in sides():
            d = f.inner + f.parking / 2 if side == "near" else f.outer - f.parking / 2
            heading = along if f.near_heading * sign > 0 else along + math.pi
            holes = [
                (t - BULB_OUT_M / 2 - 0.6, t + BULB_OUT_M / 2 + 0.6)
                for t, where in bulb_outs
                if where == side
            ]
            vans = _minus(
                runs_for(d, VAN, "vehicle", heading, 1.2, PARKED_JUNCTION_M, 5.5), holes, 5.5
            )
            cars = _minus(
                runs_for(d, CAR, "vehicle", heading, 1.2, PARKED_JUNCTION_M, 5.0), holes, 5.0
            )
            cars = _minus(cars, vans, 5.0)
            rng = plan.rng(*rng_key, "parked", side)
            for kind, runs in (("mixed", vans), ("car", cars)):
                for a, b in _chunks(runs, CHUNK_M):
                    life["parked"].append(
                        _lane(f, kind, a, b, d, heading, PARKED_PER_100_M, rng, parked=True)
                    )

    # Moving cars, one lane each way, and cyclists on the cycle tracks (else at the
    # carriageway's edge), sparse.
    c0, c1 = f.carriageway
    width = c1 - c0
    lanes = []
    if width >= 5.0:
        lanes.append(("car", c0 + width / 4, 1, MOVING_PER_100_M))
        lanes.append(("car", c1 - width / 4, -1, MOVING_PER_100_M))
    else:
        lanes.append(("car", (c0 + c1) / 2, 1, MOVING_PER_100_M))
    if f.cycle is not None:
        lanes.append(("bike", f.cycle, 1, CYCLISTS_PER_100_M))
        if f.far_cycle is not None:
            lanes.append(("bike", f.far_cycle, -1, CYCLISTS_PER_100_M))
    elif width >= 5.0:
        lanes.append(("bike", c0 + 0.8, 1, CARRIAGEWAY_BIKES_PER_100_M))
        lanes.append(("bike", c1 - 0.8, -1, CARRIAGEWAY_BIKES_PER_100_M))
    for k, (kind, d, sign, density) in enumerate(lanes):
        heading = along if f.near_heading * sign > 0 else along + math.pi
        envelope = CAR if kind == "car" else BIKE
        rng = plan.rng(*rng_key, "moving", k)
        for a, b in runs_for(d, envelope, "vehicle", heading, 0.5, MOVING_JUNCTION_M, 20.0):
            life["traffic"].append(_lane(f, kind, a, b, d, heading, density * plan.density, rng))

    # Passers-by on the pavements, walking both ways along them.
    for side, _sign in sides():
        d0, d1 = (
            (0.6, f.pavement - 0.5) if side == "near" else (f.far_pavement + 0.5, f.far_line - 0.6)
        )
        if d1 - d0 < 1.2:
            continue

        def walkable(s, d0=d0, d1=d1):
            for d in (d0, (d0 + d1) / 2, d1):
                p = f.point(s, d)
                if not (
                    f.in_band(p, 0.6)
                    and f.clear_of_junctions(p, 1.0)
                    and plan.clear(p[0], p[1], 0.0, PERSON, "person")
                ):
                    return False
            return True

        rng = plan.rng(*rng_key, "crowd", side)
        for a, b in _chunks(_runs(stations, walkable, 4.0), CHUNK_M):
            ring = [f.point(a, d0), f.point(b, d0), f.point(b, d1), f.point(a, d1)]
            life["crowds"].append(
                dict(
                    points_m=[[round(x, 3), round(y, 3)] for x, y in ring],
                    per_100_m2=round(WALKERS_PER_100_M2 * plan.density, 3),
                    standing_share=0.2,
                    heading_deg=round(f.heading_deg(1), 2),
                    seed=rng.randrange(1_000_000),
                    clear_of_camera_m=NEAR_M["person"],
                )
            )

    # Street furniture on the pavements: lamp posts at the kerb, a bin by every other one, a
    # bike rack with bikes now and then, and bollards on the corners.
    for side, _sign in sides():
        if side == "near":
            kerb = f.pavement
            inward = -1  # towards the facade
        else:
            kerb = f.far_pavement
            inward = 1
        rng = plan.rng(*rng_key, "furniture", side)
        taken = [(t, 3.0) for t in trees[side]]

        def free(t, gap, taken=taken):
            return all(abs(t - u) >= max(gap, g) for u, g in taken)

        def put(kind, t, d, envelope, heading, extra=None, gap=2.0, taken=taken):
            x, y = f.point(t, d)
            if not (
                f.in_band((x, y), 1.0)
                and f.clear_of_junctions((x, y), 1.0)
                and plan.clear(x, y, heading, envelope, "prop")
            ):
                return False
            life["props"].append(
                dict(
                    kind=kind,
                    position_m=[round(x, 3), round(y, 3)],
                    rotation_deg=round(math.degrees(heading), 2),
                    **(extra or {}),
                )
            )
            taken.append((t, gap))
            return True

        base = _runs(
            stations,
            lambda s, kerb=kerb: (
                f.in_band(f.point(s, kerb), 1.0) and f.clear_of_junctions(f.point(s, kerb), 1.0)
            ),
            3.0,
        )
        lamp_d = kerb + inward * 0.45
        bin_d = kerb + inward * 0.6
        rack_d = kerb + inward * 0.5
        bollard_d = kerb + inward * 0.35
        # A rack's bikes stand along its local +y: towards the facade (or the far one).
        rack_heading = math.atan2(-inward * f.out[0], inward * f.out[1])
        # A lamp's arm reaches over the street.
        lamp_heading = math.atan2(-inward * f.out[1], -inward * f.out[0])
        offset = 0.0 if side == "near" else LAMP_PITCH_M / 2
        lamps = 0
        for a, b in base:
            # Bollards on the corners, where the pavement meets a crossing street.
            for end, inside in ((a, 1), (b, -1)):
                t = end + inside * 2.2
                if a + 2 <= t <= b - 2 and not f.clear_of_junctions(
                    f.point(end - inside * 2.0, kerb), 1.0
                ):
                    put("bollard", t, bollard_d, BOLLARDS, along, dict(count=3, width_m=1.3))
            t = a + 2.0 + offset
            while t <= b - 2.0:
                if free(t, 3.0) and put("street_lamp", t, lamp_d, LAMP, lamp_heading, gap=0.9):
                    lamps += 1
                    if lamps % 2 == 1 and free(t + 1.1, 0.8):
                        put("trash_can", t + 1.1, bin_d, BIN, along)
                t += LAMP_PITCH_M + rng.uniform(-3.0, 3.0)
            t = a + 9.0 + rng.uniform(0.0, 8.0)
            while t <= b - 3.0:
                if f.pavement >= 2.6 and free(t, 3.5):
                    put(
                        "bike_rack",
                        t,
                        rack_d,
                        RACK,
                        rack_heading,
                        dict(count=rng.choice((4, 5, 6))),
                    )
                t += RACK_PITCH_M + rng.uniform(-6.0, 6.0)


def _lane(f, kind, a, b, d, heading, density, rng, parked=False):
    ends = [f.point(a, d), f.point(b, d)]
    forward = math.cos(heading) * f.along[0] + math.sin(heading) * f.along[1] > 0
    if not forward:
        ends.reverse()
    lane = dict(
        kind=kind,
        points_m=[[round(x, 3), round(y, 3)] for x, y in ends],
        per_100_m=density,
        seed=rng.randrange(1_000_000),
    )
    if parked:
        lane["parked"] = True
    return lane


def _bulb_out(f, s0, s1, d0, d1):
    """A kerbed bulb-out of granite setts in the parking lane: a street_layout piece."""
    corners = [(s0, d0), (s1, d0), (s1, d1), (s0, d1)]
    turn = f.along[0] * f.out[1] - f.along[1] * f.out[0]
    if turn < 0:
        corners = corners[::-1]
    polygon = [list(f.point(s, d)) for s, d in corners]
    return dict(
        front=f.index,
        role="setts",
        sides="kerb",
        top_m=0.0,
        bottom_m=-0.2,
        polygon=[[round(v, 4) for v in p] for p in polygon],
        uv=[[s, d - d0] for s, d in corners],
    )


def _balcony_boxes(model, boxes):
    """Balcony boxes with their outward normals (from each balcony's rotation)."""
    out = {}
    for b in model.get("balconies", []):
        if b["id"] in boxes:
            r = math.radians(b["rotation_deg"])
            out[b["id"]] = (boxes[b["id"]], (-math.sin(r), math.cos(r)))
    return out


def _in_view(options, x, y):
    """Whether (x, y) is worth building for the explicit camera of `options`: within FAR_M of
    it, no more than BEHIND_M behind it (a crown there still shades the frame), and within
    VIEW_MARGIN_DEG of the frame's sides."""
    cx, cy, _ = options.camera_location_m
    tx, ty, _ = options.camera_target_m
    fx, fy = tx - cx, ty - cy
    norm = math.hypot(fx, fy)
    dx, dy = x - cx, y - cy
    if math.hypot(dx, dy) > FAR_M:
        return False
    if norm < 1e-6:
        return True
    ahead = (dx * fx + dy * fy) / norm
    if ahead < -BEHIND_M:
        return False
    if ahead <= 0:
        return True
    across = abs(dx * fy - dy * fx) / norm
    half = math.degrees(
        math.atan((options.camera_sensor_mm or 36) / 2 / (options.camera_lens_mm or 48))
    )
    return math.degrees(math.atan2(across, ahead)) <= half + VIEW_MARGIN_DEG


def plan(options, model, cull=True):
    """The street life of a render: its `options` (RenderOptions, camera resolved) on the
    build's render `model`. Empty when street_life is "off", the render not photoreal or its
    context neither a street with street_fronts nor a courtyard; "fixtures" (the default) lays
    no cars, cyclists or passers-by. A dict of TrafficLane, Crowd, Tree and
    CourtyardProp records ("traffic", "parked", "crowds", "trees", "props"), street_layout
    pieces for the trees' bulb-outs ("pieces"), and what each kind keeps from the camera
    ("near_m"). With an explicit camera and `cull` (one view, not a series whose shots look
    elsewhere), trees and furniture it cannot see are not built (_in_view; "culled" counts
    them): trees are most of the street life's cost."""
    life = dict(traffic=[], parked=[], crowds=[], trees=[], props=[], pieces=[])
    if options.street_life == "off" or not options.photoreal:
        return {}
    street = options.context == "street" and options.street_fronts
    if not street and options.context != "courtyard":
        return {}
    balcony_ids = [b["id"] for b in model.get("balconies", [])]
    framed = list(options.frame_element_ids or [])
    boxes = element_boxes(model, balcony_ids + framed)
    ground = ground_level(model, options.terrain_elevation_m)
    sight = None
    if options.camera_location_m is not None:
        watched = _balcony_boxes(model, boxes)
        watched.update({f"framed:{i}": (boxes[i], None) for i in framed if i in boxes})
        sight = Sight(options.camera_location_m, options.camera_target_m, watched)
    keep_out = [boxes[i] for i in balcony_ids if i in boxes]
    planner = Planner(options.seed, ground, sight, NEAR_M, keep_out, options.street_density)
    if street:
        fronts = [StreetFront.model_validate(f) for f in options.street_fronts]
        keep = street_separators(fronts)
        sections = [street_section(f) for f in fronts]
        for i in range(len(fronts)):
            _front_life(Front(i, fronts[i], keep[i], fronts, sections), planner, life)
    else:
        _courtyard_life(model, boxes, planner, life)
    if options.street_life == "fixtures":
        # Trees and furniture only, where "auto" stands them.
        life.update(traffic=[], parked=[], crowds=[])
    culled = 0
    if cull and options.camera_location_m is not None:
        for kind in ("trees", "props"):
            kept = [i for i in life[kind] if _in_view(options, *i["position_m"])]
            culled += len(life[kind]) - len(kept)
            life[kind] = kept
    return {
        "mode": options.street_life,
        "context": options.context,
        "near_m": dict(NEAR_M),
        "culled": culled,
        **life,
    }


def _courtyard_life(model, boxes, plan, life):
    """A courtyard's street life in front of the facade most balconies face: a bike rack or two
    with bikes, a row of bins and planters along it, clear of the balconies' footprints, and a
    tree where its crown keeps off them. The worker drops any that would stand inside the
    building or under it."""
    groups = {}
    for b in model.get("balconies", []):
        if b["id"] in boxes:
            groups.setdefault(round(b["rotation_deg"]) % 360, []).append(boxes[b["id"]])
    if not groups:
        return
    rotation, stack = max(groups.items(), key=lambda kv: (len(kv[1]), -kv[0]))
    r = math.radians(rotation)
    n = (-math.sin(r), math.cos(r))
    u = (n[1], -n[0])

    def across(x, y):
        return x * u[0] + y * u[1]

    def out(x, y):
        return x * n[0] + y * n[1]

    corners = [(x, y) for x0, y0, _, x1, y1, _ in stack for x in (x0, x1) for y in (y0, y1)]
    wall = min(out(x, y) for x, y in corners)
    front = max(out(x, y) for x, y in corners)
    spans = sorted(
        (min(across(x, y) for x in (b[0], b[3]) for y in (b[1], b[4])),
         max(across(x, y) for x in (b[0], b[3]) for y in (b[1], b[4])))
        for b in stack
    )  # fmt: skip
    lo, hi = spans[0][0], max(s1 for _, s1 in spans)
    gaps = []
    edge = lo
    for s0, s1 in spans:
        if s0 - edge >= 2.4:
            gaps.append((edge, s0))
        edge = max(edge, s1)

    def at(s, d):
        return (s * u[0] + d * n[0], s * u[1] + d * n[1])

    def footprint_free(x, y, radius):
        for x0, y0, _, x1, y1, _ in stack:
            if x0 - radius < x < x1 + radius and y0 - radius < y < y1 + radius:
                return False
        return True

    rng = plan.rng("courtyard")
    heading_along = math.atan2(u[1], u[0])

    def put(kind, s, d, envelope, heading, extra=None):
        x, y = at(s, d)
        if not footprint_free(x, y, 0.6) or not plan.clear(x, y, heading, envelope, "prop"):
            return False
        life["props"].append(
            dict(
                kind=kind,
                position_m=[round(x, 3), round(y, 3)],
                rotation_deg=round(math.degrees(heading), 2),
                **(extra or {}),
            )
        )
        return True

    # Bins against the wall past the stacks' ends, bikes in racks out in the yard, a planter
    # or two in the gaps between the stacks.
    for k in range(3):
        put("trash_can", hi + 1.2 + k * 0.85, wall + 0.6, BIN, heading_along + math.pi / 2)
    rack_d = front + 2.2
    # Bikes towards the facade: the rack's local +y along -n.
    rack_heading = math.atan2(n[0], -n[1])
    for s in (lo + 1.5, (lo + hi) / 2 + rng.uniform(-1.0, 1.0)):
        put("bike_rack", s, rack_d, RACK, rack_heading, dict(count=rng.choice((4, 5, 6))))
    for g0, g1 in gaps[:2]:
        put("planter", (g0 + g1) / 2, wall + 0.6, ((0.0, 0.6, 0.0, 1.3),), heading_along)
    put("planter", lo - 1.4, wall + 0.6, ((0.0, 0.6, 0.0, 1.3),), heading_along)
    # A tree out in the yard, its crown clear of the balconies.
    for s in ((lo + hi) / 2, lo - 4.0, hi + 4.0):
        for d in (front + 5.5, front + 7.5):
            x, y = at(s, d)
            crown = min(rng.uniform(2.4, 3.2), plan.crown_room(x, y, 10.0))
            if crown < 1.8:
                continue
            height = max(6.0, min(10.0, crown * 3.2))
            if plan.clear(x, y, 0.0, _tree_envelope(height, crown), "tree"):
                life["trees"].append(
                    dict(
                        position_m=[round(x, 3), round(y, 3)],
                        height_m=round(height, 2),
                        crown_radius_m=round(crown, 2),
                        species="birch" if rng.random() < 0.5 else "blossom",
                        seed=rng.randrange(65536),
                    )
                )
                return
