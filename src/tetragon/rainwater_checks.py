"""Rainwater that doesn't connect, read from a project's JSON (plain Python, mm).

The shared gate the cases each probed for themselves: every eave of a roof with gutters has
one, every gutter has an outlet, every outlet a downpipe, and no downpipe passes a door, window
or balcony. Gutters are the roof's as placing.hosted_gutters finds them (where its eaves put
them), downpipes a gutter's as gutter_runs.connected_downpipes finds them (standing in its
outlets), so hand-drawn sweeps elsewhere are left alone.
"""

import math

# What a downpipe must not pass: the rest (walls, slabs, other pipes) it runs along by design.
OPENINGS = ("door", "window", "balcony")


def _radius(pipe):
    """A pipe's outer radius: its profile's furthest point from the profile's middle."""
    profile = pipe["profile"]
    cx = sum(p[0] for p in profile) / len(profile)
    cy = sum(p[1] for p in profile) / len(profile)
    return max(math.dist(p, (cx, cy)) for p in profile)


def runs(gutters, reach_mm=150.0, rise_mm=50.0):
    """Gutters joined end to end into runs (pieces of a hand-drawn run, its stop-ends): those
    on one storey whose path ends lie within reach_mm of each other in plan and rise_mm in
    height (pieces of other profiles draw their paths up to a gutter's width apart), each run
    in input order."""
    parent = list(range(len(gutters)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ends = [(g["storey"], g["path"][0], g["path"][-1]) for g in gutters]
    for i, (storey, *a) in enumerate(ends):
        for j in range(i + 1, len(gutters)):
            if ends[j][0] == storey and any(
                math.dist(p[:2], q[:2]) <= reach_mm and abs(p[2] - q[2]) <= rise_mm
                for p in a
                for q in ends[j][1:]
            ):
                parent[root(j)] = root(i)
    grouped = {}
    for i, gutter in enumerate(gutters):
        grouped.setdefault(root(i), []).append(gutter)
    return list(grouped.values())


def rainwater_issues(data):
    """Each way the project's rainwater fails to connect, as {code, element_ids, message,
    details}: eave_without_gutter (a roof with gutters, an eave without), gutter_without_outlet,
    outlet_without_downpipe and downpipe_in_the_way (crossing a door's or window's opening or a
    balcony)."""
    from tetragon.gutter_runs import connected_downpipes
    from tetragon.placing import hosted_gutters, roof_eaves
    from tetragon.rainwater import _in_the_way, rainwater_obstacles

    elements = data.get("elements") or []
    levels = {s["id"]: s.get("elevation_mm", 0) for s in data.get("storeys") or []}
    issues = []
    for roof in (e for e in elements if e.get("kind") == "roof"):
        try:
            hosted = hosted_gutters(elements, roof)
            eaves = [eave["edge"] for eave in roof_eaves(roof)]
        except (KeyError, ValueError, ZeroDivisionError):
            continue  # a roof the builders can't read is validation's to report
        if not hosted:
            continue  # no rainwater hung on it: nothing to connect yet
        covered = {name for _, names in hosted for name in names}
        missing = [name for name in eaves if name not in covered]
        if missing:
            issues.append(
                {
                    "code": "eave_without_gutter",
                    "element_ids": [roof["id"]],
                    "message": f"Roof '{roof['id']}' has gutters but none on its "
                    f"{', '.join(missing)} eave{'s' if len(missing) > 1 else ''}",
                    "details": {"eaves": missing},
                }
            )
    gutters = [e for e in elements if e.get("kind") == "gutter"]
    for run in runs(gutters):
        if not any(g.get("gutter_outlets") for g in run):
            ids = [g["id"] for g in run]
            issues.append(
                {
                    "code": "gutter_without_outlet",
                    "element_ids": ids,
                    "message": (
                        f"Gutter '{ids[0]}' has no outlet: its water goes nowhere"
                        if len(ids) == 1
                        else f"Gutter '{ids[0]}' and the {len(ids) - 1} piece(s) it runs on "
                        "into have no outlet: their water goes nowhere"
                    ),
                    "details": {"run": ids},
                }
            )
    obstacles = None
    for gutter in gutters:
        for outlet in gutter.get("gutter_outlets") or []:
            pipes = connected_downpipes(elements, {**gutter, "gutter_outlets": [outlet]})
            if not pipes:
                issues.append(
                    {
                        "code": "outlet_without_downpipe",
                        "element_ids": [gutter["id"]],
                        "message": f"Gutter '{gutter['id']}''s outlet {outlet['offset_mm']:g} mm "
                        "along it has no downpipe",
                        "details": {"offset_mm": outlet["offset_mm"]},
                    }
                )
            for pipe in pipes:
                if obstacles is None:
                    # The pipe itself against each: a crossing, not roof_rainwater's routing margin
                    # (a pipe 110 mm beside a deck's edge is close, not through it).
                    obstacles = [
                        (*o[:5], 0.0) for o in rainwater_obstacles(data) if o[1] in OPENINGS
                    ]
                level = levels.get(pipe["storey"], 0)
                path = [(p[0], p[1], p[2] + level) for p in pipe["path"]]
                hits = _in_the_way(obstacles, path, _radius(pipe))
                if hits:
                    issues.append(
                        {
                            "code": "downpipe_in_the_way",
                            "element_ids": [pipe["id"], *hits],
                            "message": f"Downpipe '{pipe['id']}' crosses {', '.join(hits)}",
                            "details": {"gutter": gutter["id"], "obstacles": hits},
                        }
                    )
    return issues
