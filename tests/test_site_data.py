import io
import json
import logging
import math
import sys

import httpx
import pytest
from PIL import Image, ImageDraw
from tiff_builder import make_cog, pyramid, quadrants

from tetragon.config import Settings
from tetragon.layout import check_layout
from tetragon.providers import DanishData, ProviderError
from tetragon.service import Tetragon

KEY, TOKEN = "fixture-secret-not-real", "fixture-token-not-real"
DAR_ID = "00000000-0000-4000-8000-0000000000da"
BBR_ID = "00000000-0000-4000-8000-0000000000bb"
CDN = "https://skraafoto-cdn.dataforsyningen.dk/skraafoto_server/100mm/2025/10km_617_70/photo.tif"
MAGENTA = (230, 20, 230)
ATTRIBUTION = "Indeholder data fra Styrelsen for Dataforsyning og Infrastruktur / Datafordeler"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", KEY)
    monkeypatch.setenv("TETRAGON_DATAFORSYNINGEN_TOKEN", TOKEN)
    return Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")


def camera_item(item_id, collection, direction, centre, when, cols=2048, rows=1536):
    return {
        "type": "Feature",
        "id": item_id,
        "collection": collection,
        "properties": {
            "direction": direction,
            "datetime": when,
            "gsd": 0.1,
            "proj:shape": [rows, cols],
            "pers:crs": 25832,
            "pers:vertical_crs": 5799,
            "pers:perspective_center": list(centre),
            "pers:rotation_matrix": [1, 0, 0, 0, 1, 0, 0, 0, 1],
            "pers:interior_orientation": {
                "focal_length": 100.0,
                "pixel_spacing": [0.01, 0.01],
                "principal_point_offset": [0.0, 0.0],
                "sensor_array_dimensions": [cols, rows],
            },
        },
        "assets": {"data": {"href": CDN}},
    }


def photo_with_marker():
    """Nadir camera at 1000 m: 0.1 m per pixel; ground point (700020, 6170010) at (1224, 668)."""
    image = quadrants(2048, 1536)
    ImageDraw.Draw(image).rectangle([1224 - 24, 668 - 24, 1224 + 24, 668 + 24], fill=MAGENTA)
    return make_cog(pyramid(image, 4))


def plan_feature(geometry, **properties):
    return {"type": "Feature", "geometry": geometry, "properties": properties}


# Plandata.dk's layers round the terrace house (700015–700025 × 6170000–6170020): a local plan
# containing it, one beside it, and a municipal plan framework area.
_AROUND = [[[699990, 6169990], [700050, 6169990], [700050, 6170050], [699990, 6170050]]]
_BESIDE = [[[700100, 6169990], [700150, 6169990], [700150, 6170050], [700100, 6170050]]]
PLANS = {
    "pdk:theme_pdk_lokalplan_vedtaget": {
        "type": "FeatureCollection",
        "features": [
            plan_feature(
                {"type": "Polygon", "coordinates": _AROUND}, planid=1, plannr="123",
                plannavn="Testkvarteret", kommunenavn="Frederiksberg", status="V",
                anvendelsegenerel="Boligområde", datovedt=20100315, datoikraft=20100401,
                doklink="https://dokument.plandata.dk/20_1_test.pdf", bebygpct=None,
                maxetager=3, maxbygnhjd=12,
            ),
            plan_feature({"type": "Polygon", "coordinates": _BESIDE}, plannr="999"),
        ],
    },
    "pdk:theme_pdk_kommuneplanramme_vedtaget_v": {
        "type": "FeatureCollection",
        "features": [
            plan_feature(
                {"type": "MultiPolygon", "coordinates": [_AROUND]}, planid=2, plannr="1.B.2",
                plannavn="Kommuneplan 2025", komnr=147, planstatus="V", bebygpct=110,
                maxetager=4, maxbygnhjd=None, fremtidigzonestatus="Byzone",
            )
        ],
    },
}  # fmt: skip


class Router:
    """MockTransport handler for every fixed endpoint used by the Studio backend."""

    def __init__(
        self, cog=None, items=None, ring=None, neighbours=(), surface=None, storeys=3,
        parcels=True, plans=True,
    ):  # fmt: skip
        self.storeys = storeys  # BBR's storey count; None: BBR has none
        self.cog = cog or photo_with_marker()
        self.items = items or {}
        self.neighbours = list(neighbours)
        self.surface = surface
        self.ring = ring or [
            [700015, 6170000, 21.0],
            [700015, 6170020, 21.0],
            [700025, 6170020, 21.0],
            [700025, 6170000, 21.0],
            [700015, 6170000, 21.0],
        ]  # Clockwise on purpose.
        self.seen = []
        # Matriklen's parcels (test_parcels' collection, the address's 100027707 round the
        # terrace house), or an outage where False.
        self.parcels = parcels
        # Plandata.dk's open register (PLANS, round the terrace house), or an outage where False.
        self.plans = plans

    def __call__(self, request):
        self.seen.append(request)
        url, host = request.url, request.url.host
        if host != "api.dataforsyningen.dk" or url.path != "/wms/forvaltning2":
            assert TOKEN not in str(url)
        if host == "graphql.datafordeler.dk":
            assert url.params["apiKey"] == KEY
            query = json.loads(request.content)["query"]
            if "DAR_Husnummer" in query:
                nodes = [
                    {
                        "id_lokalId": DAR_ID,
                        "adgangsadressebetegnelse": "A.B.Testers Vej 4, 1961 Frederiksberg C",
                        "status": "3",
                        "adgangspunkt": "point-1",
                        "adgangTilBygning": BBR_ID,
                        "jordstykke": "100000001",
                        "geoDanmarkBygning": "1000000460",
                    }
                ]
                entity = "DAR_Husnummer"
            elif "DAR_Adressepunkt" in query:
                nodes = [
                    {
                        "id_lokalId": "point-1",
                        "position": {"crs": 25832, "wkt": "POINT(700020 6170010)"},
                    }
                ]
                entity = "DAR_Adressepunkt"
            elif entity := next(
                (e for e in ("BBR_Enhed", "BBR_Etage", "BBR_Opgang") if e in query), None
            ):
                nodes = []  # No registered units (test_bbr_units has a building with them).
            else:
                nodes = [
                    {
                        "id_lokalId": BBR_ID,
                        "byg021BygningensAnvendelse": "140",
                        "byg026Opfoerelsesaar": 1882,
                        "byg032YdervaeggensMateriale": "1",
                        "byg033Tagdaekningsmateriale": "90",
                        "byg038SamletBygningsareal": 690,
                        "byg041BebyggetAreal": 138,
                        **({"byg054AntalEtager": self.storeys} if self.storeys is not None else {}),
                    }
                ]
                entity = "BBR_Bygning"
            page = {"nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}
            return httpx.Response(200, json={"data": {entity: page}})
        if host == "geoserver.plandata.dk":
            assert "apikey" not in str(url).lower() and "token" not in request.headers
            if not self.plans:
                return httpx.Response(503, text="unavailable")
            return httpx.Response(200, json=PLANS[url.params["typeNames"]])
        if host == "wfs.datafordeler.dk" and url.path.startswith("/MATRIKLEN2/"):
            from test_parcels import COLLECTION

            assert url.params["typeNames"] == "mat:Jordstykke_Gaeldende"
            if not self.parcels:
                return httpx.Response(503, text="unavailable")
            return httpx.Response(200, text=COLLECTION)
        if host == "wfs.datafordeler.dk":
            assert url.path == "/GEODKV/GEODKV_WFS/1.0.0/WFS"
            assert url.params["apikey"] == KEY and "apiKey" not in url.params
            return httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "numberMatched": 2,
                    "numberReturned": 2,
                    "features": [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Polygon", "coordinates": [self.ring]},
                            "properties": {"id_lokalId": "1000000460", "status": "Anlagt"},
                        },
                        {
                            "type": "Feature",
                            "geometry": {
                                "type": "Polygon",
                                "coordinates": [
                                    [[700040, 6170000], [700050, 6170000], [700050, 6170010]]
                                ],
                            },
                            "properties": {"id_lokalId": "1056850461", "status": "Anlagt"},
                        },
                    ]
                    + [
                        {
                            "type": "Feature",
                            "geometry": {"type": "Polygon", "coordinates": [list(map(list, r))]},
                            "properties": {"id_lokalId": f"10568505{i:02d}", "status": "Anlagt"},
                        }
                        for i, r in enumerate(self.neighbours)
                    ],
                },
            )
        if host == "wcs.datafordeler.dk":
            from test_heights import GROUND, grid, tiff

            assert url.params["apikey"] == KEY and "token" not in request.headers
            bbox = tuple(map(float, url.params["BBOX"].split(",")))
            f = self.surface if url.params["COVERAGE"] == "dhm_overflade" else None
            g = grid(f or (lambda x, y: GROUND), bbox)
            return httpx.Response(200, content=tiff(list(g.values), g.width, g.height))
        if host == "wms.datafordeler.dk":
            assert url.path == "/GeoDanmarkOrto/orto_foraar/1.0.0/WMS"
            assert url.params["apikey"] == KEY and "apiKey" not in url.params
            assert "token" not in request.headers
            assert url.params["LAYERS"] == "orto_foraar"
            assert url.params["FORMAT"] == "image/jpeg"
            return httpx.Response(200, content=b"\xff\xd8\xff ortho")
        if host == "api.dataforsyningen.dk":
            path = url.path
            if path == "/wms/forvaltning2":
                assert url.params["token"] == TOKEN and "token" not in request.headers
                assert url.params["LAYERS"] == "basis_kort"
                return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n basis")
            assert request.headers["token"] == TOKEN and "token" not in url.params
            if path.endswith("/skraafoto_api/v2/collections"):
                ids = ["skraafotos2021", "skraafotos2025", "skraafotos2023", "other"]
                return httpx.Response(200, json={"collections": [{"id": i} for i in ids]})
            if path.endswith("/skraafoto_api/v2/search"):
                collection = url.params["collections"]
                rows = [i for i in self.items.values() if i["collection"] == collection]
                return httpx.Response(200, json={"type": "FeatureCollection", "features": rows})
            if "/skraafoto_api/v2/collections/" in path:
                item_id = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json=self.items[item_id])
        if host == "skraafoto-cdn.dataforsyningen.dk":
            assert request.headers["token"] == TOKEN and "token" not in url.params
            start, end = map(int, request.headers["Range"].removeprefix("bytes=").split("-"))
            body = self.cog[start : end + 1]
            last = start + len(body) - 1
            return httpx.Response(
                206,
                content=body,
                headers={"Content-Range": f"bytes {start}-{last}/{len(self.cog)}"},
            )
        raise AssertionError(f"Unexpected request to {host}")


