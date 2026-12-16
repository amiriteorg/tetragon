"""Balcony product detail: presets, layout and checks that need no FreeCAD."""

import pytest

from tetragon import studio
from tetragon.balcony_documentation import detail_views, fixing_conflicts, product_notes
from tetragon.families import instantiate
from tetragon.library import family_schema
from tetragon.models import Balcony, Project
from tetragon.render_mesh import (
    balcony_fixings,
    coated_metal,
    material_role,
    own_colour,
    railing_members,
    screen_panels,
)


def preset(style, **overrides):
    return Balcony.model_validate(
        instantiate(f"danish-steel-balcony-{style}", id="b", storey="g", **overrides)
    )


@pytest.mark.parametrize(
    "style, baluster, flats",
    [
        ("frederiksberg", ("round", 12, 12), [(50, 10), (50, 10)]),
        ("norrebro", ("flat", 30, 6), [(60, 15)]),
        ("vesterbro", ("flat", 30, 6), [(50, 10), (50, 10)]),
        ("osterbro", ("flat", 30, 6), [(40, 10)]),
    ],
)
def test_presets_build_each_published_railing_with_gaps_under_89_mm(style, baluster, flats):
    balcony = preset(style)
    members = railing_members(balcony.model_dump())
    assert members["baluster"] == baluster
    assert [members["top"]] + ([members["bottom"]] if members["bottom"] else []) == flats
    # Fixings are opt-in: the user does not want tension rods by default (2026-11-19).
    assert (balcony.frame_profile, balcony.mounting) == ("upe160", "none")
    assert balcony.max_clear_gap_mm <= 89
    assert (balcony.handrail_width_mm, balcony.handrail_height_mm) == (70, 45)
    assert balcony.handrail_radius_mm > 0
    if style in ("frederiksberg", "vesterbro"):
        # Posts carry the håndliste over the gap; the lower flat stands just above the deck.
        assert members["post"] == 25
        assert 0 < balcony.handrail_gap_mm <= 89 and members["bottom_z"] <= 89
    else:
        # Balusters on the frame, the håndliste seated on the top flat, no posts.
        assert balcony.continuous_railing and members["post"] == 0
        assert balcony.handrail_gap_mm == 0 and members["bottom_z"] == 0
    note = balcony.product.note
    assert "Published" in note and "Assumed" in note and "not designed" in note


def test_product_fields_default_to_the_simplified_balcony():
    balcony = Balcony(id="b", storey="g")
    assert (
        balcony.frame_profile,
        balcony.mounting,
        balcony.screen_side,
        balcony.bottom_rail_mm,
        balcony.handrail_radius_mm,
        balcony.tension_rod_rise_mm,
    ) == ("channel", "none", "none", 80, 0, 0)
    spec = balcony.model_dump()
    assert balcony_fixings(spec) == [] and screen_panels(spec) == []
    assert product_notes(spec) == []
    assert (railing_members(spec)["bottom_z"], railing_members(spec)["post"]) == (80, 40)


@pytest.mark.parametrize(
    "fields, match",
    [
        (dict(frame_profile="upe160", frame_height_mm=200), "UPE 160"),
        (dict(handrail_radius_mm=8), "handrail radius"),
        (dict(handrail_width_mm=30, handrail_radius_mm=15), "handrail radius"),
        (dict(tension_rod_rise_mm=2000), "tension-rod rise"),
        (dict(mounting="long_tension_rod", tension_rod_rise_mm=300), "at least 500"),
        (dict(screen_side="left", left_splay_mm=300), "unsplayed"),
        (dict(screen_side="right", right_railing=False), "side with railing"),
        (dict(screen_side="left", mounting="short_tension_rod"), "above the privacy screen"),
        (
            dict(screen_side="both", mounting="long_tension_rod", screen_height_mm=2300),
            "above the privacy screen",
        ),
        (dict(continuous_railing=True, railing_style="vesterbro"), "Continuous"),
    ],
)
def test_product_fields_are_checked(fields, match):
    with pytest.raises(ValueError, match=match):
        Balcony(id="b", storey="g", **fields)


