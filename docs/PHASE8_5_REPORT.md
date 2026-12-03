# Phase 8.5 report: Capacity Planning & Operational Policy

Analysis, optimisation and simulation phase. Nothing was activated. Details: `CAPACITY_PLANNING.md`.

## 1. Baseline from Phase 8.4
459 tests OK. Load tests 100-5,000 events; three failed agent runs at 1,000 and at 5,000; 25 tasks per agent cycle,
10 new intake workflows per cycle, ≈ 1,200 tasks/day and ≈ 480 intake admissions/day. Checked against the code:
the limits are correct, but the 480/day is never reached — an intake needs 3 tasks, so the task capacity binds at
**≈ 397 new events/day**; the trend failure depends on the number of candidate clusters, not on "about 1,000
events" (the 500-event run already used 40 of 40 calls).

## 2. Bottlenecks identified
1. Task capacity (`max_tasks_per_batch` × cycles): 99 % of cycles at the limit from 1,000 events; the binding limit
   in every profile.
2. Intake admission (`max_new_workflows_per_cycle`): an upper bound behind (1).
3. Trend agent tool budget (40) with two calls per candidate.
4. Repeated computation: daily scans delayed by a backlog ran back to back on identical data.
5. Fixed 500-row reads (upcoming events, knowledge 200 rows) per task: O(N) work and silent truncation.
6. Bursts larger than ≈ two weeks of capacity: events pass before intake (13 % at 10,000 on current settings).
7. The daily operations review (`quality.report`): 116 s at 10,000 events, the longest agent-cycle step.
8. Image-needs scan: one request per upcoming event (100-330 per day measured).
Not bottlenecks: dependencies (0 early starts, dependants cancelled correctly), idempotency (0 duplicates in 19
runs), the scheduler interval (runs are short; one worker under the lock), database processing of the queue
(claim 13 ms, maintenance 75 ms with 4,000 open tasks).

## 3. Cause of the three agent failures
* 1,000 events: trend-intelligence `scan_trends`, three daily scans, `ToolLimitReached` after 40 calls — two calls
  per candidate cluster; the three scans had been delayed 2.5 days by the intake backlog and then ran together.
* 5,000 events: journalist `draft_content`, one task, three attempts, "no verified events left to write about" — a
  same-day event selected at 06:30 had passed when the production queue reached it a day later; a deterministic
  error was retried.
Different agents, different causes; neither was a timeout, an idempotency or a dependency fault.

## 4. Optimisations and measured improvements
| Optimisation | Effect |
|---|---|
| Trend: batched coverage, strongest-first within budget, deferred remainder; reads its full window and exactly its events' relations | 0 trend failures in all runs (before: 3 at 1,000); 40 performers → 40 calls instead of 85 |
| Selection stops before its budget; weekly count computed once | no selection failure with many candidates |
| Never-started daily runs superseded | 4 / 22 / 40 identical scans avoided at 1,000 / 5,000 / 10,000 |
| Expired stories closed before research/drafting | 0 journalist failures (before: 3 attempts failed at 5,000) |
| Narrow SQL filters in enrichment and assessment; coverage filtered in SQL | 500 events 68.6 → 27.3 s, 1,000 events 150 → 40 s wall (same outputs); coverage 33.7 → 20.0 ms per call at 5,000 |
No limit was raised.

## 5. Results of all load scenarios
19 isolated runs (100 → 10,000 events; normal week, weekend rush, concert announcements, mass updates, incomplete
data, research heavy, overlapping sites; three profiles). In **every** run: drained, 0 retries, 0 failed agent
runs, all integrity counters 0, no AI request, no live external action. Key figures (CAPACITY_PLANNING.md §4):
burst drain 24 h (100), 55 h (1,000), 136 h (2,500), 261 h (5,000), 478 h (10,000); a normal week of 1,000-2,500
events is absorbed with p95 latency 1.5-4.5 h; `/operations` builds in ≤ 1.3 s up to 5,000 events, ≈ 4 s at 10,000.
High volume: 5,000 overlapping events in 69 h; 10,000 burst in 136 h (119 events passed before intake, against
1,207 on current settings).

## 6. Capacity per agent
In-process CPU at 1,000 events: research 10 ms, enrichment 12.5 ms, editorial director 16.6 ms, journalist 21 ms per
task (thousands of runs per CPU minute); grows to 22-108 ms at 10,000. In production page reads dominate and must be
measured on staging. Tool calls per run: research 6, enrichment 7, director 9.4, journalist 16-18, trend 40 (budget).

