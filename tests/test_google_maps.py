import json
import sys

import httpx
import pytest

from tetragon.config import Settings
from tetragon.geodesy import azimuth_deg, from_utm32, to_utm32
from tetragon.google_maps import TERMS, GoogleMaps
from tetragon.providers import ProviderError
from tetragon.service import Tetragon

KEY = "fixture-google-key-not-real"
JPEG = b"\xff\xd8\xff\xe0 street view"
# ETRS89 → EPSG:25832 from Dataforsyningen's transformation service (webproj, 2026-12-06).
REFERENCE = {
    (55.6761, 12.5683): (724351.928637642, 6175804.02212861),
    (56.0, 9.0): (500000.0, 6206079.587128013),
    (54.9, 8.1): (442286.02754629997, 6084034.4801585255),
    (57.7, 10.6): (595359.0830357071, 6396436.574711259),
    (55.1, 15.1): (888982.3411151072, 6122928.563989489),
}
TARGET = (724351.93, 6175804.02)


def test_utm32_matches_the_national_transformation_service():
    for (lat, lon), (easting, northing) in REFERENCE.items():
        e, n = to_utm32(lat, lon)
        assert (e, n) == (pytest.approx(easting, abs=0.002), pytest.approx(northing, abs=0.002))
        back = from_utm32(easting, northing)
        assert back == (pytest.approx(lat, abs=2e-8), pytest.approx(lon, abs=2e-8))
    # Grid north is about 3° east of true north in Copenhagen.
    north = from_utm32(TARGET[0], TARGET[1] + 100)
    assert azimuth_deg(from_utm32(*TARGET), north) == pytest.approx(2.94, abs=0.01)
    with pytest.raises(ValueError):
        to_utm32(float("nan"), 9)
    with pytest.raises(ValueError):
        to_utm32(85, 9)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_GOOGLE_MAPS_API_KEY", KEY)
    return Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")


class Google:
    """MockTransport handler for maps.googleapis.com."""

    def __init__(self, pano=(55.67592, 12.56826), status="OK", image=JPEG, code=200):
        self.pano, self.status, self.image, self.code = pano, status, image, code
        self.seen = []

    def __call__(self, request):
        self.seen.append(request)
        url = request.url
        assert url.host == "maps.googleapis.com" and url.params["key"] == KEY
        if self.code != 200:
            return httpx.Response(self.code, text=f"denied for key {KEY}")
        if url.path == "/maps/api/streetview/metadata":
            if self.status != "OK":
                return httpx.Response(200, json={"status": self.status, "error_message": KEY})
            lat, lng = self.pano
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "pano_id": "CAoSLEFGMVFpcE1",
                    "location": {"lat": lat, "lng": lng},
                    "date": "2026-05",
                    "copyright": "© Google",
                },
            )
        if url.path == "/maps/api/streetview":
            return httpx.Response(200, content=self.image)
        if url.path == "/maps/api/geocode/json":
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {
                            "formatted_address": "Rådhuspladsen 1, 1550 København",
                            "geometry": {
                                "location": {"lat": 55.6761, "lng": 12.5683},
                                "location_type": "ROOFTOP",
                            },
                            "place_id": "abc",
                            "types": ["street_address"],
                        },
                        {
                            "formatted_address": "Somewhere else",
                            "geometry": {"location": {"lat": 48.85, "lng": 2.35}},
                        },
                        {"formatted_address": "No geometry"},
                    ],
                },
            )
        raise AssertionError(f"unexpected {url}")


def service_with(settings, google):
    service = Tetragon(settings)
    service.maps = GoogleMaps(settings, httpx.MockTransport(google))
    return service


def test_metadata_image_and_geocode_requests(settings):
    google = Google()
    maps = GoogleMaps(settings, httpx.MockTransport(google))
    pano = maps.streetview_metadata(55.6761, 12.5683, radius_m=30)
    assert pano == {
        "pano_id": "CAoSLEFGMVFpcE1",
        "latitude": 55.67592,
        "longitude": 12.56826,
        "date": "2026-05",
        "copyright": "© Google",
    }
    params = google.seen[0].url.params
    assert (params["location"], params["radius"], params["source"]) == (
        "55.6761000,12.5683000", "30", "outdoor",
    )  # fmt: skip
    assert maps.streetview_image("CAoSLEFGMVFpcE1", 370, 5, 45, 320) == JPEG
    params = google.seen[1].url.params
    assert (params["heading"], params["pitch"], params["fov"], params["size"]) == (
        "10.00", "5.00", "45.0", "320x320",
    )  # fmt: skip
    assert params["return_error_code"] == "true"
    found = maps.geocode("Rådhuspladsen 1", region="dk")
    assert [r["address"] for r in found["results"]] == [
        "Rådhuspladsen 1, 1550 København", "Somewhere else",
    ]  # fmt: skip
    assert google.seen[2].url.params["region"] == "dk"
    assert KEY not in json.dumps(found)


