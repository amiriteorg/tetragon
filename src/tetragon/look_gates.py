"""Look gates: numeric bands on a render's final image, so a washed-out aerial, crushed
shadows or glass that reads as paint is caught without an expert looking.

The Blender worker measures the published 8-bit image (blender_worker.image_metrics): luma,
clipping, contrast, colourfulness, the pale share and, with its object index pass, the model
and its glass. This module holds the bands per profile and checks metrics against them.

The bands began as drafts (photoreal render packs research, 2026-12-09, section 5.5), set
after seeing four renders. The realism gates of `daylight_street` and `aerial_oblique` (the
frame's mean luma, dark anchor, tonal range, colourfulness and pale share) are now calibrated on
reference photographs measured with the render's own metric code
(scripts/calibrate_look_gates.py; CALIBRATION): a band spans what nineteen photographs in
twenty of the kind show. The defect gates (clipped highlights, crushed shadows) stay stricter
than photography, which clips skies and crushes shadows a render need not; the glass gates and
the other profiles stay drafts. Gates only report: a failing gate is recorded in the render's
report, never blocks it.
"""

from __future__ import annotations

BANDS_VERSION = "photo-2026-12-11"

# Each gate's metric: its group and key in the metrics. A band is (low, high); None is open.
METRICS = {
    "mean_luma": ("frame", "mean_luma"),
    "p5": ("frame", "p5"),
    "range": ("frame", "range"),
    "clip_high": ("frame", "clip_high"),
    "clip_low": ("frame", "clip_low"),
    "colourfulness": ("frame", "colourfulness"),
    "pale": ("frame", "pale"),
    "subject_clip_high": ("subject", "clip_high"),
    "glass_spread": ("glass", "spread"),
    "glass_ratio": ("glass", "ratio"),
    "glass_structure": ("glass", "structure"),
}

PROFILES = {
    "daylight_street": {
        "mean_luma": (0.358, 0.65),
        "p5": (None, 0.22),
        "range": (0.595, None),
        "clip_high": (None, 0.005),
        "subject_clip_high": (None, 0.001),
        "clip_low": (None, 0.02),
        "colourfulness": (15.5, None),
        "pale": (None, 0.44),
        "glass_spread": (0.05, None),
        "glass_ratio": (None, 1.3),
        "glass_structure": (0.30, None),
    },
    "aerial_oblique": {
        "mean_luma": (0.329, 0.577),
        "p5": (None, 0.30),
        "range": (0.444, None),
        "clip_high": (None, 0.005),
        "clip_low": (None, 0.02),
        "colourfulness": (12.7, None),
        "pale": (None, 0.21),
    },
    "overcast": {
        "mean_luma": (0.388, 0.667),
        "p5": (None, 0.212),
        "range": (0.583, None),
        "clip_high": (None, 0.005),
        "clip_low": (None, 0.01),
        "colourfulness": (11.27, None),
        "pale": (None, 0.511),
        "glass_spread": (0.04, None),
        "glass_ratio": (None, 1.5),
        "glass_structure": (0.25, None),
    },
    "blue_hour": {
        "mean_luma": (0.157, 0.505),
        "p5": (None, 0.146),
        "range": (0.346, None),
        "clip_high": (None, 0.01),
        "clip_low": (None, 0.08),
        "colourfulness": (21.27, None),
        "pale": (None, 0.07),
    },
    # Whole-frame bands until interiors have a mask of their own.
    "interior": {
        "mean_luma": (0.30, 0.55),
        "p5": (None, 0.15),
        "range": (0.45, None),
        "clip_low": (None, 0.02),
        "colourfulness": (22, None),
        "pale": (None, 0.30),
    },
}

