# Architecture Decision Records — initial list

Format: context → decision → consequences. Status: Accepted (A), Proposed (P,
needs owner input).

## ADR-0001 Modular monolith in Python, standard library first (A)
Context: EventCPH automation is stdlib-only Python and runs on Windows; the
master prompt forbids unnecessary infrastructure.
Decision: one package `event_universe` with module boundaries (see target
architecture). No third-party runtime dependencies in Phase 1; tests use
`unittest`.
Consequences: trivial installation; some features (fuzzy matching) use
`difflib` rather than specialised libraries.

## ADR-0002 SQLite as the central operational database, D1-portable schema (A)
Context: expected scale is dozens to hundreds of sites, tens of thousands of
events, a single writer process. EventCPH production already uses D1 (SQLite).
Decision: SQLite in WAL mode on the operations machine. Schema uses only
features available in D1 (no extensions, no `PRAGMA` in migrations, JSON stored
as text with `json_valid` checks). Re-evaluate if concurrent writers or
multi-machine operation become necessary.
Consequences: no new infrastructure; daily backups required; a later move to D1
is a data migration.

## ADR-0003 Site record is domain + center + radius + active (A)
Context: the master prompt requires no per-site behaviour configuration.
Legal identity (privacy owner, contact), brand assets and monetization IDs do
differ per domain.
Decision: `sites` holds only `domain`, `latitude`, `longitude`, `radius_km`,
`active` plus system metadata. Publishing credentials, legal identity and
monetization IDs are destination metadata stored with the publishing adapter
(Phase 5), keyed by domain. Display name and logo are derived from the domain
via the design system's asset convention.
Consequences: adding a site never changes behaviour; legally required
per-domain data still has a defined home.

## ADR-0004 Event identity: stable UUID, layered matching, no uncertain merges (A)
Decision: `event_id` is a UUID independent of source and site. Matching levels
1–4 are deterministic. Level 5 (fuzzy) never merges; it creates a separate event
in `pending_verification` and a `duplicate_candidates` row.
Consequences: occasional duplicates wait for review instead of silent wrong
merges.

## ADR-0005 Geocoding: venue coordinates first, provider behind an interface (A, Phase 2)
Context: no coordinates existed; external geocoders differ in cost, rate limits and storage rights;
DAWA closed on 2026-10-01.
Decision: coordinates live on venues and are inherited by events. Sources, the curated seed and
manual correction supply them. A provider-independent `GeocodingProvider` interface exists with a
disabled default. Results are cached and copied into the venue registry only when the provider's
licence allows permanent storage. Events without coordinates are kept and reported, never
distributed. Activating any external geocoder requires owner approval
(see `GEOCODING_PROVIDER_EVALUATION.md`; preferred: Danish official address data, CC BY 4.0).
Phase 2.1: the Danish address register is now the active free provider (ADR-0019).

## ADR-0006 Hosting split: central brain local, publishing in the cloud (A)
Context: the master prompt wants operation on the Windows machine; EventCPH
production deliberately runs in the cloud.
Decision: the central DB, scheduler and job queue run on the operations
machine. Publishing targets remain Cloudflare (Pages/Workers). EventCPH's cloud
pipeline stays authoritative for eventcph.dk until Phase 8.
Consequences: a PC outage delays new content but does not take any website down.

## ADR-0007 Provider abstraction; Copilot CLI in GitHub Actions as first AI backend (A)
Context: an authorized unattended Copilot runtime already runs in production via
GitHub Actions; the local Copilot SDK route is blocked on cold-boot auth.
Decision: a `Provider` interface with `NoAIProvider` as default.
`CopilotActionsProvider` reuses the proven Actions path with the same safety
arguments. OpenAI/Ollama are optional later providers. No silent fallback to a
paid provider.
Consequences: AI work is asynchronous (dispatch → result), which the job queue
must model.
Amended by ADR-0026 (Phase 3): the EventCPH Actions path is bound to the EventCPH repository and cannot be
reused without modifying EventCPH; Event Universe ships its own adapters and runs in no-AI mode until approval.

## ADR-0008 Durable job queue in SQLite with leases and idempotency keys (A)
Decision: `jobs` table; `enqueue` is idempotent on `idempotency_key`; workers
claim with a time-limited lease; expired leases are recovered; failures retry
with backoff up to `max_attempts`.
Consequences: restarts lose no work; at-least-once execution, so handlers must
be idempotent.

## ADR-0009 Shadow mode by default via an external action gate (A)
Decision: every external side effect is an `external_actions` row. With shadow
mode on (default), it is recorded and not executed. Live execution also needs a
registered adapter.
Consequences: complete workflows can be validated before anything is published.

## ADR-0010 Event Universe is a new codebase beside existing projects (A)
Decision: EventCPH and FirstServed are not modified during Phases 1–7. Useful
code is harvested by copying with attribution and tests.
Consequences: temporary duplication; zero risk to production during build-up.

## ADR-0011 One article, many destinations (P, Phase 4–5)
Proposed: a content item is written once; overlapping sites receive it as
destinations with one canonical URL to avoid duplicate-content penalties.
Needs SEO review before acceptance.

## ADR-0012 Event Universe is events only (A, Phase 2)
Context: the owner clarified the scope. FirstServed (restaurants) and Motels.dk (accommodation)
are outside Event Universe.
Decision: no shared architecture for unrelated domains. Supersedes the Phase 0 open decision about
FirstServed. ADR-0003's "legal identity per domain" still applies to future event sites.

## ADR-0013 EventCPH sources of truth (A, Phase 2)
Decision: `Eventcphlocal/Eventcph-main` is the authoritative EventCPH reference. `Documents/Eventcph`
is a legacy archive: modules are migrated only after inspection, and only when justified (see
`EVENTCPH_LEGACY_MODULE_INVENTORY.md`). The local Copilot runtime is not migrated. Neither folder is
modified.

## ADR-0014 Source interface and fetching rules (A, Phase 2)
Decision: every source implements `EventSource.discover(fetcher)` and emits canonical `SourceEvent`s.
It has no knowledge of sites or publication. Fetching goes through `HttpFetcher` with a per-source
HTTPS allowlist, robots.txt, ≥2 s per host, size and request budgets, and conditional requests.
Tests use a fake fetcher with fixtures. Parsers never guess missing values: a missing time means a
date-only event, and a missing date rejects the item with an issue.

