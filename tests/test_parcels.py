import json
import sys

import httpx
import pytest

from tetragon.config import Settings
from tetragon.coordinates import model_to_map
from tetragon.models import Project, Site
from tetragon.providers import DanishData, ProviderError
from tetragon.service import Tetragon

KEY = "fixture-secret-not-real"
DAR_ID = "00000000-0000-4000-8000-0000000000da"


def member(fid, number, geometry, area=None):
    extra = f"<mat:registreretAreal>{area}</mat:registreretAreal>" if area else ""
    return f"""<wfs:member><mat:Jordstykke_Gaeldende gml:id="J.{fid}">
      <mat:id.lokalId>{fid}</mat:id.lokalId><mat:matrikelnummer>{number}</mat:matrikelnummer>
      <mat:ejerlavskode>9999</mat:ejerlavskode><mat:kommunekode>0147</mat:kommunekode>{extra}
      <mat:geometri>{geometry}</mat:geometri></mat:Jordstykke_Gaeldende></wfs:member>"""


def polygon(exterior, *holes):
    def ring(points):
        closed = [*points, points[0]]
        return " ".join(f"{x} {y}" for x, y in closed)

    inner = "".join(
        f"<gml:interior><gml:LinearRing><gml:posList>{ring(h)}</gml:posList>"
        "</gml:LinearRing></gml:interior>"
        for h in holes
    )
    return (
        '<gml:Polygon srsName="urn:ogc:def:crs:EPSG::25832"><gml:exterior><gml:LinearRing>'
        f"<gml:posList>{ring(exterior)}</gml:posList></gml:LinearRing></gml:exterior>{inner}"
        "</gml:Polygon>"
    )


OWN = [(700010, 6170000), (700030, 6170000), (700030, 6170025), (700010, 6170025)]
COURT = [(700015, 6170005), (700020, 6170005), (700020, 6170010)]
SPLIT = ([(700030, 6170000), (700040, 6170000), (700040, 6170010)],
         [(700045, 6170000), (700050, 6170000), (700050, 6170010)])  # fmt: skip
COLLECTION = f"""<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0"
  xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:mat="http://data.gov.dk/schemas/matrikel/1"
  numberMatched="3" numberReturned="3">
{member("100000001", "1a", polygon(OWN, COURT), area=418)}
{
    member(
        "100027708",
        "1b",
        "<gml:MultiSurface><gml:surfaceMember>"
        + polygon(SPLIT[0])
        + "</gml:surfaceMember><gml:surfaceMember>"
        + polygon(SPLIT[1])
        + "</gml:surfaceMember></gml:MultiSurface>",
    )
}
{member("100027709", "1c", "")}
</wfs:FeatureCollection>"""
ERROR = (
    '<?xml version="1.0"?><ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/1.1">'
    f"<ows:Exception><ows:ExceptionText>bad request {KEY}</ows:ExceptionText></ows:Exception>"
    "</ows:ExceptionReport>"
)


