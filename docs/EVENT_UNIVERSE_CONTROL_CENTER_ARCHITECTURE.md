# Event Universe — Control Center Architecture

Date: 2026-11-13. Status: implemented in Phase 4 (local only, Shadow Mode). Related: `EVENT_UNIVERSE_DESIGN_SYSTEM.md`,
`EVENT_UNIVERSE_UI_COMPONENTS.md`, `EVENT_UNIVERSE_SECURITY_MODEL.md`, ADR-0031..0036.

## 1. Purpose

The Control Center is the visual command center for Event Universe: event intelligence, agent operations, the
editorial studio, the unified review queue, media rights, operations and platform configuration. It is a view and
a set of controlled commands over the existing domain services. It adds no new business logic paths that bypass
those services, and it cannot publish anything.

## 2. Technology decision

| Option | Result |
|---|---|
| FastAPI / Flask / Jinja2 / uvicorn / waitress | Not installed; adding them breaks ADR-0001 (standard library first) and needs network installs |
| Node.js front end (React, Vite) | Out of scope (no Node.js), and a build chain is not justified for a single-user local tool |
| **Python standard library WSGI** (`wsgiref`, threaded), server-rendered HTML, hand-written CSS design system, small vanilla JS | **Chosen** (ADR-0031) |

Server-rendered pages keep every number on screen a direct, auditable query result; the browser needs no API
client or state store. The server binds to the loopback interface only.

## 3. Package layout (`src/event_universe/web/`)

| Module | Responsibility |
|---|---|
| `http.py` | Request/Response, router with `{param}` patterns and per-route minimum role, form parsing (URL-encoded only, 512 KB cap), security headers, static files (whitelisted names), threaded loopback-only server |
| `auth.py` | Users, PBKDF2 hashes, server-side sessions, CSRF tokens, login throttling |
| `app.py` | WSGI factory: per-request DB connection, session lookup, Origin check, CSRF check, role check, login/logout, error pages |
| `services.py` | `ControlCenter`: read models (all SQL lives here) and commands that delegate to domain services |
| `base.py` | Handler helpers: `render`, `act` (command → redirect with notice/error), `found` (unknown id → 404), `can` |
| `ui.py` | Escaping-first component library and the application shell (see `EVENT_UNIVERSE_UI_COMPONENTS.md`) |
| `views_intel.py` | Dashboard, events, venues, sources, coverage, data quality |
| `views_agents.py` | Agents, versions, tasks, workflows (dependency graph), research, agent activity |
| `views_editorial.py` | Editorial overview, calendar, drafts, draft editor, review queue, published (planned), media, rights |
| `views_ops.py` | Scheduler, system health, logs, backups, sites, configuration, agent settings, system settings |
| `cli.py` | `web serve`, `web user add|list|passwd|disable|enable` |
| `static/` | `app.css` (design system), `app.js` (progressive enhancement), `icons.svg` (sprite), `favicon.svg` |

## 4. Request lifecycle

```mermaid
sequenceDiagram
    participant B as Browser (127.0.0.1)
    participant A as app.py
    participant S as ControlCenter (services.py)
    participant D as Domain services
    participant DB as SQLite (WAL)
    B->>A: GET/POST + eu_session cookie
    A->>DB: open connection (per request)
    A->>A: session lookup, Origin check (POST), CSRF check (POST), role check
    A->>S: handler(req) via router
    S->>DB: read models (SELECT)
    S->>D: commands (EventStore, VenueRegistry, ReviewQueue, Orchestrator, ContentStore, SiteRegistry, Scheduler, AgentRegistry, AgentSettings)
    D->>DB: transaction + audit_log
    A-->>B: HTML (GET) or 303 redirect with notice/error (POST)
    A->>DB: close connection
```

Every POST follows Post/Redirect/Get: the command runs, then the browser is redirected back with a `notice` or
`error` message. Domain errors carry user-safe messages; unexpected exceptions are logged and shown as a generic
500 page without details.

## 5. Layering rules

1. Handlers never execute SQL; they call `ControlCenter`.
2. `ControlCenter` reads with SQL but changes data only through existing domain services, plus two Control Center
   tables it owns (`image_rights`, `review_decisions`) and the auth tables.
3. Every command takes `actor="user:<username>"`; the domain service writes the audit row in the same transaction.
4. Nothing in the web layer can publish, post, deploy, call an AI provider or change Shadow Mode.

## 6. Schema additions (`migrations/0005_control_center.sql`)