## ADR-0015 Time handling (A, Phase 2)
Decision: event times carry an explicit UTC offset. Date-only events are first-class
(`time_precision = 'date'`). A more precise source may add a time to the same day, but no source may
remove one. On Windows without `tzdata`, Europe/Copenhagen and other EU-central zones use the EU DST
rule (`timezones.py`).

## ADR-0016 Scheduler model (A, Phase 2)
Decision: persistent schedules produce jobs whose idempotency key contains the slot time, so
restarts and concurrent schedulers never double-enqueue. Missed slots after downtime are skipped,
not replayed. Workers claim only job types they handle. A heartbeat and watchdog report stale
scheduler, expired leases, overdue schedules and sources failing three times in a row. Designed for
a Windows scheduled task running `event-universe run` every few minutes, or `run --loop`
(registered in Phase 2.1, see ADR-0020).

## ADR-0017 Source trust and title policy (A, Phase 2.1)
Context: venue scrapers (trust 80) replaced the editorial register's (trust 70) descriptive titles
with terse ones (3 cases in the Phase 2 shadow run).
Decision: three titles are kept separately:
- `source_title`: the original title, per source record
- `canonical_title` + `title_source_id`: used for matching and as the default
- `display_title` + `display_title_source`: shown to readers; set only by editorial sources or a person

Precedence is configurable per field (`field_precedence`), with fallback to the source's `default`
entry and then its `trust_rank`. A higher-priority source may change the canonical title only when the
change is cosmetic or adds words. A less descriptive or different title is not applied and goes to
`review_items`. A manual display title is never overwritten. See `docs/TITLE_PRECEDENCE.md`.
Consequences: scrapers can no longer degrade titles readers see. Some legitimate retitlings wait for
human review.

## ADR-0018 Local-first operation (A, Phase 2.1)
Context: the owner made local development the source of truth. There is no Git, no repository and
no deployment yet.
Decision: Event Universe runs entirely on the owner's Windows PC. The operational DB is
`var/event_universe.sqlite3`; `var/shadow.sqlite3` remains the Phase 2 evidence DB. Nothing is
pushed or deployed. Future deployment requirements are documented in the migration plan, not
implemented.
Consequences: availability depends on the PC being on and logged in. Backups are manual until a
repository and a deployment target are approved.

## ADR-0019 Danish address register as the primary geocoder (A, Phase 2.1)
Context: DAWA closed; KDS's Adressevælger (DAR) is free, CC BY 4.0, has no stated rate limit and
returns EPSG:25832 coordinates.
Decision: `DanishAddressGeocoder` (`dar`) is the only active provider. It needs street, house number
and postcode, and Event Universe throttles it to 1 request/s. Coordinates are converted to WGS84
locally. Geoapify (30-day cache, never stored on venues) and OpenCage (permanent, paid in
production) are implemented but need explicit approval through `EVENT_UNIVERSE_GEOCODERS_APPROVED`.
Geocoded coordinates are always `unverified`; only `venue verify` by a person sets `verified`.
Consequences: there is no cost. Venues without a street address need manual coordinates. The KDS
shared token must be replaced when KDS introduces user management.

## ADR-0020 Windows scheduled task as the process supervisor (A, Phase 2.1)
Decision: Task Scheduler runs `tools/scheduled_run.py` with pythonw. It runs every 15 minutes and at
logon, as the current user (InteractiveToken, least privilege), with `IgnoreNew`,
`StartWhenAvailable` and restart on failure. Each run takes an OS file lock, records
`operation_runs`, logs to `var/log`, and always runs in shadow mode. Per-source ingestion stays at
24 h through the persistent schedules.
Consequences: no admin rights or stored password are needed. Nothing runs while the user is logged
out (owner decision if that must change). See `docs/WINDOWS_SCHEDULER_SETUP.md`.

## ADR-0021 Review queue for uncertain changes (A, Phase 2.1)
Decision: changes the system must not decide alone (less descriptive titles, conflicting editorial
display titles, cancellations from lower-trust sources) become `review_items`. There is at most one
pending item per entity, field and proposed value. Accepting applies the change through the normal
versioned write path.
Consequences: provenance is never lost. Phase 3 verification agents and the Phase 7 control panel
work from the same queue.

## ADR-0022 Operational alerts and backlog monitoring (A, Phase 2.1)
Decision: `evaluate_alerts` runs after every scheduled run and raises these alerts:
- `scheduler.stale` (no heartbeat for 45 min)
- `scheduler.overdue`, `scheduler.paused`
- `jobs.expired_leases`, `jobs.failed`
- `source.failing.<id>`
- backlog alerts for job types nobody consumes: warning at ≥1,000 queued or after 30 days, critical
  at ≥10,000

Alerts are deduplicated rows that resolve themselves when the condition clears. Notification jobs are
never deleted to silence an alert.
Consequences: alerts are visible via the CLI and the log only, until a notification channel exists
(Phase 7).

## ADR-0023 Central orchestrator with a persistent task model (A, Phase 3)
Context: Phase 3 needs many cooperating agents without uncontrolled workflows.
Decision: one `Orchestrator` creates every task from declared workflow plans (`event_intake`, `trend_scan`,
`content_production`, `operations_review`) and follow-up rules. Tasks persist in `agent_tasks` with
dependencies, leases, attempts, wait reasons and outputs; states pending/planned/assigned/running/waiting/
completed/failed/cancelled/awaiting_approval. Writes are keyed by task so retries never duplicate output.
Relevance is decided at planning time (past, cancelled, out-of-area and unchanged events are skipped).
Consequences: agents cannot start work; every decision and run is queryable; restarts are safe.

## ADR-0024 Versioned agent catalog (A, Phase 3)
Decision: agent definitions (role, responsibilities, instructions, schemas, tools, permissions, limits,
provider configuration) live in `data/agents/catalog.json`. `agents sync` stores each distinct definition as an
immutable version (content hash); operator enable/disable survives updates; `agents activate` rolls back.
Agents have no tool to change definitions.
Consequences: prompt and policy changes are reviewable owner actions with history.