def test_no_panorama_bad_input_and_errors_never_carry_the_key(settings):
    maps = GoogleMaps(settings, httpx.MockTransport(Google(status="ZERO_RESULTS")))
    assert maps.streetview_metadata(55.6761, 12.5683) is None
    for google, message in (
        (Google(status="REQUEST_DENIED"), "REQUEST_DENIED"),
        (Google(code=403), "HTTP 403"),
        (Google(code=302), "HTTP 302"),
    ):
        with pytest.raises(ProviderError, match=message) as error:
            GoogleMaps(settings, httpx.MockTransport(google)).streetview_metadata(55.6, 12.5)
        assert KEY not in str(error.value)
    with pytest.raises(ProviderError, match="JPEG"):
        GoogleMaps(settings, httpx.MockTransport(Google(image=b"<html>"))).streetview_image(
            "abc", 0
        )
    for bad in (
        lambda: maps.streetview_metadata(55.6, 12.5, radius_m=0),
        lambda: maps.streetview_image("../x", 0),
        lambda: maps.streetview_image("abc", 0, pitch_deg=95),
        lambda: maps.streetview_image("abc", 0, size_px=2048),
        lambda: maps.geocode("x"),
        lambda: maps.geocode("Main Street", region="denmark"),
    ):
        with pytest.raises(ValueError):
            bad()


def test_a_missing_key_says_how_to_configure_it(tmp_path, monkeypatch):
    monkeypatch.delenv("TETRAGON_GOOGLE_MAPS_API_KEY", raising=False)
    settings = Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")
    with pytest.raises(ValueError, match="configure-key google_maps"):
        GoogleMaps(settings).streetview_metadata(55.6, 12.5)
    report = settings.status()
    assert report["optional_providers"] == {"google_maps": "not configured"}
    assert not any("google" in w for w in report["warnings"])
    assert set(report["providers"]) == {"datafordeler", "dataforsyningen"}


def test_street_view_turns_the_nearest_panorama_toward_the_target(settings):
    google = Google()
    service = service_with(settings, google)
    view = service.street_view(*TARGET, height_m=12)
    camera = google.seen[0].url.params["location"]
    lat, lon = from_utm32(*TARGET)
    assert camera == f"{lat:.7f},{lon:.7f}"
    cam_e, cam_n = to_utm32(55.67592, 12.56826)
    assert view["camera"] == {"easting": round(cam_e, 2), "northing": round(cam_n, 2)}
    assert view["distance_m"] == pytest.approx(20.2, abs=0.2)
    image = google.seen[1].url.params
    assert float(image["heading"]) == pytest.approx(
        azimuth_deg((55.67592, 12.56826), (lat, lon)), abs=0.01
    )
    assert view["pitch_deg"] == pytest.approx(25.2, abs=0.3)  # atan(9.5 / 20.2)
    assert open(view["image"], "rb").read() == JPEG
    assert view["terms"] == TERMS and "reference only" in TERMS
    assert view["source"] == "Google Street View" and "photo sphere" not in view["note"]
    assert KEY not in json.dumps(view)
    service.street_view(*TARGET, from_easting=TARGET[0] - 30, from_northing=TARGET[1])
    lat, lon = from_utm32(TARGET[0] - 30, TARGET[1])
    assert google.seen[2].url.params["location"] == f"{lat:.7f},{lon:.7f}"
    with pytest.raises(ValueError, match="both"):
        service.street_view(*TARGET, from_easting=1.0)
    empty = service_with(settings, Google(status="ZERO_RESULTS"))
    with pytest.raises(ValueError, match="No outdoor Street View panorama within 50 m"):
        empty.street_view(*TARGET)