def concrete(**overrides):
    return Balcony.model_validate(
        instantiate("danish-concrete-balcony-norrebro", id="b", storey="g", **overrides)
    )


def test_concrete_preset_is_a_160_mm_slab_under_a_black_norrebro_railing():
    balcony = concrete(width_mm=2800, projection_mm=800)
    spec = balcony.model_dump()
    assert (balcony.construction, balcony.frame_height_mm, balcony.mounting) == (
        "concrete",
        160,
        "cantilever",
    )
    members = railing_members(spec)
    # 30 × 6 flat balusters standing on the slab under one 60 × 15 flat, no posts.
    assert (members["baluster"], members["top"], members["bottom"]) == (
        ("flat", 30, 6),
        (60, 15),
        None,
    )
    assert (members["post"], members["bottom_z"]) == (0, 0)
    assert "black" in balcony.material.lower() and "concrete" in balcony.deck_material.lower()
    # The slab first, then only steel: no boards, handrail or soffit.
    assert [material_role(spec, i, 40) for i in range(40)] == ["concrete"] + ["metal"] * 39
    assert product_notes(spec) == [
        "Værnopbygning: 30 × 6 balustre, ét 60 × 15 fladjern, ingen stolper",
        "Værn: Black powder-coated steel, stående på pladen",
        "Ophæng: indspænding i murværk (skjult)",
    ]
    assert balcony.product.status == "concept" and "not designed" in balcony.product.note


def test_a_balcony_display_colour_paints_its_railing_not_its_concrete_slab():
    spec = concrete(display_color="#1d1f21").model_dump()
    assert own_colour(spec, "concrete") and not own_colour(spec, "metal")
    assert not own_colour({"kind": "slab"}, "concrete")  # a floor slab keeps its colour rule
    assert all(own_colour(spec, r) for r in ("glass", "frosted", "deck", "soffit"))


def test_painted_steel_is_coated_and_galvanised_steel_is_not():
    """A railing whose material names a paint coat (powder-coated, lacquered, painted, also in
    Danish) stays painted when a render galvanises bare steel; galvanised steel, the slab and
    the deck do not count."""
    painted = concrete().model_dump()  # "Black powder-coated steel"
    assert coated_metal(painted, "metal") and not coated_metal(painted, "concrete")
    assert not coated_metal(preset("vesterbro").model_dump(), "metal")  # hot-dip galvanised
    for material in ("Lacquered steel RAL 9005", "Lakeret stål", "Painted steel", "Malet stål"):
        assert coated_metal({"kind": "balcony", "material": material}, "metal"), material
    assert not coated_metal({"kind": "balcony", "material": "Lacquered steel"}, "deck")


@pytest.mark.parametrize(
    "fields, match",
    [
        (dict(frame_profile="upe160"), "one slab"),
        (dict(soffit_mm=3), "one slab"),
        (dict(handrail_width_mm=70), "one slab"),
        (dict(deck_material="Cumaru hardwood"), "names its concrete"),
    ],
)
def test_a_concrete_balcony_rejects_steel_balcony_parts(fields, match):
    with pytest.raises(ValueError, match=match):
        concrete(**fields)


def test_steel_balconies_keep_their_construction_by_default():
    assert Balcony(id="b", storey="g").construction == "steel"
    assert preset("norrebro").construction == "steel"


