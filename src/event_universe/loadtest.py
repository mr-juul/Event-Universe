"""Deterministic load test of the autonomous pipeline on an isolated synthetic database (Phase 8.4).

N synthetic events arrive in one burst (the worst case) through the scheduled fixture discovery job; then the real
scheduler runs every 15 simulated minutes (the Windows task interval) until the pipeline is drained. Measured: wall
time, simulated time, SQL statements, Python heap peak (tracemalloc), tasks, retries, failures, queue lengths over
time, how long the Control Center's operational read models take to build, and integrity checks (no duplicates, no
lost tasks). Production defaults of the agent settings are used unchanged. Nothing is optimised here: the report
names the bottlenecks."""
from __future__ import annotations

import json
import time
import tracemalloc
from datetime import timedelta
from pathlib import Path

from . import ops_dashboard, operations, quotas, synthetic
from .agents import implementations
from .agents.settings import AgentSettings
from .config import Settings
from .db import iso
from .intelligence import pipeline
from .scheduler import Scheduler

OPEN = "('pending', 'planned', 'assigned', 'running')"


def _drained(conn) -> bool:
    return not conn.execute(f"SELECT 1 FROM agent_tasks WHERE status IN {OPEN} LIMIT 1").fetchone() and not \
        conn.execute("SELECT 1 FROM jobs WHERE state IN ('queued', 'running') AND job_type IN ('event_site_linked', "
                     "'event_updated') LIMIT 1").fetchone()


def _snapshot(conn, world) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {"at": iso(world.clock.now), "events": q("SELECT COUNT(*) FROM events"),
            "notifications_queued": q("SELECT COUNT(*) FROM jobs WHERE state = 'queued' AND job_type IN "
                                      "('event_site_linked', 'event_updated')"),
            "tasks_open": q(f"SELECT COUNT(*) FROM agent_tasks WHERE status IN {OPEN}"),
            "tasks_completed": q("SELECT COUNT(*) FROM agent_tasks WHERE status = 'completed'"),
            "workflows": q("SELECT COUNT(*) FROM workflows")}


def integrity(conn) -> dict:
    """Invariants that must hold after any run: no duplicate work, no lost or stuck tasks, nothing bypassed."""
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "duplicate_workflows": q("SELECT COUNT(*) FROM (SELECT 1 FROM workflows GROUP BY workflow_type, subject_id, "
                                 "subject_hash HAVING COUNT(*) > 1)"),
        "duplicate_content_per_opportunity": q("SELECT COUNT(*) FROM (SELECT 1 FROM content_items WHERE "
                                               "opportunity_id IS NOT NULL GROUP BY opportunity_id HAVING COUNT(*) > 1)"),
        "duplicate_current_dossiers": q("SELECT COUNT(*) FROM (SELECT 1 FROM research_dossiers WHERE status = "
                                        "'current' GROUP BY event_id HAVING COUNT(*) > 1)"),
        "stuck_pending_tasks": q("SELECT COUNT(*) FROM agent_tasks t WHERE t.status = 'pending' AND NOT EXISTS (SELECT "
                                 "1 FROM task_dependencies d JOIN agent_tasks x ON x.task_id = d.depends_on WHERE "
                                 "d.task_id = t.task_id AND x.status != 'completed')"),
        "leased_tasks_left": q("SELECT COUNT(*) FROM agent_tasks WHERE status IN ('assigned', 'running')"),
        "linked_upcoming_events_without_intake": q(
            "SELECT COUNT(*) FROM events e WHERE e.event_status NOT IN ('cancelled', 'archived') AND EXISTS (SELECT 1 "
            "FROM event_site_links l WHERE l.event_id = e.event_id AND l.active = 1) AND NOT EXISTS (SELECT 1 FROM "
            "workflows w WHERE w.workflow_type = 'event_intake' AND w.subject_id = e.event_id)"),
        "approved_without_automatic_or_human_decision": q(
            "SELECT COUNT(*) FROM content_items i WHERE i.status = 'approved' AND NOT EXISTS (SELECT 1 FROM "
            "editorial_decisions d WHERE d.content_id = i.content_id AND d.status = 'approved')"),
        "approved_with_failed_mandatory_check": q(
            "SELECT COUNT(*) FROM content_items i JOIN content_reviews r ON r.content_id = i.content_id AND r.revision = "
            "i.current_revision AND r.kind = 'editorial' WHERE i.status = 'approved' AND (r.findings_json LIKE "
            "'%\"status\": \"fail\"%' OR r.findings_json LIKE '%\"status\":\"fail\"%') AND NOT EXISTS (SELECT 1 FROM "
            "editorial_decisions d WHERE d.content_id = i.content_id AND d.mode = 'human' AND d.status = 'approved')"),
        "external_actions_live": q("SELECT COUNT(*) FROM external_actions WHERE mode = 'live'"),
        "ai_requests": q("SELECT COUNT(*) FROM ai_requests"),
        "integrity_check": conn.execute("PRAGMA integrity_check").fetchone()[0],
    }