| Table | Purpose |
|---|---|
| `web_users` | username, display name, PBKDF2 hash, role (`viewer`/`editor`/`admin`), disabled, last login |
| `web_sessions` | SHA-256 of the session token, user, CSRF token, created/last seen/expires, address |
| `login_attempts` | throttling and audit of sign-in attempts |
| `image_rights` | the human rights decision per image candidate (7 statuses, licence, attribution, evidence, contact, valid until, note, decided by/at) |
| `review_decisions` | defer/dismiss/accept/reject decisions for unified review-queue items that have no native status |
| indexes | events (created, updated, venue, source), audit time, agent runs time, content status, image candidates by content, jobs state |

Agent-proposed image metadata in `image_candidates` is never overwritten; the human decision lives beside it.

## 7. Domain additions made for the Control Center

- `VenueRegistry.mark_disputed`, `VenueRegistry.update_address` (coordinates untouched).
- `EventStore.flag_duplicate`, `EventStore.resolve_duplicate` (no automatic merge).
- `AgentRegistry.update_instructions` (40–8000 characters, new active version); catalog `sync` no longer
  re-activates an older catalog version over an owner edit or rollback.
- `ContentStore.human_decide` (approve needs a passed Editor-in-Chief review of the current revision; reject,
  hold and revise need a note) and `Orchestrator.request_revision` (reopens the content workflow with the note as
  feedback). `start_workflow(..., force_research=True)` for manual re-verification.

## 8. Read models: definitions behind the numbers

All figures are computed per request from the operational database; nothing is cached or estimated.

| Figure | Definition |
|---|---|
| Total events | `COUNT(*) FROM events` |
| Verified events | distinct events whose **current** research has `verification = verified` (title and date confirmed on an official page) |
| Upcoming | `start_date >= today` and not cancelled (same rule in the events filter) |
| Discovered today / updated today | `created_at` since local midnight / `updated_at` since midnight for older events |
| Active venues | venues with at least one upcoming, non-cancelled event |
| Active scrapers | sources that have a scraper, are active and have an enabled ingestion schedule |
| Pending reviews | length of the unified review queue (below), excluding deferred items |
| Running / failed agent tasks | `agent_tasks.status` in (assigned, running) / = failed |

Unified review queue sources: pending `review_items` (ticket URLs, titles, status, other corrections), pending
`duplicate_candidates`, DAR-geocoded venues not yet verified, held or in-review drafts, images attached to approved
drafts without documented rights, and current research with `unverified`/`conflict` verdicts for upcoming events.

Coordinate quality: `verified` (a person confirmed) > `official` (DAR address point, unverified) > `reported`
(source coordinates) > `approximate` (seed); `disputed` when a reviewer rejected the position; `missing`.

## 9. Commands

| Area | Command | Domain path | Minimum role |
|---|---|---|---|
| Events | request verification | `Orchestrator.start_workflow(event_intake, force_research)` | editor |
| Events | propose correction | `review.flag` → review queue | editor |
| Events | flag duplicate / mark for review | `EventStore.flag_duplicate` / `transition(pending_verification)` | editor |
| Venues | verify / dispute / correct address | `VenueRegistry.mark_verified/mark_disputed/update_address` | editor |
| Review queue | accept / reject / defer (+note) | `ReviewQueue.resolve`, `resolve_duplicate`, venue verification, image rights, re-verification | editor |
| Drafts | approve / reject / hold / request revision | `ContentStore.human_decide`, `Orchestrator.request_revision` | editor |
| Media | record rights | `image_rights` with validation (evidence, licence, attribution, no NC/ND) | editor |
| Sources | enable / disable / run now | `event_sources.active` + schedule; run = `INGEST_JOB` for the existing worker | admin |
| Agents | enable / disable / activate version / edit instructions / pause queued work | `AgentRegistry`, `agents:cycle` schedule | admin |
| Tasks | cancel / retry / approve | `Orchestrator.cancel_task/retry_task/approve_task` | admin |
| Scheduler | pause / resume / diagnostics / run task now | `Scheduler.set_paused`, `operations.evaluate_alerts`, `wintask.run_now` | admin |
| Sites | add / update / enable / disable | `SiteRegistry` (redistributes) | admin |
| Settings | agent settings / schedule intervals | `AgentSettings.set`, `Scheduler.set_interval` | admin |
| Backups | create | SQLite online backup API to `var/backups/` | admin |

