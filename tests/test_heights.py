import io
import math
import statistics

import httpx
import pytest
from PIL import Image

from tetragon.config import Settings
from tetragon.heights import (
    HeightGrid,
    building_heights,
    min_area_rectangle,
    open_ring,
    party_edges,
    profile,
    short_axis,
    snapped_bbox,
    suggested_storey_height_mm,
)
from tetragon.providers import DanishData, ProviderError

KEY = "fixture-secret-not-real"
# A 10 x 20 m terraced house: eaves along x = 700015 and 700025, gables (party walls) on y.
HOUSE = [(700015, 6170000), (700015, 6170020), (700025, 6170020), (700025, 6170000)]
SOUTH = [(700015, 6169990), (700015, 6170000), (700025, 6170000), (700025, 6169990)]
NORTH = [(700015, 6170020), (700015, 6170030), (700025, 6170030), (700025, 6170020)]
GROUND, EAVE, PITCH = 5.0, 9.0, 40.0


def gable(x, y, rows=(HOUSE, SOUTH, NORTH)):
    """Surface: a 40° gable over the terrace, the eave 9 m above flat ground at 5 m."""
    if 700015 < x < 700025 and 6169990 < y < 6170030:
        return GROUND + EAVE + math.tan(math.radians(PITCH)) * min(x - 700015, 700025 - x)
    return GROUND


def grid(f, bbox, res=0.4):
    west, south, east, north = bbox
    width, height = round((east - west) / res), round((north - south) / res)
    values = []
    for row in range(height):
        for col in range(width):
            values.append(f(west + (col + 0.5) * res, north - (row + 0.5) * res))
    return HeightGrid(west, north, res, width, height, tuple(values))


def tiff(values, width, height, mode="F"):
    image = Image.new(mode, (width, height))
    image.putdata(values)
    stream = io.BytesIO()
    image.save(stream, "TIFF")
    return stream.getvalue()


BOX = (700011.2, 6169996.0, 700028.8, 6170024.0)


def test_geotiff_round_trip_marks_no_data_and_finds_cells():
    data = tiff([1.5, -9999.0, float("nan"), 2.5, 3.5, 600.0], 3, 2)
    g = HeightGrid.from_geotiff(data, 700000.0, 6170000.8, 0.4)
    assert (g.width, g.height) == (3, 2)
    assert g.values == (1.5, None, None, 2.5, 3.5, None)
    assert g.at(700000.1, 6170000.7) == 1.5
    assert g.at(700000.1, 6170000.1) == 2.5
    assert g.at(700000.5, 6170000.1) == 3.5
    assert g.at(699999.9, 6170000.5) is None and g.at(700000.1, 6170001.0) is None
    assert [round(z, 1) for _, _, z in g.cells()] == [1.5, 2.5, 3.5]
    with pytest.raises(ValueError, match="float32"):
        HeightGrid.from_geotiff(tiff([1, 2], 2, 1, mode="L"), 0, 0, 0.4)
    with pytest.raises(ValueError, match="GeoTIFF"):
        HeightGrid.from_geotiff(b"\x89PNG\r\n\x1a\n", 0, 0, 0.4)


def test_snapped_bbox_grows_to_whole_cells():
    assert snapped_bbox((700000.1, 6170000.3, 700010.05, 6170010.0), 0.4) == (
        700000.0, 6170000.0, 700010.4, 6170010.0,
    )  # fmt: skip
    assert snapped_bbox((700000.0, 6170000.0, 700004.0, 6170004.0), 0.4) == (
        700000.0, 6170000.0, 700004.0, 6170004.0,
    )  # fmt: skip