## 7. Several simultaneous sites
Four overlapping sites in one group, up to 4 sites per event (852 of 909 events at 1,000; 4,255 at 5,000): one intake,
one verification, one current research and one opportunity per event; 0 duplicate central articles; one
distribution row per article and site. No existing site configuration was changed (synthetic sites only).

## 8. The three proposed operating profiles
| | Conservative | Standard | High volume |
|---|---|---|---|
| tasks per cycle / new workflows per cycle / cycle | 15 / 5 / 30 min | 25 / 10 / 30 min | 50 / 20 / 15 min |
| modelled new events per day | ≈ 238 | ≈ 397 | ≈ 1,593 |
| workflows per day (quota) | 300 | 600 | 2,500 |
| research tasks per day | 300 | 600 | 2,500 |
| new articles per week (quota / editorial cap) | 5 / 3 | 10 / 5 | 30 / 15 |
| image requests per day | 200 | 400 | 400 |
| retries per day / attempts / backoff | 30 / 3 / 600 s | 60 / 3 / 300 s | 200 / 3 / 300 s |
| timeout (lease) / concurrency | 900 s / 1 | 900 s / 1 | 900 s / 1 |
| per site: tasks per day / articles per week | 500 / 3 | 1,000 / 5 | 6,000 / 15 |
Reasons, pause conditions and the consequences of exceeding them: CAPACITY_PLANNING.md §7. Measured with each
profile: Conservative 1,000-burst 91 h (model 101 h), Standard 2,500-burst 136 h, High volume 5,000 overlapping 69 h
(model 75 h).

## 9. Recommended production configuration
Conservative for EventCPH alone (proposal), Standard for 2-3 sites, High volume only after staging measurements of
real page-read time, an incremental operations review and a capped image scan. Windows task every 15 min; agent cycle
30 min (15 min in High volume). Not applied.

## 10. Recommendation: recovery
Ready to switch on (`operational_recovery` = 1) after a backup and a kill test on a staging copy; no conflict found
with the scheduler, the orchestrator, superseding or story expiry. Keep "investigate" decisions human.

## 11. Recommendation: quota enforcement
First write the chosen profile's quota values with enforcement still **off** and watch the "Simulated quota
exceedances" card on `/operations` for a week; then switch enforcement on. Per-site quotas are ceilings because
overlapping sites count shared events for each site.

## 12. New and changed files
New: `src/event_universe/capacity.py`, `tests/test_phase8_5.py`, `docs/CAPACITY_PLANNING.md`, this report,
`var/phase8_5/run_all.py` (runner), reports `var/capacity/*.json`.
Changed: `agents/implementations.py` (trend, selection, enrichment, assessment), `agents/tools.py` (narrow filters,
coverage, `ToolBox.remaining`, `knowledge.read subject_keys`), `agents/knowledge.py` (`get_many`),
`agents/orchestrator.py` (superseding, story expiry), `synthetic.py` (8 scenarios, overlapping sites, secondary
source), `loadtest.py` (scenarios, profiles, per-agent and multi-site measurements, quota probe), `quotas.py`
(`simulate`, read-only), `ops_dashboard.py` and `web/views_operations.py` (capacity section), `cli.py`
(`ops capacity`, `ops capacity-run`, `ops loadtest --scenario`), `docs/ADR.md` (ADR-0088 – 0090),
`docs/PRODUCTION_READINESS_GAPS.md`.

## 13. Migrations
None.

## 14-15. Tests
Before 459, after **483**: 24 new (root causes 7, scenarios 4, profiles 3, recovery/quota isolation 3, `/operations`
2, safety 5). Full suite: **483 OK**.

## 16-19. Confirmations
* Windows Scheduled Task `EventUniverse-Scheduler`: **Disabled** (checked at the end; not changed).
* Real database `var/event_universe.sqlite3`: never opened; main, WAL and SHM files byte-identical to the Phase 8.4
  fingerprint (hash of the files only). Every test and helper ran with `EVENT_UNIVERSE_PROTECTED_DB` set to it.
* OpenAI: locked (no authorization, 0 AI requests in every run, tested with an API key present in the environment).
* Shadow Mode: ON (not configurable by agent settings or profiles; 0 live external actions in every run).
* Recovery and quota enforcement: still off by default; not activated anywhere real.

## 20. Missing before the next phase
Owner decisions (profile, quota values, switches); staging measurement of real page-read times; incremental
operations review; daily cap for the image-needs scan; alerting outside the Control Center; the open items in
`PRODUCTION_READINESS_GAPS.md`. Phase 8.6 has not been started.
