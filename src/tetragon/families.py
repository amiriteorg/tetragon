"""Reusable, editable family presets. Dimensions are explicit; no code is evaluated."""

import math
import warnings
from copy import deepcopy

PRESETS = {
    "danish-casement": {
        "kind": "window",
        "width_mm": 1188,
        "height_mm": 1488,
        "depth_mm": 115,
        "frame_mm": 62,
        "mullion_mm": 45,
        "columns": 2,
        "rows": 2,
        "glass_mm": 24,
        "sill_projection_mm": 50,
        "material": "Painted timber / insulated glass",
    },
    "dannebrog": {
        "kind": "window",
        "width_mm": 1188,
        "height_mm": 1688,
        "depth_mm": 115,
        "frame_mm": 62,
        "mullion_mm": 55,
        "columns": 2,
        "rows": 2,
        "glass_mm": 24,
        "material": "Painted timber / insulated glass",
    },
    "panel-door": {
        "kind": "door",
        "width_mm": 990,
        "height_mm": 2090,
        "depth_mm": 120,
        "frame_mm": 55,
        "leaf_mm": 45,
        "panels": 3,
        "panel_recess_mm": 8,
        "material": "Painted timber",
    },
    "brick-cavity-wall": {
        "kind": "wall",
        "thickness_mm": 408,
        "height_mm": 2800,
        "material": "Brick / insulation / block",
        "layers": [
            {"material": "Facing brick", "thickness_mm": 108},
            {"material": "Insulation", "thickness_mm": 200},
            {"material": "Blockwork", "thickness_mm": 100},
        ],
    },
    "masonry-cornice": {
        "kind": "cornice",
        "material": "Rendered masonry",
        "profile": [
            [0, 0],
            [60, 0],
            [60, 35],
            [100, 35],
            [100, 70],
            [140, 70],
            [140, 110],
            [180, 110],
            [180, 150],
            [0, 150],
        ],
    },
    "half-round-gutter": {"kind": "gutter", "material": "Zinc", "profile": []},
}

# A true hollow semicircular section, with a 2 mm wall, represented by a fine polygon.
PRESETS["half-round-gutter"]["profile"] = [
    [75 * math.cos(i * math.pi / 32), -75 * math.sin(i * math.pi / 32)] for i in range(33)
] + [[73 * math.cos(i * math.pi / 32), -73 * math.sin(i * math.pi / 32)] for i in range(32, -1, -1)]

# Thickness presets intentionally do not invent a wall's undocumented layer build-up.
for thickness in (360, 480, 600, 700):
    PRESETS[f"masonry-{thickness}"] = {
        "kind": "wall",
        "thickness_mm": thickness,
        "height_mm": 2800,
        "material": "Masonry — layer construction to verify",
        "layers": [],
    }


def product(manufacturer, series, urls, dimensions=None, note="", status="reference"):
    return {
        "manufacturer": manufacturer,
        "series": series,
        "status": status,
        "urls": urls,
        "published_dimensions": dimensions or {},
        "note": note,
    }


# Deprecated ids, kept for compatibility: old id -> generic id. A deprecated id builds exactly
# what it built before and warns; new presets and projects use the generic ids.
DEPRECATED_ALIASES = {}