## ADR-0025 Tool-based permission model (A, Phase 3)
Decision: agents access the system only through registered tools; each tool requires one permission; a
`ToolBox` checks tool listing and permission on every call and logs all calls, including denials, which fail the
task permanently. Forbidden capabilities (publish, social, events.write, shell, files, instructions, settings,
deploy) cannot be granted and have no tools. Canonical changes are proposals in the existing review queue.
External content is untrusted data. See `EVENT_UNIVERSE_PERMISSION_MODEL.md`.

## ADR-0026 Provider abstraction with deterministic default and approval gate (A, Phase 3)
Context: EventCPH's Copilot runtime is bound to its own repository, worker and budget; a Copilot subscription
is not an unrestricted API and use may be billed.
Decision: providers `none` (default), `mock` (tests only), `copilot-cli`, `copilot-actions`, behind
`ProviderManager` (approval via `EVENT_UNIVERSE_AI_APPROVED`, health, rate limits, per-workflow and daily
budgets, usage ledger, idempotent calls, no automatic retry of a model call). Agents are `deterministic`,
`ai_optional` or `ai_required`; in no-AI mode optional agents run deterministically; a configured but unavailable
provider makes tasks wait. Output is never simulated. See `EVENT_UNIVERSE_PROVIDER_ASSESSMENT.md`.

## ADR-0027 Research and knowledge with provenance and expiry (A, Phase 3)
Decision: research is stored per subject with questions, findings, verified facts (each needs an official
source), unverified claims, confidence, sources (official/secondary/unverified/inference/internal) and a review
date; current research is reused until it expires or the event changes. Knowledge is structured (source
reliability, venue, relations, decisions, rejected content, insights, summaries) with provenance and expiry and
cannot carry instructions. Web reading uses a safe public-HTTPS reader honouring robots.txt.

## ADR-0028 Explainable opportunities and clustering (A, Phase 3)
Decision: each event is scored on nine weighted dimensions, each with a recorded reason; recommendations include
`no_article`. Weekend clusters, weekly roundups, venue/artist features and seasonal themes come from counted data
only. Weekend events go to the guide unless standout; a weekly story cap defers (never drops) stories; guides
need verified research; overlapping opportunities are superseded.

## ADR-0029 Mandatory editorial checks, independent review, bounded revisions (A, Phase 3)
Decision: the Editor-in-Chief runs deterministic mandatory checks (claims, dates, times, venues, duplicates,
sources, image rights, repetitive language, popularity, process language, editorial value) on every draft,
including AI drafts; AI review may only make the verdict stricter. The reviewer must differ from the author.
Revision cycles are limited (`max_revisions`); identical revisions and exhausted cycles go to the unresolved
queue. Approval ends Phase 3 and is not publication.

## ADR-0030 Agent work runs inside the existing scheduler (A, Phase 3)
Decision: a persistent schedule `agents:cycle` enqueues the `agent_cycle` job executed by the existing worker in
the Windows scheduled task. A cycle consumes up to N `event_site_linked`/`event_updated` notifications into
intake workflows (superseded and unchanged ones are skipped), starts the daily trend scan and operations review,
expires research and runs a bounded batch of tasks. Pause/resume via `agents pause|resume`.
Consequences: one supervisor, one lock, one log; notification backlog now has a consumer.

## ADR-0031 Control Center on the standard library: WSGI, server-rendered HTML (A, Phase 4)
Context: Phase 4 needs a premium local web interface. No web framework is installed; Node.js is out of scope;
ADR-0001 prefers the standard library.
Decision: a threaded `wsgiref` server bound to loopback, a small router/request/response layer (`web/http.py`),
server-rendered HTML from an escaping-first component library (`web/ui.py`), a hand-written CSS design system,
an SVG icon sprite and a few lines of progressive-enhancement JavaScript. Charts are server-rendered SVG.
Consequences: zero new dependencies and no build step; every number on screen is a direct query; suitable for
local single-user use only (ADR-0032); a framework can replace `http.py` later without touching services or views.

## ADR-0032 Local authentication, sessions and request-forgery protection (A, Phase 4)
Decision: users only via CLI; PBKDF2-SHA256 (390k) hashes; server-side sessions stored as token digests with 8 h
idle / 7 d absolute expiry; per-session CSRF token plus Origin check on every POST; login double-submit token;
`SameSite=Strict` HttpOnly cookies; throttling 5 failures / 15 min per user or address; roles viewer < editor <
admin enforced per route; strict CSP without inline code; loopback binding enforced at startup.
Consequences: safe for local use; remote access requires TLS, a production server and MFA (documented in
`EVENT_UNIVERSE_SECURITY_MODEL.md`).

## ADR-0033 The UI changes data only through domain services (A, Phase 4)
Decision: handlers call `ControlCenter`; it reads with SQL and changes data only via existing domain services
(EventStore, VenueRegistry, ReviewQueue, Orchestrator, ContentStore, SiteRegistry, Scheduler, AgentRegistry,
AgentSettings), passing `actor = user:<name>` so the audit row is written in the same transaction. Manual scraper
runs are queued for the existing worker (same lock and rate limits), never executed in the web process. Missing
operations were added to the domain (venue dispute/address, duplicate flag/resolve, human draft decisions,
revision requests, instruction edits) rather than written as UI SQL.
Consequences: the CLI, agents and UI share one set of rules; there is no second write path to secure.

## ADR-0034 Human decisions beside agent data: `image_rights` and `review_decisions` (A, Phase 4)
Decision: image rights decided by people live in `image_rights` (unknown, awaiting permission, licensed, public
domain, Creative Commons, rejected, expired; licence, attribution, evidence, contact, valid until) next to the
agent's `image_candidates`, which stay unchanged. Usable requires a usable status, evidence, a valid date, a named
licence and attribution for licensed/CC; NC/ND licences are refused. Images are never downloaded; previews load on
click. Deferred and dismissed unified-queue items are recorded in `review_decisions` (defer = 7 days).
Consequences: agent provenance is preserved; every rights decision is attributable; nothing becomes usable by
default.

## ADR-0035 Human editorial decisions never mean publication (A, Phase 4)
Decision: editors can approve, reject, hold or request a revision. Approval needs an Editor-in-Chief review of the
current revision without failed mandatory checks; reject/hold/revise need a note. A revision request reopens the
content workflow with the note as feedback. Approval records a decision only; the Published content page is a
planned page without controls, and Shadow Mode cannot be changed from the UI.
Consequences: the editorial gate stays deterministic and auditable; publishing remains a separate future design.