def run(db_path: Path, events: int, *, seed: int = 84, report_dir: Path | None = None, max_days: int = 40,
        trace_memory: bool = True, scenario: str = "burst", settings: dict | None = None,
        agent_cycle_every: timedelta = synthetic.AGENT_CYCLE_EVERY, label: str | None = None,
        quota_probe: dict[str, dict] | None = None, config: dict | None = None) -> dict:
    wall_start = time.perf_counter()
    world = synthetic.build(db_path, events, seed=seed, scenario=scenario, settings=settings,
                            agent_cycle_every=agent_cycle_every, config=config)
    conn, clock = world.conn, world.clock
    queries = {"n": 0}
    conn.set_trace_callback(lambda _sql: queries.__setitem__("n", queries["n"] + 1))
    if trace_memory:
        tracemalloc.start()
    agent_ms: dict[str, list[float]] = {}
    originals = dict(implementations.IMPLEMENTATIONS)

    def timed(agent_id, fn):
        def call(ctx):
            started = time.perf_counter()
            try:
                return fn(ctx)
            finally:
                agent_ms.setdefault(agent_id, []).append((time.perf_counter() - started) * 1000)
        return call
    implementations.IMPLEMENTATIONS.update({k: timed(k, v) for k, v in originals.items()})
    scheduler, worker = Scheduler(conn), world.worker()
    agent_settings = AgentSettings(conn)
    limits = {k: agent_settings.get(k) for k in ("max_tasks_per_batch", "max_new_workflows_per_cycle",
                                                 "max_task_attempts", "task_lease_seconds",
                                                 "max_selected_opportunities_per_week", "max_concurrent_tasks")}
    snapshots, dashboard_ms, ticks, start = [], [], 0, clock.now
    probes: dict[str, dict] = {}
    after_day: dict | None = None
    ops_settings = Settings(database_path=world.path, shadow_mode=True)
    try:
        while True:
            operations.run_operation(conn, scheduler, worker, command="loadtest", now=clock.now)
            ticks += 1
            elapsed = clock.now - start
            if elapsed % timedelta(hours=6) == timedelta(0):
                snapshots.append(_snapshot(conn, world))
                for name, proposed in (quota_probe or {}).items():
                    _probe(probes.setdefault(name, {}), quotas.simulate(conn, proposed, now=clock.now), clock.now)
            if elapsed == timedelta(hours=24):
                after_day = _snapshot(conn, world)
            if elapsed % timedelta(hours=24) == timedelta(0) or ticks == 1:
                before, t0 = queries["n"], time.perf_counter()
                ops_dashboard.build(conn, ops_settings, now=clock.now)
                pipeline.dashboard(conn, now=clock.now)
                dashboard_ms.append({"at": iso(clock.now), "ms": round((time.perf_counter() - t0) * 1000, 1),
                                     "queries": queries["n"] - before})
            if world.ingested == len(world.events) and elapsed >= timedelta(days=1) and _drained(conn):
                break
            if elapsed >= timedelta(days=max_days):
                break
            clock.advance(synthetic.TICK)
        peak = tracemalloc.get_traced_memory()[1] if trace_memory else None
    finally:
        implementations.IMPLEMENTATIONS.update(originals)
        if trace_memory:
            tracemalloc.stop()
        conn.set_trace_callback(None)
    snapshots.append(_snapshot(conn, world))
    t0 = time.perf_counter()
    final_ops = ops_dashboard.build(conn, ops_settings, now=clock.now)
    final_dashboard_ms = round((time.perf_counter() - t0) * 1000, 1)
    q = lambda sql, *p: conn.execute(sql, p).fetchone()[0]  # noqa: E731
    cycles = [json.loads(r[0]) for r in conn.execute("SELECT result_json FROM jobs WHERE job_type = 'agent_cycle' AND "
                                                     "state = 'succeeded'")]
    intake_latency = [r[0] for r in conn.execute(
        "SELECT (julianday(w.completed_at) - julianday(e.created_at)) * 24 FROM workflows w JOIN events e ON "
        "e.event_id = w.subject_id WHERE w.workflow_type = 'event_intake' AND w.status IN ('completed', 'failed') "
        "AND w.summary_json NOT LIKE '%\"skipped\"%' ORDER BY 1")]

    def pct(values: list[float], p: float) -> float | None:
        return round(values[min(len(values) - 1, int(len(values) * p))], 2) if values else None
    upcoming_linked = q("SELECT COUNT(DISTINCT e.event_id) FROM events e JOIN event_site_links l ON l.event_id = "
                        "e.event_id AND l.active = 1 WHERE e.start_date >= ?", clock.now.date().isoformat())
    timings = {k: {"runs": len(v), "total_s": round(sum(v), 2), "avg_ms": round(1000 * sum(v) / len(v), 1),
                   "max_ms": round(1000 * max(v), 1)} for k, v in world.timings.items() if v}
    result = {
        "synthetic": True, "label": "SYNTHETIC TEST DATA — not production figures",
        "run_label": label, "scenario": scenario,
        "scenario_description": synthetic.SCENARIOS[scenario]["description"],
        "agent_cycle_minutes": int(agent_cycle_every.total_seconds() // 60),
        "events": events, "seed": seed, "database": str(world.path), "finished_at": iso(clock.now),
        "sites": sorted(world.sites), "settings": limits,
        "drained": _drained(conn), "ticks": ticks, "simulated_hours": round((clock.now - start).total_seconds() / 3600, 2),
        "agent_cycles": len(cycles),
        "agent_cycles_at_batch_limit": sum(1 for c in cycles if c.get("limit_reached")),
        "wall_seconds": round(time.perf_counter() - wall_start, 2),
        "handler_timings": timings,
        "sql_statements": queries["n"], "sql_per_event": round(queries["n"] / max(events, 1), 1),
        "heap_peak_mb": round(peak / 1e6, 1) if peak is not None else None,
        "events_stored": q("SELECT COUNT(*) FROM events"),
        "events_linked": q("SELECT COUNT(DISTINCT event_id) FROM event_site_links WHERE active = 1"),
        "upcoming_linked_events": upcoming_linked,
        "workflows": {r[0] + ":" + r[1]: r[2] for r in conn.execute(
            "SELECT workflow_type, CASE WHEN summary_json LIKE '%\"skipped\"%' THEN 'skipped' ELSE status END, COUNT(*) "
            "FROM workflows GROUP BY 1, 2")},
        "tasks": {r[0] + ":" + r[1]: r[2] for r in conn.execute(
            "SELECT task_type, status, COUNT(*) FROM agent_tasks GROUP BY 1, 2 ORDER BY 1, 2")},
        "tasks_created": q("SELECT COUNT(*) FROM agent_tasks"),
        "agent_runs": q("SELECT COUNT(*) FROM agent_runs"),
        "retries": q("SELECT COUNT(*) FROM agent_runs WHERE attempt > 1"),
        "failed_runs": q("SELECT COUNT(*) FROM agent_runs WHERE status IN ('failed', 'denied')"),
        "failure_reasons": {f"{r[0]}: {r[1]}": r[2] for r in conn.execute(
            "SELECT agent_id, substr(error, 1, 120), COUNT(*) FROM agent_runs WHERE status IN ('failed', 'denied') "
            "GROUP BY 1, 2")},
        "failed_jobs": q("SELECT COUNT(*) FROM jobs WHERE state = 'failed'"),
        "failed_operation_runs": q("SELECT COUNT(*) FROM operation_runs WHERE status = 'failed'"),
        "follow_up_failures": q("SELECT COUNT(*) FROM audit_log WHERE action = 'pipeline.follow_up_failed'"),
        "queue_max_notifications": max(s["notifications_queued"] for s in snapshots),
        "queue_max_open_tasks": max(s["tasks_open"] for s in snapshots),
        "intake_latency_hours": {"p50": pct(intake_latency, 0.5), "p95": pct(intake_latency, 0.95),
                                 "max": pct(intake_latency, 1.0), "n": len(intake_latency)},
        "dossiers_current": q("SELECT COUNT(*) FROM research_dossiers WHERE status = 'current'"),
        "content": {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM content_items GROUP BY status")},
        "briefs": {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM editorial_briefs GROUP BY status")},
        "image_requests": q("SELECT COUNT(*) FROM image_research_requests"),
        "dashboard": {"samples": dashboard_ms, "final_ms": final_dashboard_ms,
                      "final_status": final_ops["system"]["status"]},
        "snapshots": snapshots,
        "after_24h": after_day,
        "tool_calls": q("SELECT COUNT(*) FROM tool_calls"),
        "per_agent": per_agent(conn, agent_ms),
        "retry_rate": round(q("SELECT COUNT(*) FROM agent_runs WHERE attempt > 1") /
                            max(1, q("SELECT COUNT(*) FROM agent_runs")), 4),
        "failure_rate": round(q("SELECT COUNT(*) FROM agent_runs WHERE status IN ('failed', 'denied')") /
                              max(1, q("SELECT COUNT(*) FROM agent_runs")), 4),
        "workflows_completed": q("SELECT COUNT(*) FROM workflows WHERE status = 'completed'"),
        "workflows_open": q("SELECT COUNT(*) FROM workflows WHERE status IN ('running', 'waiting')"),
        "superseded_daily_runs": q("SELECT COUNT(*) FROM audit_log WHERE action = 'workflow.superseded'"),
        "expired_stories": q("SELECT COUNT(*) FROM audit_log WHERE action = 'workflow.story_expired'"),
        "concurrency": {"max_concurrent_tasks_setting": limits["max_concurrent_tasks"], "observed_max": 1,
                        "note": "one worker process under the single-instance lock executes tasks one at a time"},
        "multi_site": multi_site(conn),
        "quota_probe": probes or None,
        "integrity": integrity(conn),
    }
    result["bottlenecks"] = bottlenecks(result)
    conn.close()
    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        name = f"loadtest_{events}.json" if label is None and scenario == "burst" else \
            f"{label or 'scenario_' + scenario}_{events}.json"
        (report_dir / name).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def _probe(peaks: dict, rows: list[dict], now) -> None:
    """Peak usage per proposed quota (worst scope) and when it would first have paused work."""
    for row in rows:
        peak = peaks.setdefault(row["key"], {"limit": row["limit"], "peak_used": 0, "peak_scope": None,
                                             "first_exceeded_at": None, "samples_exceeded": 0})
        if row["used"] > peak["peak_used"]:
            peak["peak_used"], peak["peak_scope"] = row["used"], row["scope"]
        if row["exceeded"]:
            peak["samples_exceeded"] += 1
            peak["first_exceeded_at"] = peak["first_exceeded_at"] or iso(now)


def per_agent(conn, agent_ms: dict[str, list[float]]) -> dict:
    """Tasks, tool calls and measured execution time per agent (in-process, fixture pages: no network time)."""
    out = {}
    for agent_id, runs, failed, retries, tools in conn.execute(
            "SELECT r.agent_id, COUNT(*), SUM(r.status IN ('failed', 'denied')), SUM(r.attempt > 1), "
            "SUM(r.tool_calls) FROM agent_runs r GROUP BY r.agent_id ORDER BY r.agent_id"):
        times = sorted(agent_ms.get(agent_id, []))
        avg = sum(times) / len(times) if times else 0.0
        out[agent_id] = {"runs": runs, "failed": failed, "retries": retries, "tool_calls": tools,
                         "tool_calls_per_run": round(tools / runs, 1) if runs else 0,
                         "avg_ms": round(avg, 1), "p95_ms": round(times[int(len(times) * 0.95)], 1) if times else 0,
                         "runs_per_cpu_minute": round(60000 / avg) if avg else None}
    return out


def multi_site(conn) -> dict:
    """Overlapping sites must share one central event, one intake, one research and one article."""
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "sites": q("SELECT COUNT(*) FROM sites"),
        "site_groups": q("SELECT COUNT(*) FROM site_groups"),
        "events_in_two_or_more_sites": q("SELECT COUNT(*) FROM (SELECT event_id FROM event_site_links WHERE active = 1 "
                                         "GROUP BY event_id HAVING COUNT(*) > 1)"),
        "max_sites_per_event": q("SELECT COALESCE(MAX(c), 0) FROM (SELECT COUNT(*) AS c FROM event_site_links WHERE "
                                 "active = 1 GROUP BY event_id)"),
        "max_intakes_per_event_version": q("SELECT COALESCE(MAX(c), 0) FROM (SELECT COUNT(*) AS c FROM workflows WHERE "
                                           "workflow_type = 'event_intake' GROUP BY subject_id, subject_hash)"),
        "max_verifications_per_event_version": q(
            "SELECT COALESCE(MAX(c), 0) FROM (SELECT COUNT(*) AS c FROM agent_tasks t JOIN workflows w ON "
            "w.workflow_id = t.workflow_id WHERE t.task_type = 'verify_event' AND t.status = 'completed' "
            "GROUP BY w.subject_id, w.subject_hash)"),
        "max_current_research_per_event": q("SELECT COALESCE(MAX(c), 0) FROM (SELECT COUNT(*) AS c FROM research "
                                            "WHERE status = 'current' GROUP BY subject_key)"),
        "max_opportunities_per_key": q("SELECT COALESCE(MAX(c), 0) FROM (SELECT COUNT(*) AS c FROM opportunities "
                                       "GROUP BY opportunity_key)"),
        "articles_for_multi_site_events": q(
            "SELECT COUNT(DISTINCT i.content_id) FROM content_items i JOIN content_revisions r ON r.content_id = "
            "i.content_id AND r.revision = i.current_revision, json_each(r.event_ids_json) j WHERE j.value IN (SELECT "
            "event_id FROM event_site_links WHERE active = 1 GROUP BY event_id HAVING COUNT(*) > 1)"),
        "duplicate_articles_same_events": q(
            "SELECT COUNT(*) FROM (SELECT r.event_ids_json FROM content_items i JOIN content_revisions r ON "
            "r.content_id = i.content_id AND r.revision = i.current_revision WHERE i.status != 'rejected' "
            "GROUP BY r.event_ids_json HAVING COUNT(*) > 1)"),
        "distribution_rows": q("SELECT COUNT(*) FROM content_distribution"),
        "distributed_articles": q("SELECT COUNT(DISTINCT content_id) FROM content_distribution"),
        "max_distribution_rows_per_article_site": q(
            "SELECT COALESCE(MAX(c), 0) FROM (SELECT COUNT(*) AS c FROM content_distribution GROUP BY content_id, "
            "site_id)"),
        "trend_findings": q("SELECT COUNT(*) FROM trend_findings"),
        "briefs": q("SELECT COUNT(*) FROM editorial_briefs"),
    }


def bottlenecks(r: dict) -> list[str]:
    """Derived from the measurements only."""
    out = []
    per_day = 24 * 60 // r.get("agent_cycle_minutes", int(synthetic.AGENT_CYCLE_EVERY.total_seconds() // 60))
    batch, intake = r["settings"]["max_tasks_per_batch"], r["settings"]["max_new_workflows_per_cycle"]
    if r["agent_cycles_at_batch_limit"]:
        out.append(f"task throughput: {r['agent_cycles_at_batch_limit']} of {r['agent_cycles']} agent cycles hit "
                   f"max_tasks_per_batch={batch}; with a cycle every {24 * 60 // per_day} min the ceiling is "
                   f"{batch * per_day} tasks/day (an intake needs 3 tasks)")
    if r["queue_max_notifications"] > intake:
        out.append(f"intake: max_new_workflows_per_cycle={intake} admits at most {intake * per_day} new events/day; "
                   f"peak notification queue {r['queue_max_notifications']}, drained after "
                   f"{r['simulated_hours']} simulated hours")
    if r["upcoming_linked_events"] > 500:
        out.append(f"dossier refresh: the scheduled step refreshes at most 500 upcoming events per run; "
                   f"{r['upcoming_linked_events']} upcoming linked events")
    if r["upcoming_linked_events"] > 200:
        out.append("image needs: identify_needs looks at the next 200 events per run")
    for reason, count in r["failure_reasons"].items():
        out.append(f"agent failures: {count} × {reason}")
    p95 = r["intake_latency_hours"]["p95"]
    if p95 is not None and p95 > 24:
        out.append(f"latency: p95 from discovery to finished intake is {p95} simulated hours")
    slow = [f"{k} avg {v['avg_ms']} ms / max {v['max_ms']} ms" for k, v in r["handler_timings"].items()
            if v["max_ms"] > 5000]
    if slow:
        out.append("slow scheduled steps: " + "; ".join(slow))
    if r["dashboard"]["samples"] and max(s["ms"] for s in r["dashboard"]["samples"]) > 2000:
        out.append("Control Center operational read model takes more than 2 s")
    return out or ["none measured at this volume"]
