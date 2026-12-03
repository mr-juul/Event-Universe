"""Isolated scheduler simulation (Phase 8.4): the real scheduler, worker, orchestrator and editorial steps on a
synthetic database, driven by a simulated clock. Each check reports what it observed; nothing is mocked except the
time and the fixture pages. Never runs against the real database (see synthetic.guard)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from . import loadtest, ops_dashboard, operations, recovery, synthetic
from .agents.settings import AgentSettings
from .config import Settings
from .db import iso, transaction
from .jobs import JobQueue
from .scheduler import Scheduler

FAILING_JOB = "simulation_failing_step"


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"check": name, "ok": bool(ok), "detail": detail}


def _hold_lock(lock: Path) -> subprocess.Popen:
    """A second process that holds the single-instance lock, like a scheduler run that is still busy."""
    code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from event_universe import operations; "
            "from pathlib import Path\nwith operations.single_instance(Path(sys.argv[2])):\n"
            "    print('locked', flush=True); time.sleep(60)")
    proc = subprocess.Popen([sys.executable, "-c", code, str(Path(__file__).resolve().parents[1]), str(lock)],
                            stdout=subprocess.PIPE, text=True)
    proc.stdout.readline()
    return proc


def run(db_path: Path, *, events: int = 60, days: int = 3, seed: int = 84) -> dict:
    world = synthetic.build(db_path, events, seed=seed, spread=timedelta(days=2))
    conn, clock = world.conn, world.clock
    AgentSettings(conn).set("operational_recovery", 1, actor="simulation", now=clock.now)  # this database only
    scheduler = Scheduler(conn)
    scheduler.ensure("simulation:failing", FAILING_JOB, {}, timedelta(hours=1), now=clock.now)

    def failing(job) -> dict:
        raise RuntimeError("simulated step failure")
    worker = world.worker({FAILING_JOB: failing}, timed=False)
    checks, start = [], clock.now
    pause_from, pause_to = start + timedelta(hours=30), start + timedelta(hours=32)
    crash_at = start + timedelta(hours=40)
    ops_settings = Settings(database_path=world.path, shadow_mode=True)
    status_ok, lock_result, crash = True, None, {}
    with tempfile.TemporaryDirectory() as tmp:
        lock = Path(tmp) / "event-universe.lock"
        while clock.now - start < timedelta(days=days):
            now = clock.now
            if now == pause_from:
                scheduler.set_paused(True, now=now)
            if now == pause_to:
                scheduler.set_paused(False, now=now)
            if now == start + timedelta(hours=20):
                holder = _hold_lock(lock)
                try:
                    try:
                        with operations.single_instance(lock):
                            lock_result = "acquired (WRONG)"
                    except operations.AlreadyRunning as exc:
                        operations.record_skipped(conn, str(exc), command="simulation")
                        lock_result = "skipped"
                finally:
                    holder.kill()
                    holder.wait()
                    holder.stdout.close()
            if now == crash_at:
                crash = _simulate_crash(conn, world, now)
            with operations.single_instance(lock):  # exactly what `run` does (cli._operate)
                if recovery.enabled(conn):
                    recovery.recover_runs(conn, now, stale_after=timedelta(0))
                    recovery.recover_jobs(conn, now)
                operations.run_operation(conn, scheduler, worker, command="simulation", now=now)
            if now.minute == 0 and now.hour % 12 == 0:
                try:
                    ops_dashboard.build(conn, ops_settings, now=now)
                except Exception:  # noqa: BLE001 - reported as a failed check
                    status_ok = False
            clock.advance(synthetic.TICK)
    end = clock.now
    checks += _timing_checks(conn, start, end, pause_from, pause_to)
    checks.append(_paused_check(conn, pause_from, pause_to))
    checks.append(_check("no_parallel_runs", lock_result == "skipped",
                         f"a run while another process held the lock was {lock_result}"))
    failing_jobs = [dict(r) for r in conn.execute("SELECT state, attempts FROM jobs WHERE job_type = ?", (FAILING_JOB,))]
    others_ok = conn.execute("SELECT COUNT(*) FROM jobs WHERE job_type != ? AND state = 'failed'",
                             (FAILING_JOB,)).fetchone()[0]
    after_fail = conn.execute("SELECT COUNT(*) FROM jobs WHERE job_type = 'agent_cycle' AND state = 'succeeded'"
                              ).fetchone()[0]
    checks.append(_check("failure_isolation", failing_jobs and others_ok == 0 and after_fail > 0,
                         f"failing step: {len(failing_jobs)} jobs, states "
                         f"{sorted({j['state'] for j in failing_jobs})}; other failed jobs: {others_ok}; "
                         f"agent cycles succeeded: {after_fail}"))
    checks.append(_dependency_check(conn))
    recovered = crash["ok_after"](conn) if crash else False
    checks.append(_check("restart_recovery", recovered,
                         json.dumps({k: v for k, v in crash.items() if k != "ok_after"}, default=str)))
    checks.append(_check("status_visible", status_ok, "operational dashboard built every 12 simulated hours"))
    checks.append(_idempotency_check(conn, world, scheduler, worker))
    integrity = loadtest.integrity(conn)
    bad = {k: v for k, v in integrity.items() if (v != "ok" if k == "integrity_check" else v)}
    checks.append(_check("integrity", not bad, json.dumps(bad) if bad else "no duplicates, no stuck or lost tasks"))
    conn.close()
    return {"synthetic": True, "database": str(world.path), "simulated_from": iso(start), "simulated_to": iso(end),
            "events": events, "checks": checks, "passed": all(c["ok"] for c in checks)}


def _timing_checks(conn, start: datetime, end: datetime, pause_from: datetime, pause_to: datetime) -> list[dict]:
    """Every enabled schedule enqueued once per slot, on the first tick at or after the slot; a slot that fell due
    while scheduling was paused runs once on resume and the other missed slots are skipped (not replayed)."""
    out = []
    for s in conn.execute("SELECT schedule_id, interval_seconds FROM schedules WHERE enabled = 1").fetchall():
        prefix = f"schedule:{s['schedule_id']}:"
        rows = conn.execute("SELECT idempotency_key, created_at FROM jobs WHERE substr(idempotency_key, 1, ?) = ?",
                            (len(prefix), prefix)).fetchall()
        late = 0
        for key, created in rows:
            slot, created_at = datetime.fromisoformat(key[len(prefix):]), datetime.fromisoformat(created)
            on_time = timedelta(0) <= created_at - slot < synthetic.TICK
            resumed = pause_from <= slot < pause_to and created_at == pause_to
            late += not (on_time or resumed)
        interval = timedelta(seconds=s["interval_seconds"])
        expected = int((end - start) / interval)
        skipped = int((pause_to - pause_from) / interval)
        out.append(_check(f"schedule:{s['schedule_id']}", late == 0 and
                          expected - skipped - 1 <= len(rows) <= expected + 1,
                          f"{len(rows)} runs ({expected} slots, up to {skipped} skipped by the pause), {late} late"))
    return out


def _paused_check(conn, start: datetime, end: datetime) -> dict:
    during = conn.execute("SELECT COUNT(*) FROM jobs WHERE idempotency_key LIKE 'schedule:%' AND created_at > ? AND "
                          "created_at < ?", (iso(start), iso(end))).fetchone()[0]
    resumed = conn.execute("SELECT COUNT(*) FROM jobs WHERE idempotency_key LIKE 'schedule:%' AND created_at >= ?",
                           (iso(end),)).fetchone()[0]
    return _check("pause_resume", during == 0 and resumed > 0,
                  f"{during} jobs enqueued while paused; {resumed} after resuming")


def _dependency_check(conn) -> dict:
    early = conn.execute(
        "SELECT COUNT(*) FROM task_dependencies d JOIN agent_tasks t ON t.task_id = d.task_id JOIN agent_tasks p ON "
        "p.task_id = d.depends_on WHERE t.started_at IS NOT NULL AND (p.completed_at IS NULL OR t.started_at < "
        "p.completed_at OR p.status != 'completed')").fetchone()[0]
    edges = conn.execute("SELECT COUNT(*) FROM task_dependencies").fetchone()[0]
    return _check("dependencies", early == 0 and edges > 0, f"{edges} dependency edges; {early} started too early")


def _simulate_crash(conn, world, now: datetime) -> dict:
    """What a Windows restart leaves behind: a 'running' scheduler run, a leased job and leased agent tasks."""
    queue = JobQueue(conn)
    job_id, _ = queue.enqueue("editorial_distribution", {}, f"simulation:crash:{iso(now)}", now=now)
    queue.claim("crashed-worker", lease_seconds=600, job_types=["editorial_distribution"], now=now)
    with transaction(conn):
        conn.execute("INSERT INTO operation_runs(run_id, command, host, pid, status, started_at) VALUES "
                     "('simulated-crash', 'run', 'simulation', 0, 'running', ?)", (iso(now),))
    orchestrator = world.orchestrator()
    wf, _ = orchestrator.start_workflow("operations_review", "platform", "crash-test", subject_hash=iso(now),
                                        trigger="simulation", now=now)
    task = orchestrator._claim(now)  # leased, then the process "dies" before executing
    tasks = [task["task_id"]] if task else []

    def ok_after(c) -> bool:
        run = c.execute("SELECT status FROM operation_runs WHERE run_id = 'simulated-crash'").fetchone()[0]
        job = c.execute("SELECT state FROM jobs WHERE job_id = ?", (job_id,)).fetchone()[0]
        states = [c.execute("SELECT status FROM agent_tasks WHERE task_id = ?", (t,)).fetchone()[0] for t in tasks]
        audited = {r[0]: r[1] for r in c.execute("SELECT action, COUNT(*) FROM audit_log WHERE action LIKE "
                                                 "'recovery.%' GROUP BY action")}
        result.update(after={"run": run, "job": job, "tasks": states, "recovery_audit": audited})
        return run == "failed" and job == "succeeded" and bool(tasks) and all(s == "completed" for s in states) \
            and bool(audited)
    result = {"job": job_id, "workflow": wf, "tasks": tasks, "ok_after": ok_after}
    return result


def _idempotency_check(conn, world, scheduler, worker) -> dict:
    counts = lambda: [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: E731
                      for t in ("events", "workflows", "agent_tasks", "content_items", "editorial_briefs")]
    now = world.clock.now
    first = scheduler.tick(now=now)
    worker.run_until_idle(now=now)  # settle: whatever is due now runs once
    before = counts()
    second = scheduler.tick(now=now)
    seen, pending = world.ingested, world.events
    world.events, world.ingested = pending[:seen], 0  # replay everything discovered so far
    world.ingest_due()
    world.events, world.ingested = pending, seen
    orchestrator = world.orchestrator()
    orchestrator.cycle(now)
    orchestrator.cycle(now)
    worker.run_until_idle(now=now)
    after = counts()
    new_workflows = after[1] - before[1]
    return _check("idempotent_reruns", not second and after[0] == before[0] and new_workflows == 0 and
                  after[3] == before[3],
                  f"second tick enqueued {len(second)} (first {len(first)}); replayed discovery: events "
                  f"{before[0]}→{after[0]}; workflows +{new_workflows}; content "
                  f"{before[3]}→{after[3]}")
