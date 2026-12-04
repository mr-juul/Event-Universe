"""Distribution eligibility: a deterministic, explained decision per (canonical article, destination site). It only
calculates; nothing is distributed or published. Order: central editorial status, site status, site exception,
then requirements (geographic relevance from the existing Distributor links, currency, restrictions)."""
from __future__ import annotations

import json
import sqlite3
from datetime import date

from .media_rights import EFFECTIVE_SQL, USABLE_SQL

RESULTS = {
    "eligible": "Eligible",
    "blocked_central": "Blocked by central editorial status",
    "blocked_site": "Blocked by site status",
    "blocked_exception": "Blocked by site exception",
    "blocked_requirements": "Blocked by missing requirements",
}
BLOCKING_EXCEPTION = ("requested", "awaiting_review", "under_review", "escalated", "resolved_block")
NEGATIVE_TICKETS = ("generic_shop", "login_wall", "broken", "wrong_event", "expired", "rejected")


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"check": name, "ok": ok, "detail": detail}


def evaluate(conn: sqlite3.Connection, content_id: str, site: dict, today: date) -> dict:
    item = conn.execute("SELECT i.status, r.event_ids_json, r.image_refs_json FROM content_items i LEFT JOIN "
                        "content_revisions r ON r.content_id = i.content_id AND r.revision = i.current_revision WHERE "
                        "i.content_id = ?", (content_id,)).fetchone()
    if item is None:
        raise ValueError("unknown content")
    event_ids = json.loads(item["event_ids_json"] or "[]")
    checks = [_check("central_approval", item["status"] == "approved",
                     "approved by the central editorial engine" if item["status"] == "approved"
                     else f"central editorial status is {item['status']}"),
              _check("site_active", bool(site["active"]), "site is active" if site["active"] else "site is inactive")]
    exception = conn.execute(
        "SELECT exception_id, status FROM site_exceptions WHERE content_id = ? AND site_id = ? ORDER BY exception_id "
        "DESC LIMIT 1", (content_id, site["site_id"])).fetchone()
    blocked_by_exception = bool(exception and exception["status"] in BLOCKING_EXCEPTION)
    checks.append(_check("site_exception", not blocked_by_exception,
                         f"exception #{exception['exception_id']} is {exception['status'].replace('_', ' ')}"
                         if exception else "no exception for this site"))
    events = [dict(r) for r in conn.execute(
        "SELECT e.event_id, e.canonical_title, e.start_date, e.end_datetime, e.event_status, e.ticket_url, "
        "l.distance_km FROM events e "
        "LEFT JOIN event_site_links l ON l.event_id = e.event_id AND l.site_id = ? AND l.active = 1 WHERE e.event_id "
        "IN (SELECT value FROM json_each(?))", (site["site_id"], json.dumps(event_ids)))]
    inside = [e for e in events if e["distance_km"] is not None]
    checks.append(_check("geographic_relevance", bool(events) and len(inside) == len(events),
                         f"{len(inside)} of {len(events)} events lie within {site['radius_km']:g} km of the site centre"))
    # an event that is still running (an exhibition, a season) is as current as one that has not started
    upcoming = [e for e in events if max(e["start_date"], (e["end_datetime"] or "")[:10]) >= today.isoformat()
                and e["event_status"] != "cancelled"]
    cancelled = [e["canonical_title"] for e in events if e["event_status"] == "cancelled"]
    checks.append(_check("article_current", bool(upcoming) and not cancelled,
                         f"cancelled: {', '.join(cancelled)}" if cancelled else
                         f"{len(upcoming)} of {len(events)} events are upcoming"))
    restrictions = []
    invalid = {(r["event_id"], r["url"]) for r in conn.execute(
        "SELECT event_id, url FROM ticket_links WHERE status IN (%s)" % ",".join("?" * len(NEGATIVE_TICKETS)),
        NEGATIVE_TICKETS)}
    restrictions += [f"ticket URL of {e['canonical_title']} judged invalid" for e in events
                     if (e["event_id"], e["ticket_url"]) in invalid]
    attached = {r.get("url") for r in json.loads(item["image_refs_json"] or "[]") if isinstance(r, dict)}
    if attached:
        usable = {r["url"] for r in conn.execute(
            f"SELECT c.url, {USABLE_SQL} AS usable FROM image_candidates c LEFT JOIN image_rights x ON x.image_id = "
            f"c.image_id WHERE c.content_id = :content", {"today": today.isoformat(), "content": content_id})
            if r["usable"]}
        missing = attached - usable
        if missing:
            restrictions.append(f"{len(missing)} attached image(s) without human-confirmed usable rights")
    checks.append(_check("mandatory_restrictions", not restrictions,
                         "; ".join(restrictions) if restrictions else "no outstanding restriction"))
    by_name = {c["check"]: c for c in checks}
    if not by_name["central_approval"]["ok"]:
        result = "blocked_central"
    elif not by_name["site_active"]["ok"]:
        result = "blocked_site"
    elif not by_name["site_exception"]["ok"]:
        result = "blocked_exception"
    elif not all(c["ok"] for c in checks):
        result = "blocked_requirements"
    else:
        result = "eligible"
    failing = [c["detail"] for c in checks if not c["ok"]]
    return {"content_id": content_id, "site_id": site["site_id"], "domain": site["domain"], "result": result,
            "label": RESULTS[result], "explanation": "; ".join(failing) if failing else "all requirements met",
            "checks": checks}


def evaluate_all(conn: sqlite3.Connection, content_id: str, today: date) -> list[dict]:
    return [evaluate(conn, content_id, dict(s), today) for s in conn.execute("SELECT * FROM sites ORDER BY domain")]


def summary(conn: sqlite3.Connection, today: date) -> dict:
    """Approved articles eligible for at least one site, and approved articles blocked for a site by an exception."""
    approved = [r[0] for r in conn.execute("SELECT content_id FROM content_items WHERE status = 'approved'")]
    eligible, exception_blocked, pairs = 0, 0, {k: 0 for k in RESULTS}
    for content_id in approved:
        rows = evaluate_all(conn, content_id, today)
        for r in rows:
            pairs[r["result"]] += 1
        eligible += any(r["result"] == "eligible" for r in rows)
        exception_blocked += any(r["result"] == "blocked_exception" for r in rows)
    return {"approved": len(approved), "eligible_articles": eligible, "exception_blocked_articles": exception_blocked,
            "pairs": pairs}
