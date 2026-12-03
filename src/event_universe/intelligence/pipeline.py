"""The editorial production line as one view, and the glue between its steps.

Workflow state (tasks, dependencies, retries, timeouts, leases, idempotency, audit) stays in the Phase 3
orchestrator. This module (1) derives where every piece is in the line from the stored records, (2) runs the
deterministic follow-up of each agent step (dossiers, planning gate, image-research bridge, distribution), and
(3) provides the scheduled jobs for the steps that are not agent tasks. No step can be skipped: the stages are
derived from the records each mandatory step writes, and the Editor-in-Chief decision is the only path to approval."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Callable, Mapping

from .. import audit
from ..db import iso, utc_now
from ..scheduler import Scheduler
from .dossiers import ESSENTIAL, Dossiers
from .image_research import DEFERRED_JOB, ImageResearch
from .planning import Planner, auto_commission
from . import distribution as content_distribution
from .trends import Trends

LOGGER = logging.getLogger("event_universe.intelligence")

STAGES = (
    ("discovery", "Event discovery", "sources (scheduled ingestion)"),
    ("research", "Event research", "event-research"),
    ("verification", "Fact verification", "event-research · research dossier"),
    ("trends", "Trend intelligence", "trend-intelligence"),
    ("planning", "Editorial planning", "editorial-director · planner"),
    ("image_research", "Image research", "image-research · rights review"),
    ("production", "Article production", "journalist · seo · geo"),
    ("editor_in_chief", "Editor-in-Chief", "editor-in-chief"),
    ("eligibility", "Site eligibility", "distribution engine"),
    ("readiness", "Distribution readiness", "distribution engine (calculation only)"),
)
TASK_STAGE = {"verify_event": "research", "research_story": "research", "scan_trends": "trends",
              "select_opportunities": "planning", "assess_event": "planning", "research_images": "image_research",
              "draft_content": "production", "revise_content": "production", "seo_review": "production",
              "geo_review": "production", "editorial_review": "editor_in_chief"}

# Which agents may use AI later (when the owner unlocks a provider) and what must stay deterministic.
AI_READINESS = (
    ("event-research", "deterministisk nu; AI senere til at læse og sammenfatte officielle sider",
     "kildehierarki, dato/tid-kontrol og provenance forbliver deterministisk"),
    ("trend-intelligence", "deterministisk optælling", "trends er optællinger; AI kun til formulering af vinkler"),
    ("editorial-director", "deterministisk scoring", "AI kan foreslå vinkler; kvoter og dubletkontrol forbliver regler"),
    ("journalist", "deterministisk komponist nu; AI senere", "fakta bindes altid til dossierets bekræftede fakta"),
    ("image-research", "deterministisk kandidatfund", "rettigheder godkendes altid af et menneske"),
    ("seo", "deterministisk", "AI kan foreslå meta-tekster; aldrig keyword stuffing"),
    ("geo", "deterministisk", "struktureret data bygges altid af verificerede felter"),
    ("editor-in-chief", "12 obligatoriske kontroller er deterministiske",
     "AI kan kun gøre afgørelsen strengere og aldrig godkende over en fejlet kontrol"),
    ("platform-director", "deterministisk", "drift forbliver deterministisk"),
    ("dossiers · planning · distribution · eligibility", "deterministisk", "skal forblive deterministisk"),
)


# -- follow-up of agent steps -----------------------------------------------------------------------------------

def after_task(conn: sqlite3.Connection, task: Mapping[str, Any], task_input: dict, output: dict,
               now: datetime) -> None:
    """Deterministic follow-up after an agent step. Failures are logged and audited; they never undo the step."""
    try:
        _after_task(conn, task, task_input, output, now)
    except Exception as exc:  # noqa: BLE001 - the agent's own result stays valid
        LOGGER.exception("pipeline follow-up failed for %s", task["task_type"])
        audit.record(conn, "pipeline", "pipeline.follow_up_failed", "task", task["task_id"],
                     {"type": task["task_type"], "error": str(exc)[:300]}, now)


def _after_task(conn: sqlite3.Connection, task: Mapping[str, Any], task_input: dict, output: dict,
                now: datetime) -> None:
    clock = lambda: now  # noqa: E731
    kind = task["task_type"]
    if kind in ("verify_event", "research_story"):
        dossiers = Dossiers(conn, clock=clock)
        for event_id in task_input.get("event_ids", []):
            dossiers.refresh(event_id, actor="agent:event-research")
    elif kind in ("draft_content", "revise_content"):
        content_id = output.get("content_id") or task_input.get("content_id")
        Planner(conn, clock=clock).link_content(task_input.get("opportunity_id", ""), content_id)
        _record_revision(conn, content_id, task_input, now)
    elif kind == "research_images":
        ImageResearch(conn, clock=clock).import_agent_candidates(task_input["content_id"])
    elif kind == "editorial_review":
        content_id = output.get("content_id") or task_input.get("content_id")
        if output.get("status") == "approved":
            Planner(conn, clock=clock).mark_produced(content_id, actor="agent:editor-in-chief")
        if output.get("status") in ("approved", "unresolved", "rejected"):
            content_distribution.compute(conn, content_id, today=now.astimezone().date(), clock=clock)
    elif kind == "scan_trends":
        Trends(conn, clock=clock).scan(today=now.astimezone().date())


def _record_revision(conn: sqlite3.Connection, content_id: str, task_input: dict, now: datetime) -> None:
    from .production import add_comment

    rows = conn.execute("SELECT revision, change_note, source_refs_json FROM content_revisions WHERE content_id = ? "
                        "ORDER BY revision DESC LIMIT 2", (content_id,)).fetchall()
    if not rows:
        return
    latest = rows[0]
    if latest["revision"] > 1 and task_input.get("feedback"):
        reasons = "; ".join(f"{f.get('check')}: {f.get('problem', '')[:120]}" for f in task_input["feedback"][:5])
        add_comment(conn, content_id, author="agent:journalist", kind="revision_reason", revision=latest["revision"],
                    body=f"Revision {latest['revision']} adresserer: {reasons}", now=now)
    if len(rows) == 2:
        before, after = set(json.loads(rows[1]["source_refs_json"])), set(json.loads(latest["source_refs_json"]))
        if before != after:
            add_comment(conn, content_id, author="agent:journalist", kind="source_change", revision=latest["revision"],
                        body=f"Kilder tilføjet: {sorted(after - before) or '-'}; fjernet: {sorted(before - after) or '-'}",
                        now=now)


def gate_production(conn: sqlite3.Connection, opportunity_id: str, now: datetime) -> bool:
    """Planning guard before a selected opportunity becomes a production workflow."""
    try:
        allowed, _ = Planner(conn, clock=lambda: now).gate_opportunity(opportunity_id, actor="agent:editorial-director")
        return allowed
    except Exception as exc:  # noqa: BLE001 - a planning failure must not silently start or block production
        LOGGER.exception("planning gate failed")
        audit.record(conn, "pipeline", "pipeline.gate_failed", "opportunity", opportunity_id,
                     {"error": str(exc)[:300]}, now)
        return True


# -- scheduled steps ---------------------------------------------------------------------------------------------

EDITORIAL_SCHEDULES = {
    "editorial:dossiers": ("editorial_dossiers", timedelta(hours=6), "Fact verification: refresh research dossiers"),
    "editorial:trends": ("editorial_trends", timedelta(hours=24), "Trend analysis"),
    "editorial:planning": ("editorial_planning", timedelta(hours=24), "Editorial planning from trend findings"),
    "editorial:images": ("editorial_images", timedelta(hours=12), "Image research needs"),
    "editorial:distribution": ("editorial_distribution", timedelta(hours=6), "Distribution eligibility snapshot"),
}
EDITORIAL_JOBS = tuple(v[0] for v in EDITORIAL_SCHEDULES.values())


def ensure_editorial_schedules(scheduler: Scheduler, *, now: datetime | None = None) -> list[str]:
    created = []
    for schedule_id, (job_type, interval, _) in EDITORIAL_SCHEDULES.items():
        if scheduler.ensure(schedule_id, job_type, {}, interval, now=now):
            created.append(schedule_id)
    return created


def editorial_handlers(conn: sqlite3.Connection, *, clock: Callable[[], datetime] = utc_now,
                       orchestrator_factory: Callable[[], Any] | None = None) -> dict[str, Callable]:
    """Job handlers for the scheduled editorial steps. Deterministic; no AI, no network."""
    def today() -> date:
        return clock().astimezone().date()

    def dossiers(job) -> dict:
        return Dossiers(conn, clock=clock).refresh_upcoming(today=today().isoformat())

    def trends(job) -> dict:
        return Trends(conn, clock=clock).scan(today=today())

    def planning(job) -> dict:
        from ..agents.settings import AgentSettings
        result = Planner(conn, clock=clock).from_findings()
        settings = AgentSettings(conn)
        if int(settings.get("auto_commission_briefs")):
            if orchestrator_factory is None:
                from ..agents.orchestrator import Orchestrator
                orchestrator = Orchestrator(conn, clock=clock)
            else:
                orchestrator = orchestrator_factory()
            result["commissioned"] = auto_commission(conn, cap=int(settings.get("max_selected_opportunities_per_week")),
                                                     actor="scheduler", orchestrator=orchestrator, clock=clock)
        return result

    def images(job) -> dict:
        return ImageResearch(conn, clock=clock).identify_needs(today=today(), actor="scheduler")

    def deferred_image(job) -> dict:
        return ImageResearch(conn, clock=clock).run_deferred(job.payload, today=today())

    def distribution(job) -> dict:
        return content_distribution.compute_all(conn, today=today(), clock=clock)

    return {"editorial_dossiers": dossiers, "editorial_trends": trends, "editorial_planning": planning,
            "editorial_images": images, "editorial_distribution": distribution, DEFERRED_JOB: deferred_image}


def schedule_overview(conn: sqlite3.Connection) -> list[dict]:
    from ..agents.cli import AGENT_SCHEDULE
    labels = {AGENT_SCHEDULE: "Article production + Editor-in-Chief (agent cycle)",
              **{k: v[2] for k, v in EDITORIAL_SCHEDULES.items()}}
    rows = [dict(r) for r in conn.execute(
        "SELECT schedule_id, job_type, enabled, interval_seconds, next_run_at, last_enqueued_at FROM schedules WHERE "
        "schedule_id LIKE 'editorial:%' OR schedule_id = ? OR schedule_id LIKE 'ingest:%' ORDER BY schedule_id",
        (AGENT_SCHEDULE,))]
    for r in rows:
        r["label"] = labels.get(r["schedule_id"], "Event discovery and updates (source ingestion)")
        job = conn.execute("SELECT state, last_error AS error, finished_at FROM jobs WHERE job_type = ? ORDER BY "
                           "created_at DESC LIMIT 1", (r["job_type"],)).fetchone()
        r["last_job"] = dict(job) if job else None
    paused = conn.execute("SELECT paused FROM scheduler_state WHERE id = 1").fetchone()
    return [{**r, "scheduler_paused": bool(paused and paused[0])} for r in rows]


# -- read model ---------------------------------------------------------------------------------------------------

def _stage(key: str, status: str, detail: str, **extra: Any) -> dict:
    label, agent = next((s[1], s[2]) for s in STAGES if s[0] == key)
    return {"key": key, "label": label, "agent": agent, "status": status, "detail": detail, **extra}


def article_trace(conn: sqlite3.Connection, content_id: str, *, today: date) -> dict:
    """Where an article is in the production line: every stage with status, responsible agent, sources,
    dependencies, errors, retries, hold reasons and the next step."""
    item = conn.execute("SELECT * FROM content_items WHERE content_id = ?", (content_id,)).fetchone()
    if item is None:
        raise ValueError("unknown content")
    draft = conn.execute("SELECT * FROM content_revisions WHERE content_id = ? AND revision = ?",
                         (content_id, item["current_revision"])).fetchone()
    opportunity = conn.execute("SELECT * FROM opportunities WHERE opportunity_id = ?",
                               (item["opportunity_id"],)).fetchone() if item["opportunity_id"] else None
    brief = conn.execute("SELECT * FROM editorial_briefs WHERE opportunity_id = ? OR content_id = ? LIMIT 1",
                         (item["opportunity_id"], content_id)).fetchone()
    event_ids = json.loads(draft["event_ids_json"]) if draft else json.loads(opportunity["event_ids_json"]) \
        if opportunity else []
    workflow = conn.execute("SELECT * FROM workflows WHERE workflow_type = 'content_production' AND subject_id = ? "
                            "ORDER BY created_at DESC LIMIT 1", (item["opportunity_id"],)).fetchone() \
        if item["opportunity_id"] else None
    tasks = [dict(t) for t in conn.execute(
        "SELECT t.*, (SELECT group_concat(d.depends_on) FROM task_dependencies d WHERE d.task_id = t.task_id) AS deps "
        "FROM agent_tasks t WHERE t.workflow_id = ? ORDER BY t.created_at, t.rowid", (workflow["workflow_id"],))] \
        if workflow else []
    by_stage: dict[str, list[dict]] = {}
    for t in tasks:
        by_stage.setdefault(TASK_STAGE.get(t["task_type"], "production"), []).append(t)

    def task_summary(key: str) -> dict:
        items = by_stage.get(key, [])
        return {"tasks": [{"task_id": t["task_id"], "type": t["task_type"], "agent": t["agent_id"],
                           "status": t["status"], "attempts": t["attempts"], "max_attempts": t["max_attempts"],
                           "error": t["error"], "wait_reason": t["wait_reason"], "depends_on": (t["deps"] or "").split(",")
                           if t["deps"] else []} for t in items]}

    stages = []
    sources = conn.execute("SELECT COUNT(DISTINCT source_id) FROM event_source_records WHERE event_id IN (SELECT value "
                           "FROM json_each(?))", (json.dumps(event_ids),)).fetchone()[0]
    stages.append(_stage("discovery", "done" if event_ids else "waiting",
                         f"{len(event_ids)} arrangement(er) fra {sources} kilde(r)"))
    researched = [e for e in event_ids if conn.execute("SELECT 1 FROM research WHERE subject_key = ? AND status = "
                                                       "'current'", (f"event:{e}",)).fetchone()]
    research_tasks = task_summary("research")
    running = any(t["status"] not in ("completed", "failed", "cancelled") for t in research_tasks["tasks"])
    stages.append(_stage("research", "done" if event_ids and len(researched) == len(event_ids) else
                         "running" if running else "attention", f"{len(researched)} af {len(event_ids)} har aktuel research",
                         **research_tasks))
    dossiers = Dossiers(conn)
    issues, verified = [], 0
    for e in event_ids:
        d = dossiers.current(e)
        if d is None:
            issues.append(f"{e[:8]}: ingen dossier")
            continue
        essential = [d["facts"][f]["status"] for f in ESSENTIAL]
        if all(s == "confirmed" for s in essential[:2]):
            verified += 1
        for f in ("date", "time", "venue"):
            fact = d["facts"][f]
            if fact["status"] in ("conflicting", "stale") or (fact["status"] in ("partial", "unknown")
                                                                and fact["value"] not in (None, "")):
                issues.append(f"{d['identity']['title']}: {fact['label'].lower()} {fact['status_label'].lower()}")
    stages.append(_stage("verification", "done" if event_ids and not issues else "attention",
                         f"{verified} af {len(event_ids)} med bekræftet dato og venue"
                         + (f"; {'; '.join(issues[:3])}" if issues else ""), issues=issues))
    finding = conn.execute("SELECT title FROM trend_findings WHERE finding_id = ?",
                           (brief["finding_id"],)).fetchone() if brief and brief["finding_id"] else None
    stages.append(_stage("trends", "done" if finding else "not_applicable",
                         f"fra trendfund: {finding['title']}" if finding else "udvalgt som enkelthistorie",
                         **task_summary("trends")))
    stages.append(_stage("planning", "done" if brief and brief["status"] in ("in_production", "produced") else
                         "attention" if brief else "done" if opportunity else "waiting",
                         f"brief: {brief['status']} – {brief['decision_reason']}" if brief else
                         f"opportunity {opportunity['status']}" if opportunity else "ingen plan",
                         **task_summary("planning")))
    request = conn.execute("SELECT status, request_id FROM image_research_requests WHERE target_type IN ('article', "
                           "'guide') AND target_id = ? ORDER BY created_at DESC LIMIT 1", (content_id,)).fetchone()
    images = conn.execute("SELECT COUNT(*) FROM media_links WHERE target_type = 'article' AND target_id = ?",
                          (content_id,)).fetchone()[0]
    stages.append(_stage("image_research", "done" if images or (request and request["status"] == "resolved") else
                         "running" if request else "not_applicable",
                         f"{images} tilknyttet billede(r)" + (f"; anmodning {request['status']}" if request else
                                                               "; billede er valgfrit og blokerer ikke"),
                         **task_summary("image_research")))
    production_tasks = task_summary("production")
    stages.append(_stage("production", "done" if draft else "running" if production_tasks["tasks"] else "waiting",
                         f"revision {item['current_revision']}, {item['revision_cycles']} revisionsrunde(r)"
                         + (f", {draft['generation']}" if draft else ""), **production_tasks))
    decision = conn.execute("SELECT * FROM editorial_decisions WHERE content_id = ? ORDER BY decision_id DESC LIMIT 1",
                            (content_id,)).fetchone()
    reasons = json.loads(decision["reasons_json"]) if decision else []
    eic_status = {"approved": "done", "unresolved": "held", "rejected": "stopped", "revision_requested": "running",
                  "in_review": "running", "drafting": "waiting"}[item["status"]]
    stages.append(_stage("editor_in_chief", eic_status,
                         f"{item['status']}" + (f" ({decision['mode']})" if decision else ""),
                         hold_reasons=reasons if item["status"] == "unresolved" else [],
                         **task_summary("editor_in_chief")))
    rows = [dict(r) for r in conn.execute("SELECT d.*, s.domain FROM content_distribution d JOIN sites s ON s.site_id = "
                                          "d.site_id WHERE d.content_id = ? ORDER BY s.domain", (content_id,))]
    eligible = [r["domain"] for r in rows if r["result"] == "eligible"]
    stages.append(_stage("eligibility", "done" if rows else "waiting",
                         f"eligible for {', '.join(eligible) or 'ingen sites'}" if rows else "ikke beregnet endnu",
                         sites=rows))
    stages.append(_stage("readiness", "done" if item["status"] == "approved" and eligible else "waiting",
                         "klar til distribution (beregnet; intet publiceres i Shadow Mode)" if item["status"] ==
                         "approved" and eligible else "afventer godkendelse og et eligible site"))
    # Trends and images are optional inputs: a missing image or trend never holds an article back.
    current = next((s for s in stages if s["status"] not in ("done", "not_applicable")
                    and s["key"] not in ("trends", "image_research")), None)
    return {"content_id": content_id, "status": item["status"], "headline": draft["headline"] if draft else "",
            "workflow": dict(workflow) if workflow else None, "stages": stages,
            "current": current["key"] if current else "complete", "next_step": _next_step(current, item),
            "brief": dict(brief) if brief else None}


def _next_step(current: dict | None, item: sqlite3.Row) -> str:
    if current is None:
        return "Ingen – artiklen er færdig og klar (beregnet)"
    if current["status"] == "held":
        return "En redaktør vurderer den dokumenterede undtagelse"
    if current["status"] == "stopped":
        return "Ingen – artiklen er afvist"
    return {"research": "Event research kører eller venter i agentcyklussen",
            "verification": "Faktakontrol: modstridende eller forældede fakta skal afklares",
            "planning": "Planlægningen skal godkende eller flette briefen",
            "image_research": "Billedkandidater afventer rettighedsreview (blokerer ikke godkendelse)",
            "production": "Journalisten skriver eller reviderer",
            "editor_in_chief": "Editor-in-Chief kører de obligatoriske kontroller",
            "eligibility": "Distributionsberegning kører ved næste planlagte job",
            "readiness": "Afventer central godkendelse"}.get(current["key"], current["detail"])


def pipeline_rows(conn: sqlite3.Connection, *, today: date, limit: int = 100) -> list[dict]:
    rows = []
    for (content_id,) in conn.execute("SELECT content_id FROM content_items ORDER BY updated_at DESC LIMIT ?", (limit,)):
        trace = article_trace(conn, content_id, today=today)
        current = next((s for s in trace["stages"] if s["key"] == trace["current"]), None)
        rows.append({"content_id": content_id, "headline": trace["headline"], "status": trace["status"],
                     "stage": current["label"] if current else "Færdig", "stage_status": current["status"] if current
                     else "done", "agent": current["agent"] if current else "", "next_step": trace["next_step"]})
    return rows


def dashboard(conn: sqlite3.Connection, *, now: datetime) -> dict:
    since = iso(now - timedelta(days=7))
    today = now.astimezone().date().isoformat()

    def one(sql: str, *params: Any) -> int:
        return conn.execute(sql, params).fetchone()[0]
    return {
        "new_events": one("SELECT COUNT(*) FROM events WHERE created_at >= ?", since),
        "under_research": one("SELECT COUNT(*) FROM agent_tasks WHERE task_type IN ('verify_event', 'research_story') AND "
                              "status NOT IN ('completed', 'failed', 'cancelled')"),
        "dossiers": one("SELECT COUNT(*) FROM research_dossiers WHERE status = 'current'"),
        "dossiers_attention": one("SELECT COUNT(*) FROM research_dossiers d JOIN events e ON e.event_id = d.event_id WHERE "
                                  "d.status = 'current' AND e.start_date >= ? AND (d.facts_json LIKE '%\"conflicting\"%' "
                                  "OR d.facts_json LIKE '%\"stale\"%')", today),
        "trends": one("SELECT COUNT(*) FROM trend_findings WHERE status = 'active'"),
        "ideas": one("SELECT COUNT(*) FROM editorial_briefs WHERE status IN ('proposed', 'approved')"),
        "in_production": one("SELECT COUNT(*) FROM content_items WHERE status IN ('drafting', 'in_review', "
                             "'revision_requested')"),
        "auto_approved": one("SELECT COUNT(DISTINCT d.content_id) FROM editorial_decisions d JOIN content_items i ON "
                             "i.content_id = d.content_id AND i.status = 'approved' WHERE d.status = 'approved' AND "
                             "d.mode = 'automatic'"),
        "on_hold": one("SELECT COUNT(*) FROM content_items WHERE status = 'unresolved'"),
        "revisions": one("SELECT COUNT(*) FROM content_revisions WHERE revision > 1"),
        "image_candidates": one("SELECT COUNT(*) FROM image_research_candidates WHERE status IN ('proposed', "
                                "'rights_review')"),
        "rights_review": one("SELECT COUNT(*) FROM image_research_candidates WHERE status = 'rights_review'"),
        "eligible_pairs": one("SELECT COUNT(*) FROM content_distribution WHERE result = 'eligible'"),
        "distribution_pairs": one("SELECT COUNT(*) FROM content_distribution"),
    }


def human_exceptions(conn: sqlite3.Connection, *, today: date) -> list[dict]:
    """Concrete, documented reasons a person is needed. Ordinary articles never appear here."""
    out = []
    for r in conn.execute(
            "SELECT i.content_id, rv.headline, d.reasons_json, d.decided_at, d.actor FROM content_items i JOIN "
            "content_revisions rv ON rv.content_id = i.content_id AND rv.revision = i.current_revision JOIN "
            "editorial_decisions d ON d.decision_id = (SELECT MAX(decision_id) FROM editorial_decisions x WHERE "
            "x.content_id = i.content_id) WHERE i.status = 'unresolved' ORDER BY d.decided_at DESC"):
        reasons = json.loads(r["reasons_json"])
        out.append({"kind": "editorial_hold", "subject": r["headline"], "link": f"/studio/article/{r['content_id']}",
                    "reason": "; ".join(x["code"] for x in reasons) or "hold", "documentation":
                    "; ".join(x.get("detail", "") for x in reasons)[:500], "sites": "alle (central undtagelse)",
                    "owner": "redaktør", "since": r["decided_at"],
                    "actions": "godkend (kun hvis alle kontroller er bestået), anmod om revision, afvis, genåbn"})
    for r in conn.execute(
            "SELECT x.exception_id, x.reason, x.explanation, x.status, x.requested_at, x.requested_by, s.domain, "
            "rv.headline FROM site_exceptions x JOIN sites s ON s.site_id = x.site_id JOIN content_items i ON "
            "i.content_id = x.content_id LEFT JOIN content_revisions rv ON rv.content_id = i.content_id AND rv.revision = "
            "i.current_revision WHERE x.status IN ('requested', 'awaiting_review', 'under_review', 'escalated')"):
        out.append({"kind": "site_exception", "subject": r["headline"], "link": f"/exceptions/{r['exception_id']}",
                    "reason": r["reason"], "documentation": r["explanation"], "sites": r["domain"],
                    "owner": r["requested_by"], "since": r["requested_at"],
                    "actions": "tillad, bloker for dette site, eskaler (påvirker kun dette site)"})
    for r in conn.execute(
            "SELECT c.request_id, c.media_id, c.rationale, c.updated_at, q.target_type, q.target_id, a.original_url FROM "
            "image_research_candidates c JOIN image_research_requests q ON q.request_id = c.request_id JOIN media_assets a "
            "ON a.media_id = c.media_id WHERE c.status = 'rights_review'"):
        out.append({"kind": "image_rights", "subject": r["original_url"], "link": f"/studio/images/{r['request_id']}",
                    "reason": "uklar rettighedssituation", "documentation": r["rationale"],
                    "sites": "alle sites der viser målet", "owner": "billedredaktør", "since": r["updated_at"],
                    "actions": "godkend med dokumentation eller afvis med begrundelse"})
    for r in conn.execute(
            "SELECT d.event_id, d.identity_json, d.confidence_reason, d.created_at FROM research_dossiers d JOIN events e ON "
            "e.event_id = d.event_id WHERE d.status = 'current' AND e.start_date >= ? AND d.facts_json LIKE "
            "'%\"conflicting\"%' AND EXISTS (SELECT 1 FROM content_revisions r, json_each(r.event_ids_json) j WHERE "
            "j.value = d.event_id)", (today.isoformat(),)):
        out.append({"kind": "source_conflict", "subject": json.loads(r["identity_json"])["title"],
                    "link": f"/studio/dossier/{r['event_id']}", "reason": "modstridende kilder",
                    "documentation": r["confidence_reason"], "sites": "alle sites der viser eventet",
                    "owner": "researcher", "since": r["created_at"],
                    "actions": "afklar med arrangøren; acceptér eller afvis forslaget i review-køen"})
    return out
