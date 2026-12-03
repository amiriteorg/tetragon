import json

import httpx
import pytest

from tetragon.config import Settings
from tetragon.providers import DanishData, ProviderError, redact_payload


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", "fixture-secret-not-real")
    monkeypatch.setenv("TETRAGON_DATAFORSYNINGEN_TOKEN", "fixture-token-not-real")
    return Settings(credentials_dir=tmp_path)


def test_graphql_auth_paging_and_escaping(settings):
    seen = []

    def handler(request):
        seen.append(request)
        assert request.url.host == "graphql.datafordeler.dk"
        assert request.url.params["apiKey"] == "fixture-secret-not-real"
        query = json.loads(request.content)["query"]
        assert "first:20" in query and "virkningstid" in query and "registreringstid" in query
        assert 'startsWith:"Road \\"quoted\\""' in query
        return httpx.Response(
            200,
            json={
                "data": {
                    "DAR_Husnummer": {
                        "nodes": [],
                        "pageInfo": {"hasNextPage": True, "endCursor": "next"},
                    }
                }
            },
        )

    result = DanishData(settings, httpx.MockTransport(handler)).search_address('Road "quoted"')
    assert result["has_more"] and result["next_cursor"] == "next"
    assert "fixture-secret" not in json.dumps(result)


@pytest.mark.parametrize("status", [301, 401, 403, 410, 429, 500])
def test_errors_never_leak_credential(settings, status):
    provider = DanishData(
        settings,
        httpx.MockTransport(
            lambda request: httpx.Response(status, json={"error": str(request.url)})
        ),
    )
    with pytest.raises(ProviderError) as e:
        provider.search_address("Testvej")
    assert "fixture-secret" not in str(e.value)
    assert str(status) in str(e.value)


def test_token_redacted_from_returned_links(settings):
    def handler(r):
        assert r.url.path == "/rest/skraafoto_api/v2/search"
        assert r.headers["token"] == "fixture-token-not-real"
        assert "token" not in r.url.params
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"href": "https://example.test/?token=fixture-token-not-real"}],
            },
        )

    transport = httpx.MockTransport(handler)
    result = DanishData(settings, transport).skraafoto([724000, 6170000, 724100, 6170100])
    assert "fixture-token" not in json.dumps(result)


def test_coordinate_order_rejected(settings):
    with pytest.raises(ValueError):
        DanishData(settings).skraafoto([6170000, 724000, 6170100, 724100])


def test_credentials_file_permissions(tmp_path, monkeypatch):
    monkeypatch.delenv("TETRAGON_DATAFORDELER_API_KEY", raising=False)
    p = tmp_path / "datafordeler.key"
    p.write_text("fixture")
    p.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        Settings(credentials_dir=tmp_path).credential("datafordeler")
    p.chmod(0o600)
    assert Settings(credentials_dir=tmp_path).credential("datafordeler") == "fixture"


def test_urlencoded_keys_and_provider_returned_tokens_redacted():
    payload = {
        "href": "https://example.test/image?apiKey=fixture%2B%2F%3D&id=42",
        "links": ["https://example.test/?token=another-token"],
        "token": "another-token",
    }
    result = redact_payload(payload, "fixture+/=")
    assert result["href"] == "https://example.test/image?id=42"
    assert result["links"] == ["https://example.test/"]
    assert "another-token" not in str(result)
