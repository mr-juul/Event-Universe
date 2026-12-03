# Event Universe — Target Architecture

Date: 2026-11-13. Status: Phase 0 deliverable, accepted for Phase 1; updated after Phase 3 (agent engine and
editorial intelligence implemented, see `EVENT_UNIVERSE_AGENT_ARCHITECTURE.md`) and Phase 4 (local Control Center,
see `EVENT_UNIVERSE_CONTROL_CENTER_ARCHITECTURE.md`).

## 1. Shape of the system

A **modular monolith** in Python (`event_universe` package), standard library
only unless an ADR justifies a dependency. One SQLite database is the canonical
store. Websites stay static and are published through adapters; the existing
EventCPH cloud pipeline is reused as the first publishing/AI execution backend,
not replaced.

```
                         EVENT UNIVERSE (Python modular monolith)
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ control plane: config · site registry · scheduler/job queue · audit      │
 ├───────────────┬─────────────────┬──────────────────┬─────────────────────┤
 │ event engine  │ agent engine    │ editorial engine │ design engine       │
 │ ingest        │ agent registry  │ content model    │ tokens/components   │
 │ identity      │ prompt versions │ pipeline stages  │ versioned releases  │
 │ geo distrib.  │ provider layer  │ calendar         │                     │
 ├───────────────┴─────────────────┴──────────────────┴─────────────────────┤
 │ distribution: external action gate (shadow mode) → adapters              │
 │   website adapters (GitHub/Pages release, Workers)  social adapters (FB) │
 ├──────────────────────────────────────────────────────────────────────────┤
 │ analytics: facts only from measured sources                              │
 └──────────────────────────────────────────────────────────────────────────┘
        │ SQLite (WAL) var/event_universe.sqlite3, schema portable to D1
```

## 2. Module boundaries

| Module | Owns | Public interface (Python) | Phase |
|---|---|---|---|
| `config` | environment-based settings, shadow mode flag | `Settings.from_env()` | 1 |
| `db` | connections, migrations, transactions | `connect()`, `migrate()` | 1 |
| `sites` | site registry | `SiteRegistry.add/update/set_active/get/list` | 1 |
| `geo` | coordinate validation, distance | `haversine_km()`, `validate_coordinates()` | 1 |
| `events` | canonical events, venues, sources, identity, lifecycle | `EventStore.ingest(SourceEvent)`, `EventStore.transition()` | 1 |
| `distribution` | event↔site relationships | `Distributor.for_event/for_site/for_all` | 1 |
| `jobs` | durable queue, leases, idempotency, retries | `JobQueue.enqueue/claim/complete/fail/recover` | 1 |
| `gate` | shadow mode, external action outbox | `ExternalActionGate.submit()` | 1 |
| `audit` | append-only audit log | `record()` | 1 |
| `sources.*` | source interface, allowlisted polite fetcher, scrapers (VEGA, Parken, Teater Hund, HUSET) | `EventSource.discover(fetcher)`, `HttpFetcher` | 2 ✔ |
| `ingestion` | discover → validate → identity → store → distribute, run history | `IngestionEngine.run(source, fetcher)` | 2 ✔ |
| `venues` | venue registry, aliases, coordinate corrections and propagation | `VenueRegistry` | 2 ✔ |
| `geocoding` | provider-independent geocoding, cache, storage-rights rules | `GeocodingService`, `GeocodingProvider` | 2 ✔ (disabled) |
| `importers.eventregister` | read-only EventCPH register import | `EventRegisterImporter.run(path)` | 2 ✔ |
| `scheduler`, `runtime` | persistent schedules, worker, watchdog, wiring | `Scheduler.tick()`, `Worker`, `run_loop` | 2 ✔ |
| `comparison` | shadow comparison with EventCPH (read-only) | `compare()`, `render_report()` | 2 ✔ |
| `agents.registry` | versioned agent definitions (catalog), enable/disable, rollback, performance | `AgentRegistry.sync/get/list/activate` | 3 ✔ |
| `agents.orchestrator` | workflows, tasks, dependencies, leases, retries, limits, follow-ups | `Orchestrator.start_workflow/run/cycle` | 3 ✔ |
| `agents.tools` | tool registry, permission enforcement, call log | `ToolBox(name, **args)` | 3 ✔ |
| `agents.providers` | AI provider abstraction, approval, usage, health | `ProviderManager.call()`, `NoAIProvider`, `CopilotCliProvider`, `CopilotActionsProvider` | 3 ✔ (no provider active) |
| `agents.research`, `agents.knowledge` | research with provenance and reuse; structured knowledge | `ResearchService`, `KnowledgeStore` | 3 ✔ |
| `agents.editorial` | opportunities, content items and revisions, checks, SEO/GEO | `ContentStore`, `score_event`, `editorial_checks` | 3 ✔ (drafts only) |
| `editorial` (publishing side) | destinations, calendar, one article → many sites | `Pipeline` | 4–5 |
| `images` | image references, rights, renditions | `ImageRegistry` | 5 |
| `design` | tokens, templates, releases, rollback | `DesignRelease` | 5 |
| `publishing.*` | website destinations | `WebsiteAdapter.publish(release)` | 5 |
| `social.*` | social destinations | `SocialAdapter.schedule(post)` | 6 |
| `admin` | control panel | HTTP on localhost / cloud admin | 7 |
| `web` | local Control Center: auth, sessions, CSRF, read models, commands via domain services, UI | `create_app(settings)`, `ControlCenter`, `web serve` | 4 ✔ (loopback only) |
| `venue_quality`, `ticket_links`, `media_rights`, `draft_assessment`, `review_workflow`, `quality_engine` | operational quality: venue statuses and proposals, ticket verification, rights rules, draft assessment, queue priority/notes/reopen, persistent findings | `VenueQuality`, `TicketLinks`, `MediaRights`, `assess()`, `ReviewWorkflow`, `QualityEngine.scan()` | 5 ✔ |
| `analytics` | measured performance | `MetricsStore` | 7+ |

