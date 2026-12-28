"""Fixed-host, read-only Danish data adapters. Every response carries retrieval provenance."""

from __future__ import annotations

import html
import io
import json
import logging
import math
import re
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlsplit, urlunsplit

import httpx

from tetragon.config import Settings

# httpx logs every request URL at INFO, and the MCP server logs at INFO. Datafordeler and
# Dataforsyningen WMS keys travel in the query string, so request logging stays off in any
# process that imports the providers.
for _logger in ("httpx", "httpcore"):
    logging.getLogger(_logger).setLevel(logging.WARNING)

SKRAAFOTO_API = "https://api.dataforsyningen.dk/rest/skraafoto_api/v2"
SKRAAFOTO_CDN = "skraafoto-cdn.dataforsyningen.dk"
GEODANMARK_WFS = "https://wfs.datafordeler.dk/GEODKV/GEODKV_WFS/1.0.0/WFS"
MATRIKEL_WFS = "https://wfs.datafordeler.dk/MATRIKLEN2/MatGaeldendeOgForeloebigWFS/1.0.0/WFS"
GML = {
    "wfs": "http://www.opengis.net/wfs/2.0",
    "gml": "http://www.opengis.net/gml/3.2",
    "mat": "http://data.gov.dk/schemas/matrikel/1",
}
PARCEL_NOTE = (
    "Cadastral parcels (jordstykker) from Matriklen. The map boundary is the registered "
    "matrikelskel; only a licensed surveyor (landinspektør) fixes a legal boundary on site."
)
DHM_WCS = "https://wcs.datafordeler.dk/DHMNedboer/dhm_wcs/1.0.0/WCS"
# Danmarks Højdemodel coverages: the surface model (roofs, trees) and the terrain model.
DHM_COVERAGES = {"surface": "dhm_overflade", "terrain": "dhm_terraen"}
IMAGE_SIGNATURES = {
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpeg": (b"\xff\xd8\xff",),
    "tiff": (b"II*\x00", b"MM\x00*"),
}
EPSG_25832_URN = "urn:ogc:def:crs:EPSG::25832"
# Plandata.dk's open WFS (no key): adopted local plans and municipal plan framework areas.
PLANDATA_WFS = "https://geoserver.plandata.dk/geoserver/wfs"
PLAN_LAYERS = {
    "local_plans": "pdk:theme_pdk_lokalplan_vedtaget",
    "municipal_frameworks": "pdk:theme_pdk_kommuneplanramme_vedtaget_v",
}
PLAN_NOTE = (
    "Plandata.dk's register of adopted plans; the plan's own text (doklink) governs, and a "
    "register field left empty means the plan sets it in its text or not at all"
)
COLLECTION_ID = re.compile(r"skraafotos[0-9]{4}")
ITEM_ID = re.compile(r"[0-9]{4}(?:_[0-9]{1,8}){5}(?:_[0-9]{1,4}mm)?")
MAP_LAYERS = {
    # name: (provider, fixed WMS endpoint, layer, image format, query key parameter)
    "basis": (
        "dataforsyningen",
        "https://api.dataforsyningen.dk/wms/forvaltning2",
        "basis_kort",
        "png",
        "token",
    ),
    "ortho": (
        "datafordeler",
        "https://wms.datafordeler.dk/GeoDanmarkOrto/orto_foraar/1.0.0/WMS",
        "orto_foraar",
        "jpeg",
        "apikey",
    ),
}
VIEW_NOTE = (
    "Approximate projection, not rectified: the point is projected with the published camera "
    "model and the photo is cropped around it. Pixels are not measurements."
)


class ProviderError(RuntimeError):
    pass


class QueryRejected(ProviderError):
    """The service answered, but refused the query: its fields, its filter or its cursor."""


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _danish_bbox(bbox, max_axis_m: float):
    if len(bbox) != 4 or not all(_finite(v) for v in bbox):
        raise ValueError("bbox must contain four EPSG:25832 coordinates in metres")
    x1, y1, x2, y2 = bbox
    if not (100000 <= x1 < x2 <= 1000000 and 6000000 <= y1 < y2 <= 6500000):
        raise ValueError("Invalid Danish EPSG:25832 bounding box")
    if x2 - x1 > max_axis_m or y2 - y1 > max_axis_m:
        raise ValueError(f"Bounding box is limited to {max_axis_m:g} m per axis")
    return [float(v) for v in bbox]


def _contains(geometry, x, y) -> bool:
    """Whether a GeoJSON Polygon or MultiPolygon contains the point (holes excluded)."""

    def inside(ring):
        hit = False
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                hit = not hit
        return hit

    kind, coordinates = geometry.get("type"), geometry.get("coordinates") or []
    polygons = [coordinates] if kind == "Polygon" else coordinates if kind == "MultiPolygon" else []
    for polygon in polygons:
        rings = [[tuple(p[:2]) for p in ring] for ring in polygon]
        if rings and inside(rings[0]) and not any(inside(hole) for hole in rings[1:]):
            return True
    return False


