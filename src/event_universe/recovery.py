"""Restart and recovery: find interrupted work, resume what is provably safe, and send everything else to a person.

A task interrupted by a process stop (expired lease) is classified from what its run recorded:

* no write tool call in the interrupted run → nothing happened yet → **resume** (re-plan);
* writes, but the task type's writes are keyed by the task (idempotent: drafts, reviews, image records,
  research re-runs, decisions guarded by state) → **resume**;
* writes whose effect cannot be proven idempotent (the Editor-in-Chief decision) → **investigate**: the task goes to
  `awaiting_approval` with a `recovery:` reason; a person re-plans or cancels it;
* attempts exhausted → **failed** (no endless restart loop).

Nothing is ever marked completed when its result is unknown. Every decision is an audit event (`recovery.*`).
Jobs with expired leases are re-queued by the existing queue (all job handlers are idempotent); interrupted
`operation_runs` rows are closed as failed with the reason recorded."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from . import audit
from .db import iso, transaction, utc_now

READ_TOOLS = {"event.get", "event.sources", "event.list_upcoming", "event.activity", "venue.get", "source.list",
              "web.read_page", "research.find", "research.get", "knowledge.read", "opportunity.get",
              "opportunity.list", "content.get", "content.reviews", "content.related", "content.similar",
              "content.coverage", "editorial.check", "seo.analyze", "geo.analyze", "quality.report",
              "operations.summary", "settings.read", "dossier.facts"}
# Task types whose writes are keyed by task id or guarded by state, so a re-run cannot duplicate production.
IDEMPOTENT_TYPES = {"verify_event", "research_story", "enrich_event", "assess_event", "select_opportunities",
                    "scan_trends", "draft_content", "revise_content", "research_images", "seo_review", "geo_review",
                    "operations_review"}
RECOVERY_PREFIX = "recovery:"
RUN_STALE_AFTER = timedelta(hours=2)


def enabled(conn: sqlite3.Connection) -> bool:
    from .agents.settings import AgentSettings
    return bool(int(AgentSettings(conn).get("operational_recovery")))


def _writes(conn: sqlite3.Connection, task_id: str) -> list[str]:
    run = conn.execute("SELECT run_id FROM agent_runs WHERE task_id = ? ORDER BY started_at DESC, rowid DESC LIMIT 1",
                       (task_id,)).fetchone()
    if run is None:
        return []
    return [r[0] for r in conn.execute("SELECT tool FROM tool_calls WHERE run_id = ? AND status = 'ok'",
                                       (run["run_id"],)) if r[0] not in READ_TOOLS]


def classify(conn: sqlite3.Connection, task: sqlite3.Row) -> tuple[str, str]:
    """('resume' | 'investigate' | 'fail', reason) for a task whose lease expired."""
    if task["attempts"] >= task["max_attempts"]:
        return "fail", f"interrupted on attempt {task['attempts']} of {task['max_attempts']}"
    if task["task_type"] == "editorial_review" and task["started_at"]:
        content_id = json.loads(task["input_json"] or "{}").get("content_id")
        decided = conn.execute("SELECT COUNT(*) FROM editorial_decisions WHERE content_id = ? AND decided_at >= ? AND "
                               "mode = 'automatic'", (content_id, task["started_at"])).fetchone()[0]
        if decided:
            return "investigate", "an Editor-in-Chief decision was recorded but the task did not finish"
    writes = _writes(conn, task["task_id"])
    if not writes:
        return "resume", "interrupted before any write"
    if task["task_type"] in IDEMPOTENT_TYPES:
        return "resume", f"writes {sorted(set(writes))} are idempotent for {task['task_type']}"
    return "investigate", f"interrupted after {sorted(set(writes))}; the result is unknown"


def recover_tasks(conn: sqlite3.Connection, now: datetime, *, actor: str = "recovery") -> dict:
    """Handle tasks with expired leases. Called by the orchestrator before its generic lease recovery."""
    now_s = iso(now)
    counts = {"resumed": 0, "investigate": 0, "failed": 0}
    rows = conn.execute("SELECT * FROM agent_tasks WHERE status IN ('assigned', 'running') AND lease_expires_at < ?",
                        (now_s,)).fetchall()
    for task in rows:
        action, reason = classify(conn, task)
        with transaction(conn):
            conn.execute("UPDATE agent_runs SET status = 'failed', error = ?, finished_at = ? WHERE task_id = ? AND "
                         "status = 'running'", (f"interrupted: {reason}", now_s, task["task_id"]))
            if action == "resume":
                conn.execute("UPDATE agent_tasks SET status = 'planned', lease_owner = NULL, lease_expires_at = NULL, "
                             "error = ?, updated_at = ? WHERE task_id = ?",
                             (f"recovered: {reason}", now_s, task["task_id"]))
                counts["resumed"] += 1
            elif action == "investigate":
                conn.execute("UPDATE agent_tasks SET status = 'awaiting_approval', wait_reason = ?, lease_owner = NULL, "
                             "lease_expires_at = NULL, updated_at = ? WHERE task_id = ?",
                             (f"{RECOVERY_PREFIX} {reason}"[:500], now_s, task["task_id"]))
                conn.execute("UPDATE workflows SET status = 'waiting', updated_at = ? WHERE workflow_id = ? AND "
                             "status = 'running'", (now_s, task["workflow_id"]))
                counts["investigate"] += 1
            else:
                conn.execute("UPDATE agent_tasks SET status = 'failed', error = ?, completed_at = ?, lease_owner = NULL, "
                             "lease_expires_at = NULL, updated_at = ? WHERE task_id = ?",
                             (f"recovery: {reason}", now_s, now_s, task["task_id"]))
                counts["failed"] += 1
            audit.record(conn, actor, f"recovery.task_{action}", "task", task["task_id"],
                         {"type": task["task_type"], "agent": task["agent_id"], "reason": reason}, now)
    return counts


def recover_runs(conn: sqlite3.Connection, now: datetime, *, actor: str = "recovery",
                 stale_after: timedelta = RUN_STALE_AFTER) -> int:
    """Close operation runs left 'running' by a process that died. A caller holding the single-instance lock knows
    no other run is alive and passes stale_after=0."""
    stale = conn.execute("SELECT run_id, started_at, pid FROM operation_runs WHERE status = 'running' AND "
                         "started_at <= ?", (iso(now - stale_after),)).fetchall()
    with transaction(conn):
        for run in stale:
            conn.execute("UPDATE operation_runs SET status = 'failed', finished_at = ?, error = ? WHERE run_id = ?",
                         (iso(now), "interrupted: the process stopped before the run finished", run["run_id"]))
            audit.record(conn, actor, "recovery.run_closed", "operation_run", run["run_id"],
                         {"started_at": run["started_at"], "pid": run["pid"]}, now)
    return len(stale)


def recover_jobs(conn: sqlite3.Connection, now: datetime, *, actor: str = "recovery") -> int:
    """Expired job leases: the existing queue re-queues or fails them; the decision is recorded."""
    from .jobs import JobQueue
    expired = conn.execute("SELECT job_id, job_type, attempts, max_attempts FROM jobs WHERE state = 'running' AND "
                           "lease_expires_at < ?", (iso(now),)).fetchall()
    JobQueue(conn).recover_expired(now)
    with transaction(conn):
        for job in expired:
            audit.record(conn, actor, "recovery.job_" + ("failed" if job["attempts"] >= job["max_attempts"]
                                                        else "requeued"), "job", job["job_id"],
                         {"type": job["job_type"], "attempts": job["attempts"]}, now)
    return len(expired)


def recover(conn: sqlite3.Connection, now: datetime | None = None, *, actor: str = "recovery") -> dict:
    now = now or utc_now()
    return {"tasks": recover_tasks(conn, now, actor=actor), "jobs": recover_jobs(conn, now, actor=actor),
            "runs": recover_runs(conn, now, actor=actor)}


def resolve(conn: sqlite3.Connection, task_id: str, action: str, *, actor: str, note: str,
            now: datetime | None = None) -> str:
    """A person's decision on an investigated task: re-plan it or cancel it. Never 'completed'."""
    if action not in ("requeue", "cancel"):
        raise ValueError("action must be requeue or cancel")
    if not note.strip():
        raise ValueError("a note is required")
    now = now or utc_now()
    task = conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
    if task is None or task["status"] != "awaiting_approval" or not (task["wait_reason"] or "").startswith(
            RECOVERY_PREFIX):
        raise ValueError("task is not waiting for a recovery decision")
    with transaction(conn):
        if action == "requeue":
            conn.execute("UPDATE agent_tasks SET status = 'planned', wait_reason = '', run_after = ?, updated_at = ? "
                         "WHERE task_id = ?", (iso(now), iso(now), task_id))
            conn.execute("UPDATE workflows SET status = 'running', updated_at = ? WHERE workflow_id = ?",
                         (iso(now), task["workflow_id"]))
        else:
            conn.execute("UPDATE agent_tasks SET status = 'cancelled', error = ?, updated_at = ? WHERE task_id = ?",
                         (f"cancelled after recovery review: {note.strip()[:300]}", iso(now), task_id))
        audit.record(conn, actor, f"recovery.resolved_{action}", "task", task_id, {"note": note.strip()[:500]}, now)
    if action == "cancel":
        from .agents.orchestrator import Orchestrator
        Orchestrator(conn, env={}, clock=lambda: now, worker_id="recovery")._cancel_orphans(iso(now))
    return action


