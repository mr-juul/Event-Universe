# Phase 2.1 report: Local Operations, Geocoding and Data Quality

Date: 2026-11-13. Everything runs locally: no Git, no repository, no push or deploy, no Node.js.
EventCPH (both folders), FirstServed and Motels.dk were not modified; the EventCPH register CSV was
only read. Shadow mode is on throughout. No paid provider was used.

## Deliverables

| # | Deliverable | Location |
|---|---|---|
| 1 | Geocoding implementation report | `docs/GEOCODING_IMPLEMENTATION.md` |
| 2 | Provider evaluation update (Datafordeleren/KDS, Geoapify, OpenCage) | `docs/GEOCODING_PROVIDER_EVALUATION.md` (Phase 2.1 section at the top) |
| 3 | Venue verification report | `docs/reports/venue_verification_report.md` |
| 4 | Windows Scheduler setup report | `docs/WINDOWS_SCHEDULER_SETUP.md` |
| 5 | Title precedence documentation | `docs/TITLE_PRECEDENCE.md` |
| 6 | Notification queue report | `docs/reports/notification_queue_report.md` |
| 7 | Data quality report (generated) | `docs/reports/data_quality_report.md` |
| 8 | ADR updates | `docs/ADR.md`: ADR-0017 accepted; new ADR-0018 to ADR-0022 |
| 9 | Migration plan update, incl. future deployment requirements | `EVENT_UNIVERSE_MIGRATION_PLAN.md` |
| 10 | Test results | below |

## What was built

| Area | Files |
|---|---|
| Schema 0003 | `migrations/0003_quality_operations.sql`. Adds `field_precedence`, `review_items`, `alerts` and `operation_runs`; the title columns; `source_title`; `venues.address_ref`; `event_sources.editorial`. Includes backfills. |
| Title precedence and review | `titles.py`, `review.py`, `events.py` (`_title_decision`, `_display_decision`, `set_precedence`, `set_display_title`, `set_canonical_title`) |
| Geocoding | `geocoders.py` (DAR, Geoapify, OpenCage, UTM→WGS84, approval gate), `geocoding.py` (fallback chain, per-provider cache, `--replace-approximate`, details), `venues.py` (`mark_verified`) |
| Operations | `operations.py` (lock, logging, run history, backlog, alerts), `wintask.py` (Task Scheduler XML/schtasks), `tools/scheduled_run.py`, `runtime.py` (disabled sources are skipped) |
| Data quality | `quality.py` (12 checks, JSON and Markdown output) |
| CLI | the commands listed below |

The new CLI commands:

- `venue report|verify|geocode`
- `source list|enable|disable|precedence`
- `review list|accept|reject`
- `set-display-title`
- `quality`, `backlog`, `alerts`
- `ops status|install-task|uninstall-task|enable-task|disable-task|run-task`
- `run`, which is now single-instance, logged and recorded

## Operational results

- **Operational DB** `var/event_universe.sqlite3`:
  - eventcph.dk (55.6761, 12.5683, radius 40 km)
  - 31 venues
  - 77 register events
  - 4 scraper schedules (24 h)
  - after the first scheduled run: 115 events (112 discovered, 3 cancelled) and 107 active site links
- **Geocoding (DAR, free):**
  - 22 of 31 venues now have official address points (confidence 0.95, moved 22–963 m from the
    approximate seed)
  - 8 venues have no street address; Tivoli was not found
  - 0 errors, 45 requests
  - **All 31 venues remain `unverified`.**
- **Scheduled task** `\EventUniverse-Scheduler`:
  - installed for the current user; runs every 15 min and at logon
  - verification run: Last Result 0, `operation_runs` succeeded, 4 ingestion jobs succeeded, 0 alerts,
    log and lock working
- **Title precedence on live data:**
  - the terse VEGA title for *"Mikael Simpson – ekstrakoncert i VEGA"* was **not** applied (review item 1)
  - 2 cosmetic dash changes from Parken were applied to the canonical title only
  - all 77 register events keep their editorial display title
- **Notification queue:** 110 queued (107 `event_site_linked`, 3 `event_updated`). All are intact,
  none superseded, and no consumer exists before Phase 4. Monitoring is in place; there is no alert
  yet (warning at 30 days or 1,000 queued).

## Data quality summary (operational DB, 115 events, 31 venues)

| Check | Count | Interpretation |
|---|---|---|
| Events without coordinates | 1 | CPH:DOX 2027 (festival, no venue). Kept, not distributed. |
| Unverified venues | 31 (100 %) | Expected. 22 have official address points; human check pending. |
| Venues without coordinates | 0 | |
| Events without start time | 54 (47 %) | Mostly register events and multi-day items. Date-only by design (ADR-0015). |
| Missing official URL | 0 | |
| Duplicate candidates | 0 | |
| Conflicting information (review queue) | 1 | Mikael Simpson title |
| Disputed events | 0 | |
| Same title/venue on nearby dates | 2 | Parken: *F.C. København-FC Midtjylland* (29 Nov vs 2 Dec), *The Minds of 99* (18 and 19 Jun 2027). The second is plausibly two concerts; the first needs checking. |
| Cancelled events | 3 | VEGA (dreamcastmoe, Leenalchi, Solomon Fox) |
| Low-confidence locations | 16 | Events at the 9 unresolved, approximate venues |
| Missing provenance | 0 | |

Event-level `confidence` is not populated by any source yet. Low confidence is therefore measured
through venue coordinate confidence (documented in `quality.py`).

## Test results

`python -m unittest discover -s tests -t .` gave **143 tests, OK (2.7 s)**, on Python 3.11.9 with
SQLite 3.45.1.

| Module | Tests | |
|---|---|---|
| test_cli | 1 | existing |
| test_comparison | 3 | existing |
| test_events | 15 | existing |
| test_foundation | 13 | existing |
| test_http_fetcher | 7 | existing |
| test_import | 6 | existing |
| test_jobs_gate | 10 | existing |
| test_scheduler | 9 | existing |
| test_sites_distribution | 14 | existing |
| test_sources | 20 | existing |
| test_venues_geocoding | 9 | existing |
| **test_titles** | 11 | new: title classification, precedence, display title, review queue, migration backfill |
| **test_geocoders** | 13 | new: UTM conversion, address split, DAR (fake HTTP), fallbacks, approval gate, replace-approximate, cache, not-storable, verification |
| **test_operations** | 12 | new: lock, backlog, backlog/stale/paused/overdue alerts, run history, failed run, disabled source, quality report, task XML, operational CLI |

All 107 existing tests pass unchanged; no test was weakened or removed. No test makes network calls.

## Open items for the owner (no action taken)

1. Check venue coordinates by hand, starting with BaneGaarden (963 m), Amager Bio, Krudttønden and
   Lyngby Stadion. Add addresses or manual coordinates for the 9 unresolved venues.
2. Decide review item 1 (`review accept 1` or `review reject 1`).
3. Decide whether the task must run while logged out (stored password or S4U).
4. Decide whether a name-based fallback geocoder is wanted (OpenCage paid, or Geoapify after
   confirming its terms). Not needed at current volume.
5. The KDS shared token will need replacing when KDS introduces user management (late 2026 or early 2027).

## Risks

- The PC is a corporate device. Group policy could remove user scheduled tasks; `ops status` shows the
  task state.
- DAR access points are entrances. For large sites (stadiums, BaneGaarden) they may differ from the
  event location by a few hundred metres. This does not matter for a 40 km radius, but it will matter
  for maps.
- The notification backlog grows until Phase 4 consumes it. That is by design and is monitored.

Phase 3 has **not** been started.
