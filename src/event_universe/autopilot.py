"""Decisions the agents take on their own, so the sites run without anyone in the Control Center.

Every decision is rule-based, audited under the deciding agent's name and reversible from the Control Center. The
rules are conservative: when the evidence is not good enough the item is closed as "not used" (the safe choice
for a public site), never applied on a guess.

* Data Steward: duplicate pairs, field proposals from other sources, drafts the Editor-in-Chief held, ticket links.
* Image Rights: rights decisions for image candidates, and press images from organisers' own event pages.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Callable
from urllib.parse import urlsplit

from . import audit
from .db import iso, transaction, utc_now
from .events import EventError, EventStore
from .media_rights import MediaRights, RightsError
from .review import ReviewError, ReviewQueue

OFFICIAL_KINDS = ("organizer", "venue", "government")
SAME_EVENT_SCORE = 0.92
STALE_PROPOSAL_DAYS = 7
HELD_DRAFT_HOURS = 24
PRESS_IMAGE_DAYS_AFTER = 60
PRESS_SUITABILITY = ("official promotional image (og:image)", "image in the event's structured data",
                     "press image from the organiser's event page")


def _host(url: str | None) -> str:
    return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")


# -- Data Steward -------------------------------------------------------------------------------------------------

def _keeper_rank(conn: sqlite3.Connection, event: sqlite3.Row) -> tuple:
    in_content = conn.execute("SELECT 1 FROM content_revisions WHERE event_ids_json LIKE ? LIMIT 1",
                              (f'%"{event["event_id"]}"%',)).fetchone() is not None
    trust = conn.execute("SELECT trust_rank FROM event_sources WHERE source_id = ?",
                         (event["primary_source_id"],)).fetchone()
    return (in_content, event["event_status"] in ("published", "editorially_selected", "enriched", "verified"),
            trust[0] if trust else 0, -_ts(event["created_at"]))


def _ts(value: str | None) -> float:
    try:
        return datetime.fromisoformat(value or "").timestamp()
    except ValueError:
        return 0.0


def resolve_duplicates(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None,
                       limit: int = 200, ai_same: set[int] | None = None) -> dict[str, Any]:
    """Same title (≥85 % similar), same day, same town is already established by the matcher. Merged when the
    pair is near-identical or shares venue, start time or official page; otherwise kept apart. ``ai_same``: pairs the
    Data Steward's AI step judged to be the same event (only used for pairs the rules would keep apart)."""
    ai_same = ai_same or set()
    now = now or utc_now()
    store = EventStore(conn)
    merged, kept_apart, examples = 0, 0, []
    rows = conn.execute("SELECT * FROM duplicate_candidates WHERE status = 'pending' ORDER BY candidate_id LIMIT ?",
                        (limit,)).fetchall()
    for d in rows:
        a, b = store.get(d["event_id"]), store.get(d["possible_duplicate_of"])
        try:
            if "archived" in (a["event_status"], b["event_status"]):
                store.resolve_duplicate(d["candidate_id"], confirmed=False, actor=actor,
                                        note="automatisk: det ene event er allerede arkiveret", now=now)
                kept_apart += 1
                continue
            reasons = []
            if d["score"] >= SAME_EVENT_SCORE:
                reasons.append(f"titlerne er {d['score']:.0%} ens")
            if a["normalized_venue"] and a["normalized_venue"] == b["normalized_venue"]:
                reasons.append("samme sted")
            if a["time_precision"] == "datetime" and a["start_datetime"] == b["start_datetime"]:
                reasons.append("samme starttid")
            if a["official_url_key"] and a["official_url_key"] == b["official_url_key"]:
                reasons.append("samme officielle side")
            different_time = (a["time_precision"] == b["time_precision"] == "datetime"
                              and a["start_datetime"] != b["start_datetime"])
            if not reasons and d["candidate_id"] in ai_same and not different_time:
                reasons.append("AI vurderede, at det er samme event")
            if reasons and not (different_time and "samme officielle side" not in reasons):
                keep, drop = (a, b) if _keeper_rank(conn, a) >= _keeper_rank(conn, b) else (b, a)
                store.merge_duplicate(d["candidate_id"], keep=keep["event_id"], actor=actor,
                                      note="automatisk sammenlagt: " + ", ".join(reasons), now=now)
                merged += 1
                if len(examples) < 5:
                    examples.append(f"{keep['canonical_title']} ({keep['start_date']})")
            else:
                store.resolve_duplicate(d["candidate_id"], confirmed=False, actor=actor,
                                        note="automatisk: forskellige events (" + (
                                            "forskellig starttid" if different_time else "for svag lighed") + ")",
                                        now=now)
                kept_apart += 1
        except EventError:
            continue
    return {"merged": merged, "kept_apart": kept_apart, "examples": examples}