def test_gable_roof_gives_ground_eave_ridge_and_pitch():
    h = building_heights(HOUSE, grid(gable, BOX), grid(lambda x, y: GROUND, BOX))
    assert h["ground_z"] == GROUND and h["ground_range_z"] == [GROUND, GROUND]
    assert h["roof_form"] == "pitched" and h["warnings"] == []
    assert h["pitch_deg"] == pytest.approx(PITCH, abs=1.0)
    assert h["eave_height_m"] == pytest.approx(EAVE, abs=0.15)
    ridge = EAVE + 5 * math.tan(math.radians(PITCH))
    assert h["ridge_height_m"] == pytest.approx(ridge, abs=0.4)
    assert h["roof_top_height_m"] == pytest.approx(ridge, abs=0.2)
    assert h["roof_share"] == 1.0 and h["party_edges"] == []


def test_party_walls_are_the_edges_shared_with_neighbours():
    closed = [*HOUSE, HOUSE[0]]
    assert open_ring(closed) == [(float(x), float(y)) for x, y in HOUSE]
    assert party_edges(closed, [SOUTH, NORTH]) == [1, 3]
    assert party_edges(HOUSE, [[(700040, 6170000), (700050, 6170000), (700050, 6170010)]]) == []
    # A neighbour that only touches a corner shares no wall.
    corner = [(700025, 6170020), (700035, 6170020), (700035, 6170030), (700025, 6170030)]
    assert party_edges(HOUSE, [corner]) == []
    h = building_heights(
        closed, grid(gable, BOX), grid(lambda x, y: GROUND, BOX), neighbours=[SOUTH, NORTH]
    )
    assert h["party_edges"] == [1, 3]
    assert h["pitch_deg"] == pytest.approx(PITCH, abs=1.0)
    assert h["eave_height_m"] == pytest.approx(EAVE, abs=0.15)


def test_flat_and_missing_roofs():
    flat = building_heights(
        HOUSE,
        grid(lambda x, y: GROUND + 12 if gable(x, y) > GROUND else GROUND, BOX),
        grid(lambda x, y: GROUND, BOX),
    )
    assert flat["roof_form"] == "flat" and flat["pitch_deg"] == 0.0
    assert flat["eave_height_m"] == flat["ridge_height_m"] == 12.0
    bare = building_heights(HOUSE, grid(lambda x, y: GROUND, BOX), grid(lambda x, y: GROUND, BOX))
    assert bare["roof_cells"] == 0 and bare["pitch_deg"] is None
    assert bare["eave_height_m"] is None and "Fewer than 20 roof cells" in bare["warnings"][0]
    with pytest.raises(ValueError, match="no data"):
        building_heights(HOUSE, grid(gable, BOX), grid(lambda x, y: None, BOX))
    with pytest.raises(ValueError, match="three points"):
        building_heights(HOUSE[:2], grid(gable, BOX), grid(lambda x, y: GROUND, BOX))


def test_a_chimney_is_reported_without_moving_the_ridge():
    def chimney(x, y):
        if 700019.6 < x < 700020.4 and 6170009.6 < y < 6170010.4:
            return GROUND + 17
        return gable(x, y)

    h = building_heights(HOUSE, grid(chimney, BOX), grid(lambda x, y: GROUND, BOX))
    assert h["ridge_height_m"] == pytest.approx(EAVE + 5 * math.tan(math.radians(PITCH)), abs=0.4)
    assert h["roof_top_height_m"] == 17.0
    assert any("chimneys" in w for w in h["warnings"])


def test_short_axis_profile_and_storey_suggestion():
    (nx, ny), width = short_axis(HOUSE)
    assert width == 10 and abs(nx) == 1 and ny == 0
    samples = profile(grid(gable, BOX), (700013.0, 6170010.0), (700027.0, 6170010.0))
    assert samples[0] == [0.0, GROUND] and samples[-1][0] == 14.0
    assert max(z for _, z in samples) == pytest.approx(GROUND + EAVE + 4.2, abs=0.2)
    assert profile(grid(gable, BOX), (700000.0, 6170010.0), (700000.4, 6170010.0))[0][1] is None
    assert suggested_storey_height_mm(9.0, 3) == 3000
    assert suggested_storey_height_mm(9.04, 3) == 3010
    assert suggested_storey_height_mm(20.0, 3) is None
    assert suggested_storey_height_mm(None, 3) is None
    # One storey: a carport 2.3 m up or a hall 5.5 m up is its own storey height; three
    # storeys under a 6.6 m eave (2.2 m each) are not, nor is one under 7 m.
    assert suggested_storey_height_mm(2.33, 1) == 2330
    assert suggested_storey_height_mm(5.5, 1) == 5500
    assert suggested_storey_height_mm(6.6, 3) is None
    assert suggested_storey_height_mm(7.0, 1) is None


