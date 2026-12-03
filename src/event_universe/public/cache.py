"""Per-site response cache and preview tokens.

The cache key always starts with the site id and a fingerprint of everything a page can depend on (site record,
active configuration revisions, group memberships, the site's links, events, venues, articles, exceptions, ticket
checks, image rights and the date). Any change in any process (scheduler, Control Center) changes the fingerprint,
so stale pages are never served and one site's pages can never be served for another site."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta
from typing import Any, Callable

from .. import audit
from ..db import iso, transaction, utc_now

PREVIEW_MINUTES = 60


def fingerprint(conn: sqlite3.Connection, site_id: str, today: date, shadow_mode: bool) -> str:
    row = conn.execute(
        "SELECT (SELECT version || '|' || updated_at || '|' || active FROM sites WHERE site_id = :s), "
        "(SELECT group_concat(revision_id) FROM (SELECT revision_id FROM config_revisions WHERE status = 'active' "
        "ORDER BY revision_id)), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(added_at), '') FROM site_group_members), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(updated_at), '') FROM event_site_links WHERE site_id = :s), "
        "(SELECT COALESCE(MAX(updated_at), '') FROM events), (SELECT COALESCE(MAX(updated_at), '') FROM venues), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(updated_at), '') FROM content_items), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(updated_at), '') FROM site_exceptions), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(updated_at), '') FROM ticket_links), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(decided_at), '') FROM image_rights), "
        "(SELECT COUNT(*) FROM image_candidates), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(updated_at), '') FROM media_assets), "
        "(SELECT COUNT(*) || '|' || COALESCE(MAX(created_at), '') FROM media_links), "
        "(SELECT COUNT(*) FROM media_variants), (SELECT COALESCE(MAX(history_id), 0) FROM media_history)",
        {"s": site_id}).fetchone()
    raw = "#".join(str(v) for v in row) + f"#{today.isoformat()}#{shadow_mode}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class PageCache:
    """Thread-safe LRU with a time limit. Entries are (status, headers, body)."""

    def __init__(self, max_entries: int = 500, ttl_seconds: float = 300, clock: Callable[[], float] = time.monotonic):
        self.max_entries, self.ttl, self.clock = max_entries, ttl_seconds, clock
        self._data: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key: tuple) -> Any:
        with self._lock:
            item = self._data.get(key)
            if item is None or self.clock() - item[0] > self.ttl:
                self._data.pop(key, None)
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return item[1]

    def put(self, key: tuple, value: Any) -> None:
        with self._lock:
            self._data[key] = (self.clock(), value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def invalidate_site(self, site_id: str) -> int:
        with self._lock:
            keys = [k for k in self._data if k[0] == site_id]
            for k in keys:
                del self._data[k]
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


# -- preview tokens --------------------------------------------------------------------------------------------------

def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_preview(conn: sqlite3.Connection, site_id: str, *, actor: str, minutes: int = PREVIEW_MINUTES,
                  clock: Callable[[], datetime] = utc_now) -> str:
    """A random token, shown once; only its digest is stored. Bound to one site and time-limited."""
    if not conn.execute("SELECT 1 FROM sites WHERE site_id = ?", (site_id,)).fetchone():
        raise ValueError("unknown site")
    minutes = max(5, min(minutes, 24 * 60))
    token = secrets.token_urlsafe(32)
    now = clock()
    with transaction(conn):
        conn.execute("INSERT INTO site_preview_tokens(token_hash, site_id, created_by, created_at, expires_at) "
                     "VALUES (?, ?, ?, ?, ?)", (_digest(token), site_id, actor, iso(now),
                                                iso(now + timedelta(minutes=minutes))))
        audit.record(conn, actor, "site.preview_token", "site", site_id, {"minutes": minutes}, now)
    return token


def preview_allowed(conn: sqlite3.Connection, site_id: str, token: str | None, now: datetime) -> bool:
    if not token or len(token) > 100:
        return False
    row = conn.execute("SELECT site_id, expires_at, revoked_at FROM site_preview_tokens WHERE token_hash = ?",
                       (_digest(token),)).fetchone()
    return bool(row and row["site_id"] == site_id and not row["revoked_at"] and row["expires_at"] > iso(now))


def revoke_previews(conn: sqlite3.Connection, site_id: str, *, actor: str,
                    clock: Callable[[], datetime] = utc_now) -> int:
    with transaction(conn):
        count = conn.execute("UPDATE site_preview_tokens SET revoked_at = ? WHERE site_id = ? AND revoked_at IS NULL",
                             (iso(clock()), site_id)).rowcount
        audit.record(conn, actor, "site.preview_revoke", "site", site_id, {"revoked": count}, clock())
    return count
