"""Deterministic data-quality engine. Each run recomputes all findings from the database, upserts them by a stable
key (`type:entity`), keeps first/last detection times and resolves findings that are no longer detected. It never
changes canonical data and never creates review items: the unified review queue already derives its items from the
same records, so findings link to the record and its queue item instead of duplicating it."""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from . import audit
from .db import iso, transaction, utc_now
from .draft_assessment import assess
from .media_rights import EFFECTIVE_SQL, USABLE_SQL
from .ticket_links import LABELS as TICKET_LABELS, NEGATIVE, TicketLinks
from .venue_quality import LABELS as VENUE_LABELS, venue_status

FINDING_TYPES = {
    "missing_event_date": "Missing event date",
    "missing_start_time": "Missing start time",
    "missing_official_url": "Missing official event URL",
    "missing_venue": "Missing venue",
    "unverified_venue": "Venue position not manually verified",
    "approximate_coordinates": "Approximate, unknown or disputed coordinates",
    "conflicting_dates": "Conflicting dates",
    "possible_duplicate": "Possible duplicate",
    "cancelled_event": "Cancelled event",
    "inconsistent_lifecycle": "Inconsistent lifecycle",
    "low_confidence_research": "Low-confidence research",
    "weak_provenance": "Weak or missing provenance",
    "invalid_ticket_link": "Invalid ticket link",
    "draft_unresolved_claims": "Draft with unresolved claims",
    "image_rights_insufficient": "Image with insufficient rights evidence",
}
SEVERITIES = ("critical", "warning", "info")


@dataclass(frozen=True)
class Finding:
    finding_type: str
    entity_type: str
    entity_id: str
    severity: str
    explanation: str
    evidence: dict
    action: str

    @property
    def key(self) -> str:
        return f"{self.finding_type}:{self.entity_type}:{self.entity_id}"


