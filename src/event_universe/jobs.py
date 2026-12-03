from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from .db import iso, transaction, utc_now

MAX_ERROR_LENGTH = 2000


class LeaseLost(RuntimeError):
    """The job is no longer leased by this worker (expired, recovered or finished)."""


@dataclass(frozen=True)
class Job:
    job_id: str
    job_type: str
    payload: dict[str, Any]
    state: str
    attempts: int
    max_attempts: int
    priority: int
    lease_owner: str | None
    lease_expires_at: str | None
    last_error: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Job":
        return cls(row["job_id"], row["job_type"], json.loads(row["payload_json"]), row["state"],
                   row["attempts"], row["max_attempts"], row["priority"], row["lease_owner"],
                   row["lease_expires_at"], row["last_error"])


def sanitize_error(error: object) -> str:
    text = " ".join(str(error).split())
    return text[:MAX_ERROR_LENGTH]


class JobQueue:
    """Durable SQLite job queue: idempotent enqueue, leased claims, retries, crash recovery."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def enqueue(self, job_type: str, payload: Mapping[str, Any], idempotency_key: str, *,
                priority: int = 100, max_attempts: int = 3, run_after: datetime | None = None,
                now: datetime | None = None) -> tuple[str, bool]:
        """Return (job_id, created). An existing key returns the existing job unchanged."""
        if not job_type or not idempotency_key or len(idempotency_key) > 500:
            raise ValueError("job_type and an idempotency_key of at most 500 characters are required")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            existing = self.conn.execute(
                "SELECT job_id FROM jobs WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if existing:
                return existing["job_id"], False
            job_id = str(uuid.uuid4())
            self.conn.execute(
                "INSERT INTO jobs(job_id, job_type, idempotency_key, payload_json, state, priority, "
                "max_attempts, run_after, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)",
                (job_id, job_type, idempotency_key, json.dumps(dict(payload), sort_keys=True),
                 priority, max_attempts, iso(run_after) if run_after else now_s, now_s, now_s))
        return job_id, True

    def claim(self, worker_id: str, *, lease_seconds: int = 300,
              job_types: Iterable[str] | None = None, now: datetime | None = None) -> Job | None:
        now_dt = now or utc_now()
        now_s = iso(now_dt)
        sql = "SELECT job_id FROM jobs WHERE state = 'queued' AND run_after <= ?"
        params: list[Any] = [now_s]
        types = list(job_types or [])
        if types:
            sql += f" AND job_type IN ({', '.join('?' for _ in types)})"
            params.extend(types)
        sql += " ORDER BY priority, run_after, created_at LIMIT 1"
        with transaction(self.conn):
            row = self.conn.execute(sql, params).fetchone()
            if row is None:
                return None
            self.conn.execute(
                "UPDATE jobs SET state = 'running', attempts = attempts + 1, lease_owner = ?, "
                "lease_expires_at = ?, updated_at = ? WHERE job_id = ? AND state = 'queued'",
                (worker_id, iso(now_dt + timedelta(seconds=lease_seconds)), now_s, row["job_id"]))
            claimed = self.conn.execute("SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
        return Job.from_row(claimed)

    def complete(self, job_id: str, worker_id: str, result: Mapping[str, Any] | None = None,
                 now: datetime | None = None) -> None:
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            cursor = self.conn.execute(
                "UPDATE jobs SET state = 'succeeded', result_json = ?, lease_owner = NULL, "
                "lease_expires_at = NULL, finished_at = ?, updated_at = ? "
                "WHERE job_id = ? AND state = 'running' AND lease_owner = ?",
                (json.dumps(dict(result or {}), sort_keys=True), now_s, now_s, job_id, worker_id))
            if cursor.rowcount != 1:
                raise LeaseLost(job_id)

    def fail(self, job_id: str, worker_id: str, error: object, *, retry_delay_seconds: int = 60,
             now: datetime | None = None) -> str:
        """Record a failure; requeue with exponential backoff until max_attempts. Returns new state."""
        now_dt = now or utc_now()
        now_s = iso(now_dt)
        with transaction(self.conn):
            row = self.conn.execute(
                "SELECT attempts, max_attempts FROM jobs WHERE job_id = ? AND state = 'running' "
                "AND lease_owner = ?", (job_id, worker_id)).fetchone()
            if row is None:
                raise LeaseLost(job_id)
            message = sanitize_error(error)
            if row["attempts"] < row["max_attempts"]:
                delay = retry_delay_seconds * 2 ** (row["attempts"] - 1)
                self.conn.execute(
                    "UPDATE jobs SET state = 'queued', run_after = ?, lease_owner = NULL, "
                    "lease_expires_at = NULL, last_error = ?, updated_at = ? WHERE job_id = ?",
                    (iso(now_dt + timedelta(seconds=delay)), message, now_s, job_id))
                return "queued"
            self.conn.execute(
                "UPDATE jobs SET state = 'failed', lease_owner = NULL, lease_expires_at = NULL, "
                "last_error = ?, finished_at = ?, updated_at = ? WHERE job_id = ?",
                (message, now_s, now_s, job_id))
            return "failed"

    def recover_expired(self, now: datetime | None = None) -> int:
        """Requeue (or fail) running jobs whose lease expired, e.g. after a crash or restart."""
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            rows = self.conn.execute(
                "SELECT job_id, attempts, max_attempts FROM jobs "
                "WHERE state = 'running' AND lease_expires_at < ?", (now_s,)).fetchall()
            for row in rows:
                exhausted = row["attempts"] >= row["max_attempts"]
                self.conn.execute(
                    "UPDATE jobs SET state = ?, lease_owner = NULL, lease_expires_at = NULL, "
                    "last_error = 'lease expired before completion', updated_at = ?, finished_at = ? "
                    "WHERE job_id = ?",
                    ("failed" if exhausted else "queued", now_s, now_s if exhausted else None,
                     row["job_id"]))
        return len(rows)

    def cancel(self, job_id: str, now: datetime | None = None) -> bool:
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            cursor = self.conn.execute(
                "UPDATE jobs SET state = 'cancelled', finished_at = ?, updated_at = ? "
                "WHERE job_id = ? AND state = 'queued'", (now_s, now_s, job_id))
        return cursor.rowcount == 1

    def counts(self) -> dict[str, int]:
        return {row["state"]: row["total"] for row in self.conn.execute(
            "SELECT state, COUNT(*) AS total FROM jobs GROUP BY state")}
