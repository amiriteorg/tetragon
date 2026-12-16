"""FreeCAD-side geometry. Standard library only; safe to import in FreeCAD's bundled Python.

Each element is an Arch Component with persistent parameters and a recompute proxy. The public
project must be validated by tetragon.models before this module is invoked by the worker.
"""

import contextlib
import importlib
import json
import math

from tetragon.wall_arcs import host_for
from tetragon.wall_joins import yields


def bootstrap():
    import sys
    from pathlib import Path

    resources = Path(sys.executable).resolve().parent.parent
    if (resources / "lib" / "FreeCAD.so").exists():
        sys.path.insert(0, str(resources / "lib"))
    # FreeCAD runs its start-up script in __main__'s namespace. From 26.3 it ends by deleting
    # every module bound there, the caller's own imports included (json, math), and the helper
    # names it used itself (Path). Put back whatever the caller had; FreeCAD's additions stay.
    main = vars(sys.modules["__main__"]) if "FreeCAD" not in sys.modules else {}
    caller = dict(main)
    import FreeCAD as App

    for name, value in caller.items():
        if main.get(name) is not value:
            main[name] = value

    home = Path(App.getHomePath())
    for root in (home / "Mod", resources / "Mod"):
        if root.exists():
            sys.path.append(str(root))
            sys.path.extend(str(p) for p in root.iterdir() if p.is_dir())
    return App


_SERIAL = {"state": None}  # None: not yet; True: nothing more to do; False: cannot be done


def serial_booleans():
    """Run OpenCASCADE's parallel algorithms (booleans, meshing) on the calling thread only,
    where OCC's thread pool can crash when a child process exits.

    OCC before 8.0 waits for its pool's workers with Standard_Condition::Wait(), which calls
    pthread_cond_wait once rather than in a loop, so a spurious wakeup ends the wait (OCC 8.0
    rewrote it on std::condition_variable with a predicate). On macOS a signal handled on a
    waiting thread is one: Qt handles SIGCHLD whenever a child process exits, and Tetragon's
    builds and live edits are child processes. A boolean then carries on while a worker is still
    in its last step, and the worker crashes on freed data. With no workers nothing waits. Only
    macOS is switched: that is where the crash is shown.

    Call it before starting a child, while no boolean runs: OCC's Init() throws (and through
    ctypes that aborts) if another thread starts a parallel job between the in-use check and it.
    Returns True when there is nothing more to do (switched, or not needed: another platform,
    OCC 8 or later, outside FreeCAD), False when it is needed but not done: a boolean is running
    (call again later), or it cannot be done here, which it reports once on FreeCAD's console."""
    if _SERIAL["state"] is not None:
        return _SERIAL["state"]
    import sys

    try:
        import FreeCAD as App
        import Part
    except ImportError:
        _SERIAL["state"] = True
        return True
    if sys.platform != "darwin" or int(Part.OCC_VERSION.split(".")[0]) >= 8:
        _SERIAL["state"] = True
        return True
    switched = _one_thread_pool()
    if switched is None:
        _SERIAL["state"] = False
        App.Console.PrintWarning(
            f"Tetragon: OCC {Part.OCC_VERSION}'s thread pool cannot be made serial; "
            "booleans may crash when a child process exits.\n"
        )
        return False
    if switched:
        _SERIAL["state"] = True
    return switched  # False: a boolean is running; the next call tries again


def _one_thread_pool():
    """Init OCC's default thread pool to the calling thread and no workers: True when done,
    False when a parallel job is running (try again later), None when it cannot be done here
    (FreeCAD's OCC doesn't export the pool's symbols)."""
    import ctypes

    try:
        # Symbols of the images already loaded: FreeCAD's own OCC, never a second copy.
        loaded = ctypes.CDLL(None)
        default_pool = loaded["_ZN14OSD_ThreadPool11DefaultPoolEi"]  # DefaultPool(int)
        in_use = loaded["_ZN14OSD_ThreadPool7IsInUseEv"]  # IsInUse()
        init = loaded["_ZN14OSD_ThreadPool4InitEi"]  # Init(int)
    except (OSError, AttributeError):
        return None
    default_pool.restype, default_pool.argtypes = ctypes.c_void_p, [ctypes.c_int]
    in_use.restype, in_use.argtypes = ctypes.c_bool, [ctypes.c_void_p]
    init.restype, init.argtypes = None, [ctypes.c_void_p, ctypes.c_int]
    # DefaultPool returns a reference to the pool's handle, whose first field is the pool.
    pool = ctypes.c_void_p.from_address(default_pool(-1)).value
    if in_use(pool):
        return False
    init(pool, 1)
    return True


def serial_parts():
    """OCC's meshing and booleans on the calling thread only, in a build's part (a sheet, the
    room audit). The parts already run side by side, a process per core, so OCC's own pool in
    each only oversubscribes the cores: the showcase's views drew in 3.3 s instead of 3.9, with
    the same SVGs (docs/quality-and-speed.md). Call it at the start, before any parallel job.
    True when switched."""
    return bool(_one_thread_pool())


def vector(p):
    import FreeCAD as App

    return App.Vector(*p)


def prism(points, direction):
    import Part

    vertices = [vector(p) for p in points]
    return Part.Face(Part.makePolygon(vertices + vertices[:1])).extrude(vector(direction))


def form_shape(spec, elevation):
    """Revit's Model In-Place forms (models.Form): its outline extruded up its height; a Blend
    lofted (ruled) from the outline at its base to its top outline; a Revolution, its profile
    (radius, height) turned a full turn about the vertical axis at its axis."""
    import Part

    z = elevation + spec.get("base_mm", 0)
    shape = spec.get("shape", "extrusion")
    if shape == "blend":

        def wire(points, height):
            vertices = [vector((x, y, height)) for x, y in points]
            return Part.makePolygon(vertices + vertices[:1])

        return Part.makeLoft([wire(spec["outline"], z),
                              wire(spec["top_outline"], z + spec["height_mm"])], True, True)  # fmt: skip
    if shape == "revolution":
        ax, ay = spec["axis"]
        vertices = [vector((ax + r, ay, z + h)) for r, h in spec["profile"]]
        face = Part.Face(Part.makePolygon(vertices + vertices[:1]))
        solid = face.revolve(vector((ax, ay, z)), vector((0, 0, 1)), 360)
        return Part.Solid(Part.Shell(solid.Faces)) if solid.ShapeType != "Solid" else solid
    return prism([(x, y, z) for x, y in spec["outline"]], (0, 0, spec["height_mm"]))


def curtain_system_shape(spec, host, elevation):
    """Revit's Curtain System by Face (tetragon.curtain_system): its glass panels first, then
    its Solid panels, its mullions and its door panels' frames, on the faces of its form
    `host`, each centred on its face; Empty cells have none."""
    import Part

    from tetragon.curtain_system import layout, to_model

    panel, depth, w = spec["grid"]["panel_mm"], spec["depth_mm"], spec["grid"]["mullion_width_mm"]

    def plate(f, ring, out, thickness):
        """A flat polygon of face f, (u, v) points, `out` off it, grown `thickness` outward."""
        vertices = [vector(to_model(f, p, out)) for p in ring]
        face = Part.Face(Part.makePolygon(vertices + vertices[:1]))
        return face.extrude(vector(f["normal"]) * thickness)

    from tetragon.curtain import DOOR_DEPTH_MM

    door = min(depth, DOOR_DEPTH_MM)
    panels, solid, mullions, frames = [], [], [], []
    for f in layout(spec, host, elevation):
        outline = None
        for (u0, u1, v0, v1), whole in f["cells"]:
            rect = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
            if whole:
                panels.append(plate(f, rect, -panel / 2, panel))
                continue
            # A cell the face's edge crosses: the glass trimmed to the face.
            if outline is None:
                outline = plate(f, f["ring"], -panel / 2 - 1, panel + 2)
            trimmed = plate(f, rect, -panel / 2, panel).common(outline)
            panels += [s for s in trimmed.Solids if s.Volume > 1]
        for u0, u1, v0, v1 in f["solid"]:  # Solid panels: opaque, the glass's thickness
            solid.append(plate(f, [(u0, v0), (u1, v0), (u1, v1), (u0, v1)], -panel / 2, panel))
        for u0, u1, v0, v1 in f["frames"]:  # door panels' stiles and rails, thinner
            frames.append(plate(f, [(u0, v0), (u1, v0), (u1, v1), (u0, v1)], -door / 2, door))
        for a, b in f["mullions"]:
            length = math.dist(a, b)
            if length < 1:
                continue
            nu, nv = -(b[1] - a[1]) / length * w / 2, (b[0] - a[0]) / length * w / 2
            ring = [(a[0] + nu, a[1] + nv), (b[0] + nu, b[1] + nv),
                    (b[0] - nu, b[1] - nv), (a[0] - nu, a[1] - nv)]  # fmt: skip
            mullions.append(plate(f, ring, -depth / 2, depth))
    if not panels and not mullions:
        raise ValueError(f"{spec['id']}: its faces hold no grid")
    return Part.makeCompound(panels + solid + mullions + frames)


def falls_solid(outline, drains, z0, z1):
    """A floor's top layer laid to falls (tetragon.floor_falls): flat underneath at z0, its
    top the planes from its edges at z1 down to its drains [(point, depth_mm)]."""
    import Part

    from tetragon.floor_falls import _turning, surface

    triangles = surface(outline, drains, z1)
    ring = [tuple(p[:2]) for p in outline]
    if _turning(ring) < 0:
        ring = ring[::-1]  # anticlockwise, as the surface's

    def face(points):
        vertices = [vector(p) for p in points]
        return Part.Face(Part.makePolygon(vertices + vertices[:1]))

    faces = [face(t) for t in triangles]
    faces.append(face([(x, y, z0) for x, y in reversed(ring)]))
    for i, (ax, ay) in enumerate(ring):
        bx, by = ring[(i + 1) % len(ring)]
        faces.append(face([(ax, ay, z0), (bx, by, z0), (bx, by, z1), (ax, ay, z1)]))
    solid = Part.Solid(Part.Shell(faces))
    if solid.Volume < 0:
        solid.reverse()
    return solid


def ruled_warp(outline, offsets, z0, thickness):
    """A warped floor whose outline is two rails, the first half and the second back the
    other way, each corner at its partner's height (a curved ramp: placing.curved_ramp), as
    one smooth solid: its top, underside and sides ruled between the rails' splines, so plans
    and renders show no facets. None for any other warp, or where it doesn't build."""
    import Part

    n = len(outline)
    m = n // 2
    if n % 2 or m < 3 or any(abs(offsets[i] - offsets[n - 1 - i]) > 1e-6 for i in range(m)):
        return None
    first = [(float(x), float(y), float(z)) for (x, y), z in zip(outline[:m], offsets[:m],
                                                                  strict=True)]  # fmt: skip
    second = [(float(x), float(y), float(z))
              for (x, y), z in zip(outline[m:][::-1], offsets[m:][::-1], strict=True)]  # fmt: skip

    def rail(points, lift):
        curve = Part.BSplineCurve()
        curve.interpolate([vector((x, y, z0 + z + lift)) for x, y, z in points])
        return curve.toShape()

    try:
        a0, a1 = rail(first, 0), rail(first, thickness)
        b0, b1 = rail(second, 0), rail(second, thickness)
        faces = [Part.makeRuledSurface(a1, b1), Part.makeRuledSurface(a0, b0),
                 Part.makeRuledSurface(a0, a1), Part.makeRuledSurface(b0, b1)]  # fmt: skip
        for i in (0, m - 1):
            (ax, ay, az), (bx, by, bz) = first[i], second[i]
            quad = [vector(p) for p in ((ax, ay, z0 + az), (bx, by, z0 + bz),
                                        (bx, by, z0 + bz + thickness),
                                        (ax, ay, z0 + az + thickness))]  # fmt: skip
            faces.append(Part.Face(Part.makePolygon([*quad, quad[0]])))
        shell = Part.Shell(Part.makeShell(faces).Faces)
        shell.sewShape()
        solid = Part.Solid(Part.Shell(shell.Faces))
        if solid.Volume < 0:
            solid.reverse()
        if not solid.isValid() or solid.Volume <= 0:
            return None
        return solid
    except Part.OCCError:
        return None


def warped_solid(outline, offsets, z0, thickness):
    """A floor layer warped through its corners' heights (models.Slab.vertex_offsets_mm,
    tetragon.floor_falls.warped): its underside the triangulated outline at z0 plus each
    corner's offset, its top `thickness` above, its sides plumb."""
    import Part

    from tetragon.floor_falls import _turning, warped

    ruled = ruled_warp(outline, offsets, z0, thickness)
    if ruled is not None:
        return ruled
    triangles = warped(outline, offsets)
    ring = [(float(p[0]), float(p[1])) for p in outline]
    heights = [float(v) for v in offsets]
    if _turning(ring) < 0:
        ring, heights = ring[::-1], heights[::-1]

    def face(points):
        vertices = [vector(p) for p in points]
        return Part.Face(Part.makePolygon(vertices + vertices[:1]))

    faces = []
    for a, b, c in triangles:
        faces.append(face([(*p[:2], z0 + p[2] + thickness) for p in (a, b, c)]))
        faces.append(face([(*p[:2], z0 + p[2]) for p in (a, c, b)]))
    for i, (ax, ay) in enumerate(ring):
        j = (i + 1) % len(ring)
        bx, by = ring[j]
        za, zb = z0 + heights[i], z0 + heights[j]
        faces.append(face([(ax, ay, za), (bx, by, zb), (bx, by, zb + thickness),
                           (ax, ay, za + thickness)]))  # fmt: skip
    solid = Part.Solid(Part.Shell(faces))
    if solid.Volume < 0:
        solid.reverse()
    return solid


def wall_transform(wall, elevation):
    import FreeCAD as App

    dx, dy = wall["end"][0] - wall["start"][0], wall["end"][1] - wall["start"][1]
    return App.Placement(
        vector((*wall["start"], elevation + wall["base_mm"])),
        App.Rotation(vector((0, 0, 1)), math.degrees(math.atan2(dy, dx))),
    )


def moved(shape, placement):
    import Part

    # FeaturePython assignment adopts the object's top-level Placement. Keep the
    # transform on a child of an identity compound so it survives assignment.
    # transformGeometry converts planes to splines and gives conservative boolean
    # bounds that can include the opening cutter's extra clearance.
    child = shape.copy()
    child.Placement = placement.multiply(child.Placement)
    return Part.makeCompound([child])


def arched_solid(width, height, rise, inset, bottom, depth):
    """A round-headed opening's outline, `inset` in from its outer edge, from `bottom` up,
    extruded `depth` through the wall centred on y = 0; wall-local x across (0 to `width`), z
    up. The outer circle rises `rise` over its spring line to the crown at `height`."""
    import Part

    # Concentric circular heads preserve true frame thickness; no faceted
    # silhouette or rectangular glass hidden behind an ornamental arch.
    radius = width * width / (8 * rise) + rise / 2
    r, half = radius - inset, width / 2 - inset
    spring = (
        height - radius + math.sqrt(max(0.0, r * r - half * half))
        if r >= half - 1e-9 and half > 0
        else None
    )
    if spring is None or bottom >= spring:
        raise ValueError("Arch framing leaves no valid opening")
    y = -depth / 2
    a, b = vector((inset, y, bottom)), vector((width - inset, y, bottom))
    c, d = vector((width - inset, y, spring)), vector((inset, y, spring))
    arc = Part.Arc(c, vector((width / 2, y, height - inset)), d).toShape()
    wire = Part.Wire([Part.makeLine(a, b), Part.makeLine(b, c), arc, Part.makeLine(d, a)])
    return Part.Face(wire).extrude(vector((0, depth, 0)))


def arched_window(spec, parts, glazing, panes):
    """A round-headed window's joinery from its rectangular one (opening_shape's `parts`: the
    four frame members, then mullions, transoms and any bars; `glazing`: each pane's sash ring
    and glass, or its glass alone): the frame's sides and head follow the arch, and what the
    top row holds is cut to the frame's inner arch, each sash keeping its band along it and
    its glass inside that. Panes below the arch are left as they are."""
    import Part

    w, h, d, f = (spec[k] for k in ("width_mm", "height_mm", "depth_mm", "frame_mm"))
    rise, sash = spec["arch_rise_mm"], spec.get("sash_mm", 0)

    def arch(inset, bottom, depth):
        return arched_solid(w, h, rise, inset, bottom, depth)

    inside = arch(f, -1, d + 2)
    frame = arch(0, 0, d).cut(inside).removeSplitter()
    kept = [part.common(inside) for part in parts[4:]]
    parts = [frame, parts[3], *(part for part in kept if part.Volume > 1e-6)]
    within = arch(f + sash, -1, d + 2) if sash else inside
    spring = h - rise  # the outer spring line: nothing lower meets the arch
    step = 2 if sash else 1
    out = []
    for k, pane in enumerate(panes):
        items = glazing[k * step : (k + 1) * step]
        if pane["z_mm"] + pane["height_mm"] <= spring:
            out += items
            continue
        if sash:
            ring, glass = items
            band = (
                Part.makeBox(
                    pane["width_mm"],
                    d - 4,
                    pane["height_mm"],
                    vector((pane["x_mm"], -d / 2 + 2, pane["z_mm"])),
                )
                .common(inside)
                .cut(within)
            )
            out += [ring.common(inside).fuse(band).removeSplitter(), glass.common(within)]
        else:
            out.append(items[0].common(within))
    return parts, out


def opening_cutter(spec, wall, elevation, joined=None):
    import Part

    if spec.get("arch_rise_mm"):
        # An arched door's opening follows its head, leaving the wall whole beside the crown.
        w, h, rise = spec["width_mm"], spec["height_mm"], spec["arch_rise_mm"]
        shape = arched_solid(w, h, rise, 0, 0, wall["thickness_mm"] + 2)
        shape.translate(vector((spec["offset_mm"], 0, spec["sill_mm"])))
    else:
        shape = Part.makeBox(
            spec["width_mm"],
            wall["thickness_mm"] + 2,
            spec["height_mm"],
            vector((spec["offset_mm"], -wall["thickness_mm"] / 2 - 1, spec["sill_mm"])),
        )
    main = moved(shape, wall_transform(wall, elevation))
    # The wall gives up a pocket for the head arch and the sill's bearing.
    extra = [head_arch_shape(spec, wall, elevation, joined)] if spec.get("head_arch") else []
    if spec.get("external_sill"):
        extra.append(external_sill_shape(spec, wall, elevation))
    return Part.makeCompound([main, *extra]) if extra else main


def head_arch_shape(spec, wall, elevation, joined=None):
    """The opening's head arch (stik): a segmental band on the host wall's exterior face (local
    -y), `proud_mm` out from it and `depth_mm` into it; see `head_arch_geometry`.

    `joined` holds the walls met at the host's ends as (spec, elevation) pairs (see
    `head_arch_neighbours`). Where the band runs into one of them it is trimmed to that wall's
    solid, as a stik dies into a corner. Refused: a trim that would cut the arch over the
    opening, between its jambs, and an arch left standing past its host's end, in the air.
    None, as in documents saved before corner trimming, keeps the whole band.
    """
    import Part

    from tetragon.opening_layout import head_arch_geometry

    arch = spec["head_arch"]
    shape = head_arch_geometry(spec)
    front = -wall["thickness_mm"] / 2 - arch["proud_mm"]
    depth = arch["proud_mm"] + arch["depth_mm"]
    x0, x1, z0, z1 = shape["bounds"]
    if shape["centre"] is None:
        band = Part.makeBox(x1 - x0, depth, z1 - z0, vector((x0, front, z0)))
    else:
        (cx, cz), (inner, outer), (left, right) = shape["centre"], shape["radii"], shape["angles"]

        def point(radius, angle):
            return vector((cx + radius * math.cos(angle), front, cz + radius * math.sin(angle)))

        top = math.pi / 2
        wire = Part.Wire(
            [
                Part.Arc(point(inner, right), point(inner, top), point(inner, left)).toShape(),
                Part.makeLine(point(inner, left), point(outer, left)),
                Part.Arc(point(outer, left), point(outer, top), point(outer, right)).toShape(),
                Part.makeLine(point(outer, right), point(inner, right)),
            ]
        )
        band = Part.Face(wire).extrude(vector((0, depth, 0)))
    band = moved(band, wall_transform(wall, elevation))
    corner = [(o, z) for o, z in joined or () if touches(wall, o)]
    if not corner:
        return band
    walls, half = [(wall, elevation), *joined], wall["thickness_mm"] / 2

    def local_box(xa, xb, ya, yb):
        box = Part.makeBox(xb - xa, yb - ya, z1 - z0 + 2, vector((xa, ya, z0 - 1)))
        return moved(box, wall_transform(wall, elevation))

    span = local_box(spec["offset_mm"], spec["offset_mm"] + spec["width_mm"], front - 1, half + 1)
    trimmed = band
    for other, z in corner:
        # The neighbour's own solid, as wall_shape builds it: its envelope less those of the
        # walls at the corner that take precedence over it.
        tool = wall_envelope(other, z, walls)
        if not tool.BoundBox.intersect(trimmed.BoundBox):
            continue
        for rival, rz in [(wall, elevation), *corner]:
            if rival["id"] != other["id"] and yields(other, rival):
                cut = wall_envelope(rival, rz, walls)
                if tool.BoundBox.intersect(cut.BoundBox):
                    tool = tool.cut(cut)
        overlap = trimmed.common(tool)
        if overlap.Volume <= 1e-6:
            continue
        if overlap.common(span).Volume > 1:
            raise ValueError(
                f"{spec['id']}: head arch collides with {other['id']} over the opening"
            )
        trimmed = trimmed.cut(tool)
    # What is left in the wall must lie in its host: past the host's end, beyond what the
    # corner wall takes, it would stand in the air.
    inside = trimmed.common(local_box(x0 - 1, x1 + 1, -half, half + 1))
    if inside.cut(wall_envelope(wall, elevation, walls)).Volume > 1:
        raise ValueError(f"{spec['id']}: head arch runs past the end of {wall['id']}")
    if trimmed is band:
        return band
    solids = [s for s in trimmed.Solids if s.Volume > 1]
    if len(solids) != 1:
        raise ValueError(f"{spec['id']}: the corners split its head arch")
    return Part.makeCompound(solids)