@pytest.mark.parametrize("mounting, outer", [("none", 15), ("long_tension_rod", 50)])
def test_screen_stands_10_mm_outside_everything_on_its_side_for_the_full_depth(mounting, outer):
    # The outermost part on a side is the 70 mm håndliste centred 20 mm inside the frame's end
    # (15 mm out), or the Ø20 rod 40 mm out (50 mm).
    spec = preset("frederiksberg", mounting=mounting, screen_side="both").model_dump()
    w, p = spec["width_mm"], spec["projection_mm"]
    left, right = screen_panels(spec)
    assert left["glass"] == (-(outer + 20), -(outer + 10), 10, p, -160, 1800)
    assert right["glass"] == (w + outer + 10, w + outer + 20, 10, p, -160, 1800)
    for panel in (left, right):
        x0, x1 = panel["glass"][:2]
        frame, facade = panel["clamps"][:2], panel["clamps"][2:]
        # Frame clamps bridge the end face to the glass; facade clamps fill the 10 mm behind it.
        span = (x1, 0) if panel["side"] == "left" else (w, x0)
        assert all(c[:2] == span and c[4:] == (-100, -60) for c in frame)
        assert all(c[:4] == (x0, x1, 0, 10) for c in facade)
    assert screen_panels({**spec, "screen_side": "left"})[0]["side"] == "left"


@pytest.mark.parametrize("mounting, rise", [("long_tension_rod", 2400), ("short_tension_rod", 950)])
def test_tension_rods_run_from_the_front_corners_to_wall_plates(mounting, rise):
    spec = preset("vesterbro", mounting=mounting).model_dump()
    w, p, h = spec["width_mm"], spec["projection_mm"], spec["frame_height_mm"]
    fixings = balcony_fixings(spec)
    assert [f["side"] for f in fixings] == ["left", "right"]
    for f in fixings:
        x = -40 if f["side"] == "left" else w + 40
        a, b, diameter = f["rod"]
        assert diameter == 20 and a == (x, p - 50, -h + 45) and b == (x, 40, rise)
        x0, x1, y0, y1, z0, z1 = f["wall_plate"]
        assert (y0, y1) == (0, 15) and x0 <= x <= x1 and z0 < rise < z1  # on the facade
        assert f["wall_lug"][2] == y1 and f["wall_lug"][0] < x < f["wall_lug"][1]
        assert 0 in f["lug"][:2] or w in f["lug"][:2]  # welded to the frame's end face
    assert [f["side"] for f in balcony_fixings({**spec, "left_splay_mm": 300})] == ["right"]
    assert [f["side"] for f in balcony_fixings({**spec, "right_railing": False})] == ["left"]
    assert balcony_fixings({**spec, "mounting": "cantilever"}) == []
    brackets = balcony_fixings({**spec, "mounting": "bracket"})
    assert [f["side"] for f in brackets] == ["left", "right"] and "strut" in brackets[0]


def facade(window_offset, wall_end=8000, **balcony):
    return Project.model_validate(
        dict(
            id="p",
            name="P",
            storeys=[dict(id="g", name="G", elevation_mm=0, height_mm=3000)],
            elements=[
                dict(
                    id="wall",
                    kind="wall",
                    storey="g",
                    start=[0, 0],
                    end=[wall_end, 0],
                    height_mm=3000,
                    thickness_mm=480,
                ),
                instantiate(
                    "danish-casement",
                    id="win",
                    storey="g",
                    host="wall",
                    offset_mm=window_offset,
                    sill_mm=1300,
                ),
                instantiate(
                    "danish-steel-balcony-frederiksberg",
                    id="bal",
                    storey="g",
                    origin=[1000, 240],
                    base_mm=300,
                    **{"mounting": "long_tension_rod", **balcony},
                ),
            ],
        )
    )


def test_rod_wall_plates_on_or_near_openings_or_off_the_wall_are_reported():
    # Right-hand plate: x 4010-4070, 2570-2770 above the ground; the window spans 1300-2788.
    clash = facade(3700)
    assert fixing_conflicts(clash.model_dump(mode="json")) == [
        "bal: right tension-rod wall plate lies within 100 mm of win"
    ]
    assert "bal: right tension-rod wall plate lies within 100 mm of win" in clash.quality_notes()
    assert fixing_conflicts(facade(4160).model_dump(mode="json")) == [
        "bal: right tension-rod wall plate lies within 100 mm of win"
    ]
    assert fixing_conflicts(facade(4170).model_dump(mode="json")) == []  # 100 mm clear
    assert fixing_conflicts(facade(2000, wall_end=4040).model_dump(mode="json")) == [
        "bal: right tension-rod wall plate is not fully backed by a wall face"
    ]
    splayed = facade(5000, left_splay_mm=300).model_dump(mode="json")
    assert fixing_conflicts(splayed) == ["bal: no tension-rod at the splayed left end"]
    assert fixing_conflicts(facade(3700, mounting="cantilever").model_dump(mode="json")) == []


