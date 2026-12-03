"""Concrete geocoding providers. All network access is explicit and injectable for tests."""
from __future__ import annotations

import json
import math
import re
import time
from datetime import timedelta
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import OpenerDirector, Request, build_opener

from .geocoding import AddressQuery, Candidate, DisabledGeocoder
from .normalize import normalize_text

USER_AGENT = "EventUniverse/0.1"
_HOUSE = re.compile(r"^(?P<street>.+?)\s+(?P<number>\d{1,3}\s?[A-Za-z]?)\b")


class GeocoderError(RuntimeError):
    pass


def utm_to_wgs84(easting: float, northing: float, zone: int = 32) -> tuple[float, float]:
    """Inverse transverse Mercator on GRS80 (ETRS89 ≈ WGS84 at sub-metre level). Returns (lat, lon)."""
    a, f, k0 = 6378137.0, 1 / 298.257222101, 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    x, y = easting - 500000.0, northing
    m = y / k0
    mu = m / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
            + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
            + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    sin1, cos1, tan1 = math.sin(phi1), math.cos(phi1), math.tan(phi1)
    n1 = a / math.sqrt(1 - e2 * sin1 ** 2)
    t1, c1 = tan1 ** 2, ep2 * cos1 ** 2
    r1 = a * (1 - e2) / (1 - e2 * sin1 ** 2) ** 1.5
    d = x / (n1 * k0)
    lat = phi1 - (n1 * tan1 / r1) * (
        d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * ep2) * d ** 4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * ep2 - 3 * c1 ** 2) * d ** 6 / 720)
    lon = (d - (1 + 2 * t1 + c1) * d ** 3 / 6
           + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * ep2 + 24 * t1 ** 2) * d ** 5 / 120) / cos1
    return math.degrees(lat), (zone - 1) * 6 - 180 + 3 + math.degrees(lon)