def external_sill_shape(spec, wall, elevation):
    """Sloped projecting sill, with explicit side overhang and wall bearing pocket."""
    detail = spec["external_sill"]
    front = -wall["thickness_mm"] / 2
    recess = spec.get("recess_mm")
    frame_front = -spec["depth_mm"] / 2 if recess is None else front + recess
    outer, inner = front - detail["projection_mm"], frame_front + detail["embed_mm"]
    drop = (inner - outer) * math.tan(math.radians(detail["slope_deg"]))
    z, t = spec["sill_mm"], detail["thickness_mm"]
    x = spec["offset_mm"] - detail["side_overhang_mm"]
    shape = prism(
        [(x, outer, z - drop), (x, inner, z), (x, inner, z - t), (x, outer, z - drop - t)],
        (spec["width_mm"] + 2 * detail["side_overhang_mm"], 0, 0),
    )
    return moved(shape, wall_transform(wall, elevation))


def wall_footprint(spec, neighbours, lower, upper):
    """Layer footprint, its ends shaped by the walls they join (tetragon.wall_joins): a common
    mitre plane at a mitred corner of two walls; at a butt joint, each wall running to the
    outer face of the other, the one that butts later cut back to the other's face."""
    from tetragon.wall_joins import corner, join

    length = math.dist(spec["start"], spec["end"])
    ux, uy = ((spec["end"][i] - spec["start"][i]) / length for i in range(2))
    half = spec["thickness_mm"] / 2
    caps = []
    for endpoint, x in (("start", 0), ("end", length)):
        p = spec[endpoint]
        touching = []
        for other in neighbours:
            ox, oy = other["start"]
            dx, dy = other["end"][0] - ox, other["end"][1] - oy
            t = max(0, min(1, ((p[0] - ox) * dx + (p[1] - oy) * dy) / (dx * dx + dy * dy)))
            if math.dist(p, (ox + t * dx, oy + t * dy)) < 1e-6:
                touching.append(other)
        cap = [x, x]
        if len(touching) == 1:
            other = touching[0]
            other_end = next((k for k in ("start", "end") if math.dist(p, other[k]) < 1e-6), None)
            if other_end:
                ol = math.dist(other["start"], other["end"])
                vx, vy = ((other["end"][i] - other["start"][i]) / ol for i in range(2))
                cross = ux * vy - uy * vx
                how = corner(
                    join(spec, endpoint),
                    join(other, other_end),
                    other.get("role", "unspecified") == spec.get("role", "unspecified"),
                )
                if abs(cross) > 1e-8 and how != "none":
                    reverse = -1 if endpoint == other_end else 1
                    # A butt joint runs to the other wall's face away from this wall's body.
                    body = 1 if endpoint == "start" else -1
                    outer = -1 if (-vy * ux + vx * uy) * body > 0 else 1
                    cap = []
                    for side in (-1, 1):
                        # Where this side meets the other's corresponding side (a mitre) or
                        # its outer face (a butt joint).
                        offset = side * reverse if how == "miter" else outer
                        a = (p[0] - uy * half * side, p[1] + ux * half * side)
                        b = (
                            p[0] - vy * other["thickness_mm"] / 2 * offset,
                            p[1] + vx * other["thickness_mm"] / 2 * offset,
                        )
                        along = ((b[0] - a[0]) * vy - (b[1] - a[1]) * vx) / cross
                        if how == "miter" and other.get("_arc"):
                            # A curved wall's face, not its tangent's: where this side meets it.
                            from tetragon.wall_arcs import face_circle, line_circle

                            centre, radius = face_circle(
                                other["_arc"], other["thickness_mm"] / 2 * offset
                            )
                            roots = line_circle(a, (ux, uy), centre, radius)
                            if roots:
                                along = min(roots, key=lambda t, along=along: abs(t - along))
                        if abs(along) > min(
                            length / 2, ol / 2, 4 * max(half, other["thickness_mm"] / 2)
                        ):
                            raise ValueError(
                                f"Wall corner {spec['id']}/{other['id']} needs an explicit acute-junction detail"
                            )
                        cap.append(x + along)
        caps.append([cap[0] + (y + half) / (2 * half) * (cap[1] - cap[0]) for y in (lower, upper)])
    if min(caps[1][i] - caps[0][i] for i in range(2)) <= 1e-6:
        raise ValueError(f"Wall {spec['id']} is too short for its joined corners")
    return [
        (caps[0][0], lower, 0),
        (caps[1][0], lower, 0),
        (caps[1][1], upper, 0),
        (caps[0][1], upper, 0),
    ]


def touches(spec, other):
    """Whether the other wall's centre line passes through one of this wall's end points.

    Only such walls can change a wall's footprint (see wall_footprint). A curved wall
    (tetragon.wall_arcs) touches at its ends only: one of its end points must be the other's
    joined point, as its tangent there stands in for it (joined_neighbour). Curtain walls join
    no other.
    """
    if spec.get("curtain") or other.get("curtain"):
        return False  # curtain walls end square and join no other
    if other.get("arc_mm"):  # through one of the curved wall's end points
        return any(math.dist(p, other[k]) < 1e-6 for p in (spec["start"], spec["end"])
                   for k in ("start", "end"))  # fmt: skip
    ox, oy = other["start"]
    dx, dy = other["end"][0] - ox, other["end"][1] - oy
    length2 = dx * dx + dy * dy
    for p in (spec["start"], spec["end"]):
        t = max(0, min(1, ((p[0] - ox) * dx + (p[1] - oy) * dy) / length2))
        if math.dist(p, (ox + t * dx, oy + t * dy)) < 1e-6:
            return True
    return False


# The recompute whose element parameters are held fixed, if one is running (see fixed_parameters).
_fixed = None


class BoxGrid:
    """Plan boxes (x0, y0, x1, y1) entered in every cell of a coarse grid that they overlap.

    `near` returns a superset of the boxes that overlap or touch a query box, never fewer, so
    callers keep their exact tests and only skip the pairs that cannot pass them.
    """

    # A box over more cells than this is near every query instead.
    LARGE = 4096

    def __init__(self, boxes, cell=2000.0):
        self.cell, self.cells, self.large, self.count = cell, {}, [], len(boxes)
        for index, box in enumerate(boxes):
            keys = self.keys(box)
            if keys is None:
                self.large.append(index)
            for key in keys or ():
                self.cells.setdefault(key, []).append(index)

    def keys(self, box):
        x0, y0, x1, y1 = (math.floor(v / self.cell) for v in box)
        if (x1 - x0 + 1) * (y1 - y0 + 1) > self.LARGE:
            return None
        return [(i, j) for i in range(x0, x1 + 1) for j in range(y0, y1 + 1)]

    def near(self, box):
        """Indices of the boxes that may overlap `box`, in the order they were given."""
        keys = self.keys(box)
        if keys is None:
            return list(range(self.count))
        found = set(self.large)
        for key in keys:
            found.update(self.cells.get(key, ()))
        return sorted(found)


def line_box(spec, pad):
    """A wall's centre line's plan box, `pad` larger on every side."""
    xs, ys = (spec["start"][0], spec["end"][0]), (spec["start"][1], spec["end"][1])
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def touching(spec, walls):
    """The (spec, elevation) pairs in `walls`, other than `spec`'s own, that touch it (see
    touches), in their order. The walls of a recompute with fixed parameters are looked up in
    its grid (see FixedParameters.touching)."""
    if _fixed is not None and walls is _fixed.walls:
        return _fixed.touching(spec)
    return [(joined_neighbour(spec, o), z) for o, z in walls
            if o["id"] != spec["id"] and touches(spec, o)]  # fmt: skip


def joined_neighbour(spec, other):
    """The wall `spec` joins as its corner sees it: a curved one as the straight wall along
    its tangent at the shared end (wall_arcs.tangent_proxy); any other as it is."""
    if not other.get("arc_mm"):
        return other
    from tetragon.wall_arcs import tangent_proxy

    for k in ("start", "end"):
        if any(math.dist(p, other[k]) < 1e-6 for p in (spec["start"], spec["end"])):
            return tangent_proxy(other, k)
    return other


def head_arch_neighbours(spec, elevation, walls):
    """The walls that can trim a head arch in this wall (see head_arch_shape), as [spec,
    elevation] pairs from `walls`: those joined at its ends (see touches), and those joined to
    them, so the corner walls' envelopes come out as built. Walls clear of its height are left
    out."""
    bottom = elevation + spec["base_mm"]
    level = [
        (o, z)
        for o, z in walls
        if o["id"] != spec["id"]
        and z + o["base_mm"] < bottom + spec["height_mm"] - 1e-6
        and z + o["base_mm"] + o["height_mm"] > bottom + 1e-6
    ]
    corner = [o for o, _ in level if touches(spec, o)]
    return [[o, z] for o, z in level if o in corner or any(touches(c, o) for c in corner)]


def envelope_reach(spec, elevation, pad):
    """Conservative box around a wall envelope, including its mitred end caps."""
    xs, ys = (spec["start"][0], spec["end"][0]), (spec["start"][1], spec["end"][1])
    if spec.get("arc_mm"):
        from tetragon.wall_arcs import polyline

        line = polyline(spec)
        xs, ys = [p[0] for p in line], [p[1] for p in line]
        pad += spec["thickness_mm"] / 2
    bottom = elevation + spec["base_mm"]
    return (
        min(xs) - pad,
        min(ys) - pad,
        bottom - 1,
        max(xs) + pad,
        max(ys) + pad,
        bottom + spec["height_mm"] + 1,
    )


def wall_envelope(spec, elevation, neighbours, lower=None, upper=None):
    """Uncut wall/layer, split in height so unequal-height joins stay local."""
    bottom = elevation + spec["base_mm"]
    top = bottom + spec["height_mm"]
    if spec.get("arc_mm"):
        return joined_curve(spec, bottom, top, lower, upper,
                            [o for o, _ in touching(spec, neighbours)])  # fmt: skip
    # Distant walls cannot change the footprint, so they add no height slices.
    spans = [
        (o, z + o["base_mm"], z + o["base_mm"] + o["height_mm"])
        for o, z in touching(spec, neighbours)
    ]
    stops = sorted({bottom, top} | {z for _, lo, hi in spans for z in (lo, hi) if bottom < z < top})
    lower = -spec["thickness_mm"] / 2 if lower is None else lower
    upper = spec["thickness_mm"] / 2 if upper is None else upper
    shapes = []
    for lo, hi in zip(stops, stops[1:], strict=False):
        active = [o for o, a, b in spans if a < hi - 1e-6 and b > lo + 1e-6]
        footprint = wall_footprint(spec, active, lower, upper)
        shapes.append(
            moved(prism(footprint, (0, 0, hi - lo)), wall_transform(spec, lo - spec["base_mm"]))
        )
    return shapes[0].multiFuse(shapes[1:]).removeSplitter() if len(shapes) > 1 else shapes[0]


def curved_envelope(spec, bottom, top, lower=None, upper=None, span=None):
    """A curved wall's solid (tetragon.wall_arcs), or one layer of it (`lower` to `upper`
    across, + to its left): the band between two arcs, its ends square to the arc, from
    `bottom` to `top`; along its centre line from span[0] to span[1] (its whole length by
    default; beyond it, the arc runs on round its circle)."""
    import Part

    from tetragon.wall_arcs import at, length

    lower = -spec["thickness_mm"] / 2 if lower is None else lower
    upper = spec["thickness_mm"] / 2 if upper is None else upper
    d0, d1 = span or (0.0, length(spec))

    def point(distance, across, z=bottom):
        (x, y), _ = at(spec, distance, across)
        return vector((x, y, z))

    outer = [point(d, lower) for d in (d0, (d0 + d1) / 2, d1)]
    inner = [point(d, upper) for d in (d1, (d0 + d1) / 2, d0)]
    wire = Part.Wire(
        [
            Part.Arc(*outer).toShape(),
            Part.makeLine(outer[2], inner[0]),
            Part.Arc(*inner).toShape(),
            Part.makeLine(inner[2], outer[0]),
        ]
    )
    return Part.makeCompound([Part.Face(wire).extrude(vector((0, 0, top - bottom)))])


def joined_curve(spec, bottom, top, lower, upper, neighbours):
    """A curved wall's solid (curved_envelope) with each end it shares with one other wall
    joined as a straight wall's would be (tetragon.wall_joins): run on along its tangent and
    cut to the mitre or butt line its tangent stand-in (wall_arcs.tangent_proxy) gets there."""
    import Part

    from tetragon.wall_arcs import tangent_proxy

    lower = -spec["thickness_mm"] / 2 if lower is None else lower
    upper = spec["thickness_mm"] / 2 if upper is None else upper
    from tetragon.wall_arcs import length

    t = spec["thickness_mm"]
    joins = {}
    for endpoint in ("start", "end"):
        point = spec[endpoint]
        joined = [o for o in neighbours if any(math.dist(point, o[k]) < 1e-6 for k in ("start", "end"))
                  or not o.get("arc_mm") and _on_line(point, o)]  # fmt: skip
        if len(joined) == 1:
            joins[endpoint] = (joined, _mitre_to_straight(spec, endpoint, joined[0]))
    # The band runs on round its circle past each end mitred to a straight wall, to be cut
    # back to the line through the two walls' face intersections there.
    extra = 4 * t
    mitred = {e for e, (_, cap) in joins.items() if cap is not None}
    span = (-extra if "start" in mitred else 0.0,
            length(spec) + (extra if "end" in mitred else 0.0))  # fmt: skip
    shape = curved_envelope(spec, bottom, top, lower, upper, span)
    for endpoint, (joined, cap) in joins.items():
        if cap is not None:
            shape = _cut_beyond(shape, spec, endpoint, cap, bottom, top)
            continue
        proxy = tangent_proxy(spec, endpoint)
        footprint = wall_footprint(proxy, joined, lower, upper)
        (sx, sy), (ex, ey) = proxy["start"], proxy["end"]
        run = math.dist((sx, sy), (ex, ey))
        ux, uy = (ex - sx) / run, (ey - sy) / run

        def world(x, y, ux=ux, uy=uy, sx=sx, sy=sy):
            return (sx + ux * x - uy * y, sy + uy * x + ux * y)

        lo, hi = (
            (footprint[0], footprint[3]) if endpoint == "start" else (footprint[1], footprint[2])
        )
        cap_lo, cap_hi = world(lo[0], lo[1]), world(hi[0], hi[1])
        out = (-ux, -uy) if endpoint == "start" else (ux, uy)  # away from the wall's body
        reach = 4 * t + max(abs(lo[0] - (0 if endpoint == "start" else run)),
                            abs(hi[0] - (0 if endpoint == "start" else run)))  # fmt: skip
        # The tangent stub, out past the joint, then everything past the cap line cut away.
        a, b = (
            world(0 if endpoint == "start" else run, lower),
            world(0 if endpoint == "start" else run, upper),
        )
        stub = [a, b, (b[0] + out[0] * reach, b[1] + out[1] * reach),
                (a[0] + out[0] * reach, a[1] + out[1] * reach)]  # fmt: skip
        shape = shape.fuse(prism([(x, y, bottom) for x, y in stub], (0, 0, top - bottom)))
        vx, vy = cap_hi[0] - cap_lo[0], cap_hi[1] - cap_lo[1]
        size = math.hypot(vx, vy) or 1.0
        vx, vy = vx / size, vy / size
        side = 2 * t
        beyond = [(cap_lo[0] - vx * side, cap_lo[1] - vy * side),
                  (cap_hi[0] + vx * side, cap_hi[1] + vy * side),
                  (cap_hi[0] + vx * side + out[0] * 2 * reach, cap_hi[1] + vy * side + out[1] * 2 * reach),
                  (cap_lo[0] - vx * side + out[0] * 2 * reach, cap_lo[1] - vy * side + out[1] * 2 * reach)]  # fmt: skip
        shape = shape.cut(prism([(x, y, bottom - 1) for x, y in beyond], (0, 0, top - bottom + 2)))
    return Part.makeCompound([s for s in shape.removeSplitter().Solids])


def _mitre_to_straight(spec, endpoint, other):
    """Where a curved wall's two faces meet the other wall's at a mitred shared end: the two
    plan points (its right face's, its left face's), or None where the join is not a mitre.
    The other is straight, or curved (handed over as its tangent stand-in,
    wall_arcs.tangent_proxy): then its faces are its own arcs."""
    from tetragon.wall_arcs import circle_circle, face_circle, line_circle
    from tetragon.wall_joins import corner, join

    if other.get("arc_mm"):
        return None
    arc = other.get("_arc")
    p = spec[endpoint]
    other_end = next((k for k in ("start", "end") if math.dist(p, other[k]) < 1e-6), None)
    if arc is not None:
        other_end = other["_arc_end"]
    if other_end is None:
        return None
    how = corner(join(spec, endpoint), join(other, other_end),
                 other.get("role", "unspecified") == spec.get("role", "unspecified"))  # fmt: skip
    if how != "miter":
        return None
    ol = math.dist(other["start"], other["end"])
    vx, vy = ((other["end"][i] - other["start"][i]) / ol for i in range(2))
    reverse = -1 if endpoint == other_end else 1
    half, other_half = spec["thickness_mm"] / 2, other["thickness_mm"] / 2
    points = []
    for side in (-1, 1):
        centre, radius = face_circle(spec, side * half)
        if arc is not None:  # two curved faces: where their circles cross, nearer the joint
            crossings = circle_circle(
                centre, radius, *face_circle(arc, other_half * side * reverse)
            )
            if not crossings:
                return None
            points.append(min(crossings, key=lambda q: math.dist(q, p)))
            continue
        b = (p[0] - vy * other_half * side * reverse, p[1] + vx * other_half * side * reverse)
        roots = line_circle(b, (vx, vy), centre, radius)
        if not roots:
            return None
        t = roots[0]
        points.append((b[0] + vx * t, b[1] + vy * t))
    return points


def _cut_beyond(shape, spec, endpoint, cap, bottom, top):
    """A curved wall's band, run on round its circle past `endpoint`, cut back to the line
    through `cap` (its right and left face points there)."""
    from tetragon.wall_arcs import at, length

    total, t = length(spec), spec["thickness_mm"]
    extra = 4 * t
    (_, (tx, ty)) = at(spec, 0.0 if endpoint == "start" else total)
    out = (-tx, -ty) if endpoint == "start" else (tx, ty)
    (ax, ay), (bx, by) = cap
    vx, vy = bx - ax, by - ay
    size = math.hypot(vx, vy) or 1.0
    vx, vy = vx / size, vy / size
    side, reach = 2 * t, 3 * extra
    beyond = [(ax - vx * side, ay - vy * side), (bx + vx * side, by + vy * side),
              (bx + vx * side + out[0] * reach, by + vy * side + out[1] * reach),
              (ax - vx * side + out[0] * reach, ay - vy * side + out[1] * reach)]  # fmt: skip
    return shape.cut(prism([(x, y, bottom - 1) for x, y in beyond], (0, 0, top - bottom + 2)))


def _on_line(point, wall):
    """Whether a plan point lies on a straight wall's centre line."""
    (ox, oy), (ex, ey) = wall["start"], wall["end"]
    dx, dy = ex - ox, ey - oy
    t = max(0, min(1, ((point[0] - ox) * dx + (point[1] - oy) * dy) / (dx * dx + dy * dy)))
    return math.dist(point, (ox + t * dx, oy + t * dy)) < 1e-6


def curtain_shape(spec, elevation, neighbours=()):
    """A curtain wall's solids (tetragon.curtain): its glass panels first, then its
    mullions, each a box in the wall's frame."""
    import Part

    from tetragon.curtain import DOOR_DEPTH_MM, curtain_corners, layout

    parts = layout(spec, curtain_corners(spec, [o for o, _ in neighbours]))
    depth, panel = parts["depth"], parts["panel"]
    solids = [Part.makeBox(x1 - x0, panel, z1 - z0, vector((x0, -panel / 2, z0)))
              for x0, x1, z0, z1 in parts["panels"]]  # fmt: skip
    # Mullions the wall's depth; the door panels' leaf frames (the last of them) thinner.
    first_frame = len(parts["mullions"]) - parts["frames"]
    round_bars = (spec.get("curtain") or {}).get("mullion_profile") == "circular"
    for i, (x0, x1, z0, z1) in enumerate(parts["mullions"]):
        d = depth if i < first_frame else min(depth, DOOR_DEPTH_MM)
        if round_bars and i < first_frame:
            # Revit's Circular Mullion: a round bar the mullion's width across, up a vertical
            # one, along a horizontal one, centred where the rectangular one stands.
            if z1 - z0 >= x1 - x0:
                r = (x1 - x0) / 2
                solids.append(Part.makeCylinder(r, z1 - z0, vector((x0 + r, 0, z0))))
            else:
                r = (z1 - z0) / 2
                solids.append(Part.makeCylinder(r, x1 - x0, vector((x0, 0, z0 + r)),
                                                vector((1, 0, 0))))  # fmt: skip
            continue
        solids.append(Part.makeBox(x1 - x0, d, z1 - z0, vector((x0, -d / 2, z0))))
    # The corner mullions this wall builds (curtain.corner_post), up its full height.
    for outline in parts.get("posts", []):
        solids.append(prism([(x, y, 0) for x, y in outline], (0, 0, spec["height_mm"])))
    # Solid panels last, the glass's thickness: opaque spandrels (render_mesh: metal).
    solids += [Part.makeBox(x1 - x0, panel, z1 - z0, vector((x0, -panel / 2, z0)))
               for x0, x1, z0, z1 in parts.get("solid", [])]  # fmt: skip
    return moved(Part.makeCompound(solids), wall_transform(spec, elevation))


