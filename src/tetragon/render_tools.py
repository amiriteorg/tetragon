"""High-level photoreal render pack helpers: shot planning, cover recommendations, quality
presets, and preset-driven rendering (photoreal render packs, step 10).

Kept separate from `tetragon.server` and `tetragon.cli` so MCP tools and CLI commands stay thin.
"""

from __future__ import annotations

import json

from tetragon import looks as looks_mod
from tetragon import rendering
from tetragon import shots as shots_mod
from tetragon.storage import contained

QUALITY_PRESETS: dict[str, tuple[int, int, int]] = {
    "preview": (1280, 720, 32),
    "final": (1920, 1080, 96),
    "hero": (2560, 1440, 160),
}

VALID_SHOTS = ("street_eye", "elevation", "aerial_oblique")
COVER_CLEARANCE_M = 12.0
LOW_GLAZING_SHARE = 0.05


def _clip_to_corridor(a0, f0, a1, f1, length, min_front, max_front):
    """Clip a 2D segment in facade (along, front) coordinates to [0, length] x [min_front, max_front]."""
    t0, t1 = 0.0, 1.0
    da, df = a1 - a0, f1 - f0
    for p_val, q_val in (
        (-da, a0),
        (da, length - a0),
        (-df, f0 - min_front),
        (df, max_front - f0),
    ):
        if abs(p_val) < 1e-12:
            if q_val < 0:
                return None
        else:
            r = q_val / p_val
            if p_val < 0:
                if r > t1:
                    return None
                t0 = max(t0, r)
            else:
                if r < t0:
                    return None
                t1 = min(t1, r)
    if t1 < t0:
        return None
    return (a0 + t0 * da, f0 + t0 * df), (a0 + t1 * da, f0 + t1 * df)


def _facade_obstruction(run, context_buildings, max_distance_m=COVER_CLEARANCE_M):
    """Closest neighbour wall standing directly in front of `run` within `max_distance_m`
    (0.5..max_distance_m in front of the facade, overlapping its span), or None."""
    if not context_buildings:
        return None
    (x0, y0), (x1, y1) = run["start"], run["end"]
    length = run["length_m"]
    if length < 1e-6:
        return None
    tx, ty = (x1 - x0) / length, (y1 - y0) / length
    nx, ny = run["normal"]
    z0 = run["z"][0]
    min_span = min(1.0, 0.15 * length)
    best = None
    for building in context_buildings:
        ring = building.get("ring") or []
        if len(ring) < 3:
            continue
        eave = float(building.get("eave_m", 0.0))
        ridge = float(building.get("ridge_m", eave))
        if max(eave, ridge) <= z0 + 1.5:
            continue
        party = building.get("party") or []
        projected = [
            ((p[0] - x0) * tx + (p[1] - y0) * ty, (p[0] - x0) * nx + (p[1] - y0) * ny) for p in ring
        ]
        n = len(projected)
        for i in range(n):
            a0, f0 = projected[i]
            a1, f1 = projected[(i + 1) % n]
            clipped = _clip_to_corridor(a0, f0, a1, f1, length, 0.5, max_distance_m)
            if clipped is None:
                continue
            (ca0, cf0), (ca1, cf1) = clipped
            span = abs(ca1 - ca0)
            if span < min_span:
                continue
            dist = min(cf0, cf1)
            is_party = bool(party[i]) if i < len(party) else False
            key = (dist, not is_party)
            if best is None or key < best[0]:
                best = (
                    key,
                    {
                        "building_id": building.get("id", ""),
                        "distance_m": round(dist, 2),
                        "span_m": round(span, 2),
                        "blank_wall": is_party,
                        "eave_m": round(eave, 2),
                    },
                )
    return best[1] if best is not None else None


def _load_context_buildings(workspace, project_id):
    """Read context_buildings from the project's site-reference bundle if present."""
    directory = workspace.project_dir(project_id)
    path = contained(workspace.root, directory / "site-reference" / "site_reference.json")
    if not path.is_file():
        return [], False
    bundle = json.loads(path.read_text())
    return list(bundle.get("context_buildings") or []), True