def service_with(settings, router):
    service = Tetragon(settings)
    service.data = DanishData(settings, httpx.MockTransport(router))
    return service


# -- providers --------------------------------------------------------------------------------


def test_building_outlines_wfs_request_and_parsing(settings):
    router = Router()
    data = DanishData(settings, httpx.MockTransport(router))
    result = data.building_outlines([700000, 6169990, 700060, 6170030], limit=10)
    request = router.seen[0]
    assert request.url.params["typeNames"] == "geodkv_v001:bygning_current"
    assert request.url.params["srsName"] == "urn:ogc:def:crs:EPSG::25832"
    assert request.url.params["bbox"] == "700000,6169990,700060,6170030,urn:ogc:def:crs:EPSG::25832"
    assert request.url.params["count"] == "10"
    assert request.url.params["outputFormat"] == "application/json"
    first, second = result["features"]
    # The closing point is dropped: rings follow the project polygon convention.
    assert first == {
        "id": "1000000460",
        "status": "Anlagt",
        "ring": [[700015, 6170000], [700015, 6170020], [700025, 6170020], [700025, 6170000]],
        "roof_z": [21.0, 21.0, 21.0, 21.0],
    }
    assert second["roof_z"] is None and len(second["ring"]) == 3
    assert "roof" in result["provenance"]["note"] and not result["provenance"]["has_more"]
    assert KEY not in json.dumps(result)


