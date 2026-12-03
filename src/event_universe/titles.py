"""Title precedence: original source titles, canonical title and editorial display title."""
from __future__ import annotations

import sqlite3

from .normalize import normalize_text

TITLE_FIELD = "title"


def assess_title_change(current: str, proposed: str) -> str:
    """cosmetic | more_descriptive | less_descriptive | different."""
    old, new = normalize_text(current), normalize_text(proposed)
    if old == new:
        return "cosmetic"
    old_tokens, new_tokens = set(old.split()), set(new.split())
    if old_tokens < new_tokens:
        return "more_descriptive"
    if new_tokens < old_tokens or len(new) < len(old) * 0.8:
        return "less_descriptive"
    return "different"


def field_priority(conn: sqlite3.Connection, field: str, source_id: str) -> int:
    """Configured precedence for a field, then the source's 'default' precedence, then its trust rank."""
    for key in (field, "default"):
        row = conn.execute("SELECT priority FROM field_precedence WHERE field = ? AND source_id = ?",
                           (key, source_id)).fetchone()
        if row is not None:
            return row[0]
    row = conn.execute("SELECT trust_rank FROM event_sources WHERE source_id = ?", (source_id,)).fetchone()
    return row[0] if row is not None else 0


def effective_title(event: sqlite3.Row) -> str:
    return event["display_title"] or event["canonical_title"]