# -- provider ----------------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", KEY)
    return Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")


def wcs(f=gable, size=None, body=None):
    seen = []

    def handler(request):
        seen.append(request)
        url = request.url
        assert url.host == "wcs.datafordeler.dk" and url.path == "/DHMNedboer/dhm_wcs/1.0.0/WCS"
        assert url.params["apikey"] == KEY and "token" not in request.headers
        if body is not None:
            return httpx.Response(200, content=body)
        west, south, east, north = map(float, url.params["BBOX"].split(","))
        width, height = int(url.params["WIDTH"]), int(url.params["HEIGHT"])
        if size:
            width, height = size
        g = grid(f, (west, south, east, north))
        values = [GROUND if v is None else v for v in g.values][: width * height]
        values += [GROUND] * (width * height - len(values))
        return httpx.Response(200, content=tiff(values, width, height))

    return handler, seen


def test_elevation_grid_requests_whole_dhm_cells(settings):
    handler, seen = wcs()
    data = DanishData(settings, httpx.MockTransport(handler))
    result = data.elevation_grid([700011.3, 6169996.1, 700028.7, 6170023.9], "surface")
    params = seen[0].url.params
    assert params["COVERAGE"] == "dhm_overflade" and params["FORMAT"] == "GTiff"
    assert params["BBOX"] == "700011.2,6169996,700028.8,6170024"
    assert (params["WIDTH"], params["HEIGHT"]) == ("44", "70")
    g = result["grid"]
    assert (g.west, g.north, g.width, g.height) == (700011.2, 6170024.0, 44, 70)
    assert g.at(700020.0, 6170010.0) == pytest.approx(gable(700020.0, 6170010.0), abs=0.2)
    assert result["geotiff"].startswith(b"II*\x00")
    provenance = result["provenance"]
    assert provenance["dataset"] == "dhm_overflade" and provenance["height_datum"] == "DVR90"
    assert KEY not in repr(provenance)
    data.elevation_grid([700011.3, 6169996.1, 700028.7, 6170023.9], "terrain", 2)
    assert seen[1].url.params["COVERAGE"] == "dhm_terraen"
    assert seen[1].url.params["BBOX"] == "700010,6169996,700030,6170024"


@pytest.mark.filterwarnings("ignore:Corrupt EXIF data")
def test_elevation_grid_rejects_bad_input_and_responses(settings):
    handler, _ = wcs()
    data = DanishData(settings, httpx.MockTransport(handler))
    box = [700011.3, 6169996.1, 700028.7, 6170023.9]
    with pytest.raises(ValueError, match="surface or terrain"):
        data.elevation_grid(box, "roof")
    with pytest.raises(ValueError, match="0.4–10"):
        data.elevation_grid(box, "surface", 0.1)
    with pytest.raises(ValueError, match="4 million"):
        data.elevation_grid([700000, 6170000, 701000, 6171000], "surface")
    for body, message in (
        (b"\x89PNG\r\n\x1a\n not a grid", "expected TIFF"),
        (b"II*\x00 broken", "unreadable"),
    ):
        handler, _ = wcs(body=body)
        with pytest.raises(ProviderError, match=message) as error:
            DanishData(settings, httpx.MockTransport(handler)).elevation_grid(box)
        assert KEY not in str(error.value)
    handler, _ = wcs(size=(3, 3))
    with pytest.raises(ProviderError, match="requested size"):
        DanishData(settings, httpx.MockTransport(handler)).elevation_grid(box)