# The reference photographs a profile's realism gates are calibrated on, and what they span:
# each gate's 5th, 50th and 95th percentile over the set (scripts/calibrate_look_gates.py
# bands). Two-sided gates take the 5th to the 95th, floors the 5th, ceilings the 95th. Gates
# not listed (the defect and glass gates) and the profiles not here keep their draft bands.
CALIBRATION = {
    "daylight_street": {
        "photos": 88,
        "source": "Wikimedia Commons: Facades in Copenhagen, Apartment buildings in "
        "Copenhagen, Facades in Denmark (freely licensed; 13 material close-ups left out)",
        "measured": "2026-12-10",
        "gates": {
            "mean_luma": (0.3585, 0.4859, 0.6495),
            "p5": (0.0145, 0.0832, 0.2195),
            "range": (0.5954, 0.7939, 0.9289),
            "colourfulness": (15.498, 46.785, 90.424),
            "pale": (0.0235, 0.1053, 0.4391),
        },
        # Photographs clip and crush more than a render should: kept as drafts, for reference.
        "defects": {"clip_high": (0.0009, 0.0155, 0.1786), "clip_low": (0.0013, 0.01, 0.0579)},
    },
    "aerial_oblique": {
        "photos": 48,
        "source": "Dataforsyningen Skråfoto obliques (open data), 8 buildings drawn at random "
        "round each of 6 Danish city centres (seed 1), 120 m round each",
        "measured": "2026-12-10",
        "gates": {
            "mean_luma": (0.3289, 0.4748, 0.5766),
            "p5": (0.1537, 0.2341, 0.3022),
            "range": (0.4443, 0.5427, 0.6876),
            "colourfulness": (12.701, 17.745, 22.563),
            "pale": (0.025, 0.0781, 0.2103),
        },
        "defects": {"clip_high": (0.0003, 0.0019, 0.0097), "clip_low": (0.0, 0.0, 0.0)},
    },
    "overcast": {
        "photos": 104,
        "source": "Wikimedia Commons: Overcast in Denmark, Overcast in Berlin, Overcast in the "
        "Netherlands (freely licensed; streets and buildings mostly, some shore and park)",
        "measured": "2026-12-11",
        "gates": {
            "mean_luma": (0.3876, 0.5344, 0.6668),
            "p5": (0.0178, 0.0813, 0.2118),
            "range": (0.5833, 0.8105, 0.9085),
            "colourfulness": (11.266, 23.725, 55.487),
            "pale": (0.0183, 0.204, 0.511),
        },
        "defects": {"clip_high": (0.0005, 0.0069, 0.0646), "clip_low": (0.002, 0.0135, 0.0524)},
    },
    "blue_hour": {
        "photos": 193,
        "source": "Wikimedia Commons: Blue hour in Copenhagen, in Denmark, in Stockholm, in "
        "Amsterdam, in Flensburg (freely licensed; city fronts and waterfronts at dusk)",
        "measured": "2026-12-11",
        "gates": {
            "mean_luma": (0.1567, 0.3148, 0.5049),
            "p5": (0.0051, 0.0527, 0.1456),
            "range": (0.3463, 0.6136, 0.8167),
            "colourfulness": (21.274, 65.02, 126.294),
            "pale": (0.0002, 0.0047, 0.07),
        },
        "defects": {"clip_high": (0.0003, 0.0095, 0.1627), "clip_low": (0.0005, 0.0114, 0.1506)},
    },
}

# Exposure "auto" per profile: the target weighted median luma, and how much the sky, the
# model (with its glass) and the context each weigh, however much of the frame they fill
# (research report 5.4). An aerial meters the ground, not the sky; blue hour keeps its sky.
METERING = {
    "daylight_street": (0.46, {"subject": 0.6, "context": 0.3, "sky": 0.1}),
    "aerial_oblique": (0.45, {"subject": 0.45, "context": 0.55, "sky": 0.0}),
    "overcast": (0.44, {"subject": 0.6, "context": 0.3, "sky": 0.1}),
    "blue_hour": (0.38, {"subject": 0.6, "context": 0.0, "sky": 0.4}),
    "interior": (0.42, {"subject": 1.0, "context": 0.0, "sky": 0.0}),
}

# A suggested fix per failing gate, for the report.
FIXES = {
    "mean_luma": "re-expose: the frame's mean luma is out of its band",
    "p5": "no dark anchor: check the roof albedo (context_roof_albedo) and the haze",
    "range": "flat tones: check the light's direction on the facade and the haze",
    "clip_high": "highlights clip: lower the exposure or the sun strength",
    "subject_clip_high": "the building clips: lower the exposure",
    "clip_low": "shadows crush: raise the exposure",
    "colourfulness": "washed out: check the haze, the white balance and the exposure",
    "pale": "pale and grey: check the roof albedo, the haze and the exposure",
    "glass_spread": "the glass is flat: use a glass_preset",
    "glass_ratio": "the glass is brighter than the walls: use a glass_preset",
    "glass_structure": "no rooms read through the glass: use a glass_preset, room_brightness",
}