def wall_shape(spec, elevation, openings, neighbours=(), arch_neighbours=None, band=None):
    """`arch_neighbours` gives each opening's walls that trim its head arch (see
    head_arch_shape), None for an untrimmed one. A curtain wall is its panels and mullions
    (curtain_shape); a stacked wall its parts (stacked_shape). `band` (lower, upper) builds
    only that band across the wall, from `spec`'s layers, as a stacked wall's part."""
    import Part

    if spec.get("curtain"):
        return curtain_shape(spec, elevation, neighbours)
    if spec.get("stack") and band is None:
        return stacked_shape(spec, elevation, openings, neighbours, arch_neighbours)

    lower, upper = band or (-spec["thickness_mm"] / 2, spec["thickness_mm"] / 2)
    layers = spec["layers"] or [{"thickness_mm": upper - lower}]
    if abs(sum(layer["thickness_mm"] for layer in layers) - (upper - lower)) > 0.01:
        raise ValueError(
            "Edit layer thicknesses with the project schema before changing total thickness"
        )
    y = lower
    shapes = []
    from tetragon.wall_arcs import bulge, local_host

    # A stacked part's openings, holes and reveals cut its own faces: as in a wall moved across
    # onto its band, as thick as it (stacked_walls.shifted).
    if band is None:
        host = spec
    else:
        from tetragon.stacked_walls import shifted

        host = shifted(spec, lower, upper)

    # A door or window in a curved wall is flat, set on the tangent at its middle: its cutter
    # reaches through the arc's bulge across it.
    cutters = [
        opening_cutter(
            o, local_host(host, o, 2 * bulge(host, o["width_mm"]) + 2), elevation, joined
        )  # fmt: skip
        for o, joined in zip(openings, arch_neighbours or [None] * len(openings), strict=True)
    ]
    # Revit's Wall Openings (models.WallCut): a box through the wall each; on a curved wall,
    # on the tangent at its middle, through the arc's bulge across it.
    for cut in spec.get("cuts", []):
        local = local_host(host, cut, 2 * bulge(host, cut["width_mm"]) + 2)
        depth = local["thickness_mm"] + 2
        box = Part.makeBox(cut["width_mm"], depth, cut["height_mm"],
                           vector((cut["offset_mm"], -depth / 2, cut["sill_mm"])))  # fmt: skip
        cutters.append(moved(box, wall_transform(local, elevation)))
    # Revit's Wall Reveals (models.WallReveal): a groove in the face, horizontal ones run past
    # the wall's ends so they carry through a mitred corner, vertical ones up past its top.
    # A part's reveal is in its own face (host: the part's band, as a wall).
    length, t = math.dist(spec["start"], spec["end"]), host["thickness_mm"]
    for reveal in spec.get("reveals", []):
        cutters.append(moved(reveal_groove(reveal, length, t, spec["height_mm"]),
                             wall_transform(host, elevation)))  # fmt: skip
    envelope = wall_envelope(spec, elevation, neighbours)
    # Mitre caps reach at most four half-thicknesses of the thicker wall at a corner.
    pad = 2.5 * max(o["thickness_mm"] for o, _ in neighbours) if neighbours else 0
    own = envelope_reach(spec, elevation, pad)
    near = neighbours
    if _fixed is not None and neighbours is _fixed.walls:
        near = _fixed.reaching(own)
    if not spec.get("arc_mm"):
        # Revit's Automatically Embed: a curtain wall standing in this wall cuts its opening.
        for other, z in neighbours:
            hole = embedded_cutter(spec, elevation, other, z)
            if hole is not None:
                cutters.append(hole)
    for other, z in near:
        if other["id"] != spec["id"] and yields(spec, other):
            reach = envelope_reach(other, z, pad)
            if any(reach[i] > own[i + 3] or own[i] > reach[i + 3] for i in range(3)):
                continue  # The boxes cannot meet, so the exact test below would fail too.
            cut = wall_envelope(other, z, neighbours)
            if envelope.BoundBox.intersect(cut.BoundBox):
                cutters.append(cut)
    returns = closure_returns(spec, elevation, openings) if len(layers) >= 3 else None
    for index, layer in enumerate(layers):
        shape = wall_envelope(spec, elevation, neighbours, y, y + layer["thickness_mm"])
        for cutter in cutters:
            shape = shape.cut(cutter)
        if returns is not None and index == 0:
            shape = shape.fuse(returns)  # the facing layer, returned round the openings
        elif returns is not None and index < len(layers) - 1:
            shape = shape.cut(returns)  # the cavity, closed there
        shapes.append(shape.removeSplitter())
        y += layer["thickness_mm"]
    return Part.makeCompound(shapes) if len(shapes) > 1 else shapes[0]


def stacked_shape(spec, elevation, openings, neighbours=(), arch_neighbours=None):
    """Revit's Stacked Wall (tetragon.stacked_walls): each part the band of the wall its
    thickness and offset give, over its height, built as a wall of the part's layers. Its
    corners follow the wall's own joins, the mitre carried across to the part's band; doors,
    windows, holes and reveals cut each part they reach, their heights taken from its base."""
    import Part

    from tetragon.stacked_walls import band, parts

    solids = []
    for bottom, height, part in parts(spec):
        record = {**spec, "stack": [], "base_mm": spec["base_mm"] + bottom,
                  "height_mm": height, "layers": part.get("layers") or []}  # fmt: skip
        record["cuts"] = [{**c, "sill_mm": c["sill_mm"] - bottom} for c in spec.get("cuts", [])]
        record["reveals"] = [{**r, "z_mm": r.get("z_mm", 0) - bottom}
                             for r in spec.get("reveals", [])]  # fmt: skip
        lifted = [{**o, "sill_mm": o.get("sill_mm", 0) - bottom} for o in openings]
        shape = wall_shape(record, elevation, lifted, neighbours, arch_neighbours, band(part))
        solids.extend(shape.Solids)
    return Part.makeCompound(solids)


def embedded_cutter(spec, elevation, other, z):
    """Revit's Automatically Embed: where curtain wall `other` (at storey elevation `z`) stands
    along straight basic wall `spec`, parallel to it and within their half thicknesses of its
    line, the box it cuts through `spec`: over the curtain wall's span along `spec` and its
    height, through `spec`'s thickness. None where it doesn't stand in it."""
    import Part

    if not other.get("curtain") or other.get("arc_mm") or spec.get("curtain"):
        return None
    if other["id"] == spec["id"]:
        return None
    (ax, ay), (bx, by) = spec["start"][:2], spec["end"][:2]
    length = math.hypot(bx - ax, by - ay)
    if length < 1:
        return None
    ux, uy = (bx - ax) / length, (by - ay) / length
    (cx, cy), (dx, dy) = other["start"][:2], other["end"][:2]
    run = math.hypot(dx - cx, dy - cy)
    if run < 1 or abs(ux * (dy - cy) - uy * (dx - cx)) / run > 0.02:
        return None  # not parallel
    reach = (spec["thickness_mm"] + other["thickness_mm"]) / 2
    if any(abs((px - ax) * uy - (py - ay) * ux) > reach for px, py in ((cx, cy), (dx, dy))):
        return None  # not on this wall's line
    t0, t1 = sorted(((px - ax) * ux + (py - ay) * uy) for px, py in ((cx, cy), (dx, dy)))
    t0, t1 = max(0.0, t0), min(length, t1)
    if t1 - t0 < 1:
        return None
    base = elevation + spec["base_mm"]
    bottom = z + other["base_mm"] - base
    top = bottom + other["height_mm"]
    bottom, top = max(bottom - 1, -1.0), min(top, spec["height_mm"] + 1)
    if top - bottom < 1:
        return None
    t = spec["thickness_mm"] + 2
    box = Part.makeBox(t1 - t0, t, top - bottom, vector((t0, -t / 2, bottom)))
    return moved(box, wall_transform(spec, elevation))


def closure_returns(spec, elevation, openings):
    """Vectorworks' Wall Closure (models.Opening.wall_closure "exterior"): for each such door
    or window in a layered straight wall, the outer layer returned through the layers between
    it and the inner leaf, closure_mm wide beside each jamb, over the head and under a
    window's sill. One shape, or None where no opening closes the wall."""
    import Part

    if spec.get("arc_mm"):
        return None
    layers = spec["layers"]
    front = -spec["thickness_mm"] / 2 + layers[0]["thickness_mm"]
    back = spec["thickness_mm"] / 2 - layers[-1]["thickness_mm"]
    depth = back - front
    boxes = []
    for o in openings:
        if o.get("wall_closure", "none") != "exterior" or depth <= 0:
            continue
        r = o.get("closure_mm", 108.0)
        x0, x1 = o["offset_mm"], o["offset_mm"] + o["width_mm"]
        z0, z1 = o["sill_mm"], o["sill_mm"] + o["height_mm"]
        top = min(z1 + r, spec["height_mm"])
        bottom = max(z0 - r, 0.0) if o["kind"] == "window" else z0
        length = math.dist(spec["start"][:2], spec["end"][:2])
        left, right = max(x0 - r, 0.0), min(x1 + r, length)
        for a, b in ((left, x0), (x1, right)):  # the jambs, full height of the returns
            if b - a > 1e-6:
                boxes.append(Part.makeBox(b - a, depth, top - bottom, vector((a, front, bottom))))
        if top - z1 > 1e-6:  # over the head
            boxes.append(Part.makeBox(x1 - x0, depth, top - z1, vector((x0, front, z1))))
        if z0 - bottom > 1e-6:  # under a window's sill
            boxes.append(Part.makeBox(x1 - x0, depth, z0 - bottom, vector((x0, front, bottom))))
    if not boxes:
        return None
    shape = boxes[0].multiFuse(boxes[1:]).removeSplitter() if len(boxes) > 1 else boxes[0]
    return moved(shape, wall_transform(spec, elevation))


def opening_shape(spec, wall, elevation, joined=None):
    import Part

    from tetragon.opening_layout import (
        door_columns,
        door_transoms,
        validate_opening_layout,
        window_panes,
    )

    validate_opening_layout(spec)
    w, h, d, f = (spec[k] for k in ("width_mm", "height_mm", "depth_mm", "frame_mm"))

    def box(a, b, c, x, y, z):
        return Part.makeBox(a, b, c, vector((x, y, z)))

    def applied_bars(pattern, x, z, width, height):
        if not pattern:
            return []
        bw, bd = pattern.get("width_mm", 24), pattern.get("depth_mm", 8)
        bars = []
        for y in (-spec["glass_mm"] / 2 - bd, spec["glass_mm"] / 2):
            for position in pattern.get("vertical", []):
                bars.append(box(bw, bd, height, x + position * width - bw / 2, y, z))
            for position in pattern.get("horizontal", []):
                bars.append(box(width, bd, bw, x, y, z + position * height - bw / 2))
        return bars

    def with_bars(ring, bars):
        # Join only the corresponding frame/ring. Keep glass as one separate solid
        # so downstream colour/material classification retains its stable order.
        return ring.multiFuse(bars).removeSplitter() if bars else ring

    # Wall-local x across, y through wall, z up. Frame is centred in wall thickness.
    parts = [
        box(f, d, h, 0, -d / 2, 0),
        box(f, d, h, w - f, -d / 2, 0),
        box(w - 2 * f, d, f, f, -d / 2, h - f),
    ]
    glazing = []
    if spec["kind"] == "window":
        parts.append(box(w - 2 * f, d, f, f, -d / 2, 0))
        m = spec["mullion_mm"]
        panes = window_panes(spec)
        for pane in panes:
            x, z = pane["x_mm"], pane["z_mm"]
            if pane["column"] and pane["row"] == 0:
                parts.append(box(m, d, h - 2 * f, x - m, -d / 2, f))
            if pane["row"] and pane["column"] == 0:
                parts.append(box(w - 2 * f, d, m, f, -d / 2, z - m))
        for pane in panes:
            pw, ph = pane["width_mm"], pane["height_mm"]
            x, z = pane["x_mm"], pane["z_mm"]
            sash = spec.get("sash_mm", 0)
            bars = applied_bars(
                pane["glazing_bars"], x + sash, z + sash, pw - 2 * sash, ph - 2 * sash
            )
            if sash:
                outer = box(pw, d - 4, ph, x, -d / 2 + 2, z)
                inner = box(pw - 2 * sash, d, ph - 2 * sash, x + sash, -d / 2, z + sash)
                glazing.append(with_bars(outer.cut(inner), bars))
            else:
                parts.extend(bars)
            glazing.append(
                box(
                    pw - 2 * sash,
                    spec["glass_mm"],
                    ph - 2 * sash,
                    x + sash,
                    -spec["glass_mm"] / 2,
                    z + sash,
                )
            )
        if spec.get("arch_rise_mm"):
            parts, glazing = arched_window(spec, parts, glazing, panes)
        if spec["sill_projection_mm"] and not spec.get("external_sill"):
            # The sill stays within the cut's vertical bounds; projects toward wall-local -y.
            parts.append(
                box(
                    w, d + spec["sill_projection_mm"], 20, 0, -d / 2 - spec["sill_projection_mm"], 0
                )
            )
    elif spec.get("door_type") == "opening":
        pass  # Revit's cased opening: the frame round the hole, no leaf
    elif spec.get("door_type", "panel") == "glazed":
        lf, bottom, ld = spec["leaf_frame_mm"], spec["bottom_panel_mm"], spec["leaf_mm"]
        transom = spec.get("transom_height_mm", 0)
        leaf_h = h - f - transom
        columns = [(c["x_mm"], c["width_mm"]) for c in door_columns(spec)]
        for x, leaf_w in columns:
            leaf = box(leaf_w, ld, leaf_h, x, -ld / 2, 0)
            cut = box(
                leaf_w - 2 * lf, ld + 2, leaf_h - 2 * lf - bottom, x + lf, -ld / 2 - 1, lf + bottom
            )
            glazing.append(
                with_bars(
                    leaf.cut(cut),
                    applied_bars(
                        spec.get("glazing_bars"),
                        x + lf,
                        lf + bottom,
                        leaf_w - 2 * lf,
                        leaf_h - 2 * lf - bottom,
                    ),
                )
            )
            glazing.append(
                box(
                    leaf_w - 2 * lf,
                    spec["glass_mm"],
                    leaf_h - 2 * lf - bottom,
                    x + lf,
                    -spec["glass_mm"] / 2,
                    lf + bottom,
                )
            )
        if transom:
            for column in door_transoms(spec):
                x, leaf_w = column["x_mm"], column["width_mm"]
                frame = box(leaf_w, ld, transom, x, -ld / 2, leaf_h)
                cut = box(
                    leaf_w - 2 * lf, ld + 2, transom - 2 * lf, x + lf, -ld / 2 - 1, leaf_h + lf
                )
                glazing.extend(
                    [
                        with_bars(
                            frame.cut(cut),
                            applied_bars(
                                spec.get("transom_glazing_bars"),
                                x + lf,
                                leaf_h + lf,
                                leaf_w - 2 * lf,
                                transom - 2 * lf,
                            ),
                        ),
                        box(
                            leaf_w - 2 * lf,
                            spec["glass_mm"],
                            transom - 2 * lf,
                            x + lf,
                            -spec["glass_mm"] / 2,
                            leaf_h + lf,
                        ),
                    ]
                )
    else:
        n = spec["panels"]
        ph = (h - f - (n + 1) * f) / n
        for column in door_columns(spec):
            x, width = column["x_mm"], column["width_mm"]
            leaf = box(width, spec["leaf_mm"], h - f, x, -spec["leaf_mm"] / 2, 0)
            pw = width - 2 * f
            if spec["panel_recess_mm"]:
                for i in range(n):
                    for y in (-spec["leaf_mm"] / 2, spec["leaf_mm"] / 2 - spec["panel_recess_mm"]):
                        leaf = leaf.cut(
                            box(pw, spec["panel_recess_mm"], ph, x + f, y, f + i * (ph + f))
                        )
            # Keep legacy single-leaf geometry. New doubles retain two individual
            # leaves and a modeled meeting gap, with no joinery/glass ambiguity.
            (glazing if spec.get("leaves", 1) == 2 else parts).append(leaf)
    # Crossing muntins and the projecting sill overlap the frame. Union the joinery
    # before reporting quantities; keep each glazing pane as a separate solid.
    frame = parts[0].multiFuse(parts[1:]).removeSplitter()
    rise = spec.get("arch_rise_mm", 0) if spec["kind"] == "door" else 0  # a window's: above
    if rise:
        if (
            spec.get("leaves") != 1
            or spec.get("sidelight_width_mm")
            or spec.get("door_type") != "glazed"
            or rise > w / 2
            or spec.get("transom_height_mm", 0) <= rise + spec["leaf_frame_mm"]
        ):
            raise ValueError(
                "Arched heads require a single glazed leaf and a transom above the spring line"
            )

        def arched(inset, bottom, depth):
            return arched_solid(w, h, rise, inset, bottom, depth)

        frame = (
            arched(0, 0, spec["depth_mm"]).cut(arched(f, -1, spec["depth_mm"] + 2)).removeSplitter()
        )
        transom_base = h - f - spec["transom_height_mm"]
        lf = spec["leaf_frame_mm"]
        transom = arched(f, transom_base, spec["leaf_mm"])
        glass_cut = arched(f + lf, transom_base + lf, spec["leaf_mm"] + 2)
        glazing[-2:] = [
            transom.cut(glass_cut).removeSplitter(),
            arched(f + lf, transom_base + lf, spec["glass_mm"]),
        ]
    shape = Part.makeCompound([frame] + glazing) if glazing else frame
    import FreeCAD as App

    inset = spec.get("recess_mm")
    y = 0 if inset is None else -wall["thickness_mm"] / 2 + inset + d / 2
    local = App.Placement(vector((spec["offset_mm"], y, spec["sill_mm"])), App.Rotation())
    result = moved(shape, wall_transform(wall, elevation).multiply(local))
    # Trailing solids, in this order: the head arch, then the external sill (see opening_parts).
    if spec.get("head_arch"):
        result = Part.makeCompound([result, head_arch_shape(spec, wall, elevation, joined)])
    if spec.get("external_sill"):
        result = Part.makeCompound([result, external_sill_shape(spec, wall, elevation)])
    return result


def outline_roof_shape(spec):
    """An outline roof's solid at its local origin (its eave at z 0).

    The straight skeleton (tetragon.roof_skeleton) gives a facet per sloped edge; each becomes
    a column from below the eave up to its facet, and the columns fuse into the roof's mass.
    That mass less a copy lowered by thickness / cos(pitch) leaves every slope its normal
    thickness, as roof_shape's hip does; a gable edge keeps that strip standing on its wall.
    A profile's knees cut each facet into bands, one plane each; the mass then loses its
    underside, each slope lowered by its own thickness / cos(slope).
    """
    import Part

    from tetragon.geometry2d import offset_ring
    from tetragon.roof_skeleton import bands, height, skeleton, underside

    overhang = float(spec.get("overhang_mm") or 0)
    # An overhang runs every edge out: the slopes start that far out and lower down.
    points = offset_ring([(float(x), float(y)) for x, y in spec["outline"]], overhang)
    pitch = spec["pitch_deg"]
    thickness = float(spec["thickness_mm"])
    knees = [(0.0, 0.0), *((float(r), float(z)) for r, z in spec.get("profile", []))]
    if pitch == 0 and len(knees) == 1:
        return prism([(x, y, -thickness) for x, y in points], (0, 0, thickness))
    gables = set(spec.get("gable_edges", []))
    tan = math.tan(math.radians(pitch))
    slopes = [(z1 - z0) / (t1 - t0) for (t0, z0), (t1, z1) in zip(knees, knees[1:], strict=False)]
    # Edges sloping differently (edge_pitches_deg): an edge's wavefront moves at its weight,
    # the first slope over its own, so every slope reaches a height at the same sweep time.
    first = slopes[0] if slopes else tan
    edge = spec.get("edge_pitches_deg") or []
    weights = [
        0.0 if i in gables
        else first / math.tan(math.radians(edge[i])) if i < len(edge) and edge[i]
        else 1.0
        for i in range(len(points))
    ]  # fmt: skip
    facets = skeleton(points, weights)
    if facets is None:
        raise ValueError(f"Roof {spec['id']}: its facets over the outline could not be worked out")
    # A facet's sweep time is its distance from its eave line, true to the skeleton's
    # tolerance (millimetres on a large plan). Taken exactly from the line, every facet's top
    # is a plane, which OCC needs to make a face of it at any pitch.
    for i, facet in facets.items():
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % len(points)]
        length = math.hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        # Its sweep time: the distance from its eave line over its weight (1 for all but a
        # roof with its own edge pitches).
        w = weights[i] or 1.0
        facets[i] = [
            (x, y, (max(0.0, -uy * (x - x1) + ux * (y - y1)) - overhang) / w) for x, y, _ in facet
        ]
    steepest = max([tan, *slopes]) / min([w for w in weights if w > 0] or [1.0])
    lift = thickness * math.hypot(1, steepest)
    base = -lift - 1000.0 - overhang * steepest

    def mass(profile, top_tan, lower=None):
        """The fused columns under each facet's bands, each band's top `lower(edge, its
        slope)` under the profile (0 for the roof's top)."""
        cuts = [t for t, _ in profile[1:]]
        segment_slopes = [
            (z1 - z0) / (t1 - t0) for (t0, z0), (t1, z1) in zip(profile, profile[1:], strict=False)
        ]
        segment_slopes.append(top_tan)
        columns = []
        for i, facet in facets.items():
            for band in bands(facet, cuts):
                low = min(t for _, _, t in band)
                segment = sum(1 for c in cuts if c <= low + 1e-6)
                drop = lower(i, segment_slopes[segment]) if lower else 0.0
                bottom = [vector((x, y, base)) for x, y, _ in band]
                top = [vector((x, y, height(t, profile, top_tan) - drop)) for x, y, t in band]
                faces = [
                    Part.Face(Part.makePolygon([*bottom, bottom[0]])),
                    Part.Face(Part.makePolygon([*top, top[0]])),
                ]
                for k in range(len(band)):
                    j = (k + 1) % len(band)
                    if (bottom[k] - bottom[j]).Length < 1e-6:
                        continue
                    faces.append(
                        Part.Face(
                            Part.makePolygon([bottom[k], bottom[j], top[j], top[k], bottom[k]])
                        )
                    )
                column = Part.Solid(Part.Shell(faces))
                if column.Volume < 0:
                    column.reverse()
                columns.append(column)
        if len(columns) == 1:
            return columns[0]
        # Fuzzy by a micron: neighbouring columns' faces in a hip's plane, a rounding apart,
        # otherwise fuse into faces folded flat along the hip (no area, but meshed as fins).
        return columns[0].fuse(columns[1:], 0.001).removeSplitter()

    outer = mass(knees, tan)
    if edge:
        # Each facet's bands lowered by their own normal thickness: their slope over the
        # edge's weight.
        lowered = mass(knees, tan, lambda i, s: thickness * math.hypot(1, s / weights[i]))
        return outer.cut(lowered).removeSplitter()
    under = underside(knees, tan, thickness) if len(knees) > 1 else None
    if under is None:
        # One slope (or knees too close for the thickness): the mass lowered as a whole.
        lowered = outer.copy()
        lowered.translate(vector((0, 0, -lift)))
    else:
        lowered = mass(*under)
    return outer.cut(lowered).removeSplitter()


