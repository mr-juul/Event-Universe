"""Read model for the Control Center page /operations (Phase 8.4). Read-only; every number comes from the database
it is given. Load-test figures come from the JSON reports written by `ops loadtest` and are always labelled as
synthetic test data."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from . import health, quotas, recovery
from .config import Settings
from .db import iso
from .jobs import JobQueue
from .scheduler import Scheduler

OPEN_TASKS = ("pending", "planned", "assigned", "running", "waiting", "awaiting_approval")


def _one(conn: sqlite3.Connection, sql: str, *params) -> int:
    row = conn.execute(sql, params).fetchone()
    return (row[0] or 0) if row else 0


def latest_loadtests(folder: Path | None) -> list[dict]:
    """Newest report per event count; marked synthetic."""
    if folder is None or not folder.is_dir():
        return []
    best: dict[int, dict] = {}
    for path in folder.glob("loadtest_*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not data.get("synthetic"):
            continue
        n = int(data.get("events", 0))
        if n not in best or data.get("finished_at", "") > best[n].get("finished_at", ""):
            best[n] = data | {"file": path.name}
    return [best[n] for n in sorted(best)]


def build(conn: sqlite3.Connection, settings: Settings, *, now: datetime, loadtest_dir: Path | None = None,
          capacity_report: Path | None = None) -> dict:
    now_s, day, week = iso(now), iso(now - timedelta(days=1)), iso(now - timedelta(days=7))
    report = health.report(conn, settings, clock=lambda: now)
    watchdog = Scheduler(conn).watchdog(now)
    last_cycle = conn.execute("SELECT state, finished_at, last_error FROM jobs WHERE job_type = 'agent_cycle' ORDER BY "
                              "COALESCE(finished_at, created_at) DESC LIMIT 1").fetchone()
    errors = [dict(r) for r in conn.execute(
        "SELECT * FROM (SELECT 'agent run' AS kind, agent_id AS subject, error, finished_at AS at FROM agent_runs WHERE "
        "status = 'failed' AND error != '' UNION ALL SELECT 'job', job_type, last_error, updated_at FROM jobs WHERE "
        "state = 'failed' UNION ALL SELECT 'scheduler run', command, error, started_at FROM operation_runs WHERE "
        "status = 'failed') ORDER BY at DESC LIMIT 10")]
    last_pipeline = conn.execute("SELECT workflow_id, workflow_type, completed_at FROM workflows WHERE status = "
                                 "'completed' AND summary_json NOT LIKE '%\"skipped\"%' ORDER BY completed_at DESC "
                                 "LIMIT 1").fetchone()
    system = {
        "status": report["status"], "checks": report["checks"],
        "scheduler": {"healthy": watchdog.healthy, "paused": watchdog.paused, "heartbeat_at": watchdog.heartbeat_at,
                      "expired_leases": watchdog.expired_leases, "overdue": watchdog.overdue_schedules},
        "orchestrator": {"last_cycle": dict(last_cycle) if last_cycle else None,
                         "agents_schedule_enabled": bool(_one(conn, "SELECT enabled FROM schedules WHERE schedule_id = "
                                                                    "'agents:cycle'")),
                         "running_tasks": _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status IN ('assigned', "
                                                     "'running')")},
        "queue": JobQueue(conn).counts(),
        "recovery": recovery.status(conn, now),
        "errors": errors,
        "last_successful_pipeline": dict(last_pipeline) if last_pipeline else None,
    }
    workflows = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM workflows WHERE summary_json NOT LIKE "
                                                  "'%\"skipped\"%' GROUP BY status")}
    pipeline = {
        "active": workflows.get("running", 0), "waiting": workflows.get("waiting", 0),
        "completed": workflows.get("completed", 0), "failed": workflows.get("failed", 0),
        "skipped": _one(conn, "SELECT COUNT(*) FROM workflows WHERE summary_json LIKE '%\"skipped\"%'"),
        "tasks_in_retry": _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status = 'planned' AND attempts > 0"),
        "tasks_paused": _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status = 'waiting'"),
        "tasks_paused_quota": _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status = 'waiting' AND wait_reason "
                                         "LIKE 'quota:%'"),
        "tasks_in_exception": _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status = 'awaiting_approval'"),
        "articles_on_hold": _one(conn, "SELECT COUNT(*) FROM content_items WHERE status = 'unresolved'"),
        "scheduler_paused": watchdog.paused,
    }
    runs_7d = _one(conn, "SELECT COUNT(*) FROM agent_runs WHERE started_at >= ?", week)
    performance = {
        "avg_workflow_minutes": round(conn.execute(
            "SELECT AVG((julianday(completed_at) - julianday(created_at)) * 1440) FROM workflows WHERE status = "
            "'completed' AND completed_at >= ? AND summary_json NOT LIKE '%\"skipped\"%'", (week,)).fetchone()[0] or 0,
            1),
        "tasks_completed_24h": _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status = 'completed' AND "
                                          "completed_at >= ?", day),
        "tasks_completed_7d": _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status = 'completed' AND "
                                         "completed_at >= ?", week),
        "runs_7d": runs_7d,
        "error_rate": round(_one(conn, "SELECT COUNT(*) FROM agent_runs WHERE started_at >= ? AND status IN "
                                       "('failed', 'denied')", week) / runs_7d, 3) if runs_7d else 0.0,
        "retry_rate": round(_one(conn, "SELECT COUNT(*) FROM agent_runs WHERE started_at >= ? AND attempt > 1",
                                 week) / runs_7d, 3) if runs_7d else 0.0,
        "queue_length": _one(conn, "SELECT COUNT(*) FROM jobs WHERE state = 'queued'"),
        "open_tasks": _one(conn, f"SELECT COUNT(*) FROM agent_tasks WHERE status IN ({', '.join('?' * len(OPEN_TASKS))})",
                           *OPEN_TASKS),
        "load_tests": latest_loadtests(loadtest_dir),
    }
    eligibility = [dict(r) for r in conn.execute(
        "SELECT s.domain, SUM(d.result = 'eligible') AS eligible, COUNT(d.content_id) AS total FROM sites s LEFT JOIN "
        "content_distribution d ON d.site_id = s.site_id WHERE s.active = 1 GROUP BY s.site_id ORDER BY s.domain")]
    editorial = {
        "dossiers": _one(conn, "SELECT COUNT(*) FROM research_dossiers WHERE status = 'current'"),
        "briefs": {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM editorial_briefs GROUP BY status")},
        "articles": {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM content_items GROUP BY status")},
        "auto_approved": _one(conn, "SELECT COUNT(DISTINCT d.content_id) FROM editorial_decisions d JOIN content_items i "
                                    "ON i.content_id = d.content_id AND i.status = 'approved' WHERE d.status = "
                                    "'approved' AND d.mode = 'automatic'"),
        "in_exception": _one(conn, "SELECT COUNT(*) FROM content_items WHERE status = 'unresolved'")
                        + _one(conn, "SELECT COUNT(*) FROM site_exceptions WHERE status IN ('requested', "
                                     "'awaiting_review', 'under_review', 'escalated')"),
        "eligibility": eligibility,
    }
    return {"generated_at": now_s, "database": str(settings.database_path), "system": system, "pipeline": pipeline,
            "performance": performance, "editorial": editorial, "quotas": quotas.status(conn, now),
            "capacity": capacity_view(conn, now, capacity_report)}


def _json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if data.get("synthetic") else None


def readiness_view(conn: sqlite3.Connection, settings: Settings, *, now: datetime, root: Path) -> dict:
    """Phase 8.6: everything needed to decide on a controlled start, labelled by origin. Read-only: it never runs
    the review, sends a notification or applies a profile."""
    from . import backup, capacity, notifications, ops_review, readiness
    from .agents.settings import AgentSettings
    from .intelligence.image_research import DEFERRED_JOB
    cp = ops_review.load_checkpoint(conn, now)
    review = None if cp is None else {k: cp.get(k) for k in ("mode", "processed", "complete", "finished_at",
                                                             "started_at", "batches", "resumed")} | {
        "date_conflicts": len(cp.get("pairs", []))}
    limits = quotas._global_limits(conn)
    images = {"enforced": quotas.enforced(conn), "daily_cap": limits["quota_image_requests_per_day"],
              "created_24h": _one(conn, "SELECT COUNT(*) FROM image_research_requests WHERE created_at >= ?",
                                  iso(now - timedelta(days=1))),
              "queued_needs": _one(conn, "SELECT COUNT(*) FROM jobs WHERE job_type = ? AND state = 'queued'",
                                   DEFERRED_JOB),
              "deferrals_7d": _one(conn, "SELECT COUNT(*) FROM audit_log WHERE action = 'image_research.deferred' AND "
                                         "occurred_at >= ?", iso(now - timedelta(days=7))),
              "simulation": _json(root / "var" / "capacity" / "image_cap_simulation.json")}
    active_alerts = [dict(r) | {"acknowledged": notifications.acknowledged(conn, r["alert_key"], r["first_seen_at"])}
                     for r in conn.execute("SELECT * FROM alerts WHERE resolved_at IS NULL ORDER BY CASE severity "
                                           "WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, alert_key")]
    interval = _one(conn, "SELECT interval_seconds FROM schedules WHERE schedule_id = 'agents:cycle'") or 1800
    active = capacity.overview(AgentSettings(conn).all(), cycle_minutes=max(1, interval // 60))["active"]
    waiting = _one(conn, "SELECT COUNT(*) FROM jobs WHERE state = 'queued' AND job_type IN ('event_site_linked', "
                         "'event_updated')")
    open_tasks = _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status IN ('pending', 'planned', 'waiting')")
    backups = backup.listing(settings.backups)
    drill = readiness._drill(root)
    features = [
        ("Incremental operational review", "active", "runs with the daily operations review"),
        ("Local notifications (log, file outbox)", "active", "deduplicated, cooldown, retry, acknowledgement"),
        ("Recovery", "active" if recovery.enabled(conn) else "disabled", "requires explicit activation "
                                                                        "(RECOVERY_ACTIVATION.md)"),
        ("Quota enforcement", "active" if quotas.enforced(conn) else "disabled", "requires explicit activation"),
        ("Image request caps", "active" if quotas.enforced(conn) and limits["quota_image_requests_per_day"]
         else "disabled", "needs quota enforcement and a configured cap"),
        ("E-mail / webhook / desktop notifications", "disabled", "prepared; external delivery not allowed yet"),
        ("Operating profiles", "recommended", f"{capacity.RECOMMENDED_START} is the recommended start; none is "
                                              "active"),
        ("Quota and image-cap simulations", "simulated", "synthetic databases only"),
    ]
    return {
        "features": features, "review": review, "images": images,
        "alerts": {"active": active_alerts, "history": notifications.history(conn, 20),
                   "channels": {"active": list(notifications.ACTIVE_CHANNELS),
                                "disabled": notifications.DISABLED_CHANNELS}},
        "profiles": {**capacity.overview(), "compare": capacity.compare(), "active": active,
                     "previews": {name: capacity.switch_preview(active, name, waiting_events=waiting,
                                                                open_tasks=open_tasks)
                                  for name in capacity.PROFILES}},
        "quota_simulation": _json(root / "var" / "capacity" / "quota_simulation.json"),
        "recovery": {**recovery.status(conn, now), "drill": drill},
        "backup": {"latest": backups[0] if backups else None, "count": len(backups), "folder": str(settings.backups)},
        "checklist": readiness.checklist(conn, settings, root),
    }


def capacity_view(conn: sqlite3.Connection, now: datetime, report_path: Path | None = None) -> dict:
    """Phase 8.5: actual load and per-agent capacity from this database, the active limits, the proposed profiles
    (not active) and synthetic simulation results, kept apart so no simulated number reads as a measurement."""
    from . import capacity
    from .agents.settings import AgentSettings
    day = iso(now - timedelta(days=1))
    active_settings = AgentSettings(conn).all()
    interval = _one(conn, "SELECT interval_seconds FROM schedules WHERE schedule_id = 'agents:cycle'") or 1800
    active = capacity.overview(active_settings, cycle_minutes=max(1, interval // 60))["active"]
    cycles = [json.loads(r[0]) for r in conn.execute(
        "SELECT result_json FROM jobs WHERE job_type = 'agent_cycle' AND state = 'succeeded' AND finished_at >= ?",
        (day,)) if r[0]]
    executed = sum(int(c.get("executed") or 0) for c in cycles)
    per_agent = [dict(r) for r in conn.execute(
        "SELECT agent_id, COUNT(*) AS runs, SUM(status IN ('failed', 'denied')) AS failed, SUM(attempt > 1) AS retries, "
        "ROUND(AVG(tool_calls), 1) AS tool_calls_per_run, ROUND(AVG((julianday(finished_at) - julianday(started_at)) "
        "* 86400), 1) AS avg_seconds FROM agent_runs WHERE started_at >= ? GROUP BY agent_id ORDER BY runs DESC",
        (iso(now - timedelta(days=7)),))]
    queued = _one(conn, "SELECT COUNT(*) FROM jobs WHERE state = 'queued' AND job_type IN ('event_site_linked', "
                        "'event_updated')")
    open_tasks = _one(conn, "SELECT COUNT(*) FROM agent_tasks WHERE status IN ('pending', 'planned', 'waiting')")
    admission = active["model"]["intake_admission_per_day"]
    task_capacity = active["model"]["task_capacity_per_day"]
    bottlenecks = []
    at_limit = sum(1 for c in cycles if c.get("limit_reached"))
    if at_limit:
        bottlenecks.append(f"{at_limit} of {len(cycles)} agent cycles in 24 h used their whole batch")
    if queued > admission:
        bottlenecks.append(f"{queued} new or changed events wait for intake: more than one day of admission "
                           f"({admission}/day)")
    if open_tasks > 2 * task_capacity:
        bottlenecks.append(f"{open_tasks} open tasks: more than two days of task capacity")
    actual = {"cycles_24h": len(cycles), "cycles_at_batch_limit_24h": at_limit, "tasks_executed_24h": executed,
              "utilisation_24h": round(executed / task_capacity, 3) if task_capacity else 0.0,
              "notifications_waiting": queued, "open_tasks": open_tasks,
              "days_of_backlog": round((queued * capacity.TASKS_PER_INTAKE + open_tasks) / task_capacity, 2)
              if task_capacity else None,
              "per_agent_7d": per_agent, "bottlenecks": bottlenecks}
    what_if = {name: [r for r in quotas.simulate(conn, p["quotas"], now=now) if r["exceeded"]]
               for name, p in capacity.PROFILES.items()}
    report = capacity.load_report(report_path)
    return {"actual": actual, "active": active,
            "recommended": {name: {"label": p["label"], "purpose": p["purpose"], "settings": p["settings"],
                                   "agent_cycle_minutes": p["agent_cycle_minutes"], "quotas": p["quotas"],
                                   "model": capacity.model(p)} for name, p in capacity.PROFILES.items()},
            "quota_what_if": what_if, "simulated": report}