def _load_plan_inputs(workspace, project_id, build_id):
    """Load project dict, site dict, north_angle_deg and render meshes without starting Blender."""
    if build_id is not None:
        build = rendering._load_build(workspace, project_id, build_id)
        project = (
            json.loads(build["snapshot"].read_text())
            if build["snapshot"].is_file()
            else workspace.load(project_id).model_dump(mode="json")
        )
        return project, build["site"], build["north_angle"], build["model"].get("meshes", ())
    project = workspace.load(project_id).model_dump(mode="json")
    site = project.get("site") or {}
    north_angle = float(site.get("north_angle_deg") or 0)
    meshes = ()
    directory = workspace.project_dir(project_id)
    latest_path = contained(workspace.root, directory / "latest-build.json")
    if latest_path.is_file():
        try:
            latest = json.loads(latest_path.read_text())
            latest_id = latest.get("build_id")
            if latest_id and latest.get("revision") == project.get("revision"):
                mesh_path = contained(
                    directory, directory / "builds" / latest_id / "render-mesh.json"
                )
                if mesh_path.is_file():
                    meshes = json.loads(mesh_path.read_text()).get("meshes", ())
        except Exception:
            meshes = ()
    return project, site, north_angle, meshes


def plan_shots(
    workspace,
    project_id,
    build_id=None,
    look="summer-golden",
    shots=None,
    facade=None,
):
    """Plan camera placements, solved sun, cover recommendation and composition warnings
    WITHOUT starting Blender."""
    requested = list(VALID_SHOTS) if shots is None else list(shots)
    if not requested:
        raise ValueError("Give at least one shot to plan")
    for name in requested:
        if name not in VALID_SHOTS:
            raise ValueError(f"Unknown shot {name!r}; one of {', '.join(VALID_SHOTS)}")

    project, site, north_angle, meshes = _load_plan_inputs(workspace, project_id, build_id)
    runs = shots_mod.facades(project, north_angle)
    hero = shots_mod.hero_facade(runs, facade)

    warnings = []
    look_record = None
    sun_position = None
    if look is not None:
        look_spec = looks_mod.load_look(look)
        needs_origin = (
            look_spec.sun is not None
            and look_spec.options.get("sky") != "overcast"
            and site.get("origin_easting_m") is None
        )
        if needs_origin:
            msg = (
                f"Project {project_id} has no site origin (origin_easting_m); "
                f"sun for look {look_spec.id}@{look_spec.version} was not solved"
            )
            warnings.append(msg)
            look_record = {
                "id": look_spec.id,
                "version": look_spec.version,
                "title": look_spec.title,
                "profile": look_spec.profile,
                "sun": None,
                "warnings": [msg],
            }
        else:
            resolved_opts, look_record = looks_mod.resolve(
                rendering.RenderOptions(look=look),
                site,
                facade_bearing_deg=hero["bearing_deg"],
            )
            warnings.extend(look_record.get("warnings") or [])
            if resolved_opts.sun:
                azimuth, elevation = rendering.solar_position(
                    resolved_opts.sun.time,
                    resolved_opts.sun.latitude_deg,
                    resolved_opts.sun.longitude_deg,
                )
                sun_position = {
                    "azimuth_deg": round(azimuth, 4),
                    "elevation_deg": round(elevation, 4),
                    "north_angle_deg": north_angle,
                    "direction": list(rendering.sun_direction(azimuth, elevation, north_angle)),
                }

    context_buildings, site_reference_checked = _load_context_buildings(workspace, project_id)
    obstructions = {
        run["id"]: _facade_obstruction(run, context_buildings, COVER_CLEARANCE_M) for run in runs
    }

    def summarize_facade(run):
        return {
            "id": run["id"],
            "walls": run["walls"],
            "bearing_deg": run["bearing_deg"],
            "length_m": run["length_m"],
            "z": run["z"],
            "glazed_share": run["glazed_share"],
            "score": run["score"],
            "obstruction": obstructions[run["id"]],
        }

    width, height = QUALITY_PRESETS["final"][:2]
    top = shots_mod.facade_top(meshes, hero)
    sun_dir = sun_position["direction"] if sun_position else None
    planned = {}
    for shot_name in requested:
        placed, record = shots_mod.place(shot_name, hero, width, height, sun_dir, None, top)
        placed["frame_element_ids"] = hero["walls"]
        record["top_m"] = round(top, 3) if top is not None else None
        planned[shot_name] = {
            "shot": shot_name,
            "facade": hero["id"],
            "options": placed,
            **record,
        }

    hero_obs = obstructions[hero["id"]]
    hero_low_glazing = hero["glazed_share"] < LOW_GLAZING_SHARE
    composition_warnings = []
    if hero_obs is not None:
        wall_label = "Blank neighbour wall" if hero_obs["blank_wall"] else "Neighbour wall"
        composition_warnings.append(
            f"{wall_label} ({hero_obs['building_id']}) stands {hero_obs['distance_m']} m "
            f"directly in front of facade {hero['id']} (within {COVER_CLEARANCE_M:.0f} m)"
        )
    if hero_low_glazing:
        composition_warnings.append(
            f"Facade {hero['id']} has low glazing ({hero['glazed_share']:.1%}); "
            "street-level cover may read blank"
        )
    warnings.extend(composition_warnings)

    if not composition_warnings:
        cover_shot = "street_eye" if "street_eye" in requested else requested[0]
        cover_facade = hero["id"]
        cover_reason = (
            f"Hero facade {hero['id']} has {hero['glazed_share']:.1%} glazing and is "
            f"unobstructed within {COVER_CLEARANCE_M:.0f} m."
        )
    else:
        alt = None
        if facade is None:
            alt = next(
                (
                    run
                    for run in runs
                    if run["id"] != hero["id"]
                    and obstructions[run["id"]] is None
                    and run["glazed_share"] >= LOW_GLAZING_SHARE
                ),
                None,
            )
        if alt is not None:
            cover_shot = "street_eye"
            cover_facade = alt["id"]
            cover_reason = (
                f"Hero facade {hero['id']} has composition warnings; alternative facade "
                f"{alt['id']} ({alt['glazed_share']:.1%} glazing) is unobstructed for street_eye."
            )
        else:
            cover_shot = "aerial_oblique"
            cover_facade = hero["id"]
            cover_reason = (
                f"Hero facade {hero['id']} has composition warnings for street_eye; "
                "aerial_oblique clears close neighbours and frames the building volume."
            )

    return {
        "project_id": project_id,
        "build_id": build_id,
        "look": look_record,
        "sun_position": sun_position,
        "hero_facade": summarize_facade(hero),
        "facades": [summarize_facade(run) for run in runs],
        "shots": planned,
        "cover": {
            "shot": cover_shot,
            "facade": cover_facade,
            "look": (f"{look_record['id']}@{look_record['version']}" if look_record else look),
            "reason": cover_reason,
            "warnings": composition_warnings,
        },
        "warnings": warnings,
        "site_reference_checked": site_reference_checked,
    }


def render_with_preset(
    workspace,
    project_id,
    build_id,
    look="summer-golden",
    shot="street_eye",
    facade=None,
    quality="preview",
    site_reference=False,
    overrides=None,
    gates="report",
    progress=None,
):
    """Build RenderOptions cleanly from a quality preset, look, shot and optional overrides,
    then run `tetragon.rendering.render`."""
    if quality not in QUALITY_PRESETS:
        raise ValueError(f"Unknown quality preset {quality!r}; one of {', '.join(QUALITY_PRESETS)}")
    if overrides is not None and not isinstance(overrides, dict):
        raise ValueError("overrides must be a JSON object of RenderOptions fields")
    width, height, samples = QUALITY_PRESETS[quality]
    options = {
        "width": width,
        "height": height,
        "samples": samples,
        "gates": gates,
    }
    if quality == "preview":
        options["keep_scene"] = False
    if look is not None:
        options["look"] = look
    if shot is not None:
        options["shot"] = shot
    if facade is not None:
        options["facade"] = facade
    if site_reference:
        options["site_reference"] = True
    if overrides:
        options.update(overrides)
        if "shot" in overrides and overrides["shot"] is None:
            options.pop("shot", None)
    return rendering.render(workspace, project_id, build_id, options, progress=progress)
