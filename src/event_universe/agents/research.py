"""Central research store with provenance, reuse and expiry, plus fact-matching helpers for pages."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Iterable
from urllib.parse import urlsplit

from ..db import iso, transaction, utc_now
from ..normalize import normalize_text

SOURCE_KINDS = ("official", "secondary", "unverified", "inference", "internal")
MONTHS_DA = ["januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september", "oktober",
             "november", "december"]
MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
             "november", "december"]
WEEKDAYS_DA = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]
CANCEL_WORDS = ("aflyst", "aflyses", "cancelled", "canceled", "udsat", "postponed")
SOLD_OUT_WORDS = ("udsolgt", "sold out")
TICKET_WORDS = ("billet", "ticket", "køb")


class ResearchError(ValueError):
    pass


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


class ResearchService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def find(self, subject_key: str, *, now: datetime | None = None, newer_than: str | None = None) -> dict | None:
        """Current, unexpired research for a subject (optionally only if newer than a timestamp)."""
        row = self.conn.execute(
            "SELECT * FROM research WHERE subject_key = ? AND status = 'current' AND review_after > ? "
            "ORDER BY created_at DESC LIMIT 1", (subject_key, iso(now or utc_now()))).fetchone()
        if row is None or (newer_than and row["created_at"] < newer_than):
            return None
        return self._full(row)

    def get(self, research_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM research WHERE research_id = ?", (research_id,)).fetchone()
        if row is None:
            raise ResearchError(f"unknown research {research_id}")
        return self._full(row)

    def by_task(self, task_id: str, subject_key: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM research WHERE task_id = ? AND subject_key = ?",
                                (task_id, subject_key)).fetchone()
        return self._full(row) if row else None

    def _full(self, row: sqlite3.Row) -> dict:
        data = dict(row)
        for key in ("related_event_ids", "questions", "findings", "verified_facts", "unverified_claims"):
            data[key] = json.loads(data.pop(f"{key}_json"))
        data["sources"] = [dict(s) for s in self.conn.execute(
            "SELECT * FROM research_sources WHERE research_id = ? ORDER BY source_ref", (row["research_id"],))]
        return data

    def store(self, *, subject_key: str, subject: str, related_event_ids: Iterable[str], questions: list[str],
              findings: list[dict], verified_facts: dict, unverified_claims: list[dict], confidence: float,
              sources: list[dict], agent_id: str, task_id: str | None, ttl: timedelta,
              now: datetime | None = None) -> str:
        """Store research; a retried task returns its existing research instead of duplicating it."""
        if task_id:
            existing = self.by_task(task_id, subject_key)
            if existing:
                return existing["research_id"]
        if not 0 <= confidence <= 1:
            raise ResearchError("confidence must be between 0 and 1")
        refs = {s["ref"] for s in sources}
        for fact in verified_facts.values():
            if not set(fact.get("sources", [])) <= refs or not fact.get("sources"):
                raise ResearchError("every verified fact needs at least one stored source")
            if not any(s["kind"] == "official" for s in sources if s["ref"] in fact["sources"]):
                raise ResearchError("a verified fact needs an official source")
        now_dt = now or utc_now()
        research_id = str(uuid.uuid4())
        glob = {s["ref"]: f"{research_id}:{s['ref']}" for s in sources}
        verified_facts = {key: {**fact, "sources": [glob[r] for r in fact["sources"]]}
                          for key, fact in verified_facts.items()}
        unverified_claims = [{**claim, "sources": [glob.get(r, r) for r in claim.get("sources", [])]}
                             for claim in unverified_claims]
        with transaction(self.conn):
            self.conn.execute("UPDATE research SET status = 'superseded' WHERE subject_key = ? AND status = 'current'",
                              (subject_key,))
            self.conn.execute(
                "INSERT INTO research(research_id, subject_key, subject, related_event_ids_json, questions_json, "
                "findings_json, verified_facts_json, unverified_claims_json, confidence, agent_id, task_id, "
                "created_at, review_after) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (research_id, subject_key, subject, _json(sorted(set(related_event_ids))), _json(questions),
                 _json(findings), _json(verified_facts), _json(unverified_claims), round(confidence, 3), agent_id,
                 task_id, iso(now_dt), iso(now_dt + ttl)))
            for source in sources:
                if source["kind"] not in SOURCE_KINDS:
                    raise ResearchError(f"unknown source kind {source['kind']!r}")
                self.conn.execute(
                    "INSERT INTO research_sources(source_ref, research_id, url, title, publisher, kind, observed_at, "
                    "content_hash, excerpt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (glob[source["ref"]], research_id, source.get("url"), source.get("title"),
                     source.get("publisher"), source["kind"], source.get("observed_at") or iso(now_dt),
                     source.get("content_hash"), (source.get("excerpt") or "")[:1000]))
        return research_id

    def expire(self, now: datetime | None = None) -> int:
        with transaction(self.conn):
            return self.conn.execute("UPDATE research SET status = 'expired' WHERE status = 'current' "
                                     "AND review_after <= ?", (iso(now or utc_now()),)).rowcount

    def list(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT research_id, subject_key, subject, confidence, agent_id, status, created_at, review_after, "
            "(SELECT COUNT(*) FROM research_sources s WHERE s.research_id = research.research_id) AS sources "
            "FROM research ORDER BY created_at DESC LIMIT ?", (limit,))]


# -- matching helpers ----------------------------------------------------------------------------------

def date_variants(day: date) -> list[str]:
    d, m, y = day.day, day.month, day.year
    return [day.isoformat(), f"{d}.{m}.{y}", f"{d:02d}.{m:02d}.{y}", f"{d:02d}.{m:02d}.{y % 100:02d}",
            f"{d}/{m}/{y}", f"{d:02d}/{m:02d}/{y}", f"{d}. {MONTHS_DA[m - 1]}", f"{d} {MONTHS_DA[m - 1]}",
            f"{d}. {MONTHS_DA[m - 1][:3]}", f"{d} {MONTHS_EN[m - 1]}", f"{MONTHS_EN[m - 1]} {d}",
            f"{d}. {MONTHS_EN[m - 1][:3]}", f"{d:02d}.{m:02d}", f"{d}/{m}"]


def contains_date(text: str, day: date) -> bool:
    lower = text.lower()
    for variant in date_variants(day):
        if re.search(rf"(?<![\d.]){re.escape(variant)}(?![\d])", lower):
            return True
    return False


def contains_time(text: str, hhmm: str) -> bool:
    hour, minute = hhmm.split(":")
    patterns = [rf"(?<!\d){int(hour)}[:.]{minute}(?!\d)", rf"(?<!\d){hour}[:.]{minute}(?!\d)"]
    if minute == "00":
        patterns.append(rf"\bkl\.?\s*{int(hour)}\b")
    return any(re.search(p, text.lower()) for p in patterns)


def title_coverage(title: str, text: str) -> float:
    tokens = [t for t in normalize_text(title).split() if len(t) >= 3]
    if not tokens:
        return 0.0
    haystack = f" {normalize_text(text)} "
    return sum(f" {t} " in haystack for t in tokens) / len(tokens)


def near_title(text: str, title: str, words: tuple[str, ...], *, venue: str | None = None, window: int = 120) -> list[str]:
    """Words like 'aflyst' count only right next to this event's own title phrase. Venue words are ignored, so
    calendar widgets listing other (cancelled) events at the same venue do not trigger."""
    venue_tokens = set(normalize_text(venue or "").split()) | {"i", "pa", "på", "at", "og"}
    core = [t for t in normalize_text(title).split() if t not in venue_tokens]
    if not core:
        return []
    phrase = " ".join(core[:3])
    haystack = normalize_text(text)
    hits = []
    for match in re.finditer(re.escape(phrase), haystack):
        context = haystack[max(0, match.start() - window): match.end() + window]
        hits.extend(w for w in words if normalize_text(w) in context.split() or
                    (" " in w and normalize_text(w) in context))
    return sorted(set(hits))


START_TIME = re.compile(r"\b(koncertstart|showstart|start|starttidspunkt|begynder|forestillingen starter)\s*:?\s*"
                        r"(?:kl\.?\s*)?(\d{1,2})[.:](\d{2})\b", re.IGNORECASE)


def stated_start_time(text: str) -> str | None:
    """A start time the page states explicitly ('Koncertstart: 20.00'); None if absent or ambiguous."""
    times = {f"{int(m.group(2)):02d}:{m.group(3)}" for m in START_TIME.finditer(text)
             if int(m.group(2)) < 24 and int(m.group(3)) < 60}
    return times.pop() if len(times) == 1 else None


TICKET_VENDORS = ("ticketmaster", "billetlugen", "billetto", "eventim", "ticketco", "tix.dk", "unitedtickets",
                  "ticmate", "dice.fm", "ticketportal")


def ticket_links(links: list[tuple[str, str]], title: str | None = None) -> list[str]:
    """Event-specific ticket links only: login walls, generic landing pages and general ticket-info pages are not
    ticket information. A link counts when it is on a ticketing vendor or its path names the event."""
    tokens = [t for t in normalize_text(title or "").split() if len(t) >= 4]
    found = []
    for text, href in links:
        label = f"{text} {href}".lower()
        parts = urlsplit(href)
        segments = [s for s in parts.path.split("/") if s]
        generic = len(segments) <= 1 and not parts.query or any(s in ("startpage", "frontpage") for s in segments)
        gated = any(w in href.lower() for w in ("login", "sign-in", "signin", "redirectto", "/account"))
        path = normalize_text(parts.path.replace("-", " ").replace("/", " "))
        specific = any(v in (parts.hostname or "") for v in TICKET_VENDORS) or (tokens and any(
            t in path.split() for t in tokens)) or not title
        if (href.startswith("https://") and any(w in label for w in TICKET_WORDS) and not generic and not gated
                and specific and href not in found):
            found.append(href)
    return found[:3]


def json_ld_events(items: list[dict]) -> list[dict]:
    events = []
    for item in items:
        kind = item.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if any(isinstance(k, str) and k.endswith("Event") for k in kinds):
            location = item.get("location")
            if isinstance(location, list):
                location = location[0] if location else None
            events.append({"name": item.get("name"), "startDate": item.get("startDate"),
                           "endDate": item.get("endDate"), "eventStatus": str(item.get("eventStatus") or ""),
                           "location": location.get("name") if isinstance(location, dict) else location,
                           "image": item.get("image") if isinstance(item.get("image"), str) else None})
    return events
