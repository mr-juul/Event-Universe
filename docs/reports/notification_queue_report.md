# Notification queue report

Date: 2026-11-13. Databases inspected: `var/shadow.sqlite3` (Phase 2 shadow run) and
`var/event_universe.sqlite3` (new operational DB). Code: `operations.backlog`, `operations.evaluate_alerts`.
**No job was deleted, cancelled or modified.**

## The 110 pending jobs

Both databases contain the same backlog, because the same register import and scraper run produced it:

| Job type | Queued | Producer | Payload | Meaning | Intended consumer | Handler today |
|---|---|---|---|---|---|---|
| `event_site_linked` | 107 | `Distributor._notify` when an event enters a site's radius (new link or re-activation) | `event_id`, `site_id`, `link_version` | "this site should consider covering this event" | Phase 4 editorial engine | none |
| `event_updated` | 3 | `EventStore._notify_sites` after a material change to a linked event | `event_id`, `site_id`, `event_version` | "content about this event may need refreshing" | Phase 4 editorial / Phase 5 publishing | none |
| `event_site_unlinked` | 0 | `Distributor` when an event leaves a site's area | `event_id`, `site_id`, `link_version` | retract site content | Phase 5 publishing | none |
| `event_cancelled` | 0 | `EventStore.transition` to `cancelled` on a linked event (priority 10) | `event_id`, `site_id`, `event_version` | retract and announce | Phase 5 publishing + Phase 6 social | none |
| `ingest_source` | 0 (4 succeeded) | the scheduler | `source_id` | operational | this process | `runtime.ingest_handler` |

Details:

- The 107 `event_site_linked` jobs cover 107 distinct events and 1 site (eventcph.dk). That is
  every event with coordinates inside the 40 km radius.
- The 3 `event_updated` jobs concern *Danmark – Norge*, *F.C. København – FC Midtjylland* and
  *Mikael Simpson – ekstrakoncert i VEGA*: register events later matched by a venue scraper. All 3
  events also have a queued `event_site_linked` job.
- `superseded` = 0. No queued notification refers to an outdated link version or event version.
- 16 of the linked jobs refer to events whose start date is already past.
- None of the 3 cancelled events has a queued linked job.
- All jobs have attempts 0 and priority 100. Nothing failed and nothing is stuck in `running`.

## Dependencies

- The jobs are **notifications, not work orders**. No current module waits for them or reads their
  results, so leaving them queued blocks nothing.
- Workers claim only job types they have handlers for (ADR-0016). The scheduled task claims only
  `ingest_source`, so these jobs are never picked up, retried or failed by accident.
- Idempotency keys are `<type>:<event>:<site>:<version>`. Re-running distribution or ingestion does
  not duplicate them. The backlog grows only with genuinely new links, changes or cancellations.

## Notes for the future consumer (Phase 4/5)

- Consume in `priority, created_at` order. `event_cancelled` (priority 10) comes before everything else.
- Before acting, re-read the current state:
  - skip a linked job if `link_version` < the current link version, or if the link is inactive
  - skip an update if `event_version` < `events.version`
  - skip events in the past
  `backlog` already counts the superseded jobs.
- Treat several jobs for one event as one unit of work (here: 3 events with both linked and updated).

## Monitoring and alerting (implemented)

`python -m event_universe backlog` lists, per job type: meaning, consumer, whether a handler exists,
queued/running/failed counts, the oldest queued timestamp and the superseded count.

`evaluate_alerts` runs at the end of every scheduled run and also via `alerts` or `ops status`. For
job types **without a handler**:

| Condition | Alert | Severity |
|---|---|---|
| ≥ 1,000 queued | `backlog.<type>` | warning |
| oldest queued > 30 days | `backlog.<type>` | warning |
| ≥ 10,000 queued | `backlog.<type>` | critical |

Alerts are upserted with `first_seen_at`, `last_seen_at` and `occurrences`. They resolve themselves
once the condition clears and are written to `var/log/event-universe.log`.

**Current state:** 110 queued, oldest under 1 day. **No alert.** With one site and roughly 100 new
events a month, the 30-day age rule will raise a warning around 2026-12-13 unless Phase 4 starts
consuming. That is intended: it reminds the owner that notifications are accumulating, without
deleting anything.
