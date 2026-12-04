"""Editorial planning: briefs (artikelidéer) with angle, audience, geography, events, sources, timeliness, value,
priority and suggested sites, guarded against content factories.

Every brief passes similarity, duplicate, earlier-coverage, geographic-overlap and editorial-value checks. A
duplicate is merged into the existing central article (which can serve several sites); a near duplicate for the same
sites is rejected; a brief with too little reader value is rejected. Nothing here writes articles or publishes."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import date, timedelta

from .. import audit
from ..db import iso, transaction, utc_now
from ..normalize import normalize_text

# format: (label, content_type, opportunity recommendation)
FORMATS = {
    "weekend_guide": ("Weekendguide", "weekend_guide", "weekend_guide"),
    "weekly_roundup": ("Ugens arrangementer", "weekly_roundup", "weekly_roundup"),
    "month_guide": ("Månedens events", "thematic_guide", "thematic_guide"),
    "concert_guide": ("Koncertguide", "thematic_guide", "thematic_guide"),
    "festival_guide": ("Festivalguide", "thematic_guide", "thematic_guide"),
    "family_guide": ("Familieguide", "thematic_guide", "thematic_guide"),
    "free_guide": ("Gratis oplevelser", "thematic_guide", "thematic_guide"),
    "sports_overview": ("Sportsoversigt", "thematic_guide", "thematic_guide"),
    "local_recommendations": ("Lokale anbefalinger", "thematic_guide", "thematic_guide"),
    "thematic_guide": ("Tematisk guide", "thematic_guide", "thematic_guide"),
    "news_article": ("Nyhedsartikel", "local_news", "local_news"),
    "event_portrait": ("Eventportræt", "event_article", "individual_article"),
    "artist_portrait": ("Kunstnerportræt", "artist_feature", "artist_feature"),
    "venue_portrait": ("Venueportræt", "venue_feature", "venue_feature"),
    "trend_article": ("Trendartikel", "trend_article", "trend_article"),
}
FROM_RECOMMENDATION = {"individual_article": "event_portrait", "weekend_guide": "weekend_guide",
                       "weekly_roundup": "weekly_roundup", "artist_feature": "artist_portrait",
                       "venue_feature": "venue_portrait", "thematic_guide": "thematic_guide",
                       "trend_article": "trend_article", "local_news": "news_article"}
AUDIENCE = {"family_guide": "børnefamilier", "free_guide": "alle med et stramt budget",
            "sports_overview": "sportsinteresserede", "concert_guide": "musikinteresserede",
            "festival_guide": "festivalgæster", "venue_portrait": "lokale og besøgende",
            "event_portrait": "dem der overvejer at tage afsted"}
SINGLE = ("event_portrait", "news_article", "artist_portrait")
MIN_VALUE = 0.35
DUPLICATE_EVENTS = 0.6
NEAR_EVENTS = 0.4
DUPLICATE_TITLE = 0.8
NEAR_TITLE = 0.6
LOOKBACK_DAYS = 90
SITE_SHARE = 0.6


class PlanningError(ValueError):
    pass


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _tokens(text: str) -> set[str]:
    return {t for t in normalize_text(re.sub(r"\d", " ", text or "")).split() if len(t) > 2}


def suggested_sites(conn: sqlite3.Connection, event_ids: list[str]) -> list[dict]:
    """Active sites that show at least 60 % of the brief's events (one central article for all of them)."""
    if not event_ids:
        return []
    out = []
    for s in conn.execute("SELECT site_id, domain, name, city FROM sites WHERE active = 1 ORDER BY domain"):
        linked = conn.execute("SELECT COUNT(*) FROM event_site_links WHERE site_id = ? AND active = 1 AND event_id IN "
                              "(SELECT value FROM json_each(?))", (s["site_id"], json.dumps(event_ids))).fetchone()[0]
        if linked / len(event_ids) >= SITE_SHARE:
            out.append({"site_id": s["site_id"], "domain": s["domain"], "name": s["name"], "city": s["city"],
                        "share": round(linked / len(event_ids), 2)})
    return out


