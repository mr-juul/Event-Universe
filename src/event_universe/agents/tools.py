"""Central tool registry. Agents reach data only through tools; every call is permission-checked against the
agent's role, limited, and logged in tool_calls (including denied calls). No tool publishes, runs shell
commands, reads local files or writes canonical event data directly."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from .. import audit
from ..db import iso, transaction
from ..review import REVIEWABLE_FIELDS, flag
from .editorial import ContentStore, editorial_checks, fact_bundle, geo_analysis, seo_analysis
from .knowledge import KnowledgeStore
from .permissions import TOOL_PERMISSIONS
from .registry import AgentDefinition
from .research import ResearchService
from .settings import AgentSettings
from .web import PageReader, WebError

REVIEW_KIND_BY_AGENT = {"seo": "seo", "geo": "geo", "image-research": "image", "editor-in-chief": "editorial"}


class ToolDenied(PermissionError):
    pass


class ToolLimitReached(RuntimeError):
    pass


class ToolError(ValueError):
    pass


@dataclass
class ToolEnv:
    conn: sqlite3.Connection
    now: datetime
    agent_id: str
    task_id: str
    workflow_id: str
    run_id: str
    page_reader: Callable[[], PageReader]

    @property
    def research(self) -> ResearchService:
        return ResearchService(self.conn)

    @property
    def knowledge(self) -> KnowledgeStore:
        return KnowledgeStore(self.conn)

    @property
    def content(self) -> ContentStore:
        return ContentStore(self.conn)

    @property
    def settings(self) -> AgentSettings:
        return AgentSettings(self.conn)

    def provenance(self, **extra: Any) -> dict:
        return {"agent": self.agent_id, "task": self.task_id, "run": self.run_id, "workflow": self.workflow_id,
                "at": iso(self.now), **extra}


TOOLS: dict[str, Callable[..., Any]] = {}


def tool(name: str) -> Callable:
    def register(func: Callable) -> Callable:
        if name not in TOOL_PERMISSIONS:
            raise RuntimeError(f"tool {name} has no permission mapping")
        TOOLS[name] = func
        return func
    return register


def _event(conn: sqlite3.Connection, event_id: str) -> dict:
    row = conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
    if row is None:
        raise ToolError(f"unknown event {event_id}")
    return dict(row)


@tool("event.get")
def event_get(env: ToolEnv, event_id: str) -> dict:
    event = _event(env.conn, event_id)
    link = env.conn.execute("SELECT s.domain, s.latitude, s.longitude, l.distance_km FROM event_site_links l "
                            "JOIN sites s ON s.site_id = l.site_id WHERE l.event_id = ? AND l.active = 1 "
                            "ORDER BY l.distance_km LIMIT 1", (event_id,)).fetchone()
    event["site"] = dict(link) if link else None
    return event


@tool("event.sources")
def event_sources(env: ToolEnv, event_id: str) -> list[dict]:
    rows = env.conn.execute(
        "SELECT r.source_id, r.external_id, r.source_url, r.last_seen_at, r.source_title, s.kind, s.trust_rank, "
        "s.editorial, s.base_url, json_extract(r.payload_json, '$.fields') AS fields FROM event_source_records r "
        "JOIN event_sources s ON s.source_id = r.source_id WHERE r.event_id = ? ORDER BY s.trust_rank DESC",
        (event_id,)).fetchall()
    return [{**dict(r), "fields": json.loads(r["fields"] or "{}")} for r in rows]


@tool("event.list_upcoming")
def event_list_upcoming(env: ToolEnv, days: int = 45, venue_id: str | None = None, limit: int = 500,
                        start_from: str | None = None, start_to: str | None = None, title_key: str | None = None,
                        title_contains: list[str] | None = None) -> list[dict]:
    """Narrowing filters run in SQL so a busy database is never truncated at ``limit`` before the agent filters.
    Title filters match the normalised canonical title; events with an editorial display title are always
    returned so the agent can compare that title itself."""
    today = env.now.date()
    sql = ("SELECT e.*, (SELECT COUNT(*) FROM event_site_links l WHERE l.event_id = e.event_id AND l.active = 1) "
           "AS site_links, (SELECT COUNT(*) FROM event_source_records r WHERE r.event_id = e.event_id) AS sources "
           "FROM events e WHERE e.event_status != 'cancelled' AND e.start_date BETWEEN ? AND ?")
    first, last = today.isoformat(), (today + timedelta(days=days)).isoformat()
    params: list[Any] = [max(first, start_from or first), min(last, start_to or last)]
    if venue_id:
        sql += " AND e.venue_id = ?"
        params.append(venue_id)
    if title_key is not None:
        sql += " AND (e.normalized_title = ? OR e.display_title IS NOT NULL)"
        params.append(title_key)
    if title_contains is not None:
        keys = [k for k in title_contains if k]
        if not keys:
            return []
        sql += " AND (" + " OR ".join("instr(e.normalized_title, ?) > 0" for _ in keys) + \
            " OR e.display_title IS NOT NULL)"
        params.extend(keys)
    return [dict(r) for r in env.conn.execute(sql + " ORDER BY e.start_date, e.start_datetime LIMIT ?",
                                               (*params, min(limit, 5000)))]


@tool("event.activity")
def event_activity(env: ToolEnv, days: int = 7) -> dict:
    now = env.now
    def count(start: datetime, end: datetime) -> list[dict]:
        return [dict(r) for r in env.conn.execute(
            "SELECT primary_source_id AS source, COUNT(*) AS created FROM events WHERE created_at >= ? AND created_at < ? "
            "GROUP BY primary_source_id", (iso(start), iso(end)))]
    return {"window_days": days, "recent": count(now - timedelta(days=days), now),
            "previous": count(now - timedelta(days=2 * days), now - timedelta(days=days))}


@tool("event.propose_update")
def event_propose_update(env: ToolEnv, event_id: str, field: str, value: Any, reason: str) -> dict:
    """Never applies a change: it lands in the existing review queue for a person to accept or reject."""
    if field not in REVIEWABLE_FIELDS:
        raise ToolError(f"{field} cannot be proposed; reviewable fields are {REVIEWABLE_FIELDS}")
    event = _event(env.conn, event_id)
    if event.get(field) == value:
        return {"created": False, "reason": "value already current"}
    with transaction(env.conn):
        created = flag(env.conn, "event", event_id, field, event.get(field), value, source_id=None,
                       reason=f"{reason} (proposed by {env.agent_id}, task {env.task_id})", now=env.now)
        if created:
            env.conn.execute("UPDATE review_items SET proposed_by = ? WHERE review_id = last_insert_rowid()",
                             (f"agent:{env.agent_id}",))
            audit.record(env.conn, f"agent:{env.agent_id}", "event.proposed", "event", event_id,
                         {"field": field, "value": value, "task": env.task_id}, env.now)
    return {"created": created, "field": field}


@tool("venue.get")
def venue_get(env: ToolEnv, venue_id: str) -> dict:
    row = env.conn.execute("SELECT * FROM venues WHERE venue_id = ?", (venue_id,)).fetchone()
    if row is None:
        raise ToolError(f"unknown venue {venue_id}")
    return dict(row)


@tool("source.list")
def source_list(env: ToolEnv) -> list[dict]:
    return [dict(r) for r in env.conn.execute("SELECT source_id, name, kind, trust_rank, editorial, active, base_url "
                                              "FROM event_sources ORDER BY source_id")]


@tool("web.read_page")
def web_read_page(env: ToolEnv, url: str) -> dict:
    try:
        page = env.page_reader().read(url)
    except WebError as exc:
        raise ToolError(str(exc)) from None
    return {"url": page.url, "final_url": page.final_url, "title": page.title, "text": page.text[:12000],
            "meta": page.meta, "links": page.links[:80], "images": page.images[:20], "json_ld": page.json_ld,
            "license_links": page.license_links, "content_hash": page.content_hash, "fetched_at": iso(page.fetched_at)}


@tool("research.find")
def research_find(env: ToolEnv, subject_key: str, newer_than: str | None = None) -> dict | None:
    return env.research.find(subject_key, now=env.now, newer_than=newer_than)


@tool("research.get")
def research_get(env: ToolEnv, research_id: str) -> dict:
    return env.research.get(research_id)


@tool("research.store")
def research_store(env: ToolEnv, ttl_days: int, **fields: Any) -> str:
    return env.research.store(**fields, agent_id=env.agent_id, task_id=env.task_id, ttl=timedelta(days=ttl_days),
                              now=env.now)


@tool("knowledge.read")
def knowledge_read(env: ToolEnv, kind: str, subject_key: str | None = None, prefix: str | None = None,
                   subject_keys: list[str] | None = None) -> Any:
    if subject_key is not None:
        return env.knowledge.get(kind, subject_key, now=env.now)
    if subject_keys is not None:
        return env.knowledge.get_many(kind, subject_keys, now=env.now)
    return env.knowledge.search(kind, prefix or "", now=env.now)


@tool("knowledge.write")
def knowledge_write(env: ToolEnv, kind: str, subject_key: str, content: dict, ttl_days: int | None = None,
                    sources: list | None = None) -> int:
    return env.knowledge.add(kind, subject_key, content, provenance=env.provenance(sources=sources or []),
                             agent_id=env.agent_id, ttl=timedelta(days=ttl_days) if ttl_days else None, now=env.now)


def _opportunity(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["event_ids"] = json.loads(data.pop("event_ids_json"))
    data["dimensions"] = json.loads(data.pop("dimensions_json"))
    return data


@tool("opportunity.get")
def opportunity_get(env: ToolEnv, opportunity_id: str) -> dict:
    row = env.conn.execute("SELECT * FROM opportunities WHERE opportunity_id = ?", (opportunity_id,)).fetchone()
    if row is None:
        raise ToolError(f"unknown opportunity {opportunity_id}")
    return _opportunity(row)


@tool("opportunity.list")
def opportunity_list(env: ToolEnv, status: str | None = None, since: str | None = None, limit: int = 100) -> list[dict]:
    sql, params = "SELECT * FROM opportunities WHERE 1 = 1", []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if since:
        sql += " AND updated_at >= ?"
        params.append(since)
    return [_opportunity(r) for r in env.conn.execute(sql + " ORDER BY score DESC LIMIT ?", (*params, limit))]


@tool("opportunity.record")
def opportunity_record(env: ToolEnv, key: str, recommendation: str, title: str, event_ids: list[str], score: float,
                       dimensions: dict, reasoning: str) -> dict:
    if not reasoning.strip() or not dimensions:
        raise ToolError("an opportunity needs recorded dimensions and reasoning")
    for name, dim in dimensions.items():
        if not str(dim.get("reason", "")).strip():
            raise ToolError(f"dimension {name} has no reason")
    now_s = iso(env.now)
    with transaction(env.conn):
        row = env.conn.execute("SELECT * FROM opportunities WHERE opportunity_key = ?", (key,)).fetchone()
        if row is not None:
            if row["status"] == "proposed":
                env.conn.execute(
                    "UPDATE opportunities SET recommendation = ?, title = ?, event_ids_json = ?, score = ?, "
                    "dimensions_json = ?, reasoning = ?, updated_at = ? WHERE opportunity_id = ?",
                    (recommendation, title, json.dumps(sorted(event_ids)), score, json.dumps(dimensions), reasoning,
                     now_s, row["opportunity_id"]))
            return {"opportunity_id": row["opportunity_id"], "created": False, "status": row["status"]}
        opportunity_id = str(uuid.uuid4())
        env.conn.execute(
            "INSERT INTO opportunities(opportunity_id, opportunity_key, recommendation, title, event_ids_json, score, "
            "dimensions_json, reasoning, status, agent_id, workflow_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?, ?, ?)",
            (opportunity_id, key, recommendation, title, json.dumps(sorted(event_ids)), score,
             json.dumps(dimensions), reasoning, env.agent_id, env.workflow_id, now_s, now_s))
    return {"opportunity_id": opportunity_id, "created": True, "status": "proposed"}


@tool("opportunity.decide")
def opportunity_decide(env: ToolEnv, opportunity_id: str, status: str, reason: str) -> dict:
    if status not in ("selected", "declined", "superseded"):
        raise ToolError("status must be selected, declined or superseded")
    with transaction(env.conn):
        cursor = env.conn.execute(
            "UPDATE opportunities SET status = ?, reasoning = reasoning || ? , updated_at = ? "
            "WHERE opportunity_id = ? AND status = 'proposed'",
            (status, f"\nDecision ({env.agent_id}): {status} - {reason}", iso(env.now), opportunity_id))
    return {"opportunity_id": opportunity_id, "changed": cursor.rowcount == 1, "status": status}


@tool("content.get")
def content_get(env: ToolEnv, content_id: str, revision: int | None = None) -> dict:
    return env.content.get(content_id, revision)


@tool("content.reviews")
def content_reviews(env: ToolEnv, content_id: str, revision: int | None = None) -> list[dict]:
    return env.content.reviews(content_id, revision)


@tool("content.related")
def content_related(env: ToolEnv, content_id: str) -> list[dict]:
    draft = env.content.get(content_id)["draft"] or {"event_ids": [], "venue_ids": []}
    related = []
    for row in env.conn.execute(
            "SELECT i.content_id, r.headline, r.event_ids_json, r.venue_ids_json FROM content_items i "
            "JOIN content_revisions r ON r.content_id = i.content_id AND r.revision = i.current_revision "
            "WHERE i.content_id != ? AND i.status NOT IN ('rejected')", (content_id,)):
        shared_events = set(json.loads(row["event_ids_json"])) & set(draft["event_ids"])
        shared_venues = set(json.loads(row["venue_ids_json"])) & set(draft["venue_ids"])
        if shared_events or shared_venues:
            related.append({"content_id": row["content_id"], "headline": row["headline"],
                            "reason": "same event" if shared_events else "same venue"})
    return related


@tool("content.similar")
def content_similar(env: ToolEnv, content_id: str) -> dict:
    score, other = env.content.similarity(content_id)
    return {"score": score, "content_id": other}


@tool("content.coverage")
def content_coverage(env: ToolEnv, event_ids: list[str], days: int = 90) -> dict:
    since = iso(env.now - timedelta(days=days))
    wanted = json.dumps(sorted(set(event_ids)))
    covered: dict[str, list[str]] = {}
    # The event filter runs in SQL: the per-call cost no longer grows with every opportunity and draft on record.
    for row in env.conn.execute(
            "SELECT i.content_id, j.value AS event_id FROM content_items i JOIN content_revisions r "
            "ON r.content_id = i.content_id AND r.revision = i.current_revision, json_each(r.event_ids_json) j "
            "WHERE i.status != 'rejected' AND i.updated_at >= ? AND j.value IN (SELECT value FROM json_each(?)) "
            "ORDER BY i.rowid", (since, wanted)):
        covered.setdefault(row["event_id"], []).append(row["content_id"])
    opportunities: dict[str, list[dict]] = {}
    for row in env.conn.execute("SELECT o.opportunity_id, o.recommendation, o.title, o.status, j.value AS event_id "
                                "FROM opportunities o, json_each(o.event_ids_json) j WHERE o.status IN ('proposed', "
                                "'selected', 'covered') AND o.updated_at >= ? AND j.value IN (SELECT value FROM "
                                "json_each(?)) ORDER BY o.rowid", (since, wanted)):
        opportunities.setdefault(row["event_id"], []).append(
            {"opportunity_id": row["opportunity_id"], "recommendation": row["recommendation"],
             "title": row["title"], "status": row["status"]})
    return {"content": covered, "opportunities": opportunities}


@tool("draft.write")
def draft_write(env: ToolEnv, content_id: str, draft: dict, generation: str, change_note: str = "") -> int:
    if generation not in ("deterministic", "ai"):
        raise ToolError("generation must be deterministic or ai")
    return env.content.add_revision(content_id, draft, task_id=env.task_id, generation=generation,
                                    author_agent=env.agent_id, author_run=env.run_id, change_note=change_note,
                                    now=env.now)


@tool("review.record")
def review_record(env: ToolEnv, content_id: str, revision: int, verdict: str, findings: list,
                  feedback: list | None = None, metadata: dict | None = None) -> str:
    kind = REVIEW_KIND_BY_AGENT.get(env.agent_id)
    if kind is None:
        raise ToolError(f"{env.agent_id} has no review role")
    return env.content.record_review(content_id, revision, reviewer=env.agent_id, kind=kind, verdict=verdict,
                                     findings=findings, feedback=feedback or [], task_id=env.task_id,
                                     run_id=env.run_id, metadata=metadata, now=env.now)


def content_facts(env: ToolEnv, draft: dict) -> tuple[dict, dict, dict, list[dict]]:
    """Events, venues and the citable facts behind a draft (from its research refs, else current research)."""
    events = {eid: _event(env.conn, eid) for eid in draft["event_ids"]}
    venues = {}
    for event in events.values():
        if event.get("venue_id"):
            venues[event["venue_id"]] = dict(env.conn.execute("SELECT * FROM venues WHERE venue_id = ?",
                                                              (event["venue_id"],)).fetchone())
    research_by_event: dict[str, dict] = {}
    for research_id in draft.get("research_refs", []):
        item = env.research.get(research_id)
        for eid in item["related_event_ids"]:
            research_by_event.setdefault(eid, item)
    facts: dict[str, dict] = {}
    bundles = []
    for eid, event in events.items():
        research = research_by_event.get(eid) or env.research.find(f"event:{eid}", now=env.now)
        bundle = fact_bundle(event, research, venues.get(event.get("venue_id") or ""))
        bundles.append(bundle)
        for key, value in bundle.items():
            if isinstance(value, dict):
                facts[f"{eid}:{key}"] = value
    return events, venues, facts, bundles


@tool("editorial.check")
def editorial_check(env: ToolEnv, content_id: str) -> list[dict]:
    item = env.content.get(content_id)
    draft = item["draft"]
    if draft is None:
        raise ToolError("content has no draft")
    events, venues, facts, _ = content_facts(env, draft)
    images = [dict(r) | {"attached": r["url"] in {i.get("url") for i in draft["image_refs"]}}
              for r in env.conn.execute("SELECT * FROM image_candidates WHERE content_id = ?", (content_id,))]
    others = [r["name"] for r in env.conn.execute("SELECT name FROM venues")]
    excerpts = {r["source_ref"]: r["excerpt"] for r in env.conn.execute(
        "SELECT source_ref, excerpt FROM research_sources WHERE research_id IN (SELECT value FROM json_each(?))",
        (json.dumps(draft.get("research_refs", [])),))}
    return editorial_checks(draft, events=events, venues=venues, facts=facts, images=images,
                            similarity=env.content.similarity(content_id), other_venue_names=others,
                            content_type=item["content_type"], excerpts=excerpts)


@tool("dossier.facts")
def dossier_facts(env: ToolEnv, event_ids: list[str]) -> list[dict]:
    """Research dossiers (computed from stored research; nothing fetched) for the article structure."""
    from ..intelligence.dossiers import compute

    out = []
    for event_id in event_ids[:20]:
        try:
            out.append(compute(env.conn, event_id))
        except ValueError:
            continue
    return out


@tool("content.decide")
def content_decide(env: ToolEnv, content_id: str, revision: int, verdict: str, stalled: bool = False,
                   human_judgement: str = "") -> str:
    from ..editorial_governance import uncertainty_gates

    if verdict not in ("approve", "revise", "reject"):
        raise ToolError("verdict must be approve, revise or reject")
    reviews = env.content.reviews(content_id, revision)
    if not any(r["kind"] == "editorial" and r["reviewer_agent"] == env.agent_id for r in reviews):
        raise ToolError("record the editorial review with its checks before deciding")
    gates = []
    if verdict == "approve":
        gates = uncertainty_gates(env.conn, env.content.get(content_id, revision)["draft"],
                                  human_judgement=human_judgement)
    return env.content.decide(content_id, revision, verdict, actor=f"agent:{env.agent_id}",
                              max_revisions=int(env.settings.get("max_revisions")), stalled=stalled,
                              hold_reasons=gates, now=env.now)


@tool("image.record")
def image_record(env: ToolEnv, content_id: str, url: str, source_page: str | None, origin: str,
                 rights_status: str, suitability: str, event_id: str | None = None, license: str | None = None,
                 license_evidence: str | None = None, attribution: str | None = None, notes: str = "") -> dict:
    if rights_status == "licensed" and not (license and license_evidence):
        raise ToolError("an image may only be marked licensed with a licence and documented evidence")
    if not url.startswith("https://"):
        raise ToolError("image URLs must be HTTPS")
    with transaction(env.conn):
        cursor = env.conn.execute(
            "INSERT INTO image_candidates(image_id, event_id, content_id, url, source_page, origin, license, "
            "license_evidence, attribution, rights_status, suitability, notes, task_id, created_at) "
            "VALUES (lower(hex(randomblob(16))), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(url, content_id) DO NOTHING",
            (event_id, content_id, url, source_page, origin, license, license_evidence, attribution, rights_status,
             suitability, notes, env.task_id, iso(env.now)))
    return {"recorded": cursor.rowcount == 1, "rights_status": rights_status}


@tool("seo.analyze")
def seo_analyze(env: ToolEnv, content_id: str) -> dict:
    draft = env.content.get(content_id)["draft"]
    events, _, _, _ = content_facts(env, draft)
    entity = ""
    if len(events) == 1:
        event = next(iter(events.values()))
        entity = event.get("display_title") or event["canonical_title"]
    verdict, findings, proposed = seo_analysis(draft, entity=entity, related=content_related(env, content_id))
    return {"verdict": verdict, "findings": findings, "proposed": proposed}


@tool("geo.analyze")
def geo_analyze(env: ToolEnv, content_id: str) -> dict:
    draft = env.content.get(content_id)["draft"]
    events, venues, facts, _ = content_facts(env, draft)
    verdict, findings, proposed = geo_analysis(draft, events=events, venues=venues, facts=facts)
    return {"verdict": verdict, "findings": findings, "proposed": proposed}


@tool("quality.report")
def quality_report(env: ToolEnv, limit: int = 5) -> dict:
    from ..ops_review import report as incremental_report
    report, progress = incremental_report(env.conn, limit=limit, now=env.now)
    return {"totals": report.totals, "checks": {c.key: c.count for c in report.checks},
            "review": {k: progress[k] for k in ("mode", "processed", "complete")}}


@tool("operations.summary")
def operations_summary(env: ToolEnv, hours: int = 24) -> dict:
    since = iso(env.now - timedelta(hours=hours))
    q = lambda sql, *a: [dict(r) for r in env.conn.execute(sql, a)]  # noqa: E731
    return {
        "tasks_by_status": q("SELECT status, COUNT(*) AS n FROM agent_tasks GROUP BY status"),
        "tasks_by_agent": q("SELECT agent_id, status, COUNT(*) AS n FROM agent_tasks "
                            "WHERE status NOT IN ('completed', 'cancelled') GROUP BY agent_id, status"),
        "waiting_reasons": q("SELECT wait_reason, COUNT(*) AS n FROM agent_tasks WHERE status IN "
                             "('waiting', 'awaiting_approval') GROUP BY wait_reason"),
        "failed_recent": q("SELECT agent_id, COUNT(*) AS n FROM agent_runs WHERE status = 'failed' AND started_at >= ? "
                           "GROUP BY agent_id", since),
        "runs_recent": q("SELECT agent_id, COUNT(*) AS n, AVG((julianday(finished_at) - julianday(started_at)) * 86400) "
                         "AS avg_seconds FROM agent_runs WHERE started_at >= ? GROUP BY agent_id", since),
        "providers": q("SELECT * FROM provider_health"),
        "ai_calls_recent": q("SELECT provider, status, COUNT(*) AS n FROM provider_calls WHERE started_at >= ? "
                             "GROUP BY provider, status", since),
        "content": q("SELECT status, COUNT(*) AS n FROM content_items GROUP BY status"),
        "alerts": q("SELECT alert_key, severity FROM alerts WHERE resolved_at IS NULL"),
        "jobs": q("SELECT job_type, state, COUNT(*) AS n FROM jobs WHERE state IN ('queued', 'running', 'failed') "
                  "GROUP BY job_type, state"),
        "limits": env.settings.all(),
    }


@tool("settings.read")
def settings_read(env: ToolEnv) -> dict:
    return env.settings.all()


# -- geographic distribution and site design (platform maintenance) ------------------------------------------------

@tool("distribution.refresh")
def distribution_refresh(env: ToolEnv) -> dict:
    from .. import placement
    return placement.refresh(env.conn, now=env.now)


@tool("distribution.place_by_town")
def distribution_place_by_town(env: ToolEnv, limit: int = 2000) -> dict:
    from .. import placement
    return placement.place_by_town(env.conn, now=env.now, limit=max(1, min(int(limit), 5000)))


@tool("distribution.unplaced")
def distribution_unplaced(env: ToolEnv, limit: int = 2000) -> dict:
    from .. import placement
    return placement.unplaced(env.conn, today=env.now.date(), limit=max(1, min(int(limit), 5000)))


@tool("distribution.coverage")
def distribution_coverage(env: ToolEnv) -> list[dict]:
    from .. import placement
    return placement.site_counts(env.conn, today=env.now.date())


@tool("design.audit")
def design_audit(env: ToolEnv) -> dict:
    from .. import site_design
    return site_design.audit(env.conn, today=env.now.date())


@tool("design.apply")
def design_apply(env: ToolEnv, site_id: str | None = None) -> list[str]:
    from .. import site_design
    return site_design.apply(env.conn, site_id=site_id, today=env.now.date())


# -- autopilot: sources, data stewardship, images, social posts ------------------------------------------------------

def _actor(env: ToolEnv) -> str:
    return f"agent:{env.agent_id}"


@tool("sources.scout")
def sources_scout(env: ToolEnv) -> dict:
    from .. import web_sources
    return web_sources.scout(env.conn, actor=_actor(env), now=env.now,
                             limit=max(1, min(int(env.settings.get("scout_hosts_per_run")), 20)))


@tool("sources.watch")
def sources_watch(env: ToolEnv) -> dict:
    from .. import web_sources
    return web_sources.watch(env.conn, actor=_actor(env), now=env.now)


@tool("steward.duplicates")
def steward_duplicates(env: ToolEnv, ai_same: list | None = None) -> dict:
    from .. import autopilot
    same = {int(x) for x in (ai_same or []) if str(x).isdigit()}
    return autopilot.resolve_duplicates(env.conn, actor=_actor(env), now=env.now, ai_same=same)


@tool("steward.borderline")
def steward_borderline(env: ToolEnv) -> list[dict]:
    from .. import autopilot
    return autopilot.borderline_pairs(env.conn)


@tool("steward.proposals")
def steward_proposals(env: ToolEnv) -> dict:
    from .. import autopilot
    result = autopilot.resolve_proposals(env.conn, actor=_actor(env), now=env.now)
    return {**result, **autopilot.clear_review_queue(env.conn, actor=_actor(env), now=env.now)}


@tool("steward.held_drafts")
def steward_held_drafts(env: ToolEnv) -> dict:
    from .. import autopilot
    return autopilot.close_held_drafts(env.conn, actor=_actor(env), now=env.now)


@tool("steward.tickets")
def steward_tickets(env: ToolEnv, limit: int = 8) -> dict:
    from .. import autopilot
    return autopilot.check_ticket_links(env.conn, actor=_actor(env), limit=max(0, min(int(limit), 20)),
                                        reader_factory=env.page_reader, today=env.now.date())


@tool("images.harvest")
def images_harvest(env: ToolEnv) -> dict:
    from .. import autopilot
    if not int(env.settings.get("auto_press_images")):
        return {"created": 0, "skipped": "press images are switched off"}
    return autopilot.harvest_press_images(env.conn, actor=_actor(env), now=env.now)


@tool("images.decide")
def images_decide(env: ToolEnv) -> dict:
    from .. import autopilot
    return autopilot.decide_images(env.conn, actor=_actor(env), now=env.now,
                                   press_images=bool(int(env.settings.get("auto_press_images"))))


@tool("posts.plan")
def posts_plan(env: ToolEnv, messages: dict | None = None) -> dict:
    from .. import social
    clean = {str(k): str(v)[:1500] for k, v in (messages or {}).items() if isinstance(v, str)}
    return social.plan_posts(env.conn, actor=_actor(env), now=env.now, messages=clean)


@tool("posts.candidates")
def posts_candidates(env: ToolEnv) -> list[dict]:
    from .. import social
    return [{k: c[k] for k in ("key", "network", "message", "subject_type")} for c in social.candidates(env.conn,
                                                                                                         now=env.now)]


@tool("event.write_text")
def event_write_text(env: ToolEnv, event_id: str, text: str, model: str = "", generation: str = "ai") -> dict:
    """The event page's text (shown instead of the rule-based one). Never changes the event itself. ``rules`` is the
    organiser's own description read from the official page; it never replaces a text the AI wrote."""
    _event(env.conn, event_id)
    if generation not in ("ai", "rules"):
        raise ToolError("generation must be ai or rules")
    text = " ".join(str(text).split())[:600 if generation == "ai" else 1100]
    if len(text) < 40:
        raise ToolError("the text is too short")
    with transaction(env.conn):
        env.conn.execute("INSERT INTO event_texts(event_id, text, generation, model, agent_id, created_at) VALUES "
                         "(?, ?, ?, ?, ?, ?) ON CONFLICT(event_id) DO UPDATE SET text = excluded.text, "
                         "generation = excluded.generation, model = excluded.model, created_at = excluded.created_at "
                         "WHERE excluded.generation = 'ai' OR event_texts.generation = 'rules'",
                         (event_id, text, generation, model[:80] or None, env.agent_id, iso(env.now)))
    return {"event_id": event_id, "length": len(text)}