def test_detail_sheets_name_the_product_parts_fit_tall_fixings_and_look_past_a_screen():
    notes = product_notes(
        preset("frederiksberg", screen_side="right", mounting="long_tension_rod").model_dump()
    )
    assert notes == [
        "Værnopbygning: Ø12 balustre, to 50 × 10 fladjern, stolper 25 × 25",
        "Ophæng: lang trækstang Ø20, venstre og højre ende, vægplade ved 2400 mm over dæk (forudsat)",
        "Indbliksværn: 10 mm glas uden for værnet, højre side, fuld dybde, top 1800 mm over dæk",
    ]

    def views(**balcony):
        project = Project.model_validate(
            dict(
                id="p",
                name="P",
                storeys=[dict(id="g", name="G", elevation_mm=0, height_mm=3000)],
                elements=[
                    {**instantiate("danish-steel-balcony-norrebro", id="b", storey="g"), **balcony}
                ],
            )
        )
        return {v["id"].rsplit("_", 1)[1]: v for v in detail_views(project, "b")}

    plain = views(mounting="none")
    assert plain["soffit"]["scale"] == 10  # the legacy 1:10 when everything fits A3
    assert views(mounting="long_tension_rod")["soffit"]["scale"] == 20  # 2.4 m rods do not
    # The side view looks at the right end, unless only that end has a screen.
    assert views(screen_side="right")["side"]["direction"] == -plain["side"]["direction"]
    assert views(screen_side="left")["side"]["direction"] == plain["side"]["direction"]


def test_render_roles_make_screens_frosted_after_the_metal_and_before_the_soffit():
    spec = preset("frederiksberg", screen_side="both").model_dump()
    roles = [material_role(spec, i, 120) for i in range(120)]
    assert roles[-1] == "soffit" and roles[-3:-1] == ["frosted", "frosted"]
    assert roles[0] == "metal" and roles[1:16] == ["deck"] * 15  # 11 boards, fitted, 3 rails
    assert set(roles[16:-3]) == {"metal"}
    clear = {**spec, "screen_material": "Clear laminated glass", "soffit_mm": 0}
    assert [material_role(clear, i, 120) for i in (117, 118, 119)] == ["metal", "glass", "glass"]


def test_studio_previews_draw_rods_plates_and_screens_from_the_build_layout():
    spec = studio.with_defaults(
        family_schema("balcony")["fields"],
        instantiate(
            "danish-steel-balcony-frederiksberg", screen_side="left", mounting="long_tension_rod"
        ),
    )
    front = studio.balcony_front(spec)
    fixings = [s for s in front if s["role"] == "fixing"]
    assert len(fixings) == 4  # two wall plates and two rods
    rods = [s["points"] for s in fixings if s["type"] == "poly"]
    assert sorted(r[0][0] for r in rods) == [-40, 3040]
    assert [s["rect"] for s in front if s["role"] == "glass"] == [[-70, -160, 10, 1960]]
    plan = studio.balcony_plan(spec)
    assert len([s for s in plan if s["role"] == "fixing"]) == 4
    assert [s["rect"] for s in plan if s["role"] == "glass"] == [[-70, 10, 10, 1490]]


