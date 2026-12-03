from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .. import audit
from ..db import iso, transaction, utc_now
from ..events import EventError, EventStore, SourceEvent
from ..sources.base import local_start

SOURCE_ID = "eventcph-register"
REQUIRED_COLUMNS = ("event_slug", "title", "event_date", "start_time", "timezone", "venue", "official_url")
_POSTAL_CITY = re.compile(r"^(\d{4})\s+(.+)$")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


@dataclass
class ImportSummary:
    batch_id: str
    file_sha256: str
    rows: int = 0
    outcomes: dict[str, int] = field(default_factory=dict)
    incomplete: int = 0
    missing_coordinates: int = 0


@dataclass(frozen=True)
class ParsedVenue:
    name: str | None
    parents: tuple[str, ...]
    address: str | None
    postal_code: str | None
    city: str | None


def parse_venue(text: str) -> ParsedVenue:
    """Split 'Name, [Parent,] Street 1, 1234 City' into parts. Unspecific text yields no name."""
    text = " ".join(text.split())
    if not text or ";" in text:
        return ParsedVenue(None, (), None, None, None)
    parts = [part.strip() for part in text.split(",") if part.strip()]
    postal = city = None
    if len(parts) > 1:
        match = _POSTAL_CITY.match(parts[-1])
        postal, city = (match[1], match[2]) if match else (None, parts[-1])
        parts = parts[:-1]
    name, middle = parts[0], parts[1:]
    parents = tuple(part for part in middle if not re.search(r"\d", part))
    address = ", ".join(part for part in middle if re.search(r"\d", part)) or None
    if address is None and re.search(r"\d", name) and not middle:
        address = name
    return ParsedVenue(name, parents, address, postal, city)


