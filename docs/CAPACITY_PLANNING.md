# Capacity planning (Phase 8.5)

Every figure below comes from **synthetic, isolated databases** (`var/phase8_5/capacity/*.sqlite3`, reports in
`var/capacity/`). Runs used the real scheduler, worker, orchestrator, agents and editorial steps with a simulated
clock and in-memory fixture pages. **No network time is included.** Treat the figures as relative measurements of
the limits and the code, not as production capacity. The real database was never opened.

## 1. Phase 8.4 baseline, checked against the code
| Observation (Phase 8.4) | Code / measurement | Verdict |
|---|---|---|
| 25 agent tasks per run | `max_tasks_per_batch` = 25 (`agents/settings.py`) | correct, per **agent cycle** |
| 10 new workflows per cycle | `max_new_workflows_per_cycle` = 10 | correct, but these are **event intakes only**; daily and production workflows are extra |
| about 1,200 tasks per day | 25 × 48 cycles (agent cycle every 30 min; the Windows task every 15 min) | correct |
| about 480 new workflows per day | 10 × 48 = 480 intake **admissions** | correct as an upper bound, **never reached**: an intake is 3 tasks, so the task capacity binds first at about **397 new events/day** |
| trend agent limit "at about 1,000 events" | it depends on the number of candidate clusters (2 calls each + 5), not on events: the 500-event run already used 40 of 40 calls | corrected |
| 3 failed runs at 1,000 and at 5,000 | two **different** causes (below) | corrected |

## 2. The three agent failures
| Run | Agent / task | Error | Root cause |
|---|---|---|---|
| 1,000 events | trend-intelligence `scan_trends` × 3 (one per daily scan) | `ToolLimitReached` after 40 calls | each candidate cost two calls (`content.coverage` + `opportunity.record`); 19-20 candidates + 5 fixed calls > 40. The intake backlog had delayed the three daily scans for 2.5 days; they then ran back to back on the same data and failed identically (repeated computation). Dependent selections were cancelled. |
| 5,000 events | journalist `draft_content`, 3 attempts of one task | `no verified events left to write about` | a story about an event on the same day was selected at 06:30; the production queue was a day behind, so the event was past when the journalist ran. A deterministic error was retried three times. Not an idempotency or dependency bug: the dependencies worked (dependants cancelled). |

Reproduced in `tests/test_phase8_5.py` (`AgentFailureRootCauseTests`): 40 performers with two dates each (the old
algorithm would need 85 calls), three un-started daily scans, a selected story whose event passes before the
production queue reaches it.

## 3. Optimisations and their effect
| Change | Before | After |
|---|---|---|
| Trend scan: one batched coverage lookup; candidates scored first, recorded strongest-first while the budget allows, the rest reported as `deferred` | 2 calls per candidate, failure at about 18+ candidates | 1 call per candidate; never fails; same scores and thresholds; 40 performers → completed within 40 calls |
| Trend reads exactly the relations of the events in its window (`knowledge.read subject_keys`) and its whole window (`limit` 5,000) | knowledge read capped at the newest 200 rows, events at 500 | complete data |
| Selection stops before its budget; weekly-cap count computed once | possible failure with many candidates | leftovers stay `proposed` for the next scan |
| Daily runs that never started are superseded by the next day's (`workflow.superseded`) | 3-12 identical scans back to back after a backlog | one scan per backlog; 4 superseded at 1,000, 22 at 5,000, 40 at 10,000 |
| Productions whose events are all past or cancelled are closed before research/drafting (`workflow.story_expired`) | journalist failed 3× | closed once, unwritten draft rejected, written draft to a person; 1 case at 5,000 and at 10,000 |
| Enrichment and assessment use narrow SQL filters (venue, title, date range) instead of reading 500 upcoming events per task | O(N) per task, and truncated at 500 rows | 500 events: 68.6 s → 27.3 s; 1,000 events: 150 s → 40 s (identical outputs, measured alone) |
| `content.coverage` filters events in SQL | 33.7 ms per call at 5,000 events | 20.0 ms (same results) |

Limits were **not** raised (trend agent still 40 tool calls, attempts 3, lease 900 s).

## 4. Results of the load scenarios (current settings unless named)
Burst = every event discovered at once (worst case). `24 h wait` = intakes still queued / tasks still open after the
first day ("waiting for the next cycle"). Retry and failure rate were **0** in every run; every integrity counter was
0 (no duplicate workflows, articles or dossiers, nothing stuck or leased, nothing approved past a failed check, no
live external action, no AI request). Wall times of parallel runs are inflated by up to 2×.