@pytest.mark.parametrize("style", ["norrebro", "frederiksberg"])
def test_steel_balcony_stair_has_plain_treads_steel_risers_and_the_balcony_railing(style):
    """User, 2026-11-19: "Make it look more like [the client's] stairs, which is simple wooden
    threads, and metal risers, and the same handrail as the balconies"."""
    import math

    from tetragon.render_mesh import railing_members
    from tetragon.stair_details import balcony_stair_parts

    evidence = {"status": "design"}
    legacy = balcony_stair_parts("s", "g", [0, 0, -900], evidence)
    assert balcony_stair_parts("s", "g", [0, 0, -900], evidence, tread_boards=2) == legacy
    balcony = preset(style).model_dump()
    parts = balcony_stair_parts(
        "s", "g", [0, 0, -900], evidence, tread_boards=1, railing_spec=balcony
    )
    by = {p["id"]: p for p in parts}
    # One plain timber board per step (5 treads for 6 risers), and the steel risers stay.
    treads = sorted(i for i in by if "_tread_" in i and "bearing" not in i)
    assert treads == [f"s_tread_{i}" for i in range(5)]
    assert all("timber" in by[i]["material"].lower() for i in treads)
    assert sum(i.startswith("s_riser_") for i in by) == 6
    members = railing_members(balcony)
    for side in ("left", "right"):
        # The balcony's timber håndliste and its top flat follow the pitch on each side.
        hand = by[f"s_{side}_handrail"]
        assert "wood" in hand["material"].lower() and len(hand["path"]) == 3
        xs = [p[0] for p in hand["profile"]]
        assert max(xs) - min(xs) == pytest.approx(balcony["handrail_width_mm"])
        top = by[f"s_{side}_top_flat"]
        xs, zs = [p[0] for p in top["profile"]], [p[1] for p in top["profile"]]
        assert (max(xs) - min(xs), max(zs) - min(zs)) == pytest.approx(members["top"])
        assert top["material"] == balcony["material"]
        # Balusters in the balcony's section; no clear gap between neighbouring members
        # (balusters and posts) wider than the balcony's own.
        shape, along, _ = members["baluster"]
        row = sorted(
            (p["path"][0][1], members["post"] if "_post_" in i else along)
            for i, p in by.items()
            if i.startswith((f"s_{side}_baluster_", f"s_{side}_post_"))
        )
        assert sum(1 for i in by if i.startswith(f"s_{side}_baluster_")) >= 2
        gaps = [b - a - (wa + wb) / 2 for (a, wa), (b, wb) in zip(row[:-1], row[1:], strict=True)]
        assert 0 < min(gaps) and max(gaps) <= balcony["max_clear_gap_mm"] + 1e-6
        posts = [i for i in by if i.startswith(f"s_{side}_post_")]
        assert bool(posts) == bool(members["post"])
        # The legacy railing parts are gone.
        assert f"s_{side}_lower_rail" not in by
    assert not math.isnan(sum(len(p["profile"]) for p in parts))


def test_wide_balcony_stair_gets_a_notched_centre_stringer():
    """Client request, 2026-11-21: a stair centred on a 3-fag door and flush with the balcony
    above is 2010 mm wide. Above 1800 mm a timber tread needs support between the side
    stringers: a centre stringer, notched under every tread, standing on its own foot plate.
    Stairs up to 1800 mm keep exactly their parts."""
    from tetragon.stair_details import balcony_stair_parts

    evidence = {"status": "design"}
    args = dict(tread_boards=1, open_risers=True, rise_mm=1130, going_mm=280)
    narrow = balcony_stair_parts("s", "g", [0, 0, -1130], evidence, width_mm=1800, **args)
    assert not any("centre" in p["id"] for p in narrow)
    wide = balcony_stair_parts("s", "g", [0, 0, -1130], evidence, width_mm=2010, **args)
    by = {p["id"]: p for p in wide}
    # The narrow stair's parts, at the wide stair's width, plus the centre stringer and foot.
    assert {p["id"] for p in wide} - {p["id"] for p in narrow} == {
        "s_centre_stringer",
        "s_centre_foot",
    }
    stringer = by["s_centre_stringer"]
    xs = [p[0] for p in stringer["path"]]
    assert sum(xs) / 2 == pytest.approx(2010 / 2) and abs(xs[1] - xs[0]) == pytest.approx(8)
    # Its top is a step under each tread: flush with the tread's underside, never inside it.
    rise = 1130 / 6
    corners = {(round(y, 6), round(z, 6)) for y, z in stringer["profile"]}
    for i in range(5):
        underside = round((i + 1) * rise - 30, 6)
        assert {(i * 280, underside), ((i + 1) * 280, underside)} <= corners
    assert max(z for _, z in stringer["profile"]) == pytest.approx(5 * rise - 30)
    assert by["s_centre_foot"]["profile"][2][1] == 8
    with pytest.raises(ValueError, match="supported design range"):
        balcony_stair_parts("s", "g", [0, 0, -1130], evidence, width_mm=2410, **args)