def rafter_cut(shape, spec, drip):
    """A roof's solid (at its local origin) with Revit's Rafter Cut at its eaves: as built
    for "plumb"; for "two_cut_plumb" everything lower than fascia_depth_mm under the top of
    the eave at `drip` is cut off level, so the eave ends in a plumb fascia that deep and a
    level seat back to the underside. Higher ends (a mono roof's top, gables) keep theirs."""
    import Part

    if spec.get("rafter_cut", "plumb") == "plumb":
        return shape
    box = shape.BoundBox
    level = drip - spec.get("fascia_depth_mm", 20)
    if box.ZMin >= level - 1e-6:  # the plumb cut is no deeper than the fascia
        return shape
    below = Part.makeBox(
        box.XLength + 2,
        box.YLength + 2,
        level - box.ZMin + 1,
        vector((box.XMin - 1, box.YMin - 1, box.ZMin - 1)),
    )
    return shape.cut(below).removeSplitter()


def roof_shape(spec, elevation):
    import FreeCAD as App

    placement = App.Placement(
        vector((*spec["origin"], elevation + spec["eaves_mm"])),
        App.Rotation(vector((0, 0, 1)), spec["rotation_deg"]),
    )
    if spec["roof_type"] == "outline":
        knees = spec.get("profile") or []
        eave = math.atan2(knees[0][1], knees[0][0]) if knees else math.radians(spec["pitch_deg"])
        drip = -float(spec.get("overhang_mm") or 0) * math.tan(eave)
        return moved(rafter_cut(outline_roof_shape(spec), spec, drip), placement)
    length, w, o = spec["length_mm"], spec["width_mm"], spec["overhang_mm"]
    pitch = math.radians(spec["pitch_deg"])
    drip = -o * math.tan(pitch)
    t = spec["thickness_mm"] / math.cos(pitch)
    if spec["roof_type"] == "hip":
        # Intersect orthogonal pitched envelopes to form four continuous slopes.
        # Subtract a vertically offset copy: all slopes retain true normal thickness.
        edge = -o * math.tan(pitch)
        base = edge - t - 1
        cross_y = [
            (-o, edge),
            (w / 2, w / 2 * math.tan(pitch)),
            (w + o, edge),
            (w + o, base),
            (-o, base),
        ]
        cross_x = [
            (-o, edge),
            (length / 2, length / 2 * math.tan(pitch)),
            (length + o, edge),
            (length + o, base),
            (-o, base),
        ]
        along = prism([(-o, y, z) for y, z in cross_y], (length + 2 * o, 0, 0))
        across = prism([(x, -o, z) for x, z in cross_x], (0, w + 2 * o, 0))
        outer = along.common(across).removeSplitter()
        inner = outer.copy()
        inner.translate(vector((0, 0, -t)))
        shape = outer.cut(inner).removeSplitter()
        return moved(rafter_cut(shape, spec, drip), placement)
    if spec["roof_type"] == "flat":
        top = [(-o, 0), (w + o, 0)]
    elif spec["roof_type"] == "mono":
        top = [(-o, -o * math.tan(pitch)), (w + o, (w + o) * math.tan(pitch))]
    else:
        top = [
            (-o, -o * math.tan(pitch)),
            (w / 2, w / 2 * math.tan(pitch)),
            (w + o, -o * math.tan(pitch)),
        ]
    # Two roof slopes meet as a single closed cross-section; thickness is perpendicular.
    profile = top + [(y, z - t) for y, z in reversed(top)]
    shape = prism([(-o, y, z) for y, z in profile], (length + 2 * o, 0, 0))
    return moved(rafter_cut(shape, spec, drip), placement)


def roof_facet(spec, host, elevation, origin, u, v):
    """The host's top face under a dormer's front, on the host's solid as roof_shape builds it
    (before trims and dormer openings): (face, plane point, unit normal). It must rise from the
    dormer's edge: straight up its v, level along its u."""
    import Part

    name = f"Dormer {spec['id']} on roof {host['id']}"
    roof = roof_shape(host, elevation)
    box = roof.BoundBox
    x, y = origin
    probe = Part.makeLine(vector((x, y, box.ZMin - 10)), vector((x, y, box.ZMax + 10)))
    hits = []
    for face in roof.Faces:
        b = face.BoundBox
        if b.XMin - 1 <= x <= b.XMax + 1 and b.YMin - 1 <= y <= b.YMax + 1:
            hits += [(vertex.Point.z, face) for vertex in probe.section(face).Vertexes]
    if not hits:
        raise ValueError(f"{name}: its front lies off the roof")
    top = max(z for z, _ in hits)
    for z, face in hits:
        u0, u1, v0, v1 = face.ParameterRange
        normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        if z < top - 1e-6 or normal.z < 1e-6:
            continue
        across = -(normal.x * u[0] + normal.y * u[1]) / normal.z
        rise = -(normal.x * v[0] + normal.y * v[1]) / normal.z
        if abs(across) < 1e-6 and rise > 1e-6:
            return face, vector((x, y, z)), normal
    raise ValueError(
        f"{name}: the slope under its front does not rise from edge {spec['edge']}; "
        "move it along or in from the edge"
    )


def facet_crossings(footprint, face):
    """What a dormer's plan footprint crosses on its facet's boundary: "the eave", "a ridge or
    slope break", "a hip, valley or verge"; empty when it lies on the facet."""
    import Part

    points = [p.Point for p in face.OuterWire.OrderedVertexes]
    plan = Part.Face(Part.makePolygon([vector((p.x, p.y, 0)) for p in points + points[:1]]))
    outside = footprint.cut(plan)
    if outside.Area <= 1:
        return []
    low = min(p.z for p in points)
    found = []
    for a, b in zip(points, points[1:] + points[:1], strict=True):
        edge = Part.makeLine(vector((a.x, a.y, 0)), vector((b.x, b.y, 0)))
        if outside.distToShape(edge)[0] > 0.5:
            continue
        if abs(a.z - b.z) > 1:
            found.append("a hip, valley or verge")
        elif abs(a.z - low) <= 1:
            found.append("the eave")
        else:
            found.append("a ridge or slope break")
    return list(dict.fromkeys(found)) or ["the edge of its slope"]


def dormer_front(spec, origin, u, v, base):
    """The dormer's front as a wall record, for its window's joinery: its centre line from the
    left outer corner to the right, its exterior (local -y) facing out of the roof."""
    half, t = spec["width_mm"] / 2, spec["wall_thickness_mm"]

    def at(a, b):
        return [origin[0] + a * u[0] + b * v[0], origin[1] + a * u[1] + b * v[1]]

    return {
        "id": spec["id"] + "_front",
        "kind": "wall",
        "start": at(-half, t / 2),
        "end": at(half, t / 2),
        "thickness_mm": t,
        "height_mm": spec["front_height_mm"],
        "base_mm": base,
        "layers": [],
    }


def dormer_geometry(spec, host, elevation):
    """A dormer's solids and the opening it cuts in its host roof (models.Dormer): {"parts":
    [front, left cheek, right cheek, roof, *its window's solids], "opening": a prism standing
    through the host over the dormer's inside, "front": its front as the wall record its window
    stands in (dormer_front), "foot": the opening's outline on the slope, "slope": the slope's
    rise per unit run}.

    The slope is the host's top face under the middle of the dormer's front (roof_facet), so the
    dormer follows the host's built shape. In the dormer's frame (tetragon.dormers), between the
    host's slope and the underside of the dormer's roof: the front, the cheeks behind it, and
    the inside between them, whose foot on the slope is the opening. The dormer's roof runs back
    until it meets the slope and is cut off there (the valleys). Its footprint, overhangs
    included, must lie on that one facet: ValueError names the dormer, the roof and what it
    crosses otherwise.
    """
    import Part

    from tetragon.dormers import dormer_frame, window_record

    name = f"Dormer {spec['id']} on roof {host['id']}"
    origin, (ux, uy), (vx, vy) = dormer_frame(spec, host)
    face, point, normal = roof_facet(spec, host, elevation, origin, (ux, uy), (vx, vy))
    ox, oy = origin

    def at(a, b, z):
        return (ox + a * ux + b * vx, oy + a * uy + b * vy, z)

    def slope(a, b):
        """The host's top surface's height at (a, b) in the dormer's frame."""
        x, y, _ = at(a, b, 0)
        return point.z - (normal.x * (x - point.x) + normal.y * (y - point.y)) / normal.z

    def box(a0, a1, b0, b1, z0, z1):
        return prism(
            [at(a0, b0, z0), at(a1, b0, z0), at(a1, b1, z0), at(a0, b1, z0)], (0, 0, z1 - z0)
        )

    def across(profile, a0, a1):  # a (v, z) profile at u = a0, run to u = a1
        return prism([at(a0, b, z) for b, z in profile], (ux * (a1 - a0), uy * (a1 - a0), 0))

    def along(profile, b0, b1):  # a (u, z) profile at v = b0, run to v = b1
        return prism([at(a, b0, z) for a, z in profile], (vx * (b1 - b0), vy * (b1 - b0), 0))

    w, h, t = spec["width_mm"] / 2, spec["front_height_mm"], spec["wall_thickness_mm"]
    o, kind = spec["overhang_mm"], spec["roof_type"]
    pitch = math.radians(spec["pitch_deg"])
    tp = math.tan(pitch)
    lift = spec["roof_thickness_mm"] / math.cos(pitch)
    base = slope(0, 0)
    rise = slope(0, 1000) - base  # per metre into the roof
    ta = rise / 1000
    plate = base + h
    # How far back the dormer's roof runs before its top meets the slope.
    if kind == "shed":
        if ta <= tp + 1e-9:
            raise ValueError(
                f"{name}: its shed roof must be flatter than the slope "
                f"({math.degrees(math.atan(ta)):.1f}°)"
            )
        depth = (h + lift) / (ta - tp)
        peak = plate + lift + depth * tp
    else:
        peak = plate + (spec["roof_thickness_mm"] if kind == "flat" else lift + w * tp)
        depth = (peak - base) / ta
    depth += 10
    margin = 100.0
    low = min(base - (o + margin) * ta, plate - o * tp - 2 * lift) - 100
    high = max(peak, base + (depth + margin) * ta) + 1000
    # Above the slope: a prism standing on the host's plane.
    a0, a1, b0, b1 = -w - o - margin, w + o + margin, -o - margin, depth + margin
    floor = [at(a0, b0, slope(a0, b0)), at(a1, b0, slope(a1, b0))]
    floor += [at(a1, b1, slope(a1, b1)), at(a0, b1, slope(a0, b1))]
    above = prism(floor, (0, 0, high - min(p[2] for p in floor)))
    # The dormer's roof: its mass under its top, less that mass lowered by its thickness.
    if kind == "flat":
        outer = box(-w - o, w + o, -o, depth, low, plate + spec["roof_thickness_mm"])
        drop = spec["roof_thickness_mm"]
    else:
        drop = lift
        if kind in ("gable", "hip"):

            def top(a):
                return plate + lift + (w - abs(a)) * tp

            profile = [(-w - o, top(-w - o)), (0, top(0)), (w + o, top(w + o))]
            outer = along([*profile, (w + o, low), (-w - o, low)], -o, depth)
        if kind in ("shed", "hip"):
            ends = [(-o, plate + lift - o * tp), (depth, plate + lift + depth * tp)]
            front_slope = across([*ends, (depth, low), (-o, low)], -w - o, w + o)
            outer = front_slope if kind == "shed" else outer.common(front_slope)
    under = outer.copy()
    under.translate(vector((0, 0, -drop)))
    space = under.common(above)

    def solid(shape, part):
        solids = [s for s in shape.Solids if s.Volume > 1e-3]
        if len(solids) != 1:
            raise ValueError(f"{name}: its {part} did not come out as one solid")
        return solids[0].removeSplitter()

    roof = solid(outer.cut(under).common(above), "roof")
    front = solid(box(-w, w, 0, t, low, high).common(space), "front")
    left = solid(box(-w, -w + t, t, depth, low, high).common(space), "left cheek")
    right = solid(box(w - t, w, t, depth, low, high).common(space), "right cheek")
    inside = solid(box(-w + t, w - t, t, depth, low, high).common(space), "inside")
    # The opening: the inside's foot on the slope, as a prism through the host.
    feet = [f for f in inside.Faces if f.normalAt(*f.ParameterRange[::2]).z < -1e-6]
    if len(feet) != 1:
        raise ValueError(f"{name}: the opening in the roof could not be worked out")
    ring = [p.Point for p in feet[0].OuterWire.OrderedVertexes]
    bottom, top_z = face.BoundBox.ZMin - 1000, face.BoundBox.ZMax + 1000
    opening = prism([(p.x, p.y, bottom) for p in ring], (0, 0, top_z - bottom))
    # Every part must stand on this one facet.
    hull = convex_hull([(p.X, p.Y) for s in (roof, front, left, right) for p in s.Vertexes])
    footprint = Part.Face(Part.makePolygon([vector((x, y, 0)) for x, y in hull + hull[:1]]))
    crossed = facet_crossings(footprint, face)
    if crossed:
        raise ValueError(f"{name} does not stand on one slope: it crosses {' and '.join(crossed)}")
    window = window_record(spec)
    wall = dormer_front(spec, origin, (ux, uy), (vx, vy), base - elevation)
    glazing = []
    if window:
        if window["sill_mm"] <= t * ta:
            raise ValueError(
                f"{name}: its window's sill must clear the slope across its front "
                f"(over {t * ta:.0f} mm)"
            )
        front = solid(front.cut(opening_cutter(window, wall, elevation)), "front")
        glazing = opening_shape(window, wall, elevation).Solids
    # The parts touch one another. Left as separate solids they would interfere with each other
    # (OCC's check calls it self-intersection), and booleans with the dormer, such as the clash
    # audit's, could then take a cheek for inside its roof; sharing the faces they touch along,
    # they do not.
    parts = [front, left, right, roof, *glazing]
    _, pieces = parts[0].generalFuse(parts[1:])
    if any(len(p) != 1 for p in pieces):
        raise ValueError(f"{name}: its parts could not be joined")
    return {
        "parts": [p[0] for p in pieces],
        "opening": opening,
        "front": wall,
        "foot": [(p.x, p.y, p.z) for p in ring],
        "slope": ta,
    }


def convex_hull(points):
    """The convex hull of plan points, anticlockwise (Andrew's monotone chain)."""
    points = sorted(set((round(x, 6), round(y, 6)) for x, y in points))
    if len(points) < 3:
        return points

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def dormer_shape(spec, host, elevation):
    """A dormer's solids as one compound, in dormer_geometry's order."""
    import Part

    return Part.makeCompound(dormer_geometry(spec, host, elevation)["parts"])


def column_shape(spec, elevation):
    """Revit's architectural column (models.Column): a box turned about its centre, or a
    cylinder, standing at its position from its base up its height."""
    import FreeCAD as App
    import Part

    x, y = spec["position"]
    z, height = elevation + spec.get("base_mm", 0), spec["height_mm"]
    if spec.get("profile") == "round":
        return Part.makeCylinder(spec["width_mm"] / 2, height, App.Vector(x, y, z))
    w, d = spec["width_mm"] / 2, spec["depth_mm"] / 2
    turn = math.radians(spec.get("rotation_deg", 0))
    cos, sin = math.cos(turn), math.sin(turn)
    corners = [(x + u * cos - v * sin, y + u * sin + v * cos, z)
               for u, v in ((-w, -d), (w, -d), (w, d), (-w, d))]  # fmt: skip
    return prism(corners, (0, 0, height))


def ceiling_shape(spec, elevation):
    """Revit's ceiling (models.Ceiling): its outline less its openings, its underside its
    height above the level, its thickness up."""
    z = elevation + spec["height_mm"]
    shape = prism([(x, y, z) for x, y in spec["outline"]], (0, 0, spec["thickness_mm"]))
    for hole in spec.get("openings", []):
        shape = shape.cut(prism([(x, y, z - 1) for x, y in hole], (0, 0, spec["thickness_mm"] + 2)))
    return shape.removeSplitter()


# A fixture's IFC class (models.Fixture), as FreeCAD names it: kitchen casework is furniture,
# a hob an appliance, the rest sanitary terminals.
FIXTURE_IFC = {
    "counter": "Furniture", "tall_unit": "Furniture", "sink": "Sanitary Terminal",
    "hob": "Electric Appliance", "wc": "Sanitary Terminal", "basin": "Sanitary Terminal",
    "bath": "Sanitary Terminal", "shower": "Sanitary Terminal",
}  # fmt: skip
# Kitchen units: the worktop's thickness and its overhang over their fronts; the plinth's
# height and how far it stands back from them. A shower tray's thickness (mm).
WORKTOP, OVERHANG, PLINTH, PLINTH_RECESS, TRAY = 30, 20, 100, 60, 40


PAINT_MM = 2.0  # paint's layer on its face: thin enough to be the face, thick enough to render


def paint_shape(spec, elevation, obj):
    """Revit's Paint (models.Paint): its host's faces on the painted side as built (a wall's
    openings cut and joins made, a floor's or roof's slopes), only those open to the air (not
    a layer's face inside it), each grown PAINT_MM out along its own normal (a split region
    1 mm more), split to its region where it has one (walls)."""
    import Part

    host = next((o for o in obj.Document.Objects
                 if getattr(o, "TetragonId", "") == spec["host"]), None)  # fmt: skip
    if host is None or host.Shape.isNull():
        raise ValueError(f"{spec['id']}: its host {spec['host']} is not built")
    record = json.loads(host.Specification)
    face_name = spec.get("face", "exterior")
    if record["kind"] == "wall":
        (x0, y0), (x1, y1) = record["start"], record["end"]
        length = math.dist((x0, y0), (x1, y1))
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        sign = 1 if face_name == "exterior" else -1

        def wanted(n):  # the exterior is the wall's local -y, the interior its +y
            return n.x * sign * uy + n.y * -sign * ux > 0.999
    elif face_name == "top":

        def wanted(n):  # what looks up: a floor's top, a roof's slopes
            return n.z > 0.2
    else:

        def wanted(n):  # what looks down: a soffit, an underside
            return n.z < -0.2

    solids = host.Shape.Solids
    depth = PAINT_MM + (1.0 if spec.get("region_mm") or spec.get("outline_mm") else 0.0)
    layers = []
    for face in host.Shape.Faces:
        if not isinstance(face.Surface, Part.Plane):
            continue
        u0, u1, v0, v1 = face.ParameterRange
        normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        if not wanted(normal):
            continue
        # Open to the air: a point just off its middle lies in none of the host's solids.
        probe = face.CenterOfMass + normal * 1.0
        if any(solid.isInside(probe, 0.1, False) for solid in solids):
            continue
        layers.append(face.extrude(normal * depth))
    if not layers:
        raise ValueError(f"{spec['id']}: {spec['host']} has no {face_name} face open to paint")
    layer = Part.makeCompound(layers)
    if spec.get("region_mm"):
        a0, z0, a1, z1 = spec["region_mm"]
        t = record.get("thickness_mm", 300)
        box = Part.makeBox(a1 - a0, 2 * t + 4 * PAINT_MM, z1 - z0,
                           vector((a0, -t - 2 * PAINT_MM, z0)))  # fmt: skip
        layer = layer.common(moved(box, wall_transform(record, elevation)))
        if layer.isNull() or layer.Volume <= 0:
            raise ValueError(f"{spec['id']}: its region covers none of the wall's face")
    if spec.get("outline_mm"):
        # A floor's, roof's or ceiling's split face: the layer where it lies over the outline.
        bounds = layer.BoundBox
        ring = [vector((x, y, bounds.ZMin - 10)) for x, y in spec["outline_mm"]]
        prism = Part.Face(Part.makePolygon([*ring, ring[0]])).extrude(
            vector((0, 0, bounds.ZLength + 20))
        )
        layer = layer.common(prism)
        if layer.isNull() or layer.Volume <= 0:
            raise ValueError(f"{spec['id']}: its outline covers none of {spec['host']}'s face")
    return layer


def toposurface_shape(spec, elevation):
    """Revit's Toposurface (models.Toposurface): its points' Delaunay triangles as its top, a
    flat bottom `depth_mm` below its lowest point and plumb sides round its outline, one
    closed solid."""
    import Part

    from tetragon.topography import outline, triangles

    points = [(float(x), float(y), elevation + float(z)) for x, y, z in spec["points"]]
    tris = triangles(spec["points"])
    bottom = min(p[2] for p in points) - spec.get("depth_mm", 500)

    def face(ring):
        return Part.Face(Part.makePolygon([vector(p) for p in [*ring, ring[0]]]))

    faces = [face([points[i] for i in t]) for t in tris]
    edges = outline(tris)
    following = dict(edges)
    loop, start = [], edges[0][0]
    current = start
    while True:
        loop.append(current)
        current = following[current]
        if current == start:
            break
    for a, b in edges:
        (ax, ay, az), (bx, by, bz) = points[a], points[b]
        faces.append(face([(ax, ay, bottom), (bx, by, bottom), (bx, by, bz), (ax, ay, az)]))
    faces.append(face([(points[i][0], points[i][1], bottom) for i in reversed(loop)]))
    solid = Part.Solid(Part.makeShell(faces))
    if solid.Volume < 0:
        solid.reverse()
    return solid