def test_building_outlines_rejects_bad_input_and_shapes(settings):
    data = DanishData(settings, httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    for bbox in ([6170000, 700000, 6170100, 700100], [700000, 6170000, 703000, 6170100]):
        with pytest.raises(ValueError):
            data.building_outlines(bbox)
    with pytest.raises(ProviderError, match="unexpected"):
        data.building_outlines([700000, 6170000, 700100, 6170100])
    failing = DanishData(
        settings, httpx.MockTransport(lambda r: httpx.Response(403, text=str(r.url)))
    )
    with pytest.raises(ProviderError) as error:
        failing.building_outlines([700000, 6170000, 700100, 6170100])
    assert KEY not in str(error.value) and "403" in str(error.value)


def test_skraafoto_item_fixed_endpoint_and_strict_ids(settings):
    item = camera_item(
        "2025_84_40_1_0052_00001962_100mm", "skraafotos2025", "nadir", (0, 0, 0), "t"
    )
    router = Router(items={item["id"]: item})
    data = DanishData(settings, httpx.MockTransport(router))
    assert data.skraafoto_item("skraafotos2025", item["id"])["id"] == item["id"]
    assert router.seen[0].url.path == (
        "/rest/skraafoto_api/v2/collections/skraafotos2025/items/" + item["id"]
    )
    for collection, item_id in [
        ("skraafotos2025", "../../search"),
        ("skraafotos2025", "2025_84_40_1_0052_00001962_100mm/x"),
        ("skraafotos2025", "2023_84_40_1_0052_00001962"),
        ("skraafotos", "2025_84_40_1_0052_00001962"),
        ("SKRAAFOTOS2025", "2025_84_40_1_0052_00001962"),
    ]:
        with pytest.raises(ValueError):
            data.skraafoto_item(collection, item_id)
    assert len(router.seen) == 1
    wrong = DanishData(
        settings, httpx.MockTransport(lambda r: httpx.Response(200, json={"type": "Feature"}))
    )
    with pytest.raises(ProviderError, match="unexpected"):
        wrong.skraafoto_item("skraafotos2025", item["id"])


def test_skraafoto_thumbnail_reads_a_low_overview_by_range_requests(settings):
    router = Router()
    data = DanishData(settings, httpx.MockTransport(router))
    jpeg = data.skraafoto_thumbnail(CDN)
    image = Image.open(io.BytesIO(jpeg))
    assert image.format == "JPEG" and image.size == (1024, 768)
    assert all(r.url.host == "skraafoto-cdn.dataforsyningen.dk" for r in router.seen)
    assert all("Range" in r.headers for r in router.seen)
    # Header plus one level's tiles, far less than the whole file.
    fetched = sum(
        int(r.headers["Range"].split("-")[1]) - int(r.headers["Range"].split("=")[1].split("-")[0])
        for r in router.seen[1:]
    )
    assert fetched < len(router.cog) / 3


def test_skraafoto_range_reader_requires_partial_content(settings):
    data = DanishData(
        settings,
        httpx.MockTransport(lambda r: httpx.Response(200, content=b"<html>error</html>")),
    )
    with pytest.raises(ProviderError, match="range"):
        data.skraafoto_thumbnail(CDN)
    bigtiff = b"II+\0" + bytes(60)
    data = DanishData(settings, httpx.MockTransport(Router(cog=bigtiff)))
    with pytest.raises(ProviderError, match="BigTIFF"):
        data.skraafoto_thumbnail(CDN)
    with pytest.raises(ValueError, match="official CDN"):
        data.skraafoto_thumbnail("https://evil.test/skraafoto_server/x.tif")


def test_skraafoto_view_centres_the_point_and_picks_an_overview(settings):
    item = camera_item(
        "2025_84_40_1_0001_00000001_100mm",
        "skraafotos2025",
        "nadir",
        (700000, 6170000, 1000),
        "2025-04-27T10:15:40Z",
    )
    data = DanishData(settings, httpx.MockTransport(Router()))
    fine = data.skraafoto_view(item, 700020, 6170010, 0, size_m=20, max_px=1280)
    image = Image.open(io.BytesIO(fine["jpeg"]))
    centre = image.getpixel((image.width // 2, image.height // 2))
    assert all(abs(a - b) < 30 for a, b in zip(centre, MAGENTA, strict=True))
    # 20 m at 0.1 m per pixel is 200 px; 1280 px is unreachable, so full resolution is used.
    assert fine["overview"] == 0 and image.size == (200, 200)
    assert fine["window_px"] == [1124, 568, 1324, 768]
    assert fine["direction"] == "nadir" and fine["datetime"] == "2025-04-27T10:15:40Z"
    assert fine["note"].startswith("Approximate projection, not rectified")
    coarse = data.skraafoto_view(item, 700020, 6170010, 0, size_m=20, max_px=64)
    assert coarse["overview"] == 1
    # The 100 px window from overview 1 is then reduced to max_px.
    assert Image.open(io.BytesIO(coarse["jpeg"])).size == (64, 64)
    with pytest.raises(ValueError, match="outside"):
        data.skraafoto_view(item, 700500, 6170010, 0)
    with pytest.raises(ValueError):
        data.skraafoto_view(item, 700020, 6170010, 0, size_m=0)


def test_map_image_orthophoto_layer(settings):
    router = Router()
    data = DanishData(settings, httpx.MockTransport(router))
    bbox = [700000, 6170000, 700120, 6170120]
    assert data.map_image(bbox, layer="ortho").startswith(b"\xff\xd8\xff")
    assert data.map_image(bbox).startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        data.map_image(bbox, layer="satellite")


def test_request_logs_never_carry_keys(settings, caplog):
    # The MCP server logs at INFO; httpx would log each URL with the query-string key.
    caplog.set_level(logging.DEBUG)
    data = DanishData(settings, httpx.MockTransport(Router()))
    data.building_outlines([700000, 6169990, 700060, 6170030])
    data.address_detail(DAR_ID)
    data.skraafoto_thumbnail(CDN)
    data.map_image([700000, 6170000, 700120, 6170120], layer="basis")
    data.map_image([700000, 6170000, 700120, 6170120], layer="ortho")
    assert KEY not in caplog.text and TOKEN not in caplog.text


# -- service and CLI --------------------------------------------------------------------------


def site_items():
    over = camera_item(
        "2025_84_40_2_0001_00000001_100mm",
        "skraafotos2025",
        "north",
        (700020, 6170010, 1000),
        "2025-04-27T10:00:00Z",
    )
    aside = camera_item(
        "2025_84_40_2_0001_00000002_100mm",
        "skraafotos2025",
        "north",
        (700080, 6170010, 1000),
        "2025-04-27T10:05:00Z",
    )
    nadir = camera_item(
        "2025_84_40_1_0001_00000003_100mm",
        "skraafotos2025",
        "nadir",
        (700020, 6170010, 1000),
        "2025-04-27T09:00:00Z",
    )
    east = camera_item(
        "2023_84_40_4_0001_00000004",
        "skraafotos2023",
        "east",
        (700020, 6170010, 1000),
        "2023-05-09T06:00:00Z",
    )
    north_old = camera_item(
        "2023_84_40_2_0001_00000005",
        "skraafotos2023",
        "north",
        (700020, 6170010, 1000),
        "2023-05-09T07:00:00Z",
    )
    return {i["id"]: i for i in (aside, over, nadir, east, north_old)}


def run_cli(monkeypatch, capsys, router, *args):
    monkeypatch.setattr(
        "tetragon.service.DanishData",
        lambda s: DanishData(s, httpx.MockTransport(router)),
    )
    from tetragon.cli import main

    monkeypatch.setattr(sys, "argv", ["tetragon", *args])
    code = main()
    out = capsys.readouterr()
    assert KEY not in out.out + out.err and TOKEN not in out.out + out.err
    return code, json.loads(out.out if code == 0 else out.err)


def test_site_cli_json_contract(settings, monkeypatch, capsys, tmp_path):
    router = Router(items=site_items())
    workspace = str(settings.workspace)
    code, site = run_cli(monkeypatch, capsys, router, "--workspace", workspace, "site", DAR_ID)
    assert code == 0
    assert list(site) == [
        "address",
        "bbr",
        "bbox",
        "maps",
        "outlines",
        "skraafoto",
        "attribution",
    ]
    assert site["address"] == {
        "text": "A.B.Testers Vej 4, 1961 Frederiksberg C",
        "dar_id": DAR_ID,
        "easting": 700020.0,
        "northing": 6170010.0,
        "bbr_id": BBR_ID,
        "parcel_id": "100000001",
        "geodanmark_id": "1000000460",
    }
    assert site["bbr"] == {
        "year_built": 1882,
        "storeys": 3,
        "use": "Etagebolig-bygning, flerfamiliehus eller to-familiehus (140)",
        "built_area_m2": 138,
        "total_area_m2": 690,
        "wall_material": "Mursten (tegl, kalksten, cementsten) (1)",
        "roof_material": "Andet materiale (90)",
    }
    assert site["bbox"] == [699960.0, 6169950.0, 700080.0, 6170070.0]
    cache = (settings.workspace / ".cache" / "studio").resolve()
    assert set(site["maps"]) == {"basis", "ortho"}
    for path in site["maps"].values():
        assert path.startswith(str(cache)) and open(path, "rb").read()
    assert [o["is_address_building"] for o in site["outlines"]] == [True, False]
    assert set(site["outlines"][0]) == {"id", "ring", "roof_z", "is_address_building"}
    # Newest per direction first (north, east, south, west, nadir), then older photos.
    assert [(p["item_id"], p["direction"]) for p in site["skraafoto"]] == [
        ("2025_84_40_2_0001_00000001_100mm", "north"),
        ("2023_84_40_4_0001_00000004", "east"),
        ("2025_84_40_1_0001_00000003_100mm", "nadir"),
        ("2023_84_40_2_0001_00000005", "north"),
    ]
    assert set(site["skraafoto"][0]) == {"collection", "item_id", "direction", "datetime", "gsd"}
    assert site["attribution"] == ATTRIBUTION


def test_site_without_bbr_building_and_failed_ortho(settings):
    class NoBbr(Router):
        def __call__(self, request):
            if request.url.host == "wms.datafordeler.dk":
                return httpx.Response(503)
            if request.url.host == "graphql.datafordeler.dk" and b"BBR_Bygning" in request.content:
                page = {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}
                return httpx.Response(200, json={"data": {"BBR_Bygning": page}})
            return super().__call__(request)

    site = service_with(settings, NoBbr(items={})).site(DAR_ID, radius_m=40)
    assert site["bbr"] is None and site["skraafoto"] == [] and list(site["maps"]) == ["basis"]
    with pytest.raises(ValueError):
        service_with(settings, NoBbr()).site(DAR_ID, radius_m=5000)


def test_skraafoto_view_cli_contract(settings, monkeypatch, capsys):
    item = camera_item(
        "2025_84_40_1_0001_00000001_100mm",
        "skraafotos2025",
        "nadir",
        (700000, 6170000, 1000),
        "2025-04-27T10:15:40Z",
    )
    router = Router(items={item["id"]: item})
    args = ["--workspace", str(settings.workspace), "skraafoto-view", "skraafotos2025", item["id"]]
    code, view = run_cli(
        monkeypatch,
        capsys,
        router,
        *args,
        "--easting",
        "700020",
        "--northing",
        "6170010",
        "--height",
        "0",
        "--size-m",
        "20",
    )
    assert code == 0
    assert set(view) == {"image", "direction", "datetime", "window_px", "overview", "note"}
    cache = (settings.workspace / ".cache" / "studio").resolve()
    assert view["image"].startswith(str(cache)) and view["image"].endswith(".jpg")
    image = Image.open(view["image"])
    centre = image.getpixel((image.width // 2, image.height // 2))
    assert all(abs(a - b) < 30 for a, b in zip(centre, MAGENTA, strict=True))
    assert view["window_px"] == [1124, 568, 1324, 768] and view["overview"] == 0
    code, error = run_cli(
        monkeypatch, capsys, router, *args[:-1], "../x", "--easting", "1", "--northing", "2"
    )
    assert code == 1 and set(error) == {"error", "type"}


def test_skraafoto_view_height_from_outline_or_default(settings):
    item = camera_item(
        "2025_84_40_1_0001_00000001_100mm", "skraafotos2025", "nadir", (700000, 6170000, 1000), "t"
    )
    service = service_with(settings, Router(items={item["id"]: item}))
    heights = []
    original = service.data.skraafoto_view

    def spy(item, easting, northing, height_m=None, **kw):
        heights.append(height_m)
        return original(item, easting, northing, height_m, **kw)

    service.data.skraafoto_view = spy
    service.skraafoto_view("skraafotos2025", item["id"], 700020, 6170010)
    service.skraafoto_view("skraafotos2025", item["id"], 700035, 6170010)
    service.skraafoto_view("skraafotos2025", item["id"], 700020, 6170010, height_m=3)
    assert heights == [21.0, 10.0, 3]


def test_outline_project_cli_creates_a_valid_estimated_project(settings, monkeypatch, capsys):
    router = Router()
    workspace = str(settings.workspace)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", workspace, "outline-project", DAR_ID, "jm4",
        "--name", "A.B. Testers Vej 4",
    )  # fmt: skip
    assert code == 0
    assert result == {"project_id": "jm4", "revision": 0, "storeys": 3, "walls": 12}
    project = Tetragon(settings).workspace.load("jm4")
    site = project.site
    assert (site.origin_easting_m, site.origin_northing_m) == (700015, 6170000)
    assert site.vertical_datum == "local" and site.dar_id == DAR_ID
    assert (site.bbr_id, site.parcel_id) == (BBR_ID, "100000001")
    assert [s.elevation_mm for s in project.storeys] == [0, 2800, 5600]
    walls = [e for e in project.elements if e.kind == "wall" and e.storey == project.storeys[0].id]
    centre = {(180, 180), (9820, 180), (9820, 19820), (180, 19820)}
    assert {tuple(w.start) for w in walls} == centre == {tuple(w.end) for w in walls}
    assert all(w.thickness_mm == 360 and w.role == "exterior" for w in walls)
    assert all(w.height_mm == 2600 for w in walls)
    slabs = [e for e in project.elements if e.kind == "slab"]
    assert len(slabs) == 3
    assert {tuple(p) for p in slabs[0].outline} == {(0, 0), (10000, 0), (10000, 20000), (0, 20000)}
    names = {r.name: r for r in project.references}
    assert set(names) == {
        "geodanmark-outline.json", "bbr.json", "site-map.png", "matrikel-parcel.json",
        "plandata.json",
    }  # fmt: skip
    parcel = json.loads(
        (settings.workspace / "jm4" / names["matrikel-parcel.json"].relative_path).read_text()
    )
    assert parcel["parcel"]["matrikelnummer"] == "1a"
    assert parcel["exterior_local_mm"] == [[-5000, 0], [15000, 0], [15000, 25000], [-5000, 25000]]
    outline_id = names["geodanmark-outline.json"].id
    for element in project.elements:
        assert element.evidence.status == "estimated"
        assert outline_id in element.evidence.source_ids
        assert "roof" in element.evidence.note
    assert check_layout(project)["valid"]
    code, two = run_cli(
        monkeypatch, capsys, router, "--workspace", workspace, "outline-project", DAR_ID, "jm4b",
        "--name", "Two storeys", "--storeys", "2", "--wall-mm", "480",
    )  # fmt: skip
    assert code == 0 and two["storeys"] == 2 and two["walls"] == 8
    code, error = run_cli(
        monkeypatch, capsys, router, "--workspace", workspace, "outline-project", DAR_ID, "jm4",
        "--name", "Again",
    )  # fmt: skip
    assert code == 1 and "exists" in error["error"]


def test_extract_context_buildings_excludes_subject_roof_overhang_outline():
    """GeoDanmark roof outlines extend outside inset CAD slabs; interior area overlap must still
    exclude every wing of the subject building while keeping adjacent wall-to-wall neighbours."""
    from tetragon.models import Site
    from tetragon.site_reference import extract_context_buildings

    site = Site(
        address="Test",
        origin_easting_m=700000.0,
        origin_northing_m=6170000.0,
        origin_elevation_m=10.0,
        north_angle_deg=0.0,
    )
    # Inset subject floor slab (wall thickness 0.4 m -> inside [0.4..19.6] x [0.4..9.6]).
    subject_slab = [(0.4, 0.4), (19.6, 0.4), (19.6, 9.6), (0.4, 9.6)]
    outlines = [
        # Subject's own GeoDanmark roof outline: every vertex is 0.6 m OUTSIDE the inset slab!
        {
            "id": "subj-wing",
            "ring": [
                [699999.8, 6169999.8],
                [700020.2, 6169999.8],
                [700020.2, 6170010.2],
                [699999.8, 6170010.2],
            ],
            "roof_z": [22.0, 22.0, 22.0, 22.0],
        },
        # Adjacent wall-to-wall neighbour immediately east of subject (X = 20.0..35.0): must stay!
        {
            "id": "neighbour-east",
            "ring": [
                [700020.0, 6170000.0],
                [700035.0, 6170000.0],
                [700035.0, 6170010.0],
                [700020.0, 6170010.0],
            ],
            "roof_z": [21.5, 21.5, 21.5, 21.5],
        },
    ]
    ctx = extract_context_buildings(site, outlines, (0.0, 0.0, 20.0, 10.0), [subject_slab])
    ids = {str(b["id"]) for b in ctx}
    assert "subj-wing" not in ids
    assert "neighbour-east" in ids


def test_build_site_reference_fetch_live_unpacks_provider_responses(tmp_path):
    """`build_site_reference(..., fetch_live=True)` must unpack DanishData bytes + dict outputs."""
    from tetragon.site_reference import build_site_reference

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (92, 130, 84)).save(buf, format="JPEG")
    jpeg_bytes = buf.getvalue()

    class StubProvider:
        def map_image(self, bbox, width=1600, height=1600, layer="ortho"):
            assert layer == "ortho" and len(bbox) == 4
            return jpeg_bytes

        def building_outlines(self, bbox, limit=150):
            assert len(bbox) == 4 and limit >= 80
            return {
                "features": [
                    {
                        "id": "nb-1",
                        "ring": [
                            [700030, 6170000],
                            [700045, 6170000],
                            [700045, 6170012],
                            [700030, 6170012],
                        ],
                        "roof_z": [20.0, 20.0, 20.0, 20.0],
                    }
                ]
            }

    project_path = tmp_path / "project.json"
    project_path.write_text(
        json.dumps(
            {
                "id": "live-test",
                "site": {
                    "address": "Test",
                    "origin_easting_m": 700000.0,
                    "origin_northing_m": 6170000.0,
                    "origin_elevation_m": 10.0,
                    "north_angle_deg": 0.0,
                },
                "elements": [
                    {
                        "id": "s0",
                        "kind": "slab",
                        "outline": [[0, 0], [12000, 0], [12000, 10000], [0, 10000]],
                    }
                ],
            }
        )
    )
    out_dir = tmp_path / "site-ref"
    bundle = build_site_reference(
        project_path, tmp_path / "empty-site", out_dir, fetch_live=True, provider=StubProvider()
    )
    assert bundle["context_buildings_count"] == 1
    assert (out_dir / "ortho_ground.jpg").exists()
    assert (out_dir / "site_reference.json").exists()


def _square(name, east, north, side=12.0, roof=20.0):
    ring = [[east, north], [east + side, north], [east + side, north + side], [east, north + side]]
    return {"id": name, "ring": ring, "roof_z": [roof] * 4}


def test_a_wide_context_is_fetched_in_tiles_split_where_capped_and_kept_once():
    """A city's worth of outlines comes back whole: tiles no wider than asked, a tile that
    reports more than its cap split in four, and a building on a tile edge returned once."""
    from tetragon.site_reference import fetch_outlines_tiled

    # 15 x 15 buildings every 40 m, some straddling the 250 m tile edges.
    town = [
        _square(f"b{i}-{j}", 700000.0 + 40 * i, 6170000.0 + 40 * j)
        for i in range(15)
        for j in range(15)
    ]

    class Capped:
        def __init__(self):
            self.tiles = []

        def building_outlines(self, bbox, limit=50):
            self.tiles.append(bbox)
            e0, n0, e1, n1 = bbox
            hits = [
                b
                for b in town
                if b["ring"][0][0] < e1 and b["ring"][2][0] > e0
                and b["ring"][0][1] < n1 and b["ring"][2][1] > n0
            ]  # fmt: skip
            return {"features": hits[:limit], "provenance": {"has_more": len(hits) > limit}}

    provider = Capped()
    found = fetch_outlines_tiled(
        provider, [700000.0, 6170000.0, 700600.0, 6170600.0], tile_m=250.0, limit=20
    )
    assert sorted(b["id"] for b in found) == sorted(b["id"] for b in town)
    assert all(t[2] - t[0] <= 250.0 + 1e-6 and t[3] - t[1] <= 250.0 + 1e-6 for t in provider.tiles)
    assert any(t[2] - t[0] < 150.0 for t in provider.tiles)  # a capped tile was split


def test_context_radius_widens_the_neighbours_and_colours_their_roofs_wide(tmp_path):
    """Neighbours stop 130 m out by default; context_radius_m takes them further, from outlines
    fetched over that radius and roofs read from an orthophoto just as wide."""
    from tetragon.site_reference import build_site_reference

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (92, 130, 84)).save(buf, format="JPEG")
    jpeg = buf.getvalue()

    class Stub:
        def __init__(self):
            self.maps = []

        def map_image(self, bbox, width=1600, height=1600, layer="ortho"):
            self.maps.append((bbox, width))
            return jpeg

        def building_outlines(self, bbox, limit=150):
            e0, n0, e1, n1 = bbox
            near, far = _square("near", 700060.0, 6170000.0), _square("far", 700250.0, 6170000.0)
            hits = [b for b in (near, far) if e0 < b["ring"][2][0] and b["ring"][0][0] < e1]
            return {"features": hits, "provenance": {"has_more": False}}

    project = tmp_path / "project.json"
    project.write_text(json.dumps({
        "id": "wide",
        "site": {"address": "Test", "origin_easting_m": 700000.0,
                 "origin_northing_m": 6170000.0, "origin_elevation_m": 10.0,
                 "north_angle_deg": 0.0},
        "elements": [{"id": "s0", "kind": "slab",
                      "outline": [[0, 0], [12000, 0], [12000, 10000], [0, 10000]]}],
    }))  # fmt: skip
    plain = build_site_reference(
        project, tmp_path / "none", tmp_path / "a", fetch_live=True, provider=Stub()
    )
    assert {b["id"] for b in plain["context_buildings"]} == {"near"}
    # Its ground photo: 55 m about the 12 x 10 m building.
    assert plain["ortho_ground"]["extent_m"] == [-55.0, -55.0, 67.0, 65.0]

    stub = Stub()
    wide = build_site_reference(
        project, tmp_path / "none", tmp_path / "b", provider=stub, context_radius_m=300.0
    )
    assert {b["id"] for b in wide["context_buildings"]} == {"near", "far"}
    (e0, n0, e1, n1), width = stub.maps[-1]
    assert e1 - e0 >= 600.0 and n1 - n0 >= 600.0 and width >= 2400
    assert (tmp_path / "b" / "wide_ortho.jpg").is_file()
    # The ground photo runs as far as the neighbours, cut from the wide photo, its longest side
    # at most 2048 px (612 m at 3.3 px/m, not 8).
    ground = wide["ortho_ground"]
    assert ground["extent_m"] == [-300.0, -300.0, 312.0, 310.0]
    assert max(ground["width_px"], ground["height_px"]) <= 2048 and ground["px_per_m"] < 4
    with pytest.raises(ValueError, match="context_radius_m"):
        build_site_reference(project, tmp_path / "none", tmp_path / "c", context_radius_m=5000.0)


def test_render_options_take_a_citys_worth_of_neighbours():
    from tetragon.rendering import RenderOptions

    ring = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    building = {"ring": ring, "party": [False] * 4, "eave_m": 12.0, "roof": ring, "cap": ring,
                "ridge_m": 12.0}  # fmt: skip
    many = [{**building, "id": f"n{i}"} for i in range(1200)]
    assert len(RenderOptions(context_buildings=many).context_buildings) == 1200


def test_heights_cli_measures_the_address_building(settings, monkeypatch, capsys):
    from test_heights import EAVE, NORTH, PITCH, SOUTH, gable

    router = Router(neighbours=[SOUTH, NORTH], surface=gable)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "heights", DAR_ID
    )
    assert code == 0
    assert result["geodanmark_id"] == "1000000460" and len(result["ring"]) == 4
    assert result["ground_z"] == 5.0 and result["roof_form"] == "pitched"
    assert result["pitch_deg"] == pytest.approx(PITCH, abs=1.0)
    assert result["eave_height_m"] == pytest.approx(EAVE, abs=0.15)
    assert result["party_edges"] == [1, 3]
    samples = result["profile"]["samples"]
    assert samples[0][1:] == [5.0, 5.0] and max(z for _, z, _ in samples) > 18
    for model in ("surface", "terrain"):
        assert open(result["files"][model], "rb").read(4) == b"II*\x00"
        assert result["provenance"][model]["height_datum"] == "DVR90"
    assert result["attribution"] == ATTRIBUTION
    code, at_point = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "heights",
        "--easting", "700020", "--northing", "6170010",
    )  # fmt: skip
    assert code == 0 and at_point["geodanmark_id"] == "1000000460"
    code, error = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "heights"
    )
    assert code == 1 and "DAR address ID" in error["error"]


