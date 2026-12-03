# Event Universe — Phase 2 report

Date: 2026-11-13. Scope: event ingestion, EventCPH as the first data source, venues, geocoding,
geographic distribution and scheduler. Shadow mode remained on throughout.
Nothing was published or deployed. No EventCPH, FirstServed or Motels.dk file was modified.
Nothing was committed or pushed (Git is not installed).

## 1. What was built

| Module | Responsibility |
|---|---|
| `sources/base.py` | Common source interface: `EventSource.discover(fetcher) → Discovery(events, issues)`, `SourceInfo`, `AccessPolicy` (HTTPS host and path allowlist), `Fetcher` protocol |
| `sources/http.py` | `HttpFetcher`: robots.txt, 2 s per-host throttle, 10 s timeout, 2 MiB cap, retries on 429/5xx, allowlist-checked redirects, per-run request budget, **incremental fetching** (6 h fresh cache, then conditional GET with ETag / Last-Modified) |
| `sources/{vega,parken,teater_hund,huset}.py` | Parsers ported from EventCPH, producing canonical `SourceEvent`s |
| `ingestion.py` | `IngestionEngine`: discover → validate → identity/duplicates → store → distribute. One running run per source (unique index), stale-run recovery, per-item rejection, run history in `source_runs`. Depends only on the interfaces. |
| `runtime.py` | Wiring: source registry → ingestion job handler, default schedules |
| `scheduler.py` | Persistent schedules, idempotent slot-keyed job creation, missed-slot skipping, global pause/resume, per-schedule enable/disable, heartbeat, watchdog, `Worker`, `run_loop` |
| `venues.py` | Venue registry: aliases, idempotent seeding, coordinate corrections with history, propagation to events that inherited coordinates, redistribution |
| `geocoding.py` | Provider-independent interface, cache, confidence and ambiguity rules, storage-rights enforcement. Default provider is disabled. |
| `importers/eventregister.py` | Read-only import of `eventregister.csv` with batch and row records plus a markdown report |
| `comparison.py` | Read-only shadow comparison against EventCPH's `kalender.html` and `website-release.json` |
| `timezones.py` | Europe/Copenhagen offsets without the `tzdata` package (missing on this Windows Python) |
| Phase 1 changes | Date-only events (`time_precision`), coordinate provenance on events, venue resolution delegated to the registry |

Database migration `0002_ingestion.sql`:
- New venue columns: postal code, country, website, source, verification, coordinate status/source/confidence.
- New tables: `venue_aliases`, `venue_coordinate_history`, `geocode_cache`, `fetch_cache`, `source_runs`, `import_batches`, `import_rows`, `schedules`, `scheduler_state`.
- New event columns: `time_precision`, `coordinate_source`.

CLI additions: `venue seed|missing|set-coordinates`, `import-register`, `ingest <source>`,
`schedule ensure-defaults|list|enable|disable|interval|pause|resume`, `run [--loop]`, `watchdog`,
`compare`.

## 2. Migrated scraper inventory

| Source id | Origin | Pages | Trust | Live run 2026-11-13 | Fixture tests |
|---|---|---|---|---|---|
| `vega` | `Eventcph-main` (authoritative) `scraping.py` | `vega.dk/` listing cards; `/event/<slug>` detail fallback | 80 | succeeded: 4 requests, 20 events (19 new, 1 matched the register) | 3 |
| `parken` | legacy `parken.py` | `www.parkenstadion.dk/kalender` | 80 | succeeded: 2 requests, 8 events (6 new, 2 matched the register) | 2 |
| `teater-hund` | legacy `teater_hund.py` | `www.teaterhund.dk/` + `/forestilling/<slug>/` | 80 | succeeded: 5 requests, 3 events | 3 |
| `huset` | legacy `huset.py` | `huset.kk.dk/events` + `/events/<slug>` | 80 | succeeded: 12 requests, 10 events; re-run 0 requests, 10 unchanged | 2 |

The source registry is the only place that knows the concrete scrapers. Adding a source means
adding one module and one line in `sources/__init__.py`. A website never has its own scrapers.

## 3. Venue database

