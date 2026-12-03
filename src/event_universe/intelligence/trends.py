"""Trend Intelligence findings: documented editorial opportunities, globally, per region (site group) and per site.

A finding is a counted pattern in the event database, never a guess: every kind has a minimum number of
observations (at least two; the database refuses fewer), lists the events behind it with their sources, and states
its period and geography. Words like "trend" are only used for what is counted; no popularity is assumed."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date, datetime, timedelta

from .. import audit
from ..db import iso, transaction, utc_now
from ..normalize import normalize_text

MUSIC = ("music", "koncert", "concert", "rock", "jazz", "pop", "hiphop", "elektronisk", "singer/songwriter",
         "klassisk", "metal", "folk")
SPORT = ("sport", "fodbold", "håndbold", "basketball", "superliga", "boldklub", " fc", "kamp")
FAMILY = ("familie", "børn", "barn", "familieforestilling", "kids", "juniorforestilling")
FESTIVAL = ("festival",)
FREE = ("gratis", "fri entré", "fri entre")
KINDS = {
    "concert_weekend": {"min": 4, "label": "Mange koncerter samme weekend", "audience": "musikinteresserede",
                        "format": "concert_guide"},
    "festival_period": {"min": 2, "label": "Festivalperiode", "audience": "festivalgæster", "format": "festival_guide"},
    "sport_events": {"min": 2, "label": "Sportsbegivenheder", "audience": "sportsinteresserede",
                     "format": "sports_overview"},
    "family_events": {"min": 2, "label": "Aktiviteter for børnefamilier", "audience": "børnefamilier",
                      "format": "family_guide"},
    "free_events": {"min": 2, "label": "Gratis oplevelser", "audience": "alle med et stramt budget",
                    "format": "free_guide"},
    "uncommon_category": {"min": 2, "label": "Anderledes oplevelser", "audience": "nysgerrige",
                          "format": "thematic_guide"},
    "new_venue": {"min": 2, "label": "Nyt spillested med program", "audience": "lokale", "format": "venue_portrait"},
    "approaching": {"min": 3, "label": "Events der nærmer sig", "audience": "dem der planlægger i sidste øjeblik",
                    "format": "weekend_guide"},
}


def _text(e: dict) -> str:
    return f" {normalize_text(e['title'])} {normalize_text(e.get('category') or '')} "


def _has(e: dict, words: tuple[str, ...]) -> bool:
    text = _text(e)
    return any(f" {normalize_text(w)}" in text for w in words)


def _events(conn: sqlite3.Connection, today: date, window_days: int, site_ids: list[str] | None) -> list[dict]:
    sql = ("SELECT DISTINCT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.category, e.start_date, "
           "e.venue_id, e.venue_name, e.city, e.price_text, e.price_min, e.official_event_url, e.event_status FROM events e "
           "JOIN event_site_links l ON l.event_id = e.event_id AND l.active = 1 JOIN sites s ON s.site_id = l.site_id "
           "AND s.active = 1 WHERE e.start_date BETWEEN ? AND ? AND e.event_status NOT IN ('cancelled', 'archived')")
    params: list = [today.isoformat(), (today + timedelta(days=window_days)).isoformat()]
    if site_ids is not None:
        sql += f" AND l.site_id IN ({','.join('?' * len(site_ids))})"
        params += site_ids
    rows = [dict(r) for r in conn.execute(sql + " ORDER BY e.start_date, e.event_id", params)]
    for r in rows:
        src = conn.execute("SELECT source_url FROM event_source_records WHERE event_id = ? AND source_url IS NOT NULL "
                           "ORDER BY last_seen_at DESC LIMIT 1", (r["event_id"],)).fetchone()
        r["source"] = r["official_event_url"] or (src[0] if src else f"event:{r['event_id']}")
    return rows


def detect(conn: sqlite3.Connection, today: date, *, window_days: int = 45,
           site_ids: list[str] | None = None) -> list[dict]:
    """Candidate findings for one scope (all active sites when site_ids is None)."""
    events = _events(conn, today, window_days, site_ids)
    found: list[dict] = []

    def add(kind: str, members: list[dict], start: date, end: date, why: str, extra: str = "", label: str = "") -> None:
        unique = list({m["event_id"]: m for m in members}.values())
        if len(unique) < max(2, KINDS[kind]["min"]):
            return
        found.append({"kind": kind, "events": unique, "start": start, "end": end, "why": why, "extra": extra,
                      "label": label})

    for offset in range(0, window_days, 7):
        friday = today + timedelta(days=(4 - today.weekday()) % 7 + offset)
        weekend = [e for e in events if friday.isoformat() <= e["start_date"] <= (friday + timedelta(days=2)).isoformat()]
        music = [e for e in weekend if _has(e, MUSIC)]
        add("concert_weekend", music, friday, friday + timedelta(days=2),
            f"{len(music)} koncerter mellem fredag og søndag")
    festival = [e for e in events if _has(e, FESTIVAL)]
    if festival:
        add("festival_period", festival, date.fromisoformat(festival[0]["start_date"]),
            date.fromisoformat(festival[-1]["start_date"]), f"{len(festival)} festivalarrangementer i perioden")
    sport = [e for e in events if _has(e, SPORT)]
    if sport:
        add("sport_events", sport, date.fromisoformat(sport[0]["start_date"]),
            date.fromisoformat(sport[-1]["start_date"]), f"{len(sport)} sportsbegivenheder")
    family = [e for e in events if _has(e, FAMILY)]
    if family:
        add("family_events", family, date.fromisoformat(family[0]["start_date"]),
            date.fromisoformat(family[-1]["start_date"]), f"{len(family)} arrangementer for børn og familier")
    free = [e for e in events if e["price_min"] == 0 or any(w in normalize_text(e["price_text"] or "") for w in FREE)]
    if free:
        add("free_events", free, date.fromisoformat(free[0]["start_date"]), date.fromisoformat(free[-1]["start_date"]),
            f"{len(free)} arrangementer med gratis adgang ifølge kilden")
    categories: dict[str, list[dict]] = {}
    for e in events:
        if e["category"]:
            categories.setdefault(normalize_text(e["category"]), []).append(e)
    total = len(events)
    for name, members in sorted(categories.items()):
        if total >= 10 and len(members) / total <= 0.1 and not any(_has(m, MUSIC + SPORT) for m in members[:1]):
            add("uncommon_category", members, date.fromisoformat(members[0]["start_date"]),
                date.fromisoformat(members[-1]["start_date"]),
                f"{len(members)} arrangementer i kategorien '{members[0]['category']}' ({len(members)} af {total})",
                extra=name, label=members[0]["category"])
    since = (today - timedelta(days=60)).isoformat()
    first = conn.execute("SELECT MIN(created_at) FROM events").fetchone()[0]
    # "New" means new to an established register: venues registered in the first 30 days are just the initial import.
    established = (date.fromisoformat(first[:10]) + timedelta(days=30)).isoformat() if first else today.isoformat()
    for venue in conn.execute("SELECT venue_id, name FROM venues WHERE created_at >= ? AND created_at >= ?",
                              (since, established)):
        members = [e for e in events if e["venue_id"] == venue["venue_id"]]
        if members:
            add("new_venue", members, date.fromisoformat(members[0]["start_date"]),
                date.fromisoformat(members[-1]["start_date"]),
                f"{venue['name']} er registreret inden for 60 dage og har {len(members)} kommende arrangementer",
                extra=venue["venue_id"], label=venue["name"])
    soon = [e for e in events if e["start_date"] <= (today + timedelta(days=3)).isoformat()]
    add("approaching", soon, today, today + timedelta(days=3), f"{len(soon)} arrangementer inden for tre dage")
    return found


ANGLES = {
    "concert_weekend": "Weekendens koncerter samlet ét sted, sorteret efter dag og sted",
    "festival_period": "Overblik over festivalperioden: hvad, hvor og hvornår",
    "sport_events": "Sportskalenderen for perioden med tider og steder",
    "family_events": "Hvad børnefamilier kan opleve i perioden",
    "free_events": "Oplevelser uden entré, som kilderne angiver",
    "uncommon_category": "Oplevelser ud over det sædvanlige program",
    "new_venue": "Et nyt sted på kortet og hvad der står på programmet",
    "approaching": "Det sker de næste dage – til dem der planlægger i sidste øjeblik",
}


class Trends:
    def __init__(self, conn: sqlite3.Connection, *, clock=utc_now):
        self.conn, self.clock = conn, clock

    def scopes(self) -> list[tuple[str, str, str, list[str] | None]]:
        """(scope, scope_ref, region label, site ids) for global, every site group and every active site."""
        out: list[tuple[str, str, str, list[str] | None]] = [("global", "", "Alle sites", None)]
        for g in self.conn.execute("SELECT group_id, name FROM site_groups ORDER BY group_id"):
            members = [r[0] for r in self.conn.execute("SELECT m.site_id FROM site_group_members m JOIN sites s ON "
                                                       "s.site_id = m.site_id AND s.active = 1 WHERE m.group_id = ?",
                                                       (g["group_id"],))]
            if members:
                out.append(("region", g["group_id"], g["name"], members))
        for s in self.conn.execute("SELECT site_id, name, domain, city FROM sites WHERE active = 1 ORDER BY domain"):
            out.append(("site", s["site_id"], s["city"] or s["name"] or s["domain"], [s["site_id"]]))
        return out

    def scan(self, *, today: date | None = None, window_days: int = 45, actor: str = "trend-intelligence") -> dict:
        now = self.clock()
        today = today or now.astimezone().date()
        seen: set[str] = set()
        created = updated = 0
        for scope, ref, region, sites in self.scopes():
            for f in detect(self.conn, today, window_days=window_days, site_ids=sites):
                key = f"{f['kind']}:{scope}:{ref}:{f['start'].isoformat()}:{f['extra']}"
                seen.add(key)
                was_new = self._upsert(key, f, scope, ref, region, today, now, actor)
                created += was_new
                updated += not was_new
        expired = 0
        with transaction(self.conn):
            for row in self.conn.execute("SELECT finding_id, finding_key, period_end FROM trend_findings WHERE "
                                         "status = 'active'").fetchall():
                if row["period_end"] < today.isoformat() or row["finding_key"] not in seen:
                    self.conn.execute("UPDATE trend_findings SET status = 'expired', updated_at = ? WHERE finding_id = ?",
                                      (iso(now), row["finding_id"]))
                    expired += 1
        return {"created": created, "updated": updated, "expired": expired}

    def _upsert(self, key: str, f: dict, scope: str, ref: str, region: str, today: date, now: datetime,
                actor: str) -> bool:
        meta = KINDS[f["kind"]]
        events = f["events"]
        days = (f["start"] - today).days
        timeliness = 0.5 if days <= 14 else 0.3 if days <= 30 else 0.1
        priority = round(min(1.0, min(1.0, len(events) / 8) * 0.5 + timeliness), 2)
        official = sum(1 for e in events if e["official_event_url"])
        evidence = [{"event_id": e["event_id"], "title": e["title"], "date": e["start_date"], "venue": e["venue_name"],
                     "category": e["category"], "source": e["source"]} for e in events]
        values = (meta["label"] + (f": {f['label']}" if f.get("label") else "") + (f" – {region}" if scope != "global" else ""),
                  f["why"],
                  f"{len(events)} arrangementer i perioden; {official} med officiel eventside", region,
                  f["start"].isoformat(), f["end"].isoformat(), json.dumps([e["event_id"] for e in events]),
                  json.dumps(sorted({e["source"] for e in events})), json.dumps(evidence, ensure_ascii=False),
                  len(events), priority, ANGLES[f["kind"]])
        row = self.conn.execute("SELECT finding_id, status FROM trend_findings WHERE finding_key = ?", (key,)).fetchone()
        with transaction(self.conn):
            if row:
                self.conn.execute(
                    "UPDATE trend_findings SET title = ?, description = ?, relevance = ?, region = ?, period_start = ?, "
                    "period_end = ?, event_ids_json = ?, source_refs_json = ?, evidence_json = ?, observations = ?, "
                    "priority = ?, angle = ?, status = CASE WHEN status IN ('used', 'dismissed') THEN status ELSE "
                    "'active' END, updated_at = ? WHERE finding_id = ?", (*values, iso(now), row["finding_id"]))
                return False
            finding_id = str(uuid.uuid4())
            self.conn.execute(
                "INSERT INTO trend_findings(finding_id, finding_key, kind, scope, scope_ref, title, description, "
                "relevance, region, period_start, period_end, event_ids_json, source_refs_json, evidence_json, "
                "observations, priority, angle, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?, ?, ?, ?, ?, 'active', ?, ?)", (finding_id, key, f["kind"], scope, ref, *values, iso(now), iso(now)))
            audit.record(self.conn, actor, "trend.finding", "trend", finding_id,
                         {"kind": f["kind"], "scope": scope, "observations": len(events)}, now)
        return True

    def list(self, *, status: str = "active", scope: str = "") -> list[dict]:
        sql, params = "SELECT * FROM trend_findings WHERE status = ?", [status]
        if scope:
            sql += " AND scope = ?"
            params.append(scope)
        return [_load(r) for r in self.conn.execute(sql + " ORDER BY priority DESC, period_start", params)]

    def get(self, finding_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM trend_findings WHERE finding_id = ?", (finding_id,)).fetchone()
        if row is None:
            raise ValueError("unknown finding")
        return _load(row)


def _load(row: sqlite3.Row) -> dict:
    data = dict(row)
    for key in ("event_ids", "source_refs", "evidence"):
        data[key] = json.loads(data.pop(f"{key}_json"))
    return data
