"""Shadow comparison between EventCPH's published event data and the Event Universe database."""
from __future__ import annotations

import difflib
import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from .geo import haversine_km
from .normalize import normalize_text, normalize_url
from .venues import VenueRegistry

PROBABLE_RATIO = 0.75


@dataclass(frozen=True)
class ExternalEvent:
    origin: str
    title: str
    start_date: str
    end_date: str | None = None
    venue: str | None = None
    url: str | None = None


class _CalendarParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self.item: dict[str, str] | None = None
        self.field: str | None = None
        self.depth = 0

    def handle_starttag(self, tag, attrs) -> None:
        values = dict(attrs)
        if tag == "li" and values.get("data-event-start"):
            self.item = {"start": values["data-event-start"], "end": values.get("data-event-end") or "",
                         "title": "", "location": "", "href": ""}
            self.depth = 1
            self.field = None
            return
        if self.item is None:
            return
        if tag == "li":
            self.depth += 1
        if tag == "a":
            self.field = "title"
            self.item["href"] = values.get("href") or ""
        elif tag == "span" and "calendar-location-label" in (values.get("class") or ""):
            self.field = "label"
        elif tag == "span" and "calendar-location" in (values.get("class") or ""):
            self.field = "location"

    def handle_endtag(self, tag) -> None:
        if self.item is None:
            return
        if tag == "a":
            self.field = None
        elif tag == "span" and self.field == "label":
            self.field = "location"
        elif tag == "span" and self.field == "location":
            self.field = None
        if tag == "li":
            self.depth -= 1
            if self.depth == 0:
                self.items.append(self.item)
                self.item = None

    def handle_data(self, data) -> None:
        if self.item is not None and self.field in ("title", "location"):
            self.item[self.field] += data


def load_calendar(path: Path) -> list[ExternalEvent]:
    parser = _CalendarParser()
    parser.feed(path.read_text(encoding="utf-8"))
    return [ExternalEvent("eventcph_calendar", " ".join(item["title"].split()), item["start"],
                          item["end"] or None, " ".join(item["location"].split()) or None, item["href"] or None)
            for item in parser.items if item["title"].strip()]


def load_release(path: Path) -> list[ExternalEvent]:
    data = json.loads(path.read_text(encoding="utf-8"))
    events = []
    for event in data.get("events", []):
        urls = [source.get("url") for source in event.get("sources", []) if source.get("url")]
        events.append(ExternalEvent("eventcph_release", event["title"], event["start"][:10],
                                    (event.get("end") or "")[:10] or None, event.get("venue"),
                                    urls[0] if urls else None))
    return events


@dataclass
class Match:
    external: ExternalEvent
    event_id: str
    kind: str  # exact | probable
    reason: str
    discrepancies: list[str] = field(default_factory=list)


@dataclass
class Comparison:
    matches: list[Match] = field(default_factory=list)
    only_eventcph: list[ExternalEvent] = field(default_factory=list)
    only_universe: list[sqlite3.Row] = field(default_factory=list)
    universe_total: int = 0


def _tokens(text: str | None) -> set[str]:
    return set(normalize_text(text).split())


def _title_relation(a: str, b: str) -> tuple[str | None, str]:
    na, nb = normalize_text(a), normalize_text(b)
    if na == nb:
        return "exact", "same normalized title"
    ta, tb = set(na.split()), set(nb.split())
    if ta and tb and (ta <= tb or tb <= ta) and min(len(ta), len(tb)) >= 2:
        return "probable", "one title contains the other"
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    if ratio >= PROBABLE_RATIO:
        return "probable", f"title similarity {ratio:.2f}"
    return None, ""


def compare(conn: sqlite3.Connection, external: list[ExternalEvent]) -> Comparison:
    venues = VenueRegistry(conn)
    events = conn.execute("SELECT * FROM events WHERE event_status != 'archived'").fetchall()
    by_date: dict[str, list[sqlite3.Row]] = {}
    by_url: dict[str, sqlite3.Row] = {}
    for event in events:
        by_date.setdefault(event["start_date"], []).append(event)
        if event["official_url_key"]:
            by_url[event["official_url_key"]] = event
    result = Comparison(universe_total=len(events))
    matched_ids: set[str] = set()
    seen_external: set[tuple[str, str]] = set()
    for item in external:
        key = (normalize_text(item.title), item.start_date)
        if key in seen_external:
            continue  # the calendar and the release manifest overlap
        seen_external.add(key)
        best: Match | None = None
        url_key = _url_key(item.url)
        if url_key and url_key in by_url:
            event = by_url[url_key]
            best = Match(item, event["event_id"], "exact" if event["start_date"] == item.start_date else "probable",
                         "same official URL")
        for event in by_date.get(item.start_date, []):
            kind, reason = _title_relation(item.title, event["canonical_title"])
            if kind and (best is None or (best.kind == "probable" and kind == "exact")):
                best = Match(item, event["event_id"], kind, reason)
        venue = venues.find(item.venue, None) if item.venue else None
        if best is None and venue is not None:
            for event in by_date.get(item.start_date, []):
                shared = _tokens(item.title) & _tokens(event["canonical_title"])
                if event["venue_id"] == venue["venue_id"] and len(shared) >= 2:
                    best = Match(item, event["event_id"], "probable", "same venue and date, shared title words")
                    break
        if best is None:
            result.only_eventcph.append(item)
            continue
        event = next(e for e in events if e["event_id"] == best.event_id)
        best.discrepancies = _discrepancies(item, event, venue)
        matched_ids.add(best.event_id)
        result.matches.append(best)
    result.only_universe = [event for event in events if event["event_id"] not in matched_ids]
    return result