def model_font():
    """The font Model Text is cut from: DejaVu Sans, as FreeCAD's own Python ships it with
    matplotlib, so text builds alike on every machine; else a system sans."""
    from pathlib import Path

    candidates = []
    try:
        import matplotlib

        candidates.append(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf")
    except ImportError:
        pass
    candidates += [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                   Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
                   Path("C:/Windows/Fonts/arial.ttf")]  # fmt: skip
    for path in candidates:
        if path.is_file():
            return str(path)
    raise ValueError("Model Text needs a font: none of DejaVu Sans or Arial was found")


def model_text_shape(spec, elevation):
    """Revit's Model Text (models.ModelText): its letters' outlines as faces (holes in an O
    or A kept), extruded `depth_mm`, standing on its baseline facing local -y or lying in plan,
    aligned about and turned at its position."""
    import Part

    size = spec["height_mm"]
    letters = Part.makeWireString(spec["text"], model_font(), size, 0)
    faces = []
    for wires in letters:
        if not wires:
            continue  # a space
        made = Part.makeFace(wires, "Part::FaceMakerBullseye")
        faces += list(made.Faces)
    if not faces:
        raise ValueError(f"{spec['id']}: its text has no letters to build")
    shape = Part.makeCompound(faces)
    box = shape.BoundBox
    shift = {"left": -box.XMin, "center": -(box.XMin + box.XMax) / 2,
             "right": -box.XMax}[spec.get("align", "left")]  # fmt: skip
    solids = []
    for face in faces:
        moved_face = face.copy()
        moved_face.translate(vector((shift, 0, 0)))
        if spec.get("orientation", "vertical") == "vertical":
            # The text's plane is x right, y up: stood up into x right, z up, its face at -y.
            moved_face.rotate(vector((0, 0, 0)), vector((1, 0, 0)), 90)
            solids.append(moved_face.extrude(vector((0, -spec["depth_mm"], 0))))
        else:
            solids.append(moved_face.extrude(vector((0, 0, spec["depth_mm"]))))
    import FreeCAD as App

    x, y = spec["position"]
    placement = App.Placement(vector((x, y, elevation + spec.get("base_mm", 0))),
                              App.Rotation(vector((0, 0, 1)), spec.get("rotation_deg", 0)))  # fmt: skip
    return moved(Part.makeCompound(solids), placement)


def fixture_shape(spec, elevation):
    """A kitchen or bathroom fixture (models.Fixture): one solid that reads as what it is,
    made in its own frame (its middle at 0, its front to -y, its foot at 0) and set on its
    place, turned. A counter: units on a recessed plinth under a worktop overhanging them; a
    tall unit; a sink unit: a counter with its bowl and drain cut in; a hob: its glass and its
    four rings; a wall-hung WC: its pan, the bowl cut in, on the cistern behind it; a wall-hung
    basin, its front corners rounded and its bowl cut in; a bath, hollowed; a shower: its tray
    dished to its drain, a 10 mm glass screen along its front."""
    import FreeCAD as App
    import Part

    w, d, h = spec["width_mm"], spec["depth_mm"], spec["height_mm"]
    left, right, front, back = -w / 2, w / 2, -d / 2, d / 2

    def box(x0, y0, z0, x1, y1, z1):
        return Part.makeBox(x1 - x0, y1 - y0, z1 - z0, vector((x0, y0, z0)))

    def rounded(solid, radius, keep=lambda edge: True):
        """`solid` with its upright edges (those `keep` takes) rounded to `radius`."""
        upright = [e for e in solid.Edges if abs(e.Vertexes[0].Z - e.Vertexes[-1].Z) > 1e-6]
        return solid.makeFillet(radius, [e for e in upright if keep(e)])

    def oval(x, y, a, b, z0, z1):
        """An upright elliptic prism from z0 to z1, `a` across x and `b` along y from (x, y)."""
        centre, across, along = vector((x, y, z0)), vector((x + a, y, z0)), vector((x, y + b, z0))
        curve = (
            Part.Ellipse(across, along, centre) if a >= b else Part.Ellipse(along, across, centre)
        )
        return Part.Face(Part.Wire(curve.toShape())).extrude(vector((0, 0, z1 - z0)))

    def disc(x, y, r, z0, z1):
        return Part.makeCylinder(r, z1 - z0, vector((x, y, z0)))

    def units(top):
        return box(left, front, top - WORKTOP, right, back, top).fuse([
            box(left, front + OVERHANG, PLINTH, right, back, top - WORKTOP),
            box(left, front + OVERHANG + PLINTH_RECESS, 0, right, back, PLINTH),
        ])  # fmt: skip

    kind = spec["fixture_type"]
    if kind == "counter":
        shape = units(h)
    elif kind == "tall_unit":
        shape = box(left, front, PLINTH, right, back, h).fuse(
            box(left, front + PLINTH_RECESS, 0, right, back, PLINTH)
        )
    elif kind == "sink":  # the bowl 80 in from the worktop's front, the taps' deck behind it
        bowl = rounded(box(left + 100, front + 80, h - 180, right - 100, back - 140, h + 1), 40)
        middle = (front + 80 + back - 140) / 2
        shape = units(h).cut(bowl).cut(disc(0, middle, 45, h - 183, h - 179))
    elif kind == "hob":  # the big rings at the back
        shape = box(left, front, 0, right, back, h)
        ring = min(w, d) / 4
        for x, y, r in ((-1, 1, 0.75), (1, 1, 0.75), (-1, -1, 0.55), (1, -1, 0.55)):
            shape = shape.cut(disc(x * w / 4, y * d / 4, r * ring, h - 1, h + 1))
    elif kind == "wc":  # the pan's top at 420, as a seat's
        cistern = box(left, back - 150, 0, right, back, h)
        reach = 0.6 * (d - 150)  # the pan's rounded front, back from its tip
        pan = oval(0, front + reach, w / 2, reach, 250, 420).fuse(
            box(left, front + reach, 250, right, back - 150, 420)
        )
        bowl = oval(0, front + 40 + (d - 220) / 2, w / 2 - 50, (d - 220) / 2, 290, 421)
        shape = cistern.fuse(pan).cut(bowl)
    elif kind == "basin":
        body = rounded(box(left, front, 0, right, back, h), min(100, w / 4, d / 4),
                       lambda edge: abs(edge.Vertexes[0].Y - front) < 1e-6)  # fmt: skip
        reach = (d - 140) / 2  # the bowl 50 in from the front, the tap's deck behind it
        shape = body.cut(
            oval(0, front + 50 + reach, w / 2 - 60, reach, h - min(120, h - 30), h + 1)
        )
    elif kind == "bath":
        floor = max(100, h - 420)
        hollow = box(left + 90, front + 70, floor, right - 90, back - 70, h + 1)
        shape = box(left, front, 0, right, back, h).cut(rounded(hollow, min(150, d / 2 - 71)))
    else:  # a shower: the tray dished 10 mm inside its 40 mm rim, its drain in the middle
        tray = box(left, front, 0, right, back, TRAY).cut(
            box(left + 40, front + 40, TRAY - 10, right - 40, back - 40, TRAY + 1)
        )
        tray = tray.cut(disc(0, 0, 50, TRAY - 15, TRAY - 9))
        shape = tray.fuse(box(left, front, TRAY, right, front + 10, h))
    x, y = spec["position"]
    turned = App.Rotation(vector((0, 0, 1)), spec.get("rotation_deg", 0))
    place = App.Placement(vector((x, y, elevation + spec.get("base_mm", 0))), turned)
    return moved(shape.removeSplitter(), place)


def railing_shape(spec, elevation):
    """Revit's railing (models.Railing): its top rail swept along the path raised to its
    height, on square balusters standing plumb on the path (tetragon.railings), one compound."""
    import Part

    from tetragon import railings

    centre = railings.top_rail(spec)
    if spec.get("top_rail", "round") == "round":
        # A true circle, not a polygon's facets: plans and elevations draw its two edges.
        pts = [vector((x, y, z + elevation)) for x, y, z in centre]
        tangent = pts[1] - pts[0]
        circle = Part.Wire(Part.makeCircle(spec["top_rail_mm"] / 2, pts[0], tangent))
        rail = Part.Wire(Part.makePolygon(pts).Edges).makePipeShell([circle], True, False, 2)
    else:
        rail = sweep_shape({"path": centre, "profile": railings.rail_profile(spec)}, elevation)
    posts = []
    for baluster in railings.balusters(spec):
        _, _, z, height, _ = baluster
        foot = [(x, y, z + elevation) for x, y in railings.baluster_outline(spec, baluster)]
        posts.append(prism(foot, (0, 0, height)))
    return Part.makeCompound([rail, *posts])


def stair_shape(spec, elevation):
    """A stair's solid: its runs' treads, risers and stringers and its landings, the parts
    tetragon.stair_details.stair_parts gives, each solid of one compound."""
    import Part

    from tetragon.stair_details import stair_parts

    shapes = []
    for part in stair_parts(spec):
        if part["kind"] == "slab":
            z = elevation + part["base_mm"]
            shapes.append(
                prism([(x, y, z) for x, y in part["outline"]], (0, 0, part["thickness_mm"]))
            )
        else:
            shapes.append(sweep_shape(part, elevation))
    return Part.makeCompound(shapes)


def sweep_shape(spec, elevation):
    import Part

    if spec.get("kind") == "gutter" and spec.get("gutter_eaves"):
        return gutter_run_shape(spec, elevation)
    pts = [vector((p[0], p[1], p[2] + elevation)) for p in spec["path"]]
    tangent = pts[1] - pts[0]
    tangent.normalize()
    up = vector((0, 0, 1))
    if abs(tangent.dot(up)) > 0.99:
        up = vector((0, 1, 0))
    left = up.cross(tangent)
    left.normalize()
    vertical = tangent.cross(left)
    path = Part.Wire(Part.makePolygon(pts).Edges)

    horizontal = max(p.z for p in pts) - min(p.z for p in pts) < 1e-3
    # Crisp 45° architectural corner miters (RightCorner=1) for horizontal cornices;
    # smooth RoundCorner=2 for pipes, bends, and general 3D sweeps.
    transition = 1 if spec.get("kind") == "cornice" and horizontal and len(pts) >= 3 else 2

    def swept(profile):
        points = [pts[0] + left * x + vertical * y for x, y in profile]
        wire = Part.Wire(Part.makePolygon(points + points[:1]).Edges)
        return path.makePipeShell([wire], True, False, transition)

    if spec.get("profile_end"):
        # Revit's Swept Blend: the start profile at the path's start blended to the end
        # profile at its end, along its one straight segment (models.Sweep.profile_end).
        def section(profile, at):
            points = [at + left * x + vertical * y for x, y in profile]
            return Part.Wire(Part.makePolygon(points + points[:1]).Edges)

        sections = [section(spec["profile"], pts[0]), section(spec["profile_end"], pts[-1])]
        return path.makePipeShell(sections, True, False, transition).removeSplitter()
    shape = swept(spec["profile"])
    for hole in spec.get("profile_voids", []):
        shape = shape.cut(swept(hole))
    for outlet in spec.get("gutter_outlets", []):
        centre = pts[0] + tangent * outlet["offset_mm"]
        z0 = min(p[1] for p in spec["profile"]) - 1
        height = max(p[1] for p in spec["profile"]) - z0 + 1
        cutter = Part.makeCylinder(
            outlet["diameter_mm"] / 2, height, vector((centre.x, centre.y, centre.z + z0))
        )
        shape = shape.cut(cutter)
    return shape.removeSplitter()


def gutter_run_shape(spec, elevation):
    """A gutter run (Sweep.gutter_eaves) as one solid: each segment the profile extruded along
    it and cut by the mitre planes at its corners (tetragon.gutter_runs.mitres), the segments
    fused, so outer and inner corners meet face to face with no gap or overlap; a stop-end
    over the profile's convex hull closes each free end, inside the run's length; outlets are
    bored through it, centred across its width."""
    import Part

    from tetragon import gutter_runs

    path, profile = spec["path"], spec["profile"]
    z = path[0][2] + elevation
    xs, ys = [p[0] for p in profile], [p[1] for p in profile]
    is_closed = gutter_runs.closed(path)
    corners = gutter_runs.mitres(path, is_closed)
    gutter_runs.spans(path, min(xs), max(xs), is_closed)  # refuses mitres that would cross
    reach = max(abs(x) for x in xs) + 1

    def section(outline, origin, u, d=0.0):
        left = vector((-u[1], u[0], 0))
        start = vector((origin[0] + u[0] * d, origin[1] + u[1] * d, z))
        points = [start + left * x + vector((0, 0, y)) for x, y in outline]
        return Part.Face(Part.Wire(Part.makePolygon(points + points[:1]).Edges))

    pieces = []
    count = len(path) - 1
    for i in range(count):
        a, b = path[i], path[i + 1]
        size = math.dist(a[:2], b[:2])
        u = ((b[0] - a[0]) / size, (b[1] - a[1]) / size)
        (m0, c0), (m1, c1) = corners[i], corners[i + 1]
        extra = (
            reach
            * max(abs(m0[0] * u[0] + m0[1] * u[1]) / c0, abs(m1[0] * u[0] + m1[1] * u[1]) / c1)
            + 1
        )
        face = section(profile, a, u, -extra)
        for hole in spec.get("profile_voids", []):
            face = face.cut(section(hole, a, u, -extra))
        bar = face.extrude(vector((u[0], u[1], 0)) * (size + 2 * extra))
        # Between the mitre lines at its ends, a little wider than the profile either side.
        band = [
            (a[0] + m0[0] * x / c0, a[1] + m0[1] * x / c0) for x in (min(xs) - 1, max(xs) + 1)
        ] + [(b[0] + m1[0] * x / c1, b[1] + m1[1] * x / c1) for x in (max(xs) + 1, min(xs) - 1)]
        low = z + min(ys) - 1
        pieces.append(
            bar.common(prism([(x, y, low) for x, y in band], (0, 0, max(ys) - min(ys) + 2)))
        )
    if not is_closed:
        cap = gutter_runs.hull(profile)
        t = gutter_runs.STOP_END_MM
        # Each drawn facing into the run from its end: at the far end, x left of the run is
        # right of that direction.
        for p, q, outline in (
            (path[0], path[1], cap),
            (path[-1], path[-2], [(-x, y) for x, y in cap]),
        ):
            size = math.dist(p[:2], q[:2])
            u = ((q[0] - p[0]) / size, (q[1] - p[1]) / size)
            pieces.append(section(outline, p, u).extrude(vector((u[0], u[1], 0)) * t))
    shape = pieces[0].multiFuse(pieces[1:]).removeSplitter() if len(pieces) > 1 else pieces[0]
    x = gutter_runs.centre(profile)
    for outlet in spec.get("gutter_outlets", []):
        i, d, u = gutter_runs.along(path, outlet["offset_mm"])
        a = path[i]
        cx, cy = a[0] + u[0] * d - u[1] * x, a[1] + u[1] * d + u[0] * x
        cutter = Part.makeCylinder(
            outlet["diameter_mm"] / 2,
            max(ys) - min(ys) + 2,
            vector((cx, cy, z + min(ys) - 1)),
        )
        shape = shape.cut(cutter)
    return shape.removeSplitter()


# UPE 160 (EN 10365): height, flange width, web, flange thickness, root radius (mm).
UPE160 = (160, 70, 5.5, 9.5, 12)


def wall_band(run, near, far, extend):
    """A band along a run of wall edges (clockwise (start, end) pairs, inward to the right):
    from `near` to `far` mm inward of their line, mitred at the run's corners and carried on
    `extend` mm past both ends."""
    from tetragon.render_mesh import line_meet

    chains = []
    for distance in (near, far):
        lines = []
        for a, b in run:
            length = math.dist(a, b)
            u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
            lines.append(((a[0] + distance * u[1], a[1] - distance * u[0]), u, length))
        (start, u, _), (end, v, length) = lines[0], lines[-1]
        chain = [(start[0] - u[0] * extend, start[1] - u[1] * extend)]
        for (p, u, _), (q, v, _) in zip(lines, lines[1:], strict=False):
            chain.append(q if abs(u[0] * v[1] - u[1] * v[0]) < 1e-9 else line_meet(p, u, q, v))
        chain.append((end[0] + v[0] * (length + extend), end[1] + v[1] * (length + extend)))
        chains.append(chain)
    return chains[0] + chains[1][::-1]


def upe_ring(points, height, width, web, flange, radius):
    """A channel ring round a clockwise outline: web outside, parallel flanges with root radii
    inside, each member mitred where it meets the next."""
    import Part

    from tetragon.render_mesh import line_meet

    edges = []
    for a, b in zip(points, points[1:] + points[:1], strict=True):
        length = math.dist(a, b)
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        edges.append((a, length, u, (u[1], -u[0])))  # inward is to the right

    def inner(i):  # the inner corner at vertex i, where edges i - 1 and i meet
        (a0, _, u0, n0), (a1, _, u1, n1) = edges[i - 1], edges[i]
        return line_meet(
            (a0[0] + n0[0] * width, a0[1] + n0[1] * width),
            u0,
            (a1[0] + n1[0] * width, a1[1] + n1[1] * width),
            u1,
        )

    corners = [inner(i) for i in range(len(edges))]
    reach = 2 * width + max(math.dist(p, q) for p, q in zip(points, corners, strict=True))
    h, r = height, radius
    members = []
    for i, (a, length, u, n) in enumerate(edges):
        start = (a[0] - u[0] * reach, a[1] - u[1] * reach)

        def at(s, z, start=start, n=n):  # s inward from the web's outer face
            return vector((start[0] + n[0] * s, start[1] + n[1] * s, z))

        def line(p, q):
            return Part.LineSegment(at(*p), at(*q)).toShape()

        def arc(p, centre, q, angle):
            mid = (centre[0] + r * math.cos(angle), centre[1] + r * math.sin(angle))
            return Part.Arc(at(*p), at(*mid), at(*q)).toShape()

        section = Part.Wire(
            [
                line((0, -h), (width, -h)),
                line((width, -h), (width, -h + flange)),
                line((width, -h + flange), (web + r, -h + flange)),
                arc((web + r, -h + flange), (web + r, -h + flange + r), (web, -h + flange + r), 1.25 * math.pi),
                line((web, -h + flange + r), (web, -flange - r)),
                arc((web, -flange - r), (web + r, -flange - r), (web + r, -flange), 0.75 * math.pi),
                line((web + r, -flange), (width, -flange)),
                line((width, -flange), (width, 0)),
                line((width, 0), (0, 0)),
                line((0, 0), (0, -h)),
            ]
        )  # fmt: skip
        run = length + 2 * reach
        bar = Part.Face(section).extrude(vector((u[0] * run, u[1] * run, 0)))
        j = (i + 1) % len(edges)
        mitre = [(x, y, -h - 1) for x, y in (a, edges[j][0], corners[j], corners[i])]
        members.append(bar.common(prism(mitre, (0, 0, h + 2))))
    return members[0].multiFuse(members[1:]).removeSplitter()


def balcony_shape(spec, elevation):
    """Channels, individual deck boards, posts, rails and evenly spaced balusters; the optional
    fixings (rods, brackets) and privacy screens follow, and the soffit comes last. A concrete
    balcony's slab takes the place of the channels and boards."""
    import FreeCAD as App
    import Part

    from tetragon.profiles import handrail as handrail_profile
    from tetragon.render_mesh import (
        balcony_fixings,
        balcony_outline,
        deck_boards,
        line_meet,
        offset_corners,
        railing_members,
        railing_segments,
        screen_panels,
        wall_runs,
    )

    w, p, h, fw, t = (
        spec[k]
        for k in ("width_mm", "projection_mm", "frame_height_mm", "frame_width_mm", "steel_mm")
    )
    points, _ = balcony_outline(spec)
    outlined = bool(spec.get("outline"))
    # A splayed or outline balcony's frame is a ring round its outline, its boards clipped.
    splayed = outlined or bool(spec.get("left_splay_mm") or spec.get("right_splay_mm"))
    concrete = spec.get("construction", "steel") == "concrete"
    upe = not concrete and spec.get("frame_profile", "channel") == "upe160"
    rows = deck_boards(spec)
    board = rows[0][-1]

    def plate(inset, z, height):
        face = Part.Face(Part.makePolygon([vector((x, y, z)) for x, y in points + points[:1]]))
        if inset:
            face = face.makeOffset2D(-inset, 2)  # intersection joins keep sharp corners
        return face.extrude(vector((0, 0, height)))

    def block(box):
        x0, x1, y0, y1, z0, z1 = box
        return Part.makeBox(x1 - x0, y1 - y0, z1 - z0, vector((x0, y0, z0)))

    if concrete:
        # One slab over the whole outline, splayed or square; its top is the deck (z 0).
        parts = [plate(0, -h, h)]
    elif splayed:
        # A channel ring mitred at every corner of the splayed outline: web on the outside,
        # flanges top and bottom. Boards and soffit are clipped to the clear opening.
        if upe:
            parts = [upe_ring(points, *UPE160)]
        else:
            channel = plate(0, -h, h).cut(plate(fw, -h, h))
            channel = channel.cut(plate(t, -h + t, h - 2 * t).cut(plate(fw, -h + t, h - 2 * t)))
            parts = [channel.removeSplitter()]
        deck = plate(fw, -spec["deck_mm"], spec["deck_mm"])
        xs = [x for x, _ in points]
        if outlined:
            from tetragon.render_mesh import board_zones

            # A member of the frame's width under each mitre where the deck's zones meet, from
            # the ring on one side to the ring on the other, its top under the boards.
            clear = [vector((x, y, 0)) for x, y in offset_corners(points, fw)]
            ring = Part.Face(Part.makePolygon(clear + clear[:1]))
            for (cx, cy), (dx, dy) in board_zones(spec)[1]:
                reach = 4 * (max(xs) - min(xs)) + 4 * p
                line = Part.makeLine(
                    vector((cx, cy, 0)), vector((cx + dx * reach, cy + dy * reach, 0))
                )
                hits = sorted(
                    (v.Point - vector((cx, cy, 0))).Length for v in ring.section(line).Vertexes
                )
                if len(hits) < 2:
                    raise ValueError("A deck mitre must cross the balcony's clear opening")
                a, b = hits[0] - fw / 2, hits[1] + fw / 2
                nx, ny = -dy * fw / 2, dx * fw / 2
                member = prism(
                    [
                        (cx + dx * a + nx, cy + dy * a + ny, -h),
                        (cx + dx * b + nx, cy + dy * b + ny, -h),
                        (cx + dx * b - nx, cy + dy * b - ny, -h),
                        (cx + dx * a - nx, cy + dy * a - ny, -h),
                    ],
                    (0, 0, h - spec["deck_mm"]),
                )
                parts[0] = parts[0].fuse(member.common(plate(0, -h, h))).removeSplitter()
            zones = {}
            for polygon, u, n, at, width in rows:
                if id(polygon) not in zones:
                    zones[id(polygon)] = prism(
                        [(x, y, -spec["deck_mm"]) for x, y in polygon], (0, 0, spec["deck_mm"])
                    )
                along = [x * u[0] + y * u[1] for x, y in polygon]
                lo, hi = min(along) - 1, max(along) + 1
                band = [
                    (u[0] * a + n[0] * b, u[1] * a + n[1] * b, -spec["deck_mm"])
                    for a, b in ((lo, at), (hi, at), (hi, at + width), (lo, at + width))
                ]
                pieces = prism(band, (0, 0, spec["deck_mm"])).common(zones[id(polygon)]).Solids
                if len(pieces) != 1:
                    raise ValueError("A deck board must cross its zone of the deck once")
                parts.append(pieces[0])
        for y, _ in [] if outlined else rows:
            row = Part.makeBox(
                max(xs) - min(xs) + 2,
                board,
                spec["deck_mm"],
                vector((min(xs) - 1, y, -spec["deck_mm"])),
            )
            pieces = row.common(deck).Solids
            if len(pieces) != 1:
                raise ValueError("A deck board row must cross the balcony's clear opening once")
            parts.append(pieces[0])
    else:
        if upe:
            parts = [upe_ring(points, *UPE160)]
        else:
            profile = [
                [0, -h], [fw, -h], [fw, -h + t], [t, -h + t], [t, -t], [fw, -t], [fw, 0], [0, 0]
            ]  # fmt: skip
            outline = [(0, 0), (w, 0), (w, p), (0, p)]
            channels = [
                sweep_shape({"path": [(*a, 0), (*b, 0)], "profile": profile}, 0)
                for a, b in zip(outline, outline[1:] + outline[:1], strict=True)
            ]
            parts = [channels[0].multiFuse(channels[1:]).removeSplitter()]
        for y, _ in rows:
            parts.append(
                Part.makeBox(w - 2 * fw, board, spec["deck_mm"], vector((fw, y, -spec["deck_mm"])))
            )
    if upe:
        # The innermost board is fitted to the masonry: it runs over the rear member, cut down
        # by the deck's thickness, to the facade, so no steel edge shows along the wall. On an
        # outline balcony one runs along each run of wall edges, past its ends over the frame.
        xs = [x for x, _ in points]
        if outlined:
            strips = [
                prism(
                    [(x, y, -spec["deck_mm"]) for x, y in wall_band(run, -1, fw, 6 * fw)],
                    (0, 0, spec["deck_mm"] + 1),
                )
                for run in wall_runs(spec)
            ]
        else:
            strips = [
                Part.makeBox(
                    max(xs) - min(xs) + 2,
                    fw + 1,
                    spec["deck_mm"] + 1,
                    vector((min(xs) - 1, -1, -spec["deck_mm"])),
                )
            ]
        for strip in strips:
            parts[0] = parts[0].cut(strip).removeSplitter()
        for strip in strips:
            parts.append(plate(0, -spec["deck_mm"], spec["deck_mm"]).common(strip).Solids[0])

    height = spec["railing_height_mm"]
    continuous = spec.get("continuous_railing", False)
    members = railing_members(spec)
    post = members["post"]
    posts = set()
    segments = railing_segments(spec)
    hw, hh = spec.get("handrail_width_mm", 0), spec.get("handrail_height_mm", 45)
    if hw:
        # Handrails directly after the boards (render_mesh.material_role), one per railing run,
        # mitred where runs meet at any angle and square at free ends and openings.
        def edge(i, side):
            (a, b) = segments[i]
            length = math.dist(a, b)
            u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
            n = (-u[1] * side * hw / 2, u[0] * side * hw / 2)
            return (a[0] + n[0], a[1] + n[1]), u

        def joined(i, j):
            return (
                0 <= j < len(segments)
                and math.dist(segments[min(i, j)][1], segments[max(i, j)][0]) < 1e-6
            )

        for i, (a, b) in enumerate(segments):
            ends = {}
            for side in (1, -1):
                start, u = edge(i, side)
                length = math.dist(a, b)
                ends[side] = (
                    line_meet(*edge(i - 1, side), start, u) if joined(i, i - 1) else start,
                    line_meet(start, u, *edge(i + 1, side))
                    if joined(i, i + 1)
                    else (start[0] + u[0] * length, start[1] + u[1] * length),
                )
            z = height - hh
            corners = [ends[1][0], ends[1][1], ends[-1][1], ends[-1][0]]
            rail_solid = prism([(x, y, z) for x, y in corners], (0, 0, hh))
            radius = spec.get("handrail_radius_mm", 0)
            if radius:
                # The rounded section (profiles.handrail), run past both mitres and trimmed.
                length = math.dist(a, b)
                u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
                start = (a[0] - u[0] * 2 * hw, a[1] - u[1] * 2 * hw)
                section = [
                    vector((start[0] - u[1] * sx, start[1] + u[0] * sx, z + sy))
                    for sx, sy in handrail_profile(hw, hh, radius_mm=radius, segments=6)
                ]
                run = length + 4 * hw
                bar = Part.Face(Part.makePolygon(section + section[:1])).extrude(
                    vector((u[0] * run, u[1] * run, 0))
                )
                rail_solid = rail_solid.common(bar).Solids[0]
            parts.append(rail_solid)
        height -= hh  # posts stop under the handrail
    post_top = height
    height -= spec.get("handrail_gap_mm", 0)  # the steel top rail and balusters stop here

    def rail(a, b, normal_width, vertical_height, z):
        length = math.dist(a, b)
        shape = Part.makeBox(
            length, normal_width, vertical_height, vector((0, -normal_width / 2, z))
        )
        return moved(
            shape,
            App.Placement(
                vector((*a, 0)),
                App.Rotation(vector((0, 0, 1)), math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))),
            ),
        )

    def direction(i):
        (a, b) = segments[i]
        length = math.dist(a, b)
        return ((b[0] - a[0]) / length, (b[1] - a[1]) / length)

    def mitred(shape, i, bay, bays):
        """With the UPE product detail, trim a flat where its run meets the next one, along the
        corner's bisector; the simplified railing lets the two flats overlap there."""
        for j, at in ((i - 1, 0), (i + 1, 1)):
            if bay != at * (bays - 1) or not 0 <= j < len(segments):
                continue
            corner = segments[i][at]
            if math.dist(corner, segments[j][1 - at]) > 1e-6:
                continue  # a free end or an opening
            (ui, uj), keep = (direction(i), direction(j)), (1 - 2 * at)
            m = (ui[0] - uj[0], ui[1] - uj[1]) if at == 0 else (uj[0] - ui[0], uj[1] - ui[1])
            size = math.hypot(*m)
            if size < 1e-9:
                continue  # runs in line
            m = (m[0] / size * 1000, m[1] / size * 1000)
            n = (-m[1], m[0])
            if n[0] * ui[0] * keep + n[1] * ui[1] * keep > 0:
                n = (-n[0], -n[1])  # away from the run
            beyond = [
                (corner[0] + m[0], corner[1] + m[1]),
                (corner[0] - m[0], corner[1] - m[1]),
                (corner[0] - m[0] + n[0], corner[1] - m[1] + n[1]),
                (corner[0] + m[0] + n[0], corner[1] + m[1] + n[1]),
            ]
            shape = shape.cut(prism([(x, y, -h - 10) for x, y in beyond], (0, 0, h + 3000)))
        return shape

    # An outline balcony's posts are square to their run (a corner post to the run it ends),
    # so a post that ends a run at a wall stands flat to it, whatever the wall's angle.
    turned = {}

    def turn(point, angle):
        return turned.setdefault((round(point[0], 6), round(point[1], 6)), (point, angle))[1]

    for index, (a, b) in enumerate(segments):
        length = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        bays = 1 if continuous or spec.get("corner_posts_only") else math.ceil(length / 1200)
        for bay in range(bays):
            start = (a[0] + ux * length * bay / bays, a[1] + uy * length * bay / bays)
            end = (a[0] + ux * length * (bay + 1) / bays, a[1] + uy * length * (bay + 1) / bays)
            posts.update((start, end))
            # Posts stay square to the axes; with the UPE product detail, flats and balusters on
            # an oblique run start past the post's corner, not at its half width.
            half = post / 2 * ((abs(ux) + abs(uy)) if upe else 1)
            ends = (half, half)
            if outlined:
                run = math.atan2(uy, ux)
                ends = tuple(
                    post / 2 * (abs(math.cos(run - at)) + abs(math.sin(run - at)) if upe else 1)
                    for at in (turn(start, run), turn(end, run))
                )
            sa = (start[0] + ux * ends[0], start[1] + uy * ends[0])
            sb = (end[0] - ux * ends[1], end[1] - uy * ends[1])
            top_w, top_h = members["top"]
            flats = [rail(sa, sb, top_w, top_h, height - top_h)]
            if spec.get("upper_flat_mm"):
                # Frederiksberg: a second flat under the top rail, the balusters through it.
                flats.append(rail(sa, sb, top_w, top_h, height - 2 * top_h - spec["upper_flat_mm"]))
            bottom_z = members["bottom_z"]
            if members["bottom"]:
                flats.append(rail(sa, sb, *members["bottom"], bottom_z))
                bottom_z += members["bottom"][1]
            parts += [mitred(f, index, bay, bays) for f in flats] if upe else flats
            clear = math.dist(sa, sb)
            shape, width, depth = members["baluster"]
            n = max(
                1,
                math.ceil((clear - spec["max_clear_gap_mm"]) / (width + spec["max_clear_gap_mm"])),
            )
            spacing = (clear - n * width) / (n + 1)
            for i in range(n):
                along = spacing + width / 2 + i * (width + spacing)
                x, y = sa[0] + ux * along, sa[1] + uy * along
                bh = height - top_h - bottom_z
                if shape == "round":
                    parts.append(Part.makeCylinder(width / 2, bh, vector((x, y, bottom_z))))
                else:
                    bar = Part.makeBox(width, depth, bh, vector((-width / 2, -depth / 2, bottom_z)))
                    parts.append(
                        moved(
                            bar,
                            App.Placement(
                                vector((x, y, 0)),
                                App.Rotation(vector((0, 0, 1)), math.degrees(math.atan2(uy, ux))),
                            ),
                        )
                    )
    if post and outlined:
        for (x, y), angle in sorted(turned.values()):
            square = Part.makeBox(post, post, post_top, vector((-post / 2, -post / 2, 0)))
            parts.append(
                moved(
                    square,
                    App.Placement(
                        vector((x, y, 0)), App.Rotation(vector((0, 0, 1)), math.degrees(angle))
                    ),
                )
            )
    elif post:
        for x, y in sorted(posts):
            parts.append(
                Part.makeBox(post, post, post_top, vector((x - post / 2, y - post / 2, 0)))
            )
    for fixing in balcony_fixings(spec):
        if "rod" in fixing:
            lug, wall_lug = block(fixing["lug"]), block(fixing["wall_lug"])
            a, b, diameter = fixing["rod"]
            axis = vector(b) - vector(a)
            rod = Part.makeCylinder(diameter / 2, axis.Length, vector(a), axis)
            parts += [lug, block(fixing["wall_plate"]), wall_lug]
            parts.append(rod.cut(lug).cut(wall_lug).Solids[0])  # trimmed into its lugs
        else:
            leg = block(fixing["leg"])
            a, b, size = fixing["strut"]
            length = math.hypot(b[1] - a[1], b[2] - a[2])
            ny, nz = -(b[2] - a[2]) / length * size / 2, (b[1] - a[1]) / length * size / 2
            band = [(a[1] + ny, a[2] + nz), (b[1] + ny, b[2] + nz), (b[1] - ny, b[2] - nz)]
            band.append((a[1] - ny, a[2] - nz))
            strut = prism([(a[0] - size / 2, y, z) for y, z in band], (size, 0, 0))
            above = block((-1000, w + 1000, -1000, p + 1000, -h, 0))  # the frame's underside
            parts += [block(fixing["wall_plate"]), leg, strut.cut(leg).cut(above).Solids[0]]
    panels = screen_panels(spec)
    parts += [block(clamp) for panel in panels for clamp in panel["clamps"]]
    parts += [block(panel["glass"]) for panel in panels]  # the last solids before the soffit
    thickness = spec.get("soffit_mm", 0)
    fall = spec.get("soffit_fall_percent", 0)
    if (
        not math.isfinite(thickness)
        or not math.isfinite(fall)
        or not 0 <= thickness <= 10
        or not 0 <= fall <= 5
    ):
        raise ValueError("Soffit thickness must be 0–10 mm and fall 0–5%")
    if thickness:
        # Lower front edge flush to frame underside; rear rises inside the clear opening.
        # Vertical extrusion accounts for slope, preserving true plate-normal thickness.
        slope = fall / 100
        rise = (p - 2 * fw) * slope
        vertical = thickness * math.hypot(1, slope)
        if rise + vertical + spec["deck_mm"] >= h:
            raise ValueError("Soffit fall and thickness must clear the underside of the deck")
        opening = [(fw, fw), (w - fw, fw), (w - fw, p - fw), (fw, p - fw)]
        if splayed:  # the clear opening: bottom face of the inset prism
            bottom = min(plate(fw, 0, 1).Faces, key=lambda f: f.CenterOfMass.z)
            opening = [(v.X, v.Y) for v in bottom.OuterWire.OrderedVertexes]
        if outlined:  # it falls toward local +y across the clear opening
            ys = [y for _, y in offset_corners(points, fw)]
            near, far = min(ys), max(ys)
            rise = (far - near) * slope
            if rise + vertical + spec["deck_mm"] >= h:
                raise ValueError("Soffit fall and thickness must clear the underside of the deck")
            opening = [(x, y, -h + rise * (far - y) / (far - near)) for x, y in opening]
        else:
            opening = [(x, y, -h + rise * (p - fw - y) / (p - 2 * fw)) for x, y in opening]
        parts.append(prism(opening, (0, 0, vertical)))
    return moved(
        Part.makeCompound(parts),
        App.Placement(
            vector((*spec["origin"], elevation + spec["base_mm"])),
            App.Rotation(vector((0, 0, 1)), spec["rotation_deg"]),
        ),
    )


