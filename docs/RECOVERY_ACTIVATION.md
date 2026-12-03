# Recovery: safe activation procedure (Phase 8.6)

Recovery (`operational_recovery`) is implemented (Phase 8.4), drilled (Phase 8.6) and **off**. This procedure is for
the owner. Nothing in it has been carried out on the real database: in Phase 8.6 the real database was neither opened
nor copied. The drill used a synthetic database and a copy of its backup (`ops recovery-drill`).

## Before activation (all required)
1. **Verify a backup** — `python -m event_universe backup create --label pre-recovery`, then
   `python -m event_universe backup verify <file>`: `ok: true`, integrity `ok`, checksum equal to the manifest, no
   unknown or changed migrations.
2. **Make a copy** — restore that backup into a *separate* file that no scheduler uses
   (`EVENT_UNIVERSE_DB=<copy> python -m event_universe backup restore <file>`), or copy the verified backup file.
   Never point a test at the live file.
3. **Test recovery on the copy** — with `EVENT_UNIVERSE_DB=<copy>`:
   `agents limits set operational_recovery 1`; stop a run mid-way (end the process while `run` works); start
   `run` again. Expected: interrupted run closed `failed`, expired job re-queued, interrupted tasks `resumed`
   (or `investigate` when a result is unknown), audit events `recovery.*`.
   The automated equivalent on synthetic data: `python -m event_universe ops recovery-drill --dir <empty folder>`
   → `passed: true`.
4. **Check recovery status** — `python -m event_universe ops recovery` (copy): no expired leases, no stale runs;
   every `awaiting_decision` entry decided on `/operations` (re-plan or cancel, with a note).
5. **Prove that no task was lost** — before the stop, save `SELECT task_id, status FROM agent_tasks`; afterwards
   every task id is still present, none is `assigned`/`running`, interrupted tasks are `completed`, `planned`,
   `pending` or `awaiting_approval`; `ops loadtest`-style integrity counters are 0 (no duplicate workflows, articles
   or dossiers). The drill does exactly this (step 5 in `recovery_drill.json`).
6. **Rollback** — `agents limits set operational_recovery 0` returns to the previous behaviour immediately (expired
   leases are re-planned as before). If data must be rolled back: stop the scheduler, `backup restore <verified
   file>` (a safety copy of the current state is taken first), `backup verify`, `health --deep`.

## Activating in the real installation (later, owner decision)
1. Steps 1-5 above passed on a copy of the real database, documented with date and backup file name.
2. The Windows task is enabled by the owner (it is not changed by the system).
3. `agents limits set operational_recovery 1` (audited in `settings.changed`).
4. For one week: daily look at `/operations` → Recovery readiness and Active alerts (`recovery.awaiting_decision`,
   `recovery.events`). Expected: only `resume` events.
5. Any surprise: set the switch back to 0 (step 6) and record why.

## Drill result (Phase 8.6, synthetic)
Source database built and run for 90 simulated minutes → backup verified (checksum, integrity) → copy created →
recovery switched on in the copy only → a task lease, a job lease and a scheduler run left behind → restart:
task resumed and completed, job re-queued, run closed → 114 tasks before, 114 after, none missing, none left
running, integrity counters 0 → switch back to 0 → backup restored into the copy, row counts equal the backup.
`passed: true` (`var/phase8_6/drill/recovery_drill.json`).