class Router:
    def __init__(self, body=COLLECTION):
        self.body, self.seen = body, []

    def __call__(self, request):
        self.seen.append(request)
        url = request.url
        if url.host == "wfs.datafordeler.dk":
            assert url.path == "/MATRIKLEN2/MatGaeldendeOgForeloebigWFS/1.0.0/WFS"
            assert (
                url.params["apikey"] == KEY
                and url.params["typeNames"] == "mat:Jordstykke_Gaeldende"
            )
            return httpx.Response(200, text=self.body)
        if url.host == "graphql.datafordeler.dk":
            query = json.loads(request.content)["query"]
            if "DAR_Husnummer" in query:
                nodes = [{
                    "id_lokalId": DAR_ID, "adgangsadressebetegnelse": "Vej 4, 1961 By",
                    "status": "3", "adgangspunkt": "p1", "adgangTilBygning": None,
                    "jordstykke": "100000001", "geoDanmarkBygning": None,
                }]  # fmt: skip
                entity = "DAR_Husnummer"
            else:
                nodes = [
                    {"id_lokalId": "p1", "position": {"crs": 25832, "wkt": "POINT(700020 6170010)"}}
                ]
                entity = "DAR_Adressepunkt"
            page = {"nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}
            return httpx.Response(200, json={"data": {entity: page}})
        raise AssertionError(f"unexpected {url}")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", KEY)
    return Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds")


def test_parcels_parse_polygons_holes_and_multisurfaces(settings):
    router = Router()
    result = DanishData(settings, httpx.MockTransport(router)).parcels(
        [700000, 6169990, 700060, 6170040], limit=10
    )
    params = router.seen[0].url.params
    assert params["bbox"].endswith(",urn:ogc:def:crs:EPSG::25832") and params["count"] == "10"
    own, split = result["features"]  # the parcel without geometry is skipped
    assert (own["id"], own["matrikelnummer"], own["ejerlavskode"]) == ("100000001", "1a", "9999")
    assert own["registered_area_m2"] == 418 and split["registered_area_m2"] is None
    assert own["polygons"] == [
        {"exterior": [list(map(float, p)) for p in OWN],
         "holes": [[list(map(float, p)) for p in COURT]]},
    ]  # fmt: skip
    assert [len(p["exterior"]) for p in split["polygons"]] == [3, 3]
    provenance = result["provenance"]
    assert provenance["number_matched"] == 3 and "landinspektør" in provenance["note"]


def test_parcel_errors_never_carry_the_key(settings):
    for body, message in ((ERROR, "error instead of parcels"), ("<not xml", "unreadable XML")):
        with pytest.raises(ProviderError, match=message) as error:
            DanishData(settings, httpx.MockTransport(Router(body))).parcels(
                [700000, 6169990, 700060, 6170040]
            )
        assert KEY not in str(error.value)
    with pytest.raises(ValueError):
        DanishData(settings).parcels([700000, 6169990, 700060, 6170040], limit=0)


def test_parcels_flag_the_address_parcel_and_convert_to_project_mm(settings, monkeypatch, capsys):
    service = Tetragon(settings)
    service.workspace.save(
        Project(
            id="p",
            name="P",
            site=Site(
                origin_easting_m=700010,
                origin_northing_m=6170000,
                north_angle_deg=30,
                dar_id=DAR_ID,
                parcel_id="100000001",
            ),
        )
    )
    monkeypatch.setattr(
        "tetragon.service.DanishData", lambda s: DanishData(s, httpx.MockTransport(Router()))
    )
    from tetragon.cli import main

    monkeypatch.setattr(
        sys,
        "argv",
        ["tetragon", "--workspace", str(settings.workspace), "parcels", "--project", "p"],
    )
    assert main() == 0
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    result = json.loads(out.out)
    assert result["address_parcel"] == "100000001"
    first = result["parcels"][0]
    assert first["is_address_parcel"] and not result["parcels"][1]["is_address_parcel"]
    site = service.workspace.load("p").site
    for (x, y), (e, n) in zip(
        first["polygons_local_mm"][0]["exterior"], first["polygons"][0]["exterior"], strict=True
    ):
        back = model_to_map(site, (x, y, 0))
        assert back[:2] == [pytest.approx(e, abs=0.001), pytest.approx(n, abs=0.001)]
    # Without a project there are no local coordinates.
    plain = Tetragon(settings)
    plain.data = DanishData(settings, httpx.MockTransport(Router()))
    rows = plain.parcels(DAR_ID)["parcels"]
    assert rows[0]["is_address_parcel"] and "polygons_local_mm" not in rows[0]
    with pytest.raises(ValueError, match="10–500"):
        plain.parcels(DAR_ID, radius_m=5)
    plain.workspace.save(Project(id="bare", name="Bare"))
    with pytest.raises(ValueError, match="no origin"):
        plain.parcels(project_id="bare")


async def test_site_parcels_passes_its_output_schema(settings):
    """site_parcels over MCP through Matriklen's real query (answered by the router): typed
    structured content equal to its text, through the SDK's output validation."""
    from mcp.shared.memory import create_connected_server_and_client_session

    from tetragon.server import create_server

    service = Tetragon(settings)
    service.data = DanishData(settings, httpx.MockTransport(Router()))
    server = create_server(service)
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert tools["site_parcels"].outputSchema["type"] == "object"
        result = await client.call_tool("site_parcels", {"dar_id": DAR_ID})
    assert not result.isError, result.content
    assert result.structuredContent == json.loads(result.content[0].text)
    assert result.structuredContent["parcels"][0]["is_address_parcel"]
    assert KEY not in result.content[0].text
