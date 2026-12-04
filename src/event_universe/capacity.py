"""Capacity planning (Phase 8.5): three proposed operating profiles, an analytic throughput model and the isolated
scenario runs that measure them on synthetic databases.

Proposals only. Nothing in this module writes a setting, a quota or a schedule of any installation; the profiles
are applied exclusively to the fresh synthetic databases that `loadtest.run` creates (and that refuse the real
database). Switching a profile on for real is an owner decision made through the existing settings commands."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

# Tasks per unit of work, from the orchestrator's plans.
TASKS_PER_INTAKE = 3          # verify, enrich, assess
TASKS_PER_ARTICLE = 6         # research, draft, images, SEO, GEO, Editor-in-Chief
TASKS_PER_REVISION = 4        # revise, SEO, GEO, Editor-in-Chief
DAILY_TASKS = 3               # trend scan + selection, operations review
# Configuration proposals are versioned: a change of any value bumps the version and is described in CHANGES.
PROFILES_VERSION = "2026-11-15.2"
CHANGES = {"2026-11-15.1": "Phase 8.5: three profiles from the capacity runs",
           "2026-11-15.2": "Phase 8.6: daily and per-site image-request caps from the cap simulation; Conservative "
                            "marked as the recommended starting profile"}
RECOMMENDED_START = "conservative"

PROFILES: dict[str, dict[str, Any]] = {
    "conservative": {
        "label": "Conservative",
        "purpose": "Careful start: one site (EventCPH), a few hundred events, a person reads every article.",
        "agent_cycle_minutes": 30,
        "settings": {"max_tasks_per_batch": 15, "max_new_workflows_per_cycle": 5, "max_task_attempts": 3,
                     "retry_backoff_seconds": 600, "task_lease_seconds": 900, "max_concurrent_tasks": 1,
                     "max_selected_opportunities_per_week": 3},
        "quotas": {"quota_pipeline_runs_per_day": 300, "quota_research_tasks_per_day": 300,
                   "quota_articles_per_week": 5, "quota_image_requests_per_day": 100, "quota_retries_per_day": 30,
                   "quota_site_tasks_per_day": 500, "quota_site_articles_per_week": 3,
                   "quota_site_image_requests_per_day": 60},
        "pause_conditions": [
            "agent failure rate over 24 h above 10 % (alert, owner decides)",
            "more than 30 retries in 24 h (retry quota pauses further retries)",
            "a recovery decision is waiting (nothing resumes it automatically)",
            "a quota is reached (new work waits for the window; nothing is dropped)",
        ],
    },
    "standard": {
        "label": "Standard",
        "purpose": "Normal operation: 1-3 sites, up to about 2,500 upcoming events, a steady flow of articles.",
        "agent_cycle_minutes": 30,
        "settings": {"max_tasks_per_batch": 25, "max_new_workflows_per_cycle": 10, "max_task_attempts": 3,
                     "retry_backoff_seconds": 300, "task_lease_seconds": 900, "max_concurrent_tasks": 1,
                     "max_selected_opportunities_per_week": 5},
        "quotas": {"quota_pipeline_runs_per_day": 600, "quota_research_tasks_per_day": 600,
                   "quota_articles_per_week": 10, "quota_image_requests_per_day": 150, "quota_retries_per_day": 60,
                   "quota_site_tasks_per_day": 1000, "quota_site_articles_per_week": 5,
                   "quota_site_image_requests_per_day": 75},
        "pause_conditions": [
            "agent failure rate over 24 h above 15 %",
            "more than 60 retries in 24 h",
            "open-task backlog larger than two days of task capacity",
            "a recovery decision is waiting",
            "a quota is reached",
        ],
    },
    "high_volume": {
        "label": "High volume",
        "purpose": "Several regional sites with overlapping areas, 5,000-10,000 upcoming events.",
        "agent_cycle_minutes": 15,
        "settings": {"max_tasks_per_batch": 50, "max_new_workflows_per_cycle": 20, "max_task_attempts": 3,
                     "retry_backoff_seconds": 300, "task_lease_seconds": 900, "max_concurrent_tasks": 1,
                     "max_selected_opportunities_per_week": 15},
        "quotas": {"quota_pipeline_runs_per_day": 2500, "quota_research_tasks_per_day": 2500,
                   "quota_articles_per_week": 30, "quota_image_requests_per_day": 300, "quota_retries_per_day": 200,
                   "quota_site_tasks_per_day": 6000, "quota_site_articles_per_week": 15,
                   "quota_site_image_requests_per_day": 150},
        "pause_conditions": [
            "agent failure rate over 24 h above 15 %",
            "more than 200 retries in 24 h",
            "a scheduler run takes longer than the 15-minute interval three times in a row",
            "open-task backlog larger than two days of task capacity",
            "a recovery decision is waiting",
            "a quota is reached",
        ],
    },
}

REASONS = {
    "max_tasks_per_batch": "tasks one agent cycle may execute; with the cycle interval it sets the task capacity",
    "max_new_workflows_per_cycle": "new event intakes admitted per cycle (3 tasks each); keeps room in every batch "
                                   "for production and daily work",
    "agent_cycle_minutes": "how often the agent cycle runs (the Windows task runs every 15 minutes)",
    "max_task_attempts": "a transient error gets two more chances; deterministic errors are not retried",
    "retry_backoff_seconds": "wait before a retry, multiplied by the attempt number",
    "task_lease_seconds": "a task held longer than this is treated as interrupted (crash detection)",
    "max_concurrent_tasks": "agent tasks running at the same time, each worker on its own connection (SQLite WAL); "
                            "agents mostly wait for web pages or an AI provider",
    "max_selected_opportunities_per_week": "editorial cap on stories selected per week (central articles)",
    "quota_pipeline_runs_per_day": "workflows that do work per 24 h (intakes, daily runs, productions)",
    "quota_research_tasks_per_day": "event verifications and story research per 24 h (web reads)",
    "quota_articles_per_week": "new central articles per 7 days",
    "quota_image_requests_per_day": "image-research requests per 24 h; the needs scan opens up to 2 × 200 a day",
    "quota_retries_per_day": "retried agent runs per 24 h; many retries mean something is wrong",
    "quota_site_tasks_per_day": "tasks for events one site shows; overlapping sites count shared events for each "
                                "site, so the limit is a ceiling near the task capacity, not a share",
    "quota_site_articles_per_week": "articles whose events one site shows",
    "quota_site_image_requests_per_day": "new image requests whose events one site shows; a need is queued only when "
                                         "every site it belongs to is full",
}


def model(profile: dict[str, Any], *, revision_share: float = 0.5) -> dict[str, Any]:
    """Analytic steady-state capacity of a profile: what the limits admit, not what the hardware does."""
    s, q = profile["settings"], profile.get("quotas", {})
    cycles = 24 * 60 / profile["agent_cycle_minutes"]
    task_capacity = s["max_tasks_per_batch"] * cycles
    admission = s["max_new_workflows_per_cycle"] * cycles
    article_tasks_day = s["max_selected_opportunities_per_week"] * (
        TASKS_PER_ARTICLE + revision_share * TASKS_PER_REVISION) / 7
    for_intake = task_capacity - DAILY_TASKS - article_tasks_day
    limits = {"task_capacity": for_intake / TASKS_PER_INTAKE, "admission": admission}
    if q.get("quota_pipeline_runs_per_day"):
        limits["quota_pipeline_runs_per_day"] = q["quota_pipeline_runs_per_day"] - 2 - \
            s["max_selected_opportunities_per_week"] / 7
    if q.get("quota_research_tasks_per_day"):
        limits["quota_research_tasks_per_day"] = q["quota_research_tasks_per_day"] - \
            s["max_selected_opportunities_per_week"] / 7
    binding = min(limits, key=limits.get)
    events_day = max(0.0, limits[binding])
    return {
        "cycles_per_day": round(cycles), "task_capacity_per_day": round(task_capacity),
        "intake_admission_per_day": round(admission), "article_tasks_per_day": round(article_tasks_day, 1),
        "new_events_per_day": round(events_day), "binding_limit": binding,
        "articles_per_week": min(s["max_selected_opportunities_per_week"], q.get("quota_articles_per_week") or 10 ** 9),
        "hours_to_absorb": {str(n): round(n / events_day * 24, 1) if events_day else None
                            for n in (100, 500, 1000, 2500, 5000, 10000)},
        "utilisation_at": {str(n): round(min(1.0, (n * TASKS_PER_INTAKE / 7 + DAILY_TASKS + article_tasks_day)
                                             / task_capacity), 3)
                           for n in (100, 500, 1000, 2500, 5000, 10000)},
    }


def compare() -> list[dict[str, Any]]:
    """Every setting and quota side by side, with the reason and whether the profiles differ."""
    rows = []
    keys = [("agent_cycle_minutes", None)] + [(k, "settings") for k in PROFILES["standard"]["settings"]] + \
        [(k, "quotas") for k in PROFILES["standard"]["quotas"]]
    for key, group in keys:
        values = {name: (p[key] if group is None else p[group].get(key)) for name, p in PROFILES.items()}
        rows.append({"key": key, "kind": group or "schedule", "values": values, "reason": REASONS.get(key, ""),
                     "differs": len(set(values.values())) > 1})
    return rows


def queue_delay_hours(model_: dict[str, Any], *, waiting_events: int, open_tasks: int) -> float | None:
    """Hours until today's backlog is absorbed at the modelled capacity (new arrivals not counted)."""
    capacity = model_["task_capacity_per_day"]
    return round((waiting_events * TASKS_PER_INTAKE + open_tasks) / capacity * 24, 1) if capacity else None