`data/venues_seed.json` contains 31 venues: every venue referenced in `eventregister.csv`, the
EventCPH calendar and the four sources, plus 45 aliases (halls such as Store/Lille VEGA, Ideal Bar,
Koncertsalen, Studie 2/3; "Parken"; "Teater Hund på Krudttønden").

**The coordinates are approximate** (developer-supplied, roughly street level), loaded with
`coordinate_status = unverified` and `confidence = 0.5`. They are adequate for radius matching but
must be verified (manually or with an approved geocoder) before any map feature uses them.

After the live run: 31 venues in the registry, all with coordinates; 0 venues missing coordinates.
1 event has no coordinates: CPH:DOX, whose register entry says the cinemas have not been announced.
It is kept in the database and reported, not distributed.

## 4. CSV import (`docs/reports/eventregister_import_report.md`)

- 77 rows. 77 created, 0 rejected, 0 duplicates within the register. File SHA-256 was identical
  before and after (the file was never written).
- Each row is stored in `import_rows` with raw data, outcome and issues. A re-import is idempotent
  (all rows `unchanged`).
- Issues:
  - 35 rows have no start time and are stored as all-day events, never a guessed time.
  - 10 rows are date ranges.
  - 7 rows have EventCPH status HOLD (preserved as `register_status`).
  - 1 row has an unspecific venue.
  - 1 event has no coordinates.
- Every venue in the register resolved to a seeded venue (no new unknown venues).

## 5. Geographic distribution test results

All cases from the Phase 2 brief are covered by automated tests (see §8):

| Case | Test |
|---|---|
| Matches multiple sites | `test_sites_distribution…test_event_discovered_once_stored_once_and_distributed_to_both_sites` |
| Matches one site / no site | `…test_radius_change_recalculates_coverage`, `…test_event_outside_every_area_is_not_distributed`, `test_import…test_normalization_venues_and_geography` (away games outside Copenhagen) |
| Missing coordinates | `…test_events_without_coordinates_are_reported`, `test_venues_geocoding…test_event_without_coordinates_is_kept` (later coordinates → distributed without re-ingesting) |
| Newly registered site | `…test_new_site_gets_existing_events_without_rescraping`, `test_import…` (Aarhus site picks up Randers without re-import) |
| Changed radius | `…test_radius_change_recalculates_coverage` |
| Moved site | `…test_moving_a_site_recalculates_coverage` |
| Disabled / re-enabled site | `…test_disabling_and_enabling_a_site` |
| Venue correction moves events | `test_venues_geocoding…test_manual_correction_propagates_to_inherited_events_only` |
| No duplicate events across sites | `…test_full_recalculation_is_idempotent`, identity tests |

Real data, eventcph.dk registered as Copenhagen centre with a 40 km radius:
- 107 of 115 events are linked.
- 4 events are outside every site: Superliga away games in Randers, Haderslev, Odense and Horsens.
- 1 event has no coordinates.
- 3 events are cancelled (cancelled events never gain new links).

## 6. Shadow comparison (`docs/reports/shadow_comparison.md`)

Inputs were EventCPH's published `kalender.html` (calendar) and `website-release.json` (AI-published
release). They contain 77 de-duplicated entries.

| | Count |
|---|---|
| Exact matches | 60 |
| Probable matches | 11 |
| Found only by EventCPH | 6 |
| Found only by Event Universe | 44 |
| Matches with discrepancies | 11 (all title wording) |

How to read this honestly:
- **Most matches are expected.** EventCPH's calendar is largely built from the same register that
  Event Universe imported. The matches prove import fidelity and identity matching, not independent
  discovery.
- **The live scrapers found 38 events that EventCPH does not publish**: 19 VEGA, 10 HUSET, 6 Parken
  and 3 Teater Hund. This is the first evidence that central ingestion can *extend* EventCPH's discovery.
- **Cross-source identity works:**
  - Parken's "Danmark-Norge" and "F.C. København-FC Midtjylland" merged with the register entries (level 3: title + date + venue).
  - VEGA's "Mikael Simpson – Ekstrakoncert" merged by official URL (level 2).
  - 0 uncertain duplicates.
- **Only in EventCPH (6):** five AI-researched events at venues without a scraper (Designmuseum
  Danmark, Glyptoteket, Det Kongelige Teater/Skuespilhuset). EventCPH's cloud research covers sources
  that Event Universe does not scrape yet.
