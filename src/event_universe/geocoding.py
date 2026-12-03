from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Protocol

from .db import iso, transaction, utc_now
from .geo import haversine_km, validate_coordinates
from .normalize import normalize_text
from .venues import VenueRegistry

ACCEPT_CONFIDENCE = 0.8
AMBIGUITY_MARGIN = 0.1


@dataclass(frozen=True)
class AddressQuery:
    name: str | None = None
    address: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str = "DK"

    def text(self) -> str:
        locality = " ".join(part for part in (self.postal_code, self.city) if part)
        return ", ".join(part for part in (self.name, self.address, locality, self.country) if part)

    def key(self) -> str:
        return normalize_text(self.text())


@dataclass(frozen=True)
class Candidate:
    latitude: float
    longitude: float
    confidence: float
    label: str = ""
    ref: str = ""


@dataclass(frozen=True)
class GeocodeResult:
    status: str  # ok | ambiguous | not_found | error | disabled
    provider: str
    latitude: float | None = None
    longitude: float | None = None
    confidence: float | None = None
    candidates: tuple[Candidate, ...] = ()
    from_cache: bool = False


class GeocodingProvider(Protocol):
    name: str
    # Whether the provider's licence permits storing results indefinitely.
    permanent_storage: bool
    # How long results may be cached when permanent storage is not allowed.
    cache_ttl: timedelta
    attribution: str

    def lookup(self, query: AddressQuery) -> list[Candidate]: ...


class DisabledGeocoder:
    """Default provider: performs no external calls. Coordinates come from sources or manual entry."""
    name = "disabled"
    permanent_storage = False
    cache_ttl = timedelta(0)
    attribution = ""

    def lookup(self, query: AddressQuery) -> list[Candidate]:
        raise NotImplementedError