def borderline_pairs(conn: sqlite3.Connection, limit: int = 15) -> list[dict]:
    """Pending pairs the rules would keep apart (no shared venue, time or page, similarity under 92 %)."""
    out = []
    for d in conn.execute("SELECT d.candidate_id, d.score, a.canonical_title AS a_title, a.venue_name AS a_venue, "
                          "a.start_datetime AS a_start, a.description AS a_text, b.canonical_title AS b_title, "
                          "b.venue_name AS b_venue, b.start_datetime AS b_start, b.description AS b_text FROM "
                          "duplicate_candidates d JOIN events a ON a.event_id = d.event_id JOIN events b ON "
                          "b.event_id = d.possible_duplicate_of WHERE d.status = 'pending' AND d.score < ? LIMIT ?",
                          (SAME_EVENT_SCORE, limit)):
        out.append({k: (str(v)[:300] if isinstance(v, str) else v) for k, v in dict(d).items()})
    return out


def resolve_proposals(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None,
                      limit: int = 300) -> dict[str, Any]:
    """Field proposals (title, status, ticket link, category, organiser) from other sources and agents. The owner
    wants an overview, not a fact check: every proposal is applied right away, except a ticket link that is not a
    plain https:// address."""
    now = now or utc_now()
    queue = ReviewQueue(conn)
    accepted = rejected = 0
    rows = conn.execute("SELECT * FROM review_items WHERE status = 'pending' ORDER BY created_at LIMIT ?",
                        (limit,)).fetchall()
    from .ticket_links import TicketLinks
    for r in rows:
        ok = not (r["field"] == "ticket_url" and r["proposed_value"]
                  and not str(r["proposed_value"]).startswith("https://"))
        try:
            queue.resolve(r["review_id"], accept=ok, actor=actor,
                          note=f"automatisk: {'brugt' if ok else 'ikke en https-adresse'} (forslag fra "
                               f"{r['source_id'] or r['proposed_by'] or 'kilde'})", now=now)
        except (ReviewError, EventError, ValueError):
            continue
        accepted += ok
        rejected += not ok
        if r["field"] == "ticket_url":
            TicketLinks(conn).record_queue_decision(r["review_id"], ok, "automatisk", actor=actor)
    return {"accepted": accepted, "rejected": rejected}


def clear_review_queue(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None) -> dict[str, Any]:
    """The rest of the review queue: venue coordinates from the sources are taken as they are, venues without a
    position and facts research could not confirm are closed (the events stay on the sites)."""
    from .review_workflow import ReviewWorkflow
    from .venues import VenueError, VenueRegistry
    now = now or utc_now()
    venues = VenueRegistry(conn)
    flow = ReviewWorkflow(conn, lambda: now)
    accepted = closed = 0
    for v in conn.execute("SELECT venue_id, latitude FROM venues WHERE verification_status = 'unverified'").fetchall():
        try:
            if v["latitude"] is not None:
                venues.mark_verified(v["venue_id"], actor=actor, reason="automatisk: kildens position bruges", now=now)
                accepted += 1
                continue
        except VenueError:
            pass
        flow.record_decision(f"venue:{v['venue_id']}", "venue", "dismissed", "automatisk: ingen position", actor, None)
        closed += 1
    decided = {r[0] for r in conn.execute("SELECT item_key FROM review_decisions")}
    for (research_id,) in conn.execute(
            "SELECT research_id FROM research WHERE status = 'current' AND json_extract(findings_json, "
            "'$[0].verification') IN ('unverified', 'conflict')").fetchall():
        key = f"research:{research_id}"
        if key not in decided:
            flow.record_decision(key, "research", "dismissed", "automatisk: overblik, ikke faktatjek – eventet vises",
                                 actor, None)
            closed += 1
    return {"venues_accepted": accepted, "closed": closed}


HARD_CHECKS = {"dates", "times", "fabricated_quotes", "venue_names", "duplicate_content", "image_rights"}


