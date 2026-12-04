from __future__ import annotations

import difflib
import hashlib
import json
import math
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Mapping

from . import audit
from .db import iso, transaction, utc_now
from .distribution import Distributor
from .geo import haversine_km, validate_coordinates
from .jobs import JobQueue
from .normalize import normalize_text, normalize_url
from . import review
from .titles import TITLE_FIELD, assess_title_change, field_priority
from .venues import VenueRegistry

EVENT_STATUSES = ("discovered", "pending_verification", "verified", "enriched",
                  "editorially_selected", "published", "cancelled", "completed", "archived")
SOURCE_KINDS = ("organizer", "venue", "ticketing", "aggregator", "government", "news", "manual",
                "other")
TRANSITIONS: dict[str, frozenset[str]] = {
    "discovered": frozenset({"pending_verification", "verified", "cancelled", "completed", "archived"}),
    "pending_verification": frozenset({"verified", "cancelled", "completed", "archived"}),
    "verified": frozenset({"enriched", "editorially_selected", "cancelled", "completed", "archived"}),
    "enriched": frozenset({"editorially_selected", "cancelled", "completed", "archived"}),
    "editorially_selected": frozenset({"published", "cancelled", "completed", "archived"}),
    "published": frozenset({"cancelled", "completed", "archived"}),
    "cancelled": frozenset({"verified", "archived"}),
    "completed": frozenset({"archived"}),
    "archived": frozenset(),
}
SAME_PLACE_KM = 0.5
FUZZY_PLACE_KM = 2.0
FUZZY_TITLE_RATIO = 0.85
MAX_PAYLOAD_BYTES = 1_000_000