def detect(conn: sqlite3.Connection, today: date) -> list[Finding]:
    t = today.isoformat()
    soon = (today + timedelta(days=14)).isoformat()
    out: list[Finding] = []
    events = [dict(r) for r in conn.execute(
        "SELECT e.*, COALESCE(e.display_title, e.canonical_title) AS title, (SELECT COUNT(*) FROM event_source_records r "
        "WHERE r.event_id = e.event_id) AS records, (SELECT MAX(s.trust_rank) FROM event_source_records r JOIN "
        "event_sources s ON s.source_id = r.source_id WHERE r.event_id = e.event_id) AS best_trust FROM events e WHERE "
        "e.event_status != 'archived'")]
    upcoming = [e for e in events if (e["start_date"] or "") >= t and e["event_status"] != "cancelled"]

    def ev(e: dict, **extra) -> dict:
        return {"title": e["title"], "start_date": e["start_date"], "status": e["event_status"], **extra}

    for e in events:
        if not (e["start_date"] or "").strip():
            out.append(Finding("missing_event_date", "event", e["event_id"], "critical", "The event has no date.",
                               ev(e), "Correct the date through a source update or a review proposal."))
        if e["records"] == 0:
            out.append(Finding("weak_provenance", "event", e["event_id"], "critical",
                               "No source record supports this event.", ev(e),
                               "Find the original source or mark the event for review."))
        elif e["records"] == 1 and (e["best_trust"] or 0) < 50:
            out.append(Finding("weak_provenance", "event", e["event_id"], "info",
                               f"Only one low-trust source (trust {e['best_trust']}).", ev(e, records=1),
                               "Confirm the event on an official page (request verification)."))
    for e in upcoming:
        urgent = e["start_date"] <= soon
        if e["time_precision"] == "date":
            out.append(Finding("missing_start_time", "event", e["event_id"], "info",
                               "Only the date is known; the start time is missing.", ev(e),
                               "Request verification; research may confirm a time on the official page."))
        if not e["official_event_url"]:
            out.append(Finding("missing_official_url", "event", e["event_id"], "warning" if urgent else "info",
                               "No official event page is known, so the event cannot be verified.", ev(e),
                               "Add the official URL through a correction proposal or a source."))
        if not e["venue_id"]:
            out.append(Finding("missing_venue", "event", e["event_id"], "warning",
                               "The event is not linked to a venue record.", ev(e, venue_name=e["venue_name"]),
                               "Check the venue name and link it through the source or a correction."))
    # venues: one finding per venue, weighted by the upcoming events that depend on it
    for v in conn.execute("SELECT v.*, (SELECT COUNT(*) FROM events e WHERE e.venue_id = v.venue_id AND e.start_date >= ? "
                          "AND e.event_status != 'cancelled') AS upcoming FROM venues v", (t,)):
        status = venue_status(v)
        if status == "verified" or not v["upcoming"]:
            continue
        evidence = {"name": v["name"], "status": VENUE_LABELS[status], "source": v["coordinate_source"],
                    "upcoming_events": v["upcoming"]}
        if status == "official":
            out.append(Finding("unverified_venue", "venue", v["venue_id"], "warning",
                               f"Official DAR address point, not manually verified; {v['upcoming']} upcoming event(s).",
                               evidence, "Compare the pin with a map and confirm or dispute it."))
        else:
            out.append(Finding("approximate_coordinates", "venue", v["venue_id"],
                               "critical" if status in ("unknown", "disputed") else "warning",
                               f"{VENUE_LABELS[status]} position used by {v['upcoming']} upcoming event(s).", evidence,
                               "Propose a corrected position with evidence, then verify it."))
    # conflicting dates from current research
    for r in conn.execute("SELECT r.research_id, json_extract(r.related_event_ids_json, '$[0]') AS event_id, "
                          "r.findings_json FROM research r WHERE r.status = 'current'"):
        conflicts = [f for f in json.loads(r["findings_json"]) if f.get("kind") == "date_conflict"]
        if conflicts and r["event_id"]:
            out.append(Finding("conflicting_dates", "event", r["event_id"], "warning",
                               "The official page lists other dates than the stored event date.",
                               {"research_id": r["research_id"], "page_dates": conflicts[0].get("page_dates"),
                                "event_date": conflicts[0].get("event_date")},
                               "Open the research and correct the date through a review proposal if needed."))
    for d in conn.execute("SELECT * FROM duplicate_candidates WHERE status = 'pending'"):
        out.append(Finding("possible_duplicate", "duplicate", str(d["candidate_id"]), "warning",
                           f"Possible duplicate (score {d['score']:.0%}); nothing is merged automatically.",
                           {"event_id": d["event_id"], "other": d["possible_duplicate_of"], "reason": d["reason"]},
                           "Decide in the review queue."))
    drafts_by_event: dict[str, list[dict]] = {}
    for c in conn.execute("SELECT i.content_id, i.status, r.event_ids_json, r.headline FROM content_items i JOIN "
                          "content_revisions r ON r.content_id = i.content_id AND r.revision = i.current_revision"):
        for event_id in json.loads(c["event_ids_json"]):
            drafts_by_event.setdefault(event_id, []).append(dict(c))
    for e in events:
        if e["event_status"] == "cancelled" and e["start_date"] >= t:
            live = [c for c in drafts_by_event.get(e["event_id"], []) if c["status"] != "rejected"]
            out.append(Finding("cancelled_event", "event", e["event_id"], "warning" if live else "info",
                               "The event is cancelled" + (f" but {len(live)} draft(s) still mention it." if live else "."),
                               ev(e, drafts=[c["content_id"] for c in live]),
                               "Reject or revise drafts about it." if live else "No action needed."))
        approved = [c for c in drafts_by_event.get(e["event_id"], []) if c["status"] == "approved"]
        if e["event_status"] == "cancelled" and approved:
            out.append(Finding("inconsistent_lifecycle", "event", e["event_id"], "critical",
                               "A cancelled event has an approved draft.", ev(e, drafts=[c["content_id"] for c in approved]),
                               "Reopen and reject or revise the draft."))
        elif e["event_status"] == "published":
            out.append(Finding("inconsistent_lifecycle", "event", e["event_id"], "critical",
                               "The event is marked published, but publishing does not exist yet.", ev(e),
                               "Investigate how the status was set."))
        elif e["start_date"] and e["start_date"] < (today - timedelta(days=1)).isoformat() and e["event_status"] in (
                "discovered", "pending_verification", "verified", "enriched", "editorially_selected"):
            out.append(Finding("inconsistent_lifecycle", "event", e["event_id"], "info",
                               "The event date has passed but the event is not marked completed.", ev(e),
                               "No action needed now; lifecycle completion is not automated yet."))
    research = {r["event_id"]: r for r in conn.execute(
        "SELECT json_extract(related_event_ids_json, '$[0]') AS event_id, research_id, confidence, "
        "json_extract(findings_json, '$[0].verification') AS verification FROM research WHERE status = 'current' AND "
        "subject_key LIKE 'event:%'")}
    for e in upcoming:
        r = research.get(e["event_id"])
        if r is None:
            out.append(Finding("low_confidence_research", "event", e["event_id"], "info", "The event has not been researched.",
                               ev(e), "Request verification."))
        elif r["verification"] in ("unverified", "conflict"):
            out.append(Finding("low_confidence_research", "event", e["event_id"],
                               "warning" if e["start_date"] <= soon else "info",
                               f"Research verdict {r['verification']} (confidence {r['confidence']:.2f}).",
                               ev(e, research_id=r["research_id"], verification=r["verification"]),
                               "Check the official page and request verification again."))
    for link in TicketLinks(conn).candidates():
        if link["current"] and link["status"] in NEGATIVE:
            out.append(Finding("invalid_ticket_link", "event", link["event_id"], "critical",
                               f"The event's ticket URL was judged: {TICKET_LABELS[link['status']]}.",
                               {"url": link["url"], "status": link["status"], "title": link["event"]["title"]},
                               "Propose a correct ticket URL or a removal through the review queue."))
    for c in conn.execute("SELECT content_id, status FROM content_items WHERE status != 'rejected'"):
        result = assess(conn, c["content_id"], today)
        facts = next((d for d in result["dimensions"] if d["key"] == "factual_accuracy"), None)
        if facts and facts["status"] != "pass":
            out.append(Finding("draft_unresolved_claims", "content", c["content_id"],
                               "critical" if c["status"] == "approved" and facts["status"] == "fail" else "warning",
                               f"Draft ({c['status']}): {facts['reasoning']}", {"evidence": facts["evidence"][:6]},
                               "Request a revision or hold the draft until the claims are verified."))
    for m in conn.execute(
            f"SELECT c.image_id, c.content_id, i.status AS content_status, {EFFECTIVE_SQL} AS rights, {USABLE_SQL} AS "
            "usable, r.image_refs_json, c.url FROM image_candidates c LEFT JOIN image_rights x ON x.image_id = c.image_id "
            "LEFT JOIN content_items i ON i.content_id = c.content_id LEFT JOIN content_revisions r ON r.content_id = "
            "i.content_id AND r.revision = i.current_revision", {"today": t}):
        if m["usable"]:
            continue
        attached = m["image_refs_json"] and m["url"] in {x.get("url") for x in json.loads(m["image_refs_json"])
                                                          if isinstance(x, dict)}
        if attached:
            out.append(Finding("image_rights_insufficient", "image", m["image_id"], "critical",
                               "The image is attached to a draft without documented usable rights.",
                               {"rights": m["rights"], "content_id": m["content_id"]},
                               "Record the licence with evidence or remove the image from the draft."))
        elif m["content_status"] == "approved" and m["rights"] in ("expired",):
            out.append(Finding("image_rights_insufficient", "image", m["image_id"], "warning",
                               "Permission for this image has expired.", {"rights": m["rights"]},
                               "Renew the permission or record it as expired."))
    return out


