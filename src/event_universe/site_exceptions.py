"""Destination-site exception governance. A site may ask for human review of one article for one site. The request
blocks distribution to that site only; the central editorial status never changes because of it. Escalation to a
central editorial review is a separate, explicit act by a reviewer."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Callable

from . import audit
from .agents.editorial import ContentStore
from .db import iso, transaction, utc_now

REASONS = {
    "local_factual": "Local factual concern",
    "geographic_relevance": "Geographic relevance concern",
    "legal_regulatory": "Local legal or regulatory concern",
    "reputational": "Potential reputational issue",
    "sensitive_subject": "Sensitive local subject",
    "conflicting_local_information": "Conflicting local information",
    "other": "Other exceptional editorial concern",
}
SEVERITIES = ("low", "medium", "high", "critical")
STATUSES = {
    "requested": "Requested", "awaiting_review": "Awaiting review", "under_review": "Under review",
    "resolved_allow": "Resolved: allow distribution", "resolved_block": "Resolved: block this site",
    "escalated": "Escalated to central editorial review", "withdrawn": "Withdrawn",
}
OPEN = ("requested", "awaiting_review", "under_review", "escalated")
# action -> (allowed from, new status, actor side)
ACTIONS = {
    "start_review": (("requested", "awaiting_review"), "under_review", "reviewer"),
    "request_info": (("requested", "under_review"), "awaiting_review", "reviewer"),
    "accept_concern": (OPEN, "resolved_block", "reviewer"),
    "keep_blocked": (OPEN, "resolved_block", "reviewer"),
    "reject_concern": (OPEN, "resolved_allow", "reviewer"),
    "allow_distribution": (OPEN, "resolved_allow", "reviewer"),
    "escalate": (("requested", "awaiting_review", "under_review"), "escalated", "reviewer"),
    "add_info": (("awaiting_review",), "awaiting_review", "requester"),
    "withdraw": (OPEN, "withdrawn", "requester"),
}
ACTION_LABELS = {
    "start_review": "Start review", "request_info": "Request more information", "accept_concern": "Accept the concern",
    "keep_blocked": "Keep distribution blocked", "reject_concern": "Reject the concern",
    "allow_distribution": "Allow distribution", "escalate": "Escalate to central editorial review",
    "add_info": "Add information", "withdraw": "Withdraw the request",
}


class ExceptionError(ValueError):
    pass


class RateLimited(ExceptionError):
    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


# Per-site limits count every request made with that site's token; refused unknown tokens are limited per client
# address, so another site's traffic or a guessing client can never use up a site's allowance.
API_LIMITS = {"site_per_minute": 5, "site_per_day": 50, "client_failures_per_10_minutes": 10}


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _meaningful(text: str, minimum: int) -> bool:
    words = [w for w in text.split() if len(w) > 2]
    return len(text.strip()) >= minimum and len(set(w.lower() for w in words)) >= 6


class SiteExceptions:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime] = utc_now):
        self.conn = conn
        self.clock = clock

    # -- who may speak for a site ----------------------------------------------------------------------------
    def may_request(self, username: str, role: str, site_id: str) -> bool:
        """Administrators may act for any site; editors only for sites they are members of."""
        if role == "admin":
            return True
        return role == "editor" and self.conn.execute("SELECT 1 FROM site_members WHERE username = ? AND site_id = ?",
                                                      (username, site_id)).fetchone() is not None

    def member_sites(self, username: str, role: str) -> list[dict]:
        if role == "admin":
            return [dict(r) for r in self.conn.execute("SELECT site_id, domain FROM sites ORDER BY domain")]
        return [dict(r) for r in self.conn.execute(
            "SELECT s.site_id, s.domain FROM site_members m JOIN sites s ON s.site_id = m.site_id WHERE m.username = ? "
            "ORDER BY s.domain", (username,))]

    def add_member(self, username: str, site_id: str, *, actor: str) -> None:
        with transaction(self.conn):
            if not self.conn.execute("SELECT 1 FROM web_users WHERE username = ?", (username,)).fetchone():
                raise ExceptionError("unknown user")
            if not self.conn.execute("SELECT 1 FROM sites WHERE site_id = ?", (site_id,)).fetchone():
                raise ExceptionError("unknown site")
            self.conn.execute("INSERT OR IGNORE INTO site_members(username, site_id, added_by, added_at) VALUES "
                              "(?, ?, ?, ?)", (username, site_id, actor, iso(self.clock())))
            audit.record(self.conn, actor, "site.member_added", "site", site_id, {"username": username}, self.clock())

    def issue_token(self, site_id: str, label: str, *, actor: str) -> str:
        """A token bound to one site for an internal service. Only its digest is stored; shown once."""
        if not self.conn.execute("SELECT 1 FROM sites WHERE site_id = ?", (site_id,)).fetchone():
            raise ExceptionError("unknown site")
        token = secrets.token_urlsafe(32)
        with transaction(self.conn):
            self.conn.execute("INSERT INTO site_service_tokens(token_hash, site_id, label, created_by, created_at) "
                              "VALUES (?, ?, ?, ?, ?)", (_digest(token), site_id, label[:80], actor, iso(self.clock())))
            audit.record(self.conn, actor, "site.token_issued", "site", site_id, {"label": label[:80]}, self.clock())
        return token

    # -- service API rate limits -----------------------------------------------------------------------------
    def _count(self, where: str, params: tuple, since: datetime) -> int:
        return self.conn.execute(f"SELECT COUNT(*) FROM site_api_requests WHERE {where} AND requested_at > ?",
                                 (*params, iso(since))).fetchone()[0]

    def record_api(self, site_id: str | None, client: str, outcome: str) -> None:
        with transaction(self.conn):
            self.conn.execute("INSERT INTO site_api_requests(site_id, client, outcome, requested_at) VALUES "
                              "(?, ?, ?, ?)", (site_id, client[:64], outcome, iso(self.clock())))

    def check_site_limit(self, site_id: str) -> None:
        now = self.clock()
        counted = "site_id = ? AND outcome != 'limited'"
        if self._count(counted, (site_id,), now - timedelta(minutes=1)) >= API_LIMITS["site_per_minute"]:
            raise RateLimited("too many requests for this site; try again in a minute", 60)
        if self._count(counted, (site_id,), now - timedelta(days=1)) >= API_LIMITS["site_per_day"]:
            raise RateLimited("daily request limit for this site reached", 3600)

    def check_client_failures(self, client: str) -> None:
        since = self.clock() - timedelta(minutes=10)
        if self._count("client = ? AND site_id IS NULL AND outcome = 'unauthorized'", (client[:64],), since) >= \
                API_LIMITS["client_failures_per_10_minutes"]:
            raise RateLimited("too many failed authentication attempts; try again later", 600)

    def revoke_token(self, token_id: int, *, actor: str) -> None:
        with transaction(self.conn):
            row = self.conn.execute("SELECT site_id FROM site_service_tokens WHERE token_id = ? AND revoked_at IS NULL",
                                    (token_id,)).fetchone()
            if row is None:
                raise ExceptionError("unknown or already revoked token")
            self.conn.execute("UPDATE site_service_tokens SET revoked_at = ? WHERE token_id = ?",
                              (iso(self.clock()), token_id))
            audit.record(self.conn, actor, "site.token_revoked", "site", row["site_id"], {"token_id": token_id},
                         self.clock())

    def site_for_token(self, token: str | None) -> str | None:
        if not token or len(token) > 100:
            return None
        row = self.conn.execute("SELECT site_id FROM site_service_tokens WHERE token_hash = ? AND revoked_at IS NULL",
                                (_digest(token),)).fetchone()
        return row["site_id"] if row else None

    # -- requests and decisions ------------------------------------------------------------------------------
    def request(self, content_id: str, site_id: str, reason: str, explanation: str, severity: str, *,
                requested_by: str, via: str, evidence: str = "") -> int:
        from .eligibility import evaluate

        explanation = (explanation or "").strip()[:4000]
        if reason not in REASONS:
            raise ExceptionError("choose a reason")
        if severity not in SEVERITIES:
            raise ExceptionError("choose a severity")
        if not _meaningful(explanation, 40):
            raise ExceptionError("explain the concern in at least 40 characters and six distinct words")
        if explanation.lower().strip(" .") in {v.lower() for v in REASONS.values()}:
            raise ExceptionError("describe the specific concern, not only the category")
        site = self.conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_id,)).fetchone()
        if site is None:
            raise ExceptionError("unknown site")
        if not self.conn.execute("SELECT 1 FROM content_items WHERE content_id = ?", (content_id,)).fetchone():
            raise ExceptionError("unknown article")
        now = self.clock()
        before = evaluate(self.conn, content_id, dict(site), now.astimezone().date())["result"]
        with transaction(self.conn):
            if self.conn.execute(f"SELECT 1 FROM site_exceptions WHERE content_id = ? AND site_id = ? AND status IN "
                                 f"({','.join('?' * len(OPEN))})", (content_id, site_id, *OPEN)).fetchone():
                raise ExceptionError("an exception for this article and site is already open")
            cursor = self.conn.execute(
                "INSERT INTO site_exceptions(content_id, site_id, reason, explanation, severity, evidence, status, "
                "requested_by, requested_via, requested_at, distribution_at_request, updated_at) VALUES "
                "(?, ?, ?, ?, ?, ?, 'requested', ?, ?, ?, ?, ?)",
                (content_id, site_id, reason, explanation, severity, (evidence or "").strip()[:2000], requested_by, via,
                 iso(now), before, iso(now)))
            exception_id = cursor.lastrowid
            self._event(exception_id, "request", None, "requested", explanation, requested_by, now)
        return exception_id

    def act(self, exception_id: int, action: str, note: str, *, actor: str, side: str = "reviewer") -> str:
        if action not in ACTIONS:
            raise ExceptionError("unknown action")
        allowed, new_status, required_side = ACTIONS[action]
        if side != required_side:
            raise ExceptionError(f"'{ACTION_LABELS[action]}' is not available to the {side}")
        note = (note or "").strip()[:2000]
        if len(note) < 10:
            raise ExceptionError("every decision needs an explanation (at least 10 characters)")
        now = self.clock()
        with transaction(self.conn):
            row = self.get(exception_id)
            if row["status"] not in allowed:
                raise ExceptionError(f"cannot {ACTION_LABELS[action].lower()} while the request is "
                                     f"{STATUSES[row['status']].lower()}")
            resolved = new_status in ("resolved_allow", "resolved_block", "withdrawn")
            self.conn.execute(
                "UPDATE site_exceptions SET status = ?, updated_at = ?, resolution_note = CASE WHEN ? THEN ? ELSE "
                "resolution_note END, resolved_by = CASE WHEN ? THEN ? ELSE resolved_by END, resolved_at = CASE WHEN ? "
                "THEN ? ELSE resolved_at END WHERE exception_id = ?",
                (new_status, iso(now), resolved, note, resolved, actor, resolved, iso(now), exception_id))
            self._event(exception_id, action, row["status"], new_status, note, actor, now)
            if action == "escalate":
                store = ContentStore(self.conn)
                if store.get(row["content_id"])["status"] in ("approved", "rejected", "unresolved"):
                    store.reopen(row["content_id"], actor=actor, now=now,
                                 note=f"central editorial review requested from site exception #{exception_id}: {note}")
        return new_status

    def _event(self, exception_id: int, action: str, before: str | None, after: str, note: str, actor: str,
               now: datetime) -> None:
        self.conn.execute("INSERT INTO site_exception_events(exception_id, action, from_status, to_status, note, actor, "
                          "occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (exception_id, action, before, after, note, actor, iso(now)))
        audit.record(self.conn, actor, f"site_exception.{action}", "site_exception", str(exception_id),
                     {"from": before, "to": after, "note": note}, now)

    # -- read ------------------------------------------------------------------------------------------------
    def get(self, exception_id: int) -> sqlite3.Row:
        row = self.conn.execute("SELECT x.*, s.domain FROM site_exceptions x JOIN sites s ON s.site_id = x.site_id WHERE "
                                "x.exception_id = ?", (exception_id,)).fetchone()
        if row is None:
            raise ExceptionError("unknown exception")
        return row

    def events(self, exception_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM site_exception_events WHERE exception_id = ? ORDER BY "
                                                   "event_id", (exception_id,))]

    def list(self, status: str = "", content_id: str = "") -> list[dict]:
        sql = ("SELECT x.*, s.domain, (SELECT headline FROM content_revisions r WHERE r.content_id = x.content_id ORDER "
               "BY revision DESC LIMIT 1) AS headline FROM site_exceptions x JOIN sites s ON s.site_id = x.site_id WHERE 1")
        params: list = []
        if status == "open":
            sql += f" AND x.status IN ({','.join('?' * len(OPEN))})"
            params += OPEN
        elif status:
            sql += " AND x.status = ?"
            params.append(status)
        if content_id:
            sql += " AND x.content_id = ?"
            params.append(content_id)
        order = "CASE x.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END"
        return [dict(r) for r in self.conn.execute(sql + f" ORDER BY {order}, x.requested_at", params)]

    def metrics(self) -> dict:
        counts = {r[0]: r[1] for r in self.conn.execute("SELECT status, COUNT(*) FROM site_exceptions GROUP BY 1")}
        hours = self.conn.execute("SELECT AVG((julianday(resolved_at) - julianday(requested_at)) * 24) FROM "
                                  "site_exceptions WHERE resolved_at IS NOT NULL").fetchone()[0]
        return {"by_status": counts, "total": sum(counts.values()), "open": sum(counts.get(s, 0) for s in OPEN),
                "avg_hours_to_resolve": round(hours, 2) if hours is not None else None}
