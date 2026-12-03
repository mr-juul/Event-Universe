# Phase 8.6 report: Controlled Operations & Pre-Production Readiness

Preparation and validation only. Nothing was activated; the real database was never opened or copied.

## 1. Implemented
* Incremental operational review with checkpoints and resume (`ops_review.py`); the date-conflict check pinned to
  the title index.
* Image-request caps (daily and per site), ranked by editorial value, overflow queued (`image_request_deferred`).
* Local alerting: nine new alert conditions, notifications with deduplication, cooldown, retry, delivery status,
  audit and acknowledgement (`notifications.py`); log and file channels; e-mail, webhook and desktop disabled.
* Versioned operating profiles with comparison and switch preview; Conservative marked as the recommended start.
* Seven-day quota enforcement simulation and image-cap simulation on synthetic databases (`capacity.py`).
* Recovery drill on an isolated copy (`recovery.drill`, `ops recovery-drill`) and the activation procedure
  (`RECOVERY_ACTIVATION.md`).
* Production readiness checklist (`readiness.py`) and the readiness sections on `/operations`.

## 2. Reused modules
Quality report and knowledge store (checkpoints), alerts table and `evaluate_alerts`, job queue (notification
outbox, image queue, retry), audit log, site configuration and quotas (caps), backup create/verify/restore, recovery
(Phase 8.4), synthetic databases and load tests (Phase 8.4/8.5), capacity model (Phase 8.5), Control Center UI.

## 3. Incremental processing — measured
The 116 s of Phase 8.5 were one query plan (date conflicts paired through the source index). On in-memory copies of
the Phase 8.5 databases, same counts as the existing full review in every case:

| Events | Existing full | Fixed full | Incremental first pass | Incremental, 1 % changed |
|---|---|---|---|---|
| 1,000 | 0.08 s | 0.001 s | 0.005 s | 0.002 s |
| 5,000 | 3.0 s | 0.009 s | 0.07 s | 0.010 s |
| 10,000 | 14.4 s (116 s in the loaded run) | 0.021 s | 0.25 s | 0.024 s |

Checkpoint per batch; an interrupted pass resumes without processing anything twice (tested); weekly or rule-change
full pass; same-second changes re-read. No editorial rule changed.

## 4. Image-request caps — recommendation
1,000 events over 7 days: no cap 486 requests (max 132/day); cap 100 → same 486, nothing uncovered; cap 50 → 352,
111 still queued, 56 events within 7 days without image work; caps 150/200 hardly bind. Per-site cap 40 on
overlapping sites: every request for an event within 14 days. **Proposal: 100 per day (Conservative), 150
(Standard), 300 (High volume); per site 60 / 75 / 150.** Not active (needs quota enforcement and a configured value).
Requests never approve images or rights.

## 5. Alerting — results
Detects scheduler (existing), pipeline failures, repeated agent failures, stalled pipeline, recovery events and
decisions, database check, missing or stale backups, exceeded quotas, critical data-quality findings, intake queue
without progress. Critical / warning / info. Tested: one notification per episode, reminders per cooldown (critical
1 h, warning 12 h, info once), none after acknowledgement, retry with backoff and visible attempts/last error,
delivery to the local file, external channels refuse, the scheduler run does not report its own outbox as backlog.