- **Discrepancies** are naming only ("Superliga: …" prefixes, "i Store VEGA" suffixes). No date or
  venue conflicts between matched records.
- **Data quality findings:**
  - Parken lists "F.C. København-FC MIdtjylland" on **2 December** as well as 29 November (possible listing error, flagged, not merged).
  - VEGA listing cards carry no start times, so all 20 VEGA events are date-only.
  - Venue scrapers (trust 80) overwrite the register's (trust 70) more descriptive titles with terser ones.
  - Descriptions: 0%. Ticket URLs: 9%.

Opportunities:
1. Fetch VEGA detail pages for start times (needs ~20 more requests per run).
2. Decide on title policy, for example keep the editorial register title as the display title.
3. Add sources for museums and theatres (Designmuseum, Glyptoteket, Det Kongelige Teater).
4. Resolve the Parken date conflict through verification (Phase 3 agent).

## 7. Version control (Git not installed)

- **Install:** Git for Windows. Use `winget install --id Git.Git -e` or the per-user installer from
  git-scm.com. The machine blocked Node.js through group policy, so the installer may also need IT
  approval. Git Credential Manager is included and stores tokens in Windows Credential Manager, not
  in files.
- **Repository:** a new **private** GitHub repository `event-universe`, separate from `mr-juul/Eventcph`.
- **Structure:** the current layout: `src/event_universe/`, `tests/`, `data/`, `docs/`, `tools/`,
  `pyproject.toml`, and `.gitignore`, which already excludes `var/`, databases, `.env*` and caches.
- **Secrets:** none exist yet.
  - Enable GitHub secret scanning and push protection.
  - Future credentials go to environment variables or Windows Credential Manager, never the database or the repository.
  - Add a hygiene check like EventCPH's `check_repository_hygiene.py` to CI.
- **Branching:** trunk-based. `main` is protected. Use short-lived feature branches and pull requests
  with required CI: `python -m unittest discover -s tests -t .` on `windows-latest` and `ubuntu-latest`,
  Python 3.11. Never push or deploy without the owner's approval.

## 8. Test results

```
python -m unittest discover -s tests -t .
Ran 107 tests — OK
```

- 53 Phase 1 tests. One Phase 1 test was updated to expect the new migration list.
- 54 new tests:
  - sources/parsers/engine: 20
  - HTTP fetcher: 7
  - venues/geocoding: 9
  - CSV import: 6, including one against the real `eventregister.csv`, skipped automatically if absent
  - scheduler: 9
  - comparison: 3
- EventCPH baseline: see `EVENTCPH_TEST_BASELINE.md`. All 155 authoritative tests pass, with 1 flaky HTTP test.

## 9. Outstanding issues (honest list)

1. Venue coordinates are approximate and unverified. A geocoder needs owner approval (see `GEOCODING_PROVIDER_EVALUATION.md`).
2. 110 downstream jobs (`event_site_linked`, `event_updated`) are queued with no consumer. The editorial engine (Phase 4) will consume them. They are idempotent and harmless meanwhile.
3. The scheduler is not yet registered as a Windows scheduled task. Run it manually with `event-universe run` (single tick) or `event-universe run --loop`. Registration is an operational change and needs approval.
4. Title policy between sources is not decided (see §6).
5. Scrapers depend on page markup. Changes on venue websites will show up as `partial`/`failed` runs and in the watchdog's `failing_sources`, not as silent data loss.
6. The VS Code terminal intermittently dropped output from long-running commands. Results were verified via the database instead.
7. The admin JavaScript tests of EventCPH cannot be run locally (no Node.js).

## 10. Next sprint proposal (Phase 3, agent engine)

1. Provider interface with `NoAIProvider` and `CopilotActionsProvider`, reusing EventCPH's Worker → GitHub Actions → Copilot CLI path (credit cap, denied tools).
2. Event Verification agent:
   - Resolve `duplicate_candidates`, date conflicts (e.g. the Parken case) and disputed cancellations.
   - Reuse the legacy `webresearch.py` reader as a research tool.
3. Approved geocoder implementation (Danish official address data first).
4. Consumers for `event_site_*` jobs, or explicit retention rules for them until Phase 4.