def similarity(conn: sqlite3.Connection, event_ids: list[str], title: str, sites: list[str], *, today: date,
               exclude_brief: str | None = None, exclude_content: str | None = None) -> dict:
    """Compare a planned piece with recent articles and briefs: shared events, title overlap and site overlap."""
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    mine_events, mine_title, mine_sites = set(event_ids), _tokens(title), set(sites)
    matches = []
    for r in conn.execute(
            "SELECT i.content_id, i.status, r.headline, r.event_ids_json FROM content_items i JOIN content_revisions r "
            "ON r.content_id = i.content_id AND r.revision = i.current_revision WHERE i.status != 'rejected' AND "
            "i.updated_at >= ?", (since,)):
        if r["content_id"] == exclude_content:
            continue
        other = json.loads(r["event_ids_json"])
        matches.append({"kind": "content", "id": r["content_id"], "title": r["headline"], "status": r["status"],
                        "size": len(other),
                        "events": _jaccard(mine_events, set(other)), "title_overlap": _jaccard(mine_title,
                                                                                               _tokens(r["headline"])),
                        "sites": {s["site_id"] for s in suggested_sites(conn, other)}})
    for r in conn.execute("SELECT brief_id, title_idea, status, event_ids_json, suggested_sites_json, content_id FROM "
                          "editorial_briefs WHERE status IN ('approved', 'in_production', 'produced') AND "
                          "updated_at >= ?", (since,)):
        if r["brief_id"] == exclude_brief or (r["content_id"] and any(m["id"] == r["content_id"] for m in matches)):
            continue
        others = json.loads(r["event_ids_json"])
        matches.append({"kind": "brief", "id": r["brief_id"], "title": r["title_idea"], "status": r["status"],
                        "size": len(others), "events": _jaccard(mine_events, set(others)),
                        "title_overlap": _jaccard(mine_title, _tokens(r["title_idea"])),
                        "sites": {s["site_id"] for s in json.loads(r["suggested_sites_json"])}})
    for m in matches:
        m["site_overlap"] = bool(m["sites"] & mine_sites) or not (m["sites"] or mine_sites)
        m["sites"] = sorted(m["sites"])
        duplicate = m["events"] >= DUPLICATE_EVENTS or (m["title_overlap"] >= DUPLICATE_TITLE and m["events"] >= 0.3)
        # Template titles repeat legitimately (every weekend has a guide): a title alone never makes a duplicate.
        near = m["events"] >= NEAR_EVENTS or (m["title_overlap"] >= NEAR_TITLE and m["events"] >= 0.2)
        if (len(mine_events) == 1) != (m.pop("size") == 1) and m["events"] < 1:
            # A guide and a portrait of one of its events serve different readers; only identical sets collide.
            duplicate = near = False
        m["verdict"] = "duplicate" if duplicate else "near_duplicate" if near else "different"
        m["events"], m["title_overlap"] = round(m["events"], 2), round(m["title_overlap"], 2)
    ranked = sorted(matches, key=lambda m: (-{"duplicate": 2, "near_duplicate": 1, "different": 0}[m["verdict"]],
                                            -m["events"], -m["title_overlap"]))
    best = ranked[0] if ranked and ranked[0]["verdict"] != "different" else None
    verdict = "unique" if best is None else best["verdict"]
    if verdict == "near_duplicate" and not best["site_overlap"]:
        verdict = "unique_for_other_sites"
    return {"verdict": verdict, "best": best, "matches": [m for m in ranked if m["verdict"] != "different"][:5]}