| Run | Events | Drained after (sim. h) | Tasks | Tool calls | Peak queue (intake / tasks) | 24 h wait | p95 intake latency | Articles | Max `/operations` build |
|---|---|---|---|---|---|---|---|---|---|
| burst | 100 | 24 | 318 | 2,424 | 84 / 32 | 0 / 0 | 5.5 h | 5 | 54 ms |
| burst | 500 | 28 | 1,410 | 10,704 | 448 / 218 | 0 / 182 | 26.5 h | 5 | 230 ms |
| burst | 1,000 | 55 | 2,766 | 20,646 | 899 / 458 | 419 / 278 | 52 h | 5 | 372 ms |
| burst | 2,500 | 136 | 6,831 | 50,429 | 2,272 / 1,091 | 1,792 / 278 | 129 h | 5 | 1.1 s |
| burst | 5,000 | 261 | 13,092 | 96,243 | 4,545 / 1,668 | 4,065 / 278 | 248 h | 9 (+1 expired) | 1.2 s |
| burst | 10,000 | 478 | 23,982 | 176,001 | 9,140 / 1,788 | 8,660 / 278 | 454 h | 14 (+1 expired) | 4.1 s |
| normal week | 1,000 | 169.5 (arrivals over 7 days) | 2,715 | 22,185 | 26 / 29 | 23 / 5 | 1.5 h | 6 | 557 ms |
| weekend rush | 1,000 | 61 | 2,766 | 20,767 | 107 / 326 | 98 / 182 | 11 h | 5 | 332 ms |
| concert announcements (3 waves) | 1,000 | 112 | 2,733 | 21,470 | 336 / 158 | 0 / 0 | 18.5 h | 5 | 337 ms |
| mass updates (40 % change time) | 1,000 | 71.5 | 3,585 | 26,423 | 899 / 578 | 419 / 278 | 67.5 h | 5 | 489 ms |
| incomplete (secondary source, half the pages bad) | 1,000 | 55 | 2,766 | 20,491 | 899 / 458 | 419 / 278 | 52 h | 2 approved, 3 to a person | 880 ms |
| research heavy (secondary source, all within 3-14 days) | 1,000 | 55 | 2,766 | 20,594 | 899 / 458 | 419 / 278 | 52 h | 4 approved, 1 to a person | 752 ms |
| overlapping sites (4 sites, 1 group) | 1,000 | 55 | 2,766 | 20,691 | 2,171 / 458 | 1,016 / 278 | 52 h | 5 | 299 ms |
| conservative, normal week | 500 | 169 | 1,377 | 11,653 | 13 / 12 | 13 / 0 | 1.5 h | 4 | 197 ms |
| conservative, burst | 1,000 | 91 | 2,748 | 20,490 | 904 / 21 | 664 / 21 | 86.5 h | 3 | 308 ms |
| standard, normal week | 2,500 | 172.5 | 6,720 | 51,989 | 76 / 29 | 75 / 5 | 4.5 h | 6 | 1.0 s |
| standard, burst | 2,500 | 136 | 6,831 | 50,429 | 2,272 / 1,091 | 1,792 / 278 | 129 h | 5 | 633 ms |
| high volume, overlapping sites | 5,000 | 68.75 | 13,767 | 101,594 | 10,759 / 2,263 | 6,174 / 1,063 | 65 h | 15 | 1.2 s |
| high volume, burst | 10,000 | 135.75 | 27,201 | 200,010 | 9,130 / 4,306 | 7,210 / 1,063 | 129 h | 15 | 2.5 s |

Observations:
* **The limits, not the agents, set the pace.** At 1,000+ events 99 % of agent cycles used their whole batch; the
  analytic model (`capacity.model`) predicts the drain time within 10 % (standard: 60 h modelled vs 55 h measured for
  1,000 events; high volume: 75 h vs 69 h for 5,000 and 151 h vs 136 h for 10,000; conservative: 101 h vs 91 h).
* **A burst larger than about two weeks of capacity loses events**: at 10,000 events 1,207 intakes (13 %) were
  skipped because the event had already taken place when its turn came (2,500: 21; 5,000: 223). With the High
  volume profile the same burst drains in 136 h instead of 478 h and only 119 intakes (1.3 %) are skipped.
* A normal week of 1,000-2,500 new events is absorbed within hours (p95 1.5-4.5 h).
* Research and production are never repeated per site: see section 6.
* Per-agent CPU per task grows slowly with database size (event-enrichment 12 ms at 1,000 → 88 ms at 10,000;
  editorial director 17 → 108 ms). The daily operations review (`quality.report`) is the largest single step:
  0.16 s at 1,000, 23 s at 5,000, **116 s at 10,000** — the cause of the longest agent cycle.
* `/operations` stays under 1.3 s up to 5,000 events and takes about 4 s at 10,000.