def _url_key(url: str | None) -> str | None:
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        return normalize_url(url)
    except ValueError:
        return None


def _discrepancies(item: ExternalEvent, event: sqlite3.Row, venue: sqlite3.Row | None) -> list[str]:
    found = []
    if item.start_date != event["start_date"]:
        found.append(f"start date {item.start_date} vs {event['start_date']}")
    end = (event["end_datetime"] or "")[:10] or None
    if item.end_date and item.end_date != item.start_date and item.end_date != end:
        found.append(f"end date {item.end_date} vs {end}")
    same_venue = venue is not None and venue["venue_id"] == event["venue_id"]
    venue_tokens, event_venue = _tokens((item.venue or "").split(",")[0]), _tokens(event["venue_name"])
    if not same_venue and venue_tokens and event_venue and not (venue_tokens & event_venue):
        found.append(f"venue '{item.venue}' vs '{event['venue_name']}'")
    if normalize_text(item.title) != event["normalized_title"]:
        found.append(f"title '{item.title}' vs '{event['canonical_title']}'")
    return found


def completeness(conn: sqlite3.Connection) -> dict[str, float]:
    total = conn.execute("SELECT COUNT(*) FROM events WHERE event_status != 'archived'").fetchone()[0] or 1
    checks = {
        "start time": "time_precision = 'datetime'", "venue": "venue_name IS NOT NULL",
        "coordinates": "latitude IS NOT NULL", "official URL": "official_event_url IS NOT NULL",
        "ticket URL": "ticket_url IS NOT NULL", "price": "price_text IS NOT NULL OR price_min IS NOT NULL",
        "organizer": "organizer_name IS NOT NULL", "category": "category IS NOT NULL",
        "description": "description IS NOT NULL",
    }
    return {label: conn.execute(f"SELECT COUNT(*) FROM events WHERE event_status != 'archived' AND ({sql})"
                                ).fetchone()[0] / total for label, sql in checks.items()}


def render_report(conn: sqlite3.Connection, comparison: Comparison, *, generated_at: str,
                  inputs: list[str]) -> str:
    exact = [m for m in comparison.matches if m.kind == "exact"]
    probable = [m for m in comparison.matches if m.kind == "probable"]
    titles = {row["event_id"]: row for row in conn.execute("SELECT * FROM events")}
    sources = Counter(row["source_id"] for row in conn.execute("SELECT DISTINCT event_id, source_id "
                                                               "FROM event_source_records"))
    lines = [
        "# EventCPH shadow comparison", "",
        f"Generated {generated_at}. EventCPH was only read; nothing in EventCPH was changed.", "",
        "Inputs:", *[f"- {item}" for item in inputs], "",
        "## Summary", "", "| Measure | Count |", "|---|---|",
        f"| EventCPH entries compared (calendar + release, de-duplicated) | "
        f"{len(comparison.matches) + len(comparison.only_eventcph)} |",
        f"| Event Universe events | {comparison.universe_total} |",
        f"| Exact matches | {len(exact)} |", f"| Probable matches | {len(probable)} |",
        f"| Found only by EventCPH | {len(comparison.only_eventcph)} |",
        f"| Found only by Event Universe | {len(comparison.only_universe)} |",
        f"| Matches with data discrepancies | {sum(1 for m in comparison.matches if m.discrepancies)} |", "",
        "## Events per source in Event Universe", "", "| Source | Events |", "|---|---|",
        *[f"| {source} | {count} |" for source, count in sorted(sources.items())], "",
        "## Data completeness (Event Universe)", "", "| Field | Share of events |", "|---|---|",
        *[f"| {label} | {share:.0%} |" for label, share in completeness(conn).items()], "",
        "## Geographic coverage", "", *_coverage(conn), "",
        "## Probable matches", "",
        *[f"- {m.external.start_date} '{m.external.title}' ≈ '{titles[m.event_id]['canonical_title']}' "
          f"({m.reason})" for m in probable], "",
        "## Discrepancies", "",
        *[f"- {m.external.start_date} '{m.external.title}': {'; '.join(m.discrepancies)}"
          for m in comparison.matches if m.discrepancies], "",
        "## Found only by EventCPH", "",
        *[f"- {e.start_date} {e.title} ({e.venue or 'no venue'}) [{e.origin}]" for e in comparison.only_eventcph],
        "", "## Found only by Event Universe", "",
        *[f"- {row['start_date']} {row['canonical_title']} ({row['venue_name'] or 'no venue'}) "
          f"[{row['primary_source_id']}]" for row in sorted(comparison.only_universe,
                                                            key=lambda r: (r["start_date"], r["canonical_title"]))],
        "",
    ]
    return "\n".join(lines)


def _coverage(conn: sqlite3.Connection) -> list[str]:
    sites = conn.execute("SELECT * FROM sites ORDER BY domain").fetchall()
    rows = ["| Site | Radius km | Linked events |", "|---|---|---|"]
    for site in sites:
        linked = conn.execute("SELECT COUNT(*) FROM event_site_links WHERE site_id = ? AND active = 1",
                              (site["site_id"],)).fetchone()[0]
        rows.append(f"| {site['domain']} | {site['radius_km']:g} | {linked} |")
    no_coordinates = conn.execute("SELECT COUNT(*) FROM events WHERE latitude IS NULL").fetchone()[0]
    outside = 0
    for event in conn.execute("SELECT latitude, longitude FROM events WHERE latitude IS NOT NULL"):
        if not any(haversine_km(event[0], event[1], s["latitude"], s["longitude"]) <= s["radius_km"]
                   for s in sites if s["active"]):
            outside += 1
    rows += ["", f"- Events without coordinates (not distributable): {no_coordinates}",
             f"- Events with coordinates outside every active site: {outside}"]
    return rows