def close_held_drafts(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None) -> dict[str, Any]:
    """Drafts the Editor-in-Chief held back. The owner wants things to go out: a draft held only for style or
    thoroughness (editorial value, wording, sources, revision limit) is approved right away. One that got a date,
    time, venue or quote wrong, or repeats another article, is never published and is closed after a day."""
    from .agents.editorial import ContentStore
    now = now or utc_now()
    before = iso(now - timedelta(hours=HELD_DRAFT_HOURS))
    approved = closed = 0
    store = ContentStore(conn)
    for r in conn.execute("SELECT content_id, current_revision, updated_at FROM content_items WHERE status = "
                          "'unresolved'").fetchall():
        last = conn.execute("SELECT reasons_json FROM editorial_decisions WHERE content_id = ? ORDER BY decision_id "
                            "DESC LIMIT 1", (r["content_id"],)).fetchone()
        codes = {x.get("code", "") for x in json.loads(last[0] if last else "[]")}
        hard = {c.split(":", 1)[1] for c in codes if c.startswith("failed_check:")} & HARD_CHECKS
        if not hard:
            with transaction(conn):
                conn.execute("UPDATE content_items SET status = 'approved', approved_at = ?, approved_by = ?, "
                             "updated_at = ? WHERE content_id = ? AND status = 'unresolved'",
                             (iso(now), actor, iso(now), r["content_id"]))
                store.record_decision(r["content_id"], r["current_revision"], "approved", actor=actor,
                                      reasons=[{"code": "autopilot_approved", "detail": "kun stil/grundighed holdt "
                                                "den tilbage: " + ", ".join(sorted(codes))[:300]}], now=now)
                audit.record(conn, actor, "content.approved", "content", r["content_id"], {"autopilot": True}, now)
            approved += 1
            continue
        if r["updated_at"] >= before:
            continue
        with transaction(conn):
            conn.execute("UPDATE content_items SET status = 'rejected', updated_at = ? WHERE content_id = ? AND "
                         "status = 'unresolved'", (iso(now), r["content_id"]))
            store.record_decision(r["content_id"], r["current_revision"], "rejected", actor=actor,
                                  reasons=[{"code": "autopilot_closed",
                                            "detail": "fejl i " + ", ".join(sorted(hard)) + "; ikke udgivet"}], now=now)
            audit.record(conn, actor, "content.rejected", "content", r["content_id"], {"reason": "held draft closed"},
                         now)
        closed += 1
    return {"closed": closed, "approved": approved, **retire_thin_articles(conn, actor=actor, now=now)}


THIN_ARTICLE_WORDS = 150


def retire_thin_articles(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None) -> dict[str, Any]:
    """An article about a single event that is really just its listing (the old template with "Hvornår/Hvor/Også
    på", or too few words) is taken down: the event has its own page, and old addresses redirect there. Articles
    imported from the site's previous website are left alone."""
    from .agents.editorial import ContentStore
    now = now or utc_now()
    store = ContentStore(conn)
    retired = 0
    for r in conn.execute(
            "SELECT i.content_id, i.current_revision, r.introduction, r.body FROM content_items i JOIN "
            "content_revisions r ON r.content_id = i.content_id AND r.revision = i.current_revision WHERE "
            "i.content_type = 'event_article' AND i.status = 'approved' AND NOT EXISTS (SELECT 1 FROM import_links l "
            "WHERE l.target_type = 'article' AND l.target_id = i.content_id)").fetchall():
        body = r["body"] or ""
        words = len(re.findall(r"\w+", f"{r['introduction'] or ''} {body}"))
        if words >= THIN_ARTICLE_WORDS and "## Hvornår" not in body and "## Også på" not in body:
            continue
        with transaction(conn):
            conn.execute("UPDATE content_items SET status = 'rejected', updated_at = ? WHERE content_id = ? AND "
                         "status = 'approved'", (iso(now), r["content_id"]))
            store.record_decision(r["content_id"], r["current_revision"], "rejected", actor=actor,
                                  reasons=[{"code": "retired_thin_article",
                                            "detail": f"kun en eventomtale ({words} ord); eventsiden dækker den"}],
                                  now=now)
            audit.record(conn, actor, "content.retired", "content", r["content_id"], {"words": words}, now)
        retired += 1
    return {"retired": retired}


