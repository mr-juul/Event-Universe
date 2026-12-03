# Event Universe — Migration Plan

Date: 2026-11-13. Principle: incremental, reversible, EventCPH stays live.

## Guardrails for every phase

- No file in `Eventcph` or `Eventcphlocal` is modified before
  Phase 8 without explicit owner approval. FirstServed and Motels.dk are out of scope.
- No external publication during development; shadow mode is the default.
- No push or deploy without explicit authorization.
- Each sprint ends with: implemented items, files, DB changes, tests run,
  results, open issues, risks, next sprint.

## Phase 0 — Discovery (done)

Deliverables: `EVENT_UNIVERSE_ARCHITECTURE_AUDIT.md`,
`EVENT_UNIVERSE_TARGET_ARCHITECTURE.md`, this plan, `docs/adr/`.

## Phase 1 — Central foundation (Sprint 1, smallest safe sprint)

Why this is the smallest safe sprint: it creates a new, isolated package and
database. It touches no production system, needs no credentials, no network and
no AI, and directly proves the core promise (domain + location + radius).

Scope:
1. Package skeleton, environment config, shadow mode default on.
2. SQLite migrations runner with checksums; `0001_foundation.sql`.
3. Site registry (add, update, enable/disable, history).
4. Canonical events with venues, sources, provenance, change log, lifecycle.
5. Identity matching levels 1–4 and duplicate candidates (level 5 heuristic).
6. Geographic distribution engine.
7. Durable job queue with leases and idempotency.
8. External action gate (shadow mode).
9. CLI: `init`, `site add|list|update|enable|disable`, `distribute`, `status`.
10. Tests for master-prompt scenarios 1–8, 10 (idempotent enqueue), 11, 13, 14.

Exit criteria: all tests pass on Python 3.11.

## Phase 2 — Event universe (done 2026-11-13, see `docs/PHASE2_REPORT.md`)

Delivered:
- Scrapers migrated behind a common interface: VEGA (from the authoritative `Eventcph-main`), plus
  Parken, Teater Hund and HUSET (from the legacy archive, after inspection).
- Read-only import of `redaktion/eventregister.csv`: 77 rows, no losses.
- Venue registry with 31 seeded venues (approximate, unverified coordinates) and aliases.
- Geocoding interface, disabled by default.
- Persistent scheduler with watchdog.
- Live shadow run plus comparison with EventCPH's calendar.

Carried forward (resolved in Phase 2.1, see below):
- Verify venue coordinates (needs a geocoder decision).
- Register the scheduler as a Windows scheduled task (needs approval).
- Decide the title policy (ADR-0017).

## Phase 2.1 — Local operations, geocoding, data quality (done 2026-11-13, see `docs/PHASE2_1_REPORT.md`)

Delivered, local only (no Git, no repository, no deployment):
- Operational DB `var/event_universe.sqlite3`: 1 site, 31 venues, 77 register events and 4 scraper
  sources on 24 h schedules. Shadow mode is on.
- Free official Danish address geocoder (DAR / Adressevælger). 22 of 31 venues now have official
  address points. All 31 remain unverified until a person checks them.
- Windows scheduled task `EventUniverse-Scheduler`: every 15 min and at logon, single instance, logged,
  with run history and alerts.
- Title precedence (ADR-0017 accepted), review queue, per-field source precedence.
- Notification backlog monitoring and alerting; no jobs deleted.
- Data quality report: `python -m event_universe quality --report …`.

Carried forward to Phase 3:
- Human verification of venue coordinates (start with the four that moved >300 m) and manual
  coordinates for the 9 unresolved venues.
- Resolve review item 1 and the 2 date conflicts at Parken.
- Event Verification agent works from `review_items`, `duplicate_candidates` and the quality checks.

## Future deployment requirements (documented only, not implemented)

These must be met before any part of Event Universe leaves the local PC (owner approval needed for
each):
1. **Source control**: install Git, create a private repository, and commit `src/`, `tests/`,
   `tools/`, `docs/` and `data/`. `var/` (DBs, logs, locks) is never committed (`.gitignore`).
2. **Secrets**: geocoder keys (`EVENT_UNIVERSE_*_KEY`) and future publishing tokens come from
   environment or secret storage, never from files in the repository.
3. **Database**: choose the long-term host (Windows PC or D1, owner decision 5). Schema migrations are
   already D1-portable SQL, but the DB itself must be backed up before migrating (`sqlite3 .backup`).