_SOURCE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TIMEZONE = re.compile(r"^[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+)*$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
# Columns a source may fill or (with sufficient trust) overwrite on an existing event.
_UPDATABLE = ("canonical_title", "description", "long_description", "category", "subcategory",
              "venue_name", "address", "city", "start_datetime", "end_datetime", "time_precision",
              "timezone", "organizer_name", "organizer_url", "official_event_url", "ticket_url",
              "price_text", "price_min", "price_max", "currency")
_TIMING = ("start_datetime", "end_datetime", "time_precision")
# Fields with configurable source precedence; 'timing' covers start/end/precision, 'default' all others.
PRECEDENCE_FIELDS = ("default", "title", "timing") + tuple(
    key for key in _UPDATABLE if key != "canonical_title" and key not in _TIMING)
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HASHED = _UPDATABLE + ("latitude", "longitude", "event_status")


class EventError(ValueError):
    pass


@dataclass(frozen=True)
class SourceEvent:
    """One event as reported by one source. All fields are untrusted input."""
    source_id: str
    external_id: str
    title: str
    start_datetime: str
    end_datetime: str | None = None
    timezone: str = "Europe/Copenhagen"
    description: str | None = None
    long_description: str | None = None
    category: str | None = None
    subcategory: str | None = None
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    organizer_name: str | None = None
    organizer_url: str | None = None
    official_event_url: str | None = None
    ticket_url: str | None = None
    price_text: str | None = None
    price_min: float | None = None
    price_max: float | None = None
    currency: str | None = None
    status: str = "scheduled"
    source_url: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IngestResult:
    event_id: str
    outcome: str  # created | updated | unchanged | possible_duplicate
    match_level: int | None
    changes: dict[str, Any] = field(default_factory=dict)


def _text(value: Any, name: str, limit: int, *, single_line: bool = True) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EventError(f"{name} must be text")
    value = " ".join(value.split()) if single_line else value.strip()
    if not value:
        return None
    if len(value) > limit:
        raise EventError(f"{name} exceeds {limit} characters")
    return value


def _url(value: Any, name: str) -> str | None:
    value = _text(value, name, 2000)
    if value is None:
        return None
    try:
        normalize_url(value)
    except ValueError as exc:
        raise EventError(f"{name}: {exc}") from None
    return value


def _moment(value: Any, name: str) -> tuple[str, str, date]:
    """Return (ISO text, precision, comparable value). Dates are all-day; times need an offset."""
    if not isinstance(value, str):
        raise EventError(f"{name} must be an ISO 8601 string")
    value = value.strip()
    if _DATE_ONLY.match(value):
        try:
            return value, "date", date.fromisoformat(value)
        except ValueError:
            raise EventError(f"{name} is not a valid date") from None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise EventError(f"{name} is not a valid ISO 8601 datetime") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise EventError(f"{name} must include a UTC offset")
    return parsed.isoformat(), "datetime", parsed


def _day(value: date) -> date:
    return value.date() if isinstance(value, datetime) else value


def _price(value: Any, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or value < 0:
        raise EventError(f"{name} must be a non-negative number")
    return float(value)


def _clean(item: SourceEvent) -> dict[str, Any]:
    if not isinstance(item.source_id, str) or not _SOURCE_ID.match(item.source_id):
        raise EventError("source_id is invalid")
    external_id = _text(item.external_id, "external_id", 500)
    title = _text(item.title, "title", 500)
    if external_id is None or title is None:
        raise EventError("external_id and title are required")
    start_text, precision, start = _moment(item.start_datetime, "start_datetime")
    end_text, _, end = _moment(item.end_datetime, "end_datetime") if item.end_datetime else (None, None, None)
    if end is not None and (_day(end) < _day(start) or (
            isinstance(end, datetime) and isinstance(start, datetime) and end < start)):
        raise EventError("end_datetime is before start_datetime")
    if not isinstance(item.timezone, str) or not _TIMEZONE.match(item.timezone):
        raise EventError("timezone must be an IANA name such as Europe/Copenhagen")
    if (item.latitude is None) != (item.longitude is None):
        raise EventError("latitude and longitude must be given together")
    lat = lon = None
    if item.latitude is not None:
        try:
            lat, lon = validate_coordinates(item.latitude, item.longitude)
        except ValueError as exc:
            raise EventError(str(exc)) from None
    price_min, price_max = _price(item.price_min, "price_min"), _price(item.price_max, "price_max")
    if price_min is not None and price_max is not None and price_min > price_max:
        raise EventError("price_min is greater than price_max")
    currency = _text(item.currency, "currency", 3)
    if currency is not None and not _CURRENCY.match(currency):
        raise EventError("currency must be an ISO 4217 code")
    if item.status not in ("scheduled", "cancelled"):
        raise EventError("status must be 'scheduled' or 'cancelled'")
    if not isinstance(item.raw, Mapping):
        raise EventError("raw must be a mapping")
    return {
        "external_id": external_id,
        "canonical_title": title,
        "description": _text(item.description, "description", 10_000, single_line=False),
        "long_description": _text(item.long_description, "long_description", 100_000,
                                  single_line=False),
        "category": _text(item.category, "category", 100),
        "subcategory": _text(item.subcategory, "subcategory", 100),
        "venue_name": _text(item.venue_name, "venue_name", 300),
        "address": _text(item.address, "address", 500),
        "city": _text(item.city, "city", 200),
        "latitude": lat,
        "longitude": lon,
        "coordinate_source": "source" if lat is not None else None,
        "start_datetime": start_text,
        "end_datetime": end_text,
        "time_precision": precision,
        "timezone": item.timezone,
        "organizer_name": _text(item.organizer_name, "organizer_name", 300),
        "organizer_url": _url(item.organizer_url, "organizer_url"),
        "official_event_url": _url(item.official_event_url, "official_event_url"),
        "ticket_url": _url(item.ticket_url, "ticket_url"),
        "price_text": _text(item.price_text, "price_text", 200),
        "price_min": price_min,
        "price_max": price_max,
        "currency": currency,
        "status": item.status,
        "source_url": _url(item.source_url, "source_url"),
    }


def _derived(values: Mapping[str, Any]) -> dict[str, Any]:
    url = values.get("official_event_url")
    return {
        "normalized_title": normalize_text(values["canonical_title"]),
        "normalized_venue": normalize_text(values.get("venue_name")),
        # The local calendar date as published by the source (its own UTC offset).
        "start_date": values["start_datetime"][:10],
        "official_url_key": normalize_url(url) if url else None,
    }


def _hash(values: Mapping[str, Any]) -> str:
    data = json.dumps({key: values.get(key) for key in sorted(values)}, sort_keys=True, default=str)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


class EventStore:
    """Canonical event storage: one record per real-world event, with provenance and history."""

    def __init__(self, conn: sqlite3.Connection, distributor: Distributor | None = None):
        self.conn = conn
        self.queue = JobQueue(conn)
        self.distributor = distributor or Distributor(conn, self.queue)
        self.venues = VenueRegistry(conn, self.distributor)

    def register_source(self, source_id: str, name: str, kind: str, *, base_url: str | None = None,
                        trust_rank: int = 50, editorial: bool | None = None,
                        now: datetime | None = None) -> None:
        if not _SOURCE_ID.match(source_id or ""):
            raise EventError("source_id must be a lowercase slug")
        if kind not in SOURCE_KINDS:
            raise EventError(f"kind must be one of {', '.join(SOURCE_KINDS)}")
        if isinstance(trust_rank, bool) or not isinstance(trust_rank, int) or not 0 <= trust_rank <= 100:
            raise EventError("trust_rank must be an integer between 0 and 100")
        name = _text(name, "name", 200)
        if name is None:
            raise EventError("name is required")
        base_url = _url(base_url, "base_url")
        editorial = kind == "manual" if editorial is None else bool(editorial)
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO event_sources(source_id, name, kind, base_url, trust_rank, editorial, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(source_id) DO UPDATE SET "
                "name = excluded.name, kind = excluded.kind, base_url = excluded.base_url, "
                "trust_rank = excluded.trust_rank, editorial = excluded.editorial, updated_at = excluded.updated_at",
                (source_id, name, kind, base_url, trust_rank, int(editorial), now_s, now_s))

    def set_precedence(self, field: str, source_id: str, priority: int, *, now: datetime | None = None) -> None:
        """Override the trust rank of one source for one field (e.g. 'title')."""
        if field not in PRECEDENCE_FIELDS:
            raise EventError(f"field must be one of {', '.join(PRECEDENCE_FIELDS)}")
        if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 100:
            raise EventError("priority must be an integer between 0 and 100")
        with transaction(self.conn):
            if self.conn.execute("SELECT 1 FROM event_sources WHERE source_id = ?", (source_id,)).fetchone() is None:
                raise EventError(f"Unknown source {source_id!r}")
            self.conn.execute(
                "INSERT INTO field_precedence(field, source_id, priority, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(field, source_id) DO UPDATE SET priority = excluded.priority, "
                "updated_at = excluded.updated_at", (field, source_id, priority, iso(now or utc_now())))
            audit.record(self.conn, "admin", "source.precedence", "source", source_id,
                         {"field": field, "priority": priority}, now)

    def set_display_title(self, event_id: str, title: str, *, actor: str, now: datetime | None = None) -> None:
        """A manual editorial title; never overwritten automatically afterwards."""
        title = _text(title, "display_title", 500)
        if title is None:
            raise EventError("display_title is required")
        with transaction(self.conn):
            event = self.get(event_id)
            self._write_titles(event, actor, now, display_title=title, display_title_source="manual")

    def set_canonical_title(self, event_id: str, title: str, *, source_id: str | None, actor: str,
                            reason: str = "", now: datetime | None = None) -> None:
        title = _text(title, "canonical_title", 500)
        if title is None:
            raise EventError("canonical_title is required")
        with transaction(self.conn):
            event = self.get(event_id)
            self._write_titles(event, actor, now, reason=reason, canonical_title=title,
                               normalized_title=normalize_text(title),
                               title_source_id=source_id or event["title_source_id"])

    def set_reviewed_field(self, event_id: str, field: str, value: Any, *, actor: str, reason: str = "",
                           now: datetime | None = None) -> None:
        """Apply an accepted review proposal for a simple metadata field."""
        if field not in ("ticket_url", "category", "organizer_name"):
            raise EventError(f"{field} cannot be set through review")
        value = _url(value, field) if field.endswith("_url") else _text(value, field, 200)
        with transaction(self.conn):
            event = self.get(event_id)
            self._write_titles(event, actor, now, reason=reason, **{field: value})

    def flag_duplicate(self, event_id: str, other_id: str, *, actor: str, reason: str,
                       now: datetime | None = None) -> int:
        """A person suspects two events are the same. Nothing is merged; the pair waits for review."""
        if event_id == other_id:
            raise EventError("an event cannot duplicate itself")
        if not reason.strip():
            raise EventError("a reason is required")
        with transaction(self.conn):
            self.get(event_id)
            self.get(other_id)
            self.conn.execute(
                "INSERT INTO duplicate_candidates(event_id, possible_duplicate_of, score, reason, created_at) "
                "VALUES (?, ?, 1.0, ?, ?) ON CONFLICT(event_id, possible_duplicate_of) DO NOTHING",
                (event_id, other_id, f"flagged by {actor}: {reason[:300]}", iso(now or utc_now())))
            row = self.conn.execute("SELECT candidate_id FROM duplicate_candidates WHERE event_id = ? AND "
                                    "possible_duplicate_of = ?", (event_id, other_id)).fetchone()
            audit.record(self.conn, actor, "event.duplicate_flagged", "event", event_id,
                         {"other": other_id, "reason": reason}, now)
        return row["candidate_id"]

    def resolve_duplicate(self, candidate_id: int, *, confirmed: bool, actor: str, note: str = "",
                          now: datetime | None = None) -> None:
        """Record a person's decision. Confirming does not merge records automatically."""
        with transaction(self.conn):
            changed = self.conn.execute(
                "UPDATE duplicate_candidates SET status = ?, resolved_at = ? WHERE candidate_id = ? AND "
                "status = 'pending'", ("confirmed" if confirmed else "rejected", iso(now or utc_now()),
                                       candidate_id)).rowcount
            if not changed:
                raise EventError("duplicate candidate is not pending")
            audit.record(self.conn, actor, "event.duplicate_confirmed" if confirmed else "event.duplicate_rejected",
                         "duplicate", str(candidate_id), {"note": note}, now)

    def merge_duplicate(self, candidate_id: int, *, keep: str, actor: str, note: str = "",
                        now: datetime | None = None) -> str:
        """Confirm a pair and fold the other event into `keep`: its source records point to `keep` from now on (so
        the next run of that source updates the kept event and counts as a second source), and it is archived.
        Returns the archived event id."""
        row = self.conn.execute("SELECT * FROM duplicate_candidates WHERE candidate_id = ?", (candidate_id,)).fetchone()
        if row is None or row["status"] != "pending":
            raise EventError("duplicate candidate is not pending")
        pair = {row["event_id"], row["possible_duplicate_of"]}
        if keep not in pair:
            raise EventError("the kept event must be one of the pair")
        (drop,) = pair - {keep}
        self.resolve_duplicate(candidate_id, confirmed=True, actor=actor, note=note, now=now)
        with transaction(self.conn):
            moved = self.conn.execute("UPDATE event_source_records SET event_id = ? WHERE event_id = ?",
                                      (keep, drop)).rowcount
            audit.record(self.conn, actor, "event.duplicate_merged", "event", keep,
                         {"archived": drop, "source_records": moved, "note": note}, now)
        if self.get(drop)["event_status"] != "archived":
            self.transition(drop, "archived", actor=actor, reason=f"duplicate of {keep}", now=now)
        return drop

    def reopen_duplicate(self, candidate_id: int, *, actor: str, note: str, now: datetime | None = None) -> None:
        """Put a rejected pair back to pending. Confirmed pairs stay confirmed; the audit keeps the earlier decision."""
        with transaction(self.conn):
            row = self.conn.execute("SELECT * FROM duplicate_candidates WHERE candidate_id = ?", (candidate_id,)).fetchone()
            if row is None or row["status"] != "rejected":
                raise EventError("only rejected duplicate candidates can be reopened")
            self.conn.execute("UPDATE duplicate_candidates SET status = 'pending', resolved_at = NULL WHERE "
                              "candidate_id = ?", (candidate_id,))
            audit.record(self.conn, actor, "event.duplicate_reopened", "duplicate", str(candidate_id),
                         {"note": note, "previous_resolved_at": row["resolved_at"]}, now)

    def _write_titles(self, event: sqlite3.Row, actor: str, now: datetime | None, reason: str = "",
                      **columns: Any) -> None:
        now_s = iso(now or utc_now())
        version = event["version"] + 1
        values = {key: event[key] for key in _HASHED} | {
            key: value for key, value in columns.items() if key in _HASHED}
        assignments = ", ".join(f"{name} = ?" for name in columns)
        self.conn.execute(
            f"UPDATE events SET {assignments}, content_hash = ?, version = ?, updated_at = ? WHERE event_id = ?",
            (*columns.values(), _hash(values), version, now_s, event["event_id"]))
        changes = {key: [event[key], value] for key, value in columns.items() if key != "normalized_title"}
        if reason:
            changes["reason"] = reason
        self._change(event["event_id"], version, "updated", changes, None, actor, now_s)
        audit.record(self.conn, actor, "event.titles", "event", event["event_id"], changes, now)

    def get(self, event_id: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
        if row is None:
            raise EventError(f"Unknown event {event_id}")
        return row

    def ingest(self, item: SourceEvent, *, actor: str = "ingest",
               now: datetime | None = None) -> IngestResult:
        values = _clean(item)
        payload = json.dumps({"fields": values, "raw": dict(item.raw)}, sort_keys=True, default=str)
        if len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            raise EventError("source payload is too large")
        payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            source = self.conn.execute(
                "SELECT * FROM event_sources WHERE source_id = ?", (item.source_id,)).fetchone()
            if source is None:
                raise EventError(f"Unknown source {item.source_id!r}; register it first")
            record = self.conn.execute(
                "SELECT * FROM event_source_records WHERE source_id = ? AND external_id = ?",
                (item.source_id, values["external_id"])).fetchone()
            if record is not None and record["payload_hash"] == payload_hash:
                self.conn.execute("UPDATE event_source_records SET last_seen_at = ? WHERE record_id = ?",
                                  (now_s, record["record_id"]))
                return IngestResult(record["event_id"], "unchanged", 1)
            venue = self._resolve_venue(values, item.source_id, now)
            if venue is not None and values["latitude"] is None and venue["latitude"] is not None:
                values["latitude"], values["longitude"] = venue["latitude"], venue["longitude"]
                values["coordinate_source"] = "venue"
            organizer_id = self._resolve_organizer(values, now_s)
            derived = _derived(values)
            if record is not None:
                match: tuple[str, int] | None = (record["event_id"], 1)
            else:
                match = self._match(values, derived, venue["venue_id"] if venue else None)
            if match is None:
                return self._create(item, source, values, derived, venue, organizer_id, payload,
                                    payload_hash, actor, now, now_s)
            event_id, level = match
            self._save_record(item.source_id, values, event_id, level, payload, payload_hash, now_s)
            changes = self._update(event_id, source, values, venue, organizer_id, actor, now, now_s)
            return IngestResult(event_id, "updated" if changes else "unchanged", level, changes)

    def transition(self, event_id: str, new_status: str, *, actor: str, reason: str = "",
                   now: datetime | None = None) -> None:
        if new_status not in EVENT_STATUSES:
            raise EventError(f"Unknown status {new_status!r}")
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            event = self.get(event_id)
            current = event["event_status"]
            if new_status == current:
                return
            if new_status not in TRANSITIONS[current]:
                raise EventError(f"Transition {current} -> {new_status} is not allowed")
            version = event["version"] + 1
            values = {key: event[key] for key in _HASHED} | {"event_status": new_status}
            self.conn.execute(
                "UPDATE events SET event_status = ?, version = ?, content_hash = ?, updated_at = ? "
                "WHERE event_id = ?", (new_status, version, _hash(values), now_s, event_id))
            self._change(event_id, version, "status", {"event_status": [current, new_status],
                                                         "reason": reason}, None, actor, now_s)
            audit.record(self.conn, actor, "event.status", "event", event_id,
                         {"from": current, "to": new_status, "reason": reason}, now)
            if new_status == "cancelled":
                self._notify_sites("event_cancelled", event_id, version, priority=10, now=now)
            elif current == "cancelled":
                self.distributor.for_event(event_id, now)

    # -- internals -------------------------------------------------------------------------------

    def _resolve_venue(self, values: dict[str, Any], source_id: str, now: datetime | None) -> sqlite3.Row | None:
        if not values["venue_name"]:
            return None
        return self.venues.resolve(values["venue_name"], values["city"], address=values["address"],
                                   latitude=values["latitude"], longitude=values["longitude"],
                                   record_source=f"source:{source_id}", now=now)

    def _resolve_organizer(self, values: dict[str, Any], now_s: str) -> str | None:
        if not values["organizer_name"]:
            return None
        key = normalize_text(values["organizer_name"])
        row = self.conn.execute("SELECT organizer_id FROM organizers WHERE normalized_name = ?",
                                (key,)).fetchone()
        if row is not None:
            return row["organizer_id"]
        organizer_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO organizers(organizer_id, name, normalized_name, url, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (organizer_id, values["organizer_name"], key, values["organizer_url"], now_s, now_s))
        return organizer_id

    def _match(self, values: dict[str, Any], derived: dict[str, Any],
               venue_id: str | None) -> tuple[str, int] | None:
        date = derived["start_date"]
        if derived["official_url_key"]:
            rows = self.conn.execute(
                "SELECT event_id FROM events WHERE official_url_key = ? AND start_date = ? "
                "AND event_status != 'archived' LIMIT 2", (derived["official_url_key"], date)).fetchall()
            if len(rows) == 1:
                return rows[0]["event_id"], 2
        same_title = self.conn.execute(
            "SELECT event_id, venue_id, normalized_venue, latitude, longitude FROM events "
            "WHERE normalized_title = ? AND start_date = ? AND event_status != 'archived'",
            (derived["normalized_title"], date)).fetchall()
        by_venue = [row for row in same_title if (venue_id and row["venue_id"] == venue_id) or (
            derived["normalized_venue"] and row["normalized_venue"] == derived["normalized_venue"])]
        if len(by_venue) == 1:
            return by_venue[0]["event_id"], 3
        if values["latitude"] is not None:
            nearby = [row for row in same_title if row["latitude"] is not None and haversine_km(
                values["latitude"], values["longitude"], row["latitude"], row["longitude"]
            ) <= SAME_PLACE_KM]
            if len(nearby) == 1:
                return nearby[0]["event_id"], 4
        return None

    def _fuzzy_candidates(self, values: dict[str, Any], derived: dict[str, Any]) -> list[tuple[str, float]]:
        city = normalize_text(values["city"])
        found = []
        for row in self.conn.execute(
                "SELECT event_id, normalized_title, city, latitude, longitude FROM events "
                "WHERE start_date = ? AND event_status != 'archived'", (derived["start_date"],)):
            ratio = difflib.SequenceMatcher(None, derived["normalized_title"],
                                            row["normalized_title"]).ratio()
            if ratio < FUZZY_TITLE_RATIO:
                continue
            same_city = bool(city) and normalize_text(row["city"]) == city
            near = (values["latitude"] is not None and row["latitude"] is not None and haversine_km(
                values["latitude"], values["longitude"], row["latitude"], row["longitude"]
            ) <= FUZZY_PLACE_KM)
            if same_city or near:
                found.append((row["event_id"], round(ratio, 4)))
        return found

    def _create(self, item: SourceEvent, source: sqlite3.Row, values: dict[str, Any],
                derived: dict[str, Any], venue: sqlite3.Row | None, organizer_id: str | None,
                payload: str, payload_hash: str, actor: str, now: datetime | None,
                now_s: str) -> IngestResult:
        candidates = self._fuzzy_candidates(values, derived)
        if values["status"] == "cancelled":
            status = "cancelled"
        else:
            status = "pending_verification" if candidates else "discovered"
        event_id = str(uuid.uuid4())
        row = {key: values[key] for key in _UPDATABLE} | {
            "latitude": values["latitude"], "longitude": values["longitude"], "event_status": status}
        self.conn.execute(
            "INSERT INTO events(event_id, canonical_title, original_title, normalized_title, description, "
            "long_description, category, subcategory, venue_id, venue_name, normalized_venue, address, "
            "city, latitude, longitude, start_datetime, end_datetime, start_date, timezone, organizer_id, "
            "organizer_name, organizer_url, official_event_url, official_url_key, ticket_url, price_text, "
            "price_min, price_max, currency, event_status, primary_source_id, content_hash, version, "
            "created_at, updated_at, time_precision, coordinate_source, title_source_id, display_title, "
            "display_title_source) VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "1, ?, ?, ?, ?, ?, ?, ?)",
            (event_id, values["canonical_title"], values["canonical_title"], derived["normalized_title"],
             values["description"], values["long_description"], values["category"],
             values["subcategory"], venue["venue_id"] if venue else None, values["venue_name"],
             derived["normalized_venue"], values["address"], values["city"], values["latitude"],
             values["longitude"], values["start_datetime"], values["end_datetime"],
             derived["start_date"], values["timezone"], organizer_id, values["organizer_name"],
             values["organizer_url"], values["official_event_url"], derived["official_url_key"],
             values["ticket_url"], values["price_text"], values["price_min"], values["price_max"],
             values["currency"], status, source["source_id"], _hash(row), now_s, now_s,
             values["time_precision"], values["coordinate_source"], source["source_id"],
             values["canonical_title"] if source["editorial"] else None,
             f"source:{source['source_id']}" if source["editorial"] else None))
        self._save_record(item.source_id, values, event_id, 0, payload, payload_hash, now_s)
        self._change(event_id, 1, "created", {"event_status": status}, source["source_id"], actor, now_s)
        for other_id, score in candidates:
            self.conn.execute(
                "INSERT INTO duplicate_candidates(event_id, possible_duplicate_of, score, reason, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (event_id, other_id, score, "similar title on the same date and place", now_s))
        audit.record(self.conn, actor, "event.created", "event", event_id,
                     {"source": source["source_id"], "status": status,
                      "duplicate_candidates": len(candidates)}, now)
        self.distributor.for_event(event_id, now)
        return IngestResult(event_id, "possible_duplicate" if candidates else "created", None)

    def _save_record(self, source_id: str, values: dict[str, Any], event_id: str, level: int,
                     payload: str, payload_hash: str, now_s: str) -> None:
        self.conn.execute(
            "INSERT INTO event_source_records(event_id, source_id, external_id, source_url, match_level, "
            "payload_hash, payload_json, first_seen_at, last_seen_at, source_title) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(source_id, external_id) DO UPDATE SET source_url = excluded.source_url, "
            "payload_hash = excluded.payload_hash, payload_json = excluded.payload_json, "
            "last_seen_at = excluded.last_seen_at, source_title = excluded.source_title",
            (event_id, source_id, values["external_id"], values["source_url"], level, payload_hash,
             payload, now_s, now_s, values["canonical_title"]))

    def _update(self, event_id: str, source: sqlite3.Row, values: dict[str, Any],
                venue: sqlite3.Row | None, organizer_id: str | None, actor: str,
                now: datetime | None, now_s: str) -> dict[str, Any]:
        event = self.get(event_id)
        primary_id = event["primary_source_id"]
        primary_rank = self.conn.execute("SELECT trust_rank FROM event_sources WHERE source_id = ?",
                                         (primary_id,)).fetchone()["trust_rank"]

        def authoritative_for(field: str) -> bool:
            return field_priority(self.conn, field, source["source_id"]) >= field_priority(
                self.conn, field, primary_id)

        authoritative = authoritative_for("default")
        current = {key: event[key] for key in _HASHED}
        merged = dict(current)
        changes: dict[str, Any] = {}
        same_day = values["start_datetime"][:10] == (current["start_datetime"] or "")[:10]
        # A date-only source may add a time to the same day; it may never remove one.
        upgrade = same_day and current["time_precision"] == "date" and values["time_precision"] == "datetime"
        downgrade = same_day and current["time_precision"] == "datetime" and values["time_precision"] == "date"
        for key in _UPDATABLE:
            new = values[key]
            if key == "canonical_title" or new is None or new == current[key] or (downgrade and key in _TIMING):
                continue
            field = "timing" if key in _TIMING else key
            if current[key] in (None, "") or authoritative_for(field) or (upgrade and key in _TIMING):
                merged[key] = new
                changes[key] = [current[key], new]
        title_source = self._title_decision(event, source, values["canonical_title"], merged, changes, now)
        display = self._display_decision(event, source, values["canonical_title"], changes, now)
        coordinate_source = event["coordinate_source"]
        incoming_from_venue = values["coordinate_source"] == "venue"
        if values["latitude"] is not None and (values["latitude"], values["longitude"]) != (
                current["latitude"], current["longitude"]) and (
                current["latitude"] is None or (authoritative and not incoming_from_venue)):
            merged["latitude"], merged["longitude"] = values["latitude"], values["longitude"]
            coordinate_source = values["coordinate_source"]
            changes["coordinates"] = [[current["latitude"], current["longitude"]],
                                      [values["latitude"], values["longitude"]]]
        cancel = values["status"] == "cancelled" and event["event_status"] not in (
            "cancelled", "completed", "archived")
        verification = event["verification_status"]
        if cancel and not authoritative:
            # A less trusted source reporting a cancellation is flagged, not applied.
            verification = "disputed"
            changes["reported_status"] = [event["event_status"], "cancelled"]
            review.flag(self.conn, "event", event_id, "event_status", event["event_status"], "cancelled",
                        source_id=source["source_id"], reason="cancellation reported by a less trusted source",
                        now=now)
            cancel = False
        if not changes:
            if cancel:
                self.transition(event_id, "cancelled", actor=actor,
                                reason=f"reported by source {source['source_id']}", now=now)
                return {"event_status": [event["event_status"], "cancelled"]}
            return {}
        derived = _derived(merged)
        version = event["version"] + 1
        primary = source["source_id"] if source["trust_rank"] > primary_rank else event["primary_source_id"]
        self.conn.execute(
            "UPDATE events SET canonical_title = ?, normalized_title = ?, description = ?, "
            "long_description = ?, category = ?, subcategory = ?, venue_id = COALESCE(?, venue_id), "
            "venue_name = ?, normalized_venue = ?, address = ?, city = ?, latitude = ?, longitude = ?, "
            "start_datetime = ?, end_datetime = ?, start_date = ?, timezone = ?, time_precision = ?, "
            "coordinate_source = ?, "
            "organizer_id = COALESCE(?, organizer_id), organizer_name = ?, organizer_url = ?, "
            "official_event_url = ?, official_url_key = ?, ticket_url = ?, price_text = ?, price_min = ?, "
            "price_max = ?, currency = ?, verification_status = ?, primary_source_id = ?, "
            "title_source_id = ?, display_title = ?, display_title_source = ?, "
            "content_hash = ?, version = ?, updated_at = ? WHERE event_id = ?",
            (merged["canonical_title"], derived["normalized_title"], merged["description"],
             merged["long_description"], merged["category"], merged["subcategory"],
             venue["venue_id"] if venue and ("venue_name" in changes or event["venue_id"] is None)
             else None, merged["venue_name"],
             derived["normalized_venue"], merged["address"], merged["city"], merged["latitude"],
             merged["longitude"], merged["start_datetime"], merged["end_datetime"],
             derived["start_date"], merged["timezone"], merged["time_precision"], coordinate_source,
             organizer_id if "organizer_name" in changes else None, merged["organizer_name"],
             merged["organizer_url"], merged["official_event_url"], derived["official_url_key"],
             merged["ticket_url"], merged["price_text"], merged["price_min"], merged["price_max"],
             merged["currency"], verification, primary, title_source, display[0], display[1],
             _hash(merged), version, now_s, event_id))
        self._change(event_id, version, "updated", changes, source["source_id"], actor, now_s)
        audit.record(self.conn, actor, "event.updated", "event", event_id,
                     {"source": source["source_id"], "fields": sorted(changes)}, now)
        if "coordinates" in changes:
            self.distributor.for_event(event_id, now)
        self._notify_sites("event_updated", event_id, version, now=now)
        if cancel:
            self.transition(event_id, "cancelled", actor=actor,
                            reason=f"reported by source {source['source_id']}", now=now)
        return changes

    def _title_decision(self, event: sqlite3.Row, source: sqlite3.Row, proposed: str, merged: dict[str, Any],
                        changes: dict[str, Any], now: datetime | None) -> str:
        """Apply a canonical title change only when it is safe; otherwise keep it as provenance or flag it."""
        current = event["canonical_title"]
        owner = event["title_source_id"] or event["primary_source_id"]
        if proposed == current:
            return owner
        kind = assess_title_change(current, proposed)
        if source["source_id"] == owner:
            apply = kind != "less_descriptive"
        else:
            incoming = field_priority(self.conn, TITLE_FIELD, source["source_id"])
            if incoming <= field_priority(self.conn, TITLE_FIELD, owner):
                return owner  # lower or equal precedence: provenance only
            apply = kind in ("cosmetic", "more_descriptive")
        if apply:
            merged["canonical_title"] = proposed
            changes["canonical_title"] = [current, proposed]
            return source["source_id"]
        review.flag(self.conn, "event", event["event_id"], "canonical_title", current, proposed,
                    source_id=source["source_id"], reason=f"{kind} title proposed by {source['source_id']}",
                    now=now)
        return owner

    def _display_decision(self, event: sqlite3.Row, source: sqlite3.Row, proposed: str,
                          changes: dict[str, Any], now: datetime | None) -> tuple[str | None, str | None]:
        """Only editorial sources set the display title; a manual display title is never overwritten."""
        current, origin = event["display_title"], event["display_title_source"]
        if not source["editorial"] or proposed == current:
            return current, origin
        if origin == "manual":
            review.flag(self.conn, "event", event["event_id"], "display_title", current, proposed,
                        source_id=source["source_id"], reason="editorial source differs from manual title",
                        now=now)
            return current, origin
        changes["display_title"] = [current, proposed]
        return proposed, f"source:{source['source_id']}"

    def _change(self, event_id: str, version: int, change_type: str, changes: dict[str, Any],
                source_id: str | None, actor: str, now_s: str) -> None:
        self.conn.execute(
            "INSERT INTO event_changes(event_id, version, change_type, changes_json, source_id, actor, "
            "changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (event_id, version, change_type, json.dumps(changes, sort_keys=True, default=str),
             source_id, actor, now_s))

    def _notify_sites(self, job_type: str, event_id: str, version: int, priority: int = 100,
                      now: datetime | None = None) -> None:
        for link in self.conn.execute(
                "SELECT site_id FROM event_site_links WHERE event_id = ? AND active = 1",
                (event_id,)).fetchall():
            self.queue.enqueue(job_type, {"event_id": event_id, "site_id": link["site_id"],
                                          "event_version": version},
                               f"{job_type}:{event_id}:{link['site_id']}:{version}", priority=priority, now=now)