def test_outline_project_with_heights_sets_datum_storeys_and_party_walls(
    settings, monkeypatch, capsys
):
    from test_heights import NORTH, SOUTH, gable

    router = Router(neighbours=[SOUTH, NORTH], surface=gable)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "terrace", "--name", "Terrace", "--heights",
    )  # fmt: skip
    assert code == 0
    assert result["storeys"] == 3 and result["walls"] == 12
    assert result["storey_height_mm"] == 3000 and result["storey_height_source"] == "DHM"
    assert result["party_walls"] == 6 and result["heights"]["ground_z"] == 5.0
    project = Tetragon(settings).workspace.load("terrace")
    assert project.site.vertical_datum == "DVR90" and project.site.origin_elevation_m == 5.0
    assert [s.elevation_mm for s in project.storeys] == [0, 3000, 6000]
    assert "DHM" in project.storeys[1].parameter_evidence["height_mm"].note
    walls = [e for e in project.elements if e.kind == "wall"]
    # The gables on y are shared with the neighbours; the eaves on x are free.
    assert all(w.party_wall == (w.start[1] == w.end[1]) for w in walls)
    # One 40° roof over the whole outline (the roof edge), its eave 9 m up: 3 m over the top
    # storey's floor; the party walls are its gables. The top storey's walls reach past the
    # ridge and are capped by it.
    roof = next(e for e in project.elements if e.kind == "roof")
    assert (roof.roof_type, roof.overhang_mm, roof.storey) == ("outline", 0, "floor_2")
    slab = next(e for e in project.elements if e.kind == "slab")
    # The roof follows the outline 30 mm out, so no wall corner lies on its edge.
    assert tuple(roof.origin) == (0, 0) and len(roof.outline) == len(slab.outline)
    corners = {(-30, -30), (10030, -30), (10030, 20030), (-30, 20030)}
    assert {tuple(p) for p in roof.outline} == corners
    assert roof.eaves_mm == pytest.approx(3000, abs=150)
    assert roof.pitch_deg == pytest.approx(40, abs=1)
    ring = list(zip(roof.outline, roof.outline[1:] + roof.outline[:1], strict=True))
    for i, (a, b) in enumerate(ring):
        assert (i in roof.gable_edges) == (a[1] == b[1])
    for wall in walls:
        top = wall.storey == "floor_2"
        assert wall.cap_by == (["roof"] if top else [])
        assert (wall.height_mm > 7000) == top
    assert result["roof"] == {"roof_type": "outline", "pitch_deg": roof.pitch_deg}
    assert "the top storey's walls capped by it" in project.notes
    names = {r.name for r in project.references}
    assert "dhm-heights.json" in names
    assert "DVR90" in project.notes and "party walls" in project.notes
    code, given = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "given", "--name", "Given", "--heights", "--storey-height-mm", "2900",
    )  # fmt: skip
    assert code == 0 and given["storey_height_mm"] == 2900
    assert given["storey_height_source"] == "given"