def switch_preview(active: dict[str, Any], target: str, *, waiting_events: int, open_tasks: int) -> dict[str, Any]:
    """What a switch from the active settings to a profile would change. A preview: nothing is applied."""
    profile = PROFILES[target]
    before, after = model(active), model(profile)
    changes = {k: {"active": active["settings"].get(k), "profile": v} for k, v in profile["settings"].items()
               if active["settings"].get(k) != v}
    if active.get("agent_cycle_minutes") != profile["agent_cycle_minutes"]:
        changes["agent_cycle_minutes"] = {"active": active.get("agent_cycle_minutes"),
                                          "profile": profile["agent_cycle_minutes"]}
    return {"profile": target, "version": PROFILES_VERSION, "simulated": True, "changes": changes,
            "quotas": profile["quotas"],
            "new_events_per_day": {"active": before["new_events_per_day"], "profile": after["new_events_per_day"]},
            "queue_delay_hours": {"active": queue_delay_hours(before, waiting_events=waiting_events,
                                                               open_tasks=open_tasks),
                                  "profile": queue_delay_hours(after, waiting_events=waiting_events,
                                                               open_tasks=open_tasks)},
            "consequences": [
                "more than the modelled new events per day: the intake queue grows and latency rises by about one "
                "day per day of excess",
                "events whose date passes before intake are skipped (13 % in a 10,000-event burst on Standard)",
                "with quota enforcement on, work over a quota waits for the 24-hour window; nothing is dropped",
                "image needs over the daily cap are queued for the next window, highest editorial value first"]}


