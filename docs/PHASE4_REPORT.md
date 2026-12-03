# Phase 4 Report — Event Universe Central Control Center

Date: 2026-11-13. Scope: local only (loopback), Shadow Mode on, no Git, no Node.js, no deploy, no publishing, no AI
provider, no paid services. EventCPH, FirstServed and Motels.dk were not touched.

## 1. Summary

Event Universe now has a visual command center: a local web application at `http://127.0.0.1:8765/` with a dark
navy navigation shell, a light (and dark) workspace, server-rendered SVG charts, an editorial reading view and a
unified review queue. It covers the dashboard, event intelligence, agent operations, the editorial studio, media
rights, operations and platform settings. Every number is a live query on the operational database; every change
goes through the existing domain services and is audited with the acting user. Nothing can be published from it.

## 2. What was built

| Area | Pages | Controls (role) |
|---|---|---|
| Overview | Dashboard: 10 KPI cards, events discovered (30 days), system health, categories, sources, editorial pipeline, agent performance, activity feed | — |
| Event intelligence | Events (search, 10 filters, sort, pagination), event detail (provenance, payloads, change history, research, related content, sites, review items, duplicates), venues (coordinate quality filter), venue detail (map, history, audit), sources, source detail (configuration, runs, errors, events), geographic coverage (map per site, distance bands), data quality | request verification, propose correction, flag duplicate, mark for review, verify/dispute coordinates, correct address (editor); enable/disable/run source (admin) |
| Agent operations | Agents, agent detail (definition, instructions, versions, runs, outputs), version view, tasks (status tabs, filters), task detail (runs, tool calls, input/output, dependencies), workflows, workflow dependency graph, research (verdict KPIs), research detail (facts, claims, sources), agent activity | enable/disable, activate version, edit instructions, pause/resume queued agent work, cancel/retry/approve tasks (admin) |
| Editorial studio | Overview (pipeline, status KPIs, potential articles, opportunities, planning), 4-week calendar, drafts, two-column draft editor (article view + decision panel + Editor-in-Chief checks + SEO/GEO + claims + revisions + decision log), unified review queue, Published content (planned page, no controls) | approve / reject / hold / request revision; accept / reject / defer with notes (editor) |
| Media | Image research (click-to-preview grid), image library (usable only), image detail, rights and attribution overview (7 statuses) | record rights (editor) |
| Operations | Scheduler (watchdog, queue, Windows task status, schedules, runs, failed jobs), system health (incl. database integrity check), logs (unified structured stream + log file), backups | pause/resume, diagnostics, run task now, create backup (admin) |
| Platform | Sites, configuration (Shadow Mode read-only, provider status, schedule intervals), agent settings (grouped, defaults, history), system settings (users, security summary) | add/update/enable/disable site, change settings and intervals (admin) |
| Access | Login page, sign-out, roles viewer/editor/admin | users via CLI only |

New code: `src/event_universe/web/` (http, auth, app, services, base, ui, four view modules, cli, static assets),
migration `0005_control_center.sql`, domain additions (venue dispute/address, duplicate flag/resolve, human draft
decisions, revision requests, instruction edits, sync fix), `tests/test_web.py`.

## 3. Requirement checklist

| # | Requirement | Status |
|---|---|---|
| 1 | Premium, non-generic visual design (design system, light/dark, icons, charts) | Done — `EVENT_UNIVERSE_DESIGN_SYSTEM.md` |
| 2 | Dashboard with real metrics, activity feed, system health, editorial overview, real-data charts | Done |
| 3 | Events list with search, filters, pagination | Done |
| 4 | Event detail with provenance, geography, related content and the four actions | Done |
| 5 | Venues with explicit coordinate verification (approximate / official DAR / manually verified) | Done |
| 6 | Sources: enable/disable, manual run via the same ingestion and locking, history, errors, configuration | Done (run is queued for the existing worker) |
| 7 | Coverage and data quality | Done |
| 8 | Agents: detail, enable/disable, version switch, controlled instruction editing | Done |
| 9 | Tasks: inspect, cancel, retry, pause queued work; workflow visualisation; research; agent activity | Done |
| 10 | Editorial studio: overview, calendar, drafts, two-column editor, approve/reject/revise/hold; approval ≠ publication | Done |
| 11 | Unified review queue (corrections, ticket URLs, titles, duplicates, venue coordinates, drafts, image rights, low confidence) with accept/reject/defer/notes, audited | Done |
| 12 | Media library with 7 rights statuses; 61 candidates stay unusable; never download/republish | Done — 0 usable, previews on click only |
| 13 | Scheduler (pause/resume, safe diagnostics), system health, searchable logs, backups | Done |
| 14 | Sites (domain, location, radius, active only) and settings by group | Done |
| 15 | Auth: secure passwords, sessions, CSRF, rate limiting, audit, localhost binding | Done — `EVENT_UNIVERSE_SECURITY_MODEL.md` |
| 16 | Preserve functionality, Shadow Mode on, EventCPH/FirstServed/Motels.dk untouched | Done |
| 17 | All 195 existing tests pass; new tests on test databases only | Done — 224 tests OK (195 + 29) |
| 18 | Documentation (5 new, 3 updated) and an end-to-end demo on the real database with real numbers | Done — §5 |

## 4. Key decisions (ADR-0031..0036)