Rules: modules communicate through these interfaces and the database tables
they own; no module writes another module's tables. Scraped and AI-generated
text is data, never instructions.

## 3. Data model (canonical)

Implemented in Phase 1 (`migrations/0001_foundation.sql`):

- `sites` — `site_id`, `domain` (unique), `latitude`, `longitude`,
  `radius_km`, `active`, system metadata (`version`, timestamps).
- `site_changes` — history of every site edit.
- `venues`, `organizers` — reusable entities with normalized names; venues
  carry coordinates.
- `event_sources` — registry of sources with a `trust_rank`.
- `events` — stable `event_id` (UUID), titles (canonical/original/normalized),
  descriptions, category, venue/organizer references plus denormalized names,
  address, coordinates, start/end with offset, `start_date`, timezone, URLs,
  price, `event_status`, `verification_status`, `confidence`,
  `primary_source_id`, `content_hash`, `version`.
- `event_source_records` — provenance: one row per (source, external id), with
  payload hash and raw payload.
- `event_changes` — field-level change history.
- `duplicate_candidates` — uncertain matches awaiting review; never merged
  automatically.
- `event_site_links` — dynamic event↔site relationship with distance, active
  flag and history timestamps.
- `jobs` — durable queue with idempotency key, priority, leases, attempts.
- `external_actions` — every intended external action (shadow recorded or
  executed).
- `audit_log` — append-only operational audit.

Later phases add: `event_images`, `content_items`, `content_relations`,
`content_destinations`, `social_posts`, `agents`, `agent_prompt_versions`,
`agent_runs`, `provider_usage`, `design_releases`, `metrics_*`.

Added in Phase 2 (`migrations/0002_ingestion.sql`):
- Venue columns: postal code, country, website, record source, verification and coordinate status/source/confidence.
- `venue_aliases` and `venue_coordinate_history`.
- Event columns: `time_precision` (date or datetime) and `coordinate_source` (source or inherited from the venue).
- `geocode_cache` and `fetch_cache` (conditional requests).
- `source_runs` (execution history, one running run per source).
- `import_batches` and `import_rows` (every CSV row with raw data, outcome and issues).
- `schedules` and `scheduler_state` (pause flag, heartbeat).

Added in Phase 3 (`migrations/0004_agents.sql`): `agent_definitions`, `agents`, `agent_settings`, `workflows`,
`agent_tasks`, `task_dependencies`, `agent_runs`, `tool_calls`, `provider_calls`, `provider_health`, `research`,
`research_sources`, `knowledge`, `opportunities`, `content_items`, `content_revisions`, `content_reviews`,
`image_candidates`, and `review_items.proposed_by`.

Added in Phase 4 (`migrations/0005_control_center.sql`): `web_users`, `web_sessions`, `login_attempts`,
`image_rights` (human rights decisions), `review_decisions` (defer/dismiss of unified review items) and read-path
indexes.

Added in Phase 5 (`migrations/0006_operational_quality.sql`): `venue_coordinate_proposals`, `ticket_links`,
`ticket_link_checks`, rights evidence columns and `image_rights_history`, `review_notes`, `review_assignments`,
`review_decision_history`, `quality_runs`, `quality_findings`. Lifecycles and provenance are documented in
`docs/PHASE5_IMPLEMENTATION_PLAN.md` and `EVENT_UNIVERSE_DATA_QUALITY.md`.

### Ingestion flow (Phase 2)

```
schedule (persistent) ──tick──► job ingest_source{source_id} ──worker──► IngestionEngine
   EventSource.discover(HttpFetcher)        fetching: allowlist, robots.txt, throttle, cache, 304
      → parsing (pure functions, fixtures)  → SourceEvent (untrusted, validated in EventStore)
   EventStore.ingest                        normalization, venue resolution, identity levels 1–5,
                                            provenance, change history, lifecycle
   Distributor.for_event                    geography only; no scraping, no site knowledge in sources
```