def overview(settings: dict[str, Any] | None = None, cycle_minutes: int = 30) -> dict[str, Any]:
    """Profiles with their reasons and modelled capacity, plus (optionally) the model of the active settings."""
    out = {"note": "PROPOSALS — none of these profiles is active; switching one on is an owner decision",
           "version": PROFILES_VERSION, "changes": CHANGES, "recommended_start": RECOMMENDED_START,
           "profiles": {name: {**p, "model": model(p)} for name, p in PROFILES.items()}, "reasons": REASONS}
    if settings is not None:
        active = {"agent_cycle_minutes": cycle_minutes,
                  "settings": {k: settings[k] for k in PROFILES["standard"]["settings"] if k in settings}}
        out["active"] = {**active, "model": model(active)}
    return out


def summary(result: dict[str, Any]) -> dict[str, Any]:
    """The comparable figures of one scenario run (snapshots dropped)."""
    keys = ("run_label", "scenario", "events", "agent_cycle_minutes", "settings", "drained", "simulated_hours",
            "wall_seconds", "tasks_created", "agent_runs", "tool_calls", "retries", "retry_rate", "failed_runs",
            "failure_rate", "failure_reasons", "queue_max_notifications", "queue_max_open_tasks", "after_24h",
            "intake_latency_hours", "workflows", "workflows_completed", "workflows_open", "superseded_daily_runs",
            "expired_stories", "agent_cycles", "agent_cycles_at_batch_limit", "handler_timings", "per_agent",
            "concurrency", "content", "briefs", "image_requests", "dossiers_current", "multi_site", "dashboard",
            "integrity", "bottlenecks", "heap_peak_mb", "sql_per_event", "quota_probe")
    return {k: result.get(k) for k in keys}