class ToolBox:
    """The only gateway between an agent and the system for one run."""

    def __init__(self, env: ToolEnv, definition: AgentDefinition):
        self.env = env
        self.definition = definition
        self.calls = 0
        self.web_reads = 0

    @property
    def remaining(self) -> int:
        return self.definition.limits["max_tool_calls"] - self.calls

    def allowed(self, name: str) -> bool:
        return (name in self.definition.tools and name in TOOL_PERMISSIONS
                and TOOL_PERMISSIONS[name] in self.definition.permissions)

    def _log(self, name: str, args: dict, status: str, summary: str = "", error: str = "", started: float = 0.0) -> None:
        text = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
        if len(text) > 2000:
            text = json.dumps({"truncated": text[:1900]})
        with transaction(self.env.conn):
            self.env.conn.execute(
                "INSERT INTO tool_calls(run_id, agent_id, tool, arguments_json, status, result_summary, error, "
                "duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self.env.run_id, self.env.agent_id, name, text, status, summary[:500], error[:500],
                 int((time.monotonic() - started) * 1000) if started else 0, iso(self.env.now)))

    def __call__(self, name: str, **args: Any) -> Any:
        if not self.allowed(name):
            self._log(name, args, "denied", error="permission denied")
            raise ToolDenied(f"{self.env.agent_id} may not use {name}")
        if self.calls >= self.definition.limits["max_tool_calls"]:
            self._log(name, args, "denied", error="tool call limit reached")
            raise ToolLimitReached(f"{self.env.agent_id} reached its tool call limit")
        if name == "web.read_page":
            if self.web_reads >= self.definition.limits["max_web_reads"]:
                self._log(name, args, "denied", error="web read limit reached")
                raise ToolLimitReached(f"{self.env.agent_id} reached its web read limit")
            self.web_reads += 1
        self.calls += 1
        started = time.monotonic()
        try:
            result = TOOLS[name](self.env, **args)
        except Exception as exc:
            self._log(name, args, "error", error=f"{type(exc).__name__}: {exc}", started=started)
            raise
        summary = f"{len(result)} item(s)" if isinstance(result, (list, dict)) else str(result)[:200]
        self._log(name, args, "ok", summary=summary, started=started)
        return result