- **0031** Standard-library WSGI and server-rendered HTML (no framework is installed; no Node.js).
- **0032** CLI-created users, PBKDF2, hashed server-side sessions, CSRF + Origin, throttling, roles, strict CSP,
  loopback only.
- **0033** The UI changes data only through domain services; manual scraper runs are queued for the worker.
- **0034** Human image rights and review decisions stored beside agent data (`image_rights`, `review_decisions`).
- **0035** Human editorial decisions never mean publication.
- **0036** Periodic catalog sync never overrides an owner's agent version.

## 5. End-to-end demo on the operational database

Steps: consistent backup (`var/backup_before_phase4.sqlite3`), `init` applied `0005_control_center` (agent catalog
unchanged, all 10 agents on their existing versions), a temporary admin user `phase4-demo` with a random password,
`web serve`, browser walk-through, one safe command, then the demo user was disabled and its password file deleted.

Figures shown by the dashboard and pages (verified against the database):

| Figure | Value |
|---|---|
| Total events / upcoming (not cancelled) | 115 / 95 (3 cancelled) |
| Verified events (current research verified) | 80 |
| Discovered today / updated today | 115 / 0 — all events were first recorded on 13 Nov 2026 |
| Active venues / venues / unverified coordinates | 26 / 31 / 31 (22 official DAR, 9 approximate, 0 verified) |
| Active scrapers / registered sources | 4 / 5 |
| Active sites | 1 (eventcph.dk, 40 km; 107 linked events: 92 within 5 km, 13 within 5–15 km, 2 within 15–30 km) |
| Drafts | 8 (6 approved, 2 held) |
| Unified review queue | 101: 44 ticket URLs, 1 title, 22 venue coordinates, 2 drafts, 29 image rights, 3 low-confidence research |
| Image candidates | 61, all `unknown`, 0 usable |
| Running / failed agent tasks | 0 / 0 |
| External actions | 0 (Shadow Mode on) |

Verified visually: dashboard, events list and detail, coverage map, draft editor (approval correctly disabled for a
held draft whose duplicate-content check failed), review queue, media grid (no image loaded without a click),
workflow dependency graph (light and dark), scheduler with live Windows task status, mobile layout at 420 px
without horizontal overflow. One live command: **Create backup now** produced
`var/backups/event_universe-20261113-205307.sqlite3` and an audit row by `user:phase4-demo`. No editorial or
data decisions were taken on the owner's behalf.

The Windows task `EventUniverse-Scheduler` was disabled during the migration and is enabled again (status Ready).

## 6. Fixes made during the demo

- Cards inside grids were vertically offset (sibling margin rule) — fixed.
- Long unbroken text in side lists overflowed horizontally — fixed.
- Official (DAR) coordinates were shown in the "verified" green tone — now blue "official, unverified".
- The events "upcoming" filter counted cancelled events (98 vs 95 on the dashboard) — now the same definition.
- Revision-cycle tasks without dependency rows were drawn in the first graph column — now placed after the work
  that preceded them.
- Static assets are versioned by modification time so browsers pick up CSS/JS changes immediately.

## 7. Tests

`python -m unittest discover -s tests -t .` → **224 tests OK** (195 existing + 29 new). The new tests build a
small world with the real agent pipeline in memory, copy it to a temporary database and exercise the WSGI app:
login hardening, cookie flags, hashed sessions, throttling, idle expiry, disabled users, password policy, CSRF,
cross-origin refusal, role enforcement and hidden controls, 404/405/static traversal/500 without leaks, HTML
escaping, loopback-only serving, every page (45 URLs) rendering without inline styles, dashboard figures matching
the database, media without embedded images, review accept with audit, defer for 7 days, venue verification and
dispute, event actions through review, human draft decisions (hold/approve/revise, never external actions), image
rights rules (evidence, NC/ND, usable library), agent instruction versions and rollback, task retry/cancel, manual
source runs queued (not executed), sites/settings/backups, scheduler controls, and the `web user` CLI.

## 8. How to use it

```powershell
cd "<project folder>"
$env:PYTHONPATH = 'src'; $env:EVENT_UNIVERSE_DB = 'var\event_universe.sqlite3'
python -m event_universe web user add <your-name> --role admin --display-name "<Your Name>"
python -m event_universe web serve
# open http://127.0.0.1:8765/ ; stop with Ctrl+C
```

Optional: `web user add <name> --role editor|viewer`, `web user passwd|disable|enable <name>`, `web user list`.

## 9. Limitations and next steps

- Local single-user tool; remote access needs TLS, a production server and MFA first.
- No publishing, social or AI-provider controls (they do not exist yet; pages say so).
- Owner actions waiting in the queue: verify DAR venue positions, decide ticket URLs, decide the 2 held drafts,
  record or reject image rights.
- Next phases: publishing design (one article → many destinations), AI provider decision, then social.

## 10. Documentation

New: `EVENT_UNIVERSE_CONTROL_CENTER_ARCHITECTURE.md`, `EVENT_UNIVERSE_DESIGN_SYSTEM.md`,
`EVENT_UNIVERSE_UI_COMPONENTS.md`, `EVENT_UNIVERSE_SECURITY_MODEL.md`, this report.
Updated: `EVENT_UNIVERSE_TARGET_ARCHITECTURE.md`, `EVENT_UNIVERSE_MIGRATION_PLAN.md`, `docs/ADR.md` (ADR-0031..0036).
