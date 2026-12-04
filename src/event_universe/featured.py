"""The front page's featured slot ("Fremhævet", under "Ugens udvalgte").

Priority: an active sponsored piece always wins; then a piece the owner pinned (not sponsored); otherwise the slot is
filled automatically with the newest approved article for the site (else the week's most complete event). Sponsored
pieces are clearly labelled "Sponsoreret" with the sponsor's name, and their links carry rel="sponsored" (Danish
marketing law and Google's link rules)."""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from . import audit
from .db import iso, transaction, utc_now

MAX_DAYS = 365


class FeaturedError(ValueError):
    pass


def _https(value: str) -> str:
    value = (value or "").strip()
    if value and not re.match(r"^https://[^\s<>\"']+$", value):
        raise FeaturedError("links og billeder skal være https://-adresser")
    return value[:2000]


def save(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str, feature_id: str | None = None,
         now: datetime | None = None) -> str:
    now = now or utc_now()
    headline = " ".join((data.get("headline") or "").split())[:200]
    if not headline:
        raise FeaturedError("skriv en overskrift")
    site_id = data.get("site_id") or ""
    if not conn.execute("SELECT 1 FROM sites WHERE site_id = ?", (site_id,)).fetchone():
        raise FeaturedError("vælg et site")
    sponsored = bool(data.get("sponsored"))
    sponsor = " ".join((data.get("sponsor") or "").split())[:120]
    if sponsored and not sponsor:
        raise FeaturedError("skriv hvem der sponsorerer (vises ved indholdet)")
    try:
        starts = date.fromisoformat(data.get("starts_on") or now.astimezone().date().isoformat())
        days = int(data.get("days") or 7)
    except ValueError:
        raise FeaturedError("ugyldig startdato eller varighed") from None
    if not 1 <= days <= MAX_DAYS:
        raise FeaturedError(f"varigheden skal være 1-{MAX_DAYS} dage")
    ends = starts + timedelta(days=days - 1)
    values = (site_id, int(sponsored), sponsor, headline, (data.get("introduction") or "").strip()[:600],
              (data.get("body") or "").strip()[:20000], _https(data.get("image_url", "")),
              _https(data.get("link_url", "")), " ".join((data.get("link_text") or "").split())[:80],
              starts.isoformat(), ends.isoformat())
    with transaction(conn):
        if feature_id:
            if not conn.execute(
                    "UPDATE featured_content SET site_id = ?, sponsored = ?, sponsor = ?, headline = ?, introduction = ?, "
                    "body = ?, image_url = ?, link_url = ?, link_text = ?, starts_on = ?, ends_on = ?, status = 'active', "
                    "updated_at = ? WHERE feature_id = ?", (*values, iso(now), feature_id)).rowcount:
                raise FeaturedError("ukendt indhold")
        else:
            feature_id = str(uuid.uuid4())
            conn.execute("INSERT INTO featured_content(feature_id, site_id, sponsored, sponsor, headline, introduction, "
                         "body, image_url, link_url, link_text, starts_on, ends_on, created_by, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (feature_id, *values, actor, iso(now), iso(now)))
        audit.record(conn, actor, "featured.saved", "featured", feature_id,
                     {"site": site_id, "sponsored": sponsored, "from": values[9], "to": values[10]}, now)
    return feature_id


def stop(conn: sqlite3.Connection, feature_id: str, *, actor: str, now: datetime | None = None) -> None:
    with transaction(conn):
        if not conn.execute("UPDATE featured_content SET status = 'stopped', updated_at = ? WHERE feature_id = ?",
                            (iso(now or utc_now()), feature_id)).rowcount:
            raise FeaturedError("ukendt indhold")
        audit.record(conn, actor, "featured.stopped", "featured", feature_id, {}, now)


def get(conn: sqlite3.Connection, feature_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM featured_content WHERE feature_id = ?", (feature_id,)).fetchone()
    return dict(row) if row else None


def listing(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT f.*, s.domain, s.name AS site_name FROM featured_content f JOIN sites s ON s.site_id = f.site_id "
        "ORDER BY f.status, f.ends_on DESC, f.created_at DESC")]


def running(conn: sqlite3.Connection, site_id: str, today: date) -> dict | None:
    """The owner's piece that owns the slot today: sponsored first, then the newest start."""
    row = conn.execute("SELECT * FROM featured_content WHERE site_id = ? AND status = 'active' AND starts_on <= ? AND "
                       "ends_on >= ? ORDER BY sponsored DESC, starts_on DESC, created_at DESC LIMIT 1",
                       (site_id, today.isoformat(), today.isoformat())).fetchone()
    return dict(row) if row else None


def is_visible(conn: sqlite3.Connection, feature_id: str, site_id: str, today: date) -> dict | None:
    row = conn.execute("SELECT * FROM featured_content WHERE feature_id = ? AND site_id = ? AND status = 'active' AND "
                       "starts_on <= ? AND ends_on >= ?", (feature_id, site_id, today.isoformat(),
                                                           today.isoformat())).fetchone()
    return dict(row) if row else None


def slot(conn: sqlite3.Connection, site: dict, today: date, *, exclude_events: set[str] = frozenset(),
         preview: bool = False) -> dict | None:
    """What the featured slot shows: {"kind": sponsored|pick|auto_article|auto_event, ...card fields}."""
    from .public import data
    from .public.data import slugify
    own = running(conn, site["site_id"], today)
    if own:
        return {"kind": "sponsored" if own["sponsored"] else "pick", "headline": own["headline"],
                "introduction": own["introduction"], "image": own["image_url"] or None, "sponsor": own["sponsor"],
                "url": f"/fremhaevet/{own['feature_id']}/{slugify(own['headline'])}"}
    articles = data.articles(conn, site, today, preview=preview, limit=5)
    art = next((a for a in articles if a.get("image")), articles[0] if articles else None)
    if art:
        return {"kind": "auto_article", "headline": art["headline"], "introduction": art["description"],
                "image": (art.get("image") or {}).get("url"), "sponsor": "", "url": art["url"]}
    week, _ = data.list_events(conn, site["site_id"], today, listing_days=7, when="week", limit=40)
    pool = [e for e in week if e["id"] not in exclude_events and not e["cancelled"]] or week
    best = sorted(pool, key=lambda e: (not (e.get("image") or {}).get("url"), not e.get("ticket_url"),
                                       not e["description"], e["start"] or ""))
    if best:
        e = best[0]
        return {"kind": "auto_event", "headline": e["title"], "introduction": e["description"][:220],
                "image": (e.get("image") or {}).get("url"), "sponsor": "", "url": e["url"]}
    return None