# -- the roof over the outline -----------------------------------------------------------------


def test_min_area_rectangle_turns_with_the_outline():
    angle = math.radians(30)
    u, v = (math.cos(angle), math.sin(angle)), (-math.sin(angle), math.cos(angle))
    corners = [(0, 0), (20, 0), (20, 10), (0, 10)]
    ring = [(700000 + a * u[0] + b * v[0], 6170000 + a * u[1] + b * v[1]) for a, b in corners]
    rect = min_area_rectangle(ring)
    assert rect["length_m"] == pytest.approx(20) and rect["width_m"] == pytest.approx(10)
    assert rect["fill"] == pytest.approx(1.0)
    assert rect["angle_deg"] % 180 == pytest.approx(30)
    # The corner and axes span the outline: every point has 0 <= u <= length, 0 <= v <= width.
    (ux, uy), (cx, cy) = rect["axis"], rect["corner"]
    for x, y in ring:
        along = (x - cx) * ux + (y - cy) * uy
        across = -(x - cx) * uy + (y - cy) * ux
        assert -1e-6 <= along <= 20 + 1e-6 and -1e-6 <= across <= 10 + 1e-6
    ell = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
    assert min_area_rectangle(ell)["fill"] == pytest.approx(0.75)


def hip(x, y):
    if 700015 < x < 700025 and 6170000 < y < 6170020:
        d = min(x - 700015, 700025 - x, y - 6170000, 6170020 - y)
        return GROUND + EAVE + math.tan(math.radians(PITCH)) * d
    return GROUND


def free_gable(x, y):
    return gable(x, y) if 6170000 < y < 6170020 else GROUND


def gable_axes(roof):
    """Each gable segment as 'x' (it runs along x) or 'y'."""
    return sorted("x" if a[1] == b[1] else "y" for a, b in roof["gable_segments"])


def test_a_roof_suggestion_is_scored_against_the_scan_cell_by_cell():
    """roof_errors: the hip the scan was made from lies on it; a gable roof over the same hip
    scan stands off its ends; a flat roof is its eave; a roof of wings is not scored."""
    from tetragon.heights import roof_errors

    surface = grid(hip, BOX)
    hipped = {"roof_type": "outline", "pitch_deg": PITCH, "eave_z": GROUND + EAVE,
              "gable_segments": []}  # fmt: skip
    errors = roof_errors(HOUSE, hipped, surface)
    assert len(errors) > 1000 and statistics.median(errors) < 0.15
    ends = [[list(HOUSE[0]), list(HOUSE[3])], [list(HOUSE[1]), list(HOUSE[2])]]
    gabled = roof_errors(HOUSE, dict(hipped, gable_segments=ends), surface)
    # The gable ends' triangles, a quarter of the plan, stand off the hip's ends.
    assert sum(e > 0.5 for e in gabled) > sum(e > 0.5 for e in errors) + 200
    flat = {"roof_type": "outline", "pitch_deg": 0.0, "eave_z": GROUND + 12}
    assert roof_errors(HOUSE, flat, grid(lambda x, y: GROUND + 12, BOX)) == [
        pytest.approx(0)
    ] * len(errors)
    assert roof_errors(HOUSE, {"roof_type": "wings"}, surface) == []


