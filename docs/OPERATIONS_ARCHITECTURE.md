# Operations architecture and dashboard (Phase 8.4)

Phase 8.4 adds no new runtime system. It adds read models, switches and test harnesses around the existing
scheduler (Phase 2), job queue, orchestrator (Phase 3), editorial production line (Phase 8.3), site configuration
(Phase 7.1), health and backups (Phase 7.2).

```mermaid
flowchart LR
  T[Windows task every 15 min] --> R[run: single-instance lock]
  R --> RC[recovery: runs + job leases *]
  R --> S[Scheduler.tick] --> J[(jobs)]
  J --> W[Worker]
  W --> I[ingest] & A[agent_cycle] & E[editorial steps]
  A --> O[Orchestrator] --> M[_maintain: recovery of task leases *] --> X[agents]
  O --> Q[quotas: pause new work *]
  CC[/operations/] -. read only .-> D[(database)]
```
`*` = only when the owner switches it on (`operational_recovery`, `quota_enforcement`; both 0).

## New modules
| Module | Role |
|---|---|
| `recovery.py` | classify and handle interrupted work; status; human resolution (see RECOVERY_MODEL.md) |
| `quotas.py` | limits from site configuration, usage/estimate/remaining, optional enforcement (QUOTAS.md) |
| `ops_dashboard.py` | read model of `/operations` |
| `synthetic.py` | isolated synthetic databases, deterministic events and fixture pages |
| `simulation.py` | scheduler simulation with checks (SCHEDULER_OPERATIONS.md) |
| `loadtest.py` | load test and integrity invariants (LOAD_TEST_RESULTS.md) |
| `web/views_operations.py` | the page and the recovery decision form |

## Database isolation
* `db.connect` refuses every path listed in `EVENT_UNIVERSE_PROTECTED_DB` (`ProtectedDatabase`). All helper
  processes of this phase set it to the real database.
* `synthetic.guard` refuses `var/event_universe.sqlite3`, `EVENT_UNIVERSE_DB`, protected paths and any existing file
  that was not created as a synthetic database (audit marker `synthetic.created`).
* `ops simulate` / `ops loadtest` are handled before the CLI opens (and auto-migrates) the configured database.

## `/operations` (Control Center, OPERATIONS group)
| Section | Source |
|---|---|
| System health | `health.report` checks (database, migrations, shadow mode, AI, scheduler, jobs, backups, disk, logs), scheduler watchdog, last agent cycle, job queue, last successful pipeline, recovery status with re-plan/cancel (editor), latest 10 errors (agent runs, jobs, scheduler runs) |
| Pipeline | workflows active/waiting/completed/failed/skipped; tasks in retry, paused, paused by quota, in exception handling; articles on hold |
| Performance | average workflow time and completed tasks (24 h / 7 days), error and retry rate of agent runs, queue length, open tasks, latest load tests per size (labelled SYNTHETIC TEST DATA, read from `var/loadtests/*.json`) |
| Editorial production | current dossiers, briefs and articles by status, approved automatically, in exception handling, eligibility per site |
| Quotas | every quota with limit, used, estimated, remaining, window, state; enforcement state; AI budget authorisation |

No number is hard-coded; an empty database shows zeros and "none yet".