def _plan_date(value):
    """Plandata's yyyymmdd integer as an ISO date, or None."""
    text = str(value or "")
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if len(text) == 8 and text.isdigit() else None


def _cdn_url(data_url) -> str:
    """Accept only the official Skråfoto CDN TIFF path; never an arbitrary URL."""
    parts = urlsplit(data_url) if isinstance(data_url, str) else None
    if (
        parts is None
        or len(data_url) > 2048
        or parts.scheme != "https"
        or parts.netloc != SKRAAFOTO_CDN
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"/skraafoto_server/[A-Za-z0-9/_-]+\.tif", parts.path)
    ):
        raise ValueError("Skråfoto data URL must use the official CDN and TIFF path")
    return data_url


def _outline(feature):
    """One GeoDanmark building as an open exterior ring; None for unusable geometry."""
    if not isinstance(feature, dict):
        return None
    geometry, props = feature.get("geometry") or {}, feature.get("properties") or {}
    if not isinstance(geometry, dict) or not isinstance(props, dict):
        return None
    coordinates = geometry.get("coordinates")
    if geometry.get("type") == "Polygon":
        polygons = [coordinates]
    elif geometry.get("type") == "MultiPolygon" and isinstance(coordinates, list):
        polygons = coordinates
    else:
        return None
    rings = []
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon or not isinstance(polygon[0], list):
            return None
        ring = polygon[0]
        if not 3 <= len(ring) <= 5001 or not all(
            isinstance(p, list) and len(p) in (2, 3) and all(_finite(v) for v in p) for p in ring
        ):
            return None
        if ring[0][:2] == ring[-1][:2]:
            ring = ring[:-1]
        if len(ring) < 3 or not all(
            100000 <= p[0] <= 1000000 and 6000000 <= p[1] <= 6500000 for p in ring
        ):
            return None
        area = sum(
            ring[i][0] * ring[i - 1][1] - ring[i - 1][0] * ring[i][1] for i in range(len(ring))
        )
        rings.append((abs(area), ring))
    if not rings:
        return None
    ring = max(rings, key=lambda row: row[0])[1]  # Largest part of a multipolygon.
    identifier = props.get("id_lokalId")
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", identifier):
        return None
    status = props.get("status")
    return {
        "id": identifier,
        "status": status if isinstance(status, str) else None,
        "ring": [[p[0], p[1]] for p in ring],
        "roof_z": [p[2] for p in ring] if all(len(p) == 3 for p in ring) else None,
    }


def _jpeg(image, quality=88) -> bytes:
    stream = io.BytesIO()
    image.save(stream, "JPEG", quality=quality, optimize=True)
    return stream.getvalue()


def redact_payload(value, secret):
    if isinstance(value, dict):
        return {
            k: "[REDACTED]"
            if k.lower() in {"token", "apikey", "api_key", "access_token", "password"}
            else redact_payload(v, secret)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_payload(v, secret) for v in value]
    if isinstance(value, str):
        if secret:
            for encoded in {secret, quote(secret, safe=""), quote_plus(secret)}:
                if encoded:
                    value = value.replace(encoded, "[REDACTED]")
        if value.startswith(("https://", "http://")):
            parts = urlsplit(value)
            clean = [
                (k, v)
                for k, v in parse_qsl(parts.query, keep_blank_values=True)
                if k.lower()
                not in {"token", "apikey", "api_key", "access_token", "password", "key"}
            ]
            value = urlunsplit(
                (parts.scheme, parts.netloc, parts.path, urlencode(clean), parts.fragment)
            )
        return value
    return value