def run_matrix(out_dir: Path, plan: list[dict[str, Any]], report: Path) -> dict[str, Any]:
    """Execute scenario runs (each on its own new synthetic database) and write one report."""
    from . import loadtest
    if report.suffix.lower() != ".json":
        raise ValueError("the capacity report must be a .json file")
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {"runs": {}}
    for item in plan:
        profile = PROFILES.get(item.get("profile") or "")
        label = item.get("label") or f"{item.get('profile') or 'current'}_{item['scenario']}"
        result = loadtest.run(
            out_dir / f"{label}_{item['events']}.sqlite3", item["events"], scenario=item["scenario"],
            settings=profile["settings"] if profile else None, trace_memory=False, label=label,
            agent_cycle_every=timedelta(minutes=profile["agent_cycle_minutes"] if profile else 30),
            quota_probe={name: p["quotas"] for name, p in PROFILES.items()}, report_dir=None,
            max_days=item.get("max_days", 40))
        existing["runs"][f"{label}_{item['events']}"] = summary(result)
        existing.update({"synthetic": True, "label": "SYNTHETIC TEST DATA — simulations, not production figures",
                         "profiles": overview()["profiles"]})
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(existing, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return existing


def _ro(path: str):
    import sqlite3
    conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def image_cap_metrics(db_path: str) -> dict[str, Any]:
    """Coverage, deferrals, site distribution and priority quality of one image-cap run (read-only)."""
    from . import quotas
    conn = _ro(db_path)
    try:
        q = lambda sql, *p: conn.execute(sql, p).fetchone()[0]  # noqa: E731
        end = q("SELECT MAX(started_at) FROM operation_runs")
        today = end[:10]
        open_req = "(SELECT 1 FROM image_research_requests r WHERE r.target_type = ? AND r.target_id = {})"
        sites = {r["domain"]: len(quotas.site_image_requests(conn, r["site_id"], ""))
                 for r in conn.execute("SELECT site_id, domain FROM sites ORDER BY domain")}
        lead = [r[0] for r in conn.execute(
            "SELECT julianday(e.start_date) - julianday(substr(q.created_at, 1, 10)) FROM image_research_requests q "
            "JOIN events e ON e.event_id = q.target_id WHERE q.target_type = 'event' ORDER BY 1")]
        return {
            "requests_created": q("SELECT COUNT(*) FROM image_research_requests"),
            "deferrals_recorded": q("SELECT COUNT(*) FROM audit_log WHERE action = 'image_research.deferred'"),
            "still_queued": q("SELECT COUNT(*) FROM jobs WHERE job_type = 'image_request_deferred' AND state = 'queued'"),
            "max_requests_one_day": q("SELECT COALESCE(MAX(n), 0) FROM (SELECT COUNT(*) AS n FROM "
                                      "image_research_requests GROUP BY substr(created_at, 1, 10))"),
            "upcoming_events_without_image_coverage": q(
                "SELECT COUNT(DISTINCT e.event_id) FROM events e JOIN event_site_links l ON l.event_id = e.event_id "
                "AND l.active = 1 WHERE e.start_date >= ? AND e.event_status NOT IN ('cancelled', 'archived') AND NOT "
                "EXISTS " + open_req.format("e.event_id"), today, "event"),
            "events_within_7_days_without_coverage": q(
                "SELECT COUNT(DISTINCT e.event_id) FROM events e JOIN event_site_links l ON l.event_id = e.event_id "
                "AND l.active = 1 WHERE e.start_date BETWEEN ? AND date(?, '+7 day') AND e.event_status NOT IN "
                "('cancelled', 'archived') AND NOT EXISTS " + open_req.format("e.event_id"), today, today, "event"),
            "articles_without_image_coverage": q(
                "SELECT COUNT(*) FROM content_items i WHERE i.status IN ('approved', 'in_review', 'unresolved') AND "
                "NOT EXISTS " + open_req.format("i.content_id"), "article"),
            "requests_by_site": sites,
            "median_days_to_event_at_request": lead[len(lead) // 2] if lead else None,
            "share_of_requests_for_events_within_14_days": round(sum(1 for d in lead if d <= 14) / len(lead), 3)
            if lead else None,
        }
    finally:
        conn.close()


def image_cap_simulation(out_dir: Path, caps: list[int | None], *, events: int = 1000,
                         scenario: str = "normal_week", site_cap: int | None = None) -> dict[str, Any]:
    """Seven simulated days per cap on new synthetic databases (enforcement switched on there only)."""
    from . import loadtest
    runs = {}
    for cap in caps:
        config = {"quota_image_requests_per_day": cap or 0}
        if site_cap:
            config["quota_site_image_requests_per_day"] = site_cap
        result = loadtest.run(out_dir / f"imagecap_{cap or 'none'}_{events}.sqlite3", events, scenario=scenario,
                              trace_memory=False, max_days=8, label=f"imagecap_{cap or 'none'}",
                              settings={"quota_enforcement": 1}, config=config)
        runs[str(cap or "none")] = {"cap": cap, "site_cap": site_cap, "drained": result["drained"],
                                    "failed_runs": result["failed_runs"], "integrity": result["integrity"],
                                    **image_cap_metrics(result["database"])}
    return {"synthetic": True, "label": "SYNTHETIC TEST DATA — image request cap simulation",
            "events": events, "scenario": scenario, "runs": runs}


def quota_metrics(db_path: str) -> dict[str, Any]:
    """When which quota would have paused what, and which sites it touched (read-only)."""
    conn = _ro(db_path)
    try:
        q = lambda sql, *p: conn.execute(sql, p).fetchone()[0]  # noqa: E731
        pauses = [dict(r) for r in conn.execute(
            "SELECT a.occurred_at, json_extract(a.detail_json, '$.quota') AS quota, json_extract(a.detail_json, "
            "'$.resume_at') AS resume_at, w.workflow_type, w.subject_id FROM audit_log a JOIN workflows w ON "
            "w.workflow_id = a.entity_id WHERE a.action = 'workflow.paused_quota' ORDER BY a.occurred_at")]
        by_quota: dict[str, dict] = {}
        for p in pauses:
            entry = by_quota.setdefault(p["quota"], {"first_at": p["occurred_at"], "last_at": p["occurred_at"],
                                                     "workflows_paused": 0, "by_type": {}})
            entry["last_at"] = p["occurred_at"]
            entry["workflows_paused"] += 1
            entry["by_type"][p["workflow_type"]] = entry["by_type"].get(p["workflow_type"], 0) + 1
        affected = [r[0] for r in conn.execute(
            "SELECT DISTINCT s.domain FROM audit_log a JOIN workflows w ON w.workflow_id = a.entity_id JOIN "
            "event_site_links l ON l.active = 1 AND (l.event_id = w.subject_id OR l.event_id IN (SELECT value FROM "
            "opportunities o, json_each(o.event_ids_json) WHERE o.opportunity_id = w.subject_id)) JOIN sites s ON "
            "s.site_id = l.site_id WHERE a.action = 'workflow.paused_quota' ORDER BY 1")]
        paused_wf = "(SELECT entity_id FROM audit_log WHERE action = 'workflow.paused_quota')"
        return {
            "quotas_exceeded": by_quota,
            # The first tasks of a paused workflow wait (completion clears the wait reason, so count by workflow).
            "tasks_paused": q(f"SELECT COUNT(*) FROM agent_tasks t WHERE t.workflow_id IN {paused_wf} AND NOT EXISTS "
                              "(SELECT 1 FROM task_dependencies d WHERE d.task_id = t.task_id)"),
            "tasks_still_paused_at_end": q("SELECT COUNT(*) FROM agent_tasks WHERE status = 'waiting' AND wait_reason "
                                           "LIKE 'quota:%'"),
            "tasks_continued": q(f"SELECT COUNT(*) FROM agent_tasks WHERE status = 'completed' AND workflow_id NOT IN "
                                 f"{paused_wf}"),
            "articles_postponed": [dict(r) for r in conn.execute(
                "SELECT o.title, json_extract(a.detail_json, '$.quota') AS quota, a.occurred_at FROM audit_log a JOIN "
                "workflows w ON w.workflow_id = a.entity_id JOIN opportunities o ON o.opportunity_id = w.subject_id "
                "WHERE a.action = 'workflow.paused_quota' AND w.workflow_type = 'content_production' ORDER BY 3")],
            "image_needs_queued": q("SELECT COUNT(*) FROM audit_log WHERE action = 'image_research.deferred'"),
            "retries_postponed": q("SELECT COUNT(*) FROM agent_tasks WHERE error LIKE '%retry paused%'"),
            "sites_affected": affected,
            "workflows_completed": q("SELECT COUNT(*) FROM workflows WHERE status = 'completed'"),
            "articles": {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM content_items GROUP BY 1")},
        }
    finally:
        conn.close()


def quota_enforcement_simulation(out_dir: Path, *, profile: str = RECOMMENDED_START, events: int = 1000,
                                 scenario: str = "normal_week", days: int = 7) -> dict[str, Any]:
    """A seven-day period with the profile's quotas enforced, next to the same period without enforcement."""
    from . import loadtest
    p = PROFILES[profile]
    runs = {}
    for enforced in (False, True):
        label = f"quota_{profile}_{'enforced' if enforced else 'observed'}"
        result = loadtest.run(out_dir / f"{label}_{events}.sqlite3", events, scenario=scenario, trace_memory=False,
                              max_days=days, label=label, config=p["quotas"],
                              settings={**p["settings"], "quota_enforcement": int(enforced)},
                              agent_cycle_every=timedelta(minutes=p["agent_cycle_minutes"]),
                              quota_probe={profile: p["quotas"]})
        runs["enforced" if enforced else "observed"] = {
            "simulated_hours": result["simulated_hours"], "drained": result["drained"],
            "would_exceed": {k: v for k, v in (result["quota_probe"] or {}).get(profile, {}).items()
                             if v["first_exceeded_at"]},
            "failed_runs": result["failed_runs"], "integrity": result["integrity"], "content": result["content"],
            "tasks_created": result["tasks_created"], **quota_metrics(result["database"])}
    return {"synthetic": True, "label": "SYNTHETIC TEST DATA — simulated quota enforcement, nothing enforced for "
                                        "real", "profile": profile, "version": PROFILES_VERSION, "events": events,
            "scenario": scenario, "days": days, "quotas": p["quotas"], "runs": runs}


def load_report(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if data.get("synthetic") else None
