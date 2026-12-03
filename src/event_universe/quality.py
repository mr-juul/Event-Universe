"""Central data quality report. Plain data structures so a dashboard can render them directly."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime

from .db import iso, utc_now

LOW_CONFIDENCE = 0.7
_ACTIVE = "e.event_status NOT IN ('archived')"
# The planner otherwise pairs events through the source index (one source = every pair): 70 s at 10,000 events.
DATE_CONFLICT_JOIN = ("FROM events a JOIN events b INDEXED BY idx_events_title_date ON a.normalized_title = "
                      "b.normalized_title AND a.venue_id = b.venue_id AND a.event_id < b.event_id AND a.start_date != "
                      "b.start_date AND a.primary_source_id = b.primary_source_id "
                      "AND abs(julianday(a.start_date) - julianday(b.start_date)) <= 7")


@dataclass
class QualityCheck:
    key: str
    title: str
    severity: str  # ok | info | warning
    count: int
    denominator: int | None
    items: list[dict] = field(default_factory=list)


@dataclass
class QualityReport:
    generated_at: str
    totals: dict[str, int]
    checks: list[QualityCheck]

    def to_dict(self) -> dict:
        return asdict(self)

    def check(self, key: str) -> QualityCheck:
        return next(c for c in self.checks if c.key == key)


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, params)]


def _check_sql(conn: sqlite3.Connection, key: str, title: str, level: str, count_sql: str, items_sql: str,
               denominator: int | None, limit: int, params: tuple = ()) -> QualityCheck:
    count = conn.execute(count_sql, params).fetchone()[0]
    return QualityCheck(key, title, level if count else "ok", count, denominator,
                        _rows(conn, items_sql + f" LIMIT {int(limit)}", params) if count else [])


def build_report(conn: sqlite3.Connection, *, limit: int = 25, now: datetime | None = None,
                 precomputed: dict[str, int] | None = None) -> QualityReport:
    """``precomputed`` supplies counts maintained elsewhere (the incremental operational review); their items are
    then not listed."""
    known = precomputed or {}

    def _check(conn, key, title, level, count_sql, items_sql, denominator, limit, params=()):
        if key in known:
            return QualityCheck(key, title, level if known[key] else "ok", known[key], denominator, [])
        return _check_sql(conn, key, title, level, count_sql, items_sql, denominator, limit, params)
    events = conn.execute(f"SELECT COUNT(*) FROM events e WHERE {_ACTIVE}").fetchone()[0]
    venues = conn.execute("SELECT COUNT(*) FROM venues").fetchone()[0]
    event_cols = "e.event_id, e.start_date, COALESCE(e.display_title, e.canonical_title) AS title, " \
                 "e.venue_name, e.primary_source_id"
    checks = [
        _check(conn, "events_without_coordinates", "Events without coordinates (not distributed)", "warning",
               f"SELECT COUNT(*) FROM events e WHERE {_ACTIVE} AND e.latitude IS NULL",
               f"SELECT {event_cols} FROM events e WHERE {_ACTIVE} AND e.latitude IS NULL ORDER BY e.start_date",
               events, limit),
        _check(conn, "unverified_venues", "Venues whose coordinates no person has verified", "warning",
               "SELECT COUNT(*) FROM venues WHERE coordinate_status != 'verified'",
               "SELECT venue_id, name, city, coordinate_status, coordinate_source, coordinate_confidence "
               "FROM venues WHERE coordinate_status != 'verified' ORDER BY coordinate_status, name",
               venues, limit),
        _check(conn, "venues_without_coordinates", "Venues without coordinates (missing or ambiguous)", "warning",
               "SELECT COUNT(*) FROM venues WHERE latitude IS NULL",
               "SELECT venue_id, name, city, address, coordinate_status FROM venues WHERE latitude IS NULL "
               "ORDER BY name", venues, limit),
        _check(conn, "events_without_start_time", "Events without a start time (date only)", "info",
               f"SELECT COUNT(*) FROM events e WHERE {_ACTIVE} AND e.time_precision = 'date'",
               f"SELECT {event_cols} FROM events e WHERE {_ACTIVE} AND e.time_precision = 'date' "
               "ORDER BY e.start_date", events, limit),
        _check(conn, "missing_official_url", "Events without an official URL", "warning",
               f"SELECT COUNT(*) FROM events e WHERE {_ACTIVE} AND e.official_event_url IS NULL",
               f"SELECT {event_cols} FROM events e WHERE {_ACTIVE} AND e.official_event_url IS NULL "
               "ORDER BY e.start_date", events, limit),
        _check(conn, "duplicate_candidates", "Possible duplicates awaiting review", "warning",
               "SELECT COUNT(*) FROM duplicate_candidates WHERE status = 'pending'",
               "SELECT d.candidate_id, d.score, a.canonical_title AS event, b.canonical_title AS possible_duplicate_of, "
               "a.start_date FROM duplicate_candidates d JOIN events a ON a.event_id = d.event_id "
               "JOIN events b ON b.event_id = d.possible_duplicate_of WHERE d.status = 'pending' ORDER BY d.score DESC",
               None, limit),
        _check(conn, "pending_reviews", "Conflicting information flagged for review", "warning",
               "SELECT COUNT(*) FROM review_items WHERE status = 'pending'",
               "SELECT r.review_id, r.field, r.current_value, r.proposed_value, r.source_id, r.reason, "
               "e.start_date FROM review_items r LEFT JOIN events e ON e.event_id = r.entity_id "
               "WHERE r.status = 'pending' ORDER BY r.created_at", None, limit),
        _check(conn, "disputed_events", "Events with disputed verification", "warning",
               f"SELECT COUNT(*) FROM events e WHERE {_ACTIVE} AND e.verification_status = 'disputed'",
               f"SELECT {event_cols} FROM events e WHERE {_ACTIVE} AND e.verification_status = 'disputed'",
               events, limit),
        _check(conn, "date_conflicts", "Same title and venue on different dates from one source (possible error)",
               "info",
               f"SELECT COUNT(*) {DATE_CONFLICT_JOIN}",
               "SELECT a.canonical_title AS title, a.venue_name, a.start_date AS first_date, "
               f"b.start_date AS second_date, a.primary_source_id {DATE_CONFLICT_JOIN}", None, limit),
        _check(conn, "cancelled_events", "Cancelled events", "info",
               "SELECT COUNT(*) FROM events e WHERE e.event_status = 'cancelled'",
               f"SELECT {event_cols} FROM events e WHERE e.event_status = 'cancelled' ORDER BY e.start_date",
               events, limit),
        _check(conn, "low_confidence_locations",
               f"Events placed by venue coordinates with confidence below {LOW_CONFIDENCE}", "info",
               f"SELECT COUNT(*) FROM events e JOIN venues v ON v.venue_id = e.venue_id WHERE {_ACTIVE} "
               f"AND e.coordinate_source = 'venue' AND COALESCE(v.coordinate_confidence, 0) < {LOW_CONFIDENCE}",
               f"SELECT {event_cols}, v.coordinate_source, v.coordinate_confidence FROM events e "
               f"JOIN venues v ON v.venue_id = e.venue_id WHERE {_ACTIVE} AND e.coordinate_source = 'venue' "
               f"AND COALESCE(v.coordinate_confidence, 0) < {LOW_CONFIDENCE} ORDER BY e.start_date", events, limit),
        _check(conn, "missing_provenance", "Events without any source record", "warning",
               f"SELECT COUNT(*) FROM events e WHERE {_ACTIVE} AND NOT EXISTS "
               "(SELECT 1 FROM event_source_records r WHERE r.event_id = e.event_id)",
               f"SELECT {event_cols} FROM events e WHERE {_ACTIVE} AND NOT EXISTS "
               "(SELECT 1 FROM event_source_records r WHERE r.event_id = e.event_id)", events, limit),
    ]
    return QualityReport(iso(now or utc_now()), {"events": events, "venues": venues}, checks)


def render_markdown(report: QualityReport, *, items: bool = True) -> str:
    lines = ["# Event Universe data quality report", "", f"Generated {report.generated_at}. "
             f"{report.totals['events']} events, {report.totals['venues']} venues.", "",
             "| Check | Severity | Count | Share |", "|---|---|---|---|"]
    for check in report.checks:
        share = f"{check.count / check.denominator:.0%}" if check.denominator else ""
        lines.append(f"| {check.title} | {check.severity} | {check.count} | {share} |")
    if items:
        for check in report.checks:
            if not check.items:
                continue
            lines += ["", f"## {check.title} ({check.count})", ""]
            columns = list(check.items[0])
            lines += ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
            for item in check.items:
                lines.append("| " + " | ".join(str(item[c]).replace("|", "/") if item[c] is not None else ""
                                               for c in columns) + " |")
            if check.count > len(check.items):
                lines.append(f"\n… {check.count - len(check.items)} more")
    return "\n".join(lines) + "\n"
