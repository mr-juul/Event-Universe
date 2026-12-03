"""Read-only health report for local and online operation. Never changes data and never calls a provider.

Each check is ``ok``, ``warn`` or ``fail``; the overall status is the worst. ``fail`` means the deployment must not
serve or schedule work (wrong schema, corrupt database, Shadow Mode off, live external actions, unsafe online
configuration). ``warn`` needs attention but is not unsafe (e.g. the scheduler is stopped, no recent backup)."""
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import datetime, timedelta
from typing import Callable

from . import ai_budget, backup
from .config import Settings
from .db import migration_status, utc_now
from .scheduler import Scheduler

BACKUP_MAX_AGE = timedelta(hours=26)
MIN_FREE_BYTES = 1_000_000_000
_ORDER = {"ok": 0, "warn": 1, "fail": 2}


def _check(name: str, status: str, detail: str) -> dict:
    return {"check": name, "status": status, "detail": detail}


def liveness(conn: sqlite3.Connection) -> bool:
    """Cheap probe for a reverse proxy or uptime monitor: database answers and the schema matches the code."""
    try:
        conn.execute("SELECT 1").fetchone()
        return migration_status(conn)["current"]
    except sqlite3.Error:
        return False


def report(conn: sqlite3.Connection, settings: Settings, *, deep: bool = False,
           clock: Callable[[], datetime] = utc_now) -> dict:
    now = clock()
    checks = []
    problems = settings.problems()
    checks.append(_check("configuration", "fail" if problems else "ok",
                         "; ".join(problems) or f"profile {settings.environment}"))
    try:
        integrity = conn.execute("PRAGMA integrity_check" if deep else "PRAGMA quick_check").fetchone()[0]
    except sqlite3.Error as exc:
        integrity = f"error: {exc}"
    checks.append(_check("database", "ok" if integrity == "ok" else "fail",
                         f"{'integrity' if deep else 'quick'} check: {integrity}"))
    status = migration_status(conn)
    if status["unknown"] or status["changed"]:
        checks.append(_check("migrations", "fail", f"database newer or altered: unknown {status['unknown']}, "
                                                   f"changed {status['changed']}"))
    elif status["pending"]:
        checks.append(_check("migrations", "warn" if settings.auto_migrate else "fail",
                             f"pending {status['pending']}" + ("" if settings.auto_migrate
                                                               else "; run `migrate apply`")))
    else:
        checks.append(_check("migrations", "ok", f"current at {status['latest_file']}"))
    if not status["applied"]:
        return {"status": "fail", "environment": settings.environment, "checks": checks}

    live = conn.execute("SELECT COUNT(*) FROM external_actions WHERE mode = 'live'").fetchone()[0]
    checks.append(_check("shadow_mode", "ok" if settings.shadow_mode and not live else "fail",
                         f"shadow mode {'on' if settings.shadow_mode else 'OFF'}; live external actions: {live}"))

    authorized = ai_budget.agent_calls_authorized(conn)
    routed = [r[0] for r in conn.execute(
        "SELECT r.role FROM provider_routes r JOIN provider_profiles p ON p.profile_id = r.profile_id "
        "WHERE p.kind != 'none'")]
    unknown_cost = conn.execute("SELECT COUNT(*) FROM ai_requests WHERE cost_status = 'unknown'").fetchone()[0]
    ai_status = "warn" if authorized or routed or unknown_cost else "ok"
    checks.append(_check("ai", ai_status, f"agent AI calls {'AUTHORIZED' if authorized else 'not authorized'}; "
                                          f"roles routed to a model: {routed or 'none'}; "
                                          f"requests with unknown cost: {unknown_cost}"))

    watchdog = Scheduler(conn).watchdog(now)
    checks.append(_check("scheduler", "ok" if watchdog.healthy else "warn",
                         f"heartbeat {watchdog.heartbeat_at or 'never'}; paused {watchdog.paused}; expired leases "
                         f"{watchdog.expired_leases}; overdue {len(watchdog.overdue_schedules)}; failing sources "
                         f"{watchdog.failing_sources or 'none'}"))
    checks.append(_check("jobs", "warn" if watchdog.failed_jobs else "ok", f"failed jobs: {watchdog.failed_jobs}"))

    backups = backup.listing(settings.backups)
    latest = backups[0] if backups else None
    if latest is None:
        checks.append(_check("backups", "warn", f"no backups in {settings.backups}"))
    else:
        created = latest["created_at"]
        age = now - datetime.fromisoformat(created) if created else None
        fresh = age is not None and age <= BACKUP_MAX_AGE
        checks.append(_check("backups", "ok" if fresh else "warn",
                             f"latest {latest['file']}" + (f", {age.total_seconds() / 3600:.1f} h old" if age
                                                            else ", no manifest")))
    try:
        free = shutil.disk_usage(settings.database_path.resolve().parent).free
        checks.append(_check("disk", "ok" if free >= MIN_FREE_BYTES else "warn", f"{free / 1e9:.1f} GB free"))
    except OSError as exc:
        checks.append(_check("disk", "warn", str(exc)))
    logs = settings.logs
    writable = logs.is_dir() and os.access(logs, os.W_OK) or not logs.exists() and os.access(
        logs.parent if logs.parent.exists() else settings.database_path.resolve().parent, os.W_OK)
    checks.append(_check("logs", "ok" if writable else "warn", str(logs)))
    overall = max((c["status"] for c in checks), key=_ORDER.__getitem__)
    return {"status": overall, "environment": settings.environment, "checks": checks}