4. **Supervisor**: on a server, replace the Windows task with an equivalent supervisor (systemd timer,
   cron or Cloudflare Cron Trigger). It must keep the same guarantees: single instance, `run` every
   15 min, and `operation_runs` logging.
5. **Shadow mode** stays on until Phase 8. Live execution requires both
   `EVENT_UNIVERSE_SHADOW_MODE=0` and a registered adapter (ADR-0009).
6. **Attribution**: show the DAR CC BY 4.0 credit (and OSM/Geoapify/OpenCage credits if those
   providers are approved) wherever coordinates are published.
7. **Monitoring**: an alert delivery channel (e-mail or control panel) before running unattended away
   from the owner's PC.
8. **Tests**: the full suite (`python -m unittest discover -s tests -t .`) must pass in CI before any deploy.

## Phase 3 — Agent engine and editorial intelligence (done 2026-11-13, see `docs/PHASE3_REPORT.md`)

Delivered (local only, shadow mode, no AI provider active):
- Central orchestrator with persistent tasks, dependencies, leases, retries, waits, approvals and follow-ups.
- Versioned catalog of 10 agents; tool registry with role permissions and a full call log.
- Provider abstraction: deterministic default, mock for tests, Copilot CLI and Copilot Actions adapters
  (unavailable until installed/approved), usage and budget limits, idempotent calls.
- Research store with provenance and reuse; safe public web reader; verification and enrichment proposals via
  the review queue; structured knowledge.
- Explainable opportunity scoring with clustering; content model; deterministic drafting; SEO, GEO, image
  research with rights evidence; Editor-in-Chief mandatory checks, bounded revisions, unresolved queue.
- `agent_cycle` in the existing scheduler; notification backlog now consumed; CLI observability.
- Real local run on the operational database (see the Phase 3 report).

Carried forward:
- Owner decision on an AI provider (see `EVENT_UNIVERSE_PROVIDER_ASSESSMENT.md`) to replace deterministic
  briefs with original journalism.
- Human handling of the unresolved and review queues.

## Phase 4 — Central Control Center (done 2026-11-13, see `docs/PHASE4_REPORT.md`)

