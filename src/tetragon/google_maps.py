"""Optional Google Maps Platform adapters, with the user's own key: Street View and geocoding.

Street View is reference only. Use it to read a facade (windows, colours, plinths, dormers seen
from the street); never put it in renders, decks or deliverables, and never trace it as geometry.
Images stay in the workspace cache. The Google Maps Platform Terms of Service apply to every call;
satellite and 3D tiles are not offered here (Google refuses them for EEA accounts).

The key comes from TETRAGON_GOOGLE_MAPS_API_KEY or `tetragon configure-key google_maps`. It travels
only in the query string to maps.googleapis.com, with redirects off, and is never returned,
logged or written anywhere else.
"""

from __future__ import annotations

import json
import math
import threading
from datetime import UTC, datetime

import httpx

from tetragon.config import Settings
from tetragon.providers import ProviderError, redact_payload

HOST = "https://maps.googleapis.com"
STREETVIEW_METADATA = HOST + "/maps/api/streetview/metadata"
STREETVIEW_IMAGE = HOST + "/maps/api/streetview"
GEOCODE = HOST + "/maps/api/geocode/json"
TERMS = (
    "Google Street View imagery, for reference only: read the facade from it; never render, "
    "deliver or trace it. Google Maps Platform Terms of Service apply."
)
STATUS_HINTS = {
    "ZERO_RESULTS": "nothing found",
    "NOT_FOUND": "nothing found",
    "OVER_QUERY_LIMIT": "quota exceeded",
    "OVER_DAILY_LIMIT": "quota exceeded or billing not enabled",
    "REQUEST_DENIED": "key rejected or the API is not enabled for it",
    "INVALID_REQUEST": "invalid request",
}


class GoogleMaps:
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

    def _get(self, url: str, params: dict, *, image: bool = False):
        key = self.settings.credential("google_maps")
        try:
            client = self._http_client()
            with client.stream(
                "GET",
                url,
                params={**params, "key": key},
                headers={"User-Agent": "Tetragon/0.1"},
            ) as response:
                if response.status_code != 200:
                    hint = {
                        403: "key rejected or the API is not enabled for it",
                        404: "nothing found",
                    }
                    raise ProviderError(
                        f"Google Maps: HTTP {response.status_code} "
                        f"({hint.get(response.status_code, 'request failed')})"
                    )
                chunks = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > 10_000_000:
                        raise ProviderError("Google Maps: response exceeds 10 MB")
                    chunks.append(chunk)
                raw = b"".join(chunks)
        except httpx.HTTPError as exc:
            # Never interpolate the exception: its URL carries the key.
            raise ProviderError(f"Google Maps: {type(exc).__name__}; no response kept") from None
        if image:
            if not raw.startswith(b"\xff\xd8\xff"):
                raise ProviderError("Google Maps: expected a JPEG image")
            return raw
        try:
            data = json.loads(raw)
        except ValueError:
            raise ProviderError("Google Maps: expected JSON") from None
        data = redact_payload(data, key)
        status = data.get("status") if isinstance(data, dict) else None
        if status not in ("OK", "ZERO_RESULTS", "NOT_FOUND"):
            raise ProviderError(
                f"Google Maps: {status or 'no status'} ({STATUS_HINTS.get(status, 'request failed')})"
            )
        return data

    def streetview_metadata(
        self, latitude: float, longitude: float, radius_m: int = 50, outdoor: bool = True
    ) -> dict | None:
        """The panorama nearest a point (free of charge), or None when there is none in reach."""
        if not (math.isfinite(latitude) and math.isfinite(longitude)):
            raise ValueError("Latitude and longitude must be finite")
        if isinstance(radius_m, bool) or not isinstance(radius_m, int) or not 1 <= radius_m <= 500:
            raise ValueError("Search radius must be 1–500 m")
        params = {"location": f"{latitude:.7f},{longitude:.7f}", "radius": radius_m}
        if outdoor:
            params["source"] = "outdoor"
        data = self._get(STREETVIEW_METADATA, params)
        if data["status"] != "OK":
            return None
        location = data.get("location") or {}
        if not all(
            isinstance(location.get(k), (int, float))
            and not isinstance(location.get(k), bool)
            and math.isfinite(location.get(k))
            for k in ("lat", "lng")
        ):
            raise ProviderError("Google Maps: panorama without a location")
        return {
            "pano_id": str(data.get("pano_id", "")),
            "latitude": float(location["lat"]),
            "longitude": float(location["lng"]),
            "date": data.get("date"),
            "copyright": data.get("copyright"),
        }

    def streetview_image(
        self,
        pano_id: str,
        heading_deg: float,
        pitch_deg: float = 0.0,
        fov_deg: float = 60.0,
        size_px: int = 640,
    ) -> bytes:
        """One JPEG view out of a panorama; heading is from true north, clockwise."""
        if (
            not pano_id
            or len(pano_id) > 128
            or pano_id.startswith(".")
            or ".." in pano_id
            or not all(c.isascii() and (c.isalnum() or c in "-_.") for c in pano_id)
        ):
            raise ValueError("Invalid panorama ID")
        if not all(math.isfinite(v) for v in (heading_deg, pitch_deg, fov_deg)):
            raise ValueError("Heading, pitch and field of view must be finite")
        if not -90 <= pitch_deg <= 90 or not 10 <= fov_deg <= 120:
            raise ValueError("Pitch must be within ±90° and the field of view 10–120°")
        if isinstance(size_px, bool) or not isinstance(size_px, int) or not 64 <= size_px <= 640:
            raise ValueError("Image size must be 64–640 pixels")
        return self._get(
            STREETVIEW_IMAGE,
            {
                "pano": pano_id,
                "heading": f"{heading_deg % 360:.2f}",
                "pitch": f"{pitch_deg:.2f}",
                "fov": f"{fov_deg:.1f}",
                "size": f"{size_px}x{size_px}",
                "return_error_code": "true",
            },
            image=True,
        )

    def geocode(self, address: str, region: str | None = None, limit: int = 5) -> dict:
        """Addresses matching free text, anywhere: a fallback where DAR doesn't reach."""
        if not isinstance(address, str) or not 2 <= len(address.strip()) <= 300:
            raise ValueError("Address must be 2–300 characters")
        if region is not None and not (len(region) == 2 and region.isascii() and region.isalpha()):
            raise ValueError("Region must be a two-letter country code")
        params = {"address": address.strip()}
        if region:
            params["region"] = region.lower()
        data = self._get(GEOCODE, params)
        rows = []
        for row in (data.get("results") or [])[:limit]:
            geometry = row.get("geometry") or {}
            location = geometry.get("location") or {}
            if not all(
                isinstance(location.get(k), (int, float))
                and not isinstance(location.get(k), bool)
                and math.isfinite(location.get(k))
                for k in ("lat", "lng")
            ):
                continue
            rows.append(
                {
                    "address": row.get("formatted_address"),
                    "latitude": float(location["lat"]),
                    "longitude": float(location["lng"]),
                    "location_type": geometry.get("location_type"),
                    "place_id": row.get("place_id"),
                    "types": row.get("types") or [],
                }
            )
        return {
            "results": rows,
            "provenance": {
                "provider": "Google Maps Platform Geocoding API",
                "retrieved_at": datetime.now(UTC).isoformat(),
                "note": "Geocoder positions are approximate; in Denmark prefer DAR "
                "(search_addresses), which gives the entrance point and the BBR building.",
            },
        }