def editorial_value(conn: sqlite3.Connection, fmt: str, event_ids: list[str],
                    today: date) -> tuple[float, list[str], str, int | None]:
    """Reader value from documented inputs: verified facts, timeliness, events not covered yet and enough substance."""
    rows = [dict(r) for r in conn.execute(
        "SELECT event_id, start_date, event_status FROM events WHERE event_id IN (SELECT value FROM json_each(?))",
        (json.dumps(event_ids),))]
    upcoming = [r for r in rows if r["start_date"] >= today.isoformat() and r["event_status"] != "cancelled"]
    if not upcoming:
        return 0.0, ["ingen kommende arrangementer"], "ingen", None
    verified = 0
    for r in upcoming:
        research = conn.execute("SELECT findings_json FROM research WHERE subject_key = ? AND status = 'current' "
                                "ORDER BY created_at DESC LIMIT 1", (f"event:{r['event_id']}",)).fetchone()
        if research and json.loads(research[0])[0].get("verification") in ("verified", "partially_verified"):
            verified += 1
    covered = conn.execute(
        "SELECT COUNT(DISTINCT value) FROM content_items i JOIN content_revisions r ON r.content_id = i.content_id AND "
        "r.revision = i.current_revision, json_each(r.event_ids_json) WHERE i.status = 'approved' AND value IN "
        "(SELECT value FROM json_each(?))", (json.dumps([r["event_id"] for r in upcoming]),)).fetchone()[0]
    first = min(date.fromisoformat(r["start_date"]) for r in upcoming)
    days = (first - today).days
    timeliness = 1.0 if 2 <= days <= 21 else 0.6 if days <= 45 else 0.3
    if days < 2:
        timeliness = 0.5
    size = 1.0 if fmt in SINGLE else min(1.0, len(upcoming) / 4)
    share = verified / len(upcoming)
    uncovered = 1 - covered / len(upcoming)
    value = round(0.3 * share + 0.25 * timeliness + 0.25 * uncovered + 0.2 * size, 2)
    reasons = [f"{verified} af {len(upcoming)} arrangementer har verificeret research",
               f"første arrangement om {days} dage", f"{len(upcoming) - covered} arrangementer er ikke dækket af en "
               f"godkendt artikel", f"{len(upcoming)} kommende arrangementer i formatet {FORMATS[fmt][0].lower()}"]
    when = "i dag" if days == 0 else f"om {days} dage"
    return value, reasons, f"første arrangement {when} ({first.isoformat()})", days