def drill(folder, *, events: int = 30) -> dict:
    """Recovery exercise on an isolated synthetic database and a copy of its backup (Phase 8.6). The real database
    is never opened: every file is created here and checked by the synthetic guard. Steps: build and run a source
    database, back it up and verify the backup, copy it, switch recovery on in the copy only, stop work mid-flight
    (leases, a job and a scheduler run left behind), restart, prove that no task was lost, then roll back."""
    import shutil
    from pathlib import Path
    from . import backup, loadtest, operations, synthetic
    from .agents.orchestrator import Orchestrator
    from .agents.providers import NoAIProvider, ProviderManager
    from .agents.settings import AgentSettings
    from .db import connect
    from .intelligence.demo import FixtureReader
    from .jobs import JobQueue
    from .scheduler import Scheduler
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    report: dict = {"synthetic": True, "label": "RECOVERY DRILL on an isolated synthetic database", "steps": {}}
    steps = report["steps"]
    world = synthetic.build(folder / "drill_source.sqlite3", events, seed=86)
    scheduler, worker = Scheduler(world.conn), world.worker(timed=False)
    for _ in range(6):  # 90 simulated minutes: work in every state
        operations.run_operation(world.conn, scheduler, worker, command="drill", now=world.clock.now)
        world.clock.advance(synthetic.TICK)
    now = world.clock.now
    backups = folder / "backups"
    for old in backups.glob("*") if backups.exists() else []:
        old.unlink()
    made = backup.create(world.conn, backups, label="drill", clock=lambda: now)
    world.conn.close()
    verified = backup.verify(made)
    steps["1_backup_verified"] = {"file": made.name, "ok": verified["ok"], "integrity": verified["integrity"],
                                  "checksum_matches_manifest": "checksum does not match the manifest" not in
                                  verified["problems"], "problems": verified["problems"]}
    copy = synthetic.guard(folder / "drill_copy.sqlite3")
    for suffix in ("", "-wal", "-shm"):
        Path(str(copy) + suffix).unlink(missing_ok=True)
    shutil.copyfile(made, copy)
    steps["2_copy_created"] = {"file": copy.name, "from_backup": made.name, "guarded": True}
    conn = connect(copy)
    try:
        AgentSettings(conn).set("operational_recovery", 1, actor="drill", now=now)
        orchestrator = Orchestrator(conn, manager=ProviderManager(conn, NoAIProvider(), env={}, clock=lambda: now),
                                    page_reader=lambda: FixtureReader(world.pages, lambda: now), env={},
                                    clock=lambda: now, worker_id="drill-dead-process")
        inventory = {r[0]: r[1] for r in conn.execute("SELECT task_id, status FROM agent_tasks")}
        workflows_before = conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0]
        leased = [t["task_id"] for t in (orchestrator._claim(now) for _ in range(3)) if t is not None]
        queue = JobQueue(conn)
        queue.enqueue("editorial_trends", {}, "drill:job", now=now)
        queue.claim("drill-dead-process", lease_seconds=60, job_types=["editorial_trends"], now=now)
        conn.execute("INSERT INTO operation_runs(run_id, command, host, pid, status, started_at) VALUES "
                     "('drill-run', 'run', 'drill', 0, 'running', ?)", (iso(now),))
        steps["3_interrupted"] = {"leased_tasks": len(leased), "leased_job": 1, "running_scheduler_run": 1,
                                  "status": _brief(status(conn, now + timedelta(minutes=20)))}
        later = now + timedelta(minutes=20)
        # The restarted process holds the single-instance lock, so every 'running' run is dead (as in `run`).
        recovered = {"tasks": recover_tasks(conn, later, actor="drill"), "jobs": recover_jobs(conn, later, actor="drill"),
                     "runs": recover_runs(conn, later, actor="drill", stale_after=timedelta(0))}
        restart = Orchestrator(conn, manager=ProviderManager(conn, NoAIProvider(), env={}, clock=lambda: later),
                               page_reader=lambda: FixtureReader(world.pages, lambda: later), env={},
                               clock=lambda: later, worker_id="drill-restart")
        for _ in range(40):
            if not restart.run(now=later)["executed"]:
                break
        after = {r[0]: r[1] for r in conn.execute("SELECT task_id, status FROM agent_tasks")}
        lost = sorted(set(inventory) - set(after))
        steps["4_recovered"] = {"recovered": recovered, "status": _brief(status(conn, later))}
        steps["5_no_task_lost"] = {
            "tasks_before": len(inventory), "tasks_after": len(after), "missing": lost,
            "leased_tasks_now": [after.get(t) for t in leased],
            "left_running": conn.execute("SELECT COUNT(*) FROM agent_tasks WHERE status IN ('assigned', 'running')"
                                         ).fetchone()[0],
            "workflows_before": workflows_before,
            "workflows_after": conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0],
            "integrity": loadtest.integrity(conn),
            "ok": not lost and all(after.get(t) in ("completed", "planned", "pending", "awaiting_approval")
                                   for t in leased)}
        AgentSettings(conn).set("operational_recovery", 0, actor="drill", now=later)
        steps["6_switch_rolled_back"] = {"operational_recovery": enabled(conn)}
    finally:
        conn.close()
    restored = backup.restore(made, copy, backups, lock_path=folder / "drill.lock", clock=lambda: later)
    check = backup.verify(made)
    conn = connect(copy)
    try:
        counts = backup._counts(conn)
    finally:
        conn.close()
    steps["7_restored_from_backup"] = {**restored, "counts_equal_backup": counts == check["counts"]}
    report["passed"] = bool(steps["1_backup_verified"]["ok"] and steps["5_no_task_lost"]["ok"]
                            and not steps["6_switch_rolled_back"]["operational_recovery"]
                            and steps["7_restored_from_backup"]["counts_equal_backup"])
    (folder / "recovery_drill.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report


def _brief(s: dict) -> dict:
    return {k: (len(v) if isinstance(v, list) else v) for k, v in s.items() if k != "events"}


def status(conn: sqlite3.Connection, now: datetime | None = None) -> dict:
    """Read-only recovery picture for the dashboard."""
    now = now or utc_now()
    now_s = iso(now)

    def one(sql: str, *params) -> int:
        return conn.execute(sql, params).fetchone()[0]
    events = [dict(r) | {"detail": json.loads(r["detail_json"])} for r in conn.execute(
        "SELECT occurred_at, actor, action, entity_type, entity_id, detail_json FROM audit_log WHERE action LIKE "
        "'recovery.%' ORDER BY occurred_at DESC, rowid DESC LIMIT 20")]
    return {
        "enabled": enabled(conn),
        "expired_task_leases": one("SELECT COUNT(*) FROM agent_tasks WHERE status IN ('assigned', 'running') AND "
                                   "lease_expires_at < ?", now_s),
        "expired_job_leases": one("SELECT COUNT(*) FROM jobs WHERE state = 'running' AND lease_expires_at < ?", now_s),
        "stale_runs": one("SELECT COUNT(*) FROM operation_runs WHERE status = 'running' AND started_at < ?",
                          iso(now - RUN_STALE_AFTER)),
        "awaiting_decision": [dict(r) for r in conn.execute(
            "SELECT task_id, workflow_id, task_type, agent_id, wait_reason, updated_at FROM agent_tasks WHERE status = "
            "'awaiting_approval' AND wait_reason LIKE ? ORDER BY updated_at", (RECOVERY_PREFIX + "%",))],
        "events": events,
    }
