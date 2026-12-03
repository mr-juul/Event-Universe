from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import audit
from .db import iso, transaction, utc_now
from .distribution import Distributor
from .geo import validate_coordinates
from .normalize import normalize_text, normalize_url

COORDINATE_STATUSES = ("missing", "unverified", "verified", "ambiguous")
_POSTAL = re.compile(r"^\d{4}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class VenueError(ValueError):
    pass


@dataclass(frozen=True)
class VenueSeed:
    name: str
    city: str
    address: str | None = None
    postal_code: str | None = None
    country: str = "DK"
    website: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    coordinate_source: str = "seed"
    coordinate_confidence: float | None = None
    aliases: tuple[str, ...] = ()


class VenueRegistry:
    """Independent venue records. Coordinates live here and are reused by every event."""

    def __init__(self, conn: sqlite3.Connection, distributor: Distributor | None = None):
        self.conn = conn
        self.distributor = distributor or Distributor(conn)

    def find(self, name: str | None, city: str | None) -> sqlite3.Row | None:
        if not name:
            return None
        key, city_key = normalize_text(name), normalize_text(city)
        row = self.conn.execute("SELECT * FROM venues WHERE normalized_name = ? AND normalized_city = ?",
                                (key, city_key)).fetchone()
        if row is not None:
            return row
        alias = self.conn.execute(
            "SELECT venue_id FROM venue_aliases WHERE normalized_alias = ? AND normalized_city IN (?, '') "
            "ORDER BY normalized_city DESC LIMIT 1", (key, city_key)).fetchone()
        if alias is not None:
            return self.get(alias["venue_id"])
        if not city_key:
            # Without a city, only an unambiguous name is accepted.
            rows = self.conn.execute("SELECT * FROM venues WHERE normalized_name = ? LIMIT 2",
                                     (key,)).fetchall()
            if len(rows) == 1:
                return rows[0]
        if "," in name:
            # "HUSET, Stairway": try the most specific part first, then the enclosing venue.
            for part in reversed([p.strip() for p in name.split(",") if p.strip()]):
                found = self.find(part, city)
                if found is not None:
                    return found
        return None

    def get(self, venue_id: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM venues WHERE venue_id = ?", (venue_id,)).fetchone()
        if row is None:
            raise VenueError(f"Unknown venue {venue_id}")
        return row

    def resolve(self, name: str, city: str | None, *, address: str | None = None,
                latitude: float | None = None, longitude: float | None = None,
                record_source: str = "ingest", now: datetime | None = None) -> sqlite3.Row:
        """Find or create a venue; only fills gaps on existing records, never overwrites."""
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            row = self.find(name, city)
            if row is None:
                venue_id = str(uuid.uuid4())
                has_coordinates = latitude is not None
                self.conn.execute(
                    "INSERT INTO venues(venue_id, name, normalized_name, address, city, normalized_city, "
                    "latitude, longitude, record_source, coordinate_source, coordinate_status, created_at, "
                    "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (venue_id, name, normalize_text(name), address, city, normalize_text(city),
                     latitude, longitude, record_source, "source" if has_coordinates else None,
                     "unverified" if has_coordinates else "missing", now_s, now_s))
                return self.get(venue_id)
            if row["latitude"] is None and latitude is not None:
                self.set_coordinates(row["venue_id"], latitude, longitude, source="source",
                                     status="unverified", actor=record_source,
                                     reason="first coordinates reported by a source", now=now)
            if not row["address"] and address:
                self.conn.execute("UPDATE venues SET address = ?, updated_at = ? WHERE venue_id = ?",
                                  (address, now_s, row["venue_id"]))
            return self.get(row["venue_id"])

    def add_alias(self, venue_id: str, alias: str, city: str | None = None,
                  now: datetime | None = None) -> None:
        self.get(venue_id)
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO venue_aliases(normalized_alias, normalized_city, venue_id, created_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (normalize_text(alias), normalize_text(city), venue_id, iso(now or utc_now())))

    def set_coordinates(self, venue_id: str, latitude: float | None, longitude: float | None, *,
                        source: str, status: str, actor: str, confidence: float | None = None,
                        reason: str = "", now: datetime | None = None) -> None:
        """Set, correct or clear venue coordinates with history; events that inherit them follow."""
        if status not in COORDINATE_STATUSES:
            raise VenueError(f"status must be one of {', '.join(COORDINATE_STATUSES)}")
        if latitude is None or longitude is None:
            if latitude is not None or longitude is not None or status not in ("missing", "ambiguous"):
                raise VenueError("clearing coordinates requires status 'missing' or 'ambiguous'")
        else:
            try:
                latitude, longitude = validate_coordinates(latitude, longitude)
            except ValueError as exc:
                raise VenueError(str(exc)) from None
            if status in ("missing", "ambiguous"):
                raise VenueError("coordinates cannot have status 'missing' or 'ambiguous'")
        if confidence is not None and not 0 <= confidence <= 1:
            raise VenueError("confidence must be between 0 and 1")
        if not source or not actor:
            raise VenueError("source and actor are required")
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            venue = self.get(venue_id)
            self.conn.execute(
                "UPDATE venues SET latitude = ?, longitude = ?, coordinate_source = ?, "
                "coordinate_confidence = ?, coordinate_status = ?, updated_at = ?, "
                "verification_status = CASE WHEN ? = 'verified' THEN 'verified' ELSE verification_status END, "
                "last_verified_at = CASE WHEN ? = 'verified' THEN ? ELSE last_verified_at END "
                "WHERE venue_id = ?",
                (latitude, longitude, source, confidence, status, now_s, status, status, now_s, venue_id))
            self.conn.execute(
                "INSERT INTO venue_coordinate_history(venue_id, old_latitude, old_longitude, latitude, "
                "longitude, coordinate_source, confidence, coordinate_status, actor, reason, changed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (venue_id, venue["latitude"], venue["longitude"], latitude, longitude, source, confidence,
                 status, actor, reason, now_s))
            audit.record(self.conn, actor, "venue.coordinates", "venue", venue_id,
                         {"source": source, "status": status, "reason": reason}, now)
            self._propagate(venue_id, latitude, longitude, now)

    def mark_disputed(self, venue_id: str, *, actor: str, reason: str, now: datetime | None = None) -> None:
        """A person rejected the current coordinates as incorrect; they stay visible but never count as verified."""
        if not reason.strip():
            raise VenueError("a reason is required")
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            venue = self.get(venue_id)
            self.conn.execute("UPDATE venues SET verification_status = 'disputed', coordinate_status = CASE WHEN "
                              "latitude IS NULL THEN coordinate_status ELSE 'unverified' END, updated_at = ? "
                              "WHERE venue_id = ?", (now_s, venue_id))
            self.conn.execute(
                "INSERT INTO venue_coordinate_history(venue_id, old_latitude, old_longitude, latitude, longitude, "
                "coordinate_source, confidence, coordinate_status, actor, reason, changed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'disputed', ?, ?, ?)",
                (venue_id, venue["latitude"], venue["longitude"], venue["latitude"], venue["longitude"],
                 venue["coordinate_source"] or "unknown", venue["coordinate_confidence"], actor,
                 f"rejected: {reason}", now_s))
            audit.record(self.conn, actor, "venue.disputed", "venue", venue_id, {"reason": reason}, now)

    def update_address(self, venue_id: str, *, address: str | None, postal_code: str | None, city: str | None,
                       actor: str, reason: str, now: datetime | None = None) -> None:
        """Correct the postal address. Coordinates are not touched; re-geocode or verify them separately."""
        if not reason.strip():
            raise VenueError("a reason is required")
        address = " ".join((address or "").split()) or None
        postal_code = (postal_code or "").strip() or None
        city = " ".join((city or "").split()) or None
        if address and len(address) > 200 or city and len(city) > 100:
            raise VenueError("address or city is too long")
        if postal_code and not re.fullmatch(r"[0-9A-Za-z -]{3,10}", postal_code):
            raise VenueError("invalid postal code")
        with transaction(self.conn):
            venue = self.get(venue_id)
            self.conn.execute("UPDATE venues SET address = ?, postal_code = ?, city = COALESCE(?, city), "
                              "updated_at = ? WHERE venue_id = ?",
                              (address, postal_code, city, iso(now or utc_now()), venue_id))
            audit.record(self.conn, actor, "venue.address", "venue", venue_id,
                         {"from": [venue["address"], venue["postal_code"], venue["city"]],
                          "to": [address, postal_code, city], "reason": reason}, now)

    def mark_verified(self, venue_id: str, *, actor: str, reason: str, now: datetime | None = None) -> None:
        """A person confirmed the current coordinates; provenance (source, confidence) is kept."""
        if not reason.strip():
            raise VenueError("a reason (how it was checked) is required")
        venue = self.get(venue_id)
        if venue["latitude"] is None:
            raise VenueError("venue has no coordinates to verify")
        self.set_coordinates(venue_id, venue["latitude"], venue["longitude"],
                             source=venue["coordinate_source"] or "manual", status="verified",
                             confidence=venue["coordinate_confidence"], actor=actor,
                             reason=f"verified: {reason}", now=now)

    def _propagate(self, venue_id: str, latitude: float | None, longitude: float | None,
                   now: datetime | None) -> None:
        now_s = iso(now or utc_now())
        # Events whose own source gave coordinates keep them; inherited ones follow the venue.
        rows = self.conn.execute(
            "SELECT event_id FROM events WHERE venue_id = ? AND (coordinate_source = 'venue' OR "
            "latitude IS NULL)", (venue_id,)).fetchall()
        for row in rows:
            self.conn.execute(
                "UPDATE events SET latitude = ?, longitude = ?, coordinate_source = ?, updated_at = ? "
                "WHERE event_id = ?",
                (latitude, longitude, "venue" if latitude is not None else None, now_s, row["event_id"]))
            self.distributor.for_event(row["event_id"], now)

    def seed(self, seeds: Iterable[VenueSeed], *, actor: str = "seed",
             now: datetime | None = None) -> dict[str, int]:
        """Idempotently load curated venues. Existing coordinates are never overwritten."""
        counts = {"created": 0, "existing": 0, "coordinates_added": 0, "aliases": 0}
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            for seed in seeds:
                _validate_seed(seed)
                row = self.find(seed.name, seed.city)
                if row is None:
                    venue_id = str(uuid.uuid4())
                    self.conn.execute(
                        "INSERT INTO venues(venue_id, name, normalized_name, address, city, normalized_city, "
                        "postal_code, country, website, record_source, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (venue_id, seed.name, normalize_text(seed.name), seed.address, seed.city,
                         normalize_text(seed.city), seed.postal_code, seed.country, seed.website,
                         actor, now_s, now_s))
                    counts["created"] += 1
                    row = self.get(venue_id)
                else:
                    counts["existing"] += 1
                    self.conn.execute(
                        "UPDATE venues SET address = COALESCE(address, ?), postal_code = COALESCE(postal_code, ?), "
                        "website = COALESCE(website, ?), updated_at = ? WHERE venue_id = ?",
                        (seed.address, seed.postal_code, seed.website, now_s, row["venue_id"]))
                if row["latitude"] is None and seed.latitude is not None:
                    self.set_coordinates(row["venue_id"], seed.latitude, seed.longitude,
                                         source=seed.coordinate_source, status="unverified",
                                         confidence=seed.coordinate_confidence, actor=actor,
                                         reason="seed", now=now)
                    counts["coordinates_added"] += 1
                # Seed names and aliases match in any city spelling ("København" vs "København V").
                for alias in (seed.name, *seed.aliases):
                    self.add_alias(row["venue_id"], alias, None, now)
                    counts["aliases"] += 1
        return counts

    def missing_coordinates(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM venues WHERE latitude IS NULL ORDER BY name").fetchall()


def _validate_seed(seed: VenueSeed) -> None:
    if not seed.name.strip() or not seed.city.strip():
        raise VenueError("seed venues need a name and a city")
    if seed.postal_code is not None and not _POSTAL.match(seed.postal_code):
        raise VenueError(f"invalid postal code for {seed.name}")
    if not _COUNTRY.match(seed.country):
        raise VenueError(f"invalid country for {seed.name}")
    if seed.website is not None:
        normalize_url(seed.website)
    if (seed.latitude is None) != (seed.longitude is None):
        raise VenueError(f"incomplete coordinates for {seed.name}")
    if seed.latitude is not None:
        validate_coordinates(seed.latitude, seed.longitude)


def load_seed_file(path: Path) -> list[VenueSeed]:
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    venues = data["venues"] if isinstance(data, Mapping) else data
    return [VenueSeed(**{**entry, "aliases": tuple(entry.get("aliases", ()))}) for entry in venues]
