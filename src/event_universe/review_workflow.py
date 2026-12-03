"""Unified review-queue workflow: explainable priority, notes, assignment, decision history, reopen and queue health.
Priority only orders the queue; it never hides, accepts, rejects or resolves anything."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Callable

from . import audit
from .db import iso, transaction, utc_now
from .events import EventStore
from .review import ReviewQueue

HIGH, MEDIUM = 40, 20
PRIORITY_RULES = """
+30  the related event starts within 7 days      (+15 within 30 days)
+10  ticket link for an upcoming event
+10  event within 5 km of an active site centre  (+5 within 15 km)
+5   per missing essential field (official URL, venue, start time), at most +15
+5   per upcoming event depending on the venue, at most +25
+15  the item blocks an approved or held draft
+15  waiting more than 30 days                   (+10 more than 7 days)
High >= 40, medium >= 20, otherwise low.
"""


class WorkflowError(ValueError):
    pass


def priority(ctx: dict[str, Any]) -> tuple[int, str, list[tuple[int, str]]]:
    """Score and band from documented factors; returns the reasons so the UI can show why."""
    reasons: list[tuple[int, str]] = []
    days = ctx.get("days_to_event")
    upcoming = days is not None and days >= 0 and not ctx.get("cancelled")
    if upcoming and days <= 7:
        when = "is today" if days == 0 else "is tomorrow" if days == 1 else f"starts in {days} days"
        reasons.append((30, f"the related event {when}"))
    elif upcoming and days <= 30:
        reasons.append((15, f"event starts in {days} days"))
    if upcoming and ctx.get("kind") == "ticket":
        reasons.append((10, "ticket link for an upcoming event"))
    distance = ctx.get("distance_km")
    if upcoming and distance is not None and distance <= 5:
        reasons.append((10, f"{distance:.1f} km from a site centre"))
    elif upcoming and distance is not None and distance <= 15:
        reasons.append((5, f"{distance:.1f} km from a site centre"))
    missing = ctx.get("missing") or []
    if upcoming and missing:
        reasons.append((min(15, 5 * len(missing)), "event lacks " + ", ".join(missing)))
    dependents = ctx.get("venue_upcoming") or 0
    if dependents:
        reasons.append((min(25, 5 * dependents), f"{dependents} upcoming event(s) depend on this venue"))
    if ctx.get("blocks_draft"):
        reasons.append((15, "blocks an approved or held draft"))
    age = ctx.get("age_days") or 0
    if age > 30:
        reasons.append((15, f"waiting {age} days"))
    elif age > 7:
        reasons.append((10, f"waiting {age} days"))
    score = sum(points for points, _ in reasons)
    band = "high" if score >= HIGH else "medium" if score >= MEDIUM else "low"
    return score, band, reasons


class ReviewWorkflow:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime] = utc_now):
        self.conn = conn
        self.clock = clock

    def record_decision(self, key: str, kind: str, decision: str, note: str, actor: str, until: str | None) -> None:
        now = self.clock()
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO review_decisions(item_key, kind, decision, note, deferred_until, decided_by, decided_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(item_key) DO UPDATE SET decision = excluded.decision, "
                "note = excluded.note, deferred_until = excluded.deferred_until, decided_by = excluded.decided_by, "
                "decided_at = excluded.decided_at", (key, kind, decision, note, until, actor, iso(now)))
            self.conn.execute("INSERT INTO review_decision_history(item_key, kind, decision, note, deferred_until, "
                              "decided_by, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (key, kind, decision, note, until, actor, iso(now)))
            audit.record(self.conn, actor, f"review_queue.{decision}", kind, key, {"note": note}, now)

    def add_note(self, key: str, note: str, *, actor: str) -> None:
        note = (note or "").strip()[:2000]
        if not key or not note:
            raise WorkflowError("write a note")
        now = self.clock()
        with transaction(self.conn):
            self.conn.execute("INSERT INTO review_notes(item_key, author, note, created_at) VALUES (?, ?, ?, ?)",
                              (key, actor, note, iso(now)))
            audit.record(self.conn, actor, "review_queue.note", key.partition(":")[0], key, {"note": note}, now)

    def assign(self, key: str, assignee: str, *, actor: str) -> str:
        assignee = (assignee or "").strip().lower()
        now = self.clock()
        with transaction(self.conn):
            if assignee:
                if not self.conn.execute("SELECT 1 FROM web_users WHERE username = ? AND disabled = 0",
                                         (assignee,)).fetchone():
                    raise WorkflowError("assign to an active Control Center user")
                self.conn.execute("INSERT INTO review_assignments(item_key, assignee, assigned_by, assigned_at) VALUES "
                                  "(?, ?, ?, ?) ON CONFLICT(item_key) DO UPDATE SET assignee = excluded.assignee, "
                                  "assigned_by = excluded.assigned_by, assigned_at = excluded.assigned_at",
                                  (key, assignee, actor, iso(now)))
            else:
                self.conn.execute("DELETE FROM review_assignments WHERE item_key = ?", (key,))
            audit.record(self.conn, actor, "review_queue.assigned", key.partition(":")[0], key,
                         {"assignee": assignee or None}, now)
        return f"Assigned to {assignee}" if assignee else "Assignment removed"

    def reopen(self, key: str, note: str, *, actor: str) -> str:
        """Bring a deferred, dismissed or rejected item back. Applied changes (accepted corrections, verified
        venues, rights) are not reversed here; those have their own controlled workflows."""
        note = (note or "").strip()[:1000]
        if not note:
            raise WorkflowError("a note is required to reopen an item")
        kind, _, ref = key.partition(":")
        current = self.conn.execute("SELECT * FROM review_decisions WHERE item_key = ?", (key,)).fetchone()
        now = self.clock()
        with transaction(self.conn):
            if kind == "review" and self.conn.execute("SELECT 1 FROM review_items WHERE review_id = ? AND status = "
                                                      "'rejected'", (int(ref),)).fetchone():
                ReviewQueue(self.conn).reopen(int(ref), actor=actor, note=note, now=now)
            elif kind == "duplicate" and self.conn.execute("SELECT 1 FROM duplicate_candidates WHERE candidate_id = ? "
                                                           "AND status = 'rejected'", (int(ref),)).fetchone():
                EventStore(self.conn).reopen_duplicate(int(ref), actor=actor, note=note, now=now)
            elif current is None or current["decision"] not in ("deferred", "dismissed"):
                raise WorkflowError("only deferred, dismissed or rejected items can be reopened here")
            self.conn.execute("DELETE FROM review_decisions WHERE item_key = ?", (key,))
            self.conn.execute("INSERT INTO review_decision_history(item_key, kind, decision, note, decided_by, "
                              "decided_at) VALUES (?, ?, 'reopened', ?, ?, ?)", (key, kind, note, actor, iso(now)))
            audit.record(self.conn, actor, "review_queue.reopened", kind, key,
                         {"note": note, "previous": dict(current) if current else None}, now)
        return "Item reopened and back in the queue"

    def history(self, key: str) -> list[dict]:
        rows = [dict(r, type="decision") for r in self.conn.execute(
            "SELECT decision AS what, note, decided_by AS actor, decided_at AS at, deferred_until FROM "
            "review_decision_history WHERE item_key = ?", (key,))]
        rows += [dict(r, type="note") for r in self.conn.execute(
            "SELECT 'note' AS what, note, author AS actor, created_at AS at, NULL AS deferred_until FROM review_notes "
            "WHERE item_key = ?", (key,))]
        rows += [dict(r, type="audit") for r in self.conn.execute(
            "SELECT action AS what, detail_json AS note, actor, occurred_at AS at, NULL AS deferred_until FROM audit_log "
            "WHERE entity_id = ? AND action LIKE 'review_queue.assigned'", (key,))]
        return sorted(rows, key=lambda r: r["at"], reverse=True)

    def notes(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self.conn.execute("SELECT item_key, COUNT(*) FROM review_notes GROUP BY 1")}

    def assignments(self) -> dict[str, str]:
        return {r[0]: r[1] for r in self.conn.execute("SELECT item_key, assignee FROM review_assignments")}

    def reopenable(self, limit: int = 100) -> list[dict]:
        rows = [dict(r) for r in self.conn.execute(
            "SELECT item_key AS key, kind, decision, note, decided_by, decided_at, deferred_until FROM review_decisions "
            "WHERE decision IN ('deferred', 'dismissed') OR (decision = 'rejected' AND kind IN ('review', 'duplicate')) "
            "ORDER BY decided_at DESC LIMIT ?", (limit,))]
        seen = {r["key"] for r in rows}
        for r in self.conn.execute("SELECT review_id, field, entity_id, resolved_by, resolved_at, resolution_note FROM "
                                   "review_items WHERE status = 'rejected' ORDER BY resolved_at DESC LIMIT ?", (limit,)):
            key = f"review:{r['review_id']}"
            if key not in seen:
                rows.append({"key": key, "kind": "review", "decision": "rejected", "note": r["resolution_note"],
                             "decided_by": r["resolved_by"], "decided_at": r["resolved_at"], "deferred_until": None})
        for r in self.conn.execute("SELECT candidate_id, resolved_at, reason FROM duplicate_candidates WHERE status = "
                                   "'rejected' ORDER BY resolved_at DESC LIMIT ?", (limit,)):
            key = f"duplicate:{r['candidate_id']}"
            if key not in seen:
                rows.append({"key": key, "kind": "duplicate", "decision": "rejected", "note": r["reason"],
                             "decided_by": "", "decided_at": r["resolved_at"], "deferred_until": None})
        return sorted(rows, key=lambda r: r["decided_at"] or "", reverse=True)

    def throughput(self, today: date, days: int = 14) -> list[tuple[str, int, int]]:
        """Items created vs resolved per day. Created: review items, duplicate candidates and venue proposals.
        Resolved: those records' resolutions plus accept/reject/dismiss decisions on derived items (venues, images,
        research, drafts). Deferrals are not resolutions."""
        since = (today - timedelta(days=days - 1)).isoformat()

        def per_day(sql: str) -> dict[str, int]:
            return {r[0]: r[1] for r in self.conn.execute(sql, (since,))}

        created = [per_day("SELECT substr(created_at, 1, 10), COUNT(*) FROM review_items WHERE created_at >= ? GROUP BY 1"),
                   per_day("SELECT substr(created_at, 1, 10), COUNT(*) FROM duplicate_candidates WHERE created_at >= ? "
                           "GROUP BY 1"),
                   per_day("SELECT substr(proposed_at, 1, 10), COUNT(*) FROM venue_coordinate_proposals WHERE "
                           "proposed_at >= ? GROUP BY 1")]
        resolved = [per_day("SELECT substr(resolved_at, 1, 10), COUNT(*) FROM review_items WHERE resolved_at >= ? "
                            "GROUP BY 1"),
                    per_day("SELECT substr(resolved_at, 1, 10), COUNT(*) FROM duplicate_candidates WHERE resolved_at >= ? "
                            "GROUP BY 1"),
                    per_day("SELECT substr(decided_at, 1, 10), COUNT(*) FROM venue_coordinate_proposals WHERE "
                            "decided_at >= ? GROUP BY 1"),
                    per_day("SELECT substr(decided_at, 1, 10), COUNT(*) FROM review_decision_history WHERE decided_at >= ? "
                            "AND decision IN ('accepted', 'rejected', 'dismissed') AND kind NOT IN ('review', 'duplicate') "
                            "GROUP BY 1")]
        out = []
        for i in range(days - 1, -1, -1):
            day = (today - timedelta(days=i)).isoformat()
            out.append((day, sum(c.get(day, 0) for c in created), sum(r.get(day, 0) for r in resolved)))
        return out
