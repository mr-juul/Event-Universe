# Windows Scheduler setup report

Date: 2026-11-13. Machine: the owner's Windows PC (the owner's own user account), with no administrator
rights used. Code: `src/event_universe/wintask.py`, `src/event_universe/operations.py`,
`tools/scheduled_run.py`. Tests: `tests/test_operations.py`.

## What was installed

| Item | Value |
|---|---|
| Task name | `\EventUniverse-Scheduler` (Task Scheduler root folder) |
| Action | `pythonw.exe "<project folder>\tools\scheduled_run.py"` (no console window) |
| Working directory | `<project folder>` (the Event Universe folder) |
| Database | `var\event_universe.sqlite3` (local operational DB; `EVENT_UNIVERSE_DB` overrides) |
| Triggers | every **15 minutes**, indefinitely, from 2026-11-13 18:52; plus **at logon** (2-minute delay) |
| Principal | current user, `InteractiveToken`, `LeastPrivilege` (no stored password, no admin) |
| Multiple instances | `IgnoreNew` |
| Missed start | `StartWhenAvailable = true` (runs as soon as possible after sleep or shutdown) |
| Failure | restart up to 3× at 5-minute intervals; execution limit 1 hour |
| Power | runs on battery and does not stop when switching to battery |
| Shadow mode | forced on (`scheduled_run.py` removes any `EVENT_UNIVERSE_SHADOW_MODE` override) |
| Migrations | never (Phase 9.0: `scheduled_run.py` sets `EVENT_UNIVERSE_AUTO_MIGRATE=0`; a pending migration stops the run with an error until `migrate apply`) |

It was installed with `python -m event_universe ops install-task --minutes 15`. Result: `SUCCESS`, state `Ready`.

## What one run does

`tools/scheduled_run.py` → `event_universe run` → `_operate()`:

1. Opens `var/log/event-universe.log` (rotating, 1 MB × 5). Stdout and stderr go to
   `var/log/task-stdout.log`, which rotates at 5 MB.
2. Takes an OS-level exclusive lock on `var/event-universe.lock`. If another run holds it, the run is
   recorded as `skipped` in `operation_runs` and exits.
3. `run_operation`:
   - inserts an `operation_runs` row (`running`)
   - scheduler tick: enqueues due schedules and records the heartbeat
   - worker runs `ingest_source` jobs until idle
   - `evaluate_alerts`
   - updates the row to `succeeded` or `failed`, with counts and a sanitised error
4. Releases the lock. The lock file stays on disk; the OS releases the lock itself, also if the
   process dies.

Ingestion schedules (`ingest:vega`, `ingest:parken`, `ingest:teater-hund`, `ingest:huset`) are due
every **24 hours**. The 15-minute task is only the heartbeat. Most runs enqueue nothing and finish in
under a second. Public pages are therefore fetched about once per source per day, within the Phase 2
fetching rules (robots.txt, ≥2 s per host, request budgets, conditional requests).

## Verification run (2026-11-13 18:53)

Triggered with `ops run-task` (`schtasks /Run`):

| Check | Result |
|---|---|
| Task `Last Result` | `0` |
| `operation_runs` | 1 row, `succeeded`, enqueued 4, jobs `4 × ingest_source succeeded`, alerts 0, 41 s |
| `var/log/event-universe.log` | `run … started` / `run … succeeded: enqueued=4 …` |
| `var/log/task-stdout.log` | JSON summary of the run |
| Lock | `var/event-universe.lock` present and released |
| Shadow mode | `status` reports `"shadow_mode": true`; `external_actions` is empty |

## Requirements coverage

| Requirement | How |
|---|---|
| Use the CLI entry point | the task runs `event_universe.cli.main(["run"])` |
| Starts automatically | 15-minute repetition plus a logon trigger |
| Recovers after restart | logon trigger, `StartWhenAvailable`, job lease recovery (`JobQueue.recover_expired`), missed slots skipped not replayed (ADR-0016) |
| Prevents duplicate instances | Task Scheduler `IgnoreNew` **and** the OS file lock **and** slot-keyed idempotent jobs |
| Logs execution and errors | `var/log/event-universe.log`, `var/log/task-stdout.log`, the `operation_runs` table |
| Pause and resume | `schedule pause` / `schedule resume` (keeps the heartbeat) or `ops disable-task` / `ops enable-task` |
| Disable individual sources | `source disable <id>` sets `event_sources.active = 0` and disables `ingest:<id>`; a queued job for a disabled source is skipped without fetching |
| Overdue jobs and stale state | `alerts` / `ops status`: `scheduler.stale` (no heartbeat for 45 min), `scheduler.overdue`, `jobs.expired_leases`, `jobs.failed`, `source.failing.<id>`, `scheduler.paused`, backlog alerts |

## Operating commands

```powershell
cd "<project folder>"; $env:PYTHONPATH='src'
python -m event_universe ops status            # recent runs, watchdog, active alerts, backlog, task state
python -m event_universe alerts                # evaluate and list active alerts
python -m event_universe schedule pause        # stop enqueueing (task keeps running as a heartbeat)
python -m event_universe schedule resume
python -m event_universe source disable huset  # or: source enable huset
python -m event_universe ops disable-task      # stop the Windows task entirely; ops enable-task to resume
python -m event_universe ops run-task          # run once now
python -m event_universe ops uninstall-task    # remove the task (fully reversible)
```

## Known limitations (honest)

- **Runs only while the user is logged on.** `InteractiveToken` needs no stored password and no admin
  rights, but nothing runs while the PC is off or logged out. Missed slots are caught up at the next
  logon or wake (`StartWhenAvailable`).
  - Running while logged out would need either "Run whether user is logged on or not" (stores the
    password; possibly blocked by corporate policy) or an S4U logon. That is an owner decision.
- The machine is a managed work computer. Group policy could disable or remove user tasks.
  Installation succeeded, so this is not blocking today.
- Alerts are written to the DB and log only. There is no e-mail or push channel (Phase 7 control panel).
