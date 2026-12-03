# Phase 5 Report — Operational Readiness & Data Quality

Date: 2026-11-13. Scope: local only, Shadow Mode on, no AI, no publishing, no social, no paid services, no Git.
EventCPH, Firstserved and Motels.dk were not touched.

## 1. What was implemented

| Sub-phase | Status | Implemented |
|---|---|---|
| 5.0 Audit and design | done | `docs/PHASE5_AUDIT.md`, `docs/PHASE5_IMPLEMENTATION_PLAN.md`, ADR-0037..0042 |
| 5.1 Venue verification | done | five statuses, verification workspace (local map, address evidence, nearby venues, affected events, history, decisions), confirm / dispute / propose correction with distance / accept-reject proposal / defer / address; geographic quality report (progress, events at unverified venues, gaps, venues outside site radius, identical and close pins, clusters) |
| 5.2 Ticket links | done | nine statuses, workspace with origin and discovery path, user-triggered safe check with stored evidence and a suggested status, human decision (note or check required) resolving the review item, queue decisions kept in step |
| 5.3 Editorial workflow | done | ten-dimension deterministic assessment with evidence; audience and geography; research facts, unverified claims and confidence; ticket-link status per event; reopen (approved/rejected/held → in review) |
| 5.4 Image rights | done | domain rules (unknown/awaiting/rejected/expired unusable, CC needs licence URL, NC/ND refused, evidence and attribution), rights holder, licence URL, permission reference, date checked, append-only history, readiness overview |
| 5.5 Review queue | done | filters (type, priority, age, site, event, venue, assignee, search, deferred), sorting, pagination, explainable priority, notes, assignment, history, reopen, queue health |
| 5.6 Quality engine | done | 15 finding types, severity, explanation, evidence, action, first/last detected, status; idempotent upsert; resolve/reopen; UI, CLI (`quality-scan`) and scheduled refresh (≤ every 6 h) |
| 5.7 Dashboard | done | operational readiness (5 indicators with components), what to work on next, upcoming events with critical issues, queue health, missing or conflicting information, sources with problems |
| 5.8 Integration, security, docs | done | 20 new tests; security review of new routes (§8); documentation (§11) |

Planned, not implemented: base-map tiles in the venue map (no external tiles by design; an OpenStreetMap link is
provided), lifecycle completion of past events, removing an invalid current ticket URL (only a proposal can change
it), multi-user assignment notifications.

## 2. Tests

| | Count |
|---|---|
| Original tests (unchanged, passing) | 224 |
| New Phase 5 tests (`tests/test_phase5.py`) | 20 |
| Total | **244, OK** |

New tests cover: status distinctness and DAR never verified; proposal validation, distance, accept moves pin but
stays unverified; close pairs and clusters; venue workspace actions, defer and roles; ticket suggestion rules
(verified, no date, login wall, generic shop, wrong event, expired); checks record evidence but never decide
(404, robots-blocked, unknown key, viewer forbidden); decisions through the review queue and canonical changes only
on verification; queue decisions update link status; ten assessment dimensions without side effects; reopen rules
and audit; rights validation, expiry, history and readiness; priority arithmetic and caps; filters never hide items;
notes, assignment, reject → reopen with history; accepted items cannot be reopened; deferrals not counted as
resolved; engine determinism, de-duplication, resolution, no canonical change and no review items; critical
lifecycle findings; scan from the web and navigation to records; dashboard figures equal database counts; every new
page for every role without inline styles.

## 3. Database

- Migration `0006_operational_quality.sql` (additive; Phase 4 review decisions copied into the new history table).
- Backup before the migration: `var/backup_before_phase5.sqlite3` (consistent SQLite backup, 6 950 912 bytes).
- The Windows task was disabled before the migration file existed and re-enabled after the final test run
  (status Ready).

## 4. Data-quality results (operational database, first scan)

107 open findings: **0 critical, 37 warnings, 70 information**.

| Finding | Severity | Count |
|---|---|---|
| Venue position not manually verified (DAR) | warning | 19 venues |
| Approximate coordinates | warning | 7 venues |
| Draft with unresolved claims | warning | 8 drafts |
| Conflicting dates | warning | 1 event |
| Missing venue record | warning | 1 event |
| Low-confidence research | warning / info | 1 / 6 events |
| Missing start time | info | 45 events |
| Inconsistent lifecycle (past event not completed) | info | 16 events |
| Cancelled event | info | 3 events |