PRESETS.update(
    {
        "idealcombi-futura-plus-window": {
            "kind": "window",
            "width_mm": 1188,
            "height_mm": 1488,
            "depth_mm": 150,
            "frame_mm": 38,
            "sash_mm": 15,
            "mullion_mm": 53,
            "columns": 1,
            "rows": 1,
            "glass_mm": 36,
            "recess_mm": 80,
            "material": "Timber / PUR / aluminium / insulated glass",
            "product": product(
                "IdealCombi",
                "Futura+",
                ["https://idealcombi.dk/vinduer-erhverv/produkter/futura-plus/"],
                {"combined_sightline_mm": 53},
                "Published 53 mm sightline. Frame/sash split, depth, glass and overall size are editable modeling assumptions; simplified sections.",
            ),
        },
        "idealcombi-frame-ic-balcony-door": {
            "kind": "door",
            "width_mm": 1490,
            "height_mm": 2190,
            "depth_mm": 150,
            "frame_mm": 55,
            "leaf_mm": 60,
            "leaf_frame_mm": 55,
            "leaves": 2,
            "door_type": "glazed",
            "glass_mm": 36,
            "bottom_panel_mm": 250,
            "recess_mm": 80,
            "material": "Timber / PUR / aluminium / insulated glass",
            "product": product(
                "IdealCombi",
                "Frame IC balcony door",
                ["https://idealcombi.dk/vinduer-erhverv/produkter/frame-ic/"],
                note="Product/material reference. All modeled section and order dimensions require supplier confirmation.",
            ),
        },
        "unikfunkis-tap48-window": {
            "kind": "window",
            "width_mm": 1188,
            "height_mm": 1688,
            "depth_mm": 128,
            "frame_mm": 42,
            "sash_mm": 22,
            "mullion_mm": 64,
            "columns": 2,
            "rows": 2,
            "row_ratios": [0.65, 0.35],
            "glass_mm": 36,
            "recess_mm": 80,
            "material": "Timber / aluminium / insulated glass",
            "product": product(
                "UnikFunkis",
                "TAP48 Dannebrog layout",
                [
                    "https://unikfunkis.dk/materialer-til-vinduer/tap-48-model/",
                    "https://unikfunkis.dk/snittegninger/vinduer-trae-alu-tap-48/",
                ],
                {
                    "available_frame_depth_1_mm": 128,
                    "available_frame_depth_2_mm": 140,
                    "available_frame_depth_3_mm": 170,
                },
                "Uses the published 128 mm depth option. Sightlines, glazing and order size are assumptions; Dannebrog row split is a design choice.",
            ),
        },
        "unikfunkis-tap48-balcony-door": {
            "kind": "door",
            "width_mm": 1490,
            "height_mm": 2190,
            "depth_mm": 128,
            "frame_mm": 55,
            "leaf_mm": 60,
            "leaf_frame_mm": 55,
            "leaves": 2,
            "door_type": "glazed",
            "glass_mm": 36,
            "bottom_panel_mm": 200,
            "recess_mm": 80,
            "material": "Timber / aluminium / insulated glass",
            "product": product(
                "UnikFunkis",
                "TAP48 terrace door",
                ["https://unikfunkis.dk/snittegninger/terrassedoere-trae-alu-tap-48/"],
                note="Simplified terrace-door concept linked to current manufacturer sections. Confirm exact selected section and order dimensions.",
            ),
        },
        "vrogum-timber-window-concept": {
            "kind": "window",
            "width_mm": 1188,
            "height_mm": 1688,
            "depth_mm": 115,
            "frame_mm": 42,
            "sash_mm": 22,
            "mullion_mm": 60,
            "columns": 2,
            "rows": 2,
            "row_ratios": [0.65, 0.35],
            "glass_mm": 24,
            "recess_mm": 80,
            "material": "Painted timber / insulated glass",
            "product": product(
                "Vrögum",
                "Timber window concept",
                ["https://www.vrogum.dk/"],
                note="Manufacturer site returned HTTP 403 during research. No Vrögum profile dimensions verified; all dimensions are concept parameters.",
                status="concept",
            ),
        },
        "vrogum-balcony-door-concept": {
            "kind": "door",
            "width_mm": 1490,
            "height_mm": 2190,
            "depth_mm": 115,
            "frame_mm": 55,
            "leaf_mm": 55,
            "leaf_frame_mm": 60,
            "leaves": 2,
            "door_type": "glazed",
            "glass_mm": 24,
            "bottom_panel_mm": 300,
            "recess_mm": 80,
            "material": "Painted timber / insulated glass",
            "product": product(
                "Vrögum",
                "Glazed balcony door concept",
                ["https://www.vrogum.dk/"],
                note="No factory section was retrieved; these are editable concept dimensions.",
                status="concept",
            ),
        },
    }
)

# Danish steel balconies after a balcony maker's published construction, with the assumptions each
# preset adds (product note). The railing styles are named after Copenhagen districts.
STEEL_BALCONY_RAILINGS = {
    "frederiksberg": ("Ø12 mm balusters and two 50 × 10 mm flats", {"baluster_diameter_mm": 12}),
    "norrebro": ("30 × 6 mm balusters and one 60 × 15 mm flat", {"top_rail_width_mm": 60}),
    "vesterbro": ("30 × 6 mm balusters and two 50 × 10 mm flats", {"baluster_width_mm": 30}),
    "osterbro": ("30 × 6 mm balusters", {"baluster_width_mm": 30}),
}


def steel_balcony_product(style, railing, dimensions, manufacturer, maker, urls):
    layout = (
        f"The balusters stand on the frame under the top flat, with no posts, as in {maker} "
        "Nørrebro render"
        if style == "norrebro"
        else "No horizontal profile is published: the balusters stand on the frame and a 40 × 10 "
        "flat (assumed) ties their tops under the håndliste"
        if style == "osterbro"
        else "The balusters run between the lower and upper flat; square posts at the corners and "
        f"at most every 1200 mm carry the håndliste over an 80 mm gap, as in {maker} renders "
        "and photos. Post size 25 mm (about twice the baluster in the photos), the lower flat "
        "25 mm above the deck and the gap are assumptions"
    )
    return product(
        manufacturer,
        style.title(),
        urls,
        dimensions,
        "Inspired geometry, not an official supplier fabrication model. Published: hot-dip "
        f"galvanised steel; a railing of {railing}; a 16 cm UPE frame with the hardwood deck recessed in "
        "it and the innermost board fitted to the masonry; an optional hardwood håndliste; "
        "a light 3 mm iBOND underside falling to the front; a frosted-glass indbliksværn "
        "1800 mm × the depth on the balcony's end; and six fixing methods, including long "
        f"and short tension rods. {layout}. Assumed: platform size, deck thickness, 1100 mm "
        "railing, 89 mm maximum gap, a 70 × 45 cumaru håndliste with 8 mm rounded edges, "
        "the 1% underside fall, Ø20 rods to 60 × 200 × 15 mm wall plates (pins 2400 mm "
        "above the deck), lugs, and the screen's 10 mm glass, clamps and 10 mm clearances. "
        "Anchorage, rod sizes and loads are not designed.",
    )