## 5. Capacity per agent (1,000-event burst, current settings, in-process CPU, no network)
| Agent | Runs | Tool calls per run | Avg ms | Runs per CPU minute |
|---|---|---|---|---|
| event-research | 914 | 6.0 | 10.0 | 6,022 |
| event-enrichment | 909 | 7.0 | 12.5 | 4,797 |
| editorial-director | 910 | 9.4 | 16.6 | 3,615 |
| journalist | 5 | 18.2 | 20.8 | 2,882 |
| editor-in-chief | 5 | 6.4 | 13.8 | 4,338 |
| image-research / SEO / GEO | 5 each | 3-5 | 5-6 | > 10,000 |
| trend-intelligence | 1 | 40 (budget) | 94.5 | 635 |
| platform-director | 1 | 3 | 159 | 378 |

In production the event-research agent reads up to 6 official pages per task (per-host throttling); that network
time, not CPU, will dominate and must be measured on a staging copy.

## 6. Several sites with overlapping areas
Scenario `overlapping_sites`: four sites (København 15 km inside Storkøbenhavn 35 km, Nordsjælland 30 km, Roskilde
30 km), one site group, different editorial rules (`weekend_guides`, `listing_days`, `editorial_articles` off).
At 1,000 events 852 events lie in two or more sites (up to 4); at 5,000 (high volume) 4,255. In both runs:
| Check | Result |
|---|---|
| intake workflows per event version | max 1 |
| completed verifications per event version | max 1 |
| current research per event | max 1 |
| opportunities per key (trend, brief, story) | max 1 |
| central articles with the same events | 0 duplicates |
| distribution rows per article and site | max 1 (eligibility evaluated per site, the article itself once) |

Overlap affects only per-site counts: a shared event counts for each site that shows it, so per-site quotas are
ceilings, not shares (section 7).

## 7. Proposed operating profiles (PROPOSALS — none is active)
Source: `capacity.PROFILES`; shown on `/operations` as "Recommended operating profiles". Applying one is an owner
decision (`agents limits set …`, `agents schedule --minutes …`, quota keys in the global site configuration).

| Setting | Conservative | Standard | High volume | Why |
|---|---|---|---|---|
| `max_tasks_per_batch` | 15 | 25 (= today) | 50 | with the interval it sets the task capacity |
| `max_new_workflows_per_cycle` | 5 | 10 (= today) | 20 | intake admission; leaves batch room for production and daily work |
| agent-cycle interval | 30 min | 30 min | 15 min (= the Windows task) | more cycles instead of bigger ones keeps each run short |
| `max_task_attempts` | 3 | 3 | 3 | transient errors get two more chances; deterministic ones are now closed instead |
| `retry_backoff_seconds` | 600 | 300 | 300 | slower retries when capacity is small |
| `task_lease_seconds` (timeout) | 900 | 900 | 900 | longest measured step 116 s (10,000 events): ample margin |
| `max_concurrent_tasks` | 1 | 1 | 1 | one SQLite writer under the single-instance lock |
| `max_selected_opportunities_per_week` | 3 | 5 (= today) | 15 | the editorial cap that actually limits articles |
| quota: workflows per day | 300 | 600 | 2,500 | measured peak 250 / 497 / 1,957 |
| quota: research tasks per day | 300 | 600 | 2,500 | measured peak 248 / 495 / 1,955 |
| quota: new articles per week | 5 | 10 | 30 | above the weekly editorial cap: only catches anomalies |
| quota: image requests per day | 200 | 400 | 400 | the needs scan opens up to 2 × 200 per day (measured peak 103-331) |
| quota: retries per day | 30 | 60 | 200 | 0 retries measured; many retries = something is wrong |
| quota per site: tasks per day | 500 | 1,000 | 6,000 | overlapping sites count shared events for each site (5,514 measured) |
| quota per site: articles per week | 3 | 5 | 15 | equals the weekly cap; overlapping sites count shared articles |
| automatic pause conditions | quota reached; >30 retries/day; failure rate > 10 %/24 h (alert); a recovery decision waiting | same with >60 retries, >15 %, backlog > 2 days of capacity | same with >200 retries, and 3 consecutive runs longer than 15 min | pause = wait for the window, never drop work |
| **modelled capacity** | 720 tasks/day, **≈ 238 new events/day**, 3 articles/week | 1,200 tasks/day, **≈ 397 new events/day**, 5 articles/week | 4,800 tasks/day, **≈ 1,593 new events/day**, 15 articles/week | binding limit: task capacity in all three |
| burst absorbed in 24 h / 7 days | ≈ 240 / 1,650 | ≈ 400 / 2,800 | ≈ 1,600 / 11,000 | |

Consequences of exceeding a profile: new events wait in the notification queue (never lost) but the latency grows by
one day per day of capacity; events whose date passes before intake are skipped (13 % in the 10,000 burst on
standard settings); with quota enforcement on, new workflows are created paused and resume when the 24-hour window
frees up; per-site quotas pause only when every site an event belongs to is over its limit.