# Where a profile's realism gates read their tones: the aerial gates, calibrated on obliques
# looking down with no sky, read the frame less its sky (image_metrics' "ground", when the
# render has its mask); the others the whole frame. A gate whose group is missing reads the
# frame's.
SOURCES = {"aerial_oblique": "ground"}
GROUND_GATES = ("mean_luma", "p5", "range", "colourfulness", "pale")


def infer_profile(options, sun_position=None):
    """The gate profile a render's options imply: interior for interior views, blue hour with
    the sun 2 degrees or more below the horizon, aerial for an explicit camera 25 m or more
    over the terrain looking down, overcast for an overcast sky, daylight street otherwise."""
    if options.get("view") == "interior":
        return "interior"
    if sun_position and sun_position["elevation_deg"] <= -2:
        return "blue_hour"
    location, target = options.get("camera_location_m"), options.get("camera_target_m")
    if location and target:
        ground = options.get("terrain_elevation_m") or 0
        if location[2] - ground >= 25 and target[2] < location[2]:
            return "aerial_oblique"
    if options.get("sky") == "overcast":
        return "overcast"
    return "daylight_street"


def evaluate(metrics, profile):
    """Check metrics (blender_worker.image_metrics) against a profile's bands: each gate with
    its value, band and result; the failing gates with a suggested fix; the gates that could
    not be measured (no mask, too few windows in view)."""
    if profile not in PROFILES:
        raise ValueError(f"Unknown gate profile {profile!r}; one of {', '.join(PROFILES)}")
    gates, missing = [], []
    calibrated = set((CALIBRATION.get(profile) or {}).get("gates", ()))
    source = SOURCES.get(profile)
    for name, (low, high) in PROFILES[profile].items():
        group, key = METRICS[name]
        if source and name in GROUND_GATES and metrics.get(source):
            group = source
        value = (metrics.get(group) or {}).get(key)
        if value is None:
            missing.append(name)
            continue
        passed = (low is None or value >= low) and (high is None or value <= high)
        gates.append({"gate": name, "value": value, "min": low, "max": high, "passed": passed,
                      "from": group,
                      "calibrated": name in calibrated})  # fmt: skip
    failed = [g["gate"] for g in gates if not g["passed"]]
    return {
        "profile": profile,
        "bands": BANDS_VERSION,
        # Whether the profile's realism gates are calibrated on photographs (each gate says
        # whether it is).
        "calibrated": bool(calibrated),
        "passed": not failed,
        "failed": failed,
        "fixes": {name: FIXES[name] for name in failed},
        "not_measured": missing,
        "gates": gates,
    }


def report(metrics, profile, source):
    """The render report's look_gates: the measured metrics and their evaluation, in report
    mode (nothing blocks). `source` says where the profile came from: "user" or "inferred"."""
    if not metrics or "error" in metrics:
        return {"mode": "report", "error": (metrics or {}).get("error", "no metrics")}
    return {
        "mode": "report",
        "profile_source": source,
        **evaluate(metrics, profile),
        "metrics": metrics,
    }


def recheck(workspace, project_id, render_id, profile=None):
    """A published render's look gates again, from the metrics in its report: against
    `profile`, or the profile it was checked against (inferred from its options if it has
    none), e.g. after the bands change or to see a render in another profile's light."""
    import json

    from tetragon.storage import contained, safe_id

    safe_id("r" + render_id)  # render IDs start with a timestamp
    renders = workspace.project_dir(project_id) / "renders"
    path = contained(renders, renders / render_id / "report.json")
    if not path.is_file():
        raise ValueError(f"No render {render_id} in project {project_id}")
    stored = json.loads(path.read_text())
    metrics = (stored.get("look_gates") or {}).get("metrics")
    if not metrics:
        raise ValueError("The render has no look metrics: rendered with gates 'off' or before them")
    source = "user"
    if profile is None:
        profile = stored["look_gates"].get("profile") or infer_profile(
            stored.get("options", {}), stored.get("sun_position")
        )
        source = stored["look_gates"].get("profile_source", "inferred")
    return {"render_id": render_id, **report(metrics, profile, source)}