class QualityEngine:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime] = utc_now):
        self.conn = conn
        self.clock = clock

    def scan(self, *, actor: str) -> dict:
        now = self.clock()
        findings = detect(self.conn, now.astimezone().date())
        run_id = str(uuid.uuid4())
        now_s = iso(now)
        created = updated = reopened = resolved = 0
        with transaction(self.conn):
            self.conn.execute("INSERT INTO quality_runs(run_id, actor, started_at) VALUES (?, ?, ?)", (run_id, actor, now_s))
            existing = {r["finding_key"]: r for r in self.conn.execute("SELECT finding_key, status FROM quality_findings")}
            seen = set()
            for f in findings:
                if f.key in seen:
                    continue
                seen.add(f.key)
                values = (f.severity, f.explanation, json.dumps(f.evidence, ensure_ascii=False, default=str), f.action,
                          now_s, run_id)
                if f.key in existing:
                    if existing[f.key]["status"] == "resolved":
                        reopened += 1
                    else:
                        updated += 1
                    self.conn.execute(
                        "UPDATE quality_findings SET severity = ?, explanation = ?, evidence_json = ?, recommended_action "
                        "= ?, last_detected_at = ?, last_run_id = ?, status = 'open', resolved_at = NULL WHERE "
                        "finding_key = ?", (*values, f.key))
                else:
                    created += 1
                    self.conn.execute(
                        "INSERT INTO quality_findings(finding_key, finding_type, entity_type, entity_id, severity, "
                        "explanation, evidence_json, recommended_action, first_detected_at, last_detected_at, status, "
                        "last_run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
                        (f.key, f.finding_type, f.entity_type, f.entity_id, f.severity, f.explanation, values[2],
                         f.action, now_s, now_s, run_id))
            for key, row in existing.items():
                if key not in seen and row["status"] == "open":
                    resolved += 1
                    self.conn.execute("UPDATE quality_findings SET status = 'resolved', resolved_at = ? WHERE "
                                      "finding_key = ?", (now_s, key))
            counts = {"detected": len(seen), "created": created, "updated": updated, "reopened": reopened,
                      "resolved": resolved}
            self.conn.execute("UPDATE quality_runs SET finished_at = ?, counts_json = ? WHERE run_id = ?",
                              (iso(self.clock()), json.dumps(counts), run_id))
            audit.record(self.conn, actor, "quality.scan", "quality_run", run_id, counts, now)
        return {"run_id": run_id, **counts}

    def summary(self) -> dict:
        by_type = {(r["finding_type"], r["severity"]): r["n"] for r in self.conn.execute(
            "SELECT finding_type, severity, COUNT(*) AS n FROM quality_findings WHERE status = 'open' GROUP BY 1, 2")}
        return {"by_type": by_type,
                "by_severity": {s: sum(n for (_, sev), n in by_type.items() if sev == s) for s in SEVERITIES},
                "last_run": self.conn.execute("SELECT * FROM quality_runs WHERE finished_at IS NOT NULL ORDER BY "
                                              "started_at DESC LIMIT 1").fetchone()}