DIMENSIONS = {
    "arch_rise_mm": "ArchRise",
    "sidelight_width_mm": "SidelightWidth",
    "soffit_mm": "SoffitThickness",
    "soffit_fall_percent": "SoffitFallPercent",
    "transom_height_mm": "TransomHeight",
    "projection_mm": "Projection",
    "railing_height_mm": "RailingHeight",
    "sash_mm": "Sash",
    "width_mm": "Width",
    "height_mm": "Height",
    "thickness_mm": "Thickness",
    "depth_mm": "Depth",
    "offset_mm": "Offset",
    "sill_mm": "Sill",
    "frame_mm": "Frame",
    "length_mm": "Length",
    "eaves_mm": "Eaves",
    "overhang_mm": "Overhang",
    "pitch_deg": "Pitch",
}


# This module is loaded only in FreeCAD. Keep Arch's IFC/property lifecycle intact.
bootstrap()
ArchComponent = importlib.import_module("ArchComponent")


class ElementProxy(ArchComponent.Component):
    """Arch-compatible feature proxy. Stored specs remain data, never Python expressions."""

    def __init__(self, obj, spec, elevation):
        self._ready = False
        super().__init__(obj)
        obj.Proxy = self
        self.Type = {"wall": "Wall", "window": "Window", "door": "Window"}.get(
            spec["kind"], "Component"
        )
        self.set_properties(obj, spec, elevation)
        self._ready = True

    def onChanged(self, obj, prop):
        super().onChanged(obj, prop)
        if not getattr(self, "_ready", False) or prop not in {
            *DIMENSIONS.values(),
            "Specification",
            "StoreyElevation",
        }:
            return
        spec = self.current_spec(obj)
        if spec["kind"] in ("window", "door") and prop == "Specification":
            # Adding or removing a head arch changes the walls that trim it.
            refresh_head_arch_neighbours(obj.Document)
        if spec["kind"] == "roof":
            # Its dormers stand on its slopes: they follow it, as openings follow their wall.
            for dormer in getattr(obj, "Openings", []):
                dormer.HostSpecification = json.dumps(spec)
                dormer.StoreyElevation = obj.StoreyElevation
                dormer.touch()
            return
        if spec["kind"] != "wall":
            return
        # Shape calculation reads parameters, never neighbour Shapes: no circular
        # document links or dependence on FreeCAD's recompute order.
        for other in obj.Document.Objects:
            if (
                other is not obj
                and isinstance(getattr(other, "Proxy", None), ElementProxy)
                and getattr(other.Proxy, "_ready", False)
            ):
                if other.Proxy.current_spec(other)["kind"] == "wall":
                    other.touch()
        for opening in obj.Openings:
            opening.HostSpecification = json.dumps(spec)
            opening.StoreyElevation = obj.StoreyElevation
            opening.touch()
        # The head arches at this wall's corners: its own, and those of the walls it joins.
        refresh_head_arch_neighbours(obj.Document)

    def set_properties(self, obj, spec, elevation):
        obj.addProperty("App::PropertyString", "TetragonId", "Tetragon")
        obj.TetragonId = spec["id"]
        obj.addProperty("App::PropertyString", "Specification", "Tetragon")
        obj.Specification = json.dumps(spec)
        obj.addProperty("App::PropertyString", "SourceEvidence", "Tetragon")
        obj.SourceEvidence = json.dumps(spec["evidence"])
        obj.addProperty("App::PropertyString", "ProductReference", "Tetragon")
        obj.ProductReference = json.dumps(spec.get("product"))
        obj.setEditorMode("ProductReference", 1)
        obj.addProperty("App::PropertyString", "MaterialName", "Tetragon")
        obj.MaterialName = spec["material"]
        obj.addProperty("App::PropertyDistance", "StoreyElevation", "Tetragon")
        obj.StoreyElevation = elevation
        obj.addProperty("App::PropertyLinkList", "Openings", "Tetragon")
        obj.addProperty("App::PropertyLinkList", "TrimBy", "Tetragon")
        obj.setEditorMode("TrimBy", 1)
        obj.addProperty("App::PropertyLinkList", "CapBy", "Tetragon")
        obj.setEditorMode("CapBy", 1)
        obj.addProperty("App::PropertyLinkList", "BaseBy", "Tetragon")
        obj.setEditorMode("BaseBy", 1)
        obj.addProperty("App::PropertyString", "HostSpecification", "Tetragon")
        # An opening's head arch is trimmed by these walls at its host's corners, as
        # [spec, elevation] pairs; empty without an arch (see refresh_head_arch_neighbours).
        obj.addProperty("App::PropertyString", "HostNeighbours", "Tetragon")
        write_dimensions(obj, spec)
        for name in [
            "TetragonId",
            "Specification",
            "SourceEvidence",
            "StoreyElevation",
            "HostSpecification",
            "HostNeighbours",
        ]:
            obj.setEditorMode(name, 1)
        ifc = {
            "wall": "Wall",
            "window": "Window",
            "door": "Door",
            "slab": "Slab",
            "roof": "Roof",
            "gutter": "Flow Segment",
            "cornice": "Building Element Proxy",
            "sweep": "Building Element Proxy",
            "balcony": "Building Element Proxy",
            "stair": "Stair",
            "column": "Column",
            "railing": "Railing",
            "ceiling": "Covering",
            # An assembly of walls, a roof and a window in the IFC (ifc_export.dormer_parts).
            "dormer": "Building Element Proxy",
            "model_text": "Building Element Proxy",
            "form": "Building Element Proxy",
            "curtain_system": "Curtain Wall",
            "toposurface": "Building Element Proxy",
            "paint": "Covering",
        }
        if spec["kind"] == "fixture":
            obj.IfcType = FIXTURE_IFC[spec["fixture_type"]]
        else:
            obj.IfcType = ifc[spec["kind"]]

    def update(self, obj, spec, elevation):
        """Write a changed spec onto this element, as set_properties writes a new one. Its own
        change handling is held off: sync_document follows the elements joined to it."""
        self._ready = False
        try:
            obj.Specification = json.dumps(spec)
            obj.SourceEvidence = json.dumps(spec["evidence"])
            obj.ProductReference = json.dumps(spec.get("product"))
            obj.MaterialName = spec["material"]
            obj.StoreyElevation = elevation
            write_dimensions(obj, spec)
            obj.Label = spec["name"] or spec["id"]
            if spec["kind"] == "fixture":  # a WC made a bath is still a sanitary terminal
                obj.IfcType = FIXTURE_IFC[spec["fixture_type"]]
        finally:
            self._ready = True

    def current_spec(self, obj):
        spec = json.loads(obj.Specification)
        for key, name in DIMENSIONS.items():
            if key in spec:
                value = getattr(obj, name)
                spec[key] = value if key.endswith("percent") else value.Value
        return spec

    def execute(self, obj):

        spec = self.current_spec(obj)
        if _fixed is not None and _fixed.name == obj.Document.Name:
            _fixed.executed.append(spec["id"])
        elevation = obj.StoreyElevation.Value
        kind = spec["kind"]
        if kind == "wall":
            # Opening links keep this cut in sync with editable opening dimensions.
            opens = [o.Proxy.current_spec(o) for o in obj.Openings]
            neighbours = document_walls(obj.Document)
            # Each head arch's pocket is trimmed exactly as the opening trims its arch.
            arches = [stored_head_arch_neighbours(o) for o in obj.Openings]
            obj.Shape = wall_shape(spec, elevation, opens, neighbours, arches)
        elif kind in ("window", "door"):
            from tetragon.wall_arcs import local_host

            host = local_host(json.loads(obj.HostSpecification), spec)  # a curved wall's tangent
            obj.Shape = opening_shape(spec, host, elevation, stored_head_arch_neighbours(obj))
        elif kind == "slab":
            import Part

            layers = spec.get("layers") or [{"thickness_mm": spec["thickness_mm"]}]
            if abs(sum(layer["thickness_mm"] for layer in layers) - spec["thickness_mm"]) > 0.01:
                raise ValueError("Slab layer thicknesses must match the total")
            from tetragon.floor_falls import drains_of
            from tetragon.floor_slope import rise

            # A sloped floor's layers lie on its inclined plane (tetragon.floor_slope); a floor
            # laid to a drain has its top layer fall to it (tetragon.floor_falls).
            z, shapes = elevation + spec["base_mm"], []
            for index, layer in enumerate(layers):
                if drains_of(spec) and index == len(layers) - 1:
                    shape = falls_solid(spec["outline"], drains_of(spec), z,
                                        z + layer["thickness_mm"])  # fmt: skip
                elif spec.get("vertex_offsets_mm"):  # warped through its corners' heights
                    shape = warped_solid(spec["outline"], spec["vertex_offsets_mm"], z,
                                         layer["thickness_mm"])  # fmt: skip
                else:
                    shape = prism(
                        [(x, y, z + rise(spec, (x, y))) for x, y in spec["outline"]],
                        (0, 0, layer["thickness_mm"]),
                    )
                offsets = spec.get("vertex_offsets_mm") or [0]
                for hole in spec.get("openings", []):
                    if spec.get("vertex_offsets_mm"):  # through the whole warp, from below
                        low, span = z - 1 + min(offsets), max(offsets) - min(offsets)
                        cutter = prism([(x, y, low) for x, y in hole],
                                       (0, 0, span + layer["thickness_mm"] + 2))  # fmt: skip
                    else:
                        cutter = prism([(x, y, z - 1 + rise(spec, (x, y))) for x, y in hole],
                                       (0, 0, layer["thickness_mm"] + 2))  # fmt: skip
                    shape = shape.cut(cutter)
                shapes.append(shape.removeSplitter())
                z += layer["thickness_mm"]
            obj.Shape = Part.makeCompound(shapes) if len(shapes) > 1 else shapes[0]
        elif kind == "ceiling":
            obj.Shape = ceiling_shape(spec, elevation)
        elif kind == "roof":
            shape = roof_shape(spec, elevation)
            # Each dormer on it opens the roof inside itself; the Openings links keep this live.
            for dormer in getattr(obj, "Openings", []):
                shape = shape.cut(dormer_opening(dormer, spec, elevation)).removeSplitter()
            # Its own openings: vertical holes and skylights square to the slope.
            for opening in spec.get("openings", []):
                shape = shape.cut(roof_opening_solid(spec, opening, shape)).removeSplitter()
            obj.Shape = shape
        elif kind == "dormer":
            import Part

            host = json.loads(obj.HostSpecification)
            geometry = dormer_geometry(spec, host, elevation)
            self._opening = (dormer_key(spec, host, elevation), geometry["opening"])
            obj.Shape = Part.makeCompound(geometry["parts"])
        elif kind == "balcony":
            obj.Shape = balcony_shape(spec, elevation)
        elif kind == "stair":
            obj.Shape = stair_shape(spec, elevation)
        elif kind == "column":
            obj.Shape = column_shape(spec, elevation)
        elif kind == "railing":
            obj.Shape = railing_shape(spec, elevation)
        elif kind == "paint":
            obj.Shape = paint_shape(spec, elevation, obj)
        elif kind == "toposurface":
            obj.Shape = toposurface_shape(spec, elevation)
        elif kind == "model_text":
            obj.Shape = model_text_shape(spec, elevation)
        elif kind == "form":  # Model In-Place: an extrusion, a blend or a revolution
            obj.Shape = form_shape(spec, elevation)
        elif kind == "curtain_system":  # on its form's faces
            obj.Shape = curtain_system_shape(spec, json.loads(obj.HostSpecification), elevation)
        elif kind == "fixture":
            obj.Shape = fixture_shape(spec, elevation)
        else:
            obj.Shape = sweep_shape(spec, elevation)
        # Explicit document links keep junction cuts live when a cutter changes.
        # Older FCStd files have no TrimBy property and retain their old geometry.
        for cutter in getattr(obj, "TrimBy", []):
            if cutter.Shape.isNull() or not sound(cutter):
                raise ValueError(f"Invalid trimming shape: {cutter.TetragonId}")
            if obj.Shape.BoundBox.intersect(cutter.Shape.BoundBox):
                obj.Shape = trimmed(obj.Shape, cutter.Shape)
        if getattr(obj, "TrimBy", []) and (obj.Shape.isNull() or obj.Shape.Volume <= 0):
            raise ValueError(f"Trimming removed the entire element: {spec['id']}")
        # Older FCStd files have no CapBy property.
        caps = []
        for cap in getattr(obj, "CapBy", []):
            if cap.Shape.isNull() or not sound(cap):
                raise ValueError(f"Invalid capping shape: {cap.TetragonId}")
            caps.append(cap.Shape)
        if caps:
            obj.Shape = capped_shape(obj.Shape, caps)
            if obj.Shape.isNull() or obj.Shape.Volume <= 0:
                raise ValueError(f"Capping removed the entire element: {spec['id']}")
        # Older FCStd files have no BaseBy property.
        bases = []
        for base in getattr(obj, "BaseBy", []):
            if base.Shape.isNull() or not sound(base):
                raise ValueError(f"Invalid base shape: {base.TetragonId}")
            bases.append(base.Shape)
        if bases:
            obj.Shape = based_shape(obj.Shape, bases)
            if obj.Shape.isNull() or obj.Shape.Volume <= 0:
                raise ValueError(f"Attaching its base removed the entire element: {spec['id']}")

    def onDocumentRestored(self, obj):
        self._ready = False
        super().onDocumentRestored(obj)
        self.Type = {"wall": "Wall", "window": "Window", "door": "Window"}.get(
            json.loads(obj.Specification)["kind"], "Component"
        )
        self._ready = True

    def dumps(self):
        return {"Type": self.Type}

    def loads(self, state):
        self._ready = False
        self.Type = state.get("Type", "Component") if state else "Component"


