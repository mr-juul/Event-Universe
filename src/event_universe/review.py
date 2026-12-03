"""Review queue for uncertain changes. Nothing in the queue is applied until a person accepts it."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from . import audit
from .db import iso, transaction, utc_now

REVIEWABLE_FIELDS = ("canonical_title", "display_title", "event_status", "ticket_url", "category", "organizer_name")


class ReviewError(ValueError):
    pass


def flag(conn: sqlite3.Connection, entity_type: str, entity_id: str, field: str, current: Any,
         proposed: Any, *, source_id: str | None, reason: str, now: datetime | None = None) -> bool:
    """Record an uncertain change once; returns False if the same proposal is already pending."""
    cursor = conn.execute(
        "INSERT INTO review_items(entity_type, entity_id, field, current_value, proposed_value, source_id, "
        "reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (entity_type, entity_id, field, _text(current), _text(proposed), source_id, reason,
         iso(now or utc_now())))
    return cursor.rowcount == 1


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


class ReviewQueue:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def pending(self, limit: int = 100) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM review_items WHERE status = 'pending' ORDER BY created_at, review_id LIMIT ?",
            (limit,)).fetchall()

    def resolve(self, review_id: int, *, accept: bool, actor: str, note: str = "",
                now: datetime | None = None) -> sqlite3.Row:
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            item = self.conn.execute("SELECT * FROM review_items WHERE review_id = ?", (review_id,)).fetchone()
            if item is None or item["status"] != "pending":
                raise ReviewError(f"review {review_id} is not pending")
            if accept:
                self._apply(item, actor, now)
            self.conn.execute(
                "UPDATE review_items SET status = ?, resolved_at = ?, resolved_by = ?, resolution_note = ? "
                "WHERE review_id = ?", ("accepted" if accept else "rejected", now_s, actor, note, review_id))
            audit.record(self.conn, actor, "review.accepted" if accept else "review.rejected", "review",
                         str(review_id), {"field": item["field"], "entity": item["entity_id"]}, now)
        return self.conn.execute("SELECT * FROM review_items WHERE review_id = ?", (review_id,)).fetchone()

    def reopen(self, review_id: int, *, actor: str, note: str, now: datetime | None = None) -> None:
        """Return a rejected proposal to pending. Accepted proposals were applied and cannot be reopened here."""
        with transaction(self.conn):
            item = self.conn.execute("SELECT * FROM review_items WHERE review_id = ?", (review_id,)).fetchone()
            if item is None or item["status"] != "rejected":
                raise ReviewError("only rejected review items can be reopened")
            if self.conn.execute("SELECT 1 FROM review_items WHERE status = 'pending' AND entity_type = ? AND entity_id = ? "
                                 "AND field = ? AND proposed_value IS ?", (item["entity_type"], item["entity_id"],
                                                                          item["field"], item["proposed_value"])).fetchone():
                raise ReviewError("the same proposal is already pending")
            self.conn.execute("UPDATE review_items SET status = 'pending', resolved_at = NULL, resolved_by = NULL, "
                              "resolution_note = '' WHERE review_id = ?", (review_id,))
            audit.record(self.conn, actor, "review.reopened", "review", str(review_id),
                         {"note": note, "previous": {"resolved_at": item["resolved_at"], "resolved_by": item["resolved_by"],
                                                    "note": item["resolution_note"]}}, now)

    def _apply(self, item: sqlite3.Row, actor: str, now: datetime | None) -> None:
        from .events import EventStore  # local import: events imports this module

        if item["entity_type"] != "event" or item["field"] not in REVIEWABLE_FIELDS:
            raise ReviewError(f"field {item['field']!r} cannot be applied automatically")
        store = EventStore(self.conn)
        event_id, value = item["entity_id"], item["proposed_value"]
        if item["field"] == "event_status":
            store.transition(event_id, value, actor=actor, reason=f"review {item['review_id']}", now=now)
        elif item["field"] == "display_title":
            store.set_display_title(event_id, value, actor=actor, now=now)
        elif item["field"] in ("ticket_url", "category", "organizer_name"):
            store.set_reviewed_field(event_id, item["field"], value, actor=actor,
                                     reason=f"review {item['review_id']}", now=now)
        else:
            store.set_canonical_title(event_id, value, source_id=item["source_id"], actor=actor,
                                      reason=f"review {item['review_id']}", now=now)