Delivered (local only, loopback, Shadow Mode, no AI provider, no publishing):
- Local web Control Center (`python -m event_universe web serve`, http://127.0.0.1:8765/) on the standard library
  (ADR-0031): dashboard, event intelligence, agent operations, editorial studio, unified review queue, media
  rights, scheduler, health, logs, backups, sites and settings.
- Authentication, sessions, CSRF, Origin checks, throttling, roles and audit (ADR-0032,
  `EVENT_UNIVERSE_SECURITY_MODEL.md`); users via `web user add`.
- All changes through domain services (ADR-0033); human image rights and review decisions (ADR-0034); human
  draft decisions that never publish (ADR-0035); catalog sync respects owner versions (ADR-0036).
- Migration `0005_control_center` applied to the operational database (backup `var/backup_before_phase4.sqlite3`).

This also delivers most of the original "Phase 7 — Control panel" for the local machine.

Carried forward:
- Owner creates a personal admin account (`web user add <name> --role admin`).
- Work through the review queue (ticket URLs, DAR venue coordinates, held drafts, image rights).
- Publishing design (one article → many destinations, ADR-0011) and an AI provider decision.

## Phase 5 — Operational readiness and data quality (done 2026-11-13, see `docs/PHASE5_REPORT.md`)

Delivered (local only, Shadow Mode, no AI, no publishing, no social):
- Venue verification workspace, five coordinate statuses, correction proposals, geographic quality report
  (ADR-0037).
- Ticket-link verification with safe user-triggered checks and evidence (ADR-0038).
- Deterministic ten-dimension draft assessment and controlled reopen (ADR-0039).
- Rights rules in the domain with full evidence and history (ADR-0040).
- Review queue with explainable priority, filters, notes, assignment, history, reopen and health (ADR-0041).
- Persistent deterministic quality findings with lifecycle (ADR-0042); dashboard readiness indicators.
- Migration `0006_operational_quality` (backup `var/backup_before_phase5.sqlite3`).

Carried forward: the owner's verification work itself (venues, ticket links, rights, held drafts), publishing
design, AI provider decision.

## Phase 3 (original plan) — Agent engine

- De-brand and consolidate EventCPH's 14 agent files into one registry with versions;
  site context is injected as data (domain, area), not as separate agents.
- Provider layer: `NoAIProvider`, `CopilotActionsProvider` reusing
  `admin/runtime/copilot-cli.mjs` arguments (credit cap, denied tools).
- Usage ledger, timeouts, retries, per-agent limits.
- First agent work: Event Verification (duplicate candidates, date conflicts, disputed
  cancellations), reusing the legacy `webresearch.py` page reader.
- Approved geocoder provider: done in Phase 2.1 (DAR, free). A name-based fallback is only needed if
  manual correction becomes too costly.

## Phase 4 (original plan) — Editorial engine

Largely delivered in Phase 3 (content model, pipeline stages, scoring). Remaining:
- Editorial calendar and one article → many destinations (ADR-0011).
- AI-backed writing once a provider is approved.
- Port the policy-first evaluator (`eligibility.py`, `default_editorial_policy.json`) if still relevant; it was not
  found in `Eventcph-main` (policy lives in agent instructions there).

## Phase 5 — Design, images, publishing

- Extract shared tokens/components from EventCPH's `styles.css`; versioned releases.
- Image registry with rights status (port `image_assets` rules).
- Website adapter that produces the same release manifest as EventCPH's
  `cloud_release.py`, so EventCPH can consume it unchanged.

## Phase 6 — Social

- Port Facebook adapter semantics (generation-2 planner, daily limits, slots).
- Destinations per account; shadow first.

## Phase 7 — Control panel

- Local admin over the central DB: delivered in Phase 4 (Control Center).
- Remaining: social and publishing sections once those engines exist; remote/cloud admin only after a separate
  security design (TLS, production server, MFA).

## Phase 8 — Live migration

1. EventCPH: Event Universe supplies events to EventCPH's existing pipeline
   (adapter writes the inputs EventCPH already accepts). Compare for two weeks.
2. Switch EventCPH editorial source to Event Universe behind a flag.
3. Add further event sites only after EventCPH is validated.

## Phase 9 — Optimization

Performance, costs, analytics-driven prioritization.

## Owner decisions

Resolved in Phase 2:
- Scope is events only. FirstServed and Motels.dk are out of scope (ADR-0012).
- `Eventcph-main` is authoritative and `Documents/Eventcph` is a legacy archive (ADR-0013).
- Git is not a blocker. Development continues locally; the setup is documented in
  `docs/PHASE2_REPORT.md` §7.

Resolved in Phase 2.1:
- Local-first: local development is the source of truth; no Git, repository or deployment (ADR-0018).
- Geocoding: Danish address register (free) is active; no paid provider (ADR-0019).
- The scheduler is registered as a Windows scheduled task for the current user (ADR-0020).
- Title policy accepted (ADR-0017).

Open:
1. Install Git for Windows and create the private GitHub repository `event-universe` (deferred by
   owner; see future deployment requirements). Also required for the `copilot-actions` provider.
2. Choose and approve an AI provider (`copilot-cli` locally, or `copilot-actions` in an own repository),
   including a budget (`limits set max_estimated_cost_per_day ...`). Until then drafts are deterministic briefs.
2. Approve a name-based geocoding fallback (OpenCage paid plan, or Geoapify once its storage terms are
   confirmed). Not needed at current volume.
3. Whether the scheduled task must also run while logged out (needs a stored password or S4U).
4. Long-term host of the central DB: Windows PC (current plan) or D1.
5. Remove the stray `Eventcph\%SystemDrive%` folder.

## Phase 6 (done): autonomous editorial engine and site governance

Migration `0007_editorial_governance` (backup `var/backup_before_phase6.sqlite3`): decision log with backfill,
site exceptions with history, site members, site service tokens, provider profiles and routes. Automatic approval
remains the Editor-in-Chief's existing rule set plus stricter-only uncertainty gates. No AI provider is active and
nothing is distributed or published. Next steps that need an owner decision:

1. Site memberships and service tokens for real destination sites (`web site member-add`, `web site token-issue`).
2. Activating a provider profile for a role (approval, budget, credentials outside the DB).
3. A distribution/publishing phase that consumes eligibility; until then eligibility is informational.

## Phase 7.0 (done): provider evaluation and readiness

Migration `0008_phase7_readiness` (backup `var/backup_before_phase7.sqlite3`): decision provenance and
`site_api_requests`. Legacy holds reconstructed from evidence; per-fact verification gates; API rate limits;
three-site governance tests. Provider evaluation in `docs/PHASE7_PROVIDER_EVALUATION.md`. **Phase 7.1+ (AI
integration, pilot, scheduling) waits for the owner's approval of a provider and cost model.**