def check_ticket_links(conn: sqlite3.Connection, *, actor: str, limit: int = 8,
                       reader_factory: Callable[[], Any] | None = None, today: date | None = None) -> dict[str, Any]:
    """Read the ticket pages of the soonest upcoming events once and take the checker's suggestion: verified links
    are shown on the sites, broken/wrong/sold-out ones are not."""
    from .ticket_links import NEGATIVE, TicketLinks, url_key
    today = today or utc_now().date()
    links = TicketLinks(conn, reader_factory=reader_factory) if reader_factory else TicketLinks(conn)
    rows = conn.execute(
        "SELECT e.event_id, e.ticket_url FROM events e WHERE e.ticket_url LIKE 'https://%' AND e.start_date >= ? AND "
        "e.event_status NOT IN ('cancelled', 'archived', 'completed') AND NOT EXISTS (SELECT 1 FROM ticket_links t "
        "WHERE t.event_id = e.event_id AND t.url = e.ticket_url AND (t.status NOT IN ('unknown', "
        "'awaiting_verification') OR t.last_checked_at >= ?)) ORDER BY e.start_date LIMIT ?",
        (today.isoformat(), (today - timedelta(days=3)).isoformat(), limit)).fetchall()
    verified = negative = undecided = 0
    for r in rows:
        key = url_key(r["ticket_url"])
        try:
            result = links.check(r["event_id"], key, actor=actor)
            suggested = result.get("suggested")
            if suggested == "verified" or suggested in NEGATIVE:
                links.decide(r["event_id"], key, suggested, f"automatisk efter tjek: {suggested}", actor=actor)
                verified += suggested == "verified"
                negative += suggested != "verified"
            else:
                undecided += 1
        except Exception:  # noqa: BLE001 - one bad page must not stop the rest
            undecided += 1
    return {"checked": len(rows), "verified": verified, "not_shown": negative, "undecided": undecided}


# -- Image Rights ----------------------------------------------------------------------------------------------------

def _cc_url(license_name: str) -> str | None:
    text = (license_name or "").upper().replace("-", " ")
    if text.startswith("CC0"):
        return "https://creativecommons.org/publicdomain/zero/1.0/"
    match = re.match(r"CC (BY(?: SA)?)\s*([\d.]+)?", text)
    if not match:
        return None
    return f"https://creativecommons.org/licenses/{match.group(1).lower().replace(' ', '-')}/{match.group(2) or '4.0'}/"


def harvest_press_images(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None,
                         limit: int = 200) -> dict[str, Any]:
    """Image candidates for upcoming events from the image the organiser/venue publishes in its own event data
    (JSON-LD image or og:image read by the source). The rights decision is taken separately (decide_images)."""
    import uuid
    now = now or utc_now()
    created = 0
    rows = conn.execute(
        "SELECT e.event_id, e.official_event_url, r.source_url, json_extract(r.payload_json, '$.raw.image') AS image "
        "FROM events e JOIN event_source_records r ON r.event_id = e.event_id JOIN event_sources s ON s.source_id = "
        f"r.source_id WHERE e.start_date >= ? AND s.kind IN ({', '.join(repr(k) for k in OFFICIAL_KINDS)}) AND "
        "json_extract(r.payload_json, '$.raw.image') LIKE 'https://%' AND e.event_status NOT IN ('cancelled', "
        "'archived') AND NOT EXISTS (SELECT 1 FROM image_candidates c WHERE c.event_id = e.event_id) LIMIT ?",
        (now.date().isoformat(), limit)).fetchall()
    for r in rows:
        page = r["official_event_url"] or r["source_url"]
        if not page or re.search(r"logo|icon|sprite|favicon|placeholder|\.svg($|\?)", r["image"].lower()):
            continue
        with transaction(conn):
            conn.execute(
                "INSERT INTO image_candidates(image_id, event_id, content_id, url, source_page, origin, license, "
                "license_evidence, attribution, rights_status, suitability, notes, task_id, created_at) VALUES "
                "(?, ?, NULL, ?, ?, 'official_page', NULL, NULL, NULL, 'unknown', ?, '', NULL, ?)",
                (str(uuid.uuid4()), r["event_id"], r["image"], page, PRESS_SUITABILITY[2], iso(now)))
        created += 1
    if created:
        audit.record(conn, actor, "image.harvested", "images", "press", {"created": created}, now)
    return {"created": created}