def test_open_steel_balcony_stair_has_only_timber_treads_on_its_side_stringers():
    """User, 2026-11-19, on the P07 render: "the stairs are only the wood threads, no support
    under". The client's stair is open: treads on bearers on the two side stringers, no risers."""
    from tetragon.stair_details import balcony_stair_parts

    evidence = {"status": "design"}
    closed = balcony_stair_parts("s", "g", [0, 0, -900], evidence, tread_boards=1)
    assert balcony_stair_parts("s", "g", [0, 0, -900], evidence, open_risers=False) == (
        balcony_stair_parts("s", "g", [0, 0, -900], evidence)
    )
    parts = balcony_stair_parts("s", "g", [0, 0, -900], evidence, tread_boards=1, open_risers=True)
    ids = {p["id"] for p in parts}
    assert not any(i.startswith("s_riser_") for i in ids)
    assert ids == {p["id"] for p in closed} - {
        i for i in ids | {p["id"] for p in closed} if i.startswith("s_riser_")
    }
    # Every tread still bears on a bearer at each stringer.
    treads = sorted(i for i in ids if i.startswith("s_tread_"))
    assert len(treads) == 5
    for i in range(5):
        assert {f"s_left_tread_bearing_{i}", f"s_right_tread_bearing_{i}"} <= ids
    assert {"s_left_stringer", "s_right_stringer"} <= ids


def test_a_concrete_balcony_takes_a_slab_colour_and_a_steel_one_does_not():
    assert concrete(slab_color="#6b6e6f").slab_color == "#6b6e6f"
    assert "slab_color" not in concrete().model_dump()
    with pytest.raises(ValueError, match="concrete balcony's slab"):
        preset("vesterbro", slab_color="#6b6e6f")


def test_the_frederiksberg_street_detail_is_opt_in_and_checked():
    """upper_flat_mm and corner_posts_only: left out at their defaults; the second flat only on
    a Frederiksberg railing (at most 400 mm under the top rail), corner posts only where there
    are posts."""
    import pytest

    from tetragon.models import Balcony

    base = dict(id="b", storey="g", width_mm=2610, projection_mm=900, railing_style="frederiksberg")
    dumped = Balcony(**base).model_dump(mode="json")
    assert "upper_flat_mm" not in dumped and "corner_posts_only" not in dumped
    detail = Balcony(**base, upper_flat_mm=100, corner_posts_only=True)
    assert detail.model_dump(mode="json")["upper_flat_mm"] == 100
    for extra, message in [
        (dict(railing_style="vesterbro", upper_flat_mm=100), "Frederiksberg railing"),
        (dict(railing_style="norrebro", continuous_railing=True, corner_posts_only=True),
         "no posts"),
    ]:  # fmt: skip
        with pytest.raises(ValueError, match=message):
            Balcony(**{**base, **extra})


def test_the_concrete_frederiksberg_family_is_the_street_railing():
    from tetragon.families import instantiate
    from tetragon.models import Balcony

    spec = Balcony.model_validate(
        instantiate(
            "danish-concrete-balcony-frederiksberg",
            id="b",
            storey="g",
            width_mm=2610,
            projection_mm=900,
        )  # fmt: skip
    )
    assert (spec.construction, spec.railing_style, spec.continuous_railing) == (
        "concrete", "frederiksberg", False)  # fmt: skip
    assert (spec.upper_flat_mm, spec.corner_posts_only) == (100, True)
    assert spec.product.series == "Frederiksberg"