## ADR-0036 Catalog sync does not override owner agent versions (A, Phase 4)
Context: the 30-minute `agents:cycle` syncs the catalog; it would re-activate the catalog version over an
instruction edit or rollback made in the UI.
Decision: periodic sync registers new catalog definitions but never re-activates an existing older version
(`activate_existing=False`); UI instruction edits create a new active version (40–8000 characters, tools,
permissions and limits unchanged).
Consequences: owner choices persist; catalog changes still arrive as new versions.

## ADR-0037 Five explicit venue coordinate statuses and correction proposals (A, Phase 5)
Decision: venue status is derived from stored provenance only: unknown, approximate, official DAR (not manually
verified), manually verified, disputed. DAR positions are never promoted automatically and positions are never
inferred from names. Corrections are proposals with evidence and distance (`venue_coordinate_proposals`); accepting
one moves the pin but resets verification to unverified.
Consequences: "official" and "verified" can never be confused in data, UI or reports.

## ADR-0038 Ticket links: user-triggered checks suggest, people decide (A, Phase 5)
Decision: `ticket_links` holds one status per (event, URL) with nine statuses; `ticket_link_checks` stores each
check's evidence. Checks reuse the safe `PageReader` (public HTTPS, robots.txt, throttle, timeout, size cap,
validated redirects, HTML only) and only fetch URLs already under consideration. Decisions on proposals resolve the
existing review item, so canonical changes still go through `ReviewQueue` and `EventStore`. No bulk acceptance.
Consequences: an HTTP 200 never counts as proof; every decision has evidence or a note.

## ADR-0039 Deterministic draft assessment without a score (A, Phase 5)
Decision: drafts get a ten-dimension assessment (pass/attention/fail/not applicable) with evidence and reasoning,
computed from research, events, site links, ticket links, rights and the Editor-in-Chief checks. No numeric
quality score is produced. Drafts can be reopened (approved/rejected/held → in review) with a note; approval still
requires a passed Editor-in-Chief review and never means publication.
Consequences: readiness is explainable; nothing is rewritten or decided automatically.

## ADR-0040 Rights rules in the domain with history (A, Phase 5)
Decision: rights validation moves from the web layer to `media_rights.py`; `image_rights` gains rights holder,
licence URL, permission reference and date checked; every decision is snapshotted in `image_rights_history`. Usable
requires evidence and a valid date; CC requires its licence URL; NC and ND are refused; lapsed permissions count as
expired.
Consequences: one rule set for UI, engine and dashboard; decisions are reconstructable.

## ADR-0041 One review queue with explainable priority, notes, assignment and reopen (A, Phase 5)
Decision: the existing derived queue is extended rather than replaced. Priority comes from documented factors and
only orders items. Notes, assignments and a full decision history are stored in `review_notes`,
`review_assignments` and `review_decision_history` (Phase 4 decisions copied in). Reopen is limited to deferred,
dismissed and rejected items; applied changes are reversed only through their own workflows.
Consequences: daily operation without a second review system; deferrals are never counted as resolutions.

## ADR-0042 Persistent, deterministic quality findings (A, Phase 5)
Decision: `quality_engine.py` computes 15 finding types with severity, explanation, evidence and action; findings
are upserted by `type:entity` with first/last detection and resolution, and each run is recorded. The engine never
repairs data and does not create review items (the queue already derives items from the same records). It runs on
demand (UI, CLI) and after scheduler runs at most every 6 hours.
Consequences: data quality has a history; dashboards count real findings.

## ADR-0043 Automatic editorial approval is the normal path; human review is the exception (A, Phase 6)
Decision: the Editor-in-Chief's 11 mandatory checks and `verdict_from_checks` remain the only approval rule. When
every check passes and no SEO/GEO major finding exists, `content.decide` approves automatically (actor
`agent:editor-in-chief`). Holds for a person are limited to documented conditions: a failed check after the revision
limit, a stalled revision, an unverified material fact (no current research, or the date not verified on an
official source), a source conflict, an explicit Editor-in-Chief request for human judgement, a person's hold, or a
site-exception escalation. There is no setting that requires human approval for every article.
Consequences: approval scales with production; people see only held drafts in the queue.

## ADR-0044 A central editorial decision log with mode (A, Phase 6)
Decision: every central status change (automatic or human) writes `editorial_decisions` with status, mode
(`automatic` when the actor is an agent, otherwise `human`), actor, structured reasons and note. Phase 0–5 history
was backfilled from `audit_log` (reasons were not recorded then and stay empty).
Consequences: the Control Center can say "automatically approved" or "approved by a person" from data, and
monitoring counts decisions instead of inferring them.

## ADR-0045 Three separate concepts: editorial status, distribution eligibility, publication (A, Phase 6)
Decision: `content_items.status` is the central editorial status. Distribution eligibility is calculated per
(article, site) by `eligibility.py` with five results (eligible, blocked_central, blocked_site, blocked_exception,
blocked_requirements) and explained checks, using the existing Distributor links for geography. Publication still
does not exist. Eligibility is computed on read and never stored, so it cannot drift from its inputs.
Consequences: "approved" never implies "distributed" or "published".

## ADR-0046 Site exceptions block one site only (A, Phase 6)
Decision: a destination site can raise an exception for one article for that site (`site_exceptions`, with reason,
meaningful explanation, severity, evidence and a full event history). Open and resolved-block exceptions make that
pair `blocked_exception`; the central status and other sites are untouched. A reviewer may escalate, which is the
only path to a central review (`ContentStore.reopen`). Every action needs an explanation and is audited.
Consequences: local concerns are handled without overriding central editorial decisions.

## ADR-0047 Who may speak for a site (A, Phase 6)
Decision: a request comes either from an authenticated user (administrators for any site; editors only for sites
they are members of in `site_members`) or from an internal service using a site-bound bearer token
(`site_service_tokens`; only its SHA-256 is stored; revocable). For a service, the site is taken from the token; a
different `site_id` in the request is refused (403). The API route accepts no cookie session.
Consequences: a client-supplied site id cannot impersonate another site.

