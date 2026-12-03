# Production readiness: limitations, online verification and what is missing (Phase 8.4)

## Known limitations
* Recovery and quota enforcement are implemented and tested but **off** (`operational_recovery` = 0,
  `quota_enforcement` = 0) until the owner decides. With recovery off, an interrupted task is re-planned as before
  (no attempt limit, no write check) and `running` scheduler rows stay until closed manually.
* Idempotency of resumed tasks rests on the task types listed in `recovery.IDEMPOTENT_TYPES`; a new task type is
  treated as "investigate" until it is added deliberately.
* Lease expiry is the only crash detector: a hung (not dead) process keeps its lease for `task_lease_seconds` (900 s)
  and its job for the worker lease (30 min).
* Load and simulation figures come from synthetic data on this machine (SQLite, one process); they are relative
  measurements, not production capacity. The real configuration was not read; production defaults were used.
* Quotas count rolling windows from stored timestamps; there is no calendar-week option and no notification when a
  quota pauses work (it is visible on `/operations` and in the audit log).
* `/operations` reads the load-test reports from `var/loadtests`; it does not run tests itself.

## Verifying a future online installation (read-only first)
1. `python -m event_universe health --deep` → every check `ok` (configuration, integrity, migrations current,
   shadow mode on, AI not authorised, scheduler heartbeat, backups fresh, disk, logs).
2. `python -m event_universe ops status` → recent runs succeed, no `running` rows older than one interval, watchdog
   healthy, no unconsumed backlog.
3. `python -m event_universe ops recovery` → no expired leases, nothing awaiting a recovery decision.
4. `python -m event_universe ops quotas` → limits as decided; nothing exceeded unexpectedly.
5. On a **copy** or a synthetic database, never the live one: `ops simulate --db <new file>` must report
   `passed: true`; `ops loadtest --db <new file> --events 1000` must drain with all integrity counters 0.
6. Control Center `/operations`: every section renders; the load-test rows are labelled synthetic.
7. Kill test on a staging copy: stop the process during a scheduler run, restart, and confirm with `ops recovery`
   that the run was closed and tasks were resumed or sent to investigation (with recovery switched on there).

## Still missing before production
* Owner decisions: switch on `operational_recovery`; quota values and `quota_enforcement`; the throughput settings
  (`max_tasks_per_batch`, `max_new_workflows_per_cycle`, agent-cycle interval) for the expected event volume. Phase
  8.5 proposes three profiles with figures (CAPACITY_PLANNING.md); none is active.
* ~~Trend-intelligence tool-call limit at about 1,000 events~~ — fixed in Phase 8.5 without raising the limit
  (batched coverage, strongest candidates first, deferred remainder; ADR-0088).
* Dossier refresh (500 per run) and image-needs scan (200 per run) cover only the nearest events at high volume.
* Phase 8.5 findings still open:
  * the image-needs scan creates one request per upcoming event without an image (about 200 per day at 1,000
    events): an image quota must be sized to that, or the scan given a daily cap — owner decision;
    → Phase 8.6: daily and per-site caps with prioritised queueing implemented (inactive); proposal 100 per day;
  * the daily operations review (`quality.report`) takes about 23 s CPU at 5,000 events, the largest single step
    in an agent cycle; → Phase 8.6: fixed (query plan + incremental review), 0.02 s at 10,000 events;
  * per-task cost still grows slowly with database size (research and assessment lookups); measured to 10,000
    events, not beyond;
  * all measurements are in-process with fixture pages: real page reads (seconds per page, per-host throttling)
    must be measured on a staging copy before a profile is chosen;
  * the editorial cap `max_selected_opportunities_per_week` (5) — not the pipeline — limits articles per week.
* Alerting outside the Control Center (e-mail/pager) for failed runs, exceeded quotas and recovery decisions.
  → Phase 8.6: local alerting (log + file outbox, deduplication, cooldown, retry, acknowledgement); e-mail,
  webhook and desktop channels prepared and disabled — needs an approved provider.
* A process supervisor or service for online operation instead of the Windows task; log shipping.
* Database: SQLite is fine for one writer; a multi-process online deployment needs a decision on the database server.
* Restore drills on the online host (backup/restore exists and is tested locally).
* Hosting decision, production WSGI server, TLS per domain and DNS (ONLINE_ARCHITECTURE.md); off-machine copies of
  backups; an external `/healthz` check.
* A security review of the public engine and the Control Center on the server (reverse proxy, headers, login).
* Data work: rights-documented images, verified ticket links and venues.
* Still owner decisions from earlier phases: `auto_commission_briefs` (off), site groups (regions), Phase 8.3
  thresholds, AI provider and budget (OpenAI locked), Shadow Mode per site and publication (off).