def dormer_key(spec, host, elevation):
    return json.dumps([spec, host, elevation], sort_keys=True)


def roof_opening_solid(spec, opening, roof):
    """The solid a roof opening (models.RoofOpening) cuts from the roof's shape `roof`: its
    plan outline as a prism through the roof, straight up ("vertical"), or square to the top
    face over its middle ("face": a skylight's well)."""
    import Part

    box = roof.BoundBox
    ring = [(float(x), float(y)) for x, y in opening["outline"]]
    if opening.get("cut", "vertical") == "vertical":
        return prism([(x, y, box.ZMin - 10) for x, y in ring], (0, 0, box.ZLength + 20))
    cx, cy = sum(x for x, _ in ring) / len(ring), sum(y for _, y in ring) / len(ring)
    probe = Part.makeLine(vector((cx, cy, box.ZMin - 10)), vector((cx, cy, box.ZMax + 10)))
    hits = []
    for face in roof.Faces:
        b = face.BoundBox
        if not (b.XMin - 1 <= cx <= b.XMax + 1 and b.YMin - 1 <= cy <= b.YMax + 1):
            continue
        for vertex in probe.section(face).Vertexes:
            u, v = face.Surface.parameter(vertex.Point)
            normal = face.normalAt(u, v)
            if normal.z > 1e-6:
                hits.append((vertex.Point.z, normal))
    if not hits:
        raise ValueError(f"Roof {spec['id']}: an opening's middle lies off its top")
    z, n = max(hits, key=lambda hit: hit[0])
    n = vector((n.x, n.y, n.z))
    n.normalize()
    on = [(x, y, z - (n.x * (x - cx) + n.y * (y - cy)) / n.z) for x, y in ring]
    reach = 3 * spec.get("thickness_mm", 200) + 200
    start = [(x - n.x * reach, y - n.y * reach, h - n.z * reach) for x, y, h in on]
    return prism(start, (n.x * 2 * reach, n.y * 2 * reach, n.z * 2 * reach))


def reveal_groove(reveal, length, thickness, height):
    """The solid a wall reveal cuts, in the wall's local frame (x along it, y across, its
    exterior at -y, z up from its base)."""
    from tetragon.placing import reveal_profile

    sign, face = (1, -thickness / 2) if reveal["side"] == "exterior" else (-1, thickness / 2)
    profile = reveal_profile(reveal)
    if reveal.get("direction", "horizontal") == "vertical":
        x0, z0 = reveal["offset_mm"], reveal.get("z_mm", 0.0)
        points = [(x0 + a, face + sign * d, z0) for a, d in profile]
        return prism(points, (0, 0, height - z0 + 1))
    z0 = reveal.get("z_mm", 0.0)
    points = [(-2 * thickness, face + sign * d, z0 + a) for a, d in profile]
    return prism(points, (length + 4 * thickness, 0, 0))


def dormer_opening(obj, host, elevation):
    """The opening a dormer object cuts in its host roof: the one its last recompute made, if
    made from these parameters, else made again."""
    spec = obj.Proxy.current_spec(obj)
    made = getattr(obj.Proxy, "_opening", None)
    if made and made[0] == dormer_key(spec, host, elevation):
        return made[1]
    return dormer_geometry(spec, host, elevation)["opening"]


def write_dimensions(obj, spec):
    """The spec's dimensions as editable properties; current_spec reads them back."""
    for key, name in DIMENSIONS.items():
        if key in spec:
            if name not in obj.PropertiesList:
                obj.addProperty(
                    "App::PropertyAngle"
                    if key.endswith("deg")
                    else "App::PropertyFloat"
                    if key.endswith("percent")
                    else "App::PropertyLength",
                    name,
                    "Parameters",
                )
            setattr(obj, name, spec[key])


def document_walls(doc):
    """The document's ready walls as (spec, elevation) pairs, in document order."""
    if _fixed is not None and _fixed.name == doc.Name:
        return _fixed.walls
    return [
        (other.Proxy.current_spec(other), other.StoreyElevation.Value)
        for other in doc.Objects
        if isinstance(getattr(other, "Proxy", None), ElementProxy)
        and getattr(other.Proxy, "_ready", False)
        and json.loads(other.Specification)["kind"] == "wall"
    ]


TRIM_FUZZ_MM = 1e-3


def trimmed(shape, cutter):
    """`shape` less `cutter` (`trim_by`). Where their faces nearly coincide, OCC 8.0 can leave a
    sliver face whose wire crosses itself, which OCC 7.8 did not (a dormer cheek under its
    roof: 0.55 mm²). The cut is then made again with a 1 µm fuzzy value, which merges the
    near-coincident faces, and kept only if that result is valid; a valid plain cut is final."""
    result = shape.cut(cutter).removeSplitter()
    if result.isValid():
        return result
    fuzzy = shape.cut(cutter, TRIM_FUZZ_MM).removeSplitter()
    return fuzzy if fuzzy.isValid() else result


def sound(obj):
    """Whether an element's Shape is valid; asked once per element in a fixed recompute, where
    each Shape is final before any element that trims or caps with it executes."""
    if _fixed is None or _fixed.name != obj.Document.Name:
        return obj.Shape.isValid()
    if obj.Name not in _fixed.valid:
        _fixed.valid[obj.Name] = obj.Shape.isValid()
    return _fixed.valid[obj.Name]


class FixedParameters:
    """One recompute of a document in which no element's parameters change, only its Shape.

    ElementProxy.execute writes nothing else, so while build_document recomputes, every wall
    sees the same neighbour list. It is read from the document once instead of once per wall,
    and the walls that may touch a wall's ends (see touches), or whose envelopes may reach it
    (see wall_shape), are found through grids of their boxes instead of by testing every pair.
    """

    def __init__(self, name, walls):
        self.name, self.walls = name, walls
        self.valid = {}
        # The ids of the elements this recompute executes, in order.
        self.executed = []
        self._touching = {}
        self.lines = BoxGrid([line_box(o, 1.0) for o, _ in self.walls])
        pad = 2.5 * max(o["thickness_mm"] for o, _ in self.walls) if self.walls else 0
        reach = [envelope_reach(o, z, pad) for o, z in self.walls]
        self.reach = BoxGrid([(r[0], r[1], r[3], r[4]) for r in reach])

    def touching(self, spec):
        key = (spec["id"], *spec["start"], *spec["end"])
        if key not in self._touching:
            near = set()
            for p in (spec["start"], spec["end"]):
                near.update(self.lines.near((p[0], p[1], p[0], p[1])))
            self._touching[key] = [
                (joined_neighbour(spec, self.walls[i][0]), self.walls[i][1])
                for i in sorted(near)
                if self.walls[i][0]["id"] != spec["id"] and touches(spec, self.walls[i][0])
            ]
        return self._touching[key]

    def reaching(self, own):
        """The walls whose envelope_reach box, with wall_shape's pad, may meet `own`."""
        return [self.walls[i] for i in self.reach.near((own[0], own[1], own[3], own[4]))]


@contextlib.contextmanager
def fixed_parameters(doc):
    """Recompute `doc` inside this block only while no element's parameters can change."""
    global _fixed
    _fixed = FixedParameters(doc.Name, document_walls(doc))
    try:
        yield
    finally:
        _fixed = None


def stored_head_arch_neighbours(obj):
    """An opening's walls that trim its head arch. None for documents saved before corner
    trimming, which have no HostNeighbours and keep their whole arches."""
    value = getattr(obj, "HostNeighbours", "")
    return json.loads(value) if value else None


def refresh_head_arch_neighbours(doc):
    """Keep each head arch's HostNeighbours in step with the walls' current parameters."""
    elements = [
        o
        for o in doc.Objects
        if isinstance(getattr(o, "Proxy", None), ElementProxy) and getattr(o.Proxy, "_ready", False)
    ]
    walls = [
        (o.Proxy.current_spec(o), o.StoreyElevation.Value)
        for o in elements
        if json.loads(o.Specification)["kind"] == "wall"
    ]
    for o in elements:
        spec = json.loads(o.Specification)
        if spec["kind"] not in ("window", "door") or not hasattr(o, "HostNeighbours"):
            continue
        value = ""
        if spec.get("head_arch"):
            host = json.loads(o.HostSpecification)
            value = json.dumps(head_arch_neighbours(host, o.StoreyElevation.Value, walls))
        if o.HostNeighbours != value:
            o.HostNeighbours = value


def point_above_roofs(shape, caps, slack=1.0):
    """A vertex of a capped wall that rises over its roofs, or None.

    Compared with the highest roof alone, a wall could stand through a lower part of its roof
    unnoticed: interior partitions stood up to 134 mm through the roof at a lower middle wing's
    ridge. Each vertex is tested against the roofs straight above it: none there (past an
    eave, or in a crack between facets), or the highest roof surface there below it. A line
    grazing a roof's edge can miss it, so four lines 0.5 mm aside are tried as well.
    """
    import Part

    top = max(cap.BoundBox.ZMax for cap in caps)
    low = min(shape.BoundBox.ZMin, *(cap.BoundBox.ZMin for cap in caps)) - 1
    for vertex in shape.Vertexes:
        p = vertex.Point
        if p.z > top + slack:
            return p
        for dx, dy in ((0, 0), (0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5)):
            line = Part.makeLine(
                vector((p.x + dx, p.y + dy, low)), vector((p.x + dx, p.y + dy, top + 1))
            )
            heights = [v.Point.z for cap in caps for v in line.section(cap).Vertexes]
            if heights and max(heights) >= p.z - slack:
                break
        else:
            return p
    return None


def capped_shape(shape, caps):
    """`shape` with everything above its capping roofs removed (`Wall.cap_by`).

    The region above a roof is the roof itself plus each of its downward- and upward-facing
    faces swept up past the wall's top: the top faces of adjacent facets meet exactly at hips
    and valleys, where their trimmed undersides leave a sliver of plan uncovered. The tools are
    cut one at a time, undersides first. Fused into one region instead, FreeCAD returned an
    invalid or silently empty region where many facets meet (e.g. an angled wing): walls failed
    validation, or stood on inside the roof. Where two tools only touch (facets at a ridge), a
    one-at-a-time cut can leave the wall's zero-thickness slice in their shared plane standing
    as a fin; then the fused region is tried, and kept only if the wall it leaves is valid,
    below the roofs' top and clear of the roofs.

    Last, where the wall's mitred end lies on a line where two roof faces meet (a hip along the
    corner's bisector, or a lower roof's edge trimmed by the corner wall), the faces can meet
    a fraction of a millimetre apart, and a sliver that thin stands on to the wall's top.
    Then each upward-facing face's prism is cut again shifted 0.75 mm each way, so that
    neighbours overlap; it only removes what stands above the roof's top surface.
    """
    import Part

    top, roofs = shape.BoundBox.ZMax, max(cap.BoundBox.ZMax for cap in caps)
    undersides, others, tops = [], [], []
    for cap in caps:
        others.extend(cap.Solids)
        for face in cap.Faces:
            u0, u1, v0, v1 = face.ParameterRange
            normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            if abs(normal.z) > 1e-6:
                prism = face.extrude(vector((0, 0, top - face.BoundBox.ZMin + 1000)))
                (undersides if normal.z < 0 else others).append(prism)
                if normal.z > 0:
                    tops.append(prism)
    tools = undersides + others

    def tidy(result):
        split = result.removeSplitter()
        return split if split.isValid() else result

    def sound(result):
        return not result.isNull() and result.isValid() and result.BoundBox.ZMax <= roofs + 1

    result = shape
    for tool in tools:
        if result.BoundBox.intersect(tool.BoundBox):
            result = result.cut(tool)
    result = tidy(result)
    if sound(result) or len(tools) < 2:
        return result
    # The fuse can fail outright ("Null shape": a church's tower wall under its stand-in roof,
    # where hip facets meet a fraction of a millimetre apart); the shifted cut below still runs.
    try:
        region = tidy(tools[0].multiFuse(tools[1:]))
    except (ValueError, Part.OCCError):
        region = None
    if region is not None and region.isValid():
        fused = tidy(shape.cut(region))
        if sound(fused) and fused.Volume > 0 and all(fused.common(c).Volume < 1 for c in caps):
            return fused
    overlapping = result
    for prism in tops:
        for dx, dy in ((0.75, 0), (-0.75, 0), (0, 0.75), (0, -0.75)):
            tool = prism.translated(vector((dx, dy, 0)))
            if overlapping.BoundBox.intersect(tool.BoundBox):
                overlapping = overlapping.cut(tool)
    overlapping = tidy(overlapping)
    if (
        sound(overlapping)
        and overlapping.Volume > 0
        and all(overlapping.common(c).Volume < 1 for c in caps)
    ):
        return overlapping
    # The build then names the wall: invalid, or standing above its capping roofs.
    return result


def based_shape(shape, bases):
    """`shape` with everything below the top of the elements it stands on removed
    (`Wall.base_by`, Revit's Attach Base): the elements themselves and each of their
    upward-facing faces swept down past the wall's bottom, cut one at a time, so a wall on a
    sloped floor, a ramp or a lower roof follows its top surface."""
    bottom = shape.BoundBox.ZMin
    tools = []
    for base in bases:
        tools.extend(base.Solids)
        for face in base.Faces:
            u0, u1, v0, v1 = face.ParameterRange
            if face.normalAt((u0 + u1) / 2, (v0 + v1) / 2).z > 1e-6:
                tools.append(face.extrude(vector((0, 0, bottom - face.BoundBox.ZMax - 1000))))
    result = shape
    for tool in tools:
        if result.BoundBox.intersect(tool.BoundBox):
            result = result.cut(tool)
    split = result.removeSplitter()
    return split if split.isValid() else result


def add_element(doc, spec, elevation, floor):
    """A new element object on its storey's floor, not yet linked to the elements it joins."""
    import FreeCAD as App

    obj = doc.addObject("PartDesign::FeaturePython", "Tg_" + spec["id"])
    ElementProxy(obj, spec, elevation)
    obj.Label = spec["name"] or spec["id"]
    floor.addObject(obj)
    if spec.get("void"):  # an in-place void only cuts (models.Form.void): never seen
        obj.Visibility = False
    if App.GuiUp:
        import ArchComponent

        ArchComponent.ViewProviderComponent(obj.ViewObject)
    return obj


def link_element(objects, spec):
    """Link an element to the elements that trim and cap it; paint to its wall, which it is
    built on, so it follows the wall (paint_shape)."""
    obj = objects[spec["id"]]
    obj.TrimBy = [objects[id] for id in spec.get("trim_by", [])]
    if spec["kind"] == "paint":
        obj.TrimBy = [objects[spec["host"]]]
    obj.CapBy = [objects[id] for id in spec.get("cap_by", [])]
    if hasattr(obj, "BaseBy"):
        obj.BaseBy = [objects[id] for id in spec.get("base_by", [])]


