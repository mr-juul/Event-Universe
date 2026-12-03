# Recovery model (Phase 8.4)

Module: `src/event_universe/recovery.py`. Switch: agent setting `operational_recovery` (default **0 = off**, owner
decision). With the switch off the behaviour is exactly as before Phase 8.4 (expired task leases are re-planned).

## What a stop leaves behind
| Left behind | Detected by | Handling |
|---|---|---|
| agent task `assigned`/`running` with an expired lease | `lease_expires_at < now` | classified (below) |
| job `running` with an expired lease | `lease_expires_at < now` | existing queue: re-queued, or failed when attempts are used up; a `recovery.job_*` audit event is written |
| `operation_runs` row still `running` | the run that holds the single-instance lock (no other run can be alive) or age > 2 h | closed as `failed` with the reason; `recovery.run_closed` |
| half-finished database transaction | SQLite (WAL) | rolled back by SQLite; nothing to do (tested with a real killed process) |

## Classifying an interrupted task
1. attempts ≥ max attempts → **failed** (no endless restart loop); dependants are cancelled as before.
2. `editorial_review` whose Editor-in-Chief decision was recorded after the task started → **investigate**.
3. no write tool call in the interrupted run → **resume** (re-planned).
4. writes, but the task type is idempotent (writes keyed by task id or guarded by state: research, enrichment,
   assessment, selection, trend scan, drafts, revisions, image research, SEO/GEO reviews, operations review) →
   **resume**.
5. anything else → **investigate**.

*Investigate* = status `awaiting_approval`, `wait_reason` starting with `recovery:`, workflow `waiting`. Nothing
resumes it automatically. A person decides on `/operations` (editor role): **re-plan** or **cancel** (with a note).
There is deliberately no "mark completed": a task whose result is unknown is never completed automatically.

Every decision is an audit event (`recovery.task_resume`, `recovery.task_investigate`, `recovery.task_fail`,
`recovery.run_closed`, `recovery.job_requeued`, `recovery.job_failed`, `recovery.resolved_requeue`,
`recovery.resolved_cancel`). History is kept: the interrupted `agent_runs` row stays (status `failed`, error
`interrupted: …`) next to the run that finished the task.

## Where it runs
* `Orchestrator._maintain` (every agent cycle) before the generic lease handling.
* `run` (`cli._operate`), inside the single-instance lock, before the scheduler cycle: interrupted runs and jobs.
* `ops recovery` (CLI) and `/operations` show the read-only status.

## Proven by tests (`tests/test_phase8_4.py`)
* a real child process is killed (`os._exit`) after the research agent wrote → resumed, finished once, one current
  research, one workflow, run history `failed, completed`;
* lease expired before any write → resumed;
* Editor-in-Chief decision recorded, process died → investigate; not resumed by later cycles; resolve requires a
  note and only allows re-plan/cancel;
* attempts used up → failed, dependants cancelled;
* flag off → previous behaviour;
* a killed process inside a transaction → nothing written, integrity ok;
* scheduler simulation: crash with a running run, a leased job and a leased task → all recovered on the next tick.
