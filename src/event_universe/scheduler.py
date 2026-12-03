from __future__ import annotations

import json
import socket
import os
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from . import audit
from .db import iso, transaction, utc_now
from .jobs import Job, JobQueue, sanitize_error

Handler = Callable[[Job], Mapping[str, Any] | None]
HEARTBEAT_STALE_AFTER = timedelta(minutes=15)


class SchedulerError(ValueError):
    pass


@dataclass(frozen=True)
class WatchdogReport:
    healthy: bool
    heartbeat_at: str | None
    paused: bool
    expired_leases: int
    failed_jobs: int
    overdue_schedules: list[str]
    failing_sources: list[str]


def worker_identity() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


class Scheduler:
    """Turns persistent recurring schedules into idempotent jobs. Safe to run from several processes."""

    def __init__(self, conn: sqlite3.Connection, queue: JobQueue | None = None):
        self.conn = conn
        self.queue = queue or JobQueue(conn)

    def ensure(self, schedule_id: str, job_type: str, payload: Mapping[str, Any], interval: timedelta, *,
               first_run: datetime | None = None, now: datetime | None = None) -> bool:
        """Create a schedule if missing. Existing schedules keep their state. Returns True if created."""
        if interval < timedelta(minutes=1):
            raise SchedulerError("interval must be at least one minute")
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            cursor = self.conn.execute(
                "INSERT INTO schedules(schedule_id, job_type, payload_json, interval_seconds, next_run_at, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(schedule_id) DO NOTHING",
                (schedule_id, job_type, json.dumps(dict(payload), sort_keys=True),
                 int(interval.total_seconds()), iso(first_run) if first_run else now_s, now_s, now_s))
        return cursor.rowcount == 1

    def set_interval(self, schedule_id: str, interval: timedelta, now: datetime | None = None) -> None:
        if interval < timedelta(minutes=1):
            raise SchedulerError("interval must be at least one minute")
        self._update(schedule_id, "interval_seconds = ?", (int(interval.total_seconds()),), now)

    def set_enabled(self, schedule_id: str, enabled: bool, now: datetime | None = None) -> None:
        self._update(schedule_id, "enabled = ?", (int(enabled),), now)

    def set_paused(self, paused: bool, now: datetime | None = None) -> None:
        with transaction(self.conn):
            self.conn.execute("UPDATE scheduler_state SET paused = ?, updated_at = ? WHERE id = 1",
                              (int(paused), iso(now or utc_now())))
            audit.record(self.conn, "scheduler", "scheduler.paused" if paused else "scheduler.resumed",
                         "scheduler", "1", {}, now)

    def tick(self, *, owner: str | None = None, now: datetime | None = None) -> list[str]:
        """Recover expired leases, enqueue due schedules, record a heartbeat. Returns enqueued job ids."""
        now_dt = now or utc_now()
        now_s = iso(now_dt)
        enqueued: list[str] = []
        with transaction(self.conn):
            self.conn.execute("UPDATE scheduler_state SET heartbeat_at = ?, heartbeat_owner = ?, updated_at = ? "
                              "WHERE id = 1", (now_s, owner or worker_identity(), now_s))
            self.queue.recover_expired(now_dt)
            if self.conn.execute("SELECT paused FROM scheduler_state WHERE id = 1").fetchone()["paused"]:
                return enqueued
            due = self.conn.execute(
                "SELECT * FROM schedules WHERE enabled = 1 AND next_run_at <= ? ORDER BY next_run_at",
                (now_s,)).fetchall()
            for schedule in due:
                slot = schedule["next_run_at"]
                # The slot is part of the key, so a crash or a second process cannot enqueue it twice.
                job_id, created = self.queue.enqueue(
                    schedule["job_type"], json.loads(schedule["payload_json"]),
                    f"schedule:{schedule['schedule_id']}:{slot}", now=now_dt)
                interval = timedelta(seconds=schedule["interval_seconds"])
                next_run = datetime.fromisoformat(slot) + interval
                if next_run <= now_dt:  # missed slots (machine was off) are skipped, not replayed
                    missed = (now_dt - next_run) // interval + 1
                    next_run += interval * missed
                self.conn.execute(
                    "UPDATE schedules SET next_run_at = ?, last_enqueued_at = ?, last_job_id = ?, updated_at = ? "
                    "WHERE schedule_id = ?", (iso(next_run), now_s, job_id, now_s, schedule["schedule_id"]))
                if created:
                    enqueued.append(job_id)
        return enqueued

    def watchdog(self, now: datetime | None = None) -> WatchdogReport:
        now_dt = now or utc_now()
        now_s = iso(now_dt)
        state = self.conn.execute("SELECT * FROM scheduler_state WHERE id = 1").fetchone()
        heartbeat = state["heartbeat_at"]
        stale = heartbeat is None or now_dt - datetime.fromisoformat(heartbeat) > HEARTBEAT_STALE_AFTER
        expired = self.conn.execute("SELECT COUNT(*) FROM jobs WHERE state = 'running' AND lease_expires_at < ?",
                                    (now_s,)).fetchone()[0]
        failed = self.conn.execute("SELECT COUNT(*) FROM jobs WHERE state = 'failed'").fetchone()[0]
        overdue = [row[0] for row in self.conn.execute(
            "SELECT schedule_id FROM schedules WHERE enabled = 1 AND next_run_at < ?",
            (iso(now_dt - HEARTBEAT_STALE_AFTER),))]
        failing = []
        for (source_id,) in self.conn.execute("SELECT DISTINCT source_id FROM source_runs"):
            recent = [row[0] for row in self.conn.execute(
                "SELECT status FROM source_runs WHERE source_id = ? AND status != 'running' "
                "ORDER BY started_at DESC LIMIT 3", (source_id,))]
            if len(recent) == 3 and all(status == "failed" for status in recent):
                failing.append(source_id)
        healthy = not stale and not expired and not overdue and not failing and not state["paused"]
        return WatchdogReport(healthy, heartbeat, bool(state["paused"]), expired, failed, overdue, failing)

    def _update(self, schedule_id: str, assignment: str, params: tuple, now: datetime | None) -> None:
        with transaction(self.conn):
            cursor = self.conn.execute(
                f"UPDATE schedules SET {assignment}, updated_at = ? WHERE schedule_id = ?",
                (*params, iso(now or utc_now()), schedule_id))
            if cursor.rowcount != 1:
                raise SchedulerError(f"unknown schedule {schedule_id!r}")