## 4. Event identity

Matching order on ingest (first hit wins):

1. Same `(source_id, external_id)`.
2. Same normalized official URL and same local start date.
3. Same normalized title, same start date, same venue (id or normalized name).
4. Same normalized title, same start date, coordinates within 0.5 km.
5. Fuzzy: same start date and title similarity ≥ 0.85 within the same city or
   2 km → **new event** in `pending_verification` plus a
   `duplicate_candidates` row. AI-assisted verification (Phase 3) resolves it.

Field updates on a matched event: missing fields are filled from any source;
existing values change only when the incoming source's `trust_rank` is equal or
better than the event's primary source. Every change is written to
`event_changes`.

## 5. Lifecycle

```
discovered → pending_verification → verified → enriched → editorially_selected → published
     any non-terminal state → cancelled | completed → archived
```

`updated` is not a state; it is a change record. `published` describes the
event's editorial status; per-site publication lives in content destinations.
Cancelling an event enqueues one `propagate_event_change` job per active site
link (idempotent).

## 6. Geographic distribution

Haversine distance (mean Earth radius 6371.0088 km) between event coordinates
and every active site; `distance ≤ radius_km` creates/reactivates a link,
otherwise an existing link is deactivated (kept for history). Triggers:

- event created or its coordinates changed → `for_event`
- site added, moved, radius changed, activated → `for_site`
- site deactivated → all its links deactivated
- maintenance → `for_all`

Events without coordinates are not distributed. They keep `latitude IS NULL`, are reported by
`status` and the comparison report, and are linked automatically once their venue gets coordinates.
Discovery and distribution never call each other directly.

## 7. AI execution

Implemented in Phase 3 (ADR-0023..0027). Providers are independent of agents: `NoAIProvider` (deterministic
mode, default), `MockProvider` (tests only), `CopilotCliProvider` (local CLI with EventCPH's restrictions) and
`CopilotActionsProvider` (own repository workflow, pull model). `ProviderManager` enforces owner approval,
health, rate and budget limits (per workflow and per day), records every call with usage, reuses completed
calls and never retries a model call automatically. Without an approved provider, AI-optional agents run their
deterministic logic and configured-but-unavailable providers make tasks wait. EventCPH's runtime is not reused
directly (it is bound to the EventCPH repository); see `EVENT_UNIVERSE_PROVIDER_ASSESSMENT.md`.

## 8. Shadow mode

`EVENT_UNIVERSE_SHADOW_MODE` defaults to on. In shadow mode every adapter call
goes through `ExternalActionGate`, which records the intended action in
`external_actions` and returns without network access. Live execution requires
shadow mode off **and** a registered adapter for that destination type.

## 9. Runtime and hosting

- Windows operations machine: Python process run by Task Scheduler
  (`event-universe run` every few minutes, or one long-lived `event-universe run --loop`).
  It claims jobs with leases, so restarts and crashes are safe. The same run executes `agent_cycle`
  jobs (schedule `agents:cycle`, 30 min), so the agent organization has no separate process or scheduler.
  Scope: events only (ADR-0012).
- Cloud: EventCPH Worker/D1/Actions keep running EventCPH until Phase 8.
- The schema avoids SQLite features D1 lacks, so moving the central store to D1
  later is a data migration, not a redesign (ADR-0002).

## 10. Security baseline

Secrets only in environment/OS credential store or Cloudflare secrets; never in
the database in clear text or in Git. All input validated at module boundaries.
Agents receive no credentials and no tools beyond their allowlist. Audit log for
every state-changing operation.

Control Center (Phase 4): loopback-only server, CLI-created users with PBKDF2 hashes, hashed server-side sessions,
per-session CSRF tokens plus Origin checks, role per route, strict CSP, every UI command audited with the acting
user. See `EVENT_UNIVERSE_SECURITY_MODEL.md`.

Editorial governance (Phase 6): the Editor-in-Chief's mandatory checks approve automatically; people handle only
held drafts (`EVENT_UNIVERSE_EDITORIAL_GOVERNANCE.md`). Central editorial status, per-site distribution eligibility
(`eligibility.py`, `EVENT_UNIVERSE_DISTRIBUTION_ELIGIBILITY.md`) and publication (not implemented) are separate.
Destination sites raise exceptions that block only themselves (`site_exceptions.py`,
`EVENT_UNIVERSE_SITE_EXCEPTIONS.md`). Providers are profiles routed per agent role, all inactive
(`agents/provider_registry.py`, `EVENT_UNIVERSE_PROVIDER_ARCHITECTURE.md`).

Phase 7.1: the OpenAI Responses API is integrated as profile `openai` behind a persistent, down-only AI budget
(`ai_budget.py`, `ai_requests`). Connectivity only: no agent role may route to it and the scheduler never calls
it (`EVENT_UNIVERSE_OPENAI_INTEGRATION.md`).