class Planner:
    def __init__(self, conn: sqlite3.Connection, *, clock=utc_now):
        self.conn, self.clock = conn, clock

    def today(self) -> date:
        return self.clock().astimezone().date()

    def _sources(self, event_ids: list[str]) -> list[str]:
        refs = []
        for r in self.conn.execute("SELECT event_id, official_event_url FROM events WHERE event_id IN (SELECT value "
                                   "FROM json_each(?))", (json.dumps(event_ids),)):
            refs.append(r["official_event_url"] or f"event:{r['event_id']}")
        return sorted(set(refs))

    def propose(self, *, key: str, fmt: str, title: str, angle: str, event_ids: list[str], actor: str,
                audience: str | None = None, opportunity_id: str | None = None, finding_id: str | None = None,
                region: str = "") -> dict:
        """Create (or refresh) a brief and run every guard. Returns the stored brief."""
        if fmt not in FORMATS:
            raise PlanningError(f"unknown format {fmt!r}")
        if not event_ids:
            raise PlanningError("a brief needs at least one event")
        today, now = self.today(), self.clock()
        existing = self.conn.execute("SELECT * FROM editorial_briefs WHERE brief_key = ?", (key,)).fetchone()
        if existing and existing["status"] not in ("proposed",):
            return self.get(existing["brief_id"])
        sites = suggested_sites(self.conn, event_ids)
        value, reasons, timeliness, days = editorial_value(self.conn, fmt, event_ids, today)
        sim = similarity(self.conn, event_ids, title, [s["site_id"] for s in sites], today=today,
                         exclude_brief=existing["brief_id"] if existing else None)
        status, reason, merged = "approved", "alle planlægningskontroller bestået", None
        if sim["verdict"] == "duplicate":
            status, merged = "merged", sim["best"]["id"]
            reason = (f"dublet: {sim['best']['events']:.0%} fælles arrangementer med {sim['best']['kind']} "
                      f"'{sim['best']['title']}' – den centrale artikel genbruges for alle relevante sites")
        elif sim["verdict"] == "near_duplicate":
            status = "rejected"
            reason = (f"næsten identisk med '{sim['best']['title']}' for de samme sites "
                      f"({sim['best']['events']:.0%} fælles arrangementer, {sim['best']['title_overlap']:.0%} "
                      "titeloverlap)")
        elif value < MIN_VALUE:
            status, reason = "rejected", f"for lav redaktionel værdi ({value:.2f} < {MIN_VALUE}): " + "; ".join(reasons)
        elif not any(s["share"] >= 1.0 for s in sites):
            # Eligibility requires every event inside a site; a piece no site can show is not worth producing.
            status, reason = "rejected", ("ingen site viser alle arrangementerne; planlæg i stedet pr. region "
                                          f"({', '.join(s['domain'] for s in sites) or 'ingen sites'} viser kun en del)")
        priority = round(min(1.0, value * 0.7 + (0.3 if days is not None and days <= 14 else 0.1)), 2)
        geography = {"region": region, "sites": [s["domain"] for s in sites],
                     "cities": sorted({s["city"] for s in sites if s["city"]})}
        values = (fmt, FORMATS[fmt][1], opportunity_id, finding_id, title[:200], angle[:500],
                  audience or AUDIENCE.get(fmt, "lokale læsere"), json.dumps(geography, ensure_ascii=False),
                  json.dumps(event_ids), json.dumps(self._sources(event_ids)), timeliness, value,
                  json.dumps(reasons, ensure_ascii=False), priority, json.dumps(sites, ensure_ascii=False),
                  json.dumps(sim, ensure_ascii=False, default=str), status, reason, merged)
        with transaction(self.conn):
            if existing:
                brief_id = existing["brief_id"]
                self.conn.execute(
                    "UPDATE editorial_briefs SET format = ?, content_type = ?, opportunity_id = ?, finding_id = ?, "
                    "title_idea = ?, angle = ?, audience = ?, geography_json = ?, event_ids_json = ?, "
                    "source_refs_json = ?, timeliness = ?, editorial_value = ?, value_reasons_json = ?, priority = ?, "
                    "suggested_sites_json = ?, similarity_json = ?, status = ?, decision_reason = ?, merged_into = ?, "
                    "updated_at = ? WHERE brief_id = ?", (*values, iso(now), brief_id))
            else:
                brief_id = str(uuid.uuid4())
                self.conn.execute(
                    "INSERT INTO editorial_briefs(brief_id, brief_key, format, content_type, opportunity_id, finding_id, "
                    "title_idea, angle, audience, geography_json, event_ids_json, source_refs_json, timeliness, "
                    "editorial_value, value_reasons_json, priority, suggested_sites_json, similarity_json, status, "
                    "decision_reason, merged_into, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, "
                    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (brief_id, key, *values, actor, iso(now), iso(now)))
            audit.record(self.conn, actor, f"brief.{status}", "brief", brief_id,
                         {"format": fmt, "value": value, "similarity": sim["verdict"], "reason": reason}, now)
        return self.get(brief_id)

    def for_opportunity(self, opportunity_id: str, *, actor: str = "planning") -> dict:
        row = self.conn.execute("SELECT * FROM opportunities WHERE opportunity_id = ?", (opportunity_id,)).fetchone()
        if row is None:
            raise PlanningError("unknown opportunity")
        existing = self.conn.execute("SELECT brief_id FROM editorial_briefs WHERE opportunity_id = ?",
                                     (opportunity_id,)).fetchone()
        if existing:
            return self.get(existing["brief_id"])
        fmt = FROM_RECOMMENDATION.get(row["recommendation"], "thematic_guide")
        events = json.loads(row["event_ids_json"])
        return self.propose(key=f"opportunity:{opportunity_id}", fmt=fmt, title=row["title"],
                            angle=row["reasoning"].split("\n")[0][:300], event_ids=events, actor=actor,
                            opportunity_id=opportunity_id)

    def from_findings(self, *, actor: str = "planning", limit: int = 20) -> dict:
        counts = {"briefs": 0, "approved": 0, "merged": 0, "rejected": 0, "withdrawn": 0}
        for row in self.conn.execute("SELECT b.brief_id FROM editorial_briefs b JOIN trend_findings f ON f.finding_id = "
                                     "b.finding_id WHERE b.status IN ('proposed', 'approved') AND f.status = 'expired'"
                                     ).fetchall():
            self._set(row[0], "rejected", "trendfundet er ikke længere dokumenteret i eventdata", actor)
            counts["withdrawn"] += 1
        for f in self.conn.execute("SELECT * FROM trend_findings WHERE status = 'active' ORDER BY priority DESC LIMIT ?",
                                   (limit,)).fetchall():
            from .trends import KINDS
            fmt = KINDS[f["kind"]]["format"]
            events = json.loads(f["event_ids_json"])
            label = FORMATS[fmt][0]
            title = f["title"] if normalize_text(label) in normalize_text(f["title"]) else f"{label}: {f['title']}"
            brief = self.propose(key=f"finding:{f['finding_id']}", fmt=fmt, title=title, angle=f["angle"],
                                 event_ids=events, actor=actor, audience=KINDS[f["kind"]]["audience"],
                                 finding_id=f["finding_id"], region=f["region"])
            counts["briefs"] += 1
            counts[brief["status"]] = counts.get(brief["status"], 0) + 1
        return counts

    def gate_opportunity(self, opportunity_id: str, *, actor: str = "planning") -> tuple[bool, dict]:
        """Called before production starts for a selected opportunity: only approved briefs go to production."""
        brief = self.for_opportunity(opportunity_id, actor=actor)
        best = (brief["similarity"] or {}).get("best") or {}
        if brief["status"] == "merged" and best.get("kind") == "brief" and best.get("status") == "approved":
            # An uncommissioned plan yields to the story the editorial director selected now.
            self._set(best["id"], "merged", f"samme arrangementer som den valgte historie '{brief['title_idea']}'",
                      actor)
            self.conn.execute("UPDATE editorial_briefs SET merged_into = ? WHERE brief_id = ?",
                              (brief["brief_id"], best["id"]))
            self._set(brief["brief_id"], "approved", "erstatter en ikke-bestilt plan med de samme arrangementer", actor)
            brief = self.get(brief["brief_id"])
        if brief["status"] in ("approved", "in_production", "produced"):
            self._set(brief["brief_id"], "in_production", brief["decision_reason"], actor)
            return True, self.get(brief["brief_id"])
        now = self.clock()
        with transaction(self.conn):
            self.conn.execute("UPDATE opportunities SET status = 'superseded', reasoning = reasoning || ?, updated_at = ? "
                              "WHERE opportunity_id = ? AND status = 'selected'",
                              (f"\nPlanning: {brief['status']} - {brief['decision_reason']}", iso(now), opportunity_id))
        return False, brief

    def commission(self, brief_id: str, *, actor: str, orchestrator=None) -> dict:
        """Turn an approved brief into a selected opportunity and start the production workflow (idempotent)."""
        brief = self.get(brief_id)
        if brief["status"] in ("in_production", "produced"):
            return brief
        if brief["status"] not in ("approved",):
            raise PlanningError(f"only approved briefs can be commissioned (status {brief['status']})")
        sim = similarity(self.conn, brief["event_ids"], brief["title_idea"],
                         [s["site_id"] for s in brief["suggested_sites"]], today=self.today(), exclude_brief=brief_id)
        if sim["verdict"] in ("duplicate", "near_duplicate"):
            # Something equivalent went into production after this brief was planned.
            status = "merged" if sim["verdict"] == "duplicate" else "rejected"
            self._set(brief_id, status, f"ved bestilling: {sim['verdict']} af '{sim['best']['title']}'", actor)
            self.conn.execute("UPDATE editorial_briefs SET similarity_json = ?, merged_into = ? WHERE brief_id = ?",
                              (json.dumps(sim, ensure_ascii=False, default=str),
                               sim["best"]["id"] if status == "merged" else None, brief_id))
            return self.get(brief_id)
        now = self.clock()
        opportunity_id = brief["opportunity_id"]
        if opportunity_id is None:
            opportunity_id = str(uuid.uuid4())
            with transaction(self.conn):
                self.conn.execute(
                    "INSERT INTO opportunities(opportunity_id, opportunity_key, recommendation, title, event_ids_json, "
                    "score, dimensions_json, reasoning, status, agent_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, "
                    "?, ?, ?, 'selected', ?, ?, ?)",
                    (opportunity_id, f"brief:{brief_id}", FORMATS[brief["format"]][2], brief["title_idea"],
                     json.dumps(sorted(brief["event_ids"])), brief["priority"],
                     json.dumps({"editorial_value": {"score": brief["editorial_value"], "weight": 1.0,
                                                     "reason": "; ".join(brief["value_reasons"])}}),
                     f"Commissioned from brief {brief_id}: {brief['angle']}", "editorial-director", iso(now), iso(now)))
                self.conn.execute("UPDATE editorial_briefs SET opportunity_id = ? WHERE brief_id = ?",
                                  (opportunity_id, brief_id))
        self._set(brief_id, "in_production", f"bestilt af {actor}", actor)
        if brief["finding_id"]:
            self.conn.execute("UPDATE trend_findings SET status = 'used', updated_at = ? WHERE finding_id = ?",
                              (iso(now), brief["finding_id"]))
        if orchestrator is not None:
            orchestrator.start_workflow("content_production", "opportunity", opportunity_id, subject_hash="1",
                                        trigger=f"brief:{brief_id}", now=now)
        return self.get(brief_id)

    def reject(self, brief_id: str, *, actor: str, reason: str) -> dict:
        if not reason.strip():
            raise PlanningError("a reason is required")
        brief = self.get(brief_id)
        if brief["status"] not in ("proposed", "approved"):
            raise PlanningError(f"brief is {brief['status']}")
        self._set(brief_id, "rejected", reason.strip(), actor)
        return self.get(brief_id)

    def mark_produced(self, content_id: str, *, actor: str = "planning") -> None:
        row = self.conn.execute("SELECT b.brief_id FROM editorial_briefs b JOIN content_items i ON i.opportunity_id = "
                                "b.opportunity_id WHERE i.content_id = ? AND i.status = 'approved'",
                                (content_id,)).fetchone()
        if row:
            self.conn.execute("UPDATE editorial_briefs SET content_id = ? WHERE brief_id = ?", (content_id, row[0]))
            self._set(row[0], "produced", "artiklen er godkendt centralt", actor)

    def link_content(self, opportunity_id: str, content_id: str) -> None:
        self.conn.execute("UPDATE editorial_briefs SET content_id = ? WHERE opportunity_id = ? AND content_id IS NULL",
                          (content_id, opportunity_id))

    def _set(self, brief_id: str, status: str, reason: str, actor: str) -> None:
        now = self.clock()
        with transaction(self.conn):
            changed = self.conn.execute("UPDATE editorial_briefs SET status = ?, decision_reason = ?, updated_at = ? "
                                        "WHERE brief_id = ? AND status != ?",
                                        (status, reason, iso(now), brief_id, status)).rowcount
            if changed:
                audit.record(self.conn, actor, f"brief.{status}", "brief", brief_id, {"reason": reason}, now)

    def get(self, brief_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM editorial_briefs WHERE brief_id = ?", (brief_id,)).fetchone()
        if row is None:
            raise PlanningError("unknown brief")
        data = dict(row)
        for key in ("geography", "event_ids", "source_refs", "value_reasons", "suggested_sites", "similarity"):
            data[key] = json.loads(data.pop(f"{key}_json"))
        data["format_label"] = FORMATS.get(data["format"], (data["format"],))[0]
        return data

    def list(self, *, status: str = "", limit: int = 200) -> list[dict]:
        sql, params = "SELECT brief_id FROM editorial_briefs", []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        return [self.get(r[0]) for r in self.conn.execute(sql + " ORDER BY priority DESC, updated_at DESC LIMIT ?",
                                                           (*params, limit))]


def _verified_events(conn: sqlite3.Connection, event_ids: list[str]) -> int:
    count = 0
    for event_id in event_ids:
        row = conn.execute("SELECT findings_json FROM research WHERE subject_key = ? AND status = 'current' ORDER BY "
                           "created_at DESC LIMIT 1", (f"event:{event_id}",)).fetchone()
        try:
            if row and json.loads(row[0])[0].get("verification") in ("verified", "partially_verified"):
                count += 1
        except (ValueError, IndexError, AttributeError):
            continue
    return count


def auto_commission(conn: sqlite3.Connection, *, cap: int, actor: str, orchestrator=None,
                    clock=utc_now) -> list[str]:
    """Commission the highest-priority approved briefs from findings within the weekly selection cap. A guide is
    only started when enough of its events are verified for the journalist to write a real guide (three; one for an
    article about a single event); the others wait for research and are tried again at the next planning run."""
    since = iso(clock() - timedelta(days=7))
    used = conn.execute("SELECT COUNT(*) FROM opportunities WHERE status IN ('selected', 'covered') AND updated_at >= ?",
                        (since,)).fetchone()[0]
    planner, started = Planner(conn, clock=clock), []
    for row in conn.execute("SELECT brief_id, content_type, event_ids_json FROM editorial_briefs WHERE status = "
                            "'approved' AND opportunity_id IS NULL ORDER BY priority DESC").fetchall():
        if used >= cap:
            break
        needed = 1 if row[1] == "event_article" else 3
        if _verified_events(conn, json.loads(row[2] or "[]")) < needed:
            continue
        if planner.commission(row[0], actor=actor, orchestrator=orchestrator)["status"] == "in_production":
            started.append(row[0])
            used += 1
    return started