## 8. Recommended production configuration
* **Start with Conservative for EventCPH alone** (a few hundred upcoming events): 238 new events/day is far above the
  expected flow, it keeps every run short and leaves room to measure real page-read times.
* Move to **Standard** when 2-3 sites run (up to about 2,500 upcoming events; a normal week is absorbed in hours).
* **High volume** only after (a) staging measurements of real research time per task fit 50 tasks into 15 minutes,
  (b) the daily operations review is made incremental (116 s at 10,000 events), (c) the image-needs scan is capped.
* Scheduler: keep the Windows task at **15 minutes**; agent cycle 30 min (Conservative/Standard), 15 min (High).

## 9. Recovery and quota enforcement: findings and how to switch them on
Tested in isolation (`RecoveryAndQuotaIsolationTests`, Phase 8.4 tests): quota pause and resume when the window frees
up; a quota-paused daily scan is superseded by the next day's (no doubling); recovery after an interrupted
production followed by story expiry closes it cleanly; no conflict between superseding and recovery (superseding only
touches workflows with no task ever started, recovery only tasks with an expired lease).

Safe activation (owner decision, one switch at a time):
1. Backup (`backup create`), then on a **copy** run `ops simulate` and `ops capacity-run --events 1000` → all checks
   pass.
2. Recovery: `agents limits set operational_recovery 1`; watch `ops recovery` and `/operations` for a week (expected:
   only `resume` events; every `investigate` needs a person).
3. Quotas: write the chosen profile's quota keys into the global settings configuration (draft → activate, audited),
   watch "Simulated quota exceedances" on `/operations` for a week with enforcement still off, then
   `agents limits set quota_enforcement 1`.
4. Roll back by setting the switch to 0; nothing is lost (paused work resumes, investigated tasks stay visible).

## 10. Known limitations
* No network or page-read time in any figure; one worker; SQLite on a local disk.
* Synthetic events and pages; performers and venues are drawn from small pools (more clustering than reality).
* Per-task CPU grows with database size; measured up to 10,000 events.
* ~~The operations review and the image-needs scan are the next scaling work.~~ Done in Phase 8.6 (section 11).

## 11. Phase 8.6 additions
**Operational review.** The 116 s were one query: the date-conflict check let SQLite pair events through the
source index (one source = every pair). Pinned to the title index, and the pairwise check is now incremental with
checkpoints (`ops_review.py`); the other checks are indexed aggregates. Same counts as the full review in every test
and measurement (`var/phase8_6/review_measurements.json`, in-memory copies of the Phase 8.5 databases):

| Events | Existing full review | Fixed full review | Incremental first pass | Incremental after 1 % changed |
|---|---|---|---|---|
| 1,000 | 0.08 s | 0.001 s | 0.005 s | 0.002 s (10 events) |
| 5,000 | 3.0 s | 0.009 s | 0.07 s | 0.010 s (50 events) |
| 10,000 | 14.4 s (116 s inside the loaded simulation) | 0.021 s | 0.25 s | 0.024 s (100 events) |

**Image-request caps** (7 simulated days, 1,000 events arriving over the week; `var/capacity/image_cap_simulation.json`):

| Daily cap | Requests created | Queued at the end | Events ≤ 7 days without image work | Articles without | Max per day |
|---|---|---|---|---|---|
| none | 486 | 0 | 0 | 1 | 132 |
| 50 | 352 | 111 | **56** | 1 | 50 |
| 100 | 486 | 0 | 0 | 1 | 100 |
| 150 | 486 | 0 | 0 | 1 | 132 |
| 200 | 486 | 0 | 0 | 1 | 132 |

A cap of 100 delays some requests by hours but loses no coverage; 50 leaves 56 near events without image work.
Per-site cap (overlapping sites, cap 100, site cap 40): 177 requests, every request for an event within 14 days
(median 6 days ahead): the priority order works. Proposed: Conservative 100 / 60 per site, Standard 150 / 75, High
volume 300 / 150. Image requests never approve an image or its rights.

**Seven-day quota enforcement** (Conservative, `var/capacity/quota_simulation.json`): with 1,000 events in a week
and with a 2,500-event burst, no workflow, research, article or site quota was reached — the task capacity (720 per
day) throttles first; only the image cap bound (209 needs queued in the burst, none dropped). With a deliberately
tight quota the unit tests show workflows created paused, resumed after the window, and the affected sites listed.
The burst was not drained after 7 days (expected at 238 events/day).

**Profiles** are versioned (`capacity.PROFILES_VERSION`, change log in `capacity.CHANGES`); Conservative is the
recommended start, none is active. `/operations` shows the comparison and a switch preview with the queue delay for
the current backlog.
