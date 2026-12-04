"""Control Center application services: read models for the UI and commands that delegate to the existing domain
services (EventStore, VenueRegistry, ReviewQueue, Orchestrator, ContentStore, SiteRegistry, Scheduler, ...).
Web handlers never touch the database directly; every change goes through a validated domain operation and is
audited with the acting user."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .. import audit, backup, geography, operations
from ..agents.editorial import ContentStore
from ..agents.orchestrator import NOTIFICATION_JOBS, Orchestrator, OrchestratorError
from ..agents.providers import ProviderConfigError, ProviderManager, build_provider
from ..agents.registry import AgentRegistry
from ..agents.research import ResearchService
from ..agents.settings import DEFAULTS, AgentSettings
from .. import hosting
from ..config import Settings
from ..db import connect, iso, transaction, utc_now
from ..events import EventStore
from ..jobs import JobQueue
from ..quality import build_report
from ..review import REVIEWABLE_FIELDS, ReviewQueue, flag
from ..runtime import INGEST_JOB
from ..scheduler import Scheduler
from ..sites import SiteRegistry
from ..sources import available_sources
from ..venues import VenueRegistry
from ..ticket_links import LABELS as TICKET_LABELS, TicketLinks
from ..media_rights import EFFECTIVE_SQL, USABLE_SQL, MediaRights
from ..draft_assessment import assess as assess_draft
from ..review_workflow import ReviewWorkflow, priority
from ..quality_engine import FINDING_TYPES, QualityEngine
from ..editorial_governance import automatic_summary, editorial_metrics
from ..eligibility import evaluate, evaluate_all, summary as eligibility_summary
from ..site_exceptions import STATUSES as EXCEPTION_STATUSES, RateLimited, SiteExceptions
from ..fact_verification import event_facts
from ..agents.provider_registry import ROLE_OF_AGENT, ProviderRegistry
from ..venue_quality import LABELS as VENUE_LABELS, VenueQuality, status_detail, venue_status

PAGE_SIZE = 25
USABLE_RIGHTS = ("licensed", "public_domain", "creative_commons")
RIGHTS_STATUSES = ("unknown", "awaiting_permission", "licensed", "public_domain", "creative_commons", "rejected",
                   "expired")
VERIFICATION_SQL = ("(SELECT json_extract(r.findings_json, '$[0].verification') FROM research r WHERE r.subject_key = "
                    "'event:' || e.event_id AND r.status = 'current' ORDER BY r.created_at DESC LIMIT 1)")
_SECRET = re.compile(r"(?i)(token|password|secret|authorization|api[_-]?key)([\"']?\s*[:=]\s*)[^\s,\"'}]+")


class ServiceError(ValueError):
    """A user-facing validation or state error; the message is safe to show."""


def redact(text: str) -> str:
    return _SECRET.sub(r"\1\2[redacted]", text or "")


def coordinate_quality(venue: dict | sqlite3.Row | None) -> tuple[str, str]:
    """(status, label). Approximate or unverified coordinates are never presented as authoritative."""
    status = venue_status(venue)
    return status, VENUE_LABELS[status]


class ControlCenter:
    def __init__(self, conn: sqlite3.Connection, settings: Settings, *, project_root: Path,
                 clock: Callable[[], datetime] = utc_now, env: dict | None = None):
        self.conn = conn
        self.settings = settings
        self.root = project_root
        self.clock = clock
        self.env = os.environ if env is None else env
        self.task_query: Callable[[], dict] | None = None  # set by the server; tests leave Windows alone
        self.task_run: Callable[[], str] | None = None
        self.page_reader_factory: Callable[[], Any] | None = None  # tests inject a fake reader

    # -- helpers ----------------------------------------------------------------------------------------
    def q(self, sql: str, *params: Any) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, params)]

    def one(self, sql: str, *params: Any) -> dict | None:
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def scalar(self, sql: str, *params: Any) -> Any:
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row else None

    def today(self) -> date:
        return self.clock().astimezone().date()

    def midnight_utc(self) -> str:
        d = self.today()
        return iso(datetime(d.year, d.month, d.day).astimezone())

    def page(self, sql: str, params: list, page: int, per_page: int = PAGE_SIZE) -> tuple[list[dict], int]:
        total = self.scalar(f"SELECT COUNT(*) FROM ({sql})", *params)
        rows = self.q(f"{sql} LIMIT ? OFFSET ?", *params, per_page, (page - 1) * per_page)
        return rows, total

    @property
    def db_path(self) -> Path:
        return self.settings.database_path.resolve()

    # -- dashboard --------------------------------------------------------------------------------------
    def metrics(self) -> dict[str, int]:
        today, midnight = self.today().isoformat(), self.midnight_utc()
        scrapers = set(available_sources(self.conn))
        active_sources = {r["source_id"] for r in self.q("SELECT source_id FROM event_sources WHERE active = 1")}
        enabled = {r["schedule_id"][7:] for r in self.q("SELECT schedule_id FROM schedules WHERE enabled = 1 AND "
                                                        "schedule_id LIKE 'ingest:%'")}
        return {
            "total_events": self.scalar("SELECT COUNT(*) FROM events"),
            "verified_events": self.scalar(
                "SELECT COUNT(DISTINCT subject_key) FROM research WHERE status = 'current' AND subject_key LIKE "
                "'event:%' AND json_extract(findings_json, '$[0].verification') = 'verified'"),
            "upcoming_events": self.scalar("SELECT COUNT(*) FROM events WHERE start_date >= ? AND event_status != "
                                           "'cancelled'", today),
            "discovered_today": self.scalar("SELECT COUNT(*) FROM events WHERE created_at >= ?", midnight),
            "updated_today": self.scalar("SELECT COUNT(*) FROM events WHERE updated_at >= ? AND created_at < ?",
                                         midnight, midnight),
            "active_venues": self.scalar("SELECT COUNT(DISTINCT venue_id) FROM events WHERE venue_id IS NOT NULL "
                                         "AND start_date >= ? AND event_status != 'cancelled'", today),
            "total_venues": self.scalar("SELECT COUNT(*) FROM venues"),
            "unverified_venues": self.scalar("SELECT COUNT(*) FROM venues WHERE verification_status != 'verified'"),
            "registered_sources": self.scalar("SELECT COUNT(*) FROM event_sources"),
            "active_scrapers": len(scrapers & active_sources & enabled),
            "sites": self.scalar("SELECT COUNT(*) FROM sites"),
            "active_sites": self.scalar("SELECT COUNT(*) FROM sites WHERE active = 1"),
            "drafts": self.scalar("SELECT COUNT(*) FROM content_items"),
            "approved_drafts": self.scalar("SELECT COUNT(*) FROM content_items WHERE status = 'approved'"),
            "awaiting_review": self.scalar("SELECT COUNT(*) FROM content_items WHERE status IN ('in_review', "
                                           "'revision_requested', 'unresolved')"),
            "running_tasks": self.scalar("SELECT COUNT(*) FROM agent_tasks WHERE status IN ('assigned', 'running')"),
            "failed_tasks": self.scalar("SELECT COUNT(*) FROM agent_tasks WHERE status = 'failed'"),
            "pending_reviews": len(self.review_queue()),
        }

    def readiness(self) -> dict:
        """Operational readiness indicators. Every figure is a count of records; formulas are documented in
        EVENT_UNIVERSE_DATA_QUALITY.md (section 'Dashboard indicators')."""
        today = self.today().isoformat()
        summary = QualityEngine(self.conn, self.clock).summary()
        upcoming = self.q("SELECT event_id, venue_id, COALESCE(display_title, canonical_title) AS title, start_date FROM "
                          "events WHERE start_date >= ? AND event_status != 'cancelled' ORDER BY start_date", today)
        findings: dict[tuple[str, str], list[dict]] = {}
        for r in self.q("SELECT entity_type, entity_id, finding_type, severity FROM quality_findings WHERE status = 'open' "
                        "AND entity_type IN ('event', 'venue')"):
            findings.setdefault((r["entity_type"], r["entity_id"]), []).append(r)
        critical, warning, clean = [], 0, 0
        for e in upcoming:
            mine = findings.get(("event", e["event_id"]), []) + findings.get(("venue", e["venue_id"] or ""), [])
            severities = {f["severity"] for f in mine}
            if "critical" in severities:
                critical.append({**e, "types": sorted({f["finding_type"] for f in mine if f["severity"] == "critical"})})
            elif "warning" in severities:
                warning += 1
            else:
                clean += 1
        venues = VenueQuality(self.conn).report(self.today())["counts"]
        tickets = self.ticket_links().stats()
        drafts = {r["status"]: r["n"] for r in self.q("SELECT status, COUNT(*) AS n FROM content_items GROUP BY 1")}
        ready_drafts = sum(1 for r in self.q("SELECT content_id FROM content_items WHERE status = 'approved'")
                           if assess_draft(self.conn, r["content_id"], self.today())["ready"])
        missing_types = ("missing_official_url", "missing_start_time", "missing_venue", "conflicting_dates",
                         "low_confidence_research", "possible_duplicate")
        missing = {t: sum(n for (ft, _), n in summary["by_type"].items() if ft == t) for t in missing_types}
        problem_sources = [s for s in self.sources() if s["active"] and (
            s["health"] == "failing" or s["errors"] or (s["scraper"] and not (s["schedule"] and s["schedule"]["enabled"])))]
        health = self.queue_health()
        return {
            "last_scan": summary["last_run"], "severity": summary["by_severity"],
            "events": {"upcoming": len(upcoming), "clean": clean, "warning": warning, "critical": len(critical)},
            "critical_events": critical[:10],
            "venues": venues, "venues_total": sum(venues.values()),
            "tickets": tickets, "tickets_total": sum(tickets.values()),
            "images": self.rights_readiness(),
            "drafts": drafts, "drafts_total": sum(drafts.values()), "approved_ready": ready_drafts,
            "queue": {"open": health["open"], "high": health["by_band"]["high"], "deferred": health["deferred"],
                      "oldest_days": health["oldest"]["age_days"] if health["oldest"] else 0,
                      "average_days": health["average_age_days"], "approaching": len(health["approaching"]),
                      "blocked_drafts": len(health["blocked_drafts"])},
            "next": sorted(self.review_queue(), key=lambda i: -i["priority"])[:5],
            "missing": missing, "problem_sources": problem_sources,
        }

    def charts(self) -> dict[str, list[tuple[str, int]]]:
        since = (self.today() - timedelta(days=29)).isoformat()
        per_day = {r["d"]: r["n"] for r in self.q(
            "SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS n FROM events WHERE created_at >= ? GROUP BY d", since)}
        days = [(self.today() - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
        return {
            "discovered": [(d, per_day.get(d, 0)) for d in days],
            "categories": [(r["k"], r["n"]) for r in self.q(
                "SELECT COALESCE(category, 'uncategorised') AS k, COUNT(*) AS n FROM events GROUP BY k ORDER BY n DESC "
                "LIMIT 8")],
            "sources": [(r["k"], r["n"]) for r in self.q(
                "SELECT primary_source_id AS k, COUNT(*) AS n FROM events GROUP BY k ORDER BY n DESC")],
            "editorial": [(r["k"], r["n"]) for r in self.q(
                "SELECT status AS k, COUNT(*) AS n FROM content_items GROUP BY k ORDER BY n DESC")],
            "agent_runs": [(r["agent_id"], r["ok"], r["failed"]) for r in self.q(
                "SELECT agent_id, SUM(status = 'completed') AS ok, SUM(status IN ('failed', 'denied')) AS failed "
                "FROM agent_runs GROUP BY agent_id ORDER BY agent_id")],
        }

    def activity(self, limit: int = 20) -> list[dict]:
        items: list[dict] = []
        for r in self.q("SELECT event_id, canonical_title, created_at FROM events ORDER BY created_at DESC LIMIT ?", limit):
            items.append({"at": r["created_at"], "kind": "event", "icon": "spark", "label": "Event discovered",
                          "detail": r["canonical_title"], "href": f"/events/{r['event_id']}"})
        for r in self.q("SELECT c.event_id, c.changed_at, e.canonical_title FROM event_changes c JOIN events e ON "
                        "e.event_id = c.event_id WHERE c.change_type != 'created' ORDER BY c.change_id DESC LIMIT ?", limit):
            items.append({"at": r["changed_at"], "kind": "event", "icon": "edit", "label": "Event updated",
                          "detail": r["canonical_title"], "href": f"/events/{r['event_id']}"})
        for r in self.q("SELECT source_id, status, started_at, created, updated FROM source_runs ORDER BY started_at "
                        "DESC LIMIT ?", limit):
            items.append({"at": r["started_at"], "kind": "source", "icon": "source", "label": f"Scraper run: {r['status']}",
                          "detail": f"{r['source_id']}: {r['created']} new, {r['updated']} updated",
                          "href": f"/sources/{r['source_id']}", "tone": "bad" if r["status"] == "failed" else ""})
        for r in self.q("SELECT r.task_id, r.agent_id, r.status, r.started_at, t.task_type FROM agent_runs r JOIN agent_tasks "
                        "t ON t.task_id = r.task_id WHERE r.status IN ('completed', 'failed', 'denied') ORDER BY "
                        "r.started_at DESC LIMIT ?", limit):
            items.append({"at": r["started_at"], "kind": "agent", "icon": "agent",
                          "label": f"Agent task {r['status']}", "detail": f"{r['agent_id']} · {r['task_type']}",
                          "href": f"/tasks/{r['task_id']}", "tone": "" if r["status"] == "completed" else "bad"})
        for r in self.q("SELECT content_id, revision, headline, created_at, generation FROM content_revisions ORDER BY "
                        "created_at DESC LIMIT ?", limit):
            items.append({"at": r["created_at"], "kind": "draft", "icon": "draft",
                          "label": f"Draft revision {r['revision']} ({r['generation']})", "detail": r["headline"],
                          "href": f"/drafts/{r['content_id']}"})
        for r in self.q("SELECT occurred_at, action, entity_id, actor FROM audit_log WHERE action IN ('content.approved', "
                        "'content.rejected', 'content.unresolved', 'content.human_approve', 'content.human_reject', "
                        "'content.human_hold', 'content.human_revise') ORDER BY occurred_at DESC LIMIT ?", limit):
            label = r["action"].split(".", 1)[1].replace("human_", "").replace("_", " ")
            items.append({"at": r["occurred_at"], "kind": "decision", "icon": "check", "label": f"Draft {label}",
                          "detail": r["actor"], "href": f"/drafts/{r['entity_id']}",
                          "tone": "good" if "approve" in label else "warn"})
        for r in self.q("SELECT alert_key, severity, message, last_seen_at FROM alerts ORDER BY last_seen_at DESC LIMIT ?",
                        limit):
            items.append({"at": r["last_seen_at"], "kind": "alert", "icon": "alert", "label": f"Alert ({r['severity']})",
                          "detail": r["message"], "href": "/health", "tone": "bad"})
        return sorted(items, key=lambda i: i["at"] or "", reverse=True)[:limit]

    # -- health -----------------------------------------------------------------------------------------
    def provider_health(self) -> dict:
        try:
            return ProviderManager(self.conn, build_provider(self.env), env=self.env).health()
        except ProviderConfigError as exc:
            return {"provider": "misconfigured", "available": False, "reason": str(exc), "approval_required": False,
                    "approved": False}

    def health(self, *, deep: bool = False) -> dict:
        watchdog = Scheduler(self.conn).watchdog(now=self.clock())
        db_files = [self.db_path, self.db_path.with_name(self.db_path.name + "-wal")]
        size = sum(f.stat().st_size for f in db_files if f.exists())
        backups = self.backups()
        try:
            disk = shutil.disk_usage(self.db_path.parent)
            disk_info = {"free_gb": round(disk.free / 1e9, 1), "total_gb": round(disk.total / 1e9, 1)}
        except OSError:
            disk_info = None
        sources = self.sources()
        handled = {INGEST_JOB, "agent_cycle", *NOTIFICATION_JOBS}
        backlog = operations.backlog(self.conn, handled)
        agent_schedule = self.one("SELECT enabled, next_run_at FROM schedules WHERE schedule_id = 'agents:cycle'")
        return {
            "scheduler": {"healthy": watchdog.healthy, "paused": watchdog.paused, "heartbeat_at": watchdog.heartbeat_at,
                          "overdue": watchdog.overdue_schedules, "expired_leases": watchdog.expired_leases,
                          "failed_jobs": watchdog.failed_jobs, "failing_sources": watchdog.failing_sources,
                          "next_run_at": self.scalar("SELECT MIN(next_run_at) FROM schedules WHERE enabled = 1")},
            "database": {"path": str(self.db_path), "size_mb": round(size / 1e6, 2),
                         "schema": self.scalar("SELECT MAX(version) FROM schema_migrations"),
                         "integrity": self.scalar("PRAGMA quick_check") if deep else None,
                         "journal": self.scalar("PRAGMA journal_mode")},
            "backups": {"count": len(backups), "latest": backups[0] if backups else None},
            "disk": disk_info,
            "jobs": {r["state"]: r["n"] for r in self.q("SELECT state, COUNT(*) AS n FROM jobs GROUP BY state")},
            "notification_backlog": sum(b.queued for b in backlog if b.job_type in NOTIFICATION_JOBS),
            "sources": [{"source_id": s["source_id"], "health": s["health"], "last_status": s["last_status"]}
                        for s in sources],
            "agents": {"enabled": self.scalar("SELECT COUNT(*) FROM agents WHERE enabled = 1"),
                       "total": self.scalar("SELECT COUNT(*) FROM agents"),
                       "open_tasks": self.scalar("SELECT COUNT(*) FROM agent_tasks WHERE status NOT IN ('completed', "
                                                 "'failed', 'cancelled')"),
                       "waiting": self.scalar("SELECT COUNT(*) FROM agent_tasks WHERE status IN ('waiting', "
                                              "'awaiting_approval')"),
                       "failed": self.scalar("SELECT COUNT(*) FROM agent_tasks WHERE status = 'failed'"),
                       "last_run": self.scalar("SELECT MAX(finished_at) FROM agent_runs"),
                       "schedule_enabled": bool(agent_schedule and agent_schedule["enabled"]),
                       "next_cycle": agent_schedule["next_run_at"] if agent_schedule else None},
            "shadow_mode": self.settings.shadow_mode,
            "external_actions": self.scalar("SELECT COUNT(*) FROM external_actions"),
            "provider": self.provider_health(),
            "alerts": self.q("SELECT alert_key, severity, message, last_seen_at FROM alerts WHERE resolved_at IS NULL "
                             "ORDER BY severity"),
        }

    # -- events -----------------------------------------------------------------------------------------
    def event_facets(self) -> dict[str, list]:
        return {
            "categories": [r["category"] for r in self.q("SELECT DISTINCT category FROM events WHERE category IS NOT "
                                                         "NULL ORDER BY category")],
            "sources": [r["source_id"] for r in self.q("SELECT source_id FROM event_sources ORDER BY source_id")],
            "venues": self.q("SELECT venue_id, name FROM venues ORDER BY name"),
            "sites": self.q("SELECT site_id, domain FROM sites ORDER BY domain"),
            "statuses": [r["event_status"] for r in self.q("SELECT DISTINCT event_status FROM events ORDER BY 1")],
        }

    def events(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], []
        if f.get("q"):
            where.append("(e.canonical_title LIKE ? OR e.display_title LIKE ? OR e.venue_name LIKE ?)")
            params += [f"%{f['q']}%"] * 3
        for key, column in (("category", "e.category"), ("venue", "e.venue_id"), ("status", "e.event_status")):
            if f.get(key):
                where.append(f"{column} = ?")
                params.append(f[key])
        if f.get("source"):
            where.append("(e.primary_source_id = ? OR EXISTS (SELECT 1 FROM event_source_records s WHERE s.event_id = "
                         "e.event_id AND s.source_id = ?))")
            params += [f["source"], f["source"]]
        if f.get("site"):
            where.append("EXISTS (SELECT 1 FROM event_site_links l WHERE l.event_id = e.event_id AND l.site_id = ? AND "
                         "l.active = 1)")
            params.append(f["site"])
        if f.get("from"):
            where.append("e.start_date >= ?")
            params.append(f["from"])
        if f.get("to"):
            where.append("e.start_date <= ?")
            params.append(f["to"])
        if f.get("when") == "upcoming":  # same definition as the dashboard metric
            where.append("e.start_date >= ? AND e.event_status != 'cancelled'")
            params.append(self.today().isoformat())
        order = {"date": "start_date, start_datetime", "-date": "start_date DESC", "title": "title",
                 "-created": "created_at DESC", "venue": "venue_name"}.get(f.get("sort", "date"), "start_date")
        sql = (f"SELECT * FROM (SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.start_date, "
               f"e.start_datetime, e.time_precision, e.venue_name, e.venue_id, e.category, e.primary_source_id, "
               f"e.event_status, e.created_at, {VERIFICATION_SQL} AS verification, (SELECT COUNT(*) FROM event_site_links "
               f"l WHERE l.event_id = e.event_id AND l.active = 1) AS sites FROM events e WHERE {' AND '.join(where)})")
        if f.get("verification"):
            sql += " WHERE COALESCE(verification, 'none') = ?"
            params.append(f["verification"])
        return self.page(sql + f" ORDER BY {order}", params, page)

    def event_detail(self, event_id: str) -> dict:
        event = self.one("SELECT * FROM events WHERE event_id = ?", event_id)
        if event is None:
            raise ServiceError("unknown event")
        venue = self.one("SELECT * FROM venues WHERE venue_id = ?", event["venue_id"]) if event["venue_id"] else None
        like = f"%{event_id}%"
        records = []
        for r in self.q("SELECT r.*, s.name AS source_name, s.kind, s.trust_rank, s.editorial FROM event_source_records r "
                        "JOIN event_sources s ON s.source_id = r.source_id WHERE r.event_id = ? ORDER BY s.trust_rank DESC",
                        event_id):
            payload = json.loads(r.pop("payload_json"))
            r["fields"] = payload.get("fields", {})
            records.append(r)
        research = [ResearchService(self.conn).get(r["research_id"]) for r in self.q(
            "SELECT research_id FROM research WHERE subject_key = ? ORDER BY created_at DESC", f"event:{event_id}")]
        return {
            "event": event, "venue": venue, "quality": coordinate_quality(venue), "records": records,
            "changes": [dict(c, changes=json.loads(c.pop("changes_json"))) for c in self.q(
                "SELECT * FROM event_changes WHERE event_id = ? ORDER BY change_id DESC LIMIT 50", event_id)],
            "links": self.q("SELECT l.*, s.domain, s.radius_km FROM event_site_links l JOIN sites s ON s.site_id = "
                            "l.site_id WHERE l.event_id = ? ORDER BY l.active DESC, l.distance_km", event_id),
            "research": research,
            "opportunities": self.q("SELECT opportunity_id, recommendation, title, score, status, updated_at FROM "
                                    "opportunities WHERE event_ids_json LIKE ? ORDER BY updated_at DESC", like),
            "drafts": self.q("SELECT DISTINCT i.content_id, i.status, i.content_type, r.headline FROM content_items i JOIN "
                             "content_revisions r ON r.content_id = i.content_id AND r.revision = i.current_revision "
                             "WHERE r.event_ids_json LIKE ?", like),
            "images": self.q("SELECT c.image_id, c.url, COALESCE(x.status, c.rights_status) AS rights, c.suitability FROM "
                             "image_candidates c LEFT JOIN image_rights x ON x.image_id = c.image_id WHERE c.event_id = ?",
                             event_id),
            "reviews": self.q("SELECT * FROM review_items WHERE entity_type = 'event' AND entity_id = ? ORDER BY "
                              "created_at DESC", event_id),
            "duplicates": self.q("SELECT d.*, e.canonical_title AS other_title FROM duplicate_candidates d JOIN events e ON "
                                 "e.event_id = CASE WHEN d.event_id = ? THEN d.possible_duplicate_of ELSE d.event_id END "
                                 "WHERE d.event_id = ? OR d.possible_duplicate_of = ?", event_id, event_id, event_id),
            "workflows": self.q("SELECT workflow_id, workflow_type, status, trigger, created_at FROM workflows WHERE "
                                "subject_type = 'event' AND subject_id = ? ORDER BY created_at DESC", event_id),
            "reviewable": REVIEWABLE_FIELDS,
        }

    # -- venues ---------------------------------------------------------------------------------------------
    def venues(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], []
        if f.get("q"):
            where.append("(v.name LIKE ? OR v.address LIKE ? OR v.city LIKE ?)")
            params += [f"%{f['q']}%"] * 3
        quality = {"verified": "v.verification_status = 'verified'", "disputed": "v.verification_status = 'disputed'",
                   "official": "v.verification_status = 'unverified' AND v.latitude IS NOT NULL AND "
                               "v.coordinate_source LIKE 'geocoder:dar%'",
                   "approximate": "v.verification_status = 'unverified' AND v.latitude IS NOT NULL AND "
                                  "COALESCE(v.coordinate_source, '') NOT LIKE 'geocoder:dar%'",
                   "unknown": "v.latitude IS NULL"}.get(f.get("quality", ""))
        if quality:
            where.append(quality)
        rows, total = self.page(
            "SELECT v.*, (SELECT COUNT(*) FROM events e WHERE e.venue_id = v.venue_id) AS events, (SELECT COUNT(*) FROM "
            "events e WHERE e.venue_id = v.venue_id AND e.start_date >= ?) AS upcoming FROM venues v WHERE "
            + " AND ".join(where) + " ORDER BY v.name", [self.today().isoformat(), *params], page, 50)
        for r in rows:
            r["quality"] = coordinate_quality(r)
        return rows, total

    def venue_detail(self, venue_id: str) -> dict:
        venue = self.one("SELECT * FROM venues WHERE venue_id = ?", venue_id)
        if venue is None:
            raise ServiceError("unknown venue")
        vq = VenueQuality(self.conn)
        key = f"venue:{venue_id}"
        return {
            "venue": venue, "quality": coordinate_quality(venue), "detail": status_detail(venue),
            "affected": vq.affected_events(venue_id, self.today()), "evidence": vq.evidence(venue),
            "nearby": vq.nearby(venue), "proposals": vq.proposals(venue_id),
            "deferral": self.one("SELECT * FROM review_decisions WHERE item_key = ?", key), "queue_key": key,
            "aliases": [r["normalized_alias"] for r in self.q("SELECT normalized_alias FROM venue_aliases WHERE venue_id "
                                                               "= ? ORDER BY 1", venue_id)],
            "history": self.q("SELECT * FROM venue_coordinate_history WHERE venue_id = ? ORDER BY history_id DESC",
                              venue_id),
            "events": self.q("SELECT event_id, COALESCE(display_title, canonical_title) AS title, start_date, event_status "
                             "FROM events WHERE venue_id = ? ORDER BY start_date DESC LIMIT 40", venue_id),
            "sites": self.q("SELECT domain, latitude, longitude, radius_km FROM sites"),
            "audit": self.q("SELECT occurred_at, actor, action, detail_json FROM audit_log WHERE entity_type = 'venue' AND "
                            "entity_id = ? ORDER BY occurred_at DESC, audit_id DESC LIMIT 30", venue_id),
        }

    def venue_report(self) -> dict:
        return VenueQuality(self.conn).report(self.today())

    # -- sources --------------------------------------------------------------------------------------------
    def sources(self) -> list[dict]:
        scrapers = available_sources(self.conn)
        rows = []
        for s in self.q("SELECT * FROM event_sources ORDER BY source_id"):
            stats = self.one(
                "SELECT COUNT(*) AS runs, SUM(status = 'succeeded') AS ok, SUM(status = 'failed') AS failed, "
                "SUM(created) AS created, MAX(started_at) AS last_run, AVG((julianday(finished_at) - julianday("
                "started_at)) * 86400) AS avg_seconds FROM source_runs WHERE source_id = ?", s["source_id"])
            last = self.one("SELECT status, errors_json FROM source_runs WHERE source_id = ? ORDER BY started_at DESC "
                            "LIMIT 1", s["source_id"])
            schedule = self.one("SELECT enabled, next_run_at, interval_seconds FROM schedules WHERE schedule_id = ?",
                                f"ingest:{s['source_id']}")
            runs = stats["runs"] or 0
            last_status = last["status"] if last else None
            health = ("inactive" if not s["active"] else "failing" if last_status == "failed" else
                      "ok" if last_status in ("succeeded", "partial") else "idle")
            rows.append({**s, "scraper": s["source_id"] in scrapers, "runs": runs,
                         "success_rate": round(100 * (stats["ok"] or 0) / runs) if runs else None,
                         "created": stats["created"] or 0, "last_run": stats["last_run"], "last_status": last_status,
                         "avg_seconds": round(stats["avg_seconds"], 1) if stats["avg_seconds"] else None,
                         "errors": len(json.loads(last["errors_json"])) if last else 0,
                         "events": self.scalar("SELECT COUNT(*) FROM event_source_records WHERE source_id = ?",
                                               s["source_id"]),
                         "schedule": schedule, "health": health,
                         "domain": re.sub(r"^https?://([^/]+).*$", r"\1", s["base_url"] or "") or None})
        return rows

    def source_detail(self, source_id: str) -> dict:
        source = next((s for s in self.sources() if s["source_id"] == source_id), None)
        if source is None:
            raise ServiceError("unknown source")
        config = None
        factory = available_sources(self.conn).get(source_id)
        if factory:
            instance = factory()
            policy = instance.policy
            config = {"host": policy.host, "listing_paths": sorted(policy.listing_paths),
                      "detail_pattern": policy.detail_pattern, "max_requests": policy.max_requests,
                      "trust_rank": instance.info.trust_rank, "rules": "HTTPS allowlist, robots.txt, at least 2 s per host, "
                                                                      "conditional requests"}
        runs = self.q("SELECT * FROM source_runs WHERE source_id = ? ORDER BY started_at DESC LIMIT 30", source_id)
        errors = []
        for run in runs:
            for error in json.loads(run["errors_json"])[:10]:
                errors.append({"at": run["started_at"], "error": redact(json.dumps(error, ensure_ascii=False))[:400]})
        return {
            "source": source, "config": config, "runs": runs, "errors": errors[:40],
            "events": self.q("SELECT r.event_id, r.last_seen_at, COALESCE(e.display_title, e.canonical_title) AS title, "
                             "e.start_date FROM event_source_records r JOIN events e ON e.event_id = r.event_id WHERE "
                             "r.source_id = ? ORDER BY r.last_seen_at DESC LIMIT 40", source_id),
            "imports": self.q("SELECT batch_id, status, row_count, started_at, finished_at FROM import_batches WHERE "
                              "source_id = ? ORDER BY started_at DESC", source_id),
            "queued": self.scalar("SELECT COUNT(*) FROM jobs WHERE job_type = ? AND state IN ('queued', 'running') AND "
                                  "json_extract(payload_json, '$.source_id') = ?", INGEST_JOB, source_id),
        }

    # -- coverage & quality -------------------------------------------------------------------------------------
    def coverage(self) -> dict:
        sites = []
        for s in self.q("SELECT * FROM sites ORDER BY domain"):
            venues = [dict(v, quality=coordinate_quality(v)[0]) for v in self.q(
                "SELECT venue_id, name, latitude, longitude, verification_status, coordinate_source FROM venues WHERE "
                "latitude IS NOT NULL")]
            sites.append({**s, "events": self.scalar("SELECT COUNT(*) FROM event_site_links WHERE site_id = ? AND "
                                                     "active = 1", s["site_id"]),
                          "upcoming": self.scalar("SELECT COUNT(*) FROM event_site_links l JOIN events e ON e.event_id = "
                                                  "l.event_id WHERE l.site_id = ? AND l.active = 1 AND e.start_date >= ?",
                                                  s["site_id"], self.today().isoformat()),
                          "bands": self.q("SELECT CASE WHEN distance_km <= 5 THEN '0-5 km' WHEN distance_km <= 15 THEN "
                                          "'5-15 km' WHEN distance_km <= 30 THEN '15-30 km' ELSE '30+ km' END AS band, "
                                          "COUNT(*) AS n FROM event_site_links WHERE site_id = ? AND active = 1 GROUP BY "
                                          "band ORDER BY MIN(distance_km)", s["site_id"]),
                          "venues": venues})
        return {"sites": sites,
                "without_coordinates": self.q("SELECT event_id, COALESCE(display_title, canonical_title) AS title, "
                                              "start_date FROM events WHERE latitude IS NULL ORDER BY start_date"),
                "quality_counts": self._quality_counts()}

    def _quality_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for v in self.q("SELECT latitude, verification_status, coordinate_source FROM venues"):
            key = coordinate_quality(v)[0]
            counts[key] = counts.get(key, 0) + 1
        return counts

    def quality(self):
        return build_report(self.conn, limit=15, now=self.clock())

    def quality_scan(self, *, actor: str) -> str:
        result = QualityEngine(self.conn, self.clock).scan(actor=actor)
        return (f"Quality scan complete: {result['detected']} open finding(s); {result['created']} new, "
                f"{result['resolved']} resolved, {result['reopened']} reopened")

    def quality_findings(self, f: dict[str, str], page: int, per_page: int = 40) -> tuple[list[dict], int, dict]:
        where, params = ["status = ?"], [f.get("status") or "open"]
        for key, column in (("type", "finding_type"), ("severity", "severity"), ("entity", "entity_type")):
            if f.get(key):
                where.append(f"{column} = ?")
                params.append(f[key])
        if f.get("id"):
            where.append("entity_id = ?")
            params.append(f["id"])
        rows, total = self.page("SELECT * FROM quality_findings WHERE " + " AND ".join(where) + " ORDER BY CASE severity "
                                "WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, finding_type, first_detected_at",
                                params, page, per_page)
        for r in rows:
            r["evidence"] = json.loads(r.pop("evidence_json"))
            r["href"] = {"event": f"/events/{r['entity_id']}", "venue": f"/venues/{r['entity_id']}",
                         "content": f"/drafts/{r['entity_id']}", "image": f"/media/{r['entity_id']}",
                         "duplicate": f"/review/item?key=duplicate:{r['entity_id']}"}.get(r["entity_type"], "#")
            label = r["evidence"].get("title") or r["evidence"].get("name")
            if not label and r["entity_type"] == "content":
                label = self.scalar("SELECT headline FROM content_revisions WHERE content_id = ? ORDER BY revision DESC "
                                    "LIMIT 1", r["entity_id"])
            r["label"] = label or r["entity_id"]
        return rows, total, QualityEngine(self.conn, self.clock).summary()

    # -- agents, tasks, workflows ---------------------------------------------------------------------------------
    def agents(self) -> list[dict]:
        rows = AgentRegistry(self.conn).list()
        for a in rows:
            a["current_task"] = self.one("SELECT task_id, task_type FROM agent_tasks WHERE agent_id = ? AND status IN "
                                         "('assigned', 'running') LIMIT 1", a["agent_id"])
            done = a["completed"] + a["failed"]
            a["success_rate"] = round(100 * a["completed"] / done) if done else None
        return rows

    def agent_detail(self, agent_id: str) -> dict:
        registry = AgentRegistry(self.conn)
        definition = registry.get(agent_id)
        return {
            "definition": definition, "versions": registry.versions(agent_id),
            "performance": registry.performance(agent_id),
            "runs": self.q("SELECT r.*, t.task_type FROM agent_runs r JOIN agent_tasks t ON t.task_id = r.task_id WHERE "
                           "r.agent_id = ? ORDER BY r.started_at DESC LIMIT 25", agent_id),
            "errors": self.q("SELECT run_id, task_id, started_at, error FROM agent_runs WHERE agent_id = ? AND status IN "
                             "('failed', 'denied') ORDER BY started_at DESC LIMIT 20", agent_id),
            "outputs": [dict(r, output=redact(r["output"] or "")[:600]) for r in self.q(
                "SELECT task_id, task_type, completed_at, output_json AS output FROM agent_tasks WHERE agent_id = ? AND "
                "status = 'completed' ORDER BY completed_at DESC LIMIT 8", agent_id)],
            "usage": self.one("SELECT SUM(tool_calls) AS tool_calls, SUM(ai_calls) AS ai_calls, SUM(estimated_cost) AS "
                              "cost, COUNT(*) AS runs FROM agent_runs WHERE agent_id = ?", agent_id),
            "current": self.q("SELECT task_id, task_type, status FROM agent_tasks WHERE agent_id = ? AND status NOT IN "
                              "('completed', 'failed', 'cancelled') ORDER BY created_at LIMIT 10", agent_id),
        }

    def agent_version(self, agent_id: str, version: int):
        return AgentRegistry(self.conn).get(agent_id, version)

    def tasks(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], []
        for key, column in (("status", "status"), ("agent", "agent_id"), ("type", "task_type"),
                            ("workflow", "workflow_id")):
            if f.get(key):
                where.append(f"{column} = ?")
                params.append(f[key])
        if f.get("q"):
            where.append("task_id LIKE ?")
            params.append(f"{f['q']}%")
        return self.page("SELECT task_id, workflow_id, task_type, agent_id, agent_version, status, priority, attempts, "
                         "max_attempts, wait_reason, error, created_at, started_at, completed_at, (julianday(completed_at) "
                         "- julianday(started_at)) * 86400 AS seconds FROM agent_tasks WHERE " + " AND ".join(where)
                         + " ORDER BY updated_at DESC", params, page)

    def task_detail(self, task_id: str) -> dict:
        task = self.one("SELECT * FROM agent_tasks WHERE task_id = ?", task_id)
        if task is None:
            raise ServiceError("unknown task")
        for key in ("input_json", "output_json", "output_refs_json"):
            task[key] = redact(json.dumps(json.loads(task[key]), indent=2, ensure_ascii=False)) if task[key] else ""
        return {
            "task": task,
            "workflow": self.one("SELECT * FROM workflows WHERE workflow_id = ?", task["workflow_id"]),
            "depends_on": self.q("SELECT t.task_id, t.task_type, t.status, t.agent_id FROM task_dependencies d JOIN "
                                 "agent_tasks t ON t.task_id = d.depends_on WHERE d.task_id = ?", task_id),
            "dependents": self.q("SELECT t.task_id, t.task_type, t.status, t.agent_id FROM task_dependencies d JOIN "
                                 "agent_tasks t ON t.task_id = d.task_id WHERE d.depends_on = ?", task_id),
            "runs": self.q("SELECT * FROM agent_runs WHERE task_id = ? ORDER BY started_at", task_id),
            "tool_calls": [dict(c, arguments_json=redact(c["arguments_json"])[:400]) for c in self.q(
                "SELECT c.* FROM tool_calls c JOIN agent_runs r ON r.run_id = c.run_id WHERE r.task_id = ? ORDER BY "
                "c.call_id LIMIT 300", task_id)],
        }

    def workflows(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], []
        for key, column in (("status", "status"), ("type", "workflow_type")):
            if f.get(key):
                where.append(f"{column} = ?")
                params.append(f[key])
        return self.page("SELECT w.*, (SELECT COUNT(*) FROM agent_tasks t WHERE t.workflow_id = w.workflow_id) AS tasks, "
                         "(SELECT COUNT(*) FROM agent_tasks t WHERE t.workflow_id = w.workflow_id AND t.status = "
                         "'completed') AS done FROM workflows w WHERE " + " AND ".join(where)
                         + " ORDER BY updated_at DESC", params, page)

    def workflow_detail(self, workflow_id: str) -> dict:
        workflow = self.one("SELECT * FROM workflows WHERE workflow_id = ?", workflow_id)
        if workflow is None:
            raise ServiceError("unknown workflow")
        tasks = self.q("SELECT task_id, task_type, agent_id, status, attempts, wait_reason, error, created_at, "
                       "completed_at FROM agent_tasks WHERE workflow_id = ? ORDER BY created_at, rowid", workflow_id)
        deps: dict[str, list[str]] = {t["task_id"]: [] for t in tasks}
        for d in self.q("SELECT d.task_id, d.depends_on FROM task_dependencies d JOIN agent_tasks t ON t.task_id = "
                        "d.task_id WHERE t.workflow_id = ?", workflow_id):
            deps[d["task_id"]].append(d["depends_on"])
        depth: dict[str, int] = {}
        by_id = {t["task_id"]: t for t in tasks}

        def level(task_id: str) -> int:
            if task_id not in depth:
                depth[task_id] = 0  # guards against cycles
                parents = [p for p in deps[task_id] if p in deps]
                if not parents:
                    # Follow-up tasks (revision cycles) have no dependency rows; they come after whatever had
                    # already finished when they were created.
                    created = by_id[task_id]["created_at"]
                    parents = [t["task_id"] for t in tasks if t["task_id"] != task_id and t["completed_at"]
                               and t["completed_at"] <= created and t["created_at"] < created]
                depth[task_id] = 1 + max((level(p) for p in parents), default=-1)
            return depth[task_id]

        for t in tasks:
            t["depends_on"] = deps[t["task_id"]]
            t["layer"] = level(t["task_id"])
        layers = [[t for t in tasks if t["layer"] == i] for i in range(max((t["layer"] for t in tasks), default=-1) + 1)]
        subject = None
        if workflow["subject_type"] == "event":
            subject = {"href": f"/events/{workflow['subject_id']}", "label": self.scalar(
                "SELECT COALESCE(display_title, canonical_title) FROM events WHERE event_id = ?", workflow["subject_id"])}
        elif workflow["subject_type"] == "opportunity":
            opp = self.one("SELECT title, content_id FROM opportunities WHERE opportunity_id = ?", workflow["subject_id"])
            if opp:
                subject = {"href": f"/drafts/{opp['content_id']}" if opp["content_id"] else "/editorial",
                           "label": opp["title"]}
        return {"workflow": dict(workflow, summary=json.loads(workflow["summary_json"])), "tasks": tasks,
                "layers": layers, "subject": subject}

    def agent_activity(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], []
        for key, column in (("agent", "r.agent_id"), ("status", "r.status")):
            if f.get(key):
                where.append(f"{column} = ?")
                params.append(f[key])
        return self.page("SELECT r.run_id, r.task_id, r.agent_id, r.agent_version, r.status, r.execution_mode, r.provider, "
                         "r.tool_calls, r.ai_calls, r.decision, r.error, r.started_at, r.finished_at, t.task_type FROM "
                         "agent_runs r JOIN agent_tasks t ON t.task_id = r.task_id WHERE " + " AND ".join(where)
                         + " ORDER BY r.started_at DESC", params, page, 40)

    # -- research ---------------------------------------------------------------------------------------------
    def research_list(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], []
        if f.get("q"):
            where.append("subject LIKE ?")
            params.append(f"%{f['q']}%")
        if f.get("verification"):
            where.append("json_extract(findings_json, '$[0].verification') = ?")
            params.append(f["verification"])
        if f.get("status"):
            where.append("status = ?")
            params.append(f["status"])
        return self.page("SELECT research_id, subject_key, subject, confidence, agent_id, status, created_at, review_after, "
                         "json_extract(findings_json, '$[0].verification') AS verification, (SELECT COUNT(*) FROM "
                         "json_each(verified_facts_json)) AS facts, json_array_length(unverified_claims_json) AS claims, "
                         "(SELECT "
                         "COUNT(*) FROM research_sources s WHERE s.research_id = research.research_id) AS sources FROM "
                         "research WHERE " + " AND ".join(where) + " ORDER BY created_at DESC", params, page)

    def research_detail(self, research_id: str) -> dict:
        service = ResearchService(self.conn)
        try:
            item = service.get(research_id)
        except ValueError:
            raise ServiceError("unknown research") from None
        events = [self.one("SELECT event_id, COALESCE(display_title, canonical_title) AS title, start_date FROM events "
                           "WHERE event_id = ?", e) for e in item["related_event_ids"]]
        return {"research": item, "events": [e for e in events if e],
                "history": self.q("SELECT research_id, status, created_at, json_extract(findings_json, '$[0]."
                                  "verification') AS verification FROM research WHERE subject_key = ? ORDER BY "
                                  "created_at DESC", item["subject_key"])}

    # -- editorial ------------------------------------------------------------------------------------------
    def editorial_overview(self) -> dict:
        return {
            "counts": {r["status"]: r["n"] for r in self.q("SELECT status, COUNT(*) AS n FROM content_items GROUP BY 1")},
            "recent": ContentStore(self.conn).queue()[:8],
            "opportunities": [dict(o, event_ids=json.loads(o["event_ids_json"])) for o in self.q(
                "SELECT * FROM opportunities WHERE status IN ('proposed', 'selected') AND recommendation != 'no_article' "
                "ORDER BY score DESC LIMIT 12")],
            "opportunity_counts": {f"{r['recommendation']}:{r['status']}": r["n"] for r in self.q(
                "SELECT recommendation, status, COUNT(*) AS n FROM opportunities GROUP BY 1, 2")},
            "potential": self.q(
                "SELECT o.opportunity_id, o.title, o.score, o.status, e.event_id, e.start_date, e.venue_name FROM "
                "opportunities o JOIN events e ON e.event_id = json_extract(o.event_ids_json, '$[0]') WHERE "
                "o.recommendation = 'individual_article' AND o.status = 'proposed' AND e.start_date >= ? ORDER BY "
                "o.score DESC, e.start_date LIMIT 10", self.today().isoformat()),
            "schedules": self.q("SELECT schedule_id, next_run_at, enabled FROM schedules WHERE schedule_id = "
                                "'agents:cycle'"),
            "daily": self.q("SELECT workflow_type, status, created_at FROM workflows WHERE trigger = 'daily' ORDER BY "
                            "created_at DESC LIMIT 4"),
        }

    def drafts(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], []
        if f.get("status") == "processing":
            where.append("i.status IN ('drafting', 'in_review')")
        elif f.get("status"):
            where.append("i.status = ?")
            params.append(f["status"])
        if f.get("type"):
            where.append("i.content_type = ?")
            params.append(f["type"])
        if f.get("q"):
            where.append("r.headline LIKE ?")
            params.append(f"%{f['q']}%")
        rows, total = self.page(
            "SELECT i.content_id, i.content_type, i.status, i.current_revision, i.revision_cycles, i.created_at, "
            "i.updated_at, r.headline, r.author_agent, r.generation, json_array_length(r.event_ids_json) AS events, "
            "o.score, (SELECT mode FROM editorial_decisions d WHERE d.content_id = i.content_id AND d.status = i.status "
            "ORDER BY decision_id DESC LIMIT 1) AS decision_mode FROM content_items i LEFT JOIN content_revisions r ON "
            "r.content_id = i.content_id AND r.revision = "
            "i.current_revision LEFT JOIN opportunities o ON o.opportunity_id = i.opportunity_id WHERE "
            + " AND ".join(where) + " ORDER BY i.updated_at DESC", params, page)
        for r in rows:
            results = evaluate_all(self.conn, r["content_id"], self.today()) if r["status"] == "approved" else []
            r["eligible_sites"] = [x["domain"] for x in results if x["result"] == "eligible"]
            r["exception_sites"] = [x["domain"] for x in results if x["result"] == "blocked_exception"]
        return rows, total

    def draft_detail(self, content_id: str, revision: int | None = None) -> dict:
        store = ContentStore(self.conn)
        try:
            item = store.get(content_id, revision)
        except ValueError:
            raise ServiceError("unknown draft") from None
        draft = item["draft"] or {}
        rev = draft.get("revision")
        reviews = [r for r in item["reviews"] if r["revision"] == rev]
        editorial = [r for r in reviews if r["kind"] == "editorial"]
        events = self.q("SELECT event_id, COALESCE(display_title, canonical_title) AS title, start_date, start_datetime, "
                        "venue_name, official_event_url FROM events WHERE event_id IN (SELECT value FROM json_each(?))",
                        json.dumps(draft.get("event_ids", [])))
        research = []
        for research_id in draft.get("research_refs", []):
            try:
                research.append(ResearchService(self.conn).get(research_id))
            except ValueError:
                continue
        return {
            "item": item, "draft": draft, "reviews": reviews, "all_reviews": item["reviews"],
            "governance": self.governance(content_id),
            "assessment": assess_draft(self.conn, content_id, self.today()) if revision in (None, item["current_revision"])
            else None,
            "audience": self.q("SELECT s.domain, s.radius_km, COUNT(*) AS events, MAX(l.distance_km) AS max_km FROM "
                               "event_site_links l JOIN sites s ON s.site_id = l.site_id WHERE l.active = 1 AND "
                               "l.event_id IN (SELECT value FROM json_each(?)) GROUP BY s.site_id",
                               json.dumps(draft.get("event_ids", []))),
            "checks": editorial[-1]["findings"] if editorial else [],
            "editorial_review": editorial[-1] if editorial else None,
            "seo": next((r for r in reviews if r["kind"] == "seo"), None),
            "geo": next((r for r in reviews if r["kind"] == "geo"), None),
            "events": events, "research": research,
            "venues": self.q("SELECT venue_id, name, address, city FROM venues WHERE venue_id IN (SELECT value FROM "
                             "json_each(?))", json.dumps(draft.get("venue_ids", []))),
            "images": self.media({"content": content_id}, 1, per_page=50)[0],
            "revisions": self.q("SELECT revision, headline, generation, author_agent, change_note, created_at FROM "
                                "content_revisions WHERE content_id = ? ORDER BY revision DESC", content_id),
            "opportunity": self.one("SELECT * FROM opportunities WHERE opportunity_id = ?", item["opportunity_id"]),
            "decisions": self.q("SELECT occurred_at, actor, action, detail_json FROM audit_log WHERE entity_type = "
                                "'content' AND entity_id = ? ORDER BY occurred_at DESC", content_id),
        }

    def calendar(self, days: int = 28) -> list[dict]:
        start = self.today()
        end = start + timedelta(days=days - 1)
        rows = self.q(
            "SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.start_date, e.venue_name, "
            "(SELECT o.recommendation || ':' || o.status FROM opportunities o WHERE o.event_ids_json LIKE '%' || e.event_id "
            "|| '%' AND o.recommendation != 'no_article' ORDER BY o.score DESC LIMIT 1) AS opportunity, (SELECT i.status FROM "
            "content_items i JOIN content_revisions r ON r.content_id = i.content_id AND r.revision = i.current_revision "
            "WHERE r.event_ids_json LIKE '%' || e.event_id || '%' LIMIT 1) AS draft FROM events e WHERE e.start_date "
            "BETWEEN ? AND ? AND e.event_status != 'cancelled' ORDER BY e.start_date, e.start_datetime",
            start.isoformat(), end.isoformat())
        result = []
        for i in range(days):
            day = (start + timedelta(days=i)).isoformat()
            events = [r for r in rows if r["start_date"] == day]
            result.append({"date": day, "events": events,
                           "editorial": [e for e in events if e["opportunity"] or e["draft"]]})
        return result

    # -- ticket links ---------------------------------------------------------------------------------------
    def ticket_links(self) -> TicketLinks:
        return TicketLinks(self.conn, reader_factory=self.page_reader_factory, clock=self.clock)

    def tickets(self, f: dict[str, str], page: int, per_page: int = PAGE_SIZE) -> tuple[list[dict], int, dict]:
        items = self.ticket_links().candidates()
        stats = {s: 0 for s in TICKET_LABELS}
        for item in items:
            stats[item["status"]] += 1
        today = self.today().isoformat()
        if f.get("status"):
            items = [i for i in items if i["status"] == f["status"]]
        if f.get("when") == "upcoming":
            items = [i for i in items if i["event"]["start_date"] >= today and i["event"]["event_status"] != "cancelled"]
        if f.get("q"):
            q = f["q"].lower()
            items = [i for i in items if q in i["event"]["title"].lower() or q in i["url"].lower()]
        if f.get("origin") == "proposal":
            items = [i for i in items if i["review_id"]]
        elif f.get("origin") == "current":
            items = [i for i in items if i["current"]]
        return items[(page - 1) * per_page: page * per_page], len(items), stats

    def ticket_detail(self, event_id: str, key: str) -> dict:
        links = self.ticket_links()
        try:
            item = links.find(event_id, key)
        except ValueError:
            raise ServiceError("unknown ticket link") from None
        link_id = item["link"]["link_id"] if item["link"] else None
        others = [c for c in links.candidates() if c["event_id"] == event_id and c["key"] != key]
        return {"item": item, "checks": links.checks(link_id), "others": others,
                "review": self.one("SELECT * FROM review_items WHERE review_id = ?", item["review_id"])
                if item["review_id"] else None,
                "history": self.q("SELECT occurred_at, actor, action, detail_json FROM audit_log WHERE entity_type = "
                                  "'ticket_link' AND entity_id = ? ORDER BY audit_id DESC", str(link_id))
                if link_id else []}

    def ticket_check(self, event_id: str, key: str, *, actor: str) -> str:
        try:
            result = self.ticket_links().check(event_id, key, actor=actor)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        if result["outcome"] == "blocked":
            return f"Not fetched: {result['error']}"
        suggestion = TICKET_LABELS.get(result["suggested"] or "", "no suggestion")
        return f"Check recorded ({result['outcome']}); suggested status: {suggestion}. The decision is yours."

    def ticket_decide(self, event_id: str, key: str, status: str, note: str, *, actor: str) -> str:
        try:
            return self.ticket_links().decide(event_id, key, status, note, actor=actor)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None

    # -- editorial governance (Phase 6) ---------------------------------------------------------------------
    def governance(self, content_id: str) -> dict:
        store = ContentStore(self.conn)
        decisions = store.decisions(content_id)
        event_ids = [e for e in json.loads(self.scalar(
            "SELECT r.event_ids_json FROM content_items i JOIN content_revisions r ON r.content_id = i.content_id AND "
            "r.revision = i.current_revision WHERE i.content_id = ?", content_id) or "[]")
            if self.scalar("SELECT 1 FROM events WHERE event_id = ?", e)]
        return {"decisions": decisions, "summary": automatic_summary(decisions),
                "exceptions": SiteExceptions(self.conn, self.clock).list(content_id=content_id),
                "eligibility": evaluate_all(self.conn, content_id, self.today()),
                "facts": {e: event_facts(self.conn, e) for e in event_ids}}

    def member_sites(self, user: Any) -> list[dict]:
        return SiteExceptions(self.conn, self.clock).member_sites(user.username, user.role)

    def editorial_figures(self) -> dict:
        rows = self.q("SELECT i.content_id, i.status, (SELECT mode FROM editorial_decisions d WHERE d.content_id = "
                      "i.content_id AND d.status = i.status ORDER BY decision_id DESC LIMIT 1) AS mode, (SELECT "
                      "reasons_json FROM editorial_decisions d WHERE d.content_id = i.content_id ORDER BY decision_id "
                      "DESC LIMIT 1) AS reasons FROM content_items i")
        held = [r for r in rows if r["status"] == "unresolved"]
        failed = [r for r in held if "failed_check" in (r["reasons"] or "")]
        elig = eligibility_summary(self.conn, self.today())
        return {
            "auto_approved": sum(r["status"] == "approved" and r["mode"] == "automatic" for r in rows),
            "human_approved": sum(r["status"] == "approved" and r["mode"] == "human" for r in rows),
            "held": len(held), "held_failed_checks": len(failed), "held_other": len(held) - len(failed),
            "rejected": sum(r["status"] == "rejected" for r in rows),
            "revision": sum(r["status"] == "revision_requested" for r in rows),
            "processing": sum(r["status"] in ("drafting", "in_review") for r in rows),
            "eligible": elig["eligible_articles"], "exception_blocked": elig["exception_blocked_articles"],
            "total": len(rows),
        }

    def monitoring(self) -> dict:
        registry = ProviderRegistry(self.conn, env=self.env, clock=self.clock)
        return {"editorial": editorial_metrics(self.conn), "exceptions": SiteExceptions(self.conn, self.clock).metrics(),
                "providers": registry.availability(), "routes": registry.routes(),
                "provider_calls": self.q("SELECT provider, status, COUNT(*) AS n, SUM(input_tokens) AS input_tokens, "
                                         "SUM(output_tokens) AS output_tokens, SUM(estimated_cost) AS estimated, "
                                         "SUM(actual_cost) AS actual FROM provider_calls GROUP BY 1, 2"),
                "external_actions": self.scalar("SELECT COUNT(*) FROM external_actions"),
                "figures": self.editorial_figures()}

    def exceptions(self, status: str) -> list[dict]:
        rows = SiteExceptions(self.conn, self.clock).list(status=status)
        for r in rows:
            r["distribution_now"] = evaluate(self.conn, r["content_id"], dict(self.one(
                "SELECT * FROM sites WHERE site_id = ?", r["site_id"])), self.today())["result"]
        return rows

    def exception_detail(self, exception_id: str) -> dict:
        service = SiteExceptions(self.conn, self.clock)
        try:
            row = dict(service.get(int(exception_id)))
        except (ValueError, TypeError):
            raise ServiceError("unknown exception") from None
        site = self.one("SELECT * FROM sites WHERE site_id = ?", row["site_id"])
        return {"exception": row, "events": service.events(row["exception_id"]),
                "eligibility": evaluate(self.conn, row["content_id"], site, self.today()),
                "central": self.one("SELECT status FROM content_items WHERE content_id = ?", row["content_id"]),
                "headline": self.scalar("SELECT headline FROM content_revisions WHERE content_id = ? ORDER BY revision "
                                        "DESC LIMIT 1", row["content_id"])}

    def exception_request(self, content_id: str, site_id: str, data: dict[str, str], *, user: Any) -> str:
        service = SiteExceptions(self.conn, self.clock)
        if not service.may_request(user.username, user.role, site_id):
            raise ServiceError("you can only raise exceptions for sites you are a member of")
        try:
            exception_id = service.request(content_id, site_id, data.get("reason", ""), data.get("explanation", ""),
                                           data.get("severity", ""), evidence=data.get("evidence", ""),
                                           requested_by=f"user:{user.username}", via="user")
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return f"Exception #{exception_id} recorded; distribution to this site is blocked pending review"

    def exception_act(self, exception_id: str, action: str, note: str, *, user: Any) -> str:
        service = SiteExceptions(self.conn, self.clock)
        try:
            row = service.get(int(exception_id))
            side = "requester" if action in ("withdraw", "add_info") else "reviewer"
            if side == "requester" and row["requested_by"] != f"user:{user.username}" and user.role != "admin":
                raise ServiceError("only the requester or an administrator can do this")
            status = service.act(int(exception_id), action, note, actor=f"user:{user.username}", side=side)
        except ServiceError:
            raise
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return f"Exception #{exception_id}: {EXCEPTION_STATUSES[status].lower()}"

    def exception_from_service(self, token: str | None, data: dict[str, str], client: str = "") -> tuple[int, str]:
        """Internal service submission; the site comes from the token, never from the request body. Raises
        RateLimited when a per-site or per-client limit is reached."""
        service = SiteExceptions(self.conn, self.clock)
        site_id = service.site_for_token(token)
        if site_id is None:
            try:
                service.check_client_failures(client)
            except RateLimited:
                service.record_api(None, client, "limited")
                raise
            service.record_api(None, client, "unauthorized")
            raise ServiceError("invalid or revoked service token")
        try:
            service.check_site_limit(site_id)
        except RateLimited:
            service.record_api(site_id, client, "limited")
            raise
        if data.get("site_id") and data["site_id"] != site_id:
            service.record_api(site_id, client, "forbidden")
            raise ServiceError("this token may not act for another site")
        try:
            exception_id = service.request(data.get("content_id", ""), site_id, data.get("reason", ""),
                                           data.get("explanation", ""), data.get("severity", ""),
                                           evidence=data.get("evidence", ""), requested_by=f"service:{site_id}",
                                           via="service")
        except ValueError as exc:
            service.record_api(site_id, client, "invalid")
            raise ServiceError(str(exc)) from None
        service.record_api(site_id, client, "accepted")
        return exception_id, site_id

    def providers_view(self) -> dict:
        registry = ProviderRegistry(self.conn, env=self.env, clock=self.clock)
        return {"availability": registry.availability(), "routes": registry.routes(),
                "resolved": {agent: registry.resolve(agent)[1] for agent in ROLE_OF_AGENT}}

    def openai_view(self) -> dict:
        """Read-only. Reports only whether the credential variable is present, never its value."""
        from .. import ai_budget
        from ..agents import openai_provider as oa

        registry = ProviderRegistry(self.conn, env=self.env, clock=self.clock)
        profile = next((pr for pr in registry.profiles() if pr.kind == oa.KIND), None)
        state, why = oa.provider_state(self.conn, profile, self.env)
        tests = oa.smoke_tests(self.conn)
        return {"profile": profile, "state": state, "explanation": why,
                "credential_present": bool(profile and (self.env.get(profile.auth_ref or "") or "").strip()),
                "last_test": dict(tests[0]) if tests else None, "budget": ai_budget.summary(self.conn),
                "recent": [dict(r) for r in ai_budget.recent(self.conn, 15)],
                "agent_calls_authorized": ai_budget.agent_calls_authorized(self.conn),
                "routed_roles": sorted(r for r, pid in registry.routes().items()
                                       if profile and pid == profile.profile_id)}

    # -- review queue ---------------------------------------------------------------------------------------
    def _deferred(self) -> set[str]:
        now_s = iso(self.clock())
        return {r["item_key"] for r in self.q("SELECT item_key FROM review_decisions WHERE decision IN ('deferred', "
                                              "'dismissed') AND (deferred_until IS NULL OR deferred_until > ?)", now_s)}

    def review_queue(self, kind: str = "", include_deferred: bool = False) -> list[dict]:
        hidden = set() if include_deferred else self._deferred()
        items: list[dict] = []

        def add(**item: Any) -> None:
            item.setdefault("event_id", None)
            item.setdefault("venue_id", None)
            item.setdefault("content_id", None)
            items.append(item)

        for r in self.q("SELECT r.*, COALESCE(e.display_title, e.canonical_title) AS title FROM review_items r LEFT JOIN "
                        "events e ON e.event_id = r.entity_id WHERE r.status = 'pending' ORDER BY r.created_at"):
            kind_name = {"ticket_url": "ticket", "canonical_title": "title", "display_title": "title",
                         "event_status": "event_status"}.get(r["field"], "correction")
            add(key=f"review:{r['review_id']}", kind=kind_name, title=f"{r['field']} for {r['title']}",
                href=f"/events/{r['entity_id']}", reason=r["reason"], source=r["proposed_by"] or r["source_id"]
                or "source update", current=r["current_value"], proposed=r["proposed_value"],
                confidence="agent proposal" if r["proposed_by"] else "lower-priority source", created_at=r["created_at"],
                actions=("accept", "reject", "defer"), event_id=r["entity_id"] if r["entity_type"] == "event" else None)
        for d in self.q("SELECT d.*, a.canonical_title AS a, b.canonical_title AS b FROM duplicate_candidates d JOIN events "
                        "a ON a.event_id = d.event_id JOIN events b ON b.event_id = d.possible_duplicate_of WHERE d.status "
                        "= 'pending'"):
            add(key=f"duplicate:{d['candidate_id']}", kind="duplicate", title=f"{d['a']} / {d['b']}",
                href=f"/events/{d['event_id']}", reason=d["reason"], source="identity matching",
                current="two separate events", proposed="confirm as duplicate (no automatic merge)",
                confidence=f"{d['score']:.0%}", created_at=d["created_at"], actions=("accept", "reject", "defer"),
                event_id=d["event_id"])
        for v in self.q("SELECT * FROM venues WHERE verification_status = 'unverified' ORDER BY name"):
            status, label = coordinate_quality(v)
            add(key=f"venue:{v['venue_id']}", kind="venue", title=f"Verify coordinates: {v['name']}",
                href=f"/venues/{v['venue_id']}", reason=label, source=v["coordinate_source"] or "none",
                current=f"{v['latitude']:.5f}, {v['longitude']:.5f}" if v["latitude"] is not None else "no coordinates",
                proposed="confirm the position is correct" if v["latitude"] is not None else "propose a position",
                confidence=f"{v['coordinate_confidence']:.2f}" if v["coordinate_confidence"] is not None else "unknown",
                created_at=v["updated_at"], actions=("open", "accept", "reject", "defer") if v["latitude"] is not None
                else ("open", "defer"), venue_id=v["venue_id"])
        for p in self.q("SELECT p.*, v.name FROM venue_coordinate_proposals p JOIN venues v ON v.venue_id = p.venue_id "
                        "WHERE p.status = 'pending'"):
            add(key=f"proposal:{p['proposal_id']}", kind="venue", title=f"Coordinate correction: {p['name']}",
                href=f"/venues/{p['venue_id']}", reason=p["evidence"], source=p["proposed_by"],
                current=f"{p['current_latitude']}, {p['current_longitude']}",
                proposed=f"{p['latitude']:.6f}, {p['longitude']:.6f}"
                         + (f" ({p['distance_m']:.0f} m away)" if p["distance_m"] is not None else ""),
                confidence="human proposal", created_at=p["proposed_at"], actions=("open", "accept", "reject", "defer"),
                venue_id=p["venue_id"])
        for c in self.q("SELECT i.content_id, i.status, i.updated_at, r.headline, r.author_agent, json_extract("
                        "r.event_ids_json, '$[0]') AS event_id FROM content_items i JOIN content_revisions r ON "
                        "r.content_id = i.content_id AND r.revision = i.current_revision WHERE i.status = 'unresolved'"):
            reasons = json.loads(self.scalar("SELECT reasons_json FROM editorial_decisions WHERE content_id = ? ORDER BY "
                                             "decision_id DESC LIMIT 1", c["content_id"]) or "[]")
            add(key=f"draft:{c['content_id']}", kind="draft", title=c["headline"], href=f"/drafts/{c['content_id']}",
                reason="held for human review: " + ("; ".join(r["code"].replace("_", " ") for r in reasons[:3])
                                                    or "a person must decide"),
                source=c["author_agent"], current=c["status"], proposed="open the draft to decide",
                confidence="see assessment", created_at=c["updated_at"], actions=("open", "defer"),
                content_id=c["content_id"], event_id=c["event_id"])
        for m in self.conn.execute(
                "SELECT c.image_id, c.url, c.created_at, c.event_id, r.headline, c.content_id FROM image_candidates c "
                "JOIN content_items i ON i.content_id = c.content_id JOIN content_revisions r ON r.content_id = "
                "i.content_id AND r.revision = i.current_revision LEFT JOIN image_rights x ON x.image_id = c.image_id "
                f"WHERE i.status = 'approved' AND {EFFECTIVE_SQL} IN ('unknown', 'awaiting_permission', 'licensed', "
                "'public_domain', 'creative_commons', 'expired') AND " + USABLE_SQL + " = 0 AND c.suitability NOT LIKE "
                "'unsuitable%' AND c.rights_status != 'restricted'", {"today": self.today().isoformat()}):
            add(key=f"image:{m['image_id']}", kind="image", title=f"Image rights for: {m['headline']}",
                href=f"/media/{m['image_id']}", reason="no documented rights", source=m["url"], current="not usable",
                proposed="record permission or reject", confidence="none", created_at=m["created_at"],
                actions=("open", "reject", "defer"), content_id=m["content_id"], event_id=m["event_id"])
        for r in self.q("SELECT r.research_id, r.subject, r.created_at, json_extract(r.findings_json, '$[0].verification') "
                        "AS v, json_extract(r.related_event_ids_json, '$[0]') AS event_id FROM research r JOIN events e ON "
                        "e.event_id = json_extract(r.related_event_ids_json, '$[0]') WHERE r.status = 'current' AND "
                        "json_extract(r.findings_json, '$[0].verification') IN ('unverified', 'conflict') AND "
                        "e.start_date >= ?", self.today().isoformat()):
            add(key=f"research:{r['research_id']}", kind="low_confidence", title=f"Low-confidence facts: {r['subject']}",
                href=f"/research/{r['research_id']}", reason=f"research verification: {r['v']}",
                source="event-research", current=r["v"], proposed="re-verify against the official page",
                confidence=r["v"], created_at=r["created_at"], actions=("accept", "reject", "defer"),
                event_id=r["event_id"])
        items = [i for i in items if i["key"] not in hidden and (not kind or i["kind"] == kind)]
        self._prioritize(items)
        return sorted(items, key=lambda i: i["created_at"] or "")

    def _prioritize(self, items: list[dict]) -> None:
        today = self.today()
        events = {r["event_id"]: r for r in self.q(
            "SELECT e.event_id, e.start_date, e.event_status, e.venue_id, e.official_event_url, e.time_precision, "
            "(SELECT MIN(l.distance_km) FROM event_site_links l WHERE l.event_id = e.event_id AND l.active = 1) AS km, "
            "(SELECT group_concat(l.site_id) FROM event_site_links l WHERE l.event_id = e.event_id AND l.active = 1) "
            "AS sites FROM events e")}
        venue_upcoming = {r["venue_id"]: r["n"] for r in self.q(
            "SELECT venue_id, COUNT(*) AS n FROM events WHERE start_date >= ? AND event_status != 'cancelled' AND venue_id "
            "IS NOT NULL GROUP BY 1", today.isoformat())}
        venue_sites = {r["venue_id"]: r["sites"] for r in self.q(
            "SELECT e.venue_id, group_concat(DISTINCT l.site_id) AS sites FROM events e JOIN event_site_links l ON "
            "l.event_id = e.event_id AND l.active = 1 WHERE e.venue_id IS NOT NULL GROUP BY 1")}
        decided_drafts = {r["content_id"]: r for r in self.q(
            "SELECT i.content_id, r.event_ids_json FROM content_items i JOIN content_revisions r ON r.content_id = "
            "i.content_id AND r.revision = i.current_revision WHERE i.status IN ('approved', 'unresolved')")}
        draft_events = {e for d in decided_drafts.values() for e in json.loads(d["event_ids_json"])}
        notes, assignments = ReviewWorkflow(self.conn).notes(), ReviewWorkflow(self.conn).assignments()
        for item in items:
            event = events.get(item["event_id"])
            ctx: dict[str, Any] = {"kind": item["kind"]}
            if event:
                ctx["days_to_event"] = (date.fromisoformat(event["start_date"]) - today).days
                ctx["cancelled"] = event["event_status"] == "cancelled"
                ctx["distance_km"] = event["km"]
                ctx["missing"] = [name for name, missing in (("official URL", not event["official_event_url"]),
                                                             ("venue", not event["venue_id"]),
                                                             ("start time", event["time_precision"] == "date")) if missing]
                item["event_date"] = event["start_date"]
                item["site_ids"] = (event["sites"] or "").split(",")
            if item["venue_id"]:
                ctx["venue_upcoming"] = venue_upcoming.get(item["venue_id"], 0)
                item.setdefault("site_ids", (venue_sites.get(item["venue_id"]) or "").split(","))
            ctx["blocks_draft"] = (item["content_id"] in decided_drafts and item["kind"] in ("image", "draft")) or (
                item["kind"] in ("ticket", "title", "correction", "low_confidence") and item["event_id"] in draft_events)
            created = (item["created_at"] or "")[:10]
            ctx["age_days"] = (today - date.fromisoformat(created)).days if created else 0
            item["age_days"] = ctx["age_days"]
            item["priority"], item["band"], item["reasons"] = priority(ctx)
            item.setdefault("event_date", None)
            item.setdefault("site_ids", [])
            item["notes"] = notes.get(item["key"], 0)
            item["assignee"] = assignments.get(item["key"])

    def review_page(self, f: dict[str, str], page: int, per_page: int = 30) -> tuple[list[dict], int, list[dict]]:
        everything = self.review_queue(include_deferred=f.get("deferred") == "1")
        items = everything
        if f.get("kind"):
            items = [i for i in items if i["kind"] == f["kind"]]
        if f.get("band"):
            items = [i for i in items if i["band"] == f["band"]]
        if f.get("age") in ("7", "30"):
            items = [i for i in items if i["age_days"] > int(f["age"])]
        if f.get("site"):
            items = [i for i in items if f["site"] in i["site_ids"]]
        if f.get("event"):
            items = [i for i in items if i["event_id"] == f["event"]]
        if f.get("venue"):
            items = [i for i in items if i["venue_id"] == f["venue"]]
        if f.get("assigned") == "unassigned":
            items = [i for i in items if not i["assignee"]]
        elif f.get("assigned"):
            items = [i for i in items if i["assignee"] == f["assigned"]]
        if f.get("q"):
            q = f["q"].lower()
            items = [i for i in items if q in f'{i["title"]} {i["reason"]} {i["source"]} {i["proposed"]}'.lower()]
        sort = f.get("sort", "priority")
        if sort == "oldest":
            items.sort(key=lambda i: i["created_at"] or "")
        elif sort == "newest":
            items.sort(key=lambda i: i["created_at"] or "", reverse=True)
        elif sort == "event":
            items.sort(key=lambda i: (i["event_date"] is None, i["event_date"] or ""))
        else:
            items.sort(key=lambda i: (-i["priority"], i["created_at"] or ""))
        return items[(page - 1) * per_page: page * per_page], len(items), everything

    def queue_health(self) -> dict:
        items = self.review_queue()
        deferred = len(self.review_queue(include_deferred=True)) - len(items)
        now_day = self.today()
        ages = [i["age_days"] for i in items]
        by_kind: dict[str, int] = {}
        for i in items:
            by_kind[i["kind"]] = by_kind.get(i["kind"], 0) + 1
        oldest = min(items, key=lambda i: i["created_at"] or "9999") if items else None
        approaching = [i for i in items if i["event_date"] and 0 <= (date.fromisoformat(i["event_date"]) - now_day).days <= 7]
        blocked = {i["content_id"] for i in items if i["kind"] in ("image", "draft") and i["content_id"]}
        blocked |= {r["content_id"] for r in self.q(
            "SELECT i.content_id FROM content_items i JOIN content_revisions r ON r.content_id = i.content_id AND "
            "r.revision = i.current_revision, json_each(r.event_ids_json) j WHERE i.status IN ('approved', 'unresolved', "
            "'in_review') AND j.value IN (SELECT value FROM json_each(?))",
            json.dumps([i["event_id"] for i in items if i["kind"] in ("ticket", "title", "correction", "low_confidence")
                        and i["event_id"]]))}
        return {"open": len(items), "deferred": deferred, "by_kind": by_kind,
                "by_band": {b: sum(i["band"] == b for i in items) for b in ("high", "medium", "low")},
                "oldest": oldest, "average_age_days": round(sum(ages) / len(ages), 1) if ages else 0,
                "approaching": sorted(approaching, key=lambda i: i["event_date"]),
                "blocked_drafts": self.q("SELECT i.content_id, i.status, r.headline FROM content_items i JOIN "
                                         "content_revisions r ON r.content_id = i.content_id AND r.revision = "
                                         "i.current_revision WHERE i.content_id IN (SELECT value FROM json_each(?))",
                                         json.dumps(sorted(blocked))),
                "throughput": ReviewWorkflow(self.conn, self.clock).throughput(now_day),
                "reopenable": ReviewWorkflow(self.conn, self.clock).reopenable(30)}

    def review_item(self, key: str) -> dict:
        found_item = next((i for i in self.review_queue(include_deferred=True) if i["key"] == key), None)
        workflow = ReviewWorkflow(self.conn, self.clock)
        current = self.one("SELECT * FROM review_decisions WHERE item_key = ?", key)
        reopenable = any(r["key"] == key for r in workflow.reopenable(1000))
        if found_item is None and current is None and not reopenable:
            raise ServiceError("unknown review item")
        return {"key": key, "item": found_item, "decision": current, "history": workflow.history(key),
                "reopenable": reopenable,
                "users": self.q("SELECT username, display_name FROM web_users WHERE disabled = 0 ORDER BY username")}

    def review_note(self, key: str, note: str, *, actor: str) -> str:
        try:
            ReviewWorkflow(self.conn, self.clock).add_note(key, note, actor=actor)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return "Note added"

    def review_assign(self, key: str, assignee: str, *, actor: str) -> str:
        try:
            return ReviewWorkflow(self.conn, self.clock).assign(key, assignee, actor=actor)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None

    def review_reopen(self, key: str, note: str, *, actor: str) -> str:
        try:
            return ReviewWorkflow(self.conn, self.clock).reopen(key, note, actor=actor)
        except ValueError as exc:
            raise ServiceError(str(exc)) from None

    def review_decide(self, key: str, action: str, note: str, *, actor: str) -> str:
        kind, _, ref = key.partition(":")
        note = note.strip()[:1000]
        if action not in ("accept", "reject", "defer"):
            raise ServiceError("unknown action")
        if action == "defer":
            until = iso(self.clock() + timedelta(days=7))
            self._record_decision(key, kind, "deferred", note, actor, until)
            return "Deferred for 7 days"
        try:
            if kind == "review":
                ReviewQueue(self.conn).resolve(int(ref), accept=action == "accept", actor=actor, note=note,
                                               now=self.clock())
                self.ticket_links().record_queue_decision(int(ref), action == "accept", note, actor=actor)
            elif kind == "proposal":
                self.proposal_decide(ref, action == "accept", note, actor=actor)
            elif kind == "duplicate":
                EventStore(self.conn).resolve_duplicate(int(ref), confirmed=action == "accept", actor=actor, note=note,
                                                        now=self.clock())
            elif kind == "venue":
                if not note:
                    raise ServiceError("describe how you checked the position")
                venues = VenueRegistry(self.conn)
                (venues.mark_verified if action == "accept" else venues.mark_disputed)(ref, actor=actor, reason=note,
                                                                                         now=self.clock())
            elif kind == "image":
                if action == "accept":
                    raise ServiceError("record the licence details on the image page")
                self.image_rights(ref, {"status": "rejected", "note": note or "rejected in the review queue"}, actor=actor)
            elif kind == "research":
                if action == "accept":
                    event_id = self.scalar("SELECT json_extract(related_event_ids_json, '$[0]') FROM research WHERE "
                                           "research_id = ?", ref)
                    self.request_verification(event_id, actor=actor)
                self._record_decision(key, kind, "accepted" if action == "accept" else "dismissed", note, actor, None)
                return "Re-verification requested" if action == "accept" else "Dismissed"
            elif kind == "draft":
                raise ServiceError("open the draft to decide")
            else:
                raise ServiceError("unknown review item")
        except (ValueError, OrchestratorError) as exc:
            raise ServiceError(str(exc)) from None
        self._record_decision(key, kind, "accepted" if action == "accept" else "rejected", note, actor, None)
        return "Accepted" if action == "accept" else "Rejected"

    def _record_decision(self, key: str, kind: str, decision: str, note: str, actor: str, until: str | None) -> None:
        ReviewWorkflow(self.conn, self.clock).record_decision(key, kind, decision, note, actor, until)

    # -- media ----------------------------------------------------------------------------------------------
    def media(self, f: dict[str, str], page: int, per_page: int = 24) -> tuple[list[dict], int]:
        where, params = ["1 = 1"], {"today": self.today().isoformat()}
        if f.get("status"):
            where.append("rights = :status")
            params["status"] = f["status"]
        if f.get("content"):
            where.append("content_id = :content")
            params["content"] = f["content"]
        if f.get("usable") == "1":
            where.append("usable = 1")
        elif f.get("usable") == "0":
            where.append("usable = 0")
        sql = ("SELECT * FROM (SELECT c.*, " + EFFECTIVE_SQL + " AS rights, x.status AS recorded_status, x.license AS "
               "human_license, x.attribution AS human_attribution, x.evidence, x.valid_until, x.decided_by, x.decided_at, "
               "x.note AS rights_note, x.rights_holder, x.license_url, x.permission_reference, x.checked_at, "
               "x.permission_contact, r.headline, i.status AS content_status, COALESCE(e.display_title, "
               "e.canonical_title) AS event_title, t.agent_id, " + USABLE_SQL + " AS usable "
               "FROM image_candidates c LEFT JOIN image_rights x ON x.image_id = c.image_id LEFT JOIN content_items i ON "
               "i.content_id = c.content_id LEFT JOIN content_revisions r ON r.content_id = i.content_id AND r.revision = "
               "i.current_revision LEFT JOIN events e ON e.event_id = c.event_id LEFT JOIN agent_tasks t ON t.task_id = "
               "c.task_id) WHERE " + " AND ".join(where) + " ORDER BY created_at DESC")
        total = self.conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
        rows = [dict(r) for r in self.conn.execute(f"{sql} LIMIT :limit OFFSET :offset",
                                                   {**params, "limit": per_page, "offset": (page - 1) * per_page})]
        for r in rows:
            size = re.search(r"(\d{3,4})x(\d{3,4})", r["url"])
            r["resolution"] = f"{size.group(1)}×{size.group(2)} (from file name)" if size else "unknown (not downloaded)"
        return rows, total

    def media_detail(self, image_id: str) -> dict:
        rows = [r for r in self.media({}, 1, per_page=100000)[0] if r["image_id"] == image_id]
        if not rows:
            raise ServiceError("unknown image")
        return {"image": rows[0], "rights_history": MediaRights(self.conn).history(image_id),
                "history": self.q("SELECT occurred_at, actor, action, detail_json FROM audit_log WHERE "
                                  "entity_type = 'image' AND entity_id = ? ORDER BY audit_id DESC", image_id)}

    def rights_summary(self) -> dict[str, int]:
        return {r["rights"]: r["n"] for r in self.conn.execute(
            f"SELECT {EFFECTIVE_SQL} AS rights, COUNT(*) AS n FROM image_candidates c LEFT JOIN image_rights x ON "
            "x.image_id = c.image_id GROUP BY 1", {"today": self.today().isoformat()})}

    def rights_readiness(self) -> dict[str, int]:
        return MediaRights(self.conn).readiness(self.today())

    def image_rights(self, image_id: str, data: dict[str, str], *, actor: str) -> None:
        try:
            MediaRights(self.conn).record(image_id, data, actor=actor, now=self.clock())
        except ValueError as exc:
            raise ServiceError(str(exc)) from None

    # -- operations -----------------------------------------------------------------------------------------
    def scheduler_view(self) -> dict:
        health = Scheduler(self.conn).watchdog(now=self.clock())
        task = None
        if self.task_query is not None:
            try:
                task = self.task_query()
            except Exception as exc:  # the task may not be installed
                task = {"error": str(exc)[:300]}
        return {
            "windows_task": task,
            "watchdog": asdict(health),
            "schedules": self.q("SELECT * FROM schedules ORDER BY schedule_id"),
            "runs": self.q("SELECT * FROM operation_runs ORDER BY started_at DESC LIMIT 25"),
            "failed_jobs": self.q("SELECT job_id, job_type, attempts, last_error, updated_at FROM jobs WHERE state = "
                                  "'failed' ORDER BY updated_at DESC LIMIT 25"),
            "queue": {r["job_type"] + ":" + r["state"]: r["n"] for r in self.q(
                "SELECT job_type, state, COUNT(*) AS n FROM jobs WHERE state IN ('queued', 'running', 'failed') GROUP BY "
                "1, 2")},
        }

    def logs(self, f: dict[str, str], page: int) -> tuple[list[dict], int]:
        sql = (
            "SELECT occurred_at AS at, 'audit' AS component, CASE WHEN action LIKE '%fail%' OR action LIKE '%reject%' THEN "
            "'warning' ELSE 'info' END AS severity, actor, action AS event, entity_type || ':' || entity_id AS ref, "
            "detail_json AS detail, NULL AS task_id, CASE WHEN actor LIKE 'agent:%' THEN substr(actor, 7) END AS agent, "
            "NULL AS source FROM audit_log "
            "UNION ALL SELECT r.started_at, 'agent', CASE WHEN r.status IN ('failed', 'denied') THEN 'error' WHEN r.status = "
            "'waiting' THEN 'warning' ELSE 'info' END, r.agent_id, 'run ' || r.status, 'task:' || r.task_id, "
            "COALESCE(NULLIF(r.error, ''), r.decision), r.task_id, r.agent_id, NULL FROM agent_runs r "
            "UNION ALL SELECT started_at, 'source', CASE status WHEN 'failed' THEN 'error' WHEN 'partial' THEN 'warning' "
            "ELSE 'info' END, source_id, 'scrape ' || status, 'source:' || source_id, 'created ' || created || ', updated ' "
            "|| updated || ', errors ' || json_array_length(errors_json), NULL, NULL, source_id FROM source_runs "
            "UNION ALL SELECT started_at, 'scheduler', CASE status WHEN 'failed' THEN 'error' WHEN 'skipped' THEN 'warning' "
            "ELSE 'info' END, host, 'run ' || status, 'run:' || run_id, COALESCE(NULLIF(error, ''), jobs_json), NULL, NULL, "
            "NULL FROM operation_runs "
            "UNION ALL SELECT created_at, 'tool', CASE status WHEN 'denied' THEN 'error' ELSE 'warning' END, agent_id, "
            "tool || ' ' || status, 'run:' || run_id, error, NULL, agent_id, NULL FROM tool_calls WHERE status != 'ok' "
            "UNION ALL SELECT last_seen_at, 'alert', severity, 'watchdog', alert_key, 'alert:' || alert_key, message, NULL, "
            "NULL, NULL FROM alerts")
        where, params = ["1 = 1"], []
        for key, column in (("component", "component"), ("severity", "severity"), ("agent", "agent"),
                            ("source", "source"), ("task", "task_id")):
            if f.get(key):
                where.append(f"{column} = ?")
                params.append(f[key])
        if f.get("from"):
            where.append("at >= ?")
            params.append(f["from"])
        if f.get("to"):
            where.append("at <= ?")
            params.append(f["to"] + "T23:59:59+99:99")
        if f.get("q"):
            where.append("(event LIKE ? OR detail LIKE ? OR ref LIKE ?)")
            params += [f"%{f['q']}%"] * 3
        rows, total = self.page(f"SELECT * FROM ({sql}) WHERE {' AND '.join(where)} ORDER BY at DESC", params, page, 50)
        for r in rows:
            r["detail"] = redact(str(r["detail"] or ""))[:500]
        return rows, total

    def log_file(self, search: str = "", lines: int = 200) -> list[str]:
        path = self.settings.logs / "event-universe.log"
        if not path.exists():
            return []
        with path.open(encoding="utf-8", errors="replace") as handle:
            tail = handle.readlines()[-5000:]
        selected = [redact(line.rstrip()) for line in tail if line.strip() and search.lower() in line.lower()]
        return selected[-lines:]

    def backups(self) -> list[dict]:
        folder = self.settings.backups
        if not folder.exists():
            return []
        files = sorted(folder.glob("*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [{"name": p.name, "size_mb": round(p.stat().st_size / 1e6, 2),
                 "created": iso(datetime.fromtimestamp(p.stat().st_mtime).astimezone())} for p in files]

    def create_backup(self, *, actor: str) -> str:
        name = backup.create(self.conn, self.settings.backups, clock=self.clock).name
        with transaction(self.conn):
            audit.record(self.conn, actor, "backup.created", "backup", name, {}, self.clock())
        return name

    def sites(self) -> list[dict]:
        rows = []
        for site in SiteRegistry(self.conn).list():
            rows.append({**asdict(site), "events": self.scalar(
                "SELECT COUNT(*) FROM event_site_links WHERE site_id = ? AND active = 1", site.site_id),
                "history": self.q("SELECT version, actor, change_json, changed_at FROM site_changes WHERE site_id = ? "
                                  "ORDER BY change_id DESC LIMIT 5", site.site_id)})
        return rows

    def settings_view(self) -> dict:
        settings = AgentSettings(self.conn).all()
        changes = self.q("SELECT key, updated_at, updated_by FROM agent_settings")
        return {"values": settings, "defaults": DEFAULTS, "changes": {c["key"]: c for c in changes},
                "schedules": self.q("SELECT schedule_id, interval_seconds, enabled FROM schedules ORDER BY schedule_id"),
                "provider": self.provider_health(), "shadow_mode": self.settings.shadow_mode,
                "database": str(self.db_path),
                "history": self.q("SELECT occurred_at, actor, entity_id, detail_json FROM audit_log WHERE action IN "
                                  "('settings.changed', 'scheduler.paused', 'scheduler.resumed') ORDER BY occurred_at "
                                  "DESC LIMIT 20")}

    # -- commands -------------------------------------------------------------------------------------------
    def _orchestrator(self) -> Orchestrator:
        return Orchestrator(self.conn, env={}, clock=self.clock, worker_id="control-center")

    def request_verification(self, event_id: str, *, actor: str) -> str:
        if not self.one("SELECT 1 FROM events WHERE event_id = ?", event_id):
            raise ServiceError("unknown event")
        try:
            workflow_id, _ = self._orchestrator().start_workflow(
                "event_intake", "event", event_id, subject_hash=f"manual:{iso(self.clock())}",
                trigger=f"manual:{actor}", force_research=True)
        except OrchestratorError as exc:
            raise ServiceError(str(exc)) from None
        status = self.scalar("SELECT status FROM workflows WHERE workflow_id = ?", workflow_id)
        summary = json.loads(self.scalar("SELECT summary_json FROM workflows WHERE workflow_id = ?", workflow_id))
        if summary.get("skipped"):
            raise ServiceError(f"not verified: {summary['skipped']}")
        return f"Verification queued (workflow {workflow_id[:8]}, {status}); agents run it on the next cycle"

    def propose_correction(self, event_id: str, field: str, value: str, reason: str, *, actor: str) -> str:
        if field not in REVIEWABLE_FIELDS:
            raise ServiceError("this field cannot be corrected through review")
        value, reason = value.strip()[:500], reason.strip()[:500]
        if not value or not reason:
            raise ServiceError("value and reason are required")
        event = self.one("SELECT * FROM events WHERE event_id = ?", event_id)
        if event is None:
            raise ServiceError("unknown event")
        with transaction(self.conn):
            created = flag(self.conn, "event", event_id, field, event.get(field), value, source_id=None,
                           reason=f"{reason} (proposed by {actor})", now=self.clock())
            if created:
                self.conn.execute("UPDATE review_items SET proposed_by = ? WHERE review_id = last_insert_rowid()", (actor,))
                audit.record(self.conn, actor, "event.proposed", "event", event_id, {"field": field, "value": value})
        return "Correction added to the review queue" if created else "The same proposal is already pending"

    def flag_duplicate(self, event_id: str, other_id: str, reason: str, *, actor: str) -> str:
        try:
            EventStore(self.conn).flag_duplicate(event_id, other_id.strip(), actor=actor, reason=reason, now=self.clock())
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return "Duplicate candidate added to the review queue"

    def mark_for_review(self, event_id: str, reason: str, *, actor: str) -> str:
        if not reason.strip():
            raise ServiceError("a reason is required")
        try:
            EventStore(self.conn).transition(event_id, "pending_verification", actor=actor, reason=reason.strip()[:300],
                                             now=self.clock())
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return "Event marked as pending verification"

    def venue_action(self, venue_id: str, action: str, data: dict[str, str], *, actor: str) -> str:
        venues = VenueRegistry(self.conn)
        reason = (data.get("reason") or "").strip()[:500]
        try:
            if action == "verify":
                venues.mark_verified(venue_id, actor=actor, reason=reason, now=self.clock())
                return "Coordinates verified"
            if action == "dispute":
                venues.mark_disputed(venue_id, actor=actor, reason=reason, now=self.clock())
                return "Coordinates rejected; the venue is marked disputed"
            if action == "address":
                venues.update_address(venue_id, address=data.get("address"), postal_code=data.get("postal_code"),
                                      city=data.get("city"), actor=actor, reason=reason, now=self.clock())
                return "Address updated; re-geocode or verify the coordinates separately"
            if action == "propose":
                VenueQuality(self.conn).propose(venue_id, data.get("latitude"), data.get("longitude"),
                                                data.get("evidence") or reason, actor=actor, now=self.clock())
                return "Correction proposed; it changes nothing until it is accepted"
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        raise ServiceError("unknown action")

    def proposal_decide(self, proposal_id: str, accept: bool, note: str, *, actor: str) -> tuple[str, str]:
        try:
            proposal = VenueQuality(self.conn).decide(int(proposal_id), accept=accept, actor=actor, note=note,
                                                      now=self.clock())
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return ("Proposal accepted; the new position stays unverified until someone confirms it" if accept
                else "Proposal rejected"), proposal["venue_id"]

    def source_set_active(self, source_id: str, active: bool, *, actor: str) -> str:
        if not self.one("SELECT 1 FROM event_sources WHERE source_id = ?", source_id):
            raise ServiceError("unknown source")
        with transaction(self.conn):
            self.conn.execute("UPDATE event_sources SET active = ?, updated_at = ? WHERE source_id = ?",
                              (int(active), iso(self.clock()), source_id))
            if self.one("SELECT 1 FROM schedules WHERE schedule_id = ?", f"ingest:{source_id}"):
                Scheduler(self.conn).set_enabled(f"ingest:{source_id}", active, now=self.clock())
            audit.record(self.conn, actor, "source.enabled" if active else "source.disabled", "source", source_id, {})
        return "Source enabled" if active else "Source disabled"

    def source_run(self, source_id: str, *, actor: str) -> str:
        """Queue a run for the existing worker: same ingestion engine, lock and rate limits as scheduled runs."""
        if source_id not in available_sources(self.conn):
            raise ServiceError("this source has no scraper")
        if not self.scalar("SELECT active FROM event_sources WHERE source_id = ?", source_id):
            raise ServiceError("enable the source first")
        if self.scalar("SELECT COUNT(*) FROM jobs WHERE job_type = ? AND state IN ('queued', 'running') AND json_extract("
                       "payload_json, '$.source_id') = ?", INGEST_JOB, source_id):
            raise ServiceError("a run for this source is already queued")
        JobQueue(self.conn).enqueue(INGEST_JOB, {"source_id": source_id}, f"manual:{source_id}:{iso(self.clock())}",
                                    now=self.clock())
        with transaction(self.conn):
            audit.record(self.conn, actor, "source.run_requested", "source", source_id, {})
        return "Run queued; the scheduler executes it on its next cycle (or use Run scheduler now)"

    def agent_action(self, agent_id: str, action: str, data: dict[str, str], *, actor: str) -> str:
        registry = AgentRegistry(self.conn)
        try:
            if action in ("enable", "disable"):
                registry.set_enabled(agent_id, action == "enable", actor=actor, now=self.clock())
                return f"Agent {action}d"
            if action == "activate":
                registry.activate(agent_id, int(data.get("version", "0")), actor=actor, now=self.clock())
                return f"Version {data.get('version')} is now active"
            if action == "instructions":
                version = registry.update_instructions(agent_id, data.get("instructions", ""), actor=actor,
                                                       now=self.clock())
                return f"Instructions saved as version {version}"
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        raise ServiceError("unknown action")

    def task_action(self, task_id: str, action: str, *, actor: str) -> str:
        orchestrator = self._orchestrator()
        try:
            getattr(orchestrator, f"{action}_task")(task_id, actor=actor)
        except (OrchestratorError, AttributeError) as exc:
            raise ServiceError(str(exc) if isinstance(exc, OrchestratorError) else "unknown action") from None
        return {"cancel": "Task cancelled", "retry": "Task queued for retry", "approve": "Task approved"}[action]

    def agents_paused(self) -> bool:
        return not self.scalar("SELECT enabled FROM schedules WHERE schedule_id = 'agents:cycle'")

    def set_agents_paused(self, paused: bool, *, actor: str) -> str:
        if not self.one("SELECT 1 FROM schedules WHERE schedule_id = 'agents:cycle'"):
            raise ServiceError("the agent schedule does not exist (python -m event_universe agents schedule)")
        with transaction(self.conn):
            Scheduler(self.conn).set_enabled("agents:cycle", not paused, now=self.clock())
            audit.record(self.conn, actor, "agents.paused" if paused else "agents.resumed", "schedule", "agents:cycle", {})
        return "Queued agent work paused" if paused else "Agent work resumed"

    def draft_decide(self, content_id: str, decision: str, note: str, *, actor: str) -> str:
        try:
            if decision == "reopen":
                ContentStore(self.conn).reopen(content_id, actor=actor, note=note.strip()[:1000], now=self.clock())
                return "Draft reopened for review; a new human decision is required"
            if decision == "revise":
                self._orchestrator().request_revision(content_id, note.strip(), actor=actor, now=self.clock())
                return "Revision requested; journalist, SEO, GEO and Editor-in-Chief run on the next agent cycle"
            status = ContentStore(self.conn).human_decide(content_id, decision, actor=actor, note=note.strip()[:1000],
                                                          now=self.clock())
        except (ValueError, OrchestratorError) as exc:
            raise ServiceError(str(exc)) from None
        return {"approved": "Draft approved (not published)", "rejected": "Draft rejected",
                "unresolved": "Draft held for more information"}[status]

    def scheduler_action(self, action: str, *, actor: str) -> str:
        scheduler = Scheduler(self.conn)
        if action in ("pause", "resume"):
            with transaction(self.conn):
                scheduler.set_paused(action == "pause", now=self.clock())
                audit.record(self.conn, actor, f"control_center.scheduler_{action}", "scheduler", "1", {}, self.clock())
            return "Scheduler paused" if action == "pause" else "Scheduler resumed"
        if action == "diagnose":
            alerts = operations.evaluate_alerts(self.conn, scheduler, {INGEST_JOB, "agent_cycle", *NOTIFICATION_JOBS},
                                                now=self.clock())
            return f"Diagnostics complete: {len(alerts)} active alert(s)"
        if action == "trigger":
            if self.task_run is None:
                raise ServiceError("the Windows task cannot be started from this process")
            try:
                self.task_run()
            except Exception as exc:  # TaskError or OS errors; never runs arbitrary commands
                raise ServiceError(f"could not start the scheduled task: {exc}") from None
            with transaction(self.conn):
                audit.record(self.conn, actor, "scheduler.triggered", "schedule", "windows-task", {})
            return "Scheduled task started; refresh in a minute"
        raise ServiceError("unknown action")

    def publish_site(self, domain: str, *, replace: bool = False) -> str:
        """Cloudflare DNS and Tunnel for a site. Failures are reported in the message: the site stays as saved.
        ``replace`` moves a domain that points at another host today (go-live; old records are backed up)."""
        config = hosting.CloudflareConfig.from_env(self.env, self.settings.backup_dir)
        if config is None:
            return "domæne ikke sat op i Cloudflare (Ikke tilsluttet)"
        try:
            lines = hosting.publish_domain(domain, config, backup_dir=self.settings.backups, replace=replace)
        except hosting.HostingError as exc:
            return f"Cloudflare-fejl: {exc}"
        return "Cloudflare: " + "; ".join(lines)

    def site_action(self, action: str, data: dict[str, str], *, actor: str) -> str:
        registry = SiteRegistry(self.conn)

        def number(name: str) -> float | None:
            raw = (data.get(name) or "").strip().replace(",", ".")
            if not raw:
                return None
            try:
                return float(raw)
            except ValueError:
                raise ServiceError(f"{name} must be a number") from None

        try:
            if action == "add":
                values = [number(k) for k in ("latitude", "longitude", "radius_km")]
                if None in values:
                    raise ServiceError("domain, latitude, longitude and radius are required")
                site = registry.add(data.get("domain", ""), *values, active=data.get("active") == "1", actor=actor,
                                    now=self.clock())
                if site.active:
                    return f"Site {site.domain} added; {self.publish_site(site.domain)}"
                return f"Site {site.domain} added"
            site_ref = data.get("site_id", "")
            if action == "update":
                current = registry.resolve(site_ref)
                values = [number(k) for k in ("latitude", "longitude", "radius_km")]
                geography.apply(self.conn, current.site_id,
                                *(old if new is None else new for old, new in zip(
                                    (current.latitude, current.longitude, current.radius_km), values)),
                                expected_version=current.version, actor=actor, clock=self.clock)
                return f"Site {current.domain} updated; distribution recalculated"
            if action in ("enable", "disable"):
                site = registry.set_active(site_ref, action == "enable", actor=actor, now=self.clock())
                if action == "enable":
                    return f"Site {site.domain} enabled; {self.publish_site(site.domain)}"
                return f"Site {site.domain} disabled"
            if action == "publish":
                return self.publish_site(registry.resolve(site_ref).domain)
        except ServiceError:
            raise
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        raise ServiceError("unknown action")

    def set_setting(self, key: str, value: str, *, actor: str) -> str:
        if key not in DEFAULTS:
            raise ServiceError("unknown setting")
        try:
            AgentSettings(self.conn).set(key, json.loads(value.strip()), actor=actor, now=self.clock())
        except (ValueError, TypeError) as exc:
            raise ServiceError(f"invalid value for {key}: {exc}") from None
        return f"{key} updated"

    def set_schedule_interval(self, schedule_id: str, minutes: str, *, actor: str) -> str:
        try:
            value = int(minutes)
        except ValueError:
            raise ServiceError("interval must be a whole number of minutes") from None
        if not 5 <= value <= 10080:
            raise ServiceError("interval must be between 5 minutes and 7 days")
        try:
            with transaction(self.conn):
                Scheduler(self.conn).set_interval(schedule_id, timedelta(minutes=value), now=self.clock())
                audit.record(self.conn, actor, "schedule.interval", "schedule", schedule_id, {"minutes": value})
        except ValueError as exc:
            raise ServiceError(str(exc)) from None
        return f"{schedule_id} now runs every {value} minutes"
