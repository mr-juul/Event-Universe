# Event Universe — Architecture Audit

Date: 2026-11-13. Author: Development Lead (Copilot). Status: Phase 0 deliverable.

Scope: read-only inspection of every event-related project on this machine.
Nothing in the existing projects was modified.

> **Phase 2 update:** the owner restricted Event Universe to events only. FirstServed and Motels.dk
> are out of scope (ADR-0012). `Eventcphlocal/Eventcph-main` is the authoritative EventCPH reference,
> and `Documents/Eventcph` is a legacy archive (ADR-0013). The EventCPH test baseline is now
> established (`EVENTCPH_TEST_BASELINE.md`): 155/155 tests pass, with one flaky test.

## 0. Method and limits of this audit

Inspected folders next to the project folder (the owner's Documents folder):

| Folder | Content | Git repo locally |
|---|---|---|
| `Eventcph` | Older local working copy of EventCPH (files dated 4–10 Nov), plus local-only Python automation work (Sprint 4–9) | No |
| `Eventcphlocal\Eventcph-main` | Newest copy of EventCPH (files dated 13 Nov), apparently an export of GitHub `mr-juul/Eventcph` `main` | No |
| `Eventcphlocal\eventcph-upload-2026-11-13` | 19-file staging subset (admin, scripts, agents, checklist) | No |
| `FirstServed` | Firstserved.dk static site (restaurants) | No |
| `motels.dk` | Empty | — |
| `Venueplanner` | Empty | — |
| `Event Universe` | Empty before this work | No |

Limits that affect confidence:

- **Git is not installed on this machine** and no folder is a Git clone. The
  canonical code lives in GitHub (`mr-juul/Eventcph`); FirstServed's remote is
  unknown. Commits in logical units (development rule 9) are not possible here
  until Git is installed or the work is moved to a machine with Git.
- **Node.js is not installed** (README documents that Group Policy blocked it).
  The 18 Admin Worker test files could not be run locally; CI is their only
  evidence.
- Python 3.11.9 is installed. An attempt to run the EventCPH Python suites as a
  baseline did not complete: `automation/tests` is not importable with
  `-t .`, and the follow-up run hung the terminal (probably a test that starts
  a dashboard/server). **No local test baseline for EventCPH was established.**
- Production state (Cloudflare D1, Worker versions, GitHub Actions) was not
  queried. Statements about production come from `PRE_LAUNCH_CHECKLIST.md`,
  `README.md` and code, and are marked as documented, not verified.

## 1. Which EventCPH copy is real

The two copies have diverged:

- 291 common files, **100 differ**. In each case the `Eventcph-main` version is
  newer (13 Nov vs. 4–10 Nov).
- 10 files exist only in `Eventcph-main`, including
  `admin/migrations/0025_single_agent_runs.sql`, `admin/src/facebook-publish.mjs`,
  `scripts/link_policy.py` and the `Eventcph-Major-Events-Writer` agent.
- 85 files exist only in `Eventcph`, including 18 Python modules and
  migrations 009–013 of the local nightly runtime (`copilot_*`,
  `durable_runtime`, `parken`, `teater_hund`, `huset`, `webresearch`,
  `local_publishing`, `eligibility`, ...), Sprint 9 installer scripts, and
  `admin/src/website-publish.mjs`, `facebook-meta-schedule.mjs`,
  `wrangler.local.toml`.
- `Eventcph` also contains a stray `%SystemDrive%\ProgramData\...` folder
  (Windows cache files written into the project by a mis-expanded path). It
  should be removed from the project after owner confirmation.

**Conclusion:** GitHub `main` (≈ `Eventcph-main`) is the production source. The
local `Eventcph` folder holds unmerged Python work that is *not* in production.
Event Universe must treat the local-only modules as reusable code to harvest,
not as running production.

## 2. Current operational state

### 2.1 EventCPH — production pipeline (documented, not re-verified)

```
Cloudflare Worker "eventcph-admin" (cron every minute, D1 "eventcph-admin")
   │  editorial_config: every 3 days 09:00, max 6 articles, provider=copilot_actions
   ▼
editorial_batches (one active batch, leases)  ──►  agent_jobs (13 steps)
   │  Worker dispatches GitHub Actions workflow copilot-qualification.yml
   ▼
GitHub Actions runs Copilot CLI per step (admin/runtime/editorial.mjs)
   │  --max-ai-credits=30, shell/read/write tools denied, one MCP research tool
   │  result returned to Worker, identity checked via OIDC (runtime-identity.mjs)
   ▼
contents / content_versions / website_articles / website_events (JSON projections)
   │  github-publisher.mjs commits a website release via GitHub App
   ▼
Cloudflare Pages builds eventcph.dk  ──►  release verified (website_releases)
   │
   └─► facebook_outbox (generation 2) ─► facebook_meta_schedules ─► Graph API v26.0
```

According to `PRE_LAUNCH_CHECKLIST.md` (9 Nov): the Worker is deployed, the
first AI article and calendar event are published and verified on eventcph.dk,
all 13 roles have executed real cloud tasks, and the Copilot budget is capped at
$100/month (shared with the owner's other Copilot usage). Facebook generation-2
sending is **not** end-to-end verified, and `/facebook` previously returned
HTTP 500 (later rewritten in PR #43). Instagram is not activated.

Important finding for the provider question (master prompt §8): **an authorized
unattended AI runtime already exists** — Copilot CLI in GitHub Actions, billed
through Copilot Additional Usage. The local Copilot SDK route (Sprint 9) is
still blocked on cold-boot authentication.

### 2.2 EventCPH — local Python nightly (`automation/`)

Stdlib-only Python package `eventcph_nightly` with SQLite (`var/nightly.sqlite3`),
CSV import of `redaktion/eventregister.csv`, bounded scrapers, shadow editorial
workflow, backups, Windows Task Scheduler scripts and a local dashboard.
`channel_controls` defaults to emergency stop with website and Facebook paused.
It is a shadow/foundation system; production editorial runs in the cloud.

### 2.3 FirstServed

Live static site (Cloudflare Workers static assets, since 7 Nov) about
**Copenhagen restaurants**, not events. No database, no automation, no backend.
Python `build_site.py` allowlist build (same pattern as EventCPH), AdSense,
Wolt/Tradedoubler affiliate prepared but blocked, 7 agent files under
`.github/agents`. Own brand palette (`#e6dbd6`, `#163d4d`, `#eb534b`) and Roboto.

### 2.4 Motels.dk and Venueplanner

Empty folders. Nothing to audit.

## 3. Component inventory

Legend: **W** existing and working · **I** existing but incomplete ·
**N** implemented but not activated · **M** missing.

| Area | State | Where | Notes |
|---|---|---|---|
| Canonical event database | **M** | — | Production keeps events as JSON projections in `website_events`; the local nightly `events` table is keyed by `event_slug` + URL. No stable cross-source identity, no venues table. |
| Event ingestion | **W** | D1 batches (AI research), `events.py` CSV import | Two separate ingestion paths that do not share a store. |
| Scrapers | **I** | `scraping.py` (VEGA) on main; `parken.py`, `teater_hund.py`, `huset.py` local-only | Good, careful implementation (robots.txt, 2 s/host, 2 MB cap, caching). Not wired to production. |
| Source management | **I** | nightly `sources`, D1 `research_sources`, `research/kilderegister.md` | Three representations. |
| Normalization | **I** | `events.py` URL normalization, slug rules | Reusable. |
| Duplicate detection | **I** | slug/URL uniqueness, payload hash change detection | No fuzzy matching, no candidate review. |
| Geography | **M** | policy text only (core: København + Frederiksberg) | No coordinates anywhere. |
| Multi-site | **M** | — | Everything is EventCPH-specific (names, domain, D1 binding, agents). |
| Agent definitions | **W** | 14 EventCPH + 7 FirstServed `.agent.md` | Overlapping roles (Reporter, Guide Writer, Research-SEO, Trend, Dev Lead, GEO, UI/UX) exist twice with site names baked in. |
| Agent orchestration | **W** | D1 `agent_jobs`, `agent-runtime.mjs` | 13-step batch, leases, one active batch, single-agent runs (0025). |
| AI provider layer | **I** | `provider='copilot_actions'` hard CHECK in D1; local SDK adapter test-only | No abstraction; no no-AI mode outside tests. |
| Editor-in-Chief | **W** | agent file + step in batch; local evaluator (`eligibility.py`) | Policy-first, hard-gate evaluator exists locally. |
| Editorial workflow | **W** | cloud batch; local shadow workflow | Single site. |
| Publishing queue | **W** | `website_releases`, GitHub publisher, release verification | Idempotent release with fingerprint, one active release. Domain hardwired. |
| Social media | **I** | Facebook OAuth, encrypted tokens in D1, gen-2 planner | Not end-to-end verified; Instagram missing. |
| Image handling | **I** | `generate_social_images.py` (GDI+), local `image_assets` rights table, rights research notes | No image engine, no rights registry in production. |
| SEO | **W** | canonical, OG, JSON-LD in templates; hand-maintained sitemap | GEO agent exists as instructions. |
| Scheduling | **W** | Worker cron + `editorial_config`; local Task Scheduler | Two schedulers. |
| Dashboard | **W** | Cloud admin (Overblik, Indhold, Facebook, Indstillinger); local dashboard | Single-site. |
| Approval mechanisms | **W** | policy-first evaluator, owner approval gates in builds, sponsored-content rules | Strong; must be preserved. |
| Logging and recovery | **W** | `editorial_events`, audit table, leases, JSON logs, backups | Reusable patterns. |
| Shadow mode | **W** (local) | `channel_controls` emergency stop default on | Not a platform-wide concept. |
| Tests | **W** (CI) | 18 Node files, ~21 Python files | Not runnable locally today (see §0). |
| Cloudflare | **W** | Worker + D1 + Pages (EventCPH), Workers static (FirstServed) | Two accounts/configs not confirmed to be the same account. |
| Analytics | **M** | — | No traffic, engagement or revenue data model. |
| Design system | **M** | two independent `styles.css` | No shared tokens, components or versioning. |

## 4. Classification required by the master prompt

### 4.1 Existing and working
Cloud editorial batch runtime (Worker + D1 + Copilot CLI in Actions); website
release publisher with verification; policy-first editorial gates; static site
builds with allowlists and approval gates (both sites); Facebook OAuth with
encrypted credentials; agent instruction files; CI workflows; FirstServed live
site.

### 4.2 Existing but incomplete
Event storage (no canonical identity, no venues, no coordinates); source
management (three representations); duplicate detection (exact keys only);
image rights (local table only); social publishing (gen-2 unverified,
Instagram absent); provider layer (hardwired to Copilot Actions).

### 4.3 Implemented but not activated
Local nightly scrapers for Parken, Teater Hund, HUSET; local Copilot SDK adapter
and durable runtime; local shadow publishing; web research (GDELT) with protocol
doubles; FirstServed Wolt banners (feature flag off); manual ad slots on
FirstServed (build ready, not uploaded).

### 4.4 Missing
Canonical event model with venues/organizers; geographic matching; site
registry; multi-site distribution; central design system; image engine;
analytics; provider abstraction with no-AI mode and fallbacks; cross-site
control panel; platform-wide job queue.

### 4.5 Should be shared
Scrapers and the scraping safety rules; URL/slug normalization; editorial
policy and evaluator; agent definitions (de-branded); job/lease/idempotency
patterns; release publisher pattern; Facebook adapter; build allowlist and
approval gates; backup and logging.

### 4.6 Must remain site-specific (minimum)
Domain and publishing credentials per destination; geographic center and
radius; Cloudflare deployment target per domain; social account destinations;
legal identity per domain (privacy page owner, contact e-mail, CVR) — this is a
legal requirement, not a design choice; monetization identifiers (AdSense
publisher, affiliate site IDs) as these are issued per domain.

### 4.7 Should be retired (eventually, not now)
Duplicated agent files per site; hand-maintained `sitemap.xml`; the local-only
`eventcph_nightly` fork that diverged from `main` (after harvesting); the
`%SystemDrive%` artifact folder; generation-1 Facebook rows (already frozen);
the second scheduler once one central scheduler exists.

## 5. Architectural conflicts

1. **Cloud vs. Windows machine.** The master prompt asks the platform to run on
   the Windows operations machine. EventCPH's production editorial was
   deliberately moved to the cloud ("kører i cloud, uafhængigt af PC'en").
   Moving the brain onto a single PC reduces availability. Resolution: ADR-0002
   and ADR-0006.
2. **Firstserved.dk is not an event site.** It covers restaurants. Geographic
   event distribution can feed it event content, but its existing restaurant
   journalism has no event dimension. The example in the master prompt
   (Firstserved in Aarhus) conflicts with reality (Copenhagen). Needs an owner
   decision (see migration plan, open decisions).
3. **"No per-site design" vs. distinct brands.** EventCPH and FirstServed have
   different palettes, logos and names. Name and logo are unavoidably per domain
   (ADR-0003). Everything else can be shared.
4. **"Only domain, location, radius" vs. legal and monetization identity.**
   Privacy owner, contact and ad/affiliate IDs differ per domain. These are kept
   out of the site record and treated as destination credentials/legal
   metadata, not configuration of behaviour (ADR-0003).
5. **D1 `provider` CHECK constraint** hardcodes `copilot_actions`. Adding
   providers in EventCPH would require a D1 migration; Event Universe defines its
   own provider layer instead (ADR-0007).
6. **Two event stores and two schedulers** already exist inside EventCPH alone.
7. **Diverged copies and no local Git** (§1).
8. **Geocoding.** No coordinates exist. Distribution needs them. External
   geocoding services have usage policies and costs (ADR-0005).

## 6. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Breaking EventCPH production during migration | High | Event Universe runs beside it in shadow mode; no EventCPH files are touched until Phase 8. |
| Single Windows PC as platform host | High | Keep publishing in the cloud; local DB with backups; schema portable to D1. |
| Duplicate content across overlapping sites (SEO) | Medium | One article, multiple destinations, canonical URL rules (Phase 5). |
| Copilot budget is shared with owner's other usage | Medium | Per-task credit caps, central usage ledger. |
| Unmerged local work lost | Medium | Harvest local-only modules into Event Universe with tests. |
| Untrusted scraped content reaching agents | High | Existing denial of shell/read/write tools must be preserved; content passed as data. |

## 7. Statements not verified in this audit

- Production D1 migration level (0025 assumed from `main`).
- That eventcph.dk is currently served from Cloudflare Pages (documented 9 Nov).
- That FirstServed and EventCPH use the same Cloudflare account.
- Pass/fail state of any existing test suite on this machine.