def build_document(project):
    import Arch
    import FreeCAD as App

    doc = App.newDocument("Tetragon_" + project["id"])
    doc.Label = project["name"]
    try:
        site = Arch.makeSite(name=project["name"] + " — site")
        building = Arch.makeBuilding(name=project["name"])
        site.Group = [building]
        site.addProperty("App::PropertyString", "TetragonGeoreference", "Tetragon")
        site.TetragonGeoreference = json.dumps(project["site"])
        building.addProperty("App::PropertyString", "TetragonProject", "Tetragon")
        building.TetragonProject = json.dumps(project)
        floors = {}
        for s in project["storeys"]:
            floor = Arch.makeFloor(name=s["name"])
            # Geometry is stored in document-local coordinates. Metadata avoids double translation.
            floor.addProperty("App::PropertyDistance", "TetragonElevation", "Tetragon")
            floor.TetragonElevation = s["elevation_mm"]
            floor.addProperty("App::PropertyString", "TetragonStoreyId", "Tetragon")
            floor.TetragonStoreyId = "storey_" + s["id"]
            floors[s["id"]] = floor
        building.Group = list(floors.values())
        levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
        specs = {e["id"]: e for e in project["elements"]}
        objects = {}
        for spec in project["elements"]:
            objects[spec["id"]] = add_element(
                doc, spec, levels[spec["storey"]], floors[spec["storey"]]
            )
        for spec in project["elements"]:
            link_element(objects, spec)
            # Openings in their walls, dormers on their roofs.
            if spec["kind"] in ("window", "door", "dormer"):
                obj = objects[spec["id"]]
                obj.HostSpecification = json.dumps(specs[spec["host"]])
                host = objects[spec["host"]]
                host.Openings = host.Openings + [obj]
            elif spec["kind"] == "curtain_system":  # built from its form's record
                objects[spec["id"]].HostSpecification = json.dumps(specs[spec["host"]])
        refresh_head_arch_neighbours(doc)
        with fixed_parameters(doc):
            doc.recompute()
        # A dormer that failed says why (off its slope, crossing a ridge...), naming its roof.
        for spec in project["elements"]:
            if spec["kind"] == "dormer" and not object_valid(objects[spec["id"]]):
                dormer_geometry(spec, specs[spec["host"]], levels[spec["storey"]])
        # Where no listed roof lies over part of a capped wall, the wall keeps its full height
        # there: a fin that passes the validity and clash checks. Refuse it, naming the wall.
        for spec in project["elements"]:
            caps = [objects[id].Shape for id in spec.get("cap_by", [])]
            shape = objects[spec["id"]].Shape
            if caps and not shape.isNull():
                above = point_above_roofs(shape, caps)
                if above:
                    raise ValueError(
                        f"Wall {spec['id']} stands above its capping roofs at "
                        f"({above.x:.0f}, {above.y:.0f}, {above.z:.0f}): a roof over it is "
                        "missing from cap_by, or the roofs leave a gap"
                    )
        # A head arch is cut into its host wall only, and trimmed where it meets a wall joined
        # at a corner (head_arch_shape). It must stay clear of balconies, bands, pipes and the
        # other walls: refuse a clash, naming both elements.
        for spec in project["elements"]:
            if spec["kind"] not in ("window", "door") or not spec.get("head_arch"):
                continue
            joined = stored_head_arch_neighbours(objects[spec["id"]])
            arch = head_arch_shape(spec, host_for(specs, spec), levels[spec["storey"]], joined)
            for other in project["elements"]:
                if other["id"] in (spec["id"], spec["host"]) or other["kind"] not in (
                    "balcony",
                    "cornice",
                    "gutter",
                    "sweep",
                    "wall",
                ):
                    continue
                shape = objects[other["id"]].Shape
                if (
                    not shape.isNull()
                    and arch.BoundBox.intersect(shape.BoundBox)
                    and arch.common(shape).Volume > 1
                ):
                    raise ValueError(f"{spec['id']}: head arch collides with {other['id']}")
        report = inspect_objects(objects)
        if not report["valid"]:
            raise ValueError(
                "FreeCAD geometry validation failed: " + ", ".join(report["invalid_elements"])
            )
        report["wall_joins"] = inspect_wall_joins(objects)
        if not report["wall_joins"]["valid"]:
            raise ValueError(
                "Wall join validation failed: " + json.dumps(report["wall_joins"]["issues"])
            )
        # In-place voids only cut (models.Form.void): hidden. Masses only host (models.Form.mass):
        # seen through in the workbench (style_object). Neither is an element of the building's
        # drawings, renders and exports.
        voids = {s["id"] for s in project["elements"] if s.get("void")}
        for id in voids:
            objects[id].Visibility = False
        masses = {s["id"] for s in project["elements"] if s.get("mass")}
        objects = {id: obj for id, obj in objects.items() if id not in voids | masses}
        if App.GuiUp:
            import FreeCADGui as Gui

            for obj in objects.values():
                style_object(obj)
            Gui.activeDocument().activeView().viewAxonometric()
            Gui.activeDocument().activeView().fitAll()
        return doc, objects, report
    except Exception:
        App.closeDocument(doc.Name)
        raise


def open_live_model(path):
    """Open a built model for a live session: its elements only.

    A build's sheets draw every element, so they would draw again on opening and after every
    change; they keep their saved content while the model opens, and are then removed. The
    build's own files keep them.
    """
    import FreeCAD as App

    from tetragon import native_sheets

    native_sheets.HELD["sheets"] = True
    try:
        doc = App.openDocument(str(path))
        sheets = [o.Name for o in doc.Objects if o.TypeId.startswith("TechDraw::")]
        for name in sheets:
            if doc.getObject(name) is not None:
                doc.removeObject(name)
    finally:
        native_sheets.HELD["sheets"] = False
    return doc


def live_ready(doc):
    """Why a model can't follow its project element by element, or None. Models built before
    trims, caps and head-arch corners were stored can't."""
    try:
        _, _, elements = model_parts(doc)
    except StopIteration:
        return "it is not a Tetragon building model"
    for obj in elements.values():
        if not all(hasattr(obj, p) for p in ("TrimBy", "CapBy", "HostNeighbours")):
            return "it was built by an older Tetragon"
    return None


def model_parts(doc):
    """A model's building, its floors by storey id and its elements by id."""
    building = next(o for o in doc.Objects if hasattr(o, "TetragonProject"))
    floors = {
        o.TetragonStoreyId.removeprefix("storey_"): o
        for o in doc.Objects
        if hasattr(o, "TetragonStoreyId")
    }
    elements = {
        o.TetragonId: o for o in doc.Objects if isinstance(getattr(o, "Proxy", None), ElementProxy)
    }
    return building, floors, elements


def walls_following(seeds, walls):
    """The ids of the walls in `walls` whose shape may change with the walls in `seeds`.

    Both are (spec, elevation) pairs; `seeds` hold the changed walls as they were and as they
    are. A wall's footprint follows the walls through its end points (see touches), and its
    shape loses the envelopes of nearby walls that own their junctions (see wall_shape), and
    those envelopes follow their own walls at their ends. So the walls kept are those whose
    envelope may meet a seed's, or the envelope of a wall at a seed's ends.
    """
    if not seeds:
        return set()
    pad = 2.5 * max(o["thickness_mm"] for o, _ in [*walls, *seeds])
    near = list(seeds)
    lines = BoxGrid([line_box(o, 1.0) for o, _ in walls])
    for spec, _ in seeds:
        box = line_box(spec, 1.0)
        for i in lines.near(box):
            other = walls[i][0]
            if touches(other, spec) or touches(spec, other):
                near.append(walls[i])
    reach = [envelope_reach(o, z, pad) for o, z in walls]
    grid = BoxGrid([(r[0], r[1], r[3], r[4]) for r in reach])
    found = set()
    for o, z in near:
        own = envelope_reach(o, z, pad)
        for i in grid.near((own[0], own[1], own[3], own[4])):
            if all(reach[i][k] <= own[k + 3] and own[k] <= reach[i][k + 3] for k in range(3)):
                found.add(walls[i][0]["id"])
    return found


def sync_document(doc, project, design=None):
    """Bring a model made by build_document up to `project`, element by element.

    Elements added, removed or changed since the project stored in the model are created,
    deleted or rewritten; then only they, the walls whose shape may follow a changed wall (see
    walls_following) and the elements FreeCAD finds depending on those are recomputed. The
    result matches build_document(project). The model's problems are reported, not raised:
    the build stays the gate. When the storeys themselves change, nothing is touched and the
    report names why the model must be built again. The model is the proposal: elements
    demolished in the new phase leave it (tetragon.phasing), as they leave the build's, and
    so do the options of each option set but its primary (tetragon.design_options), or but the
    one `design` ({set id: option id}) chooses: the design option being edited.
    """
    import time

    import FreeCAD as App

    from tetragon.design_options import state
    from tetragon.live import project_changes
    from tetragon.phasing import proposal

    project = proposal(state(project, design))
    started = time.monotonic()
    building, floors, objects = model_parts(doc)
    old = json.loads(building.TetragonProject)
    changes = project_changes(old, project)
    if changes["rebuild"]:
        return {"revision": project.get("revision"), "rebuild": changes["rebuild"]}
    specs = {e["id"]: e for e in project["elements"]}
    levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}
    old_specs = {e["id"]: e for e in old["elements"]}
    old_levels = {s["id"]: s["elevation_mm"] for s in old["storeys"]}
    # Elements deleted from the model by hand come back; objects added by hand are left alone.
    lost = {id for id in old_specs if id not in objects}
    if lost:
        for key in ("removed", "changed"):
            changes[key] = [id for id in changes[key] if id not in lost]
        back = set(changes["added"]) | lost
        changes["added"] = [id for id in specs if id in back]
    seeds = [
        (old_specs[id], old_levels[old_specs[id]["storey"]])
        for id in changes["removed"] + changes["changed"]
        if old_specs[id]["kind"] == "wall" and id not in lost
    ] + [
        (specs[id], levels[specs[id]["storey"]])
        for id in changes["added"] + changes["changed"]
        if specs[id]["kind"] == "wall"
    ]
    # Records, not parameters: writing them must not recompute a compound of every element
    # (BIM's BuildingPart and Site).
    for storey in project["storeys"]:
        floor = floors[storey["id"]]
        if floor.Label != storey["name"]:
            floor.Label = storey["name"]
        if floor.TetragonElevation.Value != storey["elevation_mm"]:
            floor.setPropertyStatus("TetragonElevation", "NoRecompute")
            floor.TetragonElevation = storey["elevation_mm"]
    site = next((o for o in doc.Objects if hasattr(o, "TetragonGeoreference")), None)
    if site is not None and json.loads(site.TetragonGeoreference) != project["site"]:
        site.setPropertyStatus("TetragonGeoreference", "NoRecompute")
        site.TetragonGeoreference = json.dumps(project["site"])

    for id in changes["removed"]:
        obj = objects.pop(id)
        for other in objects.values():
            for prop in ("TrimBy", "CapBy", "BaseBy", "Openings"):
                links = getattr(other, prop, [])
                if obj in links:
                    setattr(other, prop, [o for o in links if o is not obj])
        for floor in floors.values():
            if obj in floor.Group:
                floor.removeObject(obj)
        doc.removeObject(obj.Name)
    for id in changes["changed"]:
        obj, spec = objects[id], specs[id]
        obj.Proxy.update(obj, spec, levels[spec["storey"]])
        before = old_specs[id]["storey"]
        if spec["storey"] != before:
            floors[before].removeObject(obj)
            floors[spec["storey"]].addObject(obj)
    for id in changes["added"]:
        spec = specs[id]
        objects[id] = add_element(doc, spec, levels[spec["storey"]], floors[spec["storey"]])
    written = set(changes["changed"]) | set(changes["added"])
    for id in written:
        link_element(objects, specs[id])
    hosted = {}
    for spec in project["elements"]:
        if spec["kind"] in ("window", "door", "dormer", "curtain_system"):
            if spec["kind"] != "curtain_system":
                hosted.setdefault(spec["host"], []).append(objects[spec["id"]])
            if spec["id"] in written or spec["host"] in written:
                value = json.dumps(specs[spec["host"]])
                obj = objects[spec["id"]]
                if obj.HostSpecification != value:
                    obj.HostSpecification = value
    for id, obj in objects.items():
        if specs[id]["kind"] in ("wall", "roof") and list(obj.Openings) != hosted.get(id, []):
            obj.Openings = hosted.get(id, [])
    refresh_head_arch_neighbours(doc)
    walls = [
        (specs[id], levels[specs[id]["storey"]]) for id in objects if specs[id]["kind"] == "wall"
    ]
    for id in walls_following(seeds, walls) - written:
        objects[id].touch()
    stored = json.dumps(project)
    if building.TetragonProject != stored:
        building.setPropertyStatus("TetragonProject", "NoRecompute")
        building.TetragonProject = stored
    # Only the elements: the touched ones and the elements depending on them (a window's host
    # wall, a wall trimmed by a changed one). BIM's floors and building are compounds of every
    # element, which a live model never uses: recomputing them took 12 of a window edit's
    # 12.8 s in a 1,440-element model. They keep their last shape, untouched.
    elements = set(objects.values())
    touched = [o for o in objects.values() if "Touched" in o.State]
    targets = set(touched)
    for obj in touched:
        targets.update(o for o in obj.InListRecursive if o in elements)
    with fixed_parameters(doc):
        if targets:
            doc.recompute(list(targets))
        executed = list(dict.fromkeys(_fixed.executed))
    for container in [building, *floors.values()]:
        container.purgeTouched()
    issues = []
    for id in executed:
        obj = objects[id]
        shape = obj.Shape
        if (
            "Invalid" in obj.State
            or shape.isNull()
            or not shape.Solids
            or shape.Volume <= 0
            or not shape.isValid()
        ):
            problem = "invalid geometry"
            if specs[id]["kind"] == "dormer":
                host = specs[specs[id]["host"]]
                try:
                    dormer_geometry(specs[id], host, levels[host["storey"]])
                except ValueError as exc:
                    problem = str(exc)
            issues.append({"id": id, "problem": problem})
    if App.GuiUp:
        for id in written:
            style_object(objects[id])
    return {
        "revision": project.get("revision"),
        "rebuild": None,
        "added": changes["added"],
        "removed": changes["removed"],
        "changed": changes["changed"],
        "restored": sorted(lost & specs.keys()),
        "recomputed": executed,
        "issues": issues,
        "element_count": len(objects),
        "seconds": round(time.monotonic() - started, 3),
    }


def object_valid(obj):
    shape = obj.Shape
    return (
        not shape.isNull()
        and shape.isValid()
        and bool(shape.Solids)
        and shape.Volume > 0
        and "Invalid" not in obj.State
    )


def inspect_objects(objects):
    rows = []
    invalid = []
    for id, obj in objects.items():
        shape = obj.Shape
        valid = object_valid(obj)
        if not valid:
            invalid.append(id)
        # An element whose build failed has no shape to measure: reported invalid, not raised.
        built = valid or (not shape.isNull() and shape.isValid())
        bb = shape.BoundBox if built else None
        rows.append(
            {
                "id": id,
                "kind": json.loads(obj.Specification)["kind"],
                "ifc_type": obj.IfcType,
                "material": obj.MaterialName,
                "valid": valid,
                "volume_m3": shape.Volume / 1e9 if built else 0.0,
                "surface_area_m2": shape.Area / 1e6 if built else 0.0,
                "solids": len(shape.Solids) if built else 0,
                "bounds_mm": [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]
                if built
                else [],
            }
        )
    return {
        "valid": not invalid,
        "invalid_elements": invalid,
        "elements": rows,
        "element_count": len(rows),
    }


def style_object(obj):
    """Consistent CAD materials and restrained edges; no texture or survey claim."""
    from tetragon.dormers import part_record
    from tetragon.render_mesh import material_role, opening_parts, own_colour

    spec = json.loads(obj.Specification)
    kind = spec["kind"]
    palette = {
        "wall": (0.84, 0.81, 0.72),
        "window": (0.32, 0.43, 0.47),
        "door": (0.35, 0.39, 0.39),
        "slab": (0.77, 0.77, 0.74),
        "roof": (0.39, 0.31, 0.27),
        "cornice": (0.90, 0.88, 0.82),
        "gutter": (0.39, 0.43, 0.44),
        "balcony": (0.23, 0.27, 0.28),
        "stair": (0.62, 0.47, 0.32),
        "dormer": (0.48, 0.50, 0.52),
        "column": (0.74, 0.74, 0.71),
        "railing": (0.20, 0.21, 0.22),
        "ceiling": (0.93, 0.93, 0.91),
        "fixture": (0.94, 0.94, 0.92),
        "model_text": (0.18, 0.19, 0.20),
        "form": (0.70, 0.70, 0.68),
        "curtain_system": (0.23, 0.27, 0.28),
        "toposurface": (0.47, 0.58, 0.36),
        "paint": (0.80, 0.78, 0.72),
    }
    color = (
        (0.88, 0.87, 0.82)
        if kind == "wall" and spec.get("role") == "interior"
        else palette.get(kind, (0.65, 0.65, 0.65))
    )

    def named(material):
        return any(
            name in material.lower()
            for name in (
                "zinc",
                "slate",
                "timber",
                "wood",
                "glass",
                "concrete",
                "plaster",
                "rendered",
                "masonry",
                "steel",
            )
        )

    named_material = named(spec.get("material", ""))
    role_colors = {
        "zinc": (0.48, 0.50, 0.52),
        "tile": (0.29, 0.31, 0.32),
        "glass": (0.67, 0.80, 0.83),
        "frosted": (0.85, 0.91, 0.96),
        "deck": (0.46, 0.30, 0.17),
        "soffit": (1.0, 1.0, 1.0),
        "concrete": (0.64, 0.65, 0.63),
        "plaster": (0.88, 0.87, 0.82),
        "brick": palette["wall"],
        "metal": palette["balcony"],
    }
    solids, colors = obj.Shape.Solids, []
    host = json.loads(obj.HostSpecification) if kind == "curtain_system" else None
    for index, solid in enumerate(solids):
        role = material_role(spec, index, len(solids), host)
        sill, arch = opening_parts(spec, len(solids))
        own, shade, own_named = spec, color, named_material
        if kind == "dormer":
            # Each part as its own kind would be: the cladding, the roof, the window.
            own = part_record(spec, index, len(solids))[0]
            shade, own_named = palette.get(own["kind"], color), named(own["material"])
        if own_named or own_colour(own, role):
            shade = role_colors.get(role, shade)
        if index in (sill, arch):
            own = spec["external_sill" if index == sill else "head_arch"].get("display_color")
            shade = (
                tuple(int(own[i : i + 2], 16) / 255 for i in (1, 3, 5))
                if own
                else (0.38, 0.41, 0.40)
                if index == sill
                else role_colors[role]
            )
        elif own.get("display_color") and not own_colour(own, role):
            shade = tuple(int(own["display_color"][i : i + 2], 16) / 255 for i in (1, 3, 5))
        colors.extend([shade] * len(solid.Faces))
    obj.ViewObject.ShapeColor = colors[0] if colors else color
    obj.ViewObject.LineColor = (0.24, 0.27, 0.28)
    obj.ViewObject.LineWidth = 1.0
    if len(colors) == len(obj.Shape.Faces):
        obj.ViewObject.DiffuseColor = colors
    if spec.get("mass"):  # Revit's In-Place Mass: seen through, to model by its faces
        obj.ViewObject.Transparency = 70


def inspect_wall_joins(objects):
    """Audit actual solids for double-counted material and disconnected supported ends."""
    walls = [
        (id, obj, obj.Proxy.current_spec(obj))
        for id, obj in objects.items()
        if json.loads(obj.Specification)["kind"] == "wall"
    ]
    issues, contacts, distances = [], [], {}
    maximum_overlap = 0.0
    supported_ends = 0
    shapes = {id: obj.Shape for id, obj, _ in walls}
    boxes = [shapes[id].BoundBox for id, _, _ in walls]
    bottoms = [obj.StoreyElevation.Value + spec["base_mm"] for _, obj, spec in walls]

    def separated(a, b, pad=1.0):
        # Boxes more than a millimetre apart cannot touch or overlap; skip the exact query.
        return (
            a.XMin - pad > b.XMax
            or b.XMin - pad > a.XMax
            or a.YMin - pad > b.YMax
            or b.YMin - pad > a.YMax
            or a.ZMin - pad > b.ZMax
            or b.ZMin - pad > a.ZMax
        )

    def distance_between(a, b):
        key = frozenset((a, b))
        if key not in distances:
            distances[key] = shapes[a].distToShape(shapes[b])[0]
        return distances[key]

    # Only walls whose boxes come within a millimetre in plan are tested pairwise.
    grid = BoxGrid([(b.XMin - 1, b.YMin - 1, b.XMax + 1, b.YMax + 1) for b in boxes])
    for i, (id, _obj, _spec) in enumerate(walls):
        box = boxes[i]
        for j in grid.near((box.XMin - 1, box.YMin - 1, box.XMax + 1, box.YMax + 1)):
            if j <= i or separated(box, boxes[j]):
                continue
            other_id = walls[j][0]
            distance = distance_between(id, other_id)
            if distance <= 1e-5:
                contacts.append([id, other_id])
            if box.intersect(boxes[j]):
                volume = max(0.0, shapes[id].common(shapes[other_id]).Volume)
                maximum_overlap = max(maximum_overlap, volume)
                if volume > 1.0:
                    issues.append(
                        {"code": "wall_overlap", "elements": [id, other_id], "volume_mm3": volume}
                    )
    # An end point can only bear on a wall whose centre line's box, widened by half its
    # thickness, holds it.
    bands = BoxGrid([line_box(spec, spec["thickness_mm"] / 2 + 1) for _, _, spec in walls])
    for i, (id, _obj, spec) in enumerate(walls):
        bottom = bottoms[i]
        for endpoint in ("start", "end"):
            p = spec[endpoint]
            candidates = []
            for j in bands.near((p[0], p[1], p[0], p[1])):
                other_id, _other, other_spec = walls[j]
                lo = bottoms[j]
                if (
                    id == other_id
                    or min(bottom + spec["height_mm"], lo + other_spec["height_mm"])
                    - max(bottom, lo)
                    <= 1e-6
                ):
                    continue
                dx, dy = (other_spec["end"][k] - other_spec["start"][k] for k in range(2))
                ox, oy = other_spec["start"]
                length = math.hypot(dx, dy)
                along = ((p[0] - ox) * dx + (p[1] - oy) * dy) / length
                normal = abs((p[0] - ox) * dy - (p[1] - oy) * dx) / length
                if (
                    -1e-6 <= along <= length + 1e-6
                    and normal <= other_spec["thickness_mm"] / 2 + 1e-6
                ):
                    candidates.append(other_id)
            if candidates:
                supported_ends += 1
                gap = min(distance_between(id, other) for other in candidates)
                if gap > 1e-5:
                    issues.append(
                        {"code": "join_gap", "element": id, "endpoint": endpoint, "gap_mm": gap}
                    )
    return {
        "valid": not issues,
        "walls": len(walls),
        "contacts": contacts,
        "supported_endpoints": supported_ends,
        "max_overlap_mm3": maximum_overlap,
        "issues": issues,
    }