def _turned_8(points, degrees=8, about=(700015, 6170000)):
    a = math.radians(degrees)
    return [
        (
            about[0] + (x - about[0]) * math.cos(a) - (y - about[1]) * math.sin(a),
            about[1] + (x - about[0]) * math.sin(a) + (y - about[1]) * math.cos(a),
        )
        for x, y in points
    ]


def test_a_model_from_a_skewed_outline_stands_square_to_its_main_walls(
    settings, monkeypatch, capsys
):
    """Revit's Project North: the terrace house of the heights test turned 8° off the map
    grid, its neighbours and the scan with it. The model's axes turn with the walls (the
    site's north angle 8°), so its plans stand square and its elevations face the facades;
    everything keeps its place on the map, the parcel for the site plan too. --grid-axes
    keeps the axes on the grid, the walls askew."""
    from test_heights import NORTH, SOUTH, gable

    from tetragon.coordinates import model_to_map

    house = _turned_8([(700015, 6170000), (700015, 6170020), (700025, 6170020), (700025, 6170000)])

    def surface(x, y):
        ((bx, by),) = _turned_8([(x, y)], -8)
        return gable(bx, by)

    router = Router(
        ring=[[x, y, 21.0] for x, y in [*house, house[0]]],
        neighbours=[_turned_8(SOUTH), _turned_8(NORTH)],
        surface=surface,
    )
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "skewed", "--name", "Skewed", "--heights",
    )  # fmt: skip
    assert code == 0 and result["north_angle_deg"] == pytest.approx(8, abs=0.02)
    assert result["walls"] == 12 and result["party_walls"] == 6
    project = Tetragon(settings).workspace.load("skewed")
    site = project.site
    assert site.north_angle_deg == result["north_angle_deg"]
    assert (site.origin_easting_m, site.origin_northing_m) == (
        min(x for x, _ in house),
        min(y for _, y in house),
    )
    walls = [e for e in project.elements if e.kind == "wall"]
    for wall in walls:  # square to the axes; the party walls (the gables) along x
        dx, dy = (b - a for a, b in zip(wall.start, wall.end, strict=True))
        assert min(abs(dx), abs(dy)) < 3, (wall.id, dx, dy)
        assert wall.party_wall == (abs(dy) < 3)
    slab = next(e for e in project.elements if e.kind == "slab")
    for x, y in slab.outline:  # on the outline on the map
        e, n, _ = model_to_map(site, (x, y, 0))
        assert min(math.dist((e, n), corner) for corner in house) < 0.003
    roof = next(e for e in project.elements if e.kind == "roof")
    assert (roof.roof_type, roof.rotation_deg) == ("outline", 0)
    assert roof.pitch_deg == pytest.approx(40, abs=1)
    ring = list(zip(roof.outline, roof.outline[1:] + roof.outline[:1], strict=True))
    for i, (a, b) in enumerate(ring):
        assert (i in roof.gable_edges) == (abs(a[1] - b[1]) < 3)
    assert "Local axes square to the main walls, turned 8.0°" in project.notes
    names = {r.name: r for r in project.references}
    folder = settings.workspace / "skewed"
    parcel = json.loads((folder / names["matrikel-parcel.json"].relative_path).read_text())
    exterior = max((p["exterior"] for p in parcel["parcel"]["polygons"]), key=len)
    for (x, y), (e, n) in zip(parcel["exterior_local_mm"], exterior, strict=False):
        assert math.dist(model_to_map(site, (x, y, 0))[:2], (e, n)) < 0.001
    derivation = json.loads((folder / names["geodanmark-outline.json"].relative_path).read_text())[
        "derivation"
    ]
    assert derivation["north_angle_deg"] == result["north_angle_deg"]
    code, grid = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "grid", "--name", "Grid", "--grid-axes",
    )  # fmt: skip
    assert code == 0 and "north_angle_deg" not in grid
    project = Tetragon(settings).workspace.load("grid")
    assert project.site.north_angle_deg == 0
    for wall in (e for e in project.elements if e.kind == "wall"):
        dx, dy = (b - a for a, b in zip(wall.start, wall.end, strict=True))
        assert min(abs(dx), abs(dy)) > 1000  # askew


