# Phase 8.4 report: Operational Readiness & Autonomous Pipeline Validation

## Safety (owner conditions)
* `EventUniverse-Scheduler` was disabled before the work, never modified and is **still Disabled** (checked with
  `schtasks /Query` at the end). It is not re-enabled by this phase.
* The real database `var/event_universe.sqlite3` was **not written, not migrated** and no quota configuration or
  recovery events were stored in it: SHA-256 of the main, WAL and SHM files is identical to
  `var/phase8_4_realdb_fingerprint.json`. Every test and helper process ran with `EVENT_UNIVERSE_PROTECTED_DB` set to
  it, so any connection attempt would have failed. (The pre-work backup
  `event_universe-20261114-211304-before_phase8_4.sqlite3` was taken read-only before the isolation decision.)
* Databases used: in-memory and temporary test databases; synthetic databases in `var/phase8_4/`
  (`loadtest_{100,500,1000,5000}`, `simulation`, `simulation_final`). The demo database was not changed.
* Recovery (`operational_recovery`) and quota enforcement (`quota_enforcement`) are implemented but **off** by
  default: the real system behaves exactly as before until the owner decides.

## 1. Implemented
Baseline audit; recovery of interrupted tasks, runs and jobs; preparatory quotas; protected-database guard and
synthetic databases; isolated scheduler simulation (`ops simulate`); load tests (`ops loadtest`); `/operations` in
the Control Center; failure-scenario tests; documentation.

## 2. Reused modules
Orchestrator (idempotency keys, leases, retries, `_maintain`), scheduler/jobs/worker/operations, single-instance
lock, site configuration, health, backup, AI budget, the Phase 8.3 editorial pipeline, the Control Center UI.

## 3. New and changed files
New: `recovery.py`, `quotas.py`, `ops_dashboard.py`, `synthetic.py`, `simulation.py`, `loadtest.py`,
`web/views_operations.py`, `tests/test_phase8_4.py`, docs `PHASE8_4_BASELINE.md`, `OPERATIONS_ARCHITECTURE.md`,
`RECOVERY_MODEL.md`, `QUOTAS.md`, `SCHEDULER_OPERATIONS.md`, `LOAD_TEST_RESULTS.md`, `PRODUCTION_READINESS_GAPS.md`,
this report; ADR-0084 – ADR-0087.
Changed: `db.py` (protected guard), `cli.py` (`ops recovery|quotas|simulate|loadtest`, gated recovery hook),
`agents/orchestrator.py` (quota pause, retry deferral, recovery in maintenance), `agents/settings.py` (two switches,
off), `site_config.py` (quota keys), `intelligence/image_research.py` (quota hook), `events.py` and `distribution.py`
(notifications use the caller's clock – fixed a flaky test), `web/app.py`, `web/ui.py` (route, navigation).

## 4. Migrations
None.

## 5–7. Tests
Before: 434. After: **459, all OK**. New: 25 (isolation 4, recovery 7, failure scenarios 6, quotas 4,
simulation/load 2, `/operations` 2). No test was weakened.

## 8. Load tests (synthetic, this machine)
| Events | Wall time | Simulated drain | Tasks | Retries | Failed runs | p95 latency | `/operations` | Integrity |
|---|---|---|---|---|---|---|---|---|
| 100 | 8.5 s | 24 h | 318 | 0 | 0 | 5.5 h | 29 ms | ok |
| 500 | 65 s | 28 h | 1,410 | 0 | 0 | 26.5 h | 108 ms | ok |
| 1,000 | 150 s | 55 h | 2,766 | 0 | 3 | 52 h | 199 ms | ok |
| 5,000 | 1,417 s | 261.5 h | 13,092 | 2 | 3 | 248 h | 858 ms | ok |

No duplicates, no lost or stuck work. Failures were handled safely (trend agent tool limit at 1,000; journalist with
no verified events left at 5,000 → dependants cancelled). Details: `LOAD_TEST_RESULTS.md`.

## 9. Recovery and failure tests
Real process killed after the agent worked → resumed once, no double production, history kept; lease without writes
→ resumed; Editor-in-Chief decision recorded before the stop → sent to a person, never auto-completed, only
re-plan/cancel; attempts used → failed, dependants cancelled; switch off → old behaviour; interrupted run/job →
closed and re-queued; process killed inside a transaction → nothing written, integrity ok; repeated agent failure,
timeout with backoff, duplicate triggers/re-runs, missing dependency (no half-planned workflow), research going
stale midway and a factual error in a central article (checks fail, no approval) – all handled.

## 10. Scheduler validation
`ops simulate` (3 simulated days, 60 events): all checks passed – on-time starts (0 late), pause/resume (0 jobs while
paused), no parallel runs, failure isolation (70 failing jobs, 140 cycles succeeded), dependencies (151 edges, 0
early), restart recovery, status visible, idempotent re-runs, integrity. `SCHEDULER_OPERATIONS.md`.

## 11. Bottlenecks
`max_tasks_per_batch` 25 (≈ 1,200 tasks/day); `max_new_workflows_per_cycle` 10 (≈ 480 new events/day); dossier
refresh 500 and image needs 200 events per run; trend agent tool limit ≈ 1,000 events; long single steps (ingest
123 s, agent cycle 173 s at 5,000). Not changed: owner decision.

## 12. Missing before production
See `PRODUCTION_READINESS_GAPS.md` (owner switches and limits, throughput settings, trend limit, external alerting,
process supervisor, database decision, hosting/TLS/off-site backups, security review, data work).

## 13–15.
OpenAI: still locked (no AI calls). Shadow Mode: still on, nothing published. No external systems changed; no Git,
deployment or paid services; EventCPH untouched.

Phase 8.5 has not been started.
