"""Operational runtime: single-instance lock, logging, backlog monitoring, alerts and run history."""
from __future__ import annotations

import json
import logging
import os
import socket
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Iterator

from .db import iso, transaction, utc_now
from .jobs import sanitize_error
from .scheduler import Scheduler, Worker

LOGGER = logging.getLogger("event_universe")
LOGGER.addHandler(logging.NullHandler())  # silent unless configure_logging() is called

# Notification job types and who is meant to consume them (none is consumed before Phase 4/5).
NOTIFICATION_TYPES = {
    "event_site_linked": ("an event entered a site's area",
                          "Phase 3 agent orchestrator, event intake via agent_cycle (originally planned for Phase 4)"),
    "event_site_unlinked": ("an event left a site's area", "Phase 5 publishing engine (retract site content)"),
    "event_updated": ("a linked event changed", "Phase 3 agent orchestrator (re-intake), via agent_cycle"),
    "event_cancelled": ("a linked event was cancelled", "Phase 5 publishing + Phase 6 social (retract/announce)"),
}
# Job types consumed directly by the agent cycle rather than by a worker handler.
AGENT_CONSUMED = ("event_site_linked", "event_updated")
BACKLOG_WARNING = 1000
BACKLOG_CRITICAL = 10000
BACKLOG_MAX_AGE = timedelta(days=30)
# Three missed 15-minute task runs before alerting, so a manual check between runs is not a false alarm.
HEARTBEAT_ALERT_AFTER = timedelta(minutes=45)


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def single_instance(lock_path: Path) -> Iterator[None]:
    """OS-level exclusive lock; released automatically if the process dies."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+b")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise AlreadyRunning(f"another Event Universe run holds {lock_path}") from None
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


def configure_logging(log_dir: Path, level: int = logging.INFO) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "event-universe.log"
    if not any(isinstance(h, RotatingFileHandler) and Path(h.baseFilename) == path.resolve()
               for h in LOGGER.handlers):
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        LOGGER.addHandler(handler)
    LOGGER.setLevel(level)
    return path


@dataclass(frozen=True)
class BacklogEntry:
    job_type: str
    meaning: str
    consumer: str
    has_handler: bool
    queued: int
    running: int
    failed: int
    oldest_queued_at: str | None
    superseded: int


def backlog(conn: sqlite3.Connection, handled: set[str]) -> list[BacklogEntry]:
    """Per job type: what is waiting, since when, and whether anything consumes it yet."""
    entries = []
    for row in conn.execute(
            "SELECT job_type, SUM(state = 'queued') AS queued, SUM(state = 'running') AS running, "
            "SUM(state = 'failed') AS failed, MIN(CASE WHEN state = 'queued' THEN created_at END) AS oldest "
            "FROM jobs GROUP BY job_type ORDER BY job_type"):
        meaning, consumer = NOTIFICATION_TYPES.get(row["job_type"], ("operational job", "this process"))
        entries.append(BacklogEntry(row["job_type"], meaning, consumer, row["job_type"] in handled,
                                    row["queued"] or 0, row["running"] or 0, row["failed"] or 0, row["oldest"],
                                    _superseded(conn, row["job_type"])))
    return entries


def _superseded(conn: sqlite3.Connection, job_type: str) -> int:
    """Queued notifications already replaced by a newer state (later link version or event version)."""
    if job_type in ("event_site_linked", "event_site_unlinked"):
        return conn.execute(
            "SELECT COUNT(*) FROM jobs j JOIN event_site_links l "
            "ON l.event_id = json_extract(j.payload_json, '$.event_id') "
            "AND l.site_id = json_extract(j.payload_json, '$.site_id') "
            "WHERE j.job_type = ? AND j.state = 'queued' "
            "AND json_extract(j.payload_json, '$.link_version') < l.link_version", (job_type,)).fetchone()[0]
    if job_type in ("event_updated", "event_cancelled"):
        return conn.execute(
            "SELECT COUNT(*) FROM jobs j JOIN events e ON e.event_id = json_extract(j.payload_json, '$.event_id') "
            "WHERE j.job_type = ? AND j.state = 'queued' "
            "AND json_extract(j.payload_json, '$.event_version') < e.version", (job_type,)).fetchone()[0]
    return 0


def evaluate_alerts(conn: sqlite3.Connection, scheduler: Scheduler, handled: set[str], *,
                    now: datetime | None = None, extended: bool = False, settings=None) -> list[dict]:
    """Raise, refresh or resolve alerts. Returns the active alerts. ``extended`` adds the Phase 8.6 conditions
    (pipeline, agents, recovery, database, backups, quotas, data quality, queue progress) and queues a local
    notification per new alert episode."""
    now_dt = now or utc_now()
    report = scheduler.watchdog(now=now_dt)
    active: dict[str, tuple[str, str, dict]] = {}
    if report.heartbeat_at is None or now_dt - datetime.fromisoformat(report.heartbeat_at) > HEARTBEAT_ALERT_AFTER:
        active["scheduler.stale"] = ("warning", "no scheduler heartbeat recently; is the scheduled task running?",
                                     {"heartbeat_at": report.heartbeat_at})
    if report.expired_leases:
        active["jobs.expired_leases"] = ("warning", f"{report.expired_leases} running jobs lost their lease", {})
    if report.failed_jobs:
        active["jobs.failed"] = ("warning", f"{report.failed_jobs} jobs failed permanently", {})
    if report.overdue_schedules:
        active["scheduler.overdue"] = ("warning", "schedules are overdue",
                                       {"schedules": report.overdue_schedules})
    for source_id in report.failing_sources:
        active[f"source.failing.{source_id}"] = ("warning", f"source {source_id} failed 3 runs in a row", {})
    if report.paused:
        active["scheduler.paused"] = ("info", "scheduling is paused", {})
    for entry in backlog(conn, handled):
        if entry.has_handler or not entry.queued:
            continue
        age = now_dt - datetime.fromisoformat(entry.oldest_queued_at) if entry.oldest_queued_at else timedelta(0)
        detail = {"queued": entry.queued, "superseded": entry.superseded, "consumer": entry.consumer}
        if entry.queued >= BACKLOG_CRITICAL:
            active[f"backlog.{entry.job_type}"] = ("critical", f"{entry.queued} unconsumed {entry.job_type}", detail)
        elif entry.queued >= BACKLOG_WARNING or age > BACKLOG_MAX_AGE:
            active[f"backlog.{entry.job_type}"] = ("warning", f"{entry.queued} unconsumed {entry.job_type}, oldest "
                                                   f"{age.days} days", detail)
    if extended:
        from . import notifications
        active.update(notifications.detect(conn, now_dt, settings=settings))
    now_s = iso(now_dt)
    with transaction(conn):
        for key, (severity, message, detail) in active.items():
            conn.execute(
                "INSERT INTO alerts(alert_key, severity, message, detail_json, first_seen_at, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(alert_key) DO UPDATE SET severity = excluded.severity, "
                "message = excluded.message, detail_json = excluded.detail_json, last_seen_at = excluded.last_seen_at, "
                "occurrences = alerts.occurrences + 1, "
                "first_seen_at = CASE WHEN alerts.resolved_at IS NULL THEN alerts.first_seen_at ELSE excluded.first_seen_at END, "
                "resolved_at = NULL",
                (key, severity, message, json.dumps(detail, sort_keys=True), now_s, now_s))
        placeholders = ", ".join("?" for _ in active) or "''"
        conn.execute(f"UPDATE alerts SET resolved_at = ? WHERE resolved_at IS NULL AND alert_key NOT IN ({placeholders})",
                     (now_s, *active))
    for key, (severity, message, _) in active.items():
        LOGGER.log(logging.ERROR if severity == "critical" else logging.WARNING if severity == "warning"
                   else logging.INFO, "alert %s: %s", key, message)
    rows = [dict(row) for row in conn.execute(
        "SELECT * FROM alerts WHERE resolved_at IS NULL ORDER BY severity, alert_key")]
    if extended:
        from . import notifications
        notifications.enqueue(conn, rows, now_dt)
    return rows


def run_operation(conn: sqlite3.Connection, scheduler: Scheduler, worker: Worker, *,
                  command: str = "run", now: datetime | None = None, settings=None,
                  outbox: Path | None = None) -> dict:
    """One scheduled cycle: tick, work until idle, evaluate alerts; always recorded in operation_runs."""
    run_id = str(uuid.uuid4())
    with transaction(conn):
        conn.execute("INSERT INTO operation_runs(run_id, command, host, pid, status, started_at) "
                     "VALUES (?, ?, ?, ?, 'running', ?)",
                     (run_id, command, socket.gethostname(), os.getpid(), iso(now or utc_now())))
    LOGGER.info("run %s started", run_id)
    status, error, enqueued, jobs, alerts = "succeeded", "", [], [], []
    try:
        enqueued = scheduler.tick(owner=worker.worker_id, now=now)
        jobs = worker.run_until_idle(now=now)
        handled = set(worker.handlers) | (set(AGENT_CONSUMED) if "agent_cycle" in worker.handlers else set()) | \
            {"alert_notification"}
        alerts = evaluate_alerts(conn, scheduler, handled, now=now, extended=True, settings=settings)
        from . import notifications
        notifications.dispatch(conn, now=now or utc_now(), outbox=outbox)
    except Exception as exc:  # recorded and logged; the next scheduled run starts fresh
        status, error = "failed", sanitize_error(exc)
        LOGGER.exception("run %s failed", run_id)
    with transaction(conn):
        conn.execute("UPDATE operation_runs SET status = ?, finished_at = ?, enqueued = ?, jobs_json = ?, "
                     "alerts = ?, error = ? WHERE run_id = ?",
                     (status, iso(utc_now()), len(enqueued), json.dumps(jobs), len(alerts), error, run_id))
    LOGGER.info("run %s %s: enqueued=%d jobs=%s alerts=%d", run_id, status, len(enqueued), jobs, len(alerts))
    return {"run_id": run_id, "status": status, "enqueued": len(enqueued), "jobs": jobs,
            "alerts": [a["alert_key"] for a in alerts], "error": error}


def record_skipped(conn: sqlite3.Connection, reason: str, command: str = "run") -> None:
    with transaction(conn):
        conn.execute("INSERT INTO operation_runs(run_id, command, host, pid, status, started_at, finished_at, error) "
                     "VALUES (?, ?, ?, ?, 'skipped', ?, ?, ?)",
                     (str(uuid.uuid4()), command, socket.gethostname(), os.getpid(), iso(utc_now()),
                      iso(utc_now()), reason))
    LOGGER.info("run skipped: %s", reason)


def recent_runs(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    return [dict(row) for row in conn.execute(
        "SELECT run_id, command, status, started_at, finished_at, enqueued, jobs_json, alerts, error "
        "FROM operation_runs ORDER BY started_at DESC LIMIT ?", (limit,))]


def backlog_dicts(conn: sqlite3.Connection, handled: set[str]) -> list[dict]:
    return [asdict(entry) for entry in backlog(conn, handled)]
