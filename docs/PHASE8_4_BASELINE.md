# Phase 8.4 baseline audit (before implementation)

Date: 2026-11-14 21:13. Read-only audit; the only changes before this report were the safety measures listed at
the end.

## Test baseline
434 tests. One failed at 21:13 although it passed at 10:41: `test_operations.test_old_backlog_raises_and_resolves_alert`.
Cause: site notifications were enqueued with the wall clock instead of the caller's clock, so the test's "31 days
later" was under 30 days old in the evening of the day after `NOW`. Fixed by passing the caller's time
(`events._notify_sites`, `distribution._notify`); production behaviour is unchanged (callers pass no time → wall
clock). After the fix: **434 OK**.

## Orchestrator (Phase 3, `agents/orchestrator.py`)
| Area | Behaviour | Weakness |
|---|---|---|
| Dependencies | `task_dependencies`; pending → planned when all dependencies completed; orphans cancelled | none found |
| Retries | `_fail` re-plans with linear backoff until `max_attempts`; tool denials are permanent | no global retry budget |
| Timeouts | task lease (`task_lease_seconds` 900); `_maintain` re-plans expired leases | **re-plans without checking attempts** (a task that always kills the process loops forever) and **without knowing whether the interrupted run already wrote** (e.g. the Editor-in-Chief decision) |
| Idempotency | unique keys on workflows and tasks; drafts and reviews keyed by task id | `content.decide` and `research.store` are not keyed by task |
| Pause/resume | agents: `agents:cycle` schedule disabled; all scheduling: `scheduler_state.paused` | none |
| Failure states | failed / cancelled / waiting / awaiting_approval | no "needs investigation" state for interrupted work |
| Audit | workflow start/skip, task failed/cancelled/retried/approved | no recovery events |

## Scheduler and jobs (`scheduler.py`, `jobs.py`, `operations.py`)
Schedules → idempotent jobs (slot in key); missed slots skipped; leased claims; exponential job retry; expired job
leases re-queued or failed by attempts; single-instance OS lock per run; every run in `operation_runs`. Jobs:
`ingest:*` (24 h), `agents:cycle` (30 min), `editorial:*` (6–24 h). Weakness: an `operation_runs` row stays
`running` forever when the process dies; no view of interrupted runs.

## Backup / restore (`backup.py`)
Online backup with manifest and checksum, verify, restore (scheduler stopped), prune. Not changed.

## Control Center
Pipeline status in `/studio` (Phase 8.3), operations in `/scheduler`, `/health`, `/logs`, `/backups`; no single
operational overview, no recovery or quota view.

## Throughput limits found by reading the code
`max_new_workflows_per_cycle` 10 and `max_tasks_per_batch` 25 bound intake per agent cycle; dossier refresh handles
at most 500 events per run. Measured in the load test.

## Safety measures taken first
* Windows task `EventUniverse-Scheduler` disabled and verified `Disabled` (not re-enabled in this phase).
* Real database fingerprint recorded (`var/phase8_4_realdb_fingerprint.json`: size, mtime, SHA-256 of the database,
  WAL and SHM files) for comparison at the end.
* New guard `EVENT_UNIVERSE_PROTECTED_DB` in `db.connect`: every helper process of this phase sets it to the real
  database, so any accidental connection raises `ProtectedDatabase` instead of opening it.
* All Phase 8.4 tools require an explicit isolated database and refuse the real path.