class GeocodingService:
    def __init__(self, conn: sqlite3.Connection,
                 provider: GeocodingProvider | list[GeocodingProvider] | None = None):
        self.conn = conn
        providers = provider if isinstance(provider, list) else [provider or DisabledGeocoder()]
        self.providers = [p for p in providers if p is not None] or [DisabledGeocoder()]
        self.provider = self.providers[0]

    def geocode(self, query: AddressQuery, *, now: datetime | None = None) -> GeocodeResult:
        """Try providers in order (fallback chain) and return the first confident result."""
        rank = {"ok": 0, "ambiguous": 1, "not_found": 2, "error": 3, "disabled": 4}
        best: GeocodeResult | None = None
        for provider in self.providers:
            result = self._geocode_with(provider, query, now or utc_now())
            if result.status == "ok":
                return result
            if best is None or rank[result.status] < rank[best.status]:
                best = result
        return best

    def _geocode_with(self, provider: GeocodingProvider, query: AddressQuery, now_dt: datetime) -> GeocodeResult:
        if isinstance(provider, DisabledGeocoder):
            return GeocodeResult("disabled", provider.name)
        key = query.key()
        cached = self.conn.execute(
            "SELECT * FROM geocode_cache WHERE query_key = ? AND provider = ? "
            "AND (expires_at IS NULL OR expires_at > ?)", (key, provider.name, iso(now_dt))).fetchone()
        if cached is not None:
            candidates = tuple(Candidate(**item) for item in json.loads(cached["candidates_json"]))
            return GeocodeResult(cached["status"], provider.name, cached["latitude"], cached["longitude"],
                                 cached["confidence"], candidates, from_cache=True)
        try:
            candidates = tuple(sorted(provider.lookup(query), key=lambda c: c.confidence, reverse=True))
            for candidate in candidates:
                validate_coordinates(candidate.latitude, candidate.longitude)
        except Exception:  # provider failures are cached briefly as errors, never raised to callers
            result = GeocodeResult("error", provider.name)
            self._store(provider, key, query, result, now_dt, ttl=timedelta(hours=1))
            return result
        result = self._decide(provider.name, candidates)
        ttl = None if provider.permanent_storage else provider.cache_ttl
        self._store(provider, key, query, result, now_dt, ttl=ttl)
        return result

    @staticmethod
    def _decide(name: str, candidates: tuple[Candidate, ...]) -> GeocodeResult:
        if not candidates or candidates[0].confidence < ACCEPT_CONFIDENCE:
            status = "ambiguous" if candidates else "not_found"
            return GeocodeResult(status, name, candidates=candidates)
        best = candidates[0]
        if len(candidates) > 1 and best.confidence - candidates[1].confidence < AMBIGUITY_MARGIN:
            return GeocodeResult("ambiguous", name, candidates=candidates)
        return GeocodeResult("ok", name, best.latitude, best.longitude, best.confidence, candidates)

    def _store(self, provider: GeocodingProvider, key: str, query: AddressQuery, result: GeocodeResult,
               now: datetime, ttl: timedelta | None) -> None:
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO geocode_cache(query_key, provider, query_text, status, latitude, longitude, "
                "confidence, candidates_json, attribution, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(query_key, provider) DO UPDATE SET "
                "status = excluded.status, latitude = excluded.latitude, longitude = excluded.longitude, "
                "confidence = excluded.confidence, candidates_json = excluded.candidates_json, "
                "created_at = excluded.created_at, expires_at = excluded.expires_at",
                (key, result.provider, query.text(), result.status, result.latitude, result.longitude,
                 result.confidence, json.dumps([asdict(c) for c in result.candidates]),
                 provider.attribution, iso(now), iso(now + ttl) if ttl is not None else None))

    def geocode_venues(self, venues: VenueRegistry, *, limit: int = 50, replace_sources: tuple[str, ...] = (),
                       details: list[dict] | None = None, now: datetime | None = None) -> dict[str, int]:
        """Fill missing venue coordinates, or replace coordinates from `replace_sources` (e.g. approximate
        seeds). Only unambiguous, confident results from providers whose licence allows permanent storage
        are applied. Applied coordinates stay 'unverified' until a person confirms them."""
        counts = {"applied": 0, "ambiguous": 0, "not_found": 0, "error": 0, "disabled": 0, "not_storable": 0}
        storable = {p.name for p in self.providers if p.permanent_storage}
        placeholders = ", ".join("?" for _ in replace_sources) or "NULL"
        rows = self.conn.execute(
            "SELECT * FROM venues WHERE (latitude IS NULL AND coordinate_status != 'ambiguous') "
            f"OR (coordinate_status != 'verified' AND coordinate_source IN ({placeholders})) ORDER BY name",
            replace_sources).fetchall()
        for venue in rows[:limit]:
            result = self.geocode(AddressQuery(venue["name"], venue["address"], venue["postal_code"],
                                               venue["city"], venue["country"]), now=now)
            had = venue["latitude"] is not None
            outcome = result.status
            if result.status == "ok" and result.provider not in storable:
                outcome = "not_storable"
            elif result.status == "ok":
                ref = result.candidates[0].ref if result.candidates else ""
                venues.set_coordinates(venue["venue_id"], result.latitude, result.longitude,
                                       source=f"geocoder:{result.provider}", status="unverified",
                                       confidence=result.confidence, actor="geocoder",
                                       reason=f"geocoded via {result.provider}", now=now)
                if ref:
                    self.conn.execute("UPDATE venues SET address_ref = ? WHERE venue_id = ?",
                                      (f"{result.provider}:{ref}", venue["venue_id"]))
                outcome = "applied"
            elif result.status == "ambiguous" and not had:
                venues.set_coordinates(venue["venue_id"], None, None, source=result.provider,
                                       status="ambiguous", actor="geocoder",
                                       reason=f"{len(result.candidates)} candidates", now=now)
            counts[outcome] += 1
            if details is not None:
                moved = None
                if had and outcome == "applied":
                    moved = round(haversine_km(venue["latitude"], venue["longitude"],
                                               result.latitude, result.longitude) * 1000)
                details.append({"venue_id": venue["venue_id"], "name": venue["name"],
                                "address": venue["address"], "postal_code": venue["postal_code"],
                                "outcome": outcome, "provider": result.provider,
                                "confidence": result.confidence, "moved_m": moved,
                                "label": result.candidates[0].label if result.candidates else ""})
        return counts