def test_outline_project_caps_each_wall_by_the_roof_of_its_own_wing(settings, monkeypatch, capsys):
    from test_heights import EAVE, GROUND, PITCH

    from tetragon.heights import _edge_distance

    ell = [
        (700015, 6170000), (700015, 6170020), (700025, 6170020),
        (700025, 6170010), (700035, 6170010), (700035, 6170000),
    ]  # fmt: skip

    def surface(x, y):
        inside = 700015 < x < 700025 and 6170000 < y < 6170020
        inside |= 700015 < x < 700035 and 6170000 < y < 6170010
        if not inside:
            return GROUND
        return GROUND + EAVE + math.tan(math.radians(PITCH)) * _edge_distance(x, y, ell)

    router = Router(ring=[[x, y, 21.0] for x, y in [*ell, ell[0]]], surface=surface)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "one", "--name", "L", "--heights",
    )  # fmt: skip
    # One roof over the L (its straight skeleton), every top wall capped by it.
    assert code == 0 and result["roof"]["roof_type"] == "outline"
    one = Tetragon(settings).workspace.load("one")
    assert [e.roof_type for e in one.elements if e.kind == "roof"] == ["outline"]
    tops = [e for e in one.elements if e.kind == "wall" and e.storey == "floor_2"]
    assert tops and all(e.cap_by == ["roof"] for e in tops)
    # Where the skeleton declines, rectangular wings roof the L instead.
    monkeypatch.setattr("tetragon.roof_skeleton.skeleton", lambda points, weights: None)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "ell", "--name", "L", "--heights",
    )  # fmt: skip
    assert code == 0 and len(result["roof"]["wings"]) == 2
    project = Tetragon(settings).workspace.load("ell")
    roofs = {e.id: e for e in project.elements if e.kind == "roof"}
    assert set(roofs) == {"roof", "roof_2"} and roofs["roof_2"].trim_by[0] == "roof"
    top = [e for e in project.elements if e.kind == "wall" and e.storey == "floor_2"]
    # The outline is split once, where the two wings' parts of it meet.
    slab = next(e for e in project.elements if e.kind == "slab")
    assert len(slab.outline) == 7

    def under(roof, x, y):
        a = math.radians(roof.rotation_deg)
        dx, dy = x - roof.origin[0], y - roof.origin[1]
        along = dx * math.cos(a) + dy * math.sin(a)
        across = -dx * math.sin(a) + dy * math.cos(a)
        return 0 <= along <= roof.length_mm and 0 <= across <= roof.width_mm

    walls = {w.id: w for w in top}
    for wall in top:
        x = (wall.start[0] + wall.end[0]) / 2
        y = (wall.start[1] + wall.end[1]) / 2
        if under(roofs["roof"], x, y):
            # Under the main roof: capped by it alone, so its gable stays whole, though the side
            # wing's roof runs on above it; that roof is cut by the wall instead.
            assert wall.cap_by == ["roof"], wall.id
        else:
            # The side wing's walls: capped by its roof, and by the main roof's eave at the
            # junction where their ends reach under it.
            assert "roof_2" in wall.cap_by and set(wall.cap_by) <= {"roof", "roof_2"}, wall.id
            assert under(roofs["roof_2"], x, y), wall.id
    trimmed = roofs["roof_2"].trim_by[1:]
    assert trimmed and all(walls[w].cap_by == ["roof"] for w in trimmed)


def test_the_site_plan_draws_the_addresss_parcel(settings, monkeypatch, capsys):
    """outline-project keeps the address's Matriklen parcel; the standard site plan draws its
    registered boundary, labelled with its matrikelnummer, at a scale the plot fits."""
    from tetragon.service import Tetragon

    code, _ = run_cli(
        monkeypatch, capsys, Router(), "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "plot", "--name", "Plot",
    )  # fmt: skip
    assert code == 0
    service = Tetragon(settings)
    service.create_sheets("plot", 0, scale=50, paper="A3")
    project = service.workspace.load("plot")
    site = next(d for d in project.drawings if d.kind == "site")
    (line,) = site.annotations
    assert (line.kind, line.boundary_type, line.text) == ("party_line", "parcel", "Matr.nr. 1a")
    # The ring starts (and the label stands) at the corner furthest from the walls.
    assert [list(p[:2]) for p in line.points] == [
        [15000, 25000], [-5000, 25000], [-5000, 0], [15000, 0], [15000, 25000]
    ]  # fmt: skip
    assert line.evidence.status == "documented"
    assert line.evidence.source_ids == [
        r.id for r in project.references if r.name == "matrikel-parcel.json"
    ]
    # The plot (20 x 25 m) needs 1:200 on A3; the other views keep the 1:50 asked for.
    assert site.scale == 200
    assert {d.scale for d in project.drawings if d.kind != "site"} == {50}
    assert not any(d.annotations for d in project.drawings if d.kind != "site")


def test_without_matriklen_the_project_is_made_without_its_plot(settings, monkeypatch, capsys):
    code, result = run_cli(
        monkeypatch, capsys, Router(parcels=False), "--workspace", str(settings.workspace),
        "outline-project", DAR_ID, "noplot", "--name", "No plot",
    )  # fmt: skip
    assert code == 0, result
    assert any("Matriklen gave no parcels" in w for w in result["warnings"])
    project = Tetragon(settings).workspace.load("noplot")
    assert "matrikel-parcel.json" not in {r.name for r in project.references}


def test_the_plans_at_an_address_come_from_plandata(settings, monkeypatch, capsys):
    """site_planning: the local plan and the municipal plan area containing the address
    point, not the plan beside it, with their limits and dates; no credential travels."""
    router = Router()
    service = service_with(settings, router)
    plans = service.site_planning(DAR_ID)
    (local,) = plans["local_plans"]
    assert (local["number"], local["name"], local["municipality"]) == (
        "123",
        "Testkvarteret",
        "Frederiksberg",
    )
    assert (local["max_height_m"], local["max_storeys"], local["plot_ratio_pct"]) == (12, 3, None)
    assert (local["adopted"], local["in_force"]) == ("2010-03-15", "2010-04-01")
    assert local["document"] == "https://dokument.plandata.dk/20_1_test.pdf"
    (area,) = plans["municipal_frameworks"]
    assert (area["number"], area["plot_ratio_pct"], area["status"], area["zone"]) == (
        "1.B.2",
        110,
        "V",
        "Byzone",
    )
    assert plans["provenance"]["provider"] == "Plandata.dk"
    assert any(r.url.host == "geoserver.plandata.dk" for r in router.seen)


def test_a_project_keeps_its_plans_and_says_where_it_stands_above_them(
    settings, monkeypatch, capsys
):
    """outline-project keeps the plans (plandata.json); the terrace house's ridge, about 13 m
    up, stands above its local plan's 12 m, which a warning says. Without Plandata the
    project is made without them, with a warning."""
    from test_heights import NORTH, SOUTH, gable

    code, result = run_cli(
        monkeypatch, capsys, Router(neighbours=[SOUTH, NORTH], surface=gable),
        "--workspace", str(settings.workspace), "outline-project", DAR_ID, "planned",
        "--name", "Planned", "--heights",
    )  # fmt: skip
    assert code == 0, result
    assert any(
        "above local plan 123's maximum height of 12 m" in w for w in result["heights"]["warnings"]
    )
    project = Tetragon(settings).workspace.load("planned")
    assert "plandata.json" in {r.name for r in project.references}
    code, result = run_cli(
        monkeypatch, capsys, Router(plans=False), "--workspace", str(settings.workspace),
        "outline-project", DAR_ID, "unplanned", "--name", "Unplanned",
    )  # fmt: skip
    assert code == 0, result
    assert any("Plandata.dk gave no plans" in w for w in result["warnings"])
    project = Tetragon(settings).workspace.load("unplanned")
    assert "plandata.json" not in {r.name for r in project.references}


def test_outline_steps_shorter_than_a_wall_collapse_into_corners(settings, monkeypatch, capsys):
    from tetragon.service import _collapse_short_edges

    # A 200 mm step and a 150 mm bevel, both shorter than a 360 mm wall.
    ring = [(0, 0), (10000, 0), (10000, 9800), (10150, 9950), (10150, 20000), (0, 20000)]
    out = _collapse_short_edges(ring, 360)
    lengths = [math.dist(a, b) for a, b in zip(out, out[1:] + out[:1], strict=True)]
    assert min(lengths) >= 360 and len(out) == 5
    # A step between parallel faces closes at its middle.
    step = [(0, 0), (10000, 0), (10000, 5000), (10200, 5000), (10200, 10000), (0, 10000)]
    collapsed = _collapse_short_edges(step, 360)
    assert (10100, 5000) in collapsed and len(collapsed) == 5
    assert _collapse_short_edges([(0, 0), (1000, 0), (1000, 1000), (0, 1000)], 360) == [
        (0, 0), (1000, 0), (1000, 1000), (0, 1000),
    ]  # fmt: skip
    router = Router(
        ring=[
            [700015, 6170000, 21.0], [700015, 6170020, 21.0], [700025, 6170020, 21.0],
            [700025, 6170010.2, 21.0], [700025.15, 6170010.0, 21.0], [700025.15, 6170000, 21.0],
            [700015, 6170000, 21.0],
        ]
    )  # fmt: skip
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "stepped", "--name", "Stepped",
    )  # fmt: skip
    assert code == 0
    project = Tetragon(settings).workspace.load("stepped")
    walls = [e for e in project.elements if e.kind == "wall"]
    # Outline edges under three wall thicknesses (and a metre) are gone.
    assert all(math.dist(w.start, w.end) >= 1000 for w in walls)
    assert check_layout(project)["valid"]