## ADR-0048 Provider-neutral profiles and per-role routing, all inactive (A, Phase 6)
Decision: `provider_profiles` (kind, model, capabilities, credential reference, timeout, retries 0–3, rate limit,
token caps, prices, active) and `provider_routes` (role → profile). `ProviderRegistry.resolve` uses a routed profile
only when it is active and owner-approved (`EVENT_UNIVERSE_AI_APPROVED`); otherwise deterministic. `ProfiledProvider`
enforces the profile's limits and retries only unreachable submissions. The mock profile is refused outside tests.
The Orchestrator uses per-role routing when no manager is injected. No profile can be activated from the Control
Center; every model profile is inactive in this phase.
Consequences: a future provider is a configuration and approval decision, not a code change in agents.

## ADR-0049 Decision provenance; legacy reasons only from evidence (A, Phase 7.0)
Decision: `editorial_decisions.provenance` distinguishes recorded, backfilled, reconstructed and legacy_missing.
`reconstruct_legacy_holds` adds reasons to backfilled holds only when the stored Editor-in-Chief review, its run
record, the number of earlier revision requests and an unchanged `max_revisions` prove them; each reason lists its
evidence. Otherwise the decision is marked `legacy_missing` with `legacy_missing_provenance`. Draft status is never
changed; the operation is idempotent and audited.
Consequences: history stays honest; held drafts still wait for a person.

## ADR-0050 Per-fact verification records; essential versus stated optional facts (A, Phase 7.0)
Decision: `fact_verification.event_facts` derives, on read, one record per material fact (date, time, venue, ticket
price, ticket availability, performer identity, other) with claim, source, authority, status (verified, unverified,
conflict, missing), timestamp, conflicts, lower-authority variants and provenance, from stored research, source
records and ticket-link decisions. The existing hierarchy decides: only an equal or higher authority disagreement is
a conflict. Essential facts (title/performer, date, venue) gate automatic approval; time, end date, price and
sold-out gate only when the article states them; other stated facts only on conflict.
Consequences: broader, explainable holds without holding articles for optional facts they do not mention.

## ADR-0051 Rate limits for the site-exception API (A, Phase 7.0)
Decision: every API request is recorded in `site_api_requests`. Valid tokens are limited per site (5 per minute,
50 per day) on that site's own requests only; unknown or revoked tokens are limited per client address (10 per
10 minutes) and never consume a site's allowance. Over the limit the API returns 429 with `Retry-After`.
Consequences: one site or a guessing client cannot affect another site's access.

## ADR-0052 Provider recommendation and approval gate (P, Phase 7.0)
Decision (proposed): the OpenAI API with prepaid credits and auto-recharge off as the production provider,
because it is designed for unattended, schema-bound, metered use. Alternative: Copilot CLI under the existing Copilot
Pro, at no extra cost, only if the owner confirms the licence permits it. Copilot Actions (Git, EventCPH pattern) and
GitHub Models (retired) are excluded. Nothing is activated until the owner approves a route and a cost model.
Consequences: Phase 7.1 starts only after explicit approval.

## ADR-0053 OpenAI Responses API adapter, standard library only (A, Phase 7.1)
Decision: the owner approved the OpenAI API (ADR-0052 accepted for the API route). `agents/openai_provider.py`
calls `POST https://api.openai.com/v1/responses` over HTTPS with `http.client` (separate connect and read timeouts,
bounded body, no SDK), `store: false`, a strict `json_schema` output format, and the application request id as
`X-Client-Request-Id`. Output is validated again in Python; refusals, incomplete responses, malformed JSON and
schema violations are rejected. The key is read from `OPENAI_API_KEY` at call time only and redacted from every
message. The model (`gpt-6.1-terra`) and its prices live in the provider profile.
Consequences: no new dependency; the provider-neutral architecture is unchanged; switching model is a profile change.

## ADR-0054 Persistent AI budget with worst-case reservation (A, Phase 7.1)
Decision: `ai_budget_limits` (Phase 7 total 2.00, Phase 7.1 tests 0.10, per request 0.05 USD) can be lowered by the
CLI but a trigger forbids raising or deleting. Before sending, the worst-case cost (input cap at the highest input
rate plus output cap) is reserved in `ai_requests` inside `BEGIN IMMEDIATE`, with concurrency 1. Unknown pricing
refuses the request. After the call the actual cost replaces the reservation.
Consequences: spending cannot exceed the ceilings even across processes or crashes.

## ADR-0055 Ambiguous outcomes are never retried (A, Phase 7.1)
Decision: a request is marked *sent* before the network call. Read timeouts, connections lost after sending, 5xx
other than 503 and successful responses without usage are recorded with cost *unknown*; the full reservation stays
counted and all further requests are refused until the owner records the dashboard figure with
`web providers reconcile` (note required, audited). Errors that prove no work was done (connection refused, 401,
403, 429, other 4xx, 503) cost zero and do not block. No automatic retries.
Consequences: no duplicate spend; occasional manual reconciliation.

## ADR-0056 Connectivity is not agent activation (A, Phase 7.1)
Decision: `ai_authorizations.agent_calls` is 0 and a trigger forbids setting it; only a reviewed later migration
may lift it. While it is 0 the registry resolves every role to deterministic even if a route or profile says
otherwise, `set_route` refuses OpenAI, and the provider's agent path refuses. Provider state is derived (not
configured, credentials missing, configured, connection verified, active, disabled, budget exhausted, error);
`openai activate` needs a successful smoke test and never changes routes. The Control Center page is read-only.
Consequences: Phase 7.2 must make an explicit, reviewable change before any agent spends money.

## ADR-0057 Environment profiles; explicit migrations online (A, Phase 7.2)
Decision: `EVENT_UNIVERSE_ENV` selects `local` (default, behaviour unchanged), `staging` or `production`. Online
profiles do not migrate implicitly (`migrate apply` or `init` only), mark cookies `Secure`, and report unsafe
configuration (relative database path, no backup folder, Shadow Mode off) through `health`. Every command refuses a
database migrated by newer code. Any pending migration on a database with data is preceded by a labelled backup.
Consequences: deployments cannot change the schema by accident; local use is unchanged.

## ADR-0058 Backups with manifests and a guarded restore (A, Phase 7.2)
Decision: `backup.py` writes consistent online copies as single files with a JSON manifest (SHA-256, size,
migrations, key row counts); `verify` checks integrity, checksum and schema compatibility; `restore` needs `--yes`,
refuses unverifiable or newer copies, takes a pre-restore copy and runs only while the scheduler lock is free.
Consequences: backups can be moved between machines and checked before use.

