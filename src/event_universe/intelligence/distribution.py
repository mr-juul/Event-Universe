"""Central content distribution: one central article, evaluated for every site; calculation only.

Eligibility per (article, site) comes from the Phase 6 engine (central status, site status, site exception,
geography, currency, restrictions) plus the site's own rules (its feature switches). A local angle is an explicit,
validated variation of the central article's headline and introduction: it may not introduce facts, dates or times
that the central article does not contain, so the factual basis stays shared."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date

from .. import audit
from ..agents.editorial import DATE_PHRASE, TIME_PHRASE
from ..db import iso, transaction, utc_now
from ..eligibility import evaluate
from ..site_config import ConfigStore


class DistributionError(ValueError):
    pass


def _local_rules(conn: sqlite3.Connection, site_id: str) -> dict:
    features = ConfigStore(conn).effective(site_id, "features")["data"]
    ok = bool(features.get("editorial_articles", True))
    return {"check": "local_rules", "ok": ok,
            "detail": "the site shows editorial articles" if ok else "the site has editorial articles switched off"}


def compute(conn: sqlite3.Connection, content_id: str, *, today: date, clock=utc_now) -> list[dict]:
    """Evaluate and snapshot the article for every site. Nothing is published or copied."""
    revision = conn.execute("SELECT current_revision FROM content_items WHERE content_id = ?", (content_id,)).fetchone()
    if revision is None:
        raise DistributionError("unknown content")
    now = clock()
    out = []
    with transaction(conn):
        for site in conn.execute("SELECT * FROM sites ORDER BY domain").fetchall():
            result = evaluate(conn, content_id, dict(site), today)
            rule = _local_rules(conn, site["site_id"])
            result["checks"].append(rule)
            if result["result"] == "eligible" and not rule["ok"]:
                result["result"], result["explanation"] = "blocked_requirements", rule["detail"]
            variant = conn.execute("SELECT variant_id FROM content_variants WHERE content_id = ? AND site_id = ? AND "
                                   "status = 'active'", (content_id, site["site_id"])).fetchone()
            conn.execute(
                "INSERT INTO content_distribution(content_id, site_id, revision, result, explanation, checks_json, "
                "variant_id, computed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(content_id, site_id) DO UPDATE SET "
                "revision = excluded.revision, result = excluded.result, explanation = excluded.explanation, "
                "checks_json = excluded.checks_json, variant_id = excluded.variant_id, computed_at = excluded.computed_at",
                (content_id, site["site_id"], revision[0], result["result"], result["explanation"],
                 json.dumps(result["checks"]), variant[0] if variant else None, iso(now)))
            out.append({**result, "variant_id": variant[0] if variant else None, "name": site["name"]})
    return out


def compute_all(conn: sqlite3.Connection, *, today: date, clock=utc_now) -> dict:
    ids = [r[0] for r in conn.execute("SELECT content_id FROM content_items WHERE status IN ('approved', 'unresolved', "
                                      "'in_review') AND current_revision > 0")]
    counts: dict[str, int] = {}
    for content_id in ids:
        for row in compute(conn, content_id, today=today, clock=clock):
            counts[row["result"]] = counts.get(row["result"], 0) + 1
    return {"articles": len(ids), "pairs": counts}


def matrix(conn: sqlite3.Connection) -> dict:
    sites = [dict(r) for r in conn.execute("SELECT site_id, domain, name, active FROM sites ORDER BY domain")]
    rows = {}
    for r in conn.execute("SELECT d.*, i.status, rv.headline FROM content_distribution d JOIN content_items i ON "
                          "i.content_id = d.content_id LEFT JOIN content_revisions rv ON rv.content_id = d.content_id AND "
                          "rv.revision = i.current_revision ORDER BY rv.headline"):
        entry = rows.setdefault(r["content_id"], {"content_id": r["content_id"], "headline": r["headline"],
                                                  "status": r["status"], "sites": {}})
        entry["sites"][r["site_id"]] = {"result": r["result"], "explanation": r["explanation"],
                                        "variant_id": r["variant_id"], "computed_at": r["computed_at"]}
    return {"sites": sites, "rows": list(rows.values())}


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def add_variant(conn: sqlite3.Connection, content_id: str, site_id: str, *, angle: str, headline: str,
                introduction: str, reason: str, actor: str, clock=utc_now) -> int:
    """An explicit local editorial variation. The facts stay the central article's: no new dates, times or numbers."""
    item = conn.execute("SELECT i.status, i.current_revision, r.headline, r.introduction, r.body, r.event_ids_json FROM "
                        "content_items i JOIN content_revisions r ON r.content_id = i.content_id AND r.revision = "
                        "i.current_revision WHERE i.content_id = ?", (content_id,)).fetchone()
    if item is None:
        raise DistributionError("unknown content or no revision")
    if item["status"] in ("rejected",):
        raise DistributionError("a rejected article has no variants")
    if not (angle.strip() and headline.strip() and introduction.strip() and reason.strip()):
        raise DistributionError("angle, headline, introduction and reason are required")
    events = json.loads(item["event_ids_json"])
    linked = conn.execute("SELECT COUNT(*) FROM event_site_links WHERE site_id = ? AND active = 1 AND event_id IN "
                          "(SELECT value FROM json_each(?))", (site_id, json.dumps(events))).fetchone()[0]
    if not linked:
        raise DistributionError("the site shows none of the article's events; a local variant makes no sense there")
    central = f"{item['headline']}\n{item['introduction']}\n{item['body']}"
    local = f"{headline}\n{introduction}"
    new_numbers = _numbers(local) - _numbers(central)
    new_dates = {m.group(0).lower() for m in DATE_PHRASE.finditer(local)} - \
        {m.group(0).lower() for m in DATE_PHRASE.finditer(central)}
    new_times = {m.group(0) for m in TIME_PHRASE.finditer(local)} - {m.group(0) for m in TIME_PHRASE.finditer(central)}
    if new_numbers or new_dates or new_times:
        raise DistributionError(f"the variant adds facts the central article does not contain: "
                                f"{sorted(new_numbers | new_dates | new_times)}")
    now = clock()
    with transaction(conn):
        conn.execute(
            "INSERT INTO content_variants(content_id, site_id, base_revision, angle, headline, introduction, status, "
            "reason, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?) ON CONFLICT"
            "(content_id, site_id) DO UPDATE SET base_revision = excluded.base_revision, angle = excluded.angle, "
            "headline = excluded.headline, introduction = excluded.introduction, status = 'active', reason = "
            "excluded.reason, updated_at = excluded.updated_at",
            (content_id, site_id, item["current_revision"], angle.strip()[:300], headline.strip()[:150],
             introduction.strip()[:600], reason.strip()[:500], actor, iso(now), iso(now)))
        variant_id = conn.execute("SELECT variant_id FROM content_variants WHERE content_id = ? AND site_id = ?",
                                  (content_id, site_id)).fetchone()[0]
        audit.record(conn, actor, "content.variant", "content", content_id, {"site": site_id, "variant": variant_id},
                     now)
    return variant_id


def withdraw_variant(conn: sqlite3.Connection, variant_id: int, *, actor: str, reason: str, clock=utc_now) -> None:
    if not reason.strip():
        raise DistributionError("a reason is required")
    now = clock()
    with transaction(conn):
        row = conn.execute("SELECT content_id FROM content_variants WHERE variant_id = ?", (variant_id,)).fetchone()
        if row is None:
            raise DistributionError("unknown variant")
        conn.execute("UPDATE content_variants SET status = 'withdrawn', reason = ?, updated_at = ? WHERE variant_id = ?",
                     (reason.strip()[:500], iso(now), variant_id))
        audit.record(conn, actor, "content.variant_withdrawn", "content", row[0], {"variant": variant_id}, now)


def variants(conn: sqlite3.Connection, content_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT v.*, s.domain FROM content_variants v JOIN sites s ON s.site_id = "
                                          "v.site_id WHERE v.content_id = ? ORDER BY s.domain", (content_id,))]
