"""Ticket-link verification. A check reads the page once with the safe public reader (robots.txt, throttling,
timeouts, size cap, validated redirects, HTML only) and *suggests* a status with evidence. Only a person decides;
decisions on proposed links resolve the existing review item through ReviewQueue."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime
from typing import Any, Callable
from urllib.parse import urlsplit

from . import audit
from .agents.research import contains_date, title_coverage
from .agents.web import PageReader, WebError
from .db import iso, transaction, utc_now
from .review import ReviewQueue

STATUSES = ("unknown", "awaiting_verification", "verified", "generic_shop", "login_wall", "broken", "wrong_event",
            "expired", "rejected")
LABELS = {"unknown": "Unknown", "awaiting_verification": "Awaiting verification",
          "verified": "Verified event-specific ticket page", "generic_shop": "Generic ticket shop",
          "login_wall": "Login wall", "broken": "Broken link", "wrong_event": "Wrong event",
          "expired": "Expired or unavailable", "rejected": "Rejected"}
NEGATIVE = ("generic_shop", "login_wall", "broken", "wrong_event", "expired", "rejected")
LOGIN_WORDS = ("log ind", "login", "log in", "sign in", "log på", "adgangskode", "password")
EXPIRED_WORDS = ("udsolgt", "sold out", "ikke længere tilgængelig", "no longer available", "event has ended",
                 "arrangementet er afsluttet", "aflyst", "cancelled", "ikke tilgængelig")


class TicketLinkError(ValueError):
    pass


def url_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


def suggest(event: dict, url: str, page: Any) -> tuple[str, dict]:
    """Deterministic suggestion from page evidence. It never decides; the reasons are shown to the user."""
    text = f"{page.title}\n{page.text}"
    lower = text.lower()
    title = event["title"]
    coverage = title_coverage(title, text)
    day = date.fromisoformat(event["start_date"])
    date_found = contains_date(text, day) or any(str(e.get("startDate", ""))[:10] == event["start_date"]
                                                 for e in page.json_ld)
    venue_cov = title_coverage(event["venue_name"], text) if event.get("venue_name") else 0.0
    login = [w for w in LOGIN_WORDS if w in page.title.lower()] or (
        [w for w in LOGIN_WORDS if w in lower] if coverage < 0.6 else [])
    expired = [w for w in EXPIRED_WORDS if re.search(rf"\b{re.escape(w)}\b", lower)]
    path = urlsplit(page.final_url).path.strip("/")
    evidence = {
        "final_url": page.final_url, "redirected": page.final_url != url,
        "host_changed": urlsplit(page.final_url).hostname != urlsplit(url).hostname,
        "page_title": page.title, "title_coverage": round(coverage, 2), "event_date_found": bool(date_found),
        "venue_coverage": round(venue_cov, 2), "login_indicators": login, "unavailable_indicators": expired,
        "path_depth": len([p for p in path.split("/") if p]), "content_hash": page.content_hash,
    }
    if login and coverage < 0.6:
        status, reason = "login_wall", f"login wording {login} and the event title is not on the page"
    elif coverage >= 0.6 and expired:
        status, reason = "expired", f"the event is named but the page says {expired}"
    elif coverage >= 0.6 and date_found:
        status, reason = "verified", "the event title and its date are on the page"
    elif coverage >= 0.6:
        status, reason = "awaiting_verification", "the title is on the page but the event date was not found"
    elif evidence["path_depth"] <= 1:
        status, reason = "generic_shop", "the page does not name the event and looks like a shop front page"
    else:
        status, reason = "wrong_event", f"the event title is not on the page (coverage {coverage:.0%})"
    evidence["reason"] = reason
    return status, evidence


class TicketLinks:
    def __init__(self, conn: sqlite3.Connection, *, reader_factory: Callable[[], Any] | None = None,
                 clock: Callable[[], datetime] = utc_now):
        self.conn = conn
        self.reader_factory = reader_factory or PageReader
        self.clock = clock

    # -- read ----------------------------------------------------------------------------------------------
    def candidates(self) -> list[dict]:
        """Every ticket URL under consideration: pending proposals, current event ticket URLs and earlier decisions."""
        found: dict[tuple[str, str], dict] = {}

        def add(event_id: str, url: str, origin: str, via: str, source: str, created: str, review_id=None) -> None:
            item = found.setdefault((event_id, url), {"event_id": event_id, "url": url, "origin": origin,
                                                      "discovered_via": via, "source": source, "created_at": created,
                                                      "review_id": None, "current": False})
            if review_id is not None:
                item["review_id"] = review_id

        for r in self.conn.execute("SELECT * FROM review_items WHERE field = 'ticket_url' AND entity_type = 'event' "
                                   "AND status = 'pending' AND proposed_value IS NOT NULL"):
            add(r["entity_id"], r["proposed_value"], f"review:{r['review_id']}", r["reason"],
                r["proposed_by"] or r["source_id"] or "source update", r["created_at"], r["review_id"])
        for e in self.conn.execute("SELECT event_id, ticket_url, created_at, primary_source_id FROM events WHERE "
                                   "ticket_url IS NOT NULL AND ticket_url != ''"):
            add(e["event_id"], e["ticket_url"], "event.ticket_url", "current ticket URL on the event",
                e["primary_source_id"], e["created_at"])
            found[(e["event_id"], e["ticket_url"])]["current"] = True
        for link in self.conn.execute("SELECT * FROM ticket_links"):
            add(link["event_id"], link["url"], link["origin"], link["discovered_via"], "", link["created_at"])
        links = {(r["event_id"], r["url"]): dict(r) for r in self.conn.execute("SELECT * FROM ticket_links")}
        events = {r["event_id"]: dict(r) for r in self.conn.execute(
            "SELECT event_id, COALESCE(display_title, canonical_title) AS title, start_date, start_datetime, "
            "venue_name, event_status, ticket_url FROM events")}
        result = []
        for (event_id, url), item in found.items():
            event = events.get(event_id)
            if event is None:
                continue
            link = links.get((event_id, url))
            default = "awaiting_verification" if item["review_id"] else "unknown"
            result.append({**item, "key": url_key(url), "event": event, "link": link,
                           "status": link["status"] if link else default,
                           "last_checked_at": link["last_checked_at"] if link else None})
        return sorted(result, key=lambda c: (c["event"]["start_date"], c["event"]["title"]))

    def find(self, event_id: str, key: str) -> dict:
        for item in self.candidates():
            if item["event_id"] == event_id and item["key"] == key:
                return item
        raise TicketLinkError("unknown ticket link")

    def checks(self, link_id: int | None) -> list[dict]:
        if link_id is None:
            return []
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM ticket_link_checks WHERE link_id = ? ORDER BY "
                                                   "check_id DESC", (link_id,))]
        for r in rows:
            r["evidence"] = json.loads(r.pop("evidence_json"))
        return rows

    def stats(self) -> dict[str, int]:
        counts = {s: 0 for s in STATUSES}
        for item in self.candidates():
            counts[item["status"]] += 1
        return counts

    # -- write -----------------------------------------------------------------------------------------------
    def _ensure(self, item: dict) -> int:
        now_s = iso(self.clock())
        self.conn.execute(
            "INSERT INTO ticket_links(event_id, url, origin, discovered_via, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(event_id, url) DO NOTHING",
            (item["event_id"], item["url"], item["origin"], item["discovered_via"][:500], item["status"], now_s, now_s))
        return self.conn.execute("SELECT link_id FROM ticket_links WHERE event_id = ? AND url = ?",
                                 (item["event_id"], item["url"])).fetchone()[0]

    def check(self, event_id: str, key: str, *, actor: str) -> dict:
        """Read the page once (user-triggered). Only URLs already under consideration can be fetched."""
        item = self.find(event_id, key)
        outcome, suggested, final, title, error, evidence = "failed", None, None, None, "", {}
        try:
            page = self.reader_factory().read(item["url"])
        except WebError as exc:
            error = str(exc)
            if "robots.txt" in error or "only plain public" in error or "non-public" in error or "not a public" in error:
                outcome = "blocked"
            elif re.search(r"HTTP (404|410)", error):
                suggested = "broken"
            elif re.search(r"HTTP (401|403)", error):
                suggested = "login_wall"
            elif "not an HTML page" not in error:
                suggested = "broken"
            evidence = {"reason": error}
        else:
            outcome = "fetched"
            suggested, evidence = suggest(item["event"], item["url"], page)
            final, title = page.final_url, page.title
        now = self.clock()
        with transaction(self.conn):
            link_id = self._ensure(item)
            cursor = self.conn.execute(
                "INSERT INTO ticket_link_checks(link_id, requested_by, checked_at, outcome, final_url, page_title, "
                "suggested_status, evidence_json, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (link_id, actor, iso(now), outcome, final, (title or "")[:300], suggested,
                 json.dumps(evidence, ensure_ascii=False, default=str), error[:500]))
            self.conn.execute("UPDATE ticket_links SET last_checked_at = ?, last_check_id = ?, updated_at = ? WHERE "
                              "link_id = ?", (iso(now), cursor.lastrowid, iso(now), link_id))
            audit.record(self.conn, actor, "ticket_link.checked", "ticket_link", str(link_id),
                         {"url": item["url"], "outcome": outcome, "suggested": suggested}, now)
        return {"outcome": outcome, "suggested": suggested, "error": error}

    def decide(self, event_id: str, key: str, status: str, note: str, *, actor: str) -> str:
        if status not in STATUSES or status == "unknown":
            raise TicketLinkError("choose a verification status")
        note = (note or "").strip()[:1000]
        item = self.find(event_id, key)
        link = item["link"]
        if not note and not (link and link["last_check_id"]):
            raise TicketLinkError("run a check or describe how you verified the link")
        now = self.clock()
        message = f"Ticket link marked {LABELS[status].lower()}"
        with transaction(self.conn):
            link_id = self._ensure(item)
            previous = self.conn.execute("SELECT status FROM ticket_links WHERE link_id = ?", (link_id,)).fetchone()[0]
            if item["review_id"] and status == "verified":
                ReviewQueue(self.conn).resolve(item["review_id"], accept=True, actor=actor,
                                               note=note or "verified in the ticket workspace", now=now)
                message += "; the event's ticket URL was updated through the review queue"
            elif item["review_id"] and status in NEGATIVE:
                ReviewQueue(self.conn).resolve(item["review_id"], accept=False, actor=actor,
                                               note=f"{LABELS[status]}: {note}", now=now)
                message += "; the proposal was rejected"
            self.conn.execute("UPDATE ticket_links SET status = ?, decided_by = ?, decided_at = ?, decision_note = ?, "
                              "updated_at = ? WHERE link_id = ?", (status, actor, iso(now), note, iso(now), link_id))
            audit.record(self.conn, actor, "ticket_link.decided", "ticket_link", str(link_id),
                         {"url": item["url"], "event_id": event_id, "from": previous, "to": status, "note": note}, now)
        return message

    def record_queue_decision(self, review_id: int, accepted: bool, note: str, *, actor: str) -> None:
        """Keep the link status in step when a ticket proposal is decided directly in the review queue."""
        item = self.conn.execute("SELECT entity_id, proposed_value, reason FROM review_items WHERE review_id = ? AND "
                                 "field = 'ticket_url'", (review_id,)).fetchone()
        if item is None:
            return
        now = self.clock()
        data = {"event_id": item["entity_id"], "url": item["proposed_value"], "origin": f"review:{review_id}",
                "discovered_via": item["reason"] or "", "status": "awaiting_verification"}
        with transaction(self.conn):
            link_id = self._ensure(data)
            self.conn.execute("UPDATE ticket_links SET status = ?, decided_by = ?, decided_at = ?, decision_note = ?, "
                              "updated_at = ? WHERE link_id = ?",
                              ("verified" if accepted else "rejected", actor, iso(now), note, iso(now), link_id))