# A 10 x 20 m outline with a slit 600 mm wide and 4 m deep into its east side: the walls
# along the slit would meet at 8.6°, which FreeCAD can't mitre.
SLIT = [(0, 0), (10000, 0), (10000, 9200), (6000, 9500), (10000, 9800), (10000, 20000), (0, 20000)]


def test_the_notes_give_a_roofs_slopes_in_words():
    from tetragon.service import _slopes_in_words

    assert _slopes_in_words({"pitch_deg": 45.0}) == "at 45.0°"
    assert _slopes_in_words({"pitch_deg": 20.0, "profile": [[2.5, 6.9]]}) == "at 70°, then 20.0°"
    cut_flat = {"pitch_deg": 0.0, "profile": [[1.26, 2.182]]}
    assert _slopes_in_words(cut_flat) == "at 60°, flat 2.2 m above the eave"


def test_corners_too_sharp_to_mitre_are_cut_or_filled():
    """A spike along the south edge is cut off, the slit filled in and a wedge's 15° tip cut
    square, each to corners FreeCAD mitres; an outline whose corners all mitre is unchanged."""
    from tetragon.service import _mitred_corners, _unmitred_corners

    square = [(0, 0), (10000, 0), (10000, 20000), (0, 20000)]
    assert _unmitred_corners(square, 360) == []
    assert _mitred_corners(square, 360) == (square, 0.0, 0.0)
    spiked = [(0, 0), (12000, 0), (10000, 210), (10000, 20000), (0, 20000)]
    assert _unmitred_corners(spiked, 360) == [1, 2]  # 2: the spike's side has no centre line
    assert _mitred_corners(spiked, 360) == (
        [(0, 0), (10000, 210), (10000, 20000), (0, 20000)], pytest.approx(1.26), 0.0,
    )  # fmt: skip
    assert _unmitred_corners(SLIT, 360) == [3]
    assert _mitred_corners(SLIT, 360) == (square, 0.0, pytest.approx(1.2))
    wedge = [(0, 0), (30000, 0), (0, 8000)]
    assert _unmitred_corners(wedge, 360) == [1]
    ring, cut, filled = _mitred_corners(wedge, 360)
    assert len(ring) == 4 and _unmitred_corners(ring, 360) == []
    assert math.dist(ring[1], ring[2]) == pytest.approx(1080, abs=2)  # the tip, cut square
    assert (cut, filled) == (pytest.approx(2.23, abs=0.01), 0.0)


def test_an_outline_with_a_slit_makes_a_model_without_it(settings, monkeypatch, capsys):
    router = Router(
        ring=[[700015 + x / 1000, 6170000 + y / 1000, 21.0] for x, y in [*SLIT, SLIT[0]]]
    )
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "slit", "--name", "Slit",
    )  # fmt: skip
    assert code == 0, result
    assert result["walls"] == 12
    note = "Corners of the outline too sharp for mitred walls are cut or filled: 1.2 m² filled in"
    assert result["warnings"] == [note]
    project = Tetragon(settings).workspace.load("slit")
    assert f"{note}." in project.notes
    assert check_layout(project)["valid"]


def test_a_storey_bbr_counts_in_the_roof_is_enclosed_by_it(settings, monkeypatch, capsys):
    """A 1½-storey terrace house: BBR counts two storeys, but the eave stands only 3.2 m up.
    The ground floor takes the height to the roof's underside; the upper storey sits in the
    45° roof, which encloses it: only its party walls (the gables) stand, capped by the roof."""
    import math

    from test_heights import GROUND, NORTH, SOUTH

    def low(x, y):
        if 700015 < x < 700025 and 6169990 < y < 6170030:
            return GROUND + 3.2 + min(x - 700015, 700025 - x)
        return GROUND

    router = Router(neighbours=[SOUTH, NORTH], surface=low)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "cottage", "--name", "Cottage", "--heights", "--storeys", "2",
    )  # fmt: skip
    assert code == 0, result
    assert result["storey_height_source"] == "DHM, top storey in the roof"
    under = 3200 - 200 * math.sqrt(2)  # the roof's underside at the eave
    assert under - 10 < result["storey_height_mm"] <= under
    assert any("stands in the roof" in w for w in result["heights"]["warnings"])
    project = Tetragon(settings).workspace.load("cottage")
    roof = next(e for e in project.elements if e.kind == "roof")
    assert roof.storey == "floor_1" and 0 < roof.eaves_mm < 300
    walls = [e for e in project.elements if e.kind == "wall"]
    upper = [w for w in walls if w.storey == "floor_1"]
    assert len(walls) == 6 and len(upper) == 2
    assert all(w.party_wall and w.cap_by == ["roof"] for w in upper)
    assert "the top storey's floor" not in " ".join(result["heights"]["warnings"])


def test_a_building_that_steps_down_gets_a_part_and_a_roof_each(settings, monkeypatch, capsys):
    """The terrace house's southern 12 m is three storeys under a 40° roof 9 m up; its
    northern 8 m a one-storey annex with a flat roof 4 m up. The outline is cut where the roof
    steps down: the ground floor runs under both, the upper floors only under the main part,
    and each part has its own roof; the annex's is trimmed by the main part's walls above it."""
    import math

    from test_heights import GROUND, NORTH, SOUTH

    def stepped(x, y):
        if not (700015 < x < 700025 and 6169990 < y < 6170030):
            return GROUND
        if 6170012 < y < 6170020:
            return GROUND + 4
        return GROUND + 9 + math.tan(math.radians(40)) * min(x - 700015, 700025 - x)

    router = Router(neighbours=[SOUTH, NORTH], surface=stepped)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "stepped", "--name", "Stepped", "--heights",
    )  # fmt: skip
    assert code == 0, result
    assert any("steps down" in w for w in result["heights"]["warnings"])
    # The result says so too: no roof over the whole outline, a roof per part.
    assert result["roof"]["roof_type"] == "parts"
    notes = Tetragon(settings).workspace.load("stepped").notes
    assert "The roof steps down: 2 parts" in notes and "No roof" not in notes
    annex_part, main_part = result["roof"]["parts"]
    assert (annex_part["storeys"], main_part["storeys"]) == (1, 3)
    assert annex_part["roof"]["pitch_deg"] == 0
    assert main_part["roof"]["roof_type"] == "outline"
    assert annex_part["area_m2"] + main_part["area_m2"] == pytest.approx(200, abs=2)
    project = Tetragon(settings).workspace.load("stepped")
    assert [s.elevation_mm for s in project.storeys] == [0, 3000, 6000]
    slabs = {e.storey: e for e in project.elements if e.kind == "slab"}
    ys = {k: sorted({y for _, y in slab.outline}) for k, slab in slabs.items()}
    assert ys["ground"] == [0, 20000]
    assert ys["floor_1"] == ys["floor_2"] == [0, pytest.approx(12000, abs=400)]
    roofs = {e.id: e for e in project.elements if e.kind == "roof"}
    assert set(roofs) == {"roof", "roof_part_1"}
    annex, main = roofs["roof_part_1"], roofs["roof"]
    assert (annex.storey, annex.pitch_deg) == ("ground", 0)
    assert annex.eaves_mm == pytest.approx(4000, abs=150)
    assert (main.storey, main.eaves_mm) == ("floor_2", pytest.approx(3000, abs=150))
    assert "floor_1_slab" in annex.trim_by and "floor_2_slab" in annex.trim_by
    walls = [e for e in project.elements if e.kind == "wall"]
    assert len([w for w in walls if w.storey == "ground"]) == 6  # long sides split at the step
    capped = {w.id: w.cap_by for w in walls if w.cap_by}
    # The annex's walls are capped by its roof and, where they run under the main part, by
    # the main part's first floor.
    assert {tuple(v) for v in capped.values()} == {("roof_part_1", "floor_1_slab"), ("roof",)}
    assert all(w.storey == "ground" for w in walls if w.cap_by[:1] == ["roof_part_1"])
    assert any(w in annex.trim_by for w in capped if capped[w] == ["roof"])


def test_an_eave_fitted_too_low_for_the_storeys_falls_back_to_geodanmarks(
    settings, monkeypatch, capsys
):
    """Three storeys (BBR) under a roof whose steep lower slope starts 2.5 m up: the fit
    takes that for the eave, too low for three storeys, which would drop the roof. GeoDanmark's
    roof edge stands at 7.8 m; the closest stand-in the storeys fit under is taken from it,
    2.6 m a storey, marked approximate."""
    import math

    from test_heights import GROUND, NORTH, SOUTH

    def low_start(x, y):
        if not (700015 < x < 700025 and 6169990 < y < 6170030):
            return GROUND
        d = min(x - 700015, 700025 - x)
        steep = 1.6 * math.tan(math.radians(70))
        rise = d * math.tan(math.radians(70)) if d <= 1.6 else steep + (d - 1.6) * 0.19
        return GROUND + 2.5 + rise

    edge = GROUND + 7.8
    ring = [[700015, 6170000, edge], [700015, 6170020, edge], [700025, 6170020, edge],
            [700025, 6170000, edge], [700015, 6170000, edge]]  # fmt: skip
    router = Router(neighbours=[SOUTH, NORTH], surface=low_start, ring=ring)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "low", "--name", "Low eave", "--heights",
    )  # fmt: skip
    assert code == 0, result
    assert result["roof"]["approximate"] is True
    assert result["storey_height_mm"] == 2600 and result["storey_height_source"] == "DHM"
    assert any("eave stands too low" in w for w in result["heights"]["warnings"])
    assert not any(w.startswith("No roof") for w in result["heights"]["warnings"])


