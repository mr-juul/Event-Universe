"""Local, provider-independent alerting (Phase 8.6).

Detection extends the existing `alerts` table (operations.evaluate_alerts) with pipeline, agent, recovery, database,
backup, quota, data-quality and queue-progress conditions. Every new alert episode (and, for unacknowledged
critical/warning alerts, every cooldown period) becomes one notification in the existing job queue: the idempotency
key gives deduplication, the job state and attempts give retry and delivery status, the audit log records sending
and acknowledgement. Channels: ``log`` (the rotating log file) and ``file`` (a local JSON-lines outbox) are active;
``windows_toast``, ``email`` and ``webhook`` are prepared and **disabled** — no external delivery in this phase."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from . import audit
from .db import iso, utc_now
from .jobs import JobQueue

JOB = "alert_notification"
COOLDOWN = {"critical": timedelta(hours=1), "warning": timedelta(hours=12), "info": None}
ACTIVE_CHANNELS = ("log", "file")
DISABLED_CHANNELS = {"windows_toast": "local desktop notifications are prepared but not enabled",
                     "email": "external e-mail delivery is disabled until a provider is approved",
                     "webhook": "external webhooks are disabled until a provider is approved"}
REPEATED_FAILURES = 3
STALLED_AFTER = timedelta(hours=2)
QUEUE_STUCK_AFTER = timedelta(hours=6)


class ChannelDisabled(RuntimeError):
    pass


def detect(conn: sqlite3.Connection, now: datetime, *, settings=None) -> dict[str, tuple[str, str, dict]]:
    """Additional alert conditions; key -> (severity, message, detail). Read-only."""
    q = lambda sql, *p: conn.execute(sql, p).fetchone()[0]  # noqa: E731
    day, out = iso(now - timedelta(days=1)), {}
    try:
        check = conn.execute("PRAGMA quick_check(1)").fetchone()[0]
    except sqlite3.Error as exc:
        check = f"error: {exc}"
    if check != "ok":
        out["database.integrity"] = ("critical", f"database check failed: {check}", {})
    failed = q("SELECT COUNT(*) FROM workflows WHERE status = 'failed' AND updated_at >= ?", day)
    if failed:
        out["pipeline.failed"] = ("warning", f"{failed} workflow(s) failed in the last 24 h", {"failed": failed})
    for agent_id, n in conn.execute("SELECT agent_id, COUNT(*) FROM agent_runs WHERE status IN ('failed', 'denied') "
                                    "AND started_at >= ? GROUP BY agent_id HAVING COUNT(*) >= ?",
                                    (day, REPEATED_FAILURES)):
        out[f"agents.repeated_failure.{agent_id}"] = ("critical" if n >= 10 else "warning",
                                                      f"{agent_id} failed {n} times in 24 h", {"failures": n})
    due = q("SELECT COUNT(*) FROM agent_tasks WHERE status = 'planned' AND run_after <= ?", iso(now - STALLED_AFTER))
    if due and not q("SELECT COUNT(*) FROM agent_runs WHERE started_at >= ?", iso(now - STALLED_AFTER)):
        out["pipeline.stalled"] = ("critical", f"{due} task(s) due for more than {STALLED_AFTER} and no agent run "
                                               "since; is the agent cycle running?", {"due": due})
    oldest = conn.execute("SELECT MIN(created_at) FROM jobs WHERE state = 'queued' AND job_type IN "
                          "('event_site_linked', 'event_updated') AND run_after <= ?", (iso(now),)).fetchone()[0]
    if oldest and now - datetime.fromisoformat(oldest) > QUEUE_STUCK_AFTER and not q(
            "SELECT COUNT(*) FROM workflows WHERE workflow_type = 'event_intake' AND created_at >= ?",
            iso(now - QUEUE_STUCK_AFTER)):
        out["queue.no_progress"] = ("critical", f"new events have waited since {oldest} and no intake started in "
                                                f"{QUEUE_STUCK_AFTER}", {"oldest": oldest})
    from . import quotas, recovery
    waiting = recovery.status(conn, now)["awaiting_decision"]
    if waiting:
        out["recovery.awaiting_decision"] = ("warning", f"{len(waiting)} interrupted task(s) wait for a recovery "
                                                        "decision on /operations", {"tasks": len(waiting)})
    events = q("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'recovery.%' AND occurred_at >= ?", day)
    if events:
        out["recovery.events"] = ("info", f"{events} recovery event(s) in the last 24 h", {"events": events})
    for row in quotas.status(conn, now)["exceeded"]:
        out[f"quota.{row['key']}.{row['scope']}"] = ("warning", f"{row['label']} reached ({row['used']} of "
                                                                f"{row['limit']}, {row['scope']})",
                                                     {"resume_at": row["resume_at"]})
    critical = q("SELECT COUNT(*) FROM quality_findings WHERE status = 'open' AND severity = 'critical'")
    if critical:
        out["quality.critical"] = ("warning", f"{critical} critical data-quality finding(s) are open",
                                   {"findings": critical})
    if settings is not None:
        from . import backup
        latest = next(iter(backup.listing(settings.backups)), None)
        created = latest and latest.get("created_at")
        if not created:
            out["backup.missing"] = ("warning", f"no verified backup in {settings.backups}", {})
        elif now - datetime.fromisoformat(created) > timedelta(days=7):
            out["backup.stale"] = ("critical", f"newest backup is from {created}", {"file": latest["file"]})
        elif now - datetime.fromisoformat(created) > timedelta(hours=26):
            out["backup.stale"] = ("warning", f"newest backup is from {created}", {"file": latest["file"]})
    return out


def acknowledged(conn: sqlite3.Connection, alert_key: str, first_seen_at: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM audit_log WHERE action = 'alert.acknowledged' AND entity_type = 'alert' "
                             "AND entity_id = ? AND json_extract(detail_json, '$.first_seen_at') = ?",
                             (alert_key, first_seen_at)).fetchone())


def acknowledge(conn: sqlite3.Connection, alert_key: str, *, actor: str, note: str = "",
                now: datetime | None = None) -> dict:
    """A person has seen the alert: no further reminders for this episode. The alert itself stays until resolved."""
    row = conn.execute("SELECT * FROM alerts WHERE alert_key = ? AND resolved_at IS NULL", (alert_key,)).fetchone()
    if row is None:
        raise ValueError(f"no active alert {alert_key}")
    if acknowledged(conn, alert_key, row["first_seen_at"]):
        return {"alert_key": alert_key, "acknowledged": True, "already": True}
    audit.record(conn, actor, "alert.acknowledged", "alert", alert_key,
                 {"first_seen_at": row["first_seen_at"], "severity": row["severity"], "note": note[:300]},
                 now or utc_now())
    return {"alert_key": alert_key, "acknowledged": True, "already": False}


def enqueue(conn: sqlite3.Connection, alerts: list[dict], now: datetime) -> int:
    """One notification per alert episode, repeated per cooldown period while unacknowledged."""
    queue, created = JobQueue(conn), 0
    for alert in alerts:
        first = alert["first_seen_at"]
        cooldown = COOLDOWN[alert["severity"]]
        if cooldown is None or acknowledged(conn, alert["alert_key"], first):
            bucket = 0  # only the first notification of the episode
        else:
            bucket = int((now - datetime.fromisoformat(first)) / cooldown)
        _, new = queue.enqueue(JOB, {"alert_key": alert["alert_key"], "severity": alert["severity"],
                                     "message": alert["message"], "first_seen_at": first, "reminder": bucket},
                               f"{JOB}:{alert['alert_key']}:{first}:{bucket}", priority=10, max_attempts=5, now=now)
        created += new
    return created


def _deliver(channel: str, payload: dict, outbox: Path | None) -> None:
    if channel in DISABLED_CHANNELS:
        raise ChannelDisabled(DISABLED_CHANNELS[channel])
    line = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if channel == "log":
        import logging
        logging.getLogger("event_universe.alerts").log(
            {"critical": logging.ERROR, "warning": logging.WARNING}.get(payload["severity"], logging.INFO), line)
    elif channel == "file":
        if outbox is None:
            return
        outbox.parent.mkdir(parents=True, exist_ok=True)
        with outbox.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    else:
        raise ChannelDisabled(f"unknown channel {channel}")


def dispatch(conn: sqlite3.Connection, *, now: datetime | None = None, outbox: Path | None = None,
             channels: tuple[str, ...] = ACTIVE_CHANNELS, worker_id: str = "notifier") -> dict:
    """Deliver queued notifications. A failing channel retries with backoff (attempts and the last error are
    visible on the job); after the last attempt the job is failed, which raises `jobs.failed`."""
    now = now or utc_now()
    queue, sent, failed = JobQueue(conn), 0, 0
    while True:
        job = queue.claim(worker_id, job_types=[JOB], now=now)
        if job is None:
            break
        payload = {**job.payload, "notified_at": iso(now), "attempt": job.attempts}
        try:
            for channel in channels:
                _deliver(channel, payload, outbox)
        except Exception as exc:  # noqa: BLE001 - recorded on the job and in the audit log, retried later
            queue.fail(job.job_id, worker_id, exc, retry_delay_seconds=300, now=now)
            audit.record(conn, "notifier", "alert.delivery_failed", "alert", payload["alert_key"],
                         {"error": str(exc)[:300], "attempt": job.attempts}, now)
            failed += 1
            continue
        queue.complete(job.job_id, worker_id, {"channels": list(channels)}, now=now)
        audit.record(conn, "notifier", "alert.notified", "alert", payload["alert_key"],
                     {"severity": payload["severity"], "channels": list(channels), "reminder": payload["reminder"]}, now)
        sent += 1
    return {"sent": sent, "failed": failed}


def history(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    """Notifications with their delivery state, newest first."""
    rows = conn.execute("SELECT job_id, payload_json, state, attempts, last_error, created_at, updated_at FROM jobs "
                        "WHERE job_type = ? ORDER BY created_at DESC LIMIT ?", (JOB, limit)).fetchall()
    out = []
    for r in rows:
        p = json.loads(r["payload_json"])
        out.append({**p, "state": r["state"], "attempts": r["attempts"], "last_error": r["last_error"],
                    "created_at": r["created_at"], "updated_at": r["updated_at"],
                    "acknowledged": acknowledged(conn, p["alert_key"], p["first_seen_at"])})
    return out