class EventRegisterImporter:
    """Read-only import of EventCPH's redaktion/eventregister.csv into the canonical store."""

    def __init__(self, conn: sqlite3.Connection, store: EventStore | None = None):
        self.conn = conn
        self.store = store or EventStore(conn)

    def run(self, path: Path, *, now: datetime | None = None) -> ImportSummary:
        data = path.read_bytes()  # the file is only ever read
        digest = hashlib.sha256(data).hexdigest()
        self.store.register_source(SOURCE_ID, "EventCPH event register", "manual", trust_rank=70, now=now)
        batch_id = str(uuid.uuid4())
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO import_batches(batch_id, importer, source_id, file_path, file_sha256, file_bytes, "
                "status, started_at) VALUES (?, 'eventregister_csv', ?, ?, ?, ?, 'running', ?)",
                (batch_id, SOURCE_ID, str(path), digest, len(data), now_s))
        summary = ImportSummary(batch_id, digest)
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        missing = [column for column in REQUIRED_COLUMNS if column not in (reader.fieldnames or [])]
        if missing:
            self._close(batch_id, "failed", {"error": f"missing columns: {', '.join(missing)}"}, now)
            raise ValueError(f"eventregister.csv lacks columns: {', '.join(missing)}")
        for row_number, row in enumerate(reader, start=2):  # row 1 is the header
            summary.rows += 1
            outcome, event_id, issues = self._row(row_number, row, now)
            summary.outcomes[outcome] = summary.outcomes.get(outcome, 0) + 1
            complete = not any(issue["kind"].startswith("missing") for issue in issues)
            summary.incomplete += not complete
            summary.missing_coordinates += any(issue["kind"] == "missing_coordinates" for issue in issues)
            with transaction(self.conn):
                self.conn.execute(
                    "INSERT INTO import_rows(batch_id, row_number, source_row_key, outcome, event_id, complete, "
                    "issues_json, raw_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (batch_id, row_number, (row.get("event_slug") or "").strip(), outcome, event_id,
                     int(complete), json.dumps(issues, ensure_ascii=False),
                     json.dumps(row, ensure_ascii=False)))
        self._close(batch_id, "completed", {"rows": summary.rows, "outcomes": summary.outcomes,
                                            "incomplete": summary.incomplete,
                                            "missing_coordinates": summary.missing_coordinates}, now)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError("eventregister.csv changed during import; batch is not reliable")
        return summary

    def _row(self, row_number: int, row: dict[str, Any], now: datetime | None) -> tuple[str, str | None, list]:
        issues: list[dict[str, str]] = []
        try:
            item = self._to_event(row_number, row, issues)
            result = self.store.ingest(item, actor="import:eventregister", now=now)
        except (EventError, ValueError) as exc:
            issues.append({"kind": "rejected", "detail": str(exc)})
            return "rejected", None, issues
        event = self.store.get(result.event_id)
        if event["latitude"] is None:
            issues.append({"kind": "missing_coordinates", "detail": "venue has no known coordinates"})
        if result.outcome == "possible_duplicate":
            issues.append({"kind": "possible_duplicate", "detail": "similar event exists; held for review"})
        return result.outcome, result.event_id, issues

    def _to_event(self, row_number: int, row: dict[str, Any], issues: list[dict[str, str]]) -> SourceEvent:
        def value(column: str) -> str:
            return " ".join((row.get(column) or "").split())

        slug, title, when = value("event_slug"), value("title"), value("event_date")
        if not slug or not title or not when:
            raise ValueError("event_slug, title and event_date are required")
        first, _, last = when.partition("/")
        try:
            start_day = date.fromisoformat(first)
            end_day = date.fromisoformat(last) if last else None
        except ValueError:
            raise ValueError(f"event_date {when!r} is not YYYY-MM-DD or YYYY-MM-DD/YYYY-MM-DD") from None
        if end_day is not None:
            issues.append({"kind": "date_range", "detail": f"{first} to {last}"})
        clock = value("start_time")
        if clock and not _TIME.match(clock):
            raise ValueError(f"start_time {clock!r} is not HH:MM")
        if not clock:
            issues.append({"kind": "missing_time", "detail": "no start time; stored as all-day"})
        zone = value("timezone") or "Europe/Copenhagen"
        venue_name, city, address = self._venue(value("venue"), issues)
        if value("status") == "HOLD":
            issues.append({"kind": "editorial_hold", "detail": "EventCPH register status HOLD"})
        return SourceEvent(
            source_id=SOURCE_ID, external_id=slug, title=title,
            start_datetime=local_start(start_day, clock or None, zone),
            end_datetime=end_day.isoformat() if end_day and end_day != start_day else None,
            timezone=zone, category=value("event_type") or None, venue_name=venue_name, city=city,
            address=address, organizer_name=value("organizer") or None,
            official_event_url=value("official_url") or None, ticket_url=value("ticket_url") or None,
            price_text=value("price") or None, source_url=value("official_url") or None,
            raw={"row_number": row_number, "register_status": value("status"),
                 "last_verified": value("last_verified"), "age_limit": value("age_limit"),
                 "accessibility": value("accessibility"), "venue_text": value("venue")})

    def _venue(self, text: str, issues: list[dict[str, str]]) -> tuple[str | None, str | None, str | None]:
        parsed = parse_venue(text)
        if parsed.name is None:
            issues.append({"kind": "missing_venue", "detail": f"venue is not specific: {text!r}"})
            return None, None, None
        # Without a postal code the last part may be a parent venue ("Haveanlæg ..., Tivoli").
        fallback = (parsed.city,) if parsed.city and parsed.postal_code is None else ()
        for candidate in (parsed.name, *parsed.parents, *fallback):
            known = self.store.venues.find(candidate, parsed.city)
            if known is not None:
                return known["name"], known["city"], known["address"]
        name = ", ".join((parsed.name, *parsed.parents))
        issues.append({"kind": "new_venue", "detail": name})
        return name, parsed.city, parsed.address

    def _close(self, batch_id: str, status: str, summary: dict[str, Any], now: datetime | None) -> None:
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE import_batches SET status = ?, summary_json = ?, row_count = ?, finished_at = ? "
                "WHERE batch_id = ?",
                (status, json.dumps(summary, ensure_ascii=False), summary.get("rows", 0),
                 iso(now or utc_now()), batch_id))
            audit.record(self.conn, "import:eventregister", f"import.{status}", "import_batch", batch_id,
                         summary, now)


def import_report(conn: sqlite3.Connection, batch_id: str) -> str:
    batch = conn.execute("SELECT * FROM import_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    rows = conn.execute("SELECT * FROM import_rows WHERE batch_id = ? ORDER BY row_number", (batch_id,)).fetchall()
    summary = json.loads(batch["summary_json"])
    lines = [
        "# EventCPH event register import report", "",
        f"- Batch: `{batch_id}`", f"- File: `{batch['file_path']}`",
        f"- SHA-256: `{batch['file_sha256']}` ({batch['file_bytes']} bytes, unchanged after import)",
        f"- Started: {batch['started_at']} · Finished: {batch['finished_at']} · Status: {batch['status']}",
        f"- Rows: {summary.get('rows', 0)}", "", "## Outcomes", "",
        "| Outcome | Rows |", "|---|---|",
        *[f"| {key} | {count} |" for key, count in sorted(summary.get("outcomes", {}).items())],
        f"| incomplete (any missing_* issue) | {summary.get('incomplete', 0)} |",
        f"| missing coordinates | {summary.get('missing_coordinates', 0)} |", "",
    ]
    kinds: dict[str, list[str]] = {}
    for row in rows:
        for issue in json.loads(row["issues_json"]):
            kinds.setdefault(issue["kind"], []).append(
                f"row {row['row_number']} `{row['source_row_key']}`: {issue['detail']}")
    lines += ["## Issues by kind", ""]
    for kind in sorted(kinds):
        lines += [f"### {kind} ({len(kinds[kind])})", "", *[f"- {entry}" for entry in kinds[kind]], ""]
    return "\n".join(lines)