## ADR-0059 Health report and public liveness probe (A, Phase 7.2)
Decision: `health [--deep]` reports configuration, integrity, migrations, Shadow Mode, AI lock, scheduler, jobs,
backups, disk and logs (exit 1 on failure). `/healthz` is the only new unauthenticated route and returns only
`ok`/`unavailable`. Behind a local reverse proxy the client address comes from `X-Forwarded-For` only when
`EVENT_UNIVERSE_TRUST_PROXY` is set and the peer is loopback.
Consequences: monitors and proxies can check the service without seeing internal state.

## ADR-0060 Online hosting recommendation (P, Phase 7.2)
Decision (proposed): one EU virtual server running the existing Python code with SQLite, Caddy for TLS, systemd for
the web process, scheduler loop and backup timer, the Control Center reachable only through a VPN, secrets in a
root-owned environment file. PostgreSQL only when several hosts must write. See `docs/ONLINE_ARCHITECTURE.md`.
Consequences: no rewrite; awaits owner approval (`docs/ONLINE_MIGRATION_PLAN.md`).

## ADR-0061 One platform, sites as data (A, Phase 8.0)
Decision: every EventXXX site is a registry row plus versioned configuration; events stay single canonical records
linked to sites by geography. No per-site code, database or deployment. A future public engine resolves the site
from the `Host` header (`site_engine.py`).
Consequences: a new site is a Control Center task; shared improvements reach all sites at once.

## ADR-0062 Versioned configuration with global, group and site scopes (A, Phase 8.0)
Decision: `config_revisions` holds features, settings, brand and design version per scope. Effective = code
defaults ← global ← groups by priority ← site. Drafts are validated for every affected site and previewed; activation
is optimistic-locked to the revision the draft was based on; activated revisions are immutable and never deleted;
rollback activates a copy. Features needing third-party services or personal data cannot be enabled until approved.
Consequences: a faulty global change is refused for all sites instead of breaking some.

## ADR-0063 Shared components versioned in code, brands as tokens (A, Phase 8.0)
Decision: components reference only CSS custom properties; brands supply token values, scoped per site; system font
stacks only; WCAG AA contrast enforced. Component changes ship as a new design version (preview → site/group →
global).
Consequences: one change reaches all sites on that version; brand changes stay local.

## ADR-0064 Geographic changes are previewed, version-checked, recorded and reversible (A, Phase 8.0)
Decision: centre/radius changes are previewed with the distributor's own rules, saved only against the previewed site
version, recorded in append-only `site_geography_history` and reversible by a recorded rollback. All geometry
changes (map, form, CLI) use this path. Polygon coverage is stored and honoured, not yet editable.
Consequences: no silent loss of events from a site; full traceability.

## ADR-0065 Own map renderer, no base map without approval (A, Phase 8.0)
Decision: the Control Center map is a small Web Mercator renderer in `app.js` with a server-rendered SVG fallback;
no third-party JavaScript. Base-map tiles are off unless the owner configures a tile provider
(`EVENT_UNIVERSE_MAP_TILES`, attribution required), because tile servers receive the administrator's IP address.
Consequences: exact geography without external dependencies; recognisable basemap needs an owner decision.

## ADR-0066 One public website engine, separate from the Control Center (A, Phase 8.1)
Decision: `public.app.PublicEngine` is a standalone WSGI application that resolves the site from the Host header,
loads its effective configuration and renders shared components with the site's brand tokens. It shares domain
services (registry, configuration, distribution, eligibility) with the Control Center but no routes, sessions or
cookies. Standard library only; served locally by `site serve` (loopback). The Control Center's Website Preview
calls the same `render()` in-process.
Consequences: one code path for every domain; a production WSGI server can be chosen later without code changes.

## ADR-0067 Publication rules live in the data layer (A, Phase 8.1)
Decision: only confirmed times, verified addresses, verified ticket links and rights-cleared images reach a page;
prices and availability are never shown; articles must be approved and eligible for the site. Schema.org data is
built from the same filtered records.
Consequences: templates cannot accidentally show unverified facts.

## ADR-0068 Fingerprint-keyed per-site cache (A, Phase 8.1)
Decision: cache keys are (site id, fingerprint of everything a page depends on, path, query). No explicit
invalidation messages are needed between processes; one site's page can never be served for another.
Consequences: a few cheap aggregate queries per request; correctness over hit rate.

## ADR-0069 Inactive-site previews by short-lived, site-bound tokens (A, Phase 8.1)
Decision: admins create a 60-minute preview link per site (digest stored, revocable, audited). Without it inactive
sites are indistinguishable from unknown domains. Preview responses are never cached and never indexed.
Consequences: safe review of sites before activation without weakening public access control.

## ADR-0070 Separate demo database for demo sites (A, Phase 8.1)
Decision: `site demo-db` copies the real database into another file and adds EventVejle and EventAarhus with
fixture events from source `demo_fixture` (marked "[Demo]" and *Demo-data*). It refuses to write to the real
database. The real database contains only real sites.
Consequences: realistic demonstrations without contaminating production data.

## ADR-0071 One central Media Engine for all sites (A, Phase 8.2)
Decision: images live in one registry (`media_assets`, migration 0012) with content-addressed local storage per
database, variants, links to events/articles and an append-only history. Sites never own images; an image appears on
a site when it is linked to content the site shows and its rights allow that site. Phase 5 candidates are imported
as URL references; the old path remains a read-only fallback.
Consequences: one approval serves every site; one revocation removes the image everywhere.

## ADR-0072 Rights are enforced at render time and in the database (A, Phase 8.2)
Decision: six statuses; approval requires licence type ≠ unknown and evidence (CHECK constraint), attribution where
required, no CC NC/ND, unexpired, and optional site restriction. `usability()` is evaluated on every render and
before serving a file; expiry needs no job to take effect. Reject/revoke require a reason. No automatic approval.
Consequences: an image without documented rights cannot reach a page, even through a bug in a view.

## ADR-0073 Pillow as optional image processor (B — owner approval requested, Phase 8.2)
Decision: Pillow (already present in the environment, 12.3.0) generates WebP/JPEG variants, strips metadata and
verifies images. It is not a hard dependency: without it the stdlib processor stores and serves the original only.
Consequences: good performance where Pillow is installed; nothing breaks without it. Needs approval as the first
optional third-party dependency.