legacy_products = {}
for style, (railing, published) in STEEL_BALCONY_RAILINGS.items():
    continuous = style in ("norrebro", "osterbro")
    dimensions = {
        "frame_height_mm": 160,
        "soffit_mm": 3,
        "screen_glass_height_mm": 1800,
        **published,
    }
    if style == "norrebro":
        dimensions["top_rail_height_mm"] = 15
    elif style == "frederiksberg":
        dimensions.update(flat_width_mm=50, flat_height_mm=10)
    else:
        dimensions["baluster_thickness_mm"] = 6
        if style == "vesterbro":
            dimensions.update(flat_width_mm=50, flat_height_mm=10)
    PRESETS[f"danish-steel-balcony-{style}"] = {
        "kind": "balcony",
        "width_mm": 3000,
        "projection_mm": 1500,
        "railing_style": style,
        "soffit_mm": 3,
        "soffit_fall_percent": 1,
        "continuous_railing": continuous,
        "frame_profile": "upe160",
        "max_clear_gap_mm": 89,
        "handrail_width_mm": 70,
        "handrail_height_mm": 45,
        "handrail_radius_mm": 8,
        **({} if continuous else {"post_mm": 25, "bottom_rail_mm": 25, "handrail_gap_mm": 80}),
        "material": "Hot-dip galvanized steel",
        "deck_material": "Cumaru hardwood",
        "product": steel_balcony_product(
            style, railing, dimensions, "Danish steel balcony", "the maker's", []
        ),
    }
# A concrete balcony: one 160 mm slab, its top the deck, and the Nørrebro railing standing on
# it in black steel. Neither a published product nor designed: the record says what is assumed.
PRESETS["danish-concrete-balcony-norrebro"] = {
    "kind": "balcony",
    "width_mm": 3000,
    "projection_mm": 1500,
    "construction": "concrete",
    "frame_height_mm": 160,
    "deck_material": "Reinforced concrete slab",
    "railing_style": "norrebro",
    "continuous_railing": True,
    "max_clear_gap_mm": 89,
    "mounting": "cantilever",
    "material": "Black powder-coated steel",
    "product": product(
        "Danish concrete balcony",
        "Nørrebro",
        [],
        {
            "frame_height_mm": 160,
            "baluster_width_mm": 30,
            "baluster_thickness_mm": 6,
            "top_rail_width_mm": 60,
            "top_rail_height_mm": 15,
        },
        "Inspired geometry, not a supplier fabrication model. A 160 mm concrete slab, its top "
        "the deck, cantilevered from the facade; a Nørrebro railing of 30 × 6 mm flat balusters "
        "under one 60 × 15 mm flat, no posts, standing on the slab in black powder-coated steel. "
        "Assumed: the slab's concrete, reinforcement, drip, fall and finish, the railing's fixing "
        "to the slab, 1100 mm railing height and 89 mm maximum gap. The slab, its anchorage and "
        "loads are not designed.",
        status="concept",
    ),
}
# The same concrete slab with the Frederiksberg railing as it is built on Copenhagen streets:
# round balusters between a top rail, a second flat under it and a lower flat, posts only at
# the corners.
PRESETS["danish-concrete-balcony-frederiksberg"] = {
    **PRESETS["danish-concrete-balcony-norrebro"],
    "railing_style": "frederiksberg",
    "continuous_railing": False,
    "upper_flat_mm": 100,
    "corner_posts_only": True,
    "product": product(
        "Danish concrete balcony",
        "Frederiksberg",
        [],
        {
            "frame_height_mm": 160,
            "baluster_diameter_mm": 12,
            "flat_width_mm": 50,
            "flat_height_mm": 10,
            "post_mm": 40,
        },
        "Inspired geometry, not a supplier fabrication model. A 160 mm concrete slab, its top "
        "the deck, cantilevered from the facade; a Frederiksberg railing of Ø12 mm round "
        "balusters between a 50 × 10 mm top rail, a second flat 100 mm under it and a lower "
        "flat, 40 mm posts at the corners only, in black powder-coated steel. Assumed: the "
        "slab's concrete, reinforcement, drip, fall and finish, the railing's fixing to the "
        "slab, 1100 mm railing height and 89 mm maximum gap. The slab, its anchorage and loads "
        "are not designed.",
        status="concept",
    ),
}
# A deprecated id builds the same balcony with the record it always carried.
DEPRECATED = {
    old: {**PRESETS[new], "product": legacy_products[new]}
    for old, new in DEPRECATED_ALIASES.items()
}