class _JsonClient:
    def __init__(self, opener: OpenerDirector | None, min_interval: float, timeout: float,
                 sleep: Callable[[float], None]):
        self.opener = opener or build_opener()
        self.min_interval = min_interval
        self.timeout = timeout
        self.sleep = sleep
        self.requests = 0
        self._last: float | None = None

    def get(self, url: str) -> Any:
        if self._last is not None:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = time.monotonic()
        self.requests += 1
        request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return json.loads(response.read(2 * 1024 * 1024).decode("utf-8"))
        except HTTPError as exc:
            raise GeocoderError(f"HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise GeocoderError(f"request failed: {exc}") from None


def split_street(address: str | None) -> tuple[str, str] | None:
    """'Enghavevej 40' -> ('Enghavevej', '40'); 'Sydområdet 4B, 1. sal' -> ('Sydområdet', '4B')."""
    if not address:
        return None
    match = _HOUSE.match(address.split(",")[0].strip())
    if match is None:
        return None
    return match["street"].strip(), match["number"].replace(" ", "")


class DanishAddressGeocoder:
    """Official Danish address register (DAR) via Klimadatastyrelsen's Adressevælger.

    Free, no rate limit (per KDS FAQ), data under CC BY 4.0, so permanent storage is allowed.
    Requires street, house number and postcode; venue names alone cannot be geocoded.
    """
    name = "dar"
    permanent_storage = True
    cache_ttl = timedelta(0)
    attribution = "Danmarks Adresseregister (DAR), Klimadatastyrelsen, CC BY 4.0"
    base_url = "https://adressevaelger.dk"
    # KDS asks all users to send this token until user management is introduced.
    token = "adressevaelger123"

    def __init__(self, *, opener: OpenerDirector | None = None, min_interval: float = 1.0,
                 timeout: float = 15.0, sleep: Callable[[float], None] = time.sleep):
        self.client = _JsonClient(opener, min_interval, timeout, sleep)

    def lookup(self, query: AddressQuery) -> list[Candidate]:
        street = split_street(query.address)
        if street is None or not query.postal_code or query.country != "DK":
            return []
        params = {"vejnavn": street[0], "husnummer": street[1], "postnummer": query.postal_code,
                  "token": self.token}
        found = self.client.get(f"{self.base_url}/husnumre/soeg?{urlencode(params)}")
        if not isinstance(found, Mapping) or found.get("status") != "ok":
            raise GeocoderError(f"unexpected search response: {str(found)[:200]}")
        hits = [hit for hit in found.get("fund") or [] if hit.get("type") == "husnummer" and hit.get("id")]
        candidates = []
        for hit in hits[:3]:
            detail = self.client.get(f"{self.base_url}/husnumre/{hit['id']}?{urlencode({'token': self.token})}")
            point = ((detail or {}).get("husnummer") or {}).get("adgangspunkt") or {}
            lat, lon = _point(point.get("geometri") or {})
            exact = (normalize_text(hit.get("vejnavn")) == normalize_text(street[0])
                     and normalize_text(hit.get("husnummer")) == normalize_text(street[1]))
            candidates.append(Candidate(lat, lon, 0.95 if exact else 0.85, hit.get("titel", ""), hit["id"]))
        return candidates


def _point(geometry: Mapping[str, Any]) -> tuple[float, float]:
    crs = ((geometry.get("crs") or {}).get("properties") or {}).get("name", "")
    coordinates = geometry.get("coordinates") or []
    if len(coordinates) != 2:
        raise GeocoderError("address point has no coordinates")
    x, y = float(coordinates[0]), float(coordinates[1])
    if crs == "EPSG:25832":
        return utm_to_wgs84(x, y, 32)
    if crs in ("EPSG:4326", "EPSG:4258"):
        return y, x
    raise GeocoderError(f"unsupported coordinate system {crs!r}")


class GeoapifyGeocoder:
    """Fallback for venue names. Free plan allows commercial use with attribution (requires an API key).
    Permanent storage is not confirmed in Geoapify's terms, so results are only cached for 30 days."""
    name = "geoapify"
    permanent_storage = False
    cache_ttl = timedelta(days=30)
    attribution = "Powered by Geoapify; © OpenStreetMap contributors"

    def __init__(self, api_key: str, *, opener: OpenerDirector | None = None, min_interval: float = 0.25,
                 sleep: Callable[[float], None] = time.sleep):
        if not api_key:
            raise GeocoderError("Geoapify requires an API key")
        self.api_key = api_key
        self.client = _JsonClient(opener, min_interval, 15.0, sleep)

    def lookup(self, query: AddressQuery) -> list[Candidate]:
        params = {"text": query.text(), "format": "json", "limit": 3, "apiKey": self.api_key}
        if query.country:
            params["filter"] = f"countrycode:{query.country.lower()}"
        data = self.client.get(f"https://api.geoapify.com/v1/geocode/search?{urlencode(params)}")
        return [Candidate(float(r["lat"]), float(r["lon"]), float((r.get("rank") or {}).get("confidence", 0)),
                          r.get("formatted", ""), r.get("place_id", ""))
                for r in (data or {}).get("results", []) if "lat" in r and "lon" in r]


class OpenCageGeocoder:
    """Fallback for venue names. Results may be stored permanently (OpenCage API docs). The free trial is
    for testing only; production use requires a paid plan."""
    name = "opencage"
    permanent_storage = True
    cache_ttl = timedelta(0)
    attribution = "© OpenCage; © OpenStreetMap contributors (ODbL)"

    def __init__(self, api_key: str, *, opener: OpenerDirector | None = None, min_interval: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep):
        if not api_key:
            raise GeocoderError("OpenCage requires an API key")
        self.api_key = api_key
        self.client = _JsonClient(opener, min_interval, 15.0, sleep)

    def lookup(self, query: AddressQuery) -> list[Candidate]:
        params = {"q": query.text(), "key": self.api_key, "limit": 3, "no_annotations": 1}
        if query.country:
            params["countrycode"] = query.country.lower()
        data = self.client.get(f"https://api.opencagedata.com/geocode/v1/json?{urlencode(params)}")
        # OpenCage confidence (0-10) measures bounding-box size, not correctness; scaled to 0-1.
        return [Candidate(float(r["geometry"]["lat"]), float(r["geometry"]["lng"]),
                          min(1.0, float(r.get("confidence", 0)) / 10), r.get("formatted", ""))
                for r in (data or {}).get("results", []) if "geometry" in r]


FREE_PROVIDERS = ("dar",)


def build_geocoders(names: list[str], env: Mapping[str, str]) -> list:
    """Build providers in fallback order. Account-based providers need an explicit approval setting."""
    approved = {item.strip() for item in env.get("EVENT_UNIVERSE_GEOCODERS_APPROVED", "").split(",") if item}
    providers = []
    for name in names:
        if name == "disabled":
            providers.append(DisabledGeocoder())
        elif name == "dar":
            providers.append(DanishAddressGeocoder())
        elif name in ("geoapify", "opencage"):
            if name not in approved:
                raise GeocoderError(f"{name} is not approved; set EVENT_UNIVERSE_GEOCODERS_APPROVED after owner "
                                    "approval")
            key = env.get(f"EVENT_UNIVERSE_{name.upper()}_KEY", "")
            providers.append(GeoapifyGeocoder(key) if name == "geoapify" else OpenCageGeocoder(key))
        else:
            raise GeocoderError(f"unknown geocoder {name!r}")
    return providers
