"""Geocoding adapter.

``NominatimGeocoder`` uses OpenStreetMap's free Nominatim service. Its usage
policy allows at most one request per second and needs an identifying
User-Agent, so calls are throttled and every result is cached in memory.
Only the address is sent (no names, signatures or photos).

Confidence: Nominatim's ``place_rank`` measures how precise a match is
(30 = a building, 26 = a street, 16 = a city). Confidence is
``place_rank / 30``. With the default threshold of 0.6 a match must be at
least neighbourhood-level (rank 18) to count as resolved.

``OrsGeocoder`` is an optional alternative: the OpenRouteService geocoder
(built on Pelias) with a free personal API key. It reports its own
``confidence`` between 0 and 1, which is used as is. The key is read from
RO_ORS_API_KEY and sent only in the Authorization header.

Keywords and short forms used in this file
------------------------------------------
geocoding  : turning an address into latitude/longitude
ORS        : OpenRouteService - hosted routing + geocoding API, free plan with an API key
Pelias     : the open-source geocoder behind ORS; returns GeoJSON features with a confidence
Nominatim  : OpenStreetMap's free geocoder (address -> coordinates), max 1 request/second
place_rank : Nominatim precision: 30 = building, 26 = street, 16 = city; confidence = rank/30
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger(__name__)


@dataclass
class GeocodeResult:
    lat: float
    lng: float
    confidence: float
    label: str = ""


class Geocoder(Protocol):
    def geocode(self, address: str) -> GeocodeResult | None:
        """Address -> coordinates + confidence, or None."""
        ...


class NullGeocoder:
    """Offline mode: nothing resolves automatically; the dispatcher places
    the stop on the map instead."""

    def geocode(self, address: str) -> GeocodeResult | None:
        """Always None (offline mode)."""
        return None


class NominatimGeocoder:
    def __init__(self, base_url: str, contact_email: str = "", country_codes: str = "", min_interval_s: float = 1.1):
        """Server URL, identifying User-Agent, optional country filter and throttle."""
        self.base_url = base_url.rstrip("/")
        self.user_agent = "stopwise/1.1 (+https://github.com/rana-rishith/stopwise" + (f"; {contact_email}" if contact_email else "") + ")"
        self.country_codes = country_codes
        self.min_interval_s = min_interval_s
        self._lock = threading.Lock()
        self._last = 0.0
        self._cache: dict[str, GeocodeResult | None] = {}

    def geocode(self, address: str) -> GeocodeResult | None:
        """Query Nominatim at most once per second; cache answers by normalised address."""
        key = " ".join(address.lower().split())
        if not key:
            return None
        if key in self._cache:
            return self._cache[key]
        params = {"q": address, "format": "jsonv2", "limit": "1", "addressdetails": "0"}
        if self.country_codes:
            params["countrycodes"] = self.country_codes
        url = f"{self.base_url}/search?{urllib.parse.urlencode(params)}"
        with self._lock:  # one request per second, across threads
            wait = self.min_interval_s - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except (OSError, ValueError) as exc:
                log.warning("geocoding failed for %r: %s", address, exc)
                return None  # not cached: try again later
            finally:
                self._last = time.monotonic()
        result = None
        if data:
            hit = data[0]
            rank = float(hit.get("place_rank", 0) or 0)
            result = GeocodeResult(
                lat=float(hit["lat"]), lng=float(hit["lon"]), confidence=round(min(1.0, rank / 30.0), 2), label=hit.get("display_name", "")
            )
        self._cache[key] = result
        return result


class OrsGeocoder:
    """OpenRouteService /geocode/search (free plan: 1,000 requests a day, 100 a minute)."""

    def __init__(self, api_key: str, base_url: str = "https://api.openrouteservice.org", country_codes: str = "",
                 min_interval_s: float = 0.65):
        """API key (secret), server URL, optional country filter and throttle (about 90 a minute)."""
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.country_codes = country_codes
        self.min_interval_s = min_interval_s
        self._lock = threading.Lock()
        self._last = 0.0
        self._cache: dict[str, GeocodeResult | None] = {}

    def __repr__(self) -> str:
        """Never print the key."""
        return f"OrsGeocoder(base_url={self.base_url!r})"

    def geocode(self, address: str) -> GeocodeResult | None:
        """Query ORS (throttled, cached); confidence comes from the response."""
        key = " ".join(address.lower().split())
        if not key or not self.api_key:
            return None
        if key in self._cache:
            return self._cache[key]
        params = {"text": address, "size": "1"}
        if self.country_codes:
            params["boundary.country"] = self.country_codes
        url = f"{self.base_url}/geocode/search?{urllib.parse.urlencode(params)}"
        with self._lock:
            wait = self.min_interval_s - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                req = urllib.request.Request(url, headers={
                    "Authorization": self.api_key,
                    "Accept": "application/json",
                    "User-Agent": "stopwise/1.1 (+https://github.com/rana-rishith/stopwise)",
                })
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except (OSError, ValueError) as exc:
                log.warning("geocoding failed for %r: %s", address, exc)
                return None
            finally:
                self._last = time.monotonic()
        result = None
        features = data.get("features") or []
        if features:
            f = features[0]
            lng, lat = f["geometry"]["coordinates"][:2]  # GeoJSON order is [lng, lat]
            props = f.get("properties", {})
            result = GeocodeResult(lat=float(lat), lng=float(lng),
                                   confidence=round(float(props.get("confidence", 0) or 0), 2),
                                   label=props.get("label", ""))
        self._cache[key] = result
        return result


def make_geocoder(settings) -> Geocoder:
    """Geocoder chosen by settings ('nominatim', 'ors' or 'none')."""
    if settings.geocoder == "nominatim":
        return NominatimGeocoder(settings.nominatim_url, settings.contact_email)
    if settings.geocoder == "ors":
        if not settings.ors_api_key:
            log.warning("RO_GEOCODER=ors but RO_ORS_API_KEY is empty; using Nominatim instead")
            return NominatimGeocoder(settings.nominatim_url, settings.contact_email)
        return OrsGeocoder(settings.ors_api_key)
    return NullGeocoder()