def test_geocode_adds_utm_inside_denmark_and_cli_contract(settings, monkeypatch, capsys):
    google = Google()
    found = service_with(settings, google).geocode("Rådhuspladsen 1")
    copenhagen, paris = found["results"]
    assert (copenhagen["easting"], copenhagen["northing"]) == (724351.93, 6175804.02)
    assert "easting" not in paris
    monkeypatch.setattr(
        "tetragon.service.GoogleMaps", lambda s: GoogleMaps(s, httpx.MockTransport(google))
    )
    from tetragon.cli import main

    monkeypatch.setattr(
        sys, "argv",
        ["tetragon", "--workspace", str(settings.workspace), "street-view",
         "--easting", str(TARGET[0]), "--northing", str(TARGET[1]), "--fov", "40"],
    )  # fmt: skip
    assert main() == 0
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    result = json.loads(out.out)
    assert result["fov_deg"] == 40 and result["image"].endswith(".jpg")
    monkeypatch.setattr(
        sys,
        "argv",
        ["tetragon", "--workspace", str(settings.workspace), "geocode", "Rådhuspladsen 1"],
    )
    assert main() == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["results"][0]["easting"] == 724351.93
    assert KEY not in out.out + out.err


def test_configure_key_accepts_google_maps(tmp_path, monkeypatch, capsys):
    source = tmp_path / "google.key"
    source.write_text("from-file-google-key\n")
    source.chmod(0o600)
    keys = tmp_path / "keys"
    monkeypatch.setenv("TETRAGON_CREDENTIALS_DIR", str(keys))
    monkeypatch.delenv("TETRAGON_GOOGLE_MAPS_API_KEY", raising=False)
    monkeypatch.setattr(
        sys, "argv", ["tetragon", "configure-key", "google_maps", "--from-file", str(source)]
    )
    from tetragon.cli import main

    assert main() == 0
    assert "from-file-google-key" not in capsys.readouterr().out
    assert (keys / "google_maps.key").stat().st_mode & 0o077 == 0
    assert Settings(credentials_dir=keys).credential("google_maps") == "from-file-google-key"


def test_a_users_photo_sphere_is_named_and_flagged(settings):
    google = Google()
    original = google.__call__

    def handler(request):
        response = original(request)
        if request.url.path.endswith("/metadata"):
            data = response.json()
            data["copyright"] = "© A Visitor"
            return httpx.Response(200, json=data)
        return response

    service = Tetragon(settings)
    service.maps = GoogleMaps(settings, httpx.MockTransport(handler))
    view = service.street_view(*TARGET)
    assert view["source"] == "user photo sphere"
    assert "from_easting/from_northing on the street" in view["note"]


def test_the_google_tools_pass_their_schemas(settings):
    """geocode_address and view_street_view over MCP, Google answered by the mock transport,
    through the SDK's own output validation."""
    import asyncio

    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.server import create_server

    server = create_server(service_with(settings, Google()))

    async def calls():
        async with create_connected_server_and_client_session(server._mcp_server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            found = await client.call_tool("geocode_address", {"address": "Rådhuspladsen 1"})
            view = await client.call_tool(
                "view_street_view", {"easting": TARGET[0], "northing": TARGET[1]}
            )
            return tools, found, view

    tools, found, view = asyncio.run(calls())
    for result in (found, view):
        assert not result.isError, result.content
        assert result.structuredContent == json.loads(result.content[0].text)
    assert tools["geocode_address"].outputSchema and tools["view_street_view"].outputSchema
    assert found.structuredContent["results"][0]["easting"] == 724351.93
    assert view.structuredContent["source"] == "Google Street View"
    assert KEY not in json.dumps(view.structuredContent)


def test_streetview_accepts_dotted_business_pano_id_and_rejects_traversal(settings):
    google = Google()
    original = google.__call__

    def handler(request):
        response = original(request)
        if request.url.path.endswith("/metadata"):
            data = response.json()
            data["pano_id"] = "CAoSFkNJSE0wb2dLRUlDQWdJRDRvdlRBVVE."
            data["copyright"] = "© Business View Denmark"
            return httpx.Response(200, json=data)
        return response

    maps = GoogleMaps(settings, httpx.MockTransport(handler))
    service = Tetragon(settings)
    service.maps = maps
    view = service.street_view(*TARGET)
    assert view["pano_id"] == "CAoSFkNJSE0wb2dLRUlDQWdJRDRvdlRBVVE."
    for bad in ("..secret", ".leading", "a/b", "id&key=x", ""):
        with pytest.raises(ValueError, match="Invalid panorama ID"):
            maps.streetview_image(bad, 0.0)
