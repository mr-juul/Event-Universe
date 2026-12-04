"""Read-only data access for the public website. Every query is scoped to one site through its active
``event_site_links`` rows (the geographic distribution), so a site can never show another site's events.

Publication rules enforced here, not in templates:
- times are shown only when ``time_precision = 'datetime'``;
- addresses only for venues verified by a person or matched to the official address register;
- ticket links only when a ticket-link check verified them; prices and availability are never shown;
- images only with human-confirmed usable rights (https URLs only);
- articles only when approved centrally and eligible for the site (Phase 6 eligibility)."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import date, timedelta
from typing import Any

from .. import eligibility
from ..media import public as media_public
from ..media_rights import USABLE_SQL

HIDDEN_STATES = ("cancelled", "archived", "completed")
DEMO_SOURCE_PREFIX = "demo_"
WHEN = {"all": "Alle kommende", "today": "I dag", "weekend": "Denne weekend", "week": "Næste 7 dage",
        "month": "Næste 30 dage"}
SORTS = {"date": "Dato", "title": "Titel", "distance": "Afstand"}
_TRANSLIT = str.maketrans({"æ": "ae", "ø": "oe", "å": "aa", "Æ": "ae", "Ø": "oe", "Å": "aa", "ß": "ss"})


def slugify(text: str, limit: int = 80) -> str:
    text = unicodedata.normalize("NFKD", (text or "").translate(_TRANSLIT)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "event"


def weekend(today: date) -> tuple[date, date]:
    """Friday-Sunday of the current weekend (if today is Fri-Sun) or the next one."""
    if today.weekday() >= 4:
        friday = today - timedelta(days=today.weekday() - 4)
    else:
        friday = today + timedelta(days=4 - today.weekday())
    return friday, friday + timedelta(days=2)


def window(when: str, today: date, listing_days: int) -> tuple[date, date]:
    if when == "today":
        return today, today
    if when == "weekend":
        friday, sunday = weekend(today)
        return max(friday, today), sunday
    if when == "week":
        return today, today + timedelta(days=6)
    if when == "month":
        return today, today + timedelta(days=29)
    return today, today + timedelta(days=listing_days)


_SELECT = (
    "SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.description, e.long_description, "
    "e.category, e.start_datetime, e.end_datetime, e.start_date, e.time_precision, e.official_event_url, "
    "e.event_status, e.primary_source_id, e.updated_at, e.venue_name, e.city, l.distance_km, v.name AS v_name, "
    "v.city AS v_city, v.address AS v_address, v.postal_code AS v_postal, v.verification_status AS v_verified, "
    "v.address_ref AS v_ref, (SELECT CASE WHEN s.kind IN ('venue', 'organizer', 'government') THEN s.base_url END "
    "FROM event_sources s WHERE s.source_id = e.primary_source_id) AS source_home "
    "FROM event_site_links l JOIN events e ON e.event_id = l.event_id "
    "LEFT JOIN venues v ON v.venue_id = e.venue_id WHERE l.site_id = ? AND l.active = 1")


def _https(url: Any) -> str | None:
    return url if isinstance(url, str) and url.startswith("https://") and len(url) <= 2000 else None


def _event(row: sqlite3.Row) -> dict:
    verified_address = row["v_address"] and (row["v_verified"] == "verified" or row["v_ref"])
    time_known = row["time_precision"] == "datetime" and len(row["start_datetime"] or "") >= 16
    return {
        "id": row["event_id"], "title": row["title"], "slug": slugify(row["title"]),
        "url": f"/events/{row['event_id']}/{slugify(row['title'])}",
        "description": (row["long_description"] or row["description"] or "").strip(),
        "category": (row["category"] or "").strip(), "start": row["start_datetime"], "start_date": row["start_date"],
        "end": row["end_datetime"] if time_known else None, "time_known": time_known,
        "time": row["start_datetime"][11:16] if time_known else None,
        "venue": row["v_name"] or row["venue_name"] or "", "city": row["v_city"] or row["city"] or "",
        "address": row["v_address"] if verified_address else None,
        "postal_code": row["v_postal"] if verified_address else None,
        "official_url": _https(row["official_event_url"]), "status": row["event_status"],
        "source_home": _https(row["source_home"]),
        "cancelled": row["event_status"] == "cancelled", "distance_km": row["distance_km"],
        "demo": (row["primary_source_id"] or "").startswith(DEMO_SOURCE_PREFIX), "updated_at": row["updated_at"],
        "image": None, "ticket_url": None}


def _visible(states: tuple[str, ...] = HIDDEN_STATES) -> str:
    return f" AND e.event_status NOT IN ({', '.join(repr(s) for s in states)})"


def _autopilot(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT value_json FROM agent_settings WHERE key = 'autopilot'").fetchone()
    return bool(row and json.loads(row[0]))


def attach_media(conn: sqlite3.Connection, events: list[dict], today: date, site_id: str | None = None) -> list[dict]:
    """Usable images (Media Engine first, then Phase 5 approved candidates) and verified ticket links."""
    if not events:
        return events
    ids = [e["id"] for e in events]
    engine = media_public.for_targets(conn, "event", ids, site_id, today) if site_id else {}
    marks = ", ".join("?" for _ in ids)
    named = ", ".join(f":p{i}" for i in range(len(ids)))
    images: dict[str, dict] = {}
    for r in conn.execute(
            f"SELECT c.event_id, c.url, c.attribution, c.license, {USABLE_SQL} AS usable FROM image_candidates c "
            f"LEFT JOIN image_rights x ON x.image_id = c.image_id WHERE c.event_id IN ({named}) ORDER BY c.created_at",
            {**{f"p{i}": v for i, v in enumerate(ids)}, "today": today.isoformat()}):
        if r["usable"] and _https(r["url"]) and r["event_id"] not in images:
            images[r["event_id"]] = {"url": r["url"], "attribution": r["attribution"] or "", "license": r["license"]}
    tickets = {r["event_id"]: r["url"] for r in conn.execute(
        f"SELECT event_id, url FROM ticket_links WHERE status = 'verified' AND event_id IN ({marks}) "
        "ORDER BY decided_at", ids) if _https(r["url"])}
    if _autopilot(conn):
        # An overview, not a fact check: the source's own ticket link is shown unless a check found it broken/wrong.
        bad = {(r["event_id"], r["url"]) for r in conn.execute(
            f"SELECT event_id, url FROM ticket_links WHERE status IN ('generic_shop', 'login_wall', 'broken', "
            f"'wrong_event', 'expired', 'rejected') AND event_id IN ({marks})", ids)}
        for r in conn.execute(f"SELECT event_id, ticket_url FROM events WHERE event_id IN ({marks}) AND ticket_url "
                              "LIKE 'https://%'", ids):
            if r["event_id"] not in tickets and (r["event_id"], r["ticket_url"]) not in bad:
                tickets[r["event_id"]] = r["ticket_url"]
    for e in events:
        legacy = images.get(e["id"])
        if legacy:
            legacy = {**legacy, "alt": "", "caption": "", "srcset": "", "srcset_webp": "", "width": None,
                      "height": None, "hero_url": legacy["url"], "local": False}
        found = engine.get(e["id"]) or []
        e["image"], e["ticket_url"] = (found[0] if found else legacy), tickets.get(e["id"])
        e["images"] = found
    return events


def list_events(conn: sqlite3.Connection, site_id: str, today: date, *, listing_days: int, when: str = "all",
                category: str | None = None, q: str | None = None, sort: str = "date", limit: int = 24,
                offset: int = 0) -> tuple[list[dict], int]:
    start, end = window(when, today, listing_days)
    where = _visible() + " AND e.start_date >= ? AND e.start_date <= ?"
    params: list[Any] = [site_id, start.isoformat(), end.isoformat()]
    if category:
        where += " AND e.category = ?"
        params.append(category)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where += (" AND (COALESCE(e.display_title, e.canonical_title) LIKE ? ESCAPE '\\' OR e.category LIKE ? "
                  "ESCAPE '\\' OR COALESCE(v.name, e.venue_name) LIKE ? ESCAPE '\\')")
        params += [like, like, like]
    order = {"title": "title COLLATE NOCASE, e.start_datetime", "distance": "l.distance_km, e.start_datetime"}.get(
        sort, "e.start_datetime, title")
    total = conn.execute(f"SELECT COUNT(*) FROM ({_SELECT}{where})", params).fetchone()[0]
    rows = conn.execute(f"{_SELECT}{where} ORDER BY {order} LIMIT ? OFFSET ?", (*params, limit, offset))
    return attach_media(conn, [_event(r) for r in rows], today, site_id), total


def categories(conn: sqlite3.Connection, site_id: str, today: date, listing_days: int) -> list[tuple[str, int]]:
    end = today + timedelta(days=listing_days)
    return [(r[0], r[1]) for r in conn.execute(
        f"SELECT e.category, COUNT(*) FROM event_site_links l JOIN events e ON e.event_id = l.event_id "
        f"WHERE l.site_id = ? AND l.active = 1{_visible()} AND e.start_date BETWEEN ? AND ? AND "
        f"COALESCE(TRIM(e.category), '') != '' GROUP BY e.category ORDER BY COUNT(*) DESC, e.category",
        (site_id, today.isoformat(), end.isoformat()))]


def event_detail(conn: sqlite3.Connection, site_id: str, event_id: str, today: date) -> dict | None:
    row = conn.execute(f"{_SELECT}{_visible(('archived',))} AND e.event_id = ?", (site_id, event_id)).fetchone()
    return attach_media(conn, [_event(row)], today, site_id)[0] if row else None


def related(conn: sqlite3.Connection, site_id: str, event: dict, today: date, limit: int = 4) -> list[dict]:
    rows = conn.execute(
        f"{_SELECT}{_visible()} AND e.event_id != ? AND e.start_date >= ? ORDER BY "
        "(e.category = ?) DESC, (COALESCE(v.name, e.venue_name) = ?) DESC, e.start_datetime LIMIT ?",
        (site_id, event["id"], today.isoformat(), event["category"], event["venue"], limit))
    return attach_media(conn, [_event(r) for r in rows], today, site_id)


def site_stats(conn: sqlite3.Connection, site_id: str, today: date, listing_days: int) -> dict:
    end = (today + timedelta(days=listing_days)).isoformat()
    row = conn.execute(
        f"SELECT COUNT(*), COUNT(DISTINCT COALESCE(e.venue_id, e.venue_name)) FROM event_site_links l JOIN events e "
        f"ON e.event_id = l.event_id WHERE l.site_id = ? AND l.active = 1{_visible()} AND e.start_date BETWEEN ? AND ?",
        (site_id, today.isoformat(), end)).fetchone()
    return {"events": row[0], "venues": row[1]}


# -- articles --------------------------------------------------------------------------------------------------------

def _eligible(conn: sqlite3.Connection, content_id: str, site: dict, today: date, preview: bool) -> bool:
    result = eligibility.evaluate(conn, content_id, site, today)
    if result["result"] == "eligible":
        return True
    # A preview of an inactive site may show what would be eligible once the site is active; nothing else.
    return preview and all(c["ok"] for c in result["checks"] if c["check"] != "site_active")


def _article(conn: sqlite3.Connection, row: sqlite3.Row, today: date, site_id: str | None = None) -> dict:
    sections = json.loads(row["sections_json"] or "[]")
    images = media_public.for_targets(conn, "article", [row["content_id"]], site_id, today).get(
        row["content_id"], []) if site_id else []
    image = images[0] if images else None
    for r in conn.execute(
            f"SELECT c.url, c.attribution, {USABLE_SQL} AS usable FROM image_candidates c LEFT JOIN image_rights x "
            "ON x.image_id = c.image_id WHERE c.content_id = :content", {"content": row["content_id"],
                                                                         "today": today.isoformat()}):
        if r["usable"] and _https(r["url"]) and image is None:
            image = {"url": r["url"], "attribution": r["attribution"] or "", "alt": "", "caption": "", "srcset": "",
                     "srcset_webp": "", "width": None, "height": None, "hero_url": r["url"], "local": False}
            break
    seo = json.loads(row["seo_json"] or "{}")
    return {"id": row["content_id"], "headline": row["headline"], "introduction": row["introduction"] or "",
            "sections": [s for s in sections if isinstance(s, dict)], "body": row["body"] or "",
            "slug": slugify(seo.get("slug") or row["headline"]),
            "url": f"/articles/{row['content_id']}/{slugify(seo.get('slug') or row['headline'])}",
            "type": row["content_type"], "approved_at": row["approved_at"], "modified_at": row["created_at"],
            "event_ids": json.loads(row["event_ids_json"] or "[]"),
            "source_refs": json.loads(row["source_refs_json"] or "[]"),
            "description": seo.get("meta_description") or row["introduction"] or "", "image": image,
            "images": images, "subheadline": row["subheadline"] or "",
            "fact_box": json.loads(row["fact_box_json"] or "{}")}


_ARTICLES = ("SELECT i.content_id, i.content_type, i.approved_at, r.headline, r.introduction, r.body, r.sections_json, "
             "r.event_ids_json, r.source_refs_json, r.seo_json, r.created_at, r.subheadline, r.fact_box_json FROM "
             "content_items i JOIN "
             "content_revisions r ON r.content_id = i.content_id AND r.revision = i.current_revision "
             "WHERE i.status = 'approved'")


def articles(conn: sqlite3.Connection, site: dict, today: date, *, preview: bool = False,
             limit: int | None = None) -> list[dict]:
    out = []
    for row in conn.execute(_ARTICLES + " ORDER BY i.approved_at DESC, i.content_id"):
        if _eligible(conn, row["content_id"], site, today, preview):
            out.append(_article(conn, row, today, site["site_id"]))
            if limit and len(out) >= limit:
                break
    return out


def article(conn: sqlite3.Connection, site: dict, content_id: str, today: date, *, preview: bool = False) -> dict | None:
    row = conn.execute(_ARTICLES + " AND i.content_id = ?", (content_id,)).fetchone()
    if row is None:
        return None
    if _eligible(conn, content_id, site, today, preview):
        return _article(conn, row, today, site["site_id"])
    if _archived(conn, content_id, site, today):
        return {**_article(conn, row, today, site["site_id"]), "archived": True}
    return None


def _archived(conn: sqlite3.Connection, content_id: str, site: dict, today: date) -> bool:
    """An article the site's owner published on the website this site replaced stays reachable at its address
    after its events are over (an archive page, never listed): approved, imported for this site, and blocked only
    because its events are past or no longer linked."""
    if not conn.execute("SELECT 1 FROM import_links WHERE site_id = ? AND target_type = 'article' AND target_id = ?",
                        (site["site_id"], content_id)).fetchone():
        return False
    checks = {c["check"]: c["ok"] for c in eligibility.evaluate(conn, content_id, site, today)["checks"]}
    return all(checks.get(k) for k in ("central_approval", "site_active", "site_exception", "mandatory_restrictions"))


def archived_articles(conn: sqlite3.Connection, site: dict, today: date) -> list[dict]:
    """The archive pages of a site (for the sitemap): imported articles that are no longer current."""
    out = []
    for (content_id,) in conn.execute("SELECT target_id FROM import_links WHERE site_id = ? AND target_type = "
                                      "'article' ORDER BY updated_at", (site["site_id"],)):
        art = article(conn, site, content_id, today)
        if art and art.get("archived"):
            out.append(art)
    return out


def article_sources(conn: sqlite3.Connection, refs: list[str]) -> list[dict]:
    refs = [r for r in refs if isinstance(r, str) and not r.startswith("event:")]
    if not refs:
        return []
    marks = ", ".join("?" for _ in refs)
    seen, out = set(), []
    for r in conn.execute(f"SELECT url, title, publisher FROM research_sources WHERE source_ref IN ({marks}) "
                          "ORDER BY observed_at", refs):
        url = r["url"] if isinstance(r["url"], str) and r["url"].startswith(("https://", "http://")) else None
        if url and url not in seen:
            seen.add(url)
            out.append({"url": url, "title": r["title"] or url, "publisher": r["publisher"] or ""})
    return out


def articles_for_event(conn: sqlite3.Connection, site: dict, event_id: str, today: date,
                       preview: bool = False) -> list[dict]:
    return [a for a in articles(conn, site, today, preview=preview) if event_id in a["event_ids"]]


def retired_article_target(conn: sqlite3.Connection, site_id: str, content_id: str, today: date) -> str | None:
    """Where an article about one event that was taken down (it was only a listing) now lives: the event's own
    page, or the calendar when the event is no longer shown."""
    row = conn.execute("SELECT r.event_ids_json FROM content_items i JOIN content_revisions r ON r.content_id = "
                       "i.content_id AND r.revision = i.current_revision WHERE i.content_id = ? AND i.content_type = "
                       "'event_article' AND i.status = 'rejected' AND EXISTS (SELECT 1 FROM editorial_decisions d "
                       "WHERE d.content_id = i.content_id AND d.reasons_json LIKE '%retired_thin_article%')",
                       (content_id,)).fetchone()
    if row is None:
        return None
    ids = json.loads(row[0] or "[]")[:1]
    found = events_by_ids(conn, site_id, ids, today)
    return found[0]["url"] if found else "/events"


def events_by_ids(conn: sqlite3.Connection, site_id: str, ids: list[str], today: date) -> list[dict]:
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(f"{_SELECT}{_visible()} AND e.event_id IN ({marks}) ORDER BY e.start_datetime",
                        (site_id, *ids))
    return attach_media(conn, [_event(r) for r in rows], today, site_id)