## ADR-0074 Media files served by the public engine with per-request checks (A, Phase 8.2)
Decision: `/media/{id}/{variant}.{ext}` on each site, strict path grammar, format must match, `servable()` per site,
never from the page cache, `max-age=3600`. The Control Center previews stored files only and never proxies URLs.
Consequences: no public directory listing or bypass; a CDN can later cache by the same URLs.

## ADR-0075 Visual system: section vocabulary, card variants and brand layout options (A, Phase 8.2)
Decision: shared components gain mosaic, rail, tiles, editorial block, compact list, pull quote, fact box and
figures; cards gain featured/compact/editorial variants (standard keeps design versions). Brands choose
`layout.hero/cards/background` from fixed lists, validated like colours.
Consequences: markedly richer pages and distinct sites without per-site templates or CSS.

## ADR-0076 Image-research port without activation (A, Phase 8.2)
Decision: `media_suggestions` and `MediaRegistry.suggest()/decide_suggestion()` define the interface for a future
image-research agent. No agent, AI call, crawler or download is implemented; accepting a suggestion only links the
image and sets `pending_review`.
Consequences: the agent can be added later without schema changes and without weakening the rights rules.

## ADR-0077 The editorial production line runs on the existing orchestrator (A, Phase 8.3)
Decision: no second workflow engine. Workflow state stays in workflows/agent_tasks; deterministic follow-up of each
agent step (`pipeline.after_task`) and a planning gate before production are called by the orchestrator; non-agent
steps are scheduled jobs. Stages are derived from the records each step writes.
Consequences: one place for retries, leases, idempotency and pause; no step can be skipped silently.

## ADR-0078 Twelfth mandatory check and the outdated-research hold (A, Phase 8.3)
Decision: add `fabricated_quotes` (quotes only verbatim from a stored source excerpt) to the mandatory checks and the
hold reason `outdated_research` (an essential fact changed after the research that confirmed it). Both are stricter
only; none of the 11 existing checks or the automatic-approval principle changed. Reason: the brief forbids invented
quotes and facts presented as verified without documentation.
Consequences: an article can no longer be approved on research the event record has since contradicted.

## ADR-0079 Versioned research dossiers with five fact statuses (A, Phase 8.3)
Decision: confirmed / partial / unknown / conflicting / stale, derived from stored research, verification, source
records, venues and change history; a new version only on a material change.
Consequences: provenance for every fact; nothing is inferred from probability.

## ADR-0080 Trend findings are counted, documented and scoped (A, Phase 8.3)
Decision: global, region (site group) and site scopes; at least two observations (database constraint); events and
sources listed; "new venue" only after the initial import period. Expired findings withdraw their briefs.
Consequences: no invented trends; the initial register import is not mistaken for news.

## ADR-0081 Planning guards against content factories (A; auto-commission B, Phase 8.3)
Decision: briefs pass similarity (events, titles), earlier-coverage, geography (one site must show every event) and
value checks; duplicates merge into the existing central article, near duplicates for the same sites and low-value
ideas are rejected. Automatic commissioning of trend briefs exists but is off (`auto_commission_briefs` = 0) pending
owner approval.
Consequences: fewer, better pieces; one article per subject across sites.

## ADR-0082 Image research on the Media Engine with human rights decisions (A, Phase 8.3)
Decision: request → candidates (URL references, no download) → source check → rights review → person decides →
link. Agent findings are bridged into the workflow. Venue/section targets are recorded, not rendered yet.
Consequences: a complete, auditable path to images without automatic approval.

## ADR-0083 Distribution snapshot and local variants with shared facts (A, Phase 8.3)
Decision: eligibility is stored per (article, site) with the site's local feature rules; local variants change only
angle, headline and introduction and may not introduce numbers, dates or times.
Consequences: one central article per subject; local voice without local facts.

## ADR-0084 Recovery classifies interrupted work and never completes an unknown result (A, Phase 8.4)
Decision: expired task leases are failed (attempts used up), resumed (no writes, or idempotent task type) or sent to
investigation (`awaiting_approval`, `recovery:` reason; e.g. an Editor-in-Chief decision recorded before the stop).
A person may only re-plan or cancel. Interrupted scheduler runs are closed as failed by the run holding the lock.
Behind `operational_recovery` (default off) until the owner approves.
Consequences: no endless restart loop, no double decision, a visible trail of every recovery.

## ADR-0085 Quotas in the site configuration, enforcement separate and off (A, Phase 8.4)
Decision: quota limits are `settings` keys (global totals from the global scope, per-site keys through
global → group → site); 0 = no limit. Enforcement (`quota_enforcement`, default off) pauses new work until the
rolling window frees up instead of dropping it; per-site quotas pause only when every affected site is over.
Consequences: limits are revisioned and audited like all configuration; nothing changes until the owner decides.

## ADR-0086 Synthetic, isolated databases for simulation and load tests (A, Phase 8.4)
Decision: simulations and load tests always build a new marked database from a seed and refuse the real one
(`EVENT_UNIVERSE_PROTECTED_DB` guard in `db.connect`, path guard, marker check); they run the real scheduler and
pipeline code with a simulated clock and in-memory fixture pages.
Consequences: reproducible measurements without network, AI or risk to production data.

## ADR-0087 One read-only operational overview (A, Phase 8.4)
Decision: `/operations` aggregates existing health, scheduler, queue, recovery, pipeline, editorial and quota data;
load-test figures are shown only from synthetic reports and labelled as such.
Consequences: one place to judge operational readiness; no demo numbers.

## ADR-0088 Agents fit their work to their tool budget and query narrowly (A, Phase 8.5)
Context: Phase 8.4 load tests failed the trend agent at its 40-call limit (two calls per candidate) and showed that
fixed 500-row reads (upcoming events, knowledge) silently truncated what enrichment, assessment and trend analysis
saw in a busy database.
Decision: one batched coverage lookup per scan; candidates are scored first and recorded strongest-first while the
budget allows, the rest is reported as deferred for the next scan; selection stops before its budget instead of
failing; narrowing filters (venue, title, date range, subject keys) run in SQL. Limits are not raised.
Consequences: same scoring and thresholds, no failed scans, no truncation; 2-3× faster load tests.

