# Phase 5 Audit — Operational Readiness & Data Quality

Date: 2026-11-13. Method: code and schema inspection of the Phase 4 codebase, Phase 4 documentation
(`PHASE4_REPORT.md`, Control Center architecture, security model, design system, UI components) and the
operational database (`var/event_universe.sqlite3`, schema `0005_control_center`).

Safety actions before any Phase 5 change:
- Windows task `EventUniverse-Scheduler` **disabled**: every CLI call (including the scheduled `run`) applies
  pending migrations, so a new migration file must never meet the live task before the backup.
- Consistent backup: `var/backup_before_phase5.sqlite3` (6 950 912 bytes; 115 events, 440 audit rows).

## 1. What already exists and is reused

| Capability | Existing implementation | Phase 5 use |
|---|---|---|
| Venue verification | `VenueRegistry.mark_verified/mark_disputed/update_address/set_coordinates`, `venue_coordinate_history`, `audit_log` | verification workspace, proposals reuse `set_coordinates` |
| Coordinate quality | `services.coordinate_quality()` (missing/verified/disputed/official/approximate/reported) | becomes a domain function with the five Phase 5 statuses |
| Address evidence | `venues.address_ref` (`dar:<id>`), `geocode_cache` (query, status, confidence, candidates, attribution) | shown as evidence in the workspace |
| Distances | `geo.haversine_km`, `geo.validate_coordinates` | proposal distance, close-venue detection |
| Safe web reading | `agents.web.PageReader`: public HTTPS only, DNS check for non-public addresses, robots.txt, 2 s per host, 12 s timeout, 1.5 MB cap, max 3 validated redirects, HTML only | ticket-link checks (injected reader in tests) |
| Page matching | `agents.research.title_coverage`, `contains_date` | ticket-link evidence |
| Ticket proposals | `review_items(field='ticket_url')` created by research agents through `event.propose_update`; `ReviewQueue.resolve` applies through `EventStore.set_reviewed_field` | ticket decisions resolve the same review items |
| Draft decisions | `ContentStore.human_decide` (approve/reject/hold/revise), `Orchestrator.request_revision`, editor checks in `content_reviews` | add **reopen**; assessment is read-only |
| Draft data | revisions (claims, research refs, source refs, SEO/GEO metadata, image refs), research (verified facts, unverified claims, sources, confidence) | quality assessment inputs |
| Image rights | `image_rights` (7 statuses, licence, attribution, evidence, contact, valid until), validation in `ControlCenter.image_rights` | moved to a domain module, extended with rights holder, licence URL, permission reference, checked date and an append-only history |
| Unified review queue | `ControlCenter.review_queue` (derived from review items, duplicates, venues, drafts, images, research) + `review_decisions` (defer/dismiss) | extended in place: filters, priority, notes, assignment, history, reopen |
| Quality report | `quality.build_report` (12 counting checks, no persistence) | kept for the CLI; the new engine persists findings with lifecycle |
| Auth/roles/CSRF/audit | Phase 4 web layer | unchanged; every new POST uses the same route roles and CSRF |

## 2. Gaps against the Phase 5 brief

| Brief | Gap |
|---|---|
| 5.1 | no coordinate correction proposals, no distance evidence, no affected-event counts, approximate venues missing from the queue, no geographic quality report (clusters, near-identical coordinates, gaps) |
| 5.2 | no ticket-link status model, no checks, no evidence store, no "last checked"; ticket decisions only accept/reject |
| 5.3 | no structured quality assessment across ten dimensions, no ticket-link status on drafts, no audience/geography, no reopen |
| 5.4 | missing rights holder, licence URL, permission reference, checked date and decision history; rules live in the web layer |
| 5.5 | no filters by age/priority/site/event/venue, no search/sort/pagination, no notes beyond the decision note, no assignment, no history view, no reopen, no priority, no queue health |
| 5.6 | quality checks are not persisted, have no severity/evidence/recommendation/first/last seen/status, do not cover lifecycle, provenance, research confidence, ticket links, drafts or images |
| 5.7 | dashboard has no readiness indicators or "needs attention" lists |

## 3. Constraints confirmed in code

- `review_decisions.decision` has a CHECK constraint without "reopened"; SQLite cannot alter it in place, so
  history goes into a new append-only table and reopen removes only the *current* state row after archiving it.
- `content_items.status` already allows `in_review`, so reopen needs no schema change.
- `review_items` has a unique pending constraint per (entity, field, proposed value), so the engine must not use it
  for findings that have no proposed value.
- `audit_log` is append-only by trigger: all decision history can be reconstructed from it.

## 4. Risks

| Risk | Mitigation |
|---|---|
| A ticket check is mistaken for proof | checks only *suggest* a status with evidence; the decision is a separate human action |
| Network access from the web process | only on explicit button press, one URL per request, existing reader limits; no forms, cookies, logins or media |
| Quality engine floods the review queue | findings are their own table keyed by `type:entity`; repeated runs update `last_detected_at` |
| Priority hides work | priority only orders; filters never drop low items unless the user filters |
| Historical decisions overwritten | all new decision tables are append-only or archived before change; audit rows for everything |