A manual scraper run is queued, not executed in the web process: it uses the same worker, lock, robots.txt rules
and rate limits as scheduled runs.

## 10. Running it

```powershell
$env:PYTHONPATH = 'src'
$env:EVENT_UNIVERSE_DB = 'var\event_universe.sqlite3'
python -m event_universe init                         # applies 0005 once
python -m event_universe web user add owner --role admin --display-name "Owner"
python -m event_universe web serve                    # http://127.0.0.1:8765/
```

Users are created from the command line only, so no web session can create an administrator.

## 10a. Phase 5 additions (operational readiness)

| Area | Domain module | Pages | Commands (role) |
|---|---|---|---|
| Venue verification | `venue_quality.py` | `/venues/<id>` workspace (local map, evidence, proposals, impact, nearby), `/coverage` geographic quality report | confirm, dispute, propose, accept/reject proposal, defer, address (editor) |
| Ticket links | `ticket_links.py` | `/tickets`, `/tickets/<event>/<key>` | safe check, decision (editor) |
| Editorial | `draft_assessment.py`, `ContentStore.reopen` | assessment, audience and geography, research facts on `/drafts/<id>` | reopen (editor) |
| Rights | `media_rights.py` | extended rights form and history on `/media/<id>`, readiness on `/media/rights` | record rights (editor) |
| Review queue | `review_workflow.py` | filters, priority, `/review/item`, `/review/health` | note, assign, reopen (editor) |
| Data quality | `quality_engine.py` | `/quality` findings (completeness checks remain as a tab) | run scan (editor) |
| Dashboard | services `readiness()` | readiness, next work, critical events, queue health, missing information, source problems | — |

Every new POST uses the same CSRF, Origin and role checks. The only new network access is the user-triggered
ticket check through the existing safe `PageReader`, limited to URLs already under consideration (no arbitrary URL
can be submitted). `create_app(page_reader_factory=...)` lets tests inject a fake reader.

## 11. Known limitations

- Single-machine, single-user oriented; `wsgiref` is adequate for local use, not for internet exposure.
- Remote access is refused at startup; a remote deployment needs TLS, a reverse proxy and a new security review.
- Charts are deliberately simple inline SVG; there is no client-side interactivity beyond links and tooltips.
- Restoring a backup is a manual offline step.
- Publishing, social and AI provider controls do not exist yet; their pages say so instead of showing controls.

## Phase 6: editorial governance

- `web/views_governance.py`: central decision panel, decision log, per-site eligibility table and site-exception
  card for the draft page; `/exceptions`, `/exceptions/{id}`, `/editorial/monitoring`, `/settings/providers`
  (read-only) and the token API `POST /api/site-exceptions` (route role `None`, bearer token only, no cookie session).
- Draft page: approved drafts say "Automatically approved by the central editorial engine" (or "Approved by a
  person") with time and actor and offer no Approve button; reopening is an explicit exception disclosure with a
  note. Held drafts show the reasons and the human decision form. Processing drafts show no controls.
- Draft list: governance labels (Processing, Automatically approved, Approved by a person, Held for human review,
  Revision requested, Rejected) and "Ready for distribution: N site(s)".
- Editorial overview and Dashboard: automatic approvals as the normal path, human approvals, holds (failed checks /
  other reasons), processing, rejected, eligible articles and exception-blocked articles.
- Navigation: "Site exceptions" (open count) and "Editorial monitoring" under Editorial Studio; "AI providers"
  under Platform. POST routes: `/drafts/{id}/exception`, `/exceptions/{id}/act` (editor role).
- `ControlCenter` methods: `governance`, `editorial_figures`, `monitoring`, `exceptions`, `exception_detail`,
  `exception_request`, `exception_act`, `exception_from_service`, `member_sites`, `providers_view`. The review
  queue lists only held (`unresolved`) drafts.
- Phase 7.0: the draft page adds a "Fact verification" table (claim, status, authority, source, observed time,
  conflicts/provenance); the decision log shows provenance for backfilled, reconstructed and legacy decisions; the
  token API returns 429 with `Retry-After` when a rate limit is reached.
- Phase 7.1: read-only `/settings/providers/openai` (`ControlCenter.openai_view`): state, model, credential
  present/missing (never the value), last connection test, request counts, tokens, actual cost, remaining Phase 7.1
  and Phase 7 budgets, recent requests with provider request ids and errors, and a notice that connectivity is not
  agent activation. No activation controls; management is CLI-only (`web providers ...`).