def test_roof_suggestion_is_one_roof_over_the_outline_with_gables_where_measured():
    terrain = grid(lambda x, y: GROUND, BOX)
    terrace = building_heights(HOUSE, grid(gable, BOX), terrain, neighbours=[SOUTH, NORTH])
    roof = terrace["roof_suggestion"]
    assert roof["roof_type"] == "outline" and roof["pitch_deg"] == pytest.approx(40, abs=1)
    # The terrace's ends are party walls; a free-standing gable's ends stand high; a hip has none.
    assert gable_axes(roof) == ["x", "x"]
    assert roof["top_bound_z"] == pytest.approx(GROUND + EAVE + 5 * 0.839, abs=0.2)
    free = building_heights(HOUSE, grid(free_gable, BOX), terrain)["roof_suggestion"]
    assert gable_axes(free) == ["x", "x"]
    hipped = building_heights(HOUSE, grid(hip, BOX), terrain)
    assert hipped["roof_suggestion"]["gable_segments"] == []
    assert hipped["pitch_deg"] == pytest.approx(PITCH, abs=1.5)
    flat = building_heights(
        HOUSE, grid(lambda x, y: GROUND + 12 if gable(x, y) > GROUND else GROUND, BOX), terrain
    )["roof_suggestion"]
    assert (flat["roof_type"], flat["pitch_deg"], flat["eave_z"]) == ("outline", 0.0, GROUND + 12)


ELL = [
    (700015, 6170000), (700015, 6170020), (700025, 6170020),
    (700025, 6170010), (700035, 6170010), (700035, 6170000),
]  # fmt: skip
ELL_BOX = (700011.2, 6169996.0, 700038.8, 6170024.0)


def ell_hip(x, y):
    from tetragon.heights import _edge_distance

    inside = 700015 < x < 700025 and 6170000 < y < 6170020
    inside |= 700015 < x < 700035 and 6170000 < y < 6170010
    if not inside:
        return GROUND
    return GROUND + EAVE + math.tan(math.radians(PITCH)) * _edge_distance(x, y, ELL)


def test_an_l_shaped_outline_gets_one_roof_and_wings_when_the_skeleton_declines(monkeypatch):
    terrain = grid(lambda x, y: GROUND, ELL_BOX)
    roof = building_heights(ELL, grid(ell_hip, ELL_BOX), terrain)["roof_suggestion"]
    assert roof["roof_type"] == "outline" and roof["gable_segments"] == []
    assert roof["top_bound_z"] == pytest.approx(GROUND + EAVE + 5 * 0.839, abs=0.3)
    monkeypatch.setattr("tetragon.roof_skeleton.skeleton", lambda points, weights: None)
    fallback = building_heights(ELL, grid(ell_hip, ELL_BOX), terrain)["roof_suggestion"]
    assert fallback["roof_type"] == "wings" and [w["parent"] for w in fallback["wings"]] == [
        None, 0,
    ]  # fmt: skip
    assert min_area_rectangle(ELL)["fill"] == pytest.approx(0.75)


def across(x):
    """Distance in from the nearer eave of the terrace (x = 700015 and 700025)."""
    return min(x - 700015, 700025 - x)


def test_a_mansard_is_fitted_as_two_slopes():
    """70° up to a knee 1.6 m in, then 20° to the ridge: one line can't fit it, two can."""
    steep, shallow = math.tan(math.radians(70)), math.tan(math.radians(20))

    def mansard(x, y):
        if gable(x, y) == GROUND:
            return GROUND
        d = across(x)
        rise = d * steep if d <= 1.6 else 1.6 * steep + (d - 1.6) * shallow
        return GROUND + EAVE + rise

    terrain = grid(lambda x, y: GROUND, BOX)
    measured = building_heights(HOUSE, grid(mansard, BOX), terrain, neighbours=[SOUTH, NORTH])
    assert measured["roof_form"] == "profile"
    assert measured["eave_z"] == pytest.approx(GROUND + EAVE, abs=0.3)
    ((knee, rise),) = measured["profile"]
    assert knee == pytest.approx(1.6, abs=0.45)
    assert rise == pytest.approx(1.6 * steep, abs=1.2)
    assert measured["pitch_deg"] == pytest.approx(20, abs=4)
    assert any("changes slope" in w for w in measured["warnings"])
    roof = measured["roof_suggestion"]
    assert roof["roof_type"] == "outline" and roof["profile"] == [[knee, rise]]
    assert gable_axes(roof) == ["x", "x"]  # the party walls stay gables


