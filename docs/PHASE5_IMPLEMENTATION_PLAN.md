# Phase 5 Implementation Plan

Date: 2026-11-13. Builds on the audit in `docs/PHASE5_AUDIT.md`. One migration (`0006_operational_quality.sql`);
domain logic in new modules under `src/event_universe/`, presentation in the existing `web` package.

## Data model (migration 0006)

| Table | Lifecycle | Provenance |
|---|---|---|
| `venue_coordinate_proposals` | pending → accepted / rejected / withdrawn | proposer, evidence, current and proposed position, distance; decider and note |
| `ticket_links` | awaiting_verification → verified / generic_shop / login_wall / broken / wrong_event / expired / rejected (or back to awaiting) | origin (`review:<id>` or `event.ticket_url`), how discovered, decider, note |
| `ticket_link_checks` | append-only | who requested, when, final URL, HTTP status, suggested status, evidence JSON, error |
| `image_rights` (+columns) | current rights decision | rights holder, licence URL, permission reference, checked date |
| `image_rights_history` | append-only | snapshot of every rights decision |
| `review_notes` | append-only | author, time |
| `review_assignments` | current assignee per item | who assigned, when (history in audit) |
| `review_decision_history` | append-only | every defer / dismiss / accept / reject / reopen with actor |
| `quality_runs`, `quality_findings` | finding: open → resolved (re-opened if detected again) | run id, first/last detected, evidence JSON |

## Sub-phases

| Sub-phase | Domain | Web | Tests |
|---|---|---|---|
| 5.1 Venues | `venue_quality.py`: five statuses, proposals (propose/accept/reject), affected events, evidence, close-pair and cluster detection, report | venue workspace (map with proposal, distance, evidence, history, defer), `/venues/report` | statuses, DAR never promoted, proposal distance, accept moves pin but stays unverified, clusters |
| 5.2 Tickets | `ticket_links.py`: candidates (review items + current ticket URLs), check via `PageReader` (injected), heuristics for suggested status, decisions resolving review items via `ReviewQueue` | `/tickets` workspace + detail | check never decides, robots/login/broken/wrong event, decision resolves review, no bulk |
| 5.3 Editorial | `draft_assessment.py`: ten dimensions (pass/attention/fail/not applicable) with evidence; `ContentStore.reopen` | assessment panel, ticket/geography/confidence on the draft page, reopen | each dimension, reopen rules, held stays held |
| 5.4 Media | `media_rights.py`: validation, effective status (expiry), history, readiness counts | rights form with new fields, history, overview | rules (unknown/awaiting/rejected/expired unusable, NC/ND refused, evidence), history |
| 5.5 Queue | `review_workflow.py`: priority factors, notes, assignment, history, reopen, health | filters, search, sort, pagination, notes, assign, history, reopen, health page | priority explanation, deferred ≠ resolved, reopen, filters |
| 5.6 Quality | `quality_engine.py`: 15 finding types, idempotent upsert, resolution | `/quality` findings view + run button; CLI `quality scan` | determinism, no duplicates, resolve/reopen, no canonical change |
| 5.7 Dashboard | readiness read model with documented formulas | readiness card + needs-attention lists | figures equal database queries |
| 5.8 | — | security review of new routes | full suite, docs |

Rules kept: no automatic acceptance, no canonical change outside existing domain workflows, no AI, no publishing,
Shadow Mode on, every decision attributed to `user:<name>` and audited.