def test_a_low_band_round_a_tall_core_falls_back_to_the_scans_upper_level(
    settings, monkeypatch, capsys
):
    """Four storeys (BBR) under a building whose scan has a band 1.5 m wide at 6.8 m round a
    core 15 m up: the eave is fitted to the band, far too low for four storeys, and no stand-in
    from that eave fits them. A flat roof at the scan's upper level, the core's, holds them:
    it stands in, marked approximate, rather than no roof at all."""
    from test_heights import GROUND, NORTH, SOUTH

    def banded(x, y):
        if not (700015 < x < 700025 and 6169990 < y < 6170030):
            return GROUND
        d = min(x - 700015, 700025 - x)
        return GROUND + (6.8 if d < 1.5 else 15.0)

    router = Router(neighbours=[SOUTH, NORTH], surface=banded, storeys=4)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "banded", "--name", "Banded", "--heights",
    )  # fmt: skip
    assert code == 0, result
    assert result["storeys"] == 4
    assert result["roof"] is not None and result["roof"]["approximate"] is True
    assert result["heights"]["eave_height_m"] == pytest.approx(15.0, abs=0.3)
    assert 3400 <= result["storey_height_mm"] <= 3800
    assert any("percentile" in w for w in result["heights"]["warnings"])
    assert not any(w.startswith(("No roof:", "No roof,")) for w in result["heights"]["warnings"])


def test_without_a_bbr_storey_count_the_dhm_eave_counts_the_storeys(settings, monkeypatch, capsys):
    """BBR has no storey count for the terrace house. With --heights, its eave 9 m up holds
    three storeys at about 3 m each, said in a warning; without, it asks for --storeys."""
    from test_heights import NORTH, SOUTH, gable

    router = Router(neighbours=[SOUTH, NORTH], surface=gable, storeys=None)
    code, result = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "counted", "--name", "Counted", "--heights",
    )  # fmt: skip
    assert code == 0, result
    assert result["storeys"] == 3 and result["storey_height_mm"] == 3000
    assert any("BBR has no storey count: 3" in w for w in result["heights"]["warnings"])
    assert "3 storeys (DHM eave at about 3 m a storey)" in (
        Tetragon(settings).workspace.load("counted").notes
    )
    code, error = run_cli(
        monkeypatch, capsys, router, "--workspace", str(settings.workspace), "outline-project",
        DAR_ID, "uncounted", "--name", "Uncounted",
    )  # fmt: skip
    assert code == 1 and "pass --storeys" in error["error"]


def test_view_skraafoto_passes_its_schema(settings):
    """view_skraafoto over MCP, the catalogue and image tiles answered by the test router,
    through the SDK's own output validation."""
    import asyncio

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.server import create_server

    item = camera_item(
        "2025_84_40_1_0001_00000001_100mm", "skraafotos2025", "nadir", (700000, 6170000, 1000), "t"
    )
    server = create_server(service_with(settings, Router(items={item["id"]: item})))

    async def call():
        async with create_connected_server_and_client_session(server._mcp_server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            return tools, await client.call_tool("view_skraafoto", {
                "collection": "skraafotos2025", "item_id": item["id"], "easting": 700020,
                "northing": 6170010, "height_m": 3})  # fmt: skip

    tools, view = asyncio.run(call())
    assert not view.isError, view.content
    assert view.structuredContent == json.loads(view.content[0].text)
    assert tools["view_skraafoto"].outputSchema["type"] == "object"
    assert view.structuredContent["direction"] == "nadir" and view.structuredContent["image"]


def _mcp_calls(service, *calls):
    """Each (tool, arguments) over MCP, through the SDK's own output validation."""
    import asyncio

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.server import create_server

    server = create_server(service)

    async def run():
        async with create_connected_server_and_client_session(server._mcp_server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            return tools, [await client.call_tool(name, args) for name, args in calls]

    tools, results = asyncio.run(run())
    for (name, _), result in zip(calls, results, strict=True):
        assert not result.isError, (name, result.content)
        assert tools[name].outputSchema["type"] == "object"
        assert result.structuredContent == json.loads(result.content[0].text)
    return [r.structuredContent for r in results]


def test_the_site_reads_pass_their_schemas(settings):
    """site_overview, site_planning and building_heights over MCP, the registers and the DHM
    answered by the test router: a gable between two neighbours, then bare ground, where the
    roof heights come back null."""
    from test_heights import NORTH, SOUTH, gable

    service = service_with(settings, Router(neighbours=[SOUTH, NORTH], surface=gable))
    site, plans, heights = _mcp_calls(
        service,
        ("site_overview", {"dar_id": DAR_ID, "radius_m": 40}),
        ("site_planning", {"dar_id": DAR_ID}),
        ("building_heights", {"dar_id": DAR_ID}),
    )
    assert site["address"]["dar_id"] == DAR_ID and site["bbr"] and site["outlines"]
    assert [p["number"] for p in plans["local_plans"]] == ["123"]
    assert heights["ground_z"] == 5.0 and heights["ridge_z"] and heights["party_edges"]
    (bare,) = _mcp_calls(service_with(settings, Router()), ("building_heights", {"dar_id": DAR_ID}))
    assert bare["ridge_z"] is None and bare["roof_suggestion"] is None and bare["warnings"]


def test_the_dhm_part_reads_pass_their_schemas(settings):
    """tower_from_dhm, courtyard_from_dhm and wing_roofs_from_dhm over MCP, the outline and
    the DHM answered by the test router: test_dhm_parts' block (a tower over its west end, an
    open courtyard), moved onto the map; the tower also in a georeferenced project's
    millimetres."""
    from test_dhm_parts import block
    from test_heights import GROUND

    from tetragon.models import Project

    e0, n0 = 700000, 6170000
    ring = [[e0 + x, n0 + y, 15.0] for x, y in ((10, 10), (10, 30), (50, 30), (50, 10), (10, 10))]
    router = Router(ring=ring, surface=lambda x, y: block(x - e0, y - n0))
    service = service_with(settings, router)
    site = {"origin_easting_m": e0, "origin_northing_m": n0, "origin_elevation_m": 3.0}
    service.workspace.save(Project.model_validate(
        {"id": "p", "name": "Tower", "site": site, "storeys": [], "elements": []}))  # fmt: skip
    west = [[e0 + 10, n0 + 10], [e0 + 10, n0 + 30], [e0 + 25, n0 + 30], [e0 + 25, n0 + 10]]
    tower, courts, wings = _mcp_calls(
        service,
        ("tower_from_dhm", {"dar_id": DAR_ID, "band_m": 2.0, "project_id": "p"}),
        ("courtyard_from_dhm", {"dar_id": DAR_ID}),
        ("wing_roofs_from_dhm", {"wings": [{"name": "west", "ring": west}]}),
    )
    # The router's terrain stands at test_heights' GROUND (5 m).
    assert (tower["top_z"], tower["ground_z"], tower["height_m"]) == (45.0, GROUND, 40.0)
    # The spire's band in millimetres from the project's origin; on the map it lies within a
    # 0.4 m cell of the block's (15, 20), the router's cells meeting the block off its edges.
    band, model = tower["bands"][0], tower["model"][0]
    assert band["centre"] == pytest.approx([e0 + 15, n0 + 20], abs=0.4)
    assert model["centre_mm"] == [round((band["centre"][0] - e0) * 1000),
                                  round((band["centre"][1] - n0) * 1000)]  # fmt: skip
    (court,) = courts["courtyards"]
    assert court["area_m2"] == pytest.approx(100, abs=0.5)
    (wing,) = wings["wings"]
    assert wing["name"] == "west" and wing["ground_z"] == GROUND


def test_site_and_outline_project_degrade_cleanly_when_dataforsyningen_rejects_token(settings):
    """Expired or rejected Dataforsyningen WMS/Skråfoto tokens must warn rather than abort
    Datafordeler DAR/BBR/GeoDanmark site reads or outline_project creation."""
    router = Router()
    original = router.__call__

    def handler(request):
        if request.url.host.endswith("dataforsyningen.dk"):
            return httpx.Response(401, text="credential rejected")
        return original(request)

    service = service_with(settings, handler)
    site = service.site(DAR_ID, radius_m=40)
    assert site["address"]["dar_id"] == DAR_ID
    assert site["bbr"] and site["outlines"]
    assert "basis" not in site["maps"]
    assert site["skraafoto"] == []
    assert len(site["warnings"]) == 2

    created = service.outline_project(DAR_ID, "resilient-case", "Resilient Case")
    assert created["project_id"] == "resilient-case"
    assert created["storeys"] == 3
    assert any("Dataforsyningen site map unavailable" in w for w in created.get("warnings", []))