def decide_images(conn: sqlite3.Connection, *, actor: str, press_images: bool, now: datetime | None = None,
                  limit: int = 300) -> dict[str, Any]:
    """Rights decision for every image candidate nobody has decided on:

    * an open licence documented next to the image (Creative Commons without NC/ND, CC0) → usable with credit;
    * the organiser's or venue's own promotional image for the event (og:image or the event's structured data on
      its official page), when the owner has switched press images on → usable for that event only, credited to
      the publisher, until two months after the event, removed on request through the contact form;
    * anything else → not used.
    """
    now = now or utc_now()
    rights = MediaRights(conn)
    usable = rejected = 0
    rows = conn.execute(
        "SELECT c.*, e.official_event_url, e.start_date, e.end_datetime FROM image_candidates c LEFT JOIN events e ON "
        "e.event_id = c.event_id LEFT JOIN image_rights x ON x.image_id = c.image_id WHERE x.image_id IS NULL "
        "ORDER BY c.created_at LIMIT ?", (limit,)).fetchall()
    for c in rows:
        page_host = _host(c["source_page"])
        credit = f"Foto: {page_host}" if page_host else "Foto: arrangøren"
        decision: dict[str, str]
        cc_url = _cc_url(c["license"] or "") if c["rights_status"] == "licensed" else None
        unsuitable = (c["suitability"] or "").startswith("unsuitable")
        if c["rights_status"] == "restricted" or unsuitable:
            decision = {"status": "rejected", "note": "automatisk: " + (
                "licensen tillader ikke kommerciel brug" if c["rights_status"] == "restricted" else
                "billedet passer ikke til eventet")}
        elif cc_url:
            decision = {"status": "creative_commons", "license": c["license"], "license_url": cc_url,
                        "attribution": credit, "rights_holder": page_host,
                        "evidence": c["license_evidence"] or f"licens angivet ved billedet på {c['source_page']}"}
        elif (press_images and c["origin"] == "official_page" and c["event_id"]
              and c["suitability"] in PRESS_SUITABILITY and page_host
              and page_host == _host(c["official_event_url"] or c["source_page"])):
            end = (c["end_datetime"] or c["start_date"] or now.date().isoformat())[:10]
            valid = (date.fromisoformat(end) + timedelta(days=PRESS_IMAGE_DAYS_AFTER)).isoformat()
            decision = {"status": "licensed", "license": "Pressebillede til omtale af eventet",
                        "attribution": credit, "rights_holder": page_host,
                        "evidence": (f"Arrangørens/stedets eget promoveringsbillede for netop dette event på "
                                     f"{c['source_page']} ({c['suitability']}). Bruges kun til omtale af eventet, med "
                                     "kreditering, og fjernes ved henvendelse via kontaktformularen."),
                        "valid_until": valid, "note": "automatisk godkendt af billedagenten (pressebilleder slået til)"}
        else:
            decision = {"status": "rejected", "note": "automatisk: ingen dokumenteret ret til brug"}
        try:
            status = rights.record(c["image_id"], decision, actor=actor, now=now)
        except RightsError as exc:
            status = rights.record(c["image_id"], {"status": "rejected", "note": f"automatisk: {exc}"}, actor=actor,
                                   now=now)
        if status in ("licensed", "creative_commons"):
            with transaction(conn):
                conn.execute("UPDATE image_candidates SET attribution = ?, license = COALESCE(license, ?) WHERE "
                             "image_id = ?", (decision["attribution"], decision["license"], c["image_id"]))
            usable += 1
        else:
            rejected += 1
    return {"usable": usable, "not_used": rejected}


def open_items(conn: sqlite3.Connection, today: date | None = None) -> dict[str, int]:
    """What would still wait for a person (shown on the orchestration page and checked by the tests)."""
    today = today or utc_now().date()
    return {
        "duplicates": conn.execute("SELECT COUNT(*) FROM duplicate_candidates WHERE status = 'pending'").fetchone()[0],
        "proposals": conn.execute("SELECT COUNT(*) FROM review_items WHERE status = 'pending'").fetchone()[0],
        "held_drafts": conn.execute("SELECT COUNT(*) FROM content_items WHERE status = 'unresolved'").fetchone()[0],
        "undecided_images": conn.execute(
            "SELECT COUNT(*) FROM image_candidates c LEFT JOIN image_rights x ON x.image_id = c.image_id WHERE "
            "x.image_id IS NULL").fetchone()[0],
    }


def summary_json(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)