No missing official URLs, no possible duplicates, no weak provenance, no invalid ticket links, no image attached
without rights. Upcoming events: 95; 0 without findings, 95 with warnings (every venue is still unverified), 0 with
critical findings.

## 5. Venue verification

31 venues: 0 manually verified, 22 official DAR (not manually verified), 9 approximate, 0 unknown, 0 disputed.
No identical or near-identical pins (≤ 50 m), no clusters of three within 150 m. Four venues lie outside the
eventcph.dk radius: Cepheus Park Randers, Hybel Arena Horsens, Nature Energy Park, Sydbank Park (stadium venues;
nothing was changed).

## 6. Ticket links

54 candidates: 44 awaiting verification (agent proposals), 10 current event ticket URLs not yet assessed, 0 verified,
0 invalid. One live safe check was run on the operational database (HUSET event, tikkio.com): fetched, title 86 %,
date and venue found, suggested "verified". **No decision was recorded**; the link remains awaiting verification.

## 7. Editorial readiness

8 drafts: 6 approved, 2 held. All 6 approved drafts have no failed assessment dimension (4–5 dimensions need
attention each, mainly unverified ticket links and claims not fully resolved to verified facts). Each held draft has
one failed dimension. Approval is not publication.

## 8. Image rights

61 candidates: 0 usable, 0 awaiting permission, 0 expired, 61 unknown. All remain unusable.

## 9. Review queue

110 open items (previously 101: the 9 approximate venues now appear, as they also need verification):
44 ticket URLs, 31 venue coordinates, 29 image rights, 3 low-confidence research, 2 drafts, 1 title. Priority:
53 high, 32 medium, 25 low. 27 items concern an event within 7 days; 8 drafts are blocked by open items;
0 deferred.

## 10. Security and external actions

- New routes: GET pages for viewers; every POST (venue, proposal, ticket check/decision, draft reopen, rights,
  note, assign, reopen, quality scan) requires the editor role, the session CSRF token and a same-origin request.
- Ticket checks fetch only URLs already in the candidate list, through the existing reader (public HTTPS hosts,
  DNS checked for non-public addresses, robots.txt, throttle, timeout, size cap, validated redirects, no forms,
  cookies, logins or media). Tests inject a fake reader.
- No new dependency; loopback binding, sessions, throttling and CSP unchanged; no inline styles (tested).
- Verification after the work: `external_actions` = 0, `provider_calls` = 0, Shadow Mode on. The temporary demo user
  `phase5-demo` was disabled and its password file deleted (the Phase 4 demo user stays disabled).

## 11. Unresolved issues

- Human work is pending: venue verification (31), ticket decisions (54), rights (61), held drafts (2), one date
  conflict, one event without a venue record.
- Past events are not moved to "completed" automatically (reported as information).
- The venue map has no background map; use the OpenStreetMap link for the independent check.
- An invalid *current* ticket URL can only be replaced through a correction proposal.

## 12. Starting and using the Control Center

```powershell
cd "<project folder>"
$env:PYTHONPATH = 'src'; $env:EVENT_UNIVERSE_DB = 'var\event_universe.sqlite3'
python -m event_universe web user add <your-name> --role admin --display-name "<Your Name>"   # once
python -m event_universe web serve        # http://127.0.0.1:8765/  (Ctrl+C to stop)
python -m event_universe quality-scan     # optional; also on the Data quality page and after scheduler runs
```

Daily routine: Dashboard → "What to work on next" → Review queue (sort by priority, filter by type) → venue
workspace (confirm/dispute/propose) → Ticket links (run safe check, decide) → drafts (assessment, decide) → image
rights → Data quality (run scan, follow findings to records).

Documentation: `EVENT_UNIVERSE_DATA_QUALITY.md`, `EVENT_UNIVERSE_REVIEW_WORKFLOW.md`, `docs/PHASE5_AUDIT.md`,
`docs/PHASE5_IMPLEMENTATION_PLAN.md`; updated `EVENT_UNIVERSE_CONTROL_CENTER_ARCHITECTURE.md`,
`EVENT_UNIVERSE_TARGET_ARCHITECTURE.md`, `EVENT_UNIVERSE_MIGRATION_PLAN.md`, `docs/ADR.md` (ADR-0037..0042).
