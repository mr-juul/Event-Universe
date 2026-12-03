# EventCPH legacy module inventory

Date: 2026-11-13. Source: `Documents/Eventcph/automation/src/eventcph_nightly` (legacy archive),
compared with the authoritative `Eventcphlocal/Eventcph-main`. Both folders were only read.

The archive has **19 Python modules that are absent from `main`**, plus a generalised `scraping.py`
(multi-host allowlist, `_run_source_shadow_batch`) that the three legacy scrapers depend on.
"Works" refers to the legacy test baseline (see `EVENTCPH_TEST_BASELINE.md`): 342 of 345 tests pass.

Decision key: **Migrate** (ported into Event Universe in Phase 2) · **Replace** (the function is
needed, but Event Universe has or will get its own design) · **Retire** (do not migrate) ·
**Later** (reconsider in the phase named).

## Event sources (priority)

| Module | Purpose | Dependencies | Works | In `main`? | Tests | Decision |
|---|---|---|---|---|---|---|
| `parken.py` (124 lines) | Parken Stadion calendar cards (`/kalender`) | stdlib; legacy `scraping.VegaScraper` | yes (`test_sprint_six`, `test_teater_hund`) | no | fixture `parken_listing.html` | **Migrated** → `event_universe/sources/parken.py` |
| `teater_hund.py` (269) | Teater Hund performances, period plus explicit play schedule | stdlib; legacy scraping | yes, 15/15 | no | 4 fixtures | **Migrated** → `sources/teater_hund.py` |
| `huset.py` (263) | HUSET (huset.kk.dk) events: listing plus detail pages, visible text only | stdlib; legacy scraping | yes, 9/9 | no | 2 fixtures | **Migrated** → `sources/huset.py` |
| `scraping.py` (legacy variant) | Shared fetcher: allowlist, robots.txt, 2 s throttle, 2 MiB cap, 6 h cache, leases | stdlib, sqlite | yes | `main` has a VEGA-only variant | `test_scraping` | **Replaced** by `sources/http.py` and `sources/base.py` (same safety rules, plus conditional GET and a per-source request budget) |
| `webresearch.py` (486) | GDELT news search and a hardened public-page reader (SSRF-safe IP checks, robots.txt) for AI research | stdlib | yes, 8/8 (protocol doubles) | no | `test_webresearch` | **Later (Phase 3)**: worth reusing as the research tool for the Event Discovery/Verification agents. It is not a source scraper. |

VEGA (`scraping.py` in `main`) was also migrated, from the **authoritative** version: `sources/vega.py`.

## Editorial and evaluation

| Module | Purpose | Works | Decision |
|---|---|---|---|
| `eligibility.py` (91) | Event eligibility: timezone-aware start, verified within 96 h, not cancelled/expired; calendar review contract | yes | **Later (Phase 4)**: port the rules into the central editorial gate |
| `content_review.py` (66) | Article review contract over agent output | yes | **Later (Phase 4)** |
| `autonomous_editorial.py` (298) | Local editorial tick: dispatches mocked agent tasks, schedules distribution | yes (mock) | **Retire**: production editorial runs in the cloud (Worker → Actions → Copilot). Ideas are covered by the Phase 3/4 design. |

## Local Copilot runtime (Sprint 4–9)

| Module | Purpose | Decision |
|---|---|---|
| `copilot_adapter.py`, `copilot_auth.py`, `copilot_boundary.py`, `copilot_runtime.py` | Local Copilot SDK adapter, authentication, result boundary, runtime | **Retire as runtime.** The approved unattended mechanism is Cloudflare Worker → GitHub Actions → Copilot CLI. `copilot_boundary.validate_provider_result` (provider-neutral output validation) is a good reference for the Phase 3 provider interface. |
| `sdk_host.py`, `runtime_worker.py`, `worker_readiness.py` | Controller/worker file handoff, NTFS ACL worker isolation, readiness evidence | **Retire**: only needed for a local SDK, which blocked on cold-boot authentication. |
| `runtime_preview.py`, `durable_runtime.py` | Deterministic mock transports; durable task runtime with process identity | **Retire**: Event Universe has its own job queue with leases (ADR-0008). The mock transports are a useful pattern for Phase 3 tests. |

## Publishing, setup, operations

| Module | Purpose | Decision |
|---|---|---|
| `local_publishing.py` (302) | Local review pages, release validation, rollback (shadow) | **Retire**. Production publishing is EventCPH's GitHub release publisher; Event Universe's adapter comes in Phase 5. |
| `integrations.py` (564) | Private installation settings, Windows DPAPI-style byte protection (`ctypes`), read-only provider checks | **Later (Phase 3/7)**: the Windows secret-protection approach is relevant to credential storage on the ops PC. Review before reuse. |
| `setup_page.py` (273) | First-time setup page for the local dashboard | **Retire**. The Phase 7 control panel replaces it. |

## Scripts (legacy only)

`install_sprint9.py`, `login_sprint9_copilot.py`, `check_sprint9_copilot_auth.py`,
`check_app_copilot_auth.py`, `install_eventcph_app.py`, `deployment_package.py` and the `.cmd`
wrappers are installers for the Sprint 9 local Copilot runtime: **Retire**.

## Behaviour differences introduced by the migration

- Scrapers now emit `SourceEvent` objects (canonical model) instead of EventCPH observation dicts. Site/geography fields (`geography: "Copenhagen"`) were removed. Geography comes from venue coordinates.
- Times are stored with an explicit UTC offset. Pages without a time become date-only events (`time_precision = 'date'`), never a guessed time.
- HUSET and Teater Hund pages without a parseable date are **rejected with an issue**. The legacy version emitted them with an empty start.
- The HUSET parser no longer gets stuck when a hidden *void* element (e.g. `<img hidden>`) starts an ignored region.
- Fetching is incremental: fresh cache (6 h) costs no request; stale pages are revalidated with `If-None-Match` / `If-Modified-Since`.