class DanishData:
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        self.transport = transport
        self._client: httpx.Client | None = None
        self._client_lock = threading.Lock()

    def _http_client(self) -> httpx.Client:
        with self._client_lock:
            if self._client is None or self._client.is_closed:
                self._client = httpx.Client(
                    timeout=httpx.Timeout(30, connect=10),
                    follow_redirects=False,
                    transport=self.transport,
                    trust_env=False,
                )
            return self._client

    def close(self) -> None:
        with self._client_lock:
            if self._client is not None and not self._client.is_closed:
                self._client.close()
            self._client = None

    def __del__(self):
        client = getattr(self, "_client", None)
        if client is not None and not client.is_closed:
            try:
                client.close()
            except Exception:
                pass

    def _request(
        self,
        provider,
        url,
        *,
        method="GET",
        params=None,
        body=None,
        binary=False,
        image_format="png",
        key_param="apiKey",
        token_in_query=False,
        xml=False,
        keyless=False,
    ):
        if image_format not in IMAGE_SIGNATURES:
            raise ValueError("Unsupported provider image format")
        key = None if keyless else self.settings.credential(provider)
        headers = {
            "Accept": (
                "image/" + image_format
                if binary
                else "application/gml+xml, application/xml"
                if xml
                else "application/json"
            ),
            "User-Agent": "Tetragon/0.1",
        }
        params = dict(params or {})
        if keyless:
            pass  # an open service: no credential travels
        elif provider == "datafordeler" or token_in_query:
            params[key_param] = key
        else:
            headers["token"] = key
        # Redirects disabled: query-string credentials must never follow to another host.
        try:
            client = self._http_client()
            with client.stream(method, url, params=params, json=body, headers=headers) as response:
                if response.status_code != 200:
                    status = response.status_code
                    hint = {
                        401: "credential rejected",
                        403: "credential lacks access",
                        410: "service retired",
                        429: "rate limited; retry later",
                    }.get(status, "request failed")
                    raise ProviderError(f"{provider}: HTTP {status} ({hint})")
                chunks = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > 20_000_000:
                        raise ProviderError(f"{provider}: response exceeds 20 MB limit")
                    chunks.append(chunk)
                raw = b"".join(chunks)
            if binary:
                if not raw.startswith(IMAGE_SIGNATURES[image_format]):
                    raise ProviderError(f"{provider}: expected {image_format.upper()} image")
                return raw
            if xml:
                # Providers may echo the request; the key never leaves this method.
                text = raw.decode("utf-8")
                if key is not None:
                    for encoded in {
                        key,
                        quote(key, safe=""),
                        quote_plus(key),
                        html.escape(key),
                    }:
                        if encoded:
                            text = text.replace(encoded, "")
                return text
            data = json.loads(raw)
            # Providers may reflect credential-bearing links in payloads. Remove the value everywhere.
            return data if key is None else redact_payload(data, key)
        except (httpx.HTTPError, ValueError) as exc:
            # Do not interpolate network exceptions: they can contain credential-bearing URLs.
            raise ProviderError(
                f"{provider}: {type(exc).__name__}; no response data retained"
            ) from None

    def _graphql(
        self,
        registry,
        entity,
        fields,
        where,
        first=20,
        after=None,
        *,
        virkningstid: str | None = None,
        registreringstid: str | None = None,
    ):
        if registry not in ("DAR", "BBR", "MAT", "GeoDanmarkVektor"):
            raise ValueError("Unsupported register")
        now = datetime.now(UTC).isoformat()
        effective_at = virkningstid or now
        registered_at = registreringstid or effective_at
        cursor = ",after:" + json.dumps(after) if after else ""
        query = (
            f"{{ {entity}(where:{{{where}}},virkningstid:{json.dumps(effective_at)},"
            f"registreringstid:{json.dumps(registered_at)},first:{first}{cursor})"
            f"{{nodes{{{fields}}} pageInfo{{hasNextPage endCursor}}}}}}"
        )
        endpoint = f"https://graphql.datafordeler.dk/{registry}/v3"
        result = self._request("datafordeler", endpoint, method="POST", body={"query": query})
        if result.get("errors"):
            raise QueryRejected(
                f"Datafordeler {registry}: GraphQL query rejected; verify service schema and access"
            )
        try:
            page = result["data"][entity]
            return {
                "results": page["nodes"],
                "has_more": page["pageInfo"]["hasNextPage"],
                "next_cursor": page["pageInfo"]["endCursor"],
                "provenance": {
                    "provider": "Datafordeler",
                    "registry": registry,
                    "endpoint": endpoint,
                    "retrieved_at": now,
                    "valid_at": effective_at,
                    "registered_at": registered_at,
                },
            }
        except (KeyError, TypeError):
            raise ProviderError(f"Datafordeler {registry}: unexpected response shape") from None

    def search_address(self, prefix: str, limit: int = 20, cursor: str | None = None):
        if not 3 <= len(prefix) <= 200 or not 1 <= limit <= 100:
            raise ValueError("Address prefix must be 3–200 characters; limit 1–100")
        return self._graphql(
            "DAR",
            "DAR_Husnummer",
            "id_lokalId adgangsadressebetegnelse husnummertekst status adgangspunkt adgangTilBygning jordstykke geoDanmarkBygning",
            f'adgangsadressebetegnelse:{{startsWith:{json.dumps(prefix)}}},status:{{eq:"3"}}',
            limit,
            cursor,
        )

    def address_detail(self, dar_id: str):
        from uuid import UUID

        UUID(dar_id)
        address = self._graphql(
            "DAR",
            "DAR_Husnummer",
            "id_lokalId adgangsadressebetegnelse status adgangspunkt adgangTilBygning jordstykke geoDanmarkBygning",
            f'id_lokalId:{{eq:{json.dumps(dar_id)}}},status:{{eq:"3"}}',
        )
        if len(address["results"]) != 1:
            raise ProviderError("Address is missing, inactive or ambiguous")
        row = address["results"][0]
        point = self._graphql(
            "DAR",
            "DAR_Adressepunkt",
            "id_lokalId position { crs wkt } oprindelse_noejagtighedsklasse",
            f"id_lokalId:{{eq:{json.dumps(row['adgangspunkt'])}}}",
        )
        if len(point["results"]) != 1:
            raise ProviderError("Address point is missing or ambiguous")
        position = point["results"][0]["position"]
        if position["crs"] != 25832:
            raise ProviderError(
                "Expected address coordinates in EPSG:25832; refusing implicit conversion"
            )
        match = re.fullmatch(r"POINT\s*\(\s*([-+\d.eE]+)\s+([-+\d.eE]+)\s*\)", position["wkt"])
        if not match:
            raise ProviderError("Expected a 2D point in address response")
        easting, northing = map(float, match.groups())
        return {
            "address": row,
            "point": point["results"][0],
            "site": {
                "address": row["adgangsadressebetegnelse"],
                "crs": "EPSG:25832",
                "origin_easting_m": easting,
                "origin_northing_m": northing,
                "dar_id": dar_id,
                "bbr_id": row["adgangTilBygning"],
                "parcel_id": row["jordstykke"],
            },
            "provenance": address["provenance"],
        }

    def building(self, bbr_id: str):
        from uuid import UUID

        UUID(bbr_id)
        fields = "id_lokalId status byg007Bygningsnummer byg021BygningensAnvendelse byg026Opfoerelsesaar byg027OmTilbygningsaar byg030Vandforsyning byg032YdervaeggensMateriale byg033Tagdaekningsmateriale byg038SamletBygningsareal byg039BygningensSamledeBoligAreal byg041BebyggetAreal byg054AntalEtager"
        return self._graphql(
            "BBR", "BBR_Bygning", fields, f"id_lokalId:{{eq:{json.dumps(bbr_id)}}}"
        )

    def _graphql_all(self, registry, entity, fields, where, pages=5):
        """Every record of a query. More than `pages` hundred is an error, not a short answer."""
        page = self._graphql(registry, entity, fields, where, first=100)
        results = list(page["results"])
        for _ in range(pages - 1):
            if not page["has_more"]:
                break
            page = self._graphql(
                registry, entity, fields, where, first=100, after=page["next_cursor"]
            )
            results += page["results"]
        if page["has_more"]:
            raise ProviderError(f"Datafordeler {registry}: over {pages * 100} {entity} records")
        return {**page, "results": results}

    def _by_ids(self, registry, entity, fields, ids, extra=""):
        """The records with these UUIDs, asked for a hundred at a time."""
        from uuid import UUID

        clean = sorted({str(UUID(i)) for i in ids})
        out = []
        for i in range(0, len(clean), 100):
            where = f"id_lokalId:{{in:{json.dumps(clean[i : i + 100])}}}{extra}"
            out += self._graphql_all(registry, entity, fields, where)["results"]
        return out

    def _of_building(self, entity, fields, bbr_id):
        from uuid import UUID

        UUID(bbr_id)
        where = f'bygning:{{eq:{json.dumps(bbr_id)}}},status:{{eq:"6"}}'
        return self._graphql_all("BBR", entity, fields, where)

    def building_units(self, bbr_id: str):
        """A building's active dwellings and shops (BBR_Enhed)."""
        return self._of_building(
            "BBR_Enhed",
            "id_lokalId status enh020EnhedensAnvendelse enh026EnhedensSamledeAreal "
            "enh027ArealTilBeboelse enh028ArealTilErhverv enh031AntalVaerelser "
            "adresseIdentificerer etage opgang",
            bbr_id,
        )

    def building_floors(self, bbr_id: str):
        """A building's active floors (BBR_Etage), basement and used attic included."""
        return self._of_building(
            "BBR_Etage",
            "id_lokalId status eta006BygningensEtagebetegnelse eta020SamletArealAfEtage "
            "eta021ArealAfUdnyttetDelAfTagetage eta022Kaelderareal eta025Etagetype",
            bbr_id,
        )

    def building_stairwells(self, bbr_id: str):
        """A building's active stairwells (BBR_Opgang) with the entrance each is reached by."""
        return self._of_building(
            "BBR_Opgang", "id_lokalId status opg020Elevator adgangFraHusnummer", bbr_id
        )

    def unit_addresses(self, address_ids: list[str]):
        """Active DAR_Adresse records (floor and door) for units' address IDs."""
        fields = "id_lokalId adressebetegnelse etagebetegnelse doerbetegnelse status"
        return {
            "results": self._by_ids("DAR", "DAR_Adresse", fields, address_ids, ',status:{eq:"3"}')
        }

    def access_points(self, dar_ids: list[str]) -> dict[str, dict[str, object]]:
        """Address and EPSG:25832 entrance point for each active DAR_Husnummer ID."""
        numbers = self._by_ids(
            "DAR",
            "DAR_Husnummer",
            "id_lokalId adgangsadressebetegnelse adgangspunkt",
            dar_ids,
            ',status:{eq:"3"}',
        )
        points = {}
        for p in self._by_ids(
            "DAR",
            "DAR_Adressepunkt",
            "id_lokalId position { crs wkt }",
            [n["adgangspunkt"] for n in numbers if n.get("adgangspunkt")],
        ):
            position = p.get("position") or {}
            match = re.fullmatch(
                r"POINT\s*\(\s*([-+\d.eE]+)\s+([-+\d.eE]+)\s*\)", str(position.get("wkt"))
            )
            if position.get("crs") == 25832 and match:
                points[p["id_lokalId"]] = (float(match[1]), float(match[2]))
        out = {}
        for n in numbers:
            easting, northing = points.get(n.get("adgangspunkt"), (None, None))
            out[n["id_lokalId"]] = {
                "address": n.get("adgangsadressebetegnelse"),
                "easting_m": easting,
                "northing_m": northing,
            }
        return out

    def skraafoto(self, bbox: list[float], limit: int = 20, collection: str | None = None):
        if len(bbox) != 4 or not all(isinstance(v, (int, float)) for v in bbox):
            raise ValueError("bbox must contain four EPSG:25832 coordinates in metres")
        x1, y1, x2, y2 = bbox
        if not (100000 <= x1 < x2 <= 1000000 and 6000000 <= y1 < y2 <= 6500000):
            raise ValueError("Invalid Danish EPSG:25832 bounding box")
        if x2 - x1 > 10000 or y2 - y1 > 10000 or not 1 <= limit <= 100:
            raise ValueError("Search limited to 10 km per axis and 100 images")
        params = {
            "bbox": ",".join(map(str, bbox)),
            "bbox-crs": "http://www.opengis.net/def/crs/EPSG/0/25832",
            "limit": limit,
        }
        if collection:
            if not re.fullmatch(r"skraafotos\d{4}", collection):
                raise ValueError("Invalid Skråfoto collection")
            params["collections"] = collection
        data = self._request(
            "dataforsyningen",
            SKRAAFOTO_API + "/search",
            params=params,
        )
        if data.get("type") != "FeatureCollection":
            raise ProviderError("Skråfoto returned an unexpected response")
        return {
            "items": data["features"],
            "has_more": any(x.get("rel") == "next" for x in data.get("links", [])),
            "provenance": {
                "provider": "Dataforsyningen Skråfoto",
                "retrieved_at": datetime.now(UTC).isoformat(),
                "bbox_crs": "EPSG:25832",
                "bbox": bbox,
            },
        }

    def skraafoto_collections(self) -> list[str]:
        """Skråfoto collection IDs from the fixed catalogue, newest year first."""
        data = self._request("dataforsyningen", SKRAAFOTO_API + "/collections")
        rows = data.get("collections") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise ProviderError("Skråfoto returned an unexpected collection list")
        ids = {
            row["id"]
            for row in rows
            if isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and COLLECTION_ID.fullmatch(row["id"])
        }
        return sorted(ids, reverse=True)[:20]

    def skraafoto_item(self, collection: str, item_id: str):
        """One STAC item, with its camera model, from the fixed Skråfoto API."""
        if not isinstance(collection, str) or not COLLECTION_ID.fullmatch(collection):
            raise ValueError("Invalid Skråfoto collection")
        if (
            not isinstance(item_id, str)
            or len(item_id) > 64
            or not ITEM_ID.fullmatch(item_id)
            or item_id[:4] != collection[-4:]
        ):
            raise ValueError("Invalid Skråfoto item ID for this collection")
        data = self._request(
            "dataforsyningen", f"{SKRAAFOTO_API}/collections/{collection}/items/{item_id}"
        )
        if (
            not isinstance(data, dict)
            or data.get("type") != "Feature"
            or data.get("id") != item_id
            or data.get("collection") != collection
        ):
            raise ProviderError("Skråfoto returned an unexpected item")
        return data

    def building_outlines(self, bbox: list[float], limit: int = 50):
        """GeoDanmark building outlines (roof edge, 3D) intersecting an EPSG:25832 bbox."""
        bbox = _danish_bbox(bbox, 2000)
        if not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("Outline limit must be 1–500 buildings")
        data = self._request(
            "datafordeler",
            GEODANMARK_WFS,
            params={
                "SERVICE": "WFS",
                "VERSION": "2.0.0",
                "REQUEST": "GetFeature",
                "typeNames": "geodkv_v001:bygning_current",
                "srsName": EPSG_25832_URN,
                "bbox": ",".join(f"{v:.3f}".rstrip("0").rstrip(".") for v in bbox)
                + ","
                + EPSG_25832_URN,
                "count": limit,
                "outputFormat": "application/json",
            },
            key_param="apikey",
        )
        rows = data.get("features") if isinstance(data, dict) else None
        if not isinstance(rows, list) or data.get("type") != "FeatureCollection":
            raise ProviderError("GeoDanmark WFS returned an unexpected response")
        features = [f for f in (_outline(row) for row in rows[:limit]) if f is not None]
        matched = data.get("numberMatched")
        return {
            "features": features,
            "provenance": {
                "provider": "Datafordeler GeoDanmark",
                "dataset": "geodkv_v001:bygning_current",
                "endpoint": GEODANMARK_WFS,
                "retrieved_at": datetime.now(UTC).isoformat(),
                "bbox": bbox,
                "bbox_crs": "EPSG:25832",
                "height_datum": "DVR90",
                "number_matched": matched if isinstance(matched, int) else None,
                "has_more": isinstance(matched, int) and matched > len(rows),
                "skipped_features": min(len(rows), limit) - len(features),
                "note": "GeoDanmark outlines are measured at the roof edge and include eaves; "
                "roof_z is the measured roof height in DVR90 metres. Walls usually lie inside "
                "the outline. Interior rings (courtyards) are omitted.",
            },
        }

    @contextmanager
    def _cog(self, data_url):
        """A COG reader over HTTP range requests to the official CDN, with bounded responses."""
        from tetragon.imagery import CogError, CogReader

        url = _cdn_url(data_url)
        headers = {
            "token": self.settings.credential("dataforsyningen"),
            "Accept": "image/tiff",
            "User-Agent": "Tetragon/0.1",
        }
        try:
            client = self._http_client()

            def fetch(offset, length):
                end = offset + length - 1
                request_headers = {**headers, "Range": f"bytes={offset}-{end}"}
                with client.stream("GET", url, headers=request_headers) as response:
                    if response.status_code == 416:
                        return b""
                    if response.status_code == 200:
                        raise ProviderError("Skråfoto image: server ignored the byte range")
                    if response.status_code != 206:
                        hint = {401: "credential rejected", 403: "credential lacks access"}
                        raise ProviderError(
                            f"Skråfoto image: HTTP {response.status_code} "
                            f"({hint.get(response.status_code, 'request failed')})"
                        )
                    match = re.fullmatch(
                        r"bytes (\d+)-(\d+)/(\d+|\*)",
                        response.headers.get("content-range", ""),
                    )
                    if not match or int(match[1]) != offset or int(match[2]) > end:
                        raise ProviderError("Skråfoto image: unexpected byte range response")
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > length:
                            raise ProviderError("Skråfoto image: range response too large")
                        chunks.append(chunk)
                    return b"".join(chunks)

            yield CogReader(fetch)
        except CogError as exc:
            raise ProviderError(f"Skråfoto image: {exc}") from None
        except httpx.HTTPError as exc:
            # Do not interpolate network exceptions: they can contain credential-bearing URLs.
            raise ProviderError(
                f"dataforsyningen: {type(exc).__name__}; no response data retained"
            ) from None

    def skraafoto_thumbnail(self, data_url: str):
        """Whole-photo JPEG preview, about 1024 px on the long side, from a low COG overview.

        Reads only the IFDs and one overview's tiles by HTTP range requests to the fixed CDN.
        """
        with self._cog(data_url) as reader:
            image = reader.preview(1024)
        return _jpeg(image, quality=85)

    def skraafoto_view(
        self, item, easting, northing, height_m=None, size_m=60, max_px=1280
    ) -> dict:
        """Crop a Skråfoto photo around a ground point projected with the item's camera model.

        height_m is DVR90 metres (default 10). Uses the coarsest overview with at least max_px
        across a window covering size_m around the point; returns JPEG bytes plus metadata.
        """
        from tetragon.imagery import Camera, view_window

        if not (_finite(easting) and _finite(northing)) or not (
            100000 <= easting <= 1000000 and 6000000 <= northing <= 6500000
        ):
            raise ValueError("Point must be EPSG:25832 metres in Denmark")
        height = 10.0 if height_m is None else height_m
        if not _finite(height) or not -100 <= height <= 1000:
            raise ValueError("Height must be -100–1000 m (DVR90)")
        if not _finite(size_m) or not 5 <= size_m <= 500:
            raise ValueError("View size must be 5–500 m")
        if isinstance(max_px, bool) or not isinstance(max_px, int) or not 64 <= max_px <= 4096:
            raise ValueError("max_px must be 64–4096")
        camera = Camera.from_item(item)
        try:
            url = item["assets"]["data"]["href"]
            props = item["properties"]
        except (KeyError, TypeError):
            raise ValueError("Skråfoto item has no original image asset") from None
        col, row, half_w, half_h = view_window(camera, easting, northing, height, size_m)
        if not (0 <= col < camera.columns and 0 <= row < camera.rows):
            raise ValueError("The point is outside this photo")
        with self._cog(url) as reader:
            full = reader.levels[0]
            if (full.width, full.height) != (camera.columns, camera.rows):
                raise ProviderError("Skråfoto camera model does not match the image size")
            level = reader.choose_level(2 * max(half_w, half_h), max_px)
            sx, sy = reader.scale(level)
            hx, hy = max(1, math.ceil(half_w / sx)), max(1, math.ceil(half_h / sy))
            x0, y0 = round(col / sx) - hx, round(row / sy) - hy
            image = reader.read_window(level, x0, y0, x0 + 2 * hx, y0 + 2 * hy)
        if max(image.size) > max_px:
            scale = max_px / max(image.size)
            size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
            from PIL import Image

            image = image.resize(size, Image.Resampling.LANCZOS)
        direction = props.get("direction")
        return {
            "jpeg": _jpeg(image),
            "collection": item.get("collection"),
            "item_id": item.get("id"),
            "direction": direction if isinstance(direction, str) else None,
            "datetime": props.get("datetime") if isinstance(props.get("datetime"), str) else None,
            "window_px": [
                round(x0 * sx),
                round(y0 * sy),
                round((x0 + 2 * hx) * sx),
                round((y0 + 2 * hy) * sy),
            ],
            "overview": level,
            "centre_px": [col, row],
            "height_m": height,
            "size_px": list(image.size),
            "note": VIEW_NOTE,
        }

    def planning(self, easting: float, northing: float):
        """The adopted local plans and municipal plan framework areas (Plandata.dk) that
        contain an EPSG:25832 point: each plan's number, name, municipality, use, status,
        adoption date, document link and the limits its register gives (plot ratio, storeys,
        height). Plandata's WFS is open; no credential travels."""
        x1, y1, x2, y2 = _danish_bbox([easting - 1, northing - 1, easting + 1, northing + 1], 10)
        result = {}
        for key, layer in PLAN_LAYERS.items():
            data = self._request(
                "plandata",
                PLANDATA_WFS,
                params={
                    "service": "WFS",
                    "version": "2.0.0",
                    "request": "GetFeature",
                    "typeNames": layer,
                    "outputFormat": "application/json",
                    "srsName": "EPSG:25832",
                    "bbox": f"{x1:.2f},{y1:.2f},{x2:.2f},{y2:.2f},EPSG:25832",
                    "count": 20,
                },
                keyless=True,
            )
            if not isinstance(data, dict) or not isinstance(data.get("features"), list):
                raise ProviderError("Plandata WFS returned no feature collection")
            rows = []
            for feature in data["features"]:
                if not _contains(feature.get("geometry") or {}, easting, northing):
                    continue
                p = feature.get("properties") or {}
                rows.append(
                    {
                        "plan_id": p.get("planid"),
                        "number": p.get("plannr"),
                        "name": p.get("plannavn"),
                        "municipality": p.get("kommunenavn") or p.get("komnr"),
                        "use": p.get("anvendelsegenerel"),
                        "status": p.get("status") or p.get("planstatus"),
                        "adopted": _plan_date(p.get("datovedt")),
                        "in_force": _plan_date(p.get("datoikraft")),
                        "document": p.get("doklink"),
                        "plot_ratio_pct": p.get("bebygpct"),
                        "max_storeys": p.get("maxetager"),
                        "max_height_m": p.get("maxbygnhjd"),
                        "zone": p.get("zone") or p.get("fremtidigzonestatus"),
                    }
                )
            result[key] = rows
        result["provenance"] = {
            "provider": "Plandata.dk",
            "endpoint": PLANDATA_WFS,
            "layers": dict(PLAN_LAYERS),
            "retrieved_at": datetime.now(UTC).isoformat(),
            "point": [easting, northing],
            "point_crs": "EPSG:25832",
            "note": PLAN_NOTE,
        }
        return result

    def parcels(self, bbox: list[float], limit: int = 50):
        """Current cadastral parcels (Matriklen jordstykker) intersecting an EPSG:25832 bbox."""
        import xml.etree.ElementTree as ET

        bbox = _danish_bbox(bbox, 1000)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("Parcel limit must be 1–500")
        text = self._request(
            "datafordeler",
            MATRIKEL_WFS,
            params={
                "SERVICE": "WFS",
                "VERSION": "2.0.0",
                "REQUEST": "GetFeature",
                "typeNames": "mat:Jordstykke_Gaeldende",
                "srsName": EPSG_25832_URN,
                "bbox": ",".join(f"{v:.3f}".rstrip("0").rstrip(".") for v in bbox)
                + ","
                + EPSG_25832_URN,
                "count": limit,
            },
            key_param="apikey",
            xml=True,
        )
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            raise ProviderError("Matriklen WFS returned unreadable XML") from None
        if root.tag != f"{{{GML['wfs']}}}FeatureCollection":
            raise ProviderError("Matriklen WFS returned an error instead of parcels")

        def ring(node):
            values = (node.findtext("gml:LinearRing/gml:posList", "", GML) or "").split()
            numbers = [float(v) for v in values]
            points = [[numbers[i], numbers[i + 1]] for i in range(0, len(numbers) - 1, 2)]
            if len(points) > 1 and points[0] == points[-1]:
                points.pop()
            return points

        features = []
        for member in root.findall("wfs:member", GML):
            feature = next(iter(member), None)
            if feature is None:
                continue
            fields = {
                child.tag.split("}")[-1]: (child.text or "").strip()
                for child in feature
                if child.tag.startswith(f"{{{GML['mat']}}}") and len(child) == 0
            }
            polygons = []
            for polygon in feature.iter(f"{{{GML['gml']}}}Polygon"):
                exterior = polygon.find("gml:exterior", GML)
                outer = ring(exterior) if exterior is not None else []
                if len(outer) >= 3:
                    holes = [ring(i) for i in polygon.findall("gml:interior", GML)]
                    polygons.append({"exterior": outer, "holes": [h for h in holes if len(h) >= 3]})
            if not fields.get("id.lokalId") or not polygons:
                continue
            area = fields.get("registreretAreal")
            features.append(
                {
                    "id": fields["id.lokalId"],
                    "matrikelnummer": fields.get("matrikelnummer"),
                    "ejerlavskode": fields.get("ejerlavskode"),
                    "kommunekode": fields.get("kommunekode"),
                    "registered_area_m2": int(area) if area and area.isdigit() else None,
                    "polygons": polygons,
                }
            )
        matched = root.get("numberMatched")
        return {
            "features": features,
            "provenance": {
                "provider": "Datafordeler Matriklen",
                "dataset": "mat:Jordstykke_Gaeldende",
                "endpoint": MATRIKEL_WFS,
                "retrieved_at": datetime.now(UTC).isoformat(),
                "bbox": bbox,
                "bbox_crs": "EPSG:25832",
                "number_matched": int(matched) if matched and matched.isdigit() else None,
                "has_more": bool(matched and matched.isdigit() and int(matched) > len(features)),
                "note": PARCEL_NOTE,
            },
        }

    def elevation_grid(self, bbox: list[float], model: str = "surface", resolution_m: float = 0.4):
        """A Danmarks Højdemodel grid (DVR90 m) over an EPSG:25832 bbox, grown to whole cells.

        model: "surface" (roofs, trees, chimneys) or "terrain" (bare earth). 0.4 m is the DHM's
        own cell size; coarser grids are resampled by the service (nearest neighbour).
        """
        from tetragon.heights import HeightGrid, snapped_bbox

        if model not in DHM_COVERAGES:
            raise ValueError("Height model must be surface or terrain")
        if (
            isinstance(resolution_m, bool)
            or not isinstance(resolution_m, (int, float))
            or not 0.4 <= resolution_m <= 10
        ):
            raise ValueError("Height grid resolution must be 0.4–10 m")
        e0, n0, e1, n1 = snapped_bbox(_danish_bbox(bbox, 1000), resolution_m)
        width, height = round((e1 - e0) / resolution_m), round((n1 - n0) / resolution_m)
        if width * height > 4_000_000:
            raise ValueError("Height grid is limited to 4 million cells; use a coarser resolution")
        raw = self._request(
            "datafordeler",
            DHM_WCS,
            params={
                "SERVICE": "WCS",
                "VERSION": "1.0.0",
                "REQUEST": "GetCoverage",
                "COVERAGE": DHM_COVERAGES[model],
                "CRS": "EPSG:25832",
                "BBOX": ",".join(f"{v:.3f}".rstrip("0").rstrip(".") for v in (e0, n0, e1, n1)),
                "WIDTH": width,
                "HEIGHT": height,
                "FORMAT": "GTiff",
            },
            binary=True,
            image_format="tiff",
            key_param="apikey",
        )
        try:
            grid = HeightGrid.from_geotiff(raw, e0, n1, resolution_m)
        except (OSError, ValueError) as exc:
            raise ProviderError(f"DHM: unreadable height grid ({type(exc).__name__})") from None
        if (grid.width, grid.height) != (width, height):
            raise ProviderError("DHM: the height grid does not match the requested size")
        return {
            "grid": grid,
            "geotiff": raw,
            "provenance": {
                "provider": "Datafordeler Danmarks Højdemodel",
                "dataset": DHM_COVERAGES[model],
                "endpoint": DHM_WCS,
                "retrieved_at": datetime.now(UTC).isoformat(),
                "bbox": [e0, n0, e1, n1],
                "bbox_crs": "EPSG:25832",
                "resolution_m": resolution_m,
                "height_datum": "DVR90",
                "note": "Airborne laser scanning; the surface model includes trees and "
                "chimneys, the terrain model is interpolated under buildings.",
            },
        }

    def map_image(self, bbox: list[float], width=1200, height=1200, layer="basis"):
        """WMS map: "basis" (Dataforsyningen basis_kort PNG) or "ortho" (Datafordeler spring orthophoto JPEG)."""
        # WMS 1.1.1 avoids the axis-order reversal of EPSG:4326 in WMS 1.3.0.
        if len(bbox) != 4 or not (
            100000 <= bbox[0] < bbox[2] <= 1000000 and 6000000 <= bbox[1] < bbox[3] <= 6500000
        ):
            raise ValueError("Invalid EPSG:25832 bounding box")
        if not 64 <= width <= 4096 or not 64 <= height <= 4096:
            raise ValueError("Image size must be between 64 and 4096 pixels")
        if layer not in MAP_LAYERS:
            raise ValueError("Map layer must be basis or ortho")
        provider, endpoint, name, image_format, key_param = MAP_LAYERS[layer]
        return self._request(
            provider,
            endpoint,
            params={
                "SERVICE": "WMS",
                "VERSION": "1.1.1",
                "REQUEST": "GetMap",
                "LAYERS": name,
                "STYLES": "",
                "SRS": "EPSG:25832",
                "BBOX": ",".join(map(str, bbox)),
                "WIDTH": width,
                "HEIGHT": height,
                "FORMAT": "image/" + image_format,
            },
            binary=True,
            image_format=image_format,
            key_param=key_param,
            token_in_query=provider == "dataforsyningen",
        )