def test_a_roof_cut_flat_at_the_top_stops_at_the_ridge():
    """A hip at 40° cut flat 2 m over the eave: the roof stops at the ridge, flat on top,
    instead of rising another 2 m to a point."""
    tan = math.tan(math.radians(PITCH))

    def cut(x, y):
        if not (700015 < x < 700025 and 6170000 < y < 6170020):
            return GROUND
        d = min(across(x), y - 6170000, 6170020 - y)
        return GROUND + EAVE + min(d * tan, 2.0)

    terrain = grid(lambda x, y: GROUND, BOX)
    measured = building_heights(HOUSE, grid(cut, BOX), terrain)
    roof = measured["roof_suggestion"]
    assert roof["roof_type"] == "outline" and roof["pitch_deg"] == 0
    ((knee, rise),) = roof["profile"]
    assert rise == pytest.approx(measured["ridge_z"] - measured["eave_z"], abs=0.01)
    assert knee == pytest.approx(2.0 / tan, abs=0.4)
    assert roof["top_bound_z"] == pytest.approx(GROUND + EAVE + 2.0, abs=0.2)
    assert any("cut flat at the ridge" in w for w in measured["warnings"])


def test_a_step_is_not_fitted_as_a_slope():
    """A low band along the eaves then a jump: no slope under 75° fits it, so no roof form
    is fitted; an approximate roof stands in, marked as such."""

    def stepped(x, y):
        if gable(x, y) == GROUND:
            return GROUND
        return GROUND + EAVE + (0.0 if across(x) < 1.6 else 4.0)

    terrain = grid(lambda x, y: GROUND, BOX)
    measured = building_heights(HOUSE, grid(stepped, BOX), terrain, neighbours=[SOUTH, NORTH])
    assert measured["roof_form"] == "approximate"
    assert measured["roof_suggestion"]["approximate"] is True


def test_the_stand_in_hip_is_fitted_to_the_scan():
    """The block whose roof steps up 4 m 1.6 m in from its eaves: a hip from the eave to the
    ridge (about 39°) misses the step. The stand-in is the hip whose pitch and flat top lie
    closest to the scan: steep, cut flat 4 m up, and much closer than the others on offer."""
    from tetragon.heights import approximate_roofs

    def stepped(x, y):
        if gable(x, y) == GROUND:
            return GROUND
        return GROUND + EAVE + (0.0 if across(x) < 1.6 else 4.0)

    terrain = grid(lambda x, y: GROUND, BOX)
    measured = building_heights(HOUSE, grid(stepped, BOX), terrain, neighbours=[SOUTH, NORTH])
    roof = measured["roof_suggestion"]
    assert roof["approximate"] and roof["pitch_deg"] == 0
    ((run, rise),) = roof["profile"]
    assert rise == pytest.approx(4.0, abs=0.3)
    assert math.degrees(math.atan2(rise, run)) >= 60
    assert roof["error_m"] < 0.2
    assert any("rising at" in w and "flat top" in w for w in measured["warnings"])
    others = approximate_roofs(
        HOUSE, measured, grid(stepped, BOX), measured["party_edges"], GROUND, None
    )
    assert [s["error_m"] for s, _ in others] == sorted(s["error_m"] for s, _ in others)
    assert others[1][0]["error_m"] > 3 * roof["error_m"]


def test_no_roof_form_gets_the_simple_roof_closest_to_the_scan():
    """A flat-topped block 13 m up with a low band round its edges: no roof form fits. Of the
    stand-ins, a flat roof at GeoDanmark's roof edge (13 m) lies closest to the scan, closer
    than any at the low edge band; it becomes the eave, marked approximate."""

    def block(x, y):
        if not (700015 < x < 700025 and 6170000 < y < 6170020):
            return GROUND
        d = min(across(x), y - 6170000, 6170020 - y)
        return GROUND + (6.0 if d < 1.0 else 13.0)

    terrain = grid(lambda x, y: GROUND, BOX)
    measured = building_heights(HOUSE, grid(block, BOX), terrain, edge_z=[GROUND + 13.0] * 4)
    roof = measured["roof_suggestion"]
    assert roof["approximate"] and roof["pitch_deg"] == 0 and "profile" not in roof
    assert measured["eave_height_m"] == pytest.approx(13.0, abs=0.05)
    assert any("approximate flat roof" in w and "GeoDanmark" in w for w in measured["warnings"])
    # Without GeoDanmark's heights, only the edge band's eave is on offer.
    alone = building_heights(HOUSE, grid(block, BOX), terrain)
    assert alone["roof_suggestion"] is None or alone["eave_height_m"] != pytest.approx(13.0)