class Worker:
    """Claims and executes jobs for the job types it has handlers for."""

    def __init__(self, conn: sqlite3.Connection, handlers: Mapping[str, Handler], *,
                 worker_id: str | None = None, lease_seconds: int = 1800, retry_delay_seconds: int = 300):
        self.queue = JobQueue(conn)
        self.handlers = dict(handlers)
        self.worker_id = worker_id or worker_identity()
        self.lease_seconds = lease_seconds
        self.retry_delay_seconds = retry_delay_seconds

    def run_once(self, now: datetime | None = None) -> tuple[Job, str] | None:
        if not self.handlers:
            return None
        job = self.queue.claim(self.worker_id, lease_seconds=self.lease_seconds,
                               job_types=self.handlers, now=now)
        if job is None:
            return None
        try:
            result = self.handlers[job.job_type](job)
        except Exception as exc:  # every failure is recorded on the job, never crashes the loop
            return job, self.queue.fail(job.job_id, self.worker_id, sanitize_error(exc),
                                        retry_delay_seconds=self.retry_delay_seconds, now=now)
        self.queue.complete(job.job_id, self.worker_id, result or {}, now=now)
        return job, "succeeded"

    def run_until_idle(self, max_jobs: int = 100, now: datetime | None = None) -> list[tuple[str, str]]:
        done = []
        for _ in range(max_jobs):
            outcome = self.run_once(now)
            if outcome is None:
                break
            done.append((outcome[0].job_type, outcome[1]))
        return done


def run_loop(scheduler: Scheduler, worker: Worker, *, tick_seconds: float = 60,
             iterations: int | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
    count = 0
    while iterations is None or count < iterations:
        scheduler.tick(owner=worker.worker_id)
        worker.run_until_idle()
        count += 1
        if iterations is None or count < iterations:
            sleep(tick_seconds)