# Generic Danish concepts: intentionally no manufacturer or performance claims.
# Main posts/transoms and sash frames are distinct from applied sprosser.
_window = {
    "kind": "window",
    "width_mm": 1188,
    "height_mm": 1688,
    "depth_mm": 115,
    "frame_mm": 55,
    "sash_mm": 25,
    "mullion_mm": 50,
    "glass_mm": 24,
    "columns": 2,
    "rows": 1,
    "sill_projection_mm": 0,
    "material": "Painted timber / insulated glass",
    "evidence": {
        "status": "design",
        "note": "Generic editable concept; confirm dimensions and construction against the building and supplier.",
    },
}
_door = {
    "kind": "door",
    "width_mm": 1600,
    "height_mm": 2400,
    "depth_mm": 115,
    "frame_mm": 55,
    "leaf_mm": 60,
    "leaves": 2,
    "meeting_gap_mm": 3,
    "swing": "out",
    "material": "Painted timber",
    "evidence": deepcopy(_window["evidence"]),
}
PRESETS.update(
    {
        "dk-one-fag-small-pane": {
            **deepcopy(_window),
            "width_mm": 788,
            "columns": 1,
            "glazing_bars": {"vertical": [0.5], "horizontal": [1 / 3, 2 / 3]},
        },
        "dk-two-fag-small-pane": {
            **deepcopy(_window),
            "glazing_bars": {"horizontal": [1 / 3, 2 / 3]},
        },
        "dk-three-fag-asymmetric": {
            **deepcopy(_window),
            "width_mm": 2088,
            "columns": 3,
            "column_ratios": [1, 2, 1],
        },
        "dk-dannebrog-lower-sprosser": {
            **deepcopy(_window),
            "rows": 2,
            "row_ratios": [2, 1],
            "pane_overrides": [
                {"column": c, "row": 0, "glazing_bars": {"horizontal": [0.5]}} for c in (0, 1)
            ],
        },
        "dk-unequal-glazed-door": {
            **deepcopy(_door),
            "door_type": "glazed",
            "leaf_ratios": [2, 1],
            "leaf_frame_mm": 55,
            "glass_mm": 24,
            "bottom_panel_mm": 200,
            "transom_height_mm": 380,
            "glazing_bars": {"horizontal": [0.5]},
        },
        "dk-double-panel-door": {**deepcopy(_door), "door_type": "panel", "panels": 3},
        # A Copenhagen brick facade window: two casements under top lights, a segmental stik one
        # brick on end over the head, running a half brick past each jamb, on a rulleskifte sill.
        "dk-two-fag-stik": {
            **deepcopy(_window),
            "rows": 2,
            "row_ratios": [2, 1],
            "head_arch": {
                "rise_mm": 120,
                "height_mm": 228,
                "extension_mm": 110,
                "material": "Brick head arch (stik), one brick on end",
            },
            "external_sill": {
                "projection_mm": 50,
                "thickness_mm": 108,
                "slope_deg": 15,
                "side_overhang_mm": 0,
                "material": "Brick on edge sill (rulleskifte)",
            },
        },
        "dk-unequal-panel-door": {
            **deepcopy(_door),
            "door_type": "panel",
            "panels": 3,
            "leaf_ratios": [2, 1],
        },
    }
)

for family in PRESETS.values():
    if family["kind"] == "door" and family.get("door_type") == "glazed":
        family["swing"] = "out"


def catalog() -> dict:
    return deepcopy(PRESETS)


def builtin(family_id: str) -> bool:
    """A built-in preset id, current or deprecated."""
    return family_id in PRESETS or family_id in DEPRECATED


def instantiate(family_id: str, **instance) -> dict:
    """An element of a preset. A deprecated id (DEPRECATED_ALIASES) builds exactly the element it
    built before, its id and product record included, and warns; catalog() lists only current ids."""
    if family_id in DEPRECATED:
        warnings.warn(
            f"Family {family_id} is deprecated; use {DEPRECATED_ALIASES[family_id]}",
            DeprecationWarning,
            stacklevel=2,
        )
        preset = DEPRECATED[family_id]
    elif family_id in PRESETS:
        preset = PRESETS[family_id]
    else:
        raise ValueError(f"Unknown family: {family_id}")
    return {**deepcopy(preset), **instance, "family": family_id}