## ADR-0089 Superseded daily runs and expired stories are closed, not failed (A, Phase 8.5)
Decision: a daily trend scan or operations review that never started is closed as skipped when the next day's run is
created; a production whose events are all past or cancelled is closed before research or drafting (unwritten
content rejected, written content to a person as `unresolved`). Both are audited (`workflow.superseded`,
`workflow.story_expired`).
Consequences: no back-to-back scans on identical data after a backlog, no retries of a deterministic error.

## ADR-0090 Operating profiles are proposals; capacity figures carry their origin (P, Phase 8.5)
Decision: three profiles (conservative, standard, high volume) are documented and modelled in `capacity.py`; they are
applied only to synthetic databases. `/operations` separates measured, active, proposed and simulated figures.
Consequences: the owner chooses a profile; nothing changes in an installation until then.

## ADR-0091 Incremental operational review with checkpoints in knowledge (A, Phase 8.6)
Decision: the pairwise date-conflict check is pinned to the title index and maintained incrementally (changed events
only, cursor and pairs in one `operational_summary` knowledge entry, a checkpoint per batch, weekly full pass); other
checks stay indexed aggregates. No new table.
Consequences: same result as the full review; resumable after a stop; 116 s → 0.02 s at 10,000 events.

## ADR-0092 Local alerting through the alerts table and the job queue (A, Phase 8.6)
Decision: extended alert conditions feed the existing `alerts` table; notifications are `alert_notification` jobs
(idempotency key = alert episode + cooldown period), delivered to the log and a local file; acknowledgements and
deliveries are audit events. External channels exist only as disabled stubs.
Consequences: deduplication, retry and delivery status come from the queue; no migration; no external delivery.

## ADR-0093 Image-request caps queue needs instead of dropping them (A, Phase 8.6)
Decision: with quota enforcement and a configured cap, image needs are ranked (articles, story events, soonest
events) and what does not fit is queued as an `image_request_deferred` job for the next window; per-site caps queue
a need only when all its sites are full.
Consequences: nothing is lost or marked done; the caps stay inactive until the owner enables enforcement.

## ADR-0094 Shared website settings are configuration kinds, not a new system (A, Site Management M1)
Decision: legal pages, advertising and affiliates, public files and SEO are four new kinds (`legal`, `ads`, `files`,
`seo`) of the existing versioned configuration (global → groups → site, drafts, validation per affected site,
impact preview, rollback, audit); brand identity extends the `brand` kind. Migration 0014 rebuilds
`config_revisions` only to widen the kind CHECK (rows, ids, index and triggers unchanged).
Consequences: one history, one preview and one rollback for everything a site shows; a global change never
overwrites a local override; the website engine reads the kinds through `SiteContext` like the existing ones.

## ADR-0095 Site Management changes need a recorded approval bound to the data (A, Site Management M1)
Decision: drafts of the four kinds can only be activated after an administrator approves them; the approval is a
row in the append-only `config_approvals` table with the SHA-256 of the draft's data and a fixed statement that it
records a human review and does not declare legal compliance. Approval never activates; rollback creates a draft.
Consequences: Edit → Validate → Preview → Affected sites → Approve → Activate; changing approved data invalidates the
approval; status "ready" rests on approval records and complete data.

## ADR-0096 No legal text is generated; incomplete legal pages are withheld (A, Site Management M1)
Decision: legal templates are written by people and versioned (changed text needs a new version); the system ships
only empty section outlines. Required variables per page type (company, controller, consent solution, partners,
contact e-mail) must resolve for the site; otherwise the draft fails validation and an active page that became
incomplete answers 404.
Consequences: nothing legal is invented or published half-filled; nothing claims compliance.

## ADR-0097 Ads are planned centrally but locked; credentials never enter configuration (A, Site Management M1)
Decision: the partner database, assignments, placements and ads.txt are central configuration; no ad or affiliate
script, iframe or pixel is rendered (`RUNTIME_LOCKED` in code, CSP unchanged). Drafts that contain credentials are
refused before storage; publisher and seller ids are public and allowed.
Consequences: ads.txt can be served per domain from approved partners; loading ads needs a certified consent
solution, a CSP change and an owner decision in a later phase.

## ADR-0098 The repository is an allowlist; uploads are built by a checked export (A, Phase 9.0)
Decision: `.gitignore` lists the only entries that may be in the private repository (`src`, `tests`, `docs`, `data`,
`tools`, `deploy` and four root files); everything else, above all `var/`, stays local. Because the owner uploads
through the browser (no Git on the work computer), `tools/export_repository.py` applies the same rules, checks every
file again independently (SQLite content, forbidden names, secret formats, local user paths, credentials in
templates, size) and writes numbered batches of at most 100 files plus a manifest for approval.
Consequences: a new stray file in the project folder is never uploaded by accident; the manifest is the file list the
owner approves; the same rules hold when Git is used later.

## ADR-0099 No implicit migration on the owner's machine (A, Phase 9.0; amends ADR-0057)
Decision: the owner's Windows user has `EVENT_UNIVERSE_AUTO_MIGRATE=0`; the scheduled-task launcher forces it; with
auto-migration off (and in online profiles) `init` only creates a new database and only `migrate apply` changes an
existing one. Every other command, including `web serve` and `site serve`, refuses to start against a pending schema.
Tests remove the variable so they keep testing the documented defaults.
Consequences: a code update can no longer migrate the real database as a side effect; the procedure in `SETUP.md` ? 4
(backup, rehearsal on a copy, `migrate apply`, checks, restore) is the only way.

## ADR-0100 First online step: public test website via Cloudflare Tunnel from the owner's PC (A, Phase 9.0)
Decision: the unchanged engine (`site serve`, loopback only, `staging` profile, own synthetic database) runs on the
owner's own Windows PC; `cloudflared` publishes one first-level test hostname; Cloudflare Access limits it to named
testers; Cloudflare provides DNS and TLS. Cloudflare Workers/Pages are not used for the engine (they would need a
rewrite). The Control Center is not published. Releases are tagged commits downloaded from GitHub, switched with a
junction; rollback is the previous junction plus the pre-migration backup.
Consequences: no code change and no cost beyond a domain; uptime depends on that PC; a small EU server can take over
with the same model when the site must be always on.
