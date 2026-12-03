"""Production quotas (preparatory, deterministic). Limits live in the existing site configuration (`settings` kind:
global scope for platform totals, effective site settings for per-site limits; 0 = no limit). Usage is counted from
real records; "estimated" adds the work already waiting. Enforcement (pausing work until the window frees up) is
only active when the agent setting `quota_enforcement` is 1. Nothing here spends money or calls a provider."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from .db import iso, utc_now
from .site_config import SETTINGS, ConfigStore, defaults

DAY, WEEK = timedelta(days=1), timedelta(days=7)
GLOBAL = {
    "quota_articles_per_week": (WEEK, "SELECT created_at FROM content_items WHERE created_at >= ?"),
    "quota_research_tasks_per_day": (DAY, "SELECT created_at FROM agent_tasks WHERE task_type IN ('verify_event', "
                                          "'research_story') AND created_at >= ?"),
    "quota_image_requests_per_day": (DAY, "SELECT created_at FROM image_research_requests WHERE created_at >= ?"),
    "quota_pipeline_runs_per_day": (DAY, "SELECT created_at FROM workflows WHERE created_at >= ? AND "
                                         "summary_json NOT LIKE '%\"skipped\"%'"),
    "quota_retries_per_day": (DAY, "SELECT started_at FROM agent_runs WHERE attempt > 1 AND started_at >= ?"),
}
# Events behind a workflow: the intake subject, or the opportunity's events for production.
_WORKFLOW_EVENTS = ("SELECT w.workflow_id, w.created_at, CASE WHEN w.workflow_type = 'event_intake' THEN "
                    "json_array(w.subject_id) ELSE COALESCE(o.event_ids_json, '[]') END AS events FROM workflows w "
                    "LEFT JOIN opportunities o ON o.opportunity_id = w.subject_id WHERE w.created_at >= ?")
PENDING = {
    "quota_articles_per_week": "SELECT COUNT(*) FROM editorial_briefs WHERE status = 'approved'",
    "quota_research_tasks_per_day": "SELECT (SELECT COUNT(*) FROM agent_tasks WHERE task_type IN ('verify_event', "
                                    "'research_story') AND status IN ('pending', 'planned', 'waiting')) + (SELECT "
                                    "COUNT(*) FROM jobs WHERE state = 'queued' AND job_type IN ('event_site_linked', "
                                    "'event_updated'))",
    "quota_image_requests_per_day": "SELECT 0",
    "quota_pipeline_runs_per_day": "SELECT COUNT(*) FROM jobs WHERE state = 'queued' AND job_type IN "
                                   "('event_site_linked', 'event_updated')",
    "quota_retries_per_day": "SELECT COUNT(*) FROM agent_tasks WHERE status IN ('planned', 'waiting') AND attempts > 0",
}


class QuotaExceeded(ValueError):
    def __init__(self, key: str, message: str, resume_at: datetime):
        super().__init__(message)
        self.key, self.resume_at = key, resume_at


def enforced(conn: sqlite3.Connection) -> bool:
    from .agents.settings import AgentSettings
    return bool(int(AgentSettings(conn).get("quota_enforcement")))


def _global_limits(conn: sqlite3.Connection) -> dict[str, int]:
    data = defaults("settings")
    row = ConfigStore(conn).active("global", "settings")
    if row:
        data.update(json.loads(row["data_json"]))
    return {k: int(data.get(k) or 0) for k in GLOBAL}


SITE_KEYS = (("quota_site_tasks_per_day", DAY), ("quota_site_articles_per_week", WEEK),
             ("quota_site_image_requests_per_day", DAY))


def _site_limits(conn: sqlite3.Connection, site_id: str) -> dict[str, int]:
    data = ConfigStore(conn).effective(site_id, "settings")["data"]
    return {k: int(data.get(k) or 0) for k, _ in SITE_KEYS}


def site_image_requests(conn: sqlite3.Connection, site_id: str, since: str) -> list[str]:
    """Image requests in the window whose event (or whose article's events) the site shows."""
    rows = conn.execute(
        "SELECT DISTINCT q.request_id, q.created_at FROM image_research_requests q LEFT JOIN content_items i ON "
        "q.target_type IN ('article', 'guide') AND i.content_id = q.target_id LEFT JOIN opportunities o ON "
        "o.opportunity_id = i.opportunity_id JOIN event_site_links l ON l.site_id = ? AND l.active = 1 AND ("
        "(q.target_type = 'event' AND l.event_id = q.target_id) OR l.event_id IN (SELECT value FROM "
        "json_each(COALESCE(o.event_ids_json, '[]')))) WHERE q.created_at >= ?", (site_id, since)).fetchall()
    return sorted(r[1] for r in rows)


def _times(conn: sqlite3.Connection, sql: str, since: str) -> list[str]:
    return sorted(r[0] for r in conn.execute(sql, (since,)))


def _site_usage(conn: sqlite3.Connection, site_id: str, now: datetime) -> dict[str, list[str]]:
    linked = {r[0] for r in conn.execute("SELECT event_id FROM event_site_links WHERE site_id = ? AND active = 1",
                                         (site_id,))}
    workflows = {}
    for r in conn.execute(_WORKFLOW_EVENTS, (iso(now - WEEK),)):
        if linked & set(json.loads(r["events"] or "[]")):
            workflows[r["workflow_id"]] = r["created_at"]
    day = iso(now - DAY)
    task_times = sorted(r[1] for r in conn.execute("SELECT workflow_id, created_at FROM agent_tasks WHERE "
                                                   "created_at >= ?", (day,)) if r[0] in workflows)
    articles = sorted(r["created_at"] for r in conn.execute(
        "SELECT i.created_at, o.event_ids_json FROM content_items i LEFT JOIN opportunities o ON o.opportunity_id = "
        "i.opportunity_id WHERE i.created_at >= ?", (iso(now - WEEK),))
        if linked & set(json.loads(r["event_ids_json"] or "[]")))
    return {"quota_site_tasks_per_day": task_times, "quota_site_articles_per_week": articles,
            "quota_site_image_requests_per_day": site_image_requests(conn, site_id, day)}


def _row(key: str, scope: str, limit: int, times: list[str], pending: int, window: timedelta,
         now: datetime) -> dict:
    used = len(times)
    exceeded = bool(limit) and used >= limit
    resume = (datetime.fromisoformat(times[-limit]) + window) if exceeded else None
    return {"key": key, "label": SETTINGS[key][0], "scope": scope, "limit": limit, "used": used,
            "estimated": used + pending, "remaining": None if not limit else max(0, limit - used),
            "exceeded": exceeded, "window": "24 h" if window == DAY else "7 days",
            "resume_at": iso(resume) if resume else None}


def status(conn: sqlite3.Connection, now: datetime | None = None) -> dict:
    """Limits, usage, estimated usage and remaining capacity for every quota (global and per active site)."""
    now = now or utc_now()
    limits = _global_limits(conn)
    rows = []
    for key, (window, sql) in GLOBAL.items():
        times = _times(conn, sql, iso(now - window))
        pending = conn.execute(PENDING[key]).fetchone()[0]
        rows.append(_row(key, "global", limits[key], times, pending, window, now))
    for site in conn.execute("SELECT site_id, domain FROM sites WHERE active = 1 ORDER BY domain").fetchall():
        site_limits = _site_limits(conn, site["site_id"])
        usage = _site_usage(conn, site["site_id"], now)
        for key, window in SITE_KEYS:
            rows.append(_row(key, f"site:{site['domain']}", site_limits[key], usage[key], 0, window, now))
    from . import ai_budget
    return {"enforced": enforced(conn), "rows": rows, "exceeded": [r for r in rows if r["exceeded"]],
            "ai_budget": {"authorized": ai_budget.agent_calls_authorized(conn), **ai_budget.summary(conn)}}


def simulate(conn: sqlite3.Connection, limits: dict[str, int], now: datetime | None = None) -> list[dict]:
    """Read-only what-if: today's usage measured against proposed limits (not the configured ones). Per-site keys
    apply the same limit to every active site. Nothing is stored and nothing is paused."""
    now = now or utc_now()
    rows = []
    for key, (window, sql) in GLOBAL.items():
        if limits.get(key):
            pending = conn.execute(PENDING[key]).fetchone()[0]
            rows.append(_row(key, "global", int(limits[key]), _times(conn, sql, iso(now - window)), pending, window,
                             now))
    site_keys = [k for k, _ in SITE_KEYS if limits.get(k)]
    if site_keys:
        for site in conn.execute("SELECT site_id, domain FROM sites WHERE active = 1 ORDER BY domain").fetchall():
            usage = _site_usage(conn, site["site_id"], now)
            for key in site_keys:
                rows.append(_row(key, f"site:{site['domain']}", int(limits[key]), usage[key], 0,
                                 DAY if key.endswith("day") else WEEK, now))
    return rows


def check(conn: sqlite3.Connection, keys: list[str], *, site_ids: list[str] | None = None,
          now: datetime | None = None) -> None:
    """Raise QuotaExceeded when enforcement is on and a relevant quota is used up. Per-site quotas pause only when
    every affected site is over its limit, so one site's quota never blocks work for another site."""
    if not enforced(conn):
        return
    now = now or utc_now()
    limits = _global_limits(conn)
    for key in keys:
        if key not in GLOBAL or not limits[key]:
            continue
        window, sql = GLOBAL[key]
        row = _row(key, "global", limits[key], _times(conn, sql, iso(now - window)), 0, window, now)
        if row["exceeded"]:
            raise QuotaExceeded(key, f"{row['label']}: {row['used']} of {row['limit']} used",
                                datetime.fromisoformat(row["resume_at"]))
    site_keys = [k for k in keys if k.startswith("quota_site_")]
    if not site_ids or not site_keys:
        return
    blocked = []
    for site_id in site_ids:
        site_limits, usage = _site_limits(conn, site_id), _site_usage(conn, site_id, now)
        over = [(k, _row(k, f"site:{site_id}", site_limits[k], usage[k], 0,
                         DAY if k.endswith("day") else WEEK, now)) for k in site_keys if site_limits[k]]
        over = [(k, r) for k, r in over if r["exceeded"]]
        if not over:
            return
        blocked.append(over[0])
    key, row = blocked[0]
    resume = min(datetime.fromisoformat(r["resume_at"]) for _, r in blocked)
    raise QuotaExceeded(key, f"{row['label']}: every affected site is at its limit", resume)
