# Quotas (Phase 8.4, preparatory)

Module: `src/event_universe/quotas.py`. Limits live in the existing site configuration (`settings` kind, revisioned,
validated, audited); **0 = no limit**, which is the default for every key. Enforcement is a separate agent setting,
`quota_enforcement`, default **0 = off** (owner decision). No AI spend, no transactions, no provider calls.

| Key | Scope | Window | Counts |
|---|---|---|---|
| `quota_articles_per_week` | global | 7 days | new central articles (`content_items`) |
| `quota_research_tasks_per_day` | global | 24 h | `verify_event` + `research_story` tasks |
| `quota_image_requests_per_day` | global | 24 h | image-research requests |
| `quota_pipeline_runs_per_day` | global | 24 h | workflows that did work (skipped ones not counted) |
| `quota_retries_per_day` | global | 24 h | agent runs with attempt > 1 |
| `quota_site_tasks_per_day` | per site (global → group → site) | 24 h | tasks of workflows whose events the site shows |
| `quota_site_articles_per_week` | per site | 7 days | articles whose events the site shows |

Global keys are read from the global scope only; per-site keys use the effective configuration of each site.

## Usage, estimate, limit
`quotas.status()` (CLI `ops quotas`, `/operations`) shows per quota: limit, **used** (real records in the window),
**estimated** (used + work already waiting: open research tasks and queued event notifications, approved briefs not
yet commissioned, tasks waiting to retry), remaining, exceeded and `resume_at` (when enough of the window expires).
The locked AI budget is shown next to it, read-only.

## Enforcement (only when `quota_enforcement` = 1)
* New workflow over a limit → created but **paused**: first tasks `waiting` until `resume_at`, workflow `waiting`,
  audit `workflow.paused_quota`. Paused work is never dropped; the normal maintenance resumes it.
* Retry over the retry quota → the retry is deferred to `resume_at` (error notes "retry paused").
* Image request over the quota → `QuotaExceeded`; the scheduled needs scan stops and reports `paused`.
* Per-site quotas pause only when **every** site the work concerns is over its limit: one site's quota never blocks
  another site.

## Not decided (owner)
Actual limit values; whether enforcement should be switched on; whether articles per site should count all sites an
article is eligible for (now: sites that show its events). Future monetary limits stay in the existing AI budget.