## 6. Profiles and simulations
Profiles unchanged in throughput (15/5/30 min, 25/10/30 min, 50/20/15 min; 238 / 397 / 1,593 new events/day; 3 / 5
/ 15 articles/week); version `2026-11-15.2` adds the image caps. Compare table and switch preview (queue delay for
today's backlog) on `/operations`, labelled proposals/simulated.

## 7. Quota enforcement — seven-day simulation (Conservative, synthetic)
1,000 events in a week and a 2,500-event burst: no workflow, research, article or site quota reached — the
Conservative task capacity throttles first; only the image cap bound (209 needs queued in the burst, nothing
dropped); no task or article paused; no site affected. With a deliberately tight quota (test) workflows are created
paused, resume after the window and the affected sites are listed. Shown on `/operations` as SIMULATED.

## 8. Recovery drill
`passed: true`: backup verified (checksum, integrity) → copy → recovery on in the copy only → task lease, job lease
and scheduler run left behind → restart: task resumed and completed, job re-queued, run closed → 114 tasks before
and after, none missing, none running, integrity counters 0 → switch back off → backup restored, counts equal.
Procedure: `RECOVERY_ACTIVATION.md`.

## 9. Production readiness checklist (as shown on `/operations` for this repository)
| Item | Status |
|---|---|
| Database backup | Not ready in this installation folder (no backup there) — the mechanism is tested |
| Restore test | Ready (drill) |
| Recovery | Needs owner decision |
| Scheduler (Windows task) | Needs owner decision (disabled by the owner) |
| Quota enforcement | Needs owner decision |
| Image request cap | Needs owner decision |
| Alerting (local) | Ready |
| Alerting (e-mail / webhook) | Needs external setup |
| AI provider | Needs owner decision (OpenAI locked) |
| Shadow Mode | Ready (ON) |
| Operational review | Ready |
| Public website engine | Needs external setup |
| SEO | Not relevant yet |
| Media rights | Not ready (rights-documented images missing) |
| Site configuration | Needs owner decision |
| Security | Needs external setup |
| Monitoring | Needs external setup |
| External hosting | Needs external setup |
| Real page reads on a test copy | Not ready |
No item is "ready" without a document and evidence (enforced in code and tested).

## 10. New and changed files
New: `ops_review.py`, `notifications.py`, `readiness.py`, `tests/test_phase8_6.py`, `docs/RECOVERY_ACTIVATION.md`,
this report, `var/phase8_6/measure_review.py`, `var/phase8_6/run_sims.py`, reports in `var/capacity/` and
`var/phase8_6/`.
Changed: `quality.py` (index-pinned check, precomputed counts), `agents/tools.py` (`quality.report` via the
incremental review), `intelligence/image_research.py` (needs, caps, queue), `intelligence/pipeline.py` (queue
handler), `quotas.py` and `site_config.py` (per-site image quota), `operations.py` (extended alerts, delivery),
`recovery.py` (drill), `capacity.py` (versions, compare, preview, simulations), `synthetic.py`/`loadtest.py`
(global configuration for synthetic runs), `ops_dashboard.py`, `web/views_operations.py`, `web/app.py`, `cli.py`
(`ops notifications`, `ops ack`, `ops recovery-drill`), docs (`CAPACITY_PLANNING.md`, `PRODUCTION_READINESS_GAPS.md`,
`ADR.md` 0091-0093).

## 11. Migrations
None.

## 12. Tests
Before 483. After: **26 new Phase 8.6 tests**; full suite **541 OK** (the total also contains tests added in the
same period by the separate design-system work, which this phase did not touch).

## 13. Known limitations
* All figures synthetic and in-process; no network time.
* Incremental review relies on `events.updated_at`; back-dated changes are caught by the weekly full pass.
* The drill leaves leases with one worker (one task lease); a real process kill is covered by the Phase 8.4 tests.
* Image-cap deferral events are recorded per re-queue (the audit count exceeds the number of distinct needs).
* Desktop, e-mail and webhook channels are stubs.

## 14. Missing before an online installation
Owner decisions (profile, caps, quota and recovery switches, scheduler); a verified backup and the recovery
procedure on a copy of the real database; measurement of real page reads on a separate copy; external notification
provider; hosting, TLS, security review, external monitoring; rights-documented images; site configuration.

## 15-20. Confirmations
* Windows Scheduled Task `EventUniverse-Scheduler`: **Disabled**, not changed (checked at the end).
* Real database `var/event_universe.sqlite3`: not opened, not copied, not migrated; files byte-identical to the
  Phase 8.4 fingerprint (file hashes only). All tests and helpers ran with `EVENT_UNIVERSE_PROTECTED_DB`.
* OpenAI: locked; 0 AI requests.
* Shadow Mode: ON; 0 live external actions.
* Recovery and quota enforcement: off (defaults 0; only synthetic databases had them switched on).
* No external actions: no e-mail, webhook, desktop notification, deployment, Git, network or paid service.

Phase 8.7 has not been started.
