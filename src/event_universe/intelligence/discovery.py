"""Event discovery read model: new events, material changes, cancellations, duplicates and source credibility,
from what the existing ingestion already records (approved sources, their policies and the change history).
Nothing here fetches pages; discovery itself stays with the scheduled source runs."""
from __future__ import annotations

import json
import sqlite3

MATERIAL = {"start_date": "date", "start_datetime": "date/time", "time_precision": "time", "venue_name": "venue",
            "address": "address", "ticket_url": "ticket", "price_text": "price", "price_min": "price",
            "price_max": "price", "event_status": "status", "reported_status": "status",
            "canonical_title": "title", "display_title": "title"}


def report(conn: sqlite3.Connection, *, since: str, limit: int = 200) -> dict:
    new = [dict(r) for r in conn.execute(
        "SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.start_date, e.venue_name, "
        "e.primary_source_id, e.created_at, (SELECT COUNT(*) FROM event_source_records r WHERE r.event_id = e.event_id) "
        "AS sources FROM events e WHERE e.created_at >= ? ORDER BY e.created_at DESC LIMIT ?", (since, limit))]
    changes = []
    for r in conn.execute(
            "SELECT c.event_id, c.version, c.change_type, c.changes_json, c.source_id, c.changed_at, "
            "COALESCE(e.display_title, e.canonical_title) AS title FROM event_changes c JOIN events e ON e.event_id = "
            "c.event_id WHERE c.change_type != 'created' AND c.changed_at >= ? ORDER BY c.change_id DESC LIMIT ?",
            (since, limit)):
        fields = json.loads(r["changes_json"])
        kinds = sorted({MATERIAL[k] for k in fields if k in MATERIAL})
        if kinds:
            changes.append({"event_id": r["event_id"], "title": r["title"], "kinds": kinds, "source": r["source_id"],
                            "at": r["changed_at"], "version": r["version"],
                            "detail": {k: v for k, v in fields.items() if k in MATERIAL}})
    cancellations = [c for c in changes if "status" in c["kinds"]]
    duplicates = [dict(r) for r in conn.execute(
        "SELECT d.candidate_id, d.event_id, d.possible_duplicate_of, d.score, d.reason, d.created_at FROM "
        "duplicate_candidates d WHERE d.status = 'pending' ORDER BY d.score DESC LIMIT ?", (limit,))]
    sources = sources_overview(conn)
    return {"since": since, "new_events": new, "changes": changes, "cancellations": cancellations,
            "duplicates": duplicates, "sources": sources,
            "counts": {"new": len(new), "changed": len(changes), "cancelled": len(cancellations),
                       "duplicates": len(duplicates)}}


def sources_overview(conn: sqlite3.Connection) -> list[dict]:
    """Approved sources with their trust rank, last run and the research reliability notes about their hosts."""
    out = []
    for s in conn.execute("SELECT * FROM event_sources ORDER BY trust_rank DESC, source_id"):
        run = conn.execute("SELECT status, started_at, observed, created, updated FROM source_runs WHERE source_id = ? "
                           "ORDER BY started_at DESC LIMIT 1", (s["source_id"],)).fetchone()
        out.append({"source_id": s["source_id"], "name": s["name"], "kind": s["kind"], "trust_rank": s["trust_rank"],
                    "active": bool(s["active"]), "last_run": dict(run) if run else None,
                    "events": conn.execute("SELECT COUNT(DISTINCT event_id) FROM event_source_records WHERE source_id = ?",
                                           (s["source_id"],)).fetchone()[0]})
    return out


def compare_sources(conn: sqlite3.Connection, event_id: str) -> list[dict]:
    """What each source reports for an event, side by side (trust rank first)."""
    rows = []
    for r in conn.execute("SELECT r.source_id, r.source_url, r.last_seen_at, r.payload_json, s.trust_rank, s.kind FROM "
                          "event_source_records r JOIN event_sources s ON s.source_id = r.source_id WHERE r.event_id = ? "
                          "ORDER BY s.trust_rank DESC", (event_id,)):
        fields = json.loads(r["payload_json"]).get("fields", {})
        rows.append({"source": r["source_id"], "kind": r["kind"], "trust_rank": r["trust_rank"], "url": r["source_url"],
                     "seen": r["last_seen_at"], "start": fields.get("start_datetime"), "venue": fields.get("venue_name"),
                     "ticket_url": fields.get("ticket_url"), "price": fields.get("price_text")})
    return rows
