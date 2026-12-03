# Scheduler operating model (Phase 8.4)

Unchanged architecture: one Windows scheduled task (`EventUniverse-Scheduler`, every 15 min) runs `run`; `run` takes
the OS single-instance lock, (new, only with `operational_recovery` = 1) closes interrupted runs and recovers job
leases, ticks the persistent scheduler (due schedules → idempotent jobs, key includes the slot), works the job queue
until idle and evaluates alerts. A run that finds the lock taken records a `skipped` run and exits.

| Schedule | Job | Interval |
|---|---|---|
| `ingest:<source>` | `ingest_source` | 24 h |
| `agents:cycle` | `agent_cycle` (notifications → workflows, daily workflows, ≤ 25 tasks) | 30 min |
| `editorial:dossiers` / `distribution` | dossier refresh / eligibility | 6 h |
| `editorial:images` | image needs | 12 h |
| `editorial:trends` / `planning` | trend findings / briefs | 24 h |

Rules: missed slots (machine off, scheduler paused) are not replayed — the first due slot runs once on resume, the
rest are skipped. A failing job is retried with backoff and then marked failed; it never blocks other jobs. Pausing:
`scheduler_state.paused` (everything) or disabling `agents:cycle` (agents only).

## Isolated simulation
`python -m event_universe ops simulate --db var/phase8_4/simulation.sqlite3` builds a new synthetic database
(refuses the real one), runs the real scheduler, worker, orchestrator and editorial steps with a simulated clock in
15-minute ticks and reports checks. Result 2027-01-04 → 2027-01-07 (3 simulated days, 60 events): **all 16 checks
passed**:

| Check | Observation |
|---|---|
| start times (8 schedules) | every job on the first tick at/after its slot; 0 late; counts match slots minus the paused ones |
| pause/resume | 0 jobs while paused (2 h); first due slot ran on resume; missed slots skipped |
| no parallel runs | a run while another *process* held the lock → `skipped` |
| failure isolation | a step failing every hour (70 jobs, all `failed`) – 0 other failed jobs, 140 agent cycles succeeded |
| dependencies | 151 dependency edges, 0 tasks started before their dependencies completed |
| restart | simulated stop with a running run, a leased job and a leased task → run closed `failed`, job re-run, task resumed and completed, recovery events audited |
| status visible | `/operations` read model built every 12 simulated hours |
| idempotent re-runs | second tick at the same time enqueued 0; replayed discovery + two extra cycles: 0 new events, workflows or articles |
| integrity | no duplicate workflows/articles/dossiers, no stuck or leased tasks |

The same simulation runs in the test suite (2 days, 30 events).