def declining(monkeypatch, refuse):
    """Make the roof skeleton decline the weightings `refuse(weights)` names."""
    import tetragon.roof_skeleton as roof_skeleton

    real = roof_skeleton.skeleton
    tried = []

    def skeleton(points, weights):
        tried.append(list(weights))
        return None if refuse(weights) else real(points, weights)

    monkeypatch.setattr(roof_skeleton, "skeleton", skeleton)
    return tried


def test_a_party_wall_in_line_with_an_eave_is_retried_as_one_gable(monkeypatch):
    """The south side kinks 0.17° halfway, and a neighbour stands against its western half
    only: a party wall (gable) and an eave almost in line. Where the skeleton declines that,
    both halves become gables."""
    ring = [
        (700015, 6170000), (700025, 6170000.03), (700035, 6170000),
        (700035, 6170010), (700015, 6170010),
    ]  # fmt: skip
    neighbour = [(700015, 6169990), (700025, 6169990), (700025, 6170000.03), (700015, 6170000)]
    box = (700011.2, 6169986.0, 700038.8, 6170014.0)

    def hip_roof(x, y):
        if 700015 < x < 700035 and 6170000 < y < 6170010:
            d = min(x - 700015, 700035 - x, y - 6170000, 6170010 - y)
            return GROUND + EAVE + math.tan(math.radians(PITCH)) * d
        return GROUND

    tried = declining(monkeypatch, lambda w: w[0] != w[1])
    terrain = grid(lambda x, y: GROUND, box)
    measured = building_heights(ring, grid(hip_roof, box), terrain, neighbours=[neighbour])
    assert measured["party_edges"] == [0]
    roof = measured["roof_suggestion"]
    assert roof is not None and roof["roof_type"] == "outline"
    south = sorted(round(a[0]) for a, b in roof["gable_segments"] if abs(a[1] - b[1]) < 0.1)
    assert south == [700015, 700025]  # both halves of the south side
    assert len(tried) == 2


def test_measured_gable_ends_the_skeleton_declines_become_hips(monkeypatch):
    """Where no weighting with the measured gable ends works, only party walls stay gables."""
    tried = declining(monkeypatch, lambda w: 0 in w)
    terrain = grid(lambda x, y: GROUND, BOX)
    roof = building_heights(HOUSE, grid(free_gable, BOX), terrain)["roof_suggestion"]
    assert roof["roof_type"] == "outline" and roof["gable_segments"] == []
    assert tried[0].count(0) == 2 and tried[-1] == [1, 1, 1, 1]


def test_a_roof_edge_over_the_scanned_ridge_offers_no_stand_in():
    """GeoDanmark's roof edge 16 m up over a roof the scan has 13 m up at most: that record is
    of another building, so no stand-in takes its eave."""
    from tetragon.heights import approximate_roofs

    def block(x, y):
        if not (700015 < x < 700025 and 6170000 < y < 6170020):
            return GROUND
        return GROUND + (6.0 if min(across(x), y - 6170000, 6170020 - y) < 1.0 else 13.0)

    terrain = grid(lambda x, y: GROUND, BOX)
    measured = building_heights(HOUSE, grid(block, BOX), terrain)
    found = approximate_roofs(
        HOUSE, measured, grid(block, BOX), measured["party_edges"], GROUND, [GROUND + 16.0] * 4
    )
    assert found and all("GeoDanmark" not in warning for _, warning in found)
